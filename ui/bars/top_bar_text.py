import pygame
import data.constants as c
from map_logic.system32 import turn_manager
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars

# ==========================================
# LAYOUT
# ==========================================

# The clock sits at the right of the top bar, left of Menu.
TOP_BUTTON_Y = 6
CLOCK_BUTTON_SIZE = (32, 32)
MENU_BUTTON_SIZE = (64, 32)
CLOCK_GAP = 4
MENU_BUTTON_X = c.SCREEN_WIDTH - 8 - MENU_BUTTON_SIZE[0]
SPEED_UP_X = MENU_BUTTON_X - 12 - CLOCK_BUTTON_SIZE[0]

DATE_PAD_X = 6
DATE_BOX_Y = 3
DATE_BOX_HEIGHT = c.TOP_UI_HEIGHT - 2 * DATE_BOX_Y
DATE_TEXT_Y = DATE_BOX_Y + 2
DATE_TEXT_COLOR = (255, 255, 255)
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


def date_rect():
    """Reserve space for a two-digit day and three-letter month in the monospace font."""
    width = fonts.get("date_bar").size("00:00, 00 Mon 0000")[0] + 2 * DATE_PAD_X
    return pygame.Rect(SPEED_UP_X - CLOCK_GAP - width, DATE_BOX_Y, width, DATE_BOX_HEIGHT)


def clock_buttons(map_screen):
    """The buttons at the right of the top bar: the clock's, then Menu."""
    return map_screen.btn_speed_down, map_screen.btn_clock, map_screen.btn_speed_up, map_screen.btn_system_menu


def clock_rect(map_screen):
    """The right of the top bar, from the clock to the Menu button."""
    left = map_screen.btn_speed_down.rect.left
    return pygame.Rect(left, 0, c.SCREEN_WIDTH - left, c.TOP_UI_HEIGHT)


def draw_clock(map_screen, surface):
    """Draw the live clock and the Menu button over a panel or a cached frame."""
    clip = surface.get_clip()
    surface.set_clip(clip.clip(clock_rect(map_screen)))
    ui_bars.draw_top_bar(surface, map_screen.top_bar_rect)
    draw_top_text(map_screen, surface)
    for button in clock_buttons(map_screen):
        button.draw(surface)
    surface.set_clip(clip)


def draw_top_text(map_screen, surface):
    """Draws the date and the clock speed pips at the right of the top bar."""
    rect = date_rect()
    ui_bars.draw_translucent_panel(surface, rect, (*TOP_BAR_TEXT_BG_COLOR, TOP_BAR_TEXT_BG_ALPHA),
                                   border_color=TOP_BAR_TEXT_BORDER_COLOR, border_width=1)
    time_manager = map_screen.world.time_manager
    month = time_manager.months[time_manager.month_index][:3]
    date = f"{time_manager.day} {month} {time_manager.year}"
    ended = time_manager.campaign_ended
    text = "Campaign Ended" if ended else f"{time_manager.get_time_string()}, {date}"
    date_surf = fonts.get("date_bar").render(text, True, DATE_TEXT_COLOR)
    surface.blit(date_surf, date_surf.get_rect(midtop=(rect.centerx, DATE_TEXT_Y)))

    if ended:
        final_date = fonts.get("tiny").render(date, True, DATE_TEXT_COLOR)
        surface.blit(final_date, final_date.get_rect(midtop=(rect.centerx, DATE_TEXT_Y + date_surf.get_height())))
        return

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
