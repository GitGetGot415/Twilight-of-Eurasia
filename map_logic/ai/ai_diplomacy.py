"""The AI's diplomacy: plain rules on strength and opinion.

Each AI country takes the same actions the player can, through actions.take,
so they wait for the scenario's diplomacy conditions and cost political power.
On its planning day (from day_processor._prepare_day):
  * it prioritises reclaiming its cores from neighbours it is ready to attack.
    Eligible claims need the ai_war_ratio strength advantage. If it is not
    ready for any of them, the ai_war_chance roll applies. With no eligible
    claim, that same roll can start a plan against a neighbour it is not
    friendly with, at the ai_conquest_ratio strength advantage. Within each
    group it picks the weakest eligible target. An ai_war_chance of zero
    disables new plans. Neighbours are the countries it borders
    by land and those whose coast its convoys reach within ai_war_sea_days days
    (0: land only). Its side is its own army, its puppets' and those of its
    friends bordering the target; the target's side is the target's army, its
    friends' and its guarantors'. A country already at war counts its current
    enemies on the target's side;
  * as a faction leader, it invites a neighbour it likes (opinion FRIENDLY or
    more) that is in no faction; outside a faction, it asks to join the faction
    of a neighbour it likes when it is threatened: a stronger neighbour holds
    claims on its cores; as a member, it leaves its faction when its opinion of
    the leader falls below the ai_faction_leave_opinion scenario rule;
  * it guarantees a neighbour it likes when a country it likes less, and is no
    weaker than, threatens that neighbour;
  * after STALEMATE_DAYS days of war, it offers a ceasefire when its current
    front gives it little chance to take a core it still claims.

Every day it checks existing war plans and reserves the declaration cost while
it prepares. Across a land border it needs as many divisions as border
provinces, and the plan's strength ratio against the visible enemy there.
For an invasion it needs INVASION_MIN divisions at its port and a stronger
navy than the target's side. It drops a plan that expires, loses the required
strength ratio, or has a target it can no longer declare war on. It also checks
each day if it can start forming a faction (create_factions).

answer_factors() is what decides how an AI replies to a request; actions.answer
accepts when every factor holds, and the Diplomacy panel lists them on hover.
An AI accepts a faction invite only with a reason to join: its opinion of the
inviter is FRIENDLY or more, a stronger neighbour outside the faction holds
claims on its cores, or it shares an enemy with the faction. The faction must
also be stronger than it and than that neighbour. Distance from the faction
lowers the opinion both faction answers count (the faction_distance_opinion
rule, per 100 map pixels to the nearest member; none for a land neighbour of a
member), so a far country needs a better opinion to join, but is never barred.
"""

import math
import random

import data.constants as c
from data import queries
from data.state_access import world_for
from map_logic.ai import ai_armies, ai_budget, ai_world
from map_logic.diplomacy import actions, guarantees, war_actions

#: Opinion at which a country counts as a friend.
FRIENDLY = 20
#: How many countries an AI guarantees at most.
MAX_GUARANTEES = 3
#: Days of war before the AI looks for a ceasefire or accepts one on an even front.
STALEMATE_DAYS = 180


def _power(world, country):
    """A country's armies and those of its faction and puppets, plus its economy."""
    return world.alliance_strength(country) + world.econ_power(country) / 10.0


def _attackers(world, country, target):
    """Who fights a war country starts on target: itself, its puppets, and its
    friends bordering target."""
    nation_data = world.nation_data
    return {country} | {friend for friend in queries.get_all_friendly_nations(country, nation_data)
                        if nation_data.get(friend, {}).get("master") == country
                        or target in world.neighbors.get(friend, ())}


def _defenders(world, target):
    """The target's side: its friends, and its guarantors and their friends."""
    side = set(queries.get_all_friendly_nations(target, world.nation_data))
    for guarantor in guarantees.guarantors_of(target, world.nation_data):
        side |= queries.get_all_friendly_nations(guarantor, world.nation_data)
    return side


def _defenders_power(world, target):
    return sum(world.military(nation) for nation in _defenders(world, target))


def _opposition(world, country, target):
    """What country would face: the target's side and the enemies it already fights."""
    return _defenders_power(world, target) + sum(
        world.military(enemy) for enemy in queries.get_enemies(country, world.nation_data))


def _ratio(world, country, target):
    ours = sum(world.military(nation) for nation in _attackers(world, country, target))
    return ours / max(1.0, _opposition(world, country, target))


def _can(context, country, target, action):
    return (not actions.take_reason(context, country, target, action)
            and (action == "WAR_DECLARATION" or ai_budget.can_spend(
                world_for(context).nation_data[country], actions.ACTIONS[action].cost)))


def _take(context, world, country, target, action):
    done = actions.take(context, country, target, action)[0]
    world.invalidate_relations()
    return done


def _navy(world, nations):
    """The summed strength of these countries' warships."""
    return sum(queries.calculate_unit_strength(unit, world.nation_data)
               for nation in nations for unit, _province in world.units_by_owner.get(nation, ())
               if unit.get("health", 0) > 0 and unit.get("naval_unit")
               and not unit.get("type", "").startswith("Convoy"))


def _ready(world, country, target, ratio):
    """Whether country's forces stand ready for its planned war on target."""
    nation_data = world.nation_data
    border = {country: set(), target: set()}
    for province_id in world.border_tiles.get(frozenset((country, target)), ()):
        border[world.id_to_province[province_id]["owner"]].add(province_id)
    if border[country]:
        divisions = sum(1 for province_id in border[country]
                        for unit in world.id_to_province[province_id].get("units", ())
                        if unit.get("owner") == country and unit.get("health", 0) > 0
                        and queries.is_land_combatant(unit))
        ours = _front_strength(world, country, country, target, border[country],
                               _attackers(world, country, target))
        theirs = _front_strength(world, country, target, country, border[target], _defenders(world, target))
        return divisions >= len(border[country]) and ours >= ratio * max(1.0, theirs)
    trip = next((army for army in nation_data[country].get("armies", ()) if army.get("invasion")), None)
    if trip is None:
        return False
    beach = world.id_to_province.get(trip["invasion"].get("target"))
    if beach is None or beach.get("owner") != target:
        return False
    members = set(trip.get("unit_ids", ()))
    port = world.id_to_province.get(trip["invasion"].get("port"), {})
    waiting = sum(1 for unit in port.get("units", ()) if unit.get("unit_id") in members)
    return (waiting >= ai_armies.INVASION_MIN
            and _navy(world, {country}) > _navy(world, _defenders(world, target)))


def _war_targets(context, world, country, candidates, ratio):
    return [target for target in candidates
            if _ratio(world, country, target) >= ratio
            and not actions.check(context, country, target, "WAR_DECLARATION")]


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


def _advance_war_plan(context, world, country):
    """Declare when a war plan is ready and funded, or drop it if invalid."""
    data = world.nation_data[country]
    plan = data["war_plan"]
    target, ratio = plan["target"], plan["ratio"]
    today = world_for(context).time_manager.day_number()
    max_days = queries.scenario_rule(world.scenario_settings, "ai_war_prep_days")
    if (today - plan["day"] > max_days or not world.provs_by_owner.get(target)
            or actions.check(context, country, target, "WAR_DECLARATION")
            or _ratio(world, country, target) < ratio):
        del data["war_plan"]
    elif (_can(context, country, target, "WAR_DECLARATION")
          and _ready(world, country, target, ratio)
          and _take(context, world, country, target, "WAR_DECLARATION")):
        del data["war_plan"]


def _plan_war(context, world, country):
    """Choose a target and start preparing the declaration budget."""
    rule = lambda name: queries.scenario_rule(world.scenario_settings, name)
    chance = rule("ai_war_chance")
    if chance <= 0:
        return
    nation_data = world.nation_data
    data = nation_data[country]
    neighbors = _in_reach(context, world, country, rule("ai_war_sea_days"))
    claims = world.core_claim_targets(country) & neighbors
    ratio = rule("ai_war_ratio")
    targets = _war_targets(context, world, country, claims, ratio)
    ready = [target for target in targets if _ready(world, country, target, ratio)]
    if ready:
        targets = ready
    elif random.random() >= chance:
        return
    elif not targets:
        master = data.get("master")
        others = {target for target in neighbors - claims
                  if target != master and nation_data.get(target, {}).get("master") != country
                  and world.relation(country, target) < FRIENDLY}
        ratio = rule("ai_conquest_ratio")
        targets = _war_targets(context, world, country, others, ratio)
    if targets:
        target = min(sorted(targets), key=lambda target: _defenders_power(world, target))
        data["war_plan"] = {"target": target, "ratio": ratio, "day": world_for(context).time_manager.day_number()}


def _threatened_by(world, country):
    """Stronger neighbours holding claims on this country's cores."""
    return [other for other in sorted(world.neighbors[country])
            if country in world.core_claim_targets(other) and _power(world, other) > _power(world, country)]


def _factions(context, world, country):
    nation_data = world.nation_data
    faction = queries.get_country_faction(country, nation_data)
    leader = queries.get_faction_leader(faction, nation_data) if faction else None
    if leader and leader != country:
        limit = queries.scenario_rule(world.scenario_settings, "ai_faction_leave_opinion")
        if world.relation(country, leader) < limit and _can(context, country, leader, "LEAVE_FACTION"):
            _take(context, world, country, leader, "LEAVE_FACTION")
        return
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


def _front_strength(world, viewer, side, opponent, border, fighting=None):
    """Visible land strength on this side's border and one province behind it,
    of the countries fighting (by default side's friends at war with opponent)."""
    provinces = world.id_to_province
    nation_data = world.nation_data
    if fighting is None:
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


def create_factions(context, countries):
    """Every day, each of these AI countries starts forming a faction as soon as
    it may (actions.create_faction)."""
    world = world_for(context)
    nation_data = world.nation_data
    cost = queries.scenario_rule(world.scenario_settings, "faction_cost")
    factories = None
    for country in countries:
        record = nation_data.get(country)
        # The cheap checks first; the map is counted once, and only when needed.
        if (record is None or not ai_budget.can_spend(record, cost)
                or queries.get_country_faction(country, nation_data)
                or not queries.can_choose_own_faction(country, nation_data) or queries.faction_project(record)):
            continue
        if factories is None:
            factories = queries.count_factories(world.map_data)
        civilian = factories.get(country, {}).get(c.CIVILIAN_FACTORY, 0)
        if not actions.create_faction_reason(context, country, civilian):
            actions.create_faction(context, country, civilian)


def process_diplomacy(context, planners, planned_wars):
    """Check existing war plans daily and choose new actions on planning days."""
    world = ai_world.for_screen(context)
    for country in planned_wars:
        _advance_war_plan(context, world, country)
    for country in planners:
        if country not in world.nation_data or actions.locked_reason(world_for(context), country):
            continue
        if country not in planned_wars:
            _plan_war(context, world, country)
        _factions(context, world, country)
        _guarantees(context, world, country)
        _ceasefires(context, world, country)


def _faction_of(world, asker):
    """The members of asker's faction, or asker alone."""
    nation_data = world.nation_data
    return queries.get_faction_members(queries.get_country_faction(asker, nation_data), nation_data) or [asker]


def _outside_threats(world, country, asker):
    """The stronger neighbours with claims on country's cores, outside asker's faction."""
    members = set(_faction_of(world, asker))
    return [other for other in _threatened_by(world, country) if other not in members]


def _edge_provinces(world, country):
    """country's provinces on a coast or a land border, else all of them."""
    edge = world.coast_tiles[country] | world.land_border_tiles[country]
    return [world.id_to_province[province_id] for province_id in edge] or world.provs_by_owner[country]


def _distance_penalty(context, world, joiner, leader):
    """The opinion joiner loses for its distance from the nearest member of leader's faction."""
    rate = queries.scenario_rule(world.scenario_settings, "faction_distance_opinion")
    members = _faction_of(world, leader)
    if not rate or world.neighbors[joiner] & set(members):
        return 0
    world_state = world_for(context)
    distance = queries.nearest_center_distance(
        _edge_provinces(world, joiner), [province for member in members for province in _edge_provinces(world, member)],
        world_state.map_w, world_state.loop_map)
    return 0 if distance == math.inf else round(distance * rate / 100)


def _opinion_text(opinion, distance, minimum):
    distance_text = f", distance -{distance}" if distance else ""
    return f"opinion of you {opinion:+d}{distance_text} (min {minimum})"


def _join_reason(world, country, asker, distance):
    """(ok, text): whether country has a reason to join asker's faction."""
    nation_data = world.nation_data
    opinion = world.relation(country, asker)
    if opinion - distance >= FRIENDLY:
        return True, f"friendly: {_opinion_text(opinion, distance, FRIENDLY)}"
    threats = _outside_threats(world, country, asker)
    if threats:
        return True, f"threatened by {queries.get_country_display_name(threats[0], nation_data)}"
    faction_enemies = {enemy for member in _faction_of(world, asker)
                       for enemy in queries.get_enemies(member, nation_data)}
    shared = sorted(faction_enemies & set(queries.get_enemies(country, nation_data)))
    if shared:
        return True, f"shared enemy: {queries.get_country_display_name(shared[0], nation_data)}"
    after = " after distance" if distance else ""
    return False, f"no reason to join (opinion {FRIENDLY}+{after}, a threat, or a shared enemy)"


def _protection(world, country, asker):
    """(ok, text): whether asker's side is stronger than country and its strongest threat."""
    rival = max(_outside_threats(world, country, asker) + [country], key=lambda other: _power(world, other))
    ours, needed = _power(world, asker), _power(world, rival)
    name = "us" if rival == country else queries.get_country_display_name(rival, world.nation_data)
    return ours >= needed, f"stronger than {name}: {ours:.0f} / {needed:.0f}"


def answer_factors(context, country, asker, action):
    """[(ok, text)]: what decides an AI country's reply to asker's request, as
    HoI4's tooltip lists them. It accepts when every factor is ok."""
    world = ai_world.for_screen(context)
    nation_data = world.nation_data
    if action == "CEASEFIRE":
        reason = _ceasefire_refusal(world, country, asker)
        return [(not reason, reason or "the war is at a stalemate")]
    opinion = world.relation(country, asker)
    trust = (opinion >= 0, _opinion_text(opinion, 0, 0))
    if action == "FACTION_INVITE":
        distance = _distance_penalty(context, world, country, asker)
        trust = (opinion - distance >= 0, _opinion_text(opinion, distance, 0))
        return [trust, _join_reason(world, country, asker, distance), _protection(world, country, asker)]
    if action == "JOIN_FACTION_REQ":
        distance = _distance_penalty(context, world, asker, country)
        trust = (opinion - distance >= 0, _opinion_text(opinion, distance, 0))
        at_war = bool(queries.get_enemies(asker, nation_data))
        return [trust, (not at_war, "you are at war" if at_war else "you are at peace")]
    if action == "REQ_MILITARY_ACCESS":
        hostile = war_actions.fights_allies_of(asker, country, nation_data)
        return [trust, (not hostile, "you are at war with our friends" if hostile
                        else "you are not at war with our friends")]
    return [(False, "we have no interest")]
