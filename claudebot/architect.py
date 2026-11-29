"""Designs for the village's buildings, in the village's style and the vanilla ways of building (research/building/patterns.md,
roofs-windows-decor.md): what is not given is chosen by the seed, so no two houses of a village come out the same.

  python claudebot/architect.py --bot N --kind KIND --at X,Y,Z [--size W,D] [--seed S] [--style village] [--name NAME]
        [--walls daub:tan] [--lower cobble:shale] [--corners logs:oak] [--frame debarked:oak] [--foundation cobble:shale]
        [--floor planks:oak] [--roof thatch] [--roof-shape gable|hip|shed|flat] [--ridge x|z] [--height 3]
        [--door s] [--door-kind solid:oak|crude] [--windows pairs|single|none] [--chimney cobble:shale|none]
        [--porch yes|no] [--beams none|plates|fachwerk] [--beam-wood oak] [--stores stationarybasket|chest|crate] [--show]

Kinds (default size): hut (5x6, two courses), house (7x5), longhouse (11x5), storehouse (7x6, stores along the walls),
barn (9x7, doors at both ends), workshop (7x7), woodshed (5x3 lean-to with firewood piles), cellar (5x5 room of stone or
earth in the ground, dug first: a cold larder, a proper door).

--at is the north-west corner at floor level: the first air layer above the ground (as `site` gives it); the floor, if
any, replaces the ground under the house. The plan goes to the bot's plans folder; the bot builds it with
`build plan=NAME` (cells, door, bed), then `beam plan=NAME` (beams), a cellar first `dig plan=NAME`. --show prints the
house from above and from the door side. Nothing changes in the world until the bot builds it.

The ways (from the vanilla village): the floor level with the ground, a course of stone at the bottom, two or three
courses of wall, windows in the second course in pairs, the roof at 45 degrees straight from the top of the wall,
odd spans end in a ridge and even ones in two slopes back to back, the gable overhangs half a block, a solid door
(a crude door does not close a room: no larder or warmth behind it), a lantern by the door; no firewood piles inside.
"""
import argparse
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctl  # noqa: E402
import house  # noqa: E402
from house import part, block, roofing_material  # noqa: E402

try:
    import village  # noqa: E402
except ImportError:
    village = None

SIDES = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
NAMES = {"n": "north", "s": "south", "e": "east", "w": "west"}
KINDS = {
    "hut": dict(size=(5, 6), height=2),
    "house": dict(size=(7, 5), height=3),
    "longhouse": dict(size=(11, 5), height=3),
    "storehouse": dict(size=(7, 6), height=3),
    "barn": dict(size=(9, 7), height=3),
    "workshop": dict(size=(7, 7), height=3),
    "woodshed": dict(size=(5, 3), height=3),
    "cellar": dict(size=(5, 5), height=3),
    # Open buildings on posts (11.10, the village's projects): a roof without walls over work done outside.
    "shelter": dict(size=(6, 5), height=3),      # a canopy: posts and a roof
    "smithy": dict(size=(7, 5), height=3),       # a canopy with its back wall closed: the forge and the anvil under it
    "kilnshed": dict(size=(7, 7), height=4),     # a high canopy over pit kilns: no fire goes out in the rain
    "stall": dict(size=(4, 3), height=3),        # a market stall: a counter at the front under a small roof
    "coop": dict(size=(4, 4), height=2),         # a small closed house for hens, no bed
    "pen": dict(size=(7, 7), height=1),          # a fence of rough-hewn logs round a yard, a gate on the front
    "benches": dict(size=(7, 7), height=1),      # logs to sit on round the village's fire: --at is the fire itself
    "yard": dict(size=(9, 10), height=1),        # a wattle round a house's yard, the gate before its door (--gate x,z)
}
OPEN_KINDS = ("shelter", "smithy", "kilnshed", "stall")
FURNISHING = ("firewood",)       # cells of a plan laid after its walls and roof (Plan.cells)


STORE_KINDS = ("stationarybasket", "chest", "trunk", "crate")   # a storehouse's stores (trunk: a chest of two cells)
STORE_RU = {"stationarybasket": "корзину из рогоза", "chest": "сундук", "trunk": "ларь", "crate": "ящик"}


class Plan:
    """Cells in build order (bottom up), without doubles: a later code for the same cell wins in place."""

    def __init__(self):
        self.order = []
        self.code = {}
        self.beams = []
        self.dig = []
        self.notes = []

    def put(self, x, y, z, code):
        k = (x, y, z)
        if k not in self.code:
            self.order.append(k)
        self.code[k] = code

    def drop(self, x, y, z):
        k = (x, y, z)
        if k in self.code:
            del self.code[k]
            self.order.remove(k)

    def has(self, x, y, z):
        return (x, y, z) in self.code

    def cells(self):
        # Bottom up (a cell waits for the one below), in the order given within a level. The firewood piles inside last:
        # the mod's build stops at the first thing it runs out of, and 15.11 «Проба» «Дом собраний» stopped at its two
        # piles on the floor («only 2 of 4 … ran out of firewood»), 29 of 161 cells up — the walls waited for the woodpile.
        idx = {k: i for i, k in enumerate(self.order)}
        last = {k for k in self.order if self.code[k] in FURNISHING and not any(
            self.code.get((k[0], y, k[2])) for y in range(k[1] + 1, k[1] + 3))}
        return [[x, y, z, self.code[(x, y, z)]] for (x, y, z) in sorted(self.order, key=lambda k: (k in last, k[1], idx[k]))]

    def beam(self, a, b, code):
        self.beams.append([round(a[0], 3), round(a[1], 3), round(a[2], 3), round(b[0], 3), round(b[1], 3), round(b[2], 3), code])


def pick(rng, value, choices, weights=None):
    """The value given, or one chosen by the seed."""
    if value not in (None, ""):
        return value
    return rng.choices(choices, weights=weights)[0]


def style_from_board():
    if village is None:
        return {}
    try:
        return village.style_for(ctl.data_path(), ctl.bot_entry()["id"])     # the style of the bot's own place
    except Exception:
        return {}


def wood_in(p, default=None):
    return (house.wood_of(p) if p else None) or default


def village_of_bot():
    """The bot's village on the board ({} for the base, no board): its chosen wood, the look round it (landSeen)."""
    if village is None:
        return {}
    try:
        b = village.load(ctl.data_path())
        return village.village_of(b, village.place_of(b, ctl.bot_entry()["id"])) or {}
    except Exception:
        return {}


# ---- walls ----

def walls_of(P, x0, y0, z0, w, d, h, mats, door, door_w, windows, frame_every):
    """The walls course by course; returns the door cells and the window cells (left open)."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    corners = {(x0, z0), (x1, z0), (x0, z1), (x1, z1)}
    ring = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
    # The door (door_w wide, two high) in the middle of its side.
    gap = set()
    if door:
        if door in ("n", "s"):
            dz = z0 if door == "n" else z1
            start = x0 + (w - door_w) // 2
            for i in range(door_w):
                gap.add((start + i, dz))
        else:
            dx = x0 if door == "w" else x1
            start = z0 + (d - door_w) // 2
            for i in range(door_w):
                gap.add((dx, start + i))
    # Frame posts: the corners and every few blocks along the walls (a timber frame between them).
    posts = set(corners)
    if frame_every:
        for x in range(x0 + frame_every, x1, frame_every):
            posts.add((x, z0))
            posts.add((x, z1))
        for z in range(z0 + frame_every, z1, frame_every):
            posts.add((x0, z))
            posts.add((x1, z))
    posts -= gap
    # Windows in the second course: pairs two blocks apart on the long walls, one in the middle of the short ones.
    holes = set()
    wy = y0 + 1
    if windows != "none" and h >= 2:
        for side in "nsew":
            if side == door and windows != "pairs":
                continue
            along_x = side in ("n", "s")
            length = w if along_x else d
            fixed = (z0 if side == "n" else z1) if along_x else (x0 if side == "w" else x1)
            lo = x0 if along_x else z0
            mid = lo + length // 2
            spots = []
            if windows == "rhythm" and length >= 5:
                spots = list(range(lo + 2, lo + length - 2, 2))     # every other cell along the wall (17.11)
            elif windows == "pairs" and length >= 7:
                q = max(2, length // 4)
                spots = [mid - q, mid + q] if length % 2 else [mid - q, mid + q - 1]
            elif length >= 5:
                spots = [mid]
            for s in spots:
                c = (s, fixed) if along_x else (fixed, s)
                if c in corners or c in posts or c in gap:
                    continue
                if any(abs((c[0] if along_x else c[1]) - (g[0] if along_x else g[1])) <= 1 for g in gap if (g[1] if along_x else g[0]) == fixed):
                    continue
                holes.add((c[0], wy, c[1]))
    for y in range(y0, y0 + h):
        course = sorted(ring, key=lambda c: (c not in posts, c[0], c[1]))
        for x, z in course:
            if (x, z) in gap and y < y0 + 2:
                continue
            if (x, y, z) in holes:
                continue
            along = "we" if z in (z0, z1) else "ns"
            if y == y0 and mats.get("foundation"):
                code = block(mats["foundation"], "ud")
            elif (x, z) in corners:
                code = block(mats["corners"], "ud")
            elif (x, z) in posts and mats.get("frame"):
                code = block(mats["frame"], "ud")
            elif mats.get("upper") and y == y0 + h - 1 and h >= 3:
                code = block(mats["upper"], along)        # the top course of its own (17.11, the village architect)
            elif mats.get("lower") and y < y0 + mats.get("lower_h", 1) + (1 if mats.get("foundation") else 0):
                code = block(mats["lower"], along)
            else:
                code = block(mats["walls"], along)
            P.put(x, y, z, code)
    return gap, holes


# ---- roofs ----

def gable_roof(P, x0, z0, w, d, t, mat, fill, along_x, half_overhang=True):
    """A gable roof straight from the top of the walls (t: the top course), as the vanilla village builds it."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    lo, hi = (z0, z1) if along_x else (x0, x1)
    n = hi - lo + 1
    ylist = {}
    for k in range(n):
        ylist[lo + k] = t + 1 + min(k, n - 1 - k)
    odd = n % 2 == 1
    mid = lo + (n - 1) // 2
    ends = (x0, x1) if along_x else (z0, z1)
    # The gable ends: wall up to under the roof.
    for e in ends:
        for v in range(lo + 1, hi):
            for y in range(t + 1, ylist[v]):
                x, z = (e, v) if along_x else (v, e)
                P.put(x, y, z, block(fill, "ud"))
    # The roof row by row from the eaves up; the half-block overhang at the gables.
    run = list(range(x0, x1 + 1)) if along_x else list(range(z0, z1 + 1))
    rows = sorted(range(lo, hi + 1), key=lambda v: ylist[v])
    for v in rows:
        y = ylist[v]
        first_half = v < mid or (not odd and v == mid)
        if odd and v == mid:
            code = "slantedroofingridge-%s-%s-free" % (mat, "we" if along_x else "ns")
            ends_codes = (("slantedroofingridgeend-%s-south-free" % mat, "slantedroofingridgeend-%s-north-free" % mat) if along_x
                          else ("slantedroofingridgeend-%s-west-free" % mat, "slantedroofingridgeend-%s-east-free" % mat))
        else:
            if along_x:
                high = "south" if first_half else "north"
                # West end (x0-1) and east end (x1+1): the half that joins the roof.
                ends_codes = (("slantedroofinghalfleft-%s-south-free" % mat, "slantedroofinghalfright-%s-south-free" % mat) if first_half
                              else ("slantedroofinghalfright-%s-north-free" % mat, "slantedroofinghalfleft-%s-north-free" % mat))
            else:
                high = "east" if first_half else "west"
                # North end (z0-1) and south end (z1+1), as the vanilla trading post lays them.
                ends_codes = (("slantedroofinghalfright-%s-east-free" % mat, "slantedroofinghalfleft-%s-east-free" % mat) if first_half
                              else ("slantedroofinghalfleft-%s-west-free" % mat, "slantedroofinghalfright-%s-west-free" % mat))
            code = "slantedroofing-%s-%s-free" % (mat, high)
        # From the gable ends inward: each next piece has one beside it to be set against (the bot needs a face).
        for u in sorted(run, key=lambda q: min(q - run[0], run[-1] - q)):
            x, z = (u, v) if along_x else (v, u)
            P.put(x, y, z, code)
        if half_overhang:
            a, b = ends_codes
            if along_x:
                P.put(x0 - 1, y, v, a)
                P.put(x1 + 1, y, v, b)
            else:
                P.put(v, y, z0 - 1, a)
                P.put(v, y, z1 + 1, b)
    top = max(ylist.values())
    return top + (1 if not odd else 0)


def hip_roof(P, x0, z0, w, d, t, mat, support=None):
    """A hipped roof (a tent roof on a square): rings from the top of the walls inwards. support: a log under every
    piece of the inner rings — a ring stands over the open attic and touches the ring below only at an edge, so a piece
    has nothing to be set against (18.10 e238: hut-17214 in Смоляной Бор stood without its top rows, «nothing to set
    504796 120 514911 against yet»); the logs of a ring lie next to the ring below, the ring on them."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    k = 0
    top = t + 1
    while True:
        xa, xb, za, zb = x0 + k, x1 - k, z0 + k, z1 - k
        y = t + 1 + k
        if xa > xb or za > zb:
            break
        top = y
        if support and k > 0:
            for x in range(xa, xb + 1):
                for z in range(za, zb + 1):
                    if x in (xa, xb) or z in (za, zb):
                        P.put(x, y - 1, z, support)
        if xa == xb and za == zb:
            P.put(xa, y, za, "slantedroofingtip-%s-free" % mat)
            break
        if za == zb:
            for x in range(xa, xb + 1):
                P.put(x, y, za, "slantedroofingtip-%s-free" % mat if x in (xa, xb) else "slantedroofingridge-%s-we-free" % mat)
            break
        if xa == xb:
            for z in range(za, zb + 1):
                P.put(xa, y, z, "slantedroofingtip-%s-free" % mat if z in (za, zb) else "slantedroofingridge-%s-ns-free" % mat)
            break
        for x in range(xa + 1, xb):
            P.put(x, y, za, "slantedroofing-%s-south-free" % mat)
            P.put(x, y, zb, "slantedroofing-%s-north-free" % mat)
        for z in range(za + 1, zb):
            P.put(xa, y, z, "slantedroofing-%s-east-free" % mat)
            P.put(xb, y, z, "slantedroofing-%s-west-free" % mat)
        P.put(xa, y, za, "slantedroofingcornerouter-%s-east-free" % mat)
        P.put(xb, y, za, "slantedroofingcornerouter-%s-south-free" % mat)
        P.put(xb, y, zb, "slantedroofingcornerouter-%s-west-free" % mat)
        P.put(xa, y, zb, "slantedroofingcornerouter-%s-north-free" % mat)
        k += 1
    return top + 1


def shed_roof(P, x0, z0, w, d, t, mat, high, fill):
    """A lean-to: one slope rising toward `high` (n, s, e, w); the side walls filled up to it."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    along_x = high in ("n", "s")
    lo, hi = (z0, z1) if along_x else (x0, x1)
    n = hi - lo + 1
    top = t + 1
    for k in range(n):
        v = (hi - k) if high in ("n", "w") else (lo + k)
        y = t + 1 + k
        top = y
        for u in (range(x0, x1 + 1) if along_x else range(z0, z1 + 1)):
            x, z = (u, v) if along_x else (v, u)
            P.put(x, y, z, "slantedroofing-%s-%s-free" % (mat, NAMES[high]))
        # The sides under this row.
        for e in ((x0, x1) if along_x else (z0, z1)):
            for yy in range(t + 1, y):
                x, z = (e, v) if along_x else (v, e)
                P.put(x, yy, z, block(fill, "ud"))
    # The high wall up to the top row.
    hv = lo if high in ("n", "w") else hi
    for u in (range(x0, x1 + 1) if along_x else range(z0, z1 + 1)):
        for yy in range(t + 1, top):
            x, z = (u, hv) if along_x else (hv, u)
            P.put(x, yy, z, block(fill, "ud"))
    return top + 1


def flat_roof(P, x0, z0, w, d, t, roof):
    for x in range(x0, x0 + w):
        for z in range(z0, z0 + d):
            P.put(x, t + 1, z, block(roof, "we" if roof[0] in ("logs", "log", "debarked") else "ud"))
    return t + 2


# ---- beams: decoration and the look of a frame ----

def beams_fachwerk(P, x0, y0, z0, w, d, h, code, every=3, door_cells=(), holes=(), skip=()):
    """Beams on the outside of the walls: a sill and a top plate, posts every few blocks, braces in the end panels.
    skip: sides left plain (under a porch roof)."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    t = y0 + h
    eps = 0.02
    faces = [("n", z0 - eps, x0, x1 + 1), ("s", z1 + 1 + eps, x0, x1 + 1), ("w", x0 - eps, z0, z1 + 1), ("e", x1 + 1 + eps, z0, z1 + 1)]
    faces = [f for f in faces if f[0] not in skip]
    for side, f, a, b in faces:
        along_x = side in ("n", "s")

        def pt(u, y):
            return (u, y, f) if along_x else (f, y, u)
        P.beam(pt(a - 0.25, t - 0.125), pt(b + 0.25, t - 0.125), code)          # top plate, ends sticking out
        P.beam(pt(a, y0 + 0.125), pt(b, y0 + 0.125), code)                       # sill
        door_u = sorted((c[0] if along_x else c[1]) for c in door_cells if (c[1] if along_x else c[0]) == (z0 if side == "n" else z1 if side == "s" else x0 if side == "w" else x1))
        hole_u = sorted((c[0] if along_x else c[2]) for c in holes if (c[2] if along_x else c[0]) == (z0 if side == "n" else z1 if side == "s" else x0 if side == "w" else x1))
        u = a
        while u <= b:
            if not any(du <= u <= du + 1 for du in door_u):
                P.beam(pt(u, y0 + 0.125), pt(u, t - 0.125), code)                  # post
            u += every
        if b - a >= 4:
            # Braces in the two end panels, rising toward the corners.
            P.beam(pt(a + 0.125, t - 0.125 - min(2, h - 0.5)), pt(a + min(2, every), t - 0.125), code)
            P.beam(pt(b - 0.125, t - 0.125 - min(2, h - 0.5)), pt(b - min(2, every), t - 0.125), code)
        # A frame round each window: a sill and a lintel beam.
        for hu in hole_u:
            P.beam(pt(hu - 0.1, y0 + 1), pt(hu + 1.1, y0 + 1), code)
            P.beam(pt(hu - 0.1, y0 + 2), pt(hu + 1.1, y0 + 2), code)


def beams_plates(P, x0, y0, z0, w, d, h, code):
    """A top plate along the long walls under the eaves, its ends out beyond the corners like log ends."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    t = y0 + h
    eps = 0.02
    if w >= d:
        P.beam((x0 - 0.5, t - 0.125, z0 - eps), (x1 + 1.5, t - 0.125, z0 - eps), code)
        P.beam((x0 - 0.5, t - 0.125, z1 + 1 + eps), (x1 + 1.5, t - 0.125, z1 + 1 + eps), code)
    else:
        P.beam((x0 - eps, t - 0.125, z0 - 0.5), (x0 - eps, t - 0.125, z1 + 1.5), code)
        P.beam((x1 + 1 + eps, t - 0.125, z0 - 0.5), (x1 + 1 + eps, t - 0.125, z1 + 1.5), code)


# ---- the parts round a building ----

def porch(P, x0, y0, z0, w, d, h, side, post, roofmat, beam_code, depth=2, door_cells=()):
    """Posts and a lean-to roof over the door side, braced to the wall; no post in front of a door cell."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    t = y0 + h - 1
    ox, oz = SIDES[side]
    # The porch's lowest row stays above the head of one who walks out of the door (two clear cells over the ground,
    # the door's height): 12.11 «Проба», Василиса's hut-13410 (walls of 2) had its porch come down from the top of the
    # wall to the ground before the door — a row at head height one out, a row on the ground two out; walls of 3 put
    # the outer row at head height too. Low walls: a shallower porch, and on walls of 2 one row level with the eave.
    top = t if h >= 3 else t + 1            # the first row's height (beside the wall's top course, or the eave)
    depth = max(1, min(depth, top - (y0 + 2) + 1))
    if side in ("n", "s"):
        wall = z0 if side == "n" else z1
        span = range(x0 + 1, x1)
        posts_at = [(x0 + 1, wall + oz * depth), (x1 - 1, wall + oz * depth)]
    else:
        wall = x0 if side == "w" else x1
        span = range(z0 + 1, z1)
        posts_at = [(wall + ox * depth, z0 + 1), (wall + ox * depth, z1 - 1)]
    # (a hut 4 wide has its door at x0+1: a post there stood right in the way out)
    posts_at = [(px, pz) for px, pz in posts_at
                if ((px, wall) if side in ("n", "s") else (wall, pz)) not in set(map(tuple, door_cells))]
    toward_wall = {"n": "south", "s": "north", "w": "east", "e": "west"}[side]
    for k in range(1, depth + 1):
        y = top + 1 - k
        for u in span:
            x, z = (u, wall + oz * k) if side in ("n", "s") else (wall + ox * k, u)
            P.put(x, y, z, "slantedroofing-%s-%s-free" % (roofmat, toward_wall))
    for (px, pz) in posts_at:
        for y in range(y0, top + 1 - depth):
            P.put(px, y, pz, block(post, "ud"))
        if beam_code:
            # A brace from the top of the post (its side toward the wall: a beam starts in a free cell) to the wall
            # under the porch roof.
            ytop = top + 1 - depth
            if side in ("n", "s"):
                face = pz + (-0.02 if side == "s" else 1.02)
                wface = wall + (1.02 if side == "s" else -0.02)
                P.beam((px + 0.5, ytop - 0.25, face), (px + 0.5, ytop + 0.75, wface), beam_code)
            else:
                face = px + (-0.02 if side == "e" else 1.02)
                wface = wall + (1.02 if side == "e" else -0.02)
                P.beam((face, ytop - 0.25, pz + 0.5), (wface, ytop + 0.75, pz + 0.5), beam_code)


def chimney(P, x, z, y0, top, mat, reach_top=None):
    """A column through the roof, a block above the ridge (what a roof cell stood there gives way); no higher than the
    bot reaches from the floor (reach_top), else it would stand unfinished."""
    end = top + 1 if reach_top is None else min(top + 1, reach_top)
    for y in range(y0, end + 1):
        P.put(x, y, z, block(mat, "ud"))


def upper_storey(P, x0, y0, z0, w, d, h, door, mats, floor_code, stair_wood, beam_ring, h2, jetty, windows, frame_every):
    """A second storey (17.11, the village architect): a floor course at y0+h (the wall ring a lying beam course, the inside
    planks), a straight stair of planks along the back wall up to it (from the room's side, its top against the side wall,
    two floor cells open over it for the head), the upper walls h2 high on the same ring or jettied a block out on one
    side over the street (the floor course runs out under it). Returns the upper ring (x0, z0, w, d), its top course y
    and the stair cells."""
    x1, z1 = x0 + w - 1, z0 + d - 1
    fy = y0 + h
    # The stair: along the back wall, away from the bed's corner (the bed: by the door side's far corner — see design).
    back = {"s": "n", "n": "s", "e": "w", "w": "e"}[door]
    run = h + 1
    if back in ("n", "s"):
        zb = z0 + 1 if back == "n" else z1 - 1
        if w - 2 < run + 2:
            # (the size wanted said outright: 23.11 «Проба» r4 — a round went on «…и кровать» for a store with no bed)
            raise ValueError("второй этаж: в корпусе %d в длину нет места на лестницу вдоль задней стены (%d ступеней): "
                             "нужно не меньше %d в длину (или дверь на другой стороне)" % (w, run, run + 4))
        # door s: the bed in the north-west corner -> the stair climbs east to the east wall; door n: mirrored
        xs = [x1 - run + k for k in range(run)] if door == "s" else [x0 + run - k for k in range(run)]
        climb = "east" if door == "s" else "west"
        cells = [(xs[k], y0 + k, zb) for k in range(run)]
    else:
        xb = x0 + 1 if back == "w" else x1 - 1
        if d - 2 < run + 2:
            raise ValueError("второй этаж: в корпусе %d в глубину нет места на лестницу вдоль задней стены (%d ступеней): "
                             "нужно не меньше %d в глубину (или дверь на другой стороне)" % (d, run, run + 4))
        zs = [z1 - run + k for k in range(run)] if door == "e" else [z0 + run - k for k in range(run)]
        climb = "south" if door == "e" else "north"
        cells = [(xb, y0 + k, zs[k]) for k in range(run)]
    # The opening in the floor over the steps one's head passes on the way up: a body of ~1.85 stepping onto step k+1 (its
    # lower half, k + 1.5 over the floor) is still half over step k, its head at k + 3.35 — over every step with k + 3.35
    # above the ceiling (h), the top one aside (it lies in the floor course). 23.11.2026 «Проба», the big store (h 3): the
    # opening was over steps 2–3 only, the head struck the ceiling over the first step («по ступенькам невозможно
    # подняться», the admin's picture).
    opening = {(c[0], c[2]) for c in cells[max(0, h - 3):run - 1]}
    # The floor course: the ring a lying beam course, the inside floor planks (the stair's top in its place).
    ring = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
    for x, z in ring:
        P.put(x, fy, z, block(beam_ring, "we" if z in (z0, z1) else "ns"))
    for x in range(x0 + 1, x1):
        for z in range(z0 + 1, z1):
            if (x, z) not in opening:
                P.put(x, fy, z, floor_code)
    for k, (x, y, z) in enumerate(cells):
        P.drop(x, y, z)
        P.put(x, y, z, "plankstairs-%s-up-%s-free" % (stair_wood, climb))
        # A closed stair: planks under every step down to the floor. Steps touch one another only by an edge; they hung
        # on the back wall, and by a window there on nothing (archcheck «floating» on 2-storey houses 11×8 and 8×10) —
        # in storehouses the chests wrongly set under them held them up (23.11.2026).
        for yy in range(y0, y):
            P.drop(x, yy, z)
            P.put(x, yy, z, floor_code)
    # The upper ring: jettied a block out on one side (the floor course carried out under it).
    ux0, uz0, uw, ud = x0, z0, w, d
    if jetty in ("n", "s", "e", "w"):
        if jetty == "s":
            ud += 1
            out = [(x, z1 + 1) for x in range(x0, x1 + 1)]
        elif jetty == "n":
            uz0 -= 1
            ud += 1
            out = [(x, z0 - 1) for x in range(x0, x1 + 1)]
        elif jetty == "e":
            uw += 1
            out = [(x1 + 1, z) for z in range(z0, z1 + 1)]
        else:
            ux0 -= 1
            uw += 1
            out = [(x0 - 1, z) for z in range(z0, z1 + 1)]
        for x, z in out:
            P.put(x, fy, z, block(beam_ring, "we" if jetty in ("n", "s") else "ns"))
    up = dict(mats, foundation=None, lower=None)
    walls_of(P, ux0, fy + 1, uz0, uw, ud, h2, up, None, 1, windows, frame_every)
    return ux0, uz0, uw, ud, fy + h2, cells


def design(args):
    rng = random.Random(args.seed if args.seed is not None else hash((args.at[0], args.at[2], args.kind)) & 0xffff)
    kind = args.kind
    preset = KINDS[kind]
    st = style_from_board() if args.style == "village" else {}
    get = lambda key, default=None: getattr(args, key) if getattr(args, key, None) not in (None, "") else st.get(key, default)

    w, d = args.size or preset["size"]
    h = args.height or (preset["height"] if kind in ("hut", "woodshed", "cellar") else int(st.get("height") or preset["height"]))
    x0, y0, z0 = args.at
    x1, z1 = x0 + w - 1, z0 + d - 1
    P = Plan()

    # The wood, the rock and the clay: the order's, the style's, the village's (its chosen wood, the look round it) —
    # 12.11 no pine, granite or red clay of the code's own; not known — the draft says so (cannot design it: …).
    vb = village_of_bot() if args.style == "village" else {}
    wood_v = wood_in(part(st["walls"]) if st.get("walls") else None) or vb.get("wood")
    walls = part(get("walls")) if get("walls") else (("logs", wood_v) if wood_v else None)
    if walls is None:
        raise ValueError("из чего стены: walls=… (стиль деревни их не называет, порода деревни не выбрана — village wood)")
    # Wattle and daub (11.10): walls of a wattle of sticks, daubed after the build (the plan's "daub"; Daub.cs) — the
    # stone age's cheap wall: sticks, and soil, dry grass, sand and clay for the daub, no logs but at the corners.
    daubed = walls is not None and walls[0] == "daub"
    if daubed:
        walls = ("code", "wattle-sticks-ew-free")
    rock = None
    clay = None
    try:
        import stylework
        rock = stylework.rock_of(st, vb)
        clay = stylework.clay_of(st, vb)
    except Exception:
        pass
    # (no style's roof: thatch — the stone age's roof of hay bales, the one that takes no tool; a style names its own)
    roof = part(get("roof", "thatch"))
    if roof[0] == "clay" and not roof[1]:
        if not clay:
            raise ValueError("черепица — какого цвета: roof=clay:<цвет>; глина деревни не известна (survey)")
        roof = ("clay", stylework.CLAY_ROOF.get(clay, clay))
    if roof[0] in ("cobble", "cobblestone", "stonebricks") and not roof[1] and rock:
        roof = (roof[0], rock)
    roofmat = roofing_material(roof) or "thatch"
    floor = part(get("floor")) if get("floor") else None
    foundation = part(get("foundation")) if get("foundation") else None
    for name_, p_ in (("floor", floor), ("foundation", foundation)):
        if p_ and p_[0] in ("cobble", "cobblestone", "stonebricks") and not p_[1]:
            if not rock:
                raise ValueError("%s из камня — какой породы: %s=cobble:<порода> (камень деревни не известен: survey)"
                                 % (name_, name_))
            if name_ == "floor":
                floor = (p_[0], rock)
            else:
                foundation = (p_[0], rock)
    if walls[0] in ("cobble", "cobblestone", "stonebricks") and not walls[1]:
        if not rock:
            raise ValueError("стены из камня — какой породы: walls=cobble:<порода> (камень деревни не известен: survey)")
        walls = (walls[0], rock)
    wood = wood_in(walls, wood_v)
    corners = part(args.corners) if args.corners else (("logs", wood) if walls[0] not in ("logs", "log") and wood else walls)
    frame = part(args.frame) if args.frame else None
    lower = part(args.lower) if args.lower else None
    beam_wood = args.beam_wood or wood
    accent = next((a for a in st.get("accents") or [] if isinstance(a, dict) and a.get("kind") in ("debarked", "beams")), None)
    beam_wood = beam_wood or (accent or {}).get("material")
    if not beam_wood and args.beams not in ("none",):
        args.beams = "none"                 # beams of what? none (the village's wood not chosen)
    beam_code = "supportbeam-%s" % beam_wood
    if not args.frame and accent and ((accent.get("material") or beam_wood)):
        frame = ("debarked", accent.get("material") or beam_wood)

    door = args.door or pick(rng, None, ["s", "e", "n", "w"], [4, 2, 2, 1])
    dk = part(args.door_kind) if args.door_kind else None
    if dk is None and args.door_kind:
        # door_kind "none" (27.11.2026 «Проба» r8-22581: an open doorway asked, as planks need a saw — part() gives None
        # and the drawing broke with «'NoneType' object is not subscriptable»): a room has a door; the simplest, of
        # sticks, that takes no tool.
        dk = ("crude", None)
    dk = dk or (("solid", wood) if wood else ("crude", None))
    if dk[0] == "solid" and not dk[1] and not wood:
        raise ValueError("дверь из досок — какой породы: door=solid:<порода>")
    door_code = "door-crude" if dk[0] == "crude" else ("door-solid-%s" % (dk[1] or wood) if dk[0] == "solid" else dk[1])
    if door_code == "door-crude" and kind in ("house", "hut", "longhouse", "cellar", "storehouse"):
        P.notes.append("a crude door does not close a room: no larder and no warmth behind it (door-kind solid:%s is 6 planks)" % wood)

    if kind == "cellar":
        # A room in the ground: dug out, walls, floor and ceiling of stone or earth (cold faces), a solid door at the top
        # of a step down. Food keeps there at about a quarter of the speed outside (the game's cellar: up to 7x7x7 inside).
        if not foundation and not rock:
            raise ValueError("погреб — из какого камня: foundation=cobble:<порода> (камень деревни не известен: survey)")
        mat = foundation or ("cobble", rock)
        depth = max(3, h)                   # a door two high under a ceiling level with the ground
        yb = y0 - depth                     # the floor of the room
        ring = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
        dx, dz = (x0 + w // 2, z1) if door == "s" else (x0 + w // 2, z0) if door == "n" else (x1, z0 + d // 2) if door == "e" else (x0, z0 + d // 2)
        # The pit is dug as a player digs it (12.11 «Проба» e29: Ярополк's cellar-13496 laid 5 of 54 from the rim, then
        # «no way there even with steps» to its floor 4 below him — no stair, and the pit not dug first): a stair down
        # from the ground to the door, the outer step first and each top down, then the doorway, then the room column by
        # column from the door in. The stair stays: it is the way in and out.
        ox, oz = SIDES[door]
        steps = [(dx + ox * k, dz + oz * k) for k in range(1, depth + 1)]   # k=1 before the door, its floor yb
        for k in range(depth, 0, -1):
            sx, sz = steps[k - 1]
            for y in range(y0 - 1, yb + k - 2, -1):
                P.dig.append([sx, y, sz])
        cols = sorted(((x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)),
                      key=lambda c: (c != (dx, dz), abs(c[0] - dx) + abs(c[1] - dz)))
        for x, z in cols:
            for y in range(y0 - 1, yb - 1, -1):
                P.dig.append([x, y, z])
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                P.put(x, yb - 1, z, block(mat))          # floor
        for y in range(yb, y0):
            for x, z in ring:
                if (x, z) == (dx, dz) and y < yb + 2:
                    continue
                P.put(x, y, z, block(mat))
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                if (x, z) != (dx, dz) or True:
                    P.put(x, y0 - 1, z, block(mat))     # the ceiling, level with the ground
        P.notes.append("the cellar is dug first (dig plan=NAME: a stair of %d steps down to the door, then the room), then built from inside" % depth)
        plan = {"kind": kind, "door": {"at": [dx, yb, dz], "code": door_code, "stand": [dx - SIDES[door][0], yb, dz - SIDES[door][1]], "side": NAMES[door]},
                "steps": [[sx, yb + k, sz] for k, (sx, sz) in enumerate(steps)]}
        return P, plan, wood

    # Floor level with the ground.
    if floor:
        for x in range(x0 + 1, x1):
            for z in range(z0 + 1, z1):
                P.put(x, y0 - 1, z, block(floor, "ud"))

    door_w = 2 if kind == "barn" else 1
    windows = args.windows or ("none" if kind in ("woodshed",) else pick(rng, None, ["pairs", "single"], [3, 2]) if kind != "barn" else "single")
    frame_every = 3 if frame else 0
    upper = part(getattr(args, "upper", None)) if getattr(args, "upper", None) else None
    mats = {"walls": walls, "corners": corners, "foundation": foundation, "frame": frame, "lower": lower, "lower_h": 1,
            "upper": upper}

    if kind == "woodshed":
        # A lean-to: the back wall high, the front open on two posts, firewood piles inside.
        back = {"s": "n", "n": "s", "e": "w", "w": "e"}[door]
        t = y0 + h - 1
        side_cells = []
        for y in range(y0, y0 + h):
            for x in range(x0, x1 + 1):
                for z in range(z0, z1 + 1):
                    on_back = (back == "n" and z == z0) or (back == "s" and z == z1) or (back == "w" and x == x0) or (back == "e" and x == x1)
                    front_corner = (x in (x0, x1) and z in (z0, z1)) and not on_back
                    if on_back or front_corner:
                        P.put(x, y, z, block(corners if (x in (x0, x1) and z in (z0, z1)) else walls, "ud"))
        # The roof's low edge on the walls' top: one walks in under it upright, the open side as high as the walls (19.11
        # «Проба» заказ 367: the edge one below the wall top left a block of air at the front — «войти только в один блок»).
        top = shed_roof(P, x0, z0, w, d, t, roofmat, back, walls)
        for x in range(x0 + 1, x1):
            for z in range(z0, z1 + 1):
                if not P.has(x, y0, z):
                    side_cells.append((x, z))
        # Its firewood is the village's stock, not cells to build (19.11, planstock.py): places to stack it, left
        # free, the stocking (routine.woodshed_stock, woodpile) fills them.
        import planstock
        plan = {"kind": kind, "front": NAMES[door],
                "storage": [planstock.spot((x, y0, z)) for x, z in side_cells[: max(1, len(side_cells) - (w - 2))]]}
        return P, plan, wood

    if kind == "benches":
        # Four logs lying round the fire, three blocks out, each across its way to the fire (as players lay them by a
        # campfire): to sit on in the evening. --at is the fire's cell, not a corner.
        fx, fy, fz = args.at
        for dx, dz, axis in ((-3, 0, "ns"), (3, 0, "ns"), (0, -3, "we"), (0, 3, "we")):
            P.put(fx + dx, fy, fz + dz, block(corners if corners[0] in ("logs", "log") else ("logs", wood), axis))
        plan = {"kind": kind, "fire": [fx, fy, fz], "open": True}
        return P, plan, wood

    if kind == "yard":
        kind = "pen"                        # the same fence; its gate where it is told (before the house's door)
        if walls[0] not in ("wattle",) and not args.walls:
            walls = ("wattle", "sticks")
    if kind == "pen":
        # A rough-hewn fence (axe, 2 logs and 2 sticks make 8; stone age) round the yard, a gate in the middle of the
        # front; the fence pieces are reckoned by the game from their neighbours once set (Placing.cs).
        # Or a wattle of sticks (walls=wattle: a knife and 5 sticks make 5; the gate 3 sticks): lighter, for gardens.
        wattle = walls[0] == "wattle"
        fence = "wattle-sticks-ew-free" if wattle else "roughhewnfence-%s-ew-free" % wood
        gx, gz = {"s": (x0 + w // 2, z1), "n": (x0 + w // 2, z0), "e": (x1, z0 + d // 2), "w": (x0, z0 + d // 2)}[door]
        if args.gate:
            gx, gz = [int(round(float(v))) for v in args.gate.split(",")][:2]
            door = "s" if gz == z1 else "n" if gz == z0 else "e" if gx == x1 else "w"
        edge = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
        for x, z in sorted(edge, key=lambda c: math.atan2(c[1] - (z0 + z1) / 2.0, c[0] - (x0 + x1) / 2.0)):
            if (x, z) == (gx, gz):
                gt = "n" if door in ("n", "s") else "w"
                P.put(x, y0, z, ("wattlegate-sticks-%s-closed-left-free" % gt) if wattle else
                      "roughhewnfencegate-%s-%s-closed-free" % (wood, gt))
            else:
                P.put(x, y0, z, fence)
        plan = {"kind": kind, "front": NAMES[door], "gate": [gx, y0, gz], "open": True}
        return P, plan, wood

    if kind in OPEN_KINDS:
        # Posts at the corners and every third block round the edge, a roof on them; the front (door side) open. The
        # smithy closes its back wall (the wind off the forge), the stall has a counter of logs along its front.
        back = {"s": "n", "n": "s", "e": "w", "w": "e"}[door]
        t = y0 + h - 1
        edge = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
        for x, z in edge:
            corner = x in (x0, x1) and z in (z0, z1)
            post = corner or ((x - x0) % 3 == 0 and z in (z0, z1) and x != x1 - 1) or ((z - z0) % 3 == 0 and x in (x0, x1) and z != z1 - 1)
            on_back = (back == "n" and z == z0) or (back == "s" and z == z1) or (back == "w" and x == x0) or (back == "e" and x == x1)
            for y in range(y0, y0 + h):
                if post:
                    P.put(x, y, z, block(corners, "ud"))
                elif kind == "smithy" and on_back:
                    P.put(x, y, z, block(walls, "ud"))
        if kind == "stall":
            front = {"s": [(x, z1) for x in range(x0 + 1, x1)], "n": [(x, z0) for x in range(x0 + 1, x1)],
                     "e": [(x1, z) for z in range(z0 + 1, z1)], "w": [(x0, z) for z in range(z0 + 1, z1)]}[door]
            for x, z in front:
                P.put(x, y0, z, block(walls, "we" if door in ("n", "s") else "ns"))
        shape = args.roof_shape or "gable"
        ridge = args.ridge or ("x" if w >= d else "z")
        if shape == "shed":
            top = shed_roof(P, x0, z0, w, d, t, roofmat, back, walls)
        elif shape == "hip" and min(w, d) >= 4:
            top = hip_roof(P, x0, z0, w, d, t, roofmat, support=block(corners, "ud"))
        else:
            shape = "gable"
            top = gable_roof(P, x0, z0, w, d, t, roofmat, walls, ridge == "x", half_overhang=args.overhang != "none")
        if top - y0 > 6:
            P.notes.append("the ridge is %d above the ground: lay a floor at the top of the posts (or scaffolding) first" % (top - y0))
        plan = {"kind": kind, "shape": shape, "ridge": ridge, "front": NAMES[door], "open": True}
        if getattr(args, "furnishing", None) == "dining":
            if w < 9 or d < 9:
                raise ValueError("общая столовая: не меньше 9×9 для двух рядов и проходов")
            tables, seats = [], []
            for zz in (z0+2, z1-2):
                for xx in range(x0+2, x1-1, 2):
                    P.put(xx, y0, zz, "table-normal")
                    tables.append([xx, y0, zz])
                    for bz in (zz-1, zz+1):
                        P.put(xx, y0, bz, "plankslab-%s-down-free" % wood)
                        seats.append([xx, y0, bz])
            plan.update(purpose="dining", tables=tables, seats=seats, capacity=len(seats))
            P.notes.append("two table rows; benches beside them; central and side passages stay open")
        return P, plan, wood

    gap, holes = walls_of(P, x0, y0, z0, w, d, h, mats, door, door_w, windows, frame_every)
    if kind == "barn":
        # A drive-through: a second door opposite.
        opp = {"s": "n", "n": "s", "e": "w", "w": "e"}[door]
        g2, _ = walls_of(Plan(), x0, y0, z0, w, d, h, mats, opp, door_w, "none", 0)
        for (gx, gz) in g2:
            for y in (y0, y0 + 1):
                P.drop(gx, y, gz)
        gap |= g2

    t = y0 + h - 1
    rx0, rz0, rw, rd = x0, z0, w, d              # the roof's ring: the walls', or the upper storey's
    storeys = int(getattr(args, "storeys", None) or 1)
    stair = []
    jetty = getattr(args, "jetty", None)
    if storeys >= 2 and kind in ("house", "longhouse", "workshop", "storehouse"):
        fl = floor or (("planks", wood) if wood else None)
        if fl is None:
            raise ValueError("второй этаж — из чего пол: floor=planks:<порода>")
        jside = {"yes": door, "true": door}.get(str(jetty or "").lower(), jetty if jetty in ("n", "s", "e", "w") else None)
        rx0, rz0, rw, rd, t, stair = upper_storey(
            P, x0, y0, z0, w, d, h, door, mats, block(fl, "ud"), wood_in(fl, wood) or wood,
            corners if corners[0] in ("logs", "log", "debarked", "debarkedlog") else ("logs", wood),
            int(getattr(args, "upper_height", None) or 2), jside, windows, frame_every)
        P.notes.append("второй этаж: перекрытие на %d, лестница из %d ступеней вдоль задней стены%s" % (
            y0 + h, len(stair), ", верх вынесен на блок к %s" % NAMES[jside] if jside else ""))
        if jside == door:
            args.porch = "no"                     # the jetty itself shelters the door
    shape = args.roof_shape or st.get("roofShape") or pick(rng, None, ["gable", "gable", "hip"] if w >= 5 and d >= 5 else ["gable"])
    if shape == "hip" and min(w, d) < 4:
        shape = "gable"
    ridge = args.ridge or ("x" if w >= d else "z")
    gable_fill = corners if kind in ("barn", "storehouse") else (lower or walls) if False else walls
    if getattr(args, "gable", None):
        gable_fill = part(args.gable)               # the gable ends of their own (17.11, the village architect)
    if shape == "gable":
        top = gable_roof(P, rx0, rz0, rw, rd, t, roofmat, gable_fill, ridge == "x", half_overhang=args.overhang != "none")
    elif shape == "hip":
        top = hip_roof(P, rx0, rz0, rw, rd, t, roofmat, support=block(corners, "ud"))
    elif shape == "shed":
        top = shed_roof(P, rx0, rz0, rw, rd, t, roofmat, {"s": "n", "n": "s", "e": "w", "w": "e"}[door], gable_fill)
    else:
        top = flat_roof(P, rx0, rz0, rw, rd, t, roof)

    # A chimney at a gable end (inside the wall line), or none.
    chim = args.chimney if args.chimney not in (None, "") else (pick(rng, None, ["none", "yes"], [1, 1]) if kind in ("house", "longhouse", "workshop", "hut") else "none")
    if chim not in ("none", "no"):
        cm = part(chim) if chim not in ("yes",) else (foundation or (("cobble", rock) if rock else None))
    if chim not in ("none", "no") and cm is None:
        P.notes.append("no chimney: the village's rock is not known (survey; the style's rock)")
        chim = "none"
    if chim not in ("none", "no"):
        if ridge == "x":
            cx, cz = (x0 + 1 if door != "w" else x1 - 1), z0 + d // 2
        else:
            cx, cz = x0 + w // 2, (z0 + 1 if door != "n" else z1 - 1)
        chimney(P, cx, cz, t + 1, top, cm, reach_top=y0 + 5)
        if top + 1 > y0 + 5:
            P.notes.append("the chimney ends level with the ridge: a block higher is out of the bot's reach from the floor")

    # A porch on the door side, or none.
    want_porch = args.porch if args.porch not in (None, "") else pick(rng, None, ["no", "yes"], [3, 2]) if kind in ("house", "longhouse", "workshop") else "no"
    if want_porch == "yes" and door:
        porch(P, x0, y0, z0, w, d, h, door, corners, roofmat, beam_code if args.beams != "none" else None, door_cells=gap)

    # Beams: plates under the eaves, or a whole timber frame drawn on the walls.
    bstyle = args.beams if args.beams not in (None, "") else pick(rng, None, ["none", "plates", "fachwerk"], [2, 2, 1])
    if bstyle == "fachwerk":
        beams_fachwerk(P, x0, y0, z0, w, d, h, beam_code, 3, [(gx, y0, gz) for gx, gz in gap], holes,
                       skip=(door,) if want_porch == "yes" else ())
    elif bstyle == "plates":
        beams_plates(P, x0, y0, z0, w, d, h, beam_code)

    # Inside: stores along the walls (storehouse), a bed (houses) — off the stair, what is under it and the cell before its
    # first step (23.11.2026: chests on the steps of a store; a bed before the first step of a narrow house).
    stair_keep = {(c[0], c[2]) for c in stair}
    if len(stair) > 1:
        stair_keep.add((2 * stair[0][0] - stair[1][0], 2 * stair[0][2] - stair[1][2]))
    plan = {"kind": kind}
    if kind == "storehouse" and args.stores == "none":
        P.notes.append("an empty storehouse: chests and crates go in once it stands")
    elif kind == "storehouse":
        sk = args.stores or "stationarybasket"
        if sk not in STORE_KINDS:
            raise ValueError("stores: %s" % " | ".join(STORE_KINDS + ("none",)))
        tiers = max(1, min(2, int(getattr(args, "tiers", None) or 1)))
        n_crates = max(0, int(getattr(args, "crates", None) or 0))
        # A basket's suffix faces the room (the plan's own way, storeput.sided); a chest's (a trunk's) suffix is its back,
        # the wall it stands against (orientation_rules.json «chest-<s>: back s, front opposite»; 17.11 the village
        # architect's check: a chest-south by the north wall faced the wall).
        chest = sk in ("chest", "trunk")
        # Not in the corners: a store there faces the next one along the side wall (17.11 the architect's check:
        # «перед сундуком не встать» at every corner of a storehouse wing).
        # The side walls keep the cell next to each corner free too: with stores on both walls by a corner its floor cell
        # was shut in between two (17.11 «Медная Гавань»: «4 клеток пола внутри не достать» on all three of the
        # architect's rounds of a 9×10 storehouse — a fault of this generator, not of the answer).
        # The stair kept clear: its steps, what is under them, the cell before the first one (23.11.2026 «Проба», the big
        # store: chests along the back wall took the first step's place and stood under the rest — «ступеньки начинаются
        # с сундуков», no way up without a jump).
        keep = set(stair_keep)
        lines = [[(x, z0 + 1, "north" if chest else "south") for x in range(x0 + 2, x1 - 1)],
                 [(x, z1 - 1, "south" if chest else "north") for x in range(x0 + 2, x1 - 1)],
                 [(x0 + 1, z, "west" if chest else "east") for z in range(z0 + 3, z1 - 2)],
                 [(x1 - 1, z, "east" if chest else "west") for z in range(z0 + 3, z1 - 2)]]

        def clear(x, z):
            return (x, z) not in keep and not any(abs(x - gx) + abs(z - gz) <= 1 for gx, gz in gap)
        # Crates — one kind of thing each, for what the village holds in bulk — on the side walls first (the long walls
        # keep the chests and trunks), from the far end of each line.
        crate_at = set()
        for line in (lines[2], lines[3], lines[0], lines[1]):
            for x, z, s in reversed(line):
                if len(crate_at) < n_crates and clear(x, z):
                    crate_at.add((x, z))
        runs = []
        for line in lines:
            cur = []
            for c in line:
                if clear(c[0], c[1]) and (c[0], c[1]) not in crate_at:
                    cur.append(c)
                else:
                    if cur:
                        runs.append(cur)
                    cur = []
            if cur:
                runs.append(cur)
        places = [(x, z, "crate", None) for line in lines for x, z, s in line if (x, z) in crate_at]
        for run in runs:
            i = 0
            while i < len(run):
                x, z, s = run[i]
                if sk == "trunk" and i + 1 < len(run):
                    # Two cells: the game's multiblock from the cell it is set at — north +x, east +z, south −x, west −z
                    # (chest-trunk.json; Placing.cs MultiCells): set at the lower of the pair on n/e, the higher on s/w.
                    a, b = run[i], run[i + 1]
                    at, other = (a, b) if s in ("north", "east") else (b, a)
                    places.append((at[0], at[1], "trunk-%s" % s, (other[0], other[1])))
                    i += 2
                    continue
                kind1 = "chest" if sk == "trunk" else sk
                places.append((x, z, "%s-%s" % (kind1, s) if kind1 in ("stationarybasket", "chest") else kind1, None))
                i += 1
        # The stores are PLACES, not blocks of the build (24.11.2026, the player after the 100-resident test: «архитектор
        # сразу поставил сундуки, ящики — логическая ошибка; собирать постройки из того, что есть»): the store stands and
        # is used as soon as its walls and roof are up; a basket, a crate, a chest goes on its place when the village
        # makes one (`village store add x,y,z`). Before, the first store asked 22 crates and was never built.
        n = 0
        storage = []
        for tier in range(tiers):
            y = y0 + tier
            for x, z, code, other in places:
                if tier and (P.has(x, y, z) or (other and P.has(other[0], y, other[1]))
                             or code.startswith("stationarybasket")):
                    continue                # (a basket is no thing to stand another on; a cell the walls took stays theirs)
                what = code.split("-")[0]
                storage.append({"at": [x, y, z], "what": what, "code": code,
                                "hint": "место под %s — поставить, когда деревня сделает" % STORE_RU.get(what, what),
                                "cap": 1})
                n += 1
        counts = {}
        for _, _, code, _ in places:
            k = code.split("-")[0]
            counts[k] = counts.get(k, 0) + 1
        plan["storage"] = (plan.get("storage") or []) + storage
        P.notes.append("%d places for stores inside (%s%s): not built — set when the village makes them "
                       "(village store add x,y,z «что в нём»)" % (
                           n, ", ".join("%s ×%d" % kv for kv in sorted(counts.items())), ", два яруса" if tiers > 1 else ""))
        plan["stores"] = [{"at": [x, y0, z], "code": code, "other": [other[0], y0, other[1]] if other else None}
                          for x, z, code, other in places]
    if stair:
        plan["stair"] = [list(c) for c in stair]
    if kind in ("hut", "house", "longhouse"):
        bx, bz = (x0 + 1, z0 + 1) if door in ("s", "e") else (x1 - 1, z1 - 1)
        fx, fz = (bx + 1, bz) if door in ("n", "s") else (bx, bz + 1)
        if door in ("n", "w"):
            fx, fz = (bx - 1, bz) if door in ("n", "s") else (bx, bz - 1)
        if (bx, bz) in stair_keep or (fx, fz) in stair_keep:
            # Along the side wall instead (the head in its corner): a narrow house's stair begins where the feet were.
            fx, fz = (bx, bz + (1 if bz == z0 + 1 else -1)) if fz == bz else (bx + (1 if bx == x0 + 1 else -1), bz)
        facing = {(0, -1): "south", (0, 1): "north", (1, 0): "west", (-1, 0): "east"}[(bx - fx, bz - fz)]
        plan["bed"] = {"head": [bx, y0, bz], "feet": [fx, y0, fz], "code": "bed-hay", "side": facing}
        # No firewood piles inside a house (16.11: «полленицы внутри домов не делать … это плохое решение, его не
        # нужно держать в правилах как шаблон для домов»): firewood lies in the woodshed and the woodpile by the store.

    if door:
        dcells = sorted(gap)
        dx, dz = dcells[0]
        ox, oz = SIDES[door]
        plan["door"] = {"at": [dx, y0, dz], "code": door_code, "stand": [dx + ox * 2, y0, dz + oz * 2], "side": NAMES[door]}
        if door_w > 1:
            P.notes.append("the second door cell at %s stays open (one door per plan): a second door order there" % (dcells[1],))
    if top - y0 > 6:
        P.notes.append("the ridge is %d above the floor: the bot reaches about 4.5 blocks from its eyes; lay a floor at the top of the walls (or scaffolding) first" % (top - y0))
    plan.update({"shape": shape, "ridge": ridge, "windows": windows, "beamsStyle": bstyle, "porch": want_porch, "chimney": chim})
    if daubed:
        plan["daubWalls"] = True
    return P, plan, wood


def show(P, plan, x0, y0, z0, w, d):
    """The building from above (top block of each column) and from the door side."""
    keys = {}
    legend = []

    def ch(code):
        if code not in keys:
            sym = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"[len(keys) % 62]
            keys[code] = sym
            legend.append("%s %s" % (sym, code))
        return keys[code]
    xs = [k[0] for k in P.code] + [x0, x0 + w - 1]
    zs = [k[2] for k in P.code] + [z0, z0 + d - 1]
    ys = [k[1] for k in P.code]
    out = ["from above (north up):"]
    for z in range(min(zs), max(zs) + 1):
        row = ""
        for x in range(min(xs), max(xs) + 1):
            col = [(y, c) for (cx, y, cz), c in P.code.items() if cx == x and cz == z]
            row += ch(max(col)[1]) if col else "."
        out.append("  " + row)
    side = plan.get("door", {}).get("side", "south")
    out.append("from the %s (the door side), top down:" % side)
    for y in range(max(ys), min(ys) - 1, -1):
        row = ""
        if side in ("south", "north"):
            rng_ = range(min(xs), max(xs) + 1) if side == "south" else range(max(xs), min(xs) - 1, -1)
            for x in rng_:
                col = [(cz, c) for (cx, cy, cz), c in P.code.items() if cx == x and cy == y]
                row += ch((max(col) if side == "south" else min(col))[1]) if col else "."
        else:
            rng_ = range(max(zs), min(zs) - 1, -1) if side == "east" else range(min(zs), max(zs) + 1)
            for z in rng_:
                col = [(cx, c) for (cx, cy, cz), c in P.code.items() if cz == z and cy == y]
                row += ch((max(col) if side == "east" else min(col))[1]) if col else "."
        out.append("  %3d %s" % (y, row))
    out.append("legend: " + "; ".join(legend))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bot", default=None)
    ap.add_argument("--kind", default="house", choices=sorted(KINDS))
    ap.add_argument("--at", required=True)
    ap.add_argument("--size")
    ap.add_argument("--height", type=int)
    ap.add_argument("--furnishing", choices=["dining"])
    ap.add_argument("--seed", type=int)
    ap.add_argument("--style", default="village")
    ap.add_argument("--name")
    for k in ("walls", "lower", "corners", "frame", "foundation", "floor", "roof", "chimney", "beam-wood", "stores"):
        ap.add_argument("--" + k)
    ap.add_argument("--crates", type=int, help="storehouse: that many of its stores are crates (one kind of thing each)")
    ap.add_argument("--tiers", type=int, choices=[1, 2], help="storehouse: stores stood two high")
    ap.add_argument("--roof-shape", choices=["gable", "hip", "shed", "flat"])
    ap.add_argument("--ridge", choices=["x", "z"])
    ap.add_argument("--overhang", choices=["half", "none"], default="half")
    ap.add_argument("--door", choices=["n", "s", "e", "w"])
    ap.add_argument("--gate", help="x,z: a pen's (a yard's) gate cell on its edge")
    ap.add_argument("--door-kind")
    ap.add_argument("--windows", choices=["pairs", "single", "none"])
    ap.add_argument("--porch", choices=["yes", "no"])
    ap.add_argument("--beams", choices=["none", "plates", "fachwerk"])
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    if a.bot:
        os.environ["CLAUDEBOT_BOT"] = str(a.bot)
    a.at = [int(round(float(v))) for v in a.at.split(",")]
    a.size = tuple(int(v) for v in a.size.split(",")) if a.size else None
    if a.size and (a.size[0] < 3 or a.size[1] < 3 or a.size[0] > 16 or a.size[1] > 16):
        sys.exit("--size from 3,3 to 16,16")
    try:
        P, plan, wood = design(a)
    except ValueError as e:
        sys.exit("cannot design it: %s" % e)
    x0, y0, z0 = a.at
    w, d = a.size or KINDS[a.kind]["size"]
    name = a.name or a.kind
    cells = P.cells()
    plan.update({"name": name, "origin": [x0, y0, z0], "size": [w, d], "cells": cells, "replace": True})
    import planstock
    cells = planstock.normalize(plan)["cells"]         # (stock is never a cell of the plan: its places)
    if P.beams:
        plan["beams"] = P.beams
    if P.dig:
        plan["dig"] = P.dig
    door_code = plan.get("door", {}).get("code", "")
    plan["materials"] = house.materials(cells, door_code, "hay" if plan.get("bed") else "none")
    if plan.get("daubWalls"):
        plan["daub"] = [c[:3] for c in cells if str(c[3]).startswith("wattle-sticks")]
        plan["materials"]["raw daub, 8 a wall cell (soil, 2 dry grass, sand and clay make 8)"] = 8 * len(plan["daub"])
    if P.beams:
        n = sum(math.ceil(math.dist(b[:3], b[3:6])) for b in P.beams)
        plan["materials"]["support beams (%s): saw + debarked log = 3; %d beams" % (P.beams[0][6].split("-", 1)[1], len(P.beams))] = n
    plan["notes"] = P.notes
    folder = house.plans_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    print("plan %s (%s %dx%d, %s roof%s, door %s, windows %s, beams %s%s): %d cells%s%s" % (
        path, a.kind, w, d, plan.get("shape", "-"), " along " + plan["ridge"] if plan.get("ridge") else "", plan.get("door", {}).get("side", "-"),
        plan.get("windows", "-"), plan.get("beamsStyle", "-"), ", porch" if plan.get("porch") == "yes" else "", len(cells),
        ", %d beams" % len(P.beams) if P.beams else "", ", dig %d first" % len(P.dig) if P.dig else ""))
    print("build: %sbuild plan=%s%s" % ("dig plan=%s, then " % name if P.dig else "", name, ", then beam plan=%s" % name if P.beams else ""))
    print("materials:")
    for k, v in plan["materials"].items():
        print("  %s: %s" % (k, v))
    for n in P.notes:
        print("note: " + n)
    if a.show:
        for line in show(P, plan, x0, y0, z0, w, d):
            print(line)


if __name__ == "__main__":
    main()
