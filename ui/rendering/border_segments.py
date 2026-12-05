"""Trace shared province borders along the edges of the map's id pixels."""

from collections import defaultdict

import numpy as np

from ui.rendering import province_pixels


class BorderSegments:
    def __init__(self, id_map, province_colors, loop_map):
        self.id_map = id_map
        self.pixels = province_pixels.for_id_map(id_map)
        slot_count = self.pixels.slot_count
        province_slots = np.zeros(slot_count, dtype=bool)
        for color in province_colors:
            slot = self.pixels.slot_for(color)
            if slot is not None:
                province_slots[slot] = True
        slots = self.pixels.slots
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
            xs, ys = np.nonzero((first != second) & province_slots[first] & province_slots[second])
            a = first[xs, ys].astype(np.int64)
            b = second[xs, ys].astype(np.int64)
            pair = np.minimum(a, b) * slot_count + np.maximum(a, b)
            vertex = (ys + dy) * self.stride + xs + dx
            codes.append(pair * self.segment_count + 2 * vertex + vertical)
        self.codes = np.sort(np.concatenate(codes))
        self.edge_lines = {}

    def _pair(self, first, second):
        a, b = self.pixels.slot_for(first), self.pixels.slot_for(second)
        if a is not None and b is not None and a != b:
            return min(a, b) * self.pixels.slot_count + max(a, b)
        return None

    def _segments(self, pair):
        start = self.codes.searchsorted(pair * self.segment_count)
        end = self.codes.searchsorted((pair + 1) * self.segment_count)
        return self.codes[start:end] % self.segment_count

    def _trace_segments(self, segments):
        neighbors = defaultdict(list)
        for segment in segments:
            first = segment // 2
            second = first + (self.stride if segment % 2 else 1)
            neighbors[first].append(second)
            neighbors[second].append(first)
        return _trace(neighbors, self.stride)

    def _lines_for_pair(self, pair):
        if pair not in self.edge_lines:
            self.edge_lines[pair] = self._trace_segments(self._segments(pair).tolist())
        return self.edge_lines[pair]

    def edge(self, first, second):
        """Return the separate paths along one province pair's shared border."""
        pair = self._pair(first, second)
        return self._lines_for_pair(pair) if pair is not None else ()

    def joined_lines(self, color_pairs):
        """The pairs' shared borders traced as one, so a path runs on unbroken
        from one pair's border to the next."""
        pairs = {self._pair(first, second) for first, second in color_pairs}
        pairs.discard(None)
        return self._trace_segments([segment for pair in pairs for segment in self._segments(pair).tolist()])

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
