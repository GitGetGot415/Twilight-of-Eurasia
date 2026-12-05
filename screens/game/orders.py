from collections import Counter

import pygame
import data.constants as c
from ui.navigation.screen import LiveMapScreen
from ui.widgets.ui_elements import Button, HudButton
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from data import queries
from map_logic.actions import unit_actions
from ui.widgets.text_utils import fit_text, wrap_text
from ui.information import tooltip
from ui.bars import flag_renderer, ui_bars
from ui.panels import army_panel
from ui.panels.unit_commands import (
    UnitCommandControls,
    PANEL_Y, PANEL_HEIGHT, PANEL_INSET, SCROLLBAR_WIDTH,
    ROW_ACTION_SIZE, MAP_CLICK_DRAG_THRESHOLD,
)
from screens.game import map_buttons, map_input
from ui.widgets import ui_elements
from ui import sound_effects

from ui.panels import sidebar_info


# ==========================================
# COMPACT ORDERS PANEL LAYOUT
# ==========================================

TITLE_HEIGHT = 36
PROFILE_HEIGHT = 35
COMMAND_HEIGHT = 30
HEADER_BUTTON_SIZE = 24
TOOL_GAP = 4
ARMY_PROFILE_COLOR = (44, 51, 48)
TYPE_COUNT_WIDTH = 47
TYPE_COUNT_LIMIT = 4
UNIT_TOOLTIP_TEXT_WIDTH = 380
ROW_MENU_WIDTH = 150


class _OrdersRowHitbox(Button):
    """Invisible clickable area covering a row's unit art and text.

    The action glyphs occupy the rest of the row and do not overlap this rect,
    so selecting a unit and issuing one of its commands remain separate clicks.
    It inherits Button's press and release handling. Shared map selection plays
    the sound. Orders_Screen.additional_draw draws the row.
    """

    def __init__(self, rect, callback, secondary_callback=None, secondary_guard=None):
        super().__init__(rect.x, rect.y, "tiny_square", "grey", "", callback,
                         show_text=False, sound_kind=None)
        self.rect = pygame.Rect(rect)
        self.secondary_callback = secondary_callback
        self.secondary_guard = secondary_guard

    def draw(self, surface):
        pass


class Orders_Screen(UnitCommandControls, LiveMapScreen):
    back_state = "MAP"
    PANEL_X = 10
    PANEL_WIDTH = 440

    def __init__(self):
        super().__init__()
        self._init_unit_commands()
        # Rows normally follow selection.  When any selected division belongs
        # to an army, its unselected peers are included as read-only roster
        # context so a player can see the army without accidentally ordering
        # every member.
        self._roster_rows = []
        self._row_tooltips = {}
        self._selected_display_records = []
        self._selected_display_ids = frozenset()
        self._army = None
        self._army_order_buttons = {}
        self._row_menu_rect = None
        self._row_menu_buttons = []
        self._panel_right_pressed = False
        self.panel_rect = pygame.Rect(self.PANEL_X, PANEL_Y, self.PANEL_WIDTH, PANEL_HEIGHT)
        self.panel_top = PANEL_Y + TITLE_HEIGHT
        self.panel_max_h = self.panel_rect.bottom - self.panel_top

    def _units_in_active_view(self, units):
        return [unit for unit in units
                if queries.unit_matches_view_filter(unit, self.map_screen.unit_view_filter,
                                                    context=self.map_screen)]

    def _owned_units_in_active_view(self):
        player = self.map_screen.session.player_country
        return self._units_in_active_view(
            unit for province in self.map_screen.world.map_data.values()
            for unit in province.get("units", []) if unit.get("owner") == player)

    def start_with_province(self, province, map_ref):
        self._panel_right_pressed = False
        map_ref.system_menu_open = False
        map_ref.system_menu_rect = None
        map_ref.army_panel_visible_in_orders = True
        open_battle_on_entry = self._begin_command_session(province, map_ref)

        # --- Auto-select logic ---
        units = self.target_province.get("units", [])

        player = self.map_screen.session.player_country
        selected = self.map_screen.selected_unit_records()
        view_units = self._units_in_active_view(units)
        own_units = [unit for unit in view_units if unit.get("owner") == player]
        self.read_only = not (own_units or selected)
        # Preserve the selection from a map click, box drag, or battle entry.
        if own_units and not selected and not open_battle_on_entry:
            self.map_screen.select_map_units(own_units)

        self.refresh_ui()
        if (open_battle_on_entry and queries.is_province_in_active_combat(
                self.map_screen, self.target_province)):
            self.open_battle_panel()

    def inspect_province(self, province, preserve_scroll=False):
        """Retarget the live Orders workspace to another visible stack."""
        self.target_province = province
        self.map_screen.selected_province = province
        self.battle_screen = None
        if not preserve_scroll:
            self.scroll.value = 0
        self.read_only = not self.map_screen.selected_unit_records()
        self.refresh_ui()

    def exit_screen(self):
        if self.map_screen:
            army_panel.cancel_order_editor(self.map_screen)
            self.map_screen.army_panel_visible_in_orders = False
        super().exit_screen()

    def go_to(self, state):
        if self.map_screen:
            army_panel.cancel_order_editor(self.map_screen)
            self.map_screen.army_panel_visible_in_orders = False
        super().go_to(state)

    def _handle_map_hud_event(self, event):
        """The map's flag, menu row, alerts and map modes, drawn over Orders.

        A button that asks for another screen opens it from Orders. Returns
        whether Orders is closing.
        """
        map_screen = self.map_screen
        pos = pygame.mouse.get_pos() if event.type == pygame.MOUSEWHEEL else getattr(event, "pos", None)
        if flag_renderer.handle_flag_event(map_screen, event, pos, lambda: self.go_to("POLITICS")):
            return self.done
        for button in map_buttons.hud_over_map_buttons(map_screen):
            button.handle_event(event)
        if map_screen.done:
            target = map_screen.next_state
            map_screen.done, map_screen.next_state = False, None
            if target != map_input.orders_state(map_screen):
                self.go_to(target)
        return self.done

    def handle_back_key(self):
        if self._row_menu_rect is not None:
            self._close_row_menu()
            sound_effects.play_ui_sound("back")
            return
        if self.map_screen and army_panel.cancel_order_editor(self.map_screen):
            sound_effects.play_ui_sound("back")
            return
        super().handle_back_key()

    def _secondary_row_at(self, position):
        return next((element for element in self.elements
                     if isinstance(element, _OrdersRowHitbox)
                     and element.secondary_callback is not None
                     and element.visible and element.rect.collidepoint(position)), None)

    @staticmethod
    def _secondary_row_enabled(row):
        return (not row.disabled and (row.click_guard is None or row.click_guard())
                and (row.secondary_guard is None or row.secondary_guard()))

    def handle_live_events(self, events):
        for event in events:
            if (event.type == pygame.MOUSEBUTTONUP and event.button == 3
                    and self._panel_right_pressed):
                self._panel_right_pressed = False
                continue
            if self._row_menu_rect is not None and event.type in (
                    pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION, pygame.MOUSEWHEEL):
                if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                    for button in self._row_menu_buttons:
                        button.handle_event(event)
                    if (event.type == pygame.MOUSEBUTTONUP and self._row_menu_rect is not None
                            and (event.button != 1 or not self._row_menu_rect.collidepoint(event.pos))):
                        self._close_row_menu()
                continue
            super().handle_live_events([event])

    def _handle_panel_event(self, event):
        if army_panel.handle_event(self.map_screen, event, orders_screen=self):
            return True

        # Right-click toggles one roster unit. Own the matching release so a
        # gesture ending over the map cannot also issue a move.
        if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 3
                and self.panel_rect.collidepoint(event.pos)):
            self._panel_right_pressed = True
            row_hitbox = self._secondary_row_at(event.pos)
            if row_hitbox is not None and self._secondary_row_enabled(row_hitbox):
                row_hitbox.secondary_callback()
            return True
        return False

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self._panel_right_pressed = False
        self._close_row_menu()

    def _close_row_menu(self):
        self._row_menu_rect = None
        self._row_menu_buttons = []

    def _open_row_menu(self, anchor, index, unit, province):
        menu = pygame.Rect(0, 0, ROW_MENU_WIDTH, 4 * ROW_ACTION_SIZE + 6)
        menu.topright = (anchor.right, anchor.bottom + 2)
        if menu.bottom > self.panel_rect.bottom:
            menu.bottom = anchor.top - 3
        menu.clamp_ip(self.panel_rect.inflate(-4, -4))
        self._row_menu_rect = menu
        self._row_menu_buttons = self._unit_menu_buttons(menu, index, unit, province)

    def _handle_map_selection_event(self, event, on_ui):
        # The Orders panel is a live map workspace. A short left-click on a
        # stack toggles it; an actual left-drag box-selects stacks, matching
        # the map screen and HOI4's primary selection gesture.
        if (event.type == pygame.MOUSEBUTTONDOWN and not on_ui
                and (map_input.mouse_button_has_action(event, "select_units")
                     or map_input.mouse_button_has_action(event, "box_select_units"))):
            clicked_stack = next((stack for stack in reversed(
                self.map_screen.unit_stack_hitboxes)
                if stack["rect"].collidepoint(event.pos)), None)
            # Defer an empty-space click too, so a selection rectangle can
            # begin anywhere on the live map workspace.
            self.map_screen.unit_selection_drag = {
                "start": event.pos, "current": event.pos,
                "additive": bool(pygame.key.get_mods() & pygame.KMOD_SHIFT),
                "stack": clicked_stack,
                "button": event.button,
                "select_units": map_input.mouse_button_has_action(
                    event, "select_units"),
                "box_select_units": map_input.mouse_button_has_action(
                    event, "box_select_units"),
            }
            return True

        if event.type == pygame.MOUSEMOTION and self.map_screen.unit_selection_drag:
            self.map_screen.unit_selection_drag["current"] = event.pos
            return True

        if (event.type == pygame.MOUSEBUTTONUP and self.map_screen.unit_selection_drag
                and event.button == self.map_screen.unit_selection_drag.get("button")):
            drag = self.map_screen.unit_selection_drag
            self.map_screen.unit_selection_drag = None
            if not drag:
                return True
            rect = pygame.Rect(
                drag["start"],
                (event.pos[0] - drag["start"][0], event.pos[1] - drag["start"][1]))
            rect.normalize()
            if rect.width < MAP_CLICK_DRAG_THRESHOLD and rect.height < MAP_CLICK_DRAG_THRESHOLD:
                if not drag["select_units"]:
                    return True
                stack = drag["stack"]
                if stack is None:
                    self._return_to_clicked_province(event.pos)
                    return True
                if self.map_screen.click_select_map_units(
                        stack["units"], additive=drag["additive"]):
                    self.inspect_province(stack["province"])
                return True
            if drag["box_select_units"]:
                selected = []
                for stack in self.map_screen.unit_stack_hitboxes:
                    if rect.colliderect(stack["rect"]):
                        selected.extend(stack["units"])
                self.map_screen.select_map_units(selected, additive=drag["additive"])
                target = self.target_province
                self.read_only = bool(target) and not any(
                    unit.get("owner") == self.map_screen.session.player_country
                    for unit in target.get("units", []))
                self.refresh_ui()
            return True
        return False

    def handle_clear_orders_key(self):
        """Runs the same action as the Clear Orders button.

        The shortcut is deliberately unavailable everywhere the button is:
        foreign/read-only rosters. A key press also belongs
        to the rename field while that field is active, even if the player has
        rebound Clear Orders to a printable character.

        Where it is available the key always answers with the cancel sound,
        even when there was nothing to clear.
        """
        if (self.renaming_unit is not None
                or self.read_only
                or not self.map_screen):
            return
        if not self.clear_all_orders():
            sound_effects.play_ui_sound("cancel_orders")

    def select_unit(self, index):
        if self.read_only:
            return
        units = self.target_province.get("units", [])
        if index == "ALL":
            all_units = self._owned_units_in_active_view()
            if all_units and all(self.map_screen.is_unit_selected(unit) for unit in all_units):
                self.map_screen.deselect_map_units(all_units)
            else:
                self.map_screen.select_map_units(all_units)
        elif isinstance(index, int) and 0 <= index < len(units):
            self.map_screen.click_select_map_units(
                [units[index]], additive=bool(pygame.key.get_mods() & pygame.KMOD_SHIFT))
        self.refresh_ui()

    def toggle_selected_unit(self, unit, province=None, additive=False):
        """Apply the shared map click behavior to one Orders roster row."""
        if self.read_only or self._command_blocked(unit):
            return
        if additive:
            if not self.map_screen.can_select_map_units():
                return
            if self.map_screen.is_unit_selected(unit):
                self.map_screen.deselect_map_units([unit])
            else:
                self.map_screen.select_map_units([unit], additive=True)
            selected = self.map_screen.is_unit_selected(unit)
        else:
            selected = self.map_screen.click_select_map_units(
                [unit], additive=bool(pygame.key.get_mods() & pygame.KMOD_SHIFT))
        if selected and province is not None:
            # Selecting another roster member keeps the same army roster open,
            # so preserve its current scroll position while refreshing rows.
            self.inspect_province(province, preserve_scroll=True)
        else:
            self.refresh_ui()

    def ungroup_selected(self):
        self.map_screen.ungroup_selection()
        self.refresh_ui()

    def disband_army(self, army_id):
        map_screen = self.map_screen
        if self.read_only or map_screen.session.world_busy or not map_screen.can_select_map_units():
            return
        world = map_screen.world
        if queries.disband_army(map_screen.session.player_country, army_id, world.nation_data, world.map_data):
            army_panel.cancel_order_editor(map_screen)
            map_screen.invalidate_map_presentation_cache()
            map_screen.show_feedback("Army disbanded")
            self.refresh_ui()

    def _batch_command_candidates(self, command, records=None):
        """Return selected units which can use one batch command.

        Upgrade and disband replace current orders.
        """
        candidates = []
        combat_cache = {}
        if records is None:
            records = self.map_screen.selected_unit_records()
        for unit, province in records:
            if (unit.get("owner") != self.map_screen.session.player_country
                    or self._command_blocked_silent(unit)):
                continue
            if command == "DISBAND":
                candidates.append((unit, province))
            elif command == "UPGRADE":
                try:
                    order = unit_actions.maintenance_order(
                        self.map_screen, unit["owner"], province, unit, command, combat_cache=combat_cache)
                except ValueError:
                    continue
                candidates.append((unit, province, order["target_type"]))
        return candidates

    def _selected_units_with_order(self, order_type, records=None):
        """Selected commandable units currently carrying one named order."""
        if records is None:
            records = self.map_screen.selected_unit_records()
        return [
            (unit, province)
            for unit, province in records
            if (unit.get("owner") == self.map_screen.session.player_country
                and not self._command_blocked_silent(unit)
                and isinstance(unit.get("order"), dict)
                and unit["order"].get("type") == order_type)
        ]

    def cancel_selected_batch_orders(self, order_type):
        """Cancel one matching order across the current selection at once."""
        ordered_units = self._selected_units_with_order(order_type)
        if not ordered_units:
            return
        results = unit_actions.apply_batch(self.map_screen, self.map_screen.session.player_country,
                                 [(unit, province, None) for unit, province in ordered_units])
        self._play_order_sound("cancel_orders", results)
        self._mark_draft_changed()
        self.map_screen.show_feedback(
            f"Cancelled {order_type.lower()} for {len(ordered_units)} selected "
            f"unit{'s' if len(ordered_units) != 1 else ''}.")
        self.refresh_ui()

    def disband_selected_units(self):
        candidates = self._batch_command_candidates("DISBAND")
        unit_actions.apply_batch(self.map_screen, self.map_screen.session.player_country,
            [(unit, province, {"type": "DISBAND"}) for unit, province in candidates])
        self._finish_batch_command("Disband", len(candidates))

    def upgrade_selected_units(self):
        candidates = self._batch_command_candidates("UPGRADE")
        unit_actions.apply_batch(self.map_screen, self.map_screen.session.player_country,
            [(unit, province, {"type": "UPGRADE", "target_type": target})
             for unit, province, target in candidates])
        self._finish_batch_command("Upgrade", len(candidates))

    def _visible_rows(self, selected_records=None):
        """Selected units plus their army peers in each army's saved order."""
        if selected_records is None:
            selected_records = self.map_screen.selected_unit_records()
        if self.read_only and not selected_records:
            selected_records = [(unit, self.target_province)
                                for unit in self._units_in_active_view(self.target_province.get("units", []))]
        visible_records = list(selected_records)
        if selected_records and not self.read_only:
            nation_data = self.map_screen.world.nation_data
            map_data = self.map_screen.world.map_data
            if isinstance(nation_data, dict) and isinstance(map_data, dict):
                records_by_id = {
                    unit.get("unit_id"): (unit, province)
                    for province in map_data.values()
                    for unit in province.get("units", [])
                    if (unit.get("owner") == self.map_screen.session.player_country
                        and isinstance(unit.get("unit_id"), str))
                }
                ordered_records = []
                visible_ids = set()
                visible_armies = set()
                unit_domains = self.map_screen.army_unit_domains

                def include(record):
                    unit, _province = record
                    unit_id = unit.get("unit_id")
                    record_id = unit_id if isinstance(unit_id, str) else id(unit)
                    if record_id not in visible_ids:
                        ordered_records.append(record)
                        visible_ids.add(record_id)

                for unit, _province in selected_records:
                    army = queries.army_for_unit(unit, nation_data)
                    if army:
                        domain = unit_domains.get(unit.get("unit_id"))
                        army_section = (army["id"], domain)
                        if army_section in visible_armies:
                            continue
                        visible_armies.add(army_section)
                        # Selection must not reorder a group's card roster:
                        # a member stays at its persistent army position even
                        # when it is the only selected division.
                        for unit_id in army.get("unit_ids", []):
                            record = records_by_id.get(unit_id)
                            if record is not None and unit_domains.get(unit_id) == domain:
                                include(record)
                    else:
                        include((unit, _province))
                visible_records = ordered_records
        rows = []
        indexes_by_province = {}
        for unit, province in visible_records:
            province_key = id(province)
            if province_key not in indexes_by_province:
                indexes_by_province[province_key] = {
                    id(current): index for index, current in enumerate(province.get("units", []))}
            index = indexes_by_province[province_key].get(id(unit))
            if index is None:
                continue
            row_key = index if province is self.target_province else (province["id"], index)
            rows.append((row_key, unit, province, index))
        return rows

    def _add_control(self, rect, label, help_text, callback, *, icon=None, image_surf=None,
                     enabled=True, selected=False, danger=False, sound_kind="click"):
        image = image_surf if image_surf is not None else (self._get_action_icon(icon, rect.size) if icon else None)
        button = HudButton(rect.x, rect.y, rect.size, label, callback, image=image,
                           font_preset="tiny", danger=danger, sound_kind=sound_kind)
        button.help_text = help_text
        button.disabled = not enabled
        button.is_selected = selected
        self.elements.append(button)
        return button

    def _build_header(self, player_units, rows, in_battle, battle_owned):
        map_screen = self.map_screen
        country = map_screen.session.player_country
        nation_data = map_screen.world.nation_data
        army = self._army = queries.common_army_for_units(player_units, nation_data)
        focused = army_panel.focused_army((army,), self._selected_display_ids) if army else None
        can_manage = not self.read_only and map_screen.can_select_map_units()
        army_panel.active_order_editor(map_screen, self, focused)
        self._army_order_buttons = {}
        self._general_name = ""
        self._type_counts = []
        self._type_tooltip = None

        right = self.panel_rect.right - PANEL_INSET
        title_y = PANEL_Y + (TITLE_HEIGHT - HEADER_BUTTON_SIZE) // 2

        def title_button(label, help_text, callback, **options):
            nonlocal right
            right -= HEADER_BUTTON_SIZE
            rect = pygame.Rect(right, title_y, HEADER_BUTTON_SIZE, HEADER_BUTTON_SIZE)
            self._add_control(rect, label, help_text, callback, **options)
            right -= TOOL_GAP

        title_button("\u00d7", "Close Orders", self.exit_screen, sound_kind="back")
        if in_battle:
            battle_open = self.battle_screen is not None
            battle_label = "Close battle" if battle_open else "Manage battle" if battle_owned else "View battle"
            title_button("", battle_label,
                         self.close_battle_panel if battle_open else self.go_to_battle,
                         icon="Attack", selected=battle_open)
        if focused and not self.read_only:
            title_button("", "Disband army. Its units remain available.",
                         lambda: self.disband_army(focused["id"]), icon="Disbanding",
                         danger=True, enabled=can_manage)
        self._title_right = right

        y = PANEL_Y + TITLE_HEIGHT
        if army is not None:
            general_id = army.get("general_id")
            self._general_name = queries.get_generals(country, nation_data).get(general_id, "")
            general_portrait = queries.get_general_portrait(country, general_id, nation_data)
            initials = "".join(word[0] for word in self._general_name.split()[:2]).upper()
            general = pygame.Rect(self.PANEL_X + PANEL_INSET, y + 4, 34, PROFILE_HEIGHT - 8)
            general_help = f"{self._general_name} | Change general" if initials else "Assign general"
            portrait_img = (
                queries.decode_b64_to_surf(general_portrait, (general.width - 4, general.height - 4), is_portrait=True)
                if general_portrait else None)
            self._add_control(general, "" if portrait_img is not None else (initials or "+"),
                              general_help,
                              lambda: army_panel.open_general_picker(map_screen, army, self),
                              image_surf=portrait_img, enabled=can_manage)
            counts = Counter(queries.get_base_item_name(unit.get("type", "Unit"), context=map_screen)
                             for _key, unit, _province, _index in rows)
            self._type_counts = counts.most_common()
            self._type_tooltip = " | ".join(
                f"{count} {queries.get_unit_display_name(kind, self.unit_library, context=map_screen)}"
                for kind, count in self._type_counts)
            y += PROFILE_HEIGHT

        if self.read_only:
            return y

        all_units = self._owned_units_in_active_view()
        all_selected = bool(all_units) and all(map_screen.is_unit_selected(unit) for unit in all_units)
        x = self.PANEL_X + PANEL_INSET
        button_y = y + (COMMAND_HEIGHT - HEADER_BUTTON_SIZE) // 2

        def command(icon, help_text, callback, *, label="", width=HEADER_BUTTON_SIZE,
                    sound_kind=None, **options):
            nonlocal x
            rect = pygame.Rect(x, button_y, width, HEADER_BUTTON_SIZE)
            x = rect.right + TOOL_GAP
            return self._add_control(rect, label, help_text, callback, icon=icon,
                                     sound_kind=sound_kind, **options)

        command("All", "Select all owned units in this view", lambda: self.select_unit("ALL"),
                enabled=can_manage and bool(all_units), selected=all_selected)
        command("NO", "Clear individual orders for the selected units", self.clear_all_orders,
                enabled=can_manage)
        command("Export", "Remove selected units from their armies", self.ungroup_selected,
                enabled=can_manage and bool(player_units), sound_kind="click")

        if len(player_units) > 1:
            x += TOOL_GAP
            self._add_batch_commands(command, can_manage)

        if focused is not None:
            x += TOOL_GAP
            for key, label, enabled in army_panel.order_options(map_screen, focused):
                button = command(
                    army_panel.ORDER_ICONS[key], label,
                    lambda kind=key: army_panel.activate_order(map_screen, focused, kind, self),
                    enabled=can_manage and enabled and self.battle_screen is None,
                    danger=key == "clear_orders")
                self._army_order_buttons[key] = button

        return y + COMMAND_HEIGHT

    def _add_batch_commands(self, command, can_manage):
        for glyph, label, kind, start_order in (
                ("\u2212", "Disband", "DISBAND", self.disband_selected_units),
                ("\u2191", "Upgrade", "UPGRADE", self.upgrade_selected_units)):
            active = self._selected_units_with_order(kind, self._selected_display_records)
            candidates = self._batch_command_candidates(kind, self._selected_display_records)
            active_ids = {id(unit) for unit, _province in active}
            # A mixed selection can contain units that cannot upgrade. Offer
            # batch cancel once every unit this action covers has that order.
            can_cancel = bool(active_ids) and all(id(candidate[0]) in active_ids for candidate in candidates)
            count = len(active) if can_cancel else len(candidates)
            if can_cancel:
                callback = lambda action=kind: self.cancel_selected_batch_orders(action)
                help_text = f"Cancel {label.lower()} for {count} selected units."
            else:
                callback = start_order
                help_text = f"{label} {count} eligible selected units, replacing their current orders."
            command(None, help_text, callback, label=f"{glyph} {count}", width=44,
                    selected=can_cancel, enabled=can_manage and bool(count),
                    danger=kind == "DISBAND" and not can_cancel,
                    sound_kind=None if can_cancel else "click")

    def refresh_ui(self):
        self._close_row_menu()
        selected_records = self.map_screen.selected_unit_records()
        rows = self._visible_rows(selected_records)
        self.elements = []
        self.unit_row_icons = {}
        self._row_tooltips = {}
        player_country = self.map_screen.session.player_country
        player_units = [unit for _key, unit, _province, _index in rows
                        if self.map_screen.is_unit_selected(unit)]
        if self.renaming_unit is not None and not any(unit is self.renaming_unit for unit in player_units):
            self.renaming_unit = None

        # Keep the battle pane focused on the inspected province. Each action
        # button still receives its own row's province during multi-selection.
        if len(rows) == 1 and rows[0][2] is not self.target_province:
            self.target_province = rows[0][2]
            rows = self._visible_rows(selected_records)

        # Build roster data at input and state changes. Frames draw these records.
        self._roster_rows = rows
        self._selected_display_records = selected_records
        self._selected_display_ids = frozenset(
            unit["unit_id"] for unit, _province in selected_records
            if isinstance(unit.get("unit_id"), str))
        self._presentation_state = self._current_presentation_state()

        in_battle = queries.is_province_in_active_combat(self.map_screen, self.target_province)
        battle_owned = any(unit.get("owner") == player_country
                           for unit in self.target_province.get("units", []))
        self.panel_top = self._build_header(player_units, rows, in_battle, battle_owned) + 3
        desired_height = self.panel_top - PANEL_Y + max(1, len(rows)) * self.row_height + PANEL_INSET
        self.panel_rect.height = min(PANEL_HEIGHT, desired_height)
        self.panel_max_h = self.panel_rect.bottom - self.panel_top
        self.scroll.limit = min(0, self.panel_max_h - len(rows) * self.row_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        self.scroll.content_rect = pygame.Rect(
            self.PANEL_X + 2, self.panel_top,
            self.PANEL_WIDTH - SCROLLBAR_WIDTH - 2, self.panel_max_h)
        row_guard = self.content_hover_guard()

        tiny_font = fonts.get("tiny")
        for display_index, (row_key, unit, province, index) in enumerate(rows):
            row_rect = self._unit_row_rect(display_index)
            if not row_rect.colliderect(self.scroll.content_rect):
                continue

            self._cache_row_icon(row_key, unit)
            self._row_tooltips[row_key] = tuple(
                tiny_font.render(line, True, c.UI_TEXT_BRIGHT)
                for text in self._unit_tooltip_lines(unit, province)
                for line in wrap_text(text, tiny_font, UNIT_TOOLTIP_TEXT_WIDTH))

            if self._command_blocked_silent(unit):
                continue

            cancel, menu = self._row_action_rects(row_rect)
            select_rect = pygame.Rect(row_rect.x, row_rect.y, cancel.left - row_rect.x, row_rect.height)
            hitbox = _OrdersRowHitbox(
                select_rect,
                lambda selected_unit=unit, selected_province=province:
                    self.toggle_selected_unit(selected_unit, selected_province),
                lambda selected_unit=unit, selected_province=province:
                    self.toggle_selected_unit(selected_unit, selected_province, additive=True),
                lambda selected_unit=unit: not self._command_blocked_silent(selected_unit))
            hitbox.is_scrollable = True
            hitbox.click_guard = row_guard
            self.elements.append(hitbox)

            # Peers remain selectable. Commands only apply to selected rows.
            if not self.map_screen.is_unit_selected(unit):
                continue
            if self.renaming_unit is unit:
                button = self._add_control(
                    menu, "\u2713", "Save unit name (Enter)", self.save_unit_name)
            else:
                button = self._add_control(
                    menu, "\u2026", "Unit commands",
                    lambda anchor=menu, idx=index, selected=unit, target=province:
                        self._open_row_menu(anchor, idx, selected, target))
            button.is_scrollable = True
            button.click_guard = row_guard
            if queries.unit_has_active_order(unit):
                button = self._add_control(
                    cancel, "\u00d7", "Cancel unit order",
                    lambda idx=index, target=province: self.cancel_unit_order(idx, target),
                    danger=True, sound_kind=None)
                button.is_scrollable = True
                button.click_guard = row_guard

    def clear_all_orders(self):
        """Cancels the displayed units' orders. Returns whether the cancel sound played."""
        selected_records = self.map_screen.selected_unit_records()
        # With no selection, clear only units in the active view at this province.
        units = ([unit for unit, _province in selected_records]
                 if selected_records else self._units_in_active_view(self.target_province.get("units", [])))
        cleared_any = False
        cancelled_orders = []
        played_sound = False

        for unit in units:
            if unit.get("owner") == self.map_screen.session.player_country and not self._command_blocked_silent(unit):
                if "order" in unit:
                    province = next(province for province in self.map_screen.world.map_data.values()
                                    if any(current is unit for current in province.get("units", [])))
                    had_order = bool(unit["order"])
                    result = unit_actions.cancel_action(self.map_screen, unit["owner"], province, unit)
                    if had_order:
                        cancelled_orders.append(result)
                    cleared_any = True

        if cleared_any:
            played_sound = self._play_order_sound("cancel_orders", cancelled_orders)
            self._mark_draft_changed()
            self.map_screen.show_feedback("All orders cleared")
        if cleared_any:
            self.refresh_ui()
        return played_sound

    def _unit_tooltip_lines(self, unit, province):
        owner = unit.get("owner", "Unknown")
        map_screen = self.map_screen
        nations = map_screen.world.nation_data
        is_own = owner == map_screen.session.player_country
        if not queries.is_unit_visible_on_map(unit, map_screen.session.player_country, province, nations,
                                              map_screen.visible_provinces):
            return ()

        library = queries.get_unit_library(map_screen)
        unit_type = queries.get_unit_display_name(unit.get("type", "Unit"), library, context=map_screen)
        name = unit.get("custom_name") or unit_type
        lines = [name]
        if name != unit_type:
            lines.append(unit_type)
        lines.append(f"{queries.get_country_display_name(owner, nations)} | P{province['id']}")

        lines.extend(self._unit_tooltip_stat_lines(unit, province, nations))
        if is_own:
            lines.append(self._order_summary(unit))
        return lines

    def _unit_tooltip_stat_lines(self, unit, province, nations):
        active = queries.is_province_in_active_combat(self.map_screen, province)
        stats = sidebar_info.unit_roster_row(unit, province, nations, active)
        hp, max_hp = self._unit_row_health(unit)
        lines = [f"HP {hp:,.0f} / {max_hp:,.0f} | Org {self._unit_org_ratio(unit):.0%}"]
        number = queries.format_number
        defense = number(stats["defense"])
        if stats["fort"]:
            defense += f" + {number(stats['fort'])}"
        lines.append(f"Attack {number(stats['attack'])} | Defense {defense} | Speed {number(stats['speed'])}")
        return lines

    def _hovered_row_tooltip(self, position):
        content = self.scroll.content_rect
        if content is not None and content.collidepoint(position):
            index = (position[1] - content.top - self.scroll.value) // self.row_height
            if 0 <= index < len(self._roster_rows) and self._unit_row_rect(index).collidepoint(position):
                return self._row_tooltips.get(self._roster_rows[index][0], ())
        return ()

    def _type_counts_rect(self):
        width = TYPE_COUNT_WIDTH * TYPE_COUNT_LIMIT + 28
        return pygame.Rect(self.panel_rect.right - PANEL_INSET - width,
                           PANEL_Y + TITLE_HEIGHT, width, PROFILE_HEIGHT)

    def _draw_panel_header(self, surface):
        army = self._army
        tiny_font = fonts.get("tiny")
        title_font = fonts.get_size(20, bold=True)
        title_x = self.PANEL_X + PANEL_INSET
        title_y = PANEL_Y + TITLE_HEIGHT // 2
        if army is not None:
            badge = pygame.Rect(title_x, title_y - 12, 26, 24)
            pygame.draw.rect(surface, c.HUD_INSET_COLOR, badge)
            if army.get("symbol") or army.get("custom_symbol"):
                army_panel.draw_army_emblem(surface, army, badge.center, 20)
            else:
                icon = self._get_action_icon("Shield", (21, 21))
                if icon is not None:
                    surface.blit(icon, icon.get_rect(center=badge.center))
            title_x = badge.right + 6

        selected = len(self._selected_display_records)
        count = "Read only" if self.read_only else str(selected)
        if army is not None:
            count = f"{selected} / {len(army['unit_ids'])}"
        count_label = tiny_font.render(count, True, c.HUD_ACCENT_COLOR)
        count_rect = count_label.get_rect(midright=(self._title_right - 3, title_y))
        surface.blit(count_label, count_rect)
        title = army["name"] if army else "Orders"
        title_label = title_font.render(fit_text(title, title_font, count_rect.left - title_x - 8),
                                        True, c.HUD_TEXT_COLOR)
        surface.blit(title_label, title_label.get_rect(midleft=(title_x, title_y)))

        if army is not None:
            counts = self._type_counts_rect()
            profile = pygame.Rect(self.PANEL_X + 2, counts.top, self.PANEL_WIDTH - 4, counts.height)
            ui_elements.draw_hud_frame(surface, profile, color=ARMY_PROFILE_COLOR)
            color = queries.normalize_army_symbol_color(army.get("symbol_color"))
            pygame.draw.rect(surface, color, (profile.x, profile.y + 1, 2, profile.height - 2))
            general_x = self.PANEL_X + PANEL_INSET + 40
            general = fit_text(self._general_name, tiny_font, counts.left - general_x - 4)
            if general:
                label = tiny_font.render(general, True, c.HUD_TEXT_COLOR)
                surface.blit(label, label.get_rect(midleft=(general_x, profile.centery)))

            country = self.map_screen.session.player_country
            country_color = self.map_screen.nation_colors.get(country)
            for index, (kind, count) in enumerate(self._type_counts[:TYPE_COUNT_LIMIT]):
                x = counts.x + index * TYPE_COUNT_WIDTH
                icon = symbol_loader.get_symbol(kind, zoom=1, color=country_color,
                                                country=country, fit_size=(23, 16))
                if icon is not None:
                    surface.blit(icon, icon.get_rect(center=(x + 12, counts.centery)))
                label = tiny_font.render(fit_text(str(count), tiny_font, TYPE_COUNT_WIDTH - 24),
                                         True, c.HUD_TEXT_COLOR)
                surface.blit(label, label.get_rect(midleft=(x + 24, counts.centery)))
            extra = len(self._type_counts) - TYPE_COUNT_LIMIT
            if extra > 0:
                label = tiny_font.render(f"+{extra}", True, c.UI_TEXT_LIGHT)
                surface.blit(label, label.get_rect(midright=(counts.right, counts.centery)))

        pygame.draw.line(surface, c.HUD_PANEL_BORDER,
                         (self.PANEL_X + 1, self.panel_top - 1),
                         (self.panel_rect.right - 2, self.panel_top - 1))

    def additional_draw(self, surface):
        if not self.map_screen or not self.target_province:
            return

        # The map keeps its top bar, menu row and map modes, as in HoI4.
        self.map_screen.draw_clean_map_background(surface, top_hud=True)

        map_buttons.draw_hud_over_map(self.map_screen, surface)

        # Do not draw the province inspector here.  Orders is deliberately a
        # free-roaming map workspace; the left panel is driven by the current
        # unit selection rather than whichever province happened to be opened.

        small_font = fonts.get("small")
        tiny_font = fonts.get("tiny")

        owner_color = self.map_screen.nation_colors.get(self.map_screen.session.player_country, (255, 255, 0))
        rows = self._roster_rows

        # Force every selected unit's own path through fog-of-war before the
        # opaque roster is painted.
        self._draw_selected_order_paths(
            surface, [(unit, origin) for _key, unit, origin, _index in rows], owner_color)

        ui_elements.draw_hud_frame(surface, self.panel_rect)
        self._draw_panel_header(surface)

        content_rect = self.scroll.content_rect
        with ui_bars.clip_scroll_region(surface, content_rect):
            if not rows:
                surface.blit(tiny_font.render("No units", True, c.UI_TEXT_MUTED),
                             (self.PANEL_X + PANEL_INSET, self.panel_top))
            for display_index, (row_key, unit, _province, _index) in enumerate(rows):
                row_rect = self._unit_row_rect(display_index)
                if row_rect.colliderect(content_rect):
                    self._draw_unit_row(surface, row_rect, row_key, unit, display_index,
                                        owner_color, small_font, tiny_font)

        self.draw_list_scrollbar(
            surface, self.panel_rect.right - SCROLLBAR_WIDTH, self.panel_top,
            self.panel_max_h, width=SCROLLBAR_WIDTH)

        # Show the same live left-drag rectangle as the map screen.  The
        # rectangle must be normalized in-place; pygame returns None from
        # Rect.normalize().
        if self.map_screen.unit_selection_drag:
            drag = self.map_screen.unit_selection_drag
            rect = pygame.Rect(
                drag["start"],
                (drag["current"][0] - drag["start"][0],
                 drag["current"][1] - drag["start"][1]))
            rect.normalize()
            pygame.draw.rect(surface, (220, 210, 80), rect, 2)

        army_panel.draw(self.map_screen, surface, orders_screen=self, selected_ids=self._selected_display_ids)

        if self.battle_screen is not None:
            self.battle_screen.draw_embedded(surface)

    def draw_live(self, surface):
        editor = self.map_screen.army_order_editor
        for key, button in self._army_order_buttons.items():
            button.is_selected = (editor is not None and editor.workspace is self
                                  and editor.army_id == self._army["id"] and editor.kind == key)
        super().draw_live(surface)
        if self._row_menu_rect is not None:
            ui_elements.draw_hud_frame(surface, self._row_menu_rect)
            for button in self._row_menu_buttons:
                button.draw(surface)

        if self.map_screen.unit_selection_drag:
            return
        position = pygame.mouse.get_pos()
        over_roster = self.scroll.content_rect.collidepoint(position)
        buttons = self._row_menu_buttons if self._row_menu_rect is not None else self.elements
        help_text = next((button.help_text for button in buttons
                          if getattr(button, "help_text", None) and button.visible
                          and (not getattr(button, "is_scrollable", False) or over_roster)
                          and button.rect.collidepoint(position)), None)
        if self._row_menu_rect is None and help_text is None:
            if over_roster:
                help_text = self._active_command_help()
            elif self._army is not None and self._type_counts_rect().collidepoint(position):
                help_text = self._type_tooltip

        if help_text:
            font = fonts.get("tiny")
            lines = [font.render(line, True, c.HUD_TEXT_COLOR)
                     for line in wrap_text(help_text, font, UNIT_TOOLTIP_TEXT_WIDTH)]
        else:
            lines = self._hovered_row_tooltip(position) if self._row_menu_rect is None else ()
        tooltip.draw_text_tooltip(surface, lines, position)
        map_buttons.draw_hud_button_tooltip(
            self.map_screen, surface, map_buttons.hud_over_map_buttons(self.map_screen))
