"""One province's battle: who attacks it, who defends it, and how it will go.

A land battle is fought for one province by every unit attacking it from the
provinces next door against the land units holding it (combat_rules.land_battle);
a sea battle by the enemies sharing a sea province. Each side's front line fights
and its reserve waits behind it, both picked by the combat rules. The panel
shows both rosters, the forecast, and an hour of damage previewed on copies
of the current front line.

This inspector opens beside the Orders roster, keeping unit commands reachable
mid-battle.
"""

from functools import lru_cache

import pygame

import data.constants as c
from data import queries
from data.queries import equipment
from map_logic.system32 import combat_forecast, combat_processor, combat_rules
from data.game_state import HOURS_PER_DAY
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.panels import dock, sidebar_info
from ui.panels.general_picker import draw_general_stats
from ui.bars import ui_bars
from ui.navigation.screen import Screen
from ui.background_styles import COMBAT_PANEL_STYLES
from ui.information import tooltip
from ui.widgets.scrolling import ScrollPanes
from ui.widgets.text_utils import fit_text, wrap_text
from ui.widgets.ui_elements import Button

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
TERRAIN_IMAGE_H = 54
BATTLE_HEADER_H = 106
ROSTER_HEADER_H = 42
PORTRAIT_SIZE = 54
COMMAND_FLAG_SIZE = (30, 20)
SCROLLBAR_W = 12
UNIT_ICON_SIZE = (24, 18)

ROW_COLOR = (37, 39, 41)
RESERVE_COLOR = (30, 32, 34)
SECTION_COLOR = (48, 51, 53)
LINE_COLOR = (92, 96, 98)
ORG_COLOR = (110, 192, 136)
HEALTH_COLOR = (227, 171, 87)
BAR_TRACK_COLOR = (18, 20, 21)
SIDE_COLORS = ((108, 156, 178), (175, 111, 83))
NEUTRAL_COLOR = (84, 87, 90)


@lru_cache(maxsize=16)
def _terrain_image(terrain, max_width):
    image = ui_bars.get_ui_image(f"{terrain}.png", directory=sidebar_info.TERRAINS_DIR)
    height = max(1, min(TERRAIN_IMAGE_H, image.get_height(),
                        max_width * image.get_height() // image.get_width()))
    width = max(1, image.get_width() * height // image.get_height())
    return pygame.transform.smoothscale(image, (width, height))


def _side_commanders(side, nation_data):
    """List assigned commanders by their army's frontline contribution."""
    commanders = []
    for nation in side.nations:
        units = [unit for unit in side.front if queries.get_unit_combat_owner(unit) == nation]
        for army, members in queries.group_units_by_army(units, nation_data):
            general_id = army.get("general_id") if army else None
            general = queries.active_general(nation, general_id, nation_data)
            if general:
                commanders.append((nation, general_id, general, army["name"], len(members)))
    return sorted(commanders, key=lambda entry: (-entry[4], entry[0], entry[2]["name"].casefold()))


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
            attack, target_copies, nation_data=nation_data, scale=1 / HOURS_PER_DAY,
            land=battle.width is not None)

    for key, unit in front.items():
        losses[key]["health"] = unit.get("health", 0) - copies[key].get("health", 0)
        losses[key]["org"] = queries.unit_org(unit) - queries.unit_org(copies[key])
    return losses


class BattlePanel(ScrollPanes, Screen):
    """Inspect one province's battle inside Orders."""

    ROW_HEIGHT = ROW_H
    PAD = 16

    def __init__(self, orders, rect):
        super().__init__()
        self.orders = orders
        self.province = orders.target_province
        self.map_screen = orders.map_screen
        self.player = self.map_screen.session.player_country
        self.panel_rect = pygame.Rect(rect)
        self.slide = dock.SlideMotion()
        self.slide.trigger(-self.panel_rect.width)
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
        attackers = set()
        if self.battle.width is not None:
            side = self.battle.sides[0]
            attackers = {id(unit) for unit in side.front + side.reserve}
        for unit in self.battle_units():
            row = sidebar_info.unit_roster_row(unit, self.province, nation_data, True, assault=id(unit) in attackers)
            combat_owner = queries.get_unit_combat_owner(unit)
            row["unit_icon"] = symbol_loader.get_symbol(
                unit["type"], zoom=1,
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

    def exit_screen(self):
        self.orders.close_battle_panel(self)

    # ------------------------------------------------------------------ #
    #                              LAYOUT                                #
    # ------------------------------------------------------------------ #

    def _layout(self):
        panel = self.panel_rect
        self.terrain_rect = pygame.Rect(
            panel.x + self.PAD, panel.y + 10, max(1, panel.width - 2 * self.PAD), TERRAIN_IMAGE_H)
        self.header_rect = pygame.Rect(
            self.terrain_rect.x, self.terrain_rect.bottom + 28, self.terrain_rect.width, BATTLE_HEADER_H)
        top = self.header_rect.bottom + ROSTER_HEADER_H
        self.footer_top = panel.bottom - 58
        width = max(1, (self.header_rect.width - COL_GAP) // 2)
        height = max(1, self.footer_top - 8 - top)
        self.regions = {
            pane: pygame.Rect(self.header_rect.x + index * (width + COL_GAP), top, width, height)
            for index, pane in enumerate(UNIT_PANES)
        }

    def refresh_ui(self):
        self.rebuild()
        self._layout()
        close = Button(self.panel_rect.right - self.PAD - 96, self.footer_top + 6,
                       "list_row", "grey", "Close", self.exit_screen,
                       font_preset="button_small", sound_kind="back")
        close.rect.width = 96
        self.elements = [close]
        self.row_paint = {}
        self.header_tooltips = []
        if self.battle is None:
            return

        nation_data = self.map_screen.world.nation_data
        self.outcome = combat_forecast.simulate_battle(self.battle, nation_data)
        self.losses = _hourly_losses(self.battle, nation_data)
        self._prepare_battle_header(nation_data)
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
        org = queries.unit_org(unit) / queries.unit_max_org(unit)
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

    def _prepare_battle_header(self, nation_data):
        header = self.header_rect
        wing_width = max(1, min(174, header.width * 28 // 100))
        self.command_cards = []
        for index, side in enumerate(self.near_far()):
            x = header.left if index == 0 else header.right - wing_width
            rect = pygame.Rect(x, header.y, wing_width, header.height)
            commanders = _side_commanders(side, nation_data)
            general = commanders[0] if commanders else None
            nation = (general[0] if general else
                      max(side.nations, key=lambda nation: sum(
                          queries.get_unit_combat_owner(unit) == nation for unit in side.front)))
            country = queries.get_country_display_name(nation, nation_data)
            role = self.side_label(side)
            allies = [queries.get_country_display_name(ally, nation_data)
                      for ally in side.nations if ally != nation]
            lines = [country]
            if general:
                lines.extend(f"{general['name']} · {army} · {count} front"
                             for _nation, _id, general, army, count in commanders[:4])
                if len(commanders) > 4:
                    lines.append(f"+{len(commanders) - 4} commanders")
            if allies:
                lines.append(", ".join(allies[:4]) + (f" +{len(allies) - 4}" if len(allies) > 4 else ""))
            self.header_tooltips.append((rect, lines))
            self.command_cards.append((rect, nation, country, role, general, len(allies)))

        center_width = max(1, header.width - 2 * wing_width - 2 * COL_GAP)
        self.center_rect = pygame.Rect(header.centerx - center_width // 2,
                                      header.y, center_width, header.height)
        bar_width = min(304, center_width)
        self.forecast_rect = pygame.Rect(header.centerx - bar_width // 2, header.y + 12, bar_width, 16)
        self.forecast_label = "No clear winner"
        self.forecast_share = None
        lines = ["Projection unresolved"]
        winner = self.outcome["winner_side"]
        if winner is not None:
            winning_side = self.battle.sides[winner]
            nation = self.outcome["winner_nation"] or winning_side.nations[0]
            name = queries.get_country_display_name(nation, nation_data)
            days = self.outcome["days"]
            self.forecast_label = f"{name} favored"
            if days:
                self.forecast_label += " · ~1 day" if days == 1 else f" · ~{days} days"
            remaining = max(0.0, min(1.0, self.outcome["winner_org_fraction"]))
            self.forecast_share = (1 + remaining if winning_side is self.near_far()[0]
                                   else 1 - remaining) / 2
            lines = [self.forecast_label, f"{remaining:.1%} of winner's starting ORG left"]
        self.header_tooltips.append((self.forecast_rect, lines))

        width = self.battle.width
        badge_w = 50 if width is not None else 86
        self.width_badge = pygame.Rect(header.centerx - badge_w // 2, header.y + 55, badge_w, 29)
        self.width_label = "Sea battle" if width is None else str(width)
        self.direction_label = ""
        if width is not None:
            directions = self.battle.directions
            self.direction_label = f"{directions} direction{'s' if directions != 1 else ''}"
            base = combat_rules.combat_width_for_terrain(self.province.get("terrain"))
            self.header_tooltips.append((self.width_badge.union(
                pygame.Rect(self.center_rect.x, self.width_badge.bottom, center_width, 18)),
                [f"Combat width {width} per side", f"{base} base + {width - base} from attack directions"]))
        else:
            self.header_tooltips.append((self.width_badge, ["All ships and convoys can engage"]))

    def _paint_battle_header(self, surface):
        terrain = self.province.get("terrain") or "Unknown"
        image = _terrain_image(terrain.replace(" ", "_").title(), self.terrain_rect.width)
        picture = image.get_rect(center=self.terrain_rect.center)
        surface.blit(image, picture)
        pygame.draw.rect(surface, LINE_COLOR, picture.inflate(2, 2), 1)
        terrain_label = terrain.replace("_", " ").title()
        header = self.header_rect
        self._center_text(surface, f"{terrain_label} · Province {self.province['id']}",
                          header.centerx, self.terrain_rect.bottom + 6, header.width, "small")

        for index, (rect, nation, country, role, general, allies) in enumerate(self.command_cards):
            self._paint_command_card(surface, rect, nation, country, role, general, allies, index)

        bar = self.forecast_rect
        pygame.draw.rect(surface, BAR_TRACK_COLOR, bar)
        fill = bar.inflate(-4, -4)
        pygame.draw.rect(surface, NEUTRAL_COLOR, fill)
        split = fill.centerx
        if self.forecast_share is not None:
            split = fill.left + round(fill.width * self.forecast_share)
            pygame.draw.rect(surface, SIDE_COLORS[0], (fill.left, fill.top, split - fill.left, fill.height))
            pygame.draw.rect(surface, SIDE_COLORS[1], (split, fill.top, fill.right - split, fill.height))
        pygame.draw.rect(surface, LINE_COLOR, bar, 1)
        divider = min(fill.right - 1, split)
        pygame.draw.line(surface, c.UI_TEXT_BRIGHT, (divider, fill.top), (divider, fill.bottom - 1))
        self._center_text(surface, self.forecast_label, header.centerx, bar.bottom + 5,
                          self.center_rect.width, "tiny")

        badge = self.width_badge
        pygame.draw.rect(surface, SECTION_COLOR, badge, border_radius=5)
        pygame.draw.rect(surface, LINE_COLOR, badge, 1, border_radius=5)
        self._center_text(surface, self.width_label, badge.centerx, badge.y + 5, badge.width - 6, "small")
        if self.direction_label:
            self._center_text(surface, self.direction_label, badge.centerx, badge.bottom + 4,
                              self.center_rect.width, "tiny")

    def _paint_command_card(self, surface, rect, nation, country, role, general, allies, index):
        pygame.draw.rect(surface, RESERVE_COLOR, rect)
        pygame.draw.rect(surface, LINE_COLOR, rect, 1)
        color = SIDE_COLORS[index]
        pygame.draw.line(surface, color, (rect.left + 1, rect.top + 1), (rect.right - 2, rect.top + 1), 2)
        portrait_rect = pygame.Rect(rect.left + 8, rect.y + 8, PORTRAIT_SIZE, PORTRAIT_SIZE)
        if index == 1:
            portrait_rect.right = rect.right - 8

        nation_data = self.map_screen.world.nation_data
        if general:
            name = general[2]["name"]
            portrait = queries.general_portrait(general[2], portrait_rect.size)
            pygame.draw.rect(surface, SECTION_COLOR, portrait_rect)
            if portrait:
                surface.blit(portrait, portrait_rect)
            else:
                initials = "".join(word[0] for word in name.split()[:2]).upper()
                label = fonts.get("heading2").render(initials, True, c.UI_TEXT_BRIGHT)
                surface.blit(label, label.get_rect(center=portrait_rect.center))
            draw_general_stats(surface, portrait_rect, general[2])
            pygame.draw.rect(surface, color, portrait_rect, 1)
            flag_w, flag_h = COMMAND_FLAG_SIZE
            flag_x = portrait_rect.right + 7 if index == 0 else portrait_rect.left - flag_w - 7
            flag_y = portrait_rect.y + 3
            role_label = f"{country} · {role}" if role else country
        else:
            name = country
            flag_w, flag_h = 48, 32
            flag_x = portrait_rect.centerx - flag_w // 2
            flag_y = portrait_rect.centery - flag_h // 2
            role_label = role

        flag_icons.draw_flag(surface, nation, nation_data, flag_x, flag_y, (flag_w, flag_h))
        if allies:
            self._center_text(surface, f"+{allies}", flag_x + flag_w // 2, flag_y + flag_h + 2, flag_w, "tiny")

        for text, y, preset, text_color in (
            (name, portrait_rect.bottom + 5, "small", c.UI_TEXT_BRIGHT),
            (role_label, portrait_rect.bottom + 24, "tiny", c.UI_TEXT_LIGHT),
        ):
            font = fonts.get(preset)
            label = font.render(fit_text(text, font, rect.width - 16), True, text_color)
            pos = (rect.left + 8, y) if index == 0 else (rect.right - 8 - label.get_width(), y)
            surface.blit(label, pos)

    @staticmethod
    def _center_text(surface, text, x, y, width, preset):
        font = fonts.get(preset)
        label = font.render(fit_text(text, font, width), True, c.UI_TEXT_BRIGHT)
        surface.blit(label, label.get_rect(midtop=(x, y)))

    @staticmethod
    def label(surface, text, pos, color=c.UI_TEXT_DIM, preset="small"):
        surface.blit(fonts.get(preset).render(text, True, color), pos)

    def _paint_side_heading(self, surface, rect, side):
        font = fonts.get("tiny")
        x = rect.x + ROW_INSET
        health = sum(self.losses[id(unit)]["health"] for unit in side.front)
        org = sum(self.losses[id(unit)]["org"] for unit in side.front)
        summary = f"Est. / h    HP −{health:.1f}    ORG −{org:.1f}"
        self.label(surface, fit_text(summary, font, rect.width - 2 * ROW_INSET),
                   (x, rect.y - 38), c.UI_TEXT_LIGHT, "tiny")

        header = pygame.Rect(rect.x, rect.y - 20, rect.width - SCROLLBAR_W - 3, 18)
        pygame.draw.rect(surface, SECTION_COLOR, header)
        count = str(len(side.front))
        if self.battle.width is not None:
            count += f" / {self.battle.width}"
        roster = f"Front {count}  ·  {len(side.reserve)} reserve"
        label = fit_text(roster, font, header.width - 2 * STAT_W - 2 * ROW_INSET)
        self.label(surface, label, (x, header.y + 2), preset="tiny")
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
            rect = self.terrain_rect
            self._center_text(surface, self.get_panel_title(), rect.centerx, rect.y, rect.width, "small")
            self._center_text(surface, message, rect.centerx, rect.y + 24, rect.width, "tiny")
            return

        self._paint_battle_header(surface)
        for side, pane in zip(self.near_far(), UNIT_PANES):
            self._paint_side_heading(surface, self.regions[pane], side)

        x = self.header_rect.x
        y = self.footer_top + 14
        for label, color in (("ORG", ORG_COLOR), ("HP", HEALTH_COLOR)):
            pygame.draw.rect(surface, color, (x, y + 5, 12, 4))
            self.label(surface, label, (x + 17, y), c.UI_TEXT_LIGHT, "tiny")
            x += 48

    def paint_panel(self, target):
        style = COMBAT_PANEL_STYLES["main"]
        ui_bars.draw_panel_frame(target, self.panel_rect, bg=style["color"], border=LINE_COLOR,
                                 border_width=2, gradient_strength=style["gradient_strength"])
        self.draw_body(target)
        self.draw_elements(target)
        self.draw_foreground(target)

    def draw(self, surface):
        """Paint the inspector beside the live Orders panel."""
        dock.draw_slid(surface, self.panel_rect, self.slide.offset_x(), self.paint_panel)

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
            return
        for rect, lines in self.header_tooltips:
            if rect.collidepoint(pointer):
                self._draw_tooltip(surface, lines, pointer)
                break

    def _draw_unit_tooltip(self, surface, unit, pointer):
        row = self.combat_row_data[id(unit)]
        org = queries.unit_org(unit)
        max_org = queries.unit_max_org(unit)
        health = unit.get("health", 0)
        maximum = unit.get("max_health") or c.DEFAULT_UNIT_HP
        lines = [
            row["name"],
            f"ORG {org:.1f}/{max_org:g}    HP {health:.1f}/{maximum:g}",
            f"ATK {row['attack']:.1f} ({unit.get('attack', 0):g} base)    "
            f"DEF {row['defense']:.1f} ({unit.get('defense', 0):g} base)",
        ]
        if requirements := unit.get("equipment_requirements"):
            counts = equipment.quantities(unit["equipment"])
            library = queries.get_unit_library(self.map_screen)
            manpower = library.get(queries.get_base_unit_type(unit), {}).get("cost_manpower", 0)
            if manpower:
                lines.append(f"MP {equipment.health_share(unit) * manpower:.0f}/{manpower}")
            lines.extend(f"{slot} {counts[slot]:.0f}/{needed}"
                         for slot, (_, needed) in requirements.items())
            if equipment.TRUCKS in requirements:
                lines.append(f"{row['speed'] * c.MOVEMENT_PIXELS_PER_SPEED:g} px/day")
        loss = self.losses.get(id(unit))
        if loss is None:
            lines.append("Reserve")
        else:
            lines.extend((
                "Next hour · current lineup",
                f"Incoming {loss['incoming']:.1f}    Blocked {loss['blocked']:.1f}",
                f"HP −{loss['health']:.1f}    ORG −{loss['org']:.1f}",
            ))
        self._draw_tooltip(surface, lines, pointer)

    @staticmethod
    def _draw_tooltip(surface, lines, pointer):
        font = fonts.get("tiny")
        tooltip.draw_text_tooltip(surface, [
            font.render(line, True, c.UI_TEXT_BRIGHT)
            for text in lines
            for line in wrap_text(text, font, min(350, surface.get_width() - 20))
        ], pointer)

    def additional_events(self, event):
        if self.battle is not None:
            self.route_pane_scroll(event)
