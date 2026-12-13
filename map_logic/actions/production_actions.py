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
            session.player_country == "Spectator")


def _country(context, country_id, authority):
    if not production_permission(context, country_id, authority=authority):
        raise ValueError("Production editing is not permitted.")
    return world_for(context).nation_data[country_id]


def _entry(items, index):
    if type(index) is not int or not 0 <= index < len(items):
        raise ValueError("That entry no longer exists.")
    return items[index]


# --- Construction ---

def _pinned(queue):
    """How many entries (and grouped rows) stay first: a faction being formed."""
    return 1 if queue and queue[0]["building"] == c.FACTION_PROJECT else 0


def _unpinned_entry(queue, group_index):
    """A grouped row the player may change: not the faction being formed."""
    start, end, items = _entry(queries.construction_groups(queue), group_index)
    if items[0]["building"] == c.FACTION_PROJECT:
        raise ValueError("The faction stays first.")
    return start, end, items


def queue_construction(context, country_id, province, building, *, at_front=False, count=1, authority="player"):
    """Queue projects in the state's city. With count=None, fill the remaining
    factory slots or queue one project. A core is always a single project."""
    country = _country(context, country_id, authority)
    if error := queries.construction_error(context, country_id, province, building):
        raise ValueError(error)
    province = queries.get_factory_site(context, province)
    amount = max(1, count) if count is not None else 1
    if building == c.CORE_PROJECT:
        amount = 1
    elif building in c.FACTORY_BUILDINGS:
        used, total = queries.get_factory_slots(context, country_id, province)
        available = total - used
        amount = available if count is None else min(available, amount)
    items = [{"building": building, "province": province["id"], "progress": 0} for _ in range(amount)]
    queue = country.setdefault("construction", [])
    key = (building, province["id"])
    groups = queries.construction_groups(queue)
    match = next((index for index, (_s, _e, grp) in enumerate(groups)
                  if (grp[0]["building"], grp[0]["province"]) == key), None)
    if match is not None:
        _start, end, _grp = groups[match]
        queue[end:end] = items
        if at_front and match > 0:
            move_construction_group(context, country_id, match, 0, authority=authority)
    elif at_front:
        pinned = _pinned(queue)
        queue[pinned:pinned] = items
    else:
        queue.extend(items)


def move_construction_group(context, country_id, group_index, target_index, *, authority="player"):
    """Move a grouped run of identical state projects to `target_index`."""
    queue = _country(context, country_id, authority).get("construction", [])
    _unpinned_entry(queue, group_index)
    groups = [items for _start, _end, items in queries.construction_groups(queue)]
    target = max(_pinned(queue), min(target_index, len(groups) - 1))
    groups.insert(target, groups.pop(group_index))
    queue[:] = [item for items in groups for item in items]


def adjust_construction_group(context, country_id, group_index, delta, *, authority="player"):
    """Add or remove one queued project at the end of a grouped row."""
    queue = _country(context, country_id, authority).get("construction", [])
    start, end, items = _unpinned_entry(queue, group_index)
    if delta > 0:
        head = items[0]
        province = world_for(context).id_to_province.get(head["province"])
        if province is None:
            raise ValueError("State is unavailable.")
        if error := queries.construction_error(context, country_id, province, head["building"]):
            raise ValueError(error)
        queue.insert(end, {"building": head["building"], "province": head["province"], "progress": 0})
    elif delta < 0 and end > start:
        queue.pop(end - 1)


def cancel_construction_group(context, country_id, group_index, *, authority="player"):
    """Cancel every project in a grouped row."""
    queue = _country(context, country_id, authority).get("construction", [])
    start, end, _items = _unpinned_entry(queue, group_index)
    del queue[start:end]


def cancel_state_construction(context, country_id, province, building=None, *, remove_all=False, authority="player"):
    """Remove the last queued `building` in `province`'s state, or all queued projects when `remove_all`."""
    queue = _country(context, country_id, authority).get("construction", [])
    site = queries.get_factory_site(context, province) or province
    if site is None:
        return False
    site_id = site["id"]
    if remove_all:
        before = len(queue)
        queue[:] = [item for item in queue if item["province"] != site_id]
        return len(queue) != before
    for index in range(len(queue) - 1, -1, -1):
        item = queue[index]
        if item["province"] == site_id and (building is None or item["building"] == building):
            queue.pop(index)
            return True
    return False


# --- Production lines ---
# A line always has at least one factory: one left with none is deleted (_drop_line).

def _drop_line(country, line):
    """Delete a line; a conversion line gives its older ship back to the stockpile."""
    lines = country.get("production", [])
    lines[:] = [other for other in lines if other is not line]
    if line.get("convert"):
        stockpile = country.setdefault("stockpile", {})
        stockpile[line["convert"]] = stockpile.get(line["convert"], 0) + 1


def trim_line_factories(country, industry):
    """Remove assignments beyond current capacity, starting with the last line.
    Military factories and dockyards are each trimmed on their own lines, and
    every line left with no factory is deleted."""
    lines = country.get("production", ())
    for naval, capacity in ((False, industry["military"]), (True, industry["dockyards"])):
        kind = [line for line in lines if queries.is_naval_line(line) == naval]
        excess = sum(line["factories"] for line in kind) - capacity
        for line in reversed(kind):
            if excess <= 0:
                break
            cut = min(excess, line["factories"])
            line["factories"] -= cut
            excess -= cut
    for line in [line for line in lines if line["factories"] <= 0]:
        _drop_line(country, line)


def _start_line(context, country_id, country, line):
    """Add a line with one free military factory, or for ships one free dockyard."""
    industry = queries.get_country_industry(context, country_id)
    total, assigned = queries.line_capacity_keys(line)
    if industry[total] - industry[assigned] <= 0:
        raise ValueError("No free dockyard." if queries.is_naval_line(line) else "No free military factory.")
    line["factories"] = 1
    country.setdefault("production", []).append(line)


def add_production_line(context, country_id, product, *, authority="player"):
    """Start a line with one free military factory, or for ships one free dockyard."""
    country = _country(context, country_id, authority)
    if product not in equipment.available_products(
            queries.get_unit_library(context), country.get("research", {}), context=context):
        raise ValueError("Equipment not researched.")
    _start_line(context, country_id, country,
                {"product": product, "factories": 0, "efficiency": c.LINE_START_EFFICIENCY, "progress": 0})


def add_conversion_line(context, country_id, ship, *, authority="player"):
    """Take an older ship out of the stockpile and start a line rebuilding it as
    the newest available version, with one free dockyard."""
    country = _country(context, country_id, authority)
    target = queries.ship_conversions(context, country).get(ship)
    if target is None:
        raise ValueError("No older ship to convert.")
    _start_line(context, country_id, country, {"product": target, "convert": ship, "factories": 0,
                                               "efficiency": c.LINE_START_EFFICIENCY, "progress": 0})
    country["stockpile"][ship] -= 1


def switch_line_product(context, country_id, index, product, *, authority="player"):
    """Make another available version of a line's land equipment; the line drops
    to LINE_SWITCH_EFFICIENCY if it was above it. Ship lines make one ship and end."""
    country = _country(context, country_id, authority)
    line = _entry(country.get("production", []), index)
    library = queries.get_unit_library(context)
    available = equipment.available_products(library, country.get("research", {}), context=context)
    if (line.get("convert") or product not in available or not available[product].slot
            or product not in equipment.product_versions(line["product"], available, library)):
        raise ValueError("That equipment cannot be made on this line.")
    line["product"] = product
    line["efficiency"] = min(line["efficiency"], c.LINE_SWITCH_EFFICIENCY)


def set_line_factories(context, country_id, index, factories, *, authority="player"):
    """Gives a line this many military factories, or for ships dockyards, as many as
    are free, up to LINE_MAX_FACTORIES. A line given none is deleted."""
    country = _country(context, country_id, authority)
    line = _entry(country.get("production", []), index)
    if type(factories) is not int:
        raise ValueError("Invalid factory count.")
    industry = queries.get_country_industry(context, country_id)
    total, assigned = queries.line_capacity_keys(line)
    free = industry[total] - industry[assigned] + line["factories"]
    line["factories"] = max(0, min(factories, free, c.LINE_MAX_FACTORIES))
    if line["factories"] <= 0:
        _drop_line(country, line)


def move_production_line(context, country_id, index, target, *, authority="player"):
    """Moves a line to this place in the list. Lines first in the list keep
    their factories longest when the country loses some."""
    lines = _country(context, country_id, authority).get("production", [])
    _entry(lines, index)
    lines.insert(max(0, min(target, len(lines) - 1)), lines.pop(index))


def remove_production_line(context, country_id, index, *, authority="player"):
    """Remove a line; a conversion line gives its older ship back to the stockpile."""
    country = _country(context, country_id, authority)
    _drop_line(country, _entry(country.get("production", []), index))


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
    return {"unit": unit_type, "province": province_id, "training": 0, "manpower": 0, "equipment": {}}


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
    bonuses = queries.get_infantry_research_bonuses(country, queries.get_tech_tree(context))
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
        days = queries.get_unit_training_days(library[unit_type], bonuses)
        if item["training"] < days - 1e-8 or queries.is_province_in_active_combat(context, province):
            continue
        if not counters:
            counters.append(queries.build_active_unit_counters(world.map_data, context=context))
        unit = queries.create_unit_dict(unit_type, country_id, library, infantry_bonuses=bonuses)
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

def add_building(context, country_id, province, building):
    """A finished awarded building, with the checks for starting one: "" when built, else
    why not. A factory goes in the city of the province's state."""
    if building == c.CORE_PROJECT:
        return "That building is unavailable."
    if error := queries.construction_error(context, country_id, province, building):
        return error
    queries.get_factory_site(context, province).setdefault("buildings", []).append(building)
    return ""
