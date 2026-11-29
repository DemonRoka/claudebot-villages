"""A plan for a small house, for a bot to build itself with `build plan=<name>`, in the village's style or its own.

  python claudebot/house.py --bot N --at X,Y,Z [--size 5,5] [--style village] [--walls logs:oak] [--roof thatch]
                            [--roof-shape gable|flat] [--foundation cobble:granite] [--floor planks:oak] [--corners logs:oak]
                            [--height 3] [--door s] [--door-kind crude|solid:oak] [--bed hay|none] [--windows yes|no]
                            [--name house]

--at is the north-west corner of the house at floor level (the first air layer above the ground, as `site` gives it),
--size its outer width (x, east) and depth (z, south), at least 4 by 4.

Materials are "kind:material" or a block code:
  walls, corners, foundation, floor: logs:<wood>, debarked:<wood>, planks:<wood>, cobble:<rock>, stonebricks:<rock>,
      mudbrick:light|dark, cob, rammed, daub:<colour>, wattle:<colour>, bricks, hay, packeddirt
  roof: slanted roofing for a gable roof: thatch, sod, slate, copper, bamboo, clay:<colour>, shingles:<wood> (agedthatch is
        not crafted: only what lies in ruins);
      or a block laid flat: logs:<wood>, planks:<wood>, hay...
--style village takes the village's style from the board (it comes by itself; `стиль` shows it); flags given override it.
Logs and planks lie along the wall (corner posts upright), the bottom course is the foundation if one is given, the gable
ends are filled with the corner material, the roof overhangs a block all round. The door (crude: an axe, 2 logs, 3 sticks)
goes in the middle of the --door side, window holes in the side walls, the bed (hay: 3 hay bales) along the far wall.

The plan goes to the bot's folder (claudebots/N/plans/<name>.json), where the mod reads it. It
prints the materials and how they are made. Nothing in the world changes until the bot builds it.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctl  # noqa: E402

try:
    import village  # noqa: E402
except ImportError:                                     # the board is optional
    village = None

SIDES = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
NAMES = {"n": "north", "s": "south", "e": "east", "w": "west"}
WOODS = ["acacia", "aged", "baldcypress", "birch", "ebony", "kapok", "larch", "maple", "oak", "pine", "purpleheart",
         "redwood", "walnut"]
ROOFING = ["copper", "slate", "thatch", "agedthatch", "blackclay", "brownclay", "creamclay", "fireclay", "grayclay",
           "orangeclay", "redclay", "tanclay", "bamboo", "sod"] + WOODS


def plans_dir(sel=None):
    inbox = ctl.bot_path("in", sel)
    return os.path.join(os.path.dirname(inbox), "plans")


def part(value):
    """'logs:oak' or {"kind": "logs", "material": "oak"} -> (kind, material); a block code -> ("code", code); None stays."""
    if value is None or value == "" or value == "none":
        return None
    if isinstance(value, dict):
        return (value.get("kind"), value.get("material"))
    v = str(value).strip()
    if ":" in v and "-" not in v.split(":", 1)[0]:
        k, m = v.split(":", 1)
        return (k.strip(), m.strip() or None)
    if "-" in v:
        return ("code", v)
    return (v, None)


def block(p, orient="ud"):
    """The block code for a material, logs and planks turned to orient (ud upright, we / ns lying along x / z)."""
    kind, mat = p
    if kind == "code":
        for o in ("-ud", "-ns", "-we"):
            if mat.endswith(o) and (mat.startswith("log") or mat.startswith("planks") or mat.startswith("debarkedlog")):
                return mat[:-3] + "-" + orient
        return mat
    # The wood and the rock are named (logs:oak, cobble:andesite): the village's, or the resident's own choice — 12.11
    # no pine and no granite of the code's own.
    if kind in ("logs", "log", "debarked", "debarkedlog", "planks", "plank", "boards") and not mat:
        raise ValueError("порода дерева не названа: %s:<порода> (порода деревни — village wood)" % kind)
    if kind in ("cobble", "cobblestone", "stone", "stonebricks", "stonebrick") and not mat:
        raise ValueError("порода камня не названа: %s:<порода> (что лежит вокруг — survey)" % kind)
    if kind in ("logs", "log"):
        return "log-placed-%s-%s" % (mat, orient)
    if kind in ("debarked", "debarkedlog"):
        return "debarkedlog-%s-%s" % (mat, orient)
    if kind in ("planks", "plank", "boards"):
        return "planks-%s-%s" % (mat, orient)
    if kind in ("cobble", "cobblestone", "stone"):
        return "cobblestone-%s" % mat
    if kind in ("stonebricks", "stonebrick"):
        return "stonebricks-%s" % mat
    if kind == "mudbrick":
        return "mudbrick-%s" % (mat or "light")
    if kind == "cob":
        return "cob-none"
    if kind in ("rammed", "rammedearth"):
        return "rammed-light-%s" % (mat or "plain")
    if kind == "daub":
        return "daub-%s-normal" % (mat or "brown")
    if kind == "wattle":
        return "daub-%s-wattle" % (mat or "brown")
    if kind in ("bricks", "firebricks", "claybricks"):
        return "claybricks-good-fire"
    if kind == "hay":
        return "hay-normal-ud"
    if kind == "packeddirt":
        return "packeddirt"
    raise ValueError("unknown material: %s%s" % (kind, ":" + mat if mat else ""))


NOT_CRAFTED = {"agedthatch": ": not crafted, only taken from ruins"}


def roofing_material(p):
    """The slanted roofing material of a roof part (thatch, sod, slate, grayclay, oak...), or None for a flat roof."""
    kind, mat = p
    if kind == "code":
        if mat.startswith("slantedroofing"):
            return mat.split("-")[1]
        return None
    if kind == "clay":
        # (the tiles of the clay: red, fire; gray of blue clay from a beehive kiln — stylework.CLAY_ROOF; a clay's own
        # name stands for its tiles here too)
        if not mat:
            raise ValueError("черепица — какого цвета: clay:<цвет> (глина деревни)")
        return {"blue": "gray"}.get(mat, mat) + "clay"
    if kind in ("shingles", "shingle"):
        if not mat:
            raise ValueError("тёс — из какой породы: shingles:<порода>")
        return mat
    if kind in ROOFING and kind not in WOODS:
        return kind
    return None


def wood_of(p):
    kind, mat = p
    if kind == "code":
        bits = mat.split("-")
        return bits[2] if mat.startswith("log-placed-") and len(bits) > 2 else None
    return mat if kind in ("logs", "log", "debarked", "planks", "plank") and mat in WOODS else None


def plan_house(x0, y0, z0, w, d, h=3, door="s", walls=None, roof=None, roof_shape=None,
               foundation=None, floor=None, corners=None, door_kind="crude", bed="hay", windows=True, style_name=None):
    if w < 4 or d < 4:
        raise ValueError("a house is at least 4 by 4 (outer)")
    if not walls or not roof:
        raise ValueError("стены и крыша — из чего: walls=, roof= (стиль деревни или свой выбор)")
    x1, z1 = x0 + w - 1, z0 + d - 1
    roof_mat = roofing_material(roof)
    if roof_shape is None:
        roof_shape = "gable" if roof_mat else "flat"
    if roof_shape == "gable" and not roof_mat:
        roof_shape = "flat"                    # a gable needs slanted roofing; logs or planks lie flat
    if corners is None:
        wood = wood_of(walls)
        corners = ("logs", wood) if wood and walls[0] in ("planks", "plank") else walls
    gable_fill = corners if corners[0] in ("logs", "log", "debarked", "planks", "plank", "code") else walls

    # The door: the middle of its side, two cells high; where to stand to set it (just outside).
    if door in ("n", "s"):
        dx, dz = x0 + w // 2, z0 if door == "n" else z1
    else:
        dx, dz = x0 if door == "w" else x1, z0 + d // 2
    ox, oz = SIDES[door]
    gap = {(dx, y0, dz), (dx, y0 + 1, dz)}
    holes = set()
    if windows:
        if door in ("n", "s"):
            for x in (x0, x1):
                holes.add((x, y0 + 1, z0 + d // 2))
            if w >= 7:
                holes.add((x0 + w // 2, y0 + 1, z1 if door == "n" else z0))
        else:
            for z in (z0, z1):
                holes.add((x0 + w // 2, y0 + 1, z))
            if d >= 7:
                holes.add((x1 if door == "w" else x0, y0 + 1, z0 + d // 2))

    cells = []
    corner_set = {(x0, z0), (x1, z0), (x0, z1), (x1, z1)}
    ring = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [(x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
    # The floor first (it may replace the ground under the house), then the walls course by course, corners first.
    if floor:
        for x in range(x0 + 1, x1):
            for z in range(z0 + 1, z1):
                cells.append([x, y0 - 1, z, block(floor, "ud")])
    for y in range(y0, y0 + h):
        course = sorted(ring, key=lambda c: (c not in corner_set, c[0], c[1]))
        for x, z in course:
            if (x, y, z) in gap or (x, y, z) in holes:
                continue
            if y == y0 and foundation:
                code = block(foundation, "ud")
            elif (x, z) in corner_set:
                code = block(corners, "ud")
            else:
                along = "we" if z in (z0, z1) else "ns"          # lying along the wall
                code = block(walls, along)
            cells.append([x, y, z, code])

    yr = y0 + h
    if roof_shape == "gable":
        along_x = w >= d                                         # the ridge runs along the longer side
        lo, hi = (z0, z1) if along_x else (x0, x1)
        n = hi - lo + 1
        r1 = lo + n // 2 if n % 2 else lo + n // 2 - 1
        r2 = r1 if n % 2 else r1 + 1

        def dist(v):
            return 0 if r1 <= v <= r2 else (r1 - v if v < r1 else v - r2)

        half = dist(lo)
        ytop = yr + half
        ends = (x0, x1) if along_x else (z0, z1)
        # The gable ends, up to under the roof.
        for e in ends:
            for v in range(lo + 1, hi):
                for y in range(yr, ytop - dist(v)):
                    x, z = (e, v) if along_x else (v, e)
                    cells.append([x, y, z, block(gable_fill, "ud")])
        # The roof from the eaves (a block out from the walls, beside their top) up to the ridge.
        run = range(x0 - 1, x1 + 2) if along_x else range(z0 - 1, z1 + 2)
        for dd in range(half + 1, -1, -1):
            for v in range(lo - 1, hi + 2):
                if dist(v) != dd:
                    continue
                y = ytop - dd
                for u in sorted(run, key=lambda t: abs(t - (x0 + x1) / 2 if along_x else t - (z0 + z1) / 2)):
                    if dd == 0:
                        code = "slantedroofingridge-%s-%s-free" % (roof_mat, "we" if along_x else "ns")
                    else:
                        high = ("south" if v < r1 else "north") if along_x else ("east" if v < r1 else "west")
                        code = "slantedroofing-%s-%s-free" % (roof_mat, high)
                    x, z = (u, v) if along_x else (v, u)
                    cells.append([x, y, z, code])
    else:
        flat = [(x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)]
        flat.sort(key=lambda c: min(c[0] - x0, x1 - c[0], c[1] - z0, z1 - c[1]))
        for x, z in flat:
            cells.append([x, yr, z, block(roof, "we" if roof[0] in ("logs", "log", "debarked") else "ud")])

    door_code = "door-crude"
    dk = part(door_kind) if door_kind and door_kind != "crude" else None
    if dk and dk[0] == "solid":
        wood = dk[1] or wood_of(walls) or wood_of(corners)
        if not wood:
            raise ValueError("дверь из досок — какой породы: --door-kind solid:<порода>")
        door_code = "door-solid-%s" % wood
    elif dk and dk[0] == "code":
        door_code = dk[1]
    plan = {
        "kind": "house", "style": style_name, "origin": [x0, y0, z0], "size": [w, d], "height": h,
        "cells": cells, "replace": bool(floor),
        "door": {"at": [dx, y0, dz], "code": door_code, "stand": [dx + ox * 2, y0, dz + oz * 2], "side": NAMES[door]},
    }
    if bed != "none":
        bx = x0 + 1 if door in ("n", "s", "e") else x1 - 1
        bz = z0 + 1 if door in ("s", "e", "w") else z1 - 1
        hx, hz = bx, bz
        fx, fz = (bx, bz + (1 if door != "n" else -1)) if door in ("n", "s") else (bx + (1 if door == "w" else -1), bz)
        if door in ("e", "w"):
            hx, hz = (x0 + 1 if door == "e" else x1 - 1), z0 + 1
            fx, fz = hx + (1 if door == "e" else -1), hz
        facing = {(0, -1): "south", (0, 1): "north", (1, 0): "west", (-1, 0): "east"}[(hx - fx, hz - fz)]
        plan["bed"] = {"head": [hx, y0, hz], "feet": [fx, y0, fz], "code": "bed-%s" % bed, "side": facing}
    plan["materials"] = materials(cells, door_code, bed)
    return plan


def materials(cells, door_code, bed):
    """What it takes, grouped as one gathers it, with how each thing is made."""
    count = {}
    for c in cells:
        code = c[3]
        if code.startswith("log-placed-"):
            key = "logs (%s)" % code.split("-")[2]
        elif code.startswith("debarkedlog-"):
            key = "debarked logs (%s): an axe on placed logs" % code.split("-")[1]
        elif code.startswith("planks-"):
            key = "planks (%s): a block = 4 planks; saw + log = 12 planks" % code.split("-")[1]
        elif code.startswith("slantedroofingridge-"):
            mat = code.split("-")[1]
            key = "roof ridge (%s)%s" % (mat, ": 3 hay bales make 4" if mat == "thatch" else NOT_CRAFTED.get(mat, ""))
        elif code.startswith("slantedroofing-"):
            mat = code.split("-")[1]
            key = "roofing (%s)%s" % (mat, ": 2 hay bales make 4" if mat == "thatch" else NOT_CRAFTED.get(mat, ""))
        elif code.startswith("cobblestone-"):
            key = "cobblestone (%s): 8 stones + 1 clay make 2" % code.split("-")[1]
        elif code.startswith("mudbrick-"):
            key = "mud bricks: 8 dry grass, 8 clay, sand and soil make 4"
        elif code.startswith("rammed-"):
            key = "rammed earth: 6 packed dirt make 6"
        else:
            key = code
        count[key] = count.get(key, 0) + 1
    if door_code:                       # open buildings (a canopy, a stall) have none
        count["%s%s" % (door_code, " (an axe, 2 logs, 3 sticks)" if door_code == "door-crude" else " (6 planks)")] = 1
    if bed != "none":
        count["bed-%s-head-north%s" % (bed, " (3 hay bales)" if bed == "hay" else "")] = 1
    return count


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bot", default=None)
    ap.add_argument("--at", required=True)
    ap.add_argument("--size", default="5,5")
    ap.add_argument("--style", default=None, help="village: the style from the village board")
    ap.add_argument("--walls")
    ap.add_argument("--roof")
    ap.add_argument("--roof-shape", choices=["gable", "flat"])
    ap.add_argument("--foundation")
    ap.add_argument("--floor")
    ap.add_argument("--corners")
    ap.add_argument("--height", type=int)
    ap.add_argument("--door", default="s", choices=list(SIDES))
    ap.add_argument("--door-kind", default="crude")
    ap.add_argument("--wood", default=None, help="old form: --wood oak means --walls logs:oak --roof logs:oak")
    ap.add_argument("--bed", default="hay", choices=["hay", "wood", "woodaged", "none"])
    ap.add_argument("--windows", default="yes", choices=["yes", "no"])
    ap.add_argument("--name", default="house")
    a = ap.parse_args()
    if a.bot:
        ctl.selected_bot = a.bot

    st = {}
    if a.style == "village":
        if village is None:
            sys.exit("no village board here")
        st = village.style_for(ctl.data_path(), ctl.bot_entry()["id"])     # the style of the bot's own place
        if not st:
            sys.exit("у деревни ещё нет стиля: он сложится сам, когда осмотрят округу (`стиль` покажет его); пока "
                     "назови материалы сам: --walls … --roof …")
    wood = a.wood
    if not wood and not (part(a.walls) or part(st.get("walls"))):
        sys.exit("из какой породы строить: --wood <порода> или --walls …; породу деревни выбирает её строитель или "
                 "староста (village wood)")
    walls = part(a.walls) or part(st.get("walls")) or ("logs", wood)
    roof = part(a.roof) or part(st.get("roof")) or ("logs", wood or wood_of(walls))
    foundation = part(a.foundation) or part(st.get("foundation"))
    floor = part(a.floor) or part(st.get("floor"))
    accents = st.get("accents") or []
    corners = part(a.corners) or (part(accents[0]) if accents else None)
    roof_shape = a.roof_shape or st.get("roofShape")
    if roof_shape == "hip":
        roof_shape = "gable"
    height = a.height or int(st.get("height") or 3)
    x, y, z = (int(v) for v in a.at.split(","))
    w, d = (int(v) for v in a.size.split(","))
    try:
        plan = plan_house(x, y, z, w, d, height, a.door, walls, roof, roof_shape, foundation, floor, corners,
                          a.door_kind, a.bed, a.windows == "yes", st.get("name"))
    except ValueError as e:
        sys.exit(str(e))
    folder = plans_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, a.name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    print("plan %s%s: %d cells, door %s at %s, bed %s" % (
        path, " (style %s)" % plan["style"] if plan.get("style") else "", len(plan["cells"]), plan["door"]["side"],
        plan["door"]["at"], plan.get("bed", {}).get("head", "none")))
    if plan["replace"]:
        print("  the floor replaces the ground under the house: build it with build plan=%s replace=true" % a.name)
    for k, v in plan["materials"].items():
        print("  %s x%d" % (k, v))


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
