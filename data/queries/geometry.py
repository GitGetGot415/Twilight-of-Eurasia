"""Province geometry, map/screen coordinate helpers, and states with their cities."""

import collections
import math

import data.constants as c
from data.state_access import world_for


def province_color_from_key(key):
    """Read the RGB tuple from a province's JSON object key."""
    return tuple(map(int, key.strip("()").split(",")))


def get_average_province_center(provinces, loop_map=False, map_width=None):
    """Return the geographic centre of provinces, including across a map seam."""
    centers = [province["center"] for province in provinces if province.get("center")]
    if not centers:
        return None
    average_y = sum(center[1] for center in centers) / len(centers)
    if not loop_map or not map_width:
        return (sum(center[0] for center in centers) / len(centers), average_y)

    anchor_x = centers[0][0]
    unwrapped_xs = []
    for center_x, _center_y in centers:
        delta_x = center_x - anchor_x
        if delta_x > map_width / 2:
            delta_x -= map_width
        elif delta_x < -map_width / 2:
            delta_x += map_width
        unwrapped_xs.append(anchor_x + delta_x)
    return (sum(unwrapped_xs) / len(unwrapped_xs) % map_width, average_y)


def nearest_center_distance(provinces_a, provinces_b, map_width=None, loop_map=False):
    """The map distance between the closest pair of province centres, one from
    each group, across a map seam too; math.inf when a group has no centre."""
    import numpy as np

    a = np.array([province["center"] for province in provinces_a if province.get("center")], dtype=float)
    b = np.array([province["center"] for province in provinces_b if province.get("center")], dtype=float)
    if not len(a) or not len(b):
        return math.inf
    dx = np.abs(a[:, None, 0] - b[None, :, 0])
    if loop_map and map_width:
        dx = np.minimum(dx, map_width - dx)
    dy = a[:, None, 1] - b[None, :, 1]
    return float(np.sqrt((dx * dx + dy * dy).min()))


def _rect_gap(a, b):
    dx = max(0, max(a[0], b[0]) - min(a[1], b[1]))
    dy = max(0, max(a[2], b[2]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _unwrap_bounds(bounds, anchor_x, loop_map, map_width):
    if not loop_map or not map_width:
        return bounds
    dx = (bounds[0] + bounds[1]) / 2 - anchor_x
    if dx > map_width / 2:
        return (bounds[0] - map_width, bounds[1] - map_width, bounds[2], bounds[3])
    if dx < -map_width / 2:
        return (bounds[0] + map_width, bounds[1] + map_width, bounds[2], bounds[3])
    return bounds


def get_country_focus_region(country_id, map_data, id_to_province=None, loop_map=False,
                             map_width=None, province_bounds=None):
    """Return ((center_x, center_y), width, height) framing a country's main territory.

    Uses owned provinces (falling back to cores) and groups adjacent provinces so
    contiguous territory and nearby island clusters stay together while distant
    tiny overseas outposts do not force world-scale zoom.
    """
    def _has_geometry(province):
        return (province_bounds is not None and province_bounds(province) is not None) or bool(province.get("center"))

    tiles = [province for province in map_data.values()
             if province.get("owner") == country_id and _has_geometry(province)]
    if not tiles:
        tiles = [province for province in map_data.values()
                 if country_id in province.get("cores", ()) and _has_geometry(province)]
    if not tiles:
        return None

    tile_ids = {province["id"] for province in tiles if "id" in province}
    by_id = id_to_province or {province["id"]: province for province in tiles if "id" in province}
    visited = set()
    components = []
    for province in tiles:
        pid = province.get("id")
        if pid is not None and pid in visited:
            continue
        if pid is not None:
            visited.add(pid)
        queue = collections.deque([province])
        component = []
        while queue:
            curr = queue.popleft()
            component.append(curr)
            for neighbor_id in curr.get("neighbors", ()):
                if neighbor_id in tile_ids and neighbor_id not in visited:
                    neighbor = by_id.get(neighbor_id)
                    if neighbor is not None:
                        visited.add(neighbor_id)
                        queue.append(neighbor)
        components.append(component)

    components.sort(key=len, reverse=True)
    main_center = get_average_province_center(components[0], loop_map, map_width)
    if main_center is not None:
        anchor_x = main_center[0]
    else:
        first_box = province_bounds(components[0][0])
        anchor_x = (first_box[0] + first_box[1]) / 2

    def _tile_box(province):
        box = province_bounds(province) if province_bounds is not None else None
        if box is None:
            cx, cy = province["center"]
            box = (cx, cx + 1, cy, cy + 1)
        return _unwrap_bounds(box, anchor_x, loop_map, map_width)

    comp_boxes = []
    for component in components:
        boxes = [_tile_box(province) for province in component]
        comp_boxes.append((
            len(component),
            (min(b[0] for b in boxes), max(b[1] for b in boxes),
             min(b[2] for b in boxes), max(b[3] for b in boxes)),
        ))

    frame_box = comp_boxes[0][1]
    remaining = comp_boxes[1:]
    total_tiles = len(tiles)
    changed = True
    while changed and remaining:
        changed = False
        remaining.sort(key=lambda item: _rect_gap(frame_box, item[1]))
        span = max(frame_box[1] - frame_box[0], frame_box[3] - frame_box[2], 40)
        kept = []
        for count, comp_box in remaining:
            if count / total_tiles >= 0.15 or _rect_gap(frame_box, comp_box) <= max(120, span * 0.6):
                frame_box = (
                    min(frame_box[0], comp_box[0]),
                    max(frame_box[1], comp_box[1]),
                    min(frame_box[2], comp_box[2]),
                    max(frame_box[3], comp_box[3]),
                )
                changed = True
            else:
                kept.append((count, comp_box))
        remaining = kept

    center_x = (frame_box[0] + frame_box[1]) / 2
    if loop_map and map_width:
        center_x %= map_width
    center_y = (frame_box[2] + frame_box[3]) / 2
    return (center_x, center_y), max(1, frame_box[1] - frame_box[0]), max(1, frame_box[3] - frame_box[2])


def is_water_province(province):
    """Shorthand to check if a province is a water tile."""
    return province.get("terrain") in c.WATER_TERRAINS


def is_sea_province(province):
    """A water tile units can sail; lakes are water no unit can enter."""
    return is_water_province(province) and province.get("terrain") != "lakes"


def get_wrapped_x(x1, x2, map_w, loop_map):
    """Returns the modified x2 to account for shortest map wrap distance."""
    if loop_map:
        dx = x2 - x1
        if dx > map_w / 2: return x2 - map_w
        elif dx < -map_w / 2: return x2 + map_w
    return x2


def _province_at_pixel(id_map, map_data, x, y):
    color = id_map.get_at((x, y))
    return map_data.get((color.r, color.g, color.b))


def get_clicked_province(mouse_pos, context):
    """Resolve a screen position to the province painted at that map pixel."""
    world_state = world_for(context)
    mx, my = mouse_pos
    cam = context.camera
    wx = (mx / cam.zoom) + cam.pos.x
    if world_state.loop_map:
        wx %= world_state.map_w
    wy = ((my - context.top_ui_height) / (cam.zoom * cam.tilt_factor)) + cam.pos.y
    
    if 0 <= wy < world_state.map_h:
        safe_x = max(0, min(int(wx), world_state.map_w - 1))
        safe_y = max(0, min(int(wy), world_state.map_h - 1))
        return _province_at_pixel(context.id_map, world_state.map_data, safe_x, safe_y)
    return None


def world_to_screen(world_pos, context, offset=0):
    """Converts world map coordinates to screen pixel coordinates."""
    cam = context.camera
    sx = (world_pos[0] + offset - cam.pos.x) * cam.zoom
    sy = (world_pos[1] - cam.pos.y) * cam.zoom * cam.tilt_factor + context.top_ui_height
    return sx, sy


# --- States and their cities ---

# A state is only its name. Its provinces are the ones carrying that name, and
# they may be split between owners once war moves the borders.
# A land state and its city share the name in "state". Positive "victory_points"
# identify the city province. The map editor places cities, which stay fixed
# during the game.

# (first province of the map, {state: city province}, {state: province count},
# {state: [province]}). States and cities never change in a game, so the index
# lives until another map is loaded.
_state_index = (None, {}, {}, {})


def get_state_provinces(context, state):
    """Every province of the named state, or [] for no state."""
    if not state:
        return []
    return list(_index(context)[3].get(state, ()))


def _index(context):
    global _state_index
    map_data = world_for(context).map_data
    first = next(iter(map_data.values()), None)
    if _state_index[0] is not first:
        cities, sizes, members = {}, {}, {}
        for province in map_data.values():
            state = province.get("state")
            if state:
                sizes[state] = sizes.get(state, 0) + 1
                members.setdefault(state, []).append(province)
                if get_victory_points(province):
                    cities[state] = province
        _state_index = (first, cities, sizes, members)
    return _state_index


def get_cities(context):
    """{state: its city province} for every state with a city."""
    return _index(context)[1]


def get_state_size(context, state):
    """How many provinces the named state has."""
    return _index(context)[2].get(state, 0)


def get_state_city(context, state):
    """The city province of the named state, or None."""
    return get_cities(context).get(state) if state else None


def get_capital_states(nation_data):
    """{state: the countries that name it as their capital} ("capital" on a country's
    record); each one's city is drawn as a star while one of them holds it."""
    capitals = {}
    for country, record in nation_data.items():
        if isinstance(record, dict) and record.get("capital"):
            capitals.setdefault(record["capital"], set()).add(country)
    return capitals


def star_points(x, y, radius):
    """The corners of a five-pointed star around (x, y), first point up: a capital's marker."""
    inner = radius * 0.45
    return [(x + r * math.sin(i * math.pi / 5), y - r * math.cos(i * math.pi / 5))
            for i, r in enumerate((radius, inner) * 5)]


def get_victory_points(province):
    """A city province's victory points; 0 for any other province."""
    return max(0, province.get("victory_points", 0)) if province.get("state") else 0
