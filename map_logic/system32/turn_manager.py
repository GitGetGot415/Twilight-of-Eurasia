"""The real-time clock.

The map screen calls update_clock every frame. While the clock runs and the
current speed's interval has passed, the next in-game day runs on a background
thread (turn_processor.run_day) and the map keeps drawing. A new day never
starts before the previous one has finished, so the fastest speeds are limited
by how long a day takes to process.
"""

from data.state_access import world_for, session_for
import pygame
from data.platform import run_background
from map_logic.system32 import turn_processor

import traceback

# Real seconds per in-game day at each speed. A day takes one to two seconds
# to process while the map draws, and a day that starts a turn several more.
SECONDS_PER_DAY = {1: 6.0, 2: 4.0, 3: 2.5, 4: 1.5, 5: 0.0}
SPEEDS = tuple(SECONDS_PER_DAY)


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
    """Start the next day when it is due, and finish a day the background thread completed."""
    session_state = session_for(context)
    if session_state.day_done:
        _finish_day(context)
    if (session_state.clock_paused or session_state.day_running or session_state.thread_error
            or session_state.ai_is_thinking or session_state.is_saving or not can_run(context)):
        return
    now = pygame.time.get_ticks()
    if now - session_state.day_started_at < SECONDS_PER_DAY[session_state.clock_speed] * 1000:
        return
    session_state.day_started_at = now
    session_state.day_running = True
    # Set before the thread starts, so no input slips in as the day begins.
    session_state.world_busy = True
    run_background(_run_day, context)


async def _run_day(context):
    """Background body of a day: the simulation, then the map layers it changed."""
    session_state = session_for(context)
    time_manager = world_for(context).time_manager
    try:
        turn = time_manager.total_turns
        await turn_processor.run_day(context)
        session_state.world_busy = False
        context.rebuild_map_layers_after_day(time_manager.total_turns != turn)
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
    context.invalidate_map_presentation_cache()
    context.update_country_centers()
    if world_for(context).time_manager.campaign_ended:
        session_state.clock_paused = True
