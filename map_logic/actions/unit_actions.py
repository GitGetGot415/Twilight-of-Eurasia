"""Prepare and apply unit orders."""

import copy
from dataclasses import dataclass

from data import queries
from data.state_access import world_for, session_for

# Only local commands can ask the server-side rule to choose the conversion target.
AUTO_CONVERSION_TARGET = object()


@dataclass(frozen=True)
class UnitActionResult:
    order: object
    changed: bool


def place_units(context, province, country, unit_type, quantity=1, *, before_change=None):
    """Place units directly for an editor brush or an authored scenario reward."""
    world = world_for(context)
    library = queries.get_unit_library(context)
    if unit_type not in library:
        raise ValueError("This unit's family is disabled in the map's defaults.")
    units = [queries.create_unit_dict(unit_type, country, library, world.nation_data) for _ in range(quantity)]
    if units and before_change:
        before_change()
    province.setdefault("units", []).extend(units)


def unit_permission(context, country_id, unit, *, authority="player"):
    if unit.get("owner") != country_id:
        return False
    if authority in ("ai", "server", "setup"):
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
        identity_keys = {"UPGRADE": ("target_type",), "CONVERT": ("to",)}.get(kind, ())
        if (kind in ("UPGRADE", "CONVERT", "DISBAND") and existing.get("type") == kind
                and all(existing.get(key) == order.get(key) for key in identity_keys)):
            # Progress belongs to the existing order.
            return UnitActionResult(copy.deepcopy(existing), False)
    canonical = canonical_order(context, country_id, province, unit, order)
    return UnitActionResult(canonical, canonical != existing)


def _set_order(unit, result):
    if result.changed:
        if result.order is None:
            unit.pop("order", None)
        else:
            unit["order"] = copy.deepcopy(result.order)


def apply_action(context, country_id, province, unit, order, *, authority="player"):
    """Recheck authority and state before replacing an order."""
    if not unit_permission(context, country_id, unit, authority=authority):
        raise ValueError("You cannot command that unit.")
    if not any(current is unit for current in province.get("units", [])):
        raise ValueError("The unit is no longer in that province.")
    result = prepare_action(context, country_id, province, unit, order)
    _set_order(unit, result)
    return result


def cancel_action(context, country_id, province, unit, *, authority="player"):
    return apply_action(context, country_id, province, unit, None, authority=authority)


def apply_batch(context, country_id, choices, *, authority="player"):
    """Check every order before giving any of them."""
    prepared = []
    for unit, province, order in choices:
        if not unit_permission(context, country_id, unit, authority=authority):
            raise ValueError("You cannot command that unit.")
        if not any(current is unit for current in province.get("units", [])):
            raise ValueError("The selected unit moved.")
        prepared.append((unit, prepare_action(context, country_id, province, unit, order)))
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
    """Return the new upgrade or conversion order offered at this location."""
    world = world_for(context)
    source = unit.get("type", "")
    research = world.nation_data.get(country_id, {}).get("research", {})
    in_combat = _in_combat(context, country_id, province, combat_cache)
    if kind == "UPGRADE":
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
        return {"type": kind, "turns_left": 1, "target_type": target}

    if kind != "CONVERT":
        raise ValueError("Unknown maintenance order.")
    if in_combat:
        raise ValueError("Convert: unavailable in combat")
    water = queries.is_water_province(province)
    coastal = province.get("is_coastal", False)
    if source.startswith("Convoy"):
        if water:
            raise ValueError("Convert: convoy needs land")
        return {"type": kind, "turns_left": 1, "to": "Land Unit"}
    if conversion := queries.truck_ship_conversion_order(unit, world.scenario_settings, context=context):
        packing_ship = conversion["to"] == "Truck"
        if packing_ship and research.get("trucks", 0) < 1:
            raise ValueError("Convert: requires Trucks research")
        if not coastal and (water if packing_ship else not water):
            raise ValueError("Convert: requires a coast")
        return conversion
    if not coastal and not water:
        raise ValueError("Convert: requires a coast")
    return {"type": kind, "turns_left": 1, "to": "Convoy"}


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
        previous = province
        for province_id in path:
            destination = queries.province_for_order(context, province_id)
            if not queries.can_unit_move_step(
                    unit, previous, destination, world_state.nation_data, context=context):
                raise ValueError("That unit cannot enter a province in this path.")
            previous = destination
        return {"type": "MOVE", "path": list(path)}
    if kind == "BOMBARD":
        target = queries.province_for_order(context, order.get("target_id"))
        unit_type = unit.get("type", "")
        if (queries.is_water_province(province)
                and not (unit.get("naval_unit") or queries.is_naval_unit(unit_type, context=context))):
            raise ValueError("That unit cannot bombard from water.")
        targets = queries.get_bombardment_targets(
            province, world_state.id_to_province, queries.get_bombardment_range(unit_type, context=context))
        if target["id"] not in targets:
            raise ValueError("Bombardment target is out of range.")
        return {"type": "BOMBARD", "target_id": target["id"]}
    if kind == "DISBAND":
        return {"type": "DISBAND", "turns_left": 1}
    if kind in ("UPGRADE", "CONVERT"):
        proposed = maintenance_order(context, country_id, province, unit, kind)
        if kind == "UPGRADE" and order.get("target_type") != proposed["target_type"]:
            raise ValueError("Invalid unit upgrade.")
        if kind == "CONVERT":
            target = order.get("to")
            if target is not AUTO_CONVERSION_TARGET and target != proposed["to"]:
                raise ValueError("Invalid unit conversion.")
            existing = unit.get("order")
            if (proposed["to"] in ("Truck", "Ship") and isinstance(existing, dict)
                    and existing.get("type") == kind and existing.get("to") == proposed["to"]
                    and type(existing.get("turns_left")) is int and existing["turns_left"] > 0):
                return copy.deepcopy(existing)
        return proposed
    raise ValueError("Unknown unit order.")
