"""Unit move steps and path-finding."""

import collections
import data.constants as c
from data.state_access import world_for
from data.queries.geometry import is_water_province
from data.queries.unit_info import is_warship
from data.queries.combat_state import get_unit_combat_owner, is_hostile_territory, is_land_combatant
from data.queries.diplomacy import are_at_war
from data.queries.factions import friendly_nations_view
from data.queries.movement_access import can_land_units_enter, can_ships_enter
from data import queries


def plan_unit_move_orders(context, records, destination, append=False):
    """Prepare the same selected-unit routes for execution and input availability."""
    choices = []
    for unit, origin in records:
        order = unit.get("order", {})
        if isinstance(order, dict) and order.get("type") in c.MULTI_TURN_ORDER_TYPES:
            raise ValueError("Cannot move units with a blocking order.")
        old_path = (list(order.get("path", [])) if append and isinstance(order, dict)
                    and order.get("type") == "MOVE" else [])
        start = context.world.id_to_province.get(old_path[-1]) if old_path else origin
        if start is None:
            raise ValueError("A selected unit has an invalid queued route.")
        segment = queries.find_unit_move_path(
            unit, start, destination["id"], context.world.id_to_province, context.world.nation_data, context=context)
        if segment is None:
            raise ValueError("No legal route exists for every selected unit.")
        path = old_path + segment
        choices.append((unit, origin, {"type": "MOVE", "path": path} if path else None))
    return choices


def can_unit_move_step(unit, current_province, destination, nation_data, *, context=None, allow_embark=True):
    """Check the map edge and access rules for planning and execution."""
    if context is None:
        context = nation_data
    if not current_province or not destination:
        return False
    if destination.get("id") not in current_province.get("neighbors", []):
        return False
    combat_owner = get_unit_combat_owner(unit)
    unit_type = unit.get("type", "")
    if is_warship(unit_type, context=context):
        return can_ships_enter(combat_owner, destination, nation_data)
    if not is_water_province(destination):
        return can_land_units_enter(combat_owner, destination, nation_data)
    # A packed warship uses its own Truck/Ship conversion at a coast.
    if unit_type.startswith("Truck"):
        return False
    return (is_water_province(current_province)
            or (allow_embark and current_province.get("is_coastal", False)))


def move_step_speed(unit, destination, *, context=None):
    """Use convoy speed from the first step into water."""
    if is_water_province(destination) and not is_warship(unit.get("type", ""), context=context):
        return c.CONVOY_SPEED
    return queries.unit_movement_speed(unit)


def move_route_day_steps(context, unit, path):
    """Count the route's steps that fit into a day at their movement speeds."""
    provinces = world_for(context).id_to_province
    time_left = 1.0
    steps = 0
    for province_id in path:
        destination = provinces.get(province_id)
        if destination is None:
            break
        speed = move_step_speed(unit, destination, context=context)
        if speed <= 0:
            break
        time_left -= 1 / speed
        if time_left < -1e-9:
            break
        steps += 1
    return steps


def unit_attacks_across(context, unit, target):
    """Whether a unit's step into target attacks enemy land units holding it.
    The unit then fights from where it stands instead of walking in
    (map_logic/system32/hour_processor.py). Warships never attack land."""
    if is_water_province(target) or not is_land_combatant(unit):
        return False
    nation_data = world_for(context).nation_data
    side = get_unit_combat_owner(unit)
    return any(other.get("health", 0) > 0 and is_land_combatant(other)
               and are_at_war(side, get_unit_combat_owner(other), nation_data)
               for other in target.get("units", []))


def attackers_of(context, province):
    """[(unit, origin province)] for every land unit attacking province from a neighbouring one."""
    if is_water_province(province) or not province.get("units"):
        return []
    world = world_for(context)
    province_id = province["id"]
    records = []
    for neighbor_id in province.get("neighbors", []):
        origin = world.id_to_province.get(neighbor_id)
        if origin is None:
            continue
        for unit in origin.get("units", []):
            order = unit.get("order")
            # Read once: the map draws while a day's thread changes routes.
            first_step = order.get("path", [])[:1] if isinstance(order, dict) and order.get("type") == "MOVE" else []
            if (first_step == [province_id] and unit.get("health", 0) > 0
                    and unit_attacks_across(context, unit, province)):
                records.append((unit, origin))
    return records


def move_progress(unit):
    """How far, from 0 to 1, a unit has walked toward the first province of its route."""
    order = unit.get("order")
    path = order.get("path") if isinstance(order, dict) else None
    # Sliced rather than indexed: the map draws while a day's thread changes routes.
    return unit.get("move_progress", 0.0) if path and path[:1] == [unit.get("move_target")] else 0.0


def move_route_enters_combat(context, unit, *, path=None, step=0, viewer=None):
    """Whether this turn's remaining route attacks outside friendly territory.

    A friendly first step cannot disguise an attack later in the same turn.
    Steps queued for a later turn do not prevent a withdrawal this turn.
    Fighting on friendly land does not turn a withdrawal into an offensive route.
    A preview viewer considers only hostile units the viewer can see.
    """
    world = world_for(context)
    side = get_unit_combat_owner(unit)
    friendly = friendly_nations_view(side, world.nation_data)
    if path is None:
        path = unit.get("order", {}).get("path", [])
    for province_id in path[:max(0, move_route_day_steps(context, unit, path) - step)]:
        province = world.id_to_province.get(province_id)
        if province is None:
            continue
        owner = province.get("owner", "Unclaimed")
        if is_hostile_territory(side, owner, world.nation_data):
            return True
        if owner not in friendly and (viewer is None or queries.is_province_visible(context, province_id)) and any(
                other.get("health", 0) > 0 and are_at_war(side, get_unit_combat_owner(other), world.nation_data)
                and (viewer is None or queries.is_unit_visible_to(other, viewer, province, world.nation_data))
                for other in province.get("units", [])):
            return True
    return False


def can_unit_leave_current_combat(context, unit, province, *, step=0):
    """Allow a first-step friendly withdrawal, but never an advance out of combat."""
    return (not queries.is_nation_in_combat_here(get_unit_combat_owner(unit), province, world_for(context).nation_data)
            or (step == 0 and not move_route_enters_combat(context, unit, step=step)))


def find_unit_move_path(unit, start_province, destination_id, id_to_province, nation_data, *, context=None):
    """Return a deterministic legal route, preferring land, or ``None`` if blocked.

    Paths contain destination province IDs only, matching the persisted MOVE
    order contract.  Neighbours are sorted so identical maps produce identical
    routes on every client and server.
    """
    return find_unit_move_paths_to_destinations(
        unit, start_province, (destination_id,), id_to_province, nation_data,
        context=context).get(destination_id)


def find_unit_move_paths_to_destinations(unit, start_province, destination_ids,
                                         id_to_province, nation_data, *, context=None, max_steps=None,
                                         allow_embark=True):
    """Find legal routes, searching without new embarkations first."""
    if context is None:
        context = nation_data
    if not start_province:
        return {}
    destinations = dict.fromkeys(destination_id for destination_id in destination_ids or ()
                                if destination_id in id_to_province)
    paths = _find_paths(unit, start_province, destinations, id_to_province, nation_data,
                        context, max_steps, allow_embark=False)
    unit_type = unit.get("type", "")
    if (allow_embark and len(paths) < len(destinations) and not unit_type.startswith("Truck")
            and not is_warship(unit_type, context=context)):
        missing = [destination_id for destination_id in destinations if destination_id not in paths]
        paths.update(_find_paths(unit, start_province, missing, id_to_province, nation_data,
                                 context, max_steps, allow_embark=True))
    return paths


def _find_paths(unit, start_province, destinations, id_to_province, nation_data, context, max_steps, *, allow_embark):
    remaining = set(destinations)
    start_id = start_province.get("id")
    remaining.discard(start_id)

    frontier = collections.deque([start_id])
    previous = {start_id: None}
    steps = {start_id: 0} if max_steps is not None else None
    while frontier and remaining:
        current_id = frontier.popleft()
        if steps is not None and steps[current_id] >= max_steps:
            continue
        current = id_to_province.get(current_id)
        if not current:
            continue
        for neighbor_id in sorted(current.get("neighbors", []), key=str):
            if neighbor_id in previous:
                continue
            neighbor = id_to_province.get(neighbor_id)
            if not can_unit_move_step(unit, current, neighbor, nation_data, context=context,
                                      allow_embark=allow_embark):
                continue
            previous[neighbor_id] = current_id
            if steps is not None:
                steps[neighbor_id] = steps[current_id] + 1
            remaining.discard(neighbor_id)
            if not remaining:
                break
            frontier.append(neighbor_id)

    paths = {}
    for destination_id in destinations:
        if destination_id not in previous:
            continue
        path = []
        cursor = destination_id
        while cursor != start_id:
            path.append(cursor)
            cursor = previous[cursor]
        paths[destination_id] = path[::-1]
    return paths
