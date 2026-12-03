"""World news and messages to the player.

The world news (nation_data["GLOBAL_EVENTS"]["log"], newest first) records
wars, factions and peace for everyone; a spectator reads it on the Diplomacy
button. A player's own messages go to their inbox and pop up on the map.
"""

from data.state_access import session_for, world_for

#: How many events the world news keeps.
GLOBAL_EVENT_LIMIT = 30
#: How many messages a player's inbox keeps.
INBOX_LIMIT = 50


def log_global_event(nation_data, event_message):
    """Adds an event to the world news."""
    if "GLOBAL_EVENTS" not in nation_data:
        nation_data["GLOBAL_EVENTS"] = {"is_playable": False, "log": []}
    log = nation_data["GLOBAL_EVENTS"].setdefault("log", [])
    log.insert(0, event_message)
    del log[GLOBAL_EVENT_LIMIT:]


def global_events(nation_data):
    """The world news, newest first."""
    return list(nation_data.get("GLOBAL_EVENTS", {}).get("log", []))


def clear_global_events(nation_data):
    """Empties the world news, for a game that is just starting.

    A scenario file can still hold events from a game its author played. Other
    GLOBAL_EVENTS fields, such as deleted_countries, are not events and stay.
    """
    record = nation_data.get("GLOBAL_EVENTS")
    if isinstance(record, dict):
        record["log"] = []


def notify(context, country, sender, text):
    """A message in the player's inbox, shown as a popup. AI countries get none."""
    if country != session_for(context).human_country:
        return
    world = world_for(context)
    inbox = world.nation_data[country].setdefault("inbox", [])
    inbox.insert(0, {"type": "DIPLOMACY", "sender": sender, "content": text,
                     "date": world.time_manager.get_date_string()})
    del inbox[INBOX_LIMIT:]
