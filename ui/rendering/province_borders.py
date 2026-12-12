"""The unit view's branch on the map: land provinces in the land view, sea
provinces in the naval view. 1-pixel screen-space borders between adjacent
provinces of the branch, and a shade that darkens everything outside it."""

import numpy as np
import pygame

from data import queries
from ui.rendering import province_pixels

_REGION_CACHE_LIMIT = 16
#: How dark the land is in the naval view, and the water in the land view (0-255).
OTHER_BRANCH_SHADE_ALPHA = 80
#: {naval: (id_map, map_data, surface)}
_DOMAIN_CACHE = {}
_REGION_CACHE = {}


def _domain_surface(map_screen, naval):
    """Cached 32-bit surface: slot+1 on each sea province (naval) or land
    province (not naval), 0 everywhere else."""
    id_map = map_screen.id_map
    map_data = map_screen.world.map_data
    cached = _DOMAIN_CACHE.get(naval)
    if cached is not None and cached[0] is id_map and cached[1] is map_data:
        return cached[2]
    pixels = province_pixels.for_id_map(id_map)
    slot_ids = np.zeros(pixels.slot_count, dtype=np.uint32)
    for color, province in map_data.items():
        if (queries.is_sea_province(province) if naval else not queries.is_water_province(province)):
            slot = pixels.slot_for(color)
            if slot is not None:
                slot_ids[slot] = slot + 1
    surface = pygame.Surface(id_map.get_size(), depth=32)
    array = pygame.surfarray.pixels2d(surface)
    array[:] = slot_ids[pixels.slots]
    del array
    _DOMAIN_CACHE[naval] = (id_map, map_data, surface)
    _REGION_CACHE.clear()
    return surface


def shade_for_region(map_screen, source, size):
    """Return a cached SRCALPHA surface darkening everything outside the unit
    view's branch for one viewport slice."""
    if size[0] < 1 or size[1] < 1:
        return None
    domain = _domain_surface(map_screen, map_screen.unit_view_filter == "NAVAL")
    key = ("shade", id(domain), (source.x, source.y, source.width, source.height), tuple(size))
    cached = _REGION_CACHE.get(key)
    if cached is not None:
        return cached
    scaled = pygame.transform.scale(domain.subsurface(source), size)
    ids = pygame.surfarray.pixels2d(scaled)
    outside = ids == 0
    del ids
    shade = pygame.Surface(size, pygame.SRCALPHA)
    alpha_array = pygame.surfarray.pixels_alpha(shade)
    alpha_array[outside] = OTHER_BRANCH_SHADE_ALPHA
    del alpha_array
    if len(_REGION_CACHE) >= _REGION_CACHE_LIMIT:
        _REGION_CACHE.clear()
    _REGION_CACHE[key] = shade
    return shade


def border_alpha(zoom):
    return max(40, min(115, round(32 + 44 * zoom)))


def for_region(map_screen, source, size):
    """Return a cached SRCALPHA surface of 1px province borders for one viewport slice."""
    if size[0] < 2 or size[1] < 2:
        return None
    domain = _domain_surface(map_screen, map_screen.unit_view_filter == "NAVAL")
    alpha = border_alpha(map_screen.camera.zoom)
    rect_key = (source.x, source.y, source.width, source.height)
    key = (id(domain), rect_key, tuple(size), alpha)
    cached = _REGION_CACHE.get(key)
    if cached is not None:
        return cached

    scaled = pygame.transform.scale(domain.subsurface(source), size)
    ids = pygame.surfarray.pixels2d(scaled)
    inside = ids != 0
    edges = np.zeros(ids.shape, dtype=bool)
    edges[:-1] |= (ids[:-1] != ids[1:]) & inside[:-1] & inside[1:]
    edges[:, :-1] |= (ids[:, :-1] != ids[:, 1:]) & inside[:, :-1] & inside[:, 1:]
    del ids

    borders = pygame.Surface(size, pygame.SRCALPHA)
    alpha_array = pygame.surfarray.pixels_alpha(borders)
    alpha_array[edges] = alpha
    del alpha_array

    if len(_REGION_CACHE) >= _REGION_CACHE_LIMIT:
        _REGION_CACHE.clear()
    _REGION_CACHE[key] = borders
    return borders
