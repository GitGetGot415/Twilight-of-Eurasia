import pygame
import data.constants as c
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets import ui_elements
from data import queries
from ui import dialogs
from ui.dialogs import pickers
from map_logic.diplomacy import actions, peace

# ==========================================
# LAYOUT
# ==========================================

POPUP_WIDTH = 450
POPUP_HEIGHT = 130
POPUP_MAX_LINES = 4
POPUP_START_X = (c.SCREEN_WIDTH // 2) - (POPUP_WIDTH // 2)
POPUP_START_Y = 100
POPUP_OFFSET_STEP = 30

# Close ("X") box, anchored to the popup's top-right corner.
POPUP_CLOSE_SIZE = 25
POPUP_CLOSE_INSET_X = 30
POPUP_CLOSE_INSET_Y = 5

class DiplomaticPopup:
    def __init__(self, sender, text, index, message=None):
        self.width = POPUP_WIDTH
        self.height = POPUP_HEIGHT
        #: The inbox entry this came from, so the popup can tell when it has
        #: been read. Kept by identity rather than copied: the Diplomacy log
        #: marks the same object read.
        self.message = message
        
        # Start positions
        start_x = POPUP_START_X
        start_y = POPUP_START_Y
        
        # Cascade offset (cap it so it doesn't push completely off screen)
        offset_step = POPUP_OFFSET_STEP
        max_offset = min(start_x, c.SCREEN_HEIGHT - start_y - self.height)
        total_offset = min(offset_step * index, max_offset)
        
        self.rect = pygame.Rect(start_x + total_offset, start_y + total_offset, self.width, self.height)
        self.x_rect = pygame.Rect(self.rect.right - POPUP_CLOSE_INSET_X, self.rect.y + POPUP_CLOSE_INSET_Y,
                                  POPUP_CLOSE_SIZE, POPUP_CLOSE_SIZE)

        self.sender = sender
        self.text = text
        self.is_dragging = False
        self.drag_offset_x = 0
        self.drag_offset_y = 0

        self.font_title = fonts.get("heading2")
        self.font_body = fonts.get("small")

    def handle_event(self, event):
        """Returns action string if a state change is needed, otherwise handles internal dragging."""
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.x_rect.collidepoint(event.pos):
                return "CLOSE"
            elif self.rect.collidepoint(event.pos):
                self.is_dragging = True
                self.drag_offset_x = self.rect.x - event.pos[0]
                self.drag_offset_y = self.rect.y - event.pos[1]
                return "DRAG"
                
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.is_dragging = False
            
        elif event.type == pygame.MOUSEMOTION:
            if self.is_dragging:
                self.rect.x = event.pos[0] + self.drag_offset_x
                self.rect.y = event.pos[1] + self.drag_offset_y
                self.x_rect.x = self.rect.right - POPUP_CLOSE_INSET_X
                self.x_rect.y = self.rect.y + POPUP_CLOSE_INSET_Y
                return "DRAG"
        return None

    def draw(self, surface):
        # Draw background
        ui_elements.draw_pixel_panel(surface, self.rect, (40, 40, 50), (200, 150, 50))

        # Draw close button
        ui_elements.draw_pixel_button(surface, self.x_rect, (150, 0, 0))
        x_surf = self.font_body.render("X", True, (255, 255, 255))
        surface.blit(x_surf, (self.x_rect.x + 8, self.x_rect.y + 3))

        # Draw Title
        title_surf = self.font_title.render(f"Diplomatic Alert: {self.sender}", True, c.COLOR_GOLD_HIGHLIGHT)
        surface.blit(title_surf, (self.rect.x + 10, self.rect.y + 10))

        # Capped at 4 lines so a long message can't spill out of the popup.
        lines = text_utils.wrap_text(self.text, self.font_body, self.width - 20,
                                     max_lines=POPUP_MAX_LINES)

        y_off = self.rect.y + 45
        for line in lines:
            line_surf = self.font_body.render(line, True, c.UI_TEXT_BRIGHT)
            surface.blit(line_surf, (self.rect.x + 10, y_off))
            y_off += 20


def spawn_popups_for_player(map_screen):
    """Show unseen messages in the player's inbox."""
    if not hasattr(map_screen, 'diplomatic_popups'):
        map_screen.diplomatic_popups = []
    player = map_screen.session.human_country
    if not player:
        return
    nation_data = map_screen.world.nation_data
    for msg in nation_data.get(player, {}).get("inbox", []):
        if not msg.get("popup_shown", False):
            sender = queries.get_country_display_name(msg.get("sender", ""), nation_data)
            popup = DiplomaticPopup(sender, msg.get("content", ""), len(map_screen.diplomatic_popups), message=msg)
            map_screen.diplomatic_popups.append(popup)
            msg["popup_shown"] = True


def close_spent_popups(map_screen):
    """Drops every popup whose message has been read. Called each frame.

    Closing one by hand is not the same thing: the X leaves the message unread,
    because dismissing an alert is not reading your mail.
    """
    popups = map_screen.diplomatic_popups
    if popups:
        map_screen.diplomatic_popups = [popup for popup in popups
                                        if popup.message is None or not popup.message.get("read")]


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
    if record.get("requests"):
        request = record["requests"][0]
        sender = queries.get_country_display_name(request["from"], nation_data)
        label = actions.ACTIONS[request["action"]].label
        if request["target"] != player:
            label += f" ({queries.get_country_display_name(request['target'], nation_data)})"

        def respond(accept):
            message = actions.respond(map_screen, player, request, bool(accept))
            _after_decision(map_screen, message, land=request["action"] == "WHITE_PEACE")

        dialogs.ask_yes_no(f"Request from {sender}", f"{sender} proposes: {label}.", respond,
                           yes_label="Accept", no_label="Decline")


def map_message_popups_visible(map_screen):
    """Whether map-level messages may sit above the current map workspace.

    Province details and other in-map menus need their own clear working area.
    Keep message popups alive while those menus are open, but neither draw nor
    let them intercept clicks until the player returns to the open map.
    """
    return not any((
        map_screen.selected_province,
        map_screen.session.selection_mode,
        map_screen.session.is_saving,
        map_screen.session.thread_error,
    ))

def handle_events(map_screen, event):
    if (not hasattr(map_screen, 'diplomatic_popups')
            or not map_message_popups_visible(map_screen)):
        return False

    # A popup that has been dealt with must not swallow the click that lands on
    # where it used to be, so it goes before anything is hit-tested.
    close_spent_popups(map_screen)

    # Process from top-most (last in list) to bottom-most
    for i in reversed(range(len(map_screen.diplomatic_popups))):
        popup = map_screen.diplomatic_popups[i]
        res = popup.handle_event(event)
        
        if res == "CLOSE":
            # Hybrid Audio execution for tactile feedback
            pickers.play_click_sound()
            map_screen.diplomatic_popups.pop(i)
            return True
            
        elif res == "DRAG":
            # Bring dragged window to front
            if event.type == pygame.MOUSEBUTTONDOWN:
                p = map_screen.diplomatic_popups.pop(i)
                map_screen.diplomatic_popups.append(p)
            return True
            
    return False

def draw(map_screen, surface):
    if not hasattr(map_screen, 'diplomatic_popups'):
        return
    close_spent_popups(map_screen)
    if not map_message_popups_visible(map_screen):
        return
    for popup in map_screen.diplomatic_popups:
        popup.draw(surface)

def clear_popups(map_screen):
    map_screen.diplomatic_popups = []
