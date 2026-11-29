"""Разведчик базы (22.10: «сделай мне на базу нпс жителя шахтёра, который так же будет с выключенными нуждами.
Его цель в первую очередь идти центробежными кругами от базы, обследуя чанк за чанком на наличие залежей под землёй… он
обязательно должен проверять все чанки независимо от глубины залегания камня и типа покрытия»; «если на базе нет подходящих
инструментов, пускай шахтёр попросит кузнеца ему их сделать»).

Профиль — claudebots/N/miner.json с "scout": true (его читают и щуп minesurvey.py, и ямка minecover.py). Замер — те же три
настоящие пробы геологическим молотком, что у Нарама (приказ мода minesample, Prospecting.cs: ответ игры, как в окне кирки),
ямка к камню через землю и гравий — minecover.py. Отличия разведчика:
  - маршрут — кольца чанков от его центра (база) наружу (minesurvey.Rings), без конца в 320 м и без пропуска ядра;
  - замер записывается в журнал (mine-ledger.json → уголок админа, «Мир → Карта → Руды»), шахта не закладывается;
  - чанк, где не вышло, не пропущен: он ждёт второго и третьего захода — глубже и шире (EFFORT), когда разведчик отойдёт на
    кольцо дальше (RETRY_RINGS);
  - нет щупа (или лопаты) ни в сумке, ни на складах базы — поручение кузнецу базы (errands.py, как «ковать» игрока) и
    строка ему лично; сам ждёт у мастерской, пока не получит.
Распорядок — ProspectorRoutine: тот же разбор итогов приказов, что у деревенских (routine.Routine), без ночи и нужд: нужды у
него выключены в панели (сытость, бодрость, досуг), а ночь — тоже время работы.
"""
import json
import math
import os
import re
import threading
import time

import ctl
import geom
import items
import minework as mw
import minesurvey as ms
import routine
import village
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

MEASURED = "замерено"
# A try at a chunk that did not give a reading is followed by a deeper and wider one (index = tries before): the stair pit's
# depth through soil (minecover), the terraced pit's through gravel, the sides of the chunk walked to since the last sample
# and in all, the sides only looked at before the first pit is dug (a player looks round for bare rock before he digs).
# 22.10 the save read round the base (operations/razvedka/cover_map.py, 1681 chunks within 640 m): in every chunk the rock
# lies 4 blocks down or less somewhere — soil 4 (1–8) over it in 75 % of the columns, gravel 2 (1–6) in 16 % (east of the
# base, x +48…+464 on the map), a cave under the soil here and there.
# A stair one block wide reaches no deeper than 6 (the top cells of a deeper column are out of reach from every step of it):
# a second and third try dig terraces whatever the cover — every cell of them has a stand within reach (minecover.terrace).
EFFORT = ({"depth": 6, "terrace": 3, "sides": 10, "all": 16, "look": 3, "terraces": False},
          {"depth": 6, "terrace": 5, "sides": 16, "all": 24, "look": 0, "terraces": True},
          {"depth": 6, "terrace": 6, "sides": 16, "all": 32, "look": 0, "terraces": True})
RETRY_RINGS = 2             # a failed chunk is tried again once the scout works this many rings farther out (64 m)
RINGS = 40                  # the route: chunks 40 rings round the base's own (1.3 km); more — "rings" in miner.json
SKIP_LOOK = 48              # chunks of the yard / protected middle passed over at one look of the occupation (e178)
SOIL = 8                    # soil carried out: the mod digs gravel only with a block of firm soil carried; the rest for a
                            # probe's cell left short of gravel (minecover fills the sample's hole with the pit's gravel)
SOIL_CODES = ("soil-low-none", "soil-medium-none")
SOIL_TIGHT = 10            # places taken from which the soil is handed over sooner (e494: soil 90–96 and gravel 226, 3 places free, never over 96)
GRAVEL_MAX = 128           # gravel carried over two stacks: the rest to the stores (a station fills its stair with what it dug itself)
GRAVEL_KEEP = 64
SOIL_KEEP = 48             # soil kept in the bag after the stores take the rest: the stairs are filled from it      # plain soil only: never the compost or the rich soil of the gardens
SMITH_AGAIN = 6 * 3600      # a tool asked of the smith once in so long
GRID = (4, 12, 20, 28)      # the sides of a chunk: an 8-block grid over its 32×32
# The probe station (ProbePit.cs, order probepit): the places of a chunk tried for one, its middle first, and so many of them
# before the chunk goes the old way of pits. Kept within 8 m of the middle: the galleries reach 7 farther, and the pick's
# first sample has to lie in the chunk (minesurvey.receipt keeps no reading of another chunk).
STATIONS = 6               # a place that will not do costs two seconds (the mod plans before it digs): six of them
STATION_AT = ((0, 0), (6, 4), (-5, -6), (-6, 5), (5, -6), (0, 0))
# The last try looks for its place twice as far round the middle (the mod's r, 8 at most: the hub within 8 of the middle,
# the galleries 7 more — still in the chunk). e479, 24.10 00:00 live: a chunk under thick loose soil, «no two galleries
# along the rock (loose cover…)» at the five places 4 m round each, and the chunk went the old way of pits.
STATION_WIDE = 8
# The survey as a soul's occupation (27.10 Железный Брод: a village of souls at copper, the tin and the iron nowhere on the
# surface, Мирослав with a copper pick — his own `probepit` «my bag is full», then «no place for a probe station within
# 4 m»: the place of a station and the room in the bag are the code's work). miner.json OCC: the survey's flags
# (minesurvey.scouting) are the occupation's while it runs, from the village's routine — food, sleep and the soul's own
# needs before it (lifetree), never the base scout's routine without needs (profile).
OCC = "occupation"
OCC_KEY = "разведка руды"
# Ores the village is after (the next metals after copper): a reading «Хорошая» or better goes on its board.
WANTED = {"cassiterite": "олово", "limonite": "железо", "hematite": "железо", "magnetite": "железо"}


def profile(data, bot):
    """The base's scout with a routine of his own (ProspectorRoutine, brains.check_routine): not a soul whose occupation
    «разведка руды» set the same survey's flags (OCC) — that one keeps the village's routine, its needs and nights."""
    p = mw.profile(data, bot)
    return p if p.get("scout") and p.get("enabled") and not p.get(OCC) else None


def center(data, bot, board=None):
    """The scout's centre: miner.json "center" [x, z], else the base's spot."""
    p = mw.profile(data, bot)
    c = p.get("center")
    if isinstance(c, list) and len(c) >= 2:
        return [c[0], c[-1]]
    board = village.load(data) if board is None else board
    spot = (board or {}).get("baseSpot")
    return [spot[0], spot[-1]] if spot else None


YARD_MARGIN = 16           # blocks round the base's buildings and plots where he never digs


def yard(data, bot):
    """The base's yard: [x1, z1, x2, z2] round its buildings and plots (within 200 m of his centre) and YARD_MARGIN more
    (miner.json "yardMargin"), or None. 22.10 16:25: «участок посреди двора, который ты пытаешься замерить, не
    замеряй, там наша база» — a pit between the house and the barn, more than 10 blocks from each (the mod's protection)."""
    c = center(data, bot)
    if not c:
        return None
    xs, zs = [], []
    b = mw.read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}
    for e in b.get("boxes") or []:
        a = e.get("box") or []
        if len(a) == 6 and math.dist([(a[0]+a[3])/2, (a[2]+a[5])/2], c) < 200:
            xs += [a[0], a[3]]
            zs += [a[2], a[5]]
    v = mw.read(os.path.join(data, "claudebots", "village.json"), {}) or {}
    for pl in v.get("plots") or []:
        a = pl.get("area") or pl.get("box") or []
        if len(a) == 4 and math.dist([(a[0]+a[2])/2, (a[1]+a[3])/2], c) < 200:
            xs += [a[0], a[2]]
            zs += [a[1], a[3]]
    if not xs:
        return None
    m = int(mw.profile(data, bot).get("yardMargin", YARD_MARGIN))
    return [min(xs)-m, min(zs)-m, max(xs)+m, max(zs)+m]


def in_yard(data, bot, p, box=None):
    box = box if box is not None else yard(data, bot)
    return bool(box) and box[0] <= p[0] <= box[2] and box[1] <= p[-1] <= box[3]


def chunk_in_yard(data, bot, key):
    box = yard(data, bot)
    r = ms.chunk_rect(key)
    return bool(box) and box[0] <= r[0] and r[2] <= box[2] and box[1] <= r[1] and r[3] <= box[3]


YARD = "двор базы — не копаю"
# A chunk whose middle is a lake (e203, 17.11 live: Гостомысл swam to the middle of five lake chunks one after another,
# three `probepit` «no place … mostly a tree, water or a building» each, the same chunks again 2 h later): the walk's own
# answer «I am swimming there: the place is on the water» gives the chunk up at once, and it is not tried again.
WATER = "середина чанка — вода: станцию не поставить"
NEVER = (YARD, WATER)


def effort(s, key=None):
    f = (s.get("failed") or {}).get(key or ",".join(map(str, s.get("chunk") or [])), {})
    return EFFORT[min(len(EFFORT)-1, int(f.get("tries", 0)))]


def pit_depth(ctx, s):
    return effort(s)["depth"]


def terrace_depth(s):
    return effort(s)["terrace"]


def sides(s):
    e = effort(s)
    return e["sides"], e["all"]


def ring_of_chunk(c, key):
    return geom.cheb(key, c)


def next_place(ctx, s, route):
    """The chunk to measure now, its centre [x, z]: a failed one due again (RETRY_RINGS behind the route), else the route's
    next one not measured by anybody; None when the route is all done."""
    if s.get("retry"):
        return ms.chunk_center([int(v) for v in s["retry"].split(",")])
    measured = ms.completed_chunks(ctx) if not s.get("samples") else set()
    while s.get("index", 0) < len(route) and tuple(ms.chunk(route[s.get("index", 0)])) in measured:
        s.update(index=s.get("index", 0)+1, local=0, tried=[], moves=0)
        for k in ms.PLACE_KEYS:
            s.pop(k, None)
        ms.save(ctx, s)
    here = ms.Rings.ring_of(s.get("index", 0))
    failed = s.get("failed") or {}
    # Due once the route has gone RETRY_RINGS farther than where the chunk last failed — not only than the chunk itself: a
    # chunk failed on its second try stood due again at once, the nearest of all (he stood in it), and the next try began
    # there and then (e489, 25.10 16:33–16:38 and 17:09 live: c15998_15991, six «no place for a probe station», the sides,
    # and the same six again under the next try's keys, «вернуться к незавершённому замеру чанка после отдыха»).
    due = [k for k, f in failed.items() if f.get("tries", 0) < len(EFFORT) and not f.get("never")
           and not chunk_in_yard(ctx.data, ctx.id, [int(v) for v in k.split(",")])
           and tuple(int(v) for v in k.split(",")) not in measured
           and ring_of_chunk(route.key, [int(v) for v in k.split(",")]) <= here-RETRY_RINGS
           and int(f.get("ring", -RETRY_RINGS)) <= here-RETRY_RINGS]
    if due and not s.get("samples"):
        pos = ctx.pos() or [0, 0, 0]
        key = min(due, key=lambda k: math.dist(ms.chunk_center([int(v) for v in k.split(",")]), [pos[0], pos[-1]]))
        s["retry"] = key
        ms.save(ctx, s)
        return ms.chunk_center([int(v) for v in key.split(",")])
    if s.get("index", 0) >= len(route):
        return None
    return route[s.get("index", 0)]


def place_done(ctx, s, why):
    """The end of a place, measured or not (minesurvey.next_site): kept as the chunk's record, and on to the next."""
    key = ",".join(map(str, s.get("chunk") or ms.chunk(s.get("spot") or [0, 0])))
    failed = s.setdefault("failed", {})
    if why == MEASURED:
        failed.pop(key, None)
        s["measuredN"] = s.get("measuredN", 0)+1
    else:
        f = failed.setdefault(key, {"tries": 0})
        f.update(tries=f.get("tries", 0)+1, why=str(why)[:200], at=time.time(), samples=len(s.get("samples", [])),
                 ring=ms.Rings.ring_of(s.get("index", 0)))      # the route's ring then: the next try RETRY_RINGS on (e489)
        if str(why).startswith(NEVER):
            f["never"] = True
    s.setdefault("visits", []).append({"chunk": key, "why": why, "at": time.time(), "samples": len(s.get("samples", [])),
                                       "retry": bool(s.get("retry"))})
    s["visits"] = s["visits"][-300:]
    if s.pop("retry", None) is None:
        s["index"] = s.get("index", 0)+1
    s.update(local=0, samples=[], tried=[], moves=0, spots=[])
    for k in ("approach", "looked"):
        s.pop(k, None)


def local_spot(ctx, s, anchor):
    """The next side of the chunk to stand on: the 8-block grid over the chunk, those not stood on yet, nearest first; with
    samples taken, 5–12 m from each of them (the pick's samples apart and within 20 m of each other). None: none left."""
    if not s.get("chunk"):
        return ms.local_spot(s, anchor)
    x0, z0 = [n*ms.CHUNK_SIZE for n in s["chunk"]]
    seen = s.get("spots", [])
    here = ctx.pos() or [anchor[0], 0, anchor[-1]]
    box = yard(ctx.data, ctx.id)
    out = []
    for gx in GRID:
        for gz in GRID:
            p = [x0+gx, z0+gz]
            if any(math.dist(p, v) < 3 for v in seen):
                continue
            if s.get("samples") and not all(5 <= math.dist(p, [q[0], q[-1]]) <= 12 for q in s["samples"]):
                continue
            if not s.get("samples") and math.dist(p, [anchor[0], anchor[-1]]) > 18:
                continue                    # minesurvey walks back to a place's anchor from farther than 20
            if mw.protected(ctx.data, [[p[0], 0, p[1]]]) or in_yard(ctx.data, ctx.id, p, box):
                continue
            out.append(p)
    return min(out, key=lambda p: math.dist(p, [here[0], here[-1]])) if out else None


def station_deed(ctx, s, tag):
    """The chunk's reading in one order (23.10: «выкопать тоннель лопатой до первого камня, потом пройтись по
    этому камню в несколько сторон, чтобы развести точки проб, и брать в 3 концах этих мини-тоннелей… если рядом есть скала,
    копаться к камню можно в неё»): the mod picks the place within 4 m that wants the least digging, cuts a stair to the
    rock, two galleries along it, takes the three samples and fills the stair. None when the chunk's places are used up
    or out of bounds (the base's yard, buildings)."""
    import routine as rtn
    n = s.get("stations", 0)
    if n >= STATIONS or not s.get("chunk"):
        return None
    c = ms.chunk_center(s["chunk"])
    box = yard(ctx.data, ctx.id)
    while n < STATIONS:
        p = [c[0]+STATION_AT[n][0], c[1]+STATION_AT[n][1]]
        if not in_yard(ctx.data, ctx.id, p, box) and station_clear(ctx.data, p, n == STATIONS-1):
            break
        n += 1
    if n >= STATIONS:
        return None
    if n != s.get("stations", 0):
        s["stations"] = n
        ms.save(ctx, s)
    argv = ["probepit", "pos=[%d,%d]" % (p[0], p[1])] + (["r=%d" % STATION_WIDE] if n == STATIONS-1 else [])
    return rtn.Deed("miner-survey-station-%s-%d" % (tag, n), "станция проб: ступени к камню, две галереи по камню, три пробы",
                    argv, ok=r"^probepit ", done=ms.station_receipt,
                    fail=ms.station_failure, quiet=True)


def station_room(ctx, s):
    """Whether any place of a station in the chunk lies off the yard and the protected ground (buildings, plots, the
    village's middle) — known before the walk there."""
    if not s.get("chunk"):
        return True
    c = ms.chunk_center(s["chunk"])
    box = yard(ctx.data, ctx.id)
    return any(not in_yard(ctx.data, ctx.id, [c[0]+dx, c[1]+dz], box) and station_clear(ctx.data, [c[0]+dx, c[1]+dz], i == STATIONS-1)
               for i, (dx, dz) in enumerate(STATION_AT))


STATION_REACH = 4 + 7       # the station's place within 4 m of the point given (8 for the wide one), its galleries 7 more


def station_clear(data, p, wide=False):
    """The station at p cannot reach protected ground (mw.protected = the mod's Mineshaft protection: buildings, plots,
    40 m round a village's centre) with its stair or galleries. 27.10 Железный Брод, Мирослав's ring 1: the hub at 512079
    110 513811 lay 44 m from the centre 512123, its gallery east to 512084 — «mine: village centre protected», the station
    lost."""
    r = STATION_REACH + (STATION_WIDE - 4 if wide else 0)
    pts = [[p[0]+dx*r, 0, p[1]+dz*r] for dx in (-1, 0, 1) for dz in (-1, 0, 1)]
    return not mw.protected(data, pts)


def look_first(ctx, s):
    """Before the first pit of a try: so many more sides of the chunk looked at for bare rock (EFFORT look)."""
    return not s.get("samples") and s.get("local", 0) < effort(s)["look"]


# ---- tools: the stores of the base, else the smith ----

def smith_of(ctx):
    """The base's smith: a resident at the same place who calls itself a smith, else one at the crafts' line now
    (worklines «M») — whom to ask for a tool, anyone may forge."""
    import village
    near = [(int(k), m) for k, m in ctx.members.items() if str(k).isdigit() and int(k) != ctx.id and int(k) in ctx.entries]
    for k, m in near:
        if "кузн" in village.calling(m).lower():
            return k
    for k, m in near:
        if worklines.ctx_line(ctx, k) == "M":
            return k
    return None


def ask_smith(ctx, rt, word, code, why):
    """An errand to the smith for one tool (errands.py, the same as a player's «ковать»), and a line to him; once in
    SMITH_AGAIN. A deed for the line, or None."""
    import errands
    asked = rt.flag("smith-asked") or {}
    smith = smith_of(ctx)
    if smith is None:
        if time.time()-float(asked.get("none") or 0) > SMITH_AGAIN:
            asked["none"] = time.time()
            rt.set_flag("smith-asked", asked)
            rt.note("кузнеца на базе нет: %s взять негде" % word)
            rt.ask(rt.brain, "Тебе нужен %s (%s), а на складах базы его нет и кузнеца на базе нет. Скажи игроку." % (word, why))
        return None
    mine = ctx.name(ctx.id)
    open_for_me = [e for e in errands.open_ones(ctx.data, smith) if e.get("word") == word and
                   str(e.get("for") or "").lower() == mine.lower()]
    if open_for_me or time.time()-float(asked.get(word) or 0) < SMITH_AGAIN:
        return None
    errands.request(ctx.data, smith, {"op": "add", "kind": "tools", "word": word, "n": 1, "quench": 0, "for": mine,
                                      "prio": 2, "t": round(time.time())})
    asked[word] = time.time()
    rt.set_flag("smith-asked", asked)
    who = ctx.name(smith)
    text = "%s, сделай мне, пожалуйста, %s: %s. На складах базы нет. Поручение у тебя в списке — подожду у мастерской." % (who, word, why)
    return routine.Deed("scout-ask-smith-" + code, "попросить кузнеца: %s" % word, ["tell", "player=" + who, "text=" + text],
                        quiet=True)


def tool_deeds(ctx, rt):
    """The prospecting pick (and a shovel, for the soil and gravel over the rock) from the stores of the base; none there —
    asked of the smith, and waited for by his workshop."""
    tools = (("prospectingpick", "щуп", "геологический молоток для замеров чанков", True),
             ("shovel", "лопата", "снимать землю и гравий над камнем", False))
    missing = [t for t in tools if not ctx.has(t[0])]
    for tool, word, why, need in missing:      # what the stores have first (the shovel while the smith forges the pick)
        d = routine.store_tool(ctx, tool)
        if d is not None:
            yield d
            return
    for tool, word, why, need in missing:
        d = ask_smith(ctx, rt, word, tool, why)
        if d is not None:
            yield d
            return
    for tool, word, why, need in missing:
        if need:
            # Waiting for it: by the smith (or the base's spot), not wandering off without a pick.
            smith = smith_of(ctx)
            at = (ctx.pos(smith) if smith else None) or ctx.center()
            here = ctx.pos()
            rt.st["current"] = {"key": "scout-wait-tool", "label": "жду %s от кузнеца" % word}
            if here and at and math.dist([here[0], here[-1]], [at[0], at[-1]]) > 12:
                yield routine.Deed("scout-wait-tool-go", "дойти до мастерской: жду %s" % word,
                                   ["goto", "x=%.1f" % at[0], "z=%.1f" % at[-1], "near=6"], quiet=True)
            return


def soil_from_store(ctx):
    """A deed taking plain soil (SOIL_CODES) from the base's stores, or None."""
    for code in SOIL_CODES:
        d = routine.store_exact(ctx, code, SOIL)
        if d is not None:
            return d
    return None


def soil_deed(ctx, rt):
    """Soil for digging gravel, taken from the base's stores when he is at the base and has none."""
    if ctx.count(r"^soil-") >= 2 or rt.flag("scout-soil-none", 0) > time.time():
        return None
    here = ctx.pos()
    if not here or math.dist([here[0], here[-1]], ctx.center()) > 80:
        return None
    d = soil_from_store(ctx)
    if d is None:
        rt.set_flag("scout-soil-none", time.time()+3600)
    return d


BAG_FULL = 15              # places taken (of 16) with which no station or pit is dug: the mod wants two free (ProbePit.cs)
NOSTORE = 3600             # a thing no store of the base had room for: not carried home for it again for so long
NOSTORE_RX = re.compile(r"no (store|chest|container) with room|nothing put|no container within")


def nostore(rt, code):
    """A thing the base's stores took none of a while ago (scout_store_failed): no walk home for it now."""
    return float((rt.flag("scout-nostore") or {}).get(code) or 0) > time.time()


def scout_store_failed(code):
    """The hook of a putaway that did not go: no room for it anywhere in the base's stores (by the census and the mod's own
    look by the store) — kept in the bag an hour, never walked home for again and again; a missed way is the routine's own
    retry (it sets the deed aside)."""
    def failed(r, c, msg):
        if NOSTORE_RX.search(str(msg or "")):
            kept = {k: v for k, v in (r.flag("scout-nostore") or {}).items() if float(v or 0) > time.time()}
            kept[code] = time.time() + NOSTORE
            r.set_flag("scout-nostore", kept)
    return failed


def putaway(code, n, label):
    """Into a store of the base with room, by the census (macros putaway: where the same lies, else a chest with room; the
    walk there is the order's own) — not the mod's bare `store`, which looks only 16 m round where he stands (e490, 25.10
    15:14–15:24 live: «no store with room for peatbrick within 16 m» 33 m from the chest that took the 22 a minute later)."""
    return routine.Deed("scout-store-" + code, label, ["putaway", code, "n=%d" % n], ok=r"put [1-9]", quiet=True,
                        fail=scout_store_failed(code))


SOUL_FULL = 14             # a soul's bag: put away from so many places taken (its own things fill it — a station wants two)
# (a bare code too: the tongs are «tongs» — 31.10 Железный Брод: «сдать на склад деревни: tongs ×1»)
SOUL_KEEP = re.compile(items.tool_rx(items.tools("spear", "bow", "sling", "torch", without=("wrench",)), "(-|$)").pattern
                        + "|^firestarter")


def stores_shut(ctx):
    """The village's stores have no place by the census (or a storeall found none lately and the census does not know):
    a putaway there is refused before it is tried."""
    try:
        import occupation
        free, full = occupation.stores_room(ctx)
    except Exception:      # noqa: BLE001
        return False
    return (free is not None and free <= 0) or (free is None and bool(full))


def _deep_mine(ctx):
    """The resident has a deep mine begun (oredeep: its stair wants torches), not the scouting alone."""
    try:
        import oredeep
        return bool(oredeep.active(ctx))
    except Exception:      # noqa: BLE001
        return False


def bag_deeds(ctx, rt, soul=False):
    """What the bag fills up with on the way (a stone, sticks, flowers the tidying of a pit took): into the base's stores
    when it is nearly full — the pit wants two free places for its drops. Returns True (the generator's value) when the bag
    is too full to dig and nothing in it can go anywhere now: the survey waits, and he says why (e490: «вернуться на
    базу: сумка полна» done, the store refused, the walk out to the chunk, and back, every 10–15 s for an hour).
    soul: a resident's bag on the occupation (27.10 Железный Брод: Мирослав's held logs, sticks, pots, a mould, a crucible
    and his tools) — its tools and food stay, the biggest heaps go to the village's stores first, only what makes room for
    a station (SOUL_FULL), and no question to the agent: the occupation ends with the why (rt.st current) instead."""
    here = ctx.pos()
    home = here and math.dist([here[0], here[-1]], ctx.center()) <= 60
    # The soil of the old pits and the stations (ProbePit.cs leaves its galleries' spare soil in them; before 25.10 it came
    # to the bag) over a stack and a half: the rest to the stores whenever he is at the base — not only with the bag nearly
    # full (e479, 24.10 00:0x live: 130 soil in three places, 153 the next morning, the bag never at 13 places).
    soil, gravel = {}, {}
    for c, n in ctx.bag():
        if c.startswith("soil-"):
            soil[c] = soil.get(c, 0)+n
        elif c.startswith("gravel-"):
            gravel[c] = gravel.get(c, 0)+n
    extra = []
    # Over a stack and a half, or, with the places running out (SOIL_TIGHT taken), over what the stairs are filled from
    # (SOIL_KEEP + 16): e494, 10.11 — Горазд's soil stood at 90–96 for hours with 3 places free, under the 96.
    if sum(soil.values()) > (96 if ctx.used() < SOIL_TIGHT else SOIL_KEEP+16):
        c = max(soil, key=soil.get)
        extra.append((c, min(soil[c], sum(soil.values())-SOIL_KEEP)))
    if sum(gravel.values()) > GRAVEL_MAX:
        c = max(gravel, key=gravel.get)
        extra.append((c, min(gravel[c], sum(gravel.values())-GRAVEL_KEEP)))
    now = time.time()
    aside = rt.st.get("aside") or {}

    def can_go(code):
        return aside.get("scout-store-" + code, 0) <= now and not nostore(rt, code)
    if ctx.used() < (SOUL_FULL if soul else 13):
        if extra and home and can_go(extra[0][0]) and not (soul and stores_shut(ctx)):
            code, n = extra[0]
            yield putaway(code, n, "сдать на склад базы лишнюю землю: %s ×%d" % (code, n))
        return False
    keep = re.compile(r"^(prospectingpick-|shovel-|pickaxe-|soil-|gravel-|forestfloor-|torch-)")
    # The makings of the mine's torches while it has not two lit (minework.provisions: 4 sticks, 8 dry grass) stay: 01.11
    # Железный Брод №29 — Велимир put his 4 sticks into the store, the torches took them back, and put them again
    torch = re.compile(r"^(stick|drygrass)$") if soul and ctx.count(r"^torch-.*-lit-") < 2 and _deep_mine(ctx) else None
    junk = [(c, n) for c, n in ctx.bag() if not keep.search(c) and not (torch and torch.search(c))
            and not (soul and (SOUL_KEEP.search(c) or routine.FOOD.search(c)))] + extra
    if soul:
        junk.sort(key=lambda cn: -cn[1])
    # Only what may go now: a thing the stores had no room for (or its putaway set aside) is no reason to walk home — the
    # walk was «done», the store refused, and the survey's walk took him out again (e490). And nothing at all to the
    # village's stores the census sees full (31.10 Железный Брод №22: «сдать на склад деревни» of the firewood, the hides,
    # two molds, the crucible, the tongs, one after another, each «no store with room» — eleven failures the soul read as
    # «девять неудач подряд» and refused the scouting before the tree «место в сумке» was reached): its ways at once.
    shut = soul and stores_shut(ctx)
    ready = [] if shut else [(c, n) for c, n in junk if can_go(c)]
    if not ready:
        if ctx.used() < BAG_FULL:
            return False                    # two places free: the survey goes on with what is in the bag
        if soul:
            # The stores full: the village's other ways to make room before the scouting ends «девать некуда» — the junk
            # out, the logs onto the stack, the firewood onto the woodpile (another one beside a full one), a new store, a
            # spare stack to a neighbour: the tree «место в сумке», as the deep mine's stair has it (oredeep.room_deed;
            # 31.10 Железный Брод №22: Мирослав's 24 firewood, 4 logs and 19 soil with the woodpile and the baskets full —
            # «станции проб нужны два свободных места», and the starosta emptied his bag by hand).
            try:
                import oredeep
                d = oredeep.room_deed(ctx, rt)
            except Exception:      # noqa: BLE001
                d = None
            if d is not None:
                yield d
                return False
        held = sorted({c for c, n in junk}) or sorted({c for c, n in ctx.bag()})
        why = "сумка полна (%d из 16), а %s на складах %s девать некуда" % (
            ctx.used(), ", ".join(held[:4]) or "вещам", "деревни" if soul else "базы")
        rt.st["current"] = {"key": "scout-bag-full", "label": "жду места на складе: " + why}
        if soul:
            return True
        if float(rt.flag("scout-bag-asked") or 0) < now - NOSTORE:
            rt.set_flag("scout-bag-asked", now)
            rt.note(why)
            rt.ask(rt.brain, "Разведка стоит: %s, а без двух свободных мест в сумке ни станции, ни ямки не выкопать. "
                             "Освободи место: найди, куда положить (склад, сундук с местом), или скажи игроку." % why)
        return True
    where = "деревни" if soul else "базы"
    if here and math.dist([here[0], here[-1]], ctx.center()) > 60:
        yield ms.walk(ctx, "scout-home-bag", "вернуться в %s: сумка полна" % ("деревню" if soul else "на базу"), ctx.center(),
                      fail=mw.walk_missed)
        return False
    code, n = ready[0]
    yield putaway(code, n, "сдать на склад %s: %s ×%d" % (where, code, n))
    return False


def news_deeds(ctx, rt, s):
    """One line to the base's chat for a ring finished (not one per chunk: each line wakes every agent of the place)."""
    # The ring told is the routine's own flag, set as the line goes: kept in the survey it was lost at every save of the
    # survey's older copy, and the line went 161 times in 10 minutes (22.10 17:0x live, the base's chat).
    told = int(rt.flag("ringTold") or 0)
    ring = ms.Rings.ring_of(s.get("index", 0))
    done = ring - 1
    if done < 1 or done <= told:
        return
    rt.set_flag("ringTold", done)
    rt.save()
    rows = summary(ctx.data, ctx.id, rings=done)
    text = "Обошёл кольцо %d чанков от базы (%d м): %s." % (done, done*ms.CHUNK_SIZE, rows or "руды с хорошим содержанием не нашёл")
    yield routine.Deed("scout-news-%d" % done, "рассказать на базе, что нашёл на кольце", ["say", "to=place", "text=" + text],
                       quiet=True)


def summary(data, bot, rings=None):
    """«медь хорошая ×2, сфалерит высокая ×1» — the best grades of the readings so far (Хорошая and over)."""
    names = {v: k for k, v in mw.read(os.path.join(os.path.dirname(__file__), "mineral_names.json"), {}).items()}
    best = {}
    for r in mw.read(mw.folder(data, bot)/"mine-ledger.json", {}).get("readings", []):
        for row in ms.density(r):
            if row["grade"] >= 2:
                k = row["ore"]
                best.setdefault(k, []).append(row["grade"])
    out = ["%s до «%s» ×%d" % (names.get(k, k), ms.GRADES[max(v)].lower(), len(v)) for k, v in
           sorted(best.items(), key=lambda kv: -max(kv[1]))]
    return ", ".join(out[:6])


def plan(ctx, rt):
    """The scout's deeds, most needed first."""
    import minecover
    if not ctx.body() or time.time()-ctx.state().get("ts", 0) > 15:
        return
    d = routine.unstuck_deed(ctx, rt)
    if d is not None:
        yield d
    s = ms.state(ctx)
    pit = s.get("pit")
    if pit:
        # An open pit is closed (or dug on) before anything else: never left open for a walk home.
        yield from minecover.plan(ctx, rt)
        return
    if (yield from bag_deeds(ctx, rt)):
        return                              # too full to dig, nothing can go: no walk out to a chunk to fail there
    tools = list(tool_deeds(ctx, rt))
    if tools or not ctx.has("prospectingpick"):
        yield from tools
        return
    d = soil_deed(ctx, rt)
    if d is not None:
        yield d
    yield from news_deeds(ctx, rt, s)
    yield from ms.plan(ctx, rt)


# ---- the survey as a soul's occupation «разведка руды» (occupation.py CATALOG) ----

def occupation_refuse(data, bot):
    """Why this resident's miner.json is not the occupation's to set (a miner's mines or goal, the base's scout), or None."""
    p = mw.profile(data, bot)
    if p.get(OCC):
        return None
    if p.get("scout"):
        return "ты разведчик базы: замеры кольцами ведёт твой распорядок сам («шахтёр» — где ты в обходе)"
    own = [m for m in p.get("mines") or [] if not m.get("deep")]       # (a soul's deep mine, oredeep.py, is no miner's)
    deep = any(m.get("deep") and m.get("id") == p.get("active") for m in p.get("mines") or [])
    if own or p.get("goal") or (p.get("active") and not deep) or p.get("enabled"):
        return "у тебя свой шахтёрский профиль (шахта, цель) — разведку ведёт он («шахтёр»)"
    return None


def occupation_on(ctx):
    """miner.json for the occupation: the survey's flags (minesurvey.scouting) and its rings' centre — the village's (the
    yard round its buildings and plots is never dug, yard()). Written at its looks, taken off as it ends."""
    p = mw.profile(ctx.data, ctx.id)
    c = ctx.center()
    want = {"scout": True, "enabled": True, OCC: True, "center": [int(c[0]), int(c[-1])]}
    if all(p.get(k) == v for k, v in want.items()):
        return
    p.update(want)
    p["since"] = round(time.time())
    mw.save_profile(ctx.data, ctx.id, p)


def occupation_off(data, bot):
    """The occupation is over: the survey's flags off (its ledger kept — the next «разведка руды» goes on from the same
    ring). Left on, they would hold off what the scout's flag holds off for a miner: a shown place, a vein's plan."""
    p = mw.profile(data, bot)
    if not p.get(OCC):
        return
    for k in ("scout", "enabled", OCC):
        p.pop(k, None)
    p["ended"] = round(time.time())
    mw.save_profile(data, bot, p)


def ore_text(row, origin):
    names = {v: k for k, v in mw.read(os.path.join(os.path.dirname(__file__), "mineral_names.json"), {}).items()}
    return "%s (%s) — %s, %g‰ у %d %d" % (WANTED.get(row["ore"], row["ore"]), names.get(row["ore"], row["ore"]),
                                           row["label"].lower(), row["ppt"], origin[0], origin[-1])


def reading_found(rt, ctx, result):
    """A full reading of the scout (minesurvey.receipt) with tin or iron ore «Хорошая» or better: on the board of his place
    (village.ore_found: done «ore-<руда>», finds «ore <руда>», a line of the log), and for a soul on the occupation a line
    to the village in his own voice (ore_say_deeds) — once a place, not again for the same reading. Not only «Хорошая»:
    the floor falls as the search drags on (oredeep.min_grade, 27.10), with the caveat in the words."""
    if not result.get("origin"):
        return []
    import oredeep
    eff = oredeep.effort(ctx)
    floor = oredeep.min_grade(ctx, eff)
    good = sorted((r for r in ms.density(result) if r["ore"] in WANTED and r["grade"] >= floor and r["ppt"] > 0),
                  key=lambda r: (r["grade"], r["ppt"]), reverse=True)
    if not good:
        return []
    origin = result["origin"]
    b = village.load(ctx.data)
    vid = village.place_of(b, ctx.id)
    who = ctx.name(ctx.id)
    told = []
    for row in good:
        text = oredeep.words(dict(row, origin=origin, low=row["grade"] < oredeep.GOOD, eff=eff))
        if village.ore_found(ctx.data, vid, ctx.id, who, row["ore"], origin, row["grade"], row["label"], row["ppt"], text):
            told.append(row)
    if told and rt is not None and mw.profile(ctx.data, ctx.id).get(OCC):
        say = list(rt.flag("scout-ore-say") or [])
        say.append("Щуп показал руду: %s. Записал на доску деревни." % "; ".join(ore_text(r, origin) for r in told))
        rt.set_flag("scout-ore-say", say[-3:])
    return told


def ore_say_deeds(ctx, rt):
    """The village hears of the find from the scout himself (a line to its chat, once)."""
    say = list(rt.flag("scout-ore-say") or [])
    if not say:
        return

    def said(r, c, msg, text=say[0]):
        r.set_flag("scout-ore-say", [t for t in (r.flag("scout-ore-say") or []) if t != text])
    yield routine.Deed("scout-ore-say", "сказать деревне о находке руды", ["say", "to=place", "text=" + say[0]],
                       done=said, fail=said, quiet=True)


def chunk_tag(s):
    """The chunk's part of its deeds' keys (minesurvey.plan: miner-survey-travel-c16002_16055-a1, …-station-c…-0)."""
    return "c%d_%d" % tuple(s["chunk"]) if s.get("chunk") else None


def _of_chunk(key, tag):
    return bool(tag) and re.search(r"-%s(?:-|$)" % re.escape(tag), str(key or "")) is not None


def held_here(ctx, rt, occ, d):
    """A step of the chunk measured now that the occupation will not take: tried by it (occupation.settled — the same
    answer SAME_DONE times), or set aside longer than it waits with nothing to do (occupation.EMPTY_GRACE)."""
    import occupation
    if d is None or not str(d.key).startswith("miner-survey-"):
        return False
    if not _of_chunk(d.key, chunk_tag(ms.state(ctx))):
        return False
    if d.key in ((occ.get("detail") or {}).get("tried") or []):
        return True
    return (rt.st.get("aside") or {}).get(d.key, 0) > time.time() + occupation.EMPTY_GRACE


def forget_tried(rt, occ, tag):
    """The chunk left for its next try: its steps offered again then (the occupation's «tried» is of this try)."""
    import occupation
    stamp = occ.get("started")

    def fn(o):
        if not occupation.running(o) or o.get("started") != stamp:
            return False
        det = o.get("detail") or {}
        left = [k for k in det.get("tried") or [] if not _of_chunk(k, tag)]
        if left == (det.get("tried") or []):
            return False
        det["tried"] = left
    occupation.update(rt.data, rt.id, fn)
    aside = rt.st.get("aside") or {}
    for k in [k for k in aside if _of_chunk(k, tag)]:
        aside.pop(k, None)
    det = occ.get("detail") or {}
    if det.get("tried"):
        det["tried"] = [k for k in det["tried"] if not _of_chunk(k, tag)]


def occupation_deeds(ctx, rt, occ, cannot, finished):
    """The deeds of «разведка руды»: the base scout's survey (кольца чанков от центра деревни, a station of probes in each,
    its place found by the code) from the village's routine. cannot(why) / finished(what): the occupation's own ends."""
    import minecover
    if ctx.center() is None:
        c = ((ctx.members.get(str(ctx.id)) or {}).get("camp") or (getattr(ctx, "board", None) or {}).get("baseSpot")
             or (occ.get("detail") or {}).get("at"))
        if not c:
            raise cannot("не знаю, от какого места вести кольца: нет ни деревни, ни своего места")
        ctx.center = lambda c=[c[0], c[-1]]: c
    why = occupation_refuse(ctx.data, ctx.id)
    if why:
        raise cannot(why)
    if not ctx.has("prospectingpick"):
        raise cannot("нет щупа (геологического молотка) в сумке или в руке")
    if (occ.get("detail") or {}).get("dry"):
        # The dispatcher's dry look (villageneeds.doable): nothing written — miner.json's flags would stay with no
        # occupation to take them off, the ledger's place would move.
        yield routine.Deed("scout-dry", "разведка руды", ["status"], quiet=True)
        return
    occupation_on(ctx)
    yield from ore_say_deeds(ctx, rt)
    import beastwatch
    beware = beastwatch.wild_refuse(ctx.data, ctx.id, ctx.state(), ctx.pos())
    if beware:
        raise cannot("разведку руды отложил(а): %s; вернусь к ней позже" % beware)
    s = ms.state(ctx)
    if s.get("pit"):
        # An open pit of an earlier try is closed (or dug on) before anything else.
        yield from minecover.plan(ctx, rt)
        return
    if (yield from bag_deeds(ctx, rt, soul=True)):
        raise cannot(((rt.st.get("current") or {}).get("label") or "сумка полна").replace("жду места на складе: ", "") +
                     ": станции проб нужны два свободных места — освободи их (склад, сундук, отдать соседу)")
    if not (ctx.has("shovel") or ctx.has("pickaxe")):
        d = routine.store_tool(ctx, "shovel") or routine.store_tool(ctx, "pickaxe")
        if d is None:
            raise cannot("нужна лопата или кирка: станция проб копает ступени к камню, а на складах их нет")
        yield d
        return
    if not ctx.has("pickaxe") and "needs a pickaxe" in " ".join(s.get("stationWhy") or []) \
            and float(rt.flag("scout-pick-asked") or 0) < time.time() - 1800:
        # The rock of the chunk wants a pickaxe the shovel is not (27.10 stand: «rock-shale … needs a pickaxe of tier 2 (I
        # have none)» at four places running): one from the village's stores, then the stations again.
        rt.set_flag("scout-pick-asked", time.time())
        # None in the stores: asked of the neighbours on the board (24.11 «Проба» e285: Гостомысл with shovels only, the
        # cracked shale of the chunks wanting a pickaxe of tier 2 — the stations planned round it since, the want for later).
        d = routine.store_tool(ctx, "pickaxe") or routine.want_once(ctx, "pickaxe", 1, "на разведку руды: треснувший камень над скалой")
        if d is not None:
            yield d
            return
    got = False
    stales = 0
    for _ in range(3 + SKIP_LOOK):
        stale = None
        s = ms.state(ctx)
        before = (s.get("index", 0), len(s.get("visits") or []))
        for d in ms.plan(ctx, rt):
            if held_here(ctx, rt, occ, d):
                stale = d
                break
            # A dangerous beast met by this chunk lately (seen, struck or killed a resident — beastwatch.py, 26.11 «Проба»
            # e4): the chunk waits for its next try, as a player comes back to the place later; the rings go on.
            beast = beastwatch.on_way(ctx.data, ctx.pos(), beastwatch.deed_point(d.argv))
            if beast is not None:
                d.label = "%s — %s" % (d.label, beastwatch.words(ctx.data, beast, ctx.pos()))
                stale = d
                break
            got = True
            yield d
        if stale is None:
            s = ms.state(ctx)
            if got or (s.get("index", 0), len(s.get("visits") or [])) == before:
                break
            # The plan passed a chunk over without a step (the yard, the village's protected middle: 16.11 «Проба»
            # e178, Гостомысл's ring 1 — five chunks in five looks, then «делать было нечего» before ring 2): the next
            # chunk at the same look, as a player walks on past the houses.
            continue
        stales += 1
        if stales > 3:
            break
        # A step of this chunk the occupation will not offer again (done the same way three times, or set aside past its
        # wait for «nothing to do»): this chunk waits for its next try, the rings go on — never the whole occupation over
        # for one chunk (31.10 Железный Брод №21: «уже пробовал(а) и не вышло: подойти к центру чанка для замера»).
        s = ms.state(ctx)
        tag = chunk_tag(s)
        ms.next_site(ctx, s, "не вышло: %s — ждёт повторного захода" % stale.label)
        forget_tried(rt, occ, tag)
    if not got:
        route = ms.Rings(ctx.center(), int(mw.profile(ctx.data, ctx.id).get("rings", RINGS)))
        s = ms.state(ctx)
        if s.get("index", 0) >= len(route) and not s.get("retry"):
            raise finished("обошёл все %d колец чанков" % route.rings)


class ScoutCtx(routine.Ctx):
    """A look of the routine for the scout: his centre is the base's (or his profile's) spot, and night is no night."""

    def __init__(self, data, bot, entries):
        super().__init__(data, bot, entries)
        self._center = center(data, bot, self.board)

    def center(self):
        return self._center

    def hut_center(self, bid=None):
        return self._center

    def night(self):
        return False


class ProspectorRoutine(routine.Routine):
    day_marks = []              # no clock wakes: the code does the day, the agent is woken by words and real troubles

    def _regen_hook(self, job, good):
        """The hook of a job begun before a restart, from its key (minework knows the survey's and the pit's)."""
        if job.get("id") in (None, "now") or not job.get("key"):
            return None
        try:
            return mw.recover_hook(job, good)
        except Exception:      # noqa: BLE001
            return None

    def _failed(self, job, msg, brain):
        """As any routine's, but a step of the survey or of a pit waits two minutes at most: its hook moves the place on
        (another side, another approach, the next chunk), and the half hour a village sets a quiet deed aside for after two
        failures stood the scout still for it."""
        super()._failed(job, msg, brain)
        key = job.get("key") or ""
        # Not once the same step has failed three times in a row: then the routine's own «откладываю на N мин» holds (e472,
        # 23.10 22:24–22:32 live: «откладываю на 240 мин», and the same «выйти из разведочной ямки» two minutes later, ×8).
        if key.startswith("miner-") and self.st["aside"].get(key, 0) > time.time()+120 \
                and (self.st.get("streak") or {}).get(key, 0) < 3:
            self.st["aside"][key] = time.time()+120

    def pit_held(self, now):
        """Until when the pit's steps wait, or 0: a step of it set aside from outside (the overseer's or the panel's `routine
        skip miner-cover-restore 240`) holds every step of that pit — the walk to the stand it is filled from too (22.10
        16:30–16:32 live: the filling of the pit in the base's yard set aside for 240 min, and three times «встать на
        ступень ямки, откуда копал» took Горазд back through the gate into the yard he had been carried out of)."""
        edits = self.st.get("aside-edits") or {}
        until = max([float(e.get("until") or 0) for k, e in edits.items() if k.startswith("miner-cover-")] + [0])
        return until if until > now else 0

    def line(self):
        out = super().line()
        try:
            out += "; " + status_line(self.data, self.id)
        except Exception:      # noqa: BLE001 — a line, never the turn
            pass
        return out

    def tick(self, brain, entries):
        self.brain = brain
        self.take_outside()
        now = time.time()
        if now < self.next_at or self.busy() or self.paused():
            return
        self.next_at = now + routine.TICK
        job = self.st.get("job")
        if job:
            if not self.recovered:
                self.recovered = True
                self.recover(entries, brain)
                return
            ctx = routine.Ctx(self.data, self.id, entries)
            free = not ctx.busy()
            self.free_seen = self.free_seen + 1 if free else 0
            if now - job["at"] > routine.JOB_TIMEOUT or (self.free_seen >= 3 and now - job["at"] > 120):
                self.note("итог не пришёл: %s" % job["label"])
                self._release(job)
                self.st["job"] = None
                self.save()
            return
        self.recovered = True
        if not profile(self.data, self.id):
            return
        ctx = ScoutCtx(self.data, self.id, entries)
        ctx.rt = self
        e = ctx.entries.get(self.id)
        if e:
            self.events_path = os.path.join(self.data, *e["events"].split("/"))
        if not ctx.body() or now - ctx.state().get("ts", 0) > ctl.SERVER_SILENT or ctx.center() is None:
            return
        if ctx.body().get("task"):
            return                          # busy with an order of its agent or the admin
        self.last_ctx = ctx
        off = routine.admin_off(self.data, self.id)
        deed = None
        ledger = mw.folder(self.data, self.id) / "mine-ledger.json"
        # A step of a pit or a place decided with no order to the body (snow or a gap skipped, a pit closed, a place given
        # up) changes the ledger and yields nothing: the next step at once, not after 20 s — by then the look was stale and
        # taken again (22.10 17:04–17:09 live: a look, 22 s standing, a look again, at nearly every cell of a pit).
        held = self.pit_held(now)
        for _ in range(8):
            try:
                stamp = ledger.stat().st_mtime_ns
            except OSError:
                stamp = None
            for d in self._guarded(routine.life_first(ctx, self, plan(ctx, self))):     # (Д5 step 5: danger, body first)
                if d is None or self.st["aside"].get(d.key, 0) > now or (held and d.key.startswith("miner-cover-")):
                    continue
                if off and any(d.key == k or d.key.startswith(k + "-") for k in off):
                    continue
                deed = d
                break
            try:
                moved = ledger.stat().st_mtime_ns != stamp
            except OSError:
                moved = False
            if deed is not None or not moved:
                break
        if deed is None:
            if held:
                self.st["current"] = {"key": "scout-pit-held", "label": "ямка ждёт: засыпку отложили до %s" %
                                      time.strftime("%H:%M", time.localtime(held))}
            elif self.st.get("current", {}).get("key") not in ("scout-wait-tool", "scout-bag-full"):
                self.st["current"] = {"key": "scout-idle", "label": "разведка: дел сейчас нет"}
            self.next_at = now + 20
            self.save()
            return
        self.st["current"] = {"key": deed.key, "label": deed.label}
        if deed.fn is not None:
            try:
                deed.fn(ctx)
                self.note("сделано: %s" % deed.label)
            except Exception as ex:      # noqa: BLE001
                self.note("не вышло: %s — %s" % (deed.label, ex))
                self.st["aside"][deed.key] = now + 300
            self.save()
            return
        self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
        self.thread.start()


def status(data, bot):
    """The scout's progress for the panel and his agent: ring, chunks measured, waiting ones."""
    b = mw.read(mw.folder(data, bot)/"mine-ledger.json", {}) or {}
    s = b.get("survey") or {}
    failed = s.get("failed") or {}
    p = mw.profile(data, bot)
    rings = int(p.get("rings", RINGS))
    return {"ring": ms.Rings.ring_of(s.get("index", 0)), "rings": rings, "index": s.get("index", 0),
            "total": (2*rings+1)**2, "measured": s.get("measuredN", 0),
            "failed": {k: v for k, v in failed.items()}, "chunk": s.get("chunk"), "retry": s.get("retry"),
            "samples": len(s.get("samples", [])), "pit": bool(s.get("pit"))}


def status_line(data, bot):
    st = status(data, bot)
    waiting = sum(1 for f in st["failed"].values() if f.get("tries", 0) < len(EFFORT) and not f.get("never"))
    return "разведка: кольцо %d из %d, замерено чанков %d, ждут повторного захода %d%s" % (
        st["ring"], st["rings"], st["measured"], waiting,
        ", сейчас повторно чанк %s" % st["retry"] if st["retry"] else "")
