"""The rules of a fight, in the one place the resolver, the forecast and the UI read.

**Land.** Land units never share a province with an enemy. They fight across
borders: every land unit ordered into a province its enemies' land units hold
attacks it from where it stands (queries.unit_attacks_across), and all of them
together fight every land unit in it at war with any of them -- one battle per
defended province (`land_battle`). Warships take no part, on either side.

Each side puts at most the battle's width of units in its front line; the rest
wait in reserve, where they neither deal damage nor take it. The width comes
from the terrain of the defended province (`combat_width_for_terrain`) and grows
with every extra province the attack comes from (`battle_width`). The front is
picked again every time a battle is fought, best organization first, so a worn
unit drops back and a fresh one from the reserve takes its place.

**Sea.** Enemies sharing a sea province fight there (`sea_battle`), every ship
and convoy in the front line: there is no width at sea.

A nation only ever fires at units it is at war with, and it fires once: its
front line's whole attack, spread over the enemy front units it is at war with.

Imports data.queries for helpers only -- queries is a cycle participant, and
this module is meant to be safe to import from anywhere.
"""

from collections import namedtuple

import data.constants as c
from data.queries import equipment
from data.state_access import world_for

from data import queries


#: One side of a battle: the nations fighting on it, the units in its front
#: line, and the units waiting behind it.
Side = namedtuple("Side", "nations front reserve")

#: One battle. `province` is where it is fought: the defended province of a land
#: battle, or the sea province of a sea battle. `width` is how many units each
#: side may put in its front line, None at sea. `directions` is how many
#: provinces a land attack comes from, 0 at sea. `sides` holds two Sides: the
#: attackers then the defenders on land.
Battle = namedtuple("Battle", "province width directions sides")


def combat_width_for_terrain(terrain):
    """How many units each side of a land battle fought on this terrain may put in its front line."""
    terrain_key = str(terrain).lower() if terrain is not None else None
    return c.COMBAT_WIDTH_BY_TERRAIN.get(terrain_key, c.COMBAT_WIDTH)


def battle_width(terrain, directions=1):
    """Front line width of a land battle attacked from `directions` provinces."""
    base = combat_width_for_terrain(terrain)
    multiplier = min(c.MAX_COMBAT_WIDTH_MULTIPLIER,
                     1 + c.COMBAT_WIDTH_PER_DIRECTION * max(0, directions - 1))
    return int(base * multiplier)


def front_and_reserve(units, width):
    """Split units into (front, reserve): the width best organized, healthiest first.

    A width of None puts everybody in front.
    """
    ordered = sorted(units, key=lambda unit: (queries.unit_org(unit), unit.get("health", 0)),
                     reverse=True)
    if width is None:
        return ordered, []
    return ordered[:width], ordered[width:]


def make_side(units, width):
    front, reserve = front_and_reserve(units, width)
    nations = list(dict.fromkeys(queries.get_unit_combat_owner(unit) for unit in units))
    return Side(nations, front, reserve)


def land_defenders(province, attackers, nation_data):
    """The land units in province at war with any of attackers."""
    attacking = {queries.get_unit_combat_owner(unit) for unit in attackers}
    return [unit for unit in province.get("units", [])
            if unit.get("health", 0) > 0 and queries.is_land_combatant(unit)
            and any(queries.are_at_war(queries.get_unit_combat_owner(unit), nation, nation_data)
                    for nation in attacking)]


def land_battle(province, records, nation_data, defenders=None):
    """The battle for province, attacked by records [(unit, origin province)].

    Defenders are every land unit in province at war with an attacker, unless
    the caller names them. None when there is nobody to fight.
    """
    attackers = [unit for unit, _origin in records if unit.get("health", 0) > 0]
    if defenders is None:
        defenders = land_defenders(province, attackers, nation_data)
    defenders = [unit for unit in defenders if unit.get("health", 0) > 0]
    if not attackers or not defenders:
        return None
    directions = len({origin["id"] for unit, origin in records if unit.get("health", 0) > 0})
    width = battle_width(province.get("terrain"), directions)
    return Battle(province, width, directions, (make_side(attackers, width), make_side(defenders, width)))


def _two_sides(units, nation_data):
    """Split the nations of units into two warring sides, or None when nobody here is at war.

    The first nation at war with somebody present starts one side and everyone
    at war with it the other. A nation at war with only one of the two sides
    joins the other; one at war with neither, or both, stays out of the fight.
    """
    owners = list(dict.fromkeys(queries.get_unit_combat_owner(unit) for unit in units))

    def at_war(nation, side):
        return any(queries.are_at_war(nation, other, nation_data) for other in side)

    first = next((nation for nation in owners if at_war(nation, owners)), None)
    if first is None:
        return None
    a, b = [first], [nation for nation in owners if queries.are_at_war(first, nation, nation_data)]
    for nation in owners:
        if nation in a or nation in b:
            continue
        if at_war(nation, b) and not at_war(nation, a):
            a.append(nation)
        elif at_war(nation, a) and not at_war(nation, b):
            b.append(nation)
    return a, b


def sea_battle(province, nation_data, units=None):
    """The battle between enemies sharing a sea province, or None when there is none.

    `units` defaults to everybody in the province.
    """
    units = [unit for unit in (province.get("units", []) if units is None else units)
             if unit.get("health", 0) > 0]
    sides = _two_sides(units, nation_data)
    if sides is None:
        return None
    return Battle(province, None, 0, tuple(
        make_side([unit for unit in units if queries.get_unit_combat_owner(unit) in nations], None)
        for nations in sides))


def battle_at(context, province):
    """The battle being fought for province now, or None."""
    nation_data = world_for(context).nation_data
    if queries.is_water_province(province):
        return sea_battle(province, nation_data)
    return land_battle(province, queries.attackers_of(context, province), nation_data)


def engaged(battle):
    """The nations with a unit in either front line."""
    return {queries.get_unit_combat_owner(unit) for side in battle.sides for unit in side.front}


def health_multiplier(unit, nation_data, rule):
    """Scale attack or defense linearly from the scenario's floor at 0% health to full.

    `rule` is "damage_at_zero_health" or "defense_at_zero_health": what a unit at
    0% health still deals or blocks, as a fraction. 0 means a dying unit deals or
    blocks nothing; 1 means health has no effect.
    World-owned country mappings supply their own scenario settings.
    Without them the starting default applies.
    """
    max_hp = unit.get("max_health") or c.DEFAULT_UNIT_HP
    frac = max(0.0, min(1.0, unit.get("health", 0) / max_hp))
    floor = float(queries.nation_rule(nation_data, rule))
    return floor + (1.0 - floor) * frac


def defense_multiplier(unit, nation_data=None):
    """Scale defense by personnel, weapons, equipment quality, and the army's general."""
    general = 1.0 + queries.unit_general_bonus(unit, nation_data, "defense") if nation_data else 1.0
    return combat_readiness(unit, health_multiplier(unit, nation_data, "defense_at_zero_health"), nation_data) * general


def combat_readiness(unit, personnel, nation_data=None):
    if not unit.get("equipment_requirements") or queries.is_in_transport(unit):
        return personnel
    coverage, quality = equipment.readiness(unit, queries.get_unit_library(nation_data))
    return min(personnel, coverage) * quality


def damage_after_defense(unit, attack_per_target, nation_data=None):
    """Apply effective unit defense."""
    defense = unit.get("defense", 0) * defense_multiplier(unit, nation_data)
    return max(0, attack_per_target - defense)


def effective_damage_multiplier(unit, nation_data=None, *, province=None, assault=False, day_offset=0):
    """Scale damage by personnel, equipment, core territory, and the army's general.

    Combat resolution and unit panels must use the same product.
    Pass `nation_data` for scenario rules and equipment readiness.
    Omit it when comparing raw unit types for production or research.
    Pass `province`, the province fought over, to add the core territory
    damage modifier. An assault also gets any active operation for that state.
    Personnel and equipment still apply without country data.
    """

    national = 1.0
    if nation_data:
        owner = unit.get("owner")
        national = max(0.1, 1.0 + queries.get_national_modifier(nation_data.get(owner, {}), "combat_attack")
                       + queries.unit_general_bonus(unit, nation_data, "attack"))
        if province is not None:
            national *= c.CORE_TERRITORY_DAMAGE if queries.has_core(owner, province) else c.NON_CORE_TERRITORY_DAMAGE
            if assault and (world := getattr(nation_data, "world", None)) is not None:
                from map_logic import decisions

                day = world.time_manager.day_number() + day_offset
                national *= 1 + decisions.operation_attack_bonus(nation_data.get(owner, {}), province.get("state"), day)
    personnel = health_multiplier(unit, nation_data, "damage_at_zero_health")
    return combat_readiness(unit, personnel, nation_data) * national


def volley(units, nation_data=None, *, province=None):
    """Attack of a front line.

    `nation_data` turns on country damage modifiers, which are applied per
    unit rather than to the total, since a front line can hold several nations.
    """
    return sum(u.get("attack", c.DEFAULT_UNIT_ATK)
               * effective_damage_multiplier(u, nation_data, province=province)
               for u in units)


def exchange(battle, nation_data=None, *, day_offset=0):
    """[(targets, total_attack)]: one volley for every nation in either front line.

    Each nation fires its front units' attack at the enemy front units it is at
    war with. Measured but not applied, so a caller can land them all at once.
    That is what keeps a fight simultaneous: a nation wiped out this hour still
    fires this hour, and nobody's share depends on who happened to resolve first.
    """
    shots = []
    for index, side in enumerate(battle.sides):
        assault = battle.width is not None and index == 0
        enemies = [unit for other in battle.sides if other is not side for unit in other.front]
        by_nation = {}
        for unit in side.front:
            by_nation.setdefault(queries.get_unit_combat_owner(unit), []).append(unit)
        for nation, units in by_nation.items():
            targets = [unit for unit in enemies
                       if queries.are_at_war(nation, queries.get_unit_combat_owner(unit), nation_data)]
            shots.extend(damage_shots(units, targets, nation_data, province=battle.province,
                                      assault=assault, day_offset=day_offset))
    return shots


def damage_shots(units, targets, nation_data=None, attack_field="attack", *, province=None, assault=False, day_offset=0):
    """[(targets, attack)]: the whole volley of units, spread over targets."""
    if not targets:
        return []
    attack = sum(unit.get(attack_field, unit.get("attack", c.DEFAULT_UNIT_ATK))
                 * effective_damage_multiplier(unit, nation_data, province=province, assault=assault, day_offset=day_offset)
                 for unit in units)
    return [(targets, attack)]
