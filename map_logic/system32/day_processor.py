from data.state_access import world_for
from map_logic.diplomacy import actions, guarantees, peace, war_actions
from map_logic.ai import (ai_armies, ai_research, ai_construction, ai_decisions, ai_diplomacy,
                          scripted_events, ai_world)
from map_logic.ai.ai_tuning import AI_PLAN_INTERVAL_DAYS
from map_logic.system32 import (
    combat_processor,
    movement_processor,
    industry_processor,
    research_processor,
    hour_processor,
    fronts,
)
from map_logic import decisions, focus_trees, modifiers
from data import queries
import time


# TEMPORARY [DAY TIME] timer: how long each phase of a day takes. Remove when done.
_laps = []


def lap(name):
    _laps.append((name, time.perf_counter()))


def print_laps():
    parts = [f"{name} {1000 * (end - start):.0f}" for (_, start), (name, end) in zip(_laps, _laps[1:])]
    total = 1000 * (_laps[-1][1] - _laps[0][1]) if _laps else 0
    print(f"[DAY TIME] {total:.0f} ms: " + ", ".join(parts))


def run_hour(context):
    """One hour of battle and movement (hour_processor), then the next hour.

    Returns (provinces that changed owner, whether any unit moved, fought or
    died). The clock runs every hour but a day's last on the main thread;
    run_day runs the last one itself.
    """
    world_state = world_for(context)
    active = _resolve_hour(context)
    changed = []
    for province in world_state.owner_changes:
        owner = province.get("owner", "Unclaimed")
        # A province taken twice is listed twice; the first one syncs it.
        if owner != province["_hour_start_owner"]:
            province["_hour_start_owner"] = owner
            changed.append(province)
    world_state.owner_changes.clear()
    world_state.time_manager.hour += 1
    return changed, active


def _resolve_hour(context):
    world_state = world_for(context)
    # Capture rules judge a province by its owner when the hour began. Only
    # the provinces that changed hands since the last hour can be out of date.
    for prov in world_state.owner_changes:
        prov["_hour_start_owner"] = prov.get("owner", "Unclaimed")
    world_state.owner_changes.clear()
    changes = world_state.front_owner_changes = {}
    try:
        return hour_processor.process_hour(context)
    finally:
        world_state.front_owner_changes = None
        fronts.update_ownership(world_state, changes)


def run_day(context):
    """Run the last hour of a day and the next day's start.

    The hour's battles and movement run first. Then the AI decides: each AI
    nation plans every AI_PLAN_INTERVAL_DAYS days, on its own day of that
    cycle (its diplomacy, research, focus, economy and unit orders), and the
    nations at war give their units orders every day. Scripted events,
    diplomacy, research, focuses, capitulation, manpower,
    construction, production, deployments and reinforcement run every day.

    Runs on its own thread through run_background (data/platform.py).
    The countries alive are worked out once, and again only after a province
    changes hands (queries.living_nations_snapshot).
    """
    _laps.clear()
    lap("start")
    with queries.living_nations_snapshot():
        _resolve_hour(context)
        lap("hour")
        _prepare_day(context)
        _resolve_day(context)


def _planners(world_state, nations):
    """The AI nations that plan today. A nation's place in nation_data gives
    its day of the AI_PLAN_INTERVAL_DAYS cycle, so the planning is spread
    evenly over the days instead of falling on one."""
    today = world_state.time_manager.day_number() % AI_PLAN_INTERVAL_DAYS
    places = {name: index for index, name in enumerate(world_state.nation_data)}
    return [name for name in nations if places[name] % AI_PLAN_INTERVAL_DAYS == today]


def _prepare_day(context):
    """Phase 1: the AI's decisions, then scripted events and diplomacy upkeep."""
    world_state = world_for(context)

    ai_disabled = queries.scenario_rule(world_state.scenario_settings, "ai_disabled")
    nations = [] if ai_disabled else queries.get_active_ai_nations(context)
    planners = _planners(world_state, nations)
    # Planners give all their units orders; the other nations at war replan
    # theirs every day, and the rest keep following their orders.
    planning = set(planners)
    unit_nations = [name for name in nations
                    if name in planning or queries.get_enemies(name, world_state.nation_data)]

    if unit_nations:
        # One sweep of the map answers the border/strength/relation questions
        # every AI pass below would otherwise re-derive per nation, per target.
        # It is torn down in the finally so nothing can read a stale one tomorrow.
        context.ai_world = ai_world.build(context)
        lap("ai world")

        try:
            if planners:
                ai_diplomacy.process_planners(context, planners)
                lap("ai diplomacy")

                ai_research.process_ai_research(context, countries=planners)
                focus_trees.select_ai_focuses(context, planners)
                lap("ai research+focus")

                ai_construction.process_ai_economy_decisions(context, countries=planners)
                lap("ai economy")
                ai_decisions.process_ai_decisions(context, countries=planners)
                lap("ai decisions")


            ai_armies.process_ai_unit_orders(context, countries=unit_nations)
            lap("ai units")
        finally:

            # Every AI pass is done. Scripted events below can hand provinces
            # between nations, which would make the cached fronts and strengths
            # wrong, so the snapshot never outlives the passes it was built for.
            context.ai_world = None

    ai_diplomacy.create_factions(context, nations)
    lap("ai factions")

    # --- Process Scripted Events ---
    # After the AI, so it can't immediately issue orders to units spawned by events today
    scripted_events.process_scripted_events(context)

    # Editor changes and scripted events can write wars and guarantees directly.
    guarantees.reconcile(world_state.nation_data)
    war_actions.reconcile_military_access(world_state.nation_data)
    lap("events+diplomacy")



def _resolve_day(context):
    """Phase 2: the date, maintenance, the day's economy, research and
    focuses (no map refreshes). Movement and battles run hourly (run_hour).
    """
    world_state = world_for(context)

    # Snapshot original owners for capture logic. Every owner change is listed
    # in owner_changes (ownership.conquer_province), so the other provinces
    # already match.
    for prov in world_state.owner_changes:
        prov["_hour_start_owner"] = prov.get("owner", "Unclaimed")

    # Ghost War Cleanup
    active_nations = queries.get_politically_active_nations(
        world_state.map_data, world_state.nation_data)
    queries.cleanup_ghost_wars(world_state.nation_data, active_nations)

    focus_trees.start_queued(context)
    world_state.time_manager.next_day()

    movement_processor.process_unit_maintenance_orders(context)
    lap("maintenance")

    # Construction, production and deployments, so new units can defend
    industry_processor.process_day(context)
    lap("industry")

    combat_processor.check_for_post_combat_captures(context)
    lap("captures")

    # Outside war a state is whole: its city's holder takes the rest of it.
    # Before the stranded units, so units left on land that changed hands go home today.
    peace.consolidate_states(context)
    lap("consolidate")

    # Exile any units left standing on foreign soil without a legal right to be there
    movement_processor.process_stranded_units(context)

    # ...and re-embark anything left standing in the sea, which is the other way
    # a unit ends the day somewhere it could never legally have moved to.
    movement_processor.process_beached_units(context)
    lap("stranded+beached")

    # Re-sync the owner snapshot to the now-settled owner. It must stay stale
    # (pre-capture) through combat/stranding above so order-of-execution doesn't
    # give an advantage, but leaving it stale afterward makes can_land_units_enter
    # evaluate entry against a province's owner from before it was captured for
    # the following hours -- e.g. blocking a legal war-time move into a
    # newly-conquered province because the pre-conquest owner isn't an enemy.
    for prov in world_state.owner_changes:
        prov["_hour_start_owner"] = prov.get("owner", "Unclaimed")
    world_state.owner_changes.clear()

    # Kill orphaned units and ghost wars
    movement_processor.process_dead_nations(context)
    lap("dead nations")
    actions.tick_day(context)
    lap("relations")
    peace.check_capitulations(context)
    lap("capitulations")
    # Disbands, combat losses, captures, and nation death can all change the
    # set of live units.  Armies are organizational metadata, so prune their
    # membership only after the day's resolution has settled.
    queries.prune_armies(world_state.nation_data, world_state.map_data)
    # Each day idle army members walk back to their target area, and armies
    # with a front take their places along it and go on with their offensives.
    queries.queue_idle_army_defense_orders(context)
    lap("army defense")
    fronts.order_all_armies(context)
    lap("fronts")

    research_processor.process_national_research(context)
    lap("research")
    modifiers.tick_day(context)
    decisions.tick(context)
    lap("modifiers+decisions")
    focus_trees.tick(context)
    lap("focus")

