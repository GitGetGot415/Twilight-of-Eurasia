import pygame

import data.constants as c
from data import queries

from screens.game.research import ResearchCountrySelectScreen
from ui import dialogs
from ui.background_styles import EDITOR_PANEL_STYLES
from ui.navigation import screen_runner
from ui.navigation.screen import MapOverlayScreen
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets.table_screen import TableColumn, TableScreen
from ui.widgets.ui_elements import Button, TextField, make_back_button


def _has_active_countries(map_screen):
    if not queries.get_living_nations(map_screen.world.map_data):
        map_screen.show_feedback("No active countries on map!")
        return False
    return True


def spec_select_research_country(map_screen):
    """Choose View or Edit and a country for the spectator research tree."""
    if not _has_active_countries(map_screen):
        return
    screen_runner.run_screen(ResearchCountrySelectScreen(map_screen), map_screen=map_screen)


def open_world_economy(map_screen):
    """Opens a full-screen sortable table of every active country's detailed income."""
    if not _has_active_countries(map_screen):
        return

    world = map_screen.world
    active_countries = sorted(queries.get_living_nations(world.map_data))
    manpower = queries.calculate_manpower(world.map_data, world.nation_data)
    factories = queries.count_factories(world.map_data)

    rows = []
    for cid in active_countries:
        if cid not in manpower:
            continue
        industry = queries.get_industry(cid, world.nation_data, factories.get(cid))
        rows.append({
            "country": queries.get_country_display_name(cid, world.nation_data),
            "p_cur": int(world.nation_data.get(cid, {}).get("manpower", 0)),
            "p_inc": int(manpower[cid]["total"]),
            "civ": industry["civilian"],
            "mil": industry["military"],
            "mil_used": industry["assigned_military"],
            "dock": industry["dockyards"],
            "dock_used": industry["assigned_dockyards"],
        })

    # Wide enough for the longest names, such as "Sudan People's Liberation Movement".
    columns = [TableColumn("country", "Country", 290, align="left"),
               TableColumn("p_cur", "Cur", 80, group="Manpower"),
               TableColumn("p_inc", "Day", 80, group="Manpower"),
               TableColumn("civ", "Civ", 60, group="Factories"),
               TableColumn("mil", "Mil", 60, group="Factories"),
               TableColumn("mil_used", "Used", 60, group="Factories"),
               TableColumn("dock", "Dock", 60, group="Factories"),
               TableColumn("dock_used", "Used", 60, group="Factories")]

    screen_runner.run_screen(TableScreen(map_screen, "World Economy", columns, rows), map_screen=map_screen)


class StartingEconomyEditScreen(MapOverlayScreen):
    """One country's starting resources: a column of number fields and Save."""
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_INFO
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy"]
    pans_camera = False
    back_state = "MAP"
    TITLE_PRESET = "heading2"
    TITLE_Y_OFFSET = c.MODAL_TITLE_Y_OFFSET

    def __init__(self, map_screen, country_id):
        super().__init__(map_screen, pygame.Rect(0, 0, 400, 360))
        self.country_id = country_id

        data = map_screen.world.nation_data.get(country_id, {})
        self.fields = {}
        for res in c.ECON_RESOURCE_KEYS:
            self.fields[res] = TextField(0, 0, 160, 40, str(int(data.get(res, 0))), numeric=True,
                                         label=f"{res.capitalize()}:")
        self.initial_fields = self.field_values()
        self.refresh_ui()

    @property
    def listening_for(self):
        return any(field.active for field in self.fields.values())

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
        p = self.panel_rect
        for row, field in enumerate(self.fields.values()):
            field.rect.topleft = (p.centerx - 20, p.y + 90 + row * 60)
        self.elements = [
            make_back_button(self.exit_screen, style="map"),
            Button(self.centered_x("medium"), p.bottom - 55, "medium", "green", "Save", self.apply),
        ] + list(self.fields.values())

    def draw_content(self, surface):
        self.draw_panel(surface)

    def apply(self):
        data = self.map_screen.world.nation_data.get(self.country_id)
        if data is None:
            return
        values = {}
        for resource, text in self.field_values().items():
            try:
                values[resource] = int(text)
            except ValueError:
                dialogs.show_error("Starting Economy", f"Enter a whole number for {resource.capitalize()}.")
                return
        data.update(values)
        self.map_screen.show_feedback("Saved economy for " + queries.get_country_display_name(
            self.country_id, self.map_screen.world.nation_data))
        self.done = True

    def get_panel_title(self):
        return f"Starting Economy · {queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data)}"


class StartingEconomyListScreen(MapOverlayScreen):
    """Searchable list of the living nations; a row opens that nation's economy."""
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_CONFIRM
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy_list"]
    PANEL_TITLE = "Starting Economy"
    pans_camera = False
    back_state = "MAP"
    TITLE_PRESET = "heading2"
    TITLE_Y_OFFSET = c.MODAL_TITLE_Y_OFFSET
    scroll_anywhere = True

    ROW_HEIGHT = 40
    HEADER_HEIGHT = 90
    BOTTOM_MARGIN = 20
    SCROLLBAR_WIDTH = 15
    SEARCH_INSET = 100
    SEARCH_GAP = 8

    def __init__(self, map_screen):
        super().__init__(map_screen, pygame.Rect(0, 0, 620, 560))
        countries = queries.get_living_nations(map_screen.world.map_data)
        self.country_items = queries.country_picker_items(countries, map_screen.world.nation_data, sort_by_name=True)
        self.active_countries = [country_id for _label, country_id in self.country_items]
        panel = self.panel_rect
        self.search_field = TextField(panel.x + self.SEARCH_INSET, panel.y + self.HEADER_HEIGHT,
                                      panel.width - self.SEARCH_INSET - 24, 34,
                                      label="Search:", on_change=self.update_search)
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

    def edit(self, country_id):
        screen_runner.run_screen(StartingEconomyEditScreen(self.map_screen, country_id),
                                 self.refresh_ui, self.map_screen)

    def country_button(self, label, country_id, x, y):
        is_modified = any(self.map_screen.world.nation_data.get(country_id, {}).get(res, 0) != 0
                          for res in c.ECON_RESOURCE_KEYS)
        label = f"[MODIFIED] {label}" if is_modified else label
        return Button(x, y, "list_row", "blue", label,
                      lambda cid=country_id: self.edit(cid))

    def refresh_ui(self):
        panel = self.panel_rect
        self.elements = [make_back_button(self.exit_screen, style="map"), self.search_field,
                         Button(panel.right - 120, panel.y + 20, "small", "red", "Reset All", self.reset_all)]
        self.visible_countries = text_utils.filter_picker_items(self.country_items, self.search_field.text)
        view_h = panel.bottom - self.list_top - self.BOTTOM_MARGIN
        row_x = panel.centerx - (c.SIZES["list_row"][0] // 2)
        cull_top = self.list_top - self.SEARCH_GAP
        cull_bottom = panel.bottom - self.BOTTOM_MARGIN
        self.scroll.content_rect = pygame.Rect(panel.x, cull_top, panel.width, cull_bottom - cull_top)

        for index, y in self.layout_list_rows(len(self.visible_countries), self.ROW_HEIGHT,
                                              self.list_top, view_h=view_h, cull_top=cull_top,
                                              cull_bottom=cull_bottom):
            button = self.country_button(*self.visible_countries[index], row_x, y)
            button.sound_kind = "select_category"
            self.add_list_row(button)

        self.list_view_h = view_h

    def draw_content(self, surface):
        self.draw_panel(surface)
        self.draw_list_scrollbar(surface, self.panel_rect.right - self.SCROLLBAR_WIDTH,
                                 self.list_top, self.list_view_h, width=self.SCROLLBAR_WIDTH)
        if not self.visible_countries:
            message = "No matches found." if self.search_field.text else "Nothing to show."
            label = fonts.get("normal").render(message, True, c.UI_TEXT_LIGHT)
            surface.blit(label, label.get_rect(center=(self.panel_rect.centerx, self.list_top + self.list_view_h // 2)))

    def reset_all(self):
        def on_confirm(ok):
            if not ok:
                return
            for cid in self.active_countries:
                if cid in self.map_screen.world.nation_data:
                    for res in c.ECON_RESOURCE_KEYS:
                        self.map_screen.world.nation_data[cid][res] = 0
            self.map_screen.show_feedback("Reset starting economy for all nations!")
            self.done = True

        dialogs.ask_yes_no("Confirm Reset", "Are you sure you want to reset every starting economy to 0?", on_confirm)


def open_spectator_economy_editor(map_screen):
    """Open the country economy editor list for Spectator mode."""
    if not _has_active_countries(map_screen):
        return
    screen_runner.run_screen(StartingEconomyListScreen(map_screen), map_screen=map_screen)
