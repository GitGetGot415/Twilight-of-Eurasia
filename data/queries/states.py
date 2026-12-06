"""States and their cities.

A state is only its name. Its provinces are the ones carrying that name, and
they may be split between owners once war moves the borders.

A land state and its city share the name in "state". Positive "victory_points"
identify the city province. The map editor places cities, which stay fixed
during the game.
"""

from data.state_access import world_for

# (first province of the map, {state: city province}, {state: province count}).
# States and cities never change in a game, so the index lives until another
# map is loaded.
_state_index = (None, {}, {})


def get_state_provinces(context, state):
    """Every province of the named state, or [] for no state."""
    if not state:
        return []
    return [province for province in world_for(context).map_data.values()
            if province.get("state") == state]


def _index(context):
    global _state_index
    map_data = world_for(context).map_data
    first = next(iter(map_data.values()), None)
    if _state_index[0] is not first:
        cities, sizes = {}, {}
        for province in map_data.values():
            state = province.get("state")
            if state:
                sizes[state] = sizes.get(state, 0) + 1
                if get_victory_points(province):
                    cities[state] = province
        _state_index = (first, cities, sizes)
    return _state_index


def get_cities(context):
    """{state: its city province} for every state with a city."""
    return _index(context)[1]


def get_state_size(context, state):
    """How many provinces the named state has."""
    return _index(context)[2].get(state, 0)


def get_state_city(context, state):
    """The city province of the named state, or None."""
    return get_cities(context).get(state) if state else None


def get_victory_points(province):
    """A city province's victory points; 0 for any other province."""
    return max(0, province.get("victory_points", 0)) if province.get("state") else 0
