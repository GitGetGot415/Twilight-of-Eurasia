import pygame

import data.constants as c
from data import queries
from map_logic import focus_trees
from map_logic.diplomacy import actions
from screens.game.country_summary import CountrySummary
from ui.bars import ui_bars
from ui.navigation.screen import DockedPanelScreen
from ui.rendering.font_manager import fonts
from ui.widgets import ui_elements
from ui.widgets.text_utils import fit_text
from ui.widgets.ui_elements import Button


class PoliticsScreen(DockedPanelScreen):
    STATE = "POLITICS"
    PANEL_TITLE = "Politics"
    PANEL_WIDTH = 440
    PORTRAIT_SIZE = 106
    FOCUS_HEIGHT = 44
    ACTION_HEIGHT = 34
    SCROLLBAR_WIDTH = 12

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.country_id = self.map_screen.session.player_country
        self.scroll.cancel()
        subpanels = (app.states["FOCUS_TREE"], app.states["FACTION"], app.states["PUPPETS"])
        if previous not in subpanels:
            self.scroll.value = 0
        self.summary_stamp = None
        self.refresh_ui()

    def refresh_ui(self):
        self.elements = [self.make_close_button()]
        nation = self.map_screen.world.nation_data.get(self.country_id, {})
        if not nation:
            self.summary = None
            return

        self.portrait_rect = pygame.Rect(self.PAD, self.CONTENT_TOP, self.PORTRAIT_SIZE, self.PORTRAIT_SIZE)
        portrait = queries.decode_b64_to_surf(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                              is_portrait=True, country_name=self.country_id)
        self.portrait = pygame.transform.scale(portrait, self.portrait_rect.size)
        x = self.portrait_rect.right + self.PAD
        width = self.panel_rect.right - self.PAD - x
        identity = (
            (queries.get_country_display_name(self.country_id, self.map_screen.world.nation_data), "heading2", c.UI_TEXT_BRIGHT),
            (nation.get("leader_name", ""), "normal", c.UI_TEXT_LIGHT),
            (nation.get("leader_title", "").strip(), "small", c.UI_TEXT_MUTED),
        )
        self.identity = [(fonts.get(preset).render(fit_text(label, fonts.get(preset), width), True, color),
                          (x, self.CONTENT_TOP + offset))
                         for (label, preset, color), offset in zip(identity, (0, 28, 47)) if label]

        focus = self.focus_button(x, width)
        self.elements.append(focus)

        action_y = max(focus.rect.bottom, self.portrait_rect.bottom) + self.PAD
        self.add_diplomacy_buttons(action_y)
        summary_top = action_y + self.ACTION_HEIGHT + self.PAD
        self.scroll.content_rect = pygame.Rect(self.PAD, summary_top,
                                               self.panel_rect.width - 3 * self.PAD - self.SCROLLBAR_WIDTH,
                                               self.panel_rect.bottom - self.PAD - summary_top)
        stamp = (self.map_screen._economy_revision, self.map_screen.world.diplomacy_revision)
        if self.summary_stamp != stamp:
            self.summary = CountrySummary(self.map_screen, self.country_id, self.scroll.content_rect.width)
            self.summary_stamp = stamp
        self.scroll.limit = min(0, self.scroll.content_rect.height - self.summary.height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

    def add_diplomacy_buttons(self, y):
        world = self.map_screen.world
        country = self.country_id
        faction = queries.get_country_faction(country, world.nation_data)
        width = (self.panel_rect.width - 3 * self.PAD) // 2
        size = (width, self.ACTION_HEIGHT)
        enabled = not queries.get_scenario_flag("battle_royale", c.DEFAULT_BATTLE_ROYALE, world.scenario_settings)
        if faction:
            label = "Manage Faction"
            action = lambda: self.go_to("FACTION")
        else:
            label = "Create Faction"
            action = lambda: self.diplomacy_action(country, "CREATE_FACTION")
            enabled = enabled and not actions.check(self.map_screen, country, country, "CREATE_FACTION")
        faction_button = Button(self.PAD, y, size, "blue", label, action,
                                image=ui_elements.UI_ICONS.get("faction"), font_preset="small")
        faction_button.disabled = not enabled
        subjects_button = Button(self.PAD * 2 + width, y, size, "blue", "Manage Subjects",
                                  lambda: self.go_to("PUPPETS"), image=ui_elements.UI_ICONS.get("puppet"),
                                  font_preset="small", sound_kind="puppets")
        self.elements.extend((faction_button, subjects_button))

    def focus_button(self, x, width):
        world = self.map_screen.world
        tree = focus_trees.tree_for(world, self.country_id)
        progress = focus_trees.progress_for(world, self.country_id)
        active, queued = tree.get(progress.get("active")), tree.get(progress.get("queued"))
        if active:
            remaining = progress.get("turns_remaining", 0)
            text = f"{active['name']}\n{remaining} turn{'s' if remaining != 1 else ''} left"
        elif queued:
            text = f"{queued['name']}\nSelected"
        elif tree and set(tree).issubset(progress.get("completed", [])):
            text = "View National Focus Tree"
        else:
            text = "Select a National Focus" if tree else "No National Focus Tree"
        button = Button(x, self.CONTENT_TOP + 66, (width, self.FOCUS_HEIGHT), "blue", text,
                        lambda: self.go_to("FOCUS_TREE"), font_preset="normal")
        button.fit_text = True
        button.disabled = not tree
        return button

    def additional_events(self, event):
        if self.summary is None:
            return
        if event.type == pygame.MOUSEWHEEL:
            if self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
                self.scroll.scroll_by(event.y * self.list_scroll_speed)
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            direction = 1 if event.key == pygame.K_PAGEUP else -1
            self.scroll.scroll_by(direction * self.scroll.content_rect.height)
        else:
            self.handle_list_scroll(event, content=True)

    def additional_draw(self, surface):
        if self.summary is None:
            return
        surface.blit(self.portrait, self.portrait_rect)
        pygame.draw.rect(surface, c.HUD_PANEL_BORDER, self.portrait_rect, 1)
        surface.blits(self.identity, doreturn=False)

        rect = self.scroll.content_rect
        with ui_bars.clip_scroll_region(surface, rect):
            self.summary.draw(surface, rect.x, rect.y + self.scroll.value)
        self.draw_list_scrollbar(surface, rect.right + self.PAD, rect.top, rect.height, width=self.SCROLLBAR_WIDTH)
