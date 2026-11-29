"""Part of routine.py (stage Д3, 28.11): taking from stores, wood cutting, gathering, clay.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


# Words a store's "holds" text uses for a thing (as macros.store_for), and what restock takes.
STORE_WORDS = {"flint": (("кремн", "flint"), "flint"), "stick": (("палк", "stick"), "stick"), "clay": (("глин", "clay"), "clay"),
               "stone": (("кам", "stone"), "stone"), "drygrass": (("трав", "сено"), "drygrass"), "firewood": (("дров",), "firewood"),
               "log": (("брев", "брёв", "log"), "log"), "plank": (("доск", "plank"), "plank"),
               "charcoal": (("угол", "угл", "charcoal"), "charcoal"), "nugget": (("самород", "медь", "nugget"), "nugget-nativecopper"),
               "peatbrick": (("торф", "peat"), "peatbrick"),
               "soil": (("почв", "земл", "soil"), "soil")}


# What a key of from_store is in the census (stocks.matches): clay is clay-red/-blue, not the claystone stones — and not
# the fire clay, kept for the oven and fire bricks (materials.py; taken by its code, from_store(ctx, "clay-fire")).
CENSUS_MATCH = {"log": "log-placed-", "clay": "=clay-red|=clay-blue", "stone": "stone-", "flint": "=flint", "stick": "=stick",
                "drygrass": "=drygrass", "firewood": "=firewood", "plank": "plank-", "charcoal": "=charcoal",
                "nugget": "=nugget-nativecopper", "soil": "soil-"}


# Whole codes without a dash (12.10: «thatch» — 68 lay in the crate while the roofing craft asked for hay bales).
EXACT_PLAIN = {"thatch", "firewood", "stick", "flint", "drygrass", "charcoal", "rope", "cattailtops", "papyrustops",
               "tuleroot", "cattailroot", "papyrusroot", "resin", "firestarter", "forge", "peatbrick"}


def stored_firestarter(ctx):
    """A firestarter lying in the village's stores, taken from there instead of a new one made (19.10 e336: «в
    сундуках много огнив… должны их брать»: 8 in the chests of the first village, each made by one with none in its bag)."""
    return store_exact(ctx, "firestarter", 1)


TAKEN_KEEP = 1800        # what the bot took from a store stays out of the tidy-up this long
# A take step's result out of a container (the mod's TakeFrom: «took redmeat-cooked x3 from 48755 112 60713»), not a kiln's
# «took … out of the pit» nor a pickup off the ground
STORE_TAKE_RX = re.compile(r"\btook [a-z0-9-]+ x\d+ from -?\d+ -?\d+ -?\d+")


def took_note(r, msg):
    """What a take brought (its codes) noted with the time: the tidy-up leaves it alone for TAKEN_KEEP (12.10 Ждана took
    sticks, planks and dry grass for her work, and the tidy-up carried them back before the work came: 36 sticks there
    and back in 45 minutes)."""
    got = re.findall(r"took ([a-z0-9-]+) x(\d+)", msg or "")
    if not got or r is None:
        return
    now = time.time()
    taken = {c: t for c, t in (r.flag("taken") or {}).items() if now - t < TAKEN_KEEP}
    # How much of each, too (15.11 «Проба»: Ульяна's soil from the store thrown out by the bag's junk shed a few seconds
    # later, Гостомысл's clay put back by `storeall`, Марфа's parsnip by the village's surplus — each in its own tidy-up,
    # taken again at once): the tidy-ups leave this much of the code in the bag, not the whole of what it holds.
    counts = {c: n for c, n in (r.flag("taken-n") or {}).items() if c in taken}
    for code, n in got:
        taken[code] = now
        counts[code] = int(counts.get(code, 0)) + int(n)
    r.set_flag("taken", taken)
    r.set_flag("taken-n", counts)


def taken_lately(ctx):
    """Codes this bot took from a store in the last TAKEN_KEEP seconds."""
    rt = getattr(ctx, "rt", None)
    if rt is None:
        return set()
    now = time.time()
    return {c for c, t in (rt.flag("taken") or {}).items() if now - t < TAKEN_KEEP}


def taken_held(ctx):
    """{code: n} of what this bot took from a store in the last TAKEN_KEEP seconds, as much as it took (the whole of what the
    bag holds of it when the count was not noted): a clean-up of the bag (the room for it, the junk shed, `storeall`, the
    village's surplus to the stores) leaves that much in the bag — it was taken for a work that has not come yet, and
    putting it away took it from the work (the take and the put back, round and round every few seconds)."""
    rt = getattr(ctx, "rt", None)
    if rt is None:
        return {}
    now = time.time()
    counts = rt.flag("taken-n") or {}
    return {c: int(counts.get(c, 10 ** 6)) for c, t in (rt.flag("taken") or {}).items() if now - t < TAKEN_KEEP}


def held_in(held, rx):
    """How much of `held` (taken_held) the pattern rx covers."""
    return sum(n for code, n in held.items() if re.search(rx, code))


def bag_full_for(ctx, what, bid=None):
    """No place in the bag for it: 16 of 16 taken and none of it there to lay on (18.10 e282: Вышата, a full bag, sent to
    the store for sticks and dry grass again and again — «my bag is full»), or its stacks there all whole (16.11 «Проба»
    e161: Гостомысл with 64 clay in one place, «взять clay: … my bag is full» again and again). what: a code, a part of one,
    or «a|b» of the restock's words; bid: another resident's bag (a give to it)."""
    try:
        if (ctx.used() if bid is None else ctx.used(bid)) < 16:
            return False
        import stocks
        rx = re.compile(r"^(?:%s)" % "|".join(re.escape(w.lstrip("=")) for w in str(what).split("|") if w.strip()))
        for c, n in (ctx.bag() if bid is None else ctx.bag(bid)):      # (code, n) of each place
            c = str(c or "").split(":")[-1]
            if rx.search(c) and int(n or 1) < stocks.stack_of(c):
                return False
        return True
    except Exception:       # noqa: BLE001
        return False


def store_ok(ctx, row):
    """A store row the resident may take from: not set aside (stocktake), not in another's home, not kept for a project it
    does not build nor the destination of its own goal in hand (goalstore.reserved, 16.11 «Проба» заказ 183)."""
    import homes
    import stocktake
    if not stocktake.available(ctx.rt, row) or homes.foreign(ctx, row.get("pos")):
        return False
    try:
        import goalstore
        return not goalstore.reserved(ctx, row.get("pos") or [])
    except Exception:       # noqa: BLE001
        return True


def room_first(ctx, what):
    """The bag's unload before a take it has no room for (bagtidy.unload_deed: to the stores, what it goes for kept), or
    None — nothing to unload, or an unload failed lately (the stores full: their mark is set, stores_grow makes one).
    Never from inside its own look: the unload asks the trees what the bag's things are for (bagjunk → skilltree.ready),
    a tree's way «со склада» with the bag full comes back here, and so on down (23.11.2026 «Проба»: Лука's full bag stood
    the heads' loop of the whole service for over 15 minutes) — asked again meanwhile, it is «not now» (None)."""
    try:
        import bagtidy
        return bagtidy.unload_deed(ctx, getattr(ctx, "rt", None), keep=[str(what)])
    except Exception:       # noqa: BLE001
        return None


def store_exact(ctx, item, n):
    """A deed taking exactly `item` (a full code) from the village's store the census finds it in, or None."""
    import stocktake
    if ("-" not in item and item not in EXACT_PLAIN) or ctx.rt is None or ctx.rt.flag("nostore-" + item, 0) > time.time():
        return None
    try:
        import stocks
        import homes
        pos, have = stocks.store_with("=" + item, max(1, n), near=ctx.pos(), area=("village-%s" % ctx.vid) if ctx.v else "base",
                                      available=lambda row: store_ok(ctx, row))
    except Exception:       # noqa: BLE001
        return None
    if not pos or not have:
        return None
    if bag_full_for(ctx, item):
        return room_first(ctx, item)
    me = ctx.pos()
    if me and math.dist([me[0], me[-1]], [pos[0], pos[-1]]) > 80:
        return Deed("travel-store", "вернуться к складу деревни (%s)" % item, ["travel", "%d,%d" % (pos[0], pos[-1])], quiet=True)
    return Deed("restock-" + item, "взять со склада: %s" % item,        # (22.11: not where — learnt on opening)
                ["restock", "=" + item, "n=%d" % max(1, min(32, n)), "at=%d,%d,%d" % tuple(pos)],
                ok=r"took (?!nothing)|взял", done=lambda r, c, msg: took_note(r, msg),
                fail=lambda r, c, msg, item=item: stocktake.failed(r, c, msg, "nostore-" + item))


def store_tool(ctx, kind):
    """A tool of that kind from the village's store, by the exact code the census finds there (axe: axe-felling-copper,
    axe-flint — not a pickaxe, which «axe» as a part of the code would take too), or None."""
    try:
        import stocks
        rows = stocks.where(kind + "-", ctx.pos(), ctx.data, kinds=("store",))
    except Exception:       # noqa: BLE001
        return None
    for h in rows:
        code = str(h.get("code") or "").split(":")[-1]
        if re.match(tool_rx(kind), code):
            d = store_exact(ctx, code, 1)
            if d:
                return d
    return None


def from_store(ctx, item, n):
    """Takes it from a store of the village that keeps it (the board's stores, by what they hold), unless that store was
    found out of it lately; None: no such store."""
    import stocktake
    # A thing of its own kind (stone-granite for granite cobble, clay-blue, plank-birch): that very thing, from the store
    # the census finds it in (12.10: 302 granite stones lay in the crates by the store while Тихон asked his neighbours
    # for 8 eighteen times — «stone» looked for stones of any rock, and a craft's lack was only ever asked for).
    exact = store_exact(ctx, item, n)
    if exact:
        return exact
    if re.match(ROOTS, item):
        # Raw roots only as they are: a part of the code takes the roasted ones (20.10 e400 Богумила put 8 roasted roots
        # in the stores for the village and took them back at once, 16 of them, «взять со склада: cattailroot» for her roast).
        return None
    key = "log" if item.startswith("log") else "clay" if item.startswith("clay") else "stone" if RAW_STONE.match(item) else item
    if ctx.rt is None or ctx.rt.flag("nostore-" + key, 0) > time.time():
        return None
    # The mod's census of the stores (stocks.py, once a minute): none of it in the village's stores — no trip there;
    # some — straight to the store that holds it (10.10 bots walked to the store and found no dry grass there).
    what = STORE_WORDS[key][1] if key in STORE_WORDS else key
    look = CENSUS_MATCH.get(key, key)
    if key == "log" and item.startswith("log-placed-"):
        # That wood (birch corners of the storehouse), not any logs — and looked for as that wood: 18.10 e270 Вышата
        # walked to Смоляной Бор's basket of pine five times a day for the oak Твердислав had asked, «no matching items».
        what = look = item
    try:
        import stocks
        import homes
        pos, have = stocks.store_with(look, max(1, n), near=ctx.pos(),
                                      area=("village-%s" % ctx.vid) if ctx.v else "base",
                                      available=lambda row: store_ok(ctx, row))
    except Exception:       # noqa: BLE001
        pos, have = None, None
    if have == 0:
        if key == "log" and getattr(ctx, "v", None):
            # None in the stores: off the stack by the store (woodstack.py, e282), as a player takes his stacked logs.
            import woodstack
            return woodstack.take_deed(ctx, n, item.split("-")[2] if item.startswith("log-placed-") else None)
        return None
    if bag_full_for(ctx, what):
        # A full bag takes nothing more (18.10 e282: Вышата 16/16, «взять со склада: stick», «my bag is full»): the bag's
        # tidying first — the unload itself, keeping what it goes for (16.11 «Проба» e161: Гостомысл's «взять clay» with
        # a full bag, again and again, and nothing made room).
        return room_first(ctx, what)
    me = ctx.pos()
    if pos and me and math.dist([me[0], me[-1]], [pos[0], pos[-1]]) > 80:
        # Far out (a scouting trip, a vein): home in hops first — a single walk of 200 m finds no path, and two «no path»
        # lift the bot to the centre as stuck (11.10 Добрыня 230 m south).
        return Deed("travel-store", "вернуться к складу деревни (%s)" % what, ["travel", "%d,%d" % (pos[0], pos[-1])], quiet=True)
    if pos:
        return Deed("restock-" + key, "взять со склада: %s" % what,
                    ["restock", what, "n=%d" % max(1, min(32, n)), "at=%d,%d,%d" % tuple(pos)],
                    ok=r"took (?!nothing)|взял", done=lambda r, c, msg: took_note(r, msg),
                    fail=lambda r, c, msg, key=key: stocktake.failed(r, c, msg, "nostore-" + key))
    if key not in STORE_WORDS:
        # Made things (roofing pieces, a door, a bed) from a store of «разное» (the player, 10.10: «глянуть на складе,
        # там много строительных элементов» — 24 halves and 8 ridge ends lay there while the carpenter cut new ones of
        # hay); none there — the next half hour they are made.
        if not re.match(r"^(slantedroofing|door-|bed-|plank|metalnails|crate|chest)", key) \
                or not any("разн" in (st.get("holds") or "").lower() for st in ctx.view["stores"]):
            return None
        return Deed("restock-" + key, "взять со склада: %s" % key, ["restock", key, "n=%d" % max(1, min(32, n))],
                    ok=r"took (?!nothing)|взял", fail=lambda r, c, msg, key=key: r.set_flag("nostore-" + key, time.time() + 1800))
    words, what = STORE_WORDS[key]
    # A store of «разное» (the vessels by the first store) may keep it too: restock looks in every store round it.
    if not any(any(w in (st.get("holds") or "").lower() for w in words + ("разн",)) for st in ctx.view["stores"]):
        return None
    # Taken exactly (macros.EXACT_TAKE: "clay" is no longer the claystone stones); "took nothing" is no success.
    return Deed("restock-" + key, "взять со склада: %s" % what, ["restock", what, "n=%d" % max(4, min(32, n))],
                ok=r"took (?!nothing)|взял", fail=lambda r, c, msg, key=key: r.set_flag("nostore-" + key, time.time() + 1800))


def wood_route_available(rt, wood, pos):
    """A failed approach is temporary: a gate may open, but retrying it every minute is no work."""
    now = time.time()
    # Another resident's failure counts too (17.10 e197: Олеся walked to the pine Чеслава had found no path to 46 s before).
    import unreachable
    return all(rec.get("until", 0) <= now or math.dist([pos[0], pos[-1]], rec["pos"]) > 20
               for rec in (rt.flag("wood-routes-" + wood) or [])) \
        and not unreachable.blocked(getattr(rt, "data", None), "wood-" + wood, pos, now)


WOOD_WAYS = 8               # ways round the centre a grove is looked for in, 100 blocks out
WOOD_REST = 2 * 3600        # all of them looked at in vain: felling near the village again after this
# …and the eight ways not walked round again before this (19.10 e388: no acacia for the tannin round Смоляной Бор —
# Вышата and Чеслава every two hours a felling «в 512 м нет» and then eight «искать рощу (acacia)», all in vain).
WOOD_SCOUT_AGAIN = 24 * 3600


def wood_scouted_lately(rt, wood):
    at = rt.flag("wood-scouted-" + wood) if rt is not None else None
    return bool(at) and time.time() - float(at) < WOOD_SCOUT_AGAIN


def wood_route_failed(rt, wood, pos, msg):
    # The next way, not the first again (19.10 e323/e301 Твердислав: «no path to 504781 116 514798» ×3, the scouting
    # began from way 0 each time, found the same pines, walked at them again — «искать рощу (pine)» round and round).
    way = rt.flag("wood-way-" + wood)
    rt.set_flag("wood-far-" + wood, (int(way) + 1) if isinstance(way, int) else 0)
    if not re.search(r"no path|stuck on the way|could not get through|no safe way|cannot reach", msg or "", re.I):
        return
    now = time.time()
    point = [int(pos[0]), int(pos[-1])]
    import unreachable
    until = unreachable.mark(getattr(rt, "data", None), "wood-" + wood, point, getattr(rt, "id", None), now) or now + 900
    records = [rec for rec in (rt.flag("wood-routes-" + wood) or [])
               if rec.get("until", 0) > now and math.dist(point, rec["pos"]) > 20]
    rt.set_flag("wood-routes-" + wood, (records + [{"pos": point, "until": until}])[-8:])


def woodcut(ctx, wood):
    """Felling trees of a wood: near the bot while there are some within 64 m; when they are gone, a grove is looked for
    farther out (round the centre, 100 blocks out, eight ways in turn), walked to and felled there."""
    rt, c = ctx.rt, ctx.center()
    if hasattr(ctx, "has") and not ctx.has("axe"):
        # No axe in the bag: felling with the hands is no felling (19.10 21:03 e393 Твердислав, a shovel and a knife:
        # «рубка (pine)» — chop «trunk remains after axe strike; inspect axe», eight pieces left in the crown). One from
        # the village's store first, else a stone one knapped, else asked for — as a player fetches his axe.
        d = store_tool(ctx, "axe")
        if d:
            return d
        if ctx.count(r"^axehead-") or ctx.count(r"^flint$"):
            return Deed("tool-axe", "сделать каменный топор для рубки", ["tool", "axe"], ok=r"crafted [1-9] axe")
        # Flint asked of the neighbours too (12.11 «Проба» e34: Василиса carried 11 while Ярополк had none to knap).
        return (want_once(ctx, "axe", 1, "рубить деревья") or from_store(ctx, "flint", 2)
                or want_once(ctx, "flint", 2, "сколоть топор"))
    # The chop wants two empty places in the bag for the logs (ForestWork.cs): room made first, as before a knapping
    # (27.10 Железный Брод: Лада walked 60 m to the pines with a full bag — «keep two empty bag slots before cutting» —
    # and the felling was set aside for an hour). The tree «место в сумке» makes it (the store, food into a vessel, logs
    # to the stack, a neighbour); none of its ways goes — the chop is tried and says so.
    if hasattr(ctx, "used") and ctx.used() >= 15 and rt is not None:
        import skilltree
        room = skilltree.step(ctx, rt, skilltree.ROOM, 1)
        if room:
            return room
    # A felling left unfinished blocks every new chop («unfinished forestry job»): resumed once, then let go (18.10 e223:
    # Чеслава's «рубка (pine)» failed so four times and rested an hour, Олеся's three times, the hut short of 39 logs).
    left = rt.flag("wood-unfinished") if rt is not None else None
    # An unfinished felling of a tree the village's rule keeps is let go, not gone back to (the mod resumes it with any
    # next chop): cancelled first (13.11 «Проба», Забава and the walnut).
    try:
        import woodcutter
        kept = woodcutter.protected_felling(ctx)
    except Exception:      # noqa: BLE001
        kept = None
    if kept:
        return Deed("woodcut-cancel", "снять рубку: " + kept, ["chop", "cancel=true"],
                    done=lambda r, c2, msg: r.set_flag("wood-unfinished", 0),
                    fail=lambda r, c2, msg: r.set_flag("wood-unfinished", 0))
    if left == 1:
        return Deed("woodcut-resume", "доделать начатую рубку", ["chop", "resume=true"], ok=r"felled|collected|done",
                    done=lambda r, c2, msg: r.set_flag("wood-unfinished", 0),
                    fail=lambda r, c2, msg: r.set_flag("wood-unfinished", 2))
    if left == 2:
        return Deed("woodcut-cancel", "снять зависшую рубку", ["chop", "cancel=true"],
                    done=lambda r, c2, msg: r.set_flag("wood-unfinished", 0),
                    fail=lambda r, c2, msg: r.set_flag("wood-unfinished", 0))
    if c is None and not ctx.home():
        # In the wild — no village, no home of its own: the nearest tree of any kind (the skill looks up to 512 m), not
        # the pines of a village style nobody has here (20.10 lab: larches about, «рубка (pine)» found nothing to do).
        return Deed("woodcut-any", "рубка (ближайшее дерево)", ["woodcut", "n=4"], ok=r"felled")
    far = rt.flag("wood-far-" + wood) if rt is not None else None     # None: near; an int: the way to look next; [x, y, z]: a grove
    if isinstance(far, int) and far >= WOOD_WAYS:
        # Every way looked at in vain: near the village again after a while (trees grow back, saplings were planted), not
        # never (19.10 Твердислав stood at wood-far 8: no felling at all, near or far).
        since = rt.flag("wood-far-at-" + wood)
        if not since:
            rt.set_flag("wood-far-at-" + wood, time.time())
        elif time.time() - float(since) > WOOD_REST * (3 if wood_scouted_lately(rt, wood) else 1):
            rt.set_flag("wood-far-" + wood, None)
            rt.set_flag("wood-far-at-" + wood, None)
            rt.set_flag("wood-way-" + wood, None)
            far = None
    if isinstance(far, list) and len(far) == 2:
        far = 0                             # a grove remembered without its height (before 11.10): looked for again
    import ridge
    data = getattr(ctx, "data", None)
    if isinstance(far, list) and (not wood_route_available(rt, wood, far)
                                  or ridge.high(data, far[0], far[-1], ridge.ref_of(data, c, ctx.home()))):
        far = 0                             # (one up on the ridge, remembered before 18.10: looked for again)
        rt.set_flag("wood-far-" + wood, far)
    if isinstance(far, list):
        pos = ctx.pos()
        if pos and math.dist([pos[0], pos[-1]], [far[0], far[-1]]) > 24:
            # With its height when known (11.10 a goto with x and z only went for y 1 where the place was not loaded:
            # «no path to 505530 1 507925», walked to and back again and again).
            ys = ["y=%d" % far[1]] if len(far) == 3 else []
            return Deed("wood-go-" + wood, "к роще (%s)" % wood, ["goto", "x=%d" % far[0], "z=%d" % far[-1]] + ys + ["near=6"],
                        fail=lambda r, c2, msg: wood_route_failed(r, wood, far, msg))
    elif isinstance(far, int) and c:
        # One the scouting found (the board's finds), not one where no tree could be reached (a steep hillside).
        bad = rt.flag("wood-bad-" + wood) or []
        groves = sorted((f["pos"] for f in (ctx.view.get("finds") or {}).get("trees " + wood) or []
                         if math.dist([f["pos"][0], f["pos"][-1]], c) >= 30), key=lambda g: math.dist([g[0], g[-1]], c))
        # Not down in a ravine (11.10 Тихон felled pines 11 blocks below the village and found no way back up), nor up on
        # a ridge (18.10 e252: Твердислав to the pines on the gravel ridge at 127, the centre at 115 — «no path» ×3).
        low = (ctx.home() or [0, 117, 0])[1] - 8
        ref = ridge.ref_of(data, c, ctx.home())
        grove = next((g for g in groves if all(math.dist([g[0], g[-1]], b) > 20 for b in bad)
                      and not (len(g) == 3 and g[1] < low) and not ridge.high(data, g[0], g[-1], ref)
                      and wood_route_available(rt, wood, g)), None)
        if grove:
            rt.set_flag("wood-far-" + wood, [grove[0], grove[1], grove[-1]] if len(grove) == 3 else [grove[0], grove[-1]])
            ys = ["y=%d" % grove[1]] if len(grove) == 3 else []
            return Deed("wood-go-" + wood, "к роще (%s)" % wood, ["goto", "x=%d" % grove[0], "z=%d" % grove[-1]] + ys + ["near=6"],
                        fail=lambda r, c2, msg: wood_route_failed(r, wood, grove, msg))
        if far >= WOOD_WAYS:
            return None                         # no grove of it round the village: the agent hears of the failures
        a = math.radians(45 * far)
        sx, sz = int(c[0] + 100 * math.cos(a)), int(c[1] + 100 * math.sin(a))

        def found(r, c2, msg, far=far, low=(ctx.home() or [0, 117, 0])[1] - 8, ref=ref):
            # The first tree of the answer that is not down in a ravine (the next way out), not up on the ridge and not
            # where an approach failed lately (17.10 e197: the first line was the same pathless pine every time; the rest
            # of the answer was never looked at). Its height: the ground at its foot, not the log block the find named
            # (18.10 e252: «504834 128 515027», a block up the trunk).
            m = next((m for m in re.finditer(r"(-?\d+) (-?\d+) (-?\d+) log-grown-" + wood, msg or "")
                      if int(m.group(2)) >= low and not ridge.high(getattr(c2, "data", None), int(m[1]), int(m[3]), ref)
                      and wood_route_available(r, wood, [int(m[1]), int(m[2]), int(m[3])])), None)
            if m:
                foot = ridge.ground(getattr(c2, "data", None), int(m[1]), int(m[3]))
                r.set_flag("wood-far-" + wood, [int(m[1]), foot + 1 if foot is not None else int(m[2]), int(m[3])])
                r.set_flag("wood-way-" + wood, far)     # the way it was found in: a failed walk goes on from the next
                r.set_flag("wood-scouted-" + wood, None)
            else:
                r.set_flag("wood-far-" + wood, far + 1)
                if far + 1 >= WOOD_WAYS:
                    r.set_flag("wood-scouted-" + wood, time.time())     # all eight in vain: not again for a day
        return Deed("wood-scout-%s-%d" % (wood, far), "искать рощу (%s)" % wood,
                    ["find", "what=log-grown-" + wood, "r=48", "x=%d" % sx, "z=%d" % sz], done=found)
    # None of it near: look farther next time (no news for the agent). The skill has looked up to 512 m since 17.10 (e150)
    # and says so — «в 512 м нет», which this never read as «none»: 19.10 e361 Чеслава and Вышата tried «рубка (acacia)»
    # three times in a row every half hour, no acacia anywhere round Смоляной Бор.
    def unfelled(r, c2, msg, far=far):
        none_near = re.search(r"в \d+ м нет", msg or "")
        try:                                # (a tree named by place that was none, or with no way: not sent to again for an hour)
            import woodcutter
            woodcutter.remember_trunks(r, wood, msg)
            woodcutter.record_felling(c2.data, c2.id, msg)
        except Exception:      # noqa: BLE001
            pass
        if re.search(r"\bfelled [1-9]", msg or ""):
            # Trees came down before a later step stopped (the axe broke, the bag filled, no way to the next tree): the
            # felling went on, it is no failure in a row (11.11 «Проба» Ярополк: «рубка (pine)» ×4 in the overseer's
            # report, 2–3 trees felled in each). The hook's progress (fails 0) starts the streak afresh (_failed_body).
            r.st.setdefault("fails", {})["woodcut-" + wood] = 0
        if "unfinished forestry job" in (msg or "") or "chop resume=true" in (msg or ""):
            # (the mod's «axe broke … chop resume=true», «keep two empty bag slots … chop resume=true»: the felling waits
            # suspended — resumed next, with room made and an axe first, not a fresh one refused for it)
            r.set_flag("wood-unfinished", 1)        # resumed next (above), then cancelled if that does not go
        elif none_near and not isinstance(far, list) and wood_scouted_lately(r, wood):
            # The eight ways were walked round in vain lately: a rest again, not another round (e388).
            r.set_flag("wood-far-" + wood, WOOD_WAYS)
            r.set_flag("wood-far-at-" + wood, time.time())
        elif none_near and not isinstance(far, list):
            r.set_flag("wood-far-" + wood, 0)
        elif "no path" in (msg or "") or none_near or "stuck on the way" in (msg or ""):
            # (a grove felled out: 11.10 Тихон walked to it and back again and again)
            # No way to the trees here (11.10 Тихон went to the same hillside pines a dozen times): another grove.
            here = far if isinstance(far, list) else (c2.pos() or [0, 0, 0])[::2]
            r.set_flag("wood-bad-" + wood, ((r.flag("wood-bad-" + wood) or []) + [[int(here[0]), int(here[-1])]])[-8:])
            r.set_flag("wood-far-" + wood, 0)
    argv = ["woodcut", "n=4", "wood=" + wood]
    try:
        import woodcutter
        blocked = woodcutter.avoided(rt, wood) if rt is not None else []
        if blocked:
            argv.append("avoid=" + json.dumps(blocked[-24:], separators=(",", ":")))
    except Exception:      # noqa: BLE001
        pass
    def felled_done(r, c2, msg):
        try:
            import woodcutter
            woodcutter.record_felling(c2.data, c2.id, msg)
        except Exception:      # noqa: BLE001
            pass
    d = Deed("woodcut-" + wood, "рубка (%s)" % wood, argv, ok=r"felled", fail=unfelled, done=felled_done)
    # Trees came down (felled N) before a later step of the four stopped it — the bag full, the next tree out of reach: the
    # felling moved, and an occupation counts it so, not as a failure to be «tried and not came off» (15.11 «Проба» Забава
    # 10:50–11:48 ×5, 70 oak logs collected; Путята: «felled 1, collected 10 maple logs» — «уже пробовал(а) и не вышло: рубка»).
    d.progress = r"\bfelled [1-9]"
    return d


def gather(ctx, item, n):
    """The deed that brings more of a raw material (None: not a raw one): from the village's store when it keeps it,
    else from the land."""
    d = from_store(ctx, item, n)
    if d:
        return d
    if item.startswith("log-placed-") or item == "log":
        wood = item.split("-")[2] if item.startswith("log-placed-") else ctx.wood()
        if not ctx.has("axe"):
            return None
        room = room_before_gather(ctx, "log")
        if room is not True:
            return room
        return woodcut(ctx, wood)
    if item == "drygrass":
        if not (ctx.has("knife") or ctx.has("scythe")):
            return None
        room = room_before_gather(ctx, "drygrass")
        if room is not True:
            return room
        # As much as is wanted and a little over, not a full 40 (26.10 Железный Брод: Забава's «медная кирка» wanted
        # 1 dry grass for the pit and mowed 40 — her bag full, the tree's nuggets and the cast had no room)
        return hay_deed(ctx, swings=max(12, min(40, int(n or 0) + 4)))
    return gather_land(ctx, item, n)


def hay_deed(ctx, swings=40):
    """Mowing for dry grass (the steward also mows for the store: thatch roofs)."""
    if True:
        # Mowed grass is only trimmed (it grows back in a while), but round a spot it runs out for now: spots go round
        # the centre, 35 blocks out; an empty one moves the next deed on (no news for the agent).
        argv = ["hay", "r=24", "swings=%d" % swings]
        c, rt = ctx.center(), ctx.rt
        # Rings of 7 spots, 35 to 185 blocks out: the grass by the village mowed (10.10 winter, the storehouse's roof
        # waited for hay), the steward goes further and further (the player: «деревенский может гулять далеко, если что-то
        # нужно добыть»).
        k = rt.flag("hay-spot", 0) if rt is not None else 0
        # Places with much tall grass on the board first (the player showed one, 11.10: «запомните мою позицию, тут
        # очень много сухой травы»), then round the centre.
        grass = [f["pos"] for f in (ctx.view.get("finds") or {}).get("tall grass") or []]
        if k < len(grass):
            argv += ["x=%d" % grass[k][0], "z=%d" % grass[k][-1]]
        elif c and k - len(grass):
            kk = k - len(grass)
            a = math.radians(60 * (kk % 7) + 20 * (kk // 7))
            ring = 35 + 30 * (kk // 7)
            argv += ["x=%d" % int(c[0] + ring * math.cos(a)), "z=%d" % int(c[1] + ring * math.sin(a))]
        return Deed("hay", "срезать сухую траву", argv, ok=r"dry grass \+[1-9]", quiet=True,
                    fail=lambda r, c2, msg, k=k, n=len(grass): r.set_flag("hay-spot", (k + 1) % (42 + n)))


REED_TOPS = ("cattailtops", "papyrustops")


ROOM_ASIDE = 900        # a try to make room that came to nothing (nothing to put away, no store): not again for so long


def room_before_gather(ctx, item):
    """No trip out for raw material with a full bag (14.11 «Проба» Путята: 16 of 16 places, the routine sent him «к глине
    деревни» to dig clay with no place for it — what is dug that does not fit is lost). True: the bag takes what the trip
    brings (a free place, or some of it already lies there to be added to). A Deed: room is made first (the role's tidy, the
    junk shed, the stock `storeall`). None: no room and none to make just now (set aside) — the trip is left out."""
    item = str(item or "")
    try:
        if not bag_full_for(ctx, re.sub(r"^=", "", item)):
            return True
    except Exception:      # noqa: BLE001
        return True
    if item == "firewood" and ctx.count(r"^log-placed-"):
        return True                         # split from the logs it carries: places about the same
    rt = getattr(ctx, "rt", None)
    if rt is not None and (rt.st.get("aside") or {}).get("room-first", 0) > time.time():
        return None
    try:
        for d in tidy(ctx, ctx.kind()):     # the role's own tidy: spare tools, surplus stacks, junk — what it has no use for
            if d is not None:
                return d
    except Exception:      # noqa: BLE001
        pass
    try:
        import bagjunk
        d = bagjunk.shed_deed(ctx, rt)
        if d is not None:
            return d
    except Exception:      # noqa: BLE001
        pass

    def failed(r, c, msg):
        r.st.setdefault("aside", {})["room-first"] = time.time() + ROOM_ASIDE
    return Deed("room-first", "освободить сумку перед добычей (%s): лишнее на склад" % item, ["storeall"], night=True, fail=failed, quiet=True)


CLAY_PER_BLOCK = 5          # a raw clay block dug gives ~5 clay (15.11: 16 blocks → 81)
CLAY_STACK = 64
BAG_PLACES = 16             # a bare body's bag (Ctx.used counts as if it had 16)


def clay_blocks(ctx, n):
    """Blocks of raw clay to dig for n clay, no more than the bag takes: the room left on its clay stacks plus its free
    places, 64 a place."""
    try:
        have = ctx.count(r"^clay-")
        stacks = -(-have // CLAY_STACK) if have else 0
        room = (stacks * CLAY_STACK - have) + max(0, BAG_PLACES - int(ctx.used() or 0)) * CLAY_STACK
    except Exception:      # noqa: BLE001 — the bag unread: a small dig
        room = 2 * CLAY_STACK
    want = max(1, -(-int(n) // CLAY_PER_BLOCK))
    return max(0, min(want, 32, room // CLAY_PER_BLOCK))


def gather_land(ctx, item, n):
    """The rest of gather: raw materials from the land — with room in the bag first (room_before_gather)."""
    room = room_before_gather(ctx, item)
    if room is not True:
        return room
    return _gather_land(ctx, item, n)


def _gather_land(ctx, item, n):
    """gather_land's trip itself."""
    if item in ("peat", "peatbrick"):
        return peat_trip(ctx, n)
    if item == "stick":
        import stickwork
        return stickwork.deed(ctx, n)
    if item == "flint":
        return Deed("flint", "собрать кремень", ["flint", "n=6", "r=48"], ok=r"flint")
    if RAW_STONE.match(item):
        return Deed("stones", "собрать камни", ["stones", "n=12", "r=40"], ok=r"stone")
    if item.startswith("clay"):
        if not ctx.has("shovel"):
            return None
        clay_free(ctx)              # (an older look's «none in sight» from elsewhere gives way — e9)
        # Where the village's clay is, when it is known and not here (20.10: the clay 240 m south of Смоляной Бор Вышата
        # dug on 19.10 — «digclay» round the village found none in 48 m, set aside for two hours, the mold waited).
        spot, pos = clay_spot(ctx), ctx.pos()
        if spot and pos and math.dist([pos[0], pos[-1]], [spot[0], spot[2]]) > 16:
            far = math.dist([pos[0], pos[-1]], [spot[0], spot[2]]) > 60
            return Deed("clay-go", "к глине деревни (%d %d)" % (spot[0], spot[2]),
                        ["travel", "%d,%d" % (spot[0], spot[2])] if far else ["goto", "x=%d" % spot[0], "z=%d" % spot[2], "near=4"],
                        quiet=True)
        def dug_out(r, c, msg, spot=spot):
            if re.search(r"рядом нет rawclay|nothing like rawclay|только огнеупорная", msg or ""):
                _clay_looked_mark(r, c)     # where the look saw none (clay_free, clay_spot)
            # Nothing left there (dug out): the place is forgotten, the scouting (clay) looks on.
            if spot and re.search(r"рядом нет rawclay|nothing like rawclay", msg or ""):
                import poimemory
                poimemory.forget(c.data, r"^rawclay-", spot, 48)
            elif not spot and re.search(r"рядом нет rawclay|только огнеупорная", msg or ""):
                # No place of red or blue known and none in sight round about (or only fire clay): one round of search
                # over — the last resort may take the fire clay for ordinary things (clay_ok), not a search for ever.
                mark_clay_none(c, r, "на виду вокруг нет" if "только" not in (msg or "") else "на виду только огнеупорная")
        # At the village's clay, its own key: a dig round the village that found none sets «digclay» aside for hours, and
        # that held this one too (20.10 12:15: Вышата came to the clay and stood, «по распорядку дел нет»).
        # n is the clay wanted; `digclay n=` counts BLOCKS, ~5 clay each — and no more than the bag takes (15.11 «Проба»
        # Зарево: «глина» asked 16 → 16 blocks → 81 clay, the bag full, the rest lay on the ground and was thrown down)
        blocks = clay_blocks(ctx, n)
        if blocks < 1:
            return None
        return Deed("clay-dig" if spot else "digclay", "накопать глины" + (" у глины деревни" if spot else ""),
                    ["digclay", "n=%d" % blocks, "r=48"], ok=r"clay", fail=dug_out)
    if item in REED_TOPS:
        # Cut where reeds grow, never crafted: the only recipe that gives tops cuts up a basket (19.10 e331 Твердислав:
        # «craft cattailtops: missing basket-normal-reed» right after the basket's «missing cattailtops x8», ×5).
        rt = getattr(ctx, "rt", None)
        return reed_tops_deed(ctx, rt, "нарезать верхушек рогоза") if rt is not None and item == "cattailtops" else None
    if item == "firewood":
        if not ctx.has("axe"):
            return None
        if ctx.count(r"^log-placed-"):
            return Deed("firewood", "наколоть дров", ["firewood", "n=6"])
        # No logs to split: from the village's store (it keeps logs), else a tree felled.
        return from_store(ctx, "log", 8) or woodcut(ctx, ctx.wood())
    return None


def crafter(ctx, rt, stage):
    # Tools for everyone, in order: knap with flint, haft on a stick, give it to whom it is for.
    # Every resident of the role (11.10 a second woodcutter, Гордей, came with an empty bag: ctx.who gave only the first).
    plan_all = [(tool, role, t) for tool, role in TOOL_PLAN
                for t in ([ctx.id] if role == "M" else [r for r in ctx.residents() if ctx.kind(r) == role])]
    for i, (tool, role, target) in enumerate(plan_all):
        if target is None or ctx.has(tool, target) or not ctx.body(target):
            continue                        # (a neighbour whose state is not known now is not taken to lack it)
        if any((i.get("code") or "").startswith(tool + "-") for i in ctx.state(target).get("items") or []):
            continue                        # one lies at its feet (its bag was full): it picks it up
        if target != ctx.id and ctx.used(target) >= 16:
            continue                        # no room for it: after the bag is tidied
        # One made for another and still in the bag goes to them (the crafter keeps its own if it was made before).
        keep = 1 if any(t2 == tool and r2 == "M" for t2, r2, _x in plan_all[:i]) else 0
        if target != ctx.id and ctx.count(tool_rx(tool)) > keep:
            if not handoffs.can_receive(ctx.state(target)):
                continue                    # given when they are free
            a, b = ctx.pos(), ctx.pos(target)
            if a and b and math.dist([a[0], a[-1]], [b[0], b[-1]]) > 80:
                continue                    # far apart: given when they meet (11.10 a knife for Ждана 180 m off held up all the rest)
            code, _ = ctx.best(tool_rx(tool))
            yield Deed("give-%s-%s" % (tool, target), "отдать %s: %s" % (code, ctx.name(target)),
                       ["give", "what==" + code, "n=1", "player=" + ctx.name(target)], night=True, hold=target)
            return
        if target != ctx.id:
            # One lying in the village's stores is fetched and handed over, not knapped anew (19.10 e328 Смоляной Бор:
            # 11 flint knives in the baskets, and Вышата knapped a ninth for Олеся).
            code, n_stored = stored_code(ctx, tool_rx(tool))
            d = store_exact(ctx, code, 1) if code and n_stored else None
            if d:
                yield d
                return
        heads = {"knife": "knifeblade", "axe": "axehead", "shovel": "shovelhead", "hoe": "hoehead"}
        # Knapping into a full bag drops the head: the next craft cannot see it and the
        # next routine pass wastes another flint. Free room and recover the existing head.
        if ctx.used() >= 15:
            room = copper_room(ctx, places=2)
            if room:
                yield room
                return
            continue
        part = heads.get(tool, tool) + "-"
        if not ctx.count(r"^" + re.escape(part)) and any(
                (item.get("code") or "").startswith(part) for item in ctx.state().get("items") or []):
            yield Deed("pickup-head-" + tool, "поднять готовую головку инструмента: %s" % tool,
                       ["pickup", "what=" + part, "r=16"], ok=r"picked up [1-9]", quiet=True)
            return
        if not ctx.count(r"^flint$") and not ctx.count(r"^%s-" % heads.get(tool, tool)):
            yield gather(ctx, "flint", 6)
            return
        if not ctx.count(r"^stick$"):
            yield gather(ctx, "stick", 4)
            return
        yield Deed("tool-" + tool, "каменный инструмент: %s%s" % (tool, "" if target == ctx.id else " для " + ctx.name(target)), ["tool", tool])
        return
    # Firing supplies and newly formed wares need room too. Do not wait for copper_age
    # below a blocked kiln to free the bag while neighbours drop deliveries at our feet.
    if ctx.used() >= 15:
        room = copper_room(ctx, places=2)
        if room:
            yield room
            return
    # Stones for the village while it lays in stores (stage 2); later the store keeps them (11.10: «take 12, put away 24»
    # went round and round once the forge was made and copper_room put the stones away).
    if stage == 2 and ctx.count(r"^stone-") < 16:
        yield gather(ctx, "stone", 12)
    # Logs ahead of the huts (the carpenter asks for them then).
    if stage == 2 and ctx.has("axe") and ctx.count(r"^log-placed-") < 24:
        yield gather(ctx, "log-placed-" + ctx.wood(), 24)
    # Logs the carpenter wants: cut them too (the gives above hand them over).
    for w in ctx.view["wants"]:
        if w["for"] != ctx.id and w["item"].startswith("log-placed-") and ctx.count(r"^" + re.escape(w["item"])) < int(w["n"]) \
                and live_log_want(ctx, w):
            d = gather(ctx, w["item"], int(w["n"]))
            if d:
                yield d
    if stage >= 4 and ctx.best(r"^storagevessel-.*-fired$")[0]:
        yield from vessels(ctx, rt)             # a fired vessel in the bag: set down by the store first
    full = ctx.done("store-full")
    if stage >= 4 and full and time.time() - float(full) < 2 * 3600:
        yield from vessels(ctx, rt)             # the stores full: a vessel before the copper (e352)
    if stage >= 4:
        yield from copper_asks(ctx)             # charcoal asked for ahead: the pit takes an hour or more
    if stage >= 3:
        import smeltwork
        yield from smeltwork.resume(ctx, rt)
        yield from smithwork.resume(ctx, rt)    # an unfinished piece survives cancelled bills and panel restarts
        # Wares the neighbours asked for or the agent ordered (shingles for a roof, bricks, pots): every piece formed
        # first, then fired together (a kiln takes 10 dry grass, 8 sticks and fuel however few pieces are in it).
        yield from wares(ctx, rt)
        yield from fill_pits(ctx, rt)           # the holes of kilns made outside the place for firing: filled back
        yield from dig_orders(ctx, rt)          # rock a neighbour asked to have dug (want "dig:<plan>"): the copper pickaxe
        if stage >= 4:
            yield from copper_molds(ctx, rt)    # the molds of every copper tool still to make: formed together, fired 3 at once
        # Firing first, whatever there is of clay (begun kilns, burning ones to empty, raw pieces in the bag).
        yield from kiln_work(ctx, rt)
        yield from wares_out(ctx, rt)           # finished wares to whom or where they were ordered
    if stage >= 4:
        yield from smithy(ctx, rt)              # the next step: a smithy ordered, a forge, then the anvil
        yield from copper_age(ctx, rt)          # the village's goal: copper tools (its waits leave room for the rest)
        yield from anvil_work(ctx, rt)          # all have copper tools: the anvil (900 units) by the village's fire
    if stage >= 3:
        yield from clay(ctx, rt)
    if stage >= 4:
        yield from vessels(ctx, rt)
        import prospectwork
        yield from prospectwork.plan(ctx, rt)


BOWLS_ENOUGH = 8            # the village's bowls (stores, home tables, every resident's bag): the supper's six and two spare
POTS_ENOUGH = 2             # its cooking pots


def neighbours_count(ctx, rx):
    """How many of rx the other residents of its place carry (their bags, state.json) — 0 without a board or bodies."""
    n = 0
    try:
        pat = re.compile(rx)
        for r in ctx.residents():
            if str(r) == str(ctx.id):
                continue
            n += sum(int(k or 0) for c, k in ctx.bag(r) if pat.search(str(c or "")))
    except Exception:       # noqa: BLE001 — no neighbours seen: as before
        return 0
    return n


CLAY_FAR = 360          # the clay a resident saw or dug this far from the centre is the village's (clay_spot)
CLAY_RINGS = (110, 180, 250)    # the clay scouting's rings, eight ways each (the player's village 20.10: clay at 240 m)


def clay_spot(ctx):
    """Where the village digs clay, [x, y, z] or None: the board's (a scouting's find), else the nearest raw clay the
    residents saw or dug (poimemory: their finds, digclay's hits) within CLAY_FAR of the centre."""
    if not hasattr(ctx, "done") or not hasattr(ctx, "center"):
        return None                     # a bare context (no board): nothing known
    spot = ctx.done("clay")
    if isinstance(spot, list) and len(spot) >= 3:
        return spot
    c = ctx.center()
    if not c:
        return None
    rows = []
    try:
        import poimemory
        # Red and blue clay's places (materials.py): the fire clay's is not where the village digs its clay — it is kept.
        rows = [(r["pos"], float(r.get("t") or 0)) for r in poimemory.load(ctx.data)
                if CLAY_SEEN.match(str(r.get("code") or "").split(":")[-1])]
    except Exception:       # noqa: BLE001
        pass
    # And what its own eyes saw on the way (scene's seen.json, 24.11 «Тест-100» e9: Савва's red clay 140 m south-east, seen
    # on his walk, never in the shared finds — those come from `find` only)
    try:
        import scene
        rows += [(s["pos"], s["t"]) for s in scene.seen_blocks(ctx.data, ctx.id, CLAY_SEEN.pattern)]
    except Exception:       # noqa: BLE001
        pass
    # (a place a look from close by found empty since it was seen is no place: dug out, or the eyes were wrong)
    look = clay_looked(ctx)
    seen = [p for p, t in rows if math.dist([p[0], p[2]], c) <= CLAY_FAR
            and not (look and t < look[2] and math.dist([p[0], p[2]], look[:2]) <= CLAY_LOOK_R)]
    return min(seen, key=lambda p: math.dist([p[0], p[2]], c)) if seen else None


CLAY_SEEN = re.compile(r"^rawclay-(red|blue)(-|$)")
CLAY_LOOK_R = 48            # digclay looks this far round (r=48): a place within it, older than the look, was not seen there
CLAY_RELOOK_M = 96          # a look from this far from where the last found none is a new look (peat's PEAT_RELOOK_M)
CLAY_RELOOK_SAME = 600      # a deliberate «глина» looks again from the same spot after this long
CLAY_KEYS = ("digclay", "clay-dig", "tree-глина-накопать")     # the clay dig's set-asides, one look's memory


def clay_looked(ctx):
    """[x, z, t] where and when the last clay dig looked and saw none (routine state aside_at «digclay»), or None."""
    st = getattr(getattr(ctx, "rt", None), "st", None) or {}
    spot = (st.get("aside_at") or {}).get("digclay") or []
    return [float(v) for v in spot[:3]] if len(spot) >= 3 else None


def _clay_looked_mark(r, c):
    """The clay dig found none in sight: where and when (the memory is of a place — clay_free)."""
    try:
        here = c.pos()
    except Exception:      # noqa: BLE001
        here = None
    if here and r is not None:
        r.st.setdefault("aside_at", {})["digclay"] = [round(float(here[0])), round(float(here[-1])), round(time.time(), 2)]


def clay_free(ctx, deliberate=False):
    """The clay dig not set aside here. «Looked and saw none» is the memory of a place and a time, not of the resident
    (24.11 «Тест-100» e9: Савва and Захар, «digclay» ×5 round the village set aside for two to four hours, then from 140 m
    off with red clay in sight their «глина» answered «уже пробовал(а) и не вышло: накопать глины»). As peat_free: the
    set-aside is dropped when it stands CLAY_RELOOK_M from where it looked, when clay was seen since within its sight (its
    own eyes or the village's finds), and — for a deliberate «глина» — after CLAY_RELOOK_SAME from the same spot.
    True when free."""
    rt = getattr(ctx, "rt", None)
    st = getattr(rt, "st", None) or {}
    aside = st.get("aside") or {}
    now = time.time()
    if all(float(aside.get(k, 0) or 0) <= now for k in CLAY_KEYS):
        return True
    look = clay_looked(ctx)
    try:
        here = ctx.pos()
    except Exception:      # noqa: BLE001
        here = None
    set_at = look[2] if look else now
    free = False
    if look and here and math.hypot(float(here[0]) - look[0], float(here[-1]) - look[1]) >= CLAY_RELOOK_M:
        free = True
    elif here and _clay_seen_since(ctx, set_at, here):
        free = True
    elif deliberate and look and now - set_at >= CLAY_RELOOK_SAME:
        free = True
    if free and rt is not None:
        for k in CLAY_KEYS:
            aside.pop(k, None)
        (st.get("aside_at") or {}).pop("digclay", None)
    return free


def _clay_seen_since(ctx, since, here, r=128):
    """Red or blue clay seen after `since` within r of here: by its own eyes or the village's finds."""
    try:
        import scene
        if any(s["t"] > since for s in scene.seen_blocks(ctx.data, ctx.id, CLAY_SEEN.pattern, here, r)):
            return True
    except Exception:      # noqa: BLE001
        pass
    try:
        import poimemory
        return any(CLAY_SEEN.match(str(p.get("code") or "").split(":")[-1]) and float(p.get("t") or 0) > since
                   and math.hypot(p["pos"][0] - here[0], p["pos"][2] - here[-1]) <= r for p in poimemory.load(ctx.data))
    except Exception:      # noqa: BLE001
        return False


CLAY_NONE_TTL = 2 * 3600    # «no red or blue clay to be had» holds this long, then the search goes again


def clay_none(ctx):
    """The village (or this resident, at the base) found no red or blue clay lately: the clay scouting's rings all looked
    at, or a dig round about saw none (mark_clay_none). False on any doubt."""
    try:
        now = time.time()
        mark = ctx.done("clay-none") if hasattr(ctx, "done") and getattr(ctx, "vid", None) is not None else None
        if isinstance(mark, dict) and now - float(mark.get("t") or 0) < CLAY_NONE_TTL:
            return True
        rt = getattr(ctx, "rt", None)
        return rt is not None and now - float(rt.flag("clay-none") or 0) < CLAY_NONE_TTL
    except Exception:      # noqa: BLE001
        return False


def clay_ok(ctx):
    """The clay a resident's ordinary work counts and takes: red or blue (CLAY_OK); fire clay too only as the last resort
    (materials.py, 15.11) — red and blue were searched for and none is to be had: none found lately
    (clay_none), no place of it known (clay_spot), none in the stores. Then ctl's form takes the fire clay and says so."""
    if not clay_none(ctx):
        return CLAY_OK
    try:
        if clay_spot(ctx) or stored(ctx, CLAY_OK):
            return CLAY_OK
    except Exception:      # noqa: BLE001
        return CLAY_OK
    return materials.all_rx("clay")


def mark_clay_none(ctx, rt, why):
    """No red or blue clay to be had (one round of search over): noted for the village (or the resident), the agent told
    once — ordinary things are formed of fire clay meanwhile (clay_ok)."""
    now = round(time.time())
    first = not clay_none(ctx)
    try:
        if getattr(ctx, "vid", None) is not None:
            village.set_done(ctx.data, ctx.vid, "clay-none", {"t": now, "by": ctx.id, "why": why}, ctx.name(ctx.id),
                             "красной и синей глины не нашли (%s)" % why)
    except Exception:      # noqa: BLE001
        pass
    if rt is not None:
        rt.set_flag("clay-none", now)
        if first and ctx.count(r"^clay-fire$"):
            rt.ask(None, "красной и синей глины нет ни на складах, ни на примете (%s). Пока не найдётся обычная, миски, "
                         "горшки и формы слеплю из огнеупорной — в крайнем случае; найдёшь красную или синюю — скажи, где"
                   % why)


def clay(ctx, rt):
    """Clay for pots: looked for round the centre, then on scouting trips 110, 180 and 250 blocks out (eight ways round);
    dug with a shovel and brought home; formed into bowls and a pot, fired in a pit kiln in the workshop ring."""
    spot = clay_spot(ctx)
    have = ctx.count(clay_ok(ctx))     # red and blue: the fire clay is kept (materials.py) but for the last resort
    # Pots: two bowls and a cooking pot, then fired in a pit kiln out in the workshop ring — while the village has few.
    # Counted were the Master's own bag only (13.10: «постоянно лепят горшочки, миски… хотя их уже избыток по
    # инвентарям и сундукам»): since 12.10 the crockery is set down at home (homes.kit_down), the bag emptied, and two
    # bowls and a pot were formed again after every firing — 10 bowls and 4 pots lay in the stores. Now the stores
    # (the census, the home tables too) and the bag; with no census, the bag as before.
    in_stores = stored(ctx, r"^(bowl|claypot)-")
    # …and the neighbours' bags (14.11 «Проба»: валундрагм's bowls had all gone into bags — Ярополк 6, Василиса 4, Марфа 3,
    # the stores 0 — so each one saw «few» and formed more, and Забава in Зарево formed 8 with none in her village yet).
    bowls = ctx.count(r"^bowl-") + (stored(ctx, r"^bowl-") or 0) + neighbours_count(ctx, r"^bowl-")
    pots = ctx.count(r"^claypot-") + (stored(ctx, r"^claypot-") or 0) + neighbours_count(ctx, r"^claypot-")
    few = bowls < BOWLS_ENOUGH or pots < POTS_ENOUGH if in_stores is not None else bowls + pots < 3
    # No clay carried for pots the village does not lack (20.10 12:29 e383: Вышата's 21 clay took the last place of his
    # bag, and the kiln's firewood could not be taken from the store — he went to fell a pine for 4 of it).
    if have < 12 and few:
        d = from_store(ctx, "clay", 16)     # the village's store first (the starter chest has plenty)
        if d:
            yield d
            return
    if not spot and have < 12 and find_near(ctx, "clay"):
        found = find_near(ctx, "clay")          # the scouting found some: no trips of its own
        yield Deed("clay-found", "глина из разведки: %d %d %d" % tuple(found), night=True,
                   fn=lambda c2, found=found: village.set_done(c2.data, c2.vid, "clay", found, c2.name(c2.id), "глина: %d %d %d (по разведке)" % tuple(found)))
        return
    if not spot and have < 12:
        i = rt.flag("clay-scout") or 0
        last = 1 + 8 * len(CLAY_RINGS)
        if i >= last:
            return                          # nowhere near: the agent hears of it once (below)
        c = ctx.center()
        ring = CLAY_RINGS[(i - 1) // 8] if i else 0
        if i == 0:
            sx, sz = c
        else:
            # Not a point up on the ridge (18.10 e206, e217: Вышата sent again and again to 504820 128 515035 and
            # 504742 128 514847, the gravel ridge 12 above the centre): nearer or farther that way, or the next way.
            # The middle ring turned half a way (its look of 64 m falls between the others').
            import ridge
            a = ((i - 1) % 8) * math.pi / 4 + (math.pi / 8 if (i - 1) // 8 == 1 else 0)
            ref = ridge.ref_of(getattr(ctx, "data", None), c, ctx.home())
            spots = [(int(c[0] + d * math.cos(a)), int(c[1] + d * math.sin(a))) for d in (ring, ring - 20, ring + 20, ring - 40)]
            low = [s for s in spots if not ridge.high(getattr(ctx, "data", None), s[0], s[1], ref) and not ridge.wet(getattr(ctx, "data", None), s[0], s[1])]   # (nor on the water: «Зарево», 13.11)
            if not low:
                rt.set_flag("clay-scout", i + 1)
                return
            sx, sz = low[0]

        def looked(r, c2, msg, i=i):
            # red or blue (materials.py): a patch of fire clay is not where the village digs its clay for pots
            m = re.search(r"(-?\d+) (-?\d+) (-?\d+) (?:game:)?rawclay-(?:red|blue)", msg or "")
            if m:
                pos = [int(v) for v in m.groups()]
                village.set_done(c2.data, c2.vid, "clay", pos, c2.name(c2.id), "глина найдена у %d %d %d" % tuple(pos))
            elif "loading now" in (msg or "") and (r.flag("clay-look-wait") or 0) < 3:
                r.set_flag("clay-look-wait", (r.flag("clay-look-wait") or 0) + 1)     # the land comes in: the same look again
            else:
                r.set_flag("clay-look-wait", 0)
                r.set_flag("clay-scout", i + 1)
                if i + 1 >= last:
                    r.ask(None, "глины не увидел ни у центра, ни с колец до %d блоков вокруг — она выходит на поверхность "
                          "пятнами, может быть дальше" % CLAY_RINGS[-1])
                    mark_clay_none(c2, r, "разведка на %d блоков вокруг" % CLAY_RINGS[-1])
        if i > 0 and rt.flag("clay-went") != i:
            # Far out in hops (a single walk of 200 m finds no path: copper_finds, from_store).
            yield Deed("clay-go-%d" % i, "в разведку за глиной (%d м)" % ring,
                       ["goto", "x=%d" % sx, "z=%d" % sz, "near=8"] if ring <= 110 else ["travel", "%d,%d" % (sx, sz)],
                       done=lambda r, c2, msg, i=i: r.set_flag("clay-went", i), quiet=True,
                       fail=lambda r, c2, msg, i=i: r.set_flag("clay-scout", i + 1)
                       if re.search(r"no path|stuck on the way|no way there", msg or "") else None)
            return
        # By eye from the ring's point (23.10: the mod's find saw 16 blocks into the ground): the surface up to 128 m.
        yield Deed("clay-find-%d" % i, "искать глину", ["see", "what=rawclay-", "r=128", "n=4"], done=looked)
        return
    if have < 12:
        if not ctx.has("shovel") or not spot or not few:
            return
        d = gather_land(ctx, "clay", 12)        # to the spot (in hops when far), then dug
        if d:
            yield d
        return
    if few and not rt.flag("formed"):
        if bowls < BOWLS_ENOUGH or in_stores is None:
            yield Deed("form-bowl", "слепить миски", ["form", "what=bowl", "n=2"], done=lambda r, c2, msg: r.set_flag("formed", 1))
            return
        yield Deed("form-pot", "слепить горшок", ["form", "what=claypot", "n=1"], done=lambda r, c2, msg: r.set_flag("formed", 2))
        return
    if rt.flag("formed") == 1 and (pots < POTS_ENOUGH or in_stores is None):
        yield Deed("form-pot", "слепить горшок", ["form", "what=claypot", "n=1"], done=lambda r, c2, msg: r.set_flag("formed", 2))
        return
