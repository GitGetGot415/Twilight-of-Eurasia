"""One in-game hour of battle and movement.

A unit with a MOVE order walks toward the first province of its path, and
reaches it after 24 / speed hours ("move_target" and "move_progress" on the
unit). A land unit whose next province holds enemy units does not walk in: it
attacks across the border from where it stands, and the battle goes on hour by
hour, each hour doing a twenty-fourth of a day's damage and taking organization
with it (combat_processor.lose_org). A defender whose organization breaks
retreats to a neighbouring province its side can hold, or is destroyed when it
has none; an attacker whose organization breaks calls the attack off. Once the
province is empty the attackers walk in and take it.

Enemies that end up in the same province (ships at sea, or two armies reaching
an empty province in the same hour) fight there, as combat_processor.process_combat
always did, and a broken land unit among them retreats the same way.
"""

from data.state_access import world_for
from data import queries
from map_logic.system32 import combat_processor, combat_rules, movement_processor
from data.constants import MAX_ORG
from map_logic.system32.time_handler import HOURS_PER_DAY

#: Organization a unit regains in an hour without losing any.
ORG_REGEN_PER_HOUR = 2.0
HOUR = 1 / HOURS_PER_DAY


def _occupied(world_state):
    """The provinces with units in them, the only ones an hour's battles and
    movement look at."""
    return [province for province in world_state.map_data.values() if province.get("units")]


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
            is_air = queries.is_air_unit(unit, context=context)
            if is_air and not queries.air_unit_can_move_on_ground(unit, context=context):
                continue
            if is_air or queries.is_air_transport(unit, context=context):
                try:
                    queries.canonical_unit_order(context, unit["owner"], province, unit, order)
                except ValueError:
                    unit["order"] = {"type": "MOVE", "path": []}
                    continue
            if unit.get("move_target") != order["path"][0]:
                unit["move_target"] = order["path"][0]
                unit["move_progress"] = 0.0
            movers.append((unit, province))
    return movers


def _enemies_in(unit, province, nation_data):
    side = queries.get_unit_combat_owner(unit)
    return [other for other in province.get("units", [])
            if other.get("health", 0) > 0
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
    unit["_current_province_id"] = best[1]["id"]
    best[1].setdefault("units", []).append(unit)


def _fight_border_battle(context, target, attackers):
    """One hour of attackers in neighbouring provinces against the enemies holding target."""
    nation_data = world_for(context).nation_data
    defenders = [unit for unit in target.get("units", [])
                 if unit.get("health", 0) > 0
                 and any(queries.are_at_war(queries.get_unit_combat_owner(unit),
                                            queries.get_unit_combat_owner(attacker), nation_data)
                         for attacker in attackers)]
    if not defenders:
        return defenders
    queries.prepare_aircraft_for_ground_combat(defenders, nation_data, attackers, context=context)
    for unit in defenders:
        if unit.get("type", "").startswith("Convoy"):
            queries.revert_transport(unit, context=context)
    battle = combat_rules.build_battle([defenders, attackers], nation_data,
                                       terrain=target.get("terrain"), tiles=(target, target))
    defender_ids = {id(unit) for unit in defenders}

    def fort_bonus(unit):
        if id(unit) not in defender_ids:
            return 0
        return queries.get_fort_defense_bonus(target, unit, nation_data, combat_active=True)

    # Every volley is measured before any lands, so the hour is simultaneous.
    for targets, total_atk in combat_rules.exchange(battle, nation_data):
        combat_processor.apply_group_damage(total_atk, targets, fort_bonus,
                                            nation_data=nation_data, scale=HOUR)
    return defenders


def process_battles(context):
    """An hour of every battle: across borders, then inside provinces, then
    retreats. True when there was any battle."""
    world_state = world_for(context)
    nation_data = world_state.nation_data
    # Battles move no unit until the retreats at the end.
    occupied = _occupied(world_state)
    org_before = {id(unit): unit.get("org", MAX_ORG)
                  for province in occupied for unit in province["units"]}

    attacks = {}
    for unit, province in _orders(context, occupied):
        target = world_state.id_to_province.get(unit["order"]["path"][0])
        if target is None or not queries.unit_attacks_across(context, unit, target):
            continue
        if unit.get("org", MAX_ORG) <= 0:
            _call_off(unit)
            continue
        attacks.setdefault(target["id"], (target, []))[1].append((unit, province))

    attacking, defending = set(), set()
    for target, records in attacks.values():
        attackers = [unit for unit, _province in records]
        attacking.update(id(unit) for unit in attackers)
        defending.update(id(unit) for unit in _fight_border_battle(context, target, attackers))
    fought = combat_processor.process_combat(context, occupied, scale=HOUR)

    # Read every broken unit before moving any, so a retreat is not judged twice.
    broken = []
    for province in occupied:
        units = province["units"]
        units[:] = [unit for unit in units if unit.get("health", 0) > 0]
        if not queries.is_water_province(province):
            broken.extend((unit, province) for unit in units
                          if unit.get("org", MAX_ORG) <= 0 and not queries.is_air_unit(unit, context=context))
    for unit, province in broken:
        if id(unit) in defending or _enemies_in(unit, province, nation_data):
            _retreat(context, unit, province)
        elif id(unit) in attacking:
            _call_off(unit)
    if broken:
        # Retreats moved units into provinces that may have been empty.
        occupied = _occupied(world_state)

    # Units that lost no organization this hour regain some.
    for province in occupied:
        for unit in province.get("units", []):
            if "org" in unit and unit["org"] >= org_before.get(id(unit), MAX_ORG):
                unit["org"] = min(MAX_ORG, unit["org"] + ORG_REGEN_PER_HOUR)
                if unit["org"] >= MAX_ORG:
                    del unit["org"]
    return bool(attacks) or fought


def process_movement(context):
    """Walk every unit an hour along its route, and move in those that arrive.
    True when any unit arrived."""
    world_state = world_for(context)
    moved = context.session._units_with_move_order_this_turn
    arriving = []
    for unit, province in _orders(context, _occupied(world_state)):
        moved.add(id(unit))
        target = world_state.id_to_province.get(unit["order"]["path"][0])
        if (target is None or queries.unit_attacks_across(context, unit, target)
                or not queries.can_unit_leave_current_combat(context, unit, province)):
            continue
        speed = queries.unit_movement_speed(unit)
        # Rounded, so 24 hours of a twenty-fourth add up to a whole province.
        unit["move_progress"] = min(1.0, round(unit.get("move_progress", 0.0) + speed * HOUR, 9))
        if unit["move_progress"] >= 1.0:
            unit["_current_province_id"] = province["id"]
            arriving.append(unit)
    if not arriving:
        return False

    if not hasattr(context, "cached_unit_library"):
        context.cached_unit_library = queries.get_unit_library(context)
    movement_processor.arrive(context, arriving)
    for unit in arriving:
        path = unit.get("order", {}).get("path") or []
        if unit.get("move_target") not in path[:1]:
            # Arrived, or the route was refused: start afresh toward the next province.
            unit.pop("move_target", None)
            unit.pop("move_progress", None)
    return True
