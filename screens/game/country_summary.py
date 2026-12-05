"""Read-only country summary cards for the Politics and Country panels."""

import pygame

import data.constants as c
from data import queries
from map_logic.diplomacy import guarantees, peace
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons
from ui.bars import ui_bars
from ui.background_styles import COUNTRY_SUMMARY_STYLES
from ui.panels import dock
from ui.widgets.text_utils import render_inline_text, wrap_text

CARD_GAP = 8
CARD_PADDING = 12
CARD_TITLE_HEIGHT = 32
LINE_GAP = 4
ECONOMY_ROW_HEIGHT = 23
ECONOMY_COLUMN_FRACTIONS = (0.6, 0.96)


class CountrySummary:
    def __init__(self, map_screen, country_id, width, *, include_diplomacy=True):
        self.map_screen = map_screen
        self.country_id = country_id
        self.card_width = width
        self.summary = queries.get_country_summary(map_screen, country_id)
        self.cards = [self._card("Military", self._military_lines())]
        economy_lines = [] if self.summary["economy"]["available"] else ["Income, stockpiles, and industry are private."]
        self.cards.append(self._card("Economy", economy_lines, economy=True))
        if include_diplomacy:
            self.cards.append(self._card("Diplomacy", self._diplomacy_lines(), inline=True))
        self.height = sum(card.get_height() for card in self.cards) + CARD_GAP * (len(self.cards) - 1)

    def draw(self, surface, x, y):
        clip = surface.get_clip()
        for card in self.cards:
            if card.get_rect(topleft=(x, y)).colliderect(clip):
                surface.blit(card, (x, y))
            y += card.get_height() + CARD_GAP

    def _country_parts(self, country_ids, notes=None):
        """Each country's flag and name, then its note in brackets when notes has one."""
        parts = []
        for country in country_ids:
            if parts:
                parts.append((", ", None))
            parts.append((queries.get_country_display_name(country, self.map_screen.world.nation_data),
                          flag_icons.flag_surface(country, self.map_screen.world.nation_data)))
            if notes and country in notes:
                parts.append((f" ({notes[country]})", None))
        return parts or [("None", None)]

    def _military_lines(self):
        military = self.summary["military"]
        scope = "Total" if military["complete"] else "Visible"
        multiplier = military["damage_multiplier"]
        return [
            f"Damage modifier: {multiplier - 1.0:+.2%} ({multiplier:.3g}x)",
            f"{scope} damage output: {military['raw_damage_output']:,.2f} "
            f"x {multiplier:.6g} = {military['damage_output']:,.2f}",
            f"{scope} units: {military['unit_count']:,}",
            f"Conscription bonus: +{military['conscription_damage_bonus']:.2%}",
        ]

    def _diplomacy_lines(self):
        diplomacy = self.summary["diplomacy"]
        lines = [
            [(f"Faction: {diplomacy['faction'] or 'None'}", None)],
            [("Faction leader: ", None)] + self._country_parts(
                [diplomacy['faction_leader']] if diplomacy['faction_leader'] else []),
            [("Faction members: ", None)] + self._country_parts(diplomacy['faction_members']),
            [("Overlord: ", None)] + self._country_parts([diplomacy['master']] if diplomacy['master'] else []),
            [(f"Puppets ({len(diplomacy['puppets'])}): ", None)] + self._country_parts(diplomacy['puppets']),
            [("At war with: ", None)] + self._country_parts(diplomacy['enemies']),
        ]
        world = self.map_screen.world
        nation_data = world.nation_data
        if diplomacy['enemies']:
            lost = peace.surrender_progress(world, self.country_id)
            lines.append([(f"Victory points lost: {lost:.0%} of {peace.CAPITULATE_AT:.0%} to capitulate", None)])
        # The rest only show when there is something to list.
        wargoals = nation_data.get(self.country_id, {}).get("wargoals", {})
        truces = queries.get_active_truces(self.country_id, nation_data)
        tm = getattr(world, "time_manager", None)
        days_per_turn = queries.get_days_per_turn(getattr(world, "scenario_settings", {}))
        truce_notes = {
            other: (f"until {tm.date_string_in_turns(turns, days_per_turn)}"
                    if tm is not None else f"{turns * days_per_turn} days")
            for other, turns in truces.items()
        }
        for label, countries, notes in (
                ("War goals against: ", list(wargoals),
                 {target: "justified" if days <= 0 else f"{days} days left" for target, days in wargoals.items()}),
                ("Truce with: ", list(truces), truce_notes),
                ("Guaranteeing: ", guarantees.guaranteed_targets(self.country_id, nation_data), None),
                ("Guaranteed by: ", guarantees.guarantors_of(self.country_id, nation_data), None),
                ("Grants passage to: ", queries.get_military_access_granted_by(self.country_id, nation_data), None),
                ("Has passage through: ", queries.get_military_access_granted_to(self.country_id, nation_data), None)):
            if countries:
                lines.append([(label, None)] + self._country_parts(countries, notes))
        return lines

    def _card(self, title, lines, economy=False, inline=False):
        font = fonts.get("small")
        width = self.card_width - 2 * CARD_PADDING
        if inline:
            rendered_lines = [line for parts in lines for line in render_inline_text(
                parts, font, width, c.UI_TEXT_BRIGHT, wrap=True)]
        else:
            rendered_lines = [font.render(line, True, c.UI_TEXT_BRIGHT) for text in lines
                              for line in wrap_text(text, font, width)]
        height = CARD_TITLE_HEIGHT + sum(line.get_height() + LINE_GAP for line in rendered_lines) + CARD_PADDING
        table_y = height
        economy_details = []
        economy_data = self.summary["economy"]
        if economy and economy_data["available"]:
            height += ECONOMY_ROW_HEIGHT * (len(economy_data["resources"]) + 1)
            details_y = height + CARD_PADDING
            industry = economy_data["industry"]
            details = [f"Conscription (manpower kept): {economy_data['conscription']:.0%}",
                       f"Civilian factories: {industry['civilian']} ({industry['consumer_goods']} on consumer goods)",
                       f"Military factories: {industry['military']} ({industry['assigned_military']} on production lines)"]
            economy_details = [font.render(line, True, c.UI_TEXT_BRIGHT) for text in details for line in wrap_text(text, font, width)]
            height = details_y + sum(line.get_height() + LINE_GAP for line in economy_details) + CARD_PADDING
        card = pygame.Surface((self.card_width, height), pygame.SRCALPHA)
        style = COUNTRY_SUMMARY_STYLES["card"]
        ui_bars.draw_modal_box(card, card.get_rect(), bg_color=style["color"],
                               border_color=(75, 90, 115), border_width=1,
                               gradient_strength=style["gradient_strength"])
        card.blit(fonts.get("normal").render(title, True, c.UI_ACCENT_BLUE),
                  (CARD_PADDING, CARD_PADDING // 2))
        y = CARD_TITLE_HEIGHT
        for line in rendered_lines:
            card.blit(line, (CARD_PADDING, y))
            y += line.get_height() + LINE_GAP
        if economy:
            self._draw_economy_table(card, table_y)
            for line in economy_details:
                card.blit(line, (CARD_PADDING, details_y))
                details_y += line.get_height() + LINE_GAP
        return card

    def _draw_economy_table(self, card, top):
        if not self.summary["economy"]["available"]:
            return
        font = fonts.get("small")
        right_edges = [int(self.card_width * fraction) for fraction in ECONOMY_COLUMN_FRACTIONS]
        card.blit(font.render("Resource", True, c.UI_TEXT_MUTED), (CARD_PADDING, top))
        for title, right in zip(("Stock", "Per Day"), right_edges):
            rendered = font.render(title, True, c.UI_TEXT_MUTED)
            card.blit(rendered, rendered.get_rect(topright=(right, top)))
        for index, row in enumerate(self.summary["economy"]["resources"], 1):
            y = top + index * ECONOMY_ROW_HEIGHT
            card.blit(font.render(row["resource"].title(), True, c.UI_TEXT_BRIGHT), (CARD_PADDING, y))
            for key, right in zip(("stockpile", "income"), right_edges):
                text = f"{row[key]:+,.1f}" if key == "income" else f"{row[key]:,.1f}"
                rendered = font.render(text, True, c.UI_TEXT_BRIGHT)
                card.blit(rendered, rendered.get_rect(topright=(right, y)))


def prepare_foreign_summary(map_screen, country_id):
    session = map_screen.session
    if session.world_busy or session.day_running:
        return
    world = map_screen.world
    key = (session.player_country, country_id, map_screen._presentation_cache_revision,
           world.diplomacy_revision, world.runtime_rules.revision)
    cache = map_screen._foreign_summary
    if cache is None or cache[0] != key:
        width = dock.INNER_WIDTH - 20
        map_screen._foreign_summary = key, CountrySummary(map_screen, country_id, width, include_diplomacy=False)


def foreign_summary(map_screen, country_id):
    cache = map_screen._foreign_summary
    if cache is not None and cache[0][:2] == (map_screen.session.player_country, country_id):
        return cache[1]
