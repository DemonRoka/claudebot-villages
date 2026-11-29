"""A plan for a mine, for a bot to dig itself with `dig plan=<name>`: a stairway down, then a gallery.

  python claudebot/mine.py --bot 2 --at X,Y,Z --dir s [--depth 10] [--width 1] [--gallery 8] [--name mine]

--at is the top of the stairway at floor level (the air cell where one stands before the first step down), --dir
the way it goes down (n, s, e, w). Each step is one block forward and one down, with room for a body to walk down
it (three blocks high over each step); at --depth the stairway turns into a gallery --gallery blocks long, two
high, straight on. --width 2 digs both a step and the one beside it (to the right when facing down the stairs).

The plan goes to the bot's folder (claudebots/N/plans/<name>.json), where the mod reads
it, the cells in digging order: the stairway from the top down, then the gallery. It prints how many blocks that is.
Nothing in the world changes until the bot digs it (dig plan=<name>; the stone comes into its bag, pickup=true).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctl  # noqa: E402

DIRS = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
RIGHT = {"n": (1, 0), "s": (-1, 0), "e": (0, 1), "w": (0, -1)}     # to the right when facing that way


def plans_dir(sel=None):
    inbox = ctl.bot_path("in", sel)
    return os.path.join(os.path.dirname(inbox), "plans")


def plan_mine(x0, y0, z0, way="s", depth=10, width=1, gallery=8):
    if not 2 <= depth <= 60:
        raise ValueError("depth from 2 to 60")
    if width not in (1, 2):
        raise ValueError("width 1 or 2")
    dx, dz = DIRS[way]
    rx, rz = RIGHT[way]
    cells, seen = [], set()

    def dig(x, y, z):
        if (x, y, z) not in seen:
            seen.add((x, y, z))
            cells.append([x, y, z])

    # The stairway: step i stands one forward and one down from step i-1; over each step three blocks of room
    # (the body is under two high, and stepping down needs the head's room from the step before).
    for i in range(1, depth + 1):
        x, y, z = x0 + dx * i, y0 - i, z0 + dz * i
        for side in range(width):
            sx, sz = x + rx * side, z + rz * side
            for h in (2, 1, 0):                 # from the top down: what falls has somewhere to go
                dig(sx, y + h, sz)
    # The gallery: straight on at the bottom, two high.
    last_x, last_y, last_z = x0 + dx * depth, y0 - depth, z0 + dz * depth
    for i in range(1, gallery + 1):
        x, z = last_x + dx * i, last_z + dz * i
        for side in range(width):
            for h in (1, 0):
                dig(x + rx * side, last_y + h, z + rz * side)
    return {"kind": "mine", "at": [x0, y0, z0], "dir": way, "depth": depth, "width": width, "gallery": gallery,
            "bottom": [last_x, last_y, last_z], "dig": cells}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bot", default=None)
    ap.add_argument("--at", required=True, help="x,y,z: the top of the stairway, at floor level")
    ap.add_argument("--dir", default="s", choices=list(DIRS))
    ap.add_argument("--depth", type=int, default=10)
    ap.add_argument("--width", type=int, default=1)
    ap.add_argument("--gallery", type=int, default=8)
    ap.add_argument("--name", default="mine")
    a = ap.parse_args(argv)
    if a.bot:
        ctl.selected_bot = a.bot
    try:
        x, y, z = (int(float(v)) for v in a.at.split(","))
        plan = plan_mine(x, y, z, a.dir, a.depth, a.width, a.gallery)
    except ValueError as e:
        print("failed: %s" % e)
        return 1
    plan["name"] = a.name
    folder = plans_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, a.name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f)
    b = plan["bottom"]
    print("plan %s: a stairway %s, %s steps down to y %s, then a gallery of %s; %s blocks to dig (the stone comes into the bag)."
          % (a.name, {"n": "north", "s": "south", "e": "east", "w": "west"}[a.dir], a.depth, b[1], a.gallery, len(plan["dig"])))
    print("dig it: dig plan=%s (it takes a pickaxe; the shovel for soil; a full bag stops it: store and go on)" % a.name)
    print("written to %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
