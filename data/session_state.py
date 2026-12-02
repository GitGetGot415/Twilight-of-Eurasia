"""Own participants, control permissions, and processing progress."""

import copy
from dataclasses import dataclass, field

# Play modes. Each session has exactly one. Tactical control, country selection,
# and viewing AI moves are phases within a mode, so they stay separate fields.
LOCAL_PLAY = "local"
MAP_EDITOR = "editor"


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
    tactical_mode: bool = False
    player_unit: object = None
    mode: str = LOCAL_PLAY
    editor_scenario_name: str = ""
    selection_mode: bool = False
    viewing_ai_moves: bool = False
    skip_ai_view: bool = False
    unit_event_read_turns: dict = field(default_factory=dict)
    # Local conversation appearance. Only disk saves include these preferences.
    ai_is_thinking: bool = False
    ai_processing_complete: bool = False
    is_refreshing: bool = False
    is_saving: bool = False
    progress: dict = field(default_factory=new_progress)
    thread_error: object = None
    multi_turn_processing_complete: bool = False
    multi_turn_abort_requested: bool = False
    loading_status_text: str = "Waiting..."
    # Created country ID to (ordering country, release country).
    releases_this_turn: dict[tuple[str, str], str] = field(default_factory=dict)
    turn_start_time: int = 0
    # Map editor undo and redo stacks.
    editor_history: list = field(default_factory=list)
    editor_redo_history: list = field(default_factory=list)
    editor_revision: object = field(default_factory=object)
    # Object IDs of units that moved during the current turn.
    _units_with_move_order_this_turn: set = field(default_factory=set)

    def __copy__(self):
        result = object.__new__(type(self))
        result.__dict__.update(self.__dict__)
        result.progress = {phase: copy.copy(counter) for phase, counter in self.progress.items()}
        result.releases_this_turn = self.releases_this_turn.copy()
        return result

    @property
    def is_editor(self):
        return self.mode == MAP_EDITOR

    @property
    def human_country(self):
        """The single human-controlled country ID, or None for Spectator/Editor/unstarted."""
        if not self.player_country or self.player_country in ("None", "Spectator", "Editor"):
            return None
        return self.player_country
