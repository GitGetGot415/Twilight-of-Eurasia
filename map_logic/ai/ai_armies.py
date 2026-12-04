"""The AI's unit orders: armies on fronts, and a few rules for everything else.

Land divisions are grouped into one army for every country the AI is at war
with across a land border. At peace, or when no enemy shares a land border,
one army watches the border with the strongest neighbour that is not a friend.
Each front gets a share of the divisions weighted by the enemy strength facing
it (fronts.quotas), and a division stays in its army while that army still
wants it, so armies do not reshuffle every day.

An army at war goes on the offensive, toward the enemy's factories (or all its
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

The other units follow short rules: badly wounded units repair where they
stand when they can; aircraft at war strike the strongest enemy force in
range, or patrol; warships at war attack enemy ships close by when together
they outweigh them by AI_ATTACK_RATIO; and land units at sea make for the
nearest coast of their own.

The AI sees what fog of war lets it see.
"""

import collections
import math

import data.constants as c
from data import queries
from data.state_access import world_for, session_for
from map_logic.actions import unit_actions
from map_logic.ai import ai_tuning, ai_world
from map_logic.system32 import combat_forecast, fronts

#: An army attacks once its strength is this many times what faces it...
AI_ATTACK_RATIO = 1.3
#: ...and keeps attacking until it falls below this many times.
AI_HALT_RATIO = 0.9
#: How many steps a warship looks for enemy ships to attack.
NAVAL_REACH = 3
#: How many steps a land unit at sea looks for a coast of its own.
LANDING_REACH = 12
#: Share of a country's divisions that go on a naval invasion...
INVASION_SHARE = 0.5
#: ...when at least this many can reach the port.
INVASION_MIN = 2
#: The most water provinces a convoy route from port to coast may cross.
SEA_REACH = 30
#: Days the divisions of a sea trip have to reach the port; those still on the
#: way are left behind when the rest embark.
GATHER_DAYS = 20
#: A sea trip still under way after this many days is given up.
SEA_TRIP_DAYS = 60


def process_ai_unit_orders(context, *, countries=None):
    """Give the units of these AI countries (every active one by default) their orders."""
    world_state = world_for(context)
    progress = session_for(context).progress["movement_tasks"]
    countries = queries.get_active_ai_nations(context) if countries is None else countries
    progress.total, progress.completed = len(countries), 0
    world = ai_world.for_screen(context)
    queries.ensure_unit_ids(world_state.map_data)
    index = fronts.Index(world_state)
    with queries.diplomacy_snapshot():
        for done, country in enumerate(countries):
            progress.completed = done
            units = list(world.units_by_owner.get(country, ()))
            if not units:
                continue
            enemies = _enemies(context, country)
            _repair(context, country, units)
            _organize_armies(context, world, index, country, enemies, units)
            if enemies:
                _air(context, world, country, units)
                _navy(context, world, country, units)
            _landings(context, index, country, units)
    progress.completed = progress.total


def _enemies(context, country):
    """Countries at war with this one."""
    world_state = world_for(context)
    enemies = world_state.nation_data[country].get("at_war_with", [])
    return sorted(enemy for enemy in enemies if enemy in world_state.nation_data)


def _busy(unit):
    order = unit.get("order")
    return isinstance(order, dict) and order.get("type") in c.MULTI_TURN_ORDER_TYPES


def _health_fraction(unit):
    return unit.get("health", 0) / max(1.0, unit.get("max_health", 1))


def _apply(context, country, province, unit, order):
    """Give an order through the shared order owner; False when the rules refuse it."""
    try:
        unit_actions.apply_action(context, country, province, unit, order, authority="ai")
    except ValueError:
        return False
    return True


def _visible_hostile_strength(context, world, country, province):
    """Strength of the units on province at war with country that country can see."""
    nation_data = world_for(context).nation_data
    visible = world.visible_provinces(country)
    return sum(queries.calculate_unit_strength(unit) for unit in province.get("units", ())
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
                total += queries.calculate_unit_strength(unit)
    return total


def _rival(context, world, country):
    """The strongest bordering country that is not a friend, or None."""
    nation_data = world_for(context).nation_data
    friends = set(queries.get_all_friendly_nations(country, nation_data))
    rivals = [(world.border_strength(country, neighbor)[1], neighbor)
              for neighbor in sorted(world.neighbors.get(country, ()))
              if neighbor in nation_data and neighbor not in friends]
    return max(rivals)[1] if rivals else None


def _center(provinces):
    xs = [province["center"][0] for province in provinces]
    ys = [province["center"][1] for province in provinces]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def _targets(index, enemy):
    """Where an offensive against enemy heads: its factories, or all its land."""
    land = index.provinces.get(enemy, ())
    factories = [province["id"] for province in land if queries.has_basic_factory(province)]
    return sorted(factories or [province["id"] for province in land])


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
        rival = _rival(context, world, country)
        front = fronts.front_provinces(world_state, country, rival, index) if rival else {}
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
        army["defense_area"] = []
        strength = sum(queries.calculate_unit_strength(divisions[unit_id][0]) for unit_id in army["unit_ids"])
        ratio = strength / max(1.0, facing[enemy][1])
        attacking = (queries.are_at_war(country, enemy, nation_data)
                     and (ratio >= AI_ATTACK_RATIO or (army.get("offensive") and ratio >= AI_HALT_RATIO)))
        army["offensive"] = _targets(index, enemy) if attacking else []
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


def _sea_routes(world_state, ports, targets):
    """{target id: (water provinces crossed + 1, port id)} for the targets a
    convoy leaving one of ports reaches within SEA_REACH, from the nearest port."""
    id_to_province = world_state.id_to_province
    wanted = set(targets)
    steps, found = {}, {}
    frontier = collections.deque()
    for port_id in sorted(ports):
        for neighbor_id in sorted(id_to_province[port_id].get("neighbors", ()), key=str):
            neighbor = id_to_province.get(neighbor_id)
            if neighbor is not None and queries.is_water_province(neighbor) and neighbor_id not in steps:
                steps[neighbor_id] = (1, port_id)
                frontier.append(neighbor_id)
    while frontier:
        water_id = frontier.popleft()
        count, port_id = steps[water_id]
        for neighbor_id in sorted(id_to_province[water_id].get("neighbors", ()), key=str):
            neighbor = id_to_province.get(neighbor_id)
            if neighbor is None:
                continue
            if queries.is_water_province(neighbor):
                if neighbor_id not in steps and count < SEA_REACH:
                    steps[neighbor_id] = (count + 1, port_id)
                    frontier.append(neighbor_id)
            elif neighbor_id in wanted and neighbor_id not in found:
                found[neighbor_id] = (count + 1, port_id)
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
        routes = _sea_routes(world_state, ports, targets)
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


def _as_convoy(unit):
    """unit as the convoy it becomes at a port, for route searches."""
    if unit.get("type", "").startswith("Convoy"):
        return unit
    return {**unit, "type": f"Convoy ({unit.get('type', '')})", "transport_mode": "convoy"}


def _sea_path(context, world_state, unit, province, target_id):
    paths = queries.find_unit_move_paths_to_destinations(
        _as_convoy(unit), province, [target_id], world_state.id_to_province,
        world_state.nation_data, context=context)
    return paths.get(target_id)


def _sail(context, index, country, enemies, trip, units):
    """A sea trip's day: walk to the port, embark together, sail, land.
    Returns False once it is over, and the trip's army is then dropped."""
    world_state = world_for(context)
    id_to_province = world_state.id_to_province
    plan = trip["invasion"]
    days = world_state.time_manager.day_number() - plan.get("started", 0)
    target = id_to_province.get(plan.get("target"))
    port = id_to_province.get(plan.get("port"))
    if (days > SEA_TRIP_DAYS or target is None or port is None
            or port.get("owner") != country
            or not queries.can_land_units_enter(country, target, world_state.nation_data)):
        return False
    wanted = set(trip.get("unit_ids", ()))
    members = [(unit, province) for unit, province in units
               if unit.get("unit_id") in wanted and unit.get("health", 0) > 0]
    keep = []

    def order_type(unit):
        order = unit.get("order")
        return order.get("type") if isinstance(order, dict) else None

    if plan.get("sailed"):
        # At sea, or about to leave: only convoys are still on the trip.
        for unit, province in members:
            if not unit.get("type", "").startswith("Convoy"):
                continue
            if not fronts._route(unit):
                path = _sea_path(context, world_state, unit, province, target["id"])
                if not path or not _apply(context, country, province, unit, {"type": "MOVE", "path": path}):
                    continue
            keep.append(unit["unit_id"])
    elif any(unit.get("type", "").startswith("Convoy") or order_type(unit) == "CONVERT"
             for unit, _province in members):
        aboard = [(unit, province) for unit, province in members
                  if unit.get("type", "").startswith("Convoy") and province["id"] == port["id"]]
        if any(order_type(unit) == "CONVERT" for unit, _province in members):
            # Wait until the last of them is aboard.
            keep = [unit["unit_id"] for unit, _province in members if order_type(unit) == "CONVERT"]
            keep += [unit["unit_id"] for unit, _province in aboard]
        elif aboard:
            # Everyone is aboard. An invasion lands on the least defended
            # beach in reach now, which may not be the one first chosen.
            if target.get("owner") in enemies:
                world = ai_world.for_screen(context)
                beaches = _beaches(world_state, index, country, [target["owner"]])
                routes = _sea_routes(world_state, [port["id"]], beaches)
                if routes:
                    plan["target"] = min(routes, key=lambda beach_id: (
                        _visible_hostile_strength(context, world, country, id_to_province[beach_id]),
                        routes[beach_id][0], beach_id))
            for unit, province in aboard:
                path = _sea_path(context, world_state, unit, province, plan["target"])
                if path and _apply(context, country, province, unit, {"type": "MOVE", "path": path}):
                    keep.append(unit["unit_id"])
            plan["sailed"] = True
    else:
        at_port = [(unit, province) for unit, province in members if province["id"] == port["id"]]
        away = [(unit, province) for unit, province in members if province["id"] != port["id"]]
        if not away or days >= GATHER_DAYS:
            for unit, province in at_port:
                if _apply(context, country, province, unit, {"type": "CONVERT", "to": "Convoy"}):
                    keep.append(unit["unit_id"])
        else:
            for unit, province in at_port:
                if fronts._route(unit):
                    unit["order"] = {"type": "MOVE", "path": []}
                keep.append(unit["unit_id"])
            for unit, province in away:
                route = fronts._route(unit)
                if route and route[-1] == port["id"]:
                    keep.append(unit["unit_id"])
                    continue
                path = fronts._land_paths(index, world_state, country, province, [port["id"]]).get(port["id"])
                if path and _apply(context, country, province, unit, {"type": "MOVE", "path": path}):
                    keep.append(unit["unit_id"])
    trip["unit_ids"] = keep
    return bool(keep)


# --- Repairs -----------------------------------------------------------------

def _repair(context, country, units):
    """Badly wounded units out of combat repair where they stand, if they can there."""
    nation_data = world_for(context).nation_data
    sites = {}
    for unit, province in units:
        if (unit.get("health", 0) <= 0 or _busy(unit)
                or _health_fraction(unit) >= ai_tuning.AI_REPAIR_HEALTH_FRACTION
                or queries.is_nation_in_combat_here(country, province, nation_data)):
            continue
        if province["id"] not in sites:
            sites[province["id"]] = unit_actions.repair_site_error(context, country, province) is None
        if sites[province["id"]]:
            _apply(context, country, province, unit, {"type": "REPAIR"})


def repair_docked_warships(context, country, units):
    """Book affordable peacetime naval repairs before recruitment spends the stockpile."""
    sites = {}
    for unit, province in units:
        if (province.get("owner") != country or not province.get("is_coastal", False) or _busy(unit)
                or not 0 < _health_fraction(unit) < ai_tuning.AI_REPAIR_ON_SITE_FRACTION
                or not queries.is_warship(unit.get("type", ""), context=context)):
            continue
        if province["id"] not in sites:
            sites[province["id"]] = unit_actions.repair_site_error(context, country, province) is None
        if sites[province["id"]]:
            _apply(context, country, province, unit, {"type": "REPAIR"})


def tile_is_lost(context, country, province, friendly_nations):
    """Whether the fight on this province is going against country, by the
    shared battle forecast (combat_forecast) the map's battle bubbles use.
    Only friendly units and the hostile units country can see are counted."""
    nation_data = world_for(context).nation_data
    ours = [unit for unit in province.get("units", ())
            if unit.get("health", 0) > 0 and queries.get_unit_combat_owner(unit) in friendly_nations]
    theirs = [unit for unit in queries.filter_visible_units(province.get("units", ()), country,
                                                             province, nation_data)
              if unit.get("health", 0) > 0
              and queries.are_at_war(country, queries.get_unit_combat_owner(unit), nation_data)]
    if not ours or not theirs:
        return False
    outcome = combat_forecast.estimated_combat_outcome(
        [ours, theirs], nation_data, province=province,
        max_turns=ai_tuning.AI_RETREAT_FORECAST_TURNS)
    return outcome["winner_side"] == 1


# --- Aircraft ----------------------------------------------------------------

def _air_candidates(context, unit, base, range_cache):
    """The patrol order (or None) and the strike orders this aircraft may fly from base."""
    if not queries.air_unit_can_launch(context, unit, base):
        return None, []
    patrol = (queries.canonical_air_order(context, unit, base,
                                          {"type": "AIR_PATROL", "priority": queries.AIR_DEFAULT_PRIORITY})
              if queries.air_unit_can_patrol(unit, context=context) else None)
    # get_air_targets is every province in range; a strike needs enemy land or
    # enemy units the country can see there.
    world_state = world_for(context)
    strikes = [queries.canonical_air_order(context, unit, base, {"type": "AIR_ATTACK", "target_id": target_id})
               for target_id in sorted(queries.get_air_targets(context, unit, base, "AIR_ATTACK",
                                                               cache=range_cache))
               if queries.air_target_is_hostile(unit, world_state.id_to_province[target_id],
                                                world_state.nation_data, visible_only=True)]
    return patrol, strikes


def _air(context, world, country, units):
    """Aircraft strike the strongest enemy force in range, or else patrol."""
    world_state = world_for(context)
    range_cache, values = {}, {}
    for unit, base in units:
        if (unit.get("health", 0) <= 0 or _busy(unit) or not queries.is_air_unit(unit, context=context)
                or queries.is_air_transport(unit, context=context)
                or queries.air_unit_can_move_on_ground(unit, context=context)):
            continue
        patrol, strikes = _air_candidates(context, unit, base, range_cache)
        best, best_value = patrol, 0.0
        for strike in strikes:
            target_id = strike["target_id"]
            if target_id not in values:
                values[target_id] = _visible_hostile_strength(
                    context, world, country, world_state.id_to_province[target_id])
            if values[target_id] > best_value:
                best, best_value = strike, values[target_id]
        if best is not None:
            _apply(context, country, base, unit, best)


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
            context=context, max_steps=NAVAL_REACH)
        for target_id, path in paths.items():
            reach.setdefault(target_id, []).append((unit, province, path))
    sent = set()
    for target_id in sorted(hostile, key=lambda province_id: (-hostile[province_id], province_id)):
        group = [(unit, province, path) for unit, province, path in reach.get(target_id, ())
                 if id(unit) not in sent]
        if group and (sum(queries.calculate_unit_strength(unit) for unit, _province, _path in group)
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
            context=context, max_steps=LANDING_REACH)
        if paths:
            _apply(context, country, province, unit,
                   {"type": "MOVE", "path": min(paths.values(), key=len)})
