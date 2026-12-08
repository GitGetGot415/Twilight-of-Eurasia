"""How an AI country answers a request that a scripted event, focus, or decision
sends it: plain rules on strength, opinion, and the course of a war. The AI takes
no diplomatic action of its own; actions.perform asks answer().
"""

from data import queries
from map_logic.ai import ai_world
from map_logic.diplomacy import peace, war_actions

#: Days of war, and the share of victory points taken, below which a war is a stalemate.
STALEMATE_DAYS = 180
STALEMATE = 0.1
#: How far ahead in a war an AI must be to refuse white peace.
WINNING = 0.15


def _power(world, country):
    """A country's armies and those of its faction and puppets, plus its economy."""
    return world.alliance_strength(country) + world.econ_power(country) / 100.0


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
