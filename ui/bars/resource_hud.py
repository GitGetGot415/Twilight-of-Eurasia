import pygame
import data.constants as c
from data import queries
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.background_styles import RESOURCE_BAR_STYLES

# ==========================================
# LAYOUT
# ==========================================

# --- Map screen: resources along the top bar, right of the flag ---
TOP_RESOURCES_X = 116
TOP_RESOURCES_SPACING = 200

# --- Full-width bar (Production / Orders / diplomacy sub-screens) ---
BAR_HEIGHT = 60
BAR_LINE_COLOR = (100, 100, 100)
BAR_START_X = 50
BAR_SPACING = 300
BAR_TEXT_OFFSET_Y = 15


def draw_top_resources(map_screen, surface):
    """Draws the map's resources, with net income, along the top bar."""
    if map_screen.hide_resource_hud:
        return
    hud_font = fonts.get("resource_hud")
    y = (c.TOP_UI_HEIGHT - hud_font.get_height()) // 2
    for i, (text, color) in enumerate(queries.get_resource_hud_strings(map_screen, include_net=True)):
        surface.blit(hud_font.render(text, True, color), (TOP_RESOURCES_X + i * TOP_RESOURCES_SPACING, y))


def draw_resource_bar(surface, map_screen, target_nation=None, start_x=None):
    """Draws the full-width resource bar pinned to the bottom of a sub-screen.

    The Production and Orders screens both show this exact bar; keeping it
    here means a tweak to its height or spacing lands on both at once instead
    of the two copies drifting apart.

    `start_x` overrides where the first resource is drawn -- Production and
    Orders pass ui.bars.view_mode_buttons.RESOURCE_BAR_OFFSET_X so their copy
    of the view-mode button row (drawn at the same bottom-left corner) doesn't
    sit under the first entry or two.
    """
    bar_rect = pygame.Rect(0, c.SCREEN_HEIGHT - BAR_HEIGHT, c.SCREEN_WIDTH, BAR_HEIGHT)
    style = RESOURCE_BAR_STYLES["full_width"]
    ui_elements.draw_pixel_panel(surface, bar_rect, style["color"], BAR_LINE_COLOR,
                                 gradient_strength=style["gradient_strength"])

    res_font = fonts.get("production_hud")
    resources = queries.get_resource_hud_strings(map_screen, include_net=False, target_nation=target_nation)
    x0 = BAR_START_X if start_x is None else start_x
    for i, (text, color) in enumerate(resources):
        surface.blit(res_font.render(text, True, color),
                     (x0 + (i * BAR_SPACING), bar_rect.y + BAR_TEXT_OFFSET_Y))

    return bar_rect
