import pygame
import data.constants as c
from data import queries
from ui.rendering import overlay_renderer

UNIT_PREVIEW_LIMIT = 5


def _province_tooltip_lines(map_screen, prov):
    # --- FOG OF WAR VISIBILITY CHECK ---
    show_details = (map_screen.secondary_mode == "ECONOMY"
                    or map_screen.base_layer != "RELATIONS" or not map_screen.selected_province)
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
        lines.append(f"State: {prov['state']}")

    if map_screen.base_layer == "CORES":
        cores = prov.get("cores", [])
        if cores:
            core_names = [map_screen.world.nation_data.get(core, {}).get("name", core) for core in cores]
            lines.append(f"Cores: {', '.join(core_names)}")

    # 2. Add contextual info based on secondary view mode
    if not show_details or map_screen.secondary_mode == "BLANK":
        # With a province selected, show only the Relations score and header.
        pass

    elif map_screen.secondary_mode == "UNITS":
        # Older standalone UI fixtures may not have a unit view filter.
        view_filter = map_screen.unit_view_filter
        units = prov.get("units", [])
        if view_filter != "ALL":
            # Reuse map membership cached at state/input changes. Do not
            # classify units again in the planning-frame draw path.
            units = overlay_renderer._unit_render_index(map_screen).view_units_by_province.get(
                id(prov), ())
        # Filtered up front: a lone hidden submarine must not even trip the
        # "something is here" partial-fog hint, or its position leaks through
        # the "?" blip despite being otherwise invisible.
        visible_units = queries.filter_visible_units(
            units, map_screen.session.player_country, prov, map_screen.world.nation_data)
        if not is_visible:
            # Unknown stacks have no visible category, as on the map.
            if (view_filter == "ALL"
                    and map_screen.partial_visible_provinces is not None
                    and prov["id"] in map_screen.partial_visible_provinces and visible_units):
                lines.append("- ? (Unknown Units)")
            else:
                lines.append("(Units hidden by Fog of War)")
        else:
            units = visible_units
            if not units:
                lines.append("No Units Present" if view_filter == "ALL" else "No Units in Selected Category")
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

    elif map_screen.secondary_mode == "RESOURCES":
        if not is_visible:
            lines.append("(Resources hidden by Fog of War)")
        else:
            resources = prov.get("resources", {})
            if isinstance(resources, dict) and resources:
                lines.append("--- Resources ---")
                for r_type, amount in resources.items():
                    if amount > 0:
                        lines.append(f"- {r_type}: {queries.format_number(amount)}")
            else:
                lines.append("No Natural Resources")

    elif map_screen.secondary_mode == "ECONOMY":
        if not is_visible:
            lines.append("Manpower: (Hidden by Fog of War)")
        else:
            lines.append(f"Manpower: +{queries.format_number(queries.get_province_manpower(prov))}/day")
            if not queries.has_core(owner_id, prov) and owner_id not in c.UNPLAYABLE_NATIONS and not is_water:
                lines.append(f"  *(Non-core: {c.NON_CORE_MANPOWER_SHARE:.0%} of the manpower)*")

        lines.append("--- Buildings ---")
        if not is_visible:
            lines.append("(Hidden by Fog of War)")
        else:
            buildings = prov.get("buildings", [])
            for name in dict.fromkeys(buildings):
                count = buildings.count(name)
                lines.append(f"- {name}" + (f" x{count}" if count > 1 else ""))
            projects = map_screen.world.nation_data.get(owner_id, {}).get("construction", [])
            for project in projects:
                if project["province"] == prov["id"]:
                    cost = queries.get_building_cost(project["building"], map_screen)
                    percent = int(100 * project["progress"] / cost) if cost else 100
                    lines.append(f"- {project['building']} (Under Construction, {percent}%)")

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
