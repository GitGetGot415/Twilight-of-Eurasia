"""The player's faction territories, opened from the Politics panel's faction row."""
import pygame
from ui.navigation.screen import Screen
import data.constants as c
from ui.bars import ui_bars
from ui.rendering.font_manager import fonts
from ui.widgets.ui_elements import make_back_button


class FactionTerritoriesScreen(Screen):
    back_state = "POLITICS"

    def __init__(self):
        super().__init__()
        self.map_screen = None

    def on_enter(self, app, previous):
        self.start_view(app.states["MAP"])

    def start_view(self, map_ref):
        self.map_screen = map_ref
        self.map_screen.refresh_map_layers("faction_territories")
        self.refresh_ui()

    def refresh_ui(self):
        back_button = make_back_button(self.exit_screen)
        back_button.rect.centery = self.map_screen.top_bar_rect.centery
        self.elements = [back_button]

    def draw_background(self, surface):
        # Same live flat/checkerboard ocean background as the main map
        # (see Map.draw_background) instead of the generic always-on
        # checkerboard every other bg_image_path-less screen gets.
        if self.map_screen:
            self.map_screen.draw_background(surface)
        else:
            super().draw_background(surface)

    def additional_draw(self, surface):
        map_screen = self.map_screen
        if not map_screen:
            return

        previous_layer, previous_map = map_screen.base_layer, map_screen.active_map
        try:
            map_screen.base_layer = "FACTION_TERRITORIES"
            map_screen.rebuild_stale_map_layers("faction_territories")
            map_screen.active_map = map_screen.faction_territories_map
            map_screen.draw_clean_map_background(surface, draw_hud=False)
        finally:
            map_screen.base_layer, map_screen.active_map = previous_layer, previous_map

        top_bar = map_screen.top_bar_rect
        ui_bars.draw_top_bar(surface, top_bar)
        title_y = top_bar.centery - fonts.get("heading1").get_height() // 2
        ui_bars.draw_centered_title(surface, "Faction Territories (Pre-War Borders)", title_y,
                                    center_x=top_bar.centerx)

    def update(self):
        super().update()
        if self.map_screen:
            self.map_screen.camera.update(self.map_screen, c.SCREEN_HEIGHT)

    def handle_events(self, events):
        for event in events:
            super().handle_events([event])
            self.additional_events(event)

    def additional_events(self, event):
        if not self.map_screen: return
        
        if event.type in (pygame.MOUSEWHEEL, pygame.MOUSEMOTION, pygame.KEYDOWN):
            position = getattr(event, "pos", None)
            if position is None:
                position = pygame.mouse.get_pos()
            on_ui = self.map_screen.top_bar_rect.collidepoint(position)
            self.map_screen.camera.handle_input(event, self.map_screen, on_ui)

