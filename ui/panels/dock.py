"""The panel docked on the left of the map.

A selected state or province shows in a compact panel in the lower-left corner
(ui/panels/sidebar_info.py). Clicking its owner flag shows the owner in the
Country tab, which fills the left side under the top bar and menu row. The
player's own country is shown in the Politics panel instead. The modules that
fill it take their positions from here, and map_renderer draws it. The menu panels (Research, Production,
Economy, ...) dock in the same place with the same top edge, header and frame;
see DockedPanelScreen.
"""
import pygame

import data.constants as c
from data import queries
from ui.bars import ui_bars
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.widgets.text_utils import fit_text

# ==========================================
# LAYOUT
# ==========================================

TOP = 84
WIDTH = 360
PAD = 10
RECT = pygame.Rect(0, TOP, WIDTH, c.SCREEN_HEIGHT - TOP)
INNER_WIDTH = WIDTH - 2 * PAD
BOTTOM = RECT.bottom - PAD
PANEL_RGBA = (*c.HUD_PANEL_BG, 245)

# --- The close button at the top right ---
TAB_Y = TOP + 6
CLOSE_SIZE = (28, 28)
CLOSE_X = RECT.right - PAD - CLOSE_SIZE[0]
CONTENT_TOP = TAB_Y + CLOSE_SIZE[1] + 8

# --- Country tab: header, opinions, actions, diplomatic info ---
PORTRAIT_SIZE = 72
HEADER_FLAG_SIZE = (54, 36)
HEADER_BOTTOM = CONTENT_TOP + PORTRAIT_SIZE + 8
RELATION_ROW_HEIGHT = 20
RELATION_GAP = 4
RELATION_ROW_RECTS = tuple(
    pygame.Rect(PAD, HEADER_BOTTOM + index * (RELATION_ROW_HEIGHT + RELATION_GAP), INNER_WIDTH, RELATION_ROW_HEIGHT)
    for index in range(2))
ACTIONS_TOP = RELATION_ROW_RECTS[-1].bottom + 8
ACTION_ROW_HEIGHT = 30
ACTION_BUTTON_SIZE = (INNER_WIDTH - 14, ACTION_ROW_HEIGHT)
ACTIONS_MAX_HEIGHT = 5 * ACTION_ROW_HEIGHT

def selection_province(map_screen):
    """The selected province or the clicked province anchoring a state selection."""
    return getattr(map_screen, "selected_province", None) or getattr(map_screen, "selected_state_anchor", None)


def selection_provinces(map_screen, anchor):
    """The tiles included in the dock's details."""
    return queries.get_state_provinces(map_screen, anchor.get("state")) or [anchor]


def owner(map_screen, province):
    """The state's owner: its city's, or the province's own without a city."""
    city = queries.get_state_city(map_screen, province.get("state"))
    return (city or province).get("owner", "Unclaimed")


def is_open(map_screen):
    return not map_screen.session.selection_mode and bool(selection_province(map_screen))


def country(map_screen):
    """The country of the Country tab, or None when there is none."""
    province = selection_province(map_screen)
    country_id = owner(map_screen, province) if province else None
    if country_id in c.UNPLAYABLE_NATIONS or country_id not in map_screen.world.nation_data:
        return None
    return country_id


def tab(map_screen):
    """The tab showing: "PROVINCE" or "COUNTRY"."""
    if country(map_screen) is None:
        return "PROVINCE"
    return map_screen.dock_tab


def rect(map_screen):
    """Where the panel showing covers the map."""
    if tab(map_screen) == "COUNTRY":
        return RECT
    from ui.panels import sidebar_info
    return sidebar_info.selected_sidebar(map_screen).rect


def open_for_province(map_screen, province):
    """A foreign country's land opens on its Country tab, anything else on Province."""
    foreign = queries.is_foreign_playable(province.get("owner"), map_screen.session.player_country,
                                          map_screen.world.nation_data)
    map_screen.dock_tab = "COUNTRY" if foreign else "PROVINCE"


def diplomatic_info_rect(relations_shown, actions_rect):
    """The Diplomatic Info box fills the Country tab below whatever sits above it."""
    if actions_rect is not None:
        top = actions_rect.bottom + 8
    elif relations_shown:
        top = ACTIONS_TOP
    else:
        top = HEADER_BOTTOM
    return pygame.Rect(PAD, top, INNER_WIDTH, BOTTOM - top)


def draw_frame(surface, rect=RECT):
    """The panel's background. The menu panels (DockedPanelScreen) pass their wider rect."""
    ui_bars.draw_translucent_panel(surface, rect, PANEL_RGBA, border_color=c.HUD_PANEL_BORDER, border_width=1)


def draw_country_header(map_screen, surface, country_id):
    """Leader portrait, then the flag and name, the leader's name and title."""
    nation = map_screen.world.nation_data[country_id]
    portrait = queries.decode_b64_to_surf(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                          is_portrait=True, country_name=country_id)
    portrait_rect = pygame.Rect(PAD, CONTENT_TOP, PORTRAIT_SIZE, PORTRAIT_SIZE)
    surface.blit(pygame.transform.scale(portrait, portrait_rect.size), portrait_rect)
    pygame.draw.rect(surface, (200, 200, 200), portrait_rect, 1)

    x = portrait_rect.right + PAD
    width = RECT.right - PAD - x
    flag = flag_icons.flag_surface(country_id, map_screen.world.nation_data, HEADER_FLAG_SIZE)
    surface.blit(flag, (x, CONTENT_TOP))
    pygame.draw.rect(surface, c.UI_TEXT_LIGHT, (x, CONTENT_TOP, *HEADER_FLAG_SIZE), 1)

    name_x = x + HEADER_FLAG_SIZE[0] + 8
    name_font = fonts.get("heading2")
    name = fit_text(queries.get_country_display_name(country_id, map_screen.world.nation_data),
                    name_font, RECT.right - PAD - name_x)
    surface.blit(name_font.render(name, True, c.UI_TEXT_BRIGHT),
                 (name_x, CONTENT_TOP + (HEADER_FLAG_SIZE[1] - name_font.get_height()) // 2))

    y = CONTENT_TOP + HEADER_FLAG_SIZE[1] + 4
    for text, preset, color in ((nation.get("leader_name", ""), "normal", c.UI_TEXT_LIGHT),
                                (nation.get("leader_title", "").strip(), "small", c.UI_TEXT_MUTED)):
        if text:
            font = fonts.get(preset)
            surface.blit(font.render(fit_text(text, font, width), True, color), (x, y))
            y += font.get_height()
