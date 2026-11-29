"""A building copied from the world (13.11, «Проба», «Зарево»: the elder said «построил образец дома,
возьмите его как пример и постройте ещё 2 рядом», and Гостомысл could only draw a hut of his own). A resident looks at a
house that stands — a player's or anyone's — and takes it as a sample; then builds copies of it, turned to face another way
if he likes, with the build he builds his own drafts with (`build plan=`, Housing.cs).

The sample: every block a hand set (not the ground, grass, a tree) joined to the point shown, the floor laid under it
included, kept relative to its north-west corner at ground level and to the side it opens on (its door, or the gap in its
wall where one goes in). Its door and bed are kept as the plan's door and bed (the build sets them as a player does).
What a look does not see stays out: the contents of chests, the text of a sign, support beams, chiselled blocks.

Pure functions here (tested by operations/copy-building/test_copybuild.py); the orders are macros.s_sample."""
import re

SIDES = ("n", "e", "s", "w")                 # clockwise, as seen from above (x east, z south)
VEC = {"n": (0, -1), "e": (1, 0), "s": (0, 1), "w": (-1, 0)}
FULL = {"n": "north", "e": "east", "s": "south", "w": "west"}
SHORT = {v: k for k, v in FULL.items()}
RU = {"n": "север", "e": "восток", "s": "юг", "w": "запад"}

# What the world grew, not a hand: left out of a sample. A log of a tree is log-grown/-resin; a log a hand set is log-placed.
NATURAL = re.compile(
    r"^(air$|unseen-body$|water|saltwater|lava|boilingwater|ice|lakeice|glacierice|packedglacierice|snowlayer|snowblock|"
    r"soil-|forestfloor|rock-|gravel-|sand-|muddygravel|clay-|rawclay-|peat-|crackedrock|obsidian|ore-|crystalizedore|"
    r"tallgrass|flower-|fern|leaves|leavesbranchy|leavesnarrow|log-grown|log-resin|logsection-grown|treestump|"
    r"loosestones|looseflints|looseboulders|loosestick|looseores|loosegears|loose|mushroom|fruitingbush|bigberrybush|"
    r"berrybush|sapling|wildvine|vine|tallplant|aquatic|seaweed|coral|kelp|waterlily|cattail|reeds|papyrus|horsetail|"
    r"bamboo|crop-|lichen|moss|stalag|wildbeehive|beehive-wild|fruittree-|fruittreebranch|fruittreeleaves|fruittreestem)")
# A floor a hand laid in the ground (packed earth, a path, tilled soil): part of a house under its walls, but a path also
# runs off to the next house — joined only within the house's own square.
GROUNDISH = re.compile(r"^(packeddirt|stonepath|farmland|path|mudbrick-?floor|dirtpath)")
# The other half of a block the game sets itself (a door's upper part, a bed's foot is set with the head).
SELF_SET = re.compile(r"^(multiblock|meta-)")
# Things hung on a wall or set on a block: last of all, when what holds them is there.
HANGS = re.compile(r"^(ladder-|torch|torchholder|lantern|shelf|toolrack|tapestry|painting|sign-|moldrack|bookshelf|"
                   r"chandelier|wallclock|slantedroofing|roofing|thatch-?roof)")
DOOR = re.compile(r"^door-")
BED = re.compile(r"^bed-([a-z]+)-(head|feet)-(north|east|south|west)")
WOODS = ("oak", "maple", "pine", "birch", "acacia", "kapok", "baldcypress", "larch", "redwood", "ebony", "walnut",
         "purpleheart", "aged", "crimsonkingmaple", "greenspirecypress")
FENCES = re.compile(r"^(woodenfence|fence|wattle-|roughhewnfence-|palisade|drystonefence|stonefence)")

LIMIT_XZ = 24           # a sample at most 24 x 24 blocks
LIMIT_Y = 16            # and 16 high


DOOR_STATE = {"north", "east", "south", "west", "n", "e", "s", "w", "ns", "we", "opened", "open", "closed", "left", "right",
              "free", "snow", "snow2", "snow3", "up", "down"}


def door_item(code):
    """The door as one carries it: the placed block's code without its turn and state (an old door's
    door-<kind>-north-closed-left is the item door-<kind>; door-crude and door-solid-oak stay as they are). The build
    (Housing.cs PutDoor) sets it turned to where the builder stands."""
    parts = str(code).split("-")
    return "-".join(parts[:2] + [p for p in parts[2:] if p not in DOOR_STATE])


def natural(code):
    return bool(NATURAL.match(str(code or "air")))


def made(code):
    return not natural(code)


# ---- the structure in a look ----

def _neighbours18(p):
    x, y, z = p
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if (dx, dy, dz) != (0, 0, 0) and abs(dx) + abs(dy) + abs(dz) <= 2:
                    yield (x + dx, y + dy, z + dz)


def seed_of(cells, point, reach=3):
    """The made block at the point, or the nearest one within reach (the point is where one stood or looked)."""
    point = tuple(int(v) for v in point)
    if made(cells.get(point, "air")) and not GROUNDISH.match(cells[point]):
        return point
    best = None
    for p, c in cells.items():
        if not made(c) or GROUNDISH.match(c):
            continue
        d = max(abs(p[i] - point[i]) for i in range(3))
        if d <= reach and (best is None or (d, p) < best[0]):
            best = ((d, p), p)
    return best[1] if best else None


def structure(cells, seed):
    """The blocks of the building at seed: the made blocks joined to it (by face or edge), then the made blocks within
    its own square from one below its lowest block up (the floor laid in the ground). cells: (x,y,z) -> code."""
    if seed is None:
        return set()
    body, todo = {seed}, [seed]
    while todo:
        p = todo.pop()
        for q in _neighbours18(p):
            if q in body:
                continue
            c = cells.get(q)
            if c is None or not made(c) or GROUNDISH.match(c):
                continue
            body.add(q)
            todo.append(q)
    xs, ys, zs = [p[0] for p in body], [p[1] for p in body], [p[2] for p in body]
    x0, x1, z0, z1, y0 = min(xs), max(xs), min(zs), max(zs), min(ys)
    for p, c in cells.items():
        if p not in body and made(c) and x0 <= p[0] <= x1 and z0 <= p[2] <= z1 and p[1] >= y0 - 1:
            body.add(p)
    return body


def bbox(points):
    xs, ys, zs = [p[0] for p in points], [p[1] for p in points], [p[2] for p in points]
    return min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)


def ground_level(cells, box):
    """The y of the first air over the ground round the building: the most common one over the ring of columns just outside
    its square (as `site` gives a corner: at floor level). None when the look shows no ground there."""
    x0, y0, z0, x1, y1, z1 = box
    ring = [(x, z) for x in range(x0 - 1, x1 + 2) for z in (z0 - 1, z1 + 1)] + \
           [(x, z) for z in range(z0, z1 + 1) for x in (x0 - 1, x1 + 1)]
    ys = sorted({p[1] for p in cells})
    counts = {}
    for x, z in ring:
        top = None
        for y in reversed(ys):
            c = cells.get((x, y, z))
            if c is not None and natural(c) and re.match(r"^(soil-|forestfloor|rock-|gravel-|sand-|clay-|rawclay-|peat-|muddygravel)", c):
                top = y
                break
        if top is not None:
            counts[top + 1] = counts.get(top + 1, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda y: (counts[y], -y))


def _wall(rel, x, z):
    return (x, 0, z) in rel or (x, 1, z) in rel


def openings(rel, size):
    """The ways in at the ground: cells with a wall on both hands and nothing before and behind, the outside free of walls
    out to the edge and another wall further in. [(x, z, side)], side — where the way leads out."""
    w, d = size
    out = []
    for x in range(w):
        for z in range(d):
            if _wall(rel, x, z):
                continue
            for side in SIDES:
                vx, vz = VEC[side]
                if not (_wall(rel, x - vz, z + vx) and _wall(rel, x + vz, z - vx)):
                    continue             # the wall runs across the way out on both hands
                if _wall(rel, x + vx, z + vz) or _wall(rel, x - vx, z - vz):
                    continue
                ahead = [(x + vx * i, z + vz * i) for i in range(1, max(w, d) + 1)
                         if 0 <= x + vx * i < w and 0 <= z + vz * i < d]
                behind = [(x - vx * i, z - vz * i) for i in range(1, max(w, d) + 1)
                          if 0 <= x - vx * i < w and 0 <= z - vz * i < d]
                if any(_wall(rel, a, b) for a, b in ahead) or not any(_wall(rel, a, b) for a, b in behind):
                    continue
                out.append((x, z, side))
    return out


def front_side(rel, size, door=None):
    """The side the building opens on: its door's, else the side with the most ways in at the ground, else south.
    rel: (dx,dy,dz) -> code with dy 0 = ground level."""
    if door:
        return door["side"]
    count = {}
    for _x, _z, side in openings(rel, size):
        count[side] = count.get(side, 0) + 1
    return max(count, key=lambda s: (count[s], -SIDES.index(s))) if count else "s"


def take(cells, point, name):
    """A sample from one look: (sample, error). sample is a dict to save as a plan file of kind «sample»."""
    seed = seed_of(cells, point)
    if seed is None:
        return None, "у этой точки нет поставленных блоков (стен, пола, крыши) — встань у самой постройки и дай точку её стены"
    body = structure(cells, seed)
    box = bbox(body)
    x0, y0, z0, x1, y1, z1 = box
    w, d, h = x1 - x0 + 1, z1 - z0 + 1, y1 - y0 + 1
    g = ground_level(cells, box)
    if g is None:
        g = min(p[1] for p in body if not GROUNDISH.match(cells[p])) if any(not GROUNDISH.match(cells[p]) for p in body) else y0
    rel, door, bed = {}, None, None
    for p in body:
        c = str(cells[p]).removeprefix("game:")
        q = (p[0] - x0, p[1] - g, p[2] - z0)
        if SELF_SET.match(c):
            continue
        m = BED.match(c)
        if m:
            if m.group(2) == "head":
                side = SHORT[m.group(3)]
                bed = {"head": list(q), "feet": [q[0] + VEC[side][0], q[1], q[2] + VEC[side][1]], "code": "bed-" + m.group(1), "side": FULL[side]}
            continue
        if DOOR.match(c):
            if door is None or q[1] < door["at"][1]:
                door = {"at": list(q), "code": door_item(c)}
            continue
        rel[q] = c
    if door:
        door.update(_door_way(rel, door["at"], (w, d)))
    # A sample without a door or a bed (14.11 «Проба»: the elder's house had neither, and the copy stood with a gap and no
    # place to sleep — nothing to live in): a crude door in its way in, a hay bed by the wall farthest from it.
    if door is None:
        door = _added_door(rel, (w, d))
    if bed is None and door is not None:
        bed = _added_bed(rel, (w, d), door)
    face = front_side(rel, (w, d), door)
    sample = {"kind": "sample", "name": name, "from": list(seed), "origin": [x0, g, z0], "size": [w, d], "height": h,
              "below": g - y0, "face": face, "door": door, "bed": bed,
              "rel": [[q[0], q[1], q[2], c] for q, c in sorted(rel.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0]))]}
    return sample, None


ADDED_DOOR = "door-crude"       # what a copy gets in a way in that had none: the door anyone can make from sticks
ADDED_BED = "bed-hay"           # and a bed: hay, cut with a scythe or a knife


def _added_door(rel, size):
    """A door for a way in at the ground (openings), the one on the most opened side nearest its middle: {at, code,
    side, stand, added} or None (no way in found)."""
    ways = openings(rel, size)
    if not ways:
        return None
    face = front_side(rel, size)
    w, d = size
    on = [o for o in ways if o[2] == face] or ways
    x, z, _side = min(on, key=lambda o: abs(o[0] - (w - 1) / 2.0) + abs(o[1] - (d - 1) / 2.0))
    door = {"at": [x, 0, z], "code": ADDED_DOOR, "added": True}
    door.update(_door_way(rel, door["at"], size))
    return door


def _added_bed(rel, size, door):
    """A hay bed inside, by the wall farthest from the door: two free floor cells in a row, the feet toward the door.
    {head, feet, code, side, added} or None (no room)."""
    w, d = size
    free = {(x, z) for x in range(1, w - 1) for z in range(1, d - 1) if not _wall(rel, x, z)}
    dx, dz = door["at"][0], door["at"][2]
    best = None
    for (x, z) in free:
        for side in SIDES:
            vx, vz = VEC[side]
            f = (x + vx, z + vz)
            if f not in free:
                continue
            far = abs(x - dx) + abs(z - dz)
            closer = abs(f[0] - dx) + abs(f[1] - dz) < far       # the feet toward the door
            key = (far, closer)
            if best is None or key > best[0]:
                best = (key, (x, z), f, side)
    if best is None:
        return None
    _k, h, f, side = best
    return {"head": [h[0], 0, h[1]], "feet": [f[0], 0, f[1]], "code": ADDED_BED, "side": FULL[side], "added": True}


def _door_way(rel, at, size):
    """The door's outside: the cell beside it, along the wall's thickness, that is outside the walls (further from the
    middle, or the one with no wall beyond it). Returns {"side", "stand"} relative."""
    w, d = size
    cx, cz = (w - 1) / 2.0, (d - 1) / 2.0
    best = None
    for side in SIDES:
        vx, vz = VEC[side]
        q = (at[0] + vx, at[1], at[2] + vz)
        back = (at[0] - vx, at[1], at[2] - vz)
        if q in rel or back in rel:
            continue                     # along the wall: the wall goes on there
        out = (at[0] + vx - cx) * vx + (at[2] + vz - cz) * vz
        if best is None or out > best[0]:
            best = (out, side)
    side = best[1] if best else "s"
    return {"side": side, "stand": [at[0] + 2 * VEC[side][0], at[1], at[2] + 2 * VEC[side][1]]}


# ---- turning and setting down ----

def turns(from_side, to_side):
    """Quarter turns clockwise taking the side from_side to to_side."""
    return (SIDES.index(to_side) - SIDES.index(from_side)) % 4


def turn_side(side, k):
    return SIDES[(SIDES.index(side) + k) % 4]


def turn_code(code, k):
    """A block's code turned k quarter turns clockwise: north/east/south/west parts turn, ns/we swap on an odd turn (logs,
    beams, troughs, ridges), a fence's links turn letter by letter, a gate's n/w swaps; the rest stays."""
    k %= 4
    if not k:
        return code
    parts = str(code).split("-")
    fence = bool(FENCES.match(code))
    gate = re.match(r"^[a-z]*gate-", code) is not None
    out = []
    for i, part in enumerate(parts):
        if i == 0:
            out.append(part)
        elif part in SHORT:
            out.append(FULL[turn_side(SHORT[part], k)])
        elif gate and part in ("n", "w") and k % 2:
            out.append("w" if part == "n" else "n")
        elif fence and part and set(part) <= set("nesw") and len(set(part)) == len(part):
            turned = {turn_side(ch, k) for ch in part}
            out.append("".join(ch for ch in "nesw" if ch in turned))
        elif part in ("ns", "we") and k % 2:
            out.append("we" if part == "ns" else "ns")
        else:
            out.append(part)
    return "-".join(out)


def turn_point(q, size, k):
    """A point of the sample's square (w x d) turned k quarter turns clockwise in the square it turns into."""
    x, y, z = q
    w, d = size
    for _ in range(k % 4):
        x, z = d - 1 - z, x
        w, d = d, w
    return (x, y, z)


def turned_size(size, k):
    return (size[1], size[0]) if k % 2 else (size[0], size[1])


def with_wood(code, wood, only=None):
    """A code with its wood made the one given (wood=: build the copy of one's own wood); not a tree's or a thing's.
    only: a set of woods — just these are changed (the others of the sample stay as they are)."""
    if not wood:
        return code
    parts = str(code).split("-")
    return "-".join(wood if i > 0 and p in WOODS and (only is None or p in only) else p for i, p in enumerate(parts))


def woods_in(sample):
    """{wood: blocks} of a sample's made blocks (its rel cells, door and bed too): what it is built of."""
    out = {}
    for c in sample.get("rel") or []:
        for i, p in enumerate(str(c[3]).split("-")):
            if i > 0 and p in WOODS:
                out[p] = out.get(p, 0) + 1
    return out


def place(sample, at, face=None, wood=None, name=None, only=None):
    """The plan of a copy: the sample turned to open on face (its own side when None), its north-west corner at at (x,y,z
    at ground level: the first air over the ground, as `site` gives one); cells in world positions, in the order of the
    build: from the bottom up, the things hung on walls and the roof last."""
    face = face or sample["face"]      # a sample's cells (rel) are relative: a mod's build never takes one for a plan
    k = turns(sample["face"], face)
    size = tuple(sample["size"])
    ax, ay, az = (int(v) for v in at)

    def world(q):
        t = turn_point(tuple(q), size, k)
        return [ax + t[0], ay + t[1], az + t[2]]
    cells = []
    for x, y, z, c in sample["rel"]:
        cells.append(world((x, y, z)) + [with_wood(turn_code(c, k), wood, only)])
    cells.sort(key=lambda c: (1 if HANGS.match(c[3]) else 0, c[1], c[2], c[0]))
    w, d = turned_size(size, k)
    plan = {"kind": "copy", "name": name, "sample": sample.get("name"), "origin": [ax, ay, az], "size": [w, d],
            "height": sample.get("height"), "face": face, "cells": cells, "replace": True}
    if sample.get("door"):
        dr = sample["door"]
        plan["door"] = {"at": world(dr["at"]), "code": with_wood(dr["code"], wood, only), "stand": world(dr["stand"]),
                        "side": FULL[turn_side(dr["side"], k)]}
    if sample.get("bed"):
        b = sample["bed"]
        plan["bed"] = {"head": world(b["head"]), "feet": world(b["feet"]), "code": b["code"],
                       "side": FULL[turn_side(SHORT[b["side"]], k)]}
    return plan


def hollow(sample, at, face=None):
    """The cells of a copy that must be empty: within its square, from ground level up to its top, not taken by its own
    blocks, door or bed (inside the walls, under the roof). World positions."""
    plan = place(sample, at, face)
    taken = {tuple(c[:3]) for c in plan["cells"]}
    for key in ("door",):
        if plan.get(key):
            a = plan[key]["at"]
            taken |= {tuple(a), (a[0], a[1] + 1, a[2])}
    if plan.get("bed"):
        taken |= {tuple(plan["bed"]["head"]), tuple(plan["bed"]["feet"])}
    ax, ay, az = plan["origin"]
    w, d = plan["size"]
    top = max([c[1] for c in plan["cells"]] + [ay])
    out = []
    for y in range(ay, top + 1):
        for z in range(az, az + d):
            for x in range(ax, ax + w):
                if (x, y, z) not in taken:
                    out.append((x, y, z))
    return out


# A plant that grows in the way (a bush with berries, a sapling): a player breaks it and goes on — the dig clears it first
# (14.11 Зарево e81: copy №1 stood over a wild cranberry bush; «1 not mine to fill» and a hole in the wall). A fruit tree is
# the village's own orchard and is never felled: the copy goes elsewhere.
CLEARABLE = re.compile(r"^(fruitingbush-|berrybush|bigberrybush|sapling-)")
FRUIT_TREE = re.compile(r"^(fruittree-|fruittreebranch|fruittreeleaves|fruittreestem)")


def site_check(sample, at, face, cells):
    """What the ground at the copy's place says: (dig, holes, others). cells: a look of the place, (x,y,z) -> code.
    dig — ground and stones inside the copy's room or under its walls to take out; holes — cells under the copy's
    ground-level blocks with nothing to stand on; others — made blocks (someone's) in the way."""
    plan = place(sample, at, face)
    dig, others = [], []
    for p in hollow(sample, at, face):
        c = cells.get(p)
        if c is None:
            continue
        if made(c) or FRUIT_TREE.match(c):
            others.append((p, c))
        elif CLEARABLE.match(c) or re.match(r"^(soil-|forestfloor|rock-|gravel-|sand-|clay-|rawclay-|peat-|muddygravel|loosestones|looseboulders)", c):
            dig.append(p)
    for x, y, z, code in plan["cells"]:
        c = cells.get((x, y, z))
        if c is not None and made(c) and c != code:
            others.append(((x, y, z), c))
        elif c is not None and FRUIT_TREE.match(c):
            others.append(((x, y, z), c))
        elif c is not None and CLEARABLE.match(c) and (x, y, z) not in dig:
            dig.append((x, y, z))           # (a wall cell over a bush: cleared before the first log goes there)
    holes = []
    ay = plan["origin"][1]
    own = {tuple(c[:3]) for c in plan["cells"]}
    for x, y, z, code in plan["cells"]:
        if y != ay or HANGS.match(code):
            continue
        below = (x, y - 1, z)
        c = cells.get(below)
        if below in own or c is None:
            continue
        if not (made(c) or re.match(GROUND_SOLID, c)):
            holes.append(below)            # air, grass, water under a wall: it would hang
    return dig, holes, others


GROUND_SOLID = r"^(soil-|forestfloor|rock-|gravel-|sand-|clay-|rawclay-|peat-|muddygravel|crackedrock)"


def materials(plan):
    """What a copy takes: code without its turning -> count (the door and the bed too)."""
    need = {}
    for c in plan.get("cells") or plan.get("rel") or []:
        k = re.sub(r"-(north|east|south|west|ud|ns|we|up|down|free|snow\d?)(?=-|$)", "", c[3])
        need[k] = need.get(k, 0) + 1
    if plan.get("door"):
        need[plan["door"]["code"]] = need.get(plan["door"]["code"], 0) + 1
    if plan.get("bed"):
        need[plan["bed"]["code"] + "-head"] = need.get(plan["bed"]["code"] + "-head", 0) + 1
    return need


def picture(sample):
    """The sample from above, its ground level: # a block, + a block above, D the door, B the bed, . nothing."""
    w, d = sample["size"]
    rel = {(c[0], c[1], c[2]): c[3] for c in sample["rel"]}
    rows = []
    door = sample.get("door") or {}
    bed = sample.get("bed") or {}
    beds = [(p[0], p[2]) for p in (bed.get("head"), bed.get("feet")) if p]
    ways = {(x, z) for x, z, _s in openings(rel, (w, d))}
    for z in range(d):
        row = ""
        for x in range(w):
            if door and (x, z) == (door["at"][0], door["at"][2]):
                row += "D"
            elif (x, z) in beds:
                row += "B"
            elif (x, z) in ways:
                row += "_"
            elif (x, 0, z) in rel or (x, 1, z) in rel:
                row += "#"
            elif any((x, y, z) in rel for y in range(2, sample.get("height") or 8)):
                row += "+"
            else:
                row += "."
        rows.append(row)
    return rows
