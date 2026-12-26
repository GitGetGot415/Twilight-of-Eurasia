"""Show a scenario's interesting countries during new game setup."""
import pygame

import data.constants as c
from data import queries
from data.platform import LoadingSteps
from screens.game import map_launch
from screens.menus.menu import (MENU_BUTTON_PANEL_BORDER_COLOR, MENU_BUTTON_PANEL_BORDER_WIDTH, MENU_BUTTON_PANEL_COLOR,
                                MENU_BUTTON_PANEL_GRADIENT_STRENGTH, MENU_BUTTON_PANEL_PADDING)
from screens.setup import player_setup
from ui.navigation.screen import Screen
from ui.rendering.font_manager import fonts
from ui.widgets import scrolling, text_utils
from ui.widgets.ui_elements import Button, draw_pixel_panel, make_back_button, toggle_color

# --- Layout. Each group moves with its own top value. ---
SIDE_MARGIN = 20
CARD_GAP = 10
MAJOR_TOP = 90
MAJOR_CARD_SIZE = (140, 220)
MAJOR_CARD_Y_MARGIN = 7
MAJOR_PORTRAIT_SCALE = 2
MAJOR_FLAG_SIZE = (75, 50)
MINOR_GAP = 15
MINOR_BUTTON_SIZE = (70, 50)
INFO_TOP = 460
INFO_HEIGHT = 170
INFO_PANEL_WIDTH = 420
INFO_PADDING = 12
SCROLLBAR_WIDTH = 8
SELECT_BUTTON_BOTTOM_MARGIN = 20
PANEL_COLOR = (45, 45, 50)
PANEL_BORDER_COLOR = (15, 15, 15)
TEXT_COLOR = (230, 230, 230)
MUTED_TEXT_COLOR = (170, 170, 170)


class CountrySelectScreen(Screen):
    """Choose an interesting country, or Other Countries to choose on the map."""
    back_state = "MENU"
    title = "Select a country"

    def __init__(self):
        super().__init__()
        self.scenario_path = None
        self.nation_data = {}
        self.entries = []
        self.selected = None
        self.chosen_country = None
        self.clear_pending_country = False
        self.images = {}
        # The panel behind the title and country buttons. refresh_ui sizes it.
        self.panel_rect = pygame.Rect(0, 0, 0, 0)

    def on_enter(self, app, previous):
        if previous is app.states.get("MAP"):
            self.back_state = "MAP"
            self.scenario_path = None
            self.show(previous.world.nation_data, previous.playable_interesting_countries,
                      initial_country=previous.pending_selection)
            return
        self.scenario_path, nation_data, entries = previous.country_selection
        previous.country_selection = None
        self.back_state = "MENU"
        self.show(nation_data, entries)

    def show(self, nation_data, entries, *, initial_country=None):
        """Show the recommendations with the first country selected."""
        self.nation_data, self.entries = nation_data, entries
        self.images = {entry["country"]: self._images(entry["country"]) for entry in self.entries}
        self.selected = self.entries[0]["country"] if self.entries else None
        if initial_country in self.images:
            self.selected = initial_country
        self.chosen_country = None
        self.clear_pending_country = False
        self.refresh_ui()

    def _images(self, country):
        record = self.nation_data.get(country, {})
        portrait = queries.load_country_image(record.get("portrait_data"), c.PORTRAIT_SIZE,
                                              is_portrait=True, country_name=country)
        flag = queries.load_country_image(record.get("flag_data"), c.FLAG_SIZE, country_name=country)
        large_portrait = pygame.transform.scale(
            portrait, (c.PORTRAIT_SIZE[0] * MAJOR_PORTRAIT_SCALE, c.PORTRAIT_SIZE[1] * MAJOR_PORTRAIT_SCALE))
        return {"portrait": large_portrait, "card_flag": pygame.transform.scale(flag, MAJOR_FLAG_SIZE), "flag": flag}

    def name(self, country):
        return queries.get_country_display_name(country, self.nation_data)

    def _card_name(self, country, width):
        """Render the country name, stepping down to tiny past two lines; the cards grow to fit it."""
        text = self.name(country)
        font = fonts.get("small")
        if len(text_utils.wrap_text(text, font, width)) > 2:
            font = fonts.get("tiny")
        return text_utils.render_wrapped_lines(text, font, width, TEXT_COLOR, center_x=True)

    def _card_image(self, country, width, card_height, name_surf):
        """Portrait, flag, and name stacked with consistent spacing into a row-sized card."""
        images = self.images[country]
        portrait = images["portrait"]
        flag = images["card_flag"]
        inner_height = max(1, card_height - 2 * MAJOR_CARD_Y_MARGIN)
        card = pygame.Surface((width, inner_height), pygame.SRCALPHA)
        card.blit(portrait, portrait.get_rect(midtop=(width // 2, 0)))
        flag_top = portrait.get_height() + CARD_GAP
        card.blit(flag, flag.get_rect(midtop=(width // 2, flag_top)))
        name_top = flag_top + flag.get_height() + CARD_GAP
        name_band = max(1, inner_height - name_top)
        card.blit(name_surf, name_surf.get_rect(center=(width // 2, name_top + name_band // 2)))
        return card

    def refresh_ui(self):
        self.elements = [make_back_button(self.exit_screen)]
        majors = [entry for entry in self.entries if entry["rank"] == "major"]
        minors = [entry for entry in self.entries if entry["rank"] == "minor"]

        # Other Countries sits after the major cards, so the row holds one more card than there are majors.
        available = c.SCREEN_WIDTH - 2 * SIDE_MARGIN
        card_width = min(MAJOR_CARD_SIZE[0], (available - len(majors) * CARD_GAP) // (len(majors) + 1))
        inner_width = max(1, card_width - 10)
        name_surfs = {entry["country"]: self._card_name(entry["country"], inner_width) for entry in majors}
        tallest = max((self.images[c_id]["portrait"].get_height() + self.images[c_id]["card_flag"].get_height()
                       + 2 * CARD_GAP + name_surfs[c_id].get_height() for c_id in name_surfs), default=0)
        card_height = max(MAJOR_CARD_SIZE[1], tallest + 2 * MAJOR_CARD_Y_MARGIN)

        row_width = (len(majors) + 1) * card_width + len(majors) * CARD_GAP
        x = (c.SCREEN_WIDTH - row_width) // 2
        for entry in majors:
            country = entry["country"]
            self.elements.append(Button(x, MAJOR_TOP, (card_width, card_height),
                                        toggle_color(country == self.selected), self.name(country),
                                        lambda country=country: self.select(country),
                                        image=self._card_image(country, inner_width, card_height,
                                                               name_surfs[country]),
                                        show_text=False, sound_kind="select_category"))
            x += card_width + CARD_GAP
        other = Button(x, MAJOR_TOP, (card_width, card_height), "blue", "Other countries",
                       self.choose_on_map)
        other.fit_text = True
        other.apply_state(enabled=True, color="blue")
        self.elements.append(other)

        minor_top = MAJOR_TOP + card_height + MINOR_GAP
        per_row = max(1, (available + CARD_GAP) // (MINOR_BUTTON_SIZE[0] + CARD_GAP))
        for index, entry in enumerate(minors):
            row, column = divmod(index, per_row)
            count = min(per_row, len(minors) - row * per_row)
            left = (c.SCREEN_WIDTH - (count * MINOR_BUTTON_SIZE[0] + (count - 1) * CARD_GAP)) // 2
            country = entry["country"]
            self.elements.append(Button(left + column * (MINOR_BUTTON_SIZE[0] + CARD_GAP),
                                        minor_top + row * (MINOR_BUTTON_SIZE[1] + CARD_GAP),
                                        MINOR_BUTTON_SIZE, toggle_color(country == self.selected),
                                        self.name(country), lambda country=country: self.select(country),
                                        image=self.images[country]["flag"], show_text=False,
                                        sound_kind="select_category"))

        select_height = c.SIZES["medium"][1]
        select = Button("centered", c.SCREEN_HEIGHT - SELECT_BUTTON_BOTTOM_MARGIN - select_height, "medium",
                        "green", "Select a country", self.start)
        select.apply_state(enabled=self.selected is not None, color="green")
        self.elements.append(select)

        # The main menu's button panel sits behind the title and every country button.
        font = fonts.get(self.title_preset)
        title = pygame.Rect(0, self.title_y, font.size(self.title)[0], font.get_height())
        title.centerx = c.SCREEN_WIDTH // 2
        cards = [button for button in self.elements if button.rect.top >= MAJOR_TOP and button is not select]
        self.panel_rect = title.unionall([button.rect for button in cards]).inflate(
            2 * MENU_BUTTON_PANEL_PADDING, 2 * MENU_BUTTON_PANEL_PADDING)

    def select(self, country):
        self.selected = country
        self.scroll.value = 0
        self.refresh_ui()

    def additional_events(self, event):
        """The history text scrolls when it is longer than its box."""
        if self.scroll.content_rect is not None and (
                event.type != pygame.MOUSEWHEEL or self.scroll.content_rect.collidepoint(pygame.mouse.get_pos())):
            self.handle_list_scroll(event)

    def start(self):
        """Open the map with the selected country ready to confirm."""
        self.chosen_country = self.selected
        self.go_to("MAP")

    def choose_on_map(self):
        """Go to the map so the player can choose any playable country."""
        self.chosen_country = None
        self.clear_pending_country = self.back_state == "MAP"
        self.go_to("MAP")

    def prepare_map(self, app):
        if self.back_state != "MAP":
            map_launch.open_new_map(app, load_path=self.scenario_path, is_scenario=True)
        self._apply_country_choice(app.states["MAP"])
        return True

    def _apply_country_choice(self, map_screen):
        if self.chosen_country:
            player_setup.preselect_player_country(map_screen, self.chosen_country)
        elif self.clear_pending_country and map_screen.pending_selection:
            player_setup.cancel_selection(map_screen, sound_kind=None)

    def prepare_map_steps(self, app):
        if self.back_state == "MAP" or map_launch.prepared_scenario_for(app, self.scenario_path) is not None:
            return None
        steps = map_launch.open_new_map_steps(app, load_path=self.scenario_path, is_scenario=True)

        def load_then_preselect():
            loaded = yield from steps
            if loaded:
                self._apply_country_choice(app.states["MAP"])
            return loaded

        return LoadingSteps(load_then_preselect(), steps.total)

    def draw_background(self, surface):
        super().draw_background(surface)
        # Drawn here, before the title, so the title and buttons sit on the panel.
        draw_pixel_panel(surface, self.panel_rect, MENU_BUTTON_PANEL_COLOR, MENU_BUTTON_PANEL_BORDER_COLOR,
                         gradient_strength=MENU_BUTTON_PANEL_GRADIENT_STRENGTH,
                         border_width=MENU_BUTTON_PANEL_BORDER_WIDTH)

    def additional_draw(self, surface):
        entry = next((entry for entry in self.entries if entry["country"] == self.selected), None)
        if entry is None:
            return
        country = entry["country"]
        info = pygame.Rect(SIDE_MARGIN, INFO_TOP, INFO_PANEL_WIDTH, INFO_HEIGHT)
        history = pygame.Rect(info.right + CARD_GAP, INFO_TOP,
                              c.SCREEN_WIDTH - SIDE_MARGIN - info.right - CARD_GAP, INFO_HEIGHT)
        for rect in (info, history):
            draw_pixel_panel(surface, rect, PANEL_COLOR, PANEL_BORDER_COLOR)

        portrait = self.images[country]["portrait"]
        surface.blit(portrait, (info.x + INFO_PADDING, info.y + INFO_PADDING))
        text_x = info.x + 2 * INFO_PADDING + portrait.get_width()
        text_width = info.right - INFO_PADDING - text_x
        record = self.nation_data.get(country, {})
        leader = " ".join(part for part in (record.get("leader_title", ""), record.get("leader_name", "")) if part)
        y = info.y + INFO_PADDING
        name_font = fonts.get("heading2")
        name_block = text_utils.render_wrapped_lines(self.name(country), name_font, text_width, TEXT_COLOR)
        surface.blit(name_block, (text_x, y))
        y += name_block.get_height() + 6
        if leader:
            surface.blit(text_utils.render_wrapped_lines(leader, fonts.get("normal"), text_width, MUTED_TEXT_COLOR),
                         (text_x, y))

        # The whole history, scrolling when it is longer than its box.
        font = fonts.get("normal")
        view = history.inflate(-2 * INFO_PADDING, -2 * INFO_PADDING)
        lines = text_utils.wrap_text(entry["description"], font, view.width - SCROLLBAR_WIDTH - 4)
        self.scroll.content_rect = view
        self.scroll.limit = min(0, view.height - len(lines) * font.get_linesize())
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        with scrolling.clip_scroll_region(surface, view):
            for index, line in enumerate(lines):
                surface.blit(font.render(line, True, TEXT_COLOR),
                             (view.x, view.y + self.scroll.value + index * font.get_linesize()))
        if self.scroll.limit < 0:
            self.draw_list_scrollbar(surface, view.right - SCROLLBAR_WIDTH, view.y, view.height, SCROLLBAR_WIDTH)
