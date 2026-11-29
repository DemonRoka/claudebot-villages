"""The hunger and «days of food» thresholds in one place (stage В of docs/audit-2026-11-28-code.md, 28.11.2026).

The lowest layer of the project: no imports at all. Every threshold keeps the VALUE it had in its module — nothing was
unified; what changed is only that each now has a name here that says what it is for, so a difference between two
modules that look alike shows up in this one file. Equal values with different names are different questions on purpose
(or a candidate for the owner's decision: the table is in the stage В report, docs/audit-2026-11-28-code.md §3).

Two scales of «hungry»:
  SAT_* ........ a SHARE of the mod's satiety (sat / satMax, satMax 1500): 0.45 is «under 45 % of a full belly»;
  SAT_ABS_* .... the same satiety in the mod's own units (0..1500), where one module keeps it that way.
«Days of food» (FOOD_DAYS_*): the village's stock of food in days for its residents (foodbudget.py's «days»).
"""

# ---- satiety shares (moved here from lifetree.py, which re-exports them under the same names) ----
SAT_EAT = 0.45          # its own food is eaten from here (the mod's own eating starts under a third, a piece at a time)
SAT_FEED = 0.30         # the whole subtree: the store, the neighbours, what grows, fish, game
SAT_STARVING = 0.15     # breaks off the soul's order (with food at hand); a trek turns back
SAT_LAST = 0.05         # the last chance: breaks off anything but its things after death
SAT_TRAVEL = 0.25       # a long way without food does not begin under this
SAT_ALARM, SAT_ALARM_OFF, SAT_DYING = 0.20, 0.40, 0.02     # the elder hears «голодает» / again after eating / «умирает»
SAT_GIVE = 0.33         # a neighbour this hungry with nothing of its own is fed by one near (routine.feed_hungry)
SAT_LOOT_EAT = 0.10     # its things after death wait while it starves with food in the bag (deathloot)
SAT_HANDS = 0.60        # idle hands look for food under this
SAT_FAR_SEARCH = 0.15   # the search farther afield (Е11) only above this: the way there must be walkable

# ---- satiety shares used by one module each (the value was written there; the name now says what it is) ----
SAT_MOD_MEAL_FROM = 0.45    # eating.HUNGRY: Hunger.cs MealFrom — the share the BODY used to eat from, before the agent decided
                            # (a mirror of the mod's constant; equal to SAT_EAT today, but the mod's number, not lifetree's)
SAT_LEAVE_WORK = 0.30       # levelwork.HUNGRY, oredeep.HUNGRY: under this the body is let go from the dig to eat / comes up the
                            # stair (equal to SAT_FEED today)

# ---- satiety in the mod's units (0..SAT_ABS_MAX) ----
SAT_ABS_MAX = 1500          # a full belly (the mod's satMax, and the default when the state has none)
SAT_ABS_VEIN_MEAL = round(SAT_LEAVE_WORK * SAT_ABS_MAX)   # veinjob.HUNGRY = 450: under this a vein trip ends with a meal —
                            # the same 30 % as any other dig lets the body go to eat (was 400 ≈ 27 %, owner's decision 28.11)

# ---- days of food ----
FOOD_DAYS_ALARM = 3         # foodbudget.ALARM_DAYS: the alarm (the steward's agent, the overseer); routine.FOOD_FAR_DAYS
                            # (the steward hunts farther) and limework use the same
FOOD_DAYS_LOW = 10          # foodbudget.LOW_DAYS: food comes before the building; commonboard.LOW: food first on the board
FOOD_DAYS_FIRST = float(FOOD_DAYS_ALARM)   # villageneeds.FOOD_LOW = 3.0: under this the dispatcher puts food first — the
                            # foodbudget ALARM, not its LOW_DAYS = 10 (food before building), tied to it 28.11 by the owner's decision
FOOD_DAYS_STOCK = 3.0       # foodstock.STOCK_DAYS: the pot's meal goes into crocks
FOOD_DAYS_AIM = 3.0         # aims.FOOD_AIM: the village's aim «запас еды» — a target to reach, not an alarm
FOOD_DAYS_COOK = 5.0        # villageneeds.FOOD_COOK: under this the stores' raw things are cooked into meals
FOOD_DAYS_BREAD = 6.0       # villageneeds.BREAD_FOOD: under this bread is baked
FOOD_DAYS_SCOUT = 1.0       # villageneeds.SCOUT_FOOD: at least this before one goes scouting
FOOD_DAYS_TRADE = 1.0       # foodtrade.TRADE_DAYS: under this the village buys food from a trader
FOOD_DAYS_UNRIPE = 1.0      # seedwork.FOOD_DAYS: under this the unripe go for their seeds too
FOOD_DAYS_SIGNAL = float(FOOD_DAYS_ALARM)  # skillsignal.FOOD_DAYS = 3.0: under this the soul hears «нужно: еда» — at the same
                            # alarm as the steward and the overseer (was 2.0, the only one between 1 and 3; owner's decision 28.11)
FOOD_DAYS_CRITICAL = 0.5    # villagefood.CRITICAL: days of food a resident under which the village's food takes even one
                            # on an occupation
