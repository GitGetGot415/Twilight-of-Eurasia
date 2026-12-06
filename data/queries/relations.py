"""Relation scores and their colors."""

import data.constants as c
from data.queries.diplomacy import are_at_war, get_enemies
from data.queries.factions import are_in_same_faction

COLOR_REL_MAX_POS = (100, 100, 200) # Light blue at 200
COLOR_REL_POS = (0, 255, 0)         # Green at 100
COLOR_REL_NEU = (255, 255, 255)     # White at 0
COLOR_REL_NEG = (255, 0, 0)         # Red at -100
COLOR_REL_MAX_NEG = (150, 0, 0)     # Very dark red at -200




def _count_disputed_provinces(nation_a, nation_b, id_to_province):
    """Provinces either country owns that the other has a core on."""
    other = {nation_a: nation_b, nation_b: nation_a}
    return sum(1 for province in id_to_province.values()
               if other.get(province.get("owner")) in province.get("cores", []))


def get_relation_score(nation_a, nation_b, nation_data, id_to_province=None, *, disputes=None):
    """A's opinion of B. disputes, the count of disputed provinces, is counted
    from id_to_province when given."""
    if nation_a == nation_b:
        return 0
    if id_to_province:
        disputes = _count_disputed_provinces(nation_a, nation_b, id_to_province)
    return _relation_score(nation_a, nation_b, nation_data, disputes)


def get_mutual_relation_breakdowns(nation_a, nation_b, nation_data, id_to_province):
    """Return the factors for A's opinion of B, then B's opinion of A."""
    if nation_a == nation_b:
        return (), ()
    disputes = _count_disputed_provinces(nation_a, nation_b, id_to_province)
    return (tuple(_relation_factors(nation_a, nation_b, nation_data, disputes)),
            tuple(_relation_factors(nation_b, nation_a, nation_data, disputes)))


def get_relation_scores_from(viewpoint, nations, nation_data, id_to_province=None):
    """One country's opinions of several others, counting disputes in one map scan."""
    disputes = dict.fromkeys(nations, 0)
    if id_to_province:
        for prov in id_to_province.values():
            owner = prov.get("owner")
            if owner == viewpoint:
                for core in set(prov.get("cores", [])):
                    if core in disputes:
                        disputes[core] += 1
            elif owner in disputes and viewpoint in prov.get("cores", []):
                disputes[owner] += 1

    return {nation: 0 if nation == viewpoint else _relation_score(viewpoint, nation, nation_data, count)
            for nation, count in disputes.items()}


def _relation_score(nation_a, nation_b, nation_data, disputes):
    return sum(value for _, value, _ in _relation_factors(nation_a, nation_b, nation_data, disputes))


def _relation_factors(nation_a, nation_b, nation_data, disputes):
    """Yield each rule's name, contribution, and any details for display."""
    if are_at_war(nation_a, nation_b, nation_data):
        yield "war", c.REL_MOD_AT_WAR, None
    elif are_in_same_faction(nation_a, nation_b, nation_data):
        yield "faction", c.REL_MOD_IN_FACTION, None

    enemies_a = set(get_enemies(nation_a, nation_data))
    enemies_b = set(get_enemies(nation_b, nation_data))
    if enemies_a & enemies_b:
        yield "shared_enemy", c.REL_MOD_COMMON_ENEMY, None

    master_a = nation_data.get(nation_a, {}).get("master", "")
    master_b = nation_data.get(nation_b, {}).get("master", "")
    if master_b == nation_a:
        yield "overlord", c.REL_MOD_MASTER_OF, None
    elif master_a == nation_b:
        yield "subject", c.REL_MOD_PUPPET_OF, None

    if disputes:
        penalty = min(abs(c.REL_MOD_MAX_DISPUTE_PENALTY), disputes * abs(c.REL_MOD_PER_DISPUTE))
        yield "disputes", -penalty, disputes

    temp_mods = nation_data.get(nation_a, {}).get("temp_modifiers", {}).get(nation_b, {})
    for name, entry in temp_mods.items():
        yield "temporary", modifier_value(entry), (name, entry)


# A relation modifier is stored either as a bare number -- the common case --
# or as a dict carrying how fast it fades and how long it lasts:
#
#     -40                                              fades MODIFIER_DECAY a month
#     {"value": -40, "decay": 0, "days": 900, ...}     durable: 900 days, no fade
#
# It fades a little every day (actions.tick_day), so its value is a float.
#
# Nothing migrates in place. An int keeps behaving exactly as it always has, for
# as long as it exists, and a mixed dict is fine. Grudges that actually last are
# what make a betrayal cost something later.
#: How much a modifier fades toward zero in a month (30 days) unless it says otherwise.
MODIFIER_DECAY = 2


def modifier_exact_value(entry):
    """The modifier's value with the fraction it has faded so far."""
    raw = entry.get("value", 0) if isinstance(entry, dict) else entry
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def modifier_value(entry):
    """The score contribution of a modifier, in either storage form."""
    return round(modifier_exact_value(entry))


def modifier_decay(entry):
    """How much this modifier fades toward zero in a month. 0 means never."""
    if isinstance(entry, dict):
        try:
            return max(0, int(entry.get("decay", MODIFIER_DECAY)))
        except (TypeError, ValueError):
            return MODIFIER_DECAY
    return MODIFIER_DECAY


def modifier_days(entry):
    """Days left before it expires outright, or None for no expiry."""
    if isinstance(entry, dict) and entry.get("days") is not None:
        try:
            return int(entry["days"])
        except (TypeError, ValueError):
            return None
    return None


def add_temporary_modifier(nation_a, nation_b, mod_name, value, nation_data,
                           decay=MODIFIER_DECAY, days=None, reason=""):
    """Adds or updates a temporary relation modifier. General opinions stack."""
    if nation_a not in nation_data: return
    mods = nation_data.setdefault(nation_a, {}).setdefault("temp_modifiers", {}).setdefault(nation_b, {})

    if mod_name == "general":
        value = modifier_exact_value(mods.get("general", 0)) + value

    if decay == MODIFIER_DECAY and days is None and not reason:
        # Plain form for a plain modifier, so saves stay readable.
        mods[mod_name] = value
    else:
        mods[mod_name] = {"value": value, "decay": decay, "days": days, "reason": reason}


def lerp_color(c1, c2, t):
    """Linearly interpolates between two RGB color tuples by factor t (0.0-1.0)."""
    return (int(c1[0] + (c2[0] - c1[0]) * t),
            int(c1[1] + (c2[1] - c1[1]) * t),
            int(c1[2] + (c2[2] - c1[2]) * t))


def get_relation_color(score):
    """Returns a dynamic color mapped to the relation score (-200 to 200)."""
    score = max(-200, min(200, score))

    if score > 100:
        return lerp_color(COLOR_REL_POS, COLOR_REL_MAX_POS, (score - 100) / 100.0)
    elif score > 0:
        return lerp_color(COLOR_REL_NEU, COLOR_REL_POS, score / 100.0)
    elif score < -100:
        return lerp_color(COLOR_REL_NEG, COLOR_REL_MAX_NEG, (-score - 100) / 100.0)
    elif score < 0:
        return lerp_color(COLOR_REL_NEU, COLOR_REL_NEG, -score / 100.0)
        
    return COLOR_REL_NEU
