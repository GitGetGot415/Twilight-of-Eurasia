"""Build the map that a menu or setup screen opens.

Each source screen calls one of these helpers from its `prepare_map` hook.
A helper stores the new map in the controller's MAP state.
"""

from os.path import normcase, realpath

import data.constants as c
from data import queries
from data.platform import LoadingSteps
from ui.rendering import province_pixels


class PreparedScenario:
    """The starting world and presentation data shared by new campaigns."""

    def __init__(self, game_map):
        self.path = normcase(realpath(game_map.load_path))
        self.world = game_map.world
        self.player_country = game_map.session.player_country
        self.id_map = game_map.id_map
        self.nation_colors = game_map.nation_colors
        self.political_layer = game_map._map_surface_cache["political_map"]
        self.country_text_blobs = game_map.country_text_blobs
        self.core_text_blobs = game_map.core_text_blobs
        self.country_entries = game_map.playable_interesting_countries

    def matches(self, path):
        return path is not None and normcase(realpath(path)) == self.path


def prepare_scenario_steps(path):
    settings = {"load_path": path, "is_scenario": True}

    def prepare():
        game_map = yield from _new_map_steps(**settings)
        yield "Preparing Country Selection..."
        province_pixels.for_id_map(game_map.id_map).bounds_of(0)
        for entry in game_map.playable_interesting_countries:
            country = entry["country"]
            record = game_map.world.nation_data[country]
            queries.decode_b64_to_surf(record.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                       is_portrait=True, country_name=country)
            queries.decode_b64_to_surf(record.get("flag_data", "DEFAULT"), c.FLAG_SIZE, country_name=country)
        return PreparedScenario(game_map)

    return LoadingSteps(prepare(), _map_loading_total(**settings) + 1)


def prepared_scenario_for(app, path):
    prepared = app.states["MENU"].prepared_scenario
    return prepared if prepared is not None and prepared.matches(path) else None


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
    if settings.get("is_scenario"):
        settings["prepared"] = prepared_scenario_for(app, settings["load_path"])
    app.states["MAP"] = _new_map(**settings)


def open_new_map_steps(app, **settings):
    return LoadingSteps(_open_new_map_steps(app, **settings), _map_loading_total(**settings))


def _open_new_map_steps(app, **settings):
    game_map = yield from _new_map_steps(**settings)
    app.states["MAP"] = game_map
    return True


def open_saved_map_steps(app, path):
    return open_new_map_steps(app, load_path=path, is_scenario="scenarios" in path)


def open_saved_map(app, path):
    open_new_map(app, load_path=path, is_scenario="scenarios" in path)
