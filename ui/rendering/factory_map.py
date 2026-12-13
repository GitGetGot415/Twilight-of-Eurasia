"""State boundaries, hover and factory capacity in the Construction map view."""

from functools import lru_cache

import numpy as np
import pygame

import data.constants as c
from data import queries
from ui.rendering import province_pixels, symbol_loader
from ui.rendering.font_manager import fonts


STATE_BORDER_COLOR = (211, 231, 223, 225)
STATE_BORDER_EDGE_ALPHA = 115
STATE_HOVER_COLOR = (182, 246, 218, 64)
EMPTY_STATE_COLOR = (0, 0, 0)
MIN_FACTORY_COLOR = (22, 80, 18)
MAX_FACTORY_COLOR = (82, 226, 62)
FACTORY_COLOR_CAP = 12
FACTORY_LABEL_MIN_ZOOM = 2.5
BUILDING_STRIPE_COLOR = (235, 200, 40)
FULL_STRIPE_COLOR = (45, 115, 245)
STRIPE_PERIOD = 16
STRIPE_WIDTH = 6
_FULL_REPAINT_THRESHOLD = 64
LABEL_BACKGROUND_COLOR = (*c.HUD_PANEL_BG, 240)
LABEL_BORDER_COLOR = c.HUD_PANEL_BORDER
LABEL_HOVER_COLOR = (255, 255, 255)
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
        state_bounds = [None]
        state_by_slot = np.zeros(pixels.slot_count, dtype=pixels.dtype)
        for color, province in self.map_data.items():
            slot = pixels.slot_for(color)
            if slot is None:
                continue
            state = province.get("state")
            if not state or queries.is_water_province(province):
                continue
            if state not in states:
                states[state] = len(self.sites)
                self.sites.append(cities.get(state))
                state_bounds.append(None)
            state_id = states[state]
            state_by_slot[slot] = state_id
            x0, x1, y0, y1 = pixels.bounds_of(slot)
            prev = state_bounds[state_id]
            state_bounds[state_id] = (x0, x1, y0, y1) if prev is None else (
                min(prev[0], x0), max(prev[1], x1), min(prev[2], y0), max(prev[3], y1))

        self.states = states
        self.state_bounds = state_bounds
        slots = pixels.slots
        self.state_ids = state_by_slot[slots]
        land = self.state_ids != 0

        # Trace the outline by state name, so a change of province or owner
        # inside a state never gets a border inside its perimeter.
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

        width, height = self.state_ids.shape
        xs = np.arange(width, dtype=np.uint16)[:, None]
        ys = np.arange(height, dtype=np.uint16)[None, :]
        kind = (((xs + ys) % STRIPE_PERIOD) < STRIPE_WIDTH).astype(np.uint8)
        kind[outer] = 2
        kind[edges] = 3
        slot_dtype = np.uint16 if len(self.sites) * 4 <= np.iinfo(np.uint16).max else np.uint32
        self.pixel_slot = (self.state_ids.astype(slot_dtype) * 4) + kind.astype(slot_dtype)

        self.outlines = pygame.Surface(self.id_map.get_size(), pygame.SRCALPHA)
        self._edge_pixel = self.outlines.map_rgb((*STATE_BORDER_COLOR[:3], 255)) & 0xFFFFFFFF
        self._clear_pixel = self.outlines.map_rgb((0, 0, 0, 0)) & 0xFFFFFFFF
        self.lut32 = np.full(len(self.sites) * 4, self._clear_pixel, dtype=np.uint32)

        self.visible_sites = None
        self.state_visuals = None
        self.visual_key = None
        self.hover_state = None
        self.hover_texture = None
        self.label_view = None
        self.label_hitboxes = []

    @staticmethod
    def view_key(map_screen, left):
        camera = map_screen.camera
        return camera.pos.x, camera.pos.y, camera.zoom, camera.tilt_factor, map_screen.top_ui_height, left

    def _pack_rgba(self, rgb, alpha=255):
        return self.outlines.map_rgb((*rgb, alpha)) & 0xFFFFFFFF

    def _set_state_lut(self, state_id, visual):
        base = state_id * 4
        if visual is None:
            self.lut32[base:base + 4] = self._clear_pixel
            return
        fill, stripe = visual
        blend = STATE_BORDER_EDGE_ALPHA / 255
        outer_rgb = tuple(round(low + (high - low) * blend)
                          for low, high in zip(fill, STATE_BORDER_COLOR[:3]))
        self.lut32[base] = self._pack_rgba(fill)
        self.lut32[base + 1] = self._pack_rgba(stripe)
        self.lut32[base + 2] = self._pack_rgba(outer_rgb)
        self.lut32[base + 3] = self._edge_pixel

    def update_outlines(self, map_screen, deployment=None):
        """Shade visible states for factory construction or unit deployment."""
        factory_type = getattr(map_screen, "construction_factory_type", None)
        key = (
            map_screen.session.player_country,
            getattr(map_screen, "_economy_revision", None),
            id(getattr(map_screen, "visible_provinces", None)),
            id(getattr(map_screen, "partial_visible_provinces", None)),
            factory_type,
            deployment,
        )
        if key[1] is not None and key == self.visual_key:
            return False

        if deployment is None:
            visuals = tuple(_state_visual(map_screen, site, factory_type) for site in self.sites)
        else:
            country, unit = deployment
            visuals = tuple(_deployment_visual(map_screen, site, country, unit) for site in self.sites)
        if visuals == self.state_visuals:
            self.visual_key = key
            return False

        self.visible_sites = tuple(item is not None for item in visuals)
        prev = self.state_visuals
        changed = []
        for state_id, visual in enumerate(visuals):
            if prev is None or visual != prev[state_id]:
                self._set_state_lut(state_id, visual)
                if state_id:
                    changed.append(state_id)

        surface_pixels = pygame.surfarray.pixels2d(self.outlines)
        if prev is None or len(changed) > _FULL_REPAINT_THRESHOLD:
            surface_pixels[:] = self.lut32[self.pixel_slot]
        else:
            for state_id in changed:
                bounds = self.state_bounds[state_id]
                if bounds is not None:
                    x0, x1, y0, y1 = bounds
                    surface_pixels[x0:x1, y0:y1] = self.lut32[self.pixel_slot[x0:x1, y0:y1]]
        del surface_pixels
        self.state_visuals = visuals
        self.visual_key = key
        return True

    def site_at(self, map_screen, position, left=0):
        """Resolve an accessible construction site from a label or its state footprint."""
        if self.label_view == self.view_key(map_screen, left):
            for rect, site in reversed(self.label_hitboxes):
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
            mask = selected[bounds.left:bounds.right, bounds.top:bounds.bottom]
            edge = np.zeros_like(mask)
            if mask.shape[0] > 1:
                edge[1:] |= mask[1:] & ~mask[:-1]
                edge[:-1] |= mask[:-1] & ~mask[1:]
            if mask.shape[1] > 1:
                edge[:, 1:] |= mask[:, 1:] & ~mask[:, :-1]
                edge[:, :-1] |= mask[:, :-1] & ~mask[:, 1:]
            edge[[0, -1], :] |= mask[[0, -1], :]
            edge[:, [0, -1]] |= mask[:, [0, -1]]
            texture = pygame.Surface(bounds.size, pygame.SRCALPHA)
            pixels = pygame.surfarray.pixels3d(texture)
            alpha = pygame.surfarray.pixels_alpha(texture)
            pixels[mask] = STATE_HOVER_COLOR[:3]
            alpha[mask] = STATE_HOVER_COLOR[3]
            pixels[edge] = (255, 255, 255)
            alpha[edge] = 220
            del pixels, alpha
            self.hover_texture = texture, bounds
        return self.hover_texture

    def draw_labels(self, map_screen, surface, viewport, hovered):
        self.label_hitboxes.clear()
        if map_screen.camera.zoom < FACTORY_LABEL_MIN_ZOOM:
            self.label_view = None
            return
        self.label_view = self.view_key(map_screen, viewport.left)
        clip = viewport.clip(surface.get_clip())
        if not clip:
            return
        target = surface.subsurface(clip)
        search_area = clip.inflate(200, 100)
        world = map_screen.world
        offsets = (0, -world.map_w, world.map_w) if self.loop_map else (0,)
        hovered_state = (hovered or {}).get("state")
        core_tool = map_screen.construction_factory_type == c.CORE_PROJECT
        core_icon = symbol_loader.get_symbol("Star", 1, None, fit_size=(20, 20)) if core_tool else None
        for site, visible in zip(self.sites, self.visible_sites):
            if not visible:
                continue
            for offset in offsets:
                center = queries.world_to_screen(site["center"], map_screen, offset)
                if not search_area.collidepoint(center):
                    continue
                if core_tool:
                    if core_icon is None:
                        continue
                    label = core_icon
                else:
                    civilian, military, dockyards, queued, maximum = queries.get_factory_capacity(
                        map_screen, site["owner"], site)
                    label = _label(civilian + military + dockyards, queued, maximum)
                rect = label.get_rect(center=center).move(-clip.x, -clip.y)
                visible_rect = target.blit(label, rect)
                if not visible_rect:
                    continue
                self.label_hitboxes.append((visible_rect.move(clip.topleft), site))
                if site["state"] == hovered_state:
                    pygame.draw.rect(target, LABEL_HOVER_COLOR, rect, 2, border_radius=5)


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


def _deployment_visual(map_screen, site, country, unit):
    if site is not None and site.get("owner") == country and queries.is_province_visible(map_screen, site["id"]):
        target, _ = queries.deployment_target(map_screen, country, site, unit)
        if target is not None:
            return MIN_FACTORY_COLOR, MIN_FACTORY_COLOR
    return None


def factory_fill_color(built):
    """Pure black at 0 factories, scaling to bright saturated green as factories increase."""
    if built <= 0:
        return EMPTY_STATE_COLOR
    t = min(1.0, (built / FACTORY_COLOR_CAP) ** 0.65)
    return tuple(round(low + (high - low) * t)
                 for low, high in zip(MIN_FACTORY_COLOR, MAX_FACTORY_COLOR))


def _state_visual(map_screen, site, factory_type):
    if not _show_site(map_screen, site):
        return None
    if factory_type == c.CORE_PROJECT:
        country = map_screen.session.player_country
        if not queries.get_uncored_state_provinces(map_screen, country, site["state"]):
            return None
        queued = queries.core_project_queued(map_screen, country, site)
        return MIN_FACTORY_COLOR, BUILDING_STRIPE_COLOR if queued else MIN_FACTORY_COLOR
    # Dockyards stand only in states whose city is on the coast.
    if factory_type == c.DOCKYARD and not site.get("is_coastal", False):
        return None
    civilian, military, dockyards, queued, maximum = queries.get_factory_capacity(
        map_screen, site["owner"], site)
    built = civilian + military + dockyards
    color_count = built
    if factory_type == c.CIVILIAN_FACTORY:
        color_count = civilian
    elif factory_type == c.MILITARY_FACTORY:
        color_count = military
    elif factory_type == c.DOCKYARD:
        color_count = dockyards
    fill = factory_fill_color(color_count)
    if factory_type == c.INFRASTRUCTURE:
        queue = map_screen.world.nation_data.get(site["owner"], {}).get("construction", ())
        expanding = any(project["building"] == c.INFRASTRUCTURE and project["province"] == site["id"]
                        for project in queue)
        stripe = BUILDING_STRIPE_COLOR if expanding else fill
    elif maximum > 0 and built + queued >= maximum:
        stripe = FULL_STRIPE_COLOR
    elif queued > 0:
        stripe = BUILDING_STRIPE_COLOR
    else:
        stripe = fill
    return fill, stripe


@lru_cache(maxsize=2048)
def _label(built, queued, maximum):
    font = fonts.get("tiny")
    details = [font.render(str(built), True, c.UI_TEXT_BRIGHT)]
    if queued:
        details.append(font.render(f" + {queued}", True, c.COLOR_GOLD_HIGHLIGHT))
    details.append(font.render(f" / {maximum}", True, c.UI_TEXT_BRIGHT))
    width = sum(part.get_width() for part in details) + 16
    label = pygame.Surface((width, font.get_height() + 8), pygame.SRCALPHA)
    rect = label.get_rect()
    pygame.draw.rect(label, LABEL_BACKGROUND_COLOR, rect, border_radius=5)
    border_color = (LABEL_FULL_COLOR if built + queued >= maximum
                    else c.HUD_ACCENT_COLOR if queued else LABEL_BORDER_COLOR)
    pygame.draw.rect(label, border_color, rect, 1, border_radius=5)
    x = 8
    for part in details:
        label.blit(part, (x, 4))
        x += part.get_width()
    return label


def tooltip_lines(map_screen, site, building=c.CIVILIAN_FACTORY):
    if not _show_site(map_screen, site):
        return []
    if building == c.CORE_PROJECT:
        country = map_screen.session.player_country
        error = queries.construction_error(map_screen, country, site, building)
        return [site["state"], error or f"Core · {queries.get_building_cost(building, map_screen):,}"]
    owner = site.get("owner")
    civilian, military, dockyards, queued, maximum = queries.get_factory_capacity(map_screen, owner, site)
    queue = map_screen.world.nation_data.get(owner, {}).get("construction", ())
    new_slots = sum(p["building"] == c.INFRASTRUCTURE and p["province"] == site["id"] for p in queue)
    built = civilian + military + dockyards
    used = f"{built} + {queued}" if queued else str(built)
    parts = []
    for count, kind, label in ((civilian, c.CIVILIAN_FACTORY, "civ"), (military, c.MILITARY_FACTORY, "mil"),
                               (dockyards, c.DOCKYARD, "dock")):
        waiting = sum(p["building"] == kind and p["province"] == site["id"] for p in queue)
        parts.append(f"{count} (+{waiting}) {label}" if waiting else f"{count} {label}")
    state = site.get("state") or f"Province #{site['id']}"
    lines = [f"{state}: {used} / {maximum}  ·  " + "  ·  ".join(parts)]
    if new_slots:
        lines.append(f"Queued slots +{new_slots}")
    if error := queries.construction_error(map_screen, owner, site, building):
        lines.append(error)
    return lines
