from collections import namedtuple
import re

import pygame

import data.constants as c
from data import queries
from ui.dialogs import pickers

from map_logic.diplomacy.puppet_actions import finalize_spectator_country_removal
from map_logic.diplomacy import diplomacy_messages, faction_actions, restrictions, war_actions
from screens.game.research import ResearchCountrySelectScreen
from ui import dialogs
from ui.background_styles import EDITOR_PANEL_STYLES
from ui.navigation import screen_runner
from ui.navigation.screen import EditorFormScreen, NationListOverlayScreen
from ui.widgets import text_utils
from ui.widgets.table_screen import TableColumn, TableScreen
from ui.widgets.text_detail_screen import TextDetailScreen
from ui.widgets.ui_elements import Button, TextField


def force_war_menu(map_screen): 
    open_spectator_action_menu(map_screen, "WAR")

def force_peace_menu(map_screen): 
    open_spectator_action_menu(map_screen, "PEACE")


def _selected_country_for_removal(map_screen):
    if not queries.can_use_spectator_country_actions(map_screen):
        return None
    country = (map_screen.selected_province or {}).get("owner")
    return country if queries.is_playable(country, map_screen.world.nation_data) else None


def _refresh_country_removal(map_screen):
    map_screen.clear_map_unit_selection()
    map_screen.refresh_map_layers(*map_screen.ALL_MAP_LAYERS)
    map_screen.update_country_centers()
    # map_buttons imports these spectator controls before its button helpers exist.
    from screens.game import map_buttons
    map_buttons.update_button_states(map_screen)


def spec_annex_country(map_screen):
    source = _selected_country_for_removal(map_screen)
    if source is None:
        return
    source_name = queries.get_country_display_name(source, map_screen.world.nation_data)
    candidates = sorted(country for country in queries.get_living_nations(map_screen.world.map_data)
                        if country != source and queries.is_playable(country, map_screen.world.nation_data))

    def selected(target):
        if (_selected_country_for_removal(map_screen) != source
                or target not in queries.get_living_nations(map_screen.world.map_data)):
            return
        target_name = queries.get_country_display_name(target, map_screen.world.nation_data)
        if finalize_spectator_country_removal(map_screen, target, source):
            _refresh_country_removal(map_screen)
            map_screen.show_feedback(f"{source_name} annexed {target_name}.")

    pickers.open_listbox_selector(
        map_screen, f"Annex for {source_name}", "Select a country to annex immediately:",
        queries.country_picker_items(candidates, map_screen.world.nation_data), selected)


def spec_delete_country(map_screen):
    country = _selected_country_for_removal(map_screen)
    if country is None:
        return
    name = queries.get_country_display_name(country, map_screen.world.nation_data)

    def confirmed(accepted):
        if not accepted or _selected_country_for_removal(map_screen) != country:
            return
        if finalize_spectator_country_removal(map_screen, country):
            _refresh_country_removal(map_screen)
            map_screen.show_feedback(f"Deleted {name}.")

    dialogs.ask_yes_no(
        "Delete Country", f"Delete {name}? Its territory will become unclaimed. "
        "All its cores and units will be removed. History will remain unchanged.",
        on_result=confirmed, yes_label="Delete", no_label="Cancel")


def _spec_faction_action(map_screen, fn, verb, wants_map_data=False):
    """Applies a one-shot faction change to the selected province's owner.

    Create / leave / disband were three copies of the same six lines, differing
    only in which faction function they called, whether it wanted
    map_data, and the past-tense verb in the feedback line.
    """
    if not map_screen.selected_province: return
    source_nation = map_screen.selected_province.get("owner")
    if wants_map_data:
        fn(map_screen.world.map_data, map_screen.world.nation_data, source_nation)
    else:
        fn(map_screen.world.nation_data, source_nation)
    map_screen.show_feedback(f"{verb} Faction: " + queries.get_country_display_name(
        source_nation, map_screen.world.nation_data))
    map_screen.refresh_diplomacy_maps()

def spec_create_faction(map_screen):
    _spec_faction_action(map_screen, faction_actions.finalize_create_faction, "Created", wants_map_data=True)

def spec_leave_faction(map_screen):
    _spec_faction_action(map_screen, faction_actions.finalize_faction_leave, "Left")

def spec_disband_faction(map_screen):
    _spec_faction_action(map_screen, faction_actions.finalize_disband_faction, "Disbanded")

def spec_join_faction(map_screen):
    open_spectator_action_menu(map_screen, "JOIN_FACTION")

def spec_invite_faction(map_screen):
    open_spectator_action_menu(map_screen, "INVITE_FACTION")

#: One row per spectator force-action. `candidates` picks who may be targeted,
#: `apply` performs it, `feedback` is the confirmation line. Both used to be
#: written as separate if/elif ladders over the same action_type, which is how
#: the two got to disagree about what "playable" meant.
SpectatorAction = namedtuple("SpectatorAction", "candidates apply feedback")


def _enemies_of(map_screen, nation):
    return map_screen.world.nation_data[nation].get("at_war_with", [])


SPECTATOR_ACTIONS = {
    "WAR": SpectatorAction(
        lambda ms, src, living: sorted(
            n for n, d in ms.world.nation_data.items()
            if d.get("is_playable") and n != src and n in living
            and n not in _enemies_of(ms, src)),
        lambda ms, src, tgt: war_actions.finalize_war(ms.world.map_data, ms.world.nation_data, src, tgt),
        "Forced War: {src} vs {tgt}"),
    "PEACE": SpectatorAction(
        lambda ms, src, living: sorted(n for n in _enemies_of(ms, src) if n in living),
        lambda ms, src, tgt: war_actions.finalize_neutral(ms.world.nation_data, src, tgt),
        "Forced Peace: {src} & {tgt}"),
    "JOIN_FACTION": SpectatorAction(
        lambda ms, src, living: sorted(
            n for n in ms.world.nation_data
            if queries.is_faction_leader(n, ms.world.nation_data) and n != src
            and not restrictions.faction_rejoin_block_reason(n, src, ms.world.nation_data)),
        lambda ms, src, tgt: faction_actions.finalize_faction_join(ms.world.map_data, ms.world.nation_data, tgt, src),
        "Forced Join: {src} joined {tgt}"),
    "INVITE_FACTION": SpectatorAction(
        lambda ms, src, living: sorted(
            n for n, d in ms.world.nation_data.items()
            if d.get("is_playable") and not queries.get_country_faction(n, ms.world.nation_data) and n != src
            and not restrictions.faction_rejoin_block_reason(src, n, ms.world.nation_data)),
        lambda ms, src, tgt: faction_actions.finalize_faction_join(ms.world.map_data, ms.world.nation_data, src, tgt),
        "Forced Invite: {tgt} joined {src}"),
}

#: An unrecognised action still opens the picker but does nothing on confirm,
#: which is what the old ladders' `else` branch amounted to.
_UNKNOWN_ACTION = SpectatorAction(
    lambda ms, src, living: sorted(
        n for n, d in ms.world.nation_data.items() if d.get("is_playable") and n != src),
    None, None)


def open_spectator_action_menu(map_screen, action_type):
    if not map_screen.selected_province: return
    source_nation = map_screen.selected_province.get("owner")
    if source_nation in c.UNPLAYABLE_NATIONS: return

    if action_type == "INVITE_FACTION":
        leadership_error = queries.faction_request_leadership_error(
            source_nation, "", "FACTION_INVITE", map_screen.world.nation_data)
        if leadership_error:
            map_screen.show_feedback(leadership_error)
            return

    action = SPECTATOR_ACTIONS.get(action_type, _UNKNOWN_ACTION)
    living_nations = queries.get_living_nations(map_screen.world.map_data)
    items = action.candidates(map_screen, source_nation, living_nations)

    def cb(target_nation):
        if action_type == "INVITE_FACTION":
            leadership_error = queries.faction_request_leadership_error(
                source_nation, target_nation, "FACTION_INVITE", map_screen.world.nation_data)
            if leadership_error:
                map_screen.show_feedback(leadership_error)
                return
        if action.apply:
            if action.apply(map_screen, source_nation, target_nation) is False:
                faction_action = "FACTION_INVITE" if action_type == "INVITE_FACTION" else "JOIN_FACTION_REQ"
                reason = restrictions.faction_request_block_reason(faction_action, source_nation, target_nation,
                                                                  map_screen.world.nation_data)
                map_screen.show_feedback(reason or "The action is no longer available.")
                return
            map_screen.show_feedback(action.feedback.format(
                src=queries.get_country_display_name(source_nation, map_screen.world.nation_data),
                tgt=queries.get_country_display_name(target_nation, map_screen.world.nation_data)))
        map_screen.refresh_diplomacy_maps()

    pickers.open_listbox_selector(
        map_screen,
        f"{action_type} for " + queries.get_country_display_name(source_nation, map_screen.world.nation_data),
        f"Select Target for {action_type}:",
        queries.country_picker_items(items, map_screen.world.nation_data), cb)


def _has_active_countries(map_screen):
    if not queries.get_living_nations(map_screen.world.map_data):
        map_screen.show_feedback("No active countries on map!")
        return False
    return True


def spec_select_research_country(map_screen):
    """Choose View or Edit and a country for the spectator research tree."""
    if not _has_active_countries(map_screen):
        return
    screen_runner._run_pygame_sub_screen(map_screen, ResearchCountrySelectScreen(map_screen))


def open_global_economy(map_screen):
    """Opens a full-screen sortable table of every active country's detailed income."""
    if not _has_active_countries(map_screen):
        return

    active_countries = sorted(queries.get_living_nations(map_screen.world.map_data))
    all_econ = queries.calculate_all_economies(map_screen.world.map_data, map_screen.world.nation_data, context=map_screen)

    def get_stats(cid, res_key):
        d = all_econ[cid]
        bd = d["breakdown"][res_key]
        cur = int(map_screen.world.nation_data.get(cid, {}).get(res_key, 0))
        inc = int(bd["core"] + bd["non_core"] + bd["resources"])
        bld = int(bd["buildings"])
        upk = int(d["upkeep"][res_key])
        net = int(d["total_inc"][res_key] - d["upkeep"][res_key])
        return cur, inc, bld, upk, net

    rows = []
    for cid in active_countries:
        if cid not in all_econ:
            continue
        row = {"country": queries.get_country_display_name(cid, map_screen.world.nation_data)}
        for prefix, res_key in (("p", "manpower"), ("m", "materials"), ("f", "fuel")):
            cur, inc, bld, upk, net = get_stats(cid, res_key)
            row[f"{prefix}_cur"], row[f"{prefix}_inc"] = cur, inc
            row[f"{prefix}_bld"], row[f"{prefix}_upk"], row[f"{prefix}_net"] = bld, upk, net
        rows.append(row)

    columns = [TableColumn("country", "Country", 160, align="left")]
    for group, prefix in (("Manpower", "p"), ("Materials", "m"), ("Fuel", "f")):
        for stat, label in (("cur", "Cur"), ("inc", "Inc"), ("bld", "Bld"), ("upk", "Upk"), ("net", "Net")):
            columns.append(TableColumn(f"{prefix}_{stat}", label, 60, group=group))

    screen_runner._run_pygame_sub_screen(
        map_screen, TableScreen(map_screen, "Global Economy Overview", columns, rows))


def open_spectator_messages(map_screen):
    """Opens a full-screen sortable table of formal diplomatic notices between active countries."""
    if not _has_active_countries(map_screen):
        return

    all_msgs = []
    seen_notices = set()
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    month_pattern = re.compile(r"\b(?:" + "|".join(months) + r")\b")

    def display_date(value):
        return month_pattern.sub(lambda match: match.group()[:3].capitalize(), str(value))

    for c_name, data in map_screen.world.nation_data.items():
        if data.get("is_playable"):
            inbox = data.get("inbox", [])
            for msg in inbox:
                if msg.get("type") != "DIPLOMACY" or diplomacy_messages.is_forwarded(msg):
                    continue
                msg["spectator_read"] = True
                sender = msg.get("sender", "")

                if not sender.startswith("To: "):
                    is_system = diplomacy_messages.is_system_notice(msg)
                    key = diplomacy_messages.system_notice_identity(msg, c_name) if is_system else None
                    if key:
                        if key in seen_notices:
                            continue
                        seen_notices.add(key)
                    date_str = msg.get("date", "Unknown")
                    sort_val = 0
                    try:
                        if date_str != "Unknown":
                            parts = date_str.replace(",", "").replace(" AD", "").split(" ")
                            if len(parts) >= 3:
                                d = int(parts[0])
                                m = months.index(parts[1]) if parts[1] in months else 0
                                y = int(parts[2])
                                sort_val = (y * 360) + (m * 30) + d
                    except ValueError:
                        pass

                    sender_name = queries.get_country_display_name(sender, map_screen.world.nation_data)
                    receiver_name = queries.get_country_display_name(c_name, map_screen.world.nation_data)
                    if is_system:
                        if not diplomacy_messages.is_release_notice(msg):
                            receiver_name = ", ".join(sorted((sender_name, receiver_name)))
                        sender_name = diplomacy_messages.message_author_name(msg, map_screen.world.nation_data)
                    all_msgs.append({
                        "date": date_str,
                        "date_sort": sort_val,
                        "sender": sender_name,
                        "sender_id": sender,
                        "receiver": receiver_name,
                        "receiver_id": c_name,
                        "type": diplomacy_messages.message_category(msg),
                        "message": diplomacy_messages.conversation_message_text(msg, c_name, map_screen.world.nation_data),
                        "system_notice": is_system,
                        "parameters": msg.get("parameters"),
                    })

    all_msgs.sort(key=lambda m: m["date_sort"], reverse=True)

    columns = [
        TableColumn("date", "Date", 130, fmt=display_date, sort_key=lambda r: r["date_sort"]),
        TableColumn("sender", "Sender", 120),
        TableColumn("receiver", "Receiver", 120),
        TableColumn("type", "Type", 100),
        TableColumn("message", "Message", 700, align="left", fmt=lambda v: text_utils.truncate_chars(v, 90)),
    ]

    def open_message(row):
        body = row.get("message", "")

        terms = diplomacy_messages.describe_trade(row.get("parameters"), subject=row["receiver_id"])
        if terms:
            body = f"{body}\n\nTerms:\n" + "\n".join(terms)

        marks = [row.get("date", ""), row.get("type", "")]
        screen_runner._run_pygame_sub_screen(
            map_screen,
            TextDetailScreen(
                map_screen,
                f"{row.get('sender', '?')} to {row.get('receiver', '?')}",
                body,
                subtitle="   |   ".join(m for m in marks if m)))

    screen_runner._run_pygame_sub_screen(
        map_screen,
        TableScreen(map_screen, "Diplomatic Decisions", columns, all_msgs,
                    empty_message="No decisions recorded.", on_row_click=open_message))


class Starting_Economy_Edit_Screen(EditorFormScreen):
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_INFO
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy"]
    FIELD_CENTER_OFFSET = -20
    FIELD_TOP = 90
    FIELD_GAP = 60
    ACTION_LABEL = "Save Economy"

    def __init__(self, map_screen, country_id):
        super().__init__(map_screen, pygame.Rect(0, 0, 400, 360))
        self.country_id = country_id

        data = map_screen.world.nation_data.get(country_id, {})
        self.fields = {}
        for res in c.ECON_RESOURCE_KEYS:
            self.fields[res] = TextField(0, 0, 160, 40, str(int(data.get(res, 0))), numeric=True,
                                         label=f"{res.capitalize()}:")

        self.refresh_ui()

    def apply(self):
        data = self.map_screen.world.nation_data.get(self.country_id)
        if data is None:
            return
        values = {}
        for resource, text in self.field_values().items():
            try:
                values[resource] = int(text)
            except ValueError:
                dialogs.show_error("Starting Economy", f"Enter a whole number for {resource.capitalize()}.")
                return
        data.update(values)
        self.map_screen.show_feedback("Saved economy for " + queries.get_country_display_name(
            self.country_id, self.map_screen.world.nation_data))
        self.done = True

    def get_panel_title(self):
        return queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data) + " Economy"


class Starting_Economy_List_Screen(NationListOverlayScreen):
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_CONFIRM
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy_list"]
    PANEL_TITLE = "Starting Economy Editor"
    EDIT_SCREEN = Starting_Economy_Edit_Screen

    def list_header_elements(self):
        p = self.panel_rect
        return [
            Button(p.right - 120, p.y + 20, "small", "red", "Reset All", self.reset_all),
        ]

    def country_button(self, country_id, x, y):
        is_modified = any(self.map_screen.world.nation_data.get(country_id, {}).get(res, 0) != 0
                          for res in c.ECON_RESOURCE_KEYS)
        country_name = self.country_label(country_id)
        label = f"[MODIFIED] {country_name}" if is_modified else country_name
        return Button(x, y, "list_row", "blue", label,
                      lambda cid=country_id: self.edit(cid))

    def reset_all(self):
        def on_confirm(ok):
            if not ok:
                return
            for cid in self.active_countries:
                if cid in self.map_screen.world.nation_data:
                    for res in c.ECON_RESOURCE_KEYS:
                        self.map_screen.world.nation_data[cid][res] = 0
            self.map_screen.show_feedback("Reset starting economy for all nations!")
            self.done = True

        dialogs.ask_yes_no("Confirm Reset", "Are you sure you want to reset every starting economy to 0?", on_confirm)


def open_spectator_economy_editor(map_screen):
    """Open the country economy editor list for Spectator mode."""
    if not _has_active_countries(map_screen):
        return
    screen_runner._run_pygame_sub_screen(map_screen, Starting_Economy_List_Screen(map_screen))
