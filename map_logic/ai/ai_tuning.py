"""AI tuning: weights, thresholds, and limits that only map_logic/ai/ reads.

AI values that other systems also read stay in data/constants.py.
"""

# ==========================================
# AI UNIT VALUATION (map_logic/ai/ai_unit_eval.py)
# ==========================================
# What a unit contributes, given how combat actually resolves:
#  - only a battle's front line deals damage -- COMBAT_WIDTH of them in an
#    ordinary battle -- so offence is raw attack
#  - incoming damage is split across the enemy front line, then each
#    subtracts its own defense flat, so a cheap high-defense body is worth far
#    more than its stats suggest
# Offense and durability each count once, measured against the mean of the
# units on offer. The weights below are relative to that.
# Flat, not scaled by health: damage is divided by the number of units in the
# enemy front line, so every body in the front line thins the volley for that line by the
# same amount whatever it is made of. A body PAST the front thins nothing at all
# -- that is what AI_RESERVE_DEPTH is for, and why this is no longer a reason to
# buy bodies without limit. Its real effect is to make cheap units better value
# per point of pain, up to the depth the tile can use.
AI_W_SOAK = 0.35
AI_W_BOMBARD = 0.6      # bombardment reaches past the front line and takes no return fire

# Floor on the damage a unit takes, as a fraction of its share of the volley.
# Without it, defense >= share divides by zero and an unkillable unit scores
# infinitely; with it, stacking defense has strong but finite returns.
AI_MIN_DAMAGE_FRACTION = 0.10

# What one point of manpower costs a unit, in production points
# (ai_unit_eval.unit_pain).
AI_MANPOWER_PRICE = 1.0

# Days of military factory output the role targets divide up
# (ai_unit_eval.spending_budget).
AI_PRODUCTION_HORIZON_DAYS = 90

# Army composition. Targets are per frontline tile; a role at its target is
# multiplied by AI_ROLE_DIMINISH, so roles trade off against each other instead
# of being bought to a hardcoded ratio.
AI_ROLE_DIMINISH = 0.35

# How much to spend on depth versus firepower, as a ratio of resources -- NOT of
# unit counts. Only a battle's front line fires, so the assault target is a count
# the combat rules hand us directly; bodies then get a comparable share of the
# budget, which at 1.0 means "about as much again".
#
# It has to be expressed as spend rather than as a number of units, because a
# heavy tank costs seventeen infantry. A count-based depth target quietly
# committed 90% of the budget to armour and produced an army that lost to every
# mixed composition in a round-robin under the real combat rules.
#
# 2.0 was picked by measurement under the model front lines replaced, where
# an extra body always thinned somebody's volley and depth therefore had
# unbounded if diminishing value. It does not any more: useful line bodies are
# COMBAT_WIDTH x frontline x (AI_RESERVE_DEPTH - 1), which at depth 2.0 is
# the same count as the assault target, and a 1:1 spend split is what that
# implies. That is a derivation, not a measurement -- the harness the old number
# came from was run offline and does not exist in tests/.
AI_LINE_SPEND_RATIO = 1.0
# Guns went from support to the only thing that reaches a reserve, and deep
# reserve stacks are the formation front lines encourage.
AI_BOMBARD_SPEND_RATIO = 0.25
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

# Fallback for how hard the enemy hits when a nation is at peace and has no
# frontline to measure, expressed as a multiple of the mean buildable attack.
AI_PEACETIME_THREAT_MULTIPLIER = 3.0

AI_NAVY_PER_COAST_TILE = 0.5 # Warships wanted per coastal tile, as a role target
# The naval target is also capped at what this share of the production budget
# buys, as the land roles are capped by theirs. Without it a long coast asked
# for more warships than the budget pays for, and once the army met its targets
# warships took nearly every military factory.
AI_NAVAL_SPEND_SHARE = 0.2

AI_MIN_COAST_FOR_NAVY = 8 # Tiles needed to justify building a navy

AI_SURPLUS_MANPOWER_FOR_CORING = 2000 # Manpower above this triggers AI to prioritize coring uncored provinces

# ==========================================
# AI ECONOMY (map_logic/ai/ai_construction.py)
# ==========================================
# At peace the AI builds civilian factories while they are less than this share
# of all its factories, and military factories after. At war it builds only
# military factories.
AI_CIVILIAN_FACTORY_SHARE = 0.6

# How many units the AI's shopping list holds when it splits its military
# factories between production lines.
AI_PRODUCTION_PICKS = 20
# The share of its military factories the AI may move between production lines
# in one turn; free factories are handed out at once. The shopping list can
# change a lot from one turn to the next, and moving every factory each time
# kept the lines at low efficiency, so nothing got made.
AI_FACTORY_MOVE_SHARE = 0.2

# Equipment the AI keeps in the stockpile for reinforcement rather than
# deploying, per unit of that type it already fields.
AI_REINFORCEMENT_RESERVE = 0.1

# Conscription at war, from how many days of full manpower income the bank
# holds: all of it is kept up to AI_MANPOWER_BANK_LOW_DAYS, and from there less
# and less, down to AI_MIN_CONSCRIPTION at AI_MANPOWER_BANK_HIGH_DAYS, for the
# damage bonus. Spending faster than the kept income shrinks the bank, which
# raises conscription again. At peace the AI keeps all of it.
AI_MANPOWER_BANK_LOW_DAYS = 30
AI_MANPOWER_BANK_HIGH_DAYS = 180
AI_MIN_CONSCRIPTION = 0.1

# How many of the RESEARCH_SLOTS are held for a tech that unlocks a unit.
# Which military tech fills the slot still comes from the valuation.
AI_RESEARCH_MILITARY_SLOTS = 1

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
