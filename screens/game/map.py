# Standard Library & Third Party

import asyncio
import traceback
from datetime import datetime
from types import MappingProxyType

import pygame
import os
import sys

# Add the parent directory (project root) to the Python path so it can find the 'data' module
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Data & Constants
import data.constants as c
from data import queries
from ui.dialogs import pickers
from ui.dialogs import file_exchange
from data.state_access import StateAccess
from data.map import load_map, save_map
from data.platform import LoadingSteps, run_background

# Core Game State & Global UI Elements
from ui.navigation.screen import Screen, dispatch_global_keys
from map_logic.system32 import turn_manager
from screens.game import map_buttons, map_input
# Game Logic & Rendering Submodules
from ui.widgets import ui_elements
from ui import sound_effects
from ui.widgets.ui_elements import Button
from ui.panels import diplomatic_popups, army_panel
from ui.camera.camera_handler import MapCamera
from ui.camera import camera_handler
from map_logic.diplomacy import guarantees, war_actions
from ui.rendering import map_renderer, overlay_renderer, refresh_map
from ui.rendering.font_manager import fonts
from ui.rendering.country_names import update_country_centers as calc_country_centers, refresh_name_text
from screens.setup import player_setup

from ui import dialogs
from ui.panels import sidebar_info
from map_logic.system32 import economy_processor, turn_processor
from map_logic.actions import unit_actions
from ui.information import feedback_text, tooltip, ui_info_popup

MAX_Y_TILT_FACTOR = 0.0 # The maximum compression of the Y axis (0.6 = 60% of original height)


# Map camera and unit-view values. Button layout values are in screens/game/map_buttons.py.
# How far (in screen pixels) to shift the camera left when a province is selected,
# so the orders panel doesn't cover the unit the camera just centered on.
ORDERS_PANEL_CAMERA_X_OFFSET = 0

# Keep the initial country framing just above the strategic compression level:
# ungrouped units remain visible without opening at an overly close zoom.
COUNTRY_FOCUS_UNIT_ZOOM_MARGIN = 0.1

UNIT_VIEW_ANIMATION_MS = 100
# While the clock runs, country labels are redone at most this often.
CENTERS_UPDATE_MS = 1000


class Map(StateAccess, Screen):
    _popup_presentation_revision = None
    _resource_hud_economy_key = None

    # Screens and panels set these on first use. Reads before that get these values.
    unit_view_filter = queries.DEFAULT_UNIT_VIEW_FILTER
    unit_view_bar_collapsed = False
    unit_view_bar_progress = 1.0
    unit_view_bar_offset = 0
    unit_view_animation_start = None
    unit_view_animation_from = 1.0
    btn_unit_view_toggle = None
    _ignore_left_until_release = False
    _ignore_right_until_release = False
    _unit_roster_cache = None
    partial_visible_provinces = None
    extreme_hidden_provinces = frozenset()
    compact_army_unit_object_ids = frozenset()
    country_action_buttons = ()
    ai_response_images = MappingProxyType({})
    unit_view_buttons = MappingProxyType({})
    deal_drafts = None
    hovered_combat_bubble = None
    strategic_unit_fade_states = None
    army_custom_symbol_state = None
    army_panel_visible_in_orders = False
    army_order_editor = None
    _front_lines_cache = None
    _army_bar_right_click_active = False
    sidebar_scroll_max = 0
    diplomatic_scroll_max = 0
    viewing_research_country = ""
    viewing_focus_country = ""
    viewing_research_mode = "VIEW"
    _viewport_scale_cache = None
    # The docked panel (ui/panels/dock.py): the tab chosen, and whether it shows
    # the player's own country while no province is selected.
    dock_tab = "PROVINCE"
    dock_own_country = False
    system_menu_open = False
    system_menu_rect = None
    _hover_glow_scale_cache = None
    _badge_state_cache = None
    _province_sidebar = None

    def refresh_ui(self):
        # Screen can refresh during construction before Map has a selection.
        province = getattr(self, "selected_province", None)
        if province is not None:
            sidebar_info.prepare_province_sidebar(self, province)
            ui_info_popup.prepare_relation_indicators(self)

    def on_enter(self, app, previous):
        self.refresh_ui()
        self._resource_hud_economy_key = None
        self._refresh_resource_hud_economy()

    def _refresh_resource_hud_economy(self):
        if self.session.player_country not in self.world.nation_data:
            self.econ_cache = None
            self._resource_hud_economy_key = None
            return
        key = (self.session.player_country, self.world.time_manager.total_turns, self._economy_revision)
        if key != self._resource_hud_economy_key:
            self.econ_cache = queries.get_economy_projections(self.session.player_country, self.world.map_data, self.world.nation_data, context=self)
            self._resource_hud_economy_key = key

    def __init__(self, load_path, is_scenario=False, history_turn=None):
        for _ in self._initialize_steps(load_path, is_scenario, history_turn):
            pass

    @classmethod
    def loading_steps(cls, **settings):
        """Return the completed map after yielding its loading stages."""
        game_map = cls.__new__(cls)
        return LoadingSteps(game_map._load_steps(**settings), cls.loading_step_count(**settings))

    @classmethod
    def loading_step_count(cls, *, load_path, **settings):
        # Initialization, map controls, game controls, country labels, and economy.
        setup_stages = 5
        # A map opens in the political mode, so only the daily layers are drawn.
        return (setup_stages + len(cls.DAILY_MAP_LAYERS)
                + load_map.map_asset_loading_step_count(load_path))

    def _load_steps(self, **settings):
        yield from self._initialize_steps(**settings)
        return self

    def _initialize_steps(self, load_path, is_scenario=False, history_turn=None):
        yield "Preparing Map..."
        super().__init__()
        self.presentation_enabled = True

        self.history_turn = history_turn
        self._init_session_state()
        self._init_view_mode(load_path, is_scenario)

        # --- 2. Data Loading ---
        yield from load_map.load_map_asset_steps(self, load_path)

        yield "Preparing Map Controls..."
        self._init_ui_layout()
        self._init_selection_state()

        self.relations_map = self.id_map.copy()
        self.factions_map = self.id_map.copy()
        self.states_map = self.id_map.copy()
        self.faction_territories_map = self.id_map.copy()

        # --- 4. REFRESH MAPS ---
        # Only the layers on screen; the others are drawn the first time they
        # are shown (rebuild_stale_map_layers).
        layers = self._shown_map_layers()
        self.stale_map_layers.update(set(self.ALL_MAP_LAYERS) - set(layers))
        for layer in layers:
            yield f"Rendering {layer.replace('_', ' ').title()} Map..."
            self.refresh_map_layers(layer)

        yield "Preparing Game Controls..."
        self.playable_interesting_countries = queries.playable_interesting_countries(
            self.world.scenario_metadata.get("interesting_countries", []),
            self.world.map_data, self.world.nation_data) if self.session.selection_mode else []
        map_buttons.render_buttons(self)

        # A loaded save may have been written immediately before a faction join
        # or war was resolved. Reconcile once on load so its UI never advertises
        # a guarantee or military-access grant that is no longer valid.
        guarantees.reconcile(self.world.nation_data)
        war_actions.reconcile_military_access(self.world.nation_data)

        yield "Preparing Country Labels..."
        self.update_country_centers()

        # --- 5. INITIALIZE INCOME ---
        # Provide 1 turn of simulated income so nations don't spawn with 0 resources
        yield "Preparing Economy..."
        economy_processor.initialize_income(self)
        # Build unit membership after loading, before any planning-frame draw.
        overlay_renderer._unit_render_index(self)

    def _init_session_state(self):
        self.scroll_state("country_actions").content_rect = None
        self.scroll_state("country_actions").value = 0
        self.country_actions_scroll_max = 0

       # --- UI DISPLAY OVERRIDES ---
        # The map modes, unit filters and system menu, hidden behind screens drawn over the map.
        self.hide_hud = False
        # Separate from hide_hud so map-layered panels can suppress only
        # the top-left flag without also removing the date.
        self.hide_flag = False
        self.hide_tooltip = False
        self.hide_resource_hud = False
        # Presentation only: saves never persist it.
        self.unit_view_filter = queries.DEFAULT_UNIT_VIEW_FILTER
        self.unit_view_bar_collapsed = False
        self.unit_view_bar_progress = 1.0
        self.unit_view_bar_offset = 0
        self.unit_view_animation_start = None
        self.unit_view_animation_from = 1.0
        self.centers_need_update = False
        self._centers_updated_at = 0
        self.error_copied = False

        # --- BACKGROUND PROCESSING FLAGS ---
        self.session.ai_is_thinking = False
        self.session.is_refreshing = False
        self.session.is_saving = False
        self.session.progress["save"].completed = 0
        self.session.progress["save"].total = 5
        self.session.thread_error = None

        # --- REAL-TIME CLOCK ---
        self.session.clock_paused = True
        self.session.day_running = False
        self.session.day_done = False
        self.session.world_busy = False
        self.session.hours_unshown = None
        # Clicks and key presses held back while a day changes the world.
        self.held_events = []
        # Map layers not redrawn since the world last changed (see rebuild_map_layers_after_day).
        self.stale_map_layers = set()

        # --- MULTI-TURN FLAGS ---
        self.session.multi_turn_processing_complete = False
        self.session.progress["multi_turns"].total = 0
        self.session.progress["multi_turns"].completed = 0
        self.session.multi_turn_abort_requested = False

        # --- NEW PROGRESS BAR TRACKERS ---
        self.session.loading_status_text = "Waiting..."
        self.session.progress["proactive_tasks"].total = 0
        self.session.progress["proactive_tasks"].completed = 0
        self.session.progress["movement_tasks"].total = 0
        self.session.progress["movement_tasks"].completed = 0
        # Each AI nation's menu of legal moves, held between the proactive
        # pass that builds it and the director pass that picks from it.
        self.session.progress["responsive_tasks"].total = 0
        self.session.progress["responsive_tasks"].completed = 0
        self.diplomatic_popups = []

        # Per-turn AI map snapshot (map_logic/ai/ai_world.py). Only ever set
        # while the AI passes of a day are running; None the rest of the
        # time, which is what stops anything reading last turn's answers.
        self.ai_world = None

        # Initialize variables previously hidden by getattr
        self.fog_map = None
        # Transient surfaces keyed by their resolved pixel inputs. Refreshes
        # reuse unchanged layers; saves omit these.
        self._map_surface_cache = {}
        self._fog_surface_cache = None
        self._relations_viewpoint = None
        self._relations_hovered_province = None
        self._relations_scores = {}
        self.visible_provinces = None

        # --- NEW REFRESH TRACKERS ---
        self.session.progress["refresh_tasks"].total = 0
        self.session.progress["refresh_tasks"].completed = 0
        self.loading_spinner_angle = 0

        # Country selection keeps country names visible, but still shows units
        # so the player can assess the nation they are about to command.
        self.show_country_names = True

    def _init_view_mode(self, load_path, is_scenario):
        # --- 1. Basic State Variables ---
        self.camera_tilt_slider_val = 0.0 # Starts fully top-down
        self.session.selection_mode = is_scenario
        self.pending_selection = None
        self.session.player_country = "None"

        self.secondary_modes = ["UNITS", "ECONOMY", "BLANK"]
        self.sec_idx = 0
        self.secondary_mode = self.secondary_modes[2]

        self.base_layer = "POLITICAL"
        self.load_path = load_path

        if self.session.selection_mode:
            self.set_country_selection_view_defaults()
        elif self.load_path:
            # A resumed game is already operational; it should not reopen in
            # the country-selection presentation.
            self.set_play_view_defaults()

        self.session.viewing_ai_moves = False

    def _init_ui_layout(self):
        # --- 3. Visuals & UI Setup ---
        self.bg_color = (20, 20, 20)
        self.font = fonts.get("normal")
        self.small_font = fonts.get("tiny")

        self.top_ui_height = c.TOP_UI_HEIGHT
        self.total_ui_h = c.TOTAL_UI_HEIGHT

        self.top_bar_rect = pygame.Rect(0, 0, c.SCREEN_WIDTH, self.top_ui_height)

        self.world.map_w, self.world.map_h = self.id_map.get_size()
        self.min_zoom = (c.SCREEN_HEIGHT - self.total_ui_h) / self.world.map_h
        self.camera = MapCamera(self.min_zoom)
        if self.load_path and not self.session.selection_mode:
            self.focus_camera_on_country(self.session.player_country)

        self.active_map = self.political_map if self.base_layer == "POLITICAL" else self.terrain_map
        self.map_mode = self.base_layer

    def _init_selection_state(self):
        self.selected_province = self.hovered_province = self.last_hovered_id = None
        self._tooltip_building_stamp = None
        self._tooltip_building_yields = []
        self._tooltip_tile_yields = None
        self._tooltip_tile_is_core = True
        self._tooltip_output_multiplier = 1.0
        self._relation_indicator_cache = None
        self.hover_glow_surf = self.hover_glow_rect = None
        self.hovered_unit_stack = None
        # Map-unit selection is presentation state only. Unit dictionaries
        # remain the persisted source of truth; object identities are stable
        # for this map instance and are deliberately discarded on snapshots.
        self.selected_unit_ids = set()
        self.unit_stack_hitboxes = []
        self.unit_hover_hitboxes = []
        # Presentation-derived data is valid only until an explicit state or
        # order boundary.  Render helpers use this revision instead of
        # re-running simulations on every planning frame.
        self._presentation_cache_revision = 0
        # The top bar's economy is redone when this changes: once a day and
        # after player actions, not with every hour's unit movement.
        self._economy_revision = 0
        self._combat_bubble_records_cache = None
        self._combat_unit_view_cache = None
        self._unit_render_index_cache = None
        self._unit_roster_cache = {}
        self._selected_records_cache = None
        self.unit_selection_drag = None
        self.army_group_transition_states = {}
        # Army-card editing is local UI state like selection.  The edited
        # record itself still lives in nation_data and is saved/synchronized.
        self.army_editor_state = None
        self.unassigned_army_card = None
        self.unassigned_army_country = None
        self._ignore_left_until_release = False
        self._ignore_right_until_release = False
        self._unit_selection_player = self.session.player_country
        self.feedback_text = ""
        self.feedback_timer = 0

    def draw_clean_map_background(self, surface, top_hud=False):
        """Temporarily hides UI elements and province selection to draw a clean map background.

        top_hud keeps the flag and resources in the top bar, for the menu panels
        docked beside the map (DockedPanelScreen).
        """
        temp_prov = self.selected_province
        self.selected_province = None

        temp_own_country = self.dock_own_country
        self.dock_own_country = False

        # Save previous states to be completely safe
        prev_hud = self.hide_hud
        prev_tooltip = self.hide_tooltip
        prev_resources = self.hide_resource_hud
        prev_flag = self.hide_flag

        self.hide_hud = True
        self.hide_tooltip = True
        # Screens drawn over the map are not about the player's own country.
        self.hide_resource_hud = not top_hud
        self.hide_flag = not top_hud

        self.additional_draw(surface)

        # Restore original states
        self.hide_flag = prev_flag
        self.hide_hud = prev_hud
        self.hide_tooltip = prev_tooltip
        self.hide_resource_hud = prev_resources
        self.selected_province = temp_prov
        self.dock_own_country = temp_own_country

    # --- Properties ---
    @property
    def player_manpower(self):
        return self.world.nation_data.get(self.session.player_country, {}).get("manpower", 0)
    @player_manpower.setter
    def player_manpower(self, value):
        if self.session.player_country in self.world.nation_data: self.world.nation_data[self.session.player_country]["manpower"] = value

    @property
    def player_materials(self):
        return self.world.nation_data.get(self.session.player_country, {}).get("materials", 0)

    @property
    def player_fuel(self):
        return self.world.nation_data.get(self.session.player_country, {}).get("fuel", 0)

    def set_camera_tilt(self, val):
        """Callback for the manual camera tilt slider."""
        self.camera_tilt_slider_val = val

        # Grab the old tilt before we update it to calculate the difference
        old_tilt = self.camera.manual_tilt_factor
        new_tilt = 1.0 - (val * (1.0 - MAX_Y_TILT_FACTOR))

        # Failsafe to prevent division by zero
        if old_tilt == 0: old_tilt = 0.001
        if new_tilt == 0: new_tilt = 0.001

        # --- NEW: Anchor the compression to the center of the camera ---
        # Find the pixel center of the playable view area (excluding UI bars)
        view_h = c.SCREEN_HEIGHT - self.total_ui_h
        screen_center_y = view_h / 2.0

        # Shift the camera Y position to perfectly compensate for the scale change,
        # keeping the exact same world coordinate centered on your screen.
        self.camera.pos.y += (screen_center_y / self.camera.zoom) * ((1.0 / old_tilt) - (1.0 / new_tilt))

        # Sync the target position so the smooth-pan lerp doesn't aggressively snap it back
        self.camera.target_pos.y = self.camera.pos.y

        # Apply the new tilt
        self.camera.manual_tilt_factor = new_tilt

        # Flag the label centers for an update because tilting the world compresses
        # the visual space, shifting where country names need to physically render.
        self.centers_need_update = True

    # --- Toggles & View Modes ---
    def toggle_country_names(self):
        self.show_country_names = not self.show_country_names
        self.show_feedback(f"Country Names: {'ON' if self.show_country_names else 'OFF'}")

    def set_view_mode(self, mode):
        now = pygame.time.get_ticks()
        self._advance_unit_view_animation(now)
        previous_target = self._unit_view_bar_target()
        self.secondary_mode = mode
        if self._unit_view_bar_target() != previous_target:
            self._start_unit_view_animation(now)
        tooltip.prepare_building_yields(self)
        self.show_feedback(f"View: {mode}")

    def _unit_view_bar_target(self):
        """Keep manual collapse separate from automatic hiding outside Units view."""
        return float(self.secondary_mode == "UNITS" and not self.unit_view_bar_collapsed)

    def toggle_unit_view_bar(self):
        """Hide or show the filter strip without changing the selected filter."""
        now = pygame.time.get_ticks()
        self._advance_unit_view_animation(now)
        self.unit_view_bar_collapsed = not self.unit_view_bar_collapsed
        self._start_unit_view_animation(now)
        map_buttons.update_button_states(self)

    def _start_unit_view_animation(self, now):
        """Start or reverse the strip from its current position."""
        self.unit_view_animation_from = self.unit_view_bar_progress
        target = self._unit_view_bar_target()
        self.unit_view_animation_start = now if self.unit_view_bar_progress != target else None
        # A moving control must not retain a pending mouse press.
        for button in self.unit_view_buttons.values():
            button.is_pressed = False

    def _advance_unit_view_animation(self, now=None):
        """Advance the local strip animation without changing game state."""
        if self.unit_view_animation_start is None:
            return
        if now is None:
            now = pygame.time.get_ticks()
        elapsed = max(0, now - self.unit_view_animation_start)
        fraction = min(1.0, elapsed / UNIT_VIEW_ANIMATION_MS)
        target = self._unit_view_bar_target()
        self.unit_view_bar_progress = (self.unit_view_animation_from
                                       + (target - self.unit_view_animation_from) * fraction)
        if fraction >= 1.0:
            self.unit_view_animation_start = None

    def set_unit_view_filter(self, view_filter):
        """Switch the local unit overlay without changing any world state."""
        if view_filter not in queries.UNIT_VIEW_FILTERS:
            raise ValueError(f"Unknown unit view filter: {view_filter}")
        if view_filter != self.unit_view_filter:
            self.unit_view_filter = view_filter
            self._unit_render_index_cache = None
            self._combat_unit_view_cache = None
            # Hidden selections and an old compression animation must not
            # keep issuing orders or drawing units from the previous filter.
            self.clear_map_unit_selection()
            self.army_group_transition_states.clear()
            self.unit_stack_hitboxes = []
            self.unit_hover_hitboxes = []
            self.hovered_unit_stack = None
            overlay_renderer._unit_render_index(self)
        map_buttons.update_button_states(self)

    def set_play_view_defaults(self):
        """Apply the player-facing map view after country selection finishes."""
        self.sec_idx = self.secondary_modes.index("UNITS")
        self.secondary_mode = "UNITS"
        self.show_country_names = False

    def set_country_selection_view_defaults(self):
        """Apply the strategic country-picker's uncluttered political view."""
        self.sec_idx = self.secondary_modes.index("BLANK")
        self.secondary_mode = "BLANK"
        self.show_country_names = True

    def focus_camera_on_country(self, country_id, animate=False):
        """Frame a country's core-territory center at the unit-visible zoom."""
        center = queries.get_country_map_center(
            country_id, self.world.map_data, self.world.loop_map, self.world.map_w)
        if center is None:
            return False

        self.focus_camera_on_position(center, animate)
        return True

    def focus_camera_on_position(self, center, animate=False):
        """Frame a world position at the unit-visible zoom."""
        target_zoom = max(
            self.min_zoom,
            min(c.MAX_CAMERA_ZOOM,
                overlay_renderer.ARMY_GROUP_ICON_MAX_ZOOM + COUNTRY_FOCUS_UNIT_ZOOM_MARGIN),
        )
        camera_handler.focus_camera_on_position(
            self.camera, center, c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
            self.total_ui_h, target_zoom, animate)

    def focus_camera_on_army(self, records):
        """Frame an explicitly selected army at the centre of its live units."""
        center = queries.get_average_province_center(
            [province for _unit, province in records], self.world.loop_map, self.world.map_w)
        if center is None:
            return False
        camera_handler.center_camera_on_province(
            self.camera, center, c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
            self.total_ui_h, x_offset=ORDERS_PANEL_CAMERA_X_OFFSET)
        return True

    def trigger_multi_turn(self):
        if self.world.time_manager.campaign_ended:
            return

        def on_turns(turns):
            if turns:
                self.session.clock_paused = True
                self.session.progress["multi_turns"].total = turns
                self.session.progress["multi_turns"].completed = 0
                self.session.multi_turn_abort_requested = False
                self.session.ai_is_thinking = True
                self.session.loading_status_text = f"Skipping {turns} Turns..."
                run_background(self._run_multi_turn_thread, turns)

        dialogs.ask_integer("Process Multiple Turns", "How many turns to process at once?",
                                   on_turns, minvalue=1, maxvalue=5000)

    async def _run_multi_turn_thread(self, turns):

        try:
            self.session.viewing_ai_moves = True # Prevents PyGame surface edits from background thread
            # The clock's day may still be running; the skip starts after it.
            while self.session.day_running and not self.session.day_done:
                await asyncio.sleep(0.05)

            progress = self.session.progress["multi_turns"]
            time_manager = self.world.time_manager
            for i in range(turns):
                self.session.loading_status_text = f"Processing Turn {i+1}/{turns}..."
                turn_processor.initialize_ai_progress(self, multi_turn=True)

                turn = time_manager.total_turns
                while time_manager.total_turns == turn and not time_manager.campaign_ended:
                    await turn_processor.run_rest_of_day(self)
                progress.completed += 1
                # Extra yield so the multi-turn progress bar (map_renderer.py)
                # gets at least one render between turns even if a turn's own
                # internal phases all happened to resolve without yielding.
                await asyncio.sleep(0)

                # --- ABORT CHECK ---
                # Can't interrupt a turn mid-computation, so the turn that was
                # running when the user clicked Abort finishes normally, and
                # simply becomes the last one processed.
                if self.session.multi_turn_abort_requested or self.world.time_manager.campaign_ended:
                    progress.total = progress.completed
                    break

        except Exception as e:
            self.session.thread_error = traceback.format_exc()
            print(f"MULTI-TURN CRASH CAUGHT:\n{self.session.thread_error}")
        finally:
            self.session.multi_turn_abort_requested = False
            self.session.multi_turn_processing_complete = True

    def update_country_centers(self):
        """Calculates new label centers and text blobs for the map."""
        calc_country_centers(self)
        self.centers_need_update = False
        self._centers_updated_at = pygame.time.get_ticks()

    def refresh_country_labels(self):
        """Day end: new label shapes only when land or cores changed; otherwise
        just the name text, in case a name or faction changed."""
        if self.centers_need_update:
            self.update_country_centers()
        else:
            refresh_name_text(self)

    def set_map_layer(self, layer_name):
        """Unified map layer setter."""
        if layer_name != "RELATIONS":
            self._relations_hovered_province = None
        self.base_layer = layer_name
        self.map_mode = layer_name
        self.rebuild_stale_map_layers(layer_name.lower())
        layer_map = {
            "TERRAIN": self.terrain_map,
            "POLITICAL": self.political_map,
            "RELATIONS": self.relations_map,
            "FACTIONS": self.factions_map,
            "CORES": self.cores_map,
            "STATES": self.states_map,
            "FACTION_TERRITORIES": self.faction_territories_map
        }
        self.active_map = layer_map.get(layer_name, self.political_map)
        map_input.update_relations_hover(self)

        # --- ADDED: Auto-refresh the text blobs when changing map views ---
        self.update_country_centers()

        self.show_feedback(f"Mode: {layer_name.title()}")

    # --- Screen Transitions ---
    def change_state(self, next_state):
        army_panel.cancel_order_editor(self)
        self.next_state, self.done = next_state, True

    def change_state_if_owned(self, next_state, requires_land=False):
        """Only transitions if the player owns the selected province (and optionally if it's land)."""
        if self.selected_province:
            owner = self.selected_province.get("owner")
            # Allow the spectator to bypass ownership checks
            if owner == self.session.player_country or self.session.player_country == "Spectator":
                if requires_land and queries.is_water_province(self.selected_province):
                    return
                self.change_state(next_state)

    def deselect_province(self, feedback=True):
        self.selected_province = None
        self.dock_own_country = False
        self.hovered_province = self.hover_glow_surf = self.last_hovered_id = None
        self._province_sidebar = None
        self.scroll_state("sidebar").content_rect = None
        self._relation_indicator_cache = None
        self.hovered_unit_stack = None
        # Back keys run before queued mouse events. Cancel presses and hide
        # province controls before a later release can use the cleared selection.
        for element in self.elements:
            if isinstance(element, Button):
                element.is_pressed = False
        map_buttons.update_button_states(self)
        if feedback:
            self.show_feedback("Map Unlocked")

    def close_dock(self):
        """The docked panel's close button: deselect, or close the own-country panel."""
        if self.selected_province:
            self.deselect_province()
        else:
            self.dock_own_country = False
            map_buttons.update_button_states(self)

    def toggle_own_country_panel(self):
        """The Diplomacy button and the flag: the player's own country in the docked panel."""
        if self.dock_own_country and not self.selected_province:
            self.dock_own_country = False
        else:
            if self.selected_province:
                self.deselect_province(feedback=False)
            self.dock_own_country = True
        map_buttons.update_button_states(self)

    def save_map_data(self, save_name=None, *, overwrite=False, save_path=None):
        if self.session.is_saving:
            return # Already saving, ignore duplicate clicks
        if save_name is None and save_path is None:
            file_exchange.choose_save_destination(
                os.path.join(c.SAVES_DIR, datetime.now().strftime("%Y-%m-%d_%H-%M-%S")),
                lambda path, replace: self.save_map_data(overwrite=replace, save_path=path),
                game_state=self, title="Save Game", directory=True)
            return
        self.session.is_saving = True
        self.session.loading_status_text = "Saving Game..."
        self.session.progress["save"].completed = 0
        self.session.progress["save"].total = 5

        # Force the loading screen to appear before run_background starts its thread.
        self.draw(pygame.display.get_surface())
        pygame.display.flip()

        run_background(save_map.save_map_data, self, save_name, overwrite=overwrite, save_path=save_path)

    MAP_LAYER_REFRESHERS = {
        "political": refresh_map.refresh_political_map,
        "relations": refresh_map.refresh_relations_map,
        "factions": refresh_map.refresh_factions_map,
        "cores": refresh_map.refresh_cores_map,
        "states": refresh_map.refresh_states_map,
        "faction_territories": refresh_map.refresh_faction_territories_map,
        "fog": refresh_map.refresh_fog_map,
    }
    ALL_MAP_LAYERS = tuple(MAP_LAYER_REFRESHERS)

    def invalidate_map_presentation_cache(self):
        """Discard state-derived map presentation after a player/world change.

        Rendering remains free to position cached pixels as the camera moves,
        but it must not derive combat forecasts or rescale an unchanged map
        layer during a planning turn.  State-changing UI actions and visual
        layer refreshes converge here so their caches cannot drift apart.
        """
        # Lightweight map doubles may not initialize hover presentation state.
        if hasattr(self, "_tooltip_building_stamp"):
            tooltip.prepare_building_yields(self)
        self._economy_revision += 1
        self.invalidate_unit_presentation()
        map_renderer.clear_viewport_scale_cache(self)

        # THIS IS INTENTIONALLY COMMENTED OUT FOR A REASON
        # refreshing the map takes about a second
        # by removing this we can prioritize speed over making the country appear perfect
        # if the player really wants to they can hit the refresh maps button in the top right corner
        # self.refresh_map_layers(*layers)

    def invalidate_unit_presentation(self):
        """The part of invalidate_map_presentation_cache that an hour of battle
        and movement changes: where units stand and how they fare. Building
        yields wait for the day."""
        self._presentation_cache_revision = (
            self._presentation_cache_revision + 1)
        self._combat_bubble_records_cache = None
        self._combat_unit_view_cache = None
        self._unit_render_index_cache = None
        self._unit_roster_cache = {}
        self._province_sidebar = None
        self._front_lines_cache = None
        army_panel.prepare(self)
        # Refresh the inspector with the new turn and fog state.
        if self.selected_province is not None:
            self.refresh_ui()
        # Classification belongs to this state boundary, not the frame loop.
        overlay_renderer._unit_render_index(self)

    def refresh_map_layers(self, *layers):
        """Rebuilds named visual layers in the caller-supplied order.

        Layer names live beside the Map UI that owns their cached surfaces.
        The renderer remains responsible for the actual image construction;
        callers no longer need six nearly identical forwarding methods.
        """
        self.invalidate_map_presentation_cache()
        self.rebuild_map_layers(*layers)

    def rebuild_map_layers(self, *layers):
        """Rebuilds layer images after the caller invalidated presentation once.

        For a sequence of one-layer steps that yield frames between them, such
        as the turn-end refresh: invalidate_map_presentation_cache re-derives
        armies and the selected roster from game state, so running it
        once before the first step gives what running it before every step
        gave. Each step still drops the scaled pixels a frame may have cached
        from the old image.
        """
        map_renderer.clear_viewport_scale_cache(self)
        for layer in layers:
            try:
                self.MAP_LAYER_REFRESHERS[layer](self)
            except KeyError as error:
                raise ValueError(f"Unknown map layer: {layer!r}") from error
            self.stale_map_layers.discard(layer)
        if "fog" in layers and hasattr(self, "_tooltip_building_stamp"):
            tooltip.prepare_building_yields(self)

    # Redrawn after every day, and every hour in which a province changed
    # hands, along with the layer on screen. The other layers are redrawn when
    # they are next shown (rebuild_stale_map_layers).
    DAILY_MAP_LAYERS = ("political", "fog")

    def refresh_after_hour(self, changed_provinces):
        """Show hours of battle and movement. Vision follows the units; the
        other layers only change where provinces changed hands, and
        refresh_map redraws just those parts."""
        self.invalidate_unit_presentation()
        if changed_provinces:
            self.rebuild_map_layers_after_day()
        else:
            self.rebuild_map_layers("fog")

    def _shown_map_layers(self):
        """The daily layers and the one on screen."""
        return [layer for layer in self.ALL_MAP_LAYERS
                if layer in self.DAILY_MAP_LAYERS or layer == self.map_mode.lower()]

    def rebuild_map_layers_after_day(self):
        """Redraw the layers a day changed. Layers whose inputs did not change reuse their cached surface."""
        layers = self._shown_map_layers()
        self.stale_map_layers.update(set(self.ALL_MAP_LAYERS) - set(layers))
        self.rebuild_map_layers(*layers)

    def rebuild_stale_map_layers(self, *layers):
        """Redraw any of these layers that a day left out, before they are shown."""
        stale = [layer for layer in layers if layer in self.stale_map_layers]
        if stale:
            self.rebuild_map_layers(*stale)

    def refresh_diplomacy_maps(self, land=False):
        """Redraw the overlays diplomacy changes; with land, the borders as well."""
        layers = ("relations", "factions", "faction_territories", "fog")
        self.refresh_map_layers(*layers, *(("political", "cores") if land else ()))
        if land:
            self.update_country_centers()

    def refresh_all_maps(self):
        """Unified method to refresh all visual map layers and text at once."""
        # do note that for larger maps this might take over 1000 ms to complete, this is NOT instant by any means
        # TODO: maybe add the ability to ignore certain refresh actions (example: refresh all except for faction territories)
        refresh_map.invalidate_map_surface_cache(self)
        self.refresh_map_layers(*self.ALL_MAP_LAYERS)
        self.update_country_centers()
        self.show_feedback("Maps refreshed!")

    def exit_to_menu(self):
        dialogs.ask_yes_no("Quit to Main Menu?", "Unsaved progress will be lost.",
                           lambda confirmed: self.confirm_exit() if confirmed else self.cancel_exit(),
                           yes_label="Exit", no_label="Stay", destructive=True)

    def cancel_exit(self):
        self.show_feedback("Exit cancelled")

    def confirm_exit(self):
        sound_effects.play_ui_sound("back")
        diplomatic_popups.clear_popups(self)
        self.change_state("MENU")

    def show_feedback(self, text):
        self._bilateral_response_indicator_cache = None
        self.feedback_text, self.feedback_timer = text, pygame.time.get_ticks()
        print(f"[UI EVENT] {text}")

    def additional_events(self, event):
        # Intercept inputs if the game has crashed
        if self.session.thread_error:
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                btn_rect = pygame.Rect(c.SCREEN_WIDTH - 240, c.SCREEN_HEIGHT - 80, 220, 60)
                if btn_rect.collidepoint(event.pos):
                    if pickers.copy_to_clipboard(self.session.thread_error):
                        self.error_copied = True
            return # Block all other map events!

        # Buttons are dispatched before this method, but map tile selection
        # starts on mouse-down whereas Button callbacks fire on mouse-up. Do
        # not let a click on a visible map HUD control (notably the movable
        # Details button) fall through and select the province underneath it.
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            unit_view_buttons = self.unit_view_buttons
            if any(isinstance(element, Button) and element.visible
                   and element.rect.collidepoint(event.pos)
                   and (element not in unit_view_buttons.values()
                        or self.unit_view_bar_rect.collidepoint(event.pos))
                   for element in self.elements):
                return
        map_input.handle_map_events(self, event)

    def touch_map_at(self, position):
        if (self.session.thread_error
                or self.session.is_saving or self.session.ai_is_thinking
                or map_input._map_position_is_on_ui(self, position)
                or army_panel.blocks_map_touch(self, position)):
            return None
        if diplomatic_popups.map_message_popups_visible(self):
            if any(popup.rect.collidepoint(position) for popup in self.diplomatic_popups):
                return None
        if any(element.visible and element.rect.collidepoint(position)
               for element in self.elements if isinstance(element, Button)):
            return None
        return self

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        if self.army_order_editor is not None:
            self.army_order_editor.finish_drag()
        for popup in self.diplomatic_popups:
            popup.is_dragging = False

    # The main loop leaves global keys (Back, Orders, Pause...) to handle_events,
    # so they wait with the other held input (see _hold_input).
    dispatches_global_keys = True

    def _hold_input(self, events):
        """While a day changes the world, hold back the events that could change
        it too, and pass the rest: camera moves, hovering and the clock keys.
        The held events replay in order once the day is done."""
        clock_keys = {queries.get_keybind(action) for action in ("PAUSE", "SPEED_UP", "SPEED_DOWN")}
        if self.session.world_busy:
            passed = []
            for event in events:
                if event.type in (pygame.KEYDOWN, pygame.KEYUP) and event.key in clock_keys:
                    passed.append(event)
                elif event.type in (pygame.MOUSEMOTION, pygame.MOUSEWHEEL) or (
                        event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)
                        and map_input.mouse_button_only_pans(event.button)):
                    passed.append(event)
                else:
                    self.held_events.append(event)
        else:
            passed, self.held_events = self.held_events + list(events), []
        for event in passed:
            if event.type == pygame.KEYDOWN:
                dispatch_global_keys(self, event)
        return passed

    def handle_events(self, events):
        events = self._hold_input(events)
        for event in events:
            if self.army_order_editor is None:
                map_input.resolve_map_mouse_gesture_conflict(self, event)
            # A click outside the open system menu, or its Menu button, closes it.
            if (self.system_menu_open and event.type == pygame.MOUSEBUTTONDOWN
                    and not self.btn_system_menu.rect.collidepoint(event.pos)
                    and not (self.system_menu_rect and self.system_menu_rect.collidepoint(event.pos))):
                self.system_menu_open = False
                map_buttons.update_button_states(self)
            if army_panel.handle_event(self, event):
                continue
            toggle = self.btn_unit_view_toggle
            if toggle is not None and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                release = event.type == pygame.MOUSEBUTTONUP and event.button == 1 and toggle.is_pressed
                if release or (toggle.visible and toggle.rect.collidepoint(event.pos)):
                    # A moving button must consume its release, even if the pointer leaves it.
                    if toggle.visible:
                        toggle.handle_event(event)
                    else:
                        toggle.is_pressed = False
                    continue
            super().handle_events([event])

    # --- Map-level unit selection and movement ---------------------------------

    def can_select_map_units(self):
        if (self.session.selection_mode or self.session.viewing_ai_moves
                or self.session.ai_is_thinking or self.session.player_country in (
                    "None", "Spectator")):
            return False
        return True

    def is_unit_selected(self, unit):
        selected = self.selected_unit_ids
        # ``id(unit)`` remains accepted for lightweight legacy test doubles,
        # while live maps use the persistent identity introduced for armies.
        return unit.get("unit_id") in selected or id(unit) in selected

    def clear_map_unit_selection(self):
        self.selected_unit_ids.clear()
        self.unit_selection_drag = None

    def deselect_map_units(self, units):
        """Remove specific stacks without disturbing selections elsewhere."""
        for unit in units:
            self.selected_unit_ids.discard(unit.get("unit_id"))
            self.selected_unit_ids.discard(id(unit))

    def select_map_units(self, units, additive=False, *, sound_kind="select_unit"):
        """Select commandable units represented by one or more visible stacks."""
        if not self.can_select_map_units():
            return
        previous_selection = self.selected_unit_ids.copy()
        eligible = [unit for unit in units if unit.get("owner") == self.session.player_country]
        if not additive:
            self.selected_unit_ids.clear()
        queries.ensure_unit_ids(self.world.map_data)
        self.selected_unit_ids.update(unit["unit_id"] for unit in eligible)
        if eligible and self.selected_unit_ids != previous_selection and sound_kind is not None:
            sound_effects.play_ui_sound(sound_kind)
        self.show_feedback(f"{len(self.selected_unit_ids)} unit{'s' if len(self.selected_unit_ids) != 1 else ''} selected")

    def click_select_map_units(self, units, additive=False):
        """Apply the shared plain-click/Shift-click unit-selection convention.

        A plain click on a member of a larger selection focuses that member,
        while a plain click on the only selected unit deselects it. Shift-click
        adds units without disturbing the current selection, matching HOI4's
        individual division-selection behavior.
        """
        if not self.can_select_map_units():
            return False
        eligible = [unit for unit in units if unit.get("owner") == self.session.player_country]
        if not eligible:
            return False

        target_is_selected = all(self.is_unit_selected(unit) for unit in eligible)
        target_objects = {id(unit) for unit in eligible}
        has_other_selected = any(
            id(unit) not in target_objects
            for unit, _province in self.selected_unit_records())
        if additive:
            self.select_map_units(eligible, additive=True)
        elif target_is_selected and has_other_selected:
            self.select_map_units(eligible)
        elif target_is_selected:
            self.deselect_map_units(eligible)
        else:
            self.select_map_units(eligible)
        return all(self.is_unit_selected(unit) for unit in eligible)

    def selected_unit_records(self):
        """Return selected units with their current provinces, pruning stale IDs.

        The army bar asks every frame, so the scan is kept until the units
        (the presentation revision) or the selection change.
        """
        key = (self._presentation_cache_revision, self.session.player_country,
               frozenset(self.selected_unit_ids))
        if self._selected_records_cache is not None and self._selected_records_cache[0] == key:
            return list(self._selected_records_cache[1])
        records, live_ids = [], set()
        for province in self.world.map_data.values():
            for unit in province.get("units", []):
                unit_id = unit.get("unit_id")
                legacy_id = id(unit)
                if unit_id in self.selected_unit_ids or legacy_id in self.selected_unit_ids:
                    live_ids.update((unit_id, legacy_id))
                    if unit.get("owner") == self.session.player_country:
                        records.append((unit, province))
        self.selected_unit_ids.intersection_update(live_ids)
        self._selected_records_cache = ((self._presentation_cache_revision, self.session.player_country,
                                         frozenset(self.selected_unit_ids)), records)
        return list(records)

    def issue_selected_move_orders(self, destination, append=False):
        """Atomically give every selected unit its own route to a destination."""
        if not self.can_select_map_units() or not destination:
            return False
        records = self.selected_unit_records()
        if not records:
            return False
        try:
            choices = queries.plan_unit_move_orders(self, records, destination, append)
        except ValueError as exc:
            self.show_feedback(str(exc))
            return False
        unit_actions.apply_batch(self, self.session.player_country, choices)
        self.invalidate_map_presentation_cache()
        self.show_feedback(f"{len(choices)} unit{'s' if len(choices) != 1 else ''} routed to province {destination['id']}")
        return True

    def selected_map_unit_ids(self):
        """Persistent IDs for the currently commandable selection."""
        return [unit["unit_id"] for unit, _province in self.selected_unit_records()
                if isinstance(unit.get("unit_id"), str)]

    def create_army_from_selection(self):
        if not self.can_select_map_units():
            return None
        army = queries.create_army(self.session.player_country, self.selected_map_unit_ids(),
                                   self.world.nation_data, self.world.map_data)
        if army:
            sound_effects.play_ui_sound("create_army")
            self.invalidate_map_presentation_cache()
            self.show_feedback(f"Created {army['name']}")
        return army

    def assign_selection_to_army(self, army_id):
        if not self.can_select_map_units():
            return False
        changed = queries.assign_units_to_army(
            self.session.player_country, army_id, self.selected_map_unit_ids(),
            self.world.nation_data, self.world.map_data)
        if changed:
            self.invalidate_map_presentation_cache()
            self.show_feedback("Selected units assigned to army")
        return changed

    def ungroup_selection(self):
        if not self.can_select_map_units():
            return False
        changed = queries.ungroup_units(self.session.player_country,
                                        self.selected_map_unit_ids(),
                                        self.world.nation_data, self.world.map_data)
        if changed:
            self.invalidate_map_presentation_cache()
            self.show_feedback("Selected units removed from their armies")
        return changed

    def select_army(self, army_id, open_orders=True):
        """Select all live members of one army, optionally opening Orders."""
        if not self.can_select_map_units():
            return False
        if army_id == c.UNASSIGNED_ARMY_ID:
            army = queries.get_unassigned_army(self.session.player_country, self.world.nation_data, self.world.map_data)
        else:
            armies = queries.get_armies(self.session.player_country, self.world.nation_data, self.world.map_data)
            army = next((item for item in armies if item.get("id") == army_id), None)
        if army is None:
            return False
        records_by_id = {
            unit.get("unit_id"): (unit, province)
            for province in self.world.map_data.values()
            for unit in province.get("units", [])
            if unit.get("owner") == self.session.player_country
        }
        records = [records_by_id[unit_id] for unit_id in army.get("unit_ids", [])
                   if unit_id in records_by_id]
        if not records:
            queries.normalize_armies(self.world.nation_data, self.world.map_data)
            return False
        self.select_map_units([unit for unit, _province in records])
        self.selected_province = records[0][1]
        self.refresh_ui()
        self.focus_camera_on_army(records)
        if open_orders:
            self._orders_return_to_province_menu = False
            self.change_state(map_input.orders_state(self))
        return True

    def open_orders_for_unit_stack(self, province, units, return_to_province_menu=False):
        """Open Orders around a clicked stack without losing map selection."""
        self.select_map_units(units)
        self.selected_province = province
        self._orders_return_to_province_menu = return_to_province_menu
        self.change_state(map_input.orders_state(self))

    def handle_back_key(self):
        """Back closes what is open; with nothing open it opens the system menu, as Esc does in HoI4."""
        if army_panel.cancel_order_editor(self):
            sound_effects.play_ui_sound("back")
            return
        if self.pending_selection:
            player_setup.cancel_selection(self)
            return
        if self.session.selection_mode:
            return
        sound_effects.play_ui_sound("back")
        if self.system_menu_open:
            self.system_menu_open = False
            map_buttons.update_button_states(self)
        elif self.selected_province or self.dock_own_country:
            self.close_dock()
        else:
            self.system_menu_open = True
            map_buttons.update_button_states(self)

    def handle_orders_key(self):
        """Q. Sets the view mode to Units, same as clicking that button; also
        jumps straight into Orders or Battle for the selected tile when the
        Keybinds screen's "change screen with this keybind" toggle is on for
        this key -- independent of Classic/Preemptive map navigation, see
        screens.game.map_input.handle_view_mode_keybind.

        Not gated on owning anything here: both screens read a province you have
        no units in, and refuse to edit units you do not command.
        """
        if self.session.selection_mode:
            return
        map_input.handle_view_mode_keybind(self, "UNITS", "ORDERS")

    def handle_pause_key(self):
        turn_manager.toggle_pause(self)
        map_buttons.update_button_states(self)

    def handle_speed_key(self, step):
        turn_manager.change_speed(self, step)
        map_buttons.update_button_states(self)

    def handle_economy_key(self):
        """W. Sets the view mode to Economy, same as clicking that button;
        also jumps straight into Production for the selected tile when the
        Keybinds screen's "change screen with this keybind" toggle is on for
        this key -- see handle_orders_key.
        """
        if self.session.selection_mode:
            return
        map_input.handle_view_mode_keybind(self, "ECONOMY", "ECONOMY")

    def draw_background(self, surface):
        # Recomputed here (not just in update()) so callers that draw this
        # background without running Map_Screen.update() first -- Orders_Screen,
        # MapOverlayScreen (claims/peace/trade/nation creation) -- still get a live,
        # zoom-responsive color instead of a stale one. The shared renderer
        # anchors the sky and optional water reflection to the map camera.
        self.bg_color = camera_handler.get_dynamic_ocean_color(self.camera, self.min_zoom)
        map_renderer.draw_map_background(self, surface, self.bg_color)

    def additional_draw(self, surface):
        map_renderer.draw_map_screen(self, surface)
        if self.unit_selection_drag:
            start = self.unit_selection_drag["start"]
            current = self.unit_selection_drag["current"]
            rect = pygame.Rect(start, (current[0] - start[0], current[1] - start[1]))
            rect.normalize()
            pygame.draw.rect(surface, (220, 210, 80), rect, 2)
            shade = pygame.Surface(rect.size, pygame.SRCALPHA)
            shade.fill((220, 210, 80, 35))
            surface.blit(shade, rect.topleft)

    def draw_elements(self, surface):
        """Draw country actions in their own clipped, scrollable HUD pane."""
        country_actions = set(self.country_action_buttons)
        unit_view_buttons = set(self.unit_view_buttons.values())
        for element in self.elements:
            if element not in country_actions:
                if element in unit_view_buttons:
                    old_clip = surface.get_clip()
                    surface.set_clip(old_clip.clip(self.unit_view_bar_rect))
                    element.draw(surface)
                    surface.set_clip(old_clip)
                else:
                    element.draw(surface)

        visible_actions = [button for button in country_actions if button.visible]
        if not visible_actions:
            return

        map_buttons.layout_country_action_buttons(self)
        old_clip = surface.get_clip()
        surface.set_clip(self.scroll_state("country_actions").content_rect)
        for button in country_actions:
            button.draw(surface)
        surface.set_clip(old_clip)

        if self.country_actions_scroll_max > 0:
            rect = self.scroll_state("country_actions").content_rect
            track = pygame.Rect(rect.right - 10, rect.y, 8, rect.height)
            handle_h = max(30, int(rect.height * rect.height /
                                   (rect.height + self.country_actions_scroll_max)))
            travel = rect.height - handle_h
            ratio = self.scroll_state("country_actions").value / self.country_actions_scroll_max
            handle = pygame.Rect(rect.right - 10, rect.y + int(travel * ratio), 8, handle_h)
            ui_elements.draw_slider(surface, track, handle)

    def draw(self, surface):
        super().draw(surface)
        if not (self.session.viewing_ai_moves
                or self.session.ai_is_thinking or self.session.is_refreshing or self.session.is_saving):
            ui_info_popup.draw_relation_indicators(self, surface)
            if self.selected_province and not self.hide_tooltip:
                map_buttons.draw_bilateral_response_tooltip(self, surface)

        army_panel.draw(self, surface)

        diplomatic_popups.draw(self, surface)

        if self.session.thread_error:
            surface.fill((150, 0, 0))
            title = fonts.get("heading1").render("FATAL THREAD ERROR", True, (255, 255, 255))
            surface.blit(title, (20, 20))
            y_offset = 80
            for line in self.session.thread_error.split('\n'):
                surface.blit(fonts.get("small").render(line, True, (255, 200, 200)), (20, y_offset))
                y_offset += 25

            # Draw Copy Button
            btn_rect = pygame.Rect(c.SCREEN_WIDTH - 240, c.SCREEN_HEIGHT - 80, 220, 60)
            mx, my = pygame.mouse.get_pos()

            # Hover effect
            color = (200, 50, 50) if btn_rect.collidepoint(mx, my) else (150, 30, 30)

            pygame.draw.rect(surface, color, btn_rect, border_radius=5)
            pygame.draw.rect(surface, (255, 255, 255), btn_rect, 2, border_radius=5)

            btn_txt = fonts.get("button").render("Copy to Clipboard", True, (255, 255, 255))
            surface.blit(btn_txt, btn_txt.get_rect(center=btn_rect.center))

            # Show "Copied!" feedback text above the button
            if self.error_copied:
                copied_txt = fonts.get("small").render("Copied!", True, c.COLOR_SUCCESS_GREEN)
                surface.blit(copied_txt, (btn_rect.centerx - copied_txt.get_width()//2, btn_rect.y - 25))

            return

        feedback_text.draw_feedback(self, surface)

    def update(self):
        self._advance_unit_view_animation()
        if self._unit_selection_player != self.session.player_country:
            self.clear_map_unit_selection()
            self._unit_selection_player = self.session.player_country
        turn_manager.update_clock(self)
        super().update()
        self.camera.update(self, c.SCREEN_HEIGHT)

        # While the clock runs, captures every hour would redo the labels
        # every few frames; once a second is enough to follow them. A day's
        # thread is changing the world, and the day's end redoes them anyway.
        if self.centers_need_update and not self.session.day_running and (
                self.session.clock_paused
                or pygame.time.get_ticks() - self._centers_updated_at >= CENTERS_UPDATE_MS):
            self.update_country_centers()

        # Only spawn popups when the player is fully in control and no day is changing the world
        is_playing = not self.session.viewing_ai_moves and \
                     not self.session.ai_is_thinking and \
                     not self.session.world_busy and \
                     not self.session.selection_mode

        if is_playing:
            self._refresh_resource_hud_economy()

        if (is_playing and not self.session.is_refreshing and self._popup_presentation_revision
                != self._presentation_cache_revision):
            diplomatic_popups.spawn_popups_for_player(self)
            self._popup_presentation_revision = self._presentation_cache_revision
        if is_playing and not self.session.is_refreshing:
            diplomatic_popups.ask_decisions(self)

        if self.session.multi_turn_processing_complete:
            self.session.multi_turn_processing_complete = False
            self.session.progress["multi_turns"].total = 0
            self.session.ai_is_thinking = False

            if self.session.thread_error: return

            self.refresh_map_layers(*self.ALL_MAP_LAYERS)
            self.update_country_centers()

            self.session.viewing_ai_moves = False # Safely unlock PyGame UI rendering

            map_buttons.update_button_states(self)
            self.show_feedback(f"Multi-Turn Processing Complete!")
            return

        self.bg_color = camera_handler.get_dynamic_ocean_color(self.camera, self.min_zoom)
        map_buttons.update_button_states(self)
        map_input.update_relations_hover(self)
