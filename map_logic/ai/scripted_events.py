"""Evaluate and perform scenario scripted events. The event editor reads its choices from this module."""

from dataclasses import dataclass
from functools import partial
from typing import Callable
import random

import data.constants as c
from data import queries
from data.state_access import world_for, session_for
from map_logic import scenario_options, scenario_rules
from map_logic.diplomacy import actions as diplomacy_actions
from map_logic.diplomacy import global_rules
from map_logic.territory import ownership

#: A scripted answer to a request.
ACCEPT, REJECT = "ACCEPT", "REJECT"


@dataclass(frozen=True)
class EventRun:
    """State shared by every condition and action in one pass over the scripted events."""
    context: object
    world: object
    active_nations: set
    human_players: list
    current_turn: int
    preview_request: tuple | None


# --- Conditions ------------------------------------------------------------------------------

def _turn_number(run, _nation, condition):
    op = condition.get("operator", "==")
    return op != "!=" and scenario_rules.compare_number(run.current_turn, op, condition.get("value", ""), int)


def _random_value(run, _nation, condition):
    # A preview must not consume random numbers, so its result is unknown.
    if run.preview_request is not None:
        return None
    value = random.random()
    op = condition.get("operator", "==")
    return op != "!=" and scenario_rules.compare_number(value, op, condition.get("value", ""), float)


def _variable(run, _nation, condition):
    op, value = condition.get("operator", "=="), condition.get("value", "")
    record = scenario_rules.script_variable(run.world, condition.get("variable", ""))
    return scenario_rules.compare_script_variable(record, op, value)


def _living(condition):
    """Require a living target country and a true result for it."""
    return lambda run, nation, target: target in run.active_nations and condition(run, nation, target)


def _nation_rule(rule):
    """Adapt a query that takes (nation, target, nation_data)."""
    return lambda run, nation, target: rule(nation, target, run.world.nation_data)


def _relationship(kind, *, expected=True):
    rule = scenario_options.CONDITIONS[kind]
    return lambda run, nation, target: rule.apply(run.world, nation, target, living=run.active_nations, expected=expected)


def _country_status(kind):
    rule = scenario_options.CONDITIONS[kind]
    return lambda run, country: rule.apply(run.world, country)


def _negated(condition):
    return lambda run, nation, target: not condition(run, nation, target)


# These conditions take a comma-separated list of country IDs. Every country must pass.
def _all_targets(rule):
    """Require a matching result for every country in the list."""
    def evaluate(run, nation, condition):
        targets = [target.strip() for target in str(condition.get("value", "")).split(",") if target.strip()]
        return bool(targets) and all(rule(run, nation, target) for target in targets)
    return evaluate


def _target_or_self(rule):
    """Use the event owner when the country field is blank."""
    return lambda run, nation, condition: rule(run, condition.get("value", "") or nation)


def _received_action(run, _nation, condition):
    # Requests are answered the moment they arrive (see scripted_event_response_preview),
    # so this is only ever true while one is being answered.
    op, value = condition.get("operator", "=="), condition.get("value", "")
    return run.preview_request is not None and value == run.preview_request[1] and op == run.preview_request[2]


def _occupying_core_of(run, nation, condition):
    value = condition.get("value", "")
    return any(province.get("owner") == nation and value in province.get("cores", [])
               for province in run.world.map_data.values())


def _borders(run, nation, condition):
    return scenario_options.CONDITIONS["bordering"].apply(run.world, nation, condition.get("value", ""))


@dataclass(frozen=True)
class Condition:
    evaluate: Callable
    field: str
    help_text: str
    option: scenario_options.Rule | None = None


def _shared_condition(rule):
    def evaluate(run, nation, condition):
        parameters = condition.get("rule_parameters")
        try:
            scenario_options.validate_parameters(rule, parameters)
        except ValueError:
            return False
        return scenario_options.condition_met(run.world, nation, rule, parameters)

    return Condition(evaluate, "scenario_rule", "", rule)


SHARED_CONDITION_IDS = ("research_level", "resource_reserve", "date",
                        "owns_province", "owns_building")


CONDITIONS = {
    'Turn Number': Condition(_turn_number, 'turn', 'Turn Number: Checks if the current game turn matches the specified value'),
    'Variable': Condition(_variable, 'variable', 'Variable: Compares a selected global variable against a static value (supports math operators for numerical variables)'),
    'At War With': Condition(_all_targets(_living(_nation_rule(queries.are_at_war))), 'countries', 'At War With: Checks if the nation is at war with the specified target(s) (comma-separated)'),
    'Is At War': Condition(_target_or_self(lambda run, target: len(queries.get_enemies(target, run.world.nation_data)) > 0), 'country_or_self', 'Is At War: Checks if the target nation (or self if blank) is currently in any war'),
    'In Faction With': Condition(_all_targets(_relationship("in_faction_with")), 'countries', 'In Faction With: Checks if the nation shares a faction with the target(s)'),
    'Not In Faction With': Condition(_all_targets(_relationship("in_faction_with", expected=False)), 'countries', 'Not In Faction With: Checks if the nation does NOT share a faction with the target(s)'),
    'Is In Faction': Condition(_target_or_self(_country_status("in_faction")), 'country_or_self', 'Is In Faction: Checks if the target nation (or self if blank) is currently in any faction'),
    'Not In Faction': Condition(_target_or_self(lambda run, target: (target in run.active_nations and queries.get_country_faction(target, run.world.nation_data) == "")), 'country_or_self', 'Not In Faction: Checks if the target nation (or self if blank) is currently outside every faction'),
    'Is Faction Leader': Condition(_target_or_self(_country_status("faction_leader")), 'country_or_self', 'Is Faction Leader: Checks if the target nation (or self if blank) is the leader of their faction'),
    'Has Truce With': Condition(_all_targets(_relationship("has_truce")), 'countries', 'Has Truce With: Checks if the nation has an active truce with the specified target(s) (comma-separated)'),
    'At Peace With': Condition(_all_targets(_living(_negated(_nation_rule(queries.are_at_war)))), 'countries', 'At Peace With: Checks if the nation is explicitly NOT at war with the target(s)'),
    'Is At Peace': Condition(_target_or_self(lambda run, target: len(queries.get_enemies(target, run.world.nation_data)) == 0), 'country_or_self', 'Is At Peace: Checks if the target nation (or self if blank) is in ZERO wars'),
    'Random (0.00 - 1.00)': Condition(_random_value, 'random', 'Random (0.00 - 1.00): Returns a random value between 0.0 and 1.0'),
    'Received Action': Condition(_received_action, 'received_action', 'Received Action: True while this country answers that request from that sender; pair it with Accept / Reject Proposal'),
    'Country Exists': Condition(_all_targets(lambda run, _nation, target: target in run.active_nations), 'countries', 'Country Exists: Checks if the target(s) currently hold territory on the map'),
    "Country Doesn't Exist": Condition(_all_targets(lambda run, _nation, target: target not in run.active_nations), 'countries', "Country Doesn't Exist: Checks if the target(s) are completely wiped off the map"),
    'Occupying Core Of': Condition(_occupying_core_of, 'country', 'Occupying Core Of: Checks if the nation occupies any core of the target'),
    'Occupying All Cores Of': Condition(lambda run, nation, condition: queries.is_occupying_all_cores(nation, condition.get("value", ""), run.world.map_data), 'compare_countries', 'Occupying All Cores Of: Checks if the nation occupies EVERY core of the target'),
    'Occupying Tile': Condition(lambda run, nation, condition: queries.is_occupying_tiles(nation, condition.get("value", ""), run.world.id_to_province), 'compare_tiles', 'Occupying Tile: Checks if the nation occupies all provinces selected on the map.'),
    'Is AI Controlled': Condition(_target_or_self(lambda run, target: target not in run.human_players and target in run.active_nations), 'country_or_self', 'Is AI Controlled: Checks if the target nation (or self if blank) is controlled by AI'),
    'Is Player Controlled': Condition(_target_or_self(lambda run, target: target in run.human_players and target in run.active_nations), 'country_or_self', 'Is Player Controlled: Checks if the target nation (or self if blank) is controlled by a human'),
    'Bordering': Condition(_borders, 'country', 'Bordering / Not Bordering: Checks physical adjacency to the target'),
    'Not Bordering': Condition(lambda run, nation, condition: not _borders(run, nation, condition), 'country', ''),
    'Guaranteeing': Condition(_all_targets(_relationship("guaranteeing")), 'countries', 'Guaranteeing / Not Guaranteeing: Checks whether this country guarantees each target country'),
    'Not Guaranteeing': Condition(_all_targets(_relationship("guaranteeing", expected=False)), 'countries', ''),
    'Has Military Access Through': Condition(_all_targets(_relationship("has_military_access")), 'countries', "Has / Doesn't Have Military Access Through: Checks whether this country can move through each target country's territory"),
    "Doesn't Have Military Access Through": Condition(_all_targets(_relationship("has_military_access", expected=False)), 'countries', ''),
    'Grants Military Access To': Condition(_all_targets(_relationship("grants_military_access")), 'countries', "Grants / Doesn't Grant Military Access To: Checks whether each target country can move through this country's territory"),
    "Doesn't Grant Military Access To": Condition(_all_targets(_relationship("grants_military_access", expected=False)), 'countries', ''),
    'True': Condition(lambda _run, _nation, _condition: True, 'none', ''),
    'False': Condition(lambda _run, _nation, _condition: False, 'none', ''),
    **{rule.label: _shared_condition(rule) for rule in map(scenario_options.CONDITIONS.__getitem__, SHARED_CONDITION_IDS)},
}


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


def _conditions_met(run, nation, conditions):
    """Evaluate every condition. Do not stop early: each Random condition must draw its number."""
    met = False
    for index, condition in enumerate(conditions):
        definition = CONDITIONS.get(condition.get("type"))
        result = definition.evaluate(run, nation, condition) if definition else False
        met = result if index == 0 else _chain_condition_result(met, result, condition.get("chain", "AND"))
    return met


# --- Actions ---------------------------------------------------------------------------------

def _action_targets(act):
    return [target.strip() for target in str(act.get("target", "None")).split(",") if target.strip()]


def _edit_field(_run, _nation, data, act, *, field):
    value = act.get("message", "")
    if value:
        data[field] = value


def _edit_color(run, nation, data, act):
    value = act.get("message", "")
    if not value:
        return
    try:
        color = tuple(map(int, value.replace(" ", "").split(",")))
    except (ValueError, AttributeError):
        return
    if len(color) == 3:
        data["color"] = list(color)
        if hasattr(run.context, "nation_colors"):
            run.context.nation_colors[nation] = color
        run.context.centers_need_update = True


def _target_provinces(run, act):
    """Yield each living target with each listed province that exists."""
    tiles = [tile.strip() for tile in str(act.get("message", "")).split(",") if tile.strip()]
    for target in _action_targets(act):
        if target not in run.active_nations:
            continue
        for tile in tiles:
            if not tile.isdigit():
                continue
            province = run.world.id_to_province.get(int(tile))
            if province:
                yield target, province


def _give_territory(run, nation, _data, act):
    controller = nation if act.get("ai_generate", False) else None
    for target, province in _target_provinces(run, act):
        ownership.transfer_scenario_province(run.context, province, target, required_controller=controller)


def _spawn_unit(run, nation, _data, act):
    library = queries.get_unit_library(run.context)
    unit_type = act.get("unit_type") or queries.get_unit_for_family_year(
        library, "Infantry Type", c.DEFAULT_EQUIPMENT_YEAR, context=run.context)
    for target, province in _target_provinces(run, act):
        if act.get("ai_generate", False) and province.get("owner") != nation:
            continue
        province.setdefault("units", []).append(
            queries.create_unit_dict(unit_type, target, library, world_for(run.context).nation_data))


def _set_variable(run, _nation, _data, act):
    scenario_rules.update_script_variable(run.world, act.get("target"), act.get("unit_type", "Set"), act.get("message", "0"))


def _send_request(run, nation, target, action):
    # The same checks as the player's buttons; the scripted mark lets an event
    # start a war without a war goal, and global rules may treat it differently.
    done, message = diplomacy_actions.perform(run.context, nation, target, action, scripted=True)
    if not done:
        print(f"[SCRIPTED EVENT] Skipping {action} from {nation} to {target}: {message}")


@dataclass(frozen=True)
class Action:
    run: Callable
    field: str
    help_text: str = ""
    response: tuple | None = None
    edits_identity: bool = False
    option: scenario_options.Rule | None = None


def _shared_action(rule):
    def perform(run, nation, _data, action):
        parameters = action.get("rule_parameters")
        try:
            scenario_options.validate_parameters(rule, parameters)
        except ValueError as error:
            print(f"[SCRIPTED EVENT] Skipping {rule.label} for {nation}: {error}")
        else:
            for target, reason in scenario_options.reward_failures(run.context, nation, rule, parameters):
                label = rule.label
                if len(parameters.get("provinces", ())) > 1:
                    label = scenario_options.describe_parameters(run.world, rule, target)
                print(f"[SCRIPTED EVENT] Skipping {label} for {nation}: {reason}")

    return Action(perform, "scenario_rule", option=rule)


def _request(action, *, help_text=""):
    def send(run, nation, _data, act):
        for target in _action_targets(act):
            if target != "None":
                _send_request(run, nation, target, action)
    return Action(send, "target", help_text)


def _own_action(action):
    """An action with no target country, such as founding a faction."""
    return Action(lambda run, nation, _data, _act: _send_request(run, nation, nation, action), "none")


def _response(action, verdict, *, help_text=""):
    # Nothing to do when the event fires: the answer is read while a request is
    # being answered (scripted_event_response_preview).
    return Action(lambda _run, _nation, _data, _act: None, "target", help_text, (action, verdict))


def _edit(key, field, *, help_text=""):
    return Action(partial(_edit_field, field=key), field, help_text, edits_identity=True)


SHARED_ACTION_IDS = ("research_progress", "research_level", "grant_core", "transfer_province",
                     "queue_building", "advance_building", "add_units", "remove_units", "transfer_units")


ACTIONS = {
    'Justify War Goal': _request("JUSTIFY_WARGOAL", help_text='Justify War Goal / Declare War: Starts justifying a war goal against the target, or declares war on it (an event needs no war goal)'),
    'Declare War': _request("WAR_DECLARATION"),
    'Offer White Peace': _request("WHITE_PEACE", help_text='Offer White Peace: Offers the target peace with the pre-war borders'),
    'Join Faction': _request("JOIN_FACTION_REQ", help_text='Join Faction / Create Faction / Invite to Faction / Leave Faction: Modifies faction alignments'),
    'Create Faction': _own_action("CREATE_FACTION"),
    'Invite to Faction': _request("FACTION_INVITE"),
    'Leave Faction': _own_action("LEAVE_FACTION"),
    'Accept Proposal': _response(None, ACCEPT, help_text='Accept / Reject Proposal: While the conditions hold, answers every request from the target(s); Accept / Reject Military Access answers only that request'),
    'Reject Proposal': _response(None, REJECT),
    'Accept Military Access': _response("REQ_MILITARY_ACCESS", ACCEPT),
    'Reject Military Access': _response("REQ_MILITARY_ACCESS", REJECT),
    'Give Territory': Action(_give_territory, 'territory', help_text="Give Territory: Transfers the selected provinces to the target nation. Check 'Must Control' if they must currently control the tiles to transfer them."),
    'Spawn Unit': Action(_spawn_unit, 'unit', help_text="Spawn Unit: Spawns the specified unit type for the target nation on the selected provinces. Check 'Must Control' if they must currently control the tiles to spawn the unit on them."),
    'Set Variable': Action(_set_variable, 'variable', help_text='Set Variable: Modifies a selected global variable by setting, adding, subtracting, multiplying, or dividing it by a static value.'),
    'Guarantee Independence': _request("GUARANTEE", help_text="Guarantee Independence / Request Military Access: Guarantees the selected country's independence, or asks it for military access."),
    'Request Military Access': _request("REQ_MILITARY_ACCESS"),
    'Edit Name': _edit("name", 'text', help_text='Edit Name / Leader / Title: Changes cosmetic names for the event owner'),
    'Edit Leader Name': _edit("leader_name", 'text'),
    'Edit Leader Title': _edit("leader_title", 'text'),
    'Edit Color': Action(_edit_color, 'color', help_text='Edit Color / Flag / Portrait: Modifies cosmetic visual aspects', edits_identity=True),
    'Edit Flag': _edit("flag_data", 'flag'),
    'Edit Portrait': _edit("portrait_data", 'portrait'),
    **{rule.label: _shared_action(rule) for rule in map(scenario_options.REWARDS.__getitem__, SHARED_ACTION_IDS)},
    scenario_options.GRANT_RESOURCES.label: _shared_action(scenario_options.GRANT_RESOURCES),
}

CHAIN_OPS = ["AND", "OR", "XOR", "NOR", "NAND"]
NUMERIC_OPS = [*scenario_rules.COMPARISON_OPERATORS, *scenario_rules.RANGE_OPERATORS]
TURN_OPS = [op for op in NUMERIC_OPS if op != "!="]


# --- Event processing ------------------------------------------------------------------------

def _scripted_event_response(actions, sender_nation, request_action):
    """Return the last scripted answer matching this request."""
    response = None
    matched = False
    for action in actions:
        definition = ACTIONS.get(action.get("type"))
        if definition is None or definition.response is None:
            continue
        expected_action, verdict = definition.response
        if expected_action not in (None, request_action):
            continue
        if sender_nation in _action_targets(action):
            response = verdict
            matched = True
    return matched, response


def scripted_event_response_preview(context, nation, sender, action):
    """How nation's scripted events answer sender's request: "YES", "NO", "MAYBE"
    (it hangs on a Random condition) or None (no event answers it).

    Changes nothing and draws no random numbers. An accepting event cannot
    break a global rule that binds scripted events.
    """
    response = process_scripted_events(context, preview_request=(nation, sender, action))
    if response in ("YES", "MAYBE"):
        choice = global_rules.Choice(global_rules.is_ai_controlled(context, nation), accepting=True, scripted=True)
        if global_rules.forbidden_reason(context, sender, nation, action, choices=(choice,)):
            return "NO"
    return response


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
    """Processes scenario-specific scripted events for AI nations."""
    world_state = world_for(context)
    session_state = session_for(context)
    if not queries.get_scenario_flag("use_scripted_events", c.DEFAULT_USE_SCRIPTED_EVENTS, world_state.scenario_settings):
        return None

    human_player = session_state.human_country
    run = EventRun(context, world_state, set(queries.get_living_nations(world_state.map_data)),
                   [human_player] if human_player else [],
                   queries.get_total_turns(world_state.time_manager), preview_request)
    preview_response = None
    preview_unknown = False

    for nation in run.active_nations:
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
                    definition = ACTIONS.get(act.get("type"))
                    if definition is not None:
                        definition.run(run, nation, data, act)
                if event.get("fire_once", True) and index not in fired_events:
                    fired_events.append(index)

    if preview_request is not None:
        if preview_unknown:
            return "MAYBE"
        if preview_response == ACCEPT:
            return "YES"
        if preview_response == REJECT:
            return "NO"
    return None
