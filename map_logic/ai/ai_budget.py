"""Political power the AI can spend while preparing for war."""


def can_spend(country, cost):
    """Keep the declaration cost available for an active war plan."""
    from map_logic.diplomacy.actions import ACTIONS

    reserve = ACTIONS["WAR_DECLARATION"].cost if country.get("war_plan") else 0
    return not cost or country.get("political_power", 0.0) >= cost + reserve
