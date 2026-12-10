"""Docked panel for viewing and activating national decisions."""

import pygame

import data.constants as c
from data import queries
from map_logic import decisions, modifiers, scenario_options
from ui.bars import resource_hud
from ui.widgets import scrolling
from ui.information import tooltip
from ui.navigation.screen import DockedPanelScreen
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.text_utils import fit_text, wrap_text
from ui.widgets.ui_elements import Button

PANEL_WIDTH = 440
PAD = DockedPanelScreen.PAD
PP_BAR_HEIGHT = 32
PP_BAR_RECT = pygame.Rect(PAD, DockedPanelScreen.CONTENT_TOP, PANEL_WIDTH - 2 * PAD, PP_BAR_HEIGHT)
LIST_TOP = PP_BAR_RECT.bottom + 8
SCROLLBAR_WIDTH = 10
LIST_RECT = pygame.Rect(PAD, LIST_TOP, PANEL_WIDTH - 2 * PAD - SCROLLBAR_WIDTH - 4,
                        c.SCREEN_HEIGHT - PAD - LIST_TOP)
LIST_SCROLL_RECT = pygame.Rect(LIST_RECT.x, LIST_RECT.y, LIST_RECT.width + 4 + SCROLLBAR_WIDTH, LIST_RECT.height)

CATEGORY_HEIGHT = 30
DECISION_HEIGHT = 40
ROW_GAP = 6
# Each group of categories (decisions.category_group) folds under its own header; what it holds is indented.
GROUP_NAMES = {0: "Soviet", 2: "General"}  # Group 1 takes the country's name.
GROUP_INDENT = 12
# Shared bars (group 0, such as Union Cohesion) stand out: red headers, and opening the category
# shows the meter panel above its decisions.
GROUP_COLORS = {0: "dark_red"}
CATEGORY_COLORS = {0: "header_red"}
OPEN_MARKER, CLOSED_MARKER = "▾", "▸"
METER_PANEL_PAD = 8
METER_PANEL_GAP = 6
METER_PANEL_BAR = 14
METER_PANEL_LINE = 18
METER_PANEL_GRAPH = 44
METER_PANEL_CHANGES = 5  # The newest changes listed under the starting daily change.
METER_PANEL_BG = (40, 24, 24)
METER_PANEL_BORDER = (150, 35, 35)
METER_LOW_COLOR = (200, 50, 50)  # The bar fades to this from METER_FILL_COLOR as it empties.


def _meter_number(value):
    """A meter value with up to 2 decimals: 55, 54.9, 54.95."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text
ACTION_SIZE = (34, 28)
ICON_SIZE = 18
COST_GAP = 6
METER_BAR_SIZE = (50, 10)
METER_GAP = 8
METER_FILL_COLOR = (200, 160, 70)
ACTIVE_ROW_COLOR = (30, 52, 72)
COOLDOWN_ROW_COLOR = (38, 38, 42)
AVAILABLE_ROW_COLOR = (32, 46, 36)
LOCKED_ROW_COLOR = (36, 36, 40)


class DecisionsScreen(DockedPanelScreen):
    STATE = "DECISIONS"
    MENU_BUTTON = "btn_gp_decisions"
    PANEL_TITLE = "Decisions"
    PANEL_WIDTH = PANEL_WIDTH

    def __init__(self):
        super().__init__()
        self.collapsed = set()
        self.collapsed_groups = set()
        self.panel_elements = []
        self.drawn_rows = []
        self.drawn_headers = []
        self.drawn_panels = []

    @property
    def country_id(self):
        return self.map_screen.session.player_country

    def can_edit(self):
        return self.country_id != "Spectator" and self.country_id in self.map_screen.world.nation_data

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.scroll.cancel()
        self.scroll.value = 0
        self.scroll.track = self.scroll.handle = None
        self.scroll.content_rect = LIST_RECT
        self.panel_elements = [self.make_close_button()]
        self.refresh_ui()

    def refresh_ui(self):
        self.elements = self.panel_elements.copy()
        self.drawn_rows = []
        self.drawn_headers = []
        self.drawn_panels = []
        if not self.map_screen or self.country_id not in self.map_screen.world.nation_data:
            self.scroll.limit = 0
            return

        world = self.map_screen.world
        sections = decisions.visible_sections(world, self.country_id)
        shared = decisions.default_catalog(world).get("categories", {})
        groups = []  # [(group, [(cat_id, cat, rows), ...])], in the order visible_sections gives
        for section in sections:
            group = decisions.category_group(shared, section[0], section[1])
            if not groups or groups[-1][0] != group:
                groups.append((group, []))
            groups[-1][1].append(section)
        entries = []
        y_offset = 0
        for group, group_sections in groups:
            group_open = group not in self.collapsed_groups
            entries.append(("group", y_offset, CATEGORY_HEIGHT, group, len(group_sections), group_open))
            y_offset += CATEGORY_HEIGHT + ROW_GAP
            if not group_open:
                continue
            for cat_id, cat, rows in group_sections:
                expanded = cat_id not in self.collapsed
                panel = group == 0 and cat.get("meter")
                entries.append(("category", y_offset, CATEGORY_HEIGHT, cat_id, cat, len(rows), expanded, group))
                y_offset += CATEGORY_HEIGHT + ROW_GAP
                if expanded and panel:
                    height = self._meter_panel_height(cat["meter"])
                    entries.append(("panel", y_offset, height, cat["meter"]))
                    y_offset += height + ROW_GAP
                if expanded:
                    for dec_id, dec, status, reason in rows:
                        entries.append(("decision", y_offset, DECISION_HEIGHT, dec_id, dec, status, reason))
                        y_offset += DECISION_HEIGHT + ROW_GAP

        total_height = max(0, y_offset - ROW_GAP)
        self.scroll.limit = min(0, LIST_RECT.height - total_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

        editable = self.can_edit()
        mail_icon = ui_elements.UI_ICONS.get("decisions")
        if mail_icon is not None:
            scale = 20 / max(mail_icon.get_size())
            if scale < 1:
                mail_icon = pygame.transform.scale_by(mail_icon, scale)

        for entry in entries:
            kind, rel_y, height = entry[:3]
            y = LIST_RECT.top + self.scroll.value + rel_y
            if y + height < LIST_RECT.top or y > LIST_RECT.bottom:
                continue
            if kind == "group":
                _, _, _, group, count, group_open = entry
                name = GROUP_NAMES.get(group) or world.nation_data[self.country_id].get("name") or self.country_id
                label = fit_text(f"{OPEN_MARKER if group_open else CLOSED_MARKER}  {name} ({count})",
                                 fonts.get("small"), LIST_RECT.width - 16)
                btn = Button(LIST_RECT.x, y, (LIST_RECT.width, height), GROUP_COLORS.get(group, "light_blue"), label,
                             lambda g=group: self.toggle_group(g), font_preset="small")
                btn.text_align = "left"
                self.add_list_row(btn)
                continue
            x, width = LIST_RECT.x + GROUP_INDENT, LIST_RECT.width - GROUP_INDENT
            if kind == "panel":
                self.drawn_panels.append((pygame.Rect(x, y, width, height), entry[3]))
                continue
            if kind == "category":
                _, _, _, cat_id, cat, count, expanded, group = entry
                panel = group == 0 and cat.get("meter")
                marker = OPEN_MARKER if expanded else CLOSED_MARKER
                # The marker shows wherever opening the header shows something.
                text = f"{marker}  {cat['name']}" if count or panel else f"   {cat['name']}"
                if count:
                    text += f" ({count})"
                # An open meter panel shows the header's small bar at full size.
                small_bar = cat.get("meter") and not (panel and expanded)
                label_width = width - 16
                if small_bar:
                    label_width -= self._meter_text(fonts.get("small"), cat["meter"]).get_width() + METER_BAR_SIZE[0] + 2 * METER_GAP
                label = fit_text(text, fonts.get("small"), label_width)
                self.drawn_headers.append((pygame.Rect(x, y, width, height), cat, small_bar))
                btn = Button(x, y, (width, height), CATEGORY_COLORS.get(group, "grey"), label,
                             lambda cid=cat_id: self.toggle_category(cid), font_preset="small")
                btn.text_align = "left"
                self.add_list_row(btn)
                continue

            _, _, _, dec_id, dec, status, reason = entry
            row_rect = pygame.Rect(x, y, width, height)
            self.drawn_rows.append((row_rect, dec_id, dec, status, reason))
            if status in ("available", "locked"):
                btn = Button(
                    row_rect.right - 6 - ACTION_SIZE[0],
                    y + (height - ACTION_SIZE[1]) // 2,
                    ACTION_SIZE,
                    "green" if status == "available" else "grey",
                    "",
                    lambda did=dec_id: self.activate_decision(did),
                    image=mail_icon,
                    show_text=False,
                )
                btn.disabled = not (editable and status == "available")
                self.add_list_row(btn)

    def toggle_group(self, group):
        if group in self.collapsed_groups:
            self.collapsed_groups.remove(group)
        else:
            self.collapsed_groups.add(group)
        self.refresh_ui()

    def toggle_category(self, cat_id):
        if cat_id in self.collapsed:
            self.collapsed.remove(cat_id)
        else:
            self.collapsed.add(cat_id)
        self.refresh_ui()

    def activate_decision(self, dec_id):
        session = self.map_screen.session
        if session.world_busy or session.is_saving or not self.can_edit():
            return
        try:
            decisions.take_decision(self.map_screen, self.country_id, dec_id)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return
        self.map_screen.invalidate_map_presentation_cache()
        self.refresh_menu_row()
        self.refresh_ui()

    def handle_events(self, events):
        self.handle_list_events(events, LIST_SCROLL_RECT, DECISION_HEIGHT + ROW_GAP, super().handle_events)

    def refresh_live_contents(self):
        self.refresh_ui()

    def _draw_pp_bar(self, surface):
        pygame.draw.rect(surface, c.HUD_PANEL_BG, PP_BAR_RECT)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, PP_BAR_RECT, 1)
        if self.country_id not in self.map_screen.world.nation_data:
            label = fonts.get("small").render("Select a country", True, c.UI_TEXT_MUTED)
            surface.blit(label, label.get_rect(midleft=(PP_BAR_RECT.x + 8, PP_BAR_RECT.centery)))
            return
        country = self.map_screen.world.nation_data[self.country_id]
        pp = country.get("political_power", 0.0)
        income = queries.get_political_power_income(country)
        icon = symbol_loader.get_symbol("Political Power", 1, fit_size=(ICON_SIZE, ICON_SIZE))
        x = PP_BAR_RECT.x + 8
        if icon is not None:
            surface.blit(icon, icon.get_rect(midleft=(x, PP_BAR_RECT.centery)))
            x += ICON_SIZE + 6
        pp_line = tooltip.render_segments(
            fonts.get("normal"),
            (
                (f"{int(pp)}  (", c.COLOR_RESOURCE_POLITICAL_POWER),
                (f"{income['total']:+g}/d", resource_hud.pp_gain_color(income["total"])),
                (")", c.COLOR_RESOURCE_POLITICAL_POWER),
            ),
        )
        surface.blit(pp_line, pp_line.get_rect(midleft=(x, PP_BAR_RECT.centery)))

    def additional_draw(self, surface):
        if not self.map_screen:
            return
        self._draw_pp_bar(surface)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, LIST_RECT)

        font = fonts.get("small")
        pp_icon = symbol_loader.get_symbol("Political Power", 1, fit_size=(14, 14))
        clock_icon = symbol_loader.get_symbol("Clock", 1, fit_size=(14, 14))
        progress = decisions.progress_for(self.map_screen.world, self.country_id)

        with scrolling.clip_scroll_region(surface, LIST_RECT):
            if not self.drawn_rows and not any(isinstance(el, Button) and el.rect.top >= LIST_RECT.top for el in self.elements):
                empty = font.render("No decisions available", True, c.UI_TEXT_MUTED)
                surface.blit(empty, (LIST_RECT.x + 8, LIST_RECT.y + 8))

            for row_rect, dec_id, dec, status, _reason in self.drawn_rows:
                fill = {
                    "available": AVAILABLE_ROW_COLOR,
                    "active": ACTIVE_ROW_COLOR,
                    "cooldown": COOLDOWN_ROW_COLOR,
                }.get(status, LOCKED_ROW_COLOR)
                pygame.draw.rect(surface, fill, row_rect)
                pygame.draw.rect(surface, c.HUD_PANEL_BORDER, row_rect, 1)

                right_edge = row_rect.right - 8
                if status in ("available", "locked"):
                    right_edge = row_rect.right - 6 - ACTION_SIZE[0] - COST_GAP
                    cost_str = str(dec.get("cost", 0))
                    cost_color = c.COLOR_RESOURCE_POLITICAL_POWER if status == "available" else c.UI_TEXT_MUTED
                    cost_surf = font.render(cost_str, True, cost_color)
                    cost_rect = cost_surf.get_rect(midright=(right_edge, row_rect.centery))
                    surface.blit(cost_surf, cost_rect)
                    right_edge = cost_rect.left - 4
                    if pp_icon is not None:
                        icon_rect = pp_icon.get_rect(midright=(right_edge, row_rect.centery))
                        surface.blit(pp_icon, icon_rect)
                        right_edge = icon_rect.left - 6
                elif status in ("active", "cooldown"):
                    days = progress.get("active" if status == "active" else "cooldowns", {}).get(dec_id, 0)
                    timer_color = c.COLOR_GOLD_HIGHLIGHT if status == "active" else c.UI_TEXT_MUTED
                    timer_surf = font.render(f"{days}d", True, timer_color)
                    timer_rect = timer_surf.get_rect(midright=(right_edge, row_rect.centery))
                    surface.blit(timer_surf, timer_rect)
                    right_edge = timer_rect.left - 4
                    if clock_icon is not None:
                        icon_rect = clock_icon.get_rect(midright=(right_edge, row_rect.centery))
                        surface.blit(clock_icon, icon_rect)
                        right_edge = icon_rect.left - 6
                elif status == "completed":
                    done_surf = font.render("Done", True, c.UI_TEXT_MUTED)
                    done_rect = done_surf.get_rect(midright=(right_edge, row_rect.centery))
                    surface.blit(done_surf, done_rect)
                    right_edge = done_rect.left - 6

                name_width = max(40, right_edge - (row_rect.x + 8))
                name_color = c.UI_TEXT_BRIGHT if status in ("available", "active") else c.UI_TEXT_MUTED
                name_surf = font.render(fit_text(dec["name"], font, name_width), True, name_color)
                surface.blit(name_surf, name_surf.get_rect(midleft=(row_rect.x + 8, row_rect.centery)))

            for panel_rect, meter in self.drawn_panels:
                self._draw_meter_panel(surface, font, panel_rect, meter)

        self.draw_list_scrollbar(surface, LIST_RECT.right + 4, LIST_RECT.top, LIST_RECT.height, SCROLLBAR_WIDTH)

    def draw_elements(self, surface):
        super().draw_elements(surface)
        if not self.map_screen:
            return
        font = fonts.get("small")
        with scrolling.clip_scroll_region(surface, LIST_RECT):
            for header_rect, cat, small_bar in self.drawn_headers:
                if small_bar:
                    self._draw_meter(surface, font, header_rect, cat["meter"])

    def _meter_text(self, font, meter):
        """`value / max +n/d` for a category meter."""
        value, maximum, daily = decisions.meter_reading(self.map_screen.world, meter)
        segments = [(f"{_meter_number(value)} / {maximum}", c.UI_TEXT_BRIGHT)]
        if daily:
            segments.append((f" {daily:+g}/d", resource_hud.pp_gain_color(daily)))
        return tooltip.render_segments(font, segments)

    def _draw_meter(self, surface, font, header_rect, meter):
        """The bar and its numbers on the right of a category header."""
        value, maximum, _daily = decisions.meter_reading(self.map_screen.world, meter)
        text = self._meter_text(font, meter)
        text_rect = text.get_rect(midright=(header_rect.right - METER_GAP, header_rect.centery))
        surface.blit(text, text_rect)
        bar = pygame.Rect(0, 0, *METER_BAR_SIZE)
        bar.midright = (text_rect.left - METER_GAP, header_rect.centery)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, bar)
        filled = bar.copy()
        filled.width = round(bar.width * value / maximum)
        if filled.width:
            pygame.draw.rect(surface, METER_FILL_COLOR, filled)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, bar, 1)

    def _meter_panel_height(self, meter):
        height = 2 * METER_PANEL_PAD + METER_PANEL_BAR + METER_PANEL_GAP + METER_PANEL_GRAPH
        if meter.get("daily"):
            height += METER_PANEL_LINE + METER_PANEL_GAP
        breakdown = decisions.meter_breakdown(self.map_screen.world, meter)
        if breakdown is not None:
            height += METER_PANEL_GAP + METER_PANEL_LINE * (1 + min(METER_PANEL_CHANGES, len(breakdown[1])))
        return height

    def _date_label(self, date):
        """`1 Jan 1991` for a drift log date ("1991-01-01")."""
        year, month, day = (int(part) for part in date.split("-"))
        return f"{day} {self.map_screen.world.time_manager.months[month - 1][:3]} {year}"

    def _draw_meter_panel(self, surface, font, rect, meter):
        """The open shared bar: a full bar, its daily change and when it reaches 0, a line of
        its value on each past day, and what set its daily change."""
        world = self.map_screen.world
        value, maximum, daily = decisions.meter_reading(world, meter)
        pygame.draw.rect(surface, METER_PANEL_BG, rect)
        pygame.draw.rect(surface, METER_PANEL_BORDER, rect, 1)
        x, y = rect.x + METER_PANEL_PAD, rect.y + METER_PANEL_PAD
        width = rect.width - 2 * METER_PANEL_PAD
        share = value / maximum
        fill_color = tuple(round(low + (high - low) * share) for low, high in zip(METER_LOW_COLOR, METER_FILL_COLOR))

        numbers = font.render(f"{_meter_number(value)} / {maximum}", True, c.UI_TEXT_BRIGHT)
        surface.blit(numbers, numbers.get_rect(midright=(x + width, y + METER_PANEL_BAR // 2)))
        bar = pygame.Rect(x, y, width - numbers.get_width() - METER_GAP, METER_PANEL_BAR)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, bar)
        filled = bar.copy()
        filled.width = round(bar.width * share)
        if filled.width:
            pygame.draw.rect(surface, fill_color, filled)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, bar, 1)
        y += METER_PANEL_BAR + METER_PANEL_GAP

        if meter.get("daily"):
            change = font.render(f"{daily:+g}/d", True, resource_hud.pp_gain_color(daily))
            surface.blit(change, change.get_rect(midleft=(x, y + METER_PANEL_LINE // 2)))
            projection = decisions.meter_projection(world, meter)
            text = ("—" if projection is None
                    else f"≈ {projection[0]} d  ({projection[1]})")
            ending = font.render(text, True, c.UI_TEXT_LIGHT)
            surface.blit(ending, ending.get_rect(midright=(x + width, y + METER_PANEL_LINE // 2)))
            y += METER_PANEL_LINE + METER_PANEL_GAP

        graph = pygame.Rect(x, y, width, METER_PANEL_GRAPH)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, graph)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, graph, 1)
        values = decisions.meter_history(world, meter)
        # The history already ends on today's value; the current value adds a point only when
        # something changed it since, such as a decision taken today.
        if not values or values[-1] != value:
            values.append(value)
        if len(values) >= 2:
            # The lowest value so far sits at the bottom and the highest at the top; a flat line runs through the middle.
            low, high = min(values), max(values)
            step = (graph.width - 4) / (len(values) - 1)
            points = [(graph.x + 2 + i * step,
                       graph.bottom - 2 - (graph.height - 4) * ((v - low) / (high - low) if high > low else 0.5))
                      for i, v in enumerate(values)]
            pygame.draw.lines(surface, fill_color, False, points, 2)
        y += METER_PANEL_GRAPH

        breakdown = decisions.meter_breakdown(world, meter)
        if breakdown is None:
            return
        start, changes = breakdown
        y += METER_PANEL_GAP
        lines = [(start, "start")]
        for entry in changes[-METER_PANEL_CHANGES:]:
            lines.append((entry["change"], entry.get("source") or self._date_label(entry["date"])))
        for amount, label in lines:
            amount_surf = font.render(f"{amount:+g}", True, resource_hud.pp_gain_color(amount))
            surface.blit(amount_surf, amount_surf.get_rect(midleft=(x, y + METER_PANEL_LINE // 2)))
            label_surf = font.render(fit_text(label, font, width - 48), True, c.UI_TEXT_MUTED)
            surface.blit(label_surf, label_surf.get_rect(midleft=(x + 48, y + METER_PANEL_LINE // 2)))
            y += METER_PANEL_LINE

    def _decision_tooltip_lines(self, dec, status, reason):
        world = self.map_screen.world
        lines = [(dec["name"], c.UI_TEXT_BRIGHT)]
        if dec.get("description"):
            for wrapped in wrap_text(dec["description"], fonts.get("small"), 320):
                lines.append((wrapped, c.UI_TEXT_LIGHT))
        if dec.get("days", 0) > 0:
            lines.append((f"Duration: {dec['days']}d", c.UI_TEXT_MUTED))
        if dec.get("cooldown_days", 0) > 0:
            lines.append((f"Cooldown: {dec['cooldown_days']}d", c.UI_TEXT_MUTED))
        for stat, value in dec.get("modifier", {}).items():
            color = resource_hud.pp_gain_color(value) if stat == "pp_gain" else c.COLOR_SUCCESS_GREEN
            lines.append((modifiers.format_stat_change(stat, value), color))
        for field in ("start_effects", "effects"):
            for entry in dec.get(field, ()):
                color = (resource_hud.pp_gain_color(entry["pp_change"])
                         if entry.get("kind") == "grant_political_power" else c.COLOR_SUCCESS_GREEN)
                lines.append((scenario_options.describe(world, entry, scenario_options.REWARDS), color))
        if reason and status != "available":
            lines.append((reason, (255, 130, 130) if status == "locked" else c.UI_TEXT_MUTED))
        return lines

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        font = fonts.get("small")
        if PP_BAR_RECT.collidepoint(pos) and self.country_id in self.map_screen.world.nation_data:
            tooltip.draw_text_tooltip(surface, resource_hud.political_power_tooltip_lines(self.map_screen, font), pos)
            return
        if not LIST_RECT.collidepoint(pos):
            return
        for row_rect, _dec_id, dec, status, reason in self.drawn_rows:
            if row_rect.collidepoint(pos):
                raw = self._decision_tooltip_lines(dec, status, reason)
                tooltip.draw_text_tooltip(surface, [font.render(text, True, color) for text, color in raw], pos)
                return
        for header_rect, cat, _small_bar in self.drawn_headers:
            if header_rect.collidepoint(pos) and cat.get("description"):
                raw = [(cat["name"], c.UI_TEXT_BRIGHT)]
                raw += [(line, c.UI_TEXT_LIGHT) for line in wrap_text(cat["description"], font, 320)]
                tooltip.draw_text_tooltip(surface, [font.render(text, True, color) for text, color in raw], pos)
                return
