"""Save-dictionary builders."""

import copy
from datetime import datetime
from data import game_version
from data.state_access import session_for, world_for
from data.queries.countries import INTERESTING_COUNTRY_RANKS


def normalized_scenario_metadata(metadata):
    """Copy optional scenario information and normalize any country recommendations."""
    if not isinstance(metadata, dict):
        raise ValueError("Scenario metadata must be an object.")
    result = copy.deepcopy(metadata)
    for key in ("author", "description"):
        value = result.setdefault(key, "")
        if not isinstance(value, str):
            raise ValueError(f"Scenario {key} must be text.")
    if "interesting_countries" in result:
        result["interesting_countries"] = normalized_interesting_countries(result["interesting_countries"])
    return result


def normalized_interesting_countries(value):
    """Copy recommendations with valid country IDs and ranks, keeping one per country."""
    entries, listed = [], set()
    for entry in value if isinstance(value, list) else ():
        if (not isinstance(entry, dict) or not isinstance(entry.get("country"), str) or not entry["country"]
                or entry["country"] in listed or entry.get("rank") not in INTERESTING_COUNTRY_RANKS):
            continue
        description = entry.get("description")
        entries.append(dict(copy.deepcopy(entry), description=description if isinstance(description, str) else ""))
        listed.add(entry["country"])
    return entries


def serialize_map_provinces(provinces):
    """Copy province records for disk. The object key carries the map color."""
    return {
        key: copy.deepcopy({field: value for field, value in data.items() if field not in ("map_color", "json_key")})
        for key, data in provinces.items()
    }


def build_map_data_save(context):
    """Return a self-contained map snapshot with current province state, including
    the structural and unknown fields attached to each live province."""
    return serialize_map_provinces(world_for(context).raw_json_data)


def build_save_dict(context):
    """Build disk metadata. The province records go in map_data.json."""
    world_state = world_for(context)
    session_state = session_for(context)
    scenario_settings = world_state.scenario_settings or {}

    save_dict = {
        "generated_at": datetime.now().isoformat(),
        "version": game_version.read_build_version()[0],
        "date": {
            "hour": world_state.time_manager.hour,
            "day": world_state.time_manager.day,
            "month": world_state.time_manager.month_index,
            "year": world_state.time_manager.year,
            "elapsed_days": world_state.time_manager.elapsed_days
        },
        "loop_map": world_state.loop_map,
        "player_country": session_state.player_country,
        "scenario_settings": scenario_settings,
        "scenario_metadata": normalized_scenario_metadata(world_state.scenario_metadata),
        "script_variables": world_state.script_variables,
        "default_research": world_state.default_research,
        "factions": copy.deepcopy(world_state.factions),
        "war_pre_maps": copy.deepcopy(world_state.war_pre_maps),
    }
    if world_state.default_focus_tree:
        save_dict["default_focus_tree"] = copy.deepcopy(world_state.default_focus_tree)
    if world_state.default_decisions:
        save_dict["default_decisions"] = copy.deepcopy(world_state.default_decisions)
    save_dict["nation_data"] = dict(world_state.nation_data)
    return save_dict
