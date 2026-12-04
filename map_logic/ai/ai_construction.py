"""The AI's economy, once a turn for each AI nation: construction, production
lines, deployments, coring, and standing down militia at peace.

Construction keeps every available civilian factory busy. At war it builds
military factories; at peace it builds civilian factories while they are less
than AI_CIVILIAN_FACTORY_SHARE of all its factories, and military ones after.

Production lines follow ai_unit_eval: a shopping list of the units worth most
to the nation for the war it is in, picked one at a time against its role
targets, decides which units get lines and how many military factories each
gets, in proportion to the production points the list spends on it.

Deployment sends out whatever equipment the stockpile holds, beyond a reserve
kept for reinforcement, while manpower lasts, in the states whose cored city
it holds. At war, land units deploy in the states with an enemy next door, if
there are any.

Conscription at war gives up manpower for the damage bonus while the bank is
large.
"""

import random

import data.constants as c
from data import queries
from data.state_access import world_for
from map_logic.actions import production_actions, unit_actions
from map_logic.ai import ai_tuning, ai_unit_eval, ai_world


def process_ai_economy_decisions(context, *, countries=None):
    world_state = world_for(context)
    unit_library = queries.get_unit_library(context)
    # Parsed once for the pass, as process_ai_research does.
    research_index = queries.get_unit_research_index(unit_library)
    world = ai_world.for_screen(context)
    factories = queries.count_factories(world_state.map_data)

    nation_provs = {}
    for prov in world_state.map_data.values():
        owner = prov.get("owner")
        if owner and not queries.is_water_province(prov):
            nation_provs.setdefault(owner, []).append(prov)

    for ai_name in queries.get_active_ai_nations(context) if countries is None else countries:
        data = world_state.nation_data[ai_name]
        my_provs = nation_provs.get(ai_name, [])
        if not my_provs:
            continue
        at_war = bool(queries.get_enemies(ai_name, world_state.nation_data))
        industry = queries.get_industry(ai_name, world_state.nation_data, factories.get(ai_name))
        _construct(context, ai_name, data, my_provs, industry, at_war)
        _plan_production(context, world, ai_name, data, industry, unit_library, research_index)
        _deploy(context, ai_name, data, my_provs, unit_library, at_war)
        _set_conscription(data, my_provs, at_war)
        _disband_peacetime_militia(context, ai_name, my_provs, at_war)
        _apply_coring_priority(context, ai_name, data, my_provs)


def _is_frontline(context, ai_name, prov):
    """Whether a province is under attack or has an enemy standing next door."""
    world_state = world_for(context)
    if queries.is_province_in_active_combat(context, prov):
        return True
    for n_id in prov.get("neighbors", []):
        n_prov = world_state.id_to_province.get(n_id)
        if not n_prov:
            continue
        visible_units = queries.filter_visible_units(n_prov.get("units", []), ai_name, n_prov, world_state.nation_data)
        for u in visible_units:
            if queries.are_at_war(ai_name, u.get("owner"), world_state.nation_data):
                return True
    return False


# --- Construction ---

def _construct(context, ai_name, data, my_provs, industry, at_war):
    """Keeps one project for every MAX_FACTORIES_PER_PROJECT available civilian
    factories, plus one, in the states with the most free factory slots."""
    queue = data.setdefault("construction", [])
    wanted = industry["available_civilian"] // c.MAX_FACTORIES_PER_PROJECT + 1
    if len(queue) >= wanted:
        return
    counts = {c.CIVILIAN_FACTORY: industry["civilian"], c.MILITARY_FACTORY: industry["military"]}
    for project in queue:
        if project["building"] in counts:
            counts[project["building"]] += 1

    # [city, free slots] of each state whose city is cored and away from the front.
    sites = []
    for prov in my_provs:
        if (prov.get("city") and prov.get("state") and queries.has_core(ai_name, prov)
                and not _is_frontline(context, ai_name, prov)):
            used, total = queries.get_factory_slots(context, ai_name, prov)
            if used < total:
                sites.append([prov, total - used])

    while len(queue) < wanted and sites:
        site = max(sites, key=lambda site: site[1])
        total = counts[c.CIVILIAN_FACTORY] + counts[c.MILITARY_FACTORY]
        civilian_share = counts[c.CIVILIAN_FACTORY] / total if total else 0.0
        building = (c.MILITARY_FACTORY if at_war or civilian_share >= ai_tuning.AI_CIVILIAN_FACTORY_SHARE
                    else c.CIVILIAN_FACTORY)
        try:
            production_actions.queue_construction(context, ai_name, site[0], building, authority="ai")
        except ValueError:
            sites.remove(site)
            continue
        site[1] -= 1
        if site[1] <= 0:
            sites.remove(site)
        counts[building] += 1


# --- Production lines ---

def _plan_production(context, world, ai_name, data, industry, unit_library, research_index):
    """Points every military factory at the units the nation wants most."""
    if industry["military"] <= 0:
        return
    candidates = ai_unit_eval.buildable_units(data.get("research", {}), unit_library, research_index=research_index)
    volley, enemy_def, enemy_stack = ai_unit_eval.threat_profile(world, ai_name, unit_library, candidates)
    land_border = len(world.land_border_tiles.get(ai_name, ()))
    coast = len(world.coast_tiles.get(ai_name, ()))
    ctx = ai_unit_eval.context(
        volley=volley, stack=max(1.0, c.COMBAT_WIDTH), enemy_def=enemy_def, enemy_stack=enemy_stack,
        frontline=max(1, land_border), coast=coast, budget=ai_unit_eval.spending_budget(industry["military"]))

    # What the nation has: units on the map, in training, and in the stockpile.
    owned = [unit.get("type", "") for unit, _province in world.units_by_owner.get(ai_name, ())]
    owned += [item["unit"] for item in data.get("deployments", [])]
    owned += [name for name, amount in data.get("stockpile", {}).items() for _ in range(int(amount))]
    values = ai_unit_eval.evaluate(sorted(set(candidates) | set(owned)), unit_library, ctx)
    have = {}
    for name in owned:
        if name in values:
            value = values[name]
            have[value.role] = have.get(value.role, 0) + value.weight
    buildable = {name: value for name, value in values.items() if name in set(candidates)}
    targets = ai_unit_eval.role_targets(ctx, naval_need=_naval_need(land_border, coast), values=buildable)

    # The shopping list, in production points per unit type.
    spend = {}
    for _ in range(ai_tuning.AI_PRODUCTION_PICKS):
        pick, _score = ai_unit_eval.pick_next(buildable, have, targets)
        if pick is None:
            break
        spend[pick.name] = spend.get(pick.name, 0) + max(1, pick.stats.get("cost", 0))
        have[pick.role] = have.get(pick.role, 0) + pick.weight
    if not spend:
        return
    _assign_factories(context, ai_name, data, spend, industry["military"], set(candidates))


def _assign_factories(context, ai_name, data, spend, military, buildable):
    """Moves the military factories toward the shopping list's units, in proportion
    to what it spends on each, keeping existing lines (and their efficiency).

    At most AI_FACTORY_MOVE_SHARE of the factories leave a line in one turn.
    A line the list does not want this time keeps its efficiency with no
    factories; it goes only when its unit can no longer be built."""
    total = sum(spend.values())
    shares = {name: military * points / total for name, points in spend.items()}
    wanted = {name: int(share) for name, share in shares.items()}
    # Hand the factories lost to rounding down to the largest remainders.
    for name in sorted(shares, key=lambda name: shares[name] - wanted[name], reverse=True)[:military - sum(wanted.values())]:
        wanted[name] += 1

    lines = data.setdefault("production", [])
    for index in reversed(range(len(lines))):
        if lines[index]["unit"] not in buildable:
            production_actions.remove_production_line(context, ai_name, index, authority="ai")

    # Take factories off the lines over their share, a few a turn.
    moves = max(1, round(military * ai_tuning.AI_FACTORY_MOVE_SHARE))
    for index, line in enumerate(lines):
        cut = min(line["factories"] - wanted.get(line["unit"], 0), moves)
        if cut > 0:
            production_actions.set_line_factories(context, ai_name, index, line["factories"] - cut,
                                                  authority="ai")
            moves -= cut

    # Give the free factories to the lines furthest under their share.
    current = {line["unit"]: line["factories"] for line in lines}
    free = military - sum(current.values())
    for name in sorted(wanted, key=lambda name: wanted[name] - current.get(name, 0), reverse=True):
        given = min(free, wanted[name] - current.get(name, 0))
        if given <= 0:
            continue
        index = next((index for index, line in enumerate(lines) if line["unit"] == name), None)
        if index is None:
            production_actions.add_production_line(context, ai_name, name, authority="ai")
            index = len(lines) - 1
        production_actions.set_line_factories(context, ai_name, index, current.get(name, 0) + given,
                                              authority="ai")
        free -= given


def _naval_need(land_border_count, sea_border_count):
    """How many warships this nation's coastline justifies.

    Two beach tiles and a land war on the other side is not a reason to build a navy.
    """
    if sea_border_count <= 0:
        return 0.0
    if sea_border_count < ai_tuning.AI_MIN_COAST_FOR_NAVY and land_border_count > 0:
        return 0.0
    return float(sea_border_count) * ai_tuning.AI_NAVY_PER_COAST_TILE


# --- Deployment ---

def _deploy(context, ai_name, data, my_provs, unit_library, at_war):
    """Deploys stockpiled equipment beyond a reserve for reinforcement."""
    stockpile = data.get("stockpile", {})
    if not any(amount >= 1 for amount in stockpile.values()):
        return
    fielded = {}
    for prov in my_provs:
        for unit in prov.get("units", ()):
            if unit.get("owner") == ai_name:
                fielded[unit.get("type")] = fielded.get(unit.get("type"), 0) + 1
    # The cities units can deploy in, and the coast ships deploy at.
    sites = [prov for prov in my_provs
             if prov.get("city") and prov.get("state") and queries.has_core(ai_name, prov)
             and not queries.is_province_in_active_combat(context, prov)]
    ports = None
    # Threatened states first, so new units defend them. Looked for only when
    # land equipment is waiting, as it checks every neighbour.
    front = None
    for name, amount in sorted(stockpile.items()):
        reserve = fielded.get(name, 0) * ai_tuning.AI_REINFORCEMENT_RESERVE
        if amount - 1 < reserve:
            continue
        if unit_library.get(name, {}).get("naval_unit", False):
            if ports is None:
                ports = [port for port in (queries.get_deployment_site(context, ai_name, city, name)
                                           for city in sites)
                         if port is not None and not queries.is_province_in_active_combat(context, port)]
            options = ports
        else:
            if front is None:
                threatened = {prov.get("state") for prov in my_provs
                              if at_war and queries.has_core(ai_name, prov) and _is_frontline(context, ai_name, prov)}
                front = [city for city in sites if city["state"] in threatened]
            options = front or sites
        while options and stockpile.get(name, 0) - 1 >= reserve:
            try:
                production_actions.queue_deployment(context, ai_name, random.choice(options), name, authority="ai")
            except ValueError:
                break


def _set_conscription(data, my_provs, at_war):
    """At war, gives up manpower for the damage bonus while the bank is large
    (see AI_MANPOWER_BANK_LOW_DAYS). At peace, keeps it all."""
    gross = sum(queries.get_province_manpower(prov) for prov in my_provs)
    if not at_war or gross <= 0:
        data["conscription_slider"] = 1.0
        return
    low, high = ai_tuning.AI_MANPOWER_BANK_LOW_DAYS, ai_tuning.AI_MANPOWER_BANK_HIGH_DAYS
    surplus = min(1.0, max(0.0, (data.get("manpower", 0) / gross - low) / (high - low)))
    data["conscription_slider"] = round(1.0 - surplus * (1.0 - ai_tuning.AI_MIN_CONSCRIPTION), 2)


def _disband_peacetime_militia(context, ai_name, my_provs, at_war):
    """Militia are for wars. At peace, stand them down; their equipment and
    manpower go back to the stockpile."""
    if at_war:
        return
    for prov in my_provs:
        for u in prov.get("units", []):
            if (u.get("owner") == ai_name
                    and queries.get_base_unit_name(u.get("type", ""), context=context) == "Militia"
                    and u.get("order", {}).get("type") != "DISBAND"):
                unit_actions.apply_action(context, ai_name, prov, u, {"type": "DISBAND"}, authority="ai")


# --- Coring ---

def _apply_coring_priority(context, ai_name, data, my_provs):
    """Spends surplus manpower coring the best uncored province, factories first."""
    world_state = world_for(context)
    if (not queries.is_administrative_action_enabled("CORE", world_state.scenario_settings)
            or data.get("manpower", 0) <= ai_tuning.AI_SURPLUS_MANPOWER_FOR_CORING):
        return
    has_any_core = queries.nation_has_any_core(ai_name, world_state.map_data)
    valid_uncored = [p for p in my_provs if ai_name not in p.get("cores", [])
                     and not any(q.get("order_type") == "CORE" for q in p.get("building_queue", []))
                     and queries.province_can_be_cored(ai_name, p, world_state.id_to_province, has_any_core)]
    if not valid_uncored:
        return
    valid_uncored.sort(key=lambda p: (queries.has_factory(p), p.get("is_coastal", False)), reverse=True)
    try:
        production_actions.submit_administration(context, ai_name, valid_uncored[0], "CORE", authority="ai")
    except ValueError:
        pass
