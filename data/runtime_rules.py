"""Resolve scenario rules and active content for one world."""

# state_access constructs WorldState, which imports RuntimeRules. Keep queries and state_access imports local to avoid that cycle.


import pickle
from dataclasses import dataclass, field

import data.constants as c


class ActiveLibrary(dict):
    """Carry the explicit rule context through existing library-based interfaces."""

    def __init__(self, runtime):
        super().__init__()
        self.runtime_rules = runtime


@dataclass
class RuntimeRules:
    libraries: dict = field(default_factory=dict)
    disabled_tech_keys: set = field(default_factory=set)
    excluded_bombardment_types: set = field(default_factory=set)
    indexes: dict = field(default_factory=dict)
    revision: int = 0

    def rebuild(self, settings, defaults):
        """Replace derived content in place. Saved settings remain authoritative.

        Each Unit / Building Stats category uses the map's defaults or the player's values.
        """
        from data import queries

        settings = queries.effective_scenario_settings(settings)

        # Each world owns its copy. Pickle copies this JSON data faster than deepcopy.
        active = {name: pickle.loads(pickle.dumps(dict(library), pickle.HIGHEST_PROTOCOL))
                  for name, library in defaults.items()}
        units = active['unit_library']
        buildings = active['building_library']
        tree = active['tech_tree']
        bombardment_types = {name for name, stats in units.items() if queries.get_bombardment_range(name, stats) > 0}
        disabled = set()
        bombardment_tech = set()
        for library, key in ((units, 'unit_disabled'), (buildings, 'building_disabled')):
            for name in list(library):
                bombardment = library is units and name in bombardment_types
                if not bombardment and queries.get_base_item_name(name) not in settings.get(key, []):
                    continue
                tech = queries.get_unit_research_requirement(name, library)[0] if library is units else None
                if tech:
                    (bombardment_tech if bombardment else disabled).add(tech)
                del library[name]
        if bombardment_tech:
            retained_tech = {requirement["tech"] for name in units
                             for requirement in queries.get_unit_requirements(name, units)["all"]}
            retained_tech.update(queries.get_unit_metadata(name, units)["research"]["tech"] for name in units)
            disabled.update(bombardment_tech - retained_tech)
        for key in disabled:
            tree.pop(key, None)
        if disabled:
            for stats in tree.values():
                stats['req'] = queries.strip_disabled_tech_requirements(stats.get('req', {}), disabled)
                if 'level_reqs' in stats:
                    stats['level_reqs'] = {
                        level: queries.strip_disabled_tech_requirements(reqs, disabled)
                        for level, reqs in stats['level_reqs'].items()}
        for name, library in active.items():
            destination = self.libraries.setdefault(name, ActiveLibrary(self))
            destination.clear()
            destination.update(library)
        self.disabled_tech_keys = disabled
        self.excluded_bombardment_types = bombardment_types
        self.indexes.clear()
        self.revision += 1


def for_world(context):
    """Initialize world content lazily. A library carries the rules of the world it came from."""
    if isinstance(context, ActiveLibrary):
        return context.runtime_rules
    # state_access.world_for, inlined: this runs for every unit-library lookup,
    # and an import here on every call cost more than the lookup itself.
    world = getattr(context, "world", context)
    runtime = world.runtime_rules
    if not runtime.libraries:
        from data import queries
        runtime.rebuild(world.scenario_settings, {
            name: queries._load_cached_json(name)
            for name in ('unit_library', 'building_library', 'tech_tree')})
    return runtime


def rebuild(context, *, reload_defaults=False):
    """Reconstruct one world's content after loading, editing, or snapshot replacement."""
    from data import queries
    from data.state_access import world_for

    runtime = for_world(context)
    defaults = {name: queries._load_cached_json(name, reload=reload_defaults)
                for name in ('unit_library', 'building_library', 'tech_tree')}
    runtime.rebuild(world_for(context).scenario_settings, defaults)
    return runtime


def flag(context, name, default=False):
    from data import queries
    from data.state_access import world_for
    return queries.get_scenario_flag(name, default, world_for(context).scenario_settings)


def value(context, name, default, cast=float):
    from data.state_access import world_for
    raw = world_for(context).scenario_settings.get(name, default)
    try:
        return cast(raw)
    except (ValueError, TypeError):
        return default
