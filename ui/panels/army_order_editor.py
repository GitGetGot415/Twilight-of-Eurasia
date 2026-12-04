"""Edit an army's placement or offensive on its current map workspace."""

from collections import defaultdict, deque
from math import ceil, floor

import numpy as np
import pygame

import data.constants as c
from data import queries
from map_logic.system32 import fronts
from ui.rendering import border_segments, front_lines, province_pixels
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements


TITLES = {"area": "Edit target area", "offensive": "Plan offensive"}
AREA_COLOR = (70, 220, 135)
BORDER_COLOR = (100, 145, 215)
PANEL_COLOR = (15, 22, 42)


def give_front_orders(map_screen, army_id):
    if map_screen.session.world_busy:
        return
    world = map_screen.world
    country = map_screen.session.player_country
    army = next((item for item in queries.get_armies(country, world.nation_data, world.map_data)
                 if item["id"] == army_id), None)
    if army is not None:
        fronts.order_army(map_screen, country, army)
    map_screen.invalidate_map_presentation_cache()


class Border:
    """Pick and connect the player's visible land border edges."""

    def __init__(self, map_screen, country):
        self.map_screen = map_screen
        world = map_screen.world
        segments = border_segments.for_map(map_screen)
        self.enemies = {}
        self.paths = {}
        self.ends = {}
        self.links = defaultdict(list)
        by_province = defaultdict(list)
        for friendly_id, province in world.id_to_province.items():
            if province.get("owner") != country or queries.is_water_province(province):
                continue
            for opposing_id in province.get("neighbors", ()):
                opposing = world.id_to_province.get(opposing_id)
                if not opposing or queries.is_water_province(opposing):
                    continue
                enemy = opposing.get("owner")
                if enemy == country or enemy in c.UNPLAYABLE_NATIONS or enemy not in world.nation_data:
                    continue
                edge = friendly_id, opposing_id
                paths = segments.edge(province["map_color"], opposing["map_color"])
                if paths:
                    self.enemies[edge] = enemy
                    self.paths[edge] = paths
                    longest = max(paths, key=len)
                    self.ends[edge] = longest[[0, -1]]
                    by_province[friendly_id].append(edge)
                    by_province[opposing_id].append(edge)

        all_points = []
        self.point_edges = []
        for edge, paths in self.paths.items():
            for path in paths:
                all_points.append(path)
                self.point_edges.extend([edge] * len(path))
            friendly_id, opposing_id = edge
            nearby = set(by_province[friendly_id] + by_province[opposing_id])
            # At a four-province junction, border edges can touch without sharing a province.
            for neighbor in world.id_to_province[friendly_id].get("neighbors", ()):
                nearby.update(other for other in by_province.get(neighbor, ())
                              if other[0] == neighbor
                              and other[1] in world.id_to_province[opposing_id].get("neighbors", ()))
            for other in sorted(nearby):
                if other <= edge or self.enemies[other] != self.enemies[edge]:
                    continue
                delta = self.ends[edge][:, None] - self.ends[other][None, :]
                reach = (border_segments.GAP if friendly_id == other[0] or opposing_id == other[1]
                         else border_segments.CELL * 1.5)
                if self._distance_squared(delta).min() <= reach ** 2:
                    self.links[edge].append(other)
                    self.links[other].append(edge)
        self.points = np.concatenate(all_points) if all_points else np.empty((0, 2))

    def _distance_squared(self, delta, scale=1):
        world = self.map_screen.world
        if world.loop_map:
            delta[..., 0] = (delta[..., 0] + world.map_w / 2) % world.map_w - world.map_w / 2
        return ((delta * scale) ** 2).sum(axis=-1)

    def distance_at(self, points, position):
        camera = self.map_screen.camera
        scale = np.array((camera.zoom, camera.zoom * camera.tilt_factor))
        world_pos = ((position - np.array((0, self.map_screen.top_ui_height))) / scale
                     + np.array((camera.pos.x, camera.pos.y)))
        return self._distance_squared(points - world_pos, scale)

    def at(self, position, reachable=None):
        if not len(self.points):
            return None
        distances = self.distance_at(self.points, position)
        radius = max(14, border_segments.CELL * self.map_screen.camera.zoom)
        nearby = np.flatnonzero(distances <= radius ** 2)
        if reachable is not None:
            nearby = [index for index in nearby if self.point_edges[index] in reachable]
        index = min(nearby, key=distances.__getitem__, default=None)
        return self.point_edges[index] if index is not None else None

    def paths_from(self, start):
        previous = {start: None}
        pending = deque([start])
        while pending:
            current = pending.popleft()
            for edge in self.links[current]:
                if edge not in previous:
                    previous[edge] = current
                    pending.append(edge)
        return previous

    def handles(self, edges):
        remaining = set(edges) & self.ends.keys()
        while remaining:
            start = min(remaining)
            component = {start}
            pending = [start]
            while pending:
                for edge in self.links[pending.pop()]:
                    if edge in remaining and edge not in component:
                        component.add(edge)
                        pending.append(edge)
            remaining.difference_update(component)
            if len(component) == 1:
                for point in self.ends[start]:
                    yield point, start, component
                continue

            ends = []
            for edge in sorted(component):
                neighbors = [other for other in self.links[edge] if other in component]
                if len(neighbors) == 1:
                    delta = self.ends[edge][:, None] - self.ends[neighbors[0]][None, :]
                    outer = self._distance_squared(delta).min(axis=1).argmax()
                    ends.append((edge, self.ends[edge][outer]))
            if len(ends) == 2:
                (first, first_point), (last, last_point) = ends
                yield first_point, last, component
                yield last_point, first, component

    def draw(self, surface, edges, color, width):
        lines = [line for edge in edges for line in self.paths.get(edge, ())]
        front_lines.draw_paths(self.map_screen, surface, lines, color, width)


class ArmyOrderEditor:
    unit_box_alpha = 150

    def __init__(self, map_screen, workspace, army, kind):
        self.map_screen = map_screen
        self.workspace = workspace
        self.army_id = army["id"]
        self.color = tuple(queries.normalize_army_symbol_color(army.get("symbol_color")))
        self.kind = kind
        self.country = map_screen.session.player_country
        self.enemy = army.get("front")
        self.whole_border = bool(self.enemy and army.get("front_edges") is None)
        self.front_cleared = False
        self.edges = {tuple(edge) for edge in army.get("front_edges", ())}
        self.tiles = set(army.get("offensive" if kind == "offensive" else "defense_area", ()))
        self.rect = None
        self.control_press = None
        self.border = None
        self.border_revision = None
        self.hover_edge = None
        self.drag_paths = None
        self.other_edges = set()
        self.tile_shades = {}

    def _get_border(self):
        revision = self.map_screen._presentation_cache_revision
        if self.border_revision != revision:
            border = Border(self.map_screen, self.country)
            if self.border is not None and self.border.enemies != border.enemies:
                self.finish_drag()
            self.border = border
            self.border_revision = revision
        return self.border

    def _active_edges(self):
        border = self._get_border()
        return {edge for edge, enemy in border.enemies.items() if enemy == self.enemy}

    def layout(self, bar, strip):
        self.rect = pygame.Rect(0, strip.top - 64, 450, 60)
        left = self.workspace.panel_rect.right + 8 if self.workspace is not self.map_screen else 8
        self.rect.x = max(left, min(bar.centerx - self.rect.width // 2, c.SCREEN_WIDTH - self.rect.width - 8))
        return self.rect

    def _buttons(self):
        items = [("Apply", 65, self.apply, self.can_apply()),
                 ("Cancel", 68, self.cancel, True), ("Clear", 62, self.clear, True)]
        if self.kind == "front":
            items.append(("Whole Border", 113, self.select_whole_border, bool(self.enemy)))
        x = self.rect.x + 8
        for text, width, callback, enabled in items:
            yield text, pygame.Rect(x, self.rect.bottom - 30, width, 24), callback, enabled
            x += width + 5

    def draw_controls(self, surface):
        ui_elements.draw_pixel_panel(surface, self.rect, PANEL_COLOR, BORDER_COLOR)
        if self.kind == "front":
            if self.whole_border:
                text = "Whole border selected"
            else:
                text = "Drag along a border or move an endpoint"
        else:
            text = f"{TITLES[self.kind]} • {len(self.tiles)} provinces selected"
        small = fonts.get("small")
        surface.blit(small.render(text, True, c.UI_TEXT_LIGHT), (self.rect.left + 8, self.rect.top + 5))
        for label, rect, _callback, enabled in self._buttons():
            color = (43, 104, 76) if label == "Apply" else (46, 67, 102)
            ui_elements.draw_pixel_button(surface, rect, color, disabled=not enabled)
            drawn = small.render(label, True, c.UI_TEXT_LIGHT if enabled else c.UI_TEXT_MUTED)
            surface.blit(drawn, drawn.get_rect(center=rect.center))

    def release_control(self, position):
        pressed, self.control_press = self.control_press, None
        for _label, rect, callback, enabled in self._buttons():
            if enabled and rect.collidepoint(pressed) and rect.collidepoint(position):
                callback()
                break

    def cancel(self):
        self.map_screen.army_order_editor = None

    def clear(self):
        self.tiles.clear()
        if self.kind == "front":
            self.edges.clear()
            self.enemy = None
            self.whole_border = False
            self.front_cleared = True

    def select_whole_border(self):
        self.whole_border = True

    def can_apply(self):
        return self.kind != "front" or bool(self.edges or self.whole_border or self.front_cleared)

    def click_map(self, position):
        if self.kind != "front":
            province = queries.get_clicked_province(position, self.map_screen)
            if province and (self.kind == "area" or province.get("owner") == self.enemy):
                self.tiles.symmetric_difference_update({province["id"]})
            return

        border = self._get_border()
        if not self.whole_border:
            for point, anchor, component in border.handles(self.edges):
                if border.distance_at(point, position) <= 10 ** 2:
                    self.other_edges = self.edges - component
                    self.drag_paths = border.paths_from(anchor)
                    return
        edge = border.at(position)
        if edge is not None:
            self.enemy = border.enemies[edge]
            self.whole_border = False
            self.front_cleared = False
            self.edges = {edge}
            self.other_edges = set()
            self.drag_paths = border.paths_from(edge)

    def point_at(self, position):
        if self.kind != "front":
            return
        self.hover_edge = edge = self._get_border().at(position, self.drag_paths)
        if self.drag_paths is not None and edge in self.drag_paths:
            selected = set(self.other_edges)
            while edge is not None:
                selected.add(edge)
                edge = self.drag_paths[edge]
            self.edges = selected

    def finish_drag(self):
        self.drag_paths = None

    def apply(self):
        if not self.can_apply():
            return
        map_screen = self.map_screen
        world = map_screen.world
        if (self.country != map_screen.session.player_country or map_screen.session.world_busy
                or not map_screen.can_select_map_units()):
            map_screen.show_feedback("Armies cannot be given orders right now.")
            return
        args = self.country, self.army_id
        if self.kind == "front":
            edges = None if self.whole_border else self.edges
            if self.enemy:
                front = fronts.army_front(world, self.country, {"front": self.enemy, "front_edges": edges})
                if not front or (edges is not None and sum(map(len, front.values())) != len(edges)):
                    map_screen.show_feedback("The border has moved. Draw the frontline again.")
                    return
            army = queries.set_army_front(*args, self.enemy, world.nation_data, world.map_data,
                                          edges=edges)
        elif self.kind == "offensive":
            targets = [pid for pid in sorted(self.tiles)
                       if world.id_to_province.get(pid, {}).get("owner") == self.enemy]
            army = queries.set_army_offensive(*args, targets, world.nation_data, world.map_data)
        else:
            army = queries.set_army_defense_area(*args, sorted(self.tiles), world.nation_data, world.map_data)
        self.cancel()
        if army is None:
            map_screen.show_feedback("That army order is no longer available.")
            return
        if self.kind == "area":
            queries.queue_army_defense_orders(map_screen, *args)
            map_screen.invalidate_map_presentation_cache()
        else:
            give_front_orders(map_screen, self.army_id)
        map_screen.show_feedback("Army orders updated.")

    def draw_map(self, surface):
        if self.kind == "front":
            border = self._get_border()
            enemy = self.enemy if self.drag_paths else border.enemies.get(self.hover_edge, self.enemy)
            candidates = [edge for edge, owner in border.enemies.items() if enemy is None or owner == enemy]
            border.draw(surface, candidates, BORDER_COLOR, 2)
            selected = self._active_edges() if self.whole_border else self.edges
            border.draw(surface, selected, self.color, 5)
            if not self.whole_border:
                for point, _anchor, _component in border.handles(selected):
                    for offset in self._offsets():
                        position = queries.world_to_screen(point, self.map_screen, offset)
                        pygame.draw.circle(surface, self.color, position, 6)
                        pygame.draw.circle(surface, c.UI_TEXT_LIGHT, position, 7, 2)
            return

        color = AREA_COLOR if self.kind == "area" else front_lines.OFFENSIVE_COLOR
        for pid in self.tiles:
            self._draw_tile(surface, pid, color)

    def _offsets(self):
        world = self.map_screen.world
        return (0, -world.map_w, world.map_w) if world.loop_map else (0,)

    def _draw_tile(self, surface, pid, color):
        map_screen = self.map_screen
        if pid not in self.tile_shades:
            pixels = province_pixels.for_id_map(map_screen.id_map)
            slot = pixels.slot_for(map_screen.world.id_to_province[pid]["map_color"])
            if slot is None:
                return
            x0, x1, y0, y1 = pixels.bounds_of(slot)
            shade = pygame.Surface((x1 - x0, y1 - y0), pygame.SRCALPHA)
            shade.fill((*color, 0))
            xs, ys = pixels.pixels_of(slot)
            alpha = pygame.surfarray.pixels_alpha(shade)
            alpha[xs - x0, ys - y0] = 105
            del alpha
            self.tile_shades[pid] = shade, (x0, y0)
        shade, origin = self.tile_shades[pid]
        camera = map_screen.camera
        size = (max(1, round(shade.get_width() * camera.zoom)),
                max(1, round(shade.get_height() * camera.zoom * camera.tilt_factor)))
        for offset in self._offsets():
            target = pygame.Rect(queries.world_to_screen(origin, map_screen, offset), size)
            visible = target.clip(surface.get_clip())
            if not visible.width or not visible.height:
                continue
            sx, sy = target.width / shade.get_width(), target.height / shade.get_height()
            x0 = floor((visible.left - target.left) / sx)
            y0 = floor((visible.top - target.top) / sy)
            x1 = min(shade.get_width(), ceil((visible.right - target.left) / sx))
            y1 = min(shade.get_height(), ceil((visible.bottom - target.top) / sy))
            source = pygame.Rect(x0, y0, x1 - x0, y1 - y0)
            dest = (target.x + round(x0 * sx), target.y + round(y0 * sy))
            dest_size = (max(1, round(source.width * sx)), max(1, round(source.height * sy)))
            surface.blit(pygame.transform.scale(shade.subsurface(source), dest_size), dest)
