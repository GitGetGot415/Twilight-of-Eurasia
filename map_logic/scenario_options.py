"""Definitions, validation and evaluation of the authored rules that focuses, decisions,
scripted events and the diplomacy conditions share: conditions and effects stored as
{"kind": ..., **fields}. A condition may carry "not": true; an event condition also
carries its "chain" operator."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import operator

import data.constants as c
from data import queries
from data.queries import equipment as equipment_data
from map_logic import modifiers
from map_logic.actions import production_actions, unit_actions
from map_logic.diplomacy import guarantees
from map_logic.system32 import research_processor
from data.game_state import DAYS_PER_MONTH, MONTHS_PER_YEAR, format_date
from data.state_access import world_for
from map_logic.territory import ownership


_ALL_COMPARISONS = {"==": operator.eq, "!=": operator.ne, ">": operator.gt, "<": operator.lt,
                    ">=": operator.ge, "<=": operator.le}
COMPARISON_OPERATORS = tuple(_ALL_COMPARISONS)
TEXT_COMPARISON_OPERATORS = ("==", "!=")


def compare_values(current, op, target):
    compare = _ALL_COMPARISONS.get(op)
    return compare(current, target) if compare else False


def int_value(text):
    return int(float(text))


_VARIABLE_MATH = {
    "Set": lambda _current, change: change,
    "Add": operator.add,
    "Subtract": operator.sub,
    "Multiply": operator.mul,
    "Divide": lambda current, change: current / change if change != 0 else current,
}
VARIABLE_MATH_OPERATORS = tuple(_VARIABLE_MATH)


def script_variable(world, name):
    return next((item for item in world.script_variables if item["name"] == name), None)


# The focus or decision whose effects are running, named in a meter's drift log; None for
# scripted events and the console, which the log dates instead.
_effect_source = None


@contextmanager
def effect_source(name):
    global _effect_source
    previous, _effect_source = _effect_source, name
    try:
        yield
    finally:
        _effect_source = previous


def _meter_drifts(world):
    """Names of the variables that are some decision category meter's daily change."""
    catalogs = [world.default_decisions]
    catalogs += [country.get("decisions") or {} for country in world.nation_data.values() if isinstance(country, dict)]
    return {cat["meter"]["daily"] for catalog in catalogs for cat in catalog.get("categories", {}).values()
            if (cat.get("meter") or {}).get("daily")}


def _log_drift(world, record, before):
    """Note a change to a meter's daily change in the variable's "changes":
    {"date": "YYYY-MM-DD", "change": n, "source": focus or decision name, when there is one}."""
    if record["name"] not in _meter_drifts(world):
        return
    time = world.time_manager
    change = round(float(record["value"]) - before, 6)
    entry = {"date": f"{time.year}-{time.month_index + 1:02d}-{time.day:02d}",
             "change": int(change) if record["type"] == "int" else change}
    if _effect_source:
        entry["source"] = _effect_source
    record.setdefault("changes", []).append(entry)


def update_script_variable(world, name, op, value):
    """Apply the shared scenario variable operation and return its result."""
    record = script_variable(world, name)
    if record is None:
        return "Scenario variable is unavailable."
    before = None
    if record["type"] not in ("int", "double"):
        if op != "Set":
            return "Text variables support Set."
        revised = str(value)
    else:
        try:
            current = before = float(record["value"])
            change = float(value)
            math = _VARIABLE_MATH.get(op)
            if math:
                current = math(current, change)
            # Rounded, so sums like -0.1 + 0.05 stay -0.05 instead of -0.05000000000000001.
            revised = str(int(current)) if record["type"] == "int" else str(round(current, 6))
        except (ValueError, OverflowError):
            return "Invalid scenario variable value."
    if revised == record["value"]:
        return "Scenario variable already has this value."
    record["value"] = revised
    if before is not None:
        _log_drift(world, record, before)
    return ""


def variable_operators(record):
    return COMPARISON_OPERATORS if record and record["type"] in ("int", "double") else TEXT_COMPARISON_OPERATORS


def compare_script_variable(record, op, value):
    if op not in variable_operators(record):
        return False
    kind, current = (record["type"], record["value"]) if record else ("string", "0")
    if kind not in ("int", "double"):
        return compare_values(str(current), op, str(value))
    parse = int_value if kind == "int" else float
    try:
        return compare_values(parse(current), op, parse(str(value).strip()))
    except (ValueError, OverflowError):
        return False



@dataclass(frozen=True)
class Rule:
    label: str
    fields: tuple[str, ...]
    description: str
    apply: Callable
    allow_any_owner: bool = False
    optional_fields: tuple[str, ...] = ()


# The editor uses the same field names, choices, and bounds as the validator.
FIELD_LABELS = {
    "technology": "Technology", "level": "Research level", "points": "Research points",
    "states": "States", "country": "Country", "building": "Building",
    "resource": "Resource", "amount": "Amount", "pp_change": "Political Power",
    "modifier": "Modifier ID", "stats": "Modifier stats", "duration": "Duration days (0 = permanent)",
    "remove_at_war": "Remove at war",
    "variable": "Scenario variable", "value": "Value", "date": "Date", "operator": "Operator",
    "quantity": "Amount", "must_control": "Must control",
    "operation": "Operation", "request": "Diplomatic action", "message": "Message",
    "require_leader": "Require faction leader", "unit_type": "Unit type", "source_country": "Current unit owner",
    "equipment": "Equipment", "focus": "Focus ID", "general": "General ID", "give_units": "Give units in released land",
    "subject": "Country (blank = this country)", "chance": "Chance (0.00 - 1.00)", "text": "Text",
    "color": "Color (R, G, B)", "flag": "Flag", "portrait": "Portrait", "accept": "Accept",
    "title": "Title", "button": "Button",
}
#: The on/off fields: (default, (how a description says on, how it says off)).
TOGGLE_FIELDS = {
    "must_control": (True, ("Must control", "Any owner")),
    "require_leader": (True, ("Leader only", "Any member")),
    "give_units": (False, ("Units too", "Land only")),
    "accept": (True, ("Accept", "Reject")),
    "remove_at_war": (False, (" - remove at war", "")),
}


def toggle_text(field, value):
    """How a description says an on/off field's value; None is its default."""
    default, (on, off) = TOGGLE_FIELDS[field]
    return on if (default if value is None else value) else off


NUMBER_MINIMUMS = {"level": 1, "points": 1, "amount": 0, "pp_change": -10000, "duration": 0,
                   "quantity": 1}
DIPLOMATIC_ACTIONS = {
    "WAR_DECLARATION": "Declare war",
    "CEASEFIRE": "Offer ceasefire",
    "JOIN_FACTION_REQ": "Request to join faction", "FACTION_INVITE": "Invite to faction",
    "GUARANTEE": "Guarantee independence", "REQ_MILITARY_ACCESS": "Request military access",
    "REVOKE_GUARANTEE": "Revoke guarantee", "RELEASE_PUPPET": "Release puppet",
}


def _research_level(world, country, technology, level, operator):
    current = world.nation_data[country].get("research", {}).get(technology, 0)
    return compare_values(current, operator, level)


def _owns_state(world, country, state):
    """Whoever holds a state's city controls the state."""
    city = queries.get_state_city(world, state)
    return city is not None and city.get("owner") == country


def _owns_building(world, country, building, quantity=1):
    for province in world.map_data.values():
        if province.get("owner") == country:
            quantity -= province.get("buildings", ()).count(building)
            if quantity <= 0:
                return True
    return False


def _resources(world, country, resource, amount, operator):
    return compare_values(world.nation_data[country].get(resource, 0), operator, amount)


def _political_power(world, country, operator, amount):
    return compare_values(world.nation_data[country].get("political_power", 0.0), operator, amount)


def _subject(country, subject):
    """A rule's optional country: blank means the country the rule belongs to."""
    return subject or country


def _at_any_war(world, country, subject=""):
    return bool(queries.get_enemies(_subject(country, subject), world.nation_data))


def _has_coast(world, country, subject=""):
    """Whether the country holds a state's city on the coast: the cities that
    can have dockyards and deploy ships."""
    country = _subject(country, subject)
    return any(city.get("owner") == country and city.get("is_coastal", False)
               for city in queries.get_cities(world).values())


def _occupying_core(world, country, country_of_core):
    return any(province.get("owner") == country and country_of_core in province.get("cores", [])
               for province in world.map_data.values())


def _war_state(world, country_id, country, *, at_war):
    return (country != country_id and country in queries.get_politically_active_nations(world.map_data, world.nation_data)
            and (country in queries.get_enemies(country_id, world.nation_data)) == at_war)


def _country_relationship(label, description, check, *, require_living=True):
    def apply(world, actor, country, *, living=None, expected=True):
        if require_living:
            living = queries.get_living_nations(world.map_data) if living is None else living
            if country not in living:
                return False
        return bool(check(world, actor, country)) == expected

    return Rule(label, ("country",), description, apply)


def _variable_matches(world, _country, variable, value, operator):
    record = script_variable(world, variable)
    return record is not None and compare_script_variable(record, operator, value)


def _focus_completed(world, country, focus):
    return focus in world.nation_data[country].get("focus_progress", {}).get("completed", [])


def _focus_name(world, focus):
    """The name of a focus ID in any country's tree or the map default."""
    trees = [country.get("focus_tree") or {} for country in world.nation_data.values() if isinstance(country, dict)]
    for tree in (*trees, world.default_focus_tree or {}):
        if focus in tree:
            return tree[focus].get("name", focus)
    return focus


def _general_name(world, general):
    """The name of a general ID in any country's roster."""
    for country in world.nation_data.values():
        record = (country.get("generals") or {}).get(general) if isinstance(country, dict) else None
        if isinstance(record, dict):
            return record.get("name", general)
    return general


def parse_date(value):
    try:
        year, month, day = map(int, value.split("-"))
    except ValueError:
        return None
    if (1 <= year and 1 <= month <= MONTHS_PER_YEAR and 1 <= day <= DAYS_PER_MONTH
            and value == f"{year:04d}-{month:02d}-{day:02d}"):
        return year, month, day
    return None


def _date(world, _country, date, operator):
    time = world.time_manager
    return compare_values((time.year, time.month_index + 1, time.day), operator, parse_date(date))


def _state_land(context, state):
    """A state's city and its land provinces; (None, []) for an unknown state."""
    provinces = [province for province in queries.get_state_provinces(context, state)
                 if not queries.is_water_province(province)]
    return queries.get_state_city(context, state), provinces


def _transfer_state(context, country_id, state, country):
    """Receive the state's provinces that `country` owns, or any owner's when it is None."""
    city, provinces = _state_land(context, state)
    if city is None:
        return "State is unavailable."
    moving = [province for province in provinces if province.get("owner") != country_id
              and (country is None or province.get("owner") == country)]
    if not moving:
        return "The state has changed owners."
    for province in moving:
        ownership.transfer_scenario_province(context, province, country_id, settlement=True)
    return ""


def _give_state(context, country_id, state, country, must_control):
    """Give the state to `country`: with must_control, the provinces of it this country owns,
    and only while it holds the city; otherwise every province of it. A country with no
    land may receive it, which brings that country onto the map with a manpower pool from
    the population it receives."""
    world = context.world
    if country not in world.nation_data or country in c.UNPLAYABLE_NATIONS:
        return "The recipient is unavailable."
    landless = country not in queries.get_living_nations(world.map_data)
    city, provinces = _state_land(context, state)
    if city is None:
        return "State is unavailable."
    if must_control and city.get("owner") != country_id:
        return "This country does not hold the state's city."
    moving = [province for province in provinces if province.get("owner") != country
              and (not must_control or province.get("owner") == country_id)]
    if not moving:
        return "The recipient already owns the state."
    for province in moving:
        ownership.transfer_scenario_province(context, province, country)
    if landless:
        queries.set_population_manpower(world.map_data, world.nation_data, (country,))
    return ""


def _release_nations(context, country_id, give_units=False):
    """Release every country with no land whose cores this country holds: each gets
    the provinces of this country that carry its core (the first such core). With
    give_units, this country's units standing there go to it as well. Each released
    country's manpower pool comes from the population it receives, and this country's
    is reset to what it keeps."""
    world = context.world
    living = set(queries.get_living_nations(world.map_data))
    moves = []
    for province in world.map_data.values():
        if province.get("owner") != country_id:
            continue
        nation = next((core for core in province.get("cores", ())
                       if core != country_id and core not in living and core in world.nation_data
                       and core not in c.UNPLAYABLE_NATIONS), None)
        if nation:
            moves.append((province, nation))
    if not moves:
        return "There is no country to release."
    for province, nation in moves:
        ownership.transfer_scenario_province(context, province, nation, settlement=True)
        if give_units:
            for unit in province.get("units", []):
                if unit.get("owner") == country_id:
                    queries.set_unit_owner(unit, nation, context=context)
                    unit["order"] = {}
    if give_units:
        queries.normalize_armies(world.nation_data, world.map_data)
    queries.set_population_manpower(world.map_data, world.nation_data,
                                    {country_id, *(nation for _province, nation in moves)})
    from map_logic.diplomacy import actions
    for nation in dict.fromkeys(nation for _province, nation in moves):
        actions.announce(context, nation, f"{queries.get_country_display_name(nation, world.nation_data)} "
                         f"has become independent from {queries.get_country_display_name(country_id, world.nation_data)}.",
                         country_id)
    return ""


def grant_resources(context, country_id, resource, quantity):
    country = context.world.nation_data[country_id]
    country[resource] = country.get(resource, 0) + quantity
    return ""


def equipment_choices(unit_library=None):
    """Map canonical stockpile model IDs to display labels."""
    library = queries.get_unit_library() if unit_library is None else unit_library
    return {model: product.label for model, product in equipment_data.catalog(library)[0].items()}


def equipment_label(model, context=None):
    """Human-readable label for a stockpile model ID."""
    library = queries.get_unit_library(context)
    return equipment_choices(library).get(model, model)


def grant_equipment(context, country_id, equipment, quantity):
    """Add `quantity` units of `equipment` to the country's stockpile."""
    if equipment not in equipment_choices(queries.get_unit_library(context)):
        return "Equipment is unavailable."
    stockpile = context.world.nation_data[country_id].setdefault("stockpile", {})
    stockpile[equipment] = stockpile.get(equipment, 0) + quantity
    return ""


def _perform(context, actor, country, action):
    """A diplomatic action, taken now: "" when done, else why not."""
    # Imported here: the diplomacy actions reach this module through scripted events.
    from map_logic.diplomacy import actions
    done, message = actions.perform(context, actor, country, action)
    return "" if done else message


def _send_diplomacy(context, actor, request, country, message):
    world = context.world
    if country == actor or country not in queries.get_politically_active_nations(world.map_data, world.nation_data):
        return "Choose another active country."
    return _perform(context, actor, country, request)


def _superevent(context, actor, title, text, button):
    """A large popup every viewer sees, with the Tank Explosion sound; the game
    pauses until it is closed and the music switches to another song
    (ui/panels/diplomatic_popups.py)."""
    from map_logic.diplomacy import actions

    actions.announce_superevent(context, actor, title, text, button)


def create_faction(context, country):
    """Found a faction as an authored scenario effect."""
    from map_logic.diplomacy import faction_actions

    world = context.world
    nations = world.nation_data
    # Imported here: the diplomacy actions reach this module through scripted events.
    from map_logic.diplomacy import actions
    if reason := actions.GONE if country not in nations else actions.new_member_reason(nations, country):
        return reason

    faction_actions.finalize_create_faction(world.map_data, nations, country)
    world.diplomacy_revision += 1
    actions.announce_faction(context, country)
    return ""


def _disband_faction(context, actor, require_leader=True):
    """Disband actor's faction; with require_leader off, any member may."""
    nation_data = context.world.nation_data
    faction = queries.get_country_faction(actor, nation_data)
    leader = actor if require_leader or not faction else queries.get_faction_leader(faction, nation_data)
    return _perform(context, leader, leader, "DISBAND_FACTION")


def _set_country_field(field):
    def apply(context, actor, **values):
        (value,) = values.values()
        context.world.nation_data[actor][field] = value
        return ""
    return apply


def parse_color(value):
    """"R, G, B" as a tuple of three 0-255 numbers, or None."""
    try:
        color = tuple(int(part) for part in str(value).replace(" ", "").split(","))
    except ValueError:
        return None
    return color if len(color) == 3 and all(0 <= channel <= 255 for channel in color) else None


def _set_color(context, actor, color):
    context.world.nation_data[actor]["color"] = list(parse_color(color))
    queries.sync_nation_colors(context)
    context.centers_need_update = True
    return ""


def _add_units(context, _actor, state, country, unit_type, quantity):
    """New units appear in the state's city."""
    world = context.world
    city = queries.get_state_city(context, state)
    if city is None:
        return "State is unavailable."
    if country not in queries.get_politically_active_nations(world.map_data, world.nation_data):
        return "The new unit owner is unavailable."
    try:
        unit_actions.place_units(context, city, country, unit_type, quantity)
    except ValueError as error:
        return str(error)
    return ""


def _edit_state_units(context, _actor, state, source_country, unit_type, quantity, country=None):
    """Remove matching units anywhere in the state, or with `country`, hand them to it."""
    world = context.world
    if country is not None and country not in queries.get_politically_active_nations(world.map_data, world.nation_data):
        return "The new unit owner is unavailable."
    selected = [(province, unit) for province in queries.get_state_provinces(context, state)
                for unit in province.get("units", [])
                if (source_country is None or unit.get("owner") == source_country)
                and (country is None or unit.get("owner") != country)
                and (unit_type is None or queries.get_base_unit_type(unit) == unit_type)][:quantity]
    if not selected:
        return "There are no matching units in this state."

    if country is None:
        removed = {id(unit) for _province, unit in selected}
        for province in {id(province): province for province, _unit in selected}.values():
            province["units"] = [unit for unit in province["units"] if id(unit) not in removed]
    else:
        for _province, unit in selected:
            queries.set_unit_owner(unit, country, context=context)
            unit["order"] = {}
    queries.normalize_armies(world.nation_data, world.map_data)
    return ""


def _add_building(context, country, state, building):
    """A finished building in the state's city, with the normal construction checks."""
    city = queries.get_state_city(context, state)
    if city is None:
        return "State is unavailable."
    return production_actions.add_building(context, country, city, building)


def _grant_political_power(context, actor, pp_change):
    return modifiers.grant_political_power(context.world.nation_data[actor], pp_change)


def _add_modifier(context, actor, modifier, stats, duration=0, remove_at_war=False):
    return modifiers.add_modifier(context.world.nation_data[actor], modifier, stats, duration,
                                  remove_at_war=remove_at_war)


def _remove_modifier(context, actor, modifier):
    return modifiers.remove_modifier(context.world.nation_data[actor], modifier)


CONDITIONS = {
    "research_level": Rule("Research level", ("technology", "level", "operator"), "{technology} level {operator} {level}", _research_level),
    "owns_state": Rule("Owns state", ("states",), "Own {states}", _owns_state),
    "owns_building": Rule("Owns building", ("building", "quantity"), "Own at least {quantity} × {building}",
                          _owns_building, optional_fields=("quantity",)),
    "resource_reserve": Rule("Resource reserve", ("resource", "operator", "amount"), "{resource} {operator} {amount}", _resources),
    "political_power": Rule("Political Power", ("operator", "amount"), "Political Power {operator} {amount}", _political_power),
    "at_war": Rule("At war", ("country",), "Be at war with {country}", lambda ctx, actor, **args: _war_state(ctx, actor, at_war=True, **args)),
    "at_peace": Rule("At peace", ("country",), "Be at peace with {country}", lambda ctx, actor, **args: _war_state(ctx, actor, at_war=False, **args)),
    "scenario_variable": Rule("Scenario variable", ("variable", "operator", "value"), "{variable} {operator} {value}", _variable_matches),
    "date": Rule("Date", ("operator", "date"), "Date {operator} {date}", _date),
    "at_any_war": Rule("Is at war", ("subject",), "{subject} is at war", _at_any_war, optional_fields=("subject",)),
    "in_faction": Rule("Is in faction", ("subject",), "{subject} is in a faction",
                       lambda world, actor, subject="": bool(queries.get_country_faction(_subject(actor, subject), world.nation_data)),
                       optional_fields=("subject",)),
    "faction_leader": Rule("Is faction leader", ("subject",), "{subject} leads a faction",
                           lambda world, actor, subject="": bool(queries.is_faction_leader(_subject(actor, subject), world.nation_data)),
                           optional_fields=("subject",)),
    "has_coast": Rule("Has coast", ("subject",), "{subject} has a city on the coast", _has_coast,
                      optional_fields=("subject",)),
    "in_faction_with": _country_relationship("In faction with", "Share a faction with {country}",
                                            lambda world, actor, country: queries.are_in_same_faction(actor, country, world.nation_data)),
    "has_truce": _country_relationship("Has truce with", "Have a truce with {country}",
                                       lambda world, actor, country: queries.has_active_truce(actor, country, world.nation_data)),
    "bordering": _country_relationship("Bordering", "Border {country}",
                                       lambda world, actor, country: country in queries.get_neighboring_nations(actor, world.map_data, world.id_to_province),
                                       require_living=False),
    "has_military_access": _country_relationship("Has military access through", "Have military access through {country}",
                                                 lambda world, actor, country: queries.has_military_access(actor, country, world.nation_data)),
    "grants_military_access": _country_relationship("Grants military access to", "Grant military access to {country}",
                                                    lambda world, actor, country: queries.has_military_access(country, actor, world.nation_data)),
    "guaranteeing": _country_relationship("Guaranteeing", "Guarantee {country}",
                                          lambda world, actor, country: country in guarantees.guaranteed_targets(actor, world.nation_data)),
    "focus_completed": Rule("Focus completed", ("focus",), "Complete {focus}", _focus_completed),
    "country_exists": Rule("Country exists", ("country",), "{country} exists",
                           lambda world, _actor, country: country in queries.get_living_nations(world.map_data)),
    "occupying_core": Rule("Occupying core of", ("country",), "Occupy a core of {country}",
                           lambda world, actor, country: _occupying_core(world, actor, country)),
    "occupying_all_cores": Rule("Occupying all cores of", ("country",), "Occupy every core of {country}",
                                lambda world, actor, country: queries.is_occupying_all_cores(actor, country, world.map_data)),
    "always": Rule("Always", (), "Always", lambda _world, _actor: True),
}
GRANT_RESOURCES = Rule("Grant resources", ("resource", "quantity"), "Grant {quantity} {resource}", grant_resources)


REWARDS = {
    "grant_resources": GRANT_RESOURCES,
    "grant_political_power": Rule("Grant Political Power", ("pp_change",), "Grant {pp_change} Political Power", _grant_political_power),
    "add_modifier": Rule("Add national modifier", ("modifier", "stats", "duration", "remove_at_war"),
                         "Modifier {modifier} ({duration}){remove_at_war}", _add_modifier,
                         optional_fields=("duration", "remove_at_war")),
    "remove_modifier": Rule("Remove national modifier", ("modifier",), "Remove modifier {modifier}", _remove_modifier),
    "research_progress": Rule("Research progress", ("technology", "level", "points"), "Add {points} research points to {technology} level {level}",
                              lambda ctx, actor, technology, level, points: research_processor.grant_research(ctx, actor, technology, level, points)),
    "research_level": Rule("Grant research level", ("technology", "level"), "Complete {technology} level {level}",
                           lambda ctx, actor, technology, level: research_processor.grant_research(ctx, actor, technology, level)),
    "grant_core": Rule("Grant core", ("states", "must_control"), "Grant a core on {states} ({must_control})",
                       ownership.grant_state_core, optional_fields=("must_control",)),
    "transfer_state": Rule("Transfer state", ("states", "country"), "Receive {states} from {country}", _transfer_state,
                           allow_any_owner=True),
    "give_state": Rule("Give territory", ("states", "country", "must_control"), "Give {states} to {country} ({must_control})", _give_state),
    "release_nations": Rule("Release countries", ("give_units",), "Release the countries whose cores it holds ({give_units})",
                            _release_nations, optional_fields=("give_units",)),
    "add_building": Rule("Add building", ("states", "building"), "Build {building} in {states}", _add_building),
    "grant_equipment": Rule("Grant equipment", ("equipment", "quantity"),
                            "Grant {quantity} × {equipment}", grant_equipment),
    "add_units": Rule("Add units", ("states", "country", "unit_type", "quantity"),
                      "Add {quantity} × {unit_type} for {country} in {states}", _add_units),
    "remove_units": Rule("Remove units", ("states", "source_country", "unit_type", "quantity"),
                         "Remove up to {quantity} × {unit_type} ({source_country}) from {states}", _edit_state_units),
    "transfer_units": Rule("Transfer units", ("states", "source_country", "unit_type", "country", "quantity"),
                           "Transfer up to {quantity} × {unit_type} ({source_country}) in {states} to {country}", _edit_state_units),
    "modify_variable": Rule("Scenario variable", ("variable", "operation", "value"), "{change}",
                            lambda ctx, _, variable, operation, value: update_script_variable(ctx.world, variable, operation, value)),
    "diplomatic_action": Rule("Take diplomatic action", ("request", "country", "message"), "{request} ({country})", _send_diplomacy),
    "superevent": Rule("Superevent", ("title", "text", "button"), "Superevent: {title}", _superevent),
    "create_faction": Rule("Create faction", (), "Create a faction", create_faction),
    "leave_faction": Rule("Leave faction", (), "Leave the faction",
                          lambda ctx, actor: _perform(ctx, actor, actor, "LEAVE_FACTION")),
    "add_general": Rule("Add general", ("general",), "Add general {general}",
                        lambda ctx, actor, general: queries.set_general_active(actor, general, True, ctx.world.nation_data)),
    "remove_general": Rule("Remove general", ("general",), "Remove general {general}",
                           lambda ctx, actor, general: queries.set_general_active(actor, general, False, ctx.world.nation_data)),
    "disband_faction": Rule("Disband faction", ("require_leader",), "Disband the faction ({require_leader})",
                            _disband_faction, optional_fields=("require_leader",)),
    "set_name": Rule("Edit name", ("text",), "Rename to {text}", _set_country_field("name")),
    "set_leader_name": Rule("Edit leader name", ("text",), "Leader: {text}", _set_country_field("leader_name")),
    "set_leader_title": Rule("Edit leader title", ("text",), "Leader title: {text}", _set_country_field("leader_title")),
    "set_color": Rule("Edit color", ("color",), "Color: {color}", _set_color),
    "set_flag": Rule("Edit flag", ("flag",), "Flag: {flag}", _set_country_field("flag_data")),
    "set_portrait": Rule("Edit portrait", ("portrait",), "Portrait: {portrait}", _set_country_field("portrait_data")),
}


def allows_any(rule, field):
    return ((field == "country" and rule.allow_any_owner)
            or (field in ("source_country", "unit_type") and "source_country" in rule.fields)
            or (field == "request" and "accept" in rule.fields))


def validate_parameters(rule, parameters):
    fields = set(rule.fields)
    if not isinstance(parameters, dict) or not fields.difference(rule.optional_fields) <= parameters.keys() <= fields:
        raise ValueError(f"{rule.label} has missing or invalid fields.")
    for field, value in parameters.items():
        if field in NUMBER_MINIMUMS:
            valid = type(value) is int and value >= NUMBER_MINIMUMS[field]
        elif field == "states":
            valid = bool(state_names(parameters))
        elif field in TOGGLE_FIELDS:
            valid = type(value) is bool
        elif field == "chance":
            valid = type(value) in (int, float) and 0 <= value <= 1
        elif field == "stats":
            valid = (isinstance(value, dict) and bool(value)
                     and all(stat in c.NATIONAL_MODIFIER_STATS and type(amount) in (int, float)
                             for stat, amount in value.items()))
        elif value is None and allows_any(rule, field):
            valid = True
        else:
            valid = isinstance(value, str) and (field in ("value", "message", "subject") or bool(value.strip()))
            if field == "resource":
                valid = valid and value in c.ECON_RESOURCE_KEYS
            if field == "equipment":
                valid = valid and value in equipment_choices()
            if field == "operator":
                valid = valid and value in COMPARISON_OPERATORS
            if field == "date":
                valid = valid and parse_date(value) is not None
            if field == "operation":
                valid = valid and value in VARIABLE_MATH_OPERATORS
            if field == "request":
                valid = valid and value in DIPLOMATIC_ACTIONS
            if field == "color":
                valid = valid and parse_color(value) is not None
        if not valid:
            raise ValueError(f"{rule.label} has an invalid {FIELD_LABELS[field]}.")


#: In a rule's "states", the capital of the country the rule belongs to, whichever state it is then.
CAPITAL_STATE = "(Capital)"


def state_names(parameters):
    """Read the non-empty list of unique state names for a rule."""
    names = parameters.get("states")
    if not isinstance(names, list) or not names:
        return ()
    if any(not isinstance(name, str) or not name.strip() for name in names) or len(set(names)) != len(names):
        return ()
    return tuple(names)


def _target_parameters(parameters):
    if "states" not in parameters:
        yield parameters
        return
    single = dict(parameters)
    for state in single.pop("states"):
        yield single | {"states": [state]}


def _apply_target(rule, context_or_world, country, target):
    if "states" not in target:
        return rule.apply(context_or_world, country, **target)
    args = dict(target)
    args["state"] = args.pop("states")[0]
    if args["state"] == CAPITAL_STATE:
        # The capital of the country the rule belongs to; none acts as an unknown state.
        args["state"] = world_for(context_or_world).nation_data.get(country, {}).get("capital") or ""
    return rule.apply(context_or_world, country, **args)


def condition_met(world, country, rule, parameters):
    return all(_apply_target(rule, world, country, target) for target in _target_parameters(parameters))


def reward_failures(context, country, rule, parameters):
    for target in _target_parameters(parameters):
        reason = (_apply_target(rule, context, country, target)
                  if country in context.world.nation_data else "This country is unavailable.")
        if reason:
            yield target, reason


#: The keys of a stored rule entry that are not the rule's own fields.
ENTRY_KEYS = ("kind", "not", "chain")


def entry_parameters(entry):
    return {key: value for key, value in entry.items() if key not in ENTRY_KEYS}


def condition_holds(world, country, entry):
    """Whether a stored condition entry holds, its "not" applied."""
    met = condition_met(world, country, CONDITIONS[entry["kind"]], entry_parameters(entry))
    return met != bool(entry.get("not"))


def first_unmet(world, country, conditions):
    """The first condition entry that does not hold, in words, or ""."""
    for entry in conditions:
        if not condition_holds(world, country, entry):
            return describe(world, entry, CONDITIONS)
    return ""


def apply_rewards(context, country, rewards):
    """Apply effect entries in order, yielding one line for each part that could not apply."""
    for entry in rewards:
        rule = REWARDS[entry["kind"]]
        for target, reason in reward_failures(context, country, rule, entry_parameters(entry)):
            yield f"{describe_parameters(context.world, rule, target)}. {reason}"


def validate_entries(entries, rules, owner_name):
    """Check a list of stored rule entries against `rules`."""
    if not isinstance(entries, list):
        raise ValueError(f"{owner_name}: Rules must be a list.")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("kind"), str) or entry["kind"] not in rules:
            raise ValueError(f"{owner_name}: Unknown rule.")
        if not isinstance(entry.get("not", False), bool):
            raise ValueError(f"{owner_name}: Invalid rule.")
        try:
            validate_parameters(rules[entry["kind"]], entry_parameters(entry))
        except ValueError as error:
            raise ValueError(f"{owner_name}: {error}") from error


def is_definition(key, record, minimums=(), flags=()):
    """Whether a stored focus, decision or category has an ID, a name and valid common
    fields. minimums: (field, lowest) of its whole numbers. flags: its true/false fields."""
    return (isinstance(key, str) and bool(key.strip()) and isinstance(record, dict)
            and isinstance(record.get("name"), str) and bool(record["name"].strip())
            and isinstance(record.get("description", ""), str)
            and type(record.get("priority", 0)) is int
            and all(type(record.get(field, 0)) is int and record.get(field, 0) >= lowest for field, lowest in minimums)
            and all(type(record.get(field, False)) is bool for field in flags))


def validate_rules(record, *condition_fields):
    """Check a stored focus's or decision's condition fields and its effects."""
    for field in condition_fields:
        validate_entries(record.get(field, []), CONDITIONS, record["name"])
    for field in ("start_effects", "effects"):
        validate_entries(record.get(field, []), REWARDS, record["name"])


def describe(world, entry, rules):
    text = describe_parameters(world, rules[entry["kind"]], entry_parameters(entry))
    return f"Not: {text}" if entry.get("not") else text


VARIABLE_CHANGES = {"Set": "Set {variable} to {value}", "Add": "Add {value} to {variable}",
                    "Subtract": "Subtract {value} from {variable}", "Multiply": "Multiply {variable} by {value}",
                    "Divide": "Divide {variable} by {value}"}


def variable_change(fields):
    """A Scenario Variable effect in words: "Add 5 to Union Cohesion"."""
    return VARIABLE_CHANGES.get(fields["operation"], "{operation} {variable} {value}").format(**fields)


def stat_lines(entry):
    """One line per stat of an Add National Modifier effect, none for other rules."""
    return [modifiers.format_stat_change(stat, amount) for stat, amount in entry.get("stats", {}).items()]


def describe_parameters(world, rule, parameters):
    fields = dict(parameters)
    if "quantity" in rule.optional_fields:
        fields.setdefault("quantity", NUMBER_MINIMUMS["quantity"])
    if "technology" in fields:
        fields["technology"] = queries.get_tech_display_name(fields["technology"], context=world)
    if parse_date(fields.get("date", "")):
        year, month, day = parse_date(fields["date"])
        fields["date"] = format_date(year, month - 1, day)
    if "states" in fields:
        fields["states"] = ", ".join("Capital" if state == CAPITAL_STATE else state for state in fields["states"])
    if "country" in fields:
        fields["country"] = ("Any owner" if rule.allow_any_owner and fields["country"] is None
                             else queries.get_country_display_name(fields["country"], world.nation_data))
    if "source_country" in fields:
        fields["source_country"] = ("Any owner" if fields["source_country"] is None
                                    else queries.get_country_display_name(fields["source_country"], world.nation_data))
    if "unit_type" in fields:
        fields["unit_type"] = fields["unit_type"] or "Any unit type"
    if "resource" in fields:
        fields["resource"] = fields["resource"].title()
    if "equipment" in fields:
        fields["equipment"] = equipment_label(fields["equipment"], world)
    if "operation" in fields:
        fields["change"] = variable_change(fields)
    if "duration" in rule.fields:
        days = fields.get("duration", 0)
        fields["duration"] = f"{days}d" if days and int(days) > 0 else "Permanent"
    if "axis" in fields:
        fields["axis"] = fields["axis"].replace("_", " ").title()
    for field in TOGGLE_FIELDS:
        if field in rule.fields:
            fields[field] = toggle_text(field, fields.get(field))
    if "request" in fields:
        fields["request"] = DIPLOMATIC_ACTIONS.get(fields["request"], "any request")
    if "subject" in rule.fields:
        subject = fields.get("subject")
        fields["subject"] = queries.get_country_display_name(subject, world.nation_data) if subject else "This country"
    if "focus" in fields:
        fields["focus"] = _focus_name(world, fields["focus"])
    if "general" in fields:
        fields["general"] = _general_name(world, fields["general"])
    return rule.description.format(**fields)
