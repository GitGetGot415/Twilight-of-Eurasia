import zlib

import pygame

import data.constants as c
from ui.rendering import province_pixels

STATE_SHADE_SPREAD = 0.3
WATER_COLOR = (44, 66, 104)


def state_color(owner_color, state):
    """Vary the owner's color toward white or black using the state name."""
    shade = STATE_SHADE_SPREAD * (zlib.crc32(state.encode("utf-8")) % 201 / 100 - 1)
    target = 255 if shade > 0 else 0
    return tuple(round(channel + (target - channel) * abs(shade)) for channel in owner_color)


def core_color(cores, nation_colors, unowned_color):
    """Return the core border group and its color, blending overlapping cores."""
    if not cores:
        return "Unclaimed", nation_colors.get("Unclaimed", unowned_color)
    if len(cores) == 1:
        return cores[0], nation_colors.get(cores[0], unowned_color)
    colors = [nation_colors[country] for country in cores if country in nation_colors]
    color = tuple(sum(channel) // len(colors) for channel in zip(*colors)) if colors else unowned_color
    return ",".join(sorted(cores)), color


def avoid_chroma(color):
    """Nudges a nation color off the chroma key used as the map's colorkey.

    A nation painted in exactly COLOR_CHROMA_PINK would be punched out as
    transparent when the political map is blitted, so shift it by one bit of
    red. Called wherever a nation color reaches a surface -- conquest,
    core painting and the blended multi-core average all need the same guard.
    """
    if tuple(color) == c.COLOR_CHROMA_PINK:
        r, g, b = c.COLOR_CHROMA_PINK
        return (r - 1, g, b)
    return color

def update_single_province_surface(political_surf, id_map, province_color_id, new_nation_color):
    """
    Paints exactly the pixels of one province, in one flat color.
    Guarantees other tiles remain untouched.

    The province's pixels come from the id map's cached index, so a repaint
    touches only that province instead of scanning the whole id map for its
    color and blitting a map-sized sticker.
    """
    pixels = province_pixels.for_id_map(id_map)
    slot = pixels.slot_for(province_color_id)
    if slot is None:
        return  # No pixel shows this color.
    xs, ys = pixels.pixels_of(slot)
    surface_pixels = pygame.surfarray.pixels3d(political_surf)
    surface_pixels[xs, ys] = tuple(new_nation_color)[:3]
    del surface_pixels  # Unlocks the surface.

def apply_tilt(surface, tilt_factor, condition_check=True):
    """Dynamically applies camera tilt compression to a surface."""
    if tilt_factor < 0.99 and condition_check:
        new_w = surface.get_width()
        new_h = max(1, int(surface.get_height() * tilt_factor))
        return pygame.transform.scale(surface, (new_w, new_h))
    return surface
