from collections import Counter

import pygame
import data.constants as c
from data import queries
from ui.panels import dock
from ui.rendering import overlay_renderer
from ui.widgets.text_utils import wrap_text

UNIT_PREVIEW_LIMIT = 5


def _province_tooltip_lines(map_screen, prov):
    # --- FOG OF WAR VISIBILITY CHECK ---
    show_details = map_screen.base_layer != "RELATIONS" or not dock.selection_province(map_screen)
    is_visible = show_details and queries.is_province_visible(map_screen, prov["id"])

    owner_id = prov.get('owner', 'Unclaimed')
    owner_display = map_screen.world.nation_data.get(owner_id, {}).get("name", owner_id)

    # Coastal Sea and Inland Sea display
    terrain = prov.get('terrain', 'Unknown')
    is_water = queries.is_water_province(prov)
    if is_water:
        owner_display = terrain.replace('_', ' ').title()

    # 1. Start with the basic header info based on the primary map mode
    if map_screen.base_layer == "TERRAIN":
        terrain_display = terrain.replace('_', ' ').title()
        lines = [f"ID: {prov['id']} | {terrain_display}"]
    elif map_screen.base_layer == "RELATIONS":
        lines = [f"ID: {prov['id']} | {owner_display}"]
        viewpoint = map_screen._relations_viewpoint
        score = map_screen._relations_scores.get(owner_id)
        if (score is not None and not is_water and viewpoint != owner_id
                and viewpoint in map_screen.world.nation_data and viewpoint not in c.UNPLAYABLE_NATIONS):
            name = queries.get_country_display_name(viewpoint, map_screen.world.nation_data)
            signed_score = f"{score:+d}" if score else "0"
            lines.append(f"{name}'s opinion: {signed_score}")
    else:
        lines = [f"ID: {prov['id']} | {owner_display}"]

    if map_screen.base_layer == "STATES" and prov.get("state"):
        city = queries.get_state_city(map_screen, prov["state"])
        points = f" ({queries.get_victory_points(city)} VP)" if city is not None else ""
        lines.append(f"State: {prov['state']}{points}")
    elif points := queries.get_victory_points(prov):
        lines.append(f"City: {prov['state']} ({points} VP)")

    if map_screen.base_layer == "CORES":
        cores = prov.get("cores", [])
        if cores:
            core_names = [map_screen.world.nation_data.get(core, {}).get("name", core) for core in cores]
            lines.append(f"Cores: {', '.join(core_names)}")

    # 2. Add unit info unless Relations selection suppresses details.
    if not show_details:
        # With a selection open, show only the Relations score and header.
        pass

    else:
        units = overlay_renderer._unit_render_index(map_screen).view_units_by_province.get(id(prov), ())
        visible_units = queries.filter_visible_units(
            units, map_screen.session.player_country, prov, map_screen.world.nation_data)
        if not is_visible:
            lines.append("(Units hidden by Fog of War)")
        else:
            units = visible_units
            if not units:
                lines.append("No Units in Selected Category")
            else:
                lines.append("--- Units ---")
                # Limit the preview after applying visibility and category.
                for u in units[:UNIT_PREVIEW_LIMIT]:
                    u_name = u.get("type", "Unit")
                    level = u.get("level", 0)
                    # Single-level families omit their numeral in visible labels.
                    display_name = queries.get_unit_display_name(u_name, context=map_screen)

                    if level > 0:
                        # refactor: Use 'Type' for Infantry, 'Lvl' for others
                        base_name = queries.get_base_unit_name(u_name, context=map_screen)
                        label = "Type" if base_name == "Infantry" else "Lvl"
                        lines.append(f"- {display_name} ({label} {level})")
                    else:
                        lines.append(f"- {display_name}")

                if len(units) > UNIT_PREVIEW_LIMIT:
                    lines.append(f"...and {len(units)-UNIT_PREVIEW_LIMIT} more")

    return lines


def draw_tooltip(map_screen, surface):
    if map_screen.hovered_province:
        lines = _province_tooltip_lines(map_screen, map_screen.hovered_province)
    elif (map_screen.base_layer == "RELATIONS" and not map_screen.session.selection_mode
          and not (map_screen.hovered_combat_bubble or map_screen.hovered_unit_stack)
          and (province := map_screen._relations_hovered_province)
          and (owner := province.get("owner")) == map_screen._relations_viewpoint):
        lines = [queries.get_country_display_name(owner, map_screen.world.nation_data)]
    else:
        return

    rendered_lines = [map_screen.small_font.render(line, True, (255, 255, 255)) for line in lines]
    draw_text_tooltip(surface, rendered_lines, pygame.mouse.get_pos())


def draw_unit_stack_tooltip(map_screen, surface, *, workspace=None):
    """Draw the composition of the stack rendered under the pointer."""
    session = map_screen.session
    if (session.selection_mode or session.world_busy or session.is_saving
            or map_screen.unit_selection_drag or not pygame.mouse.get_focused()):
        return False
    position = pygame.mouse.get_pos()
    if (workspace or map_screen).touch_map_at(position) is not map_screen:
        return False
    stack = overlay_renderer.unit_stack_at_screen_pos(map_screen, position)
    if not stack or overlay_renderer.combat_bubble_at_screen_pos(map_screen, position):
        return False

    counts = Counter(unit.get("type", "Unit") for unit in stack["units"])
    total = len(stack["units"])
    lines = ["1 unit" if total == 1 else f"{total} units"]
    library = queries.get_unit_library(map_screen)
    lines.extend(f"{count} × {queries.get_unit_display_name(kind, library, context=map_screen)}"
                 for kind, count in counts.most_common())
    font = map_screen.small_font
    wrapped = wrap_text("\n".join(lines), font, max(1, min(380, surface.get_width() - 20)))
    draw_text_tooltip(surface, [font.render(line, True, c.UI_TEXT_BRIGHT) for line in wrapped], position)
    return True


def render_segments(font, segments):
    """Render [(text, color), ...] horizontally onto one transparent Surface."""
    parts = [font.render(text, True, color) for text, color in segments if text]
    width = max(1, sum(part.get_width() for part in parts))
    height = max((part.get_height() for part in parts), default=font.get_height())
    line = pygame.Surface((width, height), pygame.SRCALPHA)
    x = 0
    for part in parts:
        line.blit(part, (x, 0))
        x += part.get_width()
    return line


def draw_text_tooltip(surface, rendered_lines, position):
    """Place an existing set of text surfaces beside the pointer."""
    if not rendered_lines:
        return
    mx, my = position
    width = max(ts.get_width() for ts in rendered_lines) + 20
    height = sum(ts.get_height() + 2 for ts in rendered_lines) + 14

    # Position logic (prevent going off screen)
    tx, ty = mx + 15, my - height
    if tx + width > surface.get_width():
        tx = mx - width - 5
    if ty < 0:
        ty = my + 20

    bg_rect = pygame.Rect(tx, ty, width, height).clamp(surface.get_rect())

    # Draw Background
    pygame.draw.rect(surface, (30, 30, 30, 230), bg_rect)
    pygame.draw.rect(surface, (200, 200, 200), bg_rect, 1) # Border

    # Draw Text
    curr_y = bg_rect.top + 8
    for ts in rendered_lines:
        surface.blit(ts, (bg_rect.left + 10, curr_y))
        curr_y += ts.get_height() + 2
