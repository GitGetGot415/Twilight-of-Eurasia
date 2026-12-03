"""The real-time clock.

The map screen calls update_clock every frame. While the clock runs and the
current speed's interval has passed, the next in-game hour of battle and
movement runs (turn_processor.run_hour), on the main thread between frames;
at the fastest speed, as many hours as fit in FAST_HOURS_MS.
The last hour of a day runs on a background thread together with the next
day's start (turn_processor.run_day), and the map keeps drawing; the clock
waits for it before the next hour.

The map shows what the hours changed at most every MAP_REFRESH_MS, since at the
faster speeds several hours pass between two refreshes worth seeing.
"""

from data.state_access import world_for, session_for
import pygame
from data.platform import run_background
from data import queries
from map_logic.system32 import turn_processor
from map_logic.system32.time_handler import HOURS_PER_DAY

import traceback

# Real seconds per in-game hour at each speed; the fastest runs as many hours
# as fit in FAST_HOURS_MS every frame. A day's start adds about a second, and
# a turn's first day several.
SECONDS_PER_HOUR = {1: 0.25, 2: 0.12, 3: 0.06, 4: 0.03, 5: 0.0}
SPEEDS = tuple(SECONDS_PER_HOUR)
MAP_REFRESH_MS = 250
FAST_HOURS_MS = 8


def can_run(context):
    """The clock needs a playing country (or a spectator) and a campaign that has not ended."""
    session_state = session_for(context)
    return (not session_state.selection_mode
            and session_state.player_country not in ("None", "Editor")
            and not world_for(context).time_manager.campaign_ended)


def toggle_pause(context):
    session_state = session_for(context)
    if can_run(context):
        session_state.clock_paused = not session_state.clock_paused


def change_speed(context, step):
    session_state = session_for(context)
    session_state.clock_speed = max(SPEEDS[0], min(SPEEDS[-1], session_state.clock_speed + step))


def update_clock(context):
    """Run the next hour when it is due, show the hours run so far when that
    is due, and finish a day the background thread completed."""
    session_state = session_for(context)
    if session_state.day_done:
        _finish_day(context)
        # Finishing a day is a frame's work already; the next hour waits a frame.
        return
    now = pygame.time.get_ticks()
    if (session_state.hours_unshown is not None
            and (session_state.clock_paused or now - session_state.map_refreshed_at >= MAP_REFRESH_MS)):
        _show_hours(context, now)
        # Draw what was refreshed before the clock goes on. Battle bubbles are
        # worked out when first drawn, and must be ready before a day's thread
        # starts changing the units they read.
        return
    if (session_state.clock_paused or session_state.day_running or session_state.thread_error
            or session_state.ai_is_thinking or session_state.is_saving or not can_run(context)):
        return
    if now - session_state.hour_started_at < SECONDS_PER_HOUR[session_state.clock_speed] * 1000:
        return
    session_state.hour_started_at = now
    time_manager = world_for(context).time_manager
    if time_manager.hour < HOURS_PER_DAY - 1:
        fastest = SECONDS_PER_HOUR[session_state.clock_speed] == 0
        while True:
            # world_busy keeps captures from painting the map one province at a
            # time; _show_hours redraws the changed layers.
            session_state.world_busy = True
            try:
                changed, units_changed = turn_processor.run_hour(context)
            finally:
                session_state.world_busy = False
            if changed or units_changed:
                unshown = session_state.hours_unshown or []
                session_state.hours_unshown = unshown + changed
            # The day's last hour runs with the day, on the next frame.
            if (not fastest or time_manager.hour >= HOURS_PER_DAY - 1
                    or pygame.time.get_ticks() - now >= FAST_HOURS_MS):
                return
    # The day redraws everything the hours changed.
    session_state.hours_unshown = None
    session_state.day_running = True
    # Set before the thread starts, so no input slips in as the day begins.
    session_state.world_busy = True
    run_background(_run_day, context)


def _show_hours(context, now):
    session_state = session_for(context)
    context.refresh_after_hour(session_state.hours_unshown)
    session_state.hours_unshown = None
    session_state.map_refreshed_at = now


async def _run_day(context):
    """Background body of a day: the simulation, then the map layers it changed."""
    session_state = session_for(context)
    try:
        await turn_processor.run_day(context)
        # The new day's supply view is worked out here, before input opens
        # again, so the day's end on the main thread only swaps it in.
        queries.prepare_presentation_supply(context)
        session_state.world_busy = False
        context.rebuild_map_layers_after_day()
    except Exception:
        session_state.thread_error = traceback.format_exc()
        print(f"BACKGROUND CRASH CAUGHT:\n{session_state.thread_error}")
    finally:
        session_state.world_busy = False
        session_state.day_done = True


def _finish_day(context):
    """Main-thread end of a day: presentation that the UI reads every frame."""
    session_state = session_for(context)
    session_state.day_done = False
    session_state.day_running = False
    if session_state.thread_error:
        return
    context.invalidate_map_presentation_cache(supply=False)
    context.refresh_country_labels()
    if world_for(context).time_manager.campaign_ended:
        session_state.clock_paused = True
