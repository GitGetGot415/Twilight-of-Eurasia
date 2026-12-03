"""Own participants, control permissions, and processing progress."""

import copy
from dataclasses import dataclass, field

@dataclass
class Progress:
    """Completed and total work for one loading bar. A total of -1 means an earlier phase is still counting."""
    completed: int = 0
    total: int = 0


# The loading bars, in drawing order after save and multi-turn progress.
PROGRESS_PHASES = ("save", "multi_turns", "proactive_tasks", "movement_tasks",
                   "responsive_tasks", "refresh_tasks")
SAVE_STAGES = 5


def new_progress():
    progress = {phase: Progress() for phase in PROGRESS_PHASES}
    progress["save"].total = SAVE_STAGES
    return progress


@dataclass
class SessionState:
    player_country: str = "None"
    selection_mode: bool = False
    viewing_ai_moves: bool = False
    unit_event_read_turns: dict = field(default_factory=dict)
    # Local conversation appearance. Only disk saves include these preferences.
    ai_is_thinking: bool = False
    is_refreshing: bool = False
    is_saving: bool = False
    progress: dict = field(default_factory=new_progress)
    thread_error: object = None
    multi_turn_processing_complete: bool = False
    multi_turn_abort_requested: bool = False
    loading_status_text: str = "Waiting..."
    # Created country ID to (ordering country, release country).
    releases_this_turn: dict[tuple[str, str], str] = field(default_factory=dict)
    # The real-time clock (map_logic/system32/turn_manager.py). A new game starts paused.
    clock_paused: bool = True
    clock_speed: int = 3
    hour_started_at: int = 0
    # Provinces that changed hands in hours the map does not show yet, or None
    # when it shows them all (turn_manager).
    hours_unshown: list | None = None
    map_refreshed_at: int = 0
    # A day is processing on the background thread.
    day_running: bool = False
    # The background thread finished its day; the map screen wraps it up.
    day_done: bool = False
    # The day is changing the world, so the map holds back clicks and key presses.
    world_busy: bool = False
    # Object IDs of units that moved during the current turn.
    _units_with_move_order_this_turn: set = field(default_factory=set)

    def __copy__(self):
        result = object.__new__(type(self))
        result.__dict__.update(self.__dict__)
        result.progress = {phase: copy.copy(counter) for phase, counter in self.progress.items()}
        result.releases_this_turn = self.releases_this_turn.copy()
        return result

    @property
    def human_country(self):
        """The single human-controlled country ID, or None for Spectator/Editor/unstarted."""
        if not self.player_country or self.player_country in ("None", "Spectator", "Editor"):
            return None
        return self.player_country
