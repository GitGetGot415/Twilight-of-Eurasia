"""Non-mutating battle forecasts shared by the map, the battle panel and the AI.

The map's battle bubbles, the battle panel's outlook and the rule-based AI's
retreat decision all ask the same question: who wins this fight, and how soon.
They must get the same answer, so the simulation lives here rather than in a
UI module the AI would otherwise have to import.
"""
from data import queries
from data.constants import MAX_ORG
from map_logic.system32 import combat_processor, combat_rules


def simulate_battle(battle, nation_data, max_days=100):
    """Fight copies of a battle's units a whole day at a time, and say how it ends.

    A unit leaves the fight when it dies or its organization breaks, as it would
    retreat or call off its attack (hour_processor); organization does not come
    back during the forecast. The front lines are picked again every day, and
    the defenders of a land battle keep their fort bonus.

    Returns {"winner_side", "winner_nation", "turns"}: the index in battle.sides
    of the side left standing, the nation of that side with the most health
    left, and the days until then. All three are None when the fight stalls or
    outlasts max_days. winner_side is also None when neither side is left.
    """
    sides = [[dict(unit) for unit in side.front + side.reserve] for side in battle.sides]
    province = battle.province
    land = battle.width is not None

    for day in range(max_days + 1):
        sides = [[unit for unit in side if unit.get("health", 0) > 0 and unit.get("org", MAX_ORG) > 0]
                 for side in sides]
        live = [index for index, side in enumerate(sides) if side]
        if len(live) < 2:
            winner = live[0] if live else None
            ranked = queries.rank_combat_nations_by_health(sides[winner]) if winner is not None else []
            return {"winner_side": winner, "winner_nation": ranked[0] if ranked else None, "turns": day}

        current = combat_rules.Battle(province, battle.width, battle.directions,
                                      tuple(combat_rules.make_side(side, battle.width) for side in sides))
        defender_ids = {id(unit) for unit in current.sides[1].front} if land else set()

        def defense_bonus(unit):
            if id(unit) not in defender_ids:
                return 0
            return queries.get_fort_defense_bonus(province, unit, nation_data, combat_active=True)

        exchanges = combat_rules.exchange(current, nation_data)
        health_before = sum(unit.get("health", 0) for side in sides for unit in side)
        for targets, total_attack in exchanges:
            combat_processor.apply_group_damage(total_attack, targets, defense_bonus, nation_data=nation_data)
        if sum(unit.get("health", 0) for side in sides for unit in side) >= health_before:
            break
    return {"winner_side": None, "winner_nation": None, "turns": None}
