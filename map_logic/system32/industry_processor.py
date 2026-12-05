"""The daily economy: manpower, construction, production lines, deployments and reinforcement.

See data/queries/industry.py for what each country's lists hold.
"""

import data.constants as c
from data import queries
from data.queries import equipment
from data.state_access import session_for, world_for
from map_logic.actions import production_actions
from map_logic.system32 import combat_rules


def process_day(context):
    world = world_for(context)
    session = session_for(context)
    ai_disabled = queries.get_scenario_flag("ai_disabled", c.DEFAULT_AI_DISABLED, world.scenario_settings)
    manpower = queries.calculate_manpower(world.map_data, world.nation_data)
    factories = queries.count_factories(world.map_data)
    library = queries.get_unit_library(context)
    products, templates = equipment.catalog(library)
    models = equipment.models_by_slot(products)
    running = {}
    for name, country in world.nation_data.items():
        if name not in manpower:
            continue
        country["manpower"] = max(0, country.get("manpower", 0) + manpower[name]["total"])
        # With the AI off, AI countries keep their queues as they are.
        if ai_disabled and name != session.human_country:
            continue
        industry = queries.get_industry(name, world.nation_data, factories.get(name))
        _construct(context, name, country, industry)
        _produce(country, industry, products)
        queue = country.get("deployments", ())
        for item in tuple(queue):
            site = world.id_to_province.get(item["province"], {})
            if site.get("owner") != name or item["unit"] not in library:
                queue.remove(item)
                production_actions.refund_deployment(country, item)
        running[name] = country

    eligible = _reinforce(context, library, models)
    counters = []
    for name, country in running.items():
        _deploy(context, name, country, counters, library, templates, models)
        units = eligible.get(name, ())
        waiting = equipment.shortages(units, country.get("deployments", ()), templates, {})
        surplus_models = {slot: available for slot, available in models.items() if waiting[slot] <= 1e-8}
        for unit in units:
            equipment.improve(unit, country["stockpile"], surplus_models, products, c.REINFORCE_PER_DAY)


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
            _feedback(context, country_id, f"CONSTRUCTED: {project['building']}")


def _produce(country, industry, products):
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
        product = products.get(line["product"])
        cost = product.cost if product else 0
        if line["factories"] <= 0 or cost <= 0:
            continue
        line["progress"] += queries.get_line_output(line)
        made = int((line["progress"] + 1e-9) / cost)
        if made:
            stockpile[line["product"]] = stockpile.get(line["product"], 0) + made
            line["progress"] = max(0, line["progress"] - made * cost)
        line["efficiency"] = min(c.LINE_MAX_EFFICIENCY, line["efficiency"] + c.LINE_EFFICIENCY_GAIN)


def _deploy(context, country_id, country, counters, library, templates, models):
    """Fill draft shortages in queue order and deploy divisions that finish training."""
    world = world_for(context)
    queue = country.get("deployments", ())
    stockpile = country.setdefault("stockpile", {})
    for item in tuple(queue):
        province = world.id_to_province[item["province"]]
        stats = library[item["unit"]]
        days = max(1, stats.get("training_days", 1))
        requirements = templates.get(item["unit"])
        readiness = 1.0
        if requirements:
            required_manpower = stats.get("cost_manpower", 0)
            manpower = min(country.get("manpower", 0), required_manpower - item["manpower"])
            if manpower > 0:
                country["manpower"] -= manpower
                item["manpower"] += manpower
            equipment.supply(item["equipment"], requirements, stockpile, models)
            counts = equipment.quantities(item["equipment"])
            readiness = min(counts[slot] / needed for slot, (_, needed) in requirements.items())
            if required_manpower:
                readiness = min(readiness, item["manpower"] / required_manpower)
        item["training"] = min(days * readiness, item["training"] + 1)
        if item["training"] < days - 1e-8 or queries.is_province_in_active_combat(context, province):
            continue
        queue.remove(item)
        if not counters:
            counters.append(queries.build_active_unit_counters(world.map_data, context=context))
        unit = queries.create_unit_dict(item["unit"], country_id, library, world.nation_data)
        if requirements:
            unit["equipment"] = item["equipment"]
        unit["custom_name"] = queries.generate_unit_custom_name(unit, counters[0], context=context)
        province.setdefault("units", []).append(unit)
        _feedback(context, country_id, f"DEPLOYED: {queries.get_unit_display_name(item['unit'], context=context)}")


def _reinforce(context, library, models):
    """Deliver independent replacements to land units resting on friendly land."""
    world = world_for(context)
    occupied = [province for province in world.map_data.values() if province.get("units")]
    fighting = set()
    for province in occupied:
        if queries.is_water_province(province):
            continue
        if battle := combat_rules.battle_at(context, province):
            fighting.update(id(unit) for side in battle.sides for unit in side.front + side.reserve)

    eligible = {}
    for province in occupied:
        if queries.is_water_province(province):
            continue
        owner = province.get("owner")
        for unit in province["units"]:
            nation = unit.get("owner")
            country = world.nation_data.get(nation)
            if (country is None or id(unit) in fighting or unit.get("health", 0) <= 0
                    or not (owner == nation or queries.are_in_same_faction(owner, nation, world.nation_data))):
                continue
            stats = library.get(queries.get_base_unit_type(unit), {})
            manpower = stats.get("cost_manpower", 0)
            maximum = unit["max_health"]
            share = min(c.REINFORCE_PER_DAY, 1 - equipment.health_share(unit),
                        country.get("manpower", 0) / manpower if manpower else 1.0)
            stockpile = country.setdefault("stockpile", {})
            if requirements := unit.get("equipment_requirements"):
                eligible.setdefault(nation, []).append(unit)
                equipment.supply(unit["equipment"], requirements, stockpile, models, c.REINFORCE_PER_DAY)
            elif stats.get("naval_unit"):
                hull = queries.get_base_unit_type(unit)
                share = min(share, stockpile.get(hull, 0))
                if share > 0:
                    stockpile[hull] -= share
            else:
                continue
            if share > 0:
                country["manpower"] = country.get("manpower", 0) - share * manpower
                unit["health"] = min(maximum, unit["health"] + share * maximum)
    return eligible
