import pygame
from ui.navigation.screen import DockedPanelScreen
import data.constants as c
from ui.widgets.ui_elements import Button
from ui.widgets.text_utils import wrap_text
from data import queries
from map_logic.actions import production_actions
from ui.background_styles import ECONOMY_PANEL_STYLES
from ui.widgets import scrolling
from ui.navigation.map_placement import MapPlacement
from ui.information import tooltip
from ui.rendering import factory_map, symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements


# ==========================================
# LAYOUT
# ==========================================

# The panel docked on the left of the map (DockedPanelScreen).
PANEL_WIDTH = 500
PAD = DockedPanelScreen.PAD

# Blocks: manpower, then factories. A block is at least BLOCK_HEIGHT tall and
# grows when its text wraps; the construction queue starts under them.
ROW_START_Y = DockedPanelScreen.CONTENT_TOP
BLOCK_HEIGHT = 70
BLOCK_GAP = 6
ROW_TEXT_PAD = 5

# Construction queue and the build tools beside it. Its rows are at least
# QUEUE_ROW_HEIGHT tall, all as tall as the longest wrapped task name needs.
QUEUE_ROW_HEIGHT = 42
TOOL_SIZE = 38
TOOL_X = PANEL_WIDTH - PAD - TOOL_SIZE
SCROLLBAR_WIDTH = 10
QUEUE_X = PAD
QUEUE_WIDTH = TOOL_X - 2 * PAD - SCROLLBAR_WIDTH - 4
LOCATION_X = QUEUE_X + 5
TASK_X = LOCATION_X + 127
CIVS_ASSIGNED_X = QUEUE_X + QUEUE_WIDTH - 104
PRIORITY_X = QUEUE_X + QUEUE_WIDTH - 67
TASK_NAME_X = TASK_X + 23
TASK_NAME_WIDTH = CIVS_ASSIGNED_X - TASK_X - 56
TASK_BAR_HEIGHT = 11
LOCATION_SIZE = (120, 28)
ACTION_SIZE = (28, 28)
BUILD_TOOLS = (
    (c.CIVILIAN_FACTORY, "orange"),
    (c.MILITARY_FACTORY, "red"),
)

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
        name, color = "Civillian Factory", None
    elif building == c.MILITARY_FACTORY:
        name, color = "Military Factory", None
    else:
        name, color = building, None
    return symbol_loader.get_symbol(name, 1, color, fit_size=(size, size))


class EconomyScreen(MapPlacement, DockedPanelScreen):
    STATE = "ECONOMY"
    MENU_BUTTON = "btn_gp_econ"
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
        self.blocks = []
        self._layout(ROW_START_Y)
        self.queue_row_height = QUEUE_ROW_HEIGHT

    def _layout(self, construction_y):
        """Places the construction title, the queue's header and the queue from construction_y down."""
        self.construction_y = construction_y
        self.queue_header_y = construction_y + 29
        top = self.queue_header_y + 24
        self.queue_rect = pygame.Rect(QUEUE_X, top, QUEUE_WIDTH, c.SCREEN_HEIGHT - PAD - top)
        self.queue_scroll_rect = pygame.Rect(QUEUE_X, top, QUEUE_WIDTH + 4 + SCROLLBAR_WIDTH, self.queue_rect.height)
        self.scroll.content_rect = self.queue_rect
        for index, button in enumerate(self.build_buttons.values()):
            button.rect.y = top + index * (TOOL_SIZE + 6)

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
            for index, (building, color) in enumerate(BUILD_TOOLS):
                button = Button(TOOL_X, self.queue_rect.top + index * (TOOL_SIZE + 6), (TOOL_SIZE, TOOL_SIZE),
                                color, building, lambda tool=building: self.select_build_tool(tool),
                                image=building_icon(building, TOOL_SIZE - 10), show_text=False)
                self.build_buttons[building] = button
                self.panel_elements.append(button)
            self.refresh_economy_preview()
        self.refresh_ui()

    def refresh_economy_preview(self):
        """Cache manpower and factory income when economy inputs change."""
        self.econ_cache = queries.get_economy_projections(
            self.country_id, self.map_screen.world.map_data, self.map_screen.world.nation_data,
            context=self.map_screen)

    def refresh_ui(self):
        self.elements = self.panel_elements.copy()
        self.queue_rows = []
        self.blocks = []
        if self.econ_cache is None:
            self._layout(ROW_START_Y)
            return
        manpower = self.econ_cache["manpower"]
        industry = self.econ_cache["industry"]
        construction = industry["available_civilian"] * c.CONSTRUCTION_PER_FACTORY
        y = ROW_START_Y
        for block in ((f"Manpower: {format_amount(self.map_screen.player_manpower)}", c.COLOR_RESOURCE_MANPOWER,
                       f"{format_amount(manpower['total'], signed=True)}/day",
                       f"Population: {c.MANPOWER_DAILY_SHARE:.3%}/day, {c.NON_CORE_MANPOWER_SHARE:.0%} without a core",
                       income_detail_text(manpower)),
                      (f"Factories: {industry['civilian']} civilian, {industry['military']} military",
                       c.COLOR_RESOURCE_CIVILIAN, "",
                       f"Civilian: {industry['available_civilian']} available, {industry['consumer_goods']} consumer goods"
                       f"   |   Build points: {construction}/day",
                       f"Military on production lines: {industry['assigned_military']}"
                       f"   |   Idle: {industry['military'] - industry['assigned_military']}")):
            rect, parts = self._block(y, *block)
            self.blocks.append((rect, parts))
            y = rect.bottom + BLOCK_GAP
        self._layout(y + 8)

        queue = self.projects
        small = fonts.get("small")
        names = [wrap_text(project["building"], small, TASK_NAME_WIDTH) for project in queue]
        self.queue_row_height = max([QUEUE_ROW_HEIGHT] + [len(lines) * small.get_height() + 26 for lines in names])
        queue_rect = self.queue_rect
        self.scroll.limit = min(0, queue_rect.height - len(queue) * self.queue_row_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        country = self.map_screen.world.nation_data.get(self.country_id)
        points = queries.construction_shares(self.econ_cache["industry"]["available_civilian"], queue, country=country)
        rows = self.layout_list_rows(len(queue), self.queue_row_height, queue_rect.top,
                                    cull_top=queue_rect.top, cull_bottom=queue_rect.bottom)
        for index, y in rows:
            project = queue[index]
            self.queue_rows.append((y, project, points[index] // c.CONSTRUCTION_PER_FACTORY, names[index]))
            province_id = project["province"]
            province = self.map_screen.world.id_to_province.get(province_id)
            location = f"Province #{province_id}"
            if province and (project["building"] in c.FACTORY_BUILDINGS or queries.get_victory_points(province)):
                location = province.get("state") or location
            # The button shrinks a long name, then wraps it.
            locate = Button(LOCATION_X, y + 7, LOCATION_SIZE, "grey", location,
                            lambda province=province: self.focus_province(province), font_preset="small")
            locate.fit_text = True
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


    def select_build_tool(self, tool):
        self.placement_item = None if self.placement_item == tool else tool
        for name, button in self.build_buttons.items():
            button.is_selected = name == self.placement_item
        self.placement_press = None

    def change_project(self, action, project):
        index = next((i for i, item in enumerate(self.projects) if item is project), None)
        if index is not None:
            self.apply_construction(action, index)

    def apply_construction(self, action, *args, feedback=None):
        session = self.map_screen.session
        if session.world_busy or session.is_saving:
            return
        try:
            action(self.map_screen, self.country_id, *args)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return
        self.map_screen.invalidate_map_presentation_cache()
        if action is production_actions.prioritize_construction:
            self.scroll.value = 0
        if feedback:
            self.map_screen.show_feedback(feedback)
        self.refresh_ui()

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
            self.apply_construction(production_actions.queue_construction, province, building)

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

    def _block(self, y, title, color, right_text, line, detail):
        """A block from y: its title and figure, then its line and detail, each wrapped to the
        block's width. Returns (rect, [(surface, position)])."""
        font_large, font_small = fonts.get("normal"), fonts.get("tiny")
        width = self.panel_rect.width - 2 * PAD
        x, text_y = self.panel_rect.x + PAD + ROW_TEXT_PAD, y + ROW_TEXT_PAD
        inner_width = width - 2 * ROW_TEXT_PAD
        parts = []
        title_width = inner_width
        if right_text:
            right = font_large.render(right_text, True, c.UI_TEXT_LIGHT)
            parts.append((right, right.get_rect(topright=(x + inner_width, text_y))))
            title_width -= right.get_width() + 8
        for text, font, text_color in ((title, font_large, color), (line, font_small, c.UI_TEXT_LIGHT),
                                       (detail, font_small, c.UI_TEXT_MUTED)):
            width_here = title_width if font is font_large else inner_width
            for row in wrap_text(text, font, width_here):
                parts.append((font.render(row, True, text_color), (x, text_y)))
                text_y += font.get_linesize()
        rect = pygame.Rect(self.panel_rect.x + PAD, y, width, max(BLOCK_HEIGHT, text_y + ROW_TEXT_PAD - y))
        return rect, parts

    def additional_draw(self, surface):
        if not self.map_screen or self.econ_cache is None: return
        style = ECONOMY_PANEL_STYLES["resource"]
        for rect, parts in self.blocks:
            ui_elements.draw_pixel_panel(surface, rect, style["color"], (100, 100, 100),
                                         border_width=1, gradient_strength=style["gradient_strength"])
            surface.blits(parts, doreturn=False)
        self.draw_construction(surface)

    def draw_construction(self, surface):
        font = fonts.get("small")
        title = fonts.get("heading2").render("Construction", True, c.UI_TEXT_BRIGHT)
        surface.blit(title, (PAD, self.construction_y))
        if self.placement_item:
            hint_text = fonts.get("tiny").render("Click a state", True, c.UI_TEXT_MUTED)
            surface.blit(hint_text, hint_text.get_rect(midleft=(PAD + title.get_width() + 10,
                                                               self.construction_y + title.get_height() // 2)))
        for label, x in (("Location", LOCATION_X), ("Task", TASK_X), ("Priority", PRIORITY_X), ("Build", TOOL_X + 4)):
            surface.blit(font.render(label, True, c.UI_TEXT_LIGHT), (x, self.queue_header_y))
        assigned = font.render("Civs", True, c.UI_TEXT_LIGHT)
        surface.blit(assigned, assigned.get_rect(midtop=(CIVS_ASSIGNED_X, self.queue_header_y)))

        queue_rect = self.queue_rect
        pygame.draw.rect(surface, c.HUD_PANEL_BG, queue_rect)
        with scrolling.clip_scroll_region(surface, queue_rect):
            if not self.queue_rows:
                label = font.render("No projects queued", True, c.UI_TEXT_MUTED)
                surface.blit(label, (LOCATION_X, queue_rect.top + 9))
            for y, project, assigned_civs, name_lines in self.queue_rows:
                row = pygame.Rect(queue_rect.x, y, queue_rect.width, self.queue_row_height)
                pygame.draw.line(surface, c.HUD_PANEL_BORDER, row.bottomleft, (row.right - 1, row.bottom))
                building = project["building"]
                image = building_icon(building, 18)
                if image is not None:
                    surface.blit(image, image.get_rect(center=(TASK_X + 9, y + 13)))
                for index, line in enumerate(name_lines):
                    surface.blit(font.render(line, True, c.UI_TEXT_BRIGHT),
                                 (TASK_NAME_X, y + 5 + index * font.get_height()))
                count = font.render(f"{assigned_civs}/{c.MAX_FACTORIES_PER_PROJECT}", True, c.UI_TEXT_LIGHT)
                surface.blit(count, count.get_rect(midtop=(CIVS_ASSIGNED_X, y + 5)))
                cost = queries.get_building_cost(building, self.map_screen)
                progress = project["progress"] / cost if cost else 1.0
                progress_rect = pygame.Rect(TASK_X, row.bottom - 6 - TASK_BAR_HEIGHT, PRIORITY_X - TASK_X - 9,
                                            TASK_BAR_HEIGHT)
                ui_elements.draw_progress_bar(surface, progress_rect, progress)
        self.draw_list_scrollbar(surface, queue_rect.right + 4, queue_rect.top, queue_rect.height, SCROLLBAR_WIDTH)

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error:
            return
        if self.econ_cache is None or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        tool = next((name for name, button in self.build_buttons.items() if button.rect.collidepoint(pos)), None)
        if tool:
            lines = [tool]
        elif not self.over_map(pos):
            return
        else:
            site = factory_map.for_map(self.map_screen).site_at(self.map_screen, pos, self.panel_rect.right)
            lines = factory_map.tooltip_lines(self.map_screen, site, self.placement_item or c.CIVILIAN_FACTORY)
        if not lines:
            return
        font = fonts.get("small")
        tooltip.draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_BRIGHT) for line in lines], pos)
