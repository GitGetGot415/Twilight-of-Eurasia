"""An army's commander picker: its country's active generals with their portraits
and skills, sorted by name or by a skill and searchable by name, like HoI4's
commander list. A general who commands another army shows its name and moves
when chosen; Unassign leaves the army without one. Recruit buys a new general
for political power; a recruited general's row has a brush on the portrait,
which edits their name and portrait, and Fire, which asks before deleting them.
"""

import pygame

import data.constants as c
from data import queries
from ui import dialogs
from ui.dialogs.list_select_screen import ListSelectScreen
from ui.navigation import screen_runner
from ui.navigation.screen import host_map_screen
from ui.panels.leader_editor import GENERAL_FIELDS, LeaderEditScreen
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
EDIT_BUTTON = 18
EDIT_ICON = 12
EDIT_INSET = 2
FIRE_SIZE = (48, 26)
FOOTER_BUTTON = (200, 36)
FOOTER_GAP = 10
PP_ICON = 20


class GeneralPickerScreen(ListSelectScreen):
    PANEL_SIZE = (640, 580)
    ROW_HEIGHT = 64
    HEADER_Y = 138
    ROW_TOP = HEADER_Y + HEADER_HEIGHT + 10
    FOOTER_HEIGHT = 64

    def __init__(self, game_state, country_id, army, on_confirm):
        """on_confirm gets the chosen ID, or None to unassign."""
        self.country_id = country_id
        self.army_id = army["id"]
        self.sort_stat = None
        self.rows = []
        self.generals, self.commands = {}, {}
        items = self._load(host_map_screen(game_state).world)
        super().__init__(game_state, army["name"], "", items, on_confirm, selected_value=army.get("general_id"))

    def _load(self, world):
        """Read the country's active generals into self.generals ({id: record}) and those
        leading another army into self.commands ({id: army name}); returns the list items."""
        self.generals = {general_id: general for general_id, general
                         in queries.get_generals(self.country_id, world.nation_data).items() if general.get("active")}
        self.commands = {other["general_id"]: other["name"]
                         for other in queries.get_armies(self.country_id, world.nation_data, world.map_data)
                         if other["id"] != self.army_id and other.get("general_id")}
        return [(general["name"], general_id) for general_id, general in self.generals.items()]

    def reload(self):
        self.items = self._load(self.map_screen.world)
        if self.selected_value not in self.generals:
            self.selected_value = None
        self.refresh_ui()

    # --- Layout -------------------------------------------------------------

    def _stat_x(self, index):
        """The centre of a skill's column."""
        right = self.panel_rect.right - SCROLLBAR_SPACE - 8
        return right - (len(c.GENERAL_STATS) - index - 0.5) * STAT_WIDTH

    def _portrait(self, general_id):
        return queries.general_portrait(self.generals[general_id], (PORTRAIT_SIZE, PORTRAIT_SIZE))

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

    # --- Recruiting ---------------------------------------------------------

    def _can_act(self):
        return not self.map_screen.session.world_busy and self.map_screen.can_select_map_units()

    def recruit(self):
        if self._can_act():
            queries.recruit_general(self.country_id, self.map_screen.world.nation_data)
            self.reload()

    def fire(self, general_id):
        if not self._can_act():
            return

        def on_result(confirmed):
            if confirmed and self._can_act():
                queries.fire_general(self.country_id, general_id, self.map_screen.world.nation_data)
                self.reload()

        name = self.generals[general_id]["name"]
        dialogs.ask_yes_no("Fire General?", f"Fire {name}?\nThis cannot be undone.", on_result,
                           yes_label="Fire", no_label="Cancel", destructive=True)

    def edit(self, general_id):
        """The general's name and portrait; the list shows each change as it is made."""
        if not self._can_act():
            return

        def draw_behind(surface):
            self.reload()
            self.draw(surface)

        world, country_id = self.map_screen.world, self.country_id
        screen = LeaderEditScreen(self.map_screen, "General",
                                  lambda: queries.get_generals(country_id, world.nation_data)[general_id],
                                  GENERAL_FIELDS, draw_behind)
        screen_runner.run_screen(screen, on_done=self.reload, map_screen=self.map_screen)

    def refresh_ui(self):
        p = self.panel_rect
        header_y = p.y + self.HEADER_Y
        self.elements = [Button(p.right - 44, p.y + 14, (28, 28), "red", "X", self.exit_screen,
                                font_preset="tiny", sound_kind="back")]
        name = Button(p.x + SIDE_PAD, header_y, (120, HEADER_HEIGHT), "blue", "Name",
                      lambda: self.sort_by(None), font_preset="normal")
        name.is_selected = self.sort_stat is None
        self.elements.append(name)
        for index, stat in enumerate(c.GENERAL_STATS):
            icon = symbol_loader.get_symbol(STAT_ICONS[stat], 1, fit_size=(22, 22))
            button = Button(self._stat_x(index) - (STAT_WIDTH - 6) // 2, header_y, (STAT_WIDTH - 6, HEADER_HEIGHT),
                            "blue", "", lambda s=stat: self.sort_by(s), image=icon, show_text=False)
            button.is_selected = self.sort_stat == stat
            self.elements.append(button)
        footer_y = p.bottom - self.FOOTER_HEIGHT + 14
        nation_data = self.map_screen.world.nation_data
        cost = queries.general_recruit_cost(self.country_id, nation_data)
        recruit = Button(p.centerx - FOOTER_GAP // 2 - FOOTER_BUTTON[0], footer_y, FOOTER_BUTTON, "green",
                         f"Recruit {cost}", self.recruit,
                         image=symbol_loader.get_symbol("Political Power", 1, fit_size=(PP_ICON, PP_ICON)))
        recruit.apply_state(enabled=nation_data[self.country_id].get("political_power", 0.0) >= cost,
                            color="green")
        self.elements.append(recruit)
        unassign = Button(p.centerx + FOOTER_GAP // 2, footer_y, FOOTER_BUTTON, "red", "Unassign", self.unassign)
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
            if self.generals[general_id].get("recruited"):
                self._add_recruit_buttons(row, general_id)

    def _add_recruit_buttons(self, row, general_id):
        """A recruited general's brush, on the portrait's top-left corner, and Fire,
        before the skills. A click on them does not also choose the row."""
        portrait_top = row.rect.centery - PORTRAIT_SIZE // 2
        brush = symbol_loader.get_symbol("Brush", 1, fit_size=(EDIT_ICON, EDIT_ICON))
        edit = Button(row.rect.x + 10 + EDIT_INSET, portrait_top + EDIT_INSET, (EDIT_BUTTON, EDIT_BUTTON), "blue",
                      "", lambda: self.edit(general_id), image=brush, show_text=False)
        fire = Button(self._stat_x(0) - STAT_WIDTH // 2 - 6 - FIRE_SIZE[0], row.rect.centery - FIRE_SIZE[1] // 2,
                      FIRE_SIZE, "red", "Fire", lambda: self.fire(general_id), font_preset="tiny")
        for button in (edit, fire):
            self.add_list_row(button)
        guard = row.click_guard
        row.click_guard = lambda: guard() and not any(button.rect.collidepoint(pygame.mouse.get_pos())
                                                      for button in (edit, fire))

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
