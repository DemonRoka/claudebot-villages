"""Site works of the architect (architect v2, stage 3 draft, 23.11.2026): a settlement on a slope — terraces, retaining
walls, stairs, walkways and bridges on posts, houses on stilts — from general primitives, not shapes (the player, 22.11:
the architect plans all the land; no skill for one form). Expands a settlement answer into cells over the real ground,
checks it (codes, clashes, supports, whether one walks from the entry to every door without jumping) and writes a
ClaudeBuilder job.

The answer (all coordinates absolute; y of a block is the block's own cell; one STANDS on a block at y+1):
{
 "entry": [x, y, z],                       # where one comes in (a standing cell on the ground)
 "buildings": [ {building as ARCHITECT.md: site{x,z,y}, facing, masses, details…, "stilts": {"code","every"}} ],
 "works": [
   {"op": "level", "rect": [x1,z1,x2,z2], "top": Y, "fill": code, "face": code},   # a terrace: ground made Y (top block)
   {"op": "wall", "points": [[x,z],…], "from": y|"ground", "to": Y, "code": code},  # a wall line, column by column
   {"op": "stair", "from": [x,y,z], "dir": "north|east|south|west", "steps": n, "width": w, "code": "plankstairs-oak",
    "support": "posts|fill|none", "post": code, "rail": fence-code|null},          # step k at from + k·dir, k up
   {"op": "walk", "points": [[x,z],…], "y": Y, "width": w, "deck": code, "post": code, "every": n, "rail": code|null},
   {"op": "posts", "at": [[x,z,top],…], "code": code},                              # columns from top down to the ground
   {"op": "cells", "cells": [[x,y,z,code],…]},                                       # lanterns, flowers, anything
   {"op": "clear", "box": [x1,y1,z1,x2,y2,z2]},                                      # air (a cut in the hill)
   {"op": "chisel", "at": [[x,y,z],…], "shape": name | "cuboids": [[x1,y1,z1,x2,y2,z2,m],…], "materials": [code,…],
    "turn": 0|90|180|270},       # a carved block (16 voxels a side; shapes: claudebot/architecture/chisel_shapes.json)
   {"op": "struts", "at": [[x,y,z],…], "toward": "north|east|south|west|slope", "angle": 35–75, "code": "supportbeam-<wood>"}
                                 # slanted struts (game beams at any angle) from under block x,y,z down into the slope
   {"op": "path", "points": [[x,z],…], "width": 1–3, "code": "stonepath-free|cobblestone-<rock>|packeddirt|gravel-<rock>",
    "step": "cobblestonestairs-<rock>"}   # a path ON the ground: its top block paved, a rise of one a stair, two — an error
   {"op": "field", "rect": [x1,z1,x2,z2], "top": Y, "soil": "farmland-moist-medium"}   # a watered field of 3×3 cells,
                                 # each: farmland round a water source in the middle (the minimal irrigated cell, the player)
 ]
 Stairs and walks: "handrail": "supportbeam-<wood>" — a beam rail on posts (instead of a fence "rail"); a walk's
 "frame": "supportbeam-<wood>" — beams along its outer edges under the deck (a hand-built look). Chisel: "face":
 north|east|south|west turns a shape with a "front" (chisel_shapes.json) to face that way.
 Struts instead of upright posts: a building's "stilts": {"struts": true, "code": "supportbeam-walnut", "toward": …,
 "angle": 55} and a walk's "struts": {…} brace their drop side against the hill (the player, 23.11.2026: «не опоры,
 а балки, которые упирались бы декоративно в склоны горы»).
}
"""
import json
import math
import os
import re

import archcatalog
import archcompose

DIRS = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
OPP = {"north": "south", "south": "north", "east": "west", "west": "east"}
FALL = 3            # a drop one takes without harm (blocks)
BODY = 1.85         # a player's height


class SiteError(ValueError):
    pass


_SHAPES = None
FENCE = re.compile(r"^(woodenfence-[a-z]+|roughhewnfence-[a-z]+)-([nesw]+|empty)-free$")


def shapes():
    """The library of carved shapes (claudebot/architecture/chisel_shapes.json)."""
    global _SHAPES
    if _SHAPES is None:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "architecture", "chisel_shapes.json"),
                  encoding="utf-8") as f:
            _SHAPES = json.load(f)["shapes"]
    return _SHAPES


def turn_cuboids(cubs, turn):
    """Cuboids turned clockwise (seen from above, north up) by 0/90/180/270 degrees."""
    n = (int(turn) // 90) % 4
    out = [list(c) for c in cubs]
    for _ in range(n):
        out = [[16 - c[5], c[1], c[0], 16 - c[2], c[4], c[3], c[6]] for c in out]
    return out


def chisel_top(ch):
    """The highest voxel over the block's middle (where one would stand), 0..16."""
    top = 0
    for x1, y1, z1, x2, y2, z2, m in ch["cuboids"]:
        if x1 < 11 and x2 > 5 and z1 < 11 and z2 > 5:
            top = max(top, y2)
    return top


def chisel_volume(ch):
    return min(1.0, sum((c[3] - c[0]) * (c[4] - c[1]) * (c[5] - c[2]) for c in ch["cuboids"]) / 4096.0)


def g(code):
    code = str(code)
    code = code[5:] if code.startswith("game:") else code
    # (a block only the creative inventory has is the craftable one of its look: «Тест-100» e4, archcatalog.CREATIVE_ALIAS)
    return archcatalog.CREATIVE_ALIAS.get(code, code)


class Site:
    """The settlement over the ground: cells, doors, beds, beams; errors and notes."""

    def __init__(self, ground, water=lambda x, z: False):
        self.ground = ground            # (x, z) -> top block y of the natural ground (None: unknown)
        self.water = water
        self.cells = {}                 # (x,y,z) -> code ("air" for a cut)
        self.owner = {}                 # (x,y,z) -> element name
        self.doors, self.beds, self.beams, self.boxes = [], [], [], []
        self.errors, self.notes = [], []
        self.stands = {}                # element -> set of standing cells it offers (its surface + 1)
        self.rails = []                 # (cell, element, outward dx,dz) — set after all elements (gaps at connections)
        self.terrain = {}               # (x,z) -> top y after level ops
        self.chisels = {}               # (x,y,z) -> {"materials": [codes], "cuboids": [[…7]]}
        self.edges = []                 # (who, kind, code, deck cell, outward) — a walk's frame and beam handrail
        self.guarded = set()            # feet cells beside a beam handrail (one does not step off there)
        self.fluids = []                # [x, y, z, code] — water of the fields

    # ---- placing ----
    def put(self, x, y, z, code, who, over=False):
        k = (int(x), int(y), int(z))
        code = g(code)
        old = self.cells.get(k)
        if old is not None and old != code and old != "air" and code != "air" and not over:
            self.errors.append("%s: клетка %s уже занята «%s» (%s)" % (who, k, old, self.owner.get(k)))
            return
        self.cells[k] = code
        self.owner[k] = who

    def top(self, x, z):
        if (x, z) in self.terrain:
            return self.terrain[(x, z)]
        gy = self.ground(x, z)
        return gy

    # ---- primitives ----
    def level(self, w, who):
        x1, z1, x2, z2 = _rect(w["rect"])
        Y = int(w["top"])
        fill, face = g(w.get("fill") or "soil-medium-normal"), g(w.get("face") or w.get("fill") or "cobblestone-granite")
        if (x2 - x1 + 1) * (z2 - z1 + 1) > 2500:
            raise SiteError("%s: терраса больше 2500 клеток" % who)
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                gy = self.top(x, z)
                if gy is None:
                    raise SiteError("%s: земли под %d,%d не видно" % (who, x, z))
                edge = x in (x1, x2) or z in (z1, z2)
                for y in range(gy + 1, Y + 1):
                    outer = edge and any(self.top(x + dx, z + dz) is not None and self.top(x + dx, z + dz) < y and
                                         not (x1 <= x + dx <= x2 and z1 <= z + dz <= z2) for dx, dz in DIRS.values())
                    self.put(x, y, z, face if outer else fill, who)
                for y in range(Y + 1, gy + 1):
                    self.put(x, y, z, "air", who)
                self.terrain[(x, z)] = Y
        self.stands.setdefault(who, set()).update((x, Y + 1, z) for x in range(x1, x2 + 1) for z in range(z1, z2 + 1))

    def wall(self, w, who):
        pts, base, top, height, code = _wall_args(w, who)
        for x, z in _line(pts):
            gy = self.top(x, z)
            if gy is None and (base == "ground" or top is None):
                raise SiteError("земли под стеной в %d,%d не видно" % (x, z))
            lo = (gy + 1) if base == "ground" else int(base)
            hi = int(top) if top is not None else gy + height
            for y in range(lo, hi + 1):
                self.put(x, y, z, code, who)

    def posts(self, w, who):
        code = g(w.get("code") or "log-placed-oak-ud")
        for x, z, t in w["at"]:
            self._post(x, z, t, code, who)

    def _post(self, x, z, t, code, who):
        gy = self.top(x, z)
        if gy is None:
            self.errors.append("%s: под столбом %d,%d земли не видно" % (who, x, z))
            return
        if t - gy > 40:
            self.errors.append("%s: столб %d,%d длиной %d — больше 40" % (who, x, z, t - gy))
            return
        for y in range(gy + 1, t + 1):
            if not _solid(self.cells.get((x, y, z))):
                self.put(x, y, z, code, who, over=True)

    def stair(self, w, who):
        d = w.get("dir")
        if d not in DIRS:
            raise SiteError("%s: dir north|east|south|west" % who)
        dx, dz = DIRS[d]
        x, y, z = (int(v) for v in w["from"])
        n, width = int(w.get("steps") or 1), max(1, min(3, int(w.get("width") or 1)))
        if not 1 <= n <= 40:
            raise SiteError("%s: ступеней 1–40" % who)
        base = g(w.get("code") or "plankstairs-oak")
        if base.endswith("-free") or "-up-" in base:
            raise SiteError("%s: code — основа ступени без стороны (plankstairs-oak, cobblestonestairs-granite)" % who)
        sup = w.get("support") or "posts"
        post = g(w.get("post") or "log-placed-oak-ud")
        px, pz = -dz, dx                     # across the stair
        stand = self.stands.setdefault(who, set())
        for k in range(n):
            for j in range(width):
                cx, cz, cy = x + dx * k + px * j, z + dz * k + pz * j, y + k
                self.put(cx, cy, cz, "%s-up-%s-free" % (base, d), who)
                stand.add((cx, cy + 1, cz))
                for h in range(1, 4):           # headroom
                    if (cx, cy + h, cz) not in self.cells:
                        self.cells[(cx, cy + h, cz)] = "air"
                        self.owner[(cx, cy + h, cz)] = who
                gy = self.top(cx, cz)
                if gy is not None and gy >= cy:
                    for yy in range(cy + 1, gy + 1):        # the stair cut into the hill
                        self.put(cx, yy, cz, "air", who, over=True)
                elif gy is not None and gy < cy - 1:
                    if sup == "fill":
                        for yy in range(gy + 1, cy):
                            self.put(cx, yy, cz, post, who)
                    elif sup == "posts" and (j in (0, width - 1)) and (k % 3 == 0 or k == n - 1):
                        self._post(cx, cz, cy - 1, post, who)
                    else:
                        self.put(cx, cy - 1, cz, g(w.get("under") or "planks-oak-ud"), who)   # a board under the step
        hr = w.get("handrail") or (w.get("rail") if str(w.get("rail") or "").startswith(("supportbeam", "beam-")) else None)
        if hr:
            # A handrail of beams (the player: fences on a stair «смотрятся плохо… лучше протянуть декоративные балки»): a
            # rail along each side at a hand's height over the steps, on posts every third step and at the ends.
            code = g(hr)
            for lat in (-0.42, width - 0.58):
                P = lambda k, h: (x + 0.5 + dx * k + px * lat, h, z + 0.5 + dz * k + pz * lat)   # noqa: E731
                a, b = P(-0.4, y + 1.6), P(n - 0.6, y + n + 0.8)
                self.beams.append([round(v, 3) for v in a] + [round(v, 3) for v in b] + [code])
                for k in sorted(set(list(range(0, n, 3)) + [n - 1])):
                    lo, hi = P(k, y + k + 1.0), P(k, y + k + 2.0)
                    self.beams.append([round(v, 3) for v in lo] + [round(v, 3) for v in hi] + [code])
            for k in range(n):          # (the sides one cannot step off now)
                for side in (-1, width):
                    self.guarded.add((x + dx * k + px * side, y + k + 1, z + dz * k + pz * side))
        elif w.get("rail"):
            stringer = g(w.get("stringer") or (base.replace("plankstairs-", "planks-") + "-ud" if base.startswith("plankstairs-")
                                                else base.replace("stairs-", "-").replace("--", "-")))
            for k in range(n):
                for side in (-1, width):
                    rx, rz = x + dx * k + px * side, z + dz * k + pz * side
                    self.rails.append(((rx, y + k, rz), who, g(w["rail"]), stringer, "ew" if d in ("east", "west") else "ns"))

    def walk(self, w, who):
        pts = _points(w)
        if not pts:
            raise SiteError('у мостков нет точек — "points": [[x, z], …]')
        pts = [tuple(p) for p in pts]
        Y, width = int(w["y"]), max(1, min(5, int(w.get("width") or 1)))
        deck, post = g(w.get("deck") or "plankslab-oak-up-free"), g(w.get("post") or "log-placed-oak-ud")   # (an upper slab: a thin deck, the same level)
        every = max(2, int(w.get("every") or 3))
        cells = []
        for a, b in zip(pts, pts[1:]):
            if a[0] != b[0] and a[1] != b[1]:
                raise SiteError("%s: отрезки мостков только вдоль оси (x или z)" % who)
        line = _line(pts)
        half = (width - 1) // 2
        for i, (x, z) in enumerate(line):
            nxt = line[min(i + 1, len(line) - 1)] if i + 1 < len(line) else line[i - 1] if i else (x + 1, z)
            along_x = nxt[1] == z
            for j in range(-half, width - half):
                c = (x, z + j) if along_x else (x + j, z)
                if c not in cells:
                    cells.append(c)
        cs = set(cells)
        stand = self.stands.setdefault(who, set())
        for n, (x, z) in enumerate(cells):
            gy = self.top(x, z)
            if gy is not None and gy >= Y:
                for yy in range(Y + 1, gy + 1):
                    self.put(x, yy, z, "air", who, over=True)
            self.put(x, Y, z, deck, who)
            stand.add((x, Y + 1, z))
            for h in range(1, 4):
                if (x, Y + h, z) not in self.cells:
                    self.cells[(x, Y + h, z)] = "air"
                    self.owner[(x, Y + h, z)] = who
            corner = sum((x + dx, z + dz) in cs for dx, dz in DIRS.values()) < 4
            st = w.get("struts")
            if gy is not None and gy < Y - 1 and corner and (x + z) % every == 0:
                if st and Y - gy > 3:
                    self.strut(x, Y, z, st.get("toward") or "slope", g(st.get("code") or "supportbeam-oak"), who,
                               st.get("angle") or 55)
                else:
                    self._post(x, z, Y - 1, post, who)
            hr = w.get("handrail") or (w.get("rail") if str(w.get("rail") or "").startswith(("supportbeam", "beam-")) else None)
            for dx, dz in DIRS.values():
                if (x + dx, z + dz) in cs:
                    continue
                if w.get("frame"):
                    self.edges.append((who, "frame", g(w["frame"]), (x, Y, z), (dx, dz)))
                if hr:
                    self.edges.append((who, "handrail", g(hr), (x, Y, z), (dx, dz)))
                elif w.get("rail"):
                    self.rails.append(((x + dx, Y + 1, z + dz), who, g(w["rail"]), deck, "ns" if dx else "ew"))

    def path(self, w, who):
        """A path on the ground: each cell's top block paved (its level: the middle line's), a rise of one along it a stair
        block, more — an error (a stair work is needed there); grass, snow and stones over it cleared."""
        pts = _points(w)
        if not pts:
            raise SiteError('у дорожки нет точек — "points": [[x, z], …] (или концы "from"/"to": [x, z])')
        pts = [tuple(p) for p in pts]
        width = max(1, min(3, int(w.get("width") or 1)))
        code = g(w.get("code") or w.get("surface") or w.get("block") or w.get("material") or "stonepath-free")
        step = g(w.get("step") or "cobblestonestairs-andesite")
        for a, b in zip(pts, pts[1:]):
            if a[0] != b[0] and a[1] != b[1]:
                raise SiteError("%s: отрезки дорожки только вдоль оси (x или z)" % who)
        line = _line(pts)
        stand = self.stands.setdefault(who, set())
        half = (width - 1) // 2
        prev = None             # (the cells of the previous row, its level)
        for i, (x, z) in enumerate(line):
            gy = self.top(x, z)
            if gy is None:
                raise SiteError("%s: земли под %d,%d не видно" % (who, x, z))
            if i + 1 < len(line):
                ddx, ddz = line[i + 1][0] - x, line[i + 1][1] - z
            else:
                ddx, ddz = x - line[i - 1][0], z - line[i - 1][1]
            way = next(n for n, d in DIRS.items() if d == (ddx, ddz))      # the way the path runs here
            row = [((x, z + j) if ddx else (x + j, z)) for j in range(-half, width - half)]
            surf = code
            if prev is not None:
                rise = gy - prev[1]
                came = next(n for n, d in DIRS.items() if d == (x - prev[2][0], z - prev[2][1]))
                if rise == 1:
                    surf = "%s-up-%s-free" % (step, came)        # (a rise of one: the step up into this row)
                elif rise == -1:
                    for cx, cz in prev[0]:                          # (a step down: the row left is the step, facing back)
                        self.put(cx, prev[1], cz, "%s-up-%s-free" % (step, OPP[came]), who, over=True)
                elif rise:
                    self.errors.append("%s: у %d,%d перепад %d — дорожка так не поднимется, нужна лестница (stair)" %
                                       (who, x, z, rise))
            for cx, cz in row:
                cg = self.top(cx, cz)
                if cg is not None and cg < gy:
                    for yy in range(cg + 1, gy):
                        self.put(cx, yy, cz, "soil-medium-none", who, over=True)
                self.put(cx, gy, cz, surf, who, over=True)
                for yy in range(gy + 1, max(gy + 4, (cg or gy) + 1)):
                    if self.cells.get((cx, yy, cz)) in (None, "air"):
                        self.put(cx, yy, cz, "air", who, over=True)
                stand.add((cx, gy + 1, cz))
            prev = (row, gy, (x, z))

    def field(self, w, who):
        """A watered field: 3×3 cells, each farmland round a water source (the player, 23.11.2026: «земля, земля, земля /
        земля, вода, земля / земля, земля, земля — минимальная ячейка огорода»)."""
        x1, z1, x2, z2 = _rect(w["rect"])
        Y = int(w["top"])
        soil = g(w.get("soil") or "farmland-moist-medium")
        if (x2 - x1 + 1) % 3 or (z2 - z1 + 1) % 3:
            raise SiteError("%s: поле — из ячеек 3×3: стороны кратны 3 (сейчас %d×%d)" % (who, x2 - x1 + 1, z2 - z1 + 1))
        stand = self.stands.setdefault(who, set())
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                gy = self.top(x, z)
                if gy is None:
                    raise SiteError("%s: земли под %d,%d не видно" % (who, x, z))
                for yy in range(gy + 1, Y):
                    self.put(x, yy, z, "soil-medium-none", who, over=True)
                for yy in range(Y + 1, max(gy, Y) + 3):
                    self.put(x, yy, z, "air", who, over=True)
                if (x - x1) % 3 == 1 and (z - z1) % 3 == 1:
                    self.put(x, Y, z, "air", who, over=True)
                    self.put(x, Y - 1, z, "soil-medium-none", who, over=True)
                    self.fluids.append([x, Y, z, "water-still-7"])
                else:
                    self.put(x, Y, z, soil, who, over=True)
                    stand.add((x, Y + 1, z))
                self.terrain[(x, z)] = Y

    def raw(self, w, who):
        """Blocks one by one: [x, y, z, code], or as the model writes them too (25.11.2026, «w5:cells: 0»):
        {"at": [x, y, z] | [x, z], "code" | "block": code} — a y null or left out: on the ground."""
        for c in w.get("cells") or []:
            if isinstance(c, dict):
                at, code = c.get("at") or [c.get("x"), c.get("y"), c.get("z")], c.get("code") or c.get("block")
                x, z = _num(at[0]), _num(at[-1])
                y = _num(at[1]) if len(at) >= 3 else None
            elif isinstance(c, (list, tuple)) and len(c) >= 4:
                x, y, z, code = _num(c[0]), _num(c[1]), _num(c[2]), c[3]
            else:
                raise SiteError('клетка %r — нужна [x, y, z, "код"] или {"at": [x, y, z], "code": "код"}' % (c,))
            if x is None or z is None or not code:
                raise SiteError('клетка %r — нужны x, z и код блока' % (c,))
            if y is None:
                gy = self.top(x, z)
                if gy is None:
                    raise SiteError("земли под клеткой %d,%d не видно" % (x, z))
                y = gy + 1
            self.put(x, y, z, code, who, over=bool(w.get("over")))

    def slope_dir(self, x, z, r=4):
        """The horizontal way the ground rises most around x,z (a unit vector of the 8 ways)."""
        here = self.top(x, z)
        best, way = None, (0, 0)
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            t = self.top(x + dx * r, z + dz * r)
            if t is None or here is None:
                continue
            gain = (t - here) / math.hypot(dx * r, dz * r)
            if best is None or gain > best:
                best, way = gain, (dx, dz)
        n = math.hypot(*way) or 1
        return way[0] / n, way[1] / n

    def strut(self, x, y, z, toward, code, who, angle=55, start=None):
        """A slanted beam from under block x,y,z (its bottom face's middle) down at `angle` toward the slope until it
        meets the ground. Returns the beam or None (an error noted)."""
        if toward in DIRS:
            dx, dz = DIRS[toward]
        else:
            dx, dz = self.slope_dir(x, z)
        if not (dx or dz):
            self.errors.append("%s: у подкоса в %s нет склона рядом — укажи toward" % (who, (x, y, z)))
            return None
        a = math.radians(max(30, min(80, float(angle))))
        # (Under an upper slab the beam meets its underside half a block up; before it hung half a block under it in the
        # air — the player, 23.11.2026: «балки крепятся к воздуху».)
        above = self.cells.get((x, y, z)) or ""
        lift = 0.5 if ("slab" in above and "-up-" in above) else 0.0
        sx, sy, sz = start or (x + 0.5, float(y) + lift, z + 0.5)
        hx, vy = math.cos(a), math.sin(a)
        t = 0.0
        while t < 40:
            t += 0.25
            px, py, pz = sx + dx * hx * t, sy - vy * t, sz + dz * hx * t
            gy = self.top(int(math.floor(px)), int(math.floor(pz)))
            if gy is None:
                break
            if py <= gy + 1:
                if gy + 1.0 > sy - 1.0:
                    return None         # (the ground is right under it: no strut, it would run up into the hill)
                b = [round(sx, 3), round(sy, 3), round(sz, 3), round(px, 3), round(gy + 1.0, 3), round(pz, 3), g(code)]
                self.beams.append(b)
                self.struts_drawn = getattr(self, "struts_drawn", 0) + 1
                return b
        self.errors.append("%s: подкос из %s в сторону %s не достал до земли за 40 блоков" % (who, (x, y, z), toward))
        return None

    def struts(self, w, who):
        code = g(w.get("code") or "supportbeam-oak")
        for p in w["at"]:
            self.strut(int(p[0]), int(p[1]), int(p[2]), w.get("toward") or "slope", code, who, w.get("angle") or 55)

    def chisel(self, w, who):
        at = w.get("at") or []
        if at and not isinstance(at[0], (list, tuple)):
            at = [at]
        mats = [g(m) for m in (w.get("materials") or [])]
        if not mats or len(mats) > 8:
            raise SiteError("%s: materials — от 1 до 8 кодов блоков" % who)
        if w.get("shape"):
            sh = shapes().get(w["shape"])
            if not sh:
                raise SiteError("%s: формы «%s» нет (есть: %s)" % (who, w["shape"], ", ".join(sorted(shapes()))))
            cubs = sh["cuboids"]
        else:
            cubs = w.get("cuboids") or []
        if not cubs or len(cubs) > 64:
            raise SiteError("%s: cuboids — от 1 до 64 кубоидов" % who)
        for c in cubs:
            if len(c) != 7 or not all(0 <= c[i] < c[i + 3] <= 16 for i in range(3)) or not 0 <= c[6] < len(mats):
                raise SiteError("%s: кубоид %s — нужно [x1,y1,z1,x2,y2,z2,m], 0<=a1<a2<=16, m — номер материала" % (who, c))
        turn = w.get("turn") or 0
        if w.get("face"):
            front = (shapes().get(w.get("shape") or "") or {}).get("front")
            if not front:
                raise SiteError("%s: face — только у форм со стороной (front в chisel_shapes.json); у этой — turn" % who)
            ang = {"north": 0, "east": 90, "south": 180, "west": 270}
            if w["face"] not in ang:
                raise SiteError("%s: face north|east|south|west" % who)
            turn = (ang[w["face"]] - ang[front]) % 360
        cubs = turn_cuboids(cubs, turn)
        for p in at:
            x, y, z = (int(v) for v in p)
            self.put(x, y, z, "chiseledblock", who, over=self.cells.get((x, y, z)) == "air")
            self.chisels[(x, y, z)] = {"materials": mats, "cuboids": cubs}

    def clear(self, w, who):
        x1, y1, z1, x2, y2, z2 = (int(v) for v in w["box"])
        for x in range(min(x1, x2), max(x1, x2) + 1):
            for y in range(min(y1, y2), max(y1, y2) + 1):
                for z in range(min(z1, z2), max(z1, z2) + 1):
                    self.put(x, y, z, "air", who, over=True)

    def building(self, b, who, seed):
        site = b.get("site") or {}
        if site.get("y") in (None, ""):
            raise SiteError("%s: на склоне site.y (уровень пола) обязателен" % who)
        y0 = int(site["y"])
        stilts = b.pop("stilts", None)
        ground = (lambda x, z: y0 - 1) if stilts else (lambda x, z: self.top(x, z))
        try:
            plan, info = archcompose.compose(b, ground=ground, seed=seed)
        except archcompose.ComposeError as e:
            raise SiteError("%s: %s" % (who, e))
        box = plan["box"]
        self.boxes.append((who, box))
        for x in range(box[0], box[3] + 1):           # the box above its floor is the building's (a hump cut away)
            for z in range(box[2], box[5] + 1):
                # (dug into the hill: the ground over the roof cut away to the surface — no slab of slope hanging over it)
                gy = self.top(x, z)
                for y in range(box[1] + 1, max(box[4] + 2, (gy or 0) + 1)):
                    if (x, y, z) not in self.cells:
                        self.cells[(x, y, z)] = "air"
                        self.owner[(x, y, z)] = who
        # How deep it sits in the hill: the share of its footprint on natural ground at or over its floor.
        foot = [(x, z) for x in range(box[0], box[3] + 1) for z in range(box[2], box[5] + 1)]
        held = sum(1 for x, z in foot if (self.top(x, z) or -999) >= box[1])
        self.embedded = getattr(self, "embedded", {})
        self.embedded[who] = (held / float(len(foot) or 1), max((self.top(x, z) or 0) - box[1] for x, z in foot))
        for x, y, z, code in plan["cells"]:
            self.put(x, y, z, code, who, over=self.cells.get((x, y, z)) == "air")
        # The floor course over the slope (y0-1): a beam ring under the walls, planks inside, where the ground is lower.
        floor_code = g((stilts or {}).get("floor") or "planks-oak-ud")
        ring_wood = g((stilts or {}).get("ring") or "log-placed-oak")
        for m in info["masses"]:
            x1, z1, x2, z2 = m["box"]
            for x in range(x1, x2 + 1):
                for z in range(z1, z2 + 1):
                    k = (x, y0 - 1, z)
                    if self.cells.get(k) not in (None, "air"):
                        continue
                    gy = self.top(x, z)
                    edge = x in (x1, x2) or z in (z1, z2)
                    if gy is not None and gy >= y0 - 1 and edge:
                        continue
                    # (inside, the floor is boards everywhere — not a patch of the cut rock: the player, 23.11.2026)
                    code = ("%s-%s" % (ring_wood, "we" if z in (z1, z2) else "ns")) if edge and ring_wood.startswith("log") \
                        else (ring_wood if edge else floor_code)
                    self.put(x, y0 - 1, z, code, who, over=True)
        if stilts and stilts.get("struts"):
            code = g(stilts.get("code") or "supportbeam-oak")
            post = g(stilts.get("post") or "log-placed-oak-ud")
            every = max(2, int(stilts.get("every") or 3))
            for m in info["masses"]:
                x1, z1, x2, z2 = m["box"]
                ring = [(x, z) for x in range(x1, x2 + 1) for z in (z1, z2)] + [(x, z) for z in range(z1 + 1, z2) for x in (x1, x2)]
                for x, z in ring:
                    corner = x in (x1, x2) and z in (z1, z2)
                    if not (corner or ((x - x1) % every == 0 and z in (z1, z2)) or ((z - z1) % every == 0 and x in (x1, x2))):
                        continue
                    gy = self.top(x, z)
                    if gy is None:
                        continue
                    if y0 - 1 - gy <= 3:
                        self._post(x, z, y0 - 1, post, who)     # (near the ground: a short post)
                    else:
                        self.strut(x, y0 - 1, z, stilts.get("toward") or "slope", code, who, stilts.get("angle") or 55)
        elif stilts:
            code = g(stilts.get("code") or "log-placed-oak-ud")
            every = max(2, int(stilts.get("every") or 3))
            for m in info["masses"]:
                x1, z1, x2, z2 = m["box"]
                ring = [(x, z) for x in range(x1, x2 + 1) for z in (z1, z2)] + [(x, z) for z in range(z1 + 1, z2) for x in (x1, x2)]
                for x, z in ring:
                    corner = x in (x1, x2) and z in (z1, z2)
                    if corner or ((x - x1) % every == 0 and z in (z1, z2)) or ((z - z1) % every == 0 and x in (x1, x2)):
                        self._post(x, z, y0 - 1, code, who)
        for c in plan.get("dig") or []:
            self.put(c[0], c[1], c[2], "air", who, over=True)
        d = plan.get("door")
        if d and d.get("at"):
            self.doors.append(dict(d, who=who))
        for d in (plan.get("doors") or [])[1:]:
            if d and d.get("at"):
                self.doors.append(dict(d, who=who))
        if plan.get("bed"):
            self.beds.append(plan["bed"])
        self.beams += plan.get("beams") or []
        self.stands.setdefault(who, set()).update(
            (x, box[1] + 1, z) for x in range(box[0], box[3] + 1) for z in range(box[2], box[5] + 1))
        return plan, info

    def finish_rails(self):
        """Rails where nothing joins: not on a cell where one stands on another element, nor before a door."""
        joins = set()
        for who, st in self.stands.items():
            joins |= {c for c in st}
        doorstand = set()
        for d in self.doors:
            s = d.get("stand") or d.get("at")
            if s:
                doorstand |= {(s[0], s[1], s[2]), (s[0], s[1] + 1, s[2])}
        for c, who, code, under, axis in self.rails:
            if c in joins or c in doorstand or _solid(self.cells.get(c)):
                continue
            if self.cells.get((c[0], c[1] - 1, c[2])) and _solid(self.cells.get((c[0], c[1] - 1, c[2]))) and \
                    self.owner.get((c[0], c[1] - 1, c[2])) != who:
                continue        # (the ground or another work right there: a step, not a drop)
            gy = self.top(c[0], c[2])
            if gy is not None and gy >= c[1] - 1:
                continue        # (level with the ground beside: no drop, no rail)
            x, y, z = c
            below = (x, y - 1, z)
            if below not in self.cells or self.cells[below] == "air":
                self.put(x, y - 1, z, under, who + " (под перилами)", over=True)
            m = FENCE.match(code)
            fence = "%s-%s-free" % (m.group(1), axis) if m else code
            self.put(x, y, z, fence, who + " (перила)")

    def finish_edges(self):
        """A walk's outer edges: the frame — a beam under the deck along each straight edge; the handrail — a beam at a
        hand's height on posts, broken where another work, a door or the ground joins (one walks on there)."""
        joins = set()
        for who, st in self.stands.items():
            for c in st:
                joins.add((who, c))
        doorstand = set()
        for d in self.doors:
            st = d.get("stand") or d.get("at")
            if st:
                doorstand.add((st[0], st[1], st[2]))
        runs = {}
        for who, kind, code, (x, Y, z), (dx, dz) in self.edges:
            out = (x + dx, Y + 1, z + dz)
            if kind == "handrail":
                if out in doorstand or any(c == out and w != who for w, c in joins):
                    continue
                gy = self.top(out[0], out[2])
                if gy is not None and gy >= Y - 1:
                    continue
                self.guarded.add(out)
            key = (who, kind, code, dx, dz, x if dx else z)
            runs.setdefault(key, []).append(z if dx else x)
        for (who, kind, code, dx, dz, fixed), alongs in runs.items():
            alongs.sort()
            groups, cur = [], [alongs[0]]
            for a in alongs[1:]:
                if a == cur[-1] + 1:
                    cur.append(a)
                else:
                    groups.append(cur)
                    cur = [a]
            groups.append(cur)
            Y = next(e[3][1] for e in self.edges if e[0] == who)
            for gr in groups:
                lo, hi = gr[0], gr[-1] + 1
                inset = 0.15
                if dx:          # an edge along z at x = fixed (+1 when facing east)
                    ex = fixed + (1 - inset if dx > 0 else inset)
                    pa, pb = (ex, lo + 0.0), (ex, hi + 0.0)
                    pt = lambda u, h: (pa[0], h, u)          # noqa: E731
                else:
                    ez = fixed + (1 - inset if dz > 0 else inset)
                    pt = lambda u, h: (u, h, ez)             # noqa: E731
                    pa, pb = (lo, ez), (hi, ez)
                ua, ub = (pa[1], pb[1]) if dx else (pa[0], pb[0])
                if kind == "frame":
                    self.beams.append([round(v, 3) for v in pt(ua, Y + 0.25)] + [round(v, 3) for v in pt(ub, Y + 0.25)] + [code])
                else:
                    h = Y + 1 + 0.95
                    self.beams.append([round(v, 3) for v in pt(ua, h)] + [round(v, 3) for v in pt(ub, h)] + [code])
                    span = hi - lo
                    k = 0.0
                    while k <= span + 1e-6:
                        u = ua + k
                        self.beams.append([round(v, 3) for v in pt(u, Y + 1.0)] + [round(v, 3) for v in pt(u, h)] + [code])
                        k += 2.0 if span > 2 else span
                        if span == 0:
                            break

    def tidy_ground(self):
        """Where the top of the natural ground was cut away, what lay on it (snow, grass, stones) goes too — before, the
        winter's snow and grass hung in the air over the cuts (the player, 23.11.2026)."""
        tops = {}
        for (x, y, z), c in list(self.cells.items()):
            if c == "air":
                gy = self.ground(x, z)
                if gy is not None and y == gy:
                    tops[(x, z)] = gy
        for (x, z), gy in tops.items():
            for yy in (gy + 1, gy + 2):
                if (x, yy, z) not in self.cells:
                    self.cells[(x, yy, z)] = "air"
                    self.owner[(x, yy, z)] = "(снег и трава над выемкой)"

    def connect_fences(self):
        """Each fence joined to the fences beside it at its level (the game's variants name the sides it joins: n, e, s, w);
        a fence alone (a stair's rail, a step apart from the next) keeps the axis it was given — before, a wrong axis
        turned rails across the stair (the player, 23.11.2026: «забор стоит криво»)."""
        fences = {k: FENCE.match(c) for k, c in self.cells.items() if FENCE.match(c)}
        for (x, y, z), m in fences.items():
            sides = "".join(n for n, (dx, dz) in (("n", (0, -1)), ("e", (1, 0)), ("s", (0, 1)), ("w", (-1, 0)))
                            if (x + dx, y, z + dz) in fences)
            if not sides or len(sides) == 1:
                axis = m.group(2) if m.group(2) in ("ew", "ns") else "ew"
                if len(sides) == 1:     # (a line's end: its stub toward the line and on along it)
                    axis = "ns" if sides in "ns" else "ew"
                sides = axis
            self.cells[(x, y, z)] = "%s-%s-free" % (m.group(1), sides)


def _rect(r):
    x1, z1, x2, z2 = (int(v) for v in r)
    return min(x1, x2), min(z1, z2), max(x1, x2), max(z1, z2)


def _num(v):
    try:
        return int(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _points(w):
    """The [x, z] points of a line work as the model writes it: points, line, or its ends from/to, start/end — each a
    [x, z] or an [x, y, z] (its y, even a null one, left out); None when there are none."""
    pts = w.get("points") or w.get("line")
    if not pts:
        a = w.get("from") if isinstance(w.get("from"), (list, tuple)) else w.get("start")
        b = w.get("to") if isinstance(w.get("to"), (list, tuple)) else w.get("end")
        pts = [p for p in (a, b) if isinstance(p, (list, tuple))]
    if not pts or not all(isinstance(p, (list, tuple)) and len(p) >= 2 and _num(p[0]) is not None
                          and _num(p[-1]) is not None for p in pts):
        return None
    return [[int(p[0]), int(p[-1])] for p in pts]


def _wall_args(w, who):
    """A wall as the model writes it (25.11.2026, Проба: «w0:wall: 'points'», «'to'» — the model wrote walls from point
    to point, the block as «block» or «material»): (points, base, top, height, code). The documented form —
    points, from: y|"ground", to: Y, code — and its variants: from/to or start/end as [x, z] ends; top/y for to;
    height (blocks over the ground, 1 when nothing gives the top); block/material for code. What cannot be read is a
    defect the architect gets back in plain words, not a crash."""
    frm, to = w.get("from"), w.get("to")
    pts = _points(w)
    if not pts:
        raise SiteError('у стены нет точек — "points": [[x, z], …] (или концы "from"/"to": [x, z])')
    base = "ground" if frm is None or isinstance(frm, (list, tuple)) or frm == "ground" else _num(frm)
    if base is None:
        raise SiteError('"from" стены — высота блока или "ground", а не %r' % (frm,))
    top = _num(to) if not isinstance(to, (list, tuple)) else None
    if top is None:
        top = _num(w.get("top")) if w.get("top") is not None else _num(w.get("y"))
    height = _num(w.get("height")) or 1
    code = w.get("code") or w.get("block") or w.get("material")
    if not code:
        raise SiteError('у стены не назван блок — "code": код блока игры')
    return pts, base, top, height, g(code)


def _line(points):
    out = []
    pts = [(int(p[0]), int(p[-1])) for p in points]
    if len(pts) == 1:
        return pts
    for a, b in zip(pts, pts[1:]):
        n = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
        if n == 0:                       # (a segment of one point — the model writes a single post so: 25.11.2026,
            if not out or out[-1] != a:  #  «division by zero» on Проба)
                out.append(a)
            continue
        for k in range(n + 1):
            c = (a[0] + round((b[0] - a[0]) * k / n), a[1] + round((b[1] - a[1]) * k / n))
            if not out or out[-1] != c:
                out.append(c)
    return out


def _solid(code):
    """A cell one cannot walk through (stairs and slabs are walked on; doors, fences are handled apart)."""
    if not code or code == "air":
        return False
    c = g(code)
    if c.startswith(("door-", "lantern-", "torch", "flowerpot", "tallgrass", "flower-", "fern", "sign-", "painting-",
                     "shelf-", "toolrack-", "torchholder", "carpet", "wildvine", "ivy", "rug")):
        return False
    return True


def expand(answer, ground, water=lambda x, z: False, seed=0):
    """A Site from a settlement answer. Element names: b<i>:<name>, w<i>:<op>."""
    s = Site(ground, water)
    works = answer.get("works") or []
    order = sorted(range(len(works)), key=lambda i: {"level": 0, "clear": 1, "wall": 2}.get(works[i].get("op"), 5))
    for i in order:         # the land first, then what stands on it
        w = works[i]
        if w.get("op") not in ("level", "clear", "wall"):
            continue
        who = "w%d:%s" % (i, w.get("op"))
        try:
            getattr(s, {"level": "level", "clear": "clear", "wall": "wall"}[w["op"]])(w, who)
        except (SiteError, KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            s.errors.append("%s: %s" % (who, e))
    plans = []
    for i, b in enumerate(answer.get("buildings") or []):
        who = "b%d:%s" % (i, b.get("name") or i)
        try:
            plans.append((who,) + s.building(b, who, seed + i))
        except (SiteError, KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            s.errors.append(str(e) if isinstance(e, SiteError) else "%s: %s" % (who, e))
    for i, w in enumerate(works):
        op = w.get("op")
        if op in ("level", "clear", "wall"):
            continue
        who = "w%d:%s" % (i, op)
        fn = {"stair": s.stair, "walk": s.walk, "posts": s.posts, "cells": s.raw, "chisel": s.chisel,
              "struts": s.struts, "path": s.path, "field": s.field}.get(op)
        if fn is None:
            s.errors.append("%s: нет такой работы (level, wall, stair, walk, path, field, posts, struts, cells, chisel, clear)" % who)
            continue
        try:
            fn(w, who)
        except (SiteError, KeyError, TypeError, ValueError, IndexError, ZeroDivisionError) as e:
            s.errors.append("%s: %s" % (who, e))
    s.finish_rails()
    s.finish_edges()
    s.connect_fences()
    s.tidy_ground()
    s.plans = plans
    return s


# ---- checks ----
def check_codes(s):
    bad = {}
    for k, c in s.cells.items():
        if c == "air" or c == "chiseledblock":
            continue
        if archcatalog.cls(c) == "unsupported" and not c.startswith(("bed-", "door-")):
            bad.setdefault(c, k)
    for k, ch in s.chisels.items():
        for m in ch["materials"]:
            f = archcatalog.family(m)
            if f is None or archcatalog.cls(m) not in ("solid", "trim"):
                bad.setdefault(m + " (материал резьбы: только сплошной блок)", k)
    return ["неизвестный блок «%s» (например, в %s)" % (c, k) for c, k in sorted(bad.items())]


# What the game does not take for a holding face (23.11.2026, «Проба», the cliff village after a restart: shelves and
# torch holders on wattle walls, a tapestry, lanterns on carved rails — all taken off at the start of the world).
NOT_HOLDING = ("fence", "wattle", "slab", "stairs", "pane", "door", "lantern", "ladder", "shelf", "table", "chair",
               "barrel", "chest", "crate", "bed-", "trunk", "torch", "sign", "painting", "tapestry", "flowerpot",
               "roofing", "thatch", "leaves", "hay", "basket", "vessel", "crock", "pot-", "toolrack", "carpet", "rug")


def holds(s, at, code, off):
    """Whether the block `code` in cell `at` holds a thing beside it (off: from the thing to it) as the game wants: a full
    solid block; under a thing standing on it, an upper slab or a carved block flat and full on top too."""
    if not code or code == "air":
        return False
    if code == "chiseledblock":
        ch = s.chisels.get(at)
        return bool(ch) and chisel_top(ch) >= 16 and (off == (0, -1, 0) or chisel_volume(ch) >= 0.9)
    if off == (0, -1, 0):
        # Standing on it: furniture, fences, an upper slab hold a lantern or a crate (they stayed after the restart); a
        # carved block only when flat and full on top (above), loose things and plants never.
        return not code.startswith(("leaves", "tallgrass", "flower", "fern", "snowlayer", "carpet", "rug", "torch")) and \
            not ("slab" in code and "-down-" in code) and code != "air"
    return _solid(code) and not any(w in code for w in NOT_HOLDING)


def check_support(s):
    """Things that need a block to hold them (on a wall, under a ceiling, on a floor) and have none."""
    out = []
    for (x, y, z), c in s.cells.items():
        if c == "air":
            continue
        off = archcatalog.support(c)
        if not off:
            continue
        h = (x + off[0], y + off[1], z + off[2])
        hc = s.cells.get(h)
        if hc is not None:
            ok = holds(s, h, hc, off)
        else:
            gy = s.top(h[0], h[2])
            ok = gy is not None and h[1] <= gy
        if not ok:
            out.append("«%s» в %s не на чем держаться (%s)" % (c, (x, y, z), s.owner.get((x, y, z))))
    return out


def surface(s, x, y, z):
    """(height of what one stands on in cell column x,z for feet cell y, kind) or None: a full block under the feet, a
    stair or a slab in the feet cell."""
    here = s.cells.get((x, y, z))
    if here == "chiseledblock":
        t = chisel_top(s.chisels[(x, y, z)])
        if 0 < t <= 8:
            return y + t / 16.0, here
    if s.cells.get((x, y - 1, z)) == "chiseledblock":
        t = chisel_top(s.chisels[(x, y - 1, z)])
        if t >= 12:
            return y - 1 + t / 16.0, "chiseledblock"
        if not (here == "chiseledblock"):
            return None
    if here and here != "air" and ("stairs" in here and "-up-" in here):
        return y + 0.5, here
    if here and here != "air" and "slab" in here and "-down-" in here:
        return y + 0.5, here
    below = s.cells.get((x, y - 1, z))
    if below is not None:
        if below == "air":
            return None
        if "fence" in below or not _solid(below):
            return None
        if "stairs" in below and "-up-" in below:
            return None             # (one stands IN a stair's cell, see above)
        return float(y), below
    gy = s.top(x, z)
    if gy is not None and gy == y - 1 and not s.water(x, z):
        return float(y), "ground"
    return None


def passable(s, x, y, z):
    c = s.cells.get((x, y, z))
    if c is None:
        gy = s.top(x, z)
        return gy is None or y > gy
    if c == "air":
        return True
    if "stairs" in c and "-up-" in c:
        return True
    if "slab" in c and "-down-" in c:
        return True
    if c.startswith("door-"):
        return True
    if c == "chiseledblock":
        ch = s.chisels.get((x, y, z))
        return bool(ch) and chisel_top(ch) <= 8      # (a tall carving — a rail, a post — stops one, as in the game)
    return not _solid(c)


def _stair_heights(code, y, move):
    """(exit, enter) heights for a stair in cell y moving by `move` (a DIRS name)."""
    side = code.split("-up-")[1].split("-")[0]
    if move == side:
        return y + 1.0, y + 0.5
    if move == OPP.get(side):
        return y + 0.5, y + 1.0
    return y + 1.0, y + 0.5


def walk_graph(s, start, box, budget=400000):
    """Cells one reaches from start (a feet cell) without jumping (a rise of 0.5 at most: stairs, slabs), falling 3 at
    most, with headroom for a body of 1.85."""
    x1, y1, z1, x2, y2, z2 = box
    seen = {tuple(start)}
    todo = [tuple(start)]
    while todo and len(seen) < budget:
        x, y, z = todo.pop()
        here = surface(s, x, y, z)
        if here is None:
            continue
        for name, (dx, dz) in DIRS.items():
            nx, nz = x + dx, z + dz
            if not (x1 <= nx <= x2 and z1 <= nz <= z2):
                continue
            hx = here[0]
            if "stairs" in here[1]:
                hx = _stair_heights(here[1], y, name)[0]
            for ny in range(y + 1, y - FALL - 1, -1):
                if (nx, ny, nz) in seen or not (y1 <= ny <= y2):
                    continue
                there = surface(s, nx, ny, nz)
                if there is None:
                    continue
                hn = there[0]
                if "stairs" in there[1]:
                    hn = _stair_heights(there[1], ny, name)[1]
                if hn - hx > 0.55 or hx - hn > FALL:
                    continue
                top = max(hx, hn)
                ok = all(passable(s, nx, yy, nz) for yy in range(int(math.floor(hn)), int(math.floor(hn + BODY)) + 1))
                ok = ok and all(passable(s, x, yy, z) for yy in range(int(math.floor(hx)), int(math.floor(top + BODY)) + 1))
                if ok:
                    seen.add((nx, ny, nz))
                    todo.append((nx, ny, nz))
                break
    return seen


def check_walk(s, entry, margin=6):
    """Doors one cannot reach from the entry (by the door's standing cell before it)."""
    pts = [k for k, c in s.cells.items() if c != "air"] + [tuple(entry)]
    if not pts:
        return [], set()
    box = (min(p[0] for p in pts) - margin, min(p[1] for p in pts) - 4, min(p[2] for p in pts) - margin,
           max(p[0] for p in pts) + margin, max(p[1] for p in pts) + 6, max(p[2] for p in pts) + margin)
    seen = walk_graph(s, entry, box)
    out = []
    for d in s.doors:
        st = d.get("stand")
        if not st:
            continue
        st = tuple(st)
        if st not in seen:
            out.append("до двери «%s» (%s, встать на %s) от входа не дойти без прыжков" % (d.get("who"), d.get("at"), list(st)))
    return out, seen


def check_beams(s):
    """A beam that passes through a block of the settlement (not the ground at its foot): a strut through a deck."""
    out = []
    for b in s.beams:
        a, e = b[:3], b[3:6]
        L = math.dist(a, e)
        n = max(2, int(L / 0.2))
        hit = None
        ends = {tuple(int(math.floor(v)) for v in a), tuple(int(math.floor(v)) for v in e)}
        for i in range(1, n):
            t = i / float(n)
            p = (a[0] + (e[0] - a[0]) * t, a[1] + (e[1] - a[1]) * t, a[2] + (e[2] - a[2]) * t)
            c = (int(math.floor(p[0])), int(math.floor(p[1])), int(math.floor(p[2])))
            if c in ends:
                continue
            code = s.cells.get(c)
            if not code or code == "air" or not _solid(code) or "fence" in code or code == "chiseledblock":
                continue
            f = p[1] - math.floor(p[1])
            if "slab" in code and (("-up-" in code and f < 0.55) or ("-down-" in code and f > 0.45)):
                continue
            if "stairs" in code and "-up-" in code and f > 0.5:
                continue        # (over a step: only its back half is that high — a handrail over the nosings is clear)
            hit = (c, code)
            break
        if hit:
            out.append("балка %s → %s проходит сквозь «%s» в %s" % ([round(v, 1) for v in a], [round(v, 1) for v in e],
                                                                      hit[1], hit[0]))
    return out


def check_floating(s):
    """Carved blocks with nothing beside, under or over them (a rail of carving hanging in the air)."""
    out = []
    for (x, y, z), ch in s.chisels.items():
        held = False
        for d in ((0, -1, 0), (1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0)):
            c = (x + d[0], y + d[1], z + d[2])
            code = s.cells.get(c)
            if code is None:
                gy = s.top(c[0], c[2])
                if gy is not None and c[1] <= gy:
                    held = True
            elif code != "air":
                held = True
            if held:
                break
        if not held:
            out.append("резной блок в %s висит в воздухе (%s)" % ((x, y, z), s.owner.get((x, y, z))))
            continue
        # A thin carving (a rail, a post) stands on something under it, not on its neighbours in the air (the player,
        # 23.11.2026: by the top fields «забор… чизелингом… просто висит в воздухе»).
        below = s.cells.get((x, y - 1, z))
        gy = s.top(x, z)
        on = (below not in (None, "air")) or (below is None and gy is not None and y - 1 <= gy)
        if chisel_volume(ch) < 0.35 and not on:
            out.append("тонкая резьба в %s ни на чём не стоит (%s)" % ((x, y, z), s.owner.get((x, y, z))))
    return out


def check_edges(s, seen):
    """Open edges and holes where one stands on the works: a step off into a drop of 3 or more with nothing to stop it
    (no rail, no wall) — a gap between a deck and a house, a gallery's open side."""
    out = []
    mine = set()
    for who, st in s.stands.items():
        mine |= {(c, who) for c in st}
    told = set()
    for (c, who) in sorted(mine):
        if c not in seen:
            continue
        x, y, z = c
        for name, (dx, dz) in DIRS.items():
            n = (x + dx, y, z + dz)
            if n in s.guarded or not (passable(s, *n) and passable(s, n[0], y + 1, n[2])):
                continue
            ok = False
            for yy in range(y, y - 2, -1):        # (a step down of one is a step; two — a pit one does not climb out of)
                if surface(s, n[0], yy, n[2]) is not None:
                    ok = True
                    break
            if ok:
                continue
            key = (who, n)
            if key in told:
                continue
            told.add(key)
            out.append((who, n))
    by = {}
    for who, n in out:
        by.setdefault(who.split(" ")[0], []).append(n)
    return ["%s: открытый край или дыра — обрыв на 2 и больше в %d местах, например %s" % (w, len(v), v[:3])
            for w, v in sorted(by.items())]


def check(s, entry):
    errs = list(s.errors) + check_codes(s) + check_support(s) + check_beams(s) + check_floating(s)
    walk, seen = check_walk(s, entry) if entry else ([], set())
    errs += check_edges(s, seen)
    return errs, walk, seen


def works_plan(s, title=""):
    """A plan residents build by hand (worksorder.py: dig, till, water, build) from the expanded works: the natural ground
    the works cut away — `dig`; the farmland — soil set where the ground is lower, then `till` columns [x,z]; the water
    cells of fields —`water` (filled from a bucket); every other block — `cells` (as an architect's building
    plan). Carvings and beams residents do not make by hand go apart (`notMade`), the build goes on without them."""
    cells, dig, till, water, not_made = [], [], [], [], []
    for (x, y, z), c in sorted(s.cells.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        gy = s.ground(x, z)
        natural = gy is not None and y <= gy
        if c == "air":
            if natural:
                dig.append([x, y, z])
            continue
        if c.startswith("farmland"):
            till.append([x, z])
            if not natural:
                cells.append([x, y, z, "soil-medium-none"])
            continue
        if c == "chiseledblock":
            not_made.append([x, y, z, "chiseledblock"])
            continue
        if natural and c.startswith(("soil-", "gravel-", "rock-")):
            continue            # (the ground as it is)
        cells.append([x, y, z, c])
    dig.sort(key=lambda c: (-c[1], c[2], c[0]))     # (top down: a cut of several layers is dug as a player digs it)
    for f in s.fluids:
        water.append(list(f[:3]))
        gy = s.ground(f[0], f[2])
        if gy is not None and f[1] <= gy and list(f[:3]) not in dig:
            dig.append(list(f[:3]))
    pts = [c[:3] for c in cells] + dig + [[x, s.ground(x, z), z] for x, z in till if s.ground(x, z) is not None] + water
    if not pts:
        return None
    box = [min(p[0] for p in pts), min(p[1] for p in pts), min(p[2] for p in pts),
           max(p[0] for p in pts), max(p[1] for p in pts), max(p[2] for p in pts)]
    mats = {}
    for c in cells:
        mats[c[3]] = mats.get(c[3], 0) + 1
    plan = {"kind": "works", "title": title, "cells": cells, "dig": dig, "till": till, "water": water,
            "box": box, "origin": box[:3], "size": [box[3] - box[0] + 1, box[5] - box[2] + 1],
            "materials": mats, "beams": [], "notMade": not_made + [["beam"] + b for b in s.beams]}
    # What stands in a cell of the plan (the soil a path, a floor or a pit's rim is set into) is dug out as the block is set, as
    # a player digs a path — the builder does it by itself (Housing.cs: the plan's `replace`; «Тест-100» e5 order 368:
    # «placed 0 of 18 … taken by soil-low-normal (replace=true to dig it out first)», the agent never named it).
    if cells:
        plan["replace"] = True
    return plan


def job(s, cleanup_box=None):
    """A ClaudeBuilder job (operations/port-village/prebuild.py's shape): cuts and blocks, doors, beds, beams."""
    door_rot = {"south": 0.0, "east": math.pi / 2, "north": math.pi, "west": -math.pi / 2}
    blocks, fills, doors = {}, [], []
    for k, c in s.cells.items():
        if c != "chiseledblock":
            blocks[k] = "game:" + c
    chisels = [{"pos": list(k), "materials": ["game:" + m for m in ch["materials"]], "cuboids": ch["cuboids"]}
               for k, ch in s.chisels.items()]
    for d in s.doors:
        doors.append({"pos": d["at"], "code": "game:" + g(d.get("code") or "door-solid-oak"),
                      "rot": door_rot.get(d.get("side") or "south", 0.0), "invert": False, "opened": False})
        blocks.pop(tuple(d["at"]), None)
        blocks.pop((d["at"][0], d["at"][1] + 1, d["at"][2]), None)
    for bed in s.beds:
        blocks[tuple(bed["head"])] = "game:%s-head-%s" % (bed.get("code") or "bed-hay", bed.get("side") or "north")
        blocks[tuple(bed["feet"])] = "game:%s-feet-%s" % (bed.get("code") or "bed-hay", bed.get("side") or "north")
    pts = list(blocks)
    bbox = [min(p[0] for p in pts) - 2, min(p[1] for p in pts) - 2, min(p[2] for p in pts) - 2,
            max(p[0] for p in pts) + 2, max(p[1] for p in pts) + 4, max(p[2] for p in pts) + 2]
    if cleanup_box:
        fills += cleanup_box
    rows = sorted(blocks.items(), key=lambda kv: (kv[1] != "game:air", kv[0][1], kv[0][2], kv[0][0]))
    return {"loadArea": [bbox[0] - 16, bbox[2] - 16, bbox[3] + 16, bbox[5] + 16], "removeFallingEntities": bbox,
            "build": {"bbox": bbox, "fills": fills, "blocks": [[k[0], k[1], k[2], v] for k, v in rows],
                      "chisels": chisels, "beams": [], "doors": doors, "decors": [], "late": [],
                      "fluids": [[f[0], f[1], f[2], "game:" + f[3]] for f in s.fluids]},
            "_beams": s.beams}
