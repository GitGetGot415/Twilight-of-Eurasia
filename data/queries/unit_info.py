"""What a unit type is: names, groups, research requirements, and tiers."""

from bisect import bisect_left
import sys
from data.state_access import world_for
from data.runtime_rules import ActiveLibrary, for_world
from data import queries


def invalidate_unit_metadata():
    """Discard unit indexes and any loaded art-name resolutions after content edits."""
    global _UNIT_RESEARCH_INDEX_CACHE
    _UNIT_RESEARCH_INDEX_CACHE = None
    symbols = sys.modules.get("ui.rendering.symbol_loader")
    if symbols is not None:
        symbols.clear_caches()


def is_warship(unit_type, *, context=None):
    """Returns True if the unit is a combat naval vessel."""
    return is_naval_unit(unit_type, context=context) and not unit_type.startswith("Convoy")


def get_unit_metadata(unit_name, unit_library=None, *, context=None):
    """Read a unit's identity metadata. A convoy has fixed metadata."""
    library = queries.get_unit_library(context) if unit_library is None else unit_library
    if unit_name in library:
        return library[unit_name]["metadata"]
    if unit_name.startswith("Convoy"):
        return {"family": unit_name, "tier_order": 0, "research": {"tech": "infantry_type", "level": 0}}
    raise ValueError(f"Unknown unit type: {unit_name}.")


def get_base_unit_name(unit_name, unit_library=None, *, context=None):
    """Return the unit's family."""
    return queries.get_unit_metadata(unit_name, unit_library, context=context)["family"]


# Shorthand used by get_condensed_unit_name for tightly spaced displays such as the
# deployment queue and garrison rosters. "Type" is dropped outright since it's a redundant
# connector word before the year (e.g. "Infantry Type 1990" -> "Inf 1990").
CONDENSED_UNIT_NAME_WORDS = {
    "Type": "",
    "Motorized": "Mot",
    "Infantry": "Inf",
    "Armored": "Armd",
    "Light": "Lt",
    "Tank": "Tnk",
    "Destroyer": "Dstr",
    "Submarine": "Sub",
}


# Families shortened to an acronym, before the per-word substitution above.
CONDENSED_UNIT_NAME_PHRASES = {
    "Infantry Fighting Vehicle": "IFV",
    "Main Battle Tank": "MBT",
}


def get_condensed_unit_name(unit_name):
    """Shortens a unit name for space-constrained displays (deployment queue, production
    unit list, garrison rosters), e.g. 'Motorized Infantry Type 1990' -> 'Mot Inf 1990'.
    Everywhere else should keep showing the full name."""
    # A convoy wraps the carried unit's name in parens: "Convoy (Infantry Type 1990)".
    if unit_name.startswith("Convoy (") and unit_name.endswith(")"):
        return f"Convoy ({get_condensed_unit_name(unit_name[len('Convoy ('):-1])})"
    for phrase, short in CONDENSED_UNIT_NAME_PHRASES.items():
        unit_name = unit_name.replace(phrase, short)
    words = [CONDENSED_UNIT_NAME_WORDS.get(word, word) for word in unit_name.split(" ")]
    return " ".join(word for word in words if word)


# Production/research columns a unit family belongs to, in the order the UI shows them.
UNIT_GROUP_INFANTRY = "Infantry"


UNIT_GROUP_ARMORED = "Armored"


UNIT_GROUP_TANKS = "Tanks"


UNIT_GROUP_NAVY = "Navy"


UNIT_GROUPS = (UNIT_GROUP_INFANTRY, UNIT_GROUP_ARMORED, UNIT_GROUP_TANKS, UNIT_GROUP_NAVY)


def get_formatted_division_name(unit_type, *, context=None):
    """A unit's name without its year, plus "Division" for land units."""
    base_name = get_base_unit_name(unit_type, context=context).replace(" Type", "")
    return base_name if is_naval_unit(unit_type, context=context) else f"{base_name} Division"


def get_unit_research_requirement(unit_name, unit_library=None, *, context=None):
    """The (tech, level) that unlocks a unit."""
    research = queries.get_unit_metadata(unit_name, unit_library, context=context)["research"]
    tech = research["tech"]
    if "level" in research:
        return tech, research["level"]
    years = queries.get_tech_tree(context).get(tech, {}).get("years", [])
    return tech, bisect_left(years, research["year"]) + 1


def get_unit_icon_name(unit_name, unit_library=None, *, context=None):
    """The art the research screen shows for this unit: its tech level's
    "level_icons" entry, or else the unit's own name.

    Only a tech's own family uses its icons: Motorized Infantry unlocks with
    Infantry research but has no node there, so it keeps its own art."""
    tech, level = get_unit_research_requirement(unit_name, unit_library, context=context)
    info = queries.get_tech_tree(context).get(tech, {})
    name = info.get("display_name") or tech.replace("_", " ").title()
    if get_base_unit_name(unit_name, unit_library, context=context) != name:
        return unit_name
    return info.get("level_icons", {}).get(str(level), unit_name)


def is_unit_unlocked(unit_name, player_research, unit_library=None, *, context=None):
    """Returns True if player_research meets the requirement for this exact unit tier,
    independent of whether it's the group's currently-highest tier (see Custom production)."""
    if context is None and isinstance(unit_library, ActiveLibrary):
        context = unit_library
    tech, level = get_unit_research_requirement(unit_name, unit_library, context=context)
    return player_research.get(tech, 0) >= level


def get_unit_tier(unit_name, unit_library=None, *, context=None):
    """Read the active family's tier order without parsing a display name."""
    return queries.get_unit_metadata(unit_name, unit_library, context=context)["tier_order"]


_UNIT_RESEARCH_INDEX_CACHE = None


def get_unit_research_index(unit_library):
    """Families with their tiers and each tier's (tech, level) requirement, built once per schema.

    The library's names and the rules' contents detect in-place
    changes, not just replacement dictionaries. Retain the library itself to
    avoid recycled id() values. JSON refresh also discards the index. Sorted
    tiers are stable: equal-tier names retain the library's original priority.
    This is transient derived state and never enters a save or snapshot.
    """
    global _UNIT_RESEARCH_INDEX_CACHE
    context = unit_library if isinstance(unit_library, ActiveLibrary) else None
    schema = (
        tuple((name, repr(stats.get("metadata"))) for name, stats in unit_library.items()),
        tuple((key, tuple(info.get("years", ()))) for key, info in queries.get_tech_tree(context).items()),
    )
    indexes = for_world(context).indexes if context is not None else None
    cached = indexes.get("unit_research") if indexes is not None else _UNIT_RESEARCH_INDEX_CACHE
    if cached is not None and cached[0] is unit_library and cached[1] == schema:
        return cached[2]

    families = {}
    for name in unit_library:
        families.setdefault(get_base_unit_name(name, unit_library, context=context), []).append(
            (name, get_unit_tier(name, unit_library, context=context),
             get_unit_research_requirement(name, unit_library, context=context)))
    index = tuple(
        (base, tuple(sorted(tiers, key=lambda tier: tier[1], reverse=True)))
        for base, tiers in families.items()
    )
    if indexes is None:
        _UNIT_RESEARCH_INDEX_CACHE = (unit_library, schema, index)
    else:
        indexes["unit_research"] = (unit_library, schema, index)
    return index


def is_naval_unit(unit_type, *, context=None):
    """Checks if a unit is a naval unit based on its type name or unit library stats."""
    if unit_type.startswith("Convoy"):
        return True
    stats = queries.get_unit_library(context).get(unit_type, {})
    return stats.get("naval_unit", False)


def get_ordinal(n):
    """Returns the ordinal string for an integer."""
    if 11 <= (n % 100) <= 13:
        return str(n) + "th"
    return str(n) + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def unit_display_domain(unit, *, context=None):
    """Show convoys with land units and warships with naval units."""
    return "NAVAL" if is_warship(unit.get("type", ""), context=context) else "LAND"


def get_grouped_units(unit_library, by_family=True, unit_filter=None, *, context=None):
    """Buckets a unit library into its production groups.

    `by_family=True` lists each base class once (the production columns);
    False lists every individual tier (the custom-production picker).
    `unit_filter(name, stats)` drops units the caller doesn't want listed.
    """
    groups = {group: [] for group in UNIT_GROUPS}
    for name, stats in unit_library.items():
        if unit_filter and not unit_filter(name, stats):
            continue
        base = get_base_unit_name(name, unit_library, context=context)
        entry = base if by_family else name
        bucket = groups[stats["metadata"]["production_group"]]
        if entry not in bucket:
            bucket.append(entry)
    return groups


def province_for_order(context, province_id):
    world_state = world_for(context)
    if type(province_id) is not int or province_id not in world_state.id_to_province:
        raise ValueError("Unknown province in order.")
    return world_state.id_to_province[province_id]
