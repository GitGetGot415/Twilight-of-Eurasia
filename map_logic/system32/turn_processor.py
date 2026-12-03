from data.state_access import world_for, session_for
import asyncio
from map_logic.diplomacy import diplomacy_processor, treaty_effects
from map_logic.ai import (ai_movement, ai_research, ai_construction, ai_diplomacy,
                          scripted_events, ai_world, automation_logic)
from map_logic.system32 import (
    combat_processor,
    movement_processor,
    economy_processor,
    research_processor,
    hour_processor,
)
from map_logic.system32.time_handler import HOURS_PER_DAY
from map_logic import focus_trees
import data.constants as c
from data import queries

from map_logic.diplomacy import faction_records
from map_logic.system32 import unit_events, air_processor


def _reset_ai_progress(session_state, ai_total):
    for phase, total in (("proactive_tasks", ai_total), ("movement_tasks", ai_total), ("responsive_tasks", 0)):
        session_state.progress[phase].total = total
        session_state.progress[phase].completed = 0


def initialize_ai_progress(context, *, multi_turn=False):
    """Set known workloads and reset counts before preparing a turn."""
    world_state = world_for(context)
    ai_disabled = queries.get_scenario_flag(
        "ai_disabled", c.DEFAULT_AI_DISABLED, world_state.scenario_settings)
    # Normal turn setup has always shuffled here. Counting for multi-turn
    # progress must leave the existing simulation's random sequence alone.
    ai_total = len(queries.get_active_ai_nations(context, randomize=not multi_turn))
    if ai_disabled:
        ai_total = 0
    _reset_ai_progress(session_for(context), ai_total)


def run_hour(context):
    """One hour of battle and movement (hour_processor), then the next hour.

    Returns (provinces that changed owner, whether any unit moved, fought or
    died). The clock runs every hour but a day's last on the main thread;
    run_day runs the last one itself.
    """
    world_state = world_for(context)
    active = _resolve_hour(context)
    changed = [province for province in world_state.map_data.values()
               if province.get("owner", "Unclaimed") != province["_turn_start_owner"]]
    for province in changed:
        province["_turn_start_owner"] = province.get("owner", "Unclaimed")
    world_state.time_manager.hour += 1
    return changed, active


def _hour_step(context):
    with unit_events.record_phase("Battle"):
        hour_processor.process_battles(context)
    hour_processor.process_movement(context)
    combat_processor.check_for_post_combat_captures(context)


def _resolve_hour(context):
    world_state = world_for(context)
    # Capture rules judge a province by its owner when the hour began.
    for prov in world_state.map_data.values():
        prov["_turn_start_owner"] = prov.get("owner", "Unclaimed")
    if context.day_supply is None:
        context.day_supply = queries.freeze_combat_supply(context)
    with (unit_events.record_turn(context, visibility=context.day_visibility) as recorder,
          queries.combat_supply(context.day_supply)):
        unit_events.run_step(context, "Movement", _hour_step)
    return bool(recorder.rows)


async def run_rest_of_day(context):
    """The hours left in the day, then the day itself. For running many days at once."""
    time_manager = world_for(context).time_manager
    while time_manager.hour < HOURS_PER_DAY - 1 and not time_manager.campaign_ended:
        run_hour(context)
    await run_day(context)


async def run_day(context):
    """Run the last hour of a day and the next day's start.

    The hour's battles and movement run first. Then the AI gives unit orders:
    every AI nation on a day that starts a turn (every days_per_turn days),
    only those at war otherwise. On a turn's first day the rest of the old turn
    runs as well: the AI's diplomacy, research, focus and construction choices,
    scripted events, diplomacy, production queues, attrition, the economy,
    research and focuses. Their rates and timers all count turns.

    Runs on its own thread through run_background (data/platform.py). The
    `await asyncio.sleep(0)` calls between phases are harmless there.
    """
    world_state = world_for(context)
    if world_state.time_manager.campaign_ended:
        return
    _resolve_hour(context)
    new_turn = world_state.time_manager.next_day_starts_turn(
        queries.get_days_per_turn(world_state.scenario_settings))
    await _prepare_day(context, new_turn)
    with unit_events.record_turn(context):
        await _resolve_day(context, new_turn)


def _day_ai_nations(context, new_turn):
    """Every AI nation plans its units when a turn starts. Between turns only
    the nations at war replan; the rest keep following their orders."""
    nations = queries.get_active_ai_nations(context)
    if new_turn:
        return nations
    nation_data = world_for(context).nation_data
    return [name for name in nations if queries.get_enemies(name, nation_data)]


async def _prepare_day(context, new_turn):
    """Phase 1: the AI's decisions, then scripted events and diplomacy on a new turn."""
    world_state = world_for(context)
    session_state = session_for(context)
    print("\n" + "="*40)
    print("--- [PHASE 1] AI PREPARATION START ---")

    # --- NEW: Check if AI is turned off ---
    ai_disabled = queries.get_scenario_flag("ai_disabled", c.DEFAULT_AI_DISABLED, world_state.scenario_settings)
    ai_nations = [] if ai_disabled else _day_ai_nations(context, new_turn)

    if ai_nations:
        # One sweep of the map answers the border/strength/relation questions
        # every AI pass below would otherwise re-derive per nation, per target.
        # It is torn down in the finally so nothing can read a stale one next turn.
        context.ai_world = ai_world.build(context)

        try:
            if new_turn:
                # --- Basic Proactive AI & Grand Strategy ---
                print("[SYSTEM] Running Proactive AI...")
                proposals = ai_diplomacy.process_basic_proactive_ai(context)
                await asyncio.sleep(0)

                session_state.loading_status_text = "Running AI Research..."
                print("[SYSTEM] Running AI Research...")
                ai_research.process_ai_research(context)
                focus_trees.queue_ai_focuses(context)
                await asyncio.sleep(0)

                session_state.loading_status_text = "Running AI Economy & Construction..."
                print("[SYSTEM] Running AI Economy & Construction...")
                ai_construction.process_ai_economy_decisions(context, prioritize_naval_repairs=True)
                await asyncio.sleep(0)

            session_state.loading_status_text = "Generating AI Movement Orders..."
            print("[SYSTEM] Generating AI Movement Orders...")

            ai_movement.process_ai_unit_orders(context, countries=ai_nations)
            await asyncio.sleep(0)

            if new_turn:
                ai_diplomacy.commit_proposals(context, proposals)
        finally:

            # Every AI pass is done. Scripted events below can hand provinces
            # between nations, which would make the cached fronts and strengths
            # wrong, so the snapshot never outlives the passes it was built for.
            context.ai_world = None
    elif ai_disabled:
        print("[SYSTEM] AI is OFF. Skipping standard AI actions...")

        _reset_ai_progress(session_state, 0)

    if not new_turn:
        print("--- [PHASE 1] COMPLETE ---")
        return

    session_state.releases_this_turn = {}

    # --- Process Scripted Events ---
    # Moved here so AI can't immediately issue orders to units spawned by events this turn
    session_state.loading_status_text = "Running Scripted Events..."
    print("[SYSTEM] Running Scripted Events...")
    scripted_events.process_scripted_events(context)
    await asyncio.sleep(0)

    # MOVED: Diplomacy is now processed AFTER AI movement generation.
    session_state.loading_status_text = "Processing Pending Diplomacy..."
    print("[SYSTEM] Processing Pending Diplomacy...")
    diplomacy_processor.process_diplomacy_turn(context)
    await asyncio.sleep(0)

    print("--- [PHASE 1] COMPLETE ---")

def snapshot_history(context):
    world_state = world_for(context)
    turn_idx = str(world_state.time_manager.total_turns)

    # History is JSON data, so recursively copy its lists and dictionaries.
    # A shallow copy is not sufficient: province resources are dictionaries,
    # and nation data can contain lists of dictionaries (for example queued
    # deals).  Sharing either with live state lets later turn processing rewrite
    # an older history entry.
    def copy_history_value(value):
        if isinstance(value, dict):
            return {key: copy_history_value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [copy_history_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(copy_history_value(item) for item in value)
        return value

    nation_snap = copy_history_value(faction_records.saved_country_projection(world_state.nation_data))

    snapshot = {
        "date_str": world_state.time_manager.get_date_string(),
        "day": world_state.time_manager.day,
        "month": world_state.time_manager.month_index,
        "year": world_state.time_manager.year,
        "nation_data": nation_snap,
        "script_variables": copy_history_value(world_state.script_variables),
        "factions": copy_history_value(world_state.factions) if hasattr(world_state, "factions")
                    else faction_records.canonical_records(world_state.nation_data),
        "provinces": {}
    }
    
    # Use the shared save serializer so history and normal saves agree on the
    # province schema.  In particular, resources are a {name: amount} mapping,
    # not a list of resource names.
    for data in world_state.map_data.values():
        saved_province = queries.build_saved_province_data(data)
        snapshot["provinces"][data["json_key"]] = copy_history_value(saved_province)
    world_state.history[turn_idx] = snapshot

async def _resolve_day(context, new_turn):
    """Phase 2: the date, maintenance, air missions and bombardment, and on a
    new turn deployments and the economy (no map refreshes). Movement and
    battles run hourly (run_hour).

    Yields with `await asyncio.sleep(0)` between the major sub-phases -- see
    run_day's docstring for why.
    """
    world_state = world_for(context)
    session_state = session_for(context)
    print("\n--- [PHASE 2] TURN RESOLUTION START ---")
    
    recovering_units = [unit for province in world_state.map_data.values()
                        for unit in queries.units_with_air_cargo(province.get("units", []))
                        if queries.unit_is_air_drop_recovering(unit)]
    # Snapshot original owners for capture logic
    for prov in world_state.map_data.values():
        prov["_turn_start_owner"] = prov.get("owner", "Unclaimed")
        
    # Ghost War Cleanup
    active_nations = queries.get_politically_active_nations(
        world_state.map_data, world_state.nation_data)
    queries.cleanup_ghost_wars(world_state.nation_data, active_nations)

    if new_turn:
        focus_trees.start_queued(context)
    world_state.time_manager.next_day()
    if new_turn:
        world_state.time_manager.total_turns += 1

    print("[SYSTEM] Executing Unit Orders & Combat...")
    unit_events.run_step(context, "Unit maintenance", movement_processor.process_unit_maintenance_orders)
    await asyncio.sleep(0)

    if new_turn:
        # Process Queues (Deployments) so new units can defend
        print("[SYSTEM] Processing Queues (Deployments)...")
        unit_events.run_step(context, "Deployments", economy_processor.process_queues)
        await asyncio.sleep(0)

    # Supply stays as it is now through the day's hours, and so does the unit
    # report's view of who can see what.
    context.day_supply = queries.freeze_combat_supply(context)
    context.day_visibility = {}
    with queries.combat_supply(context.day_supply):
        unit_events.run_step(context, "Air missions", air_processor.process_air_orders)
        unit_events.run_step(context, "Bombardment", combat_processor.process_bombardments)
        combat_processor.check_for_post_combat_captures(context)
    await asyncio.sleep(0)

    # Exile any units left standing on foreign soil without a legal right to be there
    unit_events.run_step(context, "Return from foreign territory", movement_processor.process_stranded_units)

    # ...and re-embark anything left standing in the sea, which is the other way
    # a unit ends the turn somewhere it could never legally have moved to.
    unit_events.run_step(context, "Naval transport", movement_processor.process_beached_units)

    # Re-sync the turn-start snapshot to the now-settled owner. It must stay stale
    # (pre-capture) through combat/stranding above so order-of-execution doesn't
    # give an advantage, but leaving it stale afterward makes can_land_units_enter
    # evaluate entry against a province's owner from before it was captured for the
    # entire following order phase -- e.g. blocking a legal war-time move into a
    # newly-conquered province because the pre-conquest owner isn't an enemy.
    for prov in world_state.map_data.values():
        prov["_turn_start_owner"] = prov.get("owner", "Unclaimed")

    # Kill orphaned units and ghost wars
    unit_events.run_step(context, "Country removal", movement_processor.process_dead_nations)
    treaty_effects.expire_obsolete_peace(world_state.nation_data)
    if new_turn:
        unit_events.run_step(context, "Supply attrition", queries.apply_supply_attrition)
    # Disbands, combat losses, captures, and nation death can all change the
    # set of live units.  Armies are organizational metadata, so prune their
    # membership only after authoritative turn resolution has settled.
    queries.normalize_armies(world_state.nation_data, world_state.map_data)
    queries.finish_air_drop_recovery_turn(recovering_units)
    # Target-area returns are deliberately queued only after every submitted
    # movement order has resolved. They therefore become choices for the next
    # planning phase, never a hidden edit to a turn a player already submitted.
    queued_target_returns = queries.queue_idle_army_defense_orders(context)
    if queued_target_returns:
        print(f"[SYSTEM] Queued {queued_target_returns} army target-area return order(s).")
    await asyncio.sleep(0)

    if not new_turn:
        print("--- [PHASE 2] COMPLETE ---")
        return

    print("[SYSTEM] Calculating Economy...")
    economies = queries.calculate_all_economies(world_state.map_data, world_state.nation_data, context=context)
    economy_processor.process_economy(context, economies=economies)
    await asyncio.sleep(0)

    research_processor.process_national_research(context, economies=economies)
    focus_trees.tick(context)
    await asyncio.sleep(0)

    diplomacy_processor.report_release_territory_losses(context)

    if c.RECORD_HISTORY:
        # --- MULTI-TURN OPTIMIZATION ---
        multi_turns = session_state.progress["multi_turns"]
        is_multi = multi_turns.total > 0
        # The turn being resolved counts toward the existing snapshot window.
        near_batch_end = multi_turns.completed + 1 >= multi_turns.total - 1
        is_spectator = session_state.player_country == "Spectator"
        
        if is_multi and not near_batch_end and not is_spectator:
            pass # Skip deepcopying thousands of dictionaries on skipped turns
        else:
            print("[SYSTEM] Saving Turn History Snapshot...")
            snapshot_history(context)
    else:
        print("[SYSTEM] History Recording Disabled. Skipping Snapshot...")
    
    print("--- [PHASE 2] COMPLETE ---")
    print("="*40 + "\n")
    
    # --- PROCESS PLAYER AUTOMATION FOR NEXT TURN ---
    player = session_state.player_country
    if player and player != "Spectator":
        automation_logic.run_enabled_automation(context, world_state.nation_data.get(player, {}).get("automation", {}))
