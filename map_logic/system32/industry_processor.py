"""The daily economy: manpower, construction, production lines, deployments and reinforcement.

See data/queries/industry.py for what each country's lists hold.
"""

import data.constants as c
from data import queries
from data.state_access import session_for, world_for
from map_logic.actions import production_actions


def process_day(context):
    world = world_for(context)
    session = session_for(context)
    ai_disabled = queries.get_scenario_flag("ai_disabled", c.DEFAULT_AI_DISABLED, world.scenario_settings)
    manpower = queries.calculate_manpower(world.map_data, world.nation_data)
    factories = queries.count_factories(world.map_data)
    counters = []
    for name, country in world.nation_data.items():
        if name not in manpower:
            continue
        country["manpower"] = max(0, country.get("manpower", 0) + manpower[name]["total"])
        # With the AI off, AI countries keep their queues as they are.
        if ai_disabled and name != session.human_country:
            continue
        industry = queries.get_industry(name, world.nation_data, factories.get(name))
        _construct(context, name, country, industry)
        _produce(context, country, industry)
        _deploy(context, name, country, counters)
    _reinforce(context)


def _feedback(context, country_id, text):
    if country_id == session_for(context).player_country:
        context.show_feedback(text)


def _construct(context, country_id, country, industry):
    """Civilian factories work through the queue in order. A project in a
    province the country lost is dropped."""
    world = world_for(context)
    queue = country.get("construction")
    if not queue:
        return
    queue[:] = [project for project in queue
                if world.id_to_province.get(project["province"], {}).get("owner") == country_id]
    for project, points in zip(list(queue), queries.construction_shares(industry["available_civilian"], queue)):
        project["progress"] += points
        if project["progress"] < queries.get_building_cost(project["building"], context):
            continue
        queue.remove(project)
        province = world.id_to_province[project["province"]]
        if project["building"] in c.FACTORY_BUILDINGS:
            province.setdefault("buildings", []).append(project["building"])
        else:
            # A fort adds one level to whatever the province has now.
            fort = queries.next_fort(province)
            if fort is None:
                continue
            province["buildings"] = [name for name in province.get("buildings", [])
                                     if not name.startswith("Fort Lvl ")] + [fort]
        _feedback(context, country_id, f"CONSTRUCTED: {project['building']}")


def _produce(context, country, industry):
    """Production lines turn military factories into equipment for the stockpile."""
    lines = country.get("production")
    if not lines:
        return
    # Lines lose the factories the country no longer has, last line first.
    excess = industry["assigned_military"] - industry["military"]
    for line in reversed(lines):
        if excess <= 0:
            break
        cut = min(excess, line["factories"])
        line["factories"] -= cut
        excess -= cut
    stockpile = country.setdefault("stockpile", {})
    for line in lines:
        cost = queries.get_unit_cost(line["unit"], context)
        if line["factories"] <= 0 or cost <= 0:
            continue
        line["progress"] += queries.get_line_output(line)
        made = int(line["progress"] // cost)
        if made:
            stockpile[line["unit"]] = stockpile.get(line["unit"], 0) + made
            line["progress"] -= made * cost
        line["efficiency"] = min(c.LINE_MAX_EFFICIENCY, line["efficiency"] + c.LINE_EFFICIENCY_GAIN)


def _deploy(context, country_id, country, counters):
    """Units that finished training join the map. One whose province is in
    battle waits; one whose province was lost goes back to the stockpile."""
    world = world_for(context)
    queue = country.get("deployments")
    if not queue:
        return
    library = queries.get_unit_library(context)
    for item in list(queue):
        item["days_left"] = max(0, item["days_left"] - 1)
        if item["days_left"] > 0:
            continue
        province = world.id_to_province.get(item["province"])
        if province is None or province.get("owner") != country_id or item["unit"] not in library:
            queue.remove(item)
            production_actions.refund_deployment(context, country, item)
            continue
        if queries.is_province_in_active_combat(context, province):
            continue
        queue.remove(item)
        if not counters:
            counters.append(queries.build_active_unit_counters(world.map_data, context=context))
        unit = queries.create_unit_dict(item["unit"], country_id, library, world.nation_data)
        unit["custom_name"] = queries.generate_unit_custom_name(unit, counters[0], context=context)
        province.setdefault("units", []).append(unit)
        _feedback(context, country_id, f"DEPLOYED: {queries.get_unit_display_name(item['unit'], context=context)}")


def _reinforce(context):
    """Damaged units out of battle, in their own or a faction member's land,
    regain health, paid for with equipment of their type and manpower."""
    world = world_for(context)
    library = queries.get_unit_library(context)
    for province in world.map_data.values():
        damaged = [unit for unit in province.get("units", ())
                   if unit.get("health", 0) < unit.get("max_health", 0)]
        if (not damaged or queries.is_water_province(province)
                or queries.is_province_in_active_combat(context, province)):
            continue
        owner = province.get("owner")
        for unit in damaged:
            country = world.nation_data.get(unit.get("owner"))
            if country is None or not (owner == unit.get("owner") or queries.are_in_same_faction(
                    owner, unit.get("owner"), world.nation_data)):
                continue
            unit_type = queries.get_base_unit_type(unit)
            stockpile = country.get("stockpile", {})
            manpower_cost = library.get(unit_type, {}).get("cost_manpower", 0)
            maximum = unit["max_health"]
            # The share of one unit's equipment and manpower this day's reinforcement takes.
            share = min(c.REINFORCE_PER_DAY, (maximum - unit["health"]) / maximum,
                        stockpile.get(unit_type, 0),
                        country.get("manpower", 0) / manpower_cost if manpower_cost else 1.0)
            if share <= 0:
                continue
            stockpile[unit_type] -= share
            country["manpower"] = country.get("manpower", 0) - share * manpower_cost
            unit["health"] = min(maximum, unit["health"] + share * maximum)
