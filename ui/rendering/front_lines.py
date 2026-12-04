"""The player's front lines and offensive lines, drawn along province borders.

A front line uses the army's assigned border edges, in the army's color.
An offensive line is drawn around the army's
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


def _border(segments, color_of, edges):
    return segments.lines([(color_of[first_id], color_of[second_id])
                           for first_id, second_id in edges])


def _lines(map_screen):
    """Cached lines for each front and offensive of the player's armies."""
    if map_screen._front_lines_cache is not None:
        return map_screen._front_lines_cache
    world_state = map_screen.world
    country = map_screen.session.player_country
    drawn = []
    for army in queries.get_armies(country, world_state.nation_data, world_state.map_data):
        if not army.get("front"):
            continue
        front = fronts.army_front(world_state, country, army)
        if not front:
            continue
        color = tuple(queries.normalize_army_symbol_color(army.get("symbol_color")))
        unit_ids = frozenset(army.get("unit_ids", []))
        drawn.append((color, [(friendly, enemy) for friendly, across in front.items()
                             for enemy in across], unit_ids, army["id"], "front"))
        targets = set(army.get("offensive", []))
        if targets:
            perimeter = [(target, neighbor_id) for target in targets
                         for neighbor_id in world_state.id_to_province[target].get("neighbors", [])
                         if neighbor_id not in targets]
            drawn.append((OFFENSIVE_COLOR, perimeter, unit_ids, army["id"], "offensive"))
    if drawn:
        segments = border_segments.for_map(map_screen)
        color_of = {province["id"]: color for color, province in world_state.map_data.items()}
        drawn = [(color, _border(segments, color_of, edges), unit_ids, army_id, kind)
                 for color, edges, unit_ids, army_id, kind in drawn]
    map_screen._front_lines_cache = drawn
    return drawn


def draw(map_screen, surface, *, editor=None):
    """Draw the cached lines where the camera now shows them; the selected
    army's lines are drawn last and thicker."""
    drawn = _lines(map_screen)
    if not drawn:
        return
    width = max(2, min(6, round(2.5 * map_screen.camera.zoom)))
    selected = frozenset(map_screen.selected_unit_ids)
    for color, lines, unit_ids, army_id, kind in sorted(drawn, key=lambda item: item[2] == selected):
        if editor and editor.army_id == army_id and editor.kind == kind:
            continue
        line_width = width + 2 if unit_ids == selected else width
        if kind == "front":
            line_width = max(line_width, 8 if unit_ids == selected else 5)
        draw_paths(map_screen, surface, lines, color, line_width, rounded=kind == "front")


def draw_paths(map_screen, surface, lines, color, width, *, outline=2, rounded=False):
    camera = map_screen.camera
    world_state = map_screen.world
    scale = np.array((camera.zoom, camera.zoom * camera.tilt_factor))
    offsets = [0, -world_state.map_w, world_state.map_w] if world_state.loop_map else [0]
    top = np.array((0, map_screen.top_ui_height))
    pad = width + outline
    clip = surface.get_clip().inflate(pad, pad)
    low_clip = np.array(clip.topleft)
    high_clip = np.array(clip.bottomright)
    lines = tuple(lines)
    visible = []
    for offset in offsets:
        shift = np.array((offset - camera.pos.x, -camera.pos.y))
        for line in lines:
            points = (line + shift) * scale + top
            low, high = points.min(axis=0), points.max(axis=0)
            if (high < low_clip).any() or (low > high_clip).any():
                continue
            joins = points[((points >= low_clip) & (points <= high_clip)).all(axis=1)].tolist() if rounded else []
            visible.append((points.tolist(), joins))

    # Paint the outlines together so the next edge's outline cannot cut
    # through the fill at a province junction.
    for stroke_color, stroke_width in ((OUTLINE_COLOR, width + outline), (color, width)):
        for points, joins in visible:
            pygame.draw.lines(surface, stroke_color, False, points, stroke_width)
            for point in joins:
                pygame.draw.circle(surface, stroke_color, point, stroke_width // 2)
