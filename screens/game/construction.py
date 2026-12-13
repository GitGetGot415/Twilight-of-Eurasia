from math import ceil

import pygame

import data.constants as c
from data import queries
from map_logic.actions import production_actions
from ui import sound_effects
from ui.bars import resource_hud
from ui.information import tooltip
from ui.navigation.map_placement import MapPlacement
from ui.navigation.screen import DockedPanelScreen
from ui.rendering import factory_map, symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import scrolling, ui_elements
from ui.widgets.text_utils import wrap_text
from ui.widgets.ui_elements import HudButton

# ==========================================
# LAYOUT
# ==========================================

PANEL_WIDTH = 510
PAD = DockedPanelScreen.PAD

SUMMARY_Y = DockedPanelScreen.CONTENT_TOP
SUMMARY_HEIGHT = 44
HEADER_Y = SUMMARY_Y + SUMMARY_HEIGHT + 8
HEADER_HEIGHT = 24
QUEUE_TOP = HEADER_Y + HEADER_HEIGHT + 2

TOOL_RAIL_WIDTH = 50
TOOL_RAIL_X = PANEL_WIDTH - PAD - TOOL_RAIL_WIDTH
TOOL_SIZE = 38
TOOL_X = TOOL_RAIL_X + (TOOL_RAIL_WIDTH - TOOL_SIZE) // 2
TOOL_GAP = 6

SCROLLBAR_WIDTH = 10
QUEUE_X = PAD
QUEUE_WIDTH = TOOL_RAIL_X - 6 - SCROLLBAR_WIDTH - 4 - QUEUE_X
QUEUE_ROW_HEIGHT = 46

LOCATION_X = QUEUE_X + 6
LOCATION_W = 122
TASK_X = LOCATION_X + LOCATION_W + 6
TASK_W = 132
TASK_BAR_HEIGHT = 9
ADJUST_SIZE = (18, 18)
CIVS_X = TASK_X + TASK_W + 6
CIVS_W = 54
PRIORITY_X = CIVS_X + CIVS_W + 6
PRIORITY_BTN_SIZE = (24, 22)
PRIORITY_GAP = 2

_ARROWS = {}


def _arrow(up):
    """A small triangle for the move up/down buttons."""
    if up not in _ARROWS:
        image = pygame.Surface((11, 6), pygame.SRCALPHA)
        points = ((0, 5), (5, 0), (10, 5)) if up else ((0, 0), (5, 5), (10, 0))
        pygame.draw.polygon(image, c.UI_TEXT_BRIGHT, points)
        _ARROWS[up] = image
    return _ARROWS[up]


def building_icon(building, size):
    name = {c.CIVILIAN_FACTORY: "Civillian Factory", c.INFRASTRUCTURE: "Hammer",
            c.CORE_PROJECT: "Star"}.get(building, building)
    return symbol_loader.get_symbol(name, 1, None, fit_size=(size, size))


class ConstructionScreen(MapPlacement, DockedPanelScreen):
    STATE = "CONSTRUCTION"
    MENU_BUTTON = "btn_gp_construction"
    PANEL_WIDTH = PANEL_WIDTH
    PANEL_TITLE = "Construction"

    def __init__(self):
        super().__init__()
        self.econ_cache = None
        self.placement_item = None
        self.placement_press = None
        self.build_buttons = {}
        self.panel_elements = []
        self.queue_rows = []
        self.queue_row_height = QUEUE_ROW_HEIGHT
        self.summary_rect = pygame.Rect(PAD, SUMMARY_Y, PANEL_WIDTH - 2 * PAD, SUMMARY_HEIGHT)
        self.header_rect = pygame.Rect(QUEUE_X, HEADER_Y, QUEUE_WIDTH, HEADER_HEIGHT)
        self.tool_rail_rect = pygame.Rect(TOOL_RAIL_X, HEADER_Y, TOOL_RAIL_WIDTH,
                                          c.SCREEN_HEIGHT - PAD - HEADER_Y)
        self.queue_rect = pygame.Rect(QUEUE_X, QUEUE_TOP, QUEUE_WIDTH, c.SCREEN_HEIGHT - PAD - QUEUE_TOP)
        self.queue_scroll_rect = pygame.Rect(QUEUE_X, QUEUE_TOP, QUEUE_WIDTH + 4 + SCROLLBAR_WIDTH,
                                             self.queue_rect.height)
        self.scroll.content_rect = self.queue_rect

    @property
    def country_id(self):
        return self.map_screen.session.player_country

    @property
    def projects(self):
        return self.map_screen.world.nation_data.get(self.country_id, {}).get("construction", [])

    def on_enter(self, app, previous):
        self.start_economy(app.states["MAP"])

    def start_economy(self, map_ref):
        self.open_panel(map_ref)
        self.econ_cache = None
        self.placement_item = None
        self.placement_press = None
        self.build_buttons.clear()
        self.scroll.cancel()
        self.scroll.value = 0
        self.scroll.track = self.scroll.handle = None
        self.panel_elements = [self.make_close_button()]
        country = self.map_screen.world.nation_data.get(self.country_id)
        if country is not None:
            top = self.tool_rail_rect.y + 6
            for index, building in enumerate(c.CONSTRUCTION_PROJECTS):
                button = HudButton(TOOL_X, top + index * (TOOL_SIZE + TOOL_GAP), (TOOL_SIZE, TOOL_SIZE),
                                   "", lambda tool=building: self.select_build_tool(tool),
                                   image=building_icon(building, TOOL_SIZE - 10))
                self.build_buttons[building] = button
                self.panel_elements.append(button)
            self.refresh_economy_preview()
        self.refresh_ui()

    def refresh_economy_preview(self):
        """Cache manpower and factory counts when economy inputs change."""
        self.econ_cache = queries.get_economy_projections(
            self.country_id, self.map_screen.world.map_data, self.map_screen.world.nation_data,
            context=self.map_screen)

    def refresh_ui(self):
        self.elements = self.panel_elements.copy()
        self.queue_rows = []
        if self.econ_cache is None:
            return

        queue = self.projects
        groups = queries.construction_groups(queue)
        small = fonts.get("small")
        world = self.map_screen.world
        country = world.nation_data.get(self.country_id)
        civilian = self.econ_cache["industry"]["civilian"]
        assigned = queries.construction_assignments(civilian, queue)
        points = queries.construction_shares(civilian, queue, country=country)

        locations = []
        for _start, _end, items in groups:
            province_id = items[0]["province"]
            province = world.id_to_province.get(province_id)
            label = f"Province #{province_id}"
            if items[0]["building"] == c.FACTION_PROJECT:
                label = c.FACTION_PROJECT
            elif province and (items[0]["building"] in c.CONSTRUCTION_PROJECTS or queries.get_victory_points(province)):
                label = province.get("state") or label
            locations.append((province, wrap_text(label, small, LOCATION_W - 10)))

        self.queue_row_height = max(
            [QUEUE_ROW_HEIGHT]
            + [len(lines) * small.get_height() + 14 for _province, lines in locations])

        queue_rect = self.queue_rect
        self.scroll.limit = min(0, queue_rect.height - len(groups) * self.queue_row_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

        # A faction being formed stays first: its row has no controls, and none moves above it.
        pinned = 1 if queue and queue[0]["building"] == c.FACTION_PROJECT else 0
        rows = self.layout_list_rows(len(groups), self.queue_row_height, queue_rect.top,
                                    cull_top=queue_rect.top, cull_bottom=queue_rect.bottom)
        for group_index, y in rows:
            start, _end, items = groups[group_index]
            head = items[0]
            fixed = group_index < pinned
            province, name_lines = locations[group_index]
            self.queue_rows.append((y, items, assigned[start], points[start]))

            loc_rect = pygame.Rect(LOCATION_X, y + 6, LOCATION_W, self.queue_row_height - 12)
            locate = HudButton(loc_rect.x, loc_rect.y, loc_rect.size, "\n".join(name_lines),
                               lambda province=province: self.focus_province(province), font_preset="small")
            locate.disabled = province is None
            self.add_list_row(locate)

            adj_y = y + 6
            can_add = province is not None and not queries.construction_error(
                self.map_screen, self.country_id, province, head["building"])
            minus_btn = HudButton(TASK_X + TASK_W - 2 * ADJUST_SIZE[0] - 2, adj_y, ADJUST_SIZE, "-",
                                  lambda gi=group_index: self.apply_construction(
                                      production_actions.adjust_construction_group, gi, -1),
                                  font_preset="small")
            plus_btn = HudButton(TASK_X + TASK_W - ADJUST_SIZE[0], adj_y, ADJUST_SIZE, "+",
                                 lambda gi=group_index: self.apply_construction(
                                     production_actions.adjust_construction_group, gi, 1),
                                 font_preset="small")
            plus_btn.disabled = fixed or not can_add
            minus_btn.disabled = fixed
            self.add_list_row(minus_btn)
            self.add_list_row(plus_btn)

            btn_y = y + (self.queue_row_height - PRIORITY_BTN_SIZE[1]) // 2
            up_btn = HudButton(PRIORITY_X, btn_y, PRIORITY_BTN_SIZE, "",
                               lambda gi=group_index, total=len(groups): self.move_group(gi, -1, total),
                               image=_arrow(True))
            up_btn.disabled = group_index <= pinned
            down_btn = HudButton(PRIORITY_X + PRIORITY_BTN_SIZE[0] + PRIORITY_GAP, btn_y, PRIORITY_BTN_SIZE, "",
                                 lambda gi=group_index, total=len(groups): self.move_group(gi, 1, total),
                                 image=_arrow(False))
            down_btn.disabled = fixed or group_index >= len(groups) - 1
            cancel_btn = HudButton(PRIORITY_X + 2 * (PRIORITY_BTN_SIZE[0] + PRIORITY_GAP), btn_y, PRIORITY_BTN_SIZE,
                                   "X", lambda gi=group_index: self.apply_construction(
                                       production_actions.cancel_construction_group, gi),
                                   danger=True, font_preset="small")
            cancel_btn.disabled = fixed
            self.add_list_row(up_btn)
            self.add_list_row(down_btn)
            self.add_list_row(cancel_btn)

    def select_build_tool(self, tool):
        self.placement_item = None if self.placement_item == tool else tool
        for name, button in self.build_buttons.items():
            button.is_selected = name == self.placement_item
        self.placement_press = None

    def move_group(self, group_index, direction, total_groups):
        if pygame.key.get_mods() & pygame.KMOD_SHIFT:
            target = 0 if direction < 0 else total_groups - 1
        else:
            target = group_index + direction
        self.apply_construction(production_actions.move_construction_group, group_index, target)

    def apply_construction(self, action, *args, feedback=None):
        session = self.map_screen.session
        if session.world_busy or session.is_saving:
            return False
        try:
            result = action(self.map_screen, self.country_id, *args)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return False
        self.map_screen.invalidate_map_presentation_cache()
        if action is production_actions.move_construction_group and args and args[-1] == 0:
            self.scroll.value = 0
        if feedback:
            self.map_screen.show_feedback(feedback)
        self.refresh_ui()
        return True if result is None else result

    def placement_target(self, position):
        """(province, building, error)."""
        map_screen = self.map_screen
        building = self.placement_item
        site = factory_map.for_map(map_screen).site_at(map_screen, position, self.panel_rect.right)
        error = queries.construction_error(map_screen, self.country_id, site, building) if site else ""
        return site, building, error

    def handle_events(self, events):
        self.handle_list_events(events, self.queue_scroll_rect, self.queue_row_height, super().handle_events)

    def refresh_live_contents(self):
        if self.country_id in self.map_screen.world.nation_data:
            self.refresh_economy_preview()
        self.refresh_ui()

    def place_at(self, position):
        province, building, error = self.placement_target(position)
        if error:
            self.map_screen.show_feedback(error)
        elif province is not None:
            mods = pygame.key.get_mods()
            at_front = bool(mods & pygame.KMOD_CTRL)
            count = None if (mods & pygame.KMOD_SHIFT) else 1
            if self.apply_construction(
                lambda ctx, cid, prov, bld: production_actions.queue_construction(
                    ctx, cid, prov, bld, at_front=at_front, count=count),
                province, building,
            ):
                sound_effects.play_ui_sound("click")

    def remove_at(self, position):
        site = factory_map.for_map(self.map_screen).site_at(self.map_screen, position, self.panel_rect.right)
        if site is None:
            return
        remove_all = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
        building = None if remove_all else self.placement_item
        if self.apply_construction(
            lambda ctx, cid, prov, bld: production_actions.cancel_state_construction(
                ctx, cid, prov, bld, remove_all=remove_all),
            site, building,
        ):
            sound_effects.play_ui_sound("back")

    def draw_background(self, surface):
        map_screen = self.map_screen
        previous_overlay = map_screen.construction_overlay
        previous_factory_type = map_screen.construction_factory_type
        previous_left, previous_top = map_screen.economy_map_left, map_screen.economy_map_top
        map_screen.construction_overlay = "FACTORIES"
        map_screen.construction_factory_type = self.placement_item
        map_screen.economy_map_left = self.panel_rect.right
        map_screen.economy_map_top = self.HUD_RECT.bottom
        try:
            super().draw_background(surface)
        finally:
            map_screen.construction_overlay = previous_overlay
            map_screen.construction_factory_type = previous_factory_type
            map_screen.economy_map_left, map_screen.economy_map_top = previous_left, previous_top

    def _draw_summary(self, surface):
        rect = self.summary_rect
        ui_elements.draw_hud_frame(surface, rect)
        industry = self.econ_cache["industry"]
        total_civ = industry["civilian"]
        country = self.map_screen.world.nation_data.get(self.country_id, {})
        active_civ = sum(queries.construction_assignments(total_civ, self.projects))

        civ_icon = building_icon(c.CIVILIAN_FACTORY, 24)
        x = rect.x + 12
        if civ_icon is not None:
            surface.blit(civ_icon, civ_icon.get_rect(midleft=(x, rect.centery)))
            x += 30
        civ_text = fonts.get("heading2").render(
            f"{active_civ}/{total_civ}", True,
            c.COLOR_SUCCESS_GREEN if total_civ > 0 else c.UI_TEXT_MUTED)
        surface.blit(civ_text, civ_text.get_rect(midleft=(x, rect.centery)))

        tiny = fonts.get("tiny")
        mid_x = rect.x + 150
        civ_line = tiny.render(f"Civ: {total_civ}", True, c.COLOR_RESOURCE_CIVILIAN)
        mil_line = tiny.render(f"Mil: {industry['military']}", True, c.COLOR_RESOURCE_MILITARY)
        dock_line = tiny.render(f"Dock: {industry['dockyards']}", True, c.COLOR_RESOURCE_MILITARY)
        surface.blit(civ_line, (mid_x, rect.y + 8))
        surface.blit(mil_line, (mid_x, rect.bottom - 8 - mil_line.get_height()))
        surface.blit(dock_line, (mid_x + max(civ_line.get_width(), mil_line.get_width()) + 12, rect.y + 8))

        speed_mod = queries.get_national_modifier(country, "construction_speed")
        speed_color = (resource_hud.pp_gain_color(speed_mod)
                       if speed_mod else c.UI_TEXT_LIGHT)
        speed_label = fonts.get("normal").render(f"{speed_mod:+.0%}", True, speed_color)
        speed_rect = speed_label.get_rect(midright=(rect.right - 14, rect.centery))
        surface.blit(speed_label, speed_rect)
        speed_icon = symbol_loader.get_symbol(ui_elements.ICON_SPEED, 1, fit_size=(18, 18))
        if speed_icon is not None:
            surface.blit(speed_icon, speed_icon.get_rect(midright=(speed_rect.left - 6, rect.centery)))

    def additional_draw(self, surface):
        if not self.map_screen or self.econ_cache is None:
            return
        self._draw_summary(surface)
        self.draw_construction(surface)

    def draw_elements(self, surface):
        super().draw_elements(surface)
        if self.placement_item and self.placement_item in self.build_buttons:
            pygame.draw.rect(surface, c.COLOR_GOLD_HIGHLIGHT, self.build_buttons[self.placement_item].rect, 2)

    def draw_construction(self, surface):
        small = fonts.get("small")
        ui_elements.draw_pixel_panel(surface, self.header_rect, c.HUD_INSET_COLOR, c.HUD_PANEL_BORDER,
                                     border_width=1, recessed=True)
        header_y = self.header_rect.centery
        for label, x in (("Location", LOCATION_X), ("Task", TASK_X), ("Priority", PRIORITY_X)):
            surf = small.render(label, True, c.UI_TEXT_BRIGHT)
            surface.blit(surf, surf.get_rect(midleft=(x, header_y)))

        civ_header = small.render("#", True, c.UI_TEXT_BRIGHT)
        civ_icon = building_icon(c.CIVILIAN_FACTORY, 14)
        civ_center = CIVS_X + CIVS_W // 2
        if civ_icon is not None:
            total_w = civ_icon.get_width() + 4 + civ_header.get_width()
            start_x = civ_center - total_w // 2
            surface.blit(civ_icon, civ_icon.get_rect(midleft=(start_x, header_y)))
            surface.blit(civ_header, civ_header.get_rect(midleft=(start_x + civ_icon.get_width() + 4, header_y)))
        else:
            surface.blit(civ_header, civ_header.get_rect(center=(civ_center, header_y)))

        ui_elements.draw_hud_frame(surface, self.tool_rail_rect)

        queue_rect = self.queue_rect
        ui_elements.draw_pixel_panel(surface, queue_rect, c.HUD_INSET_COLOR, c.HUD_PANEL_BORDER,
                                     border_width=1, recessed=True)
        with scrolling.clip_scroll_region(surface, queue_rect):
            if not self.queue_rows:
                label = small.render("No projects queued", True, c.UI_TEXT_MUTED)
                surface.blit(label, (LOCATION_X, queue_rect.top + 10))
            for y, items, assigned_civs, _daily_points in self.queue_rows:
                row = pygame.Rect(queue_rect.x + 1, y + 1, queue_rect.width - 2, self.queue_row_height - 2)
                ui_elements.draw_pixel_panel(surface, row, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
                head = items[0]
                building = head["building"]

                image = building_icon(building, 18)
                if image is not None:
                    surface.blit(image, image.get_rect(center=(TASK_X + 10, y + 15)))
                count_text = f"×{len(items)}" if len(items) > 1 else "1"
                count_surf = small.render(count_text, True,
                                          c.COLOR_GOLD_HIGHLIGHT if len(items) > 1 else c.UI_TEXT_BRIGHT)
                surface.blit(count_surf, count_surf.get_rect(midleft=(TASK_X + 24, y + 15)))

                cost = queries.get_project_cost(head, self.map_screen)
                progress = head["progress"] / cost if cost else 1.0
                progress_rect = pygame.Rect(TASK_X, row.bottom - 5 - TASK_BAR_HEIGHT, TASK_W, TASK_BAR_HEIGHT)
                ui_elements.draw_progress_bar(surface, progress_rect, progress)

                civ_pill = pygame.Rect(CIVS_X, y + (self.queue_row_height - 22) // 2, CIVS_W, 22)
                ui_elements.draw_pixel_panel(surface, civ_pill, c.HUD_INSET_COLOR, c.HUD_PANEL_BORDER,
                                             border_width=1, recessed=True)
                most = head.get("factories", c.MAX_FACTORIES_PER_PROJECT)
                civ_count = small.render(f"{assigned_civs}/{most}", True, c.UI_TEXT_BRIGHT)
                surface.blit(civ_count, civ_count.get_rect(center=civ_pill.center))
        self.draw_list_scrollbar(surface, queue_rect.right + 4, queue_rect.top, queue_rect.height, SCROLLBAR_WIDTH)

    def _construction_tooltip(self, pos):
        for y, items, _assigned_civs, daily_points in self.queue_rows:
            if TASK_X <= pos[0] < TASK_X + TASK_W and y + 1 <= pos[1] < y + self.queue_row_height - 1:
                project = items[0]
                building = project["building"]
                remaining = queries.get_project_cost(project, self.map_screen) - project["progress"]
                if daily_points <= 0:
                    return [building, "No progress"]
                days = max(1, ceil(remaining / daily_points))
                return [building, f"~{days}d"]
        return []

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error:
            return
        if self.econ_cache is None or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        tool = next((name for name, button in self.build_buttons.items() if button.rect.collidepoint(pos)), None)
        if tool:
            lines = [tool, f"[Cost: {queries.get_building_cost(tool, self.map_screen):,}]"]
            if tool == c.INFRASTRUCTURE:
                lines.append("+1 factory slot")
        elif self.queue_rect.collidepoint(pos):
            lines = self._construction_tooltip(pos)
        elif not self.over_map(pos):
            return
        else:
            building = self.placement_item or c.CIVILIAN_FACTORY
            site = factory_map.for_map(self.map_screen).site_at(self.map_screen, pos, self.panel_rect.right)
            lines = factory_map.tooltip_lines(self.map_screen, site, building)
        if not lines:
            return
        font = fonts.get("small")
        tooltip.draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_BRIGHT) for line in lines], pos)
