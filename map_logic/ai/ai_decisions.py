"""AI evaluation for political-power decisions using the shared player rules."""

from data import queries
from data.state_access import world_for
from map_logic import decisions
from map_logic.ai import ai_budget


def _has_operation_target(world, country_id, category):
    """Save the operation until there is an enemy in its target area."""
    return any(queries.are_at_war(country_id, province.get("owner"), world.nation_data)
               for state in category["meter"]["operation"]["states"]
               for province in queries.get_state_provinces(world, state))


def process_ai_decisions(context, countries=None):
    """Take available decisions in priority order while political power permits."""
    world = world_for(context)
    if countries is None:
        return
    for country_id in sorted(countries):
        sections = decisions.visible_sections(world, country_id)
        available = [
            (dec_id, dec)
            for _cat_id, category, rows in sections
            for dec_id, dec, status, _reason in rows
            if status == "available" and (not dec.get("execute_operation")
                                          or _has_operation_target(world, country_id, category))
        ]
        available.sort(key=lambda item: (-item[1].get("priority", 0), item[0]))
        for dec_id, decision in available:
            if not ai_budget.can_spend(world.nation_data[country_id], decision.get("cost", 0)):
                continue
            status, _ = decisions.decision_status(world, country_id, dec_id)
            if status != "available":
                continue
            try:
                decisions.take_decision(context, country_id, dec_id)
            except ValueError:
                continue
