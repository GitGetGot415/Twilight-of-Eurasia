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


def _tiles(map_screen, font):
    pp, pp_income = queries.get_political_power_hud_values(map_screen)
    manpower, income, industry = queries.get_resource_hud_values(map_screen)
    available, civilian = industry["available_civilian"], industry["civilian"]
    assigned, military = industry["assigned_military"], industry["military"]
    pp_value = queries.format_number(pp)
    pp_details = [
        f"Political Power: {int(pp)}",
        f"Daily gain: {pp_income['total']:+g}",
        f"Base: {pp_income['base']:+g}",
    ]
    if pp_income["focus"]:
        pp_details.append(f"National Focus: {pp_income['focus']:+g}")
    if pp_income["modifiers"]:
        pp_details.append(f"Modifiers: {pp_income['modifiers']:+g}")

    manpower_value = queries.format_number(manpower)
    manpower_details = (f"Manpower: {manpower_value}",)
    if income is not None:
        manpower_details += (f"Daily gain: {queries.format_number(income)}",)

    entries = (
        ("Political Power", pp_value, c.COLOR_RESOURCE_POLITICAL_POWER, tuple(pp_details)),
        ("General Recruitment", manpower_value, c.COLOR_RESOURCE_MANPOWER, manpower_details),
        ("Civillian Factory", f"{available} / {civilian}", c.COLOR_RESOURCE_CIVILIAN,
         ("Civilian factories", f"{available} available / {civilian} total")),
        ("Military Factory", f"{assigned} / {military}", c.COLOR_RESOURCE_MILITARY,
         ("Military factories", f"{assigned} assigned / {military} total")),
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
    font = fonts.get("resource_hud")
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
    for rect, _, _, _, details in _tiles(map_screen, fonts.get("resource_hud")):
        if rect.collidepoint(position):
            lines = [map_screen.small_font.render(line, True, c.UI_TEXT_BRIGHT) for line in details]
            tooltip.draw_text_tooltip(surface, lines, position)
            return
