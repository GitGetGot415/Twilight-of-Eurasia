"""Technology and research queries, unit unlock lookups, and research-edit previews."""

import copy
import data.constants as c
from data.state_access import world_for, session_for
from data.queries.content import get_time_appropriate_research
from data.queries.unit_info import (
    get_unit_research_year,
    get_unit_research_requirement,
)
from data import queries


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
    for target_key, target_level in get_tech_level_gate_unlocks(tech_key, level, context=context):
        name = get_tech_display_name(target_key, context=context)
        unlocks.append(f"Research prerequisite: {name}, level {target_level}")
    if tech_key == "submarine":
        unlocks.append("Invisible to neutral/enemy nations unless engaged in active combat")

    unlocks.extend(unit_unlocks.get((tech_key, level), ()))

    return unlocks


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


REQ_GROUP_KEYS = ("OR", "AND")


def get_tech_level_gate_unlocks(tech_key, level, *, context=None):
    """Return first research levels and added level gates that name this technology level."""
    unlocks = []
    for key, data in queries.get_tech_tree(context).items():
        gates = [(1, data.get("req", {}))]
        gates.extend((int(target), reqs) for target, reqs in data.get("level_reqs", {}).items())
        for target, requirements in gates:
            if ((key, target) not in unlocks
                    and any(dependency == tech_key and tech_requirement_level(required, target) == level
                            for dependency, required in queries.walk_tech_requirements(requirements))):
                unlocks.append((key, target))
    return unlocks


def get_tech_requirements(tech_data, target_level=1):
    """Combine base requirements with gates at or below the target level."""
    requirements = [tech_data.get("req", {})]
    requirements.extend(reqs for level, reqs in tech_data.get("level_reqs", {}).items()
                        if int(level) <= target_level)
    requirements = [reqs for reqs in requirements if reqs]
    if not requirements:
        return {}
    return requirements[0] if len(requirements) == 1 else {"AND": requirements}


def tech_requirement_level(value, target_level):
    """Resolve a fixed prerequisite level or a MATCH_LEVEL expression."""
    if isinstance(value, str) and value.startswith("MATCH_LEVEL"):
        offset = value[len("MATCH_LEVEL"):]
        return target_level + (int(offset) if offset else 0)
    return value


def check_tech_requirements(res_levels, reqs, target_lvl=1):
    """Centralized tech requirement checker.

    A plain {tech: lvl, ...} mapping means every entry has to be met. "OR" and
    "AND" each take a LIST of such mappings and may be nested inside each other:
        {"AND": [{"heavy_tank": 4}, {"OR": [{"light_tank": 1}, {"armored_car": 1}]}]}
    Anything that is not a group key is read as a tech name.
    """
    if not reqs: return True

    if "OR" in reqs:
        return any(check_tech_requirements(res_levels, sub, target_lvl) for sub in reqs["OR"])
    if "AND" in reqs:
        return all(check_tech_requirements(res_levels, sub, target_lvl) for sub in reqs["AND"])
    return all(res_levels.get(k, 0) >= tech_requirement_level(v, target_lvl) for k, v in reqs.items())


def research_start_error(tech_name, tech, research):
    """Return why a country cannot add the next level to its research queue."""
    if not isinstance(tech, dict):
        return "Unknown research technology."
    current_level = research.get(tech_name, 0)
    if not isinstance(current_level, int) or current_level < 0:
        return "Invalid research level."
    if current_level >= tech.get("max_lvl", 0):
        return "That research is already complete."
    next_level = current_level + 1
    if not check_tech_requirements(research, get_tech_requirements(tech, next_level), next_level):
        return "Research requirements are not met."
    cost = tech.get("cost")
    if not isinstance(cost, (int, float)) or cost <= 0:
        return "Invalid research technology."
    return ""


def canonical_research_selection(country_data, requested, tech_tree=None, *, context=None):
    """Preview an ordered selection using the country's progress and prerequisites."""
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
            error = research_start_error(tech_name, tech, research)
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
    """Grant prerequisites or remove dependent levels without changing the input."""
    tree = queries.get_tech_tree(context) if tech_tree is None else tech_tree
    if not isinstance(tech_key, str) or tech_key not in tree:
        raise ValueError("This technology is not available in this map.")
    if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= tree[tech_key]["max_lvl"]:
        raise ValueError("Choose a technology level within this map's research tree.")
    if researched is None:
        researched = research.get(tech_key, 0) < level
    result = dict(research)

    def grant(key, required, state, visiting, verified):
        if required <= 0 or verified.get(key, 0) >= required:
            return
        if key not in tree or required > tree[key]["max_lvl"]:
            raise ValueError("A research prerequisite is unavailable in this map.")
        if key in visiting:
            raise ValueError("Research prerequisites contain a cycle.")
        for target in range(verified.get(key, 0) + 1, required + 1):
            satisfy(get_tech_requirements(tree[key], target), target, state, visiting | {key}, verified)
            state[key] = max(state.get(key, 0), target)
            verified[key] = target

    def satisfy(requirements, target, state, visiting, verified):
        if "OR" in requirements:
            candidates = []
            for branch in requirements["OR"]:
                candidate = dict(state)
                candidate_verified = dict(verified)
                try:
                    satisfy(branch, target, candidate, visiting, candidate_verified)
                except ValueError:
                    continue
                added = sum(max(0, value - state.get(key, 0)) for key, value in candidate.items())
                candidates.append((added, candidate, candidate_verified))
            if not candidates:
                raise ValueError("No research prerequisite branch is available in this map.")
            _, chosen, chosen_verified = min(candidates, key=lambda item: item[0])
            state.update(chosen)
            verified.update(chosen_verified)
        elif "AND" in requirements:
            for branch in requirements["AND"]:
                satisfy(branch, target, state, visiting, verified)
        else:
            for key, value in requirements.items():
                grant(key, tech_requirement_level(value, target), state, visiting, verified)

    if researched:
        grant(tech_key, level, result, set(), {})
    else:
        result[tech_key] = min(result.get(tech_key, 0), level - 1)
        affected = {tech_key}
        while True:
            changed = False
            for key, data in tree.items():
                requirements = get_tech_requirements(data, data["max_lvl"])
                if not any(dependency in affected for dependency, _ in queries.walk_tech_requirements(requirements)):
                    continue
                current = result.get(key, 0)
                for target in range(1, current + 1):
                    if not queries.check_tech_requirements(result, get_tech_requirements(data, target), target):
                        result[key] = target - 1
                        affected.add(key)
                        changed = True
                        break
            if not changed:
                break
    return result


def can_edit_country_research(context, country_id):
    """Allow direct research changes in a permitted spectator game."""
    world_state = world_for(context)
    session_state = session_for(context)
    return bool(session_state.player_country == "Spectator"
                and c.SPECTATOR_CAN_EDIT_RESEARCH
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
        if key in tree and (research.get(key, 0) >= tree[key]["max_lvl"]
                           or not queries.check_tech_requirements(research, get_tech_requirements(tree[key], research.get(key, 0) + 1),
                                                          research.get(key, 0) + 1)):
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
    _apply_country_research_state(country, draft)


def walk_tech_requirements(reqs):
    """Yields every (tech_name, required_level) leaf in a req block, at any nesting depth."""
    for key, val in (reqs or {}).items():
        if key in REQ_GROUP_KEYS:
            for sub in val:
                yield from walk_tech_requirements(sub)
        else:
            yield key, val


def strip_disabled_tech_requirements(reqs, disabled_techs):
    """Rebuilds a req block with every leaf naming a disabled tech bypassed
    (treated as already satisfied), so a scenario that disables a unit/building
    never leaves some other tech permanently unresearchable behind it.

    Mirrors the OR/AND walk in check_tech_requirements/walk_tech_requirements,
    but returns a smaller req tree instead of a bool: a satisfied AND clause is
    dropped, and an OR satisfied by one clause collapses the whole group.
    """
    if not reqs or not disabled_techs:
        return reqs or {}

    if "OR" in reqs:
        subs = [strip_disabled_tech_requirements(sub, disabled_techs) for sub in reqs["OR"]]
        if any(not sub for sub in subs):
            return {}
        return {"OR": subs}

    if "AND" in reqs:
        subs = [strip_disabled_tech_requirements(sub, disabled_techs) for sub in reqs["AND"]]
        subs = [sub for sub in subs if sub]
        if not subs:
            return {}
        if len(subs) == 1:
            return subs[0]
        return {"AND": subs}

    return {k: v for k, v in reqs.items() if k not in disabled_techs}


def get_exact_year(time_manager):
    """Calculates the exact fractional year based on the game's 360-day calendar."""
    return time_manager.year + (time_manager.month_index / 12.0) + (time_manager.day / 360.0)


def get_research_year(nation_data, country_id, current_exact_year):
    """The year a country's ahead-of-time penalty measures from.

    Quality shifts it: a professional country researches as though it were up
    to ten months later, a numerous one as though it were up to ten months
    earlier. The calendar itself does not move.
    """
    return current_exact_year


def get_research_multiplier(current_exact_year, target_year):
    """Calculates the ahead-of-time penalty multiplier.

    Pass a country's get_research_year, not the bare calendar year.
    """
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
    research_year = get_research_year(nation_data, country_id, current_year)
    progress = {}
    for project in country.get("research_queue", []):
        tech_name = project["tech_name"]
        level = levels.get(tech_name, 0)
        years = tech_tree.get(tech_name, {}).get("years", [1850])
        target_year = years[min(level, len(years) - 1)]
        rate = get_project_research_rate(base_points, nation_data, country_id, tech_name, level + 1)
        progress[tech_name] = rate * get_research_multiplier(research_year, target_year)
    return progress


def has_free_research_slots(nation, nation_data):
    """Returns True if the nation is researching fewer than c.RESEARCH_SLOTS techs."""
    # Prevent the research notification from popping up for the Spectator or Ocean
    if nation in c.UNPLAYABLE_NATIONS:
        return False

    queue = nation_data.get(nation, {}).get("research_queue", [])
    return len(queue) < c.RESEARCH_SLOTS
