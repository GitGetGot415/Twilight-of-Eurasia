"""Prepare and apply unit orders."""

import copy
from dataclasses import dataclass

from data import queries
from data.state_access import world_for

DISBAND_BLOCKED_MESSAGE = "Unit disbanding is disabled."

@dataclass(frozen=True)
class UnitActionResult:
    order: object
    changed: bool


def place_units(context, province, country, unit_type, quantity=1):
    """Place units directly for an editor brush or an authored scenario reward."""
    library = queries.get_unit_library(context)
    if unit_type not in library:
        raise ValueError("This unit's family is disabled in the map's defaults.")
    nation = world_for(context).nation_data.get(country, {})
    bonuses = queries.get_infantry_research_bonuses(nation, queries.get_tech_tree(context))
    units = [queries.create_unit_dict(unit_type, country, library, infantry_bonuses=bonuses)
             for _ in range(quantity)]
    province.setdefault("units", []).extend(units)


def _check_unit(country_id, province, unit):
    """Refuse a unit of another country, or one that left the province."""
    if unit.get("owner") != country_id:
        raise ValueError("You cannot command that unit.")
    if not any(current is unit for current in province.get("units", [])):
        raise ValueError("The unit is no longer in that province.")


def _set_order(unit, result):
    if result.changed:
        if result.order is None:
            unit.pop("order", None)
        else:
            unit["order"] = copy.deepcopy(result.order)


def _prepare_order(context, country_id, province, unit, order):
    """Check the unit and derive its order without modifying it."""
    _check_unit(country_id, province, unit)
    canonical = canonical_order(context, province, unit, order)
    return UnitActionResult(canonical, canonical != unit.get("order"))


def apply_action(context, country_id, province, unit, order):
    """Recheck the unit and its state before replacing an order."""
    result = _prepare_order(context, country_id, province, unit, order)
    _set_order(unit, result)
    return result


def apply_army_move(context, country_id, province, unit, path, *, offensive_army=None):
    """Validate an automatic route and record its army source."""
    try:
        result = _prepare_order(context, country_id, province, unit, {"type": "MOVE", "path": path})
    except ValueError:
        return False
    order = result.order
    if path:
        order["source"] = "army"
        if offensive_army is not None:
            order["offensive_army"] = offensive_army
    _set_order(unit, UnitActionResult(order, order != unit.get("order")))
    return True


def cancel_action(context, country_id, province, unit):
    return apply_action(context, country_id, province, unit, None)


def apply_batch(context, country_id, choices):
    """Check every order before giving any of them."""
    prepared = []
    for unit, province, order in choices:
        result = _prepare_order(context, country_id, province, unit, order)
        prepared.append((unit, result))
    for unit, result in prepared:
        _set_order(unit, result)
    return [result for _, result in prepared]


def canonical_order(context, province, unit, order):
    """Validate and normalize a unit order."""
    world_state = world_for(context)
    if order is not None and not isinstance(order, dict):
        raise ValueError("Invalid unit order.")
    if order is None or order == {}:
        return None
    kind = order.get("type")
    if not isinstance(kind, str):
        raise ValueError("Invalid unit order type.")
    if kind == "MOVE":
        path = order.get("path", [])
        if (not isinstance(path, list) or len(path) > queries.MAX_UNIT_ORDER_PATH
                or any(isinstance(province_id, bool) or not isinstance(province_id, int)
                       for province_id in path)):
            raise ValueError("Invalid movement path.")
        if not path:
            return {"type": "MOVE", "path": []}
        speeds = queries.unit_travel_speeds(context, unit)
        previous = province
        for province_id in path:
            destination = queries.province_for_order(context, province_id)
            if not queries.can_unit_move_step(
                    unit, previous, destination, world_state.nation_data, context=context):
                raise ValueError("That unit cannot enter a province in this path.")
            if speeds[queries.is_water_province(destination)] <= 0:
                raise ValueError("That unit cannot move at its current speed.")
            previous = destination
        return {"type": "MOVE", "path": list(path)}
    raise ValueError("Unknown unit order.")


def disband_units(context, country_id, choices):
    """Disband units at once. Each one's equipment, and its manpower, go back to
    its owner in proportion to its health. Every unit is checked before any is
    removed. choices: [(unit, province)]."""
    world_state = world_for(context)
    country = world_state.nation_data.get(country_id)
    if not queries.can_disband_units(country):
        raise ValueError(DISBAND_BLOCKED_MESSAGE)
    for unit, province in choices:
        _check_unit(country_id, province, unit)
    library = queries.get_unit_library(context)
    for unit, province in choices:
        _return_to_stockpile(country, unit, library)
        units = province["units"]
        del units[next(index for index, current in enumerate(units) if current is unit)]
    queries.prune_armies(world_state.nation_data, world_state.map_data)


def _return_to_stockpile(country, unit, unit_library):
    unit_type = queries.get_base_unit_type(unit)
    share = max(0.0, min(1.0, unit.get("health", 0) / max(1, unit.get("max_health", 1))))
    stockpile = country.setdefault("stockpile", {})
    if unit.get("equipment_requirements"):
        for model, amount in unit["equipment"].items():
            stockpile[model] = stockpile.get(model, 0) + amount
    else:
        stockpile[unit_type] = stockpile.get(unit_type, 0) + share
    country["manpower"] = country.get("manpower", 0) + share * unit_library.get(unit_type, {}).get("cost_manpower", 0)
