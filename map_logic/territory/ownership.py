
# Faction actions use territory retirement. Import faction mutations locally to avoid that reciprocal dependency.

from data.state_access import world_for, session_for
from ui.rendering import map_utils, refresh_map

from data import queries
from map_logic.diplomacy import faction_records
from map_logic.system32 import fronts


def conquest_owner(context, province, new_owner):
    """Apply the integrated-subject rule to an incoming conquest owner."""
    nations = world_for(context).nation_data
    if new_owner not in nations:
        return new_owner
    return queries.resolve_integrated_puppet_owner(province, new_owner, nations)


def conquer_province(context, province, new_owner, *, refresh_visuals=True, check_landless=True,
                     apply_capture_rules=True):
    """Apply ownership. Batch callers can defer visuals and retirement.

    Spectator country removal can bypass capture rerouting.
    """
    world_state = world_for(context)
    session_state = session_for(context)
    if province:
        if apply_capture_rules:
            new_owner = conquest_owner(context, province, new_owner)
        old_owner = province.get("owner", "Unclaimed")

        # 1. Logic Update
        if new_owner != old_owner:
            # Capture rules read the owner the hour began with
            # (day_processor._resolve_hour), noted here on the first change.
            province.setdefault("_hour_start_owner", old_owner)
            world_state.owner_changes.append(province)
        province["owner"] = new_owner
        if old_owner != new_owner:
            queries.forget_living_nations()
            if world_state.front_owner_changes is None:
                fronts.update_ownership(world_state, {province["id"]: old_owner})
                if context.presentation_enabled and not session_state.world_busy:
                    context._front_lines_cache = None
            else:
                world_state.front_owner_changes.setdefault(province["id"], old_owner)
        
        # 2. Visual Update
        # A day's background thread repaints the layers once it is done instead
        # (clock); painting a surface the screen is drawing breaks the blit.
        if refresh_visuals and context.presentation_enabled and not session_state.world_busy:
            new_color = list(queries.effective_nation_color(
                new_owner, world_state.nation_data, (255, 255, 255))) # Fallback to white if unclaimed
            
            new_color = map_utils.avoid_chroma(new_color)
            
            refresh_map.mark_map_surface_dirty(context, "political_map", province["map_color"])
            map_utils.update_single_province_surface(
                context.political_map, 
                context.id_map, 
                province["map_color"], 
                new_color
            )
            
            # 3. Sync the active view
            if context.map_mode == "POLITICAL":
                context.active_map = context.political_map
                
        # 4. UPDATE COUNTRY CENTER FOR TEXT RENDERING
        # Flag this for an update later rather than doing the heavy math instantly
        context.centers_need_update = True

        # --- A nation that just lost its last province leaves the world stage ---
        if check_landless and old_owner != new_owner and old_owner in world_state.nation_data:
            landless = not any(p.get("owner") == old_owner
                               for p in world_state.map_data.values())
            if landless:
                retire_landless_nation(context, old_owner, annexer=new_owner)


def transfer_scenario_province(context, province, recipient, *, settlement=False, expected_owner=None,
                               required_controller=None, refresh_visuals=True):
    """Apply a scripted capture or an exact transfer with an optional owner check."""
    if not province:
        return "Province is unavailable."
    if required_controller is not None and province.get("owner") != required_controller:
        return "This country does not control the province."
    settlement = settlement or expected_owner is not None
    if settlement:
        if queries.is_water_province(province):
            return "Province is unavailable."
        owner = province.get("owner")
        if owner == recipient:
            return "Province is already owned by this country."
        if expected_owner is not None and owner != expected_owner:
            return "Province has changed owners."
    conquer_province(context, province, recipient, apply_capture_rules=not settlement, refresh_visuals=refresh_visuals)
    if settlement:
        province["_hour_start_owner"] = recipient
    return ""


def retire_exhausted_factions(context):
    """Retire every member of a faction that no longer has any territory.

    The faction action clears shared membership and border history; routing the
    former members back through ``retire_landless_nation`` then applies the
    ordinary per-nation cleanup consistently, whether collapse happened after
    a capture or was discovered while loading a save.
    """
    world_state = world_for(context)
    from map_logic.diplomacy.faction_actions import disband_exhausted_factions

    dissolved = disband_exhausted_factions(
        world_state.map_data, world_state.nation_data)
    for _faction, members in dissolved:
        for member in members:
            if member in world_state.nation_data:
                retire_landless_nation(context, member, annexer=_largest_core_holder(world_state, member))
    return dissolved


def _largest_core_holder(world_state, nation):
    """The country holding most of nation's cores: who annexed a faction member
    that had been in exile since its land was taken. None when nobody does."""
    held = {}
    for province in world_state.map_data.values():
        owner = province.get("owner")
        if nation in province.get("cores", ()) and owner in world_state.nation_data and owner != nation:
            held[owner] = held.get(owner, 0) + 1
    return max(sorted(held), key=held.get) if held else None


def retire_landless_nation(context, nation, *, force=False, annexer=None):
    """Retires a landless nation unless its faction sustains it in exile.

    force=True permits spectator annexation to end a faction-backed exile.
    annexer, the country that took its last land, is announced as annexing it
    (actions.announce_annexation).

    Two jobs used to be one, behind a gate that only opened for a puppet the
    player had created. Everything else -- an
    ordinary conquest, or annexing a puppet the scenario shipped with -- left a
    landless nation sitting on its faction's roster forever: saves/Tannu Tuva
    Gone but not forgotten had three of them, only one of which was a puppet.

    A faction member is the exception: it remains as a government in exile.
    Faction membership is the canonical backing for that status, so it retains
    its wars, diplomacy, pre-war border record, and units until it regains
    territory.  Only the harder half -- erasing cores and the nation itself --
    stays behind the original gate for non-faction countries. That is the
    distinction the two kinds of integrated puppet are meant to have: one the
    scenario authored keeps its cores when you annex it, one you created and
    re-annexed does not.
    """
    world_state = world_for(context)
    data = world_state.nation_data.get(nation)
    if data is None:
        return

    # A faction can restore territory to its original member through the
    # normal faction-core transfer rule. Do not dissolve the very
    # membership and historical border record that make that possible --
    # unless every member is already landless. In that case there is no
    # possible restorer, so retire the whole exhausted roster now instead
    # of allowing a dead bloc to remain at war indefinitely.
    if queries.get_country_faction(nation, world_state.nation_data) and not force:
        retire_exhausted_factions(context)
        # Either the roster was exhausted and this nation has already been
        # retired by the helper, or another member still owns land and it
        # remains a valid government in exile.
        return

    # Nobody is still allied with, at war with, or in a bloc with a nation
    # that no longer holds any ground.
    from map_logic.diplomacy import war_actions
    from map_logic.diplomacy.faction_actions import leave_faction, promote_new_leader
    fac = queries.get_country_faction(nation, world_state.nation_data)
    was_leader = queries.is_faction_leader(nation, world_state.nation_data)
    if fac:
        leave_faction(world_state.nation_data, nation)
        # A faction is spoken for by its leader, so one that loses its leader
        # gets a new one at once.
        if was_leader:
            promote_new_leader(world_state.nation_data, fac)

    master = data.get("master", "")
    if master and master in world_state.nation_data:
        if nation in world_state.nation_data[master].get("puppets", []):
            world_state.nation_data[master]["puppets"].remove(nation)

    for n_id, n_data in list(world_state.nation_data.items()):
        if not isinstance(n_data, dict) or n_id == nation:
            continue
        war_actions.sever_military_access(world_state.nation_data, nation, n_id)
        if nation in n_data.get("at_war_with", []):
            n_data["at_war_with"].remove(nation)
        if nation in n_data.get("truces", {}):
            del n_data["truces"][nation]

    borders = faction_records.pre_war_map(world_state.nation_data, fac)
    if borders is not None:
        borders.pop(nation, None)

    if annexer is not None:
        # actions imports this module.
        from map_logic.diplomacy import actions
        actions.announce_annexation(context, nation, annexer)

def get_mixed_core_color(cores, nation_data):
    """Helper function to average the colors of all cores on a tile."""
    nations_dict = queries.nation_colors_from(nation_data)
    if not cores:
        return (255, 255, 255)
    if len(cores) == 1:
        return map_utils.avoid_chroma(nations_dict.get(cores[0], (255, 255, 255)))
        
    r = g = b = valid = 0
    for core in cores:
        col = nations_dict.get(core)
        if col:
            r += col[0]; g += col[1]; b += col[2]
            valid += 1
            
    color = (r // valid, g // valid, b // valid) if valid > 0 else (255, 255, 255)
    return map_utils.avoid_chroma(color)

def refresh_core_tint(context, province, cores=None):
    """Repaints one tile on the cores overlay after its core list changed.

    Four callers -- add, remove, clear, and wiping a dead nation's cores -- each
    carried this same three-line ritual, including the "don't repaint while the
    AI is moving" guard that keeps the overlay from flickering mid-day.
    Pass cores=None to paint the blank tile the eraser leaves behind.
    """
    session_state = session_for(context)
    if not context.presentation_enabled or session_state.world_busy:
        return
    if context.cores_map is context.id_map:
        # The overlay has yet to be rendered. Its first build will read all cores.
        return
    color = get_mixed_core_color(cores, world_for(context).nation_data) if cores is not None else (255, 255, 255)
    refresh_map.mark_map_surface_dirty(context, "cores_map", province["map_color"])
    map_utils.update_single_province_surface(
        context.cores_map, context.id_map, province["map_color"], color)
    if context.map_mode == "CORES":
        context.active_map = context.cores_map


def add_core(context, province, nation, *, refresh_visuals=True, primary=True):
    if province and nation:
        cores = province.setdefault("cores", [])
        if nation not in cores:
            if primary:
                cores.insert(0, nation)
            else:
                cores.append(nation)
            # The core labels follow each province's first core.
            context.centers_need_update = True
        
        if refresh_visuals:
            refresh_core_tint(context, province, cores)


def grant_state_core(context, country, state, must_control=True):
    """Core the state's land. When required, the country must hold the city."""
    city = queries.get_state_city(context, state)
    if city is None:
        return "State is unavailable."
    if must_control and city.get("owner") != country:
        return "This country does not hold the state's city."
    missing = queries.get_uncored_state_provinces(context, country, state)
    if not missing:
        return "The state is already a core."
    for province in missing:
        add_core(context, province, country, primary=False)
    return ""

