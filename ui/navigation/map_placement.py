import pygame

import data.constants as c
from screens.game import map_input
from ui.camera import camera_handler


class MapPlacement:
    """Let a docked panel use map clicks to place its selected item."""

    placement_press = None
    placement_item = None

    def focus_province(self, province):
        """Center the map on a province, in the part beside the panel."""
        map_screen = self.map_screen
        camera_handler.center_camera_on_province(
            map_screen.camera, province["center"], c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
            map_screen.total_ui_h, x_offset=self.PANEL_WIDTH // 2)

    def over_map(self, position):
        return self.touch_map_at(position) is self.map_screen

    def handle_events(self, events):
        for event in events:
            if self.done:
                return
            super().handle_events([event])
            if (not self.done and not self.live_content_busy
                    and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)):
                self.handle_map_pointer(event)

    def handle_map_pointer(self, event):
        """A click on the map places the selected item. The docked panel has already given
        the press to the camera, so a press that dragged the map places nothing."""
        map_screen = self.map_screen
        over_map = self.over_map(event.pos)
        pressed = event.type == pygame.MOUSEBUTTONDOWN
        if pressed:
            buttons = (1, 3) if hasattr(self, "remove_at") else (1,)
            if event.button in buttons:
                self.placement_press = (event.button, event.pos) if over_map and self.placement_item else None
            return

        panned = map_screen.camera.finish_pan_drag(event.button)
        if event.button in (1, 3):
            press, self.placement_press = self.placement_press, None
            if (press is not None and press[0] == event.button and self.placement_item and over_map and not panned
                    and pygame.Vector2(press[1]).distance_to(event.pos) <= 5):
                if event.button == 1:
                    self.place_at(event.pos)
                elif hasattr(self, "remove_at"):
                    self.remove_at(event.pos)

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self.placement_press = None
        for button in map_input.mouse_buttons_for_map_panning():
            self.map_screen.camera.finish_pan_drag(button)
