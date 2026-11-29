"""Find a grove for ordinary small stick needs, without felling its trees."""
import math
import re
import time

import geom

SOURCE = "sticks-source"
BAD = "sticks-unavailable"
SEARCH = "sticks-search"
WORK = "sticks-grove"  # Old local-only "sticks" may still have a long failed-search cooldown.


def distance(a, b):
    return geom.flat(a, b)


SHARED = "sticks-grove"     # unreachable.json: a grove nobody of the village got sticks from (shared, 15 min doubling to 6 h)
GROVE = 24                  # a grove: the trees within this of its point


def shared_bad(data, point, now=None):
    """True while a grove within GROVE of the point is in the village's shared record of groves that gave no sticks
    (15.11 e130 «Проба»: Марфа at 12:54, Василиса at 13:48 — «no reachable leaves among 2 inspected trees within 24 m of 48710
    113 60794»; the same three groves, each walked to by every resident in turn, each for half an hour's memory of its own)."""
    if not data:
        return False
    import unreachable
    now = time.time() if now is None else now
    return any(math.dist([point[0], point[-1]], p) <= GROVE for p in unreachable.active(data, SHARED, now))


def available(rt, point, now, data=None):
    data = data if data is not None else getattr(rt, "data", None)
    return not shared_bad(data, point, now) and all(rec.get("until", 0) <= now or distance(point, rec["pos"]) > 24
                                                    for rec in rt.flag(BAD, []))


KEEP = 28                   # the village's own trees by its centre are kept


def centre(ctx, here):
    """(where to look round, how far the kept trees reach): the village's centre — or in the wild, with no village, where
    it stands and no one's trees to keep (20.10 lab: «хворост» with no village found nothing to do at all)."""
    c = ctx.center()
    if c:
        return c, KEEP
    return ([here[0], here[-1]] if here else None), 0


def choose(ctx, rt):
    now, here = time.time(), ctx.pos()
    center, keep = centre(ctx, here)
    if not here or not center:
        return None
    saved = rt.flag(SOURCE)
    if saved and available(rt, saved, now, ctx.data):
        return saved
    candidates = []
    for kind, records in (ctx.view.get("finds") or {}).items():
        if not kind.startswith("trees "):
            continue
        for record in records:
            p = record.get("pos")
            if not isinstance(p, list) or len(p) != 3:
                continue
            # Keep the village's decorative trees, and avoid descending into
            # a known deep hollow for a few twigs. Tree height is not a footstep.
            if not keep <= distance(p, center) <= 220 or p[1] < here[1] - 8:
                continue
            if available(rt, p, now, ctx.data):
                candidates.append([int(p[0]), int(p[-1])])
    # A grove that gave sticks to someone of the village lately first (the shared record, `gave`), then the nearest
    good = _good(ctx.data, now)
    return min(candidates, key=lambda p: (not any(math.dist(p, g) <= GROVE for g in good), distance(here, p))) if candidates else None


GOOD = "sticks-ok"          # unreachable.json: a grove that gave sticks (the same record's life: 15 min doubling to 6 h)


def _good(data, now):
    if not data:
        return []
    import unreachable
    return unreachable.active(data, GOOD, now)


def gave(data, point, bot=None):
    """A strip at this grove brought sticks: remembered for the village — the next one goes there before a grove none has
    tried (15.11 e130: five residents each found out for themselves which groves had leaves out of reach)."""
    if not data:
        return
    import unreachable
    now = time.time()
    p = [int(point[0]), int(point[-1])]
    # written on a change only: a grove already on the good list is no new news (a write under a lock each strip, and the
    # term of a good record doubling), and one that gave sticks is no longer one that gave none
    if not any(math.dist(p, g) <= GROVE for g in unreachable.active(data, GOOD, now)):
        unreachable.mark(data, GOOD, p, bot, near=GROVE)
    if any(math.dist(p, b) <= GROVE for b in unreachable.active(data, SHARED, now)):
        unreachable.clear(data, SHARED, p, near=GROVE)


def reject(rt, point, message, data=None):
    now = time.time()
    if "forest area is still loading" in (message or ""):
        rt.st["aside"][WORK] = now + 30
        return
    data = data if data is not None else getattr(rt, "data", None)
    # «no sticks here» (no reachable leaves) is the grove's for the whole village; «no path» is one resident's way — his own
    # half hour below, not the neighbours' (a walk can fail for where he stood)
    no_path = "no path" in (message or "") and "no reachable" not in (message or "")
    if data and not no_path:
        import unreachable
        unreachable.mark(data, SHARED, [int(point[0]), int(point[-1])], getattr(rt, "id", None), near=GROVE)
    records = [r for r in rt.flag(BAD, []) if r.get("until", 0) > now and distance(r["pos"], point) > 24]
    rt.set_flag(BAD, (records + [{"pos": point, "until": now + 1800}])[-12:])
    rt.set_flag(SOURCE, None)
    rt.st["aside"][WORK] = now + 30


def deed(ctx, needed):
    import routine as r
    rt, here = ctx.rt, ctx.pos()
    center, keep = centre(ctx, here)
    if rt is None or not here or not center:
        return None
    # A neighbour carrying sticks to spare is asked first (its routine gives to wants): 17.10 Смоляной Бор, the crafter
    # walked to groves on a cliff for the one stick of a knife ("no path" again and again) while both woodcutters carried 4–6.
    # Only a stick or two (26.11 «Проба» e9: the kiln's 8 asked of the neighbours one by one — a dozen lines in a quarter
    # hour, sticks carried back and forth): a bigger need is gathered at a grove, a few trees at once.
    residents = ctx.residents() if hasattr(ctx, "residents") else []
    if int(needed or 1) <= ASK_MOST and any(b != ctx.id and ctx.count(r"^stick$", b) >= max(1, needed) + 2 for b in residents):
        d = r.want_once(ctx, "stick", max(1, needed), "у соседа есть палки")
        if d is not None:
            return d
    point = choose(ctx, rt)
    if point is None:
        # Discover real trees before walking into an unexplored search area.
        k = int(rt.flag(SEARCH, 0))
        retry = rt.flag("sticks-retry", 0)
        if k >= 8 and time.time() < retry:
            return r.want_once(ctx, "stick", max(1, needed), "на работу: доступная листва пока не найдена")
        if k >= 8:
            k = 0
        angle = math.radians(k * 45)
        ring = 80 if keep or k else 0           # in the wild the first look is round itself
        x, z = int(center[0] + ring * math.cos(angle)), int(center[-1] + ring * math.sin(angle))

        def observed(state, c, message):
            candidates = []
            for match in re.finditer(r"(?m)^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?log-grown-", message or ""):
                p = [int(match[1]), int(match[2]), int(match[3])]
                if p[1] >= here[1] - 8 and distance(p, center) >= keep and available(state, p, time.time(), ctx.data):
                    candidates.append([p[0], p[-1]])
            state.set_flag(SOURCE, min(candidates, key=lambda p: distance(here, p)) if candidates else None)
            state.set_flag(SEARCH, k + 1)
            if k == 7:
                state.set_flag("sticks-retry", time.time() + 1800)

        # No r: the mod looks 24 m round the point, then on up to 512 m, the nearest first (World.cs FindFar) — 16.11 «Проба»
        # e158: with r=48 the rings 80 m out found nothing while Марфа saw a forest 240 m east.
        return r.Deed("sticks-search", "найти рощу с доступной листвой",
                      ["find", "what=log-grown-", "x=%d" % x, "z=%d" % z],
                      done=observed, fail=observed)
    # Selection is persisted, not completion: an interrupted approach resumes
    # the same intention. Never persist a canopy Y as the walking destination.
    if rt.flag(SOURCE) != point:
        rt.set_flag(SOURCE, point)
    failed = lambda state, c, msg: reject(state, point, msg, ctx.data)
    if distance(here, point) > 20 and not at_branchy(rt, point, here):
        return r.Deed(WORK, "дойти до рощи за палками",
                      ["travel", "%d,%d" % tuple(point)], fail=failed)
    d = branchy(ctx, rt, point, here)
    if d is not None:
        return d
    # The grove's own wood, as the board wrote it (26.11 «Проба» e9: on the island the strip took the nearest «tree» in 24 m
    # — a green bamboo, «14 leaves; sticks +0» — beside the kapok the grove was found for); and a few trees at once for a
    # bigger need, as a player strips a grove, not a tree a walk (needs of 8–16 from one tree's 0–6)
    wood = wood_at(ctx, point)
    trees = max(1, min(STRIP_TREES_MOST, -(-int(needed or 1) // STICKS_A_TREE)))
    return r.Deed(WORK, "собрать палки с %s" % ("одного дерева" if trees == 1 else "%d деревьев" % trees),
                  ["strip", "x=%d" % point[0], "z=%d" % point[-1], "r=24", "trees=%d" % trees] + (["wood=" + wood] if wood else []),
                  ok=r"sticks \+[1-9]", fail=failed, done=lambda state, c, msg: gave(ctx.data, point, ctx.id))


STICKS_A_TREE = 4           # sticks a stripped tree gives about (by hand: 0–6 on «Проба» 26.11)
ASK_MOST = 2                # a need this small is asked of a neighbour who carries spare sticks; more — gathered
STRIP_TREES_MOST = 4


def wood_at(ctx, point):
    """The wood of the board's find of trees nearest the grove's point (within GROVE): «kapok» of «trees kapok», or None."""
    best = None
    for kind, records in ((getattr(ctx, "view", None) or {}).get("finds") or {}).items():
        if not str(kind).startswith("trees "):
            continue
        for rec in records or []:
            p = rec.get("pos") if isinstance(rec, dict) else None
            if isinstance(p, list) and len(p) >= 2:
                d = distance(p, point)
                if d <= GROVE and (best is None or d < best[0]):
                    best = (d, str(kind)[len("trees "):].strip())
    return best[1] if best and re.fullmatch(r"[a-z]+", best[1] or "") else None


BRANCHY = "sticks-branchy"
DIG_FROM = 6.0             # the dig of a leaf is begun from this near it, after the walk to it has arrived (branchy)
AT_BRANCHY = 8            # this near a branchy leaf of the grove the bot is at the grove, however far from its point


def at_branchy(rt, point, here):
    """The bot stands at the grove's branchy leaves (within AT_BRANCHY of one of the cells noted for this grove), though more
    than 20 m from the grove's point: the leaves lie up to 24 m round it. Without this the walk to a leaf (`sticks-branchy-go`)
    ended 23 m from the point, the next look sent it back to the point (`travel`), and from there to the leaf again — 19–24 m
    each way every 10 s for minutes, no stick (15.11 «Проба» Марфа, e110: «сдвинулся на 19 м» ×6, «по кругу»)."""
    br = rt.flag(BRANCHY) or {}
    if br.get("at") != point:
        return False
    return any(distance(here, c) <= AT_BRANCHY for c in br.get("cells") or [])


def branchy(ctx, rt, point, here):
    """Branchy leaves at the grove first: a stick from every block dug (12.10, errands.py), where stripping ordinary
    leaves gives one in fifty (13.10 Тихон: «sticks +0» and «no reachable leaves» four times in an hour, groves further
    and further off). Looked for once at each grove, those within reach of the ground dug a few at a time; none — the
    strip as before."""
    import json
    import routine as r
    br = rt.flag(BRANCHY) or {}
    if br.get("at") != point:
        def found(state, c, msg, point=point, y=here[1]):
            hits = []
            for m in re.finditer(r"(?m)^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?leavesbranchy-", msg or ""):
                p = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
                if y - 3 <= p[1] <= y + 4:          # within reach from the ground near, not a high crown
                    hits.append(p)
            state.set_flag(BRANCHY, {"at": point, "cells": hits[:12]})
        return r.Deed("sticks-branchy-find", "найти ветвистую листву у рощи", ["find", "what=leavesbranchy", "r=24"],
                      done=found, fail=found, quiet=True)
    cells = br.get("cells") or []
    if not cells:
        return None
    first = cells[0]
    group = [c for c in cells if math.dist(c, first) <= 4][:6]

    def took(state, c, msg, group=group):
        b = state.flag(BRANCHY) or {}
        b["cells"] = [x for x in b.get("cells") or [] if x not in group]
        state.set_flag(BRANCHY, b)
    # To the ground under the leaf (goto with no y: the standing height under the crowns), not onto it: 16.11 «Проба» e158
    # Марфа's goto to the leaf's top, 117 over ground at 112 — «stuck on the way…, 5 blocks above» ×3, no stick. The leaves
    # kept are within reach of the ground (found −3..+4 of the feet); the dig reaches them from there.
    # «arrived … (next to X, where one cannot stand)» is an arrival too: the leaf's own cell is a block (19.11 «Проба» e241
    # Ярополк: stopped 3.4 m from the leaf, the walk's own end «arrived» and the next look sent it again, «по кругу 3-й
    # раз»). The arrival is noted at the leaf (BRANCHY «arrived») and the dig starts from where it stands, within DIG_FROM.
    if distance(here, [first[0] + 0.5, first[2] + 0.5]) > 3 and not (
            br.get("arrived") == list(first) and distance(here, [first[0] + 0.5, first[2] + 0.5]) <= DIG_FROM):
        def arrived(state, c, msg, first=list(first)):
            b = state.flag(BRANCHY) or {}
            b["arrived"] = first
            state.set_flag(BRANCHY, b)
        return r.Deed("sticks-branchy-go", "дойти до ветвистой листвы (%d %d %d)" % tuple(first),
                      ["goto", "x=%.1f" % (first[0] + 0.5), "z=%.1f" % (first[2] + 0.5), "near=2.5"],
                      ok=r"arrived|already", done=arrived, fail=took)
    return r.Deed("sticks-branchy", "наломать палок с ветвистой листвы (%d)" % len(group),
                  ["dig", "cells=" + json.dumps(group, separators=(",", ":")), "only=leavesbranchy"],
                  ok=r"dug [1-9]|stick", done=took, fail=took)
