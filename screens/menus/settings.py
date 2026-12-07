"""Player preferences for display, sound and controls."""

import data.constants as c
from data.io.settings_io import save_settings
from ui import sound_effects
from ui.navigation.screen import Screen
from ui.widgets.ui_elements import Button, Slider, make_back_button, make_toggle_button


class Settings(Screen):
    title = "Settings"

    def __init__(self, controller):
        self.controller = controller
        super().__init__()

    def on_enter(self, app, previous):
        self.return_to_previous_context(app, previous)
        self.refresh_ui()

    def draw_background(self, surface):
        surface.fill(c.DEFAULT_BG_COLOR)

    def refresh_ui(self):
        controller = self.controller
        x = c.SCREEN_WIDTH // 2 - 140
        width = 280
        self.elements = [
            make_back_button(self.exit_screen),
            Button(x, 130, (width, 40), "blue", "Toggle Fullscreen", self.toggle_fullscreen),
            make_toggle_button(x, 180, (width, 40), "Show FPS", controller.show_fps, self.toggle_fps),
            Slider(x, 245, width, "Music Volume", controller.music_volume, self.set_music_volume),
            Slider(x, 320, width, "Sound Effects Volume", controller.sfx_volume, self.set_sfx_volume),
            Button(x, 395, (width, 40), "blue", "Key Bindings", lambda: self.go_to("KEYBINDS")),
            Button(x, 445, (width, 40), "blue", "Mouse Controls", lambda: self.go_to("MOUSE_SETTINGS")),
        ]

    def save(self):
        save_settings(self.controller)

    def toggle_fullscreen(self):
        self.controller.toggle_fullscreen()

    def toggle_fps(self):
        self.controller.show_fps = not self.controller.show_fps
        self.save()
        self.refresh_ui()

    def set_sfx_volume(self, value):
        self.controller.sfx_volume = value
        sound_effects.set_sfx_volume(value)
        self.save()

    def set_music_volume(self, value):
        self.controller.music_volume = value
        if self.controller.music is not None:
            self.controller.music.set_volume(self.controller.track_volume(self.controller.now_playing))
        self.save()
