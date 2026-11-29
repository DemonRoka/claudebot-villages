"""Game farther afield for food (19.10 e395, Смоляной Бор: the hunt 64 m and the forage 24–72 m round the village found
nothing — «no wild sheep within 64 m», hunt ×7 and forage ×13 set aside for hours — while a hen grazed 52 m off, a
mouflon 84 m and the steward's agent walked out east and brought a raccoon, then a mouflon: 11 red meat). As a player
does it: out to a spot, a look round (`animals r=96` — creatures are there only where someone is near), the nearest
game worth the walk hunted (`hunt`), what grows there gathered on the way; the next spot when nothing is about.

The spots, shared by the village (claudebots/gamespots.json {"<vid>": {"probe": k, "probed": t, "kept": [[kind, x, z,
until]]}}): the centre, then eight ways at 120 m and at 200 m — one resident's look moves the round on for all, and a
kind the hunt calls kept («no wild sheep», a pen's flock) is not walked to again there for a day.

The game seen is walked up to first, then hunted round where it was (20.10 e395: the mod's chase walks 20 s at a time and
lets go after one — 19.10 23:25 a mouflon 52 m off «caught on the way», «got away» 20 s after the start; 20.10 10:30
again, while the agent's hunts from 26 m took a mouflon, a fox, a raccoon). One that got away is no failure: the next
game the look saw, then the next spot.
"""
import math
import os
import re
import time

import ctl
import jsonio

RINGS = (0, 120, 200)           # where the game is looked for: the centre, then eight ways at these distances
LOOK_R = 96                     # the mod's widest look (Trapping.cs AnimalsSkill, Hunting.cs HuntSkill)
NEAR_SPOT = 32                  # this near a spot: there
FRESH = 600                     # a sighting this old is gone (game moves)
KEPT_FOR = 24 * 3600            # a kind the hunt called kept: not walked to there again for this long
ROUND_REST = 2 * 3600           # all the spots looked over with nothing: the round again after this
KEPT_NEAR = 64
APPROACH = 12                   # walked up this near to the game seen before the hunt
HUNT_R = 24                     # the hunt's look round where the game was seen, once there
GAMES = 4                       # of one look, the game tried in turn (the best first)
# Raw meat carried this many pieces: no more game afield till it is roasted and in the stores — the meat lies in one stack,
# the bag's places never fill (20.10 e411 11:35 Богумила: an elk's 11 raw, then straight on to a hare; 13:14 ×18 raw).
RAW_HOME = 10
# The game the mod hunts by default (Hunting.cs PreyByDefault) and what one is worth the walk (meat: a mouflon gave 11).
WORTH = {"moose": 6, "elk": 6, "deer": 4, "sheep": 4, "goat": 3, "gazelle": 3, "hare": 1, "chicken": 1, "raccoon": 1,
         "fox": 1}
SEEN = re.compile(r"((%s)-[\w-]+) x(\d+) \(nearest (\d+) m at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)" % "|".join(WORTH))
# What fights back: game this near one of them is left (19.10 22:02 a bear 92 m off Богумила's look, by the mouflon's way).
DANGER = re.compile(r"(?:bear|wolf|hyena|drifter|locust|bell)-[\w-]+ x\d+ \(nearest \d+ m at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
# (40, not 24, since the game is walked up to: 20.10 10:30 a fox 25 m from the nearest of four wolves, «x4» — the look
# names only the nearest of a kind)
DANGER_NEAR = 40


def path(data):
    return os.path.join(data, "claudebots", "gamespots.json")


def place(data, vid):
    book = ctl.read_json(path(data))
    return (book if isinstance(book, dict) else {}).get(str(vid)) or {}


def change(data, vid, fn):
    book = ctl.read_json(path(data))
    book = book if isinstance(book, dict) else {}
    pl = book.setdefault(str(vid), {})
    fn(pl)
    jsonio.write(path(data), book, indent=1)


def spots(center):
    out = []
    for ring in RINGS:
        for i in range(1 if ring == 0 else 8):
            a = math.radians(45 * i + (22.5 if ring == 200 else 0))
            out.append([int(center[0] + ring * math.cos(a)), int(center[1] + ring * math.sin(a))])
    return out


def kept(pl, kind, x, z, now=None):
    now = now or time.time()
    return any(k[0] == kind and k[3] > now and math.dist([k[1], k[2]], [x, z]) < KEPT_NEAR for k in pl.get("kept") or [])


def games(msg, pl, here, ctx=None, rt=None):
    """The game of an `animals` answer, the most worth the walk first, none the hunt called kept there and none by a
    beast that fights back: [[kind, x, y, z], …] (at most GAMES). With ctx: only game this hunter should go after now
    (weigh — the weapon, the health, a fox's bites); with rt: not a kind a hunt failed on lately."""
    found = []
    danger = [[float(m.group(1)), float(m.group(3))] for m in DANGER.finditer(msg or "")]
    total = {}              # how many of a kind in the look (a male and a female are named apart)
    for m in SEEN.finditer(msg or ""):
        total[m.group(2)] = total.get(m.group(2), 0) + int(m.group(3))
    for m in SEEN.finditer(msg or ""):
        kind = m.group(2)
        x, y, z = float(m.group(5)), float(m.group(6)), float(m.group(7))
        if kept(pl, kind, x, z) or any(math.dist(d, [x, z]) < DANGER_NEAR for d in danger):
            continue
        if ctx is not None and weigh(ctx, kind, pair=kind in BITES and total[kind] >= 2):
            continue
        if rt is not None and skipped(rt, kind):
            continue
        d = math.dist([here[0], here[-1]], [x, z]) if here else float(m.group(4))
        found.append((WORTH[kind] * min(3, int(m.group(3))) / (d + 20), [kind, int(x), int(y), int(z)]))
    found.sort(key=lambda sg: -sg[0])
    # A kind once (the look names a male and a female apart; the hunt `n=2` takes both): 20.10 11:24 two goats hunted, then
    # «no wild goat within 24 m» of the other one, dead already — and the spot called kept for a day.
    out = []
    for _s, g in found:
        if all(g[0] != o[0] for o in out):
            out.append(g)
    return out[:GAMES]


def far_seen(rt):
    """The game of the last look still to be tried: {"t": when seen, "games": [[kind, x, y, z], …], "near": walked up to
    the first} or None (a look of before 20.10 kept one: [kind, x, y, z, t])."""
    seen = rt.flag("game-far")
    if isinstance(seen, list) and len(seen) >= 5:
        seen = {"t": seen[4], "games": [seen[:4]]}
    return seen if isinstance(seen, dict) and seen.get("games") else None


def next_game(rt):
    """The first game of the look done with (hunted, got away, kept, out of reach): the next one, else none."""
    seen = far_seen(rt)
    if seen:
        seen = {"t": seen["t"], "games": seen["games"][1:]}
    rt.set_flag("game-far", seen if seen and seen["games"] else None)


def book_key(ctx):
    """Whose spots: the village's, else the resident's own (21.10 lab: Марфа alone by the water, «no wild game within 64 m»
    twice and her hunt over — the far round was for villagers only)."""
    vid = getattr(ctx, "vid", None)
    return vid if vid is not None else "bot%s" % ctx.id


def round_center(ctx, key, pl):
    """The round's centre: the village's, else where the resident stood when its round began (kept till the round ends)."""
    if getattr(ctx, "vid", None) is not None:
        return ctx.center()
    if pl.get("center"):
        return pl["center"]
    pos = ctx.pos()
    if not pos:
        return None
    c = [int(pos[0]), int(pos[-1])]
    change(ctx.data, key, lambda p: p.update(center=c))
    return c


def advance(data, vid, k, total):
    def step(pl):
        if int(pl.get("probe") or 0) == k:
            pl["probe"] = k + 1
            if k + 1 >= total:
                pl["probed"] = time.time()
    change(data, vid, step)


# Live game only with a weapon (09.11 «Житница» №75, the player watched Будимир chase a hare with his bare hands — the mod
# strikes with what is in the hand, a knife's blow does not catch a hare): a spear, a bow or a sling; the knife butchers.
WEAPON_RX = r"^(spear-|bow-|sling)"
NO_WEAPON = ("дичь голыми руками или ножом не догнать — нужно копьё (его метают и колют; делается за минуту: `хочу копьё да`), "
             "лук — если есть тетива и стрелы, праща — если есть камни; пока оружия нет — ловушки, рыбалка, сбор")


def no_weapon_words(ctx):
    """NO_WEAPON with the way a spear is made HERE (19.11 «Проба» Гостомысл: «нужно копьё, лук или праща (хочу копьё: кремень и
    палка)» — in the shale country there was no flint, and the resident did not go on): the stores' spear, flint, the hard
    stone known near, else where to look. No bow is no reason not to hunt."""
    try:
        import skilltree
        return "%s. Здесь: %s" % (NO_WEAPON, skilltree.spear_way(ctx))
    except Exception:      # noqa: BLE001
        return NO_WEAPON


def spear_deeds(ctx, rt):
    """A hunter with no weapon makes the spear itself (the next deed of the tree «копьё»), no stop at «нужно копьё»: [] —
    none to be had from here now (no stone, no flint known)."""
    try:
        import skilltree
        return skilltree.spear_deeds(ctx, rt)
    except Exception:      # noqa: BLE001
        return []


def armed(ctx):
    try:
        return bool(ctx.count(WEAPON_RX))
    except Exception:      # noqa: BLE001
        return False


# What a player weighs before going after game (13.11 «Проба» e40: Василиса, a flint knife and no spear, was sent by the
# routine's «a hunt every two game days» after `what=fox`: a red fox bit 4 of her 15 health a blow and killed her in 20 s;
# the same order had failed ×7 before, each time tried again at once). Small game that is no danger — hare, hen —
# needs only the weapon and a body not hurt; game that bites back when cornered (a fox, a raccoon) wants a healthy body
# or armour on it, and not a pair of them.
BITES = ("fox", "raccoon")
HP_FIT = 0.6                    # under this share of health: no hunt at all, rest first
HP_FIT_BITES = 0.8              # a fox's bites: this share of health …
HP_FIT_BITES_ARMOURED = 0.6     # … or this, with armour worn
SKIP_FOR = 4 * 3600             # a kind a hunt failed on: another kind, or not that one again for this long


def body_of(ctx):
    try:
        return (ctx.state() or {}).get("bot") or {}
    except Exception:      # noqa: BLE001
        return {}


def health_share(ctx):
    b = body_of(ctx)
    hp, top = b.get("hp"), b.get("hpMax")
    try:
        return float(hp) / float(top) if hp is not None and top else None
    except (TypeError, ValueError):
        return None


def armoured(ctx):
    return any(str(g).startswith("armor-") for g in body_of(ctx).get("gear") or [])


def weigh(ctx, kind=None, pair=False):
    """Why the hunter should not go after this game now (words), or None: the weapon in the bag (a knife only butchers),
    the health, the armour, and what the game does when cornered. kind None — game not yet chosen (any near one)."""
    if not armed(ctx):
        return no_weapon_words(ctx)
    hp = health_share(ctx)
    if hp is not None and hp < HP_FIT:
        return "ранена/ранен (здоровья %d%%) — сначала отдохнуть и поесть, потом на охоту" % round(hp * 100)
    if kind in BITES:
        need = HP_FIT_BITES_ARMOURED if armoured(ctx) else HP_FIT_BITES
        if hp is not None and hp < need:
            return "%s огрызается: с тем здоровьем, что есть (%d%%), на неё не ходят — заяц, курица или отдых" % (
                routine_kind(kind).capitalize(), round(hp * 100))
        if pair:
            return "лис/енотов тут двое — вдвоём они загрызут; одиночную дичь или зайца"
    return None


def skipped(rt, kind, now=None):
    """A kind the hunt failed on lately (not tried again for SKIP_FOR)."""
    try:
        return float((rt.flag("hunt-skip") or {}).get(kind) or 0) > (now or time.time())
    except Exception:      # noqa: BLE001
        return False


def skip_kind(rt, kind, now=None):
    try:
        sk = {k: v for k, v in (rt.flag("hunt-skip") or {}).items() if float(v) > (now or time.time())}
        sk[kind] = (now or time.time()) + SKIP_FOR
        rt.set_flag("hunt-skip", sk)
    except Exception:      # noqa: BLE001
        pass


def plan(ctx, rt):
    """The next step of a hunt farther afield: the game seen lately hunted, else the next spot walked to and looked
    round. Only by day (wolves), only with a knife to butcher with; the meat is roasted by the hunger's own turn (and the
    steward's while the village is short: routine.share_food_short), not carried about on the next hunt."""
    import routine
    if not ctx.has("knife") or weigh(ctx) or ctx.used() >= 15 or ctx.count(routine.RAW_MEAT) >= RAW_HOME:
        return
    key = book_key(ctx)
    if rt.st.get("aside", {}).get("game-far-hunt", 0) > time.time():
        return
    seen = far_seen(rt)
    if seen and time.time() - float(seen["t"]) < FRESH:
        kind, x, y, z = seen["games"][0]
        pos = ctx.pos()
        if not seen.get("near") and pos and math.dist([pos[0], pos[-1]], [x, z]) > APPROACH + 4:
            # Up to it first, as a player walks up to the game he saw: the mod's chase lets go after 20 s of walking.
            def came(r, c, msg):
                s = far_seen(r)
                if s:
                    s["near"] = True
                    r.set_flag("game-far", s)
            yield routine.Deed("game-far-near", "подойти к дичи: %s (%d, %d)" % (routine_kind(kind), x, z),
                               ["goto", "x=%d" % x, "y=%d" % y, "z=%d" % z, "near=%d" % APPROACH], done=came,
                               fail=lambda r, c, msg: next_game(r), quiet=True)
            return

        def hunted(r, c, msg):
            next_game(r)
            if re.match(r"hunted", msg or ""):
                village_note(c, "охота дальше от деревни: " + (msg or "")[:90])

        def missed(r, c, msg, kind=kind, x=x, z=z):
            next_game(r)
            if not re.search(r"got away", msg or ""):
                skip_kind(r, kind)          # failed on it: not that kind again for a while, the next one or another spot
            if re.search(r"no wild \w+ within", msg or ""):
                # Kept ones there (a pen's flock, let out of a trap): not walked to again for a day.
                change(c.data, key, lambda pl: pl.update(kept=[k for k in pl.get("kept") or [] if k[3] > time.time()]
                                                           + [[kind, x, z, time.time() + KEPT_FOR]]))
        # Got away: the hunt's plain answer, not a failure — the next game the look saw (no streak setting it aside).
        yield routine.Deed("game-far-hunt", "охота дальше от деревни: %s" % routine_kind(kind),
                           ["hunt", "what=" + kind, "x=%d" % x, "z=%d" % z, "r=%d" % HUNT_R, "n=2"], ok=r"^hunted",
                           fine=r"got away", done=hunted, fail=missed, quiet=True)
        return
    pl = place(ctx.data, key)
    c = round_center(ctx, key, pl)
    if not c:
        return
    points = spots(c)
    k = int(pl.get("probe") or 0)
    if k >= len(points):
        if time.time() - float(pl.get("probed") or 0) < ROUND_REST:
            return                          # the round looked over lately: nothing about
        change(ctx.data, key, lambda p: p.update(probe=0, center=None))
        k = 0
    x, z = points[k]
    pos = ctx.pos()
    if pos and math.dist([pos[0], pos[-1]], [x, z]) > NEAR_SPOT:
        yield routine.Deed("game-far-go-%d" % k, "к месту поохотиться (%d, %d)" % (x, z), ["travel", "%d,%d" % (x, z)],
                           quiet=True, fail=lambda r, c2, msg, k=k: advance(c2.data, key, k, len(points)))
        return

    if rt.flag("game-far-foraged") != [k, pl.get("probed")]:
        # What grows there, gathered while it is there (once a spot a round).
        mark = lambda r, c2, msg, k=k, at=pl.get("probed"): r.set_flag("game-far-foraged", [k, at])
        yield routine.Deed("game-far-forage-%d" % k, "собрать еду вокруг (%d, %d)" % (x, z),
                           ["forage", "what=all", "r=32", "n=8"], ok=r"foraged \S+ x\d", quiet=True, done=mark, fail=mark)
        return

    def looked(r, c2, msg, k=k):
        found = games(msg, place(c2.data, key), c2.pos(), ctx=c2, rt=r)
        if found:
            r.set_flag("game-far", {"t": time.time(), "games": found})
        advance(c2.data, key, k, len(points))
    yield routine.Deed("game-far-look-%d" % k, "осмотреться: кто водится вокруг (%d, %d)" % (x, z), ["animals", "r=%d" % LOOK_R],
                       done=looked, fail=looked, quiet=True)


def routine_kind(kind):
    return {"hare": "заяц", "deer": "олень", "goat": "козёл", "sheep": "дикая овца", "fox": "лиса", "raccoon": "енот",
            "gazelle": "газель", "moose": "лось", "elk": "лось", "chicken": "курица"}.get(kind, kind)


def village_note(ctx, text):
    try:
        import village
        village.diary_add(ctx.data, ctx.id, text)
    except Exception:      # noqa: BLE001
        pass
