# Cores

A **core** marks land as a country's own. A country can hold land without a core on it, but that land is worth much less to it. A province can carry cores of several countries.

## Getting cores

- **Scenario:** set in the map editor with the core add / remove brushes.
- **Core project:** build "Core" in a state whose city you hold. It costs 50,000 construction points and cores every province of the state.
- **Events, focuses and decisions:** the "Grant Core" effect.

**Sources:** [building_data.json](data/json/building_data.json) (`Core`), [industry.py](data/queries/industry.py) (`construction_error`), [industry_processor.py](map_logic/system32/industry_processor.py) (`_construct`), [ownership.py](map_logic/territory/ownership.py) (`grant_state_core`, `add_core`), [scenario_options.py](map_logic/scenario_options.py) (`grant_core`), [app.py](map_editor/app.py) (`core_add`, `core_remove`).

## Cored vs. non-cored land

| | Cored | Not cored |
|---|---|---|
| Manpower | Full | 10% |
| Build factories, dockyards, infrastructure | Yes | No (only the Core project) |
| Deploy new units | Yes | No |
| Combat damage there | ×1.1 | ×0.9 |
| Existing factories | Work | Work |

Combat uses the core of the unit's own country on the province being fought over.

**Sources:**
- Manpower: [industry.py](data/queries/industry.py) (`get_province_manpower`), `NON_CORE_MANPOWER_SHARE` in [constants.py](data/constants.py).
- Building: [industry.py](data/queries/industry.py) (`construction_error`).
- Deploying: [industry.py](data/queries/industry.py) (`deployment_target`), [production_actions.py](map_logic/actions/production_actions.py) (`deploy_ready_units`).
- Combat: [combat_rules.py](map_logic/system32/combat_rules.py) (`effective_damage_multiplier`), `CORE_TERRITORY_DAMAGE` in [constants.py](data/constants.py).
- Factories: [industry.py](data/queries/industry.py) (`count_factories`, which counts by owner only).

## Cores held by someone else

- **Opinion:** every province one country holds with the other's core is a dispute: −5 opinion each, down to −50, both ways.
- **AI wars:** a neighbour holding your cores is a claim. The AI attacks over a claim at 1.5× strength (`ai_war_ratio` rule) and without one at 3× (`ai_conquest_ratio` rule). On planning days it gives priority to claims it is ready to attack. Other plans still use the `ai_war_chance` roll. A chance of 0 disables all new war plans. The AI saves Political Power for a planned declaration and checks each day if it can declare. It also refuses a ceasefire while it can still take a core it claims.
- **Faction captures:** a province a faction member captures goes to the member who held it before the war. Otherwise the capturer keeps it if it's the capturer's core; failing that it goes to the faction member with a core there, if exactly one has one; else the capturer keeps it.
- **Release countries** (event effect): every dead country whose cores you hold comes back with those provinces.
- **Release** in **Politics → Manage puppets** lets you queue core land transfers. **Spawn** restores a landless country as Integrated, Autonomous, or Independent. **Merge** gives land to one of your current puppets. **Return land** gives land to another existing country. **Keep cores** keeps provinces where you also have a core. **Apply** confirms the queue together.
- Integrated and Autonomous releases follow the scenario's diplomacy conditions. In Twilight of Eurasia, countries can release new puppets once the Soviet Union collapses. A **Cannot create puppets** national modifier can also block a country's puppet releases.

**Sources:** [relations.py](data/queries/relations.py) (`_count_disputed_provinces`, `_relation_factors`), `REL_MOD_PER_DISPUTE` and `REL_MOD_MAX_DISPUTE_PENALTY` in [constants.py](data/constants.py); [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`_wars`, `_ceasefire_refusal`, `_reachable_core`), [ai_world.py](map_logic/ai/ai_world.py) (`core_claim_targets`), the AI rules in [starting_defaults.json](data/json/starting_defaults.json) and the map editor's Rules window; [factions.py](data/queries/factions.py) (`get_faction_core_transfer_target`); [scenario_options.py](map_logic/scenario_options.py) (`_release_nations`).

## Other uses

- **Capitulation:** a country gives up when enemies hold 80% of its pre-war land's victory points. With no pre-war record, its cores count as that land. The same victory points decide how the victors divide its captured equipment ([combat.md](combat.md)).
- **Event conditions:** "Occupying Core Of" and "Occupying All Cores Of".
- **Removed countries:** when a country is deleted, its cores are wiped from every province. Note that deletion and annexation are two seperate things.

**Sources:** [peace.py](map_logic/diplomacy/peace.py) (`_homeland`, `_homeland_points`), [scenario_options.py](map_logic/scenario_options.py) (`_occupying_core`, `occupying_core`, `occupying_all_cores`), [countries.py](data/queries/countries.py) (`is_occupying_all_cores`), [puppet_actions.py](map_logic/diplomacy/puppet_actions.py) (`remove_country`).
