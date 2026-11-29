"""Part of routine.py (stage Д3, 28.11): pens, old cellars, takedown, projects, growth, designs, building site.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


# (muddy gravel and raw clay by a pond are ground too: 12.11 «Проба» e16, the garden's fence by the pond)
PEN_FIRM = re.compile(r"^(soil-|forestfloor|gravel-|sand-|rock-|clay|peat|packeddirt|farmland|cobblestone-|stonepath|ore-|crackedrock-|"
                      r"muddygravel|rawclay-|dirtygravel)")
# (a carcass is taken away; a wild berry bush on the fence's line is cleared, as a player clears brush — 12.11 e16: one
# wild cranberry on the garden's edge; planted ones are not wild)
PEN_OPEN = re.compile(r"^(tallgrass|fern|flower|snowlayer|loose|tallplant|leaves|carcass|fruitingbush-wild-)")
PIT_WIDE, PIT_DEEP = 3, 2           # a dip of up to 3 pieces, up to 2 blocks deep, is filled under the fence


def pen_loop(x0, z0, x1, z1):
    """The fence's columns in order round its edge (as pen_outline sets them)."""
    edge = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [
        (x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
    return sorted(edge, key=lambda k: math.atan2(k[1] - (z0 + z1) / 2.0, k[0] - (x0 + x1) / 2.0))


def pen_pits(loop, tops, cells):
    """Narrow dips under a fence filled level with the ground on both sides: ({(x, z): (raised top, code)}, [[x, y, z] to
    fill with soil, bottom up]). 13.10 e69: two pieces of the wattle round Ждана's yard stood a block down in
    little pits (505505 507979, 505503 507988) — «плетень в ямках лучше не делать»; he dug them out and set them level.
    A run of up to PIT_WIDE columns lower than the columns just before and after it is raised to the lower of those two
    (by the ground as scanned, not step by step: a slope stays a slope); not where something other than air or plants
    stands in the way, nor deeper than PIT_DEEP."""
    n = len(loop)
    if n < 4 or any(k not in tops for k in loop):
        return {}, []
    ground = [tops[k][0] for k in loop]
    level = list(ground)
    for i in range(n):
        for w in range(1, PIT_WIDE + 1):
            run = [(i + j) % n for j in range(w)]
            before, after = ground[(i - 1) % n], ground[(i + w) % n]
            top = max(ground[j] for j in run)
            if before > top and after > top and min(before, after) - min(ground[j] for j in run) <= PIT_DEEP:
                fill = [[loop[j][0], y, loop[j][1]] for j in run for y in range(ground[j] + 1, min(before, after) + 1)]
                if all((cells.get(tuple(f)) or "air") == "air" or PEN_OPEN.match(cells.get(tuple(f))) for f in fill):
                    for j in run:
                        level[j] = max(level[j], min(before, after))
    raised = {loop[i]: (level[i], tops[loop[i]][1]) for i in range(n) if level[i] > ground[i]}
    fill = sorted(([k[0], y, k[1]] for k, (lv, _c) in raised.items() for y in range(tops[k][0] + 1, lv + 1)), key=lambda c: (c[1], c[0], c[2]))
    return raised, fill


TRENCH_DEEP = 4                     # soil laid under a fence piece standing lower than the ground beside it, at most


def pen_sides(x0, z0, x1, z1, k):
    """The columns beside an edge column (x, z) across the fence: [outside ones], the inside one."""
    x, z = k
    outs = ([(x - 1, z)] if x == x0 else []) + ([(x + 1, z)] if x == x1 else []) \
        + ([(x, z - 1)] if z == z0 else []) + ([(x, z + 1)] if z == z1 else [])
    ins = (x + (1 if x == x0 else -1 if x == x1 else 0), z + (1 if z == z0 else -1 if z == z1 else 0))
    return outs, ins


def pen_trench(loop, tops, cells, x0, z0, x1, z1):
    """A fence piece lower than the ground beside it is walked over: an animal on ground two blocks over the piece's foot
    stands higher than its top (a wattle fence is canStep:false — stepped onto never, but a piece in a trench is no wall).
    So each piece's ground is raised with soil to one under the highest ground beside it across the line (outside, and
    inside: a pen keeps both ways), up to TRENCH_DEEP blocks, where only air or plants are in the way — as a player banks
    up earth under his fence on a slope. 23.11 «Проба» e274: the orchard «Сад у 48697 60561» in a hollow of a hillside,
    the fence line 113 with the land outside at 118 — refused «уступ больше трёх блоков» a week, every half hour.
    ({(x, z): (raised top, code)}, [[x, y, z] to fill], the columns that cannot be raised enough)."""
    raised, bad = {}, []
    for k in loop:
        if k not in tops:
            continue
        outs, ins = pen_sides(x0, z0, x1, z1, k)
        beside = [tops[o][0] for o in outs + [ins] if o in tops]
        if not beside:
            continue
        want = max(beside) - 1
        g = tops[k][0]
        if want <= g:
            continue
        cells_up = [(k[0], y, k[1]) for y in range(g + 1, want + 1)]
        if want - g > TRENCH_DEEP or not all((cells.get(c) or "air") == "air" or PEN_OPEN.match(cells.get(c)) for c in cells_up):
            bad.append(k)
            continue
        raised[k] = (want, tops[k][1])
    fill = sorted(([k[0], y, k[1]] for k, (lv, _c) in raised.items() for y in range(tops[k][0] + 1, lv + 1)),
                  key=lambda c: (c[1], c[0], c[2]))
    return raised, fill, bad


def pen_fill_deed(ctx, plan, title):
    """The soil under a pen's raised pieces (plan["fill"], pen_pits), before the fence: soil from the bag (any kind; each
    cell takes one the bag has), else from the village's store, else dug."""
    fill = plan.get("fill") or []
    if not fill:
        return None
    soil = [(code, n) for code, n in ctx.bag() if re.match(r"^soil-.*-none$", code)]
    have = sum(n for _, n in soil)
    if have < len(fill):
        need = len(fill) - have
        if not soil and ctx.used() >= 16:
            # No soil stack to dig onto and the bag full: one stack the building does not take goes to the store.
            reserved = construction_need(ctx)
            for i in sorted(ctx.body().get("bag") or [], key=lambda i: i.get("n", 1)):
                code = i.get("code") or ""
                if (norm(code) in reserved or TOOLS.match(code) or FOOD.search(code) or WEARABLE.match(code)
                        or VALUABLE.search(code) or (ctx.rt is not None and ctx.rt.flag("nostore-" + code, 0) > time.time())):
                    continue
                return Deed("room-" + code, "место в сумке под почву: %s ×%d на склад" % (code, i.get("n", 1)),
                            ["putaway", code, "n=%d" % i.get("n", 1)], night=True, ok=r"put [1-9]",
                            fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
            return None
        return from_store(ctx, "soil", need) or Deed("pen-soil", "накопать почвы — засыпать ямки под %s" % title,
                                                     ["digup", "soil-", "n=%d" % need])
    pool = [code for code, n in soil for _ in range(n)]
    cells = [c[:3] + [pool.pop(0)] for c in sorted(fill, key=lambda c: (c[1], c[0], c[2]))]

    def filled(r, c, msg):
        (r.st.get("hut") or {})["filled"] = True
    return Deed("pen-fill", "засыпать ямки под %s, чтобы плетень встал ровно" % title,
                ["build", "replace=true", "cells=" + json.dumps(cells, separators=(",", ":"))],
                ok=r"placed [1-9]|were there", done=filled)


def pen_outline(cells, tops, x0, z0, x1, z1, gate, fence, wattle, wood, fixed=False):
    """A complete fence following firm ground, or an unsuitable site; never quietly leave holes in a pen. fixed: round a
    garden that is there already (the project's «around»): the fence goes where the garden is, the ground's whole rise
    is no reason to refuse (pen_trench banks up the low pieces)."""
    edge = [(x, z) for x in range(x0, x1 + 1) for z in (z0, z1)] + [
        (x, z) for z in range(z0 + 1, z1) for x in (x0, x1)]
    if tuple(gate[:2]) not in edge:
        raise ValueError("калитка должна быть на периметре")
    if any(k not in tops for k in edge):
        raise ValueError("под частью изгороди нет твёрдой земли")
    ys = [tops[k][0] for k in edge]
    # A fence follows the ground: no step over 3 between neighbours, and the whole rise within 3 for a small pen, more
    # for a long one (12.11 «Проба» e16: the garden's 196 edge cells by the pond run 107–115 on a gentle slope, steps 0–3 —
    # «перепад больше трёх блоков» refused it; the rule was a 9×9 pen's on a hillside, 11.10).
    loop = pen_loop(x0, z0, x1, z1)
    if any(abs(tops[loop[i]][0] - tops[loop[i - 1]][0]) > 3 for i in range(len(loop))):
        raise ValueError("уступ земли больше трёх блоков под изгородью")
    if not fixed and max(ys) - min(ys) > max(3, len(edge) // 16):
        raise ValueError("перепад земли больше %d блоков" % max(3, len(edge) // 16))
    out = []
    for x, z in sorted(edge, key=lambda k: math.atan2(k[1] - (z0 + z1) / 2.0, k[0] - (x0 + x1) / 2.0)):
        y = tops[(x, z)][0] + 1
        there = cells.get((x, y, z))
        gt = "n" if z in (z0, z1) else "w"
        gate_code = "wattlegate-sticks-%s-closed-left-free" % gt if wattle else "roughhewnfencegate-%s-%s-closed-free" % (wood, gt)
        code = gate_code if [x, z] == list(gate[:2]) else fence
        # Shallow water (a block deep, air over it) on the line: the piece stands in it, as a player sets a fence in the
        # shallows of a pond (12.11 «Проба» e16: the garden's west edge in the pond's margin); deeper — refused below.
        shallow = there is not None and there.startswith("water") and not str(cells.get((x, y + 1, z)) or "air").startswith("water")
        # The same fence or gate there already, but snowed over («-snow»), joined to its neighbours or opened.
        if there and not shallow and not PEN_OPEN.match(there) and there != code \
                and norm(there).split("-")[:2] != norm(code).split("-")[:2]:
            raise ValueError("периметр занят у %d,%d: %s" % (x, z, there))
        out.append([x, y, z, code])
    return out


def pen_plan_issue(plan):
    """Check the whole planned boundary, including the gate. Also catches incomplete drafts saved by older code."""
    origin, size, gate = plan.get("origin"), plan.get("size"), plan.get("gate")
    if not origin or not size or len(size) < 2 or min(size[:2]) < 3:
        return "не задан полный периметр"
    x0, z0 = origin[0], origin[2]
    x1, z1 = x0 + size[0] - 1, z0 + size[1] - 1
    edge = {(x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)
            if x in (x0, x1) or z in (z0, z1)}
    fence = {(c[0], c[2]): c for c in plan.get("cells") or [] if len(c) >= 4
             and re.match(r"^(wattle-sticks-|wattlegate-|roughhewnfence|woodenfence)", str(c[3]))}
    missing = edge - set(fence)
    if missing:
        return "в периметре пропущено %d звена" % len(missing)
    if not gate or len(gate) < 3 or (gate[0], gate[2]) not in edge:
        return "не задана калитка на периметре"
    if "gate-" not in str(fence[(gate[0], gate[2])][3]):
        return "на месте калитки стоит обычный плетень"
    return None


SCAN_MAX = 4096         # the mod's scan: a box of this many blocks at most (Digging.cs ScanOrder)


def pen_scan_parts(x0, z0, x1, z1, y0, y1, band=2):
    """The boxes a pen's scan takes: the whole when it fits SCAN_MAX, else bands `band` wide along its four edges, each
    cut to fit — [[x0, y0, z0, x1, y1, z1], …]."""
    h = y1 - y0 + 1
    if (x1 - x0 + 1) * h * (z1 - z0 + 1) <= SCAN_MAX:
        return [[x0, y0, z0, x1, y1, z1]]
    out = []
    step = max(1, SCAN_MAX // (h * band))
    for zz in (z0, z1 - band + 1):                     # north and south rows
        for xa in range(x0, x1 + 1, step):
            out.append([xa, y0, zz, min(x1, xa + step - 1), y1, zz + band - 1])
    for xx in (x0, x1 - band + 1):                     # west and east columns (between the rows)
        for za in range(z0 + band, z1 - band + 1, step):
            out.append([xx, y0, za, xx + band - 1, y1, min(z1 - band, za + step - 1)])
    return out


def pen_gate_ok(cells, tops, x0, z0, x1, z1, x, z):
    """Is (x, z) a gate place: an edge cell, not a corner, dry and level, with a dry firm doorstep both inside and outside
    (13.11 «Проба»: the garden's gate stood in the pond's shallows, the residents could not reach the beds)."""
    if x not in (x0, x1) and z not in (z0, z1):
        return False
    if x in (x0, x1) and z in (z0, z1):
        return False
    if (x, z) not in tops:
        return False

    def dry(k):
        t = tops.get(k)
        if t is None or str(t[1]).startswith("water"):
            return False
        return not str(cells.get((k[0], t[0] + 1, k[1])) or "air").startswith("water")
    if not dry((x, z)):
        return False
    dx, dz = (1, 0) if x == x0 else (-1, 0) if x == x1 else (0, 1) if z == z0 else (0, -1)
    gy = tops[(x, z)][0]
    for k in ((x + dx, z + dz), (x - dx, z - dz)):          # inside, outside (no scan there: not ok)
        if not dry(k) or abs(tops[k][0] - gy) > 1:
            return False
    return True


def pen_gate_spot(cells, tops, x0, z0, x1, z1, wished):
    """The gate's column: the wished one if dry and level, else the nearest such edge cell, on the same side first."""
    def side(k):
        return 0 if k[0] == x0 else 1 if k[0] == x1 else 2 if k[1] == z0 else 3
    wx, wz = wished[0], wished[1]
    ok = [k for k in pen_loop(x0, z0, x1, z1) if pen_gate_ok(cells, tops, x0, z0, x1, z1, k[0], k[1])]
    if (wx, wz) in ok:
        return [wx, wz]
    if not ok:
        raise ValueError("нет сухого ровного места для калитки")
    ws = side((wx, wz))
    best = min(ok, key=lambda k: (side(k) != ws, (k[0] - wx) ** 2 + (k[1] - wz) ** 2, k))
    return [best[0], best[1]]


def pen_draft_deed(ctx, rt, target, spec, near, push):
    """A pen's (a yard's) plan off a scan of its place: the fence round its edge, each piece on its column's ground (up
    to 3 blocks of rise and fall), the gate on the side towards the centre (or where it is told); a garden's pen wants
    soil inside. The plan is written and taken as the building's draft (rt.st["hut"])."""
    opts = dict(o.split("=", 1) for o in spec["opts"] if "=" in o)
    w, d = [int(v) for v in opts.get("size", "7,7").split(",")]
    if spec.get("at"):
        x0, gy, z0 = spec["at"]
    else:
        # A place that did not do (uneven, trees, too little soil): the next one round the wished-for spot, then the
        # pen is set aside (11.10 the garden's fixed near was scanned every 5 seconds, «земля неровная», a hundred times).
        offs = [(0, 0), (6, 0), (-6, 0), (0, 6), (0, -6), (6, 6), (-6, 6), (6, -6), (-6, -6), (12, 0), (-12, 0), (0, 12), (0, -12)]
        k = push // 8
        if k >= len(offs):
            rt.st["aside"]["pen-draft"] = time.time() + 1800
            rt.set_flag("hut-push-%s" % target, 0)
            rt.note("«%s»: подходящей земли рядом с %s не нашлось — отложено на 30 мин" % (spec.get("what"), near))
            return None
        x0, z0 = int(near[0]) + offs[k][0] - w // 2, int(near[-1]) + offs[k][1] - d // 2
        cen = next((a.get("center") for a in (ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}).get("areas") or []
                    if a.get("key") == "village-%s" % ctx.vid), None)
        gy = (cen or [0, 116, 0])[1] + 1
    x1, z1 = x0 + w - 1, z0 + d - 1
    box = "box=%d,%d,%d,%d,%d,%d" % (x0, gy - 7, z0, x1, gy + 6, z1)
    # A big pen (12.11 «Проба» e16: the garden by the pond, 29×71 with its edge — a box of 28826 blocks, the mod's scan
    # takes 4096 at most: «разметить» failed three times and the pen was left) is scanned in bands along its edge — the
    # fence stands on the edge only — one band a deed, the answers kept in rt.st pen-scan until all are in.
    # One cell beyond the edge is scanned too (the gate's outer doorstep must be dry); bands are 3 wide: outside cell,
    # fence line, first inner row. The band size is in the cached box key so old 2-wide partial scans are not mixed in.
    parts = pen_scan_parts(x0 - 1, z0 - 1, x1 + 1, z1 + 1, gy - 7, gy + 6, band=3)
    sc = rt.st.get("pen-scan") or {}
    skey = [x0, z0, x1, z1, gy, 3]
    if sc.get("target") != target or sc.get("box") != skey or time.time() - float(sc.get("at") or 0) > 3600:
        sc = rt.st["pen-scan"] = {"target": target, "box": skey, "msgs": {}, "at": time.time()}
    part = next((i for i in range(len(parts)) if str(i) not in sc["msgs"]), None) if len(parts) > 1 else None
    if len(parts) == 1:
        box = "box=%d,%d,%d,%d,%d,%d" % tuple(parts[0])
    if part is not None:
        box = "box=%d,%d,%d,%d,%d,%d" % tuple(parts[part])
    p = project_of(ctx, target) or {}
    garden = bool(re.search(r"огород|грядк|garden", (p.get("title") or "") + " ".join(p.get("fill") or []), re.I))
    wattle = (spec.get("walls") or "").startswith("wattle")
    wood = ctx.wood()
    fence = "wattle-sticks-ew-free" if wattle else "roughhewnfence-%s-ew-free" % wood
    c = ctx.center()
    gate = [int(v) for v in opts["gate"].split(",")] if opts.get("gate") else None
    auto_gate = gate is None                # a gate told in the order is kept as given; a chosen one must stand dry
    if gate is None:                       # the middle of the side looking at the centre
        sides = {(x0 + w // 2, z0): (0, -1), (x0 + w // 2, z1): (0, 1), (x0, z0 + d // 2): (-1, 0), (x1, z0 + d // 2): (1, 0)}
        mx, mz = x0 + (w - 1) / 2.0, z0 + (d - 1) / 2.0
        gate = list(max(sides, key=lambda k: sides[k][0] * (c[0] - mx) + sides[k][1] * (c[-1] - mz)))
    name = "%s-%d" % (spec["kind"], int(time.time()) % 100000)

    fixed = isinstance(p.get("around"), list) and len(p.get("around")) == 4

    def drawn(r, c2, msg, x0=x0, z0=z0, x1=x1, z1=z1, gate=gate, name=name, fence=fence, wattle=wattle, garden=garden,
              part=part, nparts=len(parts), ytop=gy + 6, fixed=fixed):
        import cellar
        if part is not None:                # a band of a big pen's edge: kept until all the bands are in
            s = r.st.get("pen-scan") or {}
            s.setdefault("msgs", {})[str(part)] = msg or ""
            r.st["pen-scan"] = s
            if len(s["msgs"]) < nparts:
                return
            cells = {}
            for m in s["msgs"].values():
                got = cellar.parse_scan(m)
                if got is None:
                    r.st.pop("pen-scan", None)
                    raise RuntimeError("скан не прочитан")
                cells.update(got)
            r.st.pop("pen-scan", None)
        else:
            cells = cellar.parse_scan(msg or "")
        if cells is None:
            raise RuntimeError("скан не прочитан")
        tops = {}
        for (x, y, z), code in cells.items():
            if PEN_FIRM.match(code) and y > tops.get((x, z), (-999, ""))[0] and not PEN_FIRM.match(cells.get((x, y + 1, z), "") or ""):
                tops[(x, z)] = (y, code)
        loop = pen_loop(x0, z0, x1, z1)
        if fixed:
            # The scan's height is the village's, not the garden's: land up to its top layer may go on higher, land under
            # its floor was not seen — scanned again higher or lower, not drafted on a cut-off look (e274: the hillside
            # read 118 = the box's top, the fence would have stood inside the hill).
            ring = set(loop) | {o for k in loop for o in pen_sides(x0, z0, x1, z1, k)[0]}
            dy = int(r.flag("pen-dy-%s" % target, 0) or 0)
            high = any(tops.get(k, (None,))[0] == ytop for k in ring)
            deep = any(k not in tops for k in loop)
            if high and deep:
                r.set_flag("hut-push-%s" % target, push + 8)
                raise RuntimeError("у %d,%d земля под плетнём перепадает больше чем на 13 блоков" % (x0, z0))
            if high and 0 <= dy < 30:       # (one way only: up, or down — no swinging between the two)
                r.set_flag("pen-dy-%s" % target, dy + 6)
                raise RuntimeError("земля у %d,%d выше скана — смотрю выше" % (x0, z0))
            if deep and -30 < dy <= 0:
                r.set_flag("pen-dy-%s" % target, dy - 6)
                raise RuntimeError("земля у %d,%d ниже скана — смотрю ниже" % (x0, z0))
            if high:
                r.set_flag("hut-push-%s" % target, push + 8)
                raise RuntimeError("у %d,%d земля под плетнём выше, чем видно" % (x0, z0))
        raised, fill = pen_pits(loop, tops, cells)
        tops.update(raised)                 # the pieces over a little pit stand level with their neighbours
        if fixed:
            banked, more, low = pen_trench(loop, tops, cells, x0, z0, x1, z1)
            tops.update(banked)
            fill = sorted({tuple(c) for c in fill + more})
            fill = [list(c) for c in sorted(fill, key=lambda c: (c[1], c[0], c[2]))]
            if low:
                r.set_flag("hut-push-%s" % target, push + 8)
                why = "у %d,%d плетень встал бы ниже земли рядом больше чем на %d блока — зверь перешагнёт: %s" % (
                    x0, z0, TRENCH_DEEP, "; ".join("%d,%d" % k for k in low[:4]))
                if target[1:].isdigit():
                    village.project_set(c2.data, int(target[1:]), draftWhy=why)
                raise RuntimeError(why)
        try:
            if auto_gate:
                gate = pen_gate_spot(cells, tops, x0, z0, x1, z1, gate)
            out = pen_outline(cells, tops, x0, z0, x1, z1, gate, fence, wattle, wood, fixed=fixed)
        except ValueError as ex:
            r.set_flag("hut-push-%s" % target, push + 8)
            if fixed and target[1:].isdigit():  # (said on the board: the others on its occupation see why — e274)
                village.project_set(c2.data, int(target[1:]), draftWhy="место у %d,%d: %s" % (x0, z0, ex))
            raise RuntimeError("место у %d,%d не годится: %s" % (x0, z0, ex)) from ex
        if garden:
            # (a big pen's bands see only the inner rows by its edge: the soil is judged by what was seen)
            inner = [(x, z) for x in range(x0 + 1, x1) for z in range(z0 + 1, z1) if part is None or (x, z) in tops]
            soil = sum(1 for k in inner if k in tops and re.match(r"^(soil-|forestfloor|farmland)", tops[k][1]))
            if inner and soil < len(inner) * 0.6:
                r.set_flag("hut-push-%s" % target, push + 8)
                raise RuntimeError("у %d,%d мало почвы под грядки (%d из %d)" % (x0, z0, soil, len(inner)))
        gy2 = tops.get(tuple(gate[:2]), (out[0][1] - 1 if out else 0, ""))[0] + 1
        plan = {"kind": "pen", "name": name, "origin": [x0, gy2, z0], "size": [x1 - x0 + 1, z1 - z0 + 1], "cells": out,
                "gate": [gate[0], gy2, gate[1]], "open": True, "replace": True,
                # the side the gate faces out of: the long walks' way in (walking.entrance, e59 13.11 «Проба»)
                "front": __import__("walking").edge_side(gate, (x0, z0, x1, z1))}
        if fill:
            plan["fill"] = fill             # soil first (pen_fill_deed), then the fence on it
        d = plans_dir(c2)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False)
        why = check_design(c2, r, target, name)
        if why:                             # (on a store, another building, a door's way out)
            r.set_flag("hut-push-%s" % target, push + 8)
            raise RuntimeError("место у %d,%d не годится: %s" % (x0, z0, why))
        r.st["hut"] = {"for": target, "near": [x0, z0], "seed": 0, "at": [x0, gy2, z0], "need": plan_need(plan), "plan": name,
                       "checked": time.time(), "opts": spec["opts"]}
        r.set_flag("hut-at-%s" % target, [x0, gy2, z0])
        if fixed and target[1:].isdigit() and (project_of(c2, target) or {}).get("draftWhy"):
            village.project_set(c2.data, int(target[1:]), draftWhy="")
    return Deed("pen-draft", "разметить %s" % spec["of"], ["scan", box], done=drawn, night=True,
                fail=lambda r, c2, msg, target=target, push=push: None if "not loaded" in (msg or "")
                else r.set_flag("hut-push-%s" % target, push + 8))


def old_cellar_work(ctx, rt):
    """The old cellar in the middle of the village (done["cellar-old"], a dugout with walls and a roof over the ground)
    once the new one in the rock is the village's and the old one is empty (the steward's done["cellar-old-empty"], or
    no store in it by the census): what stands over the ground taken down (its stone and its door kept), the room and
    the doorway filled with soil level with the ground, its store off the board (11.10, the admin: «странно смотрится в
    центре деревни»)."""
    old = ctx.done("cellar-old")
    new = ctx.done("cellar")
    if not isinstance(old, dict) or not old.get("plan") or not isinstance(new, dict) or not new.get("rock"):
        return
    plan = ctl.read_json(os.path.join(plans_of(ctx, old.get("planBot") or ctx.id), old["plan"] + ".json")) or {}
    room, g = plan.get("room"), plan.get("ground")
    if not room or g is None:
        return
    x0, r0, z0, x1, r1, z1 = room
    # Anything that holds things inside (the census: vessels, piles) and the steward has not said it is empty: wait.
    held = [s0 for a in (ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}).get("areas") or []
            for s0 in a.get("stores") or [] if s0.get("pos") and x0 <= s0["pos"][0] <= x1 and z0 <= s0["pos"][2] <= z1
            and r0 <= s0["pos"][1] <= r1 and s0.get("items")]
    if held and not ctx.done("cellar-old-empty"):
        return                              # the steward is moving the food out
    st = rt.st.setdefault("oldcellar", {"stage": "take"})
    door = plan_door(plan).get("at")
    if st["stage"] == "take":
        over = [c[:3] for c in plan.get("cells") or [] if c[1] > g]
        if door:
            over += [[door[0], door[1], door[2]], [door[0], door[1] + 1, door[2]]]
        over.sort(key=lambda c: (-c[1], c[0], c[2]))
        yield Deed("oldcellar-take", "разобрать старый погреб в центре", ["dig", "cells=" + json.dumps(over, separators=(",", ":")),
                   "takedown=true", "pickup=true", "only=cobblestone|mudbrick|soil|door-|stonebrick|claybricks"],
                   ok=r"dug [1-9]|nothing|were there", done=lambda r, c, msg: r.st["oldcellar"].update(stage="fill"))
        return
    if st["stage"] == "fill":
        fill = [[x, r0, z, "soil-low-none"] for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)]
        if door:
            fill.append([door[0], door[1], door[2], "soil-low-none"])
        if ctx.count(r"^soil-") < len(fill):
            d = from_store(ctx, "soil", len(fill) - ctx.count(r"^soil-") + 1) or Deed(
                "dig-soil", "накопать почвы", ["digup", "soil-", "n=%d" % (len(fill) - ctx.count(r"^soil-") + 1), "r=24"])
            yield d
            return

        def flat(c, old=old):
            village.set_done(c.data, c.vid, "cellar-old", None)
            village.set_done(c.data, c.vid, "cellar-old-removed", round(time.time()), c.name(c.id),
                             "старый погреб в центре разобран, место заровнено")
            for s0 in list(c.view.get("stores") or []):
                pos = s0.get("pos") or [0, 0, 0]
                if x0 - 1 <= pos[0] <= x1 + 1 and z0 - 1 <= pos[-1] <= z1 + 1 and pos[1] <= r1:
                    village.remove_store(c.data, c.id, c.name(c.id), s0["id"])
            c.rt.st.pop("oldcellar", None)
            village.diary_add(c.data, c.id, "разобрал старый погреб в центре: камень на склад, яму засыпал")
        yield Deed("oldcellar-fill", "засыпать яму старого погреба", ["build", "replace=true", "cells=" + json.dumps(fill, separators=(",", ":"))],
                   ok=r"placed [1-9]|were there", done=lambda r, c, msg: flat(c))
        return


SOFT = re.compile(r"^(soil-|forestfloor|gravel-|sand-|log|plank|door-|bed-|slantedroofing|thatch|hay|wattle|daub|firewood|"
                  r"roughhewn|fence|ladder|toolrack|stick|packeddirt|tallgrass|snowlayer|leaves)")


def takedown_work(ctx, rt, p):
    """A project of kind "takedown": a building taken down by its plan (p["plan"], in claudebots/<p["planBot"]>/plans), the
    blocks of its cells, door and bed that stand: wood, soil and thatch by the carpenter (takedown=true: doors and beds
    too), stone and brick by the crafter's copper pickaxe (a want "dig:<plan>-down"); its box taken off the map.
    11.10 the old cellar's stone stayed: the carpenter's flint tools do not break cobblestone."""
    import cellar
    holder = p.get("planBot") or ctx.id
    plan = ctl.read_json(os.path.join(plans_of(ctx, holder), (p.get("plan") or "") + ".json")) or {}
    cells = [c[:3] for c in plan.get("cells") or []]
    for key, fields in (("door", ("at",)), ("bed", ("head", "feet"))):
        for f in fields:
            v = (plan.get(key) or {}).get(f)
            if isinstance(v, list):
                cells.append(v[:3])
                if key == "door":
                    cells.append([v[0], v[1] + 1, v[2]])
    if not cells:
        village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state="dropped", note="нет чертежа %s" % p.get("plan"))
        return
    st = rt.st.setdefault("takedown", {})
    if st.get("pid") != p["id"]:
        rt.st["takedown"] = st = {"pid": p["id"], "stage": "scan"}
    name = "%s-down" % p["plan"]
    xs, ys, zs = [c[0] for c in cells], [c[1] for c in cells], [c[2] for c in cells]
    box = "box=%d,%d,%d,%d,%d,%d" % (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    def scanned(r, c, msg):
        got = cellar.parse_scan(msg or "")
        if got is None:
            raise RuntimeError("скан не прочитан")
        s0 = r.st["takedown"]
        there = [[x, y, z, got[(x, y, z)]] for (x, y, z) in {tuple(q) for q in cells} if got.get((x, y, z))
                 and not re.match(r"^(tallgrass|snowlayer|flower|fern)", got[(x, y, z)])]
        there.sort(key=lambda q: (-q[1], q[0], q[2]))
        s0["soft"] = [q[:3] for q in there if SOFT.match(q[3])]
        s0["hard"] = [q[:3] for q in there if not SOFT.match(q[3])]
        if s0["hard"]:
            d = plans_dir(c)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
                json.dump({"kind": "dismantle", "name": name, "of": p.get("plan"), "dig": s0["hard"]}, f, ensure_ascii=False)
        s0["stage"] = "hard" if s0["hard"] else "soft" if s0["soft"] else "done"

    stage = st.get("stage")
    if p.get("state") == "idea":
        village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state="build", builder=ctx.id)
    if stage == "scan":
        yield Deed("takedown-scan", "осмотреть, что разбирать: %s" % p.get("title"), ["scan", box], done=scanned, night=True)
        return
    if stage == "hard":
        item = "dig:%s" % name
        mine = [w for w in ctx.view.get("wants") or [] if w.get("for") == ctx.id and w.get("item") == item]
        if mine and not st.get("asked"):
            st["asked"] = time.time()
        if st.get("asked") and (not mine or time.time() - st.get("looked", st["asked"]) > 600):
            st.update(stage="scan", looked=time.time())
            if not mine:
                st.pop("asked", None)
            return
        if not mine:
            def ask(c, item=item):
                village.post_want(c.data, c.id, c.name(c.id), item, 1, "камень разобрать: %s — медной киркой" % p.get("title"))
                c.rt.st["takedown"]["asked"] = time.time()
            yield Deed("takedown-ask", "попросить соседа с медной киркой разобрать камень: %s" % p.get("title"), fn=ask, night=True)
        return
    if stage == "soft":
        yield Deed("takedown-soft", "разобрать: %s" % p.get("title"), ["dig", "cells=" + json.dumps(st["soft"], separators=(",", ":")),
                   "takedown=true", "pickup=true"], ok=r"dug [1-9]|nothing|were there",
                   done=lambda r, c, msg: r.st["takedown"].update(stage="scan"))
        return
    if stage == "done":
        def finish(c, p=p):
            boxes = (ctl.read_json(os.path.join(c.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
            for b in boxes:
                if b.get("plan") == p.get("plan"):
                    subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "box", "act=remove", "bid=%s" % b.get("id")],
                                   capture_output=True, timeout=60)
            village.project_set(c.data, p["id"], c.name(c.id), state="done", builder=c.id)
            c.rt.st.pop("takedown", None)
            village.diary_add(c.data, c.id, "разобрал: %s" % p.get("title"))
        yield Deed("takedown-done", "разобрано: %s" % p.get("title"), fn=finish, night=True)


BUILDS_AT_ONCE = 2         # buildings of the board begun by different residents at once (the rest help: commonboard.build_help)


def begun_builds(rt):
    """Its buildings begun and left short (rt.st huts): finish_huts' work, not drafted anew."""
    return {t for t, rec in (rt.st.get("huts") or {}).items() if rec.get("plan") and not rec.get("complete")}


def projects_open(ctx):
    """The board's open projects a builder takes (not the persistent roadwork)."""
    return [p for p in village.projects(ctx.view) if not p.get("road")]


def project_free(ctx, p):
    """Not a neighbour's: no builder, its builder gone from the village, or its builder's only idea of it."""
    return p.get("builder") in (None, ctx.id) or p["builder"] not in ctx.residents() or p.get("state") == "idea"


def build_room(ctx):
    """Fewer than BUILDS_AT_ONCE neighbours build a board project now: room for one more builder."""
    others = {p.get("builder") for p in projects_open(ctx) if p.get("state") in ("design", "gather", "build")
              and p.get("builder") != ctx.id and p.get("builder") in ctx.residents()}
    return len(others) < BUILDS_AT_ONCE


def projects_work(ctx, rt, wood, dry=False, new=True):
    """The board's projects, the most urgent and oldest first, one at a time: drafted, got together, built.
    dry: the dispatcher's look (no builder written on the board); new: one not its own yet may be taken."""
    cur = str((rt.st.get("hut") or {}).get("for") or "")
    open_ = village.projects(ctx.view)
    begun = begun_builds(rt)
    # the one being got together goes on; a takedown (no plan of its own to draw) goes alongside the rest
    open_.sort(key=lambda p: (p.get("kind") != "takedown", "p%d" % p["id"] != cur))
    for p in open_:
        if p.get("road"):
            continue  # persistent roadwork is scheduled separately, never drafted as a hut
        if p.get("takedown"):
            continue  # being taken down or moved (takedown.py): not built on meanwhile
        target = "p%d" % p["id"]
        if target in begun:
            continue  # begun and short of something: finish_huts brings it (31.10 Железный Брод №26: «Изба» drafted anew)
        if p.get("builder") not in (None, ctx.id) and p["builder"] in ctx.residents() and p.get("state") != "idea":
            continue                                            # a second builder's (two carpenters, one each)
        if not new and p.get("builder") != ctx.id:
            continue                                            # BUILDS_AT_ONCE build already: it helps (build_help)
        if p.get("workplan"):
            import sitework
            yield from sitework.plan(ctx, rt, p)
            return                              # one site at a time; common work, rest and supplies still run outside this queue
        if p.get("redo"):
            yield project_undo(ctx, rt, target, (rt.st.get("huts") or {}).get(target), p)
            return
        # A project with nothing to do now (a takedown waiting for the crafter's pickaxe, a garden whose place is set
        # aside) lets the next one go on: 11.10 the garden pen set aside kept the smithy and the takedown waiting an hour.
        if p.get("kind") == "works" or p.get("worksPlan"):
            # The architect's site works (a garden, a fence, a pen, a pit, paths…: worksorder.py) — dig, till, water,
            # build (23.11.2026: all construction goes through the architect).
            import worksorder
            deeds = list(worksorder.plan(ctx, rt, p, wood))
            if deeds:
                yield from deeds
                return
            continue
        if p.get("kind") in ("cellar", "takedown", "cellardoor"):
            work = {"cellar": rock_cellar_work, "takedown": takedown_work, "cellardoor": cellar_door_work}[p["kind"]]
            deeds = list(work(ctx, rt, p))
            if deeds:
                yield from deeds
                return
            continue
        aside = rt.st["aside"]
        if (aside.get("proj-draft", 0) > time.time() or (project_kind(p) in ("pen", "yard") and aside.get("pen-draft", 0) > time.time())) \
                and cur != target and len(open_) > 1:
            continue                                            # its draft keeps failing: the next one meanwhile
        h = rt.st.get("hut") or {}
        state = "gather" if h.get("for") == target and h.get("need") else "design"
        if p.get("state") != state and p.get("state") != "build" and not dry:
            village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state=state, builder=ctx.id,
                                at=h.get("at") if h.get("for") == target else None)
        spec = project_spec(ctx, rt, p, wood)
        if spec is None:
            continue                                            # (benches with no fire yet)
        yield from hut(ctx, rt, target, wood, spec)
        return


# The carpenter's own eye for what the village lacks (posted on the board when it holds; others post theirs): his
# initiative, so the village keeps growing when nobody asks. (key, kind, title, why, prio, ring word, fill, test)
def has_built(c, kind):
    """A building of this kind stands in the place: a project of it done (whoever posted it), or one of GROWTH."""
    return bool(c.done("project-" + kind)) or any(kind in (project_kind(p), p.get("kind")) and p.get("state") == "done"
                                                   for p in c.view.get("projects") or [])


GROWTH = [
    ("woodshed", "woodshed", "Дровяник у склада", "дрова для костра, печей и угольной ямы — под крышей", 3, "склад", [],
     lambda c: c.stage() >= 4),
    ("benches", "benches", "Лавки у костра", "сидеть вечером у огня всей деревней, а не на голой земле", 3, "центр", [],
     lambda c: c.stage() >= 4 and has_built(c, "woodshed") and bool(c.done("campfire"))),
    ("workshop", "workshop", "Плотницкая мастерская", "инструменты на стену, работа с деревом под крышей", 3, "мастерские",
     ["toolrack"], lambda c: c.stage() >= 4 and has_built(c, "woodshed")),
    ("shelter", "shelter", "Навес у костра", "посидеть вечером всей деревней, не под дождём и снегом", 4, "центр", [],
     lambda c: c.stage() >= 4 and has_built(c, "workshop")),
    ("stall", "stall", "Лавка у площади", "менять вещи с путниками и соседями", 4, "центр", ["toolrack"],
     lambda c: c.stage() >= 4 and has_built(c, "shelter")),
    # The copper age and on: what a grown village has (the agent draws each its own way).
    ("chapel", "chapel", "Часовня у площади", "место, куда сходятся по праздникам и в беде; видна издалека", 4, "дома",
     [], lambda c: c.stage() >= 5 and has_built(c, "stall")),
    ("bathhouse", "bathhouse", "Баня", "помыться и согреться после работы на морозе", 4, "мастерские", [],
     lambda c: c.stage() >= 5 and has_built(c, "chapel")),
    ("lodge", "longhouse", "Общая изба", "собираться всей деревней зимними вечерами, принимать гостей", 4, "дома", [],
     lambda c: c.stage() >= 5 and has_built(c, "bathhouse")),
]

# What the carpenter puts into a building himself once it stands (the rest of a project's fill is its orderer's):
# a tool rack (6 sticks) on the inside of the back wall.
CARP_FILL = {"toolrack", "crate"}


def wall_cell(plan):
    """A cell inside a building at eye level by a wall (the back one first, away from the door, not by a window), and the
    side of that wall: (x, y, z, side) or None."""
    o, size = plan.get("origin"), plan.get("size")
    if not o or not size:
        return None
    x0, y0, z0 = o
    w, d = size[0], size[1]
    have = {(c[0], c[1], c[2]) for c in plan.get("cells") or []}
    door = plan_door(plan).get("side") or plan.get("front") or "south"
    back = {"south": "north", "north": "south", "east": "west", "west": "east"}.get(door, "north")
    y = y0 + 1
    sides = [back] + [s2 for s2 in ("north", "east", "south", "west") if s2 not in (back, door)]
    bed = plan.get("bed") or {}
    taken = {tuple(v[:3]) for v in (bed.get("head"), bed.get("feet")) if isinstance(v, list)}
    for side in sides:
        if side == "north":
            cells = [(x, z0 + 1, x, z0) for x in range(x0 + 1, x0 + w - 1)]
        elif side == "south":
            cells = [(x, z0 + d - 2, x, z0 + d - 1) for x in range(x0 + 1, x0 + w - 1)]
        elif side == "west":
            cells = [(x0 + 1, z, x0, z) for z in range(z0 + 1, z0 + d - 1)]
        else:
            cells = [(x0 + w - 2, z, x0 + w - 1, z) for z in range(z0 + 1, z0 + d - 1)]
        cells.sort(key=lambda c: abs((c[0] - x0) - (w - 1) / 2.0) + abs((c[1] - z0) - (d - 1) / 2.0))
        for x, z, wx, wz in cells:
            if (wx, y, wz) in have and (x, y, z) not in have and (x, y - 1, z) not in taken and (x, y, z) not in taken:
                return (x, y, z, side)
    return None


def project_fill(ctx, rt):
    """The carpenter's part of filling the projects that stand (CARP_FILL): made and set; the board notes it (filled)."""
    for p in ctx.view.get("projects") or []:
        if p.get("state") != "done" or not p.get("plan"):
            continue
        todo = [f for f in p.get("fill") or [] if f in CARP_FILL and f not in (p.get("filled") or [])]
        if not todo:
            continue
        plan = ctl.read_json(os.path.join(plans_of(ctx, p.get("builder") or ctx.id), p["plan"] + ".json"))
        spot = wall_cell(plan or {})
        f = todo[0]

        if f == "crate":
            import minework
            yield from minework.crate_fill(ctx, rt, p, plan or {})
            return

        def filled(r, c, msg, p=p, f=f):
            village.project_set(c.data, p["id"], c.name(c.id), filled=(p.get("filled") or []) + [f])
            village.diary_add(c.data, c.id, "«%s»: повесил стойку для инструментов" % p.get("title"))
        if spot is None:
            yield Deed("fill-skip-%d" % p["id"], "«%s»: стойку повесить некуда" % p.get("title"), night=True,
                       fn=lambda c, p=p, f=f: filled(c.rt, c, ""))
            return
        if f == "toolrack":
            if not ctx.count(r"^toolrack-"):
                # One from the stores first: 12.10 the tidy-up put each new rack into the chest before it was hung, and a new
                # one was made — 101 racks (606 sticks) in four hours, 58 of them in the storehouse's chest.
                d = store_exact(ctx, "toolrack-north", 1)
                if d:
                    yield d
                    return
                if ctx.count(r"^stick$") < 6:
                    d = gather(ctx, "stick", 8)
                    if d:
                        yield d
                    return
                yield Deed("craft-toolrack", "сделать стойку для инструментов", ["craft", "what=toolrack", "n=1"], night=True)
                return
            x, y, z, side = spot
            yield Deed("fill-%d-%s" % (p["id"], f), "«%s»: повесить стойку для инструментов" % p.get("title"),
                       ["build", "what=toolrack-" + side, "cells=[[%d,%d,%d]]" % (x, y, z)], ok=r"placed [1-9]|already",
                       done=filled)
            return


def yard_projects(ctx, rt):
    """A wattle round each resident's yard, the gate before the hut's door (11.10: a village of fenced yards, as northern
    villages are), posted once the village has its benches; one at a time."""
    if ctx.stage() < 4 or not has_built(ctx, "benches"):
        return
    have = {str(p.get("for")): p for p in ctx.view.get("projects") or [] if p.get("kind") == "yard" and p.get("state") != "dropped"}
    if any(p.get("state") != "done" for p in have.values()):
        return
    for r in ctx.residents():
        if str(r) in have or not ctx.home(r):
            continue
        hp = hut_plan(ctx, r)
        door = plan_door(hp)
        if not hp or not hp.get("origin") or not hp.get("size") or not door.get("at"):
            continue
        x0, y0, z0 = hp["origin"]
        w, d = hp["size"][0], hp["size"][1]
        out = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(door.get("side"), (0, 1))
        gate = [door["at"][0] + 2 * out[0], door["at"][-1] + 2 * out[1]]
        title = "Плетень вокруг двора: %s" % ctx.name(r)

        def post(c, r=r, title=title, at=[x0 - 2, y0, z0 - 2], size=[w + 4, d + 4], gate=gate, around=hp.get("name")):
            pid = village.project_add(c.data, c.vid, r, "yard", title, "свой двор за плетнём, калитка у двери", 4,
                                      size=size, who=c.name(r), at=at, gate=gate, around=around, material="wattle")
            village.diary_add(c.data, c.id, "задумал: %s (заказ %s)" % (title, pid))
        yield Deed("yard-post-%d" % r, "задумать: %s" % title, fn=post, night=True)
        return


def growth(ctx, rt):
    """A project of GROWTH whose time has come and that nobody posted: the carpenter puts it on the board himself."""
    live = [p for p in ctx.view.get("projects") or [] if p.get("state") != "dropped"]
    have = {project_kind(p) for p in live} | {p.get("kind") for p in live}
    for key, kind, title, why, prio, ring, fill, test in GROWTH:
        if kind in have or ctx.done("project-" + key):
            continue
        try:
            ok = test(ctx)
        except Exception:   # noqa: BLE001
            ok = False
        if not ok:
            continue

        def post(c, key=key, kind=kind, title=title, why=why, prio=prio, ring=ring, fill=fill):
            pid = village.project_add(c.data, c.vid, c.id, kind, title, why, prio, ring=ring, fill=fill or None,
                                      who=c.name(c.id), growth=key)
            village.diary_add(c.data, c.id, "задумал постройку: %s — %s (заказ %s)" % (title, why, pid))
        yield Deed("growth-" + key, "задумать постройку: %s" % title, fn=post, night=True)
        return


DESIGN_WAIT = 20 * 60       # how long the routine waits for the builder's own plan of a building


def answered(rt, d):
    """The builder's agent had its turn after being asked and drew nothing: it keeps the building as it is (10.10 Тихон
    chose to finish the storehouse begun rather than redraw it) — no waiting out DESIGN_WAIT."""
    last = getattr(getattr(rt, "brain", None), "last", None) or {}
    # (an ask the hourly limit kept from the agent is no ask: the routine waits out DESIGN_WAIT and draws it itself)
    return bool(d.get("asked")) and d.get("told", True) is not False and (last.get("t") or 0) > d["asked"]


def plans_of(ctx, bid):
    """A bot's plans, where the mod reads them (Housing.cs PlansDir): beside its inbox."""
    try:
        bid = int(bid)
    except (TypeError, ValueError):
        return os.path.join(ctx.data, "claudebots", str(bid), "plans")
    e = (getattr(ctx, "entries", None) or {}).get(bid)
    if e is None:
        # (read plainly: a look without the residents' list — tests and dry looks count ctl.read_json)
        rows = jsonio.read(os.path.join(ctx.data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or []
        e = next((b for b in rows if isinstance(b, dict) and str(b.get("id")) == str(bid)), None) or {}
    inbox = e.get("in")
    if inbox:
        path = os.path.join(ctx.data, *str(inbox).split("/"))
        return os.path.join(os.path.dirname(path), "plans")
    return os.path.join(ctx.data, "claudebots", str(bid), "plans")


def plans_dir(ctx):
    return plans_of(ctx, ctx.id)


def designed_plan(ctx, rt, target, kind):
    """The plan the builder's agent drew for this building since it was asked: the newest <kind>-*.json in its plans
    made after the ask (its last draft is its choice); None when it drew none yet."""
    d = rt.st.get("design") or {}
    if d.get("for") != target or not d.get("asked"):
        return None
    folder = plans_dir(ctx)
    best, best_t = None, d["asked"] - 1
    try:
        for f in os.listdir(folder):
            if not (f.startswith(kind + "-") and f.endswith(".json")) or "-dismantle" in f or f[:-5] in (d.get("rejected") or []):
                continue
            t = os.path.getmtime(os.path.join(folder, f))
            if t > best_t:
                best, best_t = f[:-5], t
    except OSError:
        return None
    return best


def plan_need(plan):
    """What a plan takes, by thing without its turning (as macros.s_build counts it). A stock cell of a plan drawn before
    (its firewood piles) is a place for stock, not a material (planstock, 19.11)."""
    import planstock
    need = {}
    if plan.get("daub"):
        need["daubraw"] = 8 * len(plan["daub"])
    for c in plan.get("cells") or []:
        k = norm(c[3])
        if planstock.is_stock(c[3]):
            continue
        need[k] = need.get(k, 0) + 1
    if plan_door(plan).get("code"):
        k = norm(plan_door(plan)["code"])
        need[k] = need.get(k, 0) + 1
    if plan.get("bed"):
        need["bed-hay-head"] = need.get("bed-hay-head", 0) + 1
    return need


PLAN_FIXTURES = ("bed-", "door-")       # set after the cells (Housing.cs PlanSkill): no course of the building


def plan_pieces_carried(have, need):
    """Whether the bag ({thing without its turning: n}) holds a piece a plan's cells take (need: plan_need) — something
    its build can set now; not a door or bed alone (set once the walls stand), not daub (a coat over set walls)."""
    return any(have.get(k, 0) > 0 for k, v in (need or {}).items()
               if v > 0 and k != "daubraw" and not k.startswith(PLAN_FIXTURES))


def plan_low(plan):
    """{thing without its turning: (lowest y of its cells, first index)}: the order a plan's materials are needed in,
    as the mod sets it from the ground up — the foundation's first, the roof's last."""
    low = {}
    for i, c in enumerate(plan.get("cells") or []):
        if len(c) < 4 or not isinstance(c[3], str):
            continue
        k = norm(c[3])
        y = int(c[1])
        if k not in low or (y, i) < low[k]:
            low[k] = (y, i)
    return low


def build_batch(item, n):
    """How many of a building's missing piece are got together at a time before it is built on (25.11 Лука: not the whole
    plan's worth): a stack of makings — COBBLE_BATCH blocks (64 stones or planks' worth), 12 logs, 8 roofing, 8
    firewood, one door or bed; n when fewer are missing."""
    base = norm(item)
    if base.startswith(PLAN_FIXTURES):
        k = 1
    elif base.startswith("log-placed-"):
        k = 12
    elif base.startswith("slantedroofing") or base == "firewood":
        k = 8
    else:
        k = COBBLE_BATCH
    return max(1, min(k, int(n)))


def on_ridge(ctx, at):
    """Why a building's place will not do because it is up on a ridge the walk does not climb, or None (18.10: Твердислав
    drew Олеся's hut at 504798 129 514950 on Смоляной Бор's gravel ridge over the village at 116; «no path» to every
    cell, and the build was tried again and again)."""
    if not isinstance(at, list) or len(at) < 3:
        return None
    import ridge
    data = getattr(ctx, "data", None)
    try:
        c0 = ctx.center() if hasattr(ctx, "center") else None
        ref = ridge.ref_of(data, c0, ctx.home() if hasattr(ctx, "home") else None)
        if not ridge.high(data, at[0], at[2], ref, y=at[1]):
            return None
    except Exception:       # noqa: BLE001 — no snapshot of the land: no judgement
        return None
    c0 = c0 or at[::2]
    return ("наверху гряды (высота %d, деревня на %s) — туда не дойти пешком; начерти у деревни: construct … near=%d,%d"
            % (at[1], ref, c0[0], c0[-1]))


def check_design(ctx, rt, target, name):
    """What is wrong with the builder's plan, or None (10.10 Тихон drew the storehouse 5x4 by the fire, on the square's
    way, away from the one begun, with baskets in it): a building begun is redrawn on its own place; a new one keeps off
    the centre, the stores, the cellar, the other buildings; the storehouse comes empty."""
    plan = ctl.read_json(os.path.join(plans_dir(ctx), name + ".json"))
    if not plan or not plan.get("cells"):
        return "чертежа %s нет" % name
    xs = [c[0] for c in plan["cells"]]
    zs = [c[2] for c in plan["cells"]]
    box = [min(xs), min(zs), max(xs), max(zs)]
    up = on_ridge(ctx, plan.get("origin"))
    if up:
        return up
    rec = (rt.st.get("huts") or {}).get(str(target)) or {}
    if rec.get("at") and not rec.get("complete") and list(plan.get("origin") or [])[:3] != list(rec["at"])[:3] \
            and not on_ridge(ctx, rec["at"]):
        return "он уже начат у %s — начерти на том же месте: at=%s" % (" ".join(str(v) for v in rec["at"]), ",".join(str(v) for v in rec["at"]))
    c0 = ctx.center()
    civic = project_of(ctx, target) or {}
    if c0 and plan.get("kind") != "benches" and not civic.get("central"):
        dx = max(box[0] - c0[0], 0, c0[0] - box[2])
        dz = max(box[1] - c0[-1], 0, c0[-1] - box[3])
        if math.hypot(dx, dz) < 6:
            return "слишком близко к костру и площади (нужно не ближе 6 блоков от центра %s,%s)" % (c0[0], c0[-1])
    if civic.get("central") and c0 and math.dist([(box[0]+box[2])/2, (box[1]+box[3])/2], c0) > 18:
        return "общая столовая должна быть у площади: центр здания не дальше 18 блоков; дальний пустырь не подходит"
    if civic.get("furnishing") == "dining" and (not plan.get("tables") or len(plan.get("seats", [])) < civic.get("capacity", 8)):
        return "нужны столы, скамьи для жителей и гостей, проходы: construct shelter … furnishing=dining size=11,9"

    def touches(x, z, pad=1):
        return box[0] - pad <= x <= box[2] + pad and box[1] - pad <= z <= box[3] + pad
    for st in ctx.view["stores"]:
        if touches(st["pos"][0], st["pos"][-1], 2):
            return "встаёт на склад у %s" % " ".join(str(v) for v in st["pos"])
    claim = claim_over(ctx, plan["cells"])
    if claim:
        return claim
    boxes = (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    around = (project_of(ctx, target) or {}).get("around")
    for b in boxes:
        if str(b.get("owner")) == str(target) or (around and b.get("plan") == around):
            continue
        bx = b.get("box") or [0] * 6
        if not (box[2] + 1 < bx[0] or bx[3] < box[0] - 1 or box[3] + 1 < bx[2] or bx[5] < box[1] - 1):
            return "встаёт на постройку «%s»" % b.get("name")
    if target == "storehouse" and any(str(c[3]).startswith(("stationarybasket", "chest", "crate")) for c in plan["cells"]):
        return "склад сначала пустой: stores=none (ящики и сундуки поставим потом)"
    pr = project_of(ctx, target) or {}
    want_roof = pr.get("roof") or ("clay:red" if pr.get("kind") in ("smithy", "kilnshed") else None)
    if want_roof and want_roof.startswith("clay") and any("thatch" in str(c[3]) for c in plan["cells"]):
        return "крыша должна быть черепичной (roof=%s): над огнём солома загорится" % want_roof
    yards = door_yards(ctx, skip=rec.get("plan"))
    if around:
        yards = {k: v for k, v in yards.items() if k not in door_yards(ctx, only=around)}
    hit = next((yards[(c[0], c[2])] for c in plan["cells"] if (c[0], c[2]) in yards), None)
    if hit:
        return "загораживает вход в «%s» — у дверей нужно 4 блока свободного места; начерти в стороне" % hit
    if name in (rt.st.get("design-bad") or []):
        return "этот чертёж уже разбирали"
    # Planks take a saw (copper): a stone-age village cannot make what such a plan asks for (18.10 Смоляной Бор: the
    # builder drew a solid pine door and beams, the hut and the storehouse waited for planks for a whole day).
    parts = [str(c[3]) for c in plan["cells"]] + [str(plan_door(plan).get("code") or "")]   # the door is set apart
    sawn = sorted({norm(p) for p in parts if re.match(r"^(plank-|planks-|door-solid|door-sleek|supportbeam)", p)})
    if sawn and not any(ctx.has("saw", r) for r in ctx.residents()) and not ctx.count(r"^(plank-|supportbeam-)"):
        return ("в нём %s — это доски, а пилы в деревне нет (она медная): начерти с door=crude beams=none, без досок"
                % ", ".join(sawn[:4]))
    return None


def reject_design(c, target, name, why):
    """The plan turned down: the builder hears why and draws again (twice), then the routine draws it itself."""
    rt = c.rt
    d = rt.st.setdefault("design", {"for": target})
    d.setdefault("rejected", []).append(name)
    village.diary_add(c.data, c.id, "мой чертёж %s не годится: %s" % (name, why))
    if len(d["rejected"]) >= 3:
        d["asked"] = 0                       # no more asking: the routine's own draft
        return
    d["asked"] = time.time()
    rt.ask(None, important=True, text="Твой чертёж %s не годится: %s. Начерти заново (construct … dry=true), по-своему — форма, крыльцо, "
                 "высота, окна на твой вкус." % (name, why))


def adopt_design(c, target, kind, name):
    """The builder's plan becomes the one to build: its place, what it takes; a building begun by an older plan is
    built on by this one (the cells already there stay, what differs is replaced)."""
    plan = ctl.read_json(os.path.join(plans_dir(c), name + ".json"))
    if not plan:
        raise RuntimeError("нет чертежа " + name)
    at = plan.get("origin")
    rt = c.rt
    rt.st["hut"] = {"for": target, "at": at, "need": plan_need(plan), "plan": name, "checked": time.time(), "opts": "agent", "seed": 0}
    rt.set_flag("hut-at-%s" % target, at)
    rec = (rt.st.get("huts") or {}).get(str(target))
    if rec and not rec.get("complete"):
        rec.update(plan=name, at=at, lack=None)
    rt.st.setdefault("design", {})["took"] = name
    village.diary_add(c.data, c.id, "строю %s по своему чертежу %s (%s)" % (
        "склад" if target == "storehouse" else project_title(c, target) or "хижину для %s" % c.name(target), name,
        ", ".join(str(plan.get(k)) for k in ("shape", "porch", "windows") if plan.get(k)) or kind))


def ask_design(c, target, kind, near, what=None):
    """Queue a village building with the architect; ask the builder only for base/special legacy designs."""
    import archcompose
    if getattr(c, "vid", None) is not None and kind in archcompose.MASS_KINDS:
        import archwork
        handled, step = archwork.next_step(c, c.rt, target, kind, {"what": what or kind})
        if handled:
            if step and step.fn:
                step.fn(c)
            return
    rt = c.rt
    rt.st["design"] = {"for": target, "kind": kind, "asked": time.time()}
    spot = rt.flag("hut-at-%s" % target)
    begun = ((rt.st.get("huts") or {}).get(str(target)) or {})
    where = ("at=%d,%d,%d" % tuple(spot)) if isinstance(spot, list) and len(spot) == 3 else "near=%d,%d" % tuple(near)
    what = "склад деревни (stores=none: пустой, ящики и сундуки потом)" if target == "storehouse" else what or "хижину для %s" % c.name(target)
    others = []
    for f in sorted(os.listdir(plans_dir(c)))[-12:] if os.path.isdir(plans_dir(c)) else []:
        p = ctl.read_json(os.path.join(plans_dir(c), f)) or {}
        if p.get("kind") and not f.endswith("-dismantle.json"):
            others.append("%s: %s, крыльцо %s, окна %s" % (p.get("kind"), p.get("shape"), p.get("porch"), p.get("windows")))
    cen = c.hut_center(target if str(target).isdigit() else None) or near
    # What the kind is, so the agent draws the right thing and tells the others the truth (11.10 asked for a garden «pen»
    # it promised Ждана a roofed yard of 39 logs and 40 thatch; the pen is a wattle fence with a gate).
    p = project_of(c, target) or {}
    walls = {"wattle": " walls=wattle:sticks", "плетень": " walls=wattle:sticks"}.get(str(p.get("material") or ""), "")
    size = " size=%d,%d" % tuple(p["size"][:2]) if p.get("size") else ""
    if p.get("furnishing") == "dining":
        size += " furnishing=dining"
    if kind == "pen":
        how = ("Это загон или изгородь: забор по краю (без стен и крыши) и калитка; материал — %s. Нарисуй: construct pen %s "
               "face=%d,%d dry=true%s%s [doorside=n|s|e|w — где калитка]." % ("плетень из прутьев" if walls else "тёсаный забор из брёвен",
                                                                             where, cen[0], cen[-1], size, walls))
    elif kind in ("shelter", "smithy", "kilnshed", "stall"):
        roof = p.get("roof") or ("clay:red" if kind in ("smithy", "kilnshed") else "")
        how = ("Это навес на столбах: крыша без стен%s. Нарисуй: construct %s %s face=%d,%d dry=true%s%s [roofshape=gable|hip] "
               "[height=].%s" % (" (у кузни глухая задняя стена)" if kind == "smithy" else " (у лавки стойка спереди)" if kind == "stall" else "",
                                 kind, where, cen[0], cen[-1], size, " roof=" + roof if roof else "",
                                 " Крыша черепичная (roof=clay:red): над огнём солома загорится; черепицу лепит и обжигает гончар деревни (routine make shingle), "
                                 "скаты из неё складываешь ты." if roof.startswith("clay") else ""))
    else:
        how = ("Строй в стиле деревни (`стиль` покажет его). Нарисуй: construct %s %s face=%d,%d "
               "dry=true%s [roofshape=gable|hip|shed] [porch=yes] [height=] [windows=pairs|single|none] [lower=] [corners=] "
               "[door=crude]%s." % (kind, where, cen[0], cen[-1], size, " stores=none" if target == "storehouse" else ""))
    if kind != "pen":
        # The village's architect (village_architect.py, 17.11 the player's decision 7): a bigger thing may be asked of him —
        # he places it on the village's street and puts the plan on the board; this builder then builds that.
        pid = project_id(target)
        if getattr(c, "vid", None) is not None:
            # 17.11: in a village the architect draws, the resident does not (`construct` of a building turns
            # into a request to him anyway, macros._architect_instead).
            how = ("Постройки деревни чертит архитектор деревни, не ты: `архитектор %s'%s'` — он сам выберет место на улице, "
                   "нарисует и положит заказ с чертежом на доску; ответ придёт через несколько минут, тогда строй по нему."
                   % ("заказ=%d " % pid if pid is not None else "", what))
        else:
            how += (" Или попроси архитектора деревни: `архитектор %s'<что и для чего>'` — он сам выберет место на улице и "
                    "нарисует; ответ придёт через несколько минут." % ("заказ=%d " % pid if pid is not None else ""))
    if not any(c.has("saw", r) for r in c.residents()):
        how += (" Пилы в деревне нет — досок не будет: обязательно door=crude beams=none; печной трубы тоже не надо "
                "(chimney=none: её камень колют киркой).")
    rt.st["design"]["told"] = rt.ask(None, important=True, text="Пора строить %s. Придумай сам, каким он будет, — не повторяй "
                 "прошлые постройки (%s). %s Твой последний такой чертёж распорядок и построит (материалы соберёт сам); о "
                 "материалах говори по его итогу («нужно: …»).%s"
           % (what, "; ".join(dict.fromkeys(others)) or "их пока нет", how,
              " Он уже начат по чертежу %s: начерти на том же месте (%s) — стоящее останется, другое переложится." % (begun["plan"], where)
              if begun.get("plan") and not begun.get("complete") else ""))
    village.diary_add(c.data, c.id, "распорядок просит придумать %s" % what)


def store_spot(ctx, push=0):
    """Where the village's storehouse goes: by its first store, on the far side from the centre (the player, 10.10: a
    house for the stores in the middle of the village), further out when a draft came too near."""
    c = ctx.center()
    s0 = ctx.view["stores"][0]["pos"] if ctx.view["stores"] else [c[0], 0, c[1] + 8]
    dx, dz = s0[0] - c[0], s0[-1] - c[1]
    k = (8.0 + push) / max(1.0, math.hypot(dx, dz))
    return [int(s0[0] + dx * k), int(s0[-1] + dz * k)]


def build_site(what, h):
    """{"build", "at"} of the building a builder's want is for: what it is called and where it stands (its drawn plan's
    point, once it has one) — the neighbours and its own agent read it from the board (e142)."""
    at = (h or {}).get("at")
    return {"build": what, "at": at if isinstance(at, (list, tuple)) and len(at) >= 3 else None}


SITE_LEVEL_REST = 3600      # a levelling of a site stopped, failed or left by the builder: taken up again this long after


def site_level(ctx, rt, plan_name, title):
    """The site an architect's drawing asks to be levelled first (plan["prepare"]: village_architect.prep_site — cut into
    the hill and filled up to the floor's level, 23.11.2026 «Проба»: a store on a slope, its door two blocks over the
    ground; the admin: the architect may dig and level the land for his buildings). A village's work (levelwork): the
    builder begins it, whoever builds with him joins; no block is laid before it is done.
    None — nothing to level (or done): build; False — the levelling goes on or rests: wait; a Deed — begin or join it."""
    plan = ctl.read_json(os.path.join(plans_dir(ctx), str(plan_name) + ".json")) or {}
    prep = plan.get("prepare")
    if not (isinstance(prep, dict) and isinstance(prep.get("rect"), list) and len(prep["rect"]) == 4
            and isinstance(prep.get("y"), int) and not isinstance(prep.get("y"), bool)):
        return None
    import levelwork
    rect, y, tag = [int(v) for v in prep["rect"]], int(prep["y"]), "plan:%s" % plan_name
    js = [j for j in levelwork.jobs(ctx.data, ctx.vid) if j.get("why") == tag]
    last = js[-1] if js else None
    flag = "site-level-%s" % plan_name
    rested = time.time() - (rt.flag(flag, 0) or 0) >= SITE_LEVEL_REST

    def begin(c, r=rt):
        r.set_flag(flag, time.time())
        out = levelwork.start(c.data, c.id, {"rect": rect, "y": y, "fill": True}, by=tag)
        if str(out).startswith("нельзя"):
            raise RuntimeError(out)

    def join(c, r=rt, n=(last or {}).get("n")):
        r.set_flag(flag, time.time())
        out = levelwork.join(c.data, c.id, n)
        if str(out).startswith("нельзя"):
            raise RuntimeError(out)
    if last and last.get("state") == "done":
        return None
    if last and last.get("state") in levelwork.OPEN_STATES:
        if str(ctx.id) in (last.get("workers") or {}) or not rested or last.get("state") == "confirm"                 or len(last.get("workers") or {}) >= levelwork.MAX_WORKERS:
            return False                    # (the body is the levelling's, or it was let go a while ago: the building waits)
        return Deed("site-level-join-%s" % last["n"], "помочь выровнять место под %s" % title, fn=join)
    if not rested or (last and time.time() - (last.get("at") or 0) < SITE_LEVEL_REST):
        return False
    return Deed("site-level-%s" % plan_name, "выровнять место под %s: пол на %d" % (title, y), fn=begin)
