import data.constants as c
from data import queries
from ui.rendering.font_manager import fonts

# ==========================================
# LAYOUT
# ==========================================

# --- Map screen: resources along the top bar, right of the flag ---
TOP_RESOURCES_X = 116
TOP_RESOURCES_GAP = 40           # Between one entry's end and the next


def draw_top_resources(map_screen, surface):
    """Draws the map's resources, with net income, along the top bar."""
    if map_screen.hide_resource_hud:
        return
    hud_font = fonts.get("resource_hud")
    y = (c.TOP_UI_HEIGHT - hud_font.get_height()) // 2
    x = TOP_RESOURCES_X
    for text, color in queries.get_resource_hud_strings(map_screen):
        rendered = hud_font.render(text, True, color)
        surface.blit(rendered, (x, y))
        x += rendered.get_width() + TOP_RESOURCES_GAP
