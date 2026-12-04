import struct

from data.state_access import world_for, session_for, replace_mapping
import pygame
import json
import os
import copy
from map_logic.system32.time_handler import TimeHandler
from data.io import country_io, starting_defaults
import data.constants as c
from data import queries
from data.map import history_io
from data.platform import LoadingSteps

from data.runtime_rules import rebuild
from map_logic.diplomacy import faction_records
from map_logic import focus_trees

# Each yield in _load_map_asset_steps starts one stage. Keep these totals with that pipeline.
MAP_ASSET_LOADING_STAGES = 9


def map_asset_loading_step_count(load_path):
    return MAP_ASSET_LOADING_STAGES


def _read_save_metadata(load_path):
    with open(os.path.join(load_path, "meta.json"), "r") as f:
        return json.load(f)


def _read_saved_provinces(load_path):
    json_path = os.path.join(load_path, "map_data.json")
    if not os.path.exists(json_path):
        raise FileNotFoundError(f"CRITICAL: map_data.json is missing from {load_path}")
    with open(json_path, "r") as f:
        return json.load(f)


def read_save_files(load_path):
    """Read meta.json, map_data.json, and the history of one save folder.

    Return (save_meta, map_data, history).
    """
    return _read_save_metadata(load_path), _read_saved_provinces(load_path), history_io.read(load_path)


def read_scenario_country_selection(load_path):
    """Read the nations and playable recommendations needed by the setup screen."""
    save_meta = _read_save_metadata(load_path)
    if not isinstance(save_meta, dict):
        raise ValueError("meta.json must contain an object.")
    metadata = queries.normalized_scenario_metadata(save_meta.get("scenario_metadata", {}))
    entries = metadata.get("interesting_countries", [])
    if not entries:
        return {}, []

    map_data = _read_saved_provinces(load_path)
    queries.overlay_saved_province_data(map_data, save_meta.get("provinces", {}))
    for province in map_data.values():
        province["owner"] = _province_owner(province)
    nation_data = queries.merge_country_templates(save_meta["nation_data"])
    return nation_data, queries.playable_interesting_countries(entries, map_data, nation_data)


def restore_scenario_metadata(context, save_meta):
    """Load optional author information."""
    replace_mapping(world_for(context), "scenario_metadata", queries.normalized_scenario_metadata(
        save_meta.get("scenario_metadata", {})))


def _saved_player_view(save_meta):
    """Return the saved viewing identity."""
    return save_meta.get("player_country", "None")


def _load_default_images(context, *, scrub_images=True):
    """Helper to ensure image data keys exist."""
    os.makedirs(c.FLAGS_DIR, exist_ok=True)
    os.makedirs(c.PORTRAITS_DIR, exist_ok=True)

    # Scrub existing massive b64 strings that match defaults instantly upon load to free RAM
    if scrub_images:
        queries.scrub_default_images(context.world.nation_data)

    for country_name, n_data in context.world.nation_data.items():
        if not n_data.get("flag_data"):
            n_data["flag_data"] = "DEFAULT"
        if not n_data.get("portrait_data"):
            n_data["portrait_data"] = "DEFAULT"


def _apply_history_snapshot(save_meta, history, history_turn):
    """Apply a selected turn to metadata before province state is loaded."""
    turn_key = str(history_turn)
    if turn_key not in history:
        return False

    snap = history[turn_key]

    # Keep the selected turn immutable.  Loading a snapshot adds defaults and
    # may later resolve a turn, so sharing these objects with history would
    # silently rewrite the timeline that the player selected.
    for key in ("nation_data", "provinces", "script_variables", "factions"):
        save_meta[key] = copy.deepcopy(snap[key])
    # Snapshots are taken at midnight, when a turn starts.
    save_meta["date"] = {"hour": 0, "day": snap["day"], "month": snap["month"], "year": snap["year"],
                         "total_turns": int(history_turn)}

    # Branch the timeline by discarding future turns, as before.
    keys_to_delete = [key for key in history if int(key) > int(history_turn)]
    for key in keys_to_delete:
        del history[key]
    return True


def _clear_loaded_world(context):
    world_state = world_for(context)
    # Ensure no residual data from a previous map persists during the load
    replace_mapping(world_state, "map_data", {})
    replace_mapping(world_state, "id_to_province", {})
    replace_mapping(world_state, "nation_data", {})
    world_state.factions = {}
    world_state.factions_initialized = False
    replace_mapping(world_state, "history", {})
    replace_mapping(world_state, "raw_json_data", {})
    replace_mapping(world_state, "scenario_metadata", {})
    world_state.default_focus_tree = {}


def _store_scenario_settings(context):
    world_state = world_for(context)
    # The player's scenario settings, which a save's own settings replace later.
    replace_mapping(world_state, "scenario_settings", copy.deepcopy(queries.get_scenario_settings()))
    if session_for(context).selection_mode:
        for key, default in starting_defaults.get_starting_default("game_setup").items():
            world_state.scenario_settings.setdefault(key, default)


def _resolve_load_path(load_path):
    # --- ZIP FILE INTERCEPT ---
    if str(load_path).lower().endswith(".zip"):
        extract_target = str(load_path)[:-4] # Strip the .zip extension
        queries.extract_and_flatten_zip(load_path, extract_target)
        load_path = extract_target

    if not os.path.exists(load_path):
        raise FileNotFoundError(f"CRITICAL: No map found at {load_path}")
    return load_path


def _load_map_images(context, load_path, load_presentation):
    world_state = world_for(context)
    if load_presentation:
        # --- 1. Image Assets ---
        # We no longer need the 'if load_path:' check because we guaranteed a path above
        context.terrain_map = pygame.image.load(os.path.join(load_path, "terrain.png")).convert()
        context.id_map = pygame.image.load(os.path.join(load_path, "id_map.png")).convert()

        # --- ADD THIS: Update map dimensions and camera constraints ---
        world_state.map_w, world_state.map_h = context.id_map.get_size()
        context.min_zoom = (c.SCREEN_HEIGHT - 120) / world_state.map_h

        # The political and cores layers are drawn from map data after loading.
        context.political_map = context.id_map.copy()
        context.cores_map = context.id_map.copy()

    else:
        with open(os.path.join(load_path, "id_map.png"), "rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or not header.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("The map id_map.png must be a PNG image.")
        world_state.map_w, world_state.map_h = struct.unpack(">II", header[16:24])


def _apply_map_defaults(context, map_settings):
    """A new game takes the map's defaults, never a copy in the player's settings."""
    if not session_for(context).selection_mode:
        return
    settings = world_for(context).scenario_settings
    settings.pop(queries.MAP_DEFAULTS_KEY, None)
    defaults = map_settings.get(queries.MAP_DEFAULTS_KEY)
    if isinstance(defaults, dict) and defaults:
        settings[queries.MAP_DEFAULTS_KEY] = copy.deepcopy(defaults)


def _apply_saved_scenario_settings(context, save_meta):
    world_state = world_for(context)
    session_state = session_for(context)
    # 3. OVERRIDE: If we are loading an existing save file, prefer settings from inside the save
    # Do NOT override if we are in selection mode (starting a new scenario), so player UI choices are respected.
    if not session_state.selection_mode:
        # Scenario settings -- including unit/building disables -- only ever
        # apply when starting a NEW scenario. A save already in progress
        # keeps exactly what was baked in at creation, full stop; the Unit /
        # Building Stats editor's current state (whatever it's since been
        # changed to) must never reach back into an already-played save.
        replace_mapping(world_state, "scenario_settings", save_meta["scenario_settings"])
    else:
        # Inject built-in scenario constants that shouldn't be wiped by the user's UI settings
        if "base_days_per_turn" in save_meta["scenario_settings"]:
            world_state.scenario_settings["base_days_per_turn"] = save_meta["scenario_settings"]["base_days_per_turn"]
        if "force_time_appropriate_research" in save_meta["scenario_settings"]:
            world_state.scenario_settings["force_time_appropriate_research"] = save_meta["scenario_settings"]["force_time_appropriate_research"]
    _apply_map_defaults(context, save_meta["scenario_settings"])


def _load_nation_records(context, save_meta, disabled_tech_keys, excluded_unit_types):
    world_state = world_for(context)
    # --- 3. Load Nation Data ---
    replace_mapping(world_state, "nation_data", save_meta["nation_data"])
    # Empty saved records refer to the shared country catalog.
    queries.merge_country_templates(world_state.nation_data)

    for nation in world_state.nation_data.values():
        for key in ("production", "deployments"):
            if key in nation:
                nation[key] = [entry for entry in nation[key] if entry.get("unit") not in excluded_unit_types]
        if "custom_production_units" in nation:
            nation["custom_production_units"] = [unit for unit in nation["custom_production_units"]
                                                  if unit not in excluded_unit_types]
        for unit in excluded_unit_types:
            nation.get("stockpile", {}).pop(unit, None)

    # including the countries' political and economic positions.
    if queries.get_scenario_flag("disable_factions", c.DEFAULT_DISABLE_FACTIONS, world_state.scenario_settings):
        for c_name, c_data in world_state.nation_data.items():
            c_data["faction"] = ""

    if queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE, world_state.scenario_settings):
        playable_nations = [n for n in world_state.nation_data.keys() if queries.is_playable(n, world_state.nation_data)]
        for c_name in playable_nations:
            c_data = world_state.nation_data[c_name]
            c_data["faction"] = ""
            if "master" in c_data:
                c_data["master"] = ""
            c_data["puppets"] = []
            c_data["at_war_with"] = [other for other in playable_nations if other != c_name]

    if disabled_tech_keys:
        # Every country template starts with a handful of techs pre-researched
        # (e.g. "infantry_type": 1, so basic Infantry is buildable turn one) --
        # if one of those is now disabled, that stale level has to go too, or
        # code that resolves "current researched year" from it (e.g.
        # get_infantry_family_year) falls back to a phantom unit name that was
        # just deleted from the library.
        for nation in world_state.nation_data.values():
            research = nation.get("research")
            if research:
                for key in disabled_tech_keys:
                    research.pop(key, None)


def _restore_session_properties(context, save_meta):
    world_state = world_for(context)
    session_state = session_for(context)
    focus_trees.restore_trees(world_state, save_meta)
    # --- 4. Set Player/Map Properties ---
    session_state.player_country = _saved_player_view(save_meta)
    world_state.loop_map = save_meta["loop_map"]
    world_state.default_research = save_meta["default_research"]
    world_state.script_variables = save_meta["script_variables"]
    world_state.global_rules = save_meta["global_rules"]

    world_state.time_manager = TimeHandler(start_year=save_meta["date"]["year"])
    world_state.time_manager.hour = save_meta["date"]["hour"]
    world_state.time_manager.day = save_meta["date"]["day"]
    world_state.time_manager.month_index = save_meta["date"]["month"]
    world_state.time_manager.total_turns = save_meta["date"]["total_turns"]



def _province_owner(province):
    return c.WATER_MAPPING.get(province.get("terrain", "plains"), province.get("owner", "None"))


def _load_provinces(context, raw_map_data, save_meta, disabled_units, excluded_unit_types):
    world_state = world_for(context)
    # --- 5. Province Processing ---
    replace_mapping(world_state, "raw_json_data", raw_map_data)

    # Saves store province state in map_data.json. A history snapshot carries
    # its turn's province state, which goes over it.
    if "provinces" in save_meta:
        queries.overlay_saved_province_data(
            world_state.raw_json_data, save_meta["provinces"])

    for k, v in world_state.raw_json_data.items():
        color_tuple = tuple(map(int, k.strip("()").split(",")))

        v["owner"] = _province_owner(v)
        # Hours keep this in step with the owner (turn_processor.run_hour).
        v["_turn_start_owner"] = v["owner"]

        v["cores"] = v.get("cores", [])
        # Remove disabled units from provinces and transport cargo.
        queries.remove_units_of_families(v, disabled_units, excluded_types=excluded_unit_types)

        v["json_key"], v["map_color"] = k, color_tuple

        world_state.map_data[color_tuple] = v
        world_state.id_to_province[v["id"]] = v


def _load_factions(context, save_meta):
    world_state = world_for(context)
    # Runs before the pre-war maps below, which are built off the rosters.
    faction_records.restore(context, save_meta["factions"])
    if (queries.get_scenario_flag("disable_factions", c.DEFAULT_DISABLE_FACTIONS, world_state.scenario_settings)
            or queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE, world_state.scenario_settings)):
        world_state.factions.clear()
        faction_records.project(context)

    # Init Pre-War Maps for Factions starting at war
    for record in world_state.factions.values():
        fac = record["name"]
        if not record["pre_war_borders"] and queries.is_faction_at_war(fac, world_state.nation_data):
            queries.save_faction_pre_war_map(fac, world_state.map_data, world_state.nation_data)
    # And for countries outside factions starting at war, so white peace and
    # capitulation know their borders too.
    for country, record in world_state.nation_data.items():
        if (isinstance(record, dict) and record.get("at_war_with")
                and not queries.get_country_faction(country, world_state.nation_data)
                and country not in world_state.nation_data.get("WAR_PRE_MAPS", {})):
            world_state.nation_data.setdefault("WAR_PRE_MAPS", {})[country] = {
                str(province["id"]): country for province in world_state.map_data.values()
                if province.get("owner") == country}


def load_map_asset_steps(context, load_path, *, load_presentation=True):
    return LoadingSteps(
        _load_map_asset_steps(context, load_path, load_presentation=load_presentation),
        map_asset_loading_step_count(load_path))


def _load_map_asset_steps(context, load_path, *, load_presentation=True):
    """Load the world in stages so a loading screen can report progress."""
    yield "Preparing Map..."
    world_state = world_for(context)
    session_state = session_for(context)
    _clear_loaded_world(context)

    _store_scenario_settings(context)

    load_path = _resolve_load_path(load_path)

    yield "Loading Map Images..."
    _load_map_images(context, load_path, load_presentation)

    # 2. Read the save before any of it is used.
    yield "Reading Game Data..."
    save_meta, raw_map_data, history = read_save_files(load_path)
    yield "Preparing Game Data..."
    restore_scenario_metadata(context, save_meta)

    _apply_saved_scenario_settings(context, save_meta)

    # Active libraries and indexes belong to this world.
    yield "Preparing Libraries..."
    runtime = rebuild(context)
    unit_lib = runtime.libraries["unit_library"]
    tech_tree = runtime.libraries["tech_tree"]
    disabled_tech_keys = runtime.disabled_tech_keys
    excluded_unit_types = runtime.excluded_bombardment_types
    disabled_units = set(queries.get_category_setting(world_state.scenario_settings, "unit_disabled", []))

    replace_mapping(world_state, "history", history)

    if context.history_turn is not None:
        _apply_history_snapshot(save_meta, world_state.history, context.history_turn)

    yield "Loading Countries..."
    _load_nation_records(context, save_meta, disabled_tech_keys, excluded_unit_types)

    _load_default_images(context, scrub_images=load_presentation)
    # --- THE FIX: Use .get() with a fallback color ---
    context.nation_colors = country_io.nation_colors_from(world_state.nation_data)

    _restore_session_properties(context, save_meta)

    yield "Loading Provinces..."
    _load_provinces(context, raw_map_data, save_meta, disabled_units, excluded_unit_types)

    # Units always take their stats from the active library.
    yield "Preparing Units..."
    queries.refresh_unit_stats(world_state.map_data, world_state.nation_data, unit_lib)
    yield "Preparing Diplomacy..."
    _load_factions(context, save_meta)

    # --- AUTO NAME STARTING UNITS ---
    unit_counters = {}
    for prov in world_state.map_data.values():
        for unit in prov.get("units", []):
            if not unit.get("custom_name"):
                unit["custom_name"] = queries.generate_unit_custom_name(unit, unit_counters, context=context)

    # --- FORCE TIME-APPROPRIATE RESEARCH ---
    # Only when actually starting a fresh game from a scenario (selection_mode) --
    # never on a save already in progress, where research has since moved on
    # through normal play.
    if session_state.selection_mode and queries.get_scenario_flag(
            "force_time_appropriate_research", c.DEFAULT_FORCE_TIME_APPROPRIATE_RESEARCH,
            world_state.scenario_settings):
        queries.apply_time_appropriate_research_to_map(context, world_state.time_manager.year)
