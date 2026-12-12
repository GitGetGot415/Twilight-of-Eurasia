# Standard Library & Third Party

from copy import deepcopy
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
from data.game_state import SessionState, WorldState
from data.settings_io import get_keybind
from data import map_files
from data.platform import LoadingSteps, run_background

# Core Game State & Global UI Elements
from ui.navigation.screen import Screen, dispatch_global_keys
from map_logic.system32 import clock
from screens.game import map_buttons, map_input
# Game Logic & Rendering Submodules
from ui.bars import resource_hud
from ui import sound_effects
from ui.widgets.ui_elements import Button
from ui.panels import diplomatic_popups, army_panel, dock
from ui.camera.camera_handler import MapCamera
from ui.camera import camera_handler
from map_logic.diplomacy import guarantees, war_actions
from ui.rendering import map_renderer, overlay_renderer, province_pixels, refresh_map
from ui.rendering.font_manager import fonts
from ui.rendering.country_names import update_country_centers as calc_country_centers, refresh_name_text
from screens.setup import player_setup

from ui import dialogs
from ui.panels import sidebar_info
from map_logic.actions import unit_actions
from ui.information import feedback_text

MAX_Y_TILT_FACTOR = 0.0 # The maximum compression of the Y axis (0.6 = 60% of original height)


# Map camera and unit-view values. Button layout values are in screens/game/map_buttons.py.
# How far (in screen pixels) to shift the camera left when a province is selected,
# so the orders panel doesn't cover the unit the camera just centered on.
ORDERS_PANEL_CAMERA_X_OFFSET = 0

# Keep direct position focus just above the strategic compression level:
# ungrouped units remain visible without opening at an overly close zoom.
COUNTRY_FOCUS_UNIT_ZOOM_MARGIN = 0.1
COUNTRY_FOCUS_FRAME_FILL = 0.7
COUNTRY_FOCUS_MAX_ZOOM = 6.0

# While the clock runs, country labels are redone at most this often.
CENTERS_UPDATE_MS = 1000


class Map(StateAccess, Screen):
    _popup_presentation_revision = None
    _resource_hud_economy_key = None

    # Screens and panels set these on first use. Reads before that get these values.
    unit_view_filter = queries.DEFAULT_UNIT_VIEW_FILTER
    _ignore_left_until_release = False
    _ignore_right_until_release = False
    partial_visible_provinces = None
    extreme_hidden_provinces = frozenset()
    unit_view_buttons = MappingProxyType({})
    hovered_combat_bubble = None
    army_custom_symbol_state = None
    army_order_editor = None
    _front_lines_cache = None
    _army_bar_right_click_active = False
    _army_card_drag = None
    viewing_research_country = ""
    viewing_research_mode = "VIEW"
    _viewport_scale_cache = None
    construction_overlay = None
    construction_factory_type = None
    economy_map_left = 0
    economy_map_top = 0
    # The country the Diplomacy panel opens on.
    diplomacy_country = None
    selected_state_anchor = None
    system_menu_open = False
    system_menu_rect = None
    menu_row_rect = None
    _badge_state_cache = None
    _province_sidebar = None

    def refresh_ui(self):
        # Screen can refresh during construction before Map has a selection.
        if dock.selection_province(self):
            sidebar_info.selected_sidebar(self)

    def on_enter(self, app, previous):
        self.refresh_ui()
        self._resource_hud_economy_key = None
        self._refresh_resource_hud_economy()

    def _refresh_resource_hud_economy(self):
        if self.session.player_country not in self.world.nation_data:
            self.econ_cache = None
            self._resource_hud_economy_key = None
            return
        time_manager = self.world.time_manager
        key = (self.session.player_country, time_manager.year, time_manager.month_index, time_manager.day,
               self._economy_revision)
        if key != self._resource_hud_economy_key:
            self.econ_cache = queries.get_economy_projections(self.session.player_country, self.world.map_data, self.world.nation_data, context=self)
            self._resource_hud_economy_key = key

    def __init__(self, load_path, is_scenario=False, *, prepared=None):
        for _ in self._initialize_steps(load_path, is_scenario, prepared=prepared):
            pass

    @classmethod
    def loading_steps(cls, **settings):
        """Return the completed map after yielding its loading stages."""
        # Initialization, map controls, game controls, country labels, and daily layers.
        total = 4 + len(cls.DAILY_MAP_LAYERS)
        if settings.get("prepared") is None:
            total += map_files.MAP_ASSET_LOADING_STAGES
        game_map = cls.__new__(cls)
        return LoadingSteps(game_map._load_steps(**settings), total)

    def _load_steps(self, **settings):
        yield from self._initialize_steps(**settings)
        return self

    def _initialize_steps(self, load_path, is_scenario=False, *, prepared=None):
        yield "Preparing Map..."
        self.world = WorldState()
        self.session = SessionState()
        super().__init__()
        self.presentation_enabled = True

        self._init_session_state()
        self._init_view_mode(load_path, is_scenario)

        # --- 2. Data Loading ---
        if prepared is None:
            yield from map_files.load_map_asset_steps(self, load_path)
        else:
            self.world = deepcopy(prepared.world)
            self.session.player_country = prepared.player_country
            self.id_map = prepared.id_map
            self.nation_colors = prepared.nation_colors.copy()
            _, inputs, surface = prepared.political_layer
            self.political_map = surface.copy()
            self._map_surface_cache["political_map"] = (self.id_map, inputs, self.political_map)
            # These layers are rebuilt before use.
            self.terrain_map = self.cores_map = self.id_map
        if is_scenario:
            # A new game: every country's manpower pool is a share of the population it holds.
            queries.set_population_manpower(self.world.map_data, self.world.nation_data, self.world.nation_data)

        yield "Preparing Map Controls..."
        self._init_ui_layout()
        self._init_selection_state()

        self.relations_map = self.factions_map = self.states_map = self.faction_territories_map = self.id_map

        # --- 4. REFRESH MAPS ---
        # Only the layers on screen; the others are drawn the first time they
        # are shown (rebuild_stale_map_layers).
        layers = self._shown_map_layers()
        self.stale_map_layers.update(set(self.ALL_MAP_LAYERS) - set(layers))
        for layer in layers:
            yield f"Rendering {layer.replace('_', ' ').title()} Map..."
            if prepared is None or layer != "political":
                self.refresh_map_layers(layer)

        yield "Preparing Game Controls..."
        if prepared is not None:
            self.playable_interesting_countries = deepcopy(prepared.country_entries)
        elif self.session.selection_mode:
            self.playable_interesting_countries = queries.playable_interesting_countries(
                self.world.scenario_metadata.get("interesting_countries", []),
                self.world.map_data, self.world.nation_data)
        else:
            self.playable_interesting_countries = []
        map_buttons.render_buttons(self)

        # A loaded save may have been written immediately before a faction join
        # or war was resolved. Reconcile once on load so its UI never advertises
        # a guarantee or military-access grant that is no longer valid.
        if prepared is None:
            guarantees.reconcile(self.world.nation_data)
            war_actions.reconcile_military_access(self.world.nation_data)

        yield "Preparing Country Labels..."
        if prepared is None:
            self.update_country_centers()
        else:
            self.country_text_blobs = deepcopy(prepared.country_text_blobs)
            self.core_text_blobs = deepcopy(prepared.core_text_blobs)

        # Build unit membership after loading, before any planning-frame draw.
        overlay_renderer._unit_render_index(self)

    def _init_session_state(self):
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
        self.centers_need_update = False
        self._centers_updated_at = 0
        self.error_copied = False

        # --- BACKGROUND PROCESSING FLAGS ---
        self.session.is_saving = False
        self.session.save_stage = 0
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

        self.diplomatic_popups = []
        self.war_notices = []
        # A superevent stopped the running clock; closing the last one starts it again.
        self._superevent_paused_clock = False

        # The day's AI map snapshot (map_logic/ai/ai_world.py). Only ever set
        # while the AI passes of a day are running; None the rest of the
        # time, which is what stops anything reading yesterday's answers.
        self.ai_world = None

        # Initialize variables previously hidden by getattr
        self.fog_map = None
        # Transient surfaces keyed by their resolved pixel inputs. Refreshes
        # reuse unchanged layers; saves omit these.
        self._map_surface_cache = {}
        self._map_surface_dirty = {}
        self._fog_surface_cache = None
        self._relations_viewpoint = None
        self._relations_hovered_province = None
        self._relations_scores = {}
        self.visible_provinces = None

        # Country selection keeps country names visible, but still shows units
        # so the player can assess the nation they are about to command.
        self.show_country_names = True
        # City names start hidden.
        self.show_city_names = False

    def _init_view_mode(self, load_path, is_scenario):
        # --- 1. Basic State Variables ---
        self.camera_tilt_slider_val = 0.0 # Starts fully top-down
        self.session.selection_mode = is_scenario
        self.pending_selection = None
        self.session.player_country = "None"

        self.base_layer = "POLITICAL"
        self.load_path = load_path

        if self.session.selection_mode:
            self.set_country_selection_view_defaults()
        elif self.load_path:
            # A resumed game is already operational; it should not reopen in
            # the country-selection presentation.
            self.set_play_view_defaults()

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
        self.selected_province = self.hovered_province = None
        self._factory_map = None
        self.hovered_unit_stack = None
        # Map-unit selection is presentation state only. Unit dictionaries
        # remain the persisted source of truth; object identities are stable
        # for this map instance and are deliberately discarded on snapshots.
        self.selected_unit_ids = set()
        self.unit_stack_hitboxes = []
        self.unit_hover_hitboxes = []
        # The faded stacks (the other branch's units) as drawn; a click on one
        # switches the unit view and selects it.
        self.faded_unit_hitboxes = []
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
        self._selected_records_cache = None
        self.unit_selection_drag = None
        self.army_group_transition_states = {}
        # The zoomed-out unit areas from the last frame, so their markers stay put.
        self.area_group_clusters = {}
        # Army-card editing is local UI state like selection.  The edited
        # record itself still lives in nation_data and is saved/synchronized.
        self.army_editor_state = None
        self.unassigned_army_card = None
        self.army_unit_domains = {}
        self.unassigned_army_country = None
        self._ignore_left_until_release = False
        self._ignore_right_until_release = False
        self._unit_selection_player = self.session.player_country
        self.feedback_text = ""
        self.feedback_timer = 0

    def draw_clean_map_background(self, surface, top_hud=False, *, selected_routes=(), highlighted_states=(),
                                  draw_hud=True):
        """Temporarily hides UI elements and map selection to draw a clean background.

        top_hud keeps the flag and resources in the top bar, for the menu panels
        docked beside the map (DockedPanelScreen).
        A screen with its own bar can pass draw_hud=False.
        """
        selection = self.selected_province, self.selected_state_anchor
        self.selected_province = self.selected_state_anchor = None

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

        try:
            self.additional_draw(surface, selected_routes=selected_routes, highlighted_states=highlighted_states,
                                 draw_hud=draw_hud)
        finally:
            self.hide_flag = prev_flag
            self.hide_hud = prev_hud
            self.hide_tooltip = prev_tooltip
            self.hide_resource_hud = prev_resources
            self.selected_province, self.selected_state_anchor = selection

    # --- Properties ---
    @property
    def player_manpower(self):
        return self.world.nation_data.get(self.session.player_country, {}).get("manpower", 0)
    @player_manpower.setter
    def player_manpower(self, value):
        if self.session.player_country in self.world.nation_data: self.world.nation_data[self.session.player_country]["manpower"] = value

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
    # The selected map-mode button shows the mode, so these show no message.
    def toggle_country_names(self):
        self.show_country_names = not self.show_country_names

    def toggle_city_names(self):
        self.show_city_names = not self.show_city_names

    def set_unit_view_filter(self, view_filter):
        """Switch the local unit overlay without changing any world state."""
        if view_filter not in queries.UNIT_VIEW_FILTERS:
            raise ValueError(f"Unknown unit view filter: {view_filter}")
        if view_filter != self.unit_view_filter:
            army_panel.cancel_order_editor(self)
            self._army_card_drag = None
            self.unit_view_filter = view_filter
            self._unit_render_index_cache = None
            self._combat_unit_view_cache = None
            # Hidden selections and an old compression animation must not
            # keep issuing orders or drawing units from the previous filter.
            self.clear_map_unit_selection()
            self.army_group_transition_states.clear()
            self.area_group_clusters.clear()
            self.unit_stack_hitboxes = []
            self.unit_hover_hitboxes = []
            self.faded_unit_hitboxes = []
            self.hovered_unit_stack = None
            overlay_renderer._unit_render_index(self)
            army_panel.prepare(self)
        map_buttons.update_button_states(self)

    def set_play_view_defaults(self):
        """Apply the player-facing map view after country selection finishes."""
        self.show_country_names = False

    def set_country_selection_view_defaults(self):
        """Apply the strategic country-picker's uncluttered political view."""
        self.show_country_names = True

    def focus_camera_on_country(self, country_id, animate=False):
        """Center the camera on a country and zoom to fit its main territory."""
        id_map = getattr(self, "id_map", None)
        pixels = province_pixels.for_id_map(id_map) if id_map is not None else None

        def _bounds_for_province(province):
            if pixels is None or not province.get("map_color"):
                return None
            slot = pixels.slot_for(province["map_color"])
            return pixels.bounds_of(slot) if slot is not None else None

        region = queries.get_country_focus_region(
            country_id,
            self.world.map_data,
            getattr(self.world, "id_to_province", None),
            self.world.loop_map,
            self.world.map_w,
            province_bounds=_bounds_for_province if pixels is not None else None,
        )
        if region is None:
            return False

        center, width, height = region
        tilt = getattr(self.camera, "tilt_factor", 1.0)
        viewport_h = max(1, c.SCREEN_HEIGHT - self.total_ui_h)
        fit_zoom = min(
            (c.SCREEN_WIDTH * COUNTRY_FOCUS_FRAME_FILL) / width,
            (viewport_h * COUNTRY_FOCUS_FRAME_FILL) / max(1.0, height * tilt),
        )
        target_zoom = max(self.min_zoom, min(c.MAX_CAMERA_ZOOM, COUNTRY_FOCUS_MAX_ZOOM, fit_zoom))
        self.focus_camera_on_position(center, animate, target_zoom=target_zoom)
        return True

    def focus_camera_on_position(self, center, animate=False, target_zoom=None):
        """Frame a world position at the requested or default unit-visible zoom."""
        if target_zoom is None:
            target_zoom = overlay_renderer.ARMY_GROUP_ICON_MAX_ZOOM + COUNTRY_FOCUS_UNIT_ZOOM_MARGIN
        target_zoom = max(self.min_zoom, min(c.MAX_CAMERA_ZOOM, target_zoom))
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

    # --- Screen Transitions ---
    def change_state(self, next_state):
        army_panel.cancel_order_editor(self)
        self.next_state, self.done = next_state, True

    def close_dock(self):
        """Slide the left dock panel out as it closes."""
        if not dock.is_open(self):
            return
        dock.push_outgoing(self, dock.rect(self), dock.slide_of(self, "dock").offset_x(),
                           -dock.WIDTH, self.draw_dock_panel)
        self.deselect_province(feedback=True)

    def deselect_province(self, feedback=True):
        dock.slide_of(self, "dock").clear()
        self.selected_province = self.selected_state_anchor = None
        self.hovered_province = None
        self._province_sidebar = None
        self.hovered_unit_stack = None
        # Back keys run before queued mouse events. Cancel presses and hide
        # inspector controls before a later release can use the cleared selection.
        for element in self.elements:
            if isinstance(element, Button):
                element.is_pressed = False
        map_buttons.update_button_states(self)
        if feedback:
            self.show_feedback("Map Unlocked")

    def open_country(self, country=None, screen=None):
        """The Politics panel with no country (the player's flag), the Diplomacy panel
        for any country given, the player's own too. screen: the docked panel asking,
        which goes there itself."""
        if country is None:
            state = "POLITICS"
        else:
            state = "DIPLOMACY"
            self.diplomacy_country = country
        if screen is None:
            self.change_state(state)
        else:
            screen.go_to(state)

    def save_map_data(self, save_name=None, *, overwrite=False, save_path=None):
        if self.session.is_saving:
            return # Already saving, ignore duplicate clicks
        if save_name is None and save_path is None:
            file_exchange.choose_save_destination(
                os.path.join(c.SAVES_DIR, datetime.now().strftime(c.SAVE_NAME_FORMAT)),
                lambda path, replace: self.save_map_data(overwrite=replace, save_path=path),
                game_state=self, title="Save Game", directory=True)
            return
        self.session.is_saving = True
        self.session.save_stage = 0

        # Force the loading screen to appear before run_background starts its thread.
        self.draw(pygame.display.get_surface())
        pygame.display.flip()

        run_background(map_files.save_map_data, self, save_name, overwrite=overwrite, save_path=save_path)

    MAP_LAYER_REFRESHERS = {
        "terrain": refresh_map.refresh_terrain_map,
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
        layer while nothing changed.  State-changing UI actions and visual
        layer refreshes converge here so their caches cannot drift apart.
        """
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
        self._province_sidebar = None
        self._front_lines_cache = None
        army_panel.prepare(self)
        # Refresh the inspector with the new unit and fog state.
        if dock.selection_province(self):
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
        as the day-end refresh: invalidate_map_presentation_cache re-derives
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
            self._economy_revision += 1
            self.rebuild_map_layers_after_day()
        else:
            self.rebuild_map_layers("fog")

    def _shown_map_layers(self):
        """The daily layers and the one on screen."""
        return [layer for layer in self.ALL_MAP_LAYERS
                if layer in self.DAILY_MAP_LAYERS or layer == self.map_mode.lower()]

    def rebuild_map_layers_after_day(self):
        """Redraw the layers a day changed. Layers whose inputs did not change reuse their cached surface."""
        queries.sync_nation_colors(self)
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
        previous_colors = getattr(self, "nation_colors", None)
        queries.sync_nation_colors(self)
        colors_changed = previous_colors != self.nation_colors
        layers = ("relations", "factions", "faction_territories", "fog")
        land_layers = ("political", "cores", "states") if (land or colors_changed) else ()
        if colors_changed and not land:
            self.stale_map_layers.update({"political", "cores", "states"} - set(land_layers))
        self.refresh_map_layers(*layers, *land_layers)
        if land:
            self.update_country_centers()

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
            if any(isinstance(element, Button) and element.visible
                   and element.rect.collidepoint(event.pos)
                   for element in self.elements):
                return
        map_input.handle_map_events(self, event)

    def touch_map_at(self, position):
        if (self.session.thread_error
                or self.session.is_saving
                or map_input._map_position_is_on_ui(self, position)
                or army_panel.blocks_map_touch(self, position)):
            return None
        if diplomatic_popups.map_message_popups_visible(self):
            if any(popup.rect.collidepoint(position) for popup in self.diplomatic_popups):
                return None
        if diplomatic_popups.notice_at(self, position) is not None:
            return None
        if any(element.visible and element.rect.collidepoint(position)
               for element in self.elements if isinstance(element, Button)):
            return None
        return self

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        if self.army_order_editor is not None:
            self.army_order_editor.cancel_drag()

    # The main loop leaves global keys (Back, Orders, Pause...) to handle_events,
    # so they wait with the other held input (see _hold_input).
    dispatches_global_keys = True

    def _hold_input(self, events):
        """While a day changes the world, hold back the events that could change
        it too, and pass the rest: camera moves, hovering and the clock keys.
        The held events replay in order once the day is done."""
        clock_keys = {get_keybind(action) for action in ("PAUSE", "SPEED_UP", "SPEED_DOWN")}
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
                map_buttons.set_system_menu_open(self, False)
                if self.touch_map_at(event.pos) is self:
                    continue
            if army_panel.handle_event(self, event):
                continue
            super().handle_events([event])

    # --- Map-level unit selection and movement ---------------------------------

    def can_select_map_units(self):
        if self.session.selection_mode or self.session.player_country in ("None", "Spectator"):
            return False
        return True

    def is_unit_selected(self, unit):
        return unit.get("unit_id") in self.selected_unit_ids

    def clear_map_unit_selection(self):
        self.selected_unit_ids.clear()
        self.unit_selection_drag = None

    def deselect_map_units(self, units):
        """Remove specific stacks without disturbing selections elsewhere."""
        for unit in units:
            self.selected_unit_ids.discard(unit.get("unit_id"))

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
                if unit_id in self.selected_unit_ids:
                    live_ids.add(unit_id)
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
        unit_ids = self.selected_map_unit_ids()
        if not unit_ids:
            return None
        if any(self.army_unit_domains.get(unit_id) != self.unit_view_filter for unit_id in unit_ids):
            self.show_feedback("Select ships to create a fleet." if self.unit_view_filter == "NAVAL"
                               else "Select land units to create an army.")
            return None
        army = queries.create_army(self.session.player_country, unit_ids,
                                   self.world.nation_data, self.world.map_data, context=self)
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
            self.world.nation_data, self.world.map_data, context=self)
        if changed:
            self.invalidate_map_presentation_cache()
            self.show_feedback("Selected units assigned to group")
        elif self.selected_map_unit_ids():
            self.show_feedback("Select units from the same branch as the group.")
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
            army = queries.get_unassigned_army(self.session.player_country, self.world.nation_data, self.world.map_data,
                                               domain=self.unit_view_filter, context=self)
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
                   if unit_id in records_by_id
                   and queries.unit_group_domain(records_by_id[unit_id][0], context=self) == self.unit_view_filter]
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
            map_buttons.set_system_menu_open(self, False)
        elif dock.selection_province(self):
            self.close_dock()
        else:
            map_buttons.set_system_menu_open(self, True)

    def handle_orders_key(self):
        """Q. Open Orders for the selected tile -- see screens.game.map_input.open_orders_keybind.

        Not gated on owning anything here: both screens read a province you have
        no units in, and refuse to edit units you do not command.
        """
        if self.session.selection_mode:
            return
        map_input.open_orders_keybind(self)

    def handle_pause_key(self):
        clock.toggle_pause(self)
        map_buttons.update_button_states(self)

    def handle_speed_key(self, step):
        clock.change_speed(self, step)
        map_buttons.update_button_states(self)

    def handle_production_key(self):
        """W. Open national Production."""
        if self.session.selection_mode:
            return
        map_input.open_production_keybind(self)

    def draw_background(self, surface):
        # Recomputed here (not just in update()) so callers that draw this
        # background without running Map.update() first -- OrdersScreen,
        # MapOverlayScreen (claims/peace/trade/nation creation) -- still get a live,
        # zoom-responsive color instead of a stale one. The shared renderer
        # anchors the sky to the map camera.
        self.bg_color = camera_handler.get_dynamic_ocean_color(self.camera, self.min_zoom)
        map_renderer.draw_map_background(self, surface, self.bg_color)

    def additional_draw(self, surface, *, selected_routes=(), highlighted_states=(), draw_hud=True):
        map_renderer.draw_map_screen(self, surface, selected_routes=selected_routes,
                                     highlighted_states=highlighted_states, draw_hud=draw_hud)
        if draw_hud and self.unit_selection_drag:
            start = self.unit_selection_drag["start"]
            current = self.unit_selection_drag["current"]
            rect = pygame.Rect(start, (current[0] - start[0], current[1] - start[1]))
            rect.normalize()
            pygame.draw.rect(surface, (220, 210, 80), rect, 2)
            shade = pygame.Surface(rect.size, pygame.SRCALPHA)
            shade.fill((220, 210, 80, 35))
            surface.blit(shade, rect.topleft)

    def _draw_dock_controls(self, target):
        self.btn_close_info.draw(target)

    def draw_dock_panel(self, target):
        map_renderer.draw_dock_contents(self, target)
        self._draw_dock_controls(target)

    def draw_elements(self, surface):
        """Draw the map's buttons, with the dock's close button and the system menu sliding with their panels."""
        sys_controls = map_buttons.system_menu_controls(self)
        sys_set = set(sys_controls)
        for element in self.elements:
            if element is not self.btn_close_info and element not in sys_set:
                element.draw(surface)

        if self.system_menu_open and self.system_menu_rect is not None:
            sys_rect = self.system_menu_rect
            dock.draw_slid(surface, sys_rect, dock.frame_offset(self, "system_menu"),
                           lambda target: [element.draw(target) for element in sys_controls],
                           clip_rect=map_buttons.system_menu_clip_rect(sys_rect))

        dock_open = dock.is_open(self)
        dock_offset = dock.frame_offset(self, "dock") if dock_open else 0
        if dock_open:
            dock.draw_slid(surface, dock.rect(self), dock_offset, self._draw_dock_controls)
        if not (dock_open and dock_offset):
            dock.draw_outgoing_panels(self, surface)

    def draw(self, surface):
        dock.capture_frame_offsets(self, "dock", "system_menu")
        super().draw(surface)
        if not self.hide_tooltip:
            map_buttons.draw_hud_button_tooltip(self, surface)
            resource_hud.draw_tooltip(self, surface)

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
        if self._unit_selection_player != self.session.player_country:
            if "Spectator" in (self._unit_selection_player, self.session.player_country):
                diplomatic_popups.clear_popups(self)
                self._popup_presentation_revision = None
                if self.session.player_country != "Spectator":
                    self.session.spectator_diplomatic_alerts.clear()
            self.clear_map_unit_selection()
            self._unit_selection_player = self.session.player_country
        clock.update_clock(self)
        super().update()
        self.camera.update(self, c.SCREEN_HEIGHT)

        # While the clock runs, captures every hour would redo the labels
        # every few frames; once a second is enough to follow them. A day's
        # thread is changing the world, and the day's end redoes them anyway.
        if self.centers_need_update and not self.session.day_running and (
                self.session.clock_paused
                or pygame.time.get_ticks() - self._centers_updated_at >= CENTERS_UPDATE_MS):
            self.update_country_centers()

        # Wait until setup or any background world update finishes before reading alerts.
        is_playing = not self.session.world_busy and not self.session.selection_mode

        if is_playing:
            self._refresh_resource_hud_economy()

        if is_playing and (self.session.spectator_diplomatic_alerts
                           or self._popup_presentation_revision != self._presentation_cache_revision):
            diplomatic_popups.spawn_popups(self)
            self._popup_presentation_revision = self._presentation_cache_revision
        if is_playing:
            diplomatic_popups.ask_decisions(self)
            diplomatic_popups.expire_notices(self)

        self.bg_color = camera_handler.get_dynamic_ocean_color(self.camera, self.min_zoom)
        map_buttons.update_button_states(self)
        map_input.update_relations_hover(self)
