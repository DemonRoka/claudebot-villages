"""Part of macros.py (stage Д4, 28.11): travel and routes, going, woodcutting, cellars and stores, crocks, new stores, moving boxes.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


TRAVEL_FROM = 45        # go farther than this: in hops (travel), not one goto
METRO_FROM = 600        # farther than this the translocators are looked at (metro.py): walks and translocators
METRO_GAIN = 0.6        # … and taken when the way by them costs less than this part of the walk
HOPS_FROM = 300         # a walk of a trip longer than this goes in hops over the land; a shorter one is one order's walk
PORTAL_WALK = 80        # the portal order's own walk to its translocator (the station's way down): no longer; farther, hops first
                        # (21:57 its walk from the base's door to Центральная's in the cellar, 63 m, went through the doors)
DEEP_EXIT = 6           # coming out of a translocator this deep under the land: up to the land first, then hops over it


def hops(start, end):
    """Hops of up to 30 m from start to end round the known buildings, all but the last optional (s_travel's)."""
    import walking
    points = walking.waypoints(start, end, walking.load_buildings(ctl.data_path()))
    steps = round_ridge(start, end, [dict(do="goto", **point) for point in points])
    for st in steps[:-1]:
        st["optional"] = True
    return steps


def metro_trip(here, p, events=None):
    """The way to a far place by the translocators that work (19.10: «дальний иди туда должен уметь
    пользоваться включёнными телепортами»): the steps of a chain and the trip in words, or None when walking is as good
    (no translocator on the way, or not worth it under METRO_FROM). A translocator that did not send this body
    metro.STUCK_TRIES times running lately (events: the body's events file) is gone round, else the trip refused with why
    (25.10 e481: four orders of 40 s in a row in Центральная's, by the vein's plan and by travel)."""
    import metro
    try:
        legs = metro.plan(ctl.data_path(), here, p)
    except ValueError:
        return None
    if not any("portal" in leg for leg in legs):
        return None
    try:
        events = events or ctl.bot_path("events")
    except (SystemExit, Exception):     # noqa: BLE001 — no bot to read: no count
        events = None
    stuck = [(leg, n) for leg in legs if "portal" in leg
             for n in [metro.portal_fails(events, leg["portal"]) if events else 0] if n >= metro.STUCK_TRIES]
    if stuck:
        try:
            other = metro.plan(ctl.data_path(), here, p, skip=[leg["portal"] for leg, _n in stuck])
        except ValueError:
            other = None
        if not other or not any("portal" in leg for leg in other):
            leg, n = stuck[0]
            raise Fail("%s (%s) не перенёс меня %d раз подряд за последние %d мин: стоял в нём, а он не переносит (не связан, "
                       "сломан или сервер тормозит). Снова в него не встаю, другого пути телепортами нет: скажи смотрителю "
                       "(смотритель '…') или игроку, что телепорт не работает; пока — дело там, где стоишь" % (
                           metro.describe(ctl.data_path(), [leg]), " ".join(str(int(v)) for v in leg["portal"]), n,
                           metro.STUCK_WINDOW // 60))
        legs = other
    cost, at = 0.0, here
    for leg in legs:
        nxt = leg.get("portal") or leg.get("walk")
        cost += dist(at, nxt) + (metro.PORTAL_COST if "portal" in leg else 0)
        at = leg.get("to") or nxt
    if cost > METRO_GAIN * dist(here, p) and dist(here, p) <= 1500:
        return None                                 # walking is about as good: no detour to a translocator
    def up_from_deep(toward):
        # Out of a translocator deep under the land, up to it toward where the walk goes, as unstuck walks out (21.10
        # e431: out of Ледовая's at y 37 the hops along a straight line found no way up, «307 places looked over»; unstuck
        # from the same place came out 85 m off, its way up only one side).
        return {"do": "unstuck", "toward": [round(toward[0]), round(toward[-1])], "optional": True}

    steps, at, in_station, deep = [], here, False, False
    for leg in legs:
        # Hops (by x,z: the land's surface) only for a long walk over the land; a short one — the station's corridors
        # down to a translocator, the way up from one deep under the land — is the walk of the order itself, with its
        # height (19.10 sandbox: the portal order's own walk went through the base's cellars and doors to the next one,
        # and a goto from Ледовая at y 37 came up to the Бор's centre).
        if "portal" in leg:
            tl = leg["portal"]
            # From the land (not out of another translocator of the station) on foot to the station first: the order's
            # own walk only the last PORTAL_WALK of it (21.10 e431: Клод 298 m from Ледовая's after the restart — under
            # HOPS_FROM, so the chain was «portal» alone and its walk of 298 m and 78 down had none; from 36 m it found
            # the way down, 148 cells).
            if dist(at, tl) > (HOPS_FROM if in_station else PORTAL_WALK):
                steps += ([up_from_deep(tl)] if deep else []) + [dict(s, optional=True) for s in hops(at, tl)][:-1]
            steps.append({"do": "portal", "x": tl[0] + 0.5, "y": tl[1], "z": tl[2] + 0.5, "timeout": 40})
            at, in_station, deep = leg["to"], True, leg.get("outDepth", 0) >= DEEP_EXIT
        else:
            goal = leg["walk"]
            last = {"do": "goto", "x": goal[0], "z": goal[-1], "near": 1.5}
            if len(goal) == 3:
                last["y"] = goal[1]
            if dist(at, goal) > HOPS_FROM:
                steps += ([up_from_deep(goal)] if deep else []) + hops(at, goal)[:-1]
            steps.append(last)
    if len(steps) > 40:
        raise Fail("путь через телепорты есть (%s), но слишком длинный для одной цепочки (%d шагов): иди частями — "
                   "сначала к первому телепорту" % (metro.describe(ctl.data_path(), legs), len(steps)))
    return steps, metro.describe(ctl.data_path(), legs)


def order_pos(order):
    """The container's place of a store/take order: pos=[x,y,z] (or "x,y,z"), else x= y= z=; None without one."""
    p = order.get("pos")
    if isinstance(p, str):
        try:
            p = [int(float(v)) for v in p.split(",")]
        except ValueError:
            p = None
    if isinstance(p, list) and len(p) >= 3:
        return [int(float(v)) for v in p[:3]]
    if all(isinstance(order.get(k), (int, float)) for k in ("x", "y", "z")):
        return [int(order["x"]), int(order["y"]), int(order["z"])]
    return None


def store_here(here, r=128):
    """("x y z", metres) of the nearest store with free places the census sees within r of here, or None."""
    try:
        import stocks
        best = None
        for a in stocks.census().get("areas") or []:
            for st in a.get("stores") or []:
                p = st.get("pos")
                if not p or int(st.get("free") or 0) <= 0 or st.get("kind") in stocks.NOT_STORES:
                    continue
                d = dist(p, here)
                if d <= r and (best is None or d < best[1]):
                    best = ("%d %d %d" % tuple(int(v) for v in p[:3]), d)
        return best
    except Exception:      # noqa: BLE001
        return None


def far_container(order):
    """A store or take at a container in another place (farther than METRO_FROM): the chain there by the translocators
    that work, the order itself at its end (25.10 e484: Клод at a mine by Узловая, «store pos=» the base's trunk 7.3 km
    off — the mod looked for a walk six times and said «too far for one walk», while seq «иду через телепорты» was there
    to take). None: near enough for the order's own walk. Fail: no translocator leads there and it is beyond a walk —
    said so, with this place's own store."""
    p, here = order_pos(order), bot_pos()
    if not p or not here or dist(p, here) <= METRO_FROM:
        return None
    try:
        trip = metro_trip(here, p)
    except Fail:
        trip = None
    if trip and len(trip[0]) < 40:
        steps, words_ = trip
        return chain(steps + [dict(order)], "%s через телепорты: %s" % (
            "на склад" if order.get("do") == "store" else "взять со склада", words_))
    if dist(p, here) <= FAR_STORE:
        return None
    import storeknow
    with storeknow.words(ctl.data_path(), me()["id"]):      # (room as it knows it)
        near = store_here(here)
    raise Fail("хранилище %s — в другом посёлке, %d м отсюда, и телепортов туда нет: дойти туда пешком одним приказом "
               "нельзя. %s" % (" ".join(map(str, p)), dist(p, here),
                               "Склад здесь с местом: %s (%d м) — store pos=%s." % (near[0], near[1], near[0].replace(" ", ","))
                               if near and order.get("do") == "store" else "Сначала дойди туда: go <посёлок> или travel x,z."))


RIDE_FROM = 60          # a travel this long takes a mount at hand (nearer: walked)
RIDE_STRETCH = 250      # metres a ride order goes at a time (its way looked for over the land as it goes)
RIDE_NEAR = 24          # the mount within this of the body, seen in the last two hours


def ride_mount(here):
    """A tame mount saddled and bridled that the residents saw by the body lately (mounts.py), its number; else None."""
    try:
        import mounts
        m = mounts.sync(ctl.data_path())
    except Exception:  # noqa: BLE001 — no memory: on foot
        return None
    for r in mounts.nearest(m, here, rideable=True):
        if r.get("rider") or not r.get("pos") or time.time() - float(r.get("seen", 0)) > 7200:
            continue
        if dist(here, [r["pos"][0], r["pos"][2]]) <= RIDE_NEAR:
            return str(r["id"])
    return None


TRAVEL_HUNGRY_FROM = 150     # a way this long away from its village, hungry with no food: not begun (villagewatch.py)


def travel_hunger(here, to, far, kv):
    """Why this long way should not begin (words), or None: under a quarter fed with nothing to eat on it, going 150 m
    and more away from its village's middle (23.10 lab «к железу»: Милава starved 300 m off). Toward home — goes; for
    food — `еда=да`."""
    if far < TRAVEL_HUNGRY_FROM or str(kv.get("еда", kv.get("food", ""))).lower() in ("да", "yes", "true", "1"):
        return None
    try:
        import village
        import villagewatch
        st = ctl.read_json(ctl.bot_path("state")) or {}
        why = villagewatch.travel_hunger(st.get("bot") or {}, "в дальний путь")
        if not why:
            return None
        board = village.load(ctl.data_path())
        v = village.village_of(board, village.place_of(board, ctl.bot_entry()["id"]))
        mid = (v or {}).get("center")
        if mid and dist(to, [mid[0], mid[-1]]) <= dist(here, [mid[0], mid[-1]]):
            return None                 # (homeward: that is where the food is)
        return why + " (идёшь за едой — travel … еда=да)"
    except Exception:      # noqa: BLE001
        return None


@skill("unstuck", "[toward=x,z] [tp=true]", "выбраться, когда отсюда нет пути; внизу у винтовой лестницы шахты деревни — сначала по ней наверх", "ходьба")
def s_unstuck(words, kv):
    # Down by a stair of the village's mines: up it first — the mod's own unstuck looks 12 m round and knows no stair
    # («Брод» №32, 01.11: Мирослав in a cave at 512099 70 513928, «walls or a drop all round», the village's stair 20 m off;
    # the elder lifted him out with tp=true). `spiral up` walks the cave to the step nearest its level; that failing, the
    # mod's unstuck as before (the chain's next step).
    raw = dict({"do": "unstuck"}, **kv)
    here = bot_pos()
    if kv.get("tp") or kv.get("toward") or not here:
        return raw
    # In the village's cellar: out by its doorway, the lid dug from inside and laid again behind (e245) — the mod's
    # unstuck takes the lid for something built and digs up through the roof instead. Then the mod's own look («not
    # stuck» when out: the routine's unstuck deed reads it).
    out = way_out_of_cellar(here)
    if out:
        return chain(out + [dict(raw, optional=True)], "выбраться из погреба: заслонку изнутри, наверх и закрыть за собой")
    try:
        import minespiral
        up, _mouth = minespiral.way_out(ctl.data_path(), me()["id"], here)
    except Exception:      # noqa: BLE001 — no mine record: as before
        up = None
    if not up:
        return raw
    return chain([dict(up, optional=True), raw], "выбраться: наверх по лестнице шахты у %d %d" % (up["at"][0], up["at"][2]))


@skill("travel", "x,z | x,y,z [верхом=нет]", "дойти перегонами до 30 м в обход известных построек, через записанный вход в дом; далеко — через телепорты; рядом ручной лось в седле — верхом", "ходьба")
def s_travel(words, kv):
    # A single goto of 100-300 blocks over these hills finds no path (11.10: Добрыня 230 m off could not reach the
    # village's store, «no path», and was lifted home as stuck): hops, each one's land asked for ahead.
    p, name = place(words, kv)
    if p is None:
        raise Fail("travel x,z")
    x, z = int(p[0]), int(p[-1])
    here = bot_pos() or [x, 0, z]
    far = dist(here, [x, z])
    hungry = travel_hunger(here, [x, z], far, kv)
    if hungry:
        raise Fail(hungry)
    if far > METRO_FROM and bot_pos():
        # Far: by the translocators that work, when they make the way shorter (metro.py — walks between them in hops).
        trip = metro_trip(here, [x, p[1], z] if len(p) == 3 else [x, z])
        if trip:
            steps, words_ = trip
            return chain(steps, "иду через телепорты к %d %d: %s" % (x, z, words_))
    if far > 1500:
        # The base and the village lie 7 km apart: no walk (11.10 Клод tried to walk to the village from his tunnel: 160
        # legs asked of the mod, «at most 40 steps in a chain») — and no translocator leads there either.
        raise Fail("до %d %d — %.1f км: пешком так далеко не ходят, а телепортов туда нет (в сети телепортов мира нет "
                   "станции ближе 900 м к цели). Связному — рейс (trip … потом courier market); остальным — попроси связного деревни, "
                   "если он есть (board), или договорись словами" % (x, z, far / 1000))
    # A tame mount saddled and bridled close by: on its back, three times the walk (22.10 eng-olen: «мои НПС могли
    # использовать моего… оленя во время дальних путешествий»). Stretches of 250 m; where it does not go the body gets down
    # and walks on, and the next stretch, the mount left behind, is walked (the ride order walks with no mount at hand).
    mount = None if str(kv.get("верхом", kv.get("ride", ""))).lower() in ("false", "нет", "0") else ride_mount(here)
    if mount and far >= RIDE_FROM and bot_pos():
        steps, at = [], here
        while dist(at, [x, z]) > RIDE_STRETCH * 1.2:
            f = RIDE_STRETCH / dist(at, [x, z])
            at = [at[0] + (x - at[0]) * f, 0, at[-1] + (z - at[-1]) * f]
            steps.append(dict(do="ride", act="to", mount=mount, x=round(at[0], 1), z=round(at[-1], 1), optional=True))
        last = dict(do="ride", act="to", mount=mount, x=x, z=z)
        if len(p) == 3:
            last["y"] = p[1]
        steps.append(last)
        return chain(steps, "еду верхом на №%s к %d %d" % (mount, x, z))
    import walking
    # Down in its own mine: up its stair first, the legs from the mouth («Брод» №28: from y 72 the first leg aimed under the
    # ground, no path, and the way out of the deep left a block on the stair's 4th step — minespiral.way_out).
    up, mouth = None, None
    if bot_pos():
        try:
            import minespiral
            up, mouth = minespiral.way_out(ctl.data_path(), me()["id"], here)
        except Exception:      # noqa: BLE001 — no mine record: the walk as before
            up, mouth = None, None
    start = mouth or here
    try:
        known = walking.load_buildings(ctl.data_path())
        points = walking.waypoints(start, p, known)
        room = SEQ_MAX - (1 if up else 0)
        if len(points) > room:
            # Far (1200 m and more): longer legs, so the whole walk goes in one chain of the mod and needs no second
            # order to go on (e133 follow-up); past FAR_LEG the first part only (first_stretch below).
            leg = min(FAR_LEG, walking.MAX_LEG * len(points) / (room - 2))
            points = walking.waypoints(start, p, known, leg=leg)
    except walking.RouteError as exc:
        raise Fail("travel: " + str(exc))
    steps = round_ridge(start, p, [dict(do="goto", **point) for point in points])
    load_ahead(steps)
    # A hop that does not come off (stuck on a corner, a fence, a ravine on the line) does not end the walk: the next hop
    # is walked from where the bot stands, only the last must arrive (12.10: Ждана's long walks broke at one hop of three).
    for st in steps[:-1]:
        st["optional"] = True
    if up:
        steps = [up] + steps                # (not optional: up the stair, or the legs from the mouth lead nowhere)
    steps, left = first_stretch(steps)
    if left:
        print("путь длинный: %d перегонов, тело берёт %d за раз — иду первой частью; дойду — тот же travel (или go) "
              "поведёт дальше" % (len(steps) + left, SEQ_MAX))
        return chain(steps, "иду перегонами к %d %d (первая часть: ещё %d перегонов потом)" % (x, z, left))
    return chain(steps, "иду перегонами к %d %d" % (x, z))


FAR_LEG = 48            # the longest leg of a far travel (30 m as a rule, walking.MAX_LEG; a single goto of 100 m and
                        # more over the hills finds no path, 11.10)


def first_stretch(steps):
    """(the walk's steps the mod takes in one chain, how many legs are left over): a walk of more than SEQ_MAX steps
    (1200 m and more in 30 m legs, a round of water on top) is cut to its first SEQ_MAX — the mod refuses the whole of a
    longer chain «at most 40 steps in a chain» and the body stands (15.11 «Проба» e133: Лука's 64-hop `go store`, ×8).
    The last step kept must arrive (not optional): a first part none of whose legs came off is a failure, not a «done»
    that sends the same walk again from the same place."""
    if len(steps) <= SEQ_MAX:
        return steps, 0
    head = list(steps[:SEQ_MAX])
    head[-1] = {k: v for k, v in head[-1].items() if k != "optional"}
    return head, len(steps) - SEQ_MAX


@skill("nearest", "<что> [r=]", "то же, что «где»: найти, как игрок, глазами отсюда", "осмотр", free=True)
def s_nearest(words, kv):
    # 10.11 осмотр команд №2: it was the mod's `find` — blocks by code through walls and earth, past the rule of 17.10
    # «боты видят как игрок» (19 calls on «Наш» in a month). Now the player's look of `где`.
    return s_where(words, kv)


@skill("board", "", "доска деревни коротко: кем себя считаю, нужды, склады, запасы", "деревня", free=True)
def s_board(words, kv):
    b = board()
    m = b["members"].get(str(me()["id"]), {})
    needs = [n for n in b["needs"] if not n.get("done")][-5:]
    print("кем себя считаю: %s%s; дом: %s; участок: %s" % (village.calling(m) or "не записано (calling '…')",
                                              "; занят: " + m["doing"] if m.get("doing") else "",
                                              " ".join(str(v) for v in m["home"]) if m.get("home") else "нет", m.get("plot") or "нет"))
    print("нужды: " + ("; ".join("%s. %s" % (n["id"], n["what"]) for n in needs) or "нет"))
    print("склады: " + ("; ".join("%s. %s у %s" % (s["id"], s.get("holds") or "разное", " ".join(str(v) for v in s["pos"])) for s in b.get("stores") or []) or "нет"))
    if b.get("targets"):
        print("копим: " + ", ".join("%s %s" % (k, t["n"]) for k, t in b["targets"].items()))
    st = b.get("style")
    if st:
        print("стиль: " + village.style_text(st)[:160])


@skill("people", "[деревня|база|все]", "кто где живёт: жители посёлков, их роли (что они делают) и чем заняты", "деревня", free=True)
def s_people(words, kv):
    # 13.10 Михаил пришёл в деревню с гвоздями и не знал, кто там делает сундуки: спрашивал Клода и Аве с базы.
    """Кто где живёт и чем занят: у кого спросить, кто что делает (например, сундуки)."""
    b = village.load(ctl.data_path())
    bots = {str(x.get("id")) for x in (ctl.read_json(os.path.join(ctl.data_path(), "claudebots", "bots.json")) or {}).get("bots") or []}
    mine = village.place_of(b, me()["id"])
    want = (words[0] if words else "").lower()
    out = []
    for vid, _pb in village._places(b):
        name = village.place_name(b, vid)
        if want.startswith("дерев") and vid is None or want.startswith("баз") and vid is not None:
            continue
        if want and not want.startswith(("все", "дерев", "баз")) and want not in name.lower():
            continue
        rows = []
        for k, m in sorted(village.residents(b, vid).items(), key=lambda kv: int(kv[0])):
            if k not in bots or not m.get("name"):
                continue
            s = m["name"] + (" — " + village.calling(m)[:160] if village.calling(m) else "")
            if m.get("doing"):
                s += "; занят: " + str(m["doing"])[:60]
            rows.append(s)
        if rows:
            out.append("%s%s: %s" % (name, " (моё место)" if vid == mine else "", "; ".join(rows)))
    print("\n".join(out) or "никого не нашёл")


@skill("places", "", "названные места для go/road: дом, склады, участки, центр", "ходьба", free=True)
def s_places(words, kv):
    b = board()
    m = b["members"].get(str(me()["id"]), {})
    out = []
    if m.get("home"):
        out.append("home " + " ".join(str(v) for v in m["home"]))
    for s in b.get("stores") or []:
        out.append("store %s (%s) %s" % (s["id"], s.get("holds") or "разное", " ".join(str(v) for v in s["pos"])))
    for p in b.get("plots") or []:
        out.append("plot %s (%s: %s)" % (p["id"], p.get("name"), p.get("purpose")))
    if b.get("center"):
        out.append("center (деревня «%s») %s" % (b["name"], " ".join(str(v) for v in b["center"])))
    print("; ".join(out) or "мест на доске нет")


# ---- ходьба ----

def named_route(words):
    """A route of routes.json called by its name or a word (телепорт, погреб, ферма…): to a place the game's search
    cannot find in one go (routes.py). Of those called so, the one passing nearest the bot, from its nearest point (12.10
    Клод stood in the cellar and the route sent him first up to the workshop's door: no path up the carved steps).
    (route, index) or None; a route only far from here — Fail."""
    if not words or isinstance(words[0], list):
        return None
    import routes
    here = bot_pos()
    for cand in (" ".join(str(w) for w in words), str(words[0])):
        r, k = routes.find(ctl.data_path(), cand, here)
        if r is not None:
            return r, k
        if isinstance(k, str) and "далеко" in k:
            # A distant named route may be joined through other recorded walks.
            if state().get("navigationNetwork") == 1:
                import journeys
                for candidate in routes.load(ctl.data_path()):
                    pts = routes.points_of(candidate)
                    if routes.matches(candidate, cand) and pts and not candidate.get("portal"):
                        if journeys.order(ctl.data_path(), pts[-1], here):
                            return candidate, 0
            raise Fail(k + " — отсюда этой дорогой не пройти")
    return None


@skill("go", "<место>", "дойти: home, store [N], plot [N], center, телепорт (записанный маршрут к нему), к игроку по имени, x,z (или x z); далеко — перегонами", "ходьба")
def s_go(words, kv):
    import routes
    import journeys
    rk = named_route(words)
    if rk:
        r, k = rk
        pts = routes.points_of(r)
        network = journeys.order(ctl.data_path(), pts[-1], bot_pos()) if pts and not r.get("portal") and state().get("navigationNetwork") == 1 else None
        if network:
            return chain([network], "иду по сети маршрутов: " + r["name"])
        # From its point nearest the bot; into the translocator's cell at the end, a few seconds in it (routes.steps).
        return chain(routes.steps(r, k), "иду: %s%s" % (r["name"], " (с точки %d)" % (k + 1) if k else ""))
    p, name = place(words, kv)
    if p is None:
        start({"do": "come", "player": name}, "иду к " + name)
        return
    here = bot_pos()
    if here and dist(p, here) > METRO_FROM:
        # Another place (the base from the village, the Бор): by the translocators that work, the walks between in hops
        # (19.10: «дальний иди туда должен уметь пользоваться включёнными телепортами»).
        trip = metro_trip(here, p)
        if trip:
            steps, words_ = trip
            return chain(steps, "иду через телепорты: %s (%s)" % (name, words_))
    if here and dist(p, here) > FAR_STORE:
        # No translocator to it, but within a walk: in hops (25.10 Железный Брод: Милава 1006 m off the village heard
        # «далеко, телепортов нет» and stood); farther — travel's own refusal (the courier, words).
        return s_travel([",".join(str(int(v)) for v in p)], kv)
    if here and dist(p, here) <= 3 and (len(p) < 3 or abs(p[1] - here[1]) <= 2):
        if not (state().get("bot") or {}).get("pos"):
            # bot_pos() fell back to the last known place (e211: «уже на месте, 1.9 м» while the scene said «тебя нет в мире»)
            raise Fail("меня нет в мире (последний раз у %s): идти некуда, пока тело не стоит на земле" % ctl.fmt_pos(here))
        # Already there: no walk, so no "arrived" to wake the brain again (it went home every 6 s, 10.10).
        print("уже на месте: %s (в %.1f м)" % (name, dist(p, here)))
        return
    o = {"do": "goto", "x": p[0], "z": p[-1], "near": 1.5}
    if len(p) == 3:
        o["y"] = p[1]
        network = journeys.order(ctl.data_path(), p, here, near=1.5) if here and state().get("navigationNetwork") == 1 else None
        if network:
            return chain([network], "иду по сети маршрутов: " + name)
        # A recorded route ending there and passing near: by it, then the last steps (the cellar, the portal hall).
        r, k = routes.to_place(ctl.data_path(), p, here) if here else (None, None)
        if r is not None:
            return chain(routes.steps(r, k) + [o], "иду: %s, по маршруту «%s»" % (name, r["name"]))
    if here and dist(p, here) > TRAVEL_FROM:
        # Far: in hops round the known buildings (travel), not one search of hundreds of blocks over the hills (12.10
        # Добрыня: «gohome от находки 70 не находит путь»).
        return s_travel([",".join(str(int(v)) for v in p)], kv)
    start(o, "иду: " + name)


def _no_rest():
    """Rest is off for everyone (mind.NEEDS_OFF, 12.11): no evening and no night to go home for (17.11 — night is work)."""
    try:
        import mind
        return mind.need_off(None, "rest")
    except Exception:      # noqa: BLE001
        return False


def _gohome_words():
    return "домой" if _no_rest() else "домой (вечером и ночью)"


@skill("gohome", "", _gohome_words(), "ходьба")
def s_gohome(words, kv):
    s_go(["home"], kv)


# ---- разговор ----

@skill("greet", "[игрок]", "помахать и поздороваться", "разговор")
def s_greet(words, kv):
    who = str(words[0]) if words else ""
    ctl.send({"do": "look", "player": who} if who else {"do": "emote", "what": "wave"})
    ctl.send({"do": "emote", "what": "wave", "say": ("Привет, %s!" % who) if who else "Привет!"})
    print("поздоровался")


@skill("thank", "[игрок]", "поблагодарить с поклоном", "разговор")
def s_thank(words, kv):
    who = str(words[0]) if words else ""
    ctl.send({"do": "emote", "what": "bow", "say": ("Спасибо, %s!" % who) if who else "Спасибо!"})
    print("поблагодарил")


# ---- дерево ----

@skill("лесотчет", "", "этап рубки, добыча и оставшиеся на земле вещи; как продолжить", "дерево", free=True)
def s_forest_report(words, kv):
    r = (state().get('bot') or {}).get('forestry')
    if not r:
        print('Сохранённой рубки нет.')
        return
    phases = dict(search='поиск дерева', approach='подход', prune='обрезка листвы', fell='рубка ствола', collect='сбор добычи', done='готово', cancelled='отменено')
    print('Рубка: %s; состояние %s; дерево %s у %s; срублено %s; обрезано листвы %s.' %
          (phases.get(r.get('phase'), r.get('phase')), r.get('status'), r.get('wood', '—'), r.get('trunk', '—'), r.get('felled', 0), r.get('leavesCut', 0)))
    print('Подобрано: ' + ', '.join('%s ×%s' % x for x in r.get('collected', {}).items()))
    drops = r.get('remainingDrops', [])
    print('На земле по последнему осмотру: %s стопок.' % len(drops))
    for d in drops[:12]:
        print('  %s ×%s у %s' % (d['code'], d['n'], d['pos']))
    if r.get('phase') not in ('done', 'cancelled'):
        print('Остановить: stop target=%s. Освободи сумку/устрани препятствие, затем chop resume=true. Отказаться от остатка: chop cancel=true. Новый запуск не заменяет незавершённую рубку.' % r.get('order'))

def tree_rules():
    """What the village keeps from the axe (village.tree_rules_for: the elder's rule — species, nuts, the ground by the
    houses); the defaults when there is no village or no board."""
    try:
        return village.tree_rules_for(ctl.data_path(), me()["id"])
    except Exception:      # noqa: BLE001
        return {"species": [], "area": village.AREA_DEFAULT, "center": None}


def protected_wood(code, rules):
    """True for a tree of a species the village's rule turns down (log-grown-<wood>-…); fruit trees never come as such."""
    m = re.match(r"^log-grown-([a-z]+)", str(code))
    return bool(m and m.group(1) in (rules.get("species") or []))


@skill("woodcut", "[n=3] [wood=порода] [leaves=none|prune]", "срубить n деревьев рядом, собрать брёвна и отнести на склад брёвен", "дерево")
def s_woodcut(words, kv):
    """Срубает по одному ближайшему дереву n раз (wood= — только эту породу), подбирает упавшее, потом несёт брёвна на склад
    брёвен с доски (или в ближайшее хранилище). Топор берёт сам."""
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 3))
    leaves = str(kv.get('leaves', 'none'))
    if leaves not in ('none', 'prune'):
        raise Fail('woodcut leaves=none|prune — агент выбирает, нужны ли семена')
    if not 1 <= n <= 12:
        raise Fail("woodcut n=1..12 — верхняя граница числа деревьев")
    steps = []
    # The trees to fell, nearest first (within 64 m), each by its place: one out of reach is skipped, not the whole
    # errand. A village keeps the trees by its centre.
    c = board().get("center")
    avoid = kv.get("avoid") or []
    if not isinstance(avoid, list) or any(not isinstance(p, list) or len(p) != 2
                                         or not all(isinstance(v, (int, float)) for v in p) for p in avoid):
        raise Fail("woodcut avoid=[[x,z],...] — места недоступных деревьев")
    # None near — further, up to 512 m (17.10 e150: the oaks stood 65 m off and Клод asked the player where the forest is).
    # The kind goes to the mod: the 24 nearest trees of any kind could all be pines with an oak grove just past them.
    rules = tree_rules()
    if kv.get("wood") and kv["wood"] in rules["species"]:
        raise Fail("%s по правилу деревни не рубят (слово старосты) — выбери другую породу или спроси старосту" % kv["wood"])
    for r in (64, 192, 512):
        # (never a fruit tree: an orchard's stem is not felled — 13.11 «Проба» Забава went to one four times, «no matching
        # tree within r=2», and thought the trees vanish; the elder: «фруктовые деревья не рубим»)
        trees = [t for t in found("tree", r, 24, wood=kv.get("wood")) if (not kv.get("wood") or kv["wood"] in t[3])
                 and not str(t[3]).startswith("fruittree")
                 and not (c and dist([t[0], t[2]], c) < rules["area"])
                 and not protected_wood(t[3], rules)
                 and not any(dist([t[0], t[2]], p) <= 4 for p in avoid)]
        if trees:
            break
    here = bot_pos()
    if not trees:
        raise Fail("деревьев%s в 512 м нет (или те места ещё не прогружены — повтори через полминуты)"
                   % (" " + kv["wood"] if kv.get("wood") else ""))
    if here and dist([trees[0][0], trees[0][2]], [here[0], here[-1]]) > 20:
        steps.append({"do": "goto", "x": trees[0][0] + 0.5, "z": trees[0][2] + 2.5, "near": 3, "optional": True})
    for t in trees[:n]:                   # failed trees are remembered by the routine; never fell extra trees silently
        o = {"do": "chop", "x": t[0], "z": t[2], "r": 2, "leaves": leaves}
        if kv.get("wood"):
            o["wood"] = kv["wood"]
        steps.append(o)
    steps.append({"do": "pickup", "what": "log", "r": 12, "optional": True})
    try:
        steps += store_steps("log")
    except Fail:
        # A new village with no store of its own yet: the felling is not refused for it — the logs stay in the bag and go
        # onto the log stack by the fire (woodstack.put_deeds, the routine's), as no_own_store's words say (24.11
        # «Тест-100» e3: «рубка — нельзя: своего склада у деревни нет» in nine new villages, «дров у деревни ноль» all night).
        if not no_own_store():
            raise
    return chain(steps, "рубка %d" % n)


FAR_STORE = 1000    # a store further than this is in another place (the base from the village, 7 km): no walk there, a long search for nothing
NEAR_CENSUS = 64    # with no stores on the board: a census container this near is walked to


def cellar_blocked(s):
    """Words when a store of the board stands in the cell right before the cellar's seal (its only way in), else None."""
    seal = [c for c in (s or {}).get("seal") or [] if isinstance(c, list) and len(c) >= 3]
    out = (s or {}).get("outside")
    if not seal or not (isinstance(out, list) and len(out) >= 3):
        return None
    sx, sz, ox, oz = int(seal[0][0]), int(seal[0][2]), int(out[0]), int(out[-1])
    steps = max(abs(ox - sx), abs(oz - sz))
    if not steps:
        return None
    fx, fz = sx + round((ox - sx) / float(steps)), sz + round((oz - sz) / float(steps))
    for st in board().get("stores") or []:
        p = st.get("pos") or []
        if len(p) >= 3 and not st.get("cellar") and (int(p[0]), int(p[-1])) == (fx, fz):
            return ("вход в погреб загорожен: склад %s (%s) у %d %d %d стоит перед заслонкой — к погребу не пройти; "
                    "его нужно переставить: `переставить %s` (вынесу ходками, пустой подниму и поставлю в другом месте)"
                    % (st.get("id"), st.get("kind") or st.get("holds") or "склад", p[0], p[1], p[2], st.get("id")))
    import cellartree
    return cellartree.wall_before(ctl.data_path(), seal, fx, fz)




def sealed(s, steps):
    """Steps at a store behind a cellar's seal (stone in its doorway, cellar.py): the seal dug out, the steps, out of the
    cellar and the seal put back from outside."""
    seal = (s or {}).get("seal")
    if not seal:
        return steps
    # 12.10 17:23 Ждана dug the lid with a full bag: the soil fell short of the bag, the lid stayed off for a day
    # («ran out of soil-low-none» on every visit since) and the room was no cellar. Not with a full bag; and the lid goes
    # back of whatever soil the bag holds (a lid that grew grass drops other soil than it was set of).
    if bag_room() < len(seal):
        raise Fail("сумка полна: крышку погреба не снимаю — сначала освободи %d места (storeall)" % len(seal))
    # The doorway shut off by a store set right before it: not walked to (the body stood on the cellar's roof, turning
    # — 27.10 Железный Брод, the player in the game), said instead.
    block = cellar_blocked(s)
    if block:
        raise Fail(block)
    soils = [i.get("code") for i in (state().get("bot") or {}).get("bag") or [] if re.match(r"^soil-.*-none$", str(i.get("code")))]
    lid = []
    for c in seal:
        code = c[3] if len(c) > 3 else None
        if code and code.startswith("soil-") and code not in soils and soils:
            code = soils[0]
        lid.append(c[:3] + [code] if code else c)
    out = s.get("outside") or seal[0]
    # The lid back is no reason to count the visit failed: found open already («dug 0 of 2 … got nothing») there is no
    # stone for it in the bag (27.10 Железный Брод: Будимир took his cranberries, «ran out of mudbrick-dark», and the food
    # for the way was set aside for half an hour). The cellar's tree shuts an open one (cellartree «закрыть погреб»).
    # Out and the lid back even when a step between failed (always), and never on anyone inside, the bot itself too
    # (ifClear: 19.11 23:12 «Проба» Зарево — Ульяна shut the lid on Гостомысл, who had walked down a moment before; 20.11
    # three residents stood walled in at once).
    return ([{"do": "dig", "cells": [c[:3] for c in seal], "pickup": True}] + steps + lid_back(s, lid, out))


def cellar_box(cel):
    """[x1, y1, z1, x2, y2, z2] of a cellar's room with its doorway (the corners `inside` and the seal's cells), two high from
    its floor; None when the record has no corners."""
    cells = [[int(v) for v in c[:3]] for c in ((cel or {}).get("inside") or []) + ((cel or {}).get("seal") or [])
             if isinstance(c, list) and len(c) >= 3]
    inside = [c for c in (cel or {}).get("inside") or [] if isinstance(c, list) and len(c) >= 3]
    if not inside:
        return None
    y1 = min(int(c[1]) for c in inside)
    return [min(c[0] for c in cells), y1, min(c[2] for c in cells),
            max(c[0] for c in cells), max([y1 + 1] + [c[1] for c in cells]), max(c[2] for c in cells)]


def cellar_record(cel):
    """The cellar's own record (done «cellar», with its corners) for a record that names only its seal — a store's of the
    board, a census meta (stocks.cellars) —: the village cellar whose seal is the same cells; cel itself when it has corners
    or none matches."""
    if not isinstance(cel, dict) or cel.get("inside"):
        return cel
    want = sorted(tuple(int(v) for v in c[:3]) for c in cel.get("seal") or [] if isinstance(c, list) and len(c) >= 3)
    if not want:
        return cel
    try:
        b = village.load(ctl.data_path())
    except Exception:      # noqa: BLE001
        return cel
    for v in (b.get("villages") or []) + [b]:
        c = ((v or {}).get("done") or {}).get("cellar")
        if isinstance(c, dict) and c.get("inside"):
            have = sorted(tuple(int(x) for x in s[:3]) for s in c.get("seal") or [] if isinstance(s, list) and len(s) >= 3)
            if have == want:
                return c
    return cel


def in_cellar(cel, pos):
    """Whether pos (feet) is in the cellar's room or its doorway (cellar_box), a block of slack below the floor."""
    box = cellar_box(cel)
    if not box or not pos or len(pos) < 3:
        return False
    x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    return box[0] <= x < box[3] + 1 and box[1] - 1 <= y < box[4] + 1 and box[2] <= z < box[5] + 1


def lid_back(cel, lid=None, out=None):
    """The steps that end every visit to a cellar behind a lid: out to its outside spot and the lid laid again — both run
    even when a step before them failed (Seq «always»), the lid only while no one stands in the room (Seq «ifClear»)."""
    seal = [c for c in (cel or {}).get("seal") or [] if isinstance(c, list) and len(c) >= 3]
    lid = lid if lid is not None else seal
    out = out or (cel or {}).get("outside") or (seal[0] if seal else None)
    # (replace: a block left in a lid cell — an escape pillar's step, soil — dug out first: 20.11 17:28 «Проба» «47834 109
    # 61009 is taken by soil-low-none», the lid not laid again for good)
    build = {"do": "build", "cells": lid, "optional": True, "always": True, "replace": True}
    box = cellar_box(cellar_record(cel))
    if box:
        build["ifClear"] = box
    steps = [build]
    if out:
        steps.insert(0, {"do": "goto", "x": out[0], "z": out[-1], "near": 1.2, "optional": True, "always": True})
    return steps


def village_cellar():
    """The village's cellar record (done «cellar») with a block seal, or None."""
    try:
        cel = (board().get("done") or {}).get("cellar")
    except Exception:      # noqa: BLE001
        return None
    return cel if isinstance(cel, dict) and cel.get("seal") else None


def way_out_of_cellar(here=None):
    """Steps out of the village's cellar when the bot stands in its room (its lid dug from inside — as a player does, the
    only way up there is the doorway — out to the outside spot, the lid laid again behind it, ifClear), else None.
    20.11 «Проба» e245: Гостомысл walked down into Зарево's cellar, a neighbour shut the lid, and the mod's unstuck found
    «no column … I can dig» (the lid is built), then dug up through the roof — a hole the next walk fell through."""
    cel = village_cellar()
    here = here or bot_pos()
    if not cel or not in_cellar(cel, here):
        return None
    seal = [c for c in cel["seal"] if isinstance(c, list) and len(c) >= 3]
    return [{"do": "dig", "cells": [c[:3] for c in seal], "pickup": True, "optional": True}] + lid_back(cel)


MOVING = {"goto", "travel", "come", "give", "follow", "unstuck", "fish", "hunt", "gohome"}


def out_first(order):
    """An order of the body given while it stands in the cellar's room: out of it first (way_out_of_cellar), then the order —
    a walk from inside is «no way on» till someone opens the lid (20.11 «Проба»: three residents in Зарево's cellar, every
    goto, give and storeall «no path» for an hour). Orders that walk only; one that opens the lid itself stays as it is."""
    if not isinstance(order, dict):
        return order
    steps = order.get("steps") if order.get("do") == "seq" else [order]
    if not any(isinstance(s, dict) and s.get("do") in MOVING for s in steps or []):
        return order
    out = way_out_of_cellar()
    if not out:
        return order
    first = steps[0] if steps else {}
    if first.get("do") == "dig" and sorted(map(tuple, first.get("cells") or [])) == sorted(map(tuple, out[0]["cells"])):
        return order                        # (a visit to the cellar's store: it opens the lid itself)
    rest = [dict(s) for s in steps if isinstance(s, dict)]
    if len(out) + len(rest) > 40:
        return order
    new = chain(out + rest, "из погреба, потом: " + str(order.get("label") or order.get("do")))
    for k in ("queue",):
        if order.get(k):
            new[k] = order[k]
    return new


def census_free(pos):
    """The census's free places of the store at pos, or None when it does not know that store."""
    try:
        import stocks
        for a in stocks.census(ctl.data_path()).get("areas") or []:
            for s in a.get("stores") or []:
                if s.get("pos") and list(s["pos"][:3]) == list(pos[:3]):
                    return int(s.get("free") or 0)
    except Exception:      # noqa: BLE001
        pass
    return None


def store_with_room(part, near, exclude=None, holding=False):
    """A store of the bot's place with free places for `part`, by the census: food into vessels and chests, anything
    else never into a vessel (they keep the food — 13.10 the cellar's food vessel held dry grass, soil, planks and
    arrowheads put there because «the same lay there»); a crate only empty or holding the same. The one already holding
    it first, then the nearest to `near`; None. holding: only a store that holds it already, the one with the most."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
        food = stocks.group_of(part) == "еда"
    except Exception:      # noqa: BLE001
        return None
    stack = stocks.stack_of(part)
    carried = sum(n for c, n in bag_items() if c == part)
    # The vessels' places past the food's take anything — the last choice (15.11 Зарево e121: baskets full, the vessels
    # 37 free, clay and logs round in the bags; stocks.vessel_spare); never the cellar's
    try:
        spare = 0 if food else stocks.vessel_spare(a, ctl.data_path())
    except Exception:      # noqa: BLE001
        spare = 0
    # The cellar's stores are no stores for this at all (15.11: «в погребе — только еда, когда сам погреб будет
    # достроен»): food goes there by its own way (cellar_for_food: the lid, a finished cellar), nothing by the census's room.
    try:
        metas = stocks.cellars(ctl.data_path())
    except Exception:      # noqa: BLE001
        metas = []
    best = None
    for s in a.get("stores") or []:
        kind, free, items = s.get("kind"), int(s.get("free") or 0), s.get("items") or {}
        if metas and s.get("pos") and stocks.cellar_of(s.get("pos"), metas=metas):
            continue
        held = int(items.get(part) or items.get("game:" + part) or 0)
        # A part stack of the same takes more even in a store with no free place (the mod lays it on as a player does).
        if (free <= 0 and not (held % stack)) or kind in stocks.NOT_STORES or not s.get("pos"):
            continue
        if exclude and list(s["pos"][:3]) == list(exclude[:3]):
            continue                                # the store the board names, full: another one is wanted
        spill = kind == "storagevessel" and not food
        if spill and (spare <= 0 or free <= 0 or stocks.cellar_of(s.get("pos"), metas=metas)):
            continue
        if holding and not held:
            continue
        if kind == "crate" and items and not held:
            continue
        # An empty crate keeps one kind for good: only for a stack or more (14.10 three ropes and five rollers took a
        # crate each while the pine logs had none).
        if kind == "crate" and not items and carried < stack:
            continue
        # The same thing first, food into a vessel next (it keeps fresher there), a chest before an empty crate, then
        # the nearest.
        rank = (1 if spill else 0, 0 if held else 1, 0 if food and kind == "storagevessel" else 1,
                1 if kind == "crate" and not items else 0, dist(s["pos"], near))
        if holding:
            rank = (1 if spill else 0, -held, dist(s["pos"], near))
        if best is None or rank < best[0]:
            best = (rank, list(s["pos"][:3]))
    return best[1] if best else None


def described(what, near, limit):
    """stocks.describe for a refusal's words: what this resident knows of it, never the census of the closed stores."""
    import stocks
    import storeknow
    bot = ctl.bot_entry().get("id")
    return stocks.describe(what, near, ctl.data_path(), limit=limit, bot=bot, view=storeknow.view(ctl.data_path(), bot))


def hops_to(p, near=2.5):
    """The walk to p: one goto when it is near; farther than TRAVEL_FROM, in hops as travel walks (18.10 e280: Олеся's
    «на склад» 140 m from the store was one goto — «no way over the land… 30711 columns looked over in 266×143» ten
    times, every item skipped — while Богумила walking hops from as far arrived). Every hop optional: the next one is
    walked from where the bot stands."""
    goto = {"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": near, "optional": True}
    here = bot_pos()
    if not here or dist(here, p) <= TRAVEL_FROM:
        return [goto]
    import walking
    try:
        points = walking.waypoints(here, p, walking.load_buildings(ctl.data_path()))
    except walking.RouteError:
        return [goto]
    steps = round_ridge(here, p, [dict(do="goto", **point) for point in points])
    for st in steps:
        st["optional"] = True
    return steps[:-1] + [goto]


def by_census(alt, what, n):
    """To the census's store with room, and what it did not take (the census a minute old, or filled by this very
    storeall's earlier parts — 14.10 Добрыня: 56 logs filled the chest, the ingot planned there «nothing put» and the
    rest of the bag stayed) into a store with room by the mod's own look, from where the bot stands."""
    return hops_to(alt) + [{"do": "store", "what": what, "n": n, "pos": alt, "optional": True},
                           {"do": "store", "what": what, "n": n, "optional": True}]


def store_steps(part, n=9999, exact=False):
    """Steps that take `part` to its store on the board (or the nearest store); exact: that very item code only.
    Only n of more: every store step keeps the rest in the bag (keep=), so the second store of a pair — «what the first
    did not take» — does not put n again (18.10 e247: Богумила's «на склад: drygrass n=30» put 30 and 30, she was short of
    her working 96, took 32 back from the same basket, and round it went 72 times in two hours)."""
    steps = _store_steps(part, n, exact)
    carried = sum(k for c, k in bag_items() if c and (c == part if exact else part in c))
    if 0 < n < carried:
        for s in steps:
            if isinstance(s, dict) and s.get("do") == "store":
                s["keep"] = carried - n
    return steps


def cellar_for_food(part):
    """The cellar's store for food — a vessel the board writes in the village's lined cellar, with room by the census,
    near — or None: food goes there first, into the cold, as a player keeps it (25.10: «чтобы еда хранилась
    дольше»; a cellar keeps food up to 4× longer in summer, a vessel in it grain 2× again — cellartree.py)."""
    try:
        import stocks
        if "еда" not in (stocks.group_of(part), stocks.group_of(part + "-")) or not cellar_takes(part):
            return None                     # (food only, and a cellar finished: 15.11)
    except Exception:      # noqa: BLE001
        return None
    b = board()
    cel = (b.get("done") or {}).get("cellar")
    if not isinstance(cel, dict) or cel.get("state") not in ("vessels", "sealed"):
        return None
    here = bot_pos()
    for s in b.get("stores") or []:
        if not s.get("cellar") or not s.get("pos") or census_free(s["pos"]) == 0:
            continue
        if here and dist(s["pos"], here) > FAR_STORE:
            continue
        if cel.get("state") == "sealed" and cellar_blocked(s):
            continue                        # the way to its lid is walled off (e63): the food goes to the other stores
        return dict(s, shut=cel.get("state") == "sealed")
    return None


def cellar_takes(part):
    """Whether the village's cellar takes `part` now: food only, and only once the cellar is dug and lined (15.11)."""
    try:
        import cellartree
        import stocks
    except Exception:      # noqa: BLE001
        return False
    cel = (board().get("done") or {}).get("cellar")
    return cellartree.finished(cel) and (stocks.cellar_food(part) or stocks.cellar_food(part + "-"))


def _store_steps(part, n, exact):
    s = store_for(part)
    if s and s.get("cellar") and not cellar_takes(part):
        s = None                            # (a store «разное» in the cellar's room, or a dug cellar's: not for this)
    what = "=" + part if exact else part
    here = bot_pos()
    cel = cellar_for_food(part)
    if cel is not None:
        put = [{"do": "store", "what": what, "n": n, "pos": cel["pos"], "optional": True}]
        try:
            # Shut: its lid dug out and put back from outside (sealed); open still: walked down to it. What it did not
            # take — into the nearest store from outside, the mod's own look.
            steps = sealed(cel, put) if cel.get("shut") and cel.get("seal") else hops_to(cel["pos"]) + put
            return steps + [{"do": "store", "what": what, "n": n, "optional": True}]
        except Fail:
            pass                            # (a full bag does not open the lid: the store as before)
    # Where the same lies already, by the census, first (17.10 20:05, e180: Клод's 14 agedfirewood, taken from the crate
    # 511810 116 511714 two minutes before, went to a basket by the board's old firewood store, where 2 lay): the store
    # holding the most of it, with room, near enough — the board's store only when none holds it.
    same = store_with_room(part, here, holding=True) if exact and here else None
    if same and dist(same, here) <= FAR_STORE and not (s and list(s["pos"][:3]) == same) \
            and not any(x.get("seal") and dist(x["pos"], same) < 10 for x in board().get("stores") or []):
        if route_to(same):
            return via_route(same, [{"do": "store", "what": what, "n": n, "pos": same, "optional": True}])
        return by_census(same, what, n)
    if s and here and dist(s["pos"], here) > FAR_STORE:
        raise Fail("склад для %s далеко (%d м): сначала вернись к нему (go <маршрут> или travel x,z)" % (part, dist(s["pos"], here)))
    if s and census_free(s["pos"]) == 0:
        # Its store full (13.10 the cellar's vessels, 0 free: Ждана's turnips went there time and again, «nothing put»,
        # and the mod's own choice took the same full vessel — a part stack of other freshness looks like room): the
        # census's store with room for it instead.
        alt = store_with_room(part, s["pos"], exclude=s["pos"])
        if alt:
            return by_census(alt, what, n)
    if s and route_to(s["pos"]):
        return via_route(s["pos"], [{"do": "store", "what": what, "n": n, "pos": s["pos"], "optional": True}])
    if s and s.get("seal"):
        return sealed(s, [{"do": "store", "what": what, "n": n, "pos": s["pos"], "optional": True}])
    if s:
        # To the board's store for it; what it did not take (gone, full) into the nearest store there.
        return hops_to(s["pos"]) + [{"do": "store", "what": what, "n": n, "pos": s["pos"], "optional": True},
                                    {"do": "store", "what": what, "n": n, "optional": True}]
    # No store of the board for it: to the nearest store of the board, the mod picks a container there (the vessels by
    # the store take anything, as chests do; not the cellar: its vessels keep food).
    stores = [x for x in board().get("stores") or [] if not x.get("seal") and not x.get("cellar")]
    if stores and here:
        near = min(stores, key=lambda x: dist(x["pos"], here))
        if dist(near["pos"], here) > FAR_STORE:
            raise Fail("склады далеко (%d м): сначала вернись к ним (go <маршрут> или travel x,z)" % dist(near["pos"], here))
        alt = store_with_room(part, here)
        if alt:
            # A store with room for it by the census (not the mod's «where the same lies»: 13.10 dry grass went into
            # the cellar's food vessel that way).
            return by_census(alt, what, n)
        if dist(near["pos"], here) > 12:
            return hops_to(near["pos"]) + [{"do": "store", "what": what, "n": n, "optional": True}]
    if not stores and here:
        # No stores on the board at all (a new village): a container with room the census sees round about, as a player
        # walks to the chest he saw — not only the mod's look within 16 m (23.10 lab «к железу» 11:28: Забава's
        # «putaway drygrass» — «no store with room within 16 m», a chest and a crate stood 26 m off).
        alt = store_with_room(part, here)
        if alt and dist(alt, here) <= NEAR_CENSUS:
            return by_census(alt, what, n)
        no_own = no_own_store()
        if no_own:
            raise Fail(no_own)
    return [{"do": "store", "what": what, "n": n, "optional": True}]


STORE_WORD = re.compile(r"склад|хранилищ|сундук|корзин|короб|ящик")


def stores_where(data, bot, here, limit=6):
    """Where the stores of the resident's own place stand, nearest first (the census of its area: chests, crates, baskets,
    vessels; the piles on the ground counted apart), in words — what is inside and the room left is `склады`'s (what it
    saw). No store of its own: why, and how the first one is made (no_own_store)."""
    import stocks
    key = stocks.area_key(data, bot)
    a = stocks.area(data, key)
    if not a:
        return "Склады твоего места: переписи ещё нет (тело только пришло) — спроси через минуту или осмотрись (building склад)."
    rows, piles = [], 0
    for s in a.get("stores") or []:
        p = s.get("pos") or []
        if len(p) < 3 or str(s.get("block") or "").startswith("pitkiln") or s.get("pit"):
            continue
        if s.get("kind") in stocks.NOT_STORES:
            piles += s.get("kind") == "pile"
            continue
        d = dist(p, here) if here else 0
        rows.append((d, "%s %d %d %d (%d м)" % (stocks.KIND_RU.get(s.get("kind"), s.get("kind") or "хранилище"), p[0], p[1], p[2], d)))
    rows.sort()
    pile_words = (" Кучек вещей на земле у деревни: %d (на виду)." % piles) if piles else ""
    if not rows:
        why = no_own_store() if str(key).startswith("village-") else None
        return ("Своих хранилищ (сундука, ящика, корзины, сосуда) у твоего места нет." + pile_words +
                (" " + why if why else ""))
    return ("Склады твоего места (перепись): " + "; ".join(t for _, t in rows[:limit]) +
            (" и ещё %d" % (len(rows) - limit) if len(rows) > limit else "") + "." + pile_words +
            " Что в них и есть ли место — `склады` (что видел сам), заглянуть — `склады осмотреть`.")


def no_own_store():
    """Why there is nowhere of its own to put things (a line), or None: the village's census sees no chest, crate, basket
    or vessel of its own — those in another's claim (a trader's camp) are not the village's (25.10 «Железный Брод»: the
    census took the trader's camp for the stores, storeall walked there five times)."""
    try:
        import stocks
        key = stocks.area_key(ctl.data_path(), me()["id"])
        if not str(key).startswith("village-"):
            return None                     # the base: its player's stores, the board knows them
        a = stocks.area(ctl.data_path(), key)
    except Exception:      # noqa: BLE001
        return None
    if not a:
        return None
    own = [s for s in a.get("stores") or [] if s.get("kind") not in stocks.NOT_STORES and s.get("kind") not in ("pile", "rack")]
    if own:
        return None
    claimed = sorted({str(s.get("claim")) for s in a.get("claimed") or [] if s.get("claim")})
    # (09.11 «Житница» №74: what to make first, in words — not a stall)
    return ("своего склада у деревни нет%s. Первый склад: короб из рогоза у огня — «занятие короб» (24 верхушки рогоза, "
            "режут ножом), или сосуд из глины — «хочу сосуд» (36 глины, обжечь), или сундук; поставленное — "
            "«хранилище» (запишется складом деревни); своя корзина или сундук уже стоит — запиши её складом: village store "
            "add x,y,z 'что в нём'. Дрова и брёвна — в поленницу и штабель у огня (drop). Пока — держи в сумке" %((" (сундуки рядом — в заявке «%s», они не наши)" % ", ".join(claimed)) if claimed else ""))


CELLAR_STATE_WORDS = {"dig": "его ещё копают", "line": "его ещё обкладывают кирпичом", "vessels": "вход ещё не закрыт ничем"}


def cellar_door(cel):
    """[x, y, z] of the plank door of a cellar's record (a list there — cellartree.door_deeds; or a plan's door {at: …} —
    routine's stair entrance), else None."""
    d = (cel or {}).get("door")
    if isinstance(d, dict):
        d = d.get("at")
    if isinstance(d, list) and len(d) >= 3 and all(isinstance(v, (int, float)) for v in d[:3]):
        return [int(v) for v in d[:3]]
    return None


@skill("cellar", "open|close", "погреб деревни: открыть заслонку (выкопать два камня в проходе) или закрыть её, выйдя наружу; "
       "у погреба с дощатой дверью — открыть или закрыть дверь", "склад")
def s_cellar(words, kv):
    cel = (board().get("done") or {}).get("cellar")
    if not isinstance(cel, dict) or not cel.get("state"):
        raise Fail("погреба на доске нет")
    # 24.11 «Проба» e287: Зарево's cellar has a plank door in place of the seal (cellartree.door_deeds: seal [], door at the
    # old seal) — «cellar close» said «погреба на доске нет», and Забава took the cellar for lost. A door is shut by hand.
    door = cellar_door(cel)
    if door and not cel.get("seal"):
        if words and str(words[0]) == "close":
            return chain([{"do": "close", "pos": door}], "закрыть дверь погреба")
        return chain([{"do": "door", "pos": door, "open": True}], "открыть дверь погреба")
    if not cel.get("seal"):
        raise Fail("погреб на доске есть, но закрыть его нечем — ни заслонки, ни двери: %s" % CELLAR_STATE_WORDS.get(cel.get("state"), "не достроен"))
    seal, out = cel["seal"], cel.get("outside") or cel["seal"][0]
    if words and str(words[0]) == "close":
        # From outside: whoever shuts it from inside walls itself in — and never on someone in the room (ifClear, e245).
        if in_cellar(cel, bot_pos()):
            raise Fail("ты сам в погребе: закрыть изнутри — замуровать себя. Выйди наверх (unstuck — заслонку сниму изнутри, "
                       "выйду и закрою за собой)")
        build = {"do": "build", "cells": seal, "replace": True}
        box = cellar_box(cel)
        if box:
            build["ifClear"] = box
        return chain([{"do": "goto", "x": out[0], "z": out[-1], "near": 1.2}, build],
                     "закрыть погреб (если внутри никого)")
    # 19.11 e232: Гостомысл opened it twice («dug 2 of 2»), read «sealed» on the board and took it for a lid that would
    # not come off; Ульяна shut it after him each time, rightly — an open cellar lets the cold out. Said what it does.
    print("погреб: снимаю заслонку (кирпичи — в сумку). Открытый погреб не холодит, и соседи закроют его, как только "
          "внутри никого не будет. Еду класть и брать открывать не нужно: putaway, restock, getfood, crockstore, crockget снимают "
          "заслонку и закрывают за собой сами.")
    return chain([{"do": "dig", "cells": [c[:3] for c in seal], "pickup": True}], "открыть погреб (заслонку снять)")


@skill("cellarput", "<код> [cell=x,y,z]", "поставить вещь (кувшин) в погреб деревни: открыть крышку, спуститься, поставить в свободный угол, выйти и закрыть", "склад")
def s_cellarput(words, kv):
    cel = (board().get("done") or {}).get("cellar")
    if not isinstance(cel, dict) or not cel.get("inside"):
        raise Fail("погреба с углами (inside) на доске нет")
    if not words:
        raise Fail("cellarput <код вещи>")
    import cellartree
    taken = {tuple(s.get("pos") or []) for s in board().get("stores") or []}
    cell = kv.get("cell") or next((c for c in cellartree.room_cells(cel) if tuple(c[:3]) not in taken), None)
    if isinstance(cell, str):
        cell = ctl.convert(cell)
    if not cell:
        raise Fail("в погребе все места под сосуды заняты")
    if not isinstance(cell, list) or len(cell) != 3 or any(type(v) is not int for v in cell):
        raise Fail("cell=x,y,z: нужны три целые координаты")
    return chain(sealed(cel, [{"do": "build", "what": str(words[0]), "cells": [cell[:3]]}]), "в погреб: %s" % words[0])


@skill("cellarclear", "", "вынести из погреба всё, что не еда (хлам, глину, брёвна, гниль), и разложить по обычным складам: в погребе — только еда", "склад")
def s_cellarclear(words, kv):
    """The cellar keeps food only (15.11, the admin's word). Carries out the most of what lies in its stores and is no food — as
    much as the bag takes with the lid's places left — and puts it away in the ordinary stores. Again till none is left."""
    import cellartree
    import stocks
    data = ctl.data_path()
    a = stocks.area(data, stocks.area_key(data, me()["id"])) or {}
    junk = stocks.cellar_junk(a, data)
    if not junk:
        raise Fail("в погребе лишнего нет: только еда")
    cel = (board().get("done") or {}).get("cellar") or {}
    lid0 = len(cel.get("seal") or []) if cel.get("state") == "sealed" else 0
    fit = stocks.junk_fit(a, data, bag_room() - lid0)
    if fit is None:
        raise Fail("лишнее в погребе есть, но в обычных складах места под него нет — сперва место (новый короб, ящик, сундук)")
    row, code, n = fit
    pos = [int(v) for v in row["pos"][:3]]
    meta = stocks.cellar_of(pos)
    if not meta:
        raise Fail("склад %s не в погребе" % pos)
    shut = cel.get("state") == "sealed" and (meta.get("seal") or cel.get("seal"))
    lid = len(meta.get("seal") or cel.get("seal") or []) if shut else 0
    k = min(n, max(0, bag_room() - lid) * max(1, stocks.stack_of(code)))
    if k < 1:
        raise Fail("сумка полна: из погреба вынести нечем (storeall)" if not lid else
                   "сумка полна: крышку погреба не снимаю — сначала освободи %d места (storeall)" % lid)
    grab = {"do": "take", "what": "=" + code, "n": k, "pos": pos, "optional": True}
    if shut:
        steps = sealed(dict(meta, seal=meta.get("seal") or cel.get("seal"), outside=meta.get("outside") or cel.get("outside")), [grab])
    else:
        steps = hops_to(pos) + [grab]
    steps = steps + store_steps(code, n=k, exact=True)
    return chain(steps, "вынести из погреба: %s (в погребе — только еда)" % code)


def _steps_at(s, steps):
    """Steps at a board store: behind the cellar's seal (opened and shut again) or walked to."""
    if s.get("seal"):
        return sealed(s, steps)
    return hops_to(s["pos"]) + steps


def crock_stores():
    """[(census store row, crocks with a meal in it)] of the bot's place, by the census's «food» rows (Census.cs)."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
    except Exception:      # noqa: BLE001
        return []
    out = []
    for s in a.get("stores") or []:
        k = sum(int(i.get("n") or 1) for i in s.get("food") or [] if str(i.get("code") or "").startswith("crock-")
                and float(i.get("servings") or 0) > 0)
        if k and s.get("pos"):
            out.append((s, k))
    return out


# 03.11 «голод как у игрока», пакет 3: запечатанные крынки с блюдом — в погреб, как игрок ставит их на полку погреба.
def pots_to_cellar():
    """[(code, k)] of the cooked pots (a meal in them) to put in the cellar: all but one portion pot kept for itself (the
    emptiest). Rotten ones are not these: washed out first (`rinse`) — the store step takes a code, rotten or not."""
    import potfood
    rows = _bag_rows()
    sc = potfood.scan({"bot": {"bag": rows}})
    k, _ = potfood.surplus(sc)
    # Bowls with a meal beyond the one kept to eat (17.11 e196 Василиса: two bowls of stew in the bag, the player asked where to put them)
    extra = []
    over = potfood.surplus_bowls(sc)
    for r in sorted(sc["bowls"], key=lambda r: str(r.get("code") or "")):
        c = str(r["code"]).split(":")[-1]
        take = min(over, max(1, int(r.get("n") or 1)))
        if take > 0:
            extra.append((c, take))
            over -= take
    if not k:
        return extra
    if sc["rotten"] and any(re.match(COOKED_POT_RX, str(r.get("code") or "")) for r in sc["rotten"]):
        raise Fail("в сумке есть котелок с гнилью того же вида: сперва отмой его в воде (`rinse`), чтобы не отнести гниль в погреб")
    pots = sorted(sc["pots"], key=lambda r: float(r.get("servings") or 0))
    left = {}
    for r in pots:
        left[str(r["code"])] = left.get(str(r["code"]), 0) + max(1, int(r.get("n") or 1))
    keep = potfood.KEEP_POTS
    for r in pots:                           # the emptiest stay in the bag
        c = str(r["code"])
        take = min(keep, left[c])
        left[c] -= take
        keep -= take
        if keep <= 0:
            break
    return [(c, n) for c, n in left.items() if n > 0] + extra


# 17.11, Зарево: котелки с блюдом таскали с собой — еда живёт в погребе, при себе одна порция.
@skill("crockstore", "[pots=true]", "крынки с блюдом из сумки — в хранилище погреба деревни (открыть крышку, положить, закрыть); "
       "pots=true — и котелки с блюдом, кроме одного на порцию себе (пустой или гнилой котелок это не касается)", "склад")
def s_crockstore(words, kv):
    cel = (board().get("done") or {}).get("cellar")
    want_pots = str(kv.get("pots", "")).lower() in ("true", "1", "да", "yes")
    carried_crocks = sum(max(1, int(r.get("n") or 1)) for r in _bag_rows()
                         if str(r.get("code") or "").startswith("crock-") and float(r.get("servings") or 0) > 0)
    pots = pots_to_cellar() if (want_pots or not carried_crocks) else []
    if pots:
        # Cooked pots, no crocks (or both with pots=true): the pots go through putaway's own way — into the cellar first.
        steps = []
        for code, k in pots:
            if cellar_for_food(code) is None:
                raise Fail("в погребе нет места или он не достроен: котелок %s оставь на складе (putaway %s)" % (code, code))
            steps += _no_second_walk(steps, store_steps(code, k, exact=True))
        if carried_crocks:
            try:
                steps = s_crockstore([], {}).get("steps", []) + steps
            except Fail:
                pass                        # (no crock store with room: the pots go anyway)
        return chain(steps, "котелки и крынки с блюдом — в погреб")
    if not carried_crocks:
        # Nothing to carry: no walk, and no lid dug off (17.11 e210 «Проба» Гостомысл: «крынки в погреб» with one pot and a
        # bowl kept for himself — the seal dug, «crock: no crocks carried», the chain ended before the lid went back; the
        # cellar stood open and every next try «dig: dug 0 of 2», 27 failures an hour).
        import potfood
        sc = potfood.scan({"bot": {"bag": _bag_rows()}})
        kept = [str(r.get("code")).split(":")[-1] for r in sc["pots"] + sc["bowls"]]
        raise Fail("нести в погреб нечего: крынок с блюдом в сумке нет%s" % (
            "; котелок и миска с едой (%s) — твоя порция, её не уносят" % ", ".join(kept) if kept else ""))
    if not isinstance(cel, dict) or cel.get("state") not in ("vessels", "sealed"):
        raise Fail("погреба с хранилищем у деревни нет — крынки держи на складе (crock store pos=…)")
    here = bot_pos()
    best = None
    for s in board().get("stores") or []:
        if not s.get("cellar") or not s.get("pos") or census_free(s["pos"]) == 0:
            continue
        if here and dist(s["pos"], here) > FAR_STORE:
            continue
        if best is None or (here and dist(s["pos"], here) < dist(best["pos"], here)):
            best = s
    if best is None:
        raise Fail("в погребе нет хранилища с местом")
    s = dict(best)
    if cel.get("state") == "sealed" and cel.get("seal"):
        s.setdefault("seal", cel["seal"])
        s.setdefault("outside", cel.get("outside"))
    else:
        s.pop("seal", None)
    return chain(_steps_at(s, [{"do": "crock", "text": "store", "pos": list(s["pos"][:3])}]), "крынки в погреб")


@skill("crockget", "[n=1]", "крынку с блюдом взять со склада или из погреба (тело само найдёт, где они), чтобы разложить по мискам", "склад")
def s_crockget(words, kv):
    here = bot_pos()
    found = [(s, k) for s, k in crock_stores() if not here or dist(s["pos"], here) <= FAR_STORE]
    if not found:
        raise Fail("крынок с блюдом тело в хранилищах деревни не нашло")
    s, k = min(found, key=lambda sk: dist(sk[0]["pos"], here) if here else 0)
    n = max(1, min(int(kv.get("n") or 1), k))
    b = next((x for x in board().get("stores") or [] if x.get("pos") and list(x["pos"][:3]) == list(s["pos"][:3])), None) or {}
    row = dict(b, pos=list(s["pos"][:3]))
    cel = (board().get("done") or {}).get("cellar")
    if b.get("cellar") and isinstance(cel, dict) and cel.get("state") == "sealed" and cel.get("seal"):
        row.setdefault("seal", cel["seal"])
        row.setdefault("outside", cel.get("outside"))
    return chain(_steps_at(row, [{"do": "crock", "text": "take", "pos": row["pos"], "n": n}]), "крынка с блюдом со склада")


STORE_WORDS = (("сосуд", r"^storagevessel-"), ("кувшин", r"^storagevessel-"), ("vessel", r"^storagevessel-"),
               ("короб", r"^stationarybasket"), ("корзин", r"^stationarybasket"), ("basket", r"^stationarybasket"),
               ("сундук", r"^(chest|trunk)-"), ("chest", r"^(chest|trunk)-"), ("ящик", r"^crate$"), ("crate", r"^crate$"))


# 26.10 «Железный Брод», поломка №7: два обожжённых сосуда в сумках, склады полны, а `place` — приказ админа.
@skill("хранилище", "[сосуд|короб|сундук|ящик|<код>]",
       "поставить хранилище из сумки у склада деревни (у огня) и записать складом деревни", "склад")
def s_newstore(words, kv):
    """Как игрок: дойти к складу деревни (к огню, если складов нет), поставить из сумки сундук, короб-хранилище или
    обожжённый сосуд в свободную клетку рядом и записать его складом деревни (перепись увидит его сама). Сосуд деревня
    держит под еду, зерно и семена (в нём они дольше не портятся; игра положит туда и уголь). Без слова — первое, что есть: сундук, короб, сосуд. Нет ничего — занятие «короб»
    сплетёт его из рогоза."""
    import routine
    import storeput
    ctx = routine.Ctx(ctl.data_path(), me()["id"], ctl.bots_list())
    if ctx.vid is None:
        raise Fail("хранилище ставят у склада своей деревни — ты не в деревне")
    w = str(words[0]).lower() if words else ""
    only = next((rx for k, rx in STORE_WORDS if w.startswith(k)), None) if w else None
    if w and only is None:
        only = "^" + re.escape(w.lstrip("="))
    got = storeput.carried(ctx, only)
    if not got:
        raise Fail("в сумке нет %s (сундук chest-…, короб stationarybasket, обожжённый сосуд storagevessel-…-fired, ящик crate); "
                   "сплести короб из рогоза — занятие короб" % (w or "хранилища"))
    code, block, kind, holds = got
    anchor = storeput.anchor_of(ctx)
    here = ctx.pos()
    if not anchor:
        raise Fail("у деревни нет ни склада, ни огня — хранилище ставят у них")
    y = anchor[1] if anchor[1] is not None else (here[1] if here and dist(anchor, here) <= 8 else None)
    if y is None:
        raise Fail("подойди к огню деревни: там поставлю")
    first = not [s for s in ctx.view.get("stores") or [] if not s.get("cellar")]
    cells = storeput.cells(ctx, anchor, math.floor(y), kind == "storagevessel")
    if not cells:
        raise Fail("у склада деревни нет свободной клетки на ровной земле (вокруг — склады, огонь, путь к погребу)"
                   + ("; сосуд падает без твёрдой опоры — не ставь его на кровать, форму, ведро или горшок: ему нужна земля, "
                      "камень или целый блок (доски, бревно, кирпич) под ним" if kind == "storagevessel" else ""))
    steps = []
    at = here
    if not here or dist(anchor, here) > 6:
        # To the first cell, not to the store's own: that is a basket — «no path to 512125 116 513829» (27.10 Забава).
        steps.append({"do": "goto", "x": cells[0][0], "z": cells[0][-1], "near": 2, "optional": True})
        at = cells[0]
    last, far = "", 0
    # Each cell at its floor, a step down and up, the next on a refusal (27.10 Мирослав: «nothing to set 512127 116
    # 513829 against yet» ended it at the first); out of reach twice — the place is not to be got to from here.
    for cell in cells[:12]:
        if at and dist(cell, at) > 3:
            # (a cell off the store's ring — storeput.far_cells, 23.11 e271: walked to, as the first one is)
            steps.append({"do": "goto", "x": cell[0], "z": cell[-1], "near": 2, "optional": True})
            at = cell
        # Grass, sticks or soft earth in the cell dug out first, as a player would (storeput.SOFT); anything else stays.
        st, msg = ask(chain(steps + [{"do": "build", "what": block, "cells": [cell], "replace": True,
                                      "only": "|".join(storeput.SOFT)}], "хранилище: %s" % code), 150)
        steps = []
        if st in ("done", "ok") and re.search(r"placed 1 of 1", msg):
            sid = storeput.record(ctl.data_path(), ctx.id, ctx.name(ctx.id), cell, kind, holds, first)
            print("поставил(а) %s у %d %d %d — склад %s деревни (%s)" % (code, cell[0], cell[1], cell[2], sid, holds))
            return
        last = msg
        far += bool(re.search(r"within reach|no path|stuck", msg or ""))
        if st is None or far >= 2 or not re.search(storeput.NEXT_CELL, msg or ""):
            break
    print("нельзя: не поставил(а) %s — %s" % (code, (last or "нет ответа")[:300]))


# 27.10 «Железный Брод»: короб-склад №4 на проходе к погребу; староста — «кодом, одним делом» (storemove.py).
@skill("переставить", "<номер склада> [в склад] | склады в склад | стоп",
       "переставить склад деревни одним делом: вынести всё ходками (брёвна — в штабель, гниль — в компост, прочее — "
       "в другие склады), пустой поднять и поставить у склада в другом месте, записать складом снова; «в склад» — на "
       "клетку внутри склада-дома, «склады в склад» — все склады снаружи по одному, пока есть место внутри", "склад")
def s_movebox(words, kv):
    """Склад мешает (стоит на проходе к погребу) — его переставляют, как игрок: опустошить ходками по месту в сумке,
    пустой короб поднять (`dig store=true`), поставить у склада деревни на свободную клетку не на проходе и записать
    складом с прежним описанием. Делает распорядок сам, шаг за шагом; склад на проходе к погребу житель рядом
    переставляет и без слова. Постройку (дровяник, дом) на другое место — не это: `перенести <постройка> near=x,z`."""
    import routine
    import storemove
    ctx = routine.Ctx(ctl.data_path(), me()["id"], ctl.bots_list())
    if ctx.vid is None:
        raise Fail("склады переставляют в своей деревне — ты не в деревне")
    w = str(words[0]).lower().lstrip("№#") if words else ""
    rest = [str(x).lower() for x in words[1:]]
    # «переставить склады в склад», «переставить все в склад» — all the outside stores into the storehouse building one by one;
    # «переставить 3 в склад» — one of them
    every = w in ("склады", "все", "всё", "all", "stores")
    into = every or any(x in ("склад", "склад-дом", "в", "внутрь", "storehouse", "inside") for x in rest)
    first = False
    if w in ("в", "внутрь", "склад", "склад-дом", "inside"):       # «переставить в склад»: the first outside one
        into, first, w = True, True, ""
    if w in ("стоп", "stop", "хватит"):
        j = storemove.job(ctx)
        if not j:
            return "переставлять нечего: дела нет"
        if j.get("stage") == "carry":
            raise Fail("склад %s уже поднят (в сумке у %s): сначала его поставить" % (j.get("id"), j.get("name")))
        storemove._set_job(ctx, None, "дело «переставить склад %s» остановлено" % j.get("id"))
        return "остановлено: склад %s остаётся, где стоит" % j.get("id")
    if not w and not first:
        got = storemove.blocking(ctx)
        if not got:
            raise Fail("переставить <номер склада> (board — склады деревни); на проходе к погребу и у дверей складов нет")
        # The first that shuts a way — one the board does not write too (16.11: a vessel set before the storehouse's door)
        st, why = storemove.start_blocking(ctx, got[0])
        if st is None:
            raise Fail(why)
        return ("переставляю склад %s (%s) у %s — стоит на проходе %s: вынесу ходками, пустой подниму и поставлю у склада "
                "в другом месте — распорядок ведёт сам, приказы не нужны" % (
                    st.get("id") or "(не на доске)", st.get("kind") or st.get("holds") or "склад",
                    " ".join(str(v) for v in st["pos"][:3]), storemove._shut(st)))
    st, why = storemove.start(ctx, w, into=into, every=every, first=first)
    if st is None:
        raise Fail(why)
    if into:
        return ("переношу в склад-дом%s: первым склад %s (%s) у %s — вынесу ходками (вещи — прежде всего в короба внутри), "
                "пустой подниму и поставлю внутри вдоль стены; проход от двери остаётся свободным — распорядок ведёт сам, "
                "приказы не нужны" % (" все склады снаружи по одному" if every else "", st.get("id") or "(из переписи)",
                                      st.get("kind") or st.get("holds") or "склад", " ".join(str(v) for v in st["pos"][:3])))
    return ("переставляю склад %s (%s) у %s: вынесу ходками, пустой подниму и поставлю у склада в другом месте — "
            "распорядок ведёт сам, приказы не нужны" % (st.get("id"), st.get("kind") or st.get("holds") or "склад",
                                                         " ".join(str(v) for v in st["pos"][:3])))


# 20.11 «Проба» e223, e218: a door in the bag before an open cellar doorway, a hay bed in the bag in a finished house —
# `build` refuses things of two cells, the residents asked the players for coordinates (doorbed.py, src/DoorBed.cs).
@skill("поставить", "дверь [в проём x,y,z | дома N | погреба | моего дома] | кровать [в доме N | x,y,z]",
       "поставить дверь из сумки в проём или кровать из сумки в дом — место тело находит само (проём между косяками, "
       "кровать изголовьем к стене, не у двери), дойдёт и поставит, как игрок; координаты у игроков не спрашивать", "стройка")
def s_put_doorbed(words, kv):
    """Дверь и кровать — вещи в две клетки: `build` их не ставит. Это умение называет постройку словами, а проём или
    место для кровати тело ищет само и ставит, как игрок (дверь — снаружи, створкой в проёме; кровать — ногами к
    комнате, изголовьем к стене, проход от двери свободен). Без слов: дверь — у постройки, где стоишь; кровать — в своём
    доме. Дверь или кровать берётся из сумки (нет — сначала сделать: craft what=door-solid-<порода> / bed-hay…)."""
    import doorbed
    import walking
    words = doorbed.strip_flags(words)
    kind = doorbed.kind_of(words)
    if not kind:
        raise Fail("поставить дверь [в проём x,y,z | дома N | погреба] или поставить кровать [в доме N | x,y,z]; "
                   "другие вещи — build what=<код> cells=[[x,y,z]]")
    here = bot_pos()
    try:
        home = member().get("home")
    except Exception:      # noqa: BLE001 — no board (a player's base): no home point
        home = None
    buildings = walking.load_buildings(ctl.data_path())
    try:
        bd = board()
        vid, centre = (bd.get("id"), bd.get("center")) if bd.get("kind") == "village" else (None, None)
    except Exception:      # noqa: BLE001
        vid, centre = None, None
    b, pt, why = doorbed.target(words, buildings, me()["id"], here, home, kind, vid=vid, centre=centre)
    if why:
        raise Fail(why)
    args = doorbed.door_order(b, pt, here) if kind == "door" else doorbed.bed_order(b, pt)
    if not args or (kind == "bed" and "box" not in args):
        raise Fail(doorbed.NAME_IT if kind == "door" else
                   "в каком доме? поставить кровать [в доме N] [x,y,z — клетка ног] (номер — building / board)")
    if kv.get("what"):
        args["what"] = str(kv["what"]).lstrip("=")
    if kv.get("for"):
        args["for"] = kv["for"]
    if kind == "bed" and kv.get("another") in (True, "true", "1", 1):
        args["another"] = True
    st, msg = ask(dict(args, do="doorspot" if kind == "door" else "bedspot"), timeout=30)
    if st not in ("ok", "done"):
        had = re.search(r"a bed stands here already at (-?\d+) (-?\d+) (-?\d+)", msg or "")
        if had:
            raise Fail("в %s кровать уже стоит (%s) — занять её: `кровать` (кровать свободная); ещё одну — "
                       "поставить кровать … another=true" % (doorbed.name_of(b), " ".join(had.groups())))
        raise Fail((doorbed.NO_SPOT_DOOR if kind == "door" else doorbed.NO_SPOT_BED) % (msg or "нет ответа тела")[:300])
    if "no door in my bag" in msg or "no bed in my bag" in msg:
        raise Fail("%s %s, но %s в сумке нет — сначала взять со склада или сделать (craft what=%s)" % (
            doorbed.name_of(b), doorbed.spot_words(kind, msg), "двери" if kind == "door" else "кровати",
            "door-solid-<порода> или door-crude" if kind == "door" else "bed-hay-head (сено)"))
    order = dict(args, do="putdoor" if kind == "door" else "putbed")
    order["label"] = "%s: %s" % ("поставить дверь" if kind == "door" else "поставить кровать", doorbed.name_of(b))
    print("%s — %s" % (doorbed.name_of(b), doorbed.spot_words(kind, msg)))
    if kind == "bed":
        print("когда встанет — `кровать x,y,z` (изголовье), чтобы она стала твоей")
    return order


@skill("sweep", "[what=] [r=12]", "сходить к первому складу и подобрать то, что лежит вокруг него", "склад")
def s_sweep(words, kv):
    stores = board().get("stores") or []
    if not stores:
        raise Fail("складов на доске нет")
    p = stores[0]["pos"]
    pick = {"do": "pickup", "r": int(kv.get("r", 12))}
    if kv.get("what"):
        pick["what"] = kv["what"]
    return chain([{"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": 2.5, "optional": True}, pick], "подобрать у склада")


@skill("lookinto", "[рядом | погреб | сундуки|ящики|кувшины|корзины|бочки | <что>]", "склады осмотреть: дойти до хранилищ своего места и заглянуть внутрь — так узнаёшь, что в них", "склад")
def s_lookinto(words, kv):
    """«склады осмотреть» (22.11, storeknow.py): the way a player learns what is in the chests — walks up and opens them.
    Which ones is chosen by what the resident knows (never looked first), never by what the census has inside."""
    import stocks
    import storeknow
    data, bot = ctl.data_path(), me()["id"]
    arg = " ".join(str(w) for w in words).strip().lower()
    here = bot_pos()
    metas = stocks.cellars(data)
    shut = [m for m in metas if m.get("seal")]
    rows = [s for s in storeknow.own_area(data, bot).get("stores") or [] if storeknow.closed(s) and s.get("pos")]
    if arg.startswith("погреб"):
        for meta in metas:
            cells = [list(s["pos"][:3]) for s in rows if stocks.cellar_of(s["pos"], metas=[meta])][:storeknow.LOOK_IN]
            if cells:
                return chain(_steps_at(meta, [{"do": "lookin", "cells": cells, "optional": True}]),
                             "заглянуть в погреб (%d хранилищ)" % len(cells))
        raise Fail("погреба с хранилищами у твоего места не знаю")
    # (behind a cellar's seal only by the cellar's way: склады осмотреть погреб)
    skip = [s["pos"] for s in rows if shut and stocks.cellar_of(s["pos"], metas=shut)]
    cells, what = storeknow.to_look(data, bot, here, arg, skip)
    if not cells:
        raise Fail("заглядывать некуда: %s" % ("рядом (12 м) закрытых хранилищ нет" if arg in ("рядом", "near") else
                                              "таких хранилищ у твоего места не знаю (склады все)"))
    look = {"do": "lookin", "cells": cells}
    if what:
        look["what"] = what
    return chain(hops_to(cells[0]) + [look], "заглянуть в хранилища (%d%s)" % (len(cells), ", ищу " + arg if what else ""))


@skill("compact", "[x,y,z | склад]", "сложить неполные стопки одного вида в одну: в сумке; в сундуке x,y,z; «склад» — во всех хранилищах своего места, где есть что сложить", "склад")
def s_compact(words, kv):
    w = str(words[0]) if words else ""
    pos = None
    if "x" in kv and "z" in kv:
        pos = [int(kv["x"]), int(kv.get("y", 0)), int(kv["z"])]
    elif re.match(r"^-?\d+,-?\d+,-?\d+$", w):
        pos = [int(v) for v in w.split(",")]
    if w.lower() in ("склад", "склады", "все", "всё", "all"):
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
        here = bot_pos() or [0, 0, 0]
        targets = []
        for s in a.get("stores") or []:
            if s.get("kind") in stocks.NOT_STORES or not s.get("pos"):
                continue
            gain = int(s.get("slots") or 0) - int(s.get("free") or 0) - stocks.places_needed(s.get("items") or {})
            if gain >= 1 and dist(s["pos"], here) < FAR_STORE:
                targets.append((dist(s["pos"], here), list(s["pos"][:3])))
        steps = [{"do": "compact"}]
        for _d, p in sorted(targets)[:6]:
            steps += [{"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": 2.5, "optional": True},
                      {"do": "compact", "pos": p, "optional": True}]
        return chain(steps, "сложить стопки: сумка и %d хранилищ" % len(targets[:6]))
    if pos:
        return chain([{"do": "compact", "pos": pos}], "сложить стопки в %s" % " ".join(map(str, pos)))
    return chain([{"do": "compact"}], "сложить стопки в сумке")
