"""Own decision definitions, availability checks, execution, and daily timers."""

from copy import deepcopy
import math
import random

import data.constants as c
from data import queries
from data.game_state import DAYS_PER_MONTH, DAYS_PER_YEAR
from data.state_access import session_for, world_for
from map_logic import modifiers
from map_logic.scenario_options import (
    CONDITIONS, REWARDS, condition_met, describe_parameters, effect_source, reward_failures, script_variable,
    update_script_variable, validate_parameters,
)


METER_HISTORY_DAYS = DAYS_PER_MONTH  # The days of a meter's history kept, and shown in its graph.
OPERATION_MODES = {"timed": "Timed", "linear": "Linear decay", "permanent": "Permanent"}


def default_catalog(world):
    """The decisions every country has: the map's, else the game's defaults."""
    return world.default_decisions if getattr(world, "default_decisions", None) else queries.get_default_decisions()


def category_group(default_categories, cat_id, cat):
    """Where a category is listed: 0 for a shared bar (a default category with a meter, such
    as Union Cohesion, even where a country's own copy replaces it), 1 for a country's own
    categories, 2 for the other default categories."""
    if cat_id not in default_categories:
        return 1
    return 0 if cat.get("meter") else 2


def catalog_for(world, country_id):
    """Merge map/default decisions with any country-specific categories and decisions."""
    base = default_catalog(world)
    categories = deepcopy(base.get("categories", {})) if isinstance(base, dict) else {}
    decisions = deepcopy(base.get("decisions", {})) if isinstance(base, dict) else {}

    country = world.nation_data.get(country_id)
    if country_id in c.UNPLAYABLE_NATIONS or not isinstance(country, dict):
        return {"categories": {}, "decisions": {}}

    override = country.get("decisions")
    if isinstance(override, dict):
        categories.update(deepcopy(override.get("categories", {})))
        decisions.update(deepcopy(override.get("decisions", {})))
    return {"categories": categories, "decisions": decisions}


def progress_for(world, country_id):
    return world.nation_data.get(country_id, {}).get("decision_progress", {})


def _variable_number(world, name):
    record = script_variable(world, name) if name else None
    try:
        return float(record["value"]) if record else 0.0
    except ValueError:
        return 0.0


def meter_reading(world, meter):
    """(value, maximum, daily change or None) for a category meter."""
    maximum = meter["max"]
    value = max(0.0, min(maximum, _variable_number(world, meter["variable"])))
    daily = _variable_number(world, meter["daily"]) if meter.get("daily") else None
    return value, maximum, daily


def _operation_start_bonus(world, meter):
    value, maximum, _daily = meter_reading(world, meter)
    return meter["operation"]["max_attack_percent"] / 100 * value / maximum


def _operation_remaining(operation, day):
    if operation["mode"] == "permanent":
        return None
    return max(0, operation["duration"] - max(0, day - operation["started"]))


def _operation_bonus(operation, day):
    remaining = _operation_remaining(operation, day)
    if remaining == 0:
        return 0.0
    if operation["mode"] == "linear":
        return operation["bonus"] * remaining / operation["duration"]
    return operation["bonus"]


def operation_attack_bonus(country, state, day):
    """The strongest active operation covering the province's state."""
    operations = country.get("decision_progress", {}).get("operations", {})
    return max((_operation_bonus(operation, day) for operation in operations.values()
                if state in operation["states"]), default=0.0)


def _operation_status(world, country_id, decision_id, decision, category, progress):
    day = world.time_manager.day_number()
    operation = progress.get("operations", {}).get(decision["category"])
    if operation and (bonus := _operation_bonus(operation, day)) > 0:
        remaining = _operation_remaining(operation, day)
        duration = "Permanent" if remaining is None else f"{remaining}d"
        return "active", f"+{bonus:.2%} · {duration}"

    if decision.get("fire_once") and decision_id in progress.get("completed", ()):
        return "completed", "Already completed."
    unmet = first_unmet(world, country_id, category.get("conditions", ()))
    if unmet:
        return "locked", unmet
    meter = category.get("meter") or {}
    settings = meter.get("operation")
    if not settings or not settings["states"]:
        return "locked", "Set operation target states."
    bonus = _operation_start_bonus(world, meter)
    if bonus <= 0:
        return "locked", "Requires planning progress."
    mode = settings["mode"]
    duration = OPERATION_MODES[mode] if mode == "permanent" else f"{settings['duration']}d · {OPERATION_MODES[mode]}"
    return "available", f"+{bonus:.2%} attack · {duration}"


def meter_projection(world, meter):
    """(days, date text) until a falling meter's daily change takes it to 0, or None while
    it is not falling."""
    value, _maximum, daily = meter_reading(world, meter)
    if not daily or daily >= 0:
        return None
    # Rounded first: 55 / 0.1 comes out a hair over 550.
    days = math.ceil(round(value / -daily, 6))
    return days, world.time_manager.date_string_in_days(days)


def meter_history(world, meter):
    """[((year, month, day), value), ...]: the meter's value on each past day while it was
    shown, after made-up ones from before."""
    record = script_variable(world, meter["variable"])
    return [(tuple(entry[:3]), entry[3]) for entry in (record or {}).get("history", [])]


def meter_breakdown(world, meter):
    """(starting daily change, [{"date", "change", "source"?}, ...]) for a meter's daily
    change, or None without one. The changes come from scenario_options' drift log."""
    record = script_variable(world, meter["daily"]) if meter.get("daily") else None
    if record is None:
        return None
    changes = record.get("changes", [])
    return round(_variable_number(world, meter["daily"]) - sum(entry["change"] for entry in changes), 6), changes


def _shown_meters(world, living):
    """[(variable, meter), ...] for each meter with a daily change that any living country
    sees the category of."""
    default = default_catalog(world).get("categories", {})
    meters = {}
    for country_id in sorted(living):
        country = world.nation_data.get(country_id)
        if country_id in c.UNPLAYABLE_NATIONS or not isinstance(country, dict):
            continue
        # catalog_for's merge without its copies: a country's own category replaces the default one.
        own = (country.get("decisions") or {}).get("categories", {})
        for cat_id, cat in [*((key, value) for key, value in default.items() if key not in own), *own.items()]:
            meter = cat.get("meter")
            if (meter and meter.get("daily") and meter["variable"] not in meters
                    and not first_unmet(world, country_id, cat.get("conditions", ()))):
                meters[meter["variable"]] = meter
    return sorted(meters.items())


def _day_change(world, meter):
    """The meter's daily change, give or take its "variation" at random."""
    variation = meter.get("variation", 0)
    return meter_reading(world, meter)[2] + random.choice((-variation, 0, variation))


def _start_history(world, record, meter):
    """Give a meter variable without a "history" METER_HISTORY_DAYS of made-up one, ending
    today on its value: each day before is the next one less a day's change."""
    if record.get("history"):
        return
    value, maximum, _daily = meter_reading(world, meter)
    today = world.time_manager.day_number()
    history = []
    for day in range(today, today - METER_HISTORY_DAYS - 1, -1):
        year, day_of_year = divmod(day, DAYS_PER_YEAR)
        month_index, day_of_month = divmod(day_of_year, DAYS_PER_MONTH)
        history.append([year, month_index + 1, day_of_month + 1, value])
        value = round(max(0.0, min(maximum, value - _day_change(world, meter))), 6)
    record["history"] = history[::-1]


def start_meter_histories(world):
    """Start the history of each shown meter that has none, so its graph is full from the start."""
    for variable, meter in _shown_meters(world, queries.get_living_nations(world.map_data)):
        record = script_variable(world, variable)
        if record is not None:
            _start_history(world, record, meter)


def _apply_daily_meters(world, living):
    """Add each shown meter's daily change, kept between 0 and its maximum, and note the
    result in the meter variable's "history" as [year, month, day, value], which keeps the
    last METER_HISTORY_DAYS."""
    time = world.time_manager
    for variable, meter in _shown_meters(world, living):
        record = script_variable(world, variable)
        if record is None:
            continue
        _start_history(world, record, meter)
        value, maximum, _daily = meter_reading(world, meter)
        update_script_variable(world, variable, "Set", round(max(0.0, min(maximum, value + _day_change(world, meter))), 6))
        history = record["history"]
        history.append([time.year, time.month_index + 1, time.day, meter_reading(world, meter)[0]])
        del history[:-METER_HISTORY_DAYS - 1]


def first_unmet(world, country_id, conditions):
    for entry in conditions:
        rule = CONDITIONS[entry["kind"]]
        parameters = {key: value for key, value in entry.items() if key != "kind"}
        if not condition_met(world, country_id, rule, parameters):
            return describe_parameters(world, rule, parameters)
    return ""


def _apply_rewards(context, country_id, rewards):
    for entry in rewards:
        rule = REWARDS[entry["kind"]]
        parameters = {key: value for key, value in entry.items() if key != "kind"}
        for target, reason in reward_failures(context, country_id, rule, parameters):
            yield f"{describe_parameters(context.world, rule, target)}. {reason}"


def decision_status(world, country_id, decision_id, *, catalog=None):
    """Return (status, reason) for one decision on a country."""
    if country_id not in queries.get_living_nations(world.map_data):
        return "locked", "This country has no territory."
    catalog = catalog or catalog_for(world, country_id)
    decision = catalog.get("decisions", {}).get(decision_id)
    if decision is None:
        return "hidden", "Unknown decision."
    unmet_visible = first_unmet(world, country_id, decision.get("visible_conditions", ()))
    if unmet_visible:
        return "hidden", unmet_visible

    progress = progress_for(world, country_id)
    operation_info = ""
    if decision.get("execute_operation"):
        category = catalog["categories"].get(decision["category"], {})
        status, operation_info = _operation_status(world, country_id, decision_id, decision, category, progress)
        if status != "available":
            return status, operation_info
    completed = set(progress.get("completed", ()))
    if decision_id in completed and decision.get("fire_once", False):
        return "completed", "Already completed."
    active = progress.get("active", {})
    if decision_id in active:
        return "active", f"{active[decision_id]}d remaining"
    cooldowns = progress.get("cooldowns", {})
    if decision_id in cooldowns:
        return "cooldown", f"Cooldown: {cooldowns[decision_id]}d"

    unmet = first_unmet(world, country_id, decision.get("conditions", ()))
    if unmet:
        return "locked", unmet
    cost = decision.get("cost", 0)
    pp = world.nation_data.get(country_id, {}).get("political_power", 0.0)
    if pp < cost:
        return "locked", f"Requires {cost} Political Power."
    return "available", operation_info


def visible_sections(world, country_id):
    """Return [(category_id, category, [(decision_id, decision, status, reason), ...]), ...],
    by category_group, then priority."""
    catalog = catalog_for(world, country_id)
    categories = catalog.get("categories", {})
    decisions = catalog.get("decisions", {})
    grouped = {cat_id: [] for cat_id in categories}
    for dec_id, decision in decisions.items():
        cat_id = decision.get("category")
        if cat_id not in grouped:
            continue
        status, reason = decision_status(world, country_id, dec_id, catalog=catalog)
        if status == "hidden":
            continue
        grouped[cat_id].append((dec_id, decision, status, reason))

    shared = default_catalog(world).get("categories", {})
    sections = []
    for cat_id, cat in sorted(categories.items(), key=lambda item: (
            category_group(shared, *item), -item[1].get("priority", 0), item[0])):
        if first_unmet(world, country_id, cat.get("conditions", ())):
            continue
        rows = sorted(grouped[cat_id], key=lambda item: (-item[1].get("priority", 0), item[1].get("name", item[0]), item[0]))
        if rows or cat.get("meter"):
            sections.append((cat_id, cat, rows))
    return sections


def has_available_decision(world, country_id):
    """Whether at least one visible decision is currently takeable."""
    catalog = catalog_for(world, country_id)
    categories = catalog.get("categories", {})
    visible_cats = {cat_id for cat_id, cat in categories.items()
                    if not first_unmet(world, country_id, cat.get("conditions", ()))}
    for dec_id, decision in catalog.get("decisions", {}).items():
        if decision.get("category") not in visible_cats:
            continue
        status, _ = decision_status(world, country_id, dec_id, catalog=catalog)
        if status == "available":
            return True
    return False


def take_decision(context, country_id, decision_id):
    """Validate and activate or execute one decision using the shared rules."""
    world = world_for(context)
    catalog = catalog_for(world, country_id)
    status, reason = decision_status(world, country_id, decision_id, catalog=catalog)
    if status != "available":
        raise ValueError(reason or "Decision is unavailable.")

    decision = catalog["decisions"][decision_id]
    country = world.nation_data[country_id]
    cost = decision.get("cost", 0)
    country["political_power"] = country.get("political_power", 0.0) - cost

    progress = country.setdefault("decision_progress", {})
    if decision.get("execute_operation"):
        category_id = decision["category"]
        meter = catalog["categories"][category_id]["meter"]
        settings = meter["operation"]
        progress.setdefault("operations", {})[category_id] = {
            "started": world.time_manager.day_number(),
            "bonus": _operation_start_bonus(world, meter),
            "states": list(settings["states"]),
            "mode": settings["mode"],
            "duration": settings.get("duration", 0),
        }
    _run_effects(context, country_id, decision, decision.get("start_effects", ()))

    days = decision.get("days", 0)
    if days > 0:
        progress.setdefault("active", {})[decision_id] = days
        if decision.get("modifier"):
            modifiers.add_modifier(country, f"decision:{decision_id}", decision["modifier"], days=days)
    else:
        _finish_decision(context, country_id, decision_id, decision, progress)


def _run_effects(context, country_id, decision, effects):
    with effect_source(decision["name"]):
        skipped = list(_apply_rewards(context, country_id, effects))
    if skipped and country_id == session_for(context).player_country:
        context.show_feedback(f"{decision['name']}: {len(skipped)} effect(s) skipped.")


def _finish_decision(context, country_id, decision_id, decision, progress):
    _run_effects(context, country_id, decision, decision.get("effects", ()))
    if decision.get("fire_once", False):
        completed = progress.setdefault("completed", [])
        if decision_id not in completed:
            completed.append(decision_id)
    cooldown = decision.get("cooldown_days", 0)
    if cooldown > 0:
        progress.setdefault("cooldowns", {})[decision_id] = cooldown


def _prune_progress(country, progress):
    for key in ("completed", "active", "cooldowns", "operations"):
        if key in progress and not progress[key]:
            progress.pop(key)
    if not progress:
        country.pop("decision_progress", None)


def tick(context):
    """Tick active timed decisions, cooldowns and meters by one day."""
    world = world_for(context)
    living = queries.get_living_nations(world.map_data)
    _apply_daily_meters(world, living)
    for country_id in sorted(living):
        country = world.nation_data.get(country_id)
        if not isinstance(country, dict):
            continue
        progress = country.get("decision_progress")
        if not isinstance(progress, dict):
            continue

        operations = progress.get("operations", {})
        day = world.time_manager.day_number()
        for category_id in list(operations):
            if _operation_remaining(operations[category_id], day) == 0:
                operations.pop(category_id)

        cooldowns = progress.get("cooldowns", {})
        for dec_id in list(cooldowns):
            cooldowns[dec_id] -= 1
            if cooldowns[dec_id] <= 0:
                cooldowns.pop(dec_id, None)

        catalog = catalog_for(world, country_id)["decisions"]
        active = progress.get("active", {})
        for dec_id in list(active):
            if dec_id not in catalog:
                active.pop(dec_id, None)
                continue
            active[dec_id] -= 1
            if active[dec_id] <= 0:
                active.pop(dec_id, None)
                _finish_decision(context, country_id, dec_id, catalog[dec_id], progress)

        _prune_progress(country, progress)


def validate_catalog(data, default_categories=()):
    """Validate a decisions catalog dict. Its decisions may be filed under its own categories
    or, for a country's catalog, under the default ones."""
    if not isinstance(data, dict):
        raise ValueError("Decisions catalog must be a dictionary.")
    categories = data.get("categories", {})
    decisions = data.get("decisions", {})
    if not isinstance(categories, dict) or not isinstance(decisions, dict):
        raise ValueError("Decisions catalog must contain categories and decisions.")

    for cat_id, cat in categories.items():
        if (not isinstance(cat_id, str) or not cat_id.strip() or not isinstance(cat, dict)
                or not isinstance(cat.get("name"), str) or not cat["name"].strip()
                or type(cat.get("priority", 0)) is not int
                or not isinstance(cat.get("description", ""), str)):
            raise ValueError(f"Invalid decision category: {cat_id}.")
        meter = cat.get("meter")
        if meter is not None and (
                not isinstance(meter, dict) or not set(meter) <= {"variable", "max", "daily", "variation", "operation"}
                or not isinstance(meter.get("variable"), str) or not meter["variable"].strip()
                or type(meter.get("max")) is not int or meter["max"] < 1
                or not isinstance(meter.get("daily", ""), str)
                or type(meter.get("variation", 0)) not in (int, float) or meter.get("variation", 0) < 0):
            raise ValueError(f"{cat['name']}: Invalid meter.")
        if meter and "operation" in meter and not _valid_operation(meter["operation"], "max_attack_percent", 100):
            raise ValueError(f"{cat['name']}: Invalid operation settings.")
        _validate_rules(cat.get("conditions", []), CONDITIONS, cat["name"])

    for dec_id, dec in decisions.items():
        if (not isinstance(dec_id, str) or not dec_id.strip() or not isinstance(dec, dict)
                or not isinstance(dec.get("name"), str) or not dec["name"].strip()
                or not isinstance(dec.get("description", ""), str)
                or not isinstance(dec.get("category"), str)
                or (dec["category"] not in categories and dec["category"] not in default_categories)
                or type(dec.get("cost", 0)) is not int or dec.get("cost", 0) < 0
                or type(dec.get("days", 0)) is not int or dec.get("days", 0) < 0
                or type(dec.get("cooldown_days", 0)) is not int or dec.get("cooldown_days", 0) < 0
                or type(dec.get("fire_once", False)) is not bool
                or type(dec.get("execute_operation", False)) is not bool
                or (dec.get("execute_operation") and dec.get("days", 0) != 0)
                or type(dec.get("priority", 0)) is not int):
            raise ValueError(f"Invalid decision definition: {dec_id}.")
        mod = dec.get("modifier", {})
        if not isinstance(mod, dict) or any(
            stat not in c.NATIONAL_MODIFIER_STATS or isinstance(val, bool) or not isinstance(val, (int, float))
            for stat, val in mod.items()
        ):
            raise ValueError(f"{dec['name']}: Invalid modifier stats.")
        _validate_rules(dec.get("visible_conditions", []), CONDITIONS, dec["name"])
        _validate_rules(dec.get("conditions", []), CONDITIONS, dec["name"])
        _validate_rules(dec.get("start_effects", []), REWARDS, dec["name"])
        _validate_rules(dec.get("effects", []), REWARDS, dec["name"])


def _valid_operation(operation, bonus_field, maximum):
    if not isinstance(operation, dict):
        return False
    mode = operation.get("mode")
    bonus = operation.get(bonus_field)
    duration = operation.get("duration", 0)
    states = operation.get("states")
    return (isinstance(mode, str) and mode in OPERATION_MODES
            and type(bonus) in (int, float) and 0 < bonus <= maximum
            and type(duration) is int and (duration == 0 if mode == "permanent" else duration > 0)
            and isinstance(states, list) and all(isinstance(state, str) and state.strip() for state in states))


def _validate_rules(entries, rules, owner_name):
    if not isinstance(entries, list):
        raise ValueError(f"{owner_name}: Rules must be a list.")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("kind"), str) or entry["kind"] not in rules:
            raise ValueError(f"{owner_name}: Unknown rule.")
        try:
            validate_parameters(rules[entry["kind"]], {k: v for k, v in entry.items() if k != "kind"})
        except ValueError as error:
            raise ValueError(f"{owner_name}: {error}") from error


def restore_decisions(world, save_meta):
    """Restore and validate decisions and modifier state after loading."""
    default = save_meta.get("default_decisions", {})
    if default:
        validate_catalog(default)
    default_categories = (default or queries.get_default_decisions()).get("categories", {})
    for country_id, country in world.nation_data.items():
        if not isinstance(country, dict):
            continue
        if "decisions" in country:
            try:
                validate_catalog(country["decisions"], default_categories)
            except ValueError as error:
                raise ValueError(f"{country_id}: {error}") from error
        progress = country.get("decision_progress", {})
        if not isinstance(progress, dict):
            raise ValueError(f"{country_id}: Invalid decision progress.")
        completed = progress.get("completed", [])
        timers = [progress.get(key, {}) for key in ("active", "cooldowns")]
        operations = progress.get("operations", {})
        if (not isinstance(completed, list) or any(not isinstance(item, str) for item in completed)
                or any(not isinstance(timer, dict)
                       or any(not isinstance(k, str) or type(v) is not int or v < 1 for k, v in timer.items())
                       for timer in timers)
                or not isinstance(operations, dict)
                or any(not isinstance(k, str) or not _valid_operation(v, "bonus", 1.0)
                       or not v["states"] or type(v.get("started")) is not int or v["started"] < 0
                       for k, v in operations.items())):
            raise ValueError(f"{country_id}: Invalid decision progress.")
    world.default_decisions = deepcopy(default)
    modifiers.validate_country_state(world)
