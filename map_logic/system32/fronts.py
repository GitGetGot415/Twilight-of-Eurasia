"""Front lines and offensives: where an army's divisions stand each day.

An army with a front ("front" on the army record: a country) holds the
land border contacts saved as "front_edges" on the army record.
Every day its land divisions are spread over those provinces, more of them
where more of the other side's strength
stands across the border, and each walks to the province it is given. A
division already on the front, or on its way there, keeps its place while that
province still wants it, so the line does not reshuffle every day.

An army with an active offensive ("offensive": target provinces) attacks too, while
its country is at war with the front's country: every division standing on the
front with enough organization attacks the neighbouring enemy province closest
to the targets by distance over land. The battles, and the march in
after a win, are hour_processor's border battles. Once the front's country
holds none of the targets, the offensive is over and the army holds its new
front.

Runs every day for every army (day_processor._resolve_day), the AI's
included (map_logic/ai/ai_armies.py), and for one army when the player gives
it a front or an offensive.
"""

import collections
import heapq
import math

import data.constants as c
from data import queries
from data.state_access import world_for

#: A division with less organization than this holds instead of attacking.
ATTACK_MIN_ORG = 30.0
#: How much more a front province is wanted with the strongest enemy force
#: across the border than with none.
THREAT_WEIGHT = 2.0


class Index:
    """Land provinces and the units on them, by owner: read once for a day's
    armies rather than once per army."""

    def __init__(self, world_state):
        self.provinces = collections.defaultdict(list)
        self.units = collections.defaultdict(list)
        # For the divisions' route search (_land_paths), which only gives
        # orders and so changes none of these: whether an owner's land units
        # may enter a province, each province's neighbours in search order,
        # and whether an owner's land is hostile to a country.
        self.enter = {}
        self.neighbors = {}
        self.distances = {}
        self.hostile = {}
        for province in world_state.map_data.values():
            if queries.is_water_province(province):
                continue
            self.provinces[province.get("owner")].append(province)
            for unit in province.get("units", []):
                self.units[unit.get("owner")].append((unit, province))


def front_provinces(world_state, country, enemy, index=None):
    """{province id: sorted enemy neighbour ids} for every land province country
    owns next to land enemy owns."""
    front = {}
    provinces = (index.provinces.get(country, ()) if index is not None
                 else world_state.map_data.values())
    for province in provinces:
        if province.get("owner") != country or queries.is_water_province(province):
            continue
        across = []
        for neighbor_id in province.get("neighbors", []):
            neighbor = world_state.id_to_province.get(neighbor_id)
            if (neighbor is not None and neighbor.get("owner") == enemy
                    and not queries.is_water_province(neighbor)):
                across.append(neighbor_id)
        if across:
            front[province["id"]] = sorted(across)
    return front


def army_front(world_state, country, army):
    """{friendly province: opposing neighbors} on this army's current front."""
    enemy = army.get("front")
    if not enemy:
        return {}
    provinces = world_state.id_to_province
    front = {}
    for friendly_id, opposing_id in army.get("front_edges") or ():
        friendly, opposing = provinces.get(friendly_id), provinces.get(opposing_id)
        if (friendly and opposing and friendly.get("owner") == country and opposing.get("owner") == enemy
                and opposing_id in friendly.get("neighbors", ())
                and not (queries.is_water_province(friendly) or queries.is_water_province(opposing))):
            front.setdefault(friendly_id, []).append(opposing_id)
    return front


def update_ownership(world, previous_owners):
    """Move selected fronts across nearby transfers once their owners are settled."""
    provinces = world.id_to_province
    changes = {pid: old for pid, old in previous_owners.items()
               if pid in provinces and provinces[pid].get("owner") != old}
    if not changes:
        return

    def shifted(start, old_owner, new_owner, *, advancing):
        # Follow adjacent same-side changes in the same hour so simultaneous
        # captures give the same result regardless of movement order.
        seen = {start}
        pending = [start]
        while pending:
            current = pending.pop()
            for pid in provinces[current].get("neighbors", ()):
                neighbor = provinces.get(pid)
                if not neighbor or queries.is_water_province(neighbor):
                    continue
                owner = neighbor.get("owner")
                if owner == old_owner:
                    yield (current, pid) if advancing else (pid, current)
                elif owner == new_owner and changes.get(pid) == old_owner and pid not in seen:
                    seen.add(pid)
                    pending.append(pid)

    changed_owners = set(changes.values())
    for country, record in world.nation_data.items():
        if not isinstance(record, dict):
            continue
        for army in record.get("armies", ()):
            enemy = army.get("front")
            edges = army.get("front_edges")
            if not edges or (country not in changed_owners and enemy not in changed_owners):
                continue
            updated = set()
            for friendly, opposing in edges:
                if friendly not in changes and opposing not in changes:
                    updated.add((friendly, opposing))
                    continue
                if opposing in changes and provinces[opposing].get("owner") == country:
                    updated.update(shifted(opposing, enemy, country, advancing=True))
                if friendly in changes and provinces[friendly].get("owner") == enemy:
                    updated.update(shifted(friendly, country, enemy, advancing=False))
            army["front_edges"] = [list(edge) for edge in sorted(updated)]


def is_division(context, unit):
    """Whether a unit is a land division a front can place: alive, on its feet,
    and not busy with an order that keeps it where it is."""
    order = unit.get("order")
    return not (unit.get("health", 0) <= 0
                or queries.is_naval_unit(unit.get("type", ""), context=context)
                or queries.unit_movement_speed(unit) <= 0
                or (isinstance(order, dict) and order.get("type") in c.MULTI_DAY_ORDER_TYPES))


def _divisions(context, index, country, army):
    """(unit, province) for the army's land divisions able to take a front order."""
    members = set(army.get("unit_ids", []))
    records = [(unit, province) for unit, province in index.units.get(country, ())
               if unit.get("unit_id") in members]
    if any(queries.unit_group_domain(unit, context=context) != "LAND" for unit, _province in records):
        return []
    return [(unit, province) for unit, province in records if is_division(context, unit)]


def _threats(world_state, country, enemy, front):
    """Strength of the other side's units across the border from each front province."""
    nation_data = world_state.nation_data
    strength = {}
    threats = {}
    for province_id, across in front.items():
        total = 0.0
        for enemy_id in across:
            if enemy_id not in strength:
                strength[enemy_id] = sum(
                    queries.calculate_unit_strength(unit, nation_data)
                    for unit in world_state.id_to_province[enemy_id].get("units", [])
                    if unit.get("health", 0) > 0
                    and (queries.get_unit_combat_owner(unit) == enemy
                         or queries.are_at_war(country, queries.get_unit_combat_owner(unit), nation_data)))
            total += strength[enemy_id]
        threats[province_id] = total
    return threats


def quotas(threats, count):
    """How many of count divisions each key (a front province, or for the AI a
    front) gets: split by weight, more where the threat is greater, in whole
    numbers by largest remainder."""
    strongest = max(threats.values(), default=0.0)
    weights = {key: 1.0 + (THREAT_WEIGHT * threat / strongest if strongest else 0.0)
               for key, threat in threats.items()}
    total = sum(weights.values())
    exact = {key: count * weight / total for key, weight in weights.items()}
    counts = {key: int(share) for key, share in exact.items()}
    left = count - sum(counts.values())
    by_remainder = sorted(exact, key=lambda key: (counts[key] - exact[key], -weights[key], key))
    for key in by_remainder[:left]:
        counts[key] += 1
    return counts


def _route(unit):
    order = unit.get("order")
    if isinstance(order, dict) and order.get("type") == "MOVE":
        return list(order.get("path") or [])
    return []


def _land_paths(index, world_state, owner, start, destination_ids):
    """Find the same routes as the shared land-only search, with each step's entry rule
    read once a day from index rather than worked out for every division."""
    id_to_province = world_state.id_to_province
    nation_data = world_state.nation_data
    destinations = dict.fromkeys(destination_id for destination_id in destination_ids
                                 if destination_id in id_to_province)
    remaining = set(destinations)
    start_id = start.get("id")
    remaining.discard(start_id)

    frontier = [(0.0, start_id)]
    previous = {start_id: None}
    distances = {start_id: 0.0}
    while frontier and remaining:
        distance, current_id = heapq.heappop(frontier)
        if distance != distances[current_id]:
            continue
        remaining.discard(current_id)
        if not remaining:
            break
        current = id_to_province.get(current_id)
        if not current:
            continue
        neighbors = index.neighbors.get(current_id)
        if neighbors is None:
            neighbors = index.neighbors[current_id] = tuple(sorted(current.get("neighbors", []), key=str))
        for neighbor_id in neighbors:
            best = distances.get(neighbor_id, math.inf)
            if best <= distance:
                continue
            allowed = index.enter.get((owner, neighbor_id))
            if allowed is None:
                neighbor = id_to_province.get(neighbor_id)
                allowed = index.enter[owner, neighbor_id] = bool(
                    neighbor and queries.can_land_units_enter(owner, neighbor, nation_data))
            if not allowed:
                continue
            edge = (min(current_id, neighbor_id), max(current_id, neighbor_id))
            length = index.distances.get(edge)
            if length is None:
                length = index.distances[edge] = queries.move_step_distance(
                    world_state, current, id_to_province[neighbor_id])
            total = distance + length
            if total >= best:
                continue
            previous[neighbor_id] = current_id
            distances[neighbor_id] = total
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


def _hold(context, world_state, index, country, divisions, front, shares):
    """Send every division to a front province; returns the (unit, province)
    pairs that stand on the front province they were given."""
    nation_data = world_state.nation_data
    room = dict(shares)
    standing, unplaced = [], []
    for unit, province in divisions:
        route = _route(unit)
        if province["id"] in front and room[province["id"]] > 0:
            room[province["id"]] -= 1
            standing.append((unit, province))
        elif route and route[-1] in front and room[route[-1]] > 0:
            room[route[-1]] -= 1
        else:
            unplaced.append((unit, province))

    def hostile(step):
        owner = world_state.id_to_province[step].get("owner", "Unclaimed")
        if (country, owner) not in index.hostile:
            index.hostile[country, owner] = queries.is_hostile_territory(country, owner, nation_data)
        return index.hostile[country, owner]

    def safe(path):
        # A division walks to the front through land its side holds, not
        # through the enemy's.
        return not any(hostile(step) for step in path[:-1])

    routes = []
    for unit, province in unplaced:
        wanted = [province_id for province_id in sorted(room) if room[province_id] > 0]
        if unit.get("type", "").startswith("Convoy") or queries.is_in_transport(unit):
            # A convoy already at sea can land and walk to the front.
            paths = queries.find_unit_move_paths_to_destinations(
                unit, province, wanted, world_state.id_to_province, nation_data,
                context=context, allow_embark=False)
        else:
            paths = _land_paths(index, world_state, queries.get_unit_combat_owner(unit), province, wanted)
        paths = {province_id: path for province_id, path in paths.items() if safe(path)}
        if paths:
            days = {pid: queries.move_route_days(context, unit, province, path) for pid, path in paths.items()}
            routes.append((unit, paths, days))

    # The closest division to any province still wanting one goes first, so
    # nearby divisions are not used up on far provinces.
    while routes:
        choices = [(days, province_id, index)
                   for index, (_, _, times) in enumerate(routes)
                   for province_id, days in times.items() if room[province_id] > 0]
        if not choices:
            break
        _length, province_id, index = min(choices)
        unit, paths, _ = routes.pop(index)
        unit["order"] = {"type": "MOVE", "path": paths[province_id], "source": "army"}
        room[province_id] -= 1
    return standing


def _distances_from(world_state, targets):
    """Distance over land to the nearest target."""
    distances = {province_id: 0.0 for province_id in targets}
    frontier = [(0.0, province_id) for province_id in distances]
    heapq.heapify(frontier)
    provinces = world_state.id_to_province
    while frontier:
        distance, province_id = heapq.heappop(frontier)
        if distance != distances[province_id]:
            continue
        province = provinces[province_id]
        for neighbor_id in province.get("neighbors", []):
            neighbor = provinces.get(neighbor_id)
            if neighbor is None or queries.is_water_province(neighbor):
                continue
            total = distance + queries.move_step_distance(world_state, province, neighbor)
            if total < distances.get(neighbor_id, math.inf):
                distances[neighbor_id] = total
                heapq.heappush(frontier, (total, neighbor_id))
    return distances


def _offensive_targets(world_state, army):
    enemy = army["front"]
    return [pid for pid in army.get("offensive", ())
            if world_state.id_to_province.get(pid, {}).get("owner") == enemy]


def can_start_offensive(world_state, country, army):
    """An offensive needs a live front, an enemy at war, and enemy-held targets."""
    enemy = army.get("front")
    return bool(enemy and army.get("front_edges")
                and queries.are_at_war(country, enemy, world_state.nation_data)
                and _offensive_targets(world_state, army)
                and army_front(world_state, country, army))


def start_offensive(context, country, army):
    if not can_start_offensive(world_for(context), country, army):
        return False
    army["offensive_active"] = True
    order_army(context, country, army)
    return True


def _attack(context, world_state, army, front, standing, targets):
    """Send the divisions standing on the front toward the offensive targets."""
    nation_data = world_state.nation_data
    distances = _distances_from(world_state, targets)
    for unit, province in standing:
        if queries.unit_org(unit) < ATTACK_MIN_ORG:
            continue
        across = [enemy_id for enemy_id in front[province["id"]]
                  if queries.can_unit_move_step(unit, province, world_state.id_to_province[enemy_id],
                                                nation_data, context=context)]
        if across:
            best = min(across, key=lambda enemy_id: (
                queries.move_step_distance(world_state, province, world_state.id_to_province[enemy_id])
                + distances.get(enemy_id, math.inf), enemy_id))
            unit["order"] = {"type": "MOVE", "path": [best], "source": "army", "offensive_army": army["id"]}


def order_army(context, country, army, index=None):
    """Give one army's divisions their places on its front, and its attacks."""
    world_state = world_for(context)
    enemy = army.get("front")
    if not enemy:
        return
    if index is None:
        index = Index(world_state)
    front = army_front(world_state, country, army)
    targets = []
    if army.get("offensive_active"):
        targets = _offensive_targets(world_state, army)
        if not targets:
            army["offensive"] = []
        if not targets or not front or not queries.are_at_war(country, enemy, world_state.nation_data):
            queries.pause_army_offensive(country, army, world_state.map_data)
            targets = []
    if not front:
        return
    divisions = _divisions(context, index, country, army)
    if not divisions:
        return
    shares = quotas(_threats(world_state, country, enemy, front), len(divisions))
    standing = _hold(context, world_state, index, country, divisions, front, shares)
    # Standing divisions stop whatever else they were doing; attackers are
    # given their target again below, so an attack under way keeps its progress.
    for unit, _province in standing:
        if _route(unit):
            unit["order"] = {"type": "MOVE", "path": []}
    if targets:
        _attack(context, world_state, army, front, standing, targets)


def order_all_armies(context):
    """The day's front orders for every army that has a front."""
    world_state = world_for(context)
    index = Index(world_state)
    for country, record in world_state.nation_data.items():
        if not isinstance(record, dict):
            continue
        for army in record.get("armies", []):
            if isinstance(army, dict) and army.get("front"):
                order_army(context, country, army, index)
