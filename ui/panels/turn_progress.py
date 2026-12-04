import pygame
import data.constants as c
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars
from ui.widgets import ui_elements


def draw_simple_refresh_bar(surface, status_text, completed, total):
    """Unified data refresh overlay to prevent duplication on base menu screens."""
    ui_bars.draw_fullscreen_overlay(surface, 200)

    center_x, center_y = c.SCREEN_WIDTH // 2, c.SCREEN_HEIGHT // 2
    
    font_title = fonts.get("title")
    txt = font_title.render(status_text, True, (255, 255, 255))
    surface.blit(txt, txt.get_rect(center=(center_x, center_y - 40)))

    bar_w, bar_h = 400, 30
    bar_x = center_x - (bar_w // 2)
    
    progress_ratio = (completed / float(total)) if total > 0 else 0.0
    ui_elements.draw_progress_bar(surface, pygame.Rect(bar_x, center_y, bar_w, bar_h), progress_ratio)

    pct_txt = fonts.get("tiny").render(f"{completed} / {total}", True, (255, 255, 255))
    surface.blit(pct_txt, pct_txt.get_rect(center=(center_x, center_y + bar_h // 2)))
