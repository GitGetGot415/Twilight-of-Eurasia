"""What one country can do to another, done at once.

Every diplomatic action is checked by check() and carried out by perform(), for
the player's buttons, the AI (map_logic/ai/ai_diplomacy.py), scripted events and
focus rewards alike. Some actions need the other side's consent: an AI answers
on the spot (ai_diplomacy.answer); a player is asked in a popup
(nation_data[player]["requests"], answered through respond()).

War goals: JUSTIFY_WARGOAL starts a justification that takes JUSTIFY_DAYS days
(nation_data[country]["wargoals"][target] counts the days left down to 0, see
tick_day). While the scenario requires a casus belli, a declaration of war needs
a finished war goal, unless the target is the country's master or its puppet or
a scripted event declares the war. Declaring uses the war goal up.

Wars: the declarer and its puppets go to war with the target and its puppets
(war_actions.finalize_war), and the target's guarantors join it. A faction
fights together when it is attacked, and when its leader attacks: every member
joins. A member that attacks on its own fights alone.

Peace comes from capitulation and white peace (map_logic/diplomacy/peace.py).
"""

from dataclasses import dataclass

import data.constants as c
from data import queries
from data.state_access import session_for, world_for
from map_logic.ai import ai_diplomacy, scripted_events
from map_logic.diplomacy import faction_actions, global_rules, guarantees, peace, puppet_actions, war_actions
from map_logic.diplomacy.diplomacy_events import log_global_event, notify

#: Days it takes to justify a war goal.
JUSTIFY_DAYS = 30


@dataclass(frozen=True)
class Action:
    """label: the button text. check(world, country, target) is the reason the
    action is not allowed, or "". run(context, country, target) carries it out
    and says what happened. asks: whose consent it needs, if anyone's:
    "target", or "leader" (the leader of the target's faction)."""
    label: str
    check: object
    run: object
    asks: str = ""


def _name(world, country):
    return queries.get_country_display_name(country, world.nation_data)


def _factions_disabled(world):
    return queries.get_scenario_flag("disable_factions", c.DEFAULT_DISABLE_FACTIONS, world.scenario_settings)


def _family(nation_data, country, other):
    """Whether one of the two is the other's master."""
    return (nation_data.get(country, {}).get("master") == other
            or nation_data.get(other, {}).get("master") == country)


def is_human(context, country):
    return country == session_for(context).human_country


# --- War goals and war ---

def _check_justify(world, country, target):
    nation_data = world.nation_data
    if target == country:
        return "a country cannot justify a war goal against itself"
    if queries.are_at_war(country, target, nation_data):
        return "the countries are already at war"
    if target in nation_data[country].get("wargoals", {}):
        return "a war goal is already justified or being justified"
    if queries.are_in_same_faction(country, target, nation_data):
        return "the countries are in the same faction"
    if _family(nation_data, country, target):
        return "a war between master and puppet needs no war goal"
    if nation_data[country].get("master"):
        return "a puppet cannot justify war goals"
    return ""


def _justify(context, country, target):
    world = world_for(context)
    world.nation_data[country].setdefault("wargoals", {})[target] = JUSTIFY_DAYS
    notify(context, target, country, f"{_name(world, country)} is justifying a war goal against us.")
    return f"Justifying a war goal against {_name(world, target)} ({JUSTIFY_DAYS} days)."


def _check_cancel_justification(world, country, target):
    return "" if target in world.nation_data[country].get("wargoals", {}) else "there is no war goal to cancel"


def _cancel_justification(context, country, target):
    world = world_for(context)
    world.nation_data[country]["wargoals"].pop(target, None)
    return f"War goal against {_name(world, target)} dropped."


def has_wargoal(nation_data, country, target):
    """Whether country has finished justifying a war goal against target."""
    return nation_data.get(country, {}).get("wargoals", {}).get(target, 1) <= 0


def _check_war(world, country, target):
    nation_data = world.nation_data
    if target == country:
        return "a country cannot declare war on itself"
    if queries.are_at_war(country, target, nation_data):
        return "the countries are already at war"
    master = nation_data[country].get("master")
    if master and master != target:
        return "a puppet may only declare war on its master"
    if (nation_data[target].get("master")
            and nation_data[target].get("puppet_type") == c.PUPPET_TYPE_INTEGRATED):
        return "integrated puppets cannot be declared on"
    if queries.are_in_same_faction(country, target, nation_data) and not _family(nation_data, country, target):
        return "the countries are in the same faction"
    if queries.has_active_truce(country, target, nation_data):
        return "the countries have an active truce"
    return ""


def declare_war(context, country, target):
    """country goes to war with target, and the countries that fight with each join."""
    world = world_for(context)
    nation_data = world.nation_data
    nation_data[country].get("wargoals", {}).pop(target, None)
    attackers = [country]
    defenders = [target]
    attacking_faction = queries.get_country_faction(country, nation_data)
    if attacking_faction and queries.is_faction_leader(country, nation_data):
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
    log_global_event(nation_data, f"{country} has declared war on {target}!")
    for enemy in queries.get_enemies(country, nation_data):
        notify(context, enemy, country, f"{_name(world, country)} has declared war on {_name(world, target)}!")
    for ally in attackers[1:]:
        notify(context, ally, country, f"We have joined {_name(world, country)}'s war on {_name(world, target)}.")
    return f"War declared on {_name(world, target)}."


# --- Factions ---

def _check_create_faction(world, country, _target):
    nation_data = world.nation_data
    if _factions_disabled(world):
        return "factions are disabled"
    if not queries.can_choose_own_faction(country, nation_data):
        return "a puppet follows its master's faction"
    if queries.get_country_faction(country, nation_data):
        return "the country is already in a faction"
    return ""


def _create_faction(context, country, _target):
    world = world_for(context)
    faction_actions.finalize_create_faction(world.map_data, world.nation_data, country)
    faction = queries.get_country_faction(country, world.nation_data)
    log_global_event(world.nation_data, f"{country} has founded {faction}.")
    return f"Founded {faction}."


def _check_invite(world, country, target):
    nation_data = world.nation_data
    if _factions_disabled(world):
        return "factions are disabled"
    if not queries.is_faction_leader(country, nation_data):
        return "only a faction leader may invite"
    if queries.get_country_faction(target, nation_data):
        return "the country is already in a faction"
    if not queries.can_choose_own_faction(target, nation_data):
        return "a puppet follows its master's faction"
    if queries.are_at_war(country, target, nation_data):
        return "the countries are at war"
    return ""


def _join(context, leader, joiner):
    world = world_for(context)
    faction = queries.get_country_faction(leader, world.nation_data)
    if not faction_actions.finalize_faction_join(world.map_data, world.nation_data, leader, joiner):
        return f"{_name(world, joiner)} could not join {faction}."
    log_global_event(world.nation_data, f"{joiner} has joined {faction}.")
    for member in queries.get_faction_members(faction, world.nation_data):
        if member != joiner:
            notify(context, member, joiner, f"{_name(world, joiner)} has joined {faction}.")
    notify(context, joiner, leader, f"We have joined {faction}.")
    return f"{_name(world, joiner)} joined {faction}."


def _check_join_request(world, country, target):
    nation_data = world.nation_data
    if _factions_disabled(world):
        return "factions are disabled"
    faction = queries.get_country_faction(target, nation_data)
    if not faction:
        return "the country is not in a faction"
    if queries.get_country_faction(country, nation_data):
        return "the country is already in a faction"
    if not queries.can_choose_own_faction(country, nation_data):
        return "a puppet follows its master's faction"
    if any(queries.are_at_war(country, member, nation_data)
           for member in queries.get_faction_members(faction, nation_data)):
        return "the country is at war with a member of the faction"
    return ""


def _check_leave(world, country, _target):
    nation_data = world.nation_data
    if not queries.get_country_faction(country, nation_data):
        return "the country is not in a faction"
    if not queries.can_choose_own_faction(country, nation_data):
        return "a puppet follows its master's faction"
    if queries.is_faction_leader(country, nation_data):
        return "a faction leader disbands its faction instead"
    return ""


def _leave(context, country, _target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    faction_actions.finalize_faction_leave(world.nation_data, country)
    log_global_event(world.nation_data, f"{country} has left {faction}.")
    return f"Left {faction}."


def _check_kick(world, country, target):
    nation_data = world.nation_data
    if not queries.is_faction_leader(country, nation_data):
        return "only a faction leader may expel members"
    if target == country or not queries.are_in_same_faction(country, target, nation_data):
        return "the country is not a member of this faction"
    if not queries.can_choose_own_faction(target, nation_data):
        return "a puppet follows its master's faction"
    return ""


def _kick(context, country, target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    faction_actions.finalize_faction_kick(world.nation_data, country, target)
    notify(context, target, country, f"{_name(world, country)} has expelled us from {faction}.")
    return f"{_name(world, target)} expelled from {faction}."


def _check_disband(world, country, _target):
    return "" if queries.is_faction_leader(country, world.nation_data) else "only a faction leader may disband it"


def _disband(context, country, _target):
    world = world_for(context)
    faction = queries.get_country_faction(country, world.nation_data)
    members = queries.get_faction_members(faction, world.nation_data)
    faction_actions.finalize_disband_faction(world.nation_data, country)
    log_global_event(world.nation_data, f"{faction} has been disbanded.")
    for member in members:
        if member != country:
            notify(context, member, country, f"{_name(world, country)} has disbanded {faction}.")
    return f"{faction} disbanded."


# --- Guarantees and military access ---

def _check_guarantee(world, country, target):
    if target in guarantees.guaranteed_targets(country, world.nation_data):
        return "the country is already guaranteed"
    _eligible, reason = guarantees.is_eligible(country, target, world.nation_data)
    return reason.rstrip(".")


def _guarantee(context, country, target):
    world = world_for(context)
    guarantees.grant(country, target, world.nation_data)
    log_global_event(world.nation_data, f"{country} has guaranteed the independence of {target}.")
    notify(context, target, country, f"{_name(world, country)} has guaranteed our independence.")
    return f"Guaranteed the independence of {_name(world, target)}."


def _check_revoke_guarantee(world, country, target):
    return "" if target in guarantees.guaranteed_targets(country, world.nation_data) else "there is no guarantee to revoke"


def _revoke_guarantee(context, country, target):
    world = world_for(context)
    guarantees.revoke(country, target, world.nation_data)
    notify(context, target, country, f"{_name(world, country)} no longer guarantees our independence.")
    return f"Guarantee of {_name(world, target)} revoked."


def _check_access_request(world, country, target):
    nation_data = world.nation_data
    if target == country:
        return "a country already has access to itself"
    if queries.are_at_war(country, target, nation_data):
        return "enemies cannot request military access"
    if queries.has_military_access(country, target, nation_data):
        return "military access is already granted"
    if not queries.needs_military_access_request(country, target, nation_data):
        return "allies already have military access through each other"
    return ""


def _grant_access(context, country, target):
    world = world_for(context)
    queries.add_nation_list_entry(world.nation_data, target, "military_access", country)
    world.diplomacy_revision += 1
    notify(context, country, target, f"{_name(world, target)} has granted us military access.")
    return f"{_name(world, target)} granted military access."


def _check_cancel_access(world, country, target):
    return "" if queries.has_military_access(country, target, world.nation_data) else "there is no military access to cancel"


def _cancel_access(context, country, target):
    world = world_for(context)
    war_actions.revoke_military_access(world.nation_data, target, country)
    return f"Military access through {_name(world, target)} cancelled."


def _check_revoke_access(world, country, target):
    return "" if queries.has_military_access(target, country, world.nation_data) else "they have no military access to revoke"


def _revoke_access(context, country, target):
    world = world_for(context)
    war_actions.revoke_military_access(world.nation_data, country, target)
    notify(context, target, country, f"{_name(world, country)} has revoked our military access.")
    return f"Military access of {_name(world, target)} revoked."


# --- Peace ---

def _check_white_peace(world, country, target):
    nation_data = world.nation_data
    if not queries.are_at_war(country, target, nation_data):
        return "the countries are not at war"
    if queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE, world.scenario_settings):
        return "there is no peace in a battle royale"
    if not queries.can_negotiate_peace(country, target, nation_data):
        return "a puppet's wars are its master's to end"
    if not queries.can_negotiate_peace(target, country, nation_data):
        return "that puppet's wars are its master's to end"
    return ""


def _white_peace(context, country, target):
    world = world_for(context)
    peace.white_peace(context, country, target)
    notify(context, target, country, f"White peace with {_name(world, country)}.")
    notify(context, country, target, f"White peace with {_name(world, target)}.")
    return f"White peace with {_name(world, target)}."


# --- Puppets ---

def _check_subject(integrated):
    def check_subject(world, country, target):
        record = world.nation_data[target]
        if record.get("master") != country:
            return "the country is not your puppet"
        if integrated and record.get("puppet_type") != c.PUPPET_TYPE_INTEGRATED:
            return "only an integrated puppet can be"
        return ""
    return check_subject


def _annex(context, country, target):
    world = world_for(context)
    name = _name(world, target)
    puppet_actions.finalize_annexation(world.map_data, world.nation_data, country, target, context)
    return f"Annexed {name}."


def _release(context, country, target):
    world = world_for(context)
    puppet_actions.finalize_release(world.map_data, world.nation_data, country, target, context)
    notify(context, target, country, f"{_name(world, country)} has released us as an independent nation.")
    return f"Released {_name(world, target)}."


def _take_puppets(context, country, target):
    world = world_for(context)
    puppet_actions.finalize_take_puppets(world.map_data, world.nation_data, country, target)
    return f"Took control of {_name(world, target)}'s puppets."


ACTIONS = {
    "JUSTIFY_WARGOAL": Action("Justify War Goal", _check_justify, _justify),
    "CANCEL_JUSTIFICATION": Action("Cancel War Goal", _check_cancel_justification, _cancel_justification),
    "WAR_DECLARATION": Action("Declare War", _check_war, declare_war),
    "CREATE_FACTION": Action("Create Faction", _check_create_faction, _create_faction),
    "FACTION_INVITE": Action("Invite to Faction", _check_invite, lambda context, country, target: _join(context, country, target), asks="target"),
    "JOIN_FACTION_REQ": Action("Ask to Join Faction", _check_join_request, lambda context, country, target: _join(context, target, country), asks="leader"),
    "LEAVE_FACTION": Action("Leave Faction", _check_leave, _leave),
    "KICK_FACTION_MEMBER": Action("Expel from Faction", _check_kick, _kick),
    "DISBAND_FACTION": Action("Disband Faction", _check_disband, _disband),
    "GUARANTEE": Action("Guarantee Independence", _check_guarantee, _guarantee),
    "REVOKE_GUARANTEE": Action("Revoke Guarantee", _check_revoke_guarantee, _revoke_guarantee),
    "REQ_MILITARY_ACCESS": Action("Request Military Access", _check_access_request, _grant_access, asks="target"),
    "CANCEL_MILITARY_ACCESS": Action("Cancel Military Access", _check_cancel_access, _cancel_access),
    "REVOKE_MILITARY_ACCESS": Action("Revoke Military Access", _check_revoke_access, _revoke_access),
    "WHITE_PEACE": Action("Offer White Peace", _check_white_peace, _white_peace, asks="target"),
    "ANNEX_PUPPET": Action("Annex", _check_subject(True), _annex),
    "RELEASE_PUPPET": Action("Release", _check_subject(False), _release),
    "TAKE_PUPPETS": Action("Take Puppets", _check_subject(True), _take_puppets),
}


def check(context, country, target, action, *, scripted=False):
    """Why country may not take this action against target, or "" when it may."""
    world = world_for(context)
    nation_data = world.nation_data
    definition = ACTIONS.get(action)
    if definition is None:
        return "unknown diplomatic action"
    if country not in nation_data or target not in nation_data:
        return "that country no longer exists"
    reason = definition.check(world, country, target)
    if (not reason and action == "WAR_DECLARATION" and not scripted
            and queries.get_scenario_flag("casus_belli_required", c.DEFAULT_CASUS_BELLI, world.scenario_settings)
            and not has_wargoal(nation_data, country, target) and not _family(nation_data, country, target)):
        reason = "a war goal must be justified first"
    if not reason:
        choice = global_rules.Choice(global_rules.is_ai_controlled(context, country), scripted=scripted)
        reason = global_rules.forbidden_reason(context, country, target, action, choices=(choice,))
    return reason


def who_answers(world, country, target, action):
    """The country whose consent the action needs, or None."""
    asks = ACTIONS[action].asks
    if asks == "target":
        return target
    if asks == "leader":
        faction = queries.get_country_faction(target, world.nation_data)
        return queries.get_faction_leader(faction, world.nation_data) or target
    return None


def answer(context, asked, asker, action):
    """(accepted, reason): how asked replies to asker's request. A scripted event
    of asked's that answers it decides first, then the scenario's rules, then
    the AI's own judgement."""
    scripted = scripted_events.scripted_event_response_preview(context, asked, asker, action)
    if scripted == "NO":
        return False, "a scripted event refuses"
    choice = global_rules.Choice(True, accepting=True, scripted=scripted == "YES")
    reason = global_rules.forbidden_reason(context, asker, asked, action, choices=(choice,))
    if reason:
        return False, reason
    if scripted == "YES":
        return True, ""
    return ai_diplomacy.answer(context, asked, asker, action)


def perform(context, country, target, action, *, scripted=False):
    """Take an action now. Returns (done, what happened); a request to a player
    is sent and counts as done."""
    reason = check(context, country, target, action, scripted=scripted)
    definition = ACTIONS.get(action)
    if reason:
        label = definition.label if definition else action
        return False, f"{label}: {reason}."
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
        return f"Declined: {ACTIONS[action].label} from {_name(world, sender)}."
    reason = check(context, sender, target, action)
    if reason:
        return f"{ACTIONS[action].label} is no longer possible: {reason}."
    message = ACTIONS[action].run(context, sender, target)
    world.diplomacy_revision += 1
    return message


def tick_day(context):
    """A day of justification for every war goal still being justified. A war
    goal against a country no longer there, already an enemy, or now an ally
    is dropped."""
    world = world_for(context)
    for country, record in world.nation_data.items():
        if not isinstance(record, dict):
            continue
        wargoals = record.get("wargoals")
        if wargoals:
            for target in list(wargoals):
                if (target not in world.nation_data or queries.are_at_war(country, target, world.nation_data)
                        or queries.are_in_same_faction(country, target, world.nation_data)):
                    del wargoals[target]
                elif wargoals[target] > 0:
                    wargoals[target] -= 1
                    if wargoals[target] == 0:
                        notify(context, country, target,
                               f"Our war goal against {_name(world, target)} is justified.")


def tick_turn(context):
    """A turn off every truce and opinion modifier, and a turn onto every war's length."""
    world = world_for(context)
    for record in world.nation_data.values():
        if not isinstance(record, dict):
            continue
        for mods in record.get("temp_modifiers", {}).values():
            for name in list(mods):
                entry = mods[name]
                value = queries.modifier_value(entry)
                decay = queries.modifier_decay(entry)
                turns = queries.modifier_turns(entry)
                # Fade toward zero by `decay` a turn. A decay of 0 is a grudge
                # that does not soften on its own: it ends when its `turns` run
                # out, or never.
                value = max(0, value - decay) if value > 0 else min(0, value + decay)
                if turns is not None:
                    turns -= 1
                if value == 0 or (turns is not None and turns <= 0):
                    del mods[name]
                elif isinstance(entry, dict):
                    entry["value"] = value
                    entry["turns"] = turns
                else:
                    mods[name] = value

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
