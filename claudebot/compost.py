"""Гниль — в компост, а не в короба с едой (12.10: «гниль нужна для крафта чернозёма, её тоже можно хранить»;
26.10 «Железный Брод»: в общих коробах деревни rot ×20 и ×10, в кувшине с едой ×6 — места еды заняты гнилью, склады полны).

По игре (assets survival): гниль сама не удобрение. 64 гнили в бочке, запечатать на 480 игровых часов → 16 компоста
(recipes/barrel/compost.json); компост — удобрение грядки (itemtypes/resource/compost.json, fertilizerProps N40 P8 K8,
ПКМ по грядке — мод: `sow fertilize=true what=compost`) и сырьё чернозёма (recipes/grid/soil-compost.json). Гниль кладут
и кучей на землю, как игрок (GroundStorable Messy12: до 12 на клетку; мод `lay`, на куче — не сверху).

Компостное место посёлка (place):
  1. хранилище на доске со словом «компост» или «гниль» в holds (`village store add x,y,z 'компост'`);
  2. иначе бочка у огорода (перепись: не запечатана, в ней пусто, гниль или готовый компост);
  3. иначе компостная куча у огорода: W×D клеток на земле (место ищет приказ `site` у огорода, запись на доске — done
     «compost»: угол, размер).
Дела (lifetree.PROVIDERS, nodes(ctx, rt) → (важность, Deed)):
  - гниль из сумки — в компост: при тесной сумке выше занятия, с RIPE и больше — между занятиями;
  - гниль из общих хранилищ (короба, сундуки, кувшины с едой) — в компост, одно дело на посёлок (claim);
  - бочка: гниль из кучи — в бочку до 64, запечатать; готовый компост — вынуть и удобрить им огород.
"""
import math
import re
import time

import geom

KEY = "compost"
W, D = 3, 2                 # the heap: 6 cells of 12 — 72 rot, one barrel's 64 and some
PER_CELL = 12               # rot.json GroundStorable Messy12
BATCH = 64                  # recipes/barrel/compost.json: 64 rot → 16 compost, 480 game hours
NEAR = 24                   # a barrel this near the garden (or the heap) is the compost barrel
RIPE = 8                    # rot in the bag carried to the compost between occupations from this many
STORE_MIN = 1               # rot in a store of food: carried out from this many
AGAIN = 1200                # a deed of the compost that failed: not again for so long
SITE_AGAIN = 1800
IMP_TIGHT = 7.55            # the bag all but full: above one's occupation (7), just below the shed of junk (7.6)
# A short chore by the place, once (claim): above one's occupation (7) like the cellar's look (cellartree 7.2) — under
# it the occupation's next step or the dispatcher always goes first and the rot would lie in the food stores for ever.
IMP_CHORE = 7.1
HOME_R = 48                 # the body this near the compost place (or the store of food) takes a chore of it
RX = re.compile(r"компост|гнил|compost|\brot\b", re.I)
STORE_KINDS = ("chest", "trunk", "labeledchest", "storagevessel", "stationarybasket", "crate")


# ---- where ----

def area_key(ctx):
    return ("village-%s" % ctx.vid) if ctx.vid is not None else "base"


def census_area(ctx):
    """The census area of the place, None when the census is old or has not seen it."""
    import stocks
    c = stocks.census(ctx.data)
    if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
        return None
    return next((a for a in c.get("areas") or [] if a.get("key") == area_key(ctx)), None)


def garden(ctx):
    """The place's garden [x1, z1, x2, z2]: the routine's ploughed garden, else a plot «огород» on the board."""
    g = ctx.done("garden") if hasattr(ctx, "done") else None
    if isinstance(g, list) and len(g) >= 4:
        return [int(v) for v in g[:4]]
    if isinstance(g, dict) and isinstance(g.get("area"), list):
        return [int(v) for v in g["area"][:4]]
    for p in (getattr(ctx, "view", None) or {}).get("plots") or []:
        if "огород" in str(p.get("purpose") or p.get("title") or "").lower() and isinstance(p.get("area"), list):
            return [int(v) for v in p["area"][:4]]
    return None


def middle(box):
    return [(box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0]


def heap(ctx):
    rec = ctx.done(KEY) if hasattr(ctx, "done") else None
    return rec if isinstance(rec, dict) and isinstance(rec.get("at"), list) else None


MAX_HEAPS = 4               # heaps of the place (the first and the ones laid beside it when it was full): 288 rot
NO_SITE = KEY + "-site-none"    # the board's done: until when no resident looks for a heap's place again (none was found)


def heaps(rec):
    """The heaps of the place's record: the first one, then those laid when it was full (rec["more"])."""
    if not rec:
        return []
    return [rec] + [m for m in rec.get("more") or [] if isinstance(m, dict) and isinstance(m.get("at"), list)]


def heap_cells(rec):
    out = []
    for h in heaps(rec):
        x0, y0, z0 = [int(v) for v in h["at"][:3]]
        out += [[x0 + x, y0, z0 + z] for z in range(h.get("d", D)) for x in range(h.get("w", W))]
    return out


def heap_boxes(ctx):
    """[x1, z1, x2, z2] of every heap of the place (for the others' places to keep off them: kilns, firewood)."""
    out = []
    for h in heaps(heap(ctx)):
        x0, z0 = int(h["at"][0]), int(h["at"][2])
        out.append([x0, z0, x0 + h.get("w", W) - 1, z0 + h.get("d", D) - 1])
    return out


def heap_room(area, rec):
    """Rot the heaps still take as the census sees them (12 a cell)."""
    return max(0, len(heap_cells(rec)) * PER_CELL - sum(heap_rot(area, rec).values()))


# ---- what a deed saw since the census ----
# The census of the stores comes every few minutes; a deed sees sooner (16.11 «Проба» e176, Зарево: Забава took rot ×64
# from the basket 47822 111 61002, laid 6 of 6 and the heap was full — the census still said it had room and the basket
# held 64: «гниль в компост: placed 0 of 6, 6 were there already», then «no matching items in the container at 47822 111
# 61002», each again by the next resident). What a deed found is the village's, on the board, until a newer census.
SEEN = KEY + "-seen"        # the board's done: {"full": t, "empty": {"x,y,z": t}}


def _census_ts(ctx):
    try:
        import stocks
        return float(stocks.census(ctx.data).get("ts") or 0)
    except Exception:      # noqa: BLE001
        return 0.0


def _seen(ctx):
    d = ctx.done(SEEN) if hasattr(ctx, "done") else None
    return d if isinstance(d, dict) else {}


def seen_full(ctx):
    """A deed found the heaps full after the last census — or before it, and the heaps hold no less rot now than then.
    A census reads the rot of the heaps, not which of their cells a lay can fill: 18.11 «Проба» e207, валундрагм's four
    heaps — 22 piles of 12 and 2 cells under a flower («2 not mine to fill … flower-redtopgrass-free»): each census gave
    them room for 24 again, and Лука, Марфа, Василиса, Ярополк took ×24 from a store of food, «placed 0 of 24» — and on
    till the deed was set aside, all day. Only rot taken out of the heaps (a barrel) makes room."""
    if ctx is None:
        return False
    seen = _seen(ctx)
    t = seen.get("full") or 0
    if not t:
        return False
    if t >= _census_ts(ctx):                        # (a census of the same instant is not known to have seen it)
        return True
    then = seen.get("rot")
    if then is None:
        return False
    area = census_area(ctx)
    return area is not None and sum(heap_rot(area, heap(ctx)).values()) >= int(then)


def seen_empty(ctx, pos):
    """A deed took the last rot of the store at pos (or found none there) after the last census."""
    t = (_seen(ctx).get("empty") or {}).get("%d,%d,%d" % tuple(pos[:3])) or 0
    return bool(t) and t >= _census_ts(ctx)


def mark_seen(c, full=None, empty=None):
    """Writes on the board what a deed found: full (True — the heaps are full, with the rot the census sees in them then;
    False — a new heap, not full now), empty (a store's [x, y, z] with no rot left)."""
    import routine as r
    import village
    cur = r.board_done(c.data, c.vid, SEEN)
    cur = dict(cur) if isinstance(cur, dict) else {}
    now = time.time()
    if full is True:
        cur["full"] = now
        try:
            area = census_area(c)
            cur["rot"] = sum(heap_rot(area, heap(c)).values()) if area is not None else None
        except Exception:      # noqa: BLE001 — the mark till the next census only
            cur["rot"] = None
        if cur["rot"] is None:
            cur.pop("rot")
    elif full is False:
        cur.pop("full", None)
        cur.pop("rot", None)
    if empty is not None:
        e = {k: v for k, v in (cur.get("empty") or {}).items() if v > now - 3600}
        e["%d,%d,%d" % tuple(empty[:3])] = now
        cur["empty"] = e
    village.set_done(c.data, c.vid, SEEN, cur or None)


def laid_full(msg):
    """The lay of rot ended with the heaps full: it stopped neither for want of rot nor with cells left."""
    m = re.search(r"lay: (placed \d+ of \d+[^|]*)", msg or "")
    return bool(m) and not re.search(r"ran out|, \d+ left", m.group(1))


def room(ctx, area):
    """Rot the compost place takes now: its store (a stack), the barrel to 64, the heaps not full."""
    if designated(ctx):
        return BATCH
    n = 0
    b = barrel(ctx, area)
    if b and not b["sealed"] and not b["compost"]:
        n += max(0, BATCH - b["rot"])
    h = heap(ctx)
    if h and not heap_full(area, h, ctx):
        n += heap_room(area, h)
    return n


def _rot(items):
    return sum(int(n) for c, n in (items or {}).items() if str(c).split(":")[-1] == "rot")


def heap_rot(area, rec):
    """{(x, y, z): rot} of the heap's cells the census sees."""
    cells = {tuple(c) for c in heap_cells(rec)}
    out = {}
    for s in (area or {}).get("stores") or []:
        p = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if p in cells:
            out[p] = _rot(s.get("items"))
    return out


def designated(ctx):
    """[x, y, z] of a store on the board kept for the compost (its holds say «компост» or «гниль»), else None."""
    for s in (getattr(ctx, "view", None) or {}).get("stores") or []:
        if s.get("pos") and RX.search(str(s.get("holds") or "")):
            return [int(v) for v in s["pos"][:3]]
    return None


def barrel(ctx, area):
    """The compost barrel: one by the garden or the heap that is not sealed with something else — {pos, sealed, rot,
    compost}, or None."""
    import workprocess
    near = []
    g = garden(ctx)
    if g:
        near.append(middle(g))
    h = heap(ctx)
    if h:
        near.append([h["at"][0], h["at"][2]])
    if not near and ctx.center():
        near.append([ctx.center()[0], ctx.center()[-1]])
    best = None
    for b in workprocess.barrels(ctx.data, area_key(ctx)) if area else []:
        solid = (b.get("solid") or "").split(":")[-1]
        if b.get("liquid") or solid not in ("", "rot", "compost"):
            continue
        d = min((math.dist([b["pos"][0], b["pos"][2]], n) for n in near), default=0)
        if d > NEAR:
            continue
        row = dict(pos=list(b["pos"][:3]), sealed=bool(b.get("sealed")), rot=b.get("solidN", 0) if solid == "rot" else 0,
                   compost=b.get("solidN", 0) if solid == "compost" else 0, d=d)
        if best is None or d < best["d"]:
            best = row
    return best


def food_stores(ctx, area, skip=None):
    """[(pos, rot)] the stores of the place hold — not the compost's own, not a pile (the heap), not the cellar's (27.10
    Железный Брод: Велимир's «гниль из хранилища в компост» walked to the cellar's vessel and stood on its roof) — most
    first."""
    out = []
    try:
        import stocks
        shut = stocks.behind_seal(getattr(ctx, "data", None))
    except Exception:      # noqa: BLE001
        shut = set()
    for s in (area or {}).get("stores") or []:
        p = [int(v) for v in (s.get("pos") or [])[:3]]
        if s.get("kind") not in STORE_KINDS or not p or (skip and p == skip) or tuple(p) in shut or seen_empty(ctx, p):
            continue
        n = _rot(s.get("items"))
        if n >= STORE_MIN:
            out.append((p, n))
    return sorted(out, key=lambda x: -x[1])


# ---- what to do ----

def put_steps(ctx, area, n):
    """The steps that put n rot from the bag into the compost, and where in words; ([], None) when there is no place."""
    to = designated(ctx)
    if to:
        return [{"do": "store", "what": "=rot", "pos": to}], "в хранилище компоста %d %d %d" % tuple(to)
    b = barrel(ctx, area)
    if b and not b["sealed"] and not b["compost"] and b["rot"] < BATCH:
        k = min(n, BATCH - b["rot"])
        steps = [{"do": "barrel", "pos": b["pos"], "put": "rot:%d" % k}]
        if b["rot"] + k >= BATCH:
            steps[0]["seal"] = True
        rest = n - k
        h = heap(ctx)
        if rest > 0 and h and not heap_full(area, h, ctx):
            steps.append({"do": "lay", "what": "rot", "cells": heap_cells(h), "optional": True})
        return steps, "в компостную бочку %d %d %d" % tuple(b["pos"])
    h = heap(ctx)
    if h and not heap_full(area, h, ctx):
        return [{"do": "lay", "what": "rot", "cells": heap_cells(h)}], "в компостную кучу у огорода %d %d %d" % tuple(h["at"][:3])
    return [], None


def heap_full(area, rec, ctx=None):
    """The heaps take no more rot: a deed found them full after the census, or the census sees them full."""
    return seen_full(ctx) or area is not None and heap_room(area, rec) <= 0


def _aside(rt, key):
    return rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time()


def _set_aside(rt, key, sec=AGAIN):
    rt.st.setdefault("aside", {})[key] = time.time() + sec


SMALL_GARDEN = 12          # a garden this far from its middle to a corner: the heap's place looked for round its middle


def site_point(ctx):
    """[x, z] the heap's place is looked for round: by the heap already there when it is full; by a small garden's middle;
    by a big garden's edge toward the centre, a few steps out (16.11 «Проба» e176: валундрагм's garden is 27×69, every
    place `site` offered within 16 m of its middle lay on the garden and was let go — «найти место под компостную кучу»
    was «сделано» for Василиса and Ярополк and «не вышло» for Марфа, and no heap was ever written on the board); else the
    centre."""
    h = heap(ctx)
    if h:
        last = heaps(h)[-1]
        return [last["at"][0] + last.get("w", W) // 2, last["at"][2] + last.get("d", D) // 2]
    g = garden(ctx)
    c = ctx.center()
    if g:
        x1, z1, x2, z2 = min(g[0], g[2]), min(g[1], g[3]), max(g[0], g[2]), max(g[1], g[3])
        m = middle([x1, z1, x2, z2])
        if math.hypot(x2 - m[0], z2 - m[1]) <= SMALL_GARDEN or not c:
            return m
        q = [min(max(c[0], x1), x2), min(max(c[-1], z1), z2)]       # the garden's point nearest the centre
        if q == [c[0], c[-1]]:                                       # the centre in the garden: its nearest edge
            sides = [(c[0] - x1, [x1, c[-1]]), (x2 - c[0], [x2, c[-1]]), (c[-1] - z1, [c[0], z1]), (z2 - c[-1], [c[0], z2])]
            q = min(sides)[1]
            return [int(q[0] + (4 if q[0] == x2 else -4 if q[0] == x1 else 0)), int(q[1] + (4 if q[1] == z2 else -4 if q[1] == z1 else 0))]
        d = math.hypot(c[0] - q[0], c[-1] - q[1])
        k = min(4.0, d) / d if d else 0
        return [int(round(q[0] + (c[0] - q[0]) * k)), int(round(q[1] + (c[-1] - q[1]) * k))]
    return [c[0], c[-1]] if c else None


def site_deed(ctx, rt):
    """The heap's place: a bare level W×D by the garden (by the centre with no garden), found by the mod's `site` — or one
    more beside the heap that is full (MAX_HEAPS at most). The place found is the village's (the board's done «compost»);
    none found — no resident of the village looks again for SITE_AGAIN (the board's NO_SITE)."""
    import routine as r
    near = site_point(ctx)
    now = time.time()
    if not near or rt is None or rt.flag("compost-site-at", 0) > now:
        return None
    try:
        if float(ctx.done(NO_SITE) or 0) > now:
            return None
    except (TypeError, ValueError):
        pass
    had = heap(ctx)
    if had and (len(heaps(had)) >= MAX_HEAPS or not heap_full(census_area(ctx), had, ctx)):
        return None                             # (the heaps not full: no other one yet)

    def none_found(state, c, why):
        state.set_flag("compost-site-at", time.time() + SITE_AGAIN)
        import village
        village.set_done(c.data, c.vid, NO_SITE, round(time.time() + SITE_AGAIN), c.name(c.id),
                         "места под компостную кучу у огорода не нашлось: %s" % why)

    def found(state, c, msg):
        spot = pick_site(c, msg)
        if spot is None:
            none_found(state, c, "все предложенные места — на огороде, участках, у складов или у костра")
            return
        import village
        cur = r.board_done(c.data, c.vid, KEY)
        cur = cur if isinstance(cur, dict) and isinstance(cur.get("at"), list) else None
        if cur and len(heaps(cur)) >= MAX_HEAPS:
            return                              # (another resident laid one meanwhile)
        row = {"at": spot, "w": W, "d": D, "by": c.name(c.id), "t": round(time.time())}
        if cur:
            rec = dict(cur)
            rec["more"] = list(cur.get("more") or []) + [row]
            text = "ещё одна компостная куча рядом с полной: %d %d %d" % tuple(spot)
        else:
            rec, text = row, "место под компостную кучу у огорода: %d %d %d" % tuple(spot)
        village.set_done(c.data, c.vid, KEY, rec, c.name(c.id), text)
        village.set_done(c.data, c.vid, NO_SITE, None)
        if cur:
            mark_seen(c, full=False)            # the new heap's room: the heaps are not full now
    what = "место под ещё одну компостную кучу — та полна" if had else "найти место под компостную кучу у огорода (гниль — не в короба с едой)"
    return r.Deed("compost-site", what,
                  ["site", "w=%d" % (W + 2), "d=%d" % (D + 2), "h=2", "x=%d" % near[0], "z=%d" % near[-1], "r=16", "n=12"],
                  ok=r"at -?\d+,", done=found, fail=lambda state, c, msg: none_found(state, c, (msg or "")[:120]),
                  quiet=True, claim=True)


def pick_site(ctx, msg):
    """Of the places `site` offers (a margin of one round each), the first off the garden, the plots, the stores and the
    square round the fire."""
    found = [[int(a) + 1, int(b), int(c) + 1] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
    view = getattr(ctx, "view", None) or {}
    boxes = [[int(v) for v in p["area"][:4]] for p in view.get("plots") or [] if isinstance(p.get("area"), list)]
    g = garden(ctx)
    if g:
        boxes.append(g)
    boxes += heap_boxes(ctx)                    # (a heap beside the full one, not on it)
    c0 = ctx.center()
    for at in found:
        box = [at[0], at[2], at[0] + W - 1, at[2] + D - 1]
        if c0 and math.hypot(max(box[0] - c0[0], 0, c0[0] - box[2]), max(box[1] - c0[-1], 0, c0[-1] - box[3])) < 6:
            continue
        try:
            import cellartree
            if cellartree.box_on_approach(ctx, box):
                continue                # the way down to the cellar stays free (27.10)
        except Exception:      # noqa: BLE001
            pass
        if any(not (box[2] + 1 < min(b[0], b[2]) or max(b[0], b[2]) < box[0] - 1 or box[3] + 1 < min(b[1], b[3])
                    or max(b[1], b[3]) < box[1] - 1) for b in boxes):
            continue
        if any(box[0] - 1 <= s["pos"][0] <= box[2] + 1 and box[1] - 1 <= s["pos"][-1] <= box[3] + 1
               for s in view.get("stores") or [] if s.get("pos")):
            continue
        return at
    return None


def nodes(ctx, rt):
    """(importance, Deed): the rot of the bag and of the stores of food into the compost; the barrel filled, sealed and
    emptied onto the garden."""
    if rt is None or ctx.vid is None and not designated(ctx):
        return                                  # the base: only a store the owner named for it
    area = census_area(ctx)
    carried = ctx.count(r"^rot$")
    stores = food_stores(ctx, area, designated(ctx)) if area else []
    b = barrel(ctx, area) if area else None
    h = heap(ctx)
    if not carried and not stores and not (b and (b["compost"] or b["rot"] or h and sum(heap_rot(area, h).values()))):
        return
    import routine as r
    here = ctx.pos()
    spot = place_pos(ctx, area, b)
    steps, where = put_steps(ctx, area, max(carried, 1))
    if not steps:
        # No heap yet, or the heaps full and the barrel taking none: a heap's place (one more beside the full one); the
        # barrel's turn below too (16.11 e176 Зарево: the heap full, no place for the rot ever again — «placed 0 of 6»).
        d = site_deed(ctx, rt)
        if d is not None and _near(here, spot or (ctx.center() and [ctx.center()[0], 0, ctx.center()[-1]])):
            yield IMP_CHORE, d
        if b and not _aside(rt, "compost-barrel") and _near(here, b["pos"]):
            d = barrel_deed(ctx, rt, area, b)
            if d is not None:
                yield IMP_CHORE, d
        return
    tight = int(ctx.used() or 0) >= 15
    if carried and (tight or carried >= RIPE and _near(here, spot)) and not _aside(rt, "compost-put"):
        steps, where = put_steps(ctx, area, carried)
        yield (IMP_TIGHT if tight else IMP_CHORE), r.Deed(
            "compost-put", "гниль ×%d из сумки — %s" % (carried, where), ["raw", _seq(steps, "гниль в компост")],
            ok=r"placed [1-9]|put [1-9]|sealed", done=lambda s, c, m: _after(c, m),
            fail=lambda s, c, m: (_after(c, m), _set_aside(s, "compost-put")))
        return
    # (one free place takes a stack of 64 rot: «Железный Брод» 26.10 — the bags 15 of 16 all day)
    if stores and not _aside(rt, "compost-stores") and int(ctx.used() or 0) <= 15 and _near(here, stores[0][0]):
        pos, n = stores[0]
        # Only what the place takes now: the rest stayed in the hand with the heap full (e176 Забава: ×64 for 6 cells).
        k = min(n, BATCH, room(ctx, area))
        if k > 0:
            steps, where = put_steps(ctx, area, k)
            take = [{"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": 2.5, "optional": True},
                    {"do": "take", "what": "=rot", "n": k, "pos": pos}]
            yield IMP_CHORE, r.Deed(
                "compost-stores", "гниль ×%d из хранилища %d %d %d (там еда) — %s" % ((k,) + tuple(pos) + (where,)),
                ["raw", _seq(take + steps, "гниль из хранилища в компост")], claim=True,
                ok=r"placed [1-9]|put [1-9]|sealed",
                done=lambda s, c, m, pos=pos, last=(k >= n): _after(c, m, pos, last),
                fail=lambda s, c, m, pos=pos, last=(k >= n): (_after(c, m, pos, last), _set_aside(s, "compost-stores")))
            return
    if b and not _aside(rt, "compost-barrel") and _near(here, b["pos"]):
        d = barrel_deed(ctx, rt, area, b)
        if d is not None:
            yield IMP_CHORE, d


def _after(c, msg, pos=None, last=False):
    """What a deed of the rot found, for the village till the next census: the heaps full (the lay stopped with rot in
    hand), the store at pos with no rot left (its last taken, or «no matching items»)."""
    try:
        empty = None
        if pos is not None:
            took = re.search(r"took rot x(\d+)", msg or "")
            if re.search(r"no matching items in the container|took nothing", msg or "") or took and last:
                empty = pos
        full = True if laid_full(msg) else None
        if full or empty is not None:
            mark_seen(c, full=full, empty=empty)
    except Exception:      # noqa: BLE001
        pass


def place_pos(ctx, area, b=None):
    """[x, y, z] of the compost place (its store, barrel or heap), None when it has none yet."""
    to = designated(ctx)
    if to:
        return to
    if b:
        return b["pos"]
    h = heap(ctx)
    return list(h["at"][:3]) if h else None


def _near(here, pos):
    """The body is about the place (the village, not the forest): a chore of the compost is not walked to from afar."""
    return bool(here and pos) and geom.flat(here, pos) <= HOME_R


def barrel_deed(ctx, rt, area, b):
    """The compost barrel's turn: the compost out and onto the garden; the heap's rot into it up to 64 and sealed."""
    import routine as r
    g = garden(ctx)
    if not b["sealed"] and b["compost"]:
        steps = [{"do": "barrel", "pos": b["pos"], "take": True}]
        if g:
            steps.append({"do": "sow", "fertilize": True, "what": "compost", "n": 1, "area": g, "optional": True})
        return r.Deed("compost-out", "компост из бочки ×%d — удобрить огород" % b["compost"], ["raw", _seq(steps, "компост на огород")],
                      ok=r"took [1-9]", claim=True, fail=lambda s, c, m: _set_aside(s, "compost-barrel"))
    h = heap(ctx)
    if b["sealed"] or not h:
        return None
    piles = {p: n for p, n in heap_rot(area, h).items() if n > 0}
    want = BATCH - b["rot"]
    if want <= 0:
        return r.Deed("compost-seal", "запечатать компостную бочку: в ней %d гнили" % b["rot"],
                      ["raw", _seq([{"do": "barrel", "pos": b["pos"], "seal": True}], "компост: запечатать")],
                      ok=r"sealed", claim=True, fail=lambda s, c, m: _set_aside(s, "compost-barrel"))
    if sum(piles.values()) < want or int(ctx.used() or 0) > 15:
        return None                             # not a batch yet: the heap grows first
    takes, got = [], 0
    for p, n in sorted(piles.items()):
        if got >= want:
            break
        k = min(n, want - got)
        takes.append({"do": "take", "what": "=rot", "n": k, "pos": list(p)})
        got += k
    steps = takes + [{"do": "barrel", "pos": b["pos"], "put": "rot:%d" % want, "seal": True}]
    return r.Deed("compost-fill", "гниль из кучи — в бочку до %d и запечатать (через 480 ч — 16 компоста)" % BATCH,
                  ["raw", _seq(steps, "компост: бочка")], ok=r"sealed", claim=True,
                  fail=lambda s, c, m: _set_aside(s, "compost-barrel"))


def _seq(steps, label):
    import json
    return json.dumps({"do": "seq", "label": label, "steps": steps}, ensure_ascii=False)
