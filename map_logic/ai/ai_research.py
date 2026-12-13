"""The AI's research: what researching a tech is worth to a nation, and queueing the best."""

import collections

from data.state_access import world_for
import data.constants as c
from map_logic.ai import ai_tuning
from data import queries
from map_logic.ai import ai_unit_eval, ai_world

from map_logic.system32.research_processor import select_research


def process_ai_research(context, *, countries=None):
    """Automates research queueing for AI nations."""
    world_state = world_for(context)
    tech_tree = queries.get_tech_tree(context)
    if not tech_tree:
        return

    unit_library = queries.get_unit_library(context)
    factories = queries.count_factories(world_state.map_data)
    world = ai_world.for_screen(context)
    # Content stays fixed during this pass. Validate its index once for all countries.
    research_index = queries.get_unit_research_index(unit_library)

    ai_nations = queries.get_active_ai_nations(context) if countries is None else countries

    for ai_name in ai_nations:
        data = world_state.nation_data[ai_name]
        military_factories = factories.get(ai_name, {}).get(c.MILITARY_FACTORY, 0)
        dockyards = factories.get(ai_name, {}).get(c.DOCKYARD, 0)

        queued = [project["tech_name"] for project in data.get("research_queue", [])]
        if len(queued) >= c.RESEARCH_SLOTS:
            continue

        res_levels = data.setdefault("research", {})

        available_techs = []
        for tech_key, t_data in tech_tree.items():
            if tech_key in queued or queries.research_start_error(tech_key, tech_tree, res_levels):
                continue
            # Fetch the historical year to avoid massive ahead-of-time penalties
            current_level = res_levels.get(tech_key, 0)
            years = t_data.get("years") or [1900]
            target_year = years[min(current_level, len(years) - 1)]
            available_techs.append((tech_key, target_year, t_data["cost"], current_level == 0))

        # Order by what each tech is actually worth to THIS nation right now --
        # how much better the unit it unlocks is than what we already field.
        #
        # The old sort was (years overdue, is it new, cost). Every already
        # historical tech ties at zero on the first term, so it came down to
        # "cheapest brand-new tech", with no notion of whether the thing it
        # unlocked was any use: an island power researched armour. The historical-pace
        # term survives, but as a multiplier on value rather than as the key.
        current_year = world_state.time_manager.year
        available_techs = _rank_for_nation(
            available_techs, ai_name, data, military_factories, dockyards, world,
            unit_library, current_year, research_index=research_index)

        requested = _choose_research(queued, available_techs, res_levels, unit_library, research_index)
        if requested != queued:
            select_research(data, requested, tech_tree)


def _choose_research(queued, ranked, research, unit_library, research_index):
    """Takes the best techs, keeping at least one slot for the best tech that
    actually unlocks a unit. Which tech that is still comes from the valuation,
    so the units a nation faces can change what it researches.
    """
    reserved = ai_tuning.AI_RESEARCH_MILITARY_SLOTS
    requested = list(queued)
    military_taken = any(
        units_unlocked_by(tech, research, unit_library, research_index=research_index)
        for tech in queued)

    while len(requested) < c.RESEARCH_SLOTS and ranked:
        slots_left = c.RESEARCH_SLOTS - len(requested)
        need_military = (not military_taken) and slots_left <= reserved

        pick = None
        if need_military:
            pick = next((t for t in ranked
                         if units_unlocked_by(
                             t[0], research, unit_library, research_index=research_index)), None)
        if pick is None:
            pick = ranked[0]

        ranked.remove(pick)
        if units_unlocked_by(pick[0], research, unit_library, research_index=research_index):
            military_taken = True

        requested.append(pick[0])
    return requested


def _rank_for_nation(available_techs, ai_name, data, military_factories, dockyards, world,
                     unit_library, current_year, *, research_index=None):
    """Best-first order of the techs this nation could start next."""
    if not available_techs:
        return available_techs

    research = data.get("research", {})
    index = (queries.get_unit_research_index(unit_library)
             if research_index is None else research_index)
    candidates = ai_unit_eval.buildable_units(research, unit_library, research_index=index)
    volley, enemy_def, enemy_stack = ai_unit_eval.threat_profile(
        world, ai_name, unit_library, candidates)
    frontline = len(world.land_border_tiles.get(ai_name, ())) if world else 1

    ctx = ai_unit_eval.context(
        volley=volley, stack=max(1.0, c.COMBAT_WIDTH),
        enemy_def=enemy_def, enemy_stack=enemy_stack,
        frontline=max(1, frontline),
        coast=len(world.coast_tiles.get(ai_name, ())) if world else 0,
        budget=ai_unit_eval.spending_budget(military_factories),
        naval_budget=ai_unit_eval.spending_budget(dockyards, c.DOCKYARD_OUTPUT))

    return rank_available(
        available_techs, research, unit_library, ctx,
        set(candidates), current_year, research_index=index)


# --- What researching a tech is actually worth to a particular nation ---

# Value is what the tech changes about the choices the nation has: a tech
# that unlocks a unit is worth how much better that unit is than the best thing
# already available for the same job, scored by ai_unit_eval against the war the
# nation is actually in. So the same tech is worth more to a nation whose fronts
# are collapsing than to one at peace, and armour research is worth more when the
# enemy is armoured.
#
# `get_tech_unlocks` in data/queries/tech.py cannot be used for this -- it returns
# display strings for the research screen.

#: Memo for "which units does one more level of this tech unlock", which depends
#: only on the research -- not on prices, wars or geography. Nations in a
#: scenario overwhelmingly share a research state, so this is asked once for a
#: whole map rather than once per nation.
_UNLOCK_CACHE = {}
_UNLOCK_CACHE_LIBRARY = None


def _research_key(research):
    return tuple(sorted((tech, lvl) for tech, lvl in research.items() if lvl))


def units_unlocked_by(tech_key, research, unit_library, *, research_index=None):
    """The units one more level of `tech_key` would newly make buildable."""
    global _UNLOCK_CACHE, _UNLOCK_CACHE_LIBRARY

    # Use the same schema identity as buildable_units, including in-place
    # library/rule edits and JSON refreshes, rather than just the library id.
    index = (queries.get_unit_research_index(unit_library)
             if research_index is None else research_index)
    if _UNLOCK_CACHE_LIBRARY is not index:
        _UNLOCK_CACHE = {}
        _UNLOCK_CACHE_LIBRARY = index

    key = (_research_key(research), tech_key)
    cached = _UNLOCK_CACHE.get(key)
    if cached is not None:
        return cached

    before = set(ai_unit_eval.buildable_units(research, unit_library, research_index=index))
    ahead = dict(research)
    ahead[tech_key] = ahead.get(tech_key, 0) + 1
    after = set(ai_unit_eval.buildable_units(ahead, unit_library, research_index=index))

    # Anything newly available, plus anything whose tier improved -- both show up
    # as a name in `after` that was not in `before`.
    result = tuple(sorted(after - before))
    _UNLOCK_CACHE[key] = result
    return result


class UnitGains:
    """Per-tech unit value, scored in one pass over every reachable unit.

    Every candidate tech has to be compared against the same baseline, so the
    whole set -- what the nation can build now, plus everything any candidate
    tech would newly unlock -- is valued once and each tech then reads its
    answer off it. Scoring per tech instead meant one full valuation per tech
    per nation, which on a 33-nation map came to three seconds a pass.
    """

    def __init__(self, tech_keys, research, unit_library, ctx, current_names, *, research_index=None):
        index = (queries.get_unit_research_index(unit_library)
                 if research_index is None else research_index)
        self._unlocks = {t: units_unlocked_by(t, research, unit_library, research_index=index) for t in tech_keys}

        reachable = set(current_names)
        for names in self._unlocks.values():
            reachable.update(names)

        self._values = ai_unit_eval.evaluate(sorted(reachable), unit_library, ctx)
        self._current = set(current_names)

        self._best_now = collections.defaultdict(float)
        for name, value in self._values.items():
            if name in self._current:
                self._best_now[value.role] = max(self._best_now[value.role], value.score)

    def best_score(self):
        """Combat per point of pain from the best thing we can build."""
        return max((v.score for n, v in self._values.items() if n in self._current),
                   default=0.0)

    def gain(self, tech_key):
        """How much better the best unit this tech unlocks is than what we field.

        Compared within the unit's own role, because a better tank does not make
        a better body redundant -- only a better tank does.

        When we have nothing in that role at all, the comparison falls back to
        the best unit we field of any kind. Otherwise the baseline is zero and
        every first-of-its-kind unlock scores a gain however bad it is: a
        one-attack, ten-health unit that costs a fortune counted as progress
        purely because it was the only thing in its column.
        """
        best = 0.0
        for name in self._unlocks.get(tech_key, ()):
            value = self._values.get(name)
            if not value:
                continue
            baseline = self._best_now.get(value.role) or self.best_score()
            best = max(best, value.score - baseline)
        return max(0.0, best)


def schedule_pressure(current_year, target_year):
    """How much this nation's own calendar wants this tech, 1.0 on schedule.

    Two halves, and only the first existed. Ahead of its time a tech is
    genuinely several times its sticker price, because research_processor halves
    progress for every year early -- that is get_research_multiplier, and it is
    read straight through so preference and the actual rate agree.

    Behind, it charged nothing and rewarded nothing: every historical tech
    returned a flat 1.0, whether the world had had it for one year or fifty. So
    an AI that had fallen behind had no reason to notice, and its research went
    wherever raw value pointed -- which for repeatable lines is the same place
    forever. A tech the world has had for a decade should be pulling harder than
    one that is only just due, which is what the overdue term says.

    Note what this does NOT change: the rate research_processor charges. This is
    what the AI wants, not what it gets.
    """
    if target_year > current_year:
        return queries.get_research_multiplier(current_year, target_year)
    overdue = min(current_year - target_year, ai_tuning.AI_TECH_OVERDUE_CAP)
    return 1.0 + ai_tuning.AI_TECH_OVERDUE_WEIGHT * overdue


def rank_available(available, research, unit_library, ctx, current_names, current_year, *, research_index=None):
    """Orders candidate techs best-first.

    `available` is (tech_key, target_year, cost, is_new). Value per point of
    research, weighted by schedule_pressure: discounted for a tech ahead of its
    historical year, and pulled up for one the world has already had. That term
    used to be the primary sort key, which is why the AI's research order was
    essentially "whatever is cheapest and historical".

    Ties break on schedule. Two techs of equal value are not equally sensible
    picks, and a valuation of exactly zero -- a tech level that unlocks nothing
    better than what we already field -- used to hand the slot to whichever
    worthless tech had the larger epsilon, which in practice meant one fifty
    years early.
    """
    if not available:
        return available

    gains = UnitGains([entry[0] for entry in available], research, unit_library,
                      ctx, current_names, research_index=research_index)

    def priority(entry):
        tech_key, target_year, cost, _is_new = entry
        # Applied across the army this nation can afford, not to one unit.
        military = gains.gain(tech_key) * max(1.0, ctx.budget)
        pace = schedule_pressure(current_year, target_year)
        worth = military * pace / max(1.0, float(cost))
        # Anything further ahead than the early horizon sorts behind everything
        # that is actually reachable, however the arithmetic came out. It is
        # still ranked rather than dropped, so a nation with nothing else on
        # offer picks it -- see AI_TECH_EARLY_HORIZON.
        reachable = 0 if target_year - current_year > ai_tuning.AI_TECH_EARLY_HORIZON else 1
        # Whole families evaluate at exactly zero at any given moment, because
        # level 1 of a line unlocks a unit no better than what we already field
        # -- the marginal read is right about today and blind to the fact that
        # it is also the gate on every level above it. Among techs the valuation
        # cannot separate, take the one the world has had longest: that is the
        # one furthest behind, and opening its gate is how the tree gets broad
        # instead of two columns and thirty zeroes.
        return (reachable, worth, max(0, current_year - target_year), pace)

    # Sorted by name first so equal-value techs resolve the same way every run
    # rather than by dict order.
    return sorted(sorted(available, key=lambda e: e[0]), key=priority, reverse=True)
