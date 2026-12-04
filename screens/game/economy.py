import pygame
from ui.navigation.screen import DockedPanelScreen
import data.constants as c
from ui.widgets.ui_elements import Slider
from ui.widgets.text_utils import fit_text, wrap_text
from ui.rendering.font_manager import fonts
from data import queries
from ui.background_styles import ECONOMY_PANEL_STYLES
from ui.widgets import ui_elements


# ==========================================
# LAYOUT
# ==========================================

# The panel docked on the left of the map (DockedPanelScreen).
PANEL_WIDTH = 480
PAD = DockedPanelScreen.PAD

# Blocks: manpower, then factories
ROW_START_Y = DockedPanelScreen.CONTENT_TOP
ROW_STEP_Y = 116
ROW_HEIGHT = 108
ROW_TEXT_PAD = 8
DETAIL_MAX_LINES = 2

# The conscription slider below the blocks
SLIDER_WIDTH = 300
CONSCRIPTION_SLIDER_Y = ROW_START_Y + 2 * ROW_STEP_Y + 30
SLIDER_SIDE_CAPTION_GAP = 12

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
    return "Details -> " + "  |  ".join(parts)


class Economy_Screen(DockedPanelScreen):
    STATE = "ECONOMY"
    MENU_BUTTON = "btn_gp_econ"
    PANEL_WIDTH = PANEL_WIDTH
    PANEL_TITLE = "National Economy"

    def __init__(self):
        super().__init__()
        self.econ_cache = None

    def on_enter(self, app, previous):
        self.start_economy(app.states["MAP"])

    def start_economy(self, map_ref):
        self.open_panel(map_ref)
        self.refresh_ui()

    def refresh_ui(self):
        close = self.make_close_button()
        self.elements = [close]

        p_data = self.map_screen.world.nation_data.get(self.map_screen.session.player_country)
        if p_data is None:
            return
        conscription = Slider(self.panel_rect.x + PAD, CONSCRIPTION_SLIDER_Y, SLIDER_WIDTH,
                              "Conscription (Keep Manpower %)", queries.get_conscription_rate(p_data),
                              self.set_conscription, click_track=True)
        self.conscription_slider = conscription
        self.elements.append(conscription)
        self.refresh_economy_preview()

    def refresh_economy_preview(self):
        """Cache income and the slider caption when economy inputs change."""
        country = self.map_screen.world.nation_data[self.map_screen.session.player_country]
        self.econ_cache = queries.get_economy_projections(
            self.map_screen.session.player_country, self.map_screen.world.map_data, self.map_screen.world.nation_data,
            context=self.map_screen)
        bonus = queries.get_conscription_damage_bonus(country)
        self.conscription_damage_caption = f"dmg modifier: +{bonus:.2%}"
        self.conscription_damage_color = conscription_damage_color(bonus)

    def set_conscription(self, val):
        if not self.map_screen: return
        if not queries.valid_slider_rate(val): return
        self.map_screen.world.nation_data[self.map_screen.session.player_country]["conscription_slider"] = val
        self.refresh_economy_preview()
        self.map_screen.invalidate_map_presentation_cache()

    def _draw_block(self, surface, y, title, color, right_text, line, detail):
        font_large = fonts.get("heading2")
        font_med = fonts.get("normal")
        font_small = fonts.get("small")
        row_rect = pygame.Rect(self.panel_rect.x + PAD, y, self.panel_rect.width - 2 * PAD, ROW_HEIGHT)
        style = ECONOMY_PANEL_STYLES["resource"]
        ui_elements.draw_pixel_panel(surface, row_rect, style["color"], (100, 100, 100),
                                     border_width=1, gradient_strength=style["gradient_strength"])
        inner_width = row_rect.width - 2 * ROW_TEXT_PAD
        x = row_rect.x + ROW_TEXT_PAD
        y = row_rect.y + ROW_TEXT_PAD
        surface.blit(font_large.render(title, True, color), (x, y))
        right = font_large.render(right_text, True, c.UI_TEXT_LIGHT)
        surface.blit(right, right.get_rect(topright=(row_rect.right - ROW_TEXT_PAD, y)))
        y += font_large.get_linesize()
        surface.blit(font_med.render(fit_text(line, font_med, inner_width), True, c.UI_TEXT_LIGHT), (x, y))
        y += font_med.get_linesize() + 2
        for text in wrap_text(detail, font_small, inner_width, max_lines=DETAIL_MAX_LINES, ellipsis="..."):
            surface.blit(font_small.render(text, True, c.UI_TEXT_MUTED), (x, y))
            y += font_small.get_linesize()

    def additional_draw(self, surface):
        if not self.map_screen or self.econ_cache is None: return
        manpower = self.econ_cache["manpower"]
        industry = self.econ_cache["industry"]

        self._draw_block(surface, ROW_START_Y, f"Manpower: {format_amount(self.map_screen.player_manpower)}",
                         c.COLOR_RESOURCE_MANPOWER, f"{format_amount(manpower['total'], signed=True)}/day",
                         f"Each province adds {c.MANPOWER_PER_PROVINCE} a day, a non-core one "
                         f"{c.NON_CORE_MANPOWER_SHARE:.0%} of that.",
                         income_detail_text(manpower))
        construction = industry["available_civilian"] * c.CONSTRUCTION_PER_FACTORY
        self._draw_block(surface, ROW_START_Y + ROW_STEP_Y,
                         f"Factories: {industry['civilian']} civilian, {industry['military']} military",
                         c.COLOR_RESOURCE_CIVILIAN, "",
                         f"Consumer goods: {industry['consumer_goods']}   |   Construction: {construction}/day",
                         f"Military factories on production lines: {industry['assigned_military']}"
                         f"   |   Idle: {industry['military'] - industry['assigned_military']}")

        font_small = fonts.get("small")
        damage_txt = font_small.render(self.conscription_damage_caption, True, self.conscription_damage_color)
        surface.blit(damage_txt, damage_txt.get_rect(midleft=(
            self.conscription_slider.rect.right + SLIDER_SIDE_CAPTION_GAP,
            self.conscription_slider.rect.centery)))
