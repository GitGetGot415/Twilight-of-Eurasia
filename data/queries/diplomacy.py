"""Diplomatic status: wars, military access, truces, and the player's messages."""


def add_nation_list_entry(nation_data, nation, field, entry):
    """Add one entry to a country's list field, returning whether it was new."""
    entries = nation_data[nation].setdefault(field, [])
    if not isinstance(entries, list):
        entries = nation_data[nation][field] = []
    if entry in entries:
        return False
    entries.append(entry)
    return True


def remove_nation_list_entry(nation_data, nation, field, entry):
    """Remove one entry from a country's list field, dropping the field when it empties."""
    entries = nation_data.get(nation, {}).get(field, [])
    if not isinstance(entries, list) or entry not in entries:
        return False
    entries.remove(entry)
    if not entries:
        nation_data[nation].pop(field, None)
    return True


def are_at_war(nation_a, nation_b, nation_data):
    """Returns True if nation_b is in nation_a's war list."""
    return nation_b in get_enemies(nation_a, nation_data)


def has_military_access(moving_nation, target_owner, nation_data):
    """Returns True if the target_owner has granted military access to the moving_nation."""
    return moving_nation in nation_data.get(target_owner, {}).get("military_access", [])


def get_military_access_granted_by(nation, nation_data):
    """Who this nation lets march through its territory."""
    return list(nation_data.get(nation, {}).get("military_access", []))


def get_military_access_granted_to(nation, nation_data):
    """Whose territory this nation may march through.

    Access is stored only on the granting side, so the reverse direction needs a
    sweep -- there is no index for it. Cheap enough for a panel that redraws on
    selection, but do not call it per frame on a large map.
    """
    return sorted(other for other, data in nation_data.items()
                  if isinstance(data, dict) and nation in (data.get("military_access") or ()))


def can_negotiate_peace(nation, other, nation_data):
    """Whether `nation` may settle a war with `other` on its own authority.

    A puppet's wars are its master's business. It may still make peace WITH its
    master, since that is how an independence war ends -- the mirror of the
    existing rule that a puppet may only declare war on its master.

    Nothing enforced this before: thirteen separate paths could initiate or
    accept a peace, and none of them looked at `master`, so a subject could sign
    its own treaty while its overlord was still fighting.
    """
    master = nation_data.get(nation, {}).get("master", "")
    return not master or master == other


def can_choose_own_faction(nation, nation_data):
    """Whether `nation` may join, be invited into, or leave a faction alone.

    A puppet's alignment is its master's, exactly as its wars are -- it follows
    its overlord in and out through pull_puppets_into_faction and its opposite,
    and has no say of its own. Nothing checked this either, so a subject could
    sit in a faction its master had never joined: in saves/Madagascar but not
    France, French Madagascar was in the Axis while Vichy France was in nothing.

    Founding a faction is deliberately not covered. finalize_create_faction
    already redirects to the master, so the puppet is not acting alone there.
    """
    return not nation_data.get(nation, {}).get("master", "")


def get_enemies(nation, nation_data):
    """Who a nation is at war with. The one place the key name is spelled out."""
    return nation_data.get(nation, {}).get("at_war_with", [])


def get_unread_message_count(nation, nation_data):
    """Unread messages in a player's inbox, and requests waiting on their answer."""
    record = nation_data.get(nation, {})
    unread = sum(1 for message in record.get("inbox", []) if not message.get("read"))
    return unread + len(record.get("requests", [])) + len(record.get("peace_conferences", []))


def has_active_truce(nation_a, nation_b, nation_data):
    """Returns True if there is an active non-aggression pact/truce between the two nations."""
    if nation_a not in nation_data: return False
    return nation_data[nation_a].get("truces", {}).get(nation_b, 0) > 0


def get_active_truces(nation, nation_data):
    """Nations this one currently holds a truce with, mapped to turns remaining."""
    truces = nation_data.get(nation, {}).get("truces", {})
    return {other: turns for other, turns in truces.items() if turns > 0}
