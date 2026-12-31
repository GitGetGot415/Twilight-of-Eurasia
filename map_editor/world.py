"""The map folder the editor works on: its files, the pixel-to-province lookup,
and undoable edits.

Every edit goes through MapFolder.apply as (container, key, value) triples, so
one undo step can cover provinces, countries and scenario fields alike. Values
are replaced, never changed in place: undo puts the old object back.
"""

from collections import deque
from contextlib import contextmanager
import math
import os
import shutil
import uuid

import numpy as np
from PIL import Image

import data.constants as c
from data import map_files
from data.game_state import WorldState
from data.queries import equipment
from data.queries.industry import default_building_slots
from data.queries.images import flag_files, portrait_files
from data.queries.geometry import is_sea_province, province_color_from_key
from data.queries.industry import count_factories
from data.queries.saves import serialize_map_provinces
from data.queries.geometry import get_victory_points
from data.runtime_rules import RuntimeRules

TERRAIN_COLORS = c.TERRAIN_COLORS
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


def province_color(number, water):
    """The id_map.png color that spells a province number: its low byte is the
    green of land and the blue of water, so on the id map land looks green
    and water (lakes too) blue. The middle byte is red; the high byte takes
    the channel left over. Land and water colors only meet at (red, 0, 0),
    where the numbers are equal, so they never clash below 65536 provinces."""
    low, middle, high = number & 255, (number >> 8) & 255, number >> 16
    return (middle, high, low) if water else (middle, low, high)


def _line_pixels(x0, y0, x1, y1):
    """4-connected integer pixels along the segment from (x0, y0) to (x1, y1)."""
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx = 1 if x1 > x0 else -1
    sy = 1 if y1 > y0 else -1
    x, y = x0, y0
    err = dx - dy
    points = [(x, y)]
    while x != x1 or y != y1:
        e2 = 2 * err
        if e2 > -dy and e2 < dx:
            points.append((x + sx, y))
            err -= dy
            err += dx
            x += sx
            y += sy
        elif e2 > -dy:
            err -= dy
            x += sx
        else:
            err += dx
            y += sy
        points.append((x, y))
    return points


def _unique(name, taken):
    """name, or name 2, name 3... whichever is not taken yet."""
    if name not in taken:
        return name
    number = 2
    while f"{name} {number}" in taken:
        number += 1
    return f"{name} {number}"


# --- Flags and portraits ------------------------------------------------------

# A country's "flag_data" or "portrait_data" names a file in the folder; without one,
# the country uses the file named after it. Never an encoded image.
#: How the image choices show no file (the country's own).
DEFAULT_IMAGE = "(default)"


def image_files(field):
    """The flag or portrait files to choose from: every portrait, the default one too,
    or the flags but the default flag."""
    return portrait_files() if field == "portrait_data" else flag_files()


def country_image(record, country, field):
    """The image the game shows: the file the record names, or without one the
    file named after the country; the default image when there is no such file."""
    stored = record.get(field) if record else None
    if field == "portrait_data":
        folder, default_path = c.PORTRAITS_DIR, c.DEFAULT_PORTRAIT_PATH
    else:
        folder, default_path = c.FLAGS_DIR, c.DEFAULT_FLAG_PATH
    path = os.path.join(folder, stored or f"{country}.png")
    return Image.open(path if os.path.isfile(path) else default_path).convert("RGBA")


class PixelPatch:
    """The province lookup before and after one shape edit."""

    def __init__(self, pixels, old_areas, new_areas):
        self.pixels = pixels
        self.areas = (old_areas, new_areas)

    def put(self, world, new):
        world.areas[self.pixels] = self.areas[new]


class MapFolder:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.meta, self.map_data = map_files.read_map_files(self.path)
        for key, province in self.map_data.items():
            province["map_color"] = province_color_from_key(key)
        self.nations = self.meta["nation_data"]
        self.unit_library = equipment.build_unit_library(map_files.read_json(c.UNIT_DATA_PATH))
        self.building_library = map_files.read_json(c.BUILDING_DATA_PATH)
        self.building_names = [name for name in self.building_library if name != c.CORE_PROJECT]
        self.tech_tree = map_files.read_json(c.RESEARCH_TEMPLATE_PATH)
        self._game_rules = RuntimeRules()  # Kept, as each game world copies the libraries it reads.

        # Pixel value i is province self.provinces[i]; 0 is no province.
        self.provinces = dict(enumerate(self.map_data.values(), start=1))
        self.next_index = len(self.provinces) + 1
        pixels = np.asarray(Image.open(os.path.join(self.path, "id_map.png")).convert("RGB"), dtype=np.uint32)
        keys = (pixels[..., 0] << 16) | (pixels[..., 1] << 8) | pixels[..., 2]
        colors, inverse = np.unique(keys, return_inverse=True)
        index_by_key = {(r << 16) | (g << 8) | b: i
                        for i, p in self.provinces.items() for r, g, b in [p["map_color"]]}
        lookup = np.array([index_by_key.get(int(k), 0) for k in colors], dtype=np.uint16)
        # The brush, neighbor lookup and id_map.png share the same geometry.
        self.areas = lookup[inverse.reshape(keys.shape)]
        self.height, self.width = self.areas.shape
        self.reindex()

        self.undo_stack, self.redo_stack = [], []
        self._step, self._step_depth = None, 0
        self._touched = set()
        self.dirty = False
        self.geometry_dirty = False

    def game_world(self):
        """The scenario as the game's world, for the game's own wording of a rule."""
        return WorldState(nation_data=self.nations, default_focus_tree=self.meta.get("default_focus_tree") or {},
                          runtime_rules=self._game_rules)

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
                if change[1] == "map_color":
                    # A province's color changed (renumber_provinces): repaint id_map.png.
                    self.geometry_dirty = True
        target.append(step)
        self.dirty = True
        self.reindex()
        return True

    # --- Province edits (each returns the change triples) ---------------

    def state_provinces(self, name, *, water=False):
        """The matching land or water provinces of a named state."""
        if not name:
            return []
        return [p for p in self.provinces.values() if p.get("state") == name and is_water(p) == water]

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
        if city is not None:
            changes.extend(self._move_state_buildings(members + land, city))
        return changes

    def capital_changes(self, old, new):
        """Countries with state `old` as their capital take `new`; an empty `new` removes it."""
        return [(record, "capital", new or DELETE) for record in self.nations.values()
                if isinstance(record, dict) and record.get("capital") == old]

    def state_name_changes(self, old, new):
        """Rules that name state `old` (their "states" lists), and capitals, name `new` instead."""
        changes = self.capital_changes(old, new)

        def visit(value):
            if isinstance(value, dict):
                states = value.get("states")
                if isinstance(states, list) and old in states:
                    changes.append((value, "states", list(dict.fromkeys(new if name == old else name
                                                                         for name in states))))
                for item in value.values():
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)

        visit(self.meta)
        return changes

    # --- Cities ---------------------------------------------------------------

    def state_city(self, state):
        """The city province of the named state, or None."""
        if not state:
            return None
        return next((p for p in self.state_provinces(state) if get_victory_points(p)), None)

    #: What a state keeps on its city, besides its points: they move with the city.
    CITY_FIELDS = ("building_slots", "population")

    @staticmethod
    def no_city_changes(province):
        """A province stops being a city: its points and the state's city fields go."""
        return [(province, key, DELETE) for key in ("victory_points", *MapFolder.CITY_FIELDS) if key in province]

    def default_building_slots(self, state):
        """The building limit a state's city has until one is set."""
        return default_building_slots(len(self.state_provinces(state)) + len(self.state_provinces(state, water=True)))

    @staticmethod
    def _move_state_buildings(members, city):
        sources = [p for p in members if p is not city and p["buildings"]]
        if not sources:
            return []
        buildings = city["buildings"] + [building for p in sources for building in p["buildings"]]
        return [(city, "buildings", buildings)] + [(p, "buildings", []) for p in sources]

    def city_changes(self, province, points):
        """Set the state's city and its victory points. Zero removes an empty city."""
        if is_water(province) or not province.get("state"):
            return []
        if points <= 0:
            return [] if get_victory_points(province) and province["buildings"] else self.no_city_changes(province)
        members = self.state_provinces(province["state"])
        old = next((p for p in members if get_victory_points(p)), None)
        changes = []
        if old is not None and old is not province:
            changes = self.no_city_changes(old)
            # The building limit and the population move with the city.
            changes += [(province, key, old[key]) for key in self.CITY_FIELDS if key in old]
        return changes + [(province, "victory_points", points)] + self._move_state_buildings(members, province)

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
                    changes += [(province, "owner", c.WATER_MAPPING[terrain]), (province, "cores", [])]
                    changes += self.no_city_changes(province)
                    if not was_water or terrain == "lakes":
                        changes.append((province, "state", DELETE))
                elif was_water:
                    changes += [(province, "owner", LAND_OWNER), (province, "state", DELETE)]
            self.apply(changes)
            self._update_coastal({p["id"] for p in provinces})

    def _update_coastal(self, ids):
        ids = {i for i in ids if i in self.by_id}
        for province_id in list(ids):
            ids.update(n for n in self.by_id[province_id]["neighbors"] if n in self.by_id)
        self.apply([(self.by_id[i], "is_coastal", self._is_coastal(self.by_id[i])) for i in sorted(ids)])

    def _is_coastal(self, province):
        return not is_water(province) and any(
            is_sea_province(self.by_id[n]) for n in province["neighbors"] if n in self.by_id)

    def new_unit(self, unit_type, owner):
        """A unit as the map stores it. The game sets its stats on load (queries.refresh_unit_stats)."""
        return {"unit_id": uuid.uuid4().hex, "type": unit_type, "owner": owner}

    def unit_changes(self, provinces, unit_type, owner=None, *, action="Add"):
        """Apply `action` ('Add', 'Remove', or 'Remove all') to units on `provinces`.

        When `owner` is None, Add uses each land province's own owner and Remove
        drops the last unit of `unit_type` regardless of owner. Naval units are
        only allowed on sea or coastal land; land units only on land.
        """
        if action == "Remove all":
            return [(province, "units", []) for province in provinces if province["units"]], ""
        if unit_type not in self.unit_library:
            return [], "Choose a unit type first."
        is_naval = bool(self.unit_library[unit_type].get("naval_unit", False))
        changes = []
        reason = ""
        for province in provinces:
            if action == "Remove":
                units = province["units"]
                match = next(
                    (i for i in range(len(units) - 1, -1, -1)
                     if units[i].get("type") == unit_type
                     and (owner is None or units[i].get("owner") == owner)),
                    None,
                )
                if match is not None:
                    changes.append((province, "units", units[:match] + units[match + 1:]))
                continue

            if is_naval:
                if not is_sea_province(province) and not self._is_coastal(province):
                    reason = "Naval units can only be placed on sea or coastal land."
                    continue
            elif is_water(province):
                reason = "Land units cannot be placed on water."
                continue

            resolved_owner = province["owner"] if owner is None else owner
            if resolved_owner not in self.nations or resolved_owner in c.UNPLAYABLE_NATIONS:
                reason = ("Choose an owner country to place units on water or unowned land."
                          if owner is None else f"{resolved_owner or 'No country'} cannot own units.")
                continue
            changes.append((province, "units", province["units"] + [self.new_unit(unit_type, resolved_owner)]))
        return changes, reason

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

    def province_counts(self, field, *, land_only=False):
        counts = {}
        for province in self.provinces.values():
            if land_only and is_water(province):
                continue
            value = province.get(field)
            if value:
                counts[value] = counts.get(value, 0) + 1
        return counts

    def country_statistics(self):
        """Map totals by country, with units counted by their own owner."""
        stats = {country: dict(provinces=0, states=0, victory_points=0, units=0) for country in self.nations}
        states = {country: set() for country in stats}
        for p in self.provinces.values():
            owner = p["owner"]
            if owner in stats:
                stats[owner]["provinces"] += 1
                if not is_water(p):
                    if state := p.get("state"):
                        states[owner].add(state)
                    stats[owner]["victory_points"] += get_victory_points(p)
            for unit in p["units"]:
                if unit.get("owner") in stats:
                    stats[unit["owner"]]["units"] += 1
        factories = count_factories(self.provinces)
        for country, totals in stats.items():
            totals["states"] = len(states[country])
            totals["civilian"] = factories.get(country, {}).get(c.CIVILIAN_FACTORY, 0)
            totals["military"] = factories.get(country, {}).get(c.MILITARY_FACTORY, 0)
            totals["dockyards"] = factories.get(country, {}).get(c.DOCKYARD, 0)
            totals["factories"] = totals["civilian"] + totals["military"] + totals["dockyards"]
        return stats

    def state_statistics(self):
        """Map totals by land state, with units counted by location."""
        stats = {}
        for p in self.provinces.values():
            if is_water(p) or not (state := p.get("state")):
                continue
            totals = stats.setdefault(state, dict(provinces=0, victory_points=0, civilian=0, military=0,
                                                 dockyards=0, factories=0, units=0))
            civilian = p["buildings"].count(c.CIVILIAN_FACTORY)
            military = p["buildings"].count(c.MILITARY_FACTORY)
            dockyards = p["buildings"].count(c.DOCKYARD)
            totals["provinces"] += 1
            totals["victory_points"] += get_victory_points(p)
            totals["civilian"] += civilian
            totals["military"] += military
            totals["dockyards"] += dockyards
            totals["factories"] += civilian + military + dockyards
            totals["units"] += len(p["units"])
        return stats

    # --- Province shapes ----------------------------------------------------

    def new_province(self, like):
        """A new empty province with the owner, terrain, cores and state of
        `like`. Returns its pixel index; paint it with paint_disc."""
        province_id = max(self.by_id) + 1
        used = {p["map_color"] for p in self.provinces.values()}
        water = is_water(like)
        while province_color(province_id, water) in used:
            province_id += 1
        color = province_color(province_id, water)
        key = str(color)
        record = {"id": province_id, "terrain": like["terrain"], "is_coastal": False, "center": like["center"],
                  "neighbors": [], "owner": like["owner"], "units": [],
                  "buildings": [], "cores": list(like["cores"]),
                  "map_color": color}
        if like.get("state"):
            record["state"] = like["state"]
        index = self.next_index
        self.next_index += 1
        self.apply([(self.map_data, key, record), (self.provinces, index, record)])
        return index

    def cut_line(self, x0, y0, x1, y1):
        """Split any province crossed from edge to edge by the segment (x0, y0)->(x1, y1).

        Returns the indices of newly created provinces in one undo step.
        """
        points = _line_pixels(x0, y0, x1, y1)
        if len(points) < 2:
            return []
        unique_points = []
        seen = set()
        for px, py in points:
            if not (0 <= py < self.height):
                continue
            if self.loops:
                px %= self.width
            elif not (0 <= px < self.width):
                continue
            pt = (px, py)
            if pt not in seen:
                seen.add(pt)
                unique_points.append(pt)
        if len(unique_points) < 2:
            return []

        touched_indices = sorted({int(self.areas[py, px]) for px, py in unique_points} - {0})
        if not touched_indices:
            return []

        created = []
        with self.step():
            for index in touched_indices:
                province = self.provinces.get(index)
                if province is None:
                    continue
                pieces = self._split_pieces(index, unique_points)
                if not pieces:
                    continue
                # Keep the largest piece in the original province; assign each extra piece to a new province.
                y0_box, x0_box, comp_map = pieces
                h, w = comp_map.shape
                box = (slice(y0_box, y0_box + h), slice(x0_box, x0_box + w))
                region = self.areas[box]
                old_areas = region.copy()
                extra_ids = sorted(set(np.unique(comp_map).tolist()) - {0, 1})
                for comp_id in extra_ids:
                    new_index = self.new_province(province)
                    region[comp_map == comp_id] = new_index
                    self._touched.add(new_index)
                    created.append(new_index)
                self._touched.add(index)
                self._step.append(PixelPatch(box, old_areas, region.copy()))
            if created:
                self.dirty = self.geometry_dirty = True
                self.finish_shapes()
        return created

    def _split_pieces(self, index, line_points):
        """Return (y0, x0, comp_map) if `line_points` splits a connected piece of `index`, else None.

        comp_map has 1 for pixels staying in `index`, 2..k for newly split pieces, and 0 elsewhere.
        """
        ys, xs = np.nonzero(self.areas == index)
        if len(xs) < 2:
            return None
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        h, w = y1 - y0, x1 - x0
        wraps = self.loops and x0 == 0 and x1 == self.width

        mask = self.areas[y0:y1, x0:x1] == index
        barrier = np.zeros((h, w), dtype=bool)
        for px, py in line_points:
            if y0 <= py < y1 and x0 <= px < x1:
                barrier[py - y0, px - x0] = True
        barrier &= mask
        if not barrier.any():
            return None

        # grid values: 0 = outside province, 1 = uncut province, 255 = barrier pixel, 2.. = component id.
        uncut = mask & ~barrier
        if not uncut.any():
            return None
        grid = bytearray(uncut.tobytes())
        by, bx = np.nonzero(barrier)
        barrier_flat = [int(y) * w + int(x) for y, x in zip(by, bx)]
        for pos in barrier_flat:
            grid[pos] = 255

        def neighbors(pos):
            r, c_idx = divmod(pos, w)
            if r > 0:
                yield pos - w
            if r + 1 < h:
                yield pos + w
            if c_idx > 0:
                yield pos - 1
            elif wraps:
                yield pos + w - 1
            if c_idx + 1 < w:
                yield pos + 1
            elif wraps:
                yield pos - w + 1

        seeds = []
        for pos in barrier_flat:
            for nb in neighbors(pos):
                if grid[nb] == 1:
                    seeds.append(nb)
        if len(seeds) < 2:
            return None

        comp_sizes = {}
        comp_seeds = {}
        next_comp = 2
        for seed in seeds:
            if grid[seed] != 1:
                continue
            comp_id = next_comp
            next_comp += 1
            grid[seed] = comp_id
            q = deque([seed])
            size = 0
            while q:
                cur = q.popleft()
                size += 1
                for nb in neighbors(cur):
                    if grid[nb] == 1:
                        grid[nb] = comp_id
                        q.append(nb)
            comp_sizes[comp_id] = size
            comp_seeds[comp_id] = seed

        if len(comp_sizes) < 2:
            return None

        # Group only components that belonged to the same connected island before the cut.
        parent = {cid: cid for cid in comp_sizes}

        def find(cid):
            while parent[cid] != cid:
                parent[cid] = parent[parent[cid]]
                cid = parent[cid]
            return cid

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # Any components touching the same barrier run were connected before the cut.
        visited_barrier = set()
        for pos in barrier_flat:
            if pos in visited_barrier:
                continue
            visited_barrier.add(pos)
            bq = deque([pos])
            touching = set()
            while bq:
                cur = bq.popleft()
                for nb in neighbors(cur):
                    val = grid[nb]
                    if val == 255 and nb not in visited_barrier:
                        visited_barrier.add(nb)
                        bq.append(nb)
                    elif 2 <= val < 255:
                        touching.add(val)
            if len(touching) >= 2:
                first = next(iter(touching))
                for other in touching:
                    union(first, other)

        # Fallback: if a curvy province was entered/exited twice, check mask connectivity for any ungrouped piece.
        roots = {find(cid) for cid in comp_sizes}
        if len(roots) == len(comp_sizes):
            for cid in sorted(comp_sizes, key=comp_sizes.__getitem__):
                if any(find(other) == find(cid) for other in comp_sizes if other != cid):
                    continue
                seen_mask = {comp_seeds[cid]}
                mq = deque([comp_seeds[cid]])
                while mq:
                    cur = mq.popleft()
                    for nb in neighbors(cur):
                        val = grid[nb]
                        if val == 0 or nb in seen_mask:
                            continue
                        if 2 <= val < 255 and val != cid:
                            union(cid, val)
                            mq.clear()
                            break
                        seen_mask.add(nb)
                        mq.append(nb)

        groups = {}
        for cid in comp_sizes:
            groups.setdefault(find(cid), []).append(cid)
        # Ignore 1-3 px corner grazes along jagged borders so cuts never spawn micro-provinces.
        min_piece = 4
        split_groups = [cids for cids in groups.values()
                        if sum(comp_sizes[cid] >= min_piece for cid in cids) >= 2]
        if not split_groups:
            return None

        # The largest component in the split stays in `index` (mapped to 1); all other real pieces get 2..k.
        all_split = [cid for cids in split_groups for cid in cids]
        real_split = [cid for cid in all_split if comp_sizes[cid] >= min_piece]
        tiny_split = {cid for cid in all_split if comp_sizes[cid] < min_piece}
        keep_cid = max(real_split, key=comp_sizes.__getitem__)
        remap = {keep_cid: 1}
        next_out = 2
        for cid in sorted(real_split):
            if cid != keep_cid:
                remap[cid] = next_out
                next_out += 1
        # Any unsplit disconnected islands stay in the original province (mapped to 1).
        for cid in comp_sizes:
            if cid not in tiny_split:
                remap.setdefault(cid, 1)

        out = np.frombuffer(grid, dtype=np.uint8).reshape((h, w)).copy()
        for cid in tiny_split:
            out[out == cid] = 255
        absorb = np.nonzero(out == 255)
        absorb_flat = [int(y) * w + int(x) for y, x in zip(*absorb)]
        comp_map = np.zeros((h, w), dtype=np.int32)
        for cid, target in remap.items():
            comp_map[out == cid] = target
        # Untouched uncut pixels (still 1 in grid, e.g. an untouched island) also stay in `index`.
        comp_map[out == 1] = 1

        # Assign barrier and tiny-splinter pixels to adjacent pieces (preferring 1 so borders stay tight).
        assigned_queue = deque()
        for pos in absorb_flat:
            r, c_idx = divmod(pos, w)
            adj = [comp_map[nb // w, nb % w] for nb in neighbors(pos) if comp_map[nb // w, nb % w] > 0]
            if adj:
                comp_map[r, c_idx] = 1 if 1 in adj else min(adj)
                assigned_queue.append(pos)
        while assigned_queue:
            cur = assigned_queue.popleft()
            label = int(comp_map[cur // w, cur % w])
            for nb in neighbors(cur):
                nr, nc = divmod(nb, w)
                if out[nr, nc] == 255 and comp_map[nr, nc] == 0:
                    comp_map[nr, nc] = label
                    assigned_queue.append(nb)

        return y0, x0, comp_map

    def paint_disc(self, x, y, radius, index):
        """Give the pixels within `radius` of (x, y) to province `index`, or to
        no province for 0. Call finish_shapes when the stroke ends."""
        y0, y1 = max(0, y - radius), min(self.height, y + radius + 1)
        x0, x1 = max(0, x - radius), min(self.width, x + radius + 1)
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
        old_areas = region.copy()
        region[changed] = index
        with self.step():
            self._step.append(PixelPatch(box, old_areas, region.copy()))
        self.dirty = self.geometry_dirty = True

    def absorb_province(self, x, y, target):
        """Paint the province at (x, y) into target. Call finish_shapes at stroke end."""
        if target not in self.provinces or not (0 <= x < self.width and 0 <= y < self.height):
            return False
        source = int(self.areas[y, x])
        if not source or source == target:
            return False
        patch = PixelPatch(np.nonzero(self.areas == source), source, target)
        with self.step():
            patch.put(self, True)
            self._step.append(patch)
        self._touched.update((source, target))
        self.dirty = self.geometry_dirty = True
        return True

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
                if is_water(province):
                    # Keep the center in navigable water, even in a concave tile.
                    center_xs = xs
                    if self.loops and xs.min() == 0 and xs.max() == self.width - 1:
                        center_xs = (xs + self.width // 2) % self.width
                    nearest = np.argmin((center_xs - center_xs.mean()) ** 2 + (ys - ys.mean()) ** 2)
                    center = [int(xs[nearest]), int(ys[nearest])]
                else:
                    center = [int(xs.mean()), int(ys.mean())]
                changes.append((province, "center", center))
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

    # --- Province numbers ---------------------------------------------------

    def renumber_provinces(self):
        """Number the provinces 1, 2, 3... in reading order in one undo step: top
        to bottom by the y of their center, and left to right by its x along
        each row. Two provinces never share a center; if they did, the lower
        old number would go first.

        Each province's color spells its new number (province_color), so
        id_map.png is repainted on save; a map already in order is only
        recolored where its colors break that rule. Every stored province number is changed with it."""
        with self.step():
            self.finish_shapes()
            counts = np.bincount(self.areas.ravel(), minlength=self.next_index)
            empty = [i for i in self.provinces if not counts[i]]
            if empty:
                self.apply(self._province_removals(empty))

            order = sorted(self.provinces.values(), key=lambda p: (p["center"][1], p["center"][0], p["id"]))
            new_id = {p["id"]: number for number, p in enumerate(order, start=1)}
            if all(p["id"] == new_id[p["id"]] and p["map_color"] == province_color(p["id"], is_water(p))
                   for p in order):
                return
            remap = lambda value: new_id.get(value, value) if isinstance(value, int) else value

            keys = {p["id"]: key for key, p in self.map_data.items()}
            # Every key goes first, so map_data comes back in number order.
            changes = [(self.map_data, keys[p["id"]], DELETE) for p in order]
            for p in order:
                number = new_id[p["id"]]
                color = province_color(number, is_water(p))
                changes += [(p, "id", number), (p, "map_color", color),
                            (p, "neighbors", sorted(new_id[n] for n in p["neighbors"] if n in new_id)),
                            (p, "units", [_renumbered_unit(unit, remap) for unit in p["units"]]),
                            (self.map_data, str(color), p)]
            changes += self._province_reference_changes(remap)
            self.apply(changes)
            self.geometry_dirty = True

    def _province_reference_changes(self, remap):
        """Changes renumbering the province numbers the scenario stores: pre-war
        borders, construction and deployment queues, and armies."""
        def by_province(borders):
            return {(str(remap(int(key))) if isinstance(key, str) and key.isdigit() else key): owner
                    for key, owner in borders.items()}

        changes = []
        war_maps = self.meta.get("war_pre_maps")
        if isinstance(war_maps, dict):
            changes.append((self.meta, "war_pre_maps", {
                country: by_province(borders) if isinstance(borders, dict) else borders
                for country, borders in war_maps.items()}))
        for record in (self.meta.get("factions") or {}).values():
            if isinstance(record, dict) and isinstance(record.get("pre_war_borders"), dict):
                changes.append((record, "pre_war_borders", by_province(record["pre_war_borders"])))
        for nation in self.nations.values():
            for field in ("construction", "deployments"):
                if isinstance(nation.get(field), list):
                    changes.append((nation, field, [
                        {**item, "province": remap(item["province"])} if isinstance(item, dict) and "province" in item
                        else item for item in nation[field]]))
            if isinstance(nation.get("armies"), list):
                changes.append((nation, "armies", [_renumbered_army(army, remap) if isinstance(army, dict) else army
                                                   for army in nation["armies"]]))
        return changes

    # --- Countries ----------------------------------------------------------

    def add_country(self, name, record):
        with self.step():
            self.apply([(self.nations, name, record)])

    def rename_country(self, old, new):
        """Rename a country everywhere it is mentioned, in one undo step."""
        with self.step():
            record = self.nations[old]
            changes = []
            # Without a file the image is the one named after the country, so name that file.
            for field, folder in (("flag_data", c.FLAGS_DIR), ("portrait_data", c.PORTRAITS_DIR)):
                own = os.path.join(folder, f"{old}.png")
                if not record.get(field) and os.path.isfile(own):
                    changes.append((record, field, f"{old}.png"))
            self.apply(changes)
            self.apply(_reference_changes(self.meta, old, new) + _reference_changes(self.map_data, old, new))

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
            factions = self.meta.get("factions")
            if isinstance(factions, dict):
                cleaned = {
                    fid: {**rec, "leader": None if not rec.get("leader") else rec["leader"]}
                    for fid, rec in factions.items()
                    if isinstance(rec, dict) and rec.get("members")
                }
                if cleaned != factions:
                    self.apply([(self.meta, "factions", cleaned)])

    # --- Saving -----------------------------------------------------------

    def save(self, path=None):
        self.finish_shapes()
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
            Image.fromarray(colors[self.areas]).save(os.path.join(path, "id_map.png"))
        map_files.write_json(path, "meta.json", self.meta)
        map_files.write_json(path, "map_data.json", serialize_map_provinces(self.map_data))
        self.dirty = self.geometry_dirty = False


def _renumbered_unit(unit, remap):
    """A copy of a unit with the province numbers it stores renumbered."""
    unit = dict(unit)
    order = unit.get("order")
    if isinstance(order, dict) and isinstance(order.get("path"), list):
        unit["order"] = {**order, "path": [remap(step) for step in order["path"]]}
    for field in ("move_target", "_current_province_id"):
        if field in unit:
            unit[field] = remap(unit[field])
    return unit


def _renumbered_army(army, remap):
    """A copy of an army with its areas, front and sea trip renumbered."""
    army = dict(army)
    for field in ("defense_area", "offensive"):
        if isinstance(army.get(field), list):
            army[field] = [remap(province) for province in army[field]]
    if isinstance(army.get("front_edges"), list):
        army["front_edges"] = [[remap(province) for province in edge] if isinstance(edge, list) else edge
                               for edge in army["front_edges"]]
    if isinstance(army.get("invasion"), dict):
        army["invasion"] = {key: remap(value) if key in ("target", "port", "zone") else value
                            for key, value in army["invasion"].items()}
    return army


def _assign(container, key, value):
    if value is DELETE:
        container.pop(key, None)
    else:
        container[key] = value


def _reference_changes(root, old, new):
    """Changes under `root` that rename country `old` to `new`, or remove it
    when `new` is None. Dictionaries are changed in place; lists and text are
    replaced. Removing drops list entries that name it, such as a rule entry."""
    removing = new is None
    changes = []

    def convert(value):
        if isinstance(value, str):
            return ("" if removing else new) if value == old else value
        if isinstance(value, list):
            return [convert(item) for item in value
                    if not (removing and (item == old or isinstance(item, dict) and old in (
                        item.get("country"), item.get("target"), item.get("subject"), item.get("source_country"))))]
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
