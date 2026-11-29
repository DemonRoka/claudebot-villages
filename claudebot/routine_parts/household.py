"""Part of routine.py (stage Д3, 28.11): reeds and roots, food watch, steward, supper, husbandry, garden, admin edits, plan list.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def reeds_missed(r, c, msg):
    """The stems the roots skill chose that the mower could not get to (macros.s_roots names them: «срезать стебли у X Y
    Z»; the mod: «mowed 0 … that I can walk to»): remembered for everyone, and the memory of places forgets them — the
    next look takes other stems. 19.10 e381/e394 Твердислав 21:10 at 504659 112 514883 «not a place to stand», the same
    stem chosen again and again. True when it was that."""
    m = re.search(r"срезать стебли у (-?\d+) (-?\d+) (-?\d+)", msg or "")
    if not m or not re.search(r"mowed 0 .*that I can walk to", msg or ""):
        return False
    pos = [int(m.group(1)), int(m.group(3))]
    data = getattr(c, "data", None)
    try:
        import macros
        import poimemory
        import unreachable
        unreachable.mark(data, macros.REED_UNREACHABLE, pos, getattr(c, "id", None), near=2)
        poimemory.forget(data, macros.REEDS_RX, pos, 2)
    except Exception:      # noqa: BLE001
        return False
    return True


def roots_dug(r, c, msg):
    """After a dig of roots: a third of them owed back to the patch (root_stock plants them where the bot stands)."""
    m = re.search(r"got .*?\b(cattailroot|tuleroot|papyrusroot) x(\d+)", msg or "")
    # Where they were dug: the patch the label names («корни: 12 у x z», macros.s_roots); the place the order was given
    # (the round's snapshot, before the walk there) only when it does not — 12.11 «Проба» e31: Лука dug the reed bed 60 m
    # from the centre, the replanting went «within 10 m of 48747 60709», his place when told to dig.
    at = re.match(r"\s*корни: \d+ у (-?\d+) (-?\d+)", msg or "")
    pos = [int(at.group(1)), 0, int(at.group(2))] if at else c.pos() if c is not None else None
    if m and pos:
        # A patch far from home: the roots planted by the water at home first — a player moves the reeds to his own pond,
        # and the next roots are dug there (03.11, «голод как у игрока» п. 10: «рогоз пересаживать к дому»).
        try:
            home = c.center()
        except Exception:      # noqa: BLE001
            home = None
        far = home and math.dist([home[0], home[-1]], [pos[0], pos[-1]]) > REPLANT_HOME_FAR and not home_has_none(c)
        r.set_flag("roots-replant", {"code": m.group(1), "n": max(1, int(m.group(2)) // REPLANT_EVERY),
                                     "at": [int(pos[0]), int(pos[-1])], "until": time.time() + REPLANT_FOR,
                                     "home": [int(home[0]), int(home[-1])] if far else None})


REPLANT_HOME_FAR = 48       # a patch farther than this from the village's centre: its roots planted back at home
REPLANT_HOME_R = 16         # how far round the centre the water for them is looked for (Planting.cs: r up to 16)
REPLANT_HOME_NONE = "reeds-home-none"   # the board's note: no place for roots round the centre (Planting.cs said so)
REPLANT_HOME_WAIT = 24 * 3600           # so long the roots go back to their patch at once, not to the centre first


def home_has_none(c):
    """The board says no place for roots round the village's centre lately (REPLANT_HOME_NONE, a day)."""
    try:
        return float((board_done(c.data, c.vid, REPLANT_HOME_NONE) or {}).get("until") or 0) > time.time()
    except Exception:      # noqa: BLE001
        return False
# The mod's answer: «planted tuleroot x3 around …» (Planting.cs: Summary of the codes) — not «planted 3», which the
# replanting waited for since 19.10, so a planting done counted as nothing came of it (03.11).
REPLANTED = r"planted (?!nothing)\S+ x[1-9]"


def replant_roots(ctx, rt):
    """Roots owed back to a patch dug for the stock planted by its water (Planting.cs: a cut reed of the kind, it grows
    back whole) — 19.10 e348: «корни частью сажать обратно у пруда»; the patches round Смоляной Бор dug out to the ground."""
    owed = rt.flag("roots-replant")
    if not isinstance(owed, dict) or float(owed.get("until") or 0) < time.time():
        return
    code = owed.get("code") or ""
    k = min(int(owed.get("n") or 0), ctx.count(r"^" + re.escape(code) + "$"))
    at = owed.get("at") or []
    if k <= 0 or len(at) < 2:
        return

    home = owed.get("home")

    def settled(r, c, msg):
        r.set_flag("roots-replant", None)
        import reedplant
        reedplant.remember(c.data, msg)          # left to grow back: the roots' digging passes them by
        if re.search(REPLANTED, msg or ""):
            village.diary_add(c.data, c.id, "посадила корни %s: %s" % ("у воды дома" if home else "обратно у воды",
                                                                      (msg or "")[:120]))

    def no_water_home(r, c, msg):
        # No place by water round the centre: back to the patch they came from, next round — and for a day nobody of the
        # village tries the centre first (12.11 «Проба» e31: no water within 16 m of «валундрагм»'s centre, Василиса and
        # Лука «planted nothing» there again and again).
        r.set_flag("roots-replant", dict(owed, home=None))
        if "planted nothing" in (msg or ""):
            try:
                village.set_done(c.data, c.vid, REPLANT_HOME_NONE, {"until": round(time.time() + REPLANT_HOME_WAIT),
                                                                    "why": (msg or "")[:160]})
            except Exception:      # noqa: BLE001
                pass
    if isinstance(home, list) and len(home) >= 2:
        yield Deed("roots-replant", "пересадить корни к дому, к воде у деревни (%s ×%d)" % (code, k),
                   ["plant", "what=" + code, "x=%d" % home[0], "z=%d" % home[-1], "r=%d" % REPLANT_HOME_R, "n=%d" % k],
                   ok=REPLANTED, done=settled, fail=no_water_home)
        return
    yield Deed("roots-replant", "посадить корни обратно у воды (%s ×%d)" % (code, k),
               ["plant", "what=" + code, "x=%d" % at[0], "z=%d" % at[1], "r=10", "n=%d" % k],
               ok=REPLANTED, done=settled, fail=settled)
FOOD_BOARD_EVERY = 600      # the place's food budget onto the board this often (the panel's «Поселения»)
FOOD_ALARM_EVERY = 3 * 3600
FOOD_FAR_DAYS = thresholds.FOOD_DAYS_ALARM  # 3          # food for fewer days than this (foodbudget.ALARM_DAYS): the steward hunts farther (e395)


def food_watch(ctx, rt):
    """The place's food budget (foodbudget.py) onto the board every ten minutes, and under ALARM_DAYS the alarm: the
    steward's agent told and the overseer called, once in three hours (19.10 e346: Смоляной Бор three times at 12–19 %
    the same day, nothing in the stores, nobody counting)."""
    import foodbudget
    rec = ctx.done("food-budget")
    rec = rec if isinstance(rec, dict) else {}
    if time.time() - float(rec.get("at") or 0) < FOOD_BOARD_EVERY:
        return

    def note(c, rec=rec):
        b = foodbudget.budget(c)
        row = foodbudget.board_row(b, rec)          # the days and the winter's goal (the panel's «Поселения»)
        if b["days"] < foodbudget.ALARM_DAYS and time.time() - float(rec.get("alarmAt") or 0) > FOOD_ALARM_EVERY:
            row["alarmAt"] = round(time.time())
            text = foodbudget.words(b)          # (the overseer's: the census's count)
            import storeknow
            with storeknow.words(c.data, c.id):     # the agent's and its diary's: by what it knows of the stores
                told = foodbudget.words(foodbudget.budget(c)) + storeknow.note(c.data)
            rt.ask(None, "[еда] Тревога: %s. Еда добывается: спелые ягоды, грибы и дикие овощи (forage, ягодные кусты — "
                         "help ягодные-кусты), дичь (hunt), рыба (help рыбалка), огород и погреб (help ферма, help еда). "
                         "Сырое мясо, рыба и зерно — в котелок (stew): каша и похлёбка сытнее жарки. Корни рогоза — крайний "
                         "случай: рогоз сам не восстанавливается. Своя готовая еда в сумке сверх 2–3 кусков — тоже запас "
                         "деревни: голодному рядом отдай (give), остальное — в общий запас (putaway <код>)." % told)
            try:
                path = os.path.join(c.data, "claudebots", "overseer", "help.jsonl")
                jsonio.append_line(path, {"t": round(time.time(), 1), "bot": c.id, "name": c.name(c.id),
                                          "text": ("[еда, распорядок хозяйки] %s" % text)[:600]})
            except OSError:
                pass
            village.diary_add(c.data, c.id, "тревога о еде: " + told[:200])
        village.set_done(c.data, c.vid, "food-budget", row)
    yield Deed("food-budget", "счёт еды деревни", fn=note, quiet=True, night=True)


def root_stock(ctx, rt):
    """Raw roots laid in the stores for the winter (19.10 e348: raw roots never spoil, roasted they give 100; the reeds
    round Смоляной Бор were dug 2–7 at a time «на еду», nothing kept): while the stores hold fewer than ROOT_STOCK a
    resident and nobody starves, the steward digs a batch up to 200 m round and puts what is over the fire's batch
    away raw."""
    if any((ctx.body(r) or {}).get("satMax") and float((ctx.body(r) or {}).get("sat") or 0)
           < 0.25 * float((ctx.body(r) or {})["satMax"]) for r in ctx.residents()):
        return                              # someone starves: the roots go on the fire (roots_food, feed_hungry)
    d = next(replant_roots(ctx, rt), None)
    if d is not None:
        yield d
        return
    have = stored(ctx, ROOTS)
    if have is None or have >= ROOT_STOCK * len(ctx.residents()):
        return
    keep = roots_carry(ctx)
    raw, n = ctx.best(ROOTS)
    # Roots taken from the store lately were taken for the fire (roots_food): not put back meanwhile (12.11 e25 «Проба»:
    # Василиса took tuleroot ×8 for a roast and put them back at once, five times in two minutes).
    if raw and ctx.count(ROOTS) >= keep + 4 and rt.flag("nostore-" + raw, 0) < time.time() \
            and raw not in taken_lately(ctx):
        k = ctx.count(r"^" + re.escape(raw) + "$") - (keep if raw == ctx.best(ROOTS)[0] else 0)
        if k > 0:
            yield Deed("roots-store", "в зимний запас: сырые %s ×%d (не портятся)" % (raw, k), ["putaway", raw, "n=%d" % k],
                       ok=r"put [1-9]", night=True, fail=lambda r, c, msg, code=raw: store_full(r, c, msg, code))
            return
    if ctx.used() >= 14 or not (ctx.has("knife") or ctx.has("scythe")):
        return
    # (12.11: no roots dug for the stock — the reeds do not grow back by themselves; the winter's stock is the
    # garden, the cellar, berries, game — the roots only as the last resort, eating.roots_ok)
    import eating
    if not eating.roots_ok(ctx):
        return
    yield Deed("roots-stock", "накопать корней в зимний запас", ["roots", "n=12", "r=%d" % ROOT_STOCK_R], night=False,
               ok=r"dug [1-9]|mowed [1-9]", done=roots_dug,
               fail=lambda r, c, msg: r.st["aside"].__setitem__("roots-stock", time.time() + (
                   60 if reeds_missed(r, c, msg) else 3600 if "нет" in (msg or "") else 900)))


def steward(ctx, rt, stage):
    # Food for the village first: foraged round the centre, a spot after another (berries, mushrooms, wild crops);
    # nothing there is no news for the agent, the next spot comes in ten minutes.
    # Food in the bags and in the village's stores (the census): 10.10 60 turnips lay in a vessel while the steward dug
    # and roasted roots (the player: «зачем жарить корни, если в хранилище репа?»).
    food = sum(ctx.count(FOOD.pattern, r) for r in ctx.residents()) + stored_food(ctx)
    hungry = any(w["item"] == "food" for w in ctx.view["wants"])
    # A stock in the village's stores ahead (18.10 e251 Смоляной Бор: the steward roasted while her own bag held under 16
    # and shared only above 24, so nothing ever reached the store — every neighbour's getfood «no food in the stores», all
    # of them at 30–40% at night, begging one another): she goes on till the stores hold FOOD_STOCK a resident.
    stock_low = stored_food(ctx) < FOOD_STOCK * len(ctx.residents())
    yield from food_watch(ctx, rt)
    if hungry or food < 3 * len(ctx.residents()) or stock_low:
        c = ctx.center()
        spots = [c] + [[c[0] + dx, c[1] + dz] for dx, dz in ((40, 0), (0, 40), (-40, 0), (0, -40))]
        x, z = spots[int(time.time() // 600) % len(spots)]
        yield Deed("forage", "собирать еду", ["forage", "what=all", "x=%d" % x, "z=%d" % z, "r=32", "n=12"],
                   ok=r"foraged \S+ x\d", quiet=True)
        # Nothing ripe (autumn, winter): roots of the reeds, roasted, for everyone.
        if ctx.count(FOOD.pattern) < 4 + 2 * len(ctx.residents()) or stock_low:
            yield from roots_food(ctx, 8)
    # Short of food (the budget's alarm, someone asking): game farther afield once round about is bare (huntwork.py,
    # e395: 19.10 21:56 food for 0.4 days, Богумила's hunt ×7 and forage ×13 set aside, nothing taking her farther).
    budget = ctx.done("food-budget")
    days = budget.get("days") if isinstance(budget, dict) else None
    if hungry or (days is not None and days < FOOD_FAR_DAYS):
        import huntwork
        yield from huntwork.plan(ctx, rt)
    yield from root_stock(ctx, rt)
    # The village's supper at the fire (cooked, called, served, eaten together).
    yield from supper_call(ctx, rt)
    yield from supper(ctx, rt)
    if stage >= 3:
        yield from household_washing(ctx, rt)
        yield from household_seeds(ctx, rt)
        yield from kitchen_order(ctx, rt)
        yield from share_food(ctx, rt)
        yield from baskets(ctx, rt)
        yield from cellar_move(ctx, rt)
        yield from neighbour_baskets(ctx, rt)
        yield from neighbour_sacks(ctx, rt)         # linen sacks, 5 places a sack (the village's purpose, 12.10)
        yield from husbandry(ctx, rt)
        yield from supper_hall(ctx, rt)
    yield from household_knife(ctx, rt)
    dg = ctx.count(r"^drygrass$")
    # Hay bales the others want: 8 dry grass each.
    for w in ctx.view["wants"]:
        if w["for"] != ctx.id and w["item"] == "hay-normal":
            n = int(w["n"]) - ctx.count(r"^hay-normal")
            if n > 0:
                if dg >= 8:
                    yield Deed("bales", "связать снопы ×%d" % min(n, dg // 8), ["craft", "what=hay-normal", "n=%d" % min(n, dg // 8)], night=True)
                yield gather(ctx, "drygrass", 8 * n)
    if not ctx.done("campfire") and stage >= 2:
        if ctx.count(r"^firewood$") < 4:
            w = own_firewood(ctx) or want_once(ctx, "firewood", 4, "на костёр у центра")
            if w:
                yield w
        elif not ctx.count(r"^firestarter"):
            # Fire from a firestarter: a dry grass and two sticks.
            lent = stored_firestarter(ctx)
            if lent:
                yield lent
            elif ctx.count(r"^stick$") < 2:
                yield gather(ctx, "stick", 2)
            elif dg >= 1:
                yield Deed("firestarter", "сделать огниво", ["craft", "what=firestarter", "n=1"], night=True)
        elif dg >= 1:
            c = ctx.center()
            yield Deed("campfire", "костёр у центра", ["campfire", "build=true", "x=%d" % (c[0] + 2), "z=%d" % (c[1] + 2)],
                       done=lambda r, c2, msg: village.set_done(c2.data, c2.vid, "campfire", [c2.center()[0] + 2, c2.center()[1] + 2],
                                                               c2.name(c2.id), "костёр у центра разведён"))
    yield from garden(ctx, rt, stage)
    import plantwork
    yield from plantwork.deeds(ctx, rt)
    # The village's stock counts, not the bag alone (13.10 e57: Ждана took grass from the store twelve times in four
    # hours to tie bales «ahead» and mowed some 300 more, while 122 bales and 47 dry grass lay in the stores — and the
    # tidying of her bag carried the grass back as often). A working supply in the bag; bales ahead and mowing for the
    # store only while the stores are short of them.
    sg, sb = stored(ctx, r"^drygrass$"), stored(ctx, r"^hay-normal")
    known = sg is not None and sb is not None
    grass_all = dg + (sg or 0) + 8 * (ctx.count(r"^hay-normal") + (sb or 0))      # dry grass in all its forms
    plenty = known and grass_all >= VILLAGE_GRASS
    # What is short, not the whole target: 32 at a take, the bag went from 24 to 88 and the tidy-up carried 24 back
    # (19.10 e311 Богумила: «туда-обратно drygrass ×4» in an hour).
    if dg < (WORK_GRASS if plenty else 40 if stage <= 3 else 24):
        yield gather(ctx, "drygrass", (WORK_GRASS + 8 if plenty else steward_grass_target(stage)) - dg)
    # Ahead of the huts' roofs (a hut takes some twenty bales): bales while the stores hold few.
    if stage >= 2 and dg >= 16 and ctx.count(r"^hay-normal") < 8 and (not known or sb < BALES_AHEAD):
        yield Deed("bales-ahead", "связать снопы впрок", ["craft", "what=hay-normal", "n=%d" % min(8, dg // 8)], night=True)
    if stage >= 2 and dg < steward_grass_target(stage) and (not known or grass_all < VILLAGE_GRASS):
        yield gather(ctx, "drygrass", steward_grass_target(stage) - dg)


def household_knife(ctx, rt):
    """Keep a half-made knife and obtain its missing part before starting another tool errand.

    A missing knife only blocks mowing; farming, flower planting and work with carried hay remain available.
    """
    if ctx.has("knife"):
        return
    ready = from_store(ctx, "knife-", 1)
    if ready:
        yield ready
        return
    if not ctx.count(r"^stick$"):
        yield gather(ctx, "stick", 1)
        request = want_once(ctx, "stick", 1, "насадить готовое лезвие ножа" if ctx.count(r"^knifeblade-") else "рукоять нового ножа")
        if request:
            yield request
        return
    if ctx.count(r"^knifeblade-") or ctx.count(r"^flint$"):
        # The existing macro reuses a carried blade. Requiring the handle first avoids knapping into a dead end.
        yield Deed("household-knife", "закончить хозяйственный нож", ["tool", "knife"],
                   ok=r"crafted [1-9]\d* knife-", night=True)
        return
    yield gather(ctx, "flint", 2)


def household_washing(ctx, rt):
    """Wash one spoiled carried pot using actual water; a fresh meal is never emptied by this skill."""
    hour = ctx.hour()
    if hour is None or not 6 <= hour < 15 or not ctx.count(r"^claypot-[a-z]+-cooked$"):
        return
    if time.time() < (rt.flag("pot-wash-after") or 0):
        return
    origin = ctx.pos() or [0, 0, 0]
    tried = [p for p in (rt.flag("pot-wash-water") or []) if p["until"] > time.time()]
    water = sorted((p["pos"] for p in (ctx.view.get("finds") or {}).get("water", [])),
                   key=lambda p: math.dist([p[0], p[-1]], [origin[0], origin[-1]]))
    point = next((p for p in water if not any(math.dist([p[0], p[-1]], q["at"]) < 12 for q in tried)), None)
    if water and point is None:
        return
    args = ["meal", "wash=true", "r=12" if point else "r=24"]
    if point:
        args.append("pos=" + json.dumps(point, separators=(",", ":")))

    def finished(r, c, msg):
        # A full bag/interruption does not condemn the pond. Frozen/inaccessible places get a bounded memory.
        text = msg or ""
        r.set_flag("pot-wash-after", time.time() + (1800 if "no rotten" in text else 120))
        if "washed 1" in text:
            r.set_flag("supper-unusable-pot", None)
        elif point and any(word in text for word in ("no open fresh water", "no fresh water or usable lake ice", "cannot reach", "no path", "stuck")):
            old = [p for p in (r.flag("pot-wash-water") or []) if p["until"] > time.time()]
            r.set_flag("pot-wash-water", (old + [{"at": [point[0], point[-1]], "until": time.time() + 1800}])[-16:])
    yield Deed("pot-wash", "вымыть испорченный котелок у воды", args, ok=r"washed 1 rotten pot",
               done=finished, fail=finished, quiet=True)


def household_seeds(ctx, rt):
    """Food in the cellar is not seed for next season: keep a small sowing reserve from real stores/wild crops."""
    hour = ctx.hour()
    # (the reserve by day till 15:00; the garden's seeds out round the village — a long walk — by daylight till 19:00)
    import seedwork
    garden = seedwork.garden_area(ctx)
    # (seeds stack by kind: two free places of 16 do for them)
    if hour is None or not 6 <= hour < (19 if garden else 15) or ctx.used() > (14 if garden else 12):
        return
    target = 16
    have = ctx.count(r"^seeds-")
    d = from_store(ctx, "seeds-", target - have) if have < target else None
    if d:
        yield d
        return
    # The village's garden with empty beds: seeds got as a player gets them — out round the village ring by ring, wild
    # crops ripe and unripe broken, sown on the beds (seedwork.deeds, e17; 12.11: «нужно самостоятельно начать
    # ходить по округе и собирать семена… чтобы пересадить семена себе на грядки»). `routine off seed` — not this.
    if garden:
        for d in seedwork.deeds(ctx, rt):
            yield d
            return
    if have >= target:
        return
    now = time.time()
    tried = [p for p in (rt.flag("seed-patches", []) or []) if p["until"] > now]
    origin = ctx.pos() or [0, 0, 0]
    patches = sorted((f["pos"] for f in (ctx.view.get("finds") or {}).get("wild crops", [])),
                     key=lambda p: math.dist([p[0], p[-1]], [origin[0], origin[-1]]))
    for pos in patches:
        at = [pos[0], pos[-1]]
        if any(math.dist(at, p["at"]) <= 24 for p in tried):
            continue

        def checked(r, c, msg, at=at):
            text = (msg or "").lower()
            # A full bag/interrupt is not evidence that the field is empty.
            if "foraged " not in text and "nothing to forage" not in text and "no path" not in text:
                return
            delay = 3600 if "nothing to forage" in text else 600
            old = [p for p in (r.flag("seed-patches", []) or []) if p["until"] > time.time() and p["at"] != at]
            r.set_flag("seed-patches", (old + [{"at": at, "until": time.time() + delay}])[-32:])
            if re.search(r"seeds-[a-z]+ x[1-9]", text) and not r.flag("first-wild-seeds"):
                r.set_flag("first-wild-seeds", time.time())
                village.diary_add(c.data, c.id, "собрала семена диких растений для огорода: " + (msg or "").split("; in hand", 1)[0][:300])

        height = ["y=%d" % pos[1]] if len(pos) >= 3 and pos[1] is not None else []
        yield Deed("seed-forage-%d-%d" % tuple(at), "собрать семена диких растений для огорода",
                   ["forage", "what=crop", "x=%d" % at[0], "z=%d" % at[1], "r=24", "n=8"] + height,
                   ok=r"foraged \S+ x[1-9]", done=checked, fail=checked, quiet=True)
        return


# ---- the village's supper: the steward cooks for all at the village's fire, the others come and eat (11.10) ----
# Residents eat together. From SUPPER_COOK the steward cooks a
# stew of the stores' vegetables in a clay pot at the village's fire and serves it into bowls; the board says so (done
# «supper» with the game day), the others' routines come to the fire, get a bowl from her, eat and hand the bowl back.

SUPPER_COOK, SUPPER_END = 15.5, 20.0         # game hours: cooking starts from 15:30; served and eaten till 20:00
VEG = r"^(vegetable-(onion|turnip|carrot|cabbage|parsnip|pumpkin|cassava|bellpepper|fennel)|pickledvegetable-[a-z]+)$"
MEAL_BOWL = r"^bowl-[a-z]+-meal$"
COOKED_POT = r"^claypot-[a-z]+-cooked$"
VEG_GEN = {"onion": "лука", "turnip": "репы", "carrot": "моркови", "cabbage": "капусты", "parsnip": "пастернака", "pumpkin": "тыквы",
           "cassava": "маниока", "bellpepper": "перца", "fennel": "фенхеля"}
VEG_RU = {"onion": "лук", "turnip": "репа", "carrot": "морковь", "cabbage": "капуста", "parsnip": "пастернак", "pumpkin": "тыква",
          "cassava": "маниок", "bellpepper": "перец", "fennel": "фенхель"}
EMPTY_BOWL = r"^bowl-[a-z]+-fired$"
EMPTY_POT = r"^claypot-[a-z]+-fired$"


def supper_today(ctx, rt):
    s = ctx.done("supper")
    return s if isinstance(s, dict) and s.get("day") == rt.night_key(ctx) else None


def supper_set(c, rt, s, text=None):
    village.set_done(c.data, c.vid, "supper", s, c.name(c.id), text)


SEASON_STARTS = [((3, 6), "пришла весна"), ((6, 6), "пришло лето"), ((9, 7), "пришла осень"), ((12, 7), "пришла зима")]
FEAST_KINDS = ("house", "hut", "longhouse", "workshop", "smithy", "barn", "coop", "storehouse", "shelter", "kilnshed", "pen", "woodshed")


def feast_reason(ctx):
    """Why today's supper is a feast (11.10, a living village): the first two days of a season, a building of the
    village finished within the last game day (a housewarming), a wedding of two of them; None on a common day."""
    ask = ctx.done("feastAsk")
    if isinstance(ask, dict) and ask.get("day") == Routine.night_key(ctx) and ask.get("why"):
        return ask["why"]
    d = game_date(ctx)
    if d:
        for (m, day0), why in SEASON_STARTS:
            if d[0] == m and day0 <= d[1] <= day0 + 1:
                return why
    for p in ctx.view.get("projects") or []:
        if p.get("state") == "done" and p.get("kind") in FEAST_KINDS and time.time() - (p.get("tdone") or 0) < 2880:
            return "новоселье: «%s»" % (p.get("title") or p.get("kind"))
    try:
        rel = ctl.read_json(os.path.join(ctx.data, "claudebots", "relations.json")) or {}
        for k, pr in (rel.get("pairs") or {}).items():
            if pr.get("state") == "married" and time.time() - (pr.get("tw") or 0) < 2880:
                a, b = (int(x) for x in k.split("-"))
                if a in ctx.residents() and b in ctx.residents():
                    return "свадьба: %s и %s" % (ctx.name(a), ctx.name(b))
    except Exception:      # noqa: BLE001
        pass
    return None


# The supper's dish, as the game's recipes take two cooking slots of one kind (the mod's `meal` checks the mix against
# them): the vegetable stew (VEG), the meaty stew (two slots of meat or fish: meatystew's protein-base), porridge (two of
# grain: grain-base). recipe code -> (Russian, the ingredients, their names in the genitive).
SUPPER_DISHES = {
    "vegetablestew": ("похлёбка", VEG, VEG_GEN),
    "meatystew": ("мясная похлёбка", r"^(redmeat|poultry|fish)-(raw|cured)$", {"redmeat": "мяса", "poultry": "птицы", "fish": "рыбы"}),
    "porridge": ("каша", r"^grain-(spelt|rye|rice|flax|amaranth|sunflower)$",
                 {"spelt": "полбы", "rye": "ржи", "rice": "риса", "flax": "льна", "amaranth": "амаранта", "sunflower": "подсолнуха"}),
}


def supper_dishes(ctx, rt):
    """The dishes to cook today, in turn: the steward's agent's choice (handles_garden `supper`: brain/supper.json
    {"dish": recipe code, "day": the game day or null — every day}) unless the game refused its mix today, then the
    vegetable stew."""
    pick = ctl.read_json(os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "supper.json")) or {}
    day = rt.night_key(ctx)
    dish = pick.get("dish")
    if dish in SUPPER_DISHES and dish != "vegetablestew" and pick.get("day") in (None, day) \
            and rt.flag("supper-dish-failed") != day:
        return [dish, "vegetablestew"]
    return ["vegetablestew"]


def supper_what(dish, slots):
    """«похлёбка из лука и репы», «каша из полбы» for the board's supper."""
    ru, _rx, gen = SUPPER_DISHES[dish]
    names = sorted(set(gen.get(next((p for p in x.split("-") if p in gen), x.split("-")[-1]), x.split("-")[-1]) for x in slots))
    return "%s из %s" % (ru, " и ".join(names))


def supper(ctx, rt):
    """The steward's part: a pot, bowls and vegetables got together, the stew cooked at the village's fire and served
    into bowls, called aloud; then a bowl to each neighbour sitting at the fire who has none (the player's village:
    onions and turnips in the stores, no meat yet)."""
    import villageplaces
    h = ctx.hour()
    s = supper_today(ctx, rt)
    place = villageplaces.supper_place(ctx, s)
    fire = place["pos"] if place else None
    kitchen = villageplaces.kitchen(ctx) or fire
    ready = s or ctx.count(MEAL_BOWL) or ctx.count(COOKED_POT)
    destination = fire if ready else kitchen
    if h is None or not fire or not (SUPPER_COOK <= h < SUPPER_END):
        return
    pos = ctx.pos()
    if pos and math.dist([pos[0], pos[-1]], [destination[0], destination[-1]]) > 5:
        # A carried leftover in the forest is not supper at the village hearth. Return before
        # preparing/announcing the shared meal; personal hunger remains the ordinary needs job.
        yield Deed("supper-return", "принести ужин к общему столу" if ready else "к кухне для приготовления ужина",
                   ["travel", "%d,%d" % (destination[0], destination[-1])], ok=r"перегонами|arrived", quiet=True)
        return
    day = rt.night_key(ctx)
    others = [r for r in ctx.residents() if r != ctx.id and ctx.state(r).get("bot")]
    # A restart or a shortage of bowls can leave food in the pot. Finish serving it before
    # asking the Master for a new empty pot, ingredients or fuel.
    unusable_pot = time.time() < (rt.flag("supper-unusable-pot") or 0)
    if ctx.count(COOKED_POT) and ctx.count(EMPTY_BOWL) and not unusable_pot:
        def recovered(r2, c, msg):
            if supper_today(c, r2) or not re.search(r"served [1-9]", msg or ""):
                return
            supper_set(c, r2, {"day": rt.night_key(c), "t": round(time.time()),
                              "h": round(c.hour() or 0, 2), "fire": fire, "placeName": place["name"], "gather": place["gather"],
                              "by": c.id, "served": [], "what": "похлёбка из готового котелка"},
                       "%s: готовую похлёбку разлила по мискам" % c.name(c.id))
        yield Deed("supper-resume", "разлить готовый котелок по мискам", ["meal", "serve=true"],
                   ok=r"served [1-9]", done=recovered,
                   fail=lambda r2, c, msg: r2.set_flag("supper-unusable-pot", time.time() + 1800)
                   if "no edible cooked pot" in (msg or "") else None, quiet=True)
    if s:
        # Served: a bowl to each one at the fire (within 8 blocks of it) who has none and has not eaten yet.
        code, have = ctx.best(MEAL_BOWL)
        if not code:
            return
        # Population can outgrow the crockery. The cook keeps one portion too;
        # otherwise a new resident silently takes her dinner every evening.
        mm = mind_of(ctx)
        food_off = mm is not None and getattr(mm, "off", lambda k: False)("food")    # сытость выключена админом: сама не ест
        needs_own = rt.flag("supper-ate") != day and not food_off
        if needs_own and have <= 1:
            yield Deed("supper-eat", "поужинать со всеми", ["eat", "what=" + code], ok=r"^ate ",
                       done=lambda r2, c, msg: r2.set_flag("supper-ate", rt.night_key(c)),
                       fail=lambda r2, c, msg: r2.set_flag("supper-ate", rt.night_key(c)) if "full" in (msg or "") else None)
            return
        for r in others:
            p = ctx.pos(r)
            if r in (s.get("served") or []) or not p or math.dist([p[0], p[-1]], [fire[0], fire[-1]]) > 8:
                continue
            if ctx.count(MEAL_BOWL, r):
                continue

            def served(r2, c, msg, r=r):
                s2 = supper_today(c, r2) or {}
                s2["served"] = sorted(set((s2.get("served") or []) + [r]))
                supper_set(c, r2, s2)
            yield Deed("supper-serve-%d" % r, "подать ужин: %s" % ctx.name(r), ["give", "player=" + ctx.name(r), "list=%s:1" % code],
                       ok=r"gave", done=served, quiet=True)
            return
        # A player at the fire (a guest: the player and his friends) gets a bowl too, once a supper — at his feet, as a
        # player hands a thing to another (11.10: «живая деревня» — the hostess treats a guest).
        for pl in ctx.state().get("players") or []:
            pp = pl.get("pos")
            if not pp or pl.get("name") in (s.get("guests") or []) or math.dist([pp[0], pp[-1]], [fire[0], fire[-1]]) > 8:
                continue
            if ctx.count(MEAL_BOWL) <= (0 if rt.flag("supper-ate") == day or food_off else 1):
                break                           # (her own bowl first: a hostess eats with them)

            def treated(r2, c, msg, who=pl["name"]):
                s2 = supper_today(c, r2) or {}
                s2["guests"] = sorted(set((s2.get("guests") or []) + [who]))
                supper_set(c, r2, s2)
                if r2.brain:
                    r2.brain.take({"type": "mind", "t": time.time(), "msg":
                                   "[ужин] Ты подала миску гостю %s у общего стола. Если хочешь, обратись к нему своими словами; "
                                   "не обещай еды, которой уже нет." % who})
            yield Deed("supper-guest-" + pl["name"], "угостить гостя: %s" % pl["name"],
                       ["give", "player=" + pl["name"], "list=%s:1" % code],
                       ok=r"gave", done=treated, quiet=True)
            return
        # Her own bowl: eaten with the others (once the others have theirs, or an hour and a half after the call).
        waited = h - float(s.get("h") or h) >= 1.5
        everyone = len(s.get("served") or []) >= len([r for r in others if ctx.pos(r)])
        if rt.flag("supper-ate") != day and not food_off and (everyone or waited or h >= 18.5):
            yield Deed("supper-eat", "поужинать со всеми", ["eat", "what=" + code], ok=r"^ate ",
                       done=lambda r2, c, msg: r2.set_flag("supper-ate", rt.night_key(c)),
                       fail=lambda r2, c, msg: r2.set_flag("supper-ate", rt.night_key(c)) if "full" in (msg or "") else None)
        # Meanwhile she sits by the fire with the pot, waiting for the neighbours (a while; the bowls keep).
        if not everyone and not waited:
            yield Deed("supper-wait", "ждать соседей к ужину у общего стола", villageplaces.rest_args(place, 0.3),
                       quiet=True)
        return
    if h >= 18.5 or rt.flag("supper-skip") == day:
        return                                  # too late to start cooking today
    servings = min(6, 1 + len(others))
    fx, fz = fire[0], fire[-1]
    # A want of a pot or bowls she has by now (brought on a bill, not against the want): taken off the board.
    for item, rx, needed in (("claypot-earthyorange-fired", EMPTY_POT, 1), ("bowl-earthyorange-fired", EMPTY_BOWL, servings)):
        if ctx.count(rx) >= needed and any(w["for"] == ctx.id and w["item"] == item for w in ctx.view["wants"]):
            yield Deed("unwant-" + item, "снять просьбу: %s (уже есть)" % item, fn=lambda c, item=item: village.drop_want(c.data, c.id, item),
                       quiet=True, night=True)
            return
    if ctx.count(MEAL_BOWL) > 0:
        # Yesterday's bowls still full (nobody came): served again, nothing new cooked.
        yield Deed("supper-left", "ужин из вчерашних мисок", fn=lambda c: supper_set(
            c, rt, {"day": rt.night_key(c), "t": round(time.time()), "h": round(c.hour() or 0, 2), "fire": fire, "placeName": place["name"], "gather": place["gather"], "by": c.id,
                    "served": [], "what": "вчерашняя похлёбка"}, "%s: ужин у общего стола (вчерашняя похлёбка)" % c.name(c.id)), quiet=True)
        return
    if ctx.count(COOKED_POT) and not unusable_pot:
        if not ctx.count(EMPTY_BOWL):
            d = from_store(ctx, "bowl-earthyorange-fired", servings)
            if d:
                yield d
            else:
                w = want_once(ctx, "bowl-earthyorange-fired", servings, "разлить уже готовую похлёбку")
                if w:
                    yield w
        return
    # The pot, the bowls, the vegetables (asked of the Master or taken from the stores).
    if not ctx.count(EMPTY_POT):
        import homes
        d = homes.fetch(ctx, EMPTY_POT, 1, "котелок к ужину")      # set down at home or in a store (homes.kit_down)
        if d:
            yield d
            return
        w = want_once(ctx, "claypot-earthyorange-fired", 1, "котелок для общего ужина")
        if w:
            yield w
        return
    bowls = ctx.count(EMPTY_BOWL)
    if bowls < servings:
        try:
            import stocks
            _pos, stored = stocks.store_with("bowl-", 1, near=ctx.pos(), area="village-%s" % ctx.vid)
        except Exception:      # noqa: BLE001
            stored = 0
        if not bowls and not stored:
            w = want_once(ctx, "bowl-earthyorange-fired", servings, "миски для общего ужина у общего стола")
            if w:
                yield w
            return
        if not stored:
            w = want_once(ctx, "bowl-earthyorange-fired", servings - bowls, "добавить миски: ужин каждому жителю, включая хозяйку")
            if w:
                yield w
            servings = bowls            # as much as goes into the bowls: the pot comes back empty for tomorrow
    if ctx.count(r"^firewood$") < 8:
        # The pot boils on 8 logs of firewood from the bag (the meal order takes them from chests only): from the
        # woodshed's piles (the census), else asked of the neighbours (11.10: «I need 8 firewood and have 0»).
        d = from_store(ctx, "firewood", 12)
        if d:
            yield d
            return
        w = own_firewood(ctx) or want_once(ctx, "firewood", 8, "на котёл для общего ужина")
        if w:
            yield w
        return
    import mealstock
    # The dish: the steward's agent's choice first (supper_dishes), the vegetable stew when there is too little for it.
    for dish in supper_dishes(ctx, rt):
        rx = SUPPER_DISHES[dish][1]
        stacks = mealstock.free_stacks(ctx, rx)
        veg = sum(n for n, code in stacks)
        if veg >= 2 * servings:
            break
        d = mealstock.supply(ctx, rx, 2 * servings - veg + 2)
        if d:
            yield d
            return
        if veg >= 2:
            servings = veg // 2
            break
    else:
        rt.set_flag("supper-skip", day)     # nothing to cook today: the agent hears of it from the board (no supper)
        return
    # The two slots of a stew, each filled from one stack of the bag (stacks of other freshness do not join in the pot:
    # 11.10 «no meal comes of …»): the biggest stacks, and as many servings as both slots can take.
    if not stacks:
        return
    if len(stacks) == 1:
        servings = min(servings, stacks[0][0] // 2)
        slots = [stacks[0][1]] * 2
    else:
        a1, a2 = stacks[0], stacks[1]
        servings = min(servings, max(min(a1[0], a2[0]), a1[0] // 2))
        slots = [a1[1], a2[1]] if min(a1[0], a2[0]) >= a1[0] // 2 else [a1[1]] * 2
    if servings < 1:
        return

    def cooked(r2, c, msg):
        r2.set_flag("supper-unusable-pot", 0)
        village.set_done(c.data, c.vid, "supperCount", int(c.done("supperCount") or 0) + 1)
        feast = feast_reason(c)
        supper_set(c, r2, {"day": rt.night_key(c), "t": round(time.time()), "h": round(c.hour() or 0, 2), "fire": fire, "placeName": place["name"], "gather": place["gather"], "by": c.id, "served": [],
                           "what": supper_what(dish, slots), "dish": dish, "feast": feast},
                   "%s: %s у общего стола готов" % (c.name(c.id), "праздничный ужин (%s)" % feast if feast else "ужин"))

    def uncooked(r2, c, msg):
        # No meal of this mix (the game's recipe would not take it): the chosen dish is let go for today, the stew is
        # tried next; the stew itself — no supper today.
        if "no meal comes" in (msg or ""):
            r2.set_flag("supper-dish-failed" if dish != "vegetablestew" else "supper-skip", rt.night_key(c))
    yield Deed("supper-cook", "сварить ужин на всех%s: мисок — %d" % (
                   "" if dish == "vegetablestew" else " (%s)" % SUPPER_DISHES[dish][0], servings),
               ["meal", "slots=" + json.dumps(slots), "servings=%d" % servings, "bowls=true", "x=%d" % kitchen[0], "z=%d" % kitchen[-1]],
               ok=r"cooked ", done=cooked, fail=uncooked)

def supper_host(ctx, rt):
    """The cook with a supper on: the call, the serving and her own bowl come before a nap or leisure (a hostess does not
    doze off with the pot on the fire); the cooking itself is the role's work (steward)."""
    s = supper_today(ctx, rt)
    if s and s.get("by") == ctx.id:
        yield from supper_call(ctx, rt)
        yield from supper(ctx, rt)


def supper_call(ctx, rt):
    """Offer the model a social occasion once; the routine never writes the character's dialogue."""
    s = supper_today(ctx, rt)
    if not s or s.get("by") != ctx.id or s.get("called") or not ctx.count(MEAL_BOWL):
        return
    import villageplaces
    place = villageplaces.supper_place(ctx, s)
    fire, pos = (place["pos"] if place else None), ctx.pos()
    if not fire or not pos or math.dist([pos[0], pos[-1]], [fire[0], fire[-1]]) > 8:
        return

    def called(c):
        if rt.brain is None:
            return
        s2 = supper_today(c, rt) or {}
        rt.brain.take({"type": "mind", "t": time.time(), "msg":
                       "[ужин] Место: " + place["name"] + " " + str(fire) + ". У общего стола готов ужин: %s. %sПридумай приглашение от своего лица "
                       "(say to=near), можешь лично позвать соседа. Распорядок сам подаст миски. "
                       "Порций может быть меньше числа гостей — не обещай всем по миске." %
                       (s2.get("what") or "похлёбка", "Повод: %s. " % s2["feast"] if s2.get("feast") else "")})
        s2["called"] = True
        supper_set(c, rt, s2)
    yield Deed("supper-call", "повод поговорить: ужин у общего стола", fn=called, quiet=True)


SHARE_KEEP = 24             # of a kind of food the steward keeps in her bag for the supper and the pickling; the rest is shared
FOOD_STOCK = 2              # pieces of food a resident the village's stores keep ahead (steward, share_food: e251)
SHORT_KEEP = 3              # pieces of food the steward keeps for herself while the village is short of food (e400)
SHORT_NEAR = 64             # this near the village's centre she carries it to the stores (out on a hunt: when back)


def food_short(ctx):
    """The village short of food: its budget on the board (food_watch) under FOOD_FAR_DAYS days, or someone asking for
    food."""
    if any(w["item"] == "food" for w in ctx.view["wants"]):
        return True
    budget = ctx.done("food-budget")
    days = budget.get("days") if isinstance(budget, dict) else None
    return days is not None and days < FOOD_FAR_DAYS


SHORT_CARRY = 10            # ready food over her own few she carries home from afar while the village is short (e417)


def food_spare(ctx, keep_n=SHORT_KEEP):
    """The ready food in the bot's bag over its own few pieces: ({code: spare}, {code: kept}) — the most filling keep_n
    kept (a piece of meat before a berry), and what a deal of its holds."""
    import foodbudget
    counts = {}
    for i in ctx.body().get("bag") or []:
        code = i.get("code") or ""
        if FOOD.match(code) and not code.startswith(("bowl-", "pie")):
            counts[code] = counts.get(code, 0) + int(i.get("n") or 0)
    keep, left = {}, keep_n
    for code in sorted(counts, key=lambda k: -foodbudget.value(k)):
        keep[code] = min(left, counts[code])
        left -= keep[code]
    try:
        import sales
        for code in counts:
            keep[code] = max(keep[code], sales.keep(ctx, code))
    except Exception:      # noqa: BLE001
        pass
    return {code: n - keep[code] for code, n in counts.items() if n > keep[code]}, keep


def share_food_short(ctx, rt):
    """The village short of food: the steward's own food beyond a meal or two into the village's stores, where every
    hungry neighbour's getfood finds it (20.10 e400 Смоляной Бор: food for 0.4 days, Твердислав at 32 %, Богумила at the
    fire with 14 blueberries and 10 roasted roots in her bag — «своей еды почти нет»; only the overseer's word twice
    moved her, and the berries stayed). Before the evening at the fire and the nap, by night too; the most filling few
    kept, the rest a kind at a time, the most first; a neighbour near and hungry is fed first (feed_hungry).
    The ready food goes to the stores before more is roasted, and the roast waits for a nap the tiredness wants (20.10
    e417 12:40 Богумила with redmeat-cooked ×51 in her bag roasted 12 more at 0 % rest, «еды мало», the neighbours at 53 %,
    till the overseer's word); out on a far hunt with a load of meat she comes home with it (e411 11:35: an elk's 11 raw
    and straight on to a hare, the village with food for a day)."""
    if ctx.kind() != "S" or not food_short(ctx):
        return
    now = time.time()
    c, pos = ctx.center(), ctx.pos()
    raw, k = ctx.best(RAW_MEAT)
    spare, keep = food_spare(ctx)
    if c and pos and math.dist([pos[0], pos[-1]], [c[0], c[-1]]) > SHORT_NEAR:
        import huntwork
        load = ctx.count(RAW_MEAT)
        # (only for what she can do at home now: a full store's putaway or a failed roast waits there, not walked to and fro)
        roast = load >= huntwork.RAW_HOME and now >= float(rt.flag("short-roast-at") or 0)
        store = sum(spare.values()) >= SHORT_CARRY and now >= float(rt.flag("share-short-at") or 0)
        if (roast or store) and now >= float(rt.flag("short-home-at") or 0):
            yield Deed("short-home", "еды мало — нести добычу в деревню (сырого %d, готового сверх своего %d)" % (
                           load, sum(spare.values())), ["travel", "%d,%d" % (c[0], c[-1])], quiet=True,
                       fail=lambda r2, c2, msg: r2.set_flag("short-home-at", time.time() + 900))
        return
    if spare and now >= float(rt.flag("share-short-at") or 0):
        code, n = max(spare.items(), key=lambda kv: kv[1])
        yield Deed("share-food-short", "еды мало — в общий запас: %s ×%d (себе — %d)" % (code, n, keep[code]),
                   ["putaway", code, "n=%d" % n], ok=r"put [1-9]|положил", night=True, quiet=True,
                   done=lambda r2, c2, msg: r2.set_flag("share-short-at", time.time() + 20),
                   fail=lambda r2, c2, msg: r2.set_flag("share-short-at", time.time() + 600))
    m = mind_of(ctx)
    tired = m is not None and m.wants() == "sleep"
    if raw and k >= 2 and not tired and now >= float(rt.flag("short-roast-at") or 0):
        # The hunt's meat roasted at the village's fire before it spoils, then into the stores as the rest (20.10 11:31
        # Богумила back from the far hunt with redmeat-raw ×24 and roasted roots in her bag: the hunger's roast waits for
        # her own hunger with nothing cooked).
        d = roast_firewood(ctx, k, "пожарить мясо с охоты")
        if d:
            yield d
        yield Deed("short-roast", "еды мало — пожарить мясо с охоты (%d)" % k, ["cook", "what=" + raw], night=True,
                   ok=r"roasted (?!nothing)", fail=lambda r2, c2, msg: (cook_failed(r2, c2, msg),
                                                                       r2.set_flag("short-roast-at", time.time() + 1800)))


def share_food(ctx, rt):
    """The steward's food above her own need into the village's stores, where the census (and so every neighbour's getfood)
    sees it: 12.10 she carried 94 carrots while the neighbours went hungry, their getfood finding no food in any store.
    One kind at a time, at most every half hour."""
    if time.time() - (rt.flag("share-food-at") or 0) < 1800:
        return
    counts = {}
    for i in ctx.body().get("bag") or []:
        code = i.get("code") or ""
        if FOOD.match(code) and not code.startswith(("bowl-", "pie")):
            counts[code] = counts.get(code, 0) + int(i.get("n") or 0)
    if not counts:
        return
    code, n = max(counts.items(), key=lambda kv: kv[1])
    # The stores short of food (no supper, no pickling: a stone-age village): she keeps what her own roasting keeps going
    # for, the rest goes to the stock (e251; with SHARE_KEEP 24 over her roasting's 16 nothing was ever shared).
    base = SHARE_KEEP if stored_food(ctx) >= FOOD_STOCK * len(ctx.residents()) else min(SHARE_KEEP, 4 + len(ctx.residents()))
    try:
        import sales
        keep = max(base, sales.keep(ctx, code))      # what a deal of hers holds stays too
    except Exception:      # noqa: BLE001
        keep = base
    if n <= keep:
        return
    yield Deed("share-food", "отнести в общий запас: %s ×%d (себе — %d)" % (code, n - keep, keep),
               ["putaway", code, "n=%d" % (n - keep)], ok=r"put [1-9]|положил", night=True,
               done=lambda r2, c2, msg: r2.set_flag("share-food-at", time.time()),
               fail=lambda r2, c2, msg: r2.set_flag("share-food-at", time.time()))


def kitchen_order(ctx, rt):
    """The kitchen's vessels keep the food (a vessel keeps it fresher; 11.10 the four vessels by the centre were full of
    logs, stones and roofing): what is not food goes to the storehouse (movestore … skip=food), a vessel at a time, at
    most every half hour; the food in the storehouse's chests comes to the vessels by the putaway."""
    if time.time() - (rt.flag("kitchen-at") or 0) < 1800 or ctx.used() > 12:
        return
    try:
        import stocks
        c = stocks.census(ctx.data)
    except Exception:      # noqa: BLE001
        return
    if not any("склад-дом" in (st.get("holds") or "") for st in ctx.view["stores"]):
        return
    area = next((a for a in c.get("areas") or [] if a.get("key") == "village-%s" % ctx.vid), None)
    best = None
    for st in (area or {}).get("stores") or []:
        if st.get("kind") != "storagevessel":
            continue
        other = sum(n for code, n in (st.get("items") or {}).items() if not re.match(macros_food(), code))
        if other and (best is None or other > best[0]):
            best = (other, st["pos"])
    if not best:
        return
    pos = best[1]
    yield Deed("kitchen-order", "кувшины — под еду: вынести лишнее в склад-дом (%d)" % best[0],
               ["movestore", "%d,%d,%d" % tuple(pos[:3]), "to=склад-дом", "skip=food"], ok=r"перенос|put \d",
               done=lambda r2, c2, msg: r2.set_flag("kitchen-at", time.time()),
               fail=lambda r2, c2, msg: r2.set_flag("kitchen-at", time.time()), quiet=True)


# ---- the steward's kitchen and yard: a barrel for pickling, a bucket, chickens caught for a coop (11.10) ----
# As a player of 1.22 keeps a household: vegetables pickled in brine (water and salt) keep through the winter; chickens
# are caught in a reed basket trap baited with grain and let out in a coop; the coop is the carpenter's (a project).

PICKLE = r"^vegetable-(onion|turnip|carrot|cabbage|parsnip|pumpkin)$"
CHICKEN_BAIT = r"^grain-"


def kitchen_spot(ctx):
    """Where the kitchen barrel stands: two blocks west of the first store of the village (the vessels at the centre)."""
    st = next((s for s in ctx.view["stores"] if s.get("pos")), None)
    if not st:
        return None
    x, y, z = st["pos"][:3]
    return [x - 2, y, z]


def water_spot(ctx):
    """The nearest water the scouts found (the board's finds), or None."""
    c = ctx.pos() or ctx.center()
    ws = ((ctx.view.get("finds") or {}).get("water") if isinstance(ctx.view.get("finds"), dict) else None) or []
    ws = [w["pos"] for w in ws if w.get("pos")]
    return min(ws, key=lambda p: math.dist([p[0], p[-1]], [c[0], c[-1]])) if ws else None


def husbandry(ctx, rt):
    """The kitchen barrel made and set by the stores; with salt (from a player) a brine and the vegetables pickled, taken
    out when done; chickens round about (the mod's animals) caught for the coop once there is grain for bait and a coop
    stands (asked of the carpenter first)."""
    if ctx.state().get("barrelProcess") == 1:
        import preserving
        yield from preserving.offer(ctx, rt)
    else:
        barrel = rt.flag("barrel-at")
        if not barrel:
            spot = kitchen_spot(ctx)
            if spot and ctx.count(r"^barrel$") == 0:
                if ctx.count(r"^plank-") < 3:
                    d = from_store(ctx, "plank", 3)
                    if d:
                        yield d
                    return
                if ctx.count(r"^stick$") < 4:
                    d = gather(ctx, "stick", 4)
                    if d:
                        yield d
                    return
                yield Deed("barrel-craft", "сделать бочку для засолки", ["craft", "what=barrel", "n=1"], night=True)
                return
            if spot:
                yield Deed("barrel-set", "поставить бочку у склада", ["build", "what=barrel", "cells=" + json.dumps([spot])],
                           ok=r"placed 1|were there already",
                           done=lambda r, c, msg, spot=spot: (r.set_flag("barrel-at", spot),
                                                             village.diary_add(c.data, c.id, "поставила бочку для засолки у склада (%d %d %d)" % tuple(spot))))
            return
        # Pickling: brine of water and salt, then the vegetables, sealed for two weeks (as a player does it).
        salt = ctx.count(r"^salt$")
        pk = rt.flag("pickle") or {}
        if pk.get("sealed") and time.time() - pk["sealed"] > 336 * 120 + 300:     # 336 game hours = 11.2 real hours
            yield Deed("pickle-take", "достать соленья из бочки", ["barrel", "pos=%d,%d,%d" % tuple(barrel), "take=true"], ok=r"took [1-9]",
                       done=lambda r, c, msg: (r.set_flag("pickle", None), r.set_flag("pickled-once", time.time())))
            return
        if salt and not pk.get("sealed") and ctx.count(PICKLE) >= 4:
            n = min(ctx.count(PICKLE), 2 * salt, 10)
            if not pk.get("brine"):
                if not ctx.count(r"^woodbucket"):
                    if ctx.count(r"^plank-") < 5 or not ctx.count(r"^(rope|flaxtwine)$"):
                        w = want_once(ctx, "rope", 1, "на ведро: засолка") if not ctx.count(r"^(rope|flaxtwine)$") else from_store(ctx, "plank", 5)
                        if w:
                            yield w
                        return
                    yield Deed("bucket-craft", "сделать ведро", ["craft", "what=woodbucket", "n=1"], night=True)
                    return
                ws = water_spot(ctx)
                if ws and rt.flag("bucket-full") != rt.night_key(ctx):
                    yield Deed("bucket-fill", "набрать воды в ведро", ["water", "what=woodbucket", "at=%d,%d,%d" % tuple(ws)], ok=r"fill|litre|L ",
                               done=lambda r, c, msg: r.set_flag("bucket-full", r.night_key(c)), quiet=True)
                    return
                yield Deed("pickle-brine", "рассол в бочке: вода и соль", ["barrel", "pos=%d,%d,%d" % tuple(barrel), "water=%d" % n,
                                                                           "put=salt:%d" % max(1, (n + 1) // 2)],
                           ok=r"brine", done=lambda r, c, msg: r.set_flag("pickle", {"brine": time.time()}))
                return
            code, _ = ctx.best(PICKLE)
            yield Deed("pickle-seal", "засолить %s в бочке" % VEG_RU.get(code.split("-")[-1], code), ["barrel", "pos=%d,%d,%d" % tuple(barrel),
                                                                                              "put=%s:%d" % (code, n), "seal=true"],
                       ok=r"sealed", done=lambda r, c, msg: r.set_flag("pickle", {"sealed": time.time(), "what": code}))
            return
    # Chickens: only when there is grain to bait them and a coop to let them out in.
    coop = next((p for p in ctx.view.get("projects") or [] if p.get("kind") == "coop" and p.get("state") != "dropped"), None)
    if time.time() - (rt.flag("animals-at") or 0) > 3600:
        def seen(r, c, msg):
            r.set_flag("animals-at", time.time())
            m = re.search(r"chicken-\w+ x\d+ \(nearest \d+ m at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)", msg or "")
            r.set_flag("chickens", [int(float(v)) for v in m.groups()] if m else None)
            # Game for the pot (not the hens: those are caught for the coop).
            # (13.11 «Проба» e40: the first of the look was taken, a fox, for a hunter with a flint knife and no spear — huntwork
            # weighs the game as a player does: the weapon, the health, what bites back, no kind a hunt failed on lately)
            import huntwork
            seen_game = [g for g in huntwork.games(msg, {}, c.pos(), ctx=c, rt=r) if g[0] != "chicken"]
            r.set_flag("game", seen_game[0] if seen_game else None)
        yield Deed("animals-look", "посмотреть, кто водится вокруг", ["animals", "r=96"], done=seen,
                   fail=lambda r, c, msg: (r.set_flag("animals-at", time.time()), r.set_flag("chickens", None)), quiet=True, night=True)
        return
    # Meat: what was hunted roasted at the village's fire; a hunt every two game days when game is about (winter food).
    raw, _ = ctx.best(r"^(redmeat|bushmeat|poultry)-raw$")
    if raw and ctx.done("campfire"):
        pieces = ctx.count(r"^" + re.escape(raw) + "$")
        d = roast_firewood(ctx, pieces, "зажарить мясо")
        if d:
            yield d
            return
        if ctx.count(r"^firewood$") >= roast_fuel(pieces):
            yield Deed("meat-roast", "зажарить мясо у костра деревни", ["cook", "what=" + raw], ok=r"roast|cooked|жар",
                       fail=cook_failed)
        return
    game = rt.flag("game")
    # (e40: the order went out with a knife and no weapon, at a fox, and failed ×7 — each time again after one game day; now
    # the hunter is weighed again at the deed (huntwork.weigh), and a failure doubles the wait, up to four turns)
    wait = float(rt.flag("hunt-wait") or 2 * 2880)
    if game and ctx.has("knife") and time.time() - (rt.flag("hunt-at") or 0) > wait:
        # Game about and no weapon: the spear is made (of flint or another hard stone), as a player makes one — not left at
        # «нужно копьё» (19.11 «Проба»); the hunt itself comes on the next look
        import huntwork
        if not huntwork.armed(ctx):
            for d in huntwork.spear_deeds(ctx, rt)[:1]:
                yield d
                return
    if (game and time.time() - (rt.flag("hunt-at") or 0) > wait and ctx.has("knife")
            and not huntwork_weigh(ctx, game[0]) and not huntwork_skipped(rt, game[0])):
        def hunt_failed(r, c, msg, kind=game[0]):
            r.set_flag("hunt-at", time.time())
            r.set_flag("hunt-wait", min(wait * 2, 8 * 2880))
            if not re.search(r"got away", msg or ""):
                huntwork_skip(r, kind)

        def hunt_done(r, c, msg):
            r.set_flag("hunt-at", time.time())
            r.set_flag("hunt-wait", 2 * 2880)
            village.diary_add(c.data, c.id, "охота: " + (msg or "")[:90])
        yield Deed("hunt", "охота: %s" % {"hare": "заяц", "deer": "олень", "goat": "козёл", "sheep": "дикая овца", "fox": "лиса",
                                         "raccoon": "енот", "gazelle": "газель", "moose": "лось", "elk": "лось"}.get(game[0], game[0]),
                   ["hunt", "what=" + game[0], "x=%d" % game[1], "z=%d" % game[3], "r=48"], ok=r"hunted",
                   done=hunt_done, fail=hunt_failed)
        return
    # Livestock as players get it (02.11, livestock.py): pits with a trough of bait by the animals' ground, the caught
    # pigs and hens kept there and fed, the eggs taken (from the coop's hen boxes too), a fence round a garden with hares.
    import livestock
    try:
        for d in livestock.plan(ctx, rt):
            yield d
            return
    except (livestock.Cannot, livestock.Waiting):
        pass
    hens = rt.flag("chickens")
    if hens and coop is None and stage_ok(ctx, 3):
        yield Deed("coop-order", "заказать курятник", fn=lambda c: village.project_add(
            c.data, c.vid, c.id, "coop", "Курятник", why="куры водятся рядом — поймать их в корзину-ловушку и держать ради яиц",
            prio=3, fill=["henbox", "trough"], who=c.name(c.id)), quiet=True)
        return
    if not hens or not coop or coop.get("state") != "done":
        return
    caught = [c for c, n in ctx.bag() if re.match(r"^stationarybasket-", c)]
    at = coop.get("at")
    if caught and at and time.time() - (rt.flag("release-at") or 0) > 600:
        yield Deed("hens-release", "выпустить кур в курятник", ["release", "x=%d" % (at[0] + 2), "z=%d" % (at[-1] + 2)], ok=r"let out",
                   done=lambda r, c, msg: r.set_flag("release-at", time.time()), fail=lambda r, c, msg: r.set_flag("release-at", time.time()))
        return
    # Only traps she has set (13.10 «no traps of mine within 96 m» every half hour: none was ever set).
    if (rt.flag("traps-set") or 0) > 0 and time.time() - (rt.flag("traps-at") or 0) > 1800:
        yield Deed("traps-check", "проверить ловушки", ["traps", "take=true", "r=96"], ok=r"traps:",
                   done=lambda r, c, msg: r.set_flag("traps-at", time.time()), fail=lambda r, c, msg: r.set_flag("traps-at", time.time()),
                   quiet=True)
        return
    if ctx.count(CHICKEN_BAIT) and ctx.count(r"^baskettrap-") and (rt.flag("traps-set") or 0) < 2:
        yield Deed("trap-set", "поставить ловушку на кур", ["trap", "what=small", "bait=grain-", "x=%d" % hens[0], "z=%d" % hens[-1], "r=6"],
                   ok=r"set a", done=lambda r, c, msg: r.set_flag("traps-set", (r.flag("traps-set") or 0) + 1))
        return
    if ctx.count(CHICKEN_BAIT) and not ctx.count(r"^baskettrap-") and ctx.count(r"^stationarybasket-") and ctx.count(r"^stick$"):
        yield Deed("trap-craft", "сделать корзину-ловушку", ["craft", "what=baskettrap-reed", "n=1"], night=True)


def supper_hall(ctx, rt):
    """Once the suppers are a habit (two cooked), a roof over them: the steward orders a shelter by the village's fire
    (the carpenter's project) and, when it stands, sets a table of planks under it — the village's dining place."""
    import villageplaces
    yield from villageplaces.civic_projects(ctx, rt)
    if int(ctx.done("supperCount") or 0) < 2:
        return
    hall = next((p for p in ctx.view.get("projects") or [] if p.get("kind") == "shelter" and "ужин" in (p.get("title") or "").lower()
                 and p.get("state") != "dropped"), None)
    fire = ctx.done("campfire")
    if hall is None:
        if fire:
            yield Deed("hall-order", "заказать навес для ужинов у костра", fn=lambda c: village.project_add(
                c.data, c.vid, c.id, "shelter", "Навес для ужинов", why="ужинаем у костра каждый вечер — нужна крыша и общий стол",
                prio=3, near=[fire[0], fire[-1]], ring="центр", fill=["table"], who=c.name(c.id)), quiet=True)
        return
    if hall.get("state") != "done" or rt.flag("hall-table") or not hall.get("at"):
        return
    plan = ctl.read_json(os.path.join(plans_of(ctx, hall.get("builder") or ""), "%s.json" % hall.get("plan"))) or {}
    o, size = plan.get("origin"), plan.get("size")
    if not o or not size:
        return
    cell = [o[0] + size[0] // 2, o[1], o[2] + size[1] // 2]
    if not ctx.count(r"^table-"):
        if ctx.count(r"^plank-") < 7:
            d = from_store(ctx, "plank", 7)
            if d:
                yield d
            return
        yield Deed("table-craft", "сколотить стол для ужинов", ["craft", "what=table-normal", "n=1"], night=True)
        return
    yield Deed("table-set", "поставить стол под навесом", ["build", "what=table-normal", "cells=" + json.dumps([cell])], ok=r"placed 1|already",
               done=lambda r, c, msg: (r.set_flag("hall-table", cell), village.diary_add(c.data, c.id, "поставила общий стол под навесом для ужинов")))


def cellar_move(ctx, rt):
    """The cellar moved (the carpenter's project; done cellar-old on the board): the food of the old one carried into the
    new one's vessels, a bagful at a time (macros cellarmove); when the old is empty, the board says so (cellar-old-empty)
    and the carpenter takes it down."""
    old, new = ctx.done("cellar-old"), ctx.done("cellar")
    if not isinstance(old, dict) or not isinstance(new, dict) or ctx.done("cellar-old-empty"):
        return
    if time.time() - (rt.flag("cellarmove-at") or 0) < 600 or ctx.used() > 10:
        return

    def emptied(r, c, msg):
        r.set_flag("cellarmove-at", time.time())
        if "пуст" in (msg or ""):
            village.set_done(c.data, c.vid, "cellar-old-empty", round(time.time()), c.name(c.id), "старый погреб пуст — вся еда в новом")
            village.diary_add(c.data, c.id, "перенесла всю еду из старого погреба в новый, у своего дома")
    yield Deed("cellar-move", "перенести еду в новый погреб", ["cellarmove"], ok=r"погреб: еда", done=emptied, fail=emptied)


def neighbour_baskets(ctx, rt):
    """A reed basket woven for a neighbour who carries none (11.10: Тихон's bag full, no basket; the steward weaves:
    10 cattail tops, 3 more places on the back), handed to him — his routine puts it on. Tops from the stores or cut."""
    for r in ctx.residents():
        if r == ctx.id or not ctx.state(r).get("bot"):
            continue
        gear = (ctx.body(r).get("gear") or [])
        if sum(1 for g in gear if str(g).startswith(("basket-", "backpack-"))) >= 2 or ctx.count(r"^(basket|backpack)-", r):
            continue
        if rt.flag("basket-for-%d" % r) and time.time() - rt.flag("basket-for-%d" % r) < 3 * 3600:
            continue
        name = ctx.name(r)
        if ctx.count(r"^basket-normal-reed$"):
            yield Deed("basket-give-%d" % r, "подарить корзину: %s" % name, ["give", "player=" + name, "list=basket-normal-reed:1"], ok=r"gave",
                       done=lambda r2, c, msg, r=r: (r2.set_flag("basket-for-%d" % r, time.time()), r2.set_flag("basket-woven-for", None),
                                                     village.diary_add(c.data, c.id, "сплела корзину и подарила: %s" % c.name(r))))
            return
        if ctx.count(r"^cattailtops$") >= 10:
            yield Deed("basket-weave", "сплести корзину за спину для %s" % name, ["craft", "what=basket-normal-reed", "n=1"], night=True,
                       done=lambda r2, c, msg, r=r: r2.set_flag("basket-woven-for", [r, time.time()]))
            return
        d = from_store(ctx, "cattailtops", 10 - ctx.count(r"^cattailtops$"))
        if d:
            yield d
            return
        d = reed_tops_deed(ctx, rt, "нарезать рогоза на корзину для %s" % name)
        if d:
            yield d
        return


SACK_AGAIN = 3 * 3600      # a sack given to a resident: the next one for it not before this


def neighbour_sacks(ctx, rt):
    """A linen sack (5 places on the back; the village's purpose — efficiency, 12.10: «больше переносить за раз,
    меньше ходить») for the resident with the fewest bag places who has a place for a bag free — the steward too, one at
    a time. Game recipes: 4 flax fibers → twine, 4 twine → linen, linen + twine → a sack (20 fibers); every step is an
    order the mod has (restock, craft, give; the owner's routine puts it on with wear). Begun only when the bag and the
    village's stores hold enough for the whole sack (research/efficiency/bags.md)."""
    import efficiency
    pick = []
    for r in ctx.residents():
        body = ctx.body(r)
        cap = efficiency.capacity(body) if body else None
        if not cap or cap["holders"] <= 0 or ctx.count(r"^(basket-|hunterbackpack|linensack|backpack-)", r):
            continue                        # (a bag lies in its bag already: its own routine puts it on)
        if r != ctx.id and time.time() - (rt.flag("sack-for-%d" % r) or 0) < SACK_AGAIN:
            continue
        pick.append((cap["cap"], r))
    if not pick:
        return
    r = min(pick)[1]
    name = ctx.name(r)

    def given(r2, c, msg, r=r):
        r2.set_flag("sack-for-%d" % r, time.time())
        village.diary_add(c.data, c.id, "сшила льняной мешок и подарила: %s" % c.name(r))
    free = r == ctx.id or handoffs.can_receive(ctx.state(r))
    if ctx.count(r"^linensack$"):
        if r != ctx.id and free:
            yield Deed("sack-give-%d" % r, "подарить льняной мешок: %s" % name, ["give", "player=" + name, "list=linensack:1"],
                       ok=r"gave", hold=r, done=given)
        return
    linen, twine, fibers = ctx.count(r"^linen-"), ctx.count(r"^flaxtwine$"), ctx.count(r"^flaxfibers$")
    want_twine = 1 if linen else 5
    if linen and twine:
        if r == ctx.id:
            yield Deed("sack-make", "сшить себе льняной мешок", ["craft", "what=linensack", "n=1"], night=True, ok=r"crafted [1-9]")
        elif free:
            # Sewn and handed over as one order: a sack left in her bag would go on her own back (her wear comes first).
            steps = [{"do": "craft", "what": "linensack", "n": 1}, {"do": "give", "player": name, "list": "linensack:1"}]
            yield Deed("sack-make-%d" % r, "сшить льняной мешок и подарить: %s" % name,
                       ["seq", "steps=" + json.dumps(steps, ensure_ascii=False, separators=(",", ":")),
                        "label=мешок для %s" % name], ok=r"give: gave", hold=r, done=given)
        return
    if not linen and twine >= 4:
        # (not «linen»: that is a part of «linensack» too)
        yield Deed("sack-linen", "соткать льняное полотно на мешок", ["craft", "what=linen-normal", "n=1"], night=True,
                   ok=r"crafted [1-9]")
        return
    lack = want_twine - twine
    if fibers >= 4 and lack > 0:
        n = min(fibers // 4, lack)
        yield Deed("sack-twine", "спрясть льняную нить ×%d" % n, ["craft", "what=flaxtwine", "n=%d" % n], night=True,
                   ok=r"crafted [1-9]")
        return
    kept = {"flaxfibers": 0, "flaxtwine": 0}
    try:
        census = ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}
        area = ("village-%s" % ctx.vid) if ctx.v else "base"
        for a in census.get("areas") or []:
            if a.get("key") == area:
                for s in a.get("stores") or []:
                    for code, n in (s.get("items") or {}).items():
                        if str(code).split(":")[-1] in kept:
                            kept[str(code).split(":")[-1]] += int(n or 0)
    except Exception:      # noqa: BLE001
        pass
    stored = kept["flaxfibers"]
    # Twine spun already lies in the stores too (15.10, смотритель e91: 7 twine and 17 fibers in the village's stores —
    # only the fibers were counted, 17 < 20, and Тихон, the smallest bag, waited for his sack from 14.10 18:42 on).
    if lack > 0 and kept["flaxtwine"] and kept["flaxtwine"] + (fibers + stored) // 4 >= lack:
        d = from_store(ctx, "flaxtwine", min(lack, kept["flaxtwine"]))
        if d:
            yield d
            return
    need = 4 * lack - fibers
    if need > 0 and fibers + stored >= 4 * lack:
        d = from_store(ctx, "flaxfibers", need)
        if d:
            yield d


def stage_ok(ctx, n):
    try:
        return ctx.stage() >= n
    except Exception:      # noqa: BLE001
        return False


def macros_food():
    try:
        import macros
        return macros.FOOD_RX
    except Exception:      # noqa: BLE001
        return FOOD.pattern


def household_line(data, bot):
    """The village's household as it stands, one line for every resident's turn (as goals_line for the metal): the food
    there is, the supper, the garden, what the steward still lacks. Empty when the village has no steward."""
    try:
        ctx = Ctx(data, bot, ctl.bots_list())
    except Exception:      # noqa: BLE001
        return ""
    if ctx.vid is None:
        return ""
    s = ctx.who("S")
    if s is None:
        return ""
    rt = Routine(data, s)
    try:
        import foodbudget
        import storeknow
        parts = [foodbudget.words(foodbudget.budget(ctx)) + storeknow.note(data)]       # in satiety and days (e346); in a turn — by what it knows
    except Exception:      # noqa: BLE001
        food = sum(ctx.count(FOOD.pattern, r) for r in ctx.residents()) + stored_food(ctx)
        parts = ["еды в деревне ~%d шт." % food]
    sp = supper_today(ctx, rt)
    if sp:
        parts.append("ужин сегодня у костра (%s)" % (sp.get("what") or "похлёбка"))
    elif ctx.count(COOKED_POT, s) and time.time() >= (rt.flag("supper-unusable-pot") or 0):
        parts.append("котелок с остатками: распорядок проверит и разольёт съедобное по мискам")
    elif not ctx.count(EMPTY_POT, s) or not ctx.count(EMPTY_BOWL, s):
        parts.append("общему ужину не хватает %s" % " и ".join(x for x, ok in (("пустого котелка", ctx.count(EMPTY_POT, s)),
                                                                                ("мисок", ctx.count(EMPTY_BOWL, s))) if not ok)
                     + (" (старый котелок проверен: съедобной еды нет, нужна мойка)" if ctx.count(COOKED_POT, s) and not ctx.count(EMPTY_POT, s) else ""))
    else:
        parts.append("ужин у костра в 15:30")
    g = ctx.done("garden")
    p = garden_project(ctx, s)
    if g:
        parts.append("огород вспахан, сев с 6 марта" + ("" if ctx.count(r"^seeds-", s) else " — семян нет"))
    elif p:
        where = p.get("at") or p.get("near")
        state = {"idea": "ещё не начат", "design": "плотник чертит", "gather": "ещё не построен — плотник собирает палки",
                 "build": "строится", "done": "плетень стоит, грядки ещё не вспаханы"}.get(p.get("state"), p.get("state"))
        was = rt.flag("garden-from") or [505437, 0, 507945]     # (the first fence of 11.10 stood there, on gravel)
        moved = rt.flag("garden-moved") or (p.get("redo") is not None and p.get("near"))
        parts.append("огород с плетнём%s: %s%s (место выбрано, решать его не нужно; это плетень из палок, без крыши)" % (
            " у %d %d" % (where[0], where[-1]) if where else "", state,
            "; переносят с гравия у %d %d" % (was[0], was[-1]) if moved and where and [where[0], where[-1]] != [was[0], was[-1]] else ""))
    lack = [x for x, rx in (("семена к весне", r"^seeds-"), ("соль для засолки", r"^salt$")) if not ctx.count(rx, s)]
    if lack:
        parts.append("хозяйке нужны: " + ", ".join(lack))
    # The household's long goal, as the copper age is the Master's: milestones done and the next (11.10: endless growth).
    steps = household_steps(ctx, rt)
    done_n = sum(1 for _w, ok in steps if ok)
    nxt = next((w for w, ok in steps if not ok), None)
    goal = " Цель хозяйства — сытая деревня: %d из %d%s." % (done_n, len(steps), ("; дальше — " + nxt) if nxt else ", всё есть")
    return "Хозяйство (%s): %s.%s" % (ctx.name(s), "; ".join(parts), goal)


def household_steps(ctx, rt):
    """The household's milestones in order, each (words, reached): the steps of a village that feeds itself."""
    projects = ctx.view.get("projects") or []

    def built(kind, word=None):
        return any(p.get("kind") == kind and p.get("state") == "done" and (not word or word in (p.get("title") or "").lower()) for p in projects)
    return [
        ("общий ужин у костра", int(ctx.done("supperCount") or 0) >= 1),
        ("бочка для засолки", bool(rt.flag("barrel-at"))),
        ("огород за плетнём вспахан", bool(ctx.done("garden"))),
        ("навес со столом для ужинов", bool(rt.flag("hall-table"))),
        ("куры в курятнике (ловушка с зерном)", built("coop") and bool(rt.flag("release-at"))),
        ("первый урожай с огорода", bool(rt.flag("garden-harvested"))),
        ("соленья из бочки", bool(rt.flag("pickled-once"))),
        ("хлеб из своей муки (жернова, глиняная печь)", bool(ctx.done("bread"))),
    ]


def steward_ideas(ctx):
    """What the steward could take up today on her own (her morning turn shows it; brains.py): the house and the
    neighbours as well as the work (11.10: «сверх инициативная», the village alive)."""
    rt = Routine(ctx.data, ctx.id)
    s = ctx.done("supper")
    miss = [x for x, rx in (("котелок", r"^claypot-[a-z]+-(fired|cooked)$"),
                          ("миски", r"^bowl-[a-z]+-(fired|meal)$")) if not ctx.count(rx)]
    if miss:
        yield "для ужина на всех нет: %s (лепка `routine make pot` / `bowl`, поиск `whereis claypot`); в котелке распорядок варит в 15:30" % (
            " и ".join(miss))
    else:
        yield "котелок и миски есть: ужин на всех распорядок варит в 15:30; позвать — `tell` / `say`"
    projects = {p.get("kind") for p in (village.projects(ctx.view) if hasattr(village, "projects") else [])}
    if "coop" not in projects:
        yield "курятника в деревне нет (куры — яйца и перо) — заказ `village project add coop '<название>' why='…'`"
    if not ctx.count(r"^seeds-"):
        yield "семян в сумке нет (сев с 6 марта): склад и известные дикие посевы распорядок смотрит сам; поиск — `scout`, мена — `offer`"
    if not ctx.count(r"^salt$"):
        yield "соли нет (засолка овощей в бочке; бочка — 4 доски и 4 палки); %s" % players_note(ctx.data)
    if rt.flag("chickens") and not ctx.count(r"^grain-"):
        yield "куры водятся в 60 м от деревни, ловят их корзиной-ловушкой с зерном (`trap`); зерна в сумке нет"
    if rt.flag("game"):
        yield "рядом водится %s — `hunt what=%s` (нужен нож), потом `cook`" % (rt.flag("game")[0], rt.flag("game")[0])
    yield "соседи и гости: `go`, `say to=near '<Имя>, …'`, угостить — `give`; праздник по поводу — `routine feast '<повод>'`"


IDEAS["S"] = steward_ideas


def carpenter_ideas(ctx):
    """The carpenter's morning: what he could take up himself (his initiative; the routine builds what goes on the board)."""
    ps = ctx.view.get("projects") or []
    mine_open = [p for p in village.projects(ctx.view) if str(p.get("for")) == str(ctx.id)]
    kinds = {project_kind(p) for p in ps if p.get("state") != "dropped"}
    if not mine_open:
        miss = [k for k in ("woodshed", "workshop", "shelter", "stall", "kilnshed") if k not in kinds]
        yield ("своих заказов на доске нет; в деревне не стоит: %s — заказ `village project add <вид> '<название>' why='…'`"
               % (", ".join(miss) or "ничего из обычного"))
    s = ctx.who("S")
    if s and "pen" not in kinds:
        yield ("изгороди и загона в деревне нет — `village project add pen '<название>' size=<ш>,<д> near=x,z` "
               "(забор и калитка из брёвен и палок)")
    if not ctx.count(r"^saw-") and not ctx.count(r"^plank-"):
        yield ("ни пилы, ни досок у тебя нет (доски — только пилой; из них сундуки, ящики, столы, полки); %s" % players_note(ctx.data))
    if ctx.count(r"^treeseed-"):
        yield "семян деревьев в сумке: %d — посадка `replant n=<сколько>`" % ctx.count(r"^treeseed-")


IDEAS["C"] = carpenter_ideas


WOODSHED_PILE = 32          # a full pile of firewood
WOODSHED_EVERY = 30 * 60


def census_piles(ctx):
    """{(x, y, z): {code: n}} of the piles the mod's census saw round the village (claudebots/stores.json)."""
    d = ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}
    out = {}
    for a in d.get("areas") or []:
        for s0 in a.get("stores") or []:
            if s0.get("kind") == "pile" and s0.get("pos"):
                out[tuple(s0["pos"][:3])] = s0.get("items") or {}
    return out


def woodshed_stock(ctx, rt, reserve=0):
    """The village's woodsheds kept full (11.10, a woodshed of the board's projects stands): firewood split from logs and
    laid on its piles up to 32 — the fuel of the fires, kilns and the charcoal pit, which the others take from (census)."""
    if time.time() - rt.flag("woodshed-at", 0) < WOODSHED_EVERY:
        return
    piles = census_piles(ctx)
    for p in ctx.view.get("projects") or []:
        if p.get("state") != "done" or not p.get("plan"):
            continue                        # (any finished building with places for firewood: a woodshed, a store)
        plan = ctl.read_json(os.path.join(plans_of(ctx, p.get("builder") or ctx.id), p["plan"] + ".json")) or {}
        import planstock
        cells = [sp["at"][:3] for sp in planstock.spots_of(plan, "firewood")]     # (its places for firewood: planstock)
        low = [c for c in cells if (piles.get(tuple(c)) or {}).get("firewood", 0) < WOODSHED_PILE]
        if not cells or not low:
            continue
        want = sum(WOODSHED_PILE - (piles.get(tuple(c)) or {}).get("firewood", 0) for c in low)
        # Firewood in the bag and lying by the bot (the build takes it from the ground too): 11.10 a full bag dropped every
        # split at Тихон's feet, four by four, and he split on.
        pos = ctx.pos()
        lying = sum(i.get("n", 1) for i in ctx.state().get("items") or [] if i.get("code") == "firewood" and pos
                    and math.dist([i["pos"][0], i["pos"][-1]], [pos[0], pos[-1]]) < 10)
        carried = ctx.count(r"^firewood$")
        # Forestry keeps personal/earmarked fuel. Otherwise filling a pile spends
        # its reserve and the next decision immediately takes it back out.
        if reserve and lying and carried < want + reserve:
            yield Deed("woodshed-pickup", "подобрать дрова перед укладкой", ["pickup", "what=firewood", "r=10"], night=True)
            return
        fw = carried + lying - reserve
        room = ctx.used() < 16 or ctx.count(r"^firewood$") > 0
        if fw < (want if reserve else min(16, want)):
            if not room:
                return                      # no place in the bag for split wood: the rest of the work frees it first
            logs = ctx.count(r"^log-placed-")
            if logs >= (1 if reserve else 2):
                split = min(32, want - fw, logs * 4) if reserve else min(32, want)
                yield Deed("woodshed-split", "наколоть дров для дровяника", ["firewood", "n=%d" % split], night=True)
            else:
                d = gather(ctx, "log-placed-" + ctx.wood(), 8)
                if d:
                    yield d
            return
        yield Deed("woodshed-fill", "сложить дрова в «%s»" % p.get("title"),
                   ["build", "what=firewood", "n=%d" % WOODSHED_PILE, "cells=" + json.dumps(low, separators=(",", ":"))],
                   ok=r"placed [1-9]", night=True, done=lambda r, c, msg: r.set_flag("woodshed-at", time.time()),
                   fail=lambda r, c, msg: r.set_flag("woodshed-at", time.time()))
        return


RESIN_KEEP = 8              # resin the village keeps (glue, and the machines once there is a chisel)


def resin_stock(ctx, rt):
    """Resin off the pines' trunks (log-resin-*, a hand's pick, Forage.cs; it grows back in 7 days): a little at a time,
    every two hours, while the village has less than RESIN_KEEP."""
    if time.time() - rt.flag("resin-at", 0) < 2 * 3600 or ctx.count(r"^resin$") + (stored(ctx, re.compile(r"^resin$")) or 0) >= RESIN_KEEP:
        return
    yield Deed("resin", "собрать смолу с сосен", ["forage", "what=resin", "r=48", "n=4"], ok=r"foraged resin",
               done=lambda r, c, msg: r.set_flag("resin-at", time.time()), fail=lambda r, c, msg: r.set_flag("resin-at", time.time()))


# ---- the woodcutter (11.10, the admin: a helper for the carpenter, «Лесоруб»): the forest's work for the whole village —
# logs into the store, the woodshed full, sticks, resin, groves planted where trees were felled; logs to the carpenter
# when he asks (gives(): his wants). No buildings: those are the carpenter's.

WOOD_STOCK = 64             # logs the village's stores keep (the carpenter's builds take them from there)
STICK_STOCK = 32


def woodcutter(ctx, rt, stage):
    from woodcutter import plan as forestry_plan
    for deed in forestry_plan(ctx, rt, stage):
        if deed is not None:
            # The separate module has no routine.py stack frames: keep work preferences/experience in forestry.
            deed.where.append("woodcut")
        yield deed


# ---- the carpenter learns his trade: every wood craft of the stone age tried once, when nothing else is to do
# (11.10, the admin: «проверить весь функционал этой роли… в разрезе ролеплея»; research/carpenter/functions.md).
# (key, what to craft, how many, what it takes {code regex: n}, what for — in his words, where the result goes)
LEARN = [
    ("ladder", "ladder-stick", 3, {r"^stick$": 7}, "лестница из палок — лазать в погреб и на чердак", "store"),
    ("pan", "pan-wooden", 1, {r"^log-placed-": 1}, "лоток — промывать гравий на медь (для того, кто плавит медь)", "crafter"),
    ("logquad", "logquad-placed", 6, {r"^log-placed-": 6}, "тонкие брёвна-четвертины — на аккуратные срубы", "store"),
    ("wattle", "wattle-sticks", 5, {r"^stick$": 5}, "плетень из прутьев — на изгороди и основу мазанки", "store"),
    ("stickslayer", "stickslayer", 1, {r"^stick$": 9}, "настил из прутьев — пол под навесом", "store"),
    ("club", "club-generic-wood", 1, {r"^log-placed-": 1}, "дубина — от волков у вырубки", "keep"),
    ("roller", "roller", 5, {r"^firewood$": 15}, "катки — спускать лодку на воду", "store"),
    ("oar", "oar-crude", 1, {r"^log-placed-": 2, r"^rope$": 2}, "весло к плоту", "store"),
    ("raft", "boat-raft", 1, {r"^log-placed-": 12, r"^rope$": 3}, "плот — переправа и рыбалка", "store"),
]
LEARN_EVERY = 40 * 60       # a new craft tried at most this often


def learned_path(ctx):
    return os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "learned.json")


def carpenter_learn(ctx, rt):
    """The next wood craft he has not tried: its makings gathered (sticks, logs, firewood), made, put where it is used;
    learned.json keeps what came of it (the trade's checklist), and his agent hears of it to say it his way."""
    if time.time() - rt.flag("learn-at", 0) < LEARN_EVERY:
        return
    done = ctl.read_json(learned_path(ctx)) or {}
    for key, what, n, takes, why, goes in LEARN:
        if key in done:
            continue
        short = {rx: k - ctx.count(rx) for rx, k in takes.items() if ctx.count(rx) < k}
        if short:
            rx = next(iter(short))
            item = {r"^stick$": "stick", r"^log-placed-": "log-placed-" + ctx.wood(), r"^firewood$": "firewood",
                    r"^rope$": None}.get(rx)
            if item is None:
                continue                    # (rope: cattail tops or vines, not his to gather yet)
            d = gather(ctx, item, short[rx] + 2)
            if d:
                yield d
            return

        def made(r, c, msg, key=key, what=what, why=why, goes=goes):
            got = ctl.read_json(learned_path(c)) or {}
            got[key] = {"what": what, "t": round(time.time()), "msg": (msg or "")[:160], "goes": goes}
            with open(learned_path(c), "w", encoding="utf-8") as f:
                json.dump(got, f, ensure_ascii=False, indent=1)
            r.set_flag("learn-at", time.time())
            village.diary_add(c.data, c.id, "освоил новое: %s (%s)" % (what, why))
            r.ask(None, "Ты впервые сделал %s — %s. Скажи об этом по-своему, если есть кому (сосед рядом, игрок), "
                        "и реши, куда это пристроить, если не знаешь." % (what, why))

        def failed(r, c, msg, key=key, what=what):
            got = ctl.read_json(learned_path(c)) or {}
            got[key] = {"what": what, "t": round(time.time()), "failed": (msg or "")[:200]}
            with open(learned_path(c), "w", encoding="utf-8") as f:
                json.dump(got, f, ensure_ascii=False, indent=1)
            r.set_flag("learn-at", time.time())
        yield Deed("learn-" + key, "освоить ремесло: %s" % why.split(" — ")[0], ["craft", "what=" + what, "n=%d" % n],
                   ok=r"crafted [1-9]", done=made, fail=failed)
        return


def rinse_bowls(ctx, rt):
    """Bowls and pots gone to rot: into water and back, as a player cleans them (the mod's rinse) — by day, at the water
    the scouts found nearest (else whatever water lies within 32 m). The bowl is the village's crockery: kept, not
    thrown away."""
    h = ctx.hour()
    if not ctx.rotten() or (h is not None and not 6 <= h < 21):
        return
    w = water_spot(ctx)
    yield Deed("rinse-bowls", "отмыть миски от гнили в воде", ["rinse"] + (["x=%d" % w[0], "z=%d" % w[-1], "r=12"] if w else []),
               ok=r"^rinsed [1-9]", quiet=True, fail=lambda r, c, msg, w=w: salt_water_found(c, msg, w))


def salt_water_found(c, msg, w=None):
    """A rinse (or a fill) that found only the sea (WaterAccess.cs: «the water at x y z is salt»): the board's «water»
    find there taken off — it was the sea (24.11 «Проба» e286: Зарево's four «water» finds west of the village were
    salt water, and the routine sent the bowls there). True when it was so."""
    m = re.search(r"the water at (-?\d+) (-?\d+) (-?\d+) is salt", msg or "")
    if not m or c is None or getattr(c, "vid", None) is None:
        return False
    at = [int(m.group(i)) for i in (1, 2, 3)]
    village.drop_finds(c.data, c.vid, "water", at)
    if w:
        village.drop_finds(c.data, c.vid, "water", w)
    return True


def supper_guest(ctx, rt):
    """A neighbour's part (any role but the cook): to the fire while the supper is on, the bowl eaten, the bowl given
    back to the cook. Nothing when the bot has eaten today's supper or there is none."""
    s = supper_today(ctx, rt)
    h = ctx.hour()
    if not s or s.get("by") == ctx.id or h is None:
        return
    m = mind_of(ctx)
    if m is not None and getattr(m, "off", lambda k: False)("food"):
        return                                  # сытость выключена админом: на ужин есть не идёт
    day = rt.night_key(ctx)
    cook = ctx.name(s.get("by"))
    empty, n_empty = ctx.best(EMPTY_BOWL)
    # The bowl back to the cook once it is empty — eaten at the fire or later, when hunger came (the mod eats by itself).
    if (ctx.id in (s.get("served") or []) and empty and not ctx.count(MEAL_BOWL) and cook
            and rt.flag("supper-bowl-back") != day):
        yield Deed("supper-bowl", "вернуть миску: %s" % cook, ["give", "player=" + cook, "list=%s:1" % empty], ok=r"gave",
                   done=lambda r2, c, msg: r2.set_flag("supper-bowl-back", rt.night_key(c)), quiet=True)
        return
    if rt.flag("supper-ate") == day:
        return
    if h >= SUPPER_END:
        return
    meal, _ = ctx.best(MEAL_BOWL)
    if meal:
        def ate(r2, c, msg):
            r2.set_flag("supper-ate", rt.night_key(c))
        fire, pos = s.get("fire"), ctx.pos()
        together = fire and pos and math.dist([pos[0], pos[-1]], [fire[0], fire[-1]]) <= 8
        yield Deed("supper-eat", "поужинать со всеми" if together else "съесть взятую с собой порцию",
                   ["eat", "what=" + meal], ok=r"^ate ", done=ate,
                   fail=lambda r2, c, msg: ate(r2, c, msg) if re.search(r"full|nothing to eat", msg or "") else None)
        return
    # A supper announcement is not an unlimited promise of another portion.
    # On 6 March the cook had no meals/pots left and was asleep, while unserved
    # guests repeated supper-come for four game hours instead of their own work.
    # They may still receive a bowl later; neither eaten nor served is fabricated.
    if h - float(s.get("h", h)) >= 1.5:
        return
    cook_id = s.get("by")
    cook_state = ctx.state(cook_id)
    if (cook_state.get("bot") and time.time() - cook_state.get("ts", 0) < 30
            and not ctx.count(MEAL_BOWL, cook_id) and not ctx.count(COOKED_POT, cook_id)):
        return
    fire = s.get("fire")
    p = ctx.pos()
    if fire and p and math.dist([p[0], p[-1]], [fire[0], fire[-1]]) > (160 if s.get("feast") else 64):
        return                                  # far off (scouting, the forest): the supper is not worth the way back (a feast is)
    if fire and ctx.id not in (s.get("served") or []):
        import villageplaces
        from walking import approach
        place = villageplaces.supper_place(ctx, s)
        yield approach(ctx, Deed("supper-come", "к ужину: " + place["name"], villageplaces.rest_args(place, 0.4), quiet=True), fire)


GARDEN_SIZE = (9, 9)        # the garden's wattle fence (the beds inside: 7×7)
SOW_FROM, SOW_TILL = (3, 6), (9, 10)    # (month, day): sowing from 6 March (spring) to 10 September
MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def game_date(ctx):
    """(month 1–12, day) of the game's date in the bot's state («5 февраля 2 года, 6:23»), or None."""
    m = re.match(r"(\d{1,2})\s+([а-яё]+)", ctx.state().get("date") or "")
    if not m or m.group(2) not in MONTHS_RU:
        return None
    return MONTHS_RU.index(m.group(2)) + 1, int(m.group(1))


def sowing_time(ctx):
    d = game_date(ctx)
    return d is not None and SOW_FROM <= d <= SOW_TILL


# Crops (game assets 1.22: months to ripen, cold damage below, heat damage above, °C) — farmseason.CROPS, the one table.
import farmseason  # noqa: E402
CROPS = {k: v[:3] for k, v in farmseason.CROPS.items()}


def crop_season(ctx, crop, rate=0.9):
    """Whether `crop` sown now ripens before the frost and without a heat spell, by the game's forecast for the place the
    farmer stands (farmseason.forecast: the nearest of the spawn and the admin's points; 25.10 «Деревня» 4 km north of
    the spawn had nights 5 °C colder than the spawn the garden used to read): the hours followed one by one, growth
    slowed below 10 °C, until ripe — False on an hour below the crop's cold (+1 °C), more than 36 hot hours, or when it
    would lie in a cold field more than twice its time (a sowing in the frost, farmseason.SLOW); «heat» — a few hot
    hours. None: no forecast or a crop not known (13.10 the garden waited for «до 10 сентября» while flax had 3 days
    left and turnip would burn in the August heat)."""
    if crop not in farmseason.CROPS:
        return None
    try:
        pos = ctx.pos()
    except Exception:       # noqa: BLE001 — a context without a body: the spawn's forecast
        pos = None
    fc = farmseason.forecast(ctx.data, pos)
    if fc is None:
        return None
    return farmseason.ripen(fc, crop, rate=rate, slow=farmseason.SLOW)["ok"]


def sow_kinds(ctx, crop=None):
    """The seeds to sow on a bed: its own crop's if they are in the bag and it still ripens in time, else every seed
    in the bag that does (13.10 the onion bed had one onion seed and stood empty beside 35 turnip and 5 flax seeds).
    Without a forecast (None) the old window from 6 March to 10 September decides."""
    have = sorted({m.group(1) for c, _ in ctx.bag() for m in [re.match(r"^seeds-([a-z]+)$", c)] if m})

    def ok(k):
        s = crop_season(ctx, k)
        return sowing_time(ctx) if s is None else s
    seasons = {k: ok(k) for k in have}
    clean = [k for k in have if seasons[k] is True]
    if crop and crop in clean:
        return [crop]
    if clean:
        return clean
    # Nothing that ripens unharmed: a crop the heat marks (half the yield) rather than a bare bed (13.10 e64:
    # «огород простаивает… семена от соседей ждать не стоит» — Ждана held 42 turnip seeds back for the August heat).
    # Or one its frost only marks on the way (03.11: autumn rye — −12 and ¾ of its yield kept, farmseason.ripen «cold»).
    return [k for k in have if seasons[k] in ("heat", "cold")]


def garden_project(ctx, who=None):
    """The steward's garden fence on the board's projects (a pen of wattle she ordered), or None."""
    who = ctx.id if who is None else who
    for p in ctx.view.get("projects") or []:
        if str(p.get("for")) == str(who) and p.get("kind") == "pen" and p.get("state") != "dropped"                 and "огород" in (p.get("title") or "").lower():
            return p
    return None


def garden_area(ctx, p):
    """The beds inside a built garden fence: [x1, z1, x2, z2] from its plan (origin and size), or None."""
    plan = ctl.read_json(os.path.join(plans_of(ctx, p.get("builder") or ""), "%s.json" % p.get("plan"))) or {}
    o, size = plan.get("origin") or p.get("at"), plan.get("size") or p.get("size")     # (the project's corner and size: its plan's)
    if not o or not size:
        return None
    return [o[0] + 1, o[2] + 1, o[0] + size[0] - 2, o[2] + size[1] - 2]


GARDEN_RING, GARDEN_DIRS = 52, 12     # where soil is looked for when the fence stood on gravel


def soil_flat(msg):
    """Of a scan's columns: how many have soil on top, and how far the soil's tops lie apart (max − min y; 99: none)."""
    sc = _scan_code(msg)
    if not sc:
        return 0, 99
    code, (x0, x1, z0, z1, ys) = sc
    tops = []
    for x in range(x0, x1 + 1):
        for z in range(z0, z1 + 1):
            for y in sorted(ys, reverse=True):
                c = code(x, y, z)
                if c in (None, "air", "me") or re.match(r"^(tallgrass|snowlayer|flower|fern|leaves|smallberry|tallplant|loosestones)", c or ""):
                    continue
                if re.match(r"^(soil-|farmland-)", c):
                    tops.append(y)
                break
    return len(tops), (max(tops) - min(tops) if tops else 99)


def soil_top_count(msg):
    """Of a scan's columns, how many have soil on top (the highest solid block under grass, snow or leaves is soil or
    farmland), and their mean top y: (n, y or None)."""
    sc = _scan_code(msg)
    if not sc:
        return 0, None
    code, (x0, x1, z0, z1, ys) = sc
    n, tops = 0, []
    for x in range(x0, x1 + 1):
        for z in range(z0, z1 + 1):
            for y in sorted(ys, reverse=True):
                c = code(x, y, z)
                if c in (None, "air", "me") or re.match(r"^(tallgrass|snowlayer|flower|fern|leaves|smallberry|tallplant|loosestones)", c or ""):
                    continue
                if re.match(r"^(soil-|farmland-)", c):
                    n += 1
                    tops.append(y)
                break
    return n, (sum(tops) / float(len(tops)) if tops else None)


def garden_relocate(ctx, rt, p):
    """The garden's fence stood on ground no crop grows in (11.10: the carpenter's spot was gravel, 48 of 49 beds no
    soil): soil looked for round the centre, a 9×9 box at a time 52 blocks out, twelve ways; the best place goes to the
    project (near=), the carpenter moves the fence there."""
    scans = rt.flag("garden-scans") or {}
    c = ctx.center()
    cy = int((ctx.pos() or [0, 117, 0])[1])
    for i in range(GARDEN_DIRS):
        if str(i) in scans:
            continue
        a = math.radians(360.0 / GARDEN_DIRS * i + 15)
        x, z = int(c[0] + GARDEN_RING * math.cos(a)), int(c[1] + GARDEN_RING * math.sin(a))

        def seen(r, c2, msg, i=i, x=x, z=z):
            n, spread = soil_flat(msg)
            s2 = r.flag("garden-scans") or {}
            s2[str(i)] = [x, z, n - 10 * max(0, spread - 1)]       # soil, and level enough for a fence (a step of 1 will do)
            r.set_flag("garden-scans", s2)
        yield Deed("garden-scan-%d" % i, "присмотреть землю под огород (%d из %d)" % (i + 1, GARDEN_DIRS),
                   ["scan", "box=%d,%d,%d,%d,%d,%d" % (x - 4, cy - 6, z - 4, x + 4, cy + 6, z + 4)], done=seen,
                   fail=lambda r, c2, msg, i=i, x=x, z=z: r.set_flag("garden-scans", dict(r.flag("garden-scans") or {}, **{str(i): [x, z, 0]})),
                   quiet=True, night=True)
        return
    best = max(scans.values(), key=lambda v: v[2]) if scans else None
    if not best or best[2] < 50:
        if rt.flag("garden-nosoil") != rt.night_key(ctx):
            rt.set_flag("garden-nosoil", rt.night_key(ctx))
            village.diary_add(ctx.data, ctx.id, "огород на гравии, а хорошей земли (почвы сверху) в 50 блоках вокруг не нашла")
        return

    def moved(c2):
        # As `village project set N near=` does it (ctl.py): a fence standing already comes down and goes up there.
        village.project_set(c2.data, p["id"], who=c2.name(c2.id), near=[best[0], best[1]], redo=True,
                            **({"state": "design"} if p.get("state") == "done" else {}),
                            note="на гравии ничего не растёт — огород переносим на землю у %d %d" % (best[0], best[1]))
        village.diary_add(c2.data, c2.id, "огород стоял на гравии — попросила перенести плетень на землю у %d %d" % (best[0], best[1]))
        rt.set_flag("garden-moved", [best[0], best[1]])
        rt.set_flag("garden-from", p.get("at") or None)
        rt.set_flag("garden-scans", None)
    yield Deed("garden-move", "перенести огород на землю (%d %d, почвы %d из 81)" % (best[0], best[1], best[2]), fn=moved, quiet=True)


def garden_self(ctx, rt):
    """A soul's own garden begun by its hands: `till` with no area chooses the place as a player looks the land over
    (gardensite: level soil by water, near the centre, nobody's), tills it, sows what ripens in time and writes the plot
    on the board (25.10 «Железный Брод»: Забава with a flint hoe, the garden only the steward's fence ordered from the
    carpenter). Not in a winter's field (farmseason); a refusal («no place», the season) waits an hour."""
    if time.time() < (rt.flag("garden-self-after") or 0):
        return
    have = sorted({m.group(1) for c, _ in ctx.bag() for m in [re.match(r"^seeds-([a-z]+)$", c)] if m})
    fc = farmseason.forecast(ctx.data, ctx.center() or ctx.pos())
    if farmseason.winter_idle(fc, have or None):
        return

    def later(r, c, msg):
        r.set_flag("garden-self-after", time.time() + 3600)
    yield Deed("garden-self", "свой огород: выбрать место у воды, вспахать и посеять", ["till"],
               ok=r"tilled [1-9]|sowed [1-9]|already farmland", fail=later)


def _gardener(ctx):
    """The resident at the household's line (worklines «S»: its choice or what its calling likes) tends the village's
    garden, when the village has one."""
    try:
        line = ctx.kind()
    except Exception:      # noqa: BLE001
        return False
    has_garden = bool(ctx.done("garden")) or any("огород" in str(p.get("purpose") or "") for p in ctx.view.get("plots") or [])
    return line == "S" and has_garden


def hoe_first(ctx, rt):
    """A hoe for the gardener: from the village's store, else a flint one knapped (`tool hoe`: flint, a stick), else asked of
    the neighbours — one deed, set aside for a while when it fails."""
    d = from_store(ctx, "hoe", 1) if "hoe" in STORE_WORDS else None
    if d is None and (ctx.count(r"^(flint|hoehead-)") or ctx.count(r"^hoehead-")):
        d = Deed("tool-hoe", "сделать каменную мотыгу — огород деревни без неё не вспахать", ["tool", "hoe"],
                 ok=r"crafted [1-9]|hoe", fail=lambda r, c, msg: r.st["aside"].__setitem__("tool-hoe", time.time() + 1800))
    return d or want_once(ctx, "hoe-flint", 1, "огород деревни: вспахать и посеять нечем, мотыги нет")


def garden(ctx, rt, stage):
    """The village's garden (from stage 3, with a hoe), as a player starts one: a wattle fence ordered from the carpenter
    (a project on the board: «Огород с плетнём», 9×9 in the ring of gardens), the beds inside tilled once it stands,
    sown in spring with the seeds there are (crop rotation: the mod's sow), harvested every half hour. An older garden
    without a fence (a 4×4 bed, done «garden») goes on as it was. A soul with a hoe begins one by its own hands, at any
    stage and without waiting for a fence (garden_self)."""
    soul = bool(getattr(rt, "soul_mode", False))
    if stage < 3 and not soul:
        return
    if not ctx.has("hoe"):
        # The village's gardener with no hoe gets one first, not a garden left in silence (15.11 «Проба» валундрагм: the
        # farmer Василиса had none — the miner and the steward carried the hoes — and her routine never tended the beds)
        d = hoe_first(ctx, rt) if _gardener(ctx) else None
        if d is not None:
            yield d
        return
    p = garden_project(ctx)
    if soul and not (p and p.get("state") == "done"):
        mine = next((q for q in ctx.view.get("plots") or [] if str(q.get("bot")) == str(ctx.id)
                     and "огород" in str(q.get("purpose") or "")), None)
        if not ctx.done("garden") and not mine:
            yield from garden_self(ctx, rt)
            return
        p = None                                    # its own garden goes on as an older one (done «garden» or its plot)
    if p:
        # A redesigned site must finish preparation before any older garden flag can resume farming.
        if p.get("workplan") and p.get("state") != "done":
            return
        import gardenwork
        design = gardenwork.layout(ctx, p)
        if design is not None:
            yield from gardenwork.deeds(ctx, rt, p, design)
            return
    seeds = ctx.count(r"^seeds-")
    g = ctx.done("garden")
    if soul and not p:
        mine = next((q for q in ctx.view.get("plots") or [] if str(q.get("bot")) == str(ctx.id)
                     and "огород" in str(q.get("purpose") or "")), None)
        g = list(mine["area"]) if mine else g       # its own plot first: the village's garden may be another's
    if not g:
        p = garden_project(ctx)
        if p is None:
            yield Deed("garden-order", "заказать огород с плетнём", fn=lambda c: village.project_add(
                c.data, c.vid, c.id, "pen", "Огород с плетнём", why="грядки к весне, за изгородью от зверья", prio=2,
                size=list(GARDEN_SIZE), fill=["грядки"], who=c.name(c.id), material="wattle"), quiet=True)
            return
        if p.get("state") != "done":
            return                                  # the carpenter builds it (his routine); meanwhile the rest of her work
        area = garden_area(ctx, p)
        if not area:
            return

        if rt.flag("garden-bad") == p["id"]:
            yield from garden_relocate(ctx, rt, p)     # stands on gravel: soil looked for, the fence moved
            return

        def tilled(r, c2, msg, area=area, pid=p["id"]):
            t = re.search(r"tilled (\d+)", msg or "")
            al = re.search(r"(\d+) already farmland", msg or "")
            nb = re.search(r"(\d+) not soil", msg or "")
            n = (int(t.group(1)) if t else 0) + (int(al.group(1)) if al else 0)
            bad = int(nb.group(1)) if nb else 0
            r.set_flag("garden-beds", n)
            if bad > n:
                r.set_flag("garden-bad", pid)
                village.diary_add(c2.data, c2.id, "грядки за плетнём не вспахать: под ними гравий (%d клеток не земля)" % bad)
                return
            village.set_done(c2.data, c2.vid, "garden", area, c2.name(c2.id), "огород вспахан: грядки за плетнём")
            village.claim_plot(c2.data, c2.id, c2.name(c2.id), area, "огород")
        walk = garden_far(ctx, area)
        if walk is not None:
            yield walk
            return
        yield Deed("garden-till", "вспахать грядки за плетнём", ["till", "area=%d,%d,%d,%d" % tuple(area)], ok=r"tilled [1-9]|already",
                   done=tilled, fail=lambda r, c2, msg: tilled(r, c2, msg) if "not soil" in (msg or "") else None)
        return
    p = garden_project(ctx)
    walk = garden_far(ctx, g)
    if walk is not None:
        yield walk
        return
    if p and p.get("state") == "done" and rt.flag("garden-beds") is None:
        def counted(r, c2, msg):
            m = re.search(r"(\d+) beds", msg or "")
            r.set_flag("garden-beds", int(m.group(1)) if m else 0)
        yield Deed("garden-look", "огород: сколько грядок", ["harvest", "area=%d,%d,%d,%d" % tuple(g), "look=true"], ok=r".",
                   done=counted, fail=counted, quiet=True, night=True)
        return
    if p and p.get("state") == "done" and (rt.flag("garden-beds") or 99) < 20:
        # A garden of a bed or two (the fence on gravel, 11.10): no garden; the soil is looked for, the fence moved.
        def unmark(c2, pid=p["id"]):
            village.set_done(c2.data, c2.vid, "garden", None)
            rt.set_flag("garden-bad", pid)
        yield Deed("garden-unmark", "огород на гравии: искать землю", fn=unmark, quiet=True, night=True)
        return
    area = "area=%d,%d,%d,%d" % tuple(g)
    # The harvest left on the beds by a full bag: room made, then picked up — before anything else in the garden.
    d = next(garden_left(ctx, rt, g), None)
    if d is not None:
        yield d
        return
    # The seeds that ripen in time if sown now (crop_season, by the forecast for this garden), not every seed from
    # 6 March on (25.10 «сезоны»); a ripe crop is picked before its frost (farmseason.frost_picks; the unripe is left to
    # it — a crop dead of the cold drops its seed, 02.11).
    fc = farmseason.forecast(ctx.data, [(g[0] + g[2]) / 2.0, (g[1] + g[3]) / 2.0])
    picks = farmseason.frost_picks(fc, rt.flag("garden-growing")) if time.time() - (rt.flag("garden-frost") or 0) > 1800 else []
    if picks:
        crop, f = picks[0]

        def frosted(r, c2, msg, crop=crop):
            r.set_flag("garden-frost", time.time())
            if re.search(r"picked [1-9]", msg or ""):
                r.set_flag("garden-growing", {k: v for k, v in (r.flag("garden-growing") or {}).items() if k != crop})
        yield Deed("garden-frost", "собрать спелое (%s) до мороза: мороз %s" % (
                   farmseason.RU.get(crop, crop), farmseason.hours_words(f)),
                   ["harvest", area, "what=" + crop], ok=r"picked [1-9]", done=frosted, fail=frosted)
        return
    kinds = sow_kinds(ctx)
    seeds = sum(ctx.count(r"^seeds-" + re.escape(k) + "$") for k in kinds)
    if seeds and rt.flag("garden-sown") != seeds:
        yield Deed("garden-sow", "посеять на огороде: " + farmseason.names(kinds),
                   ["sow", area, "fetch=false", "what=" + "|".join("seeds-" + k for k in kinds)],
                   done=lambda r, c2, msg, seeds=seeds: r.set_flag("garden-sown", seeds))
    idle = farmseason.winter_idle(fc) and not rt.flag("garden-growing")
    if time.time() - (rt.flag("garden-at") or 0) > (6 * 3600 if idle else 1800):
        def picked(r, c2, msg):
            r.set_flag("garden-at", time.time())
            if re.search(LEFT_BY_FULL_BAG, msg or ""):
                r.set_flag("garden-left", {"t": time.time(), "area": list(g)})
            if re.search(r"(harvested|picked|got) [1-9]", msg or "") and not r.flag("garden-harvested"):
                r.set_flag("garden-harvested", time.time())
                village.diary_add(c2.data, c2.id, "первый урожай с огорода: " + (msg or "")[:80])
            m = re.search(r"(\d+) beds", msg or "")
            if m:
                r.set_flag("garden-beds", int(m.group(1)))
            growing = farmseason.growing_report(msg)
            if growing is not None:
                r.set_flag("garden-growing", growing)
                # the empty beds of the look, and how many grass took (no seed goes in): the occupation's words when it
                # has nothing to do (occupation.garden_words, 01.11 Железный Брод №37)
                e = re.search(r"(\d+) empty(?: \((\d+) of them overgrown)?", msg or "")
                r.set_flag("garden-empty", [int(e.group(1)), int(e.group(2) or 0)] if e else [0, 0])
        yield Deed("garden-harvest", "огород: собрать спелое", ["harvest", area], ok=r".", done=picked, fail=picked, quiet=True)


GARDEN_WALK_FAR = 70     # farther than this from the garden's edge: walked there in legs before any work on its beds


def garden_far(ctx, g):
    """A walk to the garden in legs (macros travel) when the bot is far from it, else None. 13.11 «Проба» e53: Марфа was
    sent to sow from 156 m off, down a pit by the woods; the mod's sow looked a way over the land to each of twelve beds
    from there («the land round about gives none… too far for one walk, go there in legs») and sowed nothing, twice —
    the store and the supper deeds walk first, the garden's did not. The distance is to the garden's edge, not its
    middle (e62: the garden at «валундрагм» is 29×71; at the village store, 63 m from its fence and 87 m from its middle,
    Марфа was «far» and her walk held while she was in fact near — the sow walks that far itself)."""
    me = ctx.pos()
    if not me or not g:
        return None
    cx, cz = (g[0] + g[2]) / 2.0, (g[1] + g[3]) / 2.0
    x0, z0, x1, z1 = min(g[0], g[2]), min(g[1], g[3]), max(g[0], g[2]), max(g[1], g[3])
    dx, dz = max(x0 - me[0], 0, me[0] - x1), max(z0 - me[-1], 0, me[-1] - z1)
    if math.hypot(dx, dz) <= GARDEN_WALK_FAR:
        return None
    return Deed("garden-walk", "дойти до огорода перегонами", ["travel", "%d,%d" % (round(cx), round(cz))],
                ok=r"перегонами|arrived", quiet=True)


LEFT_BY_FULL_BAG = r"stopped: my bag is full|left lying, my bag is full"
GARDEN_LEFT_FOR = 3 * 3600      # the harvest left on the beds is gone back for this long (it lies 10 min… a day: the game)


def garden_left(ctx, rt, g):
    """The harvest a full bag left on the beds (the mod's harvest «(stopped: my bag is full)», its pickup «left lying, my
    bag is full: …»): room made in the bag as the tree «место в сумке» makes it (junk to the store or under foot, the
    surplus to the store, food to a vessel…), then everything on the beds picked up. 02.11 «Железный Брод»: Забава's
    harvest stopped at 16/16, the onions and carrots lay on the beds, and pickups answered «nothing to pick up» — the
    harvest is no junk to leave."""
    left = rt.flag("garden-left")
    if not isinstance(left, dict) or time.time() - float(left.get("t") or 0) > GARDEN_LEFT_FOR:
        return
    import crafttrees
    if not crafttrees.bag_room(ctx, 2):
        import skilltree
        for d in skilltree.run(ctx, rt, skilltree.ROOM, 1):
            yield d
            return
        return                                  # no room to be made now: the beds wait, the rest of the garden goes on
    a = left.get("area") or g
    cx, cz = (a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0
    r = int(math.ceil(math.hypot(a[2] - a[0], a[3] - a[1]) / 2.0)) + 3
    steps = [{"do": "goto", "x": round(cx, 1), "z": round(cz, 1), "near": 2}, {"do": "pickup", "r": max(8, r)}]

    def settled(r_, c2, msg):
        # Still not all of it: room again next (the flag kept, its time kept); else done with it.
        if not re.search(r"bag is full", msg or ""):
            r_.set_flag("garden-left", None)
    yield Deed("garden-pickup", "огород: подобрать урожай, оставленный на грядках (сумка была полна)",
               ["seq", "steps=" + json.dumps(steps, separators=(",", ":")), "label=огород: подобрать урожай с грядок"],
               ok=r"picked up", done=settled, fail=settled, quiet=True)


# ---- the routine of one bot ----

def admin_file(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", "routine-admin.json")


def admin_edits(data, bot):
    """The admin's edits of a resident's routine: {"off": [deed keys], "extra": [{"id", "text"}]}."""
    return jsonio.read(admin_file(data, bot), {}, kind=dict)


def admin_off(data, bot):
    return [str(k) for k in admin_edits(data, bot).get("off") or []]


def admin_extra_line(data, bot):
    """The admin's own items of the routine, for the resident agent's turn (it carries them out with its orders)."""
    ex = [e.get("text") for e in admin_edits(data, bot).get("extra") or [] if e.get("text")]
    return ("Пункты распорядка от админа (выполняй их своими приказами, по порядку): " + "; ".join(ex)) if ex else ""


def own_line(data, bot):
    """The resident agent's own edits of its routine (routine off <дело>, routine add '…'), for its turn."""
    st = ctl.read_json(os.path.join(data, "claudebots", str(int(bot)), "brain", "routine.json")) or {}
    items = [i for i in st.get("ownItems") or [] if i.get("text")]
    off = [str(k) for k in st.get("ownOff") or []]
    parts = []
    if items:
        parts.append("Мои пункты распорядка (выполняю своими приказами): "
                     + "; ".join("№%s %s" % (i.get("n"), i["text"]) for i in items))
    if off:
        parts.append("Выключено мной в распорядке: " + ", ".join(off))
    return " ".join(parts)


def plan_list(data, bot, limit=30):
    """The playbook of a resident now, in order, for the panel: each deed's key, label, whether it is set aside or turned
    off by the admin, and what it runs; plus the admin's own items."""
    import ctl as _ctl
    rt = Routine(data, bot)
    rt.save = lambda *a, **k: None          # only looking: the service's routine is the one writer of routine.json
    rt.note = lambda *a, **k: None
    rt.ask = lambda *a, **k: None
    ctx = Ctx(data, bot, _ctl.bots_list())
    out = {"bot": int(bot), "stage": None, "items": [], "off": admin_off(data, bot),
           "extra": admin_edits(data, bot).get("extra") or [], "current": rt.st.get("current"),
           "job": (rt.st.get("job") or {}).get("label"), "on": rt.st.get("on", True), "paused": rt.paused(),
           # the last deeds with the world's verdict (effects.py): сработало / без толку / по кругу / не вышло / прервано
           "effects": [{k: r.get(k) for k in ("t", "key", "label", "how", "why")} for r in rt.st.get("effects") or []],
           "held": [{"key": k, "label": lb} for k, lb in effects.held(rt)],
           # the resident agent's own edits (routine off <дело>, routine add '…', 11.11)
           "ownOff": [str(k) for k in rt.st.get("ownOff") or []], "ownItems": rt.st.get("ownItems") or []}
    if ctx.vid is None:
        import prospector
        out["note"] = ("разведчик базы (prospector.py): " + prospector.status_line(data, bot)) if prospector.profile(data, bot) \
            else "живёт не в деревне: распорядка деревни нет"
        return out
    # The line of work its playbook is at (worklines.py; no roles since 28.11): its own choice, what it likes, or none.
    try:
        import worklines
        line = ctx.kind()
        mine = worklines.chosen(data, bot)
        out["line"] = {"key": line, "word": worklines.word(line) if line else "",
                       "what": worklines.LINES[line]["what"] if line else "",
                       "why": ("своё занятие «работа»" if mine else "по душе — по словам «кем себя считает»") if line
                       else "без линии работы: общие дела деревни, доска и свои нужды",
                       "calling": village.calling(ctx.members.get(str(int(bot))))}
    except Exception:      # noqa: BLE001
        pass
    try:
        out["stage"] = [ctx.stage(), STAGES.get(ctx.stage())]
    except Exception:      # noqa: BLE001
        pass
    now = time.time()
    seen = set()
    try:
        for d in plan(ctx, rt):
            if d is None or d.key in seen:
                continue
            seen.add(d.key)
            aside = rt.st["aside"].get(d.key, 0)
            out["items"].append({"key": d.key, "label": d.label, "argv": " ".join(d.argv or [])[:160],
                                 "aside": round(aside) if aside > now else None,
                                 "off": any(d.key == k or d.key.startswith(k + "-") for k in out["off"]),
                                 "night": bool(d.night)})
            if len(out["items"]) >= limit:
                break
    except Exception as ex:      # noqa: BLE001
        out["error"] = "%s: %s" % (type(ex).__name__, ex)
    return out
