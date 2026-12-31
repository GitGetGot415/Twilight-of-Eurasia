"""Evaluate and perform scenario scripted events.

An event's conditions and actions are the shared rule entries of scenario_options
({"kind": ..., **fields}); a condition also carries its "chain" operator. A few
conditions read the event pass itself, and "answer_request" answers requests. The
event editor reads its choices from CONDITIONS and ACTIONS here."""

from dataclasses import dataclass
import random

from data import queries
from data.state_access import world_for, session_for
from map_logic import scenario_options
from map_logic.scenario_options import Rule

#: A scripted answer to a request.
ACCEPT, REJECT = "ACCEPT", "REJECT"


@dataclass(frozen=True)
class EventRun:
    """State shared by every condition and action in one pass over the scripted events."""
    context: object
    world: object
    active_nations: set
    human_players: list
    preview_request: tuple | None


# --- Conditions ------------------------------------------------------------------------------

def _random_chance(run, _nation, chance):
    # A preview must not consume random numbers, so its result is unknown.
    if run.preview_request is not None:
        return None
    return random.random() < chance


def _received_request(run, _nation, country, request):
    # Requests are answered the moment they arrive (see scripted_event_response_preview),
    # so this is only ever true while one is being answered.
    return run.preview_request is not None and run.preview_request[1:] == (country, request)


def _player_controlled(run, nation, subject=""):
    target = subject or nation
    return target in run.human_players and target in run.active_nations


#: Conditions that read the event pass: apply(run, nation, **fields).
RUN_CONDITIONS = {
    "random": Rule("Random chance", ("chance",), "Random chance {chance}", _random_chance),
    "received_request": Rule("Received request", ("country", "request"), "Receiving {request} from {country}",
                             _received_request),
    "player_controlled": Rule("Is player controlled", ("subject",), "{subject} is player controlled",
                              _player_controlled, optional_fields=("subject",)),
}
CONDITIONS = {**scenario_options.CONDITIONS, **RUN_CONDITIONS}

# Nothing happens when the event fires: the answer is read while a request is
# being answered (scripted_event_response_preview).
ACTIONS = {**scenario_options.REWARDS,
           "answer_request": Rule("Answer requests", ("country", "request", "accept"), "{accept} {request} from {country}",
                                  lambda _context, _actor, **_fields: "")}

CHAIN_OPS = ["AND", "OR", "XOR", "NOR", "NAND"]


def _chain_condition_result(previous, current, chain):
    """Combine conditions with three-valued support for random previews."""
    if chain in ("AND", "NAND"):
        if previous is False or current is False:
            result = False
        elif previous is True and current is True:
            result = True
        else:
            result = None
        return not result if chain == "NAND" and result is not None else result
    if chain in ("OR", "NOR"):
        if previous is True or current is True:
            result = True
        elif previous is False and current is False:
            result = False
        else:
            result = None
        return not result if chain == "NOR" and result is not None else result
    if chain == "XOR":
        return (previous ^ current
                if previous is not None and current is not None else None)
    return previous


def _condition_result(run, nation, entry):
    """True, False, or None while a preview cannot know (a Random Chance)."""
    rule = CONDITIONS[entry["kind"]]
    parameters = scenario_options.entry_parameters(entry)
    if entry["kind"] in RUN_CONDITIONS:
        result = rule.apply(run, nation, **parameters)
    else:
        result = scenario_options.condition_met(run.world, nation, rule, parameters)
    return result if result is None else result != bool(entry.get("not"))


def _conditions_met(run, nation, conditions):
    """Evaluate every condition. Do not stop early: each Random Chance must draw its number."""
    met = False
    for index, condition in enumerate(conditions):
        result = _condition_result(run, nation, condition)
        met = result if index == 0 else _chain_condition_result(met, result, condition.get("chain", "AND"))
    return met


# --- Actions ---------------------------------------------------------------------------------

def _perform_action(run, nation, entry):
    rule = ACTIONS[entry["kind"]]
    for target, reason in scenario_options.reward_failures(run.context, nation, rule,
                                                           scenario_options.entry_parameters(entry)):
        print(f"[SCRIPTED EVENT] Skipping {scenario_options.describe_parameters(run.world, rule, target)} "
              f"for {nation}: {reason}")


# --- Loading ---------------------------------------------------------------------------------

def validate_events(nation_data):
    """Check the conditions and actions of every country's scripted events."""
    for country_id, country in nation_data.items():
        events = country.get("scripted_events", []) if isinstance(country, dict) else []
        if not isinstance(events, list):
            raise ValueError(f"{country_id}: Scripted events must be a list.")
        for number, event in enumerate(events, start=1):
            name = f"{country_id}: Scripted event {number}"
            if not isinstance(event, dict):
                raise ValueError(f"{name} is invalid.")
            conditions = event.get("conditions", [])
            scenario_options.validate_entries(conditions, CONDITIONS, name)
            scenario_options.validate_entries(event.get("actions", []), ACTIONS, name)
            if any(condition.get("chain", "AND") not in CHAIN_OPS for condition in conditions):
                raise ValueError(f"{name}: Invalid chain operator.")


# --- Event processing ------------------------------------------------------------------------

def _scripted_event_response(actions, sender_nation, request_action):
    """Return the last scripted answer matching this request."""
    response = None
    matched = False
    for action in actions:
        if (action.get("kind") == "answer_request" and action.get("country") == sender_nation
                and action.get("request") in (None, request_action)):
            response = ACCEPT if action.get("accept", True) else REJECT
            matched = True
    return matched, response


def scripted_event_response_preview(context, nation, sender, action):
    """How nation's scripted events answer sender's request: "YES", "NO", "MAYBE"
    (it hangs on a Random condition) or None (no event answers it).

    Changes nothing and draws no random numbers.
    """
    return process_scripted_events(context, preview_request=(nation, sender, action))


def _event_can_fire(event, index, fired_events, nation, human_players):
    if index in fired_events and event.get("fire_once", True):
        return False
    trigger = event.get("trigger_type", "AI Only")
    if trigger == "AI Only" and nation in human_players:
        return False
    if trigger == "Player Only" and nation not in human_players:
        return False
    return bool(event.get("conditions", []))


def process_scripted_events(context, preview_request=None):
    """Evaluate scenario events and run their actions or preview a request response."""
    world_state = world_for(context)
    session_state = session_for(context)

    human_player = session_state.human_country
    run = EventRun(context, world_state, set(queries.get_living_nations(world_state.map_data)),
                   [human_player] if human_player else [], preview_request)
    preview_response = None
    preview_unknown = False

    pending = list(run.active_nations)
    while pending:
        for nation in pending:
            if preview_request is not None and nation != preview_request[0]:
                continue
            data = world_state.nation_data.get(nation, {})
            events = data.get("scripted_events", [])
            if not events:
                continue
            fired_events = (data.get("fired_scripted_events", [])
                            if preview_request is not None
                            else data.setdefault("fired_scripted_events", []))

            for index, event in enumerate(events):
                if not _event_can_fire(event, index, fired_events, nation, run.human_players):
                    continue
                met = _conditions_met(run, nation, event["conditions"])

                if preview_request is not None:
                    matched, response = _scripted_event_response(
                        event.get("actions", []), preview_request[1], preview_request[2])
                    if matched and met is None:
                        preview_response = None
                        preview_unknown = True
                    elif matched and met:
                        preview_response = response
                        preview_unknown = False
                    continue

                if met:
                    for act in event.get("actions", []):
                        _perform_action(run, nation, act)
                    if event.get("fire_once", True) and index not in fired_events:
                        fired_events.append(index)
        if preview_request is not None:
            break
        # A country an event brought onto the map (released, or given land) checks its
        # own events the same day, not the next.
        pending = list(set(queries.get_living_nations(world_state.map_data)) - run.active_nations)
        run.active_nations.update(pending)

    if preview_request is not None:
        if preview_unknown:
            return "MAYBE"
        if preview_response == ACCEPT:
            return "YES"
        if preview_response == REJECT:
            return "NO"
    return None
