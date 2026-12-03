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

# --- Interactive queue box at the top of the Production panel ---
QUEUE_HEADER_HEIGHT = 34
CANCEL_BOX_MARGIN = 10

# --- Shared row metrics for both panels ---
ROW_STEP_Y = 35
ROW_NAME_MAX_CHARS = 13
CANCEL_BOX_SIZE = 25

PANEL_BORDER_COLOR = c.HUD_PANEL_BORDER
QUEUE_TEXT_COLOR = (255, 200, 50)
MUTED_TEXT_COLOR = (150, 150, 150)
CANCEL_BOX_COLOR = (150, 0, 0)

# Long-winded item names shortened so they fit a queue column.
NAME_ABBREVIATIONS = {"Chadian ": "", "Synthetic ": "Syn. "}


def get_queue_entry_text(item):
    """Renders one queue row as "<short name> (Nt)".

    Both queue panels (the interactive one on the Production screen and the
    read-only one on the map) show the exact same string, so the abbreviating,
    truncating and turn lookup all happen here once.
    """
    raw_name = item.get("unit_type", item.get("item_name", "Unknown Order"))
    for old, new in NAME_ABBREVIATIONS.items():
        raw_name = raw_name.replace(old, new)

    if "unit_type" in item:
        raw_name = queries.get_condensed_unit_name(raw_name)
    else:
        raw_name = queries.get_condensed_building_name(raw_name)

    raw_name = text_utils.truncate_chars(raw_name, ROW_NAME_MAX_CHARS)

    turns = item["turns_remaining"]
    return f"{raw_name} ({turns}t)"


def draw_cancel_box(surface, font, x, y):
    """Draws the red "X" cancel square and returns its rect for hit-testing."""
    rect = pygame.Rect(x, y, CANCEL_BOX_SIZE, CANCEL_BOX_SIZE)
    ui_elements.draw_pixel_button(surface, rect, CANCEL_BOX_COLOR)
    label = font.render("X", True, (255, 255, 255))
    surface.blit(label, label.get_rect(center=rect.center))
    return rect


def queue_rows_shown(panel_rect):
    """How many rows of each queue fit in the Production panel's queue box."""
    return max(1, (panel_rect.height - QUEUE_HEADER_HEIGHT) // ROW_STEP_Y)


def draw_recruitment_overlay(surface, target_province, panel_rect, first_row=0):
    """Draws the separated building and unit queues in panel_rect, from row
    first_row on, and returns the cancel boxes as (rect, index, queue type)."""
    cancel_buttons = []

    style = PRODUCTION_QUEUE_STYLES["production"]
    ui_elements.draw_pixel_panel(surface, panel_rect, style["color"], PANEL_BORDER_COLOR,
                                 gradient_strength=style["gradient_strength"])
    split_x = panel_rect.centerx
    pygame.draw.line(surface, PANEL_BORDER_COLOR, (split_x, panel_rect.y), (split_x, panel_rect.bottom), 2)

    font = fonts.get("heading2")
    small_font = fonts.get("button")
    rows = queue_rows_shown(panel_rect)

    def render_half(title, queue_list, q_type, start_x, end_x):
        # The count shows how much of a long queue the wheel scrolls through.
        surface.blit(font.render(f"{title} ({len(queue_list)})", True, (255, 255, 255)),
                     (start_x, panel_rect.y + 6))
        for i in range(first_row, min(len(queue_list), first_row + rows)):
            y_pos = panel_rect.y + QUEUE_HEADER_HEIGHT + (i - first_row) * ROW_STEP_Y
            surface.blit(small_font.render(get_queue_entry_text(queue_list[i]), True, QUEUE_TEXT_COLOR), (start_x, y_pos))
            box_x = end_x - CANCEL_BOX_MARGIN - CANCEL_BOX_SIZE
            cancel_buttons.append((draw_cancel_box(surface, small_font, box_x, y_pos), i, q_type))

    render_half("Buildings", target_province.get("building_queue", []), "building",
                panel_rect.x + 10, split_x)
    render_half("Units", target_province.get("unit_queue", []), "unit", split_x + 10, panel_rect.right)

    return cancel_buttons


def draw_map_queue_overlay(surface, target_province, map_screen, panel_rect):
    """Draws a read-only split queue in `panel_rect` of the map's docked panel."""
    b_queue = target_province.get("building_queue", [])
    u_queue = target_province.get("unit_queue", [])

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
                surface.blit(small_font.render(get_queue_entry_text(item), True, QUEUE_TEXT_COLOR), (start_x, y_pos))

            content_bottom = max(content_bottom, body_top + len(queue_list) * ROW_STEP_Y)

    if map_screen is not None:
        content_height = content_bottom - body_top
        map_screen.queue_scroll_max = max(0, content_height - body_rect.height)
        map_screen.scroll_state("queue").value = min(scroll_offset, map_screen.queue_scroll_max)
