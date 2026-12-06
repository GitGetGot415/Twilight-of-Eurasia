"""Check and apply changes to construction, production lines and deployments."""

from uuid import uuid4

import data.constants as c
from data import queries
from data.queries import equipment
from data.state_access import world_for, session_for


def production_permission(context, country_id, *, authority="player"):
    if authority in ("ai", "server", "setup"):
        return True
    session = session_for(context)
    return (session.player_country == country_id or
            (session.player_country == "Spectator" and c.SPECTATOR_CAN_EDIT_PRODUCTION))


def _country(context, country_id, authority):
    if not production_permission(context, country_id, authority=authority):
        raise ValueError("Production editing is not permitted.")
    return world_for(context).nation_data[country_id]


def _entry(items, index):
    if type(index) is not int or not 0 <= index < len(items):
        raise ValueError("That entry no longer exists.")
    return items[index]


# --- Construction ---

def queue_construction(context, country_id, province, building, *, authority="player"):
    """Queues a building. A factory goes to the city of the province's state."""
    country = _country(context, country_id, authority)
    if error := queries.construction_error(context, country_id, province, building):
        raise ValueError(error)
    if building in c.FACTORY_BUILDINGS:
        province = queries.get_factory_site(context, province)
    country.setdefault("construction", []).append({"building": building, "province": province["id"], "progress": 0})


def cancel_construction(context, country_id, index, *, authority="player"):
    queue = _country(context, country_id, authority).get("construction", [])
    _entry(queue, index)
    queue.pop(index)


def prioritize_construction(context, country_id, index, *, authority="player"):
    """Moves a project to the front of the queue."""
    queue = _country(context, country_id, authority).get("construction", [])
    _entry(queue, index)
    queue.insert(0, queue.pop(index))


# --- Production lines ---

def add_production_line(context, country_id, product, *, authority="player"):
    """Start a line with one free military factory, if available."""
    country = _country(context, country_id, authority)
    if product not in equipment.available_products(
            queries.get_unit_library(context), country.get("research", {}), context=context):
        raise ValueError("Equipment not researched.")
    lines = country.setdefault("production", [])
    lines.append({"product": product, "factories": 0, "efficiency": c.LINE_START_EFFICIENCY, "progress": 0})
    set_line_factories(context, country_id, len(lines) - 1, 1, authority=authority)


def set_line_factories(context, country_id, index, factories, *, authority="player"):
    """Gives a line this many military factories, as many as are free, up to LINE_MAX_FACTORIES."""
    country = _country(context, country_id, authority)
    line = _entry(country.get("production", []), index)
    if type(factories) is not int:
        raise ValueError("Invalid factory count.")
    industry = queries.get_country_industry(context, country_id)
    free = industry["military"] - industry["assigned_military"] + line["factories"]
    line["factories"] = max(0, min(factories, free, c.LINE_MAX_FACTORIES))


def move_production_line(context, country_id, index, target, *, authority="player"):
    """Moves a line to this place in the list. Lines first in the list keep
    their factories longest when the country loses some."""
    lines = _country(context, country_id, authority).get("production", [])
    _entry(lines, index)
    lines.insert(max(0, min(target, len(lines) - 1)), lines.pop(index))


def remove_production_line(context, country_id, index, *, authority="player"):
    lines = _country(context, country_id, authority).get("production", [])
    _entry(lines, index)
    lines.pop(index)


# --- Deployment ---

def queue_deployment(context, country_id, province, unit_type, *, authority="player"):
    """Start training a unit with an optional deployment area."""
    country = _country(context, country_id, authority)
    province_id = None
    if province is not None:
        site, error = queries.deployment_target(context, country_id, province, unit_type)
        if error:
            raise ValueError(error)
        province_id = site["id"]
    item = _recruit(context, country_id, country, unit_type, province_id)
    item["group_id"] = uuid4().hex
    country.setdefault("deployments", []).append(item)
    return item["group_id"]


def _recruit(context, country_id, country, unit_type, province_id):
    if error := queries.recruitment_error(context, country_id, unit_type):
        raise ValueError(error)
    stats = queries.get_unit_library(context)[unit_type]
    item = {"unit": unit_type, "province": province_id, "training": 0, "manpower": 0, "equipment": {}}
    if stats.get("naval_unit"):
        country["stockpile"][unit_type] -= 1
        item["equipment"][unit_type] = 1
        item["manpower"] = stats.get("cost_manpower", 0)
        if item["manpower"]:
            country["manpower"] -= item["manpower"]
    return item


def _deployment_group(country, key):
    group = queries.deployment_groups(country.get("deployments", [])).get(key)
    if not group:
        raise ValueError("That training group no longer exists.")
    return group


def extend_deployment_group(context, country_id, key, *, authority="player"):
    country = _country(context, country_id, authority)
    group = _deployment_group(country, key)
    last = group[-1]
    queue = country["deployments"]
    index = next(index for index, queued in enumerate(queue) if queued is last)
    item = _recruit(context, country_id, country, last["unit"], last["province"])
    if group_id := last.get("group_id"):
        item["group_id"] = group_id
    if army_id := queries.deployment_group_army(group):
        item["army_id"] = army_id
    queue.insert(index + 1, item)


def move_deployment_group(context, country_id, key, direction, *, authority="player"):
    country = _country(context, country_id, authority)
    queue = country.get("deployments", [])
    groups = queries.deployment_groups(queue)
    if key not in groups:
        raise ValueError("That training group no longer exists.")
    if direction not in (-1, 1):
        raise ValueError("Invalid queue direction.")
    order = list(groups)
    index = order.index(key)
    target = index + direction
    if 0 <= target < len(order):
        order[index], order[target] = order[target], order[index]
        queue[:] = [item for group_key in order for item in groups[group_key]]


def set_deployment_site(context, country_id, key, province, *, authority="player"):
    """Change the group's deployment area and release any units that are ready."""
    country = _country(context, country_id, authority)
    group = _deployment_group(country, key)
    new_id = None
    if province is not None:
        site, error = queries.deployment_target(context, country_id, province, group[0]["unit"])
        if error:
            raise ValueError(error)
        new_id = site["id"]
    for item in group:
        item["province"] = new_id
    if new_id is not None:
        deploy_ready_units(context, country_id, group, [])


def set_deployment_army(context, country_id, key, army_id, *, authority="player"):
    """Set or clear the army or fleet for every queued unit in this group."""
    country = _country(context, country_id, authority)
    group = _deployment_group(country, key)
    if army_id is not None:
        armies = queries.get_deployment_armies(context, country_id, group[0]["unit"])
        if not any(army["id"] == army_id for army in armies):
            raise ValueError("That army or fleet is unavailable.")
    for item in group:
        if army_id is None:
            item.pop("army_id", None)
        else:
            item["army_id"] = army_id


def deploy_ready_units(context, country_id, items, counters):
    """Deploy trained units at a valid, safe site and leave the rest queued."""
    world = world_for(context)
    country = world.nation_data[country_id]
    library = queries.get_unit_library(context)
    _, requirements = equipment.catalog(library)
    deployed = set()
    arrivals = {}
    for item in items:
        if item["province"] is None:
            continue
        province = world.id_to_province.get(item["province"], {})
        city = queries.get_state_city(context, province.get("state")) or {}
        if (province.get("owner") != country_id or city.get("owner") != country_id
                or not queries.has_core(country_id, city)):
            item["province"] = None
            continue
        unit_type = item["unit"]
        days = max(1, library[unit_type].get("training_days", 1))
        if item["training"] < days - 1e-8 or queries.is_province_in_active_combat(context, province):
            continue
        if not counters:
            counters.append(queries.build_active_unit_counters(world.map_data, context=context))
        unit = queries.create_unit_dict(unit_type, country_id, library, world.nation_data)
        if requirements.get(unit_type):
            unit["equipment"] = item["equipment"]
        unit["custom_name"] = queries.generate_unit_custom_name(unit, counters[0], context=context)
        province.setdefault("units", []).append(unit)
        deployed.add(id(item))
        if army_id := item.get("army_id"):
            arrivals.setdefault(army_id, []).append(unit["unit_id"])
        if country_id == session_for(context).player_country:
            context.show_feedback(f"DEPLOYED: {queries.get_unit_display_name(unit_type, context=context)}")

    if deployed:
        queue = country["deployments"]
        queue[:] = [item for item in queue if id(item) not in deployed]
    for army_id, unit_ids in arrivals.items():
        queries.assign_units_to_army(country_id, army_id, unit_ids, world.nation_data, world.map_data,
                                     context=context)


def cancel_deployment(context, country_id, index, *, authority="player"):
    country = _country(context, country_id, authority)
    queue = country.get("deployments", [])
    _entry(queue, index)
    refund_deployment(country, queue.pop(index))


def refund_deployment(country, item):
    """Returns a deployment's equipment and manpower."""
    stockpile = country.setdefault("stockpile", {})
    for model, amount in item["equipment"].items():
        stockpile[model] = stockpile.get(model, 0) + amount
    country["manpower"] = country.get("manpower", 0) + item["manpower"]


# --- Scenario rewards ---

def grant_building(context, country_id, province, building):
    """Queue an awarded building with the normal checks."""
    queue_construction(context, country_id, province, building, authority="setup")


def advance_building(context, country_id, province, building, turns):
    """Advance queued work by what one project can get in that many turns.
    The day's construction finishes it. A factory's work is in its state's city."""
    if building in c.FACTORY_BUILDINGS:
        province = queries.get_factory_site(context, province) or province
    if province.get("owner") != country_id:
        return "Province is no longer owned by this country."
    world = world_for(context)
    project = next((project for project in world.nation_data[country_id].get("construction", [])
                    if project["province"] == province["id"] and project["building"] == building), None)
    if project is None:
        return "This building has no queued construction."
    days = turns * queries.get_days_per_turn(world.scenario_settings)
    project["progress"] = min(queries.get_building_cost(building, context),
                              project["progress"] + days * c.MAX_FACTORIES_PER_PROJECT * c.CONSTRUCTION_PER_FACTORY)
    return ""
