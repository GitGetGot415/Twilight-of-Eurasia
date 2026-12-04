"""States and their cities.

A state is only its name. Its provinces are the ones carrying that name, and
they may be split between owners once war moves the borders.

One province of each state is its city: it carries the city's name in "city"
and its worth in "victory_points". The map editor places cities; the game
never moves them.
"""

from data.state_access import world_for

# (first province of the map, {state: city province}). Cities never change in
# a game, so the index lives until another map is loaded.
_city_index = (None, {})


def get_state_provinces(context, state):
    """Every province of the named state, or [] for no state."""
    if not state:
        return []
    return [province for province in world_for(context).map_data.values()
            if province.get("state") == state]


def get_cities(context):
    """{state: its city province} for every state with a city."""
    global _city_index
    map_data = world_for(context).map_data
    first = next(iter(map_data.values()), None)
    if _city_index[0] is not first:
        _city_index = (first, {province["state"]: province for province in map_data.values()
                               if province.get("city") and province.get("state")})
    return _city_index[1]


def get_state_city(context, state):
    """The city province of the named state, or None."""
    return get_cities(context).get(state) if state else None


def get_victory_points(province):
    """A city province's victory points; 0 for any other province."""
    return province.get("victory_points", 0) if province.get("city") else 0
