"""States: the named groups of land provinces a province's "state" field puts it in.

A state is only its name. Its provinces are the ones carrying that name, and
they may be split between owners once war moves the borders.
"""

from data.state_access import world_for


def get_state_provinces(context, state):
    """Every province of the named state, or [] for no state."""
    if not state:
        return []
    return [province for province in world_for(context).map_data.values()
            if province.get("state") == state]
