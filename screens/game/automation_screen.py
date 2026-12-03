import data.constants as c
from data import queries
from ui.widgets.ui_elements import Button
from ui.rendering.font_manager import fonts
from ui.navigation.screen import DockedPanelScreen
from ui import sound_effects
from map_logic.ai.automation_logic import (
    automate_player_construction, clear_player_construction,
    automate_player_movement, clear_player_movement,
    automate_player_research, clear_player_research
)

from ui.dialogs import ask_yes_no


#: label, automation-state key, "do it now" action, "undo it" action.
#: One list: the drawing pass used to carry its own copy of just the labels,
#: which is how a row could be renamed in one place and not the other.
AUTOMATION_OPTIONS = (
    ("Construction", "construction", automate_player_construction, clear_player_construction),
    ("Troop Movement", "movement", automate_player_movement, clear_player_movement),
    ("Research", "research", automate_player_research, clear_player_research),
)

# The panel docked on the left of the map (DockedPanelScreen): per option, its
# name and then its three buttons in a row.
PANEL_WIDTH = 480
PAD = DockedPanelScreen.PAD
ROW_TOP = DockedPanelScreen.CONTENT_TOP
ROW_SPACING = 90
BUTTON_OFFSET_Y = 30
BUTTON_HEIGHT = 30
BUTTON_GAP = 8


class Automation_Screen(DockedPanelScreen):
    STATE = "AUTOMATION"
    MENU_BUTTON = "btn_gp_automation"
    PANEL_WIDTH = PANEL_WIDTH
    PANEL_TITLE = "Automation Settings"
    is_valid_player = False

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.player = self.map_screen.session.player_country
        self.is_valid_player = self.player in self.map_screen.world.nation_data and self.player not in ["Spectator", "None", "Editor"]

        # Initialize automation state if not exists
        if self.is_valid_player:
            p_data = self.map_screen.world.nation_data[self.player]
            if "automation" not in p_data:
                p_data["automation"] = {"construction": False, "movement": False, "research": False}

        self.refresh_ui()

    def refresh_ui(self):
        self.elements = [self.make_close_button()]

        if not self.is_valid_player:
            return

        width = (self.panel_rect.width - 2 * PAD - 2 * BUTTON_GAP) // 3
        x_positions = [self.panel_rect.x + PAD + column * (width + BUTTON_GAP) for column in range(3)]
        y_pos = ROW_TOP + BUTTON_OFFSET_Y
        for name, key, auto_func, clear_func in AUTOMATION_OPTIONS:
            is_checked = self.map_screen.world.nation_data[self.player]["automation"].get(key, False)
            chk_col = "green" if is_checked else "grey"
            btn_chk = Button(x_positions[0], y_pos, (width, BUTTON_HEIGHT), chk_col, "Automate Next Turn", lambda k=key: self.toggle_automation(k), font_preset="button_small")

            btn_clr = Button(x_positions[1], y_pos, (width, BUTTON_HEIGHT), "orange", "Clear", lambda f=clear_func: self.confirm_then(f, "Clear moves? This will refund/pause everything."), font_preset="button_small")

            btn_run = Button(x_positions[2], y_pos, (width, BUTTON_HEIGHT), "blue", "Automate This Turn", lambda f=auto_func: self.confirm_then(f, "Automate this turn? May overwrite your current queue/moves."), font_preset="button_small")

            for button in (btn_chk, btn_clr, btn_run):
                button.fit_text = True
            self.elements.extend([btn_chk, btn_clr, btn_run])
            y_pos += ROW_SPACING

    def toggle_automation(self, key):
        if self.is_valid_player:
            val = self.map_screen.world.nation_data[self.player]["automation"].get(key, False)
            self.map_screen.world.nation_data[self.player]["automation"][key] = not val
            # The menu button counts the options turned on.
            self.refresh_menu_row()
            self.refresh_ui()

    def confirm_then(self, action, question):
        """Asks before running a destructive automation action.

        Was a hand-rolled dimming overlay, box and Cancel/Confirm pair kept in
        `confirm_action`/`confirm_text` on the screen; ask_yes_no is the same
        prompt with Enter/Esc handling and the standard chrome.
        """

        def answered(confirmed):
            if confirmed and self.is_valid_player:
                clearing_orders = action is clear_player_movement and any(
                    unit.get("owner") == self.player and unit.get("order")
                    for province in self.map_screen.world.map_data.values()
                    for unit in province.get("units", []))
                action(self.map_screen)
                if action in (clear_player_construction, automate_player_construction):
                    # Rebuild cached training markers after construction queue changes.
                    self.map_screen.invalidate_map_presentation_cache()
                if clearing_orders:
                    sound_effects.play_ui_sound("cancel_orders")
            self.refresh_ui()

        ask_yes_no("Automation", question, answered)

    def additional_draw(self, surface):
        if not self.is_valid_player:
            msg_font = fonts.get("normal")
            msg_surf = msg_font.render("Automation is not available in Spectator Mode.", True, (255, 150, 150))
            surface.blit(msg_surf, (self.panel_rect.x + PAD, ROW_TOP))
            return

        heading_font = fonts.get("heading2")
        y_pos = ROW_TOP
        for name, _key, _auto, _clear in AUTOMATION_OPTIONS:
            lbl_surf = heading_font.render(name, True, c.UI_TEXT_LIGHT)
            surface.blit(lbl_surf, (self.panel_rect.x + PAD, y_pos))
            y_pos += ROW_SPACING
