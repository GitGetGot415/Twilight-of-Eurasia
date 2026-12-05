"""1-pixel screen-space borders between adjacent land provinces."""

import numpy as np
import pygame

from data import queries
from ui.rendering import province_pixels

_REGION_CACHE_LIMIT = 16
_LAND_CACHE = None
_REGION_CACHE = {}


def clear():
    """Discard cached province-border surfaces."""
    global _LAND_CACHE
    _LAND_CACHE = None
    _REGION_CACHE.clear()


def _land_surface(map_screen):
    """Cached 32-bit surface: 0 on water/void, slot+1 on each land province."""
    global _LAND_CACHE
    id_map = map_screen.id_map
    map_data = map_screen.world.map_data
    if _LAND_CACHE is not None and _LAND_CACHE[0] is id_map and _LAND_CACHE[1] is map_data:
        return _LAND_CACHE[2]
    pixels = province_pixels.for_id_map(id_map)
    slot_ids = np.zeros(pixels.slot_count, dtype=np.uint32)
    for color, province in map_data.items():
        if queries.is_water_province(province):
            continue
        slot = pixels.slot_for(color)
        if slot is not None:
            slot_ids[slot] = slot + 1
    surface = pygame.Surface(id_map.get_size(), depth=32)
    array = pygame.surfarray.pixels2d(surface)
    array[:] = slot_ids[pixels.slots]
    del array
    _LAND_CACHE = (id_map, map_data, surface)
    _REGION_CACHE.clear()
    return surface


def border_alpha(zoom):
    return max(40, min(115, round(32 + 44 * zoom)))


def for_region(map_screen, source, size):
    """Return a cached SRCALPHA surface of 1px land-province borders for one viewport slice."""
    if size[0] < 2 or size[1] < 2:
        return None
    land = _land_surface(map_screen)
    alpha = border_alpha(map_screen.camera.zoom)
    rect_key = (source.x, source.y, source.width, source.height)
    key = (id(land), rect_key, tuple(size), alpha)
    cached = _REGION_CACHE.get(key)
    if cached is not None:
        return cached

    scaled = pygame.transform.scale(land.subsurface(source), size)
    ids = pygame.surfarray.pixels2d(scaled)
    is_land = ids != 0
    edges = np.zeros(ids.shape, dtype=bool)
    edges[:-1] |= (ids[:-1] != ids[1:]) & is_land[:-1] & is_land[1:]
    edges[:, :-1] |= (ids[:, :-1] != ids[:, 1:]) & is_land[:, :-1] & is_land[:, 1:]
    del ids

    borders = pygame.Surface(size, pygame.SRCALPHA)
    alpha_array = pygame.surfarray.pixels_alpha(borders)
    alpha_array[edges] = alpha
    del alpha_array

    if len(_REGION_CACHE) >= _REGION_CACHE_LIMIT:
        _REGION_CACHE.clear()
    _REGION_CACHE[key] = borders
    return borders
