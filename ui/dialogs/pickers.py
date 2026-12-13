"""Dialog helpers for screens and panels.

Dialog screens call these helpers back, so each function imports its screen locally.
"""


def open_listbox_selector(game_state, title, prompt, items, on_confirm_callback, *, is_enabled=None,
                          close_on_select=True, background_draw=None, selected_value=None):
    """Show a modal list, optionally redrawing its cached background after selections."""
    from ui.dialogs.list_select_screen import ListSelectScreen
    from ui.navigation.screen_runner import run_screen
    screen = ListSelectScreen(game_state, title, prompt, items, on_confirm_callback,
                              is_enabled=is_enabled, close_on_select=close_on_select,
                              background_draw=background_draw, selected_value=selected_value)
    run_screen(screen, map_screen=game_state)


def _clear_phantom_hover(game_state):
    """Drops the hover a blocking sub-screen left behind, like run_screen does."""
    host = getattr(game_state, "map_screen", None) or game_state
    if hasattr(host, "hovered_province"):
        host.hovered_province = None


def open_file_browser(game_state, title, start_dir=None, mode="open_file", extensions=None,
                      on_confirm_callback=None, on_result=None, initial_name=""):
    """In-engine file/folder picker: replaces filedialog.askopenfilename and askdirectory.

    Browses the whole machine -- `start_dir` is only where it opens, never a
    fence. `mode` is "open_file", "select_folder",
    "save_file", or "save_folder". Save modes accept an initial_name.
    Answers on_result with the pick (a path, or None when cancelled); on_confirm_callback, when given, fires only on a real pick.
    """
    def _on_result(picked):
        if picked is not None and on_confirm_callback:
            on_confirm_callback(picked)
        _clear_phantom_hover(game_state)
        if on_result:
            on_result(picked)

    from ui.dialogs.file_browser_screen import run_file_browser
    run_file_browser(title, start_dir, mode=mode, extensions=extensions,
                     game_state=game_state, on_result=_on_result,
                     initial_name=initial_name)
