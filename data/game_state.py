"""Own world data, the calendar, and the session: participants, control permissions, and save progress."""

import copy
from dataclasses import dataclass, field

import data.constants as c
from data.runtime_rules import RuntimeRules


DAYS_PER_MONTH = 30
MONTHS_PER_YEAR = 12
DAYS_PER_YEAR = DAYS_PER_MONTH * MONTHS_PER_YEAR
HOURS_PER_DAY = 24
MONTHS = ("January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December")


def format_day(month_index, day):
    """`1 Jan`: a date without its year, where the year is plain. day counts from 1."""
    return f"{day} {MONTHS[month_index][:3]}"


def format_date(year, month_index, day):
    """`1 Jan 1990`: the one way the game shows a date. day counts from 1."""
    return f"{format_day(month_index, day)} {year}"


class TimeHandler:
    def __init__(self, start_year=c.START_YEAR):
        self.hour = 0
        self.day = 1
        self.month_index = 0
        self.year = max(c.START_YEAR, start_year)
        self.elapsed_days = 0 # Days passed since the scenario began

    def _date_index(self):
        return self.year * DAYS_PER_YEAR + self.month_index * DAYS_PER_MONTH + self.day - 1

    def day_number(self):
        """Today as a count of days, for telling how many days lie between two dates."""
        return self._date_index()

    def next_day(self):
        """Advance to midnight of the next day."""
        self.hour = 0
        self.year, day_of_year = divmod(self._date_index() + 1, DAYS_PER_YEAR)
        self.month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        self.day = day + 1
        self.elapsed_days += 1

    def _format_date(self, date_index):
        year, day_of_year = divmod(date_index, DAYS_PER_YEAR)
        month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        return format_date(year, month_index, day + 1)

    def date_string_in_days(self, days):
        """Calendar date string `days` days from the current date."""
        return self._format_date(self._date_index() + max(0, int(days)))

    def get_date_string(self):
        """Returns a formatted string for the UI."""
        return self._format_date(self._date_index())

    def get_time_string(self):
        return f"{self.hour:02d}:00"


# Keep country mappings attached to their explicit world owner.
class WorldNations(dict):
    def __init__(self, world, values=()):
        super().__init__(values)
        self.world = world

    def __copy__(self):
        # Standalone projections must not retain authority over their source world.
        return dict(self)

    def __deepcopy__(self, memo):
        result = {}
        memo[id(self)] = result
        result.update(copy.deepcopy(dict(self), memo))
        return result


@dataclass
class WorldState:
    map_data: dict = field(default_factory=dict)
    id_to_province: dict = field(default_factory=dict)
    nation_data: dict = field(default_factory=dict)
    # The same live provinces as map_data, indexed by their original JSON keys.
    raw_json_data: dict = field(default_factory=dict)
    scenario_settings: dict = field(default_factory=dict)
    scenario_metadata: dict = field(default_factory=dict)
    runtime_rules: RuntimeRules = field(default_factory=RuntimeRules)
    factions: dict = field(default_factory=dict)
    faction_membership: dict = field(default_factory=dict)
    # Pre-war borders of countries at war outside a faction: {country: {province id: owner}}.
    war_pre_maps: dict = field(default_factory=dict)
    diplomacy_revision: int = 0
    script_variables: list = field(default_factory=list)
    default_research: object = None
    default_focus_tree: dict = field(default_factory=dict)
    default_decisions: dict = field(default_factory=dict)
    time_manager: TimeHandler = field(default_factory=TimeHandler)
    loop_map: bool = False
    # Provinces whose owner changed since the last hour began
    # (day_processor.run_hour).
    owner_changes: list = field(default_factory=list)
    # Original owners while hour resolution can still reverse a capture.
    front_owner_changes: dict | None = None
    # (military factories, dockyards) per country at the last daily production pass. Rebuilt on load.
    production_factory_counts: dict | None = None
    map_w: int = 0
    map_h: int = 0
    movement_geometry: object = None
    # unit_id -> the active general commanding its army (queries.refresh_general_units).
    # Rebuilt from the armies, never saved.
    general_units: dict = field(default_factory=dict)

    def __setattr__(self, name, value):
        if name == "nation_data":
            value = WorldNations(self, value)
        object.__setattr__(self, name, value)

    def __copy__(self):
        result = object.__new__(type(self))
        for name, value in self.__dict__.items():
            if name in ("scenario_settings", "scenario_metadata", "runtime_rules", "default_focus_tree",
                        "default_decisions", "factions", "faction_membership", "war_pre_maps"):
                value = copy.deepcopy(value)
            elif isinstance(value, (dict, list)):
                value = value.copy()
            object.__setattr__(result, name, value)
        object.__setattr__(result, "nation_data", WorldNations(result, copy.deepcopy(self.nation_data)))
        return result

    def __deepcopy__(self, memo):
        result = object.__new__(type(self))
        memo[id(self)] = result
        for name, value in self.__dict__.items():
            object.__setattr__(result, name, copy.deepcopy(value, memo))
        object.__setattr__(result, "nation_data", WorldNations(result, result.nation_data))
        return result


# The steps of a save (map_files.save_map_data), for its progress bar.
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
    spectator_diplomatic_alerts: list = field(default_factory=list)
    instant_focus: bool = False
    instant_research: bool = False

    @property
    def human_country(self):
        """The single human-controlled country ID, or None for Spectator/Editor/unstarted."""
        if not self.player_country or self.player_country in ("None", "Spectator", "Editor"):
            return None
        return self.player_country
