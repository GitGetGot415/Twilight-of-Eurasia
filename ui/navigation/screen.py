import math
import pygame
import data.constants as c
from data import queries
from data.settings_io import get_keybind
from ui.bars import flag_renderer, resource_hud, top_bar_text, ui_bars
from ui.widgets import scrolling

from ui.information import feedback_text
from ui.panels import dock
from data.game_state import HOURS_PER_DAY
from ui.widgets.scrolling import ScrollPaneOwner
from ui.widgets import text_utils
from ui.widgets.ui_elements import Button
from ui.sound_effects import play_ui_sound
from ui.rendering.font_manager import fonts

# Keybind actions which synthesize the matching physical mouse-button event.
# The keybind screen owns their player-facing labels and layout; this mapping
# is shared input behavior, so it belongs with the other global constants.
KEYBIND_MOUSE_BUTTONS = {
    "MOUSE_LEFT_CLICK": 1,
    "MOUSE_MIDDLE_CLICK": 2,
    "MOUSE_RIGHT_CLICK": 3,
}

def host_map_screen(screen):
    """The map a screen is layered over, or the opener when it has no map."""
    return getattr(screen, "map_screen", None) or screen


# Keys currently acting as held mouse buttons.  This suppresses repeated
# KEYDOWN events and lets a key release produce the matching mouse release
# even if its binding changes while it is held.
_MOUSE_KEYBIND_PRESSES = {}


def synthesize_keybind_mouse_events(events, keybinds=None, allow_keydown=True, reserved_keys=()):
    """Add normal mouse down/up events for configured keyboard mouse clicks.

    Physical mouse input remains in ``events`` unchanged.  Keybinds receive
    the cursor's current position and otherwise follow the same UI, map, and
    drag paths as their physical button counterparts. ``allow_keydown`` keeps
    focused text fields from receiving new synthetic clicks while still
    releasing a click that began before a screen change. ``reserved_keys`` lets
    gameplay controls keep their physical keys without generating extra clicks.
    """
    if keybinds is None:
        keybinds = {
            action: get_keybind(action)
            for action in KEYBIND_MOUSE_BUTTONS
        }

    cursor_pos = pygame.mouse.get_pos()
    translated = []
    focus_lost = getattr(pygame, "WINDOWFOCUSLOST", None)
    for event in events:
        translated.append(event)
        if event.type == pygame.KEYDOWN and allow_keydown and event.key not in reserved_keys:
            if event.key in _MOUSE_KEYBIND_PRESSES:
                continue
            buttons = tuple(button for action, button in KEYBIND_MOUSE_BUTTONS.items()
                            if keybinds.get(action) == event.key)
            if buttons:
                _MOUSE_KEYBIND_PRESSES[event.key] = buttons
                translated.extend(
                    pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=cursor_pos,
                                       button=button, keybind_mouse=True)
                    for button in buttons)
        elif event.type == pygame.KEYUP:
            for button in _MOUSE_KEYBIND_PRESSES.pop(event.key, ()):
                translated.append(
                    pygame.event.Event(pygame.MOUSEBUTTONUP, pos=cursor_pos,
                                       button=button, keybind_mouse=True))
        elif focus_lost is not None and event.type == focus_lost:
            for buttons in _MOUSE_KEYBIND_PRESSES.values():
                translated.extend(
                    pygame.event.Event(pygame.MOUSEBUTTONUP, pos=cursor_pos,
                                       button=button, keybind_mouse=True)
                    for button in buttons)
            _MOUSE_KEYBIND_PRESSES.clear()
    return translated

def keyboard_input_is_captured(state):
    """Whether keyboard input belongs to an active text or key-capture field.

    Screens answer through Screen.text_input_active. The getattr is for
    modal-stack entries that are not Screens, such as the loading modal.
    """
    return bool(getattr(state, "text_input_active", False))


# Rebindable keys that open the menu row's screens: (keybind action, map screen button attribute).
MENU_KEYBINDS = (
    ("DECISIONS", "btn_gp_decisions"),
    ("RESEARCH", "btn_gp_research"),
    ("CONSTRUCTION", "btn_gp_construction"),
    ("PRODUCTION", "btn_gp_production"),
    ("DEPLOYMENT", "btn_gp_deployment"),
)


def press_menu_button(map_screen, attr):
    """Act as a click on a menu row button: its sound, then its action. False
    when the button is hidden or disabled."""
    button = getattr(map_screen, attr, None)
    if button is None or not button.visible or button.disabled:
        return False
    if button.sound_kind:
        play_ui_sound(button.sound_kind)
    button.callback()
    return True


def dispatch_global_keys(state, event):
    """Routes rebindable key presses to a state's matching handlers.

    Shared by the main loop and the blocking sub-screen loop so no individual
    screen has to re-resolve the keybinds itself. Screen-specific actions are
    harmless elsewhere because their handler is optional.
    """
    # A focused text bar owns every key press, including a character that has
    # been rebound as a map command. ``keyboard_input_is_captured`` also
    # prevents those keys from synthesizing mouse clicks at the event boundary.
    typing_in_ui_bar = keyboard_input_is_captured(state)
    if event.type != pygame.KEYDOWN:
        return
    # Gameplay screens can own physical controls even when a menu action was
    # rebound to that key. Lightweight non-Screen callers need no reservation.
    if event.key in getattr(state, "reserved_keys", ()):
        return
    back_key = get_keybind("BACK")
    # Back remains available while editing so a field or screen can offer its
    # normal cancel behavior; the remaining rebindable actions stay reserved
    # for the text bar.
    if typing_in_ui_bar and event.key != back_key:
        return
    if event.key == back_key:
        state.handle_back_key()
    elif menu_button := next((attr for action, attr in MENU_KEYBINDS if event.key == get_keybind(action)), None):
        if hasattr(state, "handle_menu_key"):
            state.handle_menu_key(menu_button)
    elif event.key == get_keybind("CLEAR_ORDERS"):
        if hasattr(state, "handle_clear_orders_key"):
            state.handle_clear_orders_key()
    elif event.key == get_keybind("PAUSE"):
        if hasattr(state, "handle_pause_key"):
            state.handle_pause_key()
    elif event.key == get_keybind("SPEED_UP"):
        if hasattr(state, "handle_speed_key"):
            state.handle_speed_key(1)
    elif event.key == get_keybind("SPEED_DOWN"):
        if hasattr(state, "handle_speed_key"):
            state.handle_speed_key(-1)

class ScreenLayer:
    """A pseudo-element that defers its drawing to one of its screen's methods.

    Screens whose buttons scroll register these to pin fixed chrome above the
    scrolling content: draw() walks `elements` in order, so anything appended
    after the scrolling buttons lands on top of them. Register genuinely fixed
    buttons *after* the layer so the chrome doesn't paint over them in turn.
    """
    def __init__(self, screen, draw_method):
        self.screen = screen
        self.draw_method = draw_method
        self.visible = True

    def handle_event(self, event):
        pass

    def draw(self, surface):
        getattr(self.screen, self.draw_method)(surface)

class Screen(ScrollPaneOwner):
    reserved_keys = ()

    # Screens layered over the map set this; it drives feedback text and keybind lookup.
    map_screen = None
    # Where exit_screen() sends the state machine. None just closes the screen.
    back_state = None
    discard_draft_message = "Discard unsaved changes?"
    # Truthy while a field must receive every key, BACK and FULLSCREEN included.
    # A screen sets it or overrides it with a property.
    listening_for = None
    # Pixels per wheel notch: panels layered on the map, and full-screen menu lists.
    scroll_speed = 30
    list_scroll_speed = 40

    # Centred header drawn under the buttons. Set `title` for a fixed string or
    # override get_title() for one that changes with the screen's sub-state.
    title = None
    title_y = 40
    title_preset = "heading1"
    title_shadow = False

    # Optional method taking the surface. It draws row striping and labels inside
    # the scroll clip, under the is_scrollable elements. A screen that defines it
    # gets the backdrop even on a frame with no scrollable elements.
    draw_scroll_backdrop = None

    def __init__(self):
        self.done = False
        self.next_state = None
        self.elements = []
        self.bg_image_path = None # Added support for generic background images

    @property
    def text_input_active(self):
        """Whether a text or key-capture field owns the keyboard.

        While it is true, rebindable keys other than BACK do not fire and do not
        synthesize mouse clicks. A screen with its own text state overrides this
        and includes super().text_input_active.
        """
        return bool(self.listening_for)

    def on_enter(self, app, previous):
        """Prepare this screen when the controller makes it the active screen."""

    def prepare_map(self, app):
        """Build the map before this screen opens MAP. Return False to stay on this screen."""
        return True

    def prepare_map_steps(self, app):
        """Return loading stages for a new map, or None when returning to a screen."""
        return None

    def return_to_previous_context(self, app, previous):
        """Set back_state for a screen that can open over a live game."""
        if previous == app.states["MAP"]:
            self.back_state = "MAP"
        # Returning from a Settings sub-screen (e.g. Keybinds)
        # isn't a fresh entry into Settings -- it must not overwrite the
        # MAP/MENU back_state Settings already picked up when it was
        # first opened, or Back from the sub-screen would dump the
        # player at the menu even when they opened Settings from a live game.
        elif previous not in (app.states.get("KEYBINDS"), app.states.get("MOUSE_SETTINGS")):
            self.back_state = "MENU"

    def handle_events(self, events):
        for event in events:
            for el in self.elements:
                el.handle_event(event)
            self.additional_events(event)

    def additional_events(self, event):
        pass

    def touch_map_at(self, position):
        """Return a map only where this screen exposes an interactive map workspace."""
        return None

    def cancel_pointer_input(self):
        """Release UI drag state when touch loses focus or its screen changes."""
        self.cancel_active_drags()
        self._cancel_pressed_elements()
        for element in self.elements:
            if hasattr(element, "dragging"):
                element.dragging = False

    def go_to(self, state):
        """Hands the state machine off to another screen and closes this one."""
        self.next_state = state
        self.done = True

    def exit_screen(self):
        """Closes this screen, handing off to back_state when one is declared."""
        if self.has_unsaved_changes():
            # Dialogs use Screen through the modal runner.
            from ui import dialogs
            dialogs.ask_yes_no("Unsaved Changes", self.discard_draft_message,
                               lambda confirmed: self.finish_exit() if confirmed else None,
                               yes_label="Discard", no_label="Cancel")
        else:
            self.finish_exit()

    def has_unsaved_changes(self):
        return False

    def finish_exit(self):
        """Close after saving or after the player confirms discard."""
        if self.back_state:
            self.next_state = self.back_state
        self.done = True

    def handle_back_key(self):
        self.go_back()

    def go_back(self):
        """Leaves this screen with the same sound as its Back button."""
        play_ui_sound("back")
        self.exit_screen()

    @property
    def scroll(self):
        """The screen's standard list pane."""
        return self.scroll_state("list")

    def is_content_dragging(self, scroll=None):
        """Whether a content drag (see handle_content_drag) is armed on this pane."""
        return (scroll or self.scroll).content_drag is not None

    def cancel_active_drags(self):
        """Releases every pane's scrollbar and content drag mid-gesture.

        Call this on a screen right before it gets covered by a pushed modal
        (see ui/modal_stack.push) -- the covering screen steals every event
        from then on, including the MOUSEBUTTONUP that would normally end the
        drag, so without this it's left stuck armed. Once the covering modal
        closes and this screen starts receiving events again, the very next
        MOUSEMOTION would otherwise be misread as an active drag with no
        button held, making the content appear to scroll on its own.
        """
        for scroll in self.scrolls.values():
            scroll.cancel()

    def scroll_by(self, event, scroll=None, speed=None):
        """Applies a wheel event to a pane and clamps it."""
        scroll = scroll or self.scroll
        delta = -event.x if scroll.axis == "x" and event.x else event.y
        scroll.scroll_by(delta * (self.scroll_speed if speed is None else speed))
        self.refresh_ui()

    def handle_list_scroll(self, event, scroll=None, speed=None, content=False):
        """Drives a scrollable pane: wheel, scrollbar grab, drag and release.

        Track geometry is read off the rects the pane kept when it drew its
        scrollbar, so there is nothing to keep in sync by hand. Returns True
        when the event was consumed, so callers can skip their own handling.

        Pass `content=True` to also let the user grab the pane's content_rect
        itself and drag it -- see handle_content_drag.
        """
        scroll = scroll or self.scroll
        if event.type == pygame.MOUSEWHEEL:
            self.scroll_by(event, scroll, self.list_scroll_speed if speed is None else speed)
            return True

        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            # A grab on the handle/track and a content-drag can both arm on the
            # same mouse-down when the content rect overlaps the scrollbar (the
            # usual case). Clear the scrollbar drag here, unconditionally,
            # before the content-drag branch below can return early and skip it
            # -- otherwise it's left stuck and the handle free-follows the
            # mouse on every later motion until another drag happens to mask it.
            scroll.bar_drag = False

        track, handle = scroll.track, scroll.handle
        grabbing_scrollbar = (event.type == pygame.MOUSEBUTTONDOWN and track
                              and ((handle and handle.collidepoint(event.pos))
                                   or track.collidepoint(event.pos)))

        # A click that lands on the scrollbar itself must never be allowed to
        # arm (or keep driving) the content-drag: content-drag moves the offset
        # 1:1 with mouse pixels in *content* space, while the handle follows the
        # mouse's ratio *along the track*. Since the content is usually much
        # taller than the track, letting content-drag win once it crosses its
        # arm threshold makes the handle crawl far slower than the mouse.
        # Clearing the content drag keeps the two gestures from fighting over
        # the same motion events.
        if grabbing_scrollbar or scroll.bar_drag:
            scroll.content_drag = None
        elif content and self.handle_content_drag(event, scroll):
            return True

        before = scroll.value
        handled = scroll.handle_scrollbar(event)
        if handled and (scroll.value != before or event.type == pygame.MOUSEMOTION):
            self.refresh_ui()
        return handled

    def _cancel_pressed_elements(self):
        """Un-arms any button caught mid-press once a drag is confirmed, so the
        eventual mouse-up doesn't also fire its click."""
        for el in self.elements:
            if getattr(el, "is_pressed", False):
                el.is_pressed = False

    def handle_content_drag(self, event, scroll=None, lo=None, hi=None, threshold=6, invert=False, refresh=True):
        """Lets the user grab a pane's own content and drag it, alongside
        whatever wheel/scrollbar-handle scrolling it already has.

        The drag starts inside the pane's content_rect. A small pixel threshold
        has to be crossed before a press is treated as a drag (and any button
        pressed under the cursor gets un-armed), so an ordinary click on a
        button inside the list still registers normally. Dragging down pulls
        content down. Dragging right pulls horizontal content right.

        `lo`/`hi` bound the resulting value; by default `hi` is 0 and `lo` is
        the pane's own limit (the usual negative-range convention where the
        offset is added to a row's position). Pass explicit bounds for screens
        using a 0..max convention instead -- and if that convention *subtracts*
        the offset from content's position (as the map HUD panels do), pass
        `invert=True` so dragging down still pulls content down.
        Pass `refresh=False` for a screen whose `update()` already repositions
        scrolled elements every frame off the offset alone, so a full
        refresh_ui() rebuild isn't needed on every drag pixel.
        Returns True when the event was consumed as a drag.
        """
        scroll = scroll or self.scroll
        rect = scroll.content_rect
        if not rect:
            return False

        idx = scroll.index
        state = scroll.content_drag  # None, or [origin, armed]

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and rect.collidepoint(event.pos):
            scroll.content_drag = [event.pos[idx], False]
            return False
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and state is not None:
            scroll.content_drag = None
            return state[1]
        if event.type == pygame.MOUSEMOTION and state is not None:
            origin, armed = state
            if not armed:
                if abs(event.pos[idx] - origin) < threshold:
                    return False
                armed = state[1] = True
                self._cancel_pressed_elements()
            low = scroll.limit if lo is None else lo
            high = 0 if hi is None else hi
            delta = -event.rel[idx] if invert else event.rel[idx]
            scroll.value = max(low, min(high, scroll.value + delta))
            if refresh:
                self.refresh_ui()
            return True

        return False

    def refresh_ui(self):
        pass

    # ---------------------------------------------------------------- #
    #                     STANDARD VERTICAL LISTS                      #
    # ---------------------------------------------------------------- #

    def layout_list_rows(self, count, row_h, top, view_h=None, pad=0,
                         cull_top=100, cull_bottom=None, scroll=None):
        """Sets the scroll limit for a list and yields (index, y) for visible rows.

        Every folder/scenario list in the menus is built this way: derive the
        scroll floor from the total content height, then walk the rows applying
        the offset. A row is included as soon as any part of it overlaps
        [cull_top, cull_bottom), not just its top corner, so pair this with
        `scrolling.clip_scroll_region` (or a manual set_clip at the same bounds)
        around wherever the row actually gets drawn -- otherwise a row that's
        only partially in view will render uncropped past the boundary.

        Also publishes the pane's `guard`: a callable a scrolled button/field
        can set as its `click_guard` so a click landing in that cropped sliver
        (still inside the row's own rect, but outside the visible boundary)
        doesn't fire.
        """
        scroll = scroll or self.scroll
        if cull_bottom is None:
            cull_bottom = c.SCREEN_HEIGHT - 50
        if view_h is None:
            # Derived from where rows actually get culled, not a magic constant --
            # keeps the limit in lockstep with wherever the caller's clip rect
            # ends, so the last row can always be scrolled fully into view instead
            # of stopping short of the boundary it's drawn against.
            view_h = cull_bottom - top

        scroll.limit = min(0, view_h - (count * row_h) - pad)
        offset = scroll.value
        scroll.guard = lambda: cull_top <= pygame.mouse.get_pos()[1] < cull_bottom

        for i in range(count):
            y = top + (i * row_h) + offset
            if y + row_h > cull_top and y < cull_bottom:
                yield i, y

    def add_list_row(self, element, scroll=None):
        """Registers an element built inside a layout_list_rows loop.

        Call this after layout_list_rows has published the pane's guard. The
        element is cropped to the pane's content_rect, and a click on its
        cropped part does not fire.
        """
        element.is_scrollable = True
        element.click_guard = (scroll or self.scroll).guard
        self.elements.append(element)
        return element

    def content_hover_guard(self, scroll=None):
        """A `click_guard` for rows a screen laid out by hand rather than through
        layout_list_rows: it keeps a click landing in a row's cropped sliver,
        outside the visible content rect, from firing.

        layout_list_rows publishes the same thing as the pane's guard; this is
        for the panels that place their own rows and only need the guard.
        """
        rect = (scroll or self.scroll).content_rect
        return lambda: bool(rect) and rect.collidepoint(pygame.mouse.get_pos())

    def draw_list_scrollbar(self, surface, track_x, track_y, view_h, width=15, scroll=None):
        """Draws the pane's scrollbar and keeps its rects for handle_list_scroll.

        For a horizontal pane, view_h is the track length and width is its height.
        """
        return (scroll or self.scroll).draw_scrollbar(surface, track_x, track_y, view_h, width)

    def get_title(self):
        """The centred header text, or None for no header."""
        return self.title

    def draw_title(self, surface):
        text = self.get_title()
        if text:
            ui_bars.draw_centered_title(surface, text, self.title_y,
                                        self.title_preset, shadow=self.title_shadow)

    def draw_background(self, surface):
        """Fills the screen behind everything else. Override for a custom look
        instead of duplicating draw()."""
        if self.bg_image_path:
            bg_img = ui_bars.get_ui_image(self.bg_image_path, directory=c.BACKGROUNDS_DIR)
            if bg_img.get_size() != surface.get_size():
                bg_img = pygame.transform.scale(bg_img, surface.get_size())
            surface.blit(bg_img, (0, 0))
        else:
            self.draw_checkerboard_background(surface)
            ui_bars.draw_checkerboard_glow(surface)

    def draw_checkerboard_background(self, surface, *, opacity=255, scroll_y_scale=1.0,
                                     scroll_x_scale=1.0, origin=(0, 0), tile_scale=(1.0, 1.0)):
        # Draw the tile in a grid slightly larger than the screen, offset by a
        # time-based amount that grows down and to the right. Since the tile
        # is seamless, wrapping the offset back to 0 every tile-length makes
        # the motion loop forever with no seam.
        clip = surface.get_clip()
        if opacity <= 0 or not clip:
            return
        tile = ui_bars.get_checkerboard_tile()
        tile_w, tile_h = tile.get_size()
        period_x = max(1.0, tile_w * tile_scale[0])
        period_y = max(1.0, tile_h * tile_scale[1])

        phase = ui_bars.checkerboard_scroll_offset()
        offset_x = (phase * scroll_x_scale) % period_x
        offset_y = (phase * scroll_y_scale) % period_y

        start_x = (origin[0] - offset_x) % period_x - period_x
        start_y = (origin[1] - offset_y) % period_y - period_y
        canvas = ui_bars.checkerboard_canvas(clip.size)
        base_x, base_y = math.floor(start_x), math.floor(start_y)
        canvas_x, canvas_y = clip.left - 1, clip.top - 1
        # Keep the fractional translation separate from rounded tile boundaries.
        # Blend that translation once for the complete background layer.
        first_row = math.floor((canvas_y - base_y) / period_y)
        last_row = math.ceil((canvas_y + canvas.get_height() - base_y) / period_y)
        first_col = math.floor((canvas_x - base_x) / period_x)
        last_col = math.ceil((canvas_x + canvas.get_width() - base_x) / period_x)
        for row in range(first_row, last_row):
            top = base_y + round(row * period_y) - canvas_y
            bottom = base_y + round((row + 1) * period_y) - canvas_y
            for col in range(first_col, last_col):
                left = base_x + round(col * period_x) - canvas_x
                right = base_x + round((col + 1) * period_x) - canvas_x
                scaled = ui_bars.scaled_checkerboard_tile(tile, (right - left, bottom - top))
                canvas.blit(scaled, (left, top))
        ui_bars.draw_checkerboard_region(
            surface, canvas, clip, (1 - (start_x - base_x), 1 - (start_y - base_y)), opacity)

    def draw(self, surface):
        # 1. Fill background or draw background image
        self.draw_background(surface)

        # 2. Centred header, then the specific screen content (Map, UI Bars)
        # Keeping both BEFORE elements fixes the layering
        self.draw_title(surface)
        self.additional_draw(surface)

        # 3. Draw UI buttons on the very top. Anything a screen marked
        # is_scrollable (built inside a layout_list_rows loop) is cropped to
        # the list pane's content_rect and drawn last, so it's cleanly cut off at that
        # boundary instead of popping in/out at an untracked pixel.
        self.draw_elements(surface)

        # 4. Green status text, for every screen that hangs off the map
        self.draw_feedback(surface)

    def draw_elements(self, surface):
        scrollable = []
        for el in self.elements:
            if getattr(el, "is_scrollable", False):
                scrollable.append(el)
            else:
                el.draw(surface)

        if not scrollable and self.draw_scroll_backdrop is None:
            return

        scroll = self.scroll
        if scroll.content_rect:
            with scrolling.clip_scroll_region(surface, scroll.content_rect):
                if self.draw_scroll_backdrop is not None:
                    self.draw_scroll_backdrop(surface)
                for el in scrollable:
                    el.draw(surface)
        else:
            for el in scrollable:
                el.draw(surface)

    def draw_feedback(self, surface):
        if self.map_screen:
            feedback_text.draw_feedback(self.map_screen, surface)

    def additional_draw(self, surface):
        pass

    def update(self):
        pass


class MapOverlayScreen(Screen):
    """Base for screens drawn on top of the live map (claims, peace, trade, nation creation).

    Handles the camera pass-through, panel scrolling and the standard
    map-background sandwich; subclasses only supply draw_content().
    """
    # Alpha of the dimming layer over the map. 0 leaves the map fully visible.
    overlay_alpha = 180
    # Whether wheel/motion over the map feeds pan/zoom input to the camera.
    # The camera still settles each frame either way, so an in-flight zoom
    # finishes smoothly instead of freezing while the panel is open.
    pans_camera = True
    # Whether the wheel scrolls the panel even when the cursor is off it.
    scroll_anywhere = False

    # Panel chrome, the same contract ModalScreen declares -- unpack one of
    # constants' PANEL_THEME_* tuples into the first three. Every subclass used
    # to pass these to ui_bars.draw_modal_box by hand, and then draw its own
    # title underneath, so a panel's look lived in its draw_content body rather
    # than anywhere you could see all of them at once.
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_INFO
    PANEL_STYLE = None
    #: Header text drawn inside the panel. Override get_panel_title() instead
    #: for one that names a nation or otherwise changes with the screen.
    PANEL_TITLE = None
    TITLE_PRESET = "heading1"
    TITLE_Y_OFFSET = 15
    #: Whether __init__ centres panel_rect on the screen. False for the panels
    #: that place themselves (the diplomacy overlays sit off-centre so the map
    #: they are about stays visible beside them).
    CENTER_PANEL = True

    def __init__(self, map_screen, panel_rect=None):
        super().__init__()
        self.map_screen = map_screen
        self.player = map_screen.session.player_country
        self.panel_rect = panel_rect
        if panel_rect is not None and self.CENTER_PANEL:
            self.panel_rect.center = (c.SCREEN_WIDTH // 2, c.SCREEN_HEIGHT // 2)

    def is_over_ui(self, pos=None):
        """True when the cursor sits on a panel or the top bar rather than the map."""
        pos = pos or pygame.mouse.get_pos()
        rects = (self.panel_rect, self.map_screen.top_bar_rect)
        return any(r and r.collidepoint(pos) for r in rects)

    def additional_events(self, event):
        # Scrollbar grab/drag/release always takes priority over camera panning,
        # so click-to-scroll works the same way it does on the standalone menu screens.
        # content=True also lets the panel's own content be grabbed and dragged.
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) and event.button == 1:
            if self.handle_list_scroll(event, content=True):
                return

        if event.type not in (pygame.MOUSEWHEEL, pygame.MOUSEMOTION, pygame.KEYDOWN):
            return

        if event.type == pygame.MOUSEMOTION and (self.scroll.bar_drag
                                                  or self.is_content_dragging()):
            self.handle_list_scroll(event, content=True)
            return

        on_ui = self.is_over_ui()
        if event.type == pygame.MOUSEWHEEL and (on_ui or self.scroll_anywhere):
            self.scroll_by(event)
        elif self.pans_camera:
            self.map_screen.camera.handle_input(event, self.map_screen, on_ui)

    def get_clicked_province(self, mouse_pos):
        return queries.get_clicked_province(mouse_pos, self.map_screen)

    def centered_x(self, size_preset):
        """The x that centers a button of this size in the panel."""
        return self.panel_rect.centerx - c.SIZES[size_preset][0] // 2

    def get_panel_title(self):
        """The header drawn inside the panel, or None for a bare box."""
        return self.PANEL_TITLE

    def draw_panel(self, surface):
        """Draws the bordered panel and its title -- call this from draw_content.

        Wherever a screen draws other things first (the peace screen previews
        the post-treaty map underneath its panel), call this at the point the
        old draw_modal_box call sat, so the layering is unchanged.
        """
        ui_bars.draw_screen_panel(surface, self, self.get_panel_title())

    def update(self):
        self.map_screen.camera.update(self.map_screen, c.SCREEN_HEIGHT)

    def draw_overlay_map(self, surface):
        self.map_screen.draw_clean_map_background(surface)

    def draw(self, surface):
        # Map.draw_background recomputes its own bg_color from the live
        # camera zoom (see map.py), so this stays color-responsive while
        # zooming even though Map.update() doesn't run behind a modal.
        self.map_screen.draw_background(surface)
        self.draw_overlay_map(surface)
        if self.overlay_alpha:
            ui_bars.draw_fullscreen_overlay(surface, self.overlay_alpha)

        self.draw_content(surface)

        self.draw_elements(surface)
        self.draw_feedback(surface)

    def draw_content(self, surface):
        """Hook for highlights and panels drawn between the map and the buttons."""
        pass


class LiveMapScreen(Screen):
    """Keep the campaign and its clock controls live while showing a game panel."""

    dispatches_global_keys = True
    SLIDE_TRANSITION_STATES = frozenset({
        "MAP", "ORDERS", "PRODUCTION", "DEPLOYMENT", "CONSTRUCTION",
        "DECISIONS", "POLITICS", "DIPLOMACY", "PUPPETS", "PUPPET_RELEASE", "RESEARCH",
    })

    def attach_live_map(self, map_screen):
        self.map_screen = map_screen
        self._live_frame = None
        self._live_revision = map_screen._economy_revision
        self._live_player = map_screen.session.player_country
        self._was_sliding = False

    def is_panel_sliding(self):
        return bool(self.map_screen and dock.has_outgoing(self.map_screen))

    def push_outgoing_panels(self):
        pass

    def go_to(self, state):
        if not self.done and self.map_screen is not None:
            if state in self.SLIDE_TRANSITION_STATES:
                self.push_outgoing_panels()
            else:
                dock.clear_outgoing(self.map_screen)
        super().go_to(state)

    def finish_exit(self):
        if self.back_state:
            self.go_to(self.back_state)
        else:
            super().finish_exit()

    def handle_pause_key(self):
        self.map_screen.handle_pause_key()

    def handle_speed_key(self, step):
        self.map_screen.handle_speed_key(step)

    def handle_menu_key(self, attr):
        """A menu keybind: a click on that menu row button. Its own screen's key closes it."""
        map_screen = self.map_screen
        if not press_menu_button(map_screen, attr) or not map_screen.done:
            return
        target = map_screen.next_state
        map_screen.done, map_screen.next_state = False, None
        self.go_to("MAP" if target == self.STATE else target)

    @property
    def live_content_busy(self):
        session = self.map_screen.session
        return session.day_running or session.world_busy

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self.map_screen._army_card_drag = None
        for button in top_bar_text.control_buttons(self.map_screen):
            button.is_pressed = False

    def handle_events(self, events):
        # The map's diplomatic messages show over this screen and answer first.
        from ui.panels import diplomatic_popups

        clock_keys = {get_keybind(action) for action in ("PAUSE", "SPEED_UP", "SPEED_DOWN")}
        for event in events:
            if self.done:
                break
            if diplomatic_popups.handle_events(self.map_screen, event, self):
                continue
            if event.type == pygame.KEYDOWN and (not self.live_content_busy or event.key in clock_keys):
                dispatch_global_keys(self, event)
            if self._handle_clock_pointer(event):
                continue
            if not self.live_content_busy and not self.done:
                self.handle_live_events([event])

    def _handle_clock_pointer(self, event):
        """The controls at the right of the top bar. Menu closes
        this screen and opens the system menu on the map."""
        if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            return False
        buttons = top_bar_text.control_buttons(self.map_screen)
        pressed = event.type == pygame.MOUSEBUTTONUP and any(button.is_pressed for button in buttons)
        for button in buttons:
            button.handle_event(event)
        over_controls = top_bar_text.controls_rect(self.map_screen).collidepoint(event.pos)
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and over_controls:
            self.map_screen._army_card_drag = None
        if self.map_screen.done and self.map_screen.next_state == "MUSIC_PLAYER":
            self.map_screen.done, self.map_screen.next_state = False, None
            self.go_to("MUSIC_PLAYER")
        elif self.map_screen.system_menu_open and not self.done:
            self.go_to("MAP")
        return pressed or over_controls

    def handle_live_events(self, events):
        super().handle_events(events)

    def refresh_live_contents(self):
        self.refresh_ui()

    def update(self):
        game_map = self.map_screen
        was_busy = self.live_content_busy
        game_map.update()
        if game_map.session.thread_error or game_map.session.player_country != self._live_player:
            if not self.done:
                self.go_to("MAP")
        elif self.live_content_busy:
            if not was_busy:
                # Release panel gestures before the day can change their targets.
                self.cancel_pointer_input()
        elif self._live_revision != game_map._economy_revision:
            self._live_revision = game_map._economy_revision
            self.refresh_live_contents()

    def draw_live(self, surface):
        super().draw(surface)

    def draw(self, surface):
        from screens.game import map_buttons

        if self.live_content_busy or self.map_screen.session.thread_error:
            if self._live_frame is not None:
                surface.blit(self._live_frame, (0, 0))
        else:
            sliding = self.is_panel_sliding()
            self.draw_live(surface)
            if self._live_frame is None:
                self._live_frame = surface.copy()
            elif not sliding and (self._was_sliding
                                  or self.map_screen.world.time_manager.hour == HOURS_PER_DAY - 1):
                # The next clock step may hand the world to the day worker.
                self._live_frame.blit(surface, (0, 0))
            self._was_sliding = sliding
        top_bar_text.draw_controls(self.map_screen, surface)
        map_buttons.draw_hud_button_tooltip(self.map_screen, surface, (self.map_screen.btn_gp_music,))
        # The map's diplomatic messages stay on top of every screen over the map.
        from ui.panels import diplomatic_popups
        diplomatic_popups.draw(self.map_screen, surface)


class DockedPanelScreen(LiveMapScreen):
    """A menu panel docked on the left of the live map, as in HoI4.

    The map stays visible beside the panel, with its top bar, menu row, and
    map controls still clickable. Another menu button opens its panel in place
    of this one, and this panel's own button closes it. The map still supports
    camera controls and any tools provided by the panel. The clock keeps running.

    A subclass sets PANEL_WIDTH, STATE (its name in main.Controller.states),
    MENU_BUTTON (the map's attribute for its menu-row button) and PANEL_TITLE,
    calls open_panel from on_enter, and lays out its elements in panel_rect
    below CONTENT_TOP. Its elements and additional_draw are clipped to the panel.
    """
    back_state = "MAP"
    PANEL_WIDTH = dock.WIDTH
    STATE = None
    MENU_BUTTON = None
    PANEL_TITLE = ""
    exit_on_province_selection = False
    #: A click on a country on the map shows that country in the panel instead.
    follows_map_country = False
    PAD = dock.PAD
    CONTENT_TOP = dock.CONTENT_TOP
    # The band above the panel: the map's top bar and menu row.
    HUD_RECT = pygame.Rect(0, 0, c.SCREEN_WIDTH, dock.TOP)

    def __init__(self):
        super().__init__()
        self.map_screen = None
        self.panel_rect = pygame.Rect(0, dock.TOP, self.PANEL_WIDTH, c.SCREEN_HEIGHT - dock.TOP)
        self.panel_slide = dock.SlideMotion()

    def is_panel_sliding(self):
        return self.panel_slide.active or super().is_panel_sliding()

    def push_outgoing_panels(self):
        dock.push_outgoing(self.map_screen, self.panel_rect, self.panel_slide.offset_x(),
                           -self.panel_rect.width, self._paint_panel)

    def open_panel(self, map_screen):
        """The panel replaces the map's own docked panel, as HoI4 shows one at a time."""
        self.attach_live_map(map_screen)
        if dock.is_open(map_screen) and hasattr(map_screen, "draw_dock_panel"):
            dock.push_outgoing(map_screen, dock.rect(map_screen),
                               dock.slide_of(map_screen, "dock").offset_x(),
                               -dock.WIDTH, map_screen.draw_dock_panel)
        map_screen.deselect_province(feedback=False)
        map_screen.system_menu_open = False
        map_screen.hovered_province = None
        self.panel_slide.trigger(-self.panel_rect.width)
        self.refresh_menu_row()

    def refresh_menu_row(self):
        """Lays out the menu row and alerts for the current game state."""
        # The map package imports the screens built on this one.
        from screens.game import map_buttons
        map_buttons.update_button_states(self.map_screen)

    def get_panel_title(self):
        return self.PANEL_TITLE

    def make_close_button(self):
        """The X at the top-right of the panel, like the map's docked panel."""
        return Button(self.panel_rect.right - self.PAD - dock.CLOSE_SIZE[0], dock.TAB_Y, dock.CLOSE_SIZE,
                      "red", "X", self.exit_screen, font_preset="normal", sound_kind="back")

    def hud_buttons(self):
        # The map package imports the screens built on this one.
        from screens.game import map_buttons
        return map_buttons.hud_over_map_buttons(self.map_screen)

    def own_menu_button(self):
        return getattr(self.map_screen, self.MENU_BUTTON) if self.MENU_BUTTON else None

    def toggle_politics(self):
        self.go_to("MAP" if self.STATE == "POLITICS" else "POLITICS")

    def panel_contains(self, position):
        return self.panel_rect.collidepoint(position)

    def touch_map_at(self, position):
        """The map outside the panel, army bar and HUD controls."""
        from ui.panels import army_panel

        if (self.panel_contains(position) or self.HUD_RECT.collidepoint(position)
                or self.map_screen.map_mode_rect.collidepoint(position)
                or army_panel.blocks_map_touch(self.map_screen, position, docked=True)):
            return None
        return self.map_screen

    def handle_list_events(self, events, rect, speed, handle_rest):
        """Scroll the panel's list with the wheel over `rect` and its scrollbar;
        handle_rest (the caller's super().handle_events) takes every other event."""
        if self.live_content_busy:
            handle_rest(events)
            return
        for event in events:
            if self.done:
                return
            if ((event.type != pygame.MOUSEWHEEL or rect.collidepoint(pygame.mouse.get_pos()))
                    and self.handle_list_scroll(event, speed=speed)):
                continue
            handle_rest([event])

    def handle_live_events(self, events):
        # The map package imports the screens built on this one.
        from screens.game import map_input
        from ui.panels import army_panel

        map_screen = self.map_screen
        for event in events:
            pos = getattr(event, "pos", None)
            if event.type == pygame.MOUSEWHEEL:
                pos = pygame.mouse.get_pos()
            if flag_renderer.handle_flag_event(map_screen, event, pos, self.toggle_politics):
                if self.done:
                    return
                continue

            # Clicks and scrolling on the panel belong to it, not the army bar under it.
            covered = (event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL)
                       and pos is not None and self.panel_contains(pos))
            handled_army_input = not covered and army_panel.handle_event(map_screen, event, docked=True)
            if not handled_army_input:
                for button in self.hud_buttons():
                    button.handle_event(event)
            # An army card or HUD button can request a different screen through the map.
            if map_screen.done:
                target = map_screen.next_state
                map_screen.done, map_screen.next_state = False, None
                if target != self.STATE:
                    self.go_to(target)
                    return
                # This panel's own button closes it; its alert leaves it open.
                own = self.own_menu_button()
                if own is not None and pos is not None and own.rect.collidepoint(pos):
                    self.go_to("MAP")
                    return

            if handled_army_input:
                continue
            if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                    and self.touch_map_at(event.pos) is map_screen):
                if self.follows_map_country:
                    country = map_input.country_at(map_screen, event.pos)
                    if country:
                        play_ui_sound("click_province")
                        self.show_country(country)
                        if self.done:
                            return
                elif self.exit_on_province_selection and map_input.select_province_at(map_screen, event.pos):
                    self.go_to("MAP")
                    return
            if event.type == pygame.MOUSEMOTION:
                map_input.update_hover(map_screen, event.pos, workspace=self)

            # Off the panel the map pans and zooms, and the map's pan buttons (Mouse Settings)
            # drag it: a press on the map starts the drag, and a release anywhere ends it.
            pan_buttons = map_input.mouse_buttons_for_map_panning()
            pan_press = (event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)
                         and event.button in pan_buttons)
            if event.type in (pygame.MOUSEWHEEL, pygame.MOUSEMOTION, pygame.KEYDOWN) or pan_press:
                on_ui = pos is None or self.touch_map_at(pos) is not map_screen
                if event.type not in (pygame.MOUSEWHEEL, pygame.MOUSEBUTTONDOWN) or not on_ui:
                    map_screen.camera.handle_input(event, map_screen, on_ui, pan_buttons=pan_buttons)
            on_panel = pos is not None and self.panel_contains(pos)
            if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL) and not on_panel:
                continue
            for el in self.elements:
                el.handle_event(event)
            self.additional_events(event)

    def draw_background(self, surface, *, highlighted_states=()):
        """The map with its HUD behind the docked panel."""
        map_screen = self.map_screen
        map_screen.draw_background(surface)
        map_screen.draw_clean_map_background(surface, top_hud=True, highlighted_states=highlighted_states)
        ui_bars.draw_map_mode_bars(map_screen, surface)
        own = self.own_menu_button()
        for button in self.hud_buttons():
            selected = button.is_selected
            button.is_selected = button is own or (selected and button in map_screen.map_mode_buttons)
            button.draw(surface)
            button.is_selected = selected

    def panel_title_lines(self):
        """The title, rendered and wrapped onto as many lines as it needs left of the close button."""
        title = self.get_panel_title()
        cached = getattr(self, "_panel_title_cache", None)
        if cached is None or cached[0] != title:
            font = fonts.get("heading2")
            close_left = self.panel_rect.right - self.PAD - dock.CLOSE_SIZE[0]
            width = close_left - self.PAD - (self.panel_rect.x + self.PAD)
            lines = [font.render(line, True, c.UI_TEXT_BRIGHT)
                     for line in text_utils.wrap_text(title, font, width)] if title else []
            cached = self._panel_title_cache = (title, lines)
        return cached[1]

    def title_extra_height(self):
        """How far a title of more than one line pushes the panel's content down."""
        return sum(line.get_height() for line in self.panel_title_lines()[1:])

    def _draw_panel_chrome(self, surface):
        dock.draw_frame(surface, self.panel_rect)
        lines = self.panel_title_lines()
        if lines:
            y = dock.TAB_Y + (dock.CLOSE_SIZE[1] - lines[0].get_height()) // 2
            for line in lines:
                surface.blit(line, (self.panel_rect.x + self.PAD, y))
                y += line.get_height()

    def _paint_panel(self, target):
        self._draw_panel_chrome(target)
        old_clip = target.get_clip()
        target.set_clip(old_clip.clip(self.panel_rect))
        try:
            self.additional_draw(target)
            self.draw_elements(target)
        finally:
            target.set_clip(old_clip)

    def draw_docked_panels(self, surface):
        dock.draw_outgoing_panels(self.map_screen, surface)
        dock.draw_slid(surface, self.panel_rect, self.panel_slide.offset_x(), self._paint_panel)

    def draw_live(self, surface):
        from screens.game import map_buttons
        from ui.panels import army_panel

        self.draw_background(surface)
        # The army bar lies under the docked panels.
        army_panel.draw(self.map_screen, surface, docked=True,
                        pointer_covered=self.panel_contains(pygame.mouse.get_pos()))
        self.draw_docked_panels(surface)
        self.draw_feedback(surface)
        map_buttons.draw_hud_button_tooltip(self.map_screen, surface, self.hud_buttons())
        resource_hud.draw_tooltip(self.map_screen, surface)


