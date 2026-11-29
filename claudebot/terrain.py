"""Terrain snapshots of the mod (src/Terrain.cs) for the master plan (genplan.py) and the panel's 3D view (14.10).

The mod writes claudebots/terrain/c_<cx>_<cz>.json per chunk column: a palette of block codes and runs of palette indices
(y, then z, then x over 32×32×h from y0), the fluid layer the same way, the rain height map. Asking is a file too
(claudebots/terrain/ask.json). Here: reading a column into numpy arrays, the ground of a column the way the mod's
Classify sees it, the generator's structures (ruins) and what of a column a 3D view has to draw.
"""
import jsonio
import os
import time

import numpy as np

CS = 32


def folder(data):
    return os.path.join(data, "claudebots", "terrain")


def ask(data, cols, down=16, up=24, ymin=None, ymax=None, force=False):
    """Ask the mod for chunk columns [(cx, cz) or (cx, cz, ymin), …] — ymin: that column down to it (a tunnel under it);
    merged with a request the mod has not taken yet."""
    os.makedirs(folder(data), exist_ok=True)
    path = os.path.join(folder(data), "ask.json")
    old = jsonio.read(path, {}, kind=dict)
    have = {}
    for c in list(old.get("cols") or []) + [list(c) for c in cols]:
        key = (int(c[0]), int(c[1]))
        low = int(c[2]) if len(c) > 2 and c[2] is not None else None
        lows = [v for v in (have.get(key), low) if v is not None]
        have[key] = min(lows) if lows else None          # the deepest asked; None — as deep as «down» says
    req = dict(cols=sorted([[k[0], k[1]] + ([v] if v is not None else []) for k, v in have.items()]),
               down=max(down, old.get("down", 0)), up=max(up, old.get("up", 0)), force=bool(force or old.get("force")))
    lows = [v for v in (ymin, old.get("ymin")) if v is not None]
    highs = [v for v in (ymax, old.get("ymax")) if v is not None]
    if lows:
        req["ymin"] = min(lows)
    if highs:
        req["ymax"] = max(highs)
    jsonio.write(path, req)
    return len(req["cols"])


def state(data):
    return jsonio.read(os.path.join(folder(data), "state.json"), {})


def columns(data):
    """{(cx, cz): mtime} of the snapshots on disk."""
    out = {}
    try:
        names = os.listdir(folder(data))
    except OSError:
        return out
    for n in names:
        if n.startswith("c_") and n.endswith(".json"):
            try:
                cx, cz = (int(v) for v in n[2:-5].split("_"))
                out[(cx, cz)] = os.path.getmtime(os.path.join(folder(data), n))
            except (ValueError, OSError):
                continue
    return out


def _runs(runs, total):
    a = np.asarray(runs, dtype=np.int64)
    if a.size == 0:
        return np.zeros(total, dtype=np.uint16)
    out = np.repeat(a[0::2].astype(np.uint16), a[1::2])
    if out.size != total:
        raise ValueError("terrain runs cover %d cells, not %d" % (out.size, total))
    return out


class Column:
    """One chunk column: blocks[y - y0, z, x] and fluid[...] as palette indices (local x, z 0..31)."""

    def __init__(self, raw):
        self.cx, self.cz = int(raw["cx"]), int(raw["cz"])
        self.y0, self.h = int(raw["y0"]), int(raw["h"])
        self.ts = raw.get("ts") or 0
        self.palette = list(raw["palette"])
        self.fpalette = list(raw.get("fluidPalette") or ["air"])
        total = self.h * CS * CS
        self.blocks = _runs(raw["runs"], total).reshape(self.h, CS, CS)
        self.fluid = _runs(raw.get("fluidRuns") or [0, total], total).reshape(self.h, CS, CS)
        rain = raw.get("rain") or []
        self.rain = np.asarray(rain, dtype=np.int32).reshape(CS, CS) if len(rain) == CS * CS else None

    @property
    def x0(self):
        return self.cx * CS

    @property
    def z0(self):
        return self.cz * CS

    def code(self, x, y, z):
        """Block code at absolute x, y, z; None outside this snapshot."""
        lx, lz, ly = x - self.x0, z - self.z0, y - self.y0
        if not (0 <= lx < CS and 0 <= lz < CS and 0 <= ly < self.h):
            return None
        return self.palette[int(self.blocks[ly, lz, lx])]

    def fluid_code(self, x, y, z):
        lx, lz, ly = x - self.x0, z - self.z0, y - self.y0
        if not (0 <= lx < CS and 0 <= lz < CS and 0 <= ly < self.h):
            return None
        return self.fpalette[int(self.fluid[ly, lz, lx])]


_CACHE = {}


def load(data, cx, cz):
    """The snapshot of a column (cached by its file time), or None."""
    path = os.path.join(folder(data), "c_%d_%d.json" % (cx, cz))
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None
    key = (data, cx, cz)
    hit = _CACHE.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    raw = jsonio.read(path)
    if raw is None:
        return None
    try:
        col = Column(raw)
    except (ValueError, KeyError):
        return None
    if len(_CACHE) > 400:
        _CACHE.clear()
    _CACHE[key] = (mt, col)
    return col


class World:
    """Columns on demand by absolute block position."""

    def __init__(self, data):
        self.data = data

    def column(self, x, z):
        return load(self.data, x // CS, z // CS)

    def code(self, x, y, z):
        c = self.column(x, z)
        return c.code(x, y, z) if c else None

    def fluid(self, x, y, z):
        c = self.column(x, z)
        return c.fluid_code(x, y, z) if c else None

    def ground(self, x, z):
        """(y, kind, code) of the ground under x, z as the mod's Classify sees it, or None when not scanned."""
        c = self.column(x, z)
        return ground(c, x, z) if c else None


# ---- what a block is, by its code (the mod's Classify in World.cs) ----

PLANT = ("tallgrass", "flower-", "fern-", "tallplant-", "crop-", "sapling-", "mushroom-", "fruitingbush", "berrybush",
         "smallberrybush", "bigberrybush", "lichen", "snowlayer-", "wildvine", "creepingvine", "cattail", "reeds",
         "leafybranch", "deadcrop", "flowerpot")
LOOSE = ("loosestones", "looseflints", "looseboulders", "loosestick", "looseores", "torch-basic-burnedout")   # (Classify skips a spent torch too)
LEAVES = ("leaves", "leavesbranchy", "leavesnarrow")
TREE = ("log-grown", "logsection-grown", "log-resin")
# A fruit tree of an orchard (1.22 fruittree-stem/branch/foliage): no ground to walk on, its own ground under it (27.10
# Железный Брод: Будимир's goal 512121 513823 in the garden read as y 121, the foliage on top — «a ledge 5 above me»).
FRUIT = ("fruittree-",)
SOIL = ("soil-", "forestfloor-", "peat-", "packeddirt", "farmland-")
NATURAL = ("rock-", "ore-", "crackedrock-", "gravel-", "sand-", "soil-", "forestfloor-", "peat-", "clay-", "muddygravel",
           "suevite", "obsidian", "halite", "glacierice", "snowblock", "lakeice")


def kind_of(code):
    """One letter like the mod's Classify: s soil, g grass, , gravel, : sand, # rock, _ ice, ' snow, f farmland, B built."""
    if code.startswith("farmland-"):
        return "f"
    if code.startswith(SOIL) or code == "packeddirt":
        return "s"
    if code.startswith("gravel-") or code.startswith("muddygravel"):
        return ","
    if code.startswith("sand-"):
        return ":"
    if code.startswith(("rock-", "ore-", "crackedrock-", "halite", "suevite", "obsidian", "stonepath")):
        return "#"
    if code.startswith(("lakeice", "glacierice", "ice")):
        return "_"
    if code.startswith("snowblock"):
        return "'"
    if code.startswith("firepit"):
        return "F"
    if code.startswith(("chest", "storagevessel", "crate", "trunk", "stationarybasket", "barrel")):
        return "C"
    if code.startswith(("cobblestone", "stonebricks", "microblock", "chiseledblock")):
        return "#"
    return "B"


def natural(code):
    return code.startswith(NATURAL)


def ground(col, x, z):
    """Ground of one column, skipping air, leaves, trunks, plants and loose stones (World.cs Classify)."""
    lx, lz = x - col.x0, z - col.z0
    trunk = grass = False
    for ly in range(col.h - 1, -1, -1):
        f = col.fpalette[int(col.fluid[ly, lz, lx])]
        code = col.palette[int(col.blocks[ly, lz, lx])]
        if code == "air":
            if f != "air":
                return (col.y0 + ly, "L" if f.startswith("lava") else "~", f)
            continue
        if code.startswith(LEAVES):
            continue
        if code.startswith(TREE) or code.startswith(FRUIT):
            trunk = True
            continue
        if code.startswith(PLANT) or code.startswith(LOOSE):
            if code.startswith("tallgrass"):
                grass = True
            continue
        if trunk:
            return (col.y0 + ly, "T", code)
        k = kind_of(code)
        if k == "s" and grass:
            k = "g"
        return (col.y0 + ly, k, code)
    return None


# ---- the generator's structures (ruins) ----

def structures(data):
    """[(code, (x1, y1, z1, x2, y2, z2)), …] the mod saw in the map regions round the scanned columns."""
    raw = jsonio.read(os.path.join(folder(data), "structures.json"), kind=dict)
    if raw is None:
        return []
    out, seen = [], set()
    for arr in (raw.get("regions") or {}).values():
        for s in arr or []:
            box = tuple(s.get("box") or ())
            if len(box) != 6 or (s.get("code"), box) in seen:
                continue
            seen.add((s.get("code"), box))
            out.append((s.get("code") or "", box))
    return out


def in_ruin(ruins, x, y, z):
    for code, b in ruins:
        if "ruin" in code.lower() and b[0] <= x <= b[3] and b[1] <= y <= b[4] and b[2] <= z <= b[5]:
            return code
    return None


# ---- what a 3D view draws ----

DIRS = ((0, 1, 0), (0, -1, 0), (0, 0, -1), (0, 0, 1), (1, 0, 0), (-1, 0, 0))   # up, down, north, south, east, west


def visible(col, shape_of, around=None, overrides=None):
    """What of a column a 3D view draws: full cubes with their open faces (bit k of the mask — face DIRS[k]), other blocks
    (plants, stairs, doors…) whole, the top of water. shape_of(code) → "cube" | "leaves" | "model" | None (not drawn).
    around(dx, dz) → the neighbouring Column for the faces on the edges (None: the edge is open). overrides — the master
    plan's cells [(x, y, z, code)] put in first (the «after» view).
    """
    pal = list(col.palette)
    blocks = col.blocks
    if overrides:
        blocks = blocks.copy()
        index = {c: i for i, c in enumerate(pal)}
        for x, y, z, code in overrides:
            lx, lz, ly = x - col.x0, z - col.z0, y - col.y0
            if not (0 <= lx < CS and 0 <= lz < CS and 0 <= ly < col.h):
                continue
            if code not in index:
                index[code] = len(pal)
                pal.append(code)
            blocks[ly, lz, lx] = index[code]
    shapes = [shape_of(c) if c != "air" else None for c in pal]
    cube = np.array([s == "cube" for s in shapes] + [False])
    leaf = np.array([s == "leaves" for s in shapes] + [False])
    model = np.array([s == "model" for s in shapes] + [False])
    h = col.h
    # Opaque solid round the column: own blocks plus a one-block rim from the neighbours (absolute heights).
    solid = np.zeros((h + 2, CS + 2, CS + 2), dtype=bool)
    leafy = np.zeros_like(solid)
    solid[1:-1, 1:-1, 1:-1] = cube[blocks]
    leafy[1:-1, 1:-1, 1:-1] = leaf[blocks]
    solid[0, 1:-1, 1:-1] = True                        # under the scanned floor: ground, never drawn
    for (dx, dz), (sz, sx), (tz, tx) in (((0, -1), (0, slice(1, -1)), (CS - 1, slice(None))),
                                          ((0, 1), (CS + 1, slice(1, -1)), (0, slice(None))),
                                          ((-1, 0), (slice(1, -1), 0), (slice(None), CS - 1)),
                                          ((1, 0), (slice(1, -1), CS + 1), (slice(None), 0))):
        n = around(dx, dz) if around else None
        if n is None:
            continue
        ncube = np.array([shape_of(c) == "cube" if c != "air" else False for c in n.palette] + [False])
        for ly in range(h):
            ny = col.y0 + ly - n.y0
            if ny < 0:
                solid[ly + 1, sz, sx] = True           # below the neighbour's snapshot: deep ground
            elif ny < n.h:
                solid[ly + 1, sz, sx] = ncube[n.blocks[ny, tz, tx]]
    out_cubes, out_models = [], []
    core = solid[1:-1, 1:-1, 1:-1] | leafy[1:-1, 1:-1, 1:-1]
    mask = np.zeros((h, CS, CS), dtype=np.uint8)
    for k, (dx, dy, dz) in enumerate(DIRS):
        nb = solid[1 + dy:h + 1 + dy, 1 + dz:CS + 1 + dz, 1 + dx:CS + 1 + dx]
        nl = leafy[1 + dy:h + 1 + dy, 1 + dz:CS + 1 + dz, 1 + dx:CS + 1 + dx]
        is_leaf = leafy[1:-1, 1:-1, 1:-1]
        open_face = core & ~nb & ~(is_leaf & nl)
        mask |= (open_face.astype(np.uint8) << k)
    ys, zs, xs = np.nonzero(mask)
    for ly, lz, lx in zip(ys.tolist(), zs.tolist(), xs.tolist()):
        out_cubes += [lx, col.y0 + ly, lz, int(blocks[ly, lz, lx]), int(mask[ly, lz, lx])]
    ms = model[blocks]
    if ms.any():
        # A model block hidden on all six sides by full cubes is not drawn.
        enclosed = np.ones((h, CS, CS), dtype=bool)
        for dx, dy, dz in DIRS:
            enclosed &= solid[1 + dy:h + 1 + dy, 1 + dz:CS + 1 + dz, 1 + dx:CS + 1 + dx]
        ys, zs, xs = np.nonzero(ms & ~enclosed)
        for ly, lz, lx in zip(ys.tolist(), zs.tolist(), xs.tolist()):
            out_models += [lx, col.y0 + ly, lz, int(blocks[ly, lz, lx])]
    # Water: the top face where the cell above holds no fluid.
    water = []
    fl = col.fluid
    wet = np.array([c != "air" for c in col.fpalette])[fl]
    top = wet.copy()
    top[:-1] &= ~wet[1:]
    ys, zs, xs = np.nonzero(top)
    fpal = col.fpalette
    for ly, lz, lx in zip(ys.tolist(), zs.tolist(), xs.tolist()):
        code = fpal[int(fl[ly, lz, lx])]
        water += [lx, col.y0 + ly, lz, 1 if "lava" in code else 2 if "ice" in code else 0]
    return dict(cx=col.cx, cz=col.cz, y0=col.y0, h=col.h, ts=col.ts, codes=pal, cubes=out_cubes, models=out_models,
                water=water)


def heights(col):
    """The ground height of every x, z of a column (32×32, -1 where nothing): for placing the camera and plans."""
    out = np.full((CS, CS), -1, dtype=np.int32)
    for lz in range(CS):
        for lx in range(CS):
            g = ground(col, col.x0 + lx, col.z0 + lz)
            if g:
                out[lz, lx] = g[0]
    return out


def age(col):
    return time.time() - (col.ts or 0)
