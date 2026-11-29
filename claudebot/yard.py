"""Складская площадка у склада: руда, самородки, слитки, камни, кирпичи, доски, кости, крицы — стопками на пол, когда в ёмкостях
нет места (07.11, просьба через старосту «Железного Брода»: «то, что складывается стопками на землю (слитки, самородки,
дрова, кирпичи, доски, камни), — просто класть стопками на пол в складском месте, когда в ёмкостях нет места»; у «Брода»
свободно 0 из 48 мест, сумки по 15–16 из 16 — и деревня не может ни добывать, ни запасать).

Как игрок: Shift + правый щелчок — вещь ложится стопкой в клетку на земле (GroundStorable, мод `lay what=… cells=…`); одна
вещь в клетке, кучу на куче игра снимает при перезапуске — поэтому один слой. Место — W×D клеток рядом со складом
(поленница — дрова, woodpile.py; брёвна — штабель, woodstack.py; здесь — остальное, что игра кладёт на пол), найденное
приказом `site` по тем же правилам, что поленница: не на площади у огня, не на постройке, не на пути в погреб. Запись на
доске деревни — done «yard», «yard-2», «yard-3». Лежащее перепись видит кучами (kind «pile») — это запас деревни: его
берут restock/take и деревца «со склада».

    put_deed(ctx, rt)        дело: из сумки на площадку то, что игра кладёт стопкой (место — сначала); None — нечего, некуда
    nodes(ctx, rt)           lifetree: сумка тесная, а в ёмкостях места нет — на площадку
    line(ctx)                «Сейчас»/склады: площадка и что на ней
"""
import json
import re
import time

import items

KEY = "yard"
W, D = 4, 3                 # twelve piles, one layer
MAX_YARDS = 3
# What the game lays in a pile on the ground (itemtypes/resource/*.json with GroundStorable) and a village keeps; clay and
# charcoal it does not (no GroundStorable) — those go into the containers only.
STACK = re.compile(r"^(ingot-|nugget-|ore-|crystalizedore-|stone-|(burned|raw|refractory|stone)brick-|plank-|metalplate-|"
                   r"metalbit-|bone$|ironbloom"
                   # 14.11: «вещи, которые можно положить в кучку, класть на землю… и не забывать о них» — every
                   # other kind the game lays (GroundStorable in its itemtypes/blocktypes), not the food (the cellar's) nor
                   # the rot (the compost's): sticks, tools and heads, clay ware raw and fired, peat, hides, reeds…
                   r"|stick$|axe-|pickaxe-|shovel-|hoe-|knife-|scythe-|saw-|hammer-|chisel-|tongs|prospectingpick-|spear-|"
                   r"axehead-|pickaxehead-|shovelhead-|hoehead-|knifeblade-|scythehead-|sawblade-|hammerhead-|"
                   r"prospectingpickhead-|spearhead-|arrowhead-|"
                   r"bowl-|crock-|claypot-[a-z]+-(raw|fired)$|jug-|toolmold-|ingotmold-|crucible-|storagevessel-[a-z]+-raw$|"
                   r"flowerpot-|planter-|wateringcan-|oillamp-|shingle-|tile-|"
                   r"peatbrick|rope|flaxfibers|flaxtwine|cloth-|hide-|leather-|fat|beeswax|resin|feather|honeycomb|"
                   r"cattailtops|papyrustops|thatch|seeds-|gear-|calcined-|powder-|crushed-|lime|quicklime|salt|"
                   r"mortar|daub-|plantdebris|compost|gem-|metalnailsandstrips-|metalchain-|metalscale-|metallamellae-)")


def takes(code, data=None):
    """The yard takes the thing: the village keeps it on the ground (STACK: the policy — not food, not rot) AND the game lays it
    in a pile (layable.json from the mod, 15.11: «не все вещи можно складывать на землю» — dry grass thrown down is
    gone in minutes). The game's «no» wins over the regex; with no list from the mod the regex alone, as before."""
    code = str(code or "")
    if not STACK.match(code):
        return False
    try:
        import layable
        return layable.can_lay(code, data) is not False
    except Exception:      # noqa: BLE001 — no answer: the regex's
        return True


TOOL = items.tool_rx(items.tools("spear", without=("shears", "wrench", "cleaver")), "(-|$)")
# Raw clay ware is for the kiln (a vessel formed for a new store, a mold): the bag's tidy-up does not lay it on the yard —
# only a shed of it does, rather than throw it down.
RAW = re.compile(r"-raw(-|$)")
# Nor what the resident works with or carries filled (14.11 review): a crock or a jug (a meal, water, milk — the row does
# not tell), a bowl of a meal, seeds (sowing), crucibles and molds (the smith's own), peat (fuel), a watering can, a lamp.
# A shed of them (the bag's junk chosen) may still lay them rather than throw them down.
KEEP = re.compile(r"^(crock-|jug-|bowl-[a-z]+-meal|seeds-|crucible-|ingotmold-|toolmold-|peatbrick|wateringcan-|oillamp-)")
FILLED = ("servings", "recipe", "sealed")
TIGHT = 14                 # places taken of 16 with which the bag's stacks go onto the yard
CELLS_PER_KIND = 2          # a kind's lay at a time: its begun pile (topped up) and one empty cell
AGAIN = 1200                # a lay that failed: not again for so long
SITE_AGAIN = 1800
IMP_TIGHT = 7.5             # the bag all but full: above one's occupation (7)
# Something laid: «placed N» with N > 0 only — «were there already» (a full pile) and «only … of … at» with nothing placed
# are no lay (07.11 «Брод» №56: «placed 0 of 2, 1 were there already» taken for done, the deed again every 2 s).
LAID = r"placed [1-9]|laid [1-9]\d* from the bag"     # (a begun pile topped up: «laid N from the bag onto piles», e6)
OFF_FOR = 3600              # a cell found taken or full: not laid in again for so long


def _wp():
    import woodpile
    return woodpile


def _ours(key):
    return key == KEY or bool(re.match(r"^%s-\d+$" % KEY, str(key)))


def records(ctx):
    """[(key, rec)] of the village's yards: «yard», «yard-2», … ."""
    view = getattr(ctx, "view", None)
    done = view.get("done") if isinstance(view, dict) else None
    out = []
    for k in sorted(done if isinstance(done, dict) else {}, key=lambda k: (len(k), k)):
        if _ours(k):
            rec = ctx.done(k)
            if isinstance(rec, dict) and isinstance(rec.get("at"), list):
                out.append((k, rec))
    return out


def next_key(ctx):
    have = {k for k, _ in records(ctx)}
    if len(have) >= MAX_YARDS:
        return None
    if KEY not in have:
        return KEY
    return next("%s-%d" % (KEY, i) for i in range(2, MAX_YARDS + 2) if "%s-%d" % (KEY, i) not in have)


def off_the_cellar(ctx):
    """{(x, z)} of the cellar's plan while it is dug and lined: no pile is laid on those cells of a yard (a pile over a wall's
    top is a «loose groundstorage» the lining cannot be laid under: 15.11 «Проба» Путята)."""
    try:
        import cellartree
        return cellartree.footprint(ctx)
    except Exception:      # noqa: BLE001
        return set()


def cells(rec):
    x0, y0, z0 = [int(v) for v in rec["at"][:3]]
    return [[x0 + x, y0, z0 + z] for z in range(rec.get("d", D)) for x in range(rec.get("w", W))]


def box(rec):
    x0, z0 = int(rec["at"][0]), int(rec["at"][2])
    return [x0, z0, x0 + rec.get("w", W) - 1, z0 + rec.get("d", D) - 1]


def fill(area, rec):
    """{(x, y, z): {code: n}} of the yard's cells the census sees as piles, and what the lays newer than the census put
    there (rec «laid»: {"x,y,z": [code, t]})."""
    want = {tuple(c) for c in cells(rec)}
    out = {}
    for s in (area or {}).get("stores") or []:
        p = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if p in want:
            out[p] = {str(c).split(":")[-1]: int(n) for c, n in (s.get("items") or {}).items()}
    seen = float((area or {}).get("t") or 0)
    for key, v in (rec.get("laid") or {}).items():
        p = tuple(int(x) for x in key.split(","))
        if p in want and float(v[1]) > seen and not out.get(p):
            out[p] = {str(v[0]): 1}
    return out


def _off(rec, code):
    """Cells of the yard not to lay code in now: taken by a block (leaves, a stone — «not mine to fill»), or that code's
    pile full there («were there already») — noted by a lay that placed nothing (_mark), forgotten after OFF_FOR."""
    now = time.time()
    out = set()
    for key, v in (rec.get("off") or {}).items():
        if now - float(v[1]) < OFF_FOR and (v[0] == "*" or v[0] == code):
            out.add(tuple(int(x) for x in key.split(",")))
    return out


MIN_NEW = 8                 # a kind with fewer than this in the bag takes no empty cell, only its begun pile (08.11 «Брод»:
                            # single ore chunks ×1 took whole cells, the yard full with 9 piles, three of them one chunk each)


def _cells_for(area, rec, code, k=CELLS_PER_KIND, n=None):
    """Cells of the yard for code: its begun piles first (they take more of it), then empty ones (not for a few: MIN_NEW);
    k at most."""
    have = fill(area, rec)
    off = _off(rec, code)
    begun = [c for c in cells(rec) if set(have.get(tuple(c), {})) == {code} and tuple(c) not in off]
    empty = [c for c in cells(rec) if not have.get(tuple(c)) and tuple(c) not in off] if n is None or n >= MIN_NEW else []
    return (begun + empty)[:k]


TAKEN = re.compile(r"(-?\d+) (-?\d+) (-?\d+) is taken by")


def _mark(c, laid, msg):
    """A lay that placed nothing (07.11 «Брод» №56: Велимир's yard deed 667 times in 20 min, «placed 0 of 2, 1 were there
    already, 1 not mine to fill (512139 116 513830 is taken by leaves…)» — taken for done): the cell a block stands in
    is off the yard for every code, the others of the lay — off for their code (their pile full)."""
    import village
    now = round(time.time())
    taken = {"%s,%s,%s" % m for m in TAKEN.findall(msg or "")}
    full = "were there already" in (msg or "")

    def change(b):
        for key, rec in village._place(b, c.vid).setdefault("done", {}).items():
            if not _ours(key) or not isinstance(rec, dict) or not isinstance(rec.get("at"), list):
                continue
            mine = {"%d,%d,%d" % tuple(q[:3]) for q in cells(rec)}
            off = {k: v for k, v in (rec.get("off") or {}).items() if now - float(v[1]) < OFF_FOR}
            for k, code in laid.items():
                if k not in mine:
                    continue
                if k in taken:
                    off[k] = ["*", now]
                elif full:
                    off[k] = [code, now]
            rec["off"] = off
        return None
    try:
        village._change(c.data, change)
    except Exception:      # noqa: BLE001
        pass


def _kinds(ctx):
    """{code: n} of the bag the yard takes (what the running goal still holds of it stays)."""
    out = {}
    tools = {}
    for s in (ctx.body() or {}).get("bag") or []:
        code = str((s or {}).get("code") or "").split(":")[-1]
        if not code or not takes(code, getattr(ctx, "data", None)) or RAW.search(code) or KEEP.match(code) or any(k in s for k in FILLED):
            continue
        out[code] = out.get(code, 0) + int(s.get("n") or s.get("count") or 1)
        m = TOOL.match(code)
        if m:
            tools.setdefault(m.group(1), []).append((_tier(code), int(s.get("dur") or 0), code))
    if not out:
        return out
    # its working tools stay with it: the best of each kind (the highest metal, then the most durability), only the
    # spares go onto the yard (14.11 review: the first by name kept the copper axe and laid the iron one)
    for rows in tools.values():
        out[max(rows)[2]] -= 1
    out = {c: n for c, n in out.items() if n > 0}
    # What the resident's works keep — every guard of the bag's unload (bagtidy.holds): its goals and aims, what a neighbour
    # has just handed it (24.11 «Тест-100» e6: Отрада got 1 stick from Добромир, the yard laid it on its pile at once, «по
    # журналу отдал» — «в сумке её нет»), what it took from a store a moment ago, the plan's step.
    try:
        import bagtidy
        held = bagtidy.holds(ctx, getattr(ctx, "rt", None), list(out))
    except Exception:      # noqa: BLE001
        held = {}
    if not held:
        try:
            import occupation
            held = occupation.goal_holds(ctx.data, ctx.id, list(out), ctx)
        except Exception:      # noqa: BLE001
            held = {}
    return {c: n - int(held.get(c, 0) or 0) for c, n in out.items() if n - int(held.get(c, 0) or 0) > 0}


def _tier(code):
    try:
        import routine
        tiers = routine.TOOL_TIER
    except Exception:      # noqa: BLE001
        return 0
    return max([tiers.get(p, 0) for p in code.split("-")[1:]] or [0])


def _remember(c, spot, key):
    import village
    village.set_done(c.data, c.vid, key, {"at": spot, "w": W, "d": D, "by": c.name(c.id), "t": round(time.time())},
                     c.name(c.id), "складская площадка у склада: %d %d %d — руда, слитки, камни, кирпичи стопками на полу"
                     % tuple(spot))


def _note(c, laid):
    """{"x,y,z": code} of a lay on its yard's record, with the time (fill: until the census sees them)."""
    import village
    now = round(time.time())

    def change(b):
        for key, rec in village._place(b, c.vid).setdefault("done", {}).items():
            if not _ours(key) or not isinstance(rec, dict) or not isinstance(rec.get("at"), list):
                continue
            mine = {"%d,%d,%d" % tuple(q[:3]) for q in cells(rec)}
            got = {k: code for k, code in laid.items() if k in mine}
            if got:
                old = {k: v for k, v in (rec.get("laid") or {}).items() if now - float(v[1]) < 600}
                old.update({k: [code, now] for k, code in got.items()})
                rec["laid"] = old
        return None
    try:
        village._change(c.data, change)
    except Exception:      # noqa: BLE001
        pass


def _aside(rt, key):
    return rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time()


def _set_aside(rt, key, sec=AGAIN):
    if rt is not None:
        rt.st.setdefault("aside", {})[key] = time.time() + sec


def site_deed(ctx, rt, key=KEY):
    """The yard's place by the store (the mod's `site`, woodpile's rules and the yards there are kept clear of)."""
    import routine as r
    wp = _wp()
    near = wp.near_of(ctx)
    if not near or rt is None or rt.flag("yard-site-at", 0) > time.time():
        return None

    def found(state, c, msg):
        spot = pick_site(c, msg, near)
        if spot is None:
            state.set_flag("yard-site-at", time.time() + SITE_AGAIN)
            return
        _remember(c, spot, key)
    argv = ["site", "w=%d" % (W + 2), "d=%d" % (D + 2), "h=2", "x=%d" % near[0], "z=%d" % near[-1], "r=16", "n=6"]
    return r.Deed("yard-site", "найти складскую площадку у склада (в ёмкостях места нет — стопками на пол)", argv,
                  ok=r"at -?\d+,", done=found, quiet=True, claim=True,
                  fail=lambda state, c, msg: state.set_flag("yard-site-at", time.time() + SITE_AGAIN))


def pick_site(ctx, msg, near):
    """woodpile.pick_site's place, of those `site` offered, that is not on a yard there is either."""
    wp = _wp()
    taken = [box(rec) for _k, rec in records(ctx)]
    found = [[int(a), int(b), int(c)] for a, b, c in re.findall(r"at (-?\d+),(-?\d+),(-?\d+)", msg or "")]
    for i in range(len(found)):
        rest = " ".join("at %d,%d,%d" % tuple(f) for f in found[i:])
        spot = wp.pick_site(ctx, rest, near)
        if spot is None:
            return None
        b = [spot[0], spot[-1], spot[0] + W - 1, spot[-1] + D - 1]
        if not any(wp._overlaps(b, t) for t in taken):
            return spot
    return None


def lay_steps(ctx, area=None):
    """(steps, laid {"x,y,z": code}, words): the lay orders that put the bag's stackable things onto the yards."""
    wp = _wp()
    area = area if area is not None else wp.census_area(ctx)
    steps, laid, words = [], {}, []
    used = set()
    avoid = off_the_cellar(ctx)
    for code, n in sorted(_kinds(ctx).items(), key=lambda kv: -kv[1]):
        for _k, rec in records(ctx):
            # (the cells the kinds before took are left out before the CELLS_PER_KIND cut: else the second kind got the
            # first kind's two cells, none left, and looked homeless — a new yard sought with this one all but empty)
            cs = [c for c in _cells_for(area, rec, code, k=len(cells(rec)), n=n)
                  if tuple(c) not in used and (c[0], c[2]) not in avoid][:CELLS_PER_KIND]
            if cs:
                steps.append({"do": "lay", "what": code, "cells": cs, "optional": True})
                for c in cs:
                    used.add(tuple(c))
                    laid["%d,%d,%d" % tuple(c[:3])] = code
                words.append("%s ×%d" % (code, n))
                break
    return steps, laid, words


def shed_steps(ctx, code, n, used=None):
    """The lay orders that put n of code onto the village's yards (its begun piles, then empty cells — even for a few:
    better a small pile the census sees than things thrown down and lost), or [] — no yard, or none takes it. used: cells
    taken by the other kinds of the same shed."""
    if not takes(code, getattr(ctx, "data", None)) or getattr(ctx, "vid", None) is None:
        return []
    area = _wp().census_area(ctx)
    used = {tuple(int(v) for v in c[:3]) for c in (used or ())}
    avoid = off_the_cellar(ctx)
    for _k, rec in records(ctx):
        cs = [c for c in _cells_for(area, rec, code, k=len(cells(rec)), n=max(int(n), MIN_NEW))
              if tuple(c[:3]) not in used and (c[0], c[2]) not in avoid][:CELLS_PER_KIND]
        if cs:
            return [{"do": "lay", "what": code, "cells": cs, "optional": True}]
    return []


def put_deed(ctx, rt):
    """The bag's stackable things onto the yard (a place found first; another yard when those there are full)."""
    import routine as r
    if getattr(ctx, "vid", None) is None or _aside(rt, "yard-put") or not _kinds(ctx):
        return None
    if not records(ctx):
        return site_deed(ctx, rt)
    steps, laid, words = lay_steps(ctx)
    # A big kind with no cell for it on any yard (its piles full, the rest of the cells others'): another yard first
    # (08.11 «Брод» №59: Велимир's 65 granite and 53 claystone, the yard's cells of them full, no second one opened)
    laid_codes = set(laid.values())
    homeless = [c for c, n in _kinds(ctx).items() if n >= MIN_NEW and c not in laid_codes]
    if not steps or homeless:
        key = next_key(ctx)
        d = site_deed(ctx, rt, key) if key else None
        if d is not None or not steps:
            return d
    at = records(ctx)[0][1]["at"]
    return r.Deed("yard-put", "на складскую площадку у склада (%d %d %d) стопками: %s" % (tuple(at[:3]) + (", ".join(words[:4]),)),
                  ["raw", json.dumps({"do": "seq", "label": "на складскую площадку", "steps": steps}, ensure_ascii=False)],
                  ok=LAID, night=True, done=lambda s, c, m, laid=laid: _note(c, laid),
                  fail=lambda s, c, m, laid=laid: (_mark(c, laid, m), _set_aside(s, "yard-put")))


def stores_full(ctx):
    """No room in the village's containers (occupation.stores_room), as the board judges it."""
    try:
        import occupation
        free, full = occupation.stores_room(ctx)
    except Exception:      # noqa: BLE001
        return False
    return bool(full) or (free is not None and free <= 0)


# ---- back into the stores (14.11: «крайне важно, чтобы они не забывали об этих вещах и потом могли подобрать») ----

BACK_ROOM = 16              # free places of the chests, baskets, crates (census; not the vessels) from which the yard's
                            # piles go back in, and BACK_LEAVE of them left after: the residents' own unloading comes first
BACK_LEAVE = 12             # (15.11 Зарево e121: the piles carried back took the baskets' last places, the bags full again)
BACK_FREE = 3               # the bag's free places a carry back needs
BACK_NEAR = 48              # the body this near the yard takes the chore
BACK_AGAIN = 600            # a pile carried (or not): not again so soon — the census is a minute behind
IMP_BACK = 7.05             # a short chore by the place (claim): just over one's occupation (7), under the compost's (7.1)
BACK_KINDS = ("chest", "trunk", "labeledchest", "stationarybasket", "basket", "crate")


def _home_chest(ctx, pos):
    try:
        import homes
        return bool(homes.foreign(ctx, pos))
    except Exception:      # noqa: BLE001
        return False


def _in_cellar(ctx, pos):
    try:
        import stocks
        return stocks.cellar_of(pos, getattr(ctx, "data", None)) is not None
    except Exception:      # noqa: BLE001
        return False


def _store_for(ctx, area, code, near):
    """[x, y, z] of the nearest container of the census with a free place for code: a chest, a trunk, a basket; a crate
    empty or of that code (a crate keeps one kind); not a vessel (the village keeps those for food), not a pile, not a
    resident's own chest."""
    best = None
    for s in (area or {}).get("stores") or []:
        pos = s.get("pos")
        if s.get("kind") not in BACK_KINDS or int(s.get("free") or 0) <= 0 or not isinstance(pos, list) or len(pos) < 3:
            continue
        if s.get("kind") == "crate":
            kinds = {str(c).split(":")[-1] for c in (s.get("items") or {})}
            if kinds and kinds != {code}:
                continue
        if _home_chest(ctx, pos) or _in_cellar(ctx, pos):
            continue                        # (the cellar keeps food only, by its own way: 15.11 cellarkeep)
        d = (pos[0] - near[0]) ** 2 + (pos[2] - near[2]) ** 2
        if best is None or d < best[0]:
            best = (d, [int(v) for v in pos[:3]])
    return best[1] if best else None


def back_piles(ctx, area=None):
    """[(pos, code, n)] of the piles the census sees on the village's yards (their cells only: never a woodpile, a log
    stack, a charcoal pit's wood or a kiln — those are not yard cells), the biggest first."""
    area = area if area is not None else _wp().census_area(ctx)
    if not area:
        return []
    mine = set()
    for _k, rec in records(ctx):
        mine |= {tuple(c) for c in cells(rec)}
    out = []
    for s in area.get("stores") or []:
        p = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if s.get("kind") != "pile" or s.get("pit") or p not in mine:
            continue
        items = {str(c).split(":")[-1]: int(n) for c, n in (s.get("items") or {}).items() if int(n or 0) > 0}
        if items:
            code = max(items, key=items.get)
            out.append((list(p), code, items[code]))
    out.sort(key=lambda r: -r[2])
    return out


def back_deed(ctx, rt):
    """A pile of the yard carried back into a store that has room again: to the pile, take it, to the store, put in
    what was taken (keep= the bag's own of that code, a tool it works with among them). None — no room in the stores, a
    bag too full, nothing on the yards, no store takes it."""
    import routine as r
    if rt is None or getattr(ctx, "vid", None) is None or _aside(rt, "yard-back") or not records(ctx):
        return None
    if 16 - int(ctx.used() or 0) < BACK_FREE:
        return None
    try:
        import occupation
        free, full = occupation.stores_room(ctx)
    except Exception:      # noqa: BLE001
        return None
    if full or free is None or free < BACK_ROOM:
        return None
    area = _wp().census_area(ctx)
    base = sum(int(s.get("free") or 0) for s in (area or {}).get("stores") or [] if s.get("kind") in BACK_KINDS
               and (s.get("kind") != "crate" or not s.get("items")))
    went = rt.flag("yard-back-at") or {}
    now = time.time()
    for pos, code, n in back_piles(ctx, area):
        if now - float(went.get("%d,%d,%d" % tuple(pos), 0)) < BACK_AGAIN:
            continue
        store = _store_for(ctx, area, code, pos)
        if store is None:
            continue
        keep = ctx.count(r"^%s$" % re.escape(code))
        k = min(int(n), 64)
        try:
            import stocks
            places = -(-k // max(1, int(stocks.stack_of(code) or 64)))
        except Exception:      # noqa: BLE001
            places = 1
        # (the room for it: the chests' and baskets' free places, the empty crates', a crate of its own kind's)
        room = base + sum(int(s.get("free") or 0) for s in (area or {}).get("stores") or [] if s.get("kind") == "crate"
                          and {str(c).split(":")[-1] for c in (s.get("items") or {})} == {code})
        if room < BACK_ROOM or room - places < BACK_LEAVE:
            continue
        steps = [{"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": 2.5, "optional": True},
                 {"do": "take", "what": "=" + code, "n": k, "pos": list(pos)},
                 {"do": "goto", "x": store[0], "y": store[1], "z": store[2], "near": 2.5, "optional": True},
                 {"do": "store", "what": "=" + code, "n": k, "keep": keep, "pos": list(store)}]
        key = "%d,%d,%d" % tuple(pos)

        def mark(state, c, msg, key=key):
            w = {q: t for q, t in (state.flag("yard-back-at") or {}).items() if time.time() - float(t) < BACK_AGAIN}
            w[key] = round(time.time())
            state.set_flag("yard-back-at", w)

        def failed(state, c, msg, key=key):
            mark(state, c, msg)
            _set_aside(state, "yard-back", BACK_AGAIN)
        label = "со складской площадки в склад: %s ×%d (в складах снова есть место)" % (code, k)
        return r.Deed("yard-back", label,
                      ["raw", json.dumps({"do": "seq", "label": label, "steps": steps}, ensure_ascii=False)],
                      ok=r"put [1-9]", claim=True, done=mark, fail=failed)
    return None


def _near_yard(ctx):
    here = ctx.pos()
    if not here:
        return False
    for _k, rec in records(ctx):
        at = rec["at"]
        if (here[0] - at[0]) ** 2 + (here[-1] - at[2]) ** 2 <= BACK_NEAR ** 2:
            return True
    return False


def nodes(ctx, rt):
    """(importance, Deed): a tight bag and no room in the containers — its stackable things onto the yard; room in the
    containers again — the yard's piles back into them, by whoever is about."""
    if rt is None or getattr(ctx, "vid", None) is None:
        return
    if int(ctx.used() or 0) >= TIGHT and stores_full(ctx):
        d = put_deed(ctx, rt)
        if d is not None:
            yield IMP_TIGHT, d
        return
    if records(ctx) and _near_yard(ctx):
        d = back_deed(ctx, rt)
        if d is not None:
            yield IMP_BACK, d


def line(ctx):
    wp = _wp()
    area = wp.census_area(ctx)
    out = []
    for _k, rec in records(ctx):
        have = fill(area, rec)
        kinds = {}
        for items in have.values():
            for c, n in items.items():
                kinds[c] = kinds.get(c, 0) + n
        out.append("складская площадка (%d %d %d): занято клеток %d из %d%s" % (
            tuple(rec["at"][:3]) + (sum(1 for v in have.values() if v), len(cells(rec)),
                                    ("; " + ", ".join("%s ×%d" % kv for kv in sorted(kinds.items())[:6])) if kinds else "")))
    return "; ".join(out)
