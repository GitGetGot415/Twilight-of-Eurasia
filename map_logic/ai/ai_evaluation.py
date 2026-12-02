"""Rules-based evaluations and responses for diplomatic proposals."""

from map_logic.diplomacy.action_definitions import LITE_RESPONSE_KEYS
import collections
import re

import data.constants as c
from map_logic.ai import ai_opinion, ai_world
from data import queries
from map_logic.ai import ai_prompts

from map_logic.diplomacy import deal as deal_mod, global_rules, volunteers, military_attaches, peace_scope, restrictions, war_actions, war_calls


def _reply(message, *, accepted):
    return {"message": message, "accepted": accepted}


def canned_verdict_reply(nation_data, map_data, ai_nation, sender_nation, action_type,
                         custom_msg="", world=None, scenario_settings=None,
                         verdict=None):
    """Evaluate the proposal and return its stock response."""
    if verdict is None:
        verdict = evaluate_verdict(nation_data, map_data, ai_nation, sender_nation,
                                   action_type, custom_msg, world=world,
                                   scenario_settings=scenario_settings)

    key = LITE_RESPONSE_KEYS.get(action_type,
                                 "AI_OFF_ACCEPT" if verdict.accepted else "AI_OFF_REJECT")
    if action_type in ai_opinion.FACTION_PROPOSALS and not verdict.accepted and verdict.reason:
        return _reply(verdict.reason, accepted=False)
    # Both parties are in hand here, so the line can suit the two of them --
    # a betrayal reads differently from the weaker side than the stronger.
    # This is the reply the player sees most: at anything below ABSOLUTE it
    # answers most of the world's diplomacy.
    return _reply(ai_prompts.resolve(key, sender=ai_nation, target=sender_nation,
                                     nation_data=nation_data, world=world,
                                     map_data=map_data),
                  accepted=verdict.accepted)


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")


def _day_number(date):
    """A date string as time_handler writes it ("30 September, 1939 AD"), as a
    count of days, or None. The game's calendar has twelve 30-day months."""
    found = re.match(r"\s*(\d+)\s+([A-Za-z]+),\s*(\d+)\s*(AD|BC)?", str(date or ""))
    if not found or found.group(2) not in _MONTHS:
        return None
    year = int(found.group(3)) * (-1 if found.group(4) == "BC" else 1)
    return year * 360 + _MONTHS.index(found.group(2)) * 30 + int(found.group(1))


#: Turns of slack between a declaration's date and the war's recorded start:
#: the declaration is dated when it is sent, and war_durations starts counting
#: when the war is processed.
_WAR_START_SLACK_TURNS = 2


def war_origin(nation_data, nation, enemy, current_date=None, days_per_turn=None, *, max_age=None):
    """("they" or "you", date) for the declaration that began this war, or None.

    Read from the newest WAR_DECLARATION between the two in `nation`'s mailbox,
    so it needs no new state. Only the declarer's message carries that action.
    Lithuania, declared on by the Soviet Union, wrote to the Soviet Union of
    "the declaration of war by Poland": its prompt said who it was fighting but
    not who began it, and the declaration had left the world events.

    None when it cannot be told: no declaration between the two (a war joined
    through an ally), one that has aged out of the mailbox, or one older than
    the current war (war_durations), which belongs to an earlier war between
    them. Without a current date the age check cannot run, so it is None too.
    """
    today = _day_number(current_date)
    if today is None:
        return None
    data = nation_data.get(nation) or {}
    duration = (data.get("war_durations") or {}).get(enemy, 0)
    window = duration + _WAR_START_SLACK_TURNS
    if max_age is not None:
        window = min(window, max_age)
    earliest = today - window * (days_per_turn or c.DEFAULT_DAYS_PER_TURN)
    for msg in data.get("inbox") or []:
        if msg.get("action") != "WAR_DECLARATION":
            continue
        sender = msg.get("sender", "")
        if sender == enemy:
            who = "they"
        elif sender == f"To: {enemy}":
            who = "you"
        else:
            continue
        declared = _day_number(msg.get("date"))
        if declared is None or declared < earliest:
            return None
        return who, msg.get("date")
    return None


def _standing(nation_data, active_nations, nation, world=None, current_date=None):
    """The country's own neighbors, faction, wars, master, and puppets, stated outright.

    The politics block holds the alliances for every country, but a small model
    has to match two of its lines to see that a faction member is already its
    ally. In the halla save it did not: Austria-Hungary wrote to the German
    Empire offering a defense agreement inside the Central Powers.

    Neighbors come from the turn's AIWorld, which found them in its one sweep of
    the map. Without geography, Belgium named Austria-Hungary as its neighbor.
    A caller without a world, such as a scripted event's line, omits them.
    """
    data = nation_data.get(nation, {})
    lines = []
    if world is not None:
        land = sorted(n for n in world.neighbors.get(nation, ()) if n in active_nations)
        sea = sorted(n for n in world.sea_targets.get(nation, {})
                     if n in active_nations and n != nation and n not in land)
        lines.append(f"Your neighbors: {', '.join(land)}." if land else "You border no country by land.")
        if sea:
            lines.append(f"Across nearby water: {', '.join(sea)}.")
    faction = queries.get_country_faction(nation, nation_data)
    if faction:
        allies = [m for m in sorted(queries.get_faction_members(faction, nation_data))
                  if m != nation and m in active_nations]
        # "Allies" alone did not stop Italy, in the Axis, from proposing a
        # mutual defense treaty to the German Reich: say what a faction is.
        lines.append(f"Your faction: '{faction}'. " + (
            f"Its other members are already your allies: {', '.join(allies)}. "
            f"Members are bound to defend each other, so no treaty between you is needed."
            if allies else "You are its only member."))
    else:
        lines.append("You are in no faction.")
    wars = [w for w in sorted(queries.get_enemies(nation, nation_data)) if w in active_nations]
    days_per_turn = queries.get_days_per_turn(getattr(world, "scenario_settings", None))
    named = []
    for enemy in wars:
        origin = war_origin(nation_data, nation, enemy, current_date, days_per_turn)
        if origin is None:
            named.append(enemy)
        elif origin[0] == "they":
            named.append(f"{enemy} (it declared war on you on {origin[1]})")
        else:
            named.append(f"{enemy} (you declared war on it on {origin[1]})")
    lines.append(f"You are at war with: {', '.join(named)}." if wars else "You are at war with nobody.")
    master = data.get("master", "")
    if master:
        lines.append(f"You are a puppet state of {master}.")
    puppets = [p for p in sorted(data.get("puppets", [])) if p in active_nations]
    if puppets:
        lines.append(f"Your puppet states: {', '.join(puppets)}.")
    return "\n".join(lines) + "\n"


#: What the AI decided about an incoming proposal, and how firmly.
#:
#: `confidence` is 1.0 for every path today, which is what makes the extraction
#: of this block a pure refactor. Phase 3 fills it in -- a hard rule (an
#: integrated puppet cannot trade) stays at 1.0 while a marginal peace call
#: drops -- and Phase 4 uses it to decide whether the model is allowed to
#: overrule the recommendation. `reason` is the sentence shown to the model
#: alongside it.
Verdict = collections.namedtuple("Verdict", "accepted confidence reason")


def _confidence(slack):
    """How sure a verdict is, from how far past the line it landed.

    Same figure the player's verdict bar is bucketed from, so the model, the
    engine and the screen are all reading one number. Floored, because even a
    verdict decided by a hair is a verdict.
    """
    return max(0.15, min(1.0, abs(slack) * 2.5))


def _peace_terms(nation_data, sender_nation, ai_nation, action, custom_msg):
    pending = nation_data.get(sender_nation, {}).get("pending_diplomacy", {}).get(ai_nation, {})
    return peace_scope.offered_peace(sender_nation, ai_nation, action, pending.get("parameters"),
                                   nation_data, message=pending.get("message") or custom_msg)


def evaluate_verdict(nation_data, map_data, ai_nation, sender_nation, action_type,
                     custom_msg="", world=None, scenario_settings=None):
    """Whether the AI accepts a proposal, decided without consulting the model."""
    # Global rules that bind an AI's acceptance decide before any judgement call.
    forbidden = global_rules.forbidden_reason(nation_data, sender_nation, ai_nation, action_type,
                                              choices=(global_rules.Choice(True, accepting=True),))
    if forbidden:
        return Verdict(False, 1.0, forbidden)

    reason = restrictions.faction_request_block_reason(action_type, sender_nation, ai_nation, nation_data)
    if reason:
        return Verdict(False, 1.0, reason)

    accepted = False
    responses = ai_prompts.AI_FALLBACK_RESPONSES

    # Volunteers are welcome unless the donor is supporting one of the host's
    # enemies through another volunteer mission or military attaché.
    if action_type == "SEND_VOLUNTEERS":
        accepted, reason = volunteers.ai_can_accept(
            sender_nation, ai_nation, nation_data)
        return Verdict(accepted, 1.0 if accepted else 0.0,
                       responses["AI_ACCEPT_VOLUNTEERS_REASON"] if accepted else reason)

    # The host is otherwise happy to share battlefield intelligence, except with
    # a country supporting one of the other side's war effort.
    if action_type == "SEND_MILITARY_ATTACHE":
        accepted, reason = military_attaches.ai_can_accept(
            sender_nation, ai_nation, nation_data)
        return Verdict(accepted, 1.0 if accepted else 0.0,
                       responses["AI_ACCEPT_ATTACHE_REASON"] if accepted else reason)

    if action_type in ai_opinion.FACTION_PROPOSALS:
        my_master = nation_data.get(ai_nation, {}).get("master", "")
        if my_master == sender_nation:
            return Verdict(True, 1.0, responses["AI_FACTION_OVERLORD"])
        if action_type != "CREATE_FACTION" and not (
                queries.can_choose_own_faction(ai_nation, nation_data)
                and queries.can_choose_own_faction(sender_nation, nation_data)):
            return Verdict(False, 1.0, responses["PUPPET_CANNOT_CHOOSE_FACTION"])
        if action_type == "JOIN_FACTION_REQ":
            if not queries.is_faction_leader(ai_nation, nation_data):
                return Verdict(False, 1.0, "")
        elif queries.get_country_faction(ai_nation, nation_data):
            return Verdict(False, 1.0, "")
        id_to_province = None if world is not None else {prov["id"]: prov for prov in map_data.values()}
        accepted, reason = ai_opinion.faction_alignment(ai_nation, sender_nation, nation_data, id_to_province, world=world)
        return Verdict(accepted, 1.0, reason)

    if action_type in war_calls.WAR_REQUESTS:
        reason = war_calls.request_block_reason(action_type, sender_nation, ai_nation, nation_data)
        if reason:
            return Verdict(False, 1.0, reason)
        if action_type == war_calls.CALL_TO_ARMS:
            world = world or ai_world.AIWorld(map_data, nation_data,
                                             {prov["id"]: prov for prov in map_data.values()},
                                             scenario_settings=scenario_settings)
            if not ai_opinion.wars_to_join(world, sender_nation, ai_nation):
                return Verdict(False, 1.0, responses["WAR_REQUEST_RECENT_PEACE"])
            return Verdict(True, 1.0, responses["AI_ACCEPT_CALL_TO_ARMS_REASON"])
        return Verdict(True, 1.0, responses["AI_ACCEPT_JOIN_WARS_REASON"])

    # Accept Military Access requests from nations fighting the same enemies as us,
    # even across faction lines, so co-belligerents can cross each other's territory.
    if action_type == "REQ_MILITARY_ACCESS":
        enemies, reason = war_actions.shared_war_access(sender_nation, ai_nation, nation_data)
        return Verdict(bool(enemies), 1.0, responses["AI_ACCEPT_ACCESS_REASON" if enemies else reason])

    # 3. Evaluate peace deals dynamically using the centralized query
    if action_type in ["PEACE_TREATY", "CEASEFIRE"]:
        # A puppet cannot settle its own wars, and there is no point agreeing
        # terms with one that cannot honour them. Structural, so no judgement
        # call and nothing to overrule.
        if not (queries.can_negotiate_peace(ai_nation, sender_nation, nation_data)
                and queries.can_negotiate_peace(sender_nation, ai_nation, nation_data)):
            return Verdict(False, 1.0, "a subject state cannot settle a war on its own authority")

        # One brain, always. The no-world path used to fall through to
        # queries.will_ai_accept_peace, which refused any demand for claims
        # outright -- so what the peace screen predicted and what the engine
        # actually decided could and did disagree in front of the player.
        if world is None:
            world = ai_world.AIWorld(map_data, nation_data,
                                     {prov["id"]: prov for prov in map_data.values()},
                                     scenario_settings=scenario_settings)

        terms = _peace_terms(nation_data, sender_nation, ai_nation, action_type, custom_msg)
        # One number decides and explains, so the sentence under the player's
        # verdict bar and the answer the engine gives cannot drift apart. The
        # confidence used to be derived from peace_appetite alone -- a quantity
        # that is only one of four the decision rests on -- so a treaty refused
        # on its terms could still be reported as a close call.
        peace = ai_opinion.peace_verdict(world, ai_nation, sender_nation, terms,
                                         scenario_settings)
        return Verdict(peace.accepted, _confidence(peace.slack), peace.reason)

    # --- NEW AI TRADE LOGIC ---
    elif action_type == "TRADE":

        pending = nation_data.get(sender_nation, {}).get("pending_diplomacy", {}).get(ai_nation, {})
        params = pending.get("parameters", {})

        # Read the terms as a deal, whatever shape they arrived in.
        #
        # This branch used to reach straight for params["give_materials"] and
        # friends. A trade the player builds has been a deal -- {"clauses": [...]}
        # -- since the deal screen replaced the four number boxes, so all four
        # of those lookups returned 0, every player-built trade netted out to
        # exactly nothing, and the AI refused it with "we give up more than we
        # gain" whatever was in it. The AI's own offers still use the flat keys,
        # which is why nobody noticed: half the traffic worked.
        agreement = deal_mod.coerce(params, sender_nation, ai_nation,
                                    kind=deal_mod.KIND_TRADE)
        # We are the AI: we take what they give, and give what they take.
        receive, give = deal_mod.resource_flows(agreement, ai_nation)

        # Wartime trades are legal for players, but AI recipients always refuse.
        # Full confidence keeps the model from overriding this preference.
        if queries.are_at_war(ai_nation, sender_nation, nation_data):
            return Verdict(False, 1.0, "we do not trade with an enemy")

        # An integrated puppet used to be barred from trading with anyone but
        # its master; that restriction is gone and subjects trade like anyone
        # else. A clause that would hand a nation over is still not something
        # the receiving side can be talked into -- a structural impossibility,
        # not a judgement call, so nothing may overrule it.
        if deal_mod.vassalizes(agreement, ai_nation):
            return Verdict(False, 1.0, "the terms are not ours to agree to")

        if world is not None:
            # Priced against our own scarcity and shaded by how much we like
            # them, replacing "accept only if we give literally nothing" -- which
            # is why no AI ever agreed to a deal a player would call fair.
            trade = ai_opinion.trade_verdict(world, ai_nation, sender_nation,
                                             agreement, scenario_settings)
            return Verdict(trade.accepted, _confidence(trade.slack), trade.reason)

        accepted = not any(give.values()) and any(receive.values())
    # ------------------------------

    return Verdict(accepted, 1.0, "")
