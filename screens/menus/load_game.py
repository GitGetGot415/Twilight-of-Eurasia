import os
from ui.dialogs import file_exchange
from ui.widgets.content_browser import ContentBrowserScreen
from screens.game import map_launch
from ui.widgets.ui_elements import Button, make_back_button
from ui.sound_effects import play_ui_sound
import data.constants as c


class Load_Game(ContentBrowserScreen):
    back_state = "MENU"
    title = "LOAD GAME"
    content_label = "saves"

    def __init__(self):
        super().__init__()
        self.refresh_ui()

    def draw_background(self, surface):
        surface.fill(c.DEFAULT_BG_COLOR)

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
    def managed_dir(self):
        return c.SAVES_DIR

    def refresh_ui(self):
        self.build_browser(self.managed_dir, "No saves yet. Save a game or import a .zip archive.")
        browse_button = Button(c.SCREEN_WIDTH - 496, 24, (160, 40), "blue", "Browse...", self.browse_save,
                               font_preset="button_small")
        import_button = Button(c.SCREEN_WIDTH - 324, 24, (160, 40), "green", "Import .zip",
                               lambda: file_exchange.import_zip_to_dir(self, self.managed_dir, self.reload_entries),
                               font_preset="button_small")
        self.elements.extend([
            make_back_button(self.exit_screen),
            browse_button,
            import_button,
            Button(c.SCREEN_WIDTH - 152, 24, (128, 40), "grey", "Refresh", self.reload_entries,
                   font_preset="button_small"),
        ])
        if self.selected_entry:
            self.add_browser_action("Rename", lambda: self.call_selected(self.start_rename), 0, "blue")
            self.add_browser_action("Export", lambda: self.call_selected(self.export_save_zip), 1, "green")
            self.add_browser_action("Delete…", lambda: self.call_selected(self.start_delete), 2, "red")
        if self.selection_can_open:
            self.add_primary_action("Load Game")

    def activate_selected(self):
        if self.selection_can_open:
            self.call_selected(self.load_specific_save)

    def export_save_zip(self, folder_name):
        file_exchange.export_dir_as_zip(os.path.join(self.managed_dir, folder_name), f"{folder_name}.zip",
                                        game_state=self)

    def browse_save(self):
        file_exchange.open_saved_content_folder(
            self, "Select Saved Game Folder", self.managed_dir,
            lambda path: self.load_specific_save(path, play_sound=False))

    def load_specific_save(self, folder_name, *, play_sound=True):
        if play_sound:
            play_ui_sound("click")
        self.selected_save_path = os.path.join(self.managed_dir, folder_name)
        self.go_to("MAP")
