"""A garden begun by one's own hands (25.10, Главный_Инженер; «Железный Брод»: Забава with a flint hoe — `till` asked
«which cells?», and the garden was only the steward's fence the routine orders from the carpenter): `till` with no
area chooses the place as a player does — looks the land round the village over (the mod's `site`: level open ground,
nobody's claim; then a `scan` of each plot and its ring: what the ground is, water, what stands by it) and takes level
soil, the richer the better, by water (a bed beside water in its own layer is 75 % moist, 1 − d/4 out to 3 blocks:
BlockEntitySoilNutrition; the plot slides up to 3 blocks to lie along the bank), near the
village's centre, not on a road (a path is no soil) nor against a store or a house; about 8 × 8 or as many beds as there
are seeds. Then it tills, sows what ripens in time (farmseason) and writes the plot on the board («огород»: `farm`
walks it, the routine's garden sows and picks it). In a winter's field — no: the season in words instead. A fence is
no condition: the carpenter's can come later.
"""
import math
import re

import farmseason

FERT = {"verylow": 0, "low": 1, "medium": 2, "compost": 3, "high": 4}
FERT_RU = {0: "бедная", 1: "низкая", 2: "средняя", 3: "компост", 4: "высокая"}
WET = 3             # water this near a bed (chebyshev) keeps it moist
FAR_WATER = 12      # beyond this a plot counts as dry ground (rain and the bucket only)
RING = 4            # the ring round the plot the scan looks at
NATURAL = re.compile(r"^(soil-|tallgrass|frostedtallgrass|flower|fern|tallfern|snowlayer|snowblock|water|lakeice|ice|rock-|"
                     r"gravel-|sand-|forestfloor|loose|leaves|log-|mushroom|rawclay|peat|crop-|farmland|bush|fruitingbush|"
                     r"berrybush|reeds|horsetail|wildvine|creeper|stalagmite|muddy|mud|clay|deadcrop|sapling)")
WATERY = re.compile(r"^(water|lakeice|saltwater)")


class NoSite(Exception):
    """No place for a garden now: the words why (the season, the land)."""


def parse_site(msg):
    """[{x, floor, z, w, d, work, dist, grass}] of the mod's `site` answer («8x8 at X,FLOOR,Z (north-west corner, floor
    level), level|N cells to dig…, grass|bare, D m away; …»)."""
    out = []
    for m in re.finditer(r"(\d+)x(\d+) at (-?\d+),(-?\d+),(-?\d+) \(north-west corner, floor level\), "
                         r"(level|(\d+) cells to \w+[^,]*), (grass|bare), ([\d.]+) m away", msg or ""):
        out.append({"w": int(m.group(1)), "d": int(m.group(2)), "x": int(m.group(3)), "floor": int(m.group(4)),
                    "z": int(m.group(5)), "work": int(m.group(7) or 0), "grass": m.group(8) == "grass",
                    "dist": float(m.group(9))})
    return out


def scan_box(plot):
    return [plot["x"] - RING, plot["floor"] - 2, plot["z"] - RING,
            plot["x"] + plot["w"] - 1 + RING, plot["floor"], plot["z"] + plot["d"] - 1 + RING]


def judge(plot, cells):
    """What the plot is, read off the scan of it and its ring ({(x, y, z): code}): {"ok", "why", "soil", "fert",
    "water", "built"}. Its ground is the top block of each column at or under the floor's layer."""
    x0, z0, w, d, floor = plot["x"], plot["z"], plot["w"], plot["d"], plot["floor"]
    soil, fert, other, beds = 0, 0, [], []
    for x in range(x0, x0 + w):
        for z in range(z0, z0 + d):
            top = None
            for y in (floor - 1, floor - 2):
                c = cells.get((x, y, z))
                if c and not re.match(r"^(tallgrass|frostedtallgrass|flower|fern|snowlayer)", c):
                    top = c
                    break
            if top and (top.startswith("soil-") or top.startswith("farmland-")):
                soil += 1
                beds.append((x, y, z))
                parts = top.split("-")
                fert += FERT.get(parts[2] if top.startswith("farmland-") and len(parts) > 2 else parts[1] if len(parts) > 1 else "", 1)
            else:
                other.append(top or "air")
    n = w * d
    # The beds' moisture as the game gives it (BlockEntitySoilNutrition.GetNearbyWaterDistance/updateMoistureLevel):
    # water in the bed's own layer within 3 blocks (chebyshev), 1 − d/4 — 75 % beside it, 50 % a block off, 25 % two
    # off; rain wets only what is under the sky, and below 10 % nothing grows (02.11, «голод как у игрока» п. 10).
    pools = [(x, y, z) for (x, y, z), c in cells.items() if WATERY.match(c) and not c.startswith("saltwater")]
    moist = 0.0
    for bx, by, bz in beds:
        near = min([max(abs(bx - x), abs(bz - z)) for x, y, z in pools if y == by] or [99])
        moist += max(0.0, 1 - near / 4.0) if near < 4 else 0.0
    water, built = None, []
    for (x, y, z), c in cells.items():
        dx = max(x0 - x, 0, x - (x0 + w - 1))
        dz = max(z0 - z, 0, z - (z0 + d - 1))
        if WATERY.match(c) and y >= floor - 2:
            dd = max(dx, dz)
            water = dd if water is None else min(water, dd)
        if y >= floor - 1 and max(dx, dz) <= 1 and not NATURAL.match(c):
            built.append(c)
    out = {"soil": soil, "n": n, "fert": fert / float(max(1, soil)), "water": water, "built": sorted(set(built))[:3],
           "moist": moist / float(max(1, n)), "wet": sum(1 for x, y, z in pools
                                                       if x0 <= x < x0 + w and z0 <= z < z0 + d and y >= floor - 2)}
    if soil < n * 0.85:
        out.update(ok=False, why="не почва: %s" % ", ".join(sorted(set(other))[:3]))
    elif out["fert"] < FERT["medium"] - 0.25:
        # (09.11 «Житница» №80: beds only on medium soil or better — low soil feeds the crop too little)
        out.update(ok=False, why="почва бедная (%s) — грядки только на средней и лучше" % FERT_RU.get(int(round(out["fert"])), "низкая"))
    elif built:
        out.update(ok=False, why="рядом постройка или вещь: %s" % ", ".join(out["built"]))
    else:
        out.update(ok=True, why=None)
    return out


def score(plot, j):
    """The lower the better: moist beds first (by water: the beds' mean moisture, MOIST_WEIGHT for all of them dry),
    then the richer soil, then the nearer to the centre."""
    water = j["water"] if j["water"] is not None else FAR_WATER + 4
    near = 0 if water <= WET else min(water, FAR_WATER + 4) * 0.25        # water a walk off still fills a bucket
    return (1 - j.get("moist", 0.0)) * MOIST_WEIGHT + near - j["fert"] * 2 + plot["dist"] * 0.15 + plot["work"] * 0.5


MOIST_WEIGHT = 12           # a plot of beds all beside water (75 %) is worth 9 over a dry one — more than the soil's
SLIDE = 3                   # a plot may slide this far toward water within the ring the scan saw (its beds then by it)


def slid(plot, cells):
    """The plot, or it slid up to SLIDE blocks so that its beds come by the water the scan saw in its ring (a player lays
    the garden along the bank, 02.11 п. 10): (plot, judgement) of the best that is still a garden."""
    best = (plot, judge(plot, cells))
    shifts = sorted(((dx, dz) for dx in range(-SLIDE, SLIDE + 1) for dz in range(-SLIDE, SLIDE + 1) if dx or dz),
                    key=lambda s: abs(s[0]) + abs(s[1]))          # the least slide that does it
    for dx, dz in shifts:
        p = dict(plot, x=plot["x"] + dx, z=plot["z"] + dz)
        j = judge(p, cells)
        if not j["ok"] or j["wet"] or j["moist"] <= best[1].get("moist", 0) + 0.02:
            continue
        if not best[1]["ok"] or score(p, j) < score(*best) - 0.1:
            best = (p, j)
    return best


MODULE = 3                  # the garden's module (09.11, «Житница» №72): 3 × 3, eight beds round one water cell —
                            # every bed beside water, 75 % moist (BlockEntitySoilNutrition: water in the bed's own layer
                            # within 4, moisture 1 − d/4)
MODULES_MAX = 3             # modules a side at most: 9 × 9, 72 beds


def size_for(seeds):
    """(w, d) of a garden for this many seeds in whole modules: eight beds a module, at least one, at most 3 × 3 of them."""
    n = max(1, min(MODULES_MAX * MODULES_MAX, int(math.ceil(int(seeds or 0) / 8.0))))
    cols = max(1, min(MODULES_MAX, int(math.ceil(math.sqrt(n)))))
    rows = max(1, min(MODULES_MAX, int(math.ceil(n / float(cols)))))
    return MODULE * cols, MODULE * rows


def module_centres(plot):
    """[(x, z)] of the water cells: the middle of each 3 × 3 module of the plot (north-west corner x, z; w, d)."""
    return [(plot["x"] + MODULE * i + 1, plot["z"] + MODULE * j + 1)
            for j in range(plot["d"] // MODULE) for i in range(plot["w"] // MODULE)]


def bed_cells(plot):
    """[[x, z]] of the plot's beds: every cell but the modules' water cells."""
    wet = set(module_centres(plot))
    return [[x, z] for z in range(plot["z"], plot["z"] + plot["d"]) for x in range(plot["x"], plot["x"] + plot["w"])
            if (x, z) not in wet]


# ---- modules built into a shallow pond (09.11 «Житница» №76: «найти подходящее озеро и начать застраивать
# его землёй так, чтобы вода орошала грядки»): a wooden bucket needs planks, a saw, copper — out of an early village's
# reach; a pond one block deep is filled with soil cell by cell, the middle of each 3 × 3 left — the pond's own water
# beside every bed in the bed's layer, as the game wants it ----

POND_R = 64                 # known water this near the village's centre is looked at
POND_SCAN = 10              # the box round a known water cell that is scanned (±)
FIRM = re.compile(r"^(soil-|gravel-|sand-|clay|rock-|muddy|mud|peat|forestfloor)")
SOFT_ABOVE = re.compile(r"^(tallgrass|frostedtallgrass|flower|fern|tallfern|snowlayer|reeds|horsetail|wildvine)")


def _waters(view, center, ask=None):
    """Water near the village's centre: the board's finds, else a look round as a player looks (the mod's `find`; 09.11
    «Житница» №78: no water on the board at all with two ponds beside the centre — the pond way never began)."""
    finds = (view or {}).get("finds") or {}
    rows = [w.get("pos") for w in (finds.get("water") or []) if isinstance(w, dict)] if isinstance(finds, dict) else []
    rows = [p for p in rows if isinstance(p, list) and len(p) == 3 and math.dist([p[0], p[2]], [center[0], center[-1]]) <= POND_R]
    if not rows and ask is not None:
        try:
            st, msg = ask({"do": "find", "what": "water-still", "r": POND_R, "n": 48, "x": int(center[0]), "z": int(center[-1])})
        except Exception:      # noqa: BLE001
            st, msg = None, ""
        for line in (msg or "").splitlines() if st in ("ok", "done") else []:
            m = re.match(r"^\s*(-?\d+) (-?\d+) (-?\d+) (water\S*)", line)
            if m:
                rows.append([int(m.group(1)), int(m.group(2)), int(m.group(3))])
    out = sorted(rows, key=lambda p: math.dist([p[0], p[2]], [center[0], center[-1]]))
    # one per pond, about: a water cell a scan's width from the others already kept
    kept = []
    for p in out:
        if all(math.dist([p[0], p[2]], [q[0], q[2]]) > POND_SCAN for q in kept):
            kept.append(p)
    return kept


def pond_modules(cells, n, center, taken=()):
    """Of a scan of a pond ({(x, y, z): code}): (level, [(x0, z0)] module corners, fills [[x, y, z]], beds [[x, z]]) —
    up to n modules whose middle is shallow water (one deep: firm floor under, open above) and whose eight others are
    shallow water (filled) or bank soil at the water's level; nearest the village first, none overlapping. None if none."""
    tops = {}
    for (x, y, z), c in cells.items():
        if c.startswith("water") and not str(cells.get((x, y + 1, z), "")).startswith("water"):
            tops[y] = tops.get(y, 0) + 1
    if not tops:
        return None
    lvl = max(tops, key=tops.get)

    def open_above(x, z):
        c = cells.get((x, lvl + 1, z))
        return c is None or bool(SOFT_ABOVE.match(c))

    def shallow(x, z):
        return str(cells.get((x, lvl, z), "")).startswith("water") and bool(FIRM.match(str(cells.get((x, lvl - 1, z), "")))) \
            and open_above(x, z)

    def bank(x, z):
        return bool(re.match(r"^soil-(medium|compost|high)-", str(cells.get((x, lvl, z), "")))) and open_above(x, z)
    xs = sorted({k[0] for k in cells})
    zs = sorted({k[2] for k in cells})
    if not xs:
        return None
    cands = []
    for x0 in range(xs[0], xs[-1] - 1):
        for z0 in range(zs[0], zs[-1] - 1):
            if not shallow(x0 + 1, z0 + 1):
                continue
            ring = [(x0 + i, z0 + j) for j in range(3) for i in range(3) if (i, j) != (1, 1)]
            if all(shallow(x, z) or bank(x, z) for x, z in ring):
                fills = sum(1 for x, z in ring if shallow(x, z))
                cands.append((math.dist([x0 + 1, z0 + 1], [center[0], center[-1]]), fills, x0, z0))
    cands.sort()
    used, mods = set(), []
    for _d, _f, x0, z0 in cands:
        box = {(x0 + i, z0 + j) for j in range(3) for i in range(3)}
        if _overlap([x0, z0, x0 + 2, z0 + 2], taken):
            continue                        # (a plot claimed there — another's beds, its fence's cell round them)
        if box & used:
            continue
        used |= {(x + dx, z + dz) for x, z in box for dx in (-1, 0, 1) for dz in (-1, 0, 1)}     # a cell apart: the fence
        mods.append((x0, z0))
        if len(mods) >= n:
            break
    if not mods:
        return None
    fills, beds = [], []
    for x0, z0 in mods:
        for j in range(3):
            for i in range(3):
                if (i, j) == (1, 1):
                    continue
                x, z = x0 + i, z0 + j
                beds.append([x, z])
                if shallow(x, z):
                    fills.append([x, lvl, z])
    return lvl, mods, fills, beds


def pond_order(ask, center, view, bag, n):
    """(steps, area, words) of a garden built into the nearest shallow pond (pond_modules), or None: soil from the bag
    (dug first when short), laid into the water cells (`build replace=true`), the eight of each module tilled."""
    import cellar
    taken = _taken(view)
    for w in _waters(view, center, ask)[:4]:
        box = [w[0] - POND_SCAN, w[1] - 2, w[2] - POND_SCAN, w[0] + POND_SCAN, w[1] + 1, w[2] + POND_SCAN]
        st, msg = ask({"do": "scan", "box": box})
        cells = cellar.parse_scan(msg) if st in ("ok", "done") else None
        if not cells:
            continue
        got = pond_modules(cells, n, center, taken)
        if not got:
            continue
        lvl, mods, fills, beds = got
        steps, ready = fill_steps(fills, beds, bag, center)
        xs = [m[0] for m in mods]
        zs = [m[1] for m in mods]
        area = [min(xs), min(zs), max(xs) + 2, max(zs) + 2]
        words = "огород в пруду у %d,%d: %d %s 3×3, засыпать землёй %d клеток воды, середины — вода пруда" % (
            mods[0][0] + 1, mods[0][1] + 1, len(mods), "модуль" if len(mods) == 1 else "модулей", len(fills))
        if not ready:
            words += " — сначала накопать почвы (%d), потом ещё раз «till new=true» или занятие «огород»" % len(fills)
        return steps, area, words, [[x0 + 1, z0 + 1] for x0, z0 in mods], fills, ready
    return None


SOIL_RX = r"^soil-(medium|compost|high)-none$"     # a bed's soil: medium or better (№80) — low soil is not put in beds
BED_SOIL = "soil-medium-|soil-compost-|soil-high-"   # what is dug for it


def fill_steps(fills, beds, bag, centre=None):
    """(steps, ready): the pond's water cells filled with the bag's soil — any kind, a cell each (the mod's build wants
    the exact code, and a dig gives the ground's own: «Житница» №79, Забава dug soil-low and the build asked for
    soil-medium-none) — then the beds tilled; short of soil — only its dig (where the village digs soil, macros.s_digup,
    and what fell picked up), the build on the next `till` (ready False)."""
    pool = [c for c, k in sorted(bag or [], key=lambda ck: -ck[1]) if re.match(SOIL_RX, c or "") for _ in range(k)]
    if fills and len(pool) < len(fills):
        try:
            import macros
            kv = {"n": len(fills) - len(pool)}
            if centre and fills and not macros.quarry_of():
                # no quarry yet: past the village's core on the pond's side, not where the body stands (№80: Забава's dig
                # went to the old site's low soil 120 m off)
                dx, dz = fills[0][0] - centre[0], fills[0][-1] - centre[-1]
                d = math.hypot(dx, dz) or 1.0
                kv.update(x=int(centre[0] + dx / d * (macros.CORE + 12)), z=int(centre[-1] + dz / d * (macros.CORE + 12)), r=16)
            dug = macros.s_digup([BED_SOIL], kv)
        except Exception as ex:      # noqa: BLE001 — no soil to be dug: said, the beds wait
            raise NoSite("средней почвы засыпать пруд нужно %d, в сумке %d, накопать не вышло: %s" % (len(fills), len(pool), ex))
        steps = list((dug or {}).get("steps") or [])
        steps.append({"do": "pickup", "what": "soil-", "r": 12, "optional": True})
        return steps, False
    steps = []
    if fills:
        steps.append({"do": "build", "replace": True, "cells": [list(f[:3]) + [pool.pop(0)] for f in fills]})
    steps.append({"do": "till", "cells": beds, "optional": True})
    return steps, True


def still_water(ask, fills):
    """Of a pond garden's cells to fill, those still water (a scan of them; not seen — kept)."""
    if not fills:
        return []
    import cellar
    xs, ys, zs = [f[0] for f in fills], [f[1] for f in fills], [f[2] for f in fills]
    st, msg = ask({"do": "scan", "box": [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]})
    cells = cellar.parse_scan(msg) if st in ("ok", "done") else None
    if cells is None:
        return list(fills)
    return [f for f in fills if str(cells.get(tuple(f[:3]), "")).startswith("water")]


def water_steps(plot, bag, view, here=None):
    """The water cells filled as a player fills them: what stands above cleared, a wooden bucket filled at the nearest
    known water and poured into the cell (the mod's `water pour=true prepare=true`: the soil dug, a real source placed,
    four soil walls round it — before the beds are tilled). [] with no bucket or no water known (the beds keep their
    middle for later)."""
    if not any(re.match(r"^woodbucket", c or "") for c, _ in bag or []):
        return []
    finds = (view or {}).get("finds") or {}
    rows = [w.get("pos") for w in (finds.get("water") or []) if isinstance(w, dict)] if isinstance(finds, dict) else []
    rows = [p for p in rows if isinstance(p, list) and len(p) == 3]
    if not rows:
        return []
    gy = plot["floor"] - 1
    steps = []
    for x, z in module_centres(plot):
        src = min(rows, key=lambda p: (p[0] - x) ** 2 + (p[2] - z) ** 2)
        steps.append({"do": "dig", "cells": [[x, gy + 1, z]], "optional": True})        # grass or snow over the cell
        steps.append({"do": "water", "pour": True, "prepare": True, "what": "woodbucket", "at": [x, gy, z],
                      "source": list(src), "optional": True})
    return steps


def ripe_kinds(fc, bag):
    """The seeds in the bag that ripen in time sown now (farmseason; marked by heat only when nothing else will do),
    {kind: count}; a seed the game's table lacks — kept in (nothing known against it)."""
    have = {}
    for code, n in bag:
        m = re.match(r"^seeds-([a-z]+)$", code or "")
        if m:
            have[m.group(1)] = have.get(m.group(1), 0) + int(n or 1)
    if fc is None:
        return have
    clean, hot = {}, {}
    for k, n in have.items():
        if k not in farmseason.CROPS:
            clean[k] = n
            continue
        r = farmseason.ripen(fc, k, slow=farmseason.SLOW)["ok"]
        if r is True:
            clean[k] = n
        elif r in ("heat", "cold"):         # marked on the way: a smaller yield rather than a bare bed
            hot[k] = n
    return clean or hot


def area_of(plot):
    return [plot["x"], plot["z"], plot["x"] + plot["w"] - 1, plot["z"] + plot["d"] - 1]


def _taken(view):
    """The areas of the place's plots ([x1, z1, x2, z2]): a new garden keeps a cell clear of each (its fence)."""
    out = []
    for p in (view or {}).get("plots") or []:
        a = p.get("area")
        if isinstance(a, list) and len(a) == 4:
            out.append([min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])])
    return out


def _overlap(area, taken, margin=1):
    x1, z1, x2, z2 = area
    return any(not (x2 + margin < a[0] or a[2] < x1 - margin or z2 + margin < a[1] or a[3] < z1 - margin) for a in taken or ())


def choose(ask, center, w, d, r=32, tries=6, taken=()):
    """The best plot round `center` ([x, y, z]): (plot, judgement, notes of the others), or (None, None, notes).
    `ask(order)` → (state, text) asks the body (macros.ask)."""
    st, msg = ask({"do": "site", "w": w, "d": d, "h": 2, "r": r, "n": tries, "x": center[0], "z": center[-1]})
    plots = parse_site(msg) if st in ("ok", "done") else []
    if not plots:
        return None, None, ["ровного открытого места %d×%d в %d м нет (%s)" % (w, d, r, (msg or "")[:120])]
    import cellar
    best, notes = None, []
    for p in plots:
        if _overlap(area_of(p), taken):
            notes.append("%d,%d: там чужой участок" % (p["x"], p["z"]))
            continue                        # (09.11 «Житница» №78: Забава's `till` took Ждан's plot and gave up)
        st, msg = ask({"do": "scan", "box": scan_box(p)})
        if st not in ("ok", "done") and "not loaded" in (msg or ""):
            st, msg = ask({"do": "scan", "box": scan_box(p)})
        cells = cellar.parse_scan(msg) if st in ("ok", "done") else None
        if not cells:
            notes.append("%d,%d: не разглядеть" % (p["x"], p["z"]))
            continue
        p, j = slid(p, cells)
        if not j["ok"]:
            notes.append("%d,%d: %s" % (p["x"], p["z"], j["why"]))
            continue
        if best is None or score(p, j) < score(*best):
            best = (p, j)
    if best is None:
        return None, None, notes
    return best[0], best[1], notes


def farmland_near(ask, at, others, r=16):
    """The beds already tilled round `at` ([x, y, z]) that are nobody's plot (`others` — the areas of the others'
    plots): [x1, z1, x2, z2] of the biggest field of them (beds joined over a path a block wide, as the mod's harvest
    joins a garden), or None (25.10 «Железный Брод»: Забава's 53 beds tilled by `till area=` stood on no board, and a
    `till` with no area would have begun a second field beside them)."""
    import cellar
    x, y, z = int(at[0]), int(at[1]) if len(at) > 2 else 64, int(at[-1])
    beds = set()
    for z1 in (z - r, z + 1):
        box = [x - r, y - 3, z1, x + r, y + 1, min(z + r, z1 + r)]
        st, msg = ask({"do": "scan", "box": box})
        if st not in ("ok", "done") and "not loaded" in (msg or ""):
            st, msg = ask({"do": "scan", "box": box})
        cells = cellar.parse_scan(msg) if st in ("ok", "done") else None
        for (cx, cy, cz), code in (cells or {}).items():
            if code.startswith("farmland-"):
                beds.add((cx, cz))
    beds = {b for b in beds if not any(a[0] <= b[0] <= a[2] and a[1] <= b[1] <= a[3] for a in others)}
    best, seen = None, set()
    for b in sorted(beds):
        if b in seen:
            continue
        group, todo = [], [b]
        seen.add(b)
        while todo:
            c = todo.pop()
            group.append(c)
            for dx in range(-2, 3):
                for dz in range(-2, 3):
                    q = (c[0] + dx, c[1] + dz)
                    if q in beds and q not in seen:
                        seen.add(q)
                        todo.append(q)
        if best is None or len(group) > len(best):
            best = group
    if not best or len(best) < 4:
        return None
    area = [min(c[0] for c in best), min(c[1] for c in best), max(c[0] for c in best), max(c[1] for c in best)]
    if area[2] - area[0] >= 64 or area[3] - area[1] >= 64:
        return None
    return area, len(best)


def words(plot, j):
    water = j["water"]
    wet = ("у воды (%d м)" % water if water <= WET else "вода в %d м" % water) if water is not None else "воды рядом не видно"
    if j.get("moist"):
        wet += ", влажность грядок в среднем %d %%" % round(j["moist"] * 100)
    return "огород %d×%d у %d,%d: почва %s, %s, %.0f м от центра" % (
        plot["w"], plot["d"], plot["x"], plot["z"], FERT_RU.get(int(round(j["fert"])), "средняя"), wet, plot["dist"])


def order(o, ask, data, bot, name, view, bag, pos):
    """The order for `till` with no area: [till the garden, sow what ripens] (a seq), the garden written on the board.
    Raises NoSite with the words why not. `view` — the bot's board (village.view), `bag` — [(code, n)]."""
    import village
    center = (view or {}).get("center") or pos
    if not center:
        raise NoSite("не знаю, где я: тела нет в мире")
    fc = farmseason.forecast(data, center)
    kinds = ripe_kinds(fc, bag)
    have = sorted({m.group(1) for c, _ in bag for m in [re.match(r"^seeds-([a-z]+)$", c or "")] if m})
    if farmseason.winter_idle(fc, have or None):
        raise NoSite("пахать и сеять сейчас впустую — " + farmseason.field_words(fc, have or None))
    # new=true: another garden besides its own (09.11 «Житница» №78: the village's beds all sown, seeds in stock — the
    # garden grows by new modules, not by tilling the same nine again)
    new = str((o or {}).get("new", "")).lower() in ("true", "1", "да", "yes")
    own = [p for p in (view or {}).get("plots") or [] if str(p.get("bot")) == str(bot) and "огород" in str(p.get("purpose") or "")]
    mine = None if new else (own[-1] if own else None)
    if new:
        # a pond garden of its own begun and not filled yet (№79: the soil dug first, the build next): that one goes on
        mine = next((p for p in reversed(own) if p.get("fills") and still_water(ask, p["fills"])), None)
        new = mine is None
    note = ""
    others = [p["area"] for p in (view or {}).get("plots") or [] if str(p.get("bot")) != str(bot) and p.get("area")]
    tilled = None
    if not mine and not new:
        for at in [p for p in (pos, center) if p]:
            tilled = farmland_near(ask, at, others)
            if tilled:
                break
    if mine:
        area = list(mine["area"])
        note = "свой огород с доски (участок %s)" % mine.get("id")
        w, d = area[2] - area[0] + 1, area[3] - area[1] + 1
        if mine.get("centres"):
            # a pond garden (№76): every cell but its water ones (the pond's own cells are no soil: till skips them); the
            # water cells it was to fill and has not yet (№79: the soil came after) — filled first
            wet = {tuple(c) for c in mine["centres"]}
            cells = [[x, z] for z in range(area[1], area[3] + 1) for x in range(area[0], area[2] + 1) if (x, z) not in wet]
            fills = still_water(ask, mine.get("fills") or [])
            steps, ready = fill_steps(fills, cells, bag, center)
            return {"do": "seq", "steps": steps + (_sow(area, kinds) if ready else []),
                    "label": _label(kinds, note + ", в пруду" + ("" if ready else ": сначала накопать почвы (%d)" % len(fills)))}
        if mine.get("modules") and w % MODULE == 0 and d % MODULE == 0:
            # a garden of modules (№72): its water cells are not tilled again
            plot = {"x": area[0], "z": area[1], "w": w, "d": d}
            return {"do": "seq", "steps": [{"do": "till", "cells": bed_cells(plot), "optional": True}] + _sow(area, kinds),
                    "label": _label(kinds, note + ", модулями 3×3")}
    elif tilled:
        area, n = tilled
        why = village.claim_plot(data, bot, name, area, "огород")
        if why:
            raise NoSite("вспаханное поле %s не взять: %s" % (" ".join(map(str, area)), why))
        if view and view.get("kind") == "village" and not (view.get("done") or {}).get("garden"):
            village.set_done(data, view.get("id"), "garden", area, name, "огород на вспаханном поле, %d грядок" % n)
        note = "вспаханное поле рядом (%d грядок, %d..%d, %d..%d) — теперь мой огород" % (n, area[0], area[2], area[1], area[3])
    else:
        w, d = size_for(sum(kinds.values()))
        if not any(re.match(r"^woodbucket", c or "") for c, _ in bag or []):
            # No bucket to carry water (planks, a saw — №76): the modules built into a shallow pond by the village first
            pond = pond_order(ask, center, view, bag, (w // MODULE) * (d // MODULE))
            if pond:
                steps, area, note, centres, fills, ready = pond
                why = village.claim_plot(data, bot, name, area, "огород", {"modules": True, "pond": True, "centres": centres,
                                                                         "fills": fills})
                if why:
                    raise NoSite("участок %s не взять: %s" % (" ".join(map(str, area)), why))
                if view and view.get("kind") == "village" and not (view.get("done") or {}).get("garden"):
                    village.set_done(data, view.get("id"), "garden", area, name, note)
                return {"do": "seq", "steps": steps + (_sow(area, kinds) if ready else []), "label": _label(kinds, note)}
        plot, j, notes = choose(ask, center, w, d, tries=10, taken=_taken(view))
        if plot is None and (w, d) != (MODULE, MODULE):
            plot, j, more = choose(ask, center, MODULE, MODULE, tries=10, taken=_taken(view))
            notes += more
        if plot is None:
            raise NoSite("места под огород у деревни не нашлось: " + "; ".join(notes[:4]))
        area = area_of(plot)
        why = village.claim_plot(data, bot, name, area, "огород", {"modules": True})
        if why:
            raise NoSite("участок %s не взять: %s" % (" ".join(map(str, area)), why))
        if view and view.get("kind") == "village" and not (view.get("done") or {}).get("garden"):
            village.set_done(data, view.get("id"), "garden", area, name, words(plot, j))
        note = words(plot, j)
        # In modules of 3 × 3 (№72): water into each middle first (soil walls round it), then the eight beds round it
        water = water_steps(plot, bag, view, pos)
        n = len(module_centres(plot))
        note += "; модулями 3×3: %d %s, %d грядок вокруг воды%s" % (
            n, "колодец" if n == 1 else "колодцев", len(bed_cells(plot)),
            "" if water else " — воду в середины залить позже (нужно деревянное ведро и известная вода)")
        return {"do": "seq", "steps": water + [{"do": "till", "cells": bed_cells(plot), "optional": True}] + _sow(area, kinds),
                "label": _label(kinds, note)}
    steps = [{"do": "till", "area": area, "optional": True}]
    return {"do": "seq", "steps": steps + _sow(area, kinds), "label": _label(kinds, note)}


def _sow(area, kinds):
    if not kinds:
        return []
    return [{"do": "sow", "area": area, "fetch": False, "what": "|".join("seeds-" + k for k in sorted(kinds)),
             "optional": True}]


def _label(kinds, note):
    if kinds:
        return "огород: вспахать и посеять (%s) — %s" % (farmseason.names(sorted(kinds)), note)
    return "огород: вспахать — %s; семян, что вызреют сейчас, нет" % note
