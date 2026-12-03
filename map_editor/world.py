"""The map folder the editor works on: its files, the pixel-to-province lookup,
and undoable edits.

Every edit goes through MapFolder.apply as (container, key, value) triples, so
one undo step can cover provinces, countries and scenario fields alike.
"""

from contextlib import contextmanager
import copy
import json
import os
import shutil
import uuid

import numpy as np
from PIL import Image

import data.constants as c
from data.map.history_io import dump_save_text

# terrain.png paints each province in its terrain's color.
TERRAIN_COLORS = {
    "plains": (144, 238, 144),
    "forest": (0, 191, 0),
    "hills": (255, 255, 0),
    "mountain": (139, 69, 19),
    "desert": (255, 165, 0),
    "jungle": (0, 128, 0),
    "swamp": (255, 20, 147),
    "ocean": (0, 0, 255),
    "coastal_sea": (0, 133, 255),
    "inland_sea": (0, 194, 255),
    "lakes": (128, 255, 255),
}
LAND_OWNER = "Unclaimed"

# Pass as a value to remove the key.
DELETE = object()


def is_water(province):
    return province["terrain"] in c.WATER_TERRAINS


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class MapFolder:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.meta = _read_json(os.path.join(self.path, "meta.json"))
        self.map_data = _read_json(os.path.join(self.path, "map_data.json"))
        self.nations = self.meta["nation_data"]
        self.unit_library = _read_json(c.UNIT_DATA_PATH)
        self.building_names = list(_read_json(c.BUILDING_DATA_PATH))

        # Index 0 stands for id_map pixels that belong to no province.
        self.provinces = [None] + list(self.map_data.values())
        self.by_id = {p["id"]: p for p in self.provinces[1:]}
        self.index_of = {p["id"]: i for i, p in enumerate(self.provinces) if p}

        pixels = np.asarray(Image.open(os.path.join(self.path, "id_map.png")).convert("RGB"), dtype=np.uint32)
        keys = (pixels[..., 0] << 16) | (pixels[..., 1] << 8) | pixels[..., 2]
        colors, inverse = np.unique(keys, return_inverse=True)
        index_by_key = {(r << 16) | (g << 8) | b: i
                        for i, p in enumerate(self.provinces) if p for r, g, b in [p["map_color"]]}
        lookup = np.array([index_by_key.get(int(k), 0) for k in colors], dtype=np.uint16)
        self.labels = lookup[inverse.reshape(keys.shape)]
        self.height, self.width = self.labels.shape

        self.saved_terrain = {p["id"]: p["terrain"] for p in self.provinces[1:]}
        self.undo_stack, self.redo_stack = [], []
        self._step, self._step_depth = None, 0
        self.dirty = False

    # --- Edits -----------------------------------------------------------

    def begin_step(self):
        """Group every apply until the matching end_step into one undo step."""
        if self._step_depth == 0:
            self._step = []
        self._step_depth += 1

    def end_step(self):
        self._step_depth -= 1
        if self._step_depth == 0:
            if self._step:
                self.undo_stack.append(self._step)
                self.redo_stack.clear()
            self._step = None

    @contextmanager
    def step(self):
        self.begin_step()
        try:
            yield
        finally:
            self.end_step()

    def apply(self, changes):
        """Set each (container, key, value); returns whether anything changed."""
        with self.step():
            before = len(self._step)
            for container, key, value in changes:
                old = container.get(key, DELETE)
                if old is DELETE and value is DELETE or old is not DELETE and old == value:
                    continue
                # Values are replaced, never changed in place, so the old object
                # stays as it was and undo can put that same object back.
                value = value if value is DELETE else copy.deepcopy(value)
                self._step.append((container, key, old, value))
                _assign(container, key, value)
                self.dirty = True
            return len(self._step) > before

    def undo(self):
        return self._replay(self.undo_stack, self.redo_stack, old_index=2)

    def redo(self):
        return self._replay(self.redo_stack, self.undo_stack, old_index=3)

    def _replay(self, source, target, old_index):
        if not source:
            return False
        step = source.pop()
        for change in reversed(step) if old_index == 2 else step:
            _assign(change[0], change[1], change[old_index])
        target.append(step)
        self.dirty = True
        return True

    # --- Province edits (each returns the change triples) ---------------

    def owner_changes(self, province, country):
        if is_water(province) or country not in self.nations:
            return []
        return [(province, "owner", country)]

    def core_changes(self, province, country, add):
        if is_water(province) or country not in self.nations:
            return []
        cores = [core for core in province["cores"] if core != country]
        return [(province, "cores", cores + [country] if add else cores)]

    def state_changes(self, province, name):
        if is_water(province):
            return []
        return [(province, "state", name or DELETE)]

    def set_terrain(self, provinces, terrain):
        """Change terrain. Land that becomes water joins the water owner, water
        that becomes land is unclaimed, and coastal flags follow."""
        with self.step():
            changes = []
            for province in provinces:
                was_water = is_water(province)
                changes.append((province, "terrain", terrain))
                if terrain in c.WATER_TERRAINS:
                    changes += [(province, "owner", c.WATER_MAPPING[terrain]), (province, "cores", []),
                                (province, "state", DELETE)]
                elif was_water:
                    changes.append((province, "owner", LAND_OWNER))
            self.apply(changes)
            touched = {province["id"] for province in provinces}
            for province in provinces:
                touched.update(n for n in province["neighbors"] if n in self.by_id)
            self.apply([(self.by_id[i], "is_coastal", self._is_coastal(self.by_id[i])) for i in touched])

    def _is_coastal(self, province):
        return not is_water(province) and any(
            is_water(self.by_id[n]) for n in province["neighbors"] if n in self.by_id)

    def new_unit(self, unit_type, owner):
        stats = self.unit_library[unit_type]
        return {"unit_id": uuid.uuid4().hex, "type": unit_type, "owner": owner,
                "health": stats["health"], "max_health": stats["health"], "speed": stats["speed"],
                "attack": stats["attack"], "defense": stats["defense"], "level": 0,
                "order": {"type": "MOVE", "path": []}, "naval_unit": stats.get("naval_unit", False)}

    def connected(self, province, same):
        """Provinces reachable from `province` through neighbors for which
        `same(neighbor)` holds, staying on land or on water."""
        water = is_water(province)
        found, frontier = {province["id"]}, [province]
        while frontier:
            current = frontier.pop()
            for neighbor_id in current["neighbors"]:
                neighbor = self.by_id.get(neighbor_id)
                if neighbor and neighbor_id not in found and is_water(neighbor) == water and same(neighbor):
                    found.add(neighbor_id)
                    frontier.append(neighbor)
        return [self.by_id[i] for i in found]

    def province_counts(self, field):
        counts = {}
        for province in self.provinces[1:]:
            value = province.get(field)
            if value:
                counts[value] = counts.get(value, 0) + 1
        return counts

    # --- Saving -----------------------------------------------------------

    def save(self, path=None):
        path = os.path.abspath(path or self.path)
        if path != self.path:
            shutil.copytree(self.path, path, dirs_exist_ok=True)
            self.path = path
        self._repaint_terrain()
        # Text mode matches the files the game writes.
        for name, value in (("meta.json", self.meta), ("map_data.json", self.map_data)):
            with open(os.path.join(path, name), "w", encoding="utf-8") as f:
                f.write(dump_save_text(value))
        self.dirty = False

    def _repaint_terrain(self):
        changed = [i for i, p in enumerate(self.provinces) if p and p["terrain"] != self.saved_terrain[p["id"]]]
        if not changed:
            return
        paint = np.zeros((len(self.provinces), 3), dtype=np.uint8)
        use = np.zeros(len(self.provinces), dtype=bool)
        for i in changed:
            paint[i] = TERRAIN_COLORS[self.provinces[i]["terrain"]]
            use[i] = True
        terrain_path = os.path.join(self.path, "terrain.png")
        image = np.array(Image.open(terrain_path).convert("RGB"))
        mask = use[self.labels]
        image[mask] = paint[self.labels[mask]]
        Image.fromarray(image).save(terrain_path)
        self.saved_terrain = {p["id"]: p["terrain"] for p in self.provinces[1:]}


def _assign(container, key, value):
    if value is DELETE:
        container.pop(key, None)
    else:
        container[key] = value
