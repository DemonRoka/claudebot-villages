"""Places up on a ridge the walk does not climb (18.10, Смоляной Бор: a gravel-peridotite ridge at y 127–134 round the
centre at y 115). Clay scouting points (e206, e217), pines (e252), the hops of a travel (e226) and the scouting rings
were picked up there by x and z alone — «no path to … 128 …» again and again, and residents who got up there could not
get down (Олеся 504839 128, Богумила 504851 134). The ground comes from the mod's terrain snapshots (terrain.py, the
mod's Classify): a column with no snapshot is not judged, nothing is guessed.
"""
import math

import terrain

RISE = 8            # this much above the place's own ground: up on the ridge
DETOUR = (8, 16, 24, 32)


def ground(data, x, z):
    """The ground height of the column (x, z) by the snapshot, or None."""
    try:
        col = terrain.load(data, int(math.floor(x)) // terrain.CS, int(math.floor(z)) // terrain.CS)
        g = terrain.ground(col, int(math.floor(x)), int(math.floor(z))) if col else None
    except Exception:      # noqa: BLE001 — a snapshot that does not read: not judged
        return None
    return g[0] if g else None


def high(data, x, z, ref_y, y=None, rise=RISE):
    """True when (x, z) stands more than `rise` above ref_y (its height y when known, else the snapshot's ground)."""
    if ref_y is None:
        return False
    if y is None:
        y = ground(data, x, z)
    return y is not None and y > ref_y + rise


def ref_of(data, center, home=None):
    """The place's own ground: its centre's column by the snapshot, else a home's height."""
    if center:
        g = ground(data, center[0], center[-1])
        if g is not None:
            return g
    return home[1] if home and len(home) == 3 else None


HOP_RISE = 4        # a hop between two low places this much above both: on the ridge's flank already
UP, DOWN = 1, 3     # a step of the low way: one block up (a player's jump, the walk's own), three down
MARGIN = 48         # the low way is looked for this far round the straight line's box
MAX_CELLS = 150000
HOP = 16            # its points this far apart at most (and at every turn)

_cols = {}


def _column(data, cx, cz):
    """{(x, z): ground y, or None for water/lava/unknown} of one snapshot column (cached by its time)."""
    col = terrain.load(data, cx, cz)
    if col is None:
        return None
    key = (data, cx, cz)
    hit = _cols.get(key)
    if hit and hit[0] == col.ts:
        return hit[1]
    # As terrain.ground for all 32×32 at once: the first cell from the top that is ground (not air, leaves, trunk, plant,
    # loose stone) or water/lava over air; water — None.
    import numpy as np
    skip = terrain.LEAVES + terrain.TREE + terrain.FRUIT + terrain.PLANT + terrain.LOOSE
    ground_pal = np.array([c != "air" and not c.startswith(skip) for c in col.palette] + [False])
    air_pal = np.array([c == "air" for c in col.palette] + [False])
    wet_pal = np.array([f != "air" for f in col.fpalette] + [False])
    blocks, fluid = np.asarray(col.blocks, dtype=np.int64), np.asarray(col.fluid, dtype=np.int64)
    wet = air_pal[blocks] & wet_pal[fluid]
    stop = (ground_pal[blocks] | wet)[::-1]
    found, top = stop.any(axis=0), stop.argmax(axis=0)
    ly = col.h - 1 - top
    zz, xx = np.indices(top.shape)
    is_wet = wet[ly, zz, xx]
    out = {}
    for lz in range(terrain.CS):
        for lx in range(terrain.CS):
            ok = found[lz, lx] and not is_wet[lz, lx]
            out[(col.x0 + lx, col.z0 + lz)] = int(col.y0 + ly[lz, lx]) if ok else None
    if len(_cols) > 300:
        _cols.clear()
    _cols[key] = (col.ts, out)
    return out


def _y(data, x, z):
    c = _column(data, x // terrain.CS, z // terrain.CS)
    return None if c is None else c.get((x, z))


def wet(data, x, z):
    """True: the top of the column (x, z) by the snapshot is water (or lava); False: ground; None: no snapshot."""
    try:
        col = terrain.load(data, int(math.floor(x)) // terrain.CS, int(math.floor(z)) // terrain.CS)
        g = terrain.ground(col, int(math.floor(x)), int(math.floor(z))) if col else None
    except Exception:      # noqa: BLE001 — a snapshot that does not read: not judged
        return None
    return None if g is None else g[1] in ("~", "L")


SWIM_RUN = 4        # this much water in a row on a walk's line: a swim, not a stream waded across


def swim_on(data, points):
    """The first [x, z] of a stretch of water SWIM_RUN or more long on the straight lines through points ([x, z] each),
    a block apart, by the snapshot; None when there is none (or no snapshot of it). 27.10 Железный Брод: Будимир's
    walks between the garden and the maples in the west went in hops over the big lake — swum each time, 21 m and more."""
    for a, b in zip(points, points[1:]):
        n = max(1, int(math.ceil(max(abs(b[0] - a[0]), abs(b[-1] - a[-1])))))
        run = 0
        for i in range(n + 1):
            x, z = a[0] + (b[0] - a[0]) * i / n, a[-1] + (b[-1] - a[-1]) * i / n
            run = run + 1 if wet(data, x, z) else 0
            if run >= SWIM_RUN:
                return [int(math.floor(x)), int(math.floor(z))]
    return None


def dry_near(data, x, z, r=40, n=6):
    """Up to n columns within r of (x, z) whose top is ground by the snapshot, nearest first and at least 4 apart, as
    [x, z] each (an islet or a reed bed in the lake comes first and leads nowhere: the next is tried)."""
    x, z = int(math.floor(x)), int(math.floor(z))
    out = []
    for k in range(1, r + 1):
        ring = [(x + dx, z + dz) for dx in range(-k, k + 1) for dz in (-k, k)] + \
               [(x + dx, z + dz) for dz in range(-k + 1, k) for dx in (-k, k)]
        for p in sorted((p for p in ring if _y(data, *p) is not None), key=lambda p: math.hypot(p[0] - x, p[1] - z)):
            if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= 4 for q in out):
                out.append([p[0], p[1]])
                if len(out) >= n:
                    return out
    return out


def low_way(data, a, b, rects=()):
    """Points [[x, z], …] of a way on foot from a to b over the snapshot's ground — a block up or three down a step, round
    water and the given rectangles (buildings) — the last one b; None when the land is not all snapshotted or no way is
    found (then the walk is left to the game's own search). Looked for close round the line first, then wider. From the
    water (a swimmer): from the nearest dry ground, which the walk's first hop swims to."""
    starts = (dry_near(data, a[0], a[-1]) or [a]) if wet(data, a[0], a[-1]) else [a]
    for margin in (MARGIN, 2 * MARGIN):
        for s in starts:
            way = _low_way(data, s, b, rects, margin)
            if way:
                return way if s is a else [s] + way
    return None


def _low_way(data, a, b, rects, margin):
    import heapq
    ax, az, bx, bz = int(math.floor(a[0])), int(math.floor(a[-1])), int(math.floor(b[0])), int(math.floor(b[-1]))
    cols = {}

    def _y(data, x, z):                     # (the columns fetched once for this search: terrain.load stats a file)
        k = (x // terrain.CS, z // terrain.CS)
        if k not in cols:
            cols[k] = _column(data, *k) or {}
        return cols[k].get((x, z))

    if _y(data, ax, az) is None or _y(data, bx, bz) is None:
        return None
    rects = [r for r in rects if r[2] >= min(ax, bx) - margin and r[0] <= max(ax, bx) + margin
             and r[3] >= min(az, bz) - margin and r[1] <= max(az, bz) + margin]
    x1, x2 = min(ax, bx) - margin, max(ax, bx) + margin
    z1, z2 = min(az, bz) - margin, max(az, bz) + margin

    def blocked(x, z):
        return any(r[0] <= x <= r[2] and r[1] <= z <= r[3] for r in rects) and not (
            any(r[0] <= ax <= r[2] and r[1] <= az <= r[3] for r in rects) and abs(x - ax) + abs(z - az) < 6) and not (
            any(r[0] <= bx <= r[2] and r[1] <= bz <= r[3] for r in rects) and abs(x - bx) + abs(z - bz) < 6)

    start, goal = (ax, az), (bx, bz)
    keep = max(_y(data, ax, az), _y(data, bx, bz)) + 3       # above this a step costs more: round the ridge, not over
    seen, came = {start: 0.0}, {start: None}
    todo = [(math.hypot(bx - ax, bz - az), 0.0, start)]
    n = 0
    while todo:
        _, cost, cur = heapq.heappop(todo)
        if cur == goal:
            break
        n += 1
        if n > MAX_CELLS:
            return None
        cy = _y(data, *cur)
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nx, nz = cur[0] + dx, cur[1] + dz
            if not (x1 <= nx <= x2 and z1 <= nz <= z2):
                continue
            ny = _y(data, nx, nz)
            if ny is None or cy is None or ny - cy > UP or cy - ny > DOWN or blocked(nx, nz):
                continue
            if dx and dz and (_y(data, cur[0] + dx, cur[1]) is None or _y(data, cur[0], cur[1] + dz) is None):
                continue                    # no corner cut past water or a hole
            step = cost + (1.414 if dx and dz else 1.0) + 0.3 * abs(ny - cy) + max(0, ny - keep)
            if step < seen.get((nx, nz), 1e18):
                seen[(nx, nz)] = step
                came[(nx, nz)] = cur
                heapq.heappush(todo, (step + math.hypot(bx - nx, bz - nz), step, (nx, nz)))
    if goal not in came:
        return None
    cells = []
    cur = goal
    while cur is not None:
        cells.append(cur)
        cur = came[cur]
    cells.reverse()
    out, last, heading = [], cells[0], None
    for i in range(1, len(cells)):
        h = (cells[i][0] - cells[i - 1][0], cells[i][1] - cells[i - 1][1])
        turn = heading is not None and h != heading
        if i == len(cells) - 1 or math.hypot(cells[i][0] - last[0], cells[i][1] - last[1]) >= HOP or \
                (turn and math.hypot(cells[i - 1][0] - last[0], cells[i - 1][1] - last[1]) >= 4):
            p = cells[i] if i == len(cells) - 1 or not turn else cells[i - 1]
            out.append([p[0], p[1]])
            last = p
        heading = h
    if not out or out[-1] != [bx, bz]:
        out.append([bx, bz])
    return out


HOP_SINK = 6        # a hop this much under both ends of its line: down in a hollow (a sinkhole, a pit), not on the way


def sunk(data, a, b, x, z):
    """The lower end's ground when the column (x, z) lies more than HOP_SINK under the ground at both ends a, b of a hop's
    line — the bottom of a hollow — else None (a column or an end with no snapshot: not judged)."""
    g = ground(data, x, z)
    ends = [ground(data, p[0], p[-1]) for p in (a, b)]
    if g is None or None in ends:
        return None
    low = min(ends)
    return low if g < low - HOP_SINK else None


def detour(data, a, b, point, ref_y):
    """A hop point on the line a→b that is up on the ridge, moved sideways (perpendicular to the line, nearest first) to
    ground no higher than ref_y + 3; one down in a hollow under both ends, to ground no lower than 3 under the lower end
    (26.10 Железный Брод: Ратмир's hop on his way to the pond came on the bottom of a natural sinkhole, 512156 88 513884 —
    28 under the land round it; the steps took him down it by jumps, and out he did not get). The point itself when it is
    neither, or nothing better is near."""
    x, z = point
    dx, dz = b[0] - a[0], b[-1] - a[-1]
    n = math.hypot(dx, dz) or 1.0
    px, pz = -dz / n, dx / n
    low = sunk(data, a, b, x, z)
    if low is not None:
        for d in DETOUR:
            for s in (1, -1):
                cx, cz = int(round(x + s * d * px)), int(round(z + s * d * pz))
                g = ground(data, cx, cz)
                if g is not None and g >= low - 3 and not high(data, cx, cz, ref_y, y=g, rise=HOP_RISE):
                    return [cx, cz]
        return point
    if not high(data, x, z, ref_y, rise=HOP_RISE):
        return point
    for d in DETOUR:
        for s in (1, -1):
            cx, cz = int(round(x + s * d * px)), int(round(z + s * d * pz))
            g = ground(data, cx, cz)
            if g is not None and g <= ref_y + 3:
                return [cx, cz]
    return point
