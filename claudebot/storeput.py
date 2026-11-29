"""Новое хранилище из сумки — у склада деревни (у её огня, когда складов нет), как игрок: поставить блок и записать его
складом деревни (25.10–26.10 «Железный Брод», поломка №7 старосты: сумки и склады у всех полны, у Тихомира и Забавы в
сумках по обожжённому сосуду, а `place what=storagevessel-earthyorange-fired cells=…` — приказ админа, `cellarput` ставит
только в погреб).

Что ставится (первое, что есть в сумке): сундук (chest-, trunk-) → короб-хранилище (stationarybasket) → обожжённый сосуд
(storagevessel-*-fired). Сосуд деревня держит под еду, зерно и семена (в нём они дольше не портятся; игра 1.22 положит туда что угодно —
поле storageType сосуда она не читает, стенд 27.10): он разгружает короба от еды — так и пишется на доске.

    carried(ctx)            (код в сумке, вид) или None
    cells(ctx, anchor, y)   клетки вокруг склада (не занятые складами, не на огне, не на пути к погребу) — над настоящей
                            землёй столбца по снимку местности мода (terrain.py); трава, палки, мягкая земля в клетке
                            выкапываются (REPLACE: replace=true only=SOFT)
    deeds(ctx, rt)          дело распорядка: дойти к складу, поставить, записать складом (занятие «короб», диспетчер)
    HOLDS                   что пишется на доске
Умение агента — macros `хранилище` (то же самое одной командой, с итогом).
"""
import math
import re
import time

import jsonio

# (rx of the bag's code, the block set, kind on the board, what it takes)
KINDS = ((r"^(chest|trunk)-", None, "chest", "общий запас: еда и всё нужное"),
         (r"^stationarybasket", "stationarybasket-east", "basket", "общий запас: еда и всё нужное"),
         (r"^storagevessel-[a-z]+-fired$", None, "storagevessel", "еда: зерно, овощи, коренья, семена (сосуд — под еду)"),
         # (13.11 «Проба»: a crate of the bag set by the store too — it keeps one kind, so the last of the choices)
         (r"^crate$", "crate", "crate", "один вид вещей: ящик берёт то, что в него положили первым"))
CELLS = [(2, 0), (0, 2), (-2, 0), (0, -2), (2, 2), (-2, 2), (2, -2), (-2, -2), (3, 0), (0, 3), (-3, 0), (0, -3),
         # (a second ring: eight stores round the first left four of the twelve, 30.10 Железный Брод №12)
         (3, 2), (-3, 2), (3, -2), (-3, -2), (2, 3), (-2, 3), (2, -3), (-2, -3), (4, 0), (0, 4), (-4, 0), (0, -4)]
VESSEL_RX = r"^storagevessel-[a-z]+-fired$"


def carried(ctx, only=None):
    """(code in the bag, block to set, kind, holds) of the first store the bag has (a chest, a basket, a fired vessel);
    only: a regex of the code (the agent named it)."""
    for rx, block, kind, holds in KINDS:
        if not ctx.count(rx):
            continue
        code = ctx.best(rx)[0] if hasattr(ctx, "best") else None
        if only and not (code and re.search(only, code)):
            continue
        if kind == "chest":
            block = re.sub(r"-(north|east|south|west)$", "", code or "chest-east") + "-east"
        if not (code or block):
            continue
        return code or block, block or code, kind, holds
    return None


def anchor_of(ctx):
    """The village's first store, else its centre (the fire)."""
    stores = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("cellar")]     # (not down in the cellar)
    if stores:
        return list(stores[0]["pos"][:3])
    h = ((getattr(ctx, "v", None) or {}).get("hearth") or {}).get("pos")
    if isinstance(h, list) and len(h) >= 3:
        return list(h[:3])
    c = ctx.center()
    return [c[0], None, c[-1]] if c else None


# ---- doorways: no store in a door's cell or a cell beside it (16.11 «Проба» Зарево: Ульяна's agent set a vessel by a bare
# `build … cells=[[47818,111,61003]]` right in front of the storehouse's door 47819 111 61003, and the storehouse was shut —
# «путь у двери закрыт кувшинами»; every walk out of it «no path … walls or a drop») ----

DOOR_RX = re.compile(r"^(door-|[a-z]*gate-)")      # door-crude, door-solid-maple…, wattlegate-…, woodenfencegate-… (not trapdoors)
DOOR_R = 24                 # how far round the village's store doors are looked for
DOOR_TTL = 120              # s a look round is kept (the routine asks every few seconds; doors stand for days)
_DOORS = {}


def _door_at(col, x, y, z):
    code = col.code(x, y, z) if col is not None else None
    return bool(code) and bool(DOOR_RX.match(code))


def door_near(data, x, y, z):
    """[x, y, z] of a door or gate in the cell itself or one beside it (north, south, east, west; a level down too: a door
    set into a sill), by the mod's terrain snapshot; None when none or nothing known."""
    try:
        import terrain
        cols = {}
        for dx, dz in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            cx, cz = x + dx, z + dz
            key = (cx // terrain.CS, cz // terrain.CS)
            if key not in cols:
                cols[key] = terrain.load(data, key[0], key[1])
            for dy in (0, -1):
                if _door_at(cols[key], cx, y + dy, cz):
                    return [cx, y + dy, cz]
    except Exception:      # noqa: BLE001 — no snapshot: nothing known, nothing refused
        return None
    return None


def door_cells(ctx, around=None, r=DOOR_R):
    """{(x, z)} that are no place for a store: every door and gate round the village's store (or `around`), r across, three
    levels up and down from it, and the four cells beside each (inside and out: which way it opens is not in its code); the
    storehouse building's door by its plan too (its snapshot may be older than the door)."""
    a = around or anchor_of(ctx)
    if not a or not getattr(ctx, "data", None):
        return set()
    y0 = a[1] if a[1] is not None else (math.floor(ctx.pos()[1]) if ctx.pos() else None)
    key = (ctx.data, int(a[0]) // 4, int(a[-1]) // 4, y0, r)
    hit = _DOORS.get(key)
    if hit and time.time() - hit[0] < DOOR_TTL:
        return hit[1]
    out = set()
    try:
        import terrain
        x0, z0 = int(a[0]), int(a[-1])
        ys = range(int(y0) - 3, int(y0) + 4) if y0 is not None else ()
        for cx in range((x0 - r) // terrain.CS, (x0 + r) // terrain.CS + 1):
            for cz in range((z0 - r) // terrain.CS, (z0 + r) // terrain.CS + 1):
                col = terrain.load(ctx.data, cx, cz)
                if col is None:
                    continue
                for x in range(max(x0 - r, cx * terrain.CS), min(x0 + r, cx * terrain.CS + terrain.CS - 1) + 1):
                    for z in range(max(z0 - r, cz * terrain.CS), min(z0 + r, cz * terrain.CS + terrain.CS - 1) + 1):
                        for y in ys:
                            if _door_at(col, x, y, z):
                                out |= {(x, z), (x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)}
                                break
    except Exception:      # noqa: BLE001
        pass
    box = storehouse(ctx) if hasattr(ctx, "done") else None
    if box and box.get("door"):
        dx, dz = box["door"]
        out |= {(dx, dz), (dx + 1, dz), (dx - 1, dz), (dx, dz + 1), (dx, dz - 1)}
    _DOORS[key] = (time.time(), out)
    return out


STORE_BLOCK_RX = re.compile(r"^(storagevessel-|stationarybasket|chest-|trunk-|crate|barrel|labeledchest)")


def forbidden(order, data):
    """Words when the order (a build, or a seq with builds) sets a store's block in a doorway or the cell before a door —
    whoever orders it, the agent's bare `build` too; else None. A failure of the look never stops an order."""
    try:
        do = order.get("do")
        steps = [order] if do == "build" else [s for s in order.get("steps") or [] if isinstance(s, dict) and s.get("do") == "build"] \
            if do == "seq" else []
        for st in steps:
            if not STORE_BLOCK_RX.match(str(st.get("what") or "")):
                continue
            for c in st.get("cells") or []:
                if not isinstance(c, list) or len(c) < 3:
                    continue
                d = door_near(data, int(c[0]), int(c[1]), int(c[2]))
                if d:
                    return ("не ставлю %s у %d %d %d: там дверь (%d %d %d) — хранилище в дверях или перед дверью закроет "
                            "проход. Хранилище ставит `хранилище [сосуд|короб|сундук]`: само выберет клетку у склада и "
                            "запишет складом" % ((st.get("what"),) + tuple(int(v) for v in c[:3]) + tuple(d)))
    except Exception:      # noqa: BLE001
        return None
    return None


def _cellar_cells(ctx):
    """{(x, z)} that are not for a store: the way down to the cellar (27.10: a basket store at its doorway shut the
    village out of it), its seal and its room with the walls round it (a store's cell dug out of soft earth there would be
    a hole in the cellar's roof)."""
    try:
        import cellartree
        if getattr(ctx, "view", None) is None or not hasattr(ctx, "done"):
            return set()
        out = set(cellartree.approach(ctx))
        cel = cellartree._cel(ctx)
    except Exception:      # noqa: BLE001
        return set()
    out |= {(int(s[0]), int(s[2])) for s in cel.get("seal") or [] if isinstance(s, list) and len(s) >= 3}
    room = [c for c in cel.get("inside") or [] if isinstance(c, list) and len(c) >= 3]
    if room:
        xs, zs = [int(c[0]) for c in room], [int(c[2]) for c in room]
        out |= {(x, z) for x in range(min(xs) - 1, max(xs) + 2) for z in range(min(zs) - 1, max(zs) + 2)}
    return out


# What a store's cell may hold and be dug out of first, as a player would (replace=true only=…): grass, flowers, sticks
# and stones, a snow layer, soft earth the snapshot did not know of yet. Crops, berry bushes, logs, someone's block — never.
SOFT = ("soil-", "forestfloor-", "peat-", "tallgrass", "flower-", "fern-", "snowlayer", "loosestick", "loosestones",
        "looseflints", "lichen", "wildvine")
REPLACE = ["replace=true", "only=" + "|".join(SOFT)]
STALE = 900             # s: a snapshot of the land older than this is asked of the mod again (stores set, a cellar dug)
_ASKED = {}


def _fresh(ctx, cols):
    """The mod asked for a new snapshot of the chunk columns whose snapshot is missing or old (terrain.ask, its queue);
    the cells are taken from what there is now — the mod's answer to the build says the rest."""
    import os
    import terrain
    now, want = time.time(), []
    for cx, cz in cols:
        try:
            old = now - os.path.getmtime(os.path.join(terrain.folder(ctx.data), "c_%d_%d.json" % (cx, cz))) > STALE
        except OSError:
            old = True
        if old and now - _ASKED.get((ctx.data, cx, cz), 0) > 120:
            _ASKED[(ctx.data, cx, cz)] = now
            want.append((cx, cz))
    if want:
        try:
            terrain.ask(ctx.data, want)
        except (OSError, ValueError):
            pass


# Built blocks with a whole firm top: a vessel stands on them (what is not here — a bed, a laid pot or mould, a bucket or a
# planter, a roof, a fence, wattle — has no firm top: the mod says «nothing firm under»).
FIRM_BUILT = re.compile(r"^(rawclay|planks-|log-placed|logsection-placed|mudbrick|claybricks|[a-z]*stonebricks|polishedrock|"
                        r"bonysoil|sandwavy|cobblestone|stonepath|packeddirt|drystone|brick)")


def firm_top(kind, code):
    """Whether the top of a ground block (its kind letter and code by the terrain snapshot) holds up what falls without a firm
    top under it — a storage vessel (Placing.cs: CanAttachBlockAt UP). Ground, rock, sand, gravel, ice and the whole built blocks
    do; a bed, a pot or a mould laid on the ground, a bucket, a planter, a roof, a fence, wattle, farmland, a fire, a store do not.
    17.11 e191/e205 Василиса и Марфа: the vessel was sent over a bed, an ingot mould, a bucket — «nothing firm under» ×8."""
    if kind in ("s", "g", ",", ":", "#", "_", "'"):
        return True
    if kind in ("B", "T"):
        return bool(FIRM_BUILT.match(code or "")) or _natural(code)
    return False


def _natural(code):
    try:
        import terrain
        return terrain.natural(code or "")
    except Exception:      # noqa: BLE001
        return False


def _over_ground(ctx, x, z, firm=False):
    """The y of the cell over the ground of column x, z by the mod's terrain snapshot (the ground as the mod's Classify sees
    it: grass and sticks are no ground); False when that cell will not take a store (water, a fire, a store, a log or a
    bush in it; with firm — what falls without a firm top, a vessel — also ground with no firm top: a bed, a mould, a bucket);
    None with no snapshot of the column."""
    try:
        import terrain
        col = terrain.load(ctx.data, x // terrain.CS, z // terrain.CS)
        g = terrain.ground(col, x, z) if col is not None else None
    except Exception:      # noqa: BLE001
        return None
    if g is None:
        return None
    if g[1] in ("~", "L", "F", "C"):
        return False
    if firm and not firm_top(g[1], g[2]):
        return False
    there = col.code(x, g[0] + 1, z)
    if there is None or (there != "air" and not there.startswith(SOFT)):
        return False
    return g[0] + 1


# ---- the storehouse building: its inside is where the village's stores stand (15.11 «Проба» Зарево: the player — «построили
# склад, а хранят снаружи») ----

def storehouse(ctx):
    """The village's storehouse building by its plan: {"x0", "x1", "z0", "z1", "y", "door": [x, z] or None}; None when
    none is built (the board's done «storehouse» not built, no plan to be read)."""
    import os
    if not hasattr(ctx, "done") or not getattr(ctx, "data", None):
        return None
    rec = ctx.done("storehouse")
    if not isinstance(rec, dict) or not rec.get("plan"):
        # (a storehouse built as a project of the board — «project-storehouse-71993», Зарево — is the village's too)
        rec = next((v for k, v in sorted((getattr(ctx, "view", None) or {}).get("done", {}).items())
                    if str(k).startswith("project-") and isinstance(v, dict) and v.get("kind") == "storehouse" and v.get("plan")), None)
    if not isinstance(rec, dict) or not rec.get("plan") or rec.get("state", "built") != "built":
        return None
    try:
        plan = jsonio.read(os.path.join(ctx.data, "claudebots", str(rec.get("planBot") or ctx.id), "plans", rec["plan"] + ".json"))
        x0, y0, z0 = [int(v) for v in plan["origin"]]
        w, d = [int(v) for v in plan["size"]]
        from plandoor import plan_door
        door = (plan_door(plan) or {}).get("at")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"x0": x0, "x1": x0 + w - 1, "z0": z0, "z1": z0 + d - 1, "y": y0,
            "door": [int(door[0]), int(door[-1])] if door else None}


def in_storehouse(box, pos):
    """Whether pos [x, y, z] is inside the building's box (its floor level to three blocks up)."""
    if not box or not pos or len(pos) < 3:
        return False
    return box["x0"] <= int(pos[0]) <= box["x1"] and box["z0"] <= int(pos[2]) <= box["z1"] \
        and box["y"] <= int(pos[1]) <= box["y"] + 3


def _inside_ok(ctx, x, y, z, firm=False):
    """False when the terrain snapshot says the floor cell is not free (a block in it) or has no floor under it (with firm —
    no firm top to stand on: a vessel); True when it does not know."""
    try:
        import terrain
        col = terrain.load(ctx.data, x // terrain.CS, z // terrain.CS)
    except Exception:      # noqa: BLE001
        return True
    if col is None:
        return True
    here, under = col.code(x, y, z), col.code(x, y - 1, z)
    if here is not None and here != "air" and not here.startswith(SOFT):
        return False
    if under is not None and firm and under != "air" and not under.startswith(("water", "lava")):
        import terrain
        return firm_top(terrain.kind_of(under), under)
    return not (under is not None and (under == "air" or under.startswith(("water", "lava"))))


def inside_cells(ctx, firm=False):
    """[[x, y, z], …] free floor cells for stores inside the village's storehouse building: along its walls, far from the
    door first; the middle and the way in from the door left free (routine.storehouse_cells); not where a store of the
    board, a container or a pile of the census stands. [] with no building."""
    box = storehouse(ctx)
    if not box:
        return []
    # Along the walls (the middle stays free), the door's row and column by it free, far from the door first.
    base = []
    for x in range(box["x0"] + 1, box["x1"]):
        for z in range(box["z0"] + 1, box["z1"]):
            if not (x in (box["x0"] + 1, box["x1"] - 1) or z in (box["z0"] + 1, box["z1"] - 1)):
                continue
            door = box.get("door")
            if door and (x == door[0] or z == door[1]) and abs(x - door[0]) + abs(z - door[1]) <= 2:
                continue
            base.append([x, box["y"], z])
    if box.get("door"):
        base.sort(key=lambda c: -(abs(c[0] - box["door"][0]) + abs(c[2] - box["door"][1])))
    taken = set()
    for s in ctx.view.get("stores") or []:
        for p in ([s["pos"]] if s.get("pos") else []) + list(s.get("cells") or []):
            if isinstance(p, list) and len(p) >= 3:
                taken.add((int(p[0]), int(p[2])))
    try:
        import compost
        area = compost.census_area(ctx) if getattr(ctx, "data", None) else None
        taken |= {(int(s["pos"][0]), int(s["pos"][2])) for s in (area or {}).get("stores") or [] if s.get("pos")}
        # (and the census's other things standing there — furniture, a pit kiln — and the yards' laid or marked cells)
        taken |= {(int(o["pos"][0]), int(o["pos"][2])) for o in (area or {}).get("objects") or []
                  if isinstance(o, dict) and isinstance(o.get("pos"), list) and len(o["pos"]) >= 3}
        for key, rec in (getattr(ctx, "view", None) or {}).get("done", {}).items():
            if str(key).startswith("yard") and isinstance(rec, dict):
                for part in ("laid", "off"):
                    for k in (rec.get(part) or {}):
                        xyz = str(k).split(",")
                        if len(xyz) >= 3:
                            taken.add((int(xyz[0]), int(xyz[2])))
    except Exception:      # noqa: BLE001
        pass
    doors = door_cells(ctx, [box["x0"], box["y"], box["z0"]], max(box["x1"] - box["x0"], box["z1"] - box["z0"]) + 2)
    return [[int(c[0]), int(c[1]), int(c[2])] for c in base
            if (int(c[0]), int(c[2])) not in taken and (int(c[0]), int(c[2])) not in doors
            and _inside_ok(ctx, int(c[0]), int(c[1]), int(c[2]), firm)]


def inside_stand(ctx):
    """[x, y, z] where one stands inside to reach every wall cell: the floor in the middle on the door's row."""
    box = storehouse(ctx)
    if not box:
        return None
    mx, mz = (box["x0"] + box["x1"]) // 2, (box["z0"] + box["z1"]) // 2
    door = box.get("door")
    if door and door[0] in (box["x0"], box["x1"]):       # a door in a west or east wall: its row, the middle of the length
        return [mx, box["y"], door[1]]
    if door and door[1] in (box["z0"], box["z1"]):       # in a north or south wall: its column
        return [door[0], box["y"], mz]
    return [mx, box["y"], mz]


def sided(ctx, block, cell):
    """The block with its side for a cell along an inside wall; the block as it was elsewhere. A chest or trunk: the suffix is
    the wall it rests on (routine.trunk_spots, orientation_rules.json: north wall — «-north»); a basket: the architect's way
    (the plan's baskets: by the north wall «south», south wall «north», west wall «east», east wall «west»)."""
    box = storehouse(ctx)
    if not box or not block or not in_storehouse(box, cell) or not re.match(r"^(stationarybasket|chest|trunk)-", str(block)):
        return block
    x, z = int(cell[0]), int(cell[2])
    if re.match(r"^(chest|trunk)-", str(block)):
        side = "north" if z == box["z0"] + 1 else "south" if z == box["z1"] - 1 else "west" if x == box["x0"] + 1             else "east" if x == box["x1"] - 1 else None
    else:
        side = "south" if z == box["z0"] + 1 else "north" if z == box["z1"] - 1 else "east" if x == box["x0"] + 1             else "west" if x == box["x1"] - 1 else None
    return re.sub(r"-(north|east|south|west)$", "", block) + "-" + side if side else block


def cells(ctx, anchor, y, firm=False):
    """Cells round the anchor not taken by a store of the board, the hearth or the fire (1.5 from the centre), off the way
    to the cellar, each at the real ground of its column (the mod's terrain snapshot, terrain.py): level with the anchor
    first, two steps up or down at most. A column with no snapshot: at the floor y, a step down and a step up.
    30.10 Железный Брод №12: Забава took y from her feet — standing in the cellar's way at 114, on a basket at 117 — and
    tried 512123 114 513831 (soil), 115 (forest floor), 118 (air) by a forest floor at 115; each failure one cell, and the
    occupation «короб» gave up before the good one.
    firm (a vessel — it falls without a firm top under it): only the columns whose ground has one, not over a bed, a mould, a
    bucket (17.11 e191/e205)."""
    taken = {(int(s["pos"][0]), int(s["pos"][-1])) for s in ctx.view.get("stores") or [] if s.get("pos")}
    h = ((getattr(ctx, "v", None) or {}).get("hearth") or {}).get("pos")
    if isinstance(h, list) and len(h) >= 3:
        taken.add((int(h[0]), int(h[-1])))
    try:
        # And what the census saw standing or lying there (a basket the board has a step off, piles of firewood).
        import compost
        area = compost.census_area(ctx) if getattr(ctx, "data", None) and hasattr(ctx, "done") else None
        taken |= {(int(s["pos"][0]), int(s["pos"][-1])) for s in (area or {}).get("stores") or [] if s.get("pos")}
    except Exception:      # noqa: BLE001
        pass
    way = _cellar_cells(ctx) | door_cells(ctx, anchor)       # (and no door's cell or the cell before it, 16.11)
    if isinstance(h, list) and len(h) >= 3:
        # The ring round the village's fire stays free: one sits there, cooks, walks round it (23.11 «Проба» e275: stores
        # and woodpiles to the fire's sides left Лука a cell by it with the fire for its fourth wall — caught there 30 min)
        way |= {(int(h[0]) + dx, int(h[-1]) + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1)}
    c = ctx.center() or anchor
    out = [(int(anchor[0]) + dx, int(anchor[-1]) + dz) for dx, dz in CELLS]
    out = [xz for xz in out if xz not in way]
    out = [xz for xz in out if xz not in taken and math.dist(xz, [c[0], c[-1]]) >= 1.5] or out
    if getattr(ctx, "data", None):
        import terrain
        _fresh(ctx, sorted({(x // terrain.CS, z // terrain.CS) for x, z in out}))
    ref = anchor[1] if anchor[1] is not None else y           # (None: the body's place not known — any height)
    known, guessed = [], []
    for x, z in out:
        gy = _over_ground(ctx, x, z, firm) if getattr(ctx, "data", None) else None
        if gy is None:
            guessed += [[x, int(y or 0) + dy, z] for dy in (0, -1, 1)]
        elif gy is not False and (ref is None or abs(gy - int(ref)) <= 2) and not shuts_in(ctx, x, gy, z):
            known.append([x, gy, z])
    known.sort(key=lambda p: abs(p[1] - int(ref)) if ref is not None else 0)
    # The storehouse building standing: its inside first (15.11 Зарево), the ground by the store when it is full.
    inside = inside_cells(ctx, firm) if hasattr(ctx, "done") else []
    near = inside + [c for c in known + guessed if c not in inside]
    if near or not getattr(ctx, "data", None):
        return near
    # Every cell by the store taken: the nearest free level ground farther out, as a player walks off a few steps with the
    # chest (23.11 «Проба» e271: валундрагм's 28 stores round the first one, the storehouse full inside — Василиса made a
    # chest «for the store», «у склада нет свободной клетки на ровной земле», and it stayed in her bag). Only the columns
    # the snapshot knows (no guessing so far out), level with the store, off the ways, the doors, the fields and pens.
    return far_cells(ctx, anchor, ref, firm, taken | way)


FAR_R = 10                   # how far from the store a store's cell is looked for when none is free by it
FAR_RINGS = range(5, FAR_R + 1)


def far_cells(ctx, anchor, ref, firm=False, skip=frozenset()):
    """[[x, y, z]] free cells over the ground FAR_RINGS out from the anchor, the nearest first, at most a step off its
    height; not in a zone of the board (a garden, a field, a pen — zones.py) nor in a building's footprint."""
    import terrain
    ax, az = int(anchor[0]), int(anchor[-1])
    ring = [(ax + dx, az + dz) for dx in range(-FAR_R, FAR_R + 1) for dz in range(-FAR_R, FAR_R + 1)
            if max(abs(dx), abs(dz)) in FAR_RINGS and (dx or dz)]
    ring = [xz for xz in ring if xz not in skip]
    _fresh(ctx, sorted({(x // terrain.CS, z // terrain.CS) for x, z in ring}))
    rects = _footprints(ctx)
    out = []
    for x, z in ring:
        if any(a <= x <= c and b <= z <= d for a, b, c, d in rects):
            continue
        gy = _over_ground(ctx, x, z, firm)
        if gy is None or gy is False or (ref is not None and abs(gy - int(ref)) > 1) or shuts_in(ctx, x, gy, z):
            continue
        out.append([x, gy, z])
    out.sort(key=lambda p: (math.dist([p[0], p[2]], [ax, az]), abs(p[1] - int(ref)) if ref is not None else 0))
    return out


FIRE_RX = re.compile(r"^(firepit|fire|clayoven|forge|bloomery|charcoalpit)")


def _col_code(ctx, x, y, z):
    """The block code at x y z by the mod's terrain snapshot, None when the column is not known."""
    try:
        import terrain
        col = terrain.load(ctx.data, x // terrain.CS, z // terrain.CS)
        return col.code(x, y, z) if col is not None else None
    except Exception:      # noqa: BLE001
        return None


WALK_THROUGH = ("tallgrass", "flower-", "fern-", "snowlayer", "loosestick", "loosestones", "looseflints", "mushroom-")


def _passable(code):
    """A block the body walks through (air, grass, a snow layer) — not soil: SOFT is what a store's cell is dug out of."""
    return code is not None and (code == "air" or code.startswith(WALK_THROUGH)) and not FIRE_RX.match(code)


def _stand_open(ctx, x, y, z):
    """One can stand at x (y feet) z or step there a block up or down — by the snapshot; None when not known."""
    feet, head = _col_code(ctx, x, y, z), _col_code(ctx, x, y + 1, z)
    if feet is None or head is None:
        return None
    if _passable(feet) and _passable(head):
        return True
    up = _col_code(ctx, x, y + 2, z)
    # (a block up — not onto a store, a bed or a mould: the body is not walked over the tops of stores, «over the tops of
    # 1 store … a corner the body does not get past»)
    return bool(not _passable(feet) and not FIRE_RX.match(feet) and not STORE_BLOCK_RX.match(feet)
                and not re.match(r"^(bed-|toolmold|displaycase|groundstorage|microblock)", feet) and _passable(head) and _passable(up))


def shuts_in(ctx, x, y, z):
    """Whether a store set at x y z (y: its cell) leaves a free cell beside it with no way out but over the stores or
    through a fire — a pocket the body is caught in (23.11 «Проба» e275: Лука by the village's fire, a vessel west, a
    vessel north, soil east, the fire south — «caught on the way», 30 min); or stands right by a fire. Not known (no
    snapshot): False."""
    if not getattr(ctx, "data", None):
        return False
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            code = _col_code(ctx, x + dx, y, z + dz)
            if code and FIRE_RX.match(code):
                return True
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, nz = x + dx, z + dz
        if _stand_open(ctx, nx, y, nz) is not True:
            continue
        ways = [_stand_open(ctx, nx + ex, y, nz + ez) for ex, ez in ((1, 0), (-1, 0), (0, 1), (0, -1)) if (nx + ex, nz + ez) != (x, z)]
        if ways and not any(w is not False for w in ways):
            return True
    return False


def has_cell(ctx, firm=False):
    """Whether a store made now would have a cell to stand in (cells above), True when not known."""
    try:
        anchor = anchor_of(ctx)
        if not anchor:
            return False
        pos = ctx.pos()
        y = anchor[1] if anchor[1] is not None else (math.floor(pos[1]) if pos else None)
        return bool(cells(ctx, anchor, y, firm))
    except Exception:      # noqa: BLE001
        return True


def _footprints(ctx):
    """(x0, z0, x1, z1) of the known buildings and of the board's zones (gardens, fields, pens) — no store set there."""
    out = []
    try:
        import walking
        out += [tuple(b["rectangle"]) for b in walking.load_buildings(ctx.data) if b.get("rectangle")]
    except Exception:      # noqa: BLE001
        pass
    try:
        import zones
        for z in ((zones.registry(ctx.data) or {}).get("zones") or {}).values():
            for b in z.get("boxes") or []:
                if isinstance(b, (list, tuple)) and len(b) >= 6:
                    out.append((int(b[0]), int(b[2]), int(b[3]), int(b[5])))
    except Exception:      # noqa: BLE001
        pass
    return out


# What a build answers when the cell will not do but the next may (macros `хранилище` goes on to it).
NEXT_CELL = (r"is taken by|lies at|not mine to fill|already|cannot|in the way|no place|nothing to set|nothing firm|"
             r"someone stand|takes .* too|is to stay|got taken|would not keep")


def record(data, bot, name, cell, kind, holds, first):
    import village
    return village.add_store(data, bot, name, cell, holds if first else (
        holds if kind == "storagevessel" else "общий запас: ещё одно место"), kind=kind)


def deeds(ctx, rt, why=""):
    """The deed that sets the store the bag has by the village's store: a walk there first; the cell tried goes round
    on a failure (taken). Nothing when the bag has none or the village has no centre."""
    import routine as r
    got = carried(ctx)
    anchor = anchor_of(ctx)
    if not got or not anchor:
        return
    code, block, kind, holds = got
    pos = ctx.pos()
    first = not (ctx.view.get("stores") or [])
    y = anchor[1] if anchor[1] is not None and pos and math.dist([pos[0], pos[-1]], [anchor[0], anchor[-1]]) > 6 \
        else (math.floor(pos[1]) if pos else None)          # (here: the floor it stands on — a store's y may be a cellar's)
    # (a vessel only over a firm top; the columns the mod refused with «nothing firm under» are left for two hours)
    bad = {(b["pos"][0], b["pos"][-1]) for b in rt.flag("box-bad") or [] if b.get("until", 0) > time.time()}
    all_cells = [c for c in cells(ctx, anchor, y, kind == "storagevessel") if (c[0], c[-1]) not in bad]
    if not all_cells:
        return
    k = rt.flag("box-cell", 0) % len(all_cells)
    cell = all_cells[k]
    inside = in_storehouse(storehouse(ctx), cell)
    # (a cell farther out than the store's ring — far_cells: by the cell is where one stands, not by the store)
    if not pos or (math.dist([pos[0], pos[-1]], [anchor[0], anchor[-1]]) > 6 and math.dist([pos[0], pos[-1]], [cell[0], cell[-1]]) > 3) or (
            inside and not in_storehouse(storehouse(ctx), pos) and math.dist([pos[0], pos[-1]], [cell[0], cell[-1]]) > 5):
        # To the cell itself, not to the store's: the store's cell is a basket, «no path» to it (27.10 Забава).
        # Inside the storehouse: into it, through its door (a wall between would leave the cell out of reach).
        yield r.Deed("box-go", "к складу деревни с хранилищем (%s)" % code if not first else "к огню деревни с хранилищем",
                     ["goto", "x=%d" % cell[0], "z=%d" % cell[-1], "near=%s" % ("1.5" if inside else "2")], quiet=True)
        return

    def done(r2, c2, msg, cell=cell):
        record(c2.data, c2.id, c2.name(c2.id), cell, kind, holds, first)
    yield r.Deed("box-put", ("поставить ещё одно хранилище у склада (%s): %s" % (why, code)) if not first and why else
                 "поставить хранилище у %s: %s" % ("склада деревни" if not first else "огня деревни", code),
                 ["build", "what=" + sided(ctx, block, cell), "cells=[[%d,%d,%d]]" % tuple(cell)] + REPLACE, ok=r"placed 1 of 1", done=done,
                 fail=lambda r2, c2, msg: _failed(r2, msg))


def _failed(rt, msg):
    """A refused cell goes round: the next one next time; «nothing firm under X Y Z» — that column is left for two hours."""
    rt.set_flag("box-cell", rt.flag("box-cell", 0) + 1)
    m = re.search(r"nothing firm under (-?\d+) (-?\d+) (-?\d+)", msg or "")
    if m:
        keep = [b for b in rt.flag("box-bad") or [] if b.get("until", 0) > time.time()]
        rt.set_flag("box-bad", keep + [{"pos": [int(v) for v in m.groups()], "until": time.time() + 2 * 3600}])
