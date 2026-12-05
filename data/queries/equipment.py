"""Equipment models, division requirements, and shared stockpile accounting."""

from collections import Counter
from dataclasses import dataclass

from data import queries


RIFLES = "Rifles"
TRUCKS = "Trucks"
ARMORED_VEHICLES = "Armored vehicles"
TANKS = "Tanks"
VEHICLE_SLOTS = {
    "Infantry Fighting Vehicle Type": ARMORED_VEHICLES,
    "Armored Car": ARMORED_VEHICLES,
    "Light Tank": TANKS,
    "Main Battle Tank": TANKS,
}
_default_catalog = None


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
        if meta.get("family") == "Infantry Type":
            tier = meta["tier_order"]
            model = f"{RIFLES}|{name}"
            rifles[tier] = model
            products[model] = Product(RIFLES, f"Rifles {meta.get('tier_label', tier)}",
                                      stats["cost"] / 100, max(1, stats["attack"]), name, tier)
    if not rifles:
        rifles[0] = RIFLES
        products[RIFLES] = Product(RIFLES, RIFLES, 12.6, 1, "")
    products[TRUCKS] = Product(TRUCKS, TRUCKS, 21, 1, "")

    for name, stats in library.items():
        meta = stats.get("metadata", {})
        family = meta.get("family")
        if stats.get("naval_unit"):
            products[name] = Product("", meta.get("display_name", name), stats.get("cost", 0), 1, name)
            continue
        if family in ("Convoy", "Truck") or name in ("Convoy", "Truck"):
            continue
        tier = meta.get("tier_order", 0)
        rifle = rifles[max((year for year in rifles if year <= tier), default=min(rifles))]
        requirements = {}
        slot = VEHICLE_SLOTS.get(family)
        if slot is None or family == "Infantry Fighting Vehicle Type":
            requirements[RIFLES] = (rifle, 100)
        if family == "Motorized Infantry Type":
            requirements[TRUCKS] = (TRUCKS, 30)
        if slot:
            model = f"{slot}|{name}"
            cost = max(1, stats["cost"] - (100 * products[rifle].cost if RIFLES in requirements else 0))
            products[model] = Product(slot, meta.get("display_name", name), cost / 30,
                                      max(1, stats["attack"]), name, tier)
            requirements[slot] = (model, 30)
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
    mixed = RIFLES in requirements and ARMORED_VEHICLES in requirements
    for slot, (preferred, needed) in requirements.items():
        if slot == TRUCKS:
            continue
        weight = (0.25 if slot == RIFLES else 0.75) if mixed else 1.0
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


def supply(inventory, requirements, stockpile, models, rate=1.0):
    """Fill each shortage independently using the best compatible gear available."""
    counts = quantities(inventory)
    for slot, (_preferred, needed) in requirements.items():
        missing = min(needed * rate, needed - counts[slot])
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
