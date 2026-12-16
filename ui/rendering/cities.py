"""City markers: a square (a star for a country's capital) and name on each state's city while
City Names is on. Zoomed out, fewer show: every city, then only major cities, then only capitals.

Cities are geography, so they show through fog of war in every map mode.
"""

import pygame

from data import queries
from ui.rendering.font_manager import fonts

#: Every city shows from this zoom in.
ALL_CITIES_MIN_ZOOM = 2
#: From this zoom in, cities with MAJOR_CITY_VP or more show too; further out, only capitals.
MAJOR_CITIES_MIN_ZOOM = 1
MAJOR_CITY_VP = 3
MARKER_SIZE = 6
STAR_RADIUS = 7
MARKER_COLOR = (235, 235, 235)
#: A capital's star while its own country holds it; held by another country, it is MARKER_COLOR.
CAPITAL_COLOR = (255, 210, 40)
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
    if not map_screen.show_city_names:
        return
    world = map_screen.world
    offsets = (0, -world.map_w, world.map_w) if world.loop_map else (0,)
    width, height = surface.get_size()
    half = MARKER_SIZE // 2
    markers = []
    labels = []
    capitals = queries.get_capital_states(world.nation_data)
    zoom = map_screen.camera.zoom
    min_points = 0 if zoom >= ALL_CITIES_MIN_ZOOM else MAJOR_CITY_VP if zoom >= MAJOR_CITIES_MIN_ZOOM else None
    for province in queries.get_cities(map_screen).values():
        if province["state"] not in capitals and (
                min_points is None or queries.get_victory_points(province) < min_points):
            continue
        for offset in offsets:
            sx, sy = queries.world_to_screen(province["center"], map_screen, offset)
            if not (-CULL_MARGIN < sx < width + CULL_MARGIN and -CULL_MARGIN < sy < height + CULL_MARGIN):
                continue
            sx, sy = int(sx), int(sy)
            if province["state"] in capitals:
                points = queries.star_points(sx, sy, STAR_RADIUS)
                held = province.get("owner") in capitals[province["state"]]
                marker = pygame.draw.polygon(surface, CAPITAL_COLOR if held else MARKER_COLOR, points)
                pygame.draw.polygon(surface, OUTLINE_COLOR, points, 1)
            else:
                marker = pygame.Rect(sx - half, sy - half, MARKER_SIZE, MARKER_SIZE)
                pygame.draw.rect(surface, MARKER_COLOR, marker)
                pygame.draw.rect(surface, OUTLINE_COLOR, marker, 1)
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
