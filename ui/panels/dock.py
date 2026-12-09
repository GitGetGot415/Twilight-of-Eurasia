"""The panel docked on the left of the map.

A selected state or province shows in a compact panel in the lower-left corner
(ui/panels/sidebar_info.py), and map_renderer draws it. Clicking its owner flag
opens that country in the Politics panel. The menu panels (Politics, Research,
Production, Economy, ...) dock on the left under the top bar and menu row, with
the header, close button and frame set here; see DockedPanelScreen.
"""
import pygame

import data.constants as c
from data import queries
from ui.bars import ui_bars

# ==========================================
# LAYOUT
# ==========================================

TOP = 84
WIDTH = 360
PAD = 10
PANEL_RGBA = (*c.HUD_PANEL_BG, 245)
SLIDE_DURATION_MS = 180
_slide_buffer = None


class SlideMotion:
    """Ease-out horizontal slide offset for opening and closing UI panels."""

    def __init__(self, duration_ms=SLIDE_DURATION_MS):
        self.duration_ms = duration_ms
        self.from_offset = 0
        self.to_offset = 0
        self.start_ms = None
        self.moving = False

    def trigger(self, start_offset):
        """Start sliding from start_offset pixels to 0."""
        self.from_offset = int(start_offset)
        self.to_offset = 0
        self.start_ms = None
        self.moving = self.from_offset != 0

    def close(self, end_offset):
        """Start sliding from the current offset out to end_offset pixels."""
        self.close_from(self.offset_x(), end_offset)

    def close_from(self, start_offset, end_offset):
        """Start sliding from start_offset pixels out to end_offset pixels."""
        self.from_offset = int(start_offset)
        self.to_offset = int(end_offset)
        self.start_ms = None
        self.moving = self.from_offset != self.to_offset

    def clear(self):
        self.from_offset = 0
        self.to_offset = 0
        self.start_ms = None
        self.moving = False

    def offset_x(self):
        """Current integer x offset."""
        if not self.moving:
            return self.to_offset
        if self.start_ms is None:
            self.start_ms = pygame.time.get_ticks()
            return self.from_offset
        elapsed = pygame.time.get_ticks() - self.start_ms
        if elapsed >= self.duration_ms:
            self.from_offset = self.to_offset
            self.start_ms = None
            self.moving = False
            return self.to_offset
        progress = 1.0 - (1.0 - max(0.0, elapsed / self.duration_ms)) ** 3
        return round(self.from_offset + (self.to_offset - self.from_offset) * progress)

    @property
    def active(self):
        if not self.moving:
            return False
        if self.start_ms is None:
            return True
        self.offset_x()
        return self.moving

    @property
    def is_closing(self):
        return self.active and self.to_offset != 0


def slide_of(owner, name="panel"):
    """Return the named SlideMotion attached to an owner screen or map."""
    motions = getattr(owner, "_slide_motions", None)
    if motions is None:
        motions = {}
        owner._slide_motions = motions
    motion = motions.get(name)
    if motion is None:
        motion = SlideMotion()
        motions[name] = motion
    return motion


def capture_frame_offsets(owner, *names):
    """Snapshot integer slide offsets once per frame so split draw passes stay aligned."""
    offsets = {name: slide_of(owner, name).offset_x() for name in names}
    owner._frame_slide_offsets = offsets
    return offsets


def frame_offset(owner, name="panel"):
    """Read the frame's snapshotted slide offset, or compute it if uncaptured."""
    offsets = getattr(owner, "_frame_slide_offsets", None)
    if offsets is not None and name in offsets:
        return offsets[name]
    return slide_of(owner, name).offset_x()


def _get_slide_buffer(size):
    global _slide_buffer
    if _slide_buffer is None or _slide_buffer.get_size() != size:
        _slide_buffer = pygame.Surface(size, pygame.SRCALPHA)
    return _slide_buffer


def draw_slid(surface, rect, offset_x, draw_fn, *, clip_rect=None):
    """Draw rect's contents onto surface shifted horizontally by offset_x."""
    if not offset_x:
        draw_fn(surface)
        return
    buffer = _get_slide_buffer(surface.get_size())
    buffer.fill((0, 0, 0, 0), rect)
    old_buffer_clip = buffer.get_clip()
    buffer.set_clip(rect)
    try:
        draw_fn(buffer)
    finally:
        buffer.set_clip(old_buffer_clip)

    old_clip = surface.get_clip()
    surface.set_clip(old_clip.clip(clip_rect or rect))
    try:
        surface.blit(buffer, (rect.x + offset_x, rect.y), area=rect)
    finally:
        surface.set_clip(old_clip)


class _OutgoingPanel:
    def __init__(self, image, rect, slide, clip_rect=None):
        self.image = image
        self.rect = rect
        self.slide = slide
        self.clip_rect = clip_rect or rect


def push_outgoing(map_screen, rect, start_offset, end_offset, draw_fn, *, clip_rect=None):
    """Snapshot a panel at its current slide position and let it slide out underneath incoming UI."""
    if map_screen is None or rect.width <= 0 or rect.height <= 0:
        return
    buffer = _get_slide_buffer((max(rect.right, c.SCREEN_WIDTH), max(rect.bottom, c.SCREEN_HEIGHT)))
    buffer.fill((0, 0, 0, 0), rect)
    old_buffer_clip = buffer.get_clip()
    buffer.set_clip(rect)
    try:
        draw_fn(buffer)
    finally:
        buffer.set_clip(old_buffer_clip)

    image = pygame.Surface(rect.size, pygame.SRCALPHA)
    image.blit(buffer, (0, 0), area=rect)
    slide = SlideMotion()
    slide.close_from(start_offset, end_offset)
    if not slide.active:
        return
    panels = getattr(map_screen, "_outgoing_panels", None)
    if panels is None:
        panels = []
        map_screen._outgoing_panels = panels
    clip = pygame.Rect(clip_rect) if clip_rect is not None else pygame.Rect(rect)
    panels.append(_OutgoingPanel(image, pygame.Rect(rect), slide, clip_rect=clip))


def _active_outgoing(map_screen):
    panels = getattr(map_screen, "_outgoing_panels", None)
    if not panels:
        return []
    remaining = []
    for item in panels:
        offset_x = item.slide.offset_x()
        if item.slide.active or offset_x != item.slide.to_offset:
            remaining.append((item, offset_x))
    map_screen._outgoing_panels = [item for item, _offset in remaining]
    return remaining


def has_outgoing(map_screen):
    return bool(_active_outgoing(map_screen))


def clear_outgoing(map_screen):
    if map_screen is not None:
        map_screen._outgoing_panels = []


def draw_outgoing_panels(map_screen, surface):
    """Draw any still-leaving panels at their current outgoing slide offsets."""
    active = _active_outgoing(map_screen)
    if not active:
        return
    old_clip = surface.get_clip()
    try:
        for item, offset_x in active:
            surface.set_clip(old_clip.clip(item.clip_rect))
            surface.blit(item.image, (item.rect.x + offset_x, item.rect.y))
    finally:
        surface.set_clip(old_clip)

# --- The close button at the top right ---
TAB_Y = TOP + 6
CLOSE_SIZE = (28, 28)
CLOSE_X = WIDTH - PAD - CLOSE_SIZE[0]
CONTENT_TOP = TAB_Y + CLOSE_SIZE[1] + 8


def selection_province(map_screen):
    """The selected province or the clicked province anchoring a state selection."""
    return getattr(map_screen, "selected_province", None) or getattr(map_screen, "selected_state_anchor", None)


def selection_provinces(map_screen, anchor):
    """The tiles included in the dock's details."""
    return queries.get_state_provinces(map_screen, anchor.get("state")) or [anchor]


def owner(map_screen, province):
    """The state's owner: its city's, or the province's own without a city."""
    city = queries.get_state_city(map_screen, province.get("state"))
    return (city or province).get("owner", "Unclaimed")


def is_open(map_screen):
    return not map_screen.session.selection_mode and bool(selection_province(map_screen))


def country(map_screen):
    """The selected state's owner when it is a country, otherwise None."""
    province = selection_province(map_screen)
    country_id = owner(map_screen, province) if province else None
    if country_id in c.UNPLAYABLE_NATIONS or country_id not in map_screen.world.nation_data:
        return None
    return country_id


def rect(map_screen):
    """Where the state panel covers the map."""
    from ui.panels import sidebar_info
    return sidebar_info.selected_sidebar(map_screen).rect


def draw_frame(surface, rect):
    """A docked panel's background."""
    ui_bars.draw_translucent_panel(surface, rect, PANEL_RGBA, border_color=c.HUD_PANEL_BORDER, border_width=1)

