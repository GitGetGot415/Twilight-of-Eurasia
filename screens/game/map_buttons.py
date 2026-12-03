"""Map screen buttons: layout values, construction, and state updates.

screens/game/map.py builds these buttons with render_buttons and refreshes them with update_button_states.
Callers reach these helpers through this module so a replaced helper applies to every caller.
"""
from functools import lru_cache
from importlib import import_module
import os

import pygame

import data.constants as c
from data import queries
from map_logic import focus_trees
from map_logic.diplomacy import actions as diplomacy_actions
from map_logic.system32 import turn_manager, unit_events
from screens.game import map_input, spectator_controls
from screens.game.focus_tree import open_focus_tree
from screens.setup import player_setup
from ui import dialogs
from ui.bars import resource_hud, top_bar_text
from ui.dialogs import file_exchange, pickers
from ui.information import tooltip
from ui.navigation import screen_runner
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.text_utils import fit_text, wrap_text
from ui.widgets.ui_elements import Button, Slider

# ============================================================================ #
#                                   LAYOUT                                     #
# ============================================================================ #
# Map button positions live here, and shared size presets come from c.SIZES.
# The shared bar center lines (c.TOP_BAR_UI_CENTER_Y / c.BOTTOM_BAR_UI_CENTER_Y)
# stay in constants.py so other screens can align with them.

# --- Map view toggles (bottom-left grid) ---


UP_RIGHT_OFFSET = 3
VIEW_BTN_START_X = 10 + UP_RIGHT_OFFSET
VIEW_BTN_STEP_X = 50
VIEW_BTN_ROW1_Y = c.SCREEN_HEIGHT - (50 + UP_RIGHT_OFFSET)
VIEW_BTN_ROW2_Y = c.SCREEN_HEIGHT - (100 + UP_RIGHT_OFFSET)

# --- Left vertical bar (Identity / Economy / R&D / ...) ---
LEFT_UI_BAR_X = 20
LEFT_UI_BAR_BUTTON_SIZE = (c.SIZES["left_ui_button"][0], 28)
LEFT_UI_BAR_ICON_HEIGHT = LEFT_UI_BAR_BUTTON_SIZE[1] - 2
LEFT_UI_BAR_STEP_Y = LEFT_UI_BAR_BUTTON_SIZE[1] + 4
LEFT_UI_BAR_START_Y = 110 - LEFT_UI_BAR_STEP_Y
# The slider label starts 25 pixels above the track.
CAMERA_TILT_SLIDER_GAP = 30
CAMERA_TILT_SLIDER_WIDTH = 120


# --- Bottom-right button strip (turn controls) ---
BOT_BTN_START_X = c.SCREEN_WIDTH - 120
BOT_BTN_STEP_X = 110

# --- Vertical unit filters beside the lower left sidebar ---
UNIT_VIEW_BUTTON_COLORS = {"NAVAL": "blue", "LAND": "green", "AIR": "red", "ALL": "yellow"}
UNIT_VIEW_TOGGLE_HEIGHT = 22
UNIT_VIEW_BUTTON_PADDING_X = 8
UNIT_VIEW_BUTTON_PADDING_Y = 8
UNIT_VIEW_BUTTON_GAP_Y = 10
UNIT_VIEW_ICON_PADDING = 4
UNIT_VIEW_BUTTON_WIDTH, UNIT_VIEW_BUTTON_HEIGHT = c.SIZES["small_square"]
UNIT_VIEW_BUTTON_STEP_Y = UNIT_VIEW_BUTTON_HEIGHT + UNIT_VIEW_BUTTON_GAP_Y
UNIT_VIEW_BAR_WIDTH = UNIT_VIEW_BUTTON_WIDTH + 2 * UNIT_VIEW_BUTTON_PADDING_X
UNIT_VIEW_BAR_HEIGHT = (len(queries.UNIT_VIEW_FILTERS) * UNIT_VIEW_BUTTON_HEIGHT
                        + (len(queries.UNIT_VIEW_FILTERS) - 1) * UNIT_VIEW_BUTTON_GAP_Y
                        + 2 * UNIT_VIEW_BUTTON_PADDING_Y)

# --- Top bar, right-aligned ---
TOP_BAR_BUTTON_GAP = 5
TOP_RIGHT_BTN_X = c.SCREEN_WIDTH - 120
REFRESH_BTN_X = TOP_RIGHT_BTN_X - c.SIZES["small"][0] - TOP_BAR_BUTTON_GAP
GLOBAL_ECON_BTN_X = REFRESH_BTN_X - c.SIZES["small"][0] - TOP_BAR_BUTTON_GAP

# --- Mode buttons on the country-selection screen ---
INTERESTING_COUNTRIES_BUTTON_SIZE = (210, 40)
BTN_SPECTATOR_Y = c.SCREEN_HEIGHT - 55
SELECTION_MODE_BTN_SIZE = c.SIZES["brick"]
BTN_TACTICAL_X = LEFT_UI_BAR_X + SELECTION_MODE_BTN_SIZE[0] + 10
SELECTION_RULES_BTN_SIZE = (210, 50)
SELECTION_RULES_BTN_GAP = 14
_SELECTION_RULES_CENTER_X = (BTN_TACTICAL_X + SELECTION_MODE_BTN_SIZE[0] + c.SCREEN_WIDTH - 30) // 2
BTN_FOCUS_RULES_X = _SELECTION_RULES_CENTER_X - SELECTION_RULES_BTN_SIZE[0] - SELECTION_RULES_BTN_GAP // 2
BTN_SCRIPTED_RULES_X = _SELECTION_RULES_CENTER_X + SELECTION_RULES_BTN_GAP // 2

# --- Province action buttons ---
ACTION_BTN_X = 200          # Spectator god-power column
DIPLO_BTN_X = 180           # Player diplomacy column
ACTION_BTN_START_Y = 300
ACTION_BTN_STEP_Y = 30
# Country actions live in this clipped pane instead of claiming the whole left
# side of the map. It has room for several choices at once and scrolls for the
# rest, leaving the orders and production entry points permanently reachable.
ACTION_SCROLL_HEIGHT = 300
ACTION_SCROLL_WIDTH = 215

# The diplomacy buttons are only 30px high, so their response prediction uses
# a compact image at the right edge and the smaller shared button font.
AI_RESPONSE_INDICATOR_SIZE = 20

#: The foreign-country column, one button per row: (button attr, color,
#: actions, fallback). A row shows the first of its actions the player may take
#: now. When none is allowed it shows the fallback greyed out, with the reason
#: on its NO icon, or hides when the fallback is None. An AI's answer to a
#: request shows as a YES or NO icon beside it.
FOREIGN_ROWS = (
    ("btn_war", "red", ("WHITE_PEACE", "WAR_DECLARATION", "CANCEL_JUSTIFICATION", "JUSTIFY_WARGOAL"),
     "WAR_DECLARATION"),
    ("btn_access", "blue", ("CANCEL_MILITARY_ACCESS", "REQ_MILITARY_ACCESS"), "REQ_MILITARY_ACCESS"),
    ("btn_revoke_access", "red", ("REVOKE_MILITARY_ACCESS",), None),
    ("btn_guarantee", "blue", ("REVOKE_GUARANTEE", "GUARANTEE"), "GUARANTEE"),
    ("btn_faction", "green", ("KICK_FACTION_MEMBER", "FACTION_INVITE", "JOIN_FACTION_REQ"), None),
    ("btn_fac_create", "blue", ("CREATE_FACTION",), None),
)
AI_RESPONSE_TOOLTIP_WIDTH = 360

PROVINCE_BTN_X = 280
BTN_ORDERS_Y = 603
BTN_PRODUCTION_Y = 543


def _sub_screen_opener(map_screen, module_path, class_name):
    """A click callback that late-imports a screen and runs it over the map.

    The import has to stay inside the callback: these screens import the
    map package, which is the module currently being built.
    """
    def open_it():
        screen_runner._run_pygame_sub_screen(map_screen, getattr(import_module(module_path), class_name)(map_screen))
    return open_it


def _build_view_buttons(map_screen):
    """The top-bar tools, the bottom-left map view grid, and the unit filter bar."""
    icons = ui_elements.UI_ICONS
    map_screen.btn_refresh_all = Button(REFRESH_BTN_X, c.TOP_BAR_UI_CENTER_Y, "small", "blue", "Refresh Maps", map_screen.refresh_all_maps, font_preset="normal")
    map_screen.btn_global_econ_overview = Button(GLOBAL_ECON_BTN_X, c.TOP_BAR_UI_CENTER_Y, "small", "pink", "Global Economy", lambda: spectator_controls.open_global_economy(map_screen), font_preset="normal", sound_kind=None)

    map_layer_buttons = (
        ("btn_view_terrain", "Terrain", "TERRAIN", "terrain"),
        ("btn_view_political", "Political", "POLITICAL", "political"),
        ("btn_view_relations", "Relations", "RELATIONS", "relations"),
        ("btn_view_cores", "Cores", "CORES", "core"),
        ("btn_view_factions", "Factions", "FACTIONS", "faction"),
    )
    for column, (attr, label, layer, icon) in enumerate(map_layer_buttons):
        setattr(map_screen, attr, Button(
            VIEW_BTN_START_X + VIEW_BTN_STEP_X * column, VIEW_BTN_ROW2_Y, "small_square", "green", label,
            lambda layer=layer: map_screen.set_map_layer(layer), image=icons.get(icon), show_text=False,
            sound_kind="select_mode"))

    # In Preemptive navigation, clicking one of these while a tile is already
    # selected jumps straight to that mode's screen for it (Orders for Units,
    # Production for Economy) instead of just flipping the map overlay.
    # In Classic navigation it only ever flips the overlay. See
    # screens.game.map_input.navigate_view_mode / data.constants.MAP_NAVIGATION_MODE.
    view_mode_buttons = (
        ("btn_view_resources", "Resources", "RESOURCES", "resource"),
        ("btn_view_blank", "Blank", "BLANK", "blank"),
        ("btn_view_units", "Units", "UNITS", "unit"),
        ("btn_view_economy", "Economy", "ECONOMY", "industry"),
    )
    for column, (attr, label, mode, icon) in enumerate(view_mode_buttons):
        setattr(map_screen, attr, Button(
            VIEW_BTN_START_X + VIEW_BTN_STEP_X * column, VIEW_BTN_ROW1_Y, "small_square", "red", label,
            lambda mode=mode: map_input.navigate_view_mode(map_screen, mode), image=icons.get(icon), show_text=False,
            sound_kind="select_view"))
    map_screen.btn_toggle_names = Button(VIEW_BTN_START_X + VIEW_BTN_STEP_X * 4, VIEW_BTN_ROW1_Y, "small_square", "blue", "Names", map_screen.toggle_country_names, image=icons.get("names"), show_text=False)

    map_screen.unit_view_bar_rect = pygame.Rect(
        map_screen.raised_rect.right,
        map_screen.ui_background_rect.top - UNIT_VIEW_BAR_HEIGHT,
        UNIT_VIEW_BAR_WIDTH, UNIT_VIEW_BAR_HEIGHT)
    map_screen.btn_unit_view_toggle = Button(
        map_screen.unit_view_bar_rect.x,
        map_screen.unit_view_bar_rect.y - UNIT_VIEW_TOGGLE_HEIGHT,
        (UNIT_VIEW_BAR_WIDTH, UNIT_VIEW_TOGGLE_HEIGHT), "grey", "Hide",
        map_screen.toggle_unit_view_bar, font_preset="small", sound_kind="select_view")
    map_screen.unit_view_buttons = {}
    for index, view_filter in enumerate(queries.UNIT_VIEW_FILTERS):
        icon = icons.get(view_filter.lower())
        if icon is not None:
            # Fit the pixel art once during construction, keeping its aspect
            # ratio and leaving room for the selected button's border.
            scale = min((UNIT_VIEW_BUTTON_WIDTH - 2 * UNIT_VIEW_ICON_PADDING) / icon.get_width(),
                        (UNIT_VIEW_BUTTON_HEIGHT - 2 * UNIT_VIEW_ICON_PADDING) / icon.get_height())
            icon = pygame.transform.scale(icon, (
                max(1, round(icon.get_width() * scale)),
                max(1, round(icon.get_height() * scale))))
        map_screen.unit_view_buttons[view_filter] = Button(
            map_screen.unit_view_bar_rect.x + UNIT_VIEW_BUTTON_PADDING_X,
            map_screen.unit_view_bar_rect.y + UNIT_VIEW_BUTTON_PADDING_Y
            + index * UNIT_VIEW_BUTTON_STEP_Y,
            "small_square", UNIT_VIEW_BUTTON_COLORS[view_filter], view_filter.title(),
            lambda view_filter=view_filter: map_screen.set_unit_view_filter(view_filter),
            image=icon, show_text=False, sound_kind="select_unit_filter")
        # A moving or clipped filter must not receive a click.
        map_screen.unit_view_buttons[view_filter].click_guard = (
            lambda: map_screen.unit_view_animation_start is None)


def _build_turn_buttons(map_screen):
    """Build the bottom-right turn controls."""
    icons = ui_elements.UI_ICONS
    map_screen.btn_clock = Button(BOT_BTN_START_X, c.BOTTOM_BAR_UI_CENTER_Y, "small", "green", "Resume", map_screen.handle_pause_key)

    # Cycles through the speeds; the Faster and Slower keys step through them too.
    map_screen.btn_speed = Button(BOT_BTN_START_X - BOT_BTN_STEP_X, c.BOTTOM_BAR_UI_CENTER_Y, "small", "blue", "Speed",
                                  lambda: map_screen.handle_speed_key(
                                      1 if map_screen.session.clock_speed < turn_manager.SPEEDS[-1]
                                      else turn_manager.SPEEDS[0] - turn_manager.SPEEDS[-1]),
                                  font_preset="normal")
    map_screen.btn_multi_turn = Button(BOT_BTN_START_X - BOT_BTN_STEP_X * 2, c.BOTTOM_BAR_UI_CENTER_Y, "small", "blue", "Multi-Turn", map_screen.trigger_multi_turn)

    report_rect = resource_hud.unit_event_button_rect()
    map_screen.btn_unit_events = Button(
        report_rect.x, report_rect.y, "small_square", "yellow", "Unit events",
        _sub_screen_opener(map_screen, "screens.game.unit_events_screen", "UnitEventsScreen"),
        image=icons.get("mail"), show_text=False, sound_kind=None)
    unit_events.refresh_presentation(map_screen)


def _build_left_bar_buttons(map_screen):
    """Build the left-hand bar shared by players and spectators."""
    icons = ui_elements.UI_ICONS

    def spectator_or(spectator_action, player_state):
        return lambda: (spectator_action(map_screen) if map_screen.session.player_country == "Spectator"
                        else map_screen.change_state(player_state))

    def research_callback():
        if map_screen.session.player_country == "Spectator":
            spectator_controls.spec_select_research_country(map_screen)
        else:
            map_screen.viewing_research_country = ""
            map_screen.change_state("RESEARCH")

    econ_callback = spectator_or(spectator_controls.open_spectator_economy_editor, "ECONOMY")

    def open_puppets():
        from screens.game.puppets_screen import open_puppets_menu
        open_puppets_menu(map_screen)

    # The left-hand bar: one column, one size, one color, one row per entry.
    # Puppets routes everyone to the native Pygame screen so they can see the
    # map highlights.
    left_bar_buttons = (
        ("btn_gp_econ", 2, "Economy",
         "economy(the_economy_of_a_country_to_be_unusually_specific)", econ_callback),
        ("btn_gp_rd", 3, "R&D", "research", research_callback),
        ("btn_gp_msgs", 4, "Diplomacy", "paper", lambda: spectator_controls.open_diplomacy_log(map_screen)),
        ("btn_gp_save", 5, "Save", "save", map_screen.save_map_data),
        ("btn_gp_settings", 6, "Settings", "settings", lambda: map_screen.change_state("SETTINGS")),
        ("btn_gp_music", 7, "Music", "music", lambda: map_screen.change_state("MUSIC_PLAYER")),
        ("btn_gp_faction", 8, "Faction", "faction", lambda: map_screen.change_state("FACTION")),
        ("btn_gp_puppets", 9, "Puppets", "puppet", open_puppets),
        ("btn_gp_automation", 10, "Automation", None,
         _sub_screen_opener(map_screen, "screens.game.automation_screen", "Automation_Screen")),
        ("btn_gp_focus", 12, "Focus Trees", None, lambda: open_focus_tree(map_screen)),
    )
    for attr, row, label, icon_name, action in left_bar_buttons:
        sound_kind = {"btn_gp_music": "open_music", "btn_gp_settings": "open_settings",
                      "btn_gp_rd": "research", "btn_gp_msgs": "paper",
                      "btn_gp_puppets": "puppets"}.get(attr, "click")
        image = icons.get(icon_name) if icon_name else None
        if image is not None and image.get_height() > LEFT_UI_BAR_ICON_HEIGHT:
            image = pygame.transform.scale_by(image, LEFT_UI_BAR_ICON_HEIGHT / image.get_height())
        setattr(map_screen, attr, Button(LEFT_UI_BAR_X, LEFT_UI_BAR_START_Y + LEFT_UI_BAR_STEP_Y * row,
                                   LEFT_UI_BAR_BUTTON_SIZE, "pink", label, action,
                                   image=image, show_text=True, sound_kind=sound_kind))

    slider_y = map_screen.btn_gp_focus.rect.bottom + CAMERA_TILT_SLIDER_GAP
    map_screen.slider_camera_tilt = Slider(LEFT_UI_BAR_X, slider_y, CAMERA_TILT_SLIDER_WIDTH, "Camera Tilt", map_screen.camera_tilt_slider_val, map_screen.set_camera_tilt)


def _load_ai_response_images():
    response_images = {}
    for response in ("YES", "NO", "MAYBE"):
        image_path = os.path.join(c.ASSETS_DIR, f"{response}.png")
        image = pygame.image.load(image_path).convert_alpha()
        scale = min(AI_RESPONSE_INDICATOR_SIZE / image.get_width(),
                    AI_RESPONSE_INDICATOR_SIZE / image.get_height())
        response_images[response] = pygame.transform.smoothscale(
            image, (round(image.get_width() * scale),
                    round(image.get_height() * scale)))
    return response_images


def _add_country_action_button(map_screen, attr, x, row, color, label, action, **appearance):
    base_y = ACTION_BTN_START_Y + ACTION_BTN_STEP_Y * row
    button = Button(x, base_y, "diplomatic", color, label, action, **appearance)
    button.country_action_base_y = base_y
    button.right_image_tooltip = ""
    setattr(map_screen, attr, button)
    map_screen.country_action_buttons.append(button)


def _build_province_buttons(map_screen):
    """The contextual province menus: domestic, foreign, and spectator actions."""
    icons = ui_elements.UI_ICONS
    # Domestic Set. In Preemptive navigation both route through
    # navigate_view_mode rather than jumping straight to their screen, so
    # clicking them also swaps the bottom-left view-mode row over to match
    # (Units for either half of this shared slot, Economy for Production)
    # instead of leaving it on whatever it last was. In Classic navigation they
    # jump straight there unconditionally instead. See
    # screens.game.map_input.go_to_orders_screen/go_to_production_screen.
    map_screen.btn_go_orders = Button(PROVINCE_BTN_X, BTN_ORDERS_Y, "orders", "blue", "Give Orders", lambda: map_input.go_to_orders_screen(map_screen), image=icons.get("paper"), show_text=False)
    # Retained as a compatibility object for old callers/layout code. It is
    # never exposed: a fighting tile enters Orders first, where the lane
    # manager can be opened after the player has access to all order controls.
    map_screen.btn_go_battle = Button(PROVINCE_BTN_X, BTN_ORDERS_Y, "orders", "red", "Manage Battle", lambda: map_input.go_to_battle_screen(map_screen), image=icons.get("battle"), show_text=False)
    map_screen.btn_go_production = Button(PROVINCE_BTN_X, BTN_PRODUCTION_Y, "orders", "orange", "Production", lambda: map_input.go_to_production_screen(map_screen), image=icons.get("industry"), show_text=False)

    # Foreign Set: one button per row of FOREIGN_ROWS.
    map_screen.ai_response_images = _load_ai_response_images()
    map_screen.country_action_buttons = []
    for row, (attr, color, _actions, _fallback) in enumerate(FOREIGN_ROWS):
        _add_country_action_button(map_screen, attr, DIPLO_BTN_X, row, color, "",
                                   lambda a=attr: take_foreign_action(map_screen, a),
                                   font_preset="button_small")

    # Spectator God Power Buttons. Same overlapping-row rule as the foreign set:
    # only one of the buttons sharing a row is shown for a given selection.
    spectator_buttons = (
        ("btn_force_war", 0, "red", "Force War", "force_war_menu"),
        ("btn_force_peace", 1, "green", "Force Ceasefire", "force_peace_menu"),
        ("btn_spec_create_fac", 2, "blue", "Create Faction", "spec_create_faction"),
        ("btn_spec_invite_fac", 2, "blue", "Invite to Faction", "spec_invite_faction"),
        ("btn_spec_join_fac", 3, "yellow", "Join Faction", "spec_join_faction"),
        ("btn_spec_leave_fac", 3, "orange", "Leave Faction", "spec_leave_faction"),
        ("btn_spec_disband_fac", 3, "red", "Disband Faction", "spec_disband_faction"),
        ("btn_spec_annex", 4, "orange", "Annex", "spec_annex_country"),
        ("btn_spec_delete", 5, "red", "Delete", "spec_delete_country"),
    )
    for attr, row, color, label, menu_fn in spectator_buttons:
        _add_country_action_button(map_screen, attr, ACTION_BTN_X, row, color, label,
                                   lambda f=menu_fn: getattr(spectator_controls, f)(map_screen))


def _build_general_buttons(map_screen):
    """Build the remaining fixed controls."""

    def start_spectator_action():
        player_setup.start_spectator(map_screen)
        map_screen.refresh_map_layers("fog")

    def toggle_focus_trees_action():
        if not focus_trees.has_trees(map_screen.world):
            return
        enabled = queries.toggle_scenario_flag(
            map_screen.world.scenario_settings, "use_focus_trees", c.DEFAULT_USE_FOCUS_TREES, persist=False)
        map_screen.show_feedback(f"Focus Trees: {'ON' if enabled else 'OFF'}")

    def toggle_scripted_events_action():
        if not queries.scenario_has_scripted_events(map_screen.world.nation_data):
            return
        enabled = queries.toggle_scenario_flag(
            map_screen.world.scenario_settings, "use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS, persist=False)
        map_screen.show_feedback(f"Scripted Events: {'ON' if enabled else 'OFF'}")

    map_screen.btn_spectator = Button(LEFT_UI_BAR_X, BTN_SPECTATOR_Y, SELECTION_MODE_BTN_SIZE, "grey", "Spectator Mode", start_spectator_action)
    map_screen.btn_spectator.fit_text = True
    map_screen.btn_setup_focus_trees = Button(BTN_FOCUS_RULES_X, BTN_SPECTATOR_Y, SELECTION_RULES_BTN_SIZE, "green", "Focus Trees: ON", toggle_focus_trees_action, font_preset="button_small")
    map_screen.btn_setup_focus_trees.fit_text = True
    map_screen.btn_setup_scripted_events = Button(BTN_SCRIPTED_RULES_X, BTN_SPECTATOR_Y, SELECTION_RULES_BTN_SIZE, "green", "Scripted Events: ON", toggle_scripted_events_action, font_preset="button_small")
    map_screen.btn_setup_scripted_events.fit_text = True
    map_screen.btn_interesting_countries = Button(
        LEFT_UI_BAR_X, c.TOP_BAR_UI_CENTER_Y, INTERESTING_COUNTRIES_BUTTON_SIZE, "blue", "Interesting Countries",
        lambda: player_setup.open_interesting_countries(map_screen), font_preset="button_small")
    map_screen.btn_interesting_countries.fit_text = True
    map_screen.btn_close_info = Button(TOP_RIGHT_BTN_X, c.TOP_BAR_UI_CENTER_Y, "small", "red", "X", map_screen.deselect_province, sound_kind="back")
    map_screen.btn_exit_to_menu = Button(TOP_RIGHT_BTN_X, c.TOP_BAR_UI_CENTER_Y, "small", "red", "Exit", map_screen.exit_to_menu, sound_kind="back")


def render_buttons(map_screen):
    """Initializes and registers all map screen buttons uniformly."""
    _build_view_buttons(map_screen)
    _build_turn_buttons(map_screen)
    _build_left_bar_buttons(map_screen)
    _build_province_buttons(map_screen)
    _build_general_buttons(map_screen)

    # The order here is the draw and click order.
    map_screen.elements = [
        map_screen.btn_unit_view_toggle,
        *map_screen.unit_view_buttons.values(),
        map_screen.btn_refresh_all, map_screen.btn_global_econ_overview,
        map_screen.btn_view_terrain, map_screen.btn_view_political, map_screen.btn_view_relations, map_screen.btn_view_cores, map_screen.btn_view_factions,
        map_screen.btn_view_resources, map_screen.btn_view_blank, map_screen.btn_view_units, map_screen.btn_view_economy, map_screen.btn_toggle_names,
        map_screen.btn_unit_events,
        map_screen.btn_clock, map_screen.btn_speed, map_screen.btn_multi_turn, map_screen.btn_gp_econ, map_screen.btn_gp_rd, map_screen.btn_gp_msgs,
        map_screen.btn_gp_save, map_screen.btn_gp_settings, map_screen.btn_gp_music, map_screen.btn_gp_faction, map_screen.btn_gp_puppets, map_screen.btn_gp_automation, map_screen.btn_gp_focus,
        map_screen.btn_go_orders, map_screen.btn_go_battle, map_screen.btn_go_production,
        *(getattr(map_screen, attr) for attr, *_ in FOREIGN_ROWS),
        map_screen.btn_force_war, map_screen.btn_force_peace,
        map_screen.btn_spec_create_fac, map_screen.btn_spec_join_fac, map_screen.btn_spec_invite_fac, map_screen.btn_spec_leave_fac,
        map_screen.btn_spec_disband_fac, map_screen.btn_spec_annex, map_screen.btn_spec_delete,
        map_screen.btn_spectator, map_screen.btn_setup_focus_trees, map_screen.btn_setup_scripted_events, map_screen.btn_close_info, map_screen.btn_exit_to_menu,
        map_screen.btn_interesting_countries,
        map_screen.slider_camera_tilt
    ]

    for el in map_screen.elements:
        el.visible = False


# ============================================================================ #
#                            DYNAMIC BUTTON UPDATES                            #
# ============================================================================ #

def set_orders_or_battle(map_screen, set_btn, has_player_units):
    """Shows the Orders entry point for both quiet and contested tiles.

    Battle management lives inside Orders now, alongside Disband/Repair/
    Bombard and retreat orders, so selecting a contested tile never skips the
    order controls.

    Neither needs units of your own to open, and Orders needs no units at all
    -- an empty tile just opens it blank. Somebody else's battle is worth
    reading -- it is how you find out whether the front you are about to walk
    into is already collapsing -- and both screens refuse to edit units you do
    not command, so viewing costs nothing. What gates them is fog of war.
    """
    province = map_screen.selected_province
    visible = queries.is_province_visible(map_screen, province["id"])

    orders_label = "Give Orders" if has_player_units else "View Units"
    set_btn(map_screen.btn_go_orders, visible, visible,
            orders_label, "blue" if has_player_units else "grey")
    # Kept as a compatibility object for saved layouts and callers, but no
    # longer exposed: the Orders screen owns the Battle handoff.
    set_btn(map_screen.btn_go_battle, False, False, "Battle", "red")


def layout_country_action_buttons(map_screen):
    """Place the fixed country-action stack inside its scroll viewport."""
    buttons = map_screen.country_action_buttons
    rect = map_screen.scroll_state("country_actions").content_rect
    if not buttons or rect is None:
        return

    content_bottom = max(button.country_action_base_y + button.rect.height
                         for button in buttons)
    map_screen.country_actions_scroll_max = max(
        0, content_bottom - rect.bottom)
    map_screen.scroll_state("country_actions").value = max(
        0, min(map_screen.scroll_state("country_actions").value,
                   map_screen.country_actions_scroll_max))

    for button in buttons:
        button.rect.y = (button.country_action_base_y
                         - map_screen.scroll_state("country_actions").value)
        # Screen dispatches button events before the map event handler can
        # consume a pane drag. Do not let clipped-away rows receive that click.
        button.click_guard = lambda r=rect: r.collidepoint(pygame.mouse.get_pos())


def _action_label(nation_data, player, owner, action, allowed):
    """The text of a foreign-country button showing this action."""
    record = nation_data[player]
    if action == "CANCEL_JUSTIFICATION":
        return f"Cancel War Goal ({record['wargoals'][owner]} days)"
    if action == "WAR_DECLARATION":
        truce = record.get("truces", {}).get(owner, 0)
        if not allowed and truce > 0:
            return f"Truce Active ({truce} turns)"
        if record.get("master") == owner:
            return "Independence War"
    return diplomacy_actions.ACTIONS[action].label


def _forecast(map_screen, owner, action):
    """("YES" or "NO", reason) for a request an AI answers; (None, "") otherwise."""
    player = map_screen.session.player_country
    asked = diplomacy_actions.who_answers(map_screen.world, player, owner, action)
    if asked is None or asked == player or diplomacy_actions.is_human(map_screen, asked):
        return None, ""
    accepted, reason = diplomacy_actions.answer(map_screen, asked, player, action)
    return ("YES" if accepted else "NO"), reason


def _foreign_rows(map_screen, owner):
    """{button attr: (action, allowed, label, response, reason)} for the selected country."""
    world = map_screen.world
    player = map_screen.session.player_country
    at_war = queries.are_at_war(player, owner, world.nation_data)
    rows = {}
    for attr, _color, candidates, fallback in FOREIGN_ROWS:
        if attr == "btn_war" and at_war:
            fallback = "WHITE_PEACE"
        action = next((action for action in candidates
                       if not diplomacy_actions.check(map_screen, player, owner, action)), None)
        if action is not None:
            response, reason = _forecast(map_screen, owner, action)
            rows[attr] = (action, True, _action_label(world.nation_data, player, owner, action, True),
                          response, reason)
        elif fallback is not None:
            reason = diplomacy_actions.check(map_screen, player, owner, fallback)
            rows[attr] = (fallback, False, _action_label(world.nation_data, player, owner, fallback, False),
                          "NO", reason)
    return rows


def cached_foreign_rows(map_screen, owner):
    """_foreign_rows, reused until the world or the date changes.

    While a day is being processed the world is changing on another thread, so
    the last answer is shown (or none, for a country not asked about yet).
    """
    world = map_screen.world
    time = world.time_manager
    stamp = (map_screen._presentation_cache_revision, world.diplomacy_revision, world.runtime_rules.revision,
             time.year, time.month_index, time.day, map_screen.session.player_country)
    cache = map_screen._bilateral_response_indicator_cache
    if map_screen.session.world_busy:
        return cache[1].get(owner, {}) if cache is not None else {}
    if cache is None or cache[0] != stamp:
        cache = (stamp, {})
        map_screen._bilateral_response_indicator_cache = cache
    if owner not in cache[1]:
        cache[1][owner] = _foreign_rows(map_screen, owner)
    return cache[1][owner]


def take_foreign_action(map_screen, attr):
    """The player clicked a foreign-country button."""
    owner = (map_screen.selected_province or {}).get("owner")
    row = cached_foreign_rows(map_screen, owner).get(attr) if owner else None
    if row is None or not row[1]:
        return
    action = row[0]
    _done, message = diplomacy_actions.perform(map_screen, map_screen.session.player_country, owner, action)
    map_screen.show_feedback(message)
    map_screen.refresh_diplomacy_maps(land=action == "WHITE_PEACE")


def _capitalized(text):
    return text[:1].upper() + text[1:]


@lru_cache(maxsize=32)
def _render_response_tooltip(font, reason):
    return tuple(font.render(line, True, (255, 255, 255))
                 for line in wrap_text(reason, font, AI_RESPONSE_TOOLTIP_WIDTH))


def draw_bilateral_response_tooltip(map_screen, surface):
    position = pygame.mouse.get_pos()
    pane = map_screen.scroll_state("country_actions").content_rect
    if pane is None or not pane.collidepoint(position):
        return
    for button in map_screen.country_action_buttons:
        if button.visible and button.right_image_tooltip:
            image_rect = button.right_image_rect()
            if image_rect is not None and image_rect.collidepoint(position):
                lines = _render_response_tooltip(map_screen.small_font, button.right_image_tooltip)
                tooltip.draw_text_tooltip(surface, lines, position)
                return


def set_btn(btn, visible, enabled, text, color="green"):
    """Shorthand for the per-frame visible/enabled/text/color updates below."""
    if btn:
        btn.apply_state(visible=visible, enabled=enabled, text=text, color=color)


def _update_selection_mode_buttons(map_screen):
    pending = bool(map_screen.pending_selection)
    map_screen.btn_exit_to_menu.apply_state(visible=True, enabled=not pending, color="red")
    map_screen.btn_interesting_countries.visible = player_setup.can_open_interesting_countries(map_screen)

    # Keep bottom setup controls visible and disabled while confirming a country.
    map_screen.btn_spectator.apply_state(visible=True, enabled=not pending, text="Spectator Mode", color="grey")

    has_trees = focus_trees.has_trees(map_screen.world)
    trees_enabled = focus_trees.enabled(map_screen.world)
    map_screen.btn_setup_focus_trees.apply_state(
        visible=True, enabled=has_trees and not pending,
        text=f"Focus Trees: {'ON' if trees_enabled else 'OFF'}" if has_trees else "No Focus Trees",
        color=ui_elements.on_off_color(trees_enabled) if has_trees else "grey")

    has_events = queries.scenario_has_scripted_events(map_screen.world.nation_data)
    events_enabled = queries.get_scenario_flag("use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS,
                                               map_screen.world.scenario_settings)
    map_screen.btn_setup_scripted_events.apply_state(
        visible=True, enabled=has_events and not pending,
        text=f"Scripted Events: {'ON' if events_enabled else 'OFF'}" if has_events else "No Scripted Events",
        color=ui_elements.on_off_color(events_enabled) if has_events else "grey")


def _update_view_toggles(map_screen):
    map_screen.btn_refresh_all.visible = True
    map_screen.btn_global_econ_overview.visible = map_screen.session.player_country == "Spectator"

    toggles = [
        (map_screen.btn_view_terrain, map_screen.base_layer == "TERRAIN"),
        (map_screen.btn_view_political, map_screen.base_layer == "POLITICAL"),
        (map_screen.btn_view_relations, map_screen.base_layer == "RELATIONS"),
        (map_screen.btn_view_cores, map_screen.base_layer == "CORES"),
        (map_screen.btn_view_factions, map_screen.base_layer == "FACTIONS"),
        (map_screen.btn_view_resources, map_screen.secondary_mode == "RESOURCES"),
        (map_screen.btn_view_blank, map_screen.secondary_mode == "BLANK"),
        (map_screen.btn_view_units, map_screen.secondary_mode == "UNITS"),
        (map_screen.btn_view_economy, map_screen.secondary_mode == "ECONOMY"),
        (map_screen.btn_toggle_names, map_screen.show_country_names)
    ]
    for btn, is_active in toggles:
        btn.visible = True
        btn.is_selected = is_active


def _update_unassigned_viewer_buttons(map_screen, is_sel, is_thinking):
    """Leave map controls and an exit, but expose no country-owned actions."""
    for button in (map_screen.btn_gp_settings, map_screen.btn_gp_music,
                   map_screen.slider_camera_tilt):
        button.visible = not is_sel
    map_screen.btn_exit_to_menu.visible = not is_sel
    map_screen.btn_close_info.visible = is_sel


def _update_unit_view_buttons(map_screen, is_sel, is_thinking):
    """Show or hide the unit filter controls."""
    unit_view_visible = not is_sel and not is_thinking and not map_screen.hide_raised_rect
    if map_screen.unit_view_buttons:
        if map_screen.unit_view_animation_start is None:
            map_screen.unit_view_bar_progress = map_screen._unit_view_bar_target()
        offset = round(UNIT_VIEW_BAR_HEIGHT * (1 - map_screen.unit_view_bar_progress))
        map_screen.unit_view_bar_offset = offset
        toggle = map_screen.btn_unit_view_toggle
        toggle.visible = unit_view_visible
        toggle.disabled = map_screen.secondary_mode != "UNITS"
        toggle.text = "" if toggle.disabled else "Show" if map_screen.unit_view_bar_collapsed else "Hide"
        if toggle.disabled:
            toggle.is_pressed = False
        toggle.rect.bottom = map_screen.unit_view_bar_rect.top + offset
    for index, (view_filter, button) in enumerate(map_screen.unit_view_buttons.items()):
        button.rect.y = (map_screen.unit_view_bar_rect.y + UNIT_VIEW_BUTTON_PADDING_Y
                         + index * UNIT_VIEW_BUTTON_STEP_Y + map_screen.unit_view_bar_offset)
        button.visible = unit_view_visible and map_screen.unit_view_bar_progress > 0
        button.is_selected = view_filter == map_screen.unit_view_filter


def _update_turn_buttons(map_screen, is_sel, is_thinking):
    session = map_screen.session

    # Hide the clock controls while a multi-turn skip or a save is running
    map_screen.btn_clock.visible = not is_sel and not is_thinking
    map_screen.btn_speed.visible = not is_sel and not is_thinking
    map_screen.btn_speed.text = f"Speed {session.clock_speed}"
    if map_screen.world.time_manager.campaign_ended:
        map_screen.btn_clock.apply_state(enabled=False, text="Campaign Ended")
        map_screen.btn_multi_turn.visible = False
        return
    map_screen.btn_clock.disabled = False
    map_screen.btn_clock.text = "Resume" if session.clock_paused else "Pause"
    map_screen.btn_clock.set_palette("green" if session.clock_paused else "red")

    is_spec = map_screen.session.player_country == "Spectator"
    map_screen.btn_multi_turn.visible = not is_sel and not is_thinking and is_spec


def _update_gameplay_buttons(map_screen, is_sel, is_thinking):
    viewing_ai = map_screen.session.viewing_ai_moves
    for btn in (map_screen.btn_gp_settings, map_screen.btn_gp_music, map_screen.slider_camera_tilt):
        btn.visible = not is_sel
    country_visible = not is_sel and not (viewing_ai or is_thinking)
    for btn in (map_screen.btn_gp_econ, map_screen.btn_gp_rd,
                map_screen.btn_gp_msgs, map_screen.btn_gp_save, map_screen.btn_gp_faction,
                map_screen.btn_gp_puppets,
                map_screen.btn_gp_automation):
        btn.visible = country_visible
    country = map_screen.session.player_country
    map_screen.btn_gp_focus.visible = country_visible
    map_screen.btn_gp_focus.disabled = (not focus_trees.enabled(map_screen.world)
                                        or not (focus_trees.has_trees(map_screen.world) if country == "Spectator"
                                                else focus_trees.tree_for(map_screen.world, country)))

    # GREY OUT THE FACTION BUTTON
    my_faction = queries.get_country_faction(map_screen.session.player_country, map_screen.world.nation_data)
    map_screen.btn_gp_faction.disabled = not bool(my_faction)

    # DISABLE BUTTONS FOR BATTLE ROYALE
    if queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE, map_screen.world.scenario_settings):
        map_screen.btn_gp_faction.disabled = True

    if bool(my_faction):
        map_screen.btn_gp_faction.set_palette("pink")
    map_screen.btn_gp_puppets.set_palette("pink")

    # --- Update Automation Bubble ---
    if map_screen.session.player_country in map_screen.world.nation_data and map_screen.session.player_country not in ["Spectator", "None", "Editor"]:
        p_data = map_screen.world.nation_data.get(map_screen.session.player_country, {})
        auto = p_data.get("automation", {})
        active_count = sum(1 for val in auto.values() if val)
        map_screen.btn_gp_automation.notification_count = active_count
    else:
        map_screen.btn_gp_automation.notification_count = 0


def _update_spectator_province_buttons(map_screen, owner):
    if queries.is_playable(owner, map_screen.world.nation_data):
        can_remove_country = queries.can_use_spectator_country_actions(map_screen)
        for btn, available, text, color in (
            (map_screen.btn_force_war, True, "Force War", "red"),
            (map_screen.btn_force_peace, True, "Force Ceasefire", "green"),
            (map_screen.btn_spec_annex, can_remove_country, "Annex", "orange"),
            (map_screen.btn_spec_delete, can_remove_country, "Delete", "red"),
        ):
            set_btn(btn, available, available, text, color)

        in_faction = queries.get_country_faction(owner, map_screen.world.nation_data)
        is_leader = queries.is_faction_leader(owner, map_screen.world.nation_data)
        if not in_faction:
            faction_specs = ((map_screen.btn_spec_create_fac, "Create Faction", "blue"),
                             (map_screen.btn_spec_join_fac, "Join Faction", "green"))
        elif is_leader:
            faction_specs = ((map_screen.btn_spec_invite_fac, "Invite to Faction", "blue"),
                             (map_screen.btn_spec_disband_fac, "Disband Faction", "red"))
        else:
            faction_specs = ((map_screen.btn_spec_invite_fac, "Invite to Faction", "blue"),
                             (map_screen.btn_spec_leave_fac, "Leave Faction", "orange"))
        for btn, text, color in faction_specs:
            set_btn(btn, True, True, text, color)

    # Allow Spectator to view production lines
    is_land = not queries.is_water_province(map_screen.selected_province)
    set_btn(map_screen.btn_go_production, True, is_land, "View Production", "orange")
    set_orders_or_battle(map_screen, set_btn, False)


def _update_foreign_country_buttons(map_screen, owner):
    rows = cached_foreign_rows(map_screen, owner)
    battle_royale = queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE,
                                              map_screen.world.scenario_settings)
    shown = 0
    for attr, color, _actions, _fallback in FOREIGN_ROWS:
        button = getattr(map_screen, attr)
        row = rows.get(attr)
        # Battle royale has no diplomacy but war.
        if row is None or (battle_royale and attr != "btn_war"):
            button.visible = False
            continue
        _action, allowed, label, response, reason = row
        set_btn(button, True, allowed, label, color)
        button.right_image = map_screen.ai_response_images.get(response)
        button.right_image_tooltip = _capitalized(reason)
        # The shown rows close up, with no gaps for the hidden ones.
        button.country_action_base_y = ACTION_BTN_START_Y + ACTION_BTN_STEP_Y * shown
        shown += 1
    layout_country_action_buttons(map_screen)


def _update_player_province_buttons(map_screen, owner):
    has_player_units = queries.has_units_in_province(map_screen.session.player_country, map_screen.selected_province)
    is_land = not queries.is_water_province(map_screen.selected_province)

    set_orders_or_battle(map_screen, set_btn, has_player_units)
    if owner == map_screen.session.player_country:
        set_btn(map_screen.btn_go_production, True, is_land, "Production", "orange")
    elif queries.is_playable(owner, map_screen.world.nation_data):
        _update_foreign_country_buttons(map_screen, owner)


def update_button_states(map_screen):
    """Dynamically updates button visibility, colors, and text every frame using explicit attributes."""

    for el in map_screen.elements:
        el.visible = False

    layout_country_action_buttons(map_screen)

    is_sel = bool(map_screen.selected_province)

    if map_screen.session.selection_mode:
        _update_selection_mode_buttons(map_screen)
        return

    _update_view_toggles(map_screen)

    # A map can briefly be displayed after country selection has ended but
    # before a playable country has been assigned (for example, while a saved
    # or networked session is being handed off).  "None" is a sentinel, not a
    # nation_data key, so it must not enter the player diplomacy UI below.
    # Leave the map controls and a way to close the selection/exit available,
    # but expose no country-owned actions until the state has a real owner.
    has_player_country = map_screen.session.player_country in map_screen.world.nation_data
    is_thinking = map_screen.session.ai_is_thinking or map_screen.session.is_refreshing or map_screen.session.is_saving
    map_screen.btn_unit_events.visible = (
        not map_screen.hide_resource_hud
        and (has_player_country or map_screen.session.player_country == "Spectator")
        and not is_thinking and not map_screen.session.viewing_ai_moves)
    map_screen.btn_unit_events.notification_count = map_screen._unit_event_unread
    if map_screen.session.player_country != "Spectator" and not has_player_country:
        _update_unassigned_viewer_buttons(map_screen, is_sel, is_thinking)
        return

    _update_unit_view_buttons(map_screen, is_sel, is_thinking)

    _update_turn_buttons(map_screen, is_sel, is_thinking)
    _update_gameplay_buttons(map_screen, is_sel, is_thinking)

    map_screen.btn_exit_to_menu.visible = not is_sel
    map_screen.btn_close_info.visible = is_sel
    if is_sel:
        owner = map_screen.selected_province.get("owner", "Unclaimed")
        if map_screen.session.player_country == "Spectator":
            _update_spectator_province_buttons(map_screen, owner)
        else:
            _update_player_province_buttons(map_screen, owner)
