"""Queue releases and preview the exact provinces beside the subjects panel."""

import pygame

import data.constants as c
from data import queries
from map_logic.diplomacy import territory_releases as releases
from ui.camera import camera_handler
from ui.navigation.screen import DockedPanelScreen
from ui.rendering import province_select
from ui.rendering.font_manager import fonts
from ui.rendering.front_lines import draw_paths
from ui.widgets import flag_icons, scrolling
from ui.widgets.text_utils import render_wrapped_lines, wrap_text
from ui.widgets.ui_elements import Button


class PuppetReleaseScreen(DockedPanelScreen):
    STATE = "PUPPET_RELEASE"
    back_state = "PUPPETS"
    PANEL_WIDTH = 520
    PANEL_TITLE = "Release Puppet"
    GAP = 8
    CONTROL_HEIGHT = 36
    ACTION_WIDTH = 108
    SCROLLBAR_WIDTH = 12
    FLAG_SIZE = (30, 20)

    def on_enter(self, app, previous):
        self.open_panel(app.states["MAP"])
        self.country = self.map_screen.session.player_country
        self.status = c.PUPPET_TYPE_INTEGRATED
        self.keep_cores = False
        self.queue = {}
        self.selection = None
        self.highlighted_ids = ()
        self.preview_paths = ()
        self.scroll.cancel()
        self.scroll.value = 0
        self.refresh_live_contents()

    def refresh_live_contents(self):
        self.options = releases.ReleaseOptions(self.map_screen.world, self.country)
        self.refresh_ui()

    def refresh_ui(self):
        p = self.panel_rect
        left, right = p.left + self.PAD, p.right - self.PAD
        width = right - left
        control_y = self.CONTENT_TOP
        self.elements = [self.make_close_button()]
        status_width = (width - 2 * self.GAP) // 3
        for index, status in enumerate(releases.RELEASE_TYPES):
            button = Button(left + index * (status_width + self.GAP), control_y,
                            (status_width, self.CONTROL_HEIGHT), "blue", status,
                            lambda value=status: self.set_status(value), font_preset="normal")
            button.is_selected = self.status == status
            self.elements.append(button)

        control_y += self.CONTROL_HEIGHT + self.GAP
        keep = Button(left, control_y, (164, self.CONTROL_HEIGHT), "blue",
                      f"Keep Cores {'On' if self.keep_cores else 'Off'}", self.toggle_keep_cores, font_preset="normal")
        keep.is_selected = self.keep_cores
        self.elements.append(keep)

        self.queued_previews, reserved = self.options.plan(self.queue.values())
        self.previews = {
            target: self.options.preview(self.options.order(target, self.status, self.keep_cores), reserved)
            for target in self.options.claims if target not in self.queued_previews
        }
        self.previews.update(self.queued_previews)
        font = fonts.get("normal")
        top = keep.rect.bottom + self.GAP
        self.blocked_label = None
        if self.options.puppet_creation_error:
            self.blocked_label = render_wrapped_lines(self.options.puppet_creation_error, font,
                                                      width - keep.rect.width - self.GAP, c.UI_TEXT_MUTED)
            label_y = max(keep.rect.top, keep.rect.centery - self.blocked_label.get_height() // 2)
            self.blocked_pos = (keep.rect.right + self.GAP, label_y)
            top = max(top, label_y + self.blocked_label.get_height() + self.GAP)

        footer_y = p.bottom - self.PAD - self.CONTROL_HEIGHT
        self.scroll.content_rect = pygame.Rect(left, top, width, footer_y - self.GAP - top)
        self._layout_rows(font)

        apply = Button(right - self.ACTION_WIDTH, footer_y, (self.ACTION_WIDTH, self.CONTROL_HEIGHT),
                       "green", "Apply", self.apply_queue, font_preset="normal")
        apply.disabled = not self.queue or any(preview.error for preview in self.queued_previews.values())
        self.elements.append(apply)
        self.queue_label = font.render(f"{len(self.queue)} queued", True, c.UI_TEXT_LIGHT)
        self.queue_rect = self.queue_label.get_rect(midright=(apply.rect.left - self.GAP, apply.rect.centery))
        self.empty_label = font.render("No countries to release.", True, c.UI_TEXT_MUTED) if not self.previews else None
        self._update_preview()

    def _layout_rows(self, font):
        rect = self.scroll.content_rect
        name_width = rect.width - self.SCROLLBAR_WIDTH - self.ACTION_WIDTH - 2 * self.GAP
        text_width = name_width - self.FLAG_SIZE[0] - 24
        names = self.map_screen.world.nation_data
        rows = []
        for target in sorted(self.previews, key=lambda key: queries.get_country_display_name(key, names).casefold()):
            preview = self.previews[target]
            order = preview.order
            label = queries.get_country_display_name(target, names)
            count = len(preview.provinces)
            details = f"{order.action} · {count} {'province' if count == 1 else 'provinces'}"
            status = releases.INDEPENDENT if order.action == releases.RETURN_LAND else order.status
            details += f" · {status}"
            if target in self.queue and order.keep_cores:
                details += " · Keep Cores"
            error = "" if preview.error == self.options.puppet_creation_error else preview.error
            label = "\n".join(part for part in (label, details, error) if part)
            lines = wrap_text(label, font, text_width)
            height = max(self.CONTROL_HEIGHT, len(lines) * font.get_height() + 10)
            rows.append((target, preview, "\n".join(lines), height))

        self.scroll.limit = min(0, rect.height - sum(height + self.GAP for _, _, _, height in rows))
        self.scroll.value = max(self.scroll.limit, min(0, self.scroll.value))
        self.scroll.track, self.scroll.handle = scrolling.get_standard_scrollbar_rects(
            self.scroll.value, self.scroll.limit, rect.right - self.SCROLLBAR_WIDTH,
            rect.top, rect.height, self.SCROLLBAR_WIDTH)
        guard = self.content_hover_guard()
        y = rect.top + self.scroll.value
        for target, preview, label, height in rows:
            if y + height > rect.top and y < rect.bottom:
                queued = target in self.queue
                row = Button(rect.left, y, (name_width, height), "blue", label,
                             lambda country=target: self.select_country(country), font_preset="normal",
                             image=flag_icons.flag_surface(target, names, self.FLAG_SIZE), sound_kind="select_category")
                row.text_align = "left"
                row.is_selected = target == self.selection
                action = Button(row.rect.right + self.GAP, row.rect.centery - self.CONTROL_HEIGHT // 2,
                                (self.ACTION_WIDTH, self.CONTROL_HEIGHT), "red" if queued else "blue",
                                "Cancel" if queued else preview.order.action,
                                lambda country=target: self.toggle_order(country), font_preset="normal")
                action.disabled = bool(preview.error) and not queued
                for button in (row, action):
                    button.is_scrollable = True
                    button.click_guard = guard
                self.elements.extend((row, action))
            y += height + self.GAP

    def set_status(self, status):
        self.status = status
        self.refresh_ui()

    def toggle_keep_cores(self):
        self.keep_cores = not self.keep_cores
        self.refresh_ui()

    def select_country(self, country):
        self.selection = country
        self.refresh_ui()
        if self.highlighted_ids:
            province = self.map_screen.world.id_to_province[self.highlighted_ids[0]]
            camera_handler.center_camera_on_province(
                self.map_screen.camera, province["center"], c.SCREEN_WIDTH, c.SCREEN_HEIGHT,
                self.map_screen.total_ui_h, x_offset=self.PANEL_WIDTH // 2)

    def toggle_order(self, country):
        if country in self.queue:
            del self.queue[country]
        elif not self.previews[country].error:
            self.queue[country] = self.previews[country].order
        self.select_country(country)

    def _update_preview(self):
        preview = self.previews.get(self.selection)
        province_ids = preview.provinces if preview else ()
        if province_ids != self.highlighted_ids:
            self.highlighted_ids = province_ids
            self.preview_paths = province_select.province_group_outline(self.map_screen, province_ids)

    def apply_queue(self):
        session = self.map_screen.session
        if self.country != session.player_country or self.live_content_busy or session.is_saving:
            return
        reason = releases.apply_releases(self.map_screen, self.country, self.queue.values(),
                                         expected=self.queued_previews)
        if reason:
            self.map_screen.show_feedback(reason)
        else:
            count = len(self.queue)
            self.queue.clear()
            self.map_screen.refresh_diplomacy_maps(land=True)
            self.map_screen.show_feedback(f"Applied {count} {'release' if count == 1 else 'releases'}.")
        self.refresh_live_contents()

    def additional_events(self, event):
        if event.type != pygame.MOUSEWHEEL or self.scroll.content_rect.collidepoint(pygame.mouse.get_pos()):
            self.handle_list_scroll(event, content=True)

    def additional_draw(self, surface):
        if self.blocked_label:
            surface.blit(self.blocked_label, self.blocked_pos)
        rect = self.scroll.content_rect
        if self.empty_label:
            surface.blit(self.empty_label, rect.topleft)
        surface.blit(self.queue_label, self.queue_rect)
        self.draw_list_scrollbar(surface, rect.right - self.SCROLLBAR_WIDTH, rect.top, rect.height,
                                 self.SCROLLBAR_WIDTH)

    def draw_background(self, surface):
        super().draw_background(surface)
        if self.preview_paths and not self.map_screen.session.is_saving:
            top = max(self.HUD_RECT.bottom, self.map_screen.top_ui_height)
            old_clip = surface.get_clip()
            viewport = pygame.Rect(0, top, surface.get_width(),
                                   surface.get_height() - self.map_screen.total_ui_h + self.map_screen.top_ui_height - top)
            with scrolling.clip_scroll_region(surface, old_clip.clip(viewport)):
                draw_paths(self.map_screen, surface, self.preview_paths, province_select.SELECTED_COLOR, 3)
