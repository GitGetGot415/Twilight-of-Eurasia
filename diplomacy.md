# Diplomacy

How an AI country answers a diplomatic request. The player and the AI send requests the same way. A request has to pass the action's normal check first. The sender pays political power only if the request is accepted, so a refusal costs nothing.

**Sources:** [actions.py](map_logic/diplomacy/actions.py) (`take`, `_send`, `who_answers`, `_check_invite`, `_check_join_request`, `_check_access_request`, `_check_ceasefire`).

## Order

1. **Scripted events:** if one of the asked country's scripted events answers this request with YES or NO, that is the answer. An event that hangs on a Random condition doesn't count.
2. **AI rules:** everything below.

A faction join request is answered by the faction leader. Every other request is answered by its target.

**Sources:** [actions.py](map_logic/diplomacy/actions.py) (`answer`), [scripted_events.py](map_logic/ai/scripted_events.py) (`scripted_event_response_preview`), [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`answer`).

## Rules

"Opinion" means the asked country's opinion of the sender.

| Request | Refused when | Reply |
|---|---|---|
| Invite to Faction | Opinion below 0 | "we do not trust you" |
| | Sender's power below its own | "your faction is too weak to protect us" |
| Ask to Join Faction | Opinion below 0 | "we do not trust you" |
| | Sender is at war | "we will not be dragged into your wars" |
| Request Military Access | Opinion below 0 | "we do not trust you" |
| | Either country is at war with the other's friends or puppets | "you are at war with our friends" |
| Offer Ceasefire | See below | |
| Anything else | Always | "we have no interest" |

If none of a request's checks fail, it is accepted.

**Power** = the unit strength of the country, its faction and its puppets, plus its stored manpower × weight / 100.

**Sources:** [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`answer`, `_power`), [ai_world.py](map_logic/ai/ai_world.py) (`relation`, `alliance_strength`, `econ_power`), [war_actions.py](map_logic/diplomacy/war_actions.py) (`fights_allies_of`).

## Ceasefire

The AI judges the front: land provinces on the shared border and one behind them, counting only units it can see.

1. The enemy's front is at least **1.3×** its own: **accept**.
2. Its own front is at least **1.3×** the enemy's, and it can reach a core it claims by land: **refuse** ("we can still take territory we claim").
3. The war is under **180 days** old: **refuse** ("the war has only just begun").
4. Otherwise: **accept**.

With no shared land border, only step 3 applies.

**Sources:** [ai_diplomacy.py](map_logic/ai/ai_diplomacy.py) (`_ceasefire_refusal`, `_front_strength`, `_reachable_core`, `STALEMATE_DAYS`), [ai_armies.py](map_logic/ai/ai_armies.py) (`AI_ATTACK_RATIO`).

## Notes

- In **Politics → Manage subjects**, **Annex** transfers an integrated puppet's land, units, and subjects to its master. This action is available during a scenario's diplomacy lock. Autonomous puppets show **Annex** and the manpower siphon slider as disabled.
- The AI accepts at opinion 0, but only sends invites and join requests at opinion 20 or more (`FRIENDLY`).
- The 0, 1.3 and 180 limits are constants in code, not editor rules.
- To force an answer for one country, use a scripted event that answers the request.
