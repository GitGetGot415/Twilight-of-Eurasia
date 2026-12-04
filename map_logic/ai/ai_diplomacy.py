"""The AI's diplomacy: plain rules on strength and opinion.

Every turn (process_turn, from turn_processor._prepare_day) each AI country:
  * declares war on a country it has a justified war goal against, while its
    side is at least WAR_RATIO times as strong as the target's (factions and
    guarantors counted);
  * at peace, starts justifying a war goal against the weakest neighbour that
    holds its cores, when its side is that much stronger, once the scenario's
    turns_to_wait_before_war have passed and with its
    ai_war_declaration_chance;
  * as a faction leader, invites a neighbour it likes (opinion FRIENDLY or
    more) that is in no faction; outside a faction, asks to join the faction of
    a neighbour it likes when a stronger country is justifying a war goal
    against it;
  * guarantees a neighbour it likes when a country it likes less, and is
    stronger than, is justifying a war goal against it;
  * offers white peace to an enemy when, after STALEMATE_TURNS turns of war,
    neither side holds STALEMATE of the other's victory points.

answer() is how an AI replies to a request; actions.perform asks it.
"""

import random

import data.constants as c
from data import queries
from data.state_access import world_for
from map_logic.ai import ai_world
from map_logic.diplomacy import actions, guarantees, peace, war_actions

#: How much stronger a side must be to start a war.
WAR_RATIO = 1.5
#: Opinion at which a country counts as a friend.
FRIENDLY = 20
#: How many countries an AI guarantees at most.
MAX_GUARANTEES = 3
#: Turns of war, and the share of victory points taken, below which a war is a stalemate.
STALEMATE_TURNS = 12
STALEMATE = 0.1
#: How far ahead in a war an AI must be to refuse white peace.
WINNING = 0.15


def _power(world, country):
    """A country's armies and those of its faction and puppets, plus its economy."""
    return world.alliance_strength(country) + world.econ_power(country) / 100.0


def _defenders_power(world, target):
    """The target's side: its own power and that of its guarantors."""
    return _power(world, target) + sum(_power(world, guarantor)
                                       for guarantor in guarantees.guarantors_of(target, world.nation_data))


def _ratio(world, country, target):
    return _power(world, country) / max(1.0, _defenders_power(world, target))


def _wars(context, world, country, settings):
    nation_data = world.nation_data
    wargoals = nation_data[country].get("wargoals", {})
    for target in sorted(wargoals):
        if wargoals[target] <= 0 and _ratio(world, country, target) >= WAR_RATIO:
            actions.perform(context, country, target, "WAR_DECLARATION")
            return
    if wargoals or queries.get_enemies(country, nation_data):
        return
    if queries.get_total_turns(world_for(context).time_manager) < int(
            settings.get("turns_to_wait_before_war", c.TURNS_TO_WAIT_BEFORE_WAR)):
        return
    if random.random() >= float(settings.get("ai_war_declaration_chance", c.AI_WAR_DECLARATION_CHANCE)):
        return
    targets = [target for target in world.core_claim_targets(country) & world.neighbors[country]
               if _ratio(world, country, target) >= WAR_RATIO
               and not actions.check(context, country, target, "JUSTIFY_WARGOAL")]
    if targets:
        target = min(sorted(targets), key=lambda target: _defenders_power(world, target))
        actions.perform(context, country, target, "JUSTIFY_WARGOAL")


def _threatened_by(world, country):
    """Countries stronger than this one justifying a war goal against it."""
    return [other for other, record in world.nation_data.items()
            if isinstance(record, dict) and country in record.get("wargoals", {})
            and _power(world, other) > _power(world, country)]


def _factions(context, world, country):
    nation_data = world.nation_data
    if queries.is_faction_leader(country, nation_data):
        for neighbor in sorted(world.neighbors[country]):
            if (world.relation(country, neighbor) >= FRIENDLY
                    and not actions.check(context, country, neighbor, "FACTION_INVITE")):
                if actions.perform(context, country, neighbor, "FACTION_INVITE")[0]:
                    return
    elif not queries.get_country_faction(country, nation_data) and _threatened_by(world, country):
        for neighbor in sorted(world.neighbors[country], key=lambda other: -world.relation(country, other)):
            if (world.relation(country, neighbor) >= FRIENDLY
                    and not actions.check(context, country, neighbor, "JOIN_FACTION_REQ")):
                if actions.perform(context, country, neighbor, "JOIN_FACTION_REQ")[0]:
                    return


def _guarantees(context, world, country):
    if len(guarantees.guaranteed_targets(country, world.nation_data)) >= MAX_GUARANTEES:
        return
    for neighbor in sorted(world.neighbors[country]):
        if world.relation(country, neighbor) < FRIENDLY:
            continue
        threats = [other for other in _threatened_by(world, neighbor)
                   if world.relation(country, other) < world.relation(country, neighbor)
                   and _power(world, country) >= _power(world, other)]
        if threats and not actions.check(context, country, neighbor, "GUARANTEE"):
            actions.perform(context, country, neighbor, "GUARANTEE")
            return


def _peace(context, world, country):
    nation_data = world.nation_data
    durations = nation_data[country].get("war_durations", {})
    for enemy in sorted(queries.get_enemies(country, nation_data)):
        if (durations.get(enemy, 0) >= STALEMATE_TURNS
                and peace.surrender_progress(world, country) < STALEMATE
                and peace.surrender_progress(world, enemy) < STALEMATE
                and not actions.check(context, country, enemy, "WHITE_PEACE")):
            actions.perform(context, country, enemy, "WHITE_PEACE")


def process_turn(context):
    """Every AI country's diplomacy for this turn."""
    world = ai_world.for_screen(context)
    settings = world_for(context).scenario_settings
    for country in queries.get_active_ai_nations(context):
        if country not in world.nation_data:
            continue
        _wars(context, world, country, settings)
        _factions(context, world, country)
        _guarantees(context, world, country)
        _peace(context, world, country)
        world.invalidate_relations()


def answer(context, country, asker, action):
    """(accepted, reason): an AI country's reply to asker's request."""
    world = ai_world.for_screen(context)
    nation_data = world.nation_data
    opinion = world.relation(country, asker)
    if action == "FACTION_INVITE":
        if opinion < 0:
            return False, "we do not trust you"
        if _power(world, asker) < _power(world, country):
            return False, "your faction is too weak to protect us"
        return True, ""
    if action == "JOIN_FACTION_REQ":
        if opinion < 0:
            return False, "we do not trust you"
        if queries.get_enemies(asker, nation_data):
            return False, "we will not be dragged into your wars"
        return True, ""
    if action == "REQ_MILITARY_ACCESS":
        if opinion < 0:
            return False, "we do not trust you"
        if war_actions.fights_allies_of(asker, country, nation_data):
            return False, "you are at war with our friends"
        return True, ""
    if action == "WHITE_PEACE":
        lost = peace.surrender_progress(world, country)
        if peace.surrender_progress(world, asker) - lost >= WINNING:
            return False, "we are winning this war"
        if nation_data[country].get("war_durations", {}).get(asker, 0) < STALEMATE_TURNS and lost < STALEMATE:
            return False, "the war has only just begun"
        return True, ""
    return False, "we have no interest"
