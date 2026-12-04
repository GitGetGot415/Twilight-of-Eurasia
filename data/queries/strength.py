"""Military and economic strength, attacker ranking, and combat predictions."""

from collections import Counter

import data.constants as c
from data.state_access import world_for, session_for
from data.queries.diplomacy import are_at_war, get_enemies
from data.queries.combat_state import get_unit_combat_owner
from data import queries

# Used in data/queries/strength.py to estimate a nation's total economic power
ECONOMY_WEIGHT_MANPOWER = 1
ECONOMY_WEIGHT_MATERIALS = 10
ECONOMY_WEIGHT_FUEL = 20

# Used in data/queries/strength.py to calculate military strength (Attack + Defense + (Health / DIVISOR))
MILITARY_STRENGTH_HEALTH_DIVISOR = 10.0


def rank_combat_nations_by_health(units):
    """Rank combat nations by the same cascade used for land capture.

    Health is the primary result, followed by combined attack and then the
    highest speed. Callers must first select eligible units. Combat forecasts
    exclude bystanders. Land capture excludes units without capture permission.
    The returned list can still contain ties after all three rules.
    The live resolver handles these ties with its bounce/random setting.
    """
    health_totals = {}
    for unit in units:
        owner = get_unit_combat_owner(unit)
        health_totals[owner] = health_totals.get(owner, 0) + unit.get("health", 0)

    top_nations = _top_total_owners(health_totals)
    if len(top_nations) > 1:
        attack_totals = {
            owner: sum(unit.get("attack", 0) for unit in units
                       if get_unit_combat_owner(unit) == owner)
            for owner in top_nations
        }
        top_nations = _top_total_owners(attack_totals)

    if len(top_nations) > 1:
        speed_totals = {
            owner: max(
                (unit.get("speed", 0) for unit in units
                 if get_unit_combat_owner(unit) == owner),
                default=0)
            for owner in top_nations
        }
        top_nations = _top_total_owners(speed_totals)

    return top_nations


def _top_total_owners(totals):
    if not totals:
        return []
    highest = max(totals.values())
    return [owner for owner, total in totals.items() if total == highest]


def get_combined_enemy_strength(target_nation, map_data, nation_data):
    """Calculates the total military strength of everyone actively fighting the target."""
    total_str = 0
    enemies = get_enemies(target_nation, nation_data)
    for enemy in enemies:
        if enemy in nation_data and enemy not in c.UNPLAYABLE_NATIONS:
            total_str += get_military_strength(enemy, map_data)
    return total_str


def get_economic_power(nation, nation_data):
    """Estimates a nation's economic power based on its resource stockpiles."""
    data = nation_data.get(nation, {})
    manpower_val = data.get("manpower", 0) * ECONOMY_WEIGHT_MANPOWER
    materials_val = data.get("materials", 0) * ECONOMY_WEIGHT_MATERIALS
    fuel_val = data.get("fuel", 0) * ECONOMY_WEIGHT_FUEL
    return manpower_val + materials_val + fuel_val


def get_alliance_military_strength(nation, map_data, nation_data):
    """Calculate combined military strength for a nation, its faction, and its imperial family."""
    return sum(get_military_strength(member, map_data) for member in queries.get_all_friendly_nations(nation, nation_data))


def get_military_strength(nation, map_data):
    """Calculates rough military strength of a nation based on unit stats."""
    strength = 0
    for prov in map_data.values():
        for u in prov.get("units", []):
            if u.get("owner") == nation:
                strength += calculate_unit_strength(u)
    return strength


def get_border_strength(nation_a, nation_b, map_data, id_to_province, nation_data):
    """Calculates the military strength of both nations localized to their shared border zone."""
    combined_border_provs = set()
    
    # Build a single "Front Line" zone that includes BOTH sides of the border
    for prov in map_data.values():
        owner = prov.get("owner")
        if owner == nation_a:
            for n_id in prov.get("neighbors", []):
                n_prov = id_to_province.get(n_id)
                if n_prov and n_prov.get("owner") == nation_b:
                    combined_border_provs.add(prov["id"])
                    combined_border_provs.add(n_id)
                    
    def calc_strength(prov_ids, evaluating_nation, opposing_nation):
        strength = 0
        
        # Include the imperial family and faction members defending the border.
        friendly_nations = queries.get_all_friendly_nations(evaluating_nation, nation_data)
        
        for prov_id in prov_ids:
            prov = id_to_province.get(prov_id)
            if prov:
                # Gather all friendly units on this tile
                friendly_units = [u for u in prov.get("units", []) if u.get("owner") in friendly_nations]
                
                # What this tile can actually bring to bear: a battle's front line
                # and the relief wave behind it, best units first.
                top_units = get_front_and_relief(
                    friendly_units, terrain=prov.get("terrain"))
                
                tile_strength = 0
                for u in top_units:
                    base_str = calculate_unit_strength(u)
                    
                    # Reduce strength if this unit is actively fighting someone else on this tile
                    in_combat_with_third_party = False
                    for other_u in prov.get("units", []):
                        other_owner = other_u.get("owner")
                        if other_owner != opposing_nation and are_at_war(u.get("owner"), other_owner, nation_data):
                            in_combat_with_third_party = True
                            break
                            
                    if in_combat_with_third_party:
                        base_str *= c.AI_BORDER_DISTRACTION_MULTIPLIER
                        
                    tile_strength += base_str
                strength += tile_strength
        return strength

    # Both nations now look at the exact same cluster of frontline tiles
    return calc_strength(combined_border_provs, nation_a, nation_b), calc_strength(combined_border_provs, nation_b, nation_a)


def calculate_unit_strength(unit):
    """Unified heuristic for a unit's military power."""
    return unit.get("attack", 0) + unit.get("defense", 0) + (unit.get("health", 0) / MILITARY_STRENGTH_HEALTH_DIVISOR)


def format_health_percent(unit):
    """Current health as a rounded percent of max, e.g. '(50%)' -- shown beside
    a unit's name so its reduced damage output (see combat_rules.
    health_damage_multiplier) has a visible cause."""
    max_hp = unit.get("max_health") or c.DEFAULT_UNIT_HP
    pct = max(0, round(unit.get("health", 0) / max_hp * 100))
    return f"({pct}%)"


def get_top_attackers(units, count=None):
    """The highest-attack units in a list, capped at a typical battle's front line.

    An ESTIMATE, for the AI and the UI. It is not what the resolver does and
    must never be used to decide a fight: how many of these units actually fire
    depends on the terrain and on how many provinces an attack comes from,
    which only combat_rules.land_battle can answer.
    """
    if count is None: count = c.COMBAT_WIDTH
    return sorted(units, key=lambda x: x.get("attack", c.DEFAULT_UNIT_ATK), reverse=True)[:count]


def get_group_attack_sum(units, count=None):
    """Combined attack of a typical front line. An estimate -- see get_top_attackers."""
    return sum(u.get("attack", c.DEFAULT_UNIT_ATK) for u in get_top_attackers(units, count))


def get_front_and_relief(units, count=None, terrain=None):
    """The front line plus one relief wave: what a tile is worth reinforcing to.

    Measuring a tile by its front line alone undercounts it, since
    the units behind the front are what replace it as it dies. Measuring by the
    whole stack overcounts it, since everything past the relief wave will not
    reach a slot before the tile resolves.
    """
    if count is None:
        from map_logic.system32 import combat_rules

        count = int(combat_rules.combat_width_for_terrain(terrain) * c.AI_RESERVE_DEPTH)
    return sorted(units, key=calculate_unit_strength, reverse=True)[:count]


def get_combat_predictions(context):
    """Every battle the viewer may know of: [{"loc", "battle", "potential", "origin"}].

    Land battles are fought across borders, where everybody can see them.
    "origin" is the id of the province the most attackers come from, the main
    direction of the attack. At sea, enemies sharing a province fight there; a
    sea province the viewer's own ships are sailing into against enemies is a
    potential battle. Sea battles have no origin.
    """
    from map_logic.system32 import combat_rules

    world_state = world_for(context)
    session_state = session_for(context)
    nation_data = world_state.nation_data
    player_country = session_state.player_country
    is_spectator = player_country == "Spectator"

    # Layers hidden submarines out of the bubble the same way the map/sidebar
    # do. Spectators and the editor keep the full, unfiltered truth.
    def sub_visible(units, prov):
        if is_spectator:
            return units
        return queries.filter_visible_units(units, player_country, prov, nation_data)

    attacks, sailing = {}, {}
    for prov in world_state.map_data.values():
        for u in prov.get("units", []):
            order = u.get("order")
            # Read once: the map draws while a day's thread changes routes.
            first_step = order.get("path", [])[:1] if isinstance(order, dict) and order.get("type") == "MOVE" else []
            target = world_state.id_to_province.get(first_step[0]) if first_step else None
            if target is None:
                continue
            if queries.unit_attacks_across(context, u, target):
                attacks.setdefault(target["id"], (target, []))[1].append((u, prov))
            elif (queries.is_water_province(target) and (is_spectator or u.get("owner") == player_country)
                  and queries.is_unit_visible_to(u, player_country, prov, nation_data)):
                # Only the viewer's own plans are known.
                sailing.setdefault(target["id"], []).append(u)

    predictions = []
    for target, records in attacks.values():
        battle = combat_rules.land_battle(target, records, nation_data)
        if battle is not None:
            attackers_by_origin = Counter(origin["id"] for unit, origin in records
                                          if unit.get("health", 0) > 0)
            predictions.append({"loc": target["id"], "battle": battle, "potential": False,
                                "origin": max(attackers_by_origin, key=attackers_by_origin.get)})
    for prov in world_state.map_data.values():
        if not queries.is_water_province(prov) or not (prov.get("units") or prov["id"] in sailing):
            continue
        units = sub_visible(prov.get("units", []), prov)
        battle = combat_rules.sea_battle(prov, nation_data, units)
        potential = battle is None and prov["id"] in sailing
        if potential:
            battle = combat_rules.sea_battle(prov, nation_data, units + sailing[prov["id"]])
        if battle is not None:
            predictions.append({"loc": prov["id"], "battle": battle, "potential": potential,
                                "origin": None})
    return predictions
