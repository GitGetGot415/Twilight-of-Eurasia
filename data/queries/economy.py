"""Manpower, conscription, administrative actions, and coring costs."""

import data.constants as c
import random
from data.state_access import session_for, world_for
from data.queries.content import get_category_setting
from data.queries.geometry import is_water_province
from data.queries.unit_info import is_naval_unit
from data import queries


def get_conscription_rate(country):
    return country.get("conscription_slider", c.DEFAULT_CONSCRIPTION_RATE)


def valid_slider_rate(value, maximum=1.0):
    """Accept a numeric share of income for an economy slider, including both endpoints."""
    return type(value) in (int, float) and 0 <= value <= maximum


def has_core(nation, province):
    """True if `nation` should be treated as cored on `province`.

    Under the "Disable Cores" scenario rule, every nation counts as cored on
    every tile it owns -- no non-core penalties, and nothing left to manually
    core or decore. This only affects that own-territory reading; it doesn't
    touch the underlying `cores` list on the province, which other systems
    (claims, puppet release, etc.) still rely on.
    """
    if getattr(c, "DISABLE_CORES", False):
        return True
    return nation in province.get("cores", [])


ADMINISTRATIVE_ACTIONS = {
    "CORE": ("Core Territory", "CORE_CONSTRUCTION_TURNS"),
    "REMOVE_CORE": ("Remove Cores", "REMOVE_CORE_TURNS"),
}

#: The scenario's whole-turn range for each administrative timer.
ADMINISTRATIVE_TURN_LIMITS = {
    "CORE": ("MIN_CORE_CONSTRUCTION_TURNS", "MAX_CORE_CONSTRUCTION_TURNS"),
    "REMOVE_CORE": ("MIN_REMOVE_CORE_TURNS", "MAX_REMOVE_CORE_TURNS"),
}


def get_administrative_turn_limits(order_type):
    """The (minimum, maximum) turns a scenario may set for one administrative action."""
    low, high = ADMINISTRATIVE_TURN_LIMITS[order_type]
    return getattr(c, low), getattr(c, high)


def get_administrative_turns(order_type, scenario_settings=None):
    """The scenario's turns for one administrative action, within its limits.

    Older scenarios can hold a value outside the limits; it is clamped here.
    """
    name, constant = ADMINISTRATIVE_ACTIONS[order_type]
    default = getattr(c, constant)
    raw = get_category_setting(scenario_settings, "administrative_turn_overrides", {}).get(name, default)
    try:
        turns = int(raw)
    except (TypeError, ValueError):
        turns = default
    low, high = get_administrative_turn_limits(order_type)
    return max(low, min(high, turns))


CONVERSION_ACTIONS = {
    "TRUCK_SHIP": ("Truck / Ship Conversion", "TRUCK_CONVERT_TURNS"),
}


def get_conversion_turns(action, scenario_settings=None):
    """Read a scenario timer within the editor's limits. Older saves use defaults."""
    name, constant = CONVERSION_ACTIONS[action]
    overrides = get_category_setting(scenario_settings, "conversion_turn_overrides", {})
    raw = overrides.get(name) if isinstance(overrides, dict) else None
    # Settings can come from older saves or manually edited scenario files.
    if type(raw) is not int:
        raw = getattr(c, constant)
    return max(c.MIN_CONVERSION_TURNS, min(c.MAX_CONVERSION_TURNS, raw))


def truck_ship_conversion_order(unit, scenario_settings=None, *, context=None):
    """Use one timer for both directions. Convoys have separate rules."""
    source = unit.get("type", "")
    if source.startswith("Truck"):
        target = "Ship"
    elif not source.startswith("Convoy") and is_naval_unit(source, context=context):
        target = "Truck"
    else:
        return None
    return {"type": "CONVERT", "to": target,
            "turns_left": get_conversion_turns("TRUCK_SHIP", scenario_settings)}


def is_administrative_action_enabled(order_type, scenario_settings=None):
    """Disabling an action leaves existing cores and their penalties intact."""
    settings = scenario_settings or {}
    name, _constant = ADMINISTRATIVE_ACTIONS[order_type]
    default = c.DISABLE_CORES if scenario_settings is None else c.DEFAULT_DISABLE_CORES
    return (not queries.get_scenario_flag("disable_cores", default, settings)
            and name not in get_category_setting(settings, "administrative_disabled", []))


def nation_has_any_core(nation, map_data):
    return any(nation in province.get("cores", []) for province in map_data.values())


def province_can_be_cored(nation, province, id_to_province, has_any_core):
    """A nation's cores must grow from the coast or from its existing cores.

    A nation with no cores at all can start anywhere. has_any_core comes from
    nation_has_any_core, so a caller that checks many provinces scans the map once.
    """
    if not has_any_core or province.get("is_coastal", False):
        return True
    for neighbor_id in province.get("neighbors", []):
        neighbor = id_to_province.get(neighbor_id)
        if neighbor and nation in neighbor.get("cores", []):
            return True
    return False


def province_has_garrison(nation, province):
    return any(unit.get("owner") == nation for unit in province.get("units", []))


def _core_manpower_cost(nation, map_data):
    """Manpower to core one more territory."""
    core_count = sum(1 for p in map_data.values() if nation in p.get("cores", []))
    return c.CORE_BASE_COST_MANPOWER + (c.CORE_SCALING_COST_MANPOWER * core_count)


def get_core_cost(nation, map_data, scenario_settings, nation_data):
    """Calculates the cost to core a territory dynamically.

    The political axis scales the price and shifts the scenario's turns. The
    order records both when it is placed, so a later shift changes neither.
    """
    turns = get_administrative_turns("CORE", scenario_settings)
    return {
        "cost_manpower": _core_manpower_cost(nation, map_data),
        "time": turns,
        "group": "administration"
    }


def get_remove_core_cost(nation, map_data, scenario_settings, nation_data):
    """Returns the cost dictionary for removing foreign cores."""
    manpower_cost = max(0, _core_manpower_cost(nation, map_data) // 2)
    return {
        "cost_manpower": manpower_cost,
        "time": get_administrative_turns("REMOVE_CORE", scenario_settings),
        "group": "administration"
    }


def find_nearby_matching_core_tiles(origin_id, core_nation, current_owner, map_data, id_to_province, max_distance):
    """BFS from origin province to find tiles within max_distance that have core_nation as a core and are owned by current_owner."""
    candidates = []
    visited = {origin_id}
    queue = [(origin_id, 0)]
    
    while queue:
        current_id, dist = queue.pop(0)
        if dist >= max_distance:
            continue
            
        current_prov = id_to_province.get(current_id)
        if not current_prov:
            continue
            
        for n_id in current_prov.get("neighbors", []):
            if n_id in visited:
                continue
            visited.add(n_id)
            
            n_prov = id_to_province.get(n_id)
            if not n_prov:
                continue
            
            # Skip water tiles
            if is_water_province(n_prov):
                continue
                
            next_dist = dist + 1
            
            # Check if this tile qualifies as a rebellion spread target
            if (n_id != origin_id 
                and core_nation in n_prov.get("cores", []) 
                and n_prov.get("owner") == current_owner
                and not n_prov.get("units", [])):
                candidates.append(n_prov)
            
            if next_dist < max_distance:
                queue.append((n_id, next_dist))
    
    random.shuffle(candidates)
    return candidates


def generate_rebellion_name(cores_on_tile, nation_data):
    """Generates a thematic rebellion name from core adjectives and a random term.
    Returns (rebel_id, rebel_display_name)."""
    
    # Build combined adjective from all cores on the tile
    adjectives = []
    for core in cores_on_tile:
        core_data = nation_data.get(core, {})
        if core_data.get("is_rebellion", False):
            continue
            
        adj = core_data.get("adjective", "")
        if not adj:
            # Fallback: try loading from disk
            from data.io import country_io
            disk_data = country_io.get_country_stats(core)
            adj = disk_data.get("adjective", core)
        if adj:
            adjectives.append(adj)
    
    combined_adj = "-".join(adjectives) if adjectives else "Unknown"
    
    # Pick a random term
    term = random.choice(c.REBELLION_TERMS)
    
    base_name = f"{combined_adj} {term}"
    
    # Check for name collisions — only add number if needed, starting at 2
    existing_names = {d.get("name", "") for d in nation_data.values() if isinstance(d, dict)}
    
    if base_name not in existing_names:
        final_name = base_name
    else:
        suffix = 2
        while f"{base_name} {suffix}" in existing_names:
            suffix += 1
        final_name = f"{base_name} {suffix}"
    
    # Generate a safe ID (lowercase)
    rebel_id = final_name.lower()
    # Ensure ID uniqueness too
    if rebel_id in nation_data:
        suffix = 2
        while f"{rebel_id} {suffix}" in nation_data:
            suffix += 1
        rebel_id = f"{rebel_id} {suffix}"
    
    return rebel_id, final_name


def _modify_resources(nation_data_block, costs_dict, is_refund=False):
    """Unified helper to add or subtract resources from a nation."""
    modifier = 1 if is_refund else -1
    for res in c.ECON_RESOURCE_KEYS:
        new_val = nation_data_block.get(res, 0) + (costs_dict.get(f"cost_{res}", 0) * modifier)
        nation_data_block[res] = max(0, new_val) if not is_refund else new_val


def refund_resources(nation_data_block, costs_dict): _modify_resources(nation_data_block, costs_dict, is_refund=True)


def deduct_resources(nation_data_block, costs_dict): _modify_resources(nation_data_block, costs_dict, is_refund=False)


def refund_queue_item(nation_data_block, item):
    """Refunds what one cancelled coring order paid."""
    refund_resources(nation_data_block, item.get("refund", {}))


def can_afford(nation_data_block, costs_dict):
    """Returns True if the nation has enough resources to cover the costs."""
    return all(nation_data_block.get(res, 0) >= costs_dict.get(f"cost_{res}", 0) for res in c.ECON_RESOURCE_KEYS)


def get_conscription_damage_bonus(country_data):
    """Return the extra damage fraction from reduced conscription.

    Two exponential segments meet smoothly at half conscription.
    Full, half, quarter, and zero conscription give zero, quarter, half, and full bonus.
    Missing slider values use the configured conscription default.
    """
    conscription = max(0.0, min(1.0, get_conscription_rate(country_data)))
    bonus_at_half = c.CONSCRIPTION_MAX_DAMAGE_BONUS / 4.0
    if conscription <= 0.5:
        return c.CONSCRIPTION_MAX_DAMAGE_BONUS * 2.0 ** (-4.0 * conscription)
    return bonus_at_half * (2.0 ** (2.0 * (1.0 - conscription)) - 1.0)


def get_country_damage_multiplier(country_id, nation_data):
    """Return national damage modifiers without any unit health penalty."""
    country = nation_data.get(country_id, {})
    return 1.0 + queries.get_conscription_damage_bonus(country)


def get_siphon_rates(nation_data_block):
    """Returns a puppet's per-resource siphon rates, creating the block if missing."""
    return nation_data_block.setdefault("siphon_rates", {res: 0.0 for res in c.ECON_RESOURCE_KEYS})


_NUMBER_ABBREV_TIERS = [
    (1_000_000_000_000, "T"),
    (1_000_000_000, "B"),
    (1_000_000, "M"),
    (1_000, "K"),
]


def format_number(value):
    """Abbreviates a number to at most 3 significant digits (e.g. 1543 -> '1.54K',
    1234567 -> '1.23M'). Used for in-game resource/unit displays; economy screens
    that need exact figures should format their own values instead of calling this."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)

    sign = "-" if num < 0 else ""
    num = abs(num)

    if num < 1000:
        return f"{sign}{int(round(num))}"

    divisor, suffix = next(d_s for d_s in _NUMBER_ABBREV_TIERS if num >= d_s[0])
    scaled = num / divisor
    decimals = 0 if scaled >= 100 else (1 if scaled >= 10 else 2)
    scaled = round(scaled, decimals)

    # Rounding can push into the next tier (e.g. 999.995K -> "1000K"); bump up
    # a tier when one exists. The top tier (T) has none, so it just grows digits,
    # e.g. "1000T", as intended once numbers run past the trillions.
    if scaled >= 1000 and suffix != "T":
        idx = next(i for i, d_s in enumerate(_NUMBER_ABBREV_TIERS) if d_s[1] == suffix)
        divisor, suffix = _NUMBER_ABBREV_TIERS[idx - 1]
        scaled = num / divisor
        decimals = 0 if scaled >= 100 else (1 if scaled >= 10 else 2)
        scaled = round(scaled, decimals)

    text = f"{scaled:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")

    return f"{sign}{text}{suffix}"


def economy_circle(country, nation_data):
    """The countries whose economies a country's own one depends on: itself,
    its master (which receives its puppet payments) and the puppets that pay it."""
    master = nation_data.get(country, {}).get("master", "")
    return {country, master} | {name for name, record in nation_data.items()
                                if isinstance(record, dict) and record.get("master") == country}


#: Every manpower breakdown entry, in Economy screen order: (key, label).
MANPOWER_BREAKDOWN_ENTRIES = (
    ("provinces", "Provinces"),
    ("conscription", "Relaxed Conscription"),
    ("siphon", "Siphoned to Master"),
    ("siphon_income", "Siphon Income"),
)


def get_province_manpower(province):
    """Manpower a province adds to its owner per day, before conscription."""
    owner = province.get("owner")
    if not owner or owner in c.UNPLAYABLE_NATIONS or is_water_province(province):
        return 0.0
    return c.MANPOWER_PER_PROVINCE * (1.0 if has_core(owner, province) else c.NON_CORE_MANPOWER_SHARE)


def calculate_manpower(map_data, nation_data, *, only=None):
    """Each country's manpower per day: {country: {breakdown key: amount, "total": amount}}.

    `only` limits the work to those countries. A country's own numbers are
    exact when `only` also holds its master and the integrated puppets that
    pay it (economy_circle).
    """
    gross = {}
    for province in map_data.values():
        owner = province.get("owner")
        if owner in nation_data and (only is None or owner in only):
            gross[owner] = gross.get(owner, 0.0) + get_province_manpower(province)
    result = {}
    for name in nation_data:
        if name in c.UNPLAYABLE_NATIONS or (only is not None and name not in only):
            continue
        amount = gross.get(name, 0.0)
        kept = amount * get_conscription_rate(nation_data[name])
        result[name] = dict.fromkeys((key for key, _label in MANPOWER_BREAKDOWN_ENTRIES), 0.0)
        result[name].update(provinces=amount, conscription=kept - amount)
    for name, entry in result.items():
        country = nation_data[name]
        master = country.get("master", "")
        if master in result and country.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED:
            rate = min(c.MAX_PUPPET_SIPHON, get_siphon_rates(country).get("manpower", 0.0))
            paid = (entry["provinces"] + entry["conscription"]) * rate
            entry["siphon"] -= paid
            result[master]["siphon_income"] += paid
    for entry in result.values():
        entry["total"] = sum(entry.values())
    return result


def get_manpower_income(country, map_data, nation_data):
    """One country's manpower per day, as calculate_manpower gives it."""
    entry = calculate_manpower(map_data, nation_data, only=economy_circle(country, nation_data)).get(country)
    if entry is None:
        entry = dict.fromkeys((key for key, _label in MANPOWER_BREAKDOWN_ENTRIES), 0.0)
        entry["total"] = 0.0
    return entry


def get_resource_hud_strings(context, include_net=False, target_nation=None):
    """The HUD's manpower and factory lines with their colors."""
    world_state = world_for(context)
    if target_nation is None:
        target_nation = session_for(context).player_country
    country = world_state.nation_data.get(target_nation, {})
    manpower = f"Manpower: {format_number(country.get('manpower', 0))}"
    # The planning map prepares the player's projection when the day, the
    # economy or the player changes, before drawing the resource HUD.
    cached = getattr(context, "econ_cache", None)
    if cached and target_nation == session_for(context).player_country:
        if include_net:
            manpower += f" (+{format_number(cached['manpower']['total'])}/day)"
        industry = cached["industry"]
    else:
        industry = queries.get_country_industry(context, target_nation)
    return [
        (manpower, c.COLOR_RESOURCE_MANPOWER),
        (f"Civilian: {industry['available_civilian']}/{industry['civilian']}", c.COLOR_RESOURCE_CIVILIAN),
        (f"Military: {industry['assigned_military']}/{industry['military']}", c.COLOR_RESOURCE_MILITARY),
    ]


def get_economy_projections(target_nation, map_data, nation_data, *, context=None):
    """The planning map's cached figures: daily manpower and the country's industry."""
    return {
        "manpower": get_manpower_income(target_nation, map_data, nation_data),
        "industry": queries.get_country_industry(context, target_nation),
    }
