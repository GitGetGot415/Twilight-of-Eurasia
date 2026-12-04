"""Map screen buttons: layout values, construction, and state updates.

screens/game/map.py builds these buttons with render_buttons and refreshes them with update_button_states.
Callers reach these helpers through this module so a replaced helper applies to every caller.

The arrangement follows HoI4: the flag in the top-left corner, resources and the
clock in the top bar, a row of menu buttons and the alerts under it, map modes in
the bottom-right corner, and a panel docked on the left for a selected province or
country (ui/panels/dock.py).
"""
from functools import lru_cache
import os
import random

import pygame

import data.constants as c
from data import queries
from map_logic import focus_trees
from map_logic.diplomacy import actions as diplomacy_actions
from map_logic.system32 import turn_manager
from screens.game import country_summary, map_input, spectator_controls
from screens.game.focus_tree import open_focus_tree
from screens.setup import player_setup
from ui.bars import flag_renderer, top_bar_text
from ui.information import tooltip
from ui.panels import dock
from ui.widgets import ui_elements
from ui.widgets.text_utils import wrap_text
from ui.widgets.ui_elements import Button, Slider

# ============================================================================ #
#                                   LAYOUT                                     #
# ============================================================================ #
# Map button positions live here, and shared size presets come from c.SIZES.
# The clock's positions are in ui/bars/top_bar_text.py, the docked panel's in
# ui/panels/dock.py.

# --- Menu row under the top bar, right of the flag ---
MENU_ROW_X = flag_renderer.FLAG_RECT.right + 10
MENU_ROW_Y = c.TOP_UI_HEIGHT + 2
MENU_BUTTON_SIZE = (38, 38)
MENU_BUTTON_GAP = 4
MENU_ICON_SIZE = 26

# --- Alerts: small icons after the menu row ---
ALERT_BUTTON_SIZE = c.SIZES["tiny_square"]
ALERT_GROUP_GAP = 16
ALERT_GAP = 6

# --- System menu: opened by the Menu button at the right of the top bar ---
SYSTEM_MENU_WIDTH = 164
SYSTEM_MENU_PAD = 8
SYSTEM_MENU_X = c.SCREEN_WIDTH - 8 - SYSTEM_MENU_WIDTH
SYSTEM_MENU_Y = c.TOP_UI_HEIGHT + 4
SYSTEM_MENU_BUTTON_SIZE = (SYSTEM_MENU_WIDTH - 2 * SYSTEM_MENU_PAD, 30)
SYSTEM_MENU_STEP_Y = SYSTEM_MENU_BUTTON_SIZE[1] + 4
# The slider label starts 25 pixels above the track; the handle reaches 10 past its ends.
CAMERA_TILT_SLIDER_GAP = 34
CAMERA_TILT_SLIDER_WIDTH = SYSTEM_MENU_BUTTON_SIZE[0] - 20

# --- Map modes: two columns in the bottom-right corner ---
MAP_MODE_BUTTON_SIZE = c.SIZES["small_square"]
MAP_MODE_GAP = 6
MAP_MODE_PAD = 6
MAP_MODE_ROWS = 6
MAP_MODE_RECT = pygame.Rect(0, 0, 2 * MAP_MODE_BUTTON_SIZE[0] + MAP_MODE_GAP + 2 * MAP_MODE_PAD,
                            MAP_MODE_ROWS * MAP_MODE_BUTTON_SIZE[1] + (MAP_MODE_ROWS - 1) * MAP_MODE_GAP
                            + 2 * MAP_MODE_PAD)
MAP_MODE_RECT.bottomright = (c.SCREEN_WIDTH, c.SCREEN_HEIGHT)

# --- Unit filters: a strip above the map modes ---
UNIT_VIEW_BUTTON_COLORS = {"NAVAL": "blue", "LAND": "green", "ALL": "yellow"}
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

# --- Country selection: HoI4's start screen ---
SELECTION_TOP_BUTTON_SIZE = (190, 36)
SELECTION_TOP_BUTTON_Y = (c.TOP_UI_HEIGHT - SELECTION_TOP_BUTTON_SIZE[1]) // 2
SELECTION_BOTTOM_BUTTON_SIZE = (150, 36)
SELECTION_BOTTOM_BUTTON_Y = c.SCREEN_HEIGHT - 8 - SELECTION_BOTTOM_BUTTON_SIZE[1]
SELECTION_PANEL_WIDTH = 316
SELECTION_PANEL_X = c.SCREEN_WIDTH - 8 - SELECTION_PANEL_WIDTH
SELECTION_PANEL_PAD = 8
SELECTION_RULE_SIZE = (SELECTION_PANEL_WIDTH - 2 * SELECTION_PANEL_PAD, 36)
SELECTION_START_SIZE = (SELECTION_PANEL_WIDTH - 2 * SELECTION_PANEL_PAD, 46)
# Rules and Start sit in a box in the bottom-right corner.
SELECTION_START_BOX = pygame.Rect(
    SELECTION_PANEL_X, 0, SELECTION_PANEL_WIDTH,
    SELECTION_RULE_SIZE[1] + SELECTION_START_SIZE[1] + 3 * SELECTION_PANEL_PAD)
SELECTION_START_BOX.bottom = c.SCREEN_HEIGHT - 8
# The chosen country's details sit in the top-right corner.
SELECTION_COUNTRY_RECT = pygame.Rect(SELECTION_PANEL_X, c.TOP_UI_HEIGHT + 8, SELECTION_PANEL_WIDTH, 236)

#: The foreign-country rows of the docked panel's Country tab, one button per row:
#: (button attr, color, actions, fallback). A row shows the first of its actions
#: the player may take now. When none is allowed it shows the fallback greyed
#: out, with the reason on its NO icon, or hides when the fallback is None. An
#: AI's answer to a request shows as a YES or NO icon beside it.
FOREIGN_ROWS = (
    ("btn_war", "red", ("WHITE_PEACE", "WAR_DECLARATION", "CANCEL_JUSTIFICATION", "JUSTIFY_WARGOAL"),
     "WAR_DECLARATION"),
    ("btn_access", "blue", ("CANCEL_MILITARY_ACCESS", "REQ_MILITARY_ACCESS"), "REQ_MILITARY_ACCESS"),
    ("btn_revoke_access", "red", ("REVOKE_MILITARY_ACCESS",), None),
    ("btn_guarantee", "blue", ("REVOKE_GUARANTEE", "GUARANTEE"), "GUARANTEE"),
    ("btn_faction", "green", ("KICK_FACTION_MEMBER", "FACTION_INVITE", "JOIN_FACTION_REQ"), None),
    ("btn_fac_create", "blue", ("CREATE_FACTION",), None),
)
# The diplomacy buttons are only 30px high, so their response prediction uses
# a compact image at the right edge and the smaller shared button font.
AI_RESPONSE_INDICATOR_SIZE = 20
AI_RESPONSE_TOOLTIP_WIDTH = 360


def _fitted_icon(name, size):
    image = ui_elements.UI_ICONS.get(name)
    if image is None:
        return None
    scale = size / max(image.get_size())
    if scale < 1:
        return pygame.transform.scale_by(image, scale)
    return image


def toggle_system_menu(map_screen):
    map_screen.system_menu_open = not map_screen.system_menu_open
    update_button_states(map_screen)


def system_menu_rect(map_screen):
    """The open system menu's panel, or None while it is closed."""
    if not map_screen.system_menu_open:
        return None
    bottom = map_screen.slider_camera_tilt.rect.bottom + SYSTEM_MENU_PAD + 8
    return pygame.Rect(SYSTEM_MENU_X, SYSTEM_MENU_Y, SYSTEM_MENU_WIDTH, bottom - SYSTEM_MENU_Y)


def _build_top_bar_buttons(map_screen):
    """Build the music and clock controls and the system menu."""
    size = top_bar_text.CLOCK_BUTTON_SIZE
    y = top_bar_text.TOP_BUTTON_Y
    clock_x = top_bar_text.date_rect().left - top_bar_text.CLOCK_GAP - size[0]
    speed_down_x = clock_x - top_bar_text.CLOCK_GAP - size[0]
    music_x = speed_down_x - top_bar_text.MUSIC_GAP - size[0]
    map_screen.btn_gp_music = Button(music_x, y, size, "pink", "Music",
                                     lambda: map_screen.change_state("MUSIC_PLAYER"),
                                     image=_fitted_icon("music", size[0] - 8), show_text=False,
                                     sound_kind="open_music")
    map_screen.btn_speed_down = Button(speed_down_x, y, size, "blue", "-",
                                       lambda: map_screen.handle_speed_key(-1))
    map_screen.btn_clock = Button(clock_x, y, size, "green", ">", map_screen.handle_pause_key)
    map_screen.btn_speed_up = Button(top_bar_text.SPEED_UP_X, y, size, "blue", "+",
                                     lambda: map_screen.handle_speed_key(1))
    map_screen.btn_system_menu = Button(top_bar_text.MENU_BUTTON_X, y, top_bar_text.MENU_BUTTON_SIZE, "grey",
                                        "Menu", lambda: toggle_system_menu(map_screen), font_preset="normal")

    def closing(action):
        def run():
            map_screen.system_menu_open = False
            action()
        return run

    x = SYSTEM_MENU_X + SYSTEM_MENU_PAD
    items = (
        ("btn_gp_save", "Save", "pink", map_screen.save_map_data, "click"),
        ("btn_gp_settings", "Settings", "pink", lambda: map_screen.change_state("SETTINGS"), "open_settings"),
        ("btn_refresh_all", "Refresh Maps", "blue", map_screen.refresh_all_maps, "click"),
        ("btn_exit_to_menu", "Exit to Menu", "red", map_screen.exit_to_menu, "back"),
    )
    for index, (attr, label, color, action, sound_kind) in enumerate(items):
        setattr(map_screen, attr, Button(x, SYSTEM_MENU_Y + SYSTEM_MENU_PAD + index * SYSTEM_MENU_STEP_Y,
                                         SYSTEM_MENU_BUTTON_SIZE, color, label, closing(action),
                                         font_preset="normal", sound_kind=sound_kind))
    slider_y = map_screen.btn_exit_to_menu.rect.bottom + CAMERA_TILT_SLIDER_GAP
    map_screen.slider_camera_tilt = Slider(x + 10, slider_y, CAMERA_TILT_SLIDER_WIDTH, "Camera Tilt",
                                           map_screen.camera_tilt_slider_val, map_screen.set_camera_tilt)


def _build_menu_row(map_screen):
    """The row of menu buttons under the top bar, and the alerts after it."""
    def spectator_or(spectator_action, player_state):
        return lambda: (spectator_action(map_screen) if map_screen.session.player_country == "Spectator"
                        else map_screen.change_state(player_state))

    def research_callback():
        if map_screen.session.player_country == "Spectator":
            spectator_controls.spec_select_research_country(map_screen)
        else:
            map_screen.viewing_research_country = ""
            map_screen.change_state("RESEARCH")

    def open_puppets():
        from screens.game.puppets_screen import open_puppets_menu
        open_puppets_menu(map_screen)

    # Left to right. update_button_states closes the row up around hidden buttons.
    menu_row = (
        ("btn_gp_focus", "Focus Tree", "core", lambda: open_focus_tree(map_screen), "click"),
        ("btn_gp_rd", "Research", "research", research_callback, "research"),
        ("btn_gp_diplomacy", "Diplomacy", "paper", map_screen.toggle_own_country_panel, "paper"),
        ("btn_gp_econ", "Economy", "economy(the_economy_of_a_country_to_be_unusually_specific)",
         spectator_or(spectator_controls.open_spectator_economy_editor, "ECONOMY"), "click"),
        ("btn_gp_faction", "Faction", "faction", lambda: map_screen.change_state("FACTION"), "click"),
        ("btn_gp_puppets", "Puppets", "puppet", open_puppets, "puppets"),
        ("btn_gp_automation", "Automation", "settings", lambda: map_screen.change_state("AUTOMATION"), "click"),
        ("btn_global_econ_overview", "World Economy", "state",
         lambda: spectator_controls.open_global_economy(map_screen), None),
        ("btn_multi_turn", "Multi-Turn", "clock", map_screen.trigger_multi_turn, "click"),
    )
    map_screen.menu_row_buttons = []
    for attr, label, icon_name, action, sound_kind in menu_row:
        button = Button(MENU_ROW_X, MENU_ROW_Y, MENU_BUTTON_SIZE, "pink", label, action,
                        image=_fitted_icon(icon_name, MENU_ICON_SIZE), show_text=False,
                        sound_kind=sound_kind)
        setattr(map_screen, attr, button)
        map_screen.menu_row_buttons.append(button)

    alerts = (
        ("btn_news", "Messages and news", "mail", lambda: spectator_controls.open_diplomacy_log(map_screen),
         "paper"),
        ("btn_research_alert", "Free research slot", "research", research_callback, "research"),
    )
    map_screen.alert_buttons = []
    y = MENU_ROW_Y + (MENU_BUTTON_SIZE[1] - ALERT_BUTTON_SIZE[1]) // 2
    for attr, label, icon_name, action, sound_kind in alerts:
        button = Button(0, y, ALERT_BUTTON_SIZE, "yellow", label, action,
                        image=_fitted_icon(icon_name, ALERT_BUTTON_SIZE[1] - 6), show_text=False,
                        sound_kind=sound_kind)
        setattr(map_screen, attr, button)
        map_screen.alert_buttons.append(button)


def _build_map_mode_buttons(map_screen):
    """The map modes in the bottom-right corner and the unit filter strip above them."""
    icons = ui_elements.UI_ICONS
    map_screen.map_mode_rect = MAP_MODE_RECT.copy()
    left = MAP_MODE_RECT.x + MAP_MODE_PAD
    top = MAP_MODE_RECT.y + MAP_MODE_PAD
    step_x = MAP_MODE_BUTTON_SIZE[0] + MAP_MODE_GAP
    step_y = MAP_MODE_BUTTON_SIZE[1] + MAP_MODE_GAP

    # The inner column changes what is drawn over the map, the outer one the map itself.
    # In Preemptive navigation, clicking one of the inner ones while a tile is
    # already selected jumps straight to that mode's screen for it (Orders for
    # Units, Production for Economy) instead of just flipping the map overlay.
    # In Classic navigation it only ever flips the overlay. See
    # screens.game.map_input.navigate_view_mode / data.constants.MAP_NAVIGATION_MODE.
    view_mode_buttons = (
        ("btn_view_resources", "Resources", "RESOURCES", "resource"),
        ("btn_view_blank", "Blank", "BLANK", "blank"),
        ("btn_view_units", "Units", "UNITS", "unit"),
        ("btn_view_economy", "Economy", "ECONOMY", "industry"),
    )
    for row, (attr, label, mode, icon) in enumerate(view_mode_buttons):
        setattr(map_screen, attr, Button(
            left, top + row * step_y, "small_square", "red", label,
            lambda mode=mode: map_input.navigate_view_mode(map_screen, mode), image=icons.get(icon), show_text=False,
            sound_kind="select_view"))
    map_screen.btn_toggle_names = Button(left, top + 4 * step_y, "small_square", "blue", "Names",
                                         map_screen.toggle_country_names, image=icons.get("names"), show_text=False)

    map_layer_buttons = (
        ("btn_view_terrain", "Terrain", "TERRAIN", "terrain"),
        ("btn_view_political", "Political", "POLITICAL", "political"),
        ("btn_view_relations", "Relations", "RELATIONS", "relations"),
        ("btn_view_cores", "Cores", "CORES", "core"),
        ("btn_view_factions", "Factions", "FACTIONS", "faction"),
        ("btn_view_states", "States", "STATES", "state"),
    )
    for row, (attr, label, layer, icon) in enumerate(map_layer_buttons):
        setattr(map_screen, attr, Button(
            left + step_x, top + row * step_y, "small_square", "green", label,
            lambda layer=layer: map_screen.set_map_layer(layer), image=icons.get(icon), show_text=False,
            sound_kind="select_mode"))

    map_screen.unit_view_bar_rect = pygame.Rect(
        MAP_MODE_RECT.right - UNIT_VIEW_BAR_WIDTH, MAP_MODE_RECT.top - UNIT_VIEW_BAR_HEIGHT,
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


def _add_country_action_button(map_screen, attr, row, color, label, action, **appearance):
    base_y = dock.ACTIONS_TOP + dock.ACTION_ROW_HEIGHT * row
    button = Button(dock.PAD, base_y, dock.ACTION_BUTTON_SIZE, color, label, action, **appearance)
    button.country_action_base_y = base_y
    button.right_image_tooltip = ""
    setattr(map_screen, attr, button)
    map_screen.country_action_buttons.append(button)


def _set_dock_tab(map_screen, tab):
    map_screen.dock_tab = tab
    update_button_states(map_screen)


def _build_dock_buttons(map_screen):
    """The docked panel's tabs and close button, and the buttons of each tab."""
    tab_x = dock.PAD
    for attr, label, action in (
            ("btn_dock_province", "Province", lambda: _set_dock_tab(map_screen, "PROVINCE")),
            ("btn_dock_country", "Country", lambda: _set_dock_tab(map_screen, "COUNTRY")),
            ("btn_dock_details", "Details",
             lambda: country_summary.open_country_summary(map_screen, dock.country(map_screen)))):
        setattr(map_screen, attr, Button(tab_x, dock.TAB_Y, dock.TAB_SIZE, "grey", label, action,
                                         font_preset="normal"))
        tab_x += dock.TAB_SIZE[0] + dock.TAB_GAP
    map_screen.btn_close_info = Button(dock.CLOSE_X, dock.TAB_Y, dock.CLOSE_SIZE, "red", "X",
                                       map_screen.close_dock, font_preset="normal", sound_kind="back")

    # Province tab. In Preemptive navigation both route through
    # navigate_view_mode rather than jumping straight to their screen, so
    # clicking them also swaps the view mode over to match (Units for Orders,
    # Economy for Production) instead of leaving it on whatever it last was.
    # In Classic navigation they jump straight there unconditionally instead.
    # See screens.game.map_input.go_to_orders_screen/go_to_production_screen.
    size = dock.PROVINCE_BUTTON_SIZE
    map_screen.btn_go_orders = Button(dock.PAD, dock.PROVINCE_BUTTON_Y, size, "blue", "Give Orders",
                                      lambda: map_input.go_to_orders_screen(map_screen), font_preset="normal")
    map_screen.btn_go_production = Button(dock.PAD + size[0] + dock.PAD, dock.PROVINCE_BUTTON_Y, size, "orange",
                                          "Production", lambda: map_input.go_to_production_screen(map_screen),
                                          font_preset="normal")

    # Country tab: the foreign set, one button per row of FOREIGN_ROWS.
    map_screen.ai_response_images = _load_ai_response_images()
    map_screen.country_action_buttons = []
    for row, (attr, color, _actions, _fallback) in enumerate(FOREIGN_ROWS):
        _add_country_action_button(map_screen, attr, row, color, "",
                                   lambda a=attr: take_foreign_action(map_screen, a),
                                   font_preset="button_small")

    # Spectator god powers. Only one of the buttons sharing a row is shown for a given country.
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
        _add_country_action_button(map_screen, attr, row, color, label,
                                   lambda f=menu_fn: getattr(spectator_controls, f)(map_screen))


def start_selected_country(map_screen):
    """The selection screen's Start button: play the chosen country."""
    if not map_screen.pending_selection:
        return
    player_setup.confirm_player_country(map_screen)
    # Refresh the fog map as soon as the player officially takes control of the country
    map_screen.refresh_map_layers("fog")
    map_screen.update_country_centers()


def select_random_country(map_screen):
    countries = queries.playable_start_countries(map_screen.world.map_data, map_screen.world.nation_data)
    if countries:
        country = random.choice(sorted(countries))
        player_setup.preselect_player_country(map_screen, country)
        map_screen.focus_camera_on_country(country, animate=True)


def _build_selection_buttons(map_screen):
    """The country selection screen: country pickers, rules, Start, Back and Spectator."""

    def start_spectator_action():
        player_setup.start_spectator(map_screen)
        map_screen.refresh_map_layers("fog")

    def toggle_scripted_events_action():
        if not queries.scenario_has_scripted_events(map_screen.world.nation_data):
            return
        enabled = queries.toggle_scenario_flag(
            map_screen.world.scenario_settings, "use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS, persist=False)
        map_screen.show_feedback(f"Scripted Events: {'ON' if enabled else 'OFF'}")

    x = 8
    for attr, label, action in (
            ("btn_interesting_countries", "Interesting Countries",
             lambda: player_setup.open_interesting_countries(map_screen)),
            ("btn_random_country", "Select Random Country", lambda: select_random_country(map_screen))):
        button = Button(x, SELECTION_TOP_BUTTON_Y, SELECTION_TOP_BUTTON_SIZE, "blue", label, action,
                        font_preset="button_small")
        button.fit_text = True
        setattr(map_screen, attr, button)
        x += SELECTION_TOP_BUTTON_SIZE[0] + 8

    map_screen.btn_back_to_menu = Button(8, SELECTION_BOTTOM_BUTTON_Y, SELECTION_BOTTOM_BUTTON_SIZE, "red",
                                         "Back to Menu", map_screen.exit_to_menu, font_preset="normal",
                                         sound_kind="back")
    map_screen.btn_spectator = Button(16 + SELECTION_BOTTOM_BUTTON_SIZE[0], SELECTION_BOTTOM_BUTTON_Y,
                                      SELECTION_BOTTOM_BUTTON_SIZE, "grey", "Spectator Mode",
                                      start_spectator_action, font_preset="normal")

    inner_x = SELECTION_START_BOX.x + SELECTION_PANEL_PAD
    map_screen.btn_setup_scripted_events = Button(
        inner_x, SELECTION_START_BOX.y + SELECTION_PANEL_PAD, SELECTION_RULE_SIZE, "green", "Scripted Events: ON",
        toggle_scripted_events_action, font_preset="button_small")
    map_screen.btn_setup_scripted_events.fit_text = True
    map_screen.btn_start = Button(
        inner_x, SELECTION_START_BOX.bottom - SELECTION_PANEL_PAD - SELECTION_START_SIZE[1], SELECTION_START_SIZE,
        "green", "Start", lambda: start_selected_country(map_screen), sound_kind=None)


def render_buttons(map_screen):
    """Initializes and registers all map screen buttons uniformly."""
    _build_top_bar_buttons(map_screen)
    _build_menu_row(map_screen)
    _build_map_mode_buttons(map_screen)
    _build_dock_buttons(map_screen)
    _build_selection_buttons(map_screen)
    map_screen.selection_start_box = SELECTION_START_BOX.copy()
    map_screen.selection_country_rect = SELECTION_COUNTRY_RECT.copy()

    # The order here is the draw and click order.
    map_screen.elements = [
        map_screen.btn_unit_view_toggle,
        *map_screen.unit_view_buttons.values(),
        map_screen.btn_view_terrain, map_screen.btn_view_political, map_screen.btn_view_relations,
        map_screen.btn_view_cores, map_screen.btn_view_factions, map_screen.btn_view_states,
        map_screen.btn_view_resources, map_screen.btn_view_blank, map_screen.btn_view_units,
        map_screen.btn_view_economy, map_screen.btn_toggle_names,
        *map_screen.menu_row_buttons,
        *map_screen.alert_buttons,
        map_screen.btn_gp_music, map_screen.btn_speed_down, map_screen.btn_clock,
        map_screen.btn_speed_up, map_screen.btn_system_menu,
        map_screen.btn_dock_province, map_screen.btn_dock_country, map_screen.btn_dock_details,
        map_screen.btn_close_info,
        map_screen.btn_go_orders, map_screen.btn_go_production,
        *map_screen.country_action_buttons,
        map_screen.btn_interesting_countries, map_screen.btn_random_country,
        map_screen.btn_back_to_menu, map_screen.btn_spectator,
        map_screen.btn_setup_scripted_events, map_screen.btn_start,
        # The system menu opens over everything else.
        map_screen.btn_gp_save, map_screen.btn_gp_settings,
        map_screen.btn_refresh_all, map_screen.btn_exit_to_menu,
        map_screen.slider_camera_tilt,
    ]

    for el in map_screen.elements:
        el.visible = False


# ============================================================================ #
#                            DYNAMIC BUTTON UPDATES                            #
# ============================================================================ #

def set_orders_or_battle(map_screen, set_btn, has_player_units):
    """Shows the Orders entry point for both quiet and contested tiles.

    Battle management lives inside Orders, alongside Disband/Upgrade/Bombard
    and retreat orders, so selecting a contested tile never skips the order
    controls.

    Orders needs no units of your own -- an empty tile just opens it blank.
    Somebody else's battle is worth reading -- it is how you find out whether
    the front you are about to walk into is already collapsing -- and Orders
    refuses to edit units you do not command, so viewing costs nothing. What
    gates it is fog of war.
    """
    province = map_screen.selected_province
    visible = queries.is_province_visible(map_screen, province["id"])

    orders_label = "Give Orders" if has_player_units else "View Units"
    set_btn(map_screen.btn_go_orders, visible, visible,
            orders_label, "blue" if has_player_units else "grey")


def layout_country_action_buttons(map_screen):
    """Place the shown country-action buttons inside their scroll viewport.

    The viewport is as tall as its buttons, up to dock.ACTIONS_MAX_HEIGHT, and
    is None while none is shown.
    """
    scroll = map_screen.scroll_state("country_actions")
    shown = [button for button in map_screen.country_action_buttons if button.visible]
    if not shown:
        scroll.content_rect = None
        map_screen.country_actions_scroll_max = 0
        scroll.value = 0
        return

    content_bottom = max(button.country_action_base_y + button.rect.height for button in shown)
    height = min(dock.ACTIONS_MAX_HEIGHT, content_bottom - dock.ACTIONS_TOP)
    rect = pygame.Rect(dock.PAD, dock.ACTIONS_TOP, dock.INNER_WIDTH, height)
    scroll.content_rect = rect
    map_screen.country_actions_scroll_max = max(0, content_bottom - rect.bottom)
    scroll.value = max(0, min(scroll.value, map_screen.country_actions_scroll_max))

    for button in map_screen.country_action_buttons:
        button.rect.y = button.country_action_base_y - scroll.value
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


def draw_alert_divider(map_screen, surface):
    if map_screen.btn_news.visible:
        alert_rect = map_screen.btn_news.rect
        x = alert_rect.left - ALERT_GROUP_GAP // 2
        pygame.draw.line(surface, c.UI_TEXT_MUTED, (x, alert_rect.top + 3), (x, alert_rect.bottom - 4))


def draw_hud_button_tooltip(map_screen, surface):
    position = pygame.mouse.get_pos()
    for button in (*map_screen.menu_row_buttons, *map_screen.alert_buttons, map_screen.btn_gp_music):
        if button.visible and button.rect.collidepoint(position):
            label = map_screen.small_font.render(button.text, True, (255, 255, 255))
            tooltip.draw_text_tooltip(surface, (label,), position)
            return


def set_btn(btn, visible, enabled, text, color="green"):
    """Shorthand for the per-frame visible/enabled/text/color updates below."""
    if btn:
        btn.apply_state(visible=visible, enabled=enabled, text=text, color=color)


def _update_selection_mode_buttons(map_screen):
    pending = bool(map_screen.pending_selection)
    map_screen.btn_interesting_countries.visible = player_setup.can_open_interesting_countries(map_screen)
    map_screen.btn_random_country.visible = True
    map_screen.btn_back_to_menu.visible = True
    map_screen.btn_spectator.visible = True

    has_events = queries.scenario_has_scripted_events(map_screen.world.nation_data)
    events_enabled = queries.get_scenario_flag("use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS,
                                               map_screen.world.scenario_settings)
    map_screen.btn_setup_scripted_events.apply_state(
        visible=True, enabled=has_events,
        text=f"Scripted Events: {'ON' if events_enabled else 'OFF'}" if has_events else "No Scripted Events",
        color=ui_elements.on_off_color(events_enabled) if has_events else "grey")
    map_screen.btn_start.apply_state(visible=True, enabled=pending, text="Start",
                                     color="green" if pending else "grey")


def _update_view_toggles(map_screen):
    toggles = [
        (map_screen.btn_view_terrain, map_screen.base_layer == "TERRAIN"),
        (map_screen.btn_view_political, map_screen.base_layer == "POLITICAL"),
        (map_screen.btn_view_relations, map_screen.base_layer == "RELATIONS"),
        (map_screen.btn_view_cores, map_screen.base_layer == "CORES"),
        (map_screen.btn_view_factions, map_screen.base_layer == "FACTIONS"),
        (map_screen.btn_view_states, map_screen.base_layer == "STATES"),
        (map_screen.btn_view_resources, map_screen.secondary_mode == "RESOURCES"),
        (map_screen.btn_view_blank, map_screen.secondary_mode == "BLANK"),
        (map_screen.btn_view_units, map_screen.secondary_mode == "UNITS"),
        (map_screen.btn_view_economy, map_screen.secondary_mode == "ECONOMY"),
        (map_screen.btn_toggle_names, map_screen.show_country_names)
    ]
    for btn, is_active in toggles:
        btn.visible = True
        btn.is_selected = is_active


def _update_system_menu(map_screen, has_player_country):
    """The Menu button and, while it is open, the system menu's items."""
    map_screen.btn_system_menu.visible = True
    map_screen.btn_system_menu.is_selected = map_screen.system_menu_open
    if not map_screen.system_menu_open:
        return
    for button in (map_screen.btn_gp_settings, map_screen.btn_refresh_all,
                   map_screen.btn_exit_to_menu, map_screen.slider_camera_tilt):
        button.visible = True
    map_screen.btn_gp_save.visible = True
    map_screen.btn_gp_save.disabled = not has_player_country or map_screen.session.viewing_ai_moves


def _update_unit_view_buttons(map_screen, is_thinking):
    """Show or hide the unit filter controls. The open system menu covers them."""
    unit_view_visible = not is_thinking and not map_screen.hide_hud and not map_screen.system_menu_open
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


def _update_clock_buttons(map_screen, is_thinking):
    """The clock buttons beside the date, hidden while a multi-turn skip or a save runs."""
    session = map_screen.session
    for button in (map_screen.btn_speed_down, map_screen.btn_clock, map_screen.btn_speed_up):
        button.visible = not is_thinking
    map_screen.btn_speed_down.disabled = session.clock_speed <= turn_manager.SPEEDS[0]
    map_screen.btn_speed_up.disabled = session.clock_speed >= turn_manager.SPEEDS[-1]
    if map_screen.world.time_manager.campaign_ended:
        map_screen.btn_clock.apply_state(enabled=False, text=">", color="grey")
        return
    map_screen.btn_clock.apply_state(enabled=True, text=">" if session.clock_paused else "||",
                                     color="green" if session.clock_paused else "red")


def _alert_state(map_screen):
    """(unread messages, free research slot), kept until the presentation changes."""
    cache_key = (map_screen._presentation_cache_revision, map_screen.session.player_country)
    cached = map_screen._badge_state_cache
    if cached is None or cached[0] != cache_key:
        unread_msgs = queries.get_unread_message_count(
            map_screen.session.player_country, map_screen.world.nation_data)
        free_research = queries.has_free_research_slots(
            map_screen.session.player_country, map_screen.world.nation_data)
        cached = map_screen._badge_state_cache = (cache_key, (unread_msgs, free_research))
    return cached[1]


def _update_menu_row(map_screen):
    """The menu buttons and alerts under the top bar, closed up around hidden ones."""
    country = map_screen.session.player_country
    is_spec = country == "Spectator"
    for button in map_screen.menu_row_buttons:
        button.visible = True
    map_screen.btn_gp_diplomacy.visible = not is_spec
    map_screen.btn_gp_diplomacy.is_selected = dock.is_open(map_screen) and map_screen.selected_province is None
    map_screen.btn_global_econ_overview.visible = is_spec
    map_screen.btn_multi_turn.visible = is_spec and not map_screen.world.time_manager.campaign_ended

    map_screen.btn_gp_focus.disabled = not (focus_trees.has_trees(map_screen.world) if is_spec
                                            else focus_trees.tree_for(map_screen.world, country))
    my_faction = queries.get_country_faction(country, map_screen.world.nation_data)
    map_screen.btn_gp_faction.disabled = (not my_faction or queries.get_scenario_flag(
        "battle_royale", c.DEFAULT_BATTLE_ROYALE, map_screen.world.scenario_settings))
    if country in map_screen.world.nation_data and not is_spec:
        auto = map_screen.world.nation_data[country].get("automation", {})
        map_screen.btn_gp_automation.notification_count = sum(1 for val in auto.values() if val)
    else:
        map_screen.btn_gp_automation.notification_count = 0

    unread_msgs, free_research = _alert_state(map_screen)
    map_screen.btn_news.visible = True
    map_screen.btn_news.notification_count = unread_msgs
    map_screen.btn_research_alert.visible = bool(free_research) and not is_spec

    x = MENU_ROW_X
    for button in map_screen.menu_row_buttons:
        if button.visible:
            button.rect.x = x
            x += button.rect.width + MENU_BUTTON_GAP
    x += ALERT_GROUP_GAP - MENU_BUTTON_GAP
    for button in map_screen.alert_buttons:
        if button.visible:
            button.rect.x = x
            x += button.rect.width + ALERT_GAP
    map_screen.menu_row_rect = pygame.Rect(MENU_ROW_X, MENU_ROW_Y, x - ALERT_GAP - MENU_ROW_X, MENU_BUTTON_SIZE[1])


def _update_spectator_country_buttons(map_screen, owner):
    if not queries.is_playable(owner, map_screen.world.nation_data):
        return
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
        button.country_action_base_y = dock.ACTIONS_TOP + dock.ACTION_ROW_HEIGHT * shown
        shown += 1


def _update_province_tab(map_screen):
    province = map_screen.selected_province
    owner = province.get("owner", "Unclaimed")
    is_land = not queries.is_water_province(province)
    if map_screen.session.player_country == "Spectator":
        # Allow Spectator to view production lines
        set_btn(map_screen.btn_go_production, True, is_land, "View Production", "orange")
        set_orders_or_battle(map_screen, set_btn, False)
        return
    has_player_units = queries.has_units_in_province(map_screen.session.player_country, province)
    set_orders_or_battle(map_screen, set_btn, has_player_units)
    if owner == map_screen.session.player_country:
        set_btn(map_screen.btn_go_production, True, is_land, "Production", "orange")


def _update_dock_buttons(map_screen):
    """The docked panel's tabs, close button and the buttons of the tab showing."""
    if not dock.is_open(map_screen):
        return
    tab = dock.tab(map_screen)
    country = dock.country(map_screen)
    map_screen.btn_close_info.visible = True
    has_province = map_screen.selected_province is not None
    map_screen.btn_dock_province.visible = has_province
    map_screen.btn_dock_country.visible = country is not None
    map_screen.btn_dock_details.visible = country is not None
    map_screen.btn_dock_province.is_selected = tab == "PROVINCE"
    map_screen.btn_dock_country.is_selected = tab == "COUNTRY"
    # The tabs close up when the Province tab is not there.
    x = dock.PAD
    for button in (map_screen.btn_dock_province, map_screen.btn_dock_country, map_screen.btn_dock_details):
        if button.visible:
            button.rect.x = x
            x += button.rect.width + dock.TAB_GAP

    if tab == "PROVINCE":
        _update_province_tab(map_screen)
    elif map_screen.session.player_country == "Spectator":
        _update_spectator_country_buttons(map_screen, country)
    elif country != map_screen.session.player_country and queries.is_playable(country, map_screen.world.nation_data):
        _update_foreign_country_buttons(map_screen, country)


def update_button_states(map_screen):
    """Dynamically updates button visibility, colors, and text every frame using explicit attributes."""

    for el in map_screen.elements:
        el.visible = False
    map_screen.system_menu_rect = system_menu_rect(map_screen)
    map_screen.menu_row_rect = None

    if map_screen.session.selection_mode:
        _update_selection_mode_buttons(map_screen)
        layout_country_action_buttons(map_screen)
        return

    # A map can briefly be displayed after country selection has ended but
    # before a playable country has been assigned (for example, while a saved
    # or networked session is being handed off).  "None" is a sentinel, not a
    # nation_data key, so it must not enter the player diplomacy UI below.
    # Leave the map controls and the system menu available, but expose no
    # country-owned actions until the state has a real owner.
    has_player_country = map_screen.session.player_country in map_screen.world.nation_data
    is_thinking = map_screen.session.ai_is_thinking or map_screen.session.is_refreshing or map_screen.session.is_saving
    busy = is_thinking or map_screen.session.viewing_ai_moves

    _update_view_toggles(map_screen)
    map_screen.btn_gp_music.visible = True
    _update_system_menu(map_screen, has_player_country)
    if map_screen.session.player_country != "Spectator" and not has_player_country:
        layout_country_action_buttons(map_screen)
        return

    _update_unit_view_buttons(map_screen, is_thinking)
    _update_clock_buttons(map_screen, is_thinking)
    if not busy:
        _update_menu_row(map_screen)
    if not is_thinking:
        _update_dock_buttons(map_screen)
    layout_country_action_buttons(map_screen)
