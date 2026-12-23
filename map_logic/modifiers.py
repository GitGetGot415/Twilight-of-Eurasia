"""National modifiers and daily political power updates."""

import data.constants as c
from data import queries
from data.state_access import world_for


def add_modifier(country, modifier_id, stats, days=None, *, remove_at_war=False):
    """Attach or refresh a timed or permanent national modifier."""
    if not isinstance(country, dict) or not isinstance(modifier_id, str) or not modifier_id.strip():
        return "Modifier is unavailable."
    clean_stats = {}
    for stat, amount in (stats or {}).items():
        if stat not in c.NATIONAL_MODIFIER_STATS:
            return f"Unknown modifier stat: {stat}."
        clean_stats[stat] = float(amount)
    if not clean_stats:
        return "Modifier needs at least one stat."
    duration = int(days) if days and int(days) > 0 else None
    modifier_id = modifier_id.strip()
    if remove_at_war and country.get("at_war_with"):
        return remove_modifier(country, modifier_id)
    entry = {
        "stats": clean_stats,
        "days_remaining": duration,
    }
    if remove_at_war:
        entry["remove_at_war"] = True
    country.setdefault("modifiers", {})[modifier_id] = entry
    return ""


def remove_modifier(country, modifier_id):
    """Ensure a national modifier is absent from a country."""
    if not isinstance(country, dict):
        return "Country is unavailable."
    modifiers = country.get("modifiers")
    if isinstance(modifiers, dict):
        modifiers.pop(modifier_id, None)
        if not modifiers:
            country.pop("modifiers", None)
    return ""


def remove_wartime_modifiers(country):
    """Remove national modifiers marked for removal when the country is at war."""
    for modifier_id, entry in list(country.get("modifiers", {}).items()):
        if entry.get("remove_at_war"):
            remove_modifier(country, modifier_id)


def grant_political_power(country, amount):
    """Add or subtract political power on a country."""
    if not isinstance(country, dict):
        return "Country is unavailable."
    country["political_power"] = country.get("political_power", 0.0) + float(amount)
    return ""


def tick_day(context):
    """Apply daily political power gain and tick down timed national modifiers."""
    world = world_for(context)
    for country_id in sorted(queries.get_living_nations(world.map_data)):
        country = world.nation_data.get(country_id)
        if not isinstance(country, dict):
            continue
        country["political_power"] = country.get("political_power", 0.0) + queries.get_political_power_income(country)["total"]
        modifiers = country.get("modifiers")
        if not isinstance(modifiers, dict):
            continue
        expired = []
        for mod_id, entry in modifiers.items():
            remaining = entry.get("days_remaining")
            if remaining is None:
                continue
            remaining -= 1
            if remaining <= 0:
                expired.append(mod_id)
            else:
                entry["days_remaining"] = remaining
        for mod_id in expired:
            modifiers.pop(mod_id, None)
        if not modifiers:
            country.pop("modifiers", None)


#: Stats that forbid something while above 0, shown by name alone.
BLOCKING_STATS = ("unit_disband_blocked", "unit_training_blocked", "puppet_creation_blocked")


def format_stat_change(stat, value):
    """Compact human-readable description for one modifier stat."""
    label = c.NATIONAL_MODIFIER_STATS.get(stat, stat)
    amount = float(value)
    if stat == "pp_gain":
        return f"{amount:+g} {label}"
    if stat in BLOCKING_STATS and amount > 0:
        return label
    return f"{amount:+.0%} {label}"


def validate_country_state(world):
    """Validate optional political power and modifier data on loaded nations."""
    for country_id, country in world.nation_data.items():
        if not isinstance(country, dict):
            continue
        pp = country.get("political_power", 0.0)
        if isinstance(pp, bool) or not isinstance(pp, (int, float)):
            raise ValueError(f"{country_id}: Invalid Political Power.")
        modifiers = country.get("modifiers", {})
        if not isinstance(modifiers, dict):
            raise ValueError(f"{country_id}: Invalid modifiers.")
        for mod_id, entry in modifiers.items():
            if not isinstance(mod_id, str) or not mod_id.strip() or not isinstance(entry, dict):
                raise ValueError(f"{country_id}: Invalid modifier entry.")
            stats = entry.get("stats", {})
            if not isinstance(stats, dict) or any(
                stat not in c.NATIONAL_MODIFIER_STATS or isinstance(val, bool) or not isinstance(val, (int, float))
                for stat, val in stats.items()
            ):
                raise ValueError(f"{country_id}: Invalid modifier stats for {mod_id}.")
            days = entry.get("days_remaining")
            if days is not None and (type(days) is not int or days < 1):
                raise ValueError(f"{country_id}: Invalid modifier duration for {mod_id}.")
            if type(entry.get("remove_at_war", False)) is not bool:
                raise ValueError(f"{country_id}: Invalid Remove at War setting for {mod_id}.")
