import pygame
import data.constants as c
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets import ui_elements, flag_icons
from data import queries
from ui import dialogs
from ui.dialogs import pickers
from map_logic.diplomacy import actions, peace

# ==========================================
# LAYOUT
# ==========================================

# Popups share the center of the screen and only the top one shows.
# POPUP_HEIGHT is the minimum: long titles and messages make it taller.
POPUP_WIDTH = 480
POPUP_HEIGHT = 270

# The flags at the ends of the title bar, the sender's on the left.
POPUP_FLAG_SIZE = c.FLAG_SIZE
POPUP_FLAG_INSET = 10
POPUP_BODY_GAP = 20
POPUP_LINE_GAP = 4
POPUP_OK_SIZE = (120, 34)
POPUP_OK_BOTTOM = 14

ENTER_KEYS = (pygame.K_RETURN, pygame.K_KP_ENTER)


class DiplomaticPopup:
    def __init__(self, sender, about, text, nation_data):
        font = fonts.get("normal")
        render = lambda line: font.render(line, True, c.HUD_TEXT_COLOR)
        title_inset = 2 * POPUP_FLAG_INSET + POPUP_FLAG_SIZE[0]
        # The title bar is at least as tall as the flags; a long name wraps onto more lines.
        title = f"Transmission from {queries.get_country_display_name(sender, nation_data)}"
        self.title = [render(line) for line in text_utils.wrap_text(
            title, font, POPUP_WIDTH - 2 * title_inset - 12)]
        self.lines = [render(line) for line in text_utils.wrap_text(text, font, POPUP_WIDTH - 40)]
        self.ok_label = render("OK")

        title_height = max(POPUP_FLAG_SIZE[1], sum(line.get_height() for line in self.title) + 6)
        body_height = sum(line.get_height() + POPUP_LINE_GAP for line in self.lines)
        height = max(POPUP_HEIGHT, POPUP_FLAG_INSET + title_height + POPUP_BODY_GAP + body_height
                     + POPUP_BODY_GAP + POPUP_OK_SIZE[1] + POPUP_OK_BOTTOM)
        self.rect = pygame.Rect((c.SCREEN_WIDTH - POPUP_WIDTH) // 2, (c.SCREEN_HEIGHT - height) // 2,
                                POPUP_WIDTH, height)
        rect = self.rect
        self.title_rect = pygame.Rect(rect.x + title_inset, rect.y + POPUP_FLAG_INSET, rect.width - 2 * title_inset,
                                      title_height)
        flag_y = self.title_rect.centery - POPUP_FLAG_SIZE[1] // 2
        self.flags = [(flag_icons.flag_surface(nation, nation_data, POPUP_FLAG_SIZE), (x, flag_y)) for nation, x in (
            (sender, rect.x + POPUP_FLAG_INSET),
            (about, rect.right - POPUP_FLAG_INSET - POPUP_FLAG_SIZE[0])) if nation is not None]
        self.body_top = self.title_rect.bottom + POPUP_BODY_GAP
        self.ok_rect = pygame.Rect(0, 0, *POPUP_OK_SIZE)
        self.ok_rect.midbottom = (rect.centerx, rect.bottom - POPUP_OK_BOTTOM)

    def draw(self, surface):
        rect = self.rect
        ui_elements.draw_hud_frame(surface, rect)
        ui_elements.draw_pixel_panel(surface, self.title_rect, c.HUD_INSET_COLOR, c.HUD_PANEL_BORDER,
                                     border_width=1, recessed=True)
        y = self.title_rect.centery - sum(line.get_height() for line in self.title) // 2
        for line in self.title:
            surface.blit(line, line.get_rect(midtop=(self.title_rect.centerx, y)))
            y += line.get_height()
        for flag, position in self.flags:
            surface.blit(flag, position)
            pygame.draw.rect(surface, c.HUD_PANEL_BORDER, (*position, *POPUP_FLAG_SIZE), 1)

        y = self.body_top
        for line in self.lines:
            surface.blit(line, line.get_rect(midtop=(rect.centerx, y)))
            y += line.get_height() + POPUP_LINE_GAP

        ui_elements.draw_hud_button(surface, self.ok_rect,
                                    hovered=self.ok_rect.collidepoint(pygame.mouse.get_pos()))
        surface.blit(self.ok_label, self.ok_label.get_rect(center=self.ok_rect.center))


def spawn_popups(map_screen):
    """Present unseen messages for the current view."""
    session = map_screen.session
    nation_data = map_screen.world.nation_data
    if session.player_country == "Spectator":
        alerts = session.spectator_diplomatic_alerts
        # The newest alert goes at the bottom of the stack so the visible one stays put.
        map_screen.diplomatic_popups[:0] = [DiplomaticPopup(
            alert["sender"], alert.get("about"), alert["content"], nation_data) for alert in alerts]
        alerts.clear()
        return

    player = session.human_country
    if not player:
        return
    for msg in nation_data.get(player, {}).get("inbox", []):
        if not msg.get("popup_shown", False):
            map_screen.diplomatic_popups.append(DiplomaticPopup(
                msg.get("sender", ""), msg.get("about", player), msg.get("content", ""), nation_data))
            msg["popup_shown"] = True


def _after_decision(map_screen, message, *, land):
    map_screen.show_feedback(message)
    map_screen.refresh_diplomacy_maps(land=land)


def ask_decisions(map_screen):
    """Ask the player about the first request or peace conference waiting on them.

    The dialog is modal, so the clock stands still until it is answered; the
    next one is asked on a later frame.
    """
    player = map_screen.session.human_country
    record = map_screen.world.nation_data.get(player) if player else None
    if not record:
        return
    nation_data = map_screen.world.nation_data
    if record.get("peace_conferences"):
        loser = record["peace_conferences"][0]
        name = queries.get_country_display_name(loser, nation_data)

        def decide(answer):
            if loser in record.get("peace_conferences", []):
                record["peace_conferences"].remove(loser)
            terms = {True: peace.ANNEX, False: peace.PUPPET}.get(answer, peace.KEEP)
            peace.conclude(map_screen, loser, player, terms)
            _after_decision(map_screen, f"Peace conference with {name} concluded.", land=True)

        dialogs.ask_yes_no(
            f"{name} has capitulated",
            f"As the leading victor we set the terms. Every victor keeps the land it holds. "
            f"Do we annex the rest of {name}, make it our puppet, or leave it independent?",
            decide, yes_label="Annex", no_label="Puppet", back_label="Independent")
        return
    request = next((request for request in (record.get("requests") or ())
                    if request.get("action") in actions.ACTIONS), None)
    if request:
        sender = queries.get_country_display_name(request["from"], nation_data)
        label = actions.ACTIONS[request["action"]].label
        if request["target"] != player:
            label += f" ({queries.get_country_display_name(request['target'], nation_data)})"

        def respond(accept):
            message = actions.respond(map_screen, player, request, bool(accept))
            _after_decision(map_screen, message, land=False)

        dialogs.ask_yes_no(f"Request from {sender}", f"{sender} proposes: {label}.", respond,
                           yes_label="Accept", no_label="Decline")


def map_message_popups_visible(map_screen):
    """Messages show over the map and every screen on it (the map's panels, Orders,
    the focus tree), whatever else is open; only saving and a crash hide them."""
    return not (map_screen.session.is_saving or map_screen.session.thread_error)

def handle_events(map_screen, event, screen=None):
    """OK or Enter answers the top popup; holding Enter, whose key repeats, goes
    through them one after another. Other clicks on the popup go nowhere.
    screen: the screen showing them (the map when None), whose text fields keep Enter."""
    popups = map_screen.diplomatic_popups
    if not popups or not map_message_popups_visible(map_screen):
        return False
    top = popups[-1]
    if (event.type == pygame.KEYDOWN and event.key in ENTER_KEYS
            and not (screen or map_screen).text_input_active):
        _close_top(map_screen)
        return True
    if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) and top.rect.collidepoint(event.pos):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and top.ok_rect.collidepoint(event.pos):
            _close_top(map_screen)
        return True
    return False


def _close_top(map_screen):
    pickers.play_click_sound()
    map_screen.diplomatic_popups.pop()


def draw(map_screen, surface):
    """Only the top popup shows: the rest are hidden exactly beneath it."""
    if map_screen.diplomatic_popups and map_message_popups_visible(map_screen):
        map_screen.diplomatic_popups[-1].draw(surface)


def clear_popups(map_screen):
    map_screen.diplomatic_popups = []
