"""Capitulation and the annexation that follows it.

A country at war capitulates once its enemies hold CAPITULATE_AT of the
victory points of the land it held when its wars began (the pre-war borders,
faction_records; its cores when nothing was recorded). Victory points are its
cities' (data/queries/states.py); land without a city counts each province as
one point instead. Checked every day (check_capitulations).

The lead victor is the enemy holding most of the loser's victory points.
Every victor keeps the loser's land it holds, the loser hands back what it
holds of the victors' pre-war land, and the lead victor annexes the rest.

Outside war a state is never split: whoever holds a state's city holds all of
it (consolidate_states). Only while the city's holder or a province's holder is
at war, with anyone, can that province stay in other hands.
"""

import data.constants as c

from data import queries
from data.state_access import world_for
from map_logic.diplomacy import faction_actions, faction_records, war_actions
from map_logic.territory import ownership

#: Share of its pre-war victory points a country can lose before it capitulates.
CAPITULATE_AT = 0.8


def _homeland(world, country, pre_war):
    """Ids of the land country held before its wars began."""
    recorded = [int(province_id) for province_id, owner in pre_war.items() if owner == country]
    if recorded:
        return recorded
    return [province["id"] for province in world.map_data.values() if country in province.get("cores", [])]


def _homeland_points(world, country, pre_war):
    """[(owner now, victory points)] of country's pre-war land: its cities, or
    every province as one point when that land has no city."""
    provinces = [world.id_to_province[province_id] for province_id in _homeland(world, country, pre_war)
                 if province_id in world.id_to_province]
    points = [(province.get("owner"), queries.get_victory_points(province)) for province in provinces]
    if any(value for _owner, value in points):
        return [(owner, value) for owner, value in points if value]
    return [(province.get("owner"), 1) for province in provinces]


def surrender_progress(world, country, pre_war=None):
    """Share of country's pre-war victory points its enemies hold, 0 to 1."""
    if pre_war is None:
        pre_war = faction_records.pre_war_index(world.nation_data)
    points = _homeland_points(world, country, pre_war)
    total = sum(value for _owner, value in points)
    if not total:
        return 0.0
    enemies = set(queries.get_enemies(country, world.nation_data))
    return sum(value for owner, value in points if owner in enemies) / total


def lead_victor(world, loser, pre_war=None):
    """The enemy holding most of loser's pre-war victory points."""
    if pre_war is None:
        pre_war = faction_records.pre_war_index(world.nation_data)
    held = {enemy: 0 for enemy in queries.get_enemies(loser, world.nation_data)}
    for owner, value in _homeland_points(world, loser, pre_war):
        if owner in held:
            held[owner] += value
    return max(sorted(held), key=held.get) if held else None


def check_capitulations(context):
    """Every country whose enemies hold enough of its land capitulates."""
    world = world_for(context)
    nation_data = world.nation_data
    pre_war = faction_records.pre_war_index(nation_data)
    for country in sorted(queries.get_politically_active_nations(world.map_data, nation_data)):
        if (not queries.get_enemies(country, nation_data)
                or surrender_progress(world, country, pre_war) < CAPITULATE_AT):
            continue
        lead = lead_victor(world, country, pre_war)
        if lead is None:
            continue
        conclude(context, country, lead)
        pre_war = faction_records.pre_war_index(nation_data)


def consolidate_states(context):
    """Give every land province to the holder of its state's city, unless either
    of them is at war with anyone. Checked every day and after each peace.
    Returns how many provinces moved."""
    world = world_for(context)
    nation_data = world.nation_data
    at_war = {}

    def fighting(country):
        if country not in at_war:
            at_war[country] = bool(country in nation_data and queries.get_enemies(country, nation_data))
        return at_war[country]

    moved = 0
    for province in list(world.map_data.values()):
        state = province.get("state")
        if not state or queries.is_water_province(province):
            continue
        city = queries.get_state_city(context, state)
        if city is None:
            continue
        holder, owner = city.get("owner"), province.get("owner", "Unclaimed")
        if (owner == holder or holder in c.UNPLAYABLE_NATIONS or holder not in nation_data
                or fighting(holder) or fighting(owner)):
            continue
        _transfer(context, province, holder)
        moved += 1
    return moved


def _transfer(context, province, recipient):
    ownership.transfer_scenario_province(context, province, recipient, settlement=True)


def conclude(context, loser, lead):
    """The peace after loser's capitulation: lead annexes what is left of it."""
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
    for province in list(world.map_data.values()):
        if province.get("owner") == loser:
            _transfer(context, province, lead)
    consolidate_states(context)

    # actions imports this module.
    from map_logic.diplomacy.actions import notify, notify_spectator, ANNEXED
    announcement = (f"{queries.get_country_display_name(loser, nation_data)} "
                    f"has been annexed by {queries.get_country_display_name(lead, nation_data)}.")
    for country in {loser, *victors}:
        if country in nation_data:
            notify(context, country, lead, announcement, loser, ANNEXED)
    notify_spectator(context, lead, announcement, loser, ANNEXED)
    world.diplomacy_revision += 1
