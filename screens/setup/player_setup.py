from data import queries
from ui import sound_effects

# The map imports player_setup. Keep map-screen callbacks local to avoid that cycle.

def select_player_country(map_screen, province):
    owner = province.get("owner", "Unclaimed")
    if owner in map_screen.world.nation_data and map_screen.world.nation_data[owner].get("is_playable"):
        _stage_player_country(map_screen, owner, province)
        sound_effects.play_ui_sound("click_province")
    else:
        map_screen.show_feedback("Cannot select unowned or non-playable territory")


def _stage_player_country(map_screen, country, province):
    map_screen.pending_selection = country
    map_screen.selected_province = province
    if hasattr(map_screen, "focus_camera_on_country"):
        map_screen.focus_camera_on_country(country, animate=True)
    name = queries.get_country_display_name(country, map_screen.world.nation_data)
    map_screen.show_feedback(f"Selected {name}...")


def preselect_player_country(map_screen, country):
    """Stage a recommendation for the map's Confirm and Cancel prompt."""
    if not map_screen.session.selection_mode:
        return
    if country not in queries.playable_start_countries(map_screen.world.map_data, map_screen.world.nation_data):
        name = queries.get_country_display_name(country, map_screen.world.nation_data)
        map_screen.show_feedback(f"{name} cannot be played. Pick a country!")
        return
    _stage_player_country(map_screen, country, None)


def can_open_interesting_countries(map_screen):
    session = map_screen.session
    return (session.selection_mode
            and bool(map_screen.playable_interesting_countries))


def open_interesting_countries(map_screen):
    if can_open_interesting_countries(map_screen):
        map_screen.change_state("COUNTRY_SELECT")


def confirm_player_country(map_screen):
    if map_screen.pending_selection:
        sound_effects.play_ui_sound("start")
        play_as(map_screen, map_screen.pending_selection)


def play_as(map_screen, country):
    """Play country from now on, with its own view of the map (the selection
    screen's Start and the console's tag)."""
    map_screen.session.player_country = country
    map_screen.selected_province = None
    map_screen.hovered_province = None
    map_screen.session.selection_mode = False
    map_screen.pending_selection = None
    map_screen.set_play_view_defaults()
    map_screen.focus_camera_on_country(country, animate=True)
    map_screen.show_feedback(f"Now playing as {country}")
    from screens.game import map_buttons
    map_buttons.render_buttons(map_screen)
    map_screen.refresh_map_layers("relations", "fog")
    map_screen.update_country_centers()

def cancel_selection(map_screen, *, sound_kind="back"):
    map_screen.pending_selection = None
    map_screen.selected_province = None
    if sound_kind is not None:
        sound_effects.play_ui_sound(sound_kind)

def start_spectator(map_screen):
    """Initializes spectator mode, giving the player global vision and no direct control."""
    map_screen.session.player_country = "Spectator"
    map_screen.session.selection_mode = False
    map_screen.pending_selection = None
    map_screen.selected_province = None
    map_screen.hovered_province = None
    # Spectator mode exits the same country-selection presentation as a
    # confirmed nation.  Keep its global permissions separate, but restore the
    # normal operational map layer (units on, country names off).
    map_screen.set_play_view_defaults()
    map_screen.show_feedback("Entered Spectator Mode")

    from screens.game import map_buttons
    map_buttons.render_buttons(map_screen)
    map_screen.refresh_map_layers("relations", "fog")
