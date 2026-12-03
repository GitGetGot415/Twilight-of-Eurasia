"""Capitulation, the peace conference that follows it, and white peace.

A country at war capitulates once its enemies hold CAPITULATE_AT of the land it
held when its wars began (the pre-war borders, faction_records; its cores when
nothing was recorded). Checked every day (check_capitulations).

The peace conference is decided by the lead victor: the enemy holding most of
the loser's land. Its terms are one of
  ANNEX   the lead victor takes the land the loser still holds;
  PUPPET  the loser becomes the lead victor's puppet;
  KEEP    the loser stays independent.
Whatever the terms, every victor keeps the loser's land it holds, the loser
hands back what it holds of the victors' pre-war land, leaves its faction and
makes peace with every victor (its puppets with it). A player leading the
victors chooses the terms in a dialog (nation_data[player]["peace_conferences"]
holds the losers waiting for one); an AI annexes a loser left with less land
than it lost, and makes a puppet of one left with more.

White peace hands back the land each of two countries holds of the other's
pre-war borders and ends the war between them.
"""

from data import queries
from data.state_access import session_for, world_for
from map_logic.diplomacy import faction_actions, faction_records, war_actions
from map_logic.diplomacy.diplomacy_events import log_global_event, notify
from map_logic.diplomacy.puppet_actions import assign_puppet
from map_logic.territory import ownership

#: Share of its pre-war land a country can lose before it capitulates.
CAPITULATE_AT = 0.6

ANNEX, PUPPET, KEEP = "annex", "puppet", "keep"


def _homeland(world, country, pre_war):
    """Ids of the land country held before its wars began."""
    recorded = [int(province_id) for province_id, owner in pre_war.items() if owner == country]
    if recorded:
        return recorded
    return [province["id"] for province in world.map_data.values() if country in province.get("cores", [])]


def surrender_progress(world, country, pre_war=None):
    """Share of country's pre-war land its enemies hold, 0 to 1."""
    if pre_war is None:
        pre_war = faction_records.pre_war_index(world.nation_data)
    homeland = _homeland(world, country, pre_war)
    if not homeland:
        return 0.0
    enemies = set(queries.get_enemies(country, world.nation_data))
    held = sum(1 for province_id in homeland
               if world.id_to_province.get(province_id, {}).get("owner") in enemies)
    return held / len(homeland)


def lead_victor(world, loser, pre_war=None):
    """The enemy holding most of loser's pre-war land."""
    if pre_war is None:
        pre_war = faction_records.pre_war_index(world.nation_data)
    held = {enemy: 0 for enemy in queries.get_enemies(loser, world.nation_data)}
    for province_id in _homeland(world, loser, pre_war):
        owner = world.id_to_province.get(province_id, {}).get("owner")
        if owner in held:
            held[owner] += 1
    return max(sorted(held), key=held.get) if held else None


def ai_terms(world, loser, lead, pre_war=None):
    """The AI's terms: annex what is left when the loser has lost more than it kept."""
    if pre_war is None:
        pre_war = faction_records.pre_war_index(world.nation_data)
    homeland = _homeland(world, loser, pre_war)
    kept = sum(1 for province_id in homeland
               if world.id_to_province.get(province_id, {}).get("owner") == loser)
    return ANNEX if kept <= len(homeland) - kept else PUPPET


def check_capitulations(context):
    """Every country whose enemies hold enough of its land capitulates."""
    world = world_for(context)
    nation_data = world.nation_data
    human = session_for(context).human_country
    waiting = set(nation_data.get(human, {}).get("peace_conferences", [])) if human else set()
    pre_war = faction_records.pre_war_index(nation_data)
    for country in sorted(queries.get_politically_active_nations(world.map_data, nation_data)):
        if (country in waiting or not queries.get_enemies(country, nation_data)
                or surrender_progress(world, country, pre_war) < CAPITULATE_AT):
            continue
        lead = lead_victor(world, country, pre_war)
        if lead is None:
            continue
        log_global_event(nation_data, f"{country} has capitulated!")
        if lead == human:
            nation_data[human].setdefault("peace_conferences", []).append(country)
        else:
            conclude(context, country, lead, ai_terms(world, country, lead, pre_war))
            pre_war = faction_records.pre_war_index(nation_data)


def _transfer(context, province, recipient):
    ownership.transfer_scenario_province(context, province, recipient, settlement=True)


def conclude(context, loser, lead, terms):
    """The peace conference after loser's capitulation, on lead's terms."""
    world = world_for(context)
    nation_data = world.nation_data
    if loser not in nation_data or lead not in nation_data:
        return
    victors = [enemy for enemy in queries.get_enemies(loser, nation_data) if enemy in nation_data]
    if lead not in victors:
        return
    pre_war = faction_records.pre_war_index(nation_data)

    # Out of the war before any land moves: peace ends the snapshots, so the
    # land to hand back is read first.
    returned = [(province, pre_war.get(str(province["id"])))
                for province in world.map_data.values() if province.get("owner") == loser]
    if queries.get_country_faction(loser, nation_data):
        faction = queries.get_country_faction(loser, nation_data)
        was_leader = queries.is_faction_leader(loser, nation_data)
        faction_actions.leave_faction(nation_data, loser)
        if was_leader:
            faction_actions.promote_new_leader(nation_data, faction)
    for victor in victors:
        if queries.are_at_war(loser, victor, nation_data):
            war_actions.finalize_neutral(nation_data, loser, victor)

    for province, owner in returned:
        if owner in victors:
            _transfer(context, province, owner)
    if terms == ANNEX:
        for province in list(world.map_data.values()):
            if province.get("owner") == loser:
                _transfer(context, province, lead)
    elif terms == PUPPET and loser in nation_data:
        assign_puppet(world.map_data, nation_data, lead, loser)

    outcome = {ANNEX: "annexed by", PUPPET: "made a puppet of", KEEP: "at peace with"}[terms]
    log_global_event(nation_data, f"{loser} has been {outcome} {lead}.")
    for country in {loser, *victors}:
        if country in nation_data:
            notify(context, country, lead,
                           f"Peace conference: {queries.get_country_display_name(loser, nation_data)} "
                           f"has been {outcome} {queries.get_country_display_name(lead, nation_data)}.")
    world.diplomacy_revision += 1


def white_peace(context, country, other):
    """End the war between two countries, each giving back the other's pre-war land."""
    world = world_for(context)
    nation_data = world.nation_data
    pre_war = faction_records.pre_war_index(nation_data)
    returned = []
    for province in world.map_data.values():
        owner = province.get("owner")
        before = pre_war.get(str(province["id"]))
        if {owner, before} == {country, other}:
            returned.append((province, before))
    war_actions.finalize_neutral(nation_data, country, other)
    for province, before in returned:
        _transfer(context, province, before)
    log_global_event(nation_data, f"{country} and {other} have made a white peace.")
