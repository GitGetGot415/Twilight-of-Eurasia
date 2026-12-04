import pygame

import data.constants as c
from data import queries
from map_logic.actions import production_actions
from screens.game.industry_panel import CountryIndustryPanel
from ui.camera import camera_handler
from ui.information import tooltip
from ui.navigation.map_placement import MapPlacement
from ui.rendering.font_manager import fonts
from ui.widgets.scroll_panes import ScrollPanes
from ui.widgets.text_utils import fit_text
from ui.widgets.ui_elements import Button


class DeploymentScreen(ScrollPanes, MapPlacement, CountryIndustryPanel):
    STATE = "DEPLOYMENT"
    MENU_BUTTON = "btn_gp_deployment"
    PANEL_WIDTH = 580
    PANEL_TITLE = "Recruit & Deploy"

    ROW_HEIGHT = 46
    TOP = CountryIndustryPanel.CONTENT_TOP + 58
    QUEUE = pygame.Rect(10, TOP, 320, c.SCREEN_HEIGHT - TOP - 10)
    STOCKPILE = pygame.Rect(340, TOP, 230, QUEUE.height)
    regions = {"queue": QUEUE, "stockpile": STOCKPILE}

    def reset_panel(self):
        super().reset_panel()
        for name in self.regions:
            self.pane(name).value = 0
            self.pane(name).cancel()
        self.placement_item = None
        self.placement_press = None
        self.unit_library = queries.get_unit_library(self.map_screen)

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        self.queue_rows = []
        if self.spectating:
            self.elements.append(self.country_button(self.STOCKPILE.x, self.CONTENT_TOP))
        if self.country_id is None:
            return

        country = self.country_data()
        stockpile = country.get("stockpile", {})
        if not self.can_edit() or stockpile.get(self.placement_item, 0) < 1:
            self.placement_item = None
        units = sorted(unit for unit, count in stockpile.items() if count >= 1 and unit in self.unit_library)
        self.stockpile_empty = not units
        self._add_stockpile(units, stockpile)
        self._add_queue(country.get("deployments", []))

    def _rows(self, name, count):
        rect = self.regions[name]
        scroll = self.pane(name)
        scroll.content_rect = rect
        scroll.limit = min(0, rect.height - count * self.ROW_HEIGHT)
        scroll.value = max(scroll.limit, min(scroll.value, 0))
        return self.pane_rows(name, count, rect.top, rect.height)

    def _add_stockpile(self, units, stockpile):
        width = self.STOCKPILE.width - 20
        font = fonts.get("small")
        for index, y in self._rows("stockpile", len(units)):
            unit = units[index]
            count = f" ×{int(stockpile[unit])}"
            name = queries.get_unit_display_name(unit, self.unit_library)
            label = fit_text(name, font, width - font.size(count)[0] - 12) + count
            button = Button(self.STOCKPILE.x + 4, y + 5, (width, 34), "green", label,
                            lambda unit=unit: self.select_unit(unit), font_preset="small")
            button.disabled = not self.can_edit()
            button.is_selected = unit == self.placement_item
            self.add_pane_row("stockpile", button)

    def _add_queue(self, queue):
        world = self.map_screen.world
        font = fonts.get("small")
        for index, y in self._rows("queue", len(queue)):
            item = queue[index]
            province = world.id_to_province.get(item["province"])
            location = ((province or {}).get("city") or (province or {}).get("state")
                        or f"Province #{item['province']}")
            timing = f"{item['days_left']}d left" if item["days_left"] > 0 else "Ready"
            detail = fit_text(f"{location}  ·  {timing}", fonts.get("tiny"), self.QUEUE.width - 60)
            self.queue_rows.append((y, detail))

            width = self.QUEUE.width - 62
            name = queries.get_unit_display_name(item["unit"], self.unit_library)
            locate = Button(self.QUEUE.x + 4, y + 2, (width, 24), "grey", fit_text(name, font, width - 12),
                            lambda province=province: self.focus_province(province), font_preset="small")
            locate.disabled = province is None
            self.add_pane_row("queue", locate)
            cancel = Button(self.QUEUE.right - 48, y + 7, (28, 28), "red", "X",
                            lambda item=item: self.cancel_deployment(item), font_preset="normal")
            cancel.disabled = not self.can_edit()
            self.add_pane_row("queue", cancel)

    def focus_province(self, province):
        map_screen = self.map_screen
        camera_handler.center_camera_on_province(
            map_screen.camera, province["center"], c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
            map_screen.total_ui_h, x_offset=self.PANEL_WIDTH // 2)

    def select_unit(self, unit):
        self.placement_item = None if self.placement_item == unit else unit
        self.placement_press = None
        self.refresh_ui()

    def cancel_deployment(self, item):
        queue = self.country_data().get("deployments", [])
        index = next((index for index, entry in enumerate(queue) if entry is item), None)
        if index is not None:
            self.apply_industry_action(production_actions.cancel_deployment, index, feedback="Cancelled & Refunded")

    def target_at(self, position):
        """(province, error, where a click there trains the unit)."""
        province = queries.get_clicked_province(position, self.map_screen)
        if province is None:
            return None, "Choose a land province.", ""
        error = queries.deployment_error(self.map_screen, self.country_id, province, self.placement_item)
        if error:
            return province, error, ""
        site = queries.get_deployment_site(self.map_screen, self.country_id, province, self.placement_item)
        where = site.get("city") or f"the coast of {site['state']}"
        return province, "", f"Queue training in {where}"

    def place_at(self, position):
        province, error, _text = self.target_at(position)
        if error:
            self.map_screen.show_feedback(error)
            return
        name = queries.get_unit_display_name(self.placement_item, self.unit_library)
        self.apply_industry_action(production_actions.queue_deployment, province, self.placement_item,
                                   feedback=f"Training: {name}")

    def handle_events(self, events):
        if self.live_content_busy:
            super().handle_events(events)
            return
        for event in events:
            if self.done:
                return
            if self.country_id is not None and self.route_pane_scroll(event):
                continue
            super().handle_events([event])

    def additional_draw(self, surface):
        if self.country_id is None:
            return
        font = fonts.get("small")
        hint = "Choose a unit, then click a state to deploy it in."
        if self.placement_item:
            name = queries.get_unit_display_name(self.placement_item, self.unit_library)
            hint = f"Click a state to deploy {name} at its city."
        hint_width = (self.STOCKPILE.x if self.spectating else self.PANEL_WIDTH) - 20
        surface.blit(font.render(fit_text(hint, font, hint_width), True, c.UI_TEXT_LIGHT), (10, self.CONTENT_TOP + 7))

        for label, rect in (("Training Queue", self.QUEUE), ("Available Units", self.STOCKPILE)):
            surface.blit(font.render(label, True, c.UI_TEXT_BRIGHT), (rect.x + 4, rect.y - 20))
            pygame.draw.rect(surface, c.HUD_PANEL_BG, rect)
        if not self.queue_rows:
            surface.blit(font.render("Training queue is empty", True, c.UI_TEXT_MUTED), (self.QUEUE.x + 8, self.QUEUE.y + 8))
        if self.stockpile_empty:
            surface.blit(font.render("No available equipment", True, c.UI_TEXT_MUTED),
                         (self.STOCKPILE.x + 8, self.STOCKPILE.y + 8))

    def draw_elements(self, surface):
        self.draw_panes(surface, foregrounds={"queue": self.draw_queue_details})
        if self.country_id is not None:
            for name, rect in self.regions.items():
                self.draw_pane_scrollbar(surface, name, rect.right - 12, rect.top, rect.height, width=10)

    def draw_queue_details(self, surface):
        font = fonts.get("tiny")
        for y, detail in self.queue_rows:
            surface.blit(font.render(detail, True, c.UI_TEXT_LIGHT), (self.QUEUE.x + 8, y + 28))
            pygame.draw.line(surface, c.HUD_PANEL_BORDER, (self.QUEUE.x, y + self.ROW_HEIGHT - 1),
                             (self.QUEUE.right - 1, y + self.ROW_HEIGHT - 1))

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy:
            return
        position = pygame.mouse.get_pos()
        if self.placement_item and pygame.mouse.get_focused() and self.over_map(position):
            _, error, text = self.target_at(position)
            label = fonts.get("small").render(error or text, True, c.UI_TEXT_BRIGHT)
            tooltip.draw_text_tooltip(surface, (label,), position)
