"""Main menu: one centered column that starts the game's scenario, loads a save, or opens a menu screen."""
import math
from functools import lru_cache
from http.client import HTTPException
import webbrowser

import pygame
from ui.widgets import text_utils, ui_elements
from ui import sound_effects
from ui.bars import ui_bars
from ui.navigation.screen import Screen
from ui.rendering.font_manager import fonts
from ui.widgets.ui_elements import Button
import data.constants as c
from data import game_version, queries
from data import map_files
from data.starting_defaults import get_starting_value
from data.platform import IS_WEB, run_background
from screens.game import map_launch

from ui import dialogs

# The menu's buttons, top to bottom. None starts a new game.
MENU_STATES = (None, "LOAD_GAME", "SETTINGS", "MUSIC_PLAYER", "CREDITS")
MENU_BUTTON_TEXT = {None: "New Game", "LOAD_GAME": "Load Game", "SETTINGS": "Settings",
                    "MUSIC_PLAYER": "Music", "CREDITS": "Credits"}
MENU_BUTTON_SIZE = (180, 38)
MENU_BUTTON_GAP = 10
MENU_TEXT_SIZE = 24
MENU_BUTTON_COLOR = "grey"
MENU_TITLE_PADDING = 12
VERSION_PADDING = 12
MENU_LINKS_PADDING = 12

# The sound each button plays. Other buttons click.
MENU_BUTTON_SOUNDS = {"MUSIC_PLAYER": "open_music", "SETTINGS": "open_settings", "CREDITS": "paper"}

MENU_WATERLINE_RATIO = 0.6
MENU_SKY_STEPPED = False  # False gives a smooth gradient
MENU_SKY_DITHERING = False
MENU_SKY_BANDS = 12
MENU_WATER_STEPPED = False
MENU_WATER_DITHERING = False
MENU_WATER_BANDS = 12

# Button panel appearance, shared with the country selection screen
MENU_BUTTON_PANEL_PADDING = 16
MENU_BUTTON_PANEL_COLOR = (45, 45, 70)
MENU_BUTTON_PANEL_GRADIENT_STRENGTH = 1.0
MENU_BUTTON_PANEL_BORDER_COLOR = (15, 15, 25)
MENU_BUTTON_PANEL_BORDER_WIDTH = 2

# Edit these RGB colors
MENU_SKY_START_COLOR = (24, 28, 65)
MENU_SKY_END_COLOR = (220, 120, 140)

# Fade
MENU_SKY_FADE_ENABLED = True
MENU_SKY_START_FADE_COLOR = (24, 28, 65)
MENU_SKY_END_FADE_COLOR = (160, 60, 80)
MENU_SKY_FADE_CYCLE_SECONDS = 8.0  # Full cycle: original colors to targets and back
# Options: "linear", "ease_in", "ease_out", "ease_in_out"
MENU_SKY_FADE_IN_EASING = "ease_in_out"  # Original colors to target colors
MENU_SKY_FADE_OUT_EASING = "ease_in_out"  # Target colors back to original colors

MENU_WATER_START_COLOR = (30, 62, 160)
MENU_WATER_END_COLOR = (10, 25, 55)
MENU_WATER_START_FADE_COLOR = (20, 42, 115)
MENU_WATER_END_FADE_COLOR = (6, 15, 35)


@lru_cache(maxsize=4)
def _menu_background(size, sky_start_color=MENU_SKY_START_COLOR, sky_end_color=MENU_SKY_END_COLOR,
                     water_start_color=MENU_WATER_START_COLOR, water_end_color=MENU_WATER_END_COLOR):
    """Cache the sky and water by viewport size and current endpoint colors."""
    width, height = size
    background = pygame.Surface(size)
    sky_height = round(height * MENU_WATERLINE_RATIO)
    colors = (sky_start_color, sky_end_color)
    ui_elements.draw_color_gradient(
        background, pygame.Rect(0, 0, width, sky_height), colors,
        stepped=MENU_SKY_STEPPED, bands=MENU_SKY_BANDS, dithering=MENU_SKY_DITHERING)
    ui_elements.draw_color_gradient(
        background, pygame.Rect(0, sky_height, width, height - sky_height),
        (water_start_color, water_end_color),
        stepped=MENU_WATER_STEPPED, bands=MENU_WATER_BANDS, dithering=MENU_WATER_DITHERING)
    return background


def _menu_fade_progress(progress, easing):
    """Apply the selected speed curve to one direction of the background fade."""
    if easing == "linear":
        return progress
    if easing == "ease_in":
        return progress * progress
    if easing == "ease_out":
        return 1.0 - (1.0 - progress) ** 2
    if easing == "ease_in_out":
        return (1.0 - math.cos(math.pi * progress)) / 2.0
    raise ValueError(
        f"Unknown sky fade easing {easing!r}. "
        "Use linear, ease_in, ease_out, or ease_in_out in MENU_SKY_FADE_IN_EASING and MENU_SKY_FADE_OUT_EASING.")


def _menu_gradient_colors():
    """Fade sky and water endpoints together with one shared timing and easing calculation."""
    if not MENU_SKY_FADE_ENABLED:
        return (MENU_SKY_START_COLOR, MENU_SKY_END_COLOR,
                MENU_WATER_START_COLOR, MENU_WATER_END_COLOR)
    if MENU_SKY_FADE_CYCLE_SECONDS <= 0:
        raise ValueError("MENU_SKY_FADE_CYCLE_SECONDS must be greater than zero.")
    phase = (pygame.time.get_ticks() / (1000.0 * MENU_SKY_FADE_CYCLE_SECONDS)) % 1.0
    if phase < 0.5:
        blend = _menu_fade_progress(phase * 2.0, MENU_SKY_FADE_IN_EASING)
    else:
        blend = 1.0 - _menu_fade_progress((phase - 0.5) * 2.0, MENU_SKY_FADE_OUT_EASING)
    return (queries.lerp_color(MENU_SKY_START_COLOR, MENU_SKY_START_FADE_COLOR, blend),
            queries.lerp_color(MENU_SKY_END_COLOR, MENU_SKY_END_FADE_COLOR, blend),
            queries.lerp_color(MENU_WATER_START_COLOR, MENU_WATER_START_FADE_COLOR, blend),
            queries.lerp_color(MENU_WATER_END_COLOR, MENU_WATER_END_FADE_COLOR, blend))


@lru_cache(maxsize=4)
def _version_lines(version, width, color):
    font = fonts.get("button")
    return [font.render(line, True, color) for line in text_utils.wrap_text(version, font, width)]


@lru_cache(maxsize=8)
def _menu_link_lines(label, link_text, width):
    font = fonts.get("button")
    prefix = f"{label} - "
    text = prefix + link_text
    lines = []
    for start, end in text_utils.wrap_paragraph_spans(text, font, width):
        label_part = prefix[start:end]
        link_part = text[max(start, len(prefix)):end]
        lines.append((font.render(label_part, True, c.UI_TEXT_BRIGHT),
                      font.render(link_part, True, c.UI_ACCENT_BLUE),
                      font.render(link_part, True, c.UI_TEXT_BRIGHT)))
    return lines


class Menu(Screen):
    def __init__(self):
        super().__init__()
        self.prepared_scenario = None
        self.version_label, self.version_repository = game_version.read_build_version()
        self.version_status = (self.version_label, c.UI_TEXT_BRIGHT)
        self.menu_title_image = get_starting_value("settings", "menu_title_image")
        self.menu_links = map_files.read_json(c.MENU_LINKS_PATH)
        self.menu_link_rects = []
        width, height = MENU_BUTTON_SIZE
        top = (c.SCREEN_HEIGHT - len(MENU_STATES) * height - (len(MENU_STATES) - 1) * MENU_BUTTON_GAP) // 2
        self.elements = []
        for index, state in enumerate(MENU_STATES):
            callback = self.start_game if state is None else (lambda state=state: self.go_to(state))
            self.elements.append(Button(
                (c.SCREEN_WIDTH - width) // 2, top + index * (height + MENU_BUTTON_GAP),
                MENU_BUTTON_SIZE, MENU_BUTTON_COLOR, MENU_BUTTON_TEXT[state], callback,
                font_size=MENU_TEXT_SIZE, sound_kind=MENU_BUTTON_SOUNDS.get(state, "click")))
        # Exit asks first, so the game is never closed by a single click.
        self.elements.append(Button(c.SCREEN_WIDTH - 120, 20, "small", "red", "Exit", self.confirm_exit,
                                    font_preset="button", sound_kind="back"))
        self.version_refresh = Button(c.SCREEN_WIDTH - 94, c.SCREEN_HEIGHT - 58, (82, 26), "grey",
                                      "Refresh", self.trigger_version_check, font_preset="small")
        self.elements.append(self.version_refresh)
        self.trigger_version_check()

    def trigger_version_check(self):
        if IS_WEB:
            # The test web build does not check for updates.
            self.version_status = self.version_label, c.UI_TEXT_BRIGHT
            return
        if self.version_status is not None:
            self.version_status = None
            run_background(self._check_version)

    def _check_version(self):
        installed = self.version_label
        try:
            current_number = game_version.version_number(installed)
            published = game_version.fetch_published_version(self.version_repository)
            published_number = game_version.version_number(published)
        except (OSError, HTTPException):
            status = f"{installed} · Offline", (255, 200, 100)
        except ValueError:
            status = f"{installed} · Check failed" if installed else "Version unavailable", (255, 100, 100)
        else:
            if current_number == published_number:
                status = f"{installed} · Up to date", c.COLOR_SUCCESS_GREEN
            elif current_number > published_number:
                status = f"{installed} · Dev (latest {published})", c.UI_ACCENT_BLUE
            else:
                status = f"{installed} · Update {published}", (255, 100, 100)
        self.version_status = status

    def start_game(self):
        self.start_scenario(c.SCENARIO_PATH)

    def start_scenario(self, path):
        """Open the scenario, with country recommendations when it has any."""
        try:
            prepared = self.prepared_scenario
            if prepared is not None and prepared.matches(path):
                nation_data, entries = prepared.world.nation_data, prepared.country_entries
            else:
                nation_data, entries = map_files.read_scenario_country_selection(path)
        except (OSError, ValueError) as error:
            dialogs.show_error("New Game", str(error))
            return
        if len(entries) > 1:
            self.country_selection = path, nation_data, entries
            self.go_to("COUNTRY_SELECT")
        else:
            self.scenario_to_open = path
            self.go_to("MAP")

    def prepare_map(self, app):
        map_launch.open_new_map(app, load_path=self.scenario_to_open, is_scenario=True)
        return True

    def prepare_map_steps(self, app):
        if map_launch.prepared_scenario_for(app, self.scenario_to_open) is not None:
            return None
        return map_launch.open_new_map_steps(app, load_path=self.scenario_to_open, is_scenario=True)

    def confirm_exit(self):
        dialogs.ask_yes_no(
            "Exit Game",
            "Are you sure you want to exit the game?",
            self._exit_game,
            yes_label="Exit",
            no_label="Cancel",
        )

    def handle_back_key(self):
        # The main menu has nothing to go back to, so this stays silent.
        self.exit_screen()

    @staticmethod
    def _exit_game(confirmed):
        if confirmed:
            sound_effects.play_ui_sound("back")
            # Let the main loop handle cleanup and shutdown.
            pygame.event.post(pygame.event.Event(pygame.QUIT))

    def additional_events(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for rect, url in self.menu_link_rects:
                if rect.collidepoint(event.pos):
                    # The test web build does not open links.
                    if not IS_WEB:
                        run_background(webbrowser.open, url)
                    return

    def _draw_menu_links(self, surface):
        width = max(1, surface.get_width() - 2 * MENU_LINKS_PADDING)
        bottom = surface.get_height() - MENU_LINKS_PADDING
        mouse_pos = pygame.mouse.get_pos()
        self.menu_link_rects.clear()
        for link in reversed(self.menu_links):
            lines = _menu_link_lines(link["text"], link["link_text"], width)
            for label, link_text, hover_text in reversed(lines):
                label_rect = label.get_rect(bottomleft=(MENU_LINKS_PADDING, bottom))
                surface.blit(label, label_rect)
                if link_text.get_width():
                    link_rect = link_text.get_rect(topleft=label_rect.topright)
                    hovered = link_rect.collidepoint(mouse_pos)
                    surface.blit(hover_text if hovered else link_text, link_rect)
                    color = c.UI_TEXT_BRIGHT if hovered else c.UI_ACCENT_BLUE
                    y = link_rect.bottom - 1
                    pygame.draw.line(surface, color, (link_rect.left, y), (link_rect.right - 1, y))
                    self.menu_link_rects.append((link_rect, link["url"]))
                bottom = label_rect.top

    def additional_draw(self, surface):
        title = ui_bars.get_ui_image(self.menu_title_image, directory=c.BACKGROUNDS_DIR)
        surface.blit(title, (MENU_TITLE_PADDING, MENU_TITLE_PADDING))
        self._draw_menu_links(surface)
        status = self.version_status
        self.version_refresh.disabled = status is None
        text, color = status or (f"{self.version_label} · Checking", c.UI_TEXT_MUTED)
        right = surface.get_width() - VERSION_PADDING
        bottom = surface.get_height() - VERSION_PADDING
        for line in reversed(_version_lines(text, right - VERSION_PADDING, color)):
            rect = line.get_rect(bottomright=(right, bottom))
            surface.blit(line, rect)
            bottom = rect.top
        self.version_refresh.rect.bottomright = (right, bottom - 6)
