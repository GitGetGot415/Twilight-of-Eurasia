"""The army bar along the bottom of the map.

Each card gives access to the army's general and symbol. Selecting the whole
army shows its order buttons directly above the cards.
"""

import os

import pygame

import data.constants as c
from data import queries
from data.platform import downloads_dir
from map_logic.actions import unit_actions
from map_logic.system32 import fronts
from ui.background_styles import ARMY_EDITOR_STYLES, ARMY_BUTTON_STYLES
from ui.dialogs import pickers, show_error
from ui.dialogs.list_select_screen import ListSelectScreen
from ui.information import tooltip
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.panels import dock
from ui.panels.army_order_editor import ArmyOrderEditor
from ui.widgets.ui_elements import process_text_input
from ui.widgets import ui_elements

from ui.navigation import screen_runner
from ui.navigation.modal_screen import ModalScreen


BAR_BG = c.HUD_PANEL_BG
#: The bar is centred along the bottom of the map, left of the map modes.
BAR_GAP = 8
BAR_PAD = 4
CARD_WIDTH = 86
CARD_HEIGHT = 104
CARD_STATUS_HEIGHT = 22
CARD_GAP = 5
CARD_FOOTER_HEIGHT = 22
CARD_BUTTON_SIZE = 22
ORDER_BUTTON_SIZE = 32
ORDER_GAP = 6
ORDER_BUTTON_GAP = 4
ORDER_STRIP_PAD = 3
ORDER_ICONS = {"front": "Flag", "offensive": "Attack",
               "area": "Target", "clear_orders": "Eraser"}
CARD_TEXT_COLOR = c.HUD_TEXT_COLOR
RECRUIT_GENERAL = object()
EDIT_GENERAL = object()
GENERAL_NAME_MAX_CHARS = 40
GENERAL_DIALOG_SIZE = (440, 240)
GENERAL_PORTRAIT_PREVIEW_SIZE = 84
CARD_SATURATION = 0.45
CARD_DARKEN = 0.42
CARD_SELECTED_LIGHTEN = 0.18
CARD_BORDER_LIGHTEN = 0.35
EDITOR_BORDER = (125, 175, 240)
EDITOR_WIDTH = 540
EDITOR_MIN_HEIGHT = 390
SYMBOL_TILE_SIZE = 40
SYMBOL_TILE_GAP = 8
SYMBOLS_PER_ROW = 10
SYMBOL_GRID_X = 35
SYMBOL_GRID_Y = 118
SYMBOL_CONTROLS_GAP = 14
ROTATION_BUTTON_X = 180
ROTATION_BUTTON_WIDTH = 56
ROTATION_BUTTON_GAP = 6
FLIP_BUTTON_X = 435
FLIP_BUTTON_WIDTH = 80
CUSTOM_SYMBOL_CHOICE = object()
CUSTOM_DIALOG_WIDTH = 500
CUSTOM_DIALOG_HEIGHT = 440
CUSTOM_CANVAS_PIXEL_SIZE = 14
CUSTOM_CANVAS_SIZE = c.ARMY_CUSTOM_SYMBOL_SIZE * CUSTOM_CANVAS_PIXEL_SIZE
CUSTOM_CANVAS_EMPTY_COLOR = (190, 202, 222)
CUSTOM_CANVAS_GRID_COLOR = (130, 145, 170)
CUSTOM_BRUSHES = (
    ("red", c.ARMY_CUSTOM_SYMBOL_RED, (215, 75, 75)),
    ("black", c.ARMY_CUSTOM_SYMBOL_BLACK, (15, 15, 20)),
    ("erase", c.ARMY_CUSTOM_SYMBOL_EMPTY, (65, 75, 95)),
)


def _blend_color(first, second, second_weight):
    """Return a rounded blend of two RGB colors."""
    return tuple(round(start * (1 - second_weight) + end * second_weight)
                 for start, end in zip(first, second))


def _muted_army_color(color):
    """Keep an army RGB's hue while making it suitable for a dark army card."""
    red, green, blue = queries.normalize_army_symbol_color(color)
    neutral = round((red + green + blue) / 3)
    muted = _blend_color((red, green, blue), (neutral, neutral, neutral),
                          1 - CARD_SATURATION)
    return _blend_color(muted, (0, 0, 0), CARD_DARKEN)


def _card_colors(color, selected):
    """Return muted fill and readable border colors for an army card."""
    muted = _muted_army_color(color)
    fill = (_blend_color(muted, (255, 255, 255), CARD_SELECTED_LIGHTEN)
            if selected else muted)
    return fill, _blend_color(muted, (255, 255, 255), CARD_BORDER_LIGHTEN)


def _editor_rect():
    height = _editor_height()
    return pygame.Rect((c.SCREEN_WIDTH - EDITOR_WIDTH) // 2,
                       (c.SCREEN_HEIGHT - height) // 2,
                       EDITOR_WIDTH, height)


def _editor_state(map_screen):
    state = map_screen.army_editor_state
    if not isinstance(state, dict):
        return None
    army = next((item for item in queries.get_armies(
        map_screen.session.player_country, map_screen.world.nation_data, map_screen.world.map_data)
                 if item.get("id") == state.get("army_id")), None)
    if army is None or army["id"] == c.UNASSIGNED_ARMY_ID:
        map_screen.army_editor_state = None
        return None
    return state


def _open_editor(map_screen, army, on_done=None):
    if army["id"] == c.UNASSIGNED_ARMY_ID:
        return
    map_screen.army_editor_state = {
        "army_id": army["id"],
        "name": army["name"],
        "symbol": army.get("symbol", ""),
        "symbol_color": queries.normalize_army_symbol_color(
            army.get("symbol_color")),
        "symbol_rotation": queries.normalize_army_symbol_rotation(
            army.get("symbol_rotation")),
        "symbol_flipped": queries.normalize_army_symbol_flipped(
            army.get("symbol_flipped")),
        "custom_symbol": queries.normalize_army_custom_symbol(
            army.get("custom_symbol")),
        "color_channel": None,
        "name_active": False,
    }
    screen_runner.run_screen(_ArmyEditorModal(map_screen), on_done, map_screen)


def _name_field_rect(rect):
    return pygame.Rect(rect.x + 70, rect.y + 57, rect.width - 92, 28)


def _symbol_rects(rect):
    choices = [""] + queries.army_symbol_choices() + [CUSTOM_SYMBOL_CHOICE]
    rects = []
    for index, symbol in enumerate(choices):
        row, column = divmod(index, SYMBOLS_PER_ROW)
        rects.append((symbol, pygame.Rect(
            rect.x + SYMBOL_GRID_X + column * (SYMBOL_TILE_SIZE + SYMBOL_TILE_GAP),
            rect.y + SYMBOL_GRID_Y + row * (SYMBOL_TILE_SIZE + SYMBOL_TILE_GAP),
            SYMBOL_TILE_SIZE, SYMBOL_TILE_SIZE)))
    return rects


def _symbol_grid_rows():
    """Return the picker rows, including no-emblem and custom choices."""
    choice_count = len(queries.army_symbol_choices()) + 2
    return (choice_count + SYMBOLS_PER_ROW - 1) // SYMBOLS_PER_ROW


def _color_section_y(rect):
    rows = _symbol_grid_rows()
    grid_height = rows * SYMBOL_TILE_SIZE + (rows - 1) * SYMBOL_TILE_GAP
    return rect.y + SYMBOL_GRID_Y + grid_height + SYMBOL_CONTROLS_GAP


def _sample_rect(rect):
    color_bottom = _color_section_y(rect) + 2 * 33 + 18
    return pygame.Rect(rect.x + 20, color_bottom + 16, 94, 44)


def _rotation_button_rects(rect):
    sample = _sample_rect(rect)
    return [(rotation, pygame.Rect(
        rect.x + ROTATION_BUTTON_X + index * (ROTATION_BUTTON_WIDTH + ROTATION_BUTTON_GAP),
        sample.y + 8, ROTATION_BUTTON_WIDTH, 27))
            for index, rotation in enumerate(c.ARMY_SYMBOL_ROTATIONS)]


def _flip_button_rect(rect):
    sample = _sample_rect(rect)
    return pygame.Rect(rect.x + FLIP_BUTTON_X, sample.y + 8,
                       FLIP_BUTTON_WIDTH, 27)


def _editor_height():
    # Keep Save/Cancel beneath the preview when newly installed emblems add
    # rows to the picker, rather than letting controls overlap or leave view.
    rows = _symbol_grid_rows()
    content_bottom = (SYMBOL_GRID_Y + rows * SYMBOL_TILE_SIZE
                      + (rows - 1) * SYMBOL_TILE_GAP
                      + SYMBOL_CONTROLS_GAP + 2 * 33 + 18 + 16 + 44)
    return max(EDITOR_MIN_HEIGHT, content_bottom + 44)


def _color_bar_rect(rect, channel):
    return pygame.Rect(rect.x + 116, _color_section_y(rect) + channel * 33, 310, 18)


def _set_color_from_position(state, rect, channel, position):
    bar = _color_bar_rect(rect, channel)
    value = round(255 * max(0, min(1, (position[0] - bar.left) / bar.width)))
    state["symbol_color"][channel] = value


def _blank_custom_symbol():
    return [[c.ARMY_CUSTOM_SYMBOL_EMPTY] * c.ARMY_CUSTOM_SYMBOL_SIZE
            for _row in range(c.ARMY_CUSTOM_SYMBOL_SIZE)]


def _custom_symbol_pixels(custom_symbol):
    normalized = queries.normalize_army_custom_symbol(custom_symbol)
    return ([list(row) for row in normalized]
            if normalized else _blank_custom_symbol())


def _custom_symbol_rows(pixels):
    return queries.normalize_army_custom_symbol(["".join(row) for row in pixels])


def _draw_emblem(surface, symbol, custom_symbol, color, rotation, center, size, flipped=False):
    if custom_symbol:
        emblem = symbol_loader.get_custom_army_symbol(
            custom_symbol, size, tuple(queries.normalize_army_symbol_color(color)))
    elif not symbol:
        return
    else:
        key = f"{c.ARMY_SYMBOL_KEY_PREFIX}{symbol}"
        emblem = symbol_loader.get_symbol(key, 1, color=tuple(color),
                                          fit_size=(size, size))
    if emblem:
        rotation = queries.normalize_army_symbol_rotation(rotation)
        flipped = queries.normalize_army_symbol_flipped(flipped)
        emblem = symbol_loader.orient_army_symbol(emblem, rotation, flipped)
        surface.blit(emblem, emblem.get_rect(center=center))


def draw_army_emblem(surface, army, center, size):
    _draw_emblem(surface, army.get("symbol"), army.get("custom_symbol"),
                 queries.normalize_army_symbol_color(army.get("symbol_color")),
                 army.get("symbol_rotation"), center, size,
                 flipped=army.get("symbol_flipped"))


def _save_editor(map_screen):
    state = _editor_state(map_screen)
    if state is None:
        return False
    army = queries.update_army_presentation(
        map_screen.session.player_country, state["army_id"], state["name"],
        state["symbol"], state["symbol_color"], state["symbol_rotation"],
        state["symbol_flipped"], state["custom_symbol"],
        map_screen.world.nation_data,
        map_screen.world.map_data)
    if army is None:
        map_screen.show_feedback("Army names cannot be blank")
        return False
    map_screen.army_editor_state = None
    map_screen.army_custom_symbol_state = None
    _refresh_presentation(map_screen)
    map_screen.show_feedback(f"Updated {army['name']}")
    return True


def _open_custom_symbol_editor(map_screen, editor_state):
    map_screen.army_custom_symbol_state = {
        "army_id": editor_state["army_id"],
        "pixels": _custom_symbol_pixels(editor_state["custom_symbol"]),
        "brush": c.ARMY_CUSTOM_SYMBOL_RED,
    }
    screen_runner.run_screen(_ArmyEditorModal(map_screen, custom=True), map_screen=map_screen)


def _custom_symbol_editor_state(map_screen):
    state = map_screen.army_custom_symbol_state
    editor_state = _editor_state(map_screen)
    if (not isinstance(state, dict) or editor_state is None
            or state.get("army_id") != editor_state["army_id"]):
        map_screen.army_custom_symbol_state = None
        return None
    return state


def _custom_symbol_editor_rect():
    return pygame.Rect((c.SCREEN_WIDTH - CUSTOM_DIALOG_WIDTH) // 2,
                       (c.SCREEN_HEIGHT - CUSTOM_DIALOG_HEIGHT) // 2,
                       CUSTOM_DIALOG_WIDTH, CUSTOM_DIALOG_HEIGHT)


def _custom_canvas_rect(rect):
    return pygame.Rect(rect.x + 20, rect.y + 82, CUSTOM_CANVAS_SIZE, CUSTOM_CANVAS_SIZE)


def _custom_brush_rects(rect):
    return [(name, value, color, pygame.Rect(rect.x + 330, rect.y + 114 + index * 43,
                                               135, 32))
            for index, (name, value, color) in enumerate(CUSTOM_BRUSHES)]


def _set_custom_pixel(custom_state, canvas, position):
    if not canvas.collidepoint(position):
        return False
    column = (position[0] - canvas.x) // CUSTOM_CANVAS_PIXEL_SIZE
    row = (position[1] - canvas.y) // CUSTOM_CANVAS_PIXEL_SIZE
    custom_state["pixels"][row][column] = custom_state["brush"]
    return True


def _apply_custom_symbol(map_screen, custom_state):
    custom_symbol = _custom_symbol_rows(custom_state["pixels"])
    if custom_symbol is None:
        map_screen.show_feedback("Draw at least one red or black pixel")
        return
    editor_state = map_screen.army_editor_state
    editor_state["symbol"] = ""
    editor_state["custom_symbol"] = custom_symbol
    map_screen.army_custom_symbol_state = None


def _handle_custom_symbol_event(map_screen, event, cancel_editor):
    custom_state = _custom_symbol_editor_state(map_screen)
    if custom_state is None:
        return False
    rect = _custom_symbol_editor_rect()
    canvas = _custom_canvas_rect(rect)
    if event.type == pygame.KEYDOWN:
        if event.key == pygame.K_RETURN:
            _apply_custom_symbol(map_screen, custom_state)
        return True
    if event.type == pygame.MOUSEMOTION and event.buttons[0]:
        _set_custom_pixel(custom_state, canvas, event.pos)
        return True
    if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
        return True
    if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
        return False
    if not rect.collidepoint(event.pos):
        return True
    if _set_custom_pixel(custom_state, canvas, event.pos):
        return True
    for _name, value, _color, button in _custom_brush_rects(rect):
        if button.collidepoint(event.pos):
            custom_state["brush"] = value
            return True
    clear = pygame.Rect(rect.x + 330, rect.y + 268, 135, 30)
    if clear.collidepoint(event.pos):
        custom_state["pixels"] = _blank_custom_symbol()
        return True
    cancel = pygame.Rect(rect.right - 120, rect.bottom - 42, 94, 26)
    done = pygame.Rect(rect.right - 224, rect.bottom - 42, 94, 26)
    if cancel.collidepoint(event.pos):
        cancel_editor()
    elif done.collidepoint(event.pos):
        _apply_custom_symbol(map_screen, custom_state)
    return True


def _handle_editor_event(map_screen, event, cancel_editor):
    state = _editor_state(map_screen)
    if state is None:
        return False
    rect = _editor_rect()
    if event.type == pygame.KEYDOWN:
        if event.key == pygame.K_RETURN:
            _save_editor(map_screen)
        elif not state["name_active"]:
            return True
        elif event.key == pygame.K_a and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_GUI):
            state["name"] = ""
        elif event.key == pygame.K_c and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_GUI):
            pickers.copy_to_clipboard(state["name"])
        else:
            state["name"], _ = process_text_input(event, state["name"], max_length=80)
        return True
    if event.type == pygame.MOUSEMOTION and state.get("color_channel") is not None:
        if event.buttons[0]:
            _set_color_from_position(state, rect, state["color_channel"], event.pos)
            return True
        state["color_channel"] = None
        return False
    if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
        state["color_channel"] = None
        # A modal editor owns left-click interaction even when the release is
        # outside its border; otherwise a drag ending over the map can issue
        # an unrelated map action. Middle/right map gestures still pass on.
        return True
    if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
        return False
    state["name_active"] = _name_field_rect(rect).collidepoint(event.pos)
    if state["name_active"]:
        return True
    if not rect.collidepoint(event.pos):
        return True
    close = pygame.Rect(rect.right - 30, rect.y + 10, 18, 18)
    if close.collidepoint(event.pos):
        cancel_editor()
        return True
    for symbol, symbol_rect in _symbol_rects(rect):
        if symbol_rect.collidepoint(event.pos):
            if symbol is CUSTOM_SYMBOL_CHOICE:
                _open_custom_symbol_editor(map_screen, state)
                return True
            state["symbol"] = symbol
            state["custom_symbol"] = None
            return True
    for channel in range(3):
        if _color_bar_rect(rect, channel).inflate(0, 10).collidepoint(event.pos):
            state["color_channel"] = channel
            _set_color_from_position(state, rect, channel, event.pos)
            return True
    for rotation, button in _rotation_button_rects(rect):
        if button.collidepoint(event.pos):
            state["symbol_rotation"] = rotation
            return True
    flip = _flip_button_rect(rect)
    if flip.collidepoint(event.pos):
        state["symbol_flipped"] = not state["symbol_flipped"]
        return True
    save = pygame.Rect(rect.right - 230, rect.bottom - 42, 98, 26)
    cancel = pygame.Rect(rect.right - 122, rect.bottom - 42, 98, 26)
    if save.collidepoint(event.pos):
        _save_editor(map_screen)
    elif cancel.collidepoint(event.pos):
        cancel_editor()
    return True


def _draw_editor(map_screen, surface):
    state = _editor_state(map_screen)
    if state is None:
        return
    rect = _editor_rect()
    title_font, text_font = fonts.get("button"), fonts.get("tiny")
    title = title_font.render("ARMY SYMBOL", True, (235, 245, 255))
    surface.blit(title, (rect.x + 18, rect.y + 11))
    close = pygame.Rect(rect.right - 30, rect.y + 10, 18, 18)
    ui_elements.draw_pixel_button(surface, close, (130, 45, 45))
    x = text_font.render("X", True, (255, 235, 235))
    surface.blit(x, x.get_rect(center=close.center))
    label = text_font.render("Name", True, (205, 220, 240))
    surface.blit(label, (rect.x + 20, rect.y + 66))
    name_box = _name_field_rect(rect)
    style = ARMY_EDITOR_STYLES["name_field"]
    ui_elements.draw_text_box(
        surface, name_box, state["name"], active=state["name_active"], font=text_font, pad_x=7,
        bg_color=style["color"],
        border_color=c.INPUT_BORDER_ACTIVE if state["name_active"] else (110, 155, 215),
        gradient_strength=style["gradient_strength"])
    symbol_label = text_font.render("Map emblem", True, (205, 220, 240))
    surface.blit(symbol_label, (rect.x + 20, rect.y + 98))
    has_custom = bool(state["custom_symbol"])
    for symbol, symbol_rect in _symbol_rects(rect):
        is_custom = symbol is CUSTOM_SYMBOL_CHOICE
        selected = has_custom if is_custom else not has_custom and state["symbol"] == symbol
        ui_elements.draw_pixel_button(surface, symbol_rect, (39, 60, 95), selected=selected)
        if symbol and not is_custom:
            _draw_emblem(surface, symbol, None, state["symbol_color"], state["symbol_rotation"],
                         symbol_rect.center, 26, flipped=state["symbol_flipped"])
        else:
            caption = text_font.render("Custom" if is_custom else "None", True, CARD_TEXT_COLOR)
            surface.blit(caption, caption.get_rect(center=symbol_rect.center))
    component_names = ("Red", "Green", "Blue")
    component_colors = ((215, 75, 75), (75, 205, 105), (80, 140, 230))
    for channel, (name_text, component_color) in enumerate(zip(component_names, component_colors)):
        y = _color_section_y(rect) + channel * 33
        label = text_font.render(name_text, True, component_color)
        surface.blit(label, (rect.x + 20, y + 2))
        bar = _color_bar_rect(rect, channel)
        ratio = state["symbol_color"][channel] / 255
        ui_elements.draw_progress_bar(surface, bar, ratio, component_color,
                                       track_color=(16, 22, 37), border_color=(140, 175, 220))
        value = text_font.render(str(state["symbol_color"][channel]), True, (240, 240, 245))
        surface.blit(value, (bar.right + 10, y + 2))
    sample = _sample_rect(rect)
    style = ARMY_EDITOR_STYLES["emblem_preview"]
    ui_elements.draw_pixel_panel(surface, sample, style["color"], (110, 155, 215), recessed=True,
                                 gradient_strength=style["gradient_strength"])
    _draw_emblem(surface, state["symbol"], state["custom_symbol"], state["symbol_color"],
                 state["symbol_rotation"], sample.center, 32,
                 flipped=state["symbol_flipped"])
    rotation_label = text_font.render("Rotation", True, (205, 220, 240))
    surface.blit(rotation_label, (sample.right + 12, sample.y + 15))
    for rotation, button in _rotation_button_rects(rect):
        selected = state["symbol_rotation"] == rotation
        ui_elements.draw_pixel_button(surface, button, (39, 60, 95), selected=selected)
        label = text_font.render(f"{rotation}", True, (235, 245, 255))
        surface.blit(label, label.get_rect(center=button.center))
    flip = _flip_button_rect(rect)
    ui_elements.draw_pixel_button(surface, flip, (39, 60, 95), selected=state["symbol_flipped"])
    label = text_font.render("Flip", True, (235, 245, 255))
    surface.blit(label, label.get_rect(center=flip.center))
    cancel = pygame.Rect(rect.right - 122, rect.bottom - 42, 98, 26)
    save = pygame.Rect(rect.right - 230, rect.bottom - 42, 98, 26)
    for button, text, color in ((cancel, "Cancel", (84, 100, 130)),
                                (save, "Save", (55, 120, 78))):
        ui_elements.draw_pixel_button(surface, button, color)
        label = text_font.render(text, True, (245, 245, 250))
        surface.blit(label, label.get_rect(center=button.center))


def _draw_custom_symbol_editor(map_screen, surface):
    custom_state = _custom_symbol_editor_state(map_screen)
    if custom_state is None:
        return
    rect = _custom_symbol_editor_rect()
    title_font, text_font = fonts.get("button"), fonts.get("tiny")
    title = title_font.render("DRAW CUSTOM EMBLEM", True, (235, 245, 255))
    surface.blit(title, (rect.x + 18, rect.y + 15))
    instructions = text_font.render("20 x 20 pixels; red, black, or erase", True,
                                    (205, 220, 240))
    surface.blit(instructions, (rect.x + 20, rect.y + 49))
    canvas = _custom_canvas_rect(rect)
    pygame.draw.rect(surface, CUSTOM_CANVAS_EMPTY_COLOR, canvas)
    pixel_colors = {c.ARMY_CUSTOM_SYMBOL_RED: c.DEFAULT_ARMY_SYMBOL_COLOR,
                    c.ARMY_CUSTOM_SYMBOL_BLACK: (0, 0, 0),
                    c.ARMY_CUSTOM_SYMBOL_EMPTY: CUSTOM_CANVAS_EMPTY_COLOR}
    for row, pixels in enumerate(custom_state["pixels"]):
        for column, pixel in enumerate(pixels):
            pixel_rect = pygame.Rect(canvas.x + column * CUSTOM_CANVAS_PIXEL_SIZE,
                                     canvas.y + row * CUSTOM_CANVAS_PIXEL_SIZE,
                                     CUSTOM_CANVAS_PIXEL_SIZE, CUSTOM_CANVAS_PIXEL_SIZE)
            pygame.draw.rect(surface, pixel_colors[pixel], pixel_rect)
            pygame.draw.rect(surface, CUSTOM_CANVAS_GRID_COLOR, pixel_rect, 1)
    pygame.draw.rect(surface, (150, 190, 245), canvas, 2)
    brush_label = text_font.render("Brush", True, (205, 220, 240))
    surface.blit(brush_label, (rect.x + 330, rect.y + 82))
    for name, value, color, button in _custom_brush_rects(rect):
        selected = custom_state["brush"] == value
        pygame.draw.rect(surface, color, button, border_radius=4)
        pygame.draw.rect(surface, (215, 235, 255) if selected else (100, 135, 180),
                         button, 2 if selected else 1, border_radius=4)
        label = text_font.render(name.title(), True,
                                 (245, 245, 250) if value != c.ARMY_CUSTOM_SYMBOL_BLACK
                                 else (230, 230, 235))
        surface.blit(label, label.get_rect(center=button.center))
    clear = pygame.Rect(rect.x + 330, rect.y + 268, 135, 30)
    ui_elements.draw_pixel_button(surface, clear, (72, 84, 110))
    clear_label = text_font.render("Clear", True, (245, 245, 250))
    surface.blit(clear_label, clear_label.get_rect(center=clear.center))
    cancel = pygame.Rect(rect.right - 120, rect.bottom - 42, 94, 26)
    done = pygame.Rect(rect.right - 224, rect.bottom - 42, 94, 26)
    for button, text, color in ((cancel, "Cancel", (84, 100, 130)),
                                (done, "Done", (55, 120, 78))):
        ui_elements.draw_pixel_button(surface, button, color)
        label = text_font.render(text, True, (245, 245, 250))
        surface.blit(label, label.get_rect(center=button.center))


class _ArmyEditorModal(ModalScreen):
    """Give each army editing layer its own input and return to its parent."""
    PANEL_STYLE = ARMY_EDITOR_STYLES["main"]
    PANEL_BORDER = EDITOR_BORDER
    PANEL_BORDER_WIDTH = 2

    def __init__(self, map_screen, *, custom=False):
        rect = _custom_symbol_editor_rect() if custom else _editor_rect()
        super().__init__(map_screen, None, panel_size=rect.size)
        self.OVERLAY_ALPHA = 130 if custom else 105
        self.custom = custom

    @property
    def listening_for(self):
        state = self.map_screen.army_editor_state
        return bool(not self.custom and state and state["name_active"])

    def handle_back_key(self):
        if self.custom:
            self.map_screen.army_custom_symbol_state = None
        else:
            self.map_screen.army_editor_state = None
        self.go_back()

    def handle_events(self, events):
        handle = _handle_custom_symbol_event if self.custom else _handle_editor_event
        for event in events:
            if self.done or (not self.custom and self.map_screen.army_custom_symbol_state is not None):
                return
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                self.handle_back_key()
            else:
                handle(self.map_screen, event, self.handle_back_key)
                self.update()

    def update(self):
        state = _custom_symbol_editor_state if self.custom else _editor_state
        if state(self.map_screen) is None:
            self.finish_exit()

    def draw_body(self, surface):
        draw_editor = _draw_custom_symbol_editor if self.custom else _draw_editor
        draw_editor(self.map_screen, surface)
        self.draw_feedback(surface)


def _visible(map_screen, orders_screen=None):
    """Return whether the army bar may occupy the current map workspace."""
    if orders_screen is not None and getattr(orders_screen, "battle_screen", None) is not None:
        return False
    return (not map_screen.session.selection_mode
            and (map_screen.army_panel_visible_in_orders
                 or not dock.is_open(map_screen))
            and map_screen.session.player_country not in ("None", "Spectator"))


def prepare(map_screen):
    """Cache group membership and the current branch's Unassigned card."""
    country = map_screen.session.player_country
    map_screen.unassigned_army_country = country
    map_screen.unassigned_army_card = queries.get_unassigned_army(
        country, map_screen.world.nation_data, map_screen.world.map_data,
        domain=map_screen.unit_view_filter, context=map_screen)
    map_screen.army_unit_domains = queries.army_unit_domains(country, map_screen.world.map_data, context=map_screen)


def _refresh_presentation(map_screen):
    map_screen.invalidate_map_presentation_cache()


def _armies(map_screen, orders_screen=None):
    if not _visible(map_screen, orders_screen):
        return []
    armies = [army for army in queries.get_armies(map_screen.session.player_country,
                                                 map_screen.world.nation_data, map_screen.world.map_data)
              if map_screen.unit_view_filter in queries.army_roster_domains(army, map_screen.army_unit_domains)]
    unassigned = map_screen.unassigned_army_card
    cache_country = map_screen.unassigned_army_country
    return ([unassigned] + armies
            if cache_country == map_screen.session.player_country
            and unassigned and unassigned["unit_ids"]
            else armies)


def _layout(map_screen, show_create=False, orders_screen=None):
    """The bar centred along the bottom of the screen, as wide as its cards up
    to the room left clear of the map-mode box; scrolls sideways."""
    armies = _armies(map_screen, orders_screen)
    card_count = len(armies) + int(show_create)
    max_half = map_screen.map_mode_rect.left - BAR_GAP - c.SCREEN_WIDTH // 2
    room = max(CARD_WIDTH + 2 * BAR_PAD, 2 * max_half)
    content_width = card_count * (CARD_WIDTH + CARD_GAP) - CARD_GAP
    height = CARD_HEIGHT + CARD_STATUS_HEIGHT + 2 * BAR_PAD
    bottom = c.SCREEN_HEIGHT - BAR_GAP
    width = min(room, max(CARD_WIDTH, content_width) + 2 * BAR_PAD)
    bar = pygame.Rect((c.SCREEN_WIDTH - width) // 2, bottom - height, width, height)
    scroll = map_screen.scroll_state("army_panel")
    scroll.limit = min(0, bar.width - 2 * BAR_PAD - content_width)
    scroll.value = max(scroll.limit, min(0, scroll.value))
    return bar, armies


def _card_rect(bar, index, scroll_x=0):
    return pygame.Rect(bar.x + BAR_PAD + index * (CARD_WIDTH + CARD_GAP) + scroll_x,
                       bar.y + BAR_PAD + CARD_STATUS_HEIGHT, CARD_WIDTH, CARD_HEIGHT)


def _card_status_rect(card):
    return pygame.Rect(card.x, card.top - CARD_STATUS_HEIGHT, card.width, CARD_STATUS_HEIGHT)


def _offensive_buttons(status):
    stop = pygame.Rect(status.right - 47, status.top + 1, 21, status.height - 3)
    start = stop.move(23, 0)
    return stop, start


def _create_rect(bar, armies, scroll_x):
    return _card_rect(bar, len(armies), scroll_x)


def _card_buttons(rect):
    symbol = pygame.Rect(rect.right - CARD_BUTTON_SIZE - 4, rect.top + 4,
                         CARD_BUTTON_SIZE, CARD_BUTTON_SIZE)
    general = symbol.copy()
    general.bottom = rect.bottom - CARD_FOOTER_HEIGHT - 3
    return symbol, general


def focused_army(armies, selected_ids):
    """Return the army whose whole membership is selected."""
    if not selected_ids:
        return None
    return next((army for army in armies if army["id"] != c.UNASSIGNED_ARMY_ID
                 and selected_ids == set(army.get("unit_ids", []))), None)


def order_options(map_screen, army):
    """Available orders for the selected army."""
    inactive = army.get("front") and not army.get("front_edges")
    front_label = "Redraw frontline" if inactive else "Frontline"
    branches = queries.army_roster_domains(army, map_screen.army_unit_domains)
    land = branches == {"LAND"}
    has_unit_orders = any(queries.unit_has_active_order(unit)
                          for unit, _ in map_screen.selected_unit_records())
    has_orders = bool(army.get("front") or army.get("offensive")
                      or army.get("defense_area") or has_unit_orders)
    return (
        ("front", f"{front_label} • Click a border or drag a segment", land),
        ("offensive", "Offensive • Paint enemy provinces",
         land and bool(army.get("front")) and not inactive),
        ("area", "Target area • Paint provinces", len(branches) == 1),
        ("clear_orders", "Clear the army plan and its units' orders", has_orders),
    )


def _order_buttons(map_screen, bar, army):
    inner = _strip_rect(bar).inflate(-2 * ORDER_STRIP_PAD, -2 * ORDER_STRIP_PAD)
    step = ORDER_BUTTON_SIZE + ORDER_BUTTON_GAP
    return [(key, label, pygame.Rect(inner.x + index * step, inner.y, ORDER_BUTTON_SIZE, ORDER_BUTTON_SIZE),
             enabled)
            for index, (key, label, enabled) in enumerate(order_options(map_screen, army))]


def _strip_rect(bar):
    count = len(ORDER_ICONS)
    width = count * ORDER_BUTTON_SIZE + (count - 1) * ORDER_BUTTON_GAP
    rect = pygame.Rect(bar.centerx - width // 2, bar.top - ORDER_GAP - ORDER_BUTTON_SIZE,
                       width, ORDER_BUTTON_SIZE)
    return rect.inflate(2 * ORDER_STRIP_PAD, 2 * ORDER_STRIP_PAD)


def _selected_ids(map_screen, selected_ids=None):
    return set(map_screen.selected_map_unit_ids()) if selected_ids is None else selected_ids


def _status(map_screen, army):
    """Describe the army's current orders in its tooltip."""
    if len(queries.army_roster_domains(army, map_screen.army_unit_domains)) > 1:
        return "Reassign land and naval units to separate groups"
    nation_data = map_screen.world.nation_data
    if army.get("front") and not army.get("front_edges"):
        return "Frontline needs reassignment"
    front = army.get("front")
    if front:
        name = nation_data.get(front, {}).get("name", front)
        if army.get("offensive_active"):
            return f"Attacking {name}"
        if army.get("offensive"):
            return f"Offensive paused · {name}"
        return f"Front: {name}"
    if army.get("defense_area"):
        return f"Area: {len(army['defense_area'])} tiles"
    return "No orders"


def _fit(font, text, width):
    """text, cut short with "..." to fit width."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text + "..."


def _edit_order(map_screen, orders_screen, army, kind):
    if army["id"] == c.UNASSIGNED_ARMY_ID:
        return
    if map_screen.session.world_busy or not map_screen.can_select_map_units():
        map_screen.show_feedback("Armies cannot be given orders right now.")
        return
    map_screen.unit_selection_drag = None
    map_screen.hovered_province = map_screen.hovered_unit_stack = map_screen.hovered_combat_bubble = None
    map_screen.army_order_editor = ArmyOrderEditor(map_screen, orders_screen or map_screen, army, kind)


def cancel_order_editor(map_screen):
    editor = getattr(map_screen, "army_order_editor", None)
    if editor is None:
        return False
    editor.cancel()
    return True


class _GeneralSetupModal(ModalScreen):
    """Modal for recruiting or editing an army general's name and portrait."""
    PANEL_SIZE = GENERAL_DIALOG_SIZE
    PANEL_STYLE = ARMY_EDITOR_STYLES["main"]
    PANEL_BORDER = EDITOR_BORDER
    PANEL_BORDER_WIDTH = 2
    listening_for = True

    def __init__(self, map_screen, title, *, name="", portrait_data=None, on_save=None):
        super().__init__(map_screen, title)
        self.name = name
        self.portrait_data = portrait_data if portrait_data and portrait_data != "DEFAULT" else None
        self.on_save = on_save
        rect = self.panel_rect
        self.portrait_rect = pygame.Rect(rect.x + 22, rect.y + 62,
                                         GENERAL_PORTRAIT_PREVIEW_SIZE, GENERAL_PORTRAIT_PREVIEW_SIZE)
        right_x = self.portrait_rect.right + 16
        right_w = rect.right - 22 - right_x
        self.name_rect = pygame.Rect(right_x, rect.y + 78, right_w, 30)
        btn_y = self.portrait_rect.bottom - 30
        clear_w = 72
        browse_w = right_w - clear_w - 8
        self.btn_close = ui_elements.Button(rect.right - 34, rect.y + 10, (24, 24), "red", "X",
                                            self.go_back, font_preset="tiny", sound_kind="back")
        self.btn_browse = ui_elements.Button(right_x, btn_y, (browse_w, 30), "blue", "Portrait...",
                                             self.choose_portrait, font_preset="button_small")
        self.btn_clear = ui_elements.Button(right_x + browse_w + 8, btn_y, (clear_w, 30), "grey", "Clear",
                                            self.clear_portrait, font_preset="button_small")
        self.btn_save = ui_elements.Button(rect.right - 226, rect.bottom - 44, (98, 30), "green", "Save",
                                           self.save, font_preset="button_small")
        self.btn_cancel = ui_elements.Button(rect.right - 120, rect.bottom - 44, (98, 30), "red", "Cancel",
                                             self.go_back, font_preset="button_small", sound_kind="back")
        self.elements = [self.btn_close, self.btn_browse, self.btn_clear, self.btn_save, self.btn_cancel]
        self._sync_buttons()

    def _sync_buttons(self):
        self.btn_save.apply_state(enabled=bool(self.name.strip()), color="green")
        self.btn_clear.apply_state(enabled=self.portrait_data is not None, color="grey")

    def choose_portrait(self):
        start_dir = os.path.abspath(c.PORTRAITS_DIR) if os.path.isdir(c.PORTRAITS_DIR) else downloads_dir()
        pickers.open_file_browser(
            self, "Choose portrait", start_dir, mode="open_file",
            extensions=queries.IMAGE_EXTENSIONS, on_confirm_callback=self._set_portrait_from_file)

    def _set_portrait_from_file(self, path):
        try:
            self.portrait_data = queries.load_portrait_b64(path)
        except (OSError, ValueError, pygame.error) as error:
            show_error("Portrait", f"Could not load image: {error}")
            return
        self._sync_buttons()

    def clear_portrait(self):
        self.portrait_data = None
        self._sync_buttons()

    def save(self):
        cleaned = self.name.strip()
        if not cleaned:
            return
        if self.on_save is not None:
            self.on_save(cleaned, self.portrait_data)
        self.exit_screen()

    def additional_events(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.portrait_rect.collidepoint(event.pos):
                self.choose_portrait()
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.save()
            elif event.key != pygame.K_ESCAPE:
                new_text, _status = process_text_input(event, self.name, max_length=GENERAL_NAME_MAX_CHARS)
                if new_text != self.name:
                    self.name = new_text
                    self._sync_buttons()

    def draw_body(self, surface):
        text_font = fonts.get("tiny")
        style = ARMY_EDITOR_STYLES["emblem_preview"]
        ui_elements.draw_pixel_panel(surface, self.portrait_rect, style["color"], (110, 155, 215),
                                     recessed=True, gradient_strength=style["gradient_strength"])
        portrait = queries.decode_b64_to_surf(self.portrait_data or "DEFAULT",
                                              self.portrait_rect.size, is_portrait=True)
        surface.blit(portrait, self.portrait_rect)
        pygame.draw.rect(surface, (110, 155, 215), self.portrait_rect, 1)

        label = text_font.render("Name", True, (205, 220, 240))
        surface.blit(label, (self.name_rect.x, self.portrait_rect.y))
        name_style = ARMY_EDITOR_STYLES["name_field"]
        ui_elements.draw_text_box(
            surface, self.name_rect, self.name, active=True, font=text_font, pad_x=7,
            bg_color=name_style["color"], border_color=c.INPUT_BORDER_ACTIVE,
            gradient_strength=name_style["gradient_strength"])


def open_general_picker(map_screen, army, orders_screen):
    if not map_screen.can_select_map_units() or map_screen.session.world_busy:
        return
    country = map_screen.session.player_country
    army_id = army["id"]
    world = map_screen.world
    generals = queries.get_generals(country, world.nation_data)
    assigned_elsewhere = {
        other["general_id"]: other["name"]
        for other in queries.get_armies(country, world.nation_data, world.map_data)
        if other["id"] != army_id and other.get("general_id")
    }
    items = [("Recruit general...", RECRUIT_GENERAL)]
    current_id = army.get("general_id")
    if current_id:
        items.append(("Edit current general...", EDIT_GENERAL))
        items.append(("Release current general", None))
    named_generals = [(general_id, name) for general_id, name in generals.items()
                      if isinstance(name, str) and name.strip()]
    for general_id, name in sorted(named_generals, key=lambda entry: entry[1].casefold()):
        other_army = assigned_elsewhere.get(general_id)
        items.append((f"{name} ({other_army})" if other_army else name, general_id))
    choice = []

    def can_edit():
        return (map_screen.session.player_country == country and map_screen.world is world
                and not map_screen.session.world_busy and map_screen.can_select_map_units())

    def refresh(updated):
        if updated is None:
            map_screen.show_feedback("The general assignment is no longer available.")
            return
        _refresh_presentation(map_screen)
        if orders_screen is not None:
            orders_screen.refresh_ui()

    def recruit(name, portrait_data):
        if can_edit():
            refresh(queries.recruit_army_general(country, army_id, name, world.nation_data, world.map_data,
                                                 portrait_data=portrait_data))

    def edit_current(name, portrait_data):
        if can_edit():
            refresh(queries.update_army_general(country, current_id, name, world.nation_data,
                                                portrait_data=portrait_data))

    def apply_choice():
        if not choice or not can_edit():
            return
        general_id = choice[0]
        if general_id is RECRUIT_GENERAL:
            modal = _GeneralSetupModal(map_screen, "Recruit general", on_save=recruit)
            screen_runner.run_screen(modal, map_screen=map_screen)
        elif general_id is EDIT_GENERAL:
            modal = _GeneralSetupModal(
                map_screen, "Edit general",
                name=generals.get(current_id, ""),
                portrait_data=queries.get_general_portrait(country, current_id, world.nation_data),
                on_save=edit_current)
            screen_runner.run_screen(modal, map_screen=map_screen)
        else:
            refresh(queries.assign_army_general(country, army_id, general_id, world.nation_data, world.map_data))

    prompt = _fit(fonts.get("normal"), f"Choose a general for {army['name']}.", 560)
    picker = ListSelectScreen(map_screen, "Assign general", prompt, items, choice.append,
                              is_enabled=lambda item: item[1] not in assigned_elsewhere,
                              selected_value=current_id)
    screen_runner.run_screen(picker, apply_choice, map_screen)


def _clear_army_orders(map_screen, army):
    """Clear an army's front, offensive, target area, and member unit orders."""
    country = map_screen.session.player_country
    nation_data, map_data = map_screen.world.nation_data, map_screen.world.map_data
    queries.set_army_front(country, army["id"], None, nation_data, map_data, edges=())
    queries.set_army_defense_area(country, army["id"], [], nation_data, map_data)
    members = set(army.get("unit_ids", ()))
    for province in map_data.values():
        for unit in province.get("units", ()):
            if (unit.get("owner") == country and unit.get("unit_id") in members
                    and "order" in unit):
                unit_actions.cancel_action(map_screen, country, province, unit)


def activate_order(map_screen, army, key, orders_screen=None):
    if map_screen.session.world_busy or not map_screen.can_select_map_units():
        return
    editor = active_order_editor(map_screen, orders_screen, army)
    cancel_order_editor(map_screen)
    if editor is not None and editor.kind == key:
        return
    if key == "clear_orders":
        _clear_army_orders(map_screen, army)
        map_screen.show_feedback(f"Cleared {army['name']} orders")
        _refresh_presentation(map_screen)
        if orders_screen is not None:
            orders_screen.refresh_ui()
    else:
        _edit_order(map_screen, orders_screen, army, key)


def _orders_can_manage_armies(map_screen, orders_screen):
    return (orders_screen is not None and not getattr(orders_screen, "read_only", False)
            and map_screen.can_select_map_units())


def _orders_can_use_selection(map_screen, orders_screen):
    return (_orders_can_manage_armies(map_screen, orders_screen)
            and bool(map_screen.selected_map_unit_ids()))


def _can_use_offensive_controls(map_screen, orders_screen):
    return (map_screen.can_select_map_units() and not map_screen.session.world_busy
            and not map_screen.session.is_saving
            and not getattr(orders_screen, "read_only", False))


def _handle_card_status(map_screen, orders_screen, army, rect, position):
    if not army.get("front") or not _can_use_offensive_controls(map_screen, orders_screen):
        return
    stop, start = _offensive_buttons(rect)
    country = map_screen.session.player_country
    active = army.get("offensive_active", False)
    if stop.collidepoint(position) and active:
        queries.pause_army_offensive(country, army, map_screen.world.map_data)
    elif start.collidepoint(position) and not active:
        if (queries.army_roster_domains(army, map_screen.army_unit_domains) != {"LAND"}
                or not fronts.start_offensive(map_screen, country, army)):
            return
        cancel_order_editor(map_screen)
    else:
        return
    _refresh_presentation(map_screen)
    if orders_screen is not None:
        orders_screen.refresh_ui()


def _assignment_target_at(map_screen, position, bar, armies, orders_screen):
    if (orders_screen is None or not bar.collidepoint(position)
            or not _orders_can_use_selection(map_screen, orders_screen)):
        return None
    scroll_x = map_screen.scroll_state("army_panel").value
    return next((army for index, army in enumerate(armies)
                 if army["id"] != c.UNASSIGNED_ARMY_ID
                 and _card_rect(bar, index, scroll_x).collidepoint(position)), None)


def _hit_areas(map_screen, orders_screen=None):
    """The bar and, with an army selected, its order strip; [] while hidden."""
    if not _visible(map_screen, orders_screen):
        return []
    show_create = orders_screen is not None
    bar, armies = _layout(map_screen, show_create=show_create, orders_screen=orders_screen)
    if not armies and not show_create:
        return []
    if focused_army(armies, _selected_ids(map_screen)) is None:
        return [bar]
    return [bar, _strip_rect(bar)]


def blocks_map_touch(map_screen, position, orders_screen=None):
    """Keep map pointer actions, such as hover, out of the army bar."""
    return any(rect.collidepoint(position) for rect in _hit_areas(map_screen, orders_screen))


def active_order_editor(map_screen, orders_screen, army):
    editor = getattr(map_screen, "army_order_editor", None)
    if editor is None or editor.workspace is not (orders_screen or map_screen):
        return None
    if army is None or editor.army_id != army["id"] or editor.country != map_screen.session.player_country:
        editor.cancel()
        return None
    return editor


def _handle_order_editor(map_screen, editor, event):
    from screens.game import map_input

    if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
        editor.cancel()
        return True
    if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                          pygame.MOUSEMOTION, pygame.MOUSEWHEEL):
        return False
    position = getattr(event, "pos", pygame.mouse.get_pos())
    over_map = editor.workspace.touch_map_at(position) is map_screen
    if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and editor.dragging:
        editor.release_map(position if over_map and not map_screen.session.world_busy else None)
        return True
    if not over_map:
        editor.hover_edge = None
        if event.type == pygame.MOUSEMOTION and editor.paint_from is not None:
            editor.paint_from = position
        return False
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        if not map_screen.session.world_busy:
            editor.click_map(position)
        return True
    if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
        return True
    pan_buttons = map_input.mouse_buttons_for_map_panning(in_orders=editor.workspace is not map_screen) - {1}
    if not editor.dragging or event.type != pygame.MOUSEMOTION:
        map_screen.camera.handle_input(event, map_screen, False, pan_buttons=pan_buttons or {2})
    if event.type == pygame.MOUSEMOTION and not map_screen.session.world_busy:
        editor.point_at(position)
    if event.type == pygame.MOUSEBUTTONUP:
        map_screen.camera.finish_pan_drag(event.button)
    return True


def _reorder_dragged_army(map_screen, bar, armies, drag):
    first = int(bool(armies) and armies[0]["id"] == c.UNASSIGNED_ARMY_ID)
    drag_index = next((i for i, item in enumerate(armies) if item["id"] == drag["army_id"]), None)
    if drag_index is None or drag_index < first or len(armies) - first < 2:
        return
    scroll_x = map_screen.scroll_state("army_panel").value
    drag_cx = drag["mouse_pos"][0] - drag["offset_x"] + CARD_WIDTH / 2
    step = CARD_WIDTH + CARD_GAP
    first_cx = _card_rect(bar, first, scroll_x).centerx
    target_index = max(first, min(len(armies) - 1, first + round((drag_cx - first_cx) / step)))
    if target_index != drag_index:
        if queries.move_army_to(map_screen.session.player_country, drag["army_id"],
                                armies[target_index]["id"],
                                map_screen.world.nation_data, map_screen.world.map_data):
            _refresh_presentation(map_screen)


def handle_event(map_screen, event, orders_screen=None):
    """Consume army-card input before it can select a province underneath."""
    # Orders uses right-button release to issue movement.  A press on an army
    # card or the strip belongs to the panel through its matching release,
    # even when the pointer is now over the map.
    if (event.type == pygame.MOUSEBUTTONUP and event.button == 3
            and map_screen._army_bar_right_click_active):
        map_screen._army_bar_right_click_active = False
        return True
    drag = getattr(map_screen, "_army_card_drag", None)
    if drag is not None:
        if event.type == pygame.MOUSEMOTION:
            drag["mouse_pos"] = event.pos
            if not drag["active"] and pygame.Vector2(event.pos).distance_squared_to(drag["start_pos"]) >= 5 ** 2:
                drag["active"] = True
            if drag["active"] and _visible(map_screen, orders_screen):
                bar, armies = _layout(map_screen, show_create=orders_screen is not None, orders_screen=orders_screen)
                _reorder_dragged_army(map_screen, bar, armies, drag)
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            map_screen._army_card_drag = None
            if drag["active"]:
                _refresh_presentation(map_screen)
            elif _visible(map_screen, orders_screen):
                map_screen.select_army(drag["army_id"], open_orders=orders_screen is None)
            if orders_screen is not None:
                orders_screen.refresh_ui()
            return True
    if not _visible(map_screen, orders_screen):
        return False
    show_create = orders_screen is not None
    bar, armies = _layout(map_screen, show_create=show_create, orders_screen=orders_screen)
    if not armies and not show_create:
        return False
    army = focused_army(armies, _selected_ids(map_screen))
    editor = active_order_editor(map_screen, orders_screen, army)
    if editor and _handle_order_editor(map_screen, editor, event):
        return True
    scroll = map_screen.scroll_state("army_panel")
    if event.type == pygame.MOUSEWHEEL and bar.collidepoint(pygame.mouse.get_pos()):
        scroll.value = max(scroll.limit, min(0, scroll.value + (event.y - event.x) * 40))
        return True
    if event.type != pygame.MOUSEBUTTONDOWN:
        return False
    over_strip = army is not None and _strip_rect(bar).collidepoint(event.pos)
    if event.button == 3:
        if orders_screen is None or not (over_strip or bar.collidepoint(event.pos)):
            return False
        map_screen._army_bar_right_click_active = True
        target = _assignment_target_at(map_screen, event.pos, bar, armies, orders_screen)
        if target is not None:
            map_screen.assign_selection_to_army(target["id"])
            orders_screen.refresh_ui()
        return True
    if event.button != 1:
        return False
    if over_strip:
        buttons = _order_buttons(map_screen, bar, army)
        for key, _label, rect, enabled in buttons:
            if rect.collidepoint(event.pos) and enabled:
                activate_order(map_screen, army, key, orders_screen)
                break
        return True
    if not bar.collidepoint(event.pos):
        return False
    if show_create:
        create_rect = _create_rect(bar, armies, scroll.value)
        if create_rect.colliderect(bar) and create_rect.collidepoint(event.pos):
            if _orders_can_use_selection(map_screen, orders_screen):
                map_screen.create_army_from_selection()
                orders_screen.refresh_ui()
            return True
    for index, army in enumerate(armies):
        rect = _card_rect(bar, index, scroll.value)
        if army["id"] != c.UNASSIGNED_ARMY_ID:
            status = _card_status_rect(rect)
            if status.clip(bar.inflate(-2, -2)).collidepoint(event.pos):
                _handle_card_status(map_screen, orders_screen, army, status, event.pos)
                return True
        if rect.colliderect(bar) and rect.collidepoint(event.pos):
            cancel_order_editor(map_screen)
            if army["id"] != c.UNASSIGNED_ARMY_ID:
                symbol, general = _card_buttons(rect)
                if symbol.collidepoint(event.pos) or general.collidepoint(event.pos):
                    if map_screen.can_select_map_units() and not map_screen.session.world_busy:
                        if symbol.collidepoint(event.pos):
                            on_done = orders_screen.refresh_ui if orders_screen is not None else None
                            _open_editor(map_screen, army, on_done)
                        else:
                            open_general_picker(map_screen, army, orders_screen)
                    return True
            if army["id"] != c.UNASSIGNED_ARMY_ID and map_screen.can_select_map_units() and not map_screen.session.world_busy:
                map_screen._army_card_drag = {
                    "army_id": army["id"],
                    "start_pos": event.pos,
                    "mouse_pos": event.pos,
                    "offset_x": event.pos[0] - rect.x,
                    "offset_y": event.pos[1] - rect.y,
                    "active": False,
                }
                return True
            map_screen.select_army(army["id"], open_orders=orders_screen is None)
            if orders_screen is not None:
                orders_screen.refresh_ui()
            return True
    return True


def _draw_card(surface, army, rect, selected, general_name, unit_count, general_portrait=None):
    unassigned = army["id"] == c.UNASSIGNED_ARMY_ID
    symbol_color = army.get("symbol_color", c.DEFAULT_ARMY_SYMBOL_COLOR)
    card_color, border_color = _card_colors(symbol_color, selected)
    if unassigned:
        card_color = c.UNASSIGNED_ARMY_COLOR
    style = ARMY_BUTTON_STYLES["unassigned" if unassigned else "army_group"]
    ui_elements.draw_pixel_button(surface, rect, card_color, selected=selected,
                                  border_color=border_color,
                                  gradient_strength=style["gradient_strength"])
    text_font = fonts.get("tiny")
    count_pos = (rect.centerx, rect.bottom - CARD_FOOTER_HEIGHT // 2)
    count = text_font.render(str(unit_count), True, CARD_TEXT_COLOR)
    surface.blit(count, count.get_rect(center=count_pos))

    portrait_area = pygame.Rect(rect.x + 4, rect.y + 4,
                                rect.width - 8, rect.height - CARD_FOOTER_HEIGHT - 4)
    if unassigned:
        label = text_font.render(army["name"], True, CARD_TEXT_COLOR)
        surface.blit(label, label.get_rect(center=portrait_area.center))
        return

    portrait_color = _blend_color(card_color, BAR_BG, 0.55)
    pygame.draw.rect(surface, portrait_color, portrait_area)
    portrait_side = min(portrait_area.width, portrait_area.height)
    portrait_size = (portrait_side, portrait_side)
    if general_portrait:
        portrait = queries.decode_b64_to_surf(general_portrait, portrait_size, is_portrait=True)
    elif general_name:
        initials = "".join(word[0] for word in general_name.split()[:2]).upper()
        portrait = fonts.get("heading2").render(initials, True, CARD_TEXT_COLOR)
    else:
        portrait = queries.decode_b64_to_surf("DEFAULT", portrait_size, is_portrait=True)
    surface.blit(portrait, portrait.get_rect(center=portrait_area.center))
    pygame.draw.line(surface, symbol_color, portrait_area.topleft, portrait_area.bottomleft, 2)

    symbol, general = _card_buttons(rect)
    for button in (symbol, general):
        ui_elements.draw_pixel_button(surface, button, (26, 40, 63), border_color=border_color)
    if army.get("symbol") or army.get("custom_symbol"):
        draw_army_emblem(surface, army, symbol.center, 15)
    else:
        label = text_font.render("+", True, CARD_TEXT_COLOR)
        surface.blit(label, label.get_rect(center=symbol.center))
    label = text_font.render("..." if general_name else "+", True, CARD_TEXT_COLOR)
    surface.blit(label, label.get_rect(center=general.center))


def _draw_order_strip(surface, rect, buttons, editor, position):
    ui_elements.draw_hud_frame(surface, rect)
    hovered = ()
    for key, label, rect, enabled in buttons:
        under_pointer = rect.collidepoint(position)
        selected = editor is not None and key == editor.kind
        ui_elements.draw_hud_button(surface, rect, hovered=under_pointer and enabled,
                                    selected=selected, disabled=not enabled, danger=key == "clear_orders")
        icon = symbol_loader.get_symbol(ORDER_ICONS[key], zoom=1, fit_size=(20, 20),
                                        alpha=255 if enabled else 115)
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=rect.center))
        if under_pointer:
            hovered = (label,)
    return hovered


def _draw_card_status(map_screen, surface, army, rect, position, controls_enabled):
    ui_elements.draw_hud_frame(surface, rect)
    x, y = rect.x + 13, rect.centery
    if army.get("front"):
        color = (150, 185, 217) if army.get("front_edges") else (207, 140, 76)
        pygame.draw.lines(surface, color, False, ((x - 7, y + 3), (x - 3, y - 3), (x + 2, y + 3),
                                                 (x + 7, y - 3)), 2)
        stop, start = _offensive_buttons(rect)
        active = army.get("offensive_active", False)
        can_start = (controls_enabled and not active
                     and queries.army_roster_domains(army, map_screen.army_unit_domains) == {"LAND"}
                     and fronts.can_start_offensive(map_screen.world, map_screen.session.player_country, army))
        can_stop = controls_enabled and active
        ui_elements.draw_hud_button(surface, stop, danger=True, disabled=not can_stop,
                                    hovered=bool(can_stop and stop.collidepoint(position)))
        ui_elements.draw_hud_button(surface, start, selected=active, disabled=not (can_start or active),
                                    hovered=bool(can_start and start.collidepoint(position)))
        square = pygame.Rect(0, 0, 8, 8)
        square.center = stop.center
        pygame.draw.rect(surface, (220, 94, 88) if can_stop else (126, 73, 75), square)
        sx, sy = start.center
        color = (144, 247, 140) if active else (111, 192, 109) if can_start else (78, 112, 81)
        pygame.draw.polygon(surface, color, ((sx - 5, sy - 4), (sx, sy - 4), (sx, sy - 7),
                                             (sx + 7, sy), (sx, sy + 7), (sx, sy + 4), (sx - 5, sy + 4)))
        if stop.collidepoint(position):
            return ("Pause offensive",)
        if start.collidepoint(position):
            if active:
                return ("Offensive active",)
            return ("Paint an offensive first" if not army.get("offensive") else
                    "Start offensive" if can_start else "Offensive unavailable",)
    elif army.get("defense_area"):
        pygame.draw.polygon(surface, (160, 186, 216), ((x - 5, y - 6), (x + 5, y - 6), (x + 5, y + 1),
                                                     (x, y + 6), (x - 5, y + 1)), 2)
    return (_status(map_screen, army),) if rect.collidepoint(position) else ()


def draw(map_screen, surface, orders_screen=None, selected_ids=None):
    if not _visible(map_screen, orders_screen):
        return
    show_create = orders_screen is not None
    bar, armies = _layout(map_screen, show_create=show_create, orders_screen=orders_screen)
    if not armies and not show_create:
        return
    selected_ids = _selected_ids(map_screen, selected_ids)
    ui_elements.draw_hud_frame(surface, bar)
    scroll = map_screen.scroll_state("army_panel")
    clip = surface.get_clip()
    card_area = bar.inflate(-2, -2).clip(clip)
    surface.set_clip(card_area)
    position = pygame.mouse.get_pos()
    hover_lines = ()
    drag = getattr(map_screen, "_army_card_drag", None)
    active_drag = drag if drag and drag["active"] else None
    dragged_card = None
    controls_enabled = _can_use_offensive_controls(map_screen, orders_screen)
    generals = queries.get_generals(map_screen.session.player_country, map_screen.world.nation_data)
    general_portraits = queries.get_general_portraits(map_screen.session.player_country, map_screen.world.nation_data)
    for index, army in enumerate(armies):
        rect = _card_rect(bar, index, scroll.value)
        card_ids = {unit_id for unit_id in army.get("unit_ids", [])
                    if map_screen.army_unit_domains.get(unit_id) == map_screen.unit_view_filter}
        selected = bool(selected_ids) and selected_ids == card_ids
        general_id = army.get("general_id")
        general_name = generals.get(general_id)
        general_portrait = general_portraits.get(general_id) if general_id else None
        if active_drag and army["id"] == active_drag["army_id"]:
            dragged_card = (army, selected, general_name, len(card_ids), general_portrait)
            if rect.colliderect(card_area):
                pygame.draw.rect(surface, (20, 28, 48), rect)
                pygame.draw.rect(surface, (75, 110, 170), rect, 1)
            continue
        if rect.colliderect(card_area):
            _draw_card(surface, army, rect, selected, general_name, len(card_ids), general_portrait)
            if not active_drag and card_area.collidepoint(position) and rect.collidepoint(position):
                hover_lines = (army["name"],)
                if army["id"] != c.UNASSIGNED_ARMY_ID:
                    symbol, general = _card_buttons(rect)
                    if symbol.collidepoint(position):
                        hover_lines = ("Change army symbol",)
                    elif general.collidepoint(position):
                        hover_lines = ("Change general" if general_name else "Assign general",)
                    else:
                        hover_lines += (general_name or "No general assigned", _status(map_screen, army))
        if army["id"] != c.UNASSIGNED_ARMY_ID:
            status = _card_status_rect(rect)
            if status.colliderect(card_area):
                status_hover = _draw_card_status(map_screen, surface, army, status, position, controls_enabled)
                if not active_drag and card_area.collidepoint(position) and status_hover:
                    hover_lines = status_hover
    if show_create:
        create_rect = _create_rect(bar, armies, scroll.value)
        if create_rect.colliderect(bar):
            enabled = (_orders_can_manage_armies(map_screen, orders_screen)
                       and bool(selected_ids))
            style = ARMY_BUTTON_STYLES["create"]
            ui_elements.draw_pixel_button(surface, create_rect, style["color"], disabled=not enabled,
                                          gradient_strength=style["gradient_strength"])
            label_color = (235, 250, 240) if enabled else (135, 145, 155)
            plus = fonts.get("button").render("+", True, label_color)
            surface.blit(plus, plus.get_rect(center=(create_rect.centerx, create_rect.centery - 10)))
            label = fonts.get("tiny").render("New fleet" if map_screen.unit_view_filter == "NAVAL" else "New army",
                                              True, label_color)
            surface.blit(label, label.get_rect(center=(create_rect.centerx, create_rect.centery + 15)))
            if not active_drag and card_area.collidepoint(position) and create_rect.collidepoint(position):
                hover_lines = ("Create a group from selected units",)
    surface.set_clip(clip)
    if scroll.limit < 0:
        track = pygame.Rect(bar.x + 4, bar.bottom - 4, bar.width - 8, 3)
        content = bar.width - scroll.limit
        handle_w = max(18, int(track.width * bar.width / content))
        handle_x = track.x + int((track.width - handle_w) * scroll.value / scroll.limit)
        ui_elements.draw_slider(surface, track, pygame.Rect(handle_x, track.y, handle_w, track.height))
    army = focused_army(armies, selected_ids)
    if army is not None:
        editor = active_order_editor(map_screen, orders_screen, army)
        buttons = _order_buttons(map_screen, bar, army)
        hover_lines = _draw_order_strip(surface, _strip_rect(bar), buttons, editor, position) or hover_lines
    if dragged_card is not None:
        army_item, selected, general_name, unit_count, general_portrait = dragged_card
        drag_rect = pygame.Rect(
            active_drag["mouse_pos"][0] - active_drag["offset_x"],
            active_drag["mouse_pos"][1] - active_drag["offset_y"],
            CARD_WIDTH, CARD_HEIGHT)
        _draw_card(surface, army_item, drag_rect, selected, general_name, unit_count, general_portrait)
        _draw_card_status(map_screen, surface, army_item, _card_status_rect(drag_rect), position, False)
    if hover_lines and not active_drag and not getattr(map_screen, "unit_selection_drag", None):
        font = fonts.get("tiny")
        tooltip.draw_text_tooltip(surface, [
            font.render(_fit(font, line, 350), True, CARD_TEXT_COLOR) for line in hover_lines
        ], position)
