"""Player preferences for display, sound and controls."""

import data.constants as c
from data import queries
from data.io import standalone_game
from ui import sound_effects
from ui.navigation.screen import Screen
from ui.rendering.standalone_background import StandaloneBackground
from ui.widgets.ui_elements import Button, Slider, make_back_button, make_toggle_button


class Settings(Screen):
    title = "Settings"

    def __init__(self, controller, *, standalone=None, preview=False, standalone_settings=None):
        self.controller = controller
        self.preview = preview
        self.is_standalone = standalone_game.IS_STANDALONE if standalone is None else standalone
        if self.is_standalone and standalone_settings is None:
            standalone_settings = standalone_game.export_settings()
        self.background = StandaloneBackground(standalone_settings) if self.is_standalone else None
        super().__init__()

    def on_enter(self, app, previous):
        self.return_to_previous_context(app, previous)
        self.refresh_ui()

    def draw_background(self, surface):
        if self.background is None:
            super().draw_background(surface)
        else:
            self.background.draw(surface)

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
            Button(x, 495, (width, 40), "blue", f"Input: {controller.control_mode.title()}", self.cycle_control),
        ]

    def save(self):
        if not self.preview:
            queries.save_global_settings(self.controller)

    def toggle_fullscreen(self):
        if not self.preview:
            self.controller.toggle_fullscreen()

    def toggle_fps(self):
        self.controller.show_fps = not self.controller.show_fps
        self.save()
        self.refresh_ui()

    def cycle_control(self):
        index = c.CONTROL_MODES.index(self.controller.control_mode)
        mode = c.CONTROL_MODES[(index + 1) % len(c.CONTROL_MODES)]
        self.controller.control_mode = mode
        if not self.preview:
            c.apply_runtime_settings({"control_mode": mode})
            self.controller.touch_input.cancel()
        self.save()
        self.refresh_ui()

    def set_sfx_volume(self, value):
        self.controller.sfx_volume = value
        if not self.preview:
            sound_effects.set_sfx_volume(value)
        self.save()

    def set_music_volume(self, value):
        self.controller.music_volume = value
        if not self.preview and self.controller.music is not None:
            self.controller.music.set_volume(self.controller.track_volume(self.controller.now_playing))
        self.save()
