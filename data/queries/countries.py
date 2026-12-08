"""Which countries exist, who plays them, what a viewer can see of them, their display colors, and per-country summaries."""

import copy
import data.constants as c
import random
from collections import Counter
import unicodedata

from data.state_access import session_for, viewer_context, world_for
from data.queries.diplomacy import get_enemies
from data.queries.factions import are_in_same_faction, get_faction_members
from data import queries


def get_country_display_name(country_id, nation_data, *, use_library=False):
    """Return the player-facing name for a country ID.

    Nation IDs are storage and protocol keys.  UI callers should use this
    helper rather than exposing one directly; the ID is the fallback for a
    country without a name.
    Use the country library for contacts that can refer to an absent country.
    """
    if use_library and (not isinstance(nation_data, dict) or country_id not in nation_data):
        nation_data = queries.get_country_data()
    country = nation_data.get(country_id, {}) if isinstance(nation_data, dict) else {}
    name = country.get("name") if isinstance(country, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else str(country_id)


def country_picker_items(country_ids, nation_data, *, sort_by_name=False):
    """Build (label, ID) picker rows, exposing IDs only to disambiguate names."""
    country_ids = list(country_ids)
    names = [get_country_display_name(country_id, nation_data) for country_id in country_ids]
    counts = Counter(names)
    items = [
        (f"{name} ({country_id})" if counts[name] > 1 else name, country_id)
        for country_id, name in zip(country_ids, names)
    ]
    if sort_by_name:
        def sort_key(item):
            label = unicodedata.normalize("NFKD", item[0].casefold())
            return "".join(char for char in label if not unicodedata.combining(char)), item[1]

        items.sort(key=sort_key)
    return items


def _apply_vision_radius(prov, id_to_province, visible_set, partial_set):
    """Standardizes FOW radius expansion."""
    visible_set.add(prov["id"])
    for n1 in prov.get("neighbors", []):
        visible_set.add(n1)
        n1_prov = id_to_province.get(n1)
        if n1_prov:
            partial_set.update(n1_prov.get("neighbors", []))


def get_visible_provinces(context):
    """Calculates and returns sets of province IDs currently visible and partially visible to the player."""
    world_state = world_for(context)
    session_state = session_for(context)
    player_country = session_state.player_country
    map_data = world_state.map_data
    nation_data = world_state.nation_data
    id_to_province = world_state.id_to_province

    if player_country in ("Spectator", "Editor", "None") or player_country not in nation_data:
        return None, None # Returns None to signify "Full Visibility / Ignore Fog"
        
    vision_nations = set(queries.get_all_friendly_nations(player_country, nation_data))

    visible_set = set()
    partial_set = set()

    friendly_unit_locations = []
    
    for prov in map_data.values():
        owner = prov.get("owner", "")
        
        # In general, owning a tile only makes that specific tile visible
        if owner in vision_nations:
            visible_set.add(prov["id"])
            
        for u in prov.get("units", []):
            if u.get("owner") in vision_nations:
                friendly_unit_locations.append(prov)

    for prov in friendly_unit_locations:
        _apply_vision_radius(prov, id_to_province, visible_set, partial_set)

    # Filter out anything from partial that is already in the closer full visibility group
    partial_set -= visible_set

    return visible_set, partial_set


def fog_of_war_enabled(scenario_settings):
    """Whether this scenario hides what each country cannot see."""
    return queries.scenario_rule(scenario_settings, "fog_of_war")


def viewer_visible_provinces(world, viewer):
    """Province IDs one viewer sees in a world, for hidden-information filters.

    ``world`` is a WorldState or any view with the same map, country, province
    index, and scenario fields. None means fog is off and the viewer sees
    everything. A viewer that is not a playable country, such as a spectator or a
    pseudo-owner record, sees nothing.
    """
    if not fog_of_war_enabled(world.scenario_settings):
        return None
    if viewer not in world.nation_data or viewer in c.UNPLAYABLE_NATIONS:
        return set()
    view = viewer_context(viewer, world.map_data, world.nation_data, world.id_to_province)
    return queries.get_visible_provinces(view)[0]


def get_map_fog_visibility(context):
    """Apply the map's fog setting."""
    session = session_for(context)
    if session.selection_mode or not fog_of_war_enabled(world_for(context).scenario_settings):
        return None, None
    return queries.get_visible_provinces(context)


def is_province_visible(context, prov_id):
    """Standardized check for fog of war visibility."""
    if context and context.visible_provinces is not None:
        return prov_id in context.visible_provinces
    return True


def get_neighboring_nations(nation, map_data, id_to_province):
    """Scans the map and returns a set of all nations bordering the specified nation."""
    neighbors = set()
    for prov in map_data.values():
        if prov.get("owner") == nation:
            for n_id in prov.get("neighbors", []):
                n_prov = id_to_province.get(n_id)
                if n_prov and n_prov.get("owner") not in c.UNPLAYABLE_NATIONS and n_prov.get("owner") != nation:
                    neighbors.add(n_prov.get("owner"))
    return neighbors


def can_use_spectator_country_actions(context):
    """Permit immediate country changes only during local spectator planning."""
    session_state = session_for(context)
    return (session_state.player_country == "Spectator"
            and not (session_state.selection_mode or session_state.is_saving))


def get_living_nations(map_data):
    """Scans the map and returns a set of all nations that currently own at least one province."""
    active_nations = set()
    for prov in map_data.values():
        owner = prov.get("owner")
        if owner and owner not in c.UNPLAYABLE_NATIONS:
            active_nations.add(owner)
    return active_nations


def playable_start_countries(map_data, nation_data):
    """Return the sorted countries that a new game can start as.

    As on the map's country selection, a country must own territory and be playable.
    """
    return sorted(country for country in get_living_nations(map_data)
                  if isinstance(nation_data.get(country), dict) and nation_data[country].get("is_playable"))


INTERESTING_COUNTRY_RANKS = ("major", "minor")


def ordered_interesting_countries(entries):
    """List majors before minors and keep the scenario order within each rank."""
    return [entry for rank in INTERESTING_COUNTRY_RANKS for entry in entries if entry["rank"] == rank]


def playable_interesting_countries(entries, map_data, nation_data):
    """Return the scenario recommendations available at game start."""
    if not entries:
        return []
    playable = set(playable_start_countries(map_data, nation_data))
    return ordered_interesting_countries([entry for entry in entries if entry["country"] in playable])


def is_government_in_exile(nation, map_data, nation_data):
    """Whether a faction member has lost its territory but still exists politically.

    Exile is deliberately derived instead of saved.  A faction member becomes a
    government in exile the moment its last province changes hands and ceases
    to be one immediately when an allied capture restores a province.  Keeping
    no duplicate flag avoids a stale ``in_exile`` value after either event.
    """
    return (nation not in c.UNPLAYABLE_NATIONS
            and bool(queries.get_country_faction(nation, nation_data))
            and nation not in queries.get_living_nations(map_data))


def get_politically_active_nations(map_data, nation_data):
    """Returns territorial nations plus faction-backed governments in exile.

    Territorial ownership still controls economy, production, and ordinary AI
    activity.  This broader set is only for state that an exiled government
    continues to own: its faction membership, wars, diplomacy, and units.
    """
    active_nations = queries.get_living_nations(map_data)
    active_nations.update(
        nation for nation, data in nation_data.items()
        if isinstance(data, dict)
        and nation not in c.UNPLAYABLE_NATIONS
        and queries.get_country_faction(nation, nation_data))
    return active_nations


def cleanup_ghost_wars(nation_data, active_nations):
    """Wipes wars for defunct nations while retaining faction governments in exile."""
    for nation, data in nation_data.items():
        if "at_war_with" in data:
            if nation not in active_nations:
                data["at_war_with"] = []
            else:
                data["at_war_with"] = [enemy for enemy in data["at_war_with"] if enemy in active_nations]


def is_occupying_all_cores(nation, target_nation, map_data):
    """Returns True if 'nation' occupies ALL cores of 'target_nation'."""
    has_cores = False
    for prov in map_data.values():
        if target_nation in prov.get("cores", []):
            has_cores = True
            if prov.get("owner") != nation:
                return False
    return has_cores


def is_occupying_tiles(nation, tile_ids_str, id_to_province):
    """Returns True if 'nation' occupies all of the specified tile IDs."""
    if not tile_ids_str: return False
    t_ids = [tid.strip() for tid in str(tile_ids_str).split(",") if tid.strip()]
    if not t_ids: return False
    
    for tid in t_ids:
        try:
            prov_id = int(tid)
        except ValueError:
            continue
        prov = id_to_province.get(prov_id)
        if not prov or prov.get("owner") != nation:
            return False
    return True


def is_playable(nation, nation_data):
    """Safely checks if a nation exists and is a playable entity."""
    if nation in c.UNPLAYABLE_NATIONS:
        return False
    return nation_data.get(nation, {}).get("is_playable", False)


def get_national_modifier(country, stat):
    """Sum an active national modifier stat across all modifiers on a country."""
    if not isinstance(country, dict):
        return 0.0
    total = 0.0
    for entry in country.get("modifiers", {}).values():
        if isinstance(entry, dict):
            total += float(entry.get("stats", {}).get(stat, 0.0))
    return total


def get_political_power_income(country):
    """Daily political power breakdown for one country."""
    if not isinstance(country, dict):
        return {"base": 0.0, "focus": 0.0, "modifiers": 0.0, "total": 0.0}
    base = c.BASE_POLITICAL_POWER_PER_DAY
    progress = country.get("focus_progress", {})
    has_focus = bool(progress.get("active") or progress.get("queued"))
    focus = -c.FOCUS_POLITICAL_POWER_COST_PER_DAY if has_focus else 0.0
    modifiers = get_national_modifier(country, "pp_gain")
    return {
        "base": base,
        "focus": focus,
        "modifiers": modifiers,
        "total": base + focus + modifiers,
    }


def get_active_ai_nations(context, *, randomize=True):
    """Returns a list of all playable, active AI nations (excluding the human player)."""
    world_state = world_for(context)
    session_state = session_for(context)
    ai_nations = []

    human_player = session_state.human_country

    # Cross-reference with nations that actually own territory
    living_nations = queries.get_living_nations(world_state.map_data)

    for name, data in world_state.nation_data.items():
        if name in living_nations and name != human_player and name not in c.UNPLAYABLE_NATIONS and data.get("is_playable"):
            ai_nations.append(name)
            
    # Randomize the order the AI processes countries
    if randomize:
        random.shuffle(ai_nations)
    
    return ai_nations


#: What a nation with no color of its own is drawn in.
DEFAULT_NATION_COLOR = (150, 150, 150)


def effective_nation_color(country, nation_data, default=DEFAULT_NATION_COLOR):
    """Return the display color for `country`, following integrated puppets to their overlord."""
    visited = set()
    current = country
    while current and current not in visited:
        visited.add(current)
        record = nation_data.get(current) if isinstance(nation_data, dict) else None
        if not isinstance(record, dict):
            break
        master = record.get("master", "")
        if (master and master in nation_data
                and record.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED):
            current = master
            continue
        return tuple(record.get("color", default))
    record = nation_data.get(country) if isinstance(nation_data, dict) else None
    if isinstance(record, dict):
        return tuple(record.get("color", default))
    return default


def nation_colors_from(nation_data):
    """{Name: (R, G, B)} for Pygame rendering, from an in-memory nation table.

    The fallback matters: utility entities (Ocean, Lakes, GLOBAL_EVENTS) carry
    no color, and indexing straight into them used to raise.
    """
    return {name: effective_nation_color(name, nation_data)
            for name in nation_data}


def sync_nation_colors(context):
    """Recompute live display colors from world nation_data when present."""
    nation_data = getattr(getattr(context, "world", None), "nation_data", None)
    if isinstance(nation_data, dict):
        context.nation_colors = nation_colors_from(nation_data)


def get_nation_colors():
    """The same mapping, for the countries as they ship on disk."""
    return nation_colors_from(queries.get_country_data())


# --- Per-country summaries and shared-economy views ---

def shares_country_economy(viewer, country_id, nation_data):
    """Share economics with the same country, faction members, and direct subjects or masters."""
    if (viewer not in nation_data or country_id not in nation_data
            or viewer in c.UNPLAYABLE_NATIONS or country_id in c.UNPLAYABLE_NATIONS):
        return False
    return (viewer == country_id or are_in_same_faction(viewer, country_id, nation_data)
            or nation_data[country_id].get("master") == viewer
            or nation_data[viewer].get("master") == country_id)


def _country_economy_summary(country, projections):
    return {
        "available": True,
        "industry": projections["industry"],
        "resources": [{"resource": "manpower", "stockpile": country.get("manpower", 0),
                       "income": projections["manpower"]["total"]}],
    }


def can_view_country_economy(context, country_id):
    """Permit shared economics and unrestricted local inspection."""
    world_state = world_for(context)
    session_state = session_for(context)
    viewer = session_state.player_country
    if shares_country_economy(viewer, country_id, world_state.nation_data):
        return True
    if viewer in ("Spectator", "Editor"):
        return True
    return not queries.fog_of_war_enabled(world_state.scenario_settings)


def can_view_complete_army(context, country_id):
    """Allow private military information to the owner and unrestricted local viewers."""
    session = session_for(context)
    viewer = session.player_country
    if viewer in ("Spectator", "Editor"):
        return True
    return country_id == viewer


def get_country_summary(context, country_id):
    """Build a read-only country summary from information available to its viewer.

    Foreign military totals count visible units.
    Economy figures use the existing projections only when private information is available.
    Call this when opening the summary, never during frame rendering.
    """
    world_state = world_for(context)
    session_state = session_for(context)
    from map_logic.system32 import combat_rules

    nation_data = world_state.nation_data
    if country_id not in nation_data or country_id in c.UNPLAYABLE_NATIONS:
        raise ValueError("Choose a country to view its summary.")
    country = nation_data[country_id]
    viewer = session_state.player_country
    complete_army = can_view_complete_army(context, country_id)
    fog = queries.fog_of_war_enabled(world_state.scenario_settings)
    units = []
    for province in world_state.map_data.values():
        if (not complete_army and fog
                and not queries.is_province_visible(context, province["id"])):
            continue
        visible_units = province.get("units", [])
        if not complete_army:
            visible_units = queries.filter_visible_units(visible_units, viewer, province, nation_data)
        units.extend(unit for unit in visible_units if unit.get("owner") == country_id)

    economy_available = can_view_country_economy(context, country_id)
    economy = {"available": False, "resources": []}
    if economy_available:
        # Economy queries can initialize missing siphon rates. Inspection must
        # not initialize or change any saved country state.
        projections = queries.get_economy_projections(
            country_id, world_state.map_data, copy.deepcopy(nation_data), context=context)
        economy = _country_economy_summary(country, projections)

    faction = queries.get_country_faction(country_id, nation_data)
    return {
        "country_id": country_id, "name": get_country_display_name(country_id, nation_data),
        "military": {
            "complete": complete_army, "unit_count": len(units),
            "damage_output": combat_rules.volley(units, nation_data=nation_data),
        },
        "diplomacy": {"faction": faction,
                      "faction_leader": queries.get_faction_leader(faction, nation_data) if faction else None,
                      "faction_members": get_faction_members(faction, nation_data) if faction else [],
                      "master": country.get("master", ""),
                      "puppets": list(country.get("puppets", [])),
                      "enemies": get_enemies(country_id, nation_data)},
        "economy": economy,
    }
