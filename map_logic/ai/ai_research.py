from data.state_access import world_for
import data.constants as c
from map_logic.ai import ai_tuning
from data import queries
from map_logic.ai import ai_tech_eval, ai_unit_eval, ai_world

from map_logic.system32.research_processor import select_research


def process_ai_research(context, *, countries=None):
    """Automates research queueing for AI nations."""
    world_state = world_for(context)
    tech_tree = queries.get_tech_tree(context)
    if not tech_tree:
        return

    unit_library = queries.get_unit_library(context)
    factories = queries.count_factories(world_state.map_data)
    world = ai_world.for_screen(context)
    # Content stays fixed during this pass. Validate its index once for all countries.
    research_index = queries.get_unit_research_index(unit_library)

    ai_nations = queries.get_active_ai_nations(context) if countries is None else countries

    for ai_name in ai_nations:
        data = world_state.nation_data[ai_name]
        military_factories = factories.get(ai_name, {}).get(c.MILITARY_FACTORY, 0)

        queued = [project["tech_name"] for project in data.get("research_queue", [])]
        if len(queued) >= c.RESEARCH_SLOTS:
            continue

        res_levels = data.setdefault("research", {})

        available_techs = []
        for tech_key, t_data in tech_tree.items():
            if tech_key in queued or queries.research_start_error(tech_key, t_data, res_levels):
                continue
            # Fetch the historical year to avoid massive ahead-of-time penalties
            current_level = res_levels.get(tech_key, 0)
            years = t_data.get("years") or [1900]
            target_year = years[min(current_level, len(years) - 1)]
            available_techs.append((tech_key, target_year, t_data["cost"], current_level == 0))

        # Order by what each tech is actually worth to THIS nation right now --
        # how much better the unit it unlocks is than what we already field.
        #
        # The old sort was (years overdue, is it new, cost). Every already
        # historical tech ties at zero on the first term, so it came down to
        # "cheapest brand-new tech", with no notion of whether the thing it
        # unlocked was any use: an island power researched armour. The historical-pace
        # term survives, but as a multiplier on value rather than as the key.
        # Quality shifts the year the ahead-of-time penalty measures from.
        current_year = queries.get_research_year(world_state.nation_data, ai_name, world_state.time_manager.year)
        available_techs = _rank_for_nation(
            available_techs, ai_name, data, military_factories, world,
            unit_library, current_year, research_index=research_index)

        requested = _choose_research(queued, available_techs, res_levels, unit_library, research_index)
        if requested != queued:
            select_research(data, requested, tech_tree)


def _choose_research(queued, ranked, research, unit_library, research_index):
    """Takes the best techs, keeping at least one slot for the best tech that
    actually unlocks a unit. Which tech that is still comes from the valuation,
    so the units a nation faces can change what it researches.
    """
    reserved = ai_tuning.AI_RESEARCH_MILITARY_SLOTS
    requested = list(queued)
    military_taken = any(
        ai_tech_eval.units_unlocked_by(tech, research, unit_library, research_index=research_index)
        for tech in queued)

    while len(requested) < c.RESEARCH_SLOTS and ranked:
        slots_left = c.RESEARCH_SLOTS - len(requested)
        need_military = (not military_taken) and slots_left <= reserved

        pick = None
        if need_military:
            pick = next((t for t in ranked
                         if ai_tech_eval.units_unlocked_by(
                             t[0], research, unit_library, research_index=research_index)), None)
        if pick is None:
            pick = ranked[0]

        ranked.remove(pick)
        if ai_tech_eval.units_unlocked_by(pick[0], research, unit_library, research_index=research_index):
            military_taken = True

        requested.append(pick[0])
    return requested


def _rank_for_nation(available_techs, ai_name, data, military_factories, world,
                     unit_library, current_year, *, research_index=None):
    """Best-first order of the techs this nation could start next."""
    if not available_techs:
        return available_techs

    research = data.get("research", {})
    index = (queries.get_unit_research_index(unit_library)
             if research_index is None else research_index)
    candidates = ai_unit_eval.buildable_units(research, unit_library, research_index=index)
    volley, enemy_def, enemy_stack = ai_unit_eval.threat_profile(
        world, ai_name, unit_library, candidates)
    frontline = len(world.land_border_tiles.get(ai_name, ())) if world else 1

    ctx = ai_unit_eval.context(
        volley=volley, stack=max(1.0, c.COMBAT_WIDTH),
        enemy_def=enemy_def, enemy_stack=enemy_stack,
        frontline=max(1, frontline),
        coast=len(world.coast_tiles.get(ai_name, ())) if world else 0,
        budget=ai_unit_eval.spending_budget(military_factories))

    return ai_tech_eval.rank_available(
        available_techs, research, unit_library, ctx,
        set(candidates), current_year, research_index=index)
