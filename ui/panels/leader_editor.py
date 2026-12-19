"""A person's name, title and portrait: the player's leader, from the Politics
panel's portrait, or a recruited general, from the general picker (no title).
A searchable list shows the available portrait files. Choosing a portrait
also names the person after it (its file name) when the name is blank or
matches the currently selected portrait, and keeps the window open, so
everything can be changed at once. The name is grey when a portrait change
will replace it and white otherwise. A name that differs from the portrait's
shows (CUSTOM) beside it. The default and generic portraits are no one's, so
choosing one keeps the name. Each change redraws the screen behind the window, so
the screen behind shows it at once.
"""

import os

import pygame

import data.constants as c
from data import queries
from ui import dialogs
from ui.dialogs.list_select_screen import ListSelectScreen
from ui.widgets.ui_elements import Button

PORTRAIT_SIZE = 48
SIDE_PAD = 20
SCROLLBAR_SPACE = 40
FIELD_Y = 60
FIELD_HEIGHT = 34
FIELD_GAP = 10
#: The longest name or title.
LEADER_TEXT_MAX_LENGTH = 60
#: The record keys a window edits: a leader's in their country's record, a general's in theirs.
LEADER_FIELDS = {"name": "leader_name", "title": "leader_title", "portrait": "portrait_data"}
GENERAL_FIELDS = {"name": "name", "title": None, "portrait": "portrait"}
#: Portraits that give no name: choosing one keeps the name, and no name is (CUSTOM) beside one.
NAMELESS_PORTRAITS = {os.path.basename(c.DEFAULT_PORTRAIT_PATH), c.GENERIC_PORTRAIT_FILE}
#: Where the pointer is reported while the screen behind is redrawn, so nothing there shows hover.
POINTER_AWAY = (-10000, -10000)


def _portrait_name(file_name):
    """The name a portrait file gives a person: the file name without its extension."""
    return os.path.splitext(file_name)[0]


class LeaderEditScreen(ListSelectScreen):
    PANEL_SIZE = (640, 600)
    ROW_HEIGHT = 64
    SEARCH_BOX_Y = FIELD_Y + FIELD_HEIGHT + 14
    ROW_TOP = SEARCH_BOX_Y + 34 + 16

    def __init__(self, map_screen, title, record_of, fields, draw_behind):
        """record_of() is the edited record, and fields its keys (LEADER_FIELDS or
        GENERAL_FIELDS). draw_behind(surface) refreshes and draws the screen this
        window covers."""
        self.record_of = record_of
        self.fields = fields
        self.draw_behind = draw_behind
        items = [(_portrait_name(name), name) for name in queries.portrait_files()]
        super().__init__(map_screen, title, "", items, self.set_portrait, close_on_select=False,
                         background_draw=self.redraw_behind, selected_value=record_of().get(fields["portrait"]))

    @property
    def record(self):
        return self.record_of()

    # --- Changes ------------------------------------------------------------

    def _name_follows_portrait(self):
        """True when choosing a portrait replaces the name (blank or matching the current portrait)."""
        name = self.record.get(self.fields["name"], "") or ""
        if not name.strip():
            return True
        portrait = self.record.get(self.fields["portrait"])
        return bool(portrait) and portrait not in NAMELESS_PORTRAITS and name == _portrait_name(portrait)

    def set_portrait(self, file_name):
        if file_name not in NAMELESS_PORTRAITS and self._name_follows_portrait():
            self.record[self.fields["name"]] = _portrait_name(file_name)
        self.record[self.fields["portrait"]] = file_name
        self.selected_value = file_name

    def name_label(self):
        """The name, with (CUSTOM) when it is not the portrait's."""
        name = self.record.get(self.fields["name"], "") or ""
        portrait = self.record.get(self.fields["portrait"])
        if name.strip() and portrait and portrait not in NAMELESS_PORTRAITS and name != _portrait_name(portrait):
            return f"{name} (CUSTOM)"
        return name

    def redraw_behind(self, surface):
        """Draws the covered screen, as it now is, into this window's background."""
        real = pygame.mouse.get_pos
        pygame.mouse.get_pos = lambda: POINTER_AWAY
        try:
            self.draw_behind(surface)
        finally:
            pygame.mouse.get_pos = real

    def select(self, item):
        super().select(item)
        self.refresh_ui()

    def edit_text(self, field, allow_empty):
        def apply(text):
            if text is not None:
                self.record[field] = text.strip()
                self.refresh_ui()
                if self.background is not None:
                    self.redraw_behind(self.background)

        dialogs.ask_string(self.title, "", apply, initial=self.record.get(field, ""), allow_empty=allow_empty,
                           max_length=LEADER_TEXT_MAX_LENGTH)

    # --- Layout -------------------------------------------------------------

    def refresh_ui(self):
        p = self.panel_rect
        self.elements = [Button(p.right - 44, p.y + 14, (28, 28), "red", "X", self.exit_screen,
                                font_preset="tiny", sound_kind="back")]
        # The name and any title, each a button that asks for a new one.
        name_color = c.UI_TEXT_MUTED if self._name_follows_portrait() else (255, 255, 255)
        fields = [(self.fields["name"], self.name_label(), False, name_color)]
        if self.fields["title"]:
            fields.append((self.fields["title"], self.record.get(self.fields["title"], ""), True, (255, 255, 255)))
        width = (p.width - 2 * SIDE_PAD - FIELD_GAP * (len(fields) - 1)) // len(fields)
        for index, (field, label, allow_empty, text_color) in enumerate(fields):
            button = Button(p.x + SIDE_PAD + index * (width + FIELD_GAP), p.y + FIELD_Y, (width, FIELD_HEIGHT),
                            "blue", label or "-",
                            lambda f=field, empty=allow_empty: self.edit_text(f, empty), font_preset="normal")
            button.fit_text = True
            button.text_color = text_color
            self.elements.append(button)

        self.visible_items = self._filtered_items()
        search_bottom = p.y + self.SEARCH_BOX_Y + self.SEARCH_BOX_HEIGHT
        cull_top, cull_bottom = search_bottom + 8, p.bottom - 20
        self.scroll.content_rect = pygame.Rect(p.x, cull_top, p.width, cull_bottom - cull_top)
        size = (PORTRAIT_SIZE, PORTRAIT_SIZE)
        for index, y in self.layout_list_rows(len(self.visible_items), self.ROW_HEIGHT, p.y + self.ROW_TOP,
                                              view_h=cull_bottom - p.y - self.ROW_TOP,
                                              cull_top=cull_top, cull_bottom=cull_bottom):
            item = self.visible_items[index]
            label, file_name = item
            row = Button(p.x + SIDE_PAD, y, (p.width - SIDE_PAD - SCROLLBAR_SPACE, self.ROW_HEIGHT - 6), "blue",
                         label, lambda it=item: self.select(it),
                         image=queries.load_portrait_file(file_name, size), sound_kind=None)
            row.text_align = "left"
            row.is_selected = file_name == self.selected_value
            self.add_list_row(row)

    def draw_foreground(self, surface):
        top = self.panel_rect.y + self.ROW_TOP
        self.draw_list_scrollbar(surface, self.panel_rect.right - 30, top, self.panel_rect.bottom - 20 - top)
