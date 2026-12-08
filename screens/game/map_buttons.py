"""Map screen buttons: layout values, construction, and state updates.

screens/game/map.py builds these buttons with render_buttons and refreshes them with update_button_states.
Callers reach these helpers through this module so a replaced helper applies to every caller.

The flag sits in the top-left corner, with resources and the clock in the top
bar. Menu buttons and alerts sit below the resources, map modes sit in the
bottom-right corner, and the inspector docks on the left (ui/panels/dock.py).
"""
from functools import lru_cache
import os
import random

import pygame

import data.constants as c
from data import queries
from map_logic import decisions, focus_trees
from map_logic.diplomacy import actions as diplomacy_actions
from map_logic.system32 import clock
from screens.game import country_summary, spectator_controls
from screens.setup import player_setup
from ui.bars import flag_renderer, top_bar_text, ui_bars
from ui.information import tooltip
from ui.panels import dock
from ui.rendering import symbol_loader
from ui.widgets import ui_elements
from ui.widgets.text_utils import wrap_text
from ui.widgets.ui_elements import Button, HudButton, Slider

# ============================================================================ #
#                                   LAYOUT                                     #
# ============================================================================ #
# Map button positions live here, and shared size presets come from c.SIZES.
# The clock's positions are in ui/bars/top_bar_text.py, the docked panel's in
# ui/panels/dock.py.

# --- The strip under the top bar behind the menu row. It ends where the docked panels start. ---
STRIP_TOP = c.TOP_UI_HEIGHT
STRIP_HEIGHT = dock.TOP - c.TOP_UI_HEIGHT
STRIP_PAD = 6

# --- Menu row, right of the flag ---
MENU_ROW_X = flag_renderer.FLAG_RECT.right + 10
MENU_BUTTON_SIZE = (34, 34)
MENU_ROW_Y = STRIP_TOP + (STRIP_HEIGHT - MENU_BUTTON_SIZE[1]) // 2
MENU_BUTTON_GAP = 4
MENU_ICON_SIZE = 24

# --- Alerts: right of the menu row, each with a warning sign in its corner ---
ALERT_BUTTON_SIZE = (32, 32)
ALERT_GAP = 6
ALERT_ICON_SIZE = 22
ALERT_WARNING_SIZE = 18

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

# --- Map modes: a box of two columns in the bottom-right corner ---
# The left column changes the map itself, the right column what is drawn over
# it, starting with the Land/Naval unit filter.
MAP_MODE_BUTTON_SIZE = (34, 34)
MAP_FILTER_BUTTON_SIZE = (26, 24)
MAP_MODE_GAP = 3
MAP_MODE_PAD = 4
MAP_MODE_MARGIN = 8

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
SELECTION_COUNTRY_RECT = pygame.Rect(SELECTION_PANEL_X, c.TOP_UI_HEIGHT + 8, SELECTION_PANEL_WIDTH, 274)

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


class AlertButton(HudButton):
    """An alert: its subject's icon, with a warning sign in the top-right corner."""
    warning = None

    def draw(self, surface):
        super().draw(surface)
        if self.visible and self.warning is not None:
            surface.blit(self.warning, self.warning.get_rect(topright=(self.rect.right - 2, self.rect.top + 2)))


def draw_system_menu_panel(map_screen, target):
    if map_screen.system_menu_rect is not None:
        ui_elements.draw_hud_frame(target, map_screen.system_menu_rect)
    for element in system_menu_controls(map_screen):
        element.draw(target)


def set_system_menu_open(map_screen, is_open, animate=True):
    slide = dock.slide_of(map_screen, "system_menu")
    if is_open:
        was_open = map_screen.system_menu_open
        map_screen.system_menu_open = True
        if not was_open:
            slide.trigger(c.SCREEN_WIDTH - SYSTEM_MENU_X)
        update_button_states(map_screen)
        return
    if animate and map_screen.system_menu_open and map_screen.system_menu_rect is not None:
        sys_rect = map_screen.system_menu_rect
        dock.push_outgoing(map_screen, sys_rect, slide.offset_x(), c.SCREEN_WIDTH - SYSTEM_MENU_X,
                           lambda target: draw_system_menu_panel(map_screen, target),
                           clip_rect=system_menu_clip_rect(sys_rect))
    map_screen.system_menu_open = False
    slide.clear()
    update_button_states(map_screen)


def toggle_system_menu(map_screen):
    set_system_menu_open(map_screen, not map_screen.system_menu_open)


def system_menu_rect(map_screen):
    """The open system menu's panel, or None while it is closed."""
    if not map_screen.system_menu_open:
        return None
    bottom = map_screen.slider_camera_tilt.rect.bottom + SYSTEM_MENU_PAD + 8
    return pygame.Rect(SYSTEM_MENU_X, SYSTEM_MENU_Y, SYSTEM_MENU_WIDTH, bottom - SYSTEM_MENU_Y)


def system_menu_clip_rect(rect):
    return pygame.Rect(rect.x, rect.y, c.SCREEN_WIDTH - rect.x, rect.height)


def system_menu_controls(map_screen):
    return (
        map_screen.btn_gp_save,
        map_screen.btn_gp_settings,
        map_screen.btn_exit_to_menu,
        map_screen.slider_camera_tilt,
    )


def _build_top_bar_buttons(map_screen):
    """Build the clock controls, Music, and the system menu."""
    size = top_bar_text.CLOCK_BUTTON_SIZE
    y = top_bar_text.TOP_BUTTON_Y
    map_screen.btn_speed_down = HudButton(top_bar_text.SPEED_DOWN_X, y, size, "−",
                                          lambda: map_screen.handle_speed_key(-1))
    map_screen.btn_speed_up = HudButton(top_bar_text.SPEED_UP_X, y, size, "+",
                                        lambda: map_screen.handle_speed_key(1))
    map_screen.btn_clock = HudButton(top_bar_text.CLOCK_X, y, size, "▶", map_screen.handle_pause_key)
    map_screen.btn_system_menu = HudButton(top_bar_text.MENU_BUTTON_X, top_bar_text.MENU_BUTTON_Y,
                                           top_bar_text.MENU_BUTTON_SIZE, "Menu",
                                           lambda: toggle_system_menu(map_screen))

    def closing(action):
        def run():
            set_system_menu_open(map_screen, False, animate=False)
            action()
        return run

    music = top_bar_text.music_button_rect(map_screen.world.time_manager.year)
    music_icon = symbol_loader.get_symbol("Music", 1, fit_size=(20, 20))
    map_screen.btn_gp_music = HudButton(music.x, music.y, music.size, "Music",
                                        closing(lambda: map_screen.change_state("MUSIC_PLAYER")),
                                        image=music_icon, sound_kind="open_music")

    x = SYSTEM_MENU_X + SYSTEM_MENU_PAD
    items = (
        ("btn_gp_save", "Save", map_screen.save_map_data, "click"),
        ("btn_gp_settings", "Settings", lambda: map_screen.change_state("SETTINGS"), "open_settings"),
        ("btn_exit_to_menu", "Exit to Menu", map_screen.exit_to_menu, "back"),
    )
    for index, (attr, label, action, sound_kind) in enumerate(items):
        setattr(map_screen, attr, HudButton(x, SYSTEM_MENU_Y + SYSTEM_MENU_PAD + index * SYSTEM_MENU_STEP_Y,
                                            SYSTEM_MENU_BUTTON_SIZE, label, closing(action),
                                            sound_kind=sound_kind))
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

    # Left to right. update_button_states closes the row up around hidden buttons.
    menu_row = (
        ("btn_gp_decisions", "Decisions", "decisions", lambda: map_screen.change_state("DECISIONS"), "click"),
        ("btn_gp_rd", "Research", "research", research_callback, "research"),
        ("btn_gp_econ", "Construction", "industry",
         spectator_or(spectator_controls.open_spectator_economy_editor, "ECONOMY"), "click"),
        ("btn_gp_production", "Production", "production", lambda: map_screen.change_state("PRODUCTION"), "click"),
        ("btn_gp_deployment", "Recruit & Deploy", "deployment", lambda: map_screen.change_state("DEPLOYMENT"), "click"),
        ("btn_global_econ_overview", "World Economy", "state",
         lambda: spectator_controls.open_global_economy(map_screen), None),
    )
    map_screen.menu_row_buttons = []
    for attr, label, icon_name, action, sound_kind in menu_row:
        button = HudButton(MENU_ROW_X, MENU_ROW_Y, MENU_BUTTON_SIZE, label, action,
                           image=_fitted_icon(icon_name, MENU_ICON_SIZE), sound_kind=sound_kind)
        setattr(map_screen, attr, button)
        map_screen.menu_row_buttons.append(button)

    def open_focus_tree():
        map_screen.change_state("FOCUS_TREE")

    # As in HoI4, an alert shows only while there is something to do.
    alerts = (
        ("btn_decisions_alert", "Decisions available", "decisions", lambda: map_screen.change_state("DECISIONS")),
        ("btn_focus_alert", "No national focus selected", "focus", open_focus_tree),
        ("btn_research_alert", "Free research slot", "research", research_callback),
        ("btn_civilian_alert", "Idle civilian factories: start more construction", "industry",
         lambda: map_screen.change_state("ECONOMY")),
        ("btn_military_alert", "Idle military factories: assign them to production lines",
         "production", lambda: map_screen.change_state("PRODUCTION")),
        ("btn_army_alert", "Units not in an army", "unit", lambda: select_unassigned_units(map_screen)),
    )
    warning = _fitted_icon("warning", ALERT_WARNING_SIZE)
    map_screen.alert_buttons = []
    y = STRIP_TOP + (STRIP_HEIGHT - ALERT_BUTTON_SIZE[1]) // 2
    for attr, label, icon_name, action in alerts:
        button = AlertButton(0, y, ALERT_BUTTON_SIZE, label, action, image=_fitted_icon(icon_name, ALERT_ICON_SIZE))
        button.warning = warning
        setattr(map_screen, attr, button)
        map_screen.alert_buttons.append(button)


def _build_map_mode_buttons(map_screen):
    """Put map layers below a smaller row of filters and overlays."""
    map_layer_buttons = (
        ("btn_view_terrain", "Terrain", "TERRAIN", "terrain"),
        ("btn_view_political", "Political", "POLITICAL", "political"),
        ("btn_view_relations", "Relations", "RELATIONS", "relations"),
        ("btn_view_cores", "Cores", "CORES", "core"),
        ("btn_view_factions", "Factions", "FACTIONS", "faction"),
        ("btn_view_states", "States", "STATES", "state"),
    )
    step_x = MAP_MODE_BUTTON_SIZE[0] + MAP_MODE_GAP
    filter_step = MAP_FILTER_BUTTON_SIZE[0] + MAP_MODE_GAP
    width = len(map_layer_buttons) * step_x - MAP_MODE_GAP + 2 * MAP_MODE_PAD
    height = MAP_MODE_BUTTON_SIZE[1] + MAP_FILTER_BUTTON_SIZE[1] + MAP_MODE_GAP + 2 * MAP_MODE_PAD
    tray = pygame.Rect(0, 0, width, height)
    tray.bottomright = (c.SCREEN_WIDTH - MAP_MODE_MARGIN, c.SCREEN_HEIGHT - MAP_MODE_MARGIN)
    map_screen.map_mode_rect = tray
    top = tray.top + MAP_MODE_PAD
    layer_y = top + MAP_FILTER_BUTTON_SIZE[1] + MAP_MODE_GAP
    for column, (attr, label, layer, icon) in enumerate(map_layer_buttons):
        setattr(map_screen, attr, HudButton(
            tray.left + MAP_MODE_PAD + column * step_x, layer_y, MAP_MODE_BUTTON_SIZE, label,
            lambda layer=layer: map_screen.set_map_layer(layer), image=_fitted_icon(icon, 21),
            tab=True, sound_kind="select_mode"))

    map_screen.unit_view_buttons = {}
    names_x = tray.right - MAP_MODE_PAD - MAP_FILTER_BUTTON_SIZE[0]
    first_filter_x = names_x - len(queries.UNIT_VIEW_FILTERS) * filter_step
    for column, view_filter in enumerate(queries.UNIT_VIEW_FILTERS):
        map_screen.unit_view_buttons[view_filter] = HudButton(
            first_filter_x + column * filter_step, top, MAP_FILTER_BUTTON_SIZE,
            view_filter.title(), lambda view_filter=view_filter: map_screen.set_unit_view_filter(view_filter),
            image=_fitted_icon(view_filter.lower(), 16), sound_kind="select_unit_filter")

    map_screen.btn_toggle_names = HudButton(names_x, top, MAP_FILTER_BUTTON_SIZE, "Names",
                                            map_screen.toggle_country_names, image=_fitted_icon("names", 16))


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


def _build_dock_buttons(map_screen):
    """The docked panel's close button, and the Country tab's buttons."""
    map_screen.btn_close_info = Button(dock.CLOSE_X, dock.TAB_Y, dock.CLOSE_SIZE, "red", "X",
                                       map_screen.close_dock, font_preset="normal", sound_kind="back")

    # Country tab: the foreign set, one button per row of FOREIGN_ROWS.
    map_screen.ai_response_images = _load_ai_response_images()
    map_screen.country_action_buttons = []
    for row, (attr, color, _actions, _fallback) in enumerate(FOREIGN_ROWS):
        _add_country_action_button(map_screen, attr, row, color, "",
                                   lambda a=attr: take_foreign_action(map_screen, a),
                                   font_preset="button_small")

    _add_country_action_button(map_screen, "btn_spec_focus_tree", 0, "blue", "View Focus Tree",
                               lambda: open_spectator_focus_tree(map_screen))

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


def _build_selection_buttons(map_screen):
    """The country selection screen: country pickers, rules, Start, Back and Spectator."""

    def start_spectator_action():
        player_setup.start_spectator(map_screen)
        map_screen.refresh_map_layers("fog")

    def toggle_scripted_events_action():
        if not queries.scenario_has_scripted_events(map_screen.world.nation_data):
            return
        enabled = queries.toggle_scenario_flag(
            map_screen.world.scenario_settings, "use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS)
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
    map_screen.map_mode_buttons = [
        *map_screen.unit_view_buttons.values(),
        map_screen.btn_view_terrain, map_screen.btn_view_political, map_screen.btn_view_relations,
        map_screen.btn_view_cores, map_screen.btn_view_factions, map_screen.btn_view_states,
        map_screen.btn_toggle_names,
    ]
    map_screen.elements = [
        *map_screen.map_mode_buttons,
        *hud_row_buttons(map_screen),
        *top_bar_text.control_buttons(map_screen),
        map_screen.btn_close_info,
        *map_screen.country_action_buttons,
        map_screen.btn_interesting_countries, map_screen.btn_random_country,
        map_screen.btn_back_to_menu, map_screen.btn_spectator,
        map_screen.btn_setup_scripted_events, map_screen.btn_start,
        # The system menu opens over everything else.
        map_screen.btn_gp_save, map_screen.btn_gp_settings,
        map_screen.btn_exit_to_menu,
        map_screen.slider_camera_tilt,
    ]

    for el in map_screen.elements:
        el.visible = False


# ============================================================================ #
#                            DYNAMIC BUTTON UPDATES                            #
# ============================================================================ #

def layout_country_action_buttons(map_screen):
    """Place the shown country-action buttons inside their scroll viewport.

    The viewport is as tall as its buttons, up to dock.ACTIONS_MAX_HEIGHT, and
    is None while none is shown.
    """
    scroll = map_screen.scroll_state("country_actions")
    shown = [button for button in map_screen.country_action_buttons if button.visible]
    if not shown:
        scroll.content_rect = None
        scroll.limit = scroll.value = 0
        return

    content_bottom = max(button.country_action_base_y + button.rect.height for button in shown)
    height = min(dock.ACTIONS_MAX_HEIGHT, content_bottom - dock.ACTIONS_TOP)
    rect = pygame.Rect(dock.PAD, dock.ACTIONS_TOP, dock.INNER_WIDTH, height)
    scroll.content_rect = rect
    scroll.limit = min(0, rect.bottom - content_bottom)
    scroll.scroll_by(0)

    for button in map_screen.country_action_buttons:
        button.rect.y = button.country_action_base_y + scroll.value
        # Screen dispatches button events before the map event handler can
        # consume a pane drag. Do not let clipped-away rows receive that click.
        button.click_guard = lambda r=rect: r.collidepoint(pygame.mouse.get_pos())


def _action_label(nation_data, player, owner, action, allowed, *, time_manager=None):
    """The text of a foreign-country button showing this action."""
    record = nation_data[player]
    if action == "CANCEL_JUSTIFICATION":
        return f"Cancel War Goal ({record['wargoals'][owner]} days)"
    if action == "WAR_DECLARATION":
        truce = record.get("truces", {}).get(owner, 0)
        if not allowed and truce > 0:
            if time_manager is not None:
                return f"Truce until {time_manager.date_string_in_days(truce)}"
            return f"Truce Active ({truce} days)"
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
    time_manager = getattr(world, "time_manager", None)
    at_war = queries.are_at_war(player, owner, world.nation_data)
    rows = {}
    for attr, _color, candidates, fallback in FOREIGN_ROWS:
        if attr == "btn_war" and at_war:
            fallback = "WHITE_PEACE"
        action = next((action for action in candidates
                       if not diplomacy_actions.check(map_screen, player, owner, action)), None)
        if action is not None:
            response, reason = _forecast(map_screen, owner, action)
            rows[attr] = (action, True, _action_label(world.nation_data, player, owner, action, True,
                                                      time_manager=time_manager),
                          response, reason)
        elif fallback is not None:
            reason = diplomacy_actions.check(map_screen, player, owner, fallback)
            rows[attr] = (fallback, False, _action_label(world.nation_data, player, owner, fallback, False,
                                                        time_manager=time_manager),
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
    owner = dock.country(map_screen)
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


def hud_row_buttons(map_screen):
    """The buttons under the top bar: the menu row and the alerts."""
    return [*map_screen.menu_row_buttons, *map_screen.alert_buttons]


def hud_over_map_buttons(map_screen):
    """The menu row, alerts, and map controls shown over map panels."""
    return [*hud_row_buttons(map_screen), *map_screen.map_mode_buttons]


def draw_hud_over_map(map_screen, surface):
    """Draw hud_over_map_buttons and the map-mode box over a screen layered on the map.
    The strips under the top bar are drawn with it (ui_bars.draw_ui_bars)."""
    ui_bars.draw_map_mode_bars(map_screen, surface)
    for button in hud_over_map_buttons(map_screen):
        button.draw(surface)


def draw_hud_button_tooltip(map_screen, surface, buttons=None):
    position = pygame.mouse.get_pos()
    if buttons is None:
        buttons = (map_screen.btn_gp_music, *hud_row_buttons(map_screen), *map_screen.map_mode_buttons)
    for button in buttons:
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
        (map_screen.btn_toggle_names, map_screen.show_country_names)
    ]
    for btn, is_active in toggles:
        btn.visible = True
        btn.is_selected = is_active
    for view_filter, button in map_screen.unit_view_buttons.items():
        button.visible = True
        button.is_selected = view_filter == map_screen.unit_view_filter


def _update_system_menu(map_screen, has_player_country):
    """The Menu button and, while it is open, the system menu's items."""
    map_screen.btn_system_menu.visible = True
    map_screen.btn_system_menu.is_selected = map_screen.system_menu_open
    if not map_screen.system_menu_open:
        return
    for button in (map_screen.btn_gp_settings, map_screen.btn_exit_to_menu, map_screen.slider_camera_tilt):
        button.visible = True
    map_screen.btn_gp_save.visible = True
    map_screen.btn_gp_save.disabled = not has_player_country


def _update_clock_buttons(map_screen, is_saving):
    """The clock buttons beside the date, hidden while a save runs."""
    session = map_screen.session
    for button in (map_screen.btn_speed_down, map_screen.btn_clock, map_screen.btn_speed_up):
        button.visible = not is_saving
    map_screen.btn_speed_down.disabled = session.clock_speed <= clock.SPEEDS[0]
    map_screen.btn_speed_up.disabled = session.clock_speed >= clock.SPEEDS[-1]
    map_screen.btn_clock.is_selected = session.clock_paused
    map_screen.btn_clock.text = "▶" if session.clock_paused else "Ⅱ"


def _alert_state(map_screen):
    """{"focus": bool, "research": bool, "army": the branch of the units not in an
    army or None}, kept until the presentation or the player's focus changes.

    While a day is changing the world on its thread, the last answer is kept.
    """
    world = map_screen.world
    player = map_screen.session.player_country
    progress = focus_trees.progress_for(world, player)
    dec_progress = decisions.progress_for(world, player)
    pp_int = int(world.nation_data.get(player, {}).get("political_power", 0.0))
    cache_key = (map_screen._presentation_cache_revision, player, progress.get("active"),
                 progress.get("queued"), len(progress.get("completed", ())),
                 pp_int, tuple(sorted(dec_progress.get("active", {}).items())),
                 tuple(sorted(dec_progress.get("cooldowns", {}).items())),
                 len(dec_progress.get("completed", ())))
    cached = map_screen._badge_state_cache
    if cached is not None and (cached[0] == cache_key or map_screen.session.world_busy):
        return cached[1]

    tree = focus_trees.tree_for(world, player)
    focus_missing = (not progress.get("active") and not progress.get("queued") and any(
        focus_trees.node_status(tree, progress, node_id, world=world, country_id=player)[0] == "available"
        for node_id in tree))
    unassigned = queries.get_unassigned_army(player, world.nation_data, world.map_data, context=map_screen)
    branches = {map_screen.army_unit_domains.get(unit_id) for unit_id in unassigned["unit_ids"]} - {None}
    army = map_screen.unit_view_filter if map_screen.unit_view_filter in branches else next(iter(sorted(branches)), None)
    state = {
        "decisions": decisions.has_available_decision(world, player),
        "focus": focus_missing,
        "research": bool(queries.has_free_research_slots(player, world.nation_data)),
        "army": army,
    }
    map_screen._badge_state_cache = (cache_key, state)
    return state


def select_unassigned_units(map_screen):
    """The units-not-in-an-army alert: show their branch and select them, as their army card does."""
    branch = _alert_state(map_screen)["army"]
    if branch is None:
        return
    map_screen.set_unit_view_filter(branch)
    map_screen.select_army(c.UNASSIGNED_ARMY_ID)


def _update_menu_row(map_screen):
    """Pack the visible menu buttons and place the active alerts beside them."""
    country = map_screen.session.player_country
    is_spec = country == "Spectator"
    for button in map_screen.menu_row_buttons:
        button.visible = True
    map_screen.btn_global_econ_overview.visible = is_spec

    x = MENU_ROW_X
    for button in map_screen.menu_row_buttons:
        if button.visible:
            button.rect.x = x
            x += button.rect.width + MENU_BUTTON_GAP
    right = x - MENU_BUTTON_GAP
    map_screen.menu_row_rect = pygame.Rect(0, STRIP_TOP, right + STRIP_PAD, STRIP_HEIGHT)

    if is_spec:
        return
    alerts = _alert_state(map_screen)
    industry = (getattr(map_screen, "econ_cache", None) or {}).get("industry")
    construction = map_screen.world.nation_data[country].get("construction", ())
    map_screen.btn_decisions_alert.visible = alerts["decisions"]
    map_screen.btn_focus_alert.visible = alerts["focus"]
    map_screen.btn_research_alert.visible = alerts["research"]
    map_screen.btn_civilian_alert.visible = bool(
        industry and industry["available_civilian"] > c.MAX_FACTORIES_PER_PROJECT * len(construction))
    map_screen.btn_military_alert.visible = bool(industry and industry["military"] > industry["assigned_military"])
    map_screen.btn_army_alert.visible = alerts["army"] is not None
    x = map_screen.menu_row_rect.right + MENU_BUTTON_GAP
    for button in map_screen.alert_buttons:
        if button.visible:
            button.rect.x = x
            x += button.rect.width + ALERT_GAP


def open_spectator_focus_tree(map_screen):
    owner = dock.country(map_screen)
    if map_screen.session.player_country == "Spectator" and focus_trees.tree_for(map_screen.world, owner):
        map_screen.viewing_focus_country = owner
        map_screen.change_state("FOCUS_TREE")


def _update_spectator_country_buttons(map_screen, owner):
    if focus_trees.tree_for(map_screen.world, owner):
        map_screen.btn_spec_focus_tree.visible = True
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


def _update_dock_buttons(map_screen):
    """The docked panel's close button and the buttons of the tab showing."""
    if not dock.is_open(map_screen):
        return
    tab = dock.tab(map_screen)
    country = dock.country(map_screen)
    panel = dock.rect(map_screen)
    map_screen.btn_close_info.visible = True
    map_screen.btn_close_info.rect.topright = (panel.right - dock.PAD, panel.top + 6)

    if tab == "PROVINCE":
        return
    if country is not None and country != map_screen.session.player_country:
        country_summary.prepare_foreign_summary(map_screen, country)
    if map_screen.session.player_country == "Spectator":
        _update_spectator_country_buttons(map_screen, country)
        shown = (button for button in map_screen.country_action_buttons if button.visible)
        for index, button in enumerate(shown):
            button.country_action_base_y = dock.ACTIONS_TOP + index * dock.ACTION_ROW_HEIGHT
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
    is_saving = map_screen.session.is_saving

    _update_view_toggles(map_screen)
    _update_system_menu(map_screen, has_player_country)
    music = map_screen.btn_gp_music
    music.rect.x = top_bar_text.music_button_rect(map_screen.world.time_manager.year).x
    music.visible = True
    music.disabled = is_saving or map_screen.session.world_busy
    if map_screen.session.player_country != "Spectator" and not has_player_country:
        layout_country_action_buttons(map_screen)
        return

    _update_clock_buttons(map_screen, is_saving)
    if not is_saving:
        _update_menu_row(map_screen)
        _update_dock_buttons(map_screen)
    layout_country_action_buttons(map_screen)
