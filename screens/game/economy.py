import pygame
from ui.navigation.screen import DockedPanelScreen
import data.constants as c
from ui.widgets.ui_elements import Button, Slider
from ui.widgets.text_utils import fit_text, wrap_text
from data import queries
from map_logic.actions import production_actions
from screens.game import map_input
from ui.background_styles import ECONOMY_PANEL_STYLES
from ui.bars import ui_bars
from ui.camera import camera_handler
from ui.information import tooltip
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements


# ==========================================
# LAYOUT
# ==========================================

# The panel docked on the left of the map (DockedPanelScreen).
PANEL_WIDTH = 500
PAD = DockedPanelScreen.PAD
MAP_RECT = pygame.Rect(PANEL_WIDTH, DockedPanelScreen.HUD_RECT.bottom,
                       c.SCREEN_WIDTH - PANEL_WIDTH, c.SCREEN_HEIGHT - DockedPanelScreen.HUD_RECT.bottom)

# Blocks: manpower, then factories
ROW_START_Y = DockedPanelScreen.CONTENT_TOP
ROW_STEP_Y = 76
ROW_HEIGHT = 70
ROW_TEXT_PAD = 5
DETAIL_MAX_LINES = 2

# The conscription slider below the blocks
SLIDER_WIDTH = 300
CONSCRIPTION_SLIDER_Y = ROW_START_Y + 2 * ROW_STEP_Y + 22
SLIDER_SIDE_CAPTION_GAP = 12

# Construction queue and the build tools beside it.
CONSTRUCTION_Y = CONSCRIPTION_SLIDER_Y + 35
QUEUE_HEADER_Y = CONSTRUCTION_Y + 29
QUEUE_ROW_HEIGHT = 42
TOOL_SIZE = 38
TOOL_X = PANEL_WIDTH - PAD - TOOL_SIZE
SCROLLBAR_WIDTH = 10
QUEUE_RECT = pygame.Rect(PAD, QUEUE_HEADER_Y + 24, TOOL_X - 2 * PAD - SCROLLBAR_WIDTH - 4,
                         c.SCREEN_HEIGHT - PAD - (QUEUE_HEADER_Y + 24))
QUEUE_SCROLL_RECT = pygame.Rect(QUEUE_RECT.x, QUEUE_RECT.y, QUEUE_RECT.width + 4 + SCROLLBAR_WIDTH,
                                QUEUE_RECT.height)
LOCATION_X = QUEUE_RECT.left + 5
TASK_X = LOCATION_X + 127
FACTORIES_X = QUEUE_RECT.right - 104
PRIORITY_X = QUEUE_RECT.right - 67
LOCATION_SIZE = (120, 28)
ACTION_SIZE = (28, 28)
MAP_CLICK_DISTANCE = 5
FORT_TOOL = "Fort"
BUILD_TOOLS = (
    (c.CIVILIAN_FACTORY, "orange"),
    (c.MILITARY_FACTORY, "red"),
    (FORT_TOOL, "blue"),
)

CONSCRIPTION_DAMAGE_COLOR_STOPS = (
    (0.0, c.UI_ACCENT_BLUE),
    (0.05, c.COLOR_SUCCESS_GREEN),
    (0.10, c.COLOR_GOLD_HIGHLIGHT),
    (0.20, (255, 80, 80)),
)

def conscription_damage_color(bonus):
    """Interpolate exponentially between the damage bonus color stops."""
    if bonus <= CONSCRIPTION_DAMAGE_COLOR_STOPS[0][0]:
        return CONSCRIPTION_DAMAGE_COLOR_STOPS[0][1]
    for (low, low_color), (high, high_color) in zip(
            CONSCRIPTION_DAMAGE_COLOR_STOPS, CONSCRIPTION_DAMAGE_COLOR_STOPS[1:]):
        if bonus <= high:
            fraction = (bonus - low) / (high - low)
            blend = 2.0 ** fraction - 1.0
            return tuple(round(start + (end - start) * blend)
                         for start, end in zip(low_color, high_color))
    return CONSCRIPTION_DAMAGE_COLOR_STOPS[-1][1]


def format_amount(value, *, signed=False):
    """Round every economy screen figure to the nearest whole number."""
    return f"{round(value):+d}" if signed else str(round(value))


def income_detail_text(breakdown):
    """List the manpower income entries in the shared breakdown order."""
    parts = [f"{label}: {format_amount(breakdown[key], signed=True)}"
             for key, label in queries.MANPOWER_BREAKDOWN_ENTRIES if key == "provinces" or breakdown[key]]
    return "  |  ".join(parts)


def building_icon(building, size):
    if building == c.CIVILIAN_FACTORY:
        name, color = "Factory Lvl 1", c.COLOR_RESOURCE_CIVILIAN
    elif building == c.MILITARY_FACTORY:
        name, color = "Factory Lvl 1", c.COLOR_RESOURCE_MILITARY
    else:
        name, color = "Fort Lvl 1" if building == FORT_TOOL else building, None
    return symbol_loader.get_symbol(name, 1, color, fit_size=(size, size))


class Economy_Screen(DockedPanelScreen):
    STATE = "ECONOMY"
    MENU_BUTTON = "btn_gp_econ"
    PANEL_WIDTH = PANEL_WIDTH
    PANEL_TITLE = "National Economy"

    def __init__(self):
        super().__init__()
        self.econ_cache = None
        self.build_tool = None
        self.build_press = None
        self.placement_preview = None
        self.build_buttons = {}
        self.panel_elements = []
        self.queue_rows = []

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
        self.build_tool = None
        self.build_press = None
        self.placement_preview = None
        self.build_buttons.clear()
        self.scroll.cancel()
        self.scroll.value = 0
        self.scroll.track = self.scroll.handle = None
        self.scroll.content_rect = QUEUE_RECT
        self.panel_elements = [self.make_close_button()]
        country = self.map_screen.world.nation_data.get(self.country_id)
        if country is not None:
            self.conscription_slider = Slider(
                PAD + 10, CONSCRIPTION_SLIDER_Y, SLIDER_WIDTH, "Conscription (Keep Manpower %)",
                queries.get_conscription_rate(country), self.set_conscription, click_track=True)
            self.panel_elements.append(self.conscription_slider)
            for index, (building, color) in enumerate(BUILD_TOOLS):
                button = Button(TOOL_X, QUEUE_RECT.top + index * (TOOL_SIZE + 6), (TOOL_SIZE, TOOL_SIZE),
                                color, building, lambda tool=building: self.select_build_tool(tool),
                                image=building_icon(building, TOOL_SIZE - 10), show_text=False)
                self.build_buttons[building] = button
                self.panel_elements.append(button)
            self.refresh_economy_preview()
        self.refresh_ui()

    def refresh_economy_preview(self):
        """Cache income and the slider caption when economy inputs change."""
        country = self.map_screen.world.nation_data[self.country_id]
        self.econ_cache = queries.get_economy_projections(
            self.country_id, self.map_screen.world.map_data, self.map_screen.world.nation_data,
            context=self.map_screen)
        bonus = queries.get_conscription_damage_bonus(country)
        self.conscription_damage_caption = f"Damage: +{bonus:.2%}"
        self.conscription_damage_color = conscription_damage_color(bonus)

    def set_conscription(self, val):
        if not self.map_screen: return
        if not queries.valid_slider_rate(val): return
        self.map_screen.world.nation_data[self.country_id]["conscription_slider"] = val
        self.refresh_economy_preview()
        self.map_screen.invalidate_map_presentation_cache()

    def refresh_ui(self):
        self.elements = self.panel_elements.copy()
        self.queue_rows = []
        if self.econ_cache is None:
            return

        queue = self.projects
        self.scroll.limit = min(0, QUEUE_RECT.height - len(queue) * QUEUE_ROW_HEIGHT)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        points = queries.construction_shares(self.econ_cache["industry"]["available_civilian"], queue)
        rows = self.layout_list_rows(len(queue), QUEUE_ROW_HEIGHT, QUEUE_RECT.top,
                                    cull_top=QUEUE_RECT.top, cull_bottom=QUEUE_RECT.bottom)
        for index, y in rows:
            project = queue[index]
            self.queue_rows.append((y, project, points[index] // c.CONSTRUCTION_PER_FACTORY))
            province = self.map_screen.world.id_to_province.get(project["province"])
            location = (province or {}).get("state") or f"Province #{project['province']}"
            name = fit_text(location, fonts.get("small"), LOCATION_SIZE[0] - 8)
            locate = Button(LOCATION_X, y + 7, LOCATION_SIZE, "grey", name,
                            lambda province=province: self.focus_province(province), font_preset="small")
            locate.disabled = province is None
            self.add_list_row(locate)

            if index > 0:
                self.add_list_row(Button(
                    PRIORITY_X, y + 7, ACTION_SIZE, "blue", "^",
                    lambda project=project: self.change_project(production_actions.prioritize_construction, project),
                    font_preset="normal"))
            self.add_list_row(Button(
                PRIORITY_X + ACTION_SIZE[0] + 4, y + 7, ACTION_SIZE, "red", "X",
                lambda project=project: self.change_project(production_actions.cancel_construction, project),
                font_preset="normal"))

    def focus_province(self, province):
        map_screen = self.map_screen
        camera_handler.center_camera_on_province(
            map_screen.camera, province["center"], c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
            map_screen.total_ui_h, x_offset=self.PANEL_WIDTH // 2)

    def select_build_tool(self, tool):
        self.build_tool = None if self.build_tool == tool else tool
        for name, button in self.build_buttons.items():
            button.is_selected = name == self.build_tool
        self.build_press = None
        self.placement_preview = None

    def change_project(self, action, project):
        index = next((i for i, item in enumerate(self.projects) if item is project), None)
        if index is not None:
            self.apply_construction(action, index)

    def apply_construction(self, action, *args, feedback=None):
        session = self.map_screen.session
        if (session.world_busy or session.ai_is_thinking or session.is_refreshing
                or session.is_saving or session.viewing_ai_moves):
            return
        try:
            action(self.map_screen, self.country_id, *args)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return
        self.map_screen.invalidate_map_presentation_cache()
        self.placement_preview = None
        if action is production_actions.prioritize_construction:
            self.scroll.value = 0
        if feedback:
            self.map_screen.show_feedback(feedback)
        self.refresh_ui()

    def placement_target(self, position):
        province = queries.get_clicked_province(position, self.map_screen)
        if province is None:
            return None, None, "Choose a land province."
        key = (province["id"], self.build_tool)
        if self.placement_preview is None or self.placement_preview[0] != key:
            building = self.build_tool
            if building == FORT_TOOL:
                building = (queries.next_fort(province) if province.get("owner") == self.country_id
                            else "Fort Lvl 1")
            error = (queries.construction_error(self.map_screen, self.country_id, province, building)
                     if building else "This fort is already at its maximum level.")
            self.placement_preview = (key, building, error)
        _, building, error = self.placement_preview
        return province, building, error

    def over_map(self, position):
        return MAP_RECT.collidepoint(position)

    def handle_events(self, events):
        for event in events:
            if self.done:
                return
            if ((event.type != pygame.MOUSEWHEEL or QUEUE_SCROLL_RECT.collidepoint(pygame.mouse.get_pos()))
                    and self.handle_list_scroll(event, speed=QUEUE_ROW_HEIGHT)):
                continue

            super().handle_events([event])
            if not self.done and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                self.handle_map_pointer(event)

    def handle_map_pointer(self, event):
        map_screen = self.map_screen
        over_map = self.over_map(event.pos)
        pressed = event.type == pygame.MOUSEBUTTONDOWN
        if over_map or not pressed:
            map_screen.camera.handle_input(event, map_screen, not over_map,
                                           pan_buttons=map_input.mouse_buttons_for_map_panning())
        if pressed:
            if event.button == 1:
                self.build_press = event.pos if over_map and self.build_tool else None
            return

        panned = map_screen.camera.finish_pan_drag(event.button)
        if event.button != 1:
            return
        start, self.build_press = self.build_press, None
        if (start is None or not over_map or panned
                or pygame.Vector2(start).distance_to(event.pos) > MAP_CLICK_DISTANCE):
            return
        province, building, error = self.placement_target(event.pos)
        if error:
            map_screen.show_feedback(error)
        else:
            self.apply_construction(production_actions.queue_construction, province, building,
                                    feedback=f"Queued {building}")

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self.build_press = None
        for button in map_input.mouse_buttons_for_map_panning():
            self.map_screen.camera.finish_pan_drag(button)

    def draw_background(self, surface):
        # Show the industry overlay while this panel draws without changing the map's own view.
        previous_mode = self.map_screen.secondary_mode
        self.map_screen.secondary_mode = "ECONOMY"
        try:
            super().draw_background(surface)
        finally:
            self.map_screen.secondary_mode = previous_mode

    def _draw_block(self, surface, y, title, color, right_text, line, detail):
        font_large = fonts.get("normal")
        font_small = fonts.get("tiny")
        row_rect = pygame.Rect(self.panel_rect.x + PAD, y, self.panel_rect.width - 2 * PAD, ROW_HEIGHT)
        style = ECONOMY_PANEL_STYLES["resource"]
        ui_elements.draw_pixel_panel(surface, row_rect, style["color"], (100, 100, 100),
                                     border_width=1, gradient_strength=style["gradient_strength"])
        inner_width = row_rect.width - 2 * ROW_TEXT_PAD
        x = row_rect.x + ROW_TEXT_PAD
        y = row_rect.y + ROW_TEXT_PAD
        surface.blit(font_large.render(title, True, color), (x, y))
        if right_text:
            right = font_large.render(right_text, True, c.UI_TEXT_LIGHT)
            surface.blit(right, right.get_rect(topright=(row_rect.right - ROW_TEXT_PAD, y)))
        y += font_large.get_linesize()
        surface.blit(font_small.render(fit_text(line, font_small, inner_width), True, c.UI_TEXT_LIGHT), (x, y))
        y += font_small.get_linesize()
        for text in wrap_text(detail, font_small, inner_width, max_lines=DETAIL_MAX_LINES, ellipsis="..."):
            surface.blit(font_small.render(text, True, c.UI_TEXT_MUTED), (x, y))
            y += font_small.get_linesize()

    def additional_draw(self, surface):
        if not self.map_screen or self.econ_cache is None: return
        manpower = self.econ_cache["manpower"]
        industry = self.econ_cache["industry"]

        self._draw_block(surface, ROW_START_Y, f"Manpower: {format_amount(self.map_screen.player_manpower)}",
                         c.COLOR_RESOURCE_MANPOWER, f"{format_amount(manpower['total'], signed=True)}/day",
                         f"Per province: {c.MANPOWER_PER_PROVINCE}/day, {c.NON_CORE_MANPOWER_SHARE:.0%} without a core",
                         income_detail_text(manpower))
        construction = industry["available_civilian"] * c.CONSTRUCTION_PER_FACTORY
        self._draw_block(surface, ROW_START_Y + ROW_STEP_Y,
                         f"Factories: {industry['civilian']} civilian, {industry['military']} military",
                         c.COLOR_RESOURCE_CIVILIAN, "",
                         f"Civilian: {industry['available_civilian']} available, {industry['consumer_goods']} consumer goods"
                         f"   |   Build points: {construction}/day",
                         f"Military on production lines: {industry['assigned_military']}"
                         f"   |   Idle: {industry['military'] - industry['assigned_military']}")

        font_small = fonts.get("small")
        damage_txt = font_small.render(self.conscription_damage_caption, True, self.conscription_damage_color)
        surface.blit(damage_txt, damage_txt.get_rect(midleft=(
            self.conscription_slider.rect.right + SLIDER_SIDE_CAPTION_GAP,
            self.conscription_slider.rect.centery)))
        self.draw_construction(surface)

    def draw_construction(self, surface):
        font = fonts.get("small")
        title = fonts.get("heading2").render("Construction", True, c.UI_TEXT_BRIGHT)
        surface.blit(title, (PAD, CONSTRUCTION_Y))
        hint = f"Click a province to build {self.build_tool.lower()}." if self.build_tool else "Choose a build tool."
        hint_text = fonts.get("tiny").render(hint, True, c.UI_TEXT_MUTED)
        surface.blit(hint_text, hint_text.get_rect(midleft=(PAD + title.get_width() + 10,
                                                           CONSTRUCTION_Y + title.get_height() // 2)))
        for label, x in (("Location", LOCATION_X), ("Task", TASK_X), ("Factories", FACTORIES_X - 24),
                         ("Priority", PRIORITY_X), ("Build", TOOL_X + 4)):
            surface.blit(font.render(label, True, c.UI_TEXT_LIGHT), (x, QUEUE_HEADER_Y))

        pygame.draw.rect(surface, c.HUD_PANEL_BG, QUEUE_RECT)
        with ui_bars.clip_scroll_region(surface, QUEUE_RECT):
            if not self.queue_rows:
                label = font.render("No projects queued", True, c.UI_TEXT_MUTED)
                surface.blit(label, (LOCATION_X, QUEUE_RECT.top + 9))
            for y, project, factories in self.queue_rows:
                row = pygame.Rect(QUEUE_RECT.x, y, QUEUE_RECT.width, QUEUE_ROW_HEIGHT)
                pygame.draw.line(surface, c.HUD_PANEL_BORDER, row.bottomleft, (row.right - 1, row.bottom))
                building = project["building"]
                image = building_icon(building, 18)
                if image is not None:
                    surface.blit(image, image.get_rect(center=(TASK_X + 9, y + 13)))
                label = fit_text(building, font, FACTORIES_X - TASK_X - 56)
                surface.blit(font.render(label, True, c.UI_TEXT_BRIGHT), (TASK_X + 23, y + 5))
                count = font.render(f"{factories}/{c.MAX_FACTORIES_PER_PROJECT}", True, c.UI_TEXT_LIGHT)
                surface.blit(count, count.get_rect(midtop=(FACTORIES_X, y + 5)))
                cost = queries.get_building_cost(building, self.map_screen)
                progress = project["progress"] / cost if cost else 1.0
                progress_rect = pygame.Rect(TASK_X, y + 25, PRIORITY_X - TASK_X - 9, 11)
                ui_elements.draw_progress_bar(surface, progress_rect, progress)
        self.draw_list_scrollbar(surface, QUEUE_RECT.right + 4, QUEUE_RECT.top, QUEUE_RECT.height, SCROLLBAR_WIDTH)

    def draw(self, surface):
        super().draw(surface)
        if self.econ_cache is None or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        tool = next((name for name, button in self.build_buttons.items() if button.rect.collidepoint(pos)), None)
        if tool:
            text = f"Build {tool}"
        elif self.build_tool and self.over_map(pos):
            _, building, error = self.placement_target(pos)
            text = error or f"Build {building}"
        else:
            return
        tooltip.draw_text_tooltip(surface, (fonts.get("small").render(text, True, c.UI_TEXT_BRIGHT),), pos)
