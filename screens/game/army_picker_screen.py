"""Map pickers for an army's orders: its front, its offensive and its target area."""

import pygame

import data.constants as c
from data import queries
from map_logic.system32 import fronts
from ui.navigation.screen import MapOverlayScreen
from ui.rendering import overlay_renderer
from ui.rendering.font_manager import fonts
from ui.widgets.ui_elements import Button

#: kind -> (panel title, the province marker color)
KINDS = {
    "area": ("Create Target Area", (70, 220, 135)),
    "front": ("Choose Front", (100, 160, 240)),
    "offensive": ("Plan Offensive", (225, 60, 50)),
}


def give_front_orders(map_screen, army_id):
    """Put an army on its front (and on with its offensive) now, rather than
    at the next day; the day does it when one is running."""
    if map_screen.session.world_busy:
        return
    country = map_screen.session.player_country
    army = next((item for item in queries.get_armies(
        country, map_screen.world.nation_data, map_screen.world.map_data)
                 if item.get("id") == army_id), None)
    if army is not None:
        fronts.order_army(map_screen, country, army)
    map_screen.invalidate_map_presentation_cache()


class ArmyPickerScreen(MapOverlayScreen):
    """Pick provinces on the map for one army.

    "area": tiles the army covers and returns to when idle.
    "front": one click on another country's province; the army holds the
    border with that country.
    "offensive": the front country's provinces the army attacks toward.
    """

    overlay_alpha = 0
    CENTER_PANEL = False
    PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_INFO
    PANEL_SIZE = (660, 145)
    PANEL_TOP = 25
    SELECTION_MARKER_RADIUS = 7
    UNIT_BOX_ALPHA = 150

    def __init__(self, map_screen, army_id, kind="area"):
        panel = pygame.Rect(0, self.PANEL_TOP, *self.PANEL_SIZE)
        panel.centerx = c.SCREEN_WIDTH // 2
        self.kind = kind
        self.PANEL_TITLE = KINDS[kind][0]
        super().__init__(map_screen, panel)
        self.army_id = army_id
        army = self._army() or {}
        self.selected_ids = set(army.get("offensive" if kind == "offensive" else "defense_area", []))
        self.refresh_ui()

    def _army(self):
        return next((army for army in queries.get_armies(
            self.player, self.map_screen.world.nation_data, self.map_screen.world.map_data)
                     if army.get("id") == self.army_id), None)

    def _country_name(self, country):
        return self.map_screen.world.nation_data.get(country, {}).get("name", country)

    def refresh_ui(self):
        panel = self.panel_rect
        cancel = Button(panel.right - 136, panel.bottom - 44, "small", "grey", "Cancel",
                        self.exit_screen, font_preset="normal", sound_kind="back")
        if self.kind == "front":
            self.elements = [
                Button(panel.x + 24, panel.bottom - 44, (c.SIZES["medium"][0], c.SIZES["small"][1]), "orange",
                       "Clear Front", self.clear_front, font_preset="normal"),
                cancel,
            ]
            return
        self.elements = [
            # As tall as the buttons beside it: a full "medium" hangs below this short panel.
            Button(panel.x + 24, panel.bottom - 44, (c.SIZES["medium"][0], c.SIZES["small"][1]), "green", "Confirm",
                   self.confirm, font_preset="normal"),
            Button(panel.centerx - 25, panel.bottom - 44, "small", "orange", "Clear",
                   self.clear_selection, font_preset="normal"),
            cancel,
        ]

    def clear_selection(self):
        self.selected_ids.clear()

    def additional_events(self, event):
        super().additional_events(event)
        if (event.type != pygame.MOUSEBUTTONDOWN or event.button != 1
                or self.is_over_ui(event.pos)):
            return
        province = self.get_clicked_province(event.pos)
        if not province:
            return
        owner = province.get("owner", "Unclaimed")
        if self.kind == "front":
            if (owner in (self.player, "Unclaimed") or owner in c.UNPLAYABLE_NATIONS
                    or owner not in self.map_screen.world.nation_data):
                self.map_screen.show_feedback("Click a province of another country.")
                return
            self.set_front(owner)
            return
        if self.kind == "offensive":
            enemy = (self._army() or {}).get("front")
            if owner != enemy:
                self.map_screen.show_feedback(f"Pick provinces of {self._country_name(enemy)}.")
                return
        province_id = province["id"]
        if province_id in self.selected_ids:
            self.selected_ids.remove(province_id)
        else:
            self.selected_ids.add(province_id)

    def _can_order(self):
        if self.map_screen.can_select_map_units():
            return True
        self.map_screen.show_feedback("Armies cannot be given orders right now.")
        return False

    def _gone(self):
        self.map_screen.show_feedback("That army no longer exists.")
        self.exit_screen()

    def set_front(self, enemy):
        if not self._can_order():
            return
        army = queries.set_army_front(self.player, self.army_id, enemy,
                                      self.map_screen.world.nation_data, self.map_screen.world.map_data)
        if army is None:
            self._gone()
            return
        give_front_orders(self.map_screen, self.army_id)
        if enemy is None:
            self.map_screen.show_feedback(f"{army['name']} has no front.")
        elif not fronts.front_provinces(self.map_screen.world, self.player, enemy):
            self.map_screen.show_feedback(
                f"{army['name']} fronts {self._country_name(enemy)}, but no land of ours borders it.")
        else:
            self.map_screen.show_feedback(f"{army['name']} holds the front with {self._country_name(enemy)}.")
        self.exit_screen()

    def clear_front(self):
        self.set_front(None)

    def confirm(self):
        if not self._can_order():
            return
        world = self.map_screen.world
        if self.kind == "offensive":
            army = queries.set_army_offensive(self.player, self.army_id, list(self.selected_ids),
                                              world.nation_data, world.map_data)
            if army is None:
                self._gone()
                return
            give_front_orders(self.map_screen, self.army_id)
            enemy = self._country_name(army["front"])
            if not army["offensive"]:
                self.map_screen.show_feedback(f"{army['name']} holds its front.")
            elif queries.are_at_war(self.player, army["front"], world.nation_data):
                self.map_screen.show_feedback(f"{army['name']} attacks {enemy}.")
            else:
                self.map_screen.show_feedback(f"{army['name']} will attack once at war with {enemy}.")
            self.exit_screen()
            return
        army = queries.set_army_defense_area(
            self.player, self.army_id, list(self.selected_ids), world.nation_data, world.map_data)
        if army is None:
            self._gone()
            return
        queued = queries.queue_army_defense_orders(self.map_screen, self.player, self.army_id)
        self.map_screen.invalidate_map_presentation_cache()
        tile_word = "tile" if len(army["defense_area"]) == 1 else "tiles"
        self.map_screen.show_feedback(
            f"Target area saved: {len(army['defense_area'])} {tile_word}; "
            f"{queued} route(s) queued.")
        self.exit_screen()

    def draw(self, surface):
        # The picker is the only map view that deliberately makes force boxes
        # translucent.  It is an ephemeral rendering flag, restored even if a
        # draw path raises, so ordinary planning presentation stays opaque.
        previous_alpha = getattr(self.map_screen, "_target_area_unit_box_alpha", None)
        self.map_screen._target_area_unit_box_alpha = self.UNIT_BOX_ALPHA
        try:
            super().draw(surface)
        finally:
            if previous_alpha is None:
                del self.map_screen._target_area_unit_box_alpha
            else:
                self.map_screen._target_area_unit_box_alpha = previous_alpha

    def _instructions(self, army_name):
        army = self._army() or {}
        if self.kind == "front":
            current = army.get("front")
            now = f" Now: {self._country_name(current)}." if current else ""
            return (f"Click a province of the country {army_name} should hold the border with.{now}",
                    "Its divisions spread along that border, most where the enemy is strongest.")
        count = f"{len(self.selected_ids)} tile{'s' if len(self.selected_ids) != 1 else ''} selected"
        if self.kind == "offensive":
            enemy = self._country_name(army.get("front"))
            return (f"Select provinces of {enemy} for {army_name} to take. Confirm attacks.", count)
        return (f"Select target tiles for {army_name}. Confirming gives its units orders now.", count)

    def draw_content(self, surface):
        for province_id in self.selected_ids:
            overlay_renderer.draw_map_highlight(
                surface, self.map_screen, province_id, KINDS[self.kind][1],
                base_radius=self.SELECTION_MARKER_RADIUS)
        self.draw_panel(surface)
        text_font = fonts.get("normal")
        army = self._army()
        instructions, detail = self._instructions(army.get("name", "Army") if army else "Army")
        surface.blit(text_font.render(instructions, True, c.UI_TEXT_LIGHT),
                     (self.panel_rect.x + 24, self.panel_rect.y + 52))
        surface.blit(text_font.render(detail, True, c.COLOR_GOLD_HIGHLIGHT),
                     (self.panel_rect.x + 24, self.panel_rect.y + 82))
