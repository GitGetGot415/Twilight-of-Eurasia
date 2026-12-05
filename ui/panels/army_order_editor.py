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
BORDER_PICK_RADIUS = 22
HANDLE_PICK_RADIUS = 19
AVAILABLE_WIDTH = 6
FRONT_WIDTH = 10
AVAILABLE_COLOR = (188, 217, 242)
OTHER_BORDER_COLOR = (110, 139, 166)
EXTENSION_COLOR = (255, 214, 115)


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
    """Use the same grid paths for drawing, snapping, and following a border."""

    def __init__(self, map_screen, country):
        self.map_screen = map_screen
        world = map_screen.world
        provinces = world.id_to_province
        segments = border_segments.for_map(map_screen)
        self.enemies = {}
        self.paths = {}
        self.links = defaultdict(set)
        self.joins = defaultdict(set)
        junctions = defaultdict(list)
        for friendly_id, province in provinces.items():
            if province.get("owner") != country or queries.is_water_province(province):
                continue
            for opposing_id in province.get("neighbors", ()):
                opposing = provinces.get(opposing_id)
                if not opposing or queries.is_water_province(opposing):
                    continue
                enemy = opposing.get("owner")
                if enemy == country or enemy in c.UNPLAYABLE_NATIONS or enemy not in world.nation_data:
                    continue
                paths = segments.edge(province["map_color"], opposing["map_color"])
                for index, path in enumerate(paths):
                    contact = friendly_id, opposing_id, index
                    self.enemies[contact] = enemy
                    self.paths[contact] = path
                    for end in (0, -1):
                        x, y = path[end]
                        if world.loop_map:
                            x %= world.map_w
                        junctions[enemy, x, y].append((contact, end))

        for ends in junctions.values():
            for index, (contact, end) in enumerate(ends):
                friendly, opposing, _ = contact
                friendly_neighbors = provinces[friendly].get("neighbors", ())
                opposing_neighbors = provinces[opposing].get("neighbors", ())
                for other, other_end in ends[index + 1:]:
                    if contact == other:
                        self.joins[contact, end].add(other)
                        self.joins[other, other_end].add(contact)
                        continue
                    # At a corner, both sides must continue into their own
                    # neighboring land for this to be the same stretch.
                    if (other[0] != friendly and other[0] not in friendly_neighbors
                            or other[1] != opposing and other[1] not in opposing_neighbors):
                        continue
                    self.joins[contact, end].add(other)
                    self.joins[other, other_end].add(contact)
                    self.links[contact].add(other)
                    self.links[other].add(contact)

        self.segment_contacts = [contact for contact, path in self.paths.items()
                                 for _ in range(len(path) - 1)]
        if self.paths:
            starts = np.concatenate([path[:-1] for path in self.paths.values()])
            ends = np.concatenate([path[1:] for path in self.paths.values()])
            self.centers = (starts + ends) / 2
            self.half_lengths = abs(starts - ends) / 2

    def _distance(self, points, position):
        camera = self.map_screen.camera
        scale = np.array((camera.zoom, camera.zoom * camera.tilt_factor))
        world_pos = ((position - np.array((0, self.map_screen.top_ui_height))) / scale
                     + np.array((camera.pos.x, camera.pos.y)))
        delta = points - world_pos
        world = self.map_screen.world
        if world.loop_map:
            delta[..., 0] = (delta[..., 0] + world.map_w / 2) % world.map_w - world.map_w / 2
        return abs(delta), scale

    def distance_at(self, point, position):
        delta, scale = self._distance(point, position)
        return ((delta * scale) ** 2).sum()

    def at(self, position, reachable=None):
        if not self.segment_contacts:
            return None
        delta, scale = self._distance(self.centers, position)
        distances = ((np.maximum(0, delta - self.half_lengths) * scale) ** 2).sum(axis=1)
        nearby = np.flatnonzero(distances <= BORDER_PICK_RADIUS ** 2)
        if reachable is not None:
            nearby = [index for index in nearby if self.segment_contacts[index] in reachable]
        index = min(nearby, key=distances.__getitem__, default=None)
        return self.segment_contacts[index] if index is not None else None

    def paths_from(self, start):
        previous = {start: None}
        pending = deque([start])
        while pending:
            current = pending.popleft()
            for contact in sorted(self.links.get(current, ())):
                if contact not in previous:
                    previous[contact] = current
                    pending.append(contact)
        return previous

    def endpoints(self, contacts):
        for contact in sorted(contacts):
            for end in (0, -1):
                if not any(other in contacts for other in self.joins.get((contact, end), ())):
                    yield self.paths[contact][end], contact

    def handles(self, contacts):
        for point, tip in self.endpoints(contacts):
            anchor, stretch = tip, {tip}
            onward = contacts.intersection(self.links.get(tip, ()))
            # Anchor at the opposite tip or at the first fork, so moving one
            # branch does not shorten the others.
            while onward:
                anchor = min(onward)
                stretch.add(anchor)
                onward = contacts.intersection(self.links.get(anchor, ())) - stretch
                if len(onward) > 1:
                    break
            yield point, anchor, stretch

    def draw(self, surface, contacts, color, width):
        front_lines.draw_paths(self.map_screen, surface, (self.paths[contact] for contact in contacts),
                               color, width, outline=4, rounded=True)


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
        self.front_cleared = False
        self.tiles = set(army.get("offensive" if kind == "offensive" else "defense_area", ()))
        self.rect = None
        self.control_press = None
        self.border = None
        self.border_revision = None
        self.hover_edge = None
        self.selection = set()
        self.placement_paths = None
        self.border_press = None
        self._pending_front_apply = False
        self.preview = None
        self.retained = set()
        self.tile_shades = {}
        self._offensive_preview = None
        if kind == "front" and army.get("front_edges"):
            edges = {tuple(edge) for edge in army["front_edges"]}
            self.selection = {contact for contact in self._get_border().paths if contact[:2] in edges}

    def _get_border(self):
        revision = self.map_screen._presentation_cache_revision
        if self.border_revision != revision:
            border = Border(self.map_screen, self.country)
            if self.border is not None and self.border.enemies != border.enemies:
                self.finish_drag()
            self.border = border
            self.border_revision = revision
        return self.border

    def layout(self, bar, strip):
        if self.kind == "front":
            self.rect = pygame.Rect(0, 0, 0, 0)
            return self.rect
        self.rect = pygame.Rect(0, strip.top - 64, 450, 60)
        left = self.workspace.panel_rect.right + 8 if self.workspace is not self.map_screen else 8
        self.rect.x = max(left, min(bar.centerx - self.rect.width // 2, c.SCREEN_WIDTH - self.rect.width - 8))
        return self.rect

    def _buttons(self):
        if self.kind == "front":
            return ()
        items = [("Apply", 65, self.apply, self.can_apply()),
                 ("Cancel", 68, self.cancel, True), ("Clear", 62, self.clear, True)]
        x = self.rect.x + 8
        for text, width, callback, enabled in items:
            yield text, pygame.Rect(x, self.rect.bottom - 30, width, 24), callback, enabled
            x += width + 5

    def draw_controls(self, surface):
        if self.kind == "front":
            return
        ui_elements.draw_pixel_panel(surface, self.rect, PANEL_COLOR, BORDER_COLOR)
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
            self.finish_drag()
            self.selection.clear()
            self.enemy = None
            self.front_cleared = True

    def can_apply(self):
        return self.kind != "front" or bool(self.selection or self.front_cleared)

    def click_map(self, position):
        if self.kind != "front":
            province = queries.get_clicked_province(position, self.map_screen)
            if province and (self.kind == "area" or province.get("owner") == self.enemy):
                self.tiles.symmetric_difference_update({province["id"]})
            return

        border = self._get_border()
        if self.placement_paths is not None:
            self.point_at(position)
            if self.preview is not None:
                self.selection = self.preview
                self.finish_drag()
                self.apply()
                self.map_screen._ignore_left_until_release = True
            return

        selected = self.selection & border.paths.keys()
        handles = [(border.distance_at(point, position), anchor, component)
                   for point, anchor, component in border.handles(selected)]
        if handles:
            distance, anchor, component = min(handles, key=lambda handle: handle[0])
            if distance <= HANDLE_PICK_RADIUS ** 2:
                self._start_placement(border, anchor, self.selection - component, position)
                return
        contact = border.at(position)
        if contact is None:
            return
        enemy = border.enemies[contact]
        if not selected or enemy != self.enemy:
            self.enemy = enemy
            self.front_cleared = False
            self.selection = {edge for edge, owner in border.enemies.items() if owner == enemy}
            self.border_press = position
            self._pending_front_apply = True
        elif contact in selected:
            # An enclave's border can be a closed loop with no endpoint to grab.
            component = selected & border.paths_from(contact).keys()
            if not any(border.endpoints(component)):
                self._start_placement(border, contact, self.selection - component, position)

    def _start_placement(self, border, anchor, retained, position):
        self.placement_paths = border.paths_from(anchor)
        self.retained = retained
        self.border_press = position
        self._pending_front_apply = False
        self.preview = None

    def point_at(self, position):
        if self.kind != "front":
            return
        self.hover_edge = contact = self._get_border().at(position, self.placement_paths)
        self.preview = None
        if self.placement_paths is not None and contact is not None:
            self.preview = set(self.retained)
            while contact is not None:
                self.preview.add(contact)
                contact = self.placement_paths[contact]

    def release_map(self, position):
        pressed, self.border_press = self.border_press, None
        pending_apply, self._pending_front_apply = self._pending_front_apply, False
        if pending_apply:
            self.finish_drag()
            if position is not None:
                self.apply()
            return
        if position is None or pressed is None or pygame.Vector2(pressed).distance_squared_to(position) < 5 ** 2:
            return
        self.point_at(position)
        if self.preview is not None:
            self.selection = self.preview
            self.finish_drag()
            if self.kind == "front":
                self.apply()

    def finish_drag(self):
        self.placement_paths = None
        self.border_press = None
        self._pending_front_apply = False
        self.preview = None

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
            edges = {contact[:2] for contact in self.selection}
            if self.enemy:
                front = fronts.army_front(world, self.country, {"front": self.enemy, "front_edges": edges})
                if not front or sum(map(len, front.values())) != len(edges):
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
        if army is None:
            self.cancel()
            map_screen.show_feedback("That army order is no longer available.")
            return
        if self.kind != "front":
            self.cancel()
        if self.kind == "area":
            queries.queue_army_defense_orders(map_screen, *args)
            map_screen.invalidate_map_presentation_cache()
        else:
            give_front_orders(map_screen, self.army_id)
        if self.workspace is not map_screen and hasattr(self.workspace, "refresh_ui"):
            self.workspace.refresh_ui()
        map_screen.show_feedback("Army orders updated.")

    def offensive_preview(self, front_paths):
        cached = self._offensive_preview
        if cached is None or cached[0] is not front_paths or cached[1] != self.tiles:
            arrow = front_lines.offensive_arrow(self.map_screen.world, front_paths, self.tiles)
            self._offensive_preview = front_paths, self.tiles.copy(), arrow
        return self._offensive_preview[2]

    def draw_map(self, surface):
        if self.kind == "front":
            border = self._get_border()
            contacts = border.paths.keys()
            if self.placement_paths is not None:
                available = set(self.placement_paths)
            elif self.hover_edge in contacts:
                enemy = border.enemies[self.hover_edge]
                available = {contact for contact, owner in border.enemies.items() if owner == enemy}
            else:
                available = set(contacts)
            border.draw(surface, contacts - available, OTHER_BORDER_COLOR, AVAILABLE_WIDTH)
            border.draw(surface, available, AVAILABLE_COLOR, AVAILABLE_WIDTH)
            for point, _contact in border.endpoints(available):
                self._draw_border_dot(surface, point, AVAILABLE_COLOR, 5)

            selected = self.selection & contacts
            if self.preview is not None and self.hover_edge in contacts:
                selected = self.preview & contacts
                border.draw(surface, selected, EXTENSION_COLOR, FRONT_WIDTH)
            else:
                border.draw(surface, selected, self.color, FRONT_WIDTH)
            for point, _contact in border.endpoints(selected):
                self._draw_border_dot(surface, point, c.UI_TEXT_LIGHT, 9)
            return

        color = AREA_COLOR if self.kind == "area" else self.color
        for pid in self.tiles:
            self._draw_tile(surface, pid, color)

    def _draw_border_dot(self, surface, point, color, radius):
        for offset in self._offsets():
            position = queries.world_to_screen(point, self.map_screen, offset)
            pygame.draw.circle(surface, front_lines.OUTLINE_COLOR, position, radius + 2)
            pygame.draw.circle(surface, color, position, radius)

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
