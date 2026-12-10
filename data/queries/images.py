"""Flag and portrait images: files in assets/flags and assets/portraits, scaled and cached.

A country's "flag_data" or "portrait_data" is "DEFAULT", the file named after the
country, or the name of another file in that folder. Images are never stored in
JSON as encoded text.
"""

import os

import pygame

import data.constants as c


_dynamic_image_cache = {}


def _load_and_scale_local_image(file_path, size):
    """Helper to safely load and scale a local image file."""
    if os.path.exists(file_path):
        try:
            img = pygame.image.load(file_path)
            # Day processing can copy flag data without a display.
            if pygame.display.get_surface() is not None:
                img = img.convert_alpha()
            return pygame.transform.scale(img, size)
        except (pygame.error, OSError, ValueError):
            pass
    return None


def load_portrait_file(file_name, size):
    """A portrait from its file in assets/portraits, or None when there is no such file."""
    cache_key = ("portrait file", file_name, size)
    if cache_key not in _dynamic_image_cache:
        _dynamic_image_cache[cache_key] = (_load_and_scale_local_image(os.path.join(c.PORTRAITS_DIR, file_name), size)
                                           if file_name else None)
    return _dynamic_image_cache[cache_key]


def load_country_image(value, size, is_portrait=False, country_name=None):
    """A country's flag or portrait at size: for "DEFAULT" (or nothing) the file named
    after the country, otherwise the file the value names; the default image when
    there is no such file."""
    cache_key = (value, size, is_portrait, country_name)
    if cache_key in _dynamic_image_cache:
        return _dynamic_image_cache[cache_key]

    folder = c.PORTRAITS_DIR if is_portrait else c.FLAGS_DIR
    file_name = (f"{country_name}.png" if country_name else None) if value in (None, "", "DEFAULT") else value
    scaled = _load_and_scale_local_image(os.path.join(folder, file_name), size) if file_name else None
    if not scaled:
        scaled = _load_and_scale_local_image(c.DEFAULT_PORTRAIT_PATH if is_portrait else c.DEFAULT_FLAG_PATH, size)
    if not scaled:  # Failsafe
        scaled = pygame.Surface(size, pygame.SRCALPHA)
        scaled.fill((200, 200, 200, 255))

    _dynamic_image_cache[cache_key] = scaled
    return scaled
