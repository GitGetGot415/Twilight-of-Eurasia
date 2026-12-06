"""Puppet-hierarchy mutations: assigning, releasing, annexing, and cascading
diplomatic state (wars, peace, factions) down a master's puppet tree.

Works alongside war_actions.py and faction_actions.py. These modules import
each other where the concerns interact.
"""

# Faction actions call subject actions. Keep imports of faction mutations local to avoid that reciprocal dependency.

from data.state_access import world_for
from map_logic.territory import ownership
from data import queries
from map_logic.diplomacy.war_actions import sever_military_access, link_war, remove_enemy, finalize_neutral
import data.constants as c

from map_logic.territory.ownership import retire_landless_nation
from map_logic.diplomacy import faction_records


# --- RECURSIVE PUPPET HELPERS ---
def break_puppet_link(nation_data, master, puppet):
    if puppet in nation_data.get(master, {}).get("puppets", []):
        nation_data[master]["puppets"].remove(puppet)
    if puppet in nation_data:
        nation_data[puppet]["master"] = ""
        nation_data[puppet]["puppet_type"] = ""

def apply_to_puppets_recursively(master, nation_data, action_func):
    """Apply a diplomatic state down a puppet tree, visiting each country once.

    The editor and old saves can contain malformed cycles. An iterative walk
    prevents both repeated visits and recursion-depth crashes on long trees.
    """
    visited = {master}
    pending = list(reversed(nation_data.get(master, {}).get("puppets", [])))
    while pending:
        puppet = pending.pop()
        if puppet in visited:
            continue
        visited.add(puppet)
        action_func(puppet)
        children = nation_data.get(puppet, {}).get("puppets", [])
        pending.extend(reversed(children))


def would_create_puppet_cycle(master, puppet, nation_data):
    """Return whether assigning ``puppet`` beneath ``master`` creates a cycle."""
    if master == puppet:
        return True

    # Check the child links used by hierarchy propagation. The visited set
    # also makes this safe when the existing hierarchy is already malformed.
    visited = set()
    pending = [puppet]
    while pending:
        country = pending.pop()
        if country == master:
            return True
        if country in visited:
            continue
        visited.add(country)
        pending.extend(nation_data.get(country, {}).get("puppets", []))
    return False

def pull_master_into_war(puppet, target, map_data, nation_data):
    master = nation_data.get(puppet, {}).get("master", "")
    if master and master != target:
        if queries.are_in_same_faction(master, target, nation_data):
            return

        link_war(nation_data, master, target)

        # Recursively pull the master's OTHER puppets into the war too!
        pull_puppets_into_war(master, target, map_data, nation_data)


def assign_puppet(map_data, nation_data, master, puppet, puppet_type=c.PUPPET_TYPE_AUTONOMOUS):
    if would_create_puppet_cycle(master, puppet, nation_data):
        return False

    p_data = nation_data.get(puppet, {})
    m_data = nation_data.get(master, {})

    # Remove from old master if exists so they don't have dual loyalties
    old_master = p_data.get("master", "")
    if old_master and old_master in nation_data:
        if puppet in nation_data[old_master].get("puppets", []):
            nation_data[old_master]["puppets"].remove(puppet)

    p_data["master"] = master
    p_data["puppet_type"] = puppet_type

    if puppet_type == c.PUPPET_TYPE_INTEGRATED:
        if "spawned_territories" not in p_data:
            p_data["spawned_territories"] = []
            for prov in map_data.values():
                if prov.get("owner") == puppet:
                    p_data["spawned_territories"].append(prov["id"])

    if puppet not in m_data.get("puppets", []):
        m_data.setdefault("puppets", []).append(puppet)

    # Transfer leadership if puppet was a leader
    if queries.is_faction_leader(puppet, nation_data):
        fac = queries.get_country_faction(puppet, nation_data)
        queries.set_faction_leadership(nation_data, puppet, False)
        if fac:
            queries.set_country_faction(nation_data, master, fac)
            queries.set_faction_leadership(nation_data, master, True)

    # Auto-pull puppet into master's faction
    master_fac = queries.get_country_faction(master, nation_data)
    if master_fac:
        pull_puppets_into_faction(master, master_fac, map_data, nation_data)

    # Auto-pull puppet into master's wars
    for enemy in m_data.get("at_war_with", []):
        pull_puppets_into_war(master, enemy, map_data, nation_data)

    # Force peace between them if they were at war
    if queries.are_at_war(master, puppet, nation_data) or queries.are_at_war(puppet, master, nation_data):
        finalize_neutral(nation_data, master, puppet)

    # Puppet and master already have free passage, so any grant or request is moot.
    sever_military_access(nation_data, master, puppet)
    return True

def pull_puppets_into_war(master, target, map_data, nation_data):
    def _add_war(p):
        if queries.are_in_same_faction(p, target, nation_data):
            return
        link_war(nation_data, p, target)
    apply_to_puppets_recursively(master, nation_data, _add_war)

def pull_puppets_into_peace(master, target, nation_data):
    """A master's peace settles its puppets' half of the same war.

    The truce is written both ways, like the war it replaces. Writing it only on
    the puppet's side left the other party with no record of a peace it had just
    agreed to, so anything that reads a truce to decide whether a war may start
    -- a call to arms, an AI declaration -- saw nothing standing in its way.
    """
    def _remove_war(p):
        remove_enemy(nation_data, p, target)
        remove_enemy(nation_data, target, p)
        for country, other in ((p, target), (target, p)):
            truces = nation_data.setdefault(country, {}).setdefault("truces", {})
            if queries.world_truce_turns(nation_data) > 0:
                truces[other] = queries.world_truce_turns(nation_data)
            else:
                truces.pop(other, None)
    apply_to_puppets_recursively(master, nation_data, _remove_war)

def pull_puppets_into_faction(master, fac, map_data, nation_data):
    from map_logic.diplomacy.faction_actions import settle_with_faction

    def _set_fac(p):
        queries.set_country_faction(nation_data, p, fac)
        queries.set_faction_leadership(nation_data, p, False)
        settle_with_faction(nation_data, p, fac)

    apply_to_puppets_recursively(master, nation_data, _set_fac)

def pull_puppets_out_of_faction(master, nation_data):
    def _clear_fac(p):
        queries.set_country_faction(nation_data, p, "")
        queries.set_faction_leadership(nation_data, p, False)
    apply_to_puppets_recursively(master, nation_data, _clear_fac)

def finalize_annexation(map_data, nation_data, master, puppet, context, *, force=False):
    if force and (not queries.can_use_spectator_country_actions(context)
                  or master == puppet or not queries.is_playable(master, nation_data)
                  or not queries.is_playable(puppet, nation_data)):
        return False
    puppets_to_transfer = nation_data.get(puppet, {}).get("puppets", []).copy()
    for child in puppets_to_transfer:
        p_type = nation_data.get(child, {}).get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)
        assign_puppet(map_data, nation_data, master, child, p_type)

    # Transfer all territory and units
    for prov in map_data.values():
        if prov.get("owner") == puppet:
            ownership.conquer_province(
                context, prov, master, refresh_visuals=not force,
                check_landless=not force, apply_capture_rules=not force)
        for unit in prov.get("units", []):
            if unit.get("owner") == puppet:
                queries.set_unit_owner(unit, master, context=context)

    # Every province above went through conquer_province, which retires the
    # loser once its last one changes hands -- but a puppet that already held
    # nothing never enters that loop, and used to stay on its faction's roster
    # for the rest of the game.
    retire_landless_nation(context, puppet, force=force)

    break_puppet_link(nation_data, master, puppet)



def _references_country(value, country):
    """Check structured orders and diplomacy for a country ID."""
    if isinstance(value, dict):
        return country in value or any(_references_country(item, country) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_references_country(item, country) for item in value)
    return value == country


def _clear_country_relationships(nation_data, country):
    """Remove live relations and requests. Preserve historical world events."""
    list_fields = ("at_war_with", "puppets", "guarantees", "military_access", "peace_conferences")
    table_fields = ("relations", "wargoals", "temp_modifiers", "truces", "war_durations")
    queue_fields = ("inbox", "requests")
    for country_id, record in nation_data.items():
        if country_id in ("GLOBAL_EVENTS", "FACTION_WAR_MAPS", "WAR_PRE_MAPS"):
            continue
        if record.get("master") == country:
            record["master"] = ""
            record["puppet_type"] = ""
        for field in list_fields + queue_fields:
            if field in record:
                record[field] = [item for item in record[field] if not _references_country(item, country)]
        for field in table_fields:
            if field in record:
                table = record[field]
                for key, value in list(table.items()):
                    if key == country or _references_country(value, country):
                        del table[key]
    faction_records.set_pre_war_map(nation_data, country, None)
    individual_maps = nation_data.get("WAR_PRE_MAPS", {})
    individual_maps.pop(country, None)
    for maps in (faction_records.pre_war_maps(nation_data), individual_maps):
        for borders in maps.values():
            # Older shared records can also contain ordinary country defaults.
            if not isinstance(borders, dict):
                continue
            for province_id, owner in list(borders.items()):
                if owner == country:
                    del borders[province_id]


def finalize_spectator_country_removal(context, country, annexer=None):
    """Annex a country immediately, or delete its live state and preserve history."""
    world_state = world_for(context)
    nation_data, map_data = world_state.nation_data, world_state.map_data
    if (not queries.can_use_spectator_country_actions(context)
            or not queries.is_playable(country, nation_data)):
        return False
    if annexer is not None and (annexer == country or not queries.is_playable(annexer, nation_data)
                               or annexer not in queries.get_living_nations(map_data)):
        return False
    from map_logic.diplomacy import faction_actions
    if annexer is not None:
        # A subject can annex its own ancestor without creating a puppet cycle.
        if would_create_puppet_cycle(annexer, country, nation_data):
            break_puppet_link(nation_data, nation_data[annexer].get("master", ""), annexer)
        if nation_data[annexer].get("puppet_type") == c.PUPPET_TYPE_INTEGRATED:
            spawned = nation_data[annexer].setdefault("spawned_territories", [])
            spawned.extend(p["id"] for p in map_data.values()
                           if p.get("owner") == country and p["id"] not in spawned)
        finalize_annexation(map_data, nation_data, annexer, country, context, force=True)
    else:
        for province in map_data.values():
            if province.get("owner") == country:
                ownership.conquer_province(
                    context, province, "Unclaimed", refresh_visuals=False,
                    check_landless=False, apply_capture_rules=False)
                province["orders"] = []
            province["cores"] = [core for core in province.get("cores", []) if core != country]
        faction = faction_actions.leave_faction(nation_data, country)
        del nation_data[country]
        # The loader must not restore a deleted catalog country from its template.
        deleted = nation_data.setdefault("GLOBAL_EVENTS", {"is_playable": False}).setdefault("deleted_countries", [])
        if country not in deleted:
            deleted.append(country)
        faction_actions.promote_new_leader(nation_data, faction)
        if hasattr(context, "nation_colors"):
            context.nation_colors.pop(country, None)
    for province in map_data.values():
        survivors = []
        for unit in province.get("units", []):
            if unit.get("owner") == country:
                if annexer is None:
                    continue
                queries.set_unit_owner(unit, annexer, context=context)
            survivors.append(unit)
        province["units"] = survivors
        if "orders" in province:
            province["orders"] = [entry for entry in province["orders"]
                                  if not _references_country(entry, country)]
    _clear_country_relationships(nation_data, country)
    if country in nation_data:
        data = nation_data[country]
        queries.set_country_faction(nation_data, country, "")
        data.update(master="", puppet_type="", puppets=[], faction="", is_faction_leader=False,
                    at_war_with=[], wargoals={}, scripted_events=[], armies=[])
    queries.normalize_armies(nation_data, map_data)
    context.centers_need_update = True
    return True

def finalize_release(map_data, nation_data, master, puppet, context):
    break_puppet_link(nation_data, master, puppet)


def finalize_take_puppets(map_data, nation_data, master, target_puppet):
    puppets_to_take = nation_data.get(target_puppet, {}).get("puppets", []).copy()
    for p in puppets_to_take:
        p_type = nation_data.get(p, {}).get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)
        assign_puppet(map_data, nation_data, master, p, p_type)
