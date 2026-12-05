"""Where combat is taking place and which units a nation can see."""

import data.constants as c
import itertools
from data.state_access import world_for
from data.queries.diplomacy import are_at_war, get_enemies
from data.queries.factions import are_in_same_faction
from data import queries


def get_unit_combat_owner(unit):
    """The side a unit fights for: its owner."""
    return unit.get("owner", "")


def is_land_combatant(unit):
    """Whether a unit fights in land battles: anything but a warship.

    Read from the naval flag every map unit carries (queries.apply_library_stats).
    """
    return not unit.get("naval_unit") or unit.get("type", "").startswith("Convoy")


def _enemies_share(province, nation_data):
    """Whether units of nations at war with each other stand in this province."""
    units = province.get("units", [])
    if len(units) < 2:
        return False
    owners_present = {get_unit_combat_owner(u) for u in units}
    owners_present.discard(None)
    owners_present.discard("")
    if len(owners_present) < 2:
        return False
    return any(are_at_war(o1, o2, nation_data) for o1, o2 in itertools.combinations(owners_present, 2))


def is_province_in_active_combat(context, province):
    """Whether a battle is fought for this province: land units attack it from a
    neighbouring province, or enemies share it at sea."""
    if queries.is_water_province(province):
        return _enemies_share(province, world_for(context).nation_data)
    return bool(queries.attackers_of(context, province))


def is_nation_in_combat_here(nation, province, nation_data):
    """Returns True if the specified nation has units in the province that are actively engaged with enemy units."""
    units = province.get("units", [])
    enemies = get_enemies(nation, nation_data)
    return any(get_unit_combat_owner(u) in enemies for u in units)


def is_submarine_unit(unit_type):
    """Checks if a unit belongs to the Submarine family, at any research level."""
    return unit_type.startswith("Submarine")


def is_unit_visible_to(unit, viewer_nation, province, nation_data):
    """Whether `viewer_nation` is allowed to see this unit, on top of ordinary fog of war.

    Submarines stay hidden from everyone outside the owner's imperial family
    and faction -- unless mutually hostile nations are already trading
    fire in the province, at which point there is no more hiding among them.
    Every other unit type is unaffected.
    """
    if not is_submarine_unit(unit.get("type", "")):
        return True
    if viewer_nation not in nation_data:
        # Spectator/Editor/no-country views ignore fog of war entirely, same as
        # get_visible_provinces -- there's no nation here to keep a secret from.
        return True
    owner = unit.get("owner")
    if owner == viewer_nation or owner in queries.get_all_friendly_nations(viewer_nation, nation_data):
        return True
    return _enemies_share(province, nation_data)


def filter_visible_units(units, viewer_nation, province, nation_data):
    """Returns `units` with any submarines `viewer_nation` may not see stripped out."""
    return [u for u in units if queries.is_unit_visible_to(u, viewer_nation, province, nation_data)]


def is_unit_visible_on_map(unit, viewer, province, nation_data, visible_provinces):
    """Apply province fog and unit visibility to a viewer's map records."""
    return (unit.get("owner") == viewer
            or (visible_provinces is None or province["id"] in visible_provinces)
            and queries.is_unit_visible_to(unit, viewer, province, nation_data))


def is_hostile_territory(moving_nation, target_owner, nation_data):
    """Checks if a nation is actively at war with the target territory."""
    if target_owner in c.UNPLAYABLE_NATIONS:
        return False
    return are_at_war(moving_nation, target_owner, nation_data)


# Combat locations are always described from one nation's perspective.  These
# names deliberately match the map bubbles, but are rules-facing categories.
COMBAT_LOCATION_DEFENSE = "defense"


COMBAT_LOCATION_OFFENSE = "offense"


COMBAT_LOCATION_GENERIC = "generic"


def is_defended_territory(province, nation, nation_data):
    """Whether ``nation`` counts as defending this province: its owner or a faction member."""
    owner = province.get("owner")
    return bool(owner and nation and
                (nation == owner or are_in_same_faction(owner, nation, nation_data)))


def combat_side_defends_tile(province, side_nations, nation_data):
    """Whether a combat side defends this province: it includes the owner or the owner's faction.

    When neither side qualifies, as in a fight on a third country's land, both sides are attacking.
    """
    return any(is_defended_territory(province, nation, nation_data)
               for nation in side_nations)


def get_combat_location_category(battle, perspective_nation, nation_data):
    """Classify a battle (combat_rules.Battle) from the viewer's aligned side.

    A viewer who is not engaged on either side gets the generic shape. This
    includes spectators, editors, and countries merely observing a battle.
    An aligned viewer's side is defending when it holds the province or is in
    the owner's faction, and attacking otherwise.
    """
    if (battle is None or perspective_nation is None
            or perspective_nation in ("Spectator", "Editor")):
        return COMBAT_LOCATION_GENERIC

    friendly_nations = queries.get_all_friendly_nations(
        perspective_nation, nation_data)
    for side in battle.sides:
        if any(nation in friendly_nations for nation in side.nations):
            return (COMBAT_LOCATION_DEFENSE
                    if combat_side_defends_tile(battle.province, side.nations, nation_data)
                    else COMBAT_LOCATION_OFFENSE)
    return COMBAT_LOCATION_GENERIC
