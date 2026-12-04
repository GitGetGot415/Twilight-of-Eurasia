import pygame
import data.constants as c
from data import queries
from ui.rendering.font_manager import fonts
from ui.bars import ui_bars
from ui.widgets import text_utils
from ui.widgets import ui_elements
from ui.background_styles import PRODUCTION_QUEUE_STYLES

# ==========================================
# LAYOUT
# ==========================================

# How fast the mouse wheel scrolls the read-only map queue overlay
MAP_QUEUE_SCROLL_STEP = c.SCROLL_STEP

ROW_STEP_Y = 35
ROW_NAME_MAX_CHARS = 13

PANEL_BORDER_COLOR = c.HUD_PANEL_BORDER
QUEUE_TEXT_COLOR = (255, 200, 50)
MUTED_TEXT_COLOR = (150, 150, 150)

# Long-winded item names shortened so they fit a queue column.
NAME_ABBREVIATIONS = {"Chadian ": "", "Synthetic ": "Syn. "}


def _short_name(name, is_unit):
    for old, new in NAME_ABBREVIATIONS.items():
        name = name.replace(old, new)
    name = queries.get_condensed_unit_name(name) if is_unit else queries.get_condensed_building_name(name)
    return text_utils.truncate_chars(name, ROW_NAME_MAX_CHARS)


def project_text(project, context):
    """A construction project as "<short name> 40%"."""
    cost = queries.get_building_cost(project["building"], context)
    percent = int(100 * project["progress"] / cost) if cost else 100
    return f"{_short_name(project['building'], False)} {percent}%"


def administration_text(order):
    """A coring order as "<name> (Nt)"."""
    return f"{_short_name(order['item_name'], False)} ({order['turns_remaining']}t)"


def deployment_text(item):
    """A unit in training as "<short name> (Nd)"."""
    return f"{_short_name(item['unit'], True)} ({item['days_left']}d)"


def draw_map_queue_overlay(surface, target_province, map_screen, panel_rect):
    """Draws a read-only split queue in `panel_rect` of the map's docked panel:
    what the owner is building here (projects and coring orders) and the units
    training here."""
    country = map_screen.world.nation_data.get(target_province.get("owner"), {})
    here = target_province["id"]
    b_queue = [project_text(project, map_screen) for project in country.get("construction", [])
               if project["province"] == here]
    b_queue += [administration_text(order) for order in target_province.get("building_queue", [])]
    u_queue = [deployment_text(item) for item in country.get("deployments", []) if item["province"] == here]

    # --- FOG OF WAR VISIBILITY CHECK ---
    is_visible = queries.is_province_visible(map_screen, target_province["id"])

    style = PRODUCTION_QUEUE_STYLES["map"]
    ui_elements.draw_pixel_panel(surface, panel_rect, style["color"], PANEL_BORDER_COLOR,
                                 gradient_strength=style["gradient_strength"])
    pygame.draw.line(surface, PANEL_BORDER_COLOR, (panel_rect.centerx, panel_rect.y), (panel_rect.centerx, panel_rect.bottom), 2)

    font = fonts.get("normal")
    small_font = fonts.get("tiny")

    columns = ((b_queue, panel_rect.x + 10), (u_queue, panel_rect.centerx + 10))

    surface.blit(font.render("Buildings", True, (255, 255, 255)), (columns[0][1], panel_rect.y + 10))
    surface.blit(font.render("Units", True, (255, 255, 255)), (columns[1][1], panel_rect.y + 10))

    # If the province is hidden by fog, draw the hidden text under both columns and stop
    if not is_visible:
        if map_screen is not None:
            map_screen.scroll_state("queue").content_rect = None
        hidden_txt = small_font.render("(Hidden by Fog of War)", True, MUTED_TEXT_COLOR)
        for _queue, start_x in columns:
            surface.blit(hidden_txt, (start_x, panel_rect.y + 40))
        return

    # --- SCROLLABLE BODY ---
    # A queue can hold more entries than the (height-capped) panel can show at
    # once, so the body is clipped and scrolled with the mouse wheel instead
    # of truncating with a "+N more..." line.
    body_rect = pygame.Rect(panel_rect.x, panel_rect.y + 35, panel_rect.width, panel_rect.bottom - (panel_rect.y + 35))
    body_top = body_rect.y

    scroll_offset = 0
    if map_screen is not None:
        map_screen.scroll_state("queue").content_rect = body_rect
        scroll_max = getattr(map_screen, 'queue_scroll_max', 0)
        scroll_offset = max(0, min(map_screen.scroll_state("queue").value, scroll_max))

    content_bottom = body_top
    scroll_max = getattr(map_screen, 'queue_scroll_max', 0) if map_screen is not None else 0
    with ui_bars.clip_scroll_region(surface, body_rect,
                                    draw_top=scroll_offset != 0, draw_bottom=scroll_offset < scroll_max):
        for queue_list, start_x in columns:
            if not queue_list:
                surface.blit(font.render("(Queue Empty)", True, MUTED_TEXT_COLOR), (start_x, body_top - scroll_offset))
                continue

            for i, item in enumerate(queue_list):
                y_pos = body_top - scroll_offset + (i * ROW_STEP_Y)
                surface.blit(small_font.render(item, True, QUEUE_TEXT_COLOR), (start_x, y_pos))

            content_bottom = max(content_bottom, body_top + len(queue_list) * ROW_STEP_Y)

    if map_screen is not None:
        content_height = content_bottom - body_top
        map_screen.queue_scroll_max = max(0, content_height - body_rect.height)
        map_screen.scroll_state("queue").value = min(scroll_offset, map_screen.queue_scroll_max)
