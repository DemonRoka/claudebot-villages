"""Навес от дождя над огнём — над очагом деревни и над ямной печью (просьба от 02.11 через старосту «Брода»: «идёт
дождь, он тушит костёр, а НПС его зажигают. Их нужно научить строить какой-то базовый навес над костром — хоть из земли»).

Как игра решает «дождь на огонь» (docs/game-facts.md, «Дождь и огонь»): всё по карте дождя — высоте самого верхнего
непроницаемого для дождя блока в столбце (`GetRainMapHeightAt`); почти любой блок непроницаем (земля, камень, доски,
листва), проницаемы лишь опоры, лестницы, факелы и т. п. Костёр (`BEBehaviorTemperatureSensitive`): открыт, если карта
дождя ≤ его высоты, — и под дождём гаснет. Ямная печь (`BEBehaviorBurning`, огонь на клетку выше ямы): открыта, если карта
дождя ≤ яма + 1; её огонь перекидывается на горючее рядом, поэтому крыша над печью — только негорючая (земля, камень), и
мод не разжигает печь, если горючее ближе 3 клеток (Clay.cs FireRisk).

Навес — как игрок ставит его из того, что под рукой: четыре столбика по углам квадрата 3×3 вокруг огня (2 блока высотой,
ямка под столбиком засыпается) и крыша 3×3 на высоте 2 над местом, где стоят у огня: подход к огню с четырёх сторон
свободен, голова под крышей проходит, прыгать не надо. 17 блоков земли (над костром годятся и доски, и булыжник).
Ставит тело приказом `build` (Placing.cs: снизу вверх, из сумки, иначе из сундуков в 16 м); земля — деревце «земля».

    hearth tree «навес над очагом»  (цель для диспетчера и для `хочу`): посмотреть столб над очагом (`scan`) — крыша уже есть
                                    → отмечено; нет → земли 17 → навес; village.json done «hearth-roof» = очаг
    kiln_shelter(ctx, rt, pit=None) шаг деревца обжига перед печью, когда льёт (тело чувствует дождь) или печь отказала
                                    «rain or snow»: к знакомому навесу для обжига в 48 м, иначе навес здесь (или над погасшей
                                    ямой pit); done «kiln-roofs» — центры навесов деревни
    rain_now(ctx)                   сильнейший дождь, что чувствуют жители деревни сейчас (state.json senses.rain)
"""
import json
import math
import os
import re
import time

import jsonio

NEED = 17                  # 4 posts of 2 and a roof of 3×3
ROOF_UP = 2                 # the roof this many blocks over the cell one stands in by the fire
RAIN = 0.05                 # precipitation felt that puts a fire out (the game: > 0.04 for a firepit, > 0.05 for a kiln)
WET_KEEP = 2 * 3600         # a kiln refused or went out for the rain: a roof first for so long
KILN_ROOF_FAR = 48          # a known kiln roof within this is walked to, not a new one built
FIRE_MATS = (r"^soil-", r"^cobblestone-", r"^planks-", r"^rock-")
KILN_MATS = (r"^soil-", r"^cobblestone-", r"^rock-")       # (nothing that burns: the kiln's fire spreads to it)


def _routine():
    import routine
    return routine


def cells(cx, sy, cz):
    """The canopy round the column (cx, cz), sy — where one stands by the fire: the corner posts from one under (a hole
    filled) up to sy+1, then the roof at sy+ROOF_UP — the corners first (on the posts), the sides, the middle."""
    out = []
    corners = [(cx + dx, cz + dz) for dx in (-1, 1) for dz in (-1, 1)]
    for x, z in corners:
        for y in (sy - 1, sy, sy + 1):
            out.append([x, y, z])
    ry = sy + ROOF_UP
    out += [[x, ry, z] for x, z in corners]
    out += [[cx + dx, ry, cz + dz] for dx, dz in ((-1, 0), (1, 0), (0, -1), (0, 1))]
    out.append([cx, ry, cz])
    return out


def _kinds(ctx, rx):
    """[(code, n)] of the bag's blocks of one material (rx), the most first."""
    by = {}
    try:
        for c, n in ctx.bag():
            if c and re.search(rx, c):
                by[c] = by.get(c, 0) + int(n or 0)
    except Exception:      # noqa: BLE001 — no bag rows to read: the one code the bag has most of
        try:
            code, n = ctx.best(rx)
        except Exception:      # noqa: BLE001
            code, n = None, 0
        if code:
            by[code] = n
    return sorted(by.items(), key=lambda kv: -kv[1])


def material(ctx, kiln):
    """(code, n) of a material for the canopy the bag has NEED of — all its kinds together (soil dug is low and medium,
    with grass or none: one canopy of them all) — its most-held code and the whole count; or None."""
    best = None
    for rx in (KILN_MATS if kiln else FIRE_MATS):
        rows = _kinds(ctx, rx)
        n = sum(k for _c, k in rows)
        if rows and n >= NEED and (best is None or n > best[1]):
            best = (rows[0][0], n)
    return best


def _cell_codes(ctx, kiln, got, cs, sy):
    """A code for each cell of cs from the bag's kinds of the material `got` names (the most-held first): the posts over
    the ground and the roof first, the holes under the posts (sy-1: mostly ground already) last; past the bag — got[0]."""
    rx = next((rx for rx in (KILN_MATS if kiln else FIRE_MATS) if re.search(rx, got[0])), None)
    pool = []
    for c, k in (_kinds(ctx, rx) if rx else [(got[0], got[1])]):
        pool += [c] * k
    order = [i for i, c in enumerate(cs) if c[1] != sy - 1] + [i for i, c in enumerate(cs) if c[1] == sy - 1]
    out = [got[0]] * len(cs)
    for i, code in zip(order, pool):
        out[i] = code
    return out


def material_deed(ctx, rt, kiln):
    """The soil for a canopy (the tree «земля»: the store, else dug), or None when the bag has enough."""
    if material(ctx, kiln):
        return None
    import skilltree
    for d in skilltree.run(ctx, rt, "земля", NEED):
        return d
    return None


def build_deed(ctx, rt, center, sy, kiln, key, label, done=None):
    """The canopy round center (its column) for one standing at sy, of what the bag has; its material first."""
    got = material(ctx, kiln)
    if got is None:
        return material_deed(ctx, rt, kiln)
    cs = cells(int(center[0]), int(sy), int(center[-1]))
    # Each cell its own code (Placing.cs [x,y,z,"code"]): 24.11 «Тест-100» e17 — the canopy took 17 of one code, the
    # bag held 7 soil-low-none and 10 soil-medium-none: the tree «земля» (all soil) said enough, the build said none, and
    # «посмотреть и построить: шаг отсюда не идёт» dug soil again and again (113 of the night's soil in bags), dropped it.
    codes = _cell_codes(ctx, kiln, got, cs, int(sy))
    if len(set(codes)) > 1:
        cs = [c + [code] for c, code in zip(cs, codes)]
    return _routine().Deed(key, "%s (%s ×%d)" % (label, got[0].split("-")[0] if len(set(codes)) > 1 else got[0], NEED),
                           ["build", "what=" + got[0], "cells=" + json.dumps(cs, separators=(",", ":"))],
                           ok=r"placed \d+ of", done=done)


# ---- the rain ----

def senses(ctx, r=None):
    try:
        return (ctx.state(r) or {}).get("senses") or {}
    except Exception:      # noqa: BLE001
        return {}


def rain_now(ctx):
    """The heaviest rain the village's residents feel now (0 under a roof; the mod's Senses.cs)."""
    best = 0.0
    try:
        who = ctx.residents() or [ctx.id]
    except Exception:      # noqa: BLE001
        who = [ctx.id]
    for r in who:
        try:
            best = max(best, float(senses(ctx, r).get("rain") or 0))
        except (TypeError, ValueError):
            pass
    return best


SEEN_FILE = "rain-seen.json"


def rain_seen(ctx, now=None):
    """Seconds since rain was last felt in the village (noted when felt now), or None: never."""
    now = time.time() if now is None else now
    p = os.path.join(ctx.data, "claudebots", SEEN_FILE)
    seen = jsonio.read(p, {}, kind=dict)
    k = str(getattr(ctx, "vid", None))
    if rain_now(ctx) > RAIN:
        seen[k] = now
        try:
            jsonio.write(p, seen, ensure_ascii=True)
        except OSError:
            pass
    t = seen.get(k)
    return None if t is None else max(0.0, now - float(t))


# ---- the hearth ----

def hearth(ctx):
    try:
        import village
        return village.hearth_of(ctx.board, ctx.vid) if getattr(ctx, "vid", None) is not None else None
    except Exception:      # noqa: BLE001
        return None


def _done(ctx):
    return (getattr(ctx, "view", None) or {}).get("done") or {}


def hearth_roofed(ctx):
    h = hearth(ctx)
    roof = _done(ctx).get("hearth-roof")
    return bool(h) and isinstance(roof, list) and [int(v) for v in roof[:3]] == h


def roof_in_scan(msg):
    """A rain-tight block in a scan of the column over a fire (any block but air, water, the bot, a player)."""
    legend = {}
    m = re.search(r"legend:\s*(.*)$", msg or "", re.S)
    if m:
        for part in re.split(r"[,;]", m.group(1)):
            mm = re.match(r"\s*(\S) (.+)$", part.strip())
            if mm:
                legend[mm.group(1)] = mm.group(2).strip()
    for y, row in re.findall(r"y=(-?\d+)\s*\n\s*(\S+)", msg or ""):
        for ch in row:
            if ch in ".~@P":
                continue
            name = legend.get(ch, "")
            if re.match(r"(air|water|supportbeam|ladder|torch|rope)", name):
                continue
            return int(y), name or ch
    return None


def _hearth_step(ctx, rt, n):
    import village
    h = hearth(ctx)
    if not h:
        return None
    R = _routine()
    if not hearth_open(ctx):
        def looked(r, c, msg, h=h):
            got = roof_in_scan(msg)
            if got:
                village.set_done(c.data, c.vid, "hearth-roof", h, c.name(c.id),
                                 "над очагом уже есть крыша (%s на высоте %d)" % (got[1], got[0]))
            else:
                village.set_done(c.data, c.vid, "hearth-open", h)
        return R.Deed("hearth-roof-look", "посмотреть, есть ли крыша над очагом",
                      ["scan", "box=%d,%d,%d,%d,%d,%d" % (h[0], h[1] + 1, h[2], h[0], h[1] + 8, h[2])],
                      ok=r"legend|y=", quiet=True, done=looked)

    def built(r, c, msg, h=h):
        village.set_done(c.data, c.vid, "hearth-roof", h, c.name(c.id), "навес над очагом %d %d %d — дождь его не потушит" % tuple(h))
    return build_deed(ctx, rt, h, h[1], False, "hearth-roof", "навес над очагом деревни", done=built)


def hearth_open(ctx):
    """The column over the hearth looked at and found open (done «hearth-open» = the hearth)."""
    h = hearth(ctx)
    o = _done(ctx).get("hearth-open")
    return bool(h) and isinstance(o, list) and [int(v) for v in o[:3]] == h


# ---- a village with a fire it eats at, but no hearth marked (22.11.2026) ----
# «Проба», village 1: the hearth is set only by `деревня очаг здесь`, and by the village's head alone — a player who had
# not been in the game for days. The village cooked at one fire every evening (the board's campfire), yet «навес над
# очагом» answered «у деревни нет очага» some 930 times a day and no one could mend it. The fire the village uses is its
# hearth: the body looks at it and the board takes it down.

HEARTH_SOUGHT = 6 * 3600        # a look that found no fire is not repeated for so long


def fire_hint(ctx):
    """[x, z] where the village's fire should be when no hearth is marked: the board's campfire, else the centre."""
    c = _done(ctx).get("campfire")
    if isinstance(c, list) and len(c) >= 2:
        return [int(c[0]), int(c[-1])]
    try:
        c = ctx.center()
    except Exception:      # noqa: BLE001
        c = None
    return [int(c[0]), int(c[-1])] if c else None


def hearth_sought(ctx):
    """A look for the village's fire found none lately (done «hearth-sought» = its time)."""
    t = _done(ctx).get("hearth-sought")
    return isinstance(t, (int, float)) and time.time() - t < HEARTH_SOUGHT


def fire_in_scan(msg, near):
    """The fire pit nearest [x, z] in a scan ([x, y, z]), or None; one being built (construct) is no fire yet."""
    g = _routine()._scan_code(msg)
    if not g:
        return None
    code, (x0, x1, z0, z1, ys) = g
    best = None
    for y in ys:
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                c = code(x, y, z) or ""
                if c.startswith("firepit") and "construct" not in c:
                    d = (x - near[0]) ** 2 + (z - near[1]) ** 2
                    if best is None or d < best[0]:
                        best = (d, [x, y, z])
    return best[1] if best else None


def _hearth_mark_step(ctx, rt, n):
    import village
    hint = fire_hint(ctx)
    if not hint:
        return None
    try:
        y = int(float(ctx.pos()[1]))
    except Exception:      # noqa: BLE001
        y = 112

    def looked(r, c, msg, hint=hint):
        cell = fire_in_scan(msg, hint)
        if cell:
            village.set_hearth(c.data, c.vid, cell, c.id, "деревня")
        else:
            village.set_done(c.data, c.vid, "hearth-sought", round(time.time()))
    return _routine().Deed("hearth-mark", "посмотреть, где костёр деревни",
                           # (8 up and down: the one who looks may stand on a slope or a roof by the fire)
                           ["scan", "box=%d,%d,%d,%d,%d,%d" % (hint[0] - 5, y - 8, hint[1] - 5, hint[0] + 5, y + 8, hint[1] + 5)],
                           ok=r"legend|y=", quiet=True, done=looked)


def _hearth_needs(ctx, n):
    """The soil only once the column over the hearth is known open (a look first: a roof may be there already)."""
    return [] if material(ctx, False) or hearth_roofed(ctx) or not hearth_open(ctx) else [("земля", NEED)]


def register():
    import skilltree
    from skilltree import Tree, Way, tree
    if "навес над очагом" in skilltree.TREES:
        return
    tree(Tree("навес над очагом", ("навес над очагом", "навес над костром", "навес", "крыша над очагом", "крыша над костром"),
              "навес над очагом деревни (дождь не тушит огонь)", lambda c: 1 if hearth_roofed(c) else 0,
              [Way("отметить очаг деревни", step=_hearth_mark_step,
                   when=lambda c: hearth(c) is None and fire_hint(c) is not None and not hearth_sought(c)),
               Way("посмотреть и построить", needs=_hearth_needs, step=_hearth_step, when=lambda c: hearth(c) is not None,
                   why=lambda c: "у деревни нет ни очага, ни костра: сложи кострище и отметь его — деревня очаг здесь")],
              state=True))


# ---- the kiln ----

def kiln_roofs(ctx):
    rows = _done(ctx).get("kiln-roofs")
    return [r for r in rows if isinstance(r, list) and len(r) >= 3] if isinstance(rows, list) else []


def _add_kiln_roof(c, center):
    import village
    rows = [r for r in kiln_roofs(c) if r[:3] != center[:3]] + [list(center[:3])]
    village.set_done(c.data, c.vid, "kiln-roofs", rows[-8:], c.name(c.id),
                     "навес для обжига у %d %d %d — ямная печь под ним горит и в дождь" % tuple(center[:3]))


def forget_roof(ctx, center, why):
    """The kiln roofs written within 1.5 m of center (x, z) dropped — the world says there is none (its blocks taken, never
    placed whole): the record is no roof. True when one was dropped."""
    import village
    rows = kiln_roofs(ctx)
    keep = [r for r in rows if math.dist([r[0], r[2]], [center[0], center[-1]]) >= 1.5]
    if len(keep) == len(rows):
        return False
    village.set_done(ctx.data, ctx.vid, "kiln-roofs", keep, ctx.name(ctx.id),
                     "навеса для обжига у %d %d нет: %s — запись снята" % (center[0], center[-1], why))
    return True


OPEN_SKY = re.compile(r"the kiln at (-?\d+) (-?\d+) (-?\d+)[^;]*open to the sky")


def refuted(ctx, msg):
    """A kiln's refusal «… open to the sky» at a pit the board thought roofed: that roof record forgotten (03.11: a roof
    written and a kiln under it refused for the rain — the tree trusted the record and tried again)."""
    m = OPEN_SKY.search(str(msg or ""))
    if not m or ctx is None:
        return False
    x, y, z = (int(v) for v in m.groups())
    try:
        return forget_roof(ctx, [x, y + 1, z], "печь под ним мокнет (мод: open to the sky)")
    except Exception:      # noqa: BLE001 — the record stays, the next refusal tries again
        return False


def wet(ctx, rt, now=None):
    """The kiln's fire would go out now: rain felt on the body, or a kiln refused or went out for it lately."""
    now = time.time() if now is None else now
    if float(senses(ctx).get("rain") or 0) > RAIN:
        return True
    return rt is not None and now - float((rt.st.get("flags") or {}).get("kiln-wet") or 0) < WET_KEEP


def note_wet(rt, msg):
    """A kiln's answer: refused or gone out for the rain — noted (a roof first for WET_KEEP)."""
    if rt is not None and re.search(r"rain or snow|no roof|went out", str(msg or "")):
        rt.st.setdefault("flags", {})["kiln-wet"] = time.time()
        return True
    return False


def kiln_shelter(ctx, rt, pit=None):
    """The deed before a kiln while it is wet: to a known kiln roof near, else a canopy here (or over the pit of a kiln
    gone out); None — dry, or under a kiln roof already."""
    if not wet(ctx, rt):
        return None
    R = _routine()
    me = ctx.pos()
    if not me:
        return None
    if pit is not None:
        center, sy = [int(pit[0]), int(pit[1]) + 1, int(pit[2])], int(pit[1]) + 1
        if any(math.dist([r[0], r[2]], [center[0], center[2]]) < 1 for r in kiln_roofs(ctx)):
            return None
    else:
        near = sorted(kiln_roofs(ctx), key=lambda r: math.dist([r[0], r[2]], [me[0], me[-1]]))
        if near and math.dist([near[0][0], near[0][2]], [me[0], me[-1]]) <= 1.0 and senses(ctx).get("sheltered") is False:
            # Standing in the roof's own column with the sky above (Senses.cs: the rain map over the body): the record
            # is no roof — forgotten, a canopy built here (03.11)
            forget_roof(ctx, near[0], "стою под ним, а над головой небо")
            near = near[1:]
        if near and math.dist([near[0][0], near[0][2]], [me[0], me[-1]]) <= 2.5:
            return None                     # under it: the kiln's own look takes the roofed pit (Clay.cs FindPit)
        if near and math.dist([near[0][0], near[0][2]], [me[0], me[-1]]) <= KILN_ROOF_FAR:
            p = near[0]
            return R.Deed("kiln-roof-go", "к навесу для обжига (%d %d) — льёт" % (p[0], p[2]),
                          ["goto", "x=%d" % p[0], "y=%d" % p[1], "z=%d" % p[2], "near=1"], quiet=True)
        center, sy = [int(math.floor(me[0])), int(math.floor(me[1])), int(math.floor(me[-1]))], int(math.floor(me[1]))

    def built(r, c, msg, center=center):
        _add_kiln_roof(c, center)
    return build_deed(ctx, rt, center, sy, True, "kiln-roof", "навес над ямной печью — дождь гасит её", done=built)
