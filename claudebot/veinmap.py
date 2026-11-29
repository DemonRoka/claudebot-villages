"""A vein mapped whole once a shaft has reached it, and mined by that map (13.10: «сразу после нахождения
жилы естественным образом нужно проводить полное сканирование жилы и запоминать координаты всех блоков, типа XRay, но
только уже после того как жила найдена и до неё докопались. А сам поиск жилы — через поиск поверхностных залежей или
через геологический молоточек»).

The vein is found as before — bits of ore lying on the ground (the mod's finds), the miner's prospecting pick — and a
shaft is dug down to it (oredig). Only then is the deposit round the shaft's bottom looked at whole (a scan of 17×9×17:
the X-ray after the contact) and every block of the ore written to claudebots/veins.json, the shared map of the veins.
The mining goes by the map: the cheapest block a corridor two blocks high reaches from the shaft at one level, through
rock, never through what the pickaxe cannot take (quartz by a copper pickaxe: left standing, gone round) or under loose
gravel (it falls); the corridor and the ore dug in one order (routine's vein-dig), the chunks picked up after. Before
each order the place is scanned again, so what others dug or filled is seen as it is.
"""
import heapq
import os
import re
import time

import ctl
import jsonio

SPAN, DOWN, UP = 8, 4, 4        # the map's box round the shaft's bottom: ±8 across, 4 down, 4 up
BATCH = 24                      # cells an order (corridor and ore)
COPPER = re.compile(r"^(ore|crystalizedore)-[a-z]+-nativecopper")
DIG = re.compile(r"^(rock-|crackedrock-|soil-|forestfloor|rawclay|clay-|(ore|crystalizedore)-[a-z]+-nativecopper)")
LOOSE = re.compile(r"^(gravel-|sand-|muddygravel)")
OPEN = re.compile(r"^(air|me|tallgrass|fern|flower|snowlayer|loose|torch|ladder)")


def path(data):
    return os.path.join(data, "claudebots", "veins.json")


def load(data):
    return ctl.read_json(path(data)) or {}


def save(data, veins):
    jsonio.write(path(data), veins)


def box_of(shaft, vein_y):
    """The map's box [x1, y1, z1, x2, y2, z2] round a shaft's bottom (shaft: [x, z, …] of oredig)."""
    x, z = int(shaft[0]), int(shaft[1])
    return [x - SPAN, vein_y - DOWN, z - SPAN, x + SPAN, vein_y + UP, z + SPAN]


def scan_text(msg):
    """The scan's grid {(x, y, z): code}, air included, or None (cellar.parse_scan leaves air out)."""
    import cellar
    cells = cellar.parse_scan(msg or "")
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    ys = [int(v) for v in re.findall(r"^y=(-?\d+)$", msg or "", re.M)]
    if cells is None or not m or not ys:
        return None
    x1, x2, z1, z2 = (int(v) for v in m.groups())
    grid = {}
    for y in ys:
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                grid[(x, y, z)] = cells.get((x, y, z), "air")
    return grid


def xray(msg):
    """Every block of copper ore in a scan, and how many blocks of other ore (quartz…) stand among them."""
    grid = scan_text(msg)
    if grid is None:
        return None
    ore = sorted([x, y, z, c] for (x, y, z), c in grid.items() if COPPER.match(c))
    other = sum(1 for c in grid.values() if c.startswith("ore-") and not COPPER.match(c))
    return {"cells": ore, "other": other}


def _open(c):
    return c is not None and bool(OPEN.match(c))


def _diggable(c):
    return c is not None and bool(DIG.match(c)) and not LOOSE.match(c)


def plan(grid, targets, shaft, n=BATCH):
    """The next order's cells: corridors two high at one level from the shaft to the cheapest ore blocks, through what
    can be dug (rock, soil, the ore), round what cannot (other ore, gravel, water), on a floor that holds; the dug cells
    counted as open for the next block. [[x, y, z], …] in digging order (the head cell before the feet one), or []."""
    dug = set()

    def at(p):
        return "air" if p in dug else grid.get(p)

    def standable(x, L, z):
        f = at((x, L - 1, z))
        return f is not None and not _open(f) and f != "water"

    out = []
    left = [tuple(t[:3]) for t in targets if COPPER.match(str(grid.get(tuple(t[:3])) or ""))]
    sx, sz = int(shaft[0]), int(shaft[1])
    while left and len(out) < n:
        best = None
        for L in sorted({t[1] for t in left} | {t[1] - 1 for t in left}):
            # The shaft at this level: open cells within a block of its column, two high, on a floor.
            starts = [(x, z) for x in range(sx - 1, sx + 2) for z in range(sz - 1, sz + 2)
                      if _open(at((x, L, z))) and _open(at((x, L + 1, z))) and standable(x, L, z)]
            if not starts:
                continue
            goals = {(t[0], t[2]): t for t in left if t[1] in (L, L + 1)}
            if not goals:
                continue
            # Dijkstra over columns at this level: a step costs the blocks it opens.
            dist, prev, heap = {}, {}, []
            for s in starts:
                dist[s] = 0
                heapq.heappush(heap, (0, s))
            while heap:
                d, (x, z) = heapq.heappop(heap)
                if d > dist.get((x, z), 1e9):
                    continue
                if (x, z) in goals and (best is None or d < best[0]):
                    best = (d, L, (x, z), dict(prev))
                for nx, nz in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)):
                    feet, head = at((nx, L, nz)), at((nx, L + 1, nz))
                    if feet is None or head is None or not standable(nx, L, nz):
                        continue
                    if not ((_open(feet) or _diggable(feet)) and (_open(head) or _diggable(head))):
                        continue
                    if LOOSE.match(str(at((nx, L + 2, nz)) or "")) and not _open(head):
                        continue        # (a loose block over the head would fall into the corridor)
                    cost = d + (0 if _open(feet) else 1) + (0 if _open(head) else 1)
                    if cost < dist.get((nx, nz), 1e9):
                        dist[(nx, nz)] = cost
                        prev[(nx, nz)] = (x, z)
                        heapq.heappush(heap, (cost, (nx, nz)))
        if best is None:
            break
        _d, L, end, prev = best
        steps = [end]
        while steps[-1] in prev:
            steps.append(prev[steps[-1]])
        for x, z in reversed(steps):
            for y in (L + 1, L):
                if not _open(at((x, y, z))):
                    out.append([x, y, z])
                    dug.add((x, y, z))
        left = [t for t in left if t not in dug]
    return out[:max(n, 1)] if out else []


def _no_rest(ctx):
    """Rest is off — for everyone (mind.NEEDS_OFF, 12.11) or for this character by the admin: the night is for work too."""
    try:
        import mind
        if mind.need_off(None, "rest"):
            return True
        import routine
        character = routine.mind_of(ctx)
        return bool(character is not None and mind.need_off(character.st, "rest"))
    except Exception:      # noqa: BLE001 — (a bare context of a test)
        return False


def exit_deed(ctx, rt):
    """Up the ladder of a mapped mine before walking anywhere else (13.10 find 5: down the shaft the path finder finds
    a way, up it none — the ladder is taken only by «climb up»): when the bot stands in the mine below the ladder's top
    and its work there is over (no cells left to dig), its bag nearly full, it is hungry or night comes."""
    import routine as r
    try:
        pos = ctx.pos() if hasattr(ctx, "pos") else None
        veins = load(ctx.data) if pos and getattr(ctx, "data", None) else {}
    except Exception:      # noqa: BLE001 — (a bare context of a test)
        return None
    for fid, v in veins.items():
        lad = (v.get("exit") or {}).get("ladder")
        b = v.get("box")
        if not lad or not b or len(lad) != 4:
            continue
        x, y1, y2, z = lad
        if not (b[0] - 1 <= pos[0] <= b[3] + 1 and b[2] - 1 <= pos[2] <= b[5] + 1 and pos[1] < y2):
            continue
        work = (rt.flag("vein") or {}).get("cells") if rt is not None else None
        h = ctx.hour() if hasattr(ctx, "hour") else None
        late = h is not None and (h >= 20 or h < 6) and not _no_rest(ctx)     # (rest off: no climb-out for the night)
        if work and ctx.used() < 14 and (ctx.body().get("sat") or 1500) >= 500 and not late:
            return None                     # still at work down there
        return r.Deed("vein-climb-out-%s" % fid, "подняться из шахты по лестнице (находка %s)" % fid, ["climb", "up"],
                      night=True, quiet=True, fail=lambda r2, c2, msg, fid=fid: shut_exit(c2.data, fid, msg))
    return None


def shut_exit(data, fid, msg):
    """The ladder out did not take the bot up (13.10 17:00 find 5: the gravel round the shaft's mouth slid onto the
    ladder's top, «no path to …» at its foot, Добрыня shut in again): the shaft is a trap again — nobody is sent down
    till its mouth is made safe (a collar of rock or soil round it) and the exit set anew."""
    vs = load(data)
    v = vs.get(str(fid))
    if not v or not v.get("exit"):
        return
    v.setdefault("exits", []).append(dict(v.pop("exit"), shut=round(time.time()), why=(msg or "")[:160]))
    v["trap"] = round(time.time())
    v["trapNote"] = "подъём по лестнице не вышел: %s. Устье шахты в гравии — нужен крепкий край вокруг устья." % (msg or "")[:120]
    save(data, vs)


def trapped(data, fid):
    """Whether the shaft of this find has no way up (veins.json «trap», no «exit» since): no one is sent down it."""
    v = load(data).get(str(fid)) or {}
    return bool(v.get("trap") and not v.get("exit"))


def find_with_shaft(ctx, rt, veins):
    """The nearest find of copper whose shaft reached the vein (veinY, shaft) and whose map is not worked out."""
    import math
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    c = ctx.center() or [0, 0]
    best = None
    for f in (finds.get("finds") if isinstance(finds, dict) else finds) or []:
        if "copper" not in str(f.get("ore")) or not f.get("shaft") or f.get("veinY") is None:
            continue
        v = veins.get(str(f["id"])) or {}
        if v.get("done") or (v.get("trap") and not v.get("exit")):
            continue        # (trap: the way up the shaft is gone — 13.10 find 5's stairs in gravel; a ladder or new steps first)
        d = math.dist([f["shaft"][0], f["shaft"][1]], c)
        if best is None or d < best[0]:
            best = (d, f)
    return best[1] if best else None


def deed(ctx, rt):
    """The next deed of the mapped mining: the X-ray of a reached vein (once), else a look and the next corridor (the
    routine's vein flag, dug by its vein-dig). None when there is no reached vein left to work."""
    import routine as r
    veins = load(ctx.data)
    f = find_with_shaft(ctx, rt, veins)
    if f is None:
        return None
    fid = str(f["id"])
    box = box_of(f["shaft"], int(f["veinY"]))
    arg = "box=%d,%d,%d,%d,%d,%d" % tuple(box)
    if fid not in veins:
        def mapped(r2, c2, msg, fid=fid, box=box):
            x = xray(msg)
            if x is None:
                return
            vs = load(c2.data)
            vs[fid] = {"ore": "nativecopper", "cells": x["cells"], "other": x["other"], "box": box,
                       "shaft": f["shaft"][:2], "veinY": f["veinY"], "at": round(time.time()), "by": c2.name(c2.id)}
            save(c2.data, vs)
            r.village.diary_add(c2.data, c2.id, "осмотрел медную жилу у находки %s целиком: %d блоков руды%s" % (
                fid, len(x["cells"]), (", вокруг %d блоков другой руды (кварц — не по моей кирке)" % x["other"]) if x["other"] else ""))
        return r.Deed("vein-xray-" + fid, "осмотреть медную жилу у находки %s целиком (до неё докопались)" % fid,
                      ["scan", arg], night=True, quiet=True, done=mapped)

    def looked(r2, c2, msg, fid=fid):
        grid = scan_text(msg)
        if grid is None:
            return
        vs = load(c2.data)
        v = vs.get(fid) or {}
        left = [t for t in v.get("cells") or [] if COPPER.match(str(grid.get(tuple(t[:3])) or ""))]
        cells = plan(grid, left, v.get("shaft") or f["shaft"])
        v["left"] = len(left)
        v["looked"] = round(time.time())
        if not cells:
            v["done"] = round(time.time())      # nothing more the pickaxe reaches from the shaft
            r.village.diary_add(c2.data, c2.id, "медная жила у находки %s выбрана: %s" % (
                fid, "руды не осталось" if not left else "ещё %d блоков, но до них не добраться медной киркой" % len(left)))
        else:
            r2.set_flag("vein", {"cells": cells, "find": int(fid), "plan": r.VEIN_PLAN, "xray": True})
        vs[fid] = v
        save(c2.data, vs)
    return r.Deed("vein-look-" + fid, "осмотреть забой медной жилы у находки %s" % fid, ["scan", arg], night=True,
                  quiet=True, done=looked)


def line(data):
    """The veins in a few words (the agents' turn, the panel): «жила у находки 5: 28 блоков, осталось 12»."""
    out = []
    for fid, v in sorted(load(data).items(), key=lambda kv: kv[0]):
        n = len(v.get("cells") or [])
        out.append("жила у находки %s: %d блоков руды%s%s" % (fid, n, ", осталось %d" % v["left"] if "left" in v else "",
                                                           ", выбрана" if v.get("done") else ""))
    return "; ".join(out)
