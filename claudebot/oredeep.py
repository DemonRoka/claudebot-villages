"""Олово и железо из толщи по показанию щупа (27.10 «Железный Брод», шаг к железу; староста: «поиск жилы щупом у лучшей
точки с доски… шахта, добыча; деревья `хочу касситерит N` / `хочу железная руда N`… всё — для жителя с душой»).

Руду в толще видно только щупом: показание (density) говорит, сколько её в округе чанка, но не где блоки. Дальше — как у
шахтёра Нарама (minespiral.py, мод Minestair.cs): у точки показания винтовая лестница вниз, в её стене щуп в режиме узла
каждые 6 уровней по слою, где эта руда лежит (minespiral.BANDS); узел нашёл руду — штреки по росту показаний; руда в
стене — `vein` выбирает её всю; сумка полна, голод, вечер — наверх по лестнице, добытое на склад деревни, обратно вниз.
Здесь — то же самое для жителя с душой из его деревца (`хочу касситерит N да`): шаги по одному, нужды перебивают (lifetree),
логистика поверхности — своя, деревенская (склад деревни, факелы).

Где копать (best): лучшее показание нужной руды у деревни — журналы проб её жителей (mine-ledger.json: «разведка руды»,
разведчик), станции и пробы, которые жители брали сами (их events.jsonl, ore-readings.json), и доска деревни (prospector
.reading_found). Порог показания — по усилиям разведки (min_grade): the player 27.10 — «нужно пытаться искать пробу
хорошую, но если поиски затягиваются, и искать дальше всё сложнее, и сложнее, дольше и дольше — тогда можно выбирать места
с более мелким содержанием нужных веществ». Шахта у места, где не вышло (дно без руды, вода, обвал), — место отложено
(USED_*), берётся следующее.
"""
import json
import jsonio
import math
import os
import re
import time

import minework as mw
import thresholds

# ---- what is looked for ----
GROUPS = {
    "tin": {"ores": ("cassiterite",), "word": "олово", "tree": "касситерит", "tier": 2,
            "rx": r"^ore-[a-z]+-cassiterite-", "pick": "медная или лучше"},
    "iron": {"ores": ("limonite", "hematite", "magnetite"), "word": "железо", "tree": "железная руда", "tier": 3,
             "rx": r"^ore-[a-z]+-(limonite|hematite|magnetite)-", "pick": "бронзовая или железная"},
}
PICK_TIER = {"copper": 2, "gold": 2, "silver": 2, "tinbronze": 3, "bismuthbronze": 3, "blackbronze": 3, "iron": 4,
             "meteoriciron": 4, "steel": 5}         # (veinjob.PICK_TIER; the ores' tiers: ore-graded.json, iron 3, tin 2)
FAR = 640                   # a reading farther than this from the village's centre is not walked to for a mine

# ---- the threshold of a reading by the scouting's effort (27.10, see above) ----
# The game's grades (minesurvey.GRADES): 0 Очень низкая, 1 Низкая, 2 Хорошая, 3 Высокая… — there is no «Средняя»: the step
# down from «Хорошая» is «Низкая», then «Очень низкая». A step down when ANY of the efforts is over its mark: chunks
# measured round the village, the farthest reading from its centre (longer trips), hours since the first reading.
GOOD = 2
LOW_AFTER = {"chunks": 40, "metres": 160, "hours": 6}           # ≈ the 7×7 chunks round the village, ring 5, a working day
VERYLOW_AFTER = {"chunks": 120, "metres": 320, "hours": 24}     # ≈ 11×11 chunks, ring 10, a day and night of searching

USED_FAIL = 86400           # a place whose mine stood (water, a cave-in, no place for the stair): not again for a day
USED_DONE = 30 * 86400      # one dug to its bottom without the ore: not again for a month
READINGS = "ore-readings.json"      # claudebots/: the readings residents took themselves (their events), what was used
DEPOSIT_AT = 12             # places taken in the bag with which a trip up ends in the stores
# Chunks a mine is dug for at least, whatever the goal asked (the player 07.11 через старосту «Брода»: «руду добывать
# нормальным количеством, с запасом, а не ровно под одну отливку»): tin — a bronze cast takes 2 nuggets, a poor chunk gives
# 1 (crushwork.per_chunk): 8 for about four casts; iron — a bloom takes several chunks: 24.
STOCK = {"tin": 8, "iron": 24}
STAIR_FREE = 3              # Minestair.cs keeps three free places for what a step gives: with fewer it stops at once, «bag»
STUCK_FOR = 600             # the bag with no room for the stair and nothing of it to put anywhere: the way shut so long
HUNGRY = thresholds.SAT_LEAVE_WORK  # 0.3: satiety share under which the body comes up the stair
MOUTH_NEAR = 2.5            # by the mouth (its walk stops within 1.5 of it, near=1.5): the stair's first step from here
WALK_TRIES = 4             # failed ways to the mine (its mouth, its steps) in a row before it is given up
WALKED = re.compile(r"no path|stuck on the way|the way I found failed|walls or a drop|could not reach|not walking off")
MINED = re.compile(r"^(ore-|crystalizedore-|nugget-|stone-|clearquartz|quartz|halite|saltpeter|sulfur|graphite|olivine|"
                   r"borax|flint$)")


def _ms():
    import minesurvey
    return minesurvey


def _spiral():
    import minespiral
    return minespiral


def _read(p, default):
    return jsonio.read(p, default)


def _book_path(data):
    return os.path.join(data, "claudebots", READINGS)


def book(data):
    b = _read(_book_path(data), {})
    b = b if isinstance(b, dict) else {}
    b.setdefault("readings", [])
    b.setdefault("seen", {})
    b.setdefault("used", {})
    return b


def save_book(data, b):
    mw.write(_book_path(data), b)


# ---- the readings of the village ----

def _members(ctx):
    return [int(k) for k in (getattr(ctx, "members", None) or {}) if str(k).isdigit()] or [ctx.id]


def harvest(data, bots):
    """The pick's full readings the residents took by their own orders (`probepit`, `minesample` → «prospect {…}»: the
    elder's station of 27.10 at 512047 107 513809 — magnetite «Низкая» 0,82‰ — is only in Мирослав's events), read from
    where the last look stopped, into ore-readings.json."""
    b = book(data)
    known = {(tuple(r.get("origin") or []), r.get("text")) for r in b["readings"]}
    changed = False
    for bot in bots:
        p = os.path.join(data, "claudebots", str(bot), "events.jsonl")
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        pos = int(b["seen"].get(str(bot)) or 0)
        if pos > size:
            pos = 0                          # the file began anew
        if pos == size:
            continue
        with open(p, "rb") as f:
            f.seek(pos)
            raw = f.read()
        cut = raw.rfind(b"\n") + 1           # whole lines only: a half-written last one waits for the next look
        b["seen"][str(bot)] = pos + cut
        changed = True
        for line in raw[:cut].decode("utf-8", "replace").splitlines():
            if '"probepit' not in line and '"prospect {' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            msg = str(e.get("msg") or "")
            if e.get("state") not in ("done", "ok", "failed"):
                continue
            found = []
            for head in ("probepit {", "prospect {"):
                i = msg.find(head)
                if i < 0:
                    continue
                try:
                    res, _ = json.JSONDecoder().raw_decode(msg, i + len(head) - 1)
                except ValueError:
                    continue
                found += res.get("samples") or [] if head.startswith("probepit") else [res]
            for r in found:
                if r.get("mode") != "density" or r.get("samplesNeeded") != 0 or not r.get("origin") or not r.get("text"):
                    continue
                k = (tuple(r["origin"]), r["text"])
                if k in known:
                    continue
                known.add(k)
                b["readings"].append(dict(r, at=e.get("t") or time.time(), by=bot))
    if changed:
        b["readings"] = b["readings"][-400:]
        save_book(data, b)
    return b


def village_readings(ctx):
    """[(reading, by)] — every full density reading of the village's people: their mine ledgers and their own orders."""
    out, seen = [], set()
    bots = _members(ctx)
    for bot in bots:
        for r in (mw.read(mw.folder(ctx.data, bot) / "mine-ledger.json", {}) or {}).get("readings", []):
            k = (tuple(r.get("origin") or []), r.get("text"))
            if k not in seen and r.get("origin"):
                seen.add(k)
                out.append((r, bot))
    try:
        b = harvest(ctx.data, bots)
    except OSError:
        b = book(ctx.data)
    for r in b["readings"]:
        k = (tuple(r.get("origin") or []), r.get("text"))
        if k not in seen and int(r.get("by") or 0) in bots:
            seen.add(k)
            out.append((r, int(r.get("by") or 0)))
    return out


def effort(ctx, readings=None):
    """How long the search has gone on: chunks measured round the village, the farthest of them (m), hours since the
    first reading."""
    ms = _ms()
    readings = village_readings(ctx) if readings is None else readings
    full = [r for r, _ in readings if ms.density(r)]
    c = ctx.center() or [0, 0]
    chunks = {tuple(ms.chunk(r["origin"])) for r in full}
    metres = max([math.dist([r["origin"][0], r["origin"][-1]], [c[0], c[-1]]) for r in full] + [0])
    first = min([float(r.get("at") or time.time()) for r in full] + [time.time()])
    return {"chunks": len(chunks), "metres": int(metres), "hours": round((time.time() - first) / 3600, 1)}


def min_grade(ctx, eff=None):
    """The lowest grade taken now (GOOD at first; LOW_AFTER, VERYLOW_AFTER — any of the efforts over its mark)."""
    eff = effort(ctx) if eff is None else eff
    if any(eff[k] >= v for k, v in VERYLOW_AFTER.items()):
        return 0
    if any(eff[k] >= v for k, v in LOW_AFTER.items()):
        return 1
    return GOOD


def _key(group, origin):
    ms = _ms()
    return "%s:%d,%d" % ((group,) + tuple(ms.chunk(origin)))


def used(data, group, origin):
    u = book(data)["used"].get(_key(group, origin)) or {}
    return float(u.get("until") or 0) > time.time()


def set_used(data, group, origin, secs, why):
    b = book(data)
    # (secs 0: the why kept, the place not set aside — a rounded «now» would set it aside for half a second)
    b["used"][_key(group, origin)] = {"until": round(time.time() + secs) if secs > 0 else 0, "why": str(why)[:400],
                                      "at": round(time.time())}
    save_book(data, b)


def best(ctx, group, floor=None):
    """The best reading of the group's ores round the village now: {ore, grade, label, ppt, origin, by, low, eff} or
    None. Its grade at least min_grade (floor: given); a place whose mine did not go — the next."""
    ms = _ms()
    g = GROUPS[group]
    readings = village_readings(ctx)
    eff = effort(ctx, readings)
    floor = min_grade(ctx, eff) if floor is None else floor
    c = ctx.center() or (ctx.pos() or [0, 0, 0])
    rows = []
    for r, by in readings:
        if math.dist([r["origin"][0], r["origin"][-1]], [c[0], c[-1]]) > FAR or used(ctx.data, group, r["origin"]):
            continue
        for row in ms.density(r):
            if row["ore"] in g["ores"] and row["grade"] >= floor and row["ppt"] > 0:
                rows.append(dict(row, origin=list(r["origin"]), by=by))
    # The board's (prospector.reading_found): the same readings, kept there when the ledger was cut short.
    try:
        import village
        b = village.load(ctx.data)
        pl = village.village_of(b, village.place_of(b, ctx.id)) or b
        for ore in g["ores"]:
            for f in (pl.get("finds") or {}).get("ore " + ore) or []:
                if int(f.get("grade") or 0) >= floor and not used(ctx.data, group, f["pos"]):
                    rows.append({"ore": ore, "grade": int(f["grade"]), "label": f.get("label") or ms.GRADES[int(f["grade"])],
                                 "ppt": float(f.get("ppt") or 0), "origin": list(f["pos"]), "by": f.get("bot")})
    except Exception:      # noqa: BLE001 — the board half-written: the ledgers are enough
        pass
    if not rows:
        return None
    top = max(rows, key=lambda r: (r["grade"], r["ppt"]))
    return dict(top, low=top["grade"] < GOOD, eff=eff, floor=floor)


def words(row):
    """«олово (касситерит) — низкая, 0.82‰ у x z» and, below «Хорошая», why it is taken all the same."""
    names = {v: k for k, v in mw.read(os.path.join(os.path.dirname(__file__), "mineral_names.json"), {}).items()}
    g = next((g for g in GROUPS.values() if row["ore"] in g["ores"]), {"word": row["ore"]})
    out = "%s (%s) — %s, %g‰ у %d %d" % (g["word"], names.get(row["ore"], row["ore"]).lower(), str(row["label"]).lower(),
                                         row["ppt"], row["origin"][0], row["origin"][-1])
    if row.get("low"):
        e = row.get("eff") or {}
        out += ("; «Хорошей» не нашли за %d чанков разведки, до %d м от деревни — копаем бедную: руды может быть мало, "
                "лестница может пройти мимо" % (e.get("chunks", 0), e.get("metres", 0)))
    return out


# ---- the mine ----

def pick_tier(ctx):
    best_ = 0
    for code, _n in ctx.bag():
        m = re.match(r"^pickaxe-([a-z]+)", code or "")
        if m:
            best_ = max(best_, PICK_TIER.get(m.group(1), 0))
    return best_


def pick_rx(tier):
    return r"^pickaxe-(%s)$" % "|".join(k for k, v in PICK_TIER.items() if v >= tier)


def stored(ctx, rx):
    try:
        import crafttrees
        return crafttrees.stored_count(ctx, rx)
    except Exception:      # noqa: BLE001
        return 0


def active(ctx, group=None):
    """The resident's deep mine (a spiral of miner.json with "deep"), or None."""
    m = _spiral().active(ctx)
    if not m or not m.get("deep") or (group and m["deep"] != group):
        return None
    return m


def underground(ctx):
    m = active(ctx)
    return bool(m) and _spiral().underground(ctx, m)


def have(ctx, group):
    """Chunks of the group's ore in the place's stores, and in the bag once up on the land (one deep in the shaft is not
    yet the village's: the goal does not end down there)."""
    rx = GROUPS[group]["rx"]
    n = stored(ctx, rx)
    if not underground(ctx):
        n += ctx.count(rx)
    return n


PICK_RU = {2: "медная", 3: "бронзовая", 4: "железная", 5: "стальная"}
COAL = re.compile(r"^ore-(lignite|bituminouscoal|anthracite)-")


def hard_words(ctx, m, said, near=None):
    """Why the stair stands at a block too hard for the pick, in words (30.10 Железный Брод №20: «ore-bituminouscoal-
    claystone at 512053 96 513905 needs a pickaxe of tier 3 (mine is tier 2)» — Тихомир's stair at y 96, no tin in the
    claystone): the block, the pick it takes, the rock at the bottom and the rocks the ore lies in; then the new stair in
    the same chunk away from it (near), else the place set aside."""
    sp = _spiral()
    hit = re.match(r"([\w-]+) at (-?\d+) (-?\d+) (-?\d+) needs a pickaxe of tier (\d)", said)
    if not hit:
        return "лестница упёрлась в камень крепче кирки: %s" % said
    code, y, tier = hit.group(1), int(hit.group(3)), int(hit.group(5))
    import scene
    try:
        name = (scene._from_lang(code, None) or code).lower()
    except Exception:      # noqa: BLE001
        name = code
    host = sp.hosts(m.get("ore"))
    rock = code[5:] if code.startswith("rock-") else None
    out = "лестница упёрлась в %s на y %d — кирке ступени %d не по силам, нужна %s или крепче" % (
        name, y, pick_tier(ctx), PICK_RU.get(tier, "ступени %d" % tier))
    if COAL.match(code):
        out += " (уголь лежит пластом — рядом на той же глубине он же)"
    if rock and host and rock in host:
        out += "; это и есть порода, где лежит %s, — этой киркой её здесь не взять" % sp.ores_ru(m.get("ore"))
    elif host:
        st = sp.state(ctx, m)
        if st.get("rock") and st["rock"] not in host:
            out += "; на дне %s, а %s лежит только в: %s — до такой породы отсюда не пройти" % (
                sp.rocks_ru([st["rock"]]), sp.ores_ru(m.get("ore")), sp.rocks_ru(host))
    if near:
        far = int(math.dist([near[0], near[-1]], [int(hit.group(2)), int(hit.group(4))]))
        return out + ("; лестница вокруг столба блок не обходит — новая лестница в том же чанке показания, у %d %d, в %d м "
                      "от него" % (near[0], near[-1], far))
    return out + "; лестница вокруг столба блок не обходит — место отложено, шахта будет у следующего показания"


def tight(ctx):
    """Up on the land with fewer free places than the stair keeps (STAIR_FREE): a dig now stops at its first step."""
    try:
        return not underground(ctx) and 16 - int(ctx.used()) < STAIR_FREE
    except Exception:      # noqa: BLE001
        return False


def stuck(ctx):
    """The words of a bag the stair has no room in and nothing of it can go anywhere (plan found no room, STUCK_FOR ago at
    most, the bag no emptier since), else None."""
    rt = getattr(ctx, "rt", None)
    f = rt.flag("deep-bag-stuck") if rt is not None else None
    if not f or time.time() - float(f.get("at") or 0) > STUCK_FOR or not tight(ctx):
        return None
    return f.get("words") or "сумка полна"


_ROOMING = []               # room_deed under way: its looks into the goal's tree (bagjunk.needs → ready) do not come back


def room_deed(ctx, rt):
    """Room for the stair by the village's ways (30.10 Железный Брод №13): the junk out — bagjunk: flowers, soil, stones
    over what the work needs, to a store, no room there — at the feet; then the tree «место в сумке»: food into a vessel,
    logs to the stack, firewood to the pile, a new store, a spare stack to a neighbour. None — nothing can go."""
    if _ROOMING:
        return None
    _ROOMING.append(1)
    try:
        import bagjunk
        d = bagjunk.shed_deed(ctx, rt)
        if d is not None:
            return d
        import skilltree
        return skilltree.step(ctx, rt, skilltree.ROOM)
    except Exception:      # noqa: BLE001 — no room made: the words say so
        return None
    finally:
        _ROOMING.pop()


def stuck_words(ctx, rt):
    try:
        import skilltree
        why = skilltree.why_not(ctx, rt, skilltree.ROOM, 1)
    except Exception:      # noqa: BLE001
        why = ""
    return ("сумка полна (%d из 16), а винтовой лестнице нужно %d свободных места под то, что даёт ступень; места не "
            "сделать%s" % (ctx.used(), STAIR_FREE, ": " + why if why else ""))


def can(ctx, group, pick=True):
    """A pickaxe strong enough for the ore (in the bag or the stores), and a mine going or a place for one; not with a bag
    the stair has no room in and nothing of it to put anywhere (stuck). pick=False: the pickaxe not asked (the tree makes
    it first: crafttrees._pick_need, «Брод» №63)."""
    g = GROUPS[group]
    if pick and pick_tier(ctx) < g["tier"] and not stored(ctx, pick_rx(g["tier"])):
        return False
    if stuck(ctx):
        return False
    return bool(active(ctx, group)) or bool(resumable(ctx, group)) or best(ctx, group) is not None


def why_not(ctx, group):
    """Why the way does not go now, in words (skilltree Way.why): the pickaxe, the bag, else no reading over the floor."""
    g = GROUPS[group]
    if pick_tier(ctx) < g["tier"] and not stored(ctx, pick_rx(g["tier"])):
        return "нужна кирка %s — ни в сумке, ни на складе такой нет%s" % (
            g["pick"], " (медной железную руду не взять)" if g["tier"] > 2 else "")
    said = stuck(ctx)
    if said:
        return said
    return status(ctx, group)


def _own(d):
    """A step of the mine: its failure is the mine's hooks' (another approach, the next gallery, the mine stands), not a
    fault that ends the soul's goal or sets the tree's way aside (occupation.settled, skilltree._wrap)."""
    if d is not None:
        d.own_fail = True
        d.quiet = True
    return d


def site_deed(ctx, group, row):
    from routine import Deed
    sp = _spiral()

    def done(rt, c, msg):
        res = sp.parse(msg, "spiral ")
        if not res or res.get("act") != "site" or not res.get("at"):
            set_used(c.data, group, row["origin"], USED_FAIL, "место под лестницу: %s" % str(msg)[:120])
            return
        at = [int(v) for v in res["at"]]
        lo, hi = sp.band(list(GROUPS[group]["ores"]), at[1])
        m = {"id": "deep-%s-%d" % (group, int(time.time())), "kind": "spiral", "deep": group, "at": at,
             "s0": int(res.get("s0", 0)), "dir": int(res.get("dir", 1)), "bottom": lo, "probeFrom": hi,
             "ore": list(GROUPS[group]["ores"]), "rock": res.get("rock"), "created": time.time(),
             "evidence": "показание щупа: " + words(row), "density": {k: row[k] for k in ("ore", "grade", "label", "ppt", "origin")}}
        p = mw.profile(c.data, c.id)
        p.setdefault("mines", []).append(m)
        p["active"] = m["id"]
        mw.save_profile(c.data, c.id, p)
        for k in ("mine-blocked", "mine-return", "mine-need-tool", "mine-need-filler", "mine-need-torches"):
            rt.set_flag(k, None)
        rt.note("шахта %s у %d %d: %s" % (m["id"], at[0], at[2], words(row)))

    def fail(rt, c, msg):
        set_used(c.data, group, row["origin"], USED_FAIL, "места под лестницу нет: %s" % str(msg)[:120])
    o = site_near(ctx.data, group, row["origin"])
    if o is None:
        return None
    away = " (в %d м от места, где лестница упёрлась в блок крепче кирки)" % min(
        math.dist([o[0], o[-1]], [h[0], h[2]]) for h in hard_spots(ctx.data, group, row["origin"])) \
        if hard_spots(ctx.data, group, row["origin"]) else ""
    old = last_closed(ctx, group)
    old = "; новая: " + old if old and not away else ""          # (№25: why not the old one, in words)
    return _own(Deed("deep-spiral-site", "выбрать место винтовой шахты у показания: %s%s%s" % (words(row), away, old),
                     ["spiral", "act=site", "near=%d,%d,%d" % tuple(int(v) for v in o), "r=%d" % (10 if not away else 8)],
                     ok=r"^spiral ", done=done, fail=fail))


# ---- a block too hard for the pick on the stair's way (30.10 Железный Брод №20) ----
# The stair goes round its pillar: it cannot step aside of a block (each next step's cells are fixed by the ring, and a turn
# the other way cuts the steps above). A coal seam lies as a disc of radius 10±5 (worldgen/deposits/coal.json): a stair 2–4
# blocks off it meets it again. So, as a player who gives up the hole and digs again farther off: a new stair in the same
# chunk (the reading is the chunk's), at least HARD_AWAY from every block it met — HARD_TRIES of them, then the place is set
# aside with the why.
HARD_AWAY = 16              # (the site's own look goes 8 m round the point: 8 m from the block at the least)
HARD_TRIES = 2


def hard_spots(data, group, origin):
    return (book(data).get("hard") or {}).get(_key(group, origin)) or []


def add_hard(data, group, origin, spot):
    b = book(data)
    b.setdefault("hard", {}).setdefault(_key(group, origin), []).append(spot)
    save_book(data, b)


def site_near(data, group, origin):
    """Where to look for the stair's place for the reading at origin: the origin itself; with blocks met before, the point
    of its chunk farthest from them, HARD_AWAY at least (None: none such)."""
    hard = hard_spots(data, group, origin)
    if not hard:
        return list(origin)
    ms = _ms()
    cx, cz = ms.chunk(origin)
    size = ms.CHUNK_SIZE
    best_p, best_d = None, 0
    for i in range(1, 8, 2):
        for j in range(1, 8, 2):
            p = [cx * size + i * size // 8, origin[1], cz * size + j * size // 8]
            d = min(math.dist([p[0], p[2]], [h[0], h[2]]) for h in hard)
            if d >= HARD_AWAY and d > best_d:
                best_p, best_d = p, d
    return best_p


# ---- an old stair already in the ore's rock first (31.10 Железный Брод №25) ----
# Тихомир's stair at 512116 513905 went 43 steps down, through the claystone into granite at y 74 (cassiterite's rock), its
# probes empty at 94, 88, 82, 76; a cave beside its bottom step stopped the walk onto it three times — the mine «stood» and
# was closed as any stop, its chunk set aside for a day, and the goal opened a new stair in claystone in another chunk, 1
# step. A player goes back to the hole he dug: a stair that reached the ore's rock and stood for the way (a walk), not for the
# rock or the ore, is taken up again — deeper, its probes in the rock — before any new one; a new one only when the old is
# closed by words: its bottom reached without the ore, water, a block the pick does not take, the rock not reached, or the
# way down given up after RESUME_TRIES returns with no step won.
RESUME_TRIES = 1           # returns to a stair with no step won since before it is given up
CHOSEN_SAID = 1200         # the choice's words lead the stair's deeds so long after it


def in_host(m, st):
    host = _spiral().hosts(m.get("ore"))
    return bool(host) and st.get("rock") in host


# The body's own retreat (Mineshaft.cs MineBodyRisk: hungry, wounded, swimming, a creature, a storm — «mine: …; retreat»)
# is no end of a stair: up, eat, back (31.10 №25: Велимир's stair at 512054 513871 «could not dig 512055 109 513870: mine:
# hungry; retreat» — DigCells calls it «hazard», and the mine was closed; minespiral.stopped now sends the body up for it).
RETREAT = re.compile(r"mine: [^;]*; retreat")


def retreat_stop(st):
    last = st.get("last") or {}
    return bool(RETREAT.search(str(last.get("stop") or "") + " " + str(st.get("end") or "")))


def left_why(ctx, m, st):
    """Why a closed stair stood, when it was not for the rock or the ore — the body's retreat (any rock), or the way in the
    ore's rock — so it is gone on with; else None."""
    if m.get("gaveUp") or m.get("status") == "done" or st.get("phase") == "done":
        return None
    if retreat_stop(st):
        return st.get("end") or (st.get("last") or {}).get("stop")
    if not in_host(m, st):
        return None
    why = (m.get("pause") or {}).get("why")
    if not why and st.get("phase") == "blocked" and (st.get("last") or {}).get("why") == "walk":
        why = st.get("end") or (st.get("last") or {}).get("stop")
    return why or None


def spent(m, st):
    """Returned to RESUME_TRIES times already with no step won since."""
    return int(m.get("resumes") or 0) >= RESUME_TRIES and int(st.get("steps", -1)) <= int(m.get("resumeSteps", -1))


def ledger_of(ctx, bot, m):
    """The stair's ledger in its resident's mine-ledger.json."""
    if int(bot) == int(ctx.id):
        return _spiral().state(ctx, m)
    st = (mw.read(mw.folder(ctx.data, bot) / "mine-ledger.json", {}) or {}).get("mines", {}).get(m["id"])
    return st if isinstance(st, dict) and st.get("kind") == "spiral" else _spiral().fresh()


def resumable(ctx, group):
    """(mine, its ledger, why it stood, whose) — the stair of the group to go on with, or None. The village's, not the
    resident's (31.10 №25: Велимир, a new miner, opened a third stair by Тихомир's in granite at y 73, 43 steps): every
    resident's of the village, one in its own resident's work (active) or taken over already (takenBy) not; in the ore's
    rock first, then the deepest. The mod finds the stair by the world (Minestair.cs SpiralDone): anyone goes on with it."""
    rows = []
    for bot in dict.fromkeys([ctx.id] + _members(ctx)):
        p = mw.profile(ctx.data, bot)
        for m in p.get("mines") or []:
            if m.get("deep") != group or m.get("kind") != "spiral" or m["id"] == p.get("active") or not m.get("ended") \
                    or m.get("takenBy") or m.get("left"):
                continue
            st = ledger_of(ctx, bot, m)
            why = left_why(ctx, m, st)
            if why and not spent(m, st):
                rows.append((m, st, why, int(bot)))
    return max(rows, key=lambda r: (in_host(r[0], r[1]), int(r[1].get("steps", -1)), r[3] == ctx.id)) if rows else None


def adopt(ctx, m, st, owner):
    """A neighbour's stair into this resident's mines: the same stair (id, axis, steps), its ledger copied; the neighbour's
    marked taken over, so no two go on with it."""
    import copy
    own = {k: v for k, v in m.items() if k not in ("status", "ended", "pause", "takenBy", "takenAt", "resumes", "resumeSteps",
                                                   "chosen", "left", "gaveUp")}
    own["from"] = int(owner)
    p = mw.profile(ctx.data, ctx.id)
    p["mines"] = [x for x in p.get("mines") or [] if x["id"] != m["id"]] + [own]
    mw.save_profile(ctx.data, ctx.id, p)
    op = mw.profile(ctx.data, owner)
    for x in op.get("mines") or []:
        if x["id"] == m["id"]:
            x["takenBy"], x["takenAt"] = ctx.id, time.time()
    mw.save_profile(ctx.data, owner, op)
    got = copy.deepcopy(st)
    got.pop("descent", None)
    _spiral().update(ctx, own, lambda s: (s.clear(), s.update(got)))
    try:
        _spiral().record_route(ctx, own, int(st.get("steps", -1)))
    except Exception:      # noqa: BLE001 — the route is a convenience
        pass
    return own, _spiral().state(ctx, own)


def why_ru(why):
    """The mod's stop of a stair, in words."""
    s = str(why or "")
    hit = re.search(r"the stair at step (\d+) \((-?\d+) (-?\d+) (-?\d+)\) is not walkable", s)
    if hit:
        return "на ступень %s (y %s) не встать — край обрыва рядом" % (hit.group(1), hit.group(3))
    hit = RETREAT.search(s)
    if hit:
        body = {"hungry": "проголодался — наверх поесть", "wounded": "ранен — наверх", "swimming": "в воде — наверх",
                "temporal": "буря — наверх", "dangerous": "зверь рядом — наверх"}
        word = next((v for k, v in body.items() if k in hit.group(0)), "тело ушло наверх")
        return "%s (это не конец шахты)" % word
    return s[:160]


def probe_words(m, st):
    """«щуп в стене на y 94, 88, 82, 76 касситерита не чуял (на 6 блоков)», or what it did find."""
    probes = st.get("probes") or []
    if not probes:
        return "щупом в породе руды ещё не мерил"
    targets = set(m.get("ore") or [])
    found = [p for p in probes if any(r.get("ore") in targets for r in p.get("readings") or [])]
    ys = ", ".join(str(p.get("y")) for p in probes[-6:])
    if found:
        return "щуп чуял %s на y %s" % (_spiral().ores_ru(m.get("ore")), ", ".join(str(p.get("y")) for p in found[-4:]))
    return "щуп на y %s ничего не показал (искал: %s; %s блоков вокруг)" % (ys, _spiral().ores_ru(m.get("ore")),
                                                                          probes[-1].get("radius") or 6)


def stair_words(ctx, m, st, owner=None):
    """«шахта Тихомира у 512116 513905 — дно уже в породе руды (гранит) на y 73, ступеней: 43; щуп …»."""
    sp = _spiral()
    whose = ""
    if owner is not None and int(owner) != int(ctx.id):
        try:
            whose = " (её копал%s)" % (" " + str(ctx.name(owner)) if ctx.name(owner) else "и соседи")
        except Exception:      # noqa: BLE001
            whose = " (её копали соседи)"
    if in_host(m, st):
        bottom = "дно уже в породе руды (%s) на y %s" % (sp.rocks_ru([st.get("rock")]), st.get("feet"))
        on = "дальше вглубь, %s лежит в такой породе" % sp.ores_ru(m.get("ore"))
    else:
        bottom = "дно на y %s%s" % (st.get("feet"), " (%s)" % sp.rocks_ru([st["rock"]]) if st.get("rock") else "")
        on = "дальше вглубь, до породы руды (%s)" % sp.rocks_ru(sp.hosts(m.get("ore"))) if sp.hosts(m.get("ore")) else "дальше вглубь"
    return "шахту у %d %d%s — %s, ступеней: %d; %s — %s" % (m["at"][0], m["at"][2], whose, bottom,
                                                          max(0, int(st.get("steps", -1))), probe_words(m, st), on)


def resume(ctx, rt, m, st, why, instead=None, owner=None):
    """The closed stair taken up again where it was left (a neighbour's: adopted first): active, its ledger to going down,
    the hollow that stopped the walk to be floored first (minespiral.hollow_of); the choice in words (rt.note, the next
    deed's label, status)."""
    sp = _spiral()
    said = stair_words(ctx, m, st, owner)
    if owner is not None and int(owner) != int(ctx.id):
        m, st = adopt(ctx, m, st, owner)
    steps = int(st.get("steps", -1))
    hole = st.get("hollow") or sp.hollow_of(m, st, (st.get("last") or {}).get("stop") or st.get("end"))
    words = "продолжаю %s; встала она не из-за породы и не из-за руды: %s" % (said, why_ru(why))
    if hole:
        words += "; сперва заложу дыру в пещеру у дна (%d %d %d)" % tuple(hole)
    if instead:
        words += "; новую у %d %d (%d ступ., %s) оставляю" % (instead[0]["at"][0], instead[0]["at"][2],
                                                            max(0, int(instead[1].get("steps", -1))),
                                                            sp.rocks_ru([instead[1]["rock"]]) if instead[1].get("rock") else "порода ещё не видна")
    p = mw.profile(ctx.data, ctx.id)
    for x in p.get("mines") or []:
        if x["id"] == m["id"]:
            x["resumes"] = int(x.get("resumes") or 0) + 1 if steps <= int(x.get("resumeSteps", -1)) else 1
            x["resumeSteps"] = steps
            x["chosen"] = {"words": words, "at": time.time(), "said": False}
            for k in ("status", "ended", "pause"):
                x.pop(k, None)
            m.update(x)
    p["active"] = m["id"]
    mw.save_profile(ctx.data, ctx.id, p)

    def fn(s):
        s["phase"] = "locate" if any(not d.get("done") for d in s.get("drifts") or []) else "descend"
        s["walkStops"] = 0
        s.pop("end", None)
        s.pop("hollowTried", None)
        if hole:
            s["hollow"] = hole
    sp.update(ctx, m, fn)
    for k in ("mine-blocked", "mine-return", "deep-walk-fails", "mine-need-tool"):
        rt.set_flag(k, None)
    if hole and not sp.filler(ctx):
        rt.set_flag("mine-need-filler", time.time())
    rt.note(words)
    return words


def leave(ctx, rt, m, words):
    """A stair given up for an old one in the ore's rock (resume): closed with the why, its place not set aside."""
    sp = _spiral()
    sp.update(ctx, m, lambda s: s.update(end=words))
    try:
        sp.finish(ctx, rt, m)
    except Exception:      # noqa: BLE001
        pass
    p = mw.profile(ctx.data, ctx.id)
    for x in p.get("mines") or []:
        if x["id"] == m["id"]:
            x["left"] = words[:300]
    if p.get("active") == m["id"]:
        p["active"] = None
    mw.save_profile(ctx.data, ctx.id, p)


def choose(ctx, rt, group, m):
    """The stair to dig, up on the land: none going — an old one in the ore's rock first (resumable); one going that has
    not reached the ore's rock — left for an old deeper one that has."""
    r = resumable(ctx, group)
    if r is None:
        return m
    old, ost, why, owner = r
    if m is not None:
        st = _spiral().state(ctx, m)
        if in_host(m, st) or (int(st.get("steps", -1)) >= int(ost.get("steps", -1)) and not in_host(old, ost)):
            return m
        leave(ctx, rt, m, "оставлена: продолжаю " + stair_words(ctx, old, ost, owner))
        resume(ctx, rt, old, ost, why, instead=(m, st), owner=owner)
    else:
        resume(ctx, rt, old, ost, why, owner=owner)
    return active(ctx, group)


def last_closed(ctx, group):
    """«старая шахта у x z (n ступеней) закрыта: …» — the last closed stair of the group (for the words of a new one)."""
    sp = _spiral()
    p = mw.profile(ctx.data, ctx.id)
    rows = [m for m in p.get("mines") or [] if m.get("deep") == group and m.get("ended") and not m.get("left")]
    if not rows:
        return ""
    m = max(rows, key=lambda x: float(x.get("ended") or 0))
    st = sp.state(ctx, m)
    why = m.get("gaveUp") or st.get("end") or (m.get("pause") or {}).get("why") or st.get("phase")
    rock = ("; на дне %s" % sp.rocks_ru([st["rock"]])) if st.get("rock") else ""
    return "старая шахта у %d %d (%d ступ.%s) закрыта: %s" % (m["at"][0], m["at"][2], max(0, int(st.get("steps", -1))), rock,
                                                             why_ru(why))


def close(ctx, rt, m, why, secs):
    """The mine ends (its bottom without the ore, water, a cave-in): closed, its place set aside, the next best one next."""
    try:
        _spiral().finish(ctx, rt, m)
    except Exception:      # noqa: BLE001 — the profile still gets its mine closed below
        p = mw.profile(ctx.data, ctx.id)
        if p.get("active") == m["id"]:
            p["active"] = None
            mw.save_profile(ctx.data, ctx.id, p)
    o = (m.get("density") or {}).get("origin") or m["at"]
    set_used(ctx.data, m["deep"], o, secs, why)
    for k in ("mine-blocked", "mine-return", "mine-need-tool", "mine-need-filler", "mine-need-torches"):
        rt.set_flag(k, None)
    rt.note("шахта %s закрыта: %s" % (m["id"], str(why)[:400]))


def deposit(ctx, rt):
    """What the stair gave (ore, stone, minerals) into the village's stores, the ore first (prospector.putaway: the
    census's store with room; one that had none is not walked to again for an hour)."""
    import prospector
    rows = [(c, n) for c, n in ctx.bag() if MINED.match(c or "") and not prospector.nostore(rt, c)]
    rows.sort(key=lambda cn: (not cn[0].startswith("ore-"), -cn[1]))
    for code, n in rows:
        yield _own(prospector.putaway(code, n, "сдать на склад деревни добытое: %s ×%d" % (code, n)))
        return


def torches(ctx, rt):
    """Two lit torches for the dark of the stair (minework.provisions: the store's, lit at the village's fire, made)."""
    if ctx.count(r"^torch-.*-lit-") >= 2:
        return
    for d in mw.provisions(ctx, rt):
        if d is not None and not d.key.startswith(("mine-food", "miner-food")):
            yield _own(d)
        return


def plan(ctx, rt, group, n=1):
    """The next step of the deep mine for `group`, one at a time (the tree's way, skilltree.run)."""
    from routine import from_store, store_tool
    sp = _spiral()
    g = GROUPS[group]
    m = active(ctx)
    if m and m["deep"] != group:
        # One mine at a time — but the other ore's, the body up on the land and its goal now this ore, is put aside (its
        # stair taken up again later: resumable, its place not set aside), not kept against this goal (07.11 «Железный
        # Брод» №54: Велимир with a bronze pickaxe and a magnetite reading, `хочу железная руда` «не знаю, где взять» —
        # Тихомир's tin mine of 25.10, adopted, stood as his mine; the village had 16 cassiterite). Down in it: up first.
        other = m["deep"]
        if rt is None or underground(ctx):
            return
        close(ctx, rt, m, "отложена: теперь нужно %s (%s в запасе %d)" % (g["word"], GROUPS[other]["word"], have(ctx, other)), 0)
        m = None
    if m:
        st = sp.state(ctx, m)
        # Under the mouth's level by a hollow round it is not down the stair: none dug yet, there is nothing to climb (27.10
        # stand: the first dig «stuck on the way» 3.6 m from step 0, the body at y 123 by the mouth at 125, and «spiral
        # act=up» — «no stair is dug … yet» — twice, till the goal ended).
        under = sp.underground(ctx, m) and int(st.get("steps", -1)) >= 1
        b = ctx.body() or {}
        hungry = b.get("satMax") and float(b.get("sat") or 0) < HUNGRY * float(b["satMax"])
        if under:
            if st.get("swapDug"):
                for d in sp.swap(ctx, rt, m, st):
                    yield _own(d)
                    return
            if rt.flag("mine-return") or rt.flag("mine-blocked") or ctx.used() >= DEPOSIT_AT + 2 or hungry \
                    or st.get("phase") in ("done", "blocked") or not ctx.has("prospectingpick") \
                    or ctx.count(g["rx"]) + stored(ctx, g["rx"]) >= max(n, STOCK.get(group, 0)):
                yield _own(sp.retreat(ctx, m))
                return
            for d in sp.plan(ctx, rt, m):
                yield _own(d)
                return
            return
        blocked = rt.flag("mine-blocked")
        if blocked and st.get("phase") not in ("done", "blocked") and WALKED.search(str(blocked.get("why") or "")):
            # A way that failed (minespiral's hooks stop the miner's mine for it, mw.failure): a soul tries again, the
            # mine closes on the WALK_TRIES-th in a row only.
            n_ = int(rt.flag("deep-walk-fails") or 0) + 1
            rt.set_flag("deep-walk-fails", n_)
            if n_ < WALK_TRIES:
                for k in ("mine-blocked", "mine-return"):
                    rt.set_flag(k, None)
                blocked = None
        elif not blocked:
            rt.set_flag("deep-walk-fails", None)
        if st.get("phase") in ("done", "blocked") or blocked:
            why = st.get("end") or (blocked or {}).get("why") or st.get("phase")
            walked = st.get("phase") != "done" and ((st.get("last") or {}).get("why") == "walk"
                                                    or bool(WALKED.search(str((blocked or {}).get("why") or ""))))
            gave = None
            if (retreat_stop(st) or walked and in_host(m, st)) and not spent(m, st):
                # In the ore's rock and stood for the way only, or the body went up (hungry…) (№25): gone on with, not
                # left for a new stair.
                resume(ctx, rt, m, st, why)
                m = active(ctx, group)
            else:
                if walked and in_host(m, st):
                    gave = "на дно лестницы не пройти и после возврата — ни ступени глубже: %s" % why_ru(why)
                    why = gave
                close(ctx, rt, m, why, USED_DONE if st.get("phase") == "done" else USED_FAIL)
                if gave:
                    p = mw.profile(ctx.data, ctx.id)
                    for x in p.get("mines") or []:
                        if x["id"] == m["id"]:
                            x["gaveUp"] = gave
                    mw.save_profile(ctx.data, ctx.id, p)
                m = None
    m = choose(ctx, rt, group, m)
    # Up on the land: what was dug to the stores first.
    if rt.flag("mine-return") or ctx.used() >= DEPOSIT_AT:
        got = False
        for d in deposit(ctx, rt):
            got = True
            yield d
            return
        if not got:
            rt.set_flag("mine-return", None)
            # Its own things fill the bag (logs, pots, compost…): the biggest heaps to the village's stores, tools and food
            # kept (prospector.bag_deeds, as for the scouting) — else the stair stops at its first stone, «bag», up, down.
            import prospector
            gen = prospector.bag_deeds(ctx, rt, soul=True)
            try:
                d = next(gen)
            except StopIteration as stop:
                if stop.value:
                    return                  # nothing can go: the tree's words say the bag is full (skilltree._room_first)
            else:
                yield _own(d)
                return
    if have(ctx, group) >= n:
        return
    if tight(ctx):
        # The bag fuller than the stair keeps (30.10 Железный Брод №13: Тихомир 14 of 16, the stores full, the ore and his
        # own things in the bag «no store with room» — `spiral act=dig` «my bag is full», up, down again every 5 s for
        # 6 min): room by the village's ways first, else the way shuts with the why (can, why_not) — no dig.
        if _ROOMING:
            return                          # (a look from room_deed's own: bagjunk.needs → ready)
        d = room_deed(ctx, rt)
        if d is not None:
            rt.set_flag("deep-bag-stuck", None)
            d.own_fail = True               # (its failure sets its own way aside — the shed's, the room tree's — not the mine's)
            yield d
            return
        rt.set_flag("deep-bag-stuck", {"at": time.time(), "used": ctx.used(), "words": stuck_words(ctx, rt)})
        return
    rt.set_flag("deep-bag-stuck", None)
    if pick_tier(ctx) < g["tier"]:
        d = None
        for code in sorted((k for k, v in PICK_TIER.items() if v >= g["tier"]), key=lambda k: PICK_TIER[k]):
            d = from_store(ctx, "pickaxe-" + code, 1)
            if d is not None:
                break
        if d is not None:
            yield _own(d)
        return
    if g["tier"] > 2 and not any(re.match(r"^pickaxe-(copper|gold|silver)$", c or "") for c, _n in ctx.bag()):
        # A copper one for the stair's rock as well, from the stores (08.11 «Брод» №65: the bronze wore out on granite —
        # the dig takes the weakest that takes the block, Mining.cs EquipLeast; none in the bag, it took the bronze)
        for code in ("copper", "gold", "silver"):
            d = from_store(ctx, "pickaxe-" + code, 1)
            if d is not None:
                yield _own(d)
                return
    need = re.search(r"pickaxe of tier (\d)", str(rt.flag("mine-need-tool") or ""))
    # (a mine's own: with none going the flag is an old one's — stand 31.10: it stayed after its mine was gone, and every
    # look returned nothing, «не выходит отсюда»)
    if rt.flag("mine-need-tool") and m is not None and pick_tier(ctx) < (int(need.group(1)) if need else 3):
        # The stair met what this pickaxe does not take (quartz, coal in shale: tier 3) — a stronger one, else the mine
        # stands with the reason (minespiral.stopped). The tier the mod named: a pickaxe worn out on the way («tier 2 (I
        # have none)», 30.10 Железный Брод №15) is no rock too hard — a copper one again goes on, the mine kept.
        for code in ("tinbronze", "bismuthbronze", "blackbronze", "iron", "steel"):
            d = from_store(ctx, "pickaxe-" + code, 1)
            if d is not None:
                yield _own(d)
                return
        if m is not None:
            said = str(rt.flag("mine-need-tool") or "")
            o = (m.get("density") or {}).get("origin") or m["at"]
            hit = re.match(r"([\w-]+) at (-?\d+) (-?\d+) (-?\d+) needs a pickaxe", said)
            if hit:
                add_hard(ctx.data, m["deep"], o, [int(hit.group(2)), int(hit.group(3)), int(hit.group(4)), hit.group(1)])
            near = site_near(ctx.data, m["deep"], o) if hit and len(hard_spots(ctx.data, m["deep"], o)) < HARD_TRIES else None
            close(ctx, rt, m, hard_words(ctx, m, said, near), 0 if near else USED_FAIL)
            if near:
                # The new stair's place at once: the goal has a step this very look (stand 31.10: a look with none
                # ended it «не выходит отсюда»)
                m = None
        if m is not None:
            return
    rt.set_flag("mine-need-tool", None)
    if m is None:
        # The place first (a walk there and the mod's look for nine level columns); torches and the pick for the stair.
        row = best(ctx, group)
        if row is None:
            return
        d = site_deed(ctx, group, row)
        if d is None:
            set_used(ctx.data, group, row["origin"], USED_FAIL, "в чанке показания дальше %d м от блоков крепче кирки места нет" % HARD_AWAY)
            return
        yield d
        return
    if not ctx.has("prospectingpick"):
        # No stair blind (30.10 Железный Брод №15: two stairs dug without one, both copper pickaxes worn out, no tin): the
        # tree's need «медный щуп» gets it first (the store, a neighbour's spare, cast) — crafttrees._deep_needs.
        return
    for d in torches(ctx, rt):
        yield d
        return
    if rt.flag("mine-need-filler") and ctx.count(r"^soil-") < 8:
        d = from_store(ctx, "soil", 16)
        if d is not None:
            yield _own(d)
            return
        rt.set_flag("mine-need-filler", None)
    st = sp.state(ctx, m)
    pos, mouth = ctx.pos(), sp.stand(m, 0)
    if int(st.get("steps", -1)) < 0 and pos and (math.dist([pos[0], pos[-1]], [mouth[0], mouth[-1]]) > MOUTH_NEAR
                                                 or abs(pos[1] - mouth[1]) > 1):
        # Onto the mouth itself before its first step (27.10 stand: 3.5 m off it, a block lower, the mod's own walk to
        # step 0 «stuck on the way» three times; minespiral walks there only from farther than 6 m).
        yield _own(sp.mouth_walk(ctx, m, st, pos, mouth))
        return
    for d in sp.plan(ctx, rt, m):
        chosen = m.get("chosen") or {}
        if chosen.get("words") and time.time() - float(chosen.get("at") or 0) < CHOSEN_SAID:
            d.label = "%s — %s" % (chosen["words"], d.label)     # (why this stair and not a new one, while it is new)
        yield _own(d)
        return


def step(ctx, rt, group, n=1):
    """The tree's step (skilltree Way.step): the first deed of plan(), or None."""
    try:
        return next(iter(plan(ctx, rt, group, n)), None)
    except StopIteration:
        return None


def status(ctx, group):
    """In words, for the tree's way and the dispatcher: the mine going, else the place it would be dug at."""
    m = active(ctx, group)
    if m:
        chosen = (m.get("chosen") or {}).get("words")
        return _spiral().summary(ctx, m) + ("; выбрана так: " + chosen if chosen else "")
    r = resumable(ctx, group)
    if r:
        return "шахта будет прежняя, деревенская: %s; встала не из-за породы и не из-за руды: %s" % (
            stair_words(ctx, r[0], r[1], r[3]), why_ru(r[2]))
    row = best(ctx, group)
    if row is None:
        e = effort(ctx)
        out = ("показания %s не ниже «%s» у деревни нет (разведка: %d чанков, до %d м, %.0f ч) — `занятие разведка руды`" %
               (GROUPS[group]["word"], _ms().GRADES[min_grade(ctx, e)], e["chunks"], e["metres"], e["hours"]))
        # (and why the last mine stopped, when one did lately: the place is set aside, the words say why)
        used_ = [(k, u) for k, u in book(ctx.data)["used"].items() if k.startswith(group + ":") and float(u.get("until") or 0) > time.time()]
        if used_:
            k, u = max(used_, key=lambda ku: float(ku[1].get("at") or 0))
            out = "шахта у %s отложена: %s; %s" % (k.split(":", 1)[1], str(u.get("why") or "")[:160], out)
        return out
    host = _spiral().hosts(GROUPS[group]["ores"])
    hard = hard_spots(ctx.data, group, row["origin"])
    near = site_near(ctx.data, group, row["origin"]) if hard else None
    if hard and near:
        import scene
        code = hard[-1][3] if len(hard[-1]) > 3 else ""
        name = (scene._from_lang(code, None) or "блок крепче кирки").lower() if code else "блок крепче кирки"
        words_hard = "; прошлая лестница упёрлась в %s на y %d — новая у %d %d, подальше от него" % (
            name, hard[-1][1], near[0], near[-1])
    else:
        words_hard = ""
    old = last_closed(ctx, group)
    if old and not words_hard:
        words_hard = "; новая: " + old
    return "шахта будет у показания: " + words(row) + words_hard + (
        "; %s лежит только в: %s — лестница идёт до такой породы и щупает в ней" % (
            _spiral().ores_ru(GROUPS[group]["ores"]), _spiral().rocks_ru(host)) if host else "")
