"""City markers: a shape with one side per victory point, at least 3 (a star for a country's capital
while that country holds it), and name on each state's city while City Names is on. A city's victory
points put it in a tier, which sets how far out its shape shows and, nearer in, its name. Capitals
show at every zoom; a capital held by another country is a plain city. Names may overlap; larger
cities are drawn over smaller ones.

Cities are geography, so they show through fog of war in every map mode.
"""

import math

import pygame

from data import queries
from ui.rendering.font_manager import fonts

#: (lowest victory points, shape from this zoom in, name from this zoom in, shape size),
#: largest cities first.
CITY_TIERS = (
    (5, 0.5, 1.0, 7),
    (3, 1.0, 1.5, 6),
    (1, 2.0, 3.0, 5),
)
#: A capital's star shows at every zoom; its name from this zoom in.
CAPITAL_NAME_MIN_ZOOM = 0.6
STAR_RADIUS = 7
MARKER_COLOR = (235, 235, 235)
#: A capital's star.
CAPITAL_COLOR = (255, 210, 40)
OUTLINE_COLOR = (20, 20, 20)
# A name is drawn this far below its marker.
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


def _tier(points):
    return next((tier for tier in CITY_TIERS if points >= tier[0]), CITY_TIERS[-1])


def _shape_points(x, y, size, points):
    """A city's marker: a regular polygon with one side per victory point, at least 3
    (up to 3 VP is a triangle, 4 a square), as wide as a square of this size, with a flat bottom."""
    sides = max(3, points)
    radius = size / math.sqrt(2)
    start = 0 if sides % 2 else math.pi / sides
    return [(x + radius * math.sin(start + 2 * math.pi * i / sides),
             y - radius * math.cos(start + 2 * math.pi * i / sides)) for i in range(sides)]


def draw_cities(map_screen, surface):
    if not map_screen.show_city_names:
        return
    world = map_screen.world
    offsets = (0, -world.map_w, world.map_w) if world.loop_map else (0,)
    width, height = surface.get_size()
    capitals = queries.get_capital_states(world.nation_data)
    zoom = map_screen.camera.zoom

    def is_capital(province):
        # A capital held by another country is a plain city.
        return province.get("owner") in capitals.get(province["state"], ())

    # Smallest first, capitals last, so a larger city's shape and name cover a smaller one's.
    cities = sorted(queries.get_cities(map_screen).values(),
                    key=lambda province: (is_capital(province), queries.get_victory_points(province)))
    for province in cities:
        capital = is_capital(province)
        if capital:
            show_name = zoom >= CAPITAL_NAME_MIN_ZOOM
        else:
            victory_points = queries.get_victory_points(province)
            _points, shape_zoom, name_zoom, size = _tier(victory_points)
            if zoom < shape_zoom:
                continue
            show_name = zoom >= name_zoom
        for offset in offsets:
            sx, sy = queries.world_to_screen(province["center"], map_screen, offset)
            if not (-CULL_MARGIN < sx < width + CULL_MARGIN and -CULL_MARGIN < sy < height + CULL_MARGIN):
                continue
            sx, sy = int(sx), int(sy)
            if capital:
                points = queries.star_points(sx, sy, STAR_RADIUS)
                marker = pygame.draw.polygon(surface, CAPITAL_COLOR, points)
                pygame.draw.polygon(surface, OUTLINE_COLOR, points, 1)
            else:
                shape = _shape_points(sx, sy, size, victory_points)
                marker = pygame.draw.polygon(surface, MARKER_COLOR, shape)
                pygame.draw.polygon(surface, OUTLINE_COLOR, shape, 1)
            if show_name:
                text, shadow = _name_surfaces(province["state"])
                rect = text.get_rect(midtop=(marker.centerx, marker.bottom + NAME_GAP))
                surface.blit(shadow, rect.move(1, 1))
                surface.blit(text, rect)
