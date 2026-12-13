from functools import lru_cache

import pygame
import data.constants as c
from ui.navigation.screen import DockedPanelScreen
from ui.bars import ui_bars
from ui.widgets import scrolling
from ui.panels import dock
from screens.game.industry_panel import CountryIndustryPanel
from ui.background_styles import PRODUCTION_PANEL_STYLES
from ui.widgets import ui_elements
from ui.widgets.text_utils import render_wrapped_lines, wrap_text
from ui.widgets.ui_elements import Button
from ui import sound_effects
from ui.dialogs import pickers
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from data import queries
from data.queries import equipment
from map_logic.actions import production_actions


# ==========================================
# LAYOUT
# ==========================================


# The factory summary and Add Line control stay above the scrolling list.
DOCK_WIDTH = 456
HEADER_Y = DockedPanelScreen.CONTENT_TOP
HEADER_HEIGHT = 36
CATALOG_BUTTON_X = DOCK_WIDTH - 130
COUNTRY_BUTTON_X = CATALOG_BUTTON_X - 148

# Scrolling list of buttons + their stat bars
LIST_X = 18
LIST_RIGHT_PAD = 16
ROW_GAP = 10
SECTION_SPACING = 60

COMPACT_HEIGHT = 30
EQUIPMENT_HEIGHT = 60
EQUIPMENT_ART_BOX = (96, 44)
# An equipment card's name sits between its art and its cost.
EQUIPMENT_NAME_X = 113
EQUIPMENT_NAME_PAD = 175
EQUIPMENT_FILTERS = (
    ((equipment.RIFLES,), "Rifles", ("Assault Rifle.png", "assets/images")),
    ((equipment.TRUCKS,), "Trucks", ("Truck.png", "assets/classic")),
    ((equipment.IFVS, equipment.ARMORED_CARS), "Armor", ("Armored.png", "assets/images")),
    ((equipment.LIGHT_TANKS, equipment.MBTS), "Tanks", ("Land.png", "assets/images")),
    (("",), "Ships", ("Naval.png", "assets/images")),
)
# The catalog card below the ships that starts a conversion line.
CONVERT_CARD = "Convert"
CONVERT_ART = ("Naval.png", "assets/images")

# Production line cards: a header strip (priority, name, efficiency, factories)
# over a body of unit art and the factory grid. Clicking a slot of the grid
# sets the line to that many factories.
CARD_WIDTH = DOCK_WIDTH - 2 * LIST_X
CARD_HEADER_HEIGHT = 30
CARD_BUTTON_SIZE = (24, 22)
CARD_BUTTON_Y = (CARD_HEADER_HEIGHT - CARD_BUTTON_SIZE[1]) // 2
CARD_PAD = 6
MOVE_UP_X = 26
MOVE_DOWN_X = MOVE_UP_X + CARD_BUTTON_SIZE[0] + 2
NAME_X = MOVE_DOWN_X + CARD_BUTTON_SIZE[0] + 8
# Header controls, measured back from the card's right edge.
REMOVE_X = CARD_WIDTH - CARD_PAD - CARD_BUTTON_SIZE[0]
PLUS_X = REMOVE_X - 8 - CARD_BUTTON_SIZE[0]
COUNT_WIDTH = 48
MINUS_X = PLUS_X - COUNT_WIDTH - CARD_BUTTON_SIZE[0]
EFFICIENCY_WIDTH = 64
EFFICIENCY_HEIGHT = 16
EFFICIENCY_X = MINUS_X - 8 - EFFICIENCY_WIDTH
# Body columns: art, then the factory grid of square slots.
GRID_COLUMNS = 5
GRID_ROWS = -(-c.LINE_MAX_FACTORIES // GRID_COLUMNS)
GRID_CELL = 30
GRID_GAP = 4
GRID_WIDTH = GRID_COLUMNS * GRID_CELL + (GRID_COLUMNS - 1) * GRID_GAP
GRID_X = CARD_WIDTH - CARD_PAD - GRID_WIDTH
GRID_ICON_SIZE = 22
CARD_BODY_HEIGHT = 2 * CARD_PAD + GRID_ROWS * GRID_CELL + (GRID_ROWS - 1) * GRID_GAP
# A card's header is at least CARD_HEADER_HEIGHT tall and grows when the line's name wraps.
NAME_WIDTH = EFFICIENCY_X - NAME_X - 8
ART_WIDTH = GRID_X - CARD_PAD
# The bar along the bottom of a line's picture: progress toward its next item.
NEXT_BAR_HEIGHT = 14
NEXT_BAR_SPACE = NEXT_BAR_HEIGHT + CARD_PAD
ART_BOX = (ART_WIDTH - 2 * CARD_PAD, CARD_BODY_HEIGHT - 20 - NEXT_BAR_SPACE)
# The gear button on the bottom-left of a line's picture picks another version of its equipment.
VERSION_BUTTON_SIZE = (22, 22)
VERSION_ICON_SIZE = 16
SUMMARY_ICON_SIZE = 24

CARD_HEADER_COLOR = (34, 34, 34)
CARD_BODY_COLOR = (48, 48, 48)
ART_COLOR = (26, 30, 26)
CELL_COLOR = (22, 22, 22)
CELL_FILLED_COLOR = (70, 52, 44)
CELL_BORDER_COLOR = (90, 90, 90)
CELL_HOVER_COLOR = (255, 255, 255)
EFFICIENCY_COLOR = (200, 150, 60)
NEXT_BAR_COLOR = (80, 160, 80)
# The same bar on a ship or conversion line.
NAVAL_NEXT_BAR_COLOR = (70, 120, 210)
# A line making more than one item a day shows a full bar with stripes moving left to right.
STRIPE_COLOR = (255, 255, 255, 70)
STRIPE_PERIOD = 16
STRIPE_WIDTH = 7
STRIPE_SPEED = 24
# A line card's outline: green for land equipment, blue for ships.
LAND_LINE_COLOR = c.COLOR_SUCCESS_GREEN
NAVAL_LINE_COLOR = c.UI_ACCENT_BLUE
LINE_OUTLINE_WIDTH = 2

# Colored section panels drawn behind each group of rows
PANEL_X = 10
PANEL_WIDTH = DOCK_WIDTH - 20
PANEL_PAD_TOP = 15
PANEL_LABEL_X = 20
PANEL_LABEL_OFFSET_Y = -45

# Clip list rows to the space below the fixed factory summary.
SCROLL_BOTTOM_PAD = 8
SCROLLBAR_WIDTH = 10
SCROLLBAR_X = DOCK_WIDTH - SCROLLBAR_WIDTH - 2
CLICK_GUARD_TOP = HEADER_Y + HEADER_HEIGHT + 24
CLICK_GUARD_BOTTOM = c.SCREEN_HEIGHT - 10
LIST_START_Y = CLICK_GUARD_TOP - PANEL_LABEL_OFFSET_Y + PANEL_PAD_TOP

# Scroll feel
SCROLL_WHEEL_STEP = 50
SCROLL_LERP = 0.15

# --- Section panels: (attr prefix, label, border or None, text color, background style or None) ---
# Each entry paints one colored block behind its rows. Adding a section means
# adding a row here plus the matching self.<prefix>_start_y / _end_y markers.
# The lines have only their label: each line card has its own outline (LAND_LINE_COLOR, NAVAL_LINE_COLOR).
SECTION_PANELS = [
    ("lines",    "PRODUCTION LINES",   None,  (255, 255, 255),  None),
    ("equipment", "EQUIPMENT", (50, 150, 50), c.COLOR_SUCCESS_GREEN, "infantry"),
]

BAR_BORDER_COLOR = (100, 100, 100)
BAR_YIELD_COLOR = (150, 255, 150)
BAR_STAT_COLOR = (200, 200, 200)

_ARROWS = {}


def _arrow(up):
    """A small triangle for the move up/down buttons."""
    if up not in _ARROWS:
        image = pygame.Surface((11, 6), pygame.SRCALPHA)
        points = ((0, 5), (5, 0), (10, 5)) if up else ((0, 0), (5, 5), (10, 0))
        pygame.draw.polygon(image, c.UI_TEXT_BRIGHT, points)
        _ARROWS[up] = image
    return _ARROWS[up]


def _header_height(card_rect):
    """A line card's header: what its fixed body leaves of the card."""
    return card_rect.height - CARD_BODY_HEIGHT


def _wrapped_height(lines, font, least, pad):
    return max(least, len(lines) * font.get_height() + pad)


def _art_rect(card_rect):
    """Screen rect of the equipment picture on a line card at card_rect."""
    return pygame.Rect(card_rect.x, card_rect.y + _header_height(card_rect), ART_WIDTH, CARD_BODY_HEIGHT)


def _cell_rect(card_rect, slot):
    """Screen rect of a factory slot (from 0) on a card at card_rect."""
    column, row = slot % GRID_COLUMNS, slot // GRID_COLUMNS
    return pygame.Rect(card_rect.x + GRID_X + column * (GRID_CELL + GRID_GAP),
                       card_rect.y + _header_height(card_rect) + CARD_PAD + row * (GRID_CELL + GRID_GAP),
                       GRID_CELL, GRID_CELL)


@lru_cache(maxsize=4)
def _stripes(size):
    """Diagonal stripes one period wider than size, to slide under a clip."""
    width, height = size
    surface = pygame.Surface((width + STRIPE_PERIOD, height), pygame.SRCALPHA)
    for x in range(-height, width + STRIPE_PERIOD, STRIPE_PERIOD):
        pygame.draw.polygon(surface, STRIPE_COLOR, ((x, height), (x + STRIPE_WIDTH, height),
                                                    (x + STRIPE_WIDTH + height, 0), (x + height, 0)))
    return surface


def _draw_stripes(surface, rect):
    """Stripes over rect, moved by the clock so they run left to right."""
    offset = pygame.time.get_ticks() * STRIPE_SPEED // 1000 % STRIPE_PERIOD
    old_clip = surface.get_clip()
    surface.set_clip(old_clip.clip(rect))
    surface.blit(_stripes(rect.size), (rect.x - STRIPE_PERIOD + offset, rect.y))
    surface.set_clip(old_clip)


@lru_cache(maxsize=16)
def _equipment_art(filename, directory, box):
    source = ui_bars.get_ui_image(filename, directory=directory)
    scale = min(box[0] / source.get_width(), box[1] / source.get_height(), 1)
    return pygame.transform.smoothscale_by(source, scale)


def _product_art(product, country, context, box=ART_BOX):
    if product.slot == equipment.RIFLES:
        return _equipment_art("Assault Rifle.png", "assets/images", box)
    if product.slot == equipment.TRUCKS:
        return _equipment_art("Truck.png", "assets/classic", box)
    return symbol_loader.get_symbol(queries.get_unit_icon_name(product.source, context=context), 1, fit_size=box)


class ProductionScreen(CountryIndustryPanel):
    STATE = "PRODUCTION"
    MENU_BUTTON = "btn_gp_production"
    PANEL_WIDTH = DOCK_WIDTH
    PANEL_TITLE = "Production"

    def __init__(self):
        super().__init__()
        self.active_bars = []
        self.catalog_bars = []
        self.catalog_elements = []
        self.catalog_rect = pygame.Rect(DOCK_WIDTH, dock.TOP, DOCK_WIDTH, c.SCREEN_HEIGHT - dock.TOP)
        self.catalog_slide = dock.SlideMotion()
        self.scroll_y = 0
        self.catalog_scroll_y = 0
        self.factory_slot_press = None
        self.catalog_card_press = None

    @property
    def catalog_scroll(self):
        return self.scroll_state("catalog")

    def reset_panel(self):
        super().reset_panel()
        self.catalog_scroll.value = 0
        self.catalog_scroll.cancel()
        self.unit_library = queries.get_unit_library(self.map_screen)
        self.refresh_factory_capacity()
        self.show_catalog = False
        self.catalog_slide.clear()
        self.hidden_equipment_slots = set()
        self.show_older_models = False
        self.scroll_y = 0
        self.catalog_scroll_y = 0
        self.catalog_card_press = None

    def refresh_factory_capacity(self):
        """The country's military factories and dockyards, counted on the map."""
        industry = queries.get_country_industry(self.map_screen, self.country_id) if self.country_id else {}
        self.capacity = {False: industry.get("military", 0), True: industry.get("dockyards", 0)}

    def refresh_live_contents(self):
        self.refresh_factory_capacity()
        self.refresh_ui()

    def toggle_catalog(self):
        if self.show_catalog:
            if self.catalog_slide.is_closing:
                self.catalog_slide.trigger(self.catalog_slide.offset_x())
            else:
                self.cancel_pointer_input()
                self.catalog_slide.close(-self.catalog_rect.width)
            return
        self.show_catalog = True
        self.catalog_slide.trigger(-self.catalog_rect.width)
        self.catalog_scroll_y = self.catalog_scroll.value = 0
        self.refresh_ui()

    def is_panel_sliding(self):
        return super().is_panel_sliding() or (self.show_catalog and self.catalog_slide.active)

    def push_outgoing_panels(self):
        if self.show_catalog and self.country_id is not None:
            clip = pygame.Rect(0, self.catalog_rect.y, self.catalog_rect.right, self.catalog_rect.height)
            dock.push_outgoing(self.map_screen, self.catalog_rect, self.catalog_slide.offset_x(),
                               -self.catalog_rect.right, self._paint_catalog, clip_rect=clip)
        super().push_outgoing_panels()

    def enforce_scroll_bounds(self):
        for scroll_state, attr in ((self.scroll, "scroll_y"), (self.catalog_scroll, "catalog_scroll_y")):
            scroll_state.value = max(scroll_state.limit, min(scroll_state.value, 0))
            setattr(self, attr, max(scroll_state.limit, min(getattr(self, attr), 0)))

    def update(self):
        super().update()
        if self.show_catalog and self.catalog_slide.to_offset != 0 and not self.catalog_slide.active:
            self.show_catalog = False
            self.catalog_slide.clear()
            self.refresh_ui()
        self.enforce_scroll_bounds()
        for scroll_state, attr in ((self.scroll, "scroll_y"), (self.catalog_scroll, "catalog_scroll_y")):
            current = getattr(self, attr)
            if abs(current - scroll_state.value) > 0.5:
                current += (scroll_state.value - current) * SCROLL_LERP
                setattr(self, attr, current)

        self._sync_line_button_positions()

    def _sync_line_button_positions(self):
        """Keep the buttons in sync with the clipped list."""
        for el in self.elements:
            if getattr(el, 'is_scrollable', False):
                el.rect.y = el.base_y + int(self.scroll_y)

    def _add_scroll_button(self, x_pos, y_offset, color, text, callback, *, size, font_preset="normal",
                           image=None, sound_kind="click"):
        """Register a button that moves with the production list."""
        btn = Button(x_pos, y_offset + int(self.scroll_y), size, color, text, callback, image=image,
                     font_preset=font_preset, sound_kind=sound_kind)
        btn.base_y = y_offset
        btn.is_scrollable = True
        btn.click_guard = lambda: self.scroll.content_rect.collidepoint(pygame.mouse.get_pos())
        self.elements.append(btn)
        return btn

    def panel_contains(self, position):
        return super().panel_contains(position) or (
            self.show_catalog and self.country_id is not None and self.catalog_rect.collidepoint(position))

    def touch_map_at(self, position):
        if self.show_catalog and self.country_id is not None and self.catalog_rect.collidepoint(position):
            return None
        return super().touch_map_at(position)

    def _cancel_pressed_elements(self):
        super()._cancel_pressed_elements()
        for el in self.catalog_elements:
            if getattr(el, "is_pressed", False):
                el.is_pressed = False

    def refresh_ui(self):
        self.factory_slot_press = None
        self.catalog_card_press = None
        self.elements = [self.make_close_button()]
        self.catalog_elements = []
        if self.spectating:
            self.elements.append(self.country_button(COUNTRY_BUTTON_X, HEADER_Y))
        if self.country_id:
            catalog = Button(CATALOG_BUTTON_X, HEADER_Y, (114, 30), "blue", "Add Line",
                             self.toggle_catalog, font_preset="small", sound_kind="paper")
            catalog.disabled = not self.can_edit()
            self.elements.append(catalog)

        self.active_bars = []
        self.catalog_bars = []
        self._list_y = LIST_START_Y
        for prefix, *_rest in SECTION_PANELS:
            setattr(self, f"{prefix}_start_y", 0)
            setattr(self, f"{prefix}_end_y", 0)

        if self.country_id:
            self.products, templates = equipment.catalog(self.unit_library)
            country = self.country_data()
            units = (unit for province in self.map_screen.world.map_data.values()
                     for unit in province.get("units", ()) if unit.get("owner") == self.country_id)
            self.shortages = equipment.shortages(
                units, country.get("deployments", ()), templates, country.get("stockpile", {}))
            self._section("lines", self._add_line_rows)

        self.scroll.limit = min(0, CLICK_GUARD_BOTTOM - SCROLL_BOTTOM_PAD - self._list_y)
        self.scroll.content_rect = pygame.Rect(0, CLICK_GUARD_TOP, DOCK_WIDTH, CLICK_GUARD_BOTTOM - CLICK_GUARD_TOP)
        if self.scroll.limit == 0:
            self.scroll.track = self.scroll.handle = None
            self.scroll.bar_drag = False

        if self.country_id and self.show_catalog:
            close_btn = Button(self.catalog_rect.right - self.PAD - dock.CLOSE_SIZE[0], dock.TAB_Y,
                               dock.CLOSE_SIZE, "red", "X", self.toggle_catalog,
                               font_preset="normal", sound_kind="back")
            self.catalog_elements.append(close_btn)
            catalog_top = HEADER_Y + 36
            self._catalog_y = catalog_top - PANEL_LABEL_OFFSET_Y + PANEL_PAD_TOP
            self.equipment_start_y = self._catalog_y
            self._add_equipment_rows()
            if self._catalog_y > self.equipment_start_y:
                self._catalog_y += SECTION_SPACING
            self.catalog_scroll.limit = min(0, CLICK_GUARD_BOTTOM - SCROLL_BOTTOM_PAD - self._catalog_y)
            self.catalog_scroll.content_rect = pygame.Rect(
                DOCK_WIDTH, catalog_top, DOCK_WIDTH, CLICK_GUARD_BOTTOM - catalog_top)
        else:
            self.catalog_scroll.limit = 0
            self.catalog_scroll.content_rect = None
        self.enforce_scroll_bounds()

    def _section(self, prefix, add_rows):
        """Adds a section's rows; an empty section takes no space."""
        setattr(self, f"{prefix}_start_y", self._list_y)
        add_rows()
        setattr(self, f"{prefix}_end_y", self._list_y)

    def _owner_research(self):
        return self.country_data().get("research", {})

    def _add_bar(self, kind, stats):
        if kind == "LINE":
            header = _wrapped_height(stats["name_lines"], fonts.get("small"), CARD_HEADER_HEIGHT, 8)
            bar_rect = pygame.Rect(LIST_X, self._list_y, CARD_WIDTH, header + CARD_BODY_HEIGHT)
        else:
            bar_rect = pygame.Rect(LIST_X, self._list_y, DOCK_WIDTH - LIST_X - LIST_RIGHT_PAD, COMPACT_HEIGHT)
        self.active_bars.append((bar_rect, stats, kind))
        self._list_y += bar_rect.height + ROW_GAP

    def _add_catalog_bar(self, kind, stats):
        x = DOCK_WIDTH + LIST_X
        if kind == "EQUIPMENT":
            height = _wrapped_height(stats["name_lines"], fonts.get("small"), EQUIPMENT_HEIGHT, 12)
            bar_rect = pygame.Rect(x, self._catalog_y, CARD_WIDTH, height)
        else:
            bar_rect = pygame.Rect(x, self._catalog_y, DOCK_WIDTH - LIST_X - LIST_RIGHT_PAD, COMPACT_HEIGHT)
        self.catalog_bars.append((bar_rect, stats, kind))
        self._catalog_y += bar_rect.height + ROW_GAP

    def _add_line_rows(self):
        lines = self.country_data().get("production", [])
        editable = self.can_edit()
        if not lines:
            self._add_bar("NOTE", {"text": "Choose Add Line to start production."})
        researched = equipment.available_products(self.unit_library, self._owner_research(), context=self.map_screen)
        for index, line in enumerate(lines):
            top = self._list_y
            header_y = top + CARD_BUTTON_Y
            naval = queries.is_naval_line(line)
            more = editable and self.free_factories(naval) > 0 and line["factories"] < c.LINE_MAX_FACTORIES

            for x, step, image in ((MOVE_UP_X, -1, _arrow(up=True)), (MOVE_DOWN_X, 1, _arrow(up=False))):
                button = self._add_scroll_button(LIST_X + x, header_y, "grey", "",
                                                 lambda i=index, s=step: self.move_line(i, s),
                                                 size=CARD_BUTTON_SIZE, image=image)
                button.disabled = not editable or not 0 <= index + step < len(lines)

            for x, label, delta in ((MINUS_X, "-", -1), (PLUS_X, "+", 1)):
                button = self._add_scroll_button(LIST_X + x, header_y, "blue", label,
                                                 lambda i=index, d=delta: self.change_line(i, d),
                                                 size=CARD_BUTTON_SIZE, font_preset="normal",
                                                 sound_kind="select_unit")
                button.disabled = not more if delta > 0 else not editable or line["factories"] <= 0
            remove = self._add_scroll_button(LIST_X + REMOVE_X, header_y, "red", "X",
                                             lambda i=index: self.remove_line(i), size=CARD_BUTTON_SIZE,
                                             font_preset="normal")
            remove.disabled = not editable
            product = self.products.get(line["product"])
            name = self._product_name(product) if product else line["product"]
            if line.get("convert"):
                old = self.products.get(line["convert"])
                name = f"{self._product_name(old) if old else line['convert']} > {name}"
            versions = ([] if line.get("convert")
                        else equipment.product_versions(line["product"], researched, self.unit_library))
            name_lines = wrap_text(name, fonts.get("small"), NAME_WIDTH)
            art = _art_rect(pygame.Rect(LIST_X, top, CARD_WIDTH,
                                        _wrapped_height(name_lines, fonts.get("small"), CARD_HEADER_HEIGHT, 8)
                                        + CARD_BODY_HEIGHT))
            # Ship lines make one ship and end, so they have no gear.
            if not naval:
                gear = symbol_loader.get_symbol(ui_elements.ICON_PRODUCTION, 1,
                                                fit_size=(VERSION_ICON_SIZE, VERSION_ICON_SIZE))
                version = self._add_scroll_button(art.x + CARD_PAD,
                                                  art.bottom - NEXT_BAR_SPACE - CARD_PAD - VERSION_BUTTON_SIZE[1],
                                                  "green", "", lambda i=index: self.choose_version(i),
                                                  size=VERSION_BUTTON_SIZE, image=gear)
                version.show_text = False
                version.disabled = not editable or not versions
            self._add_bar("LINE", {"line": line, "index": index, "versions": versions, "name_lines": name_lines})

    def assigned_factories(self, naval):
        """Dockyards (naval) or military factories the country's lines use."""
        return sum(line["factories"] for line in self.country_data().get("production", [])
                   if queries.is_naval_line(line) == naval)

    def free_factories(self, naval):
        return self.capacity[naval] - self.assigned_factories(naval)

    def _add_equipment_rows(self):
        options = equipment.available_products(self.unit_library, self._owner_research(), context=self.map_screen)
        self._add_catalog_filters()
        latest = {}
        for name, product in options.items():
            metadata = self.unit_library.get(product.source, {}).get("metadata", {})
            family = product.slot, metadata.get("family", product.source)
            tier = metadata.get("tier_order", product.tier)
            if family not in latest or tier > latest[family][0]:
                latest[family] = tier, name
        visible = options.keys() if self.show_older_models else {name for _, name in latest.values()}
        rows = sorted(((name, options[name]) for name in visible
                       if options[name].slot not in self.hidden_equipment_slots),
                      key=lambda item: (item[1].cost, item[1].label, item[0]))
        last_ship = max((index for index, (_name, product) in enumerate(rows) if not product.slot), default=None)
        for index, (name, product) in enumerate(rows):
            name_lines = wrap_text(self._product_name(product), fonts.get("small"), CARD_WIDTH - EQUIPMENT_NAME_PAD)
            self._add_catalog_bar("EQUIPMENT", {"name": name, "product": product, "name_lines": name_lines})
            if index == last_ship:
                self._add_catalog_bar("CONVERT", {
                    "name": CONVERT_CARD, "name_lines": [CONVERT_CARD],
                    "conversions": queries.ship_conversions(self.map_screen, self.country_data())})
        if not rows:
            self._add_catalog_bar("NOTE", {"text": "No matching equipment" if options else "No equipment researched"})

    def _add_catalog_filters(self):
        base_x = DOCK_WIDTH + LIST_X
        for index, (slots, label, (filename, directory)) in enumerate(EQUIPMENT_FILTERS):
            icon = _equipment_art(filename, directory, (27, 21))
            button = ui_elements.HudButton(base_x + index * 49, HEADER_Y, (46, 28), label,
                                           lambda slots=slots: self._toggle_equipment_filter(slots),
                                           image=icon, tab=True, font_preset="tiny")
            button.is_selected = slots[0] not in self.hidden_equipment_slots
            self.catalog_elements.append(button)
        older = ui_elements.HudButton(base_x + 253, HEADER_Y, (167, 28), "Show older models",
                                      self._toggle_older_models, tab=True, font_preset="tiny")
        older.is_selected = self.show_older_models
        self.catalog_elements.append(older)

    def _toggle_equipment_filter(self, slots):
        self.hidden_equipment_slots ^= set(slots)
        self._refresh_catalog_filters()

    def _toggle_older_models(self):
        self.show_older_models = not self.show_older_models
        self._refresh_catalog_filters()

    def _refresh_catalog_filters(self):
        self.catalog_scroll_y = self.catalog_scroll.value = 0
        self.refresh_ui()

    def _can_add_card(self, stats):
        """Whether a catalog card can start a line: a free dockyard for ships and
        conversions, a free military factory for the rest."""
        product = stats.get("product")
        if product is None and not stats["conversions"]:
            return False
        return self.can_edit() and self.free_factories(product is None or not product.slot) > 0

    def _equipment_at(self, pos):
        """Product key of the catalog card at this screen point, or None."""
        if not (self.show_catalog and self.catalog_scroll.content_rect
                and self.catalog_scroll.content_rect.collidepoint(pos)):
            return None
        for base_rect, stats, bar_type in self.catalog_bars:
            if (bar_type in ("EQUIPMENT", "CONVERT") and self._can_add_card(stats)
                    and base_rect.move(0, int(self.catalog_scroll_y)).collidepoint(pos)):
                return stats["name"]
        return None

    def add_line(self, product):
        if product == CONVERT_CARD:
            self.choose_conversion()
        elif self.apply_industry_action(production_actions.add_production_line, product):
            sound_effects.play_ui_sound("select_category")

    def choose_conversion(self):
        """Pick an older stored ship to rebuild as the newest version."""
        conversions = queries.ship_conversions(self.map_screen, self.country_data())
        items = [(f"{self._product_name(self.products[old])} > {self._product_name(self.products[new])}", old)
                 for old, new in sorted(conversions.items())]
        def add(ship):
            if self.apply_industry_action(production_actions.add_conversion_line, ship):
                sound_effects.play_ui_sound("select_category")

        pickers.open_listbox_selector(self, CONVERT_CARD, "", items, add)

    def choose_version(self, index):
        """Pick another version of a line's equipment."""
        card = next((card for _rect, card, kind in self.active_bars if kind == "LINE" and card["index"] == index),
                    None)
        if card is None or not card["versions"]:
            return
        items = [(self._product_name(self.products[name]), name) for name in card["versions"]]
        pickers.open_listbox_selector(
            self, self._product_name(self.products[card["line"]["product"]]), "", items,
            lambda product: self.apply_industry_action(production_actions.switch_line_product, index, product))

    def change_line(self, index, delta):
        lines = self.country_data().get("production", [])
        if 0 <= index < len(lines):
            self.apply_industry_action(production_actions.set_line_factories, index, lines[index]["factories"] + delta)

    def move_line(self, index, step):
        """One place up or down; with Shift, to the top or bottom."""
        if pygame.key.get_mods() & pygame.KMOD_SHIFT:
            target = 0 if step < 0 else len(self.country_data().get("production", [])) - 1
        else:
            target = index + step
        self.apply_industry_action(production_actions.move_production_line, index, target)

    def remove_line(self, index):
        self.apply_industry_action(production_actions.remove_production_line, index, feedback="Production line removed")

    def _slot_at(self, pos):
        """(line index, slot number from 1) of the factory slot at this screen point, or None."""
        if not self.scroll.content_rect.collidepoint(pos):
            return None
        for base_rect, card, bar_type in self.active_bars:
            if bar_type == "LINE":
                for slot in range(c.LINE_MAX_FACTORIES):
                    if _cell_rect(base_rect.move(0, int(self.scroll_y)), slot).collidepoint(pos):
                        return card["index"], slot + 1
        return None

    def click_slot(self, index, slot):
        """Sets the line to this many factories; its last filled slot clears it to one fewer."""
        lines = self.country_data().get("production", [])
        if 0 <= index < len(lines):
            factories = slot - 1 if lines[index]["factories"] == slot else slot
            if self.apply_industry_action(production_actions.set_line_factories, index, factories):
                sound_effects.play_ui_sound("select_unit")

    def handle_live_events(self, events):
        scroll = self.scroll
        for event in events:
            if self.done:
                return
            if event.type == pygame.MOUSEMOTION and scroll.bar_drag and not event.buttons[0]:
                scroll.cancel()
            if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                    and scroll.track and scroll.track.collidepoint(event.pos)):
                # Start from the visible offset if wheel scrolling is still settling.
                scroll.value = self.scroll_y
                scroll.content_drag = None
                self.factory_slot_press = self.catalog_card_press = None
                self._cancel_pressed_elements()
            if scroll.handle_scrollbar(event):
                self.scroll_y = scroll.value
                self._sync_line_button_positions()
            else:
                super().handle_live_events([event])

    def additional_events(self, event):
        pos = getattr(event, "pos", None)
        if event.type == pygame.MOUSEWHEEL:
            pos = pygame.mouse.get_pos()

        if self.show_catalog and self.country_id is not None and not self.catalog_slide.is_closing:
            on_catalog = pos is not None and self.catalog_rect.collidepoint(pos)
            if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL) or on_catalog:
                for el in list(self.catalog_elements):
                    el.handle_event(event)
                    if not self.show_catalog:
                        break
            if (self.show_catalog and event.type == pygame.MOUSEWHEEL
                    and self.catalog_scroll.content_rect
                    and self.catalog_scroll.content_rect.collidepoint(pos)):
                self.catalog_card_press = None
                self.catalog_scroll.value += event.y * SCROLL_WHEEL_STEP
                self.enforce_scroll_bounds()
            if self.show_catalog and self.handle_content_drag(event, scroll=self.catalog_scroll, refresh=False):
                self.catalog_card_press = None
                self.enforce_scroll_bounds()
                return
            if self.show_catalog and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) and event.button == 1:
                pressed_card, self.catalog_card_press = self.catalog_card_press, None
                hit_card = self._equipment_at(event.pos) if on_catalog else None
                if event.type == pygame.MOUSEBUTTONDOWN and hit_card is not None:
                    self.catalog_card_press = hit_card
                elif event.type == pygame.MOUSEBUTTONUP and pressed_card is not None and pressed_card == hit_card:
                    self.add_line(hit_card)
                    return

        if event.type == pygame.MOUSEWHEEL and self.scroll.content_rect.collidepoint(pos):
            self.factory_slot_press = None
            self.scroll.value += event.y * SCROLL_WHEEL_STEP
            self.enforce_scroll_bounds()
        if self.handle_content_drag(event, refresh=False):
            self.factory_slot_press = None
            self.enforce_scroll_bounds()
            return
        if event.type not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) or event.button != 1:
            return
        if pos is None or not self.panel_rect.collidepoint(pos):
            return
        pressed, self.factory_slot_press = self.factory_slot_press, None
        hit = self._slot_at(event.pos) if self.can_edit() else None
        if hit is None:
            return
        index, slot = hit
        line = self.country_data()["production"][index]
        if event.type == pygame.MOUSEBUTTONDOWN:
            self.factory_slot_press = line, slot
        elif pressed and pressed[0] is line and pressed[1] == slot:
            self.click_slot(index, slot)

    def cancel_pointer_input(self):
        super().cancel_pointer_input()
        self.factory_slot_press = None
        self.catalog_card_press = None
        for el in self.catalog_elements:
            if hasattr(el, "dragging"):
                el.dragging = False

    def _paint_catalog(self, target):
        old_clip = target.get_clip()
        dock.draw_frame(target, self.catalog_rect)
        target.set_clip(old_clip.clip(self.catalog_rect))
        try:
            title_font = fonts.get("heading2")
            target.blit(title_font.render("Add Line", True, c.UI_TEXT_BRIGHT),
                        (self.catalog_rect.x + self.PAD,
                         dock.TAB_Y + (dock.CLOSE_SIZE[1] - title_font.get_height()) // 2))
            self._draw_section_bars(target, "equipment", self.catalog_bars,
                                    self.catalog_scroll.content_rect, int(self.catalog_scroll_y),
                                    x_offset=DOCK_WIDTH)
            for el in self.catalog_elements:
                el.draw(target)
        finally:
            target.set_clip(old_clip)

    def draw_docked_panels(self, surface):
        super().draw_docked_panels(surface)
        if not (self.show_catalog and self.country_id is not None):
            return
        dock.draw_slid(surface, self.catalog_rect, self.catalog_slide.offset_x(), self._paint_catalog)

    def _draw_section_bars(self, surface, section_prefix, bars, content_rect, scroll, x_offset=0):
        heading_font = fonts.get("heading2")
        with scrolling.clip_scroll_region(surface, content_rect):
            for prefix, label, border, text_color, style in SECTION_PANELS:
                if prefix != section_prefix:
                    continue
                start_y = getattr(self, f"{prefix}_start_y", 0)
                end_y = getattr(self, f"{prefix}_end_y", 0)
                if end_y <= start_y:
                    continue

                panel = pygame.Rect(x_offset + PANEL_X, start_y + scroll - PANEL_PAD_TOP,
                                    PANEL_WIDTH, end_y - start_y + PANEL_PAD_TOP)
                if style is not None:
                    ui_elements.draw_pixel_background(surface, panel, PRODUCTION_PANEL_STYLES[style])
                if border is not None:
                    pygame.draw.rect(surface, border, panel, 2)
                surface.blit(heading_font.render(label, True, text_color),
                             (x_offset + PANEL_LABEL_X, start_y + scroll + PANEL_LABEL_OFFSET_Y))

            bar_font = fonts.get("small")
            for base_rect, stats, bar_type in bars:
                bar_rect = base_rect.move(0, scroll)
                if bar_type == "LINE":
                    self._draw_card(surface, stats, bar_rect)
                    continue
                if bar_type in ("EQUIPMENT", "CONVERT"):
                    self._draw_equipment_card(surface, stats, bar_rect)
                    continue
                ui_elements.draw_pixel_background(surface, bar_rect, PRODUCTION_PANEL_STYLES["stats"])
                pygame.draw.rect(surface, BAR_BORDER_COLOR, bar_rect, 1)
                self._draw_bar(surface, bar_font, stats, bar_rect)

    def additional_draw(self, surface):
        if self.country_id is None:
            return
        font = fonts.get("heading2")
        summary_y = HEADER_Y + 15
        x = self.PAD
        # Military factories, then dockyards: assigned / total.
        for naval, building in ((False, c.MILITARY_FACTORY), (True, c.DOCKYARD)):
            icon = symbol_loader.get_symbol(building, 1, fit_size=(SUMMARY_ICON_SIZE, SUMMARY_ICON_SIZE))
            if icon is not None:
                surface.blit(icon, icon.get_rect(midleft=(x, summary_y)))
                x += SUMMARY_ICON_SIZE + 8
            assigned = font.render(f"{self.assigned_factories(naval)} / {self.capacity[naval]}", True,
                                   c.COLOR_RESOURCE_MILITARY)
            surface.blit(assigned, assigned.get_rect(midleft=(x, summary_y)))
            x += assigned.get_width() + 16
        stocks = equipment.quantities(self.country_data().get("stockpile", {}))
        summary = "  ".join(f"{label} {queries.format_number(stocks[slot])}" for slot, label in (
            (equipment.RIFLES, "Rifles"), (equipment.TRUCKS, "Trucks"),
            (equipment.IFVS, "IFVs"), (equipment.ARMORED_CARS, "Cars"),
            (equipment.LIGHT_TANKS, "Light tanks"), (equipment.MBTS, "MBTs")))
        surface.blit(render_wrapped_lines(summary, fonts.get("tiny"), DOCK_WIDTH - 2 * self.PAD, c.UI_TEXT_LIGHT),
                     (self.PAD, HEADER_Y + HEADER_HEIGHT + 1))

        rect = self.scroll.content_rect
        self._draw_section_bars(surface, "lines", self.active_bars, rect, int(self.scroll_y))
        self.scroll.draw_scrollbar(surface, SCROLLBAR_X, rect.top, rect.height,
                                   SCROLLBAR_WIDTH, value=self.scroll_y)

    def _product_name(self, product):
        if product.slot in (equipment.RIFLES, equipment.TRUCKS):
            return product.label
        return queries.get_condensed_unit_name(product.source, self.unit_library, context=self.map_screen)

    def _draw_equipment_card(self, surface, stats, rect):
        """An equipment card, or the convert card (stats without a "product")."""
        product = stats.get("product")
        mouse = pygame.mouse.get_pos()
        can_add = self._can_add_card(stats)
        hovered = (can_add and self.catalog_scroll.content_rect is not None
                   and self.catalog_scroll.content_rect.collidepoint(mouse) and rect.collidepoint(mouse))
        ui_elements.draw_hud_frame(surface, rect,
                                   color=(42, 54, 42) if hovered else ART_COLOR,
                                   border_color=CELL_HOVER_COLOR if hovered else c.HUD_PANEL_BORDER)
        image = (_product_art(product, self.country_id, self.map_screen, EQUIPMENT_ART_BOX) if product
                 else _equipment_art(*CONVERT_ART, EQUIPMENT_ART_BOX))
        if image is not None:
            surface.blit(image, image.get_rect(center=(rect.x + 57, rect.centery)))
        font = fonts.get("small")
        name_color = c.UI_TEXT_BRIGHT if can_add else c.UI_TEXT_MUTED
        y = rect.centery - len(stats["name_lines"]) * font.get_height() // 2
        for line in stats["name_lines"]:
            surface.blit(font.render(line, True, name_color), (rect.x + EQUIPMENT_NAME_X, y))
            y += font.get_height()
        cost = font.render(f"{product.cost if product else c.SHIP_CONVERSION_COST:g}", True,
                           c.COLOR_GOLD_HIGHLIGHT if can_add else c.UI_TEXT_MUTED)
        surface.blit(cost, cost.get_rect(midright=(rect.right - 14, rect.centery)))

    def _draw_card(self, surface, card, rect):
        font = fonts.get("small")
        line = card["line"]
        model = line["product"]
        product = self.products.get(model)
        cost = queries.get_line_cost(line, self.products)

        # --- Header: priority, name, efficiency, factories ---
        header = pygame.Rect(rect.x, rect.y, rect.width, _header_height(rect))
        surface.fill(CARD_HEADER_COLOR, header)
        number = font.render(str(card["index"] + 1), True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(number, number.get_rect(midleft=(rect.x + CARD_PAD, header.centery)))
        y = header.centery - len(card["name_lines"]) * font.get_height() // 2
        for name_line in card["name_lines"]:
            surface.blit(font.render(name_line, True, c.UI_TEXT_BRIGHT), (rect.x + NAME_X, y))
            y += font.get_height()

        efficiency = pygame.Rect(rect.x + EFFICIENCY_X, header.centery - EFFICIENCY_HEIGHT // 2,
                                 EFFICIENCY_WIDTH, EFFICIENCY_HEIGHT)
        ui_elements.draw_progress_bar(surface, efficiency, line["efficiency"] / c.LINE_MAX_EFFICIENCY,
                                      EFFICIENCY_COLOR, border_color=BAR_BORDER_COLOR)
        percent_text = f"{round(line['efficiency'] * 100)}%"
        percent = fonts.get("tiny").render(percent_text, True, c.UI_TEXT_BRIGHT)
        percent_rect = percent.get_rect(center=efficiency.center)
        surface.blit(fonts.get("tiny").render(percent_text, True, (0, 0, 0)), percent_rect.move(1, 1))
        surface.blit(percent, percent_rect)
        count = font.render(f"{line['factories']}/{c.LINE_MAX_FACTORIES}", True, c.COLOR_RESOURCE_MILITARY)
        surface.blit(count, count.get_rect(center=(rect.x + PLUS_X - COUNT_WIDTH // 2, header.centery)))

        # --- Body: unit art with output and stock, then the factory grid ---
        body = pygame.Rect(rect.x, header.bottom, rect.width, CARD_BODY_HEIGHT)
        surface.fill(CARD_BODY_COLOR, body)
        art = _art_rect(rect)
        surface.fill(ART_COLOR, art)
        image = _product_art(product, self.country_id, self.map_screen) if product else None
        if image is not None:
            surface.blit(image, image.get_rect(center=(art.centerx, art.bottom - NEXT_BAR_SPACE - ART_BOX[1] // 2)))
        output = queries.get_line_output(line, self.country_data(), context=self.map_screen) / cost if cost else 0
        surface.blit(font.render(f"{output:.3f}/d", True, BAR_YIELD_COLOR), (art.x + CARD_PAD, art.y + 3))
        stock = self.country_data().get("stockpile", {}).get(model, 0)
        shortage = self.shortages[product.slot] if product else 0
        label = str(int(stock)) + (f" / -{shortage:.0f}" if shortage >= 0.5 else "")
        stock = font.render(label, True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(stock, stock.get_rect(topright=(art.right - CARD_PAD, art.y + 3)))
        # More than one item a day: the bar stays full, with moving stripes.
        many = output > 1
        progress = 1 if many else min(1, line["progress"] / cost) if cost else 0
        next_bar = pygame.Rect(art.x + CARD_PAD, art.bottom - NEXT_BAR_SPACE, art.width - 2 * CARD_PAD,
                               NEXT_BAR_HEIGHT)
        naval = queries.is_naval_line(line)
        ui_elements.draw_progress_bar(surface, next_bar, progress, NAVAL_NEXT_BAR_COLOR if naval else NEXT_BAR_COLOR,
                                      border_color=BAR_BORDER_COLOR)
        if many:
            _draw_stripes(surface, next_bar.inflate(-4, -4))

        icon = symbol_loader.get_symbol(c.DOCKYARD if naval else c.MILITARY_FACTORY, 1,
                                        fit_size=(GRID_ICON_SIZE, GRID_ICON_SIZE))
        mouse = pygame.mouse.get_pos()
        hover = self.can_edit() and self.scroll.content_rect.collidepoint(mouse)
        for slot in range(c.LINE_MAX_FACTORIES):
            cell = _cell_rect(rect, slot)
            filled = slot < line["factories"]
            surface.fill(CELL_FILLED_COLOR if filled else CELL_COLOR, cell)
            hovered = hover and cell.collidepoint(mouse)
            pygame.draw.rect(surface, CELL_HOVER_COLOR if hovered else CELL_BORDER_COLOR, cell, 1)
            if filled and icon is not None:
                surface.blit(icon, icon.get_rect(center=cell.center))
        pygame.draw.rect(surface, NAVAL_LINE_COLOR if naval else LAND_LINE_COLOR, rect, LINE_OUTLINE_WIDTH)

    def _draw_bar(self, surface, font, stats, rect):
        text = font.render(stats["text"], True, BAR_STAT_COLOR)
        if stats.get("right"):
            surface.blit(text, text.get_rect(midright=(rect.right - 8, rect.centery)))
        else:
            surface.blit(text, text.get_rect(midleft=(rect.x + 8, rect.centery)))
