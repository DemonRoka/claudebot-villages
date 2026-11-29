"""Поленница у склада: дрова — стопками на землю, а не под ноги (27.10 «Железный Брод»: «на полу у костра лежит
целая куча рубленой древесины, которую забыли или выбросили; её лучше выкладывать в стопку на полу на будущее, а не
выбрасывать»). Улики: агенты жителей бросали поленья приказом `drop` — Забава «положила у погреба на землю десять своих
поленьев», Ратмир по одному 18, Тихомир 32 + 20 + 6 и 7 брёвен; дуб — Мирослав 15 + 5, Велимир по одному; распорядок
(tidy) ронял дрова сверх восьми. Выброшенное лежит предметами и пропадает.

Как игрок: дрова кладут Shift-ом стопкой на землю (GroundStorable Stacking, 32 в клетке; мод `lay what=firewood`), одним
слоем — кучу на куче игра снимает при перезапуске (docs/game-facts.md). Поленница — W×D клеток рядом со штабелем брёвен
(woodstack.py) или со складом: место ищет приказ `site`, не на площади у огня, не на постройке, не у склада вплотную и не
на пути к погребу (cellartree.box_on_approach); запись на доске деревни — done «woodpile» (угол, размер). Лежащее в ней
перепись видит кучами (kind «pile»): это запас деревни — routine.stored, restock/take, деревце «дрова» «со склада».

    instead_of_drop(order)   ctl: `drop` дров или брёвен → укладка (поленница, склад, штабель); Refused — нельзя, почему
    shed_steps(ctx, code, n) macros.shed: шаги укладки вместо `drop`, [] — некуда
    spots(ctx)               места под дрова в постройках деревни (дровяник: planstock) — их заполняют первыми
    put_deed(ctx, rt, n)     дело распорядка: n дров из сумки — в поленницу (место — сначала)
    nodes(ctx, rt)           lifetree: тесная сумка — дрова в поленницу; лежащие у огня и склада дрова и брёвна — подобрать
"""
import geom
import json
import jsonio
import math
import re
import time

KEY = "woodpile"
W, D = 4, 2                 # eight piles of 32 — 256 firewood, one layer (a pile on a pile falls at a restart)
# Woodpiles a village keeps by its store: another when the ones there are full and firewood has nowhere to go (31.10
# Железный Брод №22: the one woodpile full at 256, the firewood stayed in the bags — 24 in Мирослав's hand — and his
# scouting stood «девать некуда»); «woodpile», then «woodpile-2», «woodpile-3» (as woodstack's stacks).
MAX_PILES = 3
PER_CELL = 32               # firewood.json GroundStorable Stacking, stackingCapacity 32 (ProductionWorkshop: «32-firewood pile»)
KEEP = 8                    # firewood a resident keeps for its own fire when it lays the rest (routine.tidy's eight)
TIGHT = 15                  # places taken of 16: the bag is tight
NEAR = 48                   # the body this near the place takes a chore of the woodpile (not walked to from the forest)
SWEEP_R = 20                # loose firewood and logs this near the centre or the store are the village's to pick up
SWEEP_PICK = 3              # the pickup's reach round the spot (the mod takes from a pile when nothing lies loose: kept small)
GUARD_R = 5                 # no sweep this near a pile kept on purpose (the woodpile, a full pile, a pit's)
SWEPT_FRESH = 900           # after a sweep the firewood picked up goes onto the woodpile, whatever the bag
AGAIN = 1200                # a deed that failed: not again for so long
SITE_AGAIN = 1800
IMP_TIGHT = 7.55            # the bag all but full: above one's occupation (7), as the compost's
IMP_CHORE = 7.1             # a short chore by the place (claim for the sweep)
FIREWOOD = re.compile(r"^firewood$")
LOG = re.compile(r"^log(-placed(-[a-z]+(-[a-z]+)?)?)?$")
LAID = r"placed [1-9]|were there already|only \d+ of \d+ at"


class Refused(Exception):
    """Not laid and not dropped: the words why."""


# ---- where ----

def record(ctx):
    rec = ctx.done(KEY) if hasattr(ctx, "done") and getattr(ctx, "view", None) is not None else None
    return rec if isinstance(rec, dict) and isinstance(rec.get("at"), list) and not _left(ctx, rec) else None


def _left(ctx, rec):
    """A woodpile set by a centre of before, far off the village's centre of now (11.11 «Проба» валундрагм: the centre
    moved 450 m, and Ярополк carried 18 firewood to the old woodpile): no woodpile of the village — a new one by the store."""
    try:
        import woodstack
        return woodstack.far(ctx, rec)
    except Exception:      # noqa: BLE001
        return False


def _ours(key):
    return key == KEY or bool(re.match(r"^%s-\d+$" % KEY, str(key)))


SPOT_STATES = ("build", "done")


def spots(ctx):
    """[(key, rec)] of the places for firewood in the village's buildings (planstock: a woodshed's floor left for it, 19.11
    the player — the firewood is the village's stock, the building only says «сюда складывать дрова»): rec {"at", "cells",
    "name", "hint", "spot": True}, key «shed-<order>». They are filled first, before the woodpiles by the store."""
    import os
    import planstock
    view = getattr(ctx, "view", None)
    out = []
    for p in (view.get("projects") if isinstance(view, dict) else None) or []:
        if p.get("state") not in SPOT_STATES or not p.get("plan"):
            continue
        plan = None
        for who in (p.get("planBot"), p.get("builder")):
            if who is None:
                continue
            plan = jsonio.read(os.path.join(ctx.data, "claudebots", str(who), "plans", p["plan"] + ".json"))
            if plan is not None:
                break
        sp = planstock.spots_of(plan, "firewood") if plan else []
        if sp:
            out.append(("shed-%s" % p.get("id"), {"at": sp[0]["at"], "cells": [s["at"][:3] for s in sp], "spot": True,
                                                   "name": p.get("title") or p.get("kind"), "hint": sp[0].get("hint")}))
    return out


def records(ctx):
    """[(key, rec)] of the village's places for firewood: the buildings' (spots) first, then its woodpiles — the first
    (done «woodpile»), then «woodpile-2», … ."""
    out = []
    try:
        out += spots(ctx)
    except Exception:      # noqa: BLE001 — a view without projects: the woodpiles alone
        pass
    first = record(ctx)
    if first:
        out.append((KEY, first))
    view = getattr(ctx, "view", None)
    done = view.get("done") if isinstance(view, dict) else None
    for k in sorted(done if isinstance(done, dict) else {}, key=lambda k: (len(k), k)):
        if k != KEY and _ours(k):
            rec = ctx.done(k)
            if isinstance(rec, dict) and isinstance(rec.get("at"), list) and not _left(ctx, rec):
                out.append((k, rec))
    return out


def next_key(ctx):
    """The board's key of a new woodpile, None when the village has MAX_PILES."""
    have = {k for k, r in records(ctx) if not r.get("spot")}
    if len(have) >= MAX_PILES:
        return None
    if KEY not in have:
        return KEY
    return next("%s-%d" % (KEY, i) for i in range(2, MAX_PILES + 2) if "%s-%d" % (KEY, i) not in have)


def cells(rec):
    if rec.get("cells"):                    # (a building's places for firewood: spots)
        return [[int(v) for v in c[:3]] for c in rec["cells"]]
    x0, y0, z0 = [int(v) for v in rec["at"][:3]]
    return [[x0 + x, y0, z0 + z] for z in range(rec.get("d", D)) for x in range(rec.get("w", W))]


def box(rec):
    if rec.get("cells"):
        cs = cells(rec)
        return [min(c[0] for c in cs), min(c[2] for c in cs), max(c[0] for c in cs), max(c[2] for c in cs)]
    x0, z0 = int(rec["at"][0]), int(rec["at"][2])
    return [x0, z0, x0 + rec.get("w", W) - 1, z0 + rec.get("d", D) - 1]


def census_area(ctx):
    """The census area of the place, None when the census is old or has not seen it."""
    try:
        import stocks
        c = stocks.census(ctx.data)
    except Exception:      # noqa: BLE001
        return None
    if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
        return None
    key = ("village-%s" % ctx.vid) if ctx.vid is not None else "base"
    return next((a for a in c.get("areas") or [] if a.get("key") == key), None)


def fill(area, rec):
    """{(x, y, z): (firewood, other things)} of the woodpile's cells the census sees as piles — a lay newer than the
    census by what it laid (rec «laid», _note: the census is a minute behind, and one firewood at a time came again
    within seconds, 27.10)."""
    want = {tuple(c) for c in cells(rec)}
    out = {}
    for s in (area or {}).get("stores") or []:
        p = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if p in want:
            items = s.get("items") or {}
            fw = sum(int(n) for c, n in items.items() if str(c).split(":")[-1] == "firewood")
            out[p] = (fw, sum(int(n) for n in items.values()) - fw)
    seen = float((area or {}).get("t") or 0)
    for key, (n, t) in (rec.get("laid") or {}).items():
        p = tuple(int(v) for v in key.split(","))
        if p in want and float(t) > seen:
            out[p] = (max(int(n), out.get(p, (0, 0))[0]), out.get(p, (0, 0))[1])
    return out


def targets(steps):
    """{"x,y,z": firewood the pile holds once the lay orders are done}."""
    out = {}
    for s in steps:
        for c in s.get("cells") or []:
            out["%d,%d,%d" % tuple(c[:3])] = int(s.get("n") or PER_CELL)
    return out


def _note(c, laid):
    """The lay's piles on the woodpile's record, with the time (fill: until the census sees them)."""
    import village
    now = round(time.time())

    def change(b):
        for key, rec in village._place(b, c.vid).setdefault("done", {}).items():
            if not _ours(key) or not isinstance(rec, dict) or not isinstance(rec.get("at"), list):
                continue
            mine = {"%d,%d,%d" % tuple(q[:3]) for q in cells(rec)}
            got = {k: n for k, n in laid.items() if k in mine}
            if not got:
                continue                    # (another woodpile's piles)
            old = {k: v for k, v in (rec.get("laid") or {}).items() if now - float(v[1]) < 600}
            old.update({k: [n, now] for k, n in got.items()})
            rec["laid"] = old
        return None
    try:
        village._change(c.data, change)
    except Exception:      # noqa: BLE001
        pass


def count(ctx, area=None):
    """Firewood lying in the woodpiles by the census (0 with none)."""
    recs = records(ctx)
    if not recs:
        return 0
    area = area if area is not None else census_area(ctx)
    return sum(fw for _k, rec in recs for fw, _o in fill(area, rec).values())


def room(ctx, area=None):
    """Firewood the woodpiles take still (a cell with another thing's pile takes none), None when there is none yet."""
    recs = records(ctx)
    if not recs:
        return None
    area = area if area is not None else census_area(ctx)
    left = 0
    for _k, rec in recs:
        have = fill(area, rec)
        for c in cells(rec):
            fw, other = have.get(tuple(c), (0, 0))
            if not other:
                left += max(0, PER_CELL - fw)
    return left


def line(ctx):
    area = census_area(ctx)
    return "; ".join("%s (%d %d %d): дров %d из %d" % (
        (("«%s» — %s" % (rec.get("name"), rec.get("hint") or "место под дрова")) if rec.get("spot") else "поленница у склада",)
        + tuple(rec["at"][:3]) + (sum(fw for fw, _o in fill(area, rec).values()), len(cells(rec)) * PER_CELL))
        for _k, rec in records(ctx))


def near_of(ctx):
    """Where the woodpile goes: by the log stack, else by the first store, else by the centre — [x, y|None, z]."""
    try:
        import woodstack
        st = next((rec for _k, rec in woodstack.records(ctx)), None)     # (the first by the centre of now)
    except Exception:      # noqa: BLE001
        st = None
    if st:
        return [int(st["at"][0]) + st.get("w", 4) // 2, int(st["at"][1]), int(st["at"][2]) + st.get("d", 3) // 2]
    stores = [s for s in (ctx.view.get("stores") or []) if s.get("pos") and not _left(ctx, {"at": s["pos"]})]
    if stores:
        return list(stores[0]["pos"][:3])
    c = ctx.center()
    return [c[0], None, c[-1]] if c else None


def _overlaps(b, other, margin=1):
    return not (b[2] + margin < min(other[0], other[2]) or max(other[0], other[2]) < b[0] - margin
                or b[3] + margin < min(other[1], other[3]) or max(other[1], other[3]) < b[1] - margin)


def pick_site(ctx, msg, near):
    """Of the places `site` offers (a margin of one round each), the first by the stack or the store that is not up on a
    ridge, not on the square, not on a building, a store, the log stack, the compost heap, a plot, nor on the cellar's
    way down."""
    found = [[int(a) + 1, int(b), int(c) + 1] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
    view = getattr(ctx, "view", None) or {}
    c0 = ctx.center()
    others = []
    try:
        import routine as r
        others += [[b["box"][0], b["box"][2], b["box"][3], b["box"][5]]
                   for b in (r.ctl.read_json(r.os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
                   if isinstance(b.get("box"), list) and len(b["box"]) >= 6]
    except Exception:      # noqa: BLE001
        pass
    others += [[int(v) for v in p["area"][:4]] for p in view.get("plots") or [] if isinstance(p.get("area"), list)]
    others += [box(r) for _k, r in records(ctx)]        # (the woodpiles there are: a second one beside, not on them)
    try:
        import woodstack
        others += woodstack.boxes(ctx)                  # (every log stack, not only the first)
    except Exception:      # noqa: BLE001
        pass
    try:
        import compost
        others += compost.heap_boxes(ctx)               # (every heap: the ones laid beside a full one too)
    except Exception:      # noqa: BLE001
        pass
    try:
        import cellartree
        on_way = getattr(cellartree, "box_on_approach", None)     # (eng/podhod, 27.10: the way down to the cellar)
    except Exception:      # noqa: BLE001
        on_way = None
    try:
        import ridge
        ref = near[1] if len(near) == 3 and near[1] is not None else ridge.ref_of(getattr(ctx, "data", None), c0, None)
    except Exception:      # noqa: BLE001
        ridge, ref = None, None
    for at in found:
        b = [at[0], at[2], at[0] + W - 1, at[2] + D - 1]
        if ridge is not None and ref is not None:
            try:
                if ridge.high(ctx.data, at[0], at[2], ref, y=at[1]):
                    continue
            except Exception:      # noqa: BLE001
                pass
        if c0 and math.hypot(max(b[0] - c0[0], 0, c0[0] - b[2]), max(b[1] - c0[-1], 0, c0[-1] - b[3])) < 6:
            continue                    # the square round the fire stays free
        if any(b[0] - 1 <= s["pos"][0] <= b[2] + 1 and b[1] - 1 <= s["pos"][-1] <= b[3] + 1
               for s in view.get("stores") or [] if s.get("pos")):
            continue
        if any(_overlaps(b, o) for o in others):
            continue
        if on_way is not None:
            try:
                if on_way(ctx, b):
                    continue
            except Exception:      # noqa: BLE001
                pass
        return at
    return None


def _site_argv(near):
    return ["site", "w=%d" % (W + 2), "d=%d" % (D + 2), "h=2", "x=%d" % near[0], "z=%d" % near[-1], "r=16", "n=6"]


def _remember(c, spot, key=KEY):
    import village
    village.set_done(c.data, c.vid, key, {"at": spot, "w": W, "d": D, "by": c.name(c.id), "t": round(time.time())},
                     c.name(c.id), "место под %sполенницу у склада: %d %d %d" % (("ещё одну " if key != KEY else "",) + tuple(spot)))


def site_deed(ctx, rt, key=KEY):
    """The woodpile's place (key: a new one's when those there are full), found by the mod's `site` by the log stack or
    the store; None — none to look for now."""
    import routine as r
    near = near_of(ctx)
    if not near or rt is None or rt.flag("woodpile-site-at", 0) > time.time():
        return None

    def found(state, c, msg):
        spot = pick_site(c, msg, near)
        if spot is None:
            state.set_flag("woodpile-site-at", time.time() + SITE_AGAIN)
            return
        _remember(c, spot, key)
    more = key != KEY
    return r.Deed("woodpile-site", "найти место под %sполенницу у склада (%s)" % (
        ("ещё одну " if more else ""), "та полна, дрова — стопкой, не под ноги" if more else "дрова — стопкой, не под ноги"),
        _site_argv(near), ok=r"at -?\d+,", done=found,
        fail=lambda state, c, msg: state.set_flag("woodpile-site-at", time.time() + SITE_AGAIN), quiet=True, claim=True)


def site_now(ctx, key=None):
    """For an order of the agent: the woodpile's place found at once (the mod's `site`, asked and waited for); the
    record, or None. key: a new woodpile's (the ones there full) — else the first one, found when there is none."""
    rec = record(ctx) if key is None else None
    if rec:
        return rec
    key = key or KEY
    near = near_of(ctx)
    if not near:
        return None
    import macros
    order = {"do": "site"}
    for a in _site_argv(near)[1:]:
        k, v = a.split("=", 1)
        order[k] = int(v)
    state, msg = macros.ask(order, 40)
    if state not in ("ok", "done"):
        return None
    spot = pick_site(ctx, msg, near)
    if spot is None:
        return None
    _remember(ctx, spot, key)
    return {"at": spot, "w": W, "d": D}


# ---- laying ----

def lay_steps(ctx, rec, n, area=None):
    """(steps, k): the lay orders that put k ≤ n firewood from the bag onto the woodpile — the piles begun first, the last
    one only up to what is left (the mod's lay n= is the pile's whole); ([], 0) when it is full."""
    have = fill(area if area is not None else census_area(ctx), rec)
    order = []
    try:
        import yard
        avoid = yard.off_the_cellar(ctx)        # (not onto the cellar's plan while it is lined)
    except Exception:      # noqa: BLE001
        avoid = set()
    for c in cells(rec):
        fw, other = have.get(tuple(c), (0, 0))
        if other or fw >= PER_CELL or (c[0], c[2]) in avoid:
            continue                    # another thing's pile there, or full
        order.append((c, fw))
    order.sort(key=lambda cf: -cf[1])   # (stable: the begun piles first, the empty ones in the stack's order)
    full, last, left = [], None, max(0, int(n))
    for c, fw in order:
        if left <= 0:
            break
        room = PER_CELL - fw
        if room <= left:
            full.append(c)
            left -= room
        else:
            last = (c, fw + left)
            left = 0
    steps = []
    if full:
        steps.append({"do": "lay", "what": "firewood", "cells": full, "optional": True})
    if last:
        steps.append({"do": "lay", "what": "firewood", "cells": [last[0]], "n": last[1], "optional": True})
    return steps, max(0, int(n)) - left


def lay_all(ctx, n, area=None):
    """(steps, k, rec): the lay orders that put k ≤ n firewood onto the woodpiles, the first with room first; rec — the
    first one laid on; ([], 0, None) when every one is full (or there is none)."""
    area = area if area is not None else census_area(ctx)
    steps, k, first = [], 0, None
    for _key, rec in records(ctx):
        if k >= n:
            break
        more, got = lay_steps(ctx, rec, n - k, area)
        if more:
            steps += more
            k += got
            first = first or rec
    return steps, k, first


def _seq(steps, label):
    return json.dumps({"do": "seq", "label": label, "steps": steps}, ensure_ascii=False)


def _aside(rt, key):
    return rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time()


def _set_aside(rt, key, sec=AGAIN):
    rt.st.setdefault("aside", {})[key] = time.time() + sec


def put_deed(ctx, rt, n):
    """n firewood of the bag onto the woodpiles (a place found first: the first woodpile's, another one's when those there
    are full); None — none, all MAX_PILES full, or set aside."""
    import routine as r
    if n <= 0 or ctx.vid is None or _aside(rt, "woodpile-put"):
        return None
    if record(ctx) is None and not spots(ctx):
        return site_deed(ctx, rt)
    steps, k, rec = lay_all(ctx, n)
    if not steps:
        key = next_key(ctx)
        return site_deed(ctx, rt, key) if key else None
    laid = targets(steps)
    where = ("в «%s» (%s)" % (rec.get("name"), rec.get("hint"))) if rec.get("spot") else "в поленницу у склада"
    return r.Deed("woodpile-put", "дрова ×%d — %s %d %d %d" % ((k, where) + tuple(rec["at"][:3])),
                  ["raw", _seq(steps, "дрова в поленницу")], ok=LAID, night=True,
                  done=lambda s, c, m, laid=laid: _note(c, laid), fail=lambda s, c, m: _set_aside(s, "woodpile-put"))


def held(ctx):
    """Firewood the soul's goal in hand still takes (occupation.goal_holds), and the running deed («дело», workbridge.required
    — the bag's firewood its chain still takes): 06.11 Железный Брод №50, Мирослав's «изготовить firewood ×36» for an anvil
    was laid onto the woodpile 11 s after the craft, out of the deed's count of the bag."""
    n = 0
    try:
        import occupation
        n = int(occupation.goal_holds(ctx.data, ctx.id, ["firewood"], ctx).get("firewood", 0) or 0)
    except Exception:      # noqa: BLE001
        pass
    try:
        import workbridge
        n = max(n, int(workbridge.required(ctx).get("firewood", 0) or 0))
    except Exception:      # noqa: BLE001
        pass
    return n


# ---- the agent's drop and the shed ----

def _ctx():
    import macros
    import routine
    return routine.Ctx(macros.ctl.data_path(), macros.me()["id"], macros.ctl.bots_list())


def shed_steps(ctx, code, n):
    """(steps, words) laying n of code instead of a drop: firewood onto the woodpile, logs into a store with room, else
    onto the log stack; ([], why) when there is nowhere — then it stays in the bag."""
    import macros
    code = str(code).lstrip("=")
    if FIREWOOD.match(code):
        if ctx.vid is None:
            return [], "поленница — у склада деревни, а ты не в деревне"
        steps, k, first = lay_all(ctx, n) if spots(ctx) else ([], 0, None)   # (a woodshed's places first)
        rec = first or site_now(ctx)
        if rec is None:
            return [], "места под поленницу у склада не нашлось"
        if not steps:
            steps, k, first = lay_all(ctx, n) if record(ctx) else lay_steps(ctx, rec, n) + (rec,)
        if not steps:
            # every woodpile full: another one beside them (31.10 Железный Брод №22), up to MAX_PILES
            key = next_key(ctx)
            rec = site_now(ctx, key) if key else None
            if rec is None:
                return [], "поленницы у склада полны (%d)%s" % (
                    len(records(ctx)) * W * D * PER_CELL, "" if key else ", их уже %d" % MAX_PILES)
            steps, k = lay_steps(ctx, rec, n)
            if not steps:
                return [], "в новой поленнице у склада места нет"
            first = rec
        rec = first
        _note(ctx, targets(steps))      # (the order goes at once: the next one, before the census, lays on from there)
        return steps, "дрова ×%d — в поленницу у склада %d %d %d" % ((k,) + tuple(rec["at"][:3]))
    if LOG.match(code):
        here = macros.bot_pos()
        alt = macros.store_with_room(code, here) if here and macros.census_known() else None
        if alt and macros.dist(alt, here) <= macros.SHED_STORE:
            return macros.by_census(alt, "=" + code, n), "брёвна ×%d — на склад %s" % (n, " ".join(str(v) for v in alt[:3]))
        import village
        import woodstack
        wood = (code.split("-") + ["", "", ""])[2]
        # The stack of that wood with room — there are several since 27.10, one a wood (woodstack.records); none: the
        # routine finds a place for a new one (woodstack.put_deeds), the logs stay in the bag meanwhile.
        got = woodstack.room_of(ctx, wood) if ctx.vid is not None else None
        if not got:
            have_wood = any(r.get("wood") == wood for _, r in woodstack.records(ctx)) if ctx.vid is not None else False
            return [], ("склады полны и штабель из %s у склада полон" % wood if have_wood else
                        "склады полны, а штабеля из %s у склада ещё нет (его место найдёт распорядок)" % (wood or code))
        key, st = got
        have = max(0, int(st.get("n") or 0))
        all_cells = woodstack.cells(st)
        k = min(n, len(all_cells) - have, 16)
        lay = [c + ["log-placed-%s-we" % wood] for c in all_cells[have:have + k]]
        village.set_done(ctx.data, ctx.vid, key, dict(st, n=have + k, t=round(time.time())))
        return [{"do": "build", "cells": lay, "optional": True}], "брёвна ×%d — в штабель у склада" % k
    return [], None


def instead_of_drop(order):
    """ctl: an agent's `drop` of firewood or logs → the order that lays them (a chain); None — not firewood nor logs.
    Refused(why) — nowhere to lay them: they stay in the bag (never thrown at the feet)."""
    what = str(order.get("what") or "").lstrip("=").split(":")[0]
    m = re.match(r"^=?([a-z][a-z-]*)(?:[ :](\d+))?$", str(order.get("text") or "").strip()) if not what else None
    if m:                               # («drop firewood 16»: Будимир's words, the body read them as one name)
        what = m.group(1)
        order = dict(order, n=int(m.group(2) or order.get("n") or 1))
    if not what or not (FIREWOOD.match(what) or LOG.match(what)) or order.get("slot") is not None:
        return None
    import macros
    carried = {}
    for c, k in macros.bag_items():
        if c and (c == what or (what == "log" and LOG.match(c)) or (LOG.match(what) and c.startswith(what))):
            carried[c] = carried.get(c, 0) + k
    if not carried:
        return None                     # (the mod says «I have no …» itself)
    try:
        n = int(order.get("n") or 1)
    except (TypeError, ValueError):
        n = sum(carried.values())       # («all»)
    ctx = _ctx()
    steps, words = [], []
    for code, k in sorted(carried.items(), key=lambda ck: -ck[1]):
        take = min(n, k)
        n -= take
        more, why = shed_steps(ctx, code, take)
        if not more:
            raise Refused("%s под ноги не бросают — выброшенное пропадает; %s. Пока держи в сумке, отдай соседу (give) "
                          "или пусти в дело" % ("дрова" if FIREWOOD.match(code) else "брёвна", why))
        steps += more
        words.append(why)
        if n <= 0:
            break
    return macros.chain(steps, "не под ноги: " + "; ".join(words))


# ---- the routine's and the soul's nodes (lifetree.PROVIDERS) ----

def _near(here, pos, r=NEAR):
    return bool(here and pos) and geom.flat(here, pos) <= r


def _kept_piles(ctx, area, rec):
    """[(x, z)] of piles not to be swept from: the woodpile's, a full one (laid on purpose), a pit's."""
    try:
        import stocks
        skip = stocks.reserved(ctx.data)
    except Exception:      # noqa: BLE001
        skip = set()
    mine = {tuple(c) for c in cells(rec)} if rec else set()
    mine |= {tuple(c) for _k, r in records(ctx) for c in cells(r)}
    out = []
    for s in (area or {}).get("stores") or []:
        p = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if s.get("kind") != "pile" or len(p) < 3:
            continue
        fw = int((s.get("items") or {}).get("firewood") or 0)
        if p in mine or p in skip or s.get("pit") or fw >= PER_CELL:
            out.append((p[0], p[2]))
    return out


def lying_spot(ctx, area=None, rec=None):
    """(spot [x, y, z], n) where the most loose firewood and logs lie by the centre or the store (the residents' eyes:
    each one's state lists the things lying near it), not by a pile kept on purpose; None when none lie there."""
    c0 = ctx.center()
    stores = [s["pos"] for s in (ctx.view.get("stores") or []) if s.get("pos")]
    homes = ([[c0[0], c0[-1]]] if c0 else []) + [[p[0], p[-1]] for p in stores[:1]]
    if not homes:
        return None
    seen = {}
    for bid in [ctx.id] + [b for b in ctx.residents() if b != ctx.id]:
        for i in ctx.state(bid).get("items") or []:
            code = str(i.get("code") or "").split(":")[-1]
            p = i.get("pos")
            if not p or not (FIREWOOD.match(code) or LOG.match(code)):
                continue
            if not any(math.dist([p[0], p[-1]], h) <= SWEEP_R for h in homes):
                continue
            seen[(round(p[0], 1), round(p[1], 1), round(p[-1], 1), code)] = int(i.get("n") or 1)
    if not seen:
        return None
    kept = _kept_piles(ctx, area, rec)
    best = None
    for (x, y, z, _c) in seen:
        if any(math.dist([x, z], [k[0] + 0.5, k[1] + 0.5]) < GUARD_R for k in kept):
            continue
        n = sum(k for (x2, _y2, z2, _c2), k in seen.items() if math.dist([x, z], [x2, z2]) <= SWEEP_PICK)
        if best is None or n > best[1]:
            best = ([math.floor(x), math.floor(y), math.floor(z)], n)
    return best


def sweep_deed(ctx, rt, spot, n):
    import routine as r
    steps = [{"do": "goto", "x": spot[0], "y": spot[1], "z": spot[2], "near": 1.0, "optional": True},
             {"do": "pickup", "what": "firewood|log-placed-", "r": SWEEP_PICK}]
    return r.Deed("woodpile-sweep", "подобрать брошенные дрова и брёвна у %d %d %d (×%d) — в поленницу и штабель" % (tuple(spot) + (n,)),
                  ["raw", _seq(steps, "подобрать брошенные дрова")], ok=r"picked up [1-9]|took [1-9]", night=False, claim=True,
                  done=lambda s, c, m: s.set_flag("woodpile-swept", time.time()),
                  fail=lambda s, c, m: _set_aside(s, "woodpile-sweep"))


def nodes(ctx, rt):
    """(importance, Deed): a tight bag's firewood (and what a sweep brought) onto the woodpile; the firewood and logs
    thrown down by the fire and the store picked up."""
    if rt is None or getattr(ctx, "vid", None) is None:
        return
    try:
        import woodstack
        if woodstack.asked(ctx) and int(ctx.count(r"^log-placed-") or 0):
            # The resident asked to stack its logs (`штабель сложить` with no stack for them): the place first, then the
            # lay, whatever the census says of the stores (11.11 «Проба»).
            d = next(iter(woodstack.put_deeds(ctx, rt, least=1)), None)
            if d is not None:
                yield IMP_TIGHT, d
                return
    except Exception:      # noqa: BLE001
        pass
    here = ctx.pos()
    used = int(ctx.used() or 0)
    tight = used >= TIGHT
    carried = int(ctx.count(r"^firewood$") or 0)
    swept = rt.flag("woodpile-swept", 0) > time.time() - SWEPT_FRESH
    keep = KEEP + held(ctx)
    rec = record(ctx)
    pos = (rec and rec["at"]) or near_of(ctx)
    if carried > keep and (tight or swept) and (tight or _near(here, pos)):
        d = put_deed(ctx, rt, carried - keep)
        if d is not None:
            yield (IMP_TIGHT if tight else IMP_CHORE), d
            return
    if swept and int(ctx.count(r"^log-placed-") or 0):
        try:
            import woodstack
            d = next(iter(woodstack.put_deeds(ctx, rt, least=1)), None)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            yield IMP_CHORE, d
            return
    if used > 13 or _aside(rt, "woodpile-sweep") or not _near(here, pos):
        return
    area = census_area(ctx)
    got = lying_spot(ctx, area, rec)
    if got:
        yield IMP_CHORE, sweep_deed(ctx, rt, got[0], got[1])
