import pygame
import data.constants as c
from map_logic.system32 import turn_manager
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars

# ==========================================
# LAYOUT
# ==========================================

# The clock sits at the right of the top bar: [-] [pause] date [+], then Menu.
# screens/game/map_buttons.py places its buttons around date_rect.
TOP_BUTTON_Y = 6
CLOCK_BUTTON_SIZE = (32, 32)
MENU_BUTTON_SIZE = (64, 32)
CLOCK_GAP = 6
MENU_BUTTON_X = c.SCREEN_WIDTH - 8 - MENU_BUTTON_SIZE[0]
SPEED_UP_X = MENU_BUTTON_X - 12 - CLOCK_BUTTON_SIZE[0]

DATE_PAD_X = 10
DATE_BOX_Y = 3
DATE_BOX_HEIGHT = c.TOP_UI_HEIGHT - 2 * DATE_BOX_Y
DATE_TEXT_Y = DATE_BOX_Y + 2
TOP_BAR_TEXT_BG_ALPHA = 180
TOP_BAR_TEXT_BG_COLOR = (30, 30, 40)
TOP_BAR_TEXT_BORDER_COLOR = (100, 100, 100)

# One pip per clock speed along the bottom of the date box.
PIP_SIZE = (12, 4)
PIP_GAP = 3
PIP_BOTTOM_MARGIN = 4
PIP_ON_COLOR = (90, 220, 90)
PIP_PAUSED_COLOR = (220, 90, 90)
PIP_OFF_COLOR = (70, 70, 80)


def _date_text(map_screen):
    time_manager = map_screen.world.time_manager
    time = "Campaign Ended" if time_manager.campaign_ended else time_manager.get_time_string()
    return f"{time}  {time_manager.get_date_string()}"


def date_rect(map_screen):
    """The date box, as wide as the date, ending left of the Faster button."""
    width = fonts.get("date_bar").size(_date_text(map_screen))[0] + 2 * DATE_PAD_X
    return pygame.Rect(SPEED_UP_X - CLOCK_GAP - width, DATE_BOX_Y, width, DATE_BOX_HEIGHT)


def draw_top_text(map_screen, surface):
    """Draws the date and the clock speed pips at the right of the top bar."""
    rect = date_rect(map_screen)
    ui_bars.draw_translucent_panel(surface, rect, (*TOP_BAR_TEXT_BG_COLOR, TOP_BAR_TEXT_BG_ALPHA),
                                   border_color=TOP_BAR_TEXT_BORDER_COLOR, border_width=1)
    date_surf = fonts.get("date_bar").render(_date_text(map_screen), True, (255, 255, 255))
    surface.blit(date_surf, (rect.x + DATE_PAD_X, DATE_TEXT_Y))

    session = map_screen.session
    speeds = turn_manager.SPEEDS
    pips_width = len(speeds) * PIP_SIZE[0] + (len(speeds) - 1) * PIP_GAP
    x = rect.centerx - pips_width // 2
    y = rect.bottom - PIP_BOTTOM_MARGIN - PIP_SIZE[1]
    for speed in speeds:
        if speed > session.clock_speed:
            color = PIP_OFF_COLOR
        else:
            color = PIP_PAUSED_COLOR if session.clock_paused else PIP_ON_COLOR
        pygame.draw.rect(surface, color, (x, y, *PIP_SIZE))
        x += PIP_SIZE[0] + PIP_GAP
