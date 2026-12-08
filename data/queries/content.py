"""Cached game content and settings: JSON cache, libraries, scenario rules, and time-appropriate research."""

import data.constants as c
import json
import os
from data.game_state import WorldNations
from data.runtime_rules import ActiveLibrary, for_world
from data import starting_defaults
from data import queries


# By mapping the path directly to the cache, we can automate loading and saving!
_JSON_CACHE = {
    "settings": {"path": c.SETTINGS_CONFIG_PATH, "data": None, "default": "settings"},
    "unit_library": {"path": None, "data": None},
    "building_library": {"path": c.BUILDING_DATA_PATH, "data": None},
    "default_decisions": {"path": c.DEFAULT_DECISIONS_PATH, "data": None},
    "tech_tree": {"path": c.RESEARCH_TEMPLATE_PATH, "data": None},
    "country_data": {"path": c.COUNTRIES_DATA_PATH, "data": None},
}


def scenario_has_scripted_events(nation_data):
    """Checks if any nation in the scenario has scripted events."""
    for data in nation_data.values():
        if isinstance(data, dict) and data.get("scripted_events"):
            return True
    return False


def scenario_rule(scenario_settings, name):
    """The single reader for every scenario rule: the world's or the map's
    `scenario_settings` value, or the rule's starting default."""
    if name in scenario_settings:
        return scenario_settings[name]
    return starting_defaults.get_starting_value("scenario_settings", name)


def nation_rule(nation_data, name):
    """A scenario rule for country records. Records without a world use the starting default."""
    return scenario_rule(nation_data.world.scenario_settings if isinstance(nation_data, WorldNations) else {}, name)


def _load_cached_json(cache_key, *, reload=False):
    """Helper function to handle file reading and caching dynamically."""
    cache_obj = queries._JSON_CACHE[cache_key]
    
    if cache_obj["data"] is None or reload:
        if cache_key == "unit_library":
            from data.queries import equipment
            cache_obj["data"] = equipment.build_unit_library()
            return cache_obj["data"]
        file_path = cache_obj["path"]
        if reload:
            with open(file_path, "r", encoding="utf-8") as f:
                cache_obj["data"] = json.load(f)
        elif os.path.exists(file_path):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    cache_obj["data"] = json.load(f)
            except (OSError, ValueError) as e:
                print(f"Error loading {file_path}: {e}")
                cache_obj["data"] = {}
        else:
            default_file = cache_obj.get("default")
            cache_obj["data"] = starting_defaults.get_starting_default(default_file) if default_file else {}
    return cache_obj["data"]


def save_cached_json(cache_key, new_data):
    """Saves data to disk AND updates the cache instantly."""
    cache_obj = queries._JSON_CACHE[cache_key]
    if cache_key in ("unit_library", "tech_tree"):
        queries.invalidate_unit_metadata()
    cache_obj["data"] = new_data
    if cache_obj["path"] is None:
        return
    try:
        with open(cache_obj["path"], "w", encoding="utf-8") as f:
            json.dump(new_data, f, indent=c.LIBRARY_JSON_INDENT)
    except Exception as e:
        print(f"Error saving {cache_obj['path']}: {e}")


def _game_library(name, context):
    # No-context callers edit or inspect default content, never an active world.
    if isinstance(context, ActiveLibrary):
        return context.runtime_rules.libraries[name]
    if context is None or isinstance(context, dict) and not isinstance(context, WorldNations):
        return _load_cached_json(name)
    return for_world(context).libraries[name]


def get_unit_library(context=None): return _game_library("unit_library", context)


def get_building_library(context=None): return _game_library("building_library", context)


def get_tech_tree(context=None): return _game_library("tech_tree", context)


def get_country_data(): return _load_cached_json("country_data")


def get_default_decisions(): return _load_cached_json("default_decisions")


#: Fallback portrait -- the game's original default look.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")


def get_research_years(*, context=None):
    """Copy equipment research dates for saves and snapshots."""
    tree = queries.get_tech_tree(context)
    return {key: list(tree[key]["years"]) for key in c.DATED_UNIT_RESEARCH_TRACKS if key in tree}


def get_time_appropriate_research(start_year, *, context=None):
    """Calculates time-appropriate research level mapping for a given start year."""
    struct = queries.get_tech_tree(context)
    research = {}
    for tech, entry in struct.items():
        inclusive = (tech in c.DATED_UNIT_RESEARCH_TRACKS
                     or entry.get("category") == "INFANTRY"
                     or start_year == c.START_YEAR)
        level = sum(year < start_year or (inclusive and year == start_year) for year in entry["years"])
        if tech == "infantry_type":
            level = max(1, level)
        research[tech] = level
    return research
