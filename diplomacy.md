# Diplomacy

How an AI country answers a diplomatic request. The player and the AI send requests the same way. A request has to pass the action's normal check first. The sender pays political power only if the request is accepted, so a refusal costs no political power. In the Diplomacy panel, hovering an action that the other country must accept shows if it would accept, and each factor of its answer in green (passes) or red (fails).

**Sources:** [actions.py](map_logic/diplomacy/actions.py) (`take`, `_send`, `who_answers`, `_check_invite`, `_check_join_request`, `_check_access_request`, `_check_ceasefire`).

## Order

1. **Scripted events:** if one of the asked country's scripted events answers this request with YES or NO, that is the answer. An event that hangs on a Random condition doesn't count.
2. **AI rules:** everything below.

A faction join request is answered by the faction leader. Every other request is answered by its target.

**Sources:** [actions.py](map_logic/diplomacy/actions.py) (`answer`, `answer_factors`), [scripted_events.py](map_logic/ai/scripted_events.py) (`scripted_event_response_preview`), [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`answer_factors`), [diplomacy.py](screens/game/diplomacy.py) (`_answer_lines`).

## Rules

"Opinion" means the asked country's opinion of the sender.

| Request | Refused when | Reply |
|---|---|---|
| Invite to faction | Opinion below 0 | "Opinion of you ... (min 0)" |
| | No reason to join: opinion below 20 (`FRIENDLY`), no threat, and no shared enemy | "No reason to join ..." |
| | Sender's power below its own, or below its strongest threat's | "Stronger than ...: ours / needed" |
| Ask to join faction | Opinion below 0 | "Opinion of you ... (min 0)" |
| | Sender is at war | "You are at war" |
| Request military access | Opinion below 0 | "Opinion of you ... (min 0)" |
| | Either country is at war with the other's friends or puppets | "You are at war with our friends" |
| Offer ceasefire | See below | |
| Anything else | Always | "We have no interest" |

If none of a request's checks fail, it is accepted.

**Distance:** for Invite to faction and Ask to join faction, the opinion the checks use is lowered by the joining country's distance from the faction. The distance is from the joining country to the nearest faction member, in map pixels between province centres. Each 100 pixels removes the `faction_distance_opinion` rule's opinion (default 1, in the map editor's Rules window). A country that borders a member by land has no distance penalty. Distance is never a hard limit: a country far away can still join if its opinion is high enough. The tooltip shows it as "distance -X".

A **threat** is a stronger neighbour that holds cores of the asked country and is not in the sender's faction. A **shared enemy** is a country at war with the asked country and with a member of the sender's faction.

## Refused faction invites

When a country refuses a faction invite (an AI refusal or a player's Decline), its opinion of the inviter changes by the `faction_refusal_opinion` rule (default -10) for `faction_refusal_days` days (default 90). Until those days end, the inviter cannot invite that country again. With 0 days, a refusal has no effect. Both rules are in the map editor's Rules window.

**Sources:** [actions.py](map_logic/diplomacy/actions.py) (`_refuse_invite`, `_check_invite`, `INVITE_REFUSED`).

**Power** = the unit strength of the country, its faction and its puppets, plus its stored manpower × weight / 100.

**Sources:** [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`answer_factors`, `_join_reason`, `_protection`, `_distance_penalty`, `_power`), [geometry.py](data/queries/geometry.py) (`nearest_center_distance`), [ai_world.py](map_logic/ai/ai_world.py) (`relation`, `alliance_strength`, `econ_power`), [war_actions.py](map_logic/diplomacy/war_actions.py) (`fights_allies_of`).

## Ceasefire

The AI judges the front: land provinces on the shared border and one behind them, counting only units it can see.

1. The enemy's front is at least **1.3×** its own: **accept**.
2. Its own front is at least **1.3×** the enemy's, and it can reach a core it claims by land: **refuse** ("We can still take territory we claim").
3. The war is under **180 days** old: **refuse** ("The war has only just begun").
4. Otherwise: **accept**.

With no shared land border, only step 3 applies.

**Sources:** [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`_ceasefire_refusal`, `_front_strength`, `_reachable_core`, `STALEMATE_DAYS`), [ai_armies.py](map_logic/ai/ai_armies.py) (`AI_ATTACK_RATIO`).

## Overlords and puppets

An overlord family is the top overlord and all puppets below it, at any level: a puppet's own puppets are also in the family.

- Members of a family can see and enter each other's land.
- Members of a family cannot guarantee each other. A guarantee that already exists ends when the two countries become part of the same family.
- Inside a family, only a puppet and its direct overlord can declare war on each other. An integrated puppet can declare war on its overlord, but its overlord cannot declare war on it. The console's `war` command also refuses other wars inside a family. The map editor refuses all wars inside a family.
- When a puppet goes to war with a country outside its family, every overlord above it and all of their puppets join the war. An overlord in the same faction as the enemy does not join.

**Sources:** [factions.py](data/queries/factions.py) (`get_imperial_family`), [guarantees.py](map_logic/diplomacy/guarantees.py) (`is_eligible`, `reconcile`), [actions.py](map_logic/diplomacy/actions.py) (`_check_war`), [puppet_actions.py](map_logic/diplomacy/puppet_actions.py) (`pull_master_into_war`, `pull_puppets_into_war`).

## Notes

- The **Remove at war** checkbox in the editor's **National modifiers** window removes a national spirit when its country goes to war. The **Add national modifier** effect also has this checkbox. Twilight of Eurasia enables it for the Soviet Union's **Collapsing Bureaucracy**. Hover over the spirit in **Politics** or **Diplomacy** to see **Removed when at war**.
- In **Politics → Manage puppets**, **Annex** transfers an integrated puppet's land, units, full stockpile, and puppets to its overlord. This action is available during a scenario's diplomacy lock. Autonomous puppets show **Annex** and the manpower siphon slider as disabled.
- The AI only sends invites and join requests at opinion 20 or more (`FRIENDLY`).
- The 0, 20, 1.3 and 180 limits are constants in code, not editor rules.
- To force an answer for one country, use a scripted event that answers the request.
