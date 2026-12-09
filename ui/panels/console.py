"""The console window: opened and closed with `, dragged from anywhere on it,
and drawn over every screen. It takes the keyboard while open; clicks outside it
reach the screen underneath. While the pointer is over it, the screens beneath
see the pointer off-screen (mouse_hidden), so nothing behind it shows hover or
tooltips. Ctrl+Z and Ctrl+Y undo and redo edits to the typed line, including the
clearing that sends it. "clear" empties the window.

Lines typed are run by the caller's execute(text) -> (lines, ok), through
run_pending, which the main loop calls only while the world is not changing
(screens/game/console_commands.py holds the commands).
"""

from contextlib import contextmanager

import pygame

import data.constants as c
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils, ui_elements
from ui.widgets.ui_elements import TextField

SIZE = (640, 320)
START = (40, 120)
PAD = 8
TITLE_HEIGHT = 30
FIELD_HEIGHT = 32
CLOSE_SIZE = 22
LINE_LIMIT = 300
UNDO_LIMIT = 100
PANEL_COLOR = (30, 30, 38)
BORDER_COLOR = (200, 150, 50)
ECHO_COLOR = c.UI_TEXT_MUTED
RESULT_COLOR = c.UI_TEXT_BRIGHT
ERROR_COLOR = (255, 130, 130)
#: Where the screens beneath see the pointer while it is over the console.
OFFSCREEN = (-10000, -10000)


class ConsoleWindow:
    def __init__(self):
        self.is_open = False
        self.rect = pygame.Rect(START, SIZE)
        self.lines = []
        self.pending = []
        #: Lines scrolled up from the newest.
        self.scroll = 0
        self.drag_offset = None
        #: Earlier and undone texts of the typed line.
        self.undo = []
        self.redo = []
        self.field = TextField(0, 0, SIZE[0] - 2 * PAD, FIELD_HEIGHT, max_length=200,
                               on_submit=self._submit, font_preset="small")
        self._place()

    # --- Layout -------------------------------------------------------------

    def _place(self):
        self.rect.clamp_ip(pygame.Rect(0, 0, c.SCREEN_WIDTH, c.SCREEN_HEIGHT))
        self.field.rect.topleft = (self.rect.x + PAD, self.rect.bottom - PAD - FIELD_HEIGHT)

    def _close_rect(self):
        return pygame.Rect(self.rect.right - PAD - CLOSE_SIZE, self.rect.y + (TITLE_HEIGHT - CLOSE_SIZE) // 2,
                           CLOSE_SIZE, CLOSE_SIZE)

    def _output_rect(self):
        top = self.rect.y + TITLE_HEIGHT
        return pygame.Rect(self.rect.x + PAD, top, self.rect.width - 2 * PAD, self.field.rect.y - PAD - top)

    def _visible_count(self):
        return max(1, self._output_rect().height // fonts.get("small").get_linesize())

    # --- Lines --------------------------------------------------------------

    def print(self, lines, color=RESULT_COLOR):
        width = self._output_rect().width
        for line in lines:
            for wrapped in text_utils.wrap_text(line, fonts.get("small"), width) or [""]:
                self.lines.append((wrapped, color))
        del self.lines[:-LINE_LIMIT]
        self.scroll = 0

    def _submit(self):
        text = self.field.text.strip()
        self.field.set_text("")
        self.field.active = True
        if text.casefold().split()[:1] == ["clear"]:
            self.lines.clear()
            self.scroll = 0
        elif text:
            self.print([f"> {text}"], ECHO_COLOR)
            self.pending.append(text)

    def run_pending(self, execute):
        """Run the lines typed since the last call."""
        for text in self.pending:
            lines, ok = execute(text)
            self.print(lines, RESULT_COLOR if ok else ERROR_COLOR)
        self.pending.clear()

    # --- Input --------------------------------------------------------------

    def toggle(self):
        self.is_open = not self.is_open
        self.field.active = self.is_open
        self.drag_offset = None

    def handle_events(self, events, *, typing_elsewhere=False):
        """Take the events meant for the console and return the rest."""
        remaining = []
        for event in events:
            if (event.type == pygame.KEYDOWN and event.key == pygame.K_BACKQUOTE
                    and (self.is_open or not typing_elsewhere)):
                self.toggle()
                if self.covers_mouse():
                    remaining.append(self._offscreen_motion())
            elif not self.is_open:
                remaining.append(event)
            elif event.type == pygame.KEYDOWN:
                ctrl = (event.mod | pygame.key.get_mods()) & (pygame.KMOD_CTRL | pygame.KMOD_GUI)
                if event.key == pygame.K_ESCAPE:
                    self.toggle()
                elif ctrl and event.key == pygame.K_z:
                    self._restore(self.undo, self.redo)
                elif ctrl and event.key == pygame.K_y:
                    self._restore(self.redo, self.undo)
                else:
                    before = self.field.text
                    self.field.handle_event(event)
                    self.field.active = True
                    if self.field.text != before:
                        self.undo.append(before)
                        del self.undo[:-UNDO_LIMIT]
                        self.redo.clear()
            elif event.type == pygame.TEXTINPUT:
                continue
            else:
                passed = self._handle_mouse(event)
                if passed is not None:
                    remaining.append(passed)
        return remaining

    def _restore(self, source, target):
        """Bring back the last text of source, keeping the current one in target."""
        if source:
            target.append(self.field.text)
            self.field.set_text(source.pop())

    def covers_mouse(self):
        """Whether the pointer is over the open console or dragging it."""
        return self.is_open and (self.drag_offset is not None or self.rect.collidepoint(pygame.mouse.get_pos()))

    @staticmethod
    def _offscreen_motion():
        return pygame.event.Event(pygame.MOUSEMOTION, pos=OFFSCREEN, rel=(0, 0), buttons=(0, 0, 0))

    @contextmanager
    def mouse_hidden(self):
        """While the pointer is over the console, report it off-screen to the screens beneath."""
        if not self.covers_mouse():
            yield
            return
        real = pygame.mouse.get_pos
        pygame.mouse.get_pos = lambda: OFFSCREEN
        try:
            yield
        finally:
            pygame.mouse.get_pos = real

    def _handle_mouse(self, event):
        """The event to pass on: the event itself, a move off-screen while the pointer
        is over the console, or None when the console used it."""
        if event.type == pygame.MOUSEBUTTONDOWN:
            if not self.rect.collidepoint(event.pos):
                return event
            if event.button == 1:
                if self._close_rect().collidepoint(event.pos):
                    self.toggle()
                else:
                    self.drag_offset = (event.pos[0] - self.rect.x, event.pos[1] - self.rect.y)
            return None
        if event.type == pygame.MOUSEBUTTONUP:
            dragged = self.drag_offset is not None
            self.drag_offset = None
            return None if dragged or self.rect.collidepoint(event.pos) else event
        if event.type == pygame.MOUSEMOTION:
            if self.drag_offset is not None:
                self.rect.topleft = (event.pos[0] - self.drag_offset[0], event.pos[1] - self.drag_offset[1])
                self._place()
            elif not self.rect.collidepoint(event.pos):
                return event
            return self._offscreen_motion()
        if event.type == pygame.MOUSEWHEEL and self.rect.collidepoint(pygame.mouse.get_pos()):
            hidden = max(0, len(self.lines) - self._visible_count())
            self.scroll = max(0, min(hidden, self.scroll + event.y))
            return None
        return event

    # --- Drawing ------------------------------------------------------------

    def draw(self, surface):
        if not self.is_open:
            return
        font = fonts.get("small")
        ui_elements.draw_pixel_panel(surface, self.rect, PANEL_COLOR, BORDER_COLOR)
        title = font.render("Console", True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(title, title.get_rect(midleft=(self.rect.x + PAD, self.rect.y + TITLE_HEIGHT // 2)))
        close = self._close_rect()
        ui_elements.draw_pixel_button(surface, close, (150, 0, 0))
        mark = font.render("X", True, (255, 255, 255))
        surface.blit(mark, mark.get_rect(center=close.center))

        output = self._output_rect()
        count = self._visible_count()
        end = len(self.lines) - self.scroll
        y = output.bottom - min(count, end) * font.get_linesize()
        for text, color in self.lines[max(0, end - count):end]:
            surface.blit(font.render(text, True, color), (output.x, y))
            y += font.get_linesize()
        self.field.draw(surface)
