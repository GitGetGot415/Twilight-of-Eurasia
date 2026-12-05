from collections import defaultdict

from data import queries
from ui.widgets import text_utils

ROW_NAME_MAX_CHARS = 13

# Long-winded item names shortened so they fit a queue column.
NAME_ABBREVIATIONS = {"Chadian ": "", "Synthetic ": "Syn. "}


def _short_name(name, is_unit):
    for old, new in NAME_ABBREVIATIONS.items():
        name = name.replace(old, new)
    name = queries.get_condensed_unit_name(name) if is_unit else queries.get_condensed_building_name(name)
    return text_utils.truncate_chars(name, ROW_NAME_MAX_CHARS)


def project_text(project, context):
    """A construction project as "<short name> 40%"."""
    cost = queries.get_building_cost(project["building"], context)
    percent = int(100 * project["progress"] / cost) if cost else 100
    return f"{_short_name(project['building'], False)} {percent}%"


def administration_text(order):
    """A coring order as "<name> (Nt)"."""
    return f"{_short_name(order['item_name'], False)} ({order['turns_remaining']}t)"


def deployment_text(item):
    """A unit in training as "<short name> (Nd)"."""
    return f"{_short_name(item['unit'], True)} ({item['days_left']}d)"


def selection_queues(provinces, map_screen):
    """(projects, training) as short texts for the visible tiles of a selection:
    construction and coring, then units in training. None when fog hides it all."""
    visible_by_owner = defaultdict(set)
    b_queue, u_queue = [], []
    for province in provinces:
        if queries.is_province_visible(map_screen, province["id"]):
            visible_by_owner[province.get("owner")].add(province["id"])
            b_queue.extend(administration_text(order) for order in province.get("building_queue", []))
    if not visible_by_owner:
        return None
    for owner, visible_ids in visible_by_owner.items():
        country = map_screen.world.nation_data.get(owner, {})
        b_queue.extend(project_text(project, map_screen) for project in country.get("construction", [])
                       if project["province"] in visible_ids)
        u_queue.extend(deployment_text(item) for item in country.get("deployments", [])
                       if item["province"] in visible_ids)
    return b_queue, u_queue
