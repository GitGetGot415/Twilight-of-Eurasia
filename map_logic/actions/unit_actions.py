"""Prepare and apply unit orders."""

import copy
from dataclasses import dataclass

from data import queries
from data.state_access import world_for, session_for

DISBAND_BLOCKED_MESSAGE = "Unit disbanding is disabled."

@dataclass(frozen=True)
class UnitActionResult:
    order: object
    changed: bool


def place_units(context, province, country, unit_type, quantity=1, *, before_change=None):
    """Place units directly for an editor brush or an authored scenario reward."""
    library = queries.get_unit_library(context)
    if unit_type not in library:
        raise ValueError("This unit's family is disabled in the map's defaults.")
    nation = world_for(context).nation_data.get(country, {})
    bonuses = queries.get_infantry_research_bonuses(nation, queries.get_tech_tree(context))
    units = [queries.create_unit_dict(unit_type, country, library, infantry_bonuses=bonuses)
             for _ in range(quantity)]
    if units and before_change:
        before_change()
    province.setdefault("units", []).extend(units)


def unit_permission(context, country_id, unit, *, authority="player"):
    if unit.get("owner") != country_id:
        return False
    if authority == "simulation":
        return True
    session = session_for(context)
    return session.player_country == country_id


def prepare_action(context, country_id, province, unit, order):
    """Derive an order without modifying the unit."""
    if unit.get("owner") != country_id:
        raise ValueError("Players may only order their own units.")
    existing = unit.get("order")
    if isinstance(existing, dict) and isinstance(order, dict) and order:
        kind = order.get("type")
        if not isinstance(kind, str):
            raise ValueError("Invalid unit order type.")
        if (existing.get("type") == kind and (kind == "DISBAND" or (
                kind == "UPGRADE" and existing.get("target_type") == order.get("target_type")))):
            # Progress belongs to the existing order.
            if kind == "DISBAND":
                canonical_order(context, country_id, province, unit, order)
            return UnitActionResult(copy.deepcopy(existing), False)
    canonical = canonical_order(context, country_id, province, unit, order)
    return UnitActionResult(canonical, canonical != existing)


def _set_order(unit, result):
    if result.changed:
        if result.order is None:
            unit.pop("order", None)
        else:
            unit["order"] = copy.deepcopy(result.order)


def _prepare_order_at_province(context, country_id, province, unit, order, authority):
    if not unit_permission(context, country_id, unit, authority=authority):
        raise ValueError("You cannot command that unit.")
    if not any(current is unit for current in province.get("units", [])):
        raise ValueError("The unit is no longer in that province.")
    return prepare_action(context, country_id, province, unit, order)


def apply_action(context, country_id, province, unit, order, *, authority="player"):
    """Recheck authority and state before replacing an order."""
    result = _prepare_order_at_province(context, country_id, province, unit, order, authority)
    _set_order(unit, result)
    return result


def apply_army_move(context, country_id, province, unit, path, *, offensive_army=None):
    """Validate an automatic route and record its army source."""
    try:
        result = _prepare_order_at_province(
            context, country_id, province, unit, {"type": "MOVE", "path": path}, "simulation")
    except ValueError:
        return False
    order = result.order
    if path:
        order["source"] = "army"
        if offensive_army is not None:
            order["offensive_army"] = offensive_army
    _set_order(unit, UnitActionResult(order, order != unit.get("order")))
    return True


def cancel_action(context, country_id, province, unit, *, authority="player"):
    return apply_action(context, country_id, province, unit, None, authority=authority)


def apply_batch(context, country_id, choices, *, authority="player"):
    """Check every order before giving any of them."""
    prepared = []
    for unit, province, order in choices:
        result = _prepare_order_at_province(context, country_id, province, unit, order, authority)
        prepared.append((unit, result))
    for unit, result in prepared:
        _set_order(unit, result)
    return [result for _, result in prepared]


def _in_combat(context, country_id, province, cache):
    key = (country_id, id(province))
    if cache is not None and key in cache:
        return cache[key]
    result = queries.is_province_in_active_combat(context, province)
    if cache is not None:
        cache[key] = result
    return result


def maintenance_order(context, country_id, province, unit, kind, *, combat_cache=None):
    """Return the new upgrade order offered at this location."""
    if kind != "UPGRADE":
        raise ValueError("Unknown maintenance order.")
    world = world_for(context)
    source = unit.get("type", "")
    research = world.nation_data.get(country_id, {}).get("research", {})
    in_combat = _in_combat(context, country_id, province, combat_cache)
    if unit.get("equipment_requirements"):
        raise ValueError("Land equipment upgrades automatically.")
    library = queries.get_unit_library(context)
    target = queries.get_upgrade_target(source, research, library, queries.get_tech_tree(context), context=context)
    if not target or not queries.is_unit_unlocked(target, research, library, context=context):
        raise ValueError("Upgrade: maximum level reached")
    if in_combat:
        raise ValueError("Upgrade: unavailable in combat")
    if province.get("owner") != country_id:
        raise ValueError("Upgrade: requires your own province")
    if world.nation_data.get(country_id, {}).get("stockpile", {}).get(target, 0) < 1:
        raise ValueError("Upgrade: no equipment in the stockpile")
    return {"type": kind, "days_left": 1, "target_type": target}


def canonical_order(context, country_id, province, unit, order):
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
    if kind == "DISBAND":
        if not queries.can_disband_units(world_state.nation_data.get(country_id)):
            raise ValueError(DISBAND_BLOCKED_MESSAGE)
        return {"type": "DISBAND", "days_left": 1}
    if kind == "UPGRADE":
        proposed = maintenance_order(context, country_id, province, unit, kind)
        if order.get("target_type") != proposed["target_type"]:
            raise ValueError("Invalid unit upgrade.")
        return proposed
    raise ValueError("Unknown unit order.")
