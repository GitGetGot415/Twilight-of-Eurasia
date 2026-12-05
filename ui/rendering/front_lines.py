"""Draw front lines, offensive targets, and arrows in each army's color."""
import numpy as np
import pygame

from data import queries
from map_logic.system32 import fronts
from ui.rendering import border_segments

OUTLINE_COLOR = (15, 15, 20)


def _border(segments, color_of, edges):
    return segments.lines([(color_of[first_id], color_of[second_id])
                           for first_id, second_id in edges])


def _lines(map_screen):
    """Cache plan geometry until the map's unit presentation changes."""
    if map_screen._front_lines_cache is not None:
        return map_screen._front_lines_cache
    world_state = map_screen.world
    country = map_screen.session.player_country
    drawn = []
    segments = None
    for army in queries.get_armies(country, world_state.nation_data, world_state.map_data):
        front = fronts.army_front(world_state, country, army)
        targets = set(army.get("offensive", [])) if front else set(army.get("defense_area", []))
        if not front and not targets:
            continue
        if segments is None:
            segments = border_segments.for_map(map_screen)
            color_of = {province["id"]: color for color, province in world_state.map_data.items()}
        front_paths = ()
        arrow = None
        if front:
            edges = ((friendly, enemy) for friendly, across in front.items() for enemy in across)
            front_paths = _border(segments, color_of, edges)
            arrow = offensive_arrow(world_state, front_paths, targets)
        perimeter = ((target, neighbor) for target in targets if target in world_state.id_to_province
                     for neighbor in world_state.id_to_province[target].get("neighbors", ())
                     if neighbor not in targets and neighbor in color_of)
        target_paths = _border(segments, color_of, perimeter)
        color = tuple(queries.normalize_army_symbol_color(army.get("symbol_color")))
        unit_ids = frozenset(army.get("unit_ids", []))
        drawn.append((color, front_paths, unit_ids, army["id"], target_paths, arrow))
    map_screen._front_lines_cache = drawn
    return drawn


def draw(map_screen, surface, *, editor=None):
    """Draw the plans at the camera position, with the selected army last and thicker."""
    drawn = _lines(map_screen)
    if not drawn:
        return
    width = max(2, min(6, round(2.5 * map_screen.camera.zoom)))
    selected = frozenset(map_screen.selected_unit_ids)
    for color, front_paths, unit_ids, army_id, target_paths, arrow in sorted(
            drawn, key=lambda item: item[2] == selected):
        line_width = width + 2 if unit_ids == selected else width
        editing = editor.kind if editor and editor.army_id == army_id else None
        if editing == "offensive":
            arrow = editor.offensive_preview(front_paths)
        if target_paths:
            draw_paths(map_screen, surface, target_paths, color, line_width)
        if editing != "front":
            if arrow is not None:
                _draw_arrow(map_screen, surface, arrow, color)
            if front_paths:
                front_width = max(line_width, 8 if unit_ids == selected else 5)
                draw_paths(map_screen, surface, front_paths, color, front_width, rounded=True)


def offensive_arrow(world, front_paths, targets):
    """Find the point on the front nearest a province in the middle of the target area."""
    if not front_paths or not targets:
        return None
    provinces = [world.id_to_province[pid] for pid in sorted(targets)]
    center = queries.get_average_province_center(provinces, world.loop_map, world.map_w)
    if center is None:
        return None
    # Point into a selected province even when the targets leave a gap in the middle.
    target = min((province["center"] for province in provinces if province.get("center")),
                 key=lambda p: (queries.get_wrapped_x(center[0], p[0], world.map_w, world.loop_map)
                                - center[0]) ** 2 + (p[1] - center[1]) ** 2)
    starts = np.concatenate([path[:-1] for path in front_paths]).astype(float)
    directions = np.concatenate([np.diff(path, axis=0) for path in front_paths])
    if world.loop_map:
        delta = starts[:, 0] + directions[:, 0] / 2 - target[0]
        starts[:, 0] -= world.map_w * np.round(delta / world.map_w)
    # Project onto the straight segments so the tail touches the visible border.
    fraction = ((target - starts) * directions).sum(axis=1) / (directions ** 2).sum(axis=1)
    nearest = starts + np.clip(fraction, 0, 1)[:, None] * directions
    start = nearest[((nearest - target) ** 2).sum(axis=1).argmin()]
    return start, target


def _draw_arrow(map_screen, surface, arrow, color):
    start, tip = (pygame.Vector2(queries.world_to_screen(point, map_screen)) for point in arrow)
    length = start.distance_to(tip)
    if length < 4:
        return
    control = start.lerp(tip, 0.5) + (tip - start).normalize().rotate(-90) * min(80, length * 0.25)
    shaft_width = min(16, length * 0.13)
    head_width = min(30, length * 0.24)
    head_start = 1 - min(44 / length, 0.35)
    left, right = [], []
    for t in np.linspace(0, head_start, 17):
        first, second = start.lerp(control, t), control.lerp(tip, t)
        point = first.lerp(second, t)
        normal = (second - first).normalize().rotate(-90)
        width = shaft_width * (1 - 0.3 * t / head_start)
        left.append(point + normal * width)
        right.append(point - normal * width)
    points = [*left, point + normal * head_width, tip, point - normal * head_width, *reversed(right)]
    world = map_screen.world
    wrap = world.map_w * map_screen.camera.zoom
    offsets = (0, -wrap, wrap) if world.loop_map else (0,)
    for offset in offsets:
        polygon = [(x + offset, y) for x, y in points]
        pygame.draw.polygon(surface, color, polygon)
        pygame.draw.polygon(surface, OUTLINE_COLOR, polygon, min(3, max(1, round(length / 14))))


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
