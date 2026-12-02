"""Validate a replacement province image and rebuild changed geometry."""

from pathlib import Path

import numpy as np
import pygame

import data.constants as c
from data import queries
from ui.rendering.province_pixels import packed_id_colors


def _pack(color):
    red, green, blue = color
    return (int(red) << 16) | (int(green) << 8) | int(blue)


def _neighbors(grid, gap, loop):
    """Return touching color pairs, including the map's one-pixel black seams."""
    pairs = set()

    def collect(left, right, mask):
        mask = mask & (left != right) & (left != gap) & (right != gap)
        low = np.minimum(left[mask], right[mask]).astype(np.uint64)
        high = np.maximum(left[mask], right[mask]).astype(np.uint64)
        pairs.update((int(pair >> 24), int(pair & 0xFFFFFF))
                     for pair in np.unique((low << 24) | high))

    for view in (grid, grid.T):
        collect(view[:-1], view[1:], True)
        collect(view[:-2], view[2:], view[1:-1] == gap)
    if loop:
        collect(grid[-1], grid[0], True)
        collect(grid[-2], grid[0], grid[-1] == gap)
        collect(grid[-1], grid[1], grid[0] == gap)
    return pairs


def imported_geometry(context, filename):
    """Keep stable province colors and IDs while moving their boundaries."""
    if Path(filename).suffix.lower() != ".png":
        raise ValueError("Select a PNG province image.")
    image = pygame.image.load(filename).convert()
    if image.get_size() != context.id_map.get_size() or min(image.get_size()) < 2:
        raise ValueError("The province image must use the current map dimensions.")

    old_pixels = packed_id_colors(context.id_map)
    new_pixels = packed_id_colors(image)
    provinces = queries.build_map_data_save(context)
    by_color = {_pack(province["map_color"]): province for province in provinces.values()}
    shown = set(map(int, np.unique(new_pixels)))
    expected = set(by_color)
    unknown = shown - expected - {0}
    missing = expected - shown
    if missing or unknown:
        raise ValueError(f"Keep every existing province color. Found {len(missing)} missing and {len(unknown)} new colors.")

    changed = old_pixels != new_pixels
    if not changed.any():
        return provinces, image
    affected = np.union1d(old_pixels[changed], new_pixels[changed])
    affected = affected[np.isin(affected, list(by_color))]
    matches = np.isin(new_pixels, affected)
    xs, ys = np.nonzero(matches)
    indices = np.searchsorted(affected, new_pixels[xs, ys])
    counts = np.bincount(indices, minlength=len(affected))
    total_x = np.bincount(indices, weights=xs, minlength=len(affected))
    total_y = np.bincount(indices, weights=ys, minlength=len(affected))
    for index, color in enumerate(affected):
        if counts[index]:
            by_color[int(color)]["center"] = [int(total_x[index] / counts[index]),
                                               int(total_y[index] / counts[index])]

    # Retain manually configured connections that the old image did not supply.
    gap = -1 if 0 in expected else 0
    old_edges = _neighbors(old_pixels, gap, context.world.loop_map)
    new_edges = _neighbors(new_pixels, gap, context.world.loop_map)
    changed_edges = (old_edges ^ new_edges)
    updated_provinces = set()
    for edge in changed_edges:
        if not all(color in by_color for color in edge):
            continue
        first, second = (by_color[color] for color in edge)
        for province, neighbor in ((first, second), (second, first)):
            neighbors = set(province.get("neighbors", []))
            if edge in new_edges:
                neighbors.add(neighbor["id"])
            else:
                neighbors.discard(neighbor["id"])
            province["neighbors"] = sorted(neighbors)
            updated_provinces.add(province["json_key"])

    ocean_ids = {province["id"] for province in provinces.values() if province["terrain"] in c.OCEAN_TERRAINS}
    for key in updated_provinces:
        province = provinces[key]
        if province["terrain"] not in c.WATER_TERRAINS:
            province["is_coastal"] = bool(ocean_ids.intersection(province["neighbors"]))
    return provinces, image
