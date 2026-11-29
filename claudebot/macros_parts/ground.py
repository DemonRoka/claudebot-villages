"""Part of macros.py (stage Д4, 28.11): ground rules, digging and finding, stones, flint, clay, peat, tools, on the wall.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


# ---- камень и земля ----

GROUND = re.compile(r"^(soil-|sand-|gravel-|forestfloor|peat|muddygravel|rawclay)")
QUARRY = re.compile(r"карьер|quarry")
CORE = 40           # no ground dug this close to a village's centre or the base's spot (but in the quarry)


def quarry_of(b=None):
    """The quarry of the bot's place (a plot of the board whose purpose says «карьер»): [x1, z1, x2, z2], or None."""
    for p in (b if b is not None else board()).get("plots") or []:
        if QUARRY.search((p.get("purpose") or "").lower()) and p.get("area"):
            return [int(v) for v in p["area"]]
    return None


def ground_rule(what, x=None, z=None, r=24):
    """Where ground (soil, sand, gravel, clay) may be dug for the bot's place: (x, z, r, keep) — where to look and which
    found cells to keep — or None when `what` is no ground. 12–13.10 the residents dug some 60 blocks of soil out of the
    plaza (round the fire, under the benches, round the cellar's shaft) for a path's tail and got stuck in their own
    holes; the player: «если вам нужна земля, лучше копать её где-то не в центре деревни». Soil comes from the quarry
    now (a plot «карьер»); the rest of the ground (and soil with no quarry yet) from 40 blocks out at least, never in a
    building's box, on a plot or by a store."""
    if not GROUND.match(str(what).split("|")[0]):
        return None
    b = board()
    q = quarry_of(b)
    if q and str(what).startswith(("soil-", "forestfloor")):
        def in_quarry(cx, cy, cz):
            return q[0] <= cx <= q[2] and q[1] <= cz <= q[3]
        return (q[0] + q[2]) // 2, (q[1] + q[3]) // 2, max(8, max(q[2] - q[0], q[3] - q[1]) // 2 + 2), in_quarry
    centre = b.get("center")
    if not centre:
        spot = village.load(ctl.data_path()).get("baseSpot")
        centre = [spot[0], spot[2]] if spot else None
    boxes = [e["box"] for e in (ctl.read_json(os.path.join(ctl.data_path(), "claudebots", "buildings.json")) or {}).get("boxes") or []
             if len(e.get("box") or []) == 6]
    plots = [p["area"] for p in b.get("plots") or [] if p.get("area")]
    stores = [s["pos"] for s in b.get("stores") or [] if s.get("pos")]

    def keep(cx, cy, cz):
        if centre and dist([cx, cz], centre) < CORE:
            return False
        if any(e[0] - 3 <= cx <= e[3] + 3 and e[2] - 3 <= cz <= e[5] + 3 for e in boxes):
            return False
        if any(a[0] - 1 <= cx <= a[2] + 1 and a[1] - 1 <= cz <= a[3] + 1 for a in plots):
            return False
        return not any(dist([cx, cz], [s[0], s[-1]]) < 3 for s in stores)
    if centre and x is None:
        here = bot_pos() or [centre[0], 0, centre[1]]
        d = dist([here[0], here[-1]], centre)
        if d < CORE + 8:
            # From the middle: look round a point past the edge, the way the bot is (east if it stands at the centre).
            ux, uz = ((here[0] - centre[0]) / d, (here[-1] - centre[1]) / d) if d > 1 else (1.0, 0.0)
            x, z, r = int(centre[0] + ux * (CORE + 14)), int(centre[1] + uz * (CORE + 14)), 16
    return x, z, r, keep


# What the mod's sight (InSight, Mining.cs) takes for a covered side — earth and stone; "?" and outside the scan alike.
SOLID_GROUND = ("soil-", "forestfloor", "gravel-", "sand-", "rock-", "crackedrock-", "ore-", "clay-", "rawclay", "peat",
                "packeddirt", "muddygravel", "cobblestone", "stonepath", "?")


def open_ground(hits, n):
    """Of the ground blocks found (nearest first), those with an open side the bot can see to dig, then — when too few —
    a forest floor's buried soil with its cover first ([cover, soil]). 15.10 the village's quarry under forest floor:
    `digup soil-` took the nearest soil, buried, and the mod refused «can't see it from where I stand» four times since
    09:45 (Тихон for the plaza's holes, Гордей for his charcoal pit). (cells, covers added); unscanned — as found."""
    import routine as _routine
    pool = hits[:max(4 * n, 16)]
    while True:
        xs, ys, zs = [h[0] for h in pool], [h[1] for h in pool], [h[2] for h in pool]
        box = [min(xs) - 1, min(ys) - 1, min(zs) - 1, max(xs) + 1, max(ys) + 1, max(zs) + 1]
        if math.prod(box[i + 3] - box[i] + 1 for i in range(3)) <= 4096 or len(pool) <= 4:
            break
        pool = pool[:len(pool) // 2]
    plain = [[x, y, z] for x, y, z, _ in hits[:n]]
    st, msg = ask({"do": "scan", "box": box}, 30)
    parsed = _routine._scan_code(msg) if st in ("ok", "done") else None
    if not parsed:
        return plain, False
    code = parsed[0]

    def solid(c):
        return c is None or str(c).startswith(SOLID_GROUND)
    seen, buried = [], []
    for x, y, z, _ in pool:
        sides = [code(x + dx, y + dy, z + dz) for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
        if any(not solid(s) for s in sides):
            seen.append([x, y, z])
        elif str(code(x, y + 1, z) or "").startswith("forestfloor"):
            buried.append(([x, y + 1, z], [x, y, z]))
    out, covers = seen[:n], False
    for cover, cell in buried:
        if len(out) >= n:
            break
        if cover not in out:
            out.append(cover)
            covers = True
        out.append(cell)
    return (out, covers) if out else (plain, False)


def seen_blocks(what, r=48, n=32):
    """Blocks with a code starting `what` the bot sees from where it stands (the mod's `see`, Vision.cs: the surface in plain
    sight up to 128 m and what borders the air round it — nothing under the ground), [(x, y, z, code)], nearest first."""
    import seewords as sw
    o = {"do": "see", "kind": "block", "what": what, "r": max(8, min(128, int(r))), "n": max(1, min(32, int(n)))}
    st, msg = ask(dict(o), 25)
    for wait in (4, 6):                 # land newly asked to load (Vision.cs): looked at again once it is in
        if st not in ("ok", "done") or "loading now" not in (msg or ""):
            break
        time.sleep(wait)
        st, msg = ask(dict(o), 25)
    rows, _ = sw.rows(msg if st in ("ok", "done") else "")
    return [(x, y, z, code.split(":", 1)[-1]) for x, y, z, code, _d, _rest in rows]


def dig_found(what, only, n, label, pickup=True, r=24, x=None, z=None, seen=False, kinds=None):
    # seen: only what the bot sees (seen_blocks) — clay (23.10 «Рудный Ключ»: digclay's find reached 16 blocks into the
    # ground, the eyes did not; the player: red and blue clay always come out on the surface).
    look = max(48, min(128, int(r)))
    r = max(8, min(64, int(r)))
    rule = ground_rule(what, x, z, r)
    if rule:
        x, z, r, keep = rule
    # Cells a dig of the last half hour could not get at, and what lies under them (18.10 e255 Клод: the clay at the
    # bottom of his pit sent again and again, «no way there even with steps»): the mod names them in bot.digUnreach.
    unreach = {}
    for c in (state().get("bot") or {}).get("digUnreach") or []:
        if isinstance(c, list) and len(c) == 3:
            unreach[(c[0], c[2])] = max(unreach.get((c[0], c[2]), c[1]), c[1])
    hits = []
    for w in what.split("|"):
        hits += seen_blocks(w, look) if seen else found(w, r, (n * 8 if rule else n) + 2 * len(unreach), x, z)
    if seen and not hits and str(what).startswith("peat"):
        raise Fail("рядом нет торфа на виду (смотрю до %d м; под землёй глазами не видно). «Не вижу» — не «нет вообще»: торф "
                   "выходит на поверхность пятнами в низинах — `где торф` с новых мест, потом digpeat у него" % look)
    if kinds and hits:
        # Only these kinds (digclay: red and blue clay — materials.py keeps the fire clay): the rest of what was seen left.
        mine = [h for h in hits if any(h[3] == k or h[3].startswith(k + "-") for k in kinds)]
        if not mine:
            seen_ = sorted({h[3].split("-")[1] for h in hits if h[3].count("-") >= 1})
            if seen_ == ["fire"]:
                raise Fail("на виду только огнеупорная глина (%d %d %d) — её берегут на огнеупорные кирпичи и глиняную печь. "
                           "Красную или синюю ищи дальше (`где глина` с новых мест); нужна огнеупорная — digclay clay=fire"
                           % hits[0][:3])
            raise Fail("рядом нет %s на виду (видна: %s); другую — digclay clay=<red|blue|fire>"
                       % ("/".join(kinds), ", ".join(seen_)))
        hits = mine
    if seen and not hits:
        raise Fail("рядом нет %s на виду (смотрю до %d м; под землёй глазами не видно). «Не вижу» — не «нет вообще»: глина "
                   "выходит на поверхность пятнами, бывает и за сотню-другую метров — `где глина` с новых мест, потом "
                   "digclay у неё" % (what, look))
    if rule:
        hits = [h for h in hits if keep(h[0], h[1], h[2])]
    hits = [h for h in hits if not ((h[0], h[2]) in unreach and h[1] <= unreach[(h[0], h[2])])]
    if not hits and unreach:
        raise Fail("рядом нет %s, до которой дойти: %d клеток недавно были недостижимы (дно ямы, обрыв) — копай в другом месте "
                   "(x= z= или digup … r=)" % (what, len(unreach)))
    here = bot_pos() or [0, 0, 0]
    hits.sort(key=lambda h: dist([h[0], h[2]], [here[0], here[-1]]))
    if not rule and what.startswith(("looseflints", "loosestones", "looseboulders")):
        # Picked off the ground at its own level first, as a player gathers: one on a ledge or down a drop more than
        # LEDGE blocks off only when there is none at its level (19.10 15:37 e355: Твердислав's «кремень: 4» went for two
        # flints on the ledge y 129, 12 up — «no walk» ×11 — while one lay 28 m off at his level; at 14:13 stones on that
        # ledge took him up a pillar and off its edge).
        level = [h for h in hits if abs(h[1] - here[1]) <= LEDGE]
        if level:
            hits = level
    cells = [[x, y, z] for x, y, z, _ in hits[:n]]
    if str(what).startswith("rawclay") and hits:
        # Clay a dig found goes into the residents' shared memory of places (poimemory.py), where the village's routine
        # looks for its clay (routine.clay_spot): 19.10 Вышата dug 59 clay 240 m from Смоляной Бор, and on 20.10 the
        # routine knew of none within 110 m — a prospecting pick's mold waited for 7 clay.
        try:
            import poimemory
            poimemory.record(ctl.data_path(), me()["id"], ["find", "what=rawclay"],
                             "\n".join("%d %d %d %s (0 m)" % h for h in hits[:poimemory.PER_QUERY]))
        except Exception:      # noqa: BLE001 — the dig itself goes on
            pass
    if str(what).startswith("peat") and hits:
        # Peat a dig found (or a player showed and the resident dug) goes into the residents' shared memory of places, as the
        # clay does: the village knows where it is, and «no peat in sight» of an older look gives way (routine.peat_free;
        # 17.11 «Проба» Зарево: the elder led Ульяна to a deposit, nothing of it was remembered).
        try:
            import poimemory
            poimemory.record(ctl.data_path(), me()["id"], ["find", "what=peat-"],
                             "\n".join("%d %d %d %s (0 m)" % h for h in hits[:poimemory.PER_QUERY]))
        except Exception:      # noqa: BLE001 — the dig itself goes on
            pass
    if rule and cells:
        cells, covers = open_ground(hits, n)
        if covers:
            only = only + "|forestfloor"
    if not cells:
        if rule:
            quarry = quarry_of() if str(what).startswith(("soil-", "forestfloor")) else None
            if quarry:
                # Dug out to the bottom: the village's ground keeper widens it or takes a new one (routine.quarry_work;
                # 19.10 e317 Смоляной Бор: plot 682 dug out, every path, the charcoal pit and the plaza's holes stood since
                # the day before, «нет soil- там, где можно копать» time and again).
                try:
                    view = board()
                    if view.get("kind") == "village":
                        village.set_done(ctl.data_path(), view["id"], "quarry-empty", {"area": quarry, "t": round(time.time())})
                except Exception:      # noqa: BLE001
                    pass
            raise Fail("нет %s там, где можно копать: %s" % (what, "в карьере (участок «карьер» на доске) — выбран до дна, "
                       "его расширят или отведут новый" if quarry else
                       "землю копаю не ближе 40 м от центра, не у построек, участков и складов"))
        raise Fail("рядом нет %s (в %d м)" % (what, r))
    o = {"do": "dig", "cells": cells, "only": only}
    if not pickup:
        o["pickup"] = False
        return chain([o], "%s: %d" % (label, len(cells)))
    # Ground dug for its own sake: what fell taken up besides (09.11 «Житница» №81: the mod's sweep after a dig leaves soil,
    # gravel and sand lying when two slots or fewer are free — «dug 4 of 4; got nothing» with 15 stacks in the bag; the mod
    # keeps the dig's own kind since, this is for a body on an older mod)
    steps = [o]
    if rule:
        steps.append({"do": "pickup", "what": only, "r": 10, "optional": True})
    return chain(steps, "%s: %d" % (label, len(cells)))


@skill("stones", "[n=12] [r=24] [x= z=] [what=limestone]", "собрать камни с поверхности (россыпь, валуны) — на дороги, булыжник, инструменты; x= z= — вокруг этого места; what= — только этой породы (limestone, chalk — на известь)", "камень и земля")
def s_stones(words, kv):
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 12))
    rock = str(kv.get("what") or "").strip().lower()
    if rock:
        # One rock's stones (19.10 «Инженер 4»: limestone for the tanner's lime — limework.py).
        if not re.match(r"^[a-z]+$", rock):
            raise Fail("what= — порода латиницей: limestone, chalk, granite…")
        what = "loosestones-%s|looseboulders-%s" % (rock, rock)
        return dig_found(what, what, n, "камни (%s)" % rock, r=kv.get("r", 24), x=kv.get("x"), z=kv.get("z"))
    return dig_found("loosestones|looseboulders", "loosestones|looseboulders", n, "камни", r=kv.get("r", 24), x=kv.get("x"), z=kv.get("z"))


@skill("flint", "[n=6] [r=24] [x= z=]", "собрать кремень с земли — на ножи и топоры", "камень и земля")
def s_flint(words, kv):
    return dig_found("looseflints", "looseflints", int(kv.get("n", 6)), "кремень", r=kv.get("r", 24), x=kv.get("x"), z=kv.get("z"))


@skill("digclay", "[n=8] [r=128] [clay=fire]", "накопать глины, которую видно отсюда (лопата; до 128 м, под землёй не видно — "
       "сначала `где глина`): красную и синюю; clay=fire — огнеупорную (её берегут на огнеупорные кирпичи и печь)", "камень и земля")
def s_clay(words, kv):
    kind = str(kv.get("clay") or (words[0] if words and not str(words[0]).isdigit() else "")).lower()
    kind = {"огнеупорная": "fire", "огнеупорную": "fire", "красная": "red", "красную": "red", "синяя": "blue",
            "синюю": "blue"}.get(kind, kind)
    # Red and blue (materials.py, 15.11): the fire clay, kept for the oven and fire bricks, is dug only when asked
    # for — a dig «for clay» that came back with it left the bowls and molds to be formed of it. One look at all the clay
    # in sight, the kinds picked from what it saw.
    kinds = ("rawclay-" + kind,) if kind in ("red", "blue", "fire") else ("rawclay-red", "rawclay-blue")
    return dig_found("rawclay", "rawclay", int(kv.get("n", 8)), "глина", r=kv.get("r", 128), seen=True, kinds=kinds)


@skill("digpeat", "[n=8] [r=128]", "накопать торфа, который видно отсюда (лопатой: своей нет — со склада или `tool shovel`; до 128 м — сначала `где торф`): "
       "блок торфа даёт 1–3 брикета, сушить не надо; брикет горит в костре как полено и идёт топливом в яму для обжига",
       "камень и земля")
def s_peat(words, kv):
    # 12.11: «лучше накопать торфа, который тоже есть в округе» — the fire's fuel before logs and sticks. The game
    # (peat.json): a peat block breaks into peatbrick ×2±1; peatbrick burns 25 s at 900° (firewood 24 s at 700°), a pit
    # kiln takes it (pitkiln.json, 16 h). n= — blocks dug; dug like clay, out of sight of the village's centre (CORE).
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 8))
    return dig_found("peat-", "peat-", max(1, min(32, n)), "торф", r=kv.get("r", 128), seen=True)


@skill("digup", "<sand-|soil-|gravel-|…> [n=4] [r=32] [x= z=]", "накопать блоков с землёй: песок, почва, гравий (лопата); почва — в карьере деревни, остальное — не ближе 40 м от центра, не у построек", "камень и земля")
def s_digup(words, kv):
    what = str(words[0]) if words else "sand-"
    return dig_found(what, what, int(kv.get("n", 4)), "копать " + what.rstrip("-"), r=kv.get("r", 32), x=kv.get("x"), z=kv.get("z"))


@skill("pathblocks", "[n=8]", "сделать блоки каменной дороги (4 камня + почва на блок)", "камень и земля")
def s_pathblocks(words, kv):
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 8))
    return chain([{"do": "craft", "what": "stonepath-free", "n": n}], "блоки дороги")


@skill("rockblock", "x,y,z | x1,y1,z1,x2,y2,z2", "добыть камень цельными блоками: точка — обломать камни вокруг и выбить его целым; "
       "рамка — каменоломня, внутренние камни выпадают целыми (медная кирка)", "камень и земля")
def s_rockblock(words, kv):
    # 14.10: «нужно обломать камни вокруг камня со всех сторон, и тогда тот выпадает» — the game drops a rock
    # block whole when no neighbour face is solid (BlockBehaviorBreakIfFloating), else 2–3 stones (wholerock.py).
    import wholerock
    import routine as _routine
    nums = [int(v) for v in re.findall(r"-?\d+", " ".join(str(w) for w in words))]
    for k in ("x", "y", "z"):
        if k in kv and len(nums) < 3:
            nums.append(int(kv[k]))
    if len(nums) == 3:
        x, y, z = nums
        box, target = [x - 1, y - 1, z - 1, x + 1, y + 1, z + 1], (x, y, z)
    elif len(nums) == 6:
        a, b = nums[:3], nums[3:]
        box, target = [min(a[i], b[i]) for i in range(3)] + [max(a[i], b[i]) for i in range(3)], None
    else:
        raise Fail("rockblock x,y,z (один камень) или rockblock x1,y1,z1,x2,y2,z2 (каменоломня)")
    if math.prod(box[i + 3] - box[i] + 3 for i in range(3)) > 4096:
        raise Fail("рамка велика для одного осмотра: до 14×14×14 с краем")
    big = [box[0] - 1, box[1] - 1, box[2] - 1, box[3] + 1, box[4] + 1, box[5] + 1]
    st, msg = ask({"do": "scan", "box": big}, 30)
    if st not in ("ok", "done") or "not loaded" in (msg or ""):
        time.sleep(3)
        st, msg = ask({"do": "scan", "box": big}, 30)
    parsed = _routine._scan_code(msg) if st in ("ok", "done") else None
    if not parsed:
        raise Fail("осмотр не вышел: %s" % (msg or "")[:160])
    code = parsed[0]
    if target and not str(code(*target) or "").startswith("rock-"):
        raise Fail("в %d %d %d не камень породы, а %s" % (target + (code(*target),)))
    cells = [[x, y, z] for y in range(box[4], box[1] - 1, -1) for x in range(box[0], box[3] + 1)
             for z in range(box[2], box[5] + 1) if str(code(x, y, z) or "").startswith(("rock-", "crackedrock-"))]
    ordered, whole = wholerock.order(cells, code)
    if target and list(target) not in whole:
        raise Fail("камень %d %d %d целым не выйдет: рядом с ним не порода (почва, гравий, постройка) или неизвестное — "
                   "выбери другой" % target)
    if not whole:
        raise Fail("в этой рамке ни один камень не выйдет целым: нужен объём, где у камня все шесть соседей внутри рамки "
                   "(от 3×3×3)")
    # Two digs: the mod puts a cell it cannot see off to a later pass — the whole ones only after all round them is out.
    around = ordered[:len(ordered) - len(whole)]
    steps = ([{"do": "dig", "cells": around, "only": "rock-|crackedrock-", "pickup": True}] if around else []) + [
        {"do": "dig", "cells": whole, "only": "rock-|crackedrock-", "pickup": True},
        {"do": "pickup", "what": "rock-", "r": 10, "optional": True}]
    return chain(steps, "цельный камень: %d из %d блоков" % (len(whole), len(ordered)))


@skill("cobble", "[n=8]", "сложить булыжник (8 камней + глина → 2)", "камень и земля")
def s_cobble(words, kv):
    n = int(kv.get("n", 8))
    return chain([{"do": "craft", "what": "cobblestone-", "n": n}], "булыжник")


# ---- инструменты ----

STICK_STORE = 160   # a chest with sticks this near beats stripping a tree for one haft


def flint_carried():
    """Flint in the bag or the hands, by its exact code (a knife-generic-flint is no flint to knap)."""
    return sum(int(n or 1) for c, n in bag_items() if str(c or "").split(":")[-1] == "flint")


def flint_store():
    """The nearest store the census says holds flint, within STICK_STORE, or None."""
    try:
        import stocks
        pos, _n = stocks.store_with("=flint", 1, near=bot_pos())
    except Exception:       # noqa: BLE001
        return None
    here = bot_pos()
    return pos if pos and here and dist(pos, here) <= STICK_STORE else None


def tool_stone():
    """What a stone tool is knapped of when no stone= is named (12.11 «Проба» e34: Ярополк with flint x2 and one andesite
    stone in the bag; the mod took the bag's first knappable stone, the andesite, and failed twice — «a andesite stone is
    knapped on loose andesite stones lying on the ground ... none within 24 m»): flint, as a player takes it — it knaps on
    any firm ground — when it is in the bag or in a store near; else None (the mod chooses)."""
    return "flint" if flint_carried() or flint_store() else None


def flint_fetch():
    """Steps that take two flint from the store near (none: [])."""
    pos = flint_store()
    return via_route(pos, [{"do": "take", "what": "=flint", "n": 2, "pos": pos}]) if pos else []


@skill("tool", "<knife|axe|shovel|hoe|spear> [stone=flint]", "сделать каменный инструмент: выточить и насадить на палку "
       "(без stone= — из кремня, если он в сумке или на складе рядом)", "инструменты")
def s_tool(words, kv):
    if not words:
        raise Fail("tool knife|axe|shovel|hoe|spear")
    kind = str(words[0])
    k = {"do": "knap", "what": kind}
    head = {"knife": "knifeblade-", "axe": "axehead-", "shovel": "shovelhead-", "hoe": "hoehead-", "spear": "spearhead-"}.get(kind)
    knapped = bool(head and count_in_bag(head))                      # a head knapped before
    fetch = []
    stone = kv.get("stone") or (None if knapped else tool_stone())
    if stone == "flint" and not kv.get("stone") and not flint_carried():
        fetch = flint_fetch()
    if stone:
        k["stone"] = stone
    steps = [{"do": "craft", "what": kind}] if knapped else fetch + [k, {"do": "craft", "what": kind}]
    if not count_in_bag("stick"):
        # The haft: a stick from the store the census names first, else from the leaves of a tree nearby (15.10
        # the player: «палки можно найти в ящиках» — Аве stripped a fruit tree by the centre while Михаил had just taken
        # six sticks from a chest 30 m off).
        try:
            import stocks
            pos, _n = stocks.store_with("=stick", 1, near=bot_pos())
        except Exception:       # noqa: BLE001
            pos = None
        here = bot_pos()
        if pos and here and dist(pos, here) <= STICK_STORE:
            steps[:0] = via_route(pos, [{"do": "take", "what": "=stick", "n": 2, "pos": pos}])
        else:
            steps[:0] = [{"do": "strip", "r": 16, "trees": 1}, {"do": "pickup", "what": "stick", "r": 10, "optional": True}]
    return chain(steps, "инструмент " + kind)


@skill("tools-away", "", "прислонить инструменты к стене у дома или склада", "инструменты")
def s_tools_away(words, kv):
    return chain([{"do": "stash", "what": "tools", "r": 8}], "инструменты к стене")


TOOL_CODE = re.compile(r"^(%s)-" % "|".join(sorted(TOOL_WORDS, key=len, reverse=True)))
# The tool words that are the game's own tool types (EnumTool): the mod matches them by the type, not by a part of the code.
GAME_TOOLS = set(items.tools("spear", "bow", without=("cleaver", "prospectingpick")))


@skill("onwall", "<что> [место|x,y,z] [n=]", "повесить инструменты на настенные стойки (кирки, топоры, пилы, молоты…): чего нет в сумке — "
       "взять со складов; свободных крючков нет — прислонить к стене рядом. Место — своё (кузня, мастерская…), дом, склад или x,y,z", "инструменты")
def s_onwall(words, kv):
    """Tools hung on the wall racks of a place, as a player hangs them (the mod's hang; no free hook — stash, leaned on
    the wall). Every resident has it (13.10: a smith had no such order in his list)."""
    if not words:
        raise Fail("onwall <что> [место|x,y,z] [n=] — например: onwall pickaxe мастерская")
    what = str(words[0]).lower()
    # A tool word is the tool itself by the first part of its code: «axe» is axe-flint, not pickaxe-… nor axehead-…;
    # «tongs» is the wooden tongs (code «tongs», no metal) and tongsmetal-<metal> (24.11 «Проба» e292: «tongs-» matched
    # none, and «onwall tongs» said «нет tongs в сумке» with the tongs in the resident's hand). The body gets the bare
    # word: the mod takes a game tool name by the tool's type (Items.cs Matcher).
    if what in GAME_TOOLS:
        has = row_has = lambda c: c.split("-")[0] in (what, what + "metal")
    else:
        if not what.endswith("-") and TOOL_CODE.match(what + "-") and what in TOOL_WORDS:
            what += "-"                     # «torch» → «torch-»: not the heads and parts that start with the word
        has = lambda c: what in c
        row_has = lambda c: c.startswith(what) and TOOL_CODE.match(c)
    n = int(kv.get("n", 64))
    near = None
    if len(words) > 1:
        p, _name = place(words[1:])
        here = bot_pos() or [0, 116, 0]
        near = [int(p[0]), int(p[1]), int(p[2])] if len(p) == 3 else [int(p[0]), int(here[1]), int(p[-1])]
    steps = []
    carried = sum(k for c, k in bag_items() if c and has(c.split(":")[-1]))
    want = n - carried
    try:
        import stocks
        area = stocks.area_key(ctl.data_path(), me()["id"])
        rows = [h for h in stocks.holdings(ctl.data_path()) if h.get("kind") == "store" and h.get("area") == area
                and h.get("pos") and row_has(str(h.get("code") or "").split(":")[-1])]
        racks = [s for s in (stocks.area(ctl.data_path(), area) or {}).get("stores") or [] if s.get("kind") == "rack"
                 and int(s.get("free") or 0) > 0 and s.get("pos")]
    except Exception:      # noqa: BLE001
        rows, racks = [], []
    here = bot_pos()
    for h in sorted(rows, key=lambda h: dist(h["pos"], here) if here else 0):
        if want <= 0:
            break
        k = min(want, int(h.get("n") or 0))
        if k <= 0:
            continue
        steps.append({"do": "take", "what": "=" + str(h["code"]).split(":")[-1], "n": k, "pos": list(h["pos"][:3]),
                      "optional": True})
        want -= k
    if near is None and racks:
        # No place named: the racks with free hooks nearest to where the things are (or the bot).
        ref = (rows[0]["pos"] if rows else here) or [0, 0, 0]
        near = list(min(racks, key=lambda s: dist(s["pos"], ref))["pos"][:3])
    hang = {"do": "hang", "what": what, "r": 12, "optional": True}
    stash = {"do": "stash", "what": what, "r": 8, "optional": True}
    if near:
        hang["pos"] = stash["pos"] = near
    if not steps and not carried:
        raise Fail("нет %s в сумке, и в хранилищах тело не нашло (склады <что> — что знаешь о них)" % what.rstrip("-"))
    return chain(steps + [hang, stash], "повесить на стену: %s" % what.rstrip("-"))
