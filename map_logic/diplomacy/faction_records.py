"""World-owned faction records.

world.factions maps an identity to {"name", "leader", "members", "pre_war_borders"}.
world.faction_membership indexes each member country to its faction's identity.
"""

import copy
import uuid

from data.state_access import world_for


def validated(nation_data, records):
    """Return a checked copy of saved faction records."""
    if not isinstance(records, dict):
        raise ValueError("Faction records must be a mapping.")
    result = copy.deepcopy(records)
    assigned = set()
    for identity, record in result.items():
        if (not isinstance(identity, str) or not identity or not isinstance(record, dict)
                or not isinstance(record.get("name"), str) or not record["name"]
                or not isinstance(record.get("members"), list)
                or not record["members"] or (record.get("leader") is not None
                                            and record["leader"] not in record["members"])
                or not isinstance(record.get("pre_war_borders", {}), dict)):
            raise ValueError("Invalid faction record.")
        for member in record["members"]:
            if not isinstance(member, str) or member not in nation_data or member in assigned:
                raise ValueError("Faction members must be distinct existing countries.")
            assigned.add(member)
        record.setdefault("pre_war_borders", {})
    return result


def records_for(context):
    return world_for(context).factions


def find(context, identity_or_name):
    records = records_for(context)
    if identity_or_name in records:
        return records[identity_or_name]
    return next((record for record in records.values() if record["name"] == identity_or_name), None)


def country_record(context, country):
    world = world_for(context)
    return world.factions.get(world.faction_membership.get(country))


def pre_war_map(nation_data, faction):
    if not faction:
        return None
    record = find(nation_data, faction)
    return (record.get("pre_war_borders") or None) if record else None


def set_pre_war_map(nation_data, faction, borders):
    record = find(nation_data, faction)
    if record is not None:
        record["pre_war_borders"] = {} if borders is None else borders


def pre_war_maps(nation_data):
    return {record["name"]: record["pre_war_borders"] for record in records_for(nation_data).values()
            if record.get("pre_war_borders")}


def pre_war_index(nation_data):
    """Resolve overlapping snapshots in the same order for every border reader."""
    owners = {}
    for borders in (*pre_war_maps(nation_data).values(), *(nation_data.get("WAR_PRE_MAPS") or {}).values()):
        if isinstance(borders, dict):
            owners.update((str(tile), owner) for tile, owner in borders.items())
    return owners


def reindex(context):
    """Rebuild the member index after the records change."""
    world = world_for(context)
    world.diplomacy_revision += 1
    world.faction_membership = {member: identity for identity, record in world.factions.items()
                                for member in record["members"]}


def set_membership(nation_data, country, name):
    records = records_for(nation_data)
    current = country_record(nation_data, country)
    if current is not None and current["name"] == name:
        return
    if current is not None:
        current["members"].remove(country)
        if current["leader"] == country:
            current["leader"] = None
        if not current["members"]:
            identity = next(key for key, value in records.items() if value is current)
            del records[identity]
    if name:
        record = find(nation_data, name)
        if record is None:
            record = {"name": name, "leader": None, "members": [], "pre_war_borders": {}}
            records["faction-" + uuid.uuid4().hex] = record
        record["members"].append(country)
        # Members keep country order, so joining never changes processing order.
        order = {member: index for index, member in enumerate(nation_data)}
        record["members"].sort(key=order.__getitem__)
    reindex(nation_data)


def set_leadership(nation_data, country, is_leader):
    record = country_record(nation_data, country)
    if record is not None:
        if is_leader:
            record["leader"] = country
        elif record["leader"] == country:
            record["leader"] = None
    reindex(nation_data)


def restore(context, records):
    world = world_for(context)
    world.factions = validated(world.nation_data, records)
    reindex(context)
