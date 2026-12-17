import pygame
import data.constants as c
from data import queries
from map_logic.diplomacy import actions
from ui.widgets import flag_icons
from ui.navigation.screen import DockedPanelScreen
from ui.widgets.ui_elements import Button, Slider
from ui.rendering.font_manager import fonts
from ui.widgets import scrolling
from ui.widgets.text_utils import render_wrapped_lines, wrap_text


class PuppetsScreen(DockedPanelScreen):
    """The subjects list on top, then the selected subject's details below it."""
    STATE = "PUPPETS"
    back_state = "POLITICS"
    PANEL_WIDTH = 520
    PANEL_TITLE = "Puppets"
    PADDING = DockedPanelScreen.PAD
    MASTER_LABEL_HEIGHT = 24
    LIST_ROWS = 3
    CONTROL_GAP = 8
    CONTROL_HEIGHT = 36
    ROW_HEIGHT = 48
    ROW_GAP = 6
    ROW_TEXT_PADDING = 24
    ROW_FLAG_SIZE = (30, 20)
    ROW_FLAG_GAP = 10
    SCROLLBAR_WIDTH = 12
    SCROLLBAR_GAP = 8
    NAME_HEIGHT = 56
    HEADER_FLAG_SIZE = (60, 40)
    HEADER_FLAG_GAP = 12
    RESOURCE_TOP = 104
    RESOURCE_ROW_HEIGHT = 48
    SLIDER_WIDTH = 280
    RESOURCE_TOTAL_GAP = 16

    def __init__(self, map_screen=None):
        super().__init__()
        self.player = None
        self._layout(self.MASTER_LABEL_HEIGHT, self.ROW_HEIGHT)
        self.resource_top = self.RESOURCE_TOP
        self.selected_subject = None
        self.scroll.value = 0
        self._projection = None
        self.resource_totals = []
        if map_screen is not None:
            self.start_puppets(map_screen)

    def _layout(self, master_height, row_height):
        """The list under the master label, its move buttons, then the details. A wrapped master
        label or subject name makes its part taller, and the parts under it move down."""
        p = self.panel_rect
        left = p.left + self.PADDING
        width = p.width - 2 * self.PADDING
        self.row_height = row_height
        self.list_rect = pygame.Rect(left, self.CONTENT_TOP + master_height, width, self.LIST_ROWS * row_height)
        self.scroll.content_rect = self.list_rect
        self.move_buttons_y = self.list_rect.bottom + self.CONTROL_GAP
        detail_top = self.move_buttons_y + self.CONTROL_HEIGHT + 2 * self.CONTROL_GAP
        self.detail_rect = pygame.Rect(left, detail_top, width, p.bottom - self.PADDING - detail_top)

    def on_enter(self, app, previous):
        self.start_puppets(app.states["MAP"])

    def start_puppets(self, map_screen):
        self.open_panel(map_screen)
        self.player = map_screen.session.player_country
        self.selected_subject = None
        self.scroll.value = 0
        self._projection = None
        self.refresh_ui()

    def subjects(self):
        return self.map_screen.world.nation_data.get(self.player, {}).get("puppets", [])

    def owns_subject(self, subject, integrated=False):
        data = self.map_screen.world.nation_data.get(subject, {})
        return (self.player == self.map_screen.session.player_country
                and subject in self.subjects() and data.get("master") == self.player
                and (not integrated or data.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED))

    def can_edit(self):
        return self.player == self.map_screen.session.player_country

    def can_edit_subject(self, subject, integrated=False):
        return self.can_edit() and self.owns_subject(subject, integrated)

    def select_subject(self, subject):
        if subject not in self.subjects() or subject == self.selected_subject:
            return
        self.selected_subject = subject
        self._projection = None
        self.refresh_ui()

    def refresh_ui(self):
        p = self.panel_rect
        close = self.make_close_button()
        title_width = fonts.get("heading2").size(self.PANEL_TITLE)[0]
        release = Button(p.left + self.PADDING + title_width + self.CONTROL_GAP, close.rect.top,
                         (136, close.rect.height), "blue", "Release Puppet",
                         lambda: self.go_to("PUPPET_RELEASE"), font_preset="normal")
        self.elements = [close, release]
        editable = self.player == self.map_screen.session.player_country
        self.master_label = None
        player_data = self.map_screen.world.nation_data.get(self.player, {})
        master = player_data.get("master", "")
        if master:
            name = queries.get_country_display_name(master, self.map_screen.world.nation_data)
            text = f"{player_data.get('puppet_type', c.PUPPET_TYPE_AUTONOMOUS)} subject of: {name}"
            self.master_label = render_wrapped_lines(text, fonts.get("normal"), p.width - 2 * self.PADDING,
                                                     c.UI_TEXT_MUTED)

        subjects = self.subjects()
        font = fonts.get("normal")
        row_width = p.width - 2 * self.PADDING - self.SCROLLBAR_WIDTH - self.SCROLLBAR_GAP
        text_width = row_width - self.ROW_TEXT_PADDING - self.ROW_FLAG_SIZE[0] - self.ROW_FLAG_GAP
        names = {subject: wrap_text(queries.get_country_display_name(subject, self.map_screen.world.nation_data),
                                    font, text_width) for subject in subjects}
        # A row holds its wrapped name and the subject's type under it.
        row_height = max([self.ROW_HEIGHT] + [(len(lines) + 1) * font.get_height() + self.ROW_GAP + 6
                                              for lines in names.values()])
        master_height = (max(self.MASTER_LABEL_HEIGHT, self.master_label.get_height() + 4) if self.master_label
                         else self.MASTER_LABEL_HEIGHT)
        self._layout(master_height, row_height)
        if self.selected_subject not in subjects:
            self.selected_subject = subjects[0] if subjects else None
            self._projection = None
        self.scroll.limit = min(0, self.list_rect.height - len(subjects) * self.row_height)
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        guard = self.content_hover_guard()
        for index, subject in enumerate(subjects):
            y = self.list_rect.top + index * self.row_height + self.scroll.value
            if y + self.row_height <= self.list_rect.top or y >= self.list_rect.bottom:
                continue
            data = self.map_screen.world.nation_data.get(subject, {})
            label = "\n".join(names[subject] + [data.get("puppet_type", c.PUPPET_TYPE_AUTONOMOUS)])
            button = Button(self.list_rect.left, y, (row_width, self.row_height - self.ROW_GAP),
                            "blue", label, lambda nation=subject: self.select_subject(nation), font_preset="normal",
                            image=flag_icons.flag_surface(subject, self.map_screen.world.nation_data, self.ROW_FLAG_SIZE),
                            sound_kind="select_category")
            button.text_align = "left"
            button.is_selected = subject == self.selected_subject
            button.is_scrollable = True
            button.click_guard = guard
            self.elements.append(button)

        width = (self.list_rect.width - self.CONTROL_GAP) // 2
        for column, (label, direction) in enumerate((("Move Up", -1), ("Move Down", 1))):
            button = Button(self.list_rect.left + column * (width + self.CONTROL_GAP),
                            self.move_buttons_y, (width, self.CONTROL_HEIGHT),
                            "blue", label, lambda step=direction: self.move_selected(step), font_preset="normal")
            index = subjects.index(self.selected_subject) if self.selected_subject else -1
            button.apply_state(enabled=editable and self.owns_subject(self.selected_subject)
                               and 0 <= index + direction < len(subjects), color="blue")
            self.elements.append(button)
        self.scroll.track, self.scroll.handle = scrolling.get_standard_scrollbar_rects(
            self.scroll.value, self.scroll.limit, self.list_rect.right - self.SCROLLBAR_WIDTH,
            self.list_rect.top, self.list_rect.height, self.SCROLLBAR_WIDTH)
        self._prepare_details(editable)

    def _prepare_details(self, editable):
        detail = self.detail_rect
        self.detail_surface = pygame.Surface(detail.size, pygame.SRCALPHA)
        self.resource_totals = []
        subject = self.selected_subject
        font = fonts.get("normal")
        if subject is None:
            text = font.render("You currently control no subjects.", True, c.UI_TEXT_MUTED)
            self.detail_surface.blit(text, (0, 0))
            return

        data = self.map_screen.world.nation_data[subject]
        integrated = data.get("puppet_type") == c.PUPPET_TYPE_INTEGRATED
        name = queries.get_country_display_name(subject, self.map_screen.world.nation_data)
        heading = fonts.get("heading2")
        flag = flag_icons.flag_surface(subject, self.map_screen.world.nation_data, self.HEADER_FLAG_SIZE)
        self.detail_surface.blit(flag, (0, (self.NAME_HEIGHT - flag.get_height()) // 2))
        name_x = self.HEADER_FLAG_SIZE[0] + self.HEADER_FLAG_GAP
        lines = wrap_text(name, heading, detail.width - name_x, break_long_words=True)
        line_height = self.NAME_HEIGHT // 2
        for index, line in enumerate(lines):
            self.detail_surface.blit(heading.render(line, True, c.UI_TEXT_BRIGHT), (name_x, index * line_height))
        # A name of more than two lines pushes the rest down.
        name_height = max(self.NAME_HEIGHT, len(lines) * line_height)
        self.resource_top = self.RESOURCE_TOP + name_height - self.NAME_HEIGHT

        subject_count = len(data.get("puppets", []))
        info = f"{data.get('puppet_type', c.PUPPET_TYPE_AUTONOMOUS)} | Subjects: {subject_count}"
        self.detail_surface.blit(font.render(info, True, c.COLOR_GOLD_HIGHLIGHT if integrated else c.UI_TEXT_LIGHT),
                                 (0, name_height))

        can_edit_integrated = editable and self.owns_subject(subject, integrated=True)
        annex = Button(detail.right - 104, detail.top + name_height - self.CONTROL_GAP,
                       (104, self.CONTROL_HEIGHT), "red", "Annex", lambda: self.annex_subject(subject),
                       font_preset="normal")
        annex.apply_state(enabled=can_edit_integrated and not actions.take_reason(
            self.map_screen, self.player, subject, "ANNEX_PUPPET"), color="red")
        self.elements.append(annex)

        siphon = queries.get_siphon_rates(data) if integrated else {}
        for index, resource in enumerate(c.ECON_RESOURCE_KEYS):
            slider = Slider(detail.left, detail.top + self.resource_top + index * self.RESOURCE_ROW_HEIGHT,
                            self.SLIDER_WIDTH, resource.title(), min(siphon.get(resource, 0.0), c.MAX_PUPPET_SIPHON),
                            lambda value, nation=subject, key=resource: self.set_siphon(nation, key, value),
                            visual_max=c.MAX_PUPPET_SIPHON, allowed_max=c.MAX_PUPPET_SIPHON)
            slider.disabled = not can_edit_integrated
            self.elements.append(slider)
        if integrated:
            self._prepare_resource_totals()

    def annex_subject(self, subject):
        game_map = self.map_screen
        if self.live_content_busy or game_map.session.is_saving or not self.can_edit_subject(subject, integrated=True):
            return
        done, message = actions.take(game_map, self.player, subject, "ANNEX_PUPPET")
        game_map.show_feedback(message)
        if done:
            game_map.refresh_diplomacy_maps(land=True)
            self.scroll.value = 0
        self.refresh_live_contents()

    def _prepare_resource_totals(self):
        # Selection, slider input, and live economy changes invalidate this cache.
        if self._projection is None:
            self._projection = queries.get_economy_projections(
                self.selected_subject, self.map_screen.world.map_data, self.map_screen.world.nation_data, context=self.map_screen)
        breakdown = self._projection
        font = fonts.get("normal")
        width = self.detail_rect.width - self.SLIDER_WIDTH - self.RESOURCE_TOTAL_GAP
        self.resource_totals = [render_wrapped_lines(
            f"Taking: {queries.format_number(abs(breakdown.get(resource, {}).get('siphon', 0)))}", font, width,
            c.UI_TEXT_LIGHT) for resource in c.ECON_RESOURCE_KEYS]

    def set_siphon(self, puppet, res, slider_val):
        if (not self.can_edit_subject(puppet, integrated=True)
                or res not in c.ECON_RESOURCE_KEYS or not 0 <= slider_val <= c.MAX_PUPPET_SIPHON):
            return
        queries.get_siphon_rates(self.map_screen.world.nation_data[puppet])[res] = slider_val
        self._projection = None
        self._prepare_resource_totals()

    def move_selected(self, direction):
        subjects = self.subjects()
        if self.selected_subject in subjects:
            self.move_puppet(subjects.index(self.selected_subject), direction)

    def move_puppet(self, index, direction):
        if not self.can_edit():
            return
        puppets = self.subjects()
        new_index = index + direction
        if (0 <= index < len(puppets) and 0 <= new_index < len(puppets)
                and self.owns_subject(puppets[index])):
            puppets[index], puppets[new_index] = puppets[new_index], puppets[index]
            row_top = new_index * self.row_height
            self.scroll.value = min(-row_top, max(self.scroll.value,
                self.list_rect.height - row_top - self.row_height))
        self.refresh_ui()

    def additional_events(self, event):
        if event.type == pygame.MOUSEWHEEL and not self.list_rect.collidepoint(pygame.mouse.get_pos()):
            return
        self.handle_list_scroll(event, content=True)

    def refresh_live_contents(self):
        self._projection = None
        self.refresh_ui()

    def additional_draw(self, surface):
        if self.master_label:
            surface.blit(self.master_label, (self.list_rect.left, self.CONTENT_TOP))
        surface.blit(self.detail_surface, self.detail_rect)
        for index, label in enumerate(self.resource_totals):
            surface.blit(label, (self.detail_rect.left + self.SLIDER_WIDTH + self.RESOURCE_TOTAL_GAP,
                                 self.detail_rect.top + self.resource_top + index * self.RESOURCE_ROW_HEIGHT))
        self.draw_list_scrollbar(surface, self.list_rect.right - self.SCROLLBAR_WIDTH,
                                 self.list_rect.top, self.list_rect.height, self.SCROLLBAR_WIDTH)
