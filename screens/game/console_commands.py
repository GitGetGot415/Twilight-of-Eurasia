"""The console's commands (ui/panels/console.py).

run() splits a line into words, with quotes around a name that has spaces, and
runs the command its first word names. A command gets the map screen, its other
words, and the default country: the one played, or the one open in the
spectator's side panel. "self" names the country played. Names with spaces
need no quotes: a name takes as many words as it needs (take_country). It returns the lines to print, or raises CommandError
with the reason it cannot run. Each command calls the game's own functions.
"""

from dataclasses import dataclass
import difflib
import shlex

from data import queries
from data.queries import equipment
from map_logic import focus_trees, modifiers
from map_logic.diplomacy import faction_actions, peace, puppet_actions, war_actions
from map_logic.scenario_options import grant_equipment, update_script_variable
from screens.setup import player_setup
from ui.panels import dock


class CommandError(Exception):
    """Why a command cannot run, shown in the console."""


@dataclass(frozen=True)
class Command:
    usage: tuple
    about: str
    run: object
    #: Redraw the map's borders and diplomacy after the command.
    redraw: bool = False


# --- Arguments -----------------------------------------------------------------

def _name(map_screen, country):
    return queries.get_country_display_name(country, map_screen.world.nation_data)


def _country_names(map_screen):
    """{country: (ID, name)} in lower case, for every playable country."""
    nation_data = map_screen.world.nation_data
    return {country: (country.casefold(), _name(map_screen, country).casefold())
            for country in nation_data if queries.is_playable(country, nation_data)}


def _exact_country(map_screen, text):
    """The country whose ID or name is exactly text ("self" is the country played), or None."""
    key = text.casefold()
    if key == "self":
        if map_screen.session.human_country is None:
            raise CommandError("You play no country.")
        return map_screen.session.human_country
    exact = [country for country, labels in _country_names(map_screen).items() if key in labels]
    return exact[0] if len(exact) == 1 else None


def find_country(map_screen, text):
    """The country named exactly by text, or the only one whose ID or name contains it."""
    country = _exact_country(map_screen, text)
    if country is not None:
        return country
    key = text.casefold()
    partial = [country for country, labels in _country_names(map_screen).items()
               if any(key in label for label in labels)]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        raise CommandError(f"No country matches {text}.")
    matches = sorted(_name(map_screen, country) for country in partial)
    raise CommandError("Matches: " + ", ".join(matches[:6]) + (", ..." if len(matches) > 6 else ""))


def take_country(map_screen, words):
    """The country named by the first words, as many as its name needs, and the words after it.

    The longest run of words that names a country exactly wins, so a name with
    spaces needs no quotes; failing that, the longest run that is part of only
    one country's name.
    """
    if not words:
        raise CommandError("Name a country.")
    for count in range(len(words), 0, -1):
        country = _exact_country(map_screen, " ".join(words[:count]))
        if country is not None:
            return country, words[count:]
    for count in range(len(words), 1, -1):
        try:
            return find_country(map_screen, " ".join(words[:count])), words[count:]
        except CommandError:
            pass
    return find_country(map_screen, words[0]), words[1:]


def _last_country(map_screen, words, default):
    """The country named by all of words, or the default when there are none."""
    if not words:
        if default is None:
            raise CommandError("Name a country.")
        return default
    country, rest = take_country(map_screen, words)
    if rest:
        raise CommandError(f"Unexpected: {' '.join(rest)}")
    return country


def _living(map_screen, country):
    if country not in queries.get_living_nations(map_screen.world.map_data):
        raise CommandError(f"{_name(map_screen, country)} holds no territory.")
    return country


def _amount(text):
    try:
        return int(text)
    except ValueError:
        raise CommandError(f"{text} is not a whole number.") from None


def _not_played(map_screen, country):
    if country == map_screen.session.human_country:
        raise CommandError("That is the country you play. Use tag first.")


# --- Commands ------------------------------------------------------------------

def _help(map_screen, words, default):
    if words:
        command = COMMANDS.get(words[0].casefold())
        if command is None:
            raise CommandError(f"Unknown command {words[0]}.")
        return [*command.usage, command.about]
    width = max(len(line) for command in COMMANDS.values() for line in command.usage)
    return [f"{line:<{width}}  {command.about if index == 0 else ''}".rstrip()
            for command in COMMANDS.values() for index, line in enumerate(command.usage)]


def _tag(map_screen, words, default):
    if not words:
        raise CommandError("Usage: tag <country|spectator>")
    if [word.casefold() for word in words] == ["spectator"]:
        player_setup.start_spectator(map_screen)
        return ["Spectator"]
    country = _living(map_screen, _last_country(map_screen, words, None))
    player_setup.play_as(map_screen, country)
    return [f"Playing {_name(map_screen, country)}"]


def _political_power(map_screen, words, default):
    if not words:
        raise CommandError("Usage: pp <amount> [country]")
    country = _last_country(map_screen, words[1:], default)
    record = map_screen.world.nation_data[country]
    modifiers.grant_political_power(record, _amount(words[0]))
    return [f"{_name(map_screen, country)}: {record['political_power']:.0f} Political Power"]


def _manpower(map_screen, words, default):
    if not words:
        raise CommandError("Usage: manpower <amount> [country]")
    country = _last_country(map_screen, words[1:], default)
    record = map_screen.world.nation_data[country]
    record["manpower"] = max(0, record.get("manpower", 0) + _amount(words[0]))
    return [f"{_name(map_screen, country)}: {record['manpower']} Manpower"]


def _equipment(map_screen, words, default):
    if len(words) < 2:
        raise CommandError("Usage: equipment <amount> <equipment> [country]")
    amount = _amount(words[0])
    if amount <= 0:
        raise CommandError("Amount must be positive.")
    products = equipment.catalog(queries.get_unit_library(map_screen))[0]
    rest = words[1:]
    for count in range(len(rest), 0, -1):
        try:
            country = _last_country(map_screen, rest[count:], default)
        except CommandError:
            continue
        query = " ".join(rest[:count]).casefold()
        matches = [model for model, product in products.items()
                   if query in (model.casefold(), product.label.casefold())]
        if not matches:
            matches = [model for model, product in products.items()
                       if query in model.casefold() or query in product.label.casefold()]
        if len(matches) == 1:
            model = matches[0]
            break
        if len(matches) > 1:
            labels = [products[m].label for m in matches[:6]]
            raise CommandError("Matches: " + ", ".join(labels) + (", ..." if len(matches) > 6 else ""))
    else:
        raise CommandError(f"No equipment matches {' '.join(rest)}.")
    reason = grant_equipment(map_screen, country, model, amount)
    if reason:
        raise CommandError(reason)
    total = map_screen.world.nation_data[country]["stockpile"][model]
    return [f"{_name(map_screen, country)}: {total:.0f} {products[model].label}"]


def _focus_id(tree, text):
    key = text.casefold()
    return next((node_id for node_id, node in tree.items()
                 if key in (node_id.casefold(), node["name"].casefold())), None)


def _focus(map_screen, words, default):
    world = map_screen.world
    if not words or words[0].casefold() == "current":
        country = _last_country(map_screen, words[1:], default)
        progress = focus_trees.progress_for(world, country)
        node_id = progress.get("active") or progress.get("queued")
        if node_id is None:
            raise CommandError(f"{_name(map_screen, country)} has no focus selected.")
    else:
        # The longest run of words that names a focus of the country named by the rest.
        for count in range(len(words), 0, -1):
            try:
                country = _last_country(map_screen, words[count:], default)
            except CommandError:
                continue
            node_id = _focus_id(focus_trees.tree_for(world, country), " ".join(words[:count]))
            if node_id is not None:
                break
        else:
            raise CommandError(f"No focus matches {' '.join(words)}.")
    reason = focus_trees.complete_focus(map_screen, country, node_id)
    if reason:
        raise CommandError(reason)
    return [f"{_name(map_screen, country)}: {focus_trees.tree_for(world, country)[node_id]['name']} completed"]


def _instant_focus(map_screen, words, default):
    if words:
        raise CommandError("Usage: instant_focus")
    session = map_screen.session
    session.instant_focus = not session.instant_focus
    return [f"Instant focus {'on' if session.instant_focus else 'off'}"]


def _instant_research(map_screen, words, default):
    if words:
        raise CommandError("Usage: instant_research")
    session = map_screen.session
    session.instant_research = not session.instant_research
    return [f"Instant research {'on' if session.instant_research else 'off'}"]


def _research(map_screen, words, default):
    if len(words) < 2:
        raise CommandError("Usage: research <level> <technology> [country]")
    level = _amount(words[0])
    names = {key: queries.get_tech_display_name(key, context=map_screen)
             for key in queries.get_tech_tree(map_screen)}
    rest = words[1:]
    for count in range(len(rest), 0, -1):
        name = " ".join(rest[:count]).casefold()
        tech_key = next((key for key, label in names.items() if name in (key.casefold(), label.casefold())), None)
        if tech_key is not None:
            country = _living(map_screen, _last_country(map_screen, rest[count:], default))
            break
    else:
        raise CommandError(f"No technology matches {' '.join(rest)}.")
    try:
        discarded = queries.set_country_research_level(map_screen, country, tech_key, level)
    except ValueError as error:
        raise CommandError(str(error)) from None
    lines = [f"{_name(map_screen, country)}: {names[tech_key]} {level}"]
    if discarded:
        labels = ", ".join(sorted(names.get(key, key) for key in discarded))
        lines.append(f"Research progress cleared: {labels}")
    return lines


def _two_countries(map_screen, words, usage):
    if not words:
        raise CommandError(f"Usage: {usage}")
    first, rest = take_country(map_screen, words)
    if not rest:
        raise CommandError(f"Usage: {usage}")
    first = _living(map_screen, first)
    second = _living(map_screen, _last_country(map_screen, rest, None))
    if first == second:
        raise CommandError("Name two different countries.")
    return first, second


def _war(map_screen, words, default):
    first, second = _two_countries(map_screen, words, "war <country> <country>")
    world = map_screen.world
    nation_data = world.nation_data
    if queries.are_at_war(first, second, nation_data):
        raise CommandError("They are already at war.")
    if (second in queries.get_imperial_family(first, nation_data)
            and nation_data[first].get("master") != second and nation_data[second].get("master") != first):
        raise CommandError("Inside an overlord family, only a puppet and its direct overlord can go to war.")
    war_actions.finalize_war(world.map_data, nation_data, first, second)
    return [f"War: {_name(map_screen, first)} vs {_name(map_screen, second)}"]


def _peace(map_screen, words, default):
    first, second = _two_countries(map_screen, words, "peace <country> <country>")
    world = map_screen.world
    if not queries.are_at_war(first, second, world.nation_data):
        raise CommandError("They are not at war.")
    war_actions.finalize_neutral(world.nation_data, first, second)
    peace.consolidate_states(map_screen)
    return [f"Peace: {_name(map_screen, first)} and {_name(map_screen, second)}"]


def _faction(map_screen, words, default):
    world = map_screen.world
    nation_data = world.nation_data
    action = words[0].casefold() if words else ""
    if action == "join":
        if len(words) < 2:
            raise CommandError("Usage: faction join <leader> [country]")
        leader, rest = take_country(map_screen, words[1:])
        country = _last_country(map_screen, rest, default)
        if not queries.is_faction_leader(leader, nation_data):
            raise CommandError(f"{_name(map_screen, leader)} leads no faction.")
        if not faction_actions.finalize_faction_join(world.map_data, nation_data, leader, country):
            raise CommandError(f"{_name(map_screen, country)} is in a faction or follows its overlord.")
        return [f"{_name(map_screen, country)} joined {queries.get_country_faction(leader, nation_data)}"]
    if action not in ("create", "leave", "disband"):
        raise CommandError("Usage: faction <create|join|leave|disband> ...")
    country = _last_country(map_screen, words[1:], default)
    faction = queries.get_country_faction(country, nation_data)
    if action == "create":
        if faction:
            raise CommandError(f"{_name(map_screen, country)} is already in {faction}.")
        faction_actions.finalize_create_faction(world.map_data, nation_data, country)
        return [f"Created {queries.get_country_faction(country, nation_data)}"]
    if not faction:
        raise CommandError(f"{_name(map_screen, country)} is in no faction.")
    if action == "disband":
        if not queries.is_faction_leader(country, nation_data):
            raise CommandError(f"Only the leader can disband {faction}.")
        faction_actions.finalize_disband_faction(nation_data, country)
        return [f"Disbanded {faction}"]
    if queries.is_faction_leader(country, nation_data):
        raise CommandError("A leader disbands its faction instead.")
    if not queries.can_choose_own_faction(country, nation_data):
        raise CommandError("A puppet leaves with its overlord.")
    faction_actions.finalize_faction_leave(nation_data, country)
    return [f"{_name(map_screen, country)} left {faction}"]


def _general(map_screen, words, default):
    action = words[0].casefold() if words else ""
    if action not in ("add", "remove") or len(words) < 2:
        raise CommandError("Usage: general <add|remove> <general> [country]")
    rest = words[1:]
    nation_data = map_screen.world.nation_data
    # The longest run of words that names a general of the country named by the rest.
    for count in range(len(rest), 0, -1):
        try:
            country = _last_country(map_screen, rest[count:], default)
        except CommandError:
            continue
        key = " ".join(rest[:count]).casefold()
        general_id = next((general_id for general_id, general in queries.get_generals(country, nation_data).items()
                           if key in (general_id.casefold(), general["name"].casefold())), None)
        if general_id is not None:
            break
    else:
        raise CommandError(f"No general matches {' '.join(rest)}.")
    reason = queries.set_general_active(country, general_id, action == "add", nation_data)
    if reason:
        raise CommandError(reason)
    name = queries.get_generals(country, nation_data)[general_id]["name"]
    return [f"{_name(map_screen, country)}: {name} {'added' if action == 'add' else 'removed'}"]


def _annex(map_screen, words, default):
    if not words:
        raise CommandError("Usage: annex <target> [country]")
    target, rest = take_country(map_screen, words)
    target = _living(map_screen, target)
    country = _last_country(map_screen, rest, default)
    _not_played(map_screen, target)
    if target == country or not puppet_actions.remove_country(map_screen, target, annexer=country):
        raise CommandError("Name two different countries.")
    return [f"{_name(map_screen, country)} annexed {_name(map_screen, target)}"]


def _delete(map_screen, words, default):
    if not words:
        raise CommandError("Usage: delete <country>")
    country = _last_country(map_screen, words, None)
    _not_played(map_screen, country)
    name = _name(map_screen, country)
    puppet_actions.remove_country(map_screen, country)
    return [f"Deleted {name}"]


def _variable(map_screen, words, default):
    records = map_screen.world.script_variables
    if not words:
        return [f"{record['name']} = {record['value']}" for record in records] or ["No scenario variables."]
    # The longest run of words that names a variable; the words after it are the value.
    for count in range(len(words), 0, -1):
        key = " ".join(words[:count]).casefold()
        record = next((record for record in records if record["name"].casefold() == key), None)
        if record is not None:
            value = " ".join(words[count:])
            break
    else:
        raise CommandError(f"No scenario variable {' '.join(words)}.")
    if value:
        reason = update_script_variable(map_screen.world, record["name"], "Set", value)
        if reason and record["value"] != value:
            raise CommandError(reason)
    return [f"{record['name']} = {record['value']}"]


COMMANDS = {
    "help": Command(("help [command]",), "this list, or one command", _help),
    "tag": Command(("tag <country|spectator>",), "play as a country", _tag),
    "pp": Command(("pp <amount> [country]",), "add Political Power", _political_power),
    "manpower": Command(("manpower <amount> [country]",), "add manpower", _manpower),
    "equipment": Command(("equipment <amount> <equipment> [country]",), "add equipment to stockpile", _equipment),
    "focus": Command(("focus [focus|current] [country]",), "finish a focus now",
                     _focus, redraw=True),
    "instant_focus": Command(("instant_focus",), "toggle instant focus completion", _instant_focus),
    "research": Command(("research <level> <technology> [country]",), "set a country's research level", _research),
    "instant_research": Command(("instant_research",), "toggle instant completion on research click", _instant_research),
    "war": Command(("war <country> <country>",), "start a war", _war, redraw=True),
    "peace": Command(("peace <country> <country>",), "end a war", _peace, redraw=True),
    "faction": Command(("faction create [country]", "faction join <leader> [country]",
                        "faction leave [country]", "faction disband [country]"),
                       "found, join, leave, or disband a faction", _faction, redraw=True),
    "general": Command(("general add <general> [country]", "general remove <general> [country]"),
                       "add or remove a general", _general),
    "annex": Command(("annex <target> [country]",), "country takes target's land, even with no land of its own",
                     _annex, redraw=True),
    "delete": Command(("delete <country>",), "remove a country from the map", _delete, redraw=True),
    "var": Command(("var [name] [value]",), "list, show, or set scenario variables", _variable),
    # The console window empties itself (ui/panels/console.py).
    "clear": Command(("clear",), "remove all lines", None),
}


def run(map_screen, text, default):
    """(lines, ok) for one console line."""
    try:
        words = shlex.split(text)
    except ValueError:
        return ["Close the quote."], False
    if not words:
        return [], True
    command = COMMANDS.get(words[0].casefold())
    if command is None:
        close = difflib.get_close_matches(words[0].casefold(), COMMANDS, n=1)
        return [f"Unknown command {words[0]}." + (f" Did you mean {close[0]}?" if close else " Try help.")], False
    if command.run is None:
        return [], True
    try:
        lines = command.run(map_screen, words[1:], default)
    except CommandError as error:
        return [str(error)], False
    map_screen.invalidate_map_presentation_cache()
    if command.redraw:
        map_screen.refresh_diplomacy_maps(land=True)
    return lines, True


def execute(state, map_screen, text):
    """(lines, ok) for a line typed while state is the active screen."""
    if map_screen is None or (state is not map_screen and getattr(state, "map_screen", None) is not map_screen):
        return ["Start a game first."], False
    session = map_screen.session
    default = session.human_country or (dock.country(map_screen) if session.player_country == "Spectator" else None)
    lines, ok = run(map_screen, text, default)
    if ok and state is not map_screen and hasattr(state, "refresh_live_contents"):
        state.refresh_live_contents()
    return lines, ok
