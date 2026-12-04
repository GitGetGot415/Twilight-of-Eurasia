from data.state_access import world_for, session_for
import data.constants as c
from map_logic.ai import ai_tuning
from data import queries
from map_logic.ai import ai_tech_eval, ai_unit_eval, ai_world

from map_logic.system32.research_processor import enqueue_research


def process_ai_research(context, *, countries=None):
    """Automates research queueing for AI nations."""
    world_state = world_for(context)
    # REPLACED DISK I/O WITH CACHED QUERIES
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

        queue = data.setdefault("research_queue", [])
        
        # AI can only research c.RESEARCH_SLOTS things at a time
        if len(queue) >= c.RESEARCH_SLOTS:
            continue

        res_levels = data.setdefault("research", {})

        available_techs = []
        for tech_key, t_data in tech_tree.items():
            cur_lvl = res_levels.get(tech_key, 0)
            max_lvl = t_data["max_lvl"]
            
            # Skip if fully researched
            if cur_lvl >= max_lvl:
                continue
            
            # Skip if already in queue
            is_researching = any(q["tech_name"] == tech_key for q in queue)
            if is_researching:
                continue

            lvl_to_research = cur_lvl + 1
            
            # --- THE FIX: Use the centralized query that knows how to do math ---
            reqs = queries.get_tech_requirements(t_data, lvl_to_research)
            if not queries.check_tech_requirements(res_levels, reqs, lvl_to_research):
                continue

            # Fetch the historical year to avoid massive ahead-of-time penalties
            years = t_data.get("years", [1900] * max_lvl)
            target_year = years[min(lvl_to_research - 1, len(years)-1)]
            
            is_new_tech = cur_lvl == 0

            available_techs.append((tech_key, target_year, t_data.get("cost", 300), is_new_tech))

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

        _fill_queue(queue, available_techs, data.get("research", {}),
                    unit_library, tech_tree, research_index=research_index)


def _fill_queue(queue, ranked, research, unit_library, tech_tree, *, research_index=None):
    """Takes the best techs, keeping at least one slot for the best tech that
    actually unlocks a unit. Which tech that is still comes from the valuation,
    so a nation facing armour and a nation facing militia make different choices.
    """
    reserved = ai_tuning.AI_RESEARCH_MILITARY_SLOTS
    index = (queries.get_unit_research_index(unit_library)
             if research_index is None else research_index)
    military_taken = any(
        ai_tech_eval.units_unlocked_by(q["tech_name"], research, unit_library, research_index=index)
        for q in queue)

    while len(queue) < c.RESEARCH_SLOTS and ranked:
        slots_left = c.RESEARCH_SLOTS - len(queue)
        need_military = (not military_taken) and slots_left <= reserved

        pick = None
        if need_military:
            pick = next((t for t in ranked
                         if ai_tech_eval.units_unlocked_by(t[0], research, unit_library, research_index=index)), None)
        if pick is None:
            pick = ranked[0]

        ranked.remove(pick)
        if ai_tech_eval.units_unlocked_by(pick[0], research, unit_library, research_index=index):
            military_taken = True

        enqueue_research(queue, pick[0], pick[2])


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
