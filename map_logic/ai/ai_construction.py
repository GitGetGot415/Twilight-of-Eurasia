"""The AI's economy, once a planning pass for each AI nation: construction, production
lines, and deployments.

Construction spreads civilian factories across available states. At war it builds
military factories; at peace it builds civilian factories while they are less
than AI_CIVILIAN_FACTORY_SHARE of all its factories, and military ones after.
A country with a navy to build builds a dockyard, in a state with a coastal
city, in place of a military factory while it has fewer than one dockyard per
AI_MILITARY_FACTORIES_PER_DOCKYARD military factories, and at least one.
It cores held states or expands infrastructure when it runs out of free sites.

Production lines follow ai_unit_eval: a shopping list of the units worth most
to the nation for the war it is in, picked one at a time against its role
targets, decides which units get lines and how many military factories each
gets, in proportion to the cost of equipment shortages and planned units.
Military factories make only land equipment; warships are not on the list.
While its navy is under the target its coast sets, the dockyards build the
best warship it has researched, however long that takes. Only units whose
equipment AI_PRODUCTION_HORIZON_DAYS of military factory output pays for are
on the list, and while the nation has fewer divisions than
provinces on its borders with countries that are not its friends, it buys the
cheapest division. Every model a waiting unit is missing gets at least one
factory.

Deployment queues divisions and crews available hulls in states whose cored
cities it holds. Divisions whose main equipment sits unused in the stockpile
go first; after that it queues only while the equipment still to make fits in
the ai_queue_days rule's days of military factory output and the manpower the
queue still needs fits in the manpower pool. At war, land units deploy in the
states with an enemy next door, if there are any. Queued units whose area was
lost get a new one.
"""

import random

import data.constants as c
from data import queries
from data.queries import equipment
from data.state_access import world_for
from map_logic.actions import production_actions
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
        navy = _naval_need(len(world.land_border_tiles.get(ai_name, ())), len(world.coast_tiles.get(ai_name, ()))) > 0
        _construct(context, ai_name, data, my_provs, industry, at_war, navy)
        plans, backlog = _plan_production(context, world, ai_name, data, industry, unit_library, research_index)
        _deploy(context, ai_name, data, my_provs, unit_library, at_war, plans, backlog, industry["military"],
                queries.scenario_rule(world.scenario_settings, "ai_queue_days"))


def rebalance_production(context, countries, factories, unit_library):
    """Reallocate equipment lines after a factory change, without ordering new projects or units."""
    active = set(queries.get_active_ai_nations(context, randomize=False)) & countries
    if not active:
        return
    world = ai_world.build(context)
    research_index = queries.get_unit_research_index(unit_library)
    for country in sorted(active):
        industry = queries.get_industry(country, world.nation_data, factories[country])
        _plan_production(context, world, country, world.nation_data[country], industry,
                         unit_library, research_index, rebalance=True)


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

def _construct(context, ai_name, data, my_provs, industry, at_war, navy):
    """Keep the construction teams spread across different states. `navy`: the
    country has a coast worth a navy, so it keeps dockyards."""
    queue = data.setdefault("construction", [])
    wanted = industry["civilian"] // c.MAX_FACTORIES_PER_PROJECT + 1
    queued_sites = {project["province"] for project in queue}
    if len(queued_sites) >= wanted:
        return
    counts = {c.CIVILIAN_FACTORY: industry["civilian"], c.MILITARY_FACTORY: industry["military"],
              c.DOCKYARD: industry["dockyards"]}
    for project in queue:
        if project["building"] in counts:
            counts[project["building"]] += 1

    # Cities with no queued work or nearby fighting.
    sites = []
    for prov in my_provs:
        if (prov["id"] not in queued_sites and queries.get_victory_points(prov)
                and not _is_frontline(context, ai_name, prov)):
            used, total = queries.get_factory_slots(context, ai_name, prov)
            needs_core = not queries.has_core(ai_name, prov)
            sites.append((prov, total - used, needs_core))

    # Prefer free factory slots, then unlock uncored sites, then expand capacity.
    sites.sort(key=lambda entry: (not entry[2] and entry[1] > 0, entry[2], entry[1]), reverse=True)
    for site, free_slots, needs_core in sites:
        if len(queued_sites) >= wanted:
            break
        total = sum(counts.values())
        civilian_share = counts[c.CIVILIAN_FACTORY] / total if total else 0.0
        building = (c.MILITARY_FACTORY if at_war or civilian_share >= ai_tuning.AI_CIVILIAN_FACTORY_SHARE
                    else c.CIVILIAN_FACTORY)
        if (building == c.MILITARY_FACTORY and navy and site.get("is_coastal")
                and counts[c.DOCKYARD] < max(1, counts[c.MILITARY_FACTORY]
                                             // ai_tuning.AI_MILITARY_FACTORIES_PER_DOCKYARD)):
            building = c.DOCKYARD
        if needs_core:
            building = c.CORE_PROJECT
        elif free_slots <= 0:
            building = c.INFRASTRUCTURE
        try:
            production_actions.queue_construction(context, ai_name, site, building, authority="ai")
        except ValueError:
            continue
        queued_sites.add(site["id"])
        if building in counts:
            counts[building] += 1


# --- Production lines ---

def _plan_production(context, world, ai_name, data, industry, unit_library, research_index, *, rebalance=False):
    """Translate planned divisions and shortages into demand for equipment models."""
    military, dockyards = industry["military"], industry["dockyards"]
    production_actions.trim_line_factories(data, industry)
    if military <= 0 and dockyards <= 0:
        return [], 0
    research = data.get("research", {})
    candidates = [name for name in ai_unit_eval.buildable_units(research, unit_library, research_index=research_index)
                  if queries.is_unit_unlocked(name, research, unit_library, context=context)]
    volley, enemy_def, enemy_stack = ai_unit_eval.threat_profile(world, ai_name, unit_library, candidates)
    land_border = len(world.land_border_tiles.get(ai_name, ()))
    coast = len(world.coast_tiles.get(ai_name, ()))
    ctx = ai_unit_eval.context(
        volley=volley, stack=max(1.0, c.COMBAT_WIDTH), enemy_def=enemy_def, enemy_stack=enemy_stack,
        frontline=max(1, land_border), coast=coast, budget=ai_unit_eval.spending_budget(military),
        naval_budget=ai_unit_eval.spending_budget(dockyards, c.DOCKYARD_OUTPUT))

    units = [unit for unit, _province in world.units_by_owner.get(ai_name, ())]
    queue = data.get("deployments", ()) if queries.training_rate(data) > 0 else ()
    stockpile = data.get("stockpile", {})
    products, templates = equipment.catalog(unit_library)
    available = equipment.available_products(unit_library, research, context=context)
    owned = [queries.get_base_unit_type(unit) for unit in units]
    owned += [item["unit"] for item in queue]
    owned += [name for name, amount in stockpile.items()
              if unit_library.get(name, {}).get("naval_unit") for _ in range(int(amount))]
    values = ai_unit_eval.evaluate(sorted(set(candidates) | set(owned)), unit_library, ctx)
    have = {}
    for name in owned:
        if name in values:
            value = values[name]
            have[value.role] = have.get(value.role, 0) + value.weight
    # Land units only: a unit whose equipment the horizon's output does not pay for is not on the list.
    buildable = {name: values[name] for name in candidates
                 if name in values and not values[name].naval
                 and equipment.unit_cost(name, unit_library) <= ctx.budget}
    naval_need = _naval_need(land_border, coast)
    targets = ai_unit_eval.role_targets(ctx, naval_need=naval_need, values=buildable)
    # The dockyards build the best researched warship while the navy is under its target.
    warship = max((values[name] for name in candidates if name in values and values[name].naval and name in available),
                  key=lambda value: (value.score, value.name), default=None)

    # Until the borders are manned, the cheapest division is bought.
    divisions = sum(1 for unit in units if queries.is_land_combatant(unit))
    divisions += sum(1 for item in queue if item["unit"] in templates)
    cover = world.border_cover(ai_name)
    cheapest = min((name for name in buildable if name in templates),
                   key=lambda name: (equipment.unit_cost(name, unit_library), name), default=None)

    spend = {}
    plans = []
    for _ in range(ai_tuning.AI_PRODUCTION_PICKS):
        if cheapest is not None and divisions < cover:
            pick = buildable[cheapest]
        else:
            pick, _score = ai_unit_eval.pick_next(buildable, have, targets)
        if pick is None:
            break
        if pick.name in templates:
            plans.append(pick.name)
            divisions += 1
            orders = templates[pick.name].values()
        else:
            orders = [(pick.name, 1)]
        for model, quantity in orders:
            if model in available:
                spend[model] = spend.get(model, 0) + quantity * products[model].cost
        have[pick.role] = have.get(pick.role, 0) + pick.weight

    # Cover current land shortages before putting capacity into future divisions.
    active_need = {}
    models = equipment.models_by_slot(available)
    for slot, missing in equipment.shortages(units, queue, templates, stockpile).items():
        compatible = models.get(slot, ())
        if compatible:
            model = max(compatible, key=lambda name: spend.get(name, 0))
            active_need[model] = missing * products[model].cost
    short = set(active_need)
    backlog = sum(active_need.values())
    # Military factories cover the land equipment; dockyards cover the warships.
    if land := active_need or {name: cost for name, cost in spend.items() if products[name].slot}:
        _assign_factories(context, ai_name, data, land, military, available, short, rebalance=rebalance)
    if dockyards and warship is not None and have.get(ai_unit_eval.ROLE_NAVAL, 0) < naval_need:
        _assign_factories(context, ai_name, data, {warship.name: products[warship.name].cost}, dockyards,
                          available, set(), rebalance=rebalance, naval=True)
    return _priced_plans(units, queue, stockpile, products, templates, buildable, plans), backlog


def _priced_plans(units, queue, stockpile, products, templates, buildable, plans):
    """The divisions to queue, each with the cost of the equipment still to make for it.

    Divisions whose main equipment already sits unused in the stockpile go first."""
    free = equipment.quantities(stockpile)
    free.subtract(equipment.shortages(units, queue, templates, {}))
    spare = +free
    stocked = []
    for name in sorted(buildable, key=lambda name: buildable[name].score, reverse=True):
        if requirements := templates.get(name):
            slot = max(requirements, key=lambda slot: products[requirements[slot][0]].cost * requirements[slot][1])
            count = int(spare[slot] // requirements[slot][1])
            spare[slot] -= count * requirements[slot][1]
            stocked += [name] * count
    priced = []
    for name in stocked + plans:
        cost = 0
        for slot, (model, quantity) in templates[name].items():
            used = min(quantity, max(0, free[slot]))
            free[slot] -= used
            cost += (quantity - used) * products[model].cost
        priced.append((name, cost))
    return priced


def _assign_factories(context, ai_name, data, spend, military, buildable, missing, *, rebalance=False,
                      naval=False):
    """Moves the military factories toward the shopping list's units, in proportion
    to what it spends on each, keeping existing lines (and their efficiency).
    With `naval`, `military` is the dockyards and only ship lines change; else
    only land equipment lines change.

    Every model in `missing` gets at least one factory while there are enough to
    go round: a division trains only once all its equipment is in, so cheap
    rifles and trucks rounding down to no factories would stall it for good.
    Routine passes move at most AI_FACTORY_MOVE_SHARE of capacity.
    After capacity changes, assignments can reach their targets in one pass.
    A line left with no factories is deleted, as every line is, and so is one
    whose unit can no longer be built. A unit wanting more than
    LINE_MAX_FACTORIES gets another line."""
    total = sum(spend.values())
    shares = {name: military * points / total for name, points in spend.items()}
    wanted = {name: int(share) for name, share in shares.items()}
    # Hand the factories lost to rounding down to the largest remainders.
    for name in sorted(shares, key=lambda name: shares[name] - wanted[name], reverse=True)[:military - sum(wanted.values())]:
        wanted[name] += 1
    for name in sorted(missing):
        donors = [other for other in wanted if wanted[other] > 1]
        if not wanted[name] and donors:
            # Take it from the line furthest over its share.
            wanted[max(donors, key=lambda other: wanted[other] - shares[other])] -= 1
            wanted[name] = 1

    lines = data.setdefault("production", [])

    def own(line):
        return queries.is_naval_line(line) == naval

    for index in reversed(range(len(lines))):
        if own(lines[index]) and lines[index]["product"] not in buildable:
            production_actions.remove_production_line(context, ai_name, index, authority="ai")

    # Take factories off the lines over their share.
    moves = military if rebalance else max(1, round(military * ai_tuning.AI_FACTORY_MOVE_SHARE))
    left = dict(wanted)
    # A line cut to no factories is deleted, so each one is found again by identity.
    for line in list(lines):
        if not own(line):
            continue
        cut = min(line["factories"] - max(0, left.get(line["product"], 0)), moves)
        if cut > 0:
            index = next(index for index, other in enumerate(lines) if other is line)
            production_actions.set_line_factories(context, ai_name, index, line["factories"] - cut,
                                                  authority="ai")
            moves -= cut
        left[line["product"]] = left.get(line["product"], 0) - line["factories"]

    # Give the free factories to the units furthest under their share.
    current = {}
    for line in lines:
        if own(line):
            current[line["product"]] = current.get(line["product"], 0) + line["factories"]
    free = military - sum(current.values())
    for name in sorted(wanted, key=lambda name: wanted[name] - current.get(name, 0), reverse=True):
        need = min(free, wanted[name] - current.get(name, 0))
        while need > 0:
            index = next((index for index, line in enumerate(lines)
                          if own(line) and line["product"] == name and line["factories"] < c.LINE_MAX_FACTORIES),
                         None)
            if index is None:
                try:
                    production_actions.add_production_line(context, ai_name, name, authority="ai")
                except ValueError:
                    break
                index = len(lines) - 1
                before = 0
            else:
                before = lines[index]["factories"]
            production_actions.set_line_factories(context, ai_name, index, before + need, authority="ai")
            given = lines[index]["factories"] - before
            if given <= 0:
                break
            need -= given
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

def _deploy(context, ai_name, data, my_provs, unit_library, at_war, plans, backlog, factories, queue_days):
    """Queue divisions while the equipment still to make for them fits in
    queue_days of military factory output and the manpower the queue still
    needs fits in the pool, give queued units that lost their area a new one,
    and crew available warships."""
    if queries.training_rate(data) <= 0:
        return
    sites = [prov for prov in my_provs
             if queries.get_victory_points(prov) and queries.has_core(ai_name, prov)
             and not queries.is_province_in_active_combat(context, prov)]
    if not sites:
        return
    threatened = {prov.get("state") for prov in my_provs
                  if at_war and queries.has_core(ai_name, prov) and _is_frontline(context, ai_name, prov)}
    options = [city for city in sites if city["state"] in threatened] or sites
    for key, group in queries.deployment_groups(data.get("deployments", ())).items():
        if group[0]["province"] is None:
            choices = sites if unit_library.get(group[0]["unit"], {}).get("naval_unit") else options
            for city in random.sample(choices, len(choices)):
                try:
                    production_actions.set_deployment_site(context, ai_name, key, city, authority="ai")
                    break
                except ValueError:
                    continue

    budget = factories * c.MILITARY_FACTORY_OUTPUT * queue_days
    deployments = data.get("deployments", ())
    queued = any(not unit_library.get(item["unit"], {}).get("naval_unit") for item in deployments)
    manpower = data.get("manpower", 0) - sum(
        max(0, unit_library.get(item["unit"], {}).get("cost_manpower", 0) - item.get("manpower", 0))
        for item in deployments)
    for name, cost in plans:
        needed = unit_library[name].get("cost_manpower", 0)
        # Always keep one division in training.
        if queued and (backlog + cost > budget or needed > manpower):
            continue
        production_actions.queue_deployment(context, ai_name, random.choice(options), name, authority="ai")
        backlog += cost
        manpower -= needed
        queued = True

    stockpile = data.get("stockpile", {})
    fleet = [queries.get_base_unit_type(unit) for province in my_provs for unit in province.get("units", ())
             if unit.get("owner") == ai_name and unit.get("naval_unit")]
    for name in sorted(stockpile):
        if not unit_library.get(name, {}).get("naval_unit") or stockpile[name] < 1:
            continue
        ports = [port for port in (queries.get_deployment_site(context, ai_name, city, name) for city in sites)
                 if port is not None and not queries.is_province_in_active_combat(context, port)]
        reserve = fleet.count(name) * ai_tuning.AI_REINFORCEMENT_RESERVE
        for _ in range(max(0, int(stockpile[name] - reserve))):
            if not ports:
                break
            try:
                production_actions.queue_deployment(context, ai_name, random.choice(ports), name, authority="ai")
            except ValueError:
                break

