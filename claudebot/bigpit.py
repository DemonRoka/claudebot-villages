"""Угольная яма нужного размера — до 11×11×11.

22.11 the owner: «навык по созданию угольных ям должен иметь возможность создавать угольные ямы любого размера вплоть до
11 на 11 на 11». The skill «яма» (macros._pit) lays, lights and empties a pit of any shape it finds in the world; this
module makes the hole: `яма новая <Ш>x<Д>[x<Г>] [at=x,z | at=x,y,z] [смотреть]` (macros._pit → new).

- The place: the mod's scans round at= (the rectangle's middle) or round the resident; a rectangle fits when its top is
  natural ground at one level, open above (grass, snow), every block of the box natural ground (no cave, water or
  anything built; rock only with a pickaxe), the walls round each layer and the floor firm (soil, rock, clay — not air,
  water, gravel, sand or wood), nothing that burns within 2 blocks, off buildings, plots, roads, zones and other pits
  (kilnsite.zones — the same closed places as for the kilns). The exact spot first, else the nearest that fits.
- The hole: a dig zone of the village («Раскопка», zones.py kind "dig") and its work (levelwork.start with the zone, as
  `выровнять зона ID`): taken out layer by layer from the top, the spoil to a store or a heap by the pit, others help
  (`выровнять помочь N`), it survives pauses and restarts.
- The way in and out: a deep pit keeps a stair of soil along a wall undug — the cells the laying would build as steps
  (charcoalpit.steps_for); the zone's boxes leave them out. A zone takes at most 8 boxes and every step needs a box of
  its own, so a deep pit is dug in parts one under another (each a zone and a work, the next begun when the one over
  it is done: `яма новая дальше`).
- The registry claudebots/charpits.json: the village's fillers skip these holes (routine.charpit_rects → rects).
Laying, lighting and emptying stay the «яма» skill's: it reads the pit from the world.
"""
import json
import math
import os
import re
import time

import ctl
import levelland as ll

MAX = 11                    # the game takes a charcoal pit only inside a cube of 11×11×11 (with its fire)
RING = 2                    # blocks round the pit looked at for what burns
SEARCH = 6                  # how far the rectangle may move off the place asked
PILE = 32                   # firewood a cell
COAL = 6                    # charcoal a cell, about (a pile of 32 gives some 6)
ZONE_BOXES = 8              # zones.boxes: at most 8 boxes a zone
SCAN_MOST = 4000            # the mod's scan takes at most 4096 blocks
USAGE = ("яма новая <ширина>x<длина>[x<глубина>] [at=x,z] [смотреть] — например: яма новая 5x5x2 "
         "(список ям: яма новая список)")
LIMIT = "игра берёт угольную яму не больше 11×11×11: каждая сторона и глубина — от 1 до 11"

# over the pit: the dig takes it (snow too — 22.11 «Проба», winter: snow over every cell of soil hid every place)
OPEN = re.compile(r"^(tallgrass|frostedtallgrass|flower|fern|tallfern|snowlayer|loose)")
FIRM = re.compile(r"^(soil-|forestfloor|rock-|crackedrock-|ore-|rawclay-|clay-|peat-|cobblestone-|stonebricks-|"
                  r"claybricks-|mudbricks-|packeddirt)")     # a wall the fire does not get through and that stands
LOOSE = re.compile(r"^(gravel-|sand-|muddygravel|claygravel)")      # falls in when the side is opened
# what burns near a pit (as routine.charpit_from_scan's `burns`)
BURNS = re.compile(r"^(log|leaves|plank|hay|pitkiln|firepit|charcoalpit|groundstorage|fence|door|bed-|chest|crate|"
                   r"storagevessel|basket|stationarybasket|thatch|slantedroofing|sapling|fruitingbush)")
LIST_WORDS = ("список", "ямы", "list", "дальше", "next")
LOOK_WORDS = ("смотреть", "посмотреть", "look")


def _fail(text):
    import macros
    return macros.Fail(text)


def _p(c):
    return " ".join(str(int(v)) for v in c if v is not None)


def _n(n, one, few, many):
    """«1 блок», «3 блока», «25 блоков»."""
    k = abs(int(n))
    form = one if k % 10 == 1 and k % 100 != 11 else few if 2 <= k % 10 <= 4 and not 12 <= k % 100 <= 14 else many
    return "%d %s" % (n, form)


# ---- the size ----

def parse_size(words, kv):
    """[w, l, d] from «5x5x1», «5х5х1», «5*5*1», «5 на 5 на 1», «5 5 1», размер=/size=; two numbers — depth 1. None: no
    size said. Raises Fail on a size the game does not take."""
    raw = kv.get("размер", kv.get("size"))
    if isinstance(raw, (list, tuple)):
        text = " ".join(str(v) for v in raw)
    elif raw is not None:
        text = str(raw)
    else:
        text = " ".join(str(w) for w in words)
    text = text.lower().strip()
    if not text:
        return None
    nums = re.findall(r"\d+", text)
    rest = re.sub(r"(x|х|×|\*|на|,|\s)", "", re.sub(r"\d+", " ", text))
    if rest or len(nums) not in (2, 3):
        raise _fail("не понял размер «%s»: %s" % (text, USAGE))
    size = [int(n) for n in nums] + ([1] if len(nums) == 2 else [])
    if any(v < 1 or v > MAX for v in size):
        raise _fail(LIMIT)
    return size


def _at(kv):
    """(x, y or None, z) of at=, or None."""
    v = kv.get("at")
    if v is None:
        return None
    parts = v if isinstance(v, (list, tuple)) else [p for p in re.split(r"[,; ]+", str(v).strip("[]")) if p]
    try:
        nums = [int(math.floor(float(p))) for p in parts]
    except (TypeError, ValueError):
        raise _fail("at=x,z или at=x,y,z — середина будущей ямы")
    if len(nums) == 2:
        return nums[0], None, nums[1]
    if len(nums) == 3:
        return nums[0], nums[1], nums[2]
    raise _fail("at=x,z или at=x,y,z — середина будущей ямы")


# ---- the stair and the zone's boxes ----

def _synthetic(x1, z1, x2, z2, floor, top):
    """A pit dict as charcoalpit.find gives it, for a box not dug yet (all its cells empty)."""
    layers = {y: [(x, y, z) for x in range(x1, x2 + 1) for z in range(z1, z2 + 1)] for y in range(floor, top + 1)}
    return {"kind": "open", "layers": layers, "floor": floor, "top": top, "piles": {}, "coal": {}, "door": None,
            "lid": None, "cover": [], "ok": True, "problems": []}


def stairs(w, l, d):
    """The soil steps of a pit w×l×d with its corner at (0, 0, 0) and its floor at y 0: [[x, y, z]]; [] shallow; None
    too narrow for its depth; raises Fail when they cannot be worked out."""
    if d < 2:
        return []
    try:
        import charcoalpit as cp
        st = cp.steps_for(_synthetic(0, 0, w - 1, l - 1, 0, d - 1))
    except Exception:      # noqa: BLE001 — the steps' code is another's: its failure is words, not a crash
        raise _fail("не вышло рассчитать ступени для ямы %d×%d×%d — попробуй другой размер" % (w, l, d))
    if st is None:
        return None
    return [[int(c[0]), int(c[1]), int(c[2])] for c in st]


def _rects(cols):
    """Rectangles (x1, z1, x2, z2) that cover a set of columns exactly: the largest one first, then the rest."""
    left, out = set(cols), []
    while left:
        bx2 = max(c[0] for c in left)
        bz2 = max(c[1] for c in left)
        best = None
        for xa, za in sorted(left):
            zlim = bz2
            for xb in range(xa, bx2 + 1):
                if (xb, za) not in left:
                    break
                zb = za
                while zb + 1 <= zlim and (xb, zb + 1) in left:
                    zb += 1
                zlim = zb
                area = (xb - xa + 1) * (zlim - za + 1)
                if best is None or area > best[0]:
                    best = (area, xa, za, xb, zlim)
        _a, xa, za, xb, zb = best
        out.append((xa, za, xb, zb))
        left -= {(x, z) for x in range(xa, xb + 1) for z in range(za, zb + 1)}
    return out


def stages(box, steps):
    """The zone's boxes of a pit box [x1, y1, z1, x2, y2, z2] with its stair left out: [[box, …], …] — one list a part,
    from the top down. A zone takes at most 8 boxes and each step's top is the bottom of a box of its own, so a deep
    pit is dug in parts one under another."""
    x1, floor, z1, x2, top, z2 = box
    low = {(x, z): floor for x in range(x1, x2 + 1) for z in range(z1, z2 + 1)}
    for c in steps or []:
        low[(c[0], c[2])] = max(low[(c[0], c[2])], c[1] + 1)     # (a step is a column from the floor up)

    def boxes(ylo, yhi):
        groups = {}
        for col, lo in low.items():
            if lo <= yhi:
                groups.setdefault(max(ylo, lo), set()).add(col)
        out = []
        for y0 in sorted(groups, reverse=True):
            for a, b, c, e in _rects(groups[y0]):
                out.append([a, y0, b, c, yhi, e])
        return out

    out, yhi = [], top
    while yhi >= floor:
        ylo, best = yhi, boxes(yhi, yhi)
        while ylo - 1 >= floor:
            nb = boxes(ylo - 1, yhi)
            if len(nb) > ZONE_BOXES:
                break
            ylo, best = ylo - 1, nb
        out.append(best)
        yhi = ylo - 1
    return out


def _vol(b):
    return (b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1)


def lay_cells(size, steps):
    """Cells the firewood goes in: the box but the stair (an 11-deep pit: one less — its fire stands in the top layer)."""
    w, l, d = size
    n = w * l * d - len(steps or [])
    return n - 1 if d >= MAX else n


# ---- the land ----

def _scan(box):
    """The mod's scan of a box (≤4096 blocks): {(x, y, z): code, "." air, "~" water}."""
    import macros
    import lookaround
    st, msg = macros.ask({"do": "scan", "box": box}, 30)
    for _ in range(3):
        if "not loaded" not in (msg or ""):
            break
        time.sleep(3)
        st, msg = macros.ask({"do": "scan", "box": box}, 30)
    if st not in ("ok", "done"):
        raise _fail("скан не вышел: %s" % (msg or "")[:200])
    try:
        return lookaround.parse_scan(msg)[0]
    except ValueError as ex:
        raise _fail("скан не вышел: %s" % str(ex)[:200])


def _scan_rect(rect, ylo, yhi):
    grid = {}
    for b in ll.bands(rect, ylo, yhi, SCAN_MOST):
        grid.update(_scan(b))
    return grid


def _top(grid, x, z, ylo, yhi):
    """y of the column's top block (air, grass and snow over it not counted); None: none seen, or the top at the scan's
    roof (the ground goes higher than was read)."""
    for y in range(yhi, ylo - 1, -1):
        c = grid.get((x, y, z))
        if c is None:
            return None
        if c == "." or OPEN.match(c):
            continue
        return None if y == yhi else y
    return None


def _ground(cx, cz, hint):
    """The ground's top at the middle asked (a 3×3 column read round it): its y, or raises Fail."""
    lo, hi = (max(1, hint - 40), hint + 40) if hint is not None else (40, 220)
    g = _scan([cx - 1, lo, cz - 1, cx + 1, hi, cz + 1])
    tops = sorted(t for t in (_top(g, x, z, lo, hi) for x in range(cx - 1, cx + 2) for z in range(cz - 1, cz + 2))
                  if t is not None)
    if not tops:
        raise _fail("у %d %d не видно земли — назови место at=x,z, где земля" % (cx, cz))
    return tops[len(tops) // 2]


def _burn_word(code):
    c = str(code)
    if c.startswith(("log", "leaves", "sapling", "fruitingbush")):
        return "дерево или куст"
    if c.startswith(("chest", "crate", "basket", "stationarybasket", "storagevessel")):
        return "сундук или корзина"
    if c.startswith("groundstorage"):
        return "вещи на земле"
    if c.startswith("hay"):
        return "сено"
    if c.startswith(("pitkiln", "firepit", "charcoalpit")):
        return "печь или костёр"
    return "дерево постройки (%s)" % c


def _wall_word(code, where):
    if code is None:
        return "%s не видно" % where
    if code == ".":
        return "пустота %s" % where
    if code == "~":
        return "вода %s" % where
    if LOOSE.match(code):
        return "гравий или песок %s — осыплется" % where
    if BURNS.match(code):
        return "%s %s — сгорит" % (_burn_word(code), where)
    return "%s не земля и не камень (%s)" % (where, code)


class _Ctx:
    """What kilnsite.zones reads of a routine's ctx: the data folder, the place's board and its middle."""

    def __init__(self, data, view):
        self.data, self.view = data, view or {}
        self.vid = self.view.get("id")

    def center(self):
        c = self.view.get("center")
        return [c[0], c[-1]] if c else None


UNCHECKED = "не вышло проверить занятые места (постройки, дороги, участки) — попробуй ещё раз чуть позже"


class Land:
    """The scanned land round the place and the checks of a rectangle on it."""

    def __init__(self, data, grid, rect, ylo, yhi, pick, view=None, skip_pit=None):
        self.data, self.grid, self.rect, self.ylo, self.yhi, self.pick = data, grid, rect, ylo, yhi, pick
        self.tops = {(x, z): _top(grid, x, z, ylo, yhi) for x in range(rect[0], rect[2] + 1)
                     for z in range(rect[1], rect[3] + 1)}
        self.ctx = _Ctx(data, view)
        try:
            import kilnsite
            self.closed = kilnsite.zones(self.ctx)
        except Exception:      # noqa: BLE001 — the closed places not read: no pit is placed blind (guard refuses)
            self.closed = None
        try:
            import zones
            self.zones = [z for z in zones.registry(data)["zones"].values() if z.get("status") != "retired"]
        except Exception:      # noqa: BLE001
            self.zones = []
        self.pits = [p for p in pits(data, refresh=False) if p.get("id") != skip_pit]

    def guard(self, x1, z1, x2, z2, floor, top):
        """Words when the rectangle is on a closed place (a building, a plot, a road, a zone, another pit), else None."""
        if self.closed is None:
            return UNCHECKED
        try:
            import kilnsite
            why = kilnsite.box_blocked(self.ctx, [x1, z1, x2, z2], self.closed)
        except Exception:      # noqa: BLE001
            return UNCHECKED
        if why:
            return why
        b = [x1 - 1, floor - 1, z1 - 1, x2 + 1, top + RING, z2 + 1]
        for z in self.zones:
            for zb in z.get("boxes") or []:
                if all(b[i] <= zb[i + 3] and zb[i] <= b[i + 3] for i in range(3)):
                    return "зона «%s»" % z.get("name")
        for p in self.pits:
            pb = p.get("box") or []
            if len(pb) == 6 and not (x2 + RING < pb[0] or pb[3] < x1 - RING or z2 + RING < pb[2] or pb[5] < z1 - RING):
                return "другая угольная яма (%s)" % p.get("name")
        return None

    def check(self, x1, z1, w, l, d, most=1):
        """Why the rectangle w×l (x by z) with its corner at x1, z1 does not take a pit d deep: [(words, cell)] — at most
        `most` different reasons; [] — it fits. The pit's top is the ground's top there."""
        x2, z2 = x1 + w - 1, z1 + l - 1
        out, whys = [], set()

        def bad(why, c):
            if why not in whys:
                whys.add(why)
                out.append((why, c))
            return len(out) >= most

        g = self.tops.get((x1, z1))
        if g is None:
            bad("земли не видно", (x1, None, z1))
            return out
        floor = g - d + 1
        why = self.guard(x1, z1, x2, z2, floor, g)
        if why:
            bad(why, ((x1 + x2) // 2, g, (z1 + z2) // 2))
            return out
        grid = self.grid
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                t = self.tops.get((x, z))
                if t != g and bad("земля не ровная (%s)" % ("выше" if t is not None and t > g else "ниже или не видно"),
                                  (x, t, z)):
                    return out
        for y in range(g, floor - 1, -1):
            for x in range(x1, x2 + 1):
                for z in range(z1, z2 + 1):
                    c = grid.get((x, y, z))
                    why = None
                    if c is None:
                        why = "не видно"
                    elif c == ".":
                        why = "пустота под землёй (пещера)"
                    elif c == "~":
                        why = "вода"
                    elif not ll.NATURAL.match(c):
                        why = _burn_word(c) if BURNS.match(c) else "постройка или чужой блок (%s)" % c
                    elif ll.ROCKY.match(c) and not self.pick:
                        why = "камень — без кирки не взять"
                    if why and bad(why, (x, y, z)):
                        return out
        # the walls round each layer and the floor under it: firm, not burning, not falling (the corners touch no cell)
        for y in range(floor, g + 1):
            ring = [(x, z1 - 1) for x in range(x1, x2 + 1)] + [(x, z2 + 1) for x in range(x1, x2 + 1)] + \
                   [(x1 - 1, z) for z in range(z1, z2 + 1)] + [(x2 + 1, z) for z in range(z1, z2 + 1)]
            for x, z in ring:
                c = grid.get((x, y, z))
                if (c is None or not FIRM.match(c)) and bad(_wall_word(c, "в стене"), (x, y, z)):
                    return out
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                c = grid.get((x, floor - 1, z))
                if (c is None or not FIRM.match(c)) and bad(_wall_word(c, "под дном"), (x, floor - 1, z)):
                    return out
        for y in range(g, g + RING + 1):
            for x in range(x1 - RING, x2 + RING + 1):
                for z in range(z1 - RING, z2 + RING + 1):
                    c = grid.get((x, y, z))
                    if c and BURNS.match(c) and bad("рядом горит: %s" % _burn_word(c), (x, y, z)):
                        return out
        return out

    def heap(self, box, g):
        """The spoil heap's middle [x, z] by the pit: past one of its sides, HEAP_R+2 out (the mound would else pour into
        the hole: levelland.heap_cells fills the lowest columns first), on land seen clear; None — levelwork picks."""
        x1, _y1, z1, x2, _y2, z2 = box
        cx, cz = (x1 + x2) // 2, (z1 + z2) // 2
        r = ll.HEAP_R
        far = r + 2
        sides = [[x2 + far, cz], [x1 - far, cz], [cx, z2 + far], [cx, z1 - far]]
        c0 = self.ctx.center()
        if c0:
            sides.sort(key=lambda c: -math.dist(c, c0))      # (as levelwork: the side away from the village's middle)
        for c in sides:
            rect = [c[0] - r, c[1] - r, c[0] + r, c[1] + r]
            try:
                import kilnsite
                if kilnsite.box_blocked(self.ctx, rect, self.closed):
                    continue
            except Exception:      # noqa: BLE001
                pass
            if any(rect[0] <= zb[3] and zb[0] <= rect[2] and rect[1] <= zb[5] and zb[2] <= rect[3]
                   for z in self.zones for zb in z.get("boxes") or [] if len(zb) == 6):
                continue
            seen = [(x, z) for x in range(rect[0], rect[2] + 1) for z in range(rect[1], rect[3] + 1) if (x, z) in self.tops]
            ok = bool(seen)
            for x, z in seen:
                t = self.tops[(x, z)]
                code = self.grid.get((x, t, z)) if t is not None else None
                if t is None or abs(t - g) > 3 or not code or not ll.NATURAL.match(code) or any(
                        BURNS.match(self.grid.get((x, yy, z)) or "") for yy in range(t + 1, t + 3)):
                    ok = False
                    break
            if ok:
                return c
        return None


def _pick(bag):
    return any("pickaxe" in str(c or "") for c, _n in bag or [])


def find_place(land, size, centre, both):
    """(x1, z1, w, l, problems at the asked spot) of the nearest rectangle that takes the pit; x1 None — none."""
    w, l, d = size
    orients = [(w, l)] + ([(l, w)] if both and l != w else [])
    cx, cz = centre
    first = land.check(cx - (w - 1) // 2, cz - (l - 1) // 2, w, l, d, most=3)
    if not first:
        return cx - (w - 1) // 2, cz - (l - 1) // 2, w, l, []
    cands = []
    sx1, sz1, sx2, sz2 = land.rect
    for k, (a, b) in enumerate(orients):
        for x1 in range(sx1 + RING, sx2 - RING - a + 2):
            for z1 in range(sz1 + RING, sz2 - RING - b + 2):
                mx, mz = x1 + (a - 1) / 2, z1 + (b - 1) / 2
                cands.append((round(math.hypot(mx - cx, mz - cz), 3), k, x1, z1, a, b))
    cands.sort()
    for _dist, _k, x1, z1, a, b in cands:
        if not land.check(x1, z1, a, b, d, most=1):
            return x1, z1, a, b, first
    return None, None, w, l, first


# ---- the registry ----

def _path(data):
    return os.path.join(data, "claudebots", "charpits.json")


def _lock(data):
    import workplaces
    return workplaces._lock(data, "_charpits")


def _load(data):
    reg = ctl.read_json(_path(data))
    if not isinstance(reg, dict):
        reg = {}
    if not isinstance(reg.get("pits"), list):
        reg["pits"] = []
    return reg


def _save(data, reg):
    import workplans
    workplans.atomic(_path(data), reg)


def _job(data, n):
    if n is None:
        return None
    try:
        import levelwork
        return levelwork.read(data, n)
    except Exception:      # noqa: BLE001
        return None


def _zone_status(data, zid):
    try:
        import zones
        return zones.get(data, zid).get("status")
    except Exception:      # noqa: BLE001
        return None


def _start_part(data, row, k, bot):
    """The k-th part of the pit's dig: its zone defined and its work begun for `bot` (levelwork.start, as `выровнять
    зона ID`). Words of levelwork; raises Fail when it does not begin."""
    import levelwork
    import zones
    part = row["stages"][k]
    n_all = len(row["stages"])
    zid = row["id"] if k == 0 else "%s-%d" % (row["id"], k + 1)
    name = row["name"] + ("" if n_all == 1 else " — часть %d из %d" % (k + 1, n_all))
    try:
        zones.define(data, zid, name, "dig", part["boxes"], place=row.get("village"),
                     source={"charpit": row["id"], "by": int(bot)})
    except ValueError as ex:
        raise _fail("зону раскопки не поставить: %s" % ex)
    out = levelwork.start(data, bot, {"zone": zid}, by="agent", heap=row.get("heap"))
    if out.startswith("нельзя: "):
        try:
            zones.status(data, zid, "retired")
        except Exception:      # noqa: BLE001
            pass
        raise _fail(out[8:])
    m = re.search(r"№(\d+)", out)
    n = int(m.group(1)) if m else None
    if n is not None:
        # A zone's work takes its bottom for its level (levelwork.resolve), and its heap is read round that level
        # (heap_place: ytop-6..ytop+10): a pit's spoil goes on the ground round it — its level is the ground's.
        top = row["box"][4]
        levelwork.update(data, n, lambda j: j.update(y=top + 1))
    part.update(zone=zid, job=n)
    row["stage"] = k
    row["zone"] = row.get("zone") or zid
    return out


def _part_left(data, part):
    """Blocks still to take out of a part: its work's count, or all its cells before its work has looked."""
    j = _job(data, part.get("job"))
    if not j or j.get("batches") is None:
        return int(part.get("cells") or 0)
    import levelwork
    dug, allc, _missed = levelwork.counts(j)
    return max(0, allc - dug)


def refresh_row(data, row, bot=None):
    """The row's state from its works: the part being dug done — the next one begun (bot: who begins it; None — only
    looked at); the last done with its zone empty — "dug". True when the row changed."""
    if row.get("state") != "digging":
        return False
    k = int(row.get("stage") or 0)
    parts = row.get("stages") or []
    if k >= len(parts):
        return False
    j = _job(data, parts[k].get("job"))
    if not j or j.get("state") != "done":
        return False
    zs = _zone_status(data, parts[k].get("zone"))
    # levelwork.finish marks the zone depleted when its last look finds nothing natural left, paused when blocks stay
    if not (zs == "depleted" or (zs != "paused" and not (j.get("missed") or {}))):
        return False
    if k + 1 < len(parts):
        if bot is None:
            return False
        _start_part(data, row, k + 1, bot)
        return True
    row["state"] = "dug"
    row["dugAt"] = time.time()
    return True


def pits(data, refresh=True, bot=None):
    """The registry's pits ([row]); refresh: their state looked at again from their works (bot — who begins a next
    part, see refresh())."""
    if not refresh:
        return _load(data)["pits"]
    with _lock(data):
        reg = _load(data)
        changed = False
        for row in reg["pits"]:
            try:
                changed = refresh_row(data, row, bot) or changed
            except Exception as ex:      # noqa: BLE001 — a part that does not begin: said in the list
                row["note"] = str(ex)[:200]
                changed = True
        if changed:
            _save(data, reg)
        return reg["pits"]


def rects(data):
    """[[x1, z1, x2, z2]] of the registry's pits: the holes the village's fillers leave (routine.charpit_rects). Every
    pit — dug, laid, burnt — waits for its next burn."""
    out = []
    for row in pits(data, refresh=False):
        b = row.get("box") or []
        if len(b) == 6:
            r = [b[0], b[2], b[3], b[5]]
            if r not in out:
                out.append(r)
    return out


# ---- words ----

def middle(row):
    b = row["box"]
    return [(b[0] + b[3]) // 2, b[4], (b[2] + b[5]) // 2]


def next_line(data, row):
    """One line: what to do next with the pit, with its command and an at= cell inside it."""
    at = "at=%d,%d,%d" % tuple(middle(row))
    rest = ("яма заложить %s (кладёт поленья из сумки, по 32 на клетку; не хватает — хочу дрова N, и снова), потом яма "
            "разжечь %s (нужна земля на засыпку), после прогорания — яма выкопать %s" % (at, at, at))
    if row.get("state") == "dug":
        return "Дальше: " + rest
    k = int(row.get("stage") or 0)
    parts = row.get("stages") or []
    part = parts[k] if k < len(parts) else {}
    j = _job(data, part.get("job"))
    if j and j.get("state") == "done" and k + 1 < len(parts):
        return "Дальше: яма новая дальше — начать следующую часть раскопки (%d из %d)" % (k + 2, len(parts))
    if j and j.get("state") in ("stopped", "failed", "done"):
        return "Дальше: выровнять зона %s — докопать; когда вырыта — %s" % (part.get("zone"), rest)
    if j and j.get("state") == "paused":
        return "Дальше: выровнять дальше %d — вернуться к раскопке; когда вырыта — %s" % (j["n"], rest)
    n = " %d" % j["n"] if j else ""
    return "Дальше: выровнять%s — ход раскопки; когда вырыта — %s" % (n, rest)


def state_words(data, row):
    if row.get("state") == "dug":
        return "вырыта — закладывать"
    k = int(row.get("stage") or 0)
    parts = row.get("stages") or []
    left = sum(_part_left(data, p) for p in parts[k:])
    part = parts[k] if k < len(parts) else {}
    j = _job(data, part.get("job"))
    s = "роется: осталось %s" % _n(left, "блок", "блока", "блоков")
    if len(parts) > 1:
        s += " (часть %d из %d)" % (k + 1, len(parts))
    if j:
        import levelwork
        st = j.get("state")
        if st == "done" and k + 1 < len(parts):
            s = "часть %d из %d вырыта, следующая не начата" % (k + 1, len(parts))
        elif st == "done":
            why = sorted({w.split(":")[0] for w in (j.get("missed") or {}).values()})
            s = "раскопка кончилась, но блоки остались (%s)" % (", ".join(why)[:120] or "?")
        elif st in ("stopped", "failed", "paused"):
            s += " — раскопка №%d %s" % (j["n"], levelwork.STATE_RU.get(st, st))
    if row.get("note"):
        s += "; " + row["note"]
    return s


def row_line(data, row):
    b = row["box"]
    return "%s «%s»: %d..%d × %d..%d, верх %d, дно %d — %s. %s" % (
        row["id"], row["name"], b[0], b[3], b[2], b[5], b[4], b[1], state_words(data, row), next_line(data, row))


def listing(data, bot):
    rows = pits(data, refresh=True, bot=bot)
    vid = None
    try:
        import levelwork
        vid, _v = levelwork.place_of(data, bot)
    except Exception:      # noqa: BLE001
        pass
    mine = [r for r in rows if r.get("village") == vid] or rows
    if not mine:
        return "Угольных ям нужного размера ещё нет. Новая: " + USAGE
    return "Угольные ямы нужного размера:\n" + "\n".join(row_line(data, r) for r in mine[-8:])


# ---- the skill ----

def new(words, kv):
    """`яма новая …` (macros._pit): the place, the zone and its work, the words. Prints; returns None."""
    import macros
    data = ctl.data_path()
    bot = int(macros.me()["id"])
    low = [str(w).lower() for w in words]
    if any(w in LIST_WORDS for w in low) and not kv.get("размер") and not kv.get("size"):
        print(listing(data, bot))
        return None
    look = any(w in LOOK_WORDS for w in low)
    rest = [w for w, lw in zip(words, low) if lw not in LOOK_WORDS]
    size = parse_size(rest, kv)
    if size is None:
        raise _fail("какого размера? " + USAGE)
    w, l, d = size
    st = {k: stairs(a, b, d) for k, (a, b) in enumerate([(w, l), (l, w)])}
    if st[0] is None and (st[1] is None or l == w):
        raise _fail("для такой глубины яма слишком узкая: ступени из земли на %d слоёв не встают вдоль стены — шире "
                    "или мельче" % d)
    at = _at(kv)
    here = macros.bot_pos()
    if at is None and not here:
        raise _fail("не знаю, где я — дай at=x,z середины будущей ямы")
    if at is not None:
        cx, hint, cz = at
    else:
        cx, cz = int(math.floor(here[0])), int(math.floor(here[-1]))
        hint = None
    if hint is None and here and len(here) >= 3:
        hint = int(math.floor(here[1])) - 1
    g0 = _ground(cx, cz, hint)
    r = max(w, l) // 2 + 1 + RING + SEARCH
    rect = [cx - r, cz - r, cx + r, cz + r]
    ylo, yhi = max(1, g0 - d - 3), g0 + 4
    grid = _scan_rect(rect, ylo, yhi)
    try:
        view = macros.board()
    except Exception:      # noqa: BLE001
        view = {}
    try:
        bag = macros.bag_items()
    except Exception:      # noqa: BLE001
        bag = []
    land = Land(data, grid, rect, ylo, yhi, _pick(bag), view)
    # both ways round only when no spot was asked; a way round too narrow for the stair is not tried
    both = at is None and st[1] is not None
    if st[0] is None:
        w, l = l, w
        st = {0: st[1], 1: st[0]}
        both = False
    x1, z1, a, b, first = find_place(land, [w, l, d], (cx, cz), both)
    if x1 is None:
        why = "; ".join("%s у %s" % (t, _p(c)) for t, c in first[:3])
        raise _fail("яма %d×%d×%d у %d %d не встаёт: %s — и рядом (до %d шагов) места под неё нет. Назови другое место "
                    "(at=x,z) или размер поменьше" % (size[0], size[1], d, cx, cz, why, SEARCH))
    g = land.tops[(x1, z1)]
    floor = g - d + 1
    x2, z2 = x1 + a - 1, z1 + b - 1
    box = [x1, floor, z1, x2, g, z2]
    rel = st[0] if (a, b) == (w, l) else st[1]
    steps = [[c[0] + x1, c[1] + floor, c[2] + z1] for c in rel or []]
    parts = stages(box, steps)
    if any(not any(bb[1] <= y <= bb[4] for p in parts for bb in p) for y in range(floor, g + 1)):
        raise _fail("для такой глубины яма слишком узкая: ступени займут целый слой — шире или мельче")
    dig_n = sum(_vol(bb) for p in parts for bb in p)
    cells = lay_cells(size, steps)
    soil = a * b + 5                        # the cover over the top and the lid's sides
    moved = ""
    if first:
        moved = "на месте не встаёт (%s у %s) — " % (first[0][0], _p(first[0][1]))
    turned = " (повернул: %d по x, %d по z)" % (a, b) if (a, b) != (size[0], size[1]) else ""
    where = "%d..%d × %d..%d, верх на %d, дно на %d%s" % (x1, x2, z1, z2, g, floor, turned)
    cost = ("поленьев firewood — %d (по 32 на клетку, %s%s), угля выйдет около %d; земли на засыпку — около %s" % (
        cells * PILE, _n(cells, "клетка", "клетки", "клеток"), ", одна — под огонь в верхнем слое" if d >= MAX else "",
        cells * COAL, _n(soil, "блока", "блоков", "блоков")))
    stair = ("; в углу оставляю лестницу из земли (%s): по ней спускаться и выходить"
             % _n(len(steps), "блок", "блока", "блоков")) if steps else ""
    heap = land.heap(box, g)
    if look:
        print("%sяма %d×%d×%d встанет: %s. Вынуть %s%s%s. Заложить: %s. Копать: яма новая %dx%dx%d at=%d,%d" % (
            moved, size[0], size[1], d, where, _n(dig_n, "блок", "блока", "блоков"),
            "" if len(parts) == 1 else " (в %d приёма, частями сверху вниз)" % len(parts), stair, cost,
            a, b, d, (x1 + x2) // 2, (z1 + z2) // 2))         # (as it stands: at= tries no other way round)
        return None
    vid = None
    try:
        import levelwork
        vid, _v = levelwork.place_of(data, bot)
    except Exception:      # noqa: BLE001
        pass
    name = "Угольная яма %d×%d×%d" % tuple(size)
    with _lock(data):
        reg = _load(data)
        num = max([int(m.group(1)) for p in reg["pits"] for m in [re.match(r"charpit-(\d+)$", str(p.get("id")))] if m]
                  + [0]) + 1
        row = {"id": "charpit-%d" % num, "village": vid, "box": box, "size": list(size), "zone": None, "steps": steps,
               "by": bot, "name": name, "t": round(time.time()), "state": "digging", "stage": 0,
               "stages": [{"boxes": p, "cells": sum(_vol(bb) for bb in p), "zone": None, "job": None} for p in parts],
               "heap": heap}
        _start_part(data, row, 0, bot)
        reg["pits"].append(row)
        _save(data, reg)
    n = row["stages"][0]["job"]
    print("%sугольная яма %d×%d×%d: %s. Раскопка №%s (зона %s): вынуть %s — тело копает само, слоями сверху%s; это работа "
          "деревни, помочь может любой: выровнять помочь %s.%s %s — земля под рукой пригодится на засыпку. Заложить: %s. %s"
          % (moved, size[0], size[1], d, where, n, row["zone"], _n(dig_n, "блок", "блока", "блоков"), stair, n,
             "" if len(parts) == 1 else " Копается в %d приёма: сначала верх, когда он вынут — яма новая дальше." % len(parts),
             "Землю ссыпаю отвалом у %d %d, рядом с ямой" % tuple(heap) if heap else "Землю ссыпаю в склад деревни или отвалом рядом",
             cost, next_line(data, row)))
    return None
