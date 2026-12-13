"""The daily economy: manpower, construction, production lines, deployments and reinforcement.

See data/queries/industry.py for what each country's lists hold.
"""

import data.constants as c
from data import queries
from data.queries import equipment
from data.state_access import session_for, world_for
from map_logic.actions import production_actions
from map_logic.ai import ai_construction
from map_logic.diplomacy import faction_actions
from map_logic.system32 import combat_rules
from map_logic.territory import ownership


def process_day(context):
    world = world_for(context)
    session = session_for(context)
    ai_disabled = queries.scenario_rule(world.scenario_settings, "ai_disabled")
    manpower = queries.calculate_manpower(world.map_data, world.nation_data)
    factories = queries.count_factories(world.map_data)
    library = queries.get_unit_library(context)
    products, templates = equipment.catalog(library)
    models = equipment.models_by_slot(products)
    _rebalance_changed_production(context, factories, library, ai_disabled)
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
        _produce(context, country, industry, products)
        queue = country.get("deployments", ())
        for item in tuple(queue):
            if item["unit"] not in library:
                queue.remove(item)
                production_actions.refund_deployment(country, item)
        running[name] = country

    eligible = _reinforce(context, library, models)
    counters = []
    for name, country in running.items():
        _deploy(context, name, country, counters, library, templates, models)
        units = eligible.get(name, ())
        training_queue = country.get("deployments", ()) if queries.training_rate(country) > 0 else ()
        waiting = equipment.shortages(units, training_queue, templates, {})
        surplus_models = {slot: available for slot, available in models.items() if waiting[slot] <= 1e-8}
        for unit in units:
            equipment.improve(unit, country["stockpile"], surplus_models, products, c.REINFORCE_PER_DAY)


def _rebalance_changed_production(context, factories, library, ai_disabled):
    """Compare capacity after transfers, before any equipment is produced today."""
    world = world_for(context)
    current = {name: (counts[c.MILITARY_FACTORY], counts[c.DOCKYARD]) for name, counts in factories.items()
               if counts[c.MILITARY_FACTORY] or counts[c.DOCKYARD]}
    previous = world.production_factory_counts or {}
    changed = {name for name, count in current.items() if count != previous.get(name, (0, 0))}
    if changed and not ai_disabled:
        ai_construction.rebalance_production(context, changed, factories, library)
    world.production_factory_counts = current


def _feedback(context, country_id, text):
    if country_id == session_for(context).player_country:
        context.show_feedback(text)


def _construction_can_continue(world, country_id, project):
    if project["building"] == c.FACTION_PROJECT:
        # A country that joins a faction or becomes a puppet stops forming its own.
        return (not queries.get_country_faction(country_id, world.nation_data)
                and queries.can_choose_own_faction(country_id, world.nation_data))
    site = world.id_to_province.get(project["province"])
    if site is None or site.get("owner") != country_id:
        return False
    if project["building"] == c.CORE_PROJECT:
        return (queries.get_factory_site(world, site) is site
                and bool(queries.get_uncored_state_provinces(world, country_id, site["state"])))
    return True


def _construct(context, country_id, country, industry):
    """Civilian factories work through the queue in order. Projects are dropped
    when the country no longer controls their site. A faction being formed is
    always first; with fewer factories than it uses it goes on more slowly."""
    world = world_for(context)
    queue = country.get("construction")
    if not queue:
        return
    queue[:] = [project for project in queue if _construction_can_continue(world, country_id, project)]
    for project, points in zip(list(queue), queries.construction_shares(industry["civilian"], queue, country=country)):
        if points <= 0:
            continue
        project["progress"] += points
        if project["progress"] < queries.get_project_cost(project, context):
            continue
        queue.remove(project)
        building = project["building"]
        if building == c.FACTION_PROJECT:
            faction_actions.finalize_create_faction(world.map_data, world.nation_data, country_id)
            world.diplomacy_revision += 1
            _feedback(context, country_id, f"Founded {queries.get_country_faction(country_id, world.nation_data)}")
            continue
        province = world.id_to_province[project["province"]]
        if building == c.CORE_PROJECT:
            if not ownership.grant_state_core(context, country_id, province["state"]):
                _feedback(context, country_id, f"Cored {province['state']}")
        elif building in c.CONSTRUCTION_BUILDINGS:
            province.setdefault("buildings", []).append(building)
            _feedback(context, country_id, f"CONSTRUCTED: {building}")


def _produce(context, country, industry, products):
    """Production lines turn military factories into equipment for the stockpile.
    A ship line or a conversion line ends with its one ship."""
    lines = country.get("production")
    if not lines:
        return
    production_actions.trim_line_factories(country, industry)
    stockpile = country.setdefault("stockpile", {})
    finished = []
    for line in lines:
        product = products.get(line["product"])
        cost = queries.get_line_cost(line, products)
        if line["factories"] <= 0 or cost <= 0:
            continue
        line["progress"] += queries.get_line_output(line, country, context=context)
        made = int((line["progress"] + 1e-9) / cost)
        if made and (line.get("convert") or (product and not product.slot)):
            stockpile[line["product"]] = stockpile.get(line["product"], 0) + 1
            finished.append(line)
            continue
        if made:
            stockpile[line["product"]] = stockpile.get(line["product"], 0) + made
            line["progress"] = max(0, line["progress"] - made * cost)
        line["efficiency"] = min(c.LINE_MAX_EFFICIENCY, line["efficiency"] + c.LINE_EFFICIENCY_GAIN)
    lines[:] = [line for line in lines if not any(line is done for done in finished)]


def _deploy(context, country_id, country, counters, library, templates, models):
    """Train units in queue order and deploy ready units with an available area."""
    queue = country.get("deployments", ())
    stockpile = country.setdefault("stockpile", {})
    training_step = queries.training_rate(country)
    bonuses = queries.get_infantry_research_bonuses(country, queries.get_tech_tree(context)) if queue else {}
    for item in (queue if training_step > 0 else ()):
        unit_type = item["unit"]
        stats = library[unit_type]
        days = queries.get_unit_training_days(stats, bonuses)
        requirements = templates.get(unit_type)
        naval = stats.get("naval_unit")
        readiness = 1.0
        if requirements or naval:
            required_manpower = stats.get("cost_manpower", 0)
            manpower = min(country.get("manpower", 0), required_manpower - item["manpower"])
            if manpower > 0:
                country["manpower"] -= manpower
                item["manpower"] += manpower
            if naval:
                if item["equipment"].get(unit_type, 0) < 1 and stockpile.get(unit_type, 0) >= 1:
                    stockpile[unit_type] -= 1
                    item["equipment"][unit_type] = 1
                readiness = min(1.0, item["equipment"].get(unit_type, 0))
            else:
                equipment.supply(item["equipment"], requirements, stockpile, models)
                counts = equipment.quantities(item["equipment"])
                readiness = min(counts[slot] / needed for slot, (_, needed) in requirements.items())
            if required_manpower:
                readiness = min(readiness, item["manpower"] / required_manpower)
        item["training"] = min(days * readiness, item["training"] + training_step)
    if queue:
        production_actions.deploy_ready_units(context, country_id, queue, counters)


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
