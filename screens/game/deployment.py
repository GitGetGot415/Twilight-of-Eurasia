import pygame

import data.constants as c
from data import queries
from data.queries import equipment
from map_logic.actions import production_actions
from screens.game.industry_panel import CountryIndustryPanel
from ui.dialogs import pickers
from ui.information import tooltip
from ui.navigation.map_placement import MapPlacement
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.scrolling import ScrollPanes
from ui.widgets.text_utils import render_wrapped_lines, wrap_text


class DeploymentScreen(ScrollPanes, MapPlacement, CountryIndustryPanel):
    STATE = "DEPLOYMENT"
    MENU_BUTTON = "btn_gp_deployment"
    PANEL_WIDTH = 580
    PANEL_TITLE = "Deployment"

    GROUP_HEIGHT = 60
    UNIT_HEIGHT = 34
    TEMPLATE_HEIGHT = 50
    SECTION_HEIGHT = 25
    SUPPLY_COLOR = (138, 162, 102)
    TRAINING_COLOR = (103, 156, 173)

    def reset_panel(self):
        super().reset_panel()
        top = self.CONTENT_TOP + (58 if self.spectating else 24)
        height = c.SCREEN_HEIGHT - top - 10
        self.regions = {"queue": pygame.Rect(10, top, 338, height),
                        "templates": pygame.Rect(358, top, 212, height)}
        for name in self.regions:
            scroll = self.pane(name)
            scroll.value = 0
            scroll.cancel()
        self.collapsed_groups = set()
        self.reveal_group = None
        self.placement_item = None
        self.placement_press = None
        self.unit_library = queries.get_unit_library(self.map_screen)

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        self.cards = {name: [] for name in self.regions}
        self.decorations = {name: [] for name in self.regions}
        self.tooltips = {name: [] for name in self.regions}
        self.meters = []
        if self.spectating:
            self.elements.append(self.country_button(self.regions["templates"].x, self.CONTENT_TOP))
        if self.country_id is None:
            return

        country = self.country_data()
        self.infantry_bonuses = queries.get_infantry_research_bonuses(country, queries.get_tech_tree(self.map_screen))
        _, self.requirements = equipment.catalog(self.unit_library)
        research = country.get("research", {})
        stockpile = country.get("stockpile", {})
        presets = {}
        for unit, stats in self.unit_library.items():
            if unit not in self.requirements and not stats.get("naval_unit"):
                continue
            if not queries.is_unit_unlocked(unit, research, self.unit_library, context=self.map_screen):
                continue
            meta = queries.get_unit_metadata(unit, self.unit_library)
            family, tier = meta["family"], meta["tier_order"]
            if family not in presets or tier > presets[family][0]:
                presets[family] = tier, unit
        land = {unit for _, unit in presets.values() if unit in self.requirements}
        ships = {unit: stockpile.get(unit, 0) for _, unit in presets.values()
                 if self.unit_library[unit].get("naval_unit")}
        ships.update({unit: amount for unit, amount in stockpile.items()
                      if amount >= 1 and self.unit_library.get(unit, {}).get("naval_unit")})
        self.groups = queries.deployment_groups(country.get("deployments", []))
        if self.placement_item and (not self.can_edit() or self.placement_item not in self.groups):
            self.placement_item = None
        self._add_templates(land, ships, stockpile, country.get("manpower", 0))
        armies = {army["id"]: army["name"] for army in country.get("armies", [])}
        self._add_queue(armies)

    def _rows(self, name, heights, reveal=None):
        rect = self.regions[name]
        scroll = self.pane(name)
        scroll.content_rect = rect
        scroll.guard = lambda: rect.collidepoint(pygame.mouse.get_pos())
        scroll.limit = min(0, rect.height - sum(heights))
        if reveal is not None:
            top = sum(heights[:reveal])
            scroll.value = min(-top, max(scroll.value, rect.height - top - heights[reveal]))
        scroll.scroll_by(0)
        y = rect.top + scroll.value
        for index, height in enumerate(heights):
            if y >= rect.bottom:
                break
            if y + height > rect.top:
                yield index, pygame.Rect(rect.x + 3, y + 1, rect.width - 18, height - 3)
            y += height

    def _button(self, pane, rect, label, callback, *, enabled=True, selected=False, danger=False):
        """A HUD button whose label wraps onto more lines when it is too long for one."""
        font = fonts.get("tiny")
        button = ui_elements.HudButton(rect.x, rect.y, rect.size, "\n".join(wrap_text(label, font, rect.width - 8)),
                                       callback, font_preset="tiny", danger=danger)
        button.disabled = not enabled
        button.is_selected = selected
        return self.add_pane_row(pane, button)

    def _label(self, pane, text, width, *, font="small", color=c.UI_TEXT_BRIGHT, **anchor):
        """text wrapped to width, placed by a pygame rect anchor."""
        image = render_wrapped_lines(text, fonts.get(font), width, color)
        self.decorations[pane].append((image, image.get_rect(**anchor)))

    def _name_lines(self, unit, width):
        """A unit's condensed name wrapped to width."""
        return wrap_text(queries.get_condensed_unit_name(unit, self.unit_library, context=self.map_screen),
                         fonts.get("small"), width)

    def _row_width(self, pane):
        return self.regions[pane].width - 18

    def _unit_art(self, pane, unit, center, size):
        name = queries.get_unit_icon_name(unit, self.unit_library, context=self.map_screen)
        self._icon(pane, name, center, size)

    def _icon(self, pane, name, center, size):
        icon = symbol_loader.get_symbol(name, 1, fit_size=size)
        if icon is not None:
            self.decorations[pane].append((icon, icon.get_rect(center=center)))

    def _add_templates(self, land, ships, stockpile, manpower):
        groups = queries.get_grouped_units(self.unit_library, by_family=False,
                                           unit_filter=lambda unit, _: unit in land, context=self.map_screen)
        sections = (("Infantry", groups[queries.UNIT_GROUP_INFANTRY]),
                    ("Armored", groups[queries.UNIT_GROUP_ARMORED]),
                    ("Tanks", groups[queries.UNIT_GROUP_TANKS]), ("Ships", ships))
        rows = []
        for title, units in sections:
            if units:
                rows.append((title, None))
                ordered = sorted(units, key=lambda unit: (equipment.unit_cost(unit, self.unit_library), unit))
                rows.extend((None, unit) for unit in ordered)
        line_h = fonts.get("small").get_height()
        names = {unit: self._name_lines(unit, self._row_width("templates") - 56) for _, unit in rows if unit}
        heights = [self.TEMPLATE_HEIGHT + (len(names[unit]) - 1) * line_h if unit else self.SECTION_HEIGHT
                   for _, unit in rows]
        counts = equipment.quantities(stockpile)
        for index, rect in self._rows("templates", heights):
            title, unit = rows[index]
            if unit is None:
                self._label("templates", title, rect.width, midleft=(rect.x + 4, rect.centery))
                continue
            self.cards["templates"].append(rect)
            name = " ".join(names[unit])
            extra = (len(names[unit]) - 1) * line_h
            self._unit_art("templates", unit, (rect.x + 24, rect.centery), (40, 35))
            self._label("templates", name, rect.width - 56, topleft=(rect.x + 50, rect.y + 12 - line_h // 2))
            hulls = ships.get(unit)
            action = "Train" if hulls is None else "Crew"
            self._button("templates", pygame.Rect(rect.x + 49, rect.y + 23 + extra, 67, 21), action,
                         lambda unit=unit: self.add_to_queue(unit), enabled=self.can_edit())
            stats = self.unit_library[unit]
            lines = [name]
            if hulls is not None:
                if hulls >= 1:
                    self._label("templates", f"×{int(hulls)}", 64, font="tiny", color=c.HUD_ACCENT_COLOR,
                                midright=(rect.right - 6, rect.y + 33 + extra))
                lines.append(f"Hulls {int(hulls)}")
            lines.extend(f"{slot} {counts[slot]:.0f}/{needed}"
                         for slot, (_, needed) in self.requirements.get(unit, {}).items())
            lines.append(f"MP {manpower:.0f}/{stats.get('cost_manpower', 0)}")
            lines.append(f"{queries.get_unit_training_days(stats, self.infantry_bonuses)}d")
            self.tooltips["templates"].append((rect, lines))

    def _add_queue(self, armies):
        groups = self.groups
        positions = {key: index for index, key in enumerate(groups)}
        self.collapsed_groups.intersection_update(groups)
        rows = []
        reveal = None
        for key, items in groups.items():
            if key == self.reveal_group:
                reveal = len(rows)
            rows.append((key, None))
            if key not in self.collapsed_groups:
                rows.extend((key, item) for item in items)
        self.reveal_group = None

        heights = [self.GROUP_HEIGHT + self._group_extra(key) if item is None else self.UNIT_HEIGHT
                   for key, item in rows]
        for index, rect in self._rows("queue", heights, reveal):
            key, item = rows[index]
            province = self.map_screen.world.id_to_province.get(groups[key][0]["province"])
            if item is None:
                army_name = armies.get(queries.deployment_group_army(groups[key]))
                self._add_group(rect, key, province, army_name, positions[key])
            else:
                self._add_trainee(rect, item, province)

    def _group_name_width(self, key):
        """The room for a group's unit name, between its art and its count."""
        count_width = fonts.get("small").size(f"×{len(self.groups[key])}")[0]
        return self._row_width("queue") - 132 - count_width

    def _group_extra(self, key):
        """How much taller a group's row is for its name's extra lines."""
        lines = self._name_lines(self.groups[key][0]["unit"], self._group_name_width(key))
        return (len(lines) - 1) * fonts.get("small").get_height()

    def _add_group(self, rect, key, province, army_name, position):
        group = self.groups[key]
        unit, province_id = group[0]["unit"], group[0]["province"]
        self.cards["queue"].append(rect)
        expanded = key not in self.collapsed_groups
        self._button("queue", pygame.Rect(rect.x + 5, rect.y + 4, 24, 23), "▾" if expanded else "▸",
                     lambda: self.toggle_group(key))
        self._unit_art("queue", unit, (rect.x + 49, rect.y + 15), (34, 24))
        name = queries.get_condensed_unit_name(unit, self.unit_library, context=self.map_screen)
        count_text = f"×{len(group)}"
        count_width = fonts.get("small").size(count_text)[0]
        line_h = fonts.get("small").get_height()
        extra = self._group_extra(key)
        self._label("queue", name, self._group_name_width(key), topleft=(rect.x + 70, rect.y + 15 - line_h // 2))
        self._label("queue", count_text, count_width, color=c.HUD_ACCENT_COLOR,
                    midright=(rect.right - 57, rect.y + 15))
        for label, direction, right, available in (("↑", -1, 53, position > 0),
                                                   ("↓", 1, 28, position < len(self.groups) - 1)):
            button = self._button("queue", pygame.Rect(rect.right - right, rect.y + 4, 23, 23), label,
                                  lambda step=direction: self.move_group(key, step),
                                  enabled=self.can_edit() and available)
            self.tooltips["queue"].append((button.rect, ("Move up" if direction < 0 else "Move down",)))
        location = (province or {}).get("state", "Set area")
        picking = self.placement_item == key
        area_width = rect.width - (176 if province_id is not None else 152)
        location_button = self._button("queue", pygame.Rect(rect.x + 5, rect.y + 30 + extra, area_width, 22),
                                       "Choose on map" if picking else location,
                                       lambda: self.pick_area(key, province),
                                       enabled=self.can_edit() or province is not None, selected=picking)
        if province_id is not None:
            clear = self._button("queue", pygame.Rect(location_button.rect.right + 3, rect.y + 30 + extra, 21, 22),
                                 "×", lambda: self.change_group_site(key, None),
                                 enabled=self.can_edit())
            self.tooltips["queue"].append((clear.rect, ("Clear deployment area",)))
        army_button = self._button("queue", pygame.Rect(rect.right - 141, rect.y + 30 + extra, 103, 22),
                                   f"→ {army_name}" if army_name else "→",
                                   lambda: self.pick_army(key), enabled=self.can_edit())
        add_button = self._button("queue", pygame.Rect(rect.right - 33, rect.y + 30 + extra, 28, 22), "+",
                                  lambda: self.apply_industry_action(production_actions.extend_deployment_group, key),
                                  enabled=self.can_edit())
        self.tooltips["queue"].extend(((location_button.rect, ("Choose a state on the map" if picking else location,)),
                                       (army_button.rect, (army_name or "Assign on deployment",)),
                                       (add_button.rect, ("Add unit",))))

    def _add_trainee(self, rect, item, province):
        unit = item["unit"]
        stats = self.unit_library.get(unit, {})
        required = self.requirements.get(unit, {})
        counts = equipment.quantities(item["equipment"])
        needs = [(slot, counts[slot], amount) for slot, (_, amount) in required.items() if amount > 0]
        naval = stats.get("naval_unit")
        if naval:
            needs.append(("Hull", item["equipment"].get(unit, 0), 1))
        manpower = stats.get("cost_manpower", 0)
        if manpower and (required or naval):
            needs.append(("MP", item["manpower"], manpower))
        needs.sort(key=lambda need: need[1] / need[2])
        supply = needs[0][1] / needs[0][2] if needs else 1.0
        days = queries.get_unit_training_days(stats, self.infantry_bonuses)
        training = item["training"]
        timing = f"{training:.1f}/{days}d"
        ready = training >= days - 1e-8
        blocked = (ready and province is not None
                   and queries.is_province_in_active_combat(self.map_screen, province))

        x, y = rect.x + 19, rect.centery
        supply_rect = pygame.Rect(x + 19, y - 6, 78, 12)
        training_rect = pygame.Rect(x + 120, y - 6, 78, 12)
        self._icon("queue", "Stack", (x + 8, y), (14, 14))
        self._icon("queue", "Training", (x + 109, y), (14, 14))
        self.meters.extend(((supply_rect, supply, self.SUPPLY_COLOR),
                            (training_rect, training / days, self.TRAINING_COLOR)))
        status = "Combat" if blocked else "Ready" if ready else timing
        self._label("queue", status, 65, font="tiny",
                    color=c.HUD_ACCENT_COLOR if ready else c.UI_TEXT_LIGHT,
                    midleft=(training_rect.right + 5, y))
        self._button("queue", pygame.Rect(rect.right - 29, y - 11, 24, 22), "×",
                     lambda: self.cancel_deployment(item), enabled=self.can_edit(), danger=True)
        supply_lines = [f"{slot} {have:.0f}/{total}" for slot, have, total in needs] or ["Supply 100%"]
        training_lines = [f"Training {timing}"]
        if blocked:
            training_lines.append("Waiting for combat to end")
        elif ready and province is None:
            training_lines.append("Waiting for a deployment area")
        self.tooltips["queue"].extend(((supply_rect.inflate(34, 6).move(-8, 0), supply_lines),
                                       (training_rect.inflate(30, 6).move(-6, 0), training_lines)))

    def toggle_group(self, key):
        self.collapsed_groups ^= {key}
        self.refresh_ui()


    def pick_army(self, key):
        group = self.groups[key]
        unit = group[0]["unit"]
        armies = queries.get_deployment_armies(self.map_screen, self.country_id, unit)
        options = [("Unassigned", c.UNASSIGNED_ARMY_ID)] + [(army["name"], army["id"]) for army in armies]
        destination = queries.deployment_group_army(group)
        if destination not in {army["id"] for army in armies}:
            destination = c.UNASSIGNED_ARMY_ID

        def assign(army_id):
            target = None if army_id == c.UNASSIGNED_ARMY_ID else army_id
            self.apply_industry_action(production_actions.set_deployment_army, key, target)

        title = "Fleet" if self.unit_library.get(unit, {}).get("naval_unit") else "Army"
        pickers.open_listbox_selector(self, title, "", options, assign, selected_value=destination)

    def move_group(self, key, direction):
        self.reveal_group = key
        if not self.apply_industry_action(production_actions.move_deployment_group, key, direction):
            self.reveal_group = None

    def add_to_queue(self, unit):
        def start_group(context, country_id):
            self.reveal_group = production_actions.queue_deployment(context, country_id, None, unit)

        self.apply_industry_action(start_group)

    def pick_area(self, key, province):
        if self.placement_item != key and province is not None:
            self.focus_province(province)
        if not self.can_edit():
            return
        self.placement_item = None if self.placement_item == key else key
        self.placement_press = None
        self.refresh_ui()

    def change_group_site(self, key, site):
        picking = self.placement_item == key
        if picking:
            self.placement_item = None
        self.reveal_group = key
        if not self.apply_industry_action(production_actions.set_deployment_site, key, site):
            if picking:
                self.placement_item = key
            self.reveal_group = None

    def cancel_deployment(self, item):
        queue = self.country_data().get("deployments", [])
        index = next((index for index, entry in enumerate(queue) if entry is item), None)
        if index is not None:
            self.apply_industry_action(production_actions.cancel_deployment, index, feedback="Cancelled & Refunded")

    def target_at(self, position):
        province = queries.get_clicked_province(position, self.map_screen)
        if province is None:
            return None, "Choose a land province."
        unit = self.groups[self.placement_item][0]["unit"]
        site, error = queries.deployment_target(self.map_screen, self.country_id, province, unit)
        if error:
            return None, error
        return site, f"Set area · {site['state']}"

    def place_at(self, position):
        site, label = self.target_at(position)
        if site is None:
            self.map_screen.show_feedback(label)
            return
        self.change_group_site(self.placement_item, site)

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

    def draw_background(self, surface):
        if not self.placement_item:
            super().draw_background(surface)
            return
        map_screen = self.map_screen
        map_screen.deployment_picker = self
        try:
            super().draw_background(surface)
        finally:
            map_screen.deployment_picker = None

    def additional_draw(self, surface):
        if self.country_id is None:
            return
        font = fonts.get("small")
        for name, title in (("queue", "Training"), ("templates", "Templates")):
            rect = self.regions[name]
            surface.blit(font.render(title, True, c.UI_TEXT_BRIGHT), (rect.x + 4, rect.y - 20))
            surface.fill(c.HUD_INSET_COLOR, rect)

    def _draw_pane(self, surface, name):
        for rect in self.cards[name]:
            ui_elements.draw_hud_frame(surface, rect)
        surface.blits(self.decorations[name], doreturn=False)
        if name == "queue":
            for rect, ratio, color in self.meters:
                ui_elements.draw_progress_bar(surface, rect, ratio, color, border_color=c.HUD_PANEL_BORDER)

    def draw_elements(self, surface):
        self.draw_panes(surface, backdrops={name: lambda dest, pane=name: self._draw_pane(dest, pane)
                                           for name in self.regions})
        if self.country_id is not None:
            for name, rect in self.regions.items():
                self.draw_pane_scrollbar(surface, name, rect.right - 12, rect.top, rect.height, width=10)

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error or self.country_id is None:
            return
        position = pygame.mouse.get_pos()
        if not pygame.mouse.get_focused():
            return
        lines = ()
        if self.placement_item and self.over_map(position):
            _, label = self.target_at(position)
            lines = (label,)
        else:
            for pane, rect in self.regions.items():
                if rect.collidepoint(position):
                    lines = next((lines for area, lines in self.tooltips[pane] if area.collidepoint(position)), ())
                    break
        if lines:
            font = fonts.get("tiny")
            tooltip.draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_LIGHT) for line in lines], position)
