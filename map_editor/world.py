"""The map folder the editor works on: its files, the pixel-to-province lookup,
and undoable edits.

Every edit goes through MapFolder.apply as (container, key, value) triples, so
one undo step can cover provinces, countries and scenario fields alike. Values
are replaced, never changed in place: undo puts the old object back.
"""

import base64
from contextlib import contextmanager
import io
import json
import math
import os
import shutil
import uuid

import numpy as np
from PIL import Image

import data.constants as c
from data.map.history_io import dump_save_text
from data.queries.geometry import province_color_from_key
from data.queries.saves import serialize_map_provinces
from data.queries.states import get_victory_points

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

# Generated states hold about STATE_SIZE provinces, and never fewer than
# STATE_MIN_SIZE unless their land is that small. A state this close to the
# middle of its owner's land, as a fraction of how far the land spreads, is
# "Central".
STATE_SIZE = 8
STATE_MIN_SIZE = 4
STATE_CENTRAL_FRACTION = 0.35
ISLAND_REACH = 3
# Counterclockwise from east, as atan2 measures.
COMPASS_NAMES = ("Eastern", "North-Eastern", "Northern", "North-Western",
                 "Western", "South-Western", "Southern", "South-Eastern")

# Pass as a value to remove the key.
DELETE = object()


def is_water(province):
    return province["terrain"] in c.WATER_TERRAINS


def _unique(name, taken):
    """name, or name 2, name 3... whichever is not taken yet."""
    if name not in taken:
        return name
    number = 2
    while f"{name} {number}" in taken:
        number += 1
    return f"{name} {number}"


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def without_line_pixels(labels):
    """id_map.png separates provinces with one-pixel lines that belong to no
    province. Give each line pixel a neighboring province. Wide areas without a
    province only lose their outer pixel."""
    filled = labels.copy()
    empty = filled == 0
    for axis, shift in ((1, 1), (1, -1), (0, 1), (0, -1)):
        shifted = np.roll(filled, shift, axis=axis)
        take = empty & (shifted != 0)
        filled[take] = shifted[take]
        empty &= ~take
    return filled


def with_line_pixels(areas):
    """The inverse for an edited patch: a pixel whose right or lower neighbor
    is another province becomes a line pixel. The patch's last row and column
    are only read."""
    lines = np.zeros(areas.shape, dtype=bool)
    lines[:, :-1] |= (areas[:, :-1] != areas[:, 1:]) & (areas[:, :-1] > 0) & (areas[:, 1:] > 0)
    lines[:-1, :] |= (areas[:-1, :] != areas[1:, :]) & (areas[:-1, :] > 0) & (areas[1:, :] > 0)
    return np.where(lines, 0, areas)[:-1, :-1]


# --- Flags and portraits ------------------------------------------------------

IMAGE_KINDS = {
    "flag_data": (c.FLAGS_DIR, c.DEFAULT_FLAG_PATH, c.FLAG_SIZE),
    "portrait_data": (c.PORTRAITS_DIR, c.DEFAULT_PORTRAIT_PATH, c.PORTRAIT_SIZE),
}


def encode_image(image, field):
    """Base64 PNG text at the game's size for a flag or portrait."""
    size = IMAGE_KINDS[field][2]
    buffer = io.BytesIO()
    image.convert("RGBA").resize(size, Image.LANCZOS).save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def country_image(record, country, field):
    """The image the game shows: the stored one, else the country's own file,
    else the default. "DEFAULT" means the file."""
    folder, default_path, _size = IMAGE_KINDS[field]
    stored = record.get(field, "DEFAULT") if record else "DEFAULT"
    if stored and stored not in ("DEFAULT", "ERROR"):
        try:
            return Image.open(io.BytesIO(base64.b64decode(stored, validate=True))).convert("RGBA")
        except (ValueError, OSError):
            pass
    own = os.path.join(folder, f"{country}.png")
    return Image.open(own if os.path.isfile(own) else default_path).convert("RGBA")


class PixelPatch:
    """One brush stamp: the province lookup before and after inside a box."""

    def __init__(self, box, old_areas, new_areas, old_labels, new_labels):
        self.box = box
        self.areas = (old_areas, new_areas)
        self.labels = (old_labels, new_labels)

    def put(self, world, new):
        world.areas[self.box] = self.areas[new]
        world.labels[self.box] = self.labels[new]


class MapFolder:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.meta = _read_json(os.path.join(self.path, "meta.json"))
        self.map_data = _read_json(os.path.join(self.path, "map_data.json"))
        for key, province in self.map_data.items():
            province["map_color"] = province_color_from_key(key)
        self.nations = self.meta["nation_data"]
        self.unit_library = _read_json(c.UNIT_DATA_PATH)
        self.building_library = _read_json(c.BUILDING_DATA_PATH)
        self.building_names = list(self.building_library)
        self.tech_tree = _read_json(c.RESEARCH_TEMPLATE_PATH)
        self.catalog_countries = set(_read_json(c.COUNTRIES_DATA_PATH))

        # Pixel value i is province self.provinces[i]; 0 is no province.
        self.provinces = dict(enumerate(self.map_data.values(), start=1))
        self.next_index = len(self.provinces) + 1
        pixels = np.asarray(Image.open(os.path.join(self.path, "id_map.png")).convert("RGB"), dtype=np.uint32)
        keys = (pixels[..., 0] << 16) | (pixels[..., 1] << 8) | pixels[..., 2]
        colors, inverse = np.unique(keys, return_inverse=True)
        index_by_key = {(r << 16) | (g << 8) | b: i
                        for i, p in self.provinces.items() for r, g, b in [p["map_color"]]}
        lookup = np.array([index_by_key.get(int(k), 0) for k in colors], dtype=np.uint16)
        # labels is id_map.png; areas is the same without line pixels, which is
        # what the view shows and the brushes paint.
        self.labels = lookup[inverse.reshape(keys.shape)]
        self.areas = without_line_pixels(self.labels)
        self.height, self.width = self.labels.shape
        self.reindex()

        self.undo_stack, self.redo_stack = [], []
        self._step, self._step_depth = None, 0
        self._touched = set()
        self.dirty = False
        self.geometry_dirty = self.terrain_dirty = False

    def reindex(self):
        self.by_id = {p["id"]: p for p in self.provinces.values()}
        self.index_of = {p["id"]: i for i, p in self.provinces.items()}

    @property
    def loops(self):
        return bool(self.meta.get("loop_map", True))

    # --- Edits -----------------------------------------------------------

    def begin_step(self):
        """Group every change until the matching end_step into one undo step."""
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
                if old is value or DELETE not in (old, value) and old == value:
                    continue
                self._step.append((container, key, old, value))
                _assign(container, key, value)
            changed = len(self._step) > before
        if changed:
            self.dirty = True
            self.reindex()
        return changed

    def undo(self):
        return self._replay(self.undo_stack, self.redo_stack, new=False)

    def redo(self):
        return self._replay(self.redo_stack, self.undo_stack, new=True)

    def _replay(self, source, target, *, new):
        if not source:
            return False
        step = source.pop()
        for change in step if new else reversed(step):
            if isinstance(change, PixelPatch):
                change.put(self, new)
                self.geometry_dirty = True
            else:
                _assign(change[0], change[1], change[3] if new else change[2])
        target.append(step)
        self.dirty = self.terrain_dirty = True
        self.reindex()
        return True

    # --- Province edits (each returns the change triples) ---------------

    def state_provinces(self, name):
        """The land provinces of a named state."""
        if not name:
            return []
        return [p for p in self.provinces.values() if p.get("state") == name and not is_water(p)]

    def owner_changes(self, province, country):
        if is_water(province) or country not in self.nations:
            return []
        return [(p, "owner", country) for p in self.state_provinces(province.get("state"))]

    def core_changes(self, province, country, add):
        if is_water(province) or country not in self.nations:
            return []
        members = self.state_provinces(province.get("state"))
        if add:
            return [(p, "cores", p["cores"] + [country]) for p in members if country not in p["cores"]]
        return [(p, "cores", [core for core in p["cores"] if core != country])
                for p in members if country in p["cores"]]

    def state_changes(self, provinces, name):
        """Land joining a state takes its owner and cores. A new state takes
        those from its first province. Keep at most one city in the state."""
        land = [p for p in provinces if not is_water(p) and p.get("state", "") != name]
        if not land:
            return []
        members = self.state_provinces(name)
        city = next((p for p in members if get_victory_points(p)), None)
        reference = city or (members[0] if members else land[0])
        changes = []
        for province in land:
            changes.append((province, "state", name or DELETE))
            if name:
                changes.extend(((province, "owner", reference["owner"]),
                                (province, "cores", list(reference["cores"]))))
            if get_victory_points(province):
                if not name or city is not None:
                    changes.extend(self.no_city_changes(province))
                else:
                    city = province
        return changes

    # --- Cities ---------------------------------------------------------------

    def state_city(self, state):
        """The city province of the named state, or None."""
        if not state:
            return None
        return next((p for p in self.state_provinces(state) if get_victory_points(p)), None)

    @staticmethod
    def no_city_changes(province):
        return [(province, "victory_points", DELETE)] if "victory_points" in province else []

    def city_changes(self, province, points):
        """Set the state's city and its victory points. Zero removes the city."""
        if is_water(province) or not province.get("state"):
            return []
        if points <= 0:
            return self.no_city_changes(province)
        old = self.state_city(province["state"])
        changes = self.no_city_changes(old) if old is not None and old is not province else []
        return changes + [(province, "victory_points", points)]

    def moved_city_changes(self, province):
        """Move the state's city here with its points, or place a new one."""
        old = self.state_city(province.get("state"))
        if old is not None:
            return self.city_changes(province, get_victory_points(old))
        members = self.state_provinces(province.get("state"))
        return self.city_changes(province, self._default_points(members))

    @staticmethod
    def _default_points(members):
        """A new city is worth 1 victory point and 1 more per factory in its state."""
        return 1 + sum(name in c.FACTORY_BUILDINGS for p in members for name in p["buildings"])

    def generated_city_changes(self):
        """Give every state without a city one: the province with the most
        factories, else the one nearest the state's middle."""
        wrap = self.width if self.loops else None
        states = {}
        for province in self.provinces.values():
            if province.get("state") and not is_water(province):
                states.setdefault(province["state"], []).append(province)
        changes = []
        for members in states.values():
            if any(get_victory_points(p) for p in members):
                continue
            anchor = members[0]["center"]

            def offset(p, axis):
                d = p["center"][axis] - anchor[axis]
                if axis == 0 and wrap and abs(d) > wrap / 2:
                    d -= wrap if d > 0 else -wrap
                return d

            middle = [sum(offset(p, axis) for p in members) / len(members) for axis in (0, 1)]

            def rank(p):
                factories = sum(name in c.FACTORY_BUILDINGS for name in p["buildings"])
                return -factories, (offset(p, 0) - middle[0]) ** 2 + (offset(p, 1) - middle[1]) ** 2

            changes += self.city_changes(min(members, key=rank), self._default_points(members))
        return changes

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
                                (province, "state", DELETE)] + self.no_city_changes(province)
                elif was_water:
                    changes.append((province, "owner", LAND_OWNER))
            if self.apply(changes):
                self.terrain_dirty = True
            self._update_coastal({p["id"] for p in provinces})

    def _update_coastal(self, ids):
        ids = {i for i in ids if i in self.by_id}
        for province_id in list(ids):
            ids.update(n for n in self.by_id[province_id]["neighbors"] if n in self.by_id)
        self.apply([(self.by_id[i], "is_coastal", self._is_coastal(self.by_id[i])) for i in sorted(ids)])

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

    def generated_state_changes(self):
        """Put every land province without a state into a new one.

        The new states never cross a border or a change of cores: provinces
        are grouped by owner and cores, each connected group is split into
        states of about STATE_SIZE provinces grown around seeds spread across
        it, and a state below STATE_MIN_SIZE joins its smallest neighbor. An
        island group too small for a state of its own joins the nearest state
        of the same owner and cores when that lies within ISLAND_REACH
        province spacings. A state is named after its owner and where it lies
        in the owner's land.
        """
        wrap = self.width if self.loops else None

        def offset(a, b):
            dx, dy = b["center"][0] - a["center"][0], b["center"][1] - a["center"][1]
            if wrap and abs(dx) > wrap / 2:
                dx -= wrap if dx > 0 else -wrap
            return dx, dy

        def distance(a, b):
            dx, dy = offset(a, b)
            return dx * dx + dy * dy

        def group(province):
            return province["owner"], tuple(sorted(province["cores"]))

        unassigned = [p for p in self.provinces.values() if not is_water(p) and not p.get("state")]
        left = {p["id"] for p in unassigned}
        new_states = []
        for province in unassigned:
            if province["id"] not in left:
                continue
            key = group(province)
            component = self.connected(province, lambda p: p["id"] in left and group(p) == key)
            left.difference_update(p["id"] for p in component)
            new_states += [(key, members) for members in self._split(component, distance)]

        # The spacing of provinces: the median distance between land neighbors.
        spacings = sorted(distance(p, self.by_id[n]) for p in unassigned for n in p["neighbors"]
                          if n in self.by_id and not is_water(self.by_id[n]))
        reach = ISLAND_REACH ** 2 * spacings[len(spacings) // 2] if spacings else 0
        for key, members in sorted(new_states, key=lambda state: len(state[1])):
            if not members or len(members) >= STATE_MIN_SIZE:
                continue
            others = [other for other_key, other in new_states
                      if other_key == key and other and other is not members]
            if not others:
                continue
            gap, nearest = min((min(distance(p, q) for p in members for q in other), index)
                               for index, other in enumerate(others))
            if gap <= reach:
                others[nearest] += members
                members.clear()

        taken = set(self.province_counts("state"))
        by_owner = {}
        for (owner, _cores), members in new_states:
            if members:
                by_owner.setdefault(owner, []).append(members)
        changes = []
        for owner, states in by_owner.items():
            land = [p for p in self.provinces.values() if p["owner"] == owner and not is_water(p)]
            for members in states:
                state = _unique(self._state_name(owner, members, land, offset), taken)
                taken.add(state)
                changes += [(p, "state", state) for p in members]
        return changes

    @staticmethod
    def _split(component, distance):
        """Split connected provinces into connected states of about STATE_SIZE."""
        count = max(1, round(len(component) / STATE_SIZE))
        if count == 1:
            return [component]
        by_id = {p["id"]: p for p in component}

        # Seeds spread as far apart as they go, starting at the outer edge.
        first = max(component, key=lambda p: sum(distance(p, other) for other in component))
        seeds = [first]
        nearest = {p["id"]: distance(p, first) for p in component}
        while len(seeds) < count:
            seed = by_id[max(nearest, key=nearest.get)]
            seeds.append(seed)
            for p in component:
                nearest[p["id"]] = min(nearest[p["id"]], distance(p, seed))

        # The smallest state that can still grow takes its nearest free neighbor.
        region_of = {seed["id"]: index for index, seed in enumerate(seeds)}
        regions = [[seed] for seed in seeds]
        while True:
            options = []
            for index, members in enumerate(regions):
                free = {n for p in members for n in p["neighbors"] if n in by_id and n not in region_of}
                if free:
                    options.append((len(members), index, free))
            if not options:
                break
            _size, index, free = min(options, key=lambda option: option[:2])
            pick = min(free, key=lambda n: distance(seeds[index], by_id[n]))
            region_of[pick] = index
            regions[index].append(by_id[pick])

        # A state too small to stand alone joins its smallest neighbor.
        while True:
            small = [i for i, members in enumerate(regions) if 0 < len(members) < STATE_MIN_SIZE]
            if not small:
                break
            index = small[0]
            neighbors = {region_of[n] for p in regions[index] for n in p["neighbors"]
                         if n in region_of and region_of[n] != index}
            if not neighbors:
                break
            into = min(neighbors, key=lambda i: len(regions[i]))
            for p in regions[index]:
                region_of[p["id"]] = into
            regions[into] += regions[index]
            regions[index] = []
        return [members for members in regions if members]

    @staticmethod
    def _state_name(country, members, land, offset):
        """"Northern India" and the like: where the state lies in its owner's land."""
        if len(members) == len(land):
            return country
        anchor = land[0]
        middle = [sum(offset(anchor, p)[axis] for p in land) / len(land) for axis in (0, 1)]
        here = [sum(offset(anchor, p)[axis] for p in members) / len(members) for axis in (0, 1)]
        spread = sum(math.hypot(offset(anchor, p)[0] - middle[0], offset(anchor, p)[1] - middle[1])
                     for p in land) / len(land)
        dx, dy = here[0] - middle[0], here[1] - middle[1]
        if math.hypot(dx, dy) < STATE_CENTRAL_FRACTION * spread:
            return f"Central {country}"
        # Map y grows southward.
        sector = round(math.atan2(-dy, dx) / (math.pi / 4)) % 8
        return f"{COMPASS_NAMES[sector]} {country}"

    def province_counts(self, field):
        counts = {}
        for province in self.provinces.values():
            value = province.get(field)
            if value:
                counts[value] = counts.get(value, 0) + 1
        return counts

    # --- Province shapes ----------------------------------------------------

    def new_province(self, like):
        """A new empty province with the owner, terrain, cores and state of
        `like`. Returns its pixel index; paint it with paint_disc."""
        province_id = max(self.by_id) + 1
        used = {p["map_color"] for p in self.provinces.values()}
        # Province colors spell the id, low byte first.
        while (province_id & 255, (province_id >> 8) & 255, province_id >> 16) in used:
            province_id += 1
        color = (province_id & 255, (province_id >> 8) & 255, province_id >> 16)
        key = str(color)
        record = {"id": province_id, "terrain": like["terrain"], "is_coastal": False, "center": like["center"],
                  "neighbors": [], "owner": like["owner"], "units": [], "building_queue": [],
                  "orders": [], "buildings": [], "cores": list(like["cores"]),
                  "map_color": color}
        if like.get("state"):
            record["state"] = like["state"]
        index = self.next_index
        self.next_index += 1
        self.apply([(self.map_data, key, record), (self.provinces, index, record)])
        return index

    def paint_disc(self, x, y, radius, index):
        """Give the pixels within `radius` of (x, y) to province `index`, or to
        no province for 0. Call finish_shapes when the stroke ends."""
        y0, y1 = max(0, y - radius - 1), min(self.height, y + radius + 2)
        x0, x1 = max(0, x - radius - 1), min(self.width, x + radius + 2)
        if y0 >= y1 or x0 >= x1:
            return
        box = (slice(y0, y1), slice(x0, x1))
        ys, xs = np.ogrid[y0:y1, x0:x1]
        disc = (ys - y) ** 2 + (xs - x) ** 2 <= radius * radius
        region = self.areas[box]
        changed = disc & (region != index)
        if not changed.any():
            return
        self._touched.update(np.unique(region[changed]).tolist())
        self._touched.add(index)
        old_areas, old_labels = region.copy(), self.labels[box].copy()
        region[changed] = index
        # Redraw the line pixels inside the box, reading one pixel past it.
        ye, xe = min(self.height, y1 + 1), min(self.width, x1 + 1)
        padded = np.zeros((y1 - y0 + 1, x1 - x0 + 1), dtype=self.areas.dtype)
        padded[:ye - y0, :xe - x0] = self.areas[y0:ye, x0:xe]
        self.labels[box] = with_line_pixels(padded)
        with self.step():
            self._step.append(PixelPatch(box, old_areas, region.copy(), old_labels, self.labels[box].copy()))
        self.dirty = self.geometry_dirty = True

    def finish_shapes(self):
        """Update centers, neighbors and coastal flags of the provinces a stroke
        changed. A province left with no pixels is removed."""
        touched, self._touched = self._touched - {0}, set()
        touched &= set(self.provinces)
        if not touched:
            return
        with self.step():
            changes, new_neighbors, removed = [], {}, set()
            for index in sorted(touched):
                province = self.provinces[index]
                ys, xs = np.nonzero(self.areas == index)
                if not len(xs):
                    removed.add(index)
                    new_neighbors[index] = set()
                    continue
                new_neighbors[index] = self._area_neighbors(index, ys, xs)
                changes.append((province, "center", [int(xs.mean()), int(ys.mean())]))
            others = set()
            for index, found in new_neighbors.items():
                old = {self.index_of[n] for n in self.provinces[index]["neighbors"] if n in self.index_of}
                others |= (old | found) - touched
            for index, found in new_neighbors.items():
                if index not in removed:
                    changes.append((self.provinces[index], "neighbors",
                                    sorted(self.provinces[i]["id"] for i in found - removed)))
            for index in sorted(others):
                province = self.provinces[index]
                keep = [n for n in province["neighbors"] if self.index_of.get(n) not in touched]
                added = [self.provinces[i]["id"] for i in sorted(touched - removed) if index in new_neighbors[i]]
                changes.append((province, "neighbors", keep + added))
            if removed:
                changes.extend(self._province_removals(removed))
            self.apply(changes)
            self._update_coastal({self.provinces[i]["id"] for i in (touched | others) - removed
                                  if i in self.provinces})

    def _province_removals(self, indices):
        keys = {province["id"]: key for key, province in self.map_data.items()}
        return [change for i in sorted(indices) for change in (
            (self.map_data, keys[self.provinces[i]["id"]], DELETE), (self.provinces, i, DELETE))]

    def _area_neighbors(self, index, ys, xs):
        """Provinces sharing an edge with `index`, across the date line too
        when the map wraps."""
        y0, y1 = max(0, ys.min() - 1), min(self.height, ys.max() + 2)
        x0, x1 = max(0, xs.min() - 1), min(self.width, xs.max() + 2)
        region = self.areas[y0:y1, x0:x1]
        mine = region == index
        found = set()
        for a, b, ma, mb in ((region[:, 1:], region[:, :-1], mine[:, 1:], mine[:, :-1]),
                             (region[1:, :], region[:-1, :], mine[1:, :], mine[:-1, :])):
            found.update(np.unique(b[ma & ~mb]).tolist())
            found.update(np.unique(a[mb & ~ma]).tolist())
        if self.loops and (xs.min() == 0 or xs.max() == self.width - 1):
            left, right = self.areas[:, 0], self.areas[:, -1]
            found.update(np.unique(right[left == index]).tolist())
            found.update(np.unique(left[right == index]).tolist())
        return found - {0, index}

    # --- Countries ----------------------------------------------------------

    def add_country(self, name, record):
        with self.step():
            self.apply([(self.nations, name, record)] + self._deleted_countries_change(back=name))

    def rename_country(self, old, new):
        """Rename a country everywhere it is mentioned, in one undo step."""
        with self.step():
            record = self.nations[old]
            changes = []
            # A "DEFAULT" image is the file named after the country, so keep it.
            for field in IMAGE_KINDS:
                own = os.path.join(IMAGE_KINDS[field][0], f"{old}.png")
                if record.get(field, "DEFAULT") == "DEFAULT" and os.path.isfile(own):
                    changes.append((record, field, encode_image(Image.open(own), field)))
            self.apply(changes)
            self.apply(_reference_changes(self.meta, old, new) + _reference_changes(self.map_data, old, new))
            self.apply(self._deleted_countries_change(gone=old, back=new))

    def delete_country(self, name):
        """Remove a country: its land becomes unclaimed, its cores and units go,
        and every mention of it is dropped."""
        with self.step():
            changes = []
            for province in self.provinces.values():
                if province["owner"] == name:
                    changes.append((province, "owner", LAND_OWNER))
                if name in province["cores"]:
                    changes.append((province, "cores", [core for core in province["cores"] if core != name]))
                units = [unit for unit in province["units"] if unit.get("owner") != name]
                if len(units) != len(province["units"]):
                    changes.append((province, "units", units))
            self.apply(changes)
            self.apply(_reference_changes(self.meta, name, None))
            self.apply(self._deleted_countries_change(gone=name))

    def _deleted_countries_change(self, gone=None, back=None):
        """The game adds back every country of data/json/countries_data.json
        that a map leaves out, unless GLOBAL_EVENTS lists it as deleted."""
        events = self.nations["GLOBAL_EVENTS"]
        deleted = [name for name in events.get("deleted_countries", []) if name != back]
        if gone in self.catalog_countries and gone not in deleted:
            deleted.append(gone)
        return [(events, "deleted_countries", deleted or DELETE)]

    # --- Saving -----------------------------------------------------------

    def save(self, path=None):
        path = os.path.abspath(path or self.path)
        if path != self.path:
            shutil.copytree(self.path, path, dirs_exist_ok=True)
            self.path = path
        counts = np.bincount(self.areas.ravel(), minlength=self.next_index)
        empty = [i for i in self.provinces if not counts[i]]
        if empty:
            # Split provinces that were never painted.
            self.apply(self._province_removals(empty))
        if self.geometry_dirty:
            colors = np.zeros((self.next_index, 3), dtype=np.uint8)
            for i, province in self.provinces.items():
                colors[i] = province["map_color"]
            Image.fromarray(colors[self.labels]).save(os.path.join(path, "id_map.png"))
        if self.geometry_dirty or self.terrain_dirty:
            self._repaint_terrain()
        # Text mode matches the files the game writes.
        for name, value in (("meta.json", self.meta), ("map_data.json", serialize_map_provinces(self.map_data))):
            with open(os.path.join(path, name), "w", encoding="utf-8") as f:
                f.write(dump_save_text(value))
        self.dirty = self.geometry_dirty = self.terrain_dirty = False

    def _repaint_terrain(self):
        """Province pixels take their terrain's color; line pixels keep theirs."""
        colors = np.zeros((self.next_index, 3), dtype=np.uint8)
        for i, province in self.provinces.items():
            colors[i] = TERRAIN_COLORS[province["terrain"]]
        terrain_path = os.path.join(self.path, "terrain.png")
        image = np.array(Image.open(terrain_path).convert("RGB"))
        mask = self.labels > 0
        image[mask] = colors[self.labels[mask]]
        Image.fromarray(image).save(terrain_path)


def _assign(container, key, value):
    if value is DELETE:
        container.pop(key, None)
    else:
        container[key] = value


def _reference_changes(root, old, new):
    """Changes under `root` that rename country `old` to `new`, or remove it
    when `new` is None. Dictionaries are changed in place; lists and text are
    replaced. Comma-separated country lists in events count too. Removing
    drops list entries whose country or target it is, such as a global rule."""
    removing = new is None
    changes = []

    def text(value):
        if value == old:
            return "" if removing else new
        parts = value.split(",")
        if len(parts) > 1 and any(part.strip() == old for part in parts):
            if removing:
                return ",".join(part for part in parts if part.strip() != old).strip()
            return ",".join(part.replace(old, new) if part.strip() == old else part for part in parts)
        return value

    def convert(value):
        if isinstance(value, str):
            return text(value)
        if isinstance(value, list):
            return [convert(item) for item in value
                    if not (removing and (item == old or isinstance(item, dict) and old in (
                        item.get("country"), item.get("target"))))]
        if isinstance(value, dict):
            return {(new if key == old else key): convert(item) for key, item in value.items()
                    if not (removing and key == old)}
        return value

    def visit(container):
        for key, value in list(container.items()):
            if removing and key == old:
                changes.append((container, key, DELETE))
                continue
            if isinstance(value, dict):
                visit(value)
                fixed = value
            else:
                fixed = convert(value)
            if key == old:
                changes.extend([(container, key, DELETE), (container, new, fixed)])
            elif fixed != value:
                changes.append((container, key, fixed))

    visit(root)
    return changes
