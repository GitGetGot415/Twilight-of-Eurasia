"""Messages to the player.

A player's messages go to their inbox and pop up on the map
(ui/panels/diplomatic_popups.py).
"""

from data.state_access import session_for, world_for

#: How many messages a player's inbox keeps.
INBOX_LIMIT = 50


def notify(context, country, sender, text):
    """A message in the player's inbox, shown as a popup. AI countries get none."""
    if country != session_for(context).human_country:
        return
    world = world_for(context)
    inbox = world.nation_data[country].setdefault("inbox", [])
    inbox.insert(0, {"type": "DIPLOMACY", "sender": sender, "content": text,
                     "date": world.time_manager.get_date_string()})
    del inbox[INBOX_LIMIT:]
