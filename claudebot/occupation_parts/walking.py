"""Part of occupation.py (stage Д4, 28.11): legs and detours, exploring, trek, goals and their guards, elder's tools, visit.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind


SIDES = {"север": (0, -1), "юг": (0, 1), "восток": (1, 0), "запад": (-1, 0), "северо-восток": (0.7, -0.7),
         "северо-запад": (-0.7, -0.7), "юго-восток": (0.7, 0.7), "юго-запад": (-0.7, 0.7)}


def side_of(occ):
    """The side its words name («север», «на юг», «к северо-западу»), the longest that fits — «север» is not «северо-восток»
    (both began «север» and the first of them won before)."""
    for w in re.findall(r"[а-яё\-]+", str(occ.get("arg") or occ.get("why") or "").lower()):
        fits = [s for s in SIDES if w.startswith(s)]
        if fits:
            return max(fits, key=len)
    return None


ROUND = ["север", "северо-восток", "восток", "юго-восток", "юг", "юго-запад", "запад", "северо-запад"]
DETOURS = (1, -1, 2, -2)            # a way round a wall: the next side right, then left, then wider
NO_WAY = r"no path|no walk|walls or a drop|stuck on the way|not walking off|caught on the way|I am swimming there"
STUCK_SAME_M = 8                    # a leg failed this near where the last one failed: the same place, not the land ahead


def _stuck_words(det):
    """The words a walk out ends with when its legs failed twice from the same place (_leg_hooks), or None."""
    if not det.get("stuck"):
        return None
    return ("дважды подряд не вышло с одного и того же места, ещё в начале пути: %s. Это не даль, а что-то рядом "
            "(дверь, стена, проход) — посмотри, обойди или выйди другим ходом, потом снова в путь" % det["stuck"])


def _detour(det):
    """After a leg it could not walk: the side for the next one — round the hill or the cliff, right then left of the
    side it set out in (20.10 lab: Агафья's look 60 m north-east was up a hill 35 m above her, she took «no path» for a
    pit and dug herself in). None when every way round was tried."""
    orig = det.get("orig") or det.get("side")
    det["orig"] = orig
    n = int(det.get("turns") or 0)
    if n >= len(DETOURS) or orig not in ROUND:
        return None
    det["turns"] = n + 1
    return ROUND[(ROUND.index(orig) + DETOURS[n]) % 8]


def _look_at_land(ctx, x, z, r=80):
    """The land round (x, z) asked of the mod as terrain snapshots, where none is yet (terrain.py): the scout's hops go
    round a ridge only by them (macros.round_ridge, ridge.py — a column with no snapshot is not judged), as a player
    looks the hills over before setting out (20.10 lab ab: a new world had none, and Любава's hops went for the tops at
    y 146–158 from the water at 109)."""
    try:
        import terrain
        cs = terrain.CS
        cols = {((x + dx) // cs, (z + dz) // cs) for dx in range(-r, r + 1, cs) for dz in range(-r, r + 1, cs)}
        missing = [c for c in cols if terrain.load(ctx.data, c[0], c[1]) is None]
        if missing:
            terrain.ask(ctx.data, missing)
    except Exception:      # noqa: BLE001 — no snapshot: the hop goes straight, as before
        pass


def _leg(ctx, det, length):
    """The next leg's end: `length` from where the body stands now, in the side (its own, or the way round) — on land: a
    side whose end lies on water, or whose line swims a stretch of it, is passed for the next side along the shore (13.11
    «Проба» «Зарево»: Гостомысл's trek west for wood ended 120 m out in the ocean, «I am swimming there: the place is on
    the water»). None: every side from here is water (an island, a spit)."""
    here = ctx.pos() or det.get("at")
    first = det["side"]
    order = [first] + ([ROUND[(ROUND.index(first) + k) % 8] for k in (1, -1, 2, -2, 3, -3, 4)] if first in ROUND else [])
    chosen = None
    beasts = []
    for side in order:
        dx, dz = SIDES[side]
        x, z = int(here[0] + dx * length), int(here[-1] + dz * length)
        _look_at_land(ctx, (int(here[0]) + x) // 2, (int(here[-1]) + z) // 2)
        if _over_water(ctx, here, x, z) or _unreachable_end(ctx, x, z):
            continue
        # A dangerous beast seen, or a resident struck or killed, on that line lately: that side is skipped for now, as a
        # player keeps off where the hyena was (26.11 «Проба» e4: Федот's next leg ran past the one seen 21 m off a minute
        # before, and he died) — the side comes back once the mark is old (beastwatch.TTL).
        m = _beast_on(ctx, here, x, z)
        if m is not None:
            beasts.append((side, m))
            continue
        chosen = side, x, z
        break
    if chosen is None:
        if beasts:
            import beastwatch
            det["beast"] = "на %s опасно: %s" % (beasts[0][0], beastwatch.words(ctx.data, beasts[0][1], here))
        return None
    det.pop("beast", None)
    side, x, z = chosen
    if side != first:
        det["side"] = side
        if beasts and beasts[0][0] == first:
            import beastwatch
            why = "на %s — %s: туда пока не иду, иду на %s" % (first, beastwatch.words(ctx.data, beasts[0][1], here), side)
        else:
            why = "на %s — вода (не пройти посуху), иду на %s вдоль берега" % (first, side)
        det["seen"] = (det.get("seen") or [])[-5:] + [why]
    return x, z


def _wild_refuse(data, bot, state=None, here=None):
    """Why it does not set out into the wild now (beastwatch.wild_refuse), or None."""
    try:
        import beastwatch
        return beastwatch.wild_refuse(data, bot, state, here)
    except Exception:      # noqa: BLE001 — no map of beasts: the walk goes as before
        return None


def _wild_refuse_ctx(ctx):
    """_wild_refuse for the routine's look (its state, where the body stands)."""
    try:
        return _wild_refuse(ctx.data, ctx.id, ctx.state(), ctx.pos())
    except Exception:      # noqa: BLE001 — a look without the body's state: the walk goes as before
        return None


def _beast_on(ctx, here, x, z):
    """A live mark of a dangerous beast (seen, struck a resident, killed one) on the leg's line or at its end, or None."""
    try:
        import beastwatch
        return beastwatch.on_way(ctx.data, here, [x, z])
    except Exception:      # noqa: BLE001
        return None


def _unreachable_end(ctx, x, z):
    """A leg end near one no resident found a way to lately (_leg_hooks → unreachable.py): passed for the next side."""
    try:
        import unreachable
        return unreachable.blocked(ctx.data, UNREACH_KIND, [x, z])
    except Exception:      # noqa: BLE001
        return False


def _over_water(ctx, here, x, z):
    """Whether the leg's end is on water or its line swims a stretch of it, by the terrain snapshots (ridge.wet, swim_on);
    a column with no snapshot is not judged — the leg goes as it did."""
    try:
        import ridge
        if ridge.wet(ctx.data, x, z):
            return True
        return ridge.swim_on(ctx.data, [[here[0], here[-1]], [x, z]]) is not None
    except Exception:      # noqa: BLE001
        return False


UNREACH_KIND = "walk-out"       # unreachable.py: a scouting's or a trek's leg end no one found a way to
LEG_END_NEAR = 12               # a failed hop this near the leg's end is the end itself, not a hop on the way


def _failed_hop(msg):
    """[x, z] of the hop a walk's chain failed on («2.goto: FAILED no path to 48752 115 60714 …»), or None."""
    m = re.search(r"goto: FAILED[^|]*?\bto (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", msg or "")
    return [float(m.group(1)), float(m.group(3))] if m else None


def _leg_hooks(det_step_key, side, seen=None, on_done=None, end=None):
    """A leg's ends: walked — the next step (back to the side it set out in); no way — round it (_detour), else on.
    side — the leg's own (the look only knew it, the file may not yet); end — its [x, z]."""
    def done(r, c2, msg):
        if "FAILED" in str(msg or "") or "I am swimming there" in str(msg or ""):
            # a «fine» failure (no way there) comes to the routine's done hook (Routine.on_event: Deed.fine) — it is the
            # way round all the same (20.10 lab ab: Тимофей's legs all failed at one cliff and no detour was ever taken)
            return fail(r, c2, msg)

        def fn(o):
            if not running(o):
                return False
            dt = o.setdefault("detail", {})
            dt.setdefault("side", side)
            dt[det_step_key] = int(dt.get(det_step_key) or 0) + 1
            dt.pop("failAt", None)
            if dt.get("orig"):
                dt["side"] = dt["orig"]
            if on_done:
                on_done(dt, msg)
        update(r.data, r.id, fn)

    def fail(r, c2, msg):
        try:
            here = c2.pos() if c2 is not None else None
        except Exception:      # noqa: BLE001
            here = None

        def fn(o):
            if not running(o):
                return False
            dt = o.setdefault("detail", {})
            dt.setdefault("side", side)
            no_way = bool(re.search(NO_WAY, msg or ""))
            # Failed again where the last leg failed, not for the land ahead (a door, a wall by the start): the same leg once
            # more from the same place is the same fail — the trip stops with the words, the soul goes round it (16.11
            # «Проба» e149: Ульяна's trek north-east, «1.goto: FAILED could not get through the door-crude at 47819 111
            # 61003» four times in a minute, the storehouse's door by her, each leg 120 m from the same spot).
            last = dt.get("failAt")
            # «no path» to the same hop from the same place as the leg before: not the land ahead either — the way out of
            # where it stands (23.11 «Проба» e271: Василиса's three scouts, three sides, each «1.goto: FAILED no path to 48752
            # 115 60714», the cellar's door under her, in 11 s; ПЕТЛЯ)
            to = _failed_hop(msg)
            # Nor a hop a few steps off where it stands, the last leg's too — whichever hop (23.11 «Проба» e275: Лука in a
            # pocket by the fire among the stores, «stuck on the way to 48759.5 112 60712.5, 3.28 m left», then to 48752.5
            # 113 60713.5, 4.47 m left — another side each time, for half an hour). A far one failed twice is a wall
            # ahead — round it (_detour).
            prev = dt.get("failTo")
            same_hop = bool(no_way and to and here and prev and last
                            and math.dist([here[0], here[-1]], to) <= STUCK_SAME_M and math.dist(prev, last) <= STUCK_SAME_M)
            if (not no_way or same_hop) and here and last and math.dist([here[0], here[-1]], last) < STUCK_SAME_M:
                m = re.search(r"FAILED\s*([^|;]+)", msg or "")
                dt["stuck"] = (m.group(1) if m else (msg or "")).strip()[:160]
                dt[det_step_key] = 99
                return
            if here:
                dt["failAt"] = [round(here[0], 1), round(here[-1], 1)]
            dt["failTo"] = to
            if no_way and to and end and math.dist(to, end) <= LEG_END_NEAR and here and math.dist([here[0], here[-1]], to) > STUCK_SAME_M:
                # The leg's end itself not to be got to: remembered for every resident a while (unreachable.py), the
                # next leg's end is chosen off it (_leg)
                try:
                    import unreachable
                    unreachable.mark(r.data, UNREACH_KIND, to, bot=r.id)
                except Exception:      # noqa: BLE001
                    pass
            way = _detour(dt) if no_way else None
            if way:
                dt["side"] = way
            elif no_way:
                # every way round tried from here: over — not the same wall again for the legs left (20.10 lab ab: Любава
                # hit one point six times running)
                dt["walled"] = True
                dt[det_step_key] = 99
                if seen:
                    dt["seen"] = (dt.get("seen") or [])[-5:] + [seen + " — не пройти ни прямо, ни в обход"]
            else:
                dt[det_step_key] = int(dt.get(det_step_key) or 0) + 1
                if seen:
                    dt["seen"] = (dt.get("seen") or [])[-5:] + [seen + " — не пройти"]
        update(r.data, r.id, fn)
    return done, fail


FOOD_WORDS_RX = re.compile(r"\bед[аыуе]\b|еды\b|пищ|голод|прокорм|съестн|дичь|дичи|охот|ягод|клюкв|малин|черник|голубик|"
                           r"ежевик|землян|смородин|гриб|рыб|мяс|корн|рогоз|орех|мёд|меда", re.I)


def food_trip(occ):
    """An occupation that is itself the getting of food — the hunt, the berries, fishing … — or a way out (a trek, a
    scouting) whose words name food (08.11 «Брод» №71: «Охота не идёт, пока сытость ниже 30», «в поход с пустым животом
    тело не идёт» — the hungry stayed by the empty store; hunger leads to the food, it does not keep it home)."""
    what = (occ or {}).get("what")
    if what in FOOD_OCC:
        return True
    text = " ".join(str((occ or {}).get(k) or "") for k in ("arg", "why"))
    return what in FAR_KEYS and bool(FOOD_WORDS_RX.search(text))


def _trip_hunger(ctx, occ=None):
    """On the way out, starving with nothing to eat on it: the scouting or the trek goes no farther (words), else None.
    A way out for food goes on (food_trip)."""
    import villagewatch
    if occ is not None and food_trip(occ):
        return None
    b = ctx.body() or {}
    frac = villagewatch.sat_share(b)
    if frac is None or frac >= villagewatch.TRIP_STARVING or any(villagewatch.food_count(b)):
        return None
    return ("голод: сытости %d %%, еды с собой нет — дальше не иду. Поесть: назад к своим и на склад, или поискать "
            "съедобное рядом (ягоды, грибы, коренья)" % int(round(frac * 100)))


def d_prospect(ctx, rt, occ):
    """«разведка руды»: the base scout's survey with a prospecting pick — chunk after chunk in rings from the village's
    centre, a probe station in each (its place, the stores for room in the bag: the code's), the readings in the mine
    ledger, tin and iron «Хорошая» or better on the village's board (prospector.occupation_deeds)."""
    why = _trip_hunger(ctx)
    if why:
        raise Cannot(why)
    import prospector
    yield from prospector.occupation_deeds(ctx, rt, occ, Cannot, Finished)


def d_explore(ctx, rt, occ):
    """Go out to see what lies that way: three looks about 60 m apart in a side (its word, else one of four), each a walk
    and a look round (scout); a hill or a cliff in the way — round it. It stays at the last one: whether to come back, go
    on or settle there is its own (20.10 lab: five in the wild found no trees about and «прогулка» only went round)."""
    at = _start_pos(ctx, occ)
    if not at:
        return
    hungry = _trip_hunger(ctx, occ)
    if hungry:
        raise Finished(hungry)
    det = occ.setdefault("detail", {})
    side = det.get("side") or side_of(occ) or random.choice(DIRS)
    det["side"] = side
    step = int(det.get("step") or 0)
    if _stuck_words(det):
        raise Finished("разведка на %s: %s" % (det.get("orig") or side, _stuck_words(det)))
    if det.get("walled"):
        raise Finished("на %s отсюда не пройти ни прямо, ни в обход: склоны и обрывы — другой стороной или по низу" % (
            det.get("orig") or side))
    if step >= 3:
        raise Finished("прошёл на %s шагов двести и осмотрелся" % (det.get("orig") or side))
    beware = _wild_refuse_ctx(ctx)
    if beware:
        raise Cannot("разведку на %s отложил(а): %s; вернусь к ней позже" % (det.get("orig") or side, beware))
    leg = _leg(ctx, det, 60)
    if leg is None and det.get("beast"):
        raise Cannot("разведку отложил(а): %s, и в обход тоже. Вернусь позже — с копьём и не в одиночку" % det["beast"])
    if leg is None:
        raise Finished("вокруг вода: со всех сторон море или озеро — пешком отсюда дальше не уйти")
    x, z = leg
    side = det["side"]
    walked, fail = _leg_hooks("step", side, end=[x, z])

    def done(r2, c2, msg):
        # What the look round saw goes onto the village's board, as the routine's scouting writes it (routine.scouted):
        # the reeds for a box, clay, water, stones — not walked for and forgotten (24.11 «Тест-100» e15: «разведка север»
        # four times for reeds, «прошёл … и осмотрелся», no find on any of the ten boards)
        try:
            _routine().record_survey(c2, msg)
        except Exception:      # noqa: BLE001
            pass
        return walked(r2, c2, msg)
    yield _deed("occ-explore-%d-%s" % (step, side), "разведка на %s (ещё 60 м)" % side, ["scout", "%d,%d" % (x, z)],
                done=done, fail=fail, fine=NO_WAY)


TREK_LEG, TREK_LEGS = 120, 6        # a trek: legs of 120 m, at most six (720 m) in one occupation
# What one may seek in a new place: its word, the words of the soul's reason that mean it, and the survey's count of it.
SEEK = (("лес", r"лес|дерев|дров|брёвн|бревн|рощ|руб", "trees", 6),
        ("вода", r"вод|рек|озер|ручь|ручей|рыб|пруд|пить", "water", 20),
        ("ягоды", r"ягод|куст|клюкв|малин|черник|голубик", "bushes", 2),
        ("трава", r"трав|сено|солом", "grass", 30),
        ("глина", r"глин|гончар|горш", "clay", 5),
        ("грибы", r"гриб", "mushrooms", 2),
        ("еда", r"\bед[аыуе]\b|пищ|голод|прокорм|съестн|дичь|дичи", "food", 3),
        # what the survey counts besides (16.11 «Проба» e173: Василиса's «поход восток 'торф'» sought «лес, вода» — no word for
        # peat — and stopped at the first wood «тут есть то, что искала»; she told the elder «торфа нигде нет»)
        ("торф", r"торф", "peat", 3),
        ("тростник", r"тростн|камыш|рогоз|папирус", "reeds", 3),
        ("песок", r"песок|песк", "sand", 5),
        ("гравий", r"грави", "gravel", 3),
        ("камень", r"скал|камен|камн|валун|булыж", "rock", 3),
        ("кремень", r"кремн|кремен", "flint", 1))
# A material named is what the trek is for: «торф, влажное место у воды» stops where the peat is, not at any water.
SEEK_MATERIAL = ("глина", "торф", "тростник", "песок", "гравий", "камень", "кремень")
WOOD_RU = {"pine": "сосна", "larch": "лиственница", "birch": "берёза", "oak": "дуб", "maple": "клён", "acacia": "акация",
           "kapok": "капок", "baldcypress": "кипарис", "aspen": "осина", "walnut": "орех", "redwood": "секвойя",
           "ebony": "эбен", "purpleheart": "пурпурное дерево", "crimsonking": "багряник"}


def survey_counts(msg):
    """The survey's answer (Survey.cs) as counts: trees and their kinds, water, bushes, grass, clay, mushrooms, food."""
    s = str(msg or "")

    def num(label):
        m = re.search(re.escape(label) + r":\s*(\d+)", s)
        return int(m.group(1)) if m else 0

    def top(label):
        m = re.search(re.escape(label) + r":\s*([^;]*)", s)
        if not m or m.group(1).strip().startswith("none"):
            return {}
        return {k: int(v) for k, v in re.findall(r"([a-z]+) (\d+)", m.group(1))}
    trees = top("trees (trunks)")
    c = {"trees": sum(trees.values()), "kinds": trees, "water": num("water"), "bushes": num("berry bushes"),
         "grass": num("tall grass (dry grass, thatch)"), "clay": sum(top("clay near the surface").values()),
         "mushrooms": num("mushrooms"), "crops": num("wild crops"), "fruit": num("fruit trees"),
         "peat": num("peat"), "reeds": num("reeds (cattail, papyrus, tule)"), "sand": sum(top("sand").values()),
         "gravel": sum(top("gravel").values()),
         "rock": sum(top("bare rock (cliffs, outcrops)").values()) + sum(top("loose stones on the ground").values()),
         "flint": num("flint on the ground")}
    c["food"] = c["bushes"] + c["mushrooms"] + c["crops"] + c["fruit"]
    return c


def place_words(c, want=None):
    """What a place has, in a few words: «лес (лиственница, сосна), вода, ягодные кусты» — or «голо»."""
    out = []
    if c["trees"] >= 3:
        kinds = [WOOD_RU.get(k, k) for k, _ in sorted(c["kinds"].items(), key=lambda kv: -kv[1])[:2]]
        out.append(("лес" if c["trees"] >= 6 else "несколько деревьев") + (" (%s)" % ", ".join(kinds) if kinds else ""))
    if c["water"] >= 20:
        out.append("вода")
    if c["bushes"]:
        out.append("ягодные кусты")
    if c["mushrooms"]:
        out.append("грибы")
    if c["crops"] or c["fruit"]:
        out.append("дикие плоды")
    if c["grass"] >= 30:
        out.append("трава")
    if c["clay"] >= 5:
        out.append("глина")
    for key, word, n in (("peat", "торф", 3), ("reeds", "тростник", 3), ("sand", "песок", 5), ("gravel", "гравий", 3),
                         ("rock", "камень", 3), ("flint", "кремень", 1)):
        if word in (want or ()):            # (the materials only when sought: else every place reads «камень, кремень»)
            out.append(word if c.get(key, 0) >= n else "нет: " + word)
    has = [x for x in out if not x.startswith("нет: ")]
    lack = [x[5:] for x in out if x.startswith("нет: ")]
    return (", ".join(has) or "голо: ни леса, ни воды, ни ягод") + ("; %s — нет" % ", ".join(lack) if lack else "")


def seeking(occ):
    """What the trek seeks: the keys of SEEK its words name (the argument and the reason), else wood and water."""
    text = " ".join(str(occ.get(k) or "") for k in ("arg", "why")).lower().replace("ё", "е")
    want = [key for key, rx, _, _ in SEEK if re.search(rx.replace("ё", "е"), text)]
    material = [k for k in want if k in SEEK_MATERIAL]
    return material or want or ["лес", "вода"]


TREK_HOME = 0.40            # satiety share under which a trek with no food in the bag turns home (by its trail)
TRAIL_STEP = 20             # the trail keeps a point every this many metres the body got


def _sat(ctx):
    import villagewatch
    return villagewatch.sat_share(ctx.body() or {})


def _trail_note(ctx, rt, occ):
    """The body's place on the trek's trail (detail «trail»), when it got TRAIL_STEP from the last point."""
    here = ctx.pos()
    if not here or rt is None:
        return
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        tr = o.setdefault("detail", {}).setdefault("trail", [])
        if tr and math.dist([tr[-1][0], tr[-1][-1]], [here[0], here[-1]]) < TRAIL_STEP:
            return False
        tr.append([int(here[0]), int(round(here[1])), int(here[-1])])
        del tr[:-40]
    update(rt.data, rt.id, fn)


def _trek_home(ctx, rt, occ, det, at):
    """None — the trek goes on; True — it is home after turning back (the occupation ends); a Deed — the walk home by the
    trail, the points it came by in reverse, to where it set out."""
    import villagewatch
    if det.get("homeDone"):
        return True
    frac = _sat(ctx)
    b = ctx.body() or {}
    if frac is None or frac >= TREK_HOME or any(villagewatch.food_count(b)):
        return None
    # A trek for food goes on to the food; and home only when there is food at home (08.11 «Брод» №71)
    if food_trip(occ):
        return None
    try:
        import lifetree
        if not lifetree.store_food(ctx):
            return None
    except Exception:      # noqa: BLE001
        pass
    here = ctx.pos()
    if not here or math.dist([at[0], at[-1]], [here[0], here[-1]]) < 60:
        return True                         # near home already: the trek just ends
    points = [p for p in reversed(det.get("trail") or []) if math.dist([p[0], p[-1]], [here[0], here[-1]]) > 4]
    points.append([int(at[0]), int(round(at[1])), int(at[-1])])
    stamp = occ.get("started")

    def ended(r, c2, msg):
        def fn(o):
            if not running(o) or o.get("started") != stamp:
                return False
            o.setdefault("detail", {})["homeDone"] = True
        update(r.data, r.id, fn)
    return _deed("occ-trek-home", "голод %d %%, еды нет — домой своим следом (%d точек)" % (int(round(frac * 100)), len(points)),
                 ["goto", "path=" + json.dumps(points, separators=(",", ":"))], ok=r"arrived|reached|done",
                 done=ended, fail=ended)


def d_trek(ctx, rt, occ):
    """A trek to find a better place to live (20.10: «нпс должны уметь мигрировать и искать более подходящее
    место» — the five in the wild stood on bare hills): legs of 120 m in a side, a look round at each (scout → survey);
    it stops where what it seeks is (its words: лес, вода, ягоды…), else after 720 m. Where to go, whom to call along
    and whether to settle there is the soul's own."""
    at = _start_pos(ctx, occ)
    if not at:
        return
    hungry = _trip_hunger(ctx, occ)
    if hungry:
        raise Finished(hungry)
    det = occ.setdefault("detail", {})
    # Home by its own trail when the belly is getting empty far out (08.11 «Брод» №64: Тихомир 660 m west at 20 %, no food,
    # «no path» to the store — the way back over water and slopes was not the search's): under TREK_HOME with nothing to
    # eat, the legs walked back point by point, then the trek ends with the words why.
    home = _trek_home(ctx, rt, occ, det, at)
    if home is not None:
        if home is True:
            raise Finished("голод: сытости %d %% — повернул(а) домой своим следом и вернул(а)ся; поесть — склад, соседи"
                           % int(round(100 * (_sat(ctx) or 0))))
        yield home
        return
    _trail_note(ctx, rt, occ)
    want = det.get("want") or seeking(occ)
    det["want"] = want
    side = det.get("side") or side_of(occ) or random.choice(DIRS)
    det["side"] = side
    way = det.get("orig") or side
    if det.get("found"):
        raise Finished("нашлось место в %s на %s: %s. Тут есть то, что искал(а): %s. Оседать ли здесь, звать ли других — "
                       "решать тебе" % (det["found"]["far"], way, det["found"]["words"], ", ".join(want)))
    step = int(det.get("step") or 0)
    if _stuck_words(det):
        raise Finished("поход на %s: %s" % (way, _stuck_words(det)))
    if step >= TREK_LEGS:
        seen = "; ".join(det.get("seen") or []) or "ничего"
        here = ctx.pos()
        went = round(math.dist([at[0], at[-1]], [here[0], here[-1]]), -1) if here else 0
        # How far it really got, not the legs tried (20.10 lab ab: Тимофей heard «семьсот шагов» standing at the foot of
        # one slope, and gave up on every side)
        if went < TREK_LEG:
            raise Finished("далеко уйти не вышло (отошёл(а) всего шагов на %d): %s. Тут крутые склоны — пешком не подняться, "
                           "можно обойти другой стороной или сложить ступени из блоков" % (went, seen))
        raise Finished("отошёл(а) шагов на %d на %s: %s — места со всем, что искал(а) (%s), не нашлось" % (
            went, way, seen, ", ".join(want)))
    beware = _wild_refuse_ctx(ctx)
    if beware:
        raise Cannot("поход на %s отложил(а): %s; вернусь к нему позже" % (way, beware))
    leg = _leg(ctx, det, TREK_LEG)
    if leg is None and det.get("beast"):
        raise Cannot("поход отложил(а): %s, и в обход тоже. Вернусь позже — с копьём и не в одиночку" % det["beast"])
    if leg is None:
        raise Finished("вокруг вода: со всех сторон море или озеро — пешком дальше не уйти: %s" % (
            "; ".join(det.get("seen") or []) or "ничего"))
    x, z = leg
    side = det["side"]
    far = "%d м" % round(math.dist([at[0], at[-1]], [x, z]), -1)

    def looked(dt, msg, far=far):
        cnt = survey_counts(msg)
        got = [key for key, _, k, n in SEEK if key in want and cnt.get(k, 0) >= n]
        dt["seen"] = (dt.get("seen") or [])[-5:] + ["в %s — %s" % (far, place_words(cnt, want))]
        # all it named, or two of a longer list (20.10 lab: «корни, ягоды, грибы» — all three in one look is rare)
        if len(got) >= min(len(want), 2):
            dt["found"] = {"far": far, "words": place_words(cnt, want)}
    done, fail = _leg_hooks("step", side, seen="в %s" % far, on_done=looked, end=[x, z])
    yield _deed("occ-trek-%d-%s" % (step, side), "поход на %s (%s), ищу: %s" % (side, far, ", ".join(want)),
                ["scout", "%d,%d" % (x, z)], done=done, fail=fail, fine=NO_WAY)


def _whom(ctx, name):
    """(bot id or None, its name, its position now) of a resident or a player online by the name (or its start)."""
    n = (name or "").strip().lower()
    if not n:
        return None
    for bid, e in ctx.entries.items():
        nm = (e.get("name") or "").lower()
        if bid != ctx.id and nm and (nm == n or nm.startswith(n) or n.startswith(nm.split()[0])):
            return bid, e.get("name"), ctx.pos(bid)
    for p in ctx.state().get("players") or []:
        nm = str(p.get("name") or "")
        if nm.lower() == n or nm.lower().startswith(n):
            return None, nm, p.get("pos")
    return None


def goal_arg(occ):
    """(tree id, n) of the occupation «цель»: its arg «id*N» (a word of two with «_»: сухая_трава*3)."""
    tid, _, n = str(occ.get("arg") or "").partition("*")
    try:
        k = max(1, int(n or 1))
    except ValueError:
        k = 1
    return tid.replace("_", " ").strip(), k


def d_goal(ctx, rt, occ):
    """A tree of skills as an occupation (skilltree.py, Пакет Е; the soul's `хочу <цель> [N] да`): its nearest leaf now,
    one at a time; nothing it can do from here — it ends with what is missing, in words."""
    import skilltree
    tid, n = goal_arg(occ)
    any_ = False
    first = (occ.get("detail") or {}).get("first") or {}
    if first.get("tid") and not first.get("done"):
        # Food first (skilltree.chain_check: the chain is longer than the belly and the bag): its deeds before the goal's;
        # there, or none to be had from here any more — the goal itself.
        if skilltree.have(ctx, first["tid"]) < int(first.get("n") or 1):
            for d in skilltree.run(ctx, rt, first["tid"], int(first.get("n") or 1)):
                any_ = True
                yield d
        if not any_:
            stamp = occ.get("started")
            update(rt.data, rt.id, lambda o: o["detail"]["first"].__setitem__("done", True)
                   if running(o) and o.get("started") == stamp and (o.get("detail") or {}).get("first") else False)
    to = (occ.get("detail") or {}).get("to")
    if to and not any_:
        import goalstore
        yield from goalstore.run(ctx, rt, tid, n, to, Finished, Cannot)
        return
    for d in skilltree.run(ctx, rt, tid, n):
        any_ = True
        yield d
    if not any_:
        p = skilltree.ready(ctx, tid, n, rt)
        if p["done"]:
            raise Finished(p["words"])
        raise Cannot(p["words"])


def errand_guard(data, bot, code, n=None, verb="drop"):
    """Why a drop, give or putaway of what a player gave for an errand («посади корни») is refused (words), else None
    (errandhold.py, 16.11 «Проба» Путята: PlayerE's 63 cattail roots «to plant by the village» were roasted and eaten). The
    errand done or refused (`проверь вещи снять`), the TTL out, or force=true — it may go."""
    try:
        import errandhold
        code = str(code or "").lstrip("=").split(":")[-1]
        row = errandhold.holder(data, bot, code) if code else None
        if row is None or not errandhold.holds(data, bot, [code]):
            return None
    except Exception:      # noqa: BLE001 — no judging
        return None
    how = {"give": "не отдавай", "putaway": "не убираю на склад"}.get(verb, "не бросай")
    return ("%s — %s: сделай это поручение (посади), а не хочешь браться — скажи игроку прямо и `проверь вещи снять`; "
            "%s всё же — %s … force=true" % (code, errandhold.line(row), how,
                                              {"give": "отдать", "putaway": "убрать"}.get(verb, "бросить")))


def drop_guard(data, bot, code, n=None, verb="drop"):
    """A soul's `drop` of what its goal in hand needs («цель», «погреб»): why not (words), else None (25.10 Железный Брод:
    Забава at «медная кирка» threw out 11 dry grass and her firewood for room, then asked the neighbours for dry grass
    for the kiln). Beyond the need it may go."""
    why = errand_guard(data, bot, code, n, verb)
    if why:
        return why
    if not soul_on(data, bot):
        return None
    occ = load(data, bot)
    if not running(occ) or occ.get("what") not in ("цель", "погреб"):
        return None
    import ctl
    import routine
    import skilltree
    tid, k = goal_arg(_cellar_goal(occ) if occ.get("what") == "погреб" else occ)
    own = skilltree._tree_rx(tid)
    c = str(code or "").lstrip("=").split(":")[-1]
    if own and c and re.search(own, c):
        # What the goal makes (16.11 «Проба»: Ярополк gave the elder's cobblestones away mid-goal): it stays till the goal ends
        # (into its store, when it has one)
        to = (occ.get("detail") or {}).get("to")
        where = " — его место: %s" % __import__("goalstore").words(to) if to else ""
        return ("%s — то, что делает цель «%s» ×%d%s; не %s до её конца (всё же — … force=true)" % (
            c, tid, k, where, {"give": "отдавай", "putaway": "убирай"}.get(verb, "бросай")))
    ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    hit = skilltree.keep_for(ctx, tid, k, code)
    if not hit:
        return None
    nid, need, title = hit
    have = skilltree.have(ctx, nid)
    gone = have if n in (None, "", 0) else int(_num(n, have))
    if have - gone >= need:
        return None
    if verb == "give":
        # (08.11 «Брод» №68: Велимир's agent gave Тихомир 8 firewood while his «железная руда» gathered 24 for a pit)
        return ("%s нужно для цели «%s» (%s ×%d, есть %d) — не отдавай: отдай сверх нужды цели (%d) или то, что цели не "
                "нужно (отдать всё же — give … force=true)" % (title, tid, title, need, have, max(0, have - need)))
    return ("%s нужно для цели «%s» (%s ×%d, есть %d) — не бросай: место в сумке — на склад (storeall), склады полны — "
            "занятие короб; брось то, что цели не нужно (бросить всё же — drop … force=true)" % (title, tid, title, need, have))


def goal_holds(data, bot, codes, ctx=None):
    """{code: how many the running goal («цель», «погреб») holds of it} for the codes of the bag — what its trees still
    take; the rest of a stack may go (26.10 Железный Брод: Забава's `storeall` took away the 20 nuggets her «медная кирка»
    had just taken out of the basket). The elder's goal (running, or paused by a rest) holds one of each tool it works
    with as well (elder_tools, 31.10 Железный Брод №23); its own begun building — what that still takes, whatever the
    occupation now (build_holds)."""
    out = _goal_holds(data, bot, codes, ctx)
    for code, n in build_holds(data, bot, codes, ctx).items():
        out[code] = max(out.get(code, 0), n)
    try:                # what a player gave for an errand («посади корни»): kept for it (errandhold.py, 16.11 «Проба» Путята)
        import errandhold
        for code, n in errandhold.holds(data, bot, codes).items():
            out[code] = max(out.get(code, 0), n)
    except Exception:      # noqa: BLE001 — a record unread: nothing held by it
        pass
    return out


class _WithRt:
    """A Ctx with the resident's routine notes read from brain/routine.json (a handle's Ctx has none of its buildings)."""

    def __init__(self, ctx, st):
        self._ctx = ctx
        self.rt = type("Notes", (), {"st": st, "flag": lambda self, k, d=None: (st.get("flags") or {}).get(k, d)})()

    def __getattr__(self, k):
        return getattr(self._ctx, k)


def _cellar_holds(ctx, codes):
    """{code: n} the resident's own cellar lining still takes of the bag's codes (routine.cellar_need), {} without one."""
    try:
        import routine
        need = routine.cellar_need(ctx)
        out = {}
        for code in codes:
            c = str(code).split(":")[-1]
            n = min(int(need.get(routine.norm(c), 0)), ctx.count(r"^%s$" % re.escape(c)))
            if n > 0:
                out[code] = n
        return out
    except Exception:      # noqa: BLE001 — a view unread: nothing held by it, as before
        return {}


def build_holds(data, bot, codes, ctx=None):
    """{code: n} the resident's own begun building still takes of the bag's codes (routine.building_keeps: its plan's
    pieces, their makings — a thatch roof's bales and their grass): not given away, put away or dropped for room, whatever
    the occupation now (01.11 Железный Брод №27: Будимир's «стройка» stopped short of the roof, and «медная лопата»'s room in
    the bag gave its 2 bales to a neighbour). {} without one."""
    st = getattr(getattr(ctx, "rt", None), "st", None)
    if not isinstance(st, dict) or not (st.get("huts") or st.get("hut")):
        st = _read(os.path.join(data, "claudebots", str(int(bot)), "brain", "routine.json"))
        if ctx is None:
            import ctl
            import routine
            ctx = routine.Ctx(data, int(bot), ctl.bots_list())
        if not any(not r.get("complete") and r.get("plan") for r in (st.get("huts") or {}).values()) and not st.get("hut"):
            # No building begun: the cellar's lining may still hold what it works with (routine.cellar_need)
            return _cellar_holds(ctx, codes)
        ctx = _WithRt(ctx, st)
    out = {}
    try:
        import routine
        for code in codes:
            c = str(code).split(":")[-1]
            n = min(routine.building_keeps(ctx, c), ctx.count(r"^%s$" % re.escape(c)))
            if n > 0:
                out[code] = n
    except Exception:      # noqa: BLE001 — a plan unread: nothing held by it, as before
        return {}
    return out


def _goal_holds(data, bot, codes, ctx=None):
    occ = load(data, bot)
    g = elder_goal(occ)
    goal = occ if running(occ) and occ.get("what") in ("цель", "погреб") else \
        g if g is not None and g.get("what") in ("цель", "погреб") else None
    if goal is None and running(occ) and occ.get("what") == "короб" and (occ.get("detail") or {}).get("box") == "vessel":
        goal = dict(occ, what="цель", arg="сосуд*1")    # (the box's vessel: its clay, the raw one — not shed, laid or given)
    if goal is None and g is None:
        return {}
    import routine
    if ctx is None:
        import ctl
        ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    out, left = {}, {}
    if g is not None:
        for rx, _words in elder_tools(ctx, g):
            code = next((c for c in codes if c not in out and re.search(rx, str(c).split(":")[-1])
                         and ctx.count(r"^%s$" % re.escape(str(c).split(":")[-1])) > 0), None)
            if code is not None and not any(re.search(rx, str(c).split(":")[-1]) for c in out):
                out[code] = 1
    if goal is None:
        return out
    import skilltree
    tid, k = goal_arg(_cellar_goal(goal) if goal.get("what") == "погреб" else goal)
    # What the goal makes is held too, up to its count (16.11 «Проба»: Ярополк's «булыжник ×100» for the elder — the room in
    # his bag gave the 46 cobblestones he had just made to Марфа, «цели не нужно»; keep_for holds only what goes into it).
    own = skilltree._tree_rx(tid)
    if own:
        left_own = int(k or 1)
        for code in codes:
            c = str(code).split(":")[-1]
            if code in out or left_own <= 0 or not re.search(own, c):
                continue
            n = min(left_own, ctx.count(r"^%s$" % re.escape(c)))
            if n > 0:
                out[code] = n
                left_own -= n
    for code in codes:
        if code in out:
            continue
        hit = skilltree.keep_for(ctx, tid, k, code)
        if not hit:
            continue
        nid, need, _title = hit
        left.setdefault(nid, need)
        n = min(left[nid], ctx.count(r"^%s$" % re.escape(str(code).split(":")[-1])))
        if n > 0:
            out[code] = n
            left[nid] -= n
    return out


def putaway_guard(data, bot, code, n=None):
    """A soul's `putaway` of what its goal in hand still takes: why not (words), else None — as drop_guard."""
    why = errand_guard(data, bot, code, n, "putaway")
    if why:
        return why
    if not soul_on(data, bot) or not code:
        return None
    occ = load(data, bot)
    goal = running(occ) and occ.get("what") in ("цель", "погреб")
    import ctl
    import routine
    ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    code = str(code).lstrip("=")
    # With no goal in hand the routine's own begun job still holds what it took for it (the cellar's lining: build_holds;
    # 15.11 «Проба» Путята's agent stored the clay and bricks the lining had just fetched, every few seconds)
    held = goal_holds(data, bot, [code], ctx) if goal else build_holds(data, bot, [code], ctx)
    if not held:
        return None
    have = ctx.count(r"^%s$" % re.escape(code))
    gone = have if n in (None, "", 0) else int(_num(n, have))
    if have - gone >= held[code]:
        return None
    return ("%s ×%d %s — не убираю на склад; место в сумке — `хочу место в сумке`: "
            "лишнее, что делу не нужно; убрать всё же — putaway … force=true"
            % (code, held[code], "держит цель «%s» (её следующие шаги)" % goal_arg(occ)[0] if goal
               else "нужно делу, что ты начал (стройка, погреб): его следующие шаги"))


# ---- what the elder's goal works with is not given away (31.10 Железный Брод №23) ----
# Тихомир's «касситерит ×12» (от=староста) had reached granite at y 74 when his agent, «сверяя, чьё по записи», gave the
# copper pickaxe to Мирослав, who had cast it (`give player=Мирослав list=pickaxe-copper:1` → done); 8 s later the goal
# ended «нужна кирка медная или лучше». An order of the agent (give, drop, store, putaway) that takes out of the body's bag
# or hands the last tool the elder's goal works with, or what its tree still takes, is refused in words as its stop is
# (№18); the rest of the same order goes.

def elder_tools(ctx, g):
    """[(rx of the codes, words)] the tools the elder's goal works with at hand: the pickaxe strong enough for its ore and
    the prospecting pick of the deep mine (oredeep: the stair's node probes), the pickaxe of a vein, the prospecting pick
    and a spade or pick of the survey."""
    what = g.get("what")
    tid = goal_arg(g)[0] if what == "цель" else None
    out = []
    try:
        import oredeep
        for grp in oredeep.GROUPS.values():
            if tid == grp.get("tree"):
                out += [(oredeep.pick_rx(grp["tier"]), "кирка %s" % grp.get("pick", "")),
                        (r"^prospectingpick-", "щуп")]
    except Exception:      # noqa: BLE001
        pass
    if tid == "медная руда":
        out.append((r"^pickaxe-", "кирка"))
    if what == "разведка руды":
        out += [(r"^prospectingpick-", "щуп"), (r"^(shovel|pickaxe)-", "лопата или кирка")]
    return out


def _gone(n, have):
    if n in (None, "", 0, "all", "все", "всё"):
        return have
    return min(have, int(_num(n, have)))


def elder_keep(data, bot, items, ctx=None):
    """{code: why} of items [(code, n or None)] an order of the resident's own would take out of its bag or hands and the
    elder's goal (running, or paused by a rest) needs: the last tool it works with (elder_tools), or what its tree still
    takes below what it needs (skilltree.keep_for). {} with no elder's goal."""
    if not soul_on(data, bot):
        return {}
    g = elder_goal(load(data, bot))
    if g is None:
        return {}
    import routine
    if ctx is None:
        import ctl
        ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    bag = [(str(c or ""), int(_num(n, 1))) for c, n in ctx.bag()]
    tools = elder_tools(ctx, g)
    tree = goal_arg(_cellar_goal(g) if g.get("what") == "погреб" else g) if g.get("what") in ("цель", "погреб") else None
    out = {}
    for code, n in items:
        c = str(code or "").split(":")[-1].lstrip("=").strip()
        mine = [(bc, bn) for bc, bn in bag if c and bc.startswith(c)]
        if not mine:
            continue
        for rx, words in tools:
            hit = sum(bn for bc, bn in mine if re.search(rx, bc))
            if hit and sum(bn for bc, bn in bag if re.search(rx, bc)) - _gone(n, hit) < 1:
                out[code] = "%s — единственный такой инструмент в сумке, без него цель не идёт" % words
                break
        if code in out:
            continue
        # What its begun building still takes — the elder's «стройка» has no tree, its materials are the building's
        # (01.11 Железный Брод №30: Будимир's 19 bales of the hut's thatch went to Тихомир)
        built = build_holds(data, bot, [bc for bc, _bn in mine], ctx)
        # by the code, all its stacks together (14.11 валундрагм: Ярополк's sticks in two stacks, 4 and 64 — «держать 68,
        # есть 4» read off the first)
        sums = {}
        for bc, bn in mine:
            sums[bc] = sums.get(bc, 0) + bn
        for bc, bn in sums.items():
            if built.get(bc) and bn - _gone(n, bn) < built[bc]:
                out[code] = "%s нужно начатой постройке (держать %d, есть %d)" % (bc, built[bc], bn)
                break
        if code in out or tree is None:
            continue
        import skilltree
        for bc, bn in mine:
            hit = skilltree.keep_for(ctx, tree[0], tree[1], bc)
            if not hit:
                continue
            nid, need, title = hit
            have = skilltree.have(ctx, nid)
            if have - _gone(n, bn) < need:
                out[code] = "%s нужно на её шаги (%s ×%d, есть %d)" % (title, title, need, have)
                break
    return out


def elder_words(g, whys):
    return ("это нужно цели «%s» (поставил(а) %s): %s. Снять цель — цель отказ '<почему>' (уходит %s)"
            % (goal_words(g), g.get("by"), "; ".join(whys), _to(g.get("by"))))


# Hunger before the agent's own orders (01.11 Железный Брод №34: Будимир at 437 → 257, the body twice on its way to the
# store's food — «еда со склада», «взять еду со склада» — «replaced by order» of his agent's walks for reeds and roots).
# While it is hungry and the body goes for its food, an order that takes the body elsewhere waits: words instead; to eat,
# to talk, to look, to put away or hand over goes as before, and so does one with срочно=да.
HUNGRY_LET = {"eat", "getfood", "take", "cook", "roast", "meal", "forage", "drop", "putaway", "store", "storeall",
              "give", "pickup", "see", "find", "look", "emote", "hear", "status", "bag", "inv", "inventory", "say",
              "tell", "equip", "hold"}


def hunger_order(data, bot, order):
    """Words why the agent's own order waits — the body is hungry (under lifetree.SAT_FEED) and on its way to food (the
    routine's job is one of the tree's food deeds) — or None: it goes."""
    verb = str((order or {}).get("do") or "").lower()
    if not verb or verb in HUNGRY_LET or str(order.pop("срочно", "") or "").strip(" '\"").lower() in YES_WORDS:
        return None
    try:                                    # (the agent feeds it, 12.11: no body's way to food to wait for — eating.py)
        import eating
        if not eating.autopilot_eats(data, bot):
            return None
    except Exception:      # noqa: BLE001
        pass
    import lifetree
    body = _read(os.path.join(data, "claudebots", str(int(bot)), "state.json")).get("bot") or {}
    f = lifetree.share(body)
    if f is None or f >= lifetree.SAT_FEED:
        return None
    job = routine_job(data, bot)
    label = str(job.get("label") or "")
    if not job.get("id") or not (str(job.get("key") or "") in lifetree.FEED_KEYS or lifetree.FEED_RX.search(label)):
        return None
    return ("голод %d %% — тело идёт за едой («%s»): сначала поест, потом этот приказ (%s). Срочно — тот же приказ с "
            "срочно=да" % (int(f * 100), label[:80], verb))


def elder_order(data, bot, order):
    """For ctl.py, the resident's own give / drop / store / putaway: (the order to send or None, words or ""). What the
    elder's goal needs (elder_keep) is taken out of it — a «what» of it refuses the order, a «list» goes without it."""
    if order.get("do") not in ("give", "drop", "store", "putaway"):
        return order, ""
    parts = []
    if isinstance(order.get("list"), str) and order["list"].strip():
        for p in order["list"].split(","):
            code, _, n = p.strip().partition(":")
            if code:
                parts.append((p.strip(), code, n or None))
    elif isinstance(order.get("what"), str) and order["what"].strip():
        parts.append((None, order["what"], order.get("n")))
    if not parts:
        return order, ""
    held = elder_keep(data, bot, [(code, n) for _p, code, n in parts])
    if not held:
        return order, ""
    g = elder_goal(load(data, bot)) or {}
    whys = ["%s — %s" % (code, held[code]) for _p, code, _n in parts if code in held]
    rest = [p for p, code, _n in parts if code not in held]
    if parts[0][0] is None or not rest:
        return None, elder_words(g, whys)
    return dict(order, list=",".join(rest)), "оставлено в сумке: " + elder_words(g, whys) + ". Остальное — в приказе"


def w_goal(ctx, rt, occ):
    """Asked a neighbour for a thing of it (skilltree «у соседа») and nothing else to do meanwhile: waits for the answer
    (25.10 Железный Брод: no store, the flints in the neighbours' bags)."""
    import skilltree
    if not skilltree.waiting(ctx):
        return False
    tid, n = goal_arg(occ)
    return next(iter(skilltree.run(ctx, rt, tid, n)), None) is None


def goal_enough(ctx, rt, occ):
    import skilltree
    tid, n = goal_arg(occ)
    to = (occ.get("detail") or {}).get("to")
    if to:
        import goalstore
        return goalstore.enough(ctx, tid, n, to)
    return skilltree.ready(ctx, tid, n, rt)["words"] if skilltree.have(ctx, tid) >= n else None


def d_visit(ctx, rt, occ):
    det = occ.get("detail") or {}
    if det.get("rested"):
        raise Finished("побыл в гостях у %s" % det.get("whom", occ.get("arg")))
    who = _whom(ctx, occ.get("arg"))
    if not who:
        raise Cannot("не знаю, кто такой «%s»" % (occ.get("arg") or ""))
    bid, name, there = who
    if not there:
        raise Cannot("%s сейчас нет в мире" % name)
    det["whom"] = name
    here = ctx.pos()
    far = math.dist([here[0], here[-1]], [there[0], there[-1]]) if here else 0
    if far > 5:
        argv = (["travel", "%d,%d" % (there[0], there[-1])] if far > 60 else
                ["goto", "x=%d" % there[0], "z=%d" % there[-1], "near=3"])
        yield _deed("occ-visit-go", "в гости: к %s" % name, argv, ok=r".")
        return
    yield _deed("occ-visit-sit", "в гостях: побыть рядом с %s" % name,
                ["rest", "x=%d" % there[0], "z=%d" % there[-1], "r=3", "hours=%g" % _hours(occ)], night=True,
                done=_mark("rested"))


def _mark(key, value=True):
    """A deed's hook that marks its occupation's progress (detail[key]), for the next look."""
    def hook(r, c, msg):
        def fn(occ):
            if not running(occ):
                return False
            occ.setdefault("detail", {})[key] = value
        update(r.data, r.id, fn)
    return hook
