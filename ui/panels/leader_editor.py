"""The player's leader, edited from the Politics panel's portrait: the leader's
name and title, and a searchable list of the portraits in assets/portraits.
Choosing a portrait also names the leader after it (its file name), and keeps
the window open, so all three can be changed at once. A name that differs from
the portrait's shows (CUSTOM) beside it. Each change redraws the screen behind
the window, so the Politics panel shows it at once.
"""

import os

import pygame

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
#: The longest leader name or title.
LEADER_TEXT_MAX_LENGTH = 60
#: Where the pointer is reported while the screen behind is redrawn, so nothing there shows hover.
POINTER_AWAY = (-10000, -10000)


def _portrait_name(file_name):
    """The name a portrait file gives a leader: the file name without its extension."""
    return os.path.splitext(file_name)[0]


class LeaderEditScreen(ListSelectScreen):
    PANEL_SIZE = (640, 600)
    ROW_HEIGHT = 64
    SEARCH_BOX_Y = FIELD_Y + FIELD_HEIGHT + 14
    ROW_TOP = SEARCH_BOX_Y + 34 + 16

    def __init__(self, map_screen, country_id, draw_behind):
        """draw_behind(surface) refreshes and draws the screen this window covers."""
        self.country_id = country_id
        self.draw_behind = draw_behind
        nation = map_screen.world.nation_data[country_id]
        items = [(_portrait_name(name), name) for name in queries.portrait_files()]
        super().__init__(map_screen, "Leader", "", items, self.set_portrait, close_on_select=False,
                         background_draw=self.redraw_behind, selected_value=nation.get("portrait_data"))

    @property
    def nation(self):
        return self.map_screen.world.nation_data[self.country_id]

    # --- Changes ------------------------------------------------------------

    def set_portrait(self, file_name):
        self.nation["portrait_data"] = file_name
        self.nation["leader_name"] = _portrait_name(file_name)
        self.selected_value = file_name

    def name_label(self):
        """The leader's name, with (CUSTOM) when it is not the portrait's."""
        name = self.nation.get("leader_name", "")
        portrait = self.nation.get("portrait_data")
        if portrait and name != _portrait_name(portrait):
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
                self.nation[field] = text.strip()
                self.refresh_ui()
                if self.background is not None:
                    self.redraw_behind(self.background)

        dialogs.ask_string("Leader", "", apply, initial=self.nation.get(field, ""), allow_empty=allow_empty,
                           max_length=LEADER_TEXT_MAX_LENGTH)

    # --- Layout -------------------------------------------------------------

    def refresh_ui(self):
        p = self.panel_rect
        self.elements = [Button(p.right - 44, p.y + 14, (28, 28), "red", "X", self.exit_screen,
                                font_preset="tiny", sound_kind="back")]
        # The name and the title, each a button that asks for a new one.
        width = (p.width - 2 * SIDE_PAD - FIELD_GAP) // 2
        labels = {"leader_name": self.name_label(), "leader_title": self.nation.get("leader_title", "")}
        for index, (field, allow_empty) in enumerate((("leader_name", False), ("leader_title", True))):
            button = Button(p.x + SIDE_PAD + index * (width + FIELD_GAP), p.y + FIELD_Y, (width, FIELD_HEIGHT),
                            "blue", labels[field] or "-",
                            lambda f=field, empty=allow_empty: self.edit_text(f, empty), font_preset="normal")
            button.fit_text = True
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
