"""Scrolling: scrollbar geometry and drawing, clipping, one pane's ScrollState, and the
ScrollPanes mixin for screens with several independently scrolling lists."""

from contextlib import contextmanager

import pygame

from ui.widgets import ui_elements


def calculate_scroll_snap(mouse_y, max_scroll, track_y, view_h):
    """Standardized math for dragging scrollbars."""
    if max_scroll >= 0: return 0
    handle_h = max(30, int(view_h * (view_h / max(1, view_h - max_scroll))))
    rel_y = mouse_y - track_y - (handle_h / 2)
    max_y = view_h - handle_h
    ratio = max(0.0, min(1.0, rel_y / max(1, max_y)))
    return ratio * max_scroll

def get_standard_scrollbar_rects(scroll_y, max_scroll, track_x, track_y, view_h, width=15):
    """Shared scrollbar geometry for drawing and input, including before first draw."""
    if max_scroll >= 0:
        return None, None
    track_rect = pygame.Rect(track_x, track_y, width, view_h)
    
    ratio = scroll_y / max_scroll
    handle_h = max(30, int(view_h * (view_h / (view_h - max_scroll))))
    handle_y = track_y + ratio * (view_h - handle_h)
    
    handle_rect = pygame.Rect(track_x, handle_y, width, handle_h)
    return track_rect, handle_rect


def draw_standard_scrollbar(surface, scroll_y, max_scroll, track_x, track_y, view_h, width=15):
    """Standardized scrollbar rendering to eliminate visual duplication across screens."""
    track_rect, handle_rect = get_standard_scrollbar_rects(
        scroll_y, max_scroll, track_x, track_y, view_h, width)
    if track_rect is not None:
        ui_elements.draw_slider(surface, track_rect, handle_rect)
    return track_rect, handle_rect

def calculate_scroll_snap_horizontal(mouse_x, min_value, max_value, track_x, track_w):
    """Horizontal counterpart to calculate_scroll_snap. Unlike the vertical
    version's fixed 0..max_scroll convention, min_value/max_value are passed
    explicitly so callers with their own signed scroll ranges (e.g. a
    timeline that can scroll both earlier and later than its start) can
    reuse the same drag-to-position math."""
    if max_value <= min_value: return min_value
    span = max_value - min_value
    handle_w = max(30, int(track_w * (track_w / (track_w + span))))
    rel_x = mouse_x - track_x - (handle_w / 2)
    max_x = track_w - handle_w
    ratio = max(0.0, min(1.0, rel_x / max(1, max_x)))
    return min_value + ratio * span

def draw_standard_scrollbar_horizontal(surface, value, min_value, max_value, track_x, track_y, track_w, height=15):
    """Horizontal counterpart to draw_standard_scrollbar -- see
    calculate_scroll_snap_horizontal for why the range is passed explicitly
    instead of assuming 0..max_scroll."""
    if max_value <= min_value:
        return None, None
    track_rect = pygame.Rect(track_x, track_y, track_w, height)

    span = max_value - min_value
    handle_w = max(30, int(track_w * (track_w / (track_w + span))))
    ratio = (value - min_value) / span
    handle_x = track_x + ratio * (track_w - handle_w)

    handle_rect = pygame.Rect(handle_x, track_y, handle_w, height)
    ui_elements.draw_slider(surface, track_rect, handle_rect)

    return track_rect, handle_rect

@contextmanager
def clip_scroll_region(surface, rect):
    """Standard boundary for every scrollable region: real set_clip cropping.

    Replaces the old mix of "just don't draw rows past a pixel threshold"
    (which pops a whole row in/out at once) and each screen hand-rolling its
    own set_clip + border. The boundary is communicated by the scrollbar
    handle alone.

    Usage: `with scrolling.clip_scroll_region(surface, rect): ...draw rows...`
    """
    old_clip = surface.get_clip()
    surface.set_clip(rect)
    try:
        yield
    finally:
        surface.set_clip(old_clip)


class ScrollState:
    """One scrolling pane on a screen.

    `value` runs from `limit` (zero or negative) up to 0 and is added to the
    content's position, so the content moves up as the value falls. `axis` is
    "y" for a vertical pane and "x" for a horizontal one. `track` and `handle`
    are the scrollbar rects from the last draw. `bar_drag` and `grab_offset`
    follow a scrollbar drag, and `content_drag` is None or [origin, armed] for a
    drag on the content itself. `content_rect` is where that content drag starts,
    and `guard` is the click guard for rows cropped by the pane's edge.

    A pane with its own range, such as a list measured up from its newest row,
    keeps `value` on that range and passes its bounds to the drag helpers.
    """

    def __init__(self, axis="y"):
        self.axis = axis
        self.value = 0
        self.limit = 0
        self.track = None
        self.handle = None
        self.content_rect = None
        self.guard = None
        self.bar_drag = False
        self.grab_offset = 0
        self.content_drag = None

    @property
    def index(self):
        """The position component this pane scrolls along."""
        return 0 if self.axis == "x" else 1

    def scroll_by(self, delta):
        """Move the offset and keep it inside the pane's range."""
        self.value = max(self.limit, min(0, self.value + delta))

    def ensure_row_visible(self, row, row_height, view_height):
        """Scroll the minimum amount needed to keep ``row`` inside ``view_height``."""
        if row is None:
            return
        top = row * row_height
        if top + self.value < 0:
            self.value = -top
        elif top + row_height + self.value > view_height:
            self.value = view_height - top - row_height

    def cancel(self):
        """Release scrollbar and content drags."""
        self.bar_drag = False
        self.content_drag = None

    def snap(self, position):
        """Move the handle under the pointer, keeping the point where it was grabbed."""
        point = position[self.index] - self.grab_offset
        if self.axis == "x":
            self.value = -calculate_scroll_snap_horizontal(
                point, 0, -self.limit, self.track.left, self.track.width)
        else:
            self.value = calculate_scroll_snap(point, self.limit, self.track.top, self.track.height)

    def press_scrollbar(self, position):
        """Start a scrollbar drag. Returns True when the press hit the scrollbar.

        A press on the handle keeps the grab point, so the first motion does not
        jump. A press on the bare track centres the handle on the pointer.
        """
        if not self.track:
            return False
        if self.handle and self.handle.collidepoint(position):
            self.grab_offset = position[self.index] - self.handle.center[self.index]
            self.bar_drag = True
            return True
        if self.track.collidepoint(position):
            self.grab_offset = 0
            self.bar_drag = True
            self.snap(position)
            return True
        return False

    def handle_scrollbar(self, event):
        """Handle a left-button scrollbar press, drag, or release."""
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            return self.press_scrollbar(event.pos)
        if event.type == pygame.MOUSEMOTION and self.bar_drag and self.track:
            self.snap(event.pos)
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self.bar_drag:
            self.bar_drag = False
            return True
        return False

    def draw_scrollbar(self, surface, x, y, length, width=15, *, value=None):
        """Draw the scrollbar and keep its rects for input. Returns (track, handle)."""
        if value is None:
            value = self.value
        if self.axis == "x":
            self.track, self.handle = draw_standard_scrollbar_horizontal(
                surface, -value, 0, -self.limit, x, y, length, width)
        else:
            self.track, self.handle = draw_standard_scrollbar(
                surface, value, self.limit, x, y, length, width)
        return self.track, self.handle


class ScrollPaneOwner:
    """Keeps an object's named ScrollStates. Screens and the map own their panes this way."""

    @property
    def scrolls(self):
        """Every scrolling pane, by name."""
        scrolls = self.__dict__.get("_scrolls")
        if scrolls is None:
            scrolls = self.__dict__["_scrolls"] = {}
        return scrolls

    def scroll_state(self, name, axis="y"):
        """The named pane's ScrollState, created on first use."""
        state = self.scrolls.get(name)
        if state is None:
            state = self.scrolls[name] = ScrollState(axis)
        return state


# Mixin for screens that show several independently scrolling lists at once.
#
# Each pane is a named ScrollState on the screen (see Screen.scroll_state). This
# mixin adds the row-layout wrapper, the wheel router, and a draw_elements that
# clips each pane to its own rect.
#
# Row layout, clipping and click guards share the full pane height, so partially
# visible rows slide behind its edges. Wheel routing hit-tests pane rects rather
# than a column boundary, so a notch over a gutter cannot scroll the wrong list.
#
# It is a mixin rather than a Screen subclass so it can be combined with anything.

class ScrollPanes:
    """Adds multi-pane scrolling to any Screen subclass.

    A screen supplies pane_rects(); everything else is derived. Buttons are
    tagged with `el.pane = "<name>"` to bind them to a pane, and anything
    untagged is treated as fixed chrome drawn on top.
    """

    regions = {}

    #: Default row height for pane_rows(), overridable per screen.
    ROW_HEIGHT = 34

    def pane_rects(self):
        """{pane_name: rect} for every scrolling region currently on screen.

        Screens with a fixed layout can just return a dict literal; the editors
        rebuild theirs in refresh_ui and return that.
        """
        return self.regions

    def pane(self, name):
        """The ScrollState of one pane."""
        return self.scroll_state(name, self.pane_scroll_axis(name))

    def pane_scroll(self, name):
        return self.pane(name).value

    def pane_scroll_axis(self, name):
        """Screens can opt individual panes into horizontal scrolling."""
        return "y"

    def pane_rows(self, name, count, top, view_h, row_h=None):
        """Yields (index, y) for the rows of `name` that are worth drawing.

        Use the full clipping region for row inclusion, clicks and the scroll
        limit. Subtracting a row height here makes rows pop out before they
        have finished sliding behind the bottom edge.
        """
        row_h = row_h or self.ROW_HEIGHT
        return self.layout_list_rows(count, row_h, top, view_h=view_h,
                                     cull_top=top, cull_bottom=top + view_h, scroll=self.pane(name))

    def add_pane_row(self, name, element):
        """Tags an element as belonging to `name` and registers it."""
        element.pane = name
        element.is_scrollable = True
        element.click_guard = self.pane(name).guard
        self.elements.append(element)
        return element

    def route_pane_scroll(self, event, rects=None):
        """Wheel goes to whichever pane the cursor is over; scrollbar presses and
        drags are offered to every pane, which each ignore what is not theirs.

        Returns True when the event was consumed.
        """
        rects = self.pane_rects() if rects is None else rects
        if event.type == pygame.MOUSEWHEEL:
            pos = pygame.mouse.get_pos()
            for name, rect in rects.items():
                if rect and rect.collidepoint(pos):
                    self.handle_list_scroll(event, self.pane(name), content=True)
                    return True
            return False

        for name in rects:
            if self.handle_list_scroll(event, self.pane(name), content=True):
                return True
        return False

    def draw_panes(self, surface, rects=None, backdrops=None, foregrounds=None):
        """Draws each pane's rows clipped to its own rect, then the fixed chrome.

        `backdrops` is an optional {pane_name: callable(surface)} drawn inside
        the clip region but *underneath* that pane's elements -- row striping,
        card frames and the like, which have to crop with the widgets sitting on
        them but must not paint over them.

        `foregrounds` is the mirror of it, drawn inside the same clip region but
        *over* the elements. That is what a row made of more than a text label
        needs -- a flag, a line of stat icons -- since a Button can only render
        one string and the decoration has to crop with the row it belongs to.
        """
        rects = self.pane_rects() if rects is None else rects
        for name, rect in rects.items():
            if not rect:
                continue
            with clip_scroll_region(surface, rect):
                if backdrops and name in backdrops:
                    backdrops[name](surface)
                for el in self.elements:
                    if getattr(el, "pane", None) == name:
                        el.draw(surface)
                if foregrounds and name in foregrounds:
                    foregrounds[name](surface)

        for el in self.elements:
            if not getattr(el, "pane", None):
                el.draw(surface)

    def draw_pane_scrollbar(self, surface, name, track_x, track_y, view_h, width=15):
        """Scrollbar for one pane, wired to the same attributes as its rows."""
        return self.draw_list_scrollbar(surface, track_x, track_y, view_h, width=width, scroll=self.pane(name))
