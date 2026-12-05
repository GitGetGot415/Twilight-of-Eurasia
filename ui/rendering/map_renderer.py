import os

import pygame
from ui.rendering import cities, country_names, factory_map, front_lines, hover_renderer, overlay_renderer, province_borders, province_select
from ui.panels import dock, sidebar_info, turn_progress
from data import queries
import data.constants as c
from ui.widgets import flag_icons
from ui.widgets.text_utils import fit_text
from ui.rendering.font_manager import fonts
from ui.information import tooltip, ui_info_popup
from ui.bars import flag_renderer, resource_hud, top_bar_text, ui_bars
from screens.menus import menu


# The base and fog surfaces are immutable between explicit map-layer refreshes.
# Panning/zooming changes the source rectangle and destination size, but an idle
# planning screen otherwise asked pygame to rescale the same large surfaces on
# every frame.  Keep a small working set for the settled camera positions; the
# key deliberately includes every camera-derived input to a transform.
_VIEWPORT_SCALE_CACHE_LIMIT = 16
MAP_CHECKERBOARD_SCALE = 0.5

# The selection screen's country panel, in the top-right corner.
SELECTION_FLAG_SIZE = (96, 64)
SELECTION_PORTRAIT_SIZE = 96
SELECTION_PAD = 10
SELECTION_PANEL_RGBA = (30, 30, 30, 215)


def _scaled_map_region(map_screen, source, source_rect, destination_size):
    """Return a cached scale of one immutable map/fog source rectangle."""
    cache = map_screen._viewport_scale_cache
    if cache is None:
        cache = {}
        map_screen._viewport_scale_cache = cache

    rect_key = (source_rect.x, source_rect.y, source_rect.width, source_rect.height)
    key = (id(source), rect_key, tuple(destination_size))
    cached = cache.get(key)
    if cached is not None:
        return cached

    scaled = pygame.transform.scale(source.subsurface(source_rect), destination_size)
    if len(cache) >= _VIEWPORT_SCALE_CACHE_LIMIT:
        # Camera movement produces a stream of one-use rectangles.  Dropping
        # the tiny cache wholesale is predictable and bounds retained VRAM.
        cache.clear()
    cache[key] = scaled
    return scaled


def clear_viewport_scale_cache(map_screen):
    """Invalidate derived map pixels after an explicit visual-layer change."""
    cache = map_screen._viewport_scale_cache
    if cache is not None:
        cache.clear()


def draw_map_background(map_screen, surface, ocean_color):
    """Anchor the sky and its water reflection to the camera's map horizon."""
    surface.fill(ocean_color)
    camera = map_screen.camera
    checkerboard_scale = camera.zoom * MAP_CHECKERBOARD_SCALE
    horizon = map_screen.top_ui_height - camera.pos.y * camera.zoom * camera.tilt_factor
    camera_x = camera.pos.x
    if map_screen.world.loop_map and map_screen.world.map_w:
        camera_x %= map_screen.world.map_w
    origin = (-camera_x * camera.zoom, horizon)
    tile = ui_bars.get_checkerboard_tile(menu.MENU_CHECKERBOARD_COLOR)
    old_clip = surface.get_clip()
    viewport = pygame.Rect(0, map_screen.top_ui_height, surface.get_width(),
                           max(0, surface.get_height() - map_screen.total_ui_h))
    try:
        sky_rect = pygame.Rect(0, viewport.top, viewport.width, max(0, horizon - viewport.top))
        surface.set_clip(old_clip.clip(viewport).clip(sky_rect))
        if surface.get_clip().height:
            sky_height = max(1, surface.get_height(), horizon - viewport.top)
            background_height = max(1, round(sky_height / menu.MENU_WATERLINE_RATIO))
            sky = menu._menu_background((surface.get_width(), background_height), *menu._menu_gradient_colors())
            surface.blit(sky, (0, horizon - round(background_height * menu.MENU_WATERLINE_RATIO)))
            if menu.MENU_CHECKERBOARD_OPACITY > 0:
                overlay = menu._menu_checkerboard_overlay(tile, menu.MENU_CHECKERBOARD_OPACITY)
                map_screen.draw_checkerboard_background(
                    surface, menu.MENU_CHECKERBOARD_COLOR, tile=overlay, origin=origin,
                    scroll_x_scale=camera.zoom, scroll_y_scale=camera.zoom,
                    tile_scale=(checkerboard_scale, checkerboard_scale))

        water_top = max(viewport.top, horizon)
        water_rect = pygame.Rect(0, water_top, viewport.width, max(0, viewport.bottom - water_top))
        surface.set_clip(old_clip.clip(viewport).clip(water_rect))
        if c.CHECKERBOARD_WATER and surface.get_clip().height:
            water_base = ui_bars.get_checkerboard_tile(ocean_color)
            reflected = menu._menu_checkerboard_overlay(water_base, 255, True)
            water_height = max(1.0, reflected.get_height() * checkerboard_scale * camera.tilt_factor)
            reflection_scale = water_height / max(1.0, tile.get_height() * checkerboard_scale)
            map_screen.draw_checkerboard_background(
                surface, ocean_color, tile=reflected, origin=origin,
                reflection_y=horizon, reflection_scale=reflection_scale,
                scroll_x_scale=camera.zoom, scroll_y_scale=camera.zoom,
                tile_scale=(checkerboard_scale, checkerboard_scale * camera.tilt_factor))
    finally:
        surface.set_clip(old_clip)


def _draw_map_region(map_screen, surface, source, size, position, layers, highlights, show_province_borders=False):
    for index, layer in enumerate(layers):
        if layer is not None:
            surface.blit(_scaled_map_region(map_screen, layer, source, size), position)
        if index == 0 and show_province_borders:
            borders = province_borders.for_region(map_screen, source, size)
            if borders is not None:
                surface.blit(borders, position)
    for texture, bounds in highlights:
        visible = source.clip(bounds)
        if visible:
            scale_x, scale_y = size[0] / source.width, size[1] / source.height
            target = pygame.Rect(
                int((visible.x - source.x) * scale_x), int((visible.y - source.y) * scale_y),
                int(visible.width * scale_x), int(visible.height * scale_y))
            if target:
                cropped = texture.subsurface(visible.move(-bounds.x, -bounds.y))
                surface.blit(pygame.transform.scale(cropped, target.size), target.move(position))


def draw_map_screen(map_screen, surface):
    # --- LAYER 1: THE BASE MAP ---
    current_base = map_screen.active_map
    factory = hovered_factory_province = highlight = outlines = None
    if map_screen.secondary_mode == "ECONOMY" and not map_screen.session.is_saving:
        panel_left = map_screen.economy_map_left
        left = panel_left or (dock.RECT.right if dock.is_open(map_screen) and dock.tab(map_screen) == "COUNTRY"
                              else 0)
        top = max(map_screen.top_ui_height, map_screen.economy_map_top)
        bottom = surface.get_height() - map_screen.total_ui_h + map_screen.top_ui_height
        factory_viewport = pygame.Rect(left, top, surface.get_width() - left, bottom - top)
        factory = factory_map.for_map(map_screen)
        if factory.update_outlines(map_screen):
            clear_viewport_scale_cache(map_screen)
        outlines = factory.outlines
        pointer = pygame.mouse.get_pos()
        if (pygame.mouse.get_focused() and factory_viewport.collidepoint(pointer)
                and (panel_left or map_screen.touch_map_at(pointer) is map_screen)):
            hovered_factory_province = factory.site_at(map_screen, pointer, left)
            highlight = factory.highlight(hovered_factory_province)
    map_layers = current_base, outlines, map_screen.fog_map
    province_fill = None if map_screen.session.selection_mode else province_select.province_fill(
        map_screen, dock.selection_province(map_screen))
    highlights = tuple(item for item in (province_fill, highlight) if item is not None)

    vw = surface.get_width() / map_screen.camera.zoom
    vh = (surface.get_height() - map_screen.total_ui_h) / (map_screen.camera.zoom * map_screen.camera.tilt_factor)
    
    x1_world = map_screen.camera.pos.x
    y1_world = map_screen.camera.pos.y

    # A looping map is continuous horizontally. Camera input normally keeps
    # this in range, but direct screen handoffs can draw before that update;
    # render the equivalent wrapped position instead of asking subsurface()
    # for pixels outside the source map.
    if map_screen.world.loop_map and map_screen.world.map_w:
        x1_world %= map_screen.world.map_w
    
    # --- NEW: Extract negative Y for screen offset and skybox ---
    render_y_offset = 0
    if y1_world < 0:
        render_y_offset = -y1_world * map_screen.camera.zoom * map_screen.camera.tilt_factor
        vh += y1_world # Shrink the required source height since the top is sky
        y1_world = 0

    x1, y1 = int(x1_world), int(y1_world)
    
    if map_screen.world.loop_map:
        w1 = int(min(vw, map_screen.world.map_w - x1))
        h1 = int(min(vh, map_screen.world.map_h - y1))
        if w1 > 0 and h1 > 0:
            source_rect = pygame.Rect(x1, y1, w1, h1)
            scaled_w1 = int(w1*map_screen.camera.zoom)
            scaled_h1 = int(h1*map_screen.camera.zoom*map_screen.camera.tilt_factor)
            _draw_map_region(map_screen, surface, source_rect, (scaled_w1, scaled_h1),
                             (0, map_screen.top_ui_height + int(render_y_offset)), map_layers, highlights,
                             show_province_borders=factory is None)
                
        if w1 < vw and h1 > 0:
            # Clamp to map_w: on a very wide/ultrawide viewport (e.g. the
            # borderless-fullscreen fallback in main.toggle_fullscreen uses
            # the monitor's native resolution, which can be much wider than
            # the design resolution min_zoom was calibrated against), vw can
            # exceed 2x the map width. This code only draws one wrap-around
            # copy, so anything beyond a full extra map-width would ask
            # subsurface() for pixels past current_base's actual edge.
            wrap_w = min(int(vw - w1), map_screen.world.map_w)
            if wrap_w > 0:
                scaled_wrap_w = int(wrap_w*map_screen.camera.zoom)
                scaled_h1 = int(h1*map_screen.camera.zoom*map_screen.camera.tilt_factor)
                
                # Base Map
                wrap_rect = pygame.Rect(0, y1, wrap_w, h1)
                _draw_map_region(map_screen, surface, wrap_rect, (scaled_wrap_w, scaled_h1),
                                 (int(w1*map_screen.camera.zoom),
                                  map_screen.top_ui_height + int(render_y_offset)), map_layers, highlights,
                                 show_province_borders=factory is None)
    else:
        src_rect = pygame.Rect(x1, y1, int(vw), int(vh))
        clipped = src_rect.clip(current_base.get_rect())
        if clipped.width > 0 and clipped.height > 0:
            scaled_w = int(clipped.width*map_screen.camera.zoom)
            scaled_h = int(clipped.height*map_screen.camera.zoom*map_screen.camera.tilt_factor)
            # ``clipped`` may begin to the right of ``src_rect`` when a
            # bounded camera reaches its negative left limit.  Retain that
            # difference when drawing: map x=0 then appears beside the left
            # UI bar, while the newly exposed area keeps the ocean background.
            render_x_offset = int((clipped.x - x1_world) * map_screen.camera.zoom)
            render_position = (render_x_offset, map_screen.top_ui_height + int(render_y_offset))
            
            # Base Map
            _draw_map_region(map_screen, surface, clipped, (scaled_w, scaled_h),
                             render_position, map_layers, highlights,
                             show_province_borders=factory is None)

    # While a save runs on its thread, only its progress bar is drawn over the map,
    # so rendering does not compete with the save for the GIL.
    if map_screen.session.is_saving:
        turn_progress.draw_simple_refresh_bar(surface, map_screen.session.loading_status_text, map_screen.session.progress["save"].completed, map_screen.session.progress["save"].total)
        ui_bars.draw_ui_bars(map_screen, surface)
        if not map_screen.session.selection_mode:
            top_bar_text.draw_top_text(map_screen, surface)
        return

    # --- LAYER 1.5: SELECTED STATE AND HOVER OUTLINES ---
    if not map_screen.session.selection_mode:
        hovered = map_screen.hovered_province if factory is None and not map_screen.hide_tooltip else None
        province_select.draw_outlines(map_screen, surface, dock.selection_province(map_screen), hovered)

    # --- LAYER 2: STARTING COUNTRY HOVER ---
    if map_screen.session.selection_mode and factory is None and map_screen.hovered_province:
        hover_renderer.draw_hover_glow(map_screen, surface)

    # --- LAYER 2.5: CITIES (under units and buildings) ---
    if factory is None:
        cities.draw_cities(map_screen, surface)

    # --- LAYER 3: OVERLAYS (Units & Movement Arrows) ---
    # Keep the bubble records while the arrows are painted.  The bubbles are
    # blitted after this loop so an arrow ending at a fight cannot cover it.
    # Unit-icon drawing publishes hitboxes for map-level selection.  Rebuild
    # them every frame so zoom, tilt, fog, and stacked owner order stay exact.
    map_screen.unit_stack_hitboxes = []
    map_screen.unit_hover_hitboxes = []
    order_editor = getattr(map_screen, "army_order_editor", None)
    if order_editor and (map_screen.session.world_busy
                         or getattr(order_editor.workspace, "battle_screen", None) is not None):
        order_editor = None
    if order_editor and order_editor.kind in ("offensive", "area"):
        order_editor.draw_map(surface)
    if map_screen.secondary_mode == "UNITS":
        front_lines.draw(map_screen, surface, editor=order_editor)
    combat_records = overlay_renderer.draw_overlay_content(
        map_screen, surface, draw_combat=False)
    
    if map_screen.secondary_mode == "UNITS":
        # The overlay rebuilds this transient set every frame.  Lightweight
        # screen doubles used by isolated render tests may not have drawn that
        # layer, in which case no unit is compacted.
        compacted_units = map_screen.compact_army_unit_object_ids
        unit_index = overlay_renderer._unit_render_index(map_screen)
        for unit, province in unit_index.order_records:
            if id(unit) in compacted_units:
                continue
            order = unit.get("order")
            if not order:
                continue

            owner = unit.get("owner")

            # Only show the arrows for the CURRENT player taking their turn!
            is_current_player_unit = (owner == map_screen.session.player_country)

            # Bypass Fog of War for the player's own units.
            force_vis = is_current_player_unit

            if order.get("type") == "MOVE":
                path = order.get("path", [])
                if path:
                    speed = queries.unit_movement_speed(unit)

                    # If we are resolving global turns (viewing_ai_moves), hide future queued moves
                    # by truncating the path to only what happens this turn to prevent hotseat leaks
                    if map_screen.session.viewing_ai_moves:
                        path = path[:speed]
                        if not path:
                            continue

                    # Dynamically pull the color of the unit's owner (fallback to yellow)
                    owner_color = map_screen.nation_colors.get(
                        unit.get("owner", "Unclaimed"), (255, 255, 0))

                    overlay_renderer.draw_split_movement_path(surface, map_screen, province, path, speed, owner_color, force_visible=force_vis,
                                                              progress=queries.move_progress(unit))

    if map_screen.secondary_mode == "UNITS":
        overlay_renderer.draw_combat_bubbles(map_screen, surface, combat_records)

    # --- LAYER 3.5: COUNTRY NAMES ---
    if factory is None:
        country_names.draw_country_names(map_screen, surface)
    else:
        factory.draw_labels(map_screen, surface, factory_viewport, hovered_factory_province)
    
    # --- LAYER 3.8: STARTING COUNTRY MARKER ---
    if map_screen.session.selection_mode and map_screen.selected_province:
        province_select.draw_province_select(map_screen, surface)

    if order_editor and order_editor.kind == "front":
        order_editor.draw_map(surface)

    # --- LAYER 4: UI BARS & HUD ---
    ui_bars.draw_ui_bars(map_screen, surface)

    if not map_screen.session.selection_mode:
        flag_renderer.draw_flag(map_screen, surface)
        top_bar_text.draw_top_text(map_screen, surface)
        resource_hud.draw_top_resources(map_screen, surface)
        if dock.is_open(map_screen):
            _draw_dock(map_screen, surface)

    # --- LAYER 5: SELECTION MODE ---
    else:
        _draw_selection_hud(map_screen, surface)

    # --- LAYER 6: FEEDBACK & TOOLTIPS ---
    if not map_screen.hide_tooltip:
        if factory is not None:
            if hovered_factory_province is not None:
                lines = factory_map.tooltip_lines(map_screen, hovered_factory_province)
                rendered = [map_screen.small_font.render(line, True, c.UI_TEXT_BRIGHT) for line in lines]
                tooltip.draw_text_tooltip(surface, rendered, pygame.mouse.get_pos())
        elif (not dock.selection_province(map_screen) or (not map_screen.session.selection_mode
              and (map_screen.secondary_mode == "FORTS" or map_screen.base_layer == "RELATIONS"))):
            tooltip.draw_tooltip(map_screen, surface)


def _draw_dock(map_screen, surface):
    """The state panel, or the Country tab. Their buttons are map elements drawn after it."""
    from screens.game.country_summary import foreign_summary

    if dock.tab(map_screen) == "PROVINCE":
        map_screen.scroll_state("diplomatic").content_rect = None
        sidebar_info.draw_sidebar_info(map_screen, surface, sidebar_info.selected_sidebar(map_screen))
        return
    dock.draw_frame(surface)
    country = dock.country(map_screen)
    dock.draw_country_header(map_screen, surface, country)
    actions_rect = map_screen.scroll_state("country_actions").content_rect
    info_rect = dock.diplomatic_info_rect(ui_info_popup.relations_shown(map_screen), actions_rect)
    ui_info_popup.draw_diplomatic_info(map_screen, surface, country, info_rect,
                                      summary=foreign_summary(map_screen, country))


def _draw_selection_hud(map_screen, surface):
    """HoI4's start screen: date and scenario at the top, the chosen country at the right."""
    time_manager = map_screen.world.time_manager
    centre_x = surface.get_width() // 2
    date_font, scenario_font = fonts.get("normal"), fonts.get("small")
    date = date_font.render(f"{time_manager.get_time_string()}, {time_manager.get_date_string()}",
                            True, c.UI_TEXT_BRIGHT)
    scenario = scenario_font.render(os.path.basename(os.path.normpath(map_screen.load_path or "")).upper(),
                                    True, c.UI_TEXT_LIGHT)
    top = (map_screen.top_ui_height - date.get_height() - scenario.get_height()) // 2
    surface.blit(date, date.get_rect(midtop=(centre_x, top)))
    surface.blit(scenario, scenario.get_rect(midtop=(centre_x, top + date.get_height())))

    ui_bars.draw_translucent_panel(surface, map_screen.selection_start_box, SELECTION_PANEL_RGBA,
                                   border_color=c.UI_TEXT_LIGHT, border_width=1)
    country = map_screen.pending_selection
    if not country:
        hint = fonts.get("heading2").render("Select a Country", True, c.UI_TEXT_BRIGHT)
        rect = hint.get_rect(midbottom=(map_screen.selection_start_box.centerx,
                                        map_screen.selection_start_box.top - SELECTION_PAD))
        ui_bars.draw_translucent_panel(surface, rect.inflate(2 * SELECTION_PAD, SELECTION_PAD),
                                       SELECTION_PANEL_RGBA)
        surface.blit(hint, rect)
        return

    nation_data = map_screen.world.nation_data
    nation = nation_data.get(country, {})
    panel = map_screen.selection_country_rect
    ui_bars.draw_translucent_panel(surface, panel, SELECTION_PANEL_RGBA, border_color=c.UI_TEXT_LIGHT,
                                   border_width=1)
    x, y = panel.x + SELECTION_PAD, panel.y + SELECTION_PAD

    flag = flag_icons.flag_surface(country, nation_data, SELECTION_FLAG_SIZE)
    surface.blit(flag, (x, y))
    pygame.draw.rect(surface, c.UI_TEXT_LIGHT, (x, y, *SELECTION_FLAG_SIZE), 1)
    name_font = fonts.get("heading2")
    name_x = x + SELECTION_FLAG_SIZE[0] + SELECTION_PAD
    name = fit_text(queries.get_country_display_name(country, nation_data), name_font, panel.right - SELECTION_PAD - name_x)
    surface.blit(name_font.render(name, True, c.UI_TEXT_BRIGHT),
                 (name_x, y + (SELECTION_FLAG_SIZE[1] - name_font.get_height()) // 2))
    y += SELECTION_FLAG_SIZE[1] + SELECTION_PAD

    portrait = queries.decode_b64_to_surf(nation.get("portrait_data", "DEFAULT"), c.PORTRAIT_SIZE,
                                          is_portrait=True, country_name=country)
    portrait_rect = pygame.Rect(x, y, SELECTION_PORTRAIT_SIZE, SELECTION_PORTRAIT_SIZE)
    surface.blit(pygame.transform.scale(portrait, portrait_rect.size), portrait_rect)
    pygame.draw.rect(surface, (200, 200, 200), portrait_rect, 1)

    text_x = portrait_rect.right + SELECTION_PAD
    text_width = panel.right - SELECTION_PAD - text_x
    provinces = sum(1 for province in map_screen.world.map_data.values() if province.get("owner") == country)
    faction = queries.get_country_faction(country, nation_data)
    lines = (("Leader", nation.get("leader_name", "")),
             ("Title", nation.get("leader_title", "").strip()),
             ("Provinces", str(provinces)),
             ("Faction", faction or "None"))
    label_font, value_font = fonts.get("small"), fonts.get("normal")
    for label, value in lines:
        if not value:
            continue
        surface.blit(label_font.render(label, True, c.UI_TEXT_MUTED), (text_x, y))
        y += label_font.get_height()
        surface.blit(value_font.render(fit_text(value, value_font, text_width), True, c.UI_TEXT_LIGHT), (text_x, y))
        y += value_font.get_height() + 2
