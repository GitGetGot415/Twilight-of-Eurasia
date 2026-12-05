"""One province's battle: who attacks it, who defends it, and how it will go.

A land battle is fought for one province by every unit attacking it from the
provinces next door against the land units holding it (combat_rules.land_battle);
a sea battle by the enemies sharing a sea province. Each side's front line fights
and its reserve waits behind it, both picked by the combat rules. The panel
shows both rosters, the forecast, and an hour of damage previewed on copies
of the current front line.

The Orders screen owns a compact unit-command panel on the left and this panel
fills the clear space beside it when opened. A ModalScreen rather than a
registered state, because it is an inspector rather than a mode -- see the class
docstring. Orders stays one step away, so retreat stays reachable mid-battle.
"""

from functools import lru_cache

import pygame

import data.constants as c
from data import queries
from map_logic.system32 import combat_forecast, combat_processor, combat_rules
from map_logic.system32.time_handler import HOURS_PER_DAY
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.panels import sidebar_info
from ui.bars import ui_bars
from ui.navigation.modal_screen import ModalScreen
from ui.background_styles import COMBAT_PANEL_STYLES
from ui.information import tooltip
from ui.widgets.text_utils import fit_text, wrap_text

from ui.rendering import symbol_loader


#: The two sides' rosters, the player's side first.
PANE_FRONT = "front"
PANE_ENEMY = "enemy"
UNIT_PANES = (PANE_FRONT, PANE_ENEMY)

ROW_H = 34
ROW_INSET = 7
STAT_W = 44
BAR_GAP = 4
COL_GAP = 12
BANNER_H = 60
SIDE_HEADER_H = 66
SCROLLBAR_W = 12
UNIT_ICON_SIZE = (24, 18)

ROW_COLOR = (37, 39, 41)
RESERVE_COLOR = (30, 32, 34)
SECTION_COLOR = (48, 51, 53)
LINE_COLOR = (92, 96, 98)
ORG_COLOR = (110, 192, 136)
HEALTH_COLOR = (227, 171, 87)
BAR_TRACK_COLOR = (18, 20, 21)


# The embedded inspector sits close under its title to leave room for the rosters.
EMBEDDED_TITLE_Y_OFFSET = 8


@lru_cache(maxsize=16)
def _terrain_banner(terrain, size):
    image = ui_bars.get_ui_image(f"{terrain}.png", directory=sidebar_info.TERRAINS_DIR)
    banner = pygame.Surface(size)
    banner.fill(RESERVE_COLOR)
    scale = max(size[0] / image.get_width(), size[1] / image.get_height())
    image = pygame.transform.smoothscale_by(image, scale)
    image.set_alpha(104)
    banner.blit(image, image.get_rect(center=banner.get_rect().center))
    return banner


def _hourly_losses(battle, nation_data):
    """Run the current volley on copies and record its incoming and blocked attack."""
    front = {id(unit): unit for side in battle.sides for unit in side.front}
    copies = {key: dict(unit) for key, unit in front.items()}
    losses = {key: dict(incoming=0.0, blocked=0.0) for key in front}
    for targets, attack in combat_rules.exchange(battle, nation_data):
        share = attack / len(targets)
        target_copies = []
        for unit in targets:
            key = id(unit)
            target = copies[key]
            after_defense = combat_rules.damage_after_defense(target, share, nation_data)
            losses[key]["incoming"] += share / HOURS_PER_DAY
            losses[key]["blocked"] += (share - after_defense) / HOURS_PER_DAY
            target_copies.append(target)
        combat_processor.apply_group_damage(
            attack, target_copies, nation_data=nation_data, scale=1 / HOURS_PER_DAY)

    for key, unit in front.items():
        losses[key]["health"] = unit.get("health", 0) - copies[key].get("health", 0)
        losses[key]["org"] = unit.get("org", c.MAX_ORG) - copies[key].get("org", c.MAX_ORG)
    return losses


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
    PANEL_BORDER = LINE_COLOR
    PANEL_BORDER_WIDTH = 2
    PANEL_STYLE = COMBAT_PANEL_STYLES["main"]

    def __init__(self, map_screen, province, origin_screen=None, embedded_rect=None):
        self.province = province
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
        self.refresh_ui()

    # ------------------------------------------------------------------ #
    #                              THE FIGHT                             #
    # ------------------------------------------------------------------ #

    def rebuild(self):
        """Re-reads the battle, which the combat rules pick afresh every hour."""
        self.province = self.map_screen.world.id_to_province.get(self.province["id"], self.province)
        # Match the fog-of-war visibility used by Orders.
        self.visible = queries.is_province_visible(self.map_screen, self.province["id"])
        self.battle = combat_rules.battle_at(self.map_screen, self.province) if self.visible else None
        self.combat_row_data = {}
        if self.battle is None:
            return
        nation_data = self.map_screen.world.nation_data
        for unit in self.battle_units():
            row = sidebar_info.unit_roster_row(unit, self.province, nation_data, True)
            combat_owner = queries.get_unit_combat_owner(unit)
            row["unit_icon"] = symbol_loader.get_symbol(
                unit["type"], zoom=1, country=combat_owner,
                color=self.map_screen.nation_colors.get(combat_owner, c.UI_TEXT_LIGHT),
                fit_size=UNIT_ICON_SIZE)
            row["name"] = unit.get("custom_name") or queries.get_unit_display_name(
                unit["type"], context=self.map_screen)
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

    # ------------------------------------------------------------------ #
    #                              COMMANDS                              #
    # ------------------------------------------------------------------ #

    def _orders_state(self):
        # Deferred import: screens.game.map_input imports this module at load
        # time to open battles.
        from screens.game import map_input
        return map_input.orders_state(self.map_screen)

    def go_to_orders(self):
        """Retreat lives in Orders, and it matters mid-battle."""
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
        """Overridden so a generic `origin.go_to(state_name)` (as in
        screens.game.map_input shortcut handlers) closes this modal and
        forwards on correctly instead of just setting next_state, which nothing
        would ever read -- see close_and_navigate.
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
        panel = self.panel_rect
        self.banner_rect = pygame.Rect(
            panel.x + self.PAD, panel.y + 40, max(1, panel.width - 2 * self.PAD), BANNER_H)
        top = self.banner_rect.bottom + SIDE_HEADER_H
        self.footer_top = panel.bottom - 58
        width = max(1, (self.banner_rect.width - COL_GAP) // 2)
        height = max(1, self.footer_top - 8 - top)
        self.regions = {
            pane: pygame.Rect(self.banner_rect.x + index * (width + COL_GAP), top, width, height)
            for index, pane in enumerate(UNIT_PANES)
        }

    def _build_footer(self):
        panel = self.panel_rect
        y = self.footer_top + 6
        if not self.embedded:
            self.elements.append(
                self.button(panel.x + self.PAD, y, 150, "blue", "Unit Orders", self.go_to_orders))
        self.elements.append(
            self.button(panel.right - self.PAD - 96, y, 96, "grey", "Close", self.exit_screen,
                        sound_kind="back"))

    def refresh_ui(self):
        self.rebuild()
        self._layout()
        self.elements = []
        self.row_paint = {}
        self._build_footer()
        if self.battle is None:
            return

        nation_data = self.map_screen.world.nation_data
        self.outcome = combat_forecast.simulate_battle(self.battle, nation_data)
        self.losses = _hourly_losses(self.battle, nation_data)
        for side, pane in zip(self.near_far(), UNIT_PANES):
            self._build_rows(pane, side)

    def _build_rows(self, pane, side):
        rect = self.regions[pane]
        width = max(1, rect.width - SCROLLBAR_W - 3)
        # The reserve heading scrolls with the roster, dividing the two groups.
        entries = list(side.front) + [None] + list(side.reserve)
        scroll = self.pane(pane)
        scroll.content_rect = rect
        scroll.value = max(min(0, rect.height - len(entries) * ROW_H), min(0, scroll.value))
        self.row_paint[pane] = []
        for index, y in self.pane_rows(pane, len(entries), rect.y, rect.height):
            unit = entries[index]
            row_rect = pygame.Rect(rect.x, y, width, ROW_H - 2)
            if unit is None:
                image = pygame.Surface(row_rect.size)
                image.fill(SECTION_COLOR)
                self.label(image, f"Reserve {len(side.reserve)}", (ROW_INSET, 8))
            else:
                image = self._unit_row(unit, row_rect.size, reserve=index > len(side.front))
            self.row_paint[pane].append((row_rect, image, unit))

    def _unit_row(self, unit, size, *, reserve):
        surface = pygame.Surface(size)
        surface.fill(RESERVE_COLOR if reserve else ROW_COLOR)
        row = self.combat_row_data[id(unit)]
        font = fonts.get("tiny")
        nation_data = self.map_screen.world.nation_data
        owner = queries.get_unit_combat_owner(unit)
        x = flag_icons.draw_flag_centered(surface, owner, nation_data, ROW_INSET, 0, size[1])
        icon = row["unit_icon"]
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=(x + UNIT_ICON_SIZE[0] // 2, size[1] // 2)))
        x += UNIT_ICON_SIZE[0] + 5
        stats_right = size[0] - ROW_INSET
        name_width = max(1, stats_right - 2 * STAT_W - x - 5)
        name = fit_text(row["name"], font, name_width)
        self.label(surface, name, (x, 3), c.UI_TEXT_LIGHT if reserve else c.UI_TEXT_BRIGHT, "tiny")

        health = unit.get("health", 0) / (unit.get("max_health") or c.DEFAULT_UNIT_HP)
        org = unit.get("org", c.MAX_ORG) / c.MAX_ORG
        bar_width = max(1, (name_width - BAR_GAP) // 2)
        for index, (fraction, color) in enumerate(((org, ORG_COLOR), (health, HEALTH_COLOR))):
            bar = pygame.Rect(x + index * (bar_width + BAR_GAP), size[1] - 9, bar_width, 4)
            pygame.draw.rect(surface, BAR_TRACK_COLOR, bar)
            bar.width = round(bar.width * max(0.0, min(1.0, fraction)))
            pygame.draw.rect(surface, color, bar)

        for offset, stat in ((STAT_W, "attack"), (0, "defense")):
            text = font.render(queries.format_number(row[stat]), True, c.UI_TEXT_LIGHT)
            surface.blit(text, text.get_rect(midright=(stats_right - offset, size[1] // 2)))
        return surface

    def _paint_banner(self, surface):
        rect = self.banner_rect
        terrain = self.province.get("terrain") or "Unknown"
        art_key = terrain.replace(" ", "_").title()
        surface.blit(_terrain_banner(art_key, rect.size), rect)
        pygame.draw.rect(surface, LINE_COLOR, rect, 1)
        terrain_label = terrain.replace("_", " ").title()
        if self.battle.width is None:
            summary = f"{terrain_label}  ·  Sea battle"
        else:
            directions = self.battle.directions
            direction_label = "direction" if directions == 1 else "directions"
            summary = f"{terrain_label}  ·  Width {self.battle.width}  ·  {directions} {direction_label}"
        self._center_banner_text(surface, summary, rect.y + 9, c.UI_TEXT_BRIGHT)

        winner_index = self.outcome.get("winner_side")
        outlook = "No clear winner"
        if winner_index is not None:
            winner = self.outcome.get("winner_nation") or self.battle.sides[winner_index].nations[0]
            name = queries.get_country_display_name(winner, self.map_screen.world.nation_data)
            outlook = f"{name} favored"
            days = self.outcome.get("turns")
            if days:
                outlook += "  ·  ~1 day" if days == 1 else f"  ·  ~{days} days"
        self._center_banner_text(surface, outlook, rect.y + 32, c.UI_TEXT_LIGHT)

    def _center_banner_text(self, surface, text, y, color):
        font = fonts.get("small")
        label = font.render(fit_text(text, font, self.banner_rect.width - 16), True, color)
        surface.blit(label, label.get_rect(midtop=(self.banner_rect.centerx, y)))

    def _paint_side_heading(self, surface, rect, side):
        font = fonts.get("tiny")
        x = rect.x + ROW_INSET
        y = rect.y - SIDE_HEADER_H
        role = self.side_label(side)
        role_text = font.render(role, True, c.UI_TEXT_BRIGHT)
        role_rect = role_text.get_rect(topright=(rect.right - ROW_INSET, y + 5))
        surface.blit(role_text, role_rect)

        nation_data = self.map_screen.world.nation_data
        flag_width = flag_icons.ROW_FLAG_SIZE[0] + 6
        available = role_rect.left - x - 6
        max_flags = max(1, available // flag_width)
        if len(side.nations) > max_flags:
            max_flags = max(1, (available - font.size(f"+{len(side.nations)}")[0]) // flag_width)
        for nation in side.nations[:max_flags]:
            x = flag_icons.draw_flag_centered(surface, nation, nation_data, x, y, 24)
        if len(side.nations) > max_flags:
            self.label(surface, f"+{len(side.nations) - max_flags}", (x, y + 5), preset="tiny")
        elif len(side.nations) == 1:
            name = queries.get_country_display_name(side.nations[0], nation_data)
            self.label(surface, fit_text(name, font, role_rect.left - x - 6), (x, y + 5),
                       c.UI_TEXT_LIGHT, "tiny")

        health = sum(self.losses[id(unit)]["health"] for unit in side.front)
        org = sum(self.losses[id(unit)]["org"] for unit in side.front)
        x = rect.x + ROW_INSET
        summary = f"Est. / h    HP −{health:.1f}    ORG −{org:.1f}"
        self.label(surface, fit_text(summary, font, rect.width - 2 * ROW_INSET),
                   (x, y + 26), c.UI_TEXT_LIGHT, "tiny")

        header = pygame.Rect(rect.x, rect.y - 20, rect.width - SCROLLBAR_W - 3, 18)
        pygame.draw.rect(surface, SECTION_COLOR, header)
        count = str(len(side.front))
        if self.battle.width is not None:
            count += f" / {self.battle.width}"
        self.label(surface, f"Front {count}", (x, header.y + 2), preset="tiny")
        for offset, label in ((STAT_W, "ATK"), (0, "DEF")):
            text = font.render(label, True, c.UI_TEXT_DIM)
            surface.blit(text, text.get_rect(midright=(header.right - ROW_INSET - offset, header.centery)))

    def _paint_units(self, pane):
        def paint(surface):
            pointer = pygame.mouse.get_pos()
            for rect, image, unit in self.row_paint.get(pane, ()):
                surface.blit(image, rect)
                if unit is not None and rect.collidepoint(pointer):
                    pygame.draw.rect(surface, LINE_COLOR, rect, 1)
        return paint

    def draw_elements(self, surface):
        self.draw_panes(surface, foregrounds={pane: self._paint_units(pane) for pane in UNIT_PANES})

    def get_panel_title(self):
        return f"Battle · Province {self.province['id']}"

    def draw_body(self, surface):
        if self.battle is None:
            message = "No active battle" if self.visible else "Hidden by fog of war"
            self.label(surface, message, self.banner_rect.topleft)
            return

        self._paint_banner(surface)
        for side, pane in zip(self.near_far(), UNIT_PANES):
            self._paint_side_heading(surface, self.regions[pane], side)

        x = self.banner_rect.x + (166 if not self.embedded else 0)
        y = self.footer_top + 14
        for label, color in (("ORG", ORG_COLOR), ("HP", HEALTH_COLOR)):
            pygame.draw.rect(surface, color, (x, y + 5, 12, 4))
            self.label(surface, label, (x + 17, y), c.UI_TEXT_LIGHT, "tiny")
            x += 48

    def draw_embedded(self, surface):
        """Paint the inspector beside the live Orders panel."""
        if not self.embedded:
            self.draw(surface)
            return

        ui_bars.draw_screen_panel(surface, self, self.get_panel_title())
        self.draw_body(surface)
        self.draw_elements(surface)
        self.draw_foreground(surface)

    def draw_foreground(self, surface):
        if self.battle is None:
            return
        pointer = pygame.mouse.get_pos()
        hovered = None
        for pane, rect in self.regions.items():
            self.draw_pane_scrollbar(
                surface, pane, rect.right - SCROLLBAR_W, rect.y, rect.height, width=SCROLLBAR_W)
            if rect.collidepoint(pointer):
                hovered = next((unit for row_rect, _image, unit in self.row_paint[pane]
                                if unit is not None and row_rect.collidepoint(pointer)), None)
        if hovered is not None:
            self._draw_unit_tooltip(surface, hovered, pointer)

    def _draw_unit_tooltip(self, surface, unit, pointer):
        row = self.combat_row_data[id(unit)]
        org = unit.get("org", c.MAX_ORG)
        health = unit.get("health", 0)
        maximum = unit.get("max_health") or c.DEFAULT_UNIT_HP
        lines = [
            row["name"],
            f"ORG {org:.1f}/{c.MAX_ORG:g}    HP {health:.1f}/{maximum:g}",
            f"ATK {row['attack']:.1f} ({unit.get('attack', 0):g} base)    "
            f"DEF {row['defense']:.1f} ({unit.get('defense', 0):g} base)",
        ]
        loss = self.losses.get(id(unit))
        if loss is None:
            lines.append("Reserve")
        else:
            lines.extend((
                "Next hour · current lineup",
                f"Incoming {loss['incoming']:.1f}    Blocked {loss['blocked']:.1f}",
                f"HP −{loss['health']:.1f}    ORG −{loss['org']:.1f}",
            ))
        font = fonts.get("tiny")
        tooltip.draw_text_tooltip(surface, [
            font.render(line, True, c.UI_TEXT_BRIGHT)
            for text in lines
            for line in wrap_text(text, font, min(350, surface.get_width() - 20))
        ], pointer)

    def additional_events(self, event):
        if self.battle is not None:
            self.route_pane_scroll(event)
