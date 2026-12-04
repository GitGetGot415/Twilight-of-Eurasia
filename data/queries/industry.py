"""Factories, construction, production lines, the equipment stockpile and deployments.

Factories stand in a state's city: it holds them, and whoever holds it uses
them. A factory project's "province" is that city. Units deploy in a state
too, and appear at its city (get_deployment_site).

A country keeps four lists in its nation data:
    "construction"  projects in priority order: {"building", "province", "progress"}
    "production"    production lines: {"unit", "factories", "efficiency", "progress"}
    "stockpile"     equipment made and not yet deployed: {unit type: amount}
    "deployments"   units in training: {"unit", "province", "days_left"}
map_logic/system32/industry_processor.py runs them each day.
"""

import data.constants as c
from data.queries.combat_state import is_province_in_active_combat
from data.queries.content import get_building_library, get_unit_library
from data.queries.economy import has_core
from data.queries.forts import get_fort_level
from data.queries.geometry import is_water_province
from data.queries.states import get_state_city, get_state_provinces, get_state_size
from data.state_access import world_for


def count_factories(map_data):
    """{owner: {"Civilian Factory": n, "Military Factory": n}} for every owner with a factory."""
    counts = {}
    for province in map_data.values():
        for name in province.get("buildings", ()):
            if name in c.FACTORY_BUILDINGS:
                owned = counts.setdefault(province.get("owner"), dict.fromkeys(c.FACTORY_BUILDINGS, 0))
                owned[name] += 1
    return counts


def has_factory(province):
    """Whether a province holds a civilian or military factory."""
    return any(name in c.FACTORY_BUILDINGS for name in province.get("buildings", ()))


def get_industry(country_id, nation_data, factories):
    """A country's factories and what they are doing.

    `factories` is the country's entry of count_factories, or None.
    """
    factories = factories or {}
    civilian = factories.get(c.CIVILIAN_FACTORY, 0)
    military = factories.get(c.MILITARY_FACTORY, 0)
    consumer = min(civilian, round((civilian + military) * c.CONSUMER_GOODS_SHARE))
    country = nation_data.get(country_id, {})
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


def construction_shares(available_civilian, projects):
    """Construction points each project gets today, in queue order.

    Each project takes up to MAX_FACTORIES_PER_PROJECT civilian factories until
    none are left.
    """
    remaining = max(0, available_civilian)
    shares = []
    for _project in projects:
        used = min(remaining, c.MAX_FACTORIES_PER_PROJECT)
        remaining -= used
        shares.append(used * c.CONSTRUCTION_PER_FACTORY)
    return shares


def get_building_cost(name, context=None):
    """Construction points a building takes."""
    return get_building_library(context).get(name, {}).get("cost", 0)


def get_unit_cost(unit_type, context=None):
    """Production points one unit's equipment takes."""
    return get_unit_library(context).get(unit_type, {}).get("cost", 0)


def get_line_output(line):
    """Production points a production line adds per day."""
    return line["factories"] * c.MILITARY_FACTORY_OUTPUT * line["efficiency"]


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


def next_fort(province):
    """The fort level a province can build next, or None at the top."""
    level = get_fort_level(province) + 1
    return f"Fort Lvl {level}" if level <= c.FORT_MAX_LEVEL else None


def construction_error(context, country_id, province, building):
    """Why this country cannot start this building here, or "".

    A factory clicked anywhere in a state is built in the state's city.
    """
    world = world_for(context)
    if building not in get_building_library(context):
        return "That building is unavailable."
    if is_water_province(province):
        return "You can only build on land."
    if building in c.FACTORY_BUILDINGS:
        site = get_factory_site(context, province)
        if site is None:
            return "This province is in no state with a city."
        if site.get("owner") != country_id:
            return f"Factories need the state's city, {site['city']}."
        if not has_core(country_id, site):
            return f"Must core {site['city']} before building factories!"
        used, total = get_factory_slots(context, country_id, site)
        if used >= total:
            return "This state has no free factory slots."
        return ""
    if province.get("owner") != country_id:
        return "You can only build in your own land provinces."
    if not has_core(country_id, province):
        return "Must core territory before building!"
    queue = world.nation_data.get(country_id, {}).get("construction", [])
    if building != next_fort(province):
        return "That fort level is unavailable."
    if any(project["province"] == province["id"] and project["building"].startswith("Fort Lvl ")
           for project in queue):
        return "A fort is already being built here."
    return ""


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


def deployment_error(context, country_id, province, unit_type):
    """Why this country cannot deploy this unit in this province's state, or ""."""
    world = world_for(context)
    country = world.nation_data.get(country_id, {})
    stats = get_unit_library(context).get(unit_type)
    if stats is None:
        return "That unit is unavailable."
    if is_water_province(province):
        return "Units deploy on land."
    city = get_state_city(context, province.get("state"))
    if city is None:
        return "This province is in no state with a city."
    if city.get("owner") != country_id:
        return f"Units deploy in states whose city you hold, not {city['city']}."
    if not has_core(country_id, city):
        return f"Must core {city['city']} before deploying!"
    site = get_deployment_site(context, country_id, province, unit_type)
    if site is None:
        return "Naval units need a coastal province of yours in this state."
    if is_province_in_active_combat(context, site):
        return "Units cannot deploy into a battle."
    if country.get("stockpile", {}).get(unit_type, 0) < 1:
        return "No equipment for this unit in the stockpile."
    if country.get("manpower", 0) < stats.get("cost_manpower", 0):
        return "Not enough manpower."
    return ""


def is_constructing_building(province, *, context=None, include_factories=True):
    """Whether this province's owner is building something here."""
    owner = world_for(context).nation_data.get(province.get("owner"), {})
    return any(project["province"] == province["id"]
               and (include_factories or project["building"] not in c.FACTORY_BUILDINGS)
               for project in owner.get("construction", []))
