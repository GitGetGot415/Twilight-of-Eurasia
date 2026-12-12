"""Equipment models, division requirements, and shared stockpile accounting."""

from collections import Counter
from dataclasses import dataclass

from data import queries


# ==========================================
# EQUIPMENT CONFIGURATION
# ==========================================

RIFLES = "Rifles"
TRUCKS = "Trucks"
IFVS = "IFVs"
ARMORED_CARS = "Armored cars"
TANKS = "Tanks"

# Unit families that supply rifle tiers or are excluded from division templates.
RIFLE_SOURCE_FAMILY = "Infantry Type"
IFV_FAMILY = "Infantry Fighting Vehicle Type"

# Unit definitions: tier years, manpower cost, and per-family base stats + per-tier step.
UNIT_TIERS = (1990, 1992, 1994, 1996, 1998, 2000)
# Model years are part of the unit IDs. The research dates can be edited independently.
INFANTRY_UNIT_TIERS = tuple(range(UNIT_TIERS[0], UNIT_TIERS[-1] + 1))
UNIT_MANPOWER_COST = 10000
UNIT_FAMILIES = {
    "Infantry Type": {
        "health": (2000, 200),
        "attack": (250, 50),
        "defense": (0, 0),
        "org": 100,
        "speed": 1,
        "training_days": 60,
        "naval_unit": False,
        "tech": "infantry_type",
        "settings_family": "Infantry",
        "production_group": "Infantry",
    },
    "Motorized Infantry Type": {
        "health": (2000, 200),
        "attack": (250, 50),
        "defense": (0, 0),
        "org": 100,
        "speed": 2,
        "training_days": 60,
        "naval_unit": False,
        "tech": "infantry_type",
        "settings_family": "Motorized Infantry",
        "production_group": "Infantry",
    },
    "Infantry Fighting Vehicle Type": {
        "health": (2000, 200),
        "attack": (500, 100),
        "defense": (300, 20),
        "org": 80,
        "speed": 2,
        "training_days": 80,
        "naval_unit": False,
        "tech": "infantry_type",
        "settings_family": "Infantry Fighting Vehicle",
        "production_group": "Armored",
    },
    "Armored Car": {
        "health": (3000, 200),
        "attack": (1000, 100),
        "defense": (250, 10),
        "org": 70,
        "speed": 4,
        "training_days": 80,
        "naval_unit": False,
        "tech": "armored_car",
        "settings_family": "Armored Car",
        "production_group": "Armored",
    },
    "Light Tank": {
        "health": (5000, 200),
        "attack": (2000, 100),
        "defense": (250, 10),
        "org": 60,
        "speed": 3,
        "training_days": 100,
        "naval_unit": False,
        "tech": "light_tank",
        "settings_family": "Light Tank",
        "production_group": "Tanks",
    },
    "Main Battle Tank": {
        "health": (10000, 1000),
        "attack": (4000, 200),
        "defense": (500, 20),
        "org": 50,
        "speed": 2,
        "training_days": 120,
        "naval_unit": False,
        "tech": "main_battle_tank",
        "settings_family": "Main Battle Tank",
        "production_group": "Tanks",
    },
    "Destroyer": {
        "health": (12000, 200),
        "attack": (4000, 200),
        "defense": (650, 10),
        "org": 80,
        "speed": 1,
        "training_days": 120,
        "naval_unit": True,
        "tech": "destroyer",
        "settings_family": "Destroyer",
        "production_group": "Navy",
    },
    "Submarine": {
        "health": (6000, 100),
        "attack": (2000, 100),
        "defense": (0, 0),
        "org": 60,
        "speed": 1,
        "training_days": 120,
        "naval_unit": True,
        "tech": "submarine",
        "settings_family": "Submarine",
        "production_group": "Navy",
    },
}

VEHICLE_SLOTS = {
    IFV_FAMILY: IFVS,
    "Armored Car": ARMORED_CARS,
    "Light Tank": TANKS,
    "Main Battle Tank": TANKS,
}

# Equipment counts required per division, and cost per item/ship (constant across all year/level variants of a family).
RIFLES_PER_DIVISION = 1000
TRUCKS_PER_DIVISION = 100
VEHICLES_PER_DIVISION = 100
RIFLE_COST = 1
TRUCK_COST = 20
VEHICLE_COSTS = {
    IFV_FAMILY: 40,
    "Armored Car": 60,
    "Light Tank": 80,
    "Main Battle Tank": 120,
}
NAVAL_COSTS = {
    "Destroyer": 10000,
    "Submarine": 6000,
}

# Combat readiness weights when a division carries both rifles and armored vehicles.
MIXED_RIFLE_WEIGHT = 0.25
MIXED_ARMOR_WEIGHT = 0.75

_default_catalog = None


def build_unit_library(tech_tree):
    """Build the equipment models and carry each infantry benefit into later tiers."""
    library = {}
    infantry_effects = tech_tree.get("infantry_type", {}).get("level_effects", {})
    for family, cfg in UNIT_FAMILIES.items():
        prefix = family if family.endswith(" Type") else f"{family} Type"
        h_base, h_step = cfg["health"]
        a_base, a_step = cfg["attack"]
        d_base, d_step = cfg["defense"]
        infantry = cfg["tech"] == "infantry_type"
        soldier = infantry and family != IFV_FAMILY
        tiers = INFANTRY_UNIT_TIERS if infantry else UNIT_TIERS
        step_spacing = 2 if infantry else 1
        bonuses = Counter()
        for i, year in enumerate(tiers):
            name = f"{prefix} {year}"
            level = i + 1
            if infantry:
                req = {"tech": cfg["tech"], "level": level}
                bonuses.update(infantry_effects.get(str(level), {}))
            else:
                req = {"tech": cfg["tech"], "year": year}
            health_bonus = bonuses["soldier_health"] if soldier else 0
            attack_bonus = bonuses["soldier_attack"] if soldier else 0
            library[name] = {
                "health": h_base + h_step * i // step_spacing + health_bonus,
                "attack": a_base + a_step * i // step_spacing + attack_bonus,
                "defense": d_base + d_step * i // step_spacing,
                "max_org": cfg["org"] + bonuses["organization"],
                "speed": cfg["speed"],
                "cost_manpower": UNIT_MANPOWER_COST,
                "training_days": max(1, cfg["training_days"] - bonuses["training_days_saved"]),
                "naval_unit": cfg["naval_unit"],
                "order": {},
                "metadata": {
                    "family": family,
                    "tier_order": year,
                    "display_name": name,
                    "research": dict(req),
                    "requirements": [dict(req)],
                    "tier_kind": "stage",
                    "tier_label": str(year),
                    "division_suffix": str(year),
                    "recruitment": {"coastal": cfg["naval_unit"]},
                    "settings_family": cfg["settings_family"],
                    "production_group": cfg["production_group"],
                },
            }
    return library


@dataclass(frozen=True)
class Product:
    slot: str
    label: str
    cost: float
    power: float
    source: str
    tier: int = 0


def catalog(library):
    """Return products and the preferred equipment for each trainable unit."""
    global _default_catalog
    defaults = queries.get_unit_library()
    runtime = getattr(library, "runtime_rules", None)
    if runtime is not None and "equipment" in runtime.indexes:
        return runtime.indexes["equipment"]
    if library is defaults and _default_catalog is not None and _default_catalog[0] is defaults:
        return _default_catalog[1]
    products, templates = {}, {}
    rifles = {}
    for name, stats in (defaults | library).items():
        meta = stats.get("metadata", {})
        if meta.get("family") == RIFLE_SOURCE_FAMILY:
            tier = meta["tier_order"]
            model = f"{RIFLES}|{name}"
            rifles[tier] = model
            products[model] = Product(RIFLES, f"Rifles {meta.get('tier_label', tier)}",
                                      RIFLE_COST, max(1, stats["attack"]), name, tier)
    products[TRUCKS] = Product(TRUCKS, TRUCKS, TRUCK_COST, 1, "")

    for name, stats in library.items():
        meta = stats.get("metadata", {})
        family = meta.get("family")
        if stats.get("naval_unit"):
            products[name] = Product("", meta.get("display_name", name), NAVAL_COSTS.get(family, 0), 1, name)
            continue
        if "Convoy" in (family, name):
            continue
        tier = meta.get("tier_order", 0)
        rifle = rifles[max((year for year in rifles if year <= tier), default=min(rifles))]
        requirements = {RIFLES: (rifle, RIFLES_PER_DIVISION)}
        slot = VEHICLE_SLOTS.get(family)
        if family != RIFLE_SOURCE_FAMILY:
            requirements[TRUCKS] = (TRUCKS, TRUCKS_PER_DIVISION)
        if slot:
            model = f"{slot}|{name}"
            products[model] = Product(slot, meta.get("display_name", name), VEHICLE_COSTS.get(family, 0),
                                      max(1, stats["attack"]), name, tier)
            requirements[slot] = (model, VEHICLES_PER_DIVISION)
        templates[name] = requirements

    result = products, templates
    if runtime is not None:
        runtime.indexes["equipment"] = result
    elif library is defaults:
        _default_catalog = defaults, result
    return result


def available_products(library, research, *, context=None):
    products, templates = catalog(library)
    unlocked = set()
    for name in library:
        if not queries.is_unit_unlocked(name, research, library, context=context):
            continue
        if name in templates:
            unlocked.update(model for model, _quantity in templates[name].values())
        elif name in products:
            unlocked.add(name)
    return {name: product for name, product in products.items() if name in unlocked and product.cost > 0}


def unit_cost(unit_type, library=None):
    products, templates = catalog(queries.get_unit_library() if library is None else library)
    if unit_type in templates:
        return sum(products[model].cost * qty for model, qty in templates[unit_type].values())
    product = products.get(unit_type)
    return product.cost if product else 0


def slot_for(model):
    return model.split("|", 1)[0]


def quantities(inventory):
    counts = Counter()
    for model, amount in inventory.items():
        counts[slot_for(model)] += amount
    return counts


def fit_unit(unit, unit_type, library):
    """Equip a scenario unit or a newly created division at full strength."""
    requirements = catalog(library)[1].get(unit_type)
    if requirements is not None:
        unit["equipment_requirements"] = requirements
        unit["equipment"] = {model: count for model, count in requirements.values()}


def health_share(unit):
    maximum = unit.get("max_health") or 1
    return max(0.0, min(1.0, unit.get("health", 0) / maximum))


def readiness(unit, library):
    """Return weapon coverage and the average quality of the weapons present."""
    requirements = unit.get("equipment_requirements")
    if not requirements:
        return 1.0, 1.0
    products = catalog(library)[0]
    counts = quantities(unit["equipment"])
    coverage = power = total_weight = 0.0
    mixed = RIFLES in requirements and any(slot in requirements for slot in VEHICLE_SLOTS.values())
    for slot, (preferred, needed) in requirements.items():
        if slot == TRUCKS:
            continue
        weight = (MIXED_RIFLE_WEIGHT if slot == RIFLES else MIXED_ARMOR_WEIGHT) if mixed else 1.0
        total_weight += weight
        coverage += weight * min(1, counts[slot] / needed)
        preferred_power = products[preferred].power if preferred in products else 1
        power += weight * sum(amount * (products[model].power if model in products else preferred_power)
                              for model, amount in unit["equipment"].items() if slot_for(model) == slot
                              ) / (needed * preferred_power)
    if not coverage:
        return (0.0, 1.0) if total_weight else (1.0, 1.0)
    return coverage / total_weight, power / coverage


def lose_equipment(unit, share):
    """Lose a share of the required loadout, divided among the models carried."""
    requirements = unit.get("equipment_requirements")
    if not requirements or share <= 0:
        return
    inventory = unit["equipment"]
    counts = quantities(inventory)
    # Replace the mapping so shallow copies used by combat forecasts stay isolated.
    unit["equipment"] = {
        model: amount * max(0, 1 - requirements[slot_for(model)][1] * share / counts[slot_for(model)])
        for model, amount in inventory.items() if amount > 0
    }


def supply(inventory, requirements, stockpile, models, rate=1.0, *, slot_rates=None):
    """Fill each shortage independently using the best compatible gear available."""
    counts = quantities(inventory)
    slot_rates = slot_rates or {}
    for slot, (_preferred, needed) in requirements.items():
        missing = min(needed * slot_rates.get(slot, rate), needed - counts[slot])
        if missing <= 1e-9:
            continue
        for model in models.get(slot, ()):
            amount = min(missing, stockpile.get(model, 0))
            if amount > 1e-9:
                inventory[model] = inventory.get(model, 0) + amount
                stockpile[model] -= amount
                missing -= amount
            if missing <= 1e-9:
                break


def models_by_slot(products):
    models = {}
    for name, product in sorted(products.items(), key=lambda item: (-item[1].power, -item[1].cost)):
        if product.slot:
            models.setdefault(product.slot, []).append(name)
    return models


def improve(unit, stockpile, models, products, rate):
    """Exchange field equipment for better models with gear left over after supply."""
    inventory = unit["equipment"]
    for slot, (_, required) in unit["equipment_requirements"].items():
        budget = required * rate
        for old in tuple(inventory):
            if slot_for(old) != slot or old not in products:
                continue
            for new in models.get(slot, ()):
                if products[new].power <= products[old].power or budget <= 1e-9:
                    break
                if products[new].tier <= products[old].tier:
                    continue
                amount = min(budget, inventory[old], stockpile.get(new, 0))
                if amount <= 1e-9:
                    continue
                inventory[old] -= amount
                inventory[new] = inventory.get(new, 0) + amount
                stockpile[new] -= amount
                stockpile[old] = stockpile.get(old, 0) + amount
                budget -= amount


def shortages(units, queue, templates, stockpile):
    """Count unmet draft and field demand after national stocks."""
    demand = Counter()
    for entry in units:
        counts = quantities(entry.get("equipment", {}))
        requirements = entry.get("equipment_requirements", {})
        for slot, (_, required) in requirements.items():
            demand[slot] += max(0, required - counts[slot])
    for item in queue:
        counts = quantities(item.get("equipment", {}))
        for slot, (_, required) in templates.get(item["unit"], {}).items():
            demand[slot] += max(0, required - counts[slot])
    demand.subtract(quantities(stockpile))
    return +demand
