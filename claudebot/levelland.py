"""Levelling ground — the land's side, no world or files here (levelwork.py carries it out with the body).

15.11 «Проба», Зарево: the elder asked Путята «нужно холм снести по 111 высоту мира», «срезать холмы западнее
нашего склада» — the resident «не видел холмы»; the player: «у них в плане выравнивания навыков ещё нет… стоит такую
очистку упаковать в навык». Here:
  - words → what is asked: where (a side of a place of the village, here, a rectangle) and to what height;
  - the land of a look (scans of the place, as the body stands by it) → the top of the ground of each column, what stands on
    it (a tree, something built, water);
  - the plan: everything natural above the level dug from the top down, layer by layer; the cut's edge where the hill goes
    on (past the look, round a tree or a building, by water) left in steps a block high, never a wall to fall off; hollows
    filled up to it (when asked) and a top of stone or gravel covered with soil, the grass grows back on it (the game's
    BlockSoil grows grass on soil in the light);
  - the spoil heap: dug earth poured in a mound a block a step;
  - words of what was seen and what is left.

The height is the one the game shows a player (his feet): «до 111» — the ground stands at 111 as at the village's yard,
its top block is 110, everything at y ≥ 111 goes.
"""
import re

import geom

LOOK_LONG = 40          # how far a side of a place is looked at (blocks)
LOOK_WIDE = 20          # to each hand of it
HERE_R = 8              # «здесь» without r=
MAX_SIDE = 64           # a rectangle named: at most this a side
BAND = 16               # layers a scan band takes
CHUNK = 16              # cells an order
CHUNK_SPAN = 6          # blocks from a batch's first cell to its others
FILL_DEEPEST = 4        # a hollow deeper than this is a pit (a cellar's, a ravine): not filled
HEAP_R = 5              # the spoil heap's half side (a mound of 11×11, ~280 blocks)
MIN_Y, MAX_Y = 40, 250

NATURAL = re.compile(r"^(soil-|forestfloor|gravel-|sand-|rock-|crackedrock-|rawclay-|clay-|peat-|muddygravel|ore-|"
                     r"looseboulders|claygravel)")
SOFT = re.compile(r"^(soil-|forestfloor|gravel-|sand-|rawclay-|clay-|peat-|muddygravel|claygravel)")
ROCKY = re.compile(r"^(rock-|crackedrock-|ore-)")
SOIL = re.compile(r"^(soil-|forestfloor)")
OPEN = re.compile(r"^(air|tallgrass|frostedtallgrass|fern|tallfern|flower|snowlayer|loose|smallberry|mushroom|wildvine|"
                  r"tallplant|leaves|leavesbranchy|me|unseen)")
TREE = re.compile(r"^(log-|logsection|treetrunk|fruittree-|sapling)")
WATER = re.compile(r"^(water|saltwater|lakeice|boilingwater|lava)")
KEPT = re.compile(r"^(farmland|crop-|ladder|pitkiln|firepit|fire|charcoalpit|trapdoor|door|hay|bed|chest|basket|storagevessel|"
                  r"crate|stationarybasket|torch|fence|wattle|packeddirt|stonepath|berrybush|bigberrybush|skep|beehive)")
# what a dig of the plan may take (the mod's only=: a part of the code); grass and small plants go with their ground
DIG_ONLY = "soil-|forestfloor|gravel-|sand-|rock-|crackedrock-|rawclay-|clay-|peat-|muddygravel|ore-|claygravel"
# blocks of the bag a fill or the heap may lay (the dug earth), soil first
FILL_ITEM = re.compile(r"^(soil-[a-z]+-none|forestfloor-|gravel-[a-z]+$|sand-[a-z]+$|muddygravel|claygravel)")

SIDES = {"запад": (-1, 0), "восток": (1, 0), "север": (0, -1), "юг": (0, 1)}
SIDE_WORDS = {"запад": "к западу", "восток": "к востоку", "север": "к северу", "юг": "к югу"}
_SIDE = re.compile(r"(запад|восток|север|юг|южн|северн|восточн|западн)")
_CUT = re.compile(r"(раскоп|сним|сня|снест|снос|снес|срез|сре[жз]|срыт|сро[ейю]|срыв|выровн|выравн|сравня|сровня|разровн|ровня|"
                  r"убра\w*\s+(холм|горк|бугор|бугр|слой|земл)|сня\w*\s+(холм|слой|бугор)|копа\w*\s+холм|холм\w*\s+(убра|снест|срез))")
_HILL = re.compile(r"(холм|горк|бугор|бугр|возвыш|пригорк|рельеф|площадк|слой\s+земл|верхн\w*\s+слой|дерн)")
# «не сносите …», «не трогайте холм»: no order to dig (15.11 review)
_NEG = re.compile(r"\bне\s+(?:\w+\s+)?(?:снос|снес|срез|сре[жз]|срыв|срыт|копа|копай|раскап|трога|ровня|выравн|выровн)")
# «снесите старый дом», «разберите сарай»: a building taken down, not the ground
_BUILDING = re.compile(r"(?:снес|снос|снест|разбер|разобр|срыт|срой)\w*\s+(?:\w+\s+)?(?:дом|изб|хижин|сара|стен|забор|"
                       r"постройк|здани|склад|навес|печ|колод|ограду|плетень|амбар)")
_MARKS = re.compile(r"(по\s+метк|по\s+ямк|по\s+ямочк|по\s+углам|угловы\w*\s+ям|метк\w*\s+по\s+углам|разметк)")
_FILL = re.compile(r"(засып|подсып|заполн\w*\s+(ям|низин)|ям\w*\s+засып)")
_NOFILL = re.compile(r"(не\s+засып|без\s+засып)")
_HEIGHT = re.compile(r"(?:(?:до|по|ниже|выше|над|уровн\w*|высот\w*|отметк\w*|y\s*=?)\s*(?:уровн\w*\s*|высот\w*\s*|мира\s*)*)(\d{2,3})\b")
_LEVEL_OF = re.compile(r"(?:до|по|вровень\s+с|как\s+у|на\s+уровн\w*)\s+(?:уровн\w*\s+|высот\w*\s+)?(склад\w*|площад\w*|центр\w*|деревн\w*|двор\w*|костр\w*)")
REF_WORDS = (("склад", re.compile(r"склад|амбар|хранилищ")), ("центр", re.compile(r"центр|площад|костр|середин|деревн")),
             ("дом", re.compile(r"\bдом|изб|хижин")), ("здесь", re.compile(r"здесь|тут|где\s+я|от\s+меня|подо\s+мной")))


def norm(text):
    return " ".join(str(text or "").lower().replace("ё", "е").split())


def parse(text):
    """What a line asks of levelling: {"y": feet level or None, "levelOf": a place's word or None, "side": "запад"…, "ref":
    "склад"|"центр"|"дом"|"здесь"|None, "fill": bool or None, "r": N or None}; None — no word about levelling ground.
    «нужно холм снести по 111 высоту мира» → y 111; «срезать холмы западнее нашего склада» → side запад, ref склад."""
    low = norm(text)
    if not low:
        return None
    if _NEG.search(low) or _BUILDING.search(low):
        return None
    cut = _CUT.search(low)
    hill = bool(_HILL.search(low))
    marks = bool(_MARKS.search(low)) and bool(re.search(r"раскоп|копа|выровн|срез|сне", low))
    if marks:
        cut = cut or True
    if not cut or not (hill or marks or re.search(r"выровн|выравн|сравня|сровня|разровн", low)):
        return None
    out = {"y": None, "levelOf": None, "side": None, "ref": None, "fill": None, "r": None, "marks": marks}
    m = _HEIGHT.search(low)
    if m and MIN_Y <= int(m.group(1)) <= MAX_Y:
        out["y"] = int(m.group(1))          # (a number only after «до/по/выше/высота»: «там штук 50» is no height)
    lv = _LEVEL_OF.search(low)
    if lv and out["y"] is None:
        out["levelOf"] = "склад" if lv.group(1).startswith("склад") else "центр"
    s = _SIDE.search(low)
    if s:
        w = s.group(1)
        out["side"] = next(k for k in SIDES if w.startswith(k[:4]))
    for name, rx in REF_WORDS:
        if rx.search(low) and not (lv and name != "здесь" and rx.search(lv.group(0)) and not s):
            out["ref"] = name
            break
    if not hill and not marks and out["y"] is None and out["levelOf"] is None and not out["side"]:
        return None                         # («выровняй полку», «сровняй счёт»: no ground named, no height, no side)
    if _NOFILL.search(low):
        out["fill"] = False
    elif _FILL.search(low):
        out["fill"] = True
    r = re.search(r"(?:радиус\w*|r\s*=)\s*(\d{1,2})", low)
    if r:
        out["r"] = max(2, min(32, int(r.group(1))))
    return out


def side_rect(ref_box, side, long=LOOK_LONG, wide=LOOK_WIDE):
    """The rectangle [x1, z1, x2, z2] on `side` of a place's box [x1, z1, x2, z2] (a store, the centre's point): from two
    blocks past its edge out `long`, `wide` to each hand of its middle."""
    x1, z1, x2, z2 = ref_box
    mx, mz = (x1 + x2) // 2, (z1 + z2) // 2
    dx, dz = SIDES[side]
    if dx < 0:
        return [x1 - 2 - long + 1, mz - wide, x1 - 2, mz + wide]
    if dx > 0:
        return [x2 + 2, mz - wide, x2 + 2 + long - 1, mz + wide]
    if dz < 0:
        return [mx - wide, z1 - 2 - long + 1, mx + wide, z1 - 2]
    return [mx - wide, z2 + 2, mx + wide, z2 + 2 + long - 1]


def around(pos, r):
    return [int(pos[0]) - r, int(pos[-1]) - r, int(pos[0]) + r, int(pos[-1]) + r]


def rect_of(words):
    """[x1, z1, x2, z2] of «x1,z1,x2,z2» (or «x1 z1 x2 z2»), sorted; None for no such words."""
    nums = [int(float(v)) for v in re.findall(r"-?\d+(?:\.\d+)?", " ".join(words))]
    if len(nums) != 4:
        return None
    x1, z1, x2, z2 = nums
    r = [min(x1, x2), min(z1, z2), max(x1, x2), max(z1, z2)]
    if r[2] - r[0] + 1 > MAX_SIDE or r[3] - r[1] + 1 > MAX_SIDE:
        raise ValueError("участок больше %d×%d — раздели на части" % (MAX_SIDE, MAX_SIDE))
    return r


# ---- the look: scans → the columns ----

def bands(rect, ylo, yhi, most=4000):
    """Scan boxes [x1, y1, z1, x2, y2, z2] over `rect` from ylo to yhi: strips of rows a scan can take."""
    x1, z1, x2, z2 = rect
    rows = max(1, most // ((yhi - ylo + 1) * (x2 - x1 + 1)))
    return [[x1, ylo, z, x2, yhi, min(z2, z + rows - 1)] for z in range(z1, z2 + 1, rows)]


def columns(cells, rect, ylo, yhi):
    """{(x, z): column} of the land read (cells {(x, y, z): code}, air left out) over rect from ylo up to yhi:
    top — y of the highest natural ground (None: none in the range); code — its block; what — None, "tree", "built",
    "water", "kept" (farmland, a fire, a ladder…), "unseen" (no ground in the range); wtop — the water's top in it;
    ground — the natural ground's top under a thing that stands (for the steps round it); ceil — ground at yhi (the hill
    goes higher than was read)."""
    out = {}
    for x in range(rect[0], rect[2] + 1):
        for z in range(rect[1], rect[3] + 1):
            col = {"top": None, "code": None, "what": None, "wtop": None, "ground": None, "ceil": False}
            first = None
            for y in range(yhi, ylo - 1, -1):
                c = cells.get((x, y, z), "air")
                if WATER.match(c):
                    if col["wtop"] is None:
                        col["wtop"] = y
                    first = first or "water"
                    continue
                if OPEN.match(c):
                    continue
                if NATURAL.match(c):
                    if first is None:
                        first = "ground"
                        col["top"], col["code"] = y, c
                        col["ceil"] = y == yhi
                    col["ground"] = y
                    break
                if first is None:           # something stands on the ground: the ground under it is looked for on
                    first = "tree" if TREE.match(c) else "kept" if KEPT.match(c) else "built"
                    col["ceil"] = y == yhi
            if first == "water":
                col["what"] = "water"
            elif first in ("tree", "kept", "built"):
                col["what"] = first
                col["top"] = None
            elif col["top"] is None:
                col["what"] = "unseen"
            out[(x, z)] = col
    return out


def cheb(a, b):
    return geom.cheb(a, b)


def floors(cols, ytop, area, guard=()):
    """{(x, z): the lowest top a column may be cut to}: the level's top block, or higher by the steps a block high round
    what is not cut — a column outside `area` with ground over the level (the hill goes on), a tree, something built,
    a guarded rectangle ([x1, z1, x2, z2]: a building's box, a store) — and a bank a block wide over water higher than
    the level. Relaxed over the 8 neighbours till nothing changes."""
    f = {}
    for (x, z), c in cols.items():
        inside = area[0] <= x <= area[2] and area[1] <= z <= area[3]
        guarded = any(g[0] <= x <= g[2] and g[1] <= z <= g[3] for g in guard)
        v = ytop
        if c["what"] == "water" and c["wtop"] is not None:
            v = max(v, c["wtop"] + 1)
        elif c["what"] in ("tree", "built", "kept") or guarded or not inside:
            g = c["top"] if c["top"] is not None else c["ground"]
            if g is not None:
                v = max(v, g)
        elif c["wtop"] is not None:
            v = max(v, c["wtop"] + 1)
        f[(x, z)] = v
    for _ in range(64):
        moved = False
        for (x, z) in f:
            best = f[(x, z)]
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    n = f.get((x + dx, z + dz))
                    if n is not None and n - 1 > best:
                        best = n - 1
            if best != f[(x, z)]:
                f[(x, z)] = best
                moved = True
        if not moved:
            break
    return f


def hills(cols, ytop, area):
    """[(n of columns, highest top, [x1, z1, x2, z2])] of the groups of columns inside area with ground over the level
    (8-connected), the biggest first."""
    over = {k for k, c in cols.items() if c["top"] is not None and c["top"] > ytop
            and area[0] <= k[0] <= area[2] and area[1] <= k[1] <= area[3]}
    seen, out = set(), []
    for k in sorted(over):
        if k in seen:
            continue
        stack, group = [k], []
        seen.add(k)
        while stack:
            c = stack.pop()
            group.append(c)
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    n = (c[0] + dx, c[1] + dz)
                    if n in over and n not in seen:
                        seen.add(n)
                        stack.append(n)
        xs, zs = [g[0] for g in group], [g[1] for g in group]
        out.append((len(group), max(cols[g]["top"] for g in group), [min(xs), min(zs), max(xs), max(zs)]))
    return sorted(out, key=lambda h: -h[0])


def work_area(cols, ytop, look, guard=()):
    """The rectangle the work takes inside a look of a side: the hills over the level there and a block round them,
    clipped to the look; None — nothing over the level."""
    hs = [h for h in hills(cols, ytop, look) if not all(any(g[0] <= x <= g[2] and g[1] <= z <= g[3] for g in guard)
                                                         for x in range(h[2][0], h[2][2] + 1) for z in range(h[2][1], h[2][3] + 1))]
    if not hs:
        return None
    x1 = min(h[2][0] for h in hs) - 1
    z1 = min(h[2][1] for h in hs) - 1
    x2 = max(h[2][2] for h in hs) + 1
    z2 = max(h[2][3] for h in hs) + 1
    return [max(look[0], x1), max(look[1], z1), min(look[2], x2), min(look[3], z2)]


def plan(cells, cols, ytop, area, fill=False, guard=()):
    """The work: {"dig": [[x, y, z, code]] layer by layer from the top, each layer's rows to and fro; "fill": [[x, y, z]]
    from the bottom up; "cover": [[x, y, z]] — a top of stone, gravel or sand at the level where the column had soil: dug
    out and laid with soil; "kept": {why: n}; "floors": {"x,z": floor} of the stepped edges}. cells: the land read."""
    f = floors(cols, ytop, area, guard)
    dig, fills, cover, kept = [], [], [], {}
    stepped = {}
    for x in range(area[0], area[2] + 1):
        for z in range(area[1], area[3] + 1):
            c = cols.get((x, z))
            if c is None:
                continue
            guarded = any(g[0] <= x <= g[2] and g[1] <= z <= g[3] for g in guard)
            if c["what"] == "unseen":
                continue
            if c["what"] or guarded:
                if c["what"] or (c["top"] is not None and c["top"] > ytop):
                    why = c["what"] or "охрана"
                    kept[why] = kept.get(why, 0) + 1
                continue
            top, low = c["top"], f[(x, z)]
            if low > ytop and top > ytop:
                stepped["%d,%d" % (x, z)] = low
            if top > low:
                for y in range(top, low, -1):
                    code = cells.get((x, y, z), "air")
                    if NATURAL.match(code):
                        dig.append([x, y, z, code])
                if low == ytop and not SOIL.match(cells.get((x, ytop, z), "air")) and SOIL.match(c["code"] or ""):
                    if NATURAL.match(cells.get((x, ytop, z), "air")):
                        cover.append([x, ytop, z])
            elif fill and top < ytop and ytop - top <= FILL_DEEPEST and c["wtop"] is None:
                near_water = any((cols.get((x + dx, z + dz)) or {}).get("wtop") is not None
                                 for dx in (-1, 0, 1) for dz in (-1, 0, 1))
                if not near_water:
                    for y in range(top + 1, ytop + 1):
                        fills.append([x, y, z])
    dig.sort(key=lambda c: (-c[1], c[2], c[0] if c[2] % 2 == 0 else -c[0]))
    fills.sort(key=lambda c: (c[1], c[2], c[0]))
    return {"dig": dig, "fill": fills, "cover": cover, "kept": kept, "floors": stepped}


def batches(dig, chunk=CHUNK, span=CHUNK_SPAN):
    """The dig cut into orders: [[cell, …]] each of one layer, near each other, in the plan's order."""
    out, cur = [], []
    for c in dig:
        if cur and (len(cur) >= chunk or c[1] != cur[0][1] or cheb((c[0], c[2]), (cur[0][0], cur[0][2])) > span):
            out.append(cur)
            cur = []
        cur.append(c)
    if cur:
        out.append(cur)
    return out


def deps(batch_list):
    """[[i of the batches that must go first]]: a batch waits while a batch over its layer within a block of its columns
    is not dug (nothing is dug from under what is still to dig)."""
    by_col = {}
    for i, b in enumerate(batch_list):
        for c in b:
            by_col.setdefault((c[0], c[2]), []).append((c[1], i))
    out = []
    for i, b in enumerate(batch_list):
        y = b[0][1]
        need = set()
        for c in b:
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for (yy, j) in by_col.get((c[0] + dx, c[2] + dz), ()):
                        if yy > y and j != i:
                            need.add(j)
        out.append(sorted(need))
    return out


# ---- the spoil heap ----

def heap_cells(cols, centre, base, n, r=HEAP_R):
    """Where n blocks of a heap go: each on the lowest column of the heap (the nearest the centre of those) under its
    height — base plus a block a ring nearer the centre — so the mound has steps a block high all round. cols: the heap's
    columns read (only natural ground tops count). [[x, y, z]]; fewer when the heap is full."""
    tops = {}
    for (x, z), c in cols.items():
        d = cheb((x, z), centre)
        if d <= r and c["top"] is not None and not c["what"]:
            tops[(x, z)] = c["top"]
    out = []
    for _ in range(n):
        best = None
        for k, t in tops.items():
            cap = base + (r - cheb(k, centre)) + 1
            if t >= cap:
                continue
            key = (t, cheb(k, centre), k)
            if best is None or key < best[0]:
                best = (key, k)
        if best is None:
            break
        k = best[1]
        tops[k] += 1
        out.append([k[0], tops[k], k[1]])
    return out


def heap_spot(look_area, work, centre_xz):
    """The heap's centre: past the work's side farthest from the village's centre, HEAP_R+2 out — [x, z]."""
    cx, cz = (work[0] + work[2]) // 2, (work[1] + work[3]) // 2
    vx, vz = centre_xz
    dx, dz = cx - vx, cz - vz
    if abs(dx) >= abs(dz):
        return [work[2] + HEAP_R + 2 if dx >= 0 else work[0] - HEAP_R - 2, cz]
    return [cx, work[3] + HEAP_R + 2 if dz >= 0 else work[1] - HEAP_R - 2]


# ---- words ----

def kinds(dig):
    soil = sum(1 for c in dig if SOIL.match(c[3]))
    rock = sum(1 for c in dig if ROCKY.match(c[3]))
    return soil, rock, len(dig) - soil - rock


KEPT_RU = {"tree": "под деревьями", "built": "под постройками", "water": "у воды", "kept": "под рабочими местами",
           "охрана": "у домов и складов"}


def seen_words(where, y, cols, area, p, look=None):
    """What a look saw, in words: «к западу от склада (47779..47818 × 60983..61022): земля от 109 до 116; выше 111 — 2 холма,
    243 блока (почва 230, камень 8, гравий и песок 5); …»."""
    ytop = y - 1
    tops = [c["top"] for k, c in cols.items() if c["top"] is not None and (look or area)[0] <= k[0] <= (look or area)[2]
            and (look or area)[1] <= k[1] <= (look or area)[3]]
    hs = hills(cols, ytop, look or area)
    head = "%s (%d..%d × %d..%d)" % (where, area[0], area[2], area[1], area[3])
    if not tops:
        return head + ": земли не видно (вода или не прочитано)"
    s = "%s: земля от %d до %d" % (head, min(tops) + 1, max(tops) + 1)
    if not p["dig"]:
        s += "; выше %d срезать нечего" % y
    else:
        soil, rock, other = kinds(p["dig"])
        high = max(h[1] for h in hs) + 1 if hs else y
        s += "; выше %d — %s до %d, %d блоков (%s)" % (
            y, "%d холм%s" % (len(hs), "" if len(hs) == 1 else "а" if len(hs) < 5 else "ов") if hs else "бугры", high,
            len(p["dig"]), ", ".join(w for w in ("почва %d" % soil if soil else "", "камень %d — киркой" % rock if rock else "",
                                                 "гравий и прочее %d" % other if other else "") if w))
    if p["kept"]:
        s += "; не трогаю: " + ", ".join("%s %d" % (KEPT_RU.get(k, k), n) for k, n in p["kept"].items())
    if p["floors"]:
        s += "; край — уступами по блоку (%d столбцов)" % len(p["floors"])
    if p["fill"]:
        s += "; низин засыпать — %d блоков" % len(p["fill"])
    if p["cover"]:
        s += "; где сверху останется камень или гравий — покрою почвой (%d)" % len(p["cover"])
    if look and any(h[2][0] <= look[0] or h[2][1] <= look[1] or h[2][2] >= look[2] or h[2][3] >= look[3] for h in hs):
        s += "; холм уходит за край осмотра — там оставлю уступы"
    return s


# ---- the dig zone (15.11: a volume zone «Раскопка», like the mine: everything inside it is cleared) ----

def _vol(b):
    return (b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1)


def zone_boxes(dig, most=8):
    """Boxes [x1, y1, z1, x2, y2, z2] (at most `most`, the zones' registry's limit) over the cells to dig: a layer's
    rectangle each, equal ones one over another made one, then the neighbouring pair that adds the least merged."""
    layers = {}
    for c in dig:
        layers.setdefault(c[1], []).append((c[0], c[2]))
    out = []
    for y in sorted(layers):
        xs, zs = [p[0] for p in layers[y]], [p[1] for p in layers[y]]
        r = [min(xs), y, min(zs), max(xs), y, max(zs)]
        last = out[-1] if out else None
        if last and last[4] == y - 1 and (last[0], last[2], last[3], last[5]) == (r[0], r[2], r[3], r[5]):
            last[4] = y
        else:
            out.append(r)
    while len(out) > most:
        best = None
        for i in range(len(out) - 1):
            a, b = out[i], out[i + 1]
            u = [min(a[k], b[k]) for k in range(3)] + [max(a[k], b[k]) for k in range(3, 6)]
            cost = _vol(u) - _vol(a) - _vol(b)
            if best is None or cost < best[0]:
                best = (cost, i, u)
        out[best[1]:best[1] + 2] = [best[2]]
    return out


def inside(boxes, x, y, z):
    return any(b[0] <= x <= b[3] and b[1] <= y <= b[4] and b[2] <= z <= b[5] for b in boxes)


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), min(b[2] for b in boxes),
            max(b[3] for b in boxes), max(b[4] for b in boxes), max(b[5] for b in boxes)]


def zone_plan(cells, boxes, guard=(), skip=()):
    """The work of a zone drawn by hand (or set from marks): every natural block inside its boxes, from the top down —
    but not the ground under a tree, a block beside water (it would run in), one in a guarded rectangle; anything not
    natural (built, a player's block) is left and counted. skip: cells the plan of a levelling leaves (steps).
    {"dig", "fill": [], "cover": [], "kept", "floors": {}} as plan()."""
    dig, kept = [], {}
    trees = {(x, z) for (x, y, z), c in cells.items() if TREE.match(c)}
    skip = {tuple(c[:3]) for c in skip}
    seen = set()
    for b in boxes:
        for x in range(b[0], b[3] + 1):
            for z in range(b[2], b[5] + 1):
                for y in range(b[4], b[1] - 1, -1):
                    if (x, y, z) in seen:
                        continue
                    seen.add((x, y, z))
                    c = cells.get((x, y, z), "air")
                    if OPEN.match(c) or WATER.match(c):
                        continue
                    why = None
                    if not NATURAL.match(c):
                        why = "tree" if TREE.match(c) else "built"
                    elif (x, y, z) in skip:
                        why = "steps"
                    elif (x, z) in trees:
                        why = "tree"
                    elif any(g[0] <= x <= g[2] and g[1] <= z <= g[3] for g in guard):
                        why = "охрана"
                    elif any(WATER.match(cells.get(n, "air")) for n in ((x + 1, y, z), (x - 1, y, z), (x, y, z + 1),
                                                                        (x, y, z - 1), (x, y + 1, z))):
                        why = "water"
                    if why:
                        kept[why] = kept.get(why, 0) + 1
                    else:
                        dig.append([x, y, z, c])
    dig.sort(key=lambda c: (-c[1], c[2], c[0] if c[2] % 2 == 0 else -c[0]))
    return {"dig": dig, "fill": [], "cover": [], "kept": kept, "floors": {}}


# ---- marks a player dug at the corners ----

def find_marks(cols, flat=2):
    """[(x, z, top)] of the corner marks a player dug: a column whose ground lies lower than all eight round it, in ground
    otherwise level (the eight within `flat` of each other) — a block or a short shaft taken out."""
    out = []
    for (x, z), c in cols.items():
        t = c["top"]
        if t is None or c["what"]:
            continue
        ring = [cols.get((x + dx, z + dz)) for dx in (-1, 0, 1) for dz in (-1, 0, 1) if dx or dz]
        if any(n is None or n["top"] is None or n["what"] for n in ring):
            continue
        tops = [n["top"] for n in ring]
        if min(tops) > t and max(tops) - min(tops) <= flat:
            out.append((x, z, t, min(tops)))
    return sorted(out)


def marks_rect(marks):
    """The rectangle [x1, z1, x2, z2] the marks make, or (None, why): two diagonal corners, or three or four at the
    corners of their box."""
    if len(marks) < 2:
        return None, "угловых ямок не видно (нашёл %d)" % len(marks)
    if len(marks) > 4:
        return None, "ямок %d — не пойму, какие из них углы (нужно 2 по диагонали или 4)" % len(marks)
    xs, zs = [m[0] for m in marks], [m[1] for m in marks]
    r = [min(xs), min(zs), max(xs), max(zs)]
    if r[0] == r[2] or r[1] == r[3]:
        return None, "ямки в один ряд — нужны углы по диагонали"
    if len(marks) > 2 and not all(m[0] in (r[0], r[2]) and m[1] in (r[1], r[3]) for m in marks):
        return None, "ямки не стоят по углам прямоугольника"
    if r[2] - r[0] + 1 > MAX_SIDE or r[3] - r[1] + 1 > MAX_SIDE:
        return None, "между ямками больше %d шагов" % MAX_SIDE
    return r, None
