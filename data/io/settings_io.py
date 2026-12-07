"""Load and save player preferences and keyboard bindings."""

import os

import pygame

import data.constants as c
from data.io import starting_defaults
from data.queries import content


def _key_code(name):
    return pygame.key.key_code(name) if name is not None else None


def _normalize(values):
    values["mouse_button_actions"] = c.normalize_mouse_button_actions(values["mouse_button_actions"])
    if values["music_pitch_timeline"] not in (c.MUSIC_PITCH_TIMELINE_STATIC, c.MUSIC_PITCH_TIMELINE_DYNAMIC):
        values["music_pitch_timeline"] = c.DEFAULT_MUSIC_PITCH_TIMELINE
    return values


def settings_defaults():
    values = starting_defaults.get_starting_default("settings_config.json")
    del values["keybinds"]
    return _normalize(values)


def default_keybinds():
    names = starting_defaults.get_starting_value("settings_config.json", "keybinds")
    return {action: _key_code(name) for action, name in names.items()}


def get_keybind(action):
    """Resolve a persisted keybind for screens that have no controller."""
    return _key_code(content._load_cached_json("settings")["keybinds"][action])


def _write(keybinds, values):
    # None is an intentional, persistent unassigned binding.
    names = {action: pygame.key.name(code) if code is not None else None
             for action, code in keybinds.items()}
    content.save_cached_json("settings", dict(values, keybinds=names))


def load_settings():
    """Read keybinds and settings, resetting an unreadable file to defaults."""
    default_keys = default_keybinds()
    defaults = settings_defaults()
    if not os.path.exists(c.SETTINGS_CONFIG_PATH):
        return default_keys, defaults
    try:
        saved = content._load_cached_json("settings")
        names = saved["keybinds"]
        keybinds = {action: _key_code(names[action]) for action in default_keys}
        values = {name: saved[name] if saved.get(name) is not None else default
                  for name, default in defaults.items()}
        return keybinds, _normalize(values)
    except (KeyError, TypeError, ValueError, pygame.error) as error:
        print(f"Error loading settings, resetting them: {error}")
        _write(default_keys, defaults)
        return default_keys, defaults


def save_settings(controller):
    values = settings_defaults()
    for name in values:
        value = getattr(controller, name, None)
        if value is not None:
            values[name] = value
    _write(controller.keybinds, values)
