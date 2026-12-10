"""Map folders: reading and writing their JSON files, loading a map into a world, and saving one."""

import asyncio
import copy
from datetime import datetime
import json
import os
from pathlib import Path
import struct
import traceback

import pygame

import data.constants as c
from data import queries
from data import starting_defaults
from data.platform import LoadingSteps
from data.runtime_rules import rebuild
from data.state_access import world_for, session_for, replace_mapping
from map_logic import decisions, focus_trees
from map_logic.diplomacy import faction_records
from data.game_state import TimeHandler


# --- JSON files ---

def read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def read_metadata(folder):
    return read_json(Path(folder) / "meta.json")


def read_provinces(folder):
    path = Path(folder) / "map_data.json"
    try:
        return read_json(path)
    except FileNotFoundError:
        raise FileNotFoundError(f"CRITICAL: map_data.json is missing from {folder}") from None


def read_map_files(folder):
    return read_metadata(folder), read_provinces(folder)


def write_json(folder, name, value):
    with (Path(folder) / name).open("w", encoding="utf-8") as stream:
        stream.write(dump_save_text(value))


def dump_save_text(obj):
    """Serialize save and map JSON readably without one line per value.

    Nested dicts and non-flat lists are indented by SAVE_INDENT spaces. Flat
    primitive lists stay on one line. json.loads reads the same value as from
    json.dumps(obj).
    """
    return _save_text(obj, 0)


# json.dumps builds a new encoder for each call with non-default separators.
_LINE_ENCODER = json.JSONEncoder(separators=(", ", ": "))


def _save_key(key):
    """Write a dictionary key as json.dumps does."""
    if isinstance(key, str):
        return json.dumps(key)
    if key is None or isinstance(key, (bool, int, float)):
        return json.dumps(json.dumps(key))
    raise TypeError(f"keys must be str, int, float, bool or None, not {type(key).__name__}")


def _save_text(value, depth):
    """Format one value, keeping flat primitive lists on one line."""
    if not isinstance(value, (dict, list, tuple)) or not value:
        return json.dumps(value)
    if isinstance(value, (list, tuple)) and all(not isinstance(item, (dict, list, tuple)) for item in value):
        return _LINE_ENCODER.encode(value)
    if isinstance(value, dict):
        opening, closing = "{", "}"
        items = [_save_key(key) + ": " + _save_text(item, depth + 1) for key, item in value.items()]
    else:
        opening, closing = "[", "]"
        items = [_save_text(item, depth + 1) for item in value]
    indent = " " * (c.SAVE_INDENT * depth)
    separator = ",\n" + indent + " " * c.SAVE_INDENT
    return opening + separator[1:] + separator.join(items) + "\n" + indent + closing


# --- Loading ---

# Each yield in _load_map_asset_steps starts one stage. Keep these totals with that pipeline.
MAP_ASSET_LOADING_STAGES = 9


def read_scenario_country_selection(load_path):
    """Read the nations and playable recommendations needed by the setup screen."""
    save_meta = read_metadata(load_path)
    if not isinstance(save_meta, dict):
        raise ValueError("meta.json must contain an object.")
    metadata = queries.normalized_scenario_metadata(save_meta.get("scenario_metadata", {}))
    entries = metadata.get("interesting_countries", [])
    if not entries:
        return {}, []

    map_data = read_provinces(load_path)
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


def _clear_loaded_world(context):
    world_state = world_for(context)
    # Ensure no residual data from a previous map persists during the load
    replace_mapping(world_state, "map_data", {})
    replace_mapping(world_state, "id_to_province", {})
    replace_mapping(world_state, "nation_data", {})
    world_state.factions = {}
    replace_mapping(world_state, "raw_json_data", {})
    replace_mapping(world_state, "scenario_metadata", {})
    world_state.default_focus_tree = {}
    world_state.default_decisions = {}


def _store_scenario_settings(context):
    world_state = world_for(context)
    # The starting rules, which a save's own settings replace later.
    replace_mapping(world_state, "scenario_settings", starting_defaults.get_starting_default("scenario_settings"))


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
        context.id_map = pygame.image.load(os.path.join(load_path, "id_map.png")).convert()

        # --- ADD THIS: Update map dimensions and camera constraints ---
        world_state.map_w, world_state.map_h = context.id_map.get_size()
        context.min_zoom = (c.SCREEN_HEIGHT - 120) / world_state.map_h

        # These layers are replaced by rendered surfaces before they are shown.
        context.terrain_map = context.political_map = context.cores_map = context.id_map

    else:
        with open(os.path.join(load_path, "id_map.png"), "rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or not header.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("The map id_map.png must be a PNG image.")
        world_state.map_w, world_state.map_h = struct.unpack(">II", header[16:24])


def _apply_saved_scenario_settings(context, save_meta):
    world_state = world_for(context)
    if session_for(context).selection_mode:
        # A new game plays by the map's rules (set in the map editor); what the
        # map leaves out keeps its starting default.
        world_state.scenario_settings.update(copy.deepcopy(save_meta["scenario_settings"]))
    else:
        # A save keeps the rules it was started with.
        replace_mapping(world_state, "scenario_settings", save_meta["scenario_settings"])


def _load_nation_records(context, save_meta, disabled_tech_keys):
    world_state = world_for(context)
    # --- 3. Load Nation Data ---
    replace_mapping(world_state, "nation_data", save_meta["nation_data"])
    # Empty saved records refer to the shared country catalog.
    queries.merge_country_templates(world_state.nation_data)

    if disabled_tech_keys:
        # Every country template starts with a handful of techs pre-researched
        # (e.g. "infantry_type": 1, so basic Infantry is buildable from the start) --
        # if one of those is now disabled, that stale level has to go too, or
        # code that resolves the current equipment year still sees the removed
        # technology as researched.
        for nation in world_state.nation_data.values():
            research = nation.get("research")
            if research:
                for key in disabled_tech_keys:
                    research.pop(key, None)


def _restore_session_properties(context, save_meta):
    world_state = world_for(context)
    session_state = session_for(context)
    focus_trees.restore_trees(world_state, save_meta)
    decisions.restore_decisions(world_state, save_meta)
    queries.validate_generals(world_state.nation_data)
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
    world_state.time_manager.elapsed_days = save_meta["date"]["elapsed_days"]



def _province_owner(province):
    return c.WATER_MAPPING.get(province.get("terrain", "plains"), province.get("owner", "None"))


def _load_provinces(context, raw_map_data, save_meta, disabled_units):
    world_state = world_for(context)
    # --- 5. Province Processing ---
    replace_mapping(world_state, "raw_json_data", raw_map_data)

    # Saves store province state in map_data.json. Province state in
    # meta.json, where a scenario keeps it, goes over it.
    if "provinces" in save_meta:
        queries.overlay_saved_province_data(
            world_state.raw_json_data, save_meta["provinces"])

    for k, v in world_state.raw_json_data.items():
        color_tuple = queries.province_color_from_key(k)

        v["owner"] = _province_owner(v)
        # Hours keep this in step with the owner (day_processor.run_hour).
        v["_hour_start_owner"] = v["owner"]

        v["cores"] = v.get("cores", [])
        # Remove disabled units from provinces and transport cargo.
        queries.remove_units_of_families(v, disabled_units)

        v["map_color"] = color_tuple

        world_state.map_data[color_tuple] = v
        world_state.id_to_province[v["id"]] = v


def _load_factions(context, save_meta):
    world_state = world_for(context)
    # Runs before the pre-war maps below, which are built off the rosters.
    faction_records.restore(context, save_meta["factions"])

    # Init Pre-War Maps for Factions starting at war
    for record in world_state.factions.values():
        fac = record["name"]
        if not record["pre_war_borders"] and queries.is_faction_at_war(fac, world_state.nation_data):
            queries.save_faction_pre_war_map(fac, world_state.map_data, world_state.nation_data)
    # And for countries outside factions starting at war, so white peace and
    # capitulation know their borders too.
    war_maps = world_state.nation_data.get("WAR_PRE_MAPS")
    for country, record in list(world_state.nation_data.items()):
        if (isinstance(record, dict) and record.get("at_war_with")
                and not queries.get_country_faction(country, world_state.nation_data)
                and country not in (war_maps or {})):
            if war_maps is None:
                war_maps = world_state.nation_data.setdefault("WAR_PRE_MAPS", {})
            war_maps[country] = {
                str(province["id"]): country for province in world_state.map_data.values()
                if province.get("owner") == country}


def load_map_asset_steps(context, load_path, *, load_presentation=True):
    return LoadingSteps(
        _load_map_asset_steps(context, load_path, load_presentation=load_presentation),
        MAP_ASSET_LOADING_STAGES)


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
    save_meta, raw_map_data = read_map_files(load_path)
    yield "Preparing Game Data..."
    restore_scenario_metadata(context, save_meta)

    _apply_saved_scenario_settings(context, save_meta)

    # Active libraries and indexes belong to this world.
    yield "Preparing Libraries..."
    runtime = rebuild(context)
    unit_lib = runtime.libraries["unit_library"]
    disabled_tech_keys = runtime.disabled_tech_keys
    disabled_units = set(world_state.scenario_settings.get("unit_disabled", []))

    yield "Loading Countries..."
    _load_nation_records(context, save_meta, disabled_tech_keys)

    _load_default_images(context, scrub_images=load_presentation)
    # --- THE FIX: Use .get() with a fallback color ---
    context.nation_colors = queries.nation_colors_from(world_state.nation_data)

    _restore_session_properties(context, save_meta)

    yield "Loading Provinces..."
    _load_provinces(context, raw_map_data, save_meta, disabled_units)
    world_state.movement_geometry = queries.MovementGeometry(world_state)

    # Units always take their stats from the active library.
    yield "Preparing Units..."
    queries.refresh_unit_stats(world_state.map_data, unit_lib)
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
    if session_state.selection_mode and queries.scenario_rule(
            world_state.scenario_settings, "force_time_appropriate_research"):
        queries.apply_time_appropriate_research_to_map(context, world_state.time_manager.year)
    if session_state.selection_mode:
        from data.queries import equipment

        # Divisions placed by the scenario start with their issued equipment.
        for province in world_state.map_data.values():
            for unit in province.get("units", ()):
                if "equipment" not in unit:
                    equipment.fit_unit(unit, queries.get_base_unit_type(unit), unit_lib)
    decisions.start_meter_histories(world_state)


# --- Saving ---

async def save_map_data(self, save_name=None, *, overwrite=False, save_path=None, geometry=None):
    """Saves logical data and visual state. Runs as a background coroutine (see
    data.platform.run_background) so a 'Saving...' screen can be shown instead
    of freezing the window while the files and images are written."""
    try:
        # --- CONDITIONAL PATH LOGIC ---
        if save_path is not None:
            # Only the UI's explicit destination choice bypasses the default roots.
            save_path = os.path.abspath(save_path)
            save_name = os.path.basename(save_path)
            os.makedirs(save_path, exist_ok=overwrite)
        else:
            # Standard Game Save
            if not save_name:
                save_name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            save_path = os.path.join(c.SAVES_DIR, save_name)
            os.makedirs(save_path, exist_ok=True)

        queries.scrub_default_images(self.world.nation_data)

        save_dict = queries.build_save_dict(self)
        self.session.save_stage = 1
        await asyncio.sleep(0)

        write_json(save_path, "meta.json", save_dict)
        self.session.save_stage = 2
        await asyncio.sleep(0)

        # Structural map and current province state, so the save is self-contained.
        if geometry is None:
            geometry = (queries.build_map_data_save(self), self.id_map)
        provinces, id_map = geometry
        write_json(save_path, "map_data.json", provinces)
        self.session.save_stage = 3
        await asyncio.sleep(0)

        # Terrain, political, and cores surfaces are derived from map/province data
        # and regenerated during Map initialization, so only id_map.png is saved.
        pygame.image.save(id_map, os.path.join(save_path, "id_map.png"))
        self.session.save_stage = 4

        self.show_feedback(f"Saved: {save_name} to {save_path}")
        return save_path
    except Exception as e:
        print(f"SAVE FAILED:\n{traceback.format_exc()}")
        self.show_feedback(f"Save failed: {e}")
    finally:
        self.session.is_saving = False
