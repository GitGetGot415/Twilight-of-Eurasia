"""The Politics panel, for any country, as HoI4 shows it.

The player's flag opens it for the player's country, and a state panel's owner
flag for that state's owner. Under the leader and focus come the national
spirits (the country's modifiers), the opinions between it and the player, its
diplomacy as rows of flags, then its Military and Economy cards. Only the
player's own country shows the buttons that change something. Clicking a flag
shows that country.
"""
import pygame

import data.constants as c
from data import queries
from map_logic import decisions, focus_trees, modifiers
from map_logic.diplomacy import faction_actions, guarantees, peace
from screens.game.country_summary import CountrySummary
from ui import dialogs, sound_effects
from ui.bars import resource_hud
from ui.information import tooltip
from ui.navigation.screen import DockedPanelScreen
from ui.rendering import country_names, symbol_loader
from ui.rendering.font_manager import fonts
from ui.widgets import flag_icons, scrolling
from ui.widgets.text_utils import fit_text, render_wrapped_lines
from ui.widgets.ui_elements import Button, draw_pixel_panel

# A national spirit's icon comes from its first stat.
SPIRIT_ICONS = {
    "pp_gain": "Political Power",
    "consumer_goods": "Civillian Factory",
    "construction_speed": "Civillian Factory",
    "factory_output": "Military Factory",
    "research_speed": "Research",
    "manpower_factor": "Infantry",
    "combat_attack": "Target",
    "training_speed": "Clock",
}
SPIRIT_FALLBACK_ICON = "Star"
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

SPIRIT_SIZE = 40
SPIRIT_ICON_SIZE = 28
# A row's flags sit side by side while they fit, then overlap. The one under
# the pointer is drawn on top.
FLAG_SIZE = (60, 40)
FLAG_HOVER_BORDER = 2
ITEM_GAP = 6
LABEL_HEIGHT = 22
LABEL_GAP = 2
SECTION_GAP = 10
ROW_BUTTON_WIDTH = 92
ROW_BUTTON_GAP = 4
OPINION_HEIGHT = 24
OPINION_PAD = 7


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


def _flag_step(count, width):
    """The distance between the flags of a row of count flags, so the row fits in width."""
    return min(FLAG_SIZE[0] + ITEM_GAP, (width - FLAG_SIZE[0]) / (count - 1)) if count > 1 else 0


class PoliticsScreen(DockedPanelScreen):
    STATE = "POLITICS"
    exit_on_province_selection = True
    PANEL_TITLE = "Politics"
    PANEL_WIDTH = 440
    PORTRAIT_SIZE = 106
    FOCUS_HEIGHT = 44
    SCROLLBAR_WIDTH = 12

    def __init__(self):
        super().__init__()
        self.country_id = None
        self.body = None
        self.body_stamp = None
        self.hovers = []
        self.flags = []
        self.raised_flag = self.pressed_flag = None
        self.body_buttons = []

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.scroll.cancel()
        subpanels = (app.states["FOCUS_TREE"], app.states["PUPPETS"], app.states["FACTION_TERRITORIES"])
        if previous not in subpanels:
            self.scroll.value = 0
            self.country_id = self.map_screen.politics_country or self.map_screen.session.player_country
        self.map_screen.politics_country = None
        self.body_stamp = None
        self.refresh_ui()

    def is_own(self):
        return self.country_id == self.map_screen.session.player_country

    def show_country(self, country_id):
        self.country_id = country_id
        self.scroll.value = 0
        self.refresh_ui()

    def toggle_politics(self):
        """The player's flag closes the panel, or switches it from another country to the player's."""
        if self.is_own():
            self.go_to("MAP")
        else:
            self.show_country(self.map_screen.session.player_country)

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        nation = self.map_screen.world.nation_data.get(self.country_id, {})
        if not nation:
            self.body = None
            return

        self.portrait_rect = pygame.Rect(self.PAD, self.CONTENT_TOP, self.PORTRAIT_SIZE, self.PORTRAIT_SIZE)
        portrait = queries.decode_b64_to_surf(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                              is_portrait=True, country_name=self.country_id)
        self.portrait = pygame.transform.scale(portrait, self.portrait_rect.size)
        x = self.portrait_rect.right + self.PAD
        width = self.panel_rect.right - self.PAD - x
        country_name = queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data)
        name_block = render_wrapped_lines(country_name, fonts.get("heading2"), width, c.UI_TEXT_BRIGHT)
        self.identity = [(name_block, (x, self.CONTENT_TOP))]
        leader_y = self.CONTENT_TOP + max(28, name_block.get_height() + 4)
        for text, preset, color, dy in (
                (nation.get("leader_name", ""), "normal", c.UI_TEXT_LIGHT, 0),
                (nation.get("leader_title", "").strip(), "small", c.UI_TEXT_MUTED, 19)):
            if text:
                font = fonts.get(preset)
                self.identity.append((font.render(fit_text(text, font, width), True, color),
                                      (x, leader_y + dy)))

        focus = self.focus_button(x, width)
        self.elements.append(focus)

        body_top = max(focus.rect.bottom, self.portrait_rect.bottom) + self.PAD
        rect = pygame.Rect(self.PAD, body_top, self.panel_rect.width - 3 * self.PAD - self.SCROLLBAR_WIDTH,
                           self.panel_rect.bottom - self.PAD - body_top)
        self.scroll.content_rect = rect
        world = self.map_screen.world
        time_manager = world.time_manager
        stamp = (self.country_id, self.map_screen._economy_revision, world.diplomacy_revision,
                 time_manager.year, time_manager.month_index, time_manager.day)
        if self.body_stamp != stamp:
            self.body = self._build_body(rect.width)
            self.body_stamp = stamp
        self.scroll.limit = min(0, rect.height - self.body.get_height())
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

        guard = self.content_hover_guard()
        for hit, label, action, sound_kind in self.body_buttons:
            button = Button(rect.x + hit.x, rect.y + hit.y + self.scroll.value, hit.size, "blue", label, action,
                            font_preset="small", sound_kind=sound_kind)
            button.fit_text = True
            button.is_scrollable = True
            button.click_guard = guard
            self.elements.append(button)

    def focus_button(self, x, width):
        world = self.map_screen.world
        tree = focus_trees.tree_for(world, self.country_id)
        progress = focus_trees.progress_for(world, self.country_id)
        active, queued = tree.get(progress.get("active")), tree.get(progress.get("queued"))
        if active:
            remaining = progress.get("days_remaining", 0)
            text = f"{active['name']}\n{remaining} day{'s' if remaining != 1 else ''} left"
        elif queued:
            text = f"{queued['name']}\nSelected"
        elif not tree:
            text = "No National Focus Tree"
        elif self.is_own() and not set(tree).issubset(progress.get("completed", [])):
            text = "Select a National Focus"
        else:
            text = "View National Focus Tree"
        button = Button(x, self.CONTENT_TOP + 66, (width, self.FOCUS_HEIGHT), "blue", text,
                        lambda: self.go_to("FOCUS_TREE"), font_preset="normal")
        button.fit_text = True
        button.disabled = not tree
        return button

    # ------------------------------------------------------------------ #
    #                     THE SCROLLING BODY                             #
    # ------------------------------------------------------------------ #
    # The body is drawn once into a surface while nothing changes. Its hover
    # areas and button places are kept in body coordinates.

    def _build_body(self, width):
        world = self.map_screen.world
        nation_data = world.nation_data
        country_id = self.country_id
        country = nation_data[country_id]
        self.width = width
        self.ops, self.hovers, self.flags, self.body_buttons = [], [], [], []

        y = self._spirits(country, 0)
        y = self._opinions(y)

        faction = queries.get_country_faction(country_id, nation_data)
        if faction:
            buttons = []
            if self.is_own():
                buttons.append(("Territories", lambda: self.go_to("FACTION_TERRITORIES"), "click"))
                if queries.is_faction_leader(country_id, nation_data):
                    buttons.append(("Rename", self.start_rename, "click"))
            leader = queries.get_faction_leader(faction, nation_data)
            members = sorted((member for member in queries.get_faction_members(faction, nation_data)
                              if member != leader),
                             key=lambda member: (queries.get_country_display_name(member, nation_data).casefold(),
                                                 member))
            members = ([leader] if leader else []) + members
            notes = {member: ["Government in Exile"] for member in members
                     if queries.is_government_in_exile(member, world.map_data, nation_data)}
            y = self._flag_row([(faction, c.COLOR_SUCCESS_GREEN)], members, y, notes, buttons)

        master = country.get("master", "")
        if master:
            y = self._flag_row([("Overlord", c.UI_TEXT_MUTED)], [master], y,
                               {master: [country.get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]})
        puppets = list(country.get("puppets", []))
        if puppets or self.is_own():
            buttons = [("Manage", lambda: self.go_to("PUPPETS"), "puppets")] if self.is_own() else []
            notes = {puppet: [nation_data.get(puppet, {}).get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)]
                     for puppet in puppets}
            y = self._flag_row([("Subjects", c.UI_TEXT_MUTED)], puppets, y, notes, buttons)

        enemies = queries.get_enemies(country_id, nation_data)
        if enemies:
            lost = peace.surrender_progress(world, country_id)
            y = self._flag_row([("War", c.UI_TEXT_MUTED),
                                (f"   VP {lost:.0%} / {peace.CAPITULATE_AT:.0%}", c.COLOR_DANGER_RED)],
                               enemies, y)

        truces = queries.get_active_truces(country_id, nation_data)
        truce_notes = {other: [f"until {world.time_manager.date_string_in_days(days)}"]
                       for other, days in truces.items()}
        for label, countries, notes in (
                ("Truce", list(truces), truce_notes),
                ("Guaranteeing", guarantees.guaranteed_targets(country_id, nation_data), None),
                ("Guaranteed by", guarantees.guarantors_of(country_id, nation_data), None),
                ("Grants access", queries.get_military_access_granted_by(country_id, nation_data), None),
                ("Has access", queries.get_military_access_granted_to(country_id, nation_data), None)):
            if countries:
                y = self._flag_row([(label, c.UI_TEXT_MUTED)], countries, y, notes)

        summary = CountrySummary(self.map_screen, country_id, width)
        body = pygame.Surface((width, y + summary.height), pygame.SRCALPHA)
        for op in self.ops:
            op(body)
        summary.draw(body, 0, y)
        self.ops = []
        return body

    def _label(self, segments, y, buttons=()):
        """A row's caption on the left and its buttons on the right. Returns the y under it."""
        line = tooltip.render_segments(fonts.get("small"), segments)
        self.ops.append(lambda surface: surface.blit(line, (0, y + (LABEL_HEIGHT - line.get_height()) // 2)))
        right = self.width
        for label, action, sound_kind in reversed(buttons):
            hit = pygame.Rect(right - ROW_BUTTON_WIDTH, y, ROW_BUTTON_WIDTH, LABEL_HEIGHT)
            self.body_buttons.append((hit, label, action, sound_kind))
            right = hit.left - ROW_BUTTON_GAP
        return y + LABEL_HEIGHT + LABEL_GAP

    def _flag_row(self, segments, countries, y, notes=None, buttons=()):
        """A caption, then the countries' flags on one line. The flags are drawn
        every frame (draw_flags), so the hovered one can be raised over the others."""
        nation_data = self.map_screen.world.nation_data
        y = self._label(segments, y, buttons)
        if not countries:
            return y + SECTION_GAP
        step = _flag_step(len(countries), self.width)
        for index, country in enumerate(countries):
            hit = pygame.Rect(round(index * step), y, *FLAG_SIZE)
            lines = [((queries.get_country_display_name(country, nation_data), c.UI_TEXT_BRIGHT),)]
            lines += [((note, c.UI_TEXT_LIGHT),) for note in (notes or {}).get(country, ())]
            self.flags.append((hit, country, lines))
        return y + FLAG_SIZE[1] + SECTION_GAP

    def _spirits(self, country, y):
        """One tile per national modifier, as HoI4's national spirits."""
        spirits = country.get("modifiers", {})
        if not spirits:
            return y
        y = self._label([("National Spirit", c.UI_TEXT_MUTED)], y)
        x = 0
        for modifier_id, entry in spirits.items():
            if x and x + SPIRIT_SIZE > self.width:
                x, y = 0, y + SPIRIT_SIZE + ITEM_GAP
            hit = pygame.Rect(x, y, SPIRIT_SIZE, SPIRIT_SIZE)
            stats = entry.get("stats", {})
            icon = symbol_loader.get_symbol(SPIRIT_ICONS.get(next(iter(stats), None), SPIRIT_FALLBACK_ICON), 1,
                                            fit_size=(SPIRIT_ICON_SIZE, SPIRIT_ICON_SIZE))
            self.ops.append(lambda surface, hit=hit, icon=icon: self._draw_spirit(surface, hit, icon))
            self.hovers.append((hit, self._spirit_lines(modifier_id, entry)))
            x += SPIRIT_SIZE + ITEM_GAP
        return y + SPIRIT_SIZE + SECTION_GAP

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
            # More consumer goods leaves fewer factories, so it shows as a cost.
            color = resource_hud.pp_gain_color(-value if stat == "consumer_goods" else value)
            lines.append(((modifiers.format_stat_change(stat, value), color),))
        days = entry.get("days_remaining")
        if days is not None:
            lines.append(((f"{days}d", c.UI_TEXT_MUTED),))
        return lines

    def _opinions(self, y):
        """Another country's opinion of the player and the player's of it, side by side."""
        world = self.map_screen.world
        nation_data = world.nation_data
        player = self.map_screen.session.player_country
        if self.is_own() or player not in nation_data or player in c.UNPLAYABLE_NATIONS:
            return y
        theirs, yours = queries.get_mutual_relation_breakdowns(self.country_id, player, nation_data,
                                                               world.id_to_province)
        name = queries.get_country_display_name(self.country_id, nation_data)
        width = (self.width - ITEM_GAP) // 2
        for index, (caption, title, factors) in enumerate((
                ("Their opinion", f"{name}'s opinion of you", theirs),
                ("Your opinion", f"Your opinion of {name}", yours))):
            hit = pygame.Rect(index * (width + ITEM_GAP), y, width, OPINION_HEIGHT)
            rows = [(_relation_factor_text(world, kind, detail), value) for kind, value, detail in factors if value]
            score = sum(value for _, value in rows)
            self.ops.append(lambda surface, hit=hit, caption=caption, score=score:
                            self._draw_opinion(surface, hit, caption, score))
            lines = [((title, c.UI_TEXT_BRIGHT),)]
            lines += [((f"{label}  ", c.UI_TEXT_LIGHT), (f"{value:+d}", resource_hud.pp_gain_color(value)))
                      for label, value in rows]
            self.hovers.append((hit, lines))
        return y + OPINION_HEIGHT + SECTION_GAP

    @staticmethod
    def _draw_opinion(surface, hit, caption, score):
        font = fonts.get("small")
        draw_pixel_panel(surface, hit, c.HUD_PANEL_BG, c.HUD_PANEL_BORDER, border_width=1)
        number = font.render(f"{score:+d}" if score else "0", True, resource_hud.pp_gain_color(score))
        label = font.render(fit_text(caption, font, hit.width - 3 * OPINION_PAD - number.get_width()),
                            True, c.UI_TEXT_BRIGHT)
        surface.blit(label, label.get_rect(midleft=(hit.left + OPINION_PAD, hit.centery)))
        surface.blit(number, number.get_rect(midright=(hit.right - OPINION_PAD, hit.centery)))

    # ------------------------------------------------------------------ #
    #                         FACTION RENAME                             #
    # ------------------------------------------------------------------ #

    def start_rename(self):
        """Opens the popup that asks for a new faction name."""
        current_name = queries.get_country_faction(self.country_id, self.map_screen.world.nation_data)
        dialogs.ask_string("Rename Faction", f"Enter a new name for {current_name}:", self.confirm_rename,
                           initial=current_name, allow_empty=False, max_length=c.FACTION_NAME_MAX_LENGTH)

    def confirm_rename(self, new_name):
        """Applies the popup's answer. Cancel gives None, which changes nothing."""
        if new_name is None or not self.is_own():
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
            if flag is not None and flag is self._flag_at(event.pos)                     and flag[1] in self.map_screen.world.nation_data:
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
        surface.blit(self.portrait, self.portrait_rect)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, self.portrait_rect, 1)
        surface.blits(self.identity, doreturn=False)

        rect = self.scroll.content_rect
        with scrolling.clip_scroll_region(surface, rect):
            surface.blit(self.body, (rect.x, rect.y + self.scroll.value))
            self._draw_flags(surface, rect)
        self.draw_list_scrollbar(surface, rect.right + self.PAD, rect.top, rect.height, width=self.SCROLLBAR_WIDTH)

    def draw(self, surface):
        super().draw(surface)
        if (self.body is None or self.live_content_busy or self.map_screen.session.thread_error
                or self.panel_slide.active or not pygame.mouse.get_focused()):
            return
        position = pygame.mouse.get_pos()
        rect = self.scroll.content_rect
        if not rect.collidepoint(position):
            return
        flag = self._flag_at(position)
        if flag is not None:
            lines = flag[2]
        else:
            local = (position[0] - rect.x, position[1] - rect.y - self.scroll.value)
            lines = next((lines for hit, lines in self.hovers if hit.collidepoint(local)), None)
        if lines:
            font = fonts.get("small")
            tooltip.draw_text_tooltip(surface, [tooltip.render_segments(font, line) for line in lines], position)
