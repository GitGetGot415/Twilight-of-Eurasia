"""AI tuning: weights, thresholds, and limits that only map_logic/ai/ reads.

AI values that other systems also read stay in data/constants.py.
"""

# ==========================================
# STARTING GAME RULES & TIMING
# ==========================================
AI_RESEARCH_FUNDING_RATE = 0.10

# ==========================================
# AI UNIT VALUATION (map_logic/ai/ai_unit_eval.py)
# ==========================================
# Same "wounded" line, spent on repairing instead of rotating: below this share
# of health and out of combat, an AI unit repairs where it stands when it can --
# see ai_armies._repair. Matches AI_ROTATE_HEALTH_FRACTION by
# default since it is the same judgement (a unit this hurt deals reduced
# damage -- see combat_rules.health_damage_multiplier -- and is worth less in a
# fight than it would be back at full health), kept as its own constant so the
# two can be tuned apart.
AI_REPAIR_HEALTH_FRACTION = 0.4

# The same judgement made for a warship docked in peacetime at a port it can be
# repaired in (ai_armies.repair_docked_warships): sitting there already, the
# repair costs nothing but the time, but a ship at 95% is not worth it.
AI_REPAIR_ON_SITE_FRACTION = 0.8

# How many exchanges ahead the AI looks when deciding a battle is lost (see
# ai_armies.tile_is_lost), which makes construction refund the queues on a tile
# about to fall. The forecast is the shared one Manage Battle shows. Longer
# sees a slow defeat sooner but also gives up fights reinforcements could still
# have turned.
AI_RETREAT_FORECAST_TURNS = 3

# What a unit contributes, given how combat actually resolves:
#  - only a lane's front rank deals damage -- LANE_SLOTS_TYPICAL of them in an
#    ordinary one-enemy fight -- so offence is raw attack
#  - incoming damage is split across the enemy front IN THAT LANE, then each
#    subtracts its own defense flat, so a cheap high-defense body is worth far
#    more than its stats suggest
# Offense and durability each count once, measured against the mean of the
# units on offer. The weights below are relative to that.
AI_W_TRANSPORT = 1.0  # Cargo capacity and flight reach determine transport utility.
# Flat, not scaled by health: damage is divided by the number of defenders in the
# lane, so every body in the front rank thins the volley for that rank by the
# same amount whatever it is made of. A body PAST the front thins nothing at all
# -- that is what AI_RESERVE_DEPTH is for, and why this is no longer a reason to
# buy bodies without limit. Its real effect is to make cheap units better value
# per point of pain, up to the depth the tile can use.
AI_W_SOAK = 0.35
AI_W_BOMBARD = 0.6      # bombardment sits outside every lane and takes no return fire

# Floor on the damage a unit takes, as a fraction of its share of the volley.
# Without it, defense >= share divides by zero and an unkillable unit scores
# infinitely; with it, stacking defense has strong but finite returns.
AI_MIN_DAMAGE_FRACTION = 0.10

# A unit that takes ten turns to build is worth less than the same value
# arriving now. 0.5 = value scales with the square root of build time.
AI_TIME_EXPONENT = 0.5

# Turns of upkeep counted against a unit's purchase price.
AI_UPKEEP_HORIZON = 20

# Floor on how scarce a resource can get, so pricing saturates instead of
# dividing by zero when a nation has no income and no stockpile of something.
AI_MIN_RESOURCE_SLACK = 0.05

# Army composition. Targets are per frontline tile; a role at its target is
# multiplied by AI_ROLE_DIMINISH, so roles trade off against each other instead
# of being bought to a hardcoded ratio.
AI_ROLE_DIMINISH = 0.35

# How much to spend on depth versus firepower, as a ratio of resources -- NOT of
# unit counts. Only a lane's front rank fires, so the assault target is a count
# the combat rules hand us directly; bodies then get a comparable share of the
# budget, which at 1.0 means "about as much again".
#
# It has to be expressed as spend rather than as a number of units, because a
# heavy tank costs seventeen infantry. A count-based depth target quietly
# committed 90% of the budget to armour and produced an army that lost to every
# mixed composition in a round-robin under the real combat rules.
#
# 2.0 was picked by measurement under the model the lane system replaced, where
# an extra body always thinned somebody's volley and depth therefore had
# unbounded if diminishing value. It does not any more: useful line bodies are
# LANE_SLOTS_TYPICAL x frontline x (AI_RESERVE_DEPTH - 1), which at depth 2.0 is
# the same count as the assault target, and a 1:1 spend split is what that
# implies. That is a derivation, not a measurement -- the harness the old number
# came from was run offline and does not exist in tests/.
AI_LINE_SPEND_RATIO = 1.0
# Guns went from support to the only thing that reaches a reserve, and deep
# reserve stacks are the formation the lane model encourages.
AI_BOMBARD_SPEND_RATIO = 0.25
AI_AIR_SPEND_RATIO = 0.25
AI_TRANSPORT_SPEND_RATIO = 0.05
AI_MIN_ROLE_TARGET = 2.0    # even a landlocked one-province nation wants a couple of each

# A unit is ASSAULT when this much of its combat value comes from attack rather
# than from staying alive and taking up space; everything else on land is a LINE
# body. Below 0.5 on purpose: a unit that does most of its work shooting still
# has to survive to do it, so the best attackers are never pure offence.
AI_ASSAULT_OFFENSE_SHARE = 0.45
# Front-slot quality: an assault unit's score is multiplied by its combat value
# relative to the assault mean, raised to this power, and it fills its role by
# that relative combat. A battle tile seats only a few units a side, so the
# unit in the slot matters more than its price per point suggests. At 0, cost
# per point decides alone and cheap infantry wins every slot. Tuned over ten
# turns on a copy of saves/runv3: the purchase loop's ground buys went from
# under 1% armor at 0 to 17% at 1.0, 20% here and 22% at 1.5, where fuel
# rather than the score becomes the limit.
AI_SLOT_QUALITY_EXPONENT = 1.25

# Stop buying when the best remaining option is worth less than this fraction of
# the best option overall -- the AI has better uses for the resources.
AI_MARGINAL_FLOOR = 0.15

# Saving up. If the best unit the nation cannot yet afford is worth more than
# this much more than the best it can, it banks the turn's budget instead --
# but only when income after upkeep closes the gap. In war, wait only if the
# preferred unit is expected to be affordable next turn.
AI_SAVE_UP_THRESHOLD = 0.6
AI_SAVE_UP_TURNS = 4
AI_WAR_SAVE_UP_TURNS = 1

# Fallback for how hard the enemy hits when a nation is at peace and has no
# frontline to measure, expressed as a multiple of the mean buildable attack.
AI_PEACETIME_THREAT_MULTIPLIER = 3.0

# How few turns of stockpile a resource must be down to before the AI will give
# up a unit over it. AI_UPKEEP_TARGETS is a ratio of upkeep to income, which
# says nothing about whether a nation can actually pay -- and a nation losing a
# war fails it by definition, because the income is what the enemy is taking.
# France in saves/"france disbanding their tanks despite losing" was 36% over
# its materials target with 20,526 materials banked, about 25 turns of reserve,
# and scrapped a unit every turn of the invasion. Ratio says overspending;
# runway says running out. Only the second one is worth an army for.
AI_DISBAND_RUNWAY_TURNS = 8

AI_WAR_UPKEEP_MULTIPLIER = 1.5

AI_NAVY_PER_COAST_TILE = 0.5 # Warships wanted per coastal tile, as a role target

AI_MIN_COAST_FOR_NAVY = 8 # Tiles needed to justify building a navy

# Construction. Each turn the AI puts up the buildings worth the most to it
# (ai_tech_eval.building_net_value), at most this many, one per province.
AI_MAX_BUILDINGS_PER_TURN = 2
# What a building may not eat into: after paying, every resource must still
# have at least this many turns of runway (stockpile over net drain, see
# ai_construction._runway). It replaces a flat materials threshold, which was
# years of income to a small nation and loose change to a great power. Tied to
# the runway below which the AI starts giving units up, so a building never
# leaves the nation short enough to disband over it.
AI_CONSTRUCTION_RESERVE_TURNS = AI_DISBAND_RUNWAY_TURNS

AI_SURPLUS_MANPOWER_FOR_CORING = 2000 # Manpower above this triggers AI to prioritize coring uncored provinces

# Stock thresholds for the AI's two economy conversions, conscription (manpower into
# materials) and fuel conversion (materials into fuel). A conversion is wanted when the
# product is short, the source is spare, and the source stock exceeds "min". It is an
# emergency when the source stock exceeds "panic" while the product stock is below
# "panic_product", or when the source stock exceeds "emergency" on its own.
AI_RESOURCE_CONVERSIONS = {
    "conscription": {"source": "manpower", "product": "materials", "min": 5000, "panic": 10000, "panic_product": 1000, "emergency": 50000},
    "fuel": {"source": "materials", "product": "fuel", "min": 500, "panic": 5000, "panic_product": 500, "emergency": 50000},
}

# How much an economic tech's per-turn yield counts against a military tech's
# one-off improvement to the units on offer. The two are in different units --
# income per turn versus a better division -- so this is the exchange rate
# between them, and raising it makes the AI build its economy before its army.
AI_TECH_ECONOMY_WEIGHT = 1.0

# How many of the RESEARCH_SLOTS are held for a tech that unlocks a unit.
# Economic techs are repeatable and compound, so on value alone they take every
# slot forever -- true enough about this economy, and a terrible way to fight a
# war. Which military tech fills the slot still comes from the valuation.
AI_RESEARCH_MILITARY_SLOTS = 1

# How many turns of extra income an economic tech is credited with. Longer means
# more willingness to invest in industry before army.
AI_TECH_ECONOMY_HORIZON = 30.0

# How hard a tech the world has already had pulls at an AI that has not got it.
#
# get_research_multiplier only ever punished being EARLY -- it returns a flat 1.0
# for anything historical, so a family a nation is a decade behind on scored
# exactly like one it was on schedule for, and nothing anywhere pulled it back
# towards the rest of the world. Combined with repeatable economic and infantry
# lines winning on raw value forever, that is how saves/AI IS FAR BEHIND ON
# RESEARCH ends 1920 with France on infantry_type 12 and resource_refining 11
# while its factory and tank lines sit at zero.
#
# One multiplier per year overdue, so a family at level 0 -- which takes its
# distance from level 1's year and is therefore the most overdue thing on the
# board -- gets the biggest pull, and breadth follows without a separate rule
# for it. The cap stops a 1900 tech in 2010 drowning out everything else.
AI_TECH_OVERDUE_WEIGHT = 0.15
AI_TECH_OVERDUE_CAP = 20

# How many years early a tech may be and still be treated as a real option.
# Progress halves per year early, so at eight the thing already costs 256 times
# its sticker price and a nation would not finish it inside the scenario. Past
# this it sorts behind everything reachable rather than being removed, because a
# nation with nothing else available should still pick it -- but it must never
# beat an on-schedule tech, which it could when the on-schedule one happened to
# be worth exactly zero and this one was worth an epsilon.
AI_TECH_EARLY_HORIZON = 8

# How long a BUILDING gets to earn back what it cost to put up. A separate
# number from the one above, which they used to share: that one scales an
# income stream against an army, while this one is a payback period, and a
# building keeps producing long after the thirty turns a division is costed
# against. At thirty every building in the game -- including the first Basic
# Factory -- read as a loss, which is the opposite of the error it was meant
# to correct. Sixty turns is roughly when a factory upgrade breaks even.
AI_BUILDING_PAYBACK_TURNS = 60.0

# How many building levels the AI will research ahead of what it has actually
# constructed. A province can only ever queue the next item in its chain, so
# research further ahead than this buys nothing it can act on for many turns.
# One spare level keeps the pipeline full without letting it run away.
AI_MAX_BUILDING_RESEARCH_LEAD = 1
