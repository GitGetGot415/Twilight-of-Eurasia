"""Unit instances: stats refresh, owner changes, health loss, view filters, and settings families."""


import data.constants as c
from data.queries.unit_info import (
    get_formatted_division_name,
    get_ordinal,
    is_naval_unit,
    unit_display_domain,
)
from data import queries
from data.queries import equipment


def is_in_transport(unit):
    """Return True if this unit is currently converted into a Convoy or Truck."""
    if not isinstance(unit, dict):
        return False
    if unit.get("transport_mode"):
        return True
    return "original_type" in unit or unit.get("type", "").startswith(("Convoy (", "Truck ("))


def get_base_unit_type(unit):
    """Return the underlying unit type, stripping any Convoy/Truck transport wrapper."""
    if isinstance(unit, str):
        if unit.startswith(("Convoy (", "Truck (")) and unit.endswith(")"):
            inner = unit[unit.find("(") + 1:-1].strip()
            return inner if inner else unit
        return unit
    if not isinstance(unit, dict):
        return ""
    if "original_type" in unit and unit["original_type"]:
        return unit["original_type"]
    t = unit.get("type", "")
    if t.startswith(("Convoy (", "Truck (")) and t.endswith(")"):
        inner = t[t.find("(") + 1:-1].strip()
        return inner if inner else t
    return t


def get_stored_unit_family(unit):
    """Return the settings family of a stored unit. A Convoy or Truck uses the unit it carries.

    This reads the complete default library. A world's active library omits disabled families,
    and a name alone gives the wrong family for stage names such as "Flintlock Infantry I".
    """
    unit_type = get_base_unit_type(unit)
    return queries.get_base_item_name(unit_type)


def remove_units_of_families(province, families):
    """Exclude unavailable units, including any payload carried by a transport."""
    province["units"] = [unit for unit in province.get("units", [])
                         if get_stored_unit_family(unit) not in families]


def generate_unit_custom_name(unit, unit_counters, *, context=None):
    """Generates a dynamic custom name for a unit based on its type and country count."""
    owner = unit.get("owner", "Unclaimed")
    unit_type = unit.get("type", "Infantry")
    
    label = queries.get_unit_metadata(unit_type, context=context).get("division_suffix", "")
    suffix = f" ({label})" if label else ""

    # Clean up the base name using our new unified string parser
    base_name = get_formatted_division_name(unit_type, context=context)
    
    # Track count per owner per base type
    count = unit_counters.setdefault(owner, {}).get(base_name, 0) + 1
    unit_counters[owner][base_name] = count
    
    ordinal = get_ordinal(count)
    return f"{ordinal} {base_name}{suffix}"


def build_active_unit_counters(map_data, *, context=None):
    """Sweeps the map and returns a dictionary of current unit counts for accurate naming."""
    unit_counters = {}
    for prov in map_data.values():
        for unit in prov.get("units", []):
            owner = unit.get("owner", "Unclaimed")
            base_name = get_formatted_division_name(unit.get("type", "Infantry"), context=context)
            unit_counters.setdefault(owner, {})[base_name] = unit_counters.setdefault(owner, {}).get(base_name, 0) + 1
    return unit_counters


# i don't know if this would really count as a query...
def embark_unit(unit, *, context=None):
    """Put a land unit aboard a convoy, remembering its original stats."""
    base_type = get_base_unit_type(unit)
    if unit.get("naval_unit") or is_in_transport(unit) or is_naval_unit(base_type, context=context):
        return

    unit["original_type"] = base_type
    unit["original_speed"] = unit.get("speed", 1)
    unit["original_max_health"] = unit.get("max_health", c.DEFAULT_UNIT_HP)
    unit["original_max_org"] = unit_max_org(unit)
    unit["original_attack"] = unit.get("attack", c.DEFAULT_UNIT_ATK)
    unit["original_defense"] = unit.get("defense", c.DEFAULT_UNIT_DEF)
    unit["transport_mode"] = "convoy"

    pct = unit.get("health", 1) / max(1, unit.get("max_health", 1))

    unit["type"] = f"Convoy ({base_type})"
    nation_data = queries.context_nation_data(context)
    unit.update(_transport_stats("Convoy", nation_data, unit.get("owner")))
    unit["health"] = unit["max_health"] * pct


def set_unit_owner(unit, country_id, *, context=None):
    """Transfer a unit to another country."""
    unit["owner"] = country_id


def unit_max_org(unit):
    """Maximum organization for a unit instance."""
    if "max_org" in unit:
        return unit["max_org"]
    return queries.get_unit_library()[get_base_unit_type(unit)]["max_org"]


def unit_org(unit):
    """Current organization for a unit instance (full max_org when omitted)."""
    return unit.get("org", unit_max_org(unit))


def apply_unit_health_loss(unit, damage):
    """Take up to damage off a unit's health and return the health lost."""
    health = max(0, unit.get("health", 0))
    loss = min(health, max(0, damage))
    unit["health"] = health - loss
    return loss


UNIT_VIEW_FILTERS = ("LAND", "NAVAL")


DEFAULT_UNIT_VIEW_FILTER = "LAND"


def unit_map_stack_key(unit, *, context=None):
    """Keep map boxes separate by display domain."""
    return unit_display_domain(unit, context=context)


def can_view_unit_orders(unit, player_country, viewing_ai_moves=False):
    """Use the same order visibility for map arrows and mission badges."""
    return (unit.get("owner") == player_country or player_country == "Spectator"
            or viewing_ai_moves)


def unit_matches_view_filter(unit, view_filter, *, context=None):
    """Whether the unit belongs in the selected map view."""
    if view_filter not in UNIT_VIEW_FILTERS:
        raise ValueError(f"Unknown unit view filter: {view_filter}")
    return view_filter == unit_display_domain(unit, context=context)


def unit_group_domain(unit, *, context=None):
    """A unit keeps its branch while riding a convoy or truck."""
    return "NAVAL" if is_naval_unit(get_base_unit_type(unit), context=context) else "LAND"


def revert_transport(unit, *, context=None):
    """Reverts a transport (like a Convoy) back to its original unit type."""
    if not is_in_transport(unit):
        return

    base_type = get_base_unit_type(unit)
    pct = unit.get("health", 1) / max(1, unit.get("max_health", 1))

    unit["type"] = base_type
    unit["speed"] = unit.get("original_speed", 1)
    unit["max_health"] = unit.get("original_max_health", c.DEFAULT_UNIT_HP)
    if "original_max_org" in unit:
        unit["max_org"] = unit["original_max_org"]
    unit["attack"] = unit.get("original_attack", c.DEFAULT_UNIT_ATK)
    unit["defense"] = unit.get("original_defense", c.DEFAULT_UNIT_DEF)

    unit["health"] = unit["max_health"] * pct
    unit["naval_unit"] = is_naval_unit(unit["type"], context=context)
    unit.pop("transport_mode", None)

    for key in ["original_type", "original_speed", "original_max_health", "original_max_org", "original_attack", "original_defense"]:
        if key in unit: del unit[key]


def refresh_unit_stats(map_data, nation_data, unit_library, owners=None):
    """Apply library stats to every map unit.

    Runs on load for every unit. The politics step limits refreshes to affected owners.
    """
    units = [unit for province in map_data.values() for unit in province.get("units", [])]
    for unit in units:
        if owners is None or unit.get("owner") in owners:
            apply_library_stats(unit, unit_library, nation_data)


def library_unit_stats(stats, health_multiplier=1.0):
    """Return the combat fields a unit record copies from its library entry."""
    health = stats.get("health", c.DEFAULT_UNIT_HP)
    result = {"max_health": health if health_multiplier == 1.0 or health <= 0 else max(1, round(health * health_multiplier)),
              "attack": stats.get("attack", c.DEFAULT_UNIT_ATK),
              "defense": stats.get("defense", c.DEFAULT_UNIT_DEF),
              "speed": stats.get("speed", c.DEFAULT_UNIT_SPD)}
    if "max_org" in stats:
        result["max_org"] = stats["max_org"]
    return result


def country_unit_stats(stats, nation_data, owner, *, transport=False):
    """Derive effective record stats from the library or a transport's own base stats."""
    return library_unit_stats(stats)


def _transport_stats(carrier, nation_data, owner):
    naval = carrier == "Convoy"
    if naval:
        stats = {"health": c.CONVOY_MAX_HP, "attack": c.CONVOY_ATK, "defense": c.CONVOY_DEF,
                 "speed": c.CONVOY_SPEED, "naval_unit": True}
    else:
        stats = {"health": c.TRUCK_MAX_HP, "attack": c.TRUCK_ATK, "defense": c.TRUCK_DEF, "speed": 1}
    return {**country_unit_stats(stats, nation_data, owner, transport=True), "naval_unit": naval}


def apply_library_stats(unit, unit_library, nation_data=None):
    """Set a unit's combat stats from the unit library and keep its health fraction.

    Library entries supply the base stats. Unit records hold the effective
    values and refresh on load, type changes, and relevant politics changes.
    With ``nation_data``, Quality and active policies modify the combat stats.
    A Convoy or Truck takes its own stats from the shared constants and keeps
    the carried unit's library stats in its original_* fields.
    Return False for a type that is not in the library, and leave the unit unchanged.
    """
    unit_type = unit.get("type", "")
    carrier = next((name for name in ("Convoy", "Truck") if unit_type.startswith(name + " (")), None)
    stats = unit_library.get(unit.get("original_type") if carrier else unit_type)
    if stats is None:
        return False
    old_max = unit.get("max_health")
    old_max_org = unit.get("max_org")
    owner = unit.get("owner")
    values = country_unit_stats(stats, nation_data, owner)
    if carrier:
        unit.update({"original_" + field: value for field, value in values.items()})
        values = {**_transport_stats(carrier, nation_data, owner), "max_org": values["max_org"]}
    else:
        values["naval_unit"] = bool(stats.get("naval_unit", False))
    # Rescale only a changed maximum. Repeated loads keep exact health values.
    if "health" not in unit:
        unit["health"] = values["max_health"]
    elif values["max_health"] != old_max:
        unit["health"] = values["max_health"] * unit["health"] / max(1, old_max or 1)
    if "org" in unit:
        if old_max_org and values["max_org"] != old_max_org:
            unit["org"] = min(values["max_org"], values["max_org"] * unit["org"] / old_max_org)
        if unit["org"] >= values["max_org"]:
            del unit["org"]
    unit.update(values)
    return True


def get_best_unit(units, sort_keys):
    """Generic helper to find the unit with the highest combination of given stats."""
    if not units:
        return None
    # Tuple sorting automatically evaluates primary, secondary, and tertiary keys dynamically
    return max(units, key=lambda u: tuple(u.get(key, 0) for key in sort_keys))


def get_best_unit_by_defense_then_attack_then_speed(units): return get_best_unit(units, ["defense", "attack", "speed"])


def unit_movement_speed(unit):
    """Provinces a unit walks in a day."""
    speed = unit.get("speed", c.DEFAULT_UNIT_SPD)
    trucks = unit.get("equipment_requirements", {}).get(equipment.TRUCKS)
    if trucks and not is_in_transport(unit):
        coverage = min(1, unit["equipment"].get(equipment.TRUCKS, 0) / trucks[1])
        foot_speed = min(speed, 1)
        return foot_speed + (speed - foot_speed) * coverage
    return speed
