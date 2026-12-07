from data.state_access import world_for
import data.constants as c
from data import queries
from data.queries import equipment
from map_logic.system32 import combat_rules
from map_logic.territory import ownership
import random # Imported for the random tiebreaker

#: Converts damage-equivalent pressure into organization loss.
ORG_LOSS_PER_HEALTH = 3.0
LAND_CASUALTY_SHARE = 0.55
BLOCKED_FIRE_ORG_SHARE = 0.35


def lose_org(unit, pressure):
    """Apply organization pressure relative to the division's strength."""
    if pressure <= 0:
        return
    max_health = unit.get("max_health") or c.DEFAULT_UNIT_HP
    max_org = queries.unit_max_org(unit)
    org = queries.unit_org(unit) - pressure / max_health * ORG_LOSS_PER_HEALTH * max_org
    unit["org"] = max(0.0, org)


def apply_group_damage(total_atk, target_units, *, nation_data=None, scale=1.0, land=False):
    """Distributes attack after health-scaled unit defense.

    `scale` is the share of a day the fight lasted: defense is taken off a
    whole day's attack, and the damage left is then scaled, so an hour of
    fighting does a twenty-fourth of a day's damage.
    """
    if not target_units: return
    # Simple distribution: Divide total attack by number of units
    damage_per_unit = total_atk / len(target_units)

    for u in target_units:
        unblocked = combat_rules.damage_after_defense(u, damage_per_unit, nation_data)
        damage = unblocked * scale
        casualties = queries.apply_unit_health_loss(u, damage * LAND_CASUALTY_SHARE if land else damage)
        equipment.lose_equipment(u, casualties / (u.get("max_health") or c.DEFAULT_UNIT_HP))
        if land:
            pressure = max(0, damage_per_unit - unblocked) * scale * BLOCKED_FIRE_ORG_SHARE
            lose_org(u, damage + pressure)
        else:
            lose_org(u, casualties)

def process_combat(context, provinces, scale=1.0):
    """Fights the enemies sharing a sea province, for `scale` of a day.

    Every ship and convoy there fires at the enemies it is at war with
    (combat_rules.sea_battle); there is no width at sea. A nation here with
    nobody to fight takes no part. A unit still facing an enemy afterwards
    loses its route: it is pinned by the fight. Land battles are fought across
    borders instead (hour_processor).

    Looks only at provinces, which must hold every province with units.
    Returns whether any province had a fight.
    """
    world_state = world_for(context)
    nation_data = world_state.nation_data
    fought = False
    for province in provinces:
        if not queries.is_water_province(province):
            continue
        battle = combat_rules.sea_battle(province, nation_data)
        if battle is None:
            continue
        fought = True
        # Every volley is measured before any of it lands, so the fight is
        # simultaneous.
        for targets, total_atk in combat_rules.exchange(battle, nation_data):
            apply_group_damage(total_atk, targets, nation_data=nation_data, scale=scale)

        province["units"] = [u for u in province.get("units", []) if u.get("health", 0) > 0]
        # Read after the dead are cleared, so a side that sank its enemy is free again.
        for nation in combat_rules.engaged(battle):
            if queries.is_nation_in_combat_here(nation, province, nation_data):
                for u in province["units"]:
                    if (queries.get_unit_combat_owner(u) == nation
                            and isinstance(u.get("order"), dict) and "path" in u["order"]):
                        u["order"]["path"] = []
    return fought

def check_for_post_combat_captures(context, provinces=None):
    """Assigns province ownership to units standing in an undefended enemy province."""
    world_state = world_for(context)
    if provinces is None:
        provinces = world_state.map_data.values()
    for province in provinces:
        if not province.get("units") or queries.is_water_province(province):
            continue
        current_owner = province.get("owner", "Unclaimed")
        hour_start_owner = province.get("_hour_start_owner", current_owner)
        # Nothing can change hands where only the unchanged owner stands.
        if current_owner == hour_start_owner and all(
                queries.get_unit_combat_owner(unit) == current_owner for unit in province["units"]):
            continue
        units = [u for u in province["units"] if queries.is_land_combatant(u)]
        if not units:
            continue

        # Get a list of unique owners of units currently in the tile
        unit_owners = list(set(queries.get_unit_combat_owner(u) for u in units))

        # If the original owner of the tile (from the start of the hour) is STILL HERE,
        # they automatically retain (or regain) ownership, regardless of HP.
        if hour_start_owner in unit_owners:
            if current_owner != hour_start_owner:
                ownership.conquer_province(context, province, hour_start_owner)
            continue

        # Ensure capturer is legally allowed to take the tile
        # You can't steal land from someone you are at peace with! A tile that
        # changed hands THIS HOUR is judged against both the owner it started
        # the hour with and the owner it has now, so neither claim is lost to
        # order-of-execution in movement processing. Reading only the hour-start
        # owner -- which is what this used to do -- threw away the second half:
        # in saves/GERMAN TANK IN YUGOSLAVIA BUT NOT TAKEN, Yugoslavia retook
        # province 818 from Italy during movement, so the German tank that then
        # killed the garrison was judged against Italy, an ally, and could not
        # take a tile it had just cleared of every defender.
        claim_owners = {current_owner, hour_start_owner}
        valid_capturer_units = [
            u for u in units
            if any(o in c.OWNERLESS_OWNERS
                   or queries.are_at_war(queries.get_unit_combat_owner(u), o, world_state.nation_data)
                   for o in claim_owners)
        ]

        if not valid_capturer_units:
            continue # No one here is legally allowed to capture the tile

        # Use the same health/attack/speed ranking that combat bubbles use.
        top_nations = queries.rank_combat_nations_by_health(valid_capturer_units)

        capturer = None

        # If one clear winner, they take it
        if len(top_nations) == 1:
            capturer = top_nations[0]
        # If there's a tie, run through the tiebreaker cascade
        elif len(top_nations) > 1:
            # Tiebreaker 3: Let fate decide, or bounce.
            if queries.get_scenario_flag("bounce_tiebreaker", c.DEFAULT_BOUNCE_TIEBREAKER, world_state.scenario_settings):
                capturer = None

                # Bounce all valid capturer units back to where they came from
                for u in valid_capturer_units:
                    if "_previous_province_id" in u:
                        prev_prov_id = u.pop("_previous_province_id")
                        prev_prov = world_state.id_to_province.get(prev_prov_id)
                        if prev_prov:
                            if u in units:
                                units.remove(u)
                                province["units"].remove(u)
                            u["_current_province_id"] = prev_prov_id
                            if u not in prev_prov.get("units", []):
                                prev_prov.setdefault("units", []).append(u)
                            if "order" in u and "path" in u["order"]:
                                u["order"]["path"] = []
            else:
                capturer = random.choice(top_nations)

        # Finalize Capture Logic
        if capturer:
            if capturer != current_owner:
                # faction core transfer stuff
                true_owner = queries.get_faction_core_transfer_target(capturer, province, world_state.nation_data)
                ownership.conquer_province(context, province, true_owner)
        else:
            # If no capturer (e.g., bounce tiebreaker triggered), revert any order-of-execution captures
            if current_owner != hour_start_owner:
                ownership.conquer_province(context, province, hour_start_owner)
