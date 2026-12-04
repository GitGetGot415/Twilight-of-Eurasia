import pygame
from ui.navigation.screen import DockedPanelScreen
import data.constants as c
from ui.widgets.ui_elements import Button, Slider
from ui.widgets.text_utils import fit_text, wrap_text
from data import queries
from map_logic.actions import production_actions
from ui.background_styles import ECONOMY_PANEL_STYLES
from ui.bars import ui_bars
from ui.camera import camera_handler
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
CIVS_ASSIGNED_X = QUEUE_RECT.right - 104
PRIORITY_X = QUEUE_RECT.right - 67
LOCATION_SIZE = (120, 28)
ACTION_SIZE = (28, 28)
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


class Economy_Screen(MapPlacement, DockedPanelScreen):
    STATE = "ECONOMY"
    MENU_BUTTON = "btn_gp_econ"
    PANEL_WIDTH = PANEL_WIDTH
    PANEL_TITLE = "Construction"

    def __init__(self):
        super().__init__()
        self.econ_cache = None
        self.placement_item = None
        self.placement_press = None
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
        self.placement_item = None
        self.placement_press = None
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
            province_id = project["province"]
            province = self.map_screen.world.id_to_province.get(province_id)
            location_key = "state" if project["building"] in c.FACTORY_BUILDINGS else "city"
            location = (province or {}).get(location_key) or f"Province #{province_id}"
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
        self.placement_item = None if self.placement_item == tool else tool
        for name, button in self.build_buttons.items():
            button.is_selected = name == self.placement_item
        self.placement_press = None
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
        """(province, building, error, what a click there builds)."""
        map_screen = self.map_screen
        factory = self.placement_item in c.FACTORY_BUILDINGS
        if factory:
            province = factory_map.for_map(map_screen).province_at(map_screen, position, self.panel_rect.right)
        else:
            province = queries.get_clicked_province(position, map_screen)
        if province is None or (factory and queries.is_water_province(province)):
            return None, None, "Choose a state." if factory else "Choose a land province.", ""
        site = queries.get_factory_site(map_screen, province) if factory else None
        hidden = site is not None and not queries.is_province_visible(map_screen, site["id"])
        key = (province["id"], self.placement_item, hidden)
        if self.placement_preview is None or self.placement_preview[0] != key:
            building = self.placement_item
            if building == FORT_TOOL:
                building = (queries.next_fort(province) if province.get("owner") == self.country_id
                            else "Fort Lvl 1")
            if hidden:
                error = "Factory details hidden by fog of war."
            elif factory and province.get("state") and site is None:
                error = "This state has no factory site."
            elif building:
                error = queries.construction_error(map_screen, self.country_id, province, building)
            else:
                error = "This fort is already at its maximum level."
            text = ""
            if not error:
                text = f"Queue {building.lower()} in {site['state']}" if factory else f"Build {building}"
            self.placement_preview = (key, building, error, text)
        _, building, error, text = self.placement_preview
        return province, building, error, text

    def handle_events(self, events):
        if self.live_content_busy:
            super().handle_events(events)
            return
        for event in events:
            if self.done:
                return
            if ((event.type != pygame.MOUSEWHEEL or QUEUE_SCROLL_RECT.collidepoint(pygame.mouse.get_pos()))
                    and self.handle_list_scroll(event, speed=QUEUE_ROW_HEIGHT)):
                continue
            super().handle_events([event])

    def refresh_live_contents(self):
        if self.country_id in self.map_screen.world.nation_data:
            self.refresh_economy_preview()
        self.placement_preview = None
        self.refresh_ui()

    def place_at(self, position):
        province, building, error, _text = self.placement_target(position)
        if error:
            self.map_screen.show_feedback(error)
        else:
            feedback = f"Queued {building}"
            if building in c.FACTORY_BUILDINGS:
                feedback = f"Queued {building.lower()} in {province['state']}"
            self.apply_construction(production_actions.queue_construction, province, building, feedback=feedback)

    def draw_background(self, surface):
        # Factory tools show the state layer. The fort tool uses the province view.
        map_screen = self.map_screen
        previous_mode = map_screen.secondary_mode
        previous_left, previous_top = map_screen.economy_map_left, map_screen.economy_map_top
        map_screen.secondary_mode = "FORTS" if self.placement_item == FORT_TOOL else "ECONOMY"
        map_screen.economy_map_left = self.panel_rect.right
        map_screen.economy_map_top = self.HUD_RECT.bottom
        try:
            super().draw_background(surface)
        finally:
            map_screen.secondary_mode = previous_mode
            map_screen.economy_map_left, map_screen.economy_map_top = previous_left, previous_top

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
        if not self.placement_item:
            hint = "Choose a build tool."
        elif self.placement_item == FORT_TOOL:
            hint = "Click a province to build a fort."
        else:
            hint = "Click a state to queue a factory."
        hint_text = fonts.get("tiny").render(hint, True, c.UI_TEXT_MUTED)
        surface.blit(hint_text, hint_text.get_rect(midleft=(PAD + title.get_width() + 10,
                                                           CONSTRUCTION_Y + title.get_height() // 2)))
        for label, x in (("Location", LOCATION_X), ("Task", TASK_X), ("Priority", PRIORITY_X), ("Build", TOOL_X + 4)):
            surface.blit(font.render(label, True, c.UI_TEXT_LIGHT), (x, QUEUE_HEADER_Y))
        assigned = fonts.get("tiny").render("Civs assigned", True, c.UI_TEXT_LIGHT)
        surface.blit(assigned, assigned.get_rect(topright=(PRIORITY_X - 6, QUEUE_HEADER_Y + 1)))

        pygame.draw.rect(surface, c.HUD_PANEL_BG, QUEUE_RECT)
        with ui_bars.clip_scroll_region(surface, QUEUE_RECT):
            if not self.queue_rows:
                label = font.render("No projects queued", True, c.UI_TEXT_MUTED)
                surface.blit(label, (LOCATION_X, QUEUE_RECT.top + 9))
            for y, project, assigned_civs in self.queue_rows:
                row = pygame.Rect(QUEUE_RECT.x, y, QUEUE_RECT.width, QUEUE_ROW_HEIGHT)
                pygame.draw.line(surface, c.HUD_PANEL_BORDER, row.bottomleft, (row.right - 1, row.bottom))
                building = project["building"]
                image = building_icon(building, 18)
                if image is not None:
                    surface.blit(image, image.get_rect(center=(TASK_X + 9, y + 13)))
                label = fit_text(building, font, CIVS_ASSIGNED_X - TASK_X - 56)
                surface.blit(font.render(label, True, c.UI_TEXT_BRIGHT), (TASK_X + 23, y + 5))
                count = font.render(f"{assigned_civs}/{c.MAX_FACTORIES_PER_PROJECT}", True, c.UI_TEXT_LIGHT)
                surface.blit(count, count.get_rect(midtop=(CIVS_ASSIGNED_X, y + 5)))
                cost = queries.get_building_cost(building, self.map_screen)
                progress = project["progress"] / cost if cost else 1.0
                progress_rect = pygame.Rect(TASK_X, y + 25, PRIORITY_X - TASK_X - 9, 11)
                ui_elements.draw_progress_bar(surface, progress_rect, progress)
        self.draw_list_scrollbar(surface, QUEUE_RECT.right + 4, QUEUE_RECT.top, QUEUE_RECT.height, SCROLLBAR_WIDTH)

    def draw(self, surface):
        super().draw(surface)
        if self.live_content_busy or self.map_screen.session.thread_error:
            return
        if self.econ_cache is None or not pygame.mouse.get_focused():
            return
        pos = pygame.mouse.get_pos()
        tool = next((name for name, button in self.build_buttons.items() if button.rect.collidepoint(pos)), None)
        if tool:
            lines = [f"Build {tool}"]
        elif not self.over_map(pos):
            return
        elif self.placement_item == FORT_TOOL:
            _, _, error, text = self.placement_target(pos)
            lines = [error or text]
        elif self.placement_item in c.FACTORY_BUILDINGS:
            province, _, error, text = self.placement_target(pos)
            lines = factory_map.tooltip_lines(self.map_screen, province, check_buildability=False) if province else []
            if (preview := error or text) and preview not in lines:
                lines.append(preview)
        else:
            province = factory_map.for_map(self.map_screen).province_at(self.map_screen, pos, self.panel_rect.right)
            lines = factory_map.tooltip_lines(self.map_screen, province) if province else []
        font = fonts.get("small")
        tooltip.draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_BRIGHT) for line in lines], pos)
