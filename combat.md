# Combat

## Where fights happen

- **Land:** units never share a province with an enemy. Moving into an enemy-held province is an attack across the border. Everyone attacking one province fights everyone defending it, as one battle.
- **Sea:** enemy ships and convoys in the same sea province fight.
- Battles are fought every hour. Each hour does 1/24 of a day's damage.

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

## Health

- On land, a unit loses **55%** of the damage as health. At sea, ships lose all of it.
- Land units lose the same share of their equipment as of their health.
- At 0 health a unit is destroyed.

## Organization

- On land, a unit loses organization from the damage it takes, **plus** some of the attack its defense blocked. Even a well-defended unit wears down.
- Units usually run out of organization long before they run out of health.
- At **0 organization**:
  - a **defender** retreats to a neighbouring province its side holds, or is **destroyed** if it has nowhere to go;
  - an **attacker** calls off its attack.
- Offensives only send divisions with at least **30** organization.
- Organization doesn't lower damage. It decides who fights and who breaks.

Base organization by unit type:

| Unit type | Organization |
|---|---|
| Infantry | 100 |
| Motorized infantry | 100 |
| IFV | 80 |
| Destroyer | 80 |
| Armored car | 70 |
| Light tank | 60 |
| Submarine | 60 |
| Main battle tank | 50 |

Infantry research adds +5 per level to infantry, motorized infantry and IFVs. A convoy keeps the organization of the unit it carries.

## Recovering

| What | How fast | When |
|---|---|---|
| Organization | +2 per hour (48 a day) | The unit isn't in a front line and lost none that hour (the reserve recovers too) |
| Health | Up to 10% a day | On your own or a faction member's land, and in no battle. Costs manpower. |
| Equipment | Up to 10% a day from the stockpile | Same as health. The best models available are used first. |
| Ships | Up to 10% a day | In your own port. Costs manpower and a share of a stored ship of the same type. |

Divisions also swap old equipment for better models from the stockpile (up to 10% a day), when no unit is short of that equipment.
