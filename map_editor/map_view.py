"""The map canvas. Each frame samples the visible part of the province lookup
and colors it from a per-province color table, so a redraw costs the same at
any zoom and an edit only rebuilds the small table.
"""

import tkinter as tk
import zlib

import numpy as np
from PIL import Image, ImageTk

from map_editor.world import TERRAIN_COLORS, is_water

MAP_MODES = ("Political", "Terrain", "Cores", "States")
BACKGROUND_COLOR = (36, 38, 46)
NO_PROVINCE_COLOR = (20, 20, 24)
GROUP_BORDER_COLOR = (16, 16, 16)
SELECTED_COLOR = (255, 255, 255)
UNSET_LAND_COLOR = (92, 92, 92)
WATER_COLOR = (44, 66, 104)
# Province borders appear from this zoom (screen pixels per map pixel).
PROVINCE_BORDER_ZOOM = 2.0
MIN_ZOOM, MAX_ZOOM = 0.1, 16.0


class MapView(tk.Canvas):
    def __init__(self, master, world, *, on_press, on_drag, on_release, on_hover):
        super().__init__(master, background="#24262e", highlightthickness=0)
        self.world = world
        self.labels = _without_line_pixels(world.labels)
        self.on_press, self.on_drag, self.on_release, self.on_hover = on_press, on_drag, on_release, on_hover
        self.mode = "Political"
        self.focus_country = None
        self.selected = 0
        self.zoom = None
        self.origin_x = self.origin_y = 0.0
        self._pan_start = None
        self._render_pending = False
        self._photo = None
        self._image_item = self.create_image(0, 0, anchor="nw")
        self.refresh_colors()

        self.bind("<Configure>", self._on_configure)
        self.bind("<ButtonPress-1>", lambda e: self._left(e, self.on_press))
        self.bind("<B1-Motion>", lambda e: self._left(e, self.on_drag))
        self.bind("<ButtonRelease-1>", lambda e: self._left(e, self.on_release))
        for button in (2, 3):
            self.bind(f"<ButtonPress-{button}>", self._pan_begin)
            self.bind(f"<B{button}-Motion>", self._pan_move)
        self.bind("<Motion>", lambda e: self.on_hover(self.province_at(e.x, e.y)))
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self.zoom_at(e.x, e.y, 1.25))
        self.bind("<Button-5>", lambda e: self.zoom_at(e.x, e.y, 1 / 1.25))

    # --- Coordinates ------------------------------------------------------

    @property
    def loops(self):
        return bool(self.world.meta.get("loop_map", True))

    def map_point(self, x, y):
        return self.origin_x + x / self.zoom, self.origin_y + y / self.zoom

    def province_at(self, x, y):
        """The province index under a canvas point, 0 for none."""
        if self.zoom is None:
            return 0
        map_x, map_y = (int(v // 1) for v in self.map_point(x, y))
        if self.loops:
            map_x %= self.world.width
        if 0 <= map_x < self.world.width and 0 <= map_y < self.world.height:
            return int(self.labels[map_y, map_x])
        return 0

    def zoom_at(self, x, y, factor):
        if self.zoom is None:
            return
        map_x, map_y = self.map_point(x, y)
        self.zoom = min(MAX_ZOOM, max(MIN_ZOOM, self.zoom * factor))
        self.origin_x, self.origin_y = map_x - x / self.zoom, map_y - y / self.zoom
        self.request_render()

    def center_on(self, index):
        ys, xs = np.nonzero(self.labels == index)
        if not len(xs):
            return
        self.origin_x = xs.mean() - self.winfo_width() / 2 / self.zoom
        self.origin_y = ys.mean() - self.winfo_height() / 2 / self.zoom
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

    def _on_wheel(self, event):
        self.zoom_at(event.x, event.y, 1.25 if event.delta > 0 else 1 / 1.25)

    def _on_configure(self, event):
        if self.zoom is None and event.width > 1:
            # Start with the whole map width in view.
            self.zoom = event.width / self.world.width
            self.origin_y = -(event.height / self.zoom - self.world.height) / 2
        self.request_render()

    # --- Colors -----------------------------------------------------------

    def refresh_colors(self):
        """Rebuild the per-province color table and border groups for the mode."""
        world = self.world
        count = len(world.provinces)
        colors = np.zeros((count, 3), dtype=np.uint8)
        groups = np.zeros(count, dtype=np.int32)
        colors[0] = NO_PROVINCE_COLOR
        group_ids = {}
        for i, province in enumerate(world.provinces[1:], start=1):
            color, group = self._province_color(province)
            colors[i] = color
            groups[i] = group_ids.setdefault(group, len(group_ids) + 1)
        self._colors, self._groups = colors, groups
        self.request_render()

    def _nation_color(self, country):
        record = self.world.nations.get(country)
        return tuple(record["color"]) if record and "color" in record else UNSET_LAND_COLOR

    def _province_color(self, province):
        owner = province["owner"]
        if self.mode == "Terrain":
            return TERRAIN_COLORS.get(province["terrain"], UNSET_LAND_COLOR), province["terrain"]
        if self.mode == "Political":
            return self._nation_color(owner), owner
        if is_water(province):
            return WATER_COLOR, "water"
        if self.mode == "Cores":
            if self.focus_country not in province["cores"]:
                return UNSET_LAND_COLOR, owner
            color = self._nation_color(self.focus_country)
            if owner != self.focus_country:
                # A core held by someone else is drawn half-strength.
                color = tuple((channel + unset) // 2 for channel, unset in zip(color, UNSET_LAND_COLOR))
            return color, owner
        state = province.get("state")
        if not state:
            return UNSET_LAND_COLOR, ""
        crc = zlib.crc32(state.encode("utf-8"))
        return (64 + crc % 160, 64 + (crc >> 8) % 160, 64 + (crc >> 16) % 160), "state:" + state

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
        if self.loops:
            cols %= world.width
            col_inside = np.ones(width, dtype=bool)
        else:
            col_inside = (cols >= 0) & (cols < world.width)
        labels = self.labels[np.clip(rows, 0, world.height - 1)[:, None],
                             np.clip(cols, 0, world.width - 1)[None, :]]
        rgb = self._colors[labels]

        if self.zoom >= PROVINCE_BORDER_ZOOM:
            darken = _edges(labels)
            rgb[darken] = (rgb[darken] * 0.6).astype(np.uint8)
        rgb[_edges(self._groups[labels])] = GROUP_BORDER_COLOR
        if self.selected:
            rgb[_edges(labels == self.selected)] = SELECTED_COLOR
        rgb[~(row_inside[:, None] & col_inside[None, :])] = BACKGROUND_COLOR

        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.itemconfigure(self._image_item, image=self._photo)


def _without_line_pixels(labels):
    """id_map.png separates provinces with one-pixel lines that belong to no
    province. Give each line pixel a neighboring province so the view draws its
    own borders. Wide areas without a province only lose their outer pixel."""
    filled = labels.copy()
    empty = filled == 0
    for axis, shift in ((1, 1), (1, -1), (0, 1), (0, -1)):
        shifted = np.roll(filled, shift, axis=axis)
        take = empty & (shifted != 0)
        filled[take] = shifted[take]
        empty &= ~take
    return filled


def _edges(values):
    """Pixels whose right or lower neighbor has a different value."""
    edges = np.zeros(values.shape, dtype=bool)
    edges[:, :-1] |= values[:, 1:] != values[:, :-1]
    edges[:-1, :] |= values[1:, :] != values[:-1, :]
    return edges
