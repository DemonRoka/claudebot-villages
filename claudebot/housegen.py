"""A house from DECISIONS, not from a template (24.11.2026; docs/gdmc-study.md — the idea of GDMC's Tome: «the spec records
decisions; walls, windows, stairs are computed from them, so a spec cannot give a broken house»).

The spec (a dict, JSON) — every field may be pinned by the architect or left open; an open field is decided by code from
the seed, each by a stream of its own (pinning one decision does not move the others):

  {"seed": 7,
   "footprint": [{"x": 0, "z": 0, "w": 7, "d": 5, "walls": 3}, {"x": 2, "z": 5, "w": 3, "d": 3, "walls": 2}],
                                   # rectangles (the first is the core; the others touch it), relative to the origin;
                                   # walls — wall height in courses (a wing may be lower)
   "roof": {"shape": "gable|hip|shed|flat", "ridge": "x|z", "material": "thatch", "overhang": true,
            "high": "n|s|e|w"},    # (shed: the side it rises to); a rectangle may carry its own "roof": {...}
   "style": {"walls": "logs:pine", "corners": "logs:pine", "foundation": "cobble:granite", "floor": "planks:pine",
             "fill": "logs:pine", "support": "logs:pine", "door": "solid:pine" | "crude"},
   "door": {"side": "n|s|e|w"} | {"toward": [x, z]},   # the street side, or a point to face
   "windows": {"every": 3, "course": 1},                # a window every N cells along a straight wall; 0 — none
   "site": {"floor": "auto" | <y>}}                     # auto: the median of the ground, the 75th percentile on a slope

build(spec, origin, ground) -> (plan, resolved spec, notes). The plan is the architect's plan format (cells, door, masses,
origin, size, beams…), checked by archcheck and built by the residents (`build plan=`).

The stages, each its own function: footprint → site (floor level, foundation, cut) → walls → door → windows → roof
(a height map: each rectangle's distance to its eaves, the union's maximum — ridges, hips and valleys come by
themselves for any outline) → roof pieces by the developers' rules (roofpiece) → supports where a piece has nothing
to be set against.
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from house import block, part  # noqa: E402

DIRS = {"n": (0, -1), "e": (1, 0), "s": (0, 1), "w": (-1, 0)}
NAMES = {"n": "north", "e": "east", "s": "south", "w": "west"}
CW = ["n", "e", "s", "w"]                       # clockwise
DIAG = {("n", "e"): (1, -1), ("e", "s"): (1, 1), ("s", "w"): (-1, 1), ("w", "n"): (-1, -1)}


class SpecError(ValueError):
    """All that is wrong with a spec at once (Tome: errors reported together)."""


# ------------------------------------------------------------------------------------------------- resolve

def _rng(seed, stream):
    return random.Random("%s/%s" % (seed, stream))


def resolve(spec, village=None):
    """The spec with every open decision made (seed streams); raises SpecError with all faults together."""
    s = json.loads(json.dumps(spec or {}))
    seed = s.setdefault("seed", 1)
    village = village or {}
    errs = []
    fp = s.get("footprint")
    if not fp:
        r = _rng(seed, "footprint")
        w, d = r.choice([(7, 5), (8, 6), (9, 6), (6, 5)])
        fp = [{"x": 0, "z": 0, "w": w, "d": d}]
        if r.random() < 0.5:                   # a wing on a long side
            ww = r.randint(3, max(3, w // 2))
            fp.append({"x": r.randint(0, w - ww), "z": d, "w": ww, "d": r.randint(3, 4)})
        s["footprint"] = fp
    for i, rc in enumerate(fp):
        for k in ("x", "z", "w", "d"):
            if not isinstance(rc.get(k), int):
                errs.append("footprint[%d].%s: целое число" % (i, k))
        if isinstance(rc.get("w"), int) and isinstance(rc.get("d"), int) and (rc["w"] < 3 or rc["d"] < 3):
            errs.append("footprint[%d]: меньше 3×3 — не комната" % i)
        rc.setdefault("walls", 3 if i == 0 else _rng(seed, "walls%d" % i).choice([2, 3]))
        if not 2 <= rc["walls"] <= 6:
            errs.append("footprint[%d].walls: 2…6" % i)
    if not errs:
        cells = [set(_rect_cells(rc)) for rc in fp]
        for i in range(1, len(fp)):
            if not any(_touch(cells[i], cells[j]) for j in range(i)):
                errs.append("footprint[%d] не примыкает к остальным стороной" % i)
    roof = s.setdefault("roof", {})
    r = _rng(seed, "roof")
    roof.setdefault("shape", r.choice(["gable", "gable", "hip"]))
    roof.setdefault("material", village.get("roof") or "thatch")
    roof.setdefault("overhang", True)
    if roof["shape"] not in ("gable", "hip", "shed", "flat"):
        errs.append("roof.shape: gable | hip | shed | flat")
    st = s.setdefault("style", {})
    wood = village.get("wood") or "pine"
    st.setdefault("walls", "logs:%s" % wood)
    st.setdefault("corners", st["walls"])
    st.setdefault("fill", st["walls"])
    st.setdefault("support", "logs:%s" % wood)
    st.setdefault("door", "solid:%s" % wood)
    if village.get("rock"):
        st.setdefault("foundation", "cobble:%s" % village["rock"])
    s.setdefault("windows", {"every": _rng(seed, "windows").choice([2, 3, 4]), "course": 1})
    s.setdefault("door", {})
    s.setdefault("site", {"floor": "auto"})
    if errs:
        raise SpecError("; ".join(errs))
    return s


def _rect_cells(rc):
    return [(x, z) for x in range(rc["x"], rc["x"] + rc["w"]) for z in range(rc["z"], rc["z"] + rc["d"])]


def _touch(a, b):
    return any((x + dx, z + dz) in b for x, z in a for dx, dz in DIRS.values())


# ------------------------------------------------------------------------------------------------- the stages

class House:
    def __init__(self, spec, origin, ground):
        self.s = spec
        self.ox, self.oz = origin[0], origin[-1]
        self.ground = ground
        self.cells = {}                 # (x, y, z) -> code
        self.order = []
        self.dig = []
        self.notes = []
        self.rects = [dict(rc, x=rc["x"] + self.ox, z=rc["z"] + self.oz) for rc in spec["footprint"]]
        self.foot = {}                  # (x, z) -> index of the first rectangle that has it
        for i, rc in enumerate(self.rects):
            for c in _rect_cells(rc):
                self.foot.setdefault(c, i)
        self.mats = {k: part(v) for k, v in spec["style"].items() if k != "door" and v}

    def put(self, x, y, z, code):
        k = (x, y, z)
        if k not in self.cells:
            self.order.append(k)
        self.cells[k] = code

    def inside(self, x, z):
        return (x, z) in self.foot

    def wall_h(self, x, z):
        """Wall courses at a cell: the highest of the rectangles it belongs to."""
        return max(rc["walls"] for rc in self.rects if rc["x"] <= x < rc["x"] + rc["w"] and rc["z"] <= z < rc["z"] + rc["d"])

    # -- site
    def site(self):
        hs = sorted(h for h in (self.ground(x, z) for x, z in self.foot) if h is not None)
        want = self.s["site"].get("floor", "auto")
        if isinstance(want, int):
            top = want - 1
        elif not hs:
            raise SpecError("под домом земля не известна")
        elif hs[-1] - hs[0] <= 3:
            top = hs[len(hs) // 2]                       # the median
        else:
            top = hs[min(len(hs) - 1, (len(hs) * 3) // 4)]   # a slope: into the hill (Tome: 75th percentile)
            self.notes.append("склон %d…%d: пол на 75-м проценте, дом врезан в склон" % (hs[0], hs[-1]))
        self.y0 = top + 1

    def prepare(self, plan):
        """The site levelled as the village's levelling does it (village_architect.prep_site: the box and the way to the
        door brought to the floor's level, the cut's edge left in steps) — the land the rest stands on. «none» in
        site.prepare: the house on the land as it is, a plinth down to the ground."""
        if self.s["site"].get("prepare", "level") == "none":
            return None
        import village_architect as va
        prep, after = va.prep_site(self.ground, plan, self.y0)
        self.ground = after
        return prep

    def foundation(self):
        found = self.mats.get("foundation")
        floor = self.mats.get("floor")
        for x, z in self.foot:
            g = self.ground(x, z)
            g = self.y0 - 1 if g is None else g
            for y in range(self.y0, g + 1):
                self.dig.append([x, y, z])               # the ground above the floor: cut
            for y in range(g + 1, self.y0 - 1):
                self.put(x, y, z, block(found or self.mats["walls"], "ud"))   # a plinth down to the ground
            edge = self.edge(x, z)
            if g < self.y0 - 1 or floor or found:
                code = block(found, "ud") if (found and (edge or not floor)) else (block(floor, "we") if floor else None)
                if code is None:
                    code = block(self.mats["walls"], "ud")
                self.put(x, self.y0 - 1, z, code)

    def edge(self, x, z):
        return any(not self.inside(x + dx, z + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1))

    # -- walls
    def walls(self):
        self.ring = [(x, z) for (x, z) in self.foot if self.edge(x, z)]
        self.posts = set()
        for x, z in self.ring:
            out = [k for k, (dx, dz) in DIRS.items() if not self.inside(x + dx, z + dz)]
            ax = {k in ("e", "w") for k in out}
            if len(ax) == 2 or not out:                  # convex corner, or a concave one (only a diagonal outside)
                self.posts.add((x, z))
        self.side_of = {}
        for x, z in self.ring:
            out = [k for k, (dx, dz) in DIRS.items() if not self.inside(x + dx, z + dz)]
            if len(out) == 1:
                self.side_of[(x, z)] = out[0]

    def lay_walls(self, gaps, holes):
        for y_off in range(max(rc["walls"] for rc in self.rects)):
            for x, z in sorted(self.ring, key=lambda c: (c not in self.posts, c)):
                if y_off >= self.wall_h(x, z):
                    continue
                y = self.y0 + y_off
                if (x, z) in gaps and y_off < 2:
                    continue
                if (x, y, z) in holes:
                    continue
                side = self.side_of.get((x, z))
                if (x, z) in self.posts:
                    code = block(self.mats["corners"], "ud")
                else:
                    code = block(self.mats["walls"], "we" if side in ("n", "s") else "ns")
                self.put(x, y, z, code)

    # -- door
    def door(self):
        want = self.s["door"].get("side")
        toward = self.s["door"].get("toward")
        core = self.rects[0]
        cands = [c for c, sd in self.side_of.items() if c not in self.posts and self.wall_h(*c) >= 2]
        if not cands:
            raise SpecError("двери негде встать: нет прямого участка стены")
        if want:
            on = [c for c in cands if self.side_of[c] == want]
            if not on:
                raise SpecError("door.side=%s: на этой стороне нет прямой стены" % want)
            cands = on
        cx, cz = core["x"] + core["w"] / 2.0, core["z"] + core["d"] / 2.0
        tx, tz = toward if toward else (cx, cz + 100)

        def score(c):
            dx, dz = DIRS[self.side_of[c]]
            out = (c[0] + dx * 3, c[1] + dz * 3)
            mid = abs(c[0] - cx) + abs(c[1] - cz) if self.side_of[c] in ("n", "s") else abs(c[1] - cz)
            return ((out[0] - tx) ** 2 + (out[1] - tz) ** 2) ** 0.5 + 0.3 * mid + (0 if self.foot[c] == 0 else 2)
        c = min(cands, key=score)
        self.door_at = c
        return {c}

    # -- windows (after the door; Tome: after the rooms — not on a partition)
    def windows(self):
        every = int(self.s["windows"].get("every") or 0)
        course = int(self.s["windows"].get("course", 1))
        holes = set()
        if every <= 0:
            return holes
        for (x, z), side in sorted(self.side_of.items()):
            if (x, z) in self.posts or self.wall_h(x, z) < course + 2:
                continue
            if abs(x - self.door_at[0]) + abs(z - self.door_at[1]) <= 1:
                continue
            along = x if side in ("n", "s") else z
            # the run of straight wall this cell is on: windows at its rhythm, from the middle out
            run = self._run(x, z, side)
            if len(run) < 3:
                continue
            mid = run[len(run) // 2]
            if (along - mid) % every == 0 and run[0] < along < run[-1]:
                holes.add((x, self.y0 + course, z))
        return holes

    def _run(self, x, z, side):
        dx, dz = (1, 0) if side in ("n", "s") else (0, 1)
        a = b = (x, z)
        while self.side_of.get((a[0] - dx, a[1] - dz)) == side and (a[0] - dx, a[1] - dz) not in self.posts:
            a = (a[0] - dx, a[1] - dz)
        while self.side_of.get((b[0] + dx, b[1] + dz)) == side and (b[0] + dx, b[1] + dz) not in self.posts:
            b = (b[0] + dx, b[1] + dz)
        return list(range(a[0], b[0] + 1)) if dx else list(range(a[1], b[1] + 1))

    # -- roof as a height map
    def roof_levels(self):
        """(x, z) -> roof y: each rectangle's eave y plus its distance to its eaves (gable: to the two long sides; hip: to
        all four; shed: from the low side; flat: none), the union's maximum."""
        lv = {}
        self.gable_axis = {}
        base = self.s["roof"]
        for i, rc in enumerate(self.rects):
            rf = dict(base, **(self.s["footprint"][i].get("roof") or {}))
            shape = rf.get("shape", "gable")
            eave = self.y0 + rc["walls"]
            x0, z0, x1, z1 = rc["x"], rc["z"], rc["x"] + rc["w"] - 1, rc["z"] + rc["d"] - 1
            ridge = rf.get("ridge") or ("x" if rc["w"] >= rc["d"] else "z")
            for x, z in _rect_cells(rc):
                if shape == "flat":
                    h = 0
                elif shape == "hip":
                    h = min(x - x0, x1 - x, z - z0, z1 - z)
                elif shape == "shed":
                    hi = rf.get("high") or "n"
                    h = {"n": z1 - z, "s": z - z0, "w": x1 - x, "e": x - x0}[hi]
                else:
                    h = min(z - z0, z1 - z) if ridge == "x" else min(x - x0, x1 - x)
                y = eave + h
                if y > lv.get((x, z), -10 ** 9):
                    lv[(x, z)] = y
                    if shape == "gable":
                        self.gable_axis[(x, z)] = ridge
                    else:
                        self.gable_axis.pop((x, z), None)
        self.shapes = {i: dict(base, **(self.s["footprint"][i].get("roof") or {})).get("shape") for i in range(len(self.rects))}
        return lv

    def roof(self):
        lv = self.roof_levels()
        mat = self.s["roof"]["material"]
        flat_all = all(sh == "flat" for sh in self.shapes.values())
        fill = block(self.mats["fill"], "ud")
        # gable ends and walls up to under the roof (a wall cell lower than the roof over it)
        for x, z in self.ring:
            top = self.y0 + self.wall_h(x, z)
            for y in range(top, lv[(x, z)]):
                self.put(x, y, z, fill)
        pieces = {}
        for (x, z), y in lv.items():
            if flat_all:
                pieces[(x, y, z)] = block(self.mats.get("floor") or self.mats["walls"], "we")
                continue
            pieces[(x, y, z)] = roofpiece(lambda a, b: lv.get((a, b)), x, z, mat)
        # the half pieces over the gable ends (the vanilla village's half-block overhang)
        if self.s["roof"].get("overhang", True):
            for (x, z), axis in self.gable_axis.items():
                y = lv[(x, z)]
                code = pieces[(x, y, z)]
                ends = ("w", "e") if axis == "x" else ("n", "s")
                for g in ends:
                    dx, dz = DIRS[g]
                    if self.inside(x + dx, z + dz) or lv.get((x + dx, z + dz)) is not None:
                        continue
                    pieces[(x + dx, y, z + dz)] = overhang_piece(code, g, mat)
        self.place_roof(pieces)
        return max(y for (_, y, _) in pieces)

    def place_roof(self, pieces):
        """Bottom up; a piece with nothing face to face to be set against gets a support under it (a resident sets a
        block against a face: 18.10 e238, the hip roof's inner rings «nothing to set against»)."""
        solid = set(self.cells)
        sup = block(self.mats["support"], "ud")
        for (x, y, z) in sorted(pieces, key=lambda c: (c[1], c)):
            near = [(x + 1, y, z), (x - 1, y, z), (x, y, z + 1), (x, y, z - 1), (x, y - 1, z), (x, y + 1, z)]
            if not any(n in solid for n in near) and (x, y - 1, z) not in solid:
                self.put(x, y - 1, z, sup)
                solid.add((x, y - 1, z))
            self.put(x, y, z, pieces[(x, y, z)])
            solid.add((x, y, z))

    def door_code(self):
        d = str(self.s["style"].get("door") or "crude")
        if d == "crude":
            return "door-crude"
        k, _, m = d.partition(":")
        return "door-solid-%s" % (m or "pine") if k == "solid" else d


def roofpiece(level, x, z, mat):
    """The roof piece of a cell from the roof levels round it — the developers' rule, read off their schematics
    (24.11.2026, all of assets/survival/worldgen/schematics): slantedroofing-<s> rises toward s; cornerinner-<s>: two
    sides rise, s is the first of the pair clockwise (n,e→north; e,s→east; s,w→south; w,n→west); cornerouter-<s>: only
    the diagonal between the pair rises; ridge-ns / -we: falls to both sides across it; tip: falls all round."""
    y = level(x, z)

    def rel(dx, dz):
        o = level(x + dx, z + dz)
        return None if o is None else (o > y) - (o < y)
    up = [k for k in CW if rel(*DIRS[k]) == 1]
    if len(up) == 1:
        return "slantedroofing-%s-%s-free" % (mat, NAMES[up[0]])
    if len(up) == 2:
        a, b = up
        pair = (a, b) if (CW.index(b) - CW.index(a)) % 4 == 1 else (b, a)
        if (CW.index(pair[1]) - CW.index(pair[0])) % 4 == 1:
            return "slantedroofingcornerinner-%s-%s-free" % (mat, NAMES[pair[0]])
        return "slantedroofing-%s-%s-free" % (mat, NAMES[a])      # (rises on two opposite sides: a trough; rare)
    if len(up) > 2:
        return "slantedroofingcornerinner-%s-%s-free" % (mat, NAMES[up[0]])
    for pair, (dx, dz) in DIAG.items():
        if rel(dx, dz) == 1:
            return "slantedroofingcornerouter-%s-%s-free" % (mat, NAMES[pair[0]])
    down = [k for k in CW if rel(*DIRS[k]) == -1]
    same = [k for k in CW if rel(*DIRS[k]) == 0]
    if set(down) >= {"e", "w"} and not set(down) >= {"n", "s"}:
        return "slantedroofingridge-%s-ns-free" % mat
    if set(down) >= {"n", "s"} and not set(down) >= {"e", "w"}:
        return "slantedroofingridge-%s-we-free" % mat
    if len(down) >= 3:
        return "slantedroofingtip-%s-free" % mat
    if len(down) == 1:
        # one side falls, the opposite is level or open: the top row of an even span or of a lean-to — it rises the
        # other way (the vanilla even gable: two slopes back to back)
        k = CW[(CW.index(down[0]) + 2) % 4]
        return "slantedroofing-%s-%s-free" % (mat, NAMES[k])
    if len(same) == 4 or not down:
        return "slantedroofingridge-%s-%s-free" % (mat, "we")
    return "slantedroofingtip-%s-free" % mat


def overhang_piece(code, g, mat):
    """The half piece beyond a gable end g of a roof piece: halfleft when g is clockwise of the side it rises to,
    halfright when counter-clockwise; a ridge ends in ridgeend-<the side counter-clockwise of g> (the vanilla village;
    architect.gable_roof)."""
    p = code.split("-")
    if p[0] == "slantedroofingridge":
        return "slantedroofingridgeend-%s-%s-free" % (mat, NAMES[CW[(CW.index(g) - 1) % 4]])
    if p[0] == "slantedroofing":
        h = next(k for k, v in NAMES.items() if v == p[2])
        left = CW[(CW.index(h) + 1) % 4] == g
        return "slantedroofinghalf%s-%s-%s-free" % ("left" if left else "right", mat, p[2])
    return code


# ------------------------------------------------------------------------------------------------- build

def build(spec, origin, ground, village=None, name="housegen"):
    """(plan, resolved spec, notes, the land as it will be: ground(x, z) after the levelling) — the architect's plan
    format."""
    s = resolve(spec, village)
    H = House(s, origin, ground)
    H.site()
    H.walls()
    gaps = H.door()
    xs = [x for x, _ in H.foot]
    zs = [z for _, z in H.foot]
    side = H.side_of[H.door_at]
    pre = {"box": [min(xs) - 1, H.y0, min(zs) - 1, max(xs) + 1, H.y0, max(zs) + 1],
           "door": {"at": [H.door_at[0], H.y0, H.door_at[1]], "side": NAMES[side]}}
    prep = H.prepare(pre)
    H.foundation()
    holes = H.windows()
    H.lay_walls(gaps, holes)
    top = H.roof()
    # (the floor inside stays clear: the door's way in, the headroom; furniture — a later stage)
    dx, dz = H.door_at
    ox, oz = DIRS[side]
    masses = [{"id": "r%d" % i, "kind": "house", "box": [rc["x"], rc["z"], rc["x"] + rc["w"] - 1, rc["z"] + rc["d"] - 1]}
              for i, rc in enumerate(H.rects)]
    # The floor where two rectangles meet is inside the house but on the edge of both boxes: links for the check's walk.
    ring = set(H.ring)
    links = [{"at": [x, H.y0, z]} for (x, z) in sorted(H.foot) if (x, z) not in ring and not any(
        m["box"][0] < x < m["box"][2] and m["box"][1] < z < m["box"][3] for m in masses)]
    idx = {k: i for i, k in enumerate(H.order)}
    cells = [[x, y, z, H.cells[(x, y, z)]] for (x, y, z) in sorted(H.order, key=lambda k: (k[1], idx[k]))]
    plan = {"name": name, "kind": "house", "origin": [min(xs), H.y0, min(zs)],
            "size": [max(xs) - min(xs) + 1, max(zs) - min(zs) + 1], "masses": masses, "cells": cells,
            "door": {"at": [dx, H.y0, dz], "code": H.door_code(), "stand": [dx + ox * 2, H.y0, dz + oz * 2],
                     "side": NAMES[side]},
            "links": links, "dig": H.dig, "top": top, "spec": s, "generator": "housegen", "box": pre["box"]}
    if prep:
        plan["prepare"] = prep
    return plan, s, H.notes, H.ground


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spec", help="spec JSON file or inline JSON")
    ap.add_argument("--at", default="0,100,0", help="origin x,y,z (y: the ground on a flat test)")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    spec = json.load(open(a.spec, encoding="utf-8")) if os.path.exists(a.spec) else json.loads(a.spec)
    x, y, z = (int(v) for v in a.at.split(","))
    plan, s, notes, _ = build(spec, (x, z), lambda gx, gz: y - 1)
    if a.out:
        json.dump(plan, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    print(json.dumps({"cells": len(plan["cells"]), "top": plan["top"], "door": plan["door"], "notes": notes},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
