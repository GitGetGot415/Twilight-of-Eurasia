"""Manpower, cores, factories, construction, production lines, the equipment stockpile and deployments.

Factories stand in a state's city: it holds them, and whoever holds it uses
them. Construction projects use the city as their site. A core project applies
to the state's land. Units deploy in a state too, and appear at its city
(get_deployment_site).

A country keeps four lists in its nation data:
    "construction"  projects in priority order: {"building", "province", "progress"}
                    A faction being formed is first, with no province: it adds
                    "factories" (the most it uses) and "cost" (its points).
    "production"    lines: {"product", "factories", "efficiency", "progress", "convert"?}
                    A ship line ends once it has made one ship. A conversion line
                    ("convert": the older ship it holds) ends once it has rebuilt
                    that ship as its product.
    "stockpile"     available models and hulls: {product: amount}
    "deployments"   units in training: {"unit", "province", "training", "manpower", "equipment"}
                    "group_id" identifies a training group, "army_id" is optional,
                    and province can be None until an area is chosen
map_logic/system32/industry_processor.py runs them each day.
"""

import data.constants as c
from data.queries import equipment
from data.queries.content import get_building_library, get_unit_library
from data.queries.geometry import get_state_city, get_state_provinces, get_state_size, is_water_province
from data.state_access import session_for, world_for
from data import queries


def count_factories(map_data):
    """{owner: {"Civilian Factory": n, "Military Factory": n, "Dockyard": n}} for every owner with a factory."""
    counts = {}
    for province in map_data.values():
        for name in province.get("buildings", ()):
            if name in c.FACTORY_BUILDINGS:
                owned = counts.setdefault(province.get("owner"), dict.fromkeys(c.FACTORY_BUILDINGS, 0))
                owned[name] += 1
    return counts


def is_naval_line(line):
    """Whether a production line makes ships, on dockyards: a ship line or a conversion line.
    Every other line makes land equipment, on military factories."""
    return bool(line.get("convert") or get_unit_library().get(line["product"], {}).get("naval_unit"))


def line_capacity_keys(line):
    """The get_industry keys of the factories a line uses and of those assigned: dockyards for ships."""
    return ("dockyards", "assigned_dockyards") if is_naval_line(line) else ("military", "assigned_military")


def get_industry(country_id, nation_data, factories):
    """A country's factories and what they are doing.

    `factories` is the country's entry of count_factories, or None.
    """
    factories = factories or {}
    country = nation_data.get(country_id, {})
    lines = country.get("production", [])
    return {
        "civilian": factories.get(c.CIVILIAN_FACTORY, 0),
        "military": factories.get(c.MILITARY_FACTORY, 0),
        "dockyards": factories.get(c.DOCKYARD, 0),
        "assigned_military": sum(line["factories"] for line in lines if not is_naval_line(line)),
        "assigned_dockyards": sum(line["factories"] for line in lines if is_naval_line(line)),
    }


def get_country_industry(context, country_id):
    """get_industry for one country, counting its factories on the map."""
    world = world_for(context)
    factories = count_factories({key: province for key, province in world.map_data.items()
                                 if province.get("owner") == country_id})
    return get_industry(country_id, world.nation_data, factories.get(country_id))


def construction_assignments(civilian, projects):
    """Assign factories to the first project at each state's city, in queue order."""
    remaining = max(0, civilian)
    assigned = []
    sites = set()
    for project in projects:
        site = project["province"]
        if site in sites:
            assigned.append(0)
            continue
        sites.add(site)
        used = min(remaining, project.get("factories", c.MAX_FACTORIES_PER_PROJECT))
        remaining -= used
        assigned.append(used)
    return assigned


def construction_shares(civilian, projects, *, country=None):
    """Construction points each project gets today, in queue order."""
    factor = max(0.0, 1.0 + (queries.get_national_modifier(country, "construction_speed") if country else 0.0))
    return [used * c.CONSTRUCTION_PER_FACTORY * factor for used in construction_assignments(civilian, projects)]


def get_building_cost(name, context=None):
    """Construction points a project takes."""
    return get_building_library(context).get(name, {}).get("cost", 0)


def get_project_cost(project, context=None):
    """Construction points this queued project takes: its own cost, else its building's."""
    return project["cost"] if "cost" in project else get_building_cost(project["building"], context)


def faction_project(country):
    """The faction this country is forming, or None."""
    return next((project for project in country.get("construction", ())
                 if project["building"] == c.FACTION_PROJECT), None)


def get_line_output(line, country=None, *, context=None):
    """Production points a production line adds per day: its military factories,
    or for ships its dockyards, each with its own output modifier."""
    naval = is_naval_line(line)
    modifier = "dockyard_output" if naval else "military_factory_output"
    factor = max(0.0, 1.0 + (queries.get_national_modifier(country, modifier) if country else 0.0))
    if country and equipment.slot_for(line.get("product", "")) == equipment.RIFLES:
        bonuses = queries.get_infantry_research_bonuses(country, queries.get_tech_tree(context))
        factor *= 1 + bonuses["rifle_output"] / 100
    output = c.DOCKYARD_OUTPUT if naval else c.MILITARY_FACTORY_OUTPUT
    return line["factories"] * output * line["efficiency"] * factor


def get_line_cost(line, products):
    """Production points one item of a line takes."""
    if line.get("convert"):
        return c.SHIP_CONVERSION_COST
    product = products.get(line["product"])
    return product.cost if product else 0


def ship_conversions(context, country):
    """{stored ship: the newest available version of it} for every older ship in the stockpile."""
    library = get_unit_library(context)
    available = equipment.available_products(library, country.get("research", {}), context=context)
    products = equipment.catalog(library)[0]
    result = {}
    for name, amount in country.get("stockpile", {}).items():
        product = products.get(name)
        if amount < 1 or product is None or product.slot:
            continue
        newer = [other for other in equipment.product_versions(name, available | {name: product}, library)
                 if equipment.product_tier(available[other], library) > equipment.product_tier(product, library)]
        if newer:
            result[name] = newer[-1]
    return result


def get_factory_site(context, province):
    """Where this province's state keeps its factories: the state's city, or
    None outside a state with a city."""
    return get_state_city(context, province.get("state"))


def default_building_slots(province_count):
    """A state's factory slots when its city sets none: FACTORY_SLOTS_PER_PROVINCE per province."""
    return province_count * c.FACTORY_SLOTS_PER_PROVINCE


def get_building_slots(context, site):
    """The state's base factory capacity plus its completed infrastructure."""
    base = site.get("building_slots")
    if base is None:
        base = default_building_slots(get_state_size(context, site.get("state")))
    return base + site.get("buildings", ()).count(c.INFRASTRUCTURE)


def get_factory_capacity(context, country_id, site):
    """Civilian factories, military factories, dockyards, queued and maximum
    factories for this state's city. The queue belongs to the specified country."""
    buildings = site.get("buildings", ())
    queue = world_for(context).nation_data.get(country_id, {}).get("construction", ())
    queued = sum(project["building"] in c.FACTORY_BUILDINGS and project["province"] == site["id"]
                 for project in queue)
    maximum = get_building_slots(context, site)
    return (buildings.count(c.CIVILIAN_FACTORY), buildings.count(c.MILITARY_FACTORY), buildings.count(c.DOCKYARD),
            queued, maximum)


def get_factory_slots(context, country_id, site):
    """(used, total) factory slots, including this country's queued factories."""
    civilian, military, dockyards, queued, maximum = get_factory_capacity(context, country_id, site)
    return civilian + military + dockyards + queued, maximum


def construction_groups(queue):
    """Group consecutive construction projects with the same building and province.

    Returns [(start, end, items), ...] where `items == queue[start:end]`.
    """
    groups = []
    start = 0
    while start < len(queue):
        head = queue[start]
        key = (head["building"], head["province"])
        end = start + 1
        while end < len(queue) and (queue[end]["building"], queue[end]["province"]) == key:
            end += 1
        groups.append((start, end, queue[start:end]))
        start = end
    return groups


def construction_error(context, country_id, province, building):
    """Why this country cannot start this project here, or an empty string.

    The state's city is the target site for its construction queue.
    """
    if building not in get_building_library(context) or building not in c.CONSTRUCTION_PROJECTS:
        return "That building is unavailable."
    if is_water_province(province):
        return "You can only build on land."
    site = get_factory_site(context, province)
    if site is None:
        return "This province is in no state with a city."
    if site.get("owner") != country_id:
        return f"Construction needs the state's city, {site['state']}."
    if building == c.CORE_PROJECT:
        if not get_uncored_state_provinces(context, country_id, site["state"]):
            return "State already cored."
        if core_project_queued(context, country_id, site):
            return "Core already queued."
        return ""
    if not has_core(country_id, site):
        return "Core required."
    if building == c.DOCKYARD and not site.get("is_coastal", False):
        return "Dockyards need a city on the coast."
    if building in c.FACTORY_BUILDINGS:
        used, total = get_factory_slots(context, country_id, site)
        if used >= total:
            return "No factory slots."
    return ""


def get_deployment_armies(context, country_id, unit_type):
    """Existing armies or fleets that can receive this type of unit."""
    world = world_for(context)
    armies = queries.get_armies(country_id, world.nation_data, world.map_data)
    if not armies:
        return []
    domain = queries.unit_group_domain({"type": unit_type}, context=context)
    domains = queries.army_unit_domains(country_id, world.map_data, context=context)
    return [army for army in armies if queries.army_roster_domains(army, domains) == {domain}]


def deployment_groups(queue):
    """Group queued units in their displayed order."""
    groups = {}
    for item in queue:
        key = item.get("group_id") or (item["unit"], item["province"])
        groups.setdefault(key, []).append(item)
    return groups


def deployment_group_army(items):
    """The army shared by all members of a training group, if any."""
    assignments = {item.get("army_id") for item in items}
    return assignments.pop() if len(assignments) == 1 else None


def get_deployment_site(context, country_id, province, unit_type):
    """Where a unit deployed in this province's state appears: the state's city.

    A ship deploys only at a city on the coast. None when there is no such city.
    """
    city = get_state_city(context, province.get("state"))
    if (city is not None and not city.get("is_coastal", False)
            and get_unit_library(context).get(unit_type, {}).get("naval_unit")):
        return None
    return city


def training_rate(country):
    """Training days gained per day before readiness limits progress; none while
    the country cannot train units."""
    if not queries.can_train_units(country):
        return 0.0
    return max(0.0, 1.0 + queries.get_national_modifier(country, "training_speed"))


def recruitment_error(context, country_id, unit_type):
    """Why this country cannot prepare this unit, or an empty string."""
    world = world_for(context)
    country = world.nation_data.get(country_id, {})
    library = get_unit_library(context)
    stats = library.get(unit_type)
    unlocked = stats is not None and queries.is_unit_unlocked(
        unit_type, country.get("research", {}), library, context=context)
    has_hull = stats is not None and stats.get("naval_unit") and country.get("stockpile", {}).get(unit_type, 0) >= 1
    if not unlocked and not has_hull:
        return "That unit is unavailable."
    if training_rate(country) <= 0:
        return "Training is paused."
    return ""


def deployment_target(context, country_id, province, unit_type):
    """Return the spawn province and any error when selecting a deployment area."""
    if unit_type not in get_unit_library(context):
        return None, "That unit is unavailable."
    if is_water_province(province):
        return None, "Units deploy on land."
    city = get_state_city(context, province.get("state"))
    if city is None:
        return None, "This province is in no state with a city."
    if city.get("owner") != country_id:
        return None, f"You must hold the city in {city['state']}."
    if not has_core(country_id, city):
        return None, f"Must core {city['state']} before deploying!"
    site = get_deployment_site(context, country_id, province, unit_type)
    if site is None:
        return None, "Naval units need a coastal city."
    return site, ""


# --- Manpower and cores ---

def has_core(nation, province):
    """Whether this province is a core of the nation."""
    return nation in province.get("cores", ())


def get_uncored_state_provinces(context, country_id, state):
    return [province for province in get_state_provinces(context, state)
            if not is_water_province(province) and not has_core(country_id, province)]


def core_project_queued(context, country_id, site):
    queue = world_for(context).nation_data.get(country_id, {}).get("construction", ())
    return any(project["building"] == c.CORE_PROJECT and project["province"] == site["id"] for project in queue)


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
    ("siphon", "Siphoned to Master"),
    ("siphon_income", "Siphon Income"),
)


def state_populations(map_data):
    """{state: the population each of its provinces holds}: the state's population,
    set on its city, shared evenly over all its provinces."""
    sizes, populations = {}, {}
    for province in map_data.values():
        state = province.get("state")
        if state:
            sizes[state] = sizes.get(state, 0) + 1
            if "population" in province:
                populations[state] = province["population"]
    return {state: populations.get(state, 0) / size for state, size in sizes.items()}


def get_province_population(province, shares):
    """The population a land province holds for its owner, from state_populations."""
    owner = province.get("owner")
    if not owner or owner in c.UNPLAYABLE_NATIONS or is_water_province(province):
        return 0.0
    return shares.get(province.get("state"), 0.0)


def get_province_manpower(province, shares):
    """Manpower a province adds to its owner per day."""
    population = get_province_population(province, shares)
    if not population:
        return 0.0
    return population * c.MANPOWER_DAILY_SHARE * (1.0 if has_core(province["owner"], province)
                                                  else c.NON_CORE_MANPOWER_SHARE)


def set_population_manpower(map_data, nation_data, countries):
    """Each of these countries' manpower pool becomes STARTING_MANPOWER_SHARE of the population it holds."""
    shares = state_populations(map_data)
    held = dict.fromkeys(countries, 0.0)
    for province in map_data.values():
        if province.get("owner") in held:
            held[province["owner"]] += get_province_population(province, shares)
    for country, population in held.items():
        if country in nation_data and country not in c.UNPLAYABLE_NATIONS:
            nation_data[country]["manpower"] = round(population * c.STARTING_MANPOWER_SHARE)


def calculate_manpower(map_data, nation_data, *, only=None):
    """Each country's manpower per day: {country: {breakdown key: amount, "total": amount}}.

    `only` limits the work to those countries. A country's own numbers are
    exact when `only` also holds its master and the integrated puppets that
    pay it (economy_circle).
    """
    gross = {}
    shares = state_populations(map_data)
    for province in map_data.values():
        owner = province.get("owner")
        if owner in nation_data and (only is None or owner in only):
            gross[owner] = gross.get(owner, 0.0) + get_province_manpower(province, shares)
    result = {}
    for name in nation_data:
        if name in c.UNPLAYABLE_NATIONS or (only is not None and name not in only):
            continue
        factor = max(0.0, 1.0 + queries.get_national_modifier(nation_data[name], "manpower_factor"))
        amount = gross.get(name, 0.0) * factor
        result[name] = dict.fromkeys((key for key, _label in MANPOWER_BREAKDOWN_ENTRIES), 0.0)
        result[name]["provinces"] = amount
    for name, entry in result.items():
        country = nation_data[name]
        master = country.get("master", "")
        if master in result and country.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED:
            rate = min(c.MAX_PUPPET_SIPHON, get_siphon_rates(country).get("manpower", 0.0))
            paid = entry["provinces"] * rate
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


def get_resource_hud_values(context):
    """The player's manpower, its projected daily gain, and factory counts."""
    world_state = world_for(context)
    player = session_for(context).player_country
    country = world_state.nation_data.get(player, {})
    # The planning map prepares the player's projection when the day, the
    # economy or the player changes, before drawing the resource HUD.
    cached = getattr(context, "econ_cache", None)
    manpower = country.get("manpower", 0)
    if cached:
        return manpower, cached["manpower"]["total"], cached["industry"]
    return manpower, None, queries.get_country_industry(context, player)


def get_political_power_hud_values(context):
    """The player's political power and its projected daily gain."""
    world_state = world_for(context)
    player = session_for(context).player_country
    country = world_state.nation_data.get(player, {})
    return country.get("political_power", 0.0), queries.get_political_power_income(country)


def get_economy_projections(target_nation, map_data, nation_data, *, context=None):
    """The planning map's cached figures: daily manpower, political power, and industry."""
    return {
        "manpower": get_manpower_income(target_nation, map_data, nation_data),
        "political_power": queries.get_political_power_income(nation_data.get(target_nation, {})),
        "industry": queries.get_country_industry(context, target_nation),
    }
