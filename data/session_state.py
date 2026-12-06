"""Own participants, control permissions, and save progress."""

from dataclasses import dataclass, field

# The steps of a save (data/map/save_map.py), for its progress bar.
SAVE_STAGES = 4


@dataclass
class SessionState:
    player_country: str = "None"
    selection_mode: bool = False
    is_saving: bool = False
    # Save steps finished, out of SAVE_STAGES.
    save_stage: int = 0
    thread_error: object = None
    # The real-time clock (map_logic/system32/clock.py). A new game starts paused.
    clock_paused: bool = True
    clock_speed: int = 3
    hour_started_at: int = 0
    # Provinces that changed hands in hours the map does not show yet, or None
    # when it shows them all (clock).
    hours_unshown: list | None = None
    map_refreshed_at: int = 0
    # A day is processing on the background thread.
    day_running: bool = False
    # The background thread finished its day; the map screen wraps it up.
    day_done: bool = False
    # The day is changing the world, so the map holds back clicks and key presses.
    world_busy: bool = False
    # Object IDs of units that moved during the current day.
    _units_with_move_order_today: set = field(default_factory=set)

    @property
    def human_country(self):
        """The single human-controlled country ID, or None for Spectator/Editor/unstarted."""
        if not self.player_country or self.player_country in ("None", "Spectator", "Editor"):
            return None
        return self.player_country
