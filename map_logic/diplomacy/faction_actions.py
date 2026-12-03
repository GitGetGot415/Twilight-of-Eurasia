"""Faction mutations: creating, joining, leaving, kicking and disbanding.

Works alongside war_actions.py and puppet_actions.py. These modules import
each other where the concerns interact.
"""
from data import queries
from map_logic.diplomacy.war_actions import sever_military_access, finalize_neutral
import data.constants as c

from map_logic.diplomacy import faction_records, guarantees
from map_logic.diplomacy.puppet_actions import pull_puppets_out_of_faction, pull_puppets_into_faction


def rename_faction(nation_data, leader, old_name, new_name):
    """Rename a faction while retaining its identity, membership, and war bookkeeping.

    World records own the data. Country fields remain compatibility projections.
    Only the current leader can rename it. Existing faction names are rejected."""
    if not isinstance(old_name, str) or not isinstance(new_name, str):
        return False

    new_name = new_name.strip()
    if (not old_name or not new_name or len(new_name) > c.FACTION_NAME_MAX_LENGTH or old_name == new_name
            or queries.get_country_faction(leader, nation_data) != old_name
            or not queries.is_faction_leader(leader, nation_data)):
        return False

    # A rename must not be allowed to turn into an unannounced merger.  This
    # also protects the separate pre-war snapshots belonging to both blocs.
    if queries.get_faction_members(new_name, nation_data):
        return False

    members = queries.get_faction_members(old_name, nation_data)
    if not members:
        return False

    record = faction_records.find(nation_data, old_name)
    if record is not None:
        record["name"] = new_name
        faction_records.project(nation_data)
    else:
        for member in members:
            queries.set_country_faction(nation_data, member, new_name)
        borders = faction_records.pre_war_map(nation_data, old_name)
        if borders is not None:
            faction_records.set_pre_war_map(nation_data, old_name, None)
            faction_records.set_pre_war_map(nation_data, new_name, borders)

    return True


def rename_generic_faction_for_leader(nation_data, leader, faction):
    """Rename a generic country-named pact after its new leader.

    Factions created by the game use ``The <country name> Pact``.  Preserve
    custom names on leadership changes, and use :func:`rename_faction` so the
    roster and any pre-war map snapshot move together.
    """
    if (not isinstance(faction, str) or not faction.startswith("The ")
            or not faction.endswith(" Pact") or not faction[4:-5].strip()):
        return False

    leader_data = nation_data.get(leader, {})
    leader_name = leader_data.get("name", leader)
    return rename_faction(nation_data, leader, faction, f"The {leader_name} Pact")


def settle_with_faction(nation_data, joiner, fac):
    """Makes peace with everyone already in `fac` and drops passage rights.

    A faction cannot contain two nations at war with each other, so joining one
    ends any such war. Written out twice: once for a nation joining directly,
    once for its puppets being pulled in behind it.

    The truce finalize_neutral writes is then taken back off, which it is not
    anywhere else. A truce is a promise not to fight for twelve turns, and
    between two nations who are now in the same faction that promise is both
    redundant -- they cannot declare war on each other at all -- and misleading:
    it left allies listed as holding non-aggression pacts against each other,
    and outlived the alliance if either of them later walked out.
    """
    for member in queries.get_faction_members(fac, nation_data):
        if member == joiner:
            continue
        if queries.are_at_war(joiner, member, nation_data) or queries.are_at_war(member, joiner, nation_data):
            finalize_neutral(nation_data, joiner, member)
            for side, other in ((joiner, member), (member, joiner)):
                nation_data.get(side, {}).get("truces", {}).pop(other, None)
        sever_military_access(nation_data, joiner, member)


def leave_faction(nation_data, leaver):
    """Strips a nation's faction membership and takes its puppets with it.

    Callers handle the reason for departure, including any restriction on return
    and which countries resent the departure.
    """

    fac = queries.get_country_faction(leaver, nation_data)
    if fac:
        _keep_own_pre_war_borders(nation_data, leaver, fac)
        queries.remove_member_from_pre_war_map(leaver, fac, nation_data)

    queries.set_country_faction(nation_data, leaver, "")
    queries.set_faction_leadership(nation_data, leaver, False)
    pull_puppets_out_of_faction(leaver, nation_data)
    return fac


def promote_new_leader(nation_data, faction):
    """A faction that has lost its leader is led by the member with the most
    provinces left, so there is still someone to speak for it."""
    members = [member for member in queries.get_faction_members(faction, nation_data)
               if queries.can_choose_own_faction(member, nation_data)]
    if not members or any(queries.is_faction_leader(member, nation_data) for member in members):
        return
    world = queries.world_for(nation_data)
    size = {member: 0 for member in members}
    for province in world.map_data.values():
        if province.get("owner") in size:
            size[province["owner"]] += 1
    queries.set_faction_leadership(nation_data, max(sorted(members), key=size.get), True)


def _keep_own_pre_war_borders(nation_data, leaver, fac):
    """Carries a departing member's pre-war borders out of the faction with it.

    A faction's snapshot is the only record of where its members' borders were
    when the war started, and walking out used to delete this nation's share of
    it outright. That was harmless while the snapshot only fed a map mode. It is
    not now: peace hands unnamed occupied land back to its pre-war owner, and
    with no record left the fallback is the first core on the tile -- so a nation
    that bought its way out of a bloc war with a separate peace, which is exactly
    the manoeuvre that ends with somebody leaving a faction, would have its
    borders reconstructed from guesswork at the moment it mattered most.
    """
    snapshot = faction_records.pre_war_map(nation_data, fac)
    if not isinstance(snapshot, dict) or not queries.get_enemies(leaver, nation_data):
        return

    mine = {prov_id: owner for prov_id, owner in snapshot.items() if owner == leaver}
    if mine:
        nation_data.setdefault("WAR_PRE_MAPS", {})[leaver] = mine


def resent_departure(nation_data, a, b):
    """Applies the mutual "they walked out on us" relations hit."""
    queries.add_temporary_modifier(a, b, "recent_faction", c.REL_MOD_RECENT_FACTION, nation_data)
    queries.add_temporary_modifier(b, a, "recent_faction", c.REL_MOD_RECENT_FACTION, nation_data)


def finalize_create_faction(map_data, nation_data, creator):

    if queries.get_scenario_flag("disable_factions", c.DEFAULT_DISABLE_FACTIONS, queries.world_for(nation_data).scenario_settings):
        return

    master = nation_data.get(creator, {}).get("master", "")
    leader = master if master else creator

    fac = f"The {nation_data[leader].get('name', leader)} Pact"
    queries.set_country_faction(nation_data, leader, fac)
    queries.set_faction_leadership(nation_data, leader, True)

    if master:
        queries.set_country_faction(nation_data, creator, fac)
        queries.set_faction_leadership(nation_data, creator, False)

    if queries.is_faction_at_war(fac, nation_data):
        queries.save_faction_pre_war_map(fac, map_data, nation_data)

    pull_puppets_into_faction(leader, fac, map_data, nation_data)
    guarantees.reconcile(nation_data)

def finalize_disband_faction(nation_data, leader):

    fac = queries.get_country_faction(leader, nation_data)
    if not fac:
        return

    disband_faction(nation_data, fac)

    pull_puppets_out_of_faction(leader, nation_data)


def disband_faction(nation_data, faction):
    """Clear one faction roster and its faction-wide historical border record.

    Voluntary disbanding and collapse after exile use the same mutation boundary.
    Return the roster as it existed before disbanding."""
    if not faction:
        return []

    members = queries.get_faction_members(faction, nation_data)
    if not members:
        return []

    faction_records.set_pre_war_map(nation_data, faction, None)

    for member in members:
        queries.set_country_faction(nation_data, member, "")
        queries.set_faction_leadership(nation_data, member, False)
    return members


def disband_exhausted_factions(map_data, nation_data):
    """Disband factions whose entire roster has become governments in exile.

    Exile exists only because a territorial faction member can recover the
    defeated member's land.  Once no member owns a province, that possibility
    is gone: the roster must stop keeping its members politically active.  The
    normal defunct-nation cleanup can then remove their units and wars.
    """
    living_nations = queries.get_living_nations(map_data)
    factions = queries.get_faction_names(nation_data)
    dissolved = []
    for faction in factions:
        members = queries.get_faction_members(faction, nation_data)
        if members and all(member not in living_nations for member in members):
            dissolved.append((faction, disband_faction(nation_data, faction)))
    return dissolved

def finalize_faction_join(map_data, nation_data, host, joiner):
    """Returns True if the join happened, False if it was skipped."""

    # A puppet has no alignment of its own; it follows its master in through
    # pull_puppets_into_faction below, which sets `faction` directly and so does
    # not come back through here.
    if not queries.can_choose_own_faction(joiner, nation_data):
        return False

    # Already in a faction (possibly a different one than `host`'s): joining
    # here would silently overwrite that membership without ever leaving the
    # old faction, so skip rather than corrupt the old faction's bookkeeping.
    if queries.get_country_faction(joiner, nation_data):
        return False

    fac = queries.get_country_faction(host, nation_data)
    if not fac:
        return False

    queries.set_country_faction(nation_data, joiner, fac)
    queries.set_faction_leadership(nation_data, joiner, False)

    settle_with_faction(nation_data, joiner, fac)

    if queries.is_faction_at_war(fac, nation_data):
        queries.add_member_to_pre_war_map(joiner, fac, map_data, nation_data)

    pull_puppets_into_faction(joiner, fac, map_data, nation_data)
    guarantees.reconcile(nation_data)

    return True

def finalize_faction_leave(nation_data, leaver):
    """A nation leaves its faction. Everyone left behind resents it.

    A puppet cannot: it leaves when its master does, through
    pull_puppets_out_of_faction. Walking out alone would strand it outside the
    faction its overlord is still in, which is the same broken state as joining
    one alone, only mirrored.
    """
    if not queries.can_choose_own_faction(leaver, nation_data):
        return

    # Read the roster before the membership is stripped.
    members = queries.get_faction_members(queries.get_country_faction(leaver, nation_data), nation_data)

    fac = leave_faction(nation_data, leaver)

    for m in members:
        if m != leaver:
            resent_departure(nation_data, leaver, m)

    if fac:
        queries.clear_faction_pre_war_map_if_peace(fac, nation_data)

def finalize_faction_kick(nation_data, leader, member):
    """The leader throws a member out. Only the two of them fall out over it,
    unlike leaving voluntarily, which the whole faction takes personally."""
    fac = leave_faction(nation_data, member)

    resent_departure(nation_data, leader, member)

    if fac:
        queries.clear_faction_pre_war_map_if_peace(fac, nation_data)
