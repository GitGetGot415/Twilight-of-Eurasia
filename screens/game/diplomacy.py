"""Country offers and diplomatic notices shown on one screen."""

import data.constants as c
from data import queries
from map_logic.diplomacy import diplomacy_messages, peace_scope, player_diplomacy_actions, ratification, restrictions, war_calls
from map_logic.diplomacy.action_definitions import BILATERAL_ACTIONS, availability
from screens.game.deal_screen import open_trade_menu
from screens.game.peace_screen import open_view_peace_treaty_menu, open_view_trade_deal_menu
from ui import dialogs
from ui.dialogs import pickers
from ui.navigation.screen import Screen
from ui.rendering.font_manager import fonts
from ui.widgets.ui_elements import Button, make_back_button


class DiplomacyScreen(Screen):
    title = "Diplomacy"
    back_state = "MAP"

    def __init__(self):
        self.selected_recipient = None
        self.rows = []
        super().__init__()

    def on_enter(self, app, previous):
        self.map_screen = app.states["MAP"]
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        incoming = [country for country in world.nation_data if country != player
                    and self._has_offer(country)]
        asked = ratification.pending_for(world.nation_data, player)
        self.selected_recipient = asked.get("signatory") if asked else next(iter(incoming), None)
        self.refresh_ui()

    def choose_country(self):
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        living = set(queries.get_living_nations(world.map_data))
        living.update(msg.get("sender", "").removeprefix("To: ")
                      for msg in world.nation_data.get(player, {}).get("inbox", [])
                      if msg.get("type") == "DIPLOMACY")
        labels = {f"{queries.get_country_display_name(key, world.nation_data)} ({key})": key
                  for key in world.nation_data if key != player and (key in living or self._has_offer(key))}

        def select(label):
            self.selected_recipient = labels[label]
            self.refresh_ui()

        pickers.open_listbox_selector(self, "Diplomacy", "Choose a country", sorted(labels), select)

    def _has_offer(self, country):
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        action, turns = queries.get_diplomatic_status(country, player, world.nation_data)
        asked = ratification.pending_for(world.nation_data, player)
        return (bool(turns and action in BILATERAL_ACTIONS)
                or bool(peace_scope.pending_choice(world.nation_data, player, country))
                or bool(asked and asked.get("signatory") == country))

    def refresh_ui(self):
        self.elements = [make_back_button(self.exit_screen)]
        self.rows = []
        if self.map_screen is None:
            return
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        target = self.selected_recipient
        self.elements.append(Button(30, 105, (250, 40), "blue", "Choose Country", self.choose_country))
        self.elements.append(Button(300, 105, (190, 40), "blue", "Recent Decisions", self.show_decisions))
        if target is None:
            self.rows.append((30, 180, "Choose a country to review its offers."))
            return
        name = queries.get_country_display_name(target, world.nation_data)
        self.rows.append((30, 175, name))
        if not self.map_screen.session.tactical_mode and player_diplomacy_actions.can_edit_diplomacy(self.map_screen):
            self.elements.append(Button(510, 105, (190, 40), "blue", "Propose Trade",
                                        lambda: open_trade_menu(self.map_screen, target)))
        y = 222
        offers = self._open_offers()
        if not offers:
            self.rows.append((30, y, "No offers awaiting a decision."))
        for offer in offers:
            self.rows.append((30, y, offer["fallback"]))
            y += 32
            for row in offer.get("rows") or [offer["buttons"]]:
                for index, button in enumerate(row):
                    button.rect.topleft = (30 + 230 * index, y)
                    self.elements.append(button)
                y += 43
            y += 14
        for record in world.nation_data.get(player, {}).get("inbox", []):
            if (record.get("type") == "DIPLOMACY"
                    and record.get("sender", "").removeprefix("To: ") == target):
                record["read"] = True

    def additional_draw(self, surface):
        font = fonts.get("normal")
        for x, y, text in self.rows:
            surface.blit(font.render(text, True, c.UI_TEXT_LIGHT), (x, y))

    def show_decisions(self):
        world = self.map_screen.world
        player = self.map_screen.session.player_country
        records = [record for record in world.nation_data.get(player, {}).get("inbox", [])
                   if record.get("type") == "DIPLOMACY" and not diplomacy_messages.is_forwarded(record)]
        for record in records:
            record["read"] = True
        recent = [f"{record.get('sender', '')}  {record.get('content', '')}" for record in records[:30]]
        dialogs.show_info("Recent Diplomatic Decisions", "\n\n".join(recent) if recent else "No decisions recorded.")

    @staticmethod
    def _offer_button(color, label, callback, enabled=True):
        button = Button(0, 0, (220, 36), color, label, callback, font_preset="button_small")
        button.fit_text = True
        button.apply_state(enabled=enabled, color=color)
        return button

    def accept_proposal(self, target):
        player_diplomacy_actions.handle_accept_req(self.map_screen, target, "")
        self.refresh_ui()

    def reject_proposal(self, target):
        player_diplomacy_actions.handle_reject_req(self.map_screen, target, "")
        self.refresh_ui()

    def view_peace_treaty(self, target, params):
        open_view_peace_treaty_menu(self.map_screen, target, params=params)

    def view_trade_deal(self, target, params):
        open_view_trade_deal_menu(self.map_screen, target, params=params)

    def _open_offers(self):
        nation_data = self.map_screen.world.nation_data
        player = self.map_screen.session.player_country
        target = self.selected_recipient
        editable = (not self.map_screen.session.tactical_mode
                    and player_diplomacy_actions.can_edit_diplomacy(self.map_screen))
        offers = []

        choice = peace_scope.pending_choice(nation_data, player, target)
        if choice:
            rows = []
            for proposer, label in ((player, "Your Terms"), (target, "Their Terms")):
                deal = choice["offers"][proposer]["deal"]
                selected = choice.get("selected") == proposer
                rows.append([
                    self._offer_button("yellow", f"View {label}", lambda p=proposer, d=deal: self.view_peace_treaty(p, d)),
                    self._offer_button("green", f"{label} Selected" if selected else f"Choose {label}",
                                       lambda p=proposer: self.choose_peace_offer(target, choice["round_id"], p),
                                       editable and not selected),
                ])
            offers.append({"action": peace_scope.CHOICE_ACTION, "request_id": choice["round_id"],
                           "fallback": peace_scope.CHOICE_PROMPT, "is_system": True, "rows": rows,
                           "buttons": [button for row in rows for button in row]})

        asked = ratification.pending_for(nation_data, player)
        if asked and asked.get("signatory") == target:
            verdict = asked.get("verdict")
            ratified = verdict == ratification.RATIFY
            refused = verdict == ratification.REFUSE
            offers.append({
                "action": ratification.ACTION, "request_id": None,
                "fallback": ratification.ask_text(target, asked.get("opponent", "")),
                "buttons": [
                    self._offer_button("green", "Ratified (undo)" if ratified else "Ratify Treaty",
                                       self.clear_ratification if ratified else lambda: self.answer_ratification(True),
                                       editable and not refused),
                    self._offer_button("red", "Refused (undo)" if refused else "Refuse & Leave Faction",
                                       self.clear_ratification if refused else lambda: self.answer_ratification(False),
                                       editable and not ratified),
                    self._offer_button("yellow", "View Treaty", lambda: self.view_peace_treaty(target, asked.get("deal"))),
                ]})

        action, turns = queries.get_diplomatic_status(target, player, nation_data)
        if turns > 0 and action in BILATERAL_ACTIONS:
            reason = (war_calls.request_block_reason(action, target, player, nation_data)
                      or restrictions.faction_request_block_reason(action, target, player, nation_data))
            if reason:
                # Preview the reason locally. Turn resolution records the outcome in both inboxes.
                offers.append({"action": action, "request_id": None, "fallback": reason,
                               "is_system": True, "buttons": []})
                return offers
            verdict, queued_action = diplomacy_messages.get_response_status(nation_data, player, target)
            answered = queued_action == action
            accepted = answered and verdict == diplomacy_messages.RESPONSE_ACCEPT
            declined = answered and verdict == diplomacy_messages.RESPONSE_REJECT
            name = action.replace("_", " ").title()
            is_peace = action in ("PEACE_TREATY", "CEASEFIRE")
            is_trade = action == "TRADE"
            view_label = "View Peace Treaty" if is_peace else "View Trade Deal" if is_trade else "View Offer"
            view = self.view_peace_treaty if is_peace else self.view_trade_deal
            request = diplomacy_messages.get_pending(nation_data, target, player)
            fallback = c.PEACE_WHITE_PEACE if is_peace else {}
            params = request.get("parameters", request.get("message", fallback))
            # A trade can arrive after a war broke out while it waited; the
            # send rule then refuses it, so accepting it is unavailable too.
            acceptable = not is_trade or availability(self.map_screen, target, player, action).allowed
            if is_peace:
                wars = peace_scope.offer_wars(target, player, request, nation_data)
                acceptable = not peace_scope.settlement_block(wars, nation_data)
                params = peace_scope.recorded_offer(target, player, request, nation_data)
            departing = peace_scope.departing_member(target, player, nation_data) if is_peace else None
            fallback = diplomacy_messages.announcement_for(action)
            if departing and wars:
                country = queries.get_country_display_name(departing, nation_data)
                fallback = f"{country} leaves its faction if this treaty takes effect."
            offers.append({
                "action": action, "request_id": request.get("request_id"),
                "fallback": fallback,
                "buttons": [
                    # Replies remain independent of our outgoing diplomat's travel state.
                    self._offer_button("green", "Undo Accept" if accepted else f"Accept {name}",
                                       lambda: self.accept_proposal(target),
                                       editable and not declined and (accepted or acceptable)),
                    self._offer_button("red", "Undo Decline" if declined else f"Decline {name}",
                                       lambda: self.reject_proposal(target), editable and not accepted),
                    self._offer_button("yellow", view_label, lambda: view(target, params), is_peace or is_trade),
                ]})
        return offers

    def choose_peace_offer(self, opponent, round_id, proposer):
        if self.map_screen.session.tactical_mode or not player_diplomacy_actions.can_edit_diplomacy(self.map_screen):
            return
        peace_scope.choose_offer(self.map_screen.world.nation_data, self.map_screen.session.player_country, opponent, round_id, proposer)
        self.refresh_ui()

    def answer_ratification(self, accept):
        if self.map_screen.session.tactical_mode:
            return
        player_diplomacy_actions.handle_ratify_treaty(self.map_screen, accept)
        self.refresh_ui()

    def clear_ratification(self):
        """Takes back an answer, while the leader is still waiting on it."""
        if self.map_screen.session.tactical_mode or not player_diplomacy_actions.can_edit_diplomacy(self.map_screen):
            return

        ratification.pending_for(self.map_screen.world.nation_data,
                                 self.map_screen.session.player_country).pop("verdict", None)
        self.refresh_ui()

