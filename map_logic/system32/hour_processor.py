"""One in-game hour of battle and movement.

A unit with a MOVE order walks along its route at its movement speed.
"move_target" and "move_progress" track its current leg.
A land unit whose next province holds enemy land units does not walk in:
it attacks across the border from where it stands. Every unit attacking one
province fights every land unit in it at war with them, in one battle
(combat_rules.land_battle), and the battle goes on hour by hour, each hour doing
a twenty-fourth of a day's damage and organization pressure
(combat_processor.lose_org). A defender whose organization breaks retreats to a
neighbouring province its side can hold, or is destroyed when it has none; an
attacker whose organization breaks calls the attack off. Once the province holds
no enemy land units the attackers walk in and take it.

Land units never share a province with an enemy (movement_processor.arrive and
movement_processor.separate_enemies). Ships fight only at sea, where enemies in
the same province fight there (combat_processor.process_combat).
"""

import heapq
import math
from itertools import count

from data.state_access import world_for
from data import queries
from map_logic.system32 import combat_processor, combat_rules, movement_processor
from map_logic.system32.time_handler import HOURS_PER_DAY

#: Organization a unit regains in an hour without losing any.
ORG_REGEN_PER_HOUR = 2.0
HOUR = 1 / HOURS_PER_DAY


def _occupied(world_state):
    """The provinces with units in them, the only ones an hour's battles and
    movement look at."""
    return {province["id"]: province for province in world_state.map_data.values() if province.get("units")}


def _restore_province_order(world, occupied):
    """Restore map order after a unit enters a province outside the list."""
    geometry = world.movement_geometry
    if geometry is None:
        ordered = _occupied(world)
    else:
        ordered = {province_id: occupied[province_id]
                   for province_id in sorted(occupied, key=geometry.province_order.__getitem__)}
    occupied.clear()
    occupied.update(ordered)


def process_hour(context):
    """Share one list of occupied provinces across battle, movement, and capture."""
    world = world_for(context)
    occupied = _occupied(world)
    fought = process_battles(context, occupied)
    before_movement = len(occupied)
    moved = process_movement(context, occupied)
    if len(occupied) != before_movement:
        _restore_province_order(world, occupied)
    combat_processor.check_for_post_combat_captures(context, occupied.values())
    return fought or moved


def _orders(context, provinces):
    """(unit, province) for every unit in provinces with a route it can walk
    this hour.

    A unit without a route forgets the progress it had toward one.
    """
    movers = []
    for province in provinces:
        for unit in province["units"]:
            order = unit.get("order")
            if not (isinstance(order, dict) and order.get("type") == "MOVE" and order.get("path")):
                unit.pop("move_target", None)
                unit.pop("move_progress", None)
                continue
            if unit.get("health", 0) <= 0:
                continue
            if unit.get("move_target") != order["path"][0]:
                unit["move_target"] = order["path"][0]
                unit["move_progress"] = 0.0
            movers.append((unit, province))
    return movers


def _enemies_in(unit, province, nation_data):
    side = queries.get_unit_combat_owner(unit)
    return [other for other in province.get("units", [])
            if other.get("health", 0) > 0 and queries.is_land_combatant(other)
            and queries.are_at_war(side, queries.get_unit_combat_owner(other), nation_data)]


def _call_off(unit):
    unit["order"] = {"type": "MOVE", "path": []}
    unit.pop("move_target", None)
    unit.pop("move_progress", None)


def _retreat(context, unit, province):
    """Move a broken land unit to the neighbour its side holds best, or destroy it when it is cut off."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    side = queries.get_unit_combat_owner(unit)
    best = None
    for neighbor_id in sorted(province.get("neighbors", []), key=str):
        neighbor = world_state.id_to_province.get(neighbor_id)
        if (neighbor is None or queries.is_water_province(neighbor)
                or queries.is_hostile_territory(side, neighbor.get("owner", "Unclaimed"), nation_data)
                or not queries.can_land_units_enter(side, neighbor, nation_data)
                or _enemies_in(unit, neighbor, nation_data)):
            continue
        rank = 0 if neighbor.get("owner") == side else 1
        if best is None or rank < best[0]:
            best = (rank, neighbor)
    province["units"].remove(unit)
    _call_off(unit)
    if best is None:
        unit["health"] = 0
        return
    unit["_previous_province_id"] = province["id"]
    destination = best[1]
    unit["_current_province_id"] = destination["id"]
    destination.setdefault("units", []).append(unit)
    return destination


def _fight_land_battle(context, battle):
    """One hour of a land battle."""
    nation_data = world_for(context).nation_data
    # Every volley is measured before any lands, so the hour is simultaneous.
    for targets, total_atk in combat_rules.exchange(battle, nation_data):
        combat_processor.apply_group_damage(total_atk, targets,
                                            nation_data=nation_data, scale=HOUR, land=True)


def process_battles(context, occupied=None):
    """An hour of every battle: across borders on land, then at sea, then
    retreats. True when there was any battle."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    if occupied is None:
        occupied = _occupied(world_state)
    if movement_processor.separate_enemies(context, occupied.values()):
        # Expelled units can be sent to any province.
        occupied.clear()
        occupied.update(_occupied(world_state))
    # Battles move no unit until the retreats at the end.
    org_before = {id(unit): queries.unit_org(unit)
                  for province in occupied.values() for unit in province["units"]}

    attacks = {}
    for unit, province in _orders(context, occupied.values()):
        target = world_state.id_to_province.get(unit["order"]["path"][0])
        if (target is None or not queries.unit_attacks_across(context, unit, target)
                or not queries.can_unit_move_step(unit, province, target, nation_data, context=context)):
            continue
        if queries.unit_org(unit) <= 0:
            _call_off(unit)
            continue
        attacks.setdefault(target["id"], (target, []))[1].append((unit, province))

    attacking, defending, frontline = set(), set(), set()
    for target, records in attacks.values():
        defenders = combat_rules.land_defenders(target, [unit for unit, _province in records], nation_data)
        for unit in defenders:
            # A convoy caught in port fights as the unit it carries.
            if unit.get("type", "").startswith("Convoy"):
                queries.revert_transport(unit, context=context)
        battle = combat_rules.land_battle(target, records, nation_data, defenders)
        if battle is None:
            continue
        attacking.update(id(unit) for unit, _province in records)
        defending.update(id(unit) for unit in battle.sides[1].front + battle.sides[1].reserve)
        frontline.update(id(unit) for side in battle.sides for unit in side.front)
        _fight_land_battle(context, battle)
    fought = combat_processor.process_combat(context, occupied.values(), scale=HOUR)

    # Read every broken unit before moving any, so a retreat is not judged twice.
    broken = []
    for province in occupied.values():
        units = province["units"]
        units[:] = [unit for unit in units if unit.get("health", 0) > 0]
        if not queries.is_water_province(province):
            broken.extend((unit, province) for unit in units
                          if queries.unit_org(unit) <= 0)
    before_retreats = len(occupied)
    for unit, province in broken:
        if id(unit) in defending:
            destination = _retreat(context, unit, province)
            if destination is not None:
                occupied[destination["id"]] = destination
        elif id(unit) in attacking:
            _call_off(unit)
    if len(occupied) != before_retreats:
        _restore_province_order(world_state, occupied)

    # Land reserves and resting units can reorganize between engagements.
    for province in occupied.values():
        for unit in province.get("units", []):
            max_org = queries.unit_max_org(unit)
            if (id(unit) not in frontline and "org" in unit
                    and unit["org"] >= org_before.get(id(unit), max_org)):
                unit["org"] = min(max_org, unit["org"] + ORG_REGEN_PER_HOUR)
                if unit["org"] >= max_org:
                    del unit["org"]
    return bool(attacks) or fought


def process_movement(context, occupied=None):
    """Walk every unit an hour along its route, and move in those that arrive.
    True when any unit arrived."""
    world_state = world_for(context)
    if occupied is None:
        occupied = _occupied(world_state)
    moved = context.session._units_with_move_order_today
    events = []
    sequence = count()
    tolerance = 1e-9

    def advance(unit, province, elapsed, *, continued=False):
        path = unit.get("order", {}).get("path", [])
        if not path or unit.get("health", 0) <= 0 or elapsed >= HOUR:
            return
        target_id = path[0]
        target = world_state.id_to_province.get(target_id)
        if not queries.can_unit_move_step(unit, province, target, world_state.nation_data, context=context):
            _call_off(unit)
            return
        if unit.get("move_target") != target_id:
            unit["move_target"] = target_id
            unit["move_progress"] = 0.0
        if (queries.unit_attacks_across(context, unit, target)
                or not queries.can_unit_leave_current_combat(context, unit, province, step=int(continued))):
            return
        days = queries.move_step_days(context, unit, province, target)
        if not math.isfinite(days):
            return
        progress = unit.get("move_progress", 0.0)
        arrival = elapsed + days * (1.0 - progress)
        if arrival <= HOUR + tolerance:
            heapq.heappush(events, (min(HOUR, arrival), next(sequence), unit, province, target_id))
        else:
            unit["move_progress"] = min(1.0, progress + (HOUR - elapsed) / days)

    for unit, province in _orders(context, occupied.values()):
        moved.add(id(unit))
        advance(unit, province, 0.0)

    active = False
    while events:
        elapsed = events[0][0]
        arriving = []
        # Preserve simultaneous arrivals while letting earlier arrivals affect later ones.
        while events and events[0][0] <= elapsed + tolerance:
            arrival, _, unit, province, target_id = heapq.heappop(events)
            if unit.get("health", 0) > 0 and unit.get("order", {}).get("path", [])[:1] == [target_id]:
                unit["move_progress"] = 1.0
                unit["_current_province_id"] = province["id"]
                arriving.append((arrival, unit, province))
        if not arriving:
            continue
        movement_processor.arrive(context, [unit for _, unit, _ in arriving])
        active = True
        for arrival, unit, origin in arriving:
            destination_id = unit["_current_province_id"]
            if unit.get("move_target") not in unit.get("order", {}).get("path", [])[:1]:
                unit.pop("move_target", None)
                unit.pop("move_progress", None)
            if destination_id != origin["id"]:
                destination = world_state.id_to_province[destination_id]
                occupied[destination_id] = destination
                advance(unit, destination, arrival, continued=True)
    return active
