"""Per-unit command controls for the Orders screen.

The screen lists unit rows over the live map. This module handles their
presentation and commands, the embedded battle panel, and shared map input.

Each screen keeps its own layout, header, roster, and navigation.
"""

import pygame
import data.constants as c
from ui.navigation.screen import resolve_keybind
from ui.widgets.ui_elements import Button, HudButton, process_text_input, draw_text_box
from data import queries
from map_logic.actions import unit_actions
from ui.widgets.text_utils import fit_text
from ui.rendering import symbol_loader
from ui.rendering import overlay_renderer
from ui.panels import army_panel, dock
from screens.game import map_input
from screens.game import battle_screen
from ui import sound_effects

UNIT_NAME_MAX_LENGTH = 50


# ==========================================
# SHARED COMMAND PANEL LAYOUT
# ==========================================

# The panel starts under the map's top bar and menu row, where the docked
# panels start. The battle pane beside it always uses the full height and stops
# short of the map-mode column.
PANEL_Y = dock.TOP
PANEL_HEIGHT = c.SCREEN_HEIGHT - dock.TOP - 8
PANEL_INSET = 8
BATTLE_PANEL_GAP = 8

UNIT_ROW_HEIGHT = 27
ROW_ACTION_SIZE = 21
ROW_ACTION_GAP = 3
ACTION_ICON_INSET = 2
ORDER_STATUS_ICONS = {"MOVE": "Triangle", "CONVERT": "Trucking",
                      "UPGRADE": "Upgrading", "DISBAND": "Disbanding"}
UNIT_HEALTH_COLOR = (174, 146, 90)
UNIT_ORG_COLOR = (107, 157, 136)
UNIT_METER_TRACK_COLOR = (22, 28, 28)
SCROLLBAR_WIDTH = 8


WHEEL_SCROLL_STEP = 30
# A press and release closer than this is a click, not a drag.
MAP_CLICK_DRAG_THRESHOLD = 4


class UnitCommandControls:
    """Unit rows, unit commands, and map targeting for a command panel screen.

    The ``LiveMapScreen`` subclass provides ``PANEL_X``, ``PANEL_WIDTH``, ``panel_rect``,
    ``start_with_province``, ``inspect_province``, and ``refresh_ui``. Screens
    can override the ``_handle_panel_event`` and ``_handle_map_selection_event`` hooks.
    """

    def _init_unit_commands(self):
        self.target_province = None
        self.map_screen = None
        self.unit_row_icons = {}
        self.action_icons = {}
        self._presentation_state = None
        self.battle_screen = None
        self.entered_from_combat_bubble = False
        self.return_to_province_menu = True
        self.renaming_unit = None
        self.rename_text = ""

        # Start editable until the province and active unit view are known.
        self.read_only = False

        self.scroll.value = 0
        self.scroll.limit = 0
        self.row_height = UNIT_ROW_HEIGHT

        self.unit_library = queries.get_unit_library(self.map_screen)

    def _begin_command_session(self, province, map_ref):
        """Reset per-visit state and read the map's one-shot entry flags.

        Returns whether the visit should open the battle panel, which a combat
        bubble on the map requests.
        """
        self.target_province = province
        self.attach_live_map(map_ref)
        self.return_to_province_menu = getattr(
            map_ref, "_orders_return_to_province_menu", True)
        if hasattr(map_ref, "_orders_return_to_province_menu"):
            delattr(map_ref, "_orders_return_to_province_menu")
        open_battle_on_entry = bool(
            getattr(map_ref, "_orders_entered_from_combat_bubble", False))
        self.entered_from_combat_bubble = open_battle_on_entry
        if hasattr(map_ref, "_orders_entered_from_combat_bubble"):
            delattr(map_ref, "_orders_entered_from_combat_bubble")
        self.battle_screen = None
        self.scroll.value = 0
        self.renaming_unit = None
        self.rename_text = ""
        return open_battle_on_entry

    def exit_screen(self):
        # The battle inspector is an optional child panel now, so leaving
        # Orders removes both windows in one transition back to the map.
        self.battle_screen = None
        # Selection belongs to this Orders session.  Returning to the map or
        # province menu must not leave a group armed for an accidental move.
        if self.map_screen:
            self.map_screen.clear_map_unit_selection()
        if self.entered_from_combat_bubble or not self.return_to_province_menu:
            # A combat bubble is a direct map entry point, so Back should
            # return to the map rather than reopen the selected province menu.
            if self.map_screen:
                self.map_screen.deselect_province()
            super().exit_screen()
            return

        # Orders entered from the province menu deliberately keeps that menu alive.
        super().exit_screen()

    def on_enter(self, app, previous):
        game_map = app.states["MAP"]
        if game_map.selected_province:
            self.start_with_province(game_map.selected_province, game_map)

    def _mark_draft_changed(self):
        """Publish one order-edit boundary to the hosting map cache/sync path."""
        self.map_screen.invalidate_map_presentation_cache()

    def go_to_battle(self):
        """Opens the battle inspector beside Orders without leaving it."""
        if not self.map_screen or not self.target_province:
            return
        if not queries.is_province_in_active_combat(self.map_screen, self.target_province):
            self.refresh_ui()
            return
        self.open_battle_panel()

    def battle_panel_rect(self):
        """The clear right-hand space beside Orders while a battle is open."""
        x = self.panel_rect.right + BATTLE_PANEL_GAP
        width = self.map_screen.map_mode_rect.left - BATTLE_PANEL_GAP - x
        # A battle inspector needs room for its unit rows even when Orders is
        # currently compact because the selected roster is short.
        return pygame.Rect(x, self.panel_rect.y, max(1, width), PANEL_HEIGHT)

    def open_battle_panel(self):
        """Creates the optional in-Orders battle panel for this province."""
        if not self.map_screen or not self.target_province:
            return
        if not queries.is_province_in_active_combat(self.map_screen, self.target_province):
            self.refresh_ui()
            return
        if self.battle_screen is None:
            self.battle_screen = battle_screen.Battle_Screen(
                self.map_screen, self.target_province, origin_screen=self,
                embedded_rect=self.battle_panel_rect())
        self.refresh_ui()

    def close_battle_panel(self, panel=None):
        """Removes the battle pane while keeping Orders open."""
        if panel is not None and panel is not self.battle_screen:
            return
        self.battle_screen = None
        self.refresh_ui()

    def handle_orders_key(self):
        """Q. Open Orders -- see screens.game.map_input.open_orders_keybind."""
        map_input.open_orders_keybind(self.map_screen, origin=self)

    def handle_economy_key(self):
        """W. Open Production -- see screens.game.map_input.open_production_keybind."""
        map_input.open_production_keybind(self.map_screen, origin=self)

    @staticmethod
    def _play_order_sound(kind, results):
        """Play one effect when a player action changes at least one order.

        Returns whether it played.
        """
        changed = any(result.changed for result in results)
        if changed:
            sound_effects.play_ui_sound(kind)
        return changed

    def _finish_batch_command(self, label, count):
        if not count:
            self.map_screen.show_feedback(f"No selected units can {label.lower()} now.")
            return
        self._mark_draft_changed()
        self.map_screen.show_feedback(f"{label} ordered for {count} selected unit{'s' if count != 1 else ''}.")
        self.refresh_ui()

    def _command_blocked_silent(self, unit):
        """True if the player may not give this unit orders.

        Every order-issuing method needs this check, not just the buttons that call it.
        """
        # Lightweight UI test doubles omit optional mode/controller hooks.
        map_ref = self.map_screen
        if self.read_only:
            return True
        if unit.get("owner") != map_ref.session.player_country:
            return True
        can_command = getattr(map_ref, "can_select_map_units", None)
        return bool(can_command and not can_command())

    def _command_blocked(self, unit):
        """Like _command_blocked_silent, but also surfaces feedback to the player."""
        if self._command_blocked_silent(unit):
            self.map_screen.show_feedback("You cannot command this unit right now.")
            return True
        return False

    def _get_action_icon(self, name, button_size, *, color=None):
        """Fill the button's icon area, scaling small glyphs up as well as down."""
        icon_side = max(1, min(button_size) - 2 * ACTION_ICON_INSET)
        key = (name, icon_side, color)
        if key not in self.action_icons:
            self.action_icons[key] = symbol_loader.get_symbol(
                name, zoom=1, color=color, fit_size=(icon_side, icon_side))
        return self.action_icons[key]

    def _unit_menu_buttons(self, rect, index, unit, province):
        order = unit.get("order")
        order_type = order.get("type") if isinstance(order, dict) else None
        buttons = []
        combat_cache = {}

        def add(label, help_text, callback, *, enabled=True, danger=False, sound_kind="click"):
            y = rect.y + 3 + len(buttons) * ROW_ACTION_SIZE
            button = HudButton(rect.x + 3, y, (rect.width - 6, ROW_ACTION_SIZE),
                               label, callback, font_preset="tiny", danger=danger,
                               sound_kind=sound_kind)
            button.help_text = help_text
            button.disabled = not enabled
            buttons.append(button)

        def add_maintenance(kind, label, start):
            if order_type == kind:
                add(f"Cancel {label.lower()}", f"Cancel {label.lower()} order",
                    lambda: self.cancel_unit_order(index, province), sound_kind=None)
                return
            try:
                prepared = unit_actions.maintenance_order(
                    self.map_screen, unit["owner"], province, unit, kind, combat_cache=combat_cache)
            except ValueError as error:
                add(label, str(error), lambda: None, enabled=False)
                return
            help_text, callback = start(prepared)
            add(label, help_text, callback)

        add("Rename", "Rename unit", lambda: self.start_renaming(unit))
        if order_type == "CONVERT" or queries.truck_ship_conversion_order(
                unit, self.map_screen.world.scenario_settings, context=self.map_screen):
            add_maintenance("CONVERT", "Convert", lambda prepared: (
                f"Convert to {prepared['to']}", lambda: self.convert_unit(index, province)))
        add_maintenance("UPGRADE", "Upgrade", lambda prepared: (
            f"Upgrade to {prepared['target_type']}",
            lambda: self.upgrade_unit(index, prepared["target_type"], province)))
        if order_type == "DISBAND":
            add("Cancel disband", "Cancel disband order",
                lambda: self.cancel_unit_order(index, province), sound_kind=None)
        else:
            add("Disband", "Disband unit", lambda: self.disband_unit(index, province), danger=True)
        return buttons

    def start_renaming(self, unit):
        if self._command_blocked(unit):
            return
        self.renaming_unit = unit
        self.rename_text = unit.get("custom_name", "")
        self.refresh_ui()

    def save_unit_name(self):
        unit = self.renaming_unit
        if unit is None or self._command_blocked(unit):
            return
        if self.rename_text.strip():
            unit["custom_name"] = self.rename_text.strip()
        else:
            unit.pop("custom_name", None)
        self.renaming_unit = None
        self._mark_draft_changed()
        self.refresh_ui()

    def _completion_label(self, days):
        tm = getattr(getattr(self.map_screen, "world", None), "time_manager", None)
        if tm is not None:
            return tm.date_string_in_days(days)
        return f"{days} day{'s' if days != 1 else ''}"

    def upgrade_unit(self, index, target_type, province=None):
        name = queries.get_unit_display_name(target_type, self.unit_library)
        self._apply_maintenance(index, province, {"type": "UPGRADE", "target_type": target_type},
                                lambda order: f"Upgrade to {name} ordered ({self._completion_label(order['turns_left'])}).")

    def _apply_maintenance(self, index, province, order, feedback):
        province = province or self.target_province
        units = province.get("units", [])
        if not 0 <= index < len(units):
            return
        unit = units[index]
        if self._command_blocked(unit):
            return
        try:
            result = unit_actions.apply_action(self.map_screen, unit["owner"], province, unit, order)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return
        self._mark_draft_changed()
        self.map_screen.show_feedback(feedback(result.order))
        self.refresh_ui()

    def disband_unit(self, index, province=None):
        province = province or self.target_province
        units = province.get("units", [])
        if 0 <= index < len(units):
            unit = units[index]
            if self._command_blocked(unit):
                return
            unit_actions.apply_action(self.map_screen, unit["owner"], province, unit, {"type": "DISBAND", "turns_left": 1})
            self._mark_draft_changed()
            self.map_screen.show_feedback(
                f"Disbanding {queries.get_unit_display_name(unit.get('type'), self.unit_library)} ({self._completion_label(1)})")
            self.refresh_ui()

    def convert_unit(self, index, province=None):
        self._apply_maintenance(index, province, {"type": "CONVERT", "to": unit_actions.AUTO_CONVERSION_TARGET},
                                lambda order: f"Converting to {order['to']} ({self._completion_label(order['turns_left'])})")

    def cancel_unit_order(self, index, province=None):
        province = province or self.target_province
        units = province.get("units", [])
        if 0 <= index < len(units):
            if self._command_blocked(units[index]):
                return
            if "order" in units[index]:
                had_order = bool(units[index]["order"])
                result = unit_actions.cancel_action(self.map_screen, units[index]["owner"], province, units[index])
                if had_order:
                    self._play_order_sound("cancel_orders", [result])
                self._mark_draft_changed()
                self.map_screen.show_feedback("Order Cancelled")
                self.refresh_ui()

    @property
    def text_input_active(self):
        return self.renaming_unit is not None or super().text_input_active

    def touch_map_at(self, position):
        map_screen = self.map_screen
        if (map_screen is None or self.panel_rect.collidepoint(position)
                or (self.battle_screen is not None
                    and self.battle_screen.panel_rect.collidepoint(position))
                or map_input.map_ui_bar_at_position(map_screen, position)
                or army_panel.blocks_map_touch(map_screen, position, orders_screen=self)):
            return None
        if any(element.visible and element.rect.collidepoint(position)
               for element in self.elements if isinstance(element, Button)):
            return None
        return map_screen

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        if self.map_screen is not None:
            self.map_screen.cancel_pointer_input()
            self.map_screen.unit_selection_drag = None
        if self.battle_screen is not None:
            self.battle_screen.cancel_pointer_input()

    def _handle_clock_pointer(self, event):
        handled = super()._handle_clock_pointer(event)
        if handled and event.type == pygame.MOUSEBUTTONUP:
            # A drag can start in Orders and end over the clock.
            self.cancel_pointer_input()
            if event.button == 1:
                self.map_screen._ignore_left_until_release = False
        return handled

    def handle_live_events(self, events):
        for event in events:
            # Opening a combat bubble consumes its release even if the new
            # battle panel now covers the pointer.
            if (self.map_screen and self.map_screen._ignore_left_until_release
                    and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)
                    and event.button == 1):
                if event.type == pygame.MOUSEBUTTONUP:
                    self.map_screen._ignore_left_until_release = False
                continue
            # Battle is a child pane, not a modal stacked over Orders. Route
            # events in its rectangle first so its scrollbars
            # remain interactive while the left Orders panel stays live.
            if self.battle_screen is not None and event.type in (
                    pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                    pygame.MOUSEMOTION, pygame.MOUSEWHEEL):
                event_pos = getattr(event, "pos", pygame.mouse.get_pos())
                dragging_battle_scrollbar = any(
                    self.battle_screen.pane(pane).bar_drag for pane in self.battle_screen.pane_rects())
                # Keep a grabbed battle scrollbar in control until release,
                # including when the cursor leaves the child panel.
                if (self.battle_screen.panel_rect.collidepoint(event_pos)
                        or dragging_battle_scrollbar):
                    self.battle_screen.handle_events([event])
                    continue

            if self._handle_map_hud_event(event):
                return

            if self._handle_panel_event(event):
                continue

            if event.type == pygame.KEYDOWN and self.renaming_unit is not None:
                if event.key == pygame.K_RETURN:
                    self.save_unit_name()
                elif event.key == resolve_keybind(self, "BACK"):
                    self._cancel_command_input()
                else:
                    self.rename_text, _ = process_text_input(event, self.rename_text, max_length=UNIT_NAME_MAX_LENGTH)
                return

            # --- Scrollbar click/drag (grab the handle or jump via the track),
            # or grab the panel's own content and drag it directly ---
            if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) and event.button == 1:
                if self.handle_list_scroll(event, content=True):
                    return

            # --- Handle Mousewheel Scrolling ---
            if event.type == pygame.MOUSEWHEEL:
                # The header stays fixed; only the roster viewport takes the wheel.
                if self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
                    self.scroll_by(event, speed=WHEEL_SCROLL_STEP)

            # Screen dispatches additional_events after the widgets. Doing
            # it again can overwrite a mission with movement on the same click.
            super().handle_live_events([event])

    def additional_events(self, event):
        map_input.resolve_map_mouse_gesture_conflict(self.map_screen, event)
        if self.map_screen._ignore_left_until_release:
            if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self.map_screen._ignore_left_until_release = False
                return
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                return
        if self.map_screen._ignore_right_until_release:
            if event.type == pygame.MOUSEBUTTONUP and event.button == 3:
                self.map_screen._ignore_right_until_release = False
                return
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                return

        # Dragging the scrollbar handle (or the panel's own content) takes
        # priority over camera panning/hover.
        if event.type == pygame.MOUSEMOTION and (self.scroll.bar_drag
                                                  or self.is_content_dragging()):
            self.handle_list_scroll(event, content=True)
            return

        mx, my = pygame.mouse.get_pos()

        # The entire compact panel is UI, including its fixed header. Keeping
        # one rect for drawing, clipping and input prevents map clicks leaking
        # through a gap between the controls and roster.
        panel_rect = self.panel_rect
        event_pos = getattr(event, "pos", (mx, my))
        on_ui = (panel_rect.collidepoint(event_pos)
                 or map_input.map_ui_bar_at_position(self.map_screen, event_pos))
        # Exclude Orders turns a map-pan binding into main-map-only panning,
        # leaving that button free for the normal Orders move gesture.
        pan_buttons = map_input.mouse_buttons_for_map_panning(in_orders=True)
        # ``camera`` is optional only for lightweight Orders test doubles;
        # every playable map supplies it.
        camera = self.map_screen.camera
        if (camera is not None
                and not (event.type == pygame.MOUSEWHEEL and on_ui)):
            camera.handle_input(event, self.map_screen, on_ui, pan_buttons=pan_buttons)
            if (event.type == pygame.MOUSEBUTTONUP
                    and camera.finish_pan_drag(event.button)
                    and map_input.mouse_button_has_action(event, "issue_orders")):
                return

        if map_input._handle_combat_bubble_click(
                self.map_screen, event, on_ui, origin=self):
            return

        if self._handle_map_selection_event(event, on_ui):
            return

        if (event.type == pygame.MOUSEBUTTONDOWN
                and map_input.mouse_button_has_action(event, "issue_orders")):
            return

        if (event.type == pygame.MOUSEBUTTONUP
                and map_input.mouse_button_has_action(event, "issue_orders")):
            if not on_ui and not self.read_only:
                destination = queries.get_clicked_province(event.pos, self.map_screen)
                if destination and self.map_screen.selected_unit_records():
                    if self.map_screen.issue_selected_move_orders(
                            destination,
                            append=bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)):
                        self.refresh_ui()
            return

        if event.type == pygame.MOUSEMOTION:
            map_input.update_hover(self.map_screen, event.pos, workspace=self)

    def _order_summary(self, unit):
        if not queries.unit_has_active_order(unit):
            return "Ready"

        order = unit["order"]
        path = list(order.get("path", []))
        if path:
            step_word = "step" if len(path) == 1 else "steps"
            return f"Move: {len(path)} {step_word} to P{path[-1]}"

        order_type = order.get("type", "")
        days = order.get("turns_left")
        day_suffix = f" | {days}d" if days is not None else ""
        if order_type == "CONVERT":
            return f"Convert to {order.get('to', '?')}{day_suffix}"
        if order_type == "UPGRADE":
            return f"Upgrade to {queries.get_unit_display_name(order.get('target_type', '?'))}{day_suffix}"
        if order_type == "DISBAND":
            return f"Disbanding{day_suffix}"
        return order_type.title() if order_type else "Order queued"

    def _unit_row_rect(self, display_index):
        content = self.scroll.content_rect
        y = content.y + display_index * self.row_height + self.scroll.value
        return pygame.Rect(content.x + 2, y, content.width - 4, self.row_height)

    @staticmethod
    def _row_action_rects(row):
        menu = pygame.Rect(0, 0, ROW_ACTION_SIZE, ROW_ACTION_SIZE)
        menu.midright = (row.right - 3, row.centery)
        cancel = menu.move(-ROW_ACTION_SIZE - ROW_ACTION_GAP, 0)
        return cancel, menu

    @staticmethod
    def _unit_row_health(unit):
        try:
            return float(unit.get("health", 0)), max(1.0, float(unit.get("max_health", 1)))
        except (TypeError, ValueError):
            return 0.0, 1.0

    @staticmethod
    def _unit_org_ratio(unit):
        return unit.get("org", c.MAX_ORG) / c.MAX_ORG

    @staticmethod
    def _draw_unit_meter(surface, rect, ratio, color):
        pygame.draw.rect(surface, UNIT_METER_TRACK_COLOR, rect)
        height = round(rect.height * max(0, min(1, ratio)))
        if height:
            pygame.draw.rect(surface, color, (rect.x, rect.bottom - height, rect.width, height))

    def _draw_unit_row(self, surface, row, row_key, unit, display_index, owner_color,
                       name_font, tiny_font):
        is_own = unit.get("owner") == self.map_screen.session.player_country
        selectable = is_own and not self._command_blocked_silent(unit)
        selected = selectable and self.map_screen.is_unit_selected(unit)

        row_color = c.HUD_INSET_COLOR if display_index % 2 else c.HUD_PANEL_BG
        if selected:
            row_color = c.HUD_BUTTON_COLOR
        pygame.draw.rect(surface, row_color, row)
        pygame.draw.line(surface, UNIT_METER_TRACK_COLOR,
                         (row.left, row.bottom - 1), (row.right - 1, row.bottom - 1))
        row_owner_color = self.map_screen.nation_colors.get(
            queries.get_unit_combat_owner(unit), owner_color)
        if selected:
            pygame.draw.rect(surface, row_owner_color, (row.left, row.top, 2, row.height - 1))

        hp, max_hp = self._unit_row_health(unit)
        meter = pygame.Rect(row.x + 6, row.y + 3, 4, row.height - 7)
        self._draw_unit_meter(surface, meter, hp / max_hp, UNIT_HEALTH_COLOR)
        self._draw_unit_meter(surface, meter.move(6, 0), self._unit_org_ratio(unit), UNIT_ORG_COLOR)

        icon_box = pygame.Rect(row.x + 21, row.y + 2, 40, row.height - 5)
        pygame.draw.rect(surface, c.HUD_INSET_COLOR, icon_box)
        icon = self.unit_row_icons.get(row_key)
        if icon:
            surface.blit(icon, icon.get_rect(center=icon_box.center))

        if is_own and queries.unit_has_active_order(unit):
            order = unit["order"]
            kind = "MOVE" if order.get("path") else order.get("type")
            color = c.HUD_ACCENT_COLOR if kind == "MOVE" else None
            status_icon = self._get_action_icon(ORDER_STATUS_ICONS.get(kind, "Circle"),
                                                (18, 18), color=color)
            if status_icon is not None:
                surface.blit(status_icon, status_icon.get_rect(center=(row.x + 73, row.centery)))

        cancel, _menu = self._row_action_rects(row)
        name_x = row.x + 85
        name_width = cancel.left - name_x - 4
        if self.renaming_unit is unit:
            box = pygame.Rect(name_x, row.y + 2, name_width, row.height - 4)
            draw_text_box(surface, box, self.rename_text, active=True, font=tiny_font, pad_x=5)
        else:
            name = unit.get("custom_name") or queries.get_unit_display_name(
                unit.get("type", "Unit"), self.unit_library)
            name_color = c.HUD_TEXT_COLOR if selectable else c.UI_TEXT_MUTED
            label = name_font.render(fit_text(name, name_font, name_width), True, name_color)
            surface.blit(label, label.get_rect(midleft=(name_x, row.centery)))

    def draw_background(self, surface):
        # Defer to Map_Screen's own background (flat fill or checkerboard,
        # per the Settings toggle, tinted to the live zoom-based ocean color)
        # instead of the generic always-on checkerboard every other screen
        # without a bg_image_path gets -- Orders is just the map plus a panel.
        if self.map_screen:
            self.map_screen.draw_background(surface)
        else:
            super().draw_background(surface)

    def _current_presentation_state(self):
        """Track map state boundaries."""
        map_ref = self.map_screen
        # Lightweight UI test maps can omit the map's cache revision and selection IDs.
        return (map_ref._presentation_cache_revision,
                map_ref.session.player_country, map_ref.world.time_manager.total_turns,
                map_ref.unit_view_filter, frozenset(map_ref.selected_unit_ids))

    def update(self):
        super().update()
        if self.done or self.live_content_busy:
            return
        if self._presentation_state != self._current_presentation_state():
            self.refresh_live_contents()
        map_input.update_relations_hover(self.map_screen, workspace=self)

    def refresh_live_contents(self):
        super().refresh_live_contents()
        if self.battle_screen is not None:
            if not queries.is_province_in_active_combat(self.map_screen, self.target_province):
                self.battle_screen = None
            else:
                self.battle_screen.refresh_ui()

    def _cache_row_icon(self, row_key, unit):
        """Build one roster row's unit icon in its combat owner's color."""
        combat_owner = queries.get_unit_combat_owner(unit)
        row_owner_color = self.map_screen.nation_colors.get(combat_owner, (200, 200, 200))
        self.unit_row_icons[row_key] = symbol_loader.get_symbol(
            unit.get("type", ""), zoom=1, color=row_owner_color, country=combat_owner,
            fit_size=(36, 18))

    def _active_command_help(self):
        """Tooltip guidance while a unit name is being edited."""
        if self.renaming_unit is not None:
            return "Type a name | Enter saves | Esc cancels"
        return None

    def _draw_selected_order_paths(self, surface, records, owner_color):
        """Draw each selected unit's current order on the map, through fog.

        Each path begins at its own province and keeps its own speed, even
        when the group spans the map.
        """
        for unit, origin in records:
            if not self.map_screen.is_unit_selected(unit):
                continue
            order = unit.get("order", {})
            if not isinstance(order, dict):
                continue
            path = order.get("path", [])
            if path:
                overlay_renderer.draw_split_movement_path(
                    surface, self.map_screen, origin, path,
                    queries.move_route_day_steps(self.map_screen, unit, path), owner_color, force_visible=True,
                    progress=queries.move_progress(unit))

    def _cancel_command_input(self):
        """Cancel an inline rename if one is in progress."""
        if self.renaming_unit is not None:
            self.renaming_unit = None
            self.refresh_ui()
            return True
        return False

    def handle_back_key(self):
        if not self._cancel_command_input():
            self.go_back()

    def _handle_map_hud_event(self, event):
        """The map's buttons drawn over the screen. Return True when the screen is closing."""
        return False

    def _handle_panel_event(self, event):
        """Screen-specific panel input before the shared row input. Return True to consume."""
        return False

    def _handle_map_selection_event(self, event, on_ui):
        """Screen-specific map click input. Return True to consume the event."""
        return False

    def _return_to_clicked_province(self, position):
        """Leave for the map inspector after a short empty-map click.

        Outside an armed modal command, a short map click returns to the
        state or unnamed tile under the pointer.
        """
        if map_input._select_map_province(self.map_screen, position):
            self.return_to_province_menu = True
            self.entered_from_combat_bubble = False
        self.exit_screen()
