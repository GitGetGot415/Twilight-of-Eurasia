"""The AI's unit orders: armies on fronts, and a few rules for everything else.

Land divisions are grouped into one army for every country the AI is at war
with across a land border. At peace, or when no enemy shares a land border,
one army watches the border with each neighbour that is not a friend.
Each front gets a share of the divisions weighted by the enemy strength facing
it (fronts.quotas), and a division stays in its army while that army still
wants it, so armies do not reshuffle every day. The front of a war the country
plans (ai_diplomacy) gets an army too, with at least one division per province
and enough to outweigh what faces it by the plan's ratio.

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
trip is an army with "invasion" on its record (_sail), one at a time. For a
war planned on a country with no land border, the invasion gathers at its port
before the war and waits there until it starts.

At sea, a province is dangerous where visible enemies stand or visible enemy
warships stand next to it, unless the country's own warships there outweigh
them by AI_ATTACK_RATIO. Convoys only sail by routes clear of danger, and
wait at the port when there is none. While a sea trip is under way its
warships sail ahead to the sea next to the landing beach and hold it.

The other units follow short rules: warships at war that are outweighed where
they are make for the nearest port of their own, and the rest, other than
escorts, attack enemy ships close by when together they outweigh them by
AI_ATTACK_RATIO; and land units at sea make for the nearest coast of their own,
by a route clear of danger when there is one. Damaged units reinforce by
themselves (industry_processor).

Armies without a general get the best free one, through the same assignment
as the player's picker; when there are too few free ones, the AI recruits more
while it can pay for them, as the player's Recruit does (_assign_generals). It
never fires one: a recruit costs no upkeep, and firing refunds nothing.

The AI sees what fog of war lets it see.
"""

import collections
import heapq
import math
import time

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
    start = time.perf_counter()  # TEMPORARY [AI UNITS] timer
    _times.clear()
    by_country = []
    countries = queries.get_active_ai_nations(context) if countries is None else countries
    world = ai_world.for_screen(context)
    queries.ensure_unit_ids(world_state.map_data)
    index = fronts.Index(world_state)
    setup = time.perf_counter() - start
    with queries.diplomacy_snapshot():
        for country in countries:
            if queries.movement_rate(world_state.nation_data.get(country, {})) <= 0:
                continue
            units = list(world.units_by_owner.get(country, ()))
            if not units:
                continue
            country_start = time.perf_counter()
            enemies = _enemies(context, country)
            present, threat, own = (_sea_threat(context, world, country) if enemies
                                    else (collections.Counter(), collections.Counter(), collections.Counter()))
            danger = {province_id for province_id, strength in threat.items()
                      if own[province_id] < AI_ATTACK_RATIO * strength}
            _organize_armies(context, world, index, country, enemies, units, danger)
            _assign_generals(world_state, country)
            if enemies:
                escorts = {unit_id for army in world_state.nation_data[country].get("armies", ())
                           if army.get("invasion") for unit_id in army["invasion"].get("escorts", ())}
                _navy(context, world, country, units, present, threat, own, escorts)
            _landings(context, index, country, units, danger)
            by_country.append((time.perf_counter() - country_start, country, len(units),
                               len(world_state.nation_data[country].get("at_war_with", []))))
    _print_times(start, setup, by_country)


def _assign_generals(world_state, country):
    """Recruit generals while armies outnumber the free ones and the country can pay,
    then give the largest armies without a general the free active generals, best first."""
    nation_data, map_data = world_state.nation_data, world_state.map_data
    armies = queries.get_armies(country, nation_data, map_data)
    taken = {army.get("general_id") for army in armies}
    generals = queries.get_generals(country, nation_data)
    waiting = sum(1 for army in armies if not army.get("general_id"))
    free = sum(1 for general_id, general in generals.items() if general.get("active") and general_id not in taken)
    while free < waiting and queries.recruit_general(country, nation_data) is not None:
        free += 1
    generals = queries.get_generals(country, nation_data)
    free = sorted((general_id for general_id, general in generals.items()
                   if general.get("active") and general_id not in taken),
                  key=lambda general_id: (-sum(generals[general_id][stat] for stat in c.GENERAL_STATS), general_id))
    waiting = sorted((army for army in armies if not army.get("general_id")),
                     key=lambda army: (-len(army.get("unit_ids", ())), army["id"]))
    assigned = False
    for army, general_id in zip(waiting, free):
        # The armies were made in this pass, so they need no full repair
        # (queries.assign_army_general, the player's choice, does one first).
        assigned |= queries.set_army_general(country, army, general_id, nation_data)
    if assigned:
        queries.refresh_general_units(nation_data)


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


def _organize_armies(context, world, index, country, enemies, units, danger):
    """One army per front, sized by the strength facing it, each with its
    offensive started or halted by strength ratio; and a sea trip when one is
    under way or needed."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    armies = nation_data[country].setdefault("armies", [])
    trip = next((army for army in armies if army.get("invasion")), None)
    if trip is not None and not _sail(context, world, index, country, enemies, trip, units, danger):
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
        trip = _plan_invasion(context, world, index, land, country, enemies, divisions, armies, danger)
        if trip is not None:
            for unit_id in trip["unit_ids"]:
                del divisions[unit_id]
    if not facing:
        for rival in _rivals(context, world, country):
            front = fronts.front_provinces(world_state, country, rival, index)
            if front:
                facing[rival] = (front, _facing_strength(context, world, country, rival, front))
    planned = nation_data[country].get("war_plan", {}).get("target")
    if planned in nation_data and planned not in facing:
        front = fronts.front_provinces(world_state, country, planned, index)
        if front:
            facing[planned] = (front, _facing_strength(context, world, country, planned, front))
        elif trip is None:
            # No land border: the invasion gathers at its port before the war.
            trip = _plan_invasion(context, world, index, land, country, [planned], divisions, armies, danger,
                                  entry=False)
            if trip is not None:
                trip["invasion"]["planned"] = True
                for unit_id in trip["unit_ids"]:
                    del divisions[unit_id]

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
    shares = _shares(context, country, facing, divisions)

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


def _shares(context, country, facing, divisions):
    """How many divisions each front gets: by the strength facing it, except
    that the front of a planned war gets at least one per province and enough
    to outweigh what faces it by the plan's ratio."""
    nation_data = world_for(context).nation_data
    threats = {enemy: strength for enemy, (_front, strength) in facing.items()}
    shares = fronts.quotas(threats, len(divisions))
    plan = nation_data[country].get("war_plan")
    target = plan["target"] if plan else None
    if target not in facing or len(facing) == 1:
        return shares
    mean = sum(queries.calculate_unit_strength(unit, nation_data)
               for unit, _province in divisions.values()) / len(divisions)
    front, facing_strength = facing[target]
    need = max(len(front), math.ceil(plan["ratio"] * facing_strength / max(1.0, mean)))
    planned = min(len(divisions), max(need, shares[target]))
    shares = fronts.quotas({enemy: strength for enemy, strength in threats.items() if enemy != target},
                           len(divisions) - planned)
    shares[target] = planned
    return shares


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


def sea_routes(world_state, country, ports, targets, reach=SEA_REACH_DAYS, avoid=()):
    """{target id: (travel days, port id)} for beaches within reach days of
    convoy travel, by routes through no sea province in avoid."""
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
            if queries.is_water_province(neighbor) and (not queries.is_sea_province(neighbor)
                                                        or neighbor_id in avoid):
                continue
            total = days + queries.move_step_days(world_state, convoy, province, neighbor)
            candidate = (total, port_id)
            if total <= reach and candidate < best.get(neighbor_id, (math.inf, port_id)):
                best[neighbor_id] = candidate
                heapq.heappush(frontier, (total, port_id, neighbor_id))
    return found


def _new_trip(world_state, index, land, country, members, targets, score, count, armies, danger=()):
    """A sea trip for count of members (unit id -> (unit, province)), from the
    port of their stretch of land that best reaches a target by a route clear
    of danger, or None."""
    id_to_province = world_state.id_to_province
    by_area = collections.defaultdict(list)
    for unit_id, (_unit, province) in members.items():
        by_area[land.area_of(province["id"])].append(unit_id)
    for area, unit_ids in sorted(by_area.items(), key=lambda item: (-len(item[1]), item[0])):
        ports = [province["id"] for province in index.provinces.get(country, ())
                 if province.get("is_coastal") and land.area_of(province["id"]) == area]
        routes = sea_routes(world_state, country, ports, targets, avoid=danger)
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


def _beaches(world_state, index, country, enemies, entry=True):
    """Coastal land of the enemies that country's land units may land on
    (with entry False, also before the war)."""
    return [province["id"] for enemy in enemies for province in index.provinces.get(enemy, ())
            if province.get("is_coastal")
            and (not entry or queries.can_land_units_enter(country, province, world_state.nation_data))]


def _plan_invasion(context, world, index, land, country, enemies, divisions, armies, danger, entry=True):
    """A naval invasion of the least defended enemy coast within reach, or None."""
    world_state = world_for(context)
    beaches = _beaches(world_state, index, country, enemies, entry)
    if not beaches or len(divisions) < INVASION_MIN:
        return None
    defence = {}

    def score(beach_id):
        if beach_id not in defence:
            defence[beach_id] = _visible_hostile_strength(
                context, world, country, world_state.id_to_province[beach_id])
        return defence[beach_id]

    count = max(INVASION_MIN, math.ceil(INVASION_SHARE * len(divisions)))
    trip = _new_trip(world_state, index, land, country, divisions, beaches, score, count, armies, danger)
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


def _safe_paths(context, unit, province, destination_ids, danger, max_days=math.inf):
    """{destination id: path} for the unit's legal routes through no province in danger."""
    world_state = world_for(context)
    nation_data = world_state.nation_data

    def step(origin, neighbor):
        if neighbor["id"] in danger or not queries.can_unit_move_step(unit, origin, neighbor, nation_data,
                                                                      context=context):
            return math.inf
        return queries.move_step_days(context, unit, origin, neighbor)

    return queries.find_paths(world_state, province, destination_ids, world_state.id_to_province, step, max_days)


def _sail_to(context, country, unit, province, target, danger):
    """Order a move to target by a route clear of danger; False when there is none."""
    path = _safe_paths(context, unit, province, [target["id"]], danger, SEA_REACH_DAYS).get(target["id"])
    return bool(path) and _apply(context, country, province, unit, {"type": "MOVE", "path": path})


def _escort(context, country, plan, target, port, units):
    """Send the warships to the sea next to the landing beach, nearest the
    port, and keep them there."""
    world_state = world_for(context)
    id_to_province = world_state.id_to_province
    nation_data = world_state.nation_data
    seas = [province_id for province_id in target.get("neighbors", ())
            if province_id in id_to_province and queries.is_sea_province(id_to_province[province_id])]
    plan["escorts"] = []
    if not seas:
        return
    origin = port or target
    zone = min(seas, key=lambda province_id: (math.dist(id_to_province[province_id]["center"], origin["center"]),
                                              province_id))
    for unit, province in units:
        if (unit.get("health", 0) <= 0 or _busy(unit)
                or not queries.is_warship(unit.get("type", ""), context=context)
                or queries.is_nation_in_combat_here(country, province, nation_data)):
            continue
        if province["id"] != zone and fronts._route(unit)[-1:] != [zone]:
            paths = queries.find_unit_move_paths_to_destinations(
                unit, province, [zone], id_to_province, nation_data, context=context, max_days=SEA_REACH_DAYS)
            if zone not in paths or not _apply(context, country, province, unit,
                                               {"type": "MOVE", "path": paths[zone]}):
                continue
        plan["escorts"].append(unit["unit_id"])


def _sail(context, world, index, country, enemies, trip, units, danger):
    """Gather at the port, send the warships ahead to hold the sea off the
    landing beach, then send the group to the beach by a route clear of danger,
    waiting at the port while there is none. A trip for a planned war waits at
    the port until the war starts. Returns False once it is over, and the
    trip's army is then dropped."""
    world_state = world_for(context)
    id_to_province = world_state.id_to_province
    nation_data = world_state.nation_data
    plan = trip["invasion"]
    today = world_state.time_manager.day_number()
    target = id_to_province.get(plan.get("target"))
    port = id_to_province.get(plan.get("port"))
    owner = target.get("owner") if target is not None else None
    waiting = plan.get("planned") and not plan.get("sailed") and owner not in enemies
    if waiting:
        if nation_data[country].get("war_plan", {}).get("target") != owner:
            return False
        plan["started"] = today
    days = today - plan.get("started", 0)
    if (days > SEA_TRIP_DAYS or target is None
            or (not plan.get("sailed") and (port is None or port.get("owner") != country))
            or (not waiting and not queries.can_land_units_enter(country, target, nation_data))):
        return False
    wanted = set(trip.get("unit_ids", ()))
    members = [(unit, province) for unit, province in units
               if unit.get("unit_id") in wanted and unit.get("health", 0) > 0]
    keep = []

    if plan.get("sailed"):
        for unit, province in members:
            if province["id"] == target["id"]:
                continue
            if (fronts._route(unit)[-1:] == [target["id"]]
                    or _sail_to(context, country, unit, province, target, danger)):
                keep.append(unit["unit_id"])
    else:
        at_port = [(unit, province) for unit, province in members if province["id"] == port["id"]]
        away = [(unit, province) for unit, province in members if province["id"] != port["id"]]
        if not waiting and at_port and (not away or days >= GATHER_DAYS):
            # Pick the least defended beach in reach again before departure.
            if owner in enemies:
                beaches = _beaches(world_state, index, country, [owner])
                routes = sea_routes(world_state, country, [port["id"]], beaches, avoid=danger)
                if routes:
                    plan["target"] = min(routes, key=lambda beach_id: (
                        _visible_hostile_strength(context, world, country, id_to_province[beach_id]),
                        routes[beach_id][0], beach_id))
                    target = id_to_province[plan["target"]]
            keep = [unit["unit_id"] for unit, province in at_port
                    if _sail_to(context, country, unit, province, target, danger)]
            plan["sailed"] = bool(keep)
        if not keep:
            for unit, province in at_port:
                if fronts._route(unit):
                    _apply(context, country, province, unit, {"type": "MOVE", "path": []})
                keep.append(unit["unit_id"])
            for unit, province in away:
                if fronts._route(unit)[-1:] == [port["id"]] or _move_to(context, country, unit, province, port):
                    keep.append(unit["unit_id"])
    trip["unit_ids"] = keep
    if keep:
        _escort(context, country, plan, target, port, units)
    return bool(keep)


# --- Warships and units at sea -------------------------------------------------

def _sea_threat(context, world, country):
    """(present, threat, own): Counters by sea province id of the strength of
    the visible enemy units there; that plus the visible enemy warships next to
    it; and country's own warships there."""
    nation_data = world_for(context).nation_data
    id_to_province = world.id_to_province
    visible = world.visible_provinces(country)
    present, threat, own = collections.Counter(), collections.Counter(), collections.Counter()
    for province in world.water_provinces:
        province_id = province["id"]
        for unit in province.get("units", ()):
            if unit.get("health", 0) <= 0:
                continue
            side = queries.get_unit_combat_owner(unit)
            warship = queries.is_warship(unit.get("type", ""), context=context)
            if side == country:
                if warship:
                    own[province_id] += queries.calculate_unit_strength(unit, nation_data)
                continue
            if (not queries.are_at_war(country, side, nation_data)
                    or not queries.is_unit_visible_on_map(unit, country, province, nation_data, visible)):
                continue
            strength = queries.calculate_unit_strength(unit, nation_data)
            present[province_id] += strength
            threat[province_id] += strength
            if warship:
                for neighbor_id in province.get("neighbors", ()):
                    neighbor = id_to_province.get(neighbor_id)
                    if neighbor is not None and queries.is_water_province(neighbor):
                        threat[neighbor_id] += strength
    return present, threat, own


def _navy(context, world, country, units, present, threat, own, escorts):
    """Warships outweighed where they are make for the nearest port of their
    own; the others, all but escorts, attack the enemy ships close by that
    together they outweigh."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    ports = [province["id"] for province in world.provs_by_owner.get(country, ())
             if province.get("is_coastal") and not queries.is_water_province(province)]
    free = []
    for unit, province in units:
        if (unit.get("health", 0) <= 0 or _busy(unit)
                or not queries.is_warship(unit.get("type", ""), context=context)
                or queries.is_nation_in_combat_here(country, province, nation_data)):
            continue
        province_id = province["id"]
        if queries.is_water_province(province) and own[province_id] < threat[province_id]:
            paths = queries.find_unit_move_paths_to_destinations(
                unit, province, ports, world_state.id_to_province, nation_data,
                context=context, max_days=LANDING_REACH_DAYS)
            if paths and _apply(context, country, province, unit, {"type": "MOVE", "path": min(
                    paths.values(), key=lambda path: queries.move_route_days(context, unit, province, path))}):
                continue
        if unit.get("unit_id") not in escorts:
            free.append((unit, province))
    if not present or not free:
        return
    reach = {}
    for unit, province in free:
        paths = queries.find_unit_move_paths_to_destinations(
            unit, province, sorted(present), world_state.id_to_province, nation_data,
            context=context, max_days=NAVAL_REACH_DAYS)
        for target_id, path in paths.items():
            reach.setdefault(target_id, []).append((unit, province, path))
    sent = set()
    for target_id in sorted(present, key=lambda province_id: (-present[province_id], province_id)):
        group = [(unit, province, path) for unit, province, path in reach.get(target_id, ())
                 if id(unit) not in sent]
        if group and (sum(queries.calculate_unit_strength(unit, nation_data) for unit, _province, _path in group)
                      >= AI_ATTACK_RATIO * threat[target_id]):
            for unit, province, path in group:
                if _apply(context, country, province, unit, {"type": "MOVE", "path": path}):
                    sent.add(id(unit))


def _landings(context, index, country, units, danger):
    """Land units at sea with nowhere to go make for the nearest coast of their
    own, by a route clear of danger when there is one."""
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
        paths = {coast: path for coast, path in paths.items() if danger.isdisjoint(path)} or paths
        if paths:
            _apply(context, country, province, unit,
                   {"type": "MOVE", "path": min(paths.values(),
                                               key=lambda path: queries.move_route_days(context, unit, province, path))})


# TEMPORARY [AI UNITS] timer: the time of each part of the AI's unit orders and
# the slowest countries. A part's time includes the parts it calls (for example
# _organize_armies includes _sail, _plan_invasion, _front_armies and _plan_ferry).
# Remove when done.
_times = collections.Counter()
_calls = collections.Counter()


def _timed(name):
    function = globals()[name]

    def timed(*args, **kwargs):
        start = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            _times[name] += time.perf_counter() - start
            _calls[name] += 1

    globals()[name] = timed


for _name in ("_sea_threat", "_organize_armies", "_sail", "_plan_invasion", "_Land", "_facing_strength",
              "_rivals", "_front_armies", "_plan_ferry", "_assign_generals", "_navy", "_landings"):
    _timed(_name)


def _print_times(start, setup, by_country):
    total = 1000 * (time.perf_counter() - start)
    parts = [f"{name.strip('_')} {1000 * seconds:.0f} ({_calls[name]})"
             for name, seconds in _times.most_common() if seconds >= 0.0005]
    slowest = [f"{country} {1000 * seconds:.0f} ({units} units, {wars} wars)"
               for seconds, country, units, wars in sorted(by_country, reverse=True)[:3]]
    print(f"[AI UNITS] {total:.0f} ms, {len(by_country)} countries: setup {1000 * setup:.0f}, "
          + ", ".join(parts) + " | slowest: " + ", ".join(slowest))
    _calls.clear()
