"""Non-mutating battle forecasts shared by the map, the battle panel and the AI.

The map's battle bubbles, the battle panel's outlook and the rule-based AI's
retreat decision all ask the same question: who wins this fight, and how soon.
They must get the same answer, so the simulation lives here rather than in a
UI module the AI would otherwise have to import.
"""
from data import queries
from map_logic.system32 import combat_processor, combat_rules


#: A forecast stops after this many days.
MAX_DAYS = 100


def simulate_battle(battle, nation_data):
    """Fight copies of a battle's units a whole day at a time, and say how it ends.

    A unit leaves the fight when it dies or its organization breaks, as it would
    retreat or call off its attack (hour_processor); organization does not come
    back during the forecast. The front lines are picked again every day.

    Returns the winning side and nation, the days until then, and the fraction
    of the winning side's starting organization still left. The winner and its
    organization fraction are None when neither side is left. All fields are
    None when the fight stalls or outlasts MAX_DAYS.
    """
    sides = [[dict(unit) for unit in side.front + side.reserve] for side in battle.sides]
    province = battle.province

    for day in range(MAX_DAYS + 1):
        sides = [[unit for unit in side if unit.get("health", 0) > 0 and queries.unit_org(unit) > 0]
                 for side in sides]
        live = [index for index, side in enumerate(sides) if side]
        if len(live) < 2:
            winner = live[0] if live else None
            ranked = queries.rank_combat_nations_by_health(sides[winner]) if winner is not None else []
            org_fraction = None
            if winner is not None:
                side = battle.sides[winner]
                starting_org = sum(queries.unit_org(unit) for unit in side.front + side.reserve)
                remaining_org = sum(queries.unit_org(unit) for unit in sides[winner])
                org_fraction = remaining_org / starting_org if starting_org > 0 else 0.0
            return {"winner_side": winner, "winner_nation": ranked[0] if ranked else None,
                    "days": day, "winner_org_fraction": org_fraction}

        current = combat_rules.Battle(province, battle.width, battle.directions,
                                      tuple(combat_rules.make_side(side, battle.width) for side in sides))

        exchanges = combat_rules.exchange(current, nation_data, day_offset=day)
        strength_before = sum(unit.get("health", 0) + queries.unit_org(unit)
                              for side in sides for unit in side)
        for targets, total_attack in exchanges:
            combat_processor.apply_group_damage(
                total_attack, targets, nation_data=nation_data, land=battle.width is not None)
        if sum(unit.get("health", 0) + queries.unit_org(unit)
               for side in sides for unit in side) >= strength_before:
            break
    return {"winner_side": None, "winner_nation": None, "days": None, "winner_org_fraction": None}
