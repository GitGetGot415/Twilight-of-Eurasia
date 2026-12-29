"""Capitulation and the annexation that follows it.

A country at war capitulates once its enemies hold CAPITULATE_AT of the
victory points of the land it held when its wars began (the pre-war borders,
faction_records; its cores when nothing was recorded). Victory points are its
cities' (data/queries/geometry.py); land without a city counts each province as
one point instead. Checked every day (check_capitulations).

The lead victor is the enemy holding most of the loser's victory points.
Every victor keeps the loser's land it holds, the loser hands back what it
holds of the victors' pre-war land, and the lead victor annexes the rest.

The victors also capture the capitulation_equipment_share rule's part of the
loser's equipment, divided by the victory points each holds, and the rest is
lost (capture_equipment). A country annexed in peace hands over its whole
stockpile instead (take_stockpile).

Outside war a state is never split: whoever holds a state's city holds all of
it (consolidate_states). Only while the city's holder or a province's holder is
at war, with anyone, can that province stay in other hands.
"""

from collections import Counter

import data.constants as c

from data import queries
from data.queries import equipment
from data.state_access import world_for
from map_logic.actions import production_actions
from map_logic.diplomacy import faction_actions, faction_records, war_actions
from map_logic.territory import ownership

#: Share of its pre-war victory points a country can lose before it capitulates.
CAPITULATE_AT = 0.8


class Homelands:
    """Ids of the land each country held before its wars began: its pre-war
    borders, else its cores. Read from the map once for all countries."""

    def __init__(self, world):
        self.world = world
        self.recorded = {}
        for province_id, owner in faction_records.pre_war_index(world.nation_data).items():
            self.recorded.setdefault(owner, []).append(int(province_id))
        self.cores = None

    def of(self, country):
        if country in self.recorded:
            return self.recorded[country]
        if self.cores is None:
            self.cores = {}
            for province in self.world.map_data.values():
                for core in set(province.get("cores", [])):
                    self.cores.setdefault(core, []).append(province["id"])
        return self.cores.get(country, [])


def _homeland_points(world, country, homes):
    """[(owner now, victory points)] of country's pre-war land: its cities, or
    every province as one point when that land has no city."""
    provinces = [world.id_to_province[province_id] for province_id in homes.of(country)
                 if province_id in world.id_to_province]
    points = [(province.get("owner"), queries.get_victory_points(province)) for province in provinces]
    if any(value for _owner, value in points):
        return [(owner, value) for owner, value in points if value]
    return [(province.get("owner"), 1) for province in provinces]


def surrender_progress(world, country, homes=None):
    """Share of country's pre-war victory points its enemies hold, 0 to 1."""
    if homes is None:
        homes = Homelands(world)
    points = _homeland_points(world, country, homes)
    total = sum(value for _owner, value in points)
    if not total:
        return 0.0
    enemies = set(queries.get_enemies(country, world.nation_data))
    return sum(value for owner, value in points if owner in enemies) / total


def _held_points(world, loser, homes):
    """{enemy: loser's pre-war victory points it holds}."""
    held = {enemy: 0 for enemy in queries.get_enemies(loser, world.nation_data)}
    for owner, value in _homeland_points(world, loser, homes):
        if owner in held:
            held[owner] += value
    return held


def lead_victor(world, loser, homes=None):
    """The enemy holding most of loser's pre-war victory points."""
    held = _held_points(world, loser, homes or Homelands(world))
    return max(sorted(held), key=held.get) if held else None


def check_capitulations(context):
    """Every country whose enemies hold enough of its land capitulates."""
    world = world_for(context)
    nation_data = world.nation_data
    homes = Homelands(world)
    for country in sorted(queries.get_politically_active_nations(world.map_data, nation_data)):
        if (not queries.get_enemies(country, nation_data)
                or surrender_progress(world, country, homes) < CAPITULATE_AT):
            continue
        lead = lead_victor(world, country, homes)
        if lead is None:
            continue
        conclude(context, country, lead)
        homes = Homelands(world)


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

    transfers = []
    for state, city in queries.get_cities(context).items():
        holder = city.get("owner")
        if holder in c.UNPLAYABLE_NATIONS or holder not in nation_data or fighting(holder):
            continue
        for province in queries.get_state_provinces(context, state):
            owner = province.get("owner", "Unclaimed")
            if owner != holder and not queries.is_water_province(province) and not fighting(owner):
                transfers.append((province, holder))
    if transfers:
        # In map order, as a pass over the whole map would give them.
        order = {id(province): place for place, province in enumerate(world.map_data.values())}
        transfers.sort(key=lambda transfer: order[id(transfer[0])])
    for province, holder in transfers:
        _transfer(context, province, holder)
    return len(transfers)


def _transfer(context, province, recipient):
    ownership.transfer_scenario_province(context, province, recipient, settlement=True)


def _seize_equipment(context, loser, *, divisions):
    """Empty loser's stockpile, with what its units in training and its
    conversion lines hold, and with `divisions` its divisions' equipment too.
    Returns {model or hull: amount}. Ships at sea are left out."""
    world = world_for(context)
    country = world.nation_data[loser]
    for item in country.get("deployments", ()):
        production_actions.refund_deployment(country, item)
    country["deployments"] = []
    # With no factories every line ends, and a conversion line returns its ship.
    production_actions.trim_line_factories(country, {"military": 0, "dockyards": 0})
    seized = Counter(country.get("stockpile", {}))
    country["stockpile"] = {}
    if divisions:
        for province in queries.occupied_provinces(world.map_data):
            for unit in province["units"]:
                if unit.get("owner") == loser and unit.get("equipment_requirements"):
                    seized.update(unit["equipment"])
                    unit["equipment"] = {}
    return seized


def _receive_equipment(context, country, seized, share, loser, annexer, explanation):
    """Add a share of the seized equipment to country's stockpile, ships in whole
    numbers only. Its player gets the annexation message with what it received."""
    nation_data = world_for(context).nation_data
    library = queries.get_unit_library(context)
    stockpile = nation_data[country].setdefault("stockpile", {})
    received = {}
    for model, amount in seized.items():
        amount *= share
        if library.get(model, {}).get("naval_unit"):
            amount = int(amount + 1e-9)
        if amount > 0:
            stockpile[model] = stockpile.get(model, 0) + amount
            received[model] = amount
    counts = equipment.quantities(received)
    ships = sorted(name for name in counts if name not in equipment.SLOTS)
    amounts = [f"+{round(counts[name])} {queries.get_condensed_unit_name(name) if name in ships else name}"
               for name in (*equipment.SLOTS, *ships) if round(counts[name])]
    if amounts:
        # actions imports this module.
        from map_logic.diplomacy import actions
        actions.notify(context, country, annexer, "\n".join(
            (actions.annexation_text(nation_data, loser, annexer), "", *explanation, "", *amounts)),
            loser, actions.ANNEXED, personal=True)


def capture_equipment(context, loser, annexer):
    """The victors capture part of the equipment of a country beaten in war,
    divided by its pre-war victory points each holds. Does nothing outside a war
    with the annexer. Call it before the wars end or the borders are settled."""
    world = world_for(context)
    if annexer not in queries.get_enemies(loser, world.nation_data):
        return
    held = {victor: points for victor, points in _held_points(world, loser, Homelands(world)).items()
            if points and victor in world.nation_data} or {annexer: 1}
    seized = _seize_equipment(context, loser, divisions=True)
    captured = queries.scenario_rule(world.scenario_settings, "capitulation_equipment_share")
    total = sum(held.values())
    for victor, points in held.items():
        share = points / total
        if len(held) == 1:
            explanation = [f"You get {captured:.0%} of its equipment."]
        else:
            explanation = [f"The victors get {captured:.0%} of its equipment.",
                           f"Your share is {max(1, round(share * 100))}% of that {captured:.0%}."]
        _receive_equipment(context, victor, seized, captured * share, loser, annexer, explanation)


def take_stockpile(context, country, annexer):
    """A peaceful annexation: annexer gets country's whole stockpile."""
    seized = _seize_equipment(context, country, divisions=False)
    _receive_equipment(context, annexer, seized, 1, country, annexer, ["You get its full stockpile."])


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
    capture_equipment(context, loser, lead)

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

    # The loser's last province changing hands announces the annexation
    # (ownership.retire_landless_nation). A government in exile has none left.
    if not returned:
        # actions imports this module.
        from map_logic.diplomacy.actions import announce_annexation
        announce_annexation(context, loser, lead)
    world.diplomacy_revision += 1
