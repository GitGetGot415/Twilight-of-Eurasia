import data.constants as c
from data import queries

def load_all_country_data():
    """Returns the full dictionary of country objects from cache."""
    return queries.get_country_data()

#: What a nation with no color of its own is drawn in.
DEFAULT_NATION_COLOR = (150, 150, 150)


def effective_nation_color(country, nation_data, default=DEFAULT_NATION_COLOR):
    """Return the display color for `country`, following integrated puppets to their overlord."""
    visited = set()
    current = country
    while current and current not in visited:
        visited.add(current)
        record = nation_data.get(current) if isinstance(nation_data, dict) else None
        if not isinstance(record, dict):
            break
        master = record.get("master", "")
        if (master and master in nation_data
                and record.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED):
            current = master
            continue
        return tuple(record.get("color", default))
    record = nation_data.get(country) if isinstance(nation_data, dict) else None
    if isinstance(record, dict):
        return tuple(record.get("color", default))
    return default


def nation_colors_from(nation_data):
    """{Name: (R, G, B)} for Pygame rendering, from an in-memory nation table.

    The fallback matters: utility entities (Ocean, Lakes, GLOBAL_EVENTS) carry
    no color, and indexing straight into them used to raise. data/map/load_map
    carried its own copy of this comprehension, twice.
    """
    return {name: effective_nation_color(name, nation_data)
            for name in nation_data}


def sync_nation_colors(context):
    """Recompute live display colors from world nation_data when present."""
    nation_data = getattr(getattr(context, "world", None), "nation_data", None)
    if isinstance(nation_data, dict):
        context.nation_colors = nation_colors_from(nation_data)


def get_nation_colors():
    """The same mapping, for the countries as they ship on disk."""
    return nation_colors_from(load_all_country_data())

def get_country_stats(name):
    """Returns the dictionary for a specific country.

    The fallback is DEFAULT_NATION_COLOR rather than a grey of its own: this is
    the disk-side counterpart of nation_colors_from, and the two used to hand
    back different shades for the same missing nation, so a nation colored
    from here came out visibly darker than the same nation everywhere else.
    """
    data = load_all_country_data()
    return data.get(name, {"color": list(DEFAULT_NATION_COLOR)})
