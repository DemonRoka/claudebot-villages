"""Whole rock blocks out of a dig (14.10: «пускай ведёт раскопки, выкапывая цельные камни», and the game's own
rule: a rock block with no solid neighbour face drops itself whole — BlockBehaviorBreakIfFloating.GetDrops; with a
neighbour face solid it drops 2–3 stones).

A dig of many cells is ordered so that some rock cells stand free of every face when their turn comes: every one of
their six neighbours is dug before them in the same dig, or open already. Two such cells must not touch (the first of
them would have the other as a solid neighbour), so they are an independent set; cells by the walls, floor and roof of
the dig (a neighbour outside it, solid) never come whole. The rest of the cells keep the plan's order, the whole ones
come last, in the plan's order too.
"""
import re

# What does not hold a face against a block (the scan's codes): open air, plants, snow, torches, ladders, loose bits.
OPEN = re.compile(r"^(air|me|tallgrass|fern|flower|snowlayer|loose|torch|ladder|sapling|mushroom|deadcrop|cattail|tallplant)")
ROCK = re.compile(r"^rock-")
FACES = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))


def neighbours(c):
    x, y, z = c
    return [(x + dx, y + dy, z + dz) for dx, dy, dz in FACES]


def order(cells, code):
    """(cells in the order to dig, the cells that will come whole). cells — [x,y,z] in the plan's order; code(x,y,z) — the
    block there by a scan (None: not known — taken as solid)."""
    todo = [tuple(c[:3]) for c in cells]
    dug = set(todo)

    def free(n):
        if n in dug:
            return True
        c = code(*n)
        return c is not None and bool(OPEN.match(str(c)))
    cand = [c for c in todo if ROCK.match(str(code(*c) or "")) and all(free(n) for n in neighbours(c))]
    cset = set(cand)
    # A maximal independent set, fewest candidate neighbours first (on a grid that keeps about half of them).
    degree = {c: sum(1 for n in neighbours(c) if n in cset) for c in cand}
    whole, taken = set(), set()
    for c in sorted(cand, key=lambda c: (degree[c], todo.index(c))):
        if c in taken:
            continue
        whole.add(c)
        taken.add(c)
        taken.update(n for n in neighbours(c) if n in cset)
    first = [list(c) for c in todo if c not in whole]
    last = [list(c) for c in todo if c in whole]
    return first + last, [list(c) for c in last]
