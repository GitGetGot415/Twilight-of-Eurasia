"""Trace shared province borders along the edges of the map's id pixels."""

from collections import defaultdict

import numpy as np

from ui.rendering import province_pixels, refresh_map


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
        width, height = slots.shape
        self.stride = width + 1
        # Store the pair, its grid vertex, and the segment direction in sorted order.
        self.segment_count = 2 * self.stride * (height + 1)
        comparisons = [(slots[:-1, :], slots[1:, :], 1, 0, 1),
                       (slots[:, :-1], slots[:, 1:], 0, 1, 0)]
        if loop_map:
            comparisons.append((slots[-1:, :], slots[:1, :], 0, 0, 1))
        codes = []
        for first, second, dx, dy, vertical in comparisons:
            xs, ys = np.nonzero((first != second) & (first != gap) & (second != gap))
            a = first[xs, ys].astype(np.int64)
            b = second[xs, ys].astype(np.int64)
            pair = np.minimum(a, b) * gap + np.maximum(a, b)
            vertex = (ys + dy) * self.stride + xs + dx
            codes.append(pair * self.segment_count + 2 * vertex + vertical)
        self.codes = np.sort(np.concatenate(codes))
        self.edge_lines = {}

    def _pair(self, first, second):
        a, b = self.pixels.slot_for(first), self.pixels.slot_for(second)
        if a is not None and b is not None and a != b:
            return min(a, b) * self.pixels.slot_count + max(a, b)
        return None

    def _lines_for_pair(self, pair):
        if pair not in self.edge_lines:
            start = self.codes.searchsorted(pair * self.segment_count)
            end = self.codes.searchsorted((pair + 1) * self.segment_count)
            segments = self.codes[start:end] % self.segment_count
            neighbors = defaultdict(list)
            for segment in segments.tolist():
                first = segment // 2
                second = first + (self.stride if segment % 2 else 1)
                neighbors[first].append(second)
                neighbors[second].append(first)
            self.edge_lines[pair] = _trace(neighbors, self.stride)
        return self.edge_lines[pair]

    def edge(self, first, second):
        """Return the separate paths along one province pair's shared border."""
        pair = self._pair(first, second)
        return self._lines_for_pair(pair) if pair is not None else ()

    def lines(self, color_pairs):
        pairs = {self._pair(first, second) for first, second in color_pairs}
        pairs.discard(None)
        return [line for pair in sorted(pairs) for line in self._lines_for_pair(pair)]


def _trace(neighbors, stride):
    """Follow exact joins and keep only the corners of each run of pixels."""
    used = set()
    lines = []

    def follow(start, first):
        corners = [start]
        previous, point = start, first
        while (previous, point) not in used:
            used.update(((previous, point), (point, previous)))
            adjacent = neighbors[point]
            if point == start or len(adjacent) != 2:
                break
            next_point = adjacent[1] if adjacent[0] == previous else adjacent[0]
            if next_point - point != point - previous:
                corners.append(point)
            previous, point = point, next_point
        if point != corners[-1]:
            corners.append(point)
        if len(corners) > 1:
            lines.append(np.array([(vertex % stride, vertex // stride) for vertex in corners]))

    for point, adjacent in neighbors.items():
        if len(adjacent) != 2:
            for next_point in adjacent:
                if (point, next_point) not in used:
                    follow(point, next_point)
    # A closed ring can have two neighbors at every vertex.
    for point, adjacent in neighbors.items():
        for next_point in adjacent:
            if (point, next_point) not in used:
                follow(point, next_point)
    return lines


_CACHED = None


def for_map(map_screen):
    """Return the lazily traced borders for this id map."""
    global _CACHED
    if _CACHED is None or _CACHED.id_map is not map_screen.id_map:
        _CACHED = BorderSegments(map_screen.id_map, map_screen.world.map_data, map_screen.world.loop_map)
    return _CACHED
