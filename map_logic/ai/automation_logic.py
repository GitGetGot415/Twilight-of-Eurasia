from data.state_access import world_for, session_for
import data.queries as queries
from map_logic.actions import production_actions
from map_logic.ai import ai_construction, ai_armies, ai_research

# --- AUTOMATE THIS TURN ---

def automate_player_construction(context):
    ai_construction.process_ai_economy_decisions(context, countries=[session_for(context).player_country])

def automate_player_movement(context):
    ai_armies.process_ai_unit_orders(context, countries=[session_for(context).player_country])

def automate_player_research(context):
    ai_research.process_ai_research(context, countries=[session_for(context).player_country])


def run_enabled_automation(context, automation):
    """Prepare the current player's next turn in the usual pass order."""
    if automation.get("construction"):
        automate_player_construction(context)
    if automation.get("movement"):
        automate_player_movement(context)
    if automation.get("research"):
        automate_player_research(context)


# --- CLEAR ---

def clear_player_construction(context):
    """Empties the player's construction, deployment and coring queues.

    Deployments hand back their equipment and manpower, and coring orders
    what they paid, as the Production screen's Cancel buttons do.
    """
    world_state = world_for(context)
    player = session_for(context).player_country
    player_data = world_state.nation_data[player]

    player_data["construction"] = []
    for item in player_data.get("deployments", []):
        production_actions.refund_deployment(context, player_data, item)
    player_data["deployments"] = []
    for prov in world_state.map_data.values():
        if prov.get("owner") != player:
            continue
        for item in prov.get("building_queue", []):
            queries.refund_queue_item(player_data, item)
        prov["building_queue"] = []

def clear_player_movement(context):
    world_state = world_for(context)
    session_state = session_for(context)
    player = session_state.player_country
    for prov in world_state.map_data.values():
        for unit in prov.get("units", []):
            if unit.get("owner") == player:
                unit["order"] = {}

def clear_player_research(context):
    world_state = world_for(context)
    session_state = session_for(context)
    player = session_state.player_country
    player_data = world_state.nation_data.get(player, {})
    queue = player_data.get("research_queue", [])
    progress_cache = player_data.setdefault("research_progress", {})
    for project in queue:
        tech_name = project.get("tech_name")
        if tech_name:
            progress_cache[tech_name] = project.get("points_remaining", 0)
    player_data["research_queue"] = []
