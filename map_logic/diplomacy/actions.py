"""What one country can do to another, done at once.

Scripted events, focuses, and decisions act through perform(), which check()
validates. A country's own choice, the player's from the Diplomacy panel or an
AI's (ai_diplomacy.process_diplomacy), goes through take() and pays the action's
political power cost. The editor's diplomacy conditions apply to actions with
other countries. Annexing your own integrated puppet is a subject action. Some
actions need the other side's consent: an AI answers on the spot
(answer_factors); a player is asked in a popup
(nation_data[player]["requests"], answered through respond()). A refused faction
invite gives the refusing country the faction_refusal_opinion rule's opinion of
the inviter for faction_refusal_days days, and the inviter cannot invite it again
until they end.

Wars: the declarer and its puppets go to war with the target and its puppets
(war_actions.finalize_war), and the target's guarantors join it. A faction
fights together: when one of its members attacks or is attacked, every member
joins.

A war ends by ceasefire or capitulation (map_logic/diplomacy/peace.py).
"""

from dataclasses import dataclass

import data.constants as c
from data import queries
from data.state_access import session_for, world_for
from map_logic import scenario_options
from map_logic.ai import ai_diplomacy, scripted_events
from map_logic.diplomacy import faction_actions, guarantees, puppet_actions, war_actions
from data.game_state import DAYS_PER_MONTH


@dataclass(frozen=True)
class Action:
    """label: the action's name in messages. check(world, country, target) is the reason the
    action is not allowed, or "". run(context, country, target) carries it out
    and says what happened. asks: whose consent it needs, if anyone's:
    "target", or "leader" (the leader of the target's faction). cost: the
    political power take() spends on it."""
    label: str
    check: object
    run: object
    asks: str = ""
    cost: int = 0


def _name(world, country):
    return queries.get_country_display_name(country, world.nation_data)


def _family(nation_data, country, other):
    """Whether one of the two is the other's overlord."""
    return (nation_data.get(country, {}).get("master") == other
            or nation_data.get(other, {}).get("master") == country)


def is_human(context, country):
    return country == session_for(context).human_country


#: How many messages a player's inbox or the spectator's pending feed keeps.
INBOX_LIMIT = 50

#: Refusal reasons that more than one check gives.
NOT_IN_FACTION = "The country is not in a faction."
PUPPET_WARS = "Only its overlord can end a puppet's wars."
GONE = "That country no longer exists."

#: The temporary opinion modifier a refused faction invite leaves.
INVITE_REFUSED = "invite_refused"


#: Message types the map shows as corner notices instead of popups.
WAR_DECLARED = "WAR_DECLARED"
WAR_JOINED = "WAR_JOINED"
ANNEXED = "ANNEXED"
FACTION_CREATED = "FACTION_CREATED"
#: Any other diplomatic event, for a viewer whose country is not in it (announce).
DIPLOMATIC_EVENT = "DIPLOMATIC_EVENT"
#: A world event every viewer sees as a large popup (announce_superevent).
SUPEREVENT = "SUPEREVENT"


def _queue_alert(context, inbox, sender, text, about, kind, **fields):
    message = {"type": kind, "sender": sender, "content": text,
               "date": world_for(context).time_manager.get_date_string(), **fields}
    if about:
        message["about"] = about
    inbox.insert(0, message)
    del inbox[INBOX_LIMIT:]


def notify(context, country, sender, text, about=None, kind="DIPLOMACY", **fields):
    """Send a country-specific popup (kind: a war notice type) to the player controlling that country.
    With personal=True a notice is a popup even when the country is no side of the event."""
    if not is_human(context, country):
        return
    inbox = world_for(context).nation_data[country].setdefault("inbox", [])
    _queue_alert(context, inbox, sender, text, None if about == country else about, kind, **fields)


def notify_spectator(context, sender, text, about=None, kind="DIPLOMACY"):
    """Queue one announcement of a diplomatic event for the spectator."""
    session = session_for(context)
    if session.player_country == "Spectator" and not session.selection_mode:
        _queue_alert(context, session.spectator_diplomatic_alerts, sender, text, about, kind)


def announce(context, sender, announcement, about=None, personal=None, kind=None, personal_kind="DIPLOMACY"):
    """A diplomatic event that every viewer hears of: no event is quiet. The player
    of a country in `personal` ({country: its own message}) gets that message as
    personal_kind. With a kind (a war, an annexation, a new faction) everyone else
    gets the announcement as that corner notice. Without one, the player of the
    sender or of `about` gets it as a popup, and any other player and the spectator
    as a corner notice."""
    personal = personal or {}
    player = session_for(context).human_country
    # No player country (the spectator, or none yet) gets only the spectator's notice below.
    if player in personal:
        notify(context, player, sender, personal[player], about, personal_kind)
    elif player in world_for(context).nation_data:
        own = "DIPLOMACY" if player in (sender, about) else DIPLOMATIC_EVENT
        notify(context, player, sender, announcement, about, kind or own)
    notify_spectator(context, sender, announcement, about, kind or DIPLOMATIC_EVENT)


def announce_superevent(context, sender, title, text, button):
    """Queue a superevent for whoever is watching: the human player, whatever
    country it plays, or the spectator. button is the label that closes it."""
    session = session_for(context)
    nation_data = world_for(context).nation_data
    if session.human_country in nation_data:
        inbox = nation_data[session.human_country].setdefault("inbox", [])
    elif session.player_country == "Spectator" and not session.selection_mode:
        inbox = session.spectator_diplomatic_alerts
    else:
        return
    _queue_alert(context, inbox, sender, text, None, SUPEREVENT, title=title, button=button)


# --- War ---

def _check_war(world, country, target):
    nation_data = world.nation_data
    if target == country:
        return "A country cannot declare war on itself."
    if queries.are_at_war(country, target, nation_data):
        return "The countries are already at war."
    master = nation_data[country].get("master")
    if master and master != target:
        return "A puppet may only declare war on its overlord."
    if (nation_data[target].get("master")
            and nation_data[target].get("puppet_type") == c.PUPPET_TYPE_INTEGRATED):
        return "You cannot declare war on an integrated puppet."
    if target in queries.get_imperial_family(country, nation_data) and not _family(nation_data, country, target):
        return "An overlord may only declare war on its direct puppets."
    if queries.are_in_same_faction(country, target, nation_data) and not _family(nation_data, country, target):
        return "The countries are in the same faction."
    if queries.has_active_truce(country, target, nation_data):
        return "The countries have an active truce."
    return ""


def declare_war(context, country, target):
    """country goes to war with target, and the countries that fight with each join."""
    world = world_for(context)
    nation_data = world.nation_data
    attackers = [country]
    defenders = [target]
    attacking_faction = queries.get_country_faction(country, nation_data)
    if attacking_faction:
        attackers += [member for member in queries.get_faction_members(attacking_faction, nation_data)
                      if member != country]
    defending_faction = queries.get_country_faction(target, nation_data)
    if defending_faction:
        defenders += [member for member in queries.get_faction_members(defending_faction, nation_data)
                      if member != target]
    war_actions.finalize_war(world.map_data, nation_data, country, target)
    for attacker in attackers:
        for defender in defenders:
            if (attacker != defender and not queries.are_at_war(attacker, defender, nation_data)
                    and not queries.are_in_same_faction(attacker, defender, nation_data)):
                war_actions.finalize_war(world.map_data, nation_data, attacker, defender,
                                         activate_guarantees=False)
    # An attacking ally gets a personal message.
    allies = {ally: f"We have joined {_name(world, country)}'s war on {_name(world, target)}." for ally in attackers[1:]}
    announce(context, country, f"{_name(world, country)} has declared war on {_name(world, target)}!", target, allies,
             WAR_DECLARED, WAR_JOINED)
    return f"War declared on {_name(world, target)}."


# --- Factions ---

def annexation_text(nation_data, country, annexer):
    return (f"{queries.get_country_display_name(country, nation_data)} has been annexed by "
            f"{queries.get_country_display_name(annexer, nation_data)}.")


def announce_annexation(context, country, annexer):
    """Every annexation is announced to every player, as a declaration of war is.
    Several steps of one annexation can report it on the same day: it is announced once.
    A player that received equipment already has it, with the amounts (peace.py)."""
    world = world_for(context)
    nation_data = world.nation_data
    if country not in nation_data or annexer not in nation_data or annexer == country:
        return
    date = world.time_manager.get_date_string()
    session = session_for(context)
    player = session.human_country
    inbox = (nation_data[player].get("inbox", ()) if player in nation_data
             else session.spectator_diplomatic_alerts)
    if any(message.get("type") == ANNEXED and message.get("date") == date
           and message.get("about", player) == country for message in inbox):
        return
    announce(context, annexer, annexation_text(nation_data, country, annexer), country, kind=ANNEXED)


def announce_faction(context, country):
    """Every new faction is announced, as a declaration of war is."""
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    announce(context, country, f"{_name(world, country)} has formed {faction}.", country, kind=FACTION_CREATED)


def leader_reason(nation_data, country, what):
    """Why country may not do what only a faction leader may, or ""."""
    return "" if queries.is_faction_leader(country, nation_data) else f"Only a faction leader may {what}."


def own_faction_reason(nation_data, country):
    """Why country may not choose its own faction, or ""."""
    return "" if queries.can_choose_own_faction(country, nation_data) else "A puppet follows its overlord's faction."


def new_member_reason(nation_data, country):
    """Why country may not enter or form a faction, or ""."""
    if queries.get_country_faction(country, nation_data):
        return "The country is already in a faction."
    return own_faction_reason(nation_data, country)


def _check_invite(world, country, target):
    nation_data = world.nation_data
    if reason := leader_reason(nation_data, country, "invite") or new_member_reason(nation_data, target):
        return reason
    if queries.are_at_war(country, target, nation_data):
        return "The countries are at war."
    refused = nation_data[target].get("temp_modifiers", {}).get(country, {}).get(INVITE_REFUSED)
    if refused:
        return f"The country refused your last invite ({refused['days']}d)."
    return ""


def _refuse_invite(world, refuser, inviter):
    """A refused faction invite: the refuser's opinion of the inviter falls, and
    the inviter waits faction_refusal_days days to invite it again."""
    days = queries.scenario_rule(world.scenario_settings, "faction_refusal_days")
    if days > 0:
        queries.add_temporary_modifier(
            refuser, inviter, INVITE_REFUSED,
            queries.scenario_rule(world.scenario_settings, "faction_refusal_opinion"),
            world.nation_data, decay=0, days=days)


def _join(context, leader, joiner):
    world = world_for(context)
    faction = queries.get_country_faction(leader, world.nation_data)
    if not faction_actions.finalize_faction_join(world.map_data, world.nation_data, leader, joiner):
        return f"{_name(world, joiner)} could not join {faction}."
    announcement = f"{_name(world, joiner)} has joined {faction}."
    personal = {member: announcement for member in queries.get_faction_members(faction, world.nation_data)}
    personal[joiner] = f"We have joined {faction}."
    announce(context, joiner, announcement, leader, personal)
    return f"{_name(world, joiner)} joined {faction}."


def _check_join_request(world, country, target):
    nation_data = world.nation_data
    faction = queries.get_country_faction(target, nation_data)
    if not faction:
        return NOT_IN_FACTION
    if reason := new_member_reason(nation_data, country):
        return reason
    if any(queries.are_at_war(country, member, nation_data)
           for member in queries.get_faction_members(faction, nation_data)):
        return "The country is at war with a member of the faction."
    return ""


def _check_leave(world, country, _target):
    nation_data = world.nation_data
    faction = queries.get_country_faction(country, nation_data)
    if not faction:
        return NOT_IN_FACTION
    if reason := own_faction_reason(nation_data, country):
        return reason
    if queries.is_faction_leader(country, nation_data):
        return "A faction leader disbands its faction instead."
    if queries.is_faction_at_war(faction, nation_data):
        return "The faction is at war."
    return ""


def _leave(context, country, _target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    faction_actions.finalize_faction_leave(world.nation_data, country)
    announcement = f"{_name(world, country)} has left {faction}."
    announce(context, country, announcement, personal={
        member: announcement for member in queries.get_faction_members(faction, world.nation_data)})
    return f"Left {faction}."


def _check_kick(world, country, target):
    nation_data = world.nation_data
    if reason := leader_reason(nation_data, country, "expel members"):
        return reason
    if target == country or not queries.are_in_same_faction(country, target, nation_data):
        return "The country is not a member of this faction."
    return own_faction_reason(nation_data, target)


def _kick(context, country, target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    faction_actions.finalize_faction_kick(world.nation_data, country, target)
    announce(context, country, f"{_name(world, country)} has expelled {_name(world, target)} from {faction}.", target,
             {target: f"{_name(world, country)} has expelled us from {faction}."})
    return f"{_name(world, target)} expelled from {faction}."


def _check_disband(world, country, _target):
    return leader_reason(world.nation_data, country, "disband it")


def _disband(context, country, _target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    members = queries.get_faction_members(faction, world.nation_data)
    faction_actions.finalize_disband_faction(world.nation_data, country)
    announcement = f"{_name(world, country)} has disbanded {faction}."
    announce(context, country, announcement, personal={member: announcement for member in members})
    return f"{faction} disbanded."


# --- Guarantees and military access ---

def _check_guarantee(world, country, target):
    if target in guarantees.guaranteed_targets(country, world.nation_data):
        return "The country is already guaranteed."
    _eligible, reason = guarantees.is_eligible(country, target, world.nation_data)
    return reason


def _guarantee(context, country, target):
    world = world_for(context)
    guarantees.grant(country, target, world.nation_data)
    announce(context, country, f"{_name(world, country)} has guaranteed {_name(world, target)}'s independence.", target,
             {target: f"{_name(world, country)} has guaranteed our independence."})
    return f"Guaranteed the independence of {_name(world, target)}."


def _check_revoke_guarantee(world, country, target):
    return "" if target in guarantees.guaranteed_targets(country, world.nation_data) else "There is no guarantee to revoke."


def _revoke_guarantee(context, country, target):
    world = world_for(context)
    guarantees.revoke(country, target, world.nation_data)
    announce(context, country, f"{_name(world, country)} has revoked its guarantee of {_name(world, target)}.", target,
             {target: f"{_name(world, country)} no longer guarantees our independence."})
    return f"Guarantee of {_name(world, target)} revoked."


def _check_access_request(world, country, target):
    nation_data = world.nation_data
    if target == country:
        return "A country already has access to its own territory."
    if queries.are_at_war(country, target, nation_data):
        return "The countries are at war."
    if queries.has_military_access(country, target, nation_data):
        return "Military access is already granted."
    if not queries.needs_military_access_request(country, target, nation_data):
        return "Allies already have military access through each other."
    return ""


def _grant_access(context, country, target):
    world = world_for(context)
    queries.add_nation_list_entry(world.nation_data, target, "military_access", country)
    world.diplomacy_revision += 1
    announce(context, target, f"{_name(world, target)} has granted military access to {_name(world, country)}.", country,
             {country: f"{_name(world, target)} has granted us military access."})
    return f"{_name(world, target)} granted military access."


def _check_cancel_access(world, country, target):
    return "" if queries.has_military_access(country, target, world.nation_data) else "There is no military access to cancel."


def _cancel_access(context, country, target):
    world = world_for(context)
    war_actions.revoke_military_access(world.nation_data, target, country)
    announce(context, country, f"{_name(world, country)} has given up military access through {_name(world, target)}.",
             target, {target: f"{_name(world, country)} no longer has military access through us."})
    return f"Military access through {_name(world, target)} cancelled."


def _check_revoke_access(world, country, target):
    return "" if queries.has_military_access(target, country, world.nation_data) else "There is no military access to revoke."


def _revoke_access(context, country, target):
    world = world_for(context)
    war_actions.revoke_military_access(world.nation_data, country, target)
    announce(context, country, f"{_name(world, country)} has revoked military access for {_name(world, target)}.", target,
             {target: f"{_name(world, country)} has revoked our military access."})
    return f"Military access of {_name(world, target)} revoked."


# --- Peace ---

def _check_ceasefire(world, country, target):
    nation_data = world.nation_data
    if not queries.are_at_war(country, target, nation_data):
        return "The countries are not at war."
    if not queries.can_negotiate_peace(country, target, nation_data):
        return PUPPET_WARS
    if not queries.can_negotiate_peace(target, country, nation_data):
        return PUPPET_WARS
    return ""


def _ceasefire(context, country, target):
    # peace imports this module.
    from map_logic.diplomacy import peace

    world = world_for(context)
    war_actions.finalize_neutral(world.nation_data, country, target)
    peace.consolidate_states(context)
    announce(context, country, f"{_name(world, country)} and {_name(world, target)} agreed to a ceasefire.", target,
             {target: f"Ceasefire with {_name(world, country)}.", country: f"Ceasefire with {_name(world, target)}."})
    return f"Ceasefire with {_name(world, target)}."


# --- Puppets ---

def _check_puppet(integrated):
    def check_puppet(world, country, target):
        record = world.nation_data[target]
        if record.get("master") != country:
            return "The country is not your puppet."
        if integrated and record.get("puppet_type") != c.PUPPET_TYPE_INTEGRATED:
            return "The country is not an integrated puppet."
        return ""
    return check_puppet


def _annex(context, country, target):
    world = world_for(context)
    name = _name(world, target)
    puppet_actions.finalize_annexation(world.map_data, world.nation_data, country, target, context)
    return f"Annexed {name}."


def _release(context, country, target):
    world = world_for(context)
    puppet_actions.break_puppet_link(world.nation_data, country, target)
    announce(context, country, f"{_name(world, country)} has released {_name(world, target)} as an independent country.",
             target, {target: f"{_name(world, country)} has released us as an independent country."})
    return f"Released {_name(world, target)}."


def _take_puppets(context, country, target):
    world = world_for(context)
    puppet_actions.finalize_take_puppets(world.map_data, world.nation_data, country, target)
    announce(context, country, f"{_name(world, country)} has taken control of {_name(world, target)}'s puppets.",
             target, {target: f"{_name(world, country)} has taken control of our puppets."})
    return f"Took control of {_name(world, target)}'s puppets."


ACTIONS = {
    "WAR_DECLARATION": Action("Declare war", _check_war, declare_war, cost=50),
    "FACTION_INVITE": Action("Invite to faction", _check_invite, lambda context, country, target: _join(context, country, target), asks="target", cost=25),
    "JOIN_FACTION_REQ": Action("Ask to join faction", _check_join_request, lambda context, country, target: _join(context, target, country), asks="leader", cost=25),
    "LEAVE_FACTION": Action("Leave faction", _check_leave, _leave, cost=25),
    "KICK_FACTION_MEMBER": Action("Expel from faction", _check_kick, _kick, cost=25),
    "DISBAND_FACTION": Action("Disband faction", _check_disband, _disband),
    "GUARANTEE": Action("Guarantee independence", _check_guarantee, _guarantee, cost=50),
    "REVOKE_GUARANTEE": Action("Revoke guarantee", _check_revoke_guarantee, _revoke_guarantee, cost=25),
    "REQ_MILITARY_ACCESS": Action("Request military access", _check_access_request, _grant_access, asks="target", cost=25),
    "CANCEL_MILITARY_ACCESS": Action("Cancel military access", _check_cancel_access, _cancel_access, cost=10),
    "REVOKE_MILITARY_ACCESS": Action("Revoke military access", _check_revoke_access, _revoke_access, cost=25),
    "CEASEFIRE": Action("Offer ceasefire", _check_ceasefire, _ceasefire, asks="target", cost=25),
    "ANNEX_PUPPET": Action("Annex", _check_puppet(True), _annex),
    "RELEASE_PUPPET": Action("Release", _check_puppet(False), _release),
    "TAKE_PUPPETS": Action("Take puppets", _check_puppet(True), _take_puppets),
}

#: The actions a country chooses itself (take()) towards another country, as the
#: Diplomacy panel lists them. Leaving and disbanding its own faction are in the
#: Politics panel's Manage faction window instead. Of a pair, the second shows
#: in place of the first while it is allowed: a ceasefire while at war, revoking
#: a guarantee while there is one.
TAKEN = (
    ("WAR_DECLARATION", "CEASEFIRE"),
    ("GUARANTEE", "REVOKE_GUARANTEE"),
    ("REQ_MILITARY_ACCESS", "CANCEL_MILITARY_ACCESS"),
    ("REVOKE_MILITARY_ACCESS",),
    ("FACTION_INVITE", "KICK_FACTION_MEMBER"),
    ("JOIN_FACTION_REQ",),
)


def check(context, country, target, action):
    """Why country may not take this action against target, or "" when it may."""
    world = world_for(context)
    nation_data = world.nation_data
    definition = ACTIONS.get(action)
    if definition is None:
        return "Unknown diplomatic action."
    if country not in nation_data or target not in nation_data:
        return GONE
    return definition.check(world, country, target)


def who_answers(world, country, target, action):
    """The country whose consent the action needs, or None."""
    asks = ACTIONS[action].asks
    if asks == "target":
        return target
    if asks == "leader":
        faction = queries.get_country_faction(target, world.nation_data)
        return queries.get_faction_leader(faction, world.nation_data) or target
    return None


def answer_factors(context, asked, asker, action):
    """[(ok, text)]: what decides how asked replies to asker's request. A scripted
    event of asked's that answers it decides first, then the AI's own judgement."""
    scripted = scripted_events.scripted_event_response_preview(context, asked, asker, action)
    if scripted == "NO":
        return [(False, "A scripted event refuses")]
    if scripted == "YES":
        return [(True, "A scripted event accepts")]
    return ai_diplomacy.answer_factors(context, asked, asker, action)


def answer(context, asked, asker, action):
    """(accepted, reason): how asked replies to asker's request. It accepts when
    every factor of answer_factors holds; the reason is the first that does not."""
    reason = next((text for ok, text in answer_factors(context, asked, asker, action) if not ok), "")
    return not reason, reason


def locked_reason(world, country, action=None):
    """Why country's diplomatic actions are locked, or "" while the scenario's
    diplomacy conditions all hold for it: the country's own locked text, then for
    a declaration of war the war_locked_text rule, then the diplomacy_locked_text
    rule, then the first unmet condition."""
    settings = world.scenario_settings
    conditions = queries.scenario_rule(settings, "diplomacy_conditions")
    if country not in world.nation_data:
        return GONE
    unmet = scenario_options.first_unmet(world, country, conditions)
    if not unmet:
        return ""
    war_text = queries.scenario_rule(settings, "war_locked_text") if action == "WAR_DECLARATION" else ""
    return (world.nation_data[country].get("diplomacy_locked_text") or war_text
            or queries.scenario_rule(settings, "diplomacy_locked_text") or f"Requires {unmet}.")


def take_reason(context, country, target, action):
    """Why country may not choose this action against target itself, or "" when it may."""
    world = world_for(context)
    reason = locked_reason(world, country, action) if action != "ANNEX_PUPPET" else ""
    reason = reason or check(context, country, target, action)
    if reason:
        return reason
    cost = ACTIONS[action].cost
    if world.nation_data[country].get("political_power", 0.0) < cost:
        return f"Requires {cost} Political Power."
    return ""


def take(context, country, target, action):
    """A country's own choice of action, the player's or an AI's. It costs
    political power once it is done or sent. Returns (done, what happened)."""
    reason = take_reason(context, country, target, action)
    if reason:
        return False, f"{ACTIONS[action].label}: {reason}"
    done, message = _send(context, country, target, action)
    if done:
        record = world_for(context).nation_data[country]
        record["political_power"] = record.get("political_power", 0.0) - ACTIONS[action].cost
    return done, message


def create_faction_reason(context, country, civilian=None):
    """Why country may not start forming a faction itself, or "" when it may. It
    needs the faction_cost rule's political power and the faction_factories
    rule's civilian factories; civilian is its count of them, when known."""
    world = world_for(context)
    nation_data = world.nation_data
    reason = locked_reason(world, country)
    if reason:
        return reason
    record = nation_data[country]
    if reason := new_member_reason(nation_data, country):
        return reason
    if queries.faction_project(record):
        return "A faction is already being formed."
    settings = world.scenario_settings
    cost = queries.scenario_rule(settings, "faction_cost")
    if record.get("political_power", 0.0) < cost:
        return f"Requires {cost} Political Power."
    factories = queries.scenario_rule(settings, "faction_factories")
    if civilian is None:
        civilian = queries.get_country_industry(context, country)["civilian"]
    if civilian < factories:
        return f"Requires {factories} civilian factories."
    return ""


def create_faction(context, country, civilian=None):
    """A country's own start of forming a faction, the player's or an AI's: it
    pays the faction_cost rule's political power, then its civilian factories
    build the faction first in its construction queue, faction_factories of them
    for faction_days days; with fewer the faction takes longer. Returns (done,
    what happened)."""
    reason = create_faction_reason(context, country, civilian)
    if reason:
        return False, f"Create faction: {reason}"
    world = world_for(context)
    settings = world.scenario_settings
    record = world.nation_data[country]
    record["political_power"] = record.get("political_power", 0.0) - queries.scenario_rule(settings, "faction_cost")
    factories = queries.scenario_rule(settings, "faction_factories")
    cost = factories * queries.scenario_rule(settings, "faction_days") * c.CONSTRUCTION_PER_FACTORY
    record.setdefault("construction", []).insert(0, {"building": c.FACTION_PROJECT, "province": None,
                                                     "progress": 0, "factories": factories, "cost": cost})
    return True, "Forming a faction"


def perform(context, country, target, action):
    """Take an action now for a scripted event, focus, or decision. Returns (done,
    what happened); a request to a player is sent and counts as done."""
    reason = check(context, country, target, action)
    if reason:
        definition = ACTIONS.get(action)
        label = definition.label if definition else action
        return False, f"{label}: {reason}"
    return _send(context, country, target, action)


def _send(context, country, target, action):
    """Carries out an allowed action, or asks the country whose consent it needs."""
    definition = ACTIONS[action]
    world = world_for(context)
    asked = who_answers(world, country, target, action)
    if asked is not None and asked != country:
        if is_human(context, asked):
            requests = world.nation_data[asked].setdefault("requests", [])
            request = {"from": country, "target": target, "action": action}
            if request not in requests:
                requests.append(request)
            return True, f"{_name(world, asked)} has been asked."
        accepted, why = answer(context, asked, country, action)
        if not accepted:
            if action == "FACTION_INVITE":
                _refuse_invite(world, asked, country)
                world.diplomacy_revision += 1
            return False, f"{_name(world, asked)} refuses: {why}."
    message = definition.run(context, country, target)
    world.diplomacy_revision += 1
    return True, message


def respond(context, country, request, accept):
    """A player's answer to a request from their requests list."""
    world = world_for(context)
    requests = world.nation_data[country].get("requests", [])
    if request in requests:
        requests.remove(request)
    sender, target, action = request["from"], request["target"], request["action"]
    if not accept:
        if action == "FACTION_INVITE":
            _refuse_invite(world, country, sender)
            world.diplomacy_revision += 1
        return f"Declined: {ACTIONS[action].label} from {_name(world, sender)}."
    reason = check(context, sender, target, action)
    if reason:
        return f"{ACTIONS[action].label} is no longer possible: {reason}"
    message = ACTIONS[action].run(context, sender, target)
    world.diplomacy_revision += 1
    return message


def tick_day(context):
    """A day off every opinion modifier."""
    world = world_for(context)
    for record in world.nation_data.values():
        if isinstance(record, dict):
            _tick_relations(record)


def _tick_relations(record):
    for mods in record.get("temp_modifiers", {}).values():
        for name in list(mods):
            entry = mods[name]
            value, days = entry["value"], entry["days"]
            decay = entry["decay"] / DAYS_PER_MONTH
            # Fade toward zero by `decay` a month. A decay of 0 is a grudge
            # that does not soften on its own: it ends when its `days` run
            # out, or never.
            value = max(0, value - decay) if value > 0 else min(0, value + decay)
            if days is not None:
                days -= 1
            if value == 0 or (days is not None and days <= 0):
                del mods[name]
            else:
                entry["value"] = value
                entry["days"] = days

    truces = record.get("truces", {})
    for other in list(truces):
        truces[other] -= 1
        if truces[other] <= 0:
            del truces[other]

    enemies = record.get("at_war_with", [])
    durations = record.setdefault("war_durations", {})
    for enemy in enemies:
        durations[enemy] = durations.get(enemy, 0) + 1
    for enemy in list(durations):
        if enemy not in enemies:
            del durations[enemy]
