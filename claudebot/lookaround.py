"""Осмотр постройки для жителей — инструмент поиска, а не подсказка (13.10: «передавать Аве место мельницы и
подвала не нужно, нужно дать агентам инструменты для поиска, чтобы они могли сами находить такие вещи»).

`building <слово|x,z|место> [r=6]` (macros.py): точку даёт `find` по слову («мельница» → ветряк, «жернова», «горн»…,
ctl.find_word), место с доски или x,z; мод сканирует блоки вокруг (scan box=…, до 4096 блоков), а код описывает одной
строкой: подземные комнаты (подвал) — размер, высота, входы (люк, лестница, ступени, дверь, открыто сверху) и что в них
стоит; что на уровне земли и выше (жернова, вал, ветряк, горн, двери); хранилища и что в них лежит (перепись складов).
Нейросеть здесь не нужна: агент только решает, что искать и куда потом идти.
"""
import math
import re
from collections import deque

SCAN_MAX = 4096
PLANTS = re.compile(r"tallgrass|flower|fern|leaves|sapling|snowlayer|mushroom|tallplant|reed|crop|bush|vine|moss|"
                    r"looseflints|loosestones|looseores|loosesticks|hay-|torch|lantern|carpet|rug")
# What a resident looks for in a building, by the block code (the part after the domain).
FITTINGS = (("люк", re.compile(r"^trapdoor")), ("лестница", re.compile(r"^ladder")), ("ступени", re.compile(r"stairs")),
            ("дверь", re.compile(r"^door|door-")), ("калитка", re.compile(r"gate")),
            ("жернова", re.compile(r"^quern")), ("ветряк", re.compile(r"^windmillrotor")), ("вал", re.compile(r"^woodenaxle")),
            ("шестерни", re.compile(r"^angledgears|^largegear|^brake|^clutch|^transmission")),
            ("горн", re.compile(r"^forge")), ("наковальня", re.compile(r"^anvil")), ("печь", re.compile(r"^(?:clay)?oven|^bloomery|^pitkiln")),
            ("костёр", re.compile(r"^firepit")), ("кровать", re.compile(r"^bed-")), ("стойка", re.compile(r"^toolrack")),
            ("сундук", re.compile(r"^chest|^trunk|^labeledchest")), ("ящик", re.compile(r"^crate")),
            ("кувшин", re.compile(r"^storagevessel")), ("корзина", re.compile(r"basket")), ("бочка", re.compile(r"^barrel")),
            ("корыто", re.compile(r"^trough")), ("телепорт", re.compile(r"^statictranslocator")))
STORES = {"сундук", "ящик", "кувшин", "корзина", "бочка"}
PASSABLE = {"люк", "лестница", "ступени", "дверь", "калитка"}
# Carved blocks (the chisel's): walls and trim of a building, but next to a room under the ground — steps cut down into it
# (13.10 the way into the cellar by the mill: carved steps from the surface down to an oak door). The game's path search
# does not walk them: a route (`маршрут`) does.
CARVED = re.compile(r"^chiseledblock|^microblock")


def path_of(code):
    return str(code or "").split(":")[-1]


def kind_of(code):
    p = path_of(code)
    for name, rx in FITTINGS:
        if rx.search(p):
            if name == "дверь" and p.startswith("trapdoor"):
                continue
            return name
    return None


def parse_scan(text):
    """The mod's scan (Digging.cs ScanOrder) → ({(x, y, z): code, or "." air, "~" water}, (x1, x2, z1, z2), (ymin, ymax))."""
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", text or "")
    if not m:
        raise ValueError("not a scan: " + (text or "")[:120])
    x1, x2, z1, z2 = (int(v) for v in m.groups())
    legend = {}
    lm = re.search(r"legend: (.*)$", text, re.S)
    if lm:
        for letter, code in re.findall(r"(?:^|, |; )(\S) ((?:[\w\-]+:)?[\w\-]+)", lm.group(1)):
            if letter not in ".~@P":
                legend[letter] = path_of(code)
    grid, ys = {}, []
    y, z = None, None
    for line in text.splitlines():
        ym = re.match(r"^y=(-?\d+)$", line.strip())
        if ym:
            y, z = int(ym.group(1)), z1
            ys.append(y)
            continue
        if y is None or not line.startswith("  ") or line.startswith("legend"):
            continue
        row = line[2:]
        for i, ch in enumerate(row[:x2 - x1 + 1]):
            x = x1 + i
            grid[(x, y, z)] = "." if ch in ".@P" else "~" if ch == "~" else legend.get(ch, "?")
        z += 1
    if not ys:
        raise ValueError("a scan without layers")
    return grid, (x1, x2, z1, z2), (min(ys), max(ys))


def solid(code):
    return code not in (".", "~", None) and not PLANTS.search(code)


def ground_level(grid, box, yr):
    """The ground outside: the median of the top solid block of the box's edge columns (plants not counted)."""
    x1, x2, z1, z2 = box
    tops = []
    for x in range(x1, x2 + 1):
        for z in range(z1, z2 + 1):
            if x not in (x1, x2) and z not in (z1, z2):
                continue
            top = next((y for y in range(yr[1], yr[0] - 1, -1) if solid(grid.get((x, y, z)))), None)
            if top is not None and top < yr[1]:
                tops.append(top)
    if not tops:
        return None
    tops.sort()
    return tops[len(tops) // 2]


def _span(vals):
    lo, hi = min(vals), max(vals)
    return "%d" % lo if lo == hi else "%d–%d" % (lo, hi)


def _fittings(grid):
    """Every fitting: [(kind, (x, y, z), code)]."""
    out = []
    for p, code in grid.items():
        k = kind_of(code) if code not in (".", "~", "?") else None
        if k:
            out.append((k, p, code))
    return out


def _group(items):
    """Fittings of a kind standing in one column (a ladder, a shaft of axles) as one: [(kind, xs, ys, zs, [pos])]."""
    cols = {}
    for k, p, _ in items:
        cols.setdefault((k, p[0], p[2]), []).append(p)
    out = []
    for (k, x, z), ps in cols.items():
        ps.sort(key=lambda p: p[1])
        run = [ps[0]]
        for p in ps[1:]:
            if p[1] == run[-1][1] + 1:
                run.append(p)
            else:
                out.append((k, run))
                run = [p]
        out.append((k, run))
    return out


def _where(run):
    xs, ys, zs = [p[0] for p in run], [p[1] for p in run], [p[2] for p in run]
    return "%s %s %s" % (_span(xs), _span(ys), _span(zs))


def rooms(grid, box, yr, ground):
    """Air under the ground (with the ladders, trapdoors, stairs and doors in it) in connected pieces of 4 and more:
    [{cells, x, y, z (spans), open (a cell open to the air above ground), edge (it goes on past the scan)}]."""
    x1, x2, z1, z2 = box
    inside = {p for p, c in grid.items() if p[1] < ground and (c == "." or kind_of(c) in PASSABLE)}
    seen, out = set(), []
    for start in inside:
        if start in seen:
            continue
        comp, q = [], deque([start])
        seen.add(start)
        while q:
            p = q.popleft()
            comp.append(p)
            x, y, z = p
            for n in ((x + 1, y, z), (x - 1, y, z), (x, y + 1, z), (x, y - 1, z), (x, y, z + 1), (x, y, z - 1)):
                if n in inside and n not in seen:
                    seen.add(n)
                    q.append(n)
        if len(comp) < 4:
            continue
        opened = [p for p in comp if p[1] == ground - 1 and grid.get((p[0], ground, p[2])) == "."
                  and grid.get((p[0], ground + 1, p[2])) == "."]
        edge = any(p[0] in (x1, x2) or p[2] in (z1, z2) for p in comp)
        out.append({"cells": comp, "open": opened, "edge": edge})
    out.sort(key=lambda r: -len(r["cells"]))
    return out


def describe(scan_text, here=None, holdings=None, limit_rooms=3):
    """One line about the building in the scan; holdings — census rows (stocks.holdings) for what the stores hold."""
    grid, box, yr = parse_scan(scan_text)
    ground = ground_level(grid, box, yr)
    if ground is None:
        return "не понял, где земля: в скане нет твёрдых блоков по краям (y %d–%d)" % yr
    held = {}
    for h in holdings or []:
        if h.get("kind") == "store" and isinstance(h.get("pos"), list):
            held.setdefault(tuple(int(v) for v in h["pos"][:3]), {})[path_of(h.get("code"))] = int(h.get("n") or 0)

    def contents(p):
        items = held.get(tuple(p))
        if items is None:
            return ""
        if not items:
            return " — пусто"
        top = sorted(items.items(), key=lambda kv: -kv[1])[:3]
        return " — " + ", ".join("%s %d" % kv for kv in top) + (" …" if len(items) > 3 else "")

    fit = _fittings(grid)
    head = "Постройка в скане x %d–%d, z %d–%d, y %d–%d; земля снаружи на y %d." % (box[0], box[1], box[2], box[3], yr[0], yr[1], ground)
    parts = [head]
    under = rooms(grid, box, yr, ground)
    if not under:
        parts.append("Под землёй комнат нет (в этом скане).")
    sides = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    for r in under:
        cells = set(r["cells"])
        r["near"] = [(k, p, c) for k, p, c in fit if p in cells or any((p[0] + dx, p[1] + dy, p[2] + dz) in cells
                                                                       for dx, dy, dz in sides)]
        r["carved"] = sorted({p for p, c in grid.items() if CARVED.search(c) and any(
            (p[0] + dx, p[1] + dy, p[2] + dz) in cells for dx, dy, dz in sides)}, key=lambda p: -p[1])
        r["ways"] = bool(r["open"] or r["carved"] or any(k in PASSABLE for k, _, _ in r["near"]))
    under.sort(key=lambda r: (not r["ways"], -len(r["cells"])))       # the rooms one gets into first
    closed = [r for r in under if not r["ways"] and not r["edge"]]
    under = [r for r in under if r["ways"] or r["edge"]]
    if not under and closed:
        parts.append("Под землёй комнат со входом нет (в этом скане).")
    for r in under[:limit_rooms]:
        cells = set(r["cells"])
        xs, ys, zs = [p[0] for p in cells], [p[1] for p in cells], [p[2] for p in cells]
        near = r["near"]
        ways = [(k, run) for k, run in _group([f for f in near if f[0] in PASSABLE])]
        # a way down from above: the passable fitting in its column reaching the ground's level
        entr = ["%s %s" % (k, _where(run)) for k, run in sorted(ways, key=lambda kr: -max(p[1] for p in kr[1]))]
        if r["carved"]:
            top, low = r["carved"][0], r["carved"][-1]
            entr.append("резные ступени (резной камень, %d шт.) от %d %d %d вниз до %d %d %d — поиск пути их не проходит, "
                        "спускаться маршрутом" % (len(r["carved"]), top[0], top[1], top[2], low[0], low[1], low[2]))
        if r["open"]:
            p = max(r["open"], key=lambda p: p[1])
            entr.append("открыто сверху у %d %d %d" % p)
        stores = [(k, p) for k, p, c in near if k in STORES]
        other = sorted({k for k, p, c in near if k not in STORES and k not in PASSABLE})
        txt = "Под землёй: комната %d×%d, высота %d (x %s, z %s, y %s), %d клеток воздуха%s" % (
            max(xs) - min(xs) + 1, max(zs) - min(zs) + 1, max(ys) - min(ys) + 1, _span(xs), _span(zs), _span(ys), len(cells),
            ", уходит за край скана" if r["edge"] else "")
        txt += "; входы: " + ("; ".join(entr[:4]) if entr else
                              "не видно — уходит за край скана, осмотри шире (r=8) или сдвинь точку" if r["edge"] else
                              "нет — закрытая полость (пещера или засыпанное)")
        if stores:
            txt += "; в ней: " + "; ".join("%s %d %d %d%s" % (k, p[0], p[1], p[2], contents(p)) for k, p in stores[:6])
            if len(stores) > 6:
                txt += "; ещё %d хранилищ" % (len(stores) - 6)
        if other:
            txt += "; ещё в ней: " + ", ".join(other)
        parts.append(txt + ".")
    if len(under) > limit_rooms:
        parts.append("Ещё подземных ходов: %d (поменьше)." % (len(under) - limit_rooms))
    if closed:
        def box_of(r):
            xs, ys, zs = [p[0] for p in r["cells"]], [p[1] for p in r["cells"]], [p[2] for p in r["cells"]]
            return "%d×%d, высота %d (x %s, z %s, y %s)" % (max(xs) - min(xs) + 1, max(zs) - min(zs) + 1, max(ys) - min(ys) + 1,
                                                           _span(xs), _span(zs), _span(ys))
        parts.append("Закрытые полости без входа (пещера или засыпанное): %s." % "; ".join(box_of(r) for r in closed[:2]))
    up = [f for f in fit if f[1][1] >= ground]
    groups = {}
    for k, run in _group(up):
        groups.setdefault(k, []).append(run)
    order = [name for name, _ in FITTINGS]
    bits = []
    for k in sorted(groups, key=order.index):
        runs = sorted(groups[k], key=lambda run: (math.dist(run[0], here) if here else 0))
        if k in STORES:
            shown = "; ".join("%s%s" % (_where(run), "".join(contents(p) for p in run[:1])) for run in runs[:4])
        else:
            shown = "; ".join(_where(run) for run in runs[:3])
        more = " (ещё %d)" % (len(runs) - (4 if k in STORES else 3)) if len(runs) > (4 if k in STORES else 3) else ""
        bits.append("%s: %s%s" % (k, shown, more))
    parts.append("На земле и выше: " + (" | ".join(bits) if bits else "ничего из построек (двери, жернова, хранилища…) не видно") + ".")
    return " ".join(parts)


def box_round(x, z, y, r=6, height=24, below=13):
    """The scan box round (x, z): r blocks each way, `height` layers from y - below; no more than SCAN_MAX blocks."""
    r = max(2, min(int(r), 10))
    side = 2 * r + 1
    height = max(6, min(height, SCAN_MAX // (side * side)))
    below = min(below, height - 4)
    y0 = int(y) - below
    return [int(x) - r, y0, int(z) - r, int(x) + r, y0 + height - 1, int(z) + r]
