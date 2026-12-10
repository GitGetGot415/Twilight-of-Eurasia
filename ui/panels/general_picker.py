"""An army's commander picker: its country's active generals with their portraits
and skills, sorted by name or by a skill and searchable by name, like HoI4's
commander list. A general who commands another army shows its name and moves
when chosen; Unassign leaves the army without one.
"""

import pygame

import data.constants as c
from data import queries
from ui.dialogs.list_select_screen import ListSelectScreen
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import scrolling
from ui.widgets.ui_elements import Button

STAT_ICONS = {"attack": "Attack", "defense": "Shield", "speed": "Lightning"}
PORTRAIT_SIZE = 48
STAT_WIDTH = 56
HEADER_HEIGHT = 32
SIDE_PAD = 20
SCROLLBAR_SPACE = 40
STRIP_HEIGHT = 14
STRIP_ICON = 10


class GeneralPickerScreen(ListSelectScreen):
    PANEL_SIZE = (640, 580)
    ROW_HEIGHT = 64
    HEADER_Y = 138
    ROW_TOP = HEADER_Y + HEADER_HEIGHT + 10
    FOOTER_HEIGHT = 64

    def __init__(self, game_state, army, generals, commands, on_confirm):
        """generals: {id: record} of the active generals. commands: {general id: army name}
        for those leading another army. on_confirm gets the chosen ID, or None to unassign."""
        self.generals = generals
        self.commands = commands
        self.sort_stat = None
        self.rows = []
        items = [(general["name"], general_id) for general_id, general in generals.items()]
        super().__init__(game_state, army["name"], "", items, on_confirm, selected_value=army.get("general_id"))

    # --- Layout -------------------------------------------------------------

    def _stat_x(self, index):
        """The centre of a skill's column."""
        right = self.panel_rect.right - SCROLLBAR_SPACE - 8
        return right - (len(c.GENERAL_STATS) - index - 0.5) * STAT_WIDTH

    def _portrait(self, general_id):
        size = (PORTRAIT_SIZE, PORTRAIT_SIZE)
        return (queries.general_portrait(self.generals[general_id], size)
                or queries.load_country_image("DEFAULT", size, is_portrait=True))

    def _filtered_items(self):
        items = super()._filtered_items()
        if self.sort_stat is None:
            return sorted(items, key=lambda item: item[0].casefold())
        return sorted(items, key=lambda item: (-self.generals[item[1]][self.sort_stat], item[0].casefold()))

    def sort_by(self, stat):
        self.sort_stat = stat
        self.scroll.value = 0
        self.refresh_ui()

    def unassign(self):
        self.on_confirm(None)
        self.exit_screen()

    def refresh_ui(self):
        p = self.panel_rect
        header_y = p.y + self.HEADER_Y
        self.elements = [Button(p.right - 44, p.y + 14, (28, 28), "red", "X", self.exit_screen,
                                font_preset="tiny", sound_kind="back")]
        name = Button(p.x + SIDE_PAD, header_y, (120, HEADER_HEIGHT), "blue", "Name",
                      lambda: self.sort_by(None), font_preset="button_small")
        name.is_selected = self.sort_stat is None
        self.elements.append(name)
        for index, stat in enumerate(c.GENERAL_STATS):
            icon = symbol_loader.get_symbol(STAT_ICONS[stat], 1, fit_size=(22, 22))
            button = Button(self._stat_x(index) - (STAT_WIDTH - 6) // 2, header_y, (STAT_WIDTH - 6, HEADER_HEIGHT),
                            "blue", "", lambda s=stat: self.sort_by(s), image=icon, show_text=False)
            button.is_selected = self.sort_stat == stat
            self.elements.append(button)
        unassign = Button(p.centerx - 100, p.bottom - self.FOOTER_HEIGHT + 14, (200, 36), "red", "Unassign",
                          self.unassign)
        unassign.apply_state(enabled=self.selected_value is not None, color="red")
        self.elements.append(unassign)

        self.visible_items = self._filtered_items()
        cull_top = header_y + HEADER_HEIGHT + 8
        cull_bottom = p.bottom - self.FOOTER_HEIGHT
        self.scroll.content_rect = pygame.Rect(p.x, cull_top, p.width, cull_bottom - cull_top)
        self.rows = []
        for index, y in self.layout_list_rows(len(self.visible_items), self.ROW_HEIGHT, p.y + self.ROW_TOP,
                                              view_h=cull_bottom - p.y - self.ROW_TOP,
                                              cull_top=cull_top, cull_bottom=cull_bottom):
            item = self.visible_items[index]
            label, general_id = item
            if general_id in self.commands:
                label += "\n" + self.commands[general_id]
            row = Button(p.x + SIDE_PAD, y, (p.width - SIDE_PAD - SCROLLBAR_SPACE, self.ROW_HEIGHT - 6), "blue",
                         label, lambda it=item: self.select(it), image=self._portrait(general_id), sound_kind=None)
            row.text_align = "left"
            row.is_selected = general_id == self.selected_value
            self.add_list_row(row)
            self.rows.append((row.rect, general_id))

    # --- Drawing ------------------------------------------------------------

    def draw_foreground(self, surface):
        p = self.panel_rect
        top = p.y + self.ROW_TOP
        self.draw_list_scrollbar(surface, p.right - 30, top, p.bottom - self.FOOTER_HEIGHT - top)
        font = fonts.get("normal")
        with scrolling.clip_scroll_region(surface, self.scroll.content_rect):
            for rect, general_id in self.rows:
                for index, stat in enumerate(c.GENERAL_STATS):
                    number = font.render(str(self.generals[general_id][stat]), True, c.UI_TEXT_BRIGHT)
                    surface.blit(number, number.get_rect(center=(self._stat_x(index), rect.centery)))


def draw_general_stats(surface, area, general, icon_size=STRIP_ICON):
    """A general's attack, defense, and speed along the bottom of `area`, their
    portrait (army cards and battle cards)."""
    font = fonts.get("tiny")
    strip = pygame.Rect(area.x, area.bottom - STRIP_HEIGHT, area.width, STRIP_HEIGHT)
    shade = pygame.Surface(strip.size, pygame.SRCALPHA)
    shade.fill((0, 0, 0, 150))
    surface.blit(shade, strip)
    step = strip.width / len(c.GENERAL_STATS)
    for index, stat in enumerate(c.GENERAL_STATS):
        icon = symbol_loader.get_symbol(STAT_ICONS[stat], 1, fit_size=(icon_size, icon_size))
        number = font.render(str(general[stat]), True, c.UI_TEXT_BRIGHT)
        x = strip.x + index * step + (step - icon_size - number.get_width() - 1) / 2
        if icon is not None:
            surface.blit(icon, icon.get_rect(midleft=(x, strip.centery)))
        surface.blit(number, number.get_rect(midleft=(x + icon_size + 1, strip.centery)))
