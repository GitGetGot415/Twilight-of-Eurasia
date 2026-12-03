"""Own request identity, channel writes, and permitted timing transitions.

The existing turns field remains the canonical request age. State is derived
from that age and the action. Responses have no travelling request age.
"""

from enum import Enum
import json
import uuid

from map_logic.diplomacy.action_definitions import BILATERAL_ACTIONS


class RequestState(Enum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    AWAITING_REPLY = "awaiting_reply"
    AWAITING_REACTION = "awaiting_reaction"
    EXPIRED = "expired"


def request_state(record):
    age = record.get("turns", 0)
    if age == 0:
        return RequestState.SCHEDULED if record.get("timer", 0) > 0 else RequestState.DRAFT
    if record.get("action") in BILATERAL_ACTIONS:
        return RequestState.AWAITING_REPLY if age == 1 else RequestState.EXPIRED
    return RequestState.AWAITING_REACTION


def put_request(nation_data, sender, target, action, **extra):
    """Replace one outgoing channel with a fresh identity, independent of replies."""
    channel = nation_data.setdefault(sender, {}).setdefault("pending_diplomacy", {})
    return put_request_in_channel(channel, target, action, **extra)


def put_request_in_channel(channel, target, action, **extra):
    """Support callers which already hold the canonical outgoing channel."""
    record = {"action": action, "turns": 0, "timer": 0, "request_id": uuid.uuid4().hex}
    record.update(extra)
    channel[target] = record
    return record


def remove_request(pending, target, *, request_id=None):
    record = pending.get(target)
    if target not in pending:
        return False
    if request_id is not None and record.get("request_id") != request_id:
        return False
    del pending[target]
    return True


def advance_request(record):
    """Advance at the existing pass boundary without changing processing order."""
    if record.get("timer", 0) > 0:
        raise ValueError("A scheduled request must finish its timer before delivery.")
    record["turns"] = record.get("turns", 0) + 1
    return request_state(record)


def tick_schedule(record):
    """Return true on the existing scheduled execution turn."""
    if record.get("timer", 0) <= 0:
        return True
    record["timer"] -= 1
    return record["timer"] <= 0


def put_response(nation_data, recipient, sender, verdict, action, **extra):
    """Bind an answer to the current request without creating a travelling reply."""
    request = nation_data.get(sender, {}).get("pending_diplomacy", {}).get(recipient, {})
    record = {"verdict": verdict, "action": action, "message": "",
              "request_id": request.get("request_id")}
    record.update(extra)
    nation_data.setdefault(recipient, {}).setdefault("diplo_responses", {})[sender] = record
    return record


def remove_response(responses, sender):
    if sender not in responses:
        return False
    del responses[sender]
    return True


def response_matches_request(response, request):
    """A cancelled request's response cannot resolve its replacement."""
    reference = response.get("request_id")
    if reference is None:
        # Only the older-data adapter supplies this marker. Network input strips it.
        return response.get("legacy_unmatched", False)
    return (request is not None and reference == request.get("request_id")
            and response.get("action") == request.get("action"))


def answer_ratification(nation_data, member, verdict, *, treaty_id=None):
    request = nation_data.get(member, {}).get("pending_ratification")
    if not isinstance(request, dict):
        return False
    if treaty_id is not None and treaty_id != request.get("treaty_id"):
        raise ValueError("That ratification refers to an expired treaty.")
    if verdict is None:
        request.pop("verdict", None)
    else:
        request["verdict"] = verdict
    return True


def normalize_diplomatic_request(entry, sender, target):
    """Give older requests reproducible identities without gameplay randomness."""
    if not isinstance(entry, dict):
        raise ValueError("A diplomatic request must be a record.")
    identity = entry.get("request_id")
    if identity is None:
        payload = json.dumps([sender, target, entry], sort_keys=True, separators=(",", ":"))
        entry["request_id"] = uuid.uuid5(uuid.NAMESPACE_URL, "gd5:diplomacy:" + payload).hex
    elif not isinstance(identity, str) or not identity or len(identity) > 128:
        raise ValueError("A diplomatic request_id must be a nonempty string of at most 128 characters.")
    return entry


def normalize_diplomatic_records(nation_data):
    """Normalize both channels after loading requests, preserving unknown fields."""
    for sender, country in nation_data.items():
        if not isinstance(country, dict):
            continue
        pending = country.get("pending_diplomacy", {})
        for target, entry in list(pending.items()):
            pending[target] = normalize_diplomatic_request(entry, sender, target)
    for recipient, country in nation_data.items():
        if not isinstance(country, dict):
            continue
        for sender, response in country.get("diplo_responses", {}).items():
            if not isinstance(response, dict) or "request_id" in response:
                continue
            request = nation_data.get(sender, {}).get("pending_diplomacy", {}).get(recipient, {})
            if isinstance(request, dict) and request.get("action") == response.get("action"):
                response["request_id"] = request["request_id"]
            else:
                # Older saves could contain standalone responses with copied terms.
                response["legacy_unmatched"] = True
    for signatory, country in nation_data.items():
        if not isinstance(country, dict):
            continue
        treaty = country.get("pending_treaty")
        if not isinstance(treaty, dict):
            continue
        if not treaty.get("treaty_id"):
            payload = json.dumps([signatory, treaty], sort_keys=True, separators=(",", ":"))
            treaty["treaty_id"] = uuid.uuid5(uuid.NAMESPACE_URL, "gd5:ratification:" + payload).hex
        for member in treaty.get("awaiting", []):
            request = nation_data.get(member, {}).get("pending_ratification")
            if isinstance(request, dict):
                request.setdefault("treaty_id", treaty["treaty_id"])
    return nation_data


def normalize_diplomacy_channels(nation_data):
    """Give every country its diplomatic channels and identify their records."""
    for country in nation_data.values():
        country.setdefault("at_war_with", [])
        country.setdefault("guarantees", [])
        country.setdefault("military_attaches", [])
        country.setdefault("pending_diplomacy", {})
        country.setdefault("diplo_responses", {})
    return normalize_diplomatic_records(nation_data)


