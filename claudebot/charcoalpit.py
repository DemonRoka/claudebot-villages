"""Угольная яма — любая: найти её по скану, понять вход и составить цепочку приказов, чтобы заложить и поджечь.

17.10: «функция закладки угольной ямы должна быть универсальной… из цепочек команд типа пройти туда, положить
туда, дверь тут… бот должен обнаружить яму, обнаружить к ней проход или спуск и начать закладывать. Если это классическая
яма — построить ступеньку из земли или других простых блоков и заполнять слой за слоем снизу вверх; если есть дверь — от
дальней стенки до выхода».

find(grid, box, seed) читает скан мода (lookaround.parse_scan: клетка → код блока, «.» воздух, «~» вода) от клетки внутри
ямы (поленница, at=…, середина камеры):
- слой за слоем вниз и вверх, по 2D-связности клеток, куда можно класть (воздух, поленницы, трава): слой, замкнутый со
  всех сторон, — часть ямы; открытый в мир (за края скана или шире AREA) — над ямой; замкнутый, но шире 11 — не яма для
  игры; обрезанный краем скана с одной стороны — out["edge"], осмотреть ещё раз (rescan_box);
- игра берёт яму в кубе 11×11×11 вместе с огнём: в 11 слоёв крышка — в верхнем слое, на поленнице под ней;
- верх открыт — классическая яма: ступени из земли/камня в углу, если глубже одного слоя; засыпка верха и крышка;
- верх закрыт — камера: дымоход (слой в 1–2 клетки над ней) или воздух под люком — место крышки; дверь в стене — вход,
  поленницы кольцами от дальней стены к двери;
- стены из досок, брёвен, соломы — не яма (сарай, поленница в доме): огонь их сожжёт.
Цепочку приказов собирает plan(): build ступеней, build поленниц (32 в клетку, по сколько хватает в сумке), build засыпки,
charcoal (крышка, огонь, закрыть верх). Тело само подходит к каждой клетке и не встаёт в клетки, которые ещё класть
(Placing.cs MoveOutOf), а верхняя клетка ждёт нижнюю.
"""
import jsonio
import math
import os
import re
import time

PILE = 32
MAX = 11                    # 22.11: ямы любого размера до 11×11×11 — the game walks a pit within a cube of 11, the fire too
AREA = 256                  # a layer bigger than this is the open world, not a pit (a scan is 16 wide at most)
DEPTH = 12                  # layers down/up looked at from the seed (one past MAX: a pit too deep is told, not cut)
SCAN = 16                   # the widest scan box: 16×16×16 is the mod's 4096 blocks
PLANT = re.compile(r"^(tallgrass-|frostedtallgrass-|flower-|fern-|snowlayer|mushroom-|tallplant-|wildcrop|sapling-|grass-)")
BURNS = re.compile(r"(plank|log-|logsection|debarkedlog|wood|thatch|reed|hay|leaves|door-solid|door-sleek|fence|crate|chest|"
                   r"barrel|basket|carpet|bed-|ladder|bookshelf|table|chair|shelf|sign|torch)")
DOOR = re.compile(r"^(doorkiln|door-|cokeovendoor|woodenfencegate|roughhewnfencegate|ironfencegate)")
HATCH = re.compile(r"^trapdoor")
COVER = re.compile(r"^(soil-|cobblestone-|rock-|stonebricks-|claybricks-|mudbricks-|clay-|peat-)")     # firm, non-burning
UNCOVER = re.compile(r"^(soil-|peat-|clay-|gravel-|sand-|forestfloor)")    # loose ground thrown over a pit: dug off by hand
COAL = re.compile(r"^charcoalpile-(\d)$")     # what a burnt pit leaves: a pile of 1–8 layers, a charcoal a layer
DIRS2 = ((1, 0), (-1, 0), (0, 1), (0, -1))


def cavity(code):
    """A cell of the pit's inside: air, a pile already there, plants (cleared by the build), charcoal left by the last
    burn (18.10 Клод: a cellar pit full of charcoalpile read as «пустая, поленниц 0» — the piles passed for its walls)."""
    return code == "." or code == "groundstorage" or bool(PLANT.match(code or "")) or bool(COAL.match(code or ""))


def coal_layers(code):
    m = COAL.match(code or "")
    return int(m.group(1)) if m else 0


def _walk(grid, box, y, starts):
    """The 2D component (4-neighbours) of cavity cells at layer y round the start cells: (cells, why, sides).
    why: None — closed, a pit's layer; "wide" — closed, but wider than the game takes; "edge" — it runs on past the scan
    on one side (sides: the (dx, dz) it runs past), maybe a pit cut by the scan; "open" — the open world: past opposite
    sides of the scan, or wider than a pit can be. 22.11: ямы любого размера до 11×11×11 — an 11×11 layer is a pit."""
    x1, x2, z1, z2 = box
    seen, todo, sides = set(), [s for s in starts if cavity(grid.get(s, "#"))], set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        if len(seen) > AREA:
            return seen, "open", sides
        for dx, dz in DIRS2:
            q = (p[0] + dx, y, p[2] + dz)
            if not (x1 <= q[0] <= x2 and z1 <= q[2] <= z2):
                sides.add((dx, dz))         # it runs on past the scan
                continue
            if q not in seen and cavity(grid.get(q, "#")):
                todo.append(q)
    if not seen:
        return seen, None, sides
    w = max(c[0] for c in seen) - min(c[0] for c in seen) + 1
    l = max(c[2] for c in seen) - min(c[2] for c in seen) + 1
    if sides:
        across = ((1, 0) in sides and (-1, 0) in sides) or ((0, 1) in sides and (0, -1) in sides)
        return seen, "open" if across or w > MAX or l > MAX else "edge", sides
    return seen, "wide" if w > MAX or l > MAX else None, sides


def _layer(grid, box, y, starts):
    """The 2D component (4-neighbours) of cavity cells at layer y round the start cells: (cells, open)."""
    cells, why, _ = _walk(grid, box, y, starts)
    return cells, why is not None


def _wide(w, l):
    return "яма шире 11 клеток (%d×%d) — игра такую яму не возьмёт: сузь её землёй или камнем до 11" % (w, l)


def rescan_box(pit):
    """The next scan for a pit cut by the last one (find's "edge"): [x1,y1,z1,x2,y2,z2], 16 a side at most (the mod's 4096
    blocks), so that a pit of 11 with its walls and the cover over it fits — towards the side it was cut on, the top 3
    over the rim; None if it was not cut. 22.11: ямы любого размера до 11×11×11."""
    e, s = pit.get("edge"), pit.get("seen")
    if not e or not s:
        return None

    def span(lo, hi, d):
        if d > 0:
            a = lo - 2                      # it goes on past hi: at most MAX from lo, its wall after
        elif d < 0:
            a = hi + 2 - (SCAN - 1)
        else:
            a = (lo + hi) // 2 - (SCAN // 2 - 1)
        return a, a + SCAN - 1
    x1, x2 = span(s[0], s[3], e[0])
    z1, z2 = span(s[2], s[5], e[2])
    if e[1] > 0:
        y1 = s[1] - 2                       # the floor seen, the top cut: up from the floor
    else:
        y1 = s[4] + 3 - (SCAN - 1)          # the top 3 over the rim: down to MAX layers, the floor and one more
    return [x1, y1, z1, x2, y1 + SCAN - 1, z2]


def pit_near(grid, box, feet, r=6):
    """A pit by the bot's feet: the nearest cavity cell a layer or two below its feet whose layer is closed all round —
    not the air past a cliff or the scan's edge (17.10 sandbox: the platform's edge was nearer than the pit). None if none."""
    feet = tuple(feet)
    for dy in (1, 2):
        y = feet[1] - dy
        cand = sorted((c for c in grid if c[1] == y and cavity(grid[c]) and math.dist(c, feet) <= r),
                      key=lambda c: (math.dist(c, feet), c))
        tried = set()
        for c in cand:
            if c in tried:
                continue
            cells, opened = _layer(grid, box, y, [c])
            tried |= cells
            if not opened:
                return c
    return None


def holes_near(grid, box, feet, r=6):
    """One cell of each separate hole a layer or two below the feet, nearest first (to look at again round it)."""
    feet = tuple(feet)
    out, seen = [], set()
    for dy in (1, 2):
        y = feet[1] - dy
        for c in sorted((c for c in grid if c[1] == y and cavity(grid[c]) and math.dist(c, feet) <= r),
                        key=lambda c: (math.dist(c, feet), c)):
            if c in seen:
                continue
            cells, _ = _layer(grid, box, y, [c])
            seen |= cells
            out.append(c)
    return sorted(out, key=lambda c: (math.dist(c, feet), c))


def find(grid, box, ys, seed, piles=None):
    """The pit round seed in a scan (grid, box=(x1,x2,z1,z2), ys=(ymin,ymax)). piles: {(x,y,z): firewood} from the census.
    → {ok, kind (open|chamber), layers {y: [cells]}, floor, top, door, lid, hatch, cover, problems, ...}"""
    seed = tuple(seed)
    piles = piles or {}
    out = {"ok": False, "problems": [], "layers": {}, "kind": None, "door": None, "lid": None, "hatch": None, "cover": [],
           "piles": {}, "seed": list(seed)}
    if DOOR.match(grid.get(seed) or ""):
        # at= the kiln's door (18.10 Клод: «в 511797 108 511727 не воздух и не поленница (doorkiln-fire)», then the passage in
        # front of it taken for the pit): the side of it with charcoal or wood in it, else the bigger one.
        sides = [(seed[0] + dx, seed[1], seed[2] + dz) for dx, dz in DIRS2]
        sides = [c for c in sides if cavity(grid.get(c, "#"))]
        if sides:
            def weight(c):
                cells, opened = _layer(grid, box, c[1], [c])
                stuff = sum(1 for q in cells if grid.get(q) == "groundstorage" or COAL.match(grid.get(q) or ""))
                return (not opened, stuff, len(cells))
            seed = max(sides, key=weight)
            out["seed"] = list(seed)
    if not cavity(grid.get(seed, "#")):
        out["problems"].append("в %s не воздух и не поленница (%s)" % (_p(seed), grid.get(seed, "вне скана")))
        return out
    # The seed's layer, enclosed; from an open one (the seed over a pit) down into the pit.
    y = seed[1]
    cells, why, sides = _walk(grid, box, y, [seed])
    s = seed
    if why == "edge":
        # cut by the scan's edge: a pit's layer cut, or the air over a pit on a slope — a closed layer under it tells
        yy, ss = y, s
        while yy > ys[0] and cavity(grid.get((ss[0], yy - 1, ss[2]), "#")):
            yy -= 1
            ss = (ss[0], yy, ss[2])
            c3, w3, sd3 = _walk(grid, box, yy, [ss])
            if w3 not in ("edge", "open"):
                y, s, cells, why, sides = yy, ss, c3, w3, sd3
                break
    while why == "open" and y > ys[0] and cavity(grid.get((s[0], y - 1, s[2]), "#")):
        y -= 1
        s = (s[0], y, s[2])
        cells, why, sides = _walk(grid, box, y, [s])
    if why == "open":
        out["problems"].append("вокруг %s открыто — замкнутой ямы не вижу (стой у неё или дай at=x,y,z клетки внутри)" % _p(seed))
        return out
    if why == "wide":
        out["problems"].append(_wide(max(c[0] for c in cells) - min(c[0] for c in cells) + 1,
                                     max(c[2] for c in cells) - min(c[2] for c in cells) + 1))
        out["limits"] = ["wide"]
        return out
    edges = set(sides)                  # the sides the pit runs on past the scan (22.11: a big pit is looked at again)
    layers = {y: cells}
    lo = y
    while lo - 1 >= ys[0] and len(layers) < DEPTH:                    # down to the floor
        below = [(c[0], lo - 1, c[2]) for c in layers[lo] if cavity(grid.get((c[0], lo - 1, c[2]), "#"))]
        if not below:
            break
        c2, w, sd = _walk(grid, box, lo - 1, below)
        if w == "open":
            out["problems"].append("слой %d под ямой открыт в стороны — это не дно" % (lo - 1))
            return out
        if w == "wide":
            out["problems"].append(_wide(max(c[0] for c in c2) - min(c[0] for c in c2) + 1,
                                         max(c[2] for c in c2) - min(c[2] for c in c2) + 1))
            out["limits"] = ["wide"]
            return out
        edges |= sd
        lo -= 1
        layers[lo] = c2
    # the floor not seen: the scan ends under the pit's lowest layer, with more of it maybe below
    floor_cut = lo - 1 < ys[0] and len(layers) < DEPTH
    hi, top_open, hole, hole_in = y, False, None, None
    while hi + 1 <= ys[1] and len(layers) < DEPTH:                    # up to the ceiling or the open air
        above = [(c[0], hi + 1, c[2]) for c in layers[hi] if cavity(grid.get((c[0], hi + 1, c[2]), "#"))]
        if not above:
            break
        c2, w, sd = _walk(grid, box, hi + 1, above)
        if w in ("open", "wide"):
            top_open = True
            break
        # An empty cell or two in the cover right over wood laid to the full: the lid's place, not more pit (23.10
        # Мирослав in the iron lab: every time he opened the lid's spot it read as a new layer wanting 32 more — the pit
        # «grew» from 8 cells to 10 over an hour).
        if len(c2) <= 2 and all(grid.get(c) == "." or PLANT.match(grid.get(c) or "") for c in c2):
            if all(grid.get(c) == "groundstorage" for c in layers[hi]):
                hole = sorted(c2)
                break
            # 11 layers covered but over the lid, the lid's place empty in the top layer under that hole (22.11)
            under = {(c[0], hi, c[2]) for c in c2}
            if len(layers) >= MAX and under <= set(layers[hi]) and all(
                    grid.get(c) == "groundstorage" for c in layers[hi] if c not in under) and \
                    not any(grid.get(c) == "groundstorage" for c in under):
                hole_in = sorted(under)
                break
        edges |= sd
        hi += 1
        layers[hi] = c2
    top_cut = hi + 1 > ys[1] and not top_open
    if top_cut:
        out["problems"].append("скан кончился над ямой (слой %d) — осмотри выше" % hi)
    if edges or floor_cut or top_cut:
        # machine-readable for the next scan (macros._pit, rescan_box): where to shift, what was seen
        every = [c for cs in layers.values() for c in cs]
        out["edge"] = [1 if (1, 0) in edges else -1 if (-1, 0) in edges else 0, -1 if floor_cut else 1 if top_cut else 0,
                       1 if (0, 1) in edges else -1 if (0, -1) in edges else 0]
        out["seen"] = [min(c[0] for c in every), lo, min(c[2] for c in every), max(c[0] for c in every), hi,
                       max(c[2] for c in every)]
        out["start"] = list(s)
    if edges:
        out["problems"].append("яма уходит за край осмотра — встань ближе к её середине или дай at=x,y,z клетки посередине")
    if floor_cut:
        out["problems"].append("скан кончился под ямой — осмотри ниже")
    every = [c for cs in layers.values() for c in cs]
    w = max(c[0] for c in every) - min(c[0] for c in every) + 1
    l = max(c[2] for c in every) - min(c[2] for c in every) + 1
    limits = []
    if w > MAX or l > MAX:
        out["problems"].append(_wide(w, l))
        limits.append("wide")
    # A chimney: the top layer of a chamber only a cell or two over a much wider one — the lid's place, not wood.
    kind = "open" if top_open or hole or hole_in else "chamber"
    lid, hatch = None, None
    if kind == "open":
        # the lid's cell — the one nearest the middle: over the top layer; for 11 layers inside it, on the pile under it
        # (22.11: the game's cube of 11 holds the fire too — over 11 layers it would be the 12th)
        tops = sorted(layers[hi])
        mx = sum(c[0] for c in tops) / len(tops)
        mz = sum(c[2] for c in tops) / len(tops)
        mid = lambda c: (abs(c[0] - mx) + abs(c[2] - mz), c)        # noqa: E731
        if hole_in:
            lid = min(hole_in, key=mid)
        elif hole:
            lid = hole[0]
        elif len(layers) == MAX:
            free = [c for c in tops if grid.get(c) != "groundstorage"]
            lid = min(free, key=mid) if free else None
            if not lid:
                out["problems"].append("в верхнем слое все клетки заложены, а крышке место нужно в нём (яма в 11 слоёв): "
                                       "сними одну поленницу у середины — туда встанет крышка")
                limits.append("lid")
        else:
            lid = min(((c[0], hi + 1, c[2]) for c in tops), key=mid)
        if lid and lid[1] == hi:
            layers[hi] = [c for c in layers[hi] if c != lid]
            tops = sorted(layers[hi])
        out["cover"] = [[c[0], hi + 1, c[2]] for c in tops if (c[0], hi + 1, c[2]) != lid]
    if kind == "chamber":
        if hi > lo and len(layers[hi]) <= 2 and len(layers[hi - 1]) >= 3 * len(layers[hi]):
            lid = sorted(layers.pop(hi))[0]
            hi -= 1
            h = grid.get((lid[0], lid[1] + 1, lid[2]), "")
            hatch = [lid[0], lid[1] + 1, lid[2]] if HATCH.match(h) else None
        else:
            for c in sorted(layers[hi]):
                if HATCH.match(grid.get((c[0], c[1] + 1, c[2]), "")):
                    lid, hatch = c, [c[0], c[1] + 1, c[2]]
                    break
            if lid:
                layers[hi] = [c for c in layers[hi] if c != lid]
        if not lid:
            # Closed on top by ground thrown right over the wood (23.10 Ратмир in the iron lab: he covered his pit all over,
            # then «камера закрыта сверху без дымохода и люка» and nothing to do about it): a classic pit covered too soon.
            # The lid's place is one cover cell over a top pile, dug off — as a player opens the spot to light.
            ceiling = [(c[0], hi + 1, c[2]) for c in sorted(layers[hi])]
            soft = [q for q in ceiling if UNCOVER.match(grid.get(q, "")) and cavity(grid.get((q[0], q[1] + 1, q[2]), "#"))]
            if soft and not any(cavity(grid.get(q, "#")) for q in ceiling):
                mx = sum(q[0] for q in ceiling) / len(ceiling)
                mz = sum(q[2] for q in ceiling) / len(ceiling)
                lid = min(soft, key=lambda q: (abs(q[0] - mx) + abs(q[2] - mz), q))
                out["uncover"] = [list(lid)]
                kind = "covered"
            else:
                out["problems"].append("камера закрыта сверху без дымохода и люка — негде поставить крышку: сними одну клетку "
                                       "потолка над поленницей (там встанет крышка) или сделай дымоход с люком")
    # The walls: doors (the way in), what burns (not a pit), water.
    allcells = {c for cs in layers.values() for c in cs}
    doors, burning, water = [], set(), set()
    for c in allcells:
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, -1, 0)):
            q = (c[0] + dx, c[1] + dy, c[2] + dz)
            if q in allcells or q == lid:
                continue
            code = grid.get(q, "")
            if DOOR.match(code):
                if list(q) not in doors:
                    doors.append(list(q))
            elif code == "~":
                water.add(q)
            elif BURNS.search(code) and not DOOR.match(code):
                burning.add((q, code))
    if water:
        out["problems"].append("в яме вода у %s" % ", ".join(_p(q) for q in sorted(water)[:3]))
    if burning:
        # «горючие», not «горят»: nothing burns yet (23.10 lab: Ратмир read «стены горят (… leaves-grown7-maple)» as a
        # fire and told the elder «огонь пошёл в стены и в клёны» — the lighting had failed, no fire at all)
        out["problems"].append("стены из горючего (%s) — огня нет, но при розжиге загорятся: замени их землёй или камнем, "
                               "иначе это не угольная яма" % ", ".join("%s %s" % (_p(q), c) for q, c in sorted(burning)[:3]))
    out["coal"] = {c: coal_layers(grid.get(c)) for c in sorted(allcells) if coal_layers(grid.get(c))}
    for c in allcells:
        if grid.get(c) == "groundstorage":
            n = piles.get(c)
            if n == 0:
                out["problems"].append("в %s лежит не дрова" % _p(c))
            out["piles"][c] = n if n is not None else PILE        # not in the census yet: taken as laid
    door = doors[0] if doors else None
    if kind == "chamber" and not door and not lid:
        out["problems"].append("в камеру нет входа: ни двери в стене, ни открытого верха, ни дымохода")
    if len(layers) > MAX:
        out["problems"].append("яма глубже 11 слоёв — игра возьмёт только 11: засыпь низ землёй до 11 слоёв")
        limits.append("deep")
    elif len(layers) == MAX and lid and lid[1] > hi:
        out["problems"].append("яма в 11 слоёв, а крышка над ней была бы двенадцатым — игра возьмёт только 11: сними одну "
                               "поленницу верхнего слоя у середины, туда встанет крышка")
        limits.append("lid")
    if limits:
        out["limits"] = limits
    if lid and kind in ("open", "covered"):
        # The lid's own sides close too: by an edge of the pit they are the open air over the ground, and the game takes
        # them for holes (BlockEntityCharcoalPit.FindHolesInPit) — 23.10 Ратмир's 2×2 pit, «not closed: 2 gaps» beside it.
        # (A lid inside the top layer has the pit's own piles there.)
        taken = {tuple(c) for c in out["cover"]} | {tuple(lid)} | allcells
        for dx, dz in DIRS2:
            q = (lid[0] + dx, lid[1], lid[2] + dz)
            if q not in taken and cavity(grid.get(q, "#")):
                out["cover"].append(list(q))
    out.update(kind=kind, floor=lo, top=hi, door=door, lid=list(lid) if lid else None, hatch=hatch,
               layers={y: sorted(cs) for y, cs in layers.items()})
    g = gaps(grid, out)
    # An empty cell beside the wood or the lid is shut with the cover (23.10 Мирослав's 3x4 pit: «3 gaps» the resident had no
    # order to fill); what burns or water no soil makes a pit of.
    out["cover"] += [list(q) for q, why in g if why == "пусто" and list(q) not in out["cover"]]
    g = [(q, why) for q, why in g if why != "пусто"]
    if g:
        out["problems"].append("щели, через которые уйдёт огонь: %s — закрой их землёй или камнем, иначе дрова сгорят, а не "
                               "станут углём" % ", ".join("%s (%s)" % (_p(q), why) for q, why in g[:3]))
    out["ok"] = not out["problems"]
    return out


def gaps(grid, pit):
    """Where the fire would get out once the pit is laid and covered as planned, as the game sees it
    (BlockEntityCharcoalPit.FindHolesInPit): beside the wood and the lid, anything not a firm block — air, a plant, water,
    or something that burns. The lid's top is shut right after lighting; doors and a hatch are the pit's own."""
    inside = {tuple(c) for cs in pit["layers"].values() for c in cs}
    lid = tuple(pit["lid"]) if pit.get("lid") else None
    shut = inside | {tuple(c) for c in pit.get("cover") or []} | ({lid} if lid else set())
    out, seen = [], set()
    for c in sorted(inside | ({lid} if lid else set())):
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, -1, 0), (0, 1, 0)):
            q = (c[0] + dx, c[1] + dy, c[2] + dz)
            if q in shut or q in seen or (c == lid and dy == 1):
                continue
            code = grid.get(q, "#")
            if code == "#" or DOOR.match(code) or HATCH.match(code):
                continue
            why = "вода" if code == "~" else "пусто" if cavity(code) else "горит" if BURNS.search(code) else None
            if why:
                seen.add(q)
                out.append((q, why))
    return out


def steps_for(pit):
    """Soil steps into an open pit deeper than one layer: a stair along a wall from a corner, as a player digs in — the
    column at the corner d-1 high, the next d-2, … (ORDERS.md: «сложи ступени из земли вдоль стены»). [] when shallow.
    No wall that long: on round the corner along the walls. None if even that is too short — why in pit["steps_why"]."""
    pit.pop("steps_why", None)
    hi = pit["top"]
    empty = {y: [c for c in cs if tuple(c) not in pit["piles"]] for y, cs in pit["layers"].items()}
    if not any(empty.values()):
        return []
    lo = min(y for y, cs in empty.items() if cs)        # the lowest layer still to lay: the stair stands on the piles under it
    d = hi - lo + 1
    if pit["kind"] != "open" or d < 2:
        return []
    bottom = {tuple(c) for c in empty[lo]}
    for corner in sorted(bottom):
        for dx, dz in DIRS2:
            run = [(corner[0] + dx * i, lo, corner[2] + dz * i) for i in range(d - 1)]
            if not all(c in bottom for c in run):
                continue
            # along a wall: every cell of the run has a wall on the same side
            sx, sz = -dz, dx
            if not all((c[0] + sx, lo, c[2] + sz) not in bottom for c in run) and \
               not all((c[0] - sx, lo, c[2] - sz) not in bottom for c in run):
                continue
            if (corner[0] - dx, lo, corner[2] - dz) in bottom:      # starts in a corner, not mid-wall
                continue
            cells = []
            for i, c in enumerate(run):
                for k in range(d - 1 - i):
                    cells.append([c[0], lo + k, c[2]])
            if all(tuple(c) in {tuple(e) for e in empty.get(c[1], [])} for c in cells):
                return cells
    # 22.11: ямы любого размера до 11×11×11 — a narrow deep pit (5×5×11) has no wall d-1 long: the stair goes on round the
    # corner, along the walls of the bottom layer, the columns d-1, d-2, … 1 high on cells one after another.
    def walled(c):
        return any((c[0] + dx, lo, c[2] + dz) not in bottom for dx, dz in DIRS2)
    rim = [c for c in bottom if walled(c)]
    if len(rim) < d - 1:
        pit["steps_why"] = ("яма слишком узкая для такой глубины: ступени из земли не уложить (нужно %d клеток вдоль стен, "
                            "есть %d) — шире или мельче" % (d - 1, len(rim)))
        return None
    sets = {y: {tuple(e) for e in cs} for y, cs in empty.items()}
    for corner in sorted(bottom):
        if not any((corner[0] + ax, lo, corner[2] + az) not in bottom and (corner[0] + bx, lo, corner[2] + bz) not in bottom
                   for (ax, az), (bx, bz) in (((1, 0), (0, 1)), ((1, 0), (0, -1)), ((-1, 0), (0, 1)), ((-1, 0), (0, -1)))):
            continue                        # starts in a corner
        for d0 in DIRS2:
            path = _along_walls(bottom, walled, corner, d0, d - 1)
            if not path:
                continue
            cells = [[c[0], lo + k, c[2]] for i, c in enumerate(path) for k in range(d - 1 - i)]
            if all(tuple(c) in sets.get(c[1], ()) for c in cells):
                return cells
    pit["steps_why"] = "ступени из земли вдоль стен не уложить: нет пути вдоль стен в %d клеток" % (d - 1)
    return None


def _along_walls(bottom, walled, start, d0, n):
    """n cells one after another along the walls from start, first towards d0, turning at the corners; None if stuck."""
    path, seen, (dx, dz) = [start], {start}, d0
    while len(path) < n:
        p = path[-1]
        for ndx, ndz in ((dx, dz), (-dz, dx), (dz, -dx)):         # straight on, else round the corner
            q = (p[0] + ndx, p[1], p[2] + ndz)
            if q in bottom and q not in seen and walled(q):
                break
        else:
            return None
        path.append(q)
        seen.add(q)
        dx, dz = ndx, ndz
    return path


def fill_order(pit, steps=()):
    """The empty cells to lay, in order: open pit — layer by layer from the bottom, each from the far side to the stair;
    chamber — ring by ring from the far wall to the door, every column from the bottom."""
    taken = {tuple(c) for c in steps} | set(pit["piles"]) | set(pit.get("coal") or {})
    cells = [c for y in sorted(pit["layers"]) for c in pit["layers"][y] if tuple(c) not in taken]
    if pit["kind"] == "chamber" and pit["door"]:
        d = pit["door"]
        return [list(c) for c in sorted(cells, key=lambda c: (-round(math.hypot(c[0] - d[0], c[2] - d[2]), 3), c[1], c[0], c[2]))]
    exit_ = tuple(steps[-1]) if steps else tuple(pit["lid"]) if pit["kind"] == "chamber" and pit["lid"] else None
    if exit_ is None:
        b = pit["layers"][pit["floor"]]
        exit_ = (b[0][0], pit["floor"], b[0][2])
    return [list(c) for c in sorted(cells, key=lambda c: (c[1], -round(math.hypot(c[0] - exit_[0], c[2] - exit_[2]), 3), c[0], c[2]))]


def coal_order(pit):
    """The charcoal piles to dig out, top down (the game takes a charcoal column's top layer whatever cell is hit), each
    layer from the side nearest the way in: the door, else the lid."""
    coal = pit.get("coal") or {}
    way = pit.get("door") or pit.get("lid") or [0, 0, 0]
    return [list(c) for c in sorted(coal, key=lambda c: (-c[1], round(math.hypot(c[0] - way[0], c[2] - way[2]), 3), c[0], c[2]))]


FIRM_COVER = "soil|peat|clay|gravel|sand|forestfloor|cobblestone|rock|stonebricks|mudbricks"     # `dig only=` of the cover


def uncover_coal(grid, pit):
    """The cover to dig off before the charcoal can be seen, top down. A burnt pit stays shut as it was lit: the lid's
    firepit burns away and leaves a pocket of air over the charcoal, closed by the cover on its sides and top — from
    outside no side of a pile is in sight (23.10 eng-zima on the stand: a one-cell pit, `яма выкопать` → «can't see it
    from where I stand»). As a player opens it: the cover right over each charcoal column, and round the lid's pocket
    what was laid there (a cell with open air over it — not the ground the pit is dug in). Nothing for a chamber with a
    door or a hatch: that is its way in."""
    coal = pit.get("coal") or {}
    if not coal or pit.get("door") or pit.get("hatch"):
        return []
    inside = {tuple(c) for cs in pit["layers"].values() for c in cs}
    if pit.get("lid"):
        inside.add(tuple(pit["lid"]))

    def firm(q):
        code = grid.get(q, "")
        return bool(COVER.match(code) or UNCOVER.match(code))
    out = []

    def add(q):
        if q not in out and firm(q):
            out.append(q)
    tops = {}
    for c in coal:
        tops[(c[0], c[2])] = max(tops.get((c[0], c[2]), c[1]), c[1])
    for (x, z), y in sorted(tops.items()):
        q = (x, y + 1, z)
        while q in inside and cavity(grid.get(q, "#")) and not coal_layers(grid.get(q)):      # the lid's pocket
            for dx, dz in DIRS2:
                s = (q[0] + dx, q[1], q[2] + dz)
                if s not in inside and cavity(grid.get((s[0], s[1] + 1, s[2]), "#")):
                    add(s)
            q = (x, q[1] + 1, z)
        add(q)
    return [list(c) for c in sorted(out, key=lambda c: (-c[1], c[0], c[2]))]


LIT = re.compile(r"^charcoalpit")       # the game's smouldering pit: the lid once lit (BlockCharcoalPit)


def burning(grid, cells, r=2):
    """The smouldering lid by these cells (the pit's, or the cell asked about), or None. A lit pit is not to be touched:
    14.11 «Проба» валундрагм — Ярополк's pit smouldered at 48766 112 60720, Василиса's `яма разжечь` read it as «засыпанная
    сверху», dug the cover over the other pile for a new lid, and the wood burnt away."""
    lids = [c for c, code in grid.items() if LIT.match(str(code or ""))]
    near = [l for l in lids for c in cells if max(abs(l[0] - c[0]), abs(l[1] - c[1]), abs(l[2] - c[2])) <= r]
    return min(near) if near else None


BURNING = ("яма уже горит — тлеет под крышкой у %s; засыпку не трогать: хоть одна щель — и дрова сгорят без угля. Уголь будет, "
           "когда прогорит (крышка пропадёт, внутри — кучи угля), тогда `яма выкопать`")

# When a smouldering pit was lit and when it is done, as far as anyone knows (24.11 «Проба» e283: Путята's pit at 47838 112
# 61015 smouldered under its lid, the mod's works.json had no record of it — lit by no order of his —, «разжечь угольную
# яму» answered «яма уже горит» three times, and he told Забава «тлеет под крышкой», then «не знаю, прогорела ли»). The
# mod's record when it has one; else the first time a resident's look saw the lid (claudebots/pits-lit-seen.json).
SEEN_LIT = "pits-lit-seen.json"
BURN_REAL = 2220            # s: a pit burns 18 game hours — about 37 min at the servers' day; the mod's own records rule
STUCK_TIMES = 2.5           # a lid still there this many burns after it was first seen: a gap restarts its timer


def _hm(t):
    return time.strftime("%H:%M", time.localtime(float(t)))


def _seen(data, lid, now):
    """The first time this lid was seen smouldering (kept, the stale ones dropped), as a float."""
    path = os.path.join(data, "claudebots", SEEN_LIT)
    rows = jsonio.read(path, {}, kind=dict)
    key = ",".join(str(int(v)) for v in lid)
    rows = {k: v for k, v in rows.items() if now - float(v.get("last") or 0) < 6 * 3600}     # (a lid not seen for hours: gone)
    row = rows.get(key) or {"first": round(now)}
    row["last"] = round(now)
    rows[key] = row
    try:
        jsonio.write(path, rows, makedirs=False)
    except OSError:
        pass
    return float(row["first"])


def burn_span(data):
    """How long a pit burns in real seconds here: the mod's charcoal records (until − lit), their middle; else BURN_REAL."""
    try:
        import works
        spans = sorted(float(w["until"]) - float(w["lit"]) for w in works.rows(data)
                       if w.get("kind") == "charcoal" and w.get("lit") and w.get("until"))
        spans = [s for s in spans if 300 < s < 6 * 3600]
        return spans[len(spans) // 2] if spans else BURN_REAL
    except Exception:      # noqa: BLE001
        return BURN_REAL


def burn_words(data, lid, now=None):
    """«зажгли в 21:14, прогорит около 21:51» — the burn's real state in words for the one who looks at it."""
    now = time.time() if now is None else now
    rec = None
    try:
        import works
        rec = next((w for w in works.rows(data) if w.get("kind") == "charcoal"
                    and max(abs(int(a) - int(b)) for a, b in zip(w["pos"], lid)) <= 2), None)
    except Exception:      # noqa: BLE001
        rec = None
    if rec and rec.get("state") == "burning" and rec.get("until"):
        lit = (" зажгли в %s (%s)," % (_hm(rec["lit"]), rec.get("name") or "кто-то")) if rec.get("lit") else ""
        late = now > float(rec["until"]) + 600
        return ("по записи%s прогореть должна была к %s — раз крышка ещё тлеет, в засыпке щель: огонь начинается заново; "
                "найти и закрыть щель землёй (`яма осмотр` у крышки)" % (lit, _hm(rec["until"])) if late else
                "по записи%s прогорит около %s" % (lit, _hm(rec["until"])))
    span = burn_span(data)
    first = _seen(data, lid, now)
    if now - first > STUCK_TIMES * span:
        return ("когда зажгли, не записано; тлеет как минимум с %s — дольше, чем горит яма (около %d мин): в засыпке, похоже, "
                "щель, огонь начинается заново; найти и закрыть щель землёй (`яма осмотр` у крышки)"
                % (_hm(first), span // 60))
    return ("когда зажгли, не записано; тлеет как минимум с %s (тогда её увидели), горит яма около %d мин — прогорит не "
            "раньше %s" % (_hm(first), span // 60, _hm(first + span)))


def need(pit, steps=()):
    """Firewood still to lay: the empty cells and the piles not full."""
    topup = sum(max(0, PILE - n) for n in pit["piles"].values())
    return len(fill_order(pit, steps)) * PILE + topup


def describe(pit, steps=None):
    if not pit["ok"] and not pit["layers"]:
        return "ямы не нашёл: " + "; ".join(pit["problems"])
    # 22.11: ямы любого размера до 11×11×11 — short for a big pit too (a small model reads it): size, piles, no cell lists
    lay = pit["layers"]
    st = steps if steps is not None else steps_for(pit) if pit["kind"] == "open" else []
    kind = {"open": "открытая яма", "covered": "яма, засыпанная сверху"}.get(pit["kind"], "камера")
    xs = [c[0] for v in lay.values() for c in v]
    zs = [c[2] for v in lay.values() for c in v]
    laid = len(pit["piles"])
    parts = ["%s %d×%d×%d (слои %d–%d): поленниц %d из %d, класть ещё %d поленьев" % (
        kind, max(xs) - min(xs) + 1, max(zs) - min(zs) + 1, pit["top"] - pit["floor"] + 1, pit["floor"], pit["top"],
        laid, laid + len(fill_order(pit, st or ())), need(pit, st or ()))]
    coal = pit.get("coal") or {}
    if coal:
        parts.append("в яме готовый уголь: %d куч(и), около %d угля — сначала выкопать (`яма выкопать`: копка сверху вниз, "
                     "уголь подбирается)" % (len(coal), sum(coal.values())))
    if pit["door"]:
        parts.append("вход — %s" % _p(pit["door"]))
    elif pit["kind"] == "open":
        parts.append("вход сверху" + (", ступени из земли от угла вдоль стен (%d блоков)" % len(st) if st else
                                      ", " + pit["steps_why"] if pit.get("steps_why") else
                                      ", ступени не нужны" if st == [] else ", для ступеней нет стены нужной длины"))
    elif pit["kind"] == "chamber" and pit["lid"]:
        parts.append("двери нет — кладу сверху, через дымоход")
    if pit.get("uncover"):
        parts.append("крышка — %s: снять там засыпку (одну клетку над поленницей), туда встанет крышка-костёр" % _p(pit["lid"]))
    elif pit["lid"]:
        parts.append("крышка — %s%s%s" % (_p(pit["lid"]), " под люком %s" % _p(pit["hatch"]) if pit["hatch"] else "",
                                          " (в верхнем слое: там поленницы не класть)"
                                          if pit["kind"] == "open" and pit["lid"][1] == pit["top"] else ""))
    if pit["cover"]:
        parts.append("засыпать %d клеток (верх и бока крышки)" % len(pit["cover"]))
    if pit["problems"]:
        parts.append("беда: " + "; ".join(pit["problems"]))
    return "; ".join(parts) + "."


def _p(c):
    return " ".join(str(v) for v in c)
