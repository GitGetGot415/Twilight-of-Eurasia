"""Read-only Military and Economy cards, in the Politics panel and the Diplomacy panel's Details tab."""

import pygame

import data.constants as c
from data import queries
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars
from ui.background_styles import COUNTRY_SUMMARY_STYLES
from ui.widgets.text_utils import wrap_text

CARD_GAP = 8
CARD_PADDING = 12
CARD_TITLE_HEIGHT = 32
LINE_GAP = 4
ECONOMY_ROW_HEIGHT = 23
ECONOMY_COLUMN_FRACTIONS = (0.6, 0.96)


class CountrySummary:
    def __init__(self, map_screen, country_id, width, *, titled=True):
        """titled: each card names itself; the Politics panel puts its own header above it instead."""
        self.map_screen = map_screen
        self.country_id = country_id
        self.card_width = width
        self.titled = titled
        self.summary = queries.get_country_summary(map_screen, country_id)
        self.cards = [self._card("Military", self._military_lines())]
        economy_lines = [] if self.summary["economy"]["available"] else ["Income, stockpiles, and industry are private."]
        self.cards.append(self._card("Economy", economy_lines, economy=True))
        self.height = sum(card.get_height() for card in self.cards) + CARD_GAP * (len(self.cards) - 1)

    def draw(self, surface, x, y):
        clip = surface.get_clip()
        for card in self.cards:
            if card.get_rect(topleft=(x, y)).colliderect(clip):
                surface.blit(card, (x, y))
            y += card.get_height() + CARD_GAP

    def _military_lines(self):
        military = self.summary["military"]
        scope = "Total" if military["complete"] else "Visible"
        return [
            f"{scope} damage output: {military['damage_output']:,.2f}",
            f"{scope} units: {military['unit_count']:,}",
        ]

    def _card(self, title, lines, economy=False):
        font = fonts.get("small")
        width = self.card_width - 2 * CARD_PADDING
        rendered_lines = [font.render(line, True, c.UI_TEXT_BRIGHT) for text in lines
                          for line in wrap_text(text, font, width)]
        title_height = CARD_TITLE_HEIGHT if self.titled else CARD_PADDING
        height = title_height + sum(line.get_height() + LINE_GAP for line in rendered_lines) + CARD_PADDING
        table_y = height
        economy_details = []
        economy_data = self.summary["economy"]
        if economy and economy_data["available"]:
            height += ECONOMY_ROW_HEIGHT * (len(economy_data["resources"]) + 1)
            details_y = height + CARD_PADDING
            industry = economy_data["industry"]
            details = [f"Civilian factories: {industry['civilian']}",
                       f"Military factories: {industry['military']} ({industry['assigned_military']} on production lines)",
                       f"Dockyards: {industry['dockyards']} ({industry['assigned_dockyards']} on production lines)"]
            economy_details = [font.render(line, True, c.UI_TEXT_BRIGHT) for text in details for line in wrap_text(text, font, width)]
            height = details_y + sum(line.get_height() + LINE_GAP for line in economy_details) + CARD_PADDING
        card = pygame.Surface((self.card_width, height), pygame.SRCALPHA)
        style = COUNTRY_SUMMARY_STYLES["card"]
        ui_bars.draw_modal_box(card, card.get_rect(), bg_color=style["color"],
                               border_color=(75, 90, 115), border_width=1,
                               gradient_strength=style["gradient_strength"])
        if self.titled:
            card.blit(fonts.get("normal").render(title, True, c.UI_ACCENT_BLUE),
                      (CARD_PADDING, CARD_PADDING // 2))
        y = title_height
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
        for title, right in zip(("Stock", "/d"), right_edges):
            rendered = font.render(title, True, c.UI_TEXT_MUTED)
            card.blit(rendered, rendered.get_rect(topright=(right, top)))
        for index, row in enumerate(self.summary["economy"]["resources"], 1):
            y = top + index * ECONOMY_ROW_HEIGHT
            card.blit(font.render(row["resource"].title(), True, c.UI_TEXT_BRIGHT), (CARD_PADDING, y))
            for key, right in zip(("stockpile", "income"), right_edges):
                text = f"{row[key]:+,.1f}" if key == "income" else f"{row[key]:,.1f}"
                rendered = font.render(text, True, c.UI_TEXT_BRIGHT)
                card.blit(rendered, rendered.get_rect(topright=(right, y)))

