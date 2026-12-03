import os
import pygame
import data.constants as c
from data import queries
from data.io import settings_schema, starting_defaults

CONFIG_PATH = c.SETTINGS_CONFIG_PATH

def save_settings_values(keybind_dict, values):
    """Write named settings and pygame keybinds using the current schema."""
    values = {name: value for name, value in values.items() if value is not None}

    # ``None`` is an intentional, persistent "unassigned" binding, so every
    # action is written, cleared ones included. Load reads each action.
    data_to_save = {"keybinds": {action: (pygame.key.name(code)
                                             if code is not None else None)
                                 for action, code in keybind_dict.items()}}
    data_to_save.update(settings_schema.to_json_dict(values))
    queries.save_cached_json("settings", data_to_save)


def default_keybinds():
    """Return independent keyboard defaults for startup and reset controls."""
    names = starting_defaults.get_starting_value("settings_config.json", "keybinds")
    return {action: pygame.key.key_code(name) if name is not None else None
            for action, name in names.items()}


def load_settings_result(default_binds):
    """Load the settings file. A missing file gives the defaults; one that
    cannot be read is replaced with them."""
    defaults = settings_schema.SettingsLoadResult(dict(default_binds), settings_schema.defaults())
    if not os.path.exists(CONFIG_PATH):
        return defaults
    try:
        saved_data = queries.get_settings()
        names = saved_data["keybinds"]
        keybinds = {action: pygame.key.key_code(names[action]) if names[action] is not None else None
                    for action in default_binds}
        return settings_schema.SettingsLoadResult(keybinds, settings_schema.from_json_dict(saved_data))
    except Exception as e:
        print(f"Error loading settings, resetting them: {e}")
        save_settings_values(defaults.keybinds, defaults.values)
        return defaults
