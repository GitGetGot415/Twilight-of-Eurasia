"""The state panel in the lower-left corner of the map.

The selected state's name and owner flag sit at the top, then compact rows for
its victory points and cores, battles and queues. A footer shows the province
under the cursor while it is in the state, or else the clicked one.
"""
from dataclasses import dataclass, field
from functools import lru_cache

import pygame
import data.constants as c
from data import queries
from ui.bars import ui_bars
from ui.panels import dock
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.widgets.text_utils import render_wrapped_lines
from map_logic.system32 import combat_rules
from screens.game import recruit_ui

TERRAINS_DIR = "assets/terrains"

# ==========================================
# LAYOUT
# ==========================================

PAD = dock.PAD
HEADER_H = 40
HEADER_FLAG_SIZE = (36, 24)
ROW_H = 22
ICON_H = 16
MAX_BATTLES = 3
MAX_QUEUE_ROWS = 3
FOOTER_H = 44
FOOTER_PICTURE_SIZE = (FOOTER_H * 3, FOOTER_H)
QUEUE_TEXT_COLOR = (255, 200, 50)
BATTLE_COLOR = (255, 90, 80)


class _Blits(list):
    """Store prepared images and positions for the next frame."""

    def blit(self, source, position):
        self.append((source, position))


@dataclass
class _StatePanel:
    province: dict
    provinces: list
    rect: pygame.Rect
    blits: list
    owner_rect: pygame.Rect | None
    battles: list
    footer_h: int
    footers: dict = field(default_factory=dict)


def unit_roster_row(profile, province, nation_data, is_combat):
    """Presentation numbers derived from the shared damage/defense rules."""
    damage = combat_rules.effective_damage_multiplier(profile, nation_data, province=province if is_combat else None)
    defense = combat_rules.defense_multiplier(profile, nation_data)
    return {
        "profile": profile,
        "attack": profile.get("attack", 0) * damage,
        "defense": profile.get("defense", 0) * defense,
        "speed": queries.unit_movement_speed(profile),
    }


@lru_cache(maxsize=32)
def _icon(name):
    """A symbol at row height, keeping its shape."""
    image = symbol_loader.SYMBOLS.get(name)
    if image is None:
        return None
    width = max(1, round(image.get_width() * ICON_H / image.get_height()))
    return pygame.transform.smoothscale(image, (width, ICON_H))


@lru_cache(maxsize=32)
def _terrain_picture(terrain):
    original = ui_bars.get_ui_image(f"{terrain.title()}.png", directory=TERRAINS_DIR)
    picture = pygame.transform.smoothscale(original, FOOTER_PICTURE_SIZE)
    pygame.draw.rect(picture, (100, 100, 100), picture.get_rect(), 1)
    return picture


def _battles(map_screen, provinces):
    """(province, battle) for every visible fight in the selection."""
    found = []
    for tile in provinces:
        if tile["id"] in map_screen.extreme_hidden_provinces or not queries.is_province_visible(map_screen, tile["id"]):
            continue
        battle = combat_rules.battle_at(map_screen, tile)
        if battle is not None:
            found.append((tile, battle))
    return found


def _is_nation(nation, nation_data):
    return nation in nation_data and nation not in c.UNPLAYABLE_NATIONS


def _row_icon(blits, name, x, y):
    icon = _icon(name)
    if icon is None:
        return x
    blits.blit(icon, (x, y + (ROW_H - ICON_H) // 2))
    return x + icon.get_width() + 6


def _row_text(blits, text, x, y, color=c.UI_TEXT_LIGHT):
    image = fonts.get("small").render(text, True, color)
    blits.blit(image, (x, y + (ROW_H - image.get_height()) // 2))
    return x + image.get_width()


def _row_flag(blits, nation, nation_data, x, y):
    return flag_icons.draw_flag_centered(blits, nation, nation_data, x, y, ROW_H) - 2


def prepare_province_sidebar(map_screen, province):
    """Lay out the state panel for the clicked province."""
    nation_data = map_screen.world.nation_data
    provinces = dock.selection_provinces(map_screen, province)
    owner = dock.owner(map_screen, province)
    battles = _battles(map_screen, provinces)
    queues = recruit_ui.selection_queues(provinces, map_screen)
    queue_rows = min(MAX_QUEUE_ROWS, max(map(len, queues))) if queues else 0

    state = province.get("state")
    show_land_details = state and not queries.is_water_province(province)
    x, right = PAD, dock.WIDTH - PAD
    has_flag = _is_nation(owner, nation_data)
    name_right = right - dock.CLOSE_SIZE[0] - 8 - (HEADER_FLAG_SIZE[0] + 8 if has_flag else 0)
    title = state or queries.get_country_display_name(province.get("owner", "Unclaimed"), nation_data)
    name_block = render_wrapped_lines(title, fonts.get("heading2"), name_right - x, c.UI_TEXT_BRIGHT)
    header_h = max(HEADER_H, name_block.get_height() + 12)
    # Each queue row is as tall as the taller of its two wrapped items.
    column_w = (right - x) // 2
    queue_blocks = []
    # No queues when fog hides the whole selection.
    for items in queues or ():
        shown = []
        for index, item in enumerate(items[:queue_rows]):
            if index == queue_rows - 1 and len(items) > queue_rows:
                item = f"+{len(items) - queue_rows + 1}"
            shown.append(render_wrapped_lines(item, fonts.get("small"), column_w - 4 - ICON_H - 6, QUEUE_TEXT_COLOR))
        queue_blocks.append(shown)
    queue_heights = [max([ROW_H] + [blocks[index].get_height() + 6 for blocks in queue_blocks
                                    if index < len(blocks)]) for index in range(queue_rows)]
    footer_h = max(_footer_height(map_screen, tile) for tile in provinces)

    height = (header_h + (ROW_H if show_land_details else 0)
              + ROW_H * min(MAX_BATTLES, len(battles)) + sum(queue_heights) + 6 + footer_h + PAD)
    rect = pygame.Rect(0, c.SCREEN_HEIGHT - height, dock.WIDTH, height)
    blits = _Blits()

    # --- Header: state name, then the owner flag left of the close button ---
    owner_rect = None
    if has_flag:
        owner_rect = pygame.Rect(0, 0, *HEADER_FLAG_SIZE)
        owner_rect.midright = (right - dock.CLOSE_SIZE[0] - 8, rect.y + header_h // 2)
        flag = flag_icons.flag_surface(owner, nation_data, HEADER_FLAG_SIZE).copy()
        pygame.draw.rect(flag, c.UI_TEXT_LIGHT, flag.get_rect(), 1)
        blits.blit(flag, owner_rect.topleft)
    blits.blit(name_block, name_block.get_rect(midleft=(x, rect.y + header_h // 2)))
    y = rect.y + header_h

    # --- Victory points and cores ---
    if show_land_details:
        city = queries.get_state_city(map_screen, state)
        row_x = _row_icon(blits, "Star", x, y)
        row_x = _row_text(blits, str(queries.get_victory_points(city) if city else 0), row_x, y) + 16
        row_x = _row_icon(blits, "Flag", row_x, y)
        cores = dict.fromkeys(core for tile in provinces for core in tile.get("cores", []))
        if not cores:
            _row_text(blits, "-", row_x, y, c.UI_TEXT_MUTED)
        for core in cores:
            if row_x + flag_icons.ROW_FLAG_SIZE[0] > right:
                break
            row_x = _row_flag(blits, core, nation_data, row_x, y)
        y += ROW_H

    # --- Battles: [flags] 5 v 3 [flags], one per row ---
    battle_rows = []
    for index, (tile, battle) in enumerate(battles[:MAX_BATTLES]):
        row_x = _row_icon(blits, c.ICON_ATTACK, x, y)
        attackers, defenders = battle.sides
        for nation in attackers.nations:
            row_x = _row_flag(blits, nation, nation_data, row_x, y)
        counts = f" {len(attackers.front) + len(attackers.reserve)} v {len(defenders.front) + len(defenders.reserve)} "
        row_x = _row_text(blits, counts, row_x, y, BATTLE_COLOR)
        for nation in defenders.nations:
            row_x = _row_flag(blits, nation, nation_data, row_x, y)
        if index == MAX_BATTLES - 1 and len(battles) > MAX_BATTLES:
            _row_text(blits, f"+{len(battles) - MAX_BATTLES}", row_x + 6, y, c.UI_TEXT_MUTED)
        battle_rows.append((pygame.Rect(x, y, right - x, ROW_H), tile))
        y += ROW_H

    # --- Queues: projects on the left, training on the right ---
    for column, (blocks, icon) in enumerate(zip(queue_blocks, ("Hammer", "Training"))):
        column_x = x + column * column_w
        row_y = y
        for index, block in enumerate(blocks):
            text_x = _row_icon(blits, icon, column_x, row_y)
            blits.blit(block, (text_x, row_y + 3))
            row_y += queue_heights[index]
    y += sum(queue_heights)

    presentation = _StatePanel(province, provinces, rect, blits, owner_rect, battle_rows, footer_h)
    map_screen._province_sidebar = presentation
    return presentation


def selected_sidebar(map_screen):
    province = dock.selection_province(map_screen)
    if province is None:
        return None
    presentation = map_screen._province_sidebar
    if presentation is None or presentation.province is not province:
        # A tool may assign the selection directly before drawing its first frame.
        presentation = prepare_province_sidebar(map_screen, province)
    return presentation


def footer_province(map_screen, presentation):
    """The hovered province while it is in the selection, else the clicked one."""
    hovered = map_screen.hovered_province
    if hovered is not None and any(hovered is tile for tile in presentation.provinces):
        return hovered
    return presentation.province


def _footer_parts(map_screen, province):
    """The footer's terrain name and owner name, wrapped to the room beside the picture and flag:
    (terrain block, owner or None, name block, x of the text, x of the name)."""
    nation_data = map_screen.world.nation_data
    font = fonts.get("small")
    width = dock.WIDTH - 2 * PAD
    x = FOOTER_PICTURE_SIZE[0] + 8
    terrain = render_wrapped_lines(province.get("terrain", "Unknown").replace("_", " ").title(), font, width - x,
                                   c.UI_TEXT_BRIGHT)
    owner = province.get("owner", "Unclaimed")
    owner = owner if _is_nation(owner, nation_data) else None
    name_x = x + (flag_icons.ROW_FLAG_SIZE[0] + 4 if owner else 0)
    name = render_wrapped_lines(queries.get_country_display_name(province.get("owner", "Unclaimed"), nation_data),
                                font, width - name_x, c.UI_TEXT_LIGHT)
    return terrain, owner, name, x, name_x


def _footer_height(map_screen, province):
    terrain, _owner, name, _x, _name_x = _footer_parts(map_screen, province)
    return max(FOOTER_H, terrain.get_height() + 4 + max(ROW_H, name.get_height() + 4))


def _footer(map_screen, presentation, province):
    """Terrain picture, then the terrain name over the owner's flag and name."""
    key = province["id"]
    if key not in presentation.footers:
        nation_data = map_screen.world.nation_data
        footer = pygame.Surface((presentation.rect.width - 2 * PAD, presentation.footer_h), pygame.SRCALPHA)
        footer.blit(_terrain_picture(province.get("terrain", "Unknown")), (0, 0))
        terrain, owner, name, x, name_x = _footer_parts(map_screen, province)
        footer.blit(terrain, (x, 2))
        y = terrain.get_height() + 4
        if owner:
            flag_icons.draw_flag_centered(footer, owner, nation_data, x, y, ROW_H)
        footer.blit(name, (name_x, y + (ROW_H - fonts.get("small").get_height()) // 2))
        presentation.footers[key] = footer
    return presentation.footers[key]


def draw_sidebar_info(map_screen, surface, presentation):
    """Draw the state panel and the footer of the province under the cursor."""
    rect = presentation.rect
    dock.draw_frame(surface, rect)
    surface.blits(presentation.blits, doreturn=False)
    footer_top = rect.bottom - PAD - presentation.footer_h
    pygame.draw.line(surface, c.UI_TEXT_MUTED, (rect.x + PAD, footer_top - 4), (rect.right - PAD, footer_top - 4))
    surface.blit(_footer(map_screen, presentation, footer_province(map_screen, presentation)),
                 (rect.x + PAD, footer_top))
