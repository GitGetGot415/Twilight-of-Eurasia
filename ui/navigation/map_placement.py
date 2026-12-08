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
        map_screen = self.map_screen
        over_map = self.over_map(event.pos)
        pressed = event.type == pygame.MOUSEBUTTONDOWN
        if over_map or not pressed:
            map_screen.camera.handle_input(event, map_screen, not over_map,
                                           pan_buttons=map_input.mouse_buttons_for_map_panning())
        if pressed:
            if event.button == 1:
                self.placement_press = event.pos if over_map and self.placement_item else None
            return

        panned = map_screen.camera.finish_pan_drag(event.button)
        if event.button == 1:
            start, self.placement_press = self.placement_press, None
            if (start is not None and self.placement_item and over_map and not panned
                    and pygame.Vector2(start).distance_to(event.pos) <= 5):
                self.place_at(event.pos)

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self.placement_press = None
        for button in map_input.mouse_buttons_for_map_panning():
            self.map_screen.camera.finish_pan_drag(button)
