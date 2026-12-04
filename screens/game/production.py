import pygame
import data.constants as c
from ui.navigation.screen import DockedPanelScreen
from ui.bars import ui_bars
from ui.background_styles import PRODUCTION_PANEL_STYLES
from ui.widgets import ui_elements
from ui.widgets.ui_elements import (
    Button,
    draw_cost_string,
    draw_combat_stats,
    draw_bombardment_stats,
    draw_time_stat,
    draw_stat_separator,
    draw_icon_row,
)
from screens.game import recruit_ui
from ui.rendering.font_manager import fonts
from data import queries
from ui.dialogs import pickers
from map_logic.actions import production_actions
from ui.bars import view_mode_buttons
from screens.game import map_input
from ui.dialogs.checkbox_list_screen import CheckboxItem, SectionHeader


# ==========================================
# LAYOUT
# ==========================================


# The panel docked on the left of the map (DockedPanelScreen): the tabs, the
# queue box, the scrolling list, then the view-mode row.
DOCK_WIDTH = 780
TAB_SIZE = (150, 30)
TAB_GAP = 8
TABS = (("construction", "Construction"), ("production", "Production"), ("deployment", "Deployment"))
QUEUE_RECT = pygame.Rect(DockedPanelScreen.PAD, DockedPanelScreen.CONTENT_TOP + TAB_SIZE[1] + TAB_GAP,
                         DOCK_WIDTH - 2 * DockedPanelScreen.PAD, 150)
QUEUE_SCROLL_ROWS = 1         # Queue rows per wheel notch

# The province owner's resources beside the view-mode row, when not the player's
OWNER_RESOURCES_X = view_mode_buttons.RESOURCE_BAR_OFFSET_X
OWNER_RESOURCES_GAP = 30          # Between one entry's end and the next

# Scrolling list of buttons + their stat bars
LIST_X = 30
ROW_STEP_Y = 40
SECTION_SPACING = 60

BAR_OFFSET_X = 140
BAR_WIDTH = 570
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
PANEL_WIDTH = 750
PANEL_PAD_TOP = 15
PANEL_LABEL_X = 20
PANEL_LABEL_OFFSET_Y = -45

# The list scrolls between the queues and the view-mode row.
SCROLL_BOTTOM_PAD = 20
# Clicks only register between the queues and the view-mode row, so a
# button that has scrolled behind either one stays visible but inert.
CLICK_GUARD_TOP = QUEUE_RECT.bottom + 8
CLICK_GUARD_BOTTOM = view_mode_buttons.ROW_Y - 8
# Keep the first category's title fully below the queues at zero scroll.
LIST_START_Y = CLICK_GUARD_TOP - PANEL_LABEL_OFFSET_Y + PANEL_PAD_TOP

# Scroll feel
SCROLL_WHEEL_STEP = 50
SCROLL_LERP = 0.15

# --- Section panels: (attr prefix, label, border, text color, background style) ---
# Each entry paints one colored block behind its rows. Adding a section means
# adding a row here plus the matching self.<prefix>_start_y / _end_y markers.
SECTION_PANELS = [
    ("admin",    "ADMINISTRATION",     (150, 100, 200), (200, 150, 255), "admin"),
    ("other",    "CONSTRUCTION",       (200, 100, 30),  (255, 150, 50),  "other"),
    ("lines",    "PRODUCTION LINES",   (200, 100, 30),  (255, 150, 50),  "other"),
    ("stock",    "STOCKPILE",          (200, 100, 30),  (255, 150, 50),  "other"),
    ("infantry", "INFANTRY",           (50, 150, 50),   c.COLOR_SUCCESS_GREEN, "infantry"),
    ("tank",     "TANKS",              (40, 120, 40),   (80, 200, 80),   "tank"),
    ("navy",     "NAVAL FORCES",       (50, 50, 150),   (100, 150, 255), "navy"),
    ("custom",   "CUSTOM",             (200, 180, 50),  (255, 220, 100), "custom"),
]

BAR_BORDER_COLOR = (100, 100, 100)
BAR_YIELD_COLOR = (150, 255, 150)
BAR_STAT_COLOR = (200, 200, 200)
BAR_FULL_COLOR = (255, 110, 110)

class Production_Screen(DockedPanelScreen):
    STATE = "PRODUCTION"
    PANEL_WIDTH = DOCK_WIDTH
    KEEPS_PROVINCE = True

    def __init__(self):
        super().__init__()
        self.target_province = None
        self.btn_back = None
        self.cancel_hitboxes = []
        self.queue_first_row = 0
        self.tab = "construction"

        self.unit_library = queries.get_unit_library(self.map_screen)
        self.building_library = queries.get_building_library(self.map_screen)
        self.tech_tree = queries.get_tech_tree(self.map_screen)

        # Use the centralized query
        (self.infantry_groups, self.tank_groups,
         self.navy_groups) = queries.get_ordered_unit_groups(self.unit_library, context=self.map_screen)
        self.active_bars = []

        # Scroll variables
        self.scroll_y = 0
        self.scroll.value = 0
        self.scroll.limit = 0

        # Which variant the single combined Infantry row currently builds -
        # "normal", "motorized", or "mechanized". Purely a UI selection, not
        # game state, so it isn't persisted - see start_with_province.
        self.infantry_mode = "normal"

        # Each custom infantry stage has its own vehicle toggle.
        # custom_production_units stores the regular infantry stage name.
        self.custom_infantry_modes = {}

        # Mirrors infantry_mode/custom_infantry_modes above, but for the single
        # Artillery/Heavy Artillery toggle - "normal" or "heavy".
        self.artillery_mode = "normal"
        self.custom_artillery_modes = {}

    def on_enter(self, app, previous):
        game_map = app.states["MAP"]
        if game_map.selected_province:
            self.start_with_province(game_map.selected_province, game_map)

    def exit_screen(self):
        if c.MAP_NAVIGATION_MODE == "CLASSIC":
            # Classic: Back lands on the plain province menu, tile still
            # selected. (The view-mode row only ever switches the map overlay
            # in Classic -- see navigate_view_mode -- so this is the only path
            # that leaves Production at all.)
            super().exit_screen()
            return

        # Preemptive: Back means leaving this province's screens entirely --
        # land on the bare map, not back on its province menu. (Resources/Blank
        # in the view-mode row go through navigate_view_mode instead, which
        # keeps the tile selected -- that's the "regular province menu" path.)
        if self.map_screen:
            self.map_screen.deselect_province()
        super().exit_screen()

    def handle_orders_key(self):
        """Q. Same as clicking the Units button in the view-mode row; also
        jumps screens when the Keybinds screen's per-key toggle is on -- see
        screens.game.map_input.handle_view_mode_keybind."""
        map_input.handle_view_mode_keybind(self.map_screen, "UNITS", "ORDERS", origin=self)

    def handle_economy_key(self):
        """W. Same as clicking the Economy button in the view-mode row; also
        jumps screens when the Keybinds screen's per-key toggle is on -- see
        screens.game.map_input.handle_view_mode_keybind."""
        map_input.handle_view_mode_keybind(self.map_screen, "ECONOMY", "ECONOMY", origin=self)

    def start_with_province(self, province, map_ref):
        self.target_province = province
        self.open_panel(map_ref)
        self.queue_first_row = 0
        self.scroll_y = 0
        self.scroll.value = 0
        self.infantry_mode = "normal"
        self.custom_infantry_modes = {}
        self.artillery_mode = "normal"
        self.custom_artillery_modes = {}
        self.refresh_ui()

    def set_tab(self, tab):
        self.tab = tab
        self.queue_first_row = 0
        self.scroll_y = 0
        self.scroll.value = 0
        self.refresh_ui()

    def enforce_scroll_bounds(self):
        self.scroll.value = max(self.scroll.limit, min(self.scroll.value, 0))
        self.scroll_y = max(self.scroll.limit, min(self.scroll_y, 0))

    def update(self):
        super().update()
        self.enforce_scroll_bounds()
        if abs(self.scroll_y - self.scroll.value) > 0.5:
            self.scroll_y += (self.scroll.value - self.scroll_y) * SCROLL_LERP

        # Keep scrollable buttons pinned to the list. They are clipped to the
        # list, and a click only registers while the click itself lands between
        # the queues and the view-mode row, so a still-visible sliver of a
        # button stays clickable and no sfx sneaks through on the hidden part.
        for el in self.elements:
            if getattr(el, 'is_scrollable', False):
                el.rect.y = el.base_y + int(self.scroll_y)
                el.click_guard = lambda: CLICK_GUARD_TOP <= pygame.mouse.get_pos()[1] <= CLICK_GUARD_BOTTOM

    def _add_scroll_button(self, x_pos, y_offset, color, text, callback, size="production", font_preset="button_small"):
        """Creates one of the production screen's scrollable list buttons
        (building/unit/manage rows) and registers it in self.elements."""
        btn = Button(x_pos, y_offset + int(self.scroll_y), size, color, text, callback, font_preset=font_preset)
        btn.base_y = y_offset
        btn.is_scrollable = True
        self.elements.append(btn)
        return btn

    def get_panel_title(self):
        if not self.target_province:
            return "Production"
        owner_nation = self.target_province.get("owner", "Unclaimed")
        owner_name = self.map_screen.world.nation_data.get(owner_nation, {}).get("name", owner_nation)
        return f"{owner_name} Production"

    def refresh_ui(self):
        self.btn_back = self.make_close_button()
        self.view_mode_buttons = view_mode_buttons.build(
            lambda mode: map_input.navigate_view_mode(self.map_screen, mode, origin=self))
        view_mode_buttons.sync_highlight(self.view_mode_buttons, self.map_screen.secondary_mode)
        self.elements = [self.btn_back, *self.view_mode_buttons]
        for index, (tab, label) in enumerate(TABS):
            self.elements.append(Button(QUEUE_RECT.x + index * (TAB_SIZE[0] + TAB_GAP), DockedPanelScreen.CONTENT_TOP,
                                        TAB_SIZE, "orange" if self.tab == tab else "blue", label,
                                        lambda tab=tab: self.set_tab(tab), font_preset="button_small"))

        self.active_bars = []
        self._list_y = LIST_START_Y
        for prefix, *_rest in SECTION_PANELS:
            setattr(self, f"{prefix}_start_y", 0)
            setattr(self, f"{prefix}_end_y", 0)

        if self.tab == "construction":
            self._section("admin", self._add_administrative_rows)
            self._section("other", self._add_building_rows)
        elif self.tab == "production":
            self._section("lines", self._add_line_rows)
            self._add_unit_sections()
            self._add_custom_unit_section()
        else:
            self._section("stock", self._add_stockpile_rows)

        # Calculate maximum scroll distance
        # Negative floor, matching ScrollState.limit -- see enforce_scroll_bounds.
        self.scroll.limit = min(0, CLICK_GUARD_BOTTOM - SCROLL_BOTTOM_PAD - self._list_y)

        self.scroll.content_rect = pygame.Rect(0, CLICK_GUARD_TOP, DOCK_WIDTH, CLICK_GUARD_BOTTOM - CLICK_GUARD_TOP)

    def _section(self, prefix, add_rows):
        """Adds a section's rows; an empty section takes no space."""
        setattr(self, f"{prefix}_start_y", self._list_y)
        add_rows()
        setattr(self, f"{prefix}_end_y", self._list_y)
        if self._list_y > getattr(self, f"{prefix}_start_y"):
            self._list_y += SECTION_SPACING

    def _spectator_locked(self):
        return self.map_screen.session.player_country == "Spectator" and not c.SPECTATOR_CAN_EDIT_PRODUCTION

    def _owner(self):
        return self.target_province.get("owner")

    def _owner_data(self):
        return self.map_screen.world.nation_data.get(self._owner(), {})

    def _can_edit(self):
        """Whether the viewer may change the owner's production."""
        return (not self._spectator_locked() and self._owner() in self.map_screen.world.nation_data
                and production_actions.production_permission(self.map_screen, self._owner()))

    def _owner_research(self):
        return self._owner_data().get("research", {})

    def _add_bar(self, kind, stats, x_offset=0):
        bar_rect = pygame.Rect(LIST_X + BAR_OFFSET_X + x_offset, self._list_y, BAR_WIDTH - x_offset, BAR_HEIGHT)
        self.active_bars.append((bar_rect, stats, self._list_y, kind))
        self._list_y += ROW_STEP_Y

    # --- Construction tab ---

    def _add_administrative_row(self, color, text, callback, cost):
        self._add_scroll_button(LIST_X, self._list_y, color, text, callback)
        self._add_bar("ADMIN", cost)

    def _add_administrative_rows(self):
        province = self.target_province
        owner = province.get("owner")
        map_data = self.map_screen.world.map_data
        settings = self.map_screen.world.scenario_settings
        building_queue = province.get("building_queue", [])
        locked = not self._can_edit()

        # --- BUGFIX: Coring Restrictions ---
        can_core = queries.province_can_be_cored(owner, province, self.map_screen.world.id_to_province,
                                                 queries.nation_has_any_core(owner, map_data))

        if not queries.has_core(owner, province) and queries.is_administrative_action_enabled("CORE", settings):
            if any(q.get("order_type") == "CORE" for q in building_queue):
                color, text, callback = "grey", "Coring...", _no_action
            elif locked:
                color, text, callback = "grey", "Core Territory", _no_action
            elif not can_core:
                color, text, callback = "grey", "Cannot Core", _no_action
            else:
                color, text, callback = "purple", "Core Territory", lambda: self.start_administration("CORE")
            self._add_administrative_row(color, text, callback, queries.get_core_cost(owner, map_data, settings, self.map_screen.world.nation_data))

        # --- REMOVE CORES BUTTON ---
        # Cores are ignored entirely under the "Disable Cores" scenario rule, so
        # there's nothing left to add or strip -- skip this row completely.
        if queries.is_administrative_action_enabled("REMOVE_CORE", settings):
            foreign_cores = [core for core in province.get("cores", []) if core != owner]

            if any(q.get("order_type") == "REMOVE_CORE" for q in building_queue):
                color, text, callback = "grey", "Removing Cores...", _no_action
            elif not foreign_cores:
                color, text, callback = "grey", "No Foreign Cores", _no_action
            elif not queries.province_has_garrison(owner, province):
                color, text, callback = "grey", "Needs Garrison", _no_action
            elif not can_core:
                color, text, callback = "grey", "Cannot Remove", _no_action
            elif locked:
                color, text, callback = "grey", "Remove Cores", _no_action
            else:
                color, text, callback = "red", "Remove Cores", lambda: self.start_administration("REMOVE_CORE")
            self._add_administrative_row(color, text, callback, queries.get_remove_core_cost(owner, map_data, settings, self.map_screen.world.nation_data))

    def _add_building_rows(self):
        province = self.target_province
        owner = province.get("owner")
        used, total = queries.get_factory_slots(self.map_screen, owner, province)
        for building in (*c.FACTORY_BUILDINGS, queries.next_fort(province)):
            if building not in self.building_library:
                continue
            error = queries.construction_error(self.map_screen, owner, province, building)
            color = "orange" if not error and self._can_edit() else "grey"
            callback = (lambda b=building: self.start_construction(b)) if self._can_edit() else _no_action
            self._add_scroll_button(LIST_X, self._list_y, color, queries.get_condensed_building_name(building), callback)
            stats = {"cost": queries.get_building_cost(building, self.map_screen),
                     "slots": (used, total) if building in c.FACTORY_BUILDINGS else None}
            self._add_bar("BUILDING", stats)

    # --- Production tab ---

    def _add_line_rows(self):
        lines = self._owner_data().get("production", [])
        editable = self._can_edit()
        offset = variant_block_width(2)
        if not lines:
            self._add_scroll_button(LIST_X, self._list_y, "grey", "No Lines", _no_action)
            self._add_bar("NOTE", {"text": "Add a line with a unit button below."})
        for index, line in enumerate(lines):
            for column, (label, delta) in enumerate((("-", -1), ("+", 1))):
                callback = (lambda i=index, d=delta: self.change_line(i, d)) if editable else _no_action
                button = self._add_scroll_button(LIST_X + column * (30 + INFANTRY_MODE_BTN_GAP), self._list_y,
                                                 "blue", label, callback, size="tiny_square", font_preset="tiny")
                button.disabled = not editable
            callback = (lambda i=index: self.remove_line(i)) if editable else _no_action
            self._add_scroll_button(LIST_X + offset, self._list_y, "orange" if editable else "grey",
                                    queries.get_condensed_unit_name(line["unit"], self.unit_library), callback)
            self._add_bar("LINE", line, x_offset=offset)

    def _add_unit_row(self, unit_name, btn_color, x_offset=0):
        has_line = any(line["unit"] == unit_name for line in self._owner_data().get("production", []))
        editable = self._can_edit() and not has_line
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
        spectator_locked = self._spectator_locked()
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
        p_data = self.map_screen.world.nation_data.get(self._owner())
        owner_valid = p_data is not None

        custom_units = p_data.get("custom_production_units", []) if owner_valid else []
        valid_custom_units = [u for u in custom_units if u in self.unit_library and queries.is_unit_unlocked(u, research, context=self.map_screen)]
        if owner_valid and valid_custom_units != custom_units:
            p_data["custom_production_units"] = valid_custom_units
        custom_units = valid_custom_units

        if not owner_valid or self._spectator_locked():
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

    # --- Deployment tab ---

    def _add_stockpile_rows(self):
        """One row per stockpiled unit type; its button deploys one here."""
        stockpile = self._owner_data().get("stockpile", {})
        units = sorted((unit for unit, amount in stockpile.items() if amount >= 1 and unit in self.unit_library),
                       key=self._unit_speed_sort_key)
        if not units:
            self._add_scroll_button(LIST_X, self._list_y, "grey", "No Equipment", _no_action)
            self._add_bar("NOTE", {"text": "Production lines fill the stockpile."})
        for unit in units:
            error = queries.deployment_error(self.map_screen, self._owner(), self.target_province, unit)
            editable = self._can_edit() and not error
            callback = (lambda n=unit: self.deploy(n)) if self._can_edit() else _no_action
            naval = self.unit_library[unit].get("naval_unit", False)
            self._add_scroll_button(LIST_X, self._list_y, ("blue" if naval else "green") if editable else "grey",
                                    queries.get_condensed_unit_name(unit, self.unit_library), callback)
            self._add_bar("STOCK", {**self.unit_library[unit], "amount": stockpile[unit]})

    # --- Actions ---

    def _act(self, action, *args, feedback=None):
        """Runs a production action for the province's owner and shows the result."""
        try:
            action(self.map_screen, self._owner(), *args)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return
        self.map_screen.invalidate_map_presentation_cache()
        if feedback:
            self.map_screen.show_feedback(feedback)
        self.refresh_ui()

    def start_administration(self, order_type):
        feedback = "Started Coring Territory" if order_type == "CORE" else "Started Core Removal"
        self._act(production_actions.submit_administration, self.target_province, order_type, feedback=feedback)

    def start_construction(self, building):
        self._act(production_actions.queue_construction, self.target_province, building,
                  feedback=f"Queued {building}")

    def add_line(self, unit_name):
        label = queries.get_unit_display_name(unit_name, self.unit_library)
        self._act(production_actions.add_production_line, unit_name, feedback=f"Production line: {label}")

    def change_line(self, index, delta):
        lines = self._owner_data().get("production", [])
        if 0 <= index < len(lines):
            self._act(production_actions.set_line_factories, index, lines[index]["factories"] + delta)

    def remove_line(self, index):
        self._act(production_actions.remove_production_line, index, feedback="Production line removed")

    def deploy(self, unit_name):
        label = queries.get_unit_display_name(unit_name, self.unit_library)
        self._act(production_actions.queue_deployment, self.target_province, unit_name,
                  feedback=f"Training: {label}")

    def queue_action(self, action, entry):
        """A click on a queue box row's button."""
        kind, index = entry
        if kind == "construction":
            if action == "top":
                self._act(production_actions.prioritize_construction, index)
            else:
                self._act(production_actions.cancel_construction, index, feedback="Cancelled")
        elif kind == "administration":
            self._act(production_actions.cancel_administration, self.target_province, index,
                      feedback="Cancelled & Refunded")
        else:
            self._act(production_actions.cancel_deployment, index, feedback="Cancelled & Refunded")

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
        if event.type == pygame.MOUSEWHEEL and QUEUE_RECT.collidepoint(pygame.mouse.get_pos()):
            # draw_chrome keeps the last rows in view.
            self.queue_first_row = max(0, self.queue_first_row - event.y * QUEUE_SCROLL_ROWS)
            return
        if event.type == pygame.MOUSEWHEEL:
            self.scroll.value += event.y * SCROLL_WHEEL_STEP
            self.enforce_scroll_bounds()

        # Content-drag moves the pane's target (not the displayed scroll_y) so a drag eases in
        # exactly like the wheel does, via the same lerp in update(). refresh=False
        # since update() already repositions every is_scrollable button off
        # base_y + scroll_y each frame -- no need to rebuild the whole list per pixel.
        if self.handle_content_drag(event, refresh=False):
            self.enforce_scroll_bounds()
            return

        if event.type == pygame.MOUSEBUTTONDOWN:
            if self._spectator_locked():
                return

            for rect, action, entry in self.cancel_hitboxes:
                if rect.collidepoint(event.pos):
                    self.queue_action(action, entry)
                    return

    def additional_draw(self, surface):
        if not self.target_province: return

        # Fixed queues + owner resources, drawn first now that the scrolling content
        # below is genuinely clipped to the list pane's content rect instead of needing a
        # chrome layer painted over it afterwards to hide whatever slid behind it.
        self.draw_chrome(surface)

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
        if bar_type == "ADMIN":
            x = draw_time_stat(surface, font, f"{max(1, stats.get('time', 1))}t", x, y, gold)
            x = draw_stat_separator(surface, font, x, y)
            draw_cost_string(surface, font, ((ui_elements.RESOURCE_ICONS["manpower"], stats.get("cost_manpower", 0)),),
                             x, y, gold)
            return
        if bar_type == "BUILDING":
            # Days with a full project's worth of civilian factories on it.
            per_day = c.MAX_FACTORIES_PER_PROJECT * c.CONSTRUCTION_PER_FACTORY
            x = draw_time_stat(surface, font, f"{-(-stats['cost'] // per_day)}d", x, y, gold)
            x = draw_stat_separator(surface, font, x, y)
            x = draw_cost_string(surface, font, ((ui_elements.ICON_CONSTRUCTION, stats["cost"]),), x, y, gold)
            if stats["slots"] is not None:
                x = draw_stat_separator(surface, font, x, y)
                used, total = stats["slots"]
                surface.blit(font.render(f"State slots {used}/{total}", True, BAR_YIELD_COLOR if used < total
                                         else BAR_FULL_COLOR), (x, y))
            return
        if bar_type == "LINE":
            cost = queries.get_unit_cost(stats["unit"], self.map_screen)
            stock = self._owner_data().get("stockpile", {}).get(stats["unit"], 0)
            text = f"{stats['factories']} fac  {round(stats['efficiency'] * 100)}%"
            surface.blit(font.render(text, True, gold), (x, y))
            x = draw_stat_separator(surface, font, x + font.size(text + " ")[0], y)
            x = draw_icon_row(surface, font, "", ((ui_elements.ICON_PRODUCTION,
                                                   f"{queries.format_number(queries.get_line_output(stats))}/day"),),
                              x, y, BAR_YIELD_COLOR, icon_size=16)
            x = draw_stat_separator(surface, font, x, y)
            progress = int(100 * stats["progress"] / cost) if cost else 0
            surface.blit(font.render(f"Next {progress}%   Stock {int(stock)}", True, BAR_STAT_COLOR), (x, y))
            return

        # UNIT and STOCK rows: cost, training time and combat stats.
        if bar_type == "STOCK":
            text = f"x{int(stats['amount'])}"
            surface.blit(font.render(text, True, BAR_YIELD_COLOR), (x, y))
            x = draw_stat_separator(surface, font, x + font.size(text + " ")[0], y)
        x = draw_time_stat(surface, font, f"{max(1, stats.get('training_days', 1))}d", x, y, gold)
        x = draw_stat_separator(surface, font, x, y)
        costs = ((ui_elements.RESOURCE_ICONS["manpower"], stats.get("cost_manpower", 0)),)
        if bar_type == "UNIT":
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

    def draw_chrome(self, surface):
        """The queues, and the owner's resources when they are not the player's."""
        if not self.target_province: return

        owner_nation = self.target_province.get("owner", "Unclaimed")
        if owner_nation != self.map_screen.session.player_country:
            font = fonts.get("normal")
            y = view_mode_buttons.ROW_Y + (c.SIZES["small_square"][1] - font.get_height()) // 2
            resources = queries.get_resource_hud_strings(self.map_screen, include_net=False,
                                                         target_nation=owner_nation)
            x = OWNER_RESOURCES_X
            for text, color in resources:
                rendered = font.render(text, True, color)
                surface.blit(rendered, (x, y))
                x += rendered.get_width() + OWNER_RESOURCES_GAP

        # Draw Queue (Returns hitbox rectangles for the event handler)
        if self.tab == "construction":
            columns = recruit_ui.construction_columns(self.map_screen, self.target_province)
        else:
            columns = recruit_ui.deployment_columns(self.map_screen, self.target_province)
        longest = max(len(entries) for _title, entries in columns)
        self.queue_first_row = min(self.queue_first_row,
                                   max(0, longest - recruit_ui.queue_rows_shown(QUEUE_RECT)))
        self.cancel_hitboxes = recruit_ui.draw_queue_box(surface, columns, QUEUE_RECT, self.queue_first_row)
