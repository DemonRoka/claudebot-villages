"""Fishing for food (19.10, Смоляной Бор: the reeds round the village dug out, the hunt not always lucky): a pond the game
keeps fish in found and remembered for the village, a pole of sticks and rope (rope of cattail tops), worms rubbed out
of fertile ground with a worm grunter for bait, and the catch on the pond's bank. The mod's orders do the work as a
player does it (Fishing.cs `fishspot`/`fish`, Worms.cs `worms`); this only decides what comes next.

The game (EntityBobber): fish only in water of 100 blocks or more, bites the rarer the smaller the water; with no bait
only a few kinds bite (chub, alewife, crappie), the rest take a worm or meat. The pond by Смоляной Бор's square is 86
blocks — no fish in it; the one 50 m west holds some 800 (19.10 19:41: two casts on meat, a perch and a crappie).

Remembered in claudebots/fishspots.json: {"<vid>": {"good": [{"water", "bank", "pond", "at"}], "small": [[x, y, z,
pond]], "probe": k}} — what one resident found serves all.
"""
import json
import math
import os
import re
import time

import ctl
import jsonio

POND_MIN = 100              # the game's least water a fish lives in (EntityBobber.getRandomFishEntityProperties)
NEAR = 320                  # a pond this far from the village's centre is the village's (25.10 Железный Брод: the near
                            # lakes fished out, untouched ones 256 and 282 m off)
PROBE_RINGS = (48, 96, 144, 200, 256, 300)  # where water is looked for round the centre, eight ways each
FISHED_DAYS = 14            # game days till a fished-out stretch has fish again (ModSystemFishDepletion.RestoreFishAfterDays)
NOFISH_DAYS = 3650          # «no fish live here»: the game's fish map keeps none in that place (EntityBobber) — not coming back
GAME_DAY_SEC = 2880         # real seconds of a game day, when the calendar is not to be read (48 min)
NOFISH = r"no fish live (here|in this water) at all"
FISHED = r"fished out here"
SAME_WATER = 20             # water found this near a known pond is that pond
POLE = r"^fishingpole-"
BAIT = r"^(creature-earthworm(-dead)?|fishingbait-.*|(redmeat|bushmeat|poultry)-raw)$"
ROPE_TOPS = 6               # cattail tops a rope takes (recipes/grid/rope.json: 3 × 2)
POLE_ROPE = 3               # rope a pole takes, and 3 sticks (recipes/grid/fishinggear.json)
TWINE_FIBERS = 4            # flax fibres a flax twine takes (recipes/grid/twine.json) — twine does for rope


def no_pole_words(ctx):
    """Why there is no pole to be made now, in words (the occupation's reason): what a pole takes and what is short."""
    have = []
    for rx, word in ((r"^rope$", "верёвок"), (r"^flaxtwine$", "льняных нитей"), (r"^flaxfibers$", "льняных волокон"),
                     (r"^cattailtops$", "верхушек рогоза"), (r"^stick$", "палок")):
        n = ctx.count(rx)
        if n:
            have.append("%s %d" % (word, n))
    return ("нет удочки: она из 3 палок и 3 верёвок или льняных нитей (верёвка — из %d верхушек рогоза, нить — из %d "
            "льняных волокон); в сумке: %s" % (ROPE_TOPS, TWINE_FIBERS, ", ".join(have) or "ничего такого"))
CAUGHT = r"[1-9]\d* fish in inventory"
WORMS_GOT = r"got [1-9]\d* earthworm"


def path(data):
    return os.path.join(data, "claudebots", "fishspots.json")


def load(data):
    v = ctl.read_json(path(data))
    return v if isinstance(v, dict) else {}


def save(data, book):
    jsonio.write(path(data), book, indent=1)


def place(data, vid):
    return load(data).get(str(vid)) or {}


def change(data, vid, fn):
    book = load(data)
    pl = book.setdefault(str(vid), {})
    fn(pl)
    save(data, book)


UNSEEN_AGAIN = 6 * 3600     # water not reached or not made out («small» with 0) is tried again after this


def known(pl, pos):
    """Whether this water is a pond already looked at (good or too small). A water not measured (not reached, or the look
    not read: «small» with 0) is known for a while only (25.10 Железный Брод: every lake «small 0», never looked at again)."""
    now = time.time()
    small = [s for s in pl.get("small") or [] if len(s) >= 4 and (int(s[3]) > 0 or len(s) >= 5 and now - float(s[4]) < UNSEEN_AGAIN)]
    spots = [g["water"] for g in pl.get("good") or []] + [s[:3] for s in small]
    return any(math.dist([pos[0], pos[-1]], [s[0], s[-1]]) < SAME_WATER for s in spots)


def probe_points(center):
    out = []
    for ring in PROBE_RINGS:
        for i in range(8):
            a = math.radians(45 * i + (22.5 if ring == 96 else 0))
            out.append([int(center[0] + ring * math.cos(a)), int(center[1] + ring * math.sin(a))])
    return out


def game_day(data):
    """The game's day now (AdminLink's calendar in admin-players.json), or None."""
    cal = (ctl.read_json(os.path.join(data, "admin-players.json")) or {}).get("cal") or {}
    try:
        return float(cal.get("days"))
    except (TypeError, ValueError):
        return None


def empty_now(pl, w, data):
    """Whether the water w is marked empty and not yet over (fished out: till the game's fish come back; no fish at all:
    for good)."""
    day, now = game_day(data), time.time()
    for e in pl.get("empty") or []:
        if math.dist([w[0], w[-1]], [e["water"][0], e["water"][-1]]) >= SAME_WATER:
            continue
        if day is not None and e.get("until") is not None:
            if day < float(e["until"]):
                return True
        elif now < float(e.get("realUntil") or 0):
            return True
    return False


def mark_empty(ctx, w, days, why):
    """The water w empty for so many game days (25.10 Железный Брод: Тихомир came back to the fished-out lake twice running
    while untouched water lay 256 m off)."""
    day = game_day(ctx.data)
    row = {"water": [int(v) for v in w], "why": why, "until": None if day is None else round(day + days, 2),
           "realUntil": round(time.time() + days * GAME_DAY_SEC), "at": round(time.time())}

    def put(pl):
        pl["empty"] = [e for e in pl.get("empty") or []
                       if math.dist([w[0], w[-1]], [e["water"][0], e["water"][-1]]) >= SAME_WATER] + [row]
    change(ctx.data, ctx.vid, put)


def good_spot(ctx):
    """The village's biggest good pond (a bigger water bites oftener; 23.10, Г2), the nearer of those as big,
    not one fished out or with no fish at all; None when none is known. Where on it to stand, and another bank when a
    stretch is fished out, the mod's fish decides."""
    pl = place(ctx.data, ctx.vid)
    pos = ctx.pos() or [0, 0, 0]
    c = ctx.center() or pos[::2]
    good = [g for g in pl.get("good") or [] if math.dist([g["water"][0], g["water"][-1]], c) <= NEAR
            and not empty_now(pl, g["water"], ctx.data)]
    return min(good, key=lambda g: (-min(1200, int(g.get("pond") or 0)),
                                    math.dist([g["water"][0], g["water"][-1]], [pos[0], pos[-1]]))) if good else None


def found_water(msg):
    m = re.search(r"(-?\d+) (-?\d+) (-?\d+) (?:game:)?water-", msg or "")
    return [int(m.group(1)), int(m.group(2)), int(m.group(3))] if m else None


def spot_rows(msg):
    """fishspot's pairs: [{"bank", "water", "pond", "waitSec"}, …] — the list read as JSON wherever it ends (25.10: «; tackle=…»
    after it hid every lake, the look read as no water at all)."""
    i = (msg or "").find("fishspot: [")
    if i < 0:
        return []
    try:
        rows, _ = json.JSONDecoder().raw_decode(msg, i + len("fishspot: "))
    except ValueError:
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("water")]


def small_pond(msg):
    m = re.search(r"(?:too small for fish|only small water)[^0-9]*about (\d+) blocks", msg or "")
    return int(m.group(1)) if m else None


def pole(ctx):
    """A deed towards a fishing pole: from the store, else made of sticks and rope (rope of cattail tops); None when
    there is one or nothing to make it of."""
    import routine
    if ctx.count(POLE):
        return None
    d = routine.from_store(ctx, "fishingpole-simple-wood", 1)
    if d:
        return d
    lines = ctx.count(r"^rope$") + ctx.count(r"^flaxtwine$")
    if lines >= POLE_ROPE and ctx.count(r"^stick$") >= 3:
        return routine.Deed("fish-pole", "сделать удочку", ["craft", "what=fishingpole-simple-wood", "n=1"], ok=r"crafted")
    # Flax twine is a line too (recipes/grid/twine.json: 4 fibres a twine; 21.10 lab: Любава carried flax fibres and the
    # fishing came to «need a carried fishingpole» three times).
    if ctx.count(r"^flaxfibers$") >= TWINE_FIBERS:
        return routine.Deed("fish-twine", "свить льняную нить на удочку", ["craft", "what=flaxtwine", "n=%d" % min(
            POLE_ROPE - lines, ctx.count(r"^flaxfibers$") // TWINE_FIBERS)], ok=r"crafted")
    if ctx.count(r"^cattailtops$") >= ROPE_TOPS:
        return routine.Deed("fish-rope", "свить верёвку на удочку из верхушек рогоза", ["craft", "what=rope", "n=1"], ok=r"crafted")
    return None


def scout(ctx, rt):
    """A step towards a pond the game keeps fish in: water looked for round the centre ring by ring; the nearest
    water not yet known walked to and looked at (`fishspot`: the pond's size); what is found remembered for all."""
    import routine
    c = ctx.center()
    if not c:
        return None
    cand = rt.flag("fish-candidate")
    if cand:
        pos = ctx.pos()
        if pos and math.dist([pos[0], pos[-1]], [cand[0], cand[-1]]) > 16:
            d = _food_along(ctx, rt, cand)
            if d is not None:
                return d
            return routine.Deed("fish-candidate-go", "к воде: посмотреть, есть ли там рыба", ["travel", "%d,%d" % (cand[0], cand[-1])],
                                quiet=True, fail=lambda r, c2, msg: (r.set_flag("fish-candidate", None), mark_small(c2, cand, 0)))

        def looked(r, c2, msg, cand=cand):
            r.set_flag("fish-candidate", None)
            rows = [x for x in spot_rows(msg) if int(x.get("pond") or 0) >= POND_MIN]
            if rows:
                best = max(rows, key=lambda x: int(x.get("pond") or 0))
                change(c2.data, c2.vid, lambda pl: pl.setdefault("good", []).append(
                    {"water": best["water"], "bank": best.get("bank"), "pond": int(best["pond"]), "at": round(time.time())}))
            else:
                mark_small(c2, cand, small_pond(msg) or max([int(x.get("pond") or 0) for x in spot_rows(msg)] or [0]))
        return routine.Deed("fish-candidate-look", "осмотреть воду: велик ли пруд для рыбы", ["fishspot", "r=16"], quiet=True,
                            done=looked, fail=looked)
    pl = place(ctx.data, ctx.vid)
    points = probe_points(c)
    k = int(pl.get("probe") or 0)
    if k >= len(points):
        if time.time() - float(pl.get("probed") or 0) < 6 * 3600:
            return None                     # the rings looked over lately: none found
        change(ctx.data, ctx.vid, lambda p: p.update(probe=0))
        k = 0
    x, z = points[k]

    def probed(r, c2, msg, k=k):
        w = found_water(msg)
        change(c2.data, c2.vid, lambda p: p.update(probe=k + 1, probed=time.time()))
        if w and not known(place(c2.data, c2.vid), w):
            r.set_flag("fish-candidate", w)
    return routine.Deed("fish-probe-%d" % k, "поискать воду для рыбалки (%d, %d)" % (x, z),
                        ["find", "what=water", "n=1", "x=%d" % x, "z=%d" % z, "r=24"], quiet=True, night=True,
                        done=probed, fail=lambda r, c2, msg, k=k: change(c2.data, c2.vid, lambda p: p.update(probe=k + 1)))


def mark_small(ctx, pos, pond):
    row = [int(pos[0]), int(pos[1]), int(pos[-1]), int(pond)] + ([] if pond else [round(time.time())])
    change(ctx.data, ctx.vid, lambda pl: pl.setdefault("small", []).append(row))


def bait(ctx, rt):
    """A deed towards bait: worms rubbed out with a worm grunter (a stick and a knife), None with bait in the bag or when
    worms were not to be had lately (then the fish are tried without: some kinds bite on a bare hook)."""
    import routine
    if ctx.count(BAIT) or rt.st.get("aside", {}).get("fish-worms", 0) > time.time():
        return None
    if not ctx.count(r"^wormgrunter"):
        if ctx.count(r"^stick$") and ctx.has("knife"):
            return routine.Deed("fish-grunter", "сделать червяную тёрку", ["craft", "what=wormgrunter", "n=1"], ok=r"crafted")
        return None
    if ctx.count(r"^stick$") < 1:
        return None                         # the grunter wants a stick in the other hand
    return routine.Deed("fish-worms", "натереть червей на наживку", ["worms", "n=4", "r=12"], ok=WORMS_GOT, quiet=True,
                        fail=lambda r, c, msg: r.st["aside"].__setitem__("fish-worms", time.time() + 1800))


def plan(ctx, rt):
    """The next step of a fishing trip for food: a pole, a pond, bait, the catch (roasted by the hunger's own turn)."""
    import routine
    if not ctx.has("knife"):
        return
    d = pole(ctx)
    if d is not None:
        yield d
        return
    if not ctx.count(POLE):
        return
    spot = good_spot(ctx)
    if spot is None:
        d = scout(ctx, rt)
        if d is not None:
            yield d
        return
    # Bait first, where the bot is: the ground by a pond is often rubbed bare of worms (19.10 the Бор's big pond: «got 0
    # earthworm(s) from 5 place(s)»), the village's soil and forest litter less so.
    d = bait(ctx, rt)
    if d is not None:
        yield d
    w = spot["water"]
    pos = ctx.pos()
    if rt.st.get("aside", {}).get("fish-catch", 0) > time.time():
        # The catch was set aside (no fish, a bare hook: 2 hours): no walk to the pond for nothing. The trip there ended, the
        # catch not offered, the body idle — its hands took it to the store (sticks) and the next look sent it to the pond
        # again, 63 m each way, twelve times in two hours (15.11 «Проба» Гостомысл, «fish-go»).
        return
    if pos and math.dist([pos[0], pos[-1]], [w[0], w[-1]]) > 24:
        d = _food_along(ctx, rt, w)
        if d is not None:
            yield d
        # To the bank fishspot named, not onto the water (27.10 Железный Брод: Лада's «к пруду» to 512045 513797, the
        # water's top, ended swimming in the lake's middle — «I am swimming there» — and she trod water there till the next
        # order). The bank is some 8 m from it, within the 24 above: the cast comes next.
        bank = spot.get("bank")
        to = "%d,%d,%d" % tuple(bank) if isinstance(bank, list) and len(bank) == 3 else "%d,%d" % (w[0], w[-1])
        yield routine.Deed("fish-go", "к пруду на рыбалку", ["travel", to], quiet=True)
        return

    def emptied(c, msg, w=w):
        """The water marked empty by the answer (True): no fish at all there — for good; fished out — till they come back."""
        if re.search(NOFISH, msg or ""):
            mark_empty(c, w, NOFISH_DAYS, "nofish")
            return True
        if re.search(FISHED, msg or ""):
            mark_empty(c, w, FISHED_DAYS, "fished")
            return True
        return False

    def fished(r, c, msg, w=w):
        if small_pond(msg) is not None:     # the water shrank or was taken for bigger: looked at again later
            change(c.data, c.vid, lambda pl: pl.update(good=[g for g in pl.get("good") or [] if g["water"] != w]))
        if emptied(c, msg):
            # the next water at once, not the fishing set aside: no streak of failures carried over to another water
            r.st.setdefault("streak", {})["fish-catch"] = 0
            return
        # A bare hook takes a few kinds only (19.10 21:26 no bite in 90 s): without bait not again soon.
        r.st["aside"]["fish-catch"] = time.time() + (7200 if "no bait on the hook" in (msg or "") else 1800)
    # A good water found: the day's fishing on it at once (25.10 Железный Брод — the fisher is the village's food).
    yield routine.Deed("fish-catch", "рыбалка на еду", ["fish", "n=8", "pos=%d,%d,%d" % tuple(w), "bait=auto"], ok=CAUGHT,
                       done=lambda r, c, msg: emptied(c, msg), fail=fished)


def _food_along(ctx, rt, w):
    """Food along before a far water (lifetree А3: work farther than PACK_FAR from home), or None."""
    try:
        import lifetree
        home = ctx.center()
        if home and math.dist([w[0], w[-1]], home) > lifetree.PACK_FAR:
            return lifetree.pack_food(ctx, rt)
    except Exception:      # noqa: BLE001 — no food along to be had: the walk goes as it is
        pass
    return None
