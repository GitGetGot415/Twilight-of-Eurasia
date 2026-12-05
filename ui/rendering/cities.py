"""City markers: a square on each state's city and, zoomed in, its name.

Cities are geography, so they show through fog of war in every map mode.
"""

import pygame

from data import queries
from ui.rendering.font_manager import fonts

# Squares appear from this camera zoom, names from the second.
CITY_MARKER_ZOOM = 0.7
CITY_NAME_ZOOM = 2.5
MARKER_SIZE = 6
MARKER_COLOR = (235, 235, 235)
OUTLINE_COLOR = (20, 20, 20)
# A name is drawn this far below its square.
NAME_GAP = 2
# Centers this far off screen are skipped; a name hangs below and beside its center.
CULL_MARGIN = 120

# City name -> (text, shadow). Every city fits, so it is never cleared.
_names = {}


def _name_surfaces(name):
    if name not in _names:
        font = fonts.get("tiny")
        _names[name] = (font.render(name, True, MARKER_COLOR).convert_alpha(),
                        font.render(name, True, OUTLINE_COLOR).convert_alpha())
    return _names[name]


def draw_cities(map_screen, surface):
    zoom = map_screen.camera.zoom
    if zoom < CITY_MARKER_ZOOM:
        return
    world = map_screen.world
    offsets = (0, -world.map_w, world.map_w) if world.loop_map else (0,)
    width, height = surface.get_size()
    show_names = zoom >= CITY_NAME_ZOOM
    half = MARKER_SIZE // 2
    markers = []
    labels = []
    for province in queries.get_cities(map_screen).values():
        for offset in offsets:
            sx, sy = queries.world_to_screen(province["center"], map_screen, offset)
            if not (-CULL_MARGIN < sx < width + CULL_MARGIN and -CULL_MARGIN < sy < height + CULL_MARGIN):
                continue
            sx, sy = int(sx), int(sy)
            marker = pygame.Rect(sx - half, sy - half, MARKER_SIZE, MARKER_SIZE)
            pygame.draw.rect(surface, MARKER_COLOR, marker)
            pygame.draw.rect(surface, OUTLINE_COLOR, marker, 1)
            if show_names:
                markers.append(marker)
                labels.append((province, marker))

    # Keep each marker visible and give higher-value cities room for their names first.
    for province, marker in sorted(labels, key=lambda item: -queries.get_victory_points(item[0])):
        text, shadow = _name_surfaces(province["state"])
        rect = text.get_rect(midtop=(marker.centerx, marker.bottom + NAME_GAP))
        bounds = rect.union(rect.move(1, 1))
        if bounds.collidelist(markers) >= 0:
            continue
        surface.blit(shadow, rect.move(1, 1))
        surface.blit(text, rect)
        markers.append(bounds)
