"""One province's battle: who attacks it, who defends it, and how it will go.

A land battle is fought for one province by every unit attacking it from the
provinces next door against the land units holding it (combat_rules.land_battle);
a sea battle by the enemies sharing a sea province. Each side's front line fights
and its reserve waits behind it, both picked by the combat rules, so there is
nothing here to edit: the panel shows the two sides, the width, and the shared
forecast (combat_forecast).

The Orders screen owns a compact unit-command panel on the left and this panel
fills the clear space beside it when opened. A ModalScreen rather than a
registered state, because it is an inspector rather than a mode -- see the class
docstring. Orders stays one step away, so bombardment and retreat stay reachable
mid-battle.
"""

import pygame

import data.constants as c
from data import queries
from map_logic.system32 import combat_forecast, combat_rules
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.panels import sidebar_info
from ui.bars import ui_bars, view_mode_buttons
from ui.navigation.modal_screen import ModalScreen
from ui.background_styles import BATTLE_CARD_COLORS, COMBAT_PANEL_STYLES, battle_card_color
from ui import dialogs
from ui.widgets.ui_elements import (
    draw_pixel_panel, draw_wrapped_icon_row, get_combat_stat_entries,
    get_bombardment_stat_entries, make_info_button,
)
from ui.widgets.text_utils import wrap_text

from ui.rendering import symbol_loader


#: The two sides' rosters, the player's side first.
PANE_FRONT = "front"
PANE_ENEMY = "enemy"
UNIT_PANES = (PANE_FRONT, PANE_ENEMY)

CARD_COLUMNS = 4
CARD_H = 86
CARD_GAP = 4
CARD_ICON_SIZE = 24
CARD_PADDING = 4
CARD_STAT_H = 16
ROW_H = CARD_H + CARD_GAP
COL_GAP = 10
HEADER_H = 26
SCROLLBAR_W = 15
SCROLLBAR_GAP = 4
UNIT_ICON_GAP = 4
UNIT_ICON_PADDING = 6
UNIT_ICON_SIZE = 48
COLOR_HELP_BUTTON_TOP = 8

#: Room reserved at the very bottom of the panel for the shared view-mode
#: button row (Resources/Blank/Units/Economy), which is drawn at the same
#: screen-fixed y as every other screen's copy of it -- see refresh_ui and
#: _layout, which both shrink to make room for it instead of drawing under it.
VIEW_MODE_ROW_RESERVE = 40

# The projected winner lives below the scrolling panes and above the fixed
# footer controls, so it stays visible while a roster is scrolled.
OUTCOME_H = 48
OUTCOME_GAP = 8


# The embedded inspector sits close under its title to leave room for the rosters.
EMBEDDED_TITLE_Y_OFFSET = 8


class Battle_Screen(ModalScreen):
    """One province's battle, and the player's units in it.

    Not a registered state like Orders_Screen: that would need an entry in
    main.py's state table, an on_enter hook and a row in the test harness's
    MAP_LAYERED_STATES, which is three files of state-machine wiring for a
    screen that inspects one province and closes. It normally runs as a panel
    owned by Orders_Screen; ModalScreen remains available for legacy direct
    callers and gives that fallback the dimmed freeze-frame and chrome.
    """

    PANEL_SIZE = (1240, 680)
    ROW_HEIGHT = ROW_H
    PAD = 16
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_DANGER
    PANEL_STYLE = COMBAT_PANEL_STYLES["main"]

    def __init__(self, map_screen, province, origin_screen=None, embedded_rect=None):
        self.province = province
        # Both set before super(), because ModalScreen.__init__ asks for the
        # title and the title depends on whether any of these units are ours.
        self.map_screen = map_screen
        self.player = map_screen.session.player_country
        # The screen this battle was pushed over, normally Orders -- see
        # close_and_navigate.
        self.origin_screen = origin_screen or map_screen
        self.embedded = embedded_rect is not None
        panel_size = embedded_rect.size if embedded_rect is not None else None
        super().__init__(map_screen, self.get_panel_title(), panel_size=panel_size)
        if embedded_rect is not None:
            self.panel_rect = pygame.Rect(embedded_rect)
            self.TITLE_Y_OFFSET = EMBEDDED_TITLE_Y_OFFSET
        # Fog of war: the same rule the Orders panel uses. A province you
        # cannot see is not one whose order of battle you get to read.
        self.visible = queries.is_province_visible(map_screen, province["id"])
        self.regions = {}
        self.outcome = None
        # {pane: [(rect, payload)]}, filled by refresh_ui and read by the
        # foreground painters. Safe to cache because Screen.scroll_by calls
        # refresh_ui on every wheel notch, so the rects never go stale.
        self.row_paint = {}
        self.refresh_ui()

    # ------------------------------------------------------------------ #
    #                              THE FIGHT                             #
    # ------------------------------------------------------------------ #

    def rebuild(self, *, unit_icon_size=(UNIT_ICON_SIZE, UNIT_ICON_SIZE)):
        """Re-reads the battle, which the combat rules pick afresh every hour."""
        self.province = self.map_screen.world.id_to_province.get(self.province["id"], self.province)
        self.battle = combat_rules.battle_at(self.map_screen, self.province)
        self.combat_row_data = {}
        if self.battle is None:
            return
        for unit in self.battle_units():
            row = sidebar_info.unit_roster_row(unit, self.province, self.map_screen.world.nation_data, True)
            combat_owner = queries.get_unit_combat_owner(unit)
            row["unit_icon"] = symbol_loader.get_symbol(
                unit["type"], zoom=1, country=combat_owner,
                color=self.map_screen.nation_colors.get(combat_owner, c.UI_TEXT_LIGHT),
                fit_size=unit_icon_size)
            row["entries"] = get_combat_stat_entries(
                row["attack"], row["defense"], int(unit.get("health", 0)),
                row["speed"], labeled=False, defense_bonus=row["fort"])
            if row["bombard"] is not None:
                row["entries"].extend(get_bombardment_stat_entries(*row["bombard"], labeled=False))
            self.combat_row_data[id(unit)] = row

    def battle_units(self):
        return [unit for side in self.battle.sides for unit in side.front + side.reserve]

    def is_mine(self, side):
        return side is not None and any(
            unit.get("owner") == self.player
            for unit in side.front + side.reserve)

    def near_far(self):
        """The battle's two sides, the player's first when they hold one, so a
        player never has to work out which half of "6 v 3" is theirs."""
        attackers, defenders = self.battle.sides
        if self.is_mine(defenders):
            return defenders, attackers
        return attackers, defenders

    def side_label(self, side):
        if self.battle.width is None:
            return ""
        return "Attacking" if side is self.battle.sides[0] else "Defending"

    @staticmethod
    def side_units(side):
        """All units visually contributing to a combat side."""
        return list(side.front) + list(side.reserve)

    def side_display_nations(self, side):
        """Actual owners in stable order for a side's visual presentation."""
        return list(side.nations)

    def my_units(self):
        """The units in this battle the player may actually give orders to."""
        if self.battle is None:
            return []
        return [u for u in self.battle_units() if u.get("owner") == self.player]

    def can_command(self, unit):
        """Whether this particular unit takes orders from the player."""
        return unit.get("owner") == self.player

    # ------------------------------------------------------------------ #
    #                              COMMANDS                              #
    # ------------------------------------------------------------------ #

    def _orders_state(self):
        # Deferred import: screens.game.map_input imports this module at load
        # time to open battles.
        from screens.game import map_input
        return map_input.orders_state(self.map_screen)

    def go_to_orders(self):
        """Bombard and retreat live in Orders, and both matter mid-battle."""
        if self.embedded:
            self.exit_screen()
            return
        # When the inspector is embedded in Orders, closing it simply removes
        # the child pane. Keep the handoff for legacy/direct modal opens too,
        # so every route still reaches Orders before anything else.
        if self.origin_screen is not self.map_screen:
            self.done = True
        else:
            self.close_and_navigate(self._orders_state())

    def exit_screen(self):
        """Closing the battle inspector -- the Close button, or Back/Esc.

        The battle inspector is normally embedded in Orders, where this removes
        only the right-hand pane and preserves the left panel. A legacy direct
        map opener is still forwarded into Orders.
        """
        if self.embedded:
            self.done = True
            close_panel = getattr(self.origin_screen, "close_battle_panel", None)
            if close_panel:
                close_panel(self)
            return
        if self.origin_screen is not self.map_screen:
            self.done = True
            return
        self.close_and_navigate(self._orders_state())

    def go_to(self, state_name):
        """Overridden so screens.game.map_input.navigate_view_mode's generic
        `origin.go_to(state_name)` (used for the shared view-mode button row
        this screen now also carries) closes this modal and forwards on
        correctly instead of just setting next_state, which nothing would
        ever read -- see close_and_navigate.
        """
        self.close_and_navigate(state_name)

    def close_and_navigate(self, state_name):
        """Closes this modal and hands off to `state_name` on whichever screen
        it was opened over. The ordinary battle-close path only marks this
        modal done, so Orders can resume unchanged; explicit view-mode changes
        use this forwarding path to switch the underlying screen as requested.
        """
        self.done = True
        if not (self.origin_screen is self.map_screen and state_name == "MAP"):
            self.origin_screen.go_to(state_name)

    # ------------------------------------------------------------------ #
    #                              LAYOUT                                #
    # ------------------------------------------------------------------ #

    def _layout(self):
        p = self.panel_rect
        top = p.y + 64
        view_mode_reserve = 0 if self.embedded else VIEW_MODE_ROW_RESERVE
        footer_top = p.bottom - 66 - view_mode_reserve
        self.outcome_rect = pygame.Rect(
            p.x + self.PAD, footer_top - OUTCOME_H,
            max(1, p.width - 2 * self.PAD), OUTCOME_H)
        view_h = max(HEADER_H + 1,
                     self.outcome_rect.top - OUTCOME_GAP - top)
        x = p.x + self.PAD
        self.regions = {}
        col_w = (p.width - 2 * self.PAD - COL_GAP) // 2
        for pane in UNIT_PANES:
            self.regions[pane] = pygame.Rect(
                x, top + HEADER_H, col_w, view_h - HEADER_H)
            x += col_w + COL_GAP
        self.list_top = top
        self.view_h = view_h

    def pane_rects(self):
        return self.regions

    def show_color_help(self):
        dialogs.show_info(
            "Battle Card Colors",
            f"{BATTLE_CARD_COLORS['frontline'].capitalize()}: Front line units.\n"
            f"{BATTLE_CARD_COLORS['reserve'].capitalize()}: Reserves.\n\n"
            "Muted, grayer cards: Units you cannot control.")

    # ------------------------------------------------------------------ #
    #                             RENDERING                              #
    # ------------------------------------------------------------------ #

    def _build_footer(self, btn_y):
        p = self.panel_rect
        if self.embedded:
            self.elements.append(
                self.button(p.right - self.PAD - 130, btn_y, 130,
                            "red", "Close Battle", self.exit_screen, sound_kind="back"))
        else:
            self.elements.append(
                self.button(p.x + self.PAD, btn_y, 150,
                            "blue", "Unit Orders", self.go_to_orders))
            self.elements.append(
                self.button(p.right - self.PAD - 110, btn_y, 110,
                            "red", "Close", self.exit_screen, sound_kind="back"))

    def refresh_ui(self):
        self.rebuild()
        self._layout()
        self.elements = []
        self.row_paint = {}
        self.card_surfaces = {}
        self.side_counts = {}
        self.outcome = None
        p = self.panel_rect

        view_mode_reserve = 0 if self.embedded else VIEW_MODE_ROW_RESERVE
        btn_y = p.bottom - 52 - view_mode_reserve
        self._build_footer(btn_y)
        color_help = make_info_button(0, p.y + COLOR_HELP_BUTTON_TOP, self.show_color_help)
        color_help.rect.right = p.right - self.PAD
        self.elements.append(color_help)

        if self.embedded:
            self.view_mode_buttons = []
        else:
            # Deferred import: screens.game.map_input imports this module at load time
            # to open battles, so importing it back at module scope here would close
            # a cycle.
            from screens.game import map_input 
            self.view_mode_buttons = view_mode_buttons.build(
                lambda mode: map_input.navigate_view_mode(self.map_screen, mode, origin=self))
            view_mode_buttons.sync_highlight(self.view_mode_buttons, self.map_screen.secondary_mode)
            self.elements.extend(self.view_mode_buttons)

        if not self.visible or self.battle is None:
            return

        self.outcome = combat_forecast.simulate_battle(self.battle, self.map_screen.world.nation_data)
        for side, pane in zip(self.near_far(), UNIT_PANES):
            units = self.side_units(side)
            self.side_counts[pane] = (len(side.front), len(side.reserve))
            self._unit_cards(pane, units, reserve_ids={id(unit) for unit in side.reserve})

    def _unit_cards(self, pane, unit_list, *, reserve_ids):
        """Passive, cached cards; only the footer actions are buttons."""
        rect = self.regions[pane]
        card_w = (rect.width - SCROLLBAR_W - SCROLLBAR_GAP
                  - (CARD_COLUMNS - 1) * CARD_GAP) // CARD_COLUMNS
        self.row_paint[pane] = []
        rows = (len(unit_list) + CARD_COLUMNS - 1) // CARD_COLUMNS
        # The battle can have fewer cards than when the roster was scrolled.
        scroll = self.pane(pane)
        limit = min(0, rect.height - rows * self.ROW_HEIGHT)
        scroll.value = max(limit, min(0, scroll.value))
        for grid_row, y in self.pane_rows(pane, rows, rect.y, rect.height):
            for column in range(CARD_COLUMNS):
                index = grid_row * CARD_COLUMNS + column
                if index >= len(unit_list):
                    break
                unit = unit_list[index]
                card_rect = pygame.Rect(
                    rect.x + column * (card_w + CARD_GAP), y, card_w, CARD_H)
                self.row_paint[pane].append((card_rect, (unit, "")))
                self.card_surfaces[pane, id(unit)] = self._card_surface(
                    unit, card_rect.size, id(unit) in reserve_ids)

    def _card_surface(self, unit, size, is_reserve):
        surface = pygame.Surface(size, pygame.SRCALPHA)
        color = battle_card_color(frontline=not is_reserve, controllable=self.can_command(unit))
        draw_pixel_panel(surface, surface.get_rect(), color,
                         self.PANEL_BORDER)
        row = self.combat_row_data[id(unit)]
        icon = row["unit_icon"]
        if icon is not None:
            icon = pygame.transform.scale_by(icon, CARD_ICON_SIZE / max(icon.get_size()))
            surface.blit(icon, icon.get_rect(
                center=(size[0] // 2, CARD_PADDING + CARD_ICON_SIZE // 2)))
        # Use the same stat entries as Orders, including the
        # separate fort bonus. Always show defense, including zero.
        entries = dict(row["entries"])
        entries.setdefault(c.ICON_DEFENSE, queries.format_number(row["defense"]))
        for index, key in enumerate((c.ICON_ATTACK, c.ICON_HEALTH, c.ICON_DEFENSE)):
            draw_wrapped_icon_row(
                surface, fonts.get("small"), [(key, entries[key])],
                CARD_PADDING, CARD_PADDING * 2 + CARD_ICON_SIZE + index * CARD_STAT_H,
                c.UI_TEXT_LIGHT, max(1, size[0] - CARD_PADDING * 2), icon_size=16)
        return surface

    # -- painting -------------------------------------------------------- #

    def _paint_side_flags(self, surface, side, x, rect, font, max_flags):
        """A side's flags in a row, counting the overflow rather than truncating.

        A coalition of six will not fit in the column, and a truncated list of
        flags is worse than a short one with a number: it looks like the whole
        side is two nations.
        """
        display_nations = self.side_display_nations(side)
        for nation in display_nations[:max_flags]:
            x = flag_icons.draw_flag_centered(surface, nation, self.map_screen.world.nation_data,
                                              x, rect.y, rect.height)
        extra = len(display_nations) - max_flags
        if extra > 0:
            more = font.render(f"+{extra}", True, c.UI_TEXT_MUTED)
            surface.blit(more, (x, rect.y + (rect.height - font.get_height()) // 2))
            x += more.get_width() + 6
        return x

    def _paint_side_heading(self, surface, rect, side, count_text):
        """Paints a side's flags and front/reserve count above its unit column."""
        header_rect = pygame.Rect(rect.x, rect.y - HEADER_H, rect.width, HEADER_H)
        small = fonts.get("small")
        count_surf = small.render(count_text, True, c.UI_TEXT_DIM)
        available_width = max(1, header_rect.width - count_surf.get_width() - 8)
        flag_step = flag_icons.ROW_FLAG_SIZE[0] + 6
        display_nations = self.side_display_nations(side)
        max_flags = len(display_nations)
        while max_flags > 1:
            extra = len(display_nations) - max_flags
            extra_width = small.size(f"+{extra}")[0] + 6 if extra else 0
            if max_flags * flag_step + extra_width <= available_width:
                break
            max_flags -= 1
        self._paint_side_flags(
            surface, side, header_rect.x, header_rect, small,
            max_flags=max(1, max_flags))
        surface.blit(
            count_surf,
            count_surf.get_rect(midright=(header_rect.right, header_rect.centery)))

    def _paint_outcome(self, surface):
        """The shared forecast's expected winner, and how soon."""
        rect = self.outcome_rect
        ui_bars.draw_translucent_panel(
            surface, rect, (0, 0, 0, 90),
            border_color=c.UI_TEXT_MUTED, border_width=1)

        small = fonts.get("small")
        heading = small.render("OUTLOOK", True, c.UI_TEXT_DIM)
        surface.blit(heading, (rect.x + 8, rect.y + 4))

        outcome = self.outcome or {}
        winner_index = outcome.get("winner_side")
        if winner_index is None:
            for index, line in enumerate(wrap_text("No clear winner expected", small, rect.width - 16)):
                surface.blit(small.render(line, True, c.UI_TEXT_MUTED),
                             (rect.x + 8, rect.y + 24 + index * small.get_height()))
            return

        side = self.battle.sides[winner_index]
        days = outcome.get("turns")
        if days is None:
            turns_text = "time unknown"
        elif days == 0:
            turns_text = "already winning"
        elif days == 1:
            turns_text = "in 1 day"
        else:
            turns_text = f"in {days} days"

        line_y = rect.y + 24
        prefix = small.render("Expected winner:", True, c.UI_TEXT_LIGHT)
        surface.blit(prefix, (rect.x + 8, line_y))
        x = rect.x + 8 + prefix.get_width() + 8
        turn_surf = small.render(turns_text, True, c.UI_TEXT_LIGHT)
        turn_x = rect.right - 8 - turn_surf.get_width()
        available_width = max(1, turn_x - x - 8)
        turn_y = line_y
        if available_width < flag_icons.ROW_FLAG_SIZE[0]:
            # Stack the same winner, flags and duration inside narrow panels.
            x = rect.x + 8
            line_y += small.get_height() + 4
            available_width = max(1, rect.width - 16)
            turn_x = x
            turn_y = line_y + small.get_height() + 4

        # Show as many coalition flags as fit, retaining a +N marker for any
        # remaining members.
        flag_step = flag_icons.ROW_FLAG_SIZE[0] + 6
        display_nations = self.side_display_nations(side)
        max_flags = len(display_nations)
        while max_flags > 1:
            extra = len(display_nations) - max_flags
            extra_width = small.size(f"+{extra}")[0] + 6 if extra else 0
            if max_flags * flag_step + extra_width <= available_width:
                break
            max_flags -= 1
        line_rect = pygame.Rect(x, line_y, max(1, available_width), small.get_height())
        self._paint_side_flags(surface, side, x, line_rect, small,
                               max_flags=max(1, max_flags))
        surface.blit(turn_surf, (turn_x, turn_y))

    def _paint_units(self, pane):
        """Blit cached cards without hover states or gameplay queries."""
        def paint(surface):
            for rect, (unit, _note) in self.row_paint.get(pane, ()):
                surface.blit(self.card_surfaces[pane, id(unit)], rect)
        return paint

    def draw_elements(self, surface):
        """Rows crop to their own pane, and their decoration crops with them.

        Each side has one clip region shared by its front and reserve cards.
        """
        self.draw_panes(surface, foregrounds={pane: self._paint_units(pane) for pane in UNIT_PANES})

    def _composition(self, side):
        """`Vichy France 5  +  German Reich 1` -- a side's members and their units."""
        counts = {}
        for unit in self.side_units(side):
            owner = unit.get("owner", "?")
            counts[owner] = counts.get(owner, 0) + 1
        return "  +  ".join(
            f"{queries.get_country_display_name(nation, self.map_screen.world.nation_data)} {count}"
            for nation, count in counts.items())

    def get_panel_title(self):
        owner = self.province.get("owner", "Unclaimed")
        verb = "Manage" if getattr(self, "battle", None) is not None and self.my_units() else "View"
        owner_name = queries.get_country_display_name(owner, self.map_screen.world.nation_data)
        return f"{verb} Battle - Province {self.province.get('id')} ({owner_name})"

    def draw_body(self, surface):
        p = self.panel_rect

        if not self.visible:
            self.label(surface, "This province is hidden by fog of war.",
                       (p.x + self.PAD, self.list_top), preset="normal")
            return

        if self.battle is None:
            self.label(surface, "Nobody is fighting for this province.",
                       (p.x + self.PAD, self.list_top), preset="normal")
            return

        near, far = self.near_far()
        if self.battle.width is None:
            summary = "Sea battle   |   every ship fights"
        else:
            summary = (f"Combat width {self.battle.width} per side   |   attacked from "
                       f"{self.battle.directions} province{'s' if self.battle.directions > 1 else ''}")
        if not (self.is_mine(near) or self.is_mine(far)):
            summary += "   |   OBSERVING - you have no units in this battle"
        self.label(surface, summary, (p.x + self.PAD, p.y + 30))
        self.label(surface, f"{self._composition(near)}   v   {self._composition(far)}",
                   (p.x + self.PAD, p.y + 48))

        for side, pane in zip((near, far), UNIT_PANES):
            front, reserve = self.side_counts[pane]
            label = self.side_label(side)
            self._paint_side_heading(
                surface, self.regions[pane], side,
                f"{label + ': ' if label else ''}{front} front / {reserve} reserve")
        self._paint_outcome(surface)

    def draw_embedded(self, surface):
        """Paints the battle inspector into the right side of Orders.

        Unlike ModalScreen.draw(), this does not repaint the captured map or
        dim the whole display. Orders has already drawn its live map and owns
        the neighboring left panel; this method paints only this panel's
        frame, contents, controls, and scrollbars.
        """
        if not self.embedded:
            self.draw(surface)
            return

        ui_bars.draw_screen_panel(surface, self, self.get_panel_title())
        self.draw_body(surface)
        self.draw_elements(surface)
        self.draw_foreground(surface)

    def draw_foreground(self, surface):
        for pane in UNIT_PANES:
            rect = self.regions.get(pane)
            if rect:
                # Rows are clipped above this fixed edge as they scroll into
                # the footer, instead of disappearing a whole row early.
                pygame.draw.line(surface, c.UI_TEXT_MUTED,
                                 (rect.left, rect.bottom), (rect.right - 1, rect.bottom))
                # The shared helper shows negative scroll ranges and clears
                # stale hitboxes when a pane no longer needs a scrollbar.
                self.draw_pane_scrollbar(
                    surface, pane, rect.right - SCROLLBAR_W, rect.y, rect.height,
                    width=SCROLLBAR_W)

    def additional_events(self, event):
        self.route_pane_scroll(event)

