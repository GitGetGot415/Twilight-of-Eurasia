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
                self.sites.append(cities.get(state))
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
        self.outline_alpha = np.zeros_like(self.state_ids, dtype=np.uint8)
        rgb = pygame.surfarray.pixels3d(self.outlines)
        rgb[seams] = PROVINCE_SEAM_COLOR[:3]
        self.outline_alpha[seams] = PROVINCE_SEAM_COLOR[3]
        rgb[outer] = STATE_BORDER_COLOR[:3]
        self.outline_alpha[outer] = STATE_BORDER_EDGE_ALPHA
        self.outline_alpha[edges] = STATE_BORDER_COLOR[3]
        del rgb

        self.visible_sites = None
        self.hover_state = None
        self.hover_texture = None
        self.label_view = None
        self.label_hitboxes = []

    @staticmethod
    def view_key(map_screen, left):
        camera = map_screen.camera
        return camera.pos.x, camera.pos.y, camera.zoom, camera.tilt_factor, map_screen.top_ui_height, left

    def update_outlines(self, map_screen):
        """Mask the factory overlay to visible states whose city the player controls."""
        visible = tuple(_show_site(map_screen, site) for site in self.sites)
        if visible == self.visible_sites:
            return False
        self.visible_sites = visible
        alpha = pygame.surfarray.pixels_alpha(self.outlines)
        np.multiply(self.outline_alpha, np.asarray(visible)[self.state_ids], out=alpha)
        return True

    def site_at(self, map_screen, position, left=0):
        """Resolve an accessible factory site from a label or its state footprint."""
        if self.label_view == self.view_key(map_screen, left):
            for rect, site in self.label_hitboxes:
                if rect.collidepoint(position) and _show_site(map_screen, site):
                    return site

        mx, my = position
        camera = map_screen.camera
        x = camera.pos.x + mx / camera.zoom
        y = camera.pos.y + (my - map_screen.top_ui_height) / (camera.zoom * camera.tilt_factor)
        width, height = self.state_ids.shape
        if self.loop_map:
            x %= width
        if 0 <= x < width and 0 <= y < height:
            site = self.sites[self.state_ids[int(x), int(y)]]
            if _show_site(map_screen, site):
                return site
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
        world = map_screen.world
        offsets = (0, -world.map_w, world.map_w) if self.loop_map else (0,)
        hovered_state = (hovered or {}).get("state")
        search_area = viewport.inflate(200, 100)
        for site, visible in zip(self.sites, self.visible_sites):
            if not visible:
                continue
            for offset in offsets:
                center = queries.world_to_screen(site["center"], map_screen, offset)
                if not search_area.collidepoint(center):
                    continue
                civilian, military, queued, maximum = queries.get_factory_capacity(
                    map_screen, site["owner"], site)
                label = _label(site["state"], civilian + military, queued, maximum)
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


def _show_site(map_screen, site):
    return (site is not None and site.get("owner") == map_screen.session.player_country
            and queries.is_province_visible(map_screen, site["id"]))


@lru_cache(maxsize=2048)
def _label(state, built, queued, maximum):
    title_font = fonts.get("small")
    detail_font = fonts.get("tiny")
    title = title_font.render(fit_text(state, title_font, 177), True, c.UI_TEXT_BRIGHT)
    details = [detail_font.render(str(built), True, c.UI_TEXT_BRIGHT)]
    if queued:
        details.append(detail_font.render(f" + {queued}", True, c.COLOR_GOLD_HIGHLIGHT))
    details.append(detail_font.render(f" / {maximum}", True, c.UI_TEXT_BRIGHT))
    details_width = sum(part.get_width() for part in details)
    width = max(title.get_width(), details_width) + 16
    height = title.get_height() + detail_font.get_height() + 8
    label = pygame.Surface((width, height), pygame.SRCALPHA)
    rect = label.get_rect()
    pygame.draw.rect(label, LABEL_BACKGROUND_COLOR, rect, border_radius=5)
    border_color = LABEL_FULL_COLOR if built + queued >= maximum else LABEL_BORDER_COLOR
    pygame.draw.rect(label, border_color, rect, 1, border_radius=5)
    label.blit(title, title.get_rect(midtop=(width // 2, 4)))
    x = (width - details_width) // 2
    y = 4 + title.get_height()
    for part in details:
        label.blit(part, (x, y))
        x += part.get_width()
    return label


def tooltip_lines(map_screen, site, building=c.CIVILIAN_FACTORY):
    if not _show_site(map_screen, site):
        return []
    civilian, military, queued, maximum = queries.get_factory_capacity(map_screen, site.get("owner"), site)
    built = civilian + military
    used = f"{built} + {queued}" if queued else str(built)
    lines = [site["state"]]
    if site["city"] != site["state"]:
        lines.append(site["city"])
    lines.append(f"{used} / {maximum}  ·  {civilian} civ  ·  {military} mil")
    if error := queries.construction_error(map_screen, site["owner"], site, building):
        lines.append(error)
    return lines
