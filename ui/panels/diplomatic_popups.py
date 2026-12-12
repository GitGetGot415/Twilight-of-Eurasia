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

# War and annexation notices all appear at the same spot in the bottom-right
# corner above the map-mode box, each newer one in front. Their bar fills over
# the war_notice_days rule, then they go. A left drag moves one (and brings it
# to the front); a right click removes one. Those about the player's own
# country (its wars, and annexations it takes part in) are popups instead.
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
                 actions.ANNEXED: "Country annexed"}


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

    def __init__(self, kind, sender, about, nation_data, start_hour):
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
        else:
            parts = [(name(sender), NOTICE_NAME_COLOR), (" has ", c.HUD_TEXT_COLOR),
                     ("declared war", NOTICE_WAR_COLOR), (" on ", c.HUD_TEXT_COLOR),
                     (name(about), NOTICE_NAME_COLOR), ("!", c.HUD_TEXT_COLOR)]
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
        self.flags = [flag_icons.flag_surface(nation, nation_data, NOTICE_FLAG_SIZE) for nation in (sender, about)]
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
    """Whether a war or annexation notice is about the player's country: it joined
    an ally's war, took part in the annexation (only the loser and the victors
    hear of one), or is on a side of the declared war, itself or by faction."""
    player = map_screen.session.human_country
    if not player:
        return False
    if message.get("type") != actions.WAR_DECLARED:
        return True
    return any(nation == player or queries.are_in_same_faction(player, nation, nation_data)
               for nation in (message.get("sender"), about) if nation)


def _add_message(map_screen, message, about, nation_data):
    """A war declaration or annexation becomes a corner notice, unless it is about
    the player's country; it and any other message become a popup."""
    kind = message.get("type")
    if kind in NOTICE_TITLES and not _concerns_player(map_screen, message, about, nation_data):
        notice = WarNotice(kind, message.get("sender", ""), about, nation_data, _game_hour(map_screen))
        tray = map_screen.map_mode_rect
        notice.rect.bottomright = (tray.right, tray.top - NOTICE_GAP)
        map_screen.war_notices.append(notice)
    else:
        map_screen.diplomatic_popups.append(DiplomaticPopup(
            message.get("sender", ""), about, message.get("content", ""), nation_data,
            title=NOTICE_TITLES.get(kind)))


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
    sound_effects.play_ui_sound("select_sub_category")
    map_screen.diplomatic_popups.pop()


def draw(map_screen, surface):
    """War notices, then only the top popup: the rest are hidden exactly beneath it."""
    if not map_message_popups_visible(map_screen):
        return
    new_event = False
    if map_screen.war_notices:
        now, hours = _game_hour(map_screen), _notice_hours(map_screen)
        for notice in map_screen.war_notices:
            notice.draw(surface, (now - notice.start_hour) / hours)
            new_event = new_event or not notice.has_appeared
            notice.has_appeared = True
    if map_screen.diplomatic_popups:
        popup = map_screen.diplomatic_popups[-1]
        popup.draw(surface)
        new_event = new_event or not popup.has_appeared
        popup.has_appeared = True
    if new_event:
        sound_effects.play_ui_sound("send_message")


def clear_popups(map_screen):
    map_screen.diplomatic_popups = []
    map_screen.war_notices = []
    map_screen._notice_drag = None
