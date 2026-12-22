"""The national focus board for players and spectators."""

from dataclasses import dataclass, field
from functools import cache
from itertools import product

import pygame

import data.constants as c
from data import queries
from map_logic import focus_trees, scenario_options
from ui.navigation.screen import LiveMapScreen
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.text_utils import render_inline_text, wrap_text


MARGIN = 22
GAP = 18
BOARD_TOP = 106
DETAIL_SIZE = (540, 520)
DETAIL_CLOSE_SIZE = 28
DETAIL_DRAG_THRESHOLD = 6
DETAIL_ACTION_SIZE = (155, 34)
DETAIL_LINE_GAP = 4
DETAIL_BLOCK_GAP = 8
DETAIL_SECTION_GAP = 10
DETAIL_INDENT = 10
DETAIL_SCROLLBAR_WIDTH = 15
DETAIL_SCROLLBAR_MARGIN = 8
DETAIL_WARNING_COLOR = c.UI_COLORS["pink"][1]
NODE_SIZE = (164, 54)
NODE_STEP = (196, 96)
LINK_COLOR = (127, 145, 161)
LINK_ARROW_LENGTH = 10
LINK_ARROW_HALF_WIDTH = 5
LINK_DASH = (4, 4)  # Dash and gap of a "Require Any" prerequisite's dotted line.
LINK_TRACK_STEP = 8
LINK_VERTICAL_TRACK_LIFT = 10
LINK_CROSSING_GAP = 4  # Half the gap in the interrupted line.
# The details window is a little brighter than the board, and its dividers brighter again.
DETAIL_COLOR = ui_elements.lighten(c.FOCUS_TREE_BOARD_COLOR, 16)
DETAIL_DIVIDER_COLOR = ui_elements.lighten(c.FOCUS_TREE_BOARD_COLOR, 40)
EXCLUSIVE_ARROW_COLOR = c.COLOR_SUCCESS_GREEN
EXCLUSIVE_MARK_COLOR = c.UI_COLORS["red"][1]
EXCLUSIVE_MARK_RADIUS = 8
EXCLUSIVE_MARK_GAP = 10  # From the middle of the link to the base of each middle arrow.
CHOSEN_STATES = ("queued", "active", "completed")
STATUS_COLORS = {
    "available": "blue",
    "queued": "orange",
    "active": "orange",
    "completed": "green",
    "locked": "grey",
}


def _draw_arrow(surface, color, tip, direction):
    """An arrowhead with its tip at `tip`, pointing along the unit vector `direction`."""
    tip = pygame.Vector2(tip)
    base = tip - direction * LINK_ARROW_LENGTH
    wing = pygame.Vector2(-direction.y, direction.x) * LINK_ARROW_HALF_WIDTH
    pygame.draw.polygon(surface, color, (tip, base + wing, base - wing))


def _exclusion_edges(first, second):
    """Facing edges for the line between two mutually exclusive focuses."""
    if first.right < second.left:
        return first.midright, second.midleft
    if second.right < first.left:
        return first.midleft, second.midright
    if first.bottom < second.top:
        return first.midbottom, second.midtop
    if second.bottom < first.top:
        return first.midtop, second.midbottom
    return None


def _draw_exclusion(surface, first, second, first_chosen, second_chosen):
    """Show both choices until one focus is chosen, then point into that focus."""
    edges = _exclusion_edges(first, second)
    if edges is None:
        return
    start, end = map(pygame.Vector2, edges)
    length = start.distance_to(end)
    if length <= 2 * LINK_ARROW_LENGTH:
        return
    direction = (end - start).normalize()
    pygame.draw.line(surface, LINK_COLOR, start, end, 2)
    undecided = not first_chosen and not second_chosen
    if first_chosen or undecided:
        _draw_arrow(surface, EXCLUSIVE_ARROW_COLOR, start + direction, -direction)
    if second_chosen or undecided:
        _draw_arrow(surface, EXCLUSIVE_ARROW_COLOR, end - direction, direction)

    middle = (start + end) / 2
    reach = EXCLUSIVE_MARK_GAP + LINK_ARROW_LENGTH
    if undecided and length >= 2 * (LINK_ARROW_LENGTH + reach):
        _draw_arrow(surface, EXCLUSIVE_ARROW_COLOR, middle - direction * reach, -direction)
        _draw_arrow(surface, EXCLUSIVE_ARROW_COLOR, middle + direction * reach, direction)
    if undecided and length >= 2 * (LINK_ARROW_LENGTH + EXCLUSIVE_MARK_RADIUS):
        pygame.draw.circle(surface, c.FOCUS_TREE_BOARD_COLOR, middle, EXCLUSIVE_MARK_RADIUS)
        mark = fonts.get_size(18, bold=True).render("!", True, EXCLUSIVE_MARK_COLOR)
        surface.blit(mark, mark.get_rect(center=middle))


@dataclass(frozen=True)
class _LinkSegment:
    axis: int
    track: int
    low: int
    high: int

    def point(self, position):
        return (self.track, position) if self.axis else (position, self.track)

    def contains(self, point):
        return point[1 - self.axis] == self.track and self.low <= point[self.axis] <= self.high


@dataclass
class _FocusLink:
    source_id: str
    focus_id: str
    style: str
    path: tuple
    segments: tuple
    gaps: dict = field(default_factory=dict)


def _focus_paths(source, focus, lanes, detour_bounds):
    """Leave the bottom downward and enter the top downward, even for links going up a row."""
    start_x, start_y = source.midbottom
    end_x, end_y = focus.midtop
    first_track = start_y + LINK_TRACK_STEP
    last_track = end_y - LINK_ARROW_LENGTH - 2
    preferred = (start_y + end_y) // 2 - LINK_VERTICAL_TRACK_LIFT
    tracks = (preferred, preferred - LINK_TRACK_STEP, preferred + LINK_TRACK_STEP, first_track, last_track)

    if first_track <= last_track:
        if start_x == end_x:
            yield ((start_x, start_y), (end_x, end_y))
        else:
            for track in dict.fromkeys(tracks):
                if first_track <= track <= last_track:
                    yield ((start_x, start_y), (start_x, track), (end_x, track), (end_x, end_y))

    # A detour uses the row gaps at both ends and a vertical lane between columns.
    lower, upper = sorted((start_x, end_x))
    nearby_lanes = sorted(lanes, key=lambda x: (max(lower - x, x - upper, 0),
                                               abs(2 * x - lower - upper), x))
    shifts = (0, LINK_TRACK_STEP, 2 * LINK_TRACK_STEP, LINK_TRACK_STEP // 2)
    top, bottom = detour_bounds
    exits = [first_track + shift for shift in shifts if first_track + shift <= bottom]
    entries = [last_track - shift for shift in shifts if last_track - shift >= top]
    tracks = [(leave, enter) for leave, enter in product(exits, entries) if start_y >= end_y or leave < enter]
    for lane in nearby_lanes:
        for leave, enter in tracks:
            yield ((start_x, start_y), (start_x, leave), (lane, leave),
                   (lane, enter), (end_x, enter), (end_x, end_y))


def _link_segments(path):
    segments = []
    for start, end in zip(path, path[1:]):
        if start != end:
            axis = int(start[0] == end[0])
            low, high = sorted((start[axis], end[axis]))
            segments.append(_LinkSegment(axis, start[1 - axis], low, high))
    return tuple(segments)


def _link_crossing(first, second, shared_endpoint=False):
    if first.axis == second.axis:
        return None
    point = first.point(second.track)
    if not first.contains(point) or not second.contains(point):
        return None
    if shared_endpoint and any(point[piece.axis] in (piece.low, piece.high) for piece in (first, second)):
        return None  # Keep junctions on paths that share a focus edge.
    return point


def _segment_cost(segment, earlier_segments, obstacles):
    start, end = segment.point(segment.low), segment.point(segment.high)
    blocked = sum(bool(rect.clipline(start, end)) for rect in obstacles)
    overlaps = crossings = 0
    for other, shared_endpoint, same_style in earlier_segments:
        if segment.axis == other.axis:
            # Solid and dotted branches can share the vertical stem at a focus edge.
            may_share_track = shared_endpoint and (same_style or segment.axis == 1)
            if (not may_share_track and abs(segment.track - other.track) < LINK_TRACK_STEP
                    and max(segment.low, other.low) <= min(segment.high, other.high)):
                overlaps += 1
        elif _link_crossing(segment, other, shared_endpoint) is not None:
            crossings += 1
    return blocked, overlaps, crossings


def _mark_link_crossings(link, other, shared_endpoint):
    def gap_preference(segment, point):
        position = point[segment.axis]
        room = min(position - segment.low, segment.high - position)
        # Prefer a break on a straight segment. If both are straight, break the horizontal one.
        return (room < LINK_CROSSING_GAP, segment.axis)

    for segment in link.segments:
        for previous in other.segments:
            point = _link_crossing(segment, previous, shared_endpoint)
            if point is None:
                continue
            cut = min(((link, segment), (other, previous)), key=lambda pair: gap_preference(pair[1], point))[0]
            for piece in cut.segments:
                if piece.contains(point):
                    cut.gaps.setdefault(piece, set()).add(point[piece.axis])


def _route_focus_links(tree, rects):
    connections = []
    for focus_id, node in tree.items():
        prerequisites = node.get("prerequisites", [])
        style = focus_trees.prerequisite_mode(node) if len(prerequisites) > 1 else "all"
        connections.extend((source_id, focus_id, style) for source_id in prerequisites)

    def branches_across_row(connection):
        source, focus = (rects[key] for key in connection[:2])
        return source.centerx != focus.centerx and focus.top - source.top == NODE_STEP[1]

    # Give the upper track to the outgoing branch where it meets an incoming turn.
    departure_columns = {(rects[source_id].centerx, rects[focus_id].top)
                         for source_id, focus_id, style in connections
                         if branches_across_row((source_id, focus_id, style))}
    connections.sort(key=lambda connection: branches_across_row(connection)
                     and rects[connection[1]].midtop in departure_columns)

    if not connections:
        return []

    lanes = {x for rect in rects.values()
             for x in (rect.left - LINK_TRACK_STEP, rect.right + LINK_TRACK_STEP)}
    detour_bounds = (min(0, min(rect.top for rect in rects.values())) - GAP + 2,
                     max(rect.bottom for rect in rects.values()) + GAP - 2)
    links = []
    for source_id, focus_id, style in connections:
        earlier_links = [(link, link.source_id == source_id or link.focus_id == focus_id) for link in links]
        earlier_segments = [(segment, shared, link.style == style)
                            for link, shared in earlier_links for segment in link.segments]
        obstacles = [rect for key, rect in rects.items() if key not in (source_id, focus_id)]

        @cache
        def segment_cost(segment):
            return _segment_cost(segment, earlier_segments, obstacles)

        best_cost = None
        for path in _focus_paths(rects[source_id], rects[focus_id], lanes, detour_bounds):
            segments = _link_segments(path)
            cost = tuple(sum(counts) for counts in zip(*(segment_cost(segment) for segment in segments)))
            if best_cost is None or cost < best_cost:
                best_path, best_segments, best_cost = path, segments, cost
            if cost == (0, 0, 0):
                break
        link = _FocusLink(source_id, focus_id, style, best_path, best_segments)
        for other, shared in earlier_links:
            _mark_link_crossings(link, other, shared)
        links.append(link)
    return links


def _draw_focus_link(surface, link, offset):
    dash, gap = LINK_DASH
    period = dash + gap
    for segment in link.segments:
        start = segment.low
        gaps = sorted(link.gaps.get(segment, ()))
        for crossing in (*gaps, segment.high + LINK_CROSSING_GAP):
            end = crossing - LINK_CROSSING_GAP
            if end > start:
                if link.style == "any":
                    # Keep dashes aligned on a shared track, including on either side of a gap.
                    for position in range(start - start % period, end, period):
                        dash_start, dash_end = max(start, position), min(position + dash, end)
                        if dash_end > dash_start:
                            pygame.draw.line(surface, LINK_COLOR, offset + segment.point(dash_start),
                                             offset + segment.point(dash_end), 2)
                else:
                    pygame.draw.line(surface, LINK_COLOR, offset + segment.point(start),
                                     offset + segment.point(end), 2)
            start = max(start, crossing + LINK_CROSSING_GAP)

    _draw_arrow(surface, LINK_COLOR, offset + link.path[-1], pygame.Vector2(0, 1))


class FocusTreeScreen(LiveMapScreen):
    back_state = "MAP"
    title_y = c.TOP_UI_HEIGHT + 2
    selected = None

    def on_enter(self, app, previous):
        # The Politics and Diplomacy panels open the tree of the country they show.
        map_screen = app.states["MAP"]
        panel = previous if previous in (app.states["POLITICS"], app.states["DIPLOMACY"]) else None
        self.back_state = panel.STATE if panel else "MAP"
        self.open_board(map_screen, panel.country_id if panel else map_screen.session.player_country)

    def open_board(self, map_screen, country_id):
        self.attach_live_map(map_screen)
        self.country_id = country_id
        self.done = False
        self.next_state = None
        self.selected = None
        self.details = None
        self.cancel_active_drags()
        self.pan_x.value = self.pan_y.value = 0
        self.details_scroll.value = 0
        self.refresh_ui()
        self.pan_x.value = self.pan_x.limit // 2
        self._position_nodes()

    @property
    def pan_x(self):
        return self.scroll_state("board_x", "x")

    @property
    def pan_y(self):
        return self.scroll_state("board_y")

    @property
    def details_scroll(self):
        return self.scroll_state("details")

    @property
    def reserved_keys(self):
        return (pygame.K_ESCAPE,) if self.selected is not None else ()

    def get_title(self):
        return f"Focus Tree · {queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data)}"

    def can_select(self):
        session = self.map_screen.session
        return (self.country_id == session.player_country
                and not self.live_content_busy and not session.selection_mode)

    def board_data(self):
        world = self.map_screen.world
        return (focus_trees.tree_for(world, self.country_id),
                focus_trees.progress_for(world, self.country_id), True)

    def refresh_ui(self):
        self.tree, self.progress, show_status = self.board_data()
        self.back_button = ui_elements.make_back_button(self.exit_screen, style="map")
        self.elements = [self.back_button]
        self.board = pygame.Rect(MARGIN, BOARD_TOP, c.SCREEN_WIDTH - 2 * MARGIN,
                                 c.SCREEN_HEIGHT - BOARD_TOP - MARGIN)
        self.pan_x.content_rect = self.pan_y.content_rect = self.board
        self.positions = {key: node.get("position", [index % 3, index // 3])
                          for index, (key, node) in enumerate(self.tree.items())}
        self._set_board_bounds()
        world = self.map_screen.world
        self.states = {key: focus_trees.node_status(self.tree, self.progress, key, world=world, country_id=self.country_id)
                       if show_status else ("hidden", "")
                       for key in self.tree}
        if self.selected not in self.tree:
            self.selected = None
        self._node_buttons()
        rects = {key: pygame.Rect((x * NODE_STEP[0], y * NODE_STEP[1]), NODE_SIZE)
                 for key, (x, y) in self.positions.items()}
        self.focus_links = _route_focus_links(self.tree, rects)
        self.exclusion_pairs = sorted({tuple(sorted((key, other))) for key, node in self.tree.items()
                                       for other in node.get("exclusive", []) if other in rects})
        self._detail_panel()

    def _set_board_bounds(self):
        first_column = min((xy[0] for xy in self.positions.values()), default=0)
        first_row = min((xy[1] for xy in self.positions.values()), default=0)
        self.board_origin = (first_column, min(0, first_row))
        for axis, scroll in enumerate((self.pan_x, self.pan_y)):
            max_pos = max((xy[axis] for xy in self.positions.values()), default=0)
            span = (max_pos - self.board_origin[axis]) * NODE_STEP[axis] + NODE_SIZE[axis] + 2 * GAP
            if axis == 0:
                self.board_inset_x = GAP + max(0, (self.board.width - span) // 2)
            scroll.limit = min(0, self.board.size[axis] - span)
            scroll.value = max(scroll.limit, min(0, scroll.value))

    def _node_buttons(self):
        self.nodes = {}
        for node_id, node in self.tree.items():
            state, _ = self.states[node_id]
            color = STATUS_COLORS.get(state, "blue")
            button = ui_elements.Button(0, 0, NODE_SIZE, color, node["name"],
                                        lambda key=node_id: self.select(key), font_preset="small")
            button.fit_text = True
            button.is_selected = node_id == self.selected
            button.click_guard = self.content_hover_guard(self.pan_x)
            self.nodes[node_id] = button
            self.elements.append(button)
        self._position_nodes()

    def _board_offset(self):
        column, row = self.board_origin
        return (self.board.x + self.board_inset_x - column * NODE_STEP[0] + self.pan_x.value,
                self.board.y + GAP - row * NODE_STEP[1] + self.pan_y.value)

    def _position_nodes(self):
        offset_x, offset_y = self._board_offset()
        for node_id, button in self.nodes.items():
            x, y = self.positions[node_id]
            button.rect.topleft = (offset_x + x * NODE_STEP[0], offset_y + y * NODE_STEP[1])

    def select(self, node_id):
        self.cancel_active_drags()
        self._cancel_pressed_elements()
        self.selected = node_id
        self.details_scroll.value = 0
        self.refresh_ui()

    def close_details(self):
        self.cancel_active_drags()
        self.selected = None
        self.refresh_ui()

    def cancel_active_drags(self):
        super().cancel_active_drags()
        self.details_drag_offset = None
        self.details_dragging = False

    def handle_back_key(self):
        if self.selected is None:
            super().handle_back_key()
        else:
            self.close_details()

    def _detail_scrollbar_x(self):
        return self.details_scroll.content_rect.right + DETAIL_SCROLLBAR_MARGIN

    def _detail_screen_bounds(self):
        return pygame.Rect(0, c.TOP_UI_HEIGHT, c.SCREEN_WIDTH, c.SCREEN_HEIGHT - c.TOP_UI_HEIGHT)

    def _detail_panel(self):
        self.detail_items = []
        self.detail_buttons = []
        scroll = self.details_scroll
        if self.selected is None:
            self.details = None
            self.details_drag_offset = None
            self.details_dragging = False
            scroll.limit = 0
            scroll.content_rect = scroll.track = scroll.handle = None
            return
        node = self.tree[self.selected]
        state, reason = self.states[self.selected]
        width = min(DETAIL_SIZE[0], self.board.width - 2 * GAP)
        height = min(DETAIL_SIZE[1], self.board.height - 2 * GAP)
        center = self.details.center if self.details is not None else self.board.center
        self.details = pygame.Rect(0, 0, width, height)
        self.details.center = center
        self.details.clamp_ip(self._detail_screen_bounds())
        right = self.details.right - GAP
        bottom = self.details.bottom - GAP
        self.detail_buttons.append(ui_elements.HudButton(right - DETAIL_CLOSE_SIZE, self.details.top + GAP // 2,
                                                         (DETAIL_CLOSE_SIZE, DETAIL_CLOSE_SIZE), "×",
                                                         self.close_details, sound_kind="back"))
        if state in ("available", "queued") and self.can_select():
            undo = state == "queued"
            bottom -= DETAIL_ACTION_SIZE[1]
            self.detail_buttons.append(ui_elements.Button(right - DETAIL_ACTION_SIZE[0], bottom,
                                                          DETAIL_ACTION_SIZE, "orange" if undo else "blue",
                                                          "Undo Selection" if undo else "Start Focus", self.change_focus))
            bottom -= GAP
        self.elements.extend(self.detail_buttons)
        left, top = self.details.x + GAP, self.details.y + GAP
        content_right = right - DETAIL_CLOSE_SIZE - DETAIL_SCROLLBAR_WIDTH - DETAIL_SCROLLBAR_MARGIN
        scroll.content_rect = pygame.Rect(left, top, content_right - left, bottom - top)

        world = self.map_screen.world
        title_font = fonts.get_size(22, bold=True)
        section_font = fonts.get_size(16, bold=True)
        body_font = fonts.get("normal")
        small_font = fonts.get("small")
        wrap_width = scroll.content_rect.width
        cursor_y = 0

        def add_lines(text, font, color, *, x_offset=0, gap=DETAIL_LINE_GAP):
            nonlocal cursor_y
            lines = wrap_text(text, font, max(1, wrap_width - x_offset))
            step = font.get_linesize() + gap
            for line in lines:
                if line:
                    self.detail_items.append((x_offset, cursor_y, font.render(line, True, color)))
                cursor_y += step
            return len(lines) * step - gap if lines else 0

        def add_divider():
            nonlocal cursor_y
            cursor_y += 4
            divider = pygame.Surface((wrap_width, 2))
            divider.fill(DETAIL_DIVIDER_COLOR)
            self.detail_items.append((0, cursor_y, divider))
            cursor_y += 2 + DETAIL_BLOCK_GAP

        def add_pair(label, value, value_color=c.UI_TEXT_BRIGHT, *, font=body_font):
            nonlocal cursor_y
            label_surf = font.render(label, True, c.UI_TEXT_DIM)
            value_surf = font.render(value, True, value_color)
            if label_surf.get_width() + value_surf.get_width() <= wrap_width:
                height = max(label_surf.get_height(), value_surf.get_height())
                row = pygame.Surface((label_surf.get_width() + value_surf.get_width(), height), pygame.SRCALPHA)
                row.blit(label_surf, (0, 0))
                row.blit(value_surf, (label_surf.get_width(), 0))
                self.detail_items.append((0, cursor_y, row))
                cursor_y += font.get_linesize() + DETAIL_LINE_GAP
            else:
                add_lines(f"{label}{value}", font, value_color)

        def add_section_heading(title, color=c.UI_TEXT_DIM):
            nonlocal cursor_y
            cursor_y += DETAIL_SECTION_GAP - DETAIL_LINE_GAP
            add_lines(title, section_font, color, gap=2)

        def add_reward_entry(entry):
            nonlocal cursor_y
            description = scenario_options.describe(world, entry, scenario_options.REWARDS)
            if entry.get("kind") == "grant_resources":
                icon_name = ui_elements.RESOURCE_ICONS.get(entry.get("resource"))
                icon = ui_elements.scale_icon(icon_name, max(12, body_font.get_height() - 2)) if icon_name else None
                if icon is not None:
                    lines = render_inline_text([("• ", None), (description, icon)], body_font,
                                               max(1, wrap_width - DETAIL_INDENT), c.COLOR_SUCCESS_GREEN)
                    for line_surf in lines:
                        self.detail_items.append((DETAIL_INDENT, cursor_y, line_surf))
                        cursor_y += max(body_font.get_linesize(), line_surf.get_height()) + DETAIL_LINE_GAP
                    return
            add_lines(f"• {description}", body_font, c.COLOR_SUCCESS_GREEN, x_offset=DETAIL_INDENT)
            for line in scenario_options.stat_lines(entry):
                add_lines(f"• {line}", body_font, c.COLOR_SUCCESS_GREEN, x_offset=2 * DETAIL_INDENT)

        add_lines(node["name"], title_font, c.COLOR_GOLD_HIGHLIGHT, gap=2)
        days = node["days"]
        add_pair("Duration: ", f"{days}d")
        if state == "active":
            add_pair("Days remaining: ", str(self.progress["days_remaining"]), c.COLOR_GOLD_HIGHLIGHT)
        add_divider()

        description = node.get("description", "").strip()
        if description:
            desc_y = cursor_y
            desc_height = add_lines(description, small_font, c.UI_TEXT_LIGHT, x_offset=DETAIL_INDENT, gap=3)
            if desc_height > 0:
                accent_bar = pygame.Surface((3, desc_height))
                accent_bar.fill(c.UI_ACCENT_BLUE)
                self.detail_items.append((0, desc_y, accent_bar))
            cursor_y += DETAIL_BLOCK_GAP

        completed = set(self.progress.get("completed", []))
        chosen = completed | ({self.progress["active"]} if self.progress.get("active") else set())
        prerequisites = node.get("prerequisites", [])
        if prerequisites:
            requires_any = focus_trees.prerequisite_mode(node) == "any" and len(prerequisites) > 1
            add_section_heading("Prerequisites (Any)" if requires_any else "Prerequisites")
            for key in prerequisites:
                color = c.COLOR_SUCCESS_GREEN if state != "hidden" and key in completed else c.UI_TEXT_BRIGHT
                add_lines(f"• {self.tree[key]['name']}", body_font, color, x_offset=DETAIL_INDENT)

        excluded = focus_trees.exclusive_nodes(self.tree, self.selected)
        if excluded:
            add_section_heading("Mutually Exclusive")
            for key in excluded:
                color = DETAIL_WARNING_COLOR if state != "hidden" and key in chosen else c.UI_TEXT_BRIGHT
                add_lines(f"• {self.tree[key]['name']}", body_font, color, x_offset=DETAIL_INDENT)

        conditions = node.get("conditions", [])
        if conditions:
            add_section_heading("Start Conditions")
            for entry in conditions:
                add_lines(f"• {scenario_options.describe(world, entry, scenario_options.CONDITIONS)}",
                          body_font, c.UI_TEXT_BRIGHT, x_offset=DETAIL_INDENT)

        for field, heading in (("start_effects", "Starting Rewards"), ("effects", "Completion Rewards")):
            entries = node.get(field, [])
            if entries:
                add_section_heading(heading)
                for entry in entries:
                    add_reward_entry(entry)

        skipped = self.progress.get("skipped_rewards", {}).get(self.selected, [])
        if skipped:
            add_section_heading("Skipped Rewards", color=DETAIL_WARNING_COLOR)
            for message in skipped:
                add_lines(f"• {message}", small_font, c.UI_TEXT_LIGHT, x_offset=DETAIL_INDENT)

        if state == "locked" and reason:
            cursor_y += 4
            add_divider()
            add_lines(reason, small_font, DETAIL_WARNING_COLOR)

        scroll.limit = min(0, scroll.content_rect.height - cursor_y)
        scroll.scroll_by(0)

    def change_focus(self):
        if self.selected is None or not self.can_select():
            return
        world = self.map_screen.world
        if self.selected == focus_trees.progress_for(world, self.country_id).get("queued"):
            focus_trees.undo_selection(world, self.country_id)
            self.map_screen.invalidate_map_presentation_cache()
        else:
            reason = focus_trees.select_focus(self.map_screen, self.country_id, self.selected)
            if reason:
                self.map_screen.show_feedback(reason)
            elif self.map_screen.session.instant_focus:
                self.map_screen.refresh_diplomacy_maps(land=True)
            else:
                self.map_screen.invalidate_map_presentation_cache()
        self.refresh_ui()

    def _handle_clock_pointer(self, event):
        return self.selected is None and super()._handle_clock_pointer(event)

    def _handle_detail_board_click(self, event):
        if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) or event.button != 1:
            return False
        outside = not self.details.collidepoint(event.pos)
        on_board = outside and self.board.collidepoint(event.pos)
        if event.type == pygame.MOUSEBUTTONDOWN:
            if not outside:
                return False
            if on_board:
                for button in reversed(self.nodes.values()):
                    if button.rect.collidepoint(event.pos):
                        button.handle_event(event)
                        return True
            self.close_details()
            return True

        pressed = next((button for button in self.nodes.values() if button.is_pressed), None)
        if pressed is None:
            return False
        if on_board:
            pressed.handle_event(event)
        else:
            pressed.is_pressed = False
        return True

    def _handle_detail_drag(self, event):
        scroll = self.details_scroll
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.details.collidepoint(event.pos) and not (scroll.track and scroll.track.collidepoint(event.pos)):
                self.details_drag_offset = (event.pos[0] - self.details.x, event.pos[1] - self.details.y)
                self.details_dragging = False
            return False
        if self.details_drag_offset is None:
            return False
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            dragged = self.details_dragging
            self.details_drag_offset = None
            self.details_dragging = False
            return dragged
        if event.type == pygame.MOUSEMOTION:
            offset_x, offset_y = self.details_drag_offset
            old_x, old_y = self.details.topleft
            new_x, new_y = event.pos[0] - offset_x, event.pos[1] - offset_y
            if not self.details_dragging:
                if max(abs(new_x - old_x), abs(new_y - old_y)) < DETAIL_DRAG_THRESHOLD:
                    return False
                self.details_dragging = True
                self._cancel_pressed_elements()
            self.details.topleft = (new_x, new_y)
            self.details.clamp_ip(self._detail_screen_bounds())
            dx, dy = self.details.x - old_x, self.details.y - old_y
            for rect in (scroll.content_rect, scroll.track, scroll.handle):
                if rect is not None:
                    rect.move_ip(dx, dy)
            for button in self.detail_buttons:
                button.rect.move_ip(dx, dy)
        return self.details_dragging

    def handle_live_events(self, events):
        for event in events:
            if self.selected is None:
                super().handle_live_events([event])
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                self.close_details()
            elif self._handle_detail_drag(event) or self._handle_detail_board_click(event):
                continue
            elif event.type == pygame.MOUSEWHEEL:
                if self.details.collidepoint(pygame.mouse.get_pos()):
                    self.scroll_by(event, self.details_scroll)
            elif not self.handle_list_scroll(event, self.details_scroll):
                for button in self.detail_buttons:
                    button.handle_event(event)

    def additional_events(self, event):
        if self.selected is not None:
            return  # The node's mouse-up already opened the details window.
        if event.type == pygame.MOUSEWHEEL:
            if self.board.collidepoint(pygame.mouse.get_pos()):
                self.pan_y.scroll_by(event.y * self.scroll_speed)
                self.pan_x.scroll_by(-event.x * self.scroll_speed)
                self._position_nodes()
            return
        moved_x = self.handle_content_drag(event, self.pan_x, refresh=False)
        moved_y = self.handle_content_drag(event, self.pan_y, refresh=False)
        if moved_x or moved_y:
            self._position_nodes()

    def board_heading(self):
        subject = self.map_screen.world.nation_data.get(self.country_id, {})
        source = "Country Tree" if subject.get("focus_tree") else "Default Tree"
        active = self.tree.get(self.progress.get("active"))
        if active:
            remaining = self.progress["days_remaining"]
            source += f"  •  {active['name']}  •  {remaining}d"
        return source

    def additional_draw(self, surface):
        ui_elements.draw_pixel_panel(surface, self.board, c.FOCUS_TREE_BOARD_COLOR, gradient_strength=0.35,
                                     recessed=True)
        heading = self.board_heading()
        if heading:
            label = fonts.get("normal").render(heading, True, c.UI_TEXT_BRIGHT)
            surface.blit(label, (self.board.x, self.board.y - 30))
        old_clip = surface.get_clip()
        surface.set_clip(old_clip.clip(self.board))
        offset = pygame.Vector2(self._board_offset())
        for first, second in self.exclusion_pairs:
            _draw_exclusion(surface, self.nodes[first].rect, self.nodes[second].rect,
                            self.states[first][0] in CHOSEN_STATES, self.states[second][0] in CHOSEN_STATES)
        for link in self.focus_links:
            _draw_focus_link(surface, link, offset)
        for button in self.nodes.values():
            button.draw(surface)
        surface.set_clip(old_clip)

    def draw_elements(self, surface):
        self.back_button.draw(surface)
        if self.details is None:
            return
        ui_elements.draw_pixel_panel(surface, self.details, DETAIL_COLOR, gradient_strength=0.35)
        scroll = self.details_scroll
        old_clip = surface.get_clip()
        surface.set_clip(old_clip.clip(scroll.content_rect))
        x, y = scroll.content_rect.topleft
        for x_offset, y_offset, item in self.detail_items:
            surface.blit(item, (x + x_offset, y + scroll.value + y_offset))
        surface.set_clip(old_clip)
        self.draw_list_scrollbar(surface, self._detail_scrollbar_x(), scroll.content_rect.top,
                                 scroll.content_rect.height, width=DETAIL_SCROLLBAR_WIDTH, scroll=scroll)
        for button in self.detail_buttons:
            button.draw(surface)
