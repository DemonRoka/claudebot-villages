"""Погреб (cellar) for the villagers: a room dug in the ground, lined with stone, roofed with the soil dug out of it.

The game counts a room as a cellar when it is closed all round (every face of its air touches a solid block: no
door of the stone age is airtight, so the way in is shut with blocks) and no bigger than 7 x 7 x 7; soil, stone,
cobblestone and clay walls keep it cool. Food in a cellar keeps up to four times longer in summer, and a clay storage
vessel in it keeps grain twice and vegetables a third longer again. Round the villages the soil is often thin over
rock (no pickaxe in the stone age), so the cellar is a dugout: two blocks deep, its roof built over the ground.

The plan (G: the ground's top block):
  room: 3 x 3 inside, 2 high; its floor and its four walls lined with mud brick (rock stays as it is; cobblestone
        takes 4 stones a block, and loose stones are few round the villages);
  roof: a rim of soil on the walls (G+1) and the roof inside it, of the soil dug out;
  the way in: a doorway in the middle of one wall and two steps dug down to it from outside;
  the seal: the doorway's two cells shut with brick (dug out to go in, put back on going out);
  inside: four places for storage vessels in the corners, the row through the doorway free.
The room with its walls and roof lies inside one 32-block chunk (the game keeps rooms per chunk).

  python cellar.py --bot N --at x0,G,z0 --side north|south|west|east [--wall mudbrick-dark] [--name cellar-1]
        writes claudebots/N/plans/<name>.json (dig: the steps, the doorway and the room in order; cells: the lining and
        the roof; seal, inside, outside, room)
  python cellar.py check --x0 X --z0 Z --side S < scan.txt     reads a scan of the place, says whether it will do
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SIDES = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}
CHUNK = 32


def door_and_steps(x0, z0, side, depth=2):
    """The doorway's column and the step columns outward from it (one per block of depth), nearest first: [(x, z)]."""
    dx, dz = SIDES[side]
    ks = range(1, depth + 1)
    if dz:
        x = x0 + 1
        z = z0 - 1 if dz < 0 else z0 + 3
        return (x, z), [(x, z + dz * k) for k in ks]
    z = z0 + 1
    x = x0 - 1 if dx < 0 else x0 + 3
    return (x, z), [(x + dx * k, z) for k in ks]


def walls(x0, z0):
    """The wall columns round the 3 x 3 room (no corners)."""
    out = []
    for i in range(3):
        out += [(x0 + i, z0 - 1), (x0 + i, z0 + 3), (x0 - 1, z0 + i), (x0 + 3, z0 + i)]
    return out


def levels(g, depth):
    """The room's two air levels (feet, head) for a cellar `depth` blocks into the ground (1 or 2) under ground G."""
    r0 = g - depth + 1
    return r0, r0 + 1


def one_chunk(x0, g, z0, depth=2):
    """Room, walls, floor and roof in one chunk of the game."""
    r0, r1 = levels(g, depth)
    return ((x0 - 1) // CHUNK == (x0 + 3) // CHUNK and (z0 - 1) // CHUNK == (z0 + 3) // CHUNK
            and (r0 - 1) // CHUNK == (r1 + 1) // CHUNK)


def make_plan(x0, g, z0, side, wall="mudbrick-dark", name="cellar-1", keep=(), soil="soil-low-none", depth=2):
    """The plan: dig (the steps from outside, the doorway, the room, top down), cells (the floor and walls of
    cobblestone: lined where they are ground, built where they stand over it; then the roof over the room: a rim on the
    walls and the roof inside it, of the soil dug out, the rim of stone when there is too little), seal, inside.
    keep: cells [x, y, z] not to line (rock stays)."""
    r0, r1 = levels(g, depth)
    door, steps = door_and_steps(x0, z0, side, depth)
    dig = []
    for k in range(depth, 0, -1):                           # the outer step first: from the top down to its floor
        x, z = steps[k - 1]
        for y in range(g, r0 + k - 2, -1):
            dig.append([x, y, z])
    for y in range(g, r0 - 1, -1):                          # the doorway (in the ground part of the wall)
        dig.append([door[0], y, door[1]])
    cols = [(x0 + i, z0 + j) for i in range(3) for j in range(3)]
    cols.sort(key=lambda c: abs(c[0] - door[0]) + abs(c[1] - door[1]))
    for (x, z) in cols:
        for y in range(g, r0 - 1, -1):
            dig.append([x, y, z])
    stone = wall
    keep = {tuple(c) for c in keep}
    cells = []
    for (x, z) in cols:                                     # the floor
        if (x, r0 - 1, z) not in keep:
            cells.append([x, r0 - 1, z, stone])
    for y in (r0, r1):                                      # the walls, bottom row first
        for (x, z) in walls(x0, z0):
            if (x, z) == door or (x, y, z) in keep:
                continue
            cells.append([x, y, z, stone])
    dug = sum(1 for c in dig)
    rim_soil = dug >= 21                                    # soil enough for the rim and the roof
    for (x, z) in walls(x0, z0):                            # the rim on the walls, then the roof from its edge in
        cells.append([x, r1 + 1, z, soil if rim_soil else stone])
    for (x, z) in sorted(cols, key=lambda c: -(abs(c[0] - (x0 + 1)) + abs(c[1] - (z0 + 1)))):
        cells.append([x, r1 + 1, z, soil])
    seal = [[door[0], r0, door[1], stone], [door[0], r1, door[1], stone]]
    inside = [[x, r0, z] for (x, z) in ((x0, z0), (x0 + 2, z0), (x0, z0 + 2), (x0 + 2, z0 + 2))]
    dx, dz = SIDES[side]
    lined = sum(1 for c in cells if c[3] == stone)
    return {"kind": "cellar", "name": name, "room": [x0, r0, z0, x0 + 2, r1, z0 + 2], "ground": g, "depth": depth, "side": side,
            "door": [door[0], r0, door[1]], "steps": [[x, z] for x, z in steps],
            "outside": [steps[-1][0] + dx, g + 1, steps[-1][1] + dz],
            "dig": dig, "cells": cells, "seal": seal, "inside": inside, "replace": True,
            "materials": {stone: lined + len(seal), soil: len(cells) - lined}}


def make_rock_plan(x0, g, z0, side, depth=4, name="cellar-rock", lid="soil-low-none"):
    """A cellar cut into the rock (11.10, the admin: «чем глубже, тем лучше, как минимум в слой каменной породы… пол и
    стены из твёрдых блоков»): a 3 x 3 room, 2 high, its floor `depth` blocks under the ground's top block g; floor,
    walls and roof the rock itself (gaps lined, see rock_gaps). The way in: a shaft beside the middle of the room on
    `side`, from the ground down to the room's floor, a ladder of sticks on its far wall; the shaft shut on top by a lid
    block standing on the ground (dug out to go in, put back on going out: the room stays closed, a cellar).
    Rock takes a copper pickaxe: the plan says which cells are ground (a shovel) and which rock (dig.rock)."""
    r0 = g - depth                          # the room's floor level (feet), its head level r0 + 1, the roof r0 + 2
    dx, dz = SIDES[side]
    sx, sz = (x0 + 1, z0 - 1) if side == "north" else (x0 + 1, z0 + 3) if side == "south" else \
        (x0 - 1, z0 + 1) if side == "west" else (x0 + 3, z0 + 1)
    shaft = [[sx, y, sz] for y in range(g, r0 - 1, -1)]
    cols = [(x0 + i, z0 + j) for i in range(3) for j in range(3)]
    cols.sort(key=lambda c: abs(c[0] - sx) + abs(c[1] - sz))
    room = []
    for (x, z) in cols:
        room += [[x, r0 + 1, z], [x, r0, z]]
    # The ladder hangs on the shaft's far wall (the side away from the room), from the floor up to the ground's top.
    ladder = [[sx, y, sz, "ladder-stick-%s" % side] for y in range(r0, g + 1)]
    seal = [[sx, g + 1, sz, lid]]
    corners = [(x0, z0), (x0 + 2, z0), (x0, z0 + 2), (x0 + 2, z0 + 2)]
    inside = [[x, r0, z] for (x, z) in corners if abs(x - sx) + abs(z - sz) > 1]
    return {"kind": "cellar", "rock": True, "name": name, "room": [x0, r0, z0, x0 + 2, r0 + 1, z0 + 2], "ground": g,
            "depth": depth, "side": side, "shaft": [sx, sz], "door": None,
            "outside": [sx + dx, g + 1, sz + dz], "dig": shaft + room, "cells": ladder, "seal": seal,
            "inside": inside, "replace": False,
            "materials": {"ladder-stick": len(ladder), lid: 1}}


PASS = re.compile(r"^(air|tallgrass|frostedtallgrass|fern|tallfern|flower|snowlayer|loose|leaves|smallberry|mushroom|sapling)")
EARTH = re.compile(r"^(soil-|forestfloor|rawclay|peat|packeddirt|gravel-|sand-|muddygravel)")      # a shovel's
STONE = re.compile(r"^(rock-|crackedrock-|ore-|cobblestone-)")                                       # a copper pickaxe's
LADDER = re.compile(r"^ladder-")


def door_cell(room, side):
    """The wall cell beside the middle of the room on `side`, at its floor: where a door goes in."""
    x0, r0, z0, x1, r1, z1 = room
    xm, zm = (x0 + x1) // 2, (z0 + z1) // 2
    return {"west": (x0 - 1, zm), "east": (x1 + 1, zm), "north": (xm, z0 - 1), "south": (xm, z1 + 1)}[side]


def ground_top(cells, x, z, top, bottom):
    """The highest firm (natural ground) block of a column in a scan, or None (something built stands on it)."""
    for y in range(top, bottom - 1, -1):
        c = cells.get((x, y, z), "air")
        if PASS.match(c) or LADDER.match(c):
            continue
        return y if (EARTH.match(c) or STONE.match(c)) else None
    return None


def make_door_entrance(rec, cells, centre=None, wood=None, name="cellar-door", taken=()):
    """The way into a rock cellar made a stair passage to a plank door in the room's wall, the shaft and its lid gone
    (13.10: «сделать нормальный вход в погреб с деревянной дверью из досок, а то такой погреб совсем не
    работает»). A solid wooden door is airtight: the room stays a cellar, open or shut (BlockBehaviorDoor.GetRetention;
    door-crude is not). The side: the one whose stairs come up soonest through natural ground only — nothing built, no
    field, no fire, no plot or building's box (`taken`: [x1, z1, x2, z2]) — farther from the village's centre at a tie.
    Each step a block up, three blocks of air over it (the bot's body crosses a step's edge at its height). The old
    shaft filled with soil above the door (or all of it), its ladder taken down, its lid off. None: no side will do.
    wood: the village's (its door's planks; 12.11 no pine of the code's own) — required."""
    if not wood:
        raise ValueError("дверь погреба — из досок породы деревни, а порода не выбрана (village wood)")
    x0, r0, z0, x1, r1, z1 = rec["room"]
    g = int((rec.get("at") or [0, r0 + 4, 0])[1])          # the ground's top block over the room
    seal = (rec.get("seal") or [[None, None, None]])[0]
    shaft = (seal[0], seal[2]) if seal[0] is not None else None
    best = None
    for side, (ux, uz) in SIDES.items():
        dx, dz = door_cell(rec["room"], side)
        if (dx, dz) != shaft and not all(STONE.match(cells.get((dx, y, dz), "air")) or EARTH.match(cells.get((dx, y, dz), "air"))
                                         for y in (r0, r0 + 1, r0 + 2)):
            continue                                    # the wall there is no solid ground (a cave, the lining)
        dig = [[dx, r0, dz], [dx, r0 + 1, dz]] if (dx, dz) != shaft else []
        steps, ok, i = [], True, 1
        while ok:
            cx, cz, stand = dx + ux * i, dz + uz * i, r0 + i - 1
            if any(t[0] <= cx <= t[2] and t[1] <= cz <= t[3] for t in taken) or (shaft and (cx, cz) == shaft) or i > 12:
                ok = False
                break
            top = ground_top(cells, cx, cz, g + 4, r0 - 2)
            if top is None:
                ok = False
                break
            if top < stand:                             # the ground here lies under the stand: out on top
                steps.append([cx, top + 1, cz])
                break
            for y in range(stand, stand + 3):
                c = cells.get((cx, y, cz), "air")
                if EARTH.match(c) or STONE.match(c) or (c.startswith("leaves") and y <= g + 2):
                    dig.append([cx, y, cz])
                elif not PASS.match(c):
                    ok = False                          # something built, a fire, a door, water
            steps.append([cx, stand, cz])
            i += 1
        if not ok or len(steps) < 2:
            continue
        far = ((steps[-1][0] - centre[0]) ** 2 + (steps[-1][-1] - centre[1]) ** 2) ** 0.5 if centre else 0
        score = (len(steps), -far)
        if best is None or score < best[0]:
            best = (score, side, (dx, dz), steps, dig)
    if best is None:
        return None
    _, side, (dx, dz), steps, dig = best
    sx, sz = shaft if shaft else (None, None)
    ladder = [[sx, y, sz] for y in range(r0, g + 2) if shaft and LADDER.match(cells.get((sx, y, sz), "air"))]
    fill = []
    if shaft:
        low = r0 + 2 if (sx, sz) == (dx, dz) else r0
        fill = [[sx, y, sz, "soil-low-none"] for y in range(low, g + 1) if not EARTH.match(cells.get((sx, y, sz), "air"))
                and not STONE.match(cells.get((sx, y, sz), "air"))]
    lid = [[sx, g + 1, sz]] if shaft and EARTH.match(cells.get((sx, g + 1, sz), "air")) else []
    # The room's floor and air kept clear (12.10 a soil block stood in a corner of it): what lies there is dug.
    room = [[x, y, z] for x in range(x0, x1 + 1) for y in (r0, r1) for z in range(z0, z1 + 1)
            if EARTH.match(cells.get((x, y, z), "air"))]
    # Outer steps first, each from the top down: the digger walks down the stairs as they open.
    order = {tuple(s[::2]): k for k, s in enumerate(steps)}
    dig.sort(key=lambda c: (-order.get((c[0], c[2]), -1), -c[1]))
    door = {"at": [dx, r0, dz], "code": "door-solid-%s" % wood, "stand": steps[0]}
    return {"kind": "cellardoor", "name": name, "side": side, "room": rec["room"], "door": door, "steps": steps,
            "outside": steps[-1], "dig": dig + room + lid,
            "ground": [c for c in dig + room + lid if EARTH.match(cells.get(tuple(c), "air")) or cells.get(tuple(c), "").startswith("leaves")],
            "stone": [c for c in dig if STONE.match(cells.get(tuple(c), "air"))],
            "ladder": ladder, "fill": fill, "cells": []}


def rock_gaps(cells, plan):
    """The cells round a rock cellar's room and shaft that are not firm (air, gravel, sand, a cave): to be lined, as
    [[x, y, z, 'what is there']] — the room is a cellar only when closed all round by solid blocks."""
    x0, r0, z0, x1, r1, z1 = plan["room"]
    sx, sz = plan["shaft"]
    hollow = {(x, y, z) for x in range(x0, x1 + 1) for y in (r0, r1) for z in range(z0, z1 + 1)}
    hollow |= {(sx, y, sz) for y in range(r0, plan["ground"] + 1)}
    out = []
    for (x, y, z) in sorted(hollow):
        for ox, oy, oz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            c = (x + ox, y + oy, z + oz)
            if c in hollow or (c[0] == sx and c[2] == sz and c[1] == plan["ground"] + 1):
                continue                        # the room itself, the lid
            code = cells.get(c)
            if code is None or not FIRM.match(code):
                out.append([c[0], c[1], c[2], code or "air"])
    seen, uniq = set(), []
    for c in out:
        if tuple(c[:3]) not in seen:
            seen.add(tuple(c[:3]))
            uniq.append(c)
    return uniq


# ---- reading a scan (the mod's scan order: layers y=..., rows north to south, columns west to east, a legend) ----

def parse_scan(msg):
    """{(x, y, z): code} of a scan's answer (air cells are left out), or None when it is not one."""
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    if not m or "legend:" not in msg:
        return None
    legend = {}
    for part in re.split(r"[,;]\s*", msg.split("legend:", 1)[1].strip()):
        bits = part.strip().split(" ", 1)
        if len(bits) == 2 and len(bits[0]) == 1:
            legend[bits[0]] = bits[1].strip()
    x0, z0 = int(m.group(1)), int(m.group(3))
    out, y = {}, None
    zi = 0
    for line in msg.splitlines():
        t = line.strip()
        ly = re.match(r"^y=(-?\d+)$", t)
        if ly:
            y, zi = int(ly.group(1)), 0
            continue
        if y is None or not t or t.startswith("legend") or not line.startswith("  "):
            continue
        for xi, ch in enumerate(t):
            if ch not in ".@P":
                out[(x0 + xi, y, z0 + zi)] = legend.get(ch, "?")
        zi += 1
    return out


DIGGABLE = re.compile(r"^(soil-|forestfloor|rawclay|peat|packeddirt|cob-)")
FIRM = re.compile(r"^(soil-|forestfloor|rawclay|peat|packeddirt|cob-|rock-|cobblestone-|claybricks|mudbrick|ore-|crackedrock-)")
OPEN = re.compile(r"^(tallgrass|fern|flower|tallfern|snowlayer|loose|leaves)")    # leaves: cut away by the dig and the build


def check_site(cells, x0, z0, side):
    """Whether the place will do for a cellar, read off a scan: (ok, G, rock cells to keep, why not, depth). The cellar
    goes two blocks into the ground where the soil is that deep all over it, one block where it is not."""
    tops = set()
    for i in range(3):
        for j in range(3):
            ys = [y for (x, y, z), c in cells.items() if x == x0 + i and z == z0 + j and FIRM.match(c)]
            if not ys:
                return False, None, [], "no ground at %d,%d" % (x0 + i, z0 + j), 0
            tops.add(max(ys))
    if max(tops) - min(tops) > 1:
        return False, None, [], "the ground is not flat there (%s)" % sorted(tops), 0
    g = max(tops)                       # a block lower here and there: those cells are open already, walls are built up
    why = None
    for depth in (2, 1):
        if not one_chunk(x0, g, z0, depth):
            why = "not in one chunk"
            continue
        r0, r1 = levels(g, depth)
        door, steps = door_and_steps(x0, z0, side, depth)
        keep, need = [], {}
        for (x, z) in [(x0 + i, z0 + j) for i in range(3) for j in range(3)]:
            for y in range(r0, g + 1):
                need[(x, y, z)] = "dig"
            for y in range(g + 1, r1 + 2):
                need[(x, y, z)] = "over"
            need[(x, r0 - 1, z)] = "floor"
        for (x, z) in walls(x0, z0):
            for y in (r0, r1):
                if (x, z) == door:
                    need[(x, y, z)] = "dig" if y <= g else "over"
                else:
                    need[(x, y, z)] = "wall" if y <= g else "over"
            need[(x, r1 + 1, z)] = "over"
        for k, (x, z) in enumerate(steps):
            for y in range(r0 + k, g + 1):
                need[(x, y, z)] = "dig"
        bad = None
        for cell, role in need.items():
            c = cells.get(cell)
            if role == "dig":
                if c is not None and not OPEN.match(c) and not DIGGABLE.match(c):
                    bad = "%s at %s cannot be dug with a shovel" % (c, cell)
                    break
            elif role == "over":
                if c is not None and not OPEN.match(c):
                    bad = "%s stands where the cellar goes, at %s" % (c, cell)
                    break
            elif role == "wall" and (c is None or OPEN.match(c)):
                continue                        # open there (the ground a block lower): the wall is built, not lined
            else:
                if c is None or not FIRM.match(c):
                    bad = "%s at %s: the %s must be firm ground (no gravel or sand: it falls)" % (c or "air", cell, role)
                    break
                if c.startswith("rock-"):
                    keep.append(list(cell))
        if bad is None:
            return True, g, keep, None, depth
        why = bad
    return False, g, [], why, 0


def scan_box(x0, g_guess, z0, side):
    """The box to scan for a place (room, walls, steps; from under the floor to over the roof)."""
    door, steps = door_and_steps(x0, z0, side, 2)
    xs = [x0 - 1, x0 + 3] + [s[0] for s in steps]
    zs = [z0 - 1, z0 + 3] + [s[1] for s in steps]
    return [min(xs), g_guess - 4, min(zs), max(xs), g_guess + 4, max(zs)]


def plans_dir(data, bot):
    return os.path.join(data, "claudebots", str(bot), "plans")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("verb", nargs="?", default="plan")
    ap.add_argument("--bot")
    ap.add_argument("--at")
    ap.add_argument("--x0", type=int)
    ap.add_argument("--z0", type=int)
    ap.add_argument("--side", default="north")
    ap.add_argument("--wall", default="mudbrick-dark")
    ap.add_argument("--name", default="cellar-1")
    a = ap.parse_args(argv)
    if a.verb == "check":
        cells = parse_scan(sys.stdin.read())
        print(check_site(cells or {}, a.x0, a.z0, a.side))
        return 0
    import ctl
    x0, g, z0 = [int(v) for v in a.at.split(",")]
    plan = make_plan(x0, g, z0, a.side, a.wall, a.name)
    d = plans_dir(ctl.data_path(), a.bot)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, a.name + ".json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    print("план %s: копать %d, строить %d (%s), заслонка 2, мест под кувшины 4" % (a.name, len(plan["dig"]), len(plan["cells"]),
                                                                                 ", ".join("%s ×%d" % kv for kv in plan["materials"].items())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
