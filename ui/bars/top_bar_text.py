import pygame
import data.constants as c
from map_logic.system32 import turn_manager
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars
from ui.widgets.ui_elements import draw_hud_frame

# ==========================================
# LAYOUT
# ==========================================

# Music, the clock, and Menu sit at the right of the top bar.
TOP_BUTTON_Y = 8
CLOCK_BUTTON_SIZE = (26, 28)
MUSIC_BUTTON_SIZE = (28, 28)
MUSIC_GAP = 6
MENU_BUTTON_SIZE = (64, 32)
CLOCK_GAP = 3
MENU_BUTTON_X = c.SCREEN_WIDTH - 8 - MENU_BUTTON_SIZE[0]
MENU_BUTTON_Y = (c.TOP_UI_HEIGHT - MENU_BUTTON_SIZE[1]) // 2
CLOCK_X = MENU_BUTTON_X - 12 - CLOCK_BUTTON_SIZE[0]
SPEED_UP_X = CLOCK_X - CLOCK_GAP - CLOCK_BUTTON_SIZE[0]
DATE_PAD_X = 8

PIP_WIDTH = 5
PIP_GAP = 3
PIPS_WIDTH = len(turn_manager.SPEEDS) * (PIP_WIDTH + PIP_GAP) - PIP_GAP
PIPS_X = SPEED_UP_X - 2 * CLOCK_GAP - PIPS_WIDTH
SPEED_DOWN_X = PIPS_X - 2 * CLOCK_GAP - CLOCK_BUTTON_SIZE[0]


def date_rect(year):
    """Reserve space for a two-digit day, three-letter month and the current year."""
    width = fonts.get("date_bar").size(f"00:00  00 Mon {year:04d}")[0] + 2 * DATE_PAD_X
    return pygame.Rect(SPEED_DOWN_X - CLOCK_GAP - width, TOP_BUTTON_Y, width, CLOCK_BUTTON_SIZE[1])


def music_button_rect(year):
    rect = pygame.Rect((0, TOP_BUTTON_Y), MUSIC_BUTTON_SIZE)
    rect.right = date_rect(year).left - CLOCK_GAP - MUSIC_GAP
    return rect


def control_buttons(map_screen):
    return (map_screen.btn_gp_music, map_screen.btn_speed_down, map_screen.btn_speed_up,
            map_screen.btn_clock, map_screen.btn_system_menu)


def controls_rect(map_screen):
    left = map_screen.btn_gp_music.rect.left
    return pygame.Rect(left, 0, c.SCREEN_WIDTH - left, c.TOP_UI_HEIGHT)


def draw_controls(map_screen, surface):
    """Draw the right-hand controls over a panel or a cached frame."""
    clip = surface.get_clip()
    surface.set_clip(clip.clip(controls_rect(map_screen)))
    ui_bars.draw_top_bar(surface, map_screen.top_bar_rect)
    draw_top_text(map_screen, surface)
    for button in control_buttons(map_screen):
        button.draw(surface)
    surface.set_clip(clip)


def draw_top_text(map_screen, surface):
    """Draw the date and five speed pips in the clock's shared frame."""
    time_manager = map_screen.world.time_manager
    rect = date_rect(time_manager.year)
    frame = rect.union(map_screen.btn_clock.rect).inflate(2 * CLOCK_GAP, 2 * CLOCK_GAP)
    draw_hud_frame(surface, frame, c.HUD_INSET_COLOR)
    month = time_manager.months[time_manager.month_index][:3]
    date = f"{time_manager.day} {month} {time_manager.year}"
    text = f"{time_manager.get_time_string()}  {date}"
    label = fonts.get("date_bar").render(text, True, c.HUD_TEXT_COLOR)
    surface.blit(label, label.get_rect(midleft=(rect.left + DATE_PAD_X, rect.centery)))

    for index, speed in enumerate(turn_manager.SPEEDS):
        x = PIPS_X + index * (PIP_WIDTH + PIP_GAP)
        height = 5 + 2 * index
        color = c.HUD_ACCENT_COLOR if speed <= map_screen.session.clock_speed else c.HUD_PANEL_BORDER
        pygame.draw.rect(surface, color, (x, rect.centery + 6 - height, PIP_WIDTH, height))
