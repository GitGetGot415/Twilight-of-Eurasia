"""Everything the AI passes need to know about this turn, computed once.

The AI asks the same few questions over and over: how strong are two nations
along the border they share, who borders whom, who holds whose cores. Each of
those is a full sweep of map_data, so AIWorld does the sweep once and answers
from the result. Its cached answers are identical to the `queries` functions
they stand in for. The UI keeps calling queries.* directly.

Validity: one AI phase (turn_processor._prepare_day builds and clears it), or
one call from elsewhere (for_screen). Relation modifiers are the one thing an
AI pass changes underneath it, so call invalidate_relations() after writing
any.
"""

import collections

import data.constants as c
from data import queries
from data.state_access import world_for
from data.world_nations import WorldNations


class AIWorld:
    """Snapshot of the map, with memoised strength/relation queries."""

    def __init__(self, map_data, nation_data, id_to_province, scenario_settings=None):
        self.map_data = map_data
        self.nation_data = nation_data
        if scenario_settings is None:
            # Plain country dictionaries carry no scenario.
            scenario_settings = nation_data.world.scenario_settings if isinstance(nation_data, WorldNations) else {}
        self.scenario_settings = scenario_settings
        self.id_to_province = id_to_province

        #: nation -> [province]. Every province with a truthy owner, including
        #: the unplayable pseudo-owners; callers filter as their query does.
        self.provs_by_owner = collections.defaultdict(list)
        #: nation -> [(unit, province)]. The live dictionaries, not copies, so
        #: order writes made later in the AI phase remain authoritative.
        self.units_by_owner = collections.defaultdict(list)
        self.water_provinces = []
        #: nation -> set of bordering nations, unplayable owners excluded
        #: (get_neighboring_nations drops them, so this must too).
        self.neighbors = collections.defaultdict(set)
        #: frozenset({a, b}) -> set of province ids forming their shared front.
        #: Both sides of the border, matching get_border_strength's zone.
        self.border_tiles = collections.defaultdict(set)
        #: (holder, corer) -> how many of holder's provinces are corer's cores.
        #: Unfiltered: get_relation_score's dispute penalty counts every owner,
        #: while core_claim_targets drops the unplayable ones.
        self.disputes = collections.Counter()
        #: nation -> province ids that touch water / touch another living nation
        self.coast_tiles = collections.defaultdict(set)
        self.land_border_tiles = collections.defaultdict(set)

        # Memo tables. _military is filled by the sweep itself, so it has to
        # exist before _sweep runs; the rest fill in lazily.
        self._military = {}
        self._alliance = {}
        self._econ_power = {}
        self._border_strength = {}
        self._relation = {}
        self._core_claim_targets = {}
        self._visible = {}
        self._sight = None
        self._sweep()

    def _sweep(self):
        """The one pass over map_data that fills every index above."""
        id_to_province = self.id_to_province

        for prov in self.map_data.values():
            owner = prov.get("owner")
            prov_id = prov["id"]

            if queries.is_water_province(prov):
                self.water_provinces.append(prov)

            for u in prov.get("units", []):
                u_owner = u.get("owner")
                if u_owner:
                    self.units_by_owner[u_owner].append((u, prov))
                    self._military[u_owner] = (self._military.get(u_owner, 0)
                                               + sum(queries.calculate_unit_strength(member)
                                                     for member in queries.units_with_air_cargo([u])))

            for cored_by in prov.get("cores", []):
                if owner and cored_by != owner:
                    self.disputes[(owner, cored_by)] += 1

            if not owner:
                continue

            self.provs_by_owner[owner].append(prov)

            for n_id in prov.get("neighbors", []):
                n_prov = id_to_province.get(n_id)
                if not n_prov:
                    continue

                if queries.is_water_province(n_prov):
                    self.coast_tiles[owner].add(prov_id)
                    continue

                n_owner = n_prov.get("owner")
                if not n_owner or n_owner == owner:
                    continue

                # Both sides of the adjacency, matching get_border_strength's zone.
                pair = frozenset((owner, n_owner))
                self.border_tiles[pair].add(prov_id)
                self.border_tiles[pair].add(n_id)

                if n_owner not in c.UNPLAYABLE_NATIONS:
                    self.land_border_tiles[owner].add(prov_id)
                    self.neighbors[owner].add(n_owner)

    # ------------------------------------------------------------------
    # Strength
    # ------------------------------------------------------------------

    def military(self, nation):
        """queries.get_military_strength, totalled for every nation in one sweep."""
        return self._military.get(nation, 0)

    def alliance_strength(self, nation):
        """queries.get_alliance_military_strength."""
        cached = self._alliance.get(nation)
        if cached is None:
            cached = sum(self.military(member)
                         for member in queries.get_all_friendly_nations(nation, self.nation_data))
            self._alliance[nation] = cached
        return cached

    def econ_power(self, nation):
        """queries.get_economic_power (stockpile-weighted, not income)."""
        cached = self._econ_power.get(nation)
        if cached is None:
            cached = queries.get_economic_power(nation, self.nation_data)
            self._econ_power[nation] = cached
        return cached

    def border_strength(self, nation_a, nation_b):
        """queries.get_border_strength -- (a's strength, b's strength) on their shared front.

        Both sides are measured over the same tile set, friendlies included,
        capped at combat width per tile, with anyone already fighting a third
        party counting for less.
        """
        key = (nation_a, nation_b)
        cached = self._border_strength.get(key)
        if cached is not None:
            return cached

        tiles = self.border_tiles.get(frozenset((nation_a, nation_b)), ())
        result = (self._front_strength(tiles, nation_a, nation_b),
                  self._front_strength(tiles, nation_b, nation_a))
        self._border_strength[key] = result
        self._border_strength[(nation_b, nation_a)] = (result[1], result[0])
        return result

    def _front_strength(self, prov_ids, evaluating_nation, opposing_nation):
        """evaluating_nation's side's strength on these tiles against opposing_nation."""
        nation_data = self.nation_data
        friendly = queries.get_all_friendly_nations(evaluating_nation, nation_data)
        strength = 0

        for prov_id in prov_ids:
            prov = self.id_to_province.get(prov_id)
            if not prov:
                continue

            units = prov.get("units", [])
            friendly_units = [u for u in units if u.get("owner") in friendly]
            top_units = queries.get_front_and_relief(
                friendly_units, terrain=prov.get("terrain"))

            for u in top_units:
                base_str = queries.calculate_unit_strength(u)
                owner = u.get("owner")
                for other_u in units:
                    other_owner = other_u.get("owner")
                    if other_owner != opposing_nation and queries.are_at_war(owner, other_owner, nation_data):
                        base_str *= c.AI_BORDER_DISTRACTION_MULTIPLIER
                        break
                strength += base_str

        return strength

    def visible_provinces(self, viewer):
        """Province ids `viewer` sees, or None when it sees everything.

        The same view a player's map uses (queries.viewer_visible_provinces),
        so the AI sees no more and no less: what the viewer and its friends
        own, and where their units stand plus the provinces next to it. Every
        viewer's view comes from one sweep, taken when the first is asked for.
        """
        if viewer not in self._visible:
            if (viewer not in self.nation_data or viewer in c.UNPLAYABLE_NATIONS
                    or not queries.fog_of_war_enabled(self.scenario_settings)):
                self._visible[viewer] = queries.viewer_visible_provinces(self, viewer)
            else:
                if self._sight is None:
                    self._sight = self._country_sight()
                visible = set()
                for nation in queries.get_all_friendly_nations(viewer, self.nation_data):
                    visible |= self._sight.get(nation, set())
                self._visible[viewer] = visible
        return self._visible[viewer]

    def _country_sight(self):
        """{country: province ids it sees on its own}, in one sweep of the map."""
        sight = collections.defaultdict(set)
        for prov in self.map_data.values():
            prov_id = prov["id"]
            sight[prov.get("owner", "")].add(prov_id)
            unit_owners = {unit.get("owner") for unit in prov.get("units", ())}
            if unit_owners:
                around = {prov_id, *prov.get("neighbors", ())}
                for owner in unit_owners:
                    sight[owner] |= around
        return sight

    # ------------------------------------------------------------------
    # Diplomacy
    # ------------------------------------------------------------------

    def relation(self, nation_a, nation_b):
        """queries.get_relation_score, with the snapshot's dispute count."""
        if nation_a == nation_b:
            return 0

        key = (nation_a, nation_b)
        cached = self._relation.get(key)
        if cached is None:
            contested = self.disputes[(nation_b, nation_a)] + self.disputes[(nation_a, nation_b)]
            cached = queries.get_relation_score(nation_a, nation_b, self.nation_data, disputes=contested)
            self._relation[key] = cached
        return cached

    def invalidate_relations(self):
        """Drops memoised relation scores after a pass writes temp_modifiers."""
        self._relation.clear()

    def core_claim_targets(self, nation):
        """Playable countries holding some of nation's cores."""
        cached = self._core_claim_targets.get(nation)
        if cached is None:
            cached = {holder for (holder, corer), count in self.disputes.items()
                      if corer == nation and count > 0
                      and holder != nation and holder not in c.UNPLAYABLE_NATIONS}
            self._core_claim_targets[nation] = cached
        return cached


def build(context):
    """Snapshots the map for this turn's AI passes."""
    world_state = world_for(context)
    return AIWorld(world_state.map_data, world_state.nation_data, world_state.id_to_province,
                   scenario_settings=world_state.scenario_settings)


def for_screen(context):
    """This turn's snapshot, or a throwaway one if the caller is outside a turn.

    _prepare_day builds the shared snapshot and clears it again afterwards, so
    an AI pass invoked from anywhere else -- a player's request answered by an
    AI, or a scripted event -- would otherwise find nothing there. Building one
    on the spot costs a sweep.
    """
    world = context.ai_world
    return world if world is not None else build(context)
