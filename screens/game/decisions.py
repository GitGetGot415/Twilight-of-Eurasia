"""Docked panel for viewing and activating national decisions."""

import pygame

import data.constants as c
from data import queries
from map_logic import decisions, modifiers, scenario_options
from ui.bars import resource_hud, ui_bars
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
ACTION_SIZE = (34, 28)
ICON_SIZE = 18
COST_GAP = 6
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
        self.panel_elements = []
        self.drawn_rows = []
        self.hovered_decision = None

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
        if not self.map_screen or self.country_id not in self.map_screen.world.nation_data:
            self.scroll.limit = 0
            return

        sections = decisions.visible_sections(self.map_screen.world, self.country_id)
        entries = []
        y_offset = 0
        for cat_id, cat, rows in sections:
            expanded = cat_id not in self.collapsed
            entries.append(("category", y_offset, CATEGORY_HEIGHT, cat_id, cat, len(rows), expanded))
            y_offset += CATEGORY_HEIGHT + ROW_GAP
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
            if kind == "category":
                _, _, _, cat_id, cat, count, expanded = entry
                marker = "v" if expanded else ">"
                label = fit_text(f"{marker}  {cat['name']} ({count})", fonts.get("small"), LIST_RECT.width - 16)
                btn = Button(LIST_RECT.x, y, (LIST_RECT.width, height), "grey", label,
                             lambda cid=cat_id: self.toggle_category(cid), font_preset="small")
                btn.text_align = "left"
                self.add_list_row(btn)
                continue

            _, _, _, dec_id, dec, status, reason = entry
            row_rect = pygame.Rect(LIST_RECT.x, y, LIST_RECT.width, height)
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
        if self.live_content_busy:
            super().handle_events(events)
            return
        for event in events:
            if self.done:
                return
            if ((event.type != pygame.MOUSEWHEEL or LIST_SCROLL_RECT.collidepoint(pygame.mouse.get_pos()))
                    and self.handle_list_scroll(event, speed=DECISION_HEIGHT + ROW_GAP)):
                continue
            super().handle_events([event])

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
        mod_count = len(country.get("modifiers", {}))
        if mod_count:
            mod_text = fonts.get("small").render(f"{mod_count} active", True, c.UI_TEXT_MUTED)
            surface.blit(mod_text, mod_text.get_rect(midright=(PP_BAR_RECT.right - 8, PP_BAR_RECT.centery)))

    def additional_draw(self, surface):
        if not self.map_screen:
            return
        self._draw_pp_bar(surface)
        pygame.draw.rect(surface, c.HUD_PANEL_BG, LIST_RECT)

        font = fonts.get("small")
        pp_icon = symbol_loader.get_symbol("Political Power", 1, fit_size=(14, 14))
        clock_icon = symbol_loader.get_symbol("Clock", 1, fit_size=(14, 14))
        progress = decisions.progress_for(self.map_screen.world, self.country_id)

        with ui_bars.clip_scroll_region(surface, LIST_RECT):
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

        self.draw_list_scrollbar(surface, LIST_RECT.right + 4, LIST_RECT.top, LIST_RECT.height, SCROLLBAR_WIDTH)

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

    def _pp_tooltip_lines(self, font):
        country = self.map_screen.world.nation_data.get(self.country_id, {})
        lines = resource_hud.political_power_tooltip_lines(self.map_screen, font)
        for mod_id, entry in country.get("modifiers", {}).items():
            days = entry.get("days_remaining")
            suffix = f" ({days}d)" if days is not None else ""
            stats_text = ", ".join(modifiers.format_stat_change(k, v) for k, v in entry.get("stats", {}).items())
            pp_val = entry.get("stats", {}).get("pp_gain", 0)
            color = resource_hud.pp_gain_color(pp_val) if pp_val else c.COLOR_SUCCESS_GREEN
            lines.append(font.render(f"{mod_id}: {stats_text}{suffix}", True, color))
        return lines

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        font = fonts.get("small")
        if PP_BAR_RECT.collidepoint(pos) and self.country_id in self.map_screen.world.nation_data:
            tooltip.draw_text_tooltip(surface, self._pp_tooltip_lines(font), pos)
            return
        if not LIST_RECT.collidepoint(pos):
            return
        for row_rect, _dec_id, dec, status, reason in self.drawn_rows:
            if row_rect.collidepoint(pos):
                raw = self._decision_tooltip_lines(dec, status, reason)
                tooltip.draw_text_tooltip(surface, [font.render(text, True, color) for text, color in raw], pos)
                return
