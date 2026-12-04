"""The border between two neighbouring provinces, as lines on the map.

The id map is read once. The thin gaps between provinces are filled first, the
way the map layers fill them (refresh_map._fill_gaps), and then every pair of
side-by-side pixels in two different province colors is a point of their
shared border. Points are merged into CELL-pixel cells, so a border becomes one
point per CELL pixels of its length.

A line can be drawn along the borders of many province pairs at once, so the points are
chained into lines together, which carries a line on through the corners where
three provinces meet. The lines for a set of pairs are kept until the set
changes.

Front lines and offensive lines are drawn along these borders.
"""
import numpy as np

from ui.rendering import province_pixels, refresh_map

#: Border points within one CELL by CELL square of the map are merged.
CELL = 4
#: Two merged points further apart than this (in map pixels) start a new line,
#: as where a border is broken by the sea.
GAP = CELL * 3.5
#: How many sets of pairs keep their lines.
KEPT = 64


class BorderSegments:
    def __init__(self, id_map, province_colors, loop_map):
        self.id_map = id_map
        self.pixels = province_pixels.for_id_map(id_map)
        gap = self.pixels.slot_count
        is_gap_slot = np.ones(gap + 1, dtype=bool)
        for color in province_colors:
            slot = self.pixels.slot_for(color)
            if slot is not None:
                is_gap_slot[slot] = False
        slots = refresh_map._fill_gaps(self.pixels.slots, is_gap_slot, gap)
        self.slot_count = np.int64(gap)
        width, height = slots.shape
        self.columns = np.int64((width + CELL - 1) // CELL)
        cells = self.columns * np.int64((height + CELL - 1) // CELL)

        codes = []
        # Pixel (x, y) against its right neighbour, then against the one below.
        comparisons = [(slots[:-1, :], slots[1:, :], 1, 0),
                       (slots[:, :-1], slots[:, 1:], 0, 1)]
        if loop_map:
            comparisons.append((slots[-1:, :], slots[:1, :], 0, 0))
        for first, second, dx, dy in comparisons:
            xs, ys = np.nonzero((first != second) & (first != gap) & (second != gap))
            a = first[xs, ys].astype(np.int64)
            b = second[xs, ys].astype(np.int64)
            pair = np.minimum(a, b) * self.slot_count + np.maximum(a, b)
            cell = ((ys + dy) // CELL) * self.columns + (xs + dx) // CELL
            codes.append(pair * cells + cell)
        codes = np.unique(np.concatenate(codes))
        self.cells = cells
        #: Sorted (pair, cell) codes: one pair's cells sit side by side.
        self.codes = codes
        self.kept = {}
        self.edge_lines = {}

    def _points(self, pair):
        start = np.searchsorted(self.codes, pair * self.cells)
        end = np.searchsorted(self.codes, (pair + 1) * self.cells)
        cell = self.codes[start:end] % self.cells
        return np.stack(((cell % self.columns) * CELL + CELL / 2,
                         (cell // self.columns) * CELL + CELL / 2), axis=1).astype(float)

    def edge(self, first, second):
        """Cache one province edge for map picking and endpoint handles."""
        key = first, second
        if key not in self.edge_lines:
            a, b = self.pixels.slot_for(first), self.pixels.slot_for(second)
            self.edge_lines[key] = (_chain(self._points(min(a, b) * int(self.slot_count) + max(a, b)))
                                    if a is not None and b is not None and a != b else [])
        return self.edge_lines[key]

    def lines(self, color_pairs):
        """The lines (each an (n, 2) float array of map points) along the
        borders of these pairs of provinces, given by their id colors."""
        pairs = set()
        for first, second in color_pairs:
            a, b = self.pixels.slot_for(first), self.pixels.slot_for(second)
            if a is not None and b is not None and a != b:
                pairs.add(min(a, b) * int(self.slot_count) + max(a, b))
        key = frozenset(pairs)
        if key not in self.kept:
            if len(self.kept) >= KEPT:
                self.kept.clear()
            points = [self._points(pair) for pair in sorted(pairs)]
            self.kept[key] = _chain(np.unique(np.concatenate(points), axis=0)) if points else []
        return self.kept[key]


def _chain(points):
    """Order points into lines, each step going to the nearest point not yet used."""
    lines = []
    left = list(range(len(points)))
    while left:
        # Start from the point furthest from the rest's middle, an end of the line.
        rest = points[left]
        middle = rest.mean(axis=0)
        first = left[int(np.argmax(((rest - middle) ** 2).sum(axis=1)))]
        left.remove(first)
        line = [first]
        while left:
            rest = points[left]
            distances = ((rest - points[line[-1]]) ** 2).sum(axis=1)
            nearest = int(np.argmin(distances))
            if distances[nearest] > GAP * GAP:
                break
            line.append(left.pop(nearest))
        lines.append(points[line])
    return lines


_CACHED = None


def for_map(map_screen):
    """The BorderSegments of the map's id map, built on first use."""
    global _CACHED
    if _CACHED is None or _CACHED.id_map is not map_screen.id_map:
        _CACHED = BorderSegments(map_screen.id_map, map_screen.world.map_data, map_screen.world.loop_map)
    return _CACHED
