"""Draw unit orders as opaque, rounded paths in map coordinates."""

import math

import pygame

from data import queries
from ui.rendering import province_pixels


MOVE_COLOR = (205, 174, 76)
ARMY_MOVE_COLOR = (101, 193, 117)
ATTACK_COLOR = (213, 96, 83)
NAVAL_MOVE_COLOR = (100, 180, 186)
WITHDRAW_COLOR = (146, 164, 100)
OUTLINE_COLOR = (31, 28, 24)
PROGRESS_BORDER_COLOR = (248, 244, 225)

_MAX_TURN_RADIUS = 24
_ROUTE_CACHE_LIMIT = 512


def _order_color(map_screen, unit, origin, target, order):
    nation_data = map_screen.world.nation_data
    side = queries.get_unit_combat_owner(unit)
    viewer = map_screen.session.player_country
    hostile_land = not queries.is_water_province(target) and queries.is_hostile_territory(
        side, target.get("owner"), nation_data)
    if hostile_land or (queries.is_province_visible(map_screen, target["id"])
                        and queries.unit_attacks_across(map_screen, unit, target)):
        return ATTACK_COLOR
    if ((side == viewer or queries.is_province_visible(map_screen, origin["id"]))
            and _under_attack(map_screen, origin, side, nation_data)
            and queries.can_unit_move_step(unit, origin, target, nation_data, context=map_screen)
            and not queries.move_route_enters_combat(map_screen, unit, origin, path=order["path"], viewer=viewer)):
        return WITHDRAW_COLOR
    if queries.is_water_province(origin) or queries.is_water_province(target):
        return NAVAL_MOVE_COLOR
    return ARMY_MOVE_COLOR if order.get("source") == "army" else MOVE_COLOR


def _under_attack(map_screen, origin, side, nation_data):
    if queries.is_nation_in_combat_here(side, origin, nation_data):
        return True
    return any(queries.are_at_war(side, queries.get_unit_combat_owner(attacker), nation_data)
               for attacker, _ in queries.attackers_of(map_screen, origin))


def _point_in_route(point, pixels, loop_map, slots):
    width, height = pixels.slots.shape
    x, y = math.floor(point.x), math.floor(point.y)
    if loop_map:
        x %= width
    return 0 <= x < width and 0 <= y < height and pixels.slots[x, y] in slots


def _round_turn(before, corner, after, pixels, loop_map, slots):
    incoming, outgoing = corner - before, after - corner
    if not incoming or not outgoing:
        return (corner,)
    if abs(incoming.cross(outgoing)) < 1e-6 and incoming.dot(outgoing) > 0:
        return (corner,)
    radius = min(_MAX_TURN_RADIUS, incoming.length() * 0.33, outgoing.length() * 0.33)
    incoming = incoming.normalize()
    outgoing = outgoing.normalize()
    while radius >= 0.5:
        start = corner - incoming * radius
        end = corner + outgoing * radius
        half_samples = max(4, math.ceil(radius))
        samples = []
        for i in range(2 * half_samples + 1):
            t = i / (2 * half_samples)
            samples.append(start.lerp(corner, t).lerp(corner.lerp(end, t), t))
        if all(_point_in_route(point, pixels, loop_map, slots) for point in samples):
            return tuple(samples)
        # Tight turns near a coast or an unrelated province stay close to the waypoint.
        radius *= 0.5
    return (corner,)


def _route_legs(map_screen, nodes):
    pixels = province_pixels.for_id_map(map_screen.id_map)
    world = map_screen.world
    cache = getattr(map_screen, "_movement_arrow_curves", None)
    if cache is None or cache[0] is not pixels or cache[1] != world.loop_map:
        cache = map_screen._movement_arrow_curves = (pixels, world.loop_map, {})
    routes = cache[2]
    key = tuple(node["id"] for node in nodes)
    if key in routes:
        return routes[key]
    if len(routes) >= _ROUTE_CACHE_LIMIT:
        routes.clear()

    points = []
    for node in nodes:
        point = pygame.Vector2(node["center"])
        if points and world.loop_map:
            previous_x = points[-1].x
            wrapped_x = previous_x % world.map_w
            point.x = queries.get_wrapped_x(wrapped_x, point.x, world.map_w, True) + previous_x - wrapped_x
        points.append(point)
    slots = [pixels.slot_for(node["map_color"]) for node in nodes]
    turns = [(points[0],)]
    for i in range(1, len(points) - 1):
        allowed = {slot for slot in slots[i - 1:i + 2] if slot is not None}
        turns.append(_round_turn(points[i - 1], points[i], points[i + 1], pixels, world.loop_map, allowed))
    turns.append((points[-1],))

    # The midpoint of each rounded turn is the waypoint for fog and progress purposes.
    legs = tuple(a[len(a) // 2:] + b[:len(b) // 2 + 1] for a, b in zip(turns, turns[1:]))
    routes[key] = legs
    return legs


def _point_along(points, fraction):
    pairs = tuple(zip(points, points[1:]))
    lengths = [a.distance_to(b) for a, b in pairs]
    distance = sum(lengths) * fraction
    for (a, b), length in zip(pairs, lengths):
        if length and distance <= length:
            return a.lerp(b, distance / length)
        distance -= length
    return points[-1]


def _visible_runs(legs, visible):
    runs = []
    run = []
    for i, leg in enumerate(legs):
        if visible(i):
            run.extend(leg[bool(run):])
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return runs


def _normal(a, b):
    tangent = (b - a).normalize()
    return pygame.Vector2(-tangent.y, tangent.x)


def _trim_for_head(points, width):
    """End the shaft at the head's base, measured along the curve."""
    lengths = [a.distance_to(b) for a, b in zip(points, points[1:])]
    remaining = min(width * 2.3, sum(lengths) * 0.7)
    tip = points[-1]
    for i in range(len(lengths) - 1, -1, -1):
        if remaining <= lengths[i]:
            base = points[i + 1].lerp(points[i], remaining / lengths[i])
            shaft = points[:i + 1]
            if shaft[-1].distance_squared_to(base) <= 1e-8:
                shaft.pop()
            if shaft and (base - shaft[-1]).dot(tip - base) > 0:
                break
            # On a tight reversal, keep the head on its final approach.
            shaft = points[:-1]
            base = tip.lerp(shaft[-1], 0.7)
            break
        remaining -= lengths[i]
    wing = _normal(shaft[-1], base) * (width * 1.15)
    return shaft + [base], (tip, base + wing, base - wing)


def _draw_shape(surface, points, color, width, has_head):
    """Paint the shaft and head into one silhouette before outlining it."""
    route = [points[0]]
    for point in points[1:]:
        if point.distance_squared_to(route[-1]) > 1e-8:
            route.append(point)
    if len(route) < 2:
        return

    shaft, head = _trim_for_head(route, width) if has_head else (route, ())
    border = max(1, round(width / 8))
    padding = math.ceil(width * 1.15) + border + 2
    left = math.floor(min(p.x for p in route)) - padding
    top = math.floor(min(p.y for p in route)) - padding
    right = math.ceil(max(p.x for p in route)) + padding
    bottom = math.ceil(max(p.y for p in route)) + padding
    bounds = pygame.Rect(left, top, right - left, bottom - top)
    bounds = bounds.clip(surface.get_clip().inflate(border * 2, border * 2))
    if not bounds:
        return

    fill = pygame.Surface(bounds.size, pygame.SRCALPHA)
    offset = pygame.Vector2(bounds.topleft)
    shaft = [p - offset for p in shaft]
    half_width = width / 2
    for a, b in zip(shaft, shaft[1:]):
        side = _normal(a, b) * half_width
        pygame.draw.polygon(fill, color, (a + side, b + side, b - side, a - side))
    for point in shaft[1:-1]:
        pygame.draw.circle(fill, color, point, half_width)
    if head:
        pygame.draw.polygon(fill, color, [p - offset for p in head])

    silhouette = pygame.mask.from_surface(fill)
    outline = silhouette.copy()
    for y in range(-border, border + 1):
        for x in range(-border, border + 1):
            if 0 < x * x + y * y <= border * border:
                outline.draw(silhouette, (x, y))
    surface.blit(outline.to_surface(setcolor=OUTLINE_COLOR, unsetcolor=(0, 0, 0, 0)), bounds)
    surface.blit(fill, bounds)


def draw(surface, map_screen, unit, origin, *, force_visible=False):
    """Draw the visible parts of the unit's route, with one destination arrowhead."""
    order = unit.get("order")
    if not isinstance(order, dict) or order.get("type") != "MOVE":
        return
    path = tuple(order.get("path", ()))
    if not path:
        return
    world = map_screen.world
    nodes = [origin]
    for province_id in path:
        node = world.id_to_province.get(province_id)
        if not node or not node.get("center"):
            break
        nodes.append(node)
    if len(nodes) < 2 or not origin.get("center"):
        return

    allowed = map_screen.visible_provinces
    if not force_visible and allowed is not None:
        allowed = allowed | (map_screen.partial_visible_provinces or set())

    def visible(i):
        return (force_visible or allowed is None
                or nodes[i]["id"] in allowed or nodes[i + 1]["id"] in allowed)

    legs = _route_legs(map_screen, nodes)
    runs = _visible_runs(legs, visible)
    if not runs:
        return
    color = _order_color(map_screen, unit, origin, nodes[1], order)
    width = max(3, min(18, round(4 * map_screen.camera.zoom)))
    clip = surface.get_clip().inflate(width * 6, width * 6)
    progress = queries.move_progress(unit)
    point = _point_along(legs[0], progress) if progress > 0 and visible(0) else None

    for run_index, run in enumerate(runs):
        screen_points = [pygame.Vector2(queries.world_to_screen(p, map_screen)) for p in run]
        bounds_x = [p.x for p in screen_points]
        if world.loop_map:
            span = world.map_w * map_screen.camera.zoom
            copies = range(math.ceil((clip.left - max(bounds_x)) / span),
                           math.floor((clip.right - min(bounds_x)) / span) + 1)
        else:
            span = 0
            copies = range(1) if max(bounds_x) >= clip.left and min(bounds_x) <= clip.right else ()
        if max(p.y for p in screen_points) < clip.top or min(p.y for p in screen_points) > clip.bottom:
            continue
        for copy in copies:
            shift = pygame.Vector2(copy * span, 0)
            points = [p + shift for p in screen_points]
            has_head = run_index == len(runs) - 1 and visible(len(legs) - 1)
            _draw_shape(surface, points, color, width, has_head)
            if run_index == 0 and point is not None:
                pos = pygame.Vector2(queries.world_to_screen(point, map_screen)) + shift
                radius = max(2, width // 2)
                pygame.draw.circle(surface, PROGRESS_BORDER_COLOR, pos, radius + 1)
                pygame.draw.circle(surface, color, pos, radius)
