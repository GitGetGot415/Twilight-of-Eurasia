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

The other units follow short rules: badly wounded units repair where they
stand when they can; aircraft at war strike the strongest enemy force in
range, or patrol; warships at war attack enemy ships close by when together
they outweigh them by AI_ATTACK_RATIO; and land units at sea make for the
nearest coast of their own.

The AI sees what fog of war lets it see.
"""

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
            _organize_armies(context, world, index, country, enemies)
            if enemies:
                _air(context, world, country, units)
                _navy(context, world, country, units)
            _landings(context, index, country, units)
    progress.completed = progress.total


def _enemies(context, country):
    """Countries at war with this one, plus (if the scenario allows surprise
    attacks) those it is about to declare war on."""
    world_state = world_for(context)
    record = world_state.nation_data[country]
    enemies = set(record.get("at_war_with", []))
    if queries.get_scenario_flag("surprise_attack", c.DEFAULT_SURPRISE_ATTACK,
                                 world_state.scenario_settings):
        enemies.update(action["target"] for action in record.get("queued_ai_actions", [])
                       if action.get("action") == "WAR_DECLARATION")
        enemies.update(target for target, info in record.get("pending_diplomacy", {}).items()
                       if isinstance(info, dict) and info.get("action") == "WAR_DECLARATION")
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


def _organize_armies(context, world, index, country, enemies):
    """One army per front, sized by the strength facing it, each with its
    offensive started or halted by strength ratio."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    divisions = {unit["unit_id"]: (unit, province)
                 for unit, province in index.units.get(country, ())
                 if fronts.is_division(context, unit)}

    facing = {}
    for enemy in enemies:
        front = fronts.front_provinces(world_state, country, enemy, index)
        if front:
            facing[enemy] = (front, _facing_strength(context, world, country, enemy, front))
    if not facing:
        rival = _rival(context, world, country)
        front = fronts.front_provinces(world_state, country, rival, index) if rival else {}
        if front:
            facing[rival] = (front, _facing_strength(context, world, country, rival, front))

    armies = nation_data[country].setdefault("armies", [])
    if not facing or not divisions:
        armies[:] = []
        return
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
    armies[:] = roster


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
    strikes = [queries.canonical_air_order(context, unit, base, {"type": "AIR_ATTACK", "target_id": target_id})
               for target_id in sorted(queries.get_air_targets(context, unit, base, "AIR_ATTACK",
                                                               cache=range_cache))]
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
