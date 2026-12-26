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


def _region(map_screen, source, size, kind, paint):
    """A cached SRCALPHA surface for one viewport slice. paint(ids) gives (mask, alpha):
    the pixels to darken, from the slice's domain ids, and by how much."""
    domain = _domain_surface(map_screen, map_screen.unit_view_filter == "NAVAL")
    key = (kind, id(domain), (source.x, source.y, source.width, source.height), tuple(size))
    cached = _REGION_CACHE.get(key)
    if cached is not None:
        return cached
    scaled = pygame.transform.scale(domain.subsurface(source), size)
    ids = pygame.surfarray.pixels2d(scaled)
    mask, alpha = paint(ids)
    del ids
    layer = pygame.Surface(size, pygame.SRCALPHA)
    alpha_array = pygame.surfarray.pixels_alpha(layer)
    alpha_array[mask] = alpha
    del alpha_array
    if len(_REGION_CACHE) >= _REGION_CACHE_LIMIT:
        _REGION_CACHE.clear()
    _REGION_CACHE[key] = layer
    return layer


def shade_for_region(map_screen, source, size):
    """A shade that darkens everything outside the unit view's branch for one viewport slice."""
    if size[0] < 1 or size[1] < 1:
        return None
    return _region(map_screen, source, size, "shade", lambda ids: (ids == 0, OTHER_BRANCH_SHADE_ALPHA))


def border_alpha(zoom):
    return max(40, min(115, round(32 + 44 * zoom)))


def for_region(map_screen, source, size):
    """The 1px province borders for one viewport slice."""
    if size[0] < 2 or size[1] < 2:
        return None
    alpha = border_alpha(map_screen.camera.zoom)

    def edges(ids):
        inside = ids != 0
        result = np.zeros(ids.shape, dtype=bool)
        result[:-1] |= (ids[:-1] != ids[1:]) & inside[:-1] & inside[1:]
        result[:, :-1] |= (ids[:, :-1] != ids[:, 1:]) & inside[:, :-1] & inside[:, 1:]
        return result, alpha
    return _region(map_screen, source, size, ("borders", alpha), edges)
