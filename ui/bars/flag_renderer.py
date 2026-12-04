import pygame
from functools import lru_cache

import data.constants as c
from ui import sound_effects
from ui.widgets import flag_icons

# The player's flag in the top-left corner, over the top bar and the menu row.
FLAG_RECT = pygame.Rect(8, 6, 96, 64)
FLAG_HOVER_BRIGHTNESS = 35


def flag_country(map_screen):
    """The player's country while its flag is shown, otherwise None."""
    session = map_screen.session
    if session.selection_mode or map_screen.hide_flag:
        return None
    country = session.player_country
    if country in c.UNPLAYABLE_NATIONS or country not in map_screen.world.nation_data:
        return None
    return country


def flag_button_rect(map_screen):
    """The flag's hitbox while the Politics panel is available."""
    session = map_screen.session
    if session.is_saving or session.ai_is_thinking or session.viewing_ai_moves:
        return None
    return FLAG_RECT.copy() if flag_country(map_screen) is not None else None


def handle_flag_event(map_screen, event, position, activate):
    rect = flag_button_rect(map_screen)
    if rect is None or position is None or not rect.collidepoint(position):
        return False
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        sound_effects.play_ui_sound("paper")
        activate()
    return event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                          pygame.MOUSEMOTION, pygame.MOUSEWHEEL)


@lru_cache(maxsize=64)
def _highlighted_flag(flag):
    highlighted = flag.copy()
    highlighted.fill((FLAG_HOVER_BRIGHTNESS,) * 3, special_flags=pygame.BLEND_RGB_ADD)
    return highlighted


def draw_flag(map_screen, surface):
    """Draw the cached flag and highlight it on hover while it is clickable."""
    country = flag_country(map_screen)
    if country is None:
        return
    flag = flag_icons.flag_surface(country, map_screen.world.nation_data, FLAG_RECT.size)
    button_rect = flag_button_rect(map_screen)
    hovered = button_rect is not None and button_rect.collidepoint(pygame.mouse.get_pos())
    surface.blit(_highlighted_flag(flag) if hovered else flag, FLAG_RECT)
    pygame.draw.rect(surface, c.UI_ACCENT_BLUE if hovered else c.UI_TEXT_LIGHT,
                     FLAG_RECT, 3 if hovered else 1)
