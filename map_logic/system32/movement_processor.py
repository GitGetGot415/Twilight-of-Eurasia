
# Faction and agreement cleanup calls movement helpers. Keep those mutation imports local to avoid cycles.

from data.state_access import world_for
from collections import deque

import data.constants as c
from data import queries
from data.queries import equipment
from map_logic.territory import ownership
from map_logic.diplomacy import war_actions


def process_dead_nations(context):
    """Removes defunct units, wars, and access grants, preserving faction exiles."""
    world_state = world_for(context)
    # A government in exile survives only while another member still has land
    # from which it could restore the defeated country. Do this before deriving
    # political activity so an exhausted faction's units and wars are cleaned
    # in this same turn.
    from map_logic.diplomacy.faction_actions import disband_exhausted_factions
    disband_exhausted_factions(world_state.map_data, world_state.nation_data)

    active_nations = queries.get_politically_active_nations(
        world_state.map_data, world_state.nation_data)

    # 1. Disband units whose owners are genuinely defunct.
    for province in world_state.map_data.values():
        surviving_units = []
        for unit in province.get("units", []):
            owner = unit.get("owner")
            # Faction-backed governments in exile retain their armies. They
            # remain on the map until a faction member restores their land.
            if owner in c.UNPLAYABLE_NATIONS or owner in active_nations:
                surviving_units.append(unit)

        # Overwrite the province units with only the survivors
        province["units"] = surviving_units

    # 2. Clean up wars and access after post-combat captures changed who remains
    # politically active.
    queries.cleanup_ghost_wars(world_state.nation_data, active_nations)
    war_actions.reconcile_retired_military_access(world_state.nation_data, active_nations)

    for nation, data in list(world_state.nation_data.items()):
        # --- Master Independence on Collapse ---
        master = data.get("master", "")
        if master and master not in active_nations:
            from map_logic.diplomacy.puppet_actions import break_puppet_link
            break_puppet_link(world_state.nation_data, master, nation)

def process_unit_maintenance_orders(context, order_types=None):
    """Processes 1-turn timers for maintenance orders (conversions, disbands, upgrades).

    Consolidates the individual maintenance passes into a single sweep over provinces and units.
    """
    world_state = world_for(context)
    unit_library = queries.get_unit_library(context)
    allowed_types = {"DISBAND", "UPGRADE", "CONVERT"} if order_types is None else set(order_types)

    for province in world_state.map_data.values():
        units_to_keep = []
        for unit in province.get("units", []):
            order = unit.get("order")
            if not isinstance(order, dict):
                units_to_keep.append(unit)
                continue

            order_type = order.get("type")
            if order_type not in allowed_types or "turns_left" not in order:
                units_to_keep.append(unit)
                continue

            # 1. Validation & pre-decrement checks
            if order_type == "UPGRADE" and queries.get_unit_tier(unit.get("type", ""), context=context) <= 0:
                unit["order"] = {"type": "MOVE", "path": []}
                units_to_keep.append(unit)
                continue

            # 2. Timer decrement
            order["turns_left"] -= 1

            if order["turns_left"] <= 0:
                # 3. Completion execution
                country = world_state.nation_data.get(unit.get("owner"), {})
                if order_type == "DISBAND":
                    # The unit's equipment and manpower return, as much as its health has left.
                    _return_to_stockpile(country, unit, unit_library)
                    continue
                elif order_type == "UPGRADE":
                    target_type = order.get("target_type")
                    stockpile = country.get("stockpile", {})
                    if (not unit.get("equipment_requirements") and target_type in unit_library
                            and stockpile.get(target_type, 0) >= 1):
                        stockpile[target_type] -= 1
                        _return_to_stockpile(country, unit, unit_library, manpower=False)
                        unit["type"] = target_type
                        queries.apply_library_stats(unit, unit_library, world_state.nation_data)
                    unit["order"] = {"type": "MOVE", "path": []}
                elif order_type == "CONVERT":
                    target = order.get("to")
                    if target in ["Convoy", "Truck"]:
                        queries.load_transport(unit, target, context=context)
                    else:
                        queries.revert_transport(unit, context=context)
                    unit["order"] = {"type": "MOVE", "path": []}

            units_to_keep.append(unit)

        province["units"] = units_to_keep


def _return_to_stockpile(country, unit, unit_library, *, manpower=True):
    """A unit's equipment, and its manpower, back to its owner in proportion to its health."""
    unit_type = queries.get_base_unit_type(unit)
    share = max(0.0, min(1.0, unit.get("health", 0) / max(1, unit.get("max_health", 1))))
    stockpile = country.setdefault("stockpile", {})
    if unit.get("equipment_requirements"):
        for model, amount in unit["equipment"].items():
            stockpile[model] = stockpile.get(model, 0) + amount
    else:
        stockpile[unit_type] = stockpile.get(unit_type, 0) + share
    if manpower:
        country["manpower"] = country.get("manpower", 0) + share * unit_library.get(unit_type, {}).get("cost_manpower", 0)


def arrive(context, arriving):
    """Move units into the first province of their paths under the normal
    movement rules. Each unit's "_current_province_id" names the province it
    stands in.

    Every arriving unit leaves first, then each enters in turn. A land unit
    whose next province enemy land units now hold -- they arrived earlier in
    the same hour -- stays where it was and keeps its route, so it attacks
    across the border next hour. A unit that may not enter keeps standing
    where it was; one whose route became illegal also loses the route.
    """
    world_state = world_for(context)
    leaving = {}
    for unit in arriving:
        leaving.setdefault(unit["_current_province_id"], set()).add(id(unit))
    for province_id, unit_ids in leaving.items():
        province = world_state.id_to_province[province_id]
        province["units"] = [unit for unit in province.get("units", []) if id(unit) not in unit_ids]

    for unit in arriving:
        if unit.get("health", 0) <= 0:
            continue
        curr_prov = world_state.id_to_province[unit["_current_province_id"]]
        destination = _enter(context, unit, curr_prov) or curr_prov
        destination.setdefault("units", []).append(unit)


def _enter(context, unit, curr_prov):
    """The province unit moves into, taking it when it is an undefended enemy's, or None when it stays."""
    world_state = world_for(context)
    order = unit.get("order")
    if not order or not order.get("path"):
        return None

    target_id = order["path"][0]
    target_prov = world_state.id_to_province.get(target_id)
    if not target_prov:
        return None

    combat_owner = queries.get_unit_combat_owner(unit)
    nation_data = world_state.nation_data

    # --- Combat Lock (Execution Check) ---
    if not queries.can_unit_leave_current_combat(context, unit, curr_prov):
        # Held by the fight, but keeps its route.
        return None

    dest_is_water = queries.is_water_province(target_prov)
    u_type = unit.get("type", "")
    is_convoy = u_type.startswith("Convoy")
    if is_convoy and not queries.can_convoy_enter(curr_prov, target_prov):
        order["path"] = []
        return None
    is_warship = not is_convoy and context.cached_unit_library.get(u_type, {}).get("naval_unit", False)

    if is_warship:
        # Ships dock only in friendly ports.
        can_enter = queries.can_ships_enter(combat_owner, target_prov, nation_data)
    elif is_convoy and dest_is_water:
        can_enter = True
    else:
        can_enter = queries.can_land_units_enter(combat_owner, target_prov, nation_data)
    if not can_enter:
        order["path"] = []
        return None
    if queries.unit_attacks_across(context, unit, target_prov):
        # Enemy land units got there first: attack across the border instead.
        return None

    unit["_previous_province_id"] = unit["_current_province_id"]
    unit["_current_province_id"] = target_id
    order["path"].pop(0)

    # --- INSTANT CONVERT FOR CONVOYS UPON LANDING ---
    if is_convoy and not dest_is_water:
        queries.revert_transport(unit, context=context)

    # A land unit takes an enemy or unclaimed province it walks into: no enemy
    # land unit can be there. Enemy ships in its port leave next hour
    # (separate_enemies).
    dest_owner = target_prov.get("owner", "Unclaimed")
    if (not dest_is_water and not is_warship
            and (dest_owner == "Unclaimed"
                 or dest_owner in nation_data.get(combat_owner, {}).get("at_war_with", []))):
        # faction core transfer stuff
        true_owner = queries.get_faction_core_transfer_target(combat_owner, target_prov, nation_data)
        ownership.conquer_province(context, target_prov, true_owner)
    return target_prov


def separate_enemies(context, provinces):
    """Keep enemies apart on land. Returns whether any unit moved.

    Land units never share a province with an enemy, and ships never stay in
    the port of a nation at war with them. Both can still happen when a war
    starts while units stand in each other's territory, or when a port is
    taken. Ships of the owner's enemies sail out to a neighbouring sea
    province, or sink when there is none. Then land units in the territory of
    a nation at war with them go home (send_unit_home), and then any land unit
    other than the owner's that still shares the province with an enemy.
    """
    world_state = world_for(context)
    nation_data = world_state.nation_data
    side = queries.get_unit_combat_owner
    moved = False
    for province in provinces:
        units = province.get("units", [])
        if not units or queries.is_water_province(province):
            continue
        owner = province.get("owner", "Unclaimed")
        if all(side(unit) == owner for unit in units):
            continue

        for unit in [unit for unit in units if not queries.is_land_combatant(unit)
                     and queries.is_hostile_territory(side(unit), owner, nation_data)]:
            _put_to_sea(context, province, unit)
            moved = True

        def facing_enemy(unit):
            return any(other is not unit and queries.is_land_combatant(other)
                       and queries.are_at_war(side(unit), side(other), nation_data)
                       for other in province["units"])

        for must_leave in (lambda nation: queries.is_hostile_territory(nation, owner, nation_data),
                           lambda nation: nation != owner):
            for unit in [unit for unit in province["units"]
                         if queries.is_land_combatant(unit) and must_leave(side(unit))]:
                # Read again: the enemy it faced may have gone home already.
                if facing_enemy(unit) and send_unit_home(context, province, unit):
                    moved = True
    return moved


def _put_to_sea(context, province, unit):
    """Move a ship out of a port to a neighbouring sea province, or sink it when there is none."""
    world_state = world_for(context)
    province["units"].remove(unit)
    order = unit.get("order")
    if isinstance(order, dict):
        order["path"] = []
    sea = next((neighbor for neighbor in (world_state.id_to_province.get(neighbor_id)
                                          for neighbor_id in sorted(province.get("neighbors", []), key=str))
                if neighbor is not None and queries.is_water_province(neighbor)), None)
    if sea is None:
        unit["health"] = 0
        return
    unit["_previous_province_id"] = province["id"]
    unit["_current_province_id"] = sea["id"]
    sea.setdefault("units", []).append(unit)


def nearest_owned_province(start_id, owner, id_to_province):
    """BFS over the province graph for the closest tile owned by `owner`, the start included."""
    if start_id not in id_to_province:
        return None
    seen = {start_id}
    queue = deque([start_id])
    while queue:
        province = id_to_province.get(queue.popleft())
        if not province:
            continue
        if province.get("owner") == owner:
            return province
        for neighbor_id in province.get("neighbors", []):
            if neighbor_id not in seen:
                seen.add(neighbor_id)
                queue.append(neighbor_id)
    return None

def send_unit_home(context, province, unit):
    """Teleports one unit off `province` to the nearest tile its owner holds.

    The EU4-style exiled army (process_stranded_units). Returns False, leaving
    the unit where it is, if its owner has no ground left to stand on.
    """
    world_state = world_for(context)
    home_prov = nearest_owned_province(province["id"], unit["owner"], world_state.id_to_province)
    if home_prov is None:
        return False  # nation holds no territory to return the unit to

    province["units"].remove(unit)
    unit["_current_province_id"] = home_prov["id"]
    unit["_previous_province_id"] = home_prov["id"]
    order = unit.get("order")
    if isinstance(order, dict):
        order["path"] = []
    home_prov.setdefault("units", []).append(unit)
    return True


def is_land_unit(unit, unit_library=None):
    """Whether this unit walks. Naval units follow separate coastal rules."""
    library = unit_library if unit_library is not None else queries.get_unit_library()
    stats = library.get(unit.get("type", ""), {})
    return not (unit.get("naval_unit") or stats.get("naval_unit", False))


def process_beached_units(context):
    """Puts anything that walks back aboard ship when it is found out at sea.

    A land unit has no legal way into a water province -- can_land_units_enter
    refuses one outright -- so a division standing in the ocean is always the
    wreckage of a bug rather than a move somebody made, and the honest repair is
    to put it back in the transport it must have been in to get there. It keeps
    its move order: a convoy may sail into an adjacent land tile and unpacks on
    arrival, so an invasion that was already under way still lands.

    Written for saves/HOW DO YOU LAUNCH ARTILLERY FROM THE OCEAN, where a
    meeting engagement fought across a shoreline unpacked three convoys that
    were still at sea (a rule since fixed, and meeting engagements since
    replaced by hour_processor's border battles). This is the net under that:
    it heals the saves the old rule already damaged, and closes off any other
    route to the same state.
    """
    world_state = world_for(context)
    unit_library = queries.get_unit_library(context)

    for province in world_state.map_data.values():
        if not queries.is_water_province(province):
            continue

        for unit in province.get("units", []):
            if not is_land_unit(unit, unit_library):
                continue

            # A Truck is a land transport, so it is caught by the same net.
            # Unload it first rather than wrapping one carrier inside another.
            if unit.get("type", "").startswith("Truck ("):
                queries.revert_transport(unit, context=context)

            queries.load_transport(unit, "Convoy", context=context)


def process_stranded_units(context):
    """Exiles armies that end up occupying foreign soil without a legal right to be there.

    A unit can find itself standing in territory it no longer has any claim to enter
    (peace is signed, access is revoked, a faction dissolves) since none of
    those events forcibly move units off the map. Rather than pathfinding a route home
    like a real retreat, we just teleport it to the nearest province it still owns,
    mirroring EU4-style "exiled army" handling.
    """
    world_state = world_for(context)
    unit_library = queries.get_unit_library(context)

    for province in list(world_state.map_data.values()):
        owner = province.get("owner")
        if owner in c.UNPLAYABLE_NATIONS:
            continue

        units = province.get("units", [])
        if not units:
            continue

        stranded = []
        for unit in units:
            unit_owner = unit.get("owner")
            unit_side = queries.get_unit_combat_owner(unit)
            if not unit_owner or unit_side == owner or unit_owner in c.UNPLAYABLE_NATIONS:
                continue

            # Naval units follow separate coastal-access rules; only land armies exile here.
            if not is_land_unit(unit, unit_library):
                continue

            if queries.can_land_units_enter(unit_side, province, world_state.nation_data):
                continue  # legally present: at war, has access, or friendly territory

            stranded.append(unit)

        if not stranded:
            continue

        for unit in stranded:
            send_unit_home(context, province, unit)
