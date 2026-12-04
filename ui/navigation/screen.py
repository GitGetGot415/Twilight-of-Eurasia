import os
import shutil
import math
import pygame
import data.constants as c
from data import queries
from ui.bars import flag_renderer, top_bar_text, ui_bars

from ui.information import feedback_text
from ui.panels import dock, turn_progress
from map_logic.diplomacy import actions
from map_logic.system32.time_handler import HOURS_PER_DAY
from ui.widgets.scroll_state import ScrollPaneOwner
from ui.widgets import text_utils
from ui.widgets.ui_elements import Button, TextField, make_back_button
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

DEFAULT_BG_COLOR = c.DEFAULT_BG_COLOR

# How far the pointer may move between press and release for a click on the
# map beside a docked panel to count as a click rather than a pan.
MAP_CLICK_DISTANCE = 5


def resolve_keybind(state, action):
    """Resolves a rebindable action's pygame key code.

    Delegates to the persisted settings rather than state.controller -- most
    screens never get a controller reference wired up, so that chain was
    silently falling back to a default almost everywhere.
    """
    return queries.get_keybind(action)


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
            action: queries.get_keybind(action)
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
    back_key = resolve_keybind(state, "BACK")
    # Back remains available while editing so a field or screen can offer its
    # normal cancel behavior; the remaining rebindable actions stay reserved
    # for the text bar.
    if typing_in_ui_bar and event.key != back_key:
        return
    if event.key == back_key:
        state.handle_back_key()
    elif event.key == resolve_keybind(state, "ORDERS"):
        if hasattr(state, "handle_orders_key"):
            state.handle_orders_key()
    elif event.key == resolve_keybind(state, "ECONOMY"):
        if hasattr(state, "handle_economy_key"):
            state.handle_economy_key()
    elif event.key == resolve_keybind(state, "CLEAR_ORDERS"):
        if hasattr(state, "handle_clear_orders_key"):
            state.handle_clear_orders_key()
    elif event.key == resolve_keybind(state, "PAUSE"):
        if hasattr(state, "handle_pause_key"):
            state.handle_pause_key()
    elif event.key == resolve_keybind(state, "SPEED_UP"):
        if hasattr(state, "handle_speed_key"):
            state.handle_speed_key(1)
    elif event.key == resolve_keybind(state, "SPEED_DOWN"):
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
    bg_color = DEFAULT_BG_COLOR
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

    def set_sub_state(self, state):
        """Changes a screen's local view and resets its standard list scroll.

        Category/list screens use the same transition contract: switch the
        state, return to the first row, then rebuild controls. Screens with
        extra transient state can clear it before delegating here.
        """
        self.sub_state = state
        self.scroll.value = 0
        self.refresh_ui()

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

        if not track:
            return False

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            before = scroll.value
            if scroll.press_scrollbar(event.pos):
                if scroll.value != before:
                    self.refresh_ui()
                return True
        elif event.type == pygame.MOUSEMOTION and scroll.bar_drag:
            scroll.snap(event.pos)
            self.refresh_ui()
            return True

        return False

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
        `ui_bars.clip_scroll_region` (or a manual set_clip at the same bounds)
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

    def draw_scrolling_lines(self, surface, lines, font, x, top, view_h, line_h, clip_rect, color_for):
        """Draws one column of text lines that scrolls inside clip_rect.

        Sets the scroll limit from the line count. `color_for` takes a line and
        returns its text color.
        """
        scroll = self.scroll
        scroll.content_rect = clip_rect
        with ui_bars.clip_scroll_region(surface, clip_rect,
                                        draw_top=scroll.value != 0, draw_bottom=scroll.value > scroll.limit):
            for i, y in self.layout_list_rows(len(lines), line_h, top, view_h=view_h,
                                              cull_top=clip_rect.top, cull_bottom=clip_rect.bottom):
                surface.blit(font.render(lines[i], True, color_for(lines[i])), (x, y))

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
            # Screens with no dedicated bg_image_path get an endlessly
            # scrolling checkerboard tinted to their own bg_color instead of
            # a flat fill -- see ui_bars.get_checkerboard_tile.
            self.draw_checkerboard_background(surface, self.bg_color)

    def draw_checkerboard_background(self, surface, base_color, *, tile=None, reflection_y=None,
                                     reflection_scale=1.0, reflection_shear=0.0, scroll_y_scale=1.0,
                                     scroll_x_scale=1.0, origin=(0, 0), tile_scale=(1.0, 1.0)):
        # Draw the tile in a grid slightly larger than the screen, offset by a
        # time-based amount that grows down and to the right. Since the tile
        # is seamless, wrapping the offset back to 0 every tile-length makes
        # the motion loop forever with no seam.
        if tile is None:
            tile = ui_bars.get_checkerboard_tile(base_color)
        tile_w, tile_h = tile.get_size()
        period_x = max(1.0, tile_w * tile_scale[0])
        period_y = max(1.0, tile_h * tile_scale[1])

        phase = ui_bars.checkerboard_scroll_offset()
        offset_x = (phase * scroll_x_scale) % period_x
        offset_y = (phase * scroll_y_scale) % period_y

        start_x = (origin[0] - offset_x) % period_x - period_x
        start_y = (origin[1] - offset_y) % period_y - period_y
        if reflection_y is not None:
            # Mirror and scale the original pattern about the waterline, including its movement.
            source_height = period_y / reflection_scale
            source_offset = (phase * scroll_y_scale) % source_height
            reflected_origin = reflection_y + reflection_scale * (reflection_y - origin[1] + source_offset)
            start_y = reflected_origin % period_y - period_y
            if reflection_shear:
                water_top = max(0, reflection_y, surface.get_clip().top)
                water_height = surface.get_clip().bottom - water_top
                if water_height <= 0:
                    return
                pattern = ui_bars.get_sheared_checkerboard(
                    tile, (surface.get_width(), water_height), reflection_shear)
                source_y = (water_top - start_y) % tile_h
                # Cancel the cached row offset at the horizon to keep the reflection aligned.
                source_x = (-start_x - reflection_shear * (water_top - reflection_y)
                            + reflection_shear * source_y) % tile_w
                ui_bars.draw_checkerboard_region(
                    surface, pattern, pygame.Rect(0, water_top, surface.get_width(), water_height),
                    (source_x, source_y), tile.get_alpha())
                return
        clip = surface.get_clip()
        if clip.width <= 0 or clip.height <= 0:
            return
        canvas = ui_bars.checkerboard_canvas(clip.size)
        opaque_tile = ui_bars.opaque_checkerboard_tile(tile)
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
                scaled = ui_bars.scaled_checkerboard_tile(opaque_tile, (right - left, bottom - top))
                canvas.blit(scaled, (left, top))
        ui_bars.draw_checkerboard_region(
            surface, canvas, clip, (1 - (start_x - base_x), 1 - (start_y - base_y)), tile.get_alpha())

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
            with ui_bars.clip_scroll_region(surface, scroll.content_rect,
                                            draw_top=scroll.value != 0, draw_bottom=scroll.value > scroll.limit):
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

    def diplomacy_action(self, target, action):
        """Takes a diplomatic action now, reports what happened and rebuilds this screen."""
        _done, message = actions.perform(self.map_screen, self.map_screen.session.player_country, target, action)
        self.map_screen.show_feedback(message)
        self.map_screen.refresh_diplomacy_maps(land=action in ("ANNEX_PUPPET", "RELEASE_PUPPET"))
        self.refresh_ui()

    def additional_draw(self, surface):
        pass

    def update(self):
        pass

class ButtonMenuScreen(Screen):
    """A title, an optional caption, one centered column of large buttons, and Back."""
    title_y = 100
    title_shadow = True
    caption = None

    CAPTION_Y = 165
    BUTTON_TOP = 220
    BUTTON_GAP = 110

    def __init__(self):
        super().__init__()
        self.refresh_ui()

    def menu_buttons(self):
        """Returns one (label, color, callback) row per button, with an optional fourth icon."""
        raise NotImplementedError

    @classmethod
    def build_menu_buttons(cls, rows):
        """Builds the centered column from (label, color, callback) rows, with an optional fourth icon."""
        return [Button("centered", cls.BUTTON_TOP + i * cls.BUTTON_GAP, "large", color, label,
                       callback, image=icon[0] if icon else None)
                for i, (label, color, callback, *icon) in enumerate(rows)]

    def refresh_ui(self):
        self.elements = self.build_menu_buttons(self.menu_buttons())
        self.elements.append(make_back_button(self.exit_screen))

    def additional_draw(self, surface):
        if self.caption:
            text = fonts.get("normal").render(self.caption, True, (220, 220, 220))
            surface.blit(text, text.get_rect(midtop=(c.SCREEN_WIDTH // 2, self.CAPTION_Y)))


class MenuListScreen(Screen):
    """A title, one centered scrolling list, and Back: the scenario and map pickers.

    The list stops above the buttons that some of these screens place along the
    bottom. A screen with other views overrides has_menu_list for those views.
    """
    MENU_LIST_ROW_HEIGHT = 60
    MENU_LIST_TOP = 150
    MENU_LIST_BOTTOM = c.SCREEN_HEIGHT - 120
    MENU_LIST_CLIP_TOP = 100
    MENU_LIST_PAD = 20

    def has_menu_list(self):
        return True

    def additional_events(self, event):
        if self.has_menu_list():
            self.handle_list_scroll(event, content=True)

    def additional_draw(self, surface):
        if self.has_menu_list():
            self.draw_list_scrollbar(surface, c.SCREEN_WIDTH - 40, self.MENU_LIST_TOP,
                                     self.MENU_LIST_BOTTOM - self.MENU_LIST_TOP)


class RefreshingMenuListScreen(MenuListScreen):
    """A menu list that can show map_refresh's progress bar over itself.

    map_refresh.refresh_map_directories writes the four refresh values below.
    While it runs, the buttons are hidden and input is ignored.

    A view with no list is a page of ButtonMenuScreen.build_menu_buttons, so its
    title sits where ButtonMenuScreen places it.
    """
    is_refreshing = False
    refresh_total = 0
    refresh_completed = 0
    refresh_status = ""

    @property
    def title_y(self):
        return Screen.title_y if self.has_menu_list() else ButtonMenuScreen.title_y

    @property
    def title_shadow(self):
        return Screen.title_shadow if self.has_menu_list() else ButtonMenuScreen.title_shadow

    def update(self):
        super().update()
        for el in self.elements:
            el.visible = not self.is_refreshing

    def handle_events(self, events):
        if not self.is_refreshing:
            super().handle_events(events)

    def draw(self, surface):
        super().draw(surface)
        if self.is_refreshing:
            turn_progress.draw_simple_refresh_bar(surface, self.refresh_status,
                                                  self.refresh_completed, self.refresh_total)


class FolderListState(Screen):
    """Base for the menus that list folders on disk (saves, custom maps).

    Subclasses point `managed_dir` at a directory and get the rename and delete
    popups for free.
    """

    def __init__(self):
        super().__init__()

    # -- the directory being managed; a property so sub-state screens can swap it
    @property
    def managed_dir(self):
        raise NotImplementedError

    # ---------------------------------------------------------------- #
    #                         RENAME / DELETE                          #
    # ---------------------------------------------------------------- #

    @staticmethod
    def is_valid_name_char(char):
        return char.isalnum() or char in " _-"

    def start_rename(self, name):
        """Opens the popup that asks for a new name."""
        # ui.dialogs imports this module, so this import must stay local.
        from ui import dialogs

        dialogs.ask_string("Rename", f"Enter a new name for '{name}':",
                           lambda new_name: self.finish_rename(name, new_name),
                           initial=name, is_valid_char=self.is_valid_name_char)

    def finish_rename(self, old_name, new_name):
        """Applies the popup's answer. Cancel gives None, which changes nothing."""
        name = (new_name or "").strip()
        if name and name != old_name:
            old_path = os.path.join(self.managed_dir, old_name)
            new_path = os.path.join(self.managed_dir, name)
            if not os.path.exists(new_path):
                os.rename(old_path, new_path)
        self.refresh_ui()

    def start_delete(self, name):
        """Opens the popup that asks the player to confirm the deletion."""
        # ui.dialogs imports this module, so this import must stay local.
        from ui import dialogs

        dialogs.ask_yes_no("Delete", f"Delete '{name}'? This cannot be undone.",
                           lambda confirmed: self.delete_item(name) if confirmed else None)

    def delete_item(self, name):
        path = os.path.join(self.managed_dir, name)
        if os.path.exists(path):
            shutil.rmtree(path)
        self.refresh_ui()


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
        # Map_Screen.draw_background recomputes its own bg_color from the live
        # camera zoom (see map.py), so this stays color-responsive while
        # zooming even though Map_Screen.update() doesn't run behind a modal.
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

    def attach_live_map(self, map_screen):
        self.map_screen = map_screen
        self._live_frame = None
        self._live_revision = map_screen._economy_revision
        self._live_player = map_screen.session.player_country

    def handle_pause_key(self):
        self.map_screen.handle_pause_key()

    def handle_speed_key(self, step):
        self.map_screen.handle_speed_key(step)

    @property
    def live_content_busy(self):
        session = self.map_screen.session
        return session.day_running or session.world_busy

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        for button in top_bar_text.clock_buttons(self.map_screen):
            button.is_pressed = False

    def handle_events(self, events):
        clock_keys = {resolve_keybind(self, action) for action in ("PAUSE", "SPEED_UP", "SPEED_DOWN")}
        for event in events:
            if self.done:
                break
            if event.type == pygame.KEYDOWN and (not self.live_content_busy or event.key in clock_keys):
                dispatch_global_keys(self, event)
            if self._handle_clock_pointer(event):
                continue
            if not self.live_content_busy and not self.done:
                self.handle_live_events([event])

    def _handle_clock_pointer(self, event):
        """The clock and Menu buttons at the right of the top bar. Menu closes
        this screen and opens the system menu on the map."""
        if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            return False
        buttons = top_bar_text.clock_buttons(self.map_screen)
        pressed = event.type == pygame.MOUSEBUTTONUP and any(button.is_pressed for button in buttons)
        for button in buttons:
            button.handle_event(event)
        if self.map_screen.system_menu_open and not self.done:
            self.go_to("MAP")
        return pressed or top_bar_text.clock_rect(self.map_screen).collidepoint(event.pos)

    def handle_live_events(self, events):
        super().handle_events(events)

    def refresh_live_contents(self):
        self.refresh_ui()

    def update(self):
        game_map = self.map_screen
        was_busy = self.live_content_busy
        game_map.update()
        if (game_map.session.thread_error or game_map.session.ai_is_thinking
                or game_map.session.player_country != self._live_player):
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
        if self.live_content_busy or self.map_screen.session.thread_error:
            if self._live_frame is not None:
                surface.blit(self._live_frame, (0, 0))
        else:
            self.draw_live(surface)
            if self._live_frame is None:
                self._live_frame = surface.copy()
            elif self.map_screen.world.time_manager.hour == HOURS_PER_DAY - 1:
                # The next clock step may hand the world to the day worker.
                self._live_frame.blit(surface, (0, 0))
        top_bar_text.draw_clock(self.map_screen, surface)


class DockedPanelScreen(LiveMapScreen):
    """A menu panel docked on the left of the live map, as in HoI4.

    The map stays visible beside the panel, and the map's top bar and menu row
    stay on top and clickable: another menu button opens its panel in place of
    this one, and this panel's own button closes it. A click on a province
    beside the panel closes it and selects that province on the map. The clock
    keeps running.

    A subclass sets PANEL_WIDTH, STATE (its name in main.Controller.states),
    MENU_BUTTON (the map's attribute for its menu-row button) and PANEL_TITLE,
    calls open_panel from on_enter, and lays out its elements in panel_rect
    below CONTENT_TOP. Its elements and additional_draw are clipped to the panel.
    """
    back_state = "MAP"
    PANEL_WIDTH = dock.WIDTH
    _map_press = None
    STATE = None
    MENU_BUTTON = None
    PANEL_TITLE = ""
    PAD = dock.PAD
    CONTENT_TOP = dock.CONTENT_TOP
    # The band above the panel: the map's top bar and menu row.
    HUD_RECT = pygame.Rect(0, 0, c.SCREEN_WIDTH, dock.TOP)

    def __init__(self):
        super().__init__()
        self.map_screen = None
        self.panel_rect = pygame.Rect(0, dock.TOP, self.PANEL_WIDTH, c.SCREEN_HEIGHT - dock.TOP)

    def open_panel(self, map_screen):
        """The panel replaces the map's own docked panel, as HoI4 shows one at a time."""
        self.attach_live_map(map_screen)
        map_screen.deselect_province(feedback=False)
        map_screen.system_menu_open = False
        map_screen.hovered_province = map_screen.hover_glow_surf = map_screen.last_hovered_id = None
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
        return map_buttons.hud_row_buttons(self.map_screen)

    def own_menu_button(self):
        return getattr(self.map_screen, self.MENU_BUTTON) if self.MENU_BUTTON else None

    def toggle_politics(self):
        self.go_to("MAP" if self.STATE == "POLITICS" else "POLITICS")

    def touch_map_at(self, position):
        """The map beside the panel and below the top bar and menu row."""
        if self.panel_rect.collidepoint(position) or self.HUD_RECT.collidepoint(position):
            return None
        return self.map_screen

    def map_click_selects_province(self):
        """Whether a click on the map selects a province. A panel that places things there says no while placing."""
        return True

    def _handle_map_click(self, event, on_ui):
        """A left click on the map closes the panel and selects the province there,
        as a click on the map does. Returns whether the panel is closing."""
        if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) or event.button != 1:
            return False
        if event.type == pygame.MOUSEBUTTONDOWN:
            self._map_press = event.pos if not on_ui and self.map_click_selects_province() else None
            return False
        start, self._map_press = self._map_press, None
        # A drag pans the map instead.
        if start is None or on_ui or pygame.Vector2(start).distance_to(event.pos) > MAP_CLICK_DISTANCE:
            return False
        # The map package imports the screens built on this one.
        from screens.game import map_input
        if map_input.select_province_at(self.map_screen, event.pos):
            self.go_to("MAP")
        return self.done

    def handle_live_events(self, events):
        # The map package imports the screens built on this one.
        from screens.game import map_input
        map_screen = self.map_screen
        for event in events:
            pos = getattr(event, "pos", None)
            if event.type == pygame.MOUSEWHEEL:
                pos = pygame.mouse.get_pos()
            if flag_renderer.handle_flag_event(map_screen, event, pos, self.toggle_politics):
                if self.done:
                    return
                continue
            on_panel = pos is not None and self.panel_rect.collidepoint(pos)
            on_ui = pos is None or self.touch_map_at(pos) is not map_screen

            # The map's menu row. A button that changes the map's state opens
            # that panel or screen from here instead.
            for button in self.hud_buttons():
                button.handle_event(event)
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

            if self._handle_map_click(event, on_ui):
                return
            if event.type == pygame.MOUSEMOTION:
                map_input.update_hover(map_screen, event.pos, workspace=self)

            # Off the panel the map pans and zooms.
            if event.type in (pygame.MOUSEWHEEL, pygame.MOUSEMOTION, pygame.KEYDOWN):
                if event.type != pygame.MOUSEWHEEL or not on_ui:
                    map_screen.camera.handle_input(event, map_screen, on_ui)
            if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL) and not on_panel:
                continue
            for el in self.elements:
                el.handle_event(event)
            self.additional_events(event)

    def draw_background(self, surface):
        """The map with its top bar, the menu row, then the panel's frame and header."""
        map_screen = self.map_screen
        map_screen.draw_background(surface)
        map_screen.draw_clean_map_background(surface, top_hud=True)
        own = self.own_menu_button()
        for button in self.hud_buttons():
            selected = button.is_selected
            button.is_selected = button is own
            button.draw(surface)
            button.is_selected = selected

        dock.draw_frame(surface, self.panel_rect)
        title = self.get_panel_title()
        if title:
            font = fonts.get("heading2")
            close_left = self.panel_rect.right - self.PAD - dock.CLOSE_SIZE[0]
            text = text_utils.fit_text(title, font, close_left - self.PAD - (self.panel_rect.x + self.PAD))
            surface.blit(font.render(text, True, c.UI_TEXT_BRIGHT),
                         (self.panel_rect.x + self.PAD,
                          dock.TAB_Y + (dock.CLOSE_SIZE[1] - font.get_height()) // 2))

    def draw_live(self, surface):
        from screens.game import map_buttons

        self.draw_background(surface)
        old_clip = surface.get_clip()
        surface.set_clip(self.panel_rect)
        self.additional_draw(surface)
        self.draw_elements(surface)
        surface.set_clip(old_clip)
        self.draw_feedback(surface)
        map_buttons.draw_hud_button_tooltip(self.map_screen, surface, self.hud_buttons())


class EditorOverlayScreen(MapOverlayScreen):
    """Settings shared by the map editor's tool windows.

    The map does not pan behind them, Back returns to the map, and they use the
    modal title style.
    """
    pans_camera = False
    back_state = "MAP"
    TITLE_PRESET = "heading2"
    TITLE_Y_OFFSET = c.MODAL_TITLE_Y_OFFSET

    def draw_content(self, surface):
        self.draw_panel(surface)


class EditorFormScreen(EditorOverlayScreen):
    """Editor tool window with one column of text fields and one action button.

    A subclass sets self.fields (a dict of TextField) before it calls refresh_ui
    and implements apply. The field column is placed from the panel center.
    """
    FIELD_CENTER_OFFSET = 0
    FIELD_TOP = 80
    FIELD_GAP = 70
    ACTION_LABEL = "Apply"
    ACTION_COLOR = "green"
    initial_fields = None

    @property
    def listening_for(self):
        return any(field.active for field in self.fields.values())

    def apply(self):
        raise NotImplementedError

    def field_values(self):
        return {key: field.text for key, field in self.fields.items()}

    def has_unsaved_changes(self):
        return self.field_values() != self.initial_fields

    def handle_back_key(self):
        if not self.listening_for:
            super().handle_back_key()
            return
        for field in self.fields.values():
            if field.active:
                field.active = False
                field.cancel_pointer_input()

    def refresh_ui(self):
        if self.initial_fields is None:
            self.initial_fields = self.field_values()
        p = self.panel_rect
        for row, field in enumerate(self.fields.values()):
            field.rect.topleft = (p.centerx + self.FIELD_CENTER_OFFSET, p.y + self.FIELD_TOP + row * self.FIELD_GAP)
        self.action_button = Button(self.centered_x("medium"), p.bottom - 55, "medium", self.ACTION_COLOR,
                                    self.ACTION_LABEL, self.apply)
        self.elements = [
            make_back_button(self.exit_screen, style="map"),
            self.action_button,
        ] + list(self.fields.values())


class NationListOverlayScreen(EditorOverlayScreen):
    """Standard scrollable picker for the living nations on an editor map.

    Starting economy, politics, AI personality, and research each had the same panel,
    scroll bounds, button wiring, and scrollbar contract. They now only say
    how to label/color one country, what opening it should perform, and any
    header content unique to that tool. Geometry remains class-local so a
    future editor can intentionally choose a different list shape.
    """
    scroll_anywhere = True

    LIST_PANEL_SIZE = (620, 560)
    LIST_ROW_HEIGHT = 40
    LIST_HEADER_HEIGHT = 90
    LIST_BOTTOM_MARGIN = 20
    LIST_SCROLLBAR_WIDTH = 15
    LIST_NOTE_POS = (24, 58)
    SEARCH_INSET = 100
    SEARCH_RIGHT_INSET = 24
    SEARCH_HEIGHT = 34
    SEARCH_GAP = 8
    #: Explanatory text above the rows, or None for no note.
    LIST_NOTE = None
    #: The screen edit() opens, built as EDIT_SCREEN(map_screen, country_id).
    EDIT_SCREEN = None

    def __init__(self, map_screen):
        super().__init__(map_screen, pygame.Rect(0, 0, *self.LIST_PANEL_SIZE))
        countries = queries.get_living_nations(map_screen.world.map_data)
        self.country_items = queries.country_picker_items(countries, map_screen.world.nation_data, sort_by_name=True)
        self.country_labels = {country_id: label for label, country_id in self.country_items}
        self.active_countries = list(self.country_labels)
        panel = self.panel_rect
        self.search_field = TextField(panel.x + self.SEARCH_INSET, panel.y + self.LIST_HEADER_HEIGHT,
                                      panel.width - self.SEARCH_INSET - self.SEARCH_RIGHT_INSET,
                                      self.SEARCH_HEIGHT, label="Search:", on_change=self.update_search)
        self.list_top = self.search_field.rect.bottom + self.SEARCH_GAP * 2
        self.refresh_ui()

    @property
    def listening_for(self):
        return self.search_field.active

    def update_search(self, _text):
        self.scroll.value = 0
        self.refresh_ui()

    def handle_back_key(self):
        if self.search_field.active or self.search_field.text:
            self.search_field.active = False
            self.search_field.set_text("")
        else:
            super().handle_back_key()

    def country_label(self, country_id):
        if country_id in self.country_labels:
            return self.country_labels[country_id]
        return queries.get_country_display_name(country_id, self.map_screen.world.nation_data)

    def list_header_elements(self):
        """Fixed controls in the panel header, excluding the shared Back button."""
        return []

    def country_button(self, country_id, x, y):
        """Builds the one row that represents ``country_id`` in this tool."""
        raise NotImplementedError

    def edit(self, country_id):
        """Opens EDIT_SCREEN for one country and rebuilds the rows afterward."""
        # screen_runner imports this module, so this import must stay local.
        from ui.navigation.screen_runner import _run_pygame_sub_screen

        _run_pygame_sub_screen(self.map_screen, self.EDIT_SCREEN(self.map_screen, country_id),
                               on_done=self.refresh_ui)

    def draw_list_header(self, surface):
        """Draws LIST_NOTE above the scrolling rows."""
        if self.LIST_NOTE:
            note = fonts.get("small").render(self.LIST_NOTE, True, c.UI_TEXT_MUTED)
            surface.blit(note, (self.panel_rect.x + self.LIST_NOTE_POS[0],
                                self.panel_rect.y + self.LIST_NOTE_POS[1]))

    def refresh_ui(self):
        panel = self.panel_rect
        self.elements = [make_back_button(self.exit_screen, style="map"), self.search_field] + self.list_header_elements()
        self.visible_countries = text_utils.filter_picker_items(self.country_items, self.search_field.text)
        view_h = panel.bottom - self.list_top - self.LIST_BOTTOM_MARGIN
        row_x = panel.centerx - (c.SIZES["list_row"][0] // 2)
        cull_top = self.list_top - self.SEARCH_GAP
        cull_bottom = panel.bottom - self.LIST_BOTTOM_MARGIN
        self.scroll.content_rect = pygame.Rect(panel.x, cull_top, panel.width, cull_bottom - cull_top)

        for index, y in self.layout_list_rows(len(self.visible_countries), self.LIST_ROW_HEIGHT,
                                              self.list_top, view_h=view_h, cull_top=cull_top,
                                              cull_bottom=cull_bottom):
            button = self.country_button(self.visible_countries[index][1], row_x, y)
            button.sound_kind = "select_category"
            self.add_list_row(button)

        self.list_view_h = view_h

    def draw_content(self, surface):
        self.draw_panel(surface)
        self.draw_list_scrollbar(surface, self.panel_rect.right - self.LIST_SCROLLBAR_WIDTH,
                                 self.list_top,
                                 self.list_view_h, width=self.LIST_SCROLLBAR_WIDTH)
        self.draw_list_header(surface)
        if not self.visible_countries:
            message = "No matches found." if self.search_field.text else "Nothing to show."
            label = fonts.get("normal").render(message, True, c.UI_TEXT_LIGHT)
            surface.blit(label, label.get_rect(center=(self.panel_rect.centerx, self.list_top + self.list_view_h // 2)))
