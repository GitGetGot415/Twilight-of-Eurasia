"""The AI's diplomacy: plain rules on strength and opinion.

On its planning day (process_planners, from day_processor._prepare_day) each AI
country takes the same actions the player can, through actions.take, so they
wait for the scenario's diplomacy conditions and cost political power:
  * it may declare war (the ai_war_chance scenario rule, each planning day) on
    the weakest neighbour that holds its cores, while its side is at least
    ai_war_ratio times as strong as the target's (factions and guarantors
    counted). With no such neighbour, it may attack the weakest neighbour it is
    not friendly with, while ai_conquest_ratio times as strong. Neighbours are
    the countries it borders by land and those whose coast its convoys reach
    within ai_war_sea_days days (0: land only). A country already at war counts its current enemies on the
    target's side;
  * as a faction leader, it invites a neighbour it likes (opinion FRIENDLY or
    more) that is in no faction; outside a faction, it asks to join the faction
    of a neighbour it likes when it is threatened: a stronger neighbour holds
    claims on its cores;
  * it guarantees a neighbour it likes when a country it likes less, and is no
    weaker than, threatens that neighbour;
  * after STALEMATE_DAYS days of war, it offers a ceasefire when its current
    front gives it little chance to take a core it still claims.

answer() is how an AI replies to a request; actions.perform and actions.take ask it.
"""

import random

import data.constants as c
from data import queries
from data.state_access import world_for
from map_logic.ai import ai_armies, ai_world
from map_logic.diplomacy import actions, guarantees, war_actions

#: Opinion at which a country counts as a friend.
FRIENDLY = 20
#: How many countries an AI guarantees at most.
MAX_GUARANTEES = 3
#: Days of war before the AI looks for a ceasefire or accepts one on an even front.
STALEMATE_DAYS = 180


def _power(world, country):
    """A country's armies and those of its faction and puppets, plus its economy."""
    return world.alliance_strength(country) + world.econ_power(country) / 100.0


def _defenders_power(world, target):
    """The target's side: its own power and that of its guarantors."""
    return _power(world, target) + sum(_power(world, guarantor)
                                       for guarantor in guarantees.guarantors_of(target, world.nation_data))


def _opposition(world, country, target):
    """What country would face: the target's side and the enemies it already fights."""
    return _defenders_power(world, target) + sum(
        world.military(enemy) + world.econ_power(enemy) / 100.0
        for enemy in queries.get_enemies(country, world.nation_data))


def _ratio(world, country, target):
    return _power(world, country) / max(1.0, _opposition(world, country, target))


def _can(context, country, target, action):
    return not actions.take_reason(context, country, target, action)


def _take(context, world, country, target, action):
    done = actions.take(context, country, target, action)[0]
    world.invalidate_relations()
    return done


def _war_targets(context, world, country, candidates, ratio):
    return [target for target in candidates
            if _ratio(world, country, target) >= ratio
            and _can(context, country, target, "WAR_DECLARATION")]


def _in_reach(context, world, country, days):
    """Countries country borders by land, and those whose coast its convoys
    reach from its ports within days."""
    reach = set(world.neighbors[country])
    ports = [province["id"] for province in world.provs_by_owner.get(country, ()) if province.get("is_coastal")]
    if ports and days > 0:
        coasts = [province["id"] for owner, provinces in world.provs_by_owner.items()
                  if owner != country and owner not in c.UNPLAYABLE_NATIONS
                  for province in provinces
                  if province.get("is_coastal") and not queries.is_water_province(province)]
        routes = ai_armies.sea_routes(world_for(context), country, ports, coasts, days)
        reach |= {world.id_to_province[province_id]["owner"] for province_id in routes}
    return reach


def _wars(context, world, country):
    rule = lambda name: queries.scenario_rule(world.scenario_settings, name)
    if random.random() >= rule("ai_war_chance"):
        return
    nation_data = world.nation_data
    neighbors = _in_reach(context, world, country, rule("ai_war_sea_days"))
    claims = world.core_claim_targets(country) & neighbors
    targets = _war_targets(context, world, country, claims, rule("ai_war_ratio"))
    if not targets:
        master = nation_data[country].get("master")
        others = {target for target in neighbors - claims
                  if target != master and nation_data.get(target, {}).get("master") != country
                  and world.relation(country, target) < FRIENDLY}
        targets = _war_targets(context, world, country, others, rule("ai_conquest_ratio"))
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


def _front_strength(world, viewer, side, opponent, border):
    """Visible land strength on this side's border and one province behind it."""
    provinces = world.id_to_province
    nation_data = world.nation_data
    allies = queries.get_all_friendly_nations(side, nation_data)
    fighting = {ally for ally in allies if queries.are_at_war(ally, opponent, nation_data)}
    near = border | {neighbor_id for province_id in border
                     for neighbor_id in provinces[province_id].get("neighbors", ())
                     if provinces.get(neighbor_id, {}).get("owner") == side
                     and not queries.is_water_province(provinces[neighbor_id])}
    visible = world.visible_provinces(viewer)
    return sum(queries.calculate_unit_strength(unit, nation_data)
               for province_id in near for unit in provinces[province_id].get("units", ())
               if unit.get("health", 0) > 0 and queries.is_land_combatant(unit)
               and queries.get_unit_combat_owner(unit) in fighting
               and queries.is_unit_visible_on_map(unit, viewer, provinces[province_id], nation_data, visible))


def _reachable_core(world, country, enemy, border):
    """Whether a core the enemy holds lies along a land route from the front."""
    if enemy not in world.core_claim_targets(country):
        return False
    provinces = world.id_to_province
    pending = list(border)
    visited = set(border)
    while pending:
        province = provinces[pending.pop()]
        if country in province.get("cores", ()):
            return True
        for neighbor_id in province.get("neighbors", ()):
            neighbor = provinces.get(neighbor_id)
            if (neighbor_id not in visited and neighbor is not None
                    and neighbor.get("owner") == enemy and not queries.is_water_province(neighbor)):
                visited.add(neighbor_id)
                pending.append(neighbor_id)
    return False


def _ceasefire_refusal(world, country, enemy):
    """Judge the offer on the current front, where each side keeps its gains."""
    provinces = world.id_to_province
    border = {country: set(), enemy: set()}
    for province_id in world.border_tiles.get(frozenset((country, enemy)), ()):
        province = provinces[province_id]
        if not queries.is_water_province(province):
            border[province["owner"]].add(province_id)
    if border[country] and border[enemy]:
        ours = _front_strength(world, country, country, enemy, border[country])
        theirs = _front_strength(world, country, enemy, country, border[enemy])
        if theirs >= ai_armies.AI_ATTACK_RATIO * max(1.0, ours):
            return ""
        if (ours >= ai_armies.AI_ATTACK_RATIO * max(1.0, theirs)
                and _reachable_core(world, country, enemy, border[enemy])):
            return "we can still take territory we claim"
    if world.nation_data[country].get("war_durations", {}).get(enemy, 0) < STALEMATE_DAYS:
        return "the war has only just begun"
    return ""


def _ceasefires(context, world, country):
    nation_data = world.nation_data
    durations = nation_data[country].get("war_durations", {})
    for enemy in sorted(queries.get_enemies(country, nation_data)):
        if (durations.get(enemy, 0) >= STALEMATE_DAYS
                and _can(context, country, enemy, "CEASEFIRE")
                and not _ceasefire_refusal(world, country, enemy)):
            _take(context, world, country, enemy, "CEASEFIRE")


def process_planners(context, countries):
    """The diplomacy of the AI countries planning today."""
    world = ai_world.for_screen(context)
    for country in countries:
        if country not in world.nation_data or actions.locked_reason(world_for(context), country):
            continue
        _wars(context, world, country)
        _factions(context, world, country)
        _guarantees(context, world, country)
        _ceasefires(context, world, country)


def answer(context, country, asker, action):
    """(accepted, reason): an AI country's reply to asker's request."""
    world = ai_world.for_screen(context)
    if action == "CEASEFIRE":
        reason = _ceasefire_refusal(world, country, asker)
        return not reason, reason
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
    return False, "we have no interest"
