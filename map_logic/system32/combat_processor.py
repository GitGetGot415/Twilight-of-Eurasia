from data.state_access import world_for
import data.constants as c
from data import queries
from map_logic.system32 import combat_rules, unit_events
from map_logic.territory import ownership
import random # Imported for the random tiebreaker
from collections import namedtuple

#: What one head-on clash left behind. `survivors1`/`survivors2` are everyone
#: still alive on each side, which is what tells a caller who died; `fought` is
#: the id()s of the units that were actually in the battle. The two differ
#: whenever somebody crossed the same edge without a war of their own.
MeetingResult = namedtuple("MeetingResult", "survivors1 survivors2 fought")

#: Losing a share of its maximum health costs a unit ORG_LOSS_PER_HEALTH times
#: that share of its organization (c.MAX_ORG), so a unit breaks after losing a
#: third of its health in one fight (see hour_processor).
ORG_LOSS_PER_HEALTH = 3.0


def lose_org(unit, health_loss):
    """Take the organization that losing health_loss costs."""
    if health_loss <= 0:
        return
    max_health = unit.get("max_health") or c.DEFAULT_UNIT_HP
    org = unit.get("org", c.MAX_ORG) - health_loss / max_health * ORG_LOSS_PER_HEALTH * c.MAX_ORG
    unit["org"] = max(0.0, org)


def apply_group_damage(total_atk, target_units, defense_bonus_fn=None, *, sources=None, tile=None, nation_data=None,
                       scale=1.0):
    """Distributes attack after health-scaled unit defense and flat bonuses.

    Fortification defense is a property of the tile, not the individual unit,
    so it must not be reduced when a unit is wounded.  The callback remains
    generic because it is also useful for other tile-wide defensive effects.

    `scale` is the share of a day the fight lasted: defense is taken off a
    whole day's attack, and the damage left is then scaled, so an hour of
    fighting does a twenty-fourth of a day's damage.
    """
    if not target_units: return
    # Simple distribution: Divide total attack by number of units
    damage_per_unit = total_atk / len(target_units)

    for u in target_units:
        defense_bonus = defense_bonus_fn(u) if defense_bonus_fn else 0
        actual_dmg = combat_rules.damage_after_defense(u, damage_per_unit, nation_data, defense_bonus) * scale

        lose_org(u, queries.apply_unit_health_loss(u, actual_dmg, sources=sources, tile=tile))

def process_bombardments(context):
    """Resolves artillery fire on nearby tiles.

    Runs before movement, so a unit that walks away this turn still eats the
    shells first. Bombarding units hold position (they carry a BOMBARD order
    instead of a MOVE one) and take no return fire.
    """
    world_state = world_for(context)
    # Collect every barrage before resolving any of them so the damage is
    # simultaneous - two guns shelling each other's tiles both get to fire.
    barrages = {}
    firing_units = []

    for province in world_state.map_data.values():
        for unit in province.get("units", []):
            if queries.is_air_unit(unit, context=context):
                continue
            order = unit.get("order")
            if not isinstance(order, dict) or order.get("type") != "BOMBARD":
                continue

            target_id = order.get("target_id")
            u_type = unit.get("type", "")
            bomb_range = queries.get_bombardment_range(u_type, context=context)

            # A field gun has nothing to stand on out at sea. Asked of the unit
            # rather than the tile because shore bombardment is a real order --
            # Battleships, Dreadnoughts and Carriers are all in
            # c.BOMBARDMENT_UNITS and fire from the water by design.
            afloat = (queries.is_water_province(province)
                      and not (unit.get("naval_unit") or queries.is_naval_unit(u_type, context=context)))

            # Drop the order if the gun can no longer make the shot
            if (bomb_range <= 0 or afloat
                    or target_id not in queries.get_bombardment_targets(province, world_state.id_to_province, bomb_range)):
                unit["order"] = {"type": "MOVE", "path": []}
                continue

            barrages.setdefault(target_id, {}).setdefault(unit["owner"], []).append(unit)
            firing_units.append(unit)

    if not firing_units:
        return

    for target_id, guns_by_owner in barrages.items():
        target_prov = world_state.id_to_province.get(target_id)
        if not target_prov: continue

        for owner, guns in guns_by_owner.items():
            # A land artillery order against an enemy fort damages the fort
            # itself, even when the tile currently has no units to hit.  Each
            # artillery unit has its own BOMBARD order, so each one can remove
            # one level; damage stops naturally at level 0.
            target_owner = target_prov.get("owner")
            fort_hits = 0
            if (target_owner and queries.are_at_war(owner, target_owner,
                                                     world_state.nation_data)):
                fort_hits = sum(
                    not (gun.get("naval_unit")
                         or queries.is_naval_unit(gun.get("type", ""), context=context))
                    for gun in guns
                )

            targets = [u for u in target_prov.get("units", [])
                       if queries.are_at_war(owner, u.get("owner"), world_state.nation_data)]
            if not targets:
                # A valid bombardment can hit an empty fort tile, so apply its
                # fort damage even when there are no enemy units to receive
                # the volley.
                for _ in range(fort_hits):
                    queries.damage_fort(
                        target_prov, world_state.nation_data, world_state.map_data, context=context)
                continue

            # Every gun that aimed here contributes; unlike a stack fight this
            # isn't capped by combat width, since each shot was ordered by hand.
            # "bombard_attack" is a separate stat from melee "attack" (falls
            # back to attack for any family that doesn't define it).
            for hit_targets, total_atk, sources in combat_rules.damage_shots(
                    guns, targets, nation_data=world_state.nation_data, attack_field="bombard_attack",
                    with_sources=True, province=target_prov):
                apply_group_damage(
                    total_atk, hit_targets,
                    lambda unit, province=target_prov: queries.get_fort_defense_bonus(
                        province, unit, world_state.nation_data, combat_active=True),
                    sources=sources, tile=target_id, nation_data=world_state.nation_data)

            # Resolve the fort damage after this volley has been calculated so
            # the fort's current level protects against the shells that hit it.
            for _ in range(fort_hits):
                queries.damage_fort(
                    target_prov, world_state.nation_data, world_state.map_data, context=context)

    # Clear the casualties out before movement and combat run
    for province in world_state.map_data.values():
        if province.get("units"):
            province["units"] = [u for u in province["units"] if u.get("health", 0) > 0]

    # Guns stay put; the order has to be reissued next turn
    for unit in firing_units:
        unit["order"] = {"type": "MOVE", "path": []}

def resolve_meeting_volley(prov1, prov2, units1, units2, nation_data):
    """Apply a single simultaneous crossing volley to the supplied units."""
    queries.prepare_aircraft_for_ground_combat(units1, nation_data, units2,
                                             on_land=not queries.is_water_province(prov1), context=nation_data)
    queries.prepare_aircraft_for_ground_combat(units2, nation_data, units1,
                                             on_land=not queries.is_water_province(prov2), context=nation_data)
    # The narrower endpoint limits the fight, regardless of travel direction.
    battle = combat_rules.build_battle(
        [units1, units2], nation_data,
        width=combat_rules.meeting_combat_width(prov1, prov2),
        grounded_sides={index for index, province in enumerate((prov1, prov2))
                        if not queries.is_water_province(province)},
        # Each side is still in its own province, so that is where it fights.
        tiles=(prov1, prov2))

    # Front *and* reserve. `fought` is what stops a unit here, and a reserve that
    # walked on through the tile its own army is fighting over would be absurd --
    # it is in the battle, it just is not in the front rank of it.
    fought = {id(u)
              for lane in battle.lanes
              for side in (lane.a, lane.b)
              for u in side.front + side.reserve}

    # Unpack Convoys Caught in Land Engagements -- only those in the fight, and
    # only the ones actually standing on land. Each side is still in its own
    # province here, so that is the tile that decides it. The old test asked
    # whether *either* end of the swap was land, which unpacked a convoy at sea
    # whenever the enemy came from the shore: that is how three loaded divisions
    # became land units floating in the middle of province 620 in
    # saves/HOW DO YOU LAUNCH ARTILLERY FROM THE OCEAN, from where one of them
    # went on to shell Spain. process_combat has always read it this way.
    for side_units, side_prov in ((units1, prov1), (units2, prov2)):
        if queries.is_water_province(side_prov):
            continue
        for u in side_units:
            if id(u) in fought and u.get("type", "").startswith("Convoy"):
                queries.revert_transport(u, context=nation_data)

    # Measured before any of it lands, so the exchange is simultaneous.
    for targets, total_atk, sources in combat_rules.exchange(battle, nation_data, with_sources=True):
        apply_group_damage(total_atk, targets, sources=sources, nation_data=nation_data)

    surviving_units1 = [u for u in units1 if u.get("health", 0) > 0]
    surviving_units2 = [u for u in units2 if u.get("health", 0) > 0]
    return MeetingResult(surviving_units1, surviving_units2, fought)


def process_combat(context, scale=1.0):
    """Fights everyone sharing a province, lane by lane, for `scale` of a day.

    The tile splits into duels -- one per pair of hostile powers standing on it
    -- and terrain-adjusted combat-width front slots are divided among them.
    Each side of a lane fires the attack of its front rank, split across the
    *opposing front rank in that lane* and nothing else. Damage never crosses a
    lane boundary, so an ally fighting its own enemy beside you takes none of
    your fire and none of your enemy's.

    Units past a lane's allowance are in reserve: they deal no damage and take
    none. Depth stopped being a way to thin somebody else's volley -- the
    divisor is the front, not the stack -- and became a queue of replacements
    for the units in front of them. Bombardment is what reaches them.

    A nation on the tile with nobody to fight -- passing through on military
    access, or at war with somebody who is not standing here -- takes no part.
    Not just no damage: its convoys stay loaded, its orders survive, and its
    ships are not scuttled by other people's war.
    """
    world_state = world_for(context)
    for province in world_state.map_data.values():
        units = province.get("units", [])
        if not queries.is_province_in_active_combat(province, world_state.nation_data):
            continue

        is_land = not queries.is_water_province(province)
        unit_events.set_locations(province, units)

        queries.prepare_aircraft_for_ground_combat(units, world_state.nation_data, on_land=is_land, context=context)

        battle = combat_rules.build_battle(
            [units], world_state.nation_data, terrain=province.get("terrain"), tiles=(province,))
        fighters = set(battle.engaged)

        # Unpack Convoys Caught on Land -- only the ones in the battle.
        if is_land:
            for u in units:
                if queries.get_unit_combat_owner(u) in fighters and u.get("type", "").startswith("Convoy"):
                    queries.revert_transport(u, context=context)

        # Every volley is measured before any of it lands, so the fight is
        # simultaneous: a nation wiped out this turn still fires this turn, and
        # nobody's share depends on who happened to be resolved first.
        for targets, total_atk, sources in combat_rules.exchange(
                battle, world_state.nation_data, with_sources=True):
            apply_group_damage(
                total_atk,
                targets,
                lambda unit, province=province: queries.get_fort_defense_bonus(
                    province, unit, world_state.nation_data, combat_active=True),
                sources=sources, tile=province["id"],
                nation_data=world_state.nation_data, scale=scale)

        # Remove dead units (HP <= 0) BEFORE checking if we should wipe paths
        surviving_units = [u for u in units if u.get("health", 0) > 0]
        province["units"] = surviving_units

        # Wipe queues and destroy misplaced naval units ONLY if combat is still ongoing
        if battle.lanes:
            # Pinned by its OWN enemies, not by anyone else's. The tile-wide test
            # that used to sit here froze a bystander in place because two other
            # countries were shooting at each other around it. Read after the
            # dead are cleared, so a side that wiped its enemy out is free again.
            still_fighting = {
                owner for owner in fighters
                if queries.is_nation_in_combat_here(owner, province, world_state.nation_data)
            }

            for u in surviving_units:
                if queries.get_unit_combat_owner(u) not in fighters:
                    continue

                if queries.get_unit_combat_owner(u) in still_fighting:
                    if "order" in u and "path" in u["order"]:
                        u["order"]["path"] = []

                # Immediately destroy warships caught in land combat
                if is_land and queries.is_warship(u.get("type", ""), context=context):
                    u["health"] = 0

            # Filter dead ships out
            province["units"] = [u for u in surviving_units if u.get("health", 0) > 0]

def check_for_post_combat_captures(context):
    """Assigns province ownership to units standing in an undefended enemy province."""
    world_state = world_for(context)
    for province in world_state.map_data.values():
        if queries.is_water_province(province) or not province.get("units"):
            continue
        current_owner = province.get("owner", "Unclaimed")
        turn_start_owner = province.get("_turn_start_owner", current_owner)
        # Nothing can change hands where only the unchanged owner stands.
        if current_owner == turn_start_owner and all(
                queries.get_unit_combat_owner(unit) == current_owner for unit in province["units"]):
            continue
        units = [unit for unit in province.get("units", []) if not queries.is_air_unit(unit, context=context)]
        if not units:
            continue

        # Get a list of unique owners of units currently in the tile
        unit_owners = list(set(queries.get_unit_combat_owner(u) for u in units))

        # If the original owner of the tile (from the start of the turn) is STILL HERE,
        # they automatically retain (or regain) ownership, regardless of HP.
        if turn_start_owner in unit_owners:
            if current_owner != turn_start_owner:
                ownership.conquer_province(context, province, turn_start_owner)
            continue

        # Ensure capturer is legally allowed to take the tile
        # You can't steal land from someone you are at peace with! A tile that
        # changed hands THIS TURN is judged against both the owner it started
        # the turn with and the owner it has now, so neither claim is lost to
        # order-of-execution in movement processing. Reading only the turn-start
        # owner -- which is what this used to do -- threw away the second half:
        # in saves/GERMAN TANK IN YUGOSLAVIA BUT NOT TAKEN, Yugoslavia retook
        # province 818 from Italy during movement, so the German tank that then
        # killed the garrison was judged against Italy, an ally, and could not
        # take a tile it had just cleared of every defender.
        claim_owners = {current_owner, turn_start_owner}
        valid_capturer_units = [
            u for u in units
            if any(o in c.OWNERLESS_OWNERS
                   or queries.are_at_war(queries.get_unit_combat_owner(u), o, world_state.nation_data)
                   for o in claim_owners)
        ]

        if not valid_capturer_units:
            continue # No one here is legally allowed to capture the tile

        # Use the same health/attack/speed ranking that combat bubbles use.
        top_nations = queries.rank_combat_nations_by_health(valid_capturer_units)

        capturer = None

        # If one clear winner, they take it
        if len(top_nations) == 1:
            capturer = top_nations[0]
        # If there's a tie, run through the tiebreaker cascade
        elif len(top_nations) > 1:
            # Tiebreaker 3: Let fate decide, or bounce.
            if queries.get_scenario_flag("bounce_tiebreaker", c.DEFAULT_BOUNCE_TIEBREAKER, world_state.scenario_settings):
                capturer = None

                # Bounce all valid capturer units back to where they came from
                for u in valid_capturer_units:
                    if "_previous_province_id" in u:
                        prev_prov_id = u.pop("_previous_province_id")
                        prev_prov = world_state.id_to_province.get(prev_prov_id)
                        if prev_prov:
                            if u in units:
                                units.remove(u)
                                province["units"].remove(u)
                            u["_current_province_id"] = prev_prov_id
                            if u not in prev_prov.get("units", []):
                                prev_prov.setdefault("units", []).append(u)
                            if "order" in u and "path" in u["order"]:
                                u["order"]["path"] = []
            else:
                capturer = random.choice(top_nations)

        # Finalize Capture Logic
        if capturer:
            if capturer != current_owner:
                # faction core transfer stuff
                true_owner = queries.get_faction_core_transfer_target(capturer, province, world_state.nation_data)
                ownership.conquer_province(context, province, true_owner)

            # Scuttle ships if an enemy takes the tile they are on
            is_land = not queries.is_water_province(province)
            if is_land:
                for u in units:
                    if queries.is_warship(u.get("type", ""), context=context):
                        # Use capturer instead of true_owner here so ships are correctly scuttled even if core transferred
                        if queries.is_hostile_territory(capturer, u["owner"], world_state.nation_data):
                            u["health"] = 0
                province["units"] = [u for u in province["units"] if u.get("health", 0) > 0]
        else:
            # If no capturer (e.g., bounce tiebreaker triggered), revert any order-of-execution captures
            if current_owner != turn_start_owner:
                ownership.conquer_province(context, province, turn_start_owner)
