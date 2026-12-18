"""Flags and portraits, scaled and cached.

A country's "flag_data" or "portrait_data" names a file in that folder; without one,
the country uses the file named after it. Images are never stored in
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


def image_files_in(folder, default_path=None):
    """The image files in folder to choose from, but any default image."""
    from data.queries.content import IMAGE_EXTENSIONS

    default = os.path.basename(default_path) if default_path else None
    return sorted(name for name in os.listdir(folder)
                  if name.lower().endswith(IMAGE_EXTENSIONS) and name != default)


def flag_files():
    """The shared and local flags a country can use."""
    names = set(image_files_in(c.FLAGS_DIR, c.DEFAULT_FLAG_PATH))
    if c.LOCAL_FLAGS_DIR != c.FLAGS_DIR and os.path.isdir(c.LOCAL_FLAGS_DIR):
        names.update(image_files_in(c.LOCAL_FLAGS_DIR, c.DEFAULT_FLAG_PATH))
    return sorted(names)


def flag_path(filename):
    """Use a local flag when the same name exists in both folders."""
    local = os.path.join(c.LOCAL_FLAGS_DIR, filename)
    return local if os.path.isfile(local) else os.path.join(c.FLAGS_DIR, filename)


def portrait_files():
    """The portraits a leader or general may take, including the default."""
    return image_files_in(c.PORTRAITS_DIR)


def load_portrait_file(file_name, size):
    """A portrait from its file, or None when there is no such file."""
    cache_key = ("portrait file", file_name, size)
    if cache_key not in _dynamic_image_cache:
        _dynamic_image_cache[cache_key] = (_load_and_scale_local_image(os.path.join(c.PORTRAITS_DIR, file_name), size)
                                           if file_name else None)
    return _dynamic_image_cache[cache_key]


def load_country_image(value, size, is_portrait=False, country_name=None):
    """A country's flag or portrait at size: the file the value names, or without a value
    the file named after the country; the default image when there is no such file."""
    cache_key = (value, size, is_portrait, country_name)
    if cache_key in _dynamic_image_cache:
        return _dynamic_image_cache[cache_key]

    file_name = value or (f"{country_name}.png" if country_name else None)
    scaled = None
    if file_name:
        path = os.path.join(c.PORTRAITS_DIR, file_name) if is_portrait else flag_path(file_name)
        scaled = _load_and_scale_local_image(path, size)
    if not scaled:
        scaled = _load_and_scale_local_image(c.DEFAULT_PORTRAIT_PATH if is_portrait else c.DEFAULT_FLAG_PATH, size)
    if not scaled:  # Failsafe
        scaled = pygame.Surface(size, pygame.SRCALPHA)
        scaled.fill((200, 200, 200, 255))

    _dynamic_image_cache[cache_key] = scaled
    return scaled
