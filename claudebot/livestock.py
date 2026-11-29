"""Livestock as players get it (02.11, the player «голод как у игрока», docs/food-survival.md §4, §7): a pit two blocks
deep with a trough of bait at its bottom by the animals' ground — a pig, a hen, a hare after the food drops in and cannot
climb out (pigs go into no basket trap at all); the pit is then their pen: the trough kept fed, a hen box set in it for
the hens, the eggs taken (none of that was done before: eggs on the ground are gone in 72 game hours); the hares and the
pen's surplus are meat. And a wattle fence round a garden that hares come to (they eat the crops).

The mod's orders (src/Livestock.cs): `pittrap`, `pittraps`, `eggs`; `feed` (Feeding.cs), `hunt animal=` (Hunting.cs),
`animals` (Trapping.cs). The creatures move only while a resident is about the pit (the mod keeps them awake there, as a
player at home would).

plan(ctx, rt) — the deeds of the occupation «скот» and of the steward's husbandry, the most needed first.
"""
import jsonio
import math
import os
import re
import time

DEPTH = {"pig": 2, "chicken": 2, "hare": 2, "sheep": 3, "goat": 4}     # their stepHeight: 1.13, 1.13, 1.13, 2.13, 3.13
KEEP = ("pig", "chicken")       # kept in the pit as in a pen (they breed there); the rest caught are meat
BAIT = {"chicken": r"^grain-(?!rice)", "hare": r"^vegetable-(?!parsnip)",
        "pig": r"^(grain-(?!rice)|vegetable-(?!parsnip))", "sheep": r"^(grain-(?!rice)|vegetable-(?!parsnip))",
        "goat": r"^vegetable-(?!parsnip)"}
BAIT_STORE = {"chicken": ("grain",), "hare": ("vegetable",), "pig": ("grain", "vegetable"), "sheep": ("grain", "vegetable"),
              "goat": ("vegetable",)}
WANT = ("pig", "chicken", "hare")   # what a pit is dug for (sheep and goats: deeper pits, later)
KIND_RU = {"pig": "кабан", "chicken": "курица", "hare": "заяц", "sheep": "муфлон", "goat": "козёл"}
SEEN = re.compile(r"((pig|chicken|hare|sheep|goat)-[\w-]+) x(\d+) \(nearest (\d+) m at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
PIT_LINE = re.compile(r"(-?\d+) (-?\d+) (-?\d+) \((\d) deep, (\d+) cells, by ([^)]+)\): ([^;|]*)((?:;[^|]*)?)")
IN_IT = re.compile(r"#(\d+) ([a-z]+)-([\w-]+) \(generation (\d+)\)")
TROUGH = re.compile(r"trough ([\w-]+) (\d+)/(\d+)")
NEST_IN = re.compile(r"hen box at (-?\d+) (-?\d+) (-?\d+) with (\d+) eggs")
OPEN = re.compile(r"its wall is open at (-?\d+) (-?\d+) (-?\d+)")
SOIL_RX = r"^(soil-|packeddirt|cobblestone-)"     # a block that mends a pit's wall

TROUGH_RX = {"small": r"^trough-[a-z]+-small-", "large": r"^trough-[a-z]+-large-"}
TROUGH_CODE = {"small": "trough-genericwood-small-ns", "large": "trough-genericwood-large-head-north"}
TROUGH_PLANKS = {"small": 4, "large": 5}
LOOK_EVERY = 1800           # the animals round about looked at again after this (real seconds)
PITS_EVERY = 900            # own pits looked over again after this
EGGS_EVERY = 2400           # the village's hen boxes looked into again after this
FENCE_EVERY = 7200          # a garden's hares looked for again after this
PIT_AWAY = 24               # a pit not nearer than this to the village's centre, its fire, a home, the garden
PITS_MOST = 2               # own pits at most
PEN_MOST = 4                # creatures in one pit (2 × 2): more — one is meat
LOW = 3                     # portions in a pit's trough under this: fed
FEED_N = 6                  # portions given at a time


def _deed(*a, **k):
    import routine
    return routine.Deed(*a, **k)


class Cannot(Exception):
    """Nothing can be done for the livestock now: its words why."""


class Waiting(Exception):
    """All is set and fed: the pits wait for the animals (its words say what stands where)."""


# ---- what was seen, in the routine's flags ----

def seen_animals(msg):
    """[(kind, code, n, dist, [x, y, z])] of an `animals` answer, the kinds a pit takes."""
    out = []
    for m in SEEN.finditer(msg or ""):
        out.append((m.group(2), m.group(1), int(m.group(3)), int(m.group(4)),
                    [int(math.floor(float(m.group(5)))), int(math.floor(float(m.group(6)))), int(math.floor(float(m.group(7))))]))
    return out


def parse_pits(msg):
    """The pits of a `pittraps` answer: [{at, depth, cells, by, trough: (code, n, max) | None, beasts: [(id, kind, rest,
    gen)], nests: [([x, y, z], eggs)]}]."""
    out = []
    for part in (msg or "").split(" | "):
        m = PIT_LINE.search(part)
        if not m:
            continue
        tr = TROUGH.search(m.group(7) or "")
        out.append({"at": [int(m.group(1)), int(m.group(2)), int(m.group(3))], "depth": int(m.group(4)),
                    "cells": int(m.group(5)), "by": m.group(6),
                    "trough": (tr.group(1), int(tr.group(2)), int(tr.group(3))) if tr else None,
                    "beasts": [(int(b.group(1)), b.group(2), b.group(3), int(b.group(4))) for b in IN_IT.finditer(part)],
                    "nests": [([int(n.group(1)), int(n.group(2)), int(n.group(3))], int(n.group(4))) for n in NEST_IN.finditer(part)],
                    "open": [int(v) for v in OPEN.search(part).groups()] if OPEN.search(part) else None})
    return out


def _flag_fresh(rt, key, every):
    v = rt.flag(key)
    return isinstance(v, dict) and time.time() - float(v.get("t") or 0) < every


# ---- where a pit goes ----

def _keep_off(ctx):
    """Places a pit keeps PIT_AWAY from: the village's centre, its fire, the residents' homes, the garden's corners."""
    pts = []
    c = ctx.center()
    if c:
        pts.append([c[0], c[-1]])
    fire = ctx.done("campfire")
    if isinstance(fire, list) and len(fire) >= 2:
        pts.append([fire[0], fire[-1]])
    for r in ctx.residents():
        h = ctx.home(r)
        if isinstance(h, dict):
            h = h.get("at")
        if isinstance(h, list) and len(h) >= 2:
            pts.append([h[0], h[-1]])
    g = ctx.done("garden")
    if isinstance(g, list) and len(g) == 4:
        pts += [[g[0], g[1]], [g[2], g[3]], [(g[0] + g[2]) / 2.0, (g[1] + g[3]) / 2.0]]
    return pts


def pit_spot(ctx, at):
    """Where to dig for animals seen at `at` [x, y, z]: there, or pushed straight out from the village's centre till it is
    PIT_AWAY from everything the residents walk to (a pit by a path catches people, not pigs)."""
    pts = _keep_off(ctx)
    c = ctx.center() or at
    x, z = float(at[0]), float(at[-1])
    dx, dz = x - c[0], z - c[-1]
    d = math.hypot(dx, dz) or 1.0
    ux, uz = dx / d, dz / d
    for _ in range(40):
        if all(math.dist([x, z], p) >= PIT_AWAY for p in pts):
            return [int(round(x)), int(at[1]), int(round(z))]
        x, z = x + ux * 2, z + uz * 2
    return None


# ---- the deeds ----

def _bait_deed(ctx, kind, label):
    """Bait for that kind into the bag from the village's stores; None when there is none to take."""
    import routine
    for item in BAIT_STORE.get(kind, ("grain",)):
        d = routine.from_store(ctx, item, 8)
        if d is not None:
            return d
    return None


def _bait_of(ctx, kind):
    code, n = ctx.best(BAIT.get(kind, BAIT["pig"]))
    return code if n else None


def trough_size(kind):
    """The game's small trough is not for pigs, sheep, goats (trough-small.json unsuitableFor), the large one not for
    chickens and hares (03.11 stand: pigs 6 m from a small trough with grain never came to it)."""
    return "large" if kind in ("pig", "sheep", "goat") else "small"


def _trough_deed(ctx, size):
    """The trough made (small 4 planks, large 5), the planks taken from the stores first; None: nothing to make it of."""
    import routine
    n = TROUGH_PLANKS[size]
    if ctx.count(r"^plank-") >= n:
        return _deed("stock-trough", "сколотить корыто (%d досок) для ямы-ловушки" % n, ["craft", "what=" + TROUGH_CODE[size], "n=1"],
                     ok=r"crafted [1-9]|made [1-9]")
    return routine.from_store(ctx, "plank", n)


def pits_look(rt):
    return [p for p in ((rt.flag("pits") or {}).get("list") or [])]


def ledger_pits(ctx):
    """The pits the mod has on its ledger for this bot (claudebots/pittraps.json, Livestock.cs PitsLoad: every pit a
    `pittrap` dug, whoever ordered it — the routine or the agent), as [[x, y, z]]; None when the ledger cannot be read
    (no data path, a broken file): then the look decides as before.

    11.11 «Проба» e5: Василиса and Лука had never dug a pit, and the routine sent `pittraps` every 15 min all evening —
    «no pit traps of mine within 160 m» each time, a loop in the overseer's report. No pit on the ledger, nothing to look
    over: the look waits till one is dug (the ledger then has it)."""
    data = getattr(ctx, "data", None)
    if not isinstance(data, str) or not data:
        return None
    path = os.path.join(data, "claudebots", "pittraps.json")
    if not os.path.exists(path):
        return []
    rows = jsonio.read(path, None, kind=dict)
    if rows is None:
        return None
    me = getattr(ctx, "id", None)
    out = []
    for key, row in rows.items():
        if isinstance(row, dict) and str(row.get("bot")) == str(me):
            try:
                out.append([int(v) for v in str(key).split(",")[:3]])
            except ValueError:
                continue
    return out


def _pits_deed(ctx, rt):
    def looked(r, c, msg):
        r.set_flag("pits", {"t": time.time(), "list": parse_pits(msg)})

    def none(r, c, msg):
        r.set_flag("pits", {"t": time.time(), "list": []})
    return _deed("stock-pits", "осмотреть свои ямы-ловушки", ["pittraps", "r=160"], ok=r"pit traps:", done=looked, fail=none,
                 fine=r"no pit traps", quiet=True)


def _look_deed(ctx, rt):
    def seen(r, c, msg):
        r.set_flag("stock-seen", {"t": time.time(), "list": seen_animals(msg)})

    def none(r, c, msg):
        r.set_flag("stock-seen", {"t": time.time(), "list": []})
    return _deed("stock-look", "посмотреть, какая живность водится вокруг", ["animals", "r=96"], done=seen, fail=none,
                 fine=r"no animals", quiet=True)


def pen_deeds(ctx, rt, pit):
    """One pit's care: its wall mended where it is open, meat out of it, a hen box for its hens, its eggs, its trough fed."""
    at = pit["at"]
    # Three words, not one: ctl splits each word at its first «=», so «x=1 y=2 z=3» as one made x="1 y=2 z=3" and the mod
    # answered «where? give x,z» (13.11 «Проба» e60: stock-bait ×4, Лука and Ярополк)
    pos = ["x=%d" % at[0], "y=%d" % at[1], "z=%d" % at[2]]
    beasts = pit["beasts"]
    # A beast the pit does not hold — it climbs higher than the pit is deep (a sheep's step 2.1, a goat's 3.1: DEPTH) — is not
    # caught: it walks out, and a wild one runs at whoever comes to the rim (e186, 17.11 «Проба»: a bighorn ewe came to the
    # grain in the hens' pit two deep; «stock-meat» sent Евдокия with a knife to slaughter it, and it killed her twice in a
    # minute). The pit is left alone — no bait, no slaughter, no eggs — till it has gone; the mod keeps the others off it.
    if any(DEPTH.get(b[1], 2) > int(pit.get("depth") or 2) for b in beasts):
        return
    hole = pit.get("open")
    if hole:
        block, _ = ctx.best(SOIL_RX)
        if block:
            yield _deed("stock-wall", "заложить дыру в стене ямы-ловушки (%d %d %d)" % tuple(hole),
                        ["build", "what=" + block, "cells=[[%d,%d,%d]]" % tuple(hole)], ok=r"placed 1",
                        done=lambda r, c, msg: r.set_flag("pits", None))
            return
    kinds = [b[1] for b in beasts]
    # Caught for the pot: what is not kept, and the pen's surplus (a male first, the young last).
    meat = [b for b in beasts if b[1] not in KEEP]
    if not meat and len(beasts) > PEN_MOST:
        kept = sorted(beasts, key=lambda b: ("-male" not in "-" + b[2], "baby" in b[2] or "piglet" in b[2] or "poult" in b[2]))
        meat = kept[:1]
    if meat and ctx.has("knife"):
        b = meat[0]
        yield _deed("stock-meat", "забить пойманного в яме: %s" % KIND_RU.get(b[1], b[1]), ["hunt", "animal=%d" % b[0]],
                    ok=r"hunted|butcher", done=lambda r, c, msg: r.set_flag("pits", None))
        return
    nests = pit["nests"]
    if "chicken" in kinds and not nests:
        if ctx.count(r"^henbox"):
            yield _deed("stock-nest", "поставить гнездо курам в яме", ["pittrap"] + pos + ["put=henbox"], ok=r"^put ",
                        done=lambda r, c, msg: r.set_flag("pits", None))
            return
        if ctx.count(r"^plank-") >= 5 and ctx.count(r"^drygrass$") >= 1:
            yield _deed("stock-nest-make", "сколотить гнездо для кур (5 досок, сухая трава)", ["craft", "what=henbox", "n=1"],
                        ok=r"crafted [1-9]|made [1-9]")
            return
        import routine
        d = routine.from_store(ctx, "plank", 5) if ctx.count(r"^plank-") < 5 else routine.from_store(ctx, "drygrass", 1)
        if d is not None:
            yield d
            return
    for n_at, eggs in nests:
        if eggs > 0:
            yield _deed("stock-eggs-pit", "собрать яйца в яме", ["eggs", "x=%d" % n_at[0], "y=%d" % n_at[1], "z=%d" % n_at[2], "r=4"],
                        ok=r"took [1-9]", fine=r"no eggs taken", done=lambda r, c, msg: r.set_flag("pits", None))
            return
    tr = pit["trough"]
    if tr is None or tr[1] < LOW:
        kind = next((k for k in kinds if k in BAIT), None) or (rt.flag("pit-for") or {}).get("%d,%d,%d" % tuple(at)) or "pig"
        if tr is not None and tr[1] > 0:            # a trough takes only more of what it holds
            bait = tr[0] if ctx.count(r"^" + re.escape(tr[0]) + "$") else None
        else:
            bait = _bait_of(ctx, kind)
        if bait:
            yield _deed("stock-bait", "насыпать корм в корыто ямы (%s)" % bait, ["feed"] + pos + ["what=" + bait, "n=%d" % FEED_N],
                        ok=r"fed:", done=lambda r, c, msg: r.set_flag("pits", None))
            return
        d = _bait_deed(ctx, kind, "корм для ямы")
        if d is not None:
            yield d


def fence_deed(ctx, rt):
    """A wattle fence ordered round the village's garden when hares are about it and it has none (they eat the crops;
    a fence of 1.5 keeps hares and pigs out — food-survival §6)."""
    g = ctx.done("garden")
    if not (isinstance(g, list) and len(g) == 4) or not ctx.v:
        return None
    for p in ctx.view.get("projects") or []:
        if p.get("kind") == "pen" and p.get("state") != "dropped" and re.search(r"огород", p.get("title") or "", re.I):
            return None                     # a garden with a fence (the steward's), or one ordered
    if _flag_fresh(rt, "garden-hares", FENCE_EVERY):
        hares = (rt.flag("garden-hares") or {}).get("n") or 0
        if not hares:
            return None
        x1, z1, x2, z2 = min(g[0], g[2]), min(g[1], g[3]), max(g[0], g[2]), max(g[1], g[3])
        cx, cz = (x1 + x2) // 2, (z1 + z2) // 2
        import village
        return _deed("stock-fence", "заказать плетень вокруг огорода — у грядок зайцы", fn=lambda c: village.project_add(
            c.data, c.vid, c.id, "pen", "Плетень вокруг огорода", why="зайцы у грядок — съедят посевы", prio=2,
            near=[cx, cz], size=[x2 - x1 + 3, z2 - z1 + 3], fill=["грядки"], who=c.name(c.id), material="wattle",
            around=[x1, z1, x2, z2]), quiet=True)
    cx, cz = (g[0] + g[2]) // 2, (g[1] + g[3]) // 2

    def looked(r, c, msg):
        n = sum(a[2] for a in seen_animals(msg) if a[0] in ("hare", "pig") and a[3] <= 32)
        r.set_flag("garden-hares", {"t": time.time(), "n": n})
    return _deed("stock-garden-look", "посмотреть, нет ли зайцев у огорода", ["animals", "x=%d" % cx, "z=%d" % cz, "r=32"],
                 done=looked, fail=lambda r, c, msg: r.set_flag("garden-hares", {"t": time.time(), "n": 0}),
                 fine=r"no animals", quiet=True)


HENS_NEAR = 32              # a hen box or hens seen this near the village's centre (as far as `eggs r=32` looks): the eggs are looked for


def hens_known(ctx, rt, c):
    """Whether a hen box or hens are known near the village's centre c — from the resident's memory of what it saw
    (brain/seen.json: a hen box, a hen, a chick), the nests the mod keeps (claudebots/nests.json), the animals it looked at
    (the `stock-seen` flag). A player goes to look for eggs only where there is a henhouse
    or hens about (16.11 «Проба», e145: four of Зарево's residents, `eggs r=32` «no hen box and no eggs on the ground
    within 32 m» — the deed ran in a village that never had a hen box)."""
    cx, cz = c[0], c[-1]
    for a in (rt.flag("stock-seen") or {}).get("list") or []:
        if a[0] == "chicken" and math.hypot(a[4][0] - cx, a[4][-1] - cz) <= HENS_NEAR:
            return True
    data = getattr(ctx, "data", None)
    if not isinstance(data, str) or not data:
        return True                         # no way to look at the memory: as before
    try:
        rows = jsonio.read(os.path.join(data, "claudebots", "nests.json"))
        for key in rows if isinstance(rows, dict) else []:
            xyz = [int(v) for v in str(key).split(",")[:3]]
            if math.hypot(xyz[0] - cx, xyz[-1] - cz) <= HENS_NEAR:
                return True
    except (OSError, ValueError, IndexError, TypeError):
        pass
    try:
        recs = (jsonio.read(os.path.join(data, "claudebots", str(getattr(ctx, "id", "")), "brain", "seen.json")) or {}).get("recs") or []
        for r in recs:
            if not isinstance(r, dict) or not re.match(r"^(henbox|chicken-|chick|egg-)", str(r.get("s") or "")):
                continue
            p = r.get("p") or []
            if len(p) >= 3 and math.hypot(p[0] - cx, p[-1] - cz) <= HENS_NEAR:
                return True
    except (OSError, ValueError, IndexError, TypeError, AttributeError):
        pass
    return False


def plan(ctx, rt):
    """The livestock's deeds, the most needed first; Cannot with the words why when there is nothing to be done."""
    if not _flag_fresh(rt, "pits", PITS_EVERY):
        if ledger_pits(ctx) == []:
            # None of mine on the mod's ledger: nothing to look over (e5) — known at once, no order to the body.
            rt.set_flag("pits", {"t": time.time(), "list": [], "ledger": True})
        else:
            yield _pits_deed(ctx, rt)
            return
    pits = pits_look(rt)
    for pit in pits:
        any_ = False
        for d in pen_deeds(ctx, rt, pit):
            any_ = True
            yield d
        if any_:
            return
    # The village's hen boxes (a coop's), their eggs.
    if ctx.center() and not _flag_fresh(rt, "eggs-at", EGGS_EVERY) and hens_known(ctx, rt, ctx.center()):
        c = ctx.center()
        yield _deed("stock-eggs", "собрать яйца в гнёздах деревни", ["eggs", "x=%d" % c[0], "z=%d" % c[-1], "r=32"], ok=r"took [1-9]",
                    fine=r"no eggs taken|no hen box", done=lambda r, c2, msg: r.set_flag("eggs-at", {"t": time.time()}),
                    fail=lambda r, c2, msg: r.set_flag("eggs-at", {"t": time.time()}), quiet=True)
        return
    d = fence_deed(ctx, rt)
    if d is not None:
        yield d
        return
    if len(pits) >= PITS_MOST:
        raise Waiting(words(ctx, rt) + " — корм есть, ждут зверя")
    if not _flag_fresh(rt, "stock-seen", LOOK_EVERY):
        yield _look_deed(ctx, rt)
        return
    seen = [a for a in (rt.flag("stock-seen") or {}).get("list") or [] if a[0] in WANT]
    if not seen:
        raise Cannot("ни кабанов, ни кур, ни зайцев в 96 м не видно — яму-ловушку копают у их троп (разведка, охота дальше)")
    seen.sort(key=lambda a: (a[0] not in KEEP, a[3]))
    kind, code, n, dist, at = seen[0]
    size = trough_size(kind)
    if not ctx.count(TROUGH_RX[size]):
        d = _trough_deed(ctx, size)
        if d is None:
            raise Cannot("на яму-ловушку нужно %s корыто (%d досок), досок нет ни в сумке, ни на складе"
                         % ("большое" if size == "large" else "малое", TROUGH_PLANKS[size]))
        yield d
        return
    if not _bait_of(ctx, kind):
        d = _bait_deed(ctx, kind, "приманка для ямы")
        if d is None:
            raise Cannot("приманки нет (%s: %s) — ни в сумке, ни на складе" % (KIND_RU.get(kind, kind),
                                                                       "зерно" if kind == "chicken" else "овощи" if kind == "hare" else "зерно или овощи"))
        yield d
        return
    spot = pit_spot(ctx, at)
    if spot is None:
        raise Cannot("звери ходят у самых домов — яму там не копают (поймает людей)")

    def dug(r, c, msg, kind=kind):
        m = re.search(r"at (-?\d+) (-?\d+) (-?\d+) in it", msg or "")
        if m:
            f = dict(r.flag("pit-for") or {})
            f["%s,%s,%s" % m.groups()] = kind
            r.set_flag("pit-for", f)
        r.set_flag("pits", None)
    yield _deed("stock-pit", "выкопать яму-ловушку с корытом (%s у %d %d)" % (KIND_RU.get(kind, kind), at[0], at[2]),
                ["pittrap", "x=%d" % spot[0], "z=%d" % spot[2], "r=8", "depth=%d" % DEPTH.get(kind, 2), "trough=" + size],
                ok=r"dug a pit trap",
                done=dug, fail=lambda r, c, msg: r.set_flag("stock-seen", None))


def food_deeds(ctx, rt):
    """The livestock's deeds for the village's food list (villagefood.winter_deeds, пакет 3 eng-golod-zima): plan()
    without its words — nothing when there is nothing to do."""
    try:
        yield from plan(ctx, rt)
    except (Cannot, Waiting):
        return


def words(ctx, rt):
    """A line of the livestock for the resident's «Сейчас»: its pits, who sits in them."""
    pits = pits_look(rt)
    if not pits:
        return ""
    parts = []
    for p in pits:
        who = ", ".join(KIND_RU.get(b[1], b[1]) for b in p["beasts"]) or "пусто"
        tr = p["trough"]
        parts.append("%d %d %d — %s, корыто %s" % (p["at"][0], p["at"][1], p["at"][2], who, "%d/%d" % tr[1:] if tr else "пусто"))
    return "Ямы-ловушки: " + "; ".join(parts)
