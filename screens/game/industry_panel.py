from data import queries
from map_logic.actions import production_actions
from screens.game import map_input
from ui.dialogs import pickers
from ui.navigation.screen import DockedPanelScreen
from ui.widgets.ui_elements import Button


class CountryIndustryPanel(DockedPanelScreen):
    """National production and deployment share country selection and edit permissions."""

    country_id = None

    def on_enter(self, app, previous):
        game_map = app.states["MAP"]
        player = game_map.session.player_country
        self.spectating = player == "Spectator"
        if self.spectating:
            owner = (game_map.selected_province or {}).get("owner")
            player = owner if queries.is_playable(owner, game_map.world.nation_data) else self.country_id
        self.open_panel(game_map)
        self.select_country(player)

    def select_country(self, country_id):
        self.country_id = country_id if queries.is_playable(country_id, self.map_screen.world.nation_data) else None
        self.reset_panel()
        self.refresh_ui()

    def reset_panel(self):
        self.scroll.value = 0
        self.scroll.cancel()

    def country_data(self):
        return self.map_screen.world.nation_data.get(self.country_id, {})

    def get_panel_title(self):
        if self.spectating and self.country_id:
            return f"{self.PANEL_TITLE} · {self.country_name(self.country_id)}"
        return self.PANEL_TITLE

    def country_name(self, country_id):
        return queries.get_country_display_name(country_id, self.map_screen.world.nation_data)

    def country_button(self, x, y):
        return Button(x, y, (140, 30), "grey", "Choose Country", self.pick_country, font_preset="small")

    def pick_country(self):
        world = self.map_screen.world
        countries = [(self.country_name(cid), cid) for cid in queries.get_living_nations(world.map_data)
                     if queries.is_playable(cid, world.nation_data)]
        countries.sort(key=lambda entry: entry[0].casefold())
        pickers.open_listbox_selector(self, self.PANEL_TITLE, "Choose a country", countries,
                                      self.select_country, selected_value=self.country_id)

    def can_edit(self):
        return self.country_id is not None and production_actions.production_permission(self.map_screen, self.country_id)

    def handle_orders_key(self):
        map_input.handle_view_mode_keybind(self.map_screen, "UNITS", "ORDERS", origin=self)

    def handle_economy_key(self):
        map_input.handle_view_mode_keybind(self.map_screen, "ECONOMY", "ECONOMY", origin=self)

    def apply_industry_action(self, action, *args, feedback=None):
        session = self.map_screen.session
        if (not self.can_edit() or session.world_busy or session.viewing_ai_moves
                or session.ai_is_thinking or session.is_refreshing or session.is_saving):
            return False
        try:
            action(self.map_screen, self.country_id, *args)
        except ValueError as error:
            self.map_screen.show_feedback(str(error))
            return False
        self.map_screen.invalidate_map_presentation_cache()
        if feedback:
            self.map_screen.show_feedback(feedback)
        self.refresh_ui()
        return True
