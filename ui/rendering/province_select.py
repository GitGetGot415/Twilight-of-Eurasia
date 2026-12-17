import pygame
from data import queries
from ui.rendering import border_segments, province_pixels
from ui.rendering.front_lines import draw_paths

SELECTED_COLOR = (255, 205, 70)
SELECTED_PROVINCE_COLOR = (255, 250, 225)
SELECTED_PROVINCE_FILL = (255, 235, 150, 70)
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
        outer, inner = _border_pairs(map_screen.world.id_to_province, members)
        segments = border_segments.for_map(map_screen)
        cache[key] = segments.joined_lines(outer), segments.lines(inner)
    return cache[key]


def _border_pairs(by_id, provinces):
    ids = {province["id"] for province in provinces}
    outer, inner = [], []
    for province in provinces:
        for neighbor_id in province.get("neighbors", ()):
            neighbor = by_id.get(neighbor_id)
            if neighbor is None:
                continue
            if neighbor_id not in ids:
                outer.append((province["map_color"], neighbor["map_color"]))
            elif province["id"] < neighbor_id:
                inner.append((province["map_color"], neighbor["map_color"]))
    return outer, inner


def province_group_outline(map_screen, province_ids):
    """Trace the outside of precisely these provinces, including partial states."""
    by_id = map_screen.world.id_to_province
    provinces = [by_id[province_id] for province_id in province_ids]
    outer, _ = _border_pairs(by_id, provinces)
    return border_segments.for_map(map_screen).joined_lines(outer) if outer else ()


def province_fill(map_screen, province):
    """(texture, bounds): a light tint over the clicked province of a state, in map pixels."""
    if not province or not province.get("state"):
        return None
    key = (map_screen.id_map, province["id"])
    cached = getattr(map_screen, "_province_fill", None)
    if cached is None or cached[0] != key:
        pixels = province_pixels.for_id_map(map_screen.id_map)
        slot = pixels.slot_for(province["map_color"])
        fill = None
        if slot is not None:
            x0, x1, y0, y1 = pixels.bounds_of(slot)
            bounds = pygame.Rect(x0, y0, x1 - x0, y1 - y0)
            texture = pygame.Surface(bounds.size, pygame.SRCALPHA)
            texture.fill(SELECTED_PROVINCE_FILL)
            alpha = pygame.surfarray.pixels_alpha(texture)
            alpha *= pixels.slots[bounds.left:bounds.right, bounds.top:bounds.bottom] == slot
            del alpha
            fill = texture, bounds
        cached = map_screen._province_fill = key, fill
    return cached[1]


def draw_state_highlights(map_screen, surface, states):
    """Outline named states without changing the map selection."""
    paths = []
    for state in states:
        provinces = queries.get_state_provinces(map_screen, state)
        if provinces:
            paths.extend(_outline(map_screen, provinces[0], True)[0])
    if paths:
        draw_paths(map_screen, surface, paths, SELECTED_COLOR, 3)


def draw_outlines(map_screen, surface, selected, hovered):
    """The selected state's warm outer edge over thin dark province borders, a
    light gold outline on the clicked province in it, and a pale outline on the
    hovered province and its state. Drawn on the screen, so they keep their
    thickness at every zoom."""
    selected_state = selected.get("state") if selected else None
    if hovered is not None:
        hovered_state = hovered.get("state")
        if hovered_state and hovered_state != selected_state:
            draw_paths(map_screen, surface, _outline(map_screen, hovered, True)[0], HOVER_COLOR, 1, outline=0)
    if selected is not None:
        outer, inner = _outline(map_screen, selected, True)
        draw_paths(map_screen, surface, inner, INNER_COLOR, 1, outline=0)
    if hovered is not None and hovered is not selected:
        draw_paths(map_screen, surface, _outline(map_screen, hovered, False)[0], HOVER_COLOR, 2, outline=1)
    if selected_state:
        draw_paths(map_screen, surface, _outline(map_screen, selected, False)[0], SELECTED_PROVINCE_COLOR, 2,
                   outline=1, rounded=True)
    if selected is not None:
        draw_paths(map_screen, surface, outer, SELECTED_COLOR, 3, outline=2, rounded=True)
