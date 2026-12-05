import pygame
import data.constants as c
from ui.navigation.screen import DockedPanelScreen
from ui.bars import ui_bars
from screens.game.industry_panel import CountryIndustryPanel
from ui.background_styles import PRODUCTION_PANEL_STYLES
from ui.widgets import ui_elements
from ui.widgets.text_utils import fit_text
from ui.widgets.ui_elements import (
    Button,
    draw_cost_string,
    draw_combat_stats,
    draw_time_stat,
    draw_stat_separator,
)
from ui import sound_effects
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from data import queries
from ui.dialogs import pickers
from map_logic.actions import production_actions
from ui.dialogs.checkbox_list_screen import CheckboxItem, SectionHeader


# ==========================================
# LAYOUT
# ==========================================


# The factory summary and Add Line control stay above the scrolling list.
DOCK_WIDTH = 456
HEADER_Y = DockedPanelScreen.CONTENT_TOP
HEADER_HEIGHT = 36
CATALOG_BUTTON_X = DOCK_WIDTH - 130
COUNTRY_BUTTON_X = CATALOG_BUTTON_X - 148

# Scrolling list of buttons + their stat bars
LIST_X = 18
LIST_RIGHT_PAD = 16
ROW_GAP = 10
SECTION_SPACING = 60

UNIT_BUTTON_WIDTH = 120
BAR_OFFSET_X = UNIT_BUTTON_WIDTH + 8
BAR_WIDTH = DOCK_WIDTH - LIST_X - BAR_OFFSET_X - LIST_RIGHT_PAD
BAR_HEIGHT = 48
BAR_TEXT_PAD_X = 8
STAT_ROW_GAP = 4
COMPACT_HEIGHT = 30
ARTILLERY_TOGGLE_WIDTH = 38

# Production line cards: a header strip (priority, name, efficiency, factories)
# over a body of unit art and the factory grid. Clicking a slot of the grid
# sets the line to that many factories.
CARD_WIDTH = DOCK_WIDTH - 2 * LIST_X
CARD_HEADER_HEIGHT = 30
CARD_BUTTON_SIZE = (24, 22)
CARD_BUTTON_Y = (CARD_HEADER_HEIGHT - CARD_BUTTON_SIZE[1]) // 2
CARD_PAD = 6
MOVE_UP_X = 26
MOVE_DOWN_X = MOVE_UP_X + CARD_BUTTON_SIZE[0] + 2
NAME_X = MOVE_DOWN_X + CARD_BUTTON_SIZE[0] + 8
# Header controls, measured back from the card's right edge.
REMOVE_X = CARD_WIDTH - CARD_PAD - CARD_BUTTON_SIZE[0]
PLUS_X = REMOVE_X - 8 - CARD_BUTTON_SIZE[0]
COUNT_WIDTH = 48
MINUS_X = PLUS_X - COUNT_WIDTH - CARD_BUTTON_SIZE[0]
EFFICIENCY_WIDTH = 64
EFFICIENCY_HEIGHT = 16
EFFICIENCY_X = MINUS_X - 8 - EFFICIENCY_WIDTH
# Body columns: art, then the factory grid of square slots.
GRID_COLUMNS = 5
GRID_ROWS = -(-c.LINE_MAX_FACTORIES // GRID_COLUMNS)
GRID_CELL = 30
GRID_GAP = 4
GRID_WIDTH = GRID_COLUMNS * GRID_CELL + (GRID_COLUMNS - 1) * GRID_GAP
GRID_X = CARD_WIDTH - CARD_PAD - GRID_WIDTH
GRID_ICON_SIZE = 22
CARD_BODY_HEIGHT = 2 * CARD_PAD + GRID_ROWS * GRID_CELL + (GRID_ROWS - 1) * GRID_GAP
CARD_HEIGHT = CARD_HEADER_HEIGHT + CARD_BODY_HEIGHT
ART_WIDTH = GRID_X - CARD_PAD
ART_BOX = (ART_WIDTH - 2 * CARD_PAD, CARD_BODY_HEIGHT - 24)
NEXT_BAR_HEIGHT = 4
SUMMARY_ICON_SIZE = 24

CARD_HEADER_COLOR = (34, 34, 34)
CARD_BODY_COLOR = (48, 48, 48)
ART_COLOR = (26, 30, 26)
CELL_COLOR = (22, 22, 22)
CELL_FILLED_COLOR = (70, 52, 44)
CELL_BORDER_COLOR = (90, 90, 90)
CELL_HOVER_COLOR = (255, 255, 255)
EFFICIENCY_COLOR = (200, 150, 60)
NEXT_BAR_COLOR = (80, 160, 80)

VEHICLE_INFANTRY_SECTIONS = (
    ("motorized", "MOTORIZED INFANTRY", "Motorized Infantry Type"),
    ("mechanized", "MECHANIZED INFANTRY", "Mechanized Infantry Type"),
    ("ifv", "INFANTRY FIGHTING VEHICLES", "Infantry Fighting Vehicle Type"),
)

# Colored section panels drawn behind each group of rows
PANEL_X = 10
PANEL_WIDTH = DOCK_WIDTH - 20
PANEL_PAD_TOP = 15
PANEL_LABEL_X = 20
PANEL_LABEL_OFFSET_Y = -45

# Clip list rows to the space below the fixed factory summary.
SCROLL_BOTTOM_PAD = 8
CLICK_GUARD_TOP = HEADER_Y + HEADER_HEIGHT + 8
CLICK_GUARD_BOTTOM = c.SCREEN_HEIGHT - 10
LIST_START_Y = CLICK_GUARD_TOP - PANEL_LABEL_OFFSET_Y + PANEL_PAD_TOP

# Scroll feel
SCROLL_WHEEL_STEP = 50
SCROLL_LERP = 0.15

# --- Section panels: (attr prefix, label, border, text color, background style) ---
# Each entry paints one colored block behind its rows. Adding a section means
# adding a row here plus the matching self.<prefix>_start_y / _end_y markers.
SECTION_PANELS = [
    ("lines",    "PRODUCTION LINES",   (200, 100, 30),  (255, 150, 50),  "other"),
    ("infantry", "INFANTRY",           (50, 150, 50),   c.COLOR_SUCCESS_GREEN, "infantry"),
    *((prefix, label, (50, 150, 50), c.COLOR_SUCCESS_GREEN, "infantry")
      for prefix, label, _family in VEHICLE_INFANTRY_SECTIONS),
    ("tank",     "TANKS",              (40, 120, 40),   (80, 200, 80),   "tank"),
    ("navy",     "NAVAL FORCES",       (50, 50, 150),   (100, 150, 255), "navy"),
    ("custom",   "CUSTOM",             (200, 180, 50),  (255, 220, 100), "custom"),
]

BAR_BORDER_COLOR = (100, 100, 100)
BAR_YIELD_COLOR = (150, 255, 150)
BAR_STAT_COLOR = (200, 200, 200)

_ARROWS = {}


def _arrow(up):
    """A small triangle for the move up/down buttons."""
    if up not in _ARROWS:
        image = pygame.Surface((11, 6), pygame.SRCALPHA)
        points = ((0, 5), (5, 0), (10, 5)) if up else ((0, 0), (5, 5), (10, 0))
        pygame.draw.polygon(image, c.UI_TEXT_BRIGHT, points)
        _ARROWS[up] = image
    return _ARROWS[up]


def _cell_rect(card_rect, slot):
    """Screen rect of a factory slot (from 0) on a card at card_rect."""
    column, row = slot % GRID_COLUMNS, slot // GRID_COLUMNS
    return pygame.Rect(card_rect.x + GRID_X + column * (GRID_CELL + GRID_GAP),
                       card_rect.y + CARD_HEADER_HEIGHT + CARD_PAD + row * (GRID_CELL + GRID_GAP),
                       GRID_CELL, GRID_CELL)


def _unit_art(unit):
    """The unit's art at the largest whole scale that fits ART_BOX, so its
    pixels stay even; art larger than the box is shrunk to fit."""
    size = symbol_loader.get_native_size(unit)
    if size is None:
        return None
    scale = min(ART_BOX[0] / size[0], ART_BOX[1] / size[1])
    if scale >= 1:
        scale = int(scale)
    return symbol_loader.get_symbol(unit, 1, fit_size=(size[0] * scale, size[1] * scale))


class Production_Screen(CountryIndustryPanel):
    STATE = "PRODUCTION"
    MENU_BUTTON = "btn_gp_production"
    PANEL_WIDTH = DOCK_WIDTH
    PANEL_TITLE = "Production"

    def __init__(self):
        super().__init__()
        self.active_bars = []
        self.scroll_y = 0

    def reset_panel(self):
        super().reset_panel()
        self.unit_library = queries.get_unit_library(self.map_screen)
        self.infantry_groups, self.tank_groups, self.navy_groups = queries.get_ordered_unit_groups(
            self.unit_library, context=self.map_screen)
        self.refresh_factory_capacity()
        self.show_catalog = False
        self.scroll_y = 0

        self.heavy_artillery = False
        self.custom_heavy_artillery = set()

    def refresh_factory_capacity(self):
        self.military_factories = (queries.get_country_industry(self.map_screen, self.country_id)["military"]
                                   if self.country_id else 0)

    def refresh_live_contents(self):
        self.refresh_factory_capacity()
        self.refresh_ui()

    def toggle_catalog(self):
        self.show_catalog = not self.show_catalog
        self.scroll_y = self.scroll.value = 0
        self.refresh_ui()

    def enforce_scroll_bounds(self):
        self.scroll.value = max(self.scroll.limit, min(self.scroll.value, 0))
        self.scroll_y = max(self.scroll.limit, min(self.scroll_y, 0))

    def update(self):
        super().update()
        self.enforce_scroll_bounds()
        if abs(self.scroll_y - self.scroll.value) > 0.5:
            self.scroll_y += (self.scroll.value - self.scroll_y) * SCROLL_LERP

        # Keep scrollable buttons in sync with the clipped list.
        for el in self.elements:
            if getattr(el, 'is_scrollable', False):
                el.rect.y = el.base_y + int(self.scroll_y)

    def _add_scroll_button(self, x_pos, y_offset, color, text, callback, *, size, font_preset="button_small",
                           image=None):
        """Register a button that moves with the production list."""
        btn = Button(x_pos, y_offset + int(self.scroll_y), size, color, text, callback, image=image,
                     font_preset=font_preset)
        btn.base_y = y_offset
        btn.is_scrollable = True
        btn.click_guard = lambda: self.scroll.content_rect.collidepoint(pygame.mouse.get_pos())
        self.elements.append(btn)
        return btn

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        if self.spectating:
            self.elements.append(self.country_button(COUNTRY_BUTTON_X, HEADER_Y))
        if self.country_id:
            label = "Back to Lines" if self.show_catalog else "Add Line"
            catalog = Button(CATALOG_BUTTON_X, HEADER_Y, (114, 30), "blue", label,
                             self.toggle_catalog, font_preset="small")
            catalog.disabled = not self.can_edit()
            self.elements.append(catalog)

        self.active_bars = []
        self._list_y = LIST_START_Y
        for prefix, *_rest in SECTION_PANELS:
            setattr(self, f"{prefix}_start_y", 0)
            setattr(self, f"{prefix}_end_y", 0)

        if self.country_id:
            if self.show_catalog:
                self._add_unit_sections()
                self._section("custom", self._add_custom_rows)
            else:
                self._section("lines", self._add_line_rows)

        self.scroll.limit = min(0, CLICK_GUARD_BOTTOM - SCROLL_BOTTOM_PAD - self._list_y)
        self.scroll.content_rect = pygame.Rect(0, CLICK_GUARD_TOP, DOCK_WIDTH, CLICK_GUARD_BOTTOM - CLICK_GUARD_TOP)
        self.enforce_scroll_bounds()

    def _section(self, prefix, add_rows):
        """Adds a section's rows; an empty section takes no space."""
        setattr(self, f"{prefix}_start_y", self._list_y)
        add_rows()
        setattr(self, f"{prefix}_end_y", self._list_y)
        if self._list_y > getattr(self, f"{prefix}_start_y"):
            self._list_y += SECTION_SPACING

    def _owner_research(self):
        return self.country_data().get("research", {})

    def _add_bar(self, kind, stats):
        if kind == "LINE":
            bar_rect = pygame.Rect(LIST_X, self._list_y, CARD_WIDTH, CARD_HEIGHT)
        elif kind == "NOTE":
            bar_rect = pygame.Rect(LIST_X, self._list_y, DOCK_WIDTH - LIST_X - LIST_RIGHT_PAD, COMPACT_HEIGHT)
        else:
            bar_rect = pygame.Rect(LIST_X + BAR_OFFSET_X, self._list_y, BAR_WIDTH, BAR_HEIGHT)
        self.active_bars.append((bar_rect, stats, kind))
        self._list_y += bar_rect.height + ROW_GAP

    def _add_line_rows(self):
        lines = self.country_data().get("production", [])
        editable = self.can_edit()
        available = self.military_factories - self.assigned_factories()
        if not lines:
            self._add_bar("NOTE", {"text": "Choose Add Line to start production."})
        for index, line in enumerate(lines):
            top = self._list_y
            header_y = top + CARD_BUTTON_Y
            more = editable and available > 0 and line["factories"] < c.LINE_MAX_FACTORIES

            for x, step, image in ((MOVE_UP_X, -1, _arrow(up=True)), (MOVE_DOWN_X, 1, _arrow(up=False))):
                button = self._add_scroll_button(LIST_X + x, header_y, "grey", "",
                                                 lambda i=index, s=step: self.move_line(i, s),
                                                 size=CARD_BUTTON_SIZE, image=image)
                button.disabled = not editable or not 0 <= index + step < len(lines)

            for x, label, delta in ((MINUS_X, "-", -1), (PLUS_X, "+", 1)):
                button = self._add_scroll_button(LIST_X + x, header_y, "blue", label,
                                                 lambda i=index, d=delta: self.change_line(i, d),
                                                 size=CARD_BUTTON_SIZE, font_preset="normal")
                button.disabled = not more if delta > 0 else not editable or line["factories"] <= 0
            remove = self._add_scroll_button(LIST_X + REMOVE_X, header_y, "red", "X",
                                             lambda i=index: self.remove_line(i), size=CARD_BUTTON_SIZE,
                                             font_preset="normal")
            remove.disabled = not editable
            self._add_bar("LINE", {"line": line, "index": index})

    def assigned_factories(self):
        return sum(line["factories"] for line in self.country_data().get("production", []))

    def _add_unit_row(self, unit_name, btn_color, x_offset=0):
        button =self._add_scroll_button(LIST_X + x_offset, self._list_y, btn_color,
                                         queries.get_condensed_unit_name(unit_name, self.unit_library),
                                         lambda: self.add_line(unit_name), size=(UNIT_BUTTON_WIDTH - x_offset, BAR_HEIGHT))
        button.disabled = not self.can_edit()
        button.fit_text = True
        # The artillery toggle shares the unit button's column, keeping the stat bars aligned.
        self._add_bar("UNIT", self.unit_library[unit_name])

    def _add_artillery_row(self, unit_name, btn_color, *, custom=False):
        # Heavy Artillery shares Artillery's research and occupies the same row.
        tier = queries.get_unit_tier(unit_name, self.unit_library, context=self.map_screen)
        heavy = queries.get_unit_for_family_tier(self.unit_library, "Heavy Artillery", tier, context=self.map_screen)
        if heavy is None or not queries.is_unit_unlocked(heavy, self._owner_research(), self.unit_library,
                                                        context=self.map_screen):
            self._add_unit_row(unit_name, btn_color)
            return

        heavy_selected = unit_name in self.custom_heavy_artillery if custom else self.heavy_artillery

        def toggle_heavy():
            if custom:
                if heavy_selected:
                    self.custom_heavy_artillery.discard(unit_name)
                else:
                    self.custom_heavy_artillery.add(unit_name)
            else:
                self.heavy_artillery = not self.heavy_artillery
            self.refresh_ui()

        button_y = self._list_y + (BAR_HEIGHT - COMPACT_HEIGHT) // 2
        toggle = self._add_scroll_button(LIST_X, button_y, "orange" if heavy_selected else "blue", "Hvy",
                                         toggle_heavy, size="tiny_square", font_preset="tiny")
        toggle.disabled = not self.can_edit()
        self._add_unit_row(heavy if heavy_selected else unit_name, btn_color, x_offset=ARTILLERY_TOGGLE_WIDTH)

    def _highest_unlocked_tier(self, group_name):
        """Return the latest unlocked equipment stage or numbered tier in a family."""
        research = self._owner_research()
        highest_lvl, highest_unlocked = -1, None
        for name in self.unit_library:
            if queries.get_base_unit_name(name, context=self.map_screen) == group_name:
                lvl = queries.get_unit_tier(name, self.unit_library, context=self.map_screen)
                if queries.is_unit_unlocked(name, research, self.unit_library, context=self.map_screen) and lvl > highest_lvl:
                    highest_lvl, highest_unlocked = lvl, name
        return highest_unlocked


    def _add_unit_group_rows(self, groups, btn_color):
        research = self._owner_research()
        unlocked_units = []
        for group_name in groups:
            if queries.is_unit_obsolete(group_name, research):
                continue

            highest_unlocked = self._highest_unlocked_tier(group_name)
            if highest_unlocked:
                unlocked_units.append(highest_unlocked)

        for unit_name in sorted(unlocked_units, key=self._unit_speed_sort_key):
            self._add_unit_row(unit_name, btn_color)

    def _unit_speed_sort_key(self, unit_name):
        # Quickest-to-train units float to the top of their category;
        # production cost is the tiebreaker when training time is equal.
        stats = self.unit_library.get(unit_name, {})
        return (stats.get('training_days', 0), stats.get('cost', 0))

    def _add_infantry_rows(self):
        self._add_unit_group_rows(("Infantry Type",), "green")
        artillery = self._highest_unlocked_tier("Artillery")
        if artillery is not None:
            self._add_artillery_row(artillery, "green")
        separate_groups = {family for _prefix, _label, family in VEHICLE_INFANTRY_SECTIONS}
        separate_groups.update(("Infantry Type", "Artillery", "Heavy Artillery"))
        other_infantry_groups = [group for group in self.infantry_groups if group not in separate_groups]
        self._add_unit_group_rows(other_infantry_groups, "green")

    def _add_unit_sections(self):
        self._section("infantry", self._add_infantry_rows)
        for prefix, _label, family in VEHICLE_INFANTRY_SECTIONS:
            self._section(prefix, lambda: self._add_unit_group_rows((family,), "green"))
        self._section("tank", lambda: self._add_unit_group_rows(self.tank_groups, "green"))
        # Lines are national, so warships can be ordered from any province.
        self._section("navy", lambda: self._add_unit_group_rows(self.navy_groups, "blue"))

    def _add_custom_rows(self):
        # --- CUSTOM UNIT LOGIC ---
        # Lets a player build a specific researched tier (e.g. Medium Tank II) even
        # when a higher tier is researched and would otherwise be the only option shown.
        research = self._owner_research()
        country = self.country_data()
        saved_units = country.get("custom_production_units", [])
        custom_units = [unit for unit in saved_units if unit in self.unit_library
                        and queries.is_unit_unlocked(unit, research, self.unit_library, context=self.map_screen)]
        editable = self.can_edit()
        if editable and custom_units != saved_units:
            country["custom_production_units"] = custom_units

        manage = self._add_scroll_button(LIST_X, self._list_y, "pink", "Edit Custom Units", self.open_custom_unit_manager,
                                         size=(UNIT_BUTTON_WIDTH, COMPACT_HEIGHT), font_preset="small")
        manage.disabled = not editable
        self._list_y += COMPACT_HEIGHT + ROW_GAP

        # Stale entries (removed from the custom list since the last toggle) don't
        # need to stick around in the per-row Heavy Artillery state.
        self.custom_heavy_artillery.intersection_update(custom_units)

        for unit_name in sorted(custom_units, key=self._unit_speed_sort_key):
            base_name = queries.get_base_unit_name(unit_name, context=self.map_screen)
            if base_name == "Artillery":
                self._add_artillery_row(unit_name, "yellow", custom=True)
            else:
                self._add_unit_row(unit_name, "yellow")

    def add_line(self, unit_name):
        label = queries.get_unit_display_name(unit_name, self.unit_library)
        if self.apply_industry_action(production_actions.add_production_line, unit_name,
                                      feedback=f"Production line: {label}"):
            self.toggle_catalog()

    def change_line(self, index, delta):
        lines = self.country_data().get("production", [])
        if 0 <= index < len(lines):
            self.apply_industry_action(production_actions.set_line_factories, index, lines[index]["factories"] + delta)

    def move_line(self, index, step):
        """One place up or down; with Shift, to the top or bottom."""
        if pygame.key.get_mods() & pygame.KMOD_SHIFT:
            target = 0 if step < 0 else len(self.country_data().get("production", [])) - 1
        else:
            target = index + step
        self.apply_industry_action(production_actions.move_production_line, index, target)

    def remove_line(self, index):
        self.apply_industry_action(production_actions.remove_production_line, index, feedback="Production line removed")

    def open_custom_unit_manager(self):
        if self.map_screen is None or not self.can_edit():
            return
        country = self.country_data()
        if not country:
            return

        player_research = country.get("research", {})
        current_custom = set(country.get("custom_production_units", []))

        # Group every unit the player currently has the research level for, regardless
        # of whether it's the group's highest tier (that restriction is what this menu exists to bypass).
        # Heavy Artillery is selected with the Hvy toggle on its Custom Artillery row.
        categorized = queries.get_grouped_units(
            self.unit_library, by_family=False,
            unit_filter=lambda name, _stats: (
                queries.get_base_unit_name(name, self.unit_library, context=self.map_screen) != "Heavy Artillery"
                and queries.is_unit_unlocked(name, player_research, self.unit_library, context=self.map_screen)
            ), context=self.map_screen)

        items = []
        for category, names in categorized.items():
            if not names:
                continue
            items.append(SectionHeader(category))
            items.extend(CheckboxItem(name, queries.get_unit_display_name(name, self.unit_library),
                                      checked=name in current_custom) for name in sorted(names))

        def on_picked(picked):
            if picked is None or not self.can_edit() or self.country_data() is not country:
                return
            country["custom_production_units"] = picked
            self.map_screen.invalidate_map_presentation_cache()
            self.refresh_ui()

        pickers.open_checkbox_list(
            self, "Manage Custom Production Units",
            "Select researched units to add to the Custom build category:",
            items, on_picked, confirm_label="Apply")


    def _slot_at(self, pos):
        """(line index, slot number from 1) of the factory slot at this screen point, or None."""
        if not self.scroll.content_rect.collidepoint(pos):
            return None
        for base_rect, card, bar_type in self.active_bars:
            if bar_type == "LINE":
                for slot in range(c.LINE_MAX_FACTORIES):
                    if _cell_rect(base_rect.move(0, int(self.scroll_y)), slot).collidepoint(pos):
                        return card["index"], slot + 1
        return None

    def click_slot(self, index, slot):
        """Sets the line to this many factories; its last filled slot clears it to one fewer."""
        lines = self.country_data().get("production", [])
        if 0 <= index < len(lines):
            factories = slot - 1 if lines[index]["factories"] == slot else slot
            if self.apply_industry_action(production_actions.set_line_factories, index, factories):
                sound_effects.play_ui_sound("click")

    def additional_events(self, event):
        if event.type == pygame.MOUSEWHEEL and self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
            self.scroll.value += event.y * SCROLL_WHEEL_STEP
            self.enforce_scroll_bounds()
        dragged = self.handle_content_drag(event, refresh=False)
        if dragged:
            self.enforce_scroll_bounds()
        elif (event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self.can_edit()
              and (slot := self._slot_at(event.pos)) is not None):
            self.click_slot(*slot)

    def additional_draw(self, surface):
        if self.country_id is None:
            return
        font = fonts.get("heading2")
        summary_y = HEADER_Y + 15
        icon = symbol_loader.get_symbol(c.MILITARY_FACTORY, 1, style="classic",
                                        fit_size=(SUMMARY_ICON_SIZE, SUMMARY_ICON_SIZE))
        x = self.PAD
        if icon is not None:
            surface.blit(icon, icon.get_rect(midleft=(x, summary_y)))
            x += SUMMARY_ICON_SIZE + 8
        assigned = font.render(f"{self.assigned_factories()} / {self.military_factories}", True,
                               c.COLOR_RESOURCE_MILITARY)
        surface.blit(assigned, assigned.get_rect(midleft=(x, summary_y)))

        # --- DRAW SCROLLING CONTENT ---
        # Every section is the same panel + label, so they are painted from the
        # SECTION_PANELS table rather than near-identical blocks.
        scroll = int(self.scroll_y)
        heading_font = fonts.get("heading2")

        with ui_bars.clip_scroll_region(surface, self.scroll.content_rect):
            for prefix, label, border, text_color, style in SECTION_PANELS:
                start_y = getattr(self, f"{prefix}_start_y", 0)
                end_y = getattr(self, f"{prefix}_end_y", 0)
                if end_y <= start_y:
                    continue

                panel = pygame.Rect(PANEL_X, start_y + scroll - PANEL_PAD_TOP,
                                    PANEL_WIDTH, end_y - start_y + PANEL_PAD_TOP)
                ui_elements.draw_pixel_background(surface, panel, PRODUCTION_PANEL_STYLES[style])
                pygame.draw.rect(surface, border, panel, 2)
                surface.blit(heading_font.render(label, True, text_color),
                             (PANEL_LABEL_X, start_y + scroll + PANEL_LABEL_OFFSET_Y))

            bar_font = fonts.get("small")
            for base_rect, stats, bar_type in self.active_bars:
                bar_rect = base_rect.move(0, scroll)
                if bar_type == "LINE":
                    self._draw_card(surface, stats, bar_rect)
                    continue
                ui_elements.draw_pixel_background(surface, bar_rect, PRODUCTION_PANEL_STYLES["stats"])
                pygame.draw.rect(surface, BAR_BORDER_COLOR, bar_rect, 1)
                self._draw_bar(surface, bar_font, bar_type, stats, bar_rect)

    def _draw_card(self, surface, card, rect):
        font = fonts.get("small")
        line = card["line"]
        unit = line["unit"]
        cost = queries.get_unit_cost(unit, self.map_screen)

        # --- Header: priority, name, efficiency, factories ---
        header = pygame.Rect(rect.x, rect.y, rect.width, CARD_HEADER_HEIGHT)
        surface.fill(CARD_HEADER_COLOR, header)
        number = font.render(str(card["index"] + 1), True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(number, number.get_rect(midleft=(rect.x + CARD_PAD, header.centery)))
        name = queries.get_unit_display_name(unit, self.unit_library)
        name_width = EFFICIENCY_X - NAME_X - 8
        if font.size(name)[0] > name_width:
            name = queries.get_condensed_unit_name(unit, self.unit_library)
        name = font.render(fit_text(name, font, name_width), True, c.UI_TEXT_BRIGHT)
        surface.blit(name, name.get_rect(midleft=(rect.x + NAME_X, header.centery)))

        efficiency = pygame.Rect(rect.x + EFFICIENCY_X, header.centery - EFFICIENCY_HEIGHT // 2,
                                 EFFICIENCY_WIDTH, EFFICIENCY_HEIGHT)
        ui_elements.draw_progress_bar(surface, efficiency, line["efficiency"] / c.LINE_MAX_EFFICIENCY,
                                      EFFICIENCY_COLOR, border_color=BAR_BORDER_COLOR)
        percent_text = f"{round(line['efficiency'] * 100)}%"
        percent = fonts.get("tiny").render(percent_text, True, c.UI_TEXT_BRIGHT)
        percent_rect = percent.get_rect(center=efficiency.center)
        surface.blit(fonts.get("tiny").render(percent_text, True, (0, 0, 0)), percent_rect.move(1, 1))
        surface.blit(percent, percent_rect)
        count = font.render(f"{line['factories']}/{c.LINE_MAX_FACTORIES}", True, c.COLOR_RESOURCE_MILITARY)
        surface.blit(count, count.get_rect(center=(rect.x + PLUS_X - COUNT_WIDTH // 2, header.centery)))

        # --- Body: unit art with output and stock, then the factory grid ---
        body = pygame.Rect(rect.x, header.bottom, rect.width, CARD_BODY_HEIGHT)
        surface.fill(CARD_BODY_COLOR, body)
        art = pygame.Rect(body.x, body.y, ART_WIDTH, CARD_BODY_HEIGHT)
        surface.fill(ART_COLOR, art)
        image = _unit_art(unit)
        if image is not None:
            surface.blit(image, image.get_rect(center=(art.centerx, art.bottom - NEXT_BAR_HEIGHT - ART_BOX[1] // 2)))
        output = queries.get_line_output(line) / cost if cost else 0
        surface.blit(font.render(f"{output:.2f}/day", True, BAR_YIELD_COLOR), (art.x + CARD_PAD, art.y + 3))
        stock = int(self.country_data().get("stockpile", {}).get(unit, 0))
        stock = font.render(str(stock), True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(stock, stock.get_rect(bottomright=(art.right - CARD_PAD, art.bottom - NEXT_BAR_HEIGHT - 2)))
        progress = min(1, line["progress"] / cost) if cost else 0
        surface.fill(NEXT_BAR_COLOR, (art.x, art.bottom - NEXT_BAR_HEIGHT, round(art.width * progress),
                                      NEXT_BAR_HEIGHT))

        icon = symbol_loader.get_symbol(c.MILITARY_FACTORY, 1, style="classic",
                                        fit_size=(GRID_ICON_SIZE, GRID_ICON_SIZE))
        mouse = pygame.mouse.get_pos()
        hover = self.can_edit() and self.scroll.content_rect.collidepoint(mouse)
        for slot in range(c.LINE_MAX_FACTORIES):
            cell = _cell_rect(rect, slot)
            filled = slot < line["factories"]
            surface.fill(CELL_FILLED_COLOR if filled else CELL_COLOR, cell)
            hovered = hover and cell.collidepoint(mouse)
            pygame.draw.rect(surface, CELL_HOVER_COLOR if hovered else CELL_BORDER_COLOR, cell, 1)
            if filled and icon is not None:
                surface.blit(icon, icon.get_rect(center=cell.center))
        pygame.draw.rect(surface, BAR_BORDER_COLOR, rect, 1)

    def _draw_bar(self, surface, font, bar_type, stats, rect):
        gold = c.COLOR_GOLD_HIGHLIGHT
        x = rect.x + BAR_TEXT_PAD_X
        font_height = font.get_height()
        if bar_type == "NOTE":
            y = rect.centery - font_height // 2
            surface.blit(font.render(stats["text"], True, BAR_STAT_COLOR), (x, y))
            return

        y = rect.centery - font_height - STAT_ROW_GAP // 2
        second_y = y + font_height + STAT_ROW_GAP
        cost_x = draw_time_stat(surface, font, f"{max(1, stats.get('training_days', 1))}d", x, y, gold)
        cost_x = draw_stat_separator(surface, font, cost_x, y)
        costs = (
            (ui_elements.ICON_PRODUCTION, stats.get("cost", 0)),
            (ui_elements.RESOURCE_ICONS["manpower"], stats.get("cost_manpower", 0)),
        )
        draw_cost_string(surface, font, costs, cost_x, y, gold)
        draw_combat_stats(
            surface, font, "",
            stats.get('attack', 0), stats.get('defense', 0), stats.get('health', 0), stats.get('speed', 0),
            x, second_y, BAR_STAT_COLOR, labeled=False
        )
