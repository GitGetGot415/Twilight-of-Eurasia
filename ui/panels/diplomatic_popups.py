import pygame
import data.constants as c
from ui.rendering.font_manager import fonts
from ui.widgets import text_utils
from ui.widgets import ui_elements, flag_icons
from data import queries
from ui import dialogs, sound_effects
from map_logic.diplomacy import actions
from data.game_state import HOURS_PER_DAY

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

# A superevent (actions.SUPEREVENT): a larger popup over the others, with its
# title in gold and its own button label. It plays Tank Explosion, the clock
# pauses until it is closed, and the music switches to another song (main.py).
# A left drag anywhere on it but its button moves it.
SUPEREVENT_WIDTH = 640
SUPEREVENT_PAD = 24
SUPEREVENT_GAP = 18
SUPEREVENT_BUTTON_HEIGHT = 40
SUPEREVENT_BUTTON_MIN_WIDTH = 160
SUPEREVENT_TITLE_COLOR = c.COLOR_GOLD_HIGHLIGHT

# Diplomatic notices (wars, annexations, new factions and every other
# diplomatic event, actions.announce) all appear at the same spot in the
# bottom-right corner above the map-mode box, each newer one in front. Their
# bar fills over the war_notice_days rule, then they go. A left drag moves one
# (and brings it to the front); a right click removes one. Those about the
# player's own country are popups instead.
NOTICE_WIDTH = 340
NOTICE_PAD = 10
NOTICE_GAP = 6
NOTICE_FLAG_SIZE = (48, 32)
NOTICE_BODY_LINE_COUNT = 4
NOTICE_BAR_HEIGHT = 10
NOTICE_NAME_COLOR = c.COLOR_GOLD_HIGHLIGHT
NOTICE_WAR_COLOR = c.COLOR_DANGER_RED
NOTICE_BAR_COLOR = (80, 150, 70)
NOTICE_TITLES = {actions.WAR_DECLARED: "War declared", actions.WAR_JOINED: "New war participant",
                 actions.ANNEXED: "Country annexed", actions.FACTION_CREATED: "Faction created",
                 actions.DIPLOMATIC_EVENT: "Diplomacy"}
# The titles of popups that are not transmissions: the notices'.
POPUP_TITLES = NOTICE_TITLES


class DiplomaticPopup:
    def __init__(self, sender, about, text, nation_data, title=None):
        self.has_appeared = False
        font = fonts.get("normal")
        render = lambda line: font.render(line, True, c.HUD_TEXT_COLOR)
        title_inset = 2 * POPUP_FLAG_INSET + POPUP_FLAG_SIZE[0]
        # The title bar is at least as tall as the flags; a long name wraps onto more lines.
        if title is None:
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
        # One flag for a message about the sender itself.
        self.flags = self.flags[:1] if about == sender else self.flags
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


class SuperEventPopup:
    """A superevent: title, text and one button, centred over the map."""

    def __init__(self, title, text, button):
        self.has_appeared = False
        title_font, font = fonts.get("heading1"), fonts.get("normal")
        width = SUPEREVENT_WIDTH - 2 * SUPEREVENT_PAD
        self.title = [title_font.render(line, True, SUPEREVENT_TITLE_COLOR)
                      for line in text_utils.wrap_text(title, title_font, width)]
        self.lines = [font.render(line, True, c.HUD_TEXT_COLOR) for line in text_utils.wrap_text(text, font, width)]
        self.ok_label = font.render(button, True, c.HUD_TEXT_COLOR)
        title_height = sum(line.get_height() for line in self.title)
        body_height = sum(line.get_height() + POPUP_LINE_GAP for line in self.lines)
        height = (2 * SUPEREVENT_PAD + title_height + 2 * SUPEREVENT_GAP + body_height
                  + SUPEREVENT_BUTTON_HEIGHT)
        self.rect = pygame.Rect((c.SCREEN_WIDTH - SUPEREVENT_WIDTH) // 2, (c.SCREEN_HEIGHT - height) // 2,
                                SUPEREVENT_WIDTH, height)
        self.body_top = self.rect.y + SUPEREVENT_PAD + title_height + SUPEREVENT_GAP
        self.ok_rect = pygame.Rect(0, 0, max(SUPEREVENT_BUTTON_MIN_WIDTH, self.ok_label.get_width() + 40),
                                   SUPEREVENT_BUTTON_HEIGHT)
        self.ok_rect.midbottom = (self.rect.centerx, self.rect.bottom - SUPEREVENT_PAD)

    def move_to(self, topleft):
        """Moves the popup, kept on the screen, with its text and button."""
        old_x, old_y = self.rect.topleft
        self.rect.topleft = topleft
        self.rect.clamp_ip(pygame.Rect(0, 0, c.SCREEN_WIDTH, c.SCREEN_HEIGHT))
        self.body_top += self.rect.y - old_y
        self.ok_rect.move_ip(self.rect.x - old_x, self.rect.y - old_y)

    def draw(self, surface):
        rect = self.rect
        ui_elements.draw_hud_frame(surface, rect)
        y = rect.y + SUPEREVENT_PAD
        for line in self.title:
            surface.blit(line, line.get_rect(midtop=(rect.centerx, y)))
            y += line.get_height()
        y = self.body_top
        for line in self.lines:
            surface.blit(line, line.get_rect(midtop=(rect.centerx, y)))
            y += line.get_height() + POPUP_LINE_GAP
        ui_elements.draw_hud_button(surface, self.ok_rect,
                                    hovered=self.ok_rect.collidepoint(pygame.mouse.get_pos()))
        surface.blit(self.ok_label, self.ok_label.get_rect(center=self.ok_rect.center))


def superevent_open(map_screen):
    """Whether a superevent is waiting to be closed (main.py switches the song when one appears)."""
    return any(isinstance(popup, SuperEventPopup) for popup in map_screen.diplomatic_popups)


def _wrap_colored(parts, font, max_width):
    """Wrap (text, color) parts word by word into lines of rendered words."""
    lines, line, width = [], [], 0
    space = font.size(" ")[0]
    after_space = True
    for text, color in parts:
        for index, word in enumerate(text.split(" ")):
            if not word:
                continue
            # A part continues the previous word when neither side has a space ("Japan" + "'s").
            joined = line and index == 0 and not after_space
            piece = font.render(word, True, color)
            if piece.get_width() > max_width:
                chunks = text_utils.wrap_text(word, font, max_width)
                if line:
                    lines.append(line)
                lines.extend([(font.render(chunk, True, color), 0)] for chunk in chunks[:-1])
                piece = font.render(chunks[-1], True, color)
                line, width, joined = [], 0, False
            gap = 0 if joined or not line else space
            if line and width + gap + piece.get_width() > max_width and not joined:
                lines.append(line)
                line, width, gap = [], 0, 0
            line.append((piece, width + gap))
            width += gap + piece.get_width()
        after_space = text.endswith(" ")
    if line:
        lines.append(line)
    return lines


class WarNotice:
    """A corner card for a war declaration or annexation, like HoI4's notifications."""

    def __init__(self, kind, sender, about, nation_data, start_hour, content=""):
        self.has_appeared = False
        font = fonts.get("normal")
        name = lambda nation: queries.get_country_display_name(nation, nation_data)
        if kind == actions.ANNEXED:
            # sender annexed about.
            parts = [(name(about), NOTICE_NAME_COLOR), (" has been ", c.HUD_TEXT_COLOR),
                     ("annexed", NOTICE_WAR_COLOR), (" by ", c.HUD_TEXT_COLOR),
                     (name(sender), NOTICE_NAME_COLOR), (".", c.HUD_TEXT_COLOR)]
        elif kind == actions.WAR_JOINED:
            parts = [("We have joined ", c.HUD_TEXT_COLOR), (name(sender), NOTICE_NAME_COLOR),
                     ("'s ", c.HUD_TEXT_COLOR), ("war", NOTICE_WAR_COLOR), (" on ", c.HUD_TEXT_COLOR),
                     (name(about), NOTICE_NAME_COLOR), (".", c.HUD_TEXT_COLOR)]
        elif kind == actions.WAR_DECLARED:
            parts = [(name(sender), NOTICE_NAME_COLOR), (" has ", c.HUD_TEXT_COLOR),
                     ("declared war", NOTICE_WAR_COLOR), (" on ", c.HUD_TEXT_COLOR),
                     (name(about), NOTICE_NAME_COLOR), ("!", c.HUD_TEXT_COLOR)]
        else:
            # A new faction or another diplomatic event: its message.
            parts = [(content, c.HUD_TEXT_COLOR)]
        title_width = NOTICE_WIDTH - 2 * (2 * NOTICE_PAD + NOTICE_FLAG_SIZE[0])
        self.title = [font.render(line, True, c.HUD_TEXT_COLOR)
                      for line in text_utils.wrap_text(NOTICE_TITLES[kind], font, title_width)]
        body_width = NOTICE_WIDTH - 2 * NOTICE_PAD
        line_height = font.get_height()
        self.body_height = NOTICE_BODY_LINE_COUNT * line_height
        lines = _wrap_colored(parts, font, body_width)
        line_widths = [line[-1][1] + line[-1][0].get_width() for line in lines]
        body = pygame.Surface((max(line_widths), len(lines) * line_height), pygame.SRCALPHA)
        for row, (line, width) in enumerate(zip(lines, line_widths)):
            x = (body.get_width() - width) // 2
            for piece, offset in line:
                body.blit(piece, (x + offset, row * line_height))
        scale = min(1.0, body_width / body.get_width(), self.body_height / body.get_height())
        if scale < 1.0:
            size = tuple(max(1, int(dimension * scale)) for dimension in body.get_size())
            body = pygame.transform.smoothscale(body, size)
        self.body = body
        # One flag for an event about the sender alone.
        self.flags = [flag_icons.flag_surface(nation, nation_data, NOTICE_FLAG_SIZE)
                      for nation in dict.fromkeys((sender, about)) if nation is not None]
        self.title_height = max(NOTICE_FLAG_SIZE[1], 2 * line_height)
        height = 2 * NOTICE_PAD + self.title_height + 2 * NOTICE_GAP + self.body_height + NOTICE_BAR_HEIGHT
        self.start_hour = start_hour
        self.rect = pygame.Rect(0, 0, NOTICE_WIDTH, height)

    def draw(self, surface, progress):
        rect = self.rect
        ui_elements.draw_hud_frame(surface, rect)
        top = rect.y + NOTICE_PAD
        flag_y = top + (self.title_height - NOTICE_FLAG_SIZE[1]) // 2
        for flag, x in zip(self.flags, (rect.x + NOTICE_PAD, rect.right - NOTICE_PAD - NOTICE_FLAG_SIZE[0])):
            surface.blit(flag, (x, flag_y))
            pygame.draw.rect(surface, c.HUD_PANEL_BORDER, (x, flag_y, *NOTICE_FLAG_SIZE), 1)
        y = top + (self.title_height - sum(line.get_height() for line in self.title)) // 2
        for line in self.title:
            surface.blit(line, line.get_rect(midtop=(rect.centerx, y)))
            y += line.get_height()
        body_y = top + self.title_height + NOTICE_GAP + self.body_height // 2
        surface.blit(self.body, self.body.get_rect(center=(rect.centerx, body_y)))
        bar = pygame.Rect(rect.x + NOTICE_PAD, rect.bottom - NOTICE_PAD - NOTICE_BAR_HEIGHT,
                          rect.width - 2 * NOTICE_PAD, NOTICE_BAR_HEIGHT)
        ui_elements.draw_progress_bar(surface, bar, progress, NOTICE_BAR_COLOR,
                                      track_color=c.HUD_INSET_COLOR, border_color=c.HUD_PANEL_BORDER)


def _game_hour(map_screen):
    time_manager = map_screen.world.time_manager
    return time_manager.elapsed_days * HOURS_PER_DAY + time_manager.hour


def _notice_hours(map_screen):
    return max(1, queries.scenario_rule(map_screen.world.scenario_settings, "war_notice_days")) * HOURS_PER_DAY


def _concerns_player(map_screen, message, about, nation_data):
    """Whether a notice is about the player's country: it joined an ally's war,
    or is a side of the declared war, the annexation or the new faction, itself
    or by faction. actions.announce already sent the countries in any other
    event their own message, so its notices never are."""
    player = map_screen.session.human_country
    kind = message.get("type")
    if not player or kind == actions.DIPLOMATIC_EVENT:
        return False
    if kind not in (actions.WAR_DECLARED, actions.ANNEXED, actions.FACTION_CREATED):
        return True
    return any(nation == player or queries.are_in_same_faction(player, nation, nation_data)
               for nation in (message.get("sender"), about) if nation)


def _add_message(map_screen, message, about, nation_data):
    """A diplomatic notice becomes a corner card, unless it is about the player's
    country; it and any other message become a popup."""
    kind = message.get("type")
    if kind == actions.SUPEREVENT:
        session = map_screen.session
        if not session.clock_paused:
            # The clock starts again once the last superevent is closed.
            session.clock_paused = True
            map_screen._superevent_paused_clock = True
        map_screen.diplomatic_popups.append(SuperEventPopup(
            message.get("title", ""), message.get("content", ""), message.get("button", "OK")))
    elif kind in NOTICE_TITLES and not _concerns_player(map_screen, message, about, nation_data):
        notice = WarNotice(kind, message.get("sender", ""), about, nation_data, _game_hour(map_screen),
                           message.get("content", ""))
        tray = map_screen.map_mode_rect
        notice.rect.bottomright = (tray.right, tray.top - NOTICE_GAP)
        map_screen.war_notices.append(notice)
    else:
        map_screen.diplomatic_popups.append(DiplomaticPopup(
            message.get("sender", ""), about, message.get("content", ""), nation_data,
            title=POPUP_TITLES.get(kind)))


def spawn_popups(map_screen):
    """Present unseen messages for the current view."""
    session = map_screen.session
    nation_data = map_screen.world.nation_data
    if session.player_country == "Spectator":
        alerts = session.spectator_diplomatic_alerts
        popups = map_screen.diplomatic_popups
        map_screen.diplomatic_popups = []
        first_new = len(map_screen.war_notices)
        for alert in alerts:
            _add_message(map_screen, alert, alert.get("about"), nation_data)
        # The newest alert goes at the bottom of the stack so the visible one stays put.
        map_screen.diplomatic_popups += popups
        _newest_notice_in_front(map_screen, first_new)
        _superevents_on_top(map_screen)
        alerts.clear()
        return

    player = session.human_country
    if not player:
        return
    first_new = len(map_screen.war_notices)
    for msg in nation_data.get(player, {}).get("inbox", []):
        if not msg.get("popup_shown", False):
            _add_message(map_screen, msg, msg.get("about", player), nation_data)
            msg["popup_shown"] = True
    _newest_notice_in_front(map_screen, first_new)
    _superevents_on_top(map_screen)


def _superevents_on_top(map_screen):
    """Superevents show before ordinary popups (the last popup shows)."""
    map_screen.diplomatic_popups.sort(key=lambda popup: isinstance(popup, SuperEventPopup))


def _newest_notice_in_front(map_screen, first_new):
    """Messages come newest first; the newest notice goes last, in front."""
    map_screen.war_notices[first_new:] = map_screen.war_notices[first_new:][::-1]


def expire_notices(map_screen):
    """Drop war notices whose time is up."""
    notices = map_screen.war_notices
    if notices:
        now, hours = _game_hour(map_screen), _notice_hours(map_screen)
        remaining = [notice for notice in notices if now - notice.start_hour < hours]
        if len(remaining) < len(notices):
            map_screen.war_notices = remaining
            sound_effects.play_ui_sound("select_sub_category")


def notice_at(map_screen, position):
    """The front-most war notice under a screen position."""
    if not map_message_popups_visible(map_screen):
        return None
    return next((notice for notice in reversed(map_screen.war_notices)
                 if notice.rect.collidepoint(position)), None)


def _after_decision(map_screen, message, *, land):
    map_screen.show_feedback(message)
    map_screen.refresh_diplomacy_maps(land=land)


def ask_decisions(map_screen):
    """Ask the player about the first request waiting on them.

    The dialog is modal, so the clock stands still until it is answered; the
    next one is asked on a later frame.
    """
    player = map_screen.session.human_country
    record = map_screen.world.nation_data.get(player) if player else None
    if not record:
        return
    nation_data = map_screen.world.nation_data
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
    # The release of a right click that removed a notice is the notice's too,
    # so Orders does not take it as a move order.
    if (event.type == pygame.MOUSEBUTTONUP and event.button == 3
            and getattr(map_screen, "_notice_right_click", False)):
        map_screen._notice_right_click = False
        return True
    drag = getattr(map_screen, "_notice_drag", None)
    if drag is not None:
        notice, offset = drag
        if event.type == pygame.MOUSEMOTION:
            if notice in map_screen.war_notices:
                notice.rect.topleft = (event.pos[0] - offset[0], event.pos[1] - offset[1])
                notice.rect.clamp_ip(pygame.Rect(0, 0, c.SCREEN_WIDTH, c.SCREEN_HEIGHT))
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            map_screen._notice_drag = None
            return True
    if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        notice = notice_at(map_screen, event.pos)
        if notice is not None:
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                sound_effects.play_ui_sound("select_sub_category")
                map_screen.war_notices.remove(notice)
                map_screen._notice_right_click = True
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                # The grabbed notice comes to the front.
                map_screen.war_notices.remove(notice)
                map_screen.war_notices.append(notice)
                map_screen._notice_drag = (notice, (event.pos[0] - notice.rect.x, event.pos[1] - notice.rect.y))
            return True
    popups = map_screen.diplomatic_popups
    # A left drag anywhere on a superevent but its button moves it.
    superevent_drag = getattr(map_screen, "_superevent_drag", None)
    if superevent_drag is not None:
        popup, offset = superevent_drag
        if event.type == pygame.MOUSEMOTION:
            if popup in popups:
                popup.move_to((event.pos[0] - offset[0], event.pos[1] - offset[1]))
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            map_screen._superevent_drag = None
            return True
    if not popups or not map_message_popups_visible(map_screen):
        return False
    top = popups[-1]
    if (event.type == pygame.KEYDOWN and event.key in ENTER_KEYS
            and not (screen or map_screen).text_input_active):
        _close_top(map_screen)
        return True
    if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP) and top.rect.collidepoint(event.pos):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if top.ok_rect.collidepoint(event.pos):
                _close_top(map_screen)
            elif isinstance(top, SuperEventPopup):
                map_screen._superevent_drag = (top, (event.pos[0] - top.rect.x, event.pos[1] - top.rect.y))
        return True
    return False


def _close_top(map_screen):
    sound_effects.play_ui_sound("select_sub_category")
    map_screen.diplomatic_popups.pop()
    # The last superevent closed starts the clock again if one stopped it.
    if map_screen._superevent_paused_clock and not superevent_open(map_screen):
        map_screen._superevent_paused_clock = False
        map_screen.session.clock_paused = False


def draw(map_screen, surface):
    """War notices, then only the top popup: the rest are hidden exactly beneath it."""
    if not map_message_popups_visible(map_screen):
        return
    new_event = new_superevent = False
    if map_screen.war_notices:
        now, hours = _game_hour(map_screen), _notice_hours(map_screen)
        for notice in map_screen.war_notices:
            notice.draw(surface, (now - notice.start_hour) / hours)
            new_event = new_event or not notice.has_appeared
            notice.has_appeared = True
    if map_screen.diplomatic_popups:
        popup = map_screen.diplomatic_popups[-1]
        popup.draw(surface)
        if not popup.has_appeared:
            new_superevent = isinstance(popup, SuperEventPopup)
            new_event = True
        popup.has_appeared = True
    if new_superevent:
        sound_effects.play_ui_sound("tank_explosion")
    elif new_event:
        sound_effects.play_ui_sound("send_message")


def clear_popups(map_screen):
    map_screen.diplomatic_popups = []
    map_screen._superevent_paused_clock = False
    map_screen.war_notices = []
    map_screen._notice_drag = None
    map_screen._superevent_drag = None
