"""The state panel in the lower-left corner of the map, as HoI4 shows a state.

The state's name sits at the top. Under it, on the left: the owner's flag, the
other countries with cores on it, its population and its victory points; on the
right, its building slots as a fixed grid of GRID_COLUMNS x GRID_ROWS: built
factories, then projects under construction, then empty slots, then padlocks
for the rest. Battles follow in rows, then the units training to deploy there
with their progress, and a footer shows the province under the
cursor while it is in the state, or else the clicked one.
"""
from dataclasses import dataclass, field
from functools import lru_cache

import pygame
import data.constants as c
from data import queries
from ui.bars import ui_bars
from ui.information import tooltip
from ui.panels import dock
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.widgets.text_utils import render_wrapped_lines
from map_logic.system32 import combat_rules

TERRAINS_DIR = "assets/terrains"

# ==========================================
# LAYOUT
# ==========================================

PAD = dock.PAD
HEADER_H = 40
OWNER_FLAG_SIZE = (48, 32)
ROW_H = 22
ICON_H = 16
MAX_BATTLES = 3
MAX_TRAINING = 5
TRAINING_BAR_W = 90
FOOTER_H = 44
FOOTER_PICTURE_SIZE = (FOOTER_H * 3, FOOTER_H)
BATTLE_COLOR = (255, 90, 80)

# The left column: owner, claims, population and victory points.
INFO_WIDTH = 112
LABEL_COLOR = c.UI_TEXT_MUTED
# The building slot grid, always GRID_COLUMNS x GRID_ROWS like HoI4's; slots past
# the state's limit are locked.
GRID_COLUMNS = 5
GRID_ROWS = 5
GRID_GAP = 4
SLOT_ICON = 26
SLOT_BG = (30, 33, 36)
SLOT_BORDER = (90, 94, 98)
LOCKED_BG = (22, 24, 26)
LOCK_COLOR = (110, 112, 116)
PROGRESS_COLOR = (230, 180, 60)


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
    # [(rect, [line, ...])]: the hover text of each built or queued slot.
    slot_tooltips: list = field(default_factory=list)
    footers: dict = field(default_factory=dict)


def unit_roster_row(profile, province, nation_data, is_combat, *, assault=False):
    """Presentation numbers derived from the shared damage/defense rules."""
    damage = combat_rules.effective_damage_multiplier(profile, nation_data, province=province if is_combat else None,
                                                      assault=assault)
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


def _training(map_screen, provinces):
    """(unit type, progress 0-1) for every unit training to deploy in the selection,
    most advanced first, where the deployment site is visible."""
    sites = {tile["id"] for tile in provinces if queries.is_province_visible(map_screen, tile["id"])}
    library = queries.get_unit_library(map_screen)
    found = []
    for country in map_screen.world.nation_data.values():
        for item in country.get("deployments", ()) if isinstance(country, dict) else ():
            if item["province"] in sites:
                days = max(1, library.get(item["unit"], {}).get("training_days", 1))
                found.append((item["unit"], min(1.0, item["training"] / days)))
    return sorted(found, key=lambda entry: -entry[1])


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


def _slot_icon(building):
    # The civilian factory's image file is spelled "Civillian".
    name = "Civillian Factory" if building == c.CIVILIAN_FACTORY else building
    return symbol_loader.get_symbol(name, 1, fit_size=(SLOT_ICON, SLOT_ICON))


@lru_cache(maxsize=4)
def _padlock(size):
    """A padlock drawn in LOCK_COLOR: a shackle over a body."""
    lock = pygame.Surface((size, size), pygame.SRCALPHA)
    body = pygame.Rect(0, 0, size * 3 // 5, size * 2 // 5)
    body.midbottom = (size // 2, size * 4 // 5)
    shackle = pygame.Rect(0, 0, body.width * 2 // 3, body.height * 3 // 2)
    shackle.midbottom = (size // 2, body.top + shackle.height // 2)
    pygame.draw.arc(lock, LOCK_COLOR, shackle, 0, 3.1416, max(2, size // 12))
    pygame.draw.rect(lock, LOCK_COLOR, body, border_radius=2)
    return lock


def _slots(map_screen, city):
    """The state's slot contents in grid order: ("built", building) for each factory,
    ("queued", building, progress) for each project its owner is building there (while
    it is visible), then None for each empty slot; the grid locks the rest."""
    buildings = city.get("buildings", ())
    contents = [("built", name) for kind in c.FACTORY_BUILDINGS for name in buildings if name == kind]
    if queries.is_province_visible(map_screen, city["id"]):
        queue = map_screen.world.nation_data.get(city.get("owner"), {}).get("construction", ())
        for project in queue:
            if project["province"] == city["id"] and project["building"] in c.FACTORY_BUILDINGS:
                cost = queries.get_building_cost(project["building"], map_screen)
                contents.append(("queued", project["building"], min(1.0, project["progress"] / cost) if cost else 1.0))
    total = queries.get_building_slots(map_screen, city)
    return contents + [None] * max(0, total - len(contents)), total


def _grid(blits, tooltips, slots, x, y, width):
    """The slot grid from (x, y) across width; returns its bottom."""
    size = (width - (GRID_COLUMNS - 1) * GRID_GAP) // GRID_COLUMNS
    for index in range(GRID_COLUMNS * GRID_ROWS):
        row, column = divmod(index, GRID_COLUMNS)
        cell = pygame.Rect(x + column * (size + GRID_GAP), y + row * (size + GRID_GAP), size, size)
        image = pygame.Surface(cell.size, pygame.SRCALPHA)
        content = slots[index] if index < len(slots) else "locked"
        image.fill(LOCKED_BG if content == "locked" else SLOT_BG)
        pygame.draw.rect(image, SLOT_BORDER, image.get_rect(), 1)
        if content == "locked":
            lock = _padlock(size)
            image.blit(lock, lock.get_rect(center=image.get_rect().center))
        elif content is not None:
            icon = _slot_icon(content[1])
            if icon is not None:
                image.blit(icon, icon.get_rect(center=image.get_rect().center))
            name = content[1]
            if content[0] == "queued":
                clock = _icon("Clock")
                if clock is not None:
                    image.blit(clock, (size - clock.get_width() - 2, 2))
                bar = pygame.Rect(2, size - 6, size - 4, 4)
                pygame.draw.rect(image, LOCKED_BG, bar)
                pygame.draw.rect(image, PROGRESS_COLOR, (bar.x, bar.y, round(bar.width * content[2]), bar.height))
                name = f"{name} {content[2]:.0%}"
            tooltips.append((cell, [name]))
        blits.blit(image, cell.topleft)
    return y + GRID_ROWS * (size + GRID_GAP) - GRID_GAP


def _info_column(map_screen, blits, owner, provinces, city, x, y):
    """Owner, claims, population and victory points from (x, y); returns (bottom, owner flag rect)."""
    nation_data = map_screen.world.nation_data
    small = fonts.get("small")
    owner_rect = None
    if _is_nation(owner, nation_data):
        blits.blit(small.render("Owner", True, LABEL_COLOR), (x, y))
        y += small.get_height() + 2
        owner_rect = pygame.Rect(x, y, *OWNER_FLAG_SIZE)
        flag = flag_icons.flag_surface(owner, nation_data, OWNER_FLAG_SIZE).copy()
        pygame.draw.rect(flag, c.UI_TEXT_LIGHT, flag.get_rect(), 1)
        blits.blit(flag, owner_rect.topleft)
        y = owner_rect.bottom + 6
    # Other countries with cores on the state, a row of flags at a time.
    claims = [core for core in dict.fromkeys(core for tile in provinces for core in tile.get("cores", []))
              if core != owner and _is_nation(core, nation_data)]
    blits.blit(small.render("Claims", True, LABEL_COLOR), (x, y))
    y += small.get_height() + 2
    flag_w, flag_h = flag_icons.ROW_FLAG_SIZE
    if not claims:
        blits.blit(small.render("-", True, LABEL_COLOR), (x, y))
        y += small.get_height()
    for index, core in enumerate(claims):
        column = index % max(1, INFO_WIDTH // (flag_w + 4))
        if index and column == 0:
            y += flag_h + 4
        flag_icons.draw_flag(blits, core, nation_data, x + column * (flag_w + 4), y)
    y += (flag_h if claims else 0) + 8
    for icon, value in (("Infantry", queries.format_number(city.get("population", 0))),
                        ("Star", str(queries.get_victory_points(city)))):
        row_x = _row_icon(blits, icon, x, y)
        _row_text(blits, value, row_x, y)
        y += ROW_H
    return y, owner_rect


def prepare_province_sidebar(map_screen, province):
    """Lay out the state panel for the clicked province."""
    nation_data = map_screen.world.nation_data
    provinces = dock.selection_provinces(map_screen, province)
    owner = dock.owner(map_screen, province)
    battles = _battles(map_screen, provinces)
    state = province.get("state")
    city = queries.get_state_city(map_screen, state) if state and not queries.is_water_province(province) else None

    x, right = PAD, dock.WIDTH - PAD
    name_right = right - dock.CLOSE_SIZE[0] - 8
    title = state or queries.get_country_display_name(province.get("owner", "Unclaimed"), nation_data)
    name_block = render_wrapped_lines(title, fonts.get("heading2"), name_right - x, c.UI_TEXT_BRIGHT)
    header_h = max(HEADER_H, name_block.get_height() + 12)
    footer_h = max(_footer_height(map_screen, tile) for tile in provinces)

    # Laid out from 0 down, then moved up so the panel sits on the screen's bottom edge.
    blits, tooltips = _Blits(), []
    blits.blit(name_block, name_block.get_rect(midleft=(x, header_h // 2)))
    y = header_h
    owner_rect = None
    if city is not None:
        # Owner, claims, population and points on the left; the slot grid on the right.
        info_bottom, owner_rect = _info_column(map_screen, blits, owner, provinces, city, x, y)
        grid_x = x + INFO_WIDTH + 8
        slots, total = _slots(map_screen, city)
        used = sum(content is not None for content in slots[:total])
        count = fonts.get("small").render(f"{used}/{total}", True, c.UI_TEXT_LIGHT)
        blits.blit(count, (grid_x, y))
        grid_bottom = _grid(blits, tooltips, slots, grid_x, y + count.get_height() + 4, right - grid_x)
        y = max(info_bottom, grid_bottom) + 8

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

    # --- Units in training here: [clock] name, then its progress bar ---
    training = _training(map_screen, provinces)
    for index, (unit_type, progress) in enumerate(training[:MAX_TRAINING]):
        row_x = _row_icon(blits, "Clock", x, y)
        bar_x = right - TRAINING_BAR_W
        name = render_wrapped_lines(unit_type, fonts.get("small"), bar_x - 8 - row_x, c.UI_TEXT_LIGHT)
        row_h = max(ROW_H, name.get_height())
        blits.blit(name, (row_x, y + (row_h - name.get_height()) // 2))
        bar = pygame.Surface((TRAINING_BAR_W, 6))
        bar.fill(LOCKED_BG)
        pygame.draw.rect(bar, PROGRESS_COLOR, (0, 0, round(TRAINING_BAR_W * progress), 6))
        pygame.draw.rect(bar, SLOT_BORDER, bar.get_rect(), 1)
        blits.blit(bar, (bar_x, y + (row_h - 6) // 2))
        y += row_h
        if index == MAX_TRAINING - 1 and len(training) > MAX_TRAINING:
            _row_text(blits, f"+{len(training) - MAX_TRAINING}", x, y, c.UI_TEXT_MUTED)
            y += ROW_H

    height = y + 6 + footer_h + PAD
    top = c.SCREEN_HEIGHT - height
    rect = pygame.Rect(0, top, dock.WIDTH, height)
    blits = _Blits((image, (pos[0], pos[1] + top)) for image, pos in blits)
    battle_rows = [(row.move(0, top), tile) for row, tile in battle_rows]
    tooltips = [(cell.move(0, top), lines) for cell, lines in tooltips]
    if owner_rect is not None:
        owner_rect = owner_rect.move(0, top)

    presentation = _StatePanel(province, provinces, rect, blits, owner_rect, battle_rows, footer_h, tooltips)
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
    if pygame.mouse.get_focused():
        position = pygame.mouse.get_pos()
        lines = next((lines for cell, lines in presentation.slot_tooltips if cell.collidepoint(position)), None)
        if lines:
            font = fonts.get("small")
            tooltip.draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_BRIGHT) for line in lines], position)
