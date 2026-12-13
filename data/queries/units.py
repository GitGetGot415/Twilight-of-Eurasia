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
from data.state_access import world_for


def occupied_provinces(map_data):
    """The provinces with units in them, in map order."""
    return [province for province in map_data.values() if province.get("units")]


def is_in_transport(unit):
    """Return True if this unit is currently aboard a convoy."""
    return isinstance(unit, dict) and "original_type" in unit


def get_base_unit_type(unit):
    """Return the underlying unit type, stripping any convoy wrapper."""
    if isinstance(unit, dict):
        return unit.get("original_type") or unit.get("type", "")
    if not isinstance(unit, str):
        return ""
    if unit.startswith("Convoy (") and unit.endswith(")"):
        return unit[len("Convoy ("):-1].strip() or unit
    return unit


def get_stored_unit_family(unit):
    """Return the settings family of a stored unit. A convoy uses the unit it carries.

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

    pct = unit.get("health", 1) / max(1, unit.get("max_health", 1))

    unit["type"] = f"Convoy ({base_type})"
    unit.update(_convoy_stats())
    unit["health"] = unit["max_health"] * pct


def set_unit_owner(unit, country_id, *, context=None):
    """Transfer a unit to another country."""
    unit["owner"] = country_id
    if context is not None:
        library = queries.get_unit_library(context)
        if _uses_infantry_research(library.get(get_base_unit_type(unit), {})):
            country = world_for(context).nation_data.get(country_id, {})
            bonuses = queries.get_infantry_research_bonuses(country, queries.get_tech_tree(context))
            apply_library_stats(unit, library, infantry_bonuses=bonuses)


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


#: BLANK shows no units at all.
UNIT_VIEW_FILTERS = ("LAND", "NAVAL", "BLANK")


DEFAULT_UNIT_VIEW_FILTER = "LAND"


def unit_map_stack_key(unit, *, context=None):
    """Keep map boxes separate by display domain."""
    return unit_display_domain(unit, context=context)


def can_view_unit_orders(unit, player_country):
    """Use the same order visibility for map arrows and mission badges."""
    return unit.get("owner") == player_country or player_country == "Spectator"


def unit_matches_view_filter(unit, view_filter, *, context=None):
    """Whether the unit belongs in the selected map view."""
    if view_filter not in UNIT_VIEW_FILTERS:
        raise ValueError(f"Unknown unit view filter: {view_filter}")
    return view_filter == unit_display_domain(unit, context=context)


def unit_group_domain(unit, *, context=None):
    """A unit keeps its branch while riding a convoy."""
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

    for key in ["original_type", "original_speed", "original_max_health", "original_max_org", "original_attack", "original_defense"]:
        if key in unit: del unit[key]


def refresh_unit_stats(context, *, country_id=None):
    """Apply base stats and research bonuses to units already on the map."""
    world = world_for(context)
    library = queries.get_unit_library(context)
    tech_tree = queries.get_tech_tree(context)
    bonuses = {}
    for province in world.map_data.values():
        for unit in province.get("units", []):
            owner = unit.get("owner")
            if country_id is not None and (
                owner != country_id or not _uses_infantry_research(library.get(get_base_unit_type(unit), {}))
            ):
                continue
            if owner not in bonuses:
                bonuses[owner] = queries.get_infantry_research_bonuses(world.nation_data.get(owner, {}), tech_tree)
            apply_library_stats(unit, library, infantry_bonuses=bonuses[owner])


def _uses_infantry_research(stats):
    return stats.get("metadata", {}).get("research", {}).get("tech") == "infantry_type"


def get_unit_training_days(stats, infantry_bonuses):
    saved = infantry_bonuses.get("training_days_saved", 0) if _uses_infantry_research(stats) else 0
    return max(1, stats.get("training_days", 1) - saved)


def library_unit_stats(stats, *, infantry_bonuses=None):
    """Return the combat fields a unit record copies from its library entry."""
    result = {"max_health": stats.get("health", c.DEFAULT_UNIT_HP),
              "attack": stats.get("attack", c.DEFAULT_UNIT_ATK),
              "defense": stats.get("defense", c.DEFAULT_UNIT_DEF),
              "speed": stats.get("speed", c.DEFAULT_UNIT_SPD)}
    if "max_org" in stats:
        result["max_org"] = stats["max_org"]
    if infantry_bonuses and _uses_infantry_research(stats):
        result["max_org"] += infantry_bonuses.get("organization", 0)
        if stats["metadata"]["family"] != equipment.IFV_FAMILY:
            result["max_health"] += infantry_bonuses.get("soldier_health", 0)
            result["attack"] += infantry_bonuses.get("soldier_attack", 0)
    return result


def _convoy_stats():
    stats = {"health": c.CONVOY_MAX_HP, "attack": c.CONVOY_ATK, "defense": c.CONVOY_DEF, "speed": c.CONVOY_SPEED}
    return {**library_unit_stats(stats), "naval_unit": True}


def apply_library_stats(unit, unit_library, *, infantry_bonuses=None):
    """Set a unit's combat stats from the unit library and keep its health fraction.

    Library entries supply the base stats. Unit records hold the effective
    values and refresh after ownership, research, or unit type changes, and on load.
    A convoy takes its own stats from the shared constants and keeps
    the carried unit's library stats in its original_* fields.
    Return False for a type that is not in the library, and leave the unit unchanged.
    """
    unit_type = unit.get("type", "")
    convoy = unit_type.startswith("Convoy (")
    stats = unit_library.get(unit.get("original_type") if convoy else unit_type)
    if stats is None:
        return False
    old_max = unit.get("max_health")
    old_max_org = unit.get("max_org")
    values = library_unit_stats(stats, infantry_bonuses=infantry_bonuses)
    if convoy:
        unit.update({"original_" + field: value for field, value in values.items()})
        values = {**_convoy_stats(), "max_org": values["max_org"]}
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


def unit_movement_speed(unit, *, disembarked=False):
    """Effective speed rating, including truck coverage when on land."""
    speed = unit.get("original_speed" if disembarked else "speed", c.DEFAULT_UNIT_SPD)
    trucks = unit.get("equipment_requirements", {}).get(equipment.TRUCKS)
    if trucks and (disembarked or not is_in_transport(unit)):
        coverage = min(1, unit["equipment"].get(equipment.TRUCKS, 0) / trucks[1])
        foot_speed = min(speed, 1)
        return foot_speed + (speed - foot_speed) * coverage
    return speed
