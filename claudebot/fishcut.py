"""Разделка рыбы ножом, как в игре (25.10; ассеты survival/itemtypes/food/fishraw.json: поведение
GroundStoredProcessable — целую рыбу кладут на землю и режут ножом, выход fish-raw и кости bone-fish, износ ножа,
свежесть переходит на куски). Тело это делает приказом `fillet what=<код> [n=]` (GroundWork.cs, общий `groundwork`).

Здесь — таблица игры для решений Python: сколько кусков даёт вид (big — выход ≥ 2: стоит резать перед жаркой) и что
игра считает наживкой (isFishBait: мелочь жарят целиком, 1–2 держат на крючок, bait=auto).

    pieces(code) → кусков fish-raw;  bones(code) → костей;  big(code);  bait(code)
"""
import re

# (regex over the whole fish's code, pieces of fish-raw) — the first match, as the asset's ByType lists are read
PIECES = [
    (r"^fishraw-reef-", 1),
    (r"^fishraw-saltwater-(coelacanth|mahi-mahi|grouper)-.*-adult$", 9),
    (r"^fishraw-saltwater-(amberjack|barracuda|sturgeon)-.*-adult$", 7),
    (r"^fishraw-saltwater-(bream|hake|haddock|gurnard|pollock|salmon|snapper|tuna|wolf|wreckfish)-.*-adult$", 4),
    (r"^fishraw-saltwater-(herring|mackerel|perch)-.*-adult$", 2),
    (r"^fishraw-saltwater-(coelacanth|mahi-mahi|grouper|amberjack|barracuda|sturgeon|salmon|snapper|tuna|wolf|wreckfish)-.*-juvenile$", 2),
    (r"^fishraw-freshwater-arapaima-.*-adult$", 15),
    (r"^fishraw-freshwater-sheatfish-.*-adult$", 10),
    (r"^fishraw-freshwater-pike-.*-adult$", 7),
    (r"^fishraw-freshwater-(bass|carp|catfish|pickerel|salmon|walleye)-.*-adult$", 4),
    (r"^fishraw-freshwater-(crappie|perch|trout|tilapia|piranha)-.*-adult$", 2),
    (r"^fishraw-freshwater-arapaima-.*-juvenile$", 4),
    (r"^fishraw-freshwater-(sheatfish|pike|bass|carp|catfish|pickerel|salmon|walleye)-.*-juvenile$", 2),
    (r"^fishraw-", 1),
]
BONES = [
    (r"^fishraw-saltwater-coelacanth-.*-adult$", 6),
    (r"^fishraw-saltwater-(mahi-mahi|grouper)-.*-adult$", 4),
    (r"^fishraw-saltwater-(amberjack|barracuda|sturgeon)-.*-adult$", 3),
    (r"^fishraw-saltwater-(bream|hake|haddock|gurnard|pollock|salmon|snapper|tuna|wolf|wreckfish)-.*-adult$", 2),
    (r"^fishraw-saltwater-(amberjack|barracuda|sturgeon|mahi-mahi|grouper)-.*-juvenile$", 1),
    (r"^fishraw-freshwater-arapaima-.*-adult$", 6),
    (r"^fishraw-freshwater-(sheatfish|pike)-.*-adult$", 3),
    (r"^fishraw-freshwater-(bass|carp|catfish|pickerel|salmon|walleye)-.*-adult$", 2),
    (r"^fishraw-freshwater-(perch|trout|piranha)-", 1),
    (r"^fishraw-freshwater-(arapaima|sheatfish|pike)-.*-juvenile$", 2),
]
BAIT = (r"^fishraw-saltwater-(reef|perch|mackerel|herring)-|-juvenile$|"
        r"^fishraw-freshwater-(alewife|chub|crappie|perch|trout|tilapia|piranha)-")
WHOLE = r"^fishraw-"
KEEP_BAIT = 2               # small fish kept for the hook (bait=auto) when it has a rod


def _first(table, code):
    c = str(code or "").split(":")[-1]
    for rx, n in table:
        if re.search(rx, c):
            return n
    return 0


def pieces(code):
    """Pieces of fish-raw a whole fish gives cut on the ground (0: no whole fish)."""
    return _first(PIECES, code) if re.match(WHOLE, str(code or "").split(":")[-1]) else 0


def bones(code):
    return _first(BONES, code)


def big(code):
    """Worth cutting before the fire: two pieces or more (a whole one of these roasts into one chunk)."""
    return pieces(code) >= 2 and not bait(code)


def bait(code):
    """The game's isFishBait: a small fish that goes on the hook whole."""
    return bool(re.search(BAIT, str(code or "").split(":")[-1]))
