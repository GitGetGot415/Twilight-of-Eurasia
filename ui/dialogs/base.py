"""The small dialogs: DialogScreen, the shared shape of a titled message box with
answer buttons, and the yes/no, text input, message and person-info dialogs.

Every dialog is callback-based: instead of returning a value, it takes an
on_result callback and invokes it once the user answers. open_dialog pushes the
dialog onto the modal stack through screen_runner.run_screen and it is answered
on a later frame -- it never blocks the caller, so main.py's loop keeps running
(see ui/navigation/modal_stack.py). DialogScreen is a ModalScreen sized to its
message and centred on the surface it opens over.
"""

from fnmatch import fnmatchcase
import os
from pathlib import Path

import pygame

import data.constants as c
from data.platform import open_link
from data.settings_io import get_keybind
from ui import sound_effects
from ui.background_styles import DIALOG_STYLES
from ui.widgets import scrolling
from ui.navigation import screen_runner
from ui.navigation.modal_screen import ModalScreen
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets.text_utils import render_inline_text
from ui.widgets.ui_elements import Button, draw_text_input_background, lighten, process_text_input


class DialogScreen(ModalScreen):
    """A titled message box with answer buttons.

    A subclass sets its box width and extra height, adds its buttons with
    add_button, and draws anything else in draw_body. A dialog closes with
    answer(); run_screen then pops it and delivers the result.
    """
    #: Widest the box gets before it starts wrapping instead of growing.
    BOX_MAX_W = 520
    #: Minimum box height, and the fixed chrome above/below the message body.
    BOX_MIN_H = 200
    BOX_CHROME_H = 130
    #: Title centre and first body line centre, below the box top.
    TITLE_DY = 35
    BODY_DY = 75
    BODY_ALIGN = "center"
    #: Space between the box edge and the wrapped message, on each side.
    TEXT_MARGIN = 20
    #: Whether on_result takes the answer. The message popups just signal "closed".
    PASSES_RESULT = True
    #: The answer when the dialog is dismissed without a choice.
    DEFAULT_RESULT = None

    # These dialogs keep their own darker, higher-contrast look rather than the
    # modal panel palette: they interrupt whatever is on screen, including the
    # panels in that palette, so they have to read as sitting above it.
    OVERLAY_ALPHA = 180
    PANEL_STYLE = DIALOG_STYLES["main"]
    PANEL_BORDER = c.UI_TEXT_LIGHT
    PANEL_BORDER_WIDTH = 2
    TITLE_PRESET = "heading2"

    def __init__(self, surface, title, message, extra_h=0):
        super().__init__(None, title)
        self.background = surface.copy()
        self.result = self.DEFAULT_RESULT
        self.msg_font = fonts.get("normal")
        # draw_screen_panel places the title by its top edge.
        self.TITLE_Y_OFFSET = self.TITLE_DY - fonts.get(self.TITLE_PRESET).get_height() // 2

        box_w = min(self.BOX_MAX_W, surface.get_width() - 40)
        self.lines = (text_utils.wrap_text(message, self.msg_font, box_w - 2 * self.TEXT_MARGIN)
                      if message else [])
        box_h = max(self.BOX_MIN_H, self.BOX_CHROME_H + self.body_height() + extra_h)
        self.panel_rect = pygame.Rect(0, 0, box_w, box_h)
        self.panel_rect.center = (surface.get_width() // 2, surface.get_height() // 2)

    def body_height(self):
        return len(self.lines) * (self.msg_font.get_height() + 2)

    # -- answers -------------------------------------------------------- #

    def answer(self, result=None, sound=None):
        """Closes the dialog with `result`. Only the first answer counts."""
        if self.done:
            return
        if sound:
            sound_effects.play_ui_sound(sound)
        self.result = result
        self.done = True

    def is_cancel_key(self, key):
        """Escape, and the rebindable BACK key, cancel every dialog."""
        return key in (pygame.K_ESCAPE, get_keybind("BACK"))

    def cancel(self):
        """What Escape and BACK do."""
        self.answer(self.DEFAULT_RESULT)

    def handle_back_key(self):
        self.cancel()

    def handle_events(self, events):
        for event in events:
            if self.done:
                return
            for element in self.elements:
                element.handle_event(event)
            self.additional_events(event)

    def additional_events(self, event):
        if event.type == pygame.KEYDOWN:
            self.handle_key(event)

    def handle_key(self, event):
        """A key press. Escape and BACK cancel unless a subclass says otherwise."""
        if self.is_cancel_key(event.key):
            self.cancel()

    # -- drawing -------------------------------------------------------- #

    def add_button(self, rect, label, color, hover_color, callback, sound_kind=None):
        """An answer button in the dialog's own colors. Most answers play no sound."""
        button = Button(*rect.topleft, rect.size, "blue", label, callback, sound_kind=sound_kind)
        button.set_colors(color, hover_color)
        self.elements.append(button)
        return button

    def draw_body_lines(self, surface, offset_y=0):
        """Renders the wrapped message and returns the y below the last line."""
        y = self.panel_rect.y + self.BODY_DY + offset_y
        left_x, right_x = self.panel_rect.x + 40, self.panel_rect.right - 40
        for line in self.lines:
            line_surf = self.msg_font.render(line, True, (210, 210, 210))
            if self.BODY_ALIGN == "left":
                rect = line_surf.get_rect(midleft=(left_x, y))
            elif self.BODY_ALIGN == "right":
                rect = line_surf.get_rect(midright=(right_x, y))
            else:
                rect = line_surf.get_rect(center=(self.panel_rect.centerx, y))
            surface.blit(line_surf, rect)
            y += self.msg_font.get_height() + 2
        return y

    def draw_body(self, surface):
        self.draw_body_lines(surface)


def open_dialog(make_dialog, on_result):
    """Opens a dialog and answers on_result when it closes.

    make_dialog(surface) builds the dialog over the current display.
    """
    dialog = make_dialog(pygame.display.get_surface())

    def deliver():
        if on_result:
            if dialog.PASSES_RESULT:
                on_result(dialog.result)
            else:
                on_result()

    screen_runner.run_screen(dialog, deliver)


# --- Yes / No ---

class _YesNoModal(DialogScreen):
    BOX_MAX_W = 520
    BACK_BUTTON_GAP = 20
    BUTTON_MIN_W = 120
    BUTTON_TEXT_PADDING = 12

    def __init__(self, surface, title, message, yes_label, no_label, back_label=None, *, destructive=False):
        # Without a third button, closing or cancelling the dialog means No.
        self.DEFAULT_RESULT = None if back_label is not None else False
        super().__init__(surface, title, message)
        self.yes_label = yes_label
        self.no_label = no_label
        self.back_label = back_label
        labels = [yes_label, no_label] + ([back_label] if back_label is not None else [])
        btn_font = fonts.get("button")
        widths = [max(self.BUTTON_MIN_W, btn_font.size(label)[0] + 2 * self.BUTTON_TEXT_PADDING)
                  for label in labels]
        gap = self.BACK_BUTTON_GAP if back_label is not None else 2 * self.BACK_BUTTON_GAP
        x = self.panel_rect.centerx - (sum(widths) + gap * (len(widths) - 1)) // 2
        rects = []
        for width in widths:
            rects.append(pygame.Rect(x, self.panel_rect.bottom - 55, width, 40))
            x += width + gap
        self.yes_rect, self.no_rect = rects[:2]
        self.back_rect = rects[2] if back_label is not None else None

        green = ((0, 150, 0), (0, 190, 0))
        red = ((150, 0, 0), (190, 0, 0))
        yes_colors, no_colors = (red, green) if destructive else (green, red)
        self.add_button(self.yes_rect, yes_label, *yes_colors, lambda: self.answer(True))
        self.add_button(self.no_rect, no_label, *no_colors, lambda: self.answer(False))
        if back_label is not None:
            self.add_button(self.back_rect, back_label, (0, 100, 150), (0, 140, 190),
                            lambda: self.answer(None), sound_kind="back")

    def cancel(self):
        # The third button's Back sound plays for its keys too.
        self.answer(self.DEFAULT_RESULT, sound="back" if self.back_label is not None else None)

    def handle_key(self, event):
        if self.back_label is not None and event.key == pygame.K_g:
            self.cancel()
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_y):
            self.answer(True)
        elif event.key == pygame.K_n:
            self.answer(False)
        else:
            super().handle_key(event)


def ask_yes_no(title, message, on_result, yes_label="Yes", no_label="No", back_label=None, *, destructive=False):
    """Answers on_result(True/False) once the user picks Yes or No.

    An optional back_label adds a third button that returns None.
    Back and Escape also return None when this button is present.
    """
    open_dialog(lambda surface: _YesNoModal(surface, title, message, yes_label, no_label, back_label,
                                            destructive=destructive),
                on_result)


# --- Text input ---

# What makes the entry box read as "type here": a gold border, a hint while it is
# empty, and a caret that blinks.
INPUT_HINT = "Type here..."
CARET_BLINK_MS = 500
CARET_WIDTH = 2
# Clear's (color, hover color), keyed by whether there is text to clear.
CLEAR_COLORS = {True: ((135, 45, 45), (180, 65, 65)), False: ((85, 85, 85), (115, 115, 115))}


class _TextInputModal(DialogScreen):
    """A single-line text entry with Clear, OK and Cancel.

    char_allowed(unicode_char, current_text) -> bool decides which typed characters are accepted.
    validate(text) -> (value, error_message); value is None (with a message) when the text isn't acceptable yet.
    """

    # The entry box owns every key, including the FULLSCREEN key and keys bound to mouse clicks.
    listening_for = True
    BOX_MAX_W = 480
    BOX_MIN_H = 230
    BOX_CHROME_H = 210   # 120 of chrome plus the 90 the input row occupies

    def __init__(self, surface, title, message, initial_text, char_allowed, validate):
        super().__init__(surface, title, message)
        self.validate = validate
        self.text = str(initial_text) if initial_text is not None else ""
        self.error_text = ""
        self.char_allowed = char_allowed

        # Keep Clear in the input row, but outside the black text box: it is
        # easy to find without covering the value being entered.
        self.clear_rect = pygame.Rect(self.panel_rect.x + 40, self.panel_rect.bottom - 107, 64, 34)
        self.input_rect = pygame.Rect(self.clear_rect.right + 8, self.panel_rect.bottom - 110,
                                      self.panel_rect.right - (self.clear_rect.right + 8) - 40, 40)
        self.ok_rect = pygame.Rect(self.panel_rect.centerx - 140, self.panel_rect.bottom - 55, 120, 40)
        self.cancel_rect = pygame.Rect(self.panel_rect.centerx + 20, self.panel_rect.bottom - 55, 120, 40)

        self.clear_button = self.add_button(self.clear_rect, "Clear", *CLEAR_COLORS[False], self._clear)
        self.add_button(self.ok_rect, "OK", (0, 150, 0), (0, 190, 0), self._submit)
        self.add_button(self.cancel_rect, "Cancel", (150, 0, 0), (190, 0, 0), self.cancel)
        self._set_text(self.text)

    def _set_text(self, text):
        self.text = text
        self.error_text = ""
        # Clear is red while there is something to clear.
        self.clear_button.set_colors(*CLEAR_COLORS[bool(self.text)])

    def _submit(self):
        value, self.error_text = self.validate(self.text)
        if self.error_text == "":
            self.answer(value)

    def _draw_error(self, surface, center_y):
        if self.error_text:
            err_surf = fonts.get("small").render(self.error_text, True, (230, 100, 100))
            surface.blit(err_surf, err_surf.get_rect(center=(self.panel_rect.centerx, center_y)))

    def _clear(self):
        self._set_text("")

    def handle_key(self, event):
        if self.is_cancel_key(event.key):
            self.cancel()
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._submit()
        else:
            # Every ordinary text field uses this shared handler,
            # including Ctrl/Cmd+V and Shift+Insert clipboard paste.
            candidate = [self.text]

            def is_allowed(char):
                allowed = self.char_allowed(char, candidate[0])
                if allowed:
                    candidate[0] += char
                return allowed

            new_text, _status = process_text_input(event, self.text, validation_func=is_allowed)
            if new_text != self.text:
                self._set_text(new_text)

    def draw_body(self, surface):
        self.draw_body_lines(surface)
        border_color = (220, 80, 80) if self.error_text else c.COLOR_GOLD_HIGHLIGHT
        draw_text_input_background(surface, self.input_rect, active=True, border_color=border_color)
        text_rect = self.input_rect.inflate(-8, -6)
        input_surf = self.msg_font.render(self.text or INPUT_HINT, True,
                                          (255, 255, 255) if self.text else c.UI_TEXT_MUTED)
        # A value wider than the box slides left so the caret stays in view.
        shift = min(0, text_rect.width - CARET_WIDTH - 4 - input_surf.get_width()) if self.text else 0
        text_x = text_rect.x + 2 + shift
        surface.set_clip(text_rect)
        surface.blit(input_surf, input_surf.get_rect(midleft=(text_x, self.input_rect.centery)))
        if pygame.time.get_ticks() // CARET_BLINK_MS % 2 == 0:
            caret_x = text_x + (input_surf.get_width() if self.text else 0) + 1
            pygame.draw.rect(surface, (255, 255, 255),
                             (caret_x, text_rect.y + 2, CARET_WIDTH, text_rect.height - 4))
        surface.set_clip(None)

        self._draw_error(surface, self.input_rect.y - 14)


def ask_string(title, message, on_result, initial="", allow_empty=True, is_valid_char=None,
               max_length=None):
    """Answers on_result(str) once confirmed, or on_result(None) if cancelled.

    is_valid_char(char) limits the typed and pasted characters. The default accepts printable characters.
    max_length stops new characters when the text reaches that length.
    """
    def char_allowed(ch, current_text):
        if max_length is not None and len(current_text) >= max_length:
            return False
        return is_valid_char(ch) if is_valid_char else ch.isprintable()

    def validate(text):
        if not allow_empty and not text.strip():
            return None, "This field cannot be empty."
        return text, ""

    open_dialog(lambda surface: _TextInputModal(surface, title, message, initial, char_allowed, validate),
                on_result)


# --- Messages ---

_KIND_ACCENTS = {
    "info": (80, 150, 220),
    "success": (60, 170, 90),
    "warning": (210, 160, 40),
    "error": (200, 70, 70),
}


class _MessageModal(DialogScreen):
    """A titled message with one OK button. The "info" kind is the blue popup:
    it plays Info.mp3 when it opens and Back.wav when it closes.

    Every message popup shares this scrolling body, including help text and
    Credits entries (person_info._PersonInfoModal). A box taller than the
    window stops at the window edge. Its content then scrolls with a draggable
    scrollbar, the mouse wheel, Up and Down, and Page Up and Page Down, while OK
    stays visible.

    A subclass adds content below the message: it reports where that content
    ends with set_content_bottom, draws it in draw_extra_content, and answers
    clicks in handle_content_click.
    """
    BOX_MAX_W = 520
    BOX_CHROME_H = 170   # 110 of chrome plus the 60 the OK row occupies
    PANEL_BORDER_WIDTH = 3
    PASSES_RESULT = False
    #: The scrollbar sits in the right margin, so text never runs under it.
    TEXT_MARGIN = 40
    CONTENT_BUTTON_GAP = 10
    VIEWPORT_MARGIN = 20
    SCROLLBAR_WIDTH = 15
    SCROLLBAR_GAP = 12

    def __init__(self, surface, title, message, kind, inline_parts=None, extra_h=0, *, align=None):
        if align is not None:
            self.BODY_ALIGN = align
        self.accent = _KIND_ACCENTS.get(kind, _KIND_ACCENTS["info"])
        self.is_info = self.accent == _KIND_ACCENTS["info"]
        if self.is_info:
            sound_effects.play_ui_sound("info")
        self.inline_lines = (render_inline_text(inline_parts, fonts.get("normal"),
                             max(1, min(self.BOX_MAX_W, surface.get_width() - 40) - 2 * self.TEXT_MARGIN),
                             (210, 210, 210)) if inline_parts is not None else None)
        self.inline_height = sum(line.get_height() + 2 for line in self.inline_lines or [])
        super().__init__(surface, title, message, extra_h=extra_h)
        self.panel_rect.height = min(self.panel_rect.height, surface.get_height() - 2 * self.VIEWPORT_MARGIN)
        self.panel_rect.centery = surface.get_height() // 2
        self.PANEL_BORDER = self.accent
        self.ok_rect = pygame.Rect(self.panel_rect.centerx - 60, self.panel_rect.bottom - 55, 120, 40)
        self.add_button(self.ok_rect, "OK", self.accent, lighten(self.accent), self.answer,
                        sound_kind="back" if self.is_info else "click")

        # Plain lines are drawn centred on BODY_DY, so the content starts half
        # a line above it.
        self.content_rect = pygame.Rect(
            self.panel_rect.x + self.TEXT_MARGIN,
            self.panel_rect.y + self.BODY_DY - self.msg_font.get_height() // 2,
            self.panel_rect.width - 2 * self.TEXT_MARGIN, 0)
        self.content_rect.height = max(
            0, self.ok_rect.top - self.CONTENT_BUTTON_GAP - self.content_rect.top)
        self.set_content_bottom(self.content_rect.top + self.body_height())

    # -- scrolling ------------------------------------------------------ #

    def set_content_bottom(self, bottom):
        """Records where the unscrolled content ends, which sets how far it scrolls."""
        self.scroll.limit = min(0, self.content_rect.bottom - bottom)
        self._set_scroll(self.scroll.value)

    def _scrollbar_rects(self):
        return (self.content_rect.right + self.SCROLLBAR_GAP, self.content_rect.top,
                self.content_rect.height)

    def _set_scroll(self, value):
        scroll = self.scroll
        scroll.value = max(scroll.limit, min(0, value))
        # Kept current between frames, so a click before the first draw hits the bar.
        scroll.track, scroll.handle = scrolling.get_standard_scrollbar_rects(
            scroll.value, scroll.limit, *self._scrollbar_rects(), width=self.SCROLLBAR_WIDTH)

    def _scroll_key_step(self, key):
        return {pygame.K_DOWN: c.SCROLL_STEP, pygame.K_UP: -c.SCROLL_STEP,
                pygame.K_PAGEDOWN: self.content_rect.height,
                pygame.K_PAGEUP: -self.content_rect.height}.get(key, 0)

    def cancel(self):
        """Closes the popup. The blue popup closes with the Back sound."""
        self.answer(sound="back" if self.is_info else None)

    def handle_key(self, event):
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE) or self.is_cancel_key(event.key):
            self.cancel()
        else:
            self._set_scroll(self.scroll.value - self._scroll_key_step(event.key))

    def body_height(self):
        if self.inline_lines is None:
            return super().body_height()
        return self.inline_height

    def draw_body_lines(self, surface, offset_y=0):
        clip = surface.get_clip()
        surface.set_clip(clip.clip(self.content_rect))
        try:
            if self.inline_lines is None:
                return super().draw_body_lines(surface, offset_y + self.scroll.value)
            y = self.content_rect.top + offset_y + self.scroll.value
            for line in self.inline_lines:
                surface.blit(line, (self.content_rect.left, y))
                y += line.get_height() + 2
            return y
        finally:
            surface.set_clip(clip)

    def additional_events(self, event):
        if event.type == pygame.KEYDOWN:
            self.handle_key(event)
        elif event.type == pygame.MOUSEWHEEL:
            self._set_scroll(self.scroll.value + event.y * c.SCROLL_STEP)
        elif event.type == pygame.MOUSEMOTION and self.scroll.bar_drag:
            self.scroll.snap(event.pos)
            self._set_scroll(self.scroll.value)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.scroll.bar_drag = False
        elif event.type == pygame.WINDOWFOCUSLOST:
            self.scroll.bar_drag = False
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.scroll.press_scrollbar(event.pos):
                self._set_scroll(self.scroll.value)
            elif self.content_rect.collidepoint(event.pos):
                self.handle_content_click(event.pos)

    def handle_content_click(self, pos):
        """A click on the visible content. Return True when it was used."""
        return False

    def draw_extra_content(self, surface):
        """Content below the message, drawn clipped to the scrolled content area."""
        pass

    def draw_body(self, surface):
        self.draw_body_lines(surface)
        clip = surface.get_clip()
        surface.set_clip(clip.clip(self.content_rect))
        try:
            self.draw_extra_content(surface)
        finally:
            surface.set_clip(clip)
        self.scroll.draw_scrollbar(surface, *self._scrollbar_rects(), width=self.SCROLLBAR_WIDTH)


#: Help content.
def show_message(title, message, kind="info", on_result=None, *, inline_parts=None, align=None):
    """Drop-in replacement for messagebox.showinfo / showwarning / showerror.

    `kind` picks the accent color: "info", "success", "warning", or "error".
    `align` sets plain message lines to "left", "center", or "right". The default is centered.
    on_result, if given, is called (with no arguments) once the user dismisses it.
    """
    open_dialog(lambda surface: _MessageModal(surface, title, message, kind, inline_parts, align=align),
                on_result)


def show_info(title, message, on_result=None, *, inline_parts=None, align=None):
    show_message(title, message, kind="info", on_result=on_result, inline_parts=inline_parts,
                 align=align)


def show_success(title, message, on_result=None):
    show_message(title, message, kind="success", on_result=on_result)


def show_error(title, message, on_result=None):
    show_message(title, message, kind="error", on_result=on_result)


# --- Person info (credits) ---

_LINK_COLOR = (100, 100, 255)
_LINK_HOVER_COLOR = (255, 255, 0)
_IMAGE_SIZE = 40
_IMAGE_TEXT_GAP = 12
_IMAGE_ROW_GAP = 8
_IMAGE_COLUMNS = 2
_IMAGE_COLUMN_GAP = 20
_CONTENT_GAP = 20


def _credit_patterns(image, key):
    """Read an "include" or "exclude" entry: one glob or a list of globs."""
    patterns = image.get(key, [])
    if isinstance(patterns, str):
        patterns = [patterns]
    return [pattern.replace("\\", "/") for pattern in patterns]


def _matches_credit_pattern(path, relative, patterns):
    return any(fnmatchcase(path.name, pattern) or fnmatchcase(relative, pattern) for pattern in patterns)


def expand_credit_images(images):
    """Expand PNG directories at popup creation, preserving descriptor order.

    Directory entries optionally recurse, keep only files that match "include"
    globs, and leave out files that match "exclude" globs. Both match the filename
    or the relative path. Relative labels distinguish identically named art in culture
    subfolders. Explicit image paths and their custom labels remain supported.
    Reopening the popup discovers newly added files; drawing never scans disk.
    """
    expanded = []
    for image in images or []:
        if ("path" in image) == ("directory" in image):
            raise ValueError("A credits image entry needs exactly one of 'path' or 'directory'.")
        if "path" in image:
            expanded.append(dict(image))
            continue
        directory = Path(image["directory"])
        if not directory.is_dir():
            raise NotADirectoryError(f"Credits image directory does not exist: {directory}")
        include = _credit_patterns(image, "include")
        exclude = _credit_patterns(image, "exclude")
        files = directory.rglob("*") if image.get("recursive", False) else directory.iterdir()
        files = sorted((path for path in files if path.is_file() and path.suffix.lower() == ".png"),
                       key=lambda path: (path.relative_to(directory).as_posix().casefold(),
                                         path.relative_to(directory).as_posix()))
        for path in files:
            relative = path.relative_to(directory).as_posix()
            if ((include and not _matches_credit_pattern(path, relative, include))
                    or _matches_credit_pattern(path, relative, exclude)):
                continue
            expanded.append({"path": path.as_posix(), "text": relative})
    return expanded


class _PersonInfoModal(_MessageModal):
    """The blue information popup for a Credits entry: a title, an optional
    free-text info section, optional labeled images, and clickable links below it.

    Scrolling comes from _MessageModal, the same as every other message popup."""

    def __init__(self, surface, name, info_text, links, align="center", images=None):
        self.align = align if align in ("left", "center", "right") else "center"
        self.BODY_ALIGN = self.align
        self.links = links or []
        self.link_font = fonts.get("normal")
        self.image_rows = []
        images = expand_credit_images(images)
        self.image_columns = min(_IMAGE_COLUMNS, len(images))

        # Load and fit images/labels once when opening the popup, keeping draw
        # cache-only. Nearest-neighbor scaling preserves the pixel artwork.
        box_w = min(self.BOX_MAX_W, surface.get_width() - 40)
        columns = max(1, self.image_columns)
        cell_w = (box_w - 2 * self.TEXT_MARGIN - _IMAGE_COLUMN_GAP * (columns - 1)) // columns
        label_w = max(1, cell_w - _IMAGE_SIZE - _IMAGE_TEXT_GAP)
        loaded_images = {}
        for image in images:
            path = image["path"]
            if path not in loaded_images:
                source = pygame.image.load(path)
                scale = _IMAGE_SIZE / max(source.get_size())
                size = tuple(max(1, round(dimension * scale)) for dimension in source.get_size())
                loaded_images[path] = pygame.transform.scale(source, size)
            label = image.get("text", os.path.basename(path))
            lines = text_utils.wrap_text(label, self.link_font, label_w)
            labels = [self.link_font.render(line, True, c.UI_TEXT_LIGHT) for line in lines]
            text_h = len(labels) * (self.link_font.get_height() + 2)
            self.image_rows.append({
                "image": loaded_images[path], "labels": labels,
                "height": max(_IMAGE_SIZE, text_h),
                "width": _IMAGE_SIZE + _IMAGE_TEXT_GAP + max((s.get_width() for s in labels), default=0),
            })
        grid_rows = [self.image_rows[i:i + columns]
                     for i in range(0, len(self.image_rows), columns)]
        images_h = sum(max(cell["height"] for cell in row) + _IMAGE_ROW_GAP for row in grid_rows)

        links_h = len(self.links) * (self.link_font.get_height() + 8)
        super().__init__(surface, name, info_text, "info",
                         extra_h=images_h + (_CONTENT_GAP if self.image_rows else 0)
                         + links_h + (_CONTENT_GAP if self.links else 0))

        self.name = name
        left_x, right_x = self.content_rect.left, self.content_rect.right
        self.link_rects = []
        y = self.panel_rect.y + self.BODY_DY + self.body_height()
        if self.image_rows:
            y += _CONTENT_GAP
            for grid_row in grid_rows:
                row_h = max(cell["height"] for cell in grid_row)
                for column, cell in enumerate(grid_row):
                    cell_left = left_x + column * (cell_w + _IMAGE_COLUMN_GAP)
                    if self.align == "left":
                        x = cell_left
                    elif self.align == "right":
                        x = cell_left + cell_w - cell["width"]
                    else:
                        x = cell_left + (cell_w - cell["width"]) // 2
                    cell["rect"] = pygame.Rect(x, y, cell["width"], row_h)
                    cell["image_rect"] = cell["image"].get_rect(
                        center=(x + _IMAGE_SIZE // 2, cell["rect"].centery))
                y += row_h + _IMAGE_ROW_GAP
        y += _CONTENT_GAP if self.links else 0
        for link in self.links:
            w = self.link_font.size(link.get("text", ""))[0]
            if self.align == "left":
                x = left_x
            elif self.align == "right":
                x = right_x - w
            else:
                x = self.panel_rect.centerx - w // 2
            self.link_rects.append(pygame.Rect(x, y, w, self.link_font.get_height()))
            y += self.link_font.get_height() + 8
        self.set_content_bottom(y)

    def handle_content_click(self, pos):
        for rect, link in zip(self.link_rects, self.links):
            if link.get("url") and rect.move(0, self.scroll.value).collidepoint(pos):
                open_link(link["url"])
                return True
        return False

    def draw_extra_content(self, surface):
        mx, my = pygame.mouse.get_pos()
        for row in self.image_rows:
            surface.blit(row["image"], row["image_rect"].move(0, self.scroll.value))
            text_h = len(row["labels"]) * (self.link_font.get_height() + 2)
            y = row["rect"].centery - text_h // 2 + self.scroll.value
            for label in row["labels"]:
                surface.blit(label, (row["rect"].left + _IMAGE_SIZE + _IMAGE_TEXT_GAP, y))
                y += self.link_font.get_height() + 2
        for rect, link in zip(self.link_rects, self.links):
            rect = rect.move(0, self.scroll.value)
            has_url = bool(link.get("url"))
            is_hovered = has_url and rect.collidepoint(mx, my)
            color = _LINK_HOVER_COLOR if is_hovered else (_LINK_COLOR if has_url else c.UI_TEXT_LIGHT)
            surface.blit(self.link_font.render(link.get("text", ""), True, color), rect.topleft)
            if is_hovered:
                pygame.draw.line(surface, color, (rect.left, rect.bottom), (rect.right, rect.bottom), 2)

def show_person_info(name, info_text="", links=None, align="center", on_result=None, *, images=None):
    """Popup with free-text info about `name`, plus a list of clickable links below it.

    links is a list of {"text": str, "url": str} dicts; each renders as its own
    clickable line and opens its url in a browser when clicked. align controls
    the info text's horizontal alignment: "left", "center" (default), or "right".
    images is a list of {"path": str, "text": str} entries displayed in two
    columns between the info and links. Entries may instead use "directory",
    optional "recursive": True, "include" and "exclude": [filename/relative-path globs].
    Only PNG files are discovered. Labels default to filenames/relative paths. Overflow
    content scrolls like every message popup (see _MessageModal) while OK stays visible.
    """
    open_dialog(lambda surface: _PersonInfoModal(surface, name, info_text, links, align, images),
                on_result)
