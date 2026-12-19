"""Plan and apply core-based transfers to countries defined in the scenario."""

from collections import defaultdict
from dataclasses import dataclass

import data.constants as c
from data import queries
from map_logic.diplomacy import actions, puppet_actions
from map_logic.territory import ownership


INDEPENDENT = "Independent"
RELEASE_TYPES = (c.PUPPET_TYPE_INTEGRATED, c.PUPPET_TYPE_AUTONOMOUS, INDEPENDENT)
SPAWN = "Spawn"
MERGE = "Merge"
RETURN_LAND = "Return Land"
CREATION_BLOCKED = "Cannot create puppets."


@dataclass(frozen=True)
class ReleaseOrder:
    target: str
    action: str
    status: str
    keep_cores: bool


@dataclass(frozen=True)
class ReleasePreview:
    order: ReleaseOrder
    provinces: tuple[int, ...]
    error: str = ""


class ReleaseOptions:
    """Index the land and eligible recipients for one releasing country."""

    def __init__(self, world, country):
        self.world = world
        self.country = country
        self.release_error = ""
        self.active = queries.get_politically_active_nations(world.map_data, world.nation_data)
        self.claims = defaultdict(list)
        self.own_cores = set()
        self.land_count = 0
        if not queries.is_playable(country, world.nation_data):
            return
        self.release_error = actions.locked_reason(world, country)
        if not self.release_error and not queries.can_create_puppets(world.nation_data[country]):
            self.release_error = CREATION_BLOCKED
        for province in world.map_data.values():
            if province.get("owner") != country or queries.is_water_province(province):
                continue
            self.land_count += 1
            province_id = province["id"]
            cores = set(province.get("cores", ()))
            if country in cores:
                self.own_cores.add(province_id)
            for target in cores - {country}:
                if queries.is_playable(target, world.nation_data):
                    self.claims[target].append(province_id)

    def order(self, target, status, keep_cores):
        nations = self.world.nation_data
        record = nations.get(target, {})
        master = record.get("master")
        subject = target in nations.get(master, {}).get("puppets", ())
        if subject and master == self.country:
            return ReleaseOrder(target, MERGE, record.get("puppet_type") or c.PUPPET_TYPE_AUTONOMOUS, keep_cores)
        action = RETURN_LAND if subject or target in self.active else SPAWN
        return ReleaseOrder(target, action, status, keep_cores)

    def preview(self, order, reserved):
        target = order.target
        provinces = tuple(province_id for province_id in self.claims.get(target, ())
                          if province_id not in reserved
                          and (not order.keep_cores or province_id not in self.own_cores))
        error = ""
        if self.release_error:
            # A country that cannot create puppets cannot release anything, independent or not.
            error = self.release_error
        elif order != self.order(target, order.status, order.keep_cores):
            error = "Country status changed."
        elif order.status not in RELEASE_TYPES:
            error = "Release type is unavailable."
        elif order.action == RETURN_LAND and order.status != INDEPENDENT:
            error = "Select Independent."
        elif (order.action == SPAWN and order.status != INDEPENDENT
              and puppet_actions.would_create_puppet_cycle(self.country, target, self.world.nation_data)):
            error = "Subject relationship is unavailable."
        if not error and not provinces:
            error = "No eligible provinces."
        if not error and len(reserved) + len(provinces) >= self.land_count:
            error = "You must keep at least one province."
        return ReleasePreview(order, provinces, error)

    def plan(self, orders):
        """Reserve each valid row's land in queue order and report errors on the affected row."""
        previews = {}
        reserved = set()
        for order in orders:
            if order.target in previews:
                previews[order.target] = ReleasePreview(order, (), "Country is already queued.")
                continue
            preview = self.preview(order, reserved)
            previews[order.target] = preview
            if not preview.error:
                reserved.update(preview.provinces)
        return previews, reserved


def apply_releases(context, country, orders, *, expected=None):
    """Check the full queue, then transfer its land on the caller's world thread."""
    world = context.world
    previews, _ = ReleaseOptions(world, country).plan(orders)
    if not previews:
        return "No countries queued."
    for target, preview in previews.items():
        if preview.error:
            name = queries.get_country_display_name(target, world.nation_data)
            return f"{name}: {preview.error}"
    if expected is not None and previews != expected:
        return "The release changed. Review the queue."

    spawned = []
    for target, preview in previews.items():
        for province_id in preview.provinces:
            ownership.transfer_scenario_province(context, world.id_to_province[province_id], target,
                                                 expected_owner=country, refresh_visuals=False)
        order = preview.order
        if order.action == SPAWN:
            spawned.append(target)
            puppet_actions.break_puppet_link(world.nation_data, world.nation_data[target].get("master"), target)
            if order.status != INDEPENDENT:
                puppet_actions.assign_puppet(world.map_data, world.nation_data, country, target, order.status)

    if spawned:
        queries.set_population_manpower(world.map_data, world.nation_data, spawned)
    return ""
