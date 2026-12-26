"""The Politics panel, for the player's own country, as HoI4's Political panel shows it.

The player's flag opens it, titled with the country's name. The leader's
portrait sits at the top left with their name and title on a banner under it;
on the player's own country a brush in the portrait's corner opens the
leader's name, title and portrait for editing (ui/panels/leader_editor.py);
beside it come the national focus, the national spirits (the country's
modifiers) and the faction; outside one, Create Faction (actions.create_faction)
in its place, with a bar of its progress while it is formed. A row of buttons
opens the faction's territories, the subjects and the Manage faction window
(rename, leave or disband the faction), each greyed when it does not apply.
Under them, sections with a header each: the country's relations as rows of an
icon and flags, then its Military and Economy cards. Clicking a country's flag
opens the Diplomacy panel on it (screens/game/diplomacy.py), which builds on
this one.
"""
from math import ceil

import pygame

import data.constants as c
from data import queries
from map_logic import decisions, focus_trees, modifiers
from map_logic.diplomacy import actions, faction_actions, guarantees, peace
from screens.game.country_summary import CountrySummary
from ui import dialogs, sound_effects
from ui.dialogs.base import DialogScreen, open_dialog
from ui.bars import resource_hud
from ui.information import tooltip
from ui.navigation import screen_runner
from ui.navigation.screen import DockedPanelScreen
from ui.panels.leader_editor import LEADER_FIELDS, LeaderEditScreen
from ui.rendering import country_names, symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons, scrolling
from ui.widgets.text_utils import render_wrapped_lines, wrap_text
from ui.widgets.ui_elements import Button, HudButton, draw_hud_button, draw_pixel_panel, draw_progress_bar

# A national spirit's icon comes from its first stat.
SPIRIT_ICONS = {
    "pp_gain": "Political Power",
    "construction_speed": "Civillian Factory",
    "military_factory_output": "Military Factory",
    "dockyard_output": "Dockyard",
    "research_speed": "Research",
    "manpower_factor": "Infantry",
    "combat_attack": "Target",
    "training_speed": "Clock",
    "movement_speed": "Truck",
}
SPIRIT_FALLBACK_ICON = "Star"

# The brush in the portrait's top left corner that opens the leader's editor.
LEADER_EDIT_BUTTON = 24
LEADER_EDIT_ICON = 16
LEADER_EDIT_INSET = 4

SPIRIT_SIZE = 40
SPIRIT_ICON_SIZE = 28
# A row's flags sit side by side while they fit, then overlap. The one under
# the pointer is drawn on top.
FLAG_SIZE = (60, 40)
FLAG_HOVER_BORDER = 2
ITEM_GAP = 6
SECTION_GAP = 10

# The top block: the portrait with the leader's banner under it, and beside
# them the focus, the national spirits and the faction.
BANNER_HEIGHT = 40
SPIRIT_LABEL_HEIGHT = 20
SPIRIT_BOX_HEIGHT = SPIRIT_LABEL_HEIGHT + SPIRIT_SIZE + 6
BOX_ICON = 18
BUTTON_ROW_HEIGHT = 26
SECTION_HEADER_HEIGHT = 26
# The focus box: the focus's name and a bar of its progress.
FOCUS_INSET = 6
FOCUS_BAR_HEIGHT = 8
# A relation row: its icon, an arrow for the direction of a guarantee or
# access, then the flags.
ROW_ICON = 24
ROW_ARROW = 10
ROW_FLAGS_X = ROW_ICON + ROW_ARROW + 10
# The Military and Economy cards' section headers: title and icon.
SUMMARY_SECTIONS = (("Military", "Infantry"), ("Economy", "Civillian Factory"))


def _flag_step(count, width):
    """The distance between the flags of a row of count flags, so the row fits in width."""
    return min(FLAG_SIZE[0] + ITEM_GAP, (width - FLAG_SIZE[0]) / (count - 1)) if count > 1 else 0


def draw_arrow(surface, color, left, centery, width, pointing_right):
    """A small arrow: a shaft and a head."""
    right = left + width
    tip, back = (right, left) if pointing_right else (left, right)
    head = 4 if pointing_right else -4
    pygame.draw.line(surface, color, (back, centery), (tip, centery), 2)
    pygame.draw.polygon(surface, color, [(tip, centery), (tip - head, centery - 4), (tip - head, centery + 4)])


class FocusBox(Button):
    """The national focus: its name and, once one is chosen, a bar of its progress
    with the days left. rect's height is the least it takes; a name of several
    lines makes it taller."""

    def __init__(self, rect, name, progress, days_left, callback):
        font = fonts.get("normal")
        self.lines = wrap_text(name, font, rect.width - 16)
        needed = (2 * FOCUS_INSET + len(self.lines) * font.get_height()
                  + (FOCUS_BAR_HEIGHT + 4 if progress is not None else 0))
        super().__init__(rect.x, rect.y, (rect.width, max(rect.height, needed)), "blue", name, callback,
                         font_preset="normal")
        self.progress, self.days_left = progress, days_left

    def draw(self, surface):
        if not self.visible:
            return
        rect = self.rect
        hovered = not self.disabled and rect.collidepoint(pygame.mouse.get_pos())
        draw_hud_button(surface, rect, hovered=hovered, pressed=hovered and self.is_pressed,
                        disabled=self.disabled, gold=True)
        font = fonts.get("normal")
        color = c.UI_TEXT_MUTED if self.disabled else c.HUD_TEXT_COLOR
        left = rect.x + 8
        lines = [font.render(line, True, color) for line in self.lines]
        # Without a bar the name is centred; with one it sits above it.
        y = (rect.centery - len(lines) * font.get_height() // 2 if self.progress is None
             else rect.y + FOCUS_INSET)
        for line in lines:
            surface.blit(line, (left, y))
            y += font.get_height()
        if self.progress is None:
            return
        days = (fonts.get("small").render(f"{self.days_left}d", True, c.UI_TEXT_LIGHT)
                if self.days_left is not None else None)
        bar_right = rect.right - 8 - (days.get_width() + 6 if days else 0)
        bar = pygame.Rect(left, rect.bottom - FOCUS_INSET - FOCUS_BAR_HEIGHT - 2, bar_right - left, FOCUS_BAR_HEIGHT)
        draw_progress_bar(surface, bar, self.progress)
        if days:
            surface.blit(days, days.get_rect(midleft=(bar.right + 6, bar.centery)))


class FactionDialog(DialogScreen):
    """The Manage faction window: rename, leave or disband the country's faction,
    as rows of the Diplomacy panel's actions column. A row is greyed while it is
    not allowed, and hovering it says why. Answers with the row's key: RENAME or
    the diplomatic action."""
    BOX_MAX_W = 320
    #: The first row's top, below the box top.
    ROWS_DY = 60

    def __init__(self, surface, map_screen, country):
        # Imported here: the Diplomacy panel builds on this module.
        from screens.game.diplomacy import ACTION_GAP, ACTION_HEIGHT, ActionButton

        world = map_screen.world
        rename_reason = actions.leader_reason(world.nation_data, country, "rename it")
        rows = [("RENAME", "Rename faction", 0, bool(rename_reason), rename_reason)]
        for action in ("LEAVE_FACTION", "DISBAND_FACTION"):
            definition = actions.ACTIONS[action]
            blocked = actions.locked_reason(world, country) or actions.check(map_screen, country, country, action)
            rows.append((action, definition.label, definition.cost, bool(blocked),
                         actions.take_reason(map_screen, country, country, action)))
        super().__init__(surface, "Faction", "", extra_h=len(rows) * (ACTION_HEIGHT + ACTION_GAP))
        self.reasons = []
        x = self.panel_rect.x + self.TEXT_MARGIN
        y = self.panel_rect.y + self.ROWS_DY
        for key, label, cost, blocked, reason in rows:
            button = ActionButton(pygame.Rect(x, y, self.panel_rect.width - 2 * self.TEXT_MARGIN, ACTION_HEIGHT),
                                  label, cost, blocked, lambda key=key: self.answer(key))
            button.disabled = bool(reason)
            self.elements.append(button)
            if reason:
                self.reasons.append((button.rect, reason))
            y = button.rect.bottom + ACTION_GAP
        self.add_button(pygame.Rect(self.panel_rect.centerx - 60, self.panel_rect.bottom - 55, 120, 40), "Back",
                        (0, 100, 150), (0, 140, 190), self.cancel, sound_kind="back")

    def draw(self, surface):
        super().draw(surface)
        position = pygame.mouse.get_pos()
        reason = next((reason for rect, reason in self.reasons if rect.collidepoint(position)), None)
        if reason:
            font = fonts.get("small")
            tooltip.draw_text_tooltip(surface, [tooltip.render_segments(font, ((reason, c.UI_TEXT_LIGHT),))],
                                      position)


class PoliticsScreen(DockedPanelScreen):
    STATE = "POLITICS"
    exit_on_province_selection = True
    PANEL_TITLE = "Politics"
    PANEL_WIDTH = 440
    PORTRAIT_SIZE = 120
    FOCUS_HEIGHT = 56
    SCROLLBAR_WIDTH = 12
    OVERLORD_ICON = "King"
    #: Whether the panel shows the player's own country.
    OWN = True
    #: The screens this panel opens; coming back from one keeps the country shown.
    SUBPANELS = ("FOCUS_TREE", "PUPPETS", "FACTION_TERRITORIES")

    def __init__(self):
        super().__init__()
        self.country_id = None
        self.body = None
        self.body_stamp = None
        self.hovers = []
        self.flags = []
        self.raised_flag = self.pressed_flag = None
        # Drawn and hovered outside the scrolling body, in screen coordinates.
        self.static = []
        self.fixed_hovers = []
        self.boxes = []

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.scroll.cancel()
        if previous not in [app.states[state] for state in self.SUBPANELS]:
            self.scroll.value = 0
            self.country_id = self.entered_country()
        self.body_stamp = None
        self.refresh_ui()

    def entered_country(self):
        return self.map_screen.session.player_country

    def get_panel_title(self):
        if self.country_id is None:
            return self.PANEL_TITLE
        name = queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data)
        return f"{self.PANEL_TITLE} · {name}"

    def show_country(self, country_id):
        """A country's flag opens the Diplomacy panel on it."""
        self.map_screen.open_country(country_id, screen=self)

    # ------------------------------------------------------------------ #
    #              SHARED WITH THE DIPLOMACY PANEL                       #
    # ------------------------------------------------------------------ #

    def _begin(self):
        """Clear the panel for a new layout. Returns the record of the country shown, or None."""
        self.elements = [self.make_close_button()]
        self.static, self.fixed_hovers, self.boxes = [], [], []
        nation = self.map_screen.world.nation_data.get(self.country_id)
        if not nation:
            self.body = None
        return nation

    def _load_portrait(self, nation, x, y):
        self.portrait_rect = pygame.Rect(x, y, self.PORTRAIT_SIZE, self.PORTRAIT_SIZE)
        portrait = queries.load_country_image(nation.get("portrait_data"), c.PORTRAIT_SIZE,
                                              is_portrait=True, country_name=self.country_id)
        self.portrait = pygame.transform.scale(portrait, self.portrait_rect.size)

    def _place_body(self, rect, tab=None):
        """Show the scrolling body in rect; it is built again only when something changed."""
        self.scroll.content_rect = rect
        world, time_manager = self.map_screen.world, self.map_screen.world.time_manager
        stamp = (self.country_id, tab, self.map_screen._economy_revision, world.diplomacy_revision,
                 time_manager.year, time_manager.month_index, time_manager.day)
        if self.body_stamp != stamp:
            self.width = rect.width
            self.ops, self.hovers, self.flags = [], [], []
            height = self._build_body()
            self.body = pygame.Surface((rect.width, max(1, height)), pygame.SRCALPHA)
            for op in self.ops:
                op(self.body)
            self.ops = []
            self.body_stamp = stamp
        self.scroll.limit = min(0, rect.height - self.body.get_height())
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

    def _draw_leader_parts(self, surface, boxes):
        """The portrait, the panels of these boxes, and the national spirits."""
        surface.blit(self.portrait, self.portrait_rect)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, self.portrait_rect, 1)
        for rect in boxes:
            draw_pixel_panel(surface, rect, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
        for hit, icon in self.spirit_tiles:
            self._draw_spirit(surface, hit, icon)

    def _draw_body(self, surface, scrollbar_gap):
        surface.blits(self.static, doreturn=False)
        rect = self.scroll.content_rect
        with scrolling.clip_scroll_region(surface, rect):
            surface.blit(self.body, (rect.x, rect.y + self.scroll.value))
            self._draw_flags(surface, rect)
        self.draw_list_scrollbar(surface, rect.right + scrollbar_gap, rect.top, rect.height,
                                 width=self.SCROLLBAR_WIDTH)

    def take(self, action, target=None):
        """Take a diplomatic action as the player: towards target, or the country's own."""
        session = self.map_screen.session
        if session.world_busy or session.is_saving:
            return
        _done, message = actions.take(self.map_screen, session.player_country, target or session.player_country, action)
        self.map_screen.show_feedback(message)
        self.map_screen.invalidate_map_presentation_cache()
        self.map_screen.refresh_diplomacy_maps()
        self.refresh_menu_row()
        self.body_stamp = None
        self.refresh_ui()

    # ------------------------------------------------------------------ #
    #                         THE LAYOUT                                 #
    # ------------------------------------------------------------------ #

    def refresh_ui(self):
        nation = self._begin()
        if not nation:
            return
        nation_data = self.map_screen.world.nation_data
        # A long title takes more lines, and the content starts under them.
        pad, top = self.PAD, self.CONTENT_TOP + self.title_extra_height()

        # The portrait, with the leader's name and title on a banner under it.
        self._load_portrait(nation, pad, top)
        brush = symbol_loader.get_symbol("Brush", 1, fit_size=(LEADER_EDIT_ICON, LEADER_EDIT_ICON))
        self.elements.append(Button(self.portrait_rect.x + LEADER_EDIT_INSET,
                                    self.portrait_rect.y + LEADER_EDIT_INSET,
                                    (LEADER_EDIT_BUTTON, LEADER_EDIT_BUTTON), "blue", "", self.edit_leader,
                                    image=brush, show_text=False))
        # The name and title wrap onto as many lines as they need; the banner grows to fit them.
        lines = []
        for text, preset, color in ((nation.get("leader_name", ""), "normal", c.UI_TEXT_BRIGHT),
                                    (nation.get("leader_title", "").strip(), "small", c.UI_TEXT_MUTED)):
            font = fonts.get(preset)
            lines += [font.render(line, True, color) for line in wrap_text(text, font, self.PORTRAIT_SIZE - 8)
                      if text]
        banner_height = max(BANNER_HEIGHT, sum(line.get_height() for line in lines) + 8)

        # Beside them: the focus, the national spirits and the faction.
        x = self.portrait_rect.right + pad
        width = self.panel_rect.right - pad - x
        focus = self.focus_button(x, top, width)
        self.elements.append(focus)
        self.spirit_rect = pygame.Rect(x, focus.rect.bottom + ITEM_GAP, width, SPIRIT_BOX_HEIGHT)
        label = fonts.get("small").render("National spirit", True, c.UI_TEXT_MUTED)
        self.static.append((label, (x + 8, self.spirit_rect.y + 4)))
        self.spirit_tiles = self.spirit_row_tiles(nation, x + 8, self.spirit_rect.right - 8,
                                                  self.spirit_rect.y + SPIRIT_LABEL_HEIGHT)
        faction_y = self.spirit_rect.bottom + ITEM_GAP
        faction = queries.get_country_faction(self.country_id, nation_data)
        icon = symbol_loader.get_symbol("Faction", 1, fit_size=(BOX_ICON, BOX_ICON))
        text_x = x + 8 + (BOX_ICON + 8 if icon is not None else 0)
        # Outside a faction, the country has Create faction in place of the name.
        create = None
        if faction:
            text = render_wrapped_lines(faction, fonts.get("normal"), x + width - 8 - text_x, c.UI_TEXT_BRIGHT)
            text_height = text.get_height()
        else:
            create = self.create_faction_button(nation, text_x, faction_y + 4, x + width - 8 - text_x)
            self.elements.append(create)
            text_height = create.rect.height

        # The banner and the faction box both reach the bottom of the taller side.
        bottom = max(self.portrait_rect.bottom + banner_height, faction_y + text_height + 8,
                     faction_y + BOX_ICON + 8)
        self.banner_rect = pygame.Rect(pad, self.portrait_rect.bottom, self.PORTRAIT_SIZE,
                                       bottom - self.portrait_rect.bottom)
        y = self.banner_rect.centery - sum(line.get_height() for line in lines) // 2
        for line in lines:
            self.static.append((line, line.get_rect(midtop=(self.banner_rect.centerx, y))))
            y += line.get_height()
        self.faction_rect = pygame.Rect(x, faction_y, width, bottom - faction_y)
        if icon is not None:
            self.static.append((icon, icon.get_rect(midleft=(x + 8, self.faction_rect.centery))))
        if create is None:
            self.static.append((text, text.get_rect(midleft=(text_x, self.faction_rect.centery))))
        else:
            create.rect.centery = self.faction_rect.centery
            self.fixed_hovers.append((create.rect, self.create_faction_lines()))

        # Subject management is also available before the country has any subjects.
        y = self.banner_rect.bottom + pad
        buttons = (("Territories", lambda: self.go_to("FACTION_TERRITORIES"), bool(faction), "click"),
                   ("Manage puppets", lambda: self.go_to("PUPPETS"), True, "puppets"),
                   ("Manage faction", self.manage_faction, bool(faction), "click"))
        button_width = (self.panel_rect.width - 2 * pad - (len(buttons) - 1) * ITEM_GAP) // len(buttons)
        for index, (label, action, enabled, sound_kind) in enumerate(buttons):
            button = HudButton(pad + index * (button_width + ITEM_GAP), y, (button_width, BUTTON_ROW_HEIGHT),
                               label, action, font_preset="small", sound_kind=sound_kind)
            button.disabled = not enabled
            self.elements.append(button)

        body_top = y + BUTTON_ROW_HEIGHT + pad
        self._place_body(pygame.Rect(pad, body_top, self.panel_rect.width - 3 * pad - self.SCROLLBAR_WIDTH,
                                     self.panel_rect.bottom - pad - body_top))

    def focus_button(self, x, y, width):
        world = self.map_screen.world
        tree = focus_trees.tree_for(world, self.country_id)
        progress = focus_trees.progress_for(world, self.country_id)
        active, queued = tree.get(progress.get("active")), tree.get(progress.get("queued"))
        ratio = days_left = None
        if active:
            name, days_left = active["name"], progress.get("days_remaining", 0)
            ratio = 1 - days_left / max(1, active["days"])
        elif queued:
            name, ratio = queued["name"], 0.0
        elif not tree:
            name = "No national focus tree"
        elif self.OWN and not set(tree).issubset(progress.get("completed", [])):
            name = "Select a national focus"
        else:
            name = "View national focus tree"
        box = FocusBox(pygame.Rect(x, y, width, self.FOCUS_HEIGHT), name, ratio, days_left,
                       lambda: self.go_to("FOCUS_TREE"))
        box.disabled = not tree
        return box

    def create_faction_button(self, nation, x, y, width):
        """Create Faction: greyed while the country may not start one; while one
        is being formed, a bar of its progress with the days left."""
        self.civilian = queries.get_country_industry(self.map_screen, self.country_id)["civilian"]
        project = queries.faction_project(nation)
        ratio = days_left = None
        if project:
            queue = nation.get("construction", [])
            daily = queries.construction_shares(self.civilian, queue, country=nation)[queue.index(project)]
            cost = queries.get_project_cost(project, self.map_screen)
            ratio = min(1.0, project["progress"] / cost) if cost else 1.0
            days_left = ceil((cost - project["progress"]) / daily) if daily > 0 else None
        box = FocusBox(pygame.Rect(x, y, width, BOX_ICON + 16), "Create faction", ratio, days_left,
                       self.create_faction)
        box.disabled = bool(actions.create_faction_reason(self.map_screen, self.country_id, self.civilian))
        return box

    def create_faction_lines(self):
        """The hover of Create Faction: its political power, then its civilian
        factories and days, then why it is greyed."""
        settings = self.map_screen.world.scenario_settings
        rule = lambda name: queries.scenario_rule(settings, name)
        lines = [((f"{rule('faction_cost')} Political Power", c.COLOR_RESOURCE_POLITICAL_POWER),),
                 ((f"{rule('faction_factories')} civilian factories · {rule('faction_days')}d",
                   c.COLOR_RESOURCE_CIVILIAN),)]
        reason = actions.create_faction_reason(self.map_screen, self.country_id, self.civilian)
        if reason:
            lines.append(((reason, c.UI_TEXT_LIGHT),))
        return lines

    def create_faction(self):
        session = self.map_screen.session
        if session.world_busy or session.is_saving:
            return
        message = actions.create_faction(self.map_screen, self.country_id, self.civilian)[1]
        self.map_screen.show_feedback(message)
        self.body_stamp = None
        self.refresh_ui()

    def spirit_row_tiles(self, nation, left, right, top):
        """[(hit, icon)]: one tile per national modifier from left, overlapping
        once they no longer fit before right. Their hovers go in fixed_hovers."""
        spirits = nation.get("modifiers", {})
        step = (min(SPIRIT_SIZE + ITEM_GAP, (right - left - SPIRIT_SIZE) / (len(spirits) - 1))
                if len(spirits) > 1 else 0)
        tiles = []
        for index, (modifier_id, entry) in enumerate(spirits.items()):
            hit = pygame.Rect(left + round(index * step), top, SPIRIT_SIZE, SPIRIT_SIZE)
            stats = entry.get("stats", {})
            icon = symbol_loader.get_symbol(SPIRIT_ICONS.get(next(iter(stats), None), SPIRIT_FALLBACK_ICON), 1,
                                            fit_size=(SPIRIT_ICON_SIZE, SPIRIT_ICON_SIZE))
            tiles.append((hit, icon))
            self.fixed_hovers.append((hit, self._spirit_lines(modifier_id, entry)))
        return tiles

    # ------------------------------------------------------------------ #
    #                     THE SCROLLING BODY                             #
    # ------------------------------------------------------------------ #
    # The body is drawn once into a surface while nothing changes. Its hover
    # areas are kept in body coordinates.

    def _build_body(self):
        """Add the body's drawing steps, hovers and flags; returns its height."""
        y = 0
        rows = self._rows()
        if rows:
            y = self._icon_rows(rows, self._section("Relations", "Faction", y)) + SECTION_GAP - ITEM_GAP
        summary = CountrySummary(self.map_screen, self.country_id, self.width, titled=False)
        for (title, icon), card in zip(SUMMARY_SECTIONS, summary.cards):
            y = self._section(title, icon, y)
            self.ops.append(lambda surface, card=card, y=y: surface.blit(card, (0, y)))
            y += card.get_height() + SECTION_GAP
        return y

    def _section(self, title, icon_name, y):
        """A section's header bar: its icon and title. Returns the y under it."""
        rect = pygame.Rect(0, y, self.width, SECTION_HEADER_HEIGHT)
        icon = symbol_loader.get_symbol(icon_name, 1, fit_size=(BOX_ICON, BOX_ICON))
        label = fonts.get("normal").render(title, True, c.UI_TEXT_BRIGHT)

        def draw(surface):
            draw_pixel_panel(surface, rect, c.HUD_INSET_COLOR, c.HUD_PANEL_BORDER, border_width=1, recessed=True)
            x = rect.x + 8
            if icon is not None:
                surface.blit(icon, icon.get_rect(midleft=(x, rect.centery)))
                x += BOX_ICON + 8
            surface.blit(label, label.get_rect(midleft=(x, rect.centery)))
        self.ops.append(draw)
        return rect.bottom + ITEM_GAP

    def _rows(self):
        """(icon, arrow, caption, countries, notes) for each relation row with countries. The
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
            rows.append((self.OVERLORD_ICON, None, "Overlord", [master],
                         {master: [country.get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]}))
        puppets = list(country.get("puppets", []))
        rows.append(("Pawn", None, "Puppets", puppets,
                     {puppet: [nation_data.get(puppet, {}).get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]
                      for puppet in puppets}))
        enemies = queries.get_enemies(self.country_id, nation_data)
        war = "War"
        if enemies:
            war += f" · VP {peace.surrender_progress(world, self.country_id):.0%} / {peace.CAPITULATE_AT:.0%}"
        rows.append(("Attack", None, war, enemies, None))
        icons = {"Truce": ("Clock", None), "Guaranteeing": ("Shield", "right"), "Guaranteed by": ("Shield", "left"),
                 "Grants access": ("Key", "right"), "Has access": ("Key", "left")}
        for caption, countries, notes in self.relation_rows():
            rows.append((*icons[caption], caption, countries, notes))
        return [row for row in rows if row[3]]

    def _icon_rows(self, rows, y):
        """Adds the relation rows from y; returns the y under them."""
        for icon_name, arrow, caption, countries, notes in rows:
            icon = symbol_loader.get_symbol(icon_name, 1, fit_size=(ROW_ICON, ROW_ICON))
            hit = pygame.Rect(0, y, ROW_FLAGS_X - 4, FLAG_SIZE[1])
            self.ops.append(lambda surface, hit=hit, icon=icon, arrow=arrow:
                            self._draw_row_icon(surface, hit, icon, arrow))
            self.hovers.append((hit, [((caption, c.UI_TEXT_BRIGHT),)]))
            self.add_flags(countries, ROW_FLAGS_X, y, self.width - ROW_FLAGS_X, notes)
            y += FLAG_SIZE[1] + ITEM_GAP
        return y

    @staticmethod
    def _draw_row_icon(surface, hit, icon, arrow):
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=(hit.x + ROW_ICON // 2, hit.centery)))
        if arrow:
            draw_arrow(surface, c.UI_TEXT_LIGHT, hit.x + ROW_ICON + 2, hit.centery, ROW_ARROW, arrow == "right")

    def faction_members(self, faction):
        """(members, notes): the faction's leader, then its members by name."""
        world = self.map_screen.world
        nation_data = world.nation_data
        leader = queries.get_faction_leader(faction, nation_data)
        members = sorted((member for member in queries.get_faction_members(faction, nation_data)
                          if member != leader),
                         key=lambda member: (queries.get_country_display_name(member, nation_data).casefold(),
                                             member))
        members = ([leader] if leader else []) + members
        notes = {member: ["Government in exile"] for member in members
                 if queries.is_government_in_exile(member, world.map_data, nation_data)}
        return members, notes

    def relation_rows(self):
        """(caption, countries, notes) for the truce, guarantee and access rows."""
        world = self.map_screen.world
        nation_data, country_id = world.nation_data, self.country_id
        truces = queries.get_active_truces(country_id, nation_data)
        truce_notes = {other: [f"until {world.time_manager.date_string_in_days(days)}"]
                       for other, days in truces.items()}
        return (("Truce", list(truces), truce_notes),
                ("Guaranteeing", guarantees.guaranteed_targets(country_id, nation_data), None),
                ("Guaranteed by", guarantees.guarantors_of(country_id, nation_data), None),
                ("Grants access", queries.get_military_access_granted_by(country_id, nation_data), None),
                ("Has access", queries.get_military_access_granted_to(country_id, nation_data), None))

    def add_flags(self, countries, x, y, width, notes=None):
        """The countries' flags on one line of the body, from x, within width."""
        nation_data = self.map_screen.world.nation_data
        step = _flag_step(len(countries), width)
        for index, country in enumerate(countries):
            hit = pygame.Rect(x + round(index * step), y, *FLAG_SIZE)
            lines = [((queries.get_country_display_name(country, nation_data), c.UI_TEXT_BRIGHT),)]
            lines += [((note, c.UI_TEXT_LIGHT),) for note in (notes or {}).get(country, ())]
            self.flags.append((hit, country, lines))

    @staticmethod
    def _draw_spirit(surface, hit, icon):
        draw_pixel_panel(surface, hit, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=hit.center))

    def _spirit_lines(self, modifier_id, entry):
        kind, _, decision_id = modifier_id.partition(":")
        name = modifier_id
        if kind == "decision":
            catalog = decisions.catalog_for(self.map_screen.world, self.country_id)
            name = catalog["decisions"].get(decision_id, {}).get("name", modifier_id)
        lines = [((name, c.UI_TEXT_BRIGHT),)]
        for stat, value in entry.get("stats", {}).items():
            color = resource_hud.pp_gain_color(-value if stat in modifiers.BLOCKING_STATS else value)
            lines.append(((modifiers.format_stat_change(stat, value), color),))
        days = entry.get("days_remaining")
        if days is not None:
            lines.append(((f"{days}d", c.UI_TEXT_MUTED),))
        if entry.get("remove_at_war"):
            lines.append((("Removed when at war", c.UI_TEXT_MUTED),))
        return lines

    # ------------------------------------------------------------------ #
    #                  THE LEADER AND THE FACTION                        #
    # ------------------------------------------------------------------ #

    def edit_leader(self):
        """Opens the leader's name, title and portrait; the panel shows each change as it is made."""
        def draw_behind(surface):
            self.refresh_ui()
            self.draw(surface)

        world, country_id = self.map_screen.world, self.country_id
        screen = LeaderEditScreen(self.map_screen, "Leader", lambda: world.nation_data[country_id], LEADER_FIELDS,
                                  draw_behind)
        screen_runner.run_screen(screen, on_done=self.refresh_ui, map_screen=self.map_screen)

    def manage_faction(self):
        """Opens the Manage faction window: rename, leave or disband the faction."""
        open_dialog(lambda surface: FactionDialog(surface, self.map_screen, self.country_id),
                            self.confirm_manage)

    def confirm_manage(self, choice):
        """Carries out the Manage faction window's choice. Leaving and disbanding
        are the country's own diplomatic actions, as the AI takes them."""
        if choice == "RENAME":
            self.start_rename()
            return
        if choice is not None:
            self.take(choice)

    def start_rename(self):
        """Opens the popup that asks for a new faction name."""
        current_name = queries.get_country_faction(self.country_id, self.map_screen.world.nation_data)
        dialogs.ask_string("Rename Faction", f"Enter a new name for {current_name}:", self.confirm_rename,
                           initial=current_name, allow_empty=False, max_length=c.FACTION_NAME_MAX_LENGTH)

    def confirm_rename(self, new_name):
        """Applies the popup's answer. Cancel gives None, which changes nothing."""
        if new_name is None:
            return
        nation_data = self.map_screen.world.nation_data
        old_name = queries.get_country_faction(self.country_id, nation_data)
        new_name = new_name.strip()
        if new_name and old_name and new_name != old_name:
            if faction_actions.rename_faction(nation_data, self.country_id, old_name, new_name):
                self.map_screen.show_feedback(f"Faction renamed to {new_name}")
                country_names.clear_country_name_cache(self.map_screen)
                self.map_screen.refresh_diplomacy_maps()
            else:
                self.map_screen.show_feedback("Faction names must be unique, and only its leader may rename it.")
        self.body_stamp = None
        self.refresh_ui()

    # ------------------------------------------------------------------ #
    #                         EVENTS AND DRAWING                         #
    # ------------------------------------------------------------------ #

    def additional_events(self, event):
        if self.body is None:
            return
        if event.type == pygame.MOUSEWHEEL:
            if self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
                self.scroll.scroll_by(event.y * self.list_scroll_speed)
                self.refresh_ui()
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            direction = 1 if event.key == pygame.K_PAGEUP else -1
            self.scroll.scroll_by(direction * self.scroll.content_rect.height)
            self.refresh_ui()
        elif self.handle_list_scroll(event, content=True):
            self.pressed_flag = None
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.pressed_flag = self._flag_at(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            flag, self.pressed_flag = self.pressed_flag, None
            if flag is not None and flag is self._flag_at(event.pos) and flag[1] in self.map_screen.world.nation_data:
                sound_effects.play_ui_sound("click")
                self.show_country(flag[1])

    def _flag_at(self, position):
        """The flag under a screen position. Where flags overlap it is the raised
        one, then the one drawn last."""
        rect = self.scroll.content_rect
        if self.body is None or not rect.collidepoint(position):
            return None
        local = (position[0] - rect.x, position[1] - rect.y - self.scroll.value)
        under = [flag for flag in self.flags if flag[0].collidepoint(local)]
        if self.raised_flag in under:
            return self.raised_flag
        return under[-1] if under else None

    def _draw_flags(self, surface, rect):
        """Each row's flags in order, then the hovered one again on top of them."""
        hovered = None
        if not self.panel_slide.active and pygame.mouse.get_focused():
            hovered = self._flag_at(pygame.mouse.get_pos())
        self.raised_flag = hovered
        nation_data = self.map_screen.world.nation_data
        top = rect.y + self.scroll.value
        for flag in (*self.flags, hovered) if hovered else self.flags:
            hit, country, _lines = flag
            flag_icons.draw_flag(surface, country, nation_data, rect.x + hit.x, top + hit.y, hit.size)
        if hovered:
            pygame.draw.rect(surface, c.UI_ACCENT_BLUE, hovered[0].move(rect.x, top), FLAG_HOVER_BORDER)

    def additional_draw(self, surface):
        if self.body is None:
            return
        self._draw_leader_parts(surface, (self.banner_rect, self.spirit_rect, self.faction_rect))
        self._draw_body(surface, self.PAD)

    def draw(self, surface):
        """The panel, then the tooltip of what the pointer is over: a flag or hover
        area of the body, or one of the fixed parts outside it."""
        super().draw(surface)
        if (self.body is None or self.live_content_busy or self.map_screen.session.thread_error
                or self.panel_slide.active or not pygame.mouse.get_focused()):
            return
        position = pygame.mouse.get_pos()
        rect = self.scroll.content_rect
        if rect.collidepoint(position):
            flag = self._flag_at(position)
            if flag is not None:
                lines = flag[2]
            else:
                local = (position[0] - rect.x, position[1] - rect.y - self.scroll.value)
                lines = next((lines for hit, lines in self.hovers if hit.collidepoint(local)), None)
        else:
            lines = next((lines for hit, lines in self.fixed_hovers if hit.collidepoint(position)), None)
        if callable(lines):
            lines = lines()
        if lines:
            font = fonts.get("small")
            tooltip.draw_text_tooltip(surface, [tooltip.render_segments(font, line) for line in lines], position)
