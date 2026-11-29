"""Штабель брёвен у склада (18.10 e282, e269: «вместе со штабелем брёвен у склада»).

Смоляной Бор в каменном веке: три корзины по 8 мест, все полны (бревна в них — 4 места из 24), сундуки и ящики — это
доски, пила и гвозди, корзины — 24 верхушки рогоза, а рогоза рядом нет. У жителей в сумках 21, 61, к ночи 110 брёвен, и
нести их некуда. Игрок сложил бы брёвна штабелем: блоками на землю у склада. Так и здесь: место штабеля (W×D, H в
высоту) ищет `site` рядом со складом (ровное, голое, не на гряде, не на площади и не на постройке) и записывает на доске
деревни (done «logstack»: угол, размер, порода, сколько лежит); брёвна кладутся `build` по клеткам снизу вверх, берутся
`dig` сверху; лежащие в штабеле считаются в запас деревни (routine.stored), из штабеля их берут, когда на складах нет.

Штабелей у деревни до MAX_STACKS (27.10 «Железный Брод»: сосновый полон на 36, дубу места не было): каждый одной породы,
первый — done «logstack», следующие — «logstack-2», «logstack-3»…; новый заводится, когда для породы ни в одном нет места.
"""
import json
import math
import re
import time

W, D, H = 4, 3, 3           # a stack of 36 logs: four along, three deep, three high
KEY = "logstack"
KEEP = 8                    # logs a resident keeps for the work at hand when it stacks the rest
CARPENTER_KEEP = 48         # the builder keeps a hut's walls
MAX_STACKS = 4              # stacks a village keeps by its store: one of each wood, another when one is full (27.10)
# A stack (or woodpile) this far from the village's centre was set by a centre of before (11.11 «Проба» валундрагм: the
# centre moved 450 m at 21:06, the woodpile stayed at the old one and Ярополк carried 18 firewood there at 22:06): it is
# left behind, and a new one is set by the store of now.
FAR = 80
ASKED_FRESH = 3600          # a resident's «штабель сложить» with no stack to lay on (brain/logstack-now): this long
PUT_FRESH = 1200            # logs this bot laid on a stack this lately are not taken back off it by this bot
WANTED_FRESH = 3600         # a take refused for that: the work wants logs, the next lay keeps a hut's walls


def far(ctx, rec):
    """Whether the record lies far off the village's centre (left by a centre of before)."""
    try:
        c = ctx.center() if hasattr(ctx, "center") else None
        if not c or not isinstance(rec, dict) or not isinstance(rec.get("at"), list):
            return False
        return math.hypot(float(rec["at"][0]) - float(c[0]), float(rec["at"][-1]) - float(c[-1])) > FAR
    except Exception:      # noqa: BLE001
        return False


def record(ctx):
    """The first stack's record (done «logstack»), None when there is none (or it was left by a centre of before)."""
    rec = ctx.done(KEY) if hasattr(ctx, "done") else None
    return rec if isinstance(rec, dict) and isinstance(rec.get("at"), list) and not far(ctx, rec) else None


def _asked_path(ctx):
    import os
    return os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "logstack-now")


def asked(ctx, clear=False):
    """A resident asked to stack its logs now (`штабель сложить` with no stack, or none with room for its wood): the
    routine finds the place and lays them at once, whatever the census says of the stores."""
    import os
    try:
        path = _asked_path(ctx)
        if clear:
            if os.path.exists(path):
                os.remove(path)
            return False
        return os.path.exists(path) and time.time() - os.path.getmtime(path) < ASKED_FRESH
    except (OSError, AttributeError, TypeError):
        return False


def ask(data, bot):
    """`штабель сложить` with nowhere to lay: the routine's ask (brain/logstack-now)."""
    import os
    path = os.path.join(data, "claudebots", str(bot), "brain", "logstack-now")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(round(time.time())))


def records(ctx):
    """[(key, rec)] of all the village's stacks: the first (done «logstack») and the more ones («logstack-2», …), each of
    one wood (27.10 Железный Брод: the pine stack full at 36, and the oak logs had no stack at all — the basket №4 on the
    way down to the cellar kept them, and nothing could take them out of it)."""
    out = []
    first = record(ctx)
    if first:
        out.append((KEY, first))
    view = getattr(ctx, "view", None)
    done = view.get("done") if isinstance(view, dict) else None
    for k in sorted(done if isinstance(done, dict) else {}, key=lambda k: (len(k), k)):
        if re.match(r"^%s-\d+$" % KEY, k):
            rec = ctx.done(k)
            if isinstance(rec, dict) and isinstance(rec.get("at"), list) and not far(ctx, rec):
                out.append((k, rec))
    return out


def next_key(ctx):
    """The board's key of a new stack, None when the village has MAX_STACKS."""
    have = {k for k, _ in records(ctx)}
    if len(have) >= MAX_STACKS:
        return None
    if KEY not in have:
        return KEY
    return next("%s-%d" % (KEY, i) for i in range(2, MAX_STACKS + 2) if "%s-%d" % (KEY, i) not in have)


def room_of(ctx, wood):
    """(key, rec) of the first stack of that wood with a free cell, None when none has."""
    for k, rec in records(ctx):
        if rec.get("wood") == wood and max(0, int(rec.get("n") or 0)) < len(cells(rec)):
            return k, rec
    return None


def boxes(ctx):
    """[x1, z1, x2, z2] of every stack (a new place goes on none of them)."""
    return [[int(r["at"][0]), int(r["at"][2]), int(r["at"][0]) + r.get("w", W) - 1, int(r["at"][2]) + r.get("d", D) - 1]
            for _, r in records(ctx)]


def cells(rec):
    """The stack's cells in the order they are laid: the bottom layer row by row, then the next one up."""
    x0, y0, z0 = rec["at"][:3]
    return [[x0 + x, y0 + y, z0 + z] for y in range(rec.get("h", H)) for z in range(rec.get("d", D)) for x in range(rec.get("w", W))]


def count(ctx, wood=None):
    """Logs lying in the stacks (of that wood), 0 when there is none."""
    return sum(max(0, int(rec.get("n") or 0)) for _, rec in records(ctx) if not wood or rec.get("wood") == wood)


def counted(ctx, rx):
    """Logs in the stacks whose code (log-placed-<wood>-ud) the regex finds: routine.stored's part of the stacks."""
    rx = re.compile(rx) if isinstance(rx, str) else rx
    return sum(max(0, int(rec.get("n") or 0)) for _, rec in records(ctx) if rx.search("log-placed-%s-ud" % rec.get("wood")))


def _set(c, fn, key=KEY):
    """fn(rec) on a stack's record on the village's board (under its lock)."""
    import village

    def change(b):
        pl = village._place(b, c.vid)
        rec = (pl.setdefault("done", {})).get(key)
        if isinstance(rec, dict):
            fn(rec)
        return None
    village._change(c.data, change)


def _set_of(key):
    """_set for that stack (the first one's call stays _set(c, fn), as the tests and callers of before have it)."""
    return (lambda c, fn: _set(c, fn)) if key == KEY else (lambda c, fn: _set(c, fn, key))


def laid_fn(key=KEY):
    """A deed's done/fail: what a build laid ("placed N of M[, K were there already]") added to that stack's count —
    every build of a chain (storemove lays a load in builds of 16)."""
    def laid(state, c, msg):
        ms = list(re.finditer(r"placed (\d+) of \d+(?:, (\d+) were there already)?", msg or ""))
        if ms:
            got = sum(int(m.group(1)) + int(m.group(2) or 0) for m in ms)
            _set_of(key)(c, lambda rec, got=got: rec.update(n=min(len(cells(rec)), max(0, int(rec.get("n") or 0)) + got),
                                                            t=round(time.time())))
    return laid


def lay_cells(rec, k):
    """The build's cells for k logs more on the stack (lying along, «-we»)."""
    n = max(0, int(rec.get("n") or 0))
    return [c + ["log-placed-%s-we" % rec.get("wood")] for c in cells(rec)[n:n + max(0, k)]]


def _site_deed(ctx, rt, wood=None, key=None):
    """The stack's place: a bare level W×D by the village's first store (by the centre with no store yet). wood: the
    stack's (the village's own by default); key: its record on the board (the first stack's by default)."""
    import routine as r
    # (a store of the board by the centre of now: one left by a centre of before is no place for the stack — 11.11 Проба)
    stores = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("cellar") and not far(ctx, {"at": s["pos"]})]
    near = stores[0]["pos"] if stores else (ctx.center() and [ctx.center()[0], None, ctx.center()[-1]])
    if not near:
        return None
    if rt.flag("logstack-site-at", 0) > time.time() and not asked(ctx):
        return None
    wood, key = wood or ctx.wood(), key or KEY

    def found(state, c, msg):
        spot = pick_site(c, msg, near)
        if spot is None:
            state.set_flag("logstack-site-at", time.time() + 1800)       # no place near: looked for again later
            asked(c, clear=True)                                         # (the ask too: not looked for every tick)
            return
        import village
        village.set_done(c.data, c.vid, key, {"at": spot, "w": W, "d": D, "h": H, "n": 0, "wood": wood,
                                              "by": c.name(c.id), "t": round(time.time())},
                         c.name(c.id), "место под штабель брёвен (%s) у склада: %d %d %d" % ((wood,) + tuple(spot)))
    return r.Deed("logstack-site", "найти место под штабель брёвен (%s) у склада" % wood,
                  ["site", "w=%d" % (W + 2), "d=%d" % (D + 2), "h=%d" % (H + 1), "x=%d" % near[0], "z=%d" % near[-1], "r=16", "n=6"],
                  ok=r"at -?\d+,", done=found,
                  fail=lambda state, c, msg: (state.set_flag("logstack-site-at", time.time() + 1800), asked(c, clear=True)),
                  quiet=True)


def _overlaps(b, o, margin=1):
    return not (b[2] + margin < min(o[0], o[2]) or max(o[0], o[2]) < b[0] - margin
                or b[3] + margin < min(o[1], o[3]) or max(o[1], o[3]) < b[1] - margin)


def pick_site(ctx, msg, near):
    """Of the places `site` offers (a margin of one round each), the first by the store that is not up on a ridge, not on
    the square, not on a building or a store, another stack, the woodpile or the compost heap."""
    import ridge
    import routine as r
    found = [[int(a) + 1, int(b), int(c) + 1] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
    data = getattr(ctx, "data", None)
    ref = near[1] if len(near) == 3 and near[1] is not None else ridge.ref_of(data, ctx.center(), None)
    c0 = ctx.center()
    boxes_ = (r.ctl.read_json(r.os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    others = boxes(ctx)
    try:
        import woodpile
        others += [woodpile.box(rec) for _k, rec in woodpile.records(ctx)]     # (every woodpile: there may be more, 31.10)
    except Exception:      # noqa: BLE001
        pass
    try:
        # the store's yards too (26.11 «Проба» e14: «yard-2» at 68228 94992 since 19:13, the stack set on it at 20:35 — its
        # «log» a pile of the yard, «dug none of 1: groundstorage holds things» ×8 for three residents)
        import yard
        others += [yard.box(rec) for _k, rec in yard.records(ctx)]
    except Exception:      # noqa: BLE001
        pass
    try:
        rec = ctx.done("compost")
        if isinstance(rec, dict) and isinstance(rec.get("at"), list):
            import compost
            x0, z0 = int(rec["at"][0]), int(rec["at"][2])
            others.append([x0, z0, x0 + rec.get("w", compost.W) - 1, z0 + rec.get("d", compost.D) - 1])
    except Exception:      # noqa: BLE001
        pass
    for at in found:
        if ridge.high(data, at[0], at[2], ref, y=at[1]):
            continue
        box = [at[0], at[2], at[0] + W - 1, at[2] + D - 1]
        if c0 and math.hypot(max(box[0] - c0[0], 0, c0[0] - box[2]), max(box[1] - c0[-1], 0, c0[-1] - box[3])) < 6:
            continue                    # the square round the fire stays free
        try:
            import cellartree
            if cellartree.box_on_approach(ctx, box):
                continue                # the way down to the cellar stays free (27.10)
        except Exception:      # noqa: BLE001
            pass
        if any(box[0] - 1 <= s["pos"][0] <= box[2] + 1 and box[1] - 1 <= s["pos"][-1] <= box[3] + 1
               for s in ctx.view.get("stores") or [] if s.get("pos")):
            continue
        if any(not (box[2] + 1 < (b.get("box") or [0] * 6)[0] or (b.get("box") or [0] * 6)[3] < box[0] - 1
                    or box[3] + 1 < (b.get("box") or [0] * 6)[2] or (b.get("box") or [0] * 6)[5] < box[1] - 1)
               for b in boxes_):
            continue
        if any(_overlaps(box, o) for o in others):
            continue                    # another stack, the woodpile, the compost heap
        return at
    return None


def _wood_of(ctx, least):
    """The wood whose logs the bag carries for a load: the village's own first, else the one carried most."""
    own = ctx.wood()
    by = {}
    for c, n in ctx.bag() if hasattr(ctx, "bag") else []:
        m = re.match(r"^log-placed-([a-z]+)-", c or "")
        if m:
            by[m.group(1)] = by.get(m.group(1), 0) + int(n or 1)
    if by.get(own, 0) >= least or not by:
        return own
    return max(by.items(), key=lambda kv: kv[1])[0]


def site_for(ctx, rt, wood):
    """The deed finding a place for a new stack of that wood, None when the village has its MAX_STACKS."""
    key = next_key(ctx)
    return _site_deed(ctx, rt, wood, key) if key else None


def put_deeds(ctx, rt, keep=KEEP, least=None):
    """A load of logs and nowhere in the stores for it: to the stack of their wood (its place found first; another
    stack when that wood's are full). least: logs carried that make a load (the woodcutter's 16; a full bag's «место в
    сумке» — any, 27.10 Железный Брод: Лада's 2 pine logs, «no store with room» and the copper axe stood)."""
    import routine as r
    import woodcutter
    now_asked = asked(ctx)
    least = woodcutter.LOGS_HEAVY if least is None else least
    if now_asked:
        least = 1                           # the resident asked: every log it does not keep
    wood = _wood_of(ctx, least)
    code = "log-placed-%s-" % wood
    carried = ctx.count("^" + re.escape(code))
    keep = max(keep, work_keep(ctx, rt, wood))
    if carried < least or carried <= keep:
        return
    if not now_asked and not woodcutter.stores_full(ctx, rt, "log-placed-"):
        return
    got = room_of(ctx, wood)
    if got is None:
        d = site_for(ctx, rt, wood)         # no stack yet, or this wood's are full: a new one (up to MAX_STACKS)
        if d:
            yield d
        return                              # all MAX_STACKS full: baskets (routine.baskets) and the agent's word next
    key, rec = got
    k = min(carried - keep, len(cells(rec)) - max(0, int(rec.get("n") or 0)), 16)
    if k <= 0:
        return
    lay = lay_cells(rec, k)
    laid = laid_fn(key)

    def put(state, c, msg):
        laid(state, c, msg)
        if re.search(r"placed [1-9]|were there already", msg or ""):
            if state is not None:
                state.set_flag("logstack-put-at", time.time())
            asked(c, clear=True)
    yield r.Deed("logstack-put", "сложить брёвна в штабель у склада: %d" % k,
                 ["build", "cells=" + json.dumps(lay, separators=(",", ":"))], ok=r"placed [1-9]|were there already",
                 done=put, fail=laid, night=False)


def work_keep(ctx, rt, wood):
    """Logs of that wood the resident's own work takes, kept in the bag when it stacks the rest: what its buildings ahead
    need (routine.construction_need), and a hut's walls while its work has wanted logs off the stack lately (11.11 «Проба»
    валундрагм, 22:34: Ярополк laid 16 logs on the new stack and at once went to take 16 back for his hut, three times)."""
    keep = 0
    try:
        import routine as r
        need = r.construction_need(ctx) if getattr(ctx, "rt", None) is not None else {}
        keep = sum(int(n or 0) for c, n in (need or {}).items()
                   if str(c).startswith("log-placed-%s" % wood) or str(c) in ("log", "log-placed"))
    except Exception:      # noqa: BLE001
        keep = 0
    try:
        if rt is not None and rt.flag("logstack-wanted-at", 0) > time.time() - WANTED_FRESH:
            keep = max(keep, CARPENTER_KEEP)
    except Exception:      # noqa: BLE001
        pass
    return min(keep, CARPENTER_KEEP + 16)


def take_deed(ctx, n, wood=None):
    """Logs from a stack of that wood (the top ones first) when the stores have none; None when no stack has any."""
    import routine as r
    wood = wood or ctx.wood()
    full = [(k, rec) for k, rec in records(ctx) if rec.get("wood") == wood and int(rec.get("n") or 0) > 0]
    if not full:
        return None
    if hasattr(ctx, "has") and not ctx.has("axe"):
        return None                     # by hand a log takes long; the woodcutters fetch them
    rt = getattr(ctx, "rt", None)
    if rt is not None and rt.flag("logstack-put-at", 0) > time.time() - PUT_FRESH:
        # Its own logs just laid there are not taken back at once (11.11 «Проба»: put 16, take 16, again and again): the
        # work wants logs — the next lay keeps them in the bag (work_keep).
        rt.set_flag("logstack-wanted-at", time.time())
        return None
    key, rec = full[-1]                 # (the last one begun first: the first stack stays full longest)
    have = min(max(0, int(rec.get("n") or 0)), len(cells(rec)))
    k = min(have, max(1, n), 16)
    top = list(reversed(cells(rec)[have - k:have]))
    set_ = _set_of(key)

    def dug(state, c, msg):
        m = re.search(r"dug (\d+) of", msg or "")
        got = int(m.group(1)) if m else 0
        # «dug none of 1: 1 refused; … groundstorage … holds things»: no log in those cells — a pile of something else
        # lies there (e14): the record follows the stack as it is, not taken again and again
        if got or re.search(r"dug nothing|dug none of|not a log|holds things", msg or ""):
            # (nothing there: someone took them — the record follows the stack as it is)
            set_(c, lambda rec, got=got, k=k: rec.update(n=max(0, int(rec.get("n") or 0) - (got if got else k)),
                                                         t=round(time.time())))
    return r.Deed("logstack-take", "взять брёвна из штабеля у склада: %d" % k,
                  ["dig", "cells=" + json.dumps(top, separators=(",", ":"))], ok=r"dug [1-9]", done=dug, fail=dug)


def line(ctx):
    """For the agent and the panel: what lies in the stacks."""
    return "; ".join("штабель брёвен у склада (%d %d %d): %d из %d (%s)"
                     % (tuple(rec["at"][:3]) + (max(0, int(rec.get("n") or 0)), len(cells(rec)), rec.get("wood")))
                     for _, rec in records(ctx))
