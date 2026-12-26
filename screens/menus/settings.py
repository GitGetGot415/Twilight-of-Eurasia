"""Player preferences for display, sound and controls."""

import data.constants as c
from data.settings_io import save_settings
from ui import dialogs, sound_effects
from ui.bars import ui_bars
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

    def refresh_ui(self):
        controller = self.controller
        x = c.SCREEN_WIDTH // 2 - 140
        width = 280
        speed = controller.checkerboard_scroll_speed
        strength = controller.checkerboard_gradient_strength
        self.checkerboard_speed_slider = Slider(
            x, 520, width, f"Checkerboard speed: {speed:g} px/s", speed, self.set_checkerboard_speed,
            visual_max=c.MAX_CHECKERBOARD_SCROLL_SPEED, allowed_max=c.MAX_CHECKERBOARD_SCROLL_SPEED)
        self.checkerboard_strength_slider = Slider(
            x, 595, width, f"Checkerboard saturation: {strength:.2f}", strength, self.set_checkerboard_strength,
            visual_max=c.MAX_CHECKERBOARD_GRADIENT_STRENGTH, allowed_max=c.MAX_CHECKERBOARD_GRADIENT_STRENGTH)
        self.elements = [
            make_back_button(self.exit_screen),
            Button(x, 130, (width, 40), "blue", "Toggle fullscreen", self.toggle_fullscreen),
            make_toggle_button(x, 180, (width, 40), "Show FPS", controller.show_fps, self.toggle_fps),
            Slider(x, 245, width, "Music volume", controller.music_volume, self.set_music_volume),
            Slider(x, 320, width, "Sound effects volume", controller.sfx_volume, self.set_sfx_volume),
            Button(x, 395, (width, 40), "blue", "Key bindings", lambda: self.go_to("KEYBINDS")),
            Button(x, 445, (width, 40), "blue", "Mouse controls", lambda: self.go_to("MOUSE_SETTINGS")),
            self.checkerboard_speed_slider,
            self.checkerboard_strength_slider,
            Button(x, c.SCREEN_HEIGHT - 70, (width, 40), "red", "Reset to defaults", self.confirm_reset_defaults),
        ]

    def save(self):
        save_settings(self.controller)

    def toggle_fullscreen(self):
        self.controller.toggle_fullscreen()

    def confirm_reset_defaults(self):
        dialogs.ask_yes_no("Reset Settings", "Restore all player settings to their defaults?",
                           self.reset_defaults, yes_label="Reset", no_label="Cancel", destructive=True)

    def reset_defaults(self, confirmed):
        if confirmed:
            self.controller.reset_settings()
            self.refresh_ui()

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

    def set_checkerboard_speed(self, value):
        speed = round(value)
        self.controller.checkerboard_scroll_speed = speed
        c.apply_runtime_settings({"checkerboard_scroll_speed": speed})
        ui_bars.checkerboard_scroll_offset()
        self.checkerboard_speed_slider.text = f"Checkerboard speed: {speed} px/s"
        self.save()

    def set_checkerboard_strength(self, value):
        strength = round(value, 2)
        self.controller.checkerboard_gradient_strength = strength
        c.apply_runtime_settings({"checkerboard_gradient_strength": strength})
        self.checkerboard_strength_slider.text = f"Checkerboard saturation: {strength:.2f}"
        self.save()
