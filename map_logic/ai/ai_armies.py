"""The AI's unit orders: armies on fronts, and a few rules for everything else.

Land divisions are grouped into one army for every country the AI is at war
with across a land border. At peace, or when no enemy shares a land border,
one army watches the border with each neighbour that is not a friend.
Each front gets a share of the divisions weighted by the enemy strength facing
it (fronts.quotas), and a division stays in its army while that army still
wants it, so armies do not reshuffle every day.

An army at war goes on the offensive, toward the enemy's cities (or all its
land when it has none), when its strength is at least AI_ATTACK_RATIO times
what faces it. It keeps attacking while that ratio stays above AI_HALT_RATIO.
map_logic/system32/fronts.py places the divisions and runs the attacks every
day, as it does for the player's armies.

A country at war with no land front against any enemy invades by sea: about
INVASION_SHARE of its divisions walk to a port, embark as convoys, and land on
the enemy coast with the least visible defence, nearest first. Once ashore it
has a land front like any other. Divisions that cannot reach their front over
land are shipped the same way to a coastal province on it. Either kind of
trip is an army with "invasion" on its record (_sail), one at a time.

The other units follow short rules: warships at war attack enemy ships close
by when together they outweigh them by AI_ATTACK_RATIO; and land units at sea
make for the nearest coast of their own. Damaged units reinforce by themselves
(industry_processor).

Armies without a general get the best free one, through the same assignment
as the player's picker (_assign_generals).

The AI sees what fog of war lets it see.
"""

import collections
import heapq
import math

import data.constants as c
from data import queries
from data.state_access import world_for
from map_logic.actions import unit_actions
from map_logic.ai import ai_world
from map_logic.system32 import fronts

#: An army attacks once its strength is this many times what faces it...
AI_ATTACK_RATIO = 1.3
#: ...and keeps attacking until it falls below this many times.
AI_HALT_RATIO = 0.9
#: Travel days a warship looks for enemy ships to attack.
NAVAL_REACH_DAYS = 4
#: Travel days a land unit at sea looks for a coast of its own.
LANDING_REACH_DAYS = 36
#: Share of a country's divisions that go on a naval invasion...
INVASION_SHARE = 0.5
#: ...when at least this many can reach the port.
INVASION_MIN = 2
#: Travel days a convoy route from port to coast may cover.
SEA_REACH_DAYS = 45
#: Days the divisions of a sea trip have to reach the port; those still on the
#: way are left behind when the rest embark.
GATHER_DAYS = 20
#: A sea trip still under way after this many days is given up.
SEA_TRIP_DAYS = 60


def process_ai_unit_orders(context, *, countries=None):
    """Give the units of these AI countries (every active one by default) their orders."""
    world_state = world_for(context)
    countries = queries.get_active_ai_nations(context) if countries is None else countries
    world = ai_world.for_screen(context)
    queries.ensure_unit_ids(world_state.map_data)
    index = fronts.Index(world_state)
    with queries.diplomacy_snapshot():
        for country in countries:
            if queries.movement_rate(world_state.nation_data.get(country, {})) <= 0:
                continue
            units = list(world.units_by_owner.get(country, ()))
            if not units:
                continue
            enemies = _enemies(context, country)
            _organize_armies(context, world, index, country, enemies, units)
            _assign_generals(world_state, country)
            if enemies:
                _navy(context, world, country, units)
            _landings(context, index, country, units)


def _assign_generals(world_state, country):
    """Give the largest armies without a general the free active generals, best first."""
    nation_data, map_data = world_state.nation_data, world_state.map_data
    armies = queries.get_armies(country, nation_data, map_data)
    taken = {army.get("general_id") for army in armies}
    generals = queries.get_generals(country, nation_data)
    free = sorted((general_id for general_id, general in generals.items()
                   if general.get("active") and general_id not in taken),
                  key=lambda general_id: (-sum(generals[general_id][stat] for stat in c.GENERAL_STATS), general_id))
    waiting = sorted((army for army in armies if not army.get("general_id")),
                     key=lambda army: (-len(army.get("unit_ids", ())), army["id"]))
    for army, general_id in zip(waiting, free):
        queries.assign_army_general(country, army["id"], general_id, nation_data, map_data)


def _enemies(context, country):
    """Countries at war with this one."""
    world_state = world_for(context)
    enemies = world_state.nation_data[country].get("at_war_with", [])
    return sorted(enemy for enemy in enemies if enemy in world_state.nation_data)


def _busy(unit):
    order = unit.get("order")
    return isinstance(order, dict) and order.get("type") in c.MULTI_DAY_ORDER_TYPES


def _apply(context, country, province, unit, order):
    """Give an order through the shared order owner; False when the rules refuse it."""
    try:
        unit_actions.apply_action(context, country, province, unit, order, authority="simulation")
    except ValueError:
        return False
    return True


def _visible_hostile_strength(context, world, country, province):
    """Strength of the units on province at war with country that country can see."""
    nation_data = world_for(context).nation_data
    visible = world.visible_provinces(country)
    return sum(queries.calculate_unit_strength(unit, nation_data) for unit in province.get("units", ())
               if unit.get("health", 0) > 0
               and queries.are_at_war(country, queries.get_unit_combat_owner(unit), nation_data)
               and queries.is_unit_visible_on_map(unit, country, province, nation_data, visible))


# --- Armies ------------------------------------------------------------------

def _facing_strength(context, world, country, enemy, front):
    """Strength of enemy's units country can see across the front, and one
    province further in."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    visible = world.visible_provinces(country)
    near = {enemy_id for across in front.values() for enemy_id in across}
    for province_id in list(near):
        for neighbor_id in world_state.id_to_province[province_id].get("neighbors", []):
            neighbor = world_state.id_to_province.get(neighbor_id)
            if neighbor is not None and neighbor.get("owner") == enemy:
                near.add(neighbor_id)
    total = 0.0
    for province_id in near:
        province = world_state.id_to_province[province_id]
        for unit in province.get("units", ()):
            side = queries.get_unit_combat_owner(unit)
            if (unit.get("health", 0) > 0
                    and (side == enemy or queries.are_at_war(country, side, nation_data))
                    and queries.is_unit_visible_on_map(unit, country, province, nation_data, visible)):
                total += queries.calculate_unit_strength(unit, nation_data)
    return total


def _rivals(context, world, country):
    """Every bordering country that is not a friend."""
    nation_data = world_for(context).nation_data
    friends = set(queries.get_all_friendly_nations(country, nation_data))
    return [neighbor for neighbor in sorted(world.neighbors.get(country, ()))
            if neighbor in nation_data and neighbor not in friends]


def _center(provinces):
    xs = [province["center"][0] for province in provinces]
    ys = [province["center"][1] for province in provinces]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def _targets(index, enemy):
    """Where an offensive against enemy heads: its cities, whose victory points
    decide when it capitulates, or all its land."""
    land = index.provinces.get(enemy, ())
    cities = [province["id"] for province in land if queries.get_victory_points(province)]
    return sorted(cities or [province["id"] for province in land])


def _organize_armies(context, world, index, country, enemies, units):
    """One army per front, sized by the strength facing it, each with its
    offensive started or halted by strength ratio; and a sea trip when one is
    under way or needed."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    armies = nation_data[country].setdefault("armies", [])
    trip = next((army for army in armies if army.get("invasion")), None)
    if trip is not None and not _sail(context, index, country, enemies, trip, units):
        trip = None
    shipping = set(trip["unit_ids"]) if trip is not None else set()
    divisions = {unit["unit_id"]: (unit, province)
                 for unit, province in index.units.get(country, ())
                 if fronts.is_division(context, unit) and unit["unit_id"] not in shipping}

    facing = {}
    for enemy in enemies:
        front = fronts.front_provinces(world_state, country, enemy, index)
        if front:
            facing[enemy] = (front, _facing_strength(context, world, country, enemy, front))
    land = _Land(index, world_state, country)
    if enemies and not facing and trip is None:
        trip = _plan_invasion(context, world, index, land, country, enemies, divisions, armies)
        if trip is not None:
            for unit_id in trip["unit_ids"]:
                del divisions[unit_id]
    if not facing:
        for rival in _rivals(context, world, country):
            front = fronts.front_provinces(world_state, country, rival, index)
            if front:
                facing[rival] = (front, _facing_strength(context, world, country, rival, front))

    roster = _front_armies(context, index, country, facing, divisions, armies) if facing and divisions else []
    if trip is None:
        trip = _plan_ferry(index, land, country, enemies, facing, divisions, roster)
    if trip is not None:
        roster.append(trip)
    armies[:] = roster


def _front_armies(context, index, country, facing, divisions, armies):
    """The front armies, each given its share of divisions and its offensive."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    shares = fronts.quotas({enemy: strength for enemy, (_front, strength) in facing.items()},
                           len(divisions))

    # Divisions stay in the army of a front that still wants them.
    by_front = {}
    for army in armies:
        if army.get("front") in facing and army["front"] not in by_front:
            by_front[army["front"]] = army
    members, taken = {}, set()
    for enemy, army in by_front.items():
        kept = [unit_id for unit_id in army.get("unit_ids", [])
                if unit_id in divisions and unit_id not in taken][:shares[enemy]]
        members[enemy] = kept
        taken.update(kept)

    # The rest join the nearest front with room.
    free = [unit_id for unit_id in divisions if unit_id not in taken]
    room = {enemy: shares[enemy] - len(members.get(enemy, ())) for enemy in facing}
    centers = {enemy: _center([world_state.id_to_province[province_id] for province_id in front])
               for enemy, (front, _strength) in facing.items()}
    choices = sorted((math.dist(divisions[unit_id][1]["center"], centers[enemy]), unit_id, enemy)
                     for unit_id in free for enemy in facing)
    placed = set()
    for _distance, unit_id, enemy in choices:
        if unit_id in placed or room[enemy] <= 0:
            continue
        members.setdefault(enemy, []).append(unit_id)
        room[enemy] -= 1
        placed.add(unit_id)

    roster = []
    for enemy in sorted(facing):
        if not members.get(enemy):
            continue
        army = by_front.get(enemy) or queries.new_army([*by_front.values(), *roster], [])
        army["unit_ids"] = members[enemy]
        army["front"] = enemy
        front, enemy_strength = facing[enemy]
        army["front_edges"] = [[friendly, opposing] for friendly in sorted(front)
                               for opposing in front[friendly]]
        army["defense_area"] = []
        strength = sum(queries.calculate_unit_strength(divisions[unit_id][0], nation_data)
                       for unit_id in army["unit_ids"])
        ratio = strength / max(1.0, enemy_strength)
        attacking = (queries.are_at_war(country, enemy, nation_data)
                     and (ratio >= AI_ATTACK_RATIO or (army.get("offensive_active") and ratio >= AI_HALT_RATIO)))
        army["offensive"] = _targets(index, enemy) if attacking else []
        if army["offensive"]:
            army["offensive_active"] = True
        else:
            queries.pause_army_offensive(country, army, world_state.map_data)
        roster.append(army)
    return roster


# --- Sea trips ---------------------------------------------------------------

class _Land:
    """Which stretch of land a country's divisions can walk across each
    province belongs to, worked out as provinces are asked about."""

    def __init__(self, index, world_state, country):
        self.index = index
        self.world_state = world_state
        self.country = country
        self.area = {}
        self.areas = 0

    def area_of(self, province_id):
        if province_id not in self.area:
            id_to_province = self.world_state.id_to_province
            nation_data = self.world_state.nation_data
            label = self.areas
            self.areas += 1
            self.area[province_id] = label
            queue = collections.deque([province_id])
            while queue:
                current = queue.popleft()
                for neighbor_id in id_to_province[current].get("neighbors", ()):
                    if neighbor_id in self.area:
                        continue
                    allowed = self.index.enter.get((self.country, neighbor_id))
                    if allowed is None:
                        neighbor = id_to_province.get(neighbor_id)
                        allowed = self.index.enter[self.country, neighbor_id] = bool(
                            neighbor and queries.can_land_units_enter(self.country, neighbor, nation_data))
                    if allowed:
                        self.area[neighbor_id] = label
                        queue.append(neighbor_id)
        return self.area[province_id]


def sea_routes(world_state, country, ports, targets, reach=SEA_REACH_DAYS):
    """{target id: (travel days, port id)} for beaches within reach days of convoy travel."""
    id_to_province = world_state.id_to_province
    wanted = set(targets)
    best, found = {}, {}
    frontier = []
    convoy = {"owner": country, "type": "Convoy", "speed": c.CONVOY_SPEED}
    for port_id in sorted(ports):
        best[port_id] = (0.0, port_id)
        heapq.heappush(frontier, (0.0, port_id, port_id))
    while frontier:
        days, port_id, province_id = heapq.heappop(frontier)
        if (days, port_id) != best[province_id]:
            continue
        province = id_to_province[province_id]
        if province_id != port_id and not queries.is_water_province(province):
            found[province_id] = (days, port_id)
            continue
        for neighbor_id in province.get("neighbors", ()):
            neighbor = id_to_province.get(neighbor_id)
            if neighbor is None:
                continue
            if not queries.is_water_province(neighbor) and (province_id == port_id or neighbor_id not in wanted):
                continue
            if queries.is_water_province(neighbor) and not queries.is_sea_province(neighbor):
                continue
            total = days + queries.move_step_days(world_state, convoy, province, neighbor)
            candidate = (total, port_id)
            if total <= reach and candidate < best.get(neighbor_id, (math.inf, port_id)):
                best[neighbor_id] = candidate
                heapq.heappush(frontier, (total, port_id, neighbor_id))
    return found


def _new_trip(world_state, index, land, country, members, targets, score, count, armies):
    """A sea trip for count of members (unit id -> (unit, province)), from the
    port of their stretch of land that best reaches a target, or None."""
    id_to_province = world_state.id_to_province
    by_area = collections.defaultdict(list)
    for unit_id, (_unit, province) in members.items():
        by_area[land.area_of(province["id"])].append(unit_id)
    for area, unit_ids in sorted(by_area.items(), key=lambda item: (-len(item[1]), item[0])):
        ports = [province["id"] for province in index.provinces.get(country, ())
                 if province.get("is_coastal") and land.area_of(province["id"]) == area]
        routes = sea_routes(world_state, country, ports, targets)
        if not routes:
            continue
        target = min(routes, key=lambda target_id: (score(target_id), routes[target_id][0], target_id))
        port = id_to_province[routes[target][1]]
        chosen = sorted(unit_ids, key=lambda unit_id: (math.dist(members[unit_id][1]["center"], port["center"]),
                                                       unit_id))[:count]
        trip = queries.new_army(armies, chosen)
        trip["invasion"] = {"target": target, "port": port["id"], "sailed": False,
                            "started": world_state.time_manager.day_number()}
        return trip
    return None


def _beaches(world_state, index, country, enemies):
    """Coastal land of the enemies that country's land units may land on."""
    return [province["id"] for enemy in enemies for province in index.provinces.get(enemy, ())
            if province.get("is_coastal")
            and queries.can_land_units_enter(country, province, world_state.nation_data)]


def _plan_invasion(context, world, index, land, country, enemies, divisions, armies):
    """A naval invasion of the least defended enemy coast within reach, or None."""
    world_state = world_for(context)
    beaches = _beaches(world_state, index, country, enemies)
    if not beaches or len(divisions) < INVASION_MIN:
        return None
    defence = {}

    def score(beach_id):
        if beach_id not in defence:
            defence[beach_id] = _visible_hostile_strength(
                context, world, country, world_state.id_to_province[beach_id])
        return defence[beach_id]

    count = max(INVASION_MIN, math.ceil(INVASION_SHARE * len(divisions)))
    trip = _new_trip(world_state, index, land, country, divisions, beaches, score, count, armies)
    return trip if trip is not None and len(trip["unit_ids"]) >= INVASION_MIN else None


def _plan_ferry(index, land, country, enemies, facing, divisions, roster):
    """Ship the divisions of a front army at war that cannot walk to its front
    to a coastal province on it; None when none are stranded so."""
    world_state = land.world_state
    for army in roster:
        enemy = army["front"]
        if enemy not in enemies:
            continue
        front = facing[enemy][0]
        reachable = {land.area_of(province_id) for province_id in front}
        stranded = {unit_id: divisions[unit_id] for unit_id in army["unit_ids"]
                    if land.area_of(divisions[unit_id][1]["id"]) not in reachable}
        if not stranded:
            continue
        coasts = [province_id for province_id in front
                  if world_state.id_to_province[province_id].get("is_coastal")]
        trip = _new_trip(world_state, index, land, country, stranded, coasts, lambda _target: 0,
                         len(stranded), roster)
        if trip is not None:
            shipped = set(trip["unit_ids"])
            army["unit_ids"] = [unit_id for unit_id in army["unit_ids"] if unit_id not in shipped]
            return trip
    return None


def _move_to(context, country, unit, province, target):
    """Order a destination with the same route planning as a player move."""
    try:
        [(_, _, order)] = queries.plan_unit_move_orders(context, [(unit, province)], target)
    except ValueError:
        return False
    return order is not None and _apply(context, country, province, unit, order)


def _sail(context, index, country, enemies, trip, units):
    """Gather at the port, then send the group to the landing target.
    Returns False once it is over, and the trip's army is then dropped."""
    world_state = world_for(context)
    id_to_province = world_state.id_to_province
    plan = trip["invasion"]
    days = world_state.time_manager.day_number() - plan.get("started", 0)
    target = id_to_province.get(plan.get("target"))
    port = id_to_province.get(plan.get("port"))
    if (days > SEA_TRIP_DAYS or target is None
            or (not plan.get("sailed") and (port is None or port.get("owner") != country))
            or not queries.can_land_units_enter(country, target, world_state.nation_data)):
        return False
    wanted = set(trip.get("unit_ids", ()))
    members = [(unit, province) for unit, province in units
               if unit.get("unit_id") in wanted and unit.get("health", 0) > 0]
    keep = []

    if plan.get("sailed"):
        for unit, province in members:
            if province["id"] == target["id"]:
                continue
            if fronts._route(unit)[-1:] == [target["id"]] or _move_to(context, country, unit, province, target):
                keep.append(unit["unit_id"])
    else:
        at_port = [(unit, province) for unit, province in members if province["id"] == port["id"]]
        away = [(unit, province) for unit, province in members if province["id"] != port["id"]]
        if not away or days >= GATHER_DAYS:
            # Pick the least defended beach in reach again before departure.
            if at_port and target.get("owner") in enemies:
                world = ai_world.for_screen(context)
                beaches = _beaches(world_state, index, country, [target["owner"]])
                routes = sea_routes(world_state, country, [port["id"]], beaches)
                if routes:
                    plan["target"] = min(routes, key=lambda beach_id: (
                        _visible_hostile_strength(context, world, country, id_to_province[beach_id]),
                        routes[beach_id][0], beach_id))
                    target = id_to_province[plan["target"]]
            for unit, province in at_port:
                if _move_to(context, country, unit, province, target):
                    keep.append(unit["unit_id"])
            plan["sailed"] = bool(keep)
        else:
            for unit, province in at_port:
                if fronts._route(unit):
                    _apply(context, country, province, unit, {"type": "MOVE", "path": []})
                keep.append(unit["unit_id"])
            for unit, province in away:
                if fronts._route(unit)[-1:] == [port["id"]] or _move_to(context, country, unit, province, port):
                    keep.append(unit["unit_id"])
    trip["unit_ids"] = keep
    return bool(keep)


# --- Warships and units at sea -------------------------------------------------

def _navy(context, world, country, units):
    """Warships attack the enemy ships close by that together they outweigh."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    hostile = {}
    for province in world.water_provinces:
        strength = _visible_hostile_strength(context, world, country, province)
        if strength > 0:
            hostile[province["id"]] = strength
    if not hostile:
        return
    reach = {}
    for unit, province in units:
        if (unit.get("health", 0) <= 0 or _busy(unit)
                or not queries.is_warship(unit.get("type", ""), context=context)
                or queries.is_nation_in_combat_here(country, province, nation_data)):
            continue
        paths = queries.find_unit_move_paths_to_destinations(
            unit, province, sorted(hostile), world_state.id_to_province, nation_data,
            context=context, max_days=NAVAL_REACH_DAYS)
        for target_id, path in paths.items():
            reach.setdefault(target_id, []).append((unit, province, path))
    sent = set()
    for target_id in sorted(hostile, key=lambda province_id: (-hostile[province_id], province_id)):
        group = [(unit, province, path) for unit, province, path in reach.get(target_id, ())
                 if id(unit) not in sent]
        if group and (sum(queries.calculate_unit_strength(unit, nation_data) for unit, _province, _path in group)
                      >= AI_ATTACK_RATIO * hostile[target_id]):
            for unit, province, path in group:
                if _apply(context, country, province, unit, {"type": "MOVE", "path": path}):
                    sent.add(id(unit))


def _landings(context, index, country, units):
    """Land units at sea with nowhere to go make for the nearest coast of their own."""
    world_state = world_for(context)
    coasts = [province["id"] for province in index.provinces.get(country, ())
              if province.get("is_coastal")]
    for unit, province in units:
        order = unit.get("order")
        if (not coasts or unit.get("health", 0) <= 0 or not unit.get("type", "").startswith("Convoy")
                or not queries.is_water_province(province)
                or (isinstance(order, dict) and order.get("path"))):
            continue
        paths = queries.find_unit_move_paths_to_destinations(
            unit, province, coasts, world_state.id_to_province, world_state.nation_data,
            context=context, max_days=LANDING_REACH_DAYS)
        if paths:
            _apply(context, country, province, unit,
                   {"type": "MOVE", "path": min(paths.values(),
                                               key=lambda path: queries.move_route_days(context, unit, province, path))})
