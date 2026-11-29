"""Item-code patterns in one place: tools and food (stage В of docs/audit-2026-11-28-code.md, 28.11.2026).

The lowest layer of the project: imports only the standard library and `poison` (itself a leaf: only `re`), so any module
may import it. Before there were ~20 hand-written copies of the tool list and 8 of the food pattern; they had drifted
apart. Now the base list is here once, and every user says in its own call what it ADDS or LEAVES OUT, so the difference
between variants is visible and on purpose.

Tools
    HAND_TOOLS            the forged / flint hand tools every village keeps (axe, pickaxe, shovel, hoe, knife, saw, hammer,
                          chisel, scythe, shears, prospectingpick, tongs, wrench, cleaver)
    WEAPON_TOOLS          spear, bow
    CARRIERS              bucket, basket, backpack, linensack, hunterbackpack, miningbag
    BUILD_TOOLS           the seven a builder asks for (stylework)
    tools(*extra, without=())       the base list plus what a variant adds, minus what it leaves out
    alt(names)                      «a|b|c» for a pattern built around it
    tool_rx(names, tail, also)      ^(names)tail  — group(1) is the tool's kind
    tool_prefixes(names, dashless)  a tuple for str.startswith: «axe-», … (dashless ones as they are: «tongs»)

Food (what is food in a bag, a store, a cellar — each question has its own named pattern)
    FOOD_READY            eaten as it is: cooked, cured, fruit, bread, cheese… (routine.FOOD; stocks.READY_FOOD is the same)
    FOOD_MOVE             movestore skip=food: the kitchen's own — also raw, grain, flour, seeds, salt (a pattern string)
    FOOD_STOCK_GROUP      the stocks' «еда» group of a census (a pattern string)
    FOOD_CELLAR           what a cellar's store may hold
    FOOD_BAG_LOST         bagwatch: a loose search for food among what left a bag
    FOOD_FARM             the farmyard's «edible» in a bag
Poisonous mushrooms are never food: the list is poison.py's, one for all.
"""
import re

import poison

# ---- tools ----

HAND_TOOLS = ("axe", "pickaxe", "shovel", "hoe", "knife", "saw", "hammer", "chisel", "scythe", "shears", "prospectingpick",
              "tongs", "wrench", "cleaver")
WEAPON_TOOLS = ("spear", "bow")
# What a resident carries things in: a bucket, baskets, backpacks, sacks (villagewatch counts them with the tools it holds).
CARRIERS = ("bucket", "basket", "backpack", "linensack", "hunterbackpack", "miningbag")
# The tools a builder uses at the walls and in the roofs (stylework): the rest of the list is not asked for there.
BUILD_TOOLS = ("saw", "chisel", "pickaxe", "hammer", "axe", "knife", "shovel")


def tools(*extra, without=()):
    """The base hand tools plus what a variant ADDS (`extra`) minus what it LEAVES OUT (`without`): the variant's difference
    from the common list, written where it is used — tools("spear", "bow", "pan", without=("wrench",))."""
    return tuple(n for n in HAND_TOOLS if n not in without) + tuple(n for n in extra if n not in HAND_TOOLS)


def alt(names):
    """The names as the inside of a regex group: «axe|pickaxe|…» (for a pattern that builds more around them)."""
    return "|".join(names)


def tool_rx(names, tail="-", also=""):
    """The compiled ^(names)tail — «axe-copper», «pickaxe-iron»; group(1) is the kind.

    tail: what must follow the name: "-" (a code of the kind, not «axehead-…»), "(-|$)" (the bare code too), "" (a prefix of
          any code: «bow» then also stands in «bowl-…» — keep it off unless that is meant), r"\\b" (a word end).
    also: another whole alternative of the pattern (e.g. "firestarter" for the code without a dash).
    """
    body = "^(%s)%s" % ("|".join(names), tail)
    if also:
        body = "^((%s)%s|%s)" % ("|".join(names), tail, also)
    return re.compile(body)


def tool_prefixes(names, dashless=()):
    """A tuple of prefixes for str.startswith: each name with a dash, the `dashless` ones as they are (the game's «tongs»)."""
    return tuple(n if n in dashless else n + "-" for n in names)


# ---- food ----

_POISON = poison.NOT                # (?!(?:flyagaric|…)\b)

_MEAT_COOKED = r"redmeat-(cooked|cured|vintage)|bushmeat-cooked|poultry-cooked|fish.*-cooked"

# What is food in a bag (forage picks only the mushrooms that do no harm; these few never are). Eaten as it is: cooked,
# cured, fruit, bread, cheese… — not raw meat, grain, seeds. A bowl of meal counts since 17.11 (d7d8ee73); stocks.READY_FOOD,
# a copy made before, missed it — merged here on 28.11.
FOOD_READY = re.compile(r"^(bread-|pemmican-|" + _MEAT_COOKED + r"|"
                        r"fruit-|vegetable-|pickled(?:vegetable|legume)-|cheese-|honeycomb|porridge|egg-cooked|pie|bowl-[a-z]+-meal|"
                        r"mushroom-" + _POISON + ")")

# movestore skip=food (macros): as FOOD_READY, but the kitchen's own raw things, grain, flour, seeds and salt stay too.
FOOD_MOVE = (r"^(bread-|pemmican-|redmeat-|bushmeat-|poultry-|fish|fruit-|vegetable-|pickledvegetable-|cheese-|honeycomb|porridge|"
             r"egg-|pie|grain-|flour-|legume-|mushroom-" + _POISON + r"|nut-|salt|seeds-|bowl-.*-meal|claypot-.*-cooked|cattailroot|"
             r"tuleroot)")

# The «еда» group of the stores' census (stocks.GROUPS; the poisonous mushrooms are caught by the group before it).
FOOD_STOCK_GROUP = (r"^(bread-|pemmican-|redmeat-|bushmeat-|poultry-|fish|fruit-|vegetable-|pickledvegetable-|cheese-|honeycomb|grain-|"
                    r"flour-|tuleroot|cattailroot|papyrusroot|mushroom|egg|salt$|porridge|bowl-.*-meal|claypot-.*-cooked|.*-cured|dough|pie)")

# What a cellar's store may hold: grain, vegetables, fruit, roots, meat and fish, meals (a bowl, a crock, a pot with one),
# salted, cured and pickled things, dairy, eggs, and the seeds for the next sowing (the vessels keep them too).
FOOD_CELLAR = re.compile(r"^(?:bread-|pemmican-|redmeat-|bushmeat-|poultry-|fish(?!ing)|fruit-|vegetable-|pickled|cheese-|"
                         r"honeycomb|grain-|flour-|tuleroot|cattailroot|papyrusroot|mushroom-|egg|salt$|porridge|dough|pie(?:-|$)|"
                         r"butter|milk|yoghurt|seeds-|crock-|claypot-(?:.*-)?cooked|bowl-(?:.*-)?meal|.*-cured|.*-salted)")

# bagwatch: a loose search (re.search) among the things that left a bag.
FOOD_BAG_LOST = re.compile(r"meat|fish|fruit-|vegetable-|mushroom-|poultry|bread|egg|root$")

# farmyard.deeds' «edible»: what a farmhand counts as a meal in the bag.
FOOD_FARM = re.compile(r"^(vegetable-|pickled(?:vegetable|legume)-|bread-|meat-.*cooked)")
