"""The map canvas. Each frame samples the visible part of the province lookup
and colors it from a per-province color table, so a redraw costs the same at
any zoom and an edit only rebuilds the small table. Units, buildings and
cities are drawn over it as canvas items.
"""

import os
import tkinter as tk
from math import ceil, floor

import numpy as np
from PIL import Image, ImageDraw, ImageTk

import data.constants as c
from data import queries
from data.queries.geometry import get_capital_states, get_victory_points, star_points
from map_editor.world import TERRAIN_COLORS, country_image, is_water
from ui.rendering import symbol_loader
from ui.rendering.factory_map import FACTORY_COLOR_CAP, factory_fill_color
from ui.rendering.map_utils import core_color, state_color

BACKGROUND_COLOR = (36, 38, 46)
NO_PROVINCE_COLOR = (20, 20, 24)
GROUP_BORDER_COLOR = (16, 16, 16)
STATE_BORDER_COLOR = (54, 58, 64)
STATES_VIEW_BORDER_COLOR = (200, 211, 222)
SHAPE_SEAM_COLOR = (175, 185, 202)
JUNCTION_COLOR = (255, 96, 80)
SELECTED_COLOR = (255, 255, 255)
UNSET_LAND_COLOR = (92, 92, 92)
# Water in every view but Terrain: much brighter than the game's, so the editor
# shows coasts and sea states clearly.
EDITOR_WATER_COLOR = (96, 156, 230)
# Detailed views show province borders from this zoom.
PROVINCE_BORDER_ZOOM = 2.0
# Unit badges and building icons appear from this zoom.
OVERLAY_ZOOM = 1.0
MIN_ZOOM, MAX_ZOOM = 0.1, 16.0
# A right press that moves less than this many screen pixels is a click, not a pan.
CLICK_SLOP = 4
BUILDING_ICONS_DIR = "assets/buildings"
# The factory kinds of world.state_statistics the Buildings overlay can count, all by default.
FACTORY_KINDS = ("civilian", "military", "dockyards")
FACTORY_COLORS = np.array([factory_fill_color(count) for count in range(FACTORY_COLOR_CAP + 1)],
                          dtype=np.uint8)

class MapView(tk.Canvas):
    def __init__(self, master, world, *, scale, on_press, on_drag, on_release, on_hover, on_right_click):
        super().__init__(master, background="#24262e", highlightthickness=0)
        self.world = world
        self.scale = scale
        self.on_press, self.on_drag, self.on_release, self.on_hover = on_press, on_drag, on_release, on_hover
        self.on_right_click = on_right_click
        self.mode = "Political"
        self.overlays = set()
        # The state_statistics factory kinds the Buildings overlay counts.
        self.factory_kinds = FACTORY_KINDS
        self.show_cities = False
        self.show_city_names = False
        self.show_cores = False
        self.selected = 0
        self.brush_outline = None
        self.show_seams = False
        self.cut_line = None
        self.zoom = None
        self.origin_x = self.origin_y = 0.0
        self._pan_start = None
        self._right_press = None
        self._render_pending = False
        self._photo = None
        self._icons = {}
        self._unit_badges = {}
        self._unit_sprites = {}
        self._image_item = self.create_image(0, 0, anchor="nw")
        self.refresh_colors()

        self.bind("<Configure>", self._on_configure)
        self.bind("<ButtonPress-1>", lambda e: self._left(e, self.on_press))
        self.bind("<B1-Motion>", lambda e: self._left(e, self.on_drag))
        self.bind("<ButtonRelease-1>", lambda e: self._left(e, self.on_release))
        for button in (2, 3):
            self.bind(f"<ButtonPress-{button}>", self._pan_begin)
            self.bind(f"<B{button}-Motion>", self._pan_move)
        self.bind("<ButtonPress-3>", self._right_begin, add="+")
        self.bind("<ButtonRelease-3>", self._right_end)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self.delete("brush"))
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self.zoom_at(e.x, e.y, 1.25))
        self.bind("<Button-5>", lambda e: self.zoom_at(e.x, e.y, 1 / 1.25))

    # --- Coordinates ------------------------------------------------------

    def map_pixel(self, x, y):
        """The map pixel under a canvas point, wrapped east to west."""
        map_x = int((self.origin_x + x / self.zoom) // 1)
        map_y = int((self.origin_y + y / self.zoom) // 1)
        if self.world.loops:
            map_x %= self.world.width
        return map_x, map_y

    def raw_map_pixel(self, x, y):
        """Unwrapped map pixel under a canvas point, used for drag lines."""
        return int((self.origin_x + x / self.zoom) // 1), int((self.origin_y + y / self.zoom) // 1)

    def canvas_point(self, map_x, map_y):
        """Canvas coordinates for an unwrapped map pixel center."""
        return (map_x + 0.5 - self.origin_x) * self.zoom, (map_y + 0.5 - self.origin_y) * self.zoom

    def set_cut_line(self, start, end):
        self.cut_line = (start, end)
        self._draw_cut_line()

    def clear_cut_line(self):
        self.cut_line = None
        self.delete("cut_line")

    def _draw_cut_line(self):
        self.delete("cut_line")
        if self.cut_line and self.zoom:
            (x0, y0), (x1, y1) = self.cut_line
            cx0, cy0 = self.canvas_point(x0, y0)
            cx1, cy1 = self.canvas_point(x1, y1)
            self.create_line(cx0, cy0, cx1, cy1, fill="black", width=3, tags="cut_line")
            self.create_line(cx0, cy0, cx1, cy1, fill="white", width=1.5, dash=(4, 4), tags="cut_line")

    def province_at(self, x, y):
        """The province index under a canvas point, 0 for none."""
        if self.zoom is None:
            return 0
        map_x, map_y = self.map_pixel(x, y)
        if 0 <= map_x < self.world.width and 0 <= map_y < self.world.height:
            return int(self.world.areas[map_y, map_x])
        return 0

    def zoom_at(self, x, y, factor):
        if self.zoom is None:
            return
        map_x, map_y = self.origin_x + x / self.zoom, self.origin_y + y / self.zoom
        self.zoom = min(MAX_ZOOM, max(MIN_ZOOM, self.zoom * factor))
        self.origin_x, self.origin_y = map_x - x / self.zoom, map_y - y / self.zoom
        self.request_render()

    def pan_by(self, dx, dy):
        self.origin_x += dx / self.zoom
        self.origin_y += dy / self.zoom
        self.request_render()

    # --- Events -----------------------------------------------------------

    def _left(self, event, callback):
        callback(self.province_at(event.x, event.y), event)

    def _pan_begin(self, event):
        self._pan_start = (event.x, event.y)

    def _pan_move(self, event):
        if self._pan_start:
            last_x, last_y = self._pan_start
            self._pan_start = (event.x, event.y)
            self.pan_by(last_x - event.x, last_y - event.y)

    def _right_begin(self, event):
        self._right_press = (event.x, event.y)

    def _right_end(self, event):
        """A right click that did not pan picks the province under it."""
        if self._right_press is None:
            return
        x, y = self._right_press
        self._right_press = None
        if max(abs(event.x - x), abs(event.y - y)) < CLICK_SLOP * self.scale:
            self.on_right_click(self.province_at(event.x, event.y))

    def _on_motion(self, event):
        self._draw_brush(event.x, event.y)
        self.on_hover(self.province_at(event.x, event.y))

    def _on_wheel(self, event):
        self.zoom_at(event.x, event.y, 1.25 if event.delta > 0 else 1 / 1.25)

    def _on_configure(self, event):
        if self.zoom is None and event.width > 1:
            # Start with the whole map width in view.
            self.zoom = event.width / self.world.width
            self.origin_y = -(event.height / self.zoom - self.world.height) / 2
        self.request_render()

    def _draw_brush(self, x, y):
        """The drawing tools show their brush size around the cursor."""
        self.delete("brush")
        if self.brush_outline is not None and self.zoom:
            if self.brush_outline == 0:
                if self.zoom >= 3:
                    map_x, map_y = self.raw_map_pixel(x, y)
                    left = (map_x - self.origin_x) * self.zoom
                    top = (map_y - self.origin_y) * self.zoom
                    self.create_rectangle(left, top, left + self.zoom, top + self.zoom,
                                          outline="white", tags="brush")
                else:
                    self.create_rectangle(x - 1.5, y - 1.5, x + 1.5, y + 1.5,
                                          outline="white", tags="brush")
            else:
                radius = self.brush_outline * self.zoom
                self.create_oval(x - radius, y - radius, x + radius, y + radius,
                                 outline="white", dash=(3, 3), tags="brush")

    # --- Colors -----------------------------------------------------------

    @property
    def display_mode(self):
        return "Cores" if self.show_cores else self.mode

    def refresh_colors(self):
        """Rebuild the per-province color table and border groups for the mode."""
        world = self.world
        mode = self.display_mode
        if mode == "Cores":
            self._core_nation_colors = queries.nation_colors_from(world.nations)
        colors = np.zeros((world.next_index, 3), dtype=np.uint8)
        groups = np.zeros(world.next_index, dtype=np.int32)
        states = np.zeros_like(groups)
        water = np.zeros(world.next_index, dtype=bool)
        factories = np.zeros(world.next_index, dtype=np.uint8)
        state_stats = world.state_statistics()
        colors[0] = NO_PROVINCE_COLOR
        group_ids = {}
        state_ids = {}
        for i, province in world.provinces.items():
            color, group = self._province_color(province)
            colors[i] = color
            groups[i] = group_ids.setdefault(group, len(group_ids) + 1)
            state = province.get("state")
            water[i] = is_water(province)
            if state and (mode == "States" or not water[i]):
                states[i] = state_ids.setdefault(state, len(state_ids) + 1)
            if not water[i] and state in state_stats:
                factories[i] = min(sum(state_stats[state][kind] for kind in self.factory_kinds), FACTORY_COLOR_CAP)
        self._colors, self._groups, self._states, self._water = colors, groups, states, water
        self._factories = factories
        self._overlay_index = np.array(list(world.provinces), dtype=np.int64)
        self._overlay_centers = np.array([p["center"] for p in world.provinces.values()], dtype=float).reshape(-1, 2)
        self.request_render()

    def _nation_color(self, country):
        return queries.effective_nation_color(country, self.world.nations, UNSET_LAND_COLOR)

    def _province_color(self, province):
        owner = province["owner"]
        mode = self.display_mode
        if mode == "Terrain":
            return TERRAIN_COLORS.get(province["terrain"], UNSET_LAND_COLOR), province["terrain"]
        state = province.get("state")
        if is_water(province):
            if mode == "Political":
                return EDITOR_WATER_COLOR, owner
            if mode == "States" and state:
                return state_color(EDITOR_WATER_COLOR, state), (owner, state)
            return EDITOR_WATER_COLOR, "water"
        if mode == "Political":
            return self._nation_color(owner), owner
        if mode == "Cores":
            group, color = core_color(province["cores"], self._core_nation_colors, UNSET_LAND_COLOR)
            return color, group
        if not state:
            return UNSET_LAND_COLOR, ""
        return state_color(self._nation_color(owner), state), (owner, state)

    # --- Rendering ----------------------------------------------------------

    def request_render(self):
        if not self._render_pending:
            self._render_pending = True
            self.after_idle(self._render)

    def _render(self):
        self._render_pending = False
        width, height = self.winfo_width(), self.winfo_height()
        if self.zoom is None or width < 2 or height < 2:
            return
        world = self.world
        rows = np.floor(self.origin_y + (np.arange(height) + 0.5) / self.zoom).astype(np.int64)
        cols = np.floor(self.origin_x + (np.arange(width) + 0.5) / self.zoom).astype(np.int64)
        row_inside = (rows >= 0) & (rows < world.height)
        if world.loops:
            cols %= world.width
            col_inside = np.ones(width, dtype=bool)
        else:
            col_inside = (cols >= 0) & (cols < world.width)
        labels = world.areas[np.clip(rows, 0, world.height - 1)[:, None],
                             np.clip(cols, 0, world.width - 1)[None, :]]
        rgb = self._colors[labels]
        if "Buildings" in self.overlays:
            land_states = (self._states != 0) & ~self._water
            highlighted = land_states[labels]
            rgb[highlighted] = FACTORY_COLORS[self._factories[labels[highlighted]]]

        mode = self.display_mode
        if self.brush_outline is None and mode in ("Terrain", "States") and self.zoom >= PROVINCE_BORDER_ZOOM:
            darken = _edges(labels)
            rgb[darken] = (rgb[darken] * 0.6).astype(np.uint8)
        if mode in ("Political", "Cores"):
            rgb[_edges(self._states[labels])] = STATE_BORDER_COLOR
        rgb[_edges(self._groups[labels])] = GROUP_BORDER_COLOR
        if mode == "States":
            rgb[_state_edges(self._states[labels])] = STATES_VIEW_BORDER_COLOR
        if self.show_seams:
            rgb[_edges(labels)] = SHAPE_SEAM_COLOR
        if self.selected:
            rgb[_edges(labels == self.selected)] = SELECTED_COLOR
        if self.show_seams and self.zoom >= 1:
            # At this zoom the viewport samples every map pixel, including across the seam.
            junctions = _water_junctions(labels, self._water)
            for y, x in zip(*np.nonzero(junctions)):
                rgb[max(0, y - 2):y + 4, max(0, x - 2):x + 4] = JUNCTION_COLOR
        rgb[~(row_inside[:, None] & col_inside[None, :])] = BACKGROUND_COLOR

        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.itemconfigure(self._image_item, image=self._photo)
        self._draw_overlays(width, height)
        self._draw_cut_line()

    def _draw_overlays(self, width, height):
        self.delete("overlay")
        overlays = self.overlays if self.zoom >= OVERLAY_ZOOM else ()
        if not (overlays or self.show_cities) or not len(self._overlay_index):
            return
        world = self.world
        offset_x = self._overlay_centers[:, 0] - self.origin_x
        if world.loops:
            offset_x %= world.width
        screen_x = offset_x * self.zoom
        screen_y = (self._overlay_centers[:, 1] - self.origin_y) * self.zoom
        margin = 60 * self.scale
        visible_y = (screen_y > -margin) & (screen_y < height + margin)
        world_width = world.width * self.zoom
        copies = range(floor(-margin / world_width), ceil((width + margin) / world_width)) if world.loops else (0,)
        font = ("Segoe UI", 8, "bold")
        gap = 9 * self.scale
        capitals = get_capital_states(world.nations)
        for copy in copies:
            positions_x = screen_x + copy * world_width
            visible = visible_y & (positions_x > -margin) & (positions_x < width + margin)
            for index, x, y in zip(self._overlay_index[visible], positions_x[visible], screen_y[visible]):
                province = world.provinces.get(int(index))
                if province is None:
                    continue
                # Keep unit badges above building icons when both are shown.
                above = y
                if "Buildings" in overlays and province["buildings"]:
                    half = self._draw_building_stack(province["buildings"], x, y)
                    if half:
                        above = y - half - gap
                if "Units" in overlays and province["units"]:
                    self._draw_unit_badge(province, x, above, font, anchored_bottom=above < y)
                if self.show_cities and get_victory_points(province):
                    self._draw_city(province, x, y, font, capitals.get(province["state"]))

    def _draw_building_stack(self, buildings, x, y):
        """Draw non-factory building icons and return half the tallest height."""
        half = 0
        for name in buildings:
            if name in c.FACTORY_BUILDINGS:
                continue
            icon = self._icon(_building_icon(name))
            if icon is not None:
                self.create_image(x, y, image=icon, tags="overlay")
                half = max(half, icon.height() / 2)
        return half

    def _draw_unit_badge(self, province, x, y, font, *, anchored_bottom=False):
        """Show each (owner, unit type) row in the stack with its flag, unit sprite, and count."""
        counts = {}
        for unit in province["units"]:
            key = (unit.get("owner"), unit.get("type", ""))
            counts[key] = counts.get(key, 0) + 1

        row_h = max(14, round(15 * self.scale))
        row_gap = max(2, round(2 * self.scale))
        flag_w = max(12, round(15 * self.scale))
        flag_gap = max(2, round(2 * self.scale))
        box_w = max(36, round(40 * self.scale))
        total_w = flag_w + flag_gap + box_w
        total_h = len(counts) * row_h + max(0, len(counts) - 1) * row_gap
        row_y = (y - total_h + row_h / 2) if anchored_bottom else (y - (total_h - row_h) / 2)
        count_x = x - total_w / 2 + flag_w + flag_gap + box_w - max(6, round(7 * self.scale))

        for (owner, unit_type), count in counts.items():
            badge = self._unit_badge_image(owner, unit_type, row_h, flag_w, flag_gap, box_w)
            self.create_image(x, row_y, image=badge, tags="overlay")
            self.create_text(count_x, row_y, text=str(count), fill="#dcdcdc", font=font, tags="overlay")
            row_y += row_h + row_gap

    def _unit_sprite(self, unit_type, color, max_w, max_h):
        """Colorized classic sprite for `unit_type`, resized to fit inside (max_w, max_h)."""
        key = (unit_type, tuple(color), max_w, max_h)
        if key not in self._unit_sprites:
            path = symbol_loader.classic_symbol_path(unit_type)
            sprite = None
            if path and os.path.isfile(path):
                picture = Image.open(path).convert("RGBA")
                arr = np.array(picture, dtype=np.float32)
                max_gb = np.maximum(arr[:, :, 1], arr[:, :, 2])
                redness = np.clip((arr[:, :, 0] - max_gb) / (arr[:, :, 0] + 1e-5), 0, 1)[:, :, np.newaxis]
                colorized = (arr[:, :, 0:1] / 255.0) * np.array(color, dtype=np.float32)
                arr[:, :, :3] = arr[:, :, :3] * (1.0 - redness) + colorized * redness
                picture = Image.fromarray(arr.astype(np.uint8), "RGBA")
                scale = min(max_w / picture.width, max_h / picture.height)
                size = (max(1, round(picture.width * scale)), max(1, round(picture.height * scale)))
                sprite = picture.resize(size, Image.LANCZOS)
            self._unit_sprites[key] = sprite
        return self._unit_sprites[key]

    def _unit_badge_image(self, owner, unit_type, row_h, flag_w, flag_gap, box_w):
        """Cached (flag + unit box) image for one (owner, unit_type) stack row."""
        color = tuple(self._nation_color(owner))
        record = self.world.nations.get(owner)
        flag_data = record.get("flag_data") if record else None
        key = (owner, unit_type, color, flag_data, row_h, flag_w, box_w)
        cached = self._unit_badges.get(key)
        if cached is not None:
            return cached

        flag_h = max(8, round(flag_w * 2 / 3))
        total_w = flag_w + flag_gap + box_w
        canvas = Image.new("RGBA", (total_w, row_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)

        flag = country_image(record, owner, "flag_data").resize((flag_w, flag_h), Image.LANCZOS)
        flag_y = (row_h - flag_h) // 2
        canvas.paste(flag, (0, flag_y), flag)
        draw.rectangle((0, flag_y, flag_w - 1, flag_y + flag_h - 1), outline=(15, 15, 15, 255))

        box_x = flag_w + flag_gap
        draw.rectangle((box_x, 0, box_x + box_w - 1, row_h - 1), fill=(30, 30, 30, 255), outline=(*color, 255))

        sprite_slot_w = max(8, box_w - max(14, round(15 * self.scale)))
        sprite_slot_h = max(6, row_h - 4)
        sprite = self._unit_sprite(unit_type, color, sprite_slot_w, sprite_slot_h)
        if sprite is not None:
            sx = box_x + 2 + (sprite_slot_w - sprite.width) // 2
            sy = (row_h - sprite.height) // 2
            canvas.paste(sprite, (sx, sy), sprite)

        if len(self._unit_badges) >= 2000:
            self._unit_badges.clear()
        photo = ImageTk.PhotoImage(canvas)
        self._unit_badges[key] = photo
        return photo

    def _draw_city(self, province, x, y, font, capital_of):
        """A city dot, or a star for a country's capital, with a name and victory points while editing cities.
        capital_of: the countries that name this state as their capital; the star is
        yellow while one of them holds it."""
        half = 2 * self.scale
        if capital_of:
            points = star_points(x, y, half * 2.5)
            fill = "#ffd228" if province["owner"] in capital_of else "white"
            self.create_polygon(*(value for point in points for value in point), fill=fill, outline="black",
                                tags="overlay")
            half *= 2.5
        else:
            self.create_oval(x - half, y - half, x + half, y + half, fill="white", outline="black",
                             tags="overlay")
        if not self.show_city_names:
            return
        text = f"{province['state']} ({get_victory_points(province)})"
        for dx, dy, color in ((1, 1, "black"), (0, 0, "white")):
            self.create_text(x + dx, y + half + 2 + dy, text=text, anchor="n", fill=color, font=font,
                             tags="overlay")

    def _icon(self, path):
        if path not in self._icons:
            image = None
            if os.path.isfile(path):
                picture = Image.open(path).convert("RGBA")
                factor = max(1, round(self.scale))
                picture = picture.resize((picture.width * factor, picture.height * factor), Image.NEAREST)
                image = ImageTk.PhotoImage(picture)
            self._icons[path] = image
        return self._icons[path]


def _building_icon(name):
    return os.path.join(BUILDING_ICONS_DIR, f"{name}.png")


def _edges(values):
    """Pixels whose right or lower neighbor has a different value."""
    edges = np.zeros(values.shape, dtype=bool)
    edges[:, :-1] |= values[:, 1:] != values[:, :-1]
    edges[:-1, :] |= values[1:, :] != values[:-1, :]
    return edges


def _water_junctions(labels, water):
    """Four distinct province IDs sharing a corner, with at least one water tile."""
    top_left, top_right = labels[:-1, :-1], labels[:-1, 1:]
    bottom_left, bottom_right = labels[1:, :-1], labels[1:, 1:]
    four = ((top_left != top_right) & (top_left != bottom_left) & (top_left != bottom_right)
            & (top_right != bottom_left) & (top_right != bottom_right) & (bottom_left != bottom_right))
    occupied = (top_left != 0) & (top_right != 0) & (bottom_left != 0) & (bottom_right != 0)
    touches_water = water[top_left] | water[top_right] | water[bottom_left] | water[bottom_right]
    return four & occupied & touches_water


def _state_edges(states):
    """Four-pixel outlines along borders shared by named states."""
    named = states != 0
    across = (states[:, :-1] != states[:, 1:]) & named[:, :-1] & named[:, 1:]
    down = (states[:-1, :] != states[1:, :]) & named[:-1, :] & named[1:, :]
    edges = np.zeros(states.shape, dtype=bool)
    edges[:, :-1] |= across
    edges[:, 1:] |= across
    edges[:-1, :] |= down
    edges[1:, :] |= down
    thick = edges.copy()
    thick[:, :-1] |= edges[:, 1:]
    thick[:, 1:] |= edges[:, :-1]
    thick[:-1, :] |= edges[1:, :]
    thick[1:, :] |= edges[:-1, :]
    return thick & named
