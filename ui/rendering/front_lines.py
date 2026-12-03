"""The player's front lines and offensive lines, drawn along province borders.

A front line runs along the border between an army's country and the country
it fronts, in the army's color. An offensive line is drawn around the army's
target provinces in red. Which borders to draw is worked out when units or
provinces change (map.invalidate_unit_presentation clears the cache), so a
frame only moves the cached lines to the camera.
"""
import numpy as np
import pygame

from data import queries
from map_logic.system32 import fronts
from ui.rendering import border_segments

OUTLINE_COLOR = (15, 15, 20)
OFFENSIVE_COLOR = (225, 45, 40)


def _border(segments, world_state, first_ids, second_ids):
    """The lines along every border of a province in first_ids with one in second_ids."""
    color_of = {province["id"]: color for color, province in world_state.map_data.items()}
    return segments.lines([(color_of[first_id], color_of[second_id])
                           for first_id in first_ids
                           for second_id in world_state.id_to_province[first_id].get("neighbors", [])
                           if second_id in second_ids])


def _lines(map_screen):
    """[(color, lines, army unit ids)] for every front and offensive of the player's armies."""
    if map_screen._front_lines_cache is not None:
        return map_screen._front_lines_cache
    world_state = map_screen.world
    country = map_screen.session.player_country
    segments = border_segments.for_map(map_screen)
    drawn = []
    for army in queries.get_armies(country, world_state.nation_data, world_state.map_data):
        enemy = army.get("front")
        if not enemy:
            continue
        front = fronts.front_provinces(world_state, country, enemy)
        enemy_ids = {enemy_id for across in front.values() for enemy_id in across}
        color = tuple(queries.normalize_army_symbol_color(army.get("symbol_color")))
        unit_ids = frozenset(army.get("unit_ids", []))
        drawn.append((color, _border(segments, world_state, front, enemy_ids), unit_ids))
        targets = set(army.get("offensive", []))
        if targets:
            outside = {neighbor_id for target in targets
                       for neighbor_id in world_state.id_to_province[target].get("neighbors", [])
                       if neighbor_id not in targets}
            drawn.append((OFFENSIVE_COLOR, _border(segments, world_state, targets, outside), unit_ids))
    map_screen._front_lines_cache = drawn
    return drawn


def draw(map_screen, surface):
    """Draw the cached lines where the camera now shows them; the selected
    army's lines are drawn last and thicker."""
    drawn = _lines(map_screen)
    if not drawn:
        return
    camera = map_screen.camera
    world_state = map_screen.world
    scale = np.array((camera.zoom, camera.zoom * camera.tilt_factor))
    width = max(2, min(6, round(2.5 * camera.zoom)))
    selected = frozenset(map_screen.selected_unit_ids)
    offsets = [0, -world_state.map_w, world_state.map_w] if world_state.loop_map else [0]
    screen_w, screen_h = surface.get_size()
    for color, lines, unit_ids in sorted(drawn, key=lambda item: item[2] == selected):
        line_width = width + 2 if unit_ids == selected else width
        for offset in offsets:
            shift = np.array((offset - camera.pos.x, -camera.pos.y))
            top = np.array((0, map_screen.top_ui_height))
            for line in lines:
                points = (line + shift) * scale + top
                low, high = points.min(axis=0), points.max(axis=0)
                if high[0] < 0 or low[0] > screen_w or high[1] < 0 or low[1] > screen_h:
                    continue
                if len(points) == 1:
                    pygame.draw.circle(surface, color, points[0], line_width // 2 + 1)
                    continue
                points = points.tolist()
                pygame.draw.lines(surface, OUTLINE_COLOR, False, points, line_width + 2)
                pygame.draw.lines(surface, color, False, points, line_width)
