"""Read editable distribution defaults without starting the game engines."""

import copy
from functools import lru_cache
import json
from pathlib import Path
import sys


STARTING_DEFAULTS_PATH = "data/json/starting_defaults.json"
_DEFAULT_PATH = Path(__file__).resolve().parents[1] / STARTING_DEFAULTS_PATH
# A new game's scenario rules, and the player's preferences.
_SECTIONS = ("scenario_settings", "settings")


def read_starting_defaults(path=_DEFAULT_PATH):
    """Read release preferences. Reject invalid sections before packaging."""
    with open(path, encoding="utf-8") as stream:
        defaults = json.load(stream)
    if not isinstance(defaults, dict) or set(defaults) != set(_SECTIONS):
        raise ValueError(f"{path}: use these sections: {', '.join(_SECTIONS)}")
    return defaults


@lru_cache(maxsize=1)
def _cached_defaults():
    # Startup sets the game folder as the working directory for frozen builds.
    # Editable files remain there, outside the executable's temporary archive.
    # Source tools can import constants before changing their working directory.
    path = STARTING_DEFAULTS_PATH if getattr(sys, "frozen", False) else _DEFAULT_PATH
    return read_starting_defaults(path)


def get_starting_default(section):
    """Return an independent preference value. Restart after external edits."""
    return copy.deepcopy(_cached_defaults()[section])


def get_starting_value(section, key):
    """Read one default without copying unrelated settings or reading disk again."""
    return copy.deepcopy(_cached_defaults()[section][key])
