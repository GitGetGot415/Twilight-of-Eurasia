"""The Diplomacy panel, for any country, the player's own too, as HoI4 shows it.

A country's flag opens it: on a state panel, in the Politics panel, or in this
one; so does clicking the country on the map while it is open. Only the
player's flag in the top corner opens Politics instead. The header shows the
flag, name, faction and leader, the opinions between the country and the
player, and the victory points it has lost. The Diplomacy tab shows the leader,
focus and national spirits, the country's relations as rows of an icon and
flags, and the actions the player can take towards it (actions.TAKEN); the
player's own country has neither opinions nor actions. An action shows a cross while it is not allowed,
else its political power cost; hovering a greyed one says why. The Details tab
holds the Military and Economy cards.
"""
import pygame

import data.constants as c
from data import queries
from map_logic.diplomacy import actions, peace
from screens.game import politics
from screens.game.country_summary import CountrySummary
from ui.bars import resource_hud
from ui.information import tooltip
from ui.rendering import symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons, scrolling
from ui.widgets.text_utils import fit_text, render_wrapped_lines
from ui.widgets.ui_elements import Button, HudButton, draw_pixel_panel

RELATION_FACTORS = {
    "war": "At war",
    "faction": "Same faction",
    "shared_enemy": "Shared enemy",
    "overlord": "Overlord's view of subject",
    "subject": "Subject's view of overlord",
}
TEMPORARY_RELATION_FACTORS = {
    "recent_war": "Recent war",
    "recent_faction": "Recent faction departure",
    "general": "General opinion",
}

HEADER_HEIGHT = 54
HEADER_FLAG = (78, 52)
OPINION_WIDTH = 150
OPINION_FLAG = (24, 16)
VP_WIDTH = 62
BOX_ICON = 18
TAB_HEIGHT = 26
PORTRAIT_SIZE = 100
SPIRIT_ROW_HEIGHT = 52
COLUMN_GAP = 8
COLUMN_PAD = 6
ACTION_HEIGHT = 30
ACTION_GAP = 4
CROSS_SIZE = 16
PP_ICON_SIZE = 14
# A relation row: its icon, an arrow for the direction of a guarantee or
# access, then the flags.
ROW_ICON = 24
ROW_ARROW = 10
ROW_FLAGS_X = ROW_ICON + ROW_ARROW + 10


def _relation_factor_text(world, kind, detail):
    if kind == "disputes":
        return f"Disputed provinces ({detail})"
    if kind == "temporary":
        name, entry = detail
        label = TEMPORARY_RELATION_FACTORS.get(name, "Other opinion modifier")
        decay, days = queries.modifier_decay(entry), queries.modifier_days(entry)
        timing = []
        if decay:
            timing.append(f"fades {decay}/30d")
        if days is not None:
            timing.append(f"until {world.time_manager.date_string_in_days(days)}")
        return f"{label} ({', '.join(timing)})" if timing else label
    return RELATION_FACTORS[kind]


def _draw_arrow(surface, color, left, centery, width, pointing_right):
    """A small arrow: a shaft and a head."""
    right = left + width
    tip, back = (right, left) if pointing_right else (left, right)
    head = 4 if pointing_right else -4
    pygame.draw.line(surface, color, (back, centery), (tip, centery), 2)
    pygame.draw.polygon(surface, color, [(tip, centery), (tip - head, centery - 4), (tip - head, centery + 4)])


class ActionButton(Button):
    """A row of the actions column: the action's name, then a cross while it
    is not allowed, else its political power cost (red when unaffordable)."""

    def __init__(self, rect, label, cost, blocked, callback):
        super().__init__(rect.x, rect.y, rect.size, "blue", "", callback, font_preset="small")
        self.label, self.cost, self.blocked = label, cost, blocked

    def draw(self, surface):
        if not self.visible:
            return
        super().draw(surface)
        font = fonts.get("small")
        right, centery = self.rect.right - 8, self.rect.centery
        if self.blocked:
            icon = symbol_loader.get_symbol("NO", 1, fit_size=(CROSS_SIZE, CROSS_SIZE))
            if icon is not None:
                icon_rect = icon.get_rect(midright=(right, centery))
                surface.blit(icon, icon_rect)
                right = icon_rect.left - 6
        else:
            color = c.COLOR_DANGER_RED if self.disabled else c.COLOR_RESOURCE_POLITICAL_POWER
            cost = font.render(str(self.cost), True, color)
            cost_rect = cost.get_rect(midright=(right, centery))
            surface.blit(cost, cost_rect)
            right = cost_rect.left - 4
            icon = symbol_loader.get_symbol("Political Power", 1, fit_size=(PP_ICON_SIZE, PP_ICON_SIZE))
            if icon is not None:
                icon_rect = icon.get_rect(midright=(right, centery))
                surface.blit(icon, icon_rect)
                right = icon_rect.left - 6
        left = self.rect.x + 8
        label = font.render(fit_text(self.label, font, right - left), True,
                            c.UI_TEXT_MUTED if self.disabled else c.UI_TEXT_BRIGHT)
        surface.blit(label, label.get_rect(midleft=(left, centery)))


class DiplomacyScreen(politics.PoliticsScreen):
    STATE = "DIPLOMACY"
    PANEL_TITLE = "Diplomacy"
    PANEL_WIDTH = 560
    SCROLLBAR_WIDTH = 8
    OWN = False
    SUBPANELS = ("FOCUS_TREE",)
    follows_map_country = True

    def __init__(self):
        super().__init__()
        self.tab = "diplomacy"
        # Hover areas outside the scrolling body, in screen coordinates.
        self.fixed_hovers = []
        self.static = []
        self.boxes = []

    def entered_country(self):
        self.tab = "diplomacy"
        return self.map_screen.diplomacy_country

    def show_country(self, country_id):
        """A country's flag, or a click on it on the map, shows it here."""
        if country_id != self.country_id:
            self.country_id = country_id
            self.scroll.value = 0
            self.refresh_ui()

    def show_tab(self, tab):
        self.tab = tab
        self.scroll.value = 0
        self.refresh_ui()

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        self.fixed_hovers, self.static, self.boxes = [], [], []
        world = self.map_screen.world
        nation = world.nation_data.get(self.country_id)
        if not nation:
            self.body = None
            return
        pad = self.PAD
        width = self.panel_rect.width - 2 * pad
        bottom = self.panel_rect.bottom - pad
        self._header(nation)

        tab_y = self.CONTENT_TOP + HEADER_HEIGHT + pad
        tab_width = (width - ACTION_GAP) // 2
        for index, (tab, label) in enumerate((("diplomacy", "Diplomacy"), ("details", "Details"))):
            button = HudButton(pad + index * (tab_width + ACTION_GAP), tab_y, (tab_width, TAB_HEIGHT), label,
                               lambda tab=tab: self.show_tab(tab), tab=True, font_preset="small")
            button.is_selected = tab == self.tab
            self.elements.append(button)
        y = tab_y + TAB_HEIGHT + pad

        if self.tab == "details":
            self.columns = ()
            rect = pygame.Rect(pad, y, width - self.SCROLLBAR_WIDTH - 4, bottom - y)
        else:
            y = self._leader(nation, y)
            y = self._spirit_row(nation, y, width)
            column = (width - COLUMN_GAP) // 2
            left = pygame.Rect(pad, y, column, bottom - y)
            right = pygame.Rect(left.right + COLUMN_GAP, y, width - column - COLUMN_GAP, bottom - y)
            self.columns = (left, right)
            rect = pygame.Rect(left.x + COLUMN_PAD, left.y + COLUMN_PAD,
                               left.width - 2 * COLUMN_PAD - self.SCROLLBAR_WIDTH - 4, left.height - 2 * COLUMN_PAD)
            self._actions(right)
        self.scroll.content_rect = rect

        time_manager = world.time_manager
        stamp = (self.country_id, self.tab, self.map_screen._economy_revision, world.diplomacy_revision,
                 time_manager.year, time_manager.month_index, time_manager.day)
        if self.body_stamp != stamp:
            self.body = self._build_body(rect.width)
            self.body_stamp = stamp
        self.scroll.limit = min(0, rect.height - self.body.get_height())
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

    # ------------------------------------------------------------------ #
    #                         FIXED PARTS                                #
    # ------------------------------------------------------------------ #

    def _text(self, text, preset, color, position, width):
        font = fonts.get(preset)
        self.static.append((font.render(fit_text(text, font, width), True, color), position))
        return position[1] + font.get_height()

    def _header(self, nation):
        """Flag, name, faction and leader, then the opinion box and the victory point box."""
        world = self.map_screen.world
        nation_data = world.nation_data
        pad, top = self.PAD, self.CONTENT_TOP
        self.header_flag = pygame.Rect(pad, top + (HEADER_HEIGHT - HEADER_FLAG[1]) // 2, *HEADER_FLAG)
        vp_rect = pygame.Rect(self.panel_rect.right - pad - VP_WIDTH, top, VP_WIDTH, HEADER_HEIGHT)
        opinion_rect = pygame.Rect(vp_rect.left - politics.ITEM_GAP - OPINION_WIDTH, top, OPINION_WIDTH, HEADER_HEIGHT)
        x = self.header_flag.right + pad
        width = opinion_rect.left - pad - x
        y = self._text(queries.get_country_display_name(self.country_id, nation_data), "normal",
                       c.UI_TEXT_BRIGHT, (x, top), width)
        faction = queries.get_country_faction(self.country_id, nation_data)
        y = self._text(faction or "No faction", "small", c.UI_TEXT_LIGHT, (x, y + 1), width)
        self._text(nation.get("leader_name", ""), "small", c.UI_TEXT_MUTED, (x, y + 1), width)

        self._opinion_box(opinion_rect)
        lost = peace.surrender_progress(world, self.country_id)
        self.boxes.append(lambda surface: self._draw_vp(surface, vp_rect, lost))
        self.fixed_hovers.append((vp_rect, [(("Victory points lost", c.UI_TEXT_BRIGHT),),
                                            ((f"{lost:.0%} / {peace.CAPITULATE_AT:.0%}", c.UI_TEXT_LIGHT),)]))

    def _opinion_box(self, rect):
        """Their opinion of the player above the player's of them, as HoI4's flags and arrows."""
        world = self.map_screen.world
        nation_data = world.nation_data
        player = self.map_screen.session.player_country
        # The player's own country has no opinion box.
        if player not in nation_data or player in c.UNPLAYABLE_NATIONS or player == self.country_id:
            return
        theirs, yours = queries.get_mutual_relation_breakdowns(self.country_id, player, nation_data,
                                                               world.id_to_province)
        name = queries.get_country_display_name(self.country_id, nation_data)
        rows = []
        half = rect.height // 2
        for index, (giver, taker, title, factors) in enumerate((
                (self.country_id, player, f"{name}'s opinion of you", theirs),
                (player, self.country_id, f"Your opinion of {name}", yours))):
            hit = pygame.Rect(rect.x, rect.y + index * half, rect.width, half)
            reasons = [(_relation_factor_text(world, kind, detail), value) for kind, value, detail in factors if value]
            score = sum(value for _, value in reasons)
            rows.append((hit, giver, taker, score))
            lines = [((title, c.UI_TEXT_BRIGHT),)]
            lines += [((f"{label}  ", c.UI_TEXT_LIGHT), (f"{value:+d}", resource_hud.pp_gain_color(value)))
                      for label, value in reasons]
            self.fixed_hovers.append((hit, lines))
        self.boxes.append(lambda surface: self._draw_opinions(surface, rect, rows))

    def _draw_opinions(self, surface, rect, rows):
        font = fonts.get("small")
        nation_data = self.map_screen.world.nation_data
        draw_pixel_panel(surface, rect, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
        for hit, giver, taker, score in rows:
            x = hit.x + 8
            flag_y = hit.centery - OPINION_FLAG[1] // 2
            x = flag_icons.draw_flag(surface, giver, nation_data, x, flag_y, OPINION_FLAG)
            _draw_arrow(surface, c.UI_TEXT_LIGHT, x, hit.centery, 14, True)
            flag_icons.draw_flag(surface, taker, nation_data, x + 20, flag_y, OPINION_FLAG)
            number = font.render(f"{score:+d}" if score else "0", True, resource_hud.pp_gain_color(score))
            surface.blit(number, number.get_rect(midright=(hit.right - 8, hit.centery)))

    @staticmethod
    def _draw_vp(surface, rect, lost):
        draw_pixel_panel(surface, rect, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
        icon = symbol_loader.get_symbol("Star", 1, fit_size=(BOX_ICON, BOX_ICON))
        if icon is not None:
            surface.blit(icon, icon.get_rect(midtop=(rect.centerx, rect.y + 6)))
        text = fonts.get("small").render(f"{lost:.0%}", True, c.COLOR_DANGER_RED if lost else c.UI_TEXT_LIGHT)
        surface.blit(text, text.get_rect(midbottom=(rect.centerx, rect.bottom - 5)))

    def _leader(self, nation, y):
        """The portrait, then the leader's title above the focus button."""
        pad = self.PAD
        self.portrait_rect = pygame.Rect(pad, y, PORTRAIT_SIZE, PORTRAIT_SIZE)
        portrait = queries.load_country_image(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                              is_portrait=True, country_name=self.country_id)
        self.portrait = pygame.transform.scale(portrait, self.portrait_rect.size)
        x = self.portrait_rect.right + pad
        text_width = self.panel_rect.right - pad - x
        self.leader_rect = pygame.Rect(x, y, text_width, PORTRAIT_SIZE - self.FOCUS_HEIGHT - pad)
        title = render_wrapped_lines(nation.get("leader_title", "").strip(), fonts.get("small"), text_width - 16,
                                     c.UI_TEXT_LIGHT, max_lines=2, ellipsis="...")
        self.static.append((title, title.get_rect(midleft=(x + 8, self.leader_rect.centery))))
        self.elements.append(self.focus_button(x, self.portrait_rect.bottom - self.FOCUS_HEIGHT, text_width))
        return self.portrait_rect.bottom + pad

    def _spirit_row(self, nation, y, width):
        """National Spirit on the left, then one tile per national modifier."""
        rect = pygame.Rect(self.PAD, y, width, SPIRIT_ROW_HEIGHT)
        self.spirit_rect = rect
        font = fonts.get("small")
        label = font.render("National Spirit", True, c.UI_TEXT_MUTED)
        self.static.append((label, label.get_rect(midleft=(rect.x + 8, rect.centery))))
        self.spirit_tiles = []
        spirits = nation.get("modifiers", {})
        left = rect.x + 8 + label.get_width() + 16
        size = politics.SPIRIT_SIZE
        room = rect.right - 6 - left
        step = (min(size + politics.ITEM_GAP, (room - size) / (len(spirits) - 1))
                if len(spirits) > 1 else 0)
        for index, (modifier_id, entry) in enumerate(spirits.items()):
            hit = pygame.Rect(left + round(index * step), rect.centery - size // 2, size, size)
            stats = entry.get("stats", {})
            icon = symbol_loader.get_symbol(
                politics.SPIRIT_ICONS.get(next(iter(stats), None), politics.SPIRIT_FALLBACK_ICON), 1,
                fit_size=(politics.SPIRIT_ICON_SIZE, politics.SPIRIT_ICON_SIZE))
            self.spirit_tiles.append((hit, icon))
            self.fixed_hovers.append((hit, self._spirit_lines(modifier_id, entry)))
        return rect.bottom + self.PAD

    def _actions(self, rect):
        """One button per action of actions.TAKEN towards the country shown."""
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        # The player takes no actions towards itself.
        if player not in world.nation_data or player == self.country_id:
            return
        locked = actions.locked_reason(world, player)
        y = rect.y + COLUMN_PAD
        for pair in actions.TAKEN:
            action = next((other for other in pair[1:]
                           if not actions.ACTIONS[other].check(world, player, self.country_id)), pair[0])
            definition = actions.ACTIONS[action]
            blocked = locked or actions.check(self.map_screen, player, self.country_id, action, scripted=False)
            reason = actions.take_reason(self.map_screen, player, self.country_id, action)
            button = ActionButton(pygame.Rect(rect.x + COLUMN_PAD, y, rect.width - 2 * COLUMN_PAD, ACTION_HEIGHT),
                                  definition.label, definition.cost, bool(blocked),
                                  lambda action=action: self.take(action))
            button.disabled = bool(reason)
            self.elements.append(button)
            if reason:
                self.fixed_hovers.append((button.rect, [((reason[0].upper() + reason[1:], c.UI_TEXT_LIGHT),)]))
            y += ACTION_HEIGHT + ACTION_GAP

    def take(self, action):
        session = self.map_screen.session
        if session.world_busy or session.is_saving:
            return
        _done, message = actions.take(self.map_screen, session.player_country, self.country_id, action)
        self.map_screen.show_feedback(message)
        self.map_screen.invalidate_map_presentation_cache()
        self.map_screen.refresh_diplomacy_maps()
        self.refresh_menu_row()
        self.body_stamp = None
        self.refresh_ui()

    # ------------------------------------------------------------------ #
    #                     THE SCROLLING BODY                             #
    # ------------------------------------------------------------------ #

    def _build_body(self, width):
        self.width = width
        self.ops, self.hovers, self.flags, self.body_buttons = [], [], [], []
        if self.tab == "details":
            summary = CountrySummary(self.map_screen, self.country_id, width)
            body = pygame.Surface((width, summary.height), pygame.SRCALPHA)
            summary.draw(body, 0, 0)
            return body
        y = 0
        for icon, arrow, caption, countries, notes in self._rows():
            if countries:
                y = self._icon_row(icon, arrow, caption, countries, y, notes)
        body = pygame.Surface((width, max(1, y)), pygame.SRCALPHA)
        for op in self.ops:
            op(body)
        self.ops = []
        return body

    def _rows(self):
        """(icon, arrow, caption, countries, notes) for each relation row. The
        arrow points away from the country for what it gives, towards it for what it gets."""
        world = self.map_screen.world
        nation_data = world.nation_data
        country = nation_data[self.country_id]
        rows = []
        faction = queries.get_country_faction(self.country_id, nation_data)
        if faction:
            rows.append(("Faction", None, faction, *self.faction_members(faction)))
        master = country.get("master", "")
        if master:
            rows.append(("King", None, "Overlord", [master],
                         {master: [country.get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]}))
        puppets = list(country.get("puppets", []))
        rows.append(("Pawn", None, "Subjects", puppets,
                     {puppet: [nation_data.get(puppet, {}).get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]
                      for puppet in puppets}))
        rows.append(("Attack", None, "War", queries.get_enemies(self.country_id, nation_data), None))
        icons = {"Truce": ("Clock", None), "Guaranteeing": ("Shield", "right"), "Guaranteed by": ("Shield", "left"),
                 "Grants access": ("Key", "right"), "Has access": ("Key", "left")}
        for caption, countries, notes in self.relation_rows():
            rows.append((*icons[caption], caption, countries, notes))
        return rows

    def _icon_row(self, icon_name, arrow, caption, countries, y, notes):
        icon = symbol_loader.get_symbol(icon_name, 1, fit_size=(ROW_ICON, ROW_ICON))
        hit = pygame.Rect(0, y, ROW_FLAGS_X - 4, politics.FLAG_SIZE[1])
        self.ops.append(lambda surface: self._draw_row_icon(surface, hit, icon, arrow))
        self.hovers.append((hit, [((caption, c.UI_TEXT_BRIGHT),)]))
        self.add_flags(countries, ROW_FLAGS_X, y, self.width - ROW_FLAGS_X, notes)
        return y + politics.FLAG_SIZE[1] + politics.ITEM_GAP

    @staticmethod
    def _draw_row_icon(surface, hit, icon, arrow):
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=(hit.x + ROW_ICON // 2, hit.centery)))
        if arrow:
            _draw_arrow(surface, c.UI_TEXT_LIGHT, hit.x + ROW_ICON + 2, hit.centery, ROW_ARROW, arrow == "right")

    # ------------------------------------------------------------------ #
    #                         DRAWING                                    #
    # ------------------------------------------------------------------ #

    def additional_draw(self, surface):
        if self.body is None:
            return
        nation_data = self.map_screen.world.nation_data
        flag_icons.draw_flag(surface, self.country_id, nation_data, *self.header_flag.topleft, self.header_flag.size)
        for box in self.boxes:
            box(surface)
        if self.tab == "diplomacy":
            surface.blit(self.portrait, self.portrait_rect)
            pygame.draw.rect(surface, c.HUD_PANEL_BORDER, self.portrait_rect, 1)
            for rect in (self.leader_rect, self.spirit_rect, *self.columns):
                draw_pixel_panel(surface, rect, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
            for hit, icon in self.spirit_tiles:
                self._draw_spirit(surface, hit, icon)
        surface.blits(self.static, doreturn=False)

        rect = self.scroll.content_rect
        with scrolling.clip_scroll_region(surface, rect):
            surface.blit(self.body, (rect.x, rect.y + self.scroll.value))
            self._draw_flags(surface, rect)
        self.draw_list_scrollbar(surface, rect.right + 4, rect.top, rect.height, width=self.SCROLLBAR_WIDTH)

    def draw(self, surface):
        super().draw(surface)
        if (self.body is None or self.live_content_busy or self.map_screen.session.thread_error
                or self.panel_slide.active or not pygame.mouse.get_focused()):
            return
        position = pygame.mouse.get_pos()
        if self.scroll.content_rect.collidepoint(position):
            return
        lines = next((lines for hit, lines in self.fixed_hovers if hit.collidepoint(position)), None)
        if lines:
            font = fonts.get("small")
            tooltip.draw_text_tooltip(surface, [tooltip.render_segments(font, line) for line in lines], position)
