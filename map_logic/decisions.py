"""Own decision definitions, availability checks, execution, and daily timers."""

from copy import deepcopy

import data.constants as c
from data import queries
from data.state_access import session_for, world_for
from map_logic import modifiers
from map_logic.scenario_options import (
    CONDITIONS, REWARDS, condition_met, describe_parameters, reward_failures, validate_parameters,
)


def catalog_for(world, country_id):
    """Merge map/default decisions with any country-specific categories and decisions."""
    base = world.default_decisions if getattr(world, "default_decisions", None) else queries.get_default_decisions()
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


def _first_unmet(world, country_id, conditions):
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
    unmet_visible = _first_unmet(world, country_id, decision.get("visible_conditions", ()))
    if unmet_visible:
        return "hidden", unmet_visible

    progress = progress_for(world, country_id)
    completed = set(progress.get("completed", ()))
    if decision_id in completed and decision.get("fire_once", False):
        return "completed", "Already completed."
    active = progress.get("active", {})
    if decision_id in active:
        return "active", f"{active[decision_id]}d remaining"
    cooldowns = progress.get("cooldowns", {})
    if decision_id in cooldowns:
        return "cooldown", f"Cooldown: {cooldowns[decision_id]}d"

    unmet = _first_unmet(world, country_id, decision.get("conditions", ()))
    if unmet:
        return "locked", unmet
    cost = decision.get("cost", 0)
    pp = world.nation_data.get(country_id, {}).get("political_power", 0.0)
    if pp < cost:
        return "locked", f"Requires {cost} Political Power."
    return "available", ""


def visible_sections(world, country_id):
    """Return [(category_id, category, [(decision_id, decision, status, reason), ...]), ...]."""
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

    sections = []
    for cat_id, cat in sorted(categories.items(), key=lambda item: (-item[1].get("priority", 0), item[0])):
        if _first_unmet(world, country_id, cat.get("conditions", ())):
            continue
        rows = sorted(grouped[cat_id], key=lambda item: (-item[1].get("priority", 0), item[1].get("name", item[0]), item[0]))
        if rows:
            sections.append((cat_id, cat, rows))
    return sections


def has_available_decision(world, country_id):
    """Whether at least one visible decision is currently takeable."""
    catalog = catalog_for(world, country_id)
    categories = catalog.get("categories", {})
    visible_cats = {cat_id for cat_id, cat in categories.items()
                    if not _first_unmet(world, country_id, cat.get("conditions", ()))}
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

    _run_effects(context, country_id, decision, decision.get("start_effects", ()))

    days = decision.get("days", 0)
    progress = country.setdefault("decision_progress", {})
    if days > 0:
        progress.setdefault("active", {})[decision_id] = days
        if decision.get("modifier"):
            modifiers.add_modifier(country, f"decision:{decision_id}", decision["modifier"], days=days)
    else:
        _finish_decision(context, country_id, decision_id, decision, progress)


def _run_effects(context, country_id, decision, effects):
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
    for key in ("completed", "active", "cooldowns"):
        if key in progress and not progress[key]:
            progress.pop(key)
    if not progress:
        country.pop("decision_progress", None)


def tick(context):
    """Tick active timed decisions and cooldowns by one day."""
    world = world_for(context)
    for country_id in sorted(queries.get_living_nations(world.map_data)):
        country = world.nation_data.get(country_id)
        progress = country.get("decision_progress") if isinstance(country, dict) else None
        if not isinstance(progress, dict):
            continue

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


def validate_catalog(data):
    """Validate a decisions catalog dict."""
    if not isinstance(data, dict):
        raise ValueError("Decisions catalog must be a dictionary.")
    categories = data.get("categories", {})
    decisions = data.get("decisions", {})
    if not isinstance(categories, dict) or not isinstance(decisions, dict):
        raise ValueError("Decisions catalog must contain categories and decisions.")

    for cat_id, cat in categories.items():
        if (not isinstance(cat_id, str) or not cat_id.strip() or not isinstance(cat, dict)
                or not isinstance(cat.get("name"), str) or not cat["name"].strip()
                or type(cat.get("priority", 0)) is not int):
            raise ValueError(f"Invalid decision category: {cat_id}.")
        _validate_rules(cat.get("conditions", []), CONDITIONS, cat["name"])

    for dec_id, dec in decisions.items():
        if (not isinstance(dec_id, str) or not dec_id.strip() or not isinstance(dec, dict)
                or not isinstance(dec.get("name"), str) or not dec["name"].strip()
                or not isinstance(dec.get("description", ""), str)
                or not isinstance(dec.get("category"), str) or dec["category"] not in categories
                or type(dec.get("cost", 0)) is not int or dec.get("cost", 0) < 0
                or type(dec.get("days", 0)) is not int or dec.get("days", 0) < 0
                or type(dec.get("cooldown_days", 0)) is not int or dec.get("cooldown_days", 0) < 0
                or type(dec.get("fire_once", False)) is not bool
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
    for country_id, country in world.nation_data.items():
        if not isinstance(country, dict):
            continue
        if "decisions" in country:
            try:
                validate_catalog(country["decisions"])
            except ValueError as error:
                raise ValueError(f"{country_id}: {error}") from error
        progress = country.get("decision_progress", {})
        if not isinstance(progress, dict):
            raise ValueError(f"{country_id}: Invalid decision progress.")
        completed = progress.get("completed", [])
        active = progress.get("active", {})
        cooldowns = progress.get("cooldowns", {})
        if (not isinstance(completed, list) or any(not isinstance(item, str) for item in completed)
                or not isinstance(active, dict)
                or any(not isinstance(k, str) or type(v) is not int or v < 1 for k, v in active.items())
                or not isinstance(cooldowns, dict)
                or any(not isinstance(k, str) or type(v) is not int or v < 1 for k, v in cooldowns.items())):
            raise ValueError(f"{country_id}: Invalid decision progress.")
    world.default_decisions = deepcopy(default)
    modifiers.validate_country_state(world)
