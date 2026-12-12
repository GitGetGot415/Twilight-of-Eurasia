import copy

from data.state_access import world_for, session_for
from data import queries


def process_national_research(context):
    world_state = world_for(context)
    session_state = session_for(context)
    template = queries.get_tech_tree(context)
    current_exact_year = queries.get_exact_year(world_state.time_manager)

    for country_name, country_data in world_state.nation_data.items():
        queue = country_data.get("research_queue", [])
        if not queue: continue

        normal = queries.get_normal_research_progress(world_state.nation_data, country_name, template, current_exact_year)
        research = country_data.setdefault("research", {})

        # We iterate backwards through the queue so we can safely remove items
        for i in range(len(queue) - 1, -1, -1):
            project = queue[i]
            tech_key = project["tech_name"]
            level = research.get(tech_key, 0) + 1
            if queries.missing_research_prerequisite(tech_key, level, research, template):
                continue
            project["points_remaining"] -= normal[tech_key]

            if project["points_remaining"] <= 0:
                _finish_research_level(context, country_name, tech_key)
                
                if country_name == session_state.player_country:
                    name = queries.get_tech_display_name(tech_key, context=context)
                    context.show_feedback(f"TECH FINISHED: {name}")
                
                # Remove completed tech from queue
                queue.pop(i)


def _finish_research_level(context, country_id, tech_key):
    country = world_for(context).nation_data[country_id]
    research = country.setdefault("research", {})
    research[tech_key] = research.get(tech_key, 0) + 1
    country.get("research_progress", {}).pop(tech_key, None)
    effects = queries.get_tech_tree(context)[tech_key].get("infantry_bonus", {})
    if effects.keys() & {"organization", "soldier_health", "soldier_attack"}:
        queries.refresh_unit_stats(context, country_id=country_id)


def grant_research(context, country_id, tech_key, target_level, points=None):
    """Apply a scenario award to one level. Return the reason if it cannot apply."""
    country = world_for(context).nation_data[country_id]
    tree = queries.get_tech_tree(context)
    tech = tree.get(tech_key)
    research = country.get("research", {})
    current = research.get(tech_key, 0)
    if not tech or target_level > tech.get("max_lvl", 0):
        return "This research level is unavailable."
    if current >= target_level:
        return "Research level already reached."
    if target_level != current + 1 or queries.missing_research_prerequisite(tech_key, target_level, research, tree):
        return "Research requirements are still unmet."
    queue = country.get("research_queue", [])
    project = next((entry for entry in queue if entry["tech_name"] == tech_key), None)
    remaining = project["points_remaining"] if project is not None else country.get("research_progress", {}).get(tech_key, tech["cost"])
    if points is None or points >= remaining:
        _finish_research_level(context, country_id, tech_key)
        if project is not None:
            queue.remove(project)
    elif project is not None:
        project["points_remaining"] -= points
    else:
        country.setdefault("research_progress", {})[tech_key] = remaining - points
    return ""


def apply_research_selection(country, result):
    """Apply a canonical queue projection after its adapter validates authority."""
    country["research_queue"] = copy.deepcopy(result["projects"])
    country["research_progress"] = copy.deepcopy(result["research_progress"])


def select_research(country, requested, tech_tree=None):
    result = queries.canonical_research_selection(country, requested, tech_tree)
    apply_research_selection(country, result)
    return result
