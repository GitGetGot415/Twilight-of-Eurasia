import pygame
import data.constants as c
from data import queries
from ui.rendering import border_segments
from ui.rendering.front_lines import draw_paths

SELECTED_COLOR = (255, 205, 70)
INNER_COLOR = (25, 25, 30)
HOVER_COLOR = (235, 235, 220)

_OUTLINE_CACHE_LIMIT = 32


def _outline(map_screen, province, whole_state):
    """(outer, inner) border paths of the province, or of its whole state:
    the edge of the group's combined map mask, and the borders inside it."""
    state = province.get("state") if whole_state else None
    key = (map_screen.id_map, state or province["id"])
    cache = getattr(map_screen, "_outline_cache", None)
    if cache is None or len(cache) >= _OUTLINE_CACHE_LIMIT:
        cache = map_screen._outline_cache = {}
    if key not in cache:
        members = queries.get_state_provinces(map_screen, state) if state else [province]
        ids = {member["id"] for member in members}
        by_id = map_screen.world.id_to_province
        outer, inner = [], []
        for member in members:
            for neighbor_id in member.get("neighbors", ()):
                neighbor = by_id.get(neighbor_id)
                if neighbor is None:
                    continue
                if neighbor_id not in ids:
                    outer.append((member["map_color"], neighbor["map_color"]))
                elif member["id"] < neighbor_id:
                    inner.append((member["map_color"], neighbor["map_color"]))
        segments = border_segments.for_map(map_screen)
        cache[key] = segments.joined_lines(outer), segments.lines(inner)
    return cache[key]


def draw_outlines(map_screen, surface, selected, hovered):
    """The selected state's warm outer edge over thin dark province borders, and
    a pale outline on the hovered province and its state. Drawn on the screen,
    so they keep their thickness at every zoom."""
    selected_state = selected.get("state") if selected else None
    if hovered is not None:
        hovered_state = hovered.get("state")
        if hovered_state and hovered_state != selected_state:
            draw_paths(map_screen, surface, _outline(map_screen, hovered, True)[0], HOVER_COLOR, 1, outline=0)
    if selected is not None:
        outer, inner = _outline(map_screen, selected, True)
        draw_paths(map_screen, surface, inner, INNER_COLOR, 1, outline=0)
    if hovered is not None:
        draw_paths(map_screen, surface, _outline(map_screen, hovered, False)[0], HOVER_COLOR, 2, outline=1)
    if selected is not None:
        draw_paths(map_screen, surface, outer, SELECTED_COLOR, 3, outline=2, rounded=True)


def draw_province_select(map_screen, surface):
    cx, cy = map_screen.selected_province["center"]
    for offset in [0, -map_screen.world.map_w, map_screen.world.map_w]:
        sx, sy = queries.world_to_screen((cx, cy), map_screen, offset)
        if -100 < sx < c.SCREEN_WIDTH + 100:
            radius_x = max(2, int(4 * map_screen.camera.zoom))
            radius_y = int(radius_x * map_screen.camera.tilt_factor) if c.APPLY_TILT_TO_OVERLAYS else radius_x
            pygame.draw.ellipse(surface, (255, 255, 0), pygame.Rect(int(sx) - radius_x, int(sy) - radius_y, radius_x*2, radius_y*2), 2)
