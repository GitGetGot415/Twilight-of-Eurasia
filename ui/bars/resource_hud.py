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
TOP_RESOURCES_GAP = 40           # Between one entry's end and the next

# --- Full-width bar (Orders) ---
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
    x = TOP_RESOURCES_X
    for text, color in queries.get_resource_hud_strings(map_screen, include_net=True):
        rendered = hud_font.render(text, True, color)
        surface.blit(rendered, (x, y))
        x += rendered.get_width() + TOP_RESOURCES_GAP


def draw_resource_bar(surface, map_screen, target_nation=None, start_x=None):
    """Draws the full-width resource bar pinned to the bottom of a sub-screen.

    `start_x` overrides where the first resource is drawn -- Orders passes
    ui.bars.view_mode_buttons.RESOURCE_BAR_OFFSET_X so its copy of the
    view-mode button row (drawn at the same bottom-left corner) doesn't sit
    under the first entry or two.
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
