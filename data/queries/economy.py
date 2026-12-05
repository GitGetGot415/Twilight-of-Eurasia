"""Manpower, conscription, cores and conversion timers."""

import data.constants as c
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
    every tile it owns -- no non-core penalties. This only affects that own-territory reading; it doesn't
    touch the underlying `cores` list on the province, which other systems
    (claims, puppet release, etc.) still rely on.
    """
    if getattr(c, "DISABLE_CORES", False):
        return True
    return nation in province.get("cores", [])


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


def get_resource_hud_strings(context):
    """The top bar's manpower and factory lines for the player, with their colors."""
    world_state = world_for(context)
    player = session_for(context).player_country
    country = world_state.nation_data.get(player, {})
    manpower = f"Manpower: {format_number(country.get('manpower', 0))}"
    # The planning map prepares the player's projection when the day, the
    # economy or the player changes, before drawing the resource HUD.
    cached = getattr(context, "econ_cache", None)
    if cached:
        manpower += f" (+{format_number(cached['manpower']['total'])}/day)"
        industry = cached["industry"]
    else:
        industry = queries.get_country_industry(context, player)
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
