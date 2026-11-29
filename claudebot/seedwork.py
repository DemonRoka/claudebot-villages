"""Seeds from the wild crops round the village (25.10, the player through the steward of «Железный Брод»: «чтобы у НПС
появились семена, им нужно ломать ещё не дозревшие овощи в округе — там есть шанс выпадения семян. Если с продуктами
и запасами всё в порядке, можно их разрушить, не дожидаясь вырастания, чтобы быстрее засадить огород»).

The game (blocktypes/plant/crop/*.json dropsByType): a crop broken at any stage before its last two drops its seed
with 0.7 on average, at its last but one 0.99 and some of its food, ripe 1.2 and all its food (the stand 25.10: `dig`
by 36 wild crops — 27 seeds). A crop cannot be moved whole (BlockCrop: drops only). `harvest all=true` takes only
farmland («no farmland»), `forage` only the ripe ones — so the unripe wild crops are broken for their seeds too (e17,
12.11: «зрелые и незрелые»), unless the village has food for less than FOOD_DAYS. As a player: the garden
looked at first (how many beds stand empty — `harvest look=true`), the body out round the village ring after ring (RINGS,
as the prospector walks chunks), a look with its own eyes at each spot (`see … wild=true`: what stands on farmland is a
bed, not wild), the nearest patch broken (`dig`, the
drops picked up), the seeds sown on the empty beds (what ripens in time, farmseason) — the occupation «семена»; the
tree `хочу семена` only gathers (gather); the dispatcher's need «семена» when the garden's beds stand empty and the
village has no seeds for them.
"""
import math
import re
import time

import farmseason
import foragespots
import jsonio
import thresholds

FOOD_DAYS = thresholds.FOOD_DAYS_UNRIPE  # 1.0: food of the village for this many days: the unripe go for their seeds too (12.11, e17:
                        # «собирать семена, зрелые и незрелые культуры»; below a day the hungry keep the ripe for food)
FAR = 128               # (the eyes' reach: what one look sees under the sky)
PATCH = 12              # a patch: the crops within this of the first one
DIG_AT_ONCE = 24
LOOK_EVERY = 1800       # the garden's empty beds looked at again after this long
FIND_REST = 2 * 3600    # a spot looked over: not looked over again for this long
GONE_REST = 6 * 3600    # a crop broken or found not wild: not taken for one again for this long
SEEDS_ENOUGH = 48       # this many more seeds in the bag than at the start: enough for now (what does not go in)
DONE_KEY = "garden-empty"   # the village's board: the garden's empty beds by the last look {area, n, beds, at}
# Where the body looks from, as a player walks out (e17; the prospector's rings, prospector.py): the centre, then rings
# RING_STEP apart, a spot every ~RING_STEP along each — one look from a spot sees the surface FAR round it.
RING_STEP = 96
RINGS = 5               # out to 480 m
SPOT_NEAR = 12          # this near to a spot: looked from here
SOW_BATCH = 12          # seeds in the bag that ripen sown now: sown, the gathering goes on after


def _flag(rt):
    return dict(rt.flag("seed-work") or {})


def _set(rt, **kv):
    w = _flag(rt)
    w.update(kv)
    rt.set_flag("seed-work", w)


def stage_ripe(crop, stage):
    p = farmseason.CROPS.get(crop)
    return p is not None and stage >= p[3]


def _inside(c, areas):
    return any(a[0] <= c[0] <= a[2] and a[1] <= c[2] <= a[3] for a in areas)


def patch_of(found, at):
    """The crops of one patch: the nearest of `found` to `at` and those within PATCH of it (2 up or down)."""
    if not found:
        return []
    first = min(found, key=lambda c: math.dist([c[0], c[2]], [at[0], at[-1]]))
    return [c for c in found if abs(c[0] - first[0]) <= PATCH and abs(c[2] - first[2]) <= PATCH
            and abs(c[1] - first[1]) <= 2]


def scan_box(patch):
    xs, ys, zs = [c[0] for c in patch], [c[1] for c in patch], [c[2] for c in patch]
    return [min(xs), min(ys) - 1, min(zs), max(xs), max(ys), max(zs)]


def spots(center, rings=RINGS, turn=0):
    """[(x, z, ring metres)] where the body looks from, nearest ring first: the centre, then RINGS rings. `turn` (the
    resident's id) starts each ring on another side — two gardeners fan out, not walk one round together (e17 live:
    Лука and Василиса both went for the same wild turnip)."""
    out = [(int(center[0]), int(center[-1]), 0)]
    for k in range(1, rings + 1):
        rad = k * RING_STEP
        n = max(6, int(round(2 * math.pi * rad / RING_STEP)))
        start = (int(turn or 0) * 0.618034) % 1.0       # (a golden step: every id another side of the ring)
        for i in range(n):
            a = 2 * math.pi * (i / n + start)
            out.append((int(round(center[0] + rad * math.cos(a))), int(round(center[-1] + rad * math.sin(a))), rad))
    return out


def food_days(ctx):
    import commonboard
    d = commonboard.food_days(ctx)
    return float(d) if d is not None else 0.0      # (no census: the unripe are left alone)


def garden_area(ctx):
    """The garden to sow: one's own plot «огород» on the board, else the village's (done «garden»), else a garden plot of
    a neighbour (the village's beds: 25.10 Железный Брод, Забава's 53 beds «записаны огородом деревни»), or None."""
    plots = [p for p in ctx.view.get("plots") or [] if "огород" in str(p.get("purpose") or "") and p.get("area")]
    mine = next((p for p in plots if str(p.get("bot")) == str(ctx.id)), None)
    if mine:
        return list(mine["area"])
    g = (ctx.view.get("done") or {}).get("garden")
    if isinstance(g, list) and len(g) == 4:
        return list(g)
    return list(plots[0]["area"]) if plots else None


def plot_areas(ctx):
    areas = [list(p["area"]) for p in ctx.view.get("plots") or [] if p.get("area")]
    g = garden_area(ctx)
    return areas + [g] if g else areas


def empty_beds(ctx, area=None, now=None):
    """(empty beds, beds) of the garden by the last look of anybody of the village (the board's done «garden-empty»), or
    None when not looked at within LOOK_EVERY."""
    rec = (ctx.view.get("done") or {}).get(DONE_KEY)
    now = time.time() if now is None else now
    if not isinstance(rec, dict) or now - float(rec.get("at") or 0) > LOOK_EVERY:
        return None
    if area is not None and list(rec.get("area") or []) != list(area):
        return None
    return int(rec.get("n") or 0), int(rec.get("beds") or 0)


def look_words(msg):
    """(empty, beds) of the mod's harvest look («53 beds: 0 ripe; …; 22 empty (…)»), or None."""
    b = re.search(r"(\d+) beds", msg or "")
    if not b:
        return None
    e = re.search(r"(\d+) empty", msg or "")
    return (int(e.group(1)) if e else 0), int(b.group(1))


def _record(c, area, empty, beds):
    import village
    if getattr(c, "vid", None) is None:
        return
    try:
        village.set_done(c.data, c.vid, DONE_KEY, {"area": list(area), "n": int(empty), "beds": int(beds),
                                                   "at": round(time.time())})
    except Exception:      # noqa: BLE001 — the board busy: the next look writes it
        pass


def _gone(w, now):
    return {k: v for k, v in (w.get("gone") or {}).items() if float(v) > now}


def _key(c):
    return "%d,%d,%d" % (c[0], c[1], c[2])


def _known(ctx, w, now):
    """(cells of a patch looked at, crops found and not yet looked at) the body may take now (the unripe only with food
    for FOOD_DAYS), and the spot `find` looks from next (or None: all looked over lately)."""
    gone = _gone(w, now)
    areas = plot_areas(ctx)
    unripe_ok = food_days(ctx) >= FOOD_DAYS
    ok = lambda c: _key(c) not in gone and (unripe_ok or stage_ripe(c[3], c[4]))     # noqa: E731
    cells = [c for c in w.get("cells") or [] if ok(c)]
    found = [c for c in w.get("found") or [] if ok(c) and not _inside(c, areas)]
    center = ctx.center() or ctx.pos()
    rested = w.get("spots") or {}
    spot = next((s for s in spots(center, turn=getattr(ctx, "id", 0)) if float(rested.get("%d,%d" % s[:2]) or 0) <= now),
                None) if center else None
    return cells, found, spot


def gather(ctx, rt):
    """The wild crops' seeds into the bag, as a player gets them: out round the village ring by ring (RINGS), at each
    spot a look with its own eyes (`see … wild=true`: what stands on farmland is a bed), the crops of the nearest patch
    seen broken — ripe and unripe (e17, 12.11: «нужно самостоятельно начать ходить по округе и собирать семена,
    зрелые и незрелые культуры»), the drops picked up."""
    from routine import Deed
    now = time.time()
    w = _flag(rt)
    cells, found, spot = _known(ctx, w, now)
    here = ctx.pos() or ctx.center()
    # 2. Crops seen (the eyes tell the wild ones): the nearest patch of them taken to break.
    if not cells and found:
        patch = patch_of(found, here)
        keys = {_key(p) for p in patch}
        _set(rt, cells=patch, found=[x for x in (w.get("found") or []) if _key(x) not in keys])
        cells = patch
    # 1. The crops of a patch: broken as a player breaks them, the drops picked up.
    if cells:
        batch = cells[:DIG_AT_ONCE]

        def dug(r, c, msg, batch=batch):
            g = _gone(_flag(r), time.time())
            for b in batch:
                g[_key(b)] = time.time() + GONE_REST
            _set(r, gone=g, cells=[x for x in (_flag(r).get("cells") or []) if _key(x) not in g])
        ripe = sum(1 for c in batch if stage_ripe(c[3], c[4]))
        what = farmseason.names(sorted({c[3] for c in batch}))
        yield Deed("seed-dig-%d-%d" % (batch[0][0], batch[0][2]),
                   "сломать дикие %s ради семян (%d, спелых %d)" % (what, len(batch), ripe) if ripe < len(batch)
                   else "собрать спелые дикие %s (%d)" % (what, len(batch)),
                   ["dig", "cells=" + str([c[:3] for c in batch]).replace(" ", ""), "only=crop-"],
                   ok=r"dug [1-9]", done=dug, fail=dug, claim=True)   # (one gardener a patch: the other leaves it)
        return
    # 3. Out round the village, ring after ring: walk to the spot, then look round from there.
    if spot is None:
        return
    sx, sz, ring = spot
    key = "%d,%d" % (sx, sz)

    def rest(rr, key=key):
        s = dict(_flag(rr).get("spots") or {})
        s[key] = time.time() + FIND_REST
        _set(rr, spots=s)

    if here and math.dist([here[0], here[-1]], [sx, sz]) > SPOT_NEAR:
        def failed(rr, c, msg, key=key):
            if not re.search(r"interrupted|stopped by order|replaced by order", msg or ""):
                lost(rr, c)                 # (no way there: that spot is left for a while, the next one taken)

        def lost(rr, c, key=key, sx=sx, sz=sz, ring=ring):
            """The way to the spot did not come out: it rests, and so do the spots behind it (the same ring and the outer
            ones within a ring step of it) — e42: five in a row, each a half-minute walk to «cannot get closer to 48888 114
            60616», the same river in front of all of them."""
            s = dict(_flag(rr).get("spots") or {})
            until = time.time() + FIND_REST
            s[key] = until
            ctr = (c.center() or c.pos()) if c is not None and hasattr(c, "center") else None
            if ctr:
                for x, z, rg in spots(ctr, turn=getattr(c, "id", 0)):
                    if rg >= ring and math.dist([x, z], [sx, sz]) <= RING_STEP * 1.1:
                        s["%d,%d" % (x, z)] = until
            _set(rr, spots=s)

        def walked(rr, c, msg, sx=sx, sz=sz):
            # A walk of several legs ends «done» with its last one «skipped (cannot get closer…)»: not at the spot, though
            # nothing failed (e42: the same 48609,60833 taken three times, each «done» 130 m short of it).
            if not foragespots.reached(msg, sx, sz, near=SPOT_NEAR + 6):
                failed(rr, c, msg)
        yield Deed("seed-walk-%d-%d" % (sx, sz), "пройти к %d,%d — поискать дикие овощи и злаки (%d м от деревни)"
                   % (sx, sz, ring), ["go", "%d,%d" % (sx, sz)], fail=failed, done=walked, quiet=True)
        return
    areas = plot_areas(ctx)

    def seen(rr, c, msg, key=key, areas=areas):
        import seewords
        if "loading now" in (msg or ""):
            return                          # (the land loads: looked again)
        g = _gone(_flag(rr), time.time())
        rows, _ = seewords.rows(msg)
        new = []
        for x, y, z, code, _d, _r in rows:
            m = re.match(r"^(?:game:)?crop-([a-z]+)-(\d+)$", code)
            if m and _key([x, y, z]) not in g and not _inside([x, y, z], areas):
                new.append([x, y, z, m.group(1), int(m.group(2))])
        old = [x for x in (_flag(rr).get("found") or []) if _key(x) not in {_key(n) for n in new}]
        rest(rr)
        _set(rr, found=old + new)

    yield Deed("seed-look-%d-%d" % (sx, sz), "осмотреться у %d,%d: дикие овощи и злаки" % (sx, sz),
               ["see", "kind=block", "what=crop-", "wild=true", "n=32"], done=seen, fail=lambda rr, c, msg: rest(rr),
               quiet=True)


def deeds(ctx, rt, occ=None):
    """The occupation's deeds: the garden looked at (its empty beds), the seeds in the bag that ripen sown on them once
    there are enough or no more to get, else gathered (gather)."""
    from routine import Deed
    now = time.time()
    w = _flag(rt)
    center = ctx.center() or ctx.pos()
    area = garden_area(ctx)
    if not center or not area:
        return
    fc = farmseason.forecast(ctx.data, [(area[0] + area[2]) / 2.0, (area[1] + area[3]) / 2.0])
    if farmseason.winter_idle(fc):
        return
    # 1. The garden: how many of its beds stand empty (a look, as the gardener's).
    beds = empty_beds(ctx, area, now)
    if beds is None:
        def looked(r, c, msg, area=area):
            got = look_words(msg)
            if got:
                _record(c, area, got[0], got[1])
        yield Deed("seed-garden-look", "посмотреть, сколько грядок пустует", ["harvest", "area=%d,%d,%d,%d" % tuple(area),
                   "look=true"], ok=r".", done=looked, fail=looked, fine=r"\d+ beds", quiet=True)
        return
    empty = beds[0]
    if empty <= 0:
        return
    # 2. The seeds in the bag that ripen sown now: on the empty beds once there are enough of them or nothing more to get.
    import gardensite
    kinds = gardensite.ripe_kinds(fc, ctx.bag())
    have = sum(kinds.values())
    cells, found, spot = _known(ctx, w, now)
    more = bool(cells or found or spot)
    # (a batch sown as soon as it is gathered — a bed sown now gives its seeds back at harvest; e17: the rings out to
    # RINGS take hours)
    if kinds and (have >= min(empty, SOW_BATCH) or not more) and w.get("sown") != [have, empty]:
        def sown(r, c, msg, area=area, stamp=[have, empty], beds=beds):
            _set(r, sown=stamp)
            m = re.search(r"sowed (\d+)", msg or "")
            if "no empty" in (msg or ""):
                _record(c, area, 0, beds[1])
            elif m:
                _record(c, area, max(0, stamp[1] - int(m.group(1))), beds[1])
        yield Deed("seed-sow", "посеять собранные семена на пустые грядки (%s)" % farmseason.names(sorted(kinds)),
                   ["sow", "area=%d,%d,%d,%d" % tuple(area), "fetch=false",
                    "what=" + "|".join("seeds-" + k for k in sorted(kinds))],
                   ok=r"sowed [1-9]", done=sown, fail=sown)
        return
    if have >= empty:
        return                      # (seeds for every empty bed, sown or not taken by the beds: nothing to break more for)
    yield from gather(ctx, rt)


def why_nothing(ctx, rt=None):
    """In words, why the occupation found nothing to do."""
    area = garden_area(ctx)
    if not area:
        return "огорода нет: семена сеять некуда (сначала огород — занятие «огород»)"
    fc = farmseason.forecast(ctx.data, [(area[0] + area[2]) / 2.0, (area[1] + area[3]) / 2.0])
    if farmseason.winter_idle(fc):
        return "сеять сейчас впустую — " + farmseason.field_words(fc)
    beds = empty_beds(ctx, area)
    if beds is not None and beds[0] <= 0:
        return "пустых грядок нет: огород засеян"
    days = food_days(ctx)
    if days < FOOD_DAYS:
        return ("еды у деревни на %.1f дня: недозрелое на семена не ломаю, а спелых диких культур в %d м не нашлось"
                % (days, RINGS * RING_STEP + FAR))
    return ("диких овощей и злаков в %d м вокруг деревни больше не видно (осмотрено с %d мест)"
            % (RINGS * RING_STEP + FAR, len(spots([0, 0]))))


# ---- the village's seed gap, said in every turn while it lasts (e17) ----
# 12.11 «Проба» e17: after e12 the gap was a think-tree question once (18:28) — Василиса read «семена дают дикие
# растения», looked nowhere («у центра не видно ни одного»), and the elder's fence took the evening; all four said «семян
# нет» and nobody looked, with wild rye and parsnips 110–140 m off and the rye already in the residents' shared memory.
# So the gap stays on the purpose line of every turn while the village has a garden at sowing time and no seeds anywhere
# (the stores of its place, its residents' bags), with what the village remembers of wild crops — knowledge, not orders.

GAP_FAR = 200           # remembered wild crops this far from the centre are named
GAP_PLACES = 3


def _bot_state(data, entry):
    import os
    rel = entry.get("state") or "claudebots/%d/state.json" % int(entry.get("id", 0))
    return jsonio.read(os.path.join(data, *rel.split("/"))) or {}


def _sowing(date):
    """Sowing time by the game's date in a state («10 мая 1 года, 8:00»), as routine.sowing_time; None unknown."""
    try:
        import routine
        from types import SimpleNamespace
        return bool(routine.sowing_time(SimpleNamespace(state=lambda bid=None: {"date": date})))
    except Exception:      # noqa: BLE001
        return None


def remembered_wild(data, center, areas, now=None):
    """[(code, [x, y, z], metres from the centre)] of the wild crops the residents saw (poimemory), not on the village's
    beds, within GAP_FAR, one row a place (NEAR), nearest first, at most GAP_PLACES."""
    import poimemory
    rows = [r for r in poimemory.load(data) if str(r.get("code") or "").startswith("crop-")
            and not _inside([r["pos"][0], r["pos"][1], r["pos"][2]], areas)]
    out = []
    for r in sorted(rows, key=lambda r: -float(r.get("t") or 0)):
        x, y, z = (int(v) for v in r["pos"])
        d = math.hypot(x - center[0], z - center[-1])
        if d > GAP_FAR or any(abs(x - p[0]) <= 8 and abs(z - p[2]) <= 8 for _, p, _ in out):
            continue
        out.append((r["code"], [x, y, z], d))
    return sorted(out, key=lambda o: o[2])[:GAP_PLACES]


def gap_words(data, board, v, now=None):
    """The line of the seed gap for the purpose of village v, or '' (no garden, not sowing time, seeds somewhere)."""
    import stocks
    from types import SimpleNamespace
    area = garden_area(SimpleNamespace(view=v, id=None))
    center = v.get("center")
    if not area or not center:
        return ""
    members = {str(k): m for k, m in (board.get("members") or {}).items()
               if m.get("village") == v.get("id") and str(k).isdigit()}
    import ctl
    import os
    entries = {str(e.get("id")): e for e in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []}
    date = None
    for k in members:
        st = _bot_state(data, entries.get(k) or {"id": int(k)})
        date = date or st.get("date")
        b = st.get("bot") or {}
        for i in (b.get("bag") or []) + (b.get("packs") or []):
            if isinstance(i, dict) and re.match(r"^seeds-[a-z]+$", str(i.get("code") or "")):
                return ""
    if not _sowing(date):
        return ""
    key = "village-%s" % v.get("id")
    for a in (stocks.census(data) or {}).get("areas") or []:
        if a.get("key") != key:
            continue
        for s in a.get("stores") or []:
            if any(re.match(r"^seeds-[a-z]+$", str(c)) and n for c, n in (s.get("items") or {}).items()):
                return ""
    areas = [list(p["area"]) for p in v.get("plots") or [] if p.get("area")] + [area]
    known = remembered_wild(data, center, areas, now)
    words = ("Семян у деревни нет — ни на складах, ни в сумках жителей, а огород у %d,%d ждёт посева. Семена роняют "
             "сломанные растения, и дикие тоже, спелые и зелёные; «где дикие культуры» показывает, что видно оттуда, где "
             "стоишь; распорядок огородников сам обходит округу кругами (routine off seed — не надо)"
             % ((area[0] + area[2]) // 2, (area[1] + area[3]) // 2))
    if known:
        import farmseason
        def name(code):
            m = re.match(r"^crop-([a-z]+)-", code)
            return farmseason.RU.get(m.group(1), m.group(1)) if m else code
        words += "; помнят жители: " + ", ".join("%s у %d %d %d (%d м от центра)" % (name(c), p[0], p[1], p[2], d)
                                                   for c, p, d in known)
    return " (" + words + ".)"
