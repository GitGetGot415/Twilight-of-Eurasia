from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import pygame
import data.constants as c
from data import queries
from ui.bars import ui_bars
from ui.panels import dock
from ui.widgets.ui_elements import draw_combat_stats
from ui.widgets import flag_icons
from ui.widgets.text_utils import wrap_text
from map_logic.actions import production_actions
from map_logic.system32 import combat_rules

TERRAINS_DIR = "assets/terrains"

# ==========================================
# LAYOUT
# ==========================================


# The state or tile details fill the dock above its queues.
info_rect = pygame.Rect(dock.RECT.x, dock.CONTENT_TOP, dock.WIDTH, dock.DETAILS_BOTTOM - dock.CONTENT_TOP)
ADMIN_BUTTON_SIZE = (155, 28)
ADMIN_BUTTON_GAP = 6


class _Blits(list):
    """Store prepared images and positions for the next frame."""

    def blit(self, source, position):
        self.append((source, position))


@dataclass
class _ProvinceSidebar:
    province: dict
    provinces: list
    header: list
    rows: list
    scroll_rect: pygame.Rect | None
    administration: dict


def unit_roster_row(profile, province, nation_data, is_combat):
    """Presentation numbers derived from the shared damage/defense rules."""
    damage = combat_rules.effective_damage_multiplier(profile, nation_data, province=province if is_combat else None)
    defense = combat_rules.defense_multiplier(profile, nation_data) if is_combat else 1
    return {
        "profile": profile,
        "attack": profile.get("attack", 0) * damage,
        "defense": profile.get("defense", 0) * defense,
        "speed": queries.unit_movement_speed(profile),
        "fort": queries.get_fort_defense_bonus(
            province, profile, nation_data, combat_active=is_combat),
    }


def prepare_unit_roster(map_screen, province):
    """Cache the battle for one province and its units' stats at a selection/state boundary."""
    nation_data = map_screen.world.nation_data
    units = queries.filter_visible_units(
        province.get("units", []), map_screen.session.player_country, province, nation_data)
    battle = (combat_rules.sea_battle(province, nation_data, units) if queries.is_water_province(province)
              else combat_rules.battle_at(map_screen, province))
    rows = {}
    # A land battle's attackers stand in the provinces next door.
    fighters = [unit for side in battle.sides for unit in side.front + side.reserve] if battle else []
    for unit in units + fighters:
        rows[id(unit)] = unit_roster_row(unit, province, nation_data, battle is not None)
    # Standalone UI fixtures may not have Map's presentation cache yet.
    cache = map_screen._unit_roster_cache
    if cache is None:
        cache = map_screen._unit_roster_cache = {}
    cache[province["id"]] = (battle, rows)
    return units


def draw_unit_roster(map_screen, surface, province, units, is_visible, x, y, width, *, show_location=False):
    """Draws the Combat Zone unit list for `province`, top-left
    anchored at (x, y) and wrapped to `width`. `units` should already be fog-of-war
    filtered (see queries.filter_visible_units); `is_visible` is the province's own
    fog-of-war state.

    prepare_unit_roster must run at the selection/state boundary. Returns the
    y-coordinate immediately below the last row drawn.
    """
    text_x = x + 10
    right_edge = x + width
    current_y = y

    # Who is actually fighting whom, read off the same rule the hour
    # resolves by. A nation can stand in a province under attack on military
    # access without being in the battle, and listing it as a side -- with its
    # units highlighted as the ones dealing damage -- would be untrue.
    battle, rows = map_screen._unit_roster_cache[province["id"]]
    if battle is None:
        return current_y
    label = f"Combat · {province['id']}" if show_location else "Combat Zone"
    header = map_screen.font.render(label, True, (255, 50, 50))
    surface.blit(header, (text_x, current_y))
    current_y += 25

    if not is_visible:
        if map_screen.partial_visible_provinces is not None and province["id"] in map_screen.partial_visible_provinces and units:
            txt = map_screen.small_font.render("- ? (Unknown Units)", True, c.UI_TEXT_MUTED)
            surface.blit(txt, (text_x + 5, current_y))
            current_y += 25
        else:
            txt = map_screen.small_font.render("(Hidden by Fog of War)", True, c.UI_TEXT_MUTED)
            surface.blit(txt, (text_x + 5, current_y))
            current_y += 25
    elif not units:
        txt = map_screen.small_font.render("(Empty)", True, c.UI_TEXT_MUTED)
        surface.blit(txt, (text_x + 5, current_y))
        current_y += 25
    else:
        def draw_side(side_id, side_units, front_ids=None, reserve_count=0):
            """One nation's rows on one side of the battle. `front_ids` are the
            ones in the front line.

            The rows are handed in rather than filtered out of the province,
            because a land battle's attackers stand next door.
            """
            nonlocal current_y

            side_display = queries.get_country_display_name(side_id, map_screen.world.nation_data)
            side_color = map_screen.nation_colors.get(side_id, (200, 200, 200))

            # Flag next to the side/category name -- individual unit rows below stay as-is
            name_x = flag_icons.draw_flag_centered(
                surface, side_id, map_screen.world.nation_data, text_x, current_y,
                map_screen.small_font.get_height())

            title = map_screen.small_font.render(f"{side_display}:", True, side_color)
            surface.blit(title, (name_x, current_y))

            # The split is the thing worth reading at a glance: a nation with
            # forty units and six in the front line is not fielding forty.
            if front_ids or reserve_count:
                tally = map_screen.small_font.render(
                    f"{len(front_ids)} front / {reserve_count} reserve", True, c.UI_TEXT_MUTED)
                surface.blit(tally, (right_edge - 10 - tally.get_width(), current_y))
            current_y += 22

            # Highlighted rows are the front line -- the units that will
            # actually trade fire -- read straight off the resolver's answer
            # rather than restated here. A side not in this fight fires
            # nothing, so nothing of theirs is highlighted however good it is.
            engaged_ids = front_ids or set()
            for u in side_units:
                row = rows[id(u)]
                profile = row["profile"]
                u_name = queries.get_condensed_unit_name(profile.get("type", "Unit"))

                in_front = id(u) in engaged_ids
                if in_front:
                    highlight_w = right_edge - (text_x + 5) - 10
                    ui_bars.draw_translucent_panel(surface, pygame.Rect(text_x + 5, current_y - 1, highlight_w, 20),
                                                   (*c.COLOR_SUCCESS_GREEN, 55))

                row_x = text_x + 10

                # Unit name, dimmed for anything not in the front line
                name_color = c.UI_TEXT_LIGHT if in_front else c.UI_TEXT_MUTED
                name_surf = map_screen.small_font.render(f"- {u_name}", True, name_color)
                surface.blit(name_surf, (row_x, current_y))
                row_x += name_surf.get_width() + 4

                hp_surf = map_screen.small_font.render(
                    queries.format_health_percent(profile), True, c.UI_TEXT_MUTED)
                surface.blit(hp_surf, (row_x, current_y))
                row_x += hp_surf.get_width() + 6

                # Condensed, icon-based combat stats.
                draw_combat_stats(
                    surface, map_screen.small_font, "",
                    row["attack"], row["defense"],
                    int(profile.get("health", 0)), row["speed"],
                    row_x, current_y, (200, 200, 200), labeled=False,
                    defense_bonus=row["fort"]
                )

                current_y += 20

            current_y += 10

        attackers, defenders = battle.sides
        if battle.width is not None:
            heading = map_screen.small_font.render(
                f"WIDTH {battle.width}  -  {len(attackers.front)} v {len(defenders.front)}", True, c.UI_TEXT_MUTED)
            surface.blit(heading, (text_x, current_y))
            current_y += 20
            labels = (f"ATTACKING FROM {battle.directions} PROVINCE{'S' if battle.directions > 1 else ''}",
                      "DEFENDING")
        else:
            labels = ("SIDE 1", "SIDE 2")
        for label, side in zip(labels, battle.sides):
            heading = map_screen.small_font.render(label, True, c.UI_TEXT_MUTED)
            surface.blit(heading, (text_x, current_y))
            current_y += 20
            for nation in side.nations:
                front = [u for u in side.front if queries.get_unit_combat_owner(u) == nation]
                reserve = [u for u in side.reserve if queries.get_unit_combat_owner(u) == nation]
                draw_side(nation, front + reserve, front_ids={id(u) for u in front},
                          reserve_count=len(reserve))

        # Everyone else here is on military access, or at war with somebody
        # who is not in this battle. They are worth showing -- they may join
        # -- but they are not fighting.
        fighting = {id(u) for side in battle.sides for u in side.front + side.reserve}
        others = [u for u in units if id(u) not in fighting]
        if others:
            header = map_screen.small_font.render("--- PRESENT, NOT ENGAGED ---", True, c.UI_TEXT_MUTED)
            surface.blit(header, (text_x, current_y))
            current_y += 22
            for side_id in dict.fromkeys(u.get("owner") for u in others):
                draw_side(side_id, [u for u in others if u.get("owner") == side_id])
    return current_y


@lru_cache(maxsize=32)
def _terrain_picture(terrain):
    original = ui_bars.get_ui_image(f"{terrain.title()}.png", directory=TERRAINS_DIR)
    width = info_rect.width - 20
    picture = pygame.transform.scale(original, (width, width // 4))
    pygame.draw.rect(picture, (100, 100, 100), picture.get_rect(), 2)
    return picture


def prepare_province_sidebar(map_screen, province):
    """Prepare the details and combat readout for the selected territory."""
    font = map_screen.small_font
    provinces = dock.selection_provinces(map_screen, province)
    terrains = Counter(tile.get("terrain", "Unknown") for tile in provinces)
    terrain = terrains.most_common(1)[0][0]
    header, rows = _Blits(), _Blits()
    picture = _terrain_picture(terrain)
    x, y = info_rect.x + 10, info_rect.y + 10
    header.blit(picture, (x, y))
    y += picture.get_height() + 10
    state = province.get("state")
    owners = Counter(tile.get("owner", "Unclaimed") for tile in provinces)
    names = [queries.get_country_display_name(owner, map_screen.world.nation_data)
             for owner in owners]
    lines = [f"Province ID: {province['id']}"]
    if state:
        city = queries.get_state_city(map_screen, state)
        count = len(provinces)
        area = f"{count} {'province' if count == 1 else 'provinces'}"
        lines = [state, f"{area}  ·  {queries.get_victory_points(city) if city else 0} VP"]
    owner_text = names[0] if len(owners) == 1 else ", ".join(
        f"{name} ({count})" for name, count in zip(names, owners.values()))
    terrains_text = ", ".join(kind.replace("_", " ").title() if len(terrains) == 1
                              else f"{kind.replace('_', ' ').title()} ({count})"
                              for kind, count in terrains.most_common())
    lines += [f"Owner: {owner_text}", f"Terrain: {terrains_text}"]
    for line in lines:
        for display in wrap_text(line, font, info_rect.width - 20):
            header.blit(font.render(display, True, c.UI_TEXT_LIGHT), (x, y))
            y += font.get_linesize() + 5

    administration = _administration_options(map_screen, province, provinces, x, y)
    if administration:
        y += ADMIN_BUTTON_SIZE[1] + 4
    y += 10
    scroll_rect = pygame.Rect(info_rect.x, y, info_rect.width, info_rect.bottom - y)
    show_location = len(provinces) > 1
    for tile in provinces:
        if tile["id"] in map_screen.extreme_hidden_provinces:
            continue
        units = prepare_unit_roster(map_screen, tile)
        visible = queries.is_province_visible(map_screen, tile["id"])
        y = draw_unit_roster(map_screen, rows, tile, units, visible, info_rect.x, y, info_rect.width,
                             show_location=show_location)
    scroll_max = max(0, y - scroll_rect.bottom)
    presentation = _ProvinceSidebar(province, provinces, header, rows, scroll_rect if rows else None, administration)
    map_screen._province_sidebar = presentation
    map_screen.sidebar_scroll_max = scroll_max
    scroll = map_screen.scroll_state("sidebar")
    scroll.content_rect = presentation.scroll_rect
    scroll.value = max(0, min(scroll.value, scroll_max))
    return presentation


def _administration_options(map_screen, anchor, provinces, x, y):
    owner = map_screen.session.player_country
    if owner == "Spectator":
        owner = anchor.get("owner")
    world = map_screen.world
    if not queries.is_playable(owner, world.nation_data) or not production_actions.production_permission(map_screen, owner):
        return {}

    owned = [tile for tile in provinces if tile.get("owner") == owner and not queries.is_water_province(tile)]
    candidates = (
        ("CORE", "Core Territory", "Cancel Coring", "purple", lambda tile: not queries.has_core(owner, tile)),
        ("REMOVE_CORE", "Remove Cores", "Cancel Core Removal", "red",
         lambda tile: any(core != owner for core in tile.get("cores", []))),
    )
    options = {}
    for order_type, label, cancel_label, color, applicable in candidates:
        targets = [(tile, index) for tile in owned for index, item in enumerate(tile.get("building_queue", []))
                   if item.get("order_type") == order_type]
        if targets:
            # Cancel from the end so removing a queue entry preserves earlier indices.
            targets.reverse()
            label, color, enabled = cancel_label, "red", True
            message = f"Cancel and refund {len(targets)} queued."
        else:
            if not queries.is_administrative_action_enabled(order_type, world.scenario_settings):
                continue
            eligible = [tile for tile in owned if applicable(tile)]
            if not eligible:
                continue
            costs = Counter()
            message = ""
            for tile in eligible:
                try:
                    order = production_actions.administrative_order(map_screen, owner, tile, order_type)
                except ValueError as error:
                    message = str(error)
                    continue
                costs.update(order["refund"])
                targets.append((tile, None))
            enabled = bool(targets) and queries.can_afford(world.nation_data[owner], costs)
            if targets:
                cost = queries.format_number(costs.get("cost_manpower", 0))
                message = f"{len(targets)}/{len(eligible)} eligible · {cost} manpower · {order['turns_remaining']} turns"
                if not enabled:
                    message = f"Requires {cost} manpower."
        rect = pygame.Rect((x, y), ADMIN_BUTTON_SIZE)
        options[order_type] = (rect, label, color, enabled, message, targets)
        x += rect.width + ADMIN_BUTTON_GAP
    return options


def selected_sidebar(map_screen):
    province = dock.selection_province(map_screen)
    if province is None:
        return None
    presentation = map_screen._province_sidebar
    if presentation is None or presentation.province is not province:
        # A tool may assign the selection directly before drawing its first frame.
        presentation = prepare_province_sidebar(map_screen, province)
    return presentation


def draw_sidebar_info(map_screen, surface, presentation):
    """Draw the cached territory header and scrollable combat details."""
    surface.blits(presentation.header, doreturn=False)
    rect = presentation.scroll_rect
    # Set every frame: the Country tab clears it while that tab is showing.
    map_screen.scroll_state("sidebar").content_rect = rect
    if rect is None:
        return
    offset = map_screen.scroll_state("sidebar").value
    visible_rows = [(image, (x, y - offset)) for image, (x, y) in presentation.rows
                    if y - offset < rect.bottom and y - offset + image.get_height() > rect.top]
    with ui_bars.clip_scroll_region(surface, rect):
        surface.blits(visible_rows, doreturn=False)

