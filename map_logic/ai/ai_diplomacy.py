"""The AI's diplomacy: plain rules on strength and opinion.

On its planning day (process_planners, from day_processor._prepare_day) each AI
country takes the same actions the player can, through actions.take, so they
wait for the scenario's diplomacy conditions and cost political power:
  * at peace, it may declare war (WAR_CHANCE each planning day) on the weakest
    neighbour that holds its cores, while its side is at least WAR_RATIO times
    as strong as the target's (factions and guarantors counted);
  * as a faction leader, it invites a neighbour it likes (opinion FRIENDLY or
    more) that is in no faction; outside a faction, it asks to join the faction
    of a neighbour it likes when it is threatened: a stronger neighbour holds
    claims on its cores;
  * it guarantees a neighbour it likes when a country it likes less, and is no
    weaker than, threatens that neighbour;
  * it offers white peace to an enemy when, after STALEMATE_DAYS days of war,
    neither side holds STALEMATE of the other's victory points.

answer() is how an AI replies to a request; actions.perform and actions.take ask it.
"""

import random

from data import queries
from data.state_access import world_for
from map_logic.ai import ai_world
from map_logic.diplomacy import actions, guarantees, peace, war_actions

#: How much stronger a side must be to start a war.
WAR_RATIO = 1.5
#: The chance, each planning day at peace, that a country looks for a war.
WAR_CHANCE = 0.25
#: Opinion at which a country counts as a friend.
FRIENDLY = 20
#: How many countries an AI guarantees at most.
MAX_GUARANTEES = 3
#: Days of war, and the share of victory points taken, below which a war is a stalemate.
STALEMATE_DAYS = 180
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


def _can(context, country, target, action):
    return not actions.take_reason(context, country, target, action)


def _take(context, world, country, target, action):
    done = actions.take(context, country, target, action)[0]
    world.invalidate_relations()
    return done


def _wars(context, world, country):
    if queries.get_enemies(country, world.nation_data) or random.random() >= WAR_CHANCE:
        return
    targets = [target for target in world.core_claim_targets(country) & world.neighbors[country]
               if _ratio(world, country, target) >= WAR_RATIO
               and _can(context, country, target, "WAR_DECLARATION")]
    if targets:
        target = min(sorted(targets), key=lambda target: _defenders_power(world, target))
        _take(context, world, country, target, "WAR_DECLARATION")


def _threatened_by(world, country):
    """Stronger neighbours holding claims on this country's cores."""
    return [other for other in sorted(world.neighbors[country])
            if country in world.core_claim_targets(other) and _power(world, other) > _power(world, country)]


def _factions(context, world, country):
    nation_data = world.nation_data
    if queries.is_faction_leader(country, nation_data):
        for neighbor in sorted(world.neighbors[country]):
            if (world.relation(country, neighbor) >= FRIENDLY
                    and _can(context, country, neighbor, "FACTION_INVITE")):
                if _take(context, world, country, neighbor, "FACTION_INVITE"):
                    return
    elif not queries.get_country_faction(country, nation_data) and _threatened_by(world, country):
        for neighbor in sorted(world.neighbors[country], key=lambda other: -world.relation(country, other)):
            if (world.relation(country, neighbor) >= FRIENDLY
                    and _can(context, country, neighbor, "JOIN_FACTION_REQ")):
                if _take(context, world, country, neighbor, "JOIN_FACTION_REQ"):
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
        if threats and _can(context, country, neighbor, "GUARANTEE"):
            _take(context, world, country, neighbor, "GUARANTEE")
            return


def _peace(context, world, country):
    nation_data = world.nation_data
    durations = nation_data[country].get("war_durations", {})
    for enemy in sorted(queries.get_enemies(country, nation_data)):
        if (durations.get(enemy, 0) >= STALEMATE_DAYS
                and peace.surrender_progress(world, country) < STALEMATE
                and peace.surrender_progress(world, enemy) < STALEMATE
                and _can(context, country, enemy, "WHITE_PEACE")):
            _take(context, world, country, enemy, "WHITE_PEACE")


def process_planners(context, countries):
    """The diplomacy of the AI countries planning today."""
    world = ai_world.for_screen(context)
    for country in countries:
        if country not in world.nation_data or actions.locked_reason(world_for(context), country):
            continue
        _wars(context, world, country)
        _factions(context, world, country)
        _guarantees(context, world, country)
        _peace(context, world, country)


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
        if nation_data[country].get("war_durations", {}).get(asker, 0) < STALEMATE_DAYS and lost < STALEMATE:
            return False, "the war has only just begun"
        return True, ""
    return False, "we have no interest"
