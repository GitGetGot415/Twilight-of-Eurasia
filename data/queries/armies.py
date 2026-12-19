"""Army groups, army symbols, defense-area orders, unit creation, and military and economic strength."""

from collections import Counter
import data.constants as c
import os
import random
import uuid
from data.state_access import world_for, session_for
from data.queries.combat_state import get_unit_combat_owner
from data.queries.units import library_unit_stats
from data.queries import movement
from data import map_files, queries
from data.queries import equipment


def create_unit_dict(unit_type, owner, unit_library, *, infantry_bonuses=None):
    """Generates a standard base unit dictionary to avoid redundant stat parsing."""
    stats = unit_library.get(unit_type, {})
    combat = library_unit_stats(stats, infantry_bonuses=infantry_bonuses)
    unit = {
        # Unlike Python's ``id()``, this survives save/load, tournament files,
        # and authoritative real-time snapshots.  UI selection remains local,
        # but persistent army rosters refer to this stable identity.
        "unit_id": uuid.uuid4().hex,
        "type": unit_type,
        "owner": owner,
        "health": combat["max_health"],
        "max_health": combat["max_health"],
        "max_org": combat["max_org"],
        "speed": combat["speed"],
        "attack": combat["attack"],
        "defense": combat["defense"],
        "naval_unit": bool(stats.get("naval_unit")),
        "level": 0,
        "order": {"type": "MOVE", "path": []}
    }
    equipment.fit_unit(unit, unit_type, unit_library)
    return unit


def ensure_unit_ids(map_data):
    """Give every live unit one unique persistent ID and return the IDs added.

    Tolerant of missing or duplicate values, so every unit has a usable ID
    before any army roster can refer to it.
    """
    seen, added = set(), []
    groups = [province.get("units", [])
              for province in (map_data or {}).values() if isinstance(province, dict)]
    for group in groups:
        for unit in group:
            unit_id = unit.get("unit_id")
            if not isinstance(unit_id, str) or not unit_id or unit_id in seen:
                unit_id = uuid.uuid4().hex
                while unit_id in seen:
                    unit_id = uuid.uuid4().hex
                unit["unit_id"] = unit_id
                added.append(unit_id)
            seen.add(unit_id)
    return added


def _army_unit_ids_by_owner(map_data):
    """Return the live persistent unit IDs indexed by their owning country."""
    owners = {}
    for province in (map_data or {}).values():
        for unit in province.get("units", []) if isinstance(province, dict) else ():
            owner, unit_id = unit.get("owner"), unit.get("unit_id")
            if isinstance(owner, str) and isinstance(unit_id, str) and unit_id:
                owners.setdefault(owner, set()).add(unit_id)
    return owners


def army_unit_domains(country_id, map_data, *, context=None):
    return {unit["unit_id"]: queries.unit_group_domain(unit, context=context)
            for province in map_data.values() for unit in province.get("units", [])
            if unit.get("owner") == country_id and unit.get("unit_id")}


def army_roster_domains(army, unit_domains):
    return {unit_domains[unit_id] for unit_id in army.get("unit_ids", []) if unit_id in unit_domains}


def army_symbol_choices():
    """Return installed army-emblem names in a stable, display-ready order."""
    try:
        return sorted(
            os.path.splitext(filename)[0]
            for filename in os.listdir(c.ARMY_SYMBOLS_DIR)
            if filename.lower().endswith(".png"))
    except OSError:
        return []


def random_army_symbol():
    """Choose an installed emblem for a newly created army.

    The empty and Custom choices are UI-only options, so they deliberately do
    not appear in ``army_symbol_choices`` and can never be chosen here.
    """
    choices = queries.army_symbol_choices()
    return random.choice(choices) if choices else ""


def normalize_army_symbol(symbol):
    """Return a usable emblem name, or the no-emblem value for stale saves."""
    return symbol if isinstance(symbol, str) and symbol in queries.army_symbol_choices() else ""


def normalize_army_symbol_color(color):
    """Return a JSON-safe RGB army-emblem color, with a safe default."""
    if (isinstance(color, (list, tuple)) and len(color) == 3
            and all(isinstance(channel, int) and not isinstance(channel, bool)
                    and 0 <= channel <= 255 for channel in color)):
        return list(color)
    return list(c.DEFAULT_ARMY_SYMBOL_COLOR)


def normalize_army_symbol_rotation(rotation):
    """Return a supported emblem rotation, defaulting to upright."""
    if (isinstance(rotation, int) and not isinstance(rotation, bool)
            and rotation in c.ARMY_SYMBOL_ROTATIONS):
        return rotation
    return c.DEFAULT_ARMY_SYMBOL_ROTATION


def normalize_army_symbol_flipped(flipped):
    """Return the saved horizontal-emblem mirror flag with a safe default."""
    return flipped if isinstance(flipped, bool) else c.DEFAULT_ARMY_SYMBOL_FLIPPED


def normalize_army_custom_symbol(custom_symbol):
    """Return a safe 20x20 red/black emblem, or no custom emblem.

    A compact row-string format keeps this player-created art JSON-safe for
    saves without introducing a writable image asset.
    """
    size = c.ARMY_CUSTOM_SYMBOL_SIZE
    allowed = {c.ARMY_CUSTOM_SYMBOL_RED, c.ARMY_CUSTOM_SYMBOL_BLACK,
               c.ARMY_CUSTOM_SYMBOL_EMPTY}
    if (not isinstance(custom_symbol, list) or len(custom_symbol) != size
            or any(not isinstance(row, str) or len(row) != size
                   or any(pixel not in allowed for pixel in row)
                   for row in custom_symbol)):
        return None
    normalized = list(custom_symbol)
    return (normalized if any(pixel != c.ARMY_CUSTOM_SYMBOL_EMPTY
                              for row in normalized for pixel in row) else None)


def map_province_ids(map_data):
    """The IDs of the map's provinces, for normalize_army_defense_area."""
    return {province.get("id") for province in (map_data or {}).values()
            if isinstance(province, dict)}


def normalize_army_defense_area(province_ids, valid_ids):
    """Return a unique, live list of province IDs for an army target area.

    Army records are saved on countries, while province records own the map's
    IDs (valid_ids, from map_province_ids).  Keeping this validation beside the
    rest of the army schema means loading and normal play agree about what an
    area may contain.
    """
    if not isinstance(province_ids, list):
        return []
    normalized, seen = [], set()
    for province_id in province_ids:
        if (isinstance(province_id, int) and not isinstance(province_id, bool)
                and province_id in valid_ids and province_id not in seen):
            normalized.append(province_id)
            seen.add(province_id)
    return normalized


def _normalize_front_edges(edges, valid_ids):
    """Return unique [friendly province, opposing province] pairs for a custom front."""
    pairs = set()
    for edge in edges:
        if (isinstance(edge, (list, tuple)) and len(edge) == 2
                and all(type(province_id) is int and province_id in valid_ids for province_id in edge)
                and edge[0] != edge[1]):
            pairs.add(tuple(edge))
    return [list(edge) for edge in sorted(pairs)]


def prune_armies(nation_data, map_data):
    """The day's army cleanup: what a day can change under an army. Drops dead,
    transferred and duplicate units, empty armies, fronts on countries that are
    gone and inactive generals. normalize_armies is the full repair, for loading
    and army edits."""
    ensure_unit_ids(map_data)
    live_by_owner = _army_unit_ids_by_owner(map_data)
    for country_id, country in (nation_data or {}).items():
        if country_id in c.UNPLAYABLE_NATIONS or not isinstance(country, dict):
            continue
        armies = country.get("armies", [])
        if not isinstance(armies, list):
            country["armies"] = []
            continue
        live = live_by_owner.get(country_id, set())
        generals = get_generals(country_id, nation_data)
        kept, assigned, assigned_generals = [], set(), set()
        for army in armies:
            unit_ids = []
            for unit_id in army.get("unit_ids", []):
                if unit_id in live and unit_id not in assigned:
                    unit_ids.append(unit_id)
                    assigned.add(unit_id)
            if not unit_ids:
                continue
            army["unit_ids"] = unit_ids
            front = army.get("front")
            if front is not None and (front not in nation_data or front == country_id):
                army["front"] = None
                army["offensive"] = []
                if "front_edges" in army:
                    army["front_edges"] = []
            if not army.get("offensive"):
                army.pop("offensive_active", None)
            general_id = army.get("general_id")
            if general_id is not None:
                general = generals.get(general_id)
                if (isinstance(general, dict) and general.get("active")
                        and general_id not in assigned_generals):
                    assigned_generals.add(general_id)
                else:
                    army.pop("general_id")
            kept.append(army)
        country["armies"] = kept
    refresh_general_units(nation_data)


def normalize_armies(nation_data, map_data):
    """Repair persistent army rosters against the current owned-unit state.

    An army is deliberately only an organizational collection.  It may not
    retain dead, transferred, duplicate, or foreign units, and an empty army
    has no useful UI representation.  This is the canonical cleanup path for
    load and day resolution.
    """
    ensure_unit_ids(map_data)
    live_by_owner = _army_unit_ids_by_owner(map_data)
    valid_ids = map_province_ids(map_data)
    for country_id, country in (nation_data or {}).items():
        if country_id in c.UNPLAYABLE_NATIONS or not isinstance(country, dict):
            continue
        raw_armies = country.get("armies", [])
        if not isinstance(raw_armies, list):
            country["armies"] = []
            continue
        valid, assigned, army_ids = [], set(), set()
        generals = get_generals(country_id, nation_data)
        assigned_generals = set()
        live = live_by_owner.get(country_id, set())
        for raw in raw_armies:
            if not isinstance(raw, dict):
                continue
            army_id = raw.get("id")
            # Unassigned is a derived list entry, never a saved organization.
            if army_id == c.UNASSIGNED_ARMY_ID:
                continue
            if not isinstance(army_id, str) or not army_id or army_id in army_ids:
                army_id = uuid.uuid4().hex
            army_ids.add(army_id)
            requested = raw.get("unit_ids", [])
            if not isinstance(requested, list):
                requested = []
            unit_ids = []
            for unit_id in requested:
                if (isinstance(unit_id, str) and unit_id in live
                        and unit_id not in assigned):
                    unit_ids.append(unit_id)
                    assigned.add(unit_id)
            if not unit_ids:
                continue
            name = raw.get("name")
            if not isinstance(name, str) or not name.strip():
                name = f"Army {len(valid) + 1}"
            defense_area = normalize_army_defense_area(raw.get("defense_area", []), valid_ids)
            front = raw.get("front")
            if front not in nation_data or front == country_id:
                front = None
            army = {
                "id": army_id, "name": name.strip()[:80], "unit_ids": unit_ids,
                "symbol": normalize_army_symbol(raw.get("symbol", "")),
                "symbol_color": normalize_army_symbol_color(raw.get("symbol_color")),
                "symbol_rotation": normalize_army_symbol_rotation(raw.get("symbol_rotation")),
                "symbol_flipped": normalize_army_symbol_flipped(raw.get("symbol_flipped")),
                "custom_symbol": normalize_army_custom_symbol(raw.get("custom_symbol")),
                "defense_area": defense_area,
                "front": front,
                "offensive": (normalize_army_defense_area(raw.get("offensive", []), valid_ids)
                              if front else []),
                # An AI sea trip (map_logic/ai/ai_armies.py).
                "invasion": raw.get("invasion") if isinstance(raw.get("invasion"), dict) else None,
            }
            if isinstance(raw.get("front_edges"), list):
                army["front_edges"] = _normalize_front_edges(raw["front_edges"], valid_ids) if front else []
            if raw.get("offensive_active") is True and army["offensive"]:
                army["offensive_active"] = True
            general_id = raw.get("general_id")
            general = generals.get(general_id) if isinstance(general_id, str) else None
            if (isinstance(general, dict) and general.get("active")
                    and general_id not in assigned_generals):
                army["general_id"] = general_id
                assigned_generals.add(general_id)
            valid.append(army)
        country["armies"] = valid
    refresh_general_units(nation_data)


def get_armies(country_id, nation_data, map_data):
    """Return a country's current army records without doing frame-time scans."""
    country = (nation_data or {}).get(country_id, {})
    return country.get("armies", []) if isinstance(country, dict) else []


def get_generals(country_id, nation_data):
    """A country's generals by ID: {"name", "portrait" (a portrait filename), "attack",
    "defense", "speed", "active", "recruited"?}. The map editor sets them; scenario effects
    switch them on and off. Recruited ones (recruit_general) are the country's own: only
    they can be renamed, given a portrait, or fired."""
    country = (nation_data or {}).get(country_id)
    generals = country.get("generals") if isinstance(country, dict) else None
    return generals if isinstance(generals, dict) else {}


def active_general(country_id, general_id, nation_data):
    """The general's record when it is active, or None."""
    general = get_generals(country_id, nation_data).get(general_id) if isinstance(general_id, str) else None
    return general if isinstance(general, dict) and general.get("active") else None


def general_portrait(general, size):
    """A general's portrait, scaled to size, from the file named by their "portrait" in
    the portrait library; the generic portrait when they have none or the file is missing."""
    return (queries.load_portrait_file(general.get("portrait"), size)
            or queries.load_portrait_file(c.GENERIC_PORTRAIT_FILE, size))


def general_bonus(general, stat):
    """What a general adds to a stat, as a fraction: GENERAL_BONUS_PER_LEVEL a level above the first."""
    return (general.get(stat, c.GENERAL_LEVELS[0]) - c.GENERAL_LEVELS[0]) * c.GENERAL_BONUS_PER_LEVEL


def unit_general_bonus(unit, nation_data, stat):
    """What the general commanding the unit's army adds to a stat, or 0."""
    world = getattr(nation_data, "world", None)
    general = world.general_units.get(unit.get("unit_id")) if world is not None else None
    return general_bonus(general, stat) if general else 0.0


def refresh_general_units(nation_data):
    """Rebuild WorldState.general_units, each unit's commanding general, for combat and movement."""
    world = getattr(nation_data, "world", None)
    if world is None:
        return
    units = {}
    for country_id, country in nation_data.items():
        if not isinstance(country, dict):
            continue
        for army in country.get("armies", ()):
            general = active_general(country_id, army.get("general_id"), nation_data)
            if general is not None:
                units.update(dict.fromkeys(army.get("unit_ids", ()), general))
    world.general_units = units


def validate_generals(nation_data):
    """Check every country's generals after loading."""
    low, high = c.GENERAL_LEVELS
    for country_id, country in nation_data.items():
        generals = country.get("generals", {}) if isinstance(country, dict) else {}
        if not isinstance(generals, dict) or any(
                not isinstance(general_id, str) or not general_id.strip() or not isinstance(general, dict)
                or not isinstance(general.get("name"), str) or not general["name"].strip()
                or not isinstance(general.get("portrait", ""), str)
                or type(general.get("active")) is not bool
                or type(general.get("recruited", False)) is not bool
                or any(type(general.get(stat)) is not int or not low <= general[stat] <= high
                       for stat in c.GENERAL_STATS)
                for general_id, general in generals.items()):
            raise ValueError(f"{country_id}: Invalid generals.")


def set_general_active(country_id, general_id, active, nation_data):
    """Add a general to the country's roster, or remove them and their command.
    Returns "" or why not."""
    general = get_generals(country_id, nation_data).get(general_id)
    if not isinstance(general, dict):
        return "Unknown general."
    if general.get("recruited"):
        return "Recruited generals are fired, not removed."
    if general.get("active") == active:
        return "The general is already active." if active else "The general is already inactive."
    general["active"] = active
    if not active:
        for army in nation_data[country_id].get("armies", ()):
            if army.get("general_id") == general_id:
                army.pop("general_id")
    refresh_general_units(nation_data)
    return ""


def general_recruit_cost(country_id, nation_data):
    """The political power the country's next general costs: the general_cost_base
    rule, plus the general_cost_step rule for each general it has."""
    count = sum(1 for general in get_generals(country_id, nation_data).values() if general.get("active"))
    return (queries.nation_rule(nation_data, "general_cost_base")
            + count * queries.nation_rule(nation_data, "general_cost_step"))


def recruit_general(country_id, nation_data):
    """Pay for a new general with a random first and last name from
    general_names.json and random GENERAL_RECRUIT_LEVELS skills. Returns their
    ID, or None when unaffordable."""
    country = nation_data.get(country_id)
    cost = general_recruit_cost(country_id, nation_data)
    if not isinstance(country, dict) or country.get("political_power", 0.0) < cost:
        return None
    generals = country.setdefault("generals", {})
    name_lists = map_files.read_json(c.GENERAL_NAMES_PATH)
    first_names = name_lists["first_names"]
    last_names = name_lists["last_names"]
    used = {general["name"] for general in generals.values()}
    for _ in range(32):
        name = f"{random.choice(first_names)} {random.choice(last_names)}"
        if name not in used:
            break
    number = 1
    while f"recruited_{number}" in generals:
        number += 1
    general_id = f"recruited_{number}"
    generals[general_id] = {"name": name,
                            "active": True, "recruited": True,
                            **{stat: random.randint(*c.GENERAL_RECRUIT_LEVELS) for stat in c.GENERAL_STATS}}
    country["political_power"] = country.get("political_power", 0.0) - cost
    return general_id


def fire_general(country_id, general_id, nation_data):
    """Delete a recruited general and their command. Returns "" or why not."""
    general = get_generals(country_id, nation_data).get(general_id)
    if not isinstance(general, dict) or not general.get("recruited"):
        return "Only recruited generals can be fired."
    del nation_data[country_id]["generals"][general_id]
    for army in nation_data[country_id].get("armies", ()):
        if army.get("general_id") == general_id:
            army.pop("general_id")
    refresh_general_units(nation_data)
    return ""


def get_unassigned_army(country_id, nation_data, map_data, *, domain=None, context=None):
    """Build the fixed list entry from current owned units outside saved armies.

    Call at state or input changes. Cache the result for frame rendering.
    This entry never changes map stack identity, saved rosters, or unit orders.
    """
    ensure_unit_ids(map_data)
    assigned = {unit_id for army in get_armies(country_id, nation_data, map_data)
                if army.get("id") != c.UNASSIGNED_ARMY_ID
                for unit_id in army.get("unit_ids", [])}
    unit_ids = [unit["unit_id"] for province in (map_data or {}).values()
                for unit in province.get("units", [])
                if unit.get("owner") == country_id and unit.get("unit_id") not in assigned
                and (domain is None or queries.unit_group_domain(unit, context=context) == domain)]
    return {"id": c.UNASSIGNED_ARMY_ID, "name": "Unassigned", "unit_ids": unit_ids,
            "symbol": "", "custom_symbol": None,
            "symbol_color": list(c.UNASSIGNED_ARMY_COLOR),
            "symbol_rotation": c.DEFAULT_ARMY_SYMBOL_ROTATION,
            "symbol_flipped": c.DEFAULT_ARMY_SYMBOL_FLIPPED, "defense_area": [],
            "front": None, "offensive": []}


def _army_name(armies, prefix):
    used = {army.get("name") for army in armies if isinstance(army, dict)}
    number = 1
    while f"{prefix} {number}" in used:
        number += 1
    return f"{prefix} {number}"


def create_army(country_id, unit_ids, nation_data, map_data, *, context=None):
    """Create an automatically named army from owned unit IDs.

    Selected units are reassigned out of prior armies.  Returns the new record
    or ``None`` when no live owned unit was supplied.
    """
    normalize_armies(nation_data, map_data)
    armies = get_armies(country_id, nation_data, map_data)
    domains = army_unit_domains(country_id, map_data, context=context)
    members = []
    for unit_id in unit_ids if isinstance(unit_ids, (list, tuple, set)) else ():
        if isinstance(unit_id, str) and unit_id in domains and unit_id not in members:
            members.append(unit_id)
    branches = {domains[unit_id] for unit_id in members}
    if len(branches) != 1:
        return None
    member_set = set(members)
    for army in armies:
        army["unit_ids"] = [unit_id for unit_id in army.get("unit_ids", [])
                             if unit_id not in member_set]
    armies[:] = [army for army in armies if army.get("unit_ids")]
    army = new_army(armies, members, prefix="Fleet" if branches == {"NAVAL"} else "Army")
    armies.append(army)
    normalize_armies(nation_data, map_data)
    return next((item for item in nation_data[country_id]["armies"]
                 if item["id"] == army["id"]), None)


def new_army(armies, unit_ids, *, prefix="Army"):
    """A new army record for these unit IDs, named after the armies already
    there, with a random emblem and color. The caller adds it to the roster."""
    return {"id": uuid.uuid4().hex, "name": _army_name(armies, prefix),
            "unit_ids": list(unit_ids), "symbol": queries.random_army_symbol(),
            "symbol_color": list(random.choice(c.ARMY_SYMBOL_COLOR_CHOICES)),
            "symbol_rotation": c.DEFAULT_ARMY_SYMBOL_ROTATION,
            "symbol_flipped": c.DEFAULT_ARMY_SYMBOL_FLIPPED,
            "custom_symbol": None,
            "defense_area": [], "front": None, "offensive": []}


def assign_units_to_army(country_id, army_id, unit_ids, nation_data, map_data, *, context=None):
    """Move owned units into an existing army and return whether it changed."""
    if army_id == c.UNASSIGNED_ARMY_ID:
        return False
    normalize_armies(nation_data, map_data)
    armies = get_armies(country_id, nation_data, map_data)
    target = next((army for army in armies if army.get("id") == army_id), None)
    if target is None:
        return False
    domains = army_unit_domains(country_id, map_data, context=context)
    members = []
    for unit_id in unit_ids if isinstance(unit_ids, (list, tuple, set)) else ():
        if isinstance(unit_id, str) and unit_id in domains and unit_id not in members:
            members.append(unit_id)
    if not members or len(army_roster_domains(target, domains) | {domains[unit_id] for unit_id in members}) != 1:
        return False
    member_set = set(members)
    for army in armies:
        army["unit_ids"] = [unit_id for unit_id in army.get("unit_ids", [])
                             if army is target or unit_id not in member_set]
    target["unit_ids"] = list(dict.fromkeys([*target.get("unit_ids", []), *members]))
    normalize_armies(nation_data, map_data)
    return True


def ungroup_units(country_id, unit_ids, nation_data, map_data):
    """Remove selected owned units from every army without deleting units."""
    normalize_armies(nation_data, map_data)
    armies = get_armies(country_id, nation_data, map_data)
    live = _army_unit_ids_by_owner(map_data).get(country_id, set())
    members = {unit_id for unit_id in unit_ids if isinstance(unit_id, str) and unit_id in live}
    changed = False
    for army in armies:
        before = army.get("unit_ids", [])
        army["unit_ids"] = [unit_id for unit_id in before if unit_id not in members]
        changed |= len(before) != len(army["unit_ids"])
    normalize_armies(nation_data, map_data)
    return changed


def disband_army(country_id, army_id, nation_data, map_data):
    """Delete an army organization record, never its member units."""
    if army_id == c.UNASSIGNED_ARMY_ID:
        return False
    normalize_armies(nation_data, map_data)
    armies = get_armies(country_id, nation_data, map_data)
    original_len = len(armies)
    armies[:] = [army for army in armies if army.get("id") != army_id]
    return len(armies) != original_len


def move_army_to(country_id, army_id, target_army_id, nation_data, map_data):
    """Move an army to another army's slot in its owner's roster."""
    if army_id == c.UNASSIGNED_ARMY_ID or target_army_id == c.UNASSIGNED_ARMY_ID or army_id == target_army_id:
        return False
    normalize_armies(nation_data, map_data)
    armies = get_armies(country_id, nation_data, map_data)
    source = next((i for i, army in enumerate(armies) if army.get("id") == army_id), None)
    target = next((i for i, army in enumerate(armies) if army.get("id") == target_army_id), None)
    if source is None or target is None or source == target:
        return False
    armies.insert(target, armies.pop(source))
    return True


def update_army_presentation(country_id, army_id, name, symbol, symbol_color, symbol_rotation,
                             symbol_flipped, custom_symbol,
                             nation_data, map_data):
    """Update an army's player-facing label and optional emblem.

    Membership remains untouched.  This is the one mutation path used by the
    map UI.
    """
    if army_id == c.UNASSIGNED_ARMY_ID:
        return None
    normalize_armies(nation_data, map_data)
    army = next((item for item in get_armies(country_id, nation_data, map_data)
                 if item.get("id") == army_id), None)
    if army is None or not isinstance(name, str) or not name.strip():
        return None
    army["name"] = name.strip()[:80]
    army["symbol"] = normalize_army_symbol(symbol)
    army["symbol_color"] = normalize_army_symbol_color(symbol_color)
    army["symbol_rotation"] = normalize_army_symbol_rotation(symbol_rotation)
    army["symbol_flipped"] = normalize_army_symbol_flipped(symbol_flipped)
    army["custom_symbol"] = normalize_army_custom_symbol(custom_symbol)
    if army["custom_symbol"]:
        army["symbol"] = ""
    return army


def _editable_army(country_id, army_id, nation_data, map_data):
    if army_id == c.UNASSIGNED_ARMY_ID:
        return None
    normalize_armies(nation_data, map_data)
    return next((item for item in get_armies(country_id, nation_data, map_data)
                 if item.get("id") == army_id), None)


def assign_army_general(country_id, army_id, general_id, nation_data, map_data):
    """The player's choice of general for an army (set_army_general), after the
    full army repair."""
    army = _editable_army(country_id, army_id, nation_data, map_data)
    if army is None or not set_army_general(country_id, army, general_id, nation_data):
        return None
    refresh_general_units(nation_data)
    return army


def set_army_general(country_id, army, general_id, nation_data):
    """Put an active general in command of the army, taking them from any other
    army, or release the army's general with None. Returns whether it was done.
    The caller then calls refresh_general_units."""
    if general_id is None:
        army.pop("general_id", None)
        return True
    if active_general(country_id, general_id, nation_data) is None:
        return False
    for other in get_armies(country_id, nation_data, None):
        if other.get("general_id") == general_id:
            other.pop("general_id")
    army["general_id"] = general_id
    return True


def pause_army_offensive(country_id, army, map_data):
    """Keep the plan and cancel only movement issued to execute this offensive."""
    if not army.pop("offensive_active", False):
        return
    for province in map_data.values():
        for unit in province.get("units", ()):
            order = unit.get("order")
            if (unit.get("owner") == country_id and isinstance(order, dict)
                    and order.get("offensive_army") == army["id"]):
                unit.pop("order", None)
                unit.pop("move_target", None)
                unit.pop("move_progress", None)


def set_army_defense_area(country_id, army_id, province_ids, nation_data, map_data):
    """Save one army's selected target tiles and return its canonical record.

    A target area and a front are two ways of placing an army: setting one
    clears the other.
    """
    army = _editable_army(country_id, army_id, nation_data, map_data)
    if army is None:
        return None
    army["defense_area"] = normalize_army_defense_area(province_ids, map_province_ids(map_data))
    if army["defense_area"]:
        pause_army_offensive(country_id, army, map_data)
        army["front"], army["offensive"] = None, []
        army.pop("front_edges", None)
    return army


def set_army_front(country_id, army_id, enemy, nation_data, map_data, *, edges):
    """Save the selected border contacts or clear the front with enemy=None."""
    army = _editable_army(country_id, army_id, nation_data, map_data)
    if army is None or (enemy is not None and (enemy not in nation_data or enemy == country_id)):
        return None
    if enemy is not None:
        edges = _normalize_front_edges(edges or (), map_province_ids(map_data))
        if not edges:
            return None
    pause_army_offensive(country_id, army, map_data)
    if enemy is None or enemy != army.get("front"):
        army["offensive"] = []
    army["front"] = enemy
    if enemy is None:
        army.pop("front_edges", None)
    else:
        army["front_edges"] = edges
        army["defense_area"] = []
    return army


def set_army_offensive(country_id, army_id, province_ids, nation_data, map_data):
    """Save an army's offensive targets as a paused plan."""
    army = _editable_army(country_id, army_id, nation_data, map_data)
    if army is None or not army.get("front"):
        return None
    pause_army_offensive(country_id, army, map_data)
    army["offensive"] = normalize_army_defense_area(province_ids, map_province_ids(map_data))
    return army


def unit_has_active_order(unit):
    """Whether a unit has an order that should prevent automatic reassignment."""
    order = unit.get("order") if isinstance(unit, dict) else None
    return (isinstance(order, dict) and bool(order)
            and (order.get("type") != "MOVE" or bool(order.get("path"))))


def _queue_army_balanced_area_orders(context, country_id, army, destination_ids,
                                     only_idle=False, excluded_unit_object_ids=()):
    """Queue balanced legal routes to one army's target-area tiles.

    Existing members count as defenders, reachable gaps are filled first, then
    reinforcements go to the least-covered destination.
    """
    from map_logic.actions import unit_actions

    world_state = world_for(context)
    destinations = list(dict.fromkeys(destination_ids or ()))
    destinations = [province_id for province_id in destinations
                    if province_id in world_state.id_to_province]
    if not destinations:
        return 0
    excluded = set(excluded_unit_object_ids)
    members = set(army.get("unit_ids", []))
    coverage = {province_id: 0 for province_id in destinations}
    candidates = []
    for province in world_state.map_data.values():
        for unit in province.get("units", []):
            if (unit.get("owner") != country_id
                    or unit.get("unit_id") not in members):
                continue
            order = unit.get("order")
            province_id = province.get("id")
            if province_id in coverage:
                coverage[province_id] += 1
                if (not only_idle and isinstance(order, dict)
                        and order.get("type") == "MOVE"):
                    # A member already within the new area should remain a
                    # defender rather than continue along an old route.
                    unit_actions.cancel_action(context, country_id, province, unit, authority="simulation")
                continue
            if (id(unit) in excluded
                    or (only_idle and unit_has_active_order(unit))):
                continue
            paths = movement.find_unit_move_paths_to_destinations(
                unit, province, destinations, world_state.id_to_province,
                world_state.nation_data, context=context)
            paths = {pid: path for pid, path in paths.items() if len(path) <= queries.MAX_UNIT_ORDER_PATH}
            if not paths:
                continue
            times = {pid: movement.move_route_days(context, unit, province, path) for pid, path in paths.items()}
            candidates.append((unit, province, paths, times))

    remaining = dict(enumerate(candidates))
    target_rank = {province_id: index for index, province_id in enumerate(destinations)}
    assigned = 0
    # Prefer the least-defended reachable tile. Break ties by travel time across all candidates.
    while remaining:
        _count, _days, _rank, candidate_index, province_id = min(
            (coverage[province_id], days, target_rank[province_id], index, province_id)
            for index, (_, _, _, times) in remaining.items()
            for province_id, days in times.items()
        )
        unit, province, paths, _ = remaining.pop(candidate_index)
        if unit_actions.apply_army_move(context, country_id, province, unit, paths[province_id]):
            coverage[province_id] += 1
            assigned += 1
    return assigned


def _army_record(context, country_id, army_id):
    world_state = world_for(context)
    return next((item for item in get_armies(
        country_id, world_state.nation_data, world_state.map_data)
                 if item.get("id") == army_id), None)


def queue_army_defense_orders(context, country_id, army_id, only_idle=False,
                              excluded_unit_object_ids=()):
    """Queue balanced legal routes to one army's saved target area."""
    if army_id == c.UNASSIGNED_ARMY_ID:
        return 0
    army = _army_record(context, country_id, army_id)
    if army is None or not army.get("defense_area"):
        return 0
    domains = army_unit_domains(country_id, world_for(context).map_data, context=context)
    if len(army_roster_domains(army, domains)) != 1:
        return 0
    return _queue_army_balanced_area_orders(
        context, country_id, army, army.get("defense_area", []), only_idle,
        excluded_unit_object_ids)


def queue_idle_army_defense_orders(context):
    """Prepare target-area returns for idle units after this day resolves."""
    world_state = world_for(context)
    moved_or_ordered = context.session._units_with_move_order_today
    queued = 0
    for country_id, country in world_state.nation_data.items():
        if not isinstance(country, dict):
            continue
        for army in country.get("armies", []):
            if isinstance(army, dict):
                queued += queue_army_defense_orders(
                    context, country_id, army.get("id"), only_idle=True,
                    excluded_unit_object_ids=moved_or_ordered)
    # This is day-local evidence, not saved game state.  Clearing it here
    # makes the next resolution evaluate only the units that moved on that
    # next day.
    context.session._units_with_move_order_today = set()
    return queued


def army_for_unit(unit, nation_data):
    """Return the owning army for a unit, if it has one.

    The map only calls this for already-visible owned units, so it cannot leak
    army organization through fog-of-war rendering.
    """
    if not isinstance(unit, dict):
        return None
    owner, unit_id = unit.get("owner"), unit.get("unit_id")
    if not isinstance(owner, str) or not isinstance(unit_id, str):
        return None
    for army in get_armies(owner, nation_data, None):
        if unit_id in army.get("unit_ids", []):
            return army
    return None


def group_units_by_army(units, nation_data):
    """Return same-owner units split into their persistent army groups.

    The result preserves the supplied unit order and contains ``(army, units)``
    pairs.  Units outside an army share one ``None`` group, which lets map
    rendering keep an unorganized force compact while giving each organized
    army its own selectable stack.  Callers must pass units belonging to one
    country; owner stacks are intentionally kept separate before this helper is
    used.
    """
    if not units:
        return []

    owner = units[0].get("owner") if isinstance(units[0], dict) else None
    armies_by_unit_id = {}
    if isinstance(owner, str):
        for army in get_armies(owner, nation_data, None):
            if not isinstance(army, dict):
                continue
            for unit_id in army.get("unit_ids", []):
                if isinstance(unit_id, str):
                    armies_by_unit_id[unit_id] = army

    groups, group_indexes = [], {}
    for unit in units:
        unit_id = unit.get("unit_id") if isinstance(unit, dict) else None
        army = armies_by_unit_id.get(unit_id)
        key = army.get("id") if army is not None else None
        index = group_indexes.get(key)
        if index is None:
            group_indexes[key] = len(groups)
            groups.append((army, [unit]))
        else:
            groups[index][1].append(unit)
    return groups


def common_army_for_units(units, nation_data):
    """Return the army shared by every supplied unit, or ``None``.

    A partial selection still identifies its army, but one ungrouped unit or
    units from different armies deliberately removes that shared identity.
    This keeps selection labels and any future group actions on the same
    membership rule as the map and Orders roster.
    """
    common_army = None
    for unit in units:
        army = army_for_unit(unit, nation_data)
        if army is None:
            return None
        if common_army is None:
            common_army = army
        elif army.get("id") != common_army.get("id"):
            return None
    return common_army


def army_color_for_unit(unit, nation_data):
    """Return a unit's persistent army color, or ``None`` when ungrouped.

    This deliberately follows the army presentation field so the Orders
    roster band, army card, and map emblem cannot drift into separate colors.
    Callers must only use it for units whose army membership they may reveal.
    """
    army = army_for_unit(unit, nation_data)
    if army is None:
        return None
    return tuple(normalize_army_symbol_color(army.get("symbol_color")))


# --- Military and economic strength, attacker ranking, and combat predictions ---

# Weight of manpower in a nation's total economic power.
ECONOMY_WEIGHT_MANPOWER = 1

# Military strength is Attack + Defense + (Health / DIVISOR).
MILITARY_STRENGTH_HEALTH_DIVISOR = 10.0


def rank_combat_nations_by_health(units):
    """Rank combat nations by the same cascade used for land capture.

    Health is the primary result, followed by combined attack and then the
    highest speed. Callers must first select eligible units. Combat forecasts
    exclude bystanders. Land capture excludes units without capture permission.
    The returned list can still contain ties after all three rules.
    The live resolver handles these ties with its bounce/random setting.
    """
    health_totals = {}
    for unit in units:
        owner = get_unit_combat_owner(unit)
        health_totals[owner] = health_totals.get(owner, 0) + unit.get("health", 0)

    top_nations = _top_total_owners(health_totals)
    if len(top_nations) > 1:
        attack_totals = {
            owner: sum(unit.get("attack", 0) for unit in units
                       if get_unit_combat_owner(unit) == owner)
            for owner in top_nations
        }
        top_nations = _top_total_owners(attack_totals)

    if len(top_nations) > 1:
        speed_totals = {
            owner: max(
                (unit.get("speed", 0) for unit in units
                 if get_unit_combat_owner(unit) == owner),
                default=0)
            for owner in top_nations
        }
        top_nations = _top_total_owners(speed_totals)

    return top_nations


def _top_total_owners(totals):
    if not totals:
        return []
    highest = max(totals.values())
    return [owner for owner, total in totals.items() if total == highest]


def get_economic_power(nation, nation_data):
    """Estimates a nation's economic power from its stored manpower."""
    return nation_data.get(nation, {}).get("manpower", 0) * ECONOMY_WEIGHT_MANPOWER


def calculate_unit_strength(unit, nation_data=None):
    """Unified heuristic for a unit's military power."""
    from map_logic.system32 import combat_rules

    attack = unit.get("attack", 0) * combat_rules.effective_damage_multiplier(unit, nation_data)
    defense = unit.get("defense", 0) * combat_rules.defense_multiplier(unit, nation_data)
    return attack + defense + unit.get("health", 0) / MILITARY_STRENGTH_HEALTH_DIVISOR


def get_combat_predictions(context):
    """Every battle the viewer may know of: [{"loc", "battle", "potential", "origin"}].

    Land battles are fought across borders, where everybody can see them.
    "origin" is the id of the province the most attackers come from, the main
    direction of the attack. At sea, enemies sharing a province fight there; a
    sea province the viewer's own ships are sailing into against enemies is a
    potential battle. Sea battles have no origin.
    """
    from map_logic.system32 import combat_rules

    world_state = world_for(context)
    session_state = session_for(context)
    nation_data = world_state.nation_data
    player_country = session_state.player_country
    is_spectator = player_country == "Spectator"

    # Layers hidden submarines out of the bubble the same way the map/sidebar
    # do. Spectators and the editor keep the full, unfiltered truth.
    def sub_visible(units, prov):
        if is_spectator:
            return units
        return queries.filter_visible_units(units, player_country, prov, nation_data)

    attacks, sailing = {}, {}
    for prov in world_state.map_data.values():
        for u in prov.get("units", []):
            order = u.get("order")
            # Read once: the map draws while a day's thread changes routes.
            first_step = order.get("path", [])[:1] if isinstance(order, dict) and order.get("type") == "MOVE" else []
            target = world_state.id_to_province.get(first_step[0]) if first_step else None
            if target is None:
                continue
            if queries.unit_attacks_across(context, u, target):
                attacks.setdefault(target["id"], (target, []))[1].append((u, prov))
            elif (queries.is_water_province(target) and (is_spectator or u.get("owner") == player_country)
                  and queries.is_unit_visible_to(u, player_country, prov, nation_data)):
                # Only the viewer's own plans are known.
                sailing.setdefault(target["id"], []).append(u)

    predictions = []
    for target, records in attacks.values():
        battle = combat_rules.land_battle(target, records, nation_data)
        if battle is not None:
            attackers_by_origin = Counter(origin["id"] for unit, origin in records
                                          if unit.get("health", 0) > 0)
            predictions.append({"loc": target["id"], "battle": battle, "potential": False,
                                "origin": max(attackers_by_origin, key=attackers_by_origin.get)})
    for prov in world_state.map_data.values():
        if not queries.is_water_province(prov) or not (prov.get("units") or prov["id"] in sailing):
            continue
        units = sub_visible(prov.get("units", []), prov)
        battle = combat_rules.sea_battle(prov, nation_data, units)
        potential = battle is None and prov["id"] in sailing
        if potential:
            battle = combat_rules.sea_battle(prov, nation_data, units + sailing[prov["id"]])
        if battle is not None:
            predictions.append({"loc": prov["id"], "battle": battle, "potential": potential,
                                "origin": None})
    return predictions
