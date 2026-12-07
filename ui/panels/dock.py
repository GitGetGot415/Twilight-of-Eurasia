"""The panel docked on the left of the map.

A selected state or province shows in a compact panel in the lower-left corner
(ui/panels/sidebar_info.py). Clicking its owner flag shows the owner in the
Country tab, which fills the left side under the top bar and menu row. The
player's own country is shown in the Politics panel instead. The modules that
fill it take their positions from here, and map_renderer draws it. The menu panels (Research, Production,
Economy, ...) dock in the same place with the same top edge, header and frame;
see DockedPanelScreen.
"""
import pygame

import data.constants as c
from data import queries
from ui.bars import ui_bars
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.widgets.text_utils import fit_text, wrap_text

# ==========================================
# LAYOUT
# ==========================================

TOP = 84
WIDTH = 360
PAD = 10
RECT = pygame.Rect(0, TOP, WIDTH, c.SCREEN_HEIGHT - TOP)
INNER_WIDTH = WIDTH - 2 * PAD
BOTTOM = RECT.bottom - PAD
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
CLOSE_X = RECT.right - PAD - CLOSE_SIZE[0]
CONTENT_TOP = TAB_Y + CLOSE_SIZE[1] + 8

# --- Country tab: header, opinions, actions, diplomatic info ---
PORTRAIT_SIZE = 72
HEADER_FLAG_SIZE = (54, 36)
HEADER_BOTTOM = CONTENT_TOP + PORTRAIT_SIZE + 8
RELATION_ROW_HEIGHT = 20
RELATION_GAP = 4
RELATION_ROW_RECTS = tuple(
    pygame.Rect(PAD, HEADER_BOTTOM + index * (RELATION_ROW_HEIGHT + RELATION_GAP), INNER_WIDTH, RELATION_ROW_HEIGHT)
    for index in range(2))
ACTIONS_TOP = RELATION_ROW_RECTS[-1].bottom + 8
ACTION_ROW_HEIGHT = 30
ACTION_BUTTON_SIZE = (INNER_WIDTH - 14, ACTION_ROW_HEIGHT)
ACTIONS_MAX_HEIGHT = 5 * ACTION_ROW_HEIGHT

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
    """The country of the Country tab, or None when there is none."""
    province = selection_province(map_screen)
    country_id = owner(map_screen, province) if province else None
    if country_id in c.UNPLAYABLE_NATIONS or country_id not in map_screen.world.nation_data:
        return None
    return country_id


def tab(map_screen):
    """The tab showing: "PROVINCE" or "COUNTRY"."""
    if country(map_screen) is None:
        return "PROVINCE"
    return map_screen.dock_tab


def rect(map_screen):
    """Where the panel showing covers the map."""
    if tab(map_screen) == "COUNTRY":
        return RECT
    from ui.panels import sidebar_info
    return sidebar_info.selected_sidebar(map_screen).rect


def open_country(map_screen, *, push_previous=True):
    """Open diplomacy at the top of its panels for the selected country."""
    was_open = is_open(map_screen)
    was_country = getattr(map_screen, "dock_tab", "PROVINCE") == "COUNTRY" and was_open
    if push_previous and was_open and not was_country and hasattr(map_screen, "draw_dock_panel"):
        push_outgoing(map_screen, rect(map_screen), slide_of(map_screen, "dock").offset_x(),
                      -WIDTH, map_screen.draw_dock_panel)
    map_screen.dock_tab = "COUNTRY"
    if not was_country:
        slide_of(map_screen, "dock").trigger(-WIDTH)
    for name in ("country_actions", "diplomatic"):
        scroll = map_screen.scroll_state(name)
        scroll.value = 0
        scroll.cancel()


def diplomatic_info_rect(relations_shown, actions_rect):
    """The Diplomatic Info box fills the Country tab below whatever sits above it."""
    if actions_rect is not None:
        top = actions_rect.bottom + 8
    elif relations_shown:
        top = ACTIONS_TOP
    else:
        top = HEADER_BOTTOM
    return pygame.Rect(PAD, top, INNER_WIDTH, BOTTOM - top)


def draw_frame(surface, rect=RECT):
    """The panel's background. The menu panels (DockedPanelScreen) pass their wider rect."""
    ui_bars.draw_translucent_panel(surface, rect, PANEL_RGBA, border_color=c.HUD_PANEL_BORDER, border_width=1)


def draw_country_header(map_screen, surface, country_id):
    """Leader portrait, then the flag and name, the leader's name and title."""
    nation = map_screen.world.nation_data[country_id]
    portrait = queries.decode_b64_to_surf(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                          is_portrait=True, country_name=country_id)
    portrait_rect = pygame.Rect(PAD, CONTENT_TOP, PORTRAIT_SIZE, PORTRAIT_SIZE)
    surface.blit(pygame.transform.scale(portrait, portrait_rect.size), portrait_rect)
    pygame.draw.rect(surface, (200, 200, 200), portrait_rect, 1)

    x = portrait_rect.right + PAD
    width = RECT.right - PAD - x
    flag = flag_icons.flag_surface(country_id, map_screen.world.nation_data, HEADER_FLAG_SIZE)
    surface.blit(flag, (x, CONTENT_TOP))
    pygame.draw.rect(surface, c.UI_TEXT_LIGHT, (x, CONTENT_TOP, *HEADER_FLAG_SIZE), 1)

    name_x = x + HEADER_FLAG_SIZE[0] + 8
    name_font = fonts.get("heading2")
    raw_name = queries.get_country_display_name(country_id, map_screen.world.nation_data)
    name_lines = wrap_text(raw_name, name_font, RECT.right - PAD - name_x)
    line_height = name_font.get_height()
    name_y = CONTENT_TOP + max(0, (HEADER_FLAG_SIZE[1] - len(name_lines) * line_height) // 2)
    for index, line in enumerate(name_lines):
        surface.blit(name_font.render(line, True, c.UI_TEXT_BRIGHT),
                     (name_x, name_y + index * line_height))

    y = CONTENT_TOP + HEADER_FLAG_SIZE[1] + 4
    for text, preset, color in ((nation.get("leader_name", ""), "normal", c.UI_TEXT_LIGHT),
                                (nation.get("leader_title", "").strip(), "small", c.UI_TEXT_MUTED)):
        if text:
            font = fonts.get(preset)
            surface.blit(font.render(fit_text(text, font, width), True, color), (x, y))
            y += font.get_height()
