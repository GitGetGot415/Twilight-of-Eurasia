"""Factories, construction, production lines, the equipment stockpile and deployments.

Factories stand in a state's city: it holds them, and whoever holds it uses
them. A factory project's "province" is that city. Units deploy in a state
too, and appear at its city (get_deployment_site).

A country keeps four lists in its nation data:
    "construction"  projects in priority order: {"building", "province", "progress"}
    "production"    lines: {"product", "factories", "efficiency", "progress"}
    "stockpile"     available models and hulls: {product: amount}
    "deployments"   units in training: {"unit", "province", "training", "manpower", "equipment"}
                    "group_id" identifies a training group, "army_id" is optional,
                    and province can be None until an area is chosen
map_logic/system32/industry_processor.py runs them each day.
"""

import data.constants as c
from data.queries.content import get_building_library, get_unit_library
from data.queries.economy import has_core
from data.queries.geometry import is_water_province
from data.queries.states import get_state_city, get_state_provinces, get_state_size
from data.state_access import world_for
from data import queries


def count_factories(map_data):
    """{owner: {"Civilian Factory": n, "Military Factory": n}} for every owner with a factory."""
    counts = {}
    for province in map_data.values():
        for name in province.get("buildings", ()):
            if name in c.FACTORY_BUILDINGS:
                owned = counts.setdefault(province.get("owner"), dict.fromkeys(c.FACTORY_BUILDINGS, 0))
                owned[name] += 1
    return counts


def get_industry(country_id, nation_data, factories):
    """A country's factories and what they are doing.

    `factories` is the country's entry of count_factories, or None.
    """
    factories = factories or {}
    civilian = factories.get(c.CIVILIAN_FACTORY, 0)
    military = factories.get(c.MILITARY_FACTORY, 0)
    country = nation_data.get(country_id, {})
    share = max(0.0, min(1.0, c.CONSUMER_GOODS_SHARE + queries.get_national_modifier(country, "consumer_goods")))
    consumer = min(civilian, round((civilian + military) * share))
    return {
        "civilian": civilian,
        "military": military,
        "consumer_goods": consumer,
        "available_civilian": civilian - consumer,
        "assigned_military": sum(line["factories"] for line in country.get("production", [])),
    }


def get_country_industry(context, country_id):
    """get_industry for one country, counting its factories on the map."""
    world = world_for(context)
    factories = count_factories({key: province for key, province in world.map_data.items()
                                 if province.get("owner") == country_id})
    return get_industry(country_id, world.nation_data, factories.get(country_id))


def construction_shares(available_civilian, projects, *, country=None):
    """Construction points each project gets today, in queue order.

    Each project takes up to MAX_FACTORIES_PER_PROJECT civilian factories until
    none are left.
    """
    factor = max(0.0, 1.0 + (queries.get_national_modifier(country, "construction_speed") if country else 0.0))
    remaining = max(0, available_civilian)
    shares = []
    for _project in projects:
        used = min(remaining, c.MAX_FACTORIES_PER_PROJECT)
        remaining -= used
        shares.append(used * c.CONSTRUCTION_PER_FACTORY * factor)
    return shares


def get_building_cost(name, context=None):
    """Construction points a building takes."""
    return get_building_library(context).get(name, {}).get("cost", 0)


def get_line_output(line, country=None):
    """Production points a production line adds per day."""
    factor = max(0.0, 1.0 + (queries.get_national_modifier(country, "factory_output") if country else 0.0))
    return line["factories"] * c.MILITARY_FACTORY_OUTPUT * line["efficiency"] * factor


def get_factory_site(context, province):
    """Where this province's state keeps its factories: the state's city, or
    None outside a state with a city."""
    return get_state_city(context, province.get("state"))


def get_factory_capacity(context, country_id, site):
    """Civilian, military, queued and maximum factories for this state's city.

    Each province of the state gives FACTORY_SLOTS_PER_PROVINCE slots, whoever
    holds it. The queue belongs to the specified country.
    """
    buildings = site.get("buildings", ())
    queue = world_for(context).nation_data.get(country_id, {}).get("construction", ())
    queued = sum(project["building"] in c.FACTORY_BUILDINGS and project["province"] == site["id"]
                 for project in queue)
    maximum = get_state_size(context, site.get("state")) * c.FACTORY_SLOTS_PER_PROVINCE
    return buildings.count(c.CIVILIAN_FACTORY), buildings.count(c.MILITARY_FACTORY), queued, maximum


def get_factory_slots(context, country_id, site):
    """(used, total) factory slots, including this country's queued factories."""
    civilian, military, queued, maximum = get_factory_capacity(context, country_id, site)
    return civilian + military + queued, maximum


def construction_error(context, country_id, province, building):
    """Why this country cannot start this building here, or "".

    A factory clicked anywhere in a state is built in the state's city.
    """
    if building not in get_building_library(context) or building not in c.FACTORY_BUILDINGS:
        return "That building is unavailable."
    if is_water_province(province):
        return "You can only build on land."
    site = get_factory_site(context, province)
    if site is None:
        return "This province is in no state with a city."
    if site.get("owner") != country_id:
        return f"Factories need the state's city, {site['state']}."
    if not has_core(country_id, site):
        return "Core required."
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

    A ship needs the coast: the city when it is coastal, else the state's
    first coastal province the country holds. None when there is no such place.
    """
    city = get_state_city(context, province.get("state"))
    if (city is None or city.get("is_coastal", False)
            or not get_unit_library(context).get(unit_type, {}).get("naval_unit")):
        return city
    coast = [other for other in get_state_provinces(context, city["state"])
             if other.get("owner") == country_id and other.get("is_coastal", False)]
    return min(coast, key=lambda other: other["id"], default=None)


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
        return None, "Naval units need a coastal province of yours in this state."
    return site, ""
