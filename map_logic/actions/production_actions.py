"""Check and apply changes to construction, production lines, deployments and coring orders."""

import data.constants as c
from data import queries
from data.state_access import world_for, session_for


COST_KEYS = tuple(f"cost_{resource}" for resource in c.ECON_RESOURCE_KEYS)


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

def add_production_line(context, country_id, unit_type, *, authority="player"):
    """Adds a line for a unit with as many free military factories as it can take, up to one."""
    country = _country(context, country_id, authority)
    library = queries.get_unit_library(context)
    if unit_type not in library or not queries.is_unit_unlocked(unit_type, country.get("research", {}), library,
                                                                context=context):
        raise ValueError("That unit is not researched.")
    lines = country.setdefault("production", [])
    if any(line["unit"] == unit_type for line in lines):
        raise ValueError("That unit already has a production line.")
    lines.append({"unit": unit_type, "factories": 0, "efficiency": c.LINE_START_EFFICIENCY, "progress": 0})
    set_line_factories(context, country_id, len(lines) - 1, 1, authority=authority)


def set_line_factories(context, country_id, index, factories, *, authority="player"):
    """Gives a line this many military factories, as many as are free."""
    country = _country(context, country_id, authority)
    line = _entry(country.get("production", []), index)
    if type(factories) is not int:
        raise ValueError("Invalid factory count.")
    industry = queries.get_country_industry(context, country_id)
    free = industry["military"] - industry["assigned_military"] + line["factories"]
    line["factories"] = max(0, min(factories, free))


def remove_production_line(context, country_id, index, *, authority="player"):
    lines = _country(context, country_id, authority).get("production", [])
    _entry(lines, index)
    lines.pop(index)


# --- Deployment ---

def queue_deployment(context, country_id, province, unit_type, *, authority="player"):
    """Takes one unit's equipment from the stockpile and its manpower, and
    starts its training. It appears in the province's state, at
    get_deployment_site."""
    country = _country(context, country_id, authority)
    if error := queries.deployment_error(context, country_id, province, unit_type):
        raise ValueError(error)
    province = queries.get_deployment_site(context, country_id, province, unit_type)
    stats = queries.get_unit_library(context)[unit_type]
    country["stockpile"][unit_type] -= 1
    country["manpower"] -= stats.get("cost_manpower", 0)
    country.setdefault("deployments", []).append(
        {"unit": unit_type, "province": province["id"], "days_left": max(1, stats.get("training_days", 1))})


def cancel_deployment(context, country_id, index, *, authority="player"):
    country = _country(context, country_id, authority)
    queue = country.get("deployments", [])
    _entry(queue, index)
    refund_deployment(context, country, queue.pop(index))


def refund_deployment(context, country, item):
    """Returns a deployment's equipment and manpower."""
    stockpile = country.setdefault("stockpile", {})
    stockpile[item["unit"]] = stockpile.get(item["unit"], 0) + 1
    stats = queries.get_unit_library(context).get(item["unit"], {})
    country["manpower"] = country.get("manpower", 0) + stats.get("cost_manpower", 0)


# --- Coring orders (each province's building queue) ---

def administrative_order(context, country_id, province, order_type):
    """The coring order this country can place here now, without placing it."""
    world = world_for(context)
    if province.get("owner") != country_id or country_id not in world.nation_data:
        raise ValueError("Players may only change queues in their own provinces.")
    if order_type not in queries.ADMINISTRATIVE_ACTIONS:
        raise ValueError("Invalid administrative order.")
    if not queries.is_administrative_action_enabled(order_type, world.scenario_settings):
        raise ValueError("That administrative action is disabled.")
    can_reach = queries.province_can_be_cored(country_id, province, world.id_to_province,
                                              queries.nation_has_any_core(country_id, world.map_data))
    if order_type == "CORE":
        if country_id in province.get("cores", []):
            raise ValueError("That territory is already cored.")
        if not can_reach:
            raise ValueError("That territory must touch the coast or one of your cores.")
        cost = queries.get_core_cost(country_id, world.map_data, world.scenario_settings, world.nation_data)
    else:
        if not any(core != country_id for core in province.get("cores", [])):
            raise ValueError("That territory has no foreign cores to remove.")
        if not queries.province_has_garrison(country_id, province):
            raise ValueError("Removing cores requires your units in that territory.")
        if not can_reach:
            raise ValueError("That territory must touch the coast or one of your cores.")
        cost = queries.get_remove_core_cost(country_id, world.map_data, world.scenario_settings, world.nation_data)
    if any(item.get("order_type") == order_type for item in province.get("building_queue", [])):
        raise ValueError("That order is already queued here.")
    return {"order_type": order_type, "item_name": queries.ADMINISTRATIVE_ACTIONS[order_type][0],
            "turns_remaining": max(1, cost["time"]), "group": "administration",
            "refund": {key: cost.get(key, 0) for key in COST_KEYS}}


def submit_administration(context, country_id, province, order_type, *, authority="player"):
    """Pays for a coring order and queues it in the province."""
    country = _country(context, country_id, authority)
    order = administrative_order(context, country_id, province, order_type)
    if not queries.can_afford(country, order["refund"]):
        raise ValueError("Not enough manpower!")
    queries.deduct_resources(country, order["refund"])
    province.setdefault("building_queue", []).append(order)
    return order


def cancel_administration(context, country_id, province, index, *, authority="player"):
    country = _country(context, country_id, authority)
    if province.get("owner") != country_id:
        raise ValueError("Players may only change queues in their own provinces.")
    queue = province.get("building_queue", [])
    _entry(queue, index)
    queries.refund_queue_item(country, queue.pop(index))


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
