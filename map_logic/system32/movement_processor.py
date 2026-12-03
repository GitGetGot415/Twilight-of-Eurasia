
# Faction and agreement cleanup calls movement helpers. Keep those mutation imports local to avoid cycles.

from data.state_access import world_for
from collections import deque

import data.constants as c
from data import queries
from map_logic.territory import ownership
from map_logic.diplomacy import war_actions
from map_logic.diplomacy.diplomacy_events import log_global_event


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
            log_global_event(world_state.nation_data, f"{nation} has achieved independence following the collapse of {master}!")

def process_unit_maintenance_orders(context, order_types=None):
    """Processes 1-turn timers for maintenance orders (conversions, disbands, repairs, upgrades).

    Consolidates the four individual maintenance passes into a single sweep over provinces and units.
    """
    world_state = world_for(context)
    unit_library = queries.get_unit_library(context)
    allowed_types = {"DISBAND", "UPGRADE", "REPAIR", "CONVERT"} if order_types is None else set(order_types)

    for province in world_state.map_data.values():
        units_to_keep = []
        has_factory = None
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
            if order_type == "DISBAND":
                if unit.get("air_cargo"):
                    unit["order"] = {"type": "MOVE", "path": []}
                    units_to_keep.append(unit)
                    continue
            elif order_type == "UPGRADE":
                if has_factory is None:
                    has_factory = queries.has_industry(province)
                if queries.is_air_unit(unit, context=context):
                    try:
                        queries.canonical_unit_order(context, unit["owner"], province, unit, order)
                    except ValueError:
                        unit["order"] = {"type": "MOVE", "path": []}
                        units_to_keep.append(unit)
                        continue
                if not has_factory or queries.get_unit_tier(unit.get("type", ""), context=context) <= 0:
                    unit["order"] = {"type": "MOVE", "path": []}
                    units_to_keep.append(unit)
                    continue
            elif order_type == "CONVERT":
                if queries.is_air_unit(unit, context=context) or queries.is_air_transport(unit, context=context):
                    try:
                        queries.canonical_unit_order(context, unit["owner"], province, unit, order)
                    except ValueError:
                        unit["order"] = {"type": "MOVE", "path": []}
                        units_to_keep.append(unit)
                        continue

            # 2. Timer decrement
            order["turns_left"] -= 1

            if order["turns_left"] <= 0:
                # 3. Completion execution
                if order_type == "DISBAND":
                    p_data = world_state.nation_data.get(unit.get("owner"))
                    if p_data:
                        u_type = unit.get("original_type", unit.get("type"))
                        stats = unit_library.get(u_type, {})
                        queries.refund_resources(p_data, stats)
                    # Dropped from province units
                    continue
                elif order_type == "UPGRADE":
                    target_type = order.get("target_type")
                    if target_type and target_type in unit_library:
                        unit["type"] = target_type
                        queries.apply_library_stats(unit, unit_library, world_state.nation_data)
                    unit["order"] = {"type": "MOVE", "path": []}
                elif order_type == "REPAIR":
                    unit["health"] = unit.get("max_health", c.DEFAULT_UNIT_HP)
                    unit.pop("repair_trip", None)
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


def arrive(context, arriving):
    """Move units into the first province of their paths, all at once, under
    the normal movement rules. Each unit's "_current_province_id" names the
    province it stands in. A unit that may not enter keeps standing there; one
    whose route became illegal also loses the route.
    """
    world_state = world_for(context)
    arriving_ids = {id(unit) for unit in arriving}
    for province in world_state.map_data.values():
        province["units"] = [unit for unit in province.get("units", []) if id(unit) not in arriving_ids]

    for unit in arriving:
        order = unit.get("order")
        if not order or not order.get("path"): continue

        target_id = order["path"][0]
        target_prov = world_state.id_to_province.get(target_id)
        if not target_prov: continue
        if ((queries.is_air_unit(unit, context=context) or queries.is_air_transport(unit, context=context))
                and not queries.is_water_province(target_prov)
                and not queries.air_unit_can_land(unit, target_prov, world_state.nation_data)):
            order["path"] = []
            continue

        combat_owner = queries.get_unit_combat_owner(unit)
        player_data = world_state.nation_data.get(combat_owner, {})
        dest_owner = target_prov.get("owner", "Unclaimed")

        # --- Combat Lock (Execution Check) ---
        curr_prov = world_state.id_to_province.get(unit["_current_province_id"])
        if curr_prov and not queries.can_unit_leave_current_combat(context, unit, curr_prov):
            # Held by the fight, but keeps its route.
            continue
        # ------------------------------------------

        # --- SHIP RULES EVALUATION ---
        dest_is_water = queries.is_water_province(target_prov)
        u_type = unit.get("type", "")
        is_convoy = u_type.startswith("Convoy")

        # --- Convoy Land Movement Check ---
        if is_convoy and curr_prov:
            if not queries.can_convoy_enter(curr_prov, target_prov):
                order["path"] = []
                continue
        # ---------------------------------------

        if is_convoy:
            is_naval = True
        else:
            stats = context.cached_unit_library.get(u_type, {})
            is_naval = stats.get("naval_unit", False)

        if is_naval and not is_convoy and not queries.can_ships_enter(combat_owner, target_prov, world_state.nation_data):
            # Ships cannot enter hostile/unclaimed land
            order["path"] = []
            continue
        # ---------------------------------

        # Check for existing defenders before moving
        # We look for units belonging to anyone NOT the mover and NOT an ally
        defenders = [u for u in target_prov.get("units", [])
                     if queries.are_at_war(combat_owner, queries.get_unit_combat_owner(u),
                                           world_state.nation_data)]

        if is_naval and not is_convoy:
            can_enter = True # Naval rules already handled above
        elif is_convoy and dest_is_water:
            can_enter = True
        else:
            can_enter = queries.can_land_units_enter(combat_owner, target_prov, world_state.nation_data)

        if can_enter:
            unit["_previous_province_id"] = unit["_current_province_id"]
            unit["_current_province_id"] = target_id
            order["path"].pop(0)

            # Both lane orders are decisions about one tile's fight. Marching
            # somewhere else makes them meaningless at best and misleading at
            # worst, so neither follows the army across the map -- being
            # ignored where it does not apply is not the same as being right.
            # A stale RESERVE in particular used to sit on a unit forever and
            # quietly keep it out of every battle it ever stood in.
            unit.pop("lane_target", None)
            unit.pop("combat_stance", None)

            # --- INSTANT CONVERT FOR CONVOYS UPON LANDING ---
            if is_convoy and not dest_is_water:
                queries.revert_transport(unit, context=context)
                if queries.is_air_unit(unit, context=context):
                    # Aircraft unload at the landing boundary, then must use
                    # flight orders (or a new ground route for missiles).
                    order["path"] = []
            # ------------------------------------------------------------

            # Only conquer if there are NO defenders from an enemy nation
            if not defenders:
                if dest_owner == "Unclaimed" or dest_owner in player_data.get("at_war_with", []):
                    # Prevent capturing water tiles via movement
                    if not queries.is_water_province(target_prov) and not queries.is_air_unit(unit, context=context):
                        capturer = combat_owner
                        # faction core transfer stuff
                        true_owner = queries.get_faction_core_transfer_target(capturer, target_prov, world_state.nation_data)
                        ownership.conquer_province(context, target_prov, true_owner)
        else:
            order["path"] = []

    # Commit the simultaneous arrivals. Enemies who entered the same province
    # fight there next hour.
    for unit in arriving:
        if unit.get("health", 0) <= 0:
            continue
        prov = world_state.id_to_province.get(unit["_current_province_id"])
        if not any(u is unit for u in prov["units"]):
            prov["units"].append(unit)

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

    The EU4-style exiled army, lifted out of process_stranded_units so a deal
    can use it the moment the land changes hands rather than waiting for the
    end of the turn -- see deal_effects. Returns False, leaving the unit where
    it is, if its owner has no ground left to stand on.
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
    return not (stats.get("air_role") or unit.get("naval_unit") or stats.get("naval_unit", False))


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
    (a ceasefire/peace is signed, access is revoked, a faction dissolves) since none of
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
