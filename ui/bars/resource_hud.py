import pygame

import data.constants as c
from data import queries
from ui.bars import flag_renderer
from ui.information import tooltip
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts

RESOURCE_X = flag_renderer.FLAG_RECT.right + 10
TILE_HEIGHT = 28
TILE_GAP = 4
TILE_PAD = 6
ICON_SIZE = 20
ICON_GAP = 5
TILE_COLOR = (0, 0, 0)


def pp_gain_color(value):
    """Green for positive political power gain, red for negative, bright text for zero."""
    if value > 0:
        return c.COLOR_SUCCESS_GREEN
    if value < 0:
        return c.COLOR_DANGER_RED
    return c.UI_TEXT_BRIGHT


def political_power_tooltip_lines(map_screen, font):
    """Rendered tooltip lines for political power and its daily gain breakdown."""
    pp, pp_income = queries.get_political_power_hud_values(map_screen)
    rows = [
        (("Political Power: ", c.UI_TEXT_BRIGHT), (str(int(pp)), c.COLOR_RESOURCE_POLITICAL_POWER)),
        (("Gain: ", c.UI_TEXT_BRIGHT), (f"{pp_income['total']:+g}/d", pp_gain_color(pp_income["total"]))),
        (("Base: ", c.UI_TEXT_LIGHT), (f"{pp_income['base']:+g}", pp_gain_color(pp_income["base"]))),
    ]
    if pp_income["focus"]:
        rows.append((("National Focus: ", c.UI_TEXT_LIGHT),
                     (f"{pp_income['focus']:+g}", pp_gain_color(pp_income["focus"]))))
    if pp_income["modifiers"]:
        rows.append((("Modifiers: ", c.UI_TEXT_LIGHT),
                     (f"{pp_income['modifiers']:+g}", pp_gain_color(pp_income["modifiers"]))))
    return [tooltip.render_segments(font, segments) for segments in rows]


def _tiles(map_screen, font):
    pp, _pp_income = queries.get_political_power_hud_values(map_screen)
    manpower, income, industry = queries.get_resource_hud_values(map_screen)
    civilian = industry["civilian"]
    assigned, military = industry["assigned_military"], industry["military"]
    assigned_dockyards, dockyards = industry["assigned_dockyards"], industry["dockyards"]
    pp_value = queries.format_number(pp)

    manpower_value = queries.format_number(manpower)
    manpower_details = (f"Manpower: {manpower_value}",)
    if income is not None:
        manpower_details += (f"Gain: {queries.format_number(income)}/d",)

    entries = (
        ("Political Power", pp_value, c.COLOR_RESOURCE_POLITICAL_POWER, None),
        ("General Recruitment", manpower_value, c.COLOR_RESOURCE_MANPOWER, manpower_details),
        ("Civillian Factory", f"{civilian}", c.COLOR_RESOURCE_CIVILIAN,
         ("Civilian factories", f"{civilian} total")),
        ("Military Factory", f"{assigned} / {military}", c.COLOR_RESOURCE_MILITARY,
         ("Military factories", f"{assigned} assigned / {military} total")),
        ("Dockyard", f"{assigned_dockyards} / {dockyards}", c.COLOR_RESOURCE_MILITARY,
         ("Dockyards", f"{assigned_dockyards} assigned / {dockyards} total")),
    )
    x = RESOURCE_X
    for icon_name, value, color, details in entries:
        width = 2 * TILE_PAD + ICON_SIZE + ICON_GAP + font.size(value)[0]
        rect = pygame.Rect(x, (c.TOP_UI_HEIGHT - TILE_HEIGHT) // 2, width, TILE_HEIGHT)
        yield rect, icon_name, value, color, details
        x = rect.right + TILE_GAP


def draw_top_resources(map_screen, surface):
    if map_screen.hide_resource_hud:
        return
    font = fonts.get("normal")
    for rect, icon_name, value, color, _ in _tiles(map_screen, font):
        surface.fill(TILE_COLOR, rect)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, rect, 1)
        icon = symbol_loader.get_symbol(icon_name, 1, fit_size=(ICON_SIZE, ICON_SIZE))
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=(rect.x + TILE_PAD + ICON_SIZE // 2, rect.centery)))
        label = font.render(value, True, color)
        surface.blit(label, label.get_rect(midright=(rect.right - TILE_PAD, rect.centery)))


def draw_tooltip(map_screen, surface):
    x, y = position = pygame.mouse.get_pos()
    if (map_screen.hide_resource_hud or map_screen.session.selection_mode
            or x < RESOURCE_X or not 0 <= y < c.TOP_UI_HEIGHT):
        return
    for rect, icon_name, _, _, details in _tiles(map_screen, fonts.get("normal")):
        if rect.collidepoint(position):
            if icon_name == "Political Power":
                lines = political_power_tooltip_lines(map_screen, map_screen.small_font)
            else:
                lines = [map_screen.small_font.render(line, True, c.UI_TEXT_BRIGHT) for line in details]
            tooltip.draw_text_tooltip(surface, lines, position)
            return
