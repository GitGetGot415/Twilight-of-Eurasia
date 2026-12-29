# Combat

## Where fights happen

- **Land:** units never share a province with an enemy. Moving into an enemy-held province is an attack across the border. Everyone attacking one province fights everyone defending it, as one battle.
- **Sea:** enemy ships and convoys in the same sea province fight.
- Battles are fought every hour. Each hour does 1/24 of a day's damage.

**Code:** [hour_processor.py](map_logic/system32/hour_processor.py) (`process_battles`, `_fight_land_battle`), [combat_rules.py](map_logic/system32/combat_rules.py) (`land_battle`, `sea_battle`), [combat_processor.py](map_logic/system32/combat_processor.py) (`process_combat` for sea), [movement.py](data/queries/movement.py) (`unit_attacks_across`), [movement_processor.py](map_logic/system32/movement_processor.py) (`separate_enemies`).

## Front line and reserve

On land, each side has a limited **front line**. The rest of its units wait in **reserve**: they don't attack and can't be hit.

| | Front line width |
|---|---|
| Normal terrain | 6 |
| Plains | 8 |
| Mountains | 4 |
| Each extra province you attack from | +50% (max ×2) |

At sea there is no limit: every ship fights.

The units with the most organization (then the most health) go to the front. They are picked again every hour, so worn units drop back and fresh ones step in.

**Code:** [combat_rules.py](map_logic/system32/combat_rules.py) (`battle_width`, `combat_width_for_terrain`, `front_and_reserve`); widths are `COMBAT_WIDTH*` in [constants.py](data/constants.py).

## Attack and defense

1. Each country adds up the **attack** of its front units.
2. The total is split equally between the enemy's front units.
3. Each target subtracts its **defense** from its share. Defense is a flat reduction, so many weak hits can do nothing.
4. What's left is damage.

**What scales attack and defense:**

- **Health:** a damaged unit hits and defends less (down to nothing at 0 health, by default).
- **Equipment:** missing equipment weakens a unit. Better models than its type expects make it stronger.
- **General:** +5% per skill level above 1, to attack, defense or speed.
- **Territory:** +10% damage on your own cores, −10% elsewhere.
- **Modifiers:** Division Attack, and operation bonuses from decisions.

**Code:** [combat_rules.py](map_logic/system32/combat_rules.py) (`exchange`, `damage_shots`, `damage_after_defense`, `effective_damage_multiplier`, `defense_multiplier`, `health_multiplier`, `combat_readiness`); equipment in [equipment.py](data/queries/equipment.py) (`readiness`); generals in [armies.py](data/queries/armies.py) (`general_bonus`); operations in [decisions.py](map_logic/decisions.py) (`operation_attack_bonus`); `CORE_TERRITORY_DAMAGE` in [constants.py](data/constants.py); the 0-health floors are the `damage_at_zero_health` and `defense_at_zero_health` rules in [starting_defaults.json](data/json/starting_defaults.json) and the map editor's Rules window.

## Health

- On land, a unit loses **55%** of the damage as health. At sea, ships lose all of it.
- Land units lose the same share of their equipment as of their health.
- At 0 health a unit is destroyed.

**Code:** [combat_processor.py](map_logic/system32/combat_processor.py) (`apply_group_damage`, `LAND_CASUALTY_SHARE`), [units.py](data/queries/units.py) (`apply_unit_health_loss`), [equipment.py](data/queries/equipment.py) (`lose_equipment`).

## Organization

- On land, a unit loses organization from the damage it takes, **plus** some of the attack its defense blocked. Even a well-defended unit wears down.
- Units usually run out of organization long before they run out of health.
- At **0 organization**:
  - a **defender** retreats to a neighbouring province its side holds, or is **destroyed** if it has nowhere to go;
  - an **attacker** calls off its attack.
- Offensives only send divisions with at least **30** organization.
- Organization doesn't lower damage. It decides who fights and who breaks.

The base organization of each unit type is in the map editor's **Edit → Unit stats** window ([unit_data.json](data/json/unit_data.json)).

Infantry research adds +5 per level to infantry, motorized infantry and IFVs. A convoy keeps the organization of the unit it carries.

**Code:** losing it in [combat_processor.py](map_logic/system32/combat_processor.py) (`lose_org`, `ORG_LOSS_PER_HEALTH`, `BLOCKED_FIRE_ORG_SHARE`); retreats and called-off attacks in [hour_processor.py](map_logic/system32/hour_processor.py) (`process_battles`, `_retreat`, `_call_off`); the offensive minimum in [fronts.py](map_logic/system32/fronts.py) (`ATTACK_MIN_ORG`); base values in [equipment.py](data/queries/equipment.py) (`UNIT_FAMILIES`); research in [research_template.json](data/json/research_template.json) and [units.py](data/queries/units.py) (`library_unit_stats`).

## Recovering

| What | How fast | When |
|---|---|---|
| Organization | +2 per hour (48 a day) | The unit isn't in a front line and lost none that hour (the reserve recovers too) |
| Health | Up to 10% a day | On your own or a faction member's land, and in no battle. Costs manpower. |
| Equipment | Up to 10% a day from the stockpile | Same as health. The best models available are used first. |
| Ships | Up to 10% a day | In your own port. Costs manpower and a share of a stored ship of the same type. |

Divisions also swap old equipment for better models from the stockpile (up to 10% a day), when no unit is short of that equipment.

When a country is beaten and annexed in a war, the victors capture 50% of its equipment (`capitulation_equipment_share` rule): its stockpile, its divisions' equipment and that of its units in training. They divide it by the victory points each holds. Stored ships are captured in whole numbers, rounded down; ships at sea are not captured. The rest is lost.

**Code:** organization in [hour_processor.py](map_logic/system32/hour_processor.py) (`ORG_REGEN_PER_HOUR`, end of `process_battles`); health, equipment and ships in [industry_processor.py](map_logic/system32/industry_processor.py) (`_reinforce`, `REINFORCE_PER_DAY` in [constants.py](data/constants.py)); refilling and upgrading in [equipment.py](data/queries/equipment.py) (`supply`, `improve`); captured equipment in [peace.py](map_logic/diplomacy/peace.py) (`capture_equipment`).
