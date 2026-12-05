import pygame
import numpy as np
import data.constants as c
from data import queries
from ui.rendering import province_pixels


def state_highlight(map_screen, state, *, hovered=False):
    """A cropped highlight covering every province of the named state."""
    if not state:
        return None
    stamp = (map_screen.id_map, state)
    cache = getattr(map_screen, "_state_highlights", None)
    if cache is None:
        cache = map_screen._state_highlights = {}
    cached = cache.get(hovered)
    if cached and cached[0] == stamp:
        return cached[1]

    pixels = province_pixels.for_id_map(map_screen.id_map)
    slots = [pixels.slot_for(p["map_color"]) for p in queries.get_state_provinces(map_screen, state)]
    slots = [slot for slot in slots if slot is not None]
    if not slots:
        return None
    x0, x1, y0, y1 = zip(*(pixels.bounds_of(slot) for slot in slots))
    bounds = pygame.Rect(min(x0), min(y0), max(x1) - min(x0), max(y1) - min(y0))
    lookup = np.zeros(pixels.slot_count, dtype=bool)
    lookup[slots] = True
    footprint = lookup[pixels.slots[bounds.left:bounds.right, bounds.top:bounds.bottom]]
    texture = pygame.Surface(bounds.size, pygame.SRCALPHA)
    color = (255, 255, 255, 55) if hovered else (255, 225, 80, 90)
    texture.fill(color)
    alpha = pygame.surfarray.pixels_alpha(texture)
    alpha *= footprint
    del alpha
    highlight = texture, bounds
    cache[hovered] = stamp, highlight
    return highlight


def draw_province_select(map_screen, surface):
    cx, cy = map_screen.selected_province["center"]
    for offset in [0, -map_screen.world.map_w, map_screen.world.map_w]:
        sx, sy = queries.world_to_screen((cx, cy), map_screen, offset)
        if -100 < sx < c.SCREEN_WIDTH + 100:
            radius_x = max(2, int(4 * map_screen.camera.zoom))
            radius_y = int(radius_x * map_screen.camera.tilt_factor) if c.APPLY_TILT_TO_OVERLAYS else radius_x
            pygame.draw.ellipse(surface, (255, 255, 0), pygame.Rect(int(sx) - radius_x, int(sy) - radius_y, radius_x*2, radius_y*2), 2)
