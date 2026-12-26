import pygame

import data.constants as c
from ui import sound_effects
from ui.bars import ui_bars
from ui.navigation.screen import Screen, host_map_screen
from ui.rendering.font_manager import fonts
from ui.widgets import scrolling
from ui.widgets.ui_elements import Button, make_back_button


class TableColumn:
    """One column of a TableScreen, sorted by a click on its header.
    Columns next to each other with the same `group` get one label above them."""

    def __init__(self, key, label, width, align="center", group=None):
        self.key = key
        self.label = label
        self.width = width
        self.align = align
        self.group = group


class TableScreen(Screen):
    """Full-screen sortable data table. rows: [{column key: value}]."""
    ROW_HEIGHT = 30
    GROUP_LABEL_Y = 65
    HEADER_Y = 88
    ROW_TOP = 130
    #: Every row is filled, alternating between these two colors.
    ROW_COLORS = ((35, 38, 45), (46, 50, 59))

    def __init__(self, game_state, title, columns, rows):
        super().__init__()
        self.map_screen = host_map_screen(game_state)
        self.title = title
        self.columns = columns
        self.rows = rows
        self.sort_reverse = {}
        self.total_w = sum(col.width for col in columns)
        self.table_x = max(20, (c.SCREEN_WIDTH - self.total_w) // 2)
        self.refresh_ui()
        sound_effects.play_ui_sound("paper")

    def sort_by(self, key):
        reverse = self.sort_reverse.get(key, False)
        self.rows.sort(key=lambda row: row[key], reverse=reverse)
        self.sort_reverse[key] = not reverse

    def refresh_ui(self):
        self.elements = [make_back_button(self.exit_screen)]
        #: [label, x, width] of each group of columns.
        self.group_spans = []
        x = self.table_x
        for col in self.columns:
            self.elements.append(Button(x, self.HEADER_Y, (col.width, 28), "blue", col.label,
                                        lambda key=col.key: self.sort_by(key), font_preset="normal"))
            if col.group and self.group_spans and self.group_spans[-1][0] == col.group:
                self.group_spans[-1][2] += col.width
            elif col.group:
                self.group_spans.append([col.group, x, col.width])
            x += col.width

    def additional_events(self, event):
        self.handle_list_scroll(event, content=True)

    def draw(self, surface):
        self.draw_background(surface)
        ui_bars.draw_centered_title(surface, self.title, 25, "heading1")
        font = fonts.get("small")
        line_y = self.GROUP_LABEL_Y + 15
        for label, x, width in self.group_spans:
            text = font.render(label, True, c.COLOR_GOLD_HIGHLIGHT)
            surface.blit(text, text.get_rect(center=(x + width // 2, self.GROUP_LABEL_Y)))
            pygame.draw.line(surface, (80, 80, 90), (x, line_y), (x + width, line_y), 1)
        for el in self.elements:
            el.draw(surface)

        view_h = c.SCREEN_HEIGHT - self.ROW_TOP - 20
        clip_top = self.ROW_TOP - 10
        clip_rect = pygame.Rect(self.table_x, clip_top, self.total_w, c.SCREEN_HEIGHT - clip_top - 10)
        self.scroll.content_rect = clip_rect
        with scrolling.clip_scroll_region(surface, clip_rect):
            for i, y in self.layout_list_rows(len(self.rows), self.ROW_HEIGHT, self.ROW_TOP, view_h=view_h,
                                              cull_top=clip_top, cull_bottom=c.SCREEN_HEIGHT - 10):
                pygame.draw.rect(surface, self.ROW_COLORS[i % 2],
                                 (self.table_x, y, self.total_w, self.ROW_HEIGHT))
                x, mid_y = self.table_x, y + self.ROW_HEIGHT // 2
                for col in self.columns:
                    text = font.render(str(self.rows[i][col.key]), True, c.UI_TEXT_BRIGHT)
                    rect = text.get_rect(center=(x + col.width // 2, mid_y))
                    if col.align == "left":
                        rect.left = x + 6
                    surface.blit(text, rect)
                    x += col.width

        self.draw_list_scrollbar(surface, min(c.SCREEN_WIDTH - 25, self.table_x + self.total_w + 10),
                                 self.ROW_TOP, view_h)
