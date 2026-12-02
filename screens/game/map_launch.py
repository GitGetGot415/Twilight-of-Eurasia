"""Build the map that a menu or setup screen opens.

Each source screen calls one of these helpers from its `prepare_map` hook.
A helper stores the new map in the controller's MAP state.
"""

from data.platform import LoadingSteps


def _map_loading_total(**settings):
    # Map imports the screens that import this module.
    from screens.game.map import Map
    return Map.loading_step_count(**settings)


def _new_map(**settings):
    # screens.game.map imports the screens that import this module.
    from screens.game.map import Map
    return Map(**settings)


def _new_map_steps(*, incremental=True, **settings):
    if incremental:
        # Map imports the screens that import this module.
        from screens.game.map import Map
        return (yield from Map.loading_steps(**settings))
    return _new_map(**settings)


def open_new_map(app, **settings):
    app.states["MAP"] = _new_map(**settings)


def open_new_map_steps(app, **settings):
    return LoadingSteps(_open_new_map_steps(app, **settings), _map_loading_total(**settings))


def _open_new_map_steps(app, **settings):
    game_map = yield from _new_map_steps(**settings)
    app.states["MAP"] = game_map
    return True


def open_saved_map_steps(app, path, *, force_editor=False, history_turn=None):
    return open_new_map_steps(
        app, load_path=path, is_scenario="scenarios" in path,
        force_editor=force_editor, history_turn=history_turn)


def open_saved_map(app, path, *, force_editor=False, history_turn=None):
    open_new_map(app, load_path=path, is_scenario="scenarios" in path,
                 force_editor=force_editor, history_turn=history_turn)
