"""Whether a unit class may enter a tile, unit move steps, and path-finding."""

import heapq
import math
import data.constants as c
from data.state_access import world_for
from data.queries.geometry import get_wrapped_x, is_sea_province, is_water_province
from data.queries.unit_info import is_warship
from data.queries.combat_state import get_unit_combat_owner, is_hostile_territory, is_land_combatant
from data.queries.diplomacy import are_at_war, has_military_access
from data.queries.factions import _DIPLO_LOCAL, friendly_nations_view
from data import queries


MAX_UNIT_ORDER_PATH = 200


def plan_unit_move_orders(context, records, destination, append=False):
    """Prepare the same selected-unit routes for execution and input availability."""
    choices = []
    for unit, origin in records:
        order = unit.get("order", {})
        old_path = (list(order.get("path", [])) if append and isinstance(order, dict)
                    and order.get("type") == "MOVE" else [])
        start = context.world.id_to_province.get(old_path[-1]) if old_path else origin
        if start is None:
            raise ValueError("A selected unit has an invalid queued route.")
        segment = queries.find_unit_move_path(
            unit, start, destination["id"], context.world.id_to_province, context.world.nation_data,
            context=context, use_progress=not old_path)
        if segment is None:
            raise ValueError("No legal route exists for every selected unit.")
        path = old_path + segment
        choices.append((unit, origin, {"type": "MOVE", "path": path} if path else None))
    return choices


def _can_unit_enter(unit, destination, nation_data, context):
    """Access rules of the province entered, wherever the unit comes from."""
    if is_water_province(destination) and not is_sea_province(destination):
        return False
    combat_owner = get_unit_combat_owner(unit)
    if is_warship(unit.get("type", ""), context=context):
        return can_ships_enter(combat_owner, destination, nation_data)
    return is_water_province(destination) or can_land_units_enter(combat_owner, destination, nation_data)


def _can_go_to_sea(unit, current_province, context, allow_embark):
    """Whether a unit can go from a province to the sea: land units embark on a coast."""
    return (is_water_province(current_province) or is_warship(unit.get("type", ""), context=context)
            or (allow_embark and current_province.get("is_coastal", False)))


def can_unit_move_step(unit, current_province, destination, nation_data, *, context=None, allow_embark=True):
    """Check the map edge and access rules for planning and execution."""
    if context is None:
        context = nation_data
    if not current_province or not destination:
        return False
    if destination.get("id") not in current_province.get("neighbors", []):
        return False
    return (_can_unit_enter(unit, destination, nation_data, context)
            and (not is_water_province(destination)
                 or _can_go_to_sea(unit, current_province, context, allow_embark)))


def _center_distance(world, origin, destination):
    a, b = origin.get("center"), destination.get("center")
    if not a or not b:
        return c.MOVEMENT_PIXELS_PER_SPEED
    width = getattr(world, "map_w", 0)
    bx = get_wrapped_x(a[0], b[0], width, bool(width and getattr(world, "loop_map", False)))
    return max(1.0, math.hypot(bx - a[0], b[1] - a[1]))


class MovementGeometry:
    """Read-only province order, neighbors and edge lengths for one map."""

    def __init__(self, world):
        self.province_order = {province["id"]: index for index, province in enumerate(world.map_data.values())}
        self.neighbors = {}
        self.distances = {}
        provinces = world.id_to_province
        for province_id, province in provinces.items():
            neighbors = tuple(sorted(province.get("neighbors", ()), key=str))
            self.neighbors[province_id] = neighbors
            self.distances[province_id] = {
                neighbor_id: _center_distance(world, province, provinces[neighbor_id])
                for neighbor_id in neighbors if neighbor_id in provinces
            }

    def __deepcopy__(self, memo):
        # Campaign replays and world snapshots share geometry without sharing live province records.
        return self


def move_neighbors(world, province):
    """Neighbors in the deterministic order used by movement searches."""
    geometry = getattr(world, "movement_geometry", None)
    if geometry is not None:
        neighbors = geometry.neighbors.get(province.get("id"))
        if neighbors is not None:
            return neighbors
    return sorted(province.get("neighbors", ()), key=str)


def move_step_distance(world, origin, destination):
    """Map pixels between neighboring province centers."""
    geometry = getattr(world, "movement_geometry", None)
    if geometry is not None:
        distances = geometry.distances.get(origin.get("id"))
        if distances is not None and (distance := distances.get(destination.get("id"))) is not None:
            return distance
    return _center_distance(world, origin, destination)


def movement_rate(country):
    """National multiplier for land and sea movement."""
    return max(0.0, 1.0 + queries.get_national_modifier(country, "movement_speed"))


def unit_travel_speeds(context, unit):
    """Land and sea speed ratings after national, equipment, and general modifiers."""
    nation_data = world_for(context).nation_data
    factor = movement_rate(nation_data.get(unit.get("owner"), {}))
    if factor <= 0:
        return 0.0, 0.0
    unit_type = unit.get("type", "")
    land_speed = None
    if queries.is_in_transport(unit):
        carried = queries.get_unit_library(context).get(unit["original_type"], {})
        land_speed = carried.get("speed", c.DEFAULT_UNIT_SPD)
    speed = queries.unit_movement_speed(unit, land_speed=land_speed)
    speed *= 1.0 + queries.unit_general_bonus(unit, nation_data, "speed")
    return speed * factor, (speed if is_warship(unit_type, context=context) else queries.get_unit_data()["convoy"]["speed"]) * factor


def _step_days(world, origin, destination, speeds):
    speed = speeds[is_water_province(destination)] * c.MOVEMENT_PIXELS_PER_SPEED
    return move_step_distance(world, origin, destination) / speed if speed > 0 else math.inf


def move_step_days(context, unit, origin, destination):
    return _step_days(world_for(context), origin, destination, unit_travel_speeds(context, unit))


def _route_legs(context, unit, origin, path):
    world = world_for(context)
    provinces = world.id_to_province
    speeds = unit_travel_speeds(context, unit)
    progress = move_progress(unit) if path[:1] == [unit.get("move_target")] else 0.0
    for province_id in path:
        destination = provinces.get(province_id)
        if destination is None:
            yield math.inf, 0.0
            return
        yield _step_days(world, origin, destination, speeds), progress
        origin, progress = destination, 0.0


def move_route_days(context, unit, origin, path):
    """Travel time remaining on the route, including partially traversed legs."""
    return sum(days * (1.0 - progress) if math.isfinite(days) else math.inf
               for days, progress in _route_legs(context, unit, origin, path))


def move_route_day_progress(context, unit, origin, path):
    """Complete legs and the fraction of the next leg reached in one day."""
    time_left = 1.0
    steps = 0
    for days, progress in _route_legs(context, unit, origin, path):
        if not math.isfinite(days):
            return steps, progress
        remaining = days * (1.0 - progress)
        if remaining > time_left + 1e-9:
            return steps, min(1.0, progress + max(0.0, time_left) / days)
        time_left -= remaining
        steps += 1
    return steps, 0.0


def unit_attacks_across(context, unit, target):
    """Whether a unit's step into target attacks enemy land units holding it.
    The unit then fights from where it stands instead of walking in
    (map_logic/system32/hour_processor.py). Warships never attack land."""
    if is_water_province(target) or not is_land_combatant(unit):
        return False
    nation_data = world_for(context).nation_data
    side = get_unit_combat_owner(unit)
    return (any(other.get("health", 0) > 0 and is_land_combatant(other)
                and are_at_war(side, get_unit_combat_owner(other), nation_data)
                for other in target.get("units", []))
            and unit_travel_speeds(context, unit)[0] > 0)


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


def move_route_enters_combat(context, unit, origin, *, path=None, viewer=None):
    """Whether this day's remaining route attacks outside friendly territory.

    A friendly first step cannot disguise an attack later in the same day.
    Steps queued for a later day do not prevent a withdrawal today.
    Fighting on friendly land does not turn a withdrawal into an offensive route.
    A preview viewer considers only hostile units the viewer can see.
    """
    world = world_for(context)
    side = get_unit_combat_owner(unit)
    friendly = friendly_nations_view(side, world.nation_data)
    if path is None:
        path = unit.get("order", {}).get("path", [])
    steps, _ = move_route_day_progress(context, unit, origin, path)
    for province_id in path[:steps]:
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
            or (step == 0 and not move_route_enters_combat(context, unit, province)))


def find_unit_move_path(unit, start_province, destination_id, id_to_province, nation_data, *,
                        context=None, use_progress=True):
    """Return a deterministic legal route, preferring land, or ``None`` if blocked.

    Paths contain destination province IDs only, matching the persisted MOVE
    order contract.  Neighbours are sorted so identical maps produce identical
    routes on every client and server.
    """
    return find_unit_move_paths_to_destinations(
        unit, start_province, (destination_id,), id_to_province, nation_data,
        context=context, use_progress=use_progress).get(destination_id)


def find_unit_move_paths_to_destinations(unit, start_province, destination_ids,
                                         id_to_province, nation_data, *, context=None, max_days=math.inf,
                                         allow_embark=True, use_progress=True):
    """Find legal routes, searching without new embarkations first."""
    if context is None:
        context = nation_data
    if not start_province:
        return {}
    destinations = list(dict.fromkeys(destination_id for destination_id in destination_ids or ()
                                      if destination_id in id_to_province))
    world = getattr(context, "world", context)
    speeds = unit_travel_speeds(context, unit)
    start_id = start_province.get("id")
    if max(speeds) <= 0:
        return {start_id: []} if start_id in destinations else {}
    progress = move_progress(unit) if use_progress else 0.0
    move_target = unit.get("move_target")
    # Province id -> whether the unit may enter it. A search reaches a province
    # from several neighbors, and the answer is the same from each.
    can_enter = {}

    def step_days(origin, neighbor, *, embark=False):
        neighbor_id = neighbor["id"]
        if neighbor_id not in can_enter:
            can_enter[neighbor_id] = _can_unit_enter(unit, neighbor, nation_data, context)
        if not can_enter[neighbor_id] or (is_water_province(neighbor)
                                          and not _can_go_to_sea(unit, origin, context, embark)):
            return math.inf
        duration = _step_days(world, origin, neighbor, speeds)
        if origin["id"] == start_id and neighbor["id"] == move_target and math.isfinite(duration):
            duration *= 1.0 - progress
        return duration

    paths = find_paths(world, start_province, destinations, id_to_province, step_days, max_days)
    unit_type = unit.get("type", "")
    if (allow_embark and len(paths) < len(destinations)
            and not is_warship(unit_type, context=context)):
        missing = [destination_id for destination_id in destinations if destination_id not in paths]
        paths.update(find_paths(world, start_province, missing, id_to_province,
                                lambda origin, neighbor: step_days(origin, neighbor, embark=True), max_days))
    return paths


def find_paths(world, start_province, destinations, id_to_province, step_cost, max_cost=math.inf):
    """Find least-cost routes with deterministic ties. Illegal steps cost infinity."""
    remaining = set(destinations)
    start_id = start_province.get("id")
    remaining.discard(start_id)

    frontier = [(0.0, start_id)]
    previous = {start_id: None}
    costs = {start_id: 0.0}
    while frontier and remaining:
        cost, current_id = heapq.heappop(frontier)
        if cost != costs[current_id]:
            continue
        remaining.discard(current_id)
        if not remaining:
            break
        current = id_to_province.get(current_id)
        if not current:
            continue
        for neighbor_id in move_neighbors(world, current):
            best = costs.get(neighbor_id, math.inf)
            if best <= cost:
                continue
            neighbor = id_to_province.get(neighbor_id)
            if neighbor is None:
                continue
            total = cost + step_cost(current, neighbor)
            if total >= best or total > max_cost:
                continue
            previous[neighbor_id] = current_id
            costs[neighbor_id] = total
            heapq.heappush(frontier, (total, neighbor_id))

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


# --- Whether a unit class may enter a tile, before path-finding ---

def needs_military_access_request(moving_nation, target_owner, nation_data):
    """False if moving_nation can already enter target_owner's territory.

    Covers explicit grants as well as implicit access via puppet/master,
    faction, or alliance ties, so the AI doesn't ask for something it
    (or its allies) already has.
    """
    if has_military_access(moving_nation, target_owner, nation_data):
        return False
    if target_owner in friendly_nations_view(moving_nation, nation_data):
        return False
    return True


def _resolve_owned_tile_entry(moving_nation, target_owner, nation_data):
    if has_military_access(moving_nation, target_owner, nation_data):
        return True
    return target_owner in friendly_nations_view(moving_nation, nation_data)


def _can_enter_owned_tile(moving_nation, target_owner, nation_data):
    """The shared tail of the naval and land movement rules."""
    store = getattr(_DIPLO_LOCAL, "store", None)
    if store is None:
        return _resolve_owned_tile_entry(moving_nation, target_owner, nation_data)

    entry = store["entry"]
    entry = store["entry"]
    # The answer turns on who owns the tile, not which tile it is, so a snapshot
    # only has to settle it once per nation pairing instead of once per tile.
    key = (id(nation_data), moving_nation, target_owner)
    if key not in entry:
        entry[key] = _resolve_owned_tile_entry(moving_nation, target_owner, nation_data)
    return entry[key]


def can_ships_enter(moving_nation, target_province, nation_data):
    """Centralized rules for naval movement."""
    if is_water_province(target_province): return True
    if not target_province.get("is_coastal", False): return False

    # Ships can dock in a friendly port, but cannot land on unclaimed shores
    # to claim them -- taking territory is a job for land units.
    target_owner = target_province.get("owner", "Unclaimed")
    return _can_enter_owned_tile(moving_nation, target_owner, nation_data)


def can_land_units_enter(moving_nation, target_province, nation_data):
    """Centralized rules for land movement."""
    if is_water_province(target_province): return False

    target_owner = target_province.get("owner", "Unclaimed")
    hour_start_owner = target_province.get("_hour_start_owner", target_owner)

    # If the tile was captured THIS HOUR, we evaluate entry based on the original owner
    # to prevent movement execution order from blocking units moving in the exact same hour.
    if current_owner := target_owner:
        if hour_start_owner != current_owner:
            target_owner = hour_start_owner

    if target_owner in c.OWNERLESS_OWNERS: return True
    if are_at_war(moving_nation, target_owner, nation_data): return True

    return _can_enter_owned_tile(moving_nation, target_owner, nation_data)
