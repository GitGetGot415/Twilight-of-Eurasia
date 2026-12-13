"""The saved-game browser: search, sort, details, and the load / rename / export / delete actions."""

from dataclasses import dataclass
from datetime import datetime
import os
import shutil

import pygame

import data.constants as c
from data.platform import IS_WEB, sync_persisted
from data import queries
from screens.game import map_launch
from ui import dialogs
from ui.dialogs import file_exchange
from ui.navigation.screen import Screen
from ui.rendering.font_manager import fonts
from ui.sound_effects import play_ui_sound
from ui.widgets.scrolling import ScrollPanes
from ui.widgets.text_utils import render_wrapped_lines, wrap_text
from ui.widgets.ui_elements import Button, TextField, draw_pixel_button, draw_pixel_panel, make_back_button


@dataclass(frozen=True)
class ContentEntry:
    name: str
    path: str
    modified: float
    modified_label: str


class ContentRow(Button):
    """Use standard button input and shading with two cached text lines."""

    def __init__(self, rect, entry, selected, callback):
        super().__init__(rect.x, rect.y, rect.size, "grey", entry.name, callback, sound_kind="select_sub_category")
        self.is_selected = selected
        self.lines = [fonts.get(preset).render(line, True, color) for line, preset, color in self.text_lines(entry, rect.width)]

    @staticmethod
    def text_lines(entry, width):
        """[(line, font preset, color)]: the name, then the date, each wrapped to the row."""
        return [(line, preset, color)
                for text, preset, color in ((entry.name, "normal", c.UI_TEXT_BRIGHT),
                                            (entry.modified_label, "small", c.UI_TEXT_DIM))
                for line in wrap_text(text, fonts.get(preset), width - 28)]

    @classmethod
    def height(cls, entry, width):
        """The row's height for its wrapped lines, as draw lays them out."""
        return 18 + sum(fonts.get(preset).get_height() + 3 for _line, preset, _color in cls.text_lines(entry, width))

    def draw(self, surface):
        if not self.visible:
            return
        draw_pixel_button(surface, self.rect, self.color, hover_color=self.hover_color,
                          pressed_color=self.pressed_color, selected=self.is_selected, pressed=self.is_pressed)
        y = self.rect.y + 9
        for line in self.lines:
            surface.blit(line, (self.rect.x + 14, y))
            y += line.get_height() + 3


class LoadGame(ScrollPanes, Screen):
    back_state = "MENU"
    title = "Load Game"

    MARGIN = 24
    GAP = 16
    LIST_AND_SEARCH_WIDTH = 470
    CLEAR_BUTTON_WIDTH = 60
    SORT_BUTTON_WIDTH = 120
    CONTROL_HEIGHT = 38
    CONTROL_GAP = 6
    SEARCH_FONT = "small"
    CONTROL_Y = 166
    PANEL_Y = 212
    BOTTOM_MARGIN = 24
    ROW_HEIGHT = 66
    #: Set by refresh_ui: at least ROW_HEIGHT, as tall as the longest wrapped save name needs.
    row_height = ROW_HEIGHT
    ACTION_HEIGHT = 36
    ACTION_GAP = 8
    ACTION_COUNT = 4
    PRIMARY_ACTION_HEIGHT = 90
    PREVIEW_HEIGHT = 180
    SORTS = (("recent", "Modified"), ("name", "A-Z"), ("reverse_name", "Z-A"))
    EMPTY_MESSAGE = f"No saves yet. Save a game or import a {c.ARCHIVE_EXTENSION} archive."

    def __init__(self):
        super().__init__()
        self.browser_directory = None
        self.entries = []
        self.filtered_entries = []
        self.selected_entry = None
        self.summary_cache = {}
        self.preview_cache = {}
        self.sort_index = 0
        self.directory_error = ""
        self._search_was_active = False
        self.search_field = TextField(self.MARGIN, self.CONTROL_Y,
                                      self.LIST_AND_SEARCH_WIDTH, self.CONTROL_HEIGHT,
                                      on_change=self.filter_entries, on_submit=self.finish_search,
                                      font_preset=self.SEARCH_FONT)
        self.refresh_ui()

    def on_enter(self, app, previous):
        # Refresh on entry. Frame updates use cached entries.
        self.selected_entry = None
        self.reload_entries()

    def prepare_map(self, app):
        map_launch.open_saved_map(app, self.selected_save_path)
        return True

    def prepare_map_steps(self, app):
        return map_launch.open_saved_map_steps(app, self.selected_save_path)

    @property
    def text_input_active(self):
        return self.search_field.active or super().text_input_active

    def finish_search(self):
        self.search_field.active = False

    def reload_entries(self):
        """Refresh after screen entry, a file operation, or an explicit request."""
        self.browser_directory = None
        self.summary_cache.clear()
        self.preview_cache.clear()
        self.refresh_ui()

    # ---------------------------------------------------------------- #
    #                              LAYOUT                              #
    # ---------------------------------------------------------------- #

    def refresh_ui(self):
        """Build controls from cached entries. Scrolling does not read files."""
        if self.browser_directory != c.SAVES_DIR:
            self.browser_directory = c.SAVES_DIR
            self.entries, self.directory_error = self.read_directory(c.SAVES_DIR)
            self.summary_cache.clear()
            self.preview_cache.clear()

        self._apply_filter()
        self.layout_browser()
        self.elements = [self.search_field]
        self.build_browser_controls()
        rect = self.regions["items"]
        # Every row is as tall as the longest wrapped save name needs.
        self.row_height = max([self.ROW_HEIGHT] + [ContentRow.height(entry, rect.width) + 6
                                                   for entry in self.filtered_entries])
        limit = min(0, rect.height - len(self.filtered_entries) * self.row_height)
        self.pane("items").value = max(limit, min(0, self.pane_scroll("items")))
        for index, y in self.layout_list_rows(len(self.filtered_entries), self.row_height, rect.y,
                                              cull_top=rect.top, cull_bottom=rect.bottom,
                                              scroll=self.pane("items")):
            row_rect = pygame.Rect(rect.x, y, rect.width, self.row_height - 6)
            entry = self.filtered_entries[index]
            row = ContentRow(row_rect, entry, self.selected_entry == entry, lambda e=entry: self.toggle_entry(e))
            self.add_pane_row("items", row)
            row.click_guard = lambda r=rect: r.collidepoint(pygame.mouse.get_pos())
        self._prepare_details()

        browse_button = Button(c.SCREEN_WIDTH - 496, 24, (160, 40), "blue", "Browse...", self.browse_save,
                               font_preset="normal")
        import_button = Button(c.SCREEN_WIDTH - 324, 24, (160, 40), "green", f"Import {c.ARCHIVE_EXTENSION}",
                               lambda: file_exchange.import_archive_to_dir(self, c.SAVES_DIR, self.reload_entries),
                               font_preset="normal")
        self.elements.extend([
            make_back_button(self.exit_screen),
            # The browser has no folders of its own to browse.
            *(() if IS_WEB else (browse_button,)),
            import_button,
            Button(c.SCREEN_WIDTH - 152, 24, (128, 40), "grey", "Refresh", self.reload_entries,
                   font_preset="normal"),
        ])
        if self.selected_entry:
            self.add_browser_action("Rename", lambda: self.call_selected(self.start_rename), 0, "blue")
            self.add_browser_action("Export", lambda: self.call_selected(self.export_save_archive), 1, "green")
            self.add_browser_action("Delete…", lambda: self.call_selected(self.start_delete), 2, "red")
        if self.selection_can_open:
            self.add_primary_action("Load Game")

    def read_directory(self, directory):
        """Read visible folders. Call only at entry or refresh."""
        entries = []
        try:
            os.makedirs(directory, exist_ok=True)
            with os.scandir(directory) as files:
                for entry in files:
                    if not entry.name.startswith(".") and entry.is_dir():
                        modified = entry.stat().st_mtime
                        label = datetime.fromtimestamp(modified).strftime(c.FILE_TIME_FORMAT)
                        entries.append(ContentEntry(entry.name, entry.path, modified, label))
        except OSError as error:
            return entries, f"Cannot read this directory: {error}"
        return entries, ""

    def layout_browser(self):
        """Place the list, details, and input regions."""
        margin, gap = self.MARGIN, self.GAP
        width = c.SCREEN_WIDTH - margin * 2
        list_width = self.LIST_AND_SEARCH_WIDTH
        panel_height = c.SCREEN_HEIGHT - self.PANEL_Y - self.BOTTOM_MARGIN
        self.list_panel = pygame.Rect(margin, self.PANEL_Y, list_width, panel_height)
        self.detail_panel = pygame.Rect(self.list_panel.right + gap, self.PANEL_Y,
                                        width - list_width - gap, panel_height)
        self.action_top = (self.detail_panel.bottom - margin - self.PRIMARY_ACTION_HEIGHT
                           - self.ACTION_GAP - self.ACTION_HEIGHT)
        self.regions = {
            "items": pygame.Rect(self.list_panel.x + 12, self.list_panel.y + 42,
                                 self.list_panel.width - 42, self.list_panel.height - 54),
            "details": pygame.Rect(self.detail_panel.x + margin, self.detail_panel.y + 68,
                                   self.detail_panel.width - margin * 2 - 16,
                                   self.action_top - self.detail_panel.y - 84),
        }
        for name, rect in self.regions.items():
            self.pane(name).content_rect = rect
        # Search, Clear, and Sort stay together above the item list.
        search_width = self.list_panel.width - self.CLEAR_BUTTON_WIDTH - self.SORT_BUTTON_WIDTH - 2 * self.CONTROL_GAP
        self.search_field.rect = pygame.Rect(self.list_panel.x, self.CONTROL_Y, search_width, self.CONTROL_HEIGHT)
        self.search_field.font_preset = self.SEARCH_FONT

    def build_browser_controls(self):
        """Build the search and sort controls for this layout."""
        y = self.search_field.rect.y
        clear_x = self.search_field.rect.right + self.CONTROL_GAP
        sort_x = clear_x + self.CLEAR_BUTTON_WIDTH + self.CONTROL_GAP
        sort_button = Button(sort_x, y, (self.SORT_BUTTON_WIDTH, self.CONTROL_HEIGHT), "grey",
                             f"Sort: {self.SORTS[self.sort_index][1]}", self.cycle_sort, font_preset="small")
        sort_button.fit_text = True
        sort_button.fit_single_line = True
        self.elements.extend([
            Button(clear_x, y, (self.CLEAR_BUTTON_WIDTH, self.CONTROL_HEIGHT), "red", "Clear",
                   self.clear_search, font_preset="small"),
            sort_button,
        ])

    # ---------------------------------------------------------------- #
    #                       SEARCH / SORT / SELECT                     #
    # ---------------------------------------------------------------- #

    def summary_for(self, entry):
        if entry.path not in self.summary_cache:
            self.summary_cache[entry.path] = queries.read_saved_content_summary(entry.path)
        return self.summary_cache[entry.path]

    def _apply_filter(self):
        search = self.search_field.text.strip().casefold()
        entries = [entry for entry in self.entries if search in entry.name.casefold()]
        sort = self.SORTS[self.sort_index][0]
        if sort == "recent":
            entries.sort(key=lambda entry: (-entry.modified, entry.name.casefold(), entry.name))
        else:
            entries.sort(key=lambda entry: (entry.name.casefold(), entry.name), reverse=sort == "reverse_name")
        selected_path = self.selected_entry.path if self.selected_entry else None
        self.filtered_entries = entries
        selected = next((entry for entry in entries if entry.path == selected_path), None)
        if selected != self.selected_entry:
            self.pane("details").value = 0
        self.selected_entry = selected

    def filter_entries(self, _text):
        self.pane("items").value = 0
        self.refresh_ui()

    def clear_search(self):
        self.search_field.text = ""
        self.filter_entries("")

    def cycle_sort(self):
        self.sort_index = (self.sort_index + 1) % len(self.SORTS)
        self.pane("items").value = 0
        self.refresh_ui()

    def select_entry(self, entry):
        self.selected_entry = entry
        self.pane("details").value = 0
        self.refresh_ui()

    def toggle_entry(self, entry):
        self.select_entry(None if self.selected_entry == entry else entry)

    def selected_detail_texts(self):
        """Use the same selected details for layout and rendering."""
        self.selection_error = ""
        texts = []
        if self.selected_entry:
            entry = self.selected_entry
            summary = self.summary_for(entry)
            self.selection_error = summary["error"]
            texts = [entry.modified_label, *summary["details"]]
            if self.selection_error:
                texts = [self.selection_error, "", *texts]
        return texts

    def _prepare_details(self):
        # The heading wraps, and its extra lines push the details down.
        heading = self.selected_entry.name if self.selected_entry else ""
        heading_font = fonts.get("heading2")
        self.detail_heading = render_wrapped_lines(
            heading, heading_font, self.detail_panel.width - self.MARGIN * 2, c.UI_TEXT_BRIGHT)
        extra = max(0, self.detail_heading.get_height() - heading_font.get_height())
        rect = self.regions["details"]
        rect.y += extra
        rect.height -= extra
        self.pane("details").content_rect = rect
        texts = self.selected_detail_texts()
        self.detail_preview = self.selected_map_preview(rect)
        self.detail_text_offset = self.detail_preview.get_height() + self.GAP if self.detail_preview is not None else 0
        font = fonts.get("normal")
        self.detail_lines = [font.render(line, True, c.UI_TEXT_LIGHT)
                             for text in texts for line in wrap_text(text, font, rect.width)]
        self.detail_line_height = font.get_linesize() + 5
        content_height = self.detail_text_offset + len(self.detail_lines) * self.detail_line_height
        self.pane("details").limit = min(0, rect.height - content_height)
        self.pane("details").value = max(self.pane("details").limit, min(0, self.pane_scroll("details")))

    def selected_map_preview(self, rect):
        """Cache the selected terrain image. Missing or unreadable images do not block loading."""
        if self.selected_entry is None:
            return None
        bounds = (rect.width, min(self.PREVIEW_HEIGHT, rect.height // 2))
        if min(bounds) <= 0:
            return None
        path = os.path.join(self.selected_entry.path, "terrain.png")
        key = (path, bounds)
        if key not in self.preview_cache:
            preview = None
            try:
                with open(path, "rb") as source:
                    is_png = source.read(8) == b"\x89PNG\r\n\x1a\n"
                if is_png:
                    image = pygame.image.load(path)
                    scale = min(bounds[0] / image.get_width(), bounds[1] / image.get_height(), 1)
                    size = (max(1, int(image.get_width() * scale)), max(1, int(image.get_height() * scale)))
                    preview = pygame.transform.scale(image, size)
            except (OSError, pygame.error):
                pass
            self.preview_cache[key] = preview
        return self.preview_cache[key]

    @property
    def selection_can_open(self):
        return self.selected_entry is not None and not self.selection_error

    def call_selected(self, handler):
        if self.selected_entry:
            handler(self.selected_entry.name)

    def add_browser_action(self, label, callback, slot, color):
        """Place an action in the details panel."""
        width = (self.detail_panel.width - self.MARGIN * 2
                 - self.ACTION_GAP * (self.ACTION_COUNT - 1)) // self.ACTION_COUNT
        x = self.detail_panel.x + self.MARGIN + slot * (width + self.ACTION_GAP)
        button = Button(x, self.action_top, (width, self.ACTION_HEIGHT), color, label, callback,
                        font_preset="normal", sound_kind="click")
        button.apply_state(enabled=self.selected_entry is not None, color=color)
        self.elements.append(button)

    def add_primary_action(self, label):
        """Place the selected item's primary action below the other actions."""
        width = self.detail_panel.width - self.MARGIN * 2
        button = Button(self.detail_panel.x + self.MARGIN,
                        self.detail_panel.bottom - self.MARGIN - self.PRIMARY_ACTION_HEIGHT,
                        (width, self.PRIMARY_ACTION_HEIGHT), "orange", label, self.activate_selected,
                        font_preset="heading1", sound_kind=None)
        button.apply_state(enabled=self.selection_can_open, color="orange")
        self.elements.append(button)

    # ---------------------------------------------------------------- #
    #                              ACTIONS                             #
    # ---------------------------------------------------------------- #

    def activate_selected(self):
        if self.selection_can_open:
            self.call_selected(self.load_specific_save)

    def export_save_archive(self, folder_name):
        file_exchange.export_dir_as_archive(os.path.join(c.SAVES_DIR, folder_name),
                                            f"{folder_name}{c.ARCHIVE_EXTENSION}", game_state=self)

    def browse_save(self):
        file_exchange.open_saved_content_folder(
            self, "Select Saved Game Folder", c.SAVES_DIR,
            lambda path: self.load_specific_save(path, play_sound=False))

    def load_specific_save(self, folder_name, *, play_sound=True):
        if play_sound:
            play_ui_sound("click")
        self.selected_save_path = os.path.join(c.SAVES_DIR, folder_name)
        self.go_to("MAP")

    @staticmethod
    def is_valid_name_char(char):
        return char.isalnum() or char in " _-"

    def start_rename(self, name):
        """Opens the popup that asks for a new name."""
        dialogs.ask_string("Rename", f"Enter a new name for '{name}':",
                           lambda new_name: self.finish_rename(name, new_name),
                           initial=name, is_valid_char=self.is_valid_name_char)

    def finish_rename(self, old_name, new_name):
        """Applies the popup's answer. Cancel gives None, which changes nothing."""
        name = (new_name or "").strip()
        old_path = os.path.join(c.SAVES_DIR, old_name)
        new_path = os.path.join(c.SAVES_DIR, name)
        if name and name != old_name and not os.path.exists(new_path):
            os.rename(old_path, new_path)
            sync_persisted(c.SAVES_DIR)
        if name and not os.path.exists(old_path) and os.path.isdir(new_path):
            self.selected_entry = ContentEntry(name, new_path, 0, "")
        self.reload_entries()

    def start_delete(self, name):
        """Opens the popup that asks the player to confirm the deletion."""
        dialogs.ask_yes_no("Delete", f"Delete '{name}'? This cannot be undone.",
                           lambda confirmed: self.delete_item(name) if confirmed else None)

    def delete_item(self, name):
        path = os.path.join(c.SAVES_DIR, name)
        if os.path.exists(path):
            shutil.rmtree(path)
            sync_persisted(c.SAVES_DIR)
        self.reload_entries()

    # ---------------------------------------------------------------- #
    #                          INPUT / DRAWING                         #
    # ---------------------------------------------------------------- #

    def handle_back_key(self):
        if self.search_field.active:
            self.finish_search()
        else:
            super().handle_back_key()

    def additional_events(self, event):
        self.route_pane_scroll(event)
        # Enter submits a focused search field without opening a game.
        if event.type != pygame.KEYDOWN or self.search_field.active:
            return
        if event.key == pygame.K_RETURN:
            if not self._search_was_active:
                self.activate_selected()
        elif event.key in (pygame.K_UP, pygame.K_DOWN) and self.filtered_entries:
            if self.selected_entry is None:
                index = 0 if event.key == pygame.K_DOWN else len(self.filtered_entries) - 1
            else:
                index = self.filtered_entries.index(self.selected_entry)
                index = max(0, min(len(self.filtered_entries) - 1, index + (1 if event.key == pygame.K_DOWN else -1)))
            rect = self.regions["items"]
            self.pane("items").ensure_row_visible(index, self.row_height, rect.height)
            self.select_entry(self.filtered_entries[index])

    def handle_events(self, events):
        for event in events:
            self._search_was_active = self.search_field.active
            super().handle_events([event])

    def draw_elements(self, surface):
        self.draw_panes(surface, foregrounds={"details": self._draw_details})

    def _draw_details(self, surface):
        rect = self.regions["details"]
        top = rect.y + self.pane_scroll("details")
        if self.detail_preview is not None:
            surface.blit(self.detail_preview, self.detail_preview.get_rect(midtop=(rect.centerx, top)))
        for index, line in enumerate(self.detail_lines):
            y = top + self.detail_text_offset + index * self.detail_line_height
            if y + self.detail_line_height > rect.top and y < rect.bottom:
                surface.blit(line, (rect.x, y))

    def additional_draw(self, surface):
        for rect in (self.list_panel, self.detail_panel):
            draw_pixel_panel(surface, rect, (35, 40, 52), recessed=True)
        font = fonts.get("normal")
        surface.blit(fonts.get(self.SEARCH_FONT).render("Search by name", True, c.UI_TEXT_DIM),
                     (self.MARGIN, self.CONTROL_Y - 23))
        surface.blit(font.render("Name / Last modified", True, c.UI_TEXT_DIM),
                     (self.list_panel.x + 14, self.list_panel.y + 12))
        surface.blit(self.detail_heading, (self.detail_panel.x + self.MARGIN, self.detail_panel.y + 20))
        count = f"{len(self.filtered_entries)} of {len(self.entries)} saves"
        count_surface = font.render(count, True, c.UI_TEXT_LIGHT)
        surface.blit(count_surface, (self.list_panel.right - 14 - count_surface.get_width(),
                                     self.list_panel.y + 12))
        if not self.filtered_entries:
            message = self.directory_error or ("No matching items. Clear the search to show all items."
                                               if self.search_field.text.strip() else self.EMPTY_MESSAGE)
            for index, line in enumerate(wrap_text(message, font, self.regions["items"].width - 24)):
                surface.blit(font.render(line, True, c.UI_TEXT_LIGHT),
                             (self.regions["items"].x + 12, self.regions["items"].y + 20 + index * 26))
        for name, rect in self.regions.items():
            self.draw_pane_scrollbar(surface, name, rect.right + 7, rect.top, rect.height)
