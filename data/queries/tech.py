"""Technology and research queries, unit unlock lookups, and research-edit previews."""

import copy
from collections import Counter
import data.constants as c
from data.state_access import world_for, session_for
from data.queries.content import get_time_appropriate_research
from data.queries.unit_info import (
    get_unit_research_year,
    get_unit_research_requirement,
)
from data import queries


_INFANTRY_EFFECT_LABELS = {
    "organization": "Organization +{}",
    "soldier_health": "Soldier health +{}",
    "rifle_output": "Rifle production +{}%",
    "soldier_attack": "Soldier attack +{}",
    "training_days_saved": "Training time −{}d",
}


def apply_time_appropriate_research_to_map(context, year):
    """Overwrites the map default and every living nation's research with the
    time-appropriate levels for `year`.

    Shared by the research editor's manual toggle and the date editor's
    auto-recompute (when "force_time_appropriate_research" is on), so the two
    can't drift into computing this differently.
    """
    world_state = world_for(context)
    time_app_res = get_time_appropriate_research(year, context=context)
    world_state.default_research = time_app_res.copy()
    for cid in queries.get_living_nations(world_state.map_data):
        world_state.nation_data[cid]["research"] = time_app_res.copy()
    queries.refresh_unit_stats(context)
    return time_app_res


def get_tech_display_name(tech_key, *, context=None):
    """Keep research labels independent of stable save/protocol IDs."""
    return queries.get_tech_tree(context).get(tech_key, {}).get("display_name", tech_key.replace("_", " ").title())


def get_unit_unlock_index(context=None):
    """Map (tech, level) to the unit names that level unlocks.

    One pass over the unit library. A caller that lists many techs, such as the
    research screen, builds this once and passes it to get_tech_unlocks instead
    of making that function scan every unit for every tech.
    """
    library = queries.get_unit_library(context)
    index = {}
    for name in library:
        requirement = get_unit_research_requirement(name, library, context=context)
        if requirement[0] in c.DATED_UNIT_RESEARCH_TRACKS:
            index.setdefault(requirement, []).append(name)
    return index


def get_tech_unlocks(tech_key, level, *, context=None, unit_unlocks=None):
    """Returns a list of strings detailing what this tech unlocks.

    `unit_unlocks` is an optional get_unit_unlock_index result for the same context.
    """
    if unit_unlocks is None:
        unit_unlocks = get_unit_unlock_index(context)
    unlocks = []
    if tech_key == "submarine":
        unlocks.append("Invisible to neutral/enemy nations unless engaged in active combat")
    effects = queries.get_tech_tree(context).get(tech_key, {}).get("infantry_bonus", {})
    unlocks.extend(_INFANTRY_EFFECT_LABELS[key].format(amount) for key, amount in effects.items())

    unlocks.extend(unit_unlocks.get((tech_key, level), ()))

    return unlocks


def get_infantry_research_bonuses(country, tech_tree):
    """Collect the bonuses from a country's finished infantry projects."""
    bonuses = Counter()
    for key, level in country.get("research", {}).items():
        if level > 0:
            bonuses.update(tech_tree.get(key, {}).get("infantry_bonus", {}))
    return bonuses


def get_upgrade_target(unit_type, player_research, unit_library, tech_tree, *, context=None):
    """Return the researched equipment stage or tier within the current family."""
    current = queries.get_unit_metadata(unit_type, unit_library, context=context)
    if current["tier_order"] <= 0:
        return None
    track = current["research"]["tech"]
    yearly = ("year" in current["research"] or
              any("minimum_year" in requirement for requirement in current["requirements"]))
    target = (get_unit_research_year(track, player_research, tech_tree) if yearly
              else player_research.get(track, 0))
    if target is None or target <= 0:
        return None
    for name in unit_library:
        metadata = queries.get_unit_metadata(name, unit_library, context=context)
        if metadata["family"] != current["family"] or metadata["tier_order"] <= current["tier_order"]:
            continue
        level = metadata["tier_order"] if yearly else metadata["research"].get("level", 1)
        if level == target:
            return name
    return None


def get_infantry_research_order(tech_tree):
    """List equipment levels and bonus projects in their timeline order."""
    steps = [(year, "infantry_type", level)
             for level, year in enumerate(tech_tree.get("infantry_type", {}).get("years", ()), start=1)]
    steps.extend((tech["years"][0], key, 1)
                 for key, tech in tech_tree.items() if "infantry_bonus" in tech)
    return [(key, level) for _, key, level in sorted(steps, key=lambda step: step[0])]


def missing_research_prerequisite(tech_key, level, research, tech_tree):
    """Return the first outstanding step before an infantry project, if any."""
    if tech_key != "infantry_type" and "infantry_bonus" not in tech_tree.get(tech_key, {}):
        return None
    order = get_infantry_research_order(tech_tree)
    node = (tech_key, level)
    if node not in order:
        return None
    return next(((key, tier) for key, tier in order[:order.index(node)] if research.get(key, 0) < tier), None)


def research_start_error(tech_name, tech_tree, research):
    """Return why a country cannot add the next level to its research queue."""
    tech = tech_tree.get(tech_name)
    if not isinstance(tech, dict):
        return "Unknown research technology."
    current_level = research.get(tech_name, 0)
    if not isinstance(current_level, int) or current_level < 0:
        return "Invalid research level."
    if current_level >= tech.get("max_lvl", 0):
        return "That research is already complete."
    cost = tech.get("cost")
    if not isinstance(cost, (int, float)) or cost <= 0:
        return "Invalid research technology."
    if missing_research_prerequisite(tech_name, current_level + 1, research, tech_tree):
        return "Research requirements are still unmet."
    return ""


def canonical_research_selection(country_data, requested, tech_tree=None, *, context=None):
    """Preview an ordered selection using the country's progress."""
    if (not isinstance(requested, list) or len(requested) > c.RESEARCH_SLOTS or
            any(not isinstance(tech, str) for tech in requested) or len(set(requested)) != len(requested)):
        raise ValueError("Invalid research selection.")
    if not isinstance(country_data, dict):
        raise ValueError("Unknown country research selection.")
    tech_tree = queries.get_tech_tree(context) if tech_tree is None else tech_tree
    research = country_data.get("research", {})
    if not isinstance(research, dict):
        raise ValueError("Invalid authoritative research data.")
    current_queue = country_data.get("research_queue", [])
    if not isinstance(current_queue, list):
        raise ValueError("Invalid authoritative research queue.")
    running = {project["tech_name"]: project for project in current_queue
               if isinstance(project, dict) and isinstance(project.get("tech_name"), str)}
    progress = copy.deepcopy(country_data.get("research_progress", {}))
    if not isinstance(progress, dict):
        progress = {}

    # Paused projects keep their remaining points.
    for tech_name, project in running.items():
        if tech_name not in requested:
            remaining = project.get("points_remaining", tech_tree.get(tech_name, {}).get("cost", 0))
            if isinstance(remaining, (int, float)) and remaining >= 0:
                progress[tech_name] = remaining

    projects = []
    for tech_name in requested:
        tech = tech_tree.get(tech_name)
        if not isinstance(tech, dict):
            raise ValueError("Unknown research technology.")
        if tech_name in running:
            # Running projects keep both their remaining points and any other recorded fields.
            project = copy.deepcopy(running[tech_name])
        else:
            error = research_start_error(tech_name, tech_tree, research)
            if error:
                raise ValueError(error)
            cost = tech["cost"]
            remaining = progress.get(tech_name, cost)
            if not isinstance(remaining, (int, float)) or remaining < 0:
                remaining = cost
            project = {"tech_name": tech_name, "points_remaining": remaining}
        progress.pop(tech_name, None)
        projects.append(project)
    return {"projects": projects, "research_progress": progress}


def edited_research_levels(research, tech_key, level, researched, tech_tree=None, *, context=None):
    """Set a technology to at least `level` (researched) or below it, without changing the input."""
    tree = queries.get_tech_tree(context) if tech_tree is None else tech_tree
    if not isinstance(tech_key, str) or tech_key not in tree:
        raise ValueError("This technology is not available in this map.")
    if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= tree[tech_key]["max_lvl"]:
        raise ValueError("Choose a technology level within this map's research tree.")
    current = research.get(tech_key, 0)
    if researched is None:
        researched = current < level
    result = dict(research)
    result[tech_key] = max(current, level) if researched else min(current, level - 1)
    order = get_infantry_research_order(tree)
    node = (tech_key, level)
    if node in order:
        index = order.index(node)
        if researched:
            for key, tier in order[:index]:
                result[key] = max(result.get(key, 0), tier)
        else:
            for key, tier in order[index + 1:]:
                if result.get(key, 0) >= tier:
                    result[key] = tier - 1
    return result


def can_edit_country_research(context, country_id):
    """Allow direct research changes in a permitted spectator game."""
    world_state = world_for(context)
    session_state = session_for(context)
    return bool(session_state.player_country == "Spectator"
                and isinstance(country_id, str)
                and country_id in world_state.nation_data
                and country_id in queries.get_living_nations(world_state.map_data))


RESEARCH_EDIT_FIELDS = ("research", "research_queue", "research_progress", "current_research")


def country_research_edit_state(country):
    """Copy research fields without retaining references to the live country."""
    return {key: copy.deepcopy(country[key]) for key in RESEARCH_EDIT_FIELDS if key in country}


def preview_country_research_edit(country, tech_key, level, *, context=None):
    """Return changed research fields and the projects whose progress is discarded."""
    country = country_research_edit_state(country)
    research = country.get("research", {})
    tree = queries.get_tech_tree(context)
    result = edited_research_levels(research, tech_key, level, None, tree, context=context)
    changed = {key for key in result if result[key] != research.get(key, 0)}
    research = country.setdefault("research", {})
    research.update(result)
    invalidated = set(changed)
    pending = {project["tech_name"] for project in country.get("research_queue", [])}
    pending.update(country.get("research_progress", {}))
    current_research = country.get("current_research")
    if isinstance(current_research, str):
        pending.add(current_research)
    for key in pending:
        level = research.get(key, 0)
        if key in tree and (level >= tree[key]["max_lvl"]
                            or missing_research_prerequisite(key, level + 1, research, tree)):
            invalidated.add(key)
    if "research_queue" in country:
        country["research_queue"][:] = [project for project in country["research_queue"]
                                        if project["tech_name"] not in invalidated]
    for key in invalidated:
        country.get("research_progress", {}).pop(key, None)
    if isinstance(current_research, str) and current_research in invalidated:
        country["current_research"] = None
    return country, invalidated & pending


def _apply_country_research_state(country, state):
    """Apply research fields while preserving existing dictionary and list references."""
    for key in RESEARCH_EDIT_FIELDS:
        if key not in state:
            continue
        value = copy.deepcopy(state[key])
        current = country.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            current.clear()
            current.update(value)
        elif isinstance(current, list) and isinstance(value, list):
            current[:] = value
        else:
            country[key] = value


def _apply_country_research_edit(context, country_id, country, draft):
    tree = queries.get_tech_tree(context)
    before = get_infantry_research_bonuses(country, tree)
    _apply_country_research_state(country, draft)
    if before != get_infantry_research_bonuses(country, tree):
        queries.refresh_unit_stats(context, country_id=country_id)


def confirm_country_research_edit(context, country_id, original, draft):
    """Save a permitted spectator draft only if the live research is unchanged."""
    world_state = world_for(context)
    session_state = session_for(context)
    if (session_state.player_country != "Spectator"
            or not can_edit_country_research(context, country_id)):
        raise ValueError("Research editing requires a permitted local spectator.")
    country = world_state.nation_data[country_id]
    if country_research_edit_state(country) != original:
        raise ValueError("Country research changed while editing. Cancel and reopen this country's research.")
    _apply_country_research_edit(context, country_id, country, draft)


def set_country_research_level(context, country_id, tech_key, level):
    """Set one country's research to an exact level and return discarded projects."""
    tech = queries.get_tech_tree(context).get(tech_key)
    if tech is None:
        raise ValueError("This technology is not available in this map.")
    if type(level) is not int or not 0 <= level <= tech["max_lvl"]:
        raise ValueError(f"Choose a research level from 0 to {tech['max_lvl']}.")
    country = world_for(context).nation_data[country_id]
    current = country.get("research", {}).get(tech_key, 0)
    if current == level:
        return set()
    # To lower a track, remove the first completed level above the desired one.
    changed_level = level if level > current else level + 1
    draft, discarded = preview_country_research_edit(country, tech_key, changed_level, context=context)
    _apply_country_research_edit(context, country_id, country, draft)
    return discarded


def get_exact_year(time_manager):
    """Calculates the exact fractional year based on the game's 360-day calendar."""
    return time_manager.year + (time_manager.month_index / 12.0) + (time_manager.day / 360.0)


def get_research_multiplier(current_exact_year, target_year):
    """Calculates the ahead-of-time penalty multiplier."""
    years_ahead = target_year - current_exact_year
    if years_ahead > 0:
        return 0.5 ** years_ahead
    return 1.0


def get_unmodified_research_points():
    """Standard research points per slot per day."""
    return c.BASE_RESEARCH_POINTS_PER_DAY


def get_base_research_points(nation_data, country_id):
    """Normal points per slot per day before project-specific modifiers."""
    country = nation_data.get(country_id, {}) if isinstance(nation_data, dict) else {}
    factor = max(0.0, 1.0 + queries.get_national_modifier(country, "research_speed"))
    return get_unmodified_research_points() * factor


def get_project_research_rate(base_points, nation_data, country_id, tech_name, level):
    """An on-time project's normal rate, including completed faction research."""
    return base_points * (1.0 + queries.get_faction_research_bonus(country_id, tech_name, level, nation_data))


def get_normal_research_progress(nation_data, country_id, tech_tree, current_year):
    """Calculate each queued project's regular progress for the day."""
    country = nation_data[country_id]
    levels = country.get("research", {})
    base_points = get_base_research_points(nation_data, country_id)
    progress = {}
    for project in country.get("research_queue", []):
        tech_name = project["tech_name"]
        level = levels.get(tech_name, 0)
        years = tech_tree.get(tech_name, {}).get("years", [1850])
        target_year = years[min(level, len(years) - 1)]
        rate = get_project_research_rate(base_points, nation_data, country_id, tech_name, level + 1)
        progress[tech_name] = rate * get_research_multiplier(current_year, target_year)
    return progress


def has_free_research_slots(nation, nation_data):
    """Returns True if the nation is researching fewer than c.RESEARCH_SLOTS techs."""
    # Prevent the research notification from popping up for the Spectator or Ocean
    if nation in c.UNPLAYABLE_NATIONS:
        return False

    queue = nation_data.get(nation, {}).get("research_queue", [])
    return len(queue) < c.RESEARCH_SLOTS
