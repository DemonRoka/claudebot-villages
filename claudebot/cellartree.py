"""Погреб, сосуды и крынки для еды (25.10: «чтобы еда хранилась дольше, важно в первые шаги вписывать
создание погреба с горшками для пищи»).

The trees of a soul's `хочу` (skilltree.py) over what the routine already does — nothing here digs, forms or fires by
itself:

    погреб              the village's cellar by its store: routine.cellar_work (a place off a scan, plan cellar-1, the
                        shovel, the dig, mud bricks, the lining and the soil roof); done once it is lined (state
                        «vessels»), sealed later by «сосуд в погребе». A cellar begun by a resident gone or idle 3 h is
                        taken over (its plan copied to one's own plans).
    сосуд               a fired storage vessel (storagevessel, 36 clay by the game's recipe and the body's count —
                        Clay.cs: a lump per 25 voxels past the first slab): from the store, out of one's own kiln, or
                        formed and fired alone in a pit kiln (`kiln what=storagevessel`).
    сосуд в погребе     vessels the board writes in the cellar (`village store … cellar`): one set in a free corner
                        (`cellarput` / `build`), looked at in its cell and only then written (vesselwork.verify); two
                        in — the doorway shut with stone (`cellar close`).
    крынка              a fired crock (crock, 3 clay): crafttrees.ware — formed, fired four to a kiln.

The game (VSSurvivalMod 1.21, assets): a closed room ≤7×7×7 underground is a cellar — food in it keeps up to 4× longer
in summer (cellar.py); a storage vessel keeps grain 2× (×0.5) and vegetables a third longer (×0.75) again
(storagevessel.json spoilSpeedMulByFoodCat); a crock keeps a meal served into it ×0.85 open, ×0.1 sealed with rendered
fat or beeswax (×0.25 sealed with anything else in it; BlockCrock.GetContainingTransitionModifierPlaced).
"""
import json
import os
import re
import shutil
import time

import jsonio
from skilltree import Tree, Way, tree, _count, _routine
import crafttrees as C

VESSEL_FIRED = r"^storagevessel-[a-z]+-fired$"
VESSEL_RAW = r"^storagevessel-[a-z]+-raw$"
VESSEL_CLAY = 36            # (924 voxels − 64) / 25 → 35, and one more as the body counts (Clay.cs)
CROCK_CLAY = 3              # (99 − 64) / 25 → 2, and one more
IN_CELLAR = 2               # vessels before the doorway is shut (routine.cellar_work: two, or 4 h)
STALE = 3 * 3600            # a cellar no one has touched this long is anyone's to go on with
BATCH = 2                   # mud brick crafts gathered for at a time (4 bricks each: 8 dry grass, 4 clay, a soil)


def _cel(ctx):
    c = ctx.done("cellar") if getattr(ctx, "view", None) else None
    return c if isinstance(c, dict) else {}


def lined(ctx):
    """The cellar dug and lined (its vessels may go in), or shut."""
    return _cel(ctx).get("state") in ("vessels", "sealed")


def walled(ctx):
    """Words when the way to the cellar's lid is walled off (wall_before), else None: its stores are then no place for food."""
    for s in cellar_stores(ctx):
        seal, out = s.get("seal"), s.get("outside")
        if not seal or not (isinstance(out, list) and len(out) >= 3):
            continue
        sx, sz, ox, oz = int(seal[0][0]), int(seal[0][2]), int(out[0]), int(out[-1])
        steps = max(abs(ox - sx), abs(oz - sz))
        if not steps:
            continue
        words = wall_before(ctx.data, [c for c in seal if isinstance(c, list) and len(c) >= 3],
                            sx + round((ox - sx) / float(steps)), sz + round((oz - sz) / float(steps)))
        if words:
            return words
    return None


def cellar_stores(ctx):
    return [s for s in (ctx.view.get("stores") or []) if s.get("cellar")]


def finished(cel):
    """The cellar is dug and lined (its vessels may go in, its food may lie there): state «vessels» or «sealed». While it is
    dug or lined nothing is stored in it (15.11: «только еду, когда сам погреб будет достроен»)."""
    return isinstance(cel, dict) and cel.get("state") in ("vessels", "sealed")


def _entry(cel):
    """(x, z) of the way into the room: its door (a stair passage to a plank door), else the seal's first cell."""
    for key in ("door", "seal"):
        v = cel.get(key)
        if key == "door" and isinstance(v, list) and len(v) >= 3 and not isinstance(v[0], list):
            return int(v[0]), int(v[2])
        if key == "seal" and isinstance(v, list) and v and isinstance(v[0], list) and len(v[0]) >= 3:
            return int(v[0][0]), int(v[0][2])
    return None


def room_cells(cel):
    """[[x, y, z]] where a vessel may stand in the cellar's room: its four corners (`inside`) and the two middles of the sides
    off the way in (the room is 3×3 and the way in is its middle row or column — it is walked down, and the middle stays
    clear). 15.11: the corners alone held four vessels, 48 places; with the middles six."""
    inside = [[int(v) for v in c[:3]] for c in (cel or {}).get("inside") or [] if isinstance(c, list) and len(c) >= 3]
    if not inside:
        return []
    xs, zs = sorted({c[0] for c in inside}), sorted({c[2] for c in inside})
    out = list(inside)
    entry = _entry(cel)
    if len(xs) == 2 and len(zs) == 2 and xs[1] - xs[0] == 2 and zs[1] - zs[0] == 2 and entry:
        y = inside[0][1]
        xm, zm = xs[0] + 1, zs[0] + 1
        ex, ez = entry
        if zs[0] <= ez <= zs[1] and not xs[0] <= ex <= xs[1]:          # in along a row: that row is the way
            extra = [[xm, y, zs[0]], [xm, y, zs[1]]]
        elif xs[0] <= ex <= xs[1] and not zs[0] <= ez <= zs[1]:        # in along a column
            extra = [[xs[0], y, zm], [xs[1], y, zm]]
        else:
            extra = []
        out += [c for c in extra if c not in out]
    return out


def taken_cells(ctx):
    """{(x, y, z)} of the room's cells that hold a store of the board or a vessel the census sees."""
    taken = {tuple(int(v) for v in (s.get("pos") or [])[:3]) for s in ctx.view.get("stores") or [] if s.get("pos")}
    try:
        import stocks
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
        taken |= {tuple(int(v) for v in s["pos"][:3]) for s in a.get("stores") or []
                  if s.get("pos") and s.get("kind") == "storagevessel"}
    except Exception:      # noqa: BLE001
        pass
    return taken


def free_cells(ctx):
    """The room's cells with no vessel in them, the corners first."""
    taken = taken_cells(ctx)
    return [c for c in room_cells(_cel(ctx)) if tuple(c[:3]) not in taken]


def _plan(ctx, cel):
    import cellar
    p = os.path.join(cellar.plans_dir(ctx.data, ctx.id), (cel.get("plan") or "cellar-1") + ".json")
    return jsonio.read(p, {})


def _stale(ctx, cel):
    by = cel.get("by")
    if by is None or str(by) == str(ctx.id):
        return False
    try:
        if int(by) not in ctx.residents():
            return True
    except (TypeError, ValueError):
        return True
    return time.time() - float(cel.get("t") or 0) > STALE


def _take_over(ctx, cel):
    """The cellar's record made one's own (its plan file copied over): routine.cellar_work goes on only for its «by»."""
    import cellar
    import village
    name = (cel.get("plan") or "cellar-1") + ".json"
    src = os.path.join(cellar.plans_dir(ctx.data, cel.get("by")), name)
    dst_dir = cellar.plans_dir(ctx.data, ctx.id)
    if os.path.exists(src) and not os.path.exists(os.path.join(dst_dir, name)):
        os.makedirs(dst_dir, exist_ok=True)
        shutil.copyfile(src, os.path.join(dst_dir, name))
    new = dict(cel, by=ctx.id, t=round(time.time()))
    village.set_done(ctx.data, ctx.vid, "cellar", new, ctx.name(ctx.id), "погреб: дальше ведёт %s" % ctx.name(ctx.id))
    ctx.view.setdefault("done", {})["cellar"] = new
    return new


def _mine(ctx):
    """The cellar is one's own to work on (none yet, one's own, or taken over), else False."""
    cel = _cel(ctx)
    if not cel or str(cel.get("by")) == str(ctx.id):
        return True
    if _stale(ctx, cel):
        _take_over(ctx, cel)
        return True
    return False


def _leads(ctx):
    """_mine without the take-over: the cellar is none yet, one's own, or its leader's is stale (the step takes it over).
    The ways' `when` (15.11 «Проба» e127, Гостомысл: «обложить кирпичом» of the cellar bot 10 led gathered 16 dry grass,
    8 clay and 2 soil for him time and again — routine.cellar_work does nothing for one who does not lead it, nothing kept
    the kit (routine.cellar_need is the leader's), so `storeall`, the bag's room and the board's carry home put it back,
    and the tree took it again: clay-red ×5/×7 to the store and back)."""
    cel = _cel(ctx)
    return not cel or str(cel.get("by")) == str(ctx.id) or bool(_stale(ctx, cel))


def _led_by(ctx):
    """Words when a neighbour leads the cellar (the ways' `why`), else None."""
    cel = _cel(ctx)
    if _leads(ctx):
        return None
    try:
        who = ctx.name(int(cel.get("by")))
    except Exception:      # noqa: BLE001
        who = "сосед"
    return "погреб ведёт сосед (%s): копает и обкладывает он — помочь можно, отдав ему кирпич, глину, сухую траву" % who


def _cellar_step(ctx, rt, n):
    if not ctx.view.get("stores") or not _mine(ctx):
        return None
    return next(iter(_routine().cellar_work(ctx, rt)), None)


def _brick_needs(ctx, n):
    """Mud bricks still short: a batch's dry grass, clay and soil; with the bricks made, the roof's soil."""
    R = _routine()
    cel = _cel(ctx)
    short = R.cellar_bricks(cel) - _count(ctx, r"^" + re.escape(R.CELLAR_WALL))
    if short > 0:
        k = min(BATCH, -(-short // 4))
        return [("сухая трава", 8 * k), ("глина", 4 * k), ("земля", k)]
    soil = sum(int(v or 0) for k, v in (_plan(ctx, cel).get("materials") or {}).items() if str(k).startswith("soil-"))
    return [("земля", soil)] if soil else []


tree(Tree("погреб", ("погреб", "погреба", "подпол", "cellar", "холодный погреб"), "погреб деревни у склада (выкопан и обложен)",
          lambda c: 1 if lined(c) else 0,
          [Way("выкопать у склада", needs=[("лопата", 1)], step=_cellar_step,
               when=lambda c: _cel(c).get("state") in (None, "dig") and _leads(c), why=_led_by,
               words="погреб ведёт сосед, или нет склада деревни (сначала короб или сундук у огня), или места под погреб у склада не нашлось"),
           Way("обложить кирпичом", needs=_brick_needs, step=_cellar_step,
               when=lambda c: _cel(c).get("state") == "line" and _leads(c), why=_led_by,
               words="погреб ведёт сосед")], state=True))


# ---- сосуд: a storage vessel, fired alone ----

AWAY = 10                   # a pit kiln this far from the cellar's room at least: not dug inside it


def approach(ctx):
    """{(x, z)} of the way down to the cellar's doorway — kept clear of stores, stacks and heaps: the cells from its
    seal out to the outside spot, and a step round the one just before the seal (27.10 Железный Брод, the player in the
    game: «они перекрыли себе доступ к складу сундуком» — Лада's basket store at 512125 116 513831, the only way to the
    seal 512125 114–115 513832 and the cellar's vessel behind it). Empty with no cellar or no seal known."""
    return approach_of(_cel(ctx))


def approach_of(cel):
    """approach() of a cellar's record on the board (done «cellar»; a store's record carries seal and outside too)."""
    cel = cel if isinstance(cel, dict) else {}
    seal = [s for s in cel.get("seal") or [] if isinstance(s, list) and len(s) >= 3]
    if not seal:
        return set()
    sx, sz = int(seal[0][0]), int(seal[0][2])
    out = cel.get("outside")
    if isinstance(out, list) and len(out) >= 3:
        ox, oz = int(out[0]), int(out[-1])
    else:
        inside = cel.get("inside") or []
        if not inside:
            return set()
        mx = sum(c[0] for c in inside) / float(len(inside))
        mz = sum(c[2] for c in inside) / float(len(inside))
        ox = sx + (1 if sx > mx + 0.5 else -1 if sx < mx - 0.5 else 0) * 2
        oz = sz + (1 if sz > mz + 0.5 else -1 if sz < mz - 0.5 else 0) * 2
    steps = max(abs(ox - sx), abs(oz - sz))
    cells = set()
    for i in range(1, steps + 1):
        cells.add((sx + round((ox - sx) * i / float(steps)), sz + round((oz - sz) * i / float(steps))))
    if steps:
        fx, fz = sx + round((ox - sx) / float(steps)), sz + round((oz - sz) / float(steps))
        cells |= {(fx + dx, fz + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1)}
        cells.discard((sx, sz))
    return cells


def footprint(ctx):
    """{(x, z)} of the cells of the cellar's plan while it is being dug and lined (a pile of the yard on the ground over its
    wall's top is a «loose groundstorage» the lining cannot be laid under: 15.11 «Проба» Путята, «placed 12 of 52, 6 left»,
    three piles of sticks over the cells, the lining never finished). Empty once it is lined, or with no plan to read."""
    cel = _cel(ctx)
    if cel.get("state") not in ("dig", "line"):
        return set()
    try:
        import cellar
        by = cel.get("by") if cel.get("by") is not None else ctx.id
        plan = jsonio.read(os.path.join(cellar.plans_dir(ctx.data, by), (cel.get("plan") or "cellar-1") + ".json"), {})
    except (OSError, ValueError, TypeError):
        return set()
    return {(int(c[0]), int(c[2])) for c in plan.get("cells") or [] if isinstance(c, list) and len(c) >= 3}


def box_on_approach(ctx, box):
    """A box [x1, z1, x2, z2] (a stack's, a heap's, a pile's) over the cellar's way down, a step round, or on the cellar's
    own plan while it is not lined."""
    try:
        cells = approach(ctx)
    except Exception:      # noqa: BLE001
        cells = set()
    if any(box[0] - 1 <= x <= box[2] + 1 and box[1] - 1 <= z <= box[3] + 1 for x, z in cells):
        return True
    try:
        return any(box[0] <= x <= box[2] and box[1] <= z <= box[3] for x, z in footprint(ctx))
    except Exception:      # noqa: BLE001
        return False


def away_from_cellar(ctx, label="печь"):
    """A walk off the cellar when the body stands within AWAY of its room (the mod picks a kiln's pit within 6 m of the body,
    and the room — roofed, firm all round — suits it best: 25.10 «Железный Брод», Мирослав's «could not dig the pit at
    512125 113 513833», inside the shut cellar); None when far enough or there is no cellar."""
    import math
    inside = _cel(ctx).get("inside") or []
    me = ctx.pos() if hasattr(ctx, "pos") else None
    if not inside or not me:
        return None
    mx = sum(c[0] for c in inside) / float(len(inside))
    mz = sum(c[2] for c in inside) / float(len(inside))
    dx, dz = me[0] - mx, me[-1] - mz
    d = math.hypot(dx, dz)
    if d >= AWAY:
        return None
    if d < 0.5:
        dx, dz, d = 1.0, 0.0, 1.0
    x, z = mx + dx / d * (AWAY + 3), mz + dz / d * (AWAY + 3)
    return _routine().Deed("cellar-away", "отойти от погреба: %s не в нём" % label,
                           ["goto", "x=%d" % round(x), "z=%d" % round(z), "near=2"], quiet=True)


def _vessel_kiln(ctx, rt, n):
    if not _count(ctx, VESSEL_RAW):
        return None
    away = away_from_cellar(ctx, "ямная печь")
    if away is not None:
        return away
    return _routine().Deed("tree-kiln-vessel", "обжечь сырой сосуд в ямной печи", ["kiln", "fuel=firewood", "what=storagevessel"],
                           ok=r"burns", done=C._kiln_lit)


_VESSEL_BOTH = VESSEL_FIRED.replace("fired", "(raw|fired)")


def raw_waiting(ctx):
    """Raw storage vessels already formed and not fired, outside one's own bag: in the village's stores (the census) and
    in the neighbours' bags. 16.11 «Проба»: 18 raw ones in a vessel of Зарево's store, 31 in валундрагм's, two in Путята's
    bag — and the tree formed one more each time (its only way to a raw vessel was «слепить»; `storeall` and the bag's
    room put the formed one away, the next look formed again, and nothing fired them)."""
    R = _routine()
    try:
        stored = int(R.stored(ctx, VESSEL_RAW) or 0)
    except Exception:      # noqa: BLE001
        stored = 0
    try:
        mates = int(R.neighbours_count(ctx, VESSEL_RAW) or 0)
    except Exception:      # noqa: BLE001
        mates = 0
    return stored + mates


def _raw_none_waiting(ctx):
    return raw_waiting(ctx) == 0


tree(Tree("сырой сосуд", ("сырой сосуд",), "сырой сосуд для хранения", lambda c: _count(c, VESSEL_RAW),
          [Way("со склада", step=lambda c, rt, n: C._store_rx(c, VESSEL_RAW, n)),
           # a new one only while none formed waits for its kiln (in the stores or a neighbour's bag)
           Way("слепить", needs=lambda c, n: [("глина", VESSEL_CLAY * max(1, n))], step=C._form_step("storagevessel", "сосуд"),
               when=_raw_none_waiting, why=lambda c: "сырые сосуды уже слеплены (%d: на складе или у соседей) — их обжечь, "
                                                     "новый не лепить" % raw_waiting(c))],
          hidden=True))
tree(Tree("сосуд", ("сосуд", "сосуды", "сосуда", "кувшин", "кувшины", "кувшин-хранилище", "storagevessel"),
          "сосуд для хранения (обожжённый)", lambda c: _count(c, VESSEL_FIRED),
          [Way("со склада", step=lambda c, rt, n: C._store_rx(c, VESSEL_FIRED, n)),
           Way("из своей печи", needs=C._taking(_VESSEL_BOTH), step=C._take_step(_VESSEL_BOTH),
               when=lambda c: C.in_kilns(c, _VESSEL_BOTH) > 0),
           Way("слепить и обжечь", needs=lambda c, n: [("сырой сосуд", 1)] + C.KILN_NEEDS, step=_vessel_kiln,
               when=lambda c: C.in_kilns(c, _VESSEL_BOTH) == 0)]))


# ---- сосуд в погребе: set in a corner, looked at, written; two in — shut ----

def _put_step(ctx, rt, n):
    import vesselwork
    R = _routine()
    if rt is not None and rt.flag("vessel-pending"):
        return vesselwork.verify(ctx, rt)
    cel = _cel(ctx)
    fired, _ = ctx.best(VESSEL_FIRED)
    cell = next(iter(free_cells(ctx)), None)
    if not fired or not cell or not lined(ctx):
        return None
    if cel.get("state") == "sealed" and cel.get("seal"):
        argv = ["cellarput", fired, "cell=%d,%d,%d" % tuple(cell[:3])]
    else:
        argv = ["build", "what=" + fired, "cells=[[%d,%d,%d]]" % tuple(cell[:3])]
    # key «vessel-put»: Routine._release remembers the cell, the next look checks it there before the board writes it
    return R.Deed("vessel-put", "поставить сосуд в погреб", argv, ok=r"placed 1 of 1")


def unrecorded(ctx):
    """Corners of the cellar where the census sees a storage vessel the board does not write (25.10 «Железный Брод»:
    Велимир set one in by hand, `cellarput`, and shut the doorway — the vessel stood there, the village had no store in the
    cellar, and the food kept going to the full baskets)."""
    inside = room_cells(_cel(ctx))
    if not inside:
        return []
    try:
        import stocks
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
    except Exception:      # noqa: BLE001
        return []
    seen = {tuple(s["pos"][:3]) for s in a.get("stores") or [] if s.get("pos") and s.get("kind") == "storagevessel"}
    board = {tuple(s.get("pos") or [])[:3] for s in ctx.view.get("stores") or []}
    return [c[:3] for c in inside if tuple(c[:3]) in seen and tuple(c[:3]) not in board]


def _record_step(ctx, rt, n):
    """The vessel looked at in its corner (`inspect`) and only then written on the board as the cellar's store
    (vesselwork.verify, as after one's own `vessel-put`)."""
    import vesselwork
    cells = unrecorded(ctx)
    if rt is None or not cells:
        return None
    if not rt.flag("vessel-pending"):
        cel = _cel(ctx)
        extra = {k: cel[k] for k in ("seal", "outside") if k in cel}
        extra["cellar"] = True
        rt.set_flag("vessel-pending", {"cell": list(cells[0]), "extra": extra})
    return vesselwork.verify(ctx, rt)


def seal_open(ctx, cel=None):
    """True when the board says the cellar is shut but a fresh census of its village box sees its seal gone (16.11
    «Проба» Зарево: the mud bricks of Забава's seal were broken out and lost; every chain after «dug 0 of 2, got nothing» went
    in and out and its «put the lid back» was skipped «ran out of mudbrick-dark» — the cellar stood open, the board
    «sealed»). None when not known (no fresh box over it)."""
    cel = _cel(ctx) if cel is None else cel
    seal = [c for c in (cel or {}).get("seal") or [] if isinstance(c, list) and len(c) >= 4]
    if (cel or {}).get("state") != "sealed" or not seal:
        return False
    try:
        import halfbuilt
        # (a census older than the last shut says nothing of it: 16.11 21:18 Путята laid the seal, the box's scan of 21:17
        # still showed air, and «закрыть погреб» went again every 2 s till the next scan)
        boxes = [x for x in halfbuilt.census(ctx.data) if float(x.get("scanned") or 0) > float((cel or {}).get("t") or 0)]
        laid, covered = halfbuilt.census_look({tuple(int(v) for v in c[:3]): str(c[3]) for c in seal}, boxes, strict=True)
    except Exception:      # noqa: BLE001
        return None
    if covered < len(seal):
        return None
    return len(laid) < len(seal)


def _seal_step(ctx, rt, n):
    """The doorway shut with stone from outside (`cellar close`): a room open to the air is no cellar. Its bricks made first
    when the bag has too few (a lost seal: seal_open)."""
    import village
    cel = _cel(ctx)
    # A lid found off is anyone's to lay again, not only the cellar's leader's (19.11 «Проба» e232: the occupation «погреб»
    # of a neighbour stood idle — «закрыть погреб» was the leader's alone); it is never laid on someone inside (ifClear).
    if not (seal_open(ctx, cel) or _mine(ctx)):
        return None
    R = _routine()
    if not cel.get("door") and (_count(ctx, DOOR_RX) or saw_at_hand(ctx)):
        # a saw in the village: shut with a plank door from the start, not blocks (door_deeds; 16.11)
        d = next(iter(door_deeds(ctx, rt)), None)
        if d is not None:
            return d
    seal = [c for c in cel.get("seal") or [] if isinstance(c, list) and len(c) >= 4]
    wall = str(seal[0][3]) if seal else R.CELLAR_WALL
    short = len(seal) - _count(ctx, r"^" + re.escape(wall) + r"$")
    if short > 0 and seal_open(ctx, cel):              # (a lost seal: its bricks made anew; the first shut — as before)
        if wall == R.CELLAR_WALL:
            # 8 dry grass, 4 clay and a soil make 4 (routine.cellar_work's lining)
            if (_count(ctx, r"^drygrass$") >= 8 and _count(ctx, R.clay_ok(ctx)) >= 4
                    and _count(ctx, r"^soil-.*-none$") >= 1):
                return R.Deed("cellar-seal-bricks", "кирпич на заслонку погреба ×4", ["craft", "what=" + wall, "n=4"],
                              ok=r"crafted [1-9]")
            if _count(ctx, R.clay_ok(ctx)) < 4:
                return R.from_store(ctx, "clay", 8) or R.gather(ctx, "clay", 8)
            if _count(ctx, r"^drygrass$") < 8:
                return R.from_store(ctx, "drygrass", 8) or R.gather(ctx, "drygrass", 8)
            return R.from_store(ctx, "soil-", 1) or R.gather_land(ctx, "soil-low-none", 1)
        return R.store_exact(ctx, wall, short)

    def shut(r, c, msg, cel=cel):
        village.set_done(c.data, c.vid, "cellar", dict(cel, state="sealed", t=round(time.time())), c.name(c.id),
                         "погреб закрыт: внутри прохладно")
    return R.Deed("cellar-seal", "закрыть погреб заслонкой", ["cellar", "close"], ok=R.HUT_DONE, done=shut)


def _in_cellar(ctx):
    return sum(1 for s in cellar_stores(ctx) if (s.get("kind") or "") == "storagevessel")


def _have_in(ctx):
    """Vessels in the cellar once it is shut (open, it keeps nothing cool yet — a lost seal too: seal_open)."""
    return _in_cellar(ctx) if _cel(ctx).get("state") == "sealed" and not seal_open(ctx) else 0


def _free_corner(ctx):
    return bool(free_cells(ctx))


def _to_shut(ctx):
    """Open with a vessel in: shut it, unless another fired one is carried for a free corner (two before shutting)."""
    k = _in_cellar(ctx)
    if k >= 1 and seal_open(ctx):
        return True                         # shut once, its seal lost since: shut again
    return _cel(ctx).get("state") == "vessels" and k >= 1 and (k >= IN_CELLAR or not _count(ctx, VESSEL_FIRED)
                                                                 or not _free_corner(ctx))


tree(Tree("сосуд в погребе", ("сосуд в погребе", "сосуды в погребе", "сосуд в погреб", "сосуды в погреб", "кувшин в погреб",
                              "кувшины в погреб", "погреб с сосудами"),
          "сосуды для еды в закрытом погребе", _have_in,
          [Way("записать сосуд", step=_record_step, when=lambda c: bool(unrecorded(c))),
           Way("закрыть погреб", step=_seal_step, when=_to_shut),
           Way("поставить в погреб", needs=lambda c, n: [("погреб", 1), ("сосуд", 1)], step=_put_step,
               when=lambda c: not _to_shut(c) and (not _cel(c) or _free_corner(c)), words="в погребе все углы заняты")]))


# ---- крынка: four to a kiln (crafttrees.QUARTER) ----

C.ware("крынка", ("крынка", "крынки", "крынку", "крынок", "crock"), "крынка", r"^crock-[a-z]+-fired$", "crock", CROCK_CLAY,
       raw_words=("сырая крынка",))


# ---- for lifetree (PROVIDERS): a vessel in the cellar the board does not know — written by the one at hand ----

IMP_RECORD = 7.2            # a look and a line: above one's occupation (7), below sleep (8)
NEAR_RECORD = 48


def nodes(ctx, rt):
    """(importance, Deed) — the cellar's vessel the census sees and the board does not write: looked at and written by
    whoever is within NEAR_RECORD of it (two at once write the same store: village.add_store keeps one per place)."""
    import math
    try:
        yield from open_lid_nodes(ctx, rt)
    except Exception:      # noqa: BLE001 — no census, no board: the rest as before
        pass
    cells = unrecorded(ctx)
    if not cells or rt is None:
        return
    me = ctx.pos() if hasattr(ctx, "pos") else None
    if not me or math.dist([me[0], me[-1]], [cells[0][0], cells[0][2]]) > NEAR_RECORD:
        return
    d = _record_step(ctx, rt, 1)
    if d is not None:
        yield IMP_RECORD, d
    for d in door_deeds(ctx, rt):
        yield IMP_DOOR, d


def open_lid_nodes(ctx, rt):
    """(importance, Deed) — the cellar's lid found off by a fresh census (seal_open): laid again by whoever is within NEAR_LID
    of it, its mud bricks made first when the bag has too few (_seal_step; never on anyone inside — Seq ifClear). A mud
    brick drops itself only 85 % of the time (the game's mudbrick.json: quantity avg 0.85), so a visit's dig and lid back
    loses one now and then: 19.11 «Проба» Зарево the lid stood open after «dug 1 of 2 … got nothing», a resident walked
    down, and the one who shut it after him walled him in."""
    import math
    cel = _cel(ctx)
    seal = [c for c in cel.get("seal") or [] if isinstance(c, list) and len(c) >= 3]
    if rt is None or not seal or not seal_open(ctx, cel):
        return
    me = ctx.pos() if hasattr(ctx, "pos") else None
    if not me or math.dist([me[0], me[-1]], [seal[0][0], seal[0][2]]) > NEAR_LID:
        return
    d = _seal_step(ctx, rt, 1)
    if d is not None:
        yield IMP_DOOR, d


NEAR_LID = 24


# ---- a plank door instead of the block seal (16.11: «Пока нет нормальных дверей — ставим блоки; как только
# появляется пила и можно сделать дверь, что не будет пропускать свет — ставим её») ----
# The game (docs/game-facts.md «Двери погреба»): a door counts as a wall of a room only when `airtight` (door.json:
# door-crude and the ruined ones are not); a closed door's sides keep the light out; a wooden one is a non-cooling face
# (−0,5 × non-cooling/cooling faces of the cellar's factor: two of ~40 faces — about 2 %). The plank door (door-solid-*,
# 6 planks) needs planks, the planks a saw. The windowed and the gate kinds are not for a cellar.

DOOR_RX = r"^door-solid-[a-z]+$"
IMP_DOOR = 4.0              # a chore of the cellar's own: under one's occupation (7)
SIDES = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}


def saw_at_hand(ctx):
    """A saw the village can get at: carried, in its stores, or in a neighbour's bag."""
    if _count(ctx, r"^saw-"):
        return True
    try:
        import skilltree
        if skilltree._stored(ctx, "saw-"):
            return True
    except Exception:      # noqa: BLE001
        pass
    try:
        return any(ctx.best(r"^saw-", r)[0] for r in ctx.residents() if r != ctx.id)
    except Exception:      # noqa: BLE001
        return False


def door_cells(cel):
    """(at, stand) of the door in the seal's doorway: its lower cell and where one stands before it outside, or None."""
    seal = sorted([[int(v) for v in c[:3]] for c in (cel or {}).get("seal") or [] if isinstance(c, list) and len(c) >= 3],
                  key=lambda c: c[1])
    side = SIDES.get(str((cel or {}).get("side") or ""))
    if len(seal) != 2 or seal[0][::2] != seal[1][::2] or seal[1][1] != seal[0][1] + 1 or not side:
        return None                     # (a door is two high: only a doorway of two cells one over the other)
    at = seal[0]
    return at, [at[0] + 2 * side[0], at[1], at[2] + 2 * side[1]]


def _door_get(ctx, rt):
    """The deed bringing a plank door into the bag (the store's, else made of planks, else the planks sawn), None when it
    is there; False when none is to be had now."""
    if _count(ctx, DOOR_RX):
        return None
    R = _routine()
    try:
        import skilltree
        held = skilltree._stored(ctx, "door-solid-")
    except Exception:      # noqa: BLE001
        held = {}
    for code in held:
        d = R.store_exact(ctx, code, 1)
        if d is not None:
            return d
    code, n = ctx.best(r"^plank-[a-z]+$")
    if code and n >= 6:
        return R.Deed("cellar-door-make", "сделать дощатую дверь для погреба", ["craft", "what=door-solid-" + code.split("-")[1],
                                                                              "n=1"], ok=r"crafted [1-9]")
    if not saw_at_hand(ctx):
        return False
    import skilltree
    return next(iter(skilltree.run(ctx, rt, "доски", 6)), None) or False


def door_deeds(ctx, rt):
    """The cellar's builder (or the one who took it over) hangs a plank door in place of the block seal once a saw is at
    hand: the door got, the seal's blocks taken out (into the bag), the door hung from outside, the board told «дверь»."""
    cel = _cel(ctx)
    if rt is None or not cel or cel.get("door") or cel.get("state") not in ("vessels", "sealed") or not _leads(ctx):
        return
    cells = door_cells(cel)
    if cells is None:
        return
    st = rt.st.setdefault("flags", {}).get("cellar-door") or {}
    if float(st.get("next") or 0) > time.time():
        return
    stage = st.get("stage") or "get"
    if stage == "get":
        d = _door_get(ctx, rt)
        if d is False:
            return                      # no saw in the village: the blocks stay
        if d is not None:
            yield d
            return
        stage = "open"
    at, stand = cells
    seal = [c for c in cel.get("seal") or [] if isinstance(c, list) and len(c) >= 3]

    def put(r, c, msg=None, **kv):
        s = dict((r.st.setdefault("flags", {}).get("cellar-door") or {}), **kv)
        r.st["flags"]["cellar-door"] = s

    if stage == "open":
        _mine(ctx)                      # (a stale record taken over first)
        yield _routine().Deed("cellar-door-open", "вынуть заслонку погреба — на её место дверь",
                              ["dig", "cells=" + json.dumps([c[:3] for c in seal], separators=(",", ":")), "pickup=true"],
                              ok=r"dug \d|nothing|got nothing", done=lambda r, c, msg: put(r, c, stage="hang"),
                              fail=lambda r, c, msg: put(r, c, next=time.time() + 900))
        return
    code, _n = ctx.best(DOOR_RX)
    if not code:
        put(rt, ctx, stage="get")
        return
    import cellar
    name = (cel.get("plan") or "cellar") + "-door"
    path = os.path.join(cellar.plans_dir(ctx.data, ctx.id), name + ".json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"kind": "cellardoor", "name": name, "cells": [],
                   "door": {"at": at, "code": code, "stand": stand, "side": cel.get("side")}}, f, ensure_ascii=False)

    def hung(r, c, msg, cel=cel, at=at, seal=seal):
        if not re.search(r"door: (placed|already)", msg or ""):
            put(r, c, next=time.time() + 600)
            return
        import village
        new = dict(cel, door=at, oldSeal=seal, seal=[], t=round(time.time()))
        village.set_done(c.data, c.vid, "cellar", new, c.name(c.id), "погреб: дощатая дверь вместо заслонки — плотная, свет не пускает")
        for s0 in c.view.get("stores") or []:
            if s0.get("cellar") or s0.get("seal"):
                village.add_store(c.data, s0.get("bot") or c.id, c.name(c.id), s0["pos"], s0.get("holds") or "",
                                  s0.get("kind") or "", place=c.vid, seal=[], cellar=True)
        r.st["flags"].pop("cellar-door", None)
        village.diary_add(c.data, c.id, "повесил(а) дощатую дверь в погреб вместо заслонки из кирпича")
    yield _routine().Deed("cellar-door-hang", "навесить дощатую дверь в погреб", ["build", "plan=" + name],
                          ok=r"door: (placed|already)", done=hung, fail=lambda r, c, msg: put(r, c, next=time.time() + 600))


def wall_before(data, seal, fx, fz):
    """Words when the cell right before the seal (fx, fz: the only way in) holds a solid block that is no soft ground, else None
    (13.11 «Проба» e63: the elder put two cobblestone-granite blocks at 48755 110 and 111 before the cellar's doorway, 21:57,
    with a door of his; every putaway and restock down there ended «could not get to see the storagevessel», «dug 0 of 2»,
    one grain at a time). By the mod's terrain snapshot; none for that column: None."""
    try:
        import terrain
        import storeput
        col = terrain.load(data, fx // terrain.CS, fz // terrain.CS)
        if col is None:
            return None
        ys = sorted({int(c[1]) for c in seal})
        codes = [(y, col.code(fx, y, fz) or "air") for y in ys]
    except Exception:      # noqa: BLE001
        return None
    solid = [(y, c) for y, c in codes if c != "air" and not c.startswith(storeput.SOFT)
             and not c.startswith(("water", "lava"))]
    # A step of one block can be got over; a wall as high as the doorway (or the head's cell) cannot.
    if not solid or (len(solid) < len(codes) and solid[-1][0] != ys[-1]):
        return None
    y, c = solid[-1]
    return ("вход в погреб загорожен: перед заслонкой у %d %d %d стоит %s (поставил игрок или житель) — к заслонке не подойти, "
            "погреб сейчас закрыт; разобрать (dig cells=[[%d,%d,%d]]) можно, если это не чужая постройка, либо спроси того, кто "
            "его поставил; пока вещи — в обычные склады" % (fx, y, fz, c, fx, y, fz))
