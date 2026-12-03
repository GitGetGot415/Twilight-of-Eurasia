"""Front lines and offensives: where an army's divisions stand each day.

An army with a front ("front" on the army record: a country) holds the border
with that country: the land provinces its own country owns next to that
country's land (front_provinces). Every day its land divisions are spread
over those provinces, more of them where more of the other side's strength
stands across the border, and each walks to the province it is given. A
division already on the front, or on its way there, keeps its place while that
province still wants it, so the line does not reshuffle every day.

An army with an offensive ("offensive": target provinces) attacks too, while
its country is at war with the front's country: every division standing on the
front with enough organization attacks the neighbouring enemy province closest
to the targets, counted in steps over land. The battles, and the march in
after a win, are hour_processor's border battles. Once the front's country
holds none of the targets, the offensive is over and the army holds its new
front.

Runs every day (turn_processor._resolve_day), and for one army when the player
gives it a front or an offensive.
"""

import collections

import data.constants as c
from data import queries
from data.constants import MAX_ORG
from data.state_access import world_for

#: A division with less organization than this holds instead of attacking.
ATTACK_MIN_ORG = 30.0
#: How much more a front province is wanted with the strongest enemy force
#: across the border than with none.
THREAT_WEIGHT = 2.0


def front_provinces(world_state, country, enemy):
    """{province id: sorted enemy neighbour ids} for every land province country
    owns next to land enemy owns."""
    front = {}
    for province in world_state.map_data.values():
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


def _divisions(context, world_state, country, army):
    """(unit, province) for the army's land divisions able to take a front order."""
    members = set(army.get("unit_ids", []))
    divisions = []
    for province in world_state.map_data.values():
        if queries.is_water_province(province):
            continue
        for unit in province.get("units", []):
            if unit.get("owner") != country or unit.get("unit_id") not in members:
                continue
            order = unit.get("order")
            if (unit.get("health", 0) <= 0 or queries.unit_is_air_drop_recovering(unit)
                    or queries.is_air_unit(unit, context=context)
                    or queries.is_naval_unit(unit.get("type", ""), context=context)
                    or queries.unit_movement_speed(unit) <= 0
                    or (isinstance(order, dict) and order.get("type") in c.ORDERS_BLOCKING_MOVEMENT)):
                continue
            divisions.append((unit, province))
    return divisions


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
                    queries.calculate_unit_strength(unit)
                    for unit in world_state.id_to_province[enemy_id].get("units", [])
                    if unit.get("health", 0) > 0
                    and (queries.get_unit_combat_owner(unit) == enemy
                         or queries.are_at_war(country, queries.get_unit_combat_owner(unit), nation_data)))
            total += strength[enemy_id]
        threats[province_id] = total
    return threats


def _quotas(threats, count):
    """How many divisions each front province gets: count split by weight,
    whole numbers by largest remainder."""
    strongest = max(threats.values(), default=0.0)
    weights = {province_id: 1.0 + (THREAT_WEIGHT * threat / strongest if strongest else 0.0)
               for province_id, threat in threats.items()}
    total = sum(weights.values())
    exact = {province_id: count * weight / total for province_id, weight in weights.items()}
    quotas = {province_id: int(share) for province_id, share in exact.items()}
    left = count - sum(quotas.values())
    by_remainder = sorted(exact, key=lambda province_id: (
        quotas[province_id] - exact[province_id], -weights[province_id], province_id))
    for province_id in by_remainder[:left]:
        quotas[province_id] += 1
    return quotas


def _route(unit):
    order = unit.get("order")
    if isinstance(order, dict) and order.get("type") == "MOVE":
        return list(order.get("path") or [])
    return []


def _hold(context, world_state, country, divisions, front, quotas):
    """Send every division to a front province; returns the (unit, province)
    pairs that stand on the front province they were given."""
    nation_data = world_state.nation_data
    room = dict(quotas)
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

    def safe(path):
        # A division walks to the front through land its side holds, not
        # through the enemy's.
        return not any(queries.is_hostile_territory(
            country, world_state.id_to_province[step].get("owner", "Unclaimed"), nation_data)
            for step in path[:-1])

    routes = []
    for unit, province in unplaced:
        paths = queries.find_unit_move_paths_to_destinations(
            unit, province, [province_id for province_id in sorted(room) if room[province_id] > 0],
            world_state.id_to_province, nation_data, context=context)
        paths = {province_id: path for province_id, path in paths.items() if safe(path)}
        if paths:
            routes.append((unit, paths))

    # The closest division to any province still wanting one goes first, so
    # nearby divisions are not used up on far provinces.
    while routes:
        choices = [(len(path), province_id, index)
                   for index, (unit, paths) in enumerate(routes)
                   for province_id, path in paths.items() if room[province_id] > 0]
        if not choices:
            break
        _length, province_id, index = min(choices)
        unit, paths = routes.pop(index)
        unit["order"] = {"type": "MOVE", "path": paths[province_id]}
        room[province_id] -= 1
    return standing


def _steps_from(world_state, targets):
    """Steps over land from the nearest target to every province reached."""
    steps = {province_id: 0 for province_id in targets}
    queue = collections.deque(targets)
    while queue:
        province_id = queue.popleft()
        for neighbor_id in world_state.id_to_province[province_id].get("neighbors", []):
            neighbor = world_state.id_to_province.get(neighbor_id)
            if (neighbor_id in steps or neighbor is None
                    or queries.is_water_province(neighbor)):
                continue
            steps[neighbor_id] = steps[province_id] + 1
            queue.append(neighbor_id)
    return steps


def _attack(context, world_state, country, enemy, army, front, standing):
    """Send the divisions standing on the front at the enemy province closest
    to the offensive's targets; ends the offensive once they are all taken."""
    targets = [province_id for province_id in army.get("offensive", [])
               if world_state.id_to_province[province_id].get("owner") == enemy]
    if not targets:
        army["offensive"] = []
        return False
    nation_data = world_state.nation_data
    if not queries.are_at_war(country, enemy, nation_data):
        return False
    steps = _steps_from(world_state, targets)
    far = len(world_state.id_to_province)
    for unit, province in standing:
        if unit.get("org", MAX_ORG) < ATTACK_MIN_ORG:
            continue
        across = [enemy_id for enemy_id in front[province["id"]]
                  if queries.can_unit_move_step(unit, province, world_state.id_to_province[enemy_id],
                                                nation_data, context=context)]
        if across:
            best = min(across, key=lambda enemy_id: (steps.get(enemy_id, far), enemy_id))
            unit["order"] = {"type": "MOVE", "path": [best]}
    return True


def order_army(context, country, army):
    """Give one army's divisions their places on its front, and its attacks."""
    world_state = world_for(context)
    enemy = army.get("front")
    if not enemy:
        return
    front = front_provinces(world_state, country, enemy)
    if not front:
        return
    divisions = _divisions(context, world_state, country, army)
    if not divisions:
        return
    quotas = _quotas(_threats(world_state, country, enemy, front), len(divisions))
    standing = _hold(context, world_state, country, divisions, front, quotas)
    # Standing divisions stop whatever else they were doing; attackers are
    # given their target again below, so an attack under way keeps its progress.
    for unit, _province in standing:
        if _route(unit):
            unit["order"] = {"type": "MOVE", "path": []}
    if army.get("offensive"):
        _attack(context, world_state, country, enemy, army, front, standing)


def order_all_armies(context):
    """The day's front orders for every army that has a front."""
    for country, record in world_for(context).nation_data.items():
        if not isinstance(record, dict):
            continue
        for army in record.get("armies", []):
            if isinstance(army, dict) and army.get("front"):
                order_army(context, country, army)
