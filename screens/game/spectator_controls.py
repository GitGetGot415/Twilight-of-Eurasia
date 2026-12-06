from collections import namedtuple

import pygame

import data.constants as c
from data import queries
from data.io import country_io
from ui.dialogs import pickers

from map_logic.diplomacy.puppet_actions import finalize_spectator_country_removal
from map_logic.diplomacy import faction_actions, war_actions
from screens.game.research import ResearchCountrySelectScreen
from ui import dialogs
from ui.background_styles import EDITOR_PANEL_STYLES
from ui.navigation import screen_runner
from ui.navigation.screen import MapOverlayScreen
from ui.panels import dock
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets.table_screen import TableColumn, TableScreen
from ui.widgets.ui_elements import Button, TextField, make_back_button


def force_war_menu(map_screen): 
    open_spectator_action_menu(map_screen, "WAR")

def force_peace_menu(map_screen): 
    open_spectator_action_menu(map_screen, "PEACE")


def _selected_country_for_removal(map_screen):
    if not queries.can_use_spectator_country_actions(map_screen):
        return None
    country = dock.country(map_screen)
    return country if queries.is_playable(country, map_screen.world.nation_data) else None


def _refresh_country_removal(map_screen):
    map_screen.clear_map_unit_selection()
    country_io.sync_nation_colors(map_screen)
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
    source_nation = dock.country(map_screen)
    if not source_nation: return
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
            if queries.is_faction_leader(n, ms.world.nation_data) and n != src),
        lambda ms, src, tgt: faction_actions.finalize_faction_join(ms.world.map_data, ms.world.nation_data, tgt, src),
        "Forced Join: {src} joined {tgt}"),
    "INVITE_FACTION": SpectatorAction(
        lambda ms, src, living: sorted(
            n for n, d in ms.world.nation_data.items()
            if d.get("is_playable") and not queries.get_country_faction(n, ms.world.nation_data) and n != src),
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
    source_nation = dock.country(map_screen)
    if not source_nation: return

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
                map_screen.show_feedback("The action is no longer available.")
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
    screen_runner.run_screen(ResearchCountrySelectScreen(map_screen), map_screen=map_screen)


def open_global_economy(map_screen):
    """Opens a full-screen sortable table of every active country's detailed income."""
    if not _has_active_countries(map_screen):
        return

    world = map_screen.world
    active_countries = sorted(queries.get_living_nations(world.map_data))
    manpower = queries.calculate_manpower(world.map_data, world.nation_data)
    factories = queries.count_factories(world.map_data)

    rows = []
    for cid in active_countries:
        if cid not in manpower:
            continue
        industry = queries.get_industry(cid, world.nation_data, factories.get(cid))
        rows.append({
            "country": queries.get_country_display_name(cid, world.nation_data),
            "p_cur": int(world.nation_data.get(cid, {}).get("manpower", 0)),
            "p_inc": int(manpower[cid]["total"]),
            "civ": industry["civilian"],
            "civ_free": industry["available_civilian"],
            "mil": industry["military"],
            "mil_used": industry["assigned_military"],
        })

    columns = [TableColumn("country", "Country", 160, align="left"),
               TableColumn("p_cur", "Cur", 80, group="Manpower"),
               TableColumn("p_inc", "Day", 80, group="Manpower"),
               TableColumn("civ", "Civ", 60, group="Factories"),
               TableColumn("civ_free", "Free", 60, group="Factories"),
               TableColumn("mil", "Mil", 60, group="Factories"),
               TableColumn("mil_used", "Used", 60, group="Factories")]

    screen_runner.run_screen(TableScreen(map_screen, "Global Economy Overview", columns, rows), map_screen=map_screen)


class Starting_Economy_Edit_Screen(MapOverlayScreen):
    """One country's starting resources: a column of number fields and Save."""
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_INFO
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy"]
    pans_camera = False
    back_state = "MAP"
    TITLE_PRESET = "heading2"
    TITLE_Y_OFFSET = c.MODAL_TITLE_Y_OFFSET

    def __init__(self, map_screen, country_id):
        super().__init__(map_screen, pygame.Rect(0, 0, 400, 360))
        self.country_id = country_id

        data = map_screen.world.nation_data.get(country_id, {})
        self.fields = {}
        for res in c.ECON_RESOURCE_KEYS:
            self.fields[res] = TextField(0, 0, 160, 40, str(int(data.get(res, 0))), numeric=True,
                                         label=f"{res.capitalize()}:")
        self.initial_fields = self.field_values()
        self.refresh_ui()

    @property
    def listening_for(self):
        return any(field.active for field in self.fields.values())

    def field_values(self):
        return {key: field.text for key, field in self.fields.items()}

    def has_unsaved_changes(self):
        return self.field_values() != self.initial_fields

    def handle_back_key(self):
        if not self.listening_for:
            super().handle_back_key()
            return
        for field in self.fields.values():
            if field.active:
                field.active = False
                field.cancel_pointer_input()

    def refresh_ui(self):
        p = self.panel_rect
        for row, field in enumerate(self.fields.values()):
            field.rect.topleft = (p.centerx - 20, p.y + 90 + row * 60)
        self.elements = [
            make_back_button(self.exit_screen, style="map"),
            Button(self.centered_x("medium"), p.bottom - 55, "medium", "green", "Save Economy", self.apply),
        ] + list(self.fields.values())

    def draw_content(self, surface):
        self.draw_panel(surface)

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


class Starting_Economy_List_Screen(MapOverlayScreen):
    """Searchable list of the living nations; a row opens that nation's economy."""
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_CONFIRM
    PANEL_STYLE = EDITOR_PANEL_STYLES["starting_economy_list"]
    PANEL_TITLE = "Starting Economy Editor"
    pans_camera = False
    back_state = "MAP"
    TITLE_PRESET = "heading2"
    TITLE_Y_OFFSET = c.MODAL_TITLE_Y_OFFSET
    scroll_anywhere = True

    ROW_HEIGHT = 40
    HEADER_HEIGHT = 90
    BOTTOM_MARGIN = 20
    SCROLLBAR_WIDTH = 15
    SEARCH_INSET = 100
    SEARCH_GAP = 8

    def __init__(self, map_screen):
        super().__init__(map_screen, pygame.Rect(0, 0, 620, 560))
        countries = queries.get_living_nations(map_screen.world.map_data)
        self.country_items = queries.country_picker_items(countries, map_screen.world.nation_data, sort_by_name=True)
        self.active_countries = [country_id for _label, country_id in self.country_items]
        panel = self.panel_rect
        self.search_field = TextField(panel.x + self.SEARCH_INSET, panel.y + self.HEADER_HEIGHT,
                                      panel.width - self.SEARCH_INSET - 24, 34,
                                      label="Search:", on_change=self.update_search)
        self.list_top = self.search_field.rect.bottom + self.SEARCH_GAP * 2
        self.refresh_ui()

    @property
    def listening_for(self):
        return self.search_field.active

    def update_search(self, _text):
        self.scroll.value = 0
        self.refresh_ui()

    def handle_back_key(self):
        if self.search_field.active or self.search_field.text:
            self.search_field.active = False
            self.search_field.set_text("")
        else:
            super().handle_back_key()

    def edit(self, country_id):
        screen_runner.run_screen(Starting_Economy_Edit_Screen(self.map_screen, country_id),
                                 self.refresh_ui, self.map_screen)

    def country_button(self, label, country_id, x, y):
        is_modified = any(self.map_screen.world.nation_data.get(country_id, {}).get(res, 0) != 0
                          for res in c.ECON_RESOURCE_KEYS)
        label = f"[MODIFIED] {label}" if is_modified else label
        return Button(x, y, "list_row", "blue", label,
                      lambda cid=country_id: self.edit(cid))

    def refresh_ui(self):
        panel = self.panel_rect
        self.elements = [make_back_button(self.exit_screen, style="map"), self.search_field,
                         Button(panel.right - 120, panel.y + 20, "small", "red", "Reset All", self.reset_all)]
        self.visible_countries = text_utils.filter_picker_items(self.country_items, self.search_field.text)
        view_h = panel.bottom - self.list_top - self.BOTTOM_MARGIN
        row_x = panel.centerx - (c.SIZES["list_row"][0] // 2)
        cull_top = self.list_top - self.SEARCH_GAP
        cull_bottom = panel.bottom - self.BOTTOM_MARGIN
        self.scroll.content_rect = pygame.Rect(panel.x, cull_top, panel.width, cull_bottom - cull_top)

        for index, y in self.layout_list_rows(len(self.visible_countries), self.ROW_HEIGHT,
                                              self.list_top, view_h=view_h, cull_top=cull_top,
                                              cull_bottom=cull_bottom):
            button = self.country_button(*self.visible_countries[index], row_x, y)
            button.sound_kind = "select_category"
            self.add_list_row(button)

        self.list_view_h = view_h

    def draw_content(self, surface):
        self.draw_panel(surface)
        self.draw_list_scrollbar(surface, self.panel_rect.right - self.SCROLLBAR_WIDTH,
                                 self.list_top, self.list_view_h, width=self.SCROLLBAR_WIDTH)
        if not self.visible_countries:
            message = "No matches found." if self.search_field.text else "Nothing to show."
            label = fonts.get("normal").render(message, True, c.UI_TEXT_LIGHT)
            surface.blit(label, label.get_rect(center=(self.panel_rect.centerx, self.list_top + self.list_view_h // 2)))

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
    screen_runner.run_screen(Starting_Economy_List_Screen(map_screen), map_screen=map_screen)
