"""Load and save player preferences and keyboard bindings."""

import os

import pygame

import data.constants as c
from data.platform import sync_persisted
from data import assets, starting_defaults
from data.queries import content


def _key_code(name):
    return pygame.key.key_code(name) if name is not None else None


def settings_defaults():
    values = starting_defaults.get_starting_default("settings")
    # Keybinds load separately. Shared appearance comes from the project defaults.
    del values["keybinds"]
    del values["checkerboard_color"], values["checkerboard_glow_color"], values["focus_tree_board_color"]
    del values["menu_title_image"]
    return values


def default_keybinds():
    names = starting_defaults.get_starting_value("settings", "keybinds")
    return {action: _key_code(name) for action, name in names.items()}


def get_keybind(action):
    """Resolve a persisted keybind for screens that have no controller."""
    return _key_code(content._load_cached_json("settings")["keybinds"][action])


def _write(keybinds, values):
    # None is an intentional, persistent unassigned binding.
    names = {action: pygame.key.name(code) if code is not None else None
             for action, code in keybinds.items()}
    content.save_cached_json("settings", dict(values, keybinds=names))
    sync_persisted(c.SETTINGS_CONFIG_PATH)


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
        values["starting_song"] = assets.music_track_path(values["starting_song"], c.MUSIC_DIR)
        values["shuffle_disabled_tracks"] = [
            assets.music_track_path(track, c.MUSIC_DIR) for track in values["shuffle_disabled_tracks"]
        ]
        return keybinds, values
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
    values["starting_song"] = assets.music_track_reference(values["starting_song"], c.MUSIC_DIR)
    values["shuffle_disabled_tracks"] = [
        assets.music_track_reference(track, c.MUSIC_DIR) for track in values["shuffle_disabled_tracks"]
    ]
    _write(controller.keybinds, values)
