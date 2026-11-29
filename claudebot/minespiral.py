"""Нарам's mine dug the way a player digs one (18.10: «прокопка спуска вниз, чтобы можно было подниматься и
спускаться… винтовой лестницей; замеры геологическим молотком; прокопка к месторождению; сбор месторождения»).

After a good density reading the stair goes down by the pick's reading (a disc of copper lies between the bottom of the
world and 0.6 of the height of the land over it — research/mining/deposits.md): a winding stair round a pillar of rock
(Minestair.cs `spiral`), a node probe in its wall every PROBE levels from the top of the ore's band down. A probe that
finds the ore → galleries out of the stair at that level (`drift`, the probe ahead of each); ore in sight → every block
of it taken with all that falls (`vein`); the bag full, the evening, hunger → up the stair (`spiral act=up`), stones and
ore to the stores (minework.deposit) and back down to where the work was left. The stair is a route of the village
(«шахта-10-<id>»): anyone may go down it and up again.

miner.json mines[]: {id, kind:"spiral", at:[cx,top,cz], s0, dir, bottom, probeFrom, ore:[...], rock, evidence, density, created}.
mine-ledger.json mines[id]: {steps, feet, phase: descend|locate|vein|done|blocked, lastProbe, probes[], hit, drifts[],
work{pos,k}, mined{code:n}, dug, torches, filled, trips, last{why,stop,at}, end, stairOre[], stairOreLeft[],
descent{from, mined, finds[], at}: this trip down, told to the village in one line on the way up}.
"""
import json
import math
import re
import time

import minework as mw

PROBE = 6           # levels between node probes on the way down (the pick's node radius here is 6: a cube 13 high)
STEPS = 8           # steps dug by one order
DRIFT_LEN = 10      # cells of a first gallery; one whose probe still finds the ore goes on by DRIFT_MORE, up to DRIFT_MAX
DRIFT_MORE = 6
DRIFT_MAX = 40
AMOUNTS = {"trace": 1, "small": 2, "medium": 3, "large": 4, "verylarge": 5, "huge": 6}
SEA = 110           # the world's sea level (deposits that follow it lie at a part of it)
MARGIN = 8          # the deposits' own up-and-down wobble round their level

# Where a deposit's discs lie: (follows, lowest, highest) as a part of the land's height over them (surface) or of the
# sea level (sea) — YPosRel avg±var of worldgen/deposits/*.json (research/mining/deposits.md).
BANDS = {
    "nativecopper": ("surface", 0.0, 0.6), "malachite": ("surface", 0.0, 0.94), "cassiterite": ("surface", 0.0, 0.75),
    "bismuthinite": ("surface", 0.05, 0.85), "sphalerite": ("surface", 0.0, 0.95), "galena": ("surface", 0.0, 1.0),
    "pentlandite": ("surface", 0.0, 0.4), "lignite": ("surface", 0.48, 0.92), "bituminouscoal": ("sea", 0.1, 0.9),
    "anthracite": ("sea", 0.0, 0.8), "hematite": ("sea", 0.05, 0.85), "limonite": ("sea", 0.05, 0.85),
    "magnetite": ("sea", 0.05, 0.85),
}
# The rocks a deposit lies in (worldgen/deposits/metalore/*.json inblock.allowedVariants, 1.22): nowhere else — cassiterite
# never in claystone (30.10 Железный Брод №20: 18 steps of it, the stair at a coal seam, no tin). The stair's probe goes as
# soon as a wall is of one of them (Minestair.cs hostRocks).
HARD = ("andesite", "granite", "basalt", "peridotite", "phyllite", "slate")
HOSTS = {
    "cassiterite": HARD, "bismuthinite": HARD, "ilmenite": HARD,
    "chromite": ("andesite", "granite", "basalt", "peridotite", "kimberlite"),
    "pentlandite": ("andesite", "granite", "basalt", "peridotite"),
    "limonite": ("basalt", "shale", "chert"),
    "hematite": ("granite", "peridotite", "limestone", "phyllite"),
    "magnetite": ("andesite", "claystone", "chalk", "conglomerate", "slate"),
    "malachite": ("limestone", "redmarble", "greenmarble", "whitemarble"),
    "galena": ("claystone", "sandstone", "shale", "chalk", "limestone", "chert", "conglomerate"),
    "nativecopper": HARD + ("claystone", "sandstone", "shale", "chalk", "chert", "conglomerate"),
    "sphalerite": HARD + ("claystone", "sandstone", "shale", "chalk", "limestone", "chert", "conglomerate"),
}
def hosts(ores):
    """The rocks any of the ores lies in, in order; () when one of them is not known (anywhere then)."""
    out = []
    for ore in ores or []:
        if ore not in HOSTS:
            return ()
        out += [r for r in HOSTS[ore] if r not in out]
    return tuple(out)


def rocks_ru(rocks):
    """«андезит, гранит» — the game's own Russian names (its lang of rock-<name>; scene.ru_name says «камень» of any)."""
    import scene
    out = []
    for r in rocks:
        try:
            name = scene._from_lang("rock-" + r, None)
        except Exception:      # noqa: BLE001
            name = None
        out.append((name or r).lower())
    return ", ".join(out)


RING =((-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0))
SIDES = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
PERPENDICULAR = {"north": ("west", "east"), "south": ("east", "west"), "east": ("north", "south"), "west": ("south", "north")}
ROUTE = "шахта-%d-%s"
FILL = r"^(soil-|packeddirt$|forestfloor-|cobblestone-)"     # ground blocks put back where the stair's ore is taken


def band(ores, top):
    """The levels the stair has to search: from over the highest disc of the ores asked for down to under the lowest."""
    lo, hi = None, None
    for ore in ores:
        kind, a, b = BANDS.get(ore, ("surface", 0.0, 1.0))
        scale = top - 1 if kind == "surface" else SEA
        lo = a * scale if lo is None else min(lo, a * scale)
        hi = b * scale if hi is None else max(hi, b * scale)
    lo = 0 if lo is None else lo
    hi = top if hi is None else hi
    return max(10, int(lo) - MARGIN), min(top - 4, int(hi) + MARGIN)


def col(m, k):
    i = (m["s0"] + m.get("dir", 1) * k) % 8
    return m["at"][0] + RING[i][0], m["at"][2] + RING[i][1]


def stand(m, k):
    x, z = col(m, k)
    return [x + .5, m["at"][1] - k, z + .5]


def floor_of(m, k):
    """The block under step k's feet (the one Minestair.cs FloorUnder floors a cave's hollow with)."""
    x, z = col(m, k)
    return [x, m["at"][1] - k - 1, z]


# A cave the stair broke into beside its bottom step (31.10 Железный Брод №25, Тихомир's stair in granite at step 43, y 73):
# the dig of step 44 opened a hollow under its floor (y 71, a cave down to 66) and stopped «floor» for soil; back with it,
# the walk onto step 43 looks 0.85 m ahead (Movement.cs: an edge with a drop of more than four blocks) — into step 44's
# column, open down to the cave's bottom — and stops at the edge of step 42, «the stair at step 43 … is not walkable», three
# times: the mine stood, the goal went to a new stair in another chunk. A player floors the hole he sees from the step above
# first: so the stair's hollow (the floor stop names it; after a walk stop at the bottom step, the next step's floor) is
# filled by a block from the bag before the dig walks on.
HOLLOW_FILL = r"^(soil-|cobblestone-|packeddirt$)"      # (Minestair.cs MineFiller: firm, falls not)
HOLLOW_AT = re.compile(r"a hollow under the floor at (-?\d+) (-?\d+) (-?\d+)")
STEP_AT = re.compile(r"the stair at step (\d+) \(")
BODY_RETREAT = re.compile(r"mine: [^;]*; retreat")      # Mineshaft.cs MineBodyRisk: hungry, wounded, swimming, a creature…
HOLLOW_REACH = 6.0     # the build's reach is more (PlaceReach 9), but a step close by is where a player stands for it


def hollow_of(m, st, text):
    """The hollow a stop names: the floor stop's own cell; a walk stop onto the bottom step — the next step's floor (the
    edge the walk saw); None else."""
    hit = HOLLOW_AT.search(text or "")
    if hit:
        return [int(v) for v in hit.groups()]
    hit = STEP_AT.search(text or "")
    if hit and "not walkable" in (text or "") and int(hit.group(1)) >= int(st.get("steps", -1)):
        return floor_of(m, int(hit.group(1)) + 1)
    return None


def filler(ctx):
    bag = getattr(ctx, "bag", None)
    return next((code for code, _n in (bag() if bag else []) if re.match(HOLLOW_FILL, code or "")), None)


def holds_stair(m, done, p):
    """The pillar's column or the floor of a dug step (Minestair.cs SpiralKeep): ore there is never the vein's."""
    if not p:
        return False
    if p[0] == m["at"][0] and p[2] == m["at"][2]:
        return True
    k = m["at"][1] - 1 - p[1]
    return 0 <= k <= done and list(col(m, k)) == [p[0], p[2]]


def geom(m):
    return ["at=%d,%d,%d" % tuple(m["at"]), "s0=%d" % m["s0"], "dir=%d" % m.get("dir", 1)]


def ores(m):
    return ",".join(m.get("ore") or ["any"])


def fresh():
    return {"kind": "spiral", "steps": -1, "phase": "descend", "probes": [], "drifts": [], "mined": {}, "dug": 0, "trips": 0}


def active(ctx):
    p = mw.profile(ctx.data, ctx.id)
    m = next((m for m in p.get("mines", []) if m["id"] == p.get("active")), None)
    return m if m and m.get("kind") == "spiral" else None


def state(ctx, m):
    st = mw.ledger(ctx).get("mines", {}).get(m["id"])
    return st if isinstance(st, dict) and st.get("kind") == "spiral" else fresh()


def update(ctx, m, fn):
    b = mw.ledger(ctx)
    st = b.setdefault("mines", {}).get(m["id"])
    if not isinstance(st, dict) or st.get("kind") != "spiral":
        st = b["mines"][m["id"]] = fresh()
    fn(st)
    b["updated"] = time.time()
    mw.publish(ctx, b)


def underground(ctx, m):
    return under(ctx.pos(), m)


def under(pos, m):
    if not pos:
        return False
    cx, top, cz = m["at"]
    return pos[1] < top - 1.5 and math.dist([pos[0], pos[2]], [cx + .5, cz + .5]) < 48


VEIN_DOWN = 3        # how far below where it stands the mod's `vein` digs by itself (Minestair.cs VeinDown)
VEIN_DOWN_MAX = 8    # … and as far as a find seen from a gallery lets it go (the seam itself, not a cave under it: e377)
DEEPER = re.compile(r"deeper than \d+ below where I began")      # `vein`'s refusal: the ore lower than its down=


def ore_low(res):
    """The lowest y of the ore a dig or a gallery saw (its result's ore[]), or None."""
    ys = [o["pos"][1] for o in res.get("ore") or [] if isinstance(o.get("pos"), list) and len(o["pos"]) == 3]
    return min(ys) if ys else None


def vein_down(work, pos):
    """["down=N"] for `vein` when the ore seen lies deeper under the work than the mod goes by itself: «Брод» №28 (31.10
    evening) — Велимир's gallery at y 70 saw 3 cassiterite at y 65, `vein` refused «deeper than 3 below where I began»
    twice, the gallery found it again, and the tin stayed."""
    y = (work or {}).get("oreY")
    at = (pos or (work or {}).get("pos") or [None, None])[1]
    if (work or {}).get("deeper"):
        # `vein` said the ore lies deeper than it went (a find written before its depth was kept — 01.11 18:14, Велимир's
        # first `vein` after the fix had no down= and refused again — or more of it under what was seen): as far as a
        # find lets it.
        return ["down=%d" % VEIN_DOWN_MAX]
    if y is None or at is None:
        return []
    need = int(math.floor(at + .01)) - int(y)
    return ["down=%d" % min(VEIN_DOWN_MAX, need)] if need > VEIN_DOWN else []


def village_members(data, bot):
    """The other residents of the bot's village (its place's board), [] at the base or when the board is not there."""
    try:
        import village
        members = village.view(village.load(data), bot=int(bot)).get("members") or {}
    except Exception:      # noqa: BLE001
        return []
    return [int(k) for k in members if str(k).isdigit() and int(k) != int(bot)]


def way_out(data, bot, pos):
    """(step, mouth) — the walk up its own stair (`spiral act=up`) when the body is down in one of its stairs, and where it
    stands then (the mouth's step); else (None, None). A far walk goes from the mouth, not from the deep («Брод» №28, 01.11:
    Велимир at y 72 on his stair, «иду перегонами» — its first leg aimed at y 75 off the stair, no path, and the body's way out
    of the deep pillared up a block onto the stair's 4th step and left it there; the next morning the stair had 3 steps).
    Its own stairs and those of everyone of its village: a stair is a way up for anyone down there («Брод» №32, 01.11:
    Мирослав went down to Велимир's gallery at y 70, on into a cave, and his `unstuck` — «walls or a drop all round» — knew
    nothing of the village's stair 20 m off). The mod's `spiral up` walks the cave to the step nearest its level first."""
    mines, seen = [], set()
    for owner in [bot] + village_members(data, bot):
        for m in mw.profile(data, owner).get("mines") or []:
            if m.get("kind") != "spiral" or not isinstance(m.get("at"), list) or len(m["at"]) != 3:
                continue
            key = tuple(m["at"]) + (m.get("s0"), m.get("dir", 1))
            if key not in seen and under(pos, m):
                seen.add(key)
                mines.append(m)
    if not mines:
        return None, None
    m = min(mines, key=lambda m: math.dist([pos[0], pos[2]], [m["at"][0] + .5, m["at"][2] + .5]))
    return ({"do": "spiral", "act": "up", "at": list(m["at"]), "s0": m["s0"], "dir": m.get("dir", 1)},
            stand(m, 0))


def parse(msg, head):
    if not msg or not msg.startswith(head):
        return None
    try:
        return json.loads(msg[len(head):])
    except ValueError:
        return None


def record_route(ctx, m, steps):
    """The stair as a route of the village: every step's middle from the mouth down — down it and back up by `go`."""
    if steps < 1:
        return
    import routes
    path = [stand(m, k) for k in range(steps + 1)]
    name = ROUTE % (ctx.id, m["id"])
    rows = routes.load(ctx.data)
    r = next((r for r in rows if r.get("name") == name), None)
    if r is None:
        r = {"name": name, "by": ctx.id, "uses": 0, "fails": 0, "back": True, "words": [name, "шахта", "спуск", "mine"]}
        rows.append(r)
    r.update(path=path, **{"from": path[0], "to": path[-1], "t": time.time()})
    routes.save(ctx.data, rows)


def drift_plan(m, k, steps):
    """Galleries for a probe's find at step k: out of that step and the ones a few levels over and under (all within the
    probe's cube, 6 up and down), one each way — half a turn of the stair faces every side."""
    out, seen = [], set()
    for j in (k, k - 1, k + 1, k - 2, k + 2, k - 3, k + 3, k - 4, k - 5, k - 6):
        if j < 1 or j > steps:
            continue
        x, z = col(m, j)
        for side, (dx, dz) in SIDES.items():
            if side in seen or (abs(x + dx - m["at"][0]) <= 1 and abs(z + dz - m["at"][2]) <= 1):
                continue
            seen.add(side)
            out.append({"tag": "k%d%s" % (j, side[0]), "k": j, "side": side, "slope": 0, "len": DRIFT_LEN, "done": False, "depth": 0})
    return out


def rank(row, targets):
    """How much of the ore asked for a node reading shows: 0 none … 6 huge (the pick's own words)."""
    best = 0
    for r in (row or {}).get("readings") or []:
        if not targets or r.get("ore") in targets:
            best = max(best, AMOUNTS.get(r.get("amount"), 0))
    return best


BRANCH_DEPTH = 3    # galleries out of galleries out of galleries: the search closes in on the richest place


def branches(d, at, rank):
    """Out of the best place of a gallery whose probe found the ore near but no face showed it: a disc lies flat, so a
    decline under it and an incline over it first, then the two sides — as a player follows the pick's readings
    (19.10: «где концентрация будет повышаться — снова делать боковые туннели, чтобы централизовать наибольшую
    концентрацию, и копаться там ниже, выше»). Their probes come closer: every 3 cells."""
    left, right = PERPENDICULAR[d["side"]]
    rows = [("d", d["side"], -1, 7), ("u", d["side"], 1, 7), ("l", left, 0, DRIFT_LEN), ("r", right, 0, DRIFT_LEN)]
    return [{"tag": "%s%s" % (d["tag"], t), "k": d["k"], "from": at, "side": side, "slope": slope, "len": n, "done": False,
             "depth": d.get("depth", 0) + 1, "parentRank": rank, "probe": 3} for t, side, slope, n in rows]


def close_drift(st, d, end):
    d["done"] = True
    d["end"] = end
    best = d.get("best") or {}
    rank, depth = best.get("rank", 0), d.get("depth", 0)
    # Even traces branch out once from the stair's galleries (the player: «если медь хоть чуть-чуть найдена — копаться в
    # стороны»); deeper only where the reading is no worse than where the gallery came from.
    if best.get("at") and depth < BRANCH_DEPTH and (rank >= 2 or (rank >= 1 and depth == 0)) and rank >= d.get("parentRank", 0):
        # The new galleries first: they are where the reading was best.
        pending = [x for x in st.get("drifts", []) if x is not d]
        st["drifts"] = [x for x in st.get("drifts", []) if x.get("done")] + branches(d, best["at"], rank) + [x for x in pending if not x.get("done")]


def count_ore(st, rows):
    for o in rows or []:
        code = o.get("code", "")
        st["mined"][code] = st["mined"].get(code, 0) + 1


def keep_stair_ore(st, cells):
    """Ore that holds the stair up (the mod digs on past it and tells it as stairOre, e409): kept to be taken with a block
    put back (swap) — never a cell given up already (stairOreLeft: it stays copper, not tried again at every look)."""
    left = [c.get("pos") for c in st.get("stairOreLeft") or []]
    kept = st.setdefault("stairOre", [])
    kept += [p for p in cells if p and p not in kept and p not in left]


def descent(st):
    """This trip down so far, for the one line to the village on the way up (e413)."""
    d = st.get("descent")
    if not isinstance(d, dict):
        d = st["descent"] = {"from": st.get("steps", -1), "mined": dict(st.get("mined") or {}), "finds": [], "at": time.time()}
    return d


def stopped(rt, ctx, m, st, res, why):
    """What a stop of the mod means for the mine: up for the load, for torches, for soil; or the mine stands."""
    text = res.get("stop") or why
    if why in ("bag", "risk", "dark", "tool", "n", "len"):
        if why in ("bag", "risk", "dark", "tool"):
            rt.set_flag("mine-return", True)
        if why == "dark":
            rt.set_flag("mine-need-torches", time.time())
        if why == "tool":
            rt.set_flag("mine-need-tool", text)
        return
    if why in ("hazard", "blocked") and BODY_RETREAT.search(text or ""):
        # The body's own retreat in the middle of a dig (Minestair.cs DigCells: «could not dig …: mine: hungry; retreat» is
        # «hazard»; 31.10 Железный Брод №25, Велимир's stair closed for it): up, as for «risk» — no end of the mine.
        rt.set_flag("mine-return", True)
        return
    if why == "floor" and "soil or cobblestone" in (text or ""):
        st["hollow"] = hollow_of(m, st, text) or st.get("hollow")
        st.pop("hollowTried", None)
        rt.set_flag("mine-need-filler", time.time())
        rt.set_flag("mine-return", True)
        return
    if why == "walk" and st.get("walkStops", 0) < 2:
        # A way along the stair or to it that did not go (19.10: from the village, 640 m off): up, and again later —
        # the mine stands only when it fails three times running.
        st["walkStops"] = st.get("walkStops", 0) + 1
        hole = st.get("hollow") or hollow_of(m, st, text)
        if hole and not st.get("hollowTried"):
            # The bottom step not reached by the edge of a hollow beside it (№25): the hole floored from here first.
            st["hollow"] = hole
            if filler(ctx):
                return
            rt.set_flag("mine-need-filler", time.time())
        rt.set_flag("mine-return", True)
        return
    if why in ("water", "hazard", "blocked", "floor", "walk"):
        st["phase"] = "blocked"
        st["end"] = text
        mw.failure(rt, ctx, "Шахта %s стоит на ступени %s (y %s): %s" % (m["id"], st.get("steps"), st.get("feet"), text))


def dig_done(rt, ctx, msg):
    m = active(ctx)
    res = parse(msg, "spiral ")
    if not m or not res or res.get("act") != "dig":
        return

    def fn(st):
        trip = descent(st)
        if res.get("steps", -1) > st.get("steps", -1) or int(res.get("filled") or 0):
            for k in ("hollow", "hollowTried", "hollowFails"):      # on past it: the hole floored, or no hole there
                st.pop(k, None)
        st["steps"] = res.get("steps", st.get("steps", -1))
        st["feet"] = res.get("feet")
        if res.get("lastProbe") is not None:
            st["lastProbe"] = res["lastProbe"]
        st["probes"] = (st.get("probes", []) + res.get("probes", []))[-80:]
        for k in ("dug", "torches", "filled"):
            st[k] = st.get(k, 0) + int(res.get(k) or 0)
        count_ore(st, res.get("oreDug"))
        # The rock at the bottom and the rocks passed (Minestair.cs rock, rocks): for the words of the mine — «на дне
        # аргиллит; касситерит лежит только в граните, андезите…» (30.10 №20).
        if res.get("rock"):
            st["rock"] = res["rock"]
        st["rocks"] = (st.get("rocks") or []) + [r for r in res.get("rocks") or [] if r not in (st.get("rocks") or [])]
        why = res.get("why")
        st["last"] = {"why": why, "stop": res.get("stop"), "at": time.time(), "pos": res.get("pos")}
        if why != "walk":
            st["walkStops"] = 0
        seen = [o.get("pos") for o in res.get("ore") or []]
        held = [o.get("pos") for o in res.get("stairOre") or []]
        if why == "ore" and seen and all(holds_stair(m, res.get("steps", 0), p) for p in seen):
            # Only what holds the stair up in sight (20.10 11:04 Нарам at step 56: the pillar and a step's floor of
            # copper — the vein never takes them, so it failed thrice, was set aside, and the mine stood): on down; the
            # cells are kept, to be taken later with a block put back in each (20.10). The mod before e409
            # stopped for them; now it digs on and tells them in stairOre.
            held += seen
        elif why == "ore":
            st["phase"] = "vein"
            st["work"] = {"pos": res.get("pos"), "k": res.get("steps"), "from": "stair", "oreY": ore_low(res)}
            trip["finds"].append({"k": res.get("steps"), "y": res.get("feet"), "why": "ore",
                                  "ore": sorted({o.get("code", "") for o in res.get("ore") or []})})
        elif why == "node":
            st["phase"] = "locate"
            st["hit"] = {"k": res.get("steps"), "y": res.get("feet"), "what": res.get("stop"), "at": time.time()}
            st["drifts"] = drift_plan(m, res.get("steps", 0), res.get("steps", 0))
            trip["finds"].append({"k": res.get("steps"), "y": res.get("feet"), "why": "node", "stop": res.get("stop")})
        elif why == "bottom":
            st["phase"] = "done"
            st["end"] = "лестница дошла до дна (y %s): руды по щупу здесь не нашлось" % res.get("feet")
        keep_stair_ore(st, held)
        stopped(rt, ctx, m, st, res, why)
    update(ctx, m, fn)
    record_route(ctx, m, res.get("steps", -1))


def dig_failure(rt, ctx, msg):
    m = active(ctx)
    if m and "could not open the mouth" in str(msg):
        update(ctx, m, lambda st: st.update(phase="blocked", end=str(msg)[:300]))
    mw.failure(rt, ctx, str(msg))


def drift_done(rt, ctx, msg):
    m = active(ctx)
    res = parse(msg, "drift ")
    if not m or not res:
        return
    targets = set(m.get("ore") or [])

    def fn(st):
        trip = descent(st)
        d = next((d for d in st.get("drifts", []) if d.get("tag") == res.get("tag")), None)
        why = res.get("why")
        for k in ("dug", "filled"):
            st[k] = st.get(k, 0) + int(res.get(k) or 0)
        count_ore(st, res.get("oreDug"))
        st["probes"] = (st.get("probes", []) + res.get("probes", []))[-80:]
        st["last"] = {"why": why, "stop": res.get("stop"), "at": time.time(), "pos": res.get("pos")}
        if d:
            d["cells"] = res.get("cells", 0)
            d["from"] = res.get("from") or d.get("from")
            dx, dz = SIDES[d["side"]]
            for row in res.get("probes") or []:
                r = rank(row, targets)
                i = row.get("cell")
                if r > (d.get("best") or {}).get("rank", 0) and i is not None and d.get("from"):
                    f = d["from"]
                    d["best"] = {"rank": r, "cell": i, "at": [f[0] + dx * i, f[1] + d.get("slope", 0) * i, f[2] + dz * i]}
            if why == "node":
                r = rank((res.get("probes") or [{}])[-1], targets)
                if r > d.get("rising", 0) and d["len"] < DRIFT_MAX:
                    # The reading grows along it: on the same way.
                    d["rising"] = r
                    d["len"] = min(DRIFT_MAX, res.get("cells", 0) + DRIFT_MORE)
                else:
                    close_drift(st, d, res.get("stop"))
            elif why in ("hazard", "blocked") and BODY_RETREAT.search(res.get("stop") or ""):
                stopped(rt, ctx, m, st, res, why)        # (the body up — hungry…: the gallery waits, №25)
            elif why in ("len", "water", "hazard", "blocked", "floor", "walk"):
                close_drift(st, d, res.get("stop") or why)
        keep_stair_ore(st, [o.get("pos") for o in res.get("stairOre") or []])
        if why == "ore":
            st["phase"] = "vein"
            st["work"] = {"pos": res.get("pos"), "k": (d or {}).get("k", res.get("k")), "from": "drift", "tag": res.get("tag"),
                          "oreY": ore_low(res)}
            trip["finds"].append({"k": (d or {}).get("k", res.get("k")), "y": (res.get("from") or [0, None])[1], "why": "ore",
                                  "side": res.get("side"), "ore": sorted({o.get("code", "") for o in res.get("ore") or []})})
        elif why in ("bag", "risk", "dark", "tool"):
            stopped(rt, ctx, m, st, res, why)
        elif why == "floor" and "soil or cobblestone" in (res.get("stop") or ""):
            stopped(rt, ctx, m, st, res, why)
    update(ctx, m, fn)


def drift_failure(rt, ctx, msg):
    m = active(ctx)
    if not m:
        return

    def fn(s):
        d = next((x for x in s.get("drifts", []) if not x.get("done")), None)
        if d:
            close_drift(s, d, str(msg)[:200])
    update(ctx, m, fn)


SEAL_RX = re.compile(r"water by it: (\d+) block")     # `vein` (MineSeal.cs): short of blocks to seal the water by the ore
SEAL_TRIES = 2       # trips for blocks for one find's water; then that part is left, the dry ore taken


def seal_short(rt, ctx, st, need):
    """The ore by water and too few blocks in the bag to seal it (MineSeal.cs): up for soil — the stores, else asked of the
    village (mine-need-filler, as for a hole under a step) — and back to the same work; the agent told once what it takes.
    False after SEAL_TRIES: that part is left (`vein` took the dry ore already). «Брод» №28 (01.11)."""
    work = st.setdefault("work", {})
    work["sealNeed"] = max(int(work.get("sealNeed") or 0), int(need))
    work["sealTries"] = int(work.get("sealTries") or 0) + 1
    if work["sealTries"] > SEAL_TRIES:
        return False
    if rt is not None:
        rt.set_flag("mine-need-filler", time.time())
        rt.set_flag("mine-return", True)
        if not work.get("sealSaid"):
            work["sealSaid"] = True
            text = ("в шахте у руды вода: нужно %d блоков земли или булыжника, чтобы заложить её, — поднимаюсь за ними; на "
                    "складе нет — принесите" % work["sealNeed"])
            try:
                rt.note(text)
                brain = getattr(rt, "brain", None)
                if brain is not None and hasattr(rt, "ask"):
                    rt.ask(brain, text)
            except Exception:      # noqa: BLE001 — the words must not stop the mine
                pass
    return True


def seal_need(ctx):
    """Blocks of soil kept in the bag for sealing water by the ore of the work in hand (bagjunk), 0 if none."""
    m = active(ctx)
    st = state(ctx, m) if m else {}
    work = st.get("work") or {}
    return int(work.get("sealNeed") or 0) if st.get("phase") == "vein" else 0


def vein_done(rt, ctx, msg):
    m = active(ctx)
    res = parse(msg, "vein ")
    if not m or not res:
        return

    def fn(st):
        descent(st)
        for code, n in (res.get("mined") or {}).items():
            st["mined"][code] = st["mined"].get(code, 0) + int(n)
        st["last"] = {"why": "vein", "stop": res.get("stop"), "at": time.time(), "pos": res.get("pos")}
        if res.get("pos"):
            st.setdefault("work", {})["pos"] = res["pos"]
        if int(res.get("sealed") or 0):
            (st.setdefault("work", {}))["sealed"] = int(st["work"].get("sealed") or 0) + int(res["sealed"])
        if int(res.get("sealNeed") or 0):
            if seal_short(rt, ctx, st, int(res["sealNeed"])):
                return                      # (the work kept: up for blocks, then back to it)
            # No blocks after its trips: the ore under the water left, the dry taken — the galleries, else on down.
            st["phase"] = "locate" if any(not d.get("done") for d in st.get("drifts", [])) else "descend"
            return
        stop = res.get("stop") or ""
        if stop.startswith("my bag is full") or stop.startswith("mine:"):
            rt.set_flag("mine-return", True)
        elif int(res.get("left") or 0) <= int((res.get("skipped") or {}).get("holds the stair up") or 0):
            # All in sight taken (what holds the stair up is not to be taken): the galleries left for the probe's find,
            # else on down the stair.
            st["phase"] = "locate" if any(not d.get("done") for d in st.get("drifts", [])) else "descend"
    update(ctx, m, fn)


def vein_failure(rt, ctx, msg):
    m = active(ctx)
    if not m:
        return
    last = {"why": "vein", "stop": str(msg)[:300], "at": time.time()}

    def fn(st):
        work = st.get("work") or {}
        short = [int(n) for n in SEAL_RX.findall(str(msg or ""))]     # (one per ore block by water: the most it takes)
        if short and work and seal_short(rt, ctx, st, max(short)):
            st["last"] = last
            return
        if DEEPER.search(str(msg or "")) and work and not work.get("deeper"):
            # It is there, only lower than `vein` went: once more from the same place, as deep as a find lets it.
            work["deeper"] = True
            st.update(work=work, last=last)
            return
        # Nothing of it to get at from here: the galleries still to dig, else on down.
        st.update(phase="locate" if any(not d.get("done") for d in st.get("drifts", [])) else "descend", last=last)
    update(ctx, m, fn)


def walk_done(rt, ctx, msg):
    rt.set_flag("mine-view", None)


def up_done(rt, ctx, msg):
    m = active(ctx)
    if m:
        said = []

        def fn(st):
            st["trips"] = st.get("trips", 0) + 1
            said.append((trip_text(m, st), (st.get("descent") or {}).get("at")))
            st.pop("descent", None)
        update(ctx, m, fn)
        text, at = said[0]
        if text:
            import minevillage
            minevillage.news(ctx, ["spiral-trip", m["id"], at], text)
    rt.set_flag("mine-return", False)


def up_failure(rt, ctx, msg):
    mw.failure(rt, ctx, "не могу подняться по лестнице шахты: %s" % msg)


def recover(key, good):
    if key.startswith("miner-spiral-site"):
        return site_done if good else site_failure
    if key.startswith("miner-spiral-dig"):
        return dig_done if good else dig_failure
    if key.startswith("miner-spiral-up"):
        return up_done if good else up_failure
    if key == "miner-spiral-walk-mouth":
        return mouth_done if good else mouth_failure
    if key.startswith("miner-spiral-down") or key.startswith("miner-spiral-walk"):
        return walk_done if good else mw.failure
    if key.startswith("miner-drift"):
        return drift_done if good else drift_failure
    if key.startswith("miner-vein"):
        return vein_done if good else vein_failure
    return None


def ranges(nums):
    """57, 58, 69, 70, 71 → «57–58, 69–71»."""
    out = []
    for n in sorted({n for n in nums if isinstance(n, int)}):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else "%d–%d" % (a, b) for a, b in out)


def mined_text(counts, top=4):
    """{code: n} → «руда самородной меди ×170, кварц ×4»: by the game's Russian names, one name summed."""
    import scene
    named = {}
    for code, n in (counts or {}).items():
        if n > 0:
            name = scene.ru_name(code)
            named[name] = named.get(name, 0) + n
    return ", ".join("%s ×%d" % kv for kv in sorted(named.items(), key=lambda kv: -kv[1])[:top])


def trip_text(m, st):
    """The one line of a trip down, said when the miner is up (e413: a line every find and every 8 steps went to every
    neighbour's agent — 20.10 11:37–11:48 seven lines of one stair, at depths 57–73); None when nothing is worth telling."""
    import scene
    d = st.get("descent")
    if not isinstance(d, dict):
        return None
    steps, start = st.get("steps", -1), d.get("from", -1)
    finds = d.get("finds") or []
    parts = []
    if steps > start:
        parts.append(("прокопал ступень %d" % steps if steps == start + 1 else "прокопал ступени %d–%d" % (start + 1, steps))
                     + ", дно y %s" % st.get("feet") + (" (%s)" % rocks_ru([st["rock"]]) if st.get("rock") else ""))
    wall = [f for f in finds if f.get("why") == "ore" and not f.get("side")]
    if wall:
        depths = {f.get("k") for f in wall}
        names = sorted({scene.ru_name(c) for f in wall for c in f.get("ore") or []})
        parts.append("%s в стене на глубин%s %s" % (", ".join(names) or "руда", "е" if len(depths) == 1 else "ах", ranges(depths)))
    node = [f for f in finds if f.get("why") == "node"]
    if node:
        parts.append("щуп показал руду рядом на глубин%s %s" % ("е" if len(node) == 1 else "ах", ranges([f.get("k") for f in node])))
    sides = {"north": "север", "east": "восток", "south": "юг", "west": "запад"}
    gallery = [f for f in finds if f.get("why") == "ore" and f.get("side")]
    if gallery:
        parts.append("руда в штреке: " + ", ".join(sorted({"на %s со ступени %s" % (sides.get(f["side"], f["side"]), f.get("k"))
                                                           for f in gallery})))
    before = d.get("mined") or {}
    got = mined_text({c: n - before.get(c, 0) for c, n in (st.get("mined") or {}).items()})
    if got:
        parts.append("поднял: " + got)
    if not parts:
        return None
    return "Шахта %s, спуск: %s." % (m["id"], "; ".join(parts))


def finish(ctx, rt, m):
    """The stair down to its bottom (or standing for good): the mine closed, the survey on to its next place."""
    st = state(ctx, m)
    p = mw.profile(ctx.data, ctx.id)
    for x in p.get("mines", []):
        if x["id"] == m["id"]:
            x["status"] = st.get("phase")
            x["ended"] = time.time()
    if p.get("active") == m["id"]:
        p["active"] = None
    commission = p.get("commission") or {}
    if commission.get("mine") == m["id"]:
        commission["status"] = "done"
    mw.save_profile(ctx.data, ctx.id, p)
    import minesurvey
    s = minesurvey.state(ctx)
    if s.get("candidate") and not s.get("commissionAt"):
        s.pop("candidate", None)
        minesurvey.next_site(ctx, s, "винтовая шахта %s: %s" % (m["id"], st.get("end") or st.get("phase")))
    import minevillage
    mined = mined_text(st.get("mined")) or "руды не досталось"
    minevillage.news(ctx, ["spiral-end", m["id"]], "Шахта %s закрыта на %d ступенях: %s. Добыто: %s. Лестница остаётся, по ней можно спускаться (маршрут «%s»)." % (
        m["id"], max(0, st.get("steps", -1)), st.get("end") or st.get("phase"), mined, ROUTE % (ctx.id, m["id"])))


# ---- the place of the stair ----

def establish(ctx, rt, s, origin):
    """A place for the stair by the good reading: nine columns of open natural ground, level to a block (the mod checks)."""
    from routine import Deed
    yield Deed("miner-spiral-site", "выбрать место устья винтовой шахты у хорошего замера",
               ["spiral", "act=site", "near=%d,%d,%d" % tuple(int(v) for v in origin), "r=10"],
               ok=r"^spiral ", done=site_done, fail=site_failure)


def site_done(rt, ctx, msg):
    res = parse(msg, "spiral ")
    if not res or res.get("act") != "site":
        return
    import minesurvey
    s = minesurvey.state(ctx)
    cand = (s.get("candidate") or {})
    reading = cand.get("reading") or {}
    p = mw.profile(ctx.data, ctx.id)
    targets = (p.get("survey") or {}).get("targets", minesurvey.DEFAULT_TARGETS)
    good = [r["ore"] for r in minesurvey.qualified(reading, targets)] if reading else []
    wanted = good or list(targets)
    at = res["at"]
    lo, hi = band(wanted, at[1])
    m = {"id": "spiral-%d" % int(time.time()), "kind": "spiral", "at": at, "s0": res.get("s0", 0), "dir": res.get("dir", 1),
         "bottom": lo, "probeFrom": hi, "ore": wanted, "rock": res.get("rock"), "created": time.time(),
         "evidence": "Три настоящие пробы: " + re.sub(r"<[^>]*>", "", reading.get("text", "")),
         "density": cand.get("best")}
    p.setdefault("mines", []).append(m)
    p["active"] = m["id"]
    mw.save_profile(ctx.data, ctx.id, p)
    commission = p.get("commission") or {}
    if commission.get("status") == "active":
        commission["status"] = "mine"
        commission["mine"] = m["id"]
        mw.save_profile(ctx.data, ctx.id, p)


def site_failure(rt, ctx, msg):
    mw.failure(rt, ctx, "Хорошее показание сохранено; места под винтовую шахту рядом нет: %s" % str(msg)[:240])


# ---- the work ----

TURNS = (0, .5, -.5, 1.0, -1.0)


def mouth_walk(ctx, m, st, pos, mouth):
    """To the mine's mouth: near it straight there at its height, farther a leg of 24 m towards it, turned aside a little
    more after each failed one; five failed in a row stop the mine with the reason."""
    from routine import Deed
    fails = st.get("mouthFails", 0)
    far = math.dist([pos[0], pos[-1]], [mouth[0], mouth[-1]])
    if far <= 48 and fails % 2 == 0:
        argv = ["goto", "x=%.2f" % mouth[0], "y=%d" % mouth[1], "z=%.2f" % mouth[2], "near=1.5"]
    else:
        a = math.atan2(mouth[2] - pos[-1], mouth[0] - pos[0]) + TURNS[min(fails, len(TURNS) - 1)]
        leg = min(24, far)
        argv = ["goto", "x=%.2f" % (pos[0] + leg * math.cos(a)), "z=%.2f" % (pos[-1] + leg * math.sin(a)), "near=2"]
    return Deed("miner-spiral-walk-mouth", "дойти до устья шахты", argv, done=mouth_done, fail=mouth_failure, quiet=True)


def mouth_done(rt, ctx, msg):
    m = active(ctx)
    if m and state(ctx, m).get("mouthFails"):
        update(ctx, m, lambda st: st.update(mouthFails=0))


def mouth_failure(rt, ctx, msg):
    m = active(ctx)
    if not m:
        return
    fails = state(ctx, m).get("mouthFails", 0) + 1
    update(ctx, m, lambda st: st.update(mouthFails=fails))
    if fails >= 5:
        mw.failure(rt, ctx, "не могу дойти до устья шахты %s (%d попыток с разных сторон): %s" % (m["id"], fails, str(msg)[:200]))


def plan(ctx, rt, m):
    """The next deed of a spiral mine (the surface needs — food, stores, torches, tools — are minework.plan's)."""
    from routine import Deed
    st = state(ctx, m)
    phase = st.get("phase", "descend")
    if phase in ("done", "blocked"):
        return
    pos = ctx.pos()
    mouth = stand(m, 0)
    if pos and not underground(ctx, m) and math.dist([pos[0], pos[-1]], [mouth[0], mouth[-1]]) > 6:
        # From the village (or anywhere up on the land) to the mouth first, as to any far place: legs, turned aside after
        # a failed one (19.10: the stair's own walk from 640 m off went for the 5th step under ground and the mine stood).
        yield mouth_walk(ctx, m, st, pos, mouth)
        return
    if phase == "locate":
        d = next((d for d in st.get("drifts", []) if not d.get("done")), None)
        if d is None:
            # No gallery found the ore: it lies deeper (or the probe saw only the edge of a disc) — on down.
            update(ctx, m, lambda s: s.update(phase="descend", hit=None, drifts=[]))
            return
        where = ["from=%d,%d,%d" % tuple(d["from"])] if d.get("from") else ["k=%d" % d["k"]]
        kind = {-1: "уклон вниз", 1: "подъём вверх"}.get(d.get("slope", 0), "штрек")
        yield Deed("miner-drift-" + d["tag"], "%s на %s искать руду по щупу" % (kind, d["side"]),
                   ["drift"] + geom(m) + where + ["side=" + d["side"], "slope=%d" % d.get("slope", 0), "len=%d" % d["len"],
                                                  "probe=%d" % d.get("probe", 5), "ore=" + ores(m), "tag=" + d["tag"]],
                   ok=r"^drift ", done=drift_done, fail=drift_failure)
        return
    if phase == "vein":
        work = st.get("work") or {}
        where = work.get("pos")
        if where and pos and math.dist(pos, where) > 3:
            k = work.get("k") or 0
            if abs(pos[1] - (m["at"][1] - k)) > .7:
                # Back from the surface (or another level): down the stair to the level of the work, then along to it.
                yield Deed("miner-spiral-down", "спуститься по лестнице к выработке (ступень %d)" % k,
                           ["spiral", "act=down"] + geom(m) + ["k=%d" % k], ok=r"^spiral ", done=walk_done, fail=mw.failure)
                return
            yield Deed("miner-spiral-walk", "пройти к забою", ["goto", "x=%.2f" % where[0], "y=%.2f" % where[1], "z=%.2f" % where[2], "near=0.8"],
                       done=walk_done, fail=lambda r, c, msg: vein_failure(r, c, msg))
            return
        yield Deed("miner-vein", "выбрать видимую руду с подбором всего выпавшего",
                   ["vein", "what=" + ores(m), "r=8", "n=64"] + geom(m) + vein_down(work, pos), ok=r"^vein ", done=vein_done,
                   fail=vein_failure)
        return
    if st.get("stairOre"):
        yield from swap(ctx, rt, m, st)
        return
    hole = st.get("hollow") if not st.get("hollowTried") else None
    material = filler(ctx) if hole else None
    if hole and material:
        # The hollow beside the bottom step floored before the dig walks onto it (№25, see HOLLOW_AT): from the step two
        # above it, as a player would.
        if not pos or math.dist(pos, [hole[0] + .5, hole[1] + .5, hole[2] + .5]) > HOLLOW_REACH:
            k = max(0, min(int(st.get("steps", -1)), m["at"][1] - 1 - hole[1] - 2))
            yield Deed("miner-spiral-down", "спуститься по лестнице к дыре в пещеру (ступень %d)" % k,
                       ["spiral", "act=down"] + geom(m) + ["k=%d" % k], ok=r"^spiral ", done=walk_done,
                       fail=lambda r, c, msg: hollow_failure(r, c, msg))
            return
        yield Deed("miner-hollow-fill", "заложить дыру в пещеру у дна лестницы (%d %d %d): %s — иначе на нижнюю ступень не "
                   "встать, край обрыва" % (tuple(hole) + (material,)),
                   ["build", "what=" + material, "cells=" + json.dumps([hole])], ok=r"^placed [1-9]", done=hollow_filled,
                   fail=hollow_failure)
        return
    args = ["spiral", "act=dig"] + geom(m) + ["bottom=%d" % m.get("bottom", 10), "n=%d" % STEPS, "probe=%d" % PROBE,
                                              "probeFrom=%d" % m.get("probeFrom", m["at"][1]), "ore=" + ores(m)]
    if st.get("lastProbe") is not None:
        args.append("lastProbe=%d" % st["lastProbe"])
    if hosts(m.get("ore")):
        args.append("hostRocks=" + ",".join(hosts(m.get("ore"))))
    yield Deed("miner-spiral-dig", "копать винтовую лестницу вниз (сейчас %d ступеней)" % max(0, st.get("steps", -1)), args,
               ok=r"^spiral ", done=dig_done, fail=dig_failure)


def hollow_filled(rt, ctx, msg):
    m = active(ctx)
    if m:
        def fn(st):
            st["filled"] = st.get("filled", 0) + 1
            st["walkStops"] = 0             # (the edge that stopped the walks is floored: the dig goes again)
            for k in ("hollow", "hollowFails"):
                st.pop(k, None)
        update(ctx, m, fn)
    for k in ("mine-return", "mine-blocked"):
        rt.set_flag(k, None)


def hollow_failure(rt, ctx, msg):
    """Taken already (by what slid in, or the walk's edge was another): no hole there — the dig goes and says its own;
    not placed twice — the dig as before (its walk stops count)."""
    m = active(ctx)
    if not m:
        return

    def fn(st):
        st["hollowFails"] = st.get("hollowFails", 0) + 1
        if "is taken by" in str(msg) or "there already" in str(msg) or st["hollowFails"] >= 2:
            st["hollowTried"] = True
            st.pop("hollow", None)
    update(ctx, m, fn)


def swap_stand(m, cell):
    """The step to stand on to take a cell of the stair: beside the pillar at its level; for a step's floor, the step
    above it (never on the floor being taken)."""
    if cell[0] == m["at"][0] and cell[2] == m["at"][2]:
        return m["at"][1] - cell[1]
    return m["at"][1] - 1 - cell[1] - 1


def drop_swap(ctx, m, why):
    """The first kept cell left in the stair, said why (it stays copper: never a hole for a block not put back)."""
    def fn(st):
        cells = st.get("stairOre") or []
        if cells:
            st.setdefault("stairOreLeft", []).append({"pos": cells[0], "why": str(why)[:200], "at": time.time()})
            st["stairOre"] = cells[1:]
        st.pop("swapDug", None)
        st.pop("fillFails", None)
    update(ctx, m, fn)


def swap(ctx, rt, m, st):
    """The ore that holds the stair up taken with a ground block put back at once (20.10: «медь с опоры лестницы
    стоит добыть, но вместо неё устанавливать блоки типа земли, по которым можно будет забираться; но если лёгких блоков
    нет, не ломать блоки лестницы, а сломать их, взяв блоки для переустановки»)."""
    from routine import Deed
    cell = st["stairOre"][0]
    dug = st.get("swapDug") == cell
    material = next((code for code, n in ctx.bag() if re.match(FILL, code)), None)
    if not material:
        if dug:
            mw.failure(rt, ctx, "в лестнице дыра на месте выбитой меди %d %d %d: нечем заложить" % tuple(cell))
            return
        # Nothing to put back in the bag: up for it first (packed dirt or soil from the stores), the stair left whole.
        rt.set_flag("mine-need-stairfill", time.time())
        rt.set_flag("mine-return", True)
        return
    k = swap_stand(m, cell)
    if not 0 <= k <= st.get("steps", -1):
        drop_swap(ctx, m, "не с чего встать: ступени %d нет" % k)
        return
    if math.dist(ctx.pos(), stand(m, k)) > .8:
        yield Deed("miner-stairore-walk", "встать на ступень %d у меди в опоре лестницы" % k,
                   ["spiral", "act=down"] + geom(m) + ["k=%d" % k], ok=r"^spiral ", done=walk_done,
                   fail=lambda r, c, msg: mw.failure(r, c, "в лестнице дыра на месте выбитой меди %d %d %d: не дойти (%s)"
                                                     % (tuple(cell) + (str(msg)[:160],))) if dug else drop_swap(c, m, msg))
        return
    if not dug:
        yield Deed("miner-stairore-dig", "выбить медь из опоры лестницы (%s на замену в сумке)" % material,
                   ["minestep", "pos=" + json.dumps(cell)], ok=r"^minestep (mined|already clear)",
                   done=lambda r, c, msg: update(c, m, lambda s: s.update(swapDug=cell)), fail=swap_dig_failure)
        return
    yield Deed("miner-stairore-fill", "заложить место выбитой меди: %s" % material,
               ["build", "what=" + material, "cells=" + json.dumps([cell])], ok=r"^placed [1-9]", done=swap_filled,
               fail=swap_fill_failure)


def swap_dig_failure(rt, ctx, msg):
    m = active(ctx)
    if not m:
        return
    if "free slots" in str(msg) or "bag" in str(msg):
        rt.set_flag("mine-return", True)        # the bag full: up with it, the cell kept for the way back
        return
    drop_swap(ctx, m, msg)


def swap_filled(rt, ctx, msg):
    m = active(ctx)
    if m:
        def fn(st):
            st["stairOre"] = (st.get("stairOre") or [])[1:]
            st["stairFilled"] = st.get("stairFilled", 0) + 1
            st.pop("swapDug", None)
            st.pop("fillFails", None)
        update(ctx, m, fn)


def swap_fill_failure(rt, ctx, msg):
    m = active(ctx)
    if not m:
        return
    taken = re.search(r"is taken by ((soil|gravel|sand|rock|cobblestone|packeddirt|forestfloor|clay)[-\w]*)", str(msg))
    if taken:
        # Filled already, by what slid into it (20.10 11:55 Нарам: the floor of step 52 taken, gravel-peridotite slid in
        # from the wall — a block to stand on all the same): the stair is whole.
        swap_filled(rt, ctx, msg)
        return
    st = state(ctx, m)
    if st.get("fillFails", 0) >= 1:
        cell = st.get("swapDug") or [0, 0, 0]
        mw.failure(rt, ctx, "в лестнице дыра на месте выбитой меди %d %d %d: не заложить (%s)" % (tuple(cell) + (str(msg)[:160],)))
        return
    update(ctx, m, lambda s: s.update(fillFails=s.get("fillFails", 0) + 1))


def retreat(ctx, m):
    """Up the stair with what was dug (evening, a full bag, hunger, a stop)."""
    from routine import Deed
    return Deed("miner-spiral-up", "подняться по винтовой лестнице наверх", ["spiral", "act=up"] + geom(m),
                ok=r"^spiral ", done=up_done, fail=up_failure, night=True, quiet=True)


def summary(ctx, m):
    st = state(ctx, m)
    mined = ", ".join("%s ×%d" % (k, v) for k, v in sorted(st.get("mined", {}).items(), key=lambda kv: -kv[1])[:6]) or "пока ничего"
    hit = st.get("hit") or {}
    return ("Винтовая шахта %s у %s: %d ступеней, дно y %s; этап %s; проб узла %d%s; добыто: %s; подъёмов с грузом %d%s" % (
        m["id"], "%d %d %d" % tuple(m["at"]), max(0, st.get("steps", -1)), st.get("feet", m["at"][1]), st.get("phase", "descend"),
        len(st.get("probes", [])), ("; щуп нашёл руду на y %s" % hit.get("y")) if hit else "", mined, st.get("trips", 0),
        ("; " + st["end"]) if st.get("end") else "")) + rock_words(m, st)


def rock_words(m, st):
    """«; на дне аргиллит — касситерит в нём не лежит (только андезит, гранит…): лестница глубже, до такой породы; щуп — в
    ней» (30.10 Железный Брод №20); «» when the rock is not known yet."""
    rock = st.get("rock")
    host = hosts(m.get("ore"))
    if not rock or not host:
        return ""
    if rock in host:
        return "; на дне %s — в такой породе руда бывает, щуп в стене через каждые %d ступеней" % (rocks_ru([rock]), PROBE)
    return "; на дне %s — %s в нём не лежит (только %s): лестница идёт глубже, до такой породы, щуп — в ней" % (
        rocks_ru([rock]), ores_ru(m.get("ore")), rocks_ru(host))


def ores_ru(ores):
    import scene
    out = []
    for o in ores or []:
        try:
            name = scene._from_lang("ore-poor-%s-granite" % o, None) or o
        except Exception:      # noqa: BLE001
            name = o
        out.append(re.sub(r"^(бедная|бедный|бедное)\s+", "", name.lower()))
    return ", ".join(dict.fromkeys(out)) or "руда"
