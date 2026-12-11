"""Docked panel for viewing and activating national decisions."""

import math

import pygame

import data.constants as c
from data import queries
from data.game_state import DAYS_PER_MONTH, DAYS_PER_YEAR
from map_logic import decisions, modifiers, scenario_options
from ui.bars import resource_hud
from ui.widgets import scrolling
from ui.information import tooltip
from ui.navigation.screen import DockedPanelScreen
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.text_utils import wrap_text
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
# Country and general categories fold under group headers. Shared meters have their own top-level headers.
GROUP_NAMES = {2: "General"}  # Group 1 takes the country's name.
GROUP_INDENT = 12
# The political power and clock icons beside a decision's cost or timer.
SIDE_ICON = 14
# Shared bars (group 0, such as Union Cohesion) stand out: red headers, and opening the category
# shows the meter panel above its decisions.
CATEGORY_COLORS = {0: "header_red"}
OPEN_MARKER, CLOSED_MARKER = "▾", "▸"
METER_PANEL_PAD = 8
METER_PANEL_GAP = 6
METER_PANEL_TITLE = 34  # The value as a large number above the graph.
METER_PANEL_LINE = 18
METER_PANEL_GRAPH = 200
METER_PANEL_Y_AXIS = 44  # Room left of the graph for its value labels.
METER_PANEL_X_AXIS = 20  # Room under the graph for its date labels.
METER_PANEL_Y_TICKS = 5
METER_PANEL_DAYS = decisions.METER_HISTORY_DAYS  # The days the graph spans.
METER_PANEL_GRID_DAYS = 5  # Gridlines on the 5th, 10th, ... of each month,
METER_PANEL_LABEL_DAYS = 10  # dated on the 10th, 20th and 30th.
METER_PANEL_GRID = (95, 55, 55)
METER_PANEL_CHANGES = 5  # The newest changes listed under the starting daily change.
METER_PANEL_BG = (40, 24, 24)
METER_PANEL_BORDER = (150, 35, 35)
METER_LOW_COLOR = (200, 50, 50)  # The value and its line fade to this from METER_FILL_COLOR as it empties.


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


def _wrapped_height(lines, font, least):
    """A row's height for its wrapped lines: at least `least`."""
    return max(least, len(lines) * font.get_height() + 10)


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
        # Every header and decision name wraps, and its row grows to fit it.
        font = fonts.get("small")
        progress = decisions.progress_for(world, self.country_id)
        width = LIST_RECT.width - GROUP_INDENT
        entries = []
        y_offset = 0
        for group, group_sections in groups:
            if group != 0:
                group_open = group not in self.collapsed_groups
                name = GROUP_NAMES.get(group) or world.nation_data[self.country_id].get("name") or self.country_id
                label = wrap_text(f"{OPEN_MARKER if group_open else CLOSED_MARKER}  {name} ({len(group_sections)})",
                                  font, LIST_RECT.width - 16)
                height = _wrapped_height(label, font, CATEGORY_HEIGHT)
                entries.append(("group", y_offset, height, group, "\n".join(label)))
                y_offset += height + ROW_GAP
                if not group_open:
                    continue
            header_width = LIST_RECT.width if group == 0 else width
            for cat_id, cat, rows in group_sections:
                expanded = cat_id not in self.collapsed
                panel = group == 0 and cat.get("meter")
                marker = OPEN_MARKER if expanded else CLOSED_MARKER
                # The marker shows wherever opening the header shows something.
                text = f"{marker}  {cat['name']}" if rows or panel else f"   {cat['name']}"
                if rows:
                    text += f" ({len(rows)})"
                # An open meter panel shows the header's small bar at full size.
                small_bar = cat.get("meter") and not (panel and expanded)
                label_width = header_width - 16
                if small_bar:
                    label_width -= self._meter_text(font, cat["meter"]).get_width() + METER_BAR_SIZE[0] + 2 * METER_GAP
                label = wrap_text(text, font, label_width)
                height = _wrapped_height(label, font, CATEGORY_HEIGHT)
                entries.append(("category", y_offset, height, cat_id, cat, "\n".join(label), small_bar, group))
                y_offset += height + ROW_GAP
                if expanded and panel:
                    height = self._meter_panel_height(cat["meter"])
                    entries.append(("panel", y_offset, height, cat))
                    y_offset += height + ROW_GAP
                if expanded:
                    for dec_id, dec, status, reason in rows:
                        lines = wrap_text(dec["name"], font, self._decision_name_width(width, dec_id, dec, status, reason,
                                                                                      progress, font))
                        height = _wrapped_height(lines, font, DECISION_HEIGHT)
                        states = ()
                        if dec.get("execute_operation") and status in ("available", "locked", "active"):
                            operation = (cat.get("meter") or {}).get("operation") or {}
                            if status == "active":
                                operation = progress.get("operations", {}).get(cat_id, operation)
                            states = tuple(operation.get("states", ()))
                        entries.append(("decision", y_offset, height, dec_id, dec, status, reason, lines, states))
                        y_offset += height + ROW_GAP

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
                _, _, _, group, label = entry
                btn = Button(LIST_RECT.x, y, (LIST_RECT.width, height), "light_blue", label,
                             lambda g=group: self.toggle_group(g), font_preset="small")
                btn.text_align = "left"
                self.add_list_row(btn)
                continue
            x, width = LIST_RECT.x + GROUP_INDENT, LIST_RECT.width - GROUP_INDENT
            if kind == "panel":
                self.drawn_panels.append((pygame.Rect(x, y, width, height), entry[3]))
                continue
            if kind == "category":
                _, _, _, cat_id, cat, label, small_bar, group = entry
                if group == 0:
                    x, width = LIST_RECT.x, LIST_RECT.width
                self.drawn_headers.append((pygame.Rect(x, y, width, height), cat, small_bar))
                btn = Button(x, y, (width, height), CATEGORY_COLORS.get(group, "grey"), label,
                             lambda cid=cat_id: self.toggle_category(cid), font_preset="small")
                btn.text_align = "left"
                self.add_list_row(btn)
                continue

            _, _, _, dec_id, dec, status, reason, lines, states = entry
            row_rect = pygame.Rect(x, y, width, height)
            self.drawn_rows.append((row_rect, dec_id, dec, status, reason, lines, states))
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

    def _decision_row_at(self, position):
        if LIST_RECT.collidepoint(position):
            return next((row for row in self.drawn_rows if row[0].collidepoint(position)), None)
        return None

    def draw_background(self, surface):
        row = (self._decision_row_at(pygame.mouse.get_pos())
               if pygame.mouse.get_focused() and not self.panel_slide.active else None)
        super().draw_background(surface, highlighted_states=row[-1] if row else ())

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
        pp_icon = symbol_loader.get_symbol("Political Power", 1, fit_size=(SIDE_ICON, SIDE_ICON))
        clock_icon = symbol_loader.get_symbol("Clock", 1, fit_size=(SIDE_ICON, SIDE_ICON))
        progress = decisions.progress_for(self.map_screen.world, self.country_id)

        with scrolling.clip_scroll_region(surface, LIST_RECT):
            if not self.drawn_rows and not any(isinstance(el, Button) and el.rect.top >= LIST_RECT.top for el in self.elements):
                empty = font.render("No decisions available", True, c.UI_TEXT_MUTED)
                surface.blit(empty, (LIST_RECT.x + 8, LIST_RECT.y + 8))

            for row_rect, dec_id, dec, status, reason, lines, _states in self.drawn_rows:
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
                    timer_text = reason if status == "active" and dec.get("execute_operation") else f"{days}d"
                    timer_surf = font.render(timer_text, True, timer_color)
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

                name_color = c.UI_TEXT_BRIGHT if status in ("available", "active") else c.UI_TEXT_MUTED
                name_y = row_rect.centery - len(lines) * font.get_height() // 2
                for line in lines:
                    surface.blit(font.render(line, True, name_color), (row_rect.x + 8, name_y))
                    name_y += font.get_height()

            for panel_rect, cat in self.drawn_panels:
                self._draw_meter_panel(surface, font, panel_rect, cat)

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
        """The current and maximum values shown in the header."""
        value, maximum, _daily = decisions.meter_reading(self.map_screen.world, meter)
        return font.render(f"{_meter_number(value)} / {maximum}", True, c.UI_TEXT_BRIGHT)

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

    @staticmethod
    def _decision_name_width(width, dec_id, dec, status, reason, progress, font):
        """The room for a decision's name in a row of width, left of its button and cost, timer or "Done"."""
        right = width - 8
        if status in ("available", "locked"):
            right = width - 6 - ACTION_SIZE[0] - COST_GAP - font.size(str(dec.get("cost", 0)))[0] - 4 - SIDE_ICON - 6
        elif status in ("active", "cooldown"):
            days = progress.get("active" if status == "active" else "cooldowns", {}).get(dec_id, 0)
            timer_text = reason if status == "active" and dec.get("execute_operation") else f"{days}d"
            right -= font.size(timer_text)[0] + 4 + SIDE_ICON + 6
        elif status == "completed":
            right -= font.size("Done")[0] + 6
        return max(40, right - 8)

    def _meter_change_lines(self, meter, width, font):
        """[(amount, label lines)]: the meter's starting daily change, then its newest changes,
        each label wrapped to width; None without a breakdown."""
        breakdown = decisions.meter_breakdown(self.map_screen.world, meter)
        if breakdown is None:
            return None
        start, changes = breakdown
        entries = [(start, "start")] + [(entry["change"], entry.get("source") or self._date_label(entry["date"]))
                                        for entry in changes[-METER_PANEL_CHANGES:]]
        return [(amount, wrap_text(label, font, width - 48)) for amount, label in entries]

    def _meter_panel_height(self, meter):
        height = (2 * METER_PANEL_PAD + METER_PANEL_TITLE + METER_PANEL_GAP + METER_PANEL_GRAPH
                  + METER_PANEL_X_AXIS)
        if meter.get("daily"):
            height += METER_PANEL_GAP + 2 * METER_PANEL_LINE
        width = LIST_RECT.width - GROUP_INDENT - 2 * METER_PANEL_PAD
        changes = self._meter_change_lines(meter, width, fonts.get("small"))
        if changes is not None:
            height += 2 * METER_PANEL_GAP + METER_PANEL_LINE * sum(max(1, len(lines)) for _amount, lines in changes)
        return height

    def _date_label(self, date):
        """`1 Jan 1991` for a drift log date ("1991-01-01")."""
        year, month, day = (int(part) for part in date.split("-"))
        return f"{day} {self.map_screen.world.time_manager.months[month - 1][:3]} {year}"

    @staticmethod
    def _axis_ticks(low, high):
        """Rounded gridline values covering low..high, about METER_PANEL_Y_TICKS of them."""
        if high - low < 1e-9:
            low, high = low - 0.5, high + 0.5
        raw = (high - low) / (METER_PANEL_Y_TICKS - 1)
        magnitude = 10 ** math.floor(math.log10(raw))
        step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
        first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
        return [round(i * step, 6) for i in range(first, last + 1)]

    def _draw_meter_panel(self, surface, font, rect, cat):
        """The open shared bar: its value as a number, a graph of its value on each past day with
        labelled axes, its daily change and when it reaches 0, and what set its daily change."""
        world = self.map_screen.world
        meter = cat["meter"]
        value, maximum, daily = decisions.meter_reading(world, meter)
        pygame.draw.rect(surface, METER_PANEL_BG, rect)
        pygame.draw.rect(surface, METER_PANEL_BORDER, rect, 1)
        x, y = rect.x + METER_PANEL_PAD, rect.y + METER_PANEL_PAD
        width = rect.width - 2 * METER_PANEL_PAD
        share = value / maximum
        level_color = tuple(round(low + (high - low) * share) for low, high in zip(METER_LOW_COLOR, METER_FILL_COLOR))
        axis_font = fonts.get("tiny")

        title = tooltip.render_segments(fonts.get("heading2"), (
            (f"{cat['name']}: ", c.UI_TEXT_LIGHT), (_meter_number(value), level_color)))
        surface.blit(title, title.get_rect(center=(rect.centerx, y + METER_PANEL_TITLE // 2)))
        y += METER_PANEL_TITLE + METER_PANEL_GAP

        # The graph: the value on each past day, the lowest to the highest at rounded gridlines.
        points = decisions.meter_history(world, meter)
        # The history already ends on today's value; the current value adds a point only when
        # something changed it since, such as a decision taken today.
        if not points or points[-1][1] != value:
            time = world.time_manager
            points.append(((time.year, time.month_index + 1, time.day), value))
        days = [year * DAYS_PER_YEAR + (month - 1) * DAYS_PER_MONTH + day - 1 for (year, month, day), _v in points]
        # A fixed window of METER_PANEL_DAYS: from the first day until it fills, then the latest ones.
        window_end = max(days[-1], days[0] + METER_PANEL_DAYS)
        window_start = window_end - METER_PANEL_DAYS
        shown = [index for index, day in enumerate(days) if day >= window_start]
        shown = [shown[0] - 1, *shown] if shown[0] > 0 else shown  # The point the line enters from.
        ticks = self._axis_ticks(min(points[i][1] for i in shown), max(points[i][1] for i in shown))
        bottom, top = ticks[0], ticks[-1]
        graph = pygame.Rect(x + METER_PANEL_Y_AXIS, y, width - METER_PANEL_Y_AXIS, METER_PANEL_GRAPH)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, graph)

        def to_y(v):
            return graph.bottom - 1 - (graph.height - 2) * (v - bottom) / (top - bottom)

        def to_x(day):
            return graph.x + 1 + (graph.width - 2) * (day - window_start) / METER_PANEL_DAYS

        for tick in ticks:
            tick_y = round(to_y(tick))
            pygame.draw.line(surface, METER_PANEL_GRID, (graph.x, tick_y), (graph.right - 1, tick_y))
            label = axis_font.render(_meter_number(tick), True, c.UI_TEXT_LIGHT)
            surface.blit(label, label.get_rect(midright=(graph.x - 4, tick_y)))
        label_area = rect.inflate(-2 * METER_PANEL_PAD, 0)
        for tick_day in range(window_start, window_end + 1):
            month_index, day = divmod(tick_day % DAYS_PER_YEAR, DAYS_PER_MONTH)
            if (day + 1) % METER_PANEL_GRID_DAYS:
                continue
            tick_x = round(to_x(tick_day))
            pygame.draw.line(surface, METER_PANEL_GRID, (tick_x, graph.y), (tick_x, graph.bottom - 1))
            if (day + 1) % METER_PANEL_LABEL_DAYS:
                continue
            label = axis_font.render(f"{day + 1} {world.time_manager.months[month_index][:3]}", True, c.UI_TEXT_LIGHT)
            label_rect = label.get_rect(midtop=(tick_x, graph.bottom + 3))
            label_rect.clamp_ip(pygame.Rect(label_area.x, label_rect.y, label_area.width, label.get_height()))
            surface.blit(label, label_rect)
        if len(shown) >= 2:
            previous_clip = surface.get_clip()
            surface.set_clip(graph.clip(previous_clip) if previous_clip else graph)
            pygame.draw.lines(surface, level_color, False, [(to_x(days[i]), to_y(points[i][1])) for i in shown], 3)
            surface.set_clip(previous_clip)
        pygame.draw.rect(surface, METER_PANEL_GRID, graph, 1)
        y += METER_PANEL_GRAPH + METER_PANEL_X_AXIS

        def row(label, text, color):
            label_surf = font.render(label, True, c.UI_TEXT_LIGHT)
            surface.blit(label_surf, label_surf.get_rect(midleft=(x, y + METER_PANEL_LINE // 2)))
            value_surf = font.render(text, True, color)
            surface.blit(value_surf, value_surf.get_rect(midright=(x + width, y + METER_PANEL_LINE // 2)))

        if meter.get("daily"):
            y += METER_PANEL_GAP
            variation = f" ± {meter['variation']:g}" if meter.get("variation") else ""
            row("Change", f"{daily:+g}{variation}/d", resource_hud.pp_gain_color(daily))
            y += METER_PANEL_LINE
            projection = decisions.meter_projection(world, meter)
            row("Collapse", "\u2014" if projection is None else f"\u2248 {projection[0]} d  ({projection[1]})",
                c.UI_TEXT_BRIGHT)
            y += METER_PANEL_LINE

        changes = self._meter_change_lines(meter, width, font)
        if changes is None:
            return
        y += METER_PANEL_GAP
        pygame.draw.line(surface, METER_PANEL_BORDER, (x, y), (x + width, y))
        y += METER_PANEL_GAP
        for amount, lines in changes:
            amount_surf = font.render(f"{amount:+g}", True, resource_hud.pp_gain_color(amount))
            surface.blit(amount_surf, amount_surf.get_rect(midleft=(x, y + METER_PANEL_LINE // 2)))
            for line in lines:
                label_surf = font.render(line, True, c.UI_TEXT_MUTED)
                surface.blit(label_surf, label_surf.get_rect(midleft=(x + 48, y + METER_PANEL_LINE // 2)))
                y += METER_PANEL_LINE
            if not lines:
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
                lines.extend((f"  • {line}", color) for line in scenario_options.stat_lines(entry))
        if reason:
            color = ((255, 130, 130) if status == "locked" else c.COLOR_SUCCESS_GREEN
                     if dec.get("execute_operation") and status in ("available", "active") else c.UI_TEXT_MUTED)
            lines.extend((line, color) for line in wrap_text(reason, fonts.get("small"), 320))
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
        row = self._decision_row_at(pos)
        if row:
            _, _, dec, status, reason, _, _ = row
            raw = self._decision_tooltip_lines(dec, status, reason)
            tooltip.draw_text_tooltip(surface, [font.render(text, True, color) for text, color in raw], pos)
            return
        for header_rect, cat, _small_bar in self.drawn_headers:
            if header_rect.collidepoint(pos) and cat.get("description"):
                raw = [(cat["name"], c.UI_TEXT_BRIGHT)]
                raw += [(line, c.UI_TEXT_LIGHT) for line in wrap_text(cat["description"], font, 320)]
                tooltip.draw_text_tooltip(surface, [font.render(text, True, color) for text, color in raw], pos)
                return
