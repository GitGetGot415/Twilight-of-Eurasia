import pygame
from ui.navigation.screen import DockedPanelScreen, Screen
import data.constants as c
from ui.bars import ui_bars
from ui.widgets.flag_icons import draw_flag_centered
from ui.widgets.ui_elements import Button, make_back_button
from ui.rendering.font_manager import fonts
from map_logic.diplomacy import faction_actions
from data import queries
from ui import dialogs

from ui.rendering import country_names
from screens.game import map_input
# The panel docked on the left of the map (DockedPanelScreen): the leader, the
# roster, then the faction's buttons in two columns along the bottom.
PANEL_WIDTH = 480
PAD = DockedPanelScreen.PAD
LEADER_Y = DockedPanelScreen.CONTENT_TOP
BUTTON_HEIGHT = 36
BUTTON_GAP = 8
BUTTON_ROWS = 2
# The roster deliberately ends above the action buttons.  Its content can grow
# freely; this fixed viewport, rather than a growing sequence of row positions,
# is what keeps a large faction usable at every screen height.
ROSTER_TOP_Y = LEADER_Y + 40
ROSTER_BOTTOM = c.SCREEN_HEIGHT - PAD - BUTTON_ROWS * (BUTTON_HEIGHT + BUTTON_GAP)
ROSTER_ROW_HEIGHT = 30
ROSTER_SECTION_GAP = 16

class Faction_Screen(DockedPanelScreen):
    STATE = "FACTION"
    MENU_BUTTON = "btn_gp_faction"
    PANEL_WIDTH = PANEL_WIDTH

    def __init__(self):
        super().__init__()
        self.scroll.value = 0
        self.scroll.limit = 0
        self.scroll.content_rect = None

    def on_enter(self, app, previous):
        self.start_faction(app.states["MAP"])

    def start_faction(self, map_ref):
        self.open_panel(map_ref)
        self.scroll.value = 0
        self.refresh_ui()

    def get_panel_title(self):
        if not self.map_screen:
            return "Faction"
        faction = queries.get_country_faction(self.map_screen.session.player_country, self.map_screen.world.nation_data)
        return f"Faction: {faction}" if faction else "No Faction"

    def refresh_ui(self):
        self.elements = [self.make_close_button()]

        if not self.map_screen: return

        player_country = self.map_screen.session.player_country
        nation_data = self.map_screen.world.nation_data
        my_faction = queries.get_country_faction(player_country, nation_data)

        if not my_faction:
            return

        is_leader = queries.is_faction_leader(player_country, nation_data)
        width = (self.panel_rect.width - 2 * PAD - BUTTON_GAP) // 2
        size = (width, BUTTON_HEIGHT)
        left = self.panel_rect.x + PAD
        right = left + width + BUTTON_GAP
        top = c.SCREEN_HEIGHT - PAD - BUTTON_ROWS * BUTTON_HEIGHT - (BUTTON_ROWS - 1) * BUTTON_GAP
        bottom = top + BUTTON_HEIGHT + BUTTON_GAP

        # 1. Faction Territories Button
        btn_territories = Button(left, top, size, "blue", "Faction Territories", self.view_territories)
        self.elements.append(btn_territories)

        # 2. Rename Faction Button
        if is_leader:
            btn_rename = Button(right, top, size, "blue", "Rename Faction", self.start_rename)
            self.elements.append(btn_rename)

        # 3. Leave Faction Button
        btn_leave = Button(left, bottom, size, "orange", "Leave Faction", self.leave_faction)

        is_puppet = bool(nation_data.get(player_country, {}).get("master", ""))

        if is_leader:
            btn_leave.disabled = True
            btn_leave.text = "Leaders Cannot Leave"
        elif is_puppet:
            btn_leave.apply_state(enabled=False, text="Puppets Cannot Leave")

        self.elements.append(btn_leave)

        # 4. Disband Faction Button
        btn_disband = Button(right, bottom, size, "red", "Disband Faction", self.disband_faction)
        btn_disband.disabled = not is_leader
        self.elements.append(btn_disband)

        for button in self.elements[1:]:
            button.fit_text = True

    def leave_faction(self):
        self.diplomacy_action(self.map_screen.session.player_country, "LEAVE_FACTION")

    def disband_faction(self):
        self.diplomacy_action(self.map_screen.session.player_country, "DISBAND_FACTION")

    def view_territories(self):
        self.next_state, self.done = "FACTION_TERRITORIES", True
        
    def start_rename(self):
        """Opens the popup that asks for a new faction name."""
        player_country = self.map_screen.session.player_country
        current_name = queries.get_country_faction(player_country, self.map_screen.world.nation_data)
        dialogs.ask_string("Rename Faction", f"Enter a new name for {current_name}:", self.confirm_rename,
                           initial=current_name, allow_empty=False, max_length=c.FACTION_NAME_MAX_LENGTH)

    def confirm_rename(self, new_name):
        """Applies the popup's answer. Cancel gives None, which changes nothing."""
        if new_name is None or not self.map_screen: return
        player_country = self.map_screen.session.player_country
        old_name = queries.get_country_faction(player_country, self.map_screen.world.nation_data)
        new_name = new_name.strip()

        if new_name and old_name and new_name != old_name:
            renamed = faction_actions.rename_faction(
                self.map_screen.world.nation_data, player_country, old_name, new_name)
            if renamed:
                self.map_screen.show_feedback(f"Faction renamed to {new_name}")
                country_names.clear_country_name_cache(self.map_screen)
                self.map_screen.refresh_diplomacy_maps()
            else:
                self.map_screen.show_feedback(
                    "Faction names must be unique, and only its leader may rename it.")

        self.refresh_ui()

    def additional_events(self, event):
        self.handle_list_scroll(event, content=True)

    def additional_draw(self, surface):
        if not self.map_screen: return

        player_country = self.map_screen.session.player_country
        nation_data = self.map_screen.world.nation_data
        my_faction = queries.get_country_faction(player_country, nation_data)

        font_heading = fonts.get("heading2")
        font_normal = fonts.get("normal")

        if not my_faction:
            text = font_normal.render("You are not in a faction.", True, (150, 150, 150))
            surface.blit(text, (self.panel_rect.x + PAD, LEADER_Y))
            return

        # Alphabetize what the player reads, not the internal nation IDs.  The
        # latter can differ after a rename or imported save and should never
        # determine the visible roster order.
        members = sorted(
            queries.get_faction_members(my_faction, nation_data),
            key=lambda nation: (queries.get_country_display_name(nation, nation_data).casefold(),
                                nation),
        )
        leader = queries.get_faction_leader(my_faction, nation_data)

        leader_name = queries.get_country_display_name(leader, nation_data)
        leader_txt = font_heading.render(f"Leader: {leader_name}", True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(leader_txt, (self.panel_rect.x + PAD, LEADER_Y))

        self._draw_roster(surface, nation_data, my_faction, members,
                          font_heading, font_normal)

    def _draw_roster(self, surface, nation_data, faction, members,
                     font_heading, font_normal):
        """Draw a clipped, scrollable faction roster."""
        left = self.panel_rect.x + PAD
        self.scroll.content_rect = pygame.Rect(left, ROSTER_TOP_Y, self.panel_rect.width - 2 * PAD,
                                               ROSTER_BOTTOM - ROSTER_TOP_Y)

        content_height = ROSTER_ROW_HEIGHT * (len(members) + 1)
        self.scroll.limit = min(0, self.scroll.content_rect.height - content_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))

        y = self.scroll.content_rect.top + self.scroll.value
        with ui_bars.clip_scroll_region(surface, self.scroll.content_rect):
            surface.blit(font_heading.render("Members:", True, c.UI_TEXT_LIGHT), (left, y))
            y += ROSTER_ROW_HEIGHT
            for member in members:
                text_x = draw_flag_centered(surface, member, nation_data, left + 4,
                                             y, ROSTER_ROW_HEIGHT)
                name = self._member_label(member, nation_data)
                txt = font_normal.render(name, True, (255, 255, 255))
                surface.blit(txt, (text_x, y))
                y += ROSTER_ROW_HEIGHT

        if self.scroll.limit < 0:
            self.draw_list_scrollbar(surface, self.scroll.content_rect.right - 15,
                                     self.scroll.content_rect.top,
                                     self.scroll.content_rect.height, width=12)

    def _member_label(self, member, nation_data):
        """Return a player-facing roster label for a faction member."""
        name = queries.get_country_display_name(member, nation_data)
        if queries.is_government_in_exile(member, self.map_screen.world.map_data,
                                          nation_data):
            return f"{name} (Government in Exile)"
        return name

class Faction_Territories_Screen(Screen):
    back_state = "FACTION"

    def __init__(self):
        super().__init__()
        self.map_screen = None

    def on_enter(self, app, previous):
        self.start_view(app.states["MAP"])

    def start_view(self, map_ref):
        self.map_screen = map_ref
        self.map_screen.refresh_map_layers("faction_territories")
        self.refresh_ui()

    def refresh_ui(self):
        self.elements = [make_back_button(self.exit_screen)]

    def draw_background(self, surface):
        # Same live flat/checkerboard ocean background as the main map
        # (see Map_Screen.draw_background) instead of the generic always-on
        # checkerboard every other bg_image_path-less screen gets.
        if self.map_screen:
            self.map_screen.draw_background(surface)
        else:
            super().draw_background(surface)

    def additional_draw(self, surface):
        if not self.map_screen: return

        prev_layer = self.map_screen.base_layer
        prev_active = self.map_screen.active_map
        
        self.map_screen.base_layer = "FACTION_TERRITORIES"
        self.map_screen.rebuild_stale_map_layers("faction_territories")
        self.map_screen.active_map = self.map_screen.faction_territories_map
        
        self.map_screen.draw_clean_map_background(surface)
        
        self.map_screen.base_layer = prev_layer
        self.map_screen.active_map = prev_active
        
        ui_bars.draw_centered_title(surface, "Faction Territories (Pre-War Borders)", c.TOP_BAR_UI_CENTER_Y)

    def update(self):
        super().update()
        if self.map_screen:
            self.map_screen.camera.update(self.map_screen, c.SCREEN_HEIGHT)

    def handle_events(self, events):
        for event in events:
            super().handle_events([event])
            self.additional_events(event)

    def additional_events(self, event):
        if not self.map_screen: return
        
        if event.type in (pygame.MOUSEWHEEL, pygame.MOUSEMOTION, pygame.KEYDOWN):
            position = getattr(event, "pos", None)
            if position is None:
                position = pygame.mouse.get_pos()
            on_ui = map_input.map_ui_bar_at_position(self.map_screen, position)
            self.map_screen.camera.handle_input(event, self.map_screen, on_ui)

