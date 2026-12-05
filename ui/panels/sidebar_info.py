"""The state panel in the lower-left corner of the map.

The selected state's name and owner flag sit at the top, then compact rows for
its victory points and cores, battles and queues. A footer shows the province
under the cursor while it is in the state, or else the clicked one.
"""
from collections import Counter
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
from ui.widgets.text_utils import fit_text
from map_logic.actions import production_actions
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
ADMIN_BUTTON_SIZE = (155, 28)
ADMIN_BUTTON_GAP = 6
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
    administration: dict
    footers: dict = field(default_factory=dict)


def unit_roster_row(profile, province, nation_data, is_combat):
    """Presentation numbers derived from the shared damage/defense rules."""
    damage = combat_rules.effective_damage_multiplier(profile, nation_data, province=province if is_combat else None)
    defense = combat_rules.defense_multiplier(profile, nation_data) if is_combat else 1
    return {
        "profile": profile,
        "attack": profile.get("attack", 0) * damage,
        "defense": profile.get("defense", 0) * defense,
        "speed": queries.unit_movement_speed(profile),
        "fort": queries.get_fort_defense_bonus(
            province, profile, nation_data, combat_active=is_combat),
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


def _row_text(blits, text, x, y, color=c.UI_TEXT_LIGHT, width=None):
    font = fonts.get("small")
    if width is not None:
        text = fit_text(text, font, width)
    image = font.render(text, True, color)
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
    administration = _administration_options(map_screen, province, provinces)

    state = province.get("state")
    height = (HEADER_H + (ROW_H if state else 0) + (ADMIN_BUTTON_SIZE[1] + 6 if administration else 0)
              + ROW_H * (min(MAX_BATTLES, len(battles)) + queue_rows) + 6 + FOOTER_H + PAD)
    rect = pygame.Rect(0, c.SCREEN_HEIGHT - height, dock.WIDTH, height)
    blits = _Blits()
    x, right = rect.x + PAD, rect.right - PAD

    # --- Header: state name, then the owner flag left of the close button ---
    owner_rect = None
    name_right = right - dock.CLOSE_SIZE[0] - 8
    if _is_nation(owner, nation_data):
        owner_rect = pygame.Rect(0, 0, *HEADER_FLAG_SIZE)
        owner_rect.midright = (name_right, rect.y + HEADER_H // 2)
        flag = flag_icons.flag_surface(owner, nation_data, HEADER_FLAG_SIZE).copy()
        pygame.draw.rect(flag, c.UI_TEXT_LIGHT, flag.get_rect(), 1)
        blits.blit(flag, owner_rect.topleft)
        name_right = owner_rect.left - 8
    font = fonts.get("heading2")
    title = state or queries.get_country_display_name(province.get("owner", "Unclaimed"), nation_data)
    name = font.render(fit_text(title, font, name_right - x), True, c.UI_TEXT_BRIGHT)
    blits.blit(name, (x, rect.y + (HEADER_H - name.get_height()) // 2))
    y = rect.y + HEADER_H

    # --- Victory points and cores ---
    if state:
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

    if administration:
        button_x = x
        for option in administration.values():
            option[0].topleft = (button_x, y + 3)
            button_x = option[0].right + ADMIN_BUTTON_GAP
        y += ADMIN_BUTTON_SIZE[1] + 6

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
    if queue_rows:
        column_w = (right - x) // 2
        for column, (items, icon) in enumerate(zip(queues, ("Hammer", "Training"))):
            column_x = x + column * column_w
            shown = items[:queue_rows]
            for index, item in enumerate(shown):
                if index == queue_rows - 1 and len(items) > queue_rows:
                    item = f"+{len(items) - queue_rows + 1}"
                row_y = y + index * ROW_H
                text_x = _row_icon(blits, icon, column_x, row_y)
                _row_text(blits, item, text_x, row_y, QUEUE_TEXT_COLOR, column_x + column_w - 4 - text_x)
        y += queue_rows * ROW_H

    presentation = _StatePanel(province, provinces, rect, blits, owner_rect, battle_rows, administration)
    map_screen._province_sidebar = presentation
    return presentation


def _administration_options(map_screen, anchor, provinces):
    owner = map_screen.session.player_country
    if owner == "Spectator":
        owner = anchor.get("owner")
    world = map_screen.world
    if not queries.is_playable(owner, world.nation_data) or not production_actions.production_permission(map_screen, owner):
        return {}

    owned = [tile for tile in provinces if tile.get("owner") == owner and not queries.is_water_province(tile)]
    candidates = (
        ("CORE", "Core Territory", "Cancel Coring", "purple", lambda tile: not queries.has_core(owner, tile)),
        ("REMOVE_CORE", "Remove Cores", "Cancel Core Removal", "red",
         lambda tile: any(core != owner for core in tile.get("cores", []))),
    )
    options = {}
    for order_type, label, cancel_label, color, applicable in candidates:
        targets = [(tile, index) for tile in owned for index, item in enumerate(tile.get("building_queue", []))
                   if item.get("order_type") == order_type]
        if targets:
            # Cancel from the end so removing a queue entry preserves earlier indices.
            targets.reverse()
            label, color, enabled = cancel_label, "red", True
            message = f"Cancel and refund {len(targets)} queued."
        else:
            if not queries.is_administrative_action_enabled(order_type, world.scenario_settings):
                continue
            eligible = [tile for tile in owned if applicable(tile)]
            if not eligible:
                continue
            costs = Counter()
            message = ""
            for tile in eligible:
                try:
                    order = production_actions.administrative_order(map_screen, owner, tile, order_type)
                except ValueError as error:
                    message = str(error)
                    continue
                costs.update(order["refund"])
                targets.append((tile, None))
            enabled = bool(targets) and queries.can_afford(world.nation_data[owner], costs)
            if targets:
                cost = queries.format_number(costs.get("cost_manpower", 0))
                message = f"{len(targets)}/{len(eligible)} eligible · {cost} manpower · {order['turns_remaining']} turns"
                if not enabled:
                    message = f"Requires {cost} manpower."
        options[order_type] = (pygame.Rect((0, 0), ADMIN_BUTTON_SIZE), label, color, enabled, message, targets)
    return options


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


def _footer(map_screen, presentation, province):
    """Terrain picture, then the terrain name over the owner's flag and name."""
    key = province["id"]
    if key not in presentation.footers:
        nation_data = map_screen.world.nation_data
        footer = pygame.Surface((presentation.rect.width - 2 * PAD, FOOTER_H), pygame.SRCALPHA)
        terrain = province.get("terrain", "Unknown")
        picture = _terrain_picture(terrain)
        footer.blit(picture, (0, 0))
        x = picture.get_width() + 8
        width = footer.get_width() - x
        font = fonts.get("small")
        footer.blit(font.render(fit_text(terrain.replace("_", " ").title(), font, width), True, c.UI_TEXT_BRIGHT),
                    (x, 2))
        owner = province.get("owner", "Unclaimed")
        y = FOOTER_H - ROW_H
        name_x = x
        if _is_nation(owner, nation_data):
            name_x = flag_icons.draw_flag_centered(footer, owner, nation_data, x, y, ROW_H) - 2
        name = fit_text(queries.get_country_display_name(owner, nation_data), font, footer.get_width() - name_x)
        image = font.render(name, True, c.UI_TEXT_LIGHT)
        footer.blit(image, (name_x, y + (ROW_H - image.get_height()) // 2))
        presentation.footers[key] = footer
    return presentation.footers[key]


def draw_sidebar_info(map_screen, surface, presentation):
    """Draw the state panel and the footer of the province under the cursor."""
    rect = presentation.rect
    dock.draw_frame(surface, rect)
    surface.blits(presentation.blits, doreturn=False)
    footer_top = rect.bottom - PAD - FOOTER_H
    pygame.draw.line(surface, c.UI_TEXT_MUTED, (rect.x + PAD, footer_top - 4), (rect.right - PAD, footer_top - 4))
    surface.blit(_footer(map_screen, presentation, footer_province(map_screen, presentation)),
                 (rect.x + PAD, footer_top))
