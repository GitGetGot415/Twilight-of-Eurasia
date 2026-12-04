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
    draw_bombardment_stats,
    draw_time_stat,
    draw_stat_separator,
    draw_icon_row,
)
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
DOCK_WIDTH = 460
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

    def _add_scroll_button(self, x_pos, y_offset, color, text, callback, *, size, font_preset="button_small"):
        """Register a button that moves with the production list."""
        btn = Button(x_pos, y_offset + int(self.scroll_y), size, color, text, callback, font_preset=font_preset)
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
            bar_rect = pygame.Rect(LIST_X, self._list_y, DOCK_WIDTH - LIST_X - 132, BAR_HEIGHT)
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
            button_y = self._list_y + (BAR_HEIGHT - COMPACT_HEIGHT) // 2
            for column, (label, delta) in enumerate((("-", -1), ("+", 1))):
                button = self._add_scroll_button(DOCK_WIDTH - 126 + column * 34, button_y, "blue", label,
                                                 lambda i=index, d=delta: self.change_line(i, d), size="tiny_square",
                                                 font_preset="normal")
                button.disabled = (not editable or delta < 0 and line["factories"] <= 0
                                   or delta > 0 and available <= 0)
            remove = self._add_scroll_button(DOCK_WIDTH - 58, button_y, "red", "X",
                                             lambda i=index: self.remove_line(i), size="tiny_square",
                                             font_preset="normal")
            remove.disabled = not editable
            self._add_bar("LINE", line)

    def assigned_factories(self):
        return sum(line["factories"] for line in self.country_data().get("production", []))

    def _add_unit_row(self, unit_name, btn_color, x_offset=0):
        has_line = any(line["unit"] == unit_name for line in self.country_data().get("production", []))
        editable = self.can_edit() and not has_line
        button = self._add_scroll_button(LIST_X + x_offset, self._list_y, btn_color,
                                         queries.get_condensed_unit_name(unit_name, self.unit_library),
                                         lambda: self.add_line(unit_name), size=(UNIT_BUTTON_WIDTH - x_offset, BAR_HEIGHT))
        button.disabled = not editable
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


    def additional_events(self, event):
        if event.type == pygame.MOUSEWHEEL and self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
            self.scroll.value += event.y * SCROLL_WHEEL_STEP
            self.enforce_scroll_bounds()
        if self.handle_content_drag(event, refresh=False):
            self.enforce_scroll_bounds()

    def additional_draw(self, surface):
        if self.country_id is None:
            return
        font = fonts.get("small")
        assigned = f"{self.assigned_factories()}/{self.military_factories} assigned"
        button_x = COUNTRY_BUTTON_X if self.spectating else CATALOG_BUTTON_X
        assigned = fit_text(assigned, font, button_x - self.PAD - 8)
        surface.blit(font.render("Military factories", True, c.COLOR_RESOURCE_MILITARY), (self.PAD, HEADER_Y))
        surface.blit(font.render(assigned, True, c.COLOR_RESOURCE_MILITARY), (self.PAD, HEADER_Y + font.get_height()))

        # --- DRAW SCROLLING CONTENT ---
        # Every section is the same panel + label, so they are painted from the
        # SECTION_PANELS table rather than near-identical blocks.
        scroll = int(self.scroll_y)
        heading_font = fonts.get("heading2")

        with ui_bars.clip_scroll_region(surface, self.scroll.content_rect,
                                        draw_top=self.scroll_y != 0, draw_bottom=self.scroll_y > self.scroll.limit):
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
                ui_elements.draw_pixel_background(surface, bar_rect, PRODUCTION_PANEL_STYLES["stats"])
                pygame.draw.rect(surface, BAR_BORDER_COLOR, bar_rect, 1)
                self._draw_bar(surface, bar_font, bar_type, stats, bar_rect)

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
        if bar_type == "LINE":
            unit = stats["unit"]
            cost = queries.get_unit_cost(unit, self.map_screen)
            stock = self.country_data().get("stockpile", {}).get(unit, 0)
            icon = symbol_loader.get_symbol(unit, 1, fit_size=(20, 20))
            if icon is not None:
                surface.blit(icon, icon.get_rect(center=(x + 10, y + font_height // 2)))
            factories = font.render(f"{stats['factories']} fac  {round(stats['efficiency'] * 100)}%", True, gold)
            factories_x = rect.right - BAR_TEXT_PAD_X - factories.get_width()
            name_width = factories_x - x - 35
            name = queries.get_unit_display_name(unit, self.unit_library)
            if font.size(name)[0] > name_width:
                name = queries.get_condensed_unit_name(unit, self.unit_library)
            name = fit_text(name, font, name_width)
            surface.blit(font.render(name, True, c.UI_TEXT_BRIGHT), (x + 25, y))
            surface.blit(factories, (factories_x, y))
            output = queries.get_line_output(stats) / cost if cost else 0
            x = draw_icon_row(surface, font, "", ((ui_elements.ICON_PRODUCTION, f"{output:.2f}/day"),),
                              x, second_y, BAR_YIELD_COLOR, icon_size=16)
            x = draw_stat_separator(surface, font, x, second_y)
            progress = int(100 * stats["progress"] / cost) if cost else 0
            surface.blit(font.render(f"Next {progress}%   Stock {int(stock)}", True, BAR_STAT_COLOR), (x, second_y))
            return

        cost_x = draw_time_stat(surface, font, f"{max(1, stats.get('training_days', 1))}d", x, y, gold)
        cost_x = draw_stat_separator(surface, font, cost_x, y)
        costs = (
            (ui_elements.ICON_PRODUCTION, stats.get("cost", 0)),
            (ui_elements.RESOURCE_ICONS["manpower"], stats.get("cost_manpower", 0)),
        )
        cost_x = draw_cost_string(surface, font, costs, cost_x, y, gold)
        if 'bombard_attack' in stats:
            cost_x = draw_stat_separator(surface, font, cost_x, y)
            draw_bombardment_stats(
                surface, font,
                stats.get('bombard_attack', 0), stats.get('bombard_range', 0),
                cost_x, y, BAR_STAT_COLOR, base_text="", labeled=False
            )
        draw_combat_stats(
            surface, font, "",
            stats.get('attack', 0), stats.get('defense', 0), stats.get('health', 0), stats.get('speed', 0),
            x, second_y, BAR_STAT_COLOR, labeled=False
        )
