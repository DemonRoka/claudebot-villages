"""Деревца ремёсел (Пакет И деревцев умений, docs/skill-trees.md §3.4–3.5 и §8 п. 4, 7; 23.10).

23.10: «небольшими логическими деревцами, которые сможет дёргать сам агент». The trees of clay, the kiln,
charcoal and copper, over what the body and the routine already do — nothing here digs, forms, fires or smelts by
itself:

    глина, лопата, земля          the routine's gather_land / from_store, the body's `tool shovel`, `digup`
    сырой котелок / миска / …     `form what=… clay=…` (hidden: a step of the fired one)
    котелок, миска, тигель,        from the store; out of one's own kiln (taken when fired, waited for while it burns);
    форма кирки / топора / …       else formed and fired: `kiln fuel=firewood` — a kiln not full yet waits for one more
                                   piece formed now (skilltree.LATER «batch»: a crucible and a pot in one kiln, up to four
                                   quarter pieces; a tool mold is fired alone, as the game sets it — eng-zima on the stand)
    обжиг                          every raw piece in the bag fired and taken out (kilns side by side burn at once)
    угольная яма, уголь            a pit of 1–2 cells by the coal wanted (`scan` for a place, `dig`, `яма заложить`,
                                   `яма разжечь`), waited for, dug out (`яма выкопать`)
    самородки                      the store, else routine.copper_nuggets (ore crushed, bits on the ground, the vein, the pan)
    отливка кирки / …              `smelt metal=copper mold=toolmold-*-fired-<вид> take=true` with tongs in the left hand
    медная кирка / …               `craft` the head onto a stick
    клещи, кострище                `craft tongs`; a firepit near (`campfire build=true`)

State nodes, as a player knows them — the eyes (state.json sight), its own memory and the village's (poi.json, works.json
of the mod: who lit which kiln or pit and how it stands), never the map:

    kilns(ctx) / pits(ctx)         one's own kilns and charcoal pits: [{pos, state burning|ready|out|gone, what, until}]
    kiln_near(ctx, r=16)           a pit kiln in sight
    water_near(ctx, r=32)          water in sight
    station_near(ctx, kind, r=16)  a quern, a table, an anvil, a forge in sight
    bag_room(ctx, places=2)        so many places free in the bag
and the trees «вода рядом», «место в сумке», «жернова рядом», «стол рядом», «наковальня рядом», «горн рядом».
"""
import json
import math
import os
import re
import time

import geom
import items
import materials
import skilltree as S
from skilltree import Tree, Way, tree, _count, _has, _sight, _routine, _fire_near, _hearth

KILN_NEEDS = [("сухая трава", 10), ("палки", 8), ("дрова", 4), ("огниво", 1)]      # one pit kiln (ORDERS.md kiln)
QUARTER = r"^(bowl|claypot|crucible|crock|flowerpot)-[a-z]+-raw$"     # four to a kiln (the game's Quadrants)
MOLD_RAW = r"^toolmold-[a-z]+-raw-"                                    # alone in a kiln (SingleCenter)
INGOT_RAW = r"^ingotmold-[a-z]+-raw$"                                  # two to a kiln
RAW_WARE = r"^(bowl|claypot|crucible|crock|flowerpot|toolmold|ingotmold)-[a-z]+-raw"
# «глина» of the trees is red or blue: the fire clay is kept for the oven and fire bricks (materials.py, 15.11:
# bowls, molds and crucibles had been formed of it) — a goal of clay-fire goes to the chain planner (flint calcined).
CLAY = r"^clay-(red|blue)$"
PILE = 32                   # firewood a charcoal pit's cell takes
COAL_CELL = 5               # charcoal a cell gives at least (the stand 23.10: 7 from one, then 5 — the game's 75–100 %)
PIT_SOIL = 6                # soil a pit of 1–2 cells is covered with (the lid's sides and top, a gap)
STATIONS = {"жернова": r"^quern", "стол": r"^(table|woodtable)", "наковальня": r"^anvil", "горн": r"^forge"}


class _Probe:
    """A routine's flags for a look with none (`хочу` asks ready() without a routine): nothing set aside, nothing kept."""

    def __init__(self):
        self.st = {"aside": {}, "flags": {}}
        self.data, self.id = None, None

    def flag(self, k, default=None):
        return self.st["flags"].get(k, default)

    def set_flag(self, k, v):
        self.st["flags"][k] = v

    def ask(self, *a, **k):
        pass

    def note(self, *a, **k):
        pass


def _rt(ctx, rt=None):
    return rt if rt is not None else getattr(ctx, "rt", None)


def _pos(ctx):
    try:
        return ctx.pos()
    except Exception:      # noqa: BLE001
        return None


def _d2(a, b):
    return geom.flat(a, b)


# ---- state nodes (§8 п. 4) ----

def seen(ctx, rx, r):
    """The nearest thing in sight whose code matches rx within r: its [x, y, z], or None."""
    me = _pos(ctx)
    best = None
    for s in _sight(ctx):
        what = str(s.get("what") or "") if isinstance(s, dict) else ""
        q = s.get("pos") if isinstance(s, dict) else None
        if not re.match(rx, what) or not isinstance(q, list) or len(q) < 3:
            continue
        d = s.get("d") if isinstance(s.get("d"), (int, float)) else (_d2(q, me) if me else None)
        if d is not None and d <= r and (best is None or d < best[0]):
            best = (d, q)
    return [int(math.floor(c)) for c in best[1][:3]] if best else None


def kiln_near(ctx, r=16):
    return seen(ctx, r"^pitkiln", r)


def water_near(ctx, r=32):
    return seen(ctx, r"^(water|lakeice)$", r)


def station_near(ctx, kind, r=16):
    return seen(ctx, STATIONS.get(kind, kind), r)


def bag_room(ctx, places=2):
    try:
        return ctx.used() <= 16 - places
    except Exception:      # noqa: BLE001
        return True


def _works_file(ctx):
    return os.path.join(getattr(ctx, "data", "") or "", "claudebots", "works.json")


def _mod_works(ctx, kind="kiln"):
    """The positions of the kilns this resident lit as the mod lists them (works.json), or None when the list is not there
    (an older mod, a file unreadable at this moment): then nothing is concluded from its silence. For charcoal — the pits
    anyone lit: a pit a neighbour lit is one's own note too («is lit already»), and the mod keeps it under the neighbour."""
    try:
        import works
        raw = works._read(_works_file(ctx))
        if not isinstance(raw, dict) or not isinstance(raw.get("works"), list):
            return None
        rows = works.of_bot(ctx.data, ctx.id) if kind == "kiln" else works.rows(ctx.data)
        return {tuple(w["pos"]) for w in rows if w.get("kind") == kind}
    except Exception:      # noqa: BLE001
        return None


def _own(ctx, kind):
    """One's own kilns (kind kiln) or charcoal pits (charcoal): the mod's list (works.json, Ready.cs) and what the trees
    noted themselves when they lit one (a mod without that list, or one not written yet); a noted one past its time is
    taken for ready."""
    out = {}
    rt = _rt(ctx)
    modlist = _mod_works(ctx, kind) if kind in ("kiln", "charcoal") else None
    for w in (rt.flag("tree-works") or []) if rt is not None else []:
        if w.get("kind") != kind or not isinstance(w.get("pos"), list):
            continue
        if kind == "charcoal" and modlist is not None and tuple(w["pos"]) not in modlist \
                and time.time() > float(w.get("until") or 0) + float(w.get("grace") or PIT_NOTE_GRACE):
            # «Ready» by the clock alone, for a pit the mod does not list (22.11 «Проба»: two notes of 14–15.11 read «ready»
            # for a week after the charcoal was dug out and the hole filled — «своя угольная яма: есть», «выкопать уголь»
            # at grassy soil, and no new pit was ever begun). The mod lists a lit pit till its charcoal is out (Ready.cs);
            # a note it does not know is waited out to its end, then dropped.
            continue
        if kind == "kiln" and modlist is not None and w.get("state") in ("burning", "ready") and tuple(w["pos"]) not in modlist \
                and time.time() - float(w.get("t") or 0) > 180:
            # The mod keeps every kiln this resident lit in works.json and drops one when its pit is emptied (Ready.cs
            # WorksTick): a note of ours that the list no longer has was taken out — by the resident's hand, by a neighbour,
            # by a take of the routine — and «ready» by the clock sent a take at an empty pit («nothing lies at», 21.11 e264,
            # Марфа: ×8 in a row, the streak rested the deed for hours, the real kilns with it).
            continue
        w = dict(w)
        if w.get("state") == "burning" and time.time() > float(w.get("until") or 0):
            w["state"] = "ready"
        out[tuple(w["pos"])] = w
    if os.path.exists(_works_file(ctx)):
        try:
            import works
            for w in works.of_bot(ctx.data, ctx.id):
                if w.get("kind") == kind:
                    out[tuple(w["pos"])] = w
        except Exception:      # noqa: BLE001
            pass
    if kind == "kiln":
        for w in _laid_raw(ctx):
            out.setdefault(tuple(w["pos"]), w)
        # «ready» by a noted time, yet the mod answered «still burns» for this pit (15.11 e125, Марфа: tree-kiln-take ×5 at
        # 48778 112 60688 while it fired): burning until the end the mod named — taken then, not tried again
        try:
            import kilnsite
            for k, w in list(out.items()):
                if w.get("state") == "ready":
                    left = kilnsite.burn_left(ctx, w["pos"])
                    if left > 0:
                        out[k] = dict(w, state="burning", until=time.time() + left + 20)
        except Exception:      # noqa: BLE001
            pass
    return sorted(out.values(), key=lambda w: (w.get("state") != "ready", float(w.get("until") or 0)))


def _laid_raw(ctx):
    """Raw pieces lying in a pit of the village, not lit: [{kind kiln, pos, what, state «unlit», fuel}] by the census (13.11
    «Проба», Василиса: two raw molds laid in the pits at 48770 112 60680, the kiln lacked sticks — the goal's watch counted
    «сырая форма топора: 0», saw none of its own in a pit and went for clay to form a new mold; the pit waited unlit). The
    mod's pit that is begun but not lit is a ground storage of raw pieces; one lit is in works.json already. Crockery on a
    table is fired, so only raw wares count."""
    out = []
    try:
        import stocks
        c = stocks.census(getattr(ctx, "data", None))
        homes = None
        try:
            import homes
        except Exception:      # noqa: BLE001
            pass
        key = "village-%s" % getattr(ctx, "vid", None)
        for a in (c or {}).get("areas") or []:
            if a.get("key") not in (key, "base"):
                continue
            for s in a.get("stores") or []:
                items = s.get("items") or {}
                pos = s.get("pos")
                if s.get("kind") != "pile" or not items or not isinstance(pos, list) or len(pos) < 3:
                    continue
                if not all(re.search(RAW_WARE, str(code)) for code in items):
                    continue
                if homes is not None and homes.home_place(ctx, pos):
                    continue
                out.append({"kind": "kiln", "pos": [int(v) for v in pos[:3]], "state": "unlit", "t": round(time.time()),
                            "what": " ".join("%s x%d" % (code.split(":")[-1], int(n)) for code, n in items.items()),
                            "fuel": 8 if any("storagevessel" in code for code in items) else 4, "until": time.time() + 6 * 3600})
        for p in _unlit_pits(ctx):
            out.append({"kind": "kiln", "pos": p["pos"], "state": "unlit", "t": round(time.time()), "lack": p["lack"],
                        "what": " ".join("%s x%d" % (c, n) for c, n in p["pieces"].items()),
                        "fuel": 8 if any(c.startswith("storagevessel") for c in p["pieces"]) else 4, "until": time.time() + 6 * 3600})
    except Exception:      # noqa: BLE001
        return []
    return out


def _unlit_pits(ctx):
    try:
        import kilnsite
        return kilnsite.unlit_pits(ctx)
    except Exception:      # noqa: BLE001
        return []


def kilns(ctx):
    return _own(ctx, "kiln")


PIT_NOTE_GRACE = 180        # s past a noted pit's end before a note the mod does not list is dropped
SEEN_GRACE = 1800           # s the same for a burn only seen smouldering (its end a guess: e283)
SITE_REST = 1800            # s before the spots for a pit, all looked at in vain, are looked at again


def pits(ctx):
    return _own(ctx, "charcoal")


def _contents(w):
    out = {}
    for code, n in re.findall(r"([\w:\-]+) x(\d+)", str(w.get("what") or "")):
        c = code.split(":")[-1]
        out[c] = out.get(c, 0) + int(n)
    return out


def in_kilns(ctx, rx, states=("burning", "ready", "out", "unlit")):
    r = re.compile(rx)
    return sum(n for w in kilns(ctx) if w.get("state") in states for c, n in _contents(w).items() if r.search(c))


def _note_work(r, kind, pos, what="", until=None, grace=None):
    if r is None or not pos:
        return
    rows = [w for w in (r.flag("tree-works") or []) if not (w.get("kind") == kind and w.get("pos") == pos)]
    row = {"kind": kind, "pos": pos, "what": what, "state": "burning", "until": until or time.time() + 1800,
           "t": round(time.time())}
    if grace:
        row["grace"] = grace            # (a burn only seen, not lit by us: read «ready» this long past its guessed end)
    rows.append(row)
    r.set_flag("tree-works", rows[-12:])


def _forget_work(r, kind, pos):
    if r is not None:
        r.set_flag("tree-works", [w for w in (r.flag("tree-works") or []) if not (w.get("kind") == kind and w.get("pos") == pos)])


def _at(msg, head):
    m = re.search(head + r" (-?\d+) (-?\d+) (-?\d+)", msg or "")
    return [int(v) for v in m.groups()] if m else None


def _minutes(msg, default):
    m = re.search(r"about (\d+(?:\.\d+)?) min", msg or "")
    return float(m.group(1)) if m else default


def _wait(ctx, w, label):
    """Waiting for slow work of one's own, as a player waits: by it (walked there when far), sitting a game hour, then a
    look again. Marked «wait» (skilltree.LATER): the other needs of the goal go first."""
    R = _routine()
    p, me = w["pos"], _pos(ctx)
    left = max(0, float(w.get("until") or 0) - time.time())
    words = "%s (%s)" % (label, "ещё около %d мин" % (left // 60) if left > 90 else "вот-вот")
    if me and _d2(p, me) > 12:
        d = R.Deed("tree-wait-go", "к своей работе: " + words, ["goto", "x=%d" % p[0], "z=%d" % p[2], "near=4"], quiet=True,
                   night=True, fine=r".")
    else:
        d = R.Deed("tree-wait", words, ["rest", "x=%d" % p[0], "z=%d" % p[2], "r=6", "hours=1"], quiet=True, night=True,
                   fine=r".")
    d.later = "wait"
    # the work it waits for: the occupation parks the goal on it and frees the body while it burns (parked.py, 15.11)
    d.work = {"kind": w.get("kind"), "pos": list(p), "until": w.get("until"), "what": w.get("what")}
    return d


# ---- clay, a shovel, soil ----

def _store_rx(ctx, rx, n):
    """Exactly a thing matching rx from the village's store the census finds it in, or None."""
    R = _routine()
    code, have = R.stored_code(ctx, rx)
    return R.store_exact(ctx, code, min(n, have)) if code and have else None


# What a work place made and holds in its output slot, by the census's objects (the quern: slot 0 the input, slot 1 the
# output). 23.11 «Проба» деревня 1: 64 powder-borax lay in the quern's output by the forge (a grind with the bag full
# leaves it there — Baking.cs «left in the quern's output (take it when there is room)»), the tree «бура» saw the bag and
# the stores only and planned to grind it again. A player walks to the quern and takes it out: `restock at=` the quern
# (the quern is a container in the game — the body's `take pos=` empties its slots).
STATION_OUTPUT = {"quern-": 1}


def station_output(ctx, rx):
    """(pos, code, n) of a work place of its place (the census) whose output holds most of rx, or None."""
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return None
        a = stocks.area(ctx.data, _area(ctx), view=c) or {}         # (the census read once)
    except Exception:      # noqa: BLE001
        return None
    r = re.compile(rx) if isinstance(rx, str) else rx
    best = None
    for o in a.get("objects") or []:
        block = str(o.get("block") or "").split(":")[-1]
        slot = next((s for p, s in STATION_OUTPUT.items() if block.startswith(p)), None)
        pos = o.get("pos")
        if slot is None or not isinstance(pos, list) or len(pos) < 3:
            continue
        for it in o.get("contents") or []:
            code, k = str(it.get("code") or "").split(":")[-1], int(it.get("n") or 0)
            if it.get("slot") == slot and k > 0 and r.search(code) and (best is None or k > best[2]):
                best = ([int(v) for v in pos[:3]], code, k)
    return best


def _station_rx(ctx, rx, n):
    """A deed taking what matches rx out of a work place's output (station_output), or None: as store_exact — the bag
    full first unloaded, far — back to it first, a failed take set aside a while."""
    got = station_output(ctx, rx)
    rt = getattr(ctx, "rt", None)
    if got is None or rt is None:
        return None
    pos, code, have = got
    R = _routine()
    key = "nostation-%s-%d,%d,%d" % (code, pos[0], pos[1], pos[2])
    if rt.flag(key, 0) > time.time() or not R.store_ok(ctx, {"pos": pos, "t": None}):
        return None
    if R.bag_full_for(ctx, code):
        return R.room_first(ctx, code)
    me = _pos(ctx)
    if me and _d2(me, pos) > 80:
        return R.Deed("travel-station", "вернуться к жерновам деревни (%s)" % code, ["travel", "%d,%d" % (pos[0], pos[2])],
                      quiet=True)
    import stocktake
    return R.Deed("station-take-" + code, "забрать из жерновов: %s" % code,
                  ["restock", "=" + code, "n=%d" % max(1, min(64, n, have)), "at=%d,%d,%d" % tuple(pos)],
                  ok=r"took (?!nothing)|взял", done=lambda r, c, msg: R.took_note(r, msg),
                  fail=lambda r, c, msg, key=key: stocktake.failed(r, c, msg, key))


def _station_way(rx):
    return Way("забрать из жерновов", step=lambda c, rt, n: _station_rx(c, rx, n),
               words="что смолото и лежит в выходе жерновов деревни — подойти и вынуть")


def _shovel_step(ctx, rt, n):
    return _routine().Deed("tool-shovel", "сделать каменную лопату", ["tool", "shovel"], ok=r"crafted|knapped|made")


tree(Tree("лопата", ("лопата", "лопату", "shovel"), "лопата", lambda c: 1 if _has(c, "shovel") else 0,
          [Way("со склада", step=lambda c, rt, n: _routine().store_tool(c, "shovel")),
           Way("сделать из кремня", needs=[("кремень", 2), ("палки", 1)], step=_shovel_step)]))

tree(Tree("глина", ("глина", "глину", "глины", "clay"), "глина", lambda c: _count(c, _routine().clay_ok(c)),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "clay", n)),
           Way("накопать", needs=[("лопата", 1)], step=lambda c, rt, n: _routine().gather_land(c, "clay", n))], unit="шт"))


def _soil_step(ctx, rt, n):
    # «dug 6 of 6, got nothing» is no soil (25.10 Железный Брод: Забава at 15 of 16 — the dug soil did not go in, the
    # tree took it for done): only what came into the bag counts
    return _routine().Deed("tree-soil", "накопать земли", ["digup", "soil-", "n=%d" % max(2, n), "r=24"],
                           ok=r"got (?!nothing)|soil-\S+ x[1-9]")


def _soil_needs(ctx, n):
    """A spade, and room for the soil: two places (a dug block gives its soil and what lay on it)."""
    return [("лопата", 1)] + ([] if _count(ctx, r"^soil-") or bag_room(ctx, 2) else [("место в сумке", 1)])


tree(Tree("земля", ("земля", "землю", "почва", "soil"), "земля (почва)", lambda c: _count(c, r"^soil-"),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "soil", n)),
           Way("накопать", needs=_soil_needs, step=_soil_step)], unit="шт"))


# ---- the bag, water, stations (state nodes as trees) ----

# What never goes for room: tools, vessels, molds and casts, food, seeds (and what the goal in hand holds).
ROOM_KEEP = re.compile(r"^(axe|pickaxe|shovel|hoe|knife|saw|hammer|chisel|scythe|shears|spear|bow|torch|cleaver|"
                       r"prospectingpick|tongs|wrench|firestarter|crucible|toolmold|storagevessel|claypot|bowl|basket|"
                       r"backpack|stationarybasket|chest|trunk|seeds|treeseed|fishingpole|wormgrunter)|head-copper$")
LOOSE_EARTH = re.compile(r"^(soil-|gravel-|sand-|forestfloor)")      # (the mod's Items.LooseEarth)
ROOM_NEAR = 48              # a neighbour this near takes a spare stack
ROOM_FREE = 3               # the neighbour's places free at least (of the bare body's 16) — after the give (e12)


def _stores_full(ctx):
    try:
        import occupation
        return occupation.stores_room(ctx)[1]
    except Exception:      # noqa: BLE001
        return None


def _room_store_step(ctx, rt, n):
    """A spare stack into the stores — not while the census sees them with no place (31.10 Железный Брод №22: every
    putaway «no store with room», one after another, read by the soul as failures in a row; prospector.stores_shut)."""
    try:
        import prospector
        if prospector.stores_shut(ctx):
            return None
    except Exception:      # noqa: BLE001
        pass
    return _routine().copper_room(ctx, places=2)


TAKEN_FRESH = 20 * 60      # a thing the body took lately (a store, the ground) is not «spare» for so long
TAKEN_RX = (re.compile(r"took (?:\d+ of \d+ )?=?([a-z][a-z0-9-]*[a-z0-9])"), re.compile(r"\+\d+ ([a-z][a-z0-9-]*[a-z0-9])"))


def taken_lately(ctx, fresh=TAKEN_FRESH):
    """Codes the body took into its bag in the last `fresh` seconds by a deed of its own other than a room's (its deeds'
    journal, brain/effects.jsonl: «took 2 of 2 =ore-…», «сумка: +2 ore-…»). A guard, not the cure (the cure is the
    goal's needs, skilltree.keep_for): 01.11 Железный Брод №35 — Мирослав took 2 cassiterite from the store for his
    «бронзовая кирка» and the room in his bag gave them to Тихомир at once, three times round."""
    out = set()
    path = os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "effects.jsonl")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-40:]
    except OSError:
        return out
    now = time.time()
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if now - float(r.get("t") or 0) > fresh or str(r.get("label") or "").startswith("место в сумке") \
                or r.get("state") not in ("done", "ok"):
            continue
        for rx in TAKEN_RX:
            out.update(rx.findall(str(r.get("msg") or "") + " " + str(r.get("why") or "")))
    return out


def spare(ctx):
    """[(code, n)] of the bag that may go for room — not a tool, a vessel, food or seed, nor what the goal in hand holds
    (occupation.goal_holds), nor what the body took lately (taken_lately) — the biggest first."""
    total = {}
    for c, n in ctx.bag():
        if c:
            total[c] = total.get(c, 0) + int(n or 1)
    held = {}
    try:
        # Every guard of the bag's unload (bagtidy.holds: the goal in hand, its aims and «потом», a parked goal, a begun
        # building, the plan's step, what a neighbour gave): not the goal in hand only (24.11 «Тест-100» e12: Услада's 65
        # clay for her aim «посуда на всех» went to Млада under «очаг», «цели не нужно»)
        import bagtidy
        # (to_neighbour: what its own orders gathered within the hour stays too — e20, Нечай's cattail tops for a basket)
        held = bagtidy.holds(ctx, getattr(ctx, "rt", None), list(total), to_neighbour=True)
    except Exception:      # noqa: BLE001
        pass
    if not held:
        try:
            import occupation
            held = occupation.goal_holds(ctx.data, ctx.id, list(total), ctx)
        except Exception:      # noqa: BLE001
            pass
    try:
        import foodbudget
        food = foodbudget.value
    except Exception:      # noqa: BLE001
        food = lambda c: 0     # noqa: E731
    try:
        taken = taken_lately(ctx)
    except Exception:      # noqa: BLE001
        taken = set()
    try:
        import passledger
        given = passledger.received(ctx.data, ctx.id)      # what a neighbour gave it lately goes no further (e72)
    except Exception:      # noqa: BLE001
        given = {}
    out = []
    for c, n in total.items():
        if ROOM_KEEP.search(c.split(":")[-1]) or food(c) > 0 or c.split(":")[-1] in taken or c.split(":")[-1] in given:
            continue
        # Rot is nobody's plenty (10.11 e503: Вышата «отдаю гниль ×21 соседу — склады полны», the give broke off each time):
        # it goes to the store, the compost or down by the feet (_room_rot_step), never to a neighbour's bag.
        if c.split(":")[-1] == "rot":
            continue
        # Loose earth neither (24.11 «Тест-100» e17: «отдаю земля ×28 соседу» — and the neighbour's bag full of it, its
        # own gives refused, the soil dropped there): it lies everywhere, a work that wants it digs it; the shed's.
        if LOOSE_EARTH.match(c.split(":")[-1]):
            continue
        # A thing the goal takes any of stays whole: a part of its stack given frees no place (30.10 Железный Брод №17:
        # Велимир gave 2 of the 10 sticks just brought him for the kiln of his «медный щуп», and 8 of his dry grass)
        if held.get(c, 0) <= 0:
            out.append((c, n))
    return sorted(out, key=lambda x: -x[1])


def _goal_title(ctx):
    """«медный щуп» — the goal in hand (the occupation «цель»), for the words of a room made for it; else None."""
    try:
        import occupation
        o = occupation.load(ctx.data, ctx.id)
        if occupation.running(o) and o.get("what") == "цель":
            return occupation.goal_arg(o)[0]
    except Exception:      # noqa: BLE001
        pass
    return None


def _ru(code):
    try:
        import scene
        return scene.ru_name(code)
    except Exception:      # noqa: BLE001
        return code


def _room_shed_step(ctx, rt, n):
    """The junk out first (bagjunk: flowers, soil, gravel, stones over what the work needs; never what the goal takes) —
    to a store, no room there at the feet — before anything goes to a neighbour (30.10 Железный Брод №17: soil, a worm
    grunter and worms in Велимир's bag, and his kiln's sticks and grass went to Тихомир)."""
    rot = _room_rot_step(ctx, rt, n)         # rot first of all the junk (e503)
    if rot is not None:
        return rot
    try:
        import bagjunk
        return bagjunk.shed_deed(ctx, rt, seeds_too=False)
    except Exception:      # noqa: BLE001
        return None


def _room_give_step(ctx, rt, n):
    """A spare stack to the nearest neighbour whose bag has room (26.10 Железный Брод: Забава 16 of 16, the stores full,
    her tree «не выходит отсюда» with 39 dry grass she did not need)."""
    sp = spare(ctx)
    me = ctx.pos()
    if not sp or not me:
        return None
    best = None
    try:
        import passledger
    except Exception:      # noqa: BLE001
        passledger = None
    code, k = sp[0]
    try:
        import stocks
        stack = max(1, int(stocks.stack_of(code)))
    except Exception:      # noqa: BLE001
        stack = 64
    for r in ctx.residents():
        if r == ctx.id:
            continue
        if passledger is not None and passledger.gave_us(ctx.data, ctx.id, r, code):
            continue                        # it gave us this very thing lately: not handed back (e72)
        try:
            used = ctx.used(r)
            p = ctx.pos(r)
        except Exception:      # noqa: BLE001
            continue
        # What it may take and keep ROOM_FREE places free after it — not a bag filled to the brim (26.11 «Проба» e12: the
        # 209 clay to Аксинья, 192 went, her bag full; her own room gave them back, and back — 10 hand-overs in two minutes)
        fits = 16 - used - ROOM_FREE
        if fits < 1 or not p:
            continue
        d = math.dist([p[0], p[-1]], [me[0], me[-1]])
        if d <= ROOM_NEAR and (best is None or d < best[0]):
            best = (d, r, fits)
    if best is None:
        return None
    k = min(k, best[2] * stack)
    who = ctx.name(best[1])
    goal = _goal_title(ctx)
    # In words the body's own line carries (a seq's label: brains._routine_moved shows it to the agent with the give), so
    # the agent does not take it for the body's own will (30.10 Железный Брод №17: «тело отдало само, я не приказывал» —
    # and the goal stopped).
    said = "место в сумке%s: отдаю %s ×%d соседу %s — %s не нужно, склады полны" % (
        " под «%s»" % goal if goal else "", _ru(code), k, who, "цели" if goal else "мне")
    # The exact code (=): a bare «flint» is any code with flint in it to the mod's give — 24.11 «Тест-100» e12: Вышата's
    # «кремень ×4» gave Любомир «1 knife-generic-flint, 3 flint», Услада's «кремень ×5» her flint shovel.
    steps = [{"do": "give", "player": who, "list": "=%s:%d" % (code, k)}]

    def given(r2, c2, msg, giver=ctx.id):
        # The book of hand-overs written by the routine itself (brains writes it only while the agent's model runs — e12:
        # the clay's way back was never refused, the book had no line of it)
        try:
            import passledger as pl
            pl.note(getattr(c2, "data", None) or ctx.data, giver,
                    {"type": "task", "do": "seq", "state": "done", "msg": msg, "id": "r-room", "t": time.time()})
        except Exception:      # noqa: BLE001
            pass
    return _routine().Deed("room-give-" + code, said,
                           ["seq", "steps=" + json.dumps(steps, ensure_ascii=False, separators=(",", ":")),
                            "label=" + said], ok=r"gave ", done=given)


CHEAP_RX = re.compile(r"^(drygrass|cattailtops|papyrustops|stick|flaxfibers|flint|soil-|gravel-|sand-|stone-|muddygravel|"
                      r"rot$|firewood|clay-)")


def _room_rot_step(ctx, rt, n):
    """Rot in the bag out first, before any neighbour is asked for room (e503): to a store, else down by the feet (the compost
    heap takes it between occupations: compost.py)."""
    k = sum(int(i.get("n") or 1) for i in (ctx.body() or {}).get("bag") or [] if isinstance(i, dict) and i.get("code") == "rot")
    if k <= 0:
        return None
    return _routine().Deed("room-extra-rot", "место в сумке: гниль ×%d — на склад, нет места — под ноги" % k,
                           ["shed", "rot:%d" % k], ok=r"put [1-9]|dropped|stored|положил", night=True)


def _room_extra_stack_step(ctx, rt, n):
    """Two or more stacks of one cheap thing (dry grass ×64 and ×47, clay ×64 and ×18): one stack kept, the smallest other
    to the store, else down by the feet — a slot freed, as a player does when the stores and the neighbours are full
    (09.11 «Житница» №83: Ждан 16 of 16, the stores full, every way of room empty — his elder's goal «сосуд для
    хранения», the very store the village lacked, refused «места не сделать»)."""
    rows = [i for i in (ctx.body() or {}).get("bag") or [] if isinstance(i, dict) and i.get("code")]
    stacks = {}
    for i in rows:
        stacks.setdefault(i["code"], []).append(int(i.get("n") or 1))
    held = {}
    try:
        import occupation
        held = occupation.goal_holds(ctx.data, ctx.id, list(stacks), ctx)
    except Exception:      # noqa: BLE001
        pass
    if "rot" in stacks:
        # rot is no stock: out first (Будимир's 16 of 16 with a stack of rot, no tinder for the fire — №83)
        return _routine().Deed("room-extra-rot", "место в сумке: гниль ×%d — на склад, нет места — под ноги" % sum(stacks["rot"]),
                               ["shed", "rot:%d" % sum(stacks["rot"])], ok=r"put [1-9]|dropped|stored|положил", night=True)
    best = None
    full = _stores_full(ctx)
    for code, ns in stacks.items():
        if len(ns) < 2 or not CHEAP_RX.search(code):
            continue
        if full and _no_ground(ctx, code):
            continue                        # (stores full and the game lays it in no pile: shed keeps it — e12 ×2 in vain)
        small = min(ns)
        if sum(ns) - small < held.get(code, 0):
            continue                        # (the goal takes all of them)
        if best is None or small < best[1]:
            best = (code, small)
    if best is None:
        return None
    code, k = best
    return _routine().Deed("room-extra-" + code, "место в сумке: лишняя стопка %s ×%d — на склад, нет места — под ноги" % (
        _ru(code), k), ["shed", "%s:%d" % (code, k)], ok=r"put [1-9]|dropped|stored|положил", night=True)


def _no_ground(ctx, code):
    """The game lays this in no pile on the ground and it is no junk meant to vanish (layable.py): shed never puts it down."""
    try:
        import layable
        return layable.can_lay(code, getattr(ctx, "data", None)) is False and not layable.vanishes_ok(code)
    except Exception:      # noqa: BLE001
        return False


def _room_box_step(ctx, rt, n):
    """The stores full: one more store by them — a reed basket woven of the tops in the bag, or the chest carried
    (occupation.d_box, the one way of it)."""
    if not _stores_full(ctx):
        return None
    import occupation
    # A fired vessel carried makes room too when the bag holds food (27.10 Железный Брод: four residents carried one,
    # their bags full of berries and mushrooms, «места не сделать»).
    vessel = ctx.count(r"^storagevessel-[a-z]+-fired$") and _food_stacks(ctx)
    # (14.11: a chest's or a crate's makings in the bag free a slot once crafted — occupation.box_way takes them)
    planks = ctx.count(r"^plank-")
    makings = (planks >= occupation.CHEST_PLANKS and ctx.count(r"^metalnailsandstrips-")) or \
        (planks >= occupation.CRATE_PLANKS and ctx.count(r"^saw-"))
    if ctx.count(r"^(cattailtops|papyrustops)$") < occupation.BOX_TOPS \
            and not ctx.count(r"^(stationarybasket|chest-|trunk-|crate$)") and not vessel and not makings:
        return None
    try:
        return next(iter(occupation.d_box(ctx, rt, {"room": True})), None)
    except Exception:      # noqa: BLE001 — Cannot: no village, a store there with room
        return None


def _food_stacks(ctx):
    """[(code, n)] of the food in the bag, the biggest first — not what the goal in hand holds."""
    try:
        import foodbudget
        food = foodbudget.value
    except Exception:      # noqa: BLE001
        return []
    total = {}
    for c, n in ctx.bag():
        if c and food(c) > 0:
            total[c] = total.get(c, 0) + int(n or 1)
    return sorted(total.items(), key=lambda x: -x[1])


def _room_logs_step(ctx, rt, n):
    """The stores full: the logs to the stack by the store (woodstack.py — blocks on the ground, counted in the village's
    stock), not a putaway that finds no room (27.10 Железный Брод: Лада «на склад log-placed-pine-ud ×2 — no store with
    room», her copper axe stood)."""
    if rt is None or not ctx.count(r"^log-placed-"):
        return None
    try:
        import occupation
        import woodstack
        logs = sorted({c for c, _n in ctx.bag() if c and c.startswith("log-placed-")})
        keep = sum(occupation.goal_holds(ctx.data, ctx.id, logs, ctx).values()) if logs else 0
        return next(iter(woodstack.put_deeds(ctx, rt, keep=keep, least=1)), None)
    except Exception:      # noqa: BLE001
        return None


def _room_firewood_step(ctx, rt, n):
    """Firewood over the resident's own fire's to the woodpile by the store (woodpile.py — piles on the ground, counted in
    the village's stock), not at the feet (27.10 Железный Брод: «куча рубленой древесины у костра»)."""
    if rt is None:
        return None
    try:
        import woodpile
        k = ctx.count(r"^firewood$") - woodpile.KEEP - woodpile.held(ctx)
        return woodpile.put_deed(ctx, rt, k) if k > 0 else None
    except Exception:      # noqa: BLE001
        return None


def _room_yard_step(ctx, rt, n):
    """Ore, nuggets, ingots, stones, bricks, planks — in piles on the store's yard (yard.py), when the containers
    have no room (07.11: «класть стопками на пол в складском месте, когда в ёмкостях нет места»)."""
    if rt is None:
        return None
    try:
        import yard
        return yard.put_deed(ctx, rt) if yard.stores_full(ctx) else None
    except Exception:      # noqa: BLE001
        return None


def _room_food_step(ctx, rt, n):
    """The stores full for anything, their vessels not: a stack of food there (putaway takes a vessel first), the last
    stack of food kept to eat (27.10 Железный Брод: Будимир 14 places of berries, mushrooms and grass, «склады полны»)."""
    if not _stores_full(ctx):
        return None
    import occupation
    food = _food_stacks(ctx)
    if len(food) < 2 or occupation.food_room(ctx) <= 0:
        return None
    code, k = food[0]
    return _routine().Deed("room-food-" + code, "место в сумке: еду %s ×%d — в сосуд деревни (под еду место есть)" % (code, k),
                           ["putaway", code, "n=%d" % k], ok=r"put [1-9]", night=True)


TOOL_KIND = items.tool_rx(items.tools(without=("tongs", "wrench")))


def _room_double_step(ctx, rt, n):
    """A second tool of a kind (three flint axes in Велимир's full bag, 08.11 «Брод» №66): to a neighbour near who has none
    of that kind, else to the store, else shed (the store, no room — at the feet). Not what its goal or its deed in hand
    takes."""
    by = {}
    for code, k in ctx.bag():
        m = TOOL_KIND.match(code or "")
        if m:
            by.setdefault(m.group(1), []).append((code, int(k or 1)))
    try:
        import occupation
        import workbridge
        held = dict(occupation.goal_holds(ctx.data, ctx.id, [c for v in by.values() for c, _k in v], ctx))
        for c, k in (workbridge.required(ctx) or {}).items():
            held[c] = max(int(held.get(c, 0) or 0), int(k))
    except Exception:      # noqa: BLE001
        held = {}
    R = _routine()
    for kind, rows in by.items():
        total = sum(k for _c, k in rows)
        if total < 2:
            continue
        rows.sort(key=lambda ck: ck[0])     # (the first code kept: one of the kind stays)
        spare = [(c, k) for c, k in rows if k > int(held.get(c, 0) or 0)]
        if not spare or total - 1 <= sum(int(held.get(c, 0) or 0) for c, _k in rows):
            continue
        code = spare[-1][0]
        try:
            import planroom
            who = planroom._neighbour_without(ctx, kind)
        except Exception:      # noqa: BLE001
            who = None
        if who is not None:
            name = ctx.name(who)
            return R.Deed("room-double-give-" + code, "место в сумке: второй %s — соседу %s" % (code, name),
                          ["give", "what==" + code, "n=1", "player=" + name], ok=r"gave ", night=True)
        return R.Deed("room-double-shed-" + code, "место в сумке: второй %s — на склад, нет места — под ноги" % code,
                      ["shed", "%s:1" % code], ok=r"put [1-9]|dropped|stored|положил", night=True)
    return None


tree(Tree("место в сумке", ("место в сумке", "освободить сумку", "сумка полна"), "в сумке есть место",
          lambda c: 1 if bag_room(c) else 0,
          [Way("мусор на склад или под ноги", step=_room_shed_step, words="мусора (земли, цветов, лишних камней) нет"),
           Way("лишнее на склад", step=_room_store_step,
               words="на складах места нет"),
           Way("еда в сосуд", step=_room_food_step, words="в сосудах деревни места под еду нет"),
           Way("брёвна в штабель", step=_room_logs_step, words="штабель у склада полон или места под него нет"),
           Way("новое хранилище у склада", step=_room_box_step,
               words="склады полны: нужно новое хранилище — короб из 24 верхушек рогоза (занятие «короб»), сундук "
                     "из 8 досок с гвоздями, ящик из 16 досок (пила) или обожжённый сосуд из сумки (под еду)"),
           # (after the box: why_not tells the first five ways, the box the one to name — semena/test_fullbag_goal)
           Way("дрова в поленницу", step=_room_firewood_step, words="дров сверх своего костра нет, или поленница полна"),
           Way("стопками на складскую площадку", step=_room_yard_step,
               words="руды, самородков, слитков, камней, кирпичей, досок в сумке нет, или в ёмкостях ещё есть место"),
           Way("лишнее соседу", step=_room_give_step,
               words="у соседей рядом сумки тоже полны"),
           # (№83: a second stack of a cheap thing down by the feet — the last resort, before the tools)
           Way("лишняя стопка под ноги", step=_room_extra_stack_step,
               words="двух стопок одного дешёвого (трава, палки, земля, глина) нет"),
           # (the last way: a second tool of a kind to a neighbour without one, else shed — №66)
           Way("лишний инструмент соседу", step=_room_double_step,
               words="двух одинаковых инструментов в сумке нет")], state=True))


# ---- a bag on the back (24.11 «Тест-100»: 99 residents, not one bag worn, 79 with 13–16 of 16 places taken; the owner:
# the elder tells them now and then to make bags «если такая возможность нужна и есть» — bagduty.py). A player's first
# is the reed basket of 10 cattail tops (the game's recipe basket.json: 2 tops in each of 5 places, 3 places on the back);
# a linen sack (5) or a leather backpack (6) when its stuff is at hand. Done = so many bags worn (the mod's backpack
# record, efficiency.worn); a bag lying in the bag is put on by routine.wear (bagwear does it for everyone anyway).
BAGS_BETTER = ("backpack-sturdy", "backpack-normal", "linensack", "hunterbackpack", "basket-normal-reed", "basket-normal-papyrus")
BASKET_TOPS = 10


def bags_worn(ctx):
    """How many bags the body wears (0 when not in the world)."""
    import efficiency
    try:
        cap = efficiency.capacity(ctx.body())
    except Exception:      # noqa: BLE001
        return 0
    return len(cap["bags"]) if cap else 0


def _bag_in_bag(ctx):
    import efficiency
    return [c for c, _n in ctx.bag() if efficiency.bag_places(c) and _routine().WEARABLE.match(str(c).split(":")[-1])]


def _bag_wear_step(ctx, rt, n):
    return next(iter(_routine().wear(ctx, rt) or ()), None)


def _bag_store_step(ctx, rt, n):
    for code in BAGS_BETTER:
        d = _routine().store_exact(ctx, code, 1)
        if d is not None:
            return d
    return None


def _basket_step(ctx, rt, n):
    reed, papyrus = _count(ctx, r"^cattailtops$"), _count(ctx, r"^papyrustops$")
    code = "basket-normal-reed" if reed >= BASKET_TOPS else "basket-normal-papyrus" if papyrus >= BASKET_TOPS else None
    if code is None:                        # (tops of both kinds, neither ten: the reed's, cut)
        return S._tops_step(ctx, rt, BASKET_TOPS - reed)
    return _routine().Deed("basket-weave-own", "сплести корзину за спину из %d верхушек %s" % (
        BASKET_TOPS, "рогоза" if code.endswith("reed") else "папируса"), ["craft", "what=" + code, "n=1"], ok=r"crafted", night=True)


def _craft_bag(code, label):
    return lambda ctx, rt, n: _routine().Deed("bag-" + code, label, ["craft", "what=" + code, "n=1"], ok=r"crafted", night=True)


def _room_for_bag(ctx, n):
    import efficiency
    try:
        cap = efficiency.capacity(ctx.body())
    except Exception:      # noqa: BLE001
        cap = None
    return cap is None or cap["holders"] > 0


tree(Tree("сумка за спину", ("сумка за спину", "сумку за спину", "корзину за спину", "заплечная корзина", "заплечную корзину",
                             "ручная корзина", "ручную корзину", "заплечная сумка", "заплечную сумку", "рюкзак", "рюкзака",
                             "мешок за спину", "сумки за спину"),
          "сумка за спину", bags_worn,
          [Way("надеть из сумки", when=lambda c: bool(_bag_in_bag(c)) and _room_for_bag(c, 1), step=_bag_wear_step,
               words="в сумке нет корзины, мешка или рюкзака", why=lambda c: "все четыре места под сумки заняты"),
           Way("со склада", when=lambda c: _room_for_bag(c, 1), step=_bag_store_step,
               words="на складах нет ни корзины, ни мешка, ни рюкзака"),
           Way("кожаный рюкзак", when=lambda c: _count(c, r"^leather-normal-plain$") >= 8 and _room_for_bag(c, 1),
               step=_craft_bag("backpack-normal", "сшить кожаный рюкзак из 8 кож"), words="8 выделанных кож нет"),
           Way("льняной мешок", when=lambda c: _count(c, r"^flaxtwine$") >= 1 and _count(c, r"^linen-") >= 1 and _room_for_bag(c, 1),
               step=_craft_bag("linensack", "сшить льняной мешок"), words="льна (полотна) и льняной нити нет"),
           Way("сплести корзину", when=lambda c: _room_for_bag(c, 1),
               needs=lambda c, n: [("верхушки рогоза", BASKET_TOPS)], step=_basket_step,
               words="нужно 10 верхушек рогоза (или папируса) — нож и рогоз у воды",
               why=lambda c: "все четыре места под сумки заняты")], unit="шт"))


def _goto_seen(rx, far, label):
    def step(ctx, rt, n):
        p = seen(ctx, rx, far)
        if p is None:
            return None
        return _routine().Deed("tree-goto", "%s (%d %d)" % (label, p[0], p[2]), ["goto", "x=%d" % p[0], "z=%d" % p[2], "near=3"],
                               quiet=True)
    return step


def _goto_known(code_rx, label):
    """To the nearest place of that kind the village remembers, within 200 m: poi.json (what its residents found) and the
    blocks set down in the village's own place by its census (_objects: the quern, the anvil, the forge — standing in the
    open where its residents live; 22.11 «Проба»: «жернова в 16 м: не знаю, где взять» with the village's quern by its
    forge, so the borax and with it the iron anvil «не выйдет»)."""
    def step(ctx, rt, n):
        me = _pos(ctx)
        if not me:
            return None
        rows = []
        try:
            import poimemory
            rows = [r for r in poimemory.load(ctx.data) if re.match(code_rx, str(r.get("code") or "").split(":")[-1])]
        except Exception:      # noqa: BLE001
            pass
        rows += [{"pos": p} for code, p in _objects(ctx) if re.match(code_rx, code)]
        rows = [r for r in rows if _d2(r["pos"], me) <= 200]
        if not rows:
            return None
        p = min(rows, key=lambda r: _d2(r["pos"], me))["pos"]
        return _routine().Deed("tree-goto-known", "%s (помню: %d %d)" % (label, p[0], p[2]),
                               ["goto", "x=%d" % p[0], "z=%d" % p[2], "near=3"], quiet=True)
    return step


tree(Tree("вода рядом", ("вода рядом", "к воде", "у воды"), "пресная вода в 32 м", lambda c: 1 if water_near(c) else 0,
          [Way("к видимой воде", step=_goto_seen(r"^water$", 64, "к воде")),
           Way("к знакомой воде", step=_goto_known(r"^water", "к воде"))], state=True))

for _kind, _words in (("жернова", ("жернова рядом", "к жерновам")), ("стол", ("стол рядом", "к столу")),
                      ("наковальня", ("наковальня рядом", "к наковальне")), ("горн", ("горн рядом", "к горну"))):
    tree(Tree(_kind + " рядом", _words, "%s в 16 м" % _kind, (lambda k: lambda c: 1 if station_near(c, k) else 0)(_kind),
              [Way("к видимому", step=_goto_seen(STATIONS[_kind], 48, "к: " + _kind)),
               Way("к знакомому", step=_goto_known(STATIONS[_kind], "к: " + _kind))], state=True))


# ---- the kiln (§3.4) ----

def _kiln_load(ctx):
    """(kilns the raw pieces in the bag take, whether the first one is full)."""
    q, m, i = _count(ctx, QUARTER), _count(ctx, MOLD_RAW), _count(ctx, INGOT_RAW)
    return -(-q // 4) + m + -(-i // 2), bool(m or i >= 2 or q >= 4)


def _kiln_lit(r, c, msg):
    pos = _at(msg, "the kiln at")
    what = (msg or "").split("firing:", 1)[-1].split(";")[0].strip() if "firing:" in (msg or "") else ""
    _note_work(r, "kiln", pos, what, time.time() + _minutes(msg, 25) * 60)


def _kiln_step(ctx, rt, n):
    """A pit kiln for the raw pieces in the bag (the body packs what fits: four quarter pieces or a tool mold); one not
    full yet is a «batch» — a piece formed now goes in with it."""
    if not _count(ctx, RAW_WARE):
        return None
    # Not by the cellar: the mod takes a pit within 6 m of the body, and the shut cellar's room suits it best (25.10
    # «Железный Брод»: «could not dig the pit at 512125 113 513833» inside it) — a walk off it first (eng-proverka).
    try:
        import cellartree
        away = cellartree.away_from_cellar(ctx)
    except Exception:      # noqa: BLE001 — no cellar known: the kiln where one stands
        away = None
    if away is not None:
        return away
    k, full = _kiln_load(ctx)
    hold = _rain_wait(ctx, rt)
    if hold is not None:
        return hold
    # Rain or snow: the mod sets one block of earth two cells over the pit itself (Clay.cs RoofPit — 07.11,
    # «Брод» №48: «навес не нужен, хватает одного блока земли над ямой»); the 17-block canopy is not built before it.
    d = _routine().Deed("tree-kiln", "обжечь сырое в ямной печи (печей нужно: %d)" % k, ["kiln", "fuel=firewood"],
                        ok=r"burns", done=_kiln_lit)
    _wet_fail(d)
    if not full:
        d.later = "batch"
    return d


RAIN_LOOK = 60              # s: a kiln that waits for the sky looks again so often (the rain read from the residents' senses)


def _rain_wait(ctx, rt):
    """While it rains on the village's open pit the mod refused lately (kilnretry.rain_hold, 26.11 «Проба» e6: «kiln» ×3 at
    Савва, then ×3 at Аксинья, all «rain or snow falls on it»): a wait, not the kiln — marked «wait», so the goal's other
    needs and the hands' own work go first; dry again, the kiln is the step at once. None: no hold."""
    try:
        import kilnretry
        why = kilnretry.rain_hold(ctx)
    except Exception:      # noqa: BLE001
        why = None
    if not why:
        return None
    R = _routine()
    key = "tree-kiln-rain"

    def look_later(c, key=key):
        r = getattr(c, "rt", None) or rt
        if r is not None:
            r.st.setdefault("aside", {})[key] = time.time() + RAIN_LOOK
    d = R.Deed(key, why, quiet=True, night=True, fn=look_later)
    d.later = "wait"
    # what it waits for: the occupation parks the goal on it (parked.py: kind «rain» — due when the resident no longer
    # feels the rain, or at the mark's RAIN_TRY for one try), the body free for other work meanwhile
    row = kilnretry.rain_row(ctx.data, ctx.vid)
    pos = row.get("pit") or [int(v) for v in (ctx.pos() or [0, 0, 0])]
    d.work = {"kind": "rain", "pos": [int(v) for v in pos[:3]], "until": float(row.get("at") or time.time()) + kilnretry.RAIN_TRY,
              "what": "обжиг"}
    return d


KILN_PIECES = re.compile(r"the pieces lie in the pit at (-?\d+) (-?\d+) (-?\d+), but for the kiln I lack (.*?)(?:;|$)")
KILN_FUEL = re.compile(r"firewood (\d+)/(\d+)")
LACKS = {"firewood": "дрова", "stick": "палки", "drygrass": "сухая трава"}


def _unlit_note(r, c, msg):
    """A kiln built and its pieces in it, but short of fuel (07.11 «Брод» №47: Лада's two storage vessels in the pit at
    512111 115 513841, «I lack firewood 4/8» — the elder's goal closed «не вышло», the body sent to fell trees): the pit noted
    as «unlit» with the fuel it wants — the goal gets the firewood and lights it (_take_step), it is not given up."""
    m = KILN_PIECES.search(msg or "")
    if not m or r is None:
        return False
    pos = [int(m.group(1)), int(m.group(2)), int(m.group(3))]
    fuel = KILN_FUEL.search(m.group(4))
    what = " ".join("%s x%d" % (code, int(n)) for code, n in sorted(c.bag()) if re.search(RAW_WARE, str(code or ""))) \
        if c is not None else ""
    rows = [w for w in (r.flag("tree-works") or []) if not (w.get("kind") == "kiln" and w.get("pos") == pos)]
    lack = [n for n in re.findall(r"([a-z]+) \d+/\d+", m.group(4)) if n in LACKS]       # («stick 2/8», «firewood 4/8», «drygrass 3/10»)
    rows.append({"kind": "kiln", "pos": pos, "what": what, "state": "unlit", "fuel": int(fuel.group(2)) if fuel else 8,
                 "lack": lack, "until": time.time() + 6 * 3600, "t": round(time.time())})
    r.set_flag("tree-works", rows[-12:])
    return True


def _wet_fail(d):
    """A kiln deed's failure for the rain is noted (naves: a roof first, at the next look), its way not set aside; short of
    fuel with the pieces in the pit — the pit noted «unlit» (_unlit_note), its way not set aside either; any other failure
    sets the way aside as a step's does (skilltree._wrap)."""
    def failed(r, c, msg, d=d):
        import naves
        naves.refuted(c, msg)                   # a roof record the kiln proved wrong: forgotten (03.11)
        if _unlit_note(r, c, msg):
            return
        if not naves.note_wet(r, msg) and getattr(d, "tree", None):
            S._set_aside(r, d.tree, d.way)
    d.fail, d.own_fail = failed, True


def _take_failed(r, c, msg, p):
    """A take from the pit failed: «still burns … about N min» — the end the mod named is kept (kilnsite.note_burning) and the
    pit noted burning till then, so the node waits for it and is not tried again (15.11 e125, Марфа: ×5 in a row, and the
    agent woken each time); gone — «no kiln» / «nothing lies» — forgotten. True when the answer only corrected the record
    (the pit is burning yet or already empty): that is the world's word, no fault of the deed (21.11 e264: the pit emptied
    by another hand, and every such answer counted into the streak that rests the deed for hours)."""
    import kilnsite
    if kilnsite.note_burning(getattr(c, "data", None) or getattr(r, "data", None) or "", msg):
        m = re.search(r"about (\d+(?:\.\d+)?) min", msg or "")
        rows = [dict(w, state="burning", until=time.time() + float(m.group(1)) * 60 + 20) if w.get("kind") == "kiln" and w.get("pos") == p
                else w for w in (r.flag("tree-works") or [])]
        r.set_flag("tree-works", rows)
        return True
    if re.search(r"no (?:pit )?kiln|nothing lies", msg or ""):
        _forget_work(r, "kiln", p)
        return True
    return False


def _take_fail(d, p):
    """The take deed's failure: a record corrected by the answer is no failure (no aside of the way, the streak starts
    afresh: routine._failed_body counts «fails 0» of a hook as progress); any other answer (the bag full, no way to the
    pit) sets the way aside as a step's failure does (skilltree._wrap)."""
    def failed(r, c, msg, d=d, p=p):
        if _take_failed(r, c, msg, p):
            r.st.setdefault("fails", {})[d.key] = 0
        elif getattr(d, "tree", None):
            S._set_aside(r, d.tree, d.way)
    d.fail, d.own_fail = failed, True
    return d


def _take_step(rx=None):
    """Out of one's own kiln: a fired one taken (with what is in it), a burning one waited for."""
    def step(ctx, rt, n):
        r = re.compile(rx) if rx else None
        for w in kilns(ctx):
            if r is not None and not any(r.search(c) for c in _contents(w)):
                continue
            p = w["pos"]
            if w.get("state") == "ready":
                return _take_fail(_routine().Deed("tree-kiln-take", "забрать обожжённое из печи (%s)" % (w.get("what") or "")[:60],
                                                  ["kiln", "take=true", "at=%d,%d,%d" % tuple(p)], ok=r"took",
                                                  done=lambda r2, c, msg, p=p: _forget_work(r2, "kiln", p) if "left in the pit" not in (msg or "") else None), p)
            if w.get("state") == "burning":
                return _wait(ctx, w, "жду обжига в печи %d %d" % (p[0], p[2]))
            if w.get("state") == "unlit":
                # Built, short of fuel (_unlit_note): what it lacks first — dry grass, sticks, the firewood: the store, split
                # from logs, felled — then lit (13.11 Василиса: «I lack stick 2/8» was not firewood, and nothing lit it)
                need = int(w.get("fuel") or 8)
                named = {LACKS[n] for n in w.get("lack") or [] if n in LACKS}       # what the kiln said it lacks; none known — all three
                for tree_name, have_rx, per in (("сухая трава", r"^drygrass$", 10), ("палки", r"^stick$", 8), ("дрова", r"^firewood$", need)):
                    if (not named or tree_name in named) and _count(ctx, have_rx) < per:
                        f = next(iter(S.run(ctx, rt, tree_name, per)), None)
                        if f is not None:
                            return f
                d = _routine().Deed("tree-kiln-unlit", "дрова есть — разжечь печь с кусками %d %d" % (p[0], p[2]),
                                    ["kiln", "at=%d,%d,%d" % tuple(p), "fuel=firewood"], ok=r"burns",
                                    done=lambda r2, c, msg: _kiln_lit(r2, c, msg))
                _wet_fail(d)
                return d
            if w.get("state") == "out" and _count(ctx, r"^firestarter"):
                # gone out (rain or snow on it): lit again, its pieces are still in it (Clay.cs FinishKiln — a block of
                # earth over it first while it rains, RoofPit; 07.11: no canopy)
                d = _routine().Deed("tree-kiln-relight", "разжечь погасшую печь %d %d" % (p[0], p[2]),
                                    ["kiln", "at=%d,%d,%d" % tuple(p), "fuel=firewood"], ok=r"burns", done=_kiln_lit)
                _wet_fail(d)
                return d
        return None
    return step


def _taking(rx=None):
    def needs(ctx, n):
        r = re.compile(rx) if rx else None
        mine = [w for w in kilns(ctx) if r is None or any(r.search(c) for c in _contents(w))]
        if any(w.get("state") == "ready" for w in mine):
            return [("место в сумке", 1)]
        return [("огниво", 1)] if mine and all(w.get("state") in ("out", "unlit") for w in mine) else []
    return needs


def _fired_have(ctx):
    return 0 if _count(ctx, RAW_WARE) or any(w.get("state") in ("burning", "ready", "out") for w in kilns(ctx)) else 1


tree(Tree("обжиг", ("обжиг", "обжечь", "ямная печь", "печь обжига", "kiln"), "всё сырое обожжено и вынуто", _fired_have,
          [Way("забрать готовое", needs=_taking(), step=_take_step(),
               when=lambda c: any(w.get("state") == "ready" for w in kilns(c))),
           Way("заложить печь", needs=KILN_NEEDS, step=_kiln_step, when=lambda c: _count(c, RAW_WARE) > 0),
           Way("ждать", step=_take_step(), when=lambda c: any(w.get("state") in ("burning", "out") for w in kilns(c)))],
          state=True))


def _form_step(what, ru):
    def step(ctx, rt, n):
        # red or blue (the oven: fire) — not the kind held most; fire clay only as the last resort (routine.clay_ok)
        code, _ = ctx.best(materials.rx("clay", what) if not _routine().clay_none(ctx) else _routine().clay_ok(ctx))
        return _routine().Deed("tree-form-" + what, "слепить: %s ×%d" % (ru, n),
                               ["form", "what=" + what, "n=%d" % max(1, n)] + (["clay=" + code.split("-")[1]] if code else []),
                               ok=r"formed")
    return step


def ware(tid, words, title, fired, what, clay, raw_words=()):
    """A fired clay piece: from the store, out of one's kiln, or formed («сырой …», hidden) and fired."""
    raw, both = fired.replace("fired", "raw"), fired.replace("fired", "(raw|fired)")
    rid = "сырой " + tid if not tid.startswith("форма") else "сырая " + tid
    tree(Tree(rid, tuple(raw_words) or (rid,), "сырое изделие (%s)" % title, lambda c: _count(c, raw),
              [Way("слепить", needs=lambda c, n: [("глина", clay * max(1, n))], step=_form_step(what, title))], hidden=True))
    tree(Tree(tid, words, title, lambda c: _count(c, fired),
              [Way("со склада", step=lambda c, rt, n: _store_rx(c, fired, n)),
               Way("из своей печи", needs=_taking(both), step=_take_step(both), when=lambda c: in_kilns(c, both) > 0),
               Way("слепить и обжечь", needs=lambda c, n: [(rid, max(1, n))] + KILN_NEEDS, step=_kiln_step,
                   when=lambda c: in_kilns(c, both) == 0)]))


# Clay a piece takes (a pot took 4 on the stand 23.10; the rest by the clayforming recipes, a lump spare for a mold).
ware("котелок", ("котелок", "котелка", "горшок", "claypot"), "котелок", r"^claypot-[a-z]+-fired$", "claypot", 4)
ware("миска", ("миска", "миски", "мисок", "миску", "bowl"), "миска", r"^bowl-[a-z]+-fired$", "bowl", 2)
ware("тигель", ("тигель", "тигля", "crucible"), "тигель", r"^crucible-[a-z]+-fired$", "crucible", 6)


# ---- the kitchen (02.11 голод ×1, пакет 2; docs/food-survival.md §5: «как можно раньше: глиняный котелок + 4 миски») ----
# A pot and three bowls are four quarter pieces — one pit kiln (QUARTER). A meal of two red meat feeds 840 and holds the
# hunger off a while (the pause, Hunger.cs EatMeal); the same meat roasted feeds 560.

DISH_BOWLS = 3
POT_HAVE = r"^claypot-[a-z]+-(fired|cooked)$"
BOWL_HAVE = r"^bowl-[a-z]+-(fired|meal)$"
POT_CLAY, BOWL_CLAY = 4, 2


def _dishes_have(ctx):
    return 1 if _count(ctx, POT_HAVE) and _count(ctx, BOWL_HAVE) >= DISH_BOWLS else 0


def _dishes_needs(ctx, n):
    """A pot (none in the bag), bowls up to DISH_BOWLS; the clay for both first while nothing is formed yet — the bowls
    go into the pot's kiln (a kiln lit with the pot alone would want another for the bowls)."""
    out = []
    pot = not _count(ctx, POT_HAVE)
    short = max(0, DISH_BOWLS - _count(ctx, BOWL_HAVE))
    if pot and not _count(ctx, r"^claypot-[a-z]+-raw$") and not in_kilns(ctx, r"^claypot-") \
            and not stored_count(ctx, r"^claypot-[a-z]+-fired$"):
        bowls = max(0, short - _count(ctx, r"^bowl-[a-z]+-raw$") - in_kilns(ctx, r"^bowl-")
                    - stored_count(ctx, r"^bowl-[a-z]+-fired$"))
        out.append(("глина", POT_CLAY + BOWL_CLAY * bowls))
    if pot:
        out.append(("котелок", 1))
    if short:
        out.append(("миска", _count(ctx, r"^bowl-[a-z]+-fired$") + short))
    return out


tree(Tree("посуда", ("посуда", "котелок и миски", "кухня", "посуду", "dishes"), "котелок и %d миски" % DISH_BOWLS,
          _dishes_have, [Way("со склада или слепить и обжечь вместе", needs=_dishes_needs)], state=True))


# Bread (Baking.cs, `bread`): the grain ground on the village's quern, the dough with water (a bucket, a jug or a bowl),
# baked in its clay oven — 300 a grain against 240 in a porridge and 60 raw (+25 %). Both stand by the census's objects.
GRAIN = r"^grain-[a-z]+$"
WATER_VESSEL = r"^(woodbucket|jug-[a-z]+-fired|bowl-[a-z]+-fired)"


def bread_place(ctx):
    """([x, y, z] of the quern, of the clay oven) of its place by the census, or None when either is missing."""
    try:
        import stocks
        a = stocks.area(ctx.data, _area(ctx)) or {}
    except Exception:      # noqa: BLE001
        return None
    got = {}
    for o in a.get("objects") or []:
        block = str(o.get("block") or "")
        for key, prefix in (("quern", "quern-"), ("oven", "clayoven")):
            if block.startswith(prefix) and isinstance(o.get("pos"), list) and key not in got:
                got[key] = o["pos"][:3]
    return (got["quern"], got["oven"]) if len(got) == 2 else None


def _bread_step(ctx, rt, n):
    k = max(1, min(8, _count(ctx, GRAIN), n))
    return _routine().Deed("tree-bread", "смолоть зерно и испечь хлеб ×%d" % k, ["bread", "n=%d" % k],
                           ok=r"baked (?!nothing)")


tree(Tree("зерно", ("зерно", "зерна", "grain"), "зерно", lambda c: _count(c, GRAIN),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, GRAIN, n))], unit="шт", hidden=True))
tree(Tree("хлеб", ("хлеб", "хлеба", "испечь хлеб", "выпечка", "bread"), "хлеб", lambda c: _count(c, r"^bread-"),
          [Way("смолоть и испечь", needs=lambda c, n: [("зерно", max(1, min(8, n)))]
               + ([] if _count(c, WATER_VESSEL) else [("миска", 1)]), step=_bread_step,
               when=lambda c: bread_place(c) is not None,
               why=lambda c: "в деревне не знаю жерновов и глиняной печи (перепись складов) — без них зерно варят в котелке кашей")],
          unit="шт"))

# (tool, the mold's genitive, the copper tool's words, its title)
TOOLS = (("pickaxe", "кирки", ("медная кирка", "медную кирку", "кирка", "кирку", "pickaxe", "медный инструмент"), "медная кирка"),
         ("axe", "топора", ("медный топор", "axe-felling-copper"), "медный топор"),
         ("shovel", "лопаты", ("медная лопата", "медную лопату"), "медная лопата"),
         ("hoe", "мотыги", ("медная мотыга", "медную мотыгу", "hoe-copper"), "медная мотыга"),   # «мотыга» — the flint one (skilltree)
         ("hammer", "молота", ("медный молот", "молот", "молоток", "hammer"), "медный молот"),
         ("prospectingpick", "щупа", ("медный щуп", "щуп", "prospectingpick"), "медный щуп"))
MOLD_CLAY = {"pickaxe": 15, "axe": 14, "shovel": 14, "hoe": 15, "hammer": 14, "prospectingpick": 15}
# The title said where the tree is a need of other work: any hammer of copper or better counts (routine.copper_tool_rx), and
# «медный молот 0 из 1» in the plan of the iron anvil read as «the anvil needs a copper one» (22.11 «Проба»: a resident
# asked a neighbour for copper to cast a hammer «for the anvil», another one holding a bismuth bronze hammer).
TOOL_TITLES = {"hammer": "молот (медный или лучше)"}

for _tool, _gen, _w, _t in TOOLS:
    ware("форма " + _gen, ("форма " + _gen, "форму " + _gen, "toolmold " + _tool), "форма " + _gen,
         r"^toolmold-[a-z]+-fired-%s$" % _tool, _tool, MOLD_CLAY[_tool])


# ---- charcoal (§3.4): a small pit by the coal wanted ----

def _pit(ctx):
    rt = _rt(ctx)
    p = (rt.flag("tree-charpit") or {}) if rt is not None else {}
    me = _pos(ctx)
    if p.get("cells") and me and _d2(p["cells"][0], me) > 96:
        return {}                       # a pit far from here: a new one by where one is
    if p.get("state") == "lit" and not any(w.get("state") in ("burning", "ready") for w in pits(ctx)):
        return {"k": p.get("k"), "rest": p.get("rest")}     # lit and gone without charcoal (a gap), or dug out by another: a new one
    return p


def _pit_put(r, **kv):
    if r is not None:
        p = dict(r.flag("tree-charpit") or {})
        p.update(kv)
        r.set_flag("tree-charpit", p)


def _cells_for(ctx):
    """Cells of the pit by the charcoal wanted (уголь's n, remembered on the look): one cell gives 6–8."""
    want = getattr(ctx, "_coal_want", None) or _routine().SMELT_FUEL
    return 1 if want <= COAL_CELL else 2


def _pit_have(ctx):
    return 1 if any(w.get("state") in ("burning", "ready") for w in pits(ctx)) else 0


def _site_step(ctx, rt, n):
    """A place for the pit: soil open above, firm round it, nothing that burns near, off the village's plots
    (routine.charpit_from_scan) — looked at by a scan round the village's places for fire, else round oneself."""
    R = _routine()
    p = _pit(ctx)
    if p.get("cells") and p.get("state") == "site":
        cells = p["cells"]
        return R.Deed("tree-pit-dig", "выкопать яму под уголь (%d кл.)" % len(cells),
                      ["dig", "cells=" + json.dumps(cells, separators=(",", ":"))], ok=r"dug [1-9]",
                      done=lambda r, c, msg: _pit_put(r, state="dug"),
                      fail=lambda r, c, msg: _pit_put(r, cells=None, state=None, k=(p.get("k") or 0) + 1))
    me = _pos(ctx)
    try:
        spots = R.charpit_spots(ctx) if ctx.center() else []
    except Exception:      # noqa: BLE001
        spots = []
    if me:
        spots = spots + [[int(me[0]), int(me[-1])]]
    k = p.get("k") or 0
    if not spots:
        return None
    if k >= len(spots):
        # Every spot looked at and none fit: looked at again after a while, from the first — the snow melts, a stack
        # is carried off, one stands elsewhere (22.11 «Проба»: the count ran past the spots in winter and stayed there,
        # «своя угольная яма: шаг отсюда не идёт» for good).
        if time.time() < float(p.get("rest") or 0):
            return None
        k = 0
    sx, sz = spots[k]
    y = int((me or [0, 110])[1])
    one = _cells_for(ctx) == 1
    last = k + 1 >= len(spots)

    def miss(r, k=k, last=last):
        _pit_put(r, k=k + 1, rest=time.time() + SITE_REST if last else 0)

    def found(r, c, msg, k=k, one=one):
        avoid = [q["area"] for q in (getattr(c, "view", None) or {}).get("plots") or [] if q.get("area")]
        spot = R.charpit_from_scan(msg, avoid)
        if spot:
            _pit_put(r, cells=[spot["a"]] if one else [spot["a"], spot["b"]], state="site", k=k)
        else:
            miss(r)
    return R.Deed("tree-pit-site", "найти место под угольную яму", ["scan", "box=%d,%d,%d,%d,%d,%d" % (sx - 4, y - 6, sz - 4, sx + 4, y + 4, sz + 4)],
                  night=True, quiet=True, done=found, fail=lambda r, c, msg: miss(r))


PIT_GONE = re.compile(r"ямы не нашёл: [^;]*не воздух и не поленница \((?!вне скана)")


def _pit_gone(r, msg, p, flag=True):
    """The place remembered as one's pit is no pit by the world's answer («ямы не нашёл: в … не воздух и не поленница
    (soil-low-normal)»: filled level, grown over, dug away): the memory of it is dropped, with the notes of a burn there,
    and the next look begins a new one — the same spot first (k kept). 22.11 «Проба»: «заложить», «разжечь» and «выкопать
    уголь» answered so for days at two filled holes, all four residents, and every copper and iron goal stopped on charcoal.
    True when the answer says so. Not when the place was merely out of the look («(вне скана)»: the pit stands, one is far
    from it) or the pit is there but open or unfinished («вокруг … открыто», «скан кончился»). flag=False: the answer is
    about a burn elsewhere (dug by its lid), the remembered pit is another one and stays."""
    if not PIT_GONE.search(msg or ""):
        return False
    cells = [c for c in (p.get("cells") or []) if isinstance(c, list) and len(c) == 3]
    if r is not None and flag:
        r.set_flag("tree-charpit", {"k": p.get("k") or 0})
        r.set_flag("tree-works", [w for w in (r.flag("tree-works") or []) if not (
            w.get("kind") == "charcoal" and isinstance(w.get("pos"), list) and len(w["pos"]) == 3
            and any(_by_pit(w["pos"], c) for c in cells))])
    return True


def _by_pit(pos, cell):
    """A burn's place (the lid) and a pit's cell are one pit: a step apart, the lid a layer or two over the cell."""
    return abs(pos[0] - cell[0]) + abs(pos[2] - cell[2]) <= 2 and abs(pos[1] - cell[1]) <= 2


def _lay_step(ctx, rt, n):
    p = _pit(ctx)
    return _routine().Deed("tree-pit-lay", "заложить угольную яму дровами", ["яма", "заложить", "at=%d,%d,%d" % tuple(p["cells"][0])],
                           done=lambda r, c, msg: _pit_put(r, state="laid"), fail=lambda r, c, msg: _pit_gone(r, msg, p))


def _burn_end(ctx, lid):
    """When a lid seen smouldering with no record of ours is done: its first sighting (charcoalpit.burn_words' ledger)
    and a burn's span; at least ten minutes on."""
    try:
        import charcoalpit as cp
        first = cp._seen(ctx.data, lid, time.time())
        return max(time.time() + 600, first + cp.burn_span(ctx.data) + 300)
    except Exception:      # noqa: BLE001
        return time.time() + 2400


def _light_step(ctx, rt, n):
    p = _pit(ctx)

    def lit(r, c, msg):
        _pit_put(r, state="lit")
        _note_work(r, "charcoal", _at(msg, "the charcoal pit at") or p["cells"][0], "",
                   time.time() + _minutes(msg, 40) * 60 + 600)

    def unlit(r, c, msg):
        smoulders = _at(msg, "тлеет под крышкой у")
        ready = "в яме ещё лежит уголь" in (msg or "") or "в яме готовый уголь" in (msg or "")
        if "lit, but" in (msg or ""):
            lit(r, c, msg)
        elif smoulders:
            # Already burning (24.11 «Проба» e283: Путята's pit lit by no order of his — «разжечь» failed ×3 on «яма уже
            # горит» and the goal was put off): it is his burn — waited out by its lid, then dug (tree-pit-out)
            _pit_put(r, state="lit")
            _note_work(r, "charcoal", smoulders, "", _burn_end(c, smoulders), grace=SEEN_GRACE)
        elif ready:
            # Burnt down with the charcoal in it: dug out first (the coal's way «из своей ямы»), then laid again
            _pit_put(r, state="lit")
            rows = [w for w in (r.flag("tree-works") or []) if w.get("kind") != "charcoal" or w.get("pos") != p["cells"][0]]
            r.set_flag("tree-works", (rows + [{"kind": "charcoal", "pos": list(p["cells"][0]), "what": "", "state": "ready",
                                               "until": round(time.time()), "t": round(time.time())}])[-12:])
        elif "не целиком" in (msg or ""):
            _pit_put(r, state="dug")            # laid short: laid again
        else:
            _pit_gone(r, msg, p)
    return _routine().Deed("tree-pit-light", "разжечь угольную яму", ["яма", "разжечь", "at=%d,%d,%d" % tuple(p["cells"][0])],
                           ok=r"is lit", done=lit, fail=unlit)


tree(Tree("угольная яма", ("угольная яма", "угольную яму", "яма", "charcoal pit"), "своя угольная яма (горит или прогорела)",
          _pit_have,
          [Way("разжечь заложенную", needs=[("огниво", 1), ("сухая трава", 1), ("дрова", 4), ("земля", PIT_SOIL)],
               step=_light_step, when=lambda c: _pit(c).get("state") == "laid"),
           Way("заложить дровами", needs=lambda c, n: [("дрова", PILE * len(_pit(c)["cells"]))], step=_lay_step,
               when=lambda c: _pit(c).get("state") == "dug" and bool(_pit(c).get("cells"))),
           Way("выкопать яму", step=_site_step, when=lambda c: _pit(c).get("state") in (None, "site"))], state=True))


def _coal_needs(ctx, n):
    ctx._coal_want = n                  # (the pit's size by it: _cells_for)
    return [("угольная яма", 1)]


def _dig_coal_step(ctx, rt, n):
    for w in pits(ctx):
        if w.get("state") == "ready":
            p = _pit(ctx)
            pos = w["pos"]
            # The remembered cell when it is this burn's pit; a burn elsewhere (a neighbour's, an older hole) — by its lid.
            cell = (p.get("cells") or [None])[0]
            at = cell if cell and _by_pit(pos, cell) else pos

            def out(r, c, msg, pos=pos):
                _forget_work(r, "charcoal", pos)
                _pit_put(r, state="dug")        # the hole stays: laid again next time

            def none(r, c, msg, pos=pos, p=p, mine=at is cell):
                lid = _at(msg, "тлеет под крышкой у")
                if lid:                         # (e283: not done yet — waited out again by its lid)
                    _forget_work(r, "charcoal", pos)
                    _note_work(r, "charcoal", lid, "", _burn_end(c, lid), grace=SEEN_GRACE)
                elif "угля в яме нет" in (msg or ""):
                    out(r, c, msg)
                elif _pit_gone(r, msg, p, flag=mine):
                    _forget_work(r, "charcoal", pos)
            return _routine().Deed("tree-pit-out", "выкопать уголь из своей ямы", ["яма", "выкопать", "at=%d,%d,%d" % tuple(at)],
                                   done=out, fail=none)
        if w.get("state") == "burning":
            return _wait(ctx, w, "жду, пока прогорит угольная яма %d %d" % (w["pos"][0], w["pos"][2]))
    return None


tree(Tree("уголь", ("уголь", "угля", "древесный уголь", "charcoal"), "уголь", lambda c: _count(c, r"^charcoal$"),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "charcoal", n)),
           Way("из своей ямы", needs=lambda c, n: [("место в сумке", 1)], step=_dig_coal_step,
               when=lambda c: any(w.get("state") in ("burning", "ready") for w in pits(c))),
           Way("своя угольная яма", needs=_coal_needs)], unit="шт"))


# ---- copper (§3.5) ----

def _nuggets_step(ctx, rt, n):
    """The routine's own ways to copper nuggets (the store, chunks crushed with a hammer, bits on the ground, the vein, a
    pan by the water): the first that can go now."""
    R = _routine()
    try:
        return next(iter(R.copper_nuggets(ctx, _rt(ctx, rt) or _Probe(), need=max(1, n))), None)
    except Exception:      # noqa: BLE001 — no village to pan round, a half-written state
        return None


# ---- the vein under a find (26.10 Железный Брод №10: «вернуться к местам, где находили поверхностную медь —
# там подземные запасы близко, добыть руду быстрее, чем промывкой»). 30 finds on the village's list, each «not dug: the
# vein lies 1-10 blocks straight below (oredig find=N, a copper pickaxe…)», two copper pickaxes in the village — and in
# the whole test no `oredig`: the tree went for the bits on the ground and the pan. A pickaxe at hand (or in the store):
# the shaft down to the vein under the find with the most bits (`oredig`), then the vein's plan (veinjob: the code digs
# the rest of it, its trips bring the chunks to the stores); the hammer crushes them into nuggets. ----

PICK_RX = r"^pickaxe-(copper|gold|silver|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$"
FIND_NEAR = 150             # finds within this of the centre first (by their bits), then the rest of VEIN_FAR
FIND_OFF = 86400            # a find whose shaft failed is left this long; one with no vein under it, a week


def _area(ctx):
    return ("village-%s" % ctx.vid) if getattr(ctx, "v", None) else "base"


def stored_count(ctx, rx):
    """How many of rx the census sees in the stores of its place."""
    try:
        import stocks
        r = re.compile(rx)
        return sum(int(h["n"]) for h in stocks.holdings(ctx.data)
                   if h["kind"] == "store" and h.get("area") == _area(ctx) and r.search(str(h["code"]).split(":")[-1]))
    except Exception:      # noqa: BLE001
        return 0


def under_finds(ctx, metal="copper", rt=None):
    """The finds of `metal` round its place not dug yet: [(bits seen, metres from the centre, id, spot)], best first —
    within FIND_NEAR the one with the most bits, then the nearest of the rest."""
    import ctl
    R = _routine()
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    lst = finds.get("finds") if isinstance(finds, dict) else finds
    c = ctx.center()
    if not c:
        return []
    r = _rt(ctx, rt)
    off = (r.flag("underfind-off") if r is not None else None) or {}
    out = []
    try:
        import veinjob
        import veinplan
        veins = [v for v in veinplan.all_veins(ctx.data) if v.get("done")]
    except Exception:      # noqa: BLE001 — no veins read: the finds as they are
        veinjob, veins = None, []
    for f in lst or []:
        if (f.get("metal") != metal and metal not in str(f.get("ore"))) or f.get("state") in ("dug", "empty", "shaft"):
            continue
        # Its vein taken whole by the vein's plan already, the find not written dug yet (veinjob.sweep writes it): no shaft
        # down the worked-out ground (19.11 «Проба» e240, find #23).
        if veinjob is not None and veins and veinjob.taken_under(ctx.data, f, veins):
            continue
        if float(off.get(str(f.get("id"))) or 0) > time.time():
            continue
        spots = [s for s in f.get("spots") or [] if isinstance(s, list) and len(s) >= 3 and s[1] >= 60]
        if not spots:
            continue
        d = math.dist([spots[0][0], spots[0][2]], [c[0], c[-1]])
        if d <= R.VEIN_FAR:
            out.append((len(f.get("spots") or []), round(d), f["id"], spots[0]))
    return sorted(out, key=lambda x: (x[1] > FIND_NEAR, -x[0] if x[1] <= FIND_NEAR else 0, x[1]))


def pick_at_hand(ctx):
    return ctx.count(PICK_RX) > 0


def vein_can(ctx):
    """A pickaxe that takes the vein in its bag, or one in the village's store."""
    return pick_at_hand(ctx) or stored_count(ctx, PICK_RX) > 0


COPPER_ORE_RX = r"^ore-(poor|medium|rich|bountiful)-nativecopper-"


def ore_have(ctx):
    """The chunks of copper ore it carries and its place's stores hold."""
    return _count(ctx, COPPER_ORE_RX) + stored_count(ctx, COPPER_ORE_RX)


# oredig's end: «find #1: a shaft of 22 blocks down to y 108 at 512101 513819; the vein of nativecopper (copper) at y 107; …»
VEIN_AT = re.compile(r"down to y -?\d+ at (-?\d+) (-?\d+); the vein of \S+ \(\S+\) at y (-?\d+)")


def _vein_step(ctx, rt, n):
    R = _routine()
    import veinjob
    if veinjob.active(ctx.data, ctx.id):
        return None                         # (the vein's plan has the body: the occupation waits, occupation.soul_tick)
    if not pick_at_hand(ctx):
        return R.store_tool(ctx, "pickaxe")
    cands = under_finds(ctx, rt=rt)
    if not cands:
        return None
    bits, d, fid, spot = cands[0]

    def put_off(r, secs, fid=fid):
        if r is not None:
            off = dict(r.flag("underfind-off") or {})
            off[str(fid)] = time.time() + secs
            r.set_flag("underfind-off", off)

    def dug(r, c, msg, fid=fid):
        m = VEIN_AT.search(msg or "")
        if not m:
            put_off(r, 7 * FIND_OFF)        # no vein under it (or none left): another find
            return
        x, z, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # The rest of the vein by its plan: the land read whole, the blocks dug in order, the chunks to the stores.
        said = veinjob.start(c.data, c.id, [x, y, z], "жила под находкой %s" % fid, "auto")
        if r is not None:
            r.note("жила под находкой %s: %s" % (fid, said))
        try:
            import village
            village.diary_add(c.data, c.id, "дошёл шахтой до медной жилы под находкой %s (y %d)" % (fid, y))
        except Exception:      # noqa: BLE001
            pass
    return R.Deed("tree-oredig-%s" % fid, "медь из жилы под находкой %s (видели %d кусочков, %d м от центра)" % (fid, bits, d),
                  ["oredig", "find=%s" % fid], ok=r"took|vein|shaft", done=dug,
                  fail=lambda r, c, msg: put_off(r, FIND_OFF))


def _crush_step(ctx, rt, n):
    """With a hammer: the copper ore in the bag crushed into nuggets, else the store's chunks taken for it."""
    R = _routine()
    if not ctx.count(r"^hammer-"):
        return None
    if ctx.count(r"^ore-[a-z]+-nativecopper"):
        try:
            return next(iter(R.copper_vein(ctx, _rt(ctx, rt) or _Probe(), max(1, n))), None)
        except Exception:      # noqa: BLE001
            return None
    return R.ore_from_store(ctx, max(1, n) + _count(ctx, r"^nugget-nativecopper$"))


tree(Tree("медная руда", ("медная руда", "медную руду", "медной руды", "руда меди", "жила под находкой", "copper ore"),
          "куски медной руды (в сумке и на складе посёлка)", ore_have,
          [Way("жила под находкой", step=_vein_step, when=vein_can,
               words="медная кирка при себе или на складе: шахта к жиле под находкой (oredig), дальше план жилы")],
          unit="шт"))


# ---- tin and iron out of the ground by the pick's reading (27.10 Железный Брод, the step to iron: oredeep.py — a winding
# stair at the village's best reading, the pick's node probes on the way down, galleries, the vein, trips up to the
# stores; the reading's floor by the scouting's effort, 27.10). ----

def _deep_step(group):
    def step(ctx, rt, n):
        if rt is None:
            return None
        import oredeep
        return oredeep.step(ctx, rt, group, n)
    return step


def _deep_can(group):
    def when(ctx):
        try:
            import oredeep
            return oredeep.can(ctx, group, pick=False)          # (the pickaxe is a need of the way: _deep_needs_of)
        except Exception:      # noqa: BLE001 — a half-written ledger: not now
            return False
    return when


def _deep_why(group):
    def why(ctx):
        import oredeep
        return oredeep.why_not(ctx, group)
    return why


def _deep_needs(ctx, n):
    """The prospecting pick in the bag up on the land (30.10 Железный Брод №15: two stairs dug blind, both copper
    pickaxes worn out, no tin): the stair's node probes are the way to the ore; under ground the mine's own retreat."""
    try:
        import oredeep
        if oredeep.underground(ctx):
            return []
    except Exception:      # noqa: BLE001
        pass
    return [("медный щуп", 1)]


def _deep_needs_of(group):
    """_deep_needs and the pickaxe of the group's tier when there is none (_pick_need)."""
    def needs(ctx, n):
        import oredeep
        tier = oredeep.GROUPS[group]["tier"]
        return _deep_needs(ctx, n) + (_rock_pick_need(ctx) if tier > 2 else []) + _pick_need(ctx, tier)     # (the cheap copper one first)
    return needs


def _pick_need(ctx, tier):
    """A pickaxe the deep mine takes, when none of its tier is in the bag or the place's stores: the tree to make it
    («медная кирка»: the molds and the copper of the village; 08.11 «Брод» №63 — «касситерита не знаю, где взять (нужна
    кирка медная или лучше — ни в сумке, ни на складе)», 312 copper chunks in the stores, pickaxe molds in three bags)."""
    try:
        import oredeep
        if oredeep.pick_tier(ctx) >= tier or stored_count(ctx, oredeep.pick_rx(tier)) > 0:
            return []
    except Exception:      # noqa: BLE001
        return []
    tid = "медная кирка" if tier <= 2 else "бронзовая кирка"
    return [(tid, 1)] if tid in S.TREES else []


def _rock_pick_need(ctx):
    """A copper pickaxe for the stair's rock of a mine whose ore takes a stronger one (iron: bronze), when the bag and the
    stores have none: the bronze is kept for the ore — the dig takes the weakest that takes the block (Mining.cs
    EquipLeast). 08.11 «Брод» №65: Велимир's second bronze pickaxe wore out on the granite of the iron stair, no other in
    his bag; one more is 2 tin of the 16 the anvil wants 18 of."""
    try:
        import oredeep
        if any(re.match(r"^pickaxe-(copper|gold|silver)$", c or "") for c, _n in ctx.bag()) \
                or stored_count(ctx, r"^pickaxe-(copper|gold|silver)$") > 0:
            return []
    except Exception:      # noqa: BLE001
        return []
    return [("медная кирка", 1)] if "медная кирка" in S.TREES else []


def _ore_stock(group):
    """Chunks a mine of the group is dug for at least (oredeep.STOCK): several casts, not one (07.11)."""
    import oredeep
    return oredeep.STOCK.get(group, 0)


def _deep_have(group):
    def have_(ctx):
        import oredeep
        return oredeep.have(ctx, group)
    return have_


tree(Tree("касситерит", ("касситерит", "касситерита", "оловянная руда", "оловянную руду", "оловянной руды", "руда олова",
                         "руду олова", "tin ore", "cassiterite"),
          "куски оловянной руды — касситерит (на складе посёлка и в сумке)", _deep_have("tin"),
          [Way("шахта по щупу", needs=_deep_needs_of("tin"), step=_deep_step("tin"), when=_deep_can("tin"), why=_deep_why("tin"),
               words="медная кирка (или лучше) при себе или на складе и показание щупа с касситеритом у деревни "
                     "(`занятие разведка руды`): винтовая лестница вниз у лучшего показания, щуп в стене, штреки, жила")],
          unit="шт", stock=_ore_stock("tin")))

tree(Tree("железная руда", ("железная руда", "железную руду", "железной руды", "руда железа", "руду железа", "лимонит",
                            "гематит", "магнетит", "iron ore"),
          "куски железной руды — лимонит, гематит, магнетит (на складе посёлка и в сумке)", _deep_have("iron"),
          [Way("шахта по щупу", needs=_deep_needs_of("iron"), step=_deep_step("iron"), when=_deep_can("iron"), why=_deep_why("iron"),
               words="бронзовая кирка (или железная) при себе или на складе — медной железную руду не взять — и "
                     "показание щупа с железной рудой у деревни (`занятие разведка руды`): лестница вниз, щуп, жила")],
          unit="шт", stock=_ore_stock("iron")))

tree(Tree("самородки", ("самородки", "самородков", "самородки меди", "20 самородков", "медь", "nugget", "nuggets"),
          "самородки меди", lambda c: _count(c, r"^nugget-nativecopper$"),
          [Way("со склада", step=lambda c, rt, n: _routine().store_exact(c, "nugget-nativecopper", n)),
           # (the hammer a need, not a condition: a neighbour's is asked for — 08.11 «Брод» №66, Велимир's copper ore ×3 in
           # his bag, «раздробить руду молотом сейчас не годится», the hammer in Мирослав's)
           Way("раздробить руду молотом", step=_crush_step,
               needs=lambda c, n: [] if c.count(r"^hammer-") else [("медный молот", 1)],
               when=lambda c: c.count(r"^hammer-") > 0 or c.count(r"^ore-[a-z]+-nativecopper") > 0
               or stored_count(c, r"^ore-[a-z]+-nativecopper") > 0),
           Way("жила под находкой", step=_vein_step, when=vein_can),
           Way("добыть", step=_nuggets_step)], unit="шт"))

# The tongs take rope only (recipes/grid/tool/tongs.json: 6 sticks, 1 rope); the tree «верёвка» counts flax twine too (a
# fishing line takes either) — with twine in the bag the tongs' craft went for a rope there was not (26.10 eng-semena).
tree(Tree("канат", ("канат", "верёвка для клещей"), "верёвка (не льняная нить)", lambda c: _count(c, r"^rope$"),
          [Way("со склада", step=S._store_first("rope")),
           Way("свить из рогоза", needs=lambda c, n: [("верхушки рогоза", 6 * max(1, n))], step=S._rope_step)],
          hidden=True))

# «щипцы» too (16.11 «Проба» e180: Ярополк «хочу щипцы 1 да» — «не знаю такой цели», his smith stood on «need tongs»).
tree(Tree("клещи", ("клещи", "клещей", "щипцы", "щипцов", "деревянные клещи", "прихват", "tongs"), "клещи", lambda c: _count(c, r"^tongs"),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "tongs", 1)),
           Way("сделать", needs=[("палки", 6), ("канат", 1)],
               step=lambda c, rt, n: _routine().Deed("tree-tongs", "сделать клещи для тигля", ["craft", "what=tongs", "n=1"],
                                                     ok=r"crafted"))]))


def _bloom_seen(ctx):
    """Blooms in the bag or the village's stores (the census): the hand's forging takes them from the stores by the anvil."""
    return ctx.count(r"^ironbloom$") + stored_count(ctx, r"^ironbloom$")


def _bloom_forge_step(ctx, rt, n):
    k = max(1, min(8, int(n or 1) - _count(ctx, r"^ingot-iron$")))
    return _routine().Deed("tree-bloom-forge", "отковать крицы в слитки железа руками ×%d" % k, ["bloom", "forge", "n=%d" % k],
                           ok=r"forged [1-9]")


# Iron ingots by hand at the village's smithy, no helve hammer (17.11 «Проба»: «Отправь кого-то из неписей ковать
# крицу в поселковой кузнице… нужны слитки металла» — Ярополк and Марфа answered «не умею»: nothing led «слиток железа» to the
# anvil). The bloom's forging: macros.py bloom_forge → smith what=ironbloom n= (Smithing.cs SmithMany).
tree(Tree("слиток железа", ("слиток железа", "слитки железа", "железный слиток", "железные слитки",
                           "железо", "крицу перековать", "перековать крицу", "отковать крицу", "ковать крицу", "ingot-iron"),
          "слитки железа", lambda c: _count(c, r"^ingot-iron$"),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, r"^ingot-iron$", n)),
           Way("отковать крицу у наковальни руками", needs=[("клещи", 1)], step=_bloom_forge_step,
               when=lambda c: _bloom_seen(c) > 0,
               why=lambda c: "крицы нет ни в сумке, ни на складах: сперва сыродутная печь (help железо)",
               words="крица (на складе у кузни), клещи, молоток, древесный уголь; горн с мехами и бронзовая наковальня "
                     "деревни: греешь крицу мехами, бьёшь молотком, остывшую греешь снова"),
           # (no bloom anywhere: the bloomery's smelt first — the ore crushed into nuggets, charcoal, the furnace of fire
           # bricks, then the bloom forged by hand as above; stage Б4, docs/ladder.md)
           Way("крица из сыродутной печи", needs=lambda c, n: [("крица", max(1, min(8, int(n or 1) - _count(c, r"^ingot-iron$")))),
                                                               ("клещи", 1)],
               step=_bloom_forge_step,
               words="железная руда, раздробленная молотом в самородки, древесный уголь и сыродутная печь: плавка 10 игровых "
                     "часов, крицу забрать клещами, потом отковать у наковальни")],
          unit="шт"))


def _pit_fire(ctx):
    h = _hearth(ctx)
    me = _pos(ctx)
    return 1 if _fire_near(ctx, r=16, lit=False) or (h and me and _d2(h, me) <= S.HEARTH_NEAR) else 0


tree(Tree("кострище", ("кострище", "костровище", "firepit"), "кострище в 16 м (или очаг деревни)", _pit_fire,
          [Way("сложить", needs=[("дрова", 4), ("сухая трава", 1)],
               step=lambda c, rt, n: _routine().Deed("fire-pit-build", "сложить кострище", ["campfire", "build=true"],
                                                     ok=r"built|firepit|burn", quiet=True))], state=True))


def _cast_step(tool):
    def step(ctx, rt, n):
        R = _routine()
        left = str(((ctx.body() or {}).get("hands") or {}).get("left") or "")
        if not left.startswith("tongs"):
            return R.Deed("tongs-hold", "взять клещи в левую руку", ["equip", "what=tongs", "hand=left"])

        def poured(r, c, msg, tool=tool):
            if r is not None and re.search(r"cooling", msg or ""):
                r.set_flag("tree-cast", tool)
        return R.Deed("tree-smelt-" + tool, "выплавить медь и отлить: %s" % R.TOOL_RU.get(tool, tool),
                      ["smelt", "metal=copper", "mold=toolmold-*-fired-%s" % tool, "take=true"], ok=r"took [1-9]|cooling",
                      done=poured)
    return step


def _casts_step(ctx, rt, n):
    return _routine().Deed("tree-casts", "вынуть остывшую отливку из формы", ["casts", "wait=120"], ok=r"took [1-9]",
                           done=lambda r, c, msg: r.set_flag("tree-cast", None),
                           fail=lambda r, c, msg: r.set_flag("tree-cast", None))


for _tool, _gen, _w, _t in TOOLS:
    _head = r"^%shead-copper$" % _tool
    tree(Tree("отливка " + _gen, ("отливка " + _gen, "головка " + _gen, "%shead-copper" % _tool)
              + (("медная отливка", "отливка", "отлить медь") if _tool == "pickaxe" else ()),
              "медная головка " + _gen, (lambda rx: lambda c: _count(c, rx))(_head),
              [Way("со склада", step=(lambda rx: lambda c, rt, n: _store_rx(c, rx, 1))(_head)),
               Way("вынуть из формы", step=_casts_step,
                   when=(lambda t: lambda c: (_rt(c) is not None and _rt(c).flag("tree-cast") == t))(_tool)),
               Way("отлить", needs=[("тигель", 1), ("форма " + _gen, 1), ("самородки", 20), ("уголь", 11), ("клещи", 1),
                                    ("огниво", 1), ("кострище", 1)], step=_cast_step(_tool))]))
    _made = {"axe": "axe-felling-copper"}.get(_tool, _tool + "-copper")
    tree(Tree(_t, _w, TOOL_TITLES.get(_tool, _t), (lambda t: lambda c: _count(c, _routine().copper_tool_rx(t)))(_tool),
              [Way("со склада", step=(lambda m: lambda c, rt, n: _store_rx(c, r"^%s$" % re.escape(m), 1))(_made)),
               Way("насадить на рукоять", needs=[("отливка " + _gen, 1), ("палки", 1)],
                   step=(lambda m, t: lambda c, rt, n: _routine().Deed("tree-haft-" + t, "насадить медную головку: %s" % m,
                                                                     ["craft", "what=" + m, "n=1"], ok=r"crafted"))(_made, _t))]))


# ---- tin bronze (01.11 Железный Брод №31, the step after copper): cassiterite crushed with a hammer into tin nuggets, as
# the copper ore; tin and copper nuggets in one crucible in the shares of the game's alloy (recipes/alloy/tinbronze.json:
# tin 8–12 %, copper 88–92 % — 2 and 18 of the 20 nuggets a tool mold's 100 units take; the mod splits them itself:
# `smelt alloy=tinbronze`, Smelting.cs AlloyFor/AlloyCounts), poured into the copper age's fired molds (a tool mold takes
# any metal its head is made of), the cast taken out hot into water (Quench.cs CoolInWater: not iron), hafted. ----

TIN_NUGGET = r"^nugget-cassiterite$"
TIN_ORE_RX = r"^ore-(poor|medium|rich|bountiful)-cassiterite-"
BRONZE_COPPER, BRONZE_TIN = 18, 2       # nuggets of a cast (100 units): 10 % tin, the middle of the recipe's 8–12 %


def _tin_space(ctx):
    """How many tin nuggets the bag takes now: the free places and what their own stack lacks (stacks of 128)."""
    n = _count(ctx, TIN_NUGGET)
    return max(0, 16 - ctx.used()) * 128 + (128 - n % 128 if n % 128 else 0)


def _tin_from_store(ctx, short):
    """Chunks of cassiterite from the stores of its place, the richest first, as many as `short` nuggets take."""
    if short <= 0:
        return None
    try:
        import crushwork
        import stocks
        by = {}
        rx = re.compile(TIN_ORE_RX)
        for h in stocks.holdings(ctx.data):
            code = str(h["code"]).split(":")[-1]
            if h["kind"] == "store" and h.get("area") == _area(ctx) and rx.search(code):
                by[code] = by.get(code, 0) + int(h["n"])
    except Exception:      # noqa: BLE001
        return None
    for code, n in sorted(by.items(), key=lambda kv: -crushwork.per_chunk(kv[0])):
        per = max(1, crushwork.per_chunk(code))
        d = _routine().store_exact(ctx, code, min(n, -(-short // per)))
        if d:
            return d
    return None


def _tin_ore_need(ctx, n):
    """Chunks the crushing takes: what is there of them, up to the goal's with the stock (08.11 «Брод» №63: 16 of 18 in the
    basket and nothing crushed — the whole 18 asked first); none there — a mine for the stock (S.stock_n)."""
    want = S.stock_n("касситерит", max(1, n))
    have = S.have(ctx, "касситерит")
    return min(have, want) if have > 0 else want


def _tin_hint(ctx):
    """The plan's word on tin when the crushing does not go yet (07.11 «Брод» №42): the cassiterite in the place's stores."""
    import storeknow                # (a word of the plan: by what the resident knows)
    with storeknow.words(getattr(ctx, "data", None), getattr(ctx, "id", None)):
        n = stored_count(ctx, TIN_ORE_RX)
    if n <= 0:
        return None
    return "касситерит на складе ×%d — раздробить молотом%s" % (n, "" if ctx.count(r"^hammer-") else ", молот нужен")


def _tin_crush_step(ctx, rt, n):
    """With a hammer: the cassiterite in the bag crushed into tin nuggets (no more than the bag takes and n wants), else the
    store's chunks taken for it."""
    if not ctx.count(r"^hammer-"):
        return None
    short = max(1, n) - _count(ctx, TIN_NUGGET)
    if ctx.count(TIN_ORE_RX):
        k = min(_tin_space(ctx), max(1, short))
        if k <= 0:
            return None
        return _routine().Deed("crush-tin", "раздробить касситерит молотом", ["craft", "what=nugget-cassiterite", "n=%d" % k],
                               night=True)
    return _tin_from_store(ctx, short)


tree(Tree("оловянные самородки", ("оловянные самородки", "оловянных самородков", "самородки олова", "олово", "олова",
                                  "nugget-cassiterite", "tin nuggets"),
          "самородки олова (из касситерита)", lambda c: _count(c, TIN_NUGGET),
          [Way("со склада", step=lambda c, rt, n: _routine().store_exact(c, "nugget-cassiterite", n)),
           # (as many chunks as nuggets: a poor one gives one — the chunks fetched for it are the goal's, not «spare»)
           # (the chunks with the stock: none left — a mine for several casts, not for this one: S.stock_n; some there —
           # those crushed first, the rest after: 08.11 «Брод» №63 — 16 of 18 in the basket, nothing crushed, «не выходит»)
           Way("раздробить касситерит молотом", needs=lambda c, n: [("касситерит", _tin_ore_need(c, n)),
                                                                    ("медный молот", 1)],
               step=_tin_crush_step, hint=_tin_hint)], unit="шт"))

# (tool, the mold's genitive, the bronze tool's words, its title)
BRONZE_TOOLS = (("pickaxe", "кирки", ("бронзовая кирка", "бронзовую кирку", "бронзовой кирки", "pickaxe-tinbronze"), "бронзовая кирка"),
                ("axe", "топора", ("бронзовый топор", "бронзового топора", "axe-felling-tinbronze"), "бронзовый топор"),
                ("shovel", "лопаты", ("бронзовая лопата", "бронзовую лопату", "shovel-tinbronze"), "бронзовая лопата"),
                ("hoe", "мотыги", ("бронзовая мотыга", "бронзовую мотыгу", "hoe-tinbronze"), "бронзовая мотыга"),
                ("hammer", "молота", ("бронзовый молот", "бронзового молота", "hammer-tinbronze"), "бронзовый молот"),
                ("prospectingpick", "щупа", ("бронзовый щуп", "бронзового щупа", "prospectingpick-tinbronze"), "бронзовый щуп"))


def bronze_tool_rx(tool):
    """A tool of bronze or later (a bronze goal is met by an iron one too)."""
    stem = "axe-felling" if tool == "axe" else tool
    return r"^%s-(tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$" % re.escape(stem)


def _bronze_cast_step(tool):
    def step(ctx, rt, n):
        R = _routine()
        left = str(((ctx.body() or {}).get("hands") or {}).get("left") or "")
        if not left.startswith("tongs"):
            return R.Deed("tongs-hold", "взять клещи в левую руку", ["equip", "what=tongs", "hand=left"])

        def poured(r, c, msg, tool=tool):
            if r is not None and re.search(r"cooling", msg or ""):
                r.set_flag("tree-cast", "bronze-" + tool)
        return R.Deed("tree-bronze-" + tool, "сплавить бронзу (медь и олово) и отлить: %s" % R.TOOL_RU.get(tool, tool),
                      ["smelt", "alloy=tinbronze", "mold=toolmold-*-fired-%s" % tool, "take=true"], ok=r"took [1-9]|cooling",
                      done=poured)
    return step


for _tool, _gen, _w, _t in BRONZE_TOOLS:
    _head = r"^%shead-tinbronze$" % _tool
    tree(Tree("бронзовая отливка " + _gen, ("бронзовая отливка " + _gen, "бронзовая головка " + _gen, "%shead-tinbronze" % _tool)
              + (("бронзовая отливка", "отлить бронзу", "бронза", "бронзу") if _tool == "pickaxe" else ()),
              "бронзовая головка " + _gen, (lambda rx: lambda c: _count(c, rx))(_head),
              [Way("со склада", step=(lambda rx: lambda c, rt, n: _store_rx(c, rx, 1))(_head)),
               Way("вынуть из формы", step=_casts_step,
                   when=(lambda t: lambda c: (_rt(c) is not None and _rt(c).flag("tree-cast") == "bronze-" + t))(_tool)),
               Way("сплавить и отлить", needs=[("тигель", 1), ("форма " + _gen, 1), ("самородки", BRONZE_COPPER),
                                               ("оловянные самородки", BRONZE_TIN), ("уголь", 11), ("клещи", 1),
                                               ("огниво", 1), ("кострище", 1)], step=_bronze_cast_step(_tool))]))
    _made = {"axe": "axe-felling-tinbronze"}.get(_tool, _tool + "-tinbronze")
    tree(Tree(_t, _w, _t, (lambda t: lambda c: _count(c, bronze_tool_rx(t)))(_tool),
              [Way("со склада", step=(lambda t: lambda c, rt, n: _store_rx(c, bronze_tool_rx(t), 1))(_tool)),
               Way("насадить на рукоять", needs=[("бронзовая отливка " + _gen, 1), ("палки", 1)],
                   step=(lambda m, t: lambda c, rt, n: _routine().Deed("tree-haft-bronze-" + t, "насадить бронзовую головку: %s" % m,
                                                                     ["craft", "what=" + m, "n=1"], ok=r"crafted"))(_made, _tool))]))


# ---- the village ladder's missing goals (stage Б4 of the audit plan, docs/ladder.md «Недостающие деревья целей», 22.11):
# the first anvil (copper, cast whole in its clay mold — the routine's anvil_work as a goal any resident can take), a
# barrel, the bronze anvil, the bloomery from nothing (fire clay of calcined flint, fire bricks fired), iron tools smithed
# from ingots, the iron anvil welded with borax. Each is built on body orders that exist: `form`/`kiln`, `smelt`/`casts`,
# `build`, `craft`, `roast`, `grind`, `bloom`, `smith`, `weldanvil`. The ladder counts the same things village-wide by these
# codes (the stores and every bag; a thing set down — an anvil, a barrel, a bloomery — by the census's objects: placed()). ----

ANVIL_RX = r"^anvil-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$"       # any anvil (tier 1 and up)
BRONZE_ANVIL_RX = r"^anvil-(tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$"       # tier 2 and up: iron works on it
IRON_ANVIL_RX = r"^anvil-(iron|meteoriciron|steel)$"
BARREL_RX = r"^barrel$"
BLOOMERY_RX = r"^bloomerybase-(north|east|south|west)$"     # a bloomery standing: its base (the chimney goes on it)
FIRE_BRICK_RX = r"^burnedbrick-fire$"
FIRE_BRICK_RAW = r"^rawbrick-fire$"
FIRE_CLAY_RX = r"^clay-fire$"
FLINT_POWDER_RX = r"^powder-flint$"
CALCINED_RX = r"^calcined-flint$"
IRON_NUGGET_RX = r"^nugget-(hematite|limonite|magnetite)$"
IRON_ORE_RX = r"^ore-(poor|medium|rich|bountiful)-(hematite|limonite|magnetite)-"
BORAX_RX = r"^powder-borax$"
BORAX_ORE_RX = r"^ore-borax$"
IRON_BLOOM_RX = r"^ironbloom$"
_IRON = "(iron|meteoriciron|steel)"
IRON_TOOL_RX = {"pickaxe": r"^pickaxe-%s$" % _IRON, "axe": r"^axe-felling-%s$" % _IRON,
                "shovel": r"^shovel-%s$" % _IRON, "hammer": r"^hammer-%s$" % _IRON}
IRON_TOOLS_RX = r"^(pickaxe|axe-felling|shovel|hammer)-%s$" % _IRON          # any of the four, for the ladder
ANVIL_MOLD_CLAY = 31        # recipes/clayforming/anvilmold.json: 750 voxels — 30 lumps, one spare
ANVIL_BRONZE_COPPER, ANVIL_BRONZE_TIN = 162, 18      # 180 nuggets (900 units), 10 % tin as the tools' bronze
BLOOMERY_BRICKS = 12        # recipes/grid bloomerybase (8) and bloomerychimney (4); a pit kiln fires 12 bricks
BRICK_FIRE_CLAY = 4         # recipes/grid/rawbrick.json: 4 clay of one kind → a raw brick
FIRE_CLAY_BATCH = 8         # recipes/grid/clay.json: 8 red or blue clay round 1 powdered flint → 8 fire clay
BLOOM_NUGGETS = 20          # a bloomery's least batch (Ironworks.cs start: 20–120 nuggets, a charcoal for every 20)
BARREL_PLANKS, BARREL_STICKS = 3, 4      # recipes/grid/barrel.json «SPS,_P_,SPS», no tool
ANVIL_PART_INGOTS = 5       # anvilpart-base / -top: 196 and 210 voxels, 5 ingots each (ORDERS.md weldanvil)
SMITH_COAL = 4              # charcoal a forging takes at least (smithwork.resume)
ANVIL_RING = ((2, 0), (0, 2), (-2, 0), (0, -2), (2, 1), (-2, 1), (2, -1), (-2, -1))     # by the forge, no smithy plan


def _objects(ctx):
    """[(code, [x, y, z])] of the blocks the census lists in the village's place (anvils, forges, bellows, barrels…)."""
    try:
        import stocks
        a = stocks.area(ctx.data, _area(ctx)) or {}
    except Exception:      # noqa: BLE001
        return []
    return [(str(o.get("block") or "").split(":")[-1], [int(v) for v in o["pos"][:3]]) for o in a.get("objects") or []
            if isinstance(o, dict) and isinstance(o.get("pos"), list) and len(o["pos"]) >= 3]


def placed(ctx, rx):
    """Blocks matching rx standing in the village's place by the census (an anvil set down, a barrel, a bloomery), else one
    in sight within 48 m (the census not taken since): a player's knowledge, not the map."""
    r = re.compile(rx)
    n = sum(1 for code, _p in _objects(ctx) if r.search(code))
    return n or (1 if seen(ctx, rx, 48) else 0)


def others_carry(ctx, rx):
    """Of rx in the bags of the other residents of the village."""
    try:
        return sum(int(ctx.count(rx, r) or 0) for r in ctx.residents() if str(r) != str(ctx.id))
    except Exception:      # noqa: BLE001 — a look with no residents: the own bag only
        return 0


def village_count(ctx, rx):
    """The village's: its own bag, the neighbours' bags, the stores (census), the blocks set down — as the ladder counts."""
    return _count(ctx, rx) + others_carry(ctx, rx) + stored_count(ctx, rx) + placed(ctx, rx)


def _done(ctx, key):
    try:
        return ctx.done(key)
    except Exception:      # noqa: BLE001
        return None


def forge_at(ctx):
    """The village's forge: the routine's record (done «forge»), else the census's first forge; None."""
    f = _done(ctx, "forge")
    if isinstance(f, list) and len(f) >= 3:
        return [int(v) for v in f[:3]]
    return next((p for code, p in _objects(ctx) if code == "forge"), None)


def iron_smithy(ctx):
    """(forge, anvil) where iron is worked, by the census: a forge with bellows by it (a forge alone holds ~750 °C, iron
    works from ~770: docs/game-facts.md) and an anvil of tier 2 or better within 8 m of that forge; None."""
    objs = _objects(ctx)
    bellows = [p for code, p in objs if code.startswith("bellows")]
    anvils = [p for code, p in objs if re.match(BRONZE_ANVIL_RX, code)]
    for code, f in objs:
        # (bellows «beside» as macros.bloom_smithy.blown reads it: the same level, one cell off — a looser look here let
        # the tree begin and `bloom forge` then answer that the forge has no bellows)
        if code != "forge" or not any(q[1] == f[1] and abs(f[0] - q[0]) + abs(f[2] - q[2]) == 1 for q in bellows):
            continue
        near = sorted((q for q in anvils if math.dist(f, q) <= 8), key=lambda q: math.dist(f, q))
        if near:
            return f, near[0]
    return None


def _anvil_cells(ctx):
    """Cells to set an anvil down by the village's forge: the smithy's floor by its plan (routine.smithy_cells, those about
    two blocks from the forge first — as the routine's anvil_work), else a ring round the forge; [] with no forge known."""
    forge = forge_at(ctx)
    if forge is None:
        return []
    R = _routine()
    try:
        cells = [c for c in R.smithy_cells(ctx, R.smithy_project(ctx)) if c != forge]
    except Exception:      # noqa: BLE001 — no board's projects in this look
        cells = []
    if cells:
        return sorted(cells, key=lambda c: abs(abs(c[0] - forge[0]) + abs(c[2] - forge[-1]) - 2))
    return [[forge[0] + dx, forge[1], forge[2] + dz] for dx, dz in ANVIL_RING]


def _put_left(ctx):
    """The cells by the forge not tried yet for an anvil (a failed set-down moves to the next)."""
    rt = _rt(ctx)
    k = int((rt.flag("tree-anvil-cell", 0) if rt is not None else 0) or 0)
    return _anvil_cells(ctx)[k:]


def _anvil_have(rx, record=False):
    """1 when the village has an anvil of rx: set down (the census, sight, this resident's own set-down; record — the
    routine's «anvil» done too), in a store or a neighbour's bag; in the own bag only when there is nowhere to set it down
    (no forge known, every cell by it tried) — else the goal ends with it standing by the forge."""
    def have(ctx):
        rt = _rt(ctx)
        put = (rt.flag("tree-anvil-put") or {}) if rt is not None else {}
        n = others_carry(ctx, rx) + stored_count(ctx, rx) + placed(ctx, rx) + sum(1 for code in put if re.search(rx, code))
        if record and _done(ctx, "anvil"):
            n += 1
        if not _put_left(ctx):
            n += _count(ctx, rx)
        return 1 if n > 0 else 0
    return have


def _anvil_put_step(rx, ru):
    """The anvil in the bag set down by the forge (`build what=anvil-… cells=`), as the routine's anvil_work: recorded as the
    village's «anvil» (village.set_done), a cell that does not take it — the next one."""
    def step(ctx, rt, n):
        code, _k = ctx.best(rx)
        cells = _put_left(ctx)
        if not code or not cells:
            return None
        cell = cells[0]

        def put(r, c, msg, cell=cell, code=code):
            if r is not None:
                r.set_flag("tree-anvil-put", dict(r.flag("tree-anvil-put") or {}, **{code: cell}))
            try:
                import village
                village.set_done(c.data, c.vid, "anvil", cell, c.name(c.id), "наковальня в кузне (%s)" % code)
                village.diary_add(c.data, c.id, "поставил наковальню у горна — теперь можно ковать")
            except Exception:      # noqa: BLE001
                pass

        def missed(r, c, msg):
            if r is not None:
                r.set_flag("tree-anvil-cell", int(r.flag("tree-anvil-cell", 0) or 0) + 1)
        return _routine().Deed("tree-anvil-put", "поставить %s у горна (%d %d)" % (ru, cell[0], cell[2]),
                               ["build", "what=" + code, "cells=[[%d,%d,%d]]" % tuple(cell)], ok=r"placed 1 of 1",
                               done=put, fail=missed)
    return step


def _anvil_cast_step(alloy):
    """The anvil cast whole: `smelt metal=copper | alloy=tinbronze mold=toolmold-*-fired-anvil take=true` — the mod puts the
    mold by the fire, takes exactly the 900 units the mold wants (180 nuggets) and breaks the mold to take the anvil out, as a
    player does (Smelting.cs EmptyToolMold); still cooling — `casts` later."""
    def step(ctx, rt, n):
        R = _routine()
        left = str(((ctx.body() or {}).get("hands") or {}).get("left") or "")
        if not left.startswith("tongs"):
            return R.Deed("tongs-hold", "взять клещи в левую руку", ["equip", "what=tongs", "hand=left"])

        def poured(r, c, msg, alloy=alloy):
            if r is not None and re.search(r"cooling", msg or ""):
                r.set_flag("tree-cast", "anvil-" + alloy)
        said = "выплавить медь и отлить наковальню" if alloy == "copper" else "сплавить бронзу и отлить бронзовую наковальню"
        return R.Deed("tree-anvil-" + alloy, said + " (900 единиц металла)",
                      ["smelt", "metal=copper" if alloy == "copper" else "alloy=" + alloy, "mold=toolmold-*-fired-anvil",
                       "take=true"], ok=r"took [1-9]|cooling", done=poured)
    return step


def _anvil_fuel():
    return int(getattr(_routine(), "ANVIL_FUEL", 14))


def _anvil_needs(alloy):
    def needs(ctx, n):
        R = _routine()
        metal = [("самородки", int(getattr(R, "ANVIL_NUGGETS", 180)))] if alloy == "copper" else \
            [("самородки", ANVIL_BRONZE_COPPER), ("оловянные самородки", ANVIL_BRONZE_TIN)]
        return [("тигель", 1), ("форма наковальни", 1)] + metal + [("уголь", _anvil_fuel()), ("клещи", 1), ("огниво", 1),
                                                                   ("кострище", 1)]
    return needs


def _anvil_put_when(rx):
    return lambda c: _count(c, rx) > 0 and bool(_put_left(c))


def _cast_waits(flag):
    return lambda c: _rt(c) is not None and _rt(c).flag("tree-cast") == flag


ware("форма наковальни", ("форма наковальни", "форму наковальни", "формы наковальни", "toolmold anvil"), "форма наковальни",
     r"^toolmold-[a-z]+-fired-anvil$", "anvil", ANVIL_MOLD_CLAY)

tree(Tree("наковальня", ("наковальня", "наковальню", "наковальни", "медная наковальня", "медную наковальню",
                         "отлить наковальню", "anvil", "anvil-copper"),
          "наковальня у деревни", _anvil_have(ANVIL_RX, record=True),
          [Way("поставить у горна", step=_anvil_put_step(ANVIL_RX, "наковальню"), when=_anvil_put_when(ANVIL_RX)),
           Way("вынуть из формы", step=_casts_step, when=_cast_waits("anvil-copper")),
           Way("отлить из меди", needs=_anvil_needs("copper"), step=_anvil_cast_step("copper"),
               words="форма наковальни (30 глины, обжечь в ямной печи), тигель, 180 самородков меди, 14 угля, клещи, огниво, "
                     "кострище: плавка у костра, наковальню — к горну")], state=True))

tree(Tree("бронзовая наковальня", ("бронзовая наковальня", "бронзовую наковальню", "бронзовой наковальни", "anvil-tinbronze"),
          "бронзовая (или лучше) наковальня у деревни", _anvil_have(BRONZE_ANVIL_RX),
          [Way("поставить у горна", step=_anvil_put_step(BRONZE_ANVIL_RX, "бронзовую наковальню"),
               when=_anvil_put_when(BRONZE_ANVIL_RX)),
           Way("вынуть из формы", step=_casts_step, when=_cast_waits("anvil-tinbronze")),
           Way("отлить из бронзы", needs=_anvil_needs("tinbronze"), step=_anvil_cast_step("tinbronze"),
               words="форма наковальни, тигель, 162 самородка меди и 18 олова, 14 угля, клещи, огниво, кострище")], state=True))


# A barrel (recipes/grid/barrel.json: 4 sticks round 3 planks, no tool); set down — `build what=barrel`, then `barrel`.
def _barrel_step(ctx, rt, n):
    return _routine().Deed("tree-barrel", "собрать бочку из досок и палок", ["craft", "what=barrel", "n=1"], ok=r"crafted [1-9]")


tree(Tree("бочка", ("бочка", "бочку", "бочки", "бочонок", "barrel"), "бочка у деревни",
          lambda c: 1 if village_count(c, BARREL_RX) else 0,
          [Way("собрать", needs=[("доски", BARREL_PLANKS), ("палки", BARREL_STICKS)], step=_barrel_step,
               words="3 доски (пила и бревно) и 4 палки: сетка крафта, инструмент не нужен")], state=True))


# ---- the bloomery from nothing: flint calcined on a charcoal fire (`roast what==flint`, Calcining.cs), ground on the quern
# (`grind what==calcined-flint`), 8 red or blue clay round the powder → 8 fire clay (`craft`), 4 fire clay → a raw fire
# brick (`craft`), 12 of them fired in a pit kiln (`kiln`), the base and the chimney built of them (`bloom build`). ----

def _calcine_coal(k):
    return (max(1, k) + 1) // 2 + 3         # Calcining.cs CalcineFuel: what the body brings to the fire for k pieces


def _powder_needs(ctx, n):
    """Calcined flint for the powder in the bag first; short — flint and charcoal by a firepit; then the quern."""
    k = max(1, int(n or 1))
    short = k - _count(ctx, CALCINED_RX)
    if short > 0:
        return [("кремень", short), ("уголь", _calcine_coal(short)), ("кострище", 1)]
    return [("жернова рядом", 1)]


def _powder_step(ctx, rt, n):
    R = _routine()
    k = max(1, int(n or 1))
    short = k - _count(ctx, CALCINED_RX)
    if short > 0:
        return R.Deed("tree-calcine", "прокалить кремень на угольном костре ×%d" % short, ["roast", "what==flint", "n=%d" % short],
                      ok=r"calcined (?!nothing)")
    return R.Deed("tree-grind-flint", "смолоть обожжённый кремень на жерновах ×%d" % k,
                  ["grind", "what==calcined-flint", "n=%d" % k], ok=r"ground [1-9]")


tree(Tree("порошок кремня", ("порошок кремня", "кремнёвый порошок", "powder-flint"), "порошок обожжённого кремня",
          lambda c: _count(c, FLINT_POWDER_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, FLINT_POWDER_RX, n)), _station_way(FLINT_POWDER_RX),
           Way("обжечь кремень и смолоть", needs=_powder_needs, step=_powder_step,
               words="кремень, древесный уголь и кострище (дрова кремень не прокаливают), потом жернова деревни")],
          unit="шт", hidden=True))


def _fire_clay_batches(n):
    return max(1, -(-int(n or 1) // FIRE_CLAY_BATCH))


tree(Tree("огнеупорная глина", ("огнеупорная глина", "огнеупорную глину", "огнеупорной глины", "clay-fire"), "огнеупорная глина",
          lambda c: _count(c, FIRE_CLAY_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, FIRE_CLAY_RX, n)),
           Way("смешать глину с порошком кремня",
               needs=lambda c, n: [("глина", FIRE_CLAY_BATCH * _fire_clay_batches(n)), ("порошок кремня", _fire_clay_batches(n))],
               step=lambda c, rt, n: _routine().Deed("tree-fire-clay", "замешать огнеупорную глину ×%d" % (
                   FIRE_CLAY_BATCH * _fire_clay_batches(n)), ["craft", "what=clay-fire", "n=%d" % (FIRE_CLAY_BATCH * _fire_clay_batches(n))],
                   ok=r"crafted [1-9]"),
               words="8 красной или синей глины и 1 порошок обожжённого кремня — 8 огнеупорной")], unit="шт"))


def _bricks_short(ctx, n):
    """(raw bricks still to form, fire clay still to mix for them) for n fired bricks."""
    raw = max(0, max(1, int(n or 1)) - _count(ctx, FIRE_BRICK_RAW))
    return raw, max(0, BRICK_FIRE_CLAY * raw - _count(ctx, FIRE_CLAY_RX))


def _bricks_needs(ctx, n):
    """Fire clay short: its red or blue clay and the flint powder (mixed in this same way — the planner's depth is spared a
    level: the bloomery from nothing is seven trees deep); the raw bricks formed: the kiln's fuel."""
    raw, clay = _bricks_short(ctx, n)
    if clay > 0:
        b = _fire_clay_batches(clay)
        return [("глина", FIRE_CLAY_BATCH * b), ("порошок кремня", b)]
    return [] if raw > 0 else list(KILN_NEEDS)


def _bricks_step(ctx, rt, n):
    R = _routine()
    raw, clay = _bricks_short(ctx, n)
    if clay > 0:
        k = FIRE_CLAY_BATCH * _fire_clay_batches(clay)
        return R.Deed("tree-fire-clay", "замешать огнеупорную глину ×%d" % k, ["craft", "what=clay-fire", "n=%d" % k],
                      ok=r"crafted [1-9]")
    if raw > 0:
        return R.Deed("tree-rawbrick-fire", "слепить сырые огнеупорные кирпичи ×%d" % raw,
                      ["craft", "what=rawbrick-fire", "n=%d" % raw], ok=r"crafted [1-9]")
    try:
        import cellartree
        away = cellartree.away_from_cellar(ctx)
    except Exception:      # noqa: BLE001
        away = None
    if away is not None:
        return away
    d = R.Deed("tree-kiln-bricks", "обжечь огнеупорные кирпичи в ямной печи (×%d)" % _count(ctx, FIRE_BRICK_RAW),
               ["kiln", "what=rawbrick-fire", "fuel=firewood"], ok=r"burns", done=_kiln_lit)
    _wet_fail(d)
    return d


_BRICKS_BOTH = r"^(rawbrick|burnedbrick)-fire$"

tree(Tree("огнеупорный кирпич", ("огнеупорный кирпич", "огнеупорные кирпичи", "огнеупорных кирпичей", "кирпич для печи",
                                 "burnedbrick-fire"),
          "обожжённые огнеупорные кирпичи", lambda c: _count(c, FIRE_BRICK_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, FIRE_BRICK_RX, n)),
           Way("из своей печи", needs=_taking(_BRICKS_BOTH), step=_take_step(_BRICKS_BOTH),
               when=lambda c: in_kilns(c, _BRICKS_BOTH) > 0),
           Way("слепить и обжечь", needs=_bricks_needs, step=_bricks_step, when=lambda c: in_kilns(c, _BRICKS_BOTH) == 0,
               words="огнеупорная глина (8 красной или синей и порошок обожжённого кремня — 8), 4 на кирпич (сетка), "
                     "12 сырых — в одну ямную печь")], unit="шт"))


def bloomeries(ctx):
    """The village's bloomeries: [{pos, state}] — the mod's works (burning, ready, out) and the bases standing by the census
    (state «standing»)."""
    out = {}
    try:
        import works
        for w in works.of_village(ctx.data, ctx.id):
            if w.get("kind") == "bloomery":
                out[tuple(w["pos"])] = w
    except Exception:      # noqa: BLE001
        pass
    r = re.compile(BLOOMERY_RX)
    for code, p in _objects(ctx):
        if r.search(code):
            out.setdefault(tuple(p), {"kind": "bloomery", "pos": list(p), "state": "standing"})
    return list(out.values())


def _bloomery_have(ctx):
    return 1 if bloomeries(ctx) or seen(ctx, BLOOMERY_RX, 48) else 0


tree(Tree("сыродутная печь", ("сыродутная печь", "сыродутную печь", "сыродутной печи", "сыродутная", "печь для крицы",
                              "bloomery"),
          "сыродутная печь у деревни", _bloomery_have,
          [Way("сложить из огнеупорного кирпича", needs=[("огнеупорный кирпич", BLOOMERY_BRICKS)],
               step=lambda c, rt, n: _routine().Deed("tree-bloomery-build", "сложить сыродутную печь (основание и трубу)",
                                                     ["bloom", "build"], ok=r"built"),
               words="12 обожжённых огнеупорных кирпичей: основание из 8 и труба из 4 (`bloom build`, место — у кузни или печей)")],
          state=True))


# The bloom: the furnace loaded with iron nuggets and a charcoal for every 20, lit (`bloom pos= n=`), 10 game hours, taken
# out with tongs (`bloom take pos=` — the mod takes the finished furnace apart, the bricks back into the bag).

def _iron_ore_need(ctx, n):
    """Chunks for the nuggets: what there is of them up to the want (a chunk gives about 3), none — the mine's stock."""
    want = S.stock_n("железная руда", max(1, -(-int(n or 1) // 3)))
    have = S.have(ctx, "железная руда")
    return min(have, want) if have > 0 else want


def _iron_crush_step(ctx, rt, n):
    """With a hammer: the iron ore in the bag crushed into nuggets of its ore, else the store's chunks taken for it."""
    R = _routine()
    if not ctx.count(r"^hammer-"):
        return None
    short = max(1, int(n or 1)) - _count(ctx, IRON_NUGGET_RX)
    code, _k = ctx.best(IRON_ORE_RX)
    if code:
        ore = code.split("-")[2]
        return R.Deed("crush-iron-" + ore, "раздробить железную руду молотом", ["craft", "what=nugget-" + ore,
                                                                               "n=%d" % max(1, short)], night=True)
    code, have = R.stored_code(ctx, IRON_ORE_RX)
    return R.store_exact(ctx, code, min(have, max(1, -(-short // 3)))) if code and have else None


tree(Tree("железные самородки", ("железные самородки", "железных самородков", "самородки железа", "nugget-hematite",
                                 "nugget-limonite", "nugget-magnetite"),
          "железные самородки (из руды)", lambda c: _count(c, IRON_NUGGET_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, IRON_NUGGET_RX, n)),
           Way("раздробить железную руду молотом", needs=lambda c, n: [("железная руда", _iron_ore_need(c, n)), ("медный молот", 1)],
               step=_iron_crush_step)], unit="шт"))


def _bloom_take_step(ctx, rt, n):
    for w in bloomeries(ctx):
        if w.get("state") == "ready":
            p = w["pos"]
            return _routine().Deed("tree-bloom-take", "забрать крицу из сыродутной печи %d %d" % (p[0], p[2]),
                                   ["bloom", "take", "pos=%d,%d,%d" % tuple(p)], ok=r"dismantled|got ")
    return None


def _bloom_wait_step(ctx, rt, n):
    for w in bloomeries(ctx):
        if w.get("state") == "burning":
            return _wait(ctx, dict(w, kind="bloomery"), "жду плавки в сыродутной печи %d %d" % (w["pos"][0], w["pos"][2]))
    return None


def _bloom_start_step(ctx, rt, n):
    free = [w for w in bloomeries(ctx) if w.get("state") in ("standing", "out")]
    code, k = ctx.best(IRON_NUGGET_RX)
    if not free or not code:
        return None
    me = _pos(ctx)
    p = min(free, key=lambda w: _d2(w["pos"], me) if me else 0)["pos"]
    load = max(BLOOM_NUGGETS, min(120, k // BLOOM_NUGGETS * BLOOM_NUGGETS))
    return _routine().Deed("tree-bloom-start", "заложить сыродутную печь %d %d: %s ×%d" % (p[0], p[2], code, load),
                           ["bloom", "pos=%d,%d,%d" % tuple(p), "what=" + code, "n=%d" % load], ok=r"\blit\b|already burning")


def _batches(n):
    return max(1, min(6, int(n or 1)))


def _bloom_state(*states):
    return lambda c: any(w.get("state") in states for w in bloomeries(c))


tree(Tree("крица", ("крица", "крицу", "крицы", "ironbloom"), "железная крица", _bloom_seen,
          [Way("забрать из печи", needs=[("клещи", 1), ("место в сумке", 1)], step=_bloom_take_step, when=_bloom_state("ready")),
           Way("ждать плавки", step=_bloom_wait_step, when=_bloom_state("burning")),
           # (the nuggets first: no ore known is the real reason to say, before the furnace; 20 nuggets a bloom — the
           # nugget's smeltedRatio — up to 6 batches a load, a charcoal each)
           Way("плавить в сыродутной печи", needs=lambda c, n: [("железные самородки", BLOOM_NUGGETS * _batches(n)),
                                                                ("уголь", _batches(n)), ("сыродутная печь", 1), ("огниво", 1)],
               step=_bloom_start_step,
               words="сыродутная печь, 20 железных самородков на партию, уголь на каждые 20, огниво (`bloom pos= n=20`)")],
          unit="шт", hidden=True))


# ---- iron: the heads smithed from ingots at an anvil of tier 2 or better by a forge with bellows (`smith what=ingot-iron
# recipe=<head>-iron anvil= forge=`), hafted on a stick (`craft`); the iron anvil's halves smithed of 5 ingots each and welded
# with borax (`weldanvil`, AnvilWork.cs). ----

def _smith_needs(ingots):
    def needs(ctx, n):
        return [("слиток железа", ingots * max(1, int(n or 1))), ("медный молот", 1), ("клещи", 1), ("уголь", SMITH_COAL),
                ("огниво", 1), ("бронзовая наковальня", 1)]
    return needs


def _smithy_ok(ctx):
    """The way goes when the village works iron already, or has no tier-2 anvil yet (the chain leads to it first)."""
    return iron_smithy(ctx) is not None or not _anvil_have(BRONZE_ANVIL_RX)(ctx)


def _smithy_why(ctx):
    return ("у деревни нет горна с мехами рядом с бронзовой (или лучше) наковальней (в 8 м): железо куётся от ~770 °C, горн "
            "без мехов даёт ~750 — мехи к горну и наковальню к нему (help наковальня)")


def _smith_step(out, ru):
    def step(ctx, rt, n):
        s = iron_smithy(ctx)
        if s is None:
            return None
        forge, anvil = s
        return _routine().Deed("tree-smith-" + out, "выковать: %s" % ru,
                               ["smith", "what=ingot-iron", "recipe=" + out, "anvil=%d,%d,%d" % tuple(anvil),
                                "forge=%d,%d,%d" % tuple(forge)], ok=r"got .*" + re.escape(out))
    return step


# (tool, the head's genitive, the iron tool's words, its title)
IRON_TOOLS = (("pickaxe", "кирки", ("железная кирка", "железную кирку", "железной кирки", "pickaxe-iron"), "железная кирка"),
              ("axe", "топора", ("железный топор", "железного топора", "axe-felling-iron"), "железный топор"),
              ("shovel", "лопаты", ("железная лопата", "железную лопату", "железной лопаты", "shovel-iron"), "железная лопата"),
              ("hammer", "молота", ("железный молот", "железного молота", "hammer-iron"), "железный молот"))

for _tool, _gen, _w, _t in IRON_TOOLS:
    _head = "%shead-iron" % _tool
    tree(Tree("железная головка " + _gen, ("железная головка " + _gen, _head), "железная головка " + _gen,
              (lambda rx: lambda c: _count(c, rx))(r"^%shead-%s$" % (_tool, _IRON)),
              [Way("со склада", step=(lambda rx: lambda c, rt, n: _store_rx(c, rx, 1))(r"^%shead-%s$" % (_tool, _IRON))),
               Way("выковать на наковальне", needs=_smith_needs(1), step=_smith_step(_head, "железная головка " + _gen),
                   when=_smithy_ok, why=_smithy_why,
                   words="слиток железа, молот, клещи, уголь, огниво; горн с мехами и бронзовая наковальня деревни")],
              hidden=True))
    _made = "axe-felling-iron" if _tool == "axe" else _tool + "-iron"
    tree(Tree(_t, _w, _t, (lambda rx: lambda c: _count(c, rx))(IRON_TOOL_RX[_tool]),
              [Way("со склада", step=(lambda rx: lambda c, rt, n: _store_rx(c, rx, 1))(IRON_TOOL_RX[_tool])),
               Way("насадить на рукоять", needs=[("железная головка " + _gen, 1), ("палки", 1)],
                   step=(lambda m: lambda c, rt, n: _routine().Deed("tree-haft-iron-" + m, "насадить железную головку: %s" % m,
                                                                  ["craft", "what=" + m, "n=1"], ok=r"crafted"))(_made))]))


# Borax for the weld: powder-borax, the ore (ore-borax) ground on the quern (its grindingProps: 2 powder a chunk).
tree(Tree("руда буры", ("руда буры", "руду буры", "ore-borax"), "руда буры", lambda c: _count(c, BORAX_ORE_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, BORAX_ORE_RX, n),
               words="руды буры (ore-borax) нет ни в сумке, ни на складах: её ищут глазами (`где ore-borax`) — белые "
                     "кристаллы на земле и у поверхности в осадочных породах")], unit="шт", hidden=True))

tree(Tree("бура", ("бура", "буру", "буры", "бура для сварки", "powder-borax"), "бура (порошок)", lambda c: _count(c, BORAX_RX),
          [Way("со склада", step=lambda c, rt, n: _store_rx(c, BORAX_RX, n)), _station_way(BORAX_RX),
           Way("смолоть руду буры", needs=[("руда буры", 1), ("жернова рядом", 1)],
               step=lambda c, rt, n: _routine().Deed("tree-grind-borax", "смолоть руду буры на жерновах",
                                                     ["grind", "what==ore-borax", "n=1"], ok=r"ground [1-9]"))], unit="шт"))

for _part, _pname in (("base", "основание наковальни"), ("top", "верх наковальни")):     # (not `_ru`: a function here)
    _code = "anvilpart-%s-iron" % _part
    tree(Tree(_pname, (_pname, _code), _pname + " (железо)", (lambda rx: lambda c: _count(c, rx))(r"^anvilpart-%s-%s$" % (_part, _IRON)),
              [Way("со склада", step=(lambda rx: lambda c, rt, n: _store_rx(c, rx, 1))(r"^anvilpart-%s-%s$" % (_part, _IRON))),
               Way("выковать на наковальне", needs=_smith_needs(ANVIL_PART_INGOTS), step=_smith_step(_code, _pname),
                   when=_smithy_ok, why=_smithy_why,
                   words="5 слитков железа, молот, клещи, уголь, огниво; горн с мехами и бронзовая наковальня деревни")],
              hidden=True))


def _weld_step(ctx, rt, n):
    s = iron_smithy(ctx)
    if s is None:
        return None
    # No `forge=`: with it named and no `forge2=` the mod looks for ANOTHER forge for the top and fails in a smithy of one
    # (AnvilWork.cs: forgeTop = the first forge that is not forgeBase → «no forge within 24 m»); unnamed, it takes the
    # nearest forge for both halves (22.11, the review of B4). The body stands in the smithy by `iron_smithy`'s needs.
    return _routine().Deed("tree-weldanvil", "сварить железную наковальню (основание, бура, верх)",
                           ["weldanvil", "metal=iron"], ok=r"welded anvil-")


tree(Tree("железная наковальня", ("железная наковальня", "железную наковальню", "железной наковальни", "сварить наковальню",
                                  "anvil-iron"),
          "железная (или лучше) наковальня у деревни", lambda c: 1 if village_count(c, IRON_ANVIL_RX) else 0,
          [Way("сварить из двух половин", needs=[("основание наковальни", 1), ("верх наковальни", 1), ("бура", 1),
                                                 ("медный молот", 1), ("клещи", 1), ("уголь", 2 * SMITH_COAL), ("огниво", 1)],
               step=_weld_step, when=_smithy_ok, why=_smithy_why,
               words="основание и верх (по 5 слитков), бура, молот, клещи, уголь; горн с мехами (`weldanvil`)")], state=True))


# A thing's code → its tree, for `дело`'s raw leaves (skilltree.leaf, Пакет Ж).
S.CODE_TREE = S.CODE_TREE + ((r"^clay-(red|blue)$", "глина"), (r"^charcoal$", "уголь"), (r"^nugget-nativecopper$", "самородки"),
                             (r"^soil-", "земля"), (r"^tongs", "клещи"), (r"^shovel-", "лопата"),
                             (r"^claypot-[a-z]+-fired$", "котелок"), (r"^bowl-[a-z]+-fired$", "миска"),
                             (r"^crucible-[a-z]+-fired$", "тигель"), (TIN_NUGGET, "оловянные самородки"),
                             # the ores (01.11 Железный Брод №35: «касситерит» had no code, and the room in the bag gave the
                             # chunks just taken for the bronze to a neighbour, three times round)
                             (r"^(crystalized)?ore-[a-z]+-cassiterite-", "касситерит"),
                             (r"^(crystalized)?ore-[a-z]+-(nativecopper|malachite)-", "медная руда")) + tuple(
    (r"^toolmold-[a-z]+-fired-%s$" % t, "форма " + g) for t, g, _w, _t in TOOLS)
# The copper nuggets' crushing takes the ore in the bag (its way names no need): kept while the nuggets are short.
S.RAW_OF.update({"самородки": "медная руда", "оловянные самородки": "касситерит"})

# The canopy over the village's hearth (naves.py, 03.11: the rain puts the fire out): its tree, over «земля».
import naves  # noqa: E402
naves.register()

S.add_ask_ways()       # «у соседа» into these trees too, whichever module was imported first

# Imported before skilltree (bagjunk, dispatcher…), this module had skilltree load first, and skilltree's own import of
# the cellar came while this one was half-made (01.11): the cellar's trees, over this module's clay and kiln, now.
def _retry_cellar():
    if getattr(S, "CELLAR_ERROR", None):      # (skilltree loading still: it imports the cellar itself, after this)
        try:
            import cellartree  # noqa: F401
            S.CELLAR_ERROR = None
        except Exception as _ex:      # noqa: BLE001
            S.CELLAR_ERROR = "%s: %s" % (type(_ex).__name__, _ex)


_retry_cellar()
