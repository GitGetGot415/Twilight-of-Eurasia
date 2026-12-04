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
DOCK_WIDTH = 740
HEADER_Y = DockedPanelScreen.CONTENT_TOP
HEADER_HEIGHT = 36
CATALOG_BUTTON_X = DOCK_WIDTH - 130
COUNTRY_BUTTON_X = CATALOG_BUTTON_X - 148

# Scrolling list of buttons + their stat bars
LIST_X = 30
ROW_STEP_Y = 40
SECTION_SPACING = 60

BAR_OFFSET_X = 140
BAR_WIDTH = DOCK_WIDTH - LIST_X - BAR_OFFSET_X - 26
BAR_HEIGHT = 30
BAR_TEXT_PAD_X = 15

# Infantry/Artillery rows: variant mode toggles ("Mot"/"Mec"/"IFV", or
# Artillery's single "Hvy") sit where the button normally starts, pushing the
# button (and its stat bar, which shrinks to keep its right edge fixed) right
# by this much. Only those rows are affected - every other row keeps its
# normal x position. Production line rows put their "-"/"+" factory buttons
# in the same place.
INFANTRY_MODE_BTN_GAP = 4
INFANTRY_MODE_TO_MAIN_GAP = 8
INFANTRY_MODE_COUNT = 3


def variant_block_width(count):
    """Width of `count` variant-toggle squares plus the gap to the main button."""
    return 30 * count + INFANTRY_MODE_BTN_GAP * (count - 1) + INFANTRY_MODE_TO_MAIN_GAP


INFANTRY_MODE_BLOCK_WIDTH = variant_block_width(INFANTRY_MODE_COUNT)

# Heavy Artillery rides Artillery's own research (see
# c.UNIT_TECH_KEY_OVERRIDES) rather than a separate gate tech, so unlike
# the Infantry variants it's always available once the row itself
# is being drawn at all - there's nothing separate to grey it out for.
ARTILLERY_VARIANTS = (
    ("heavy", "Heavy Artillery", "Hvy", True),
)

def _no_action():
    """The callback of a list button that is shown but cannot be used."""


def resolve_variant(mode, variants):
    """Validates a stored mode against current research, returning the
    (possibly corrected) mode and its unit-name prefix swap target."""
    for key, prefix, _label, available in variants:
        if mode == key:
            return (key, prefix) if available else ("normal", None)
    return "normal", None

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
        self.tech_tree = queries.get_tech_tree(self.map_screen)
        self.infantry_groups, self.tank_groups, self.navy_groups = queries.get_ordered_unit_groups(
            self.unit_library, context=self.map_screen)
        self.refresh_factory_capacity()
        self.show_catalog = False
        self.scroll_y = 0

        # These toggles select vehicle variants for the combined unit rows.
        self.infantry_mode = self.artillery_mode = "normal"
        self.custom_infantry_modes = {}
        self.custom_artillery_modes = {}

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

    def _add_scroll_button(self, x_pos, y_offset, color, text, callback, size="production", font_preset="button_small"):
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
                self._add_custom_unit_section()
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

    def _add_bar(self, kind, stats, x_offset=0):
        if kind == "LINE":
            bar_rect = pygame.Rect(LIST_X, self._list_y, DOCK_WIDTH - LIST_X - 132, BAR_HEIGHT)
        else:
            bar_rect = pygame.Rect(LIST_X + BAR_OFFSET_X + x_offset, self._list_y, BAR_WIDTH - x_offset, BAR_HEIGHT)
        self.active_bars.append((bar_rect, stats, self._list_y, kind))
        self._list_y += ROW_STEP_Y

    def _add_line_rows(self):
        lines = self.country_data().get("production", [])
        editable = self.can_edit()
        available = self.military_factories - self.assigned_factories()
        if not lines:
            self._add_bar("NOTE", {"text": "Choose Add Line to start production."})
        for index, line in enumerate(lines):
            for column, (label, delta) in enumerate((("-", -1), ("+", 1))):
                button = self._add_scroll_button(DOCK_WIDTH - 126 + column * 34, self._list_y, "blue", label,
                                                 lambda i=index, d=delta: self.change_line(i, d), size="tiny_square",
                                                 font_preset="normal")
                button.disabled = (not editable or delta < 0 and line["factories"] <= 0
                                   or delta > 0 and available <= 0)
            remove = self._add_scroll_button(DOCK_WIDTH - 58, self._list_y, "red", "X",
                                             lambda i=index: self.remove_line(i), size="tiny_square",
                                             font_preset="normal")
            remove.disabled = not editable
            self._add_bar("LINE", line)

    def assigned_factories(self):
        return sum(line["factories"] for line in self.country_data().get("production", []))

    def _add_unit_row(self, unit_name, btn_color, x_offset=0):
        has_line = any(line["unit"] == unit_name for line in self.country_data().get("production", []))
        editable = self.can_edit() and not has_line
        cb = (lambda n=unit_name: self.add_line(n)) if editable else _no_action
        self._add_scroll_button(LIST_X + x_offset, self._list_y, btn_color if editable else "grey",
                                queries.get_condensed_unit_name(unit_name, self.unit_library), cb)
        # Shrinks to keep its right edge fixed when x_offset > 0 (the Infantry
        # row's Mot/Mec toggles push its button right) so every bar's right
        # edge still lines up regardless of which row it belongs to.
        self._add_bar("UNIT", self.unit_library[unit_name], x_offset=x_offset)

    def _add_variant_toggles(self, mode, set_mode, variants):
        """Draws the variant toggle squares at the row's left edge (see
        variant_block_width). Always drawn, disabled/greyed when the
        corresponding tech isn't researched. `set_mode(key)` should flip to
        that mode, or back to 'normal' if it's already active."""
        toggle_x = LIST_X
        spectator_locked = not self.can_edit()
        for key, _prefix, label, available in variants:
            toggle_color = "orange" if (available and mode == key) else "blue"
            toggle_cb = (lambda k=key: set_mode(k)) if (available and not spectator_locked) else _no_action
            toggle_btn = self._add_scroll_button(toggle_x, self._list_y, toggle_color, label, toggle_cb,
                                                  size="tiny_square", font_preset="tiny")
            toggle_btn.disabled = not available or spectator_locked
            toggle_x += 30 + INFANTRY_MODE_BTN_GAP

    def _add_variant_row(self, variants, get_mode, store_mode, unit_for_prefix, btn_color):
        """One production button with variant toggles to its left, so a family's
        variants share a row. `unit_for_prefix` names the unit the chosen variant
        builds, or None when there is nothing to build."""
        mode, prefix = resolve_variant(get_mode(), variants)
        store_mode(mode)
        unit_name = unit_for_prefix(prefix)
        if unit_name is None:
            return

        def set_mode(new_mode):
            # Clicking the already-active mode toggles it back off.
            store_mode(new_mode if get_mode() != new_mode else "normal")
            self.refresh_ui()

        self._add_variant_toggles(mode, set_mode, variants)
        self._add_unit_row(unit_name, btn_color, x_offset=variant_block_width(len(variants)))

    def _unit_in_variant_family(self, prefix, unit_name):
        """The same tier as `unit_name` in the family named by `prefix`."""
        if not prefix:
            return unit_name
        tier = queries.get_unit_tier(unit_name, context=self.map_screen)
        return queries.get_unit_for_family_tier(self.unit_library, prefix, tier, context=self.map_screen)

    def _add_infantry_row(self, variants):
        """Single combined Infantry row: a Mot/Mec/IFV toggle to the left of
        the production button picks which variant it builds (they all share
        Infantry's own current year - see queries.get_infantry_family_year),
        instead of separate rows per variant."""
        base_year = queries.get_infantry_family_year("infantry_type", self._owner_research(), self.tech_tree)
        if base_year is None:
            return
        self._add_variant_row(
            variants, lambda: self.infantry_mode, lambda mode: setattr(self, "infantry_mode", mode),
            lambda prefix: queries.get_unit_for_family_year(self.unit_library, prefix or "Infantry Type", base_year,
                                                            context=self.map_screen),
            "green")

    def _add_artillery_row(self):
        """Single combined Artillery row: a Hvy toggle to the left of the
        production button switches to Heavy Artillery, which shares
        Artillery's own research level exactly (see
        c.UNIT_TECH_KEY_OVERRIDES) instead of getting a row of its own."""
        highest_unlocked = self._highest_unlocked_tier("Artillery")
        if highest_unlocked is None:
            return
        self._add_variant_row(
            ARTILLERY_VARIANTS, lambda: self.artillery_mode, lambda mode: setattr(self, "artillery_mode", mode),
            lambda prefix: self._unit_in_variant_family(prefix, highest_unlocked), "green")

    def _add_custom_variant_row(self, base_name, variants, modes, btn_color):
        """Give each custom entry its own independent variant toggle."""
        self._add_variant_row(
            variants, lambda: modes.get(base_name, "normal"), lambda mode: modes.__setitem__(base_name, mode),
            lambda prefix: self._unit_in_variant_family(prefix, base_name), btn_color)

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

            highest_unlocked = None
            tech_key = queries.get_unit_tech_key(group_name, context=self.map_screen)

            if tech_key in ("infantry_type", "motorized_infantry", "mechanized_infantry", "infantry_fighting_vehicle"):
                year = queries.get_infantry_family_year(tech_key, research, self.tech_tree)
                if year is not None:
                    highest_unlocked = queries.get_unit_for_family_year(self.unit_library, group_name, year, context=self.map_screen)
            else:
                highest_unlocked = self._highest_unlocked_tier(group_name)

            if highest_unlocked:
                unlocked_units.append(highest_unlocked)

        for unit_name in sorted(unlocked_units, key=self._unit_speed_sort_key):
            self._add_unit_row(unit_name, btn_color)

    def _infantry_variants(self):
        """(mode key, name-swap target, toggle label, available) for every
        non-regular variant, left to right. Whether Motorized/Mechanized/IFV
        Infantry are unlocked at all (Trucks/APCs/IFV researched) is shared by the
        main Infantry row and every custom Infantry row, since the toggle's
        availability isn't per-year, just global."""
        research = self._owner_research()
        return tuple(
            (key, family, label, queries.get_infantry_family_year(tech, research, self.tech_tree) is not None)
            for key, family, label, tech in (
                ("motorized", "Motorized Infantry Type", "Mot", "motorized_infantry"),
                ("mechanized", "Mechanized Infantry Type", "Mec", "mechanized_infantry"),
                ("ifv", "Infantry Fighting Vehicle Type", "IFV", "infantry_fighting_vehicle"),
            ))

    def _unit_speed_sort_key(self, unit_name):
        # Quickest-to-train units float to the top of their category;
        # production cost is the tiebreaker when training time is equal.
        stats = self.unit_library.get(unit_name, {})
        return (stats.get('training_days', 0), stats.get('cost', 0))

    def _add_infantry_rows(self):
        self._add_infantry_row(self._infantry_variants())
        self._add_artillery_row()
        # Motorized/Mechanized/IFV are folded into the combined Infantry row above,
        # and Heavy Artillery into the combined Artillery row above - none of the
        # four are listed as their own group here.
        other_infantry_groups = [g for g in self.infantry_groups
                                  if g not in ("Infantry Type", "Motorized Infantry Type",
                                               "Mechanized Infantry Type", "Infantry Fighting Vehicle Type",
                                               "Artillery", "Heavy Artillery")]
        self._add_unit_group_rows(other_infantry_groups, "green")

    def _add_unit_sections(self):
        self._section("infantry", self._add_infantry_rows)
        self._section("tank", lambda: self._add_unit_group_rows(self.tank_groups, "green"))
        # Lines are national, so warships can be ordered from any province.
        self._section("navy", lambda: self._add_unit_group_rows(self.navy_groups, "blue"))

    def _add_custom_unit_section(self):
        self._section("custom", self._add_custom_rows)

    def _add_custom_rows(self):
        # --- CUSTOM UNIT LOGIC ---
        # Lets a player build a specific researched tier (e.g. Medium Tank II) even
        # when a higher tier is researched and would otherwise be the only option shown.
        research = self._owner_research()
        p_data = self.map_screen.world.nation_data.get(self.country_id)
        owner_valid = p_data is not None

        custom_units = p_data.get("custom_production_units", []) if owner_valid else []
        valid_custom_units = [u for u in custom_units if u in self.unit_library and queries.is_unit_unlocked(u, research, context=self.map_screen)]
        if owner_valid and valid_custom_units != custom_units:
            p_data["custom_production_units"] = valid_custom_units
        custom_units = valid_custom_units

        if not owner_valid or not self.can_edit():
            manage_color, manage_cb = "grey", _no_action
        else:
            manage_color, manage_cb = "pink", self.open_custom_unit_manager

        self._add_scroll_button(LIST_X, self._list_y, manage_color, "Edit Custom Units", manage_cb)
        self._list_y += ROW_STEP_Y

        # Stale entries (removed from the custom list since the last toggle) don't
        # need to stick around in the per-row Mot/Mec/Hvy state.
        self.custom_infantry_modes = {k: v for k, v in self.custom_infantry_modes.items() if k in custom_units}
        self.custom_artillery_modes = {k: v for k, v in self.custom_artillery_modes.items() if k in custom_units}

        infantry_variants = self._infantry_variants()
        for unit_name in sorted(custom_units, key=self._unit_speed_sort_key):
            base_name = queries.get_base_unit_name(unit_name, context=self.map_screen)
            if base_name == "Infantry Type":
                self._add_custom_variant_row(unit_name, infantry_variants, self.custom_infantry_modes, "yellow")
            elif base_name == "Artillery":
                self._add_custom_variant_row(unit_name, ARTILLERY_VARIANTS, self.custom_artillery_modes, "yellow")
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
        if not self.map_screen: return

        owner_nation = self.target_province.get("owner")
        p_data = self.map_screen.world.nation_data.get(owner_nation)
        if p_data is None: return

        player_research = p_data.get("research", {})
        current_custom = set(p_data.get("custom_production_units", []))

        # Group every unit the player currently has the research level for, regardless
        # of whether it's the group's highest tier (that restriction is what this menu exists to bypass).
        # Same category rule the production columns use. Motorized/Mechanized/
        # IFV Infantry and Heavy Artillery aren't listed separately - add the plain
        # "Infantry Type <year>"/"Artillery <numeral>" entry here and use the
        # Mot/Mec/IFV/Hvy toggle next to it on the production screen's Custom row
        # to build that variant instead.
        categorized = queries.get_grouped_units(
            self.unit_library, by_family=False,
            unit_filter=lambda name, stats: queries.is_unit_unlocked(name, player_research, context=self.map_screen), context=self.map_screen)

        for names in categorized.values():
            names[:] = [n for n in names
                        if queries.get_base_unit_name(n, context=self.map_screen) not in (
                            "Motorized Infantry Type", "Mechanized Infantry Type",
                            "Infantry Fighting Vehicle Type", "Heavy Artillery")]
            names.sort()


        items = []
        for category, names in categorized.items():
            if not names:
                continue
            items.append(SectionHeader(category))
            items.extend(CheckboxItem(name, queries.get_unit_display_name(name, self.unit_library),
                                      checked=name in current_custom) for name in names)

        def on_picked(picked):
            if picked is None:
                return
            p_data["custom_production_units"] = picked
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
        font = fonts.get("normal")
        caption = f"Military factories   {self.assigned_factories()}/{self.military_factories} assigned"
        surface.blit(font.render(caption, True, c.COLOR_RESOURCE_MILITARY), (self.PAD, HEADER_Y + 7))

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

            # Stats Bars -- everything packed onto a single line, per-section
            # colors preserved but labels dropped, so it fits within the bar
            # instead of running off-screen.
            bar_font = fonts.get("small")
            for base_rect, stats, base_y, bar_type in self.active_bars:
                bar_rect = pygame.Rect(base_rect.x, base_y + scroll, base_rect.width, base_rect.height)
                ui_elements.draw_pixel_background(surface, bar_rect, PRODUCTION_PANEL_STYLES["stats"])
                pygame.draw.rect(surface, BAR_BORDER_COLOR, bar_rect, 1)

                text_y = bar_rect.y + (bar_rect.height - bar_font.get_height()) // 2
                x = bar_rect.x + BAR_TEXT_PAD_X
                self._draw_bar(surface, bar_font, bar_type, stats, x, text_y)

    def _draw_bar(self, surface, font, bar_type, stats, x, y):
        gold = c.COLOR_GOLD_HIGHLIGHT
        if bar_type == "NOTE":
            surface.blit(font.render(stats["text"], True, BAR_STAT_COLOR), (x, y))
            return
        if bar_type == "LINE":
            unit = stats["unit"]
            cost = queries.get_unit_cost(unit, self.map_screen)
            stock = self.country_data().get("stockpile", {}).get(unit, 0)
            icon = symbol_loader.get_symbol(unit, 1, fit_size=(20, 20))
            if icon is not None:
                surface.blit(icon, icon.get_rect(center=(x + 10, y + font.get_height() // 2)))
            name = fit_text(queries.get_unit_display_name(unit, self.unit_library), font, 140)
            surface.blit(font.render(name, True, c.UI_TEXT_BRIGHT), (x + 25, y))
            x = draw_stat_separator(surface, font, x + 172, y)
            text = f"{stats['factories']} fac  {round(stats['efficiency'] * 100)}%"
            surface.blit(font.render(text, True, gold), (x, y))
            x = draw_stat_separator(surface, font, x + font.size(text + " ")[0], y)
            output = queries.get_line_output(stats) / cost if cost else 0
            x = draw_icon_row(surface, font, "", ((ui_elements.ICON_PRODUCTION, f"{output:.2f}/day"),),
                              x, y, BAR_YIELD_COLOR, icon_size=16)
            x = draw_stat_separator(surface, font, x, y)
            progress = int(100 * stats["progress"] / cost) if cost else 0
            surface.blit(font.render(f"Next {progress}%   Stock {int(stock)}", True, BAR_STAT_COLOR), (x, y))
            return

        x = draw_time_stat(surface, font, f"{max(1, stats.get('training_days', 1))}d", x, y, gold)
        x = draw_stat_separator(surface, font, x, y)
        costs = ((ui_elements.RESOURCE_ICONS["manpower"], stats.get("cost_manpower", 0)),)
        costs = ((ui_elements.ICON_PRODUCTION, stats.get("cost", 0)),) + costs
        x = draw_cost_string(surface, font, costs, x, y, gold)
        x = draw_stat_separator(surface, font, x, y)
        x = draw_combat_stats(
            surface, font, "",
            stats.get('attack', 0), stats.get('defense', 0), stats.get('health', 0), stats.get('speed', 0),
            x, y, BAR_STAT_COLOR, labeled=False
        )
        if 'bombard_attack' in stats:
            x = draw_stat_separator(surface, font, x, y)
            draw_bombardment_stats(
                surface, font,
                stats.get('bombard_attack', 0), stats.get('bombard_range', 0),
                x, y, BAR_STAT_COLOR, base_text="", labeled=False
            )
