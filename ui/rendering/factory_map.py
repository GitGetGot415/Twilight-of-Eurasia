"""State boundaries, hover and factory capacity in the Economy map view."""

from functools import lru_cache

import numpy as np
import pygame

import data.constants as c
from data import queries
from ui.rendering import province_pixels, refresh_map
from ui.rendering.font_manager import fonts
from ui.widgets.text_utils import fit_text


STATE_BORDER_COLOR = (211, 231, 223, 225)
STATE_BORDER_EDGE_ALPHA = 115
PROVINCE_SEAM_COLOR = (113, 131, 132, 125)
STATE_HOVER_COLOR = (182, 246, 218, 64)
LABEL_BACKGROUND_COLOR = (21, 29, 34, 244)
LABEL_BORDER_COLOR = (103, 126, 126)
LABEL_HOVER_COLOR = (175, 233, 210)
LABEL_FULL_COLOR = (247, 179, 109)


class FactoryMap:
    def __init__(self, map_screen):
        self.id_map = map_screen.id_map
        self.map_data = map_screen.world.map_data
        self.loop_map = map_screen.world.loop_map
        pixels = province_pixels.for_id_map(self.id_map)
        cities = queries.get_cities(map_screen)
        states = {}
        self.sites = [None]
        state_by_slot = np.zeros(pixels.slot_count + 1, dtype=pixels.dtype)
        gap_slots = np.ones(pixels.slot_count + 1, dtype=bool)
        for color, province in self.map_data.items():
            slot = pixels.slot_for(color)
            if slot is None:
                continue
            gap_slots[slot] = False
            state = province.get("state")
            if not state or queries.is_water_province(province):
                continue
            if state not in states:
                states[state] = len(self.sites)
                self.sites.append(cities.get(state, province))
            state_by_slot[slot] = states[state]

        self.states = states
        self.state_ids = state_by_slot[refresh_map._filled_slots(pixels, gap_slots)]
        land = self.state_ids != 0
        seams = gap_slots[pixels.slots] & land

        # Trace the outline by state name, so a change of province or owner
        # inside a state never gets the same border as its perimeter.
        edges = np.zeros_like(land)
        across = self.state_ids[1:] != self.state_ids[:-1]
        edges[1:] |= across
        edges[:-1] |= across
        below = self.state_ids[:, 1:] != self.state_ids[:, :-1]
        edges[:, 1:] |= below
        edges[:, :-1] |= below
        if self.loop_map:
            across = self.state_ids[0] != self.state_ids[-1]
            edges[0] |= across
            edges[-1] |= across
        else:
            edges[[0, -1]] = True
        edges[:, [0, -1]] = True
        outer = edges.copy()
        outer[1:] |= edges[:-1]
        outer[:-1] |= edges[1:]
        outer[:, 1:] |= edges[:, :-1]
        outer[:, :-1] |= edges[:, 1:]
        outer &= land
        edges &= land

        self.outlines = pygame.Surface(self.id_map.get_size(), pygame.SRCALPHA)
        rgb = pygame.surfarray.pixels3d(self.outlines)
        alpha = pygame.surfarray.pixels_alpha(self.outlines)
        rgb[seams] = PROVINCE_SEAM_COLOR[:3]
        alpha[seams] = PROVINCE_SEAM_COLOR[3]
        rgb[outer] = STATE_BORDER_COLOR[:3]
        alpha[outer] = STATE_BORDER_EDGE_ALPHA
        alpha[edges] = STATE_BORDER_COLOR[3]
        del rgb, alpha

        self.hover_state = None
        self.hover_texture = None
        self.label_view = None
        self.label_hitboxes = []

    @staticmethod
    def view_key(map_screen, left):
        camera = map_screen.camera
        return camera.pos.x, camera.pos.y, camera.zoom, camera.tilt_factor, map_screen.top_ui_height, left

    def province_at(self, map_screen, position, left=0):
        """Use the displayed label or the state under this point, including internal seams."""
        if self.label_view == self.view_key(map_screen, left):
            for rect, site in self.label_hitboxes:
                if rect.collidepoint(position):
                    return site

        mx, my = position
        camera = map_screen.camera
        x = camera.pos.x + mx / camera.zoom
        y = camera.pos.y + (my - map_screen.top_ui_height) / (camera.zoom * camera.tilt_factor)
        width, height = self.state_ids.shape
        if self.loop_map:
            x %= width
        if 0 <= x < width and 0 <= y < height:
            state_id = self.state_ids[int(x), int(y)]
            return self.sites[state_id] or queries.get_clicked_province(position, map_screen)
        return None

    def highlight(self, province):
        """The cropped texture and world bounds for the entire hovered state."""
        state = (province or {}).get("state")
        if state == self.hover_state:
            return self.hover_texture
        self.hover_state = state
        self.hover_texture = None
        if state in self.states:
            selected = self.state_ids == self.states[state]
            xs = np.flatnonzero(selected.any(axis=1))
            ys = np.flatnonzero(selected.any(axis=0))
            bounds = pygame.Rect(xs[0], ys[0], xs[-1] - xs[0] + 1, ys[-1] - ys[0] + 1)
            texture = pygame.Surface(bounds.size, pygame.SRCALPHA)
            texture.fill(STATE_HOVER_COLOR)
            alpha = pygame.surfarray.pixels_alpha(texture)
            alpha *= selected[bounds.left:bounds.right, bounds.top:bounds.bottom]
            del alpha
            self.hover_texture = texture, bounds
        return self.hover_texture

    def draw_labels(self, map_screen, surface, viewport, hovered):
        self.label_view = self.view_key(map_screen, viewport.left)
        self.label_hitboxes.clear()
        player = map_screen.session.player_country
        world = map_screen.world
        offsets = (0, -world.map_w, world.map_w) if self.loop_map else (0,)
        sites = sorted(self.sites[1:], key=lambda site: site.get("owner") != player)
        hovered_state = (hovered or {}).get("state")
        search_area = viewport.inflate(200, 100)
        for site in sites:
            for offset in offsets:
                center = queries.world_to_screen(site["center"], map_screen, offset)
                if not search_area.collidepoint(center):
                    continue
                capacity = None
                if site.get("city") and queries.is_province_visible(map_screen, site["id"]):
                    civilian, military, queued, maximum = queries.get_factory_capacity(
                        map_screen, site.get("owner"), site)
                    capacity = civilian + military, queued, maximum
                label = _label(site["state"], bool(site.get("city")), capacity)
                rect = label.get_rect(center=center)
                if (not viewport.contains(rect)
                        or any(rect.colliderect(previous.inflate(8, 6))
                               for previous, _site in self.label_hitboxes)):
                    continue
                surface.blit(label, rect)
                self.label_hitboxes.append((rect, site))
                if site["state"] == hovered_state:
                    pygame.draw.rect(surface, LABEL_HOVER_COLOR, rect, 2, border_radius=5)


def for_map(map_screen):
    geometry = getattr(map_screen, "_factory_map", None)
    if (geometry is None or geometry.id_map is not map_screen.id_map
            or geometry.map_data is not map_screen.world.map_data
            or geometry.loop_map != map_screen.world.loop_map):
        geometry = map_screen._factory_map = FactoryMap(map_screen)
    return geometry


def _free_slots_text(free):
    return "1 slot free" if free == 1 else f"{free} slots free"


@lru_cache(maxsize=2048)
def _label(state, has_city, capacity):
    title_font = fonts.get("small")
    detail_font = fonts.get("tiny")
    title = title_font.render(fit_text(state, title_font, 177), True, c.UI_TEXT_BRIGHT)
    if capacity is None:
        caption = "Factory details hidden" if has_city else "No factory site"
        details = [detail_font.render(caption, True, c.UI_TEXT_LIGHT)]
    else:
        built, queued, maximum = capacity
        free = max(0, maximum - built - queued)
        status_color = c.UI_TEXT_LIGHT if free else LABEL_FULL_COLOR
        details = [
            detail_font.render(f"{built} built  ·  {queued} queued  /  {maximum} max", True, c.UI_TEXT_BRIGHT),
            detail_font.render(_free_slots_text(free) if free else "Full", True, status_color),
        ]
    rows = [title, *details]
    width = max(row.get_width() for row in rows) + 16
    height = sum(row.get_height() for row in rows) + 8
    label = pygame.Surface((width, height), pygame.SRCALPHA)
    rect = label.get_rect()
    pygame.draw.rect(label, LABEL_BACKGROUND_COLOR, rect, border_radius=5)
    pygame.draw.rect(label, LABEL_BORDER_COLOR, rect, 1, border_radius=5)
    y = 4
    for row in rows:
        label.blit(row, row.get_rect(midtop=(width // 2, y)))
        y += row.get_height()
    return label


def tooltip_lines(map_screen, province, *, check_buildability=True):
    state = province.get("state")
    if not state or queries.is_water_province(province):
        return []
    site = queries.get_factory_site(map_screen, province)
    if site is None:
        return [state, "This state has no factory site."]
    lines = [state, f"Factory site in {site['city']}"]
    if not queries.is_province_visible(map_screen, site["id"]):
        return [*lines, "Factory details hidden by fog of war."]
    civilian, military, queued, maximum = queries.get_factory_capacity(map_screen, site.get("owner"), site)
    free = max(0, maximum - civilian - military - queued)
    lines.extend((f"{civilian} civilian  ·  {military} military",
                  f"{queued} queued  ·  {maximum} max  ·  {_free_slots_text(free)}"))
    player = map_screen.session.player_country
    if check_buildability and queries.is_playable(player, map_screen.world.nation_data):
        error = queries.construction_error(map_screen, player, site, c.CIVILIAN_FACTORY)
        if error:
            lines.append(error)
    return lines
