"""AI evaluation for political-power decisions using the shared player rules."""

from data.state_access import world_for
from map_logic import decisions


def process_ai_decisions(context, countries=None):
    """Take available decisions in priority order while political power permits."""
    world = world_for(context)
    if countries is None:
        return
    for country_id in sorted(countries):
        sections = decisions.visible_sections(world, country_id)
        available = [
            (dec_id, dec)
            for _cat_id, _cat, rows in sections
            for dec_id, dec, status, _reason in rows
            if status == "available"
        ]
        available.sort(key=lambda item: (-item[1].get("priority", 0), item[0]))
        for dec_id, _dec in available:
            status, _ = decisions.decision_status(world, country_id, dec_id)
            if status != "available":
                continue
            try:
                decisions.take_decision(context, country_id, dec_id)
            except ValueError:
                continue
