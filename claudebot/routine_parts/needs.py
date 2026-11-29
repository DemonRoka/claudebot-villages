"""Part of routine.py (stage Д3, 28.11): feeding the hungry, bag tidying and tools, rest, hunger and cooking, peat, fuel and roots.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


import lifetree  # noqa: E402 — the hunger thresholds are the survival tree's, in one place
FEED_BELOW = lifetree.SAT_GIVE  # a neighbour this hungry with no food of its own is fed by one near who has some
FEED_NEAR = 24
FEED_AGAIN = 600            # the same neighbour fed again not before this


def feed_hungry(ctx):
    """Food handed to a hungry neighbour near, with nothing to eat of its own, by one who has some over its own need — not
    promised for the morning (19.10 e333 Смоляной Бор: Чеслава 5 m from Твердислав at 29 % «утром принесу, сейчас
    распорядок занят»; Твердислав with 8 roasted roots «Чеславе отнесу» and sat down to rest, she at 22 % 2.7 m off —
    only the overseer's word moved them)."""
    code, have = ctx.best(FOOD.pattern)
    if not code or not have:
        return
    me = ctx.body() or {}
    mine = float(me.get("sat") or 0) / max(1.0, float(me.get("satMax") or 1500))
    keep = 1 if mine >= 0.5 else 2
    if have <= keep:
        return
    pos, rt = ctx.pos(), getattr(ctx, "rt", None)
    for r in ctx.residents():
        if r == ctx.id:
            continue
        b = ctx.body(r) or {}
        if not b.get("satMax") or b.get("sat") is None or float(b["sat"]) >= FEED_BELOW * float(b["satMax"]):
            continue
        if ctx.count(FOOD.pattern, r):
            continue                        # food of its own: it eats that (hunger's eat-own)
        p = ctx.pos(r)
        if not (pos and p) or math.dist([pos[0], pos[-1]], [p[0], p[-1]]) > FEED_NEAR:
            continue
        if not handoffs.can_receive(ctx.state(r)):
            continue
        if rt is not None and time.time() - float(rt.flag("fed-%d" % r) or 0) < FEED_AGAIN:
            continue
        k = min(2, have - keep)
        name = ctx.name(r)

        def fed(rr, c, msg, r=r, name=name, k=k):
            rr.set_flag("fed-%d" % r, time.time())
            village.diary_add(c.data, c.id, "накормил голодного соседа: %s (%d)" % (name, k))
        yield Deed("feed-%d" % r, "накормить: %s голоден, у меня есть %s" % (name, code),
                   ["give", "what==" + code, "n=%d" % k, "player=" + name], night=True, hold=r, ok=r"gave",
                   done=fed, fail=lambda rr, c, msg, r=r: rr.set_flag("fed-%d" % r, time.time()))
        return


# What a role keeps in its bag; the rest is no use to it and goes when the bag gets full (16 places, no backpacks yet).
KEEP = {"W": r"^(log-placed-|firewood|stick|resin|treeseed-|axe-|knife-|shears-|saw-|torch-|drygrass|rope|logquad-|plank-|debarkedlog-)",
        "C": r"^(log-placed-|firewood|stick|door-|bed-|hay-normal|slantedroofing|thatch|axe-|knife-|plank|stone-|soil-|mudbrick|torch-|shovel-|ladder-|"
             r"clay-|drygrass)",
        # (raw meat stays till roasted: 12.10 the tidying put 11 pieces into a vessel 9 s after the hunt, and they rotted)
        "S": r"^(drygrass|hay-normal|firestarter|knife-|knifeblade-|flint$|hoe-|shovel-|scythe-|woodbucket$|wateringcan-|seeds-|stick|firewood|bowl-|claypot-|stone-|torch-|cattailtops|papyrustops|"
             r"(redmeat|bushmeat|poultry)-raw$)",
        "M": r"^(flint|stick|clay-|knife-|axe-|shovel-|hoe-|pickaxe-|knifeblade|axehead|shovelhead|hoehead|stone-|bowl-|claypot-|.*-raw|crucible|toolmold|ingotmold|nugget-|ingot-|pan-|charcoal|.*head-copper|tongs|rope|"
             r"shingle-|rawbrick|burnedbrick|flowerpot|crock|jug-|clayplanter|wateringcan|ore-|cobblestone-|forge$|anvil-|hammer-|"
             r"saw-|sawblade-|chisel-|metalnailsandstrips-|metalplate-|workitem-|drygrass|firewood|log-placed-|soil-|storagevessel|torch-)",
        # A soul without a role (occupation.py «склад»): its tools, food and valuables stay anyway (tidy), and a fire's makings.
        "_": r"^(torch-|firestarter|rope|stick$|drygrass$|firewood$|bowl-|claypot-)"}


TIDY_FAR = 60           # farther than this from the stores a bag not quite full waits to be tidied


def tidy(ctx, kind):
    """A full bag (14 of its 16 places taken) gets room: food and tree seeds stay (seeds plants them in a grove), the
    rest of what the bot's role has no use for goes to the store, and only junk on the ground."""
    bag = ctx.body().get("bag") or []
    if ctx.used() < 14 or kind not in KEEP:
        return
    # Far from the stores with a place or two still free: tidied once back by them, not a walk of its own (19.10 e308
    # Вышата: nine hops from 190 m out to put one gravel away, the bag 15 of 16, and back out for copper).
    stores = [st["pos"] for st in ctx.view.get("stores") or [] if st.get("pos")]
    here = ctx.pos()
    if ctx.used() < 16 and stores and here and min(math.dist([here[0], here[-1]], [p[0], p[-1]]) for p in stores) > TIDY_FAR:
        return
    need = construction_need(ctx)
    import sales
    for code, n in sales.required(ctx).items():
        need[code] = need.get(code, 0) + n
    # Firewood gathered for a charcoal pit (two piles of 32) stays until it is laid.
    import charcoal_duty
    coal_work = charcoal_duty.working(ctx, ctx.rt)
    recent = taken_lately(ctx)          # just fetched from a store for some work: not carried back before it is used
    # Two tools of one kind (14.10 Ждана carried three flint shovels in a full bag): the best stays, the others go to the
    # village's store, where the next one who needs a shovel finds it. Not metal ones (gifts, made for someone).
    spare = spare_tool(bag)
    if spare and TOOL_KINDS.match(spare) and TOOL_KINDS.match(spare).group(1) in owed_tools(ctx):
        spare = None                    # made for a neighbour, waiting to be handed over (e322)
    if spare and spare not in need and spare not in recent and ctx.view["stores"] and ctx.rt is not None \
            and ctx.rt.flag("nostore-" + spare, 0) < time.time():
        yield Deed("tidy-" + spare, "на склад: лишний инструмент %s" % spare, ["putaway", spare, "n=1"], night=True, ok=r"put [1-9]",
                   fail=lambda r, c, msg, code=spare: store_full(r, c, msg, code))
        return
    # More places of one kind than it needs (three stacks of stones, three of logs): the smallest stack goes. Not what
    # the hut being drafted takes (39 logs are three stacks: put away, then fetched again, round and round).
    for prefix, most in STACKS:
        if prefix == "firewood" and (coal_work or (kind in ("C", "W") and has_built(ctx, "woodshed"))):
            continue
        # Count occupied slots, including repeated codes. PutInto consumes the
        # first matching stacks: unload their combined quantity, not a small
        # tail that would merely nibble at a full stack on every retry.
        kinds = {}
        for i in bag:
            c0 = i.get("code") or ""
            if c0.startswith(prefix):
                kinds.setdefault(c0, []).append(i.get("n", 1))
        spare = {c0: stacks for c0, stacks in kinds.items() if norm(c0) not in need and c0 not in recent
                 and not (clay_roof_recipe(c0) and building_keeps(ctx, c0))}
        excess = sum(len(stacks) for stacks in kinds.values()) - most
        if excess > 0 and spare:
            code, stacks = min(spare.items(), key=lambda kv: sum(kv[1]))
            n = sum(stacks[:excess])
            if ctx.view["stores"] and ctx.rt is not None and ctx.rt.flag("nostore-" + code, 0) < time.time():
                yield Deed("tidy-" + code, "на склад: %s ×%d" % (code, n), ["putaway", code, "n=%d" % n], night=True, ok=r"put [1-9]",
                           fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
                return
            # The store full: kept (what the village works with is never thrown on the ground).
    keep = re.compile(KEEP[kind])
    for i in bag:
        code, n = i.get("code") or "", i.get("n", 1)
        if norm(code) in need or code in recent or charcoal_duty.keep(ctx, code) or \
                ((clay_roof_recipe(code) or code.startswith("shingle-burned-")) and building_keeps(ctx, code)):
            continue                    # finished fence/gate and other parts belong to the current building too
        # Roofing of an older draft (a hip roof's corners) and firewood beyond a few: no use to the carpenter now.
        if kind == "C" and code.startswith("slantedroofing") and norm(code) not in need:
            # (with no building under way too: 11.10 a thatch roof's pieces stayed in Тихон's full bag after the smithy
            # went over to tiles, and the split firewood fell at his feet)
            # To the store, not the ground (the player, 10.10: building pieces go into the chests; a ridge end the
            # storehouse does not take is the next hut's).
            if ctx.view["stores"] and ctx.rt is not None and ctx.rt.flag("nostore-" + code, 0) < time.time():
                yield Deed("tidy-" + code, "на склад: %s ×%d" % (code, n), ["putaway", code, "n=%d" % n], night=True, ok=r"put [1-9]",
                           fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
                return
            continue
        if code == "firewood" and ctx.count(r"^firewood$") > 8 and not coal_work and not (kind in ("C", "W") and has_built(ctx, "woodshed")):
            # (the carpenter's firewood goes into the woodshed's piles: woodshed_stock). Onto the village's woodpile, not
            # at the feet (woodpile.py, 27.10 Железный Брод: «куча рубленой древесины у костра»); nowhere — kept.
            import woodpile
            d = woodpile.put_deed(ctx, ctx.rt, ctx.count(r"^firewood$") - woodpile.KEEP)
            if d is not None:
                yield d
                return
            continue
        if not code or keep.search(code) or FOOD.search(code) or WEARABLE.match(code) or TOOLS.match(code) or VALUABLE.search(code):
            continue
        if re.match(ROOTS, code) or code.startswith("firestarter"):
            continue                    # its own food to roast and the fire to roast it on (18.10 e224: Твердислав at 11%)
        if code.startswith("treeseed-"):
            continue                    # planted in a grove (seeds), not by the bot's feet: a sapling by the store kept kilns away
        # Into the village's store (where the same lies); the store full, only what is of no use goes on the ground.
        if ctx.view["stores"] and ctx.rt is not None and ctx.rt.flag("nostore-" + code, 0) < time.time():
            yield Deed("tidy-" + code, "на склад: %s ×%d" % (code, n), ["putaway", code, "n=%d" % n], night=True, ok=r"put [1-9]",
                       fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
            return
        if JUNK.match(code):
            yield Deed("tidy-" + code, "освободить сумку: %s ×%d" % (code, n), ["drop", "what==" + code, "n=%d" % n], night=True)
            return
    if kind == "M":
        # The crafter's bag keeps all a workshop takes (KEEP), so nothing above frees it: what the work in hand does not
        # need goes, before any deed of the day digs or crafts into a full bag (e383: Вышата 16 of 16 for hours, «my bag is
        # full» at the store, crushed nuggets on the ground, roots dug for nothing).
        d = copper_room(ctx, places=2)
        if d:
            yield d


TOOL_KINDS = items.tool_rx(items.HAND_TOOLS)
TOOL_TIER = {"flint": 0, "obsidian": 0, "stone": 0, "granite": 0, "andesite": 0, "basalt": 0, "chert": 0, "wood": 0,
             "generic": 0, "copper": 1, "gold": 1, "silver": 1, "tinbronze": 2, "bismuthbronze": 2, "blackbronze": 2,
             "iron": 3, "meteoriciron": 3, "steel": 4}


def bag_compact(ctx, bag):
    """Part stacks of one kind in the bag laid together by the mod (`compact`), when that frees a place: the mod lays them
    together after a put or a take, but what came by pickup, harvest or a gift stays apart (14.10 Ждана: turnips 5 + 6 + 14
    in three places). What the mod cannot lay together (stacks that differ inside — 14.10 Добрыня's bowls 8 + 3 + 2) is
    not asked again for the same bag."""
    if getattr(ctx, "rt", None) is None or not hasattr(ctx.rt, "flag"):
        return None
    kinds = {}
    for i in bag:
        c = i.get("code") or ""
        if c and stack_of(c) > 1:
            kinds.setdefault(c, []).append(int(i.get("n") or 1))
    worth = sorted((c, sorted(ns)) for c, ns in kinds.items() if len(ns) - -(-sum(ns) // stack_of(c)) >= 1)
    if not worth:
        return None
    sig = json.dumps(worth, separators=(",", ":"))
    if (ctx.rt.flag("bag-compact-no") or {}).get("sig") == sig:
        return None

    def laid(r, c, msg, sig=sig):
        if re.search(r"no part stacks|compact: 0 places", msg or ""):
            r.set_flag("bag-compact-no", {"sig": sig, "t": time.time()})
    return Deed("bag-compact", "сложить стопки в сумке: %s" % ", ".join(c for c, _ in worth), ["compact"], ok=r"compact:",
                night=True, quiet=True, done=laid)


def owed_tools(ctx):
    """The tools the crafter makes for its neighbours (TOOL_PLAN) that one of them still lacks: a second one in its bag is
    that neighbour's, not one too many (19.10 e322 Вышата: a knife for Олеся crafted 11:54:58, put away as «лишний
    инструмент» 11:55:04, crafted again 11:55:21, put away again — Олеся had none)."""
    try:
        if ctx.kind() != "M":
            return set()
        out = set()
        for tool, role in TOOL_PLAN:
            if role == "M":
                continue
            if any(ctx.kind(r) == role and ctx.body(r) and not ctx.has(tool, r) for r in ctx.residents() if r != ctx.id):
                out.add(tool)
        return out
    except Exception:      # noqa: BLE001
        return set()


def spare_tool(bag):
    """One tool too many of a kind in the bag (two shovels): the code of the worst of them (by its metal), or None. Metal
    ones stay (VALUABLE: gifts of the players, made for someone)."""
    by = {}
    for i in bag:
        code = i.get("code") or ""
        m = TOOL_KINDS.match(code)
        if m:
            by.setdefault(m.group(1), []).extend([code] * int(i.get("n", 1)))
    for kind, codes in sorted(by.items()):
        if len(codes) < 2:
            continue
        ranked = sorted(codes, key=lambda c: max([TOOL_TIER.get(p, 0) for p in c.split("-")[1:]] or [0]))
        worst = ranked[0]
        if not VALUABLE.search(worst):
            return worst
    return None


WEARABLE = re.compile(r"^(basket-|.*backpack|.*sack)")
# How many places of the bag one kind may take before the smallest stack is put away (a full bag takes no gifts).
STACKS = [("stone-", 1), ("stick", 1), ("log-placed-", 2), ("drygrass", 2), ("firewood", 1), ("cattailtops", 1),
          ("vegetable-", 2), ("slantedroofing", 3)]      # (clay and soil are gathered for bricks: not here)
# Tools never leave the bag when it is tidied (someone gave them, or they are made for someone).
TOOLS = items.tool_rx(items.tools("spear", "bow", "torch", "pan"), "-", also="firestarter")
# What may go on the ground when the bag is full and the store too (no use to the village). Not flax fibres: sacks are
# made of them (12.10). Nor rot and bones: compost and bone meal make black soil (12.10: «гниль нужна для
# крафта чернозёма, её тоже можно хранить»).
JUNK = re.compile(r"^(feather|poultice)")
# Nor what is worth keeping whatever the role (metal, lanterns: mostly gifts of the players).
VALUABLE = re.compile(r"(iron|copper|bronze|steel|gold|silver|brass|lantern|metal|ingot|nugget|gear|candle|oillamp)")


# Where the village's groves grow: between the huts (they stand at 45, 165, 285 degrees), 50 blocks out first; when
# those are full, beside them and farther out (19.10 e386: the three of Смоляной Бор were planted full — «no more room
# here» — and Чеслава and Твердислав carried each new seed round the same three, «no free fertile ground» ×20 a day).
GROVES = [105, 225, 345]
GROVE_RINGS = (50, 70, 90)
GROVE_TURNS = (0, -20, 20)
GROVE_FULL = 2 * 86400          # a full grove is left this long (felled trees free room again); one with no way, 6 h


def grove_spots(c):
    return [[int(c[0] + r * math.cos(math.radians(g + t))), int(c[1] + r * math.sin(math.radians(g + t)))]
            for r in GROVE_RINGS for t in GROVE_TURNS for g in GROVES]


def grove_left(rt, spot, msg):
    """A grove that answered «no room» is full for a while; one the bot found no way to, for some hours. Its land not
    loaded (the plant's centre at y 1: no column read, so no ground seen) is no answer about it."""
    msg = msg or ""
    if re.search(r" of -?\d+ 1 -?\d+ ", msg):
        hold = 600
    elif re.search(r"no more room here|no free fertile ground", msg):
        hold = GROVE_FULL
    elif re.search(r"no path|no way|stuck on the way|cannot reach", msg):
        hold = 6 * 3600
    else:
        hold = 1800
    full = dict(rt.flag("groves-full") or {})
    full["%d,%d" % (spot[0], spot[-1])] = time.time() + hold
    rt.set_flag("groves-full", {k: v for k, v in full.items() if v > time.time()})


def seeds(ctx, rt):
    """Seeds are not thrown away (the admin's wish): tree seeds are planted in a grove between the huts, 50 blocks out
    (one full or with no way to it: the next, beside it or farther out); crop seeds go to the steward for the garden."""
    c = ctx.center()
    if not c:
        return
    code, n = ctx.best(r"^treeseed-")
    if code and n >= 1:
        full = rt.flag("groves-full") or {}
        now = time.time()
        spot = next((p for p in grove_spots(c) if full.get("%d,%d" % (p[0], p[-1]), 0) <= now), None)
        # The planting set aside: no walk to the grove for it either (20.10 11:34–11:46 Олеся went to the grove five times,
        # plant-seeds set aside for two hours after «no free fertile ground», and left it each time for other work).
        if spot and (getattr(rt, "st", None) or {}).get("aside", {}).get("plant-seeds", 0) <= now:
            x, z = spot
            pos = ctx.pos()
            if pos and math.dist([pos[0], pos[-1]], spot) > 24:
                # Walked to first: the plant looks at the ground of the loaded land only, and far off it saw none
                # («… of 504868 1 514912»).
                import ridge
                g = ridge.ground(getattr(ctx, "data", None), x, z)
                yield Deed("plant-seeds-go", "дойти до рощи — посадить семена деревьев",
                           ["goto", "x=%d" % x, "z=%d" % z] + (["y=%d" % (g + 1)] if g is not None else []) + ["near=6"],
                           quiet=True, fail=lambda r, c2, msg, p=spot: grove_left(r, p, msg))
            else:
                yield Deed("plant-seeds", "посадить семена деревьев в роще",
                           ["plant", "what==" + code, "n=%d" % min(n, 8), "x=%d" % x, "z=%d" % z, "r=10"],
                           ok=r"planted (\S+ x)?[1-9]", quiet=True,
                           done=lambda r, c2, msg, p=spot: "no more room here" in (msg or "") and grove_left(r, p, msg),
                           fail=lambda r, c2, msg, p=spot: grove_left(r, p, msg))
    if ctx.kind() != "S":
        steward = ctx.who("S")
        scode, sn = ctx.best(r"^seeds-")
        if steward and scode and handoffs.can_receive(ctx.state(steward)):
            yield Deed("give-seeds", "отдать семена хозяйке: %s ×%d" % (scode, sn),
                       ["give", "what==" + scode, "n=%d" % sn, "player=" + ctx.name(steward)], hold=steward)


def wear(ctx, rt):
    """Bags to wear (a reed basket gives 3 places, a backpack more): put on as soon as there are any in the bag or on
    the ground near (a player gave them), up to the four a body takes."""
    # Only what is in the bag (a player's gift goes there): one lying on the ground is someone's — 10.10 19:48 Добрыня
    # went for the player's backpack lying by the houses and the mod picked up all his things with it.
    import efficiency
    woven = rt.flag("basket-woven-for") if hasattr(rt, "flag") else None
    for_other = isinstance(woven, list) and len(woven) == 2 and time.time() - float(woven[1]) < 3600
    # (not a reed basket woven for a neighbour: 19.10 e306 Богумила put Твердислав's on herself, three on her back)
    have = [c for c, n in ctx.bag() if WEARABLE.match(c) and not (for_other and c == "basket-normal-reed")]
    if not have:
        return
    # The best one in the bag first (the mod puts on the biggest), not the first lying there.
    code = max(have, key=lambda c: efficiency.bag_places(c))
    part = "basket" if code.startswith("basket-") else "backpack" if "backpack" in code else "sack"
    argv = ["wear", "what=" + part, "n=4"]
    # All four places for bags taken (13.11 «Проба» e36: Василиса had four reed baskets on and a fifth in the bag, «all four
    # places for bags are taken» ×3, set aside two hours; Лука and Ярополк the same): a player puts on a bag that gains
    # something, in place of the smallest worn one — and none that gains nothing.
    try:
        body = ctx.body() if hasattr(ctx, "body") else None
        cap = efficiency.capacity(body) if body else None
    except Exception:      # noqa: BLE001
        cap = None
    if cap and cap["holders"] <= 0:
        worn_least = min([p for _c, p in cap["bags"] if p] or [0])
        if efficiency.bag_places(code) <= worn_least:
            return                          # every place taken by bags as big: wearing it changes nothing
        argv.append("swap=1")
    yield Deed("wear-" + part, "надеть: %s" % code, argv, night=True,
               fail=lambda r, c, msg: r.st["aside"].__setitem__("wear-" + part, time.time() + 7200))


# When a resident goes to bed and gets up (game hours, by role: the steward is up first).
BEDTIME = {"S": 21.0, "C": 22.0, "M": 22.5}
WAKE = {"S": 5.5, "C": 6.0, "M": 6.0}


def hut_plan(ctx, bid):
    """The plan its hut was built by (the builder's routine remembers it; the plan file lies in the builder's plans):
    its door (at, stand) and bed (head, feet), or None."""
    for r in ctx.residents():
        st = ctl.read_json(os.path.join(ctx.data, "claudebots", str(r), "brain", "routine.json")) or {}
        rec = (st.get("huts") or {}).get(str(bid))
        if rec and rec.get("plan"):
            plan = ctl.read_json(os.path.join(plans_of(ctx, r), rec["plan"] + ".json"))
            if plan:
                return plan
    return None


def evening(ctx, rt):
    """Evening and night, as a player lives them: two torches made before dark (two dry grass or a reed top and a
    stick each) and lit at the village's fire; at bedtime to bed in its hut till morning, or (no bed yet) to the fire,
    sitting by it and keeping it burning; the torch in the hand on the way is the mod's (Night.cs)."""
    from walking import approach
    h = ctx.hour()
    if h is None:
        return
    kind = ctx.kind() or "S"
    bed, wake = BEDTIME.get(kind, 22.0), WAKE.get(kind, 6.0)
    m = mind_of(ctx)
    if m is not None and m.schedule().get("sleep"):
        bed, wake = m.schedule()["sleep"]       # its character's hours of sleep (mind.py)
    late = (bed <= h < wake) if bed <= wake else (h >= bed or h < wake)
    fire = ctx.done("campfire")
    unlit = ctx.count(r"^torch-.*-extinct-")
    if ctx.count(r"^torch-") < 2 and (h >= 15 or late):
        n = 2 - ctx.count(r"^torch-")
        if ctx.count(r"^stick$") >= n and (ctx.count(r"^drygrass$") >= 2 * n or ctx.count(r"^(cattailtops|papyrustops)$") >= n):
            yield Deed("torches", "сделать факелы", ["craft", "what=torch-basic-extinct-up", "n=%d" % n], night=True)
    if unlit and fire and (17 <= h < bed) and rt.flag("torch-lit") != rt.night_key(ctx):
        # A moment by the fire: the torches catch (and the fire gets a log).
        yield approach(ctx, Deed("torch-light", "зажечь факелы у костра", ["rest", "x=%d" % fire[0], "z=%d" % fire[-1], "r=8", "hours=0.15"],
                   night=True, done=lambda r, c, msg: r.set_flag("torch-lit", r.night_key(c)), quiet=True), fire)
    if not late:
        return
    if m is not None and getattr(m, "off", lambda k: False)("rest"):
        return                                  # бодрость выключена админом: не ложится ни в кровать, ни у костра
    plan = hut_plan(ctx, ctx.id) if ctx.home() else None
    head = ((plan or {}).get("bed") or {}).get("head")
    if head and rt.flag("nobed") != rt.night_key(ctx):
        yield approach(ctx, Deed("sleep", "спать в своей хижине", ["sleep", "bed=%d,%d,%d" % tuple(head), "until=%g" % wake], night=True,
                   ok=r"morning came",
                   fail=lambda r, c, msg: r.set_flag("nobed", r.night_key(c))), head)
    if fire:
        if ctx.count(r"^firewood$") < 3:
            w = own_firewood(ctx) or want_once(ctx, "firewood", 6, "на ночь у костра")
            if w:
                yield w
        # A neighbour asking for food while it has some to spare: the night in rests of an hour, so its gives come between
        # (18.10 e287: Богумила sat out the night by the fire with 10 roasted meat, Вышата and Твердислав at 30–35 % beside
        # her, getfood ×7 — her one rest «till 06:00» left no turn to give).
        hungry = [w for w in (getattr(ctx, "view", None) or {}).get("wants") or [] if w.get("item") == "food" and w.get("for") != ctx.id]
        # So too the steward with food over her own while the village is short: it goes to the stores between (e400).
        short = ctx.kind() == "S" and ctx.count(FOOD.pattern) > SHORT_KEEP and food_short(ctx)
        until = ["hours=1"] if (hungry and ctx.count(FOOD.pattern) > 1) or short else ["until=%g" % wake]
        yield approach(ctx, Deed("rest", "ночь у костра", ["rest", "x=%d" % fire[0], "z=%d" % fire[-1], "r=8"] + until, night=True), fire)
    h0 = ctx.home()
    if h0:
        yield approach(ctx, Deed("rest-home", "ночь у своей хижины", ["rest", "x=%d" % h0[0], "z=%d" % h0[-1], "r=4", "until=%g" % wake], night=True), h0)


def want_rx(item):
    if item == "food":
        return FOOD.pattern
    if item in dict(TOOL_PLAN):
        return tool_rx(item)
    return r"^" + re.escape(item)


def expecting(ctx):
    """A want of this bot that a neighbour can meet now (it has the thing to spare)."""
    for w in ctx.view["wants"]:
        if w["for"] != ctx.id:
            continue
        for r in ctx.residents():
            if r != ctx.id and ctx.count(want_rx(w["item"]), r) > (1 if w["item"] in ("food",) or w["item"] in dict(TOOL_PLAN) else 0):
                return True
    return False


RAW_MEAT = r"^((redmeat|bushmeat|poultry)-raw|fishraw-.+|fish-raw)$"     # a raw fish roasts whole (fishraw.json smeltedStack)


EAT_BELOW = lifetree.SAT_EAT  # its own food is eaten from here on (the mod eats only under a third, a piece at a time)


def hunger(ctx):
    """The routine's hunger: the survival tree's subtree «Еда» (lifetree.food, one for the routine and the soul since
    23.10). Its history stays in lifetree: eaten from the bag under a little under half (e327, e300), raw roasted rather
    than carried (e224), the store, roots (e203, e229), game with a knife (e378, e395), fish (e347), the board's want."""
    import lifetree
    yield from lifetree.food(ctx, getattr(ctx, "rt", None), soul=False)


ROOTS = r"^(cattailroot|tuleroot|papyrusroot)$"
# Loose stones (stone-granite, «stone»), not what is made of them: «stonepath» took the stones' way — fetched from the
# stores as stones, gathered off the land as stones, never crafted (18.11 «Проба» e214: Ярополк's coop lacked 3 stone
# paths, «собрать камни» with 33 stones in the bag, «делать было нечего»).
RAW_STONE = re.compile(r"^stones?(?:-|$)")
ROOTS_FAR = 160             # how far the roots are looked for once none grow within 64 m
ROOTS_WIDE_FOR = 2 * 3600


def cook_failed(r, c, msg):
    """No way to the fire a roast went to: remembered for everyone (unreachable.json), and the next cook roasts at a
    nearer fire (macros cook; 18.10 e225: Богумила sent again and again to the village fire she had no way to)."""
    m = re.search(r"could not get to see the firepit\S* at (-?\d+) (-?\d+) (-?\d+)", msg or "")
    if m:
        import unreachable
        unreachable.mark(getattr(c, "data", None), "firepit", [int(m[1]), int(m[3])], getattr(c, "id", None))
ROAST_FUEL = 13     # firewood a roast of a few roots takes (roast_fuel: the mod's own count)


def roast_fuel(n):
    """Firewood the mod's roast takes for n raw pieces (Cooking.cs RoastSkill: ceil(n·32/24) + 2, at most 32)."""
    return min(32, int(math.ceil(max(1, n) * 32 / 24.0)) + 2)


# ---- a fire's fuel: peat first, then firewood; sticks are the wattle's ----
# 12.11: «Или использовать для розжига палки, а не брёвна, хотя лучше накопать торфа, который тоже есть в
# округе.» The game (peat.json, peatbrick.json, pitkiln.json): a peat block (peat-none|-verysparse) breaks into peatbrick
# ×2±1, no drying; a brick burns 25 s at 900° in a firepit (firewood: 24 s at 700°, a stick 8 s) and a pit kiln takes it
# for its fuel (16 h). The mod feeds a fire peat first, then firewood, the rest, sticks and charcoal last (Cooking.cs
# FireFuelRank) and counts a brick as a firewood.
PEAT_RX = r"^peatbrick$"
PEAT_PER_BLOCK = 2          # bricks a dug peat block gives (2±1)
PEAT_ASIDE = 3 * 3600       # no peat in sight: not looked for again so soon (it does not grow back)


def _peat_set_aside(r, c, secs):
    """Peat set aside for `secs` — and WHERE the look was made and when (17.11 «Проба» Ульяна, Зарево: one look from the
    village found no peat in sight, and for three hours every «торф» of hers, from anywhere, was refused at once — while the
    elder was leading her to a deposit). The memory is of the place: peat_free forgets it far from there."""
    now = time.time()
    r.st["aside"]["digpeat"] = now + secs
    here = None
    try:
        here = c.pos()
    except Exception:      # noqa: BLE001
        pass
    if here:
        r.st.setdefault("aside_at", {})["digpeat"] = [round(float(here[0])), round(float(here[-1])), round(now, 2)]
    else:
        (r.st.get("aside_at") or {}).pop("digpeat", None)


def peat_deed(ctx, n):
    """Peat dug where it is seen (macros `digpeat`: the surface within 128 m, out of the village's centre) for n bricks."""
    blocks = max(1, min(16, int(math.ceil(max(1, int(n or 1)) / float(PEAT_PER_BLOCK)))))

    def none_here(r, c, msg):
        if re.search(r"нет торфа|нет peat|недостижим|рядом нет торфа", msg or ""):
            _peat_set_aside(r, c, PEAT_ASIDE)

    def dug(r, c, msg):
        if re.search(r"got nothing|dug 0 ", msg or ""):     # dug, nothing came to the bag: not again at once
            _peat_set_aside(r, c, PEAT_ASIDE / 3)
    return Deed("digpeat", "накопать торфа на топливо", ["digpeat", "n=%d" % blocks], ok=r"торф|peat", fail=none_here,
                done=dug)


PEAT_FUEL_WALK = 160        # a known place of peat this near is walked to for a fire's or a kiln's fuel


def peat_shovel(ctx, why="копать торф лопатой"):
    """The shovel before peat is dug, as a player takes his: None — it has one; a deed that gets one (the village's store,
    a stone one knapped, the neighbours asked); False — none to be had now (another job, not peat dug by hand). 18.11
    «Проба» the elder: «если копаете землю обязательно используйте инструмент, его можете найти на складе или скрафтить» —
    Забава, no shovel of her own, while Ульяна and Путята took theirs from the store and the rack."""
    if not hasattr(ctx, "has") or ctx.has("shovel"):
        return None
    d = store_tool(ctx, "shovel")
    if d:
        return d
    if ctx.count(r"^shovelhead-") or (ctx.count(r"^flint$") and ctx.count(r"^stick$")):
        return Deed("tool-shovel", "сделать каменную лопату для торфа", ["tool", "shovel"], ok=r"crafted|knapped|made")
    return want_once(ctx, "shovel", 1, why) or False


def peat_trip(ctx, n, far=PEAT_FUEL_WALK):
    """digpeat as a player goes for peat: a shovel first, then from a place where it is in sight — the nearest one the
    village knows (within `far`) walked to when it stands away from it. None: no shovel to be had (the caller's next fuel).
    18.11 e217 «Проба» Забава: the routine's digpeat looked from the village's middle (47832 61009), the peat the elder had
    shown 128 m off and the village's finds 100 m off out of sight — «рядом нет торфа на виду», four times, set aside."""
    tool = peat_shovel(ctx)
    if tool is False:
        return None
    if tool is not None:
        return tool
    return peat_walk(ctx, far) or peat_deed(ctx, n)


def kiln_fuel(ctx, n):
    """The pit kiln's fuel carried in full (n pieces): peat first (12.11), else firewood; None — neither."""
    if int(ctx.count(PEAT_RX) or 0) >= n:
        return "peatbrick"
    if int(ctx.count(r"^firewood$") or 0) >= n:
        return "firewood"
    return None


PEAT_RELOOK_M = 96          # three chunks: a look from farther than this from where none was seen is a new look
PEAT_RELOOK_SAME = 600      # a deliberate «торф» (the occupation) looks again from the same spot after this long
PEAT_SHOWN = "peat-shown"   # brain/ file: when a player last spoke of peat within hearing (brains.Agent.take)
PEAT_WORD = re.compile(r"торф|peat", re.I)


def peat_shown_mark(data, bid):
    """A player spoke of peat where this resident heard it («покажу где торф», «пойдём, я покажу залежь торфа»): the
    memory of «no peat in sight» is not trusted till it looks again."""
    try:
        p = os.path.join(str(data), "claudebots", str(int(bid)), "brain", PEAT_SHOWN)
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except (OSError, ValueError, TypeError):
        pass


def _peat_shown_at(ctx):
    try:
        with open(os.path.join(str(ctx.data), "claudebots", str(int(ctx.id)), "brain", PEAT_SHOWN), encoding="utf-8") as f:
            return float(f.read().strip() or 0)
    except (OSError, ValueError, TypeError):
        return 0.0


def _peat_known_since(ctx, since):
    """The residents' shared memory of places (poimemory): peat seen or dug after `since`, within sight of where this one
    stands (the 128 m the eyes reach) — somebody has found some since the look that found none."""
    try:
        import poimemory
        here = ctx.pos()
        if not here:
            return False
        return any(str(r.get("code") or "").split(":")[-1].startswith("peat-") and float(r.get("t") or 0) > since
                   and math.hypot(r["pos"][0] - here[0], r["pos"][2] - here[-1]) <= 128
                   for r in poimemory.load(ctx.data))
    except Exception:      # noqa: BLE001
        return False


PEAT_AT_SPOT = 12           # standing this near a known peat place is «there»: the look and the dig are from here
PEAT_SPOT_FAR = 400         # a known place farther than this is not a walk for fuel


def peat_spots(ctx):
    """Places of peat this resident knows — her own memories first, then the village's finds, each nearest first: [(distance, [x, y, z], source)]. Her own memories with a place
    that speak of peat (a player showed it: «Торф: пласт там, где показал староста … здесь», soulmem) and the residents' shared finds
    (poimemory, what the digpeat and `где торф` saw). A place where a look from the spot itself found none (set aside
    there, still) is left out. (17.11 «Проба» Ульяна: shown a seam at 47762 111 60901, the occupation «торф» looked from
    wherever she stood and gave up, then the board sent her 250 m east to hunt.)"""
    here = None
    try:
        here = ctx.pos()
    except Exception:      # noqa: BLE001
        pass
    if not here:
        return []
    rt = getattr(ctx, "rt", None)
    st = getattr(rt, "st", None) or {}
    spot = (st.get("aside_at") or {}).get("digpeat") or []
    dud = len(spot) >= 2 and float((st.get("aside") or {}).get("digpeat", 0) or 0) > time.time()
    found = []
    try:
        import soulmem
        for m in soulmem.load(ctx.data, ctx.id):
            p = m.get("pos")
            if isinstance(p, list) and len(p) == 3 and PEAT_WORD.search(str(m.get("text") or "")):
                found.append((p, "память"))
    except Exception:      # noqa: BLE001
        pass
    try:
        import poimemory
        for r in poimemory.load(ctx.data):
            if str(r.get("code") or "").split(":")[-1].startswith("peat-"):
                found.append((r["pos"], "находки деревни"))
    except Exception:      # noqa: BLE001
        pass
    out = []
    for p, src in found:
        d = math.hypot(float(p[0]) - here[0], float(p[2]) - here[-1])
        if d > PEAT_SPOT_FAR or (dud and math.hypot(float(p[0]) - spot[0], float(p[2]) - spot[1]) <= 20):
            continue
        out.append((d, [int(p[0]), int(p[1]), int(p[2])], src))
    out.sort(key=lambda t: (t[2] != "память", t[0]))        # her own place first (nearest), then the village's finds
    return out


def peat_walk(ctx, far=None):
    """A walk to the nearest known peat place when she stands away from it (None when she is there or knows none): the
    look (digpeat sees the surface within 128 m, a seam shown close up) is made from the place itself. far: only places
    this near (a fire's fuel: PEAT_FUEL_WALK), the nearest of them."""
    spots = peat_spots(ctx)
    if far is not None:
        spots = sorted((s for s in spots if s[0] <= far), key=lambda s: s[0])
    if not spots or spots[0][0] <= PEAT_AT_SPOT:
        return None
    d, p, src = spots[0]
    argv = ["goto", "x=%d" % p[0], "z=%d" % p[2], "near=4"] if d <= 110 else ["travel", "%d,%d,%d" % tuple(p)]
    return Deed("peat-spot", "дойти до известного торфа (%s, %d м)" % (src, d), argv, quiet=True)


def peat_free(ctx, deliberate=False):
    """Peat not set aside. «Looked and saw none» is the memory of a place and a time, not of the resident
    (17.11 «Проба» Ульяна: the old one blocked her «торф» at once, twice, with the elder leading her to a deposit): it is
    dropped when she stands PEAT_RELOOK_M or more from where she looked, when a player has spoken of peat within her hearing
    since, when peat has been found near her since (the shared memory of finds), and — for a deliberate «торф» (the
    occupation, the agent's own choice) — after PEAT_RELOOK_SAME seconds from the same spot. The routine's own sends
    (a fire's fuel) keep the whole time."""
    rt = getattr(ctx, "rt", None)
    st = getattr(rt, "st", None) or {}
    now = time.time()
    until = float((st.get("aside") or {}).get("digpeat", 0) or 0)
    if until <= now:
        return True
    spot = (st.get("aside_at") or {}).get("digpeat") or []
    set_at = float(spot[2]) if len(spot) >= 3 else until - PEAT_ASIDE
    free = False
    here = None
    try:
        here = ctx.pos()
    except Exception:      # noqa: BLE001
        pass
    if len(spot) >= 2 and here and math.hypot(float(here[0]) - spot[0], float(here[-1]) - spot[1]) >= PEAT_RELOOK_M:
        free = True
    elif _peat_shown_at(ctx) > set_at or _peat_known_since(ctx, set_at):
        free = True
    elif deliberate and now - set_at >= PEAT_RELOOK_SAME:
        free = True
    if free and rt is not None:
        st["aside"].pop("digpeat", None)
        (st.get("aside_at") or {}).pop("digpeat", None)
    if not free and len(spot) >= 2 and any(d <= PEAT_FUEL_WALK for d, _p, _src in peat_spots(ctx)):
        # Peat the village knows of elsewhere, not where the look found none (peat_spots leaves that place out): free for
        # a walk there (peat_trip), the memory of the empty look kept (18.11 e217 «Проба» Забава).
        return True
    return free


def fire_load(ctx, bid=None):
    """Peat and firewood in the bag: a fire's main fuel, piece for piece."""
    return int(ctx.count(PEAT_RX, *([bid] if bid is not None else [])) or 0) + \
        int(ctx.count(r"^firewood$", *([bid] if bid is not None else [])) or 0)


def sticks_for_wattle(ctx):
    """True while a wattle of the village (a fence of sticks round a garden, a yard) is open: its sticks are not burnt."""
    try:
        return any(wattle_fence(p) and p.get("state") in ("idea", "design", "gather", "build") for p in projects_open(ctx))
    except Exception:      # noqa: BLE001 — no board: nothing waits for sticks
        return False


def huntwork_weigh(ctx, kind):
    """Why this hunter should not go after this game now (huntwork.weigh), or None."""
    import huntwork
    return huntwork.weigh(ctx, kind)


def huntwork_skipped(rt, kind):
    import huntwork
    return huntwork.skipped(rt, kind)


def huntwork_skip(rt, kind):
    import huntwork
    huntwork.skip_kind(rt, kind)


def roast_firewood(ctx, n, why):
    """A deed bringing the fuel a roast of n pieces takes (peat, then firewood: the nearest pile or store the census
    knows, else asked of the neighbours), None when the bag has it. 12.10: Ждана was sent to roast 12 pieces of meat with
    6 firewood — «I need 18 firewood and have 6» five times; the woodshed lay beyond the 16 m the roast looks round."""
    need = roast_fuel(n)
    have = fire_load(ctx)
    if have >= need:
        return None
    return (from_store(ctx, "peatbrick", need - have) or from_store(ctx, "firewood", need - have) or own_firewood(ctx)
            or want_once(ctx, "firewood", need, why))


# What else burns for a roast (Cooking.cs OtherFuelAsFirewood feeds the fire with it and counts it): a stick burns 8 s,
# firewood 24 s (stick.json, firewood.json burnDuration) — three sticks a firewood; two are kept for a firestarter (the
# game's grid recipe firestarter.json «GS,S_»: 2 sticks and dry grass — lifetree.light_sticks).
STICKS_PER_FIREWOOD = 3
STICKS_KEEP = 2
NEIGHBOUR_FIREWOOD_KEEP = 6     # firewood a neighbour keeps for its own night by the fire (gives: keep 6)
ROAST_BLIND_AGAIN = 1200        # a roast with no fuel in the bag (a fire burning there may roast it): not again for so long


def roast_fuel_carried(ctx):
    """Peat and firewood in the bag and the sticks over a firestarter's two, as so many firewood (the mod counts them
    all); no sticks while a wattle of the village waits for them (12.11: sticks are the wattle's)."""
    sticks = 0 if sticks_for_wattle(ctx) else max(0, int(ctx.count(r"^stick$") or 0) - STICKS_KEEP)
    return fire_load(ctx) + sticks // STICKS_PER_FIREWOOD


def roast_fuel_other(ctx, pieces):
    """When neither a store, its own logs nor a neighbour brings firewood: peat dug where it is seen (12.11:
    «лучше накопать торфа»), else an axe from the village's store (then the village's logs, or a tree, are split), else
    sticks for a few pieces — they burn too, but not while a wattle of the village waits for them. None: nothing brings
    fuel. 11.11 «Проба» валундрагм: Василиса, no axe, no firewood, 12 roots — «I need 18 firewood and have 3» three times by
    a fire that burnt her reed tops, the roast set aside half an hour while the village's food alarm was on."""
    short = roast_fuel(max(1, int(pieces or 1))) - fire_load(ctx)
    d = peat_trip(ctx, short) if short > 0 and peat_free(ctx) else None
    if d:
        return d
    if not ctx.has("axe"):
        d = store_tool(ctx, "axe")
        if d:
            return d
    if sticks_for_wattle(ctx):
        return None
    k = max(1, min(int(pieces or 1), 3))
    short = roast_fuel(k) - fire_load(ctx)
    if short <= 0:
        return None
    return gather(ctx, "stick", STICKS_KEEP + short * STICKS_PER_FIREWOOD)


def neighbour_spare_firewood(ctx):
    """A resident of the place carrying firewood over what it keeps for itself (gives: 6): it gives to the want."""
    try:
        return any(int(ctx.count(r"^firewood$", r) or 0) > NEIGHBOUR_FIREWOOD_KEEP for r in ctx.residents() if r != ctx.id)
    except (AttributeError, TypeError, KeyError):
        return False


def roast_blind_ok(ctx):
    """A roast with too little fuel in the bag goes at most once in ROAST_BLIND_AGAIN (a neighbour's fire burning by the
    village's fire may roast a few: the mod counts what it still burns); the rest of the time it is not sent to fail."""
    rt = getattr(ctx, "rt", None)
    if rt is None:
        return False
    if (rt.flag("roast-blind-at") or 0) > time.time() - ROAST_BLIND_AGAIN:
        return False
    rt.set_flag("roast-blind-at", time.time())
    return True


def more_roots_first(ctx):
    """Roots dug on to a batch before the walk to the fire: fewer than 2 a resident (6 to 12) carried, the bot itself fed
    over half, nobody of the place at a quarter or under, room in the bag, and the reeds not set aside (a dig that found
    none: then what is carried is roasted)."""
    try:
        res = ctx.residents()
        batch = max(6, min(12, 2 * len(res)))
        if ctx.count(ROOTS) >= batch or ctx.used() >= 14 or ctx.rt is None:
            return False
        if ctx.rt.st.get("aside", {}).get("roots", 0) > time.time():
            return False

        def fed(r=None):
            b = ctx.body(r) or {}
            return b.get("sat", 1500) / max(1, b.get("satMax", 1500))
        return fed() > 0.5 and all(fed(r) > 0.25 for r in res if ctx.body(r))
    except (AttributeError, TypeError, KeyError):
        return False


ROOTS_FIRE_FAR = 40         # a village fire farther than this: roots dug in a batch before the walk (e354)


def roots_carry(ctx):
    """Roots to carry to the fire at a time: enough for its own fill to three quarters (a roasted root gives 100), at
    least 4, at most 12 (19.10 e354 Вышата: one root dug, 158 m to the fire, roasted and eaten — 311→341 of 1500;
    Твердислав at 20 % with 4, the fire 200 m off)."""
    b = ctx.body() or {}
    sat, top = float(b.get("sat") or 0), float(b.get("satMax") or 1500)
    return max(4, min(12, int(math.ceil((0.75 * top - sat) / 100.0))))


def short_for_fire(ctx):
    """Fewer roots carried than the walk to a far fire is worth, with room in the bag, the reeds not set aside and the
    bot not starving: more are dug first."""
    try:
        if ctx.count(ROOTS) >= roots_carry(ctx) or ctx.used() >= 15:
            return False
        rt = getattr(ctx, "rt", None)
        if rt is not None and rt.st.get("aside", {}).get("roots", 0) > time.time():
            return False
        b = ctx.body() or {}
        if float(b.get("sat") or 0) < 0.06 * float(b.get("satMax") or 1500):
            return False                    # starving: what it has goes on the fire now
        fire, pos = ctx.done("campfire"), ctx.pos()
        return bool(fire and pos and math.dist([fire[0], fire[-1]], [pos[0], pos[-1]]) > ROOTS_FIRE_FAR)
    except (AttributeError, TypeError, KeyError):
        return False


def roots_food(ctx, n):
    """Wild roots for food (the stone age's winter food): reeds by water are cut, their roots dug out (roots: twice,
    the cutting then the digging) and roasted at the village's fire (firewood from the bag, the ground or a chest
    near the fire; asked for when there is none)."""
    raw, have = ctx.best(ROOTS)
    # A batch to the fire, not a root at a time (18.10 e251 Богумила: cut 8 stems, dug 1–2 roots, walked to the fire and
    # roasted 1, again and again — nothing ever left over for the stock): more roots first while the reeds give them and
    # nobody is starving now.
    if raw and (more_roots_first(ctx) or short_for_fire(ctx)):
        raw = None
    n = max(n, roots_carry(ctx) - ctx.count(ROOTS))
    if raw:
        # The roast takes its firewood (the mod's count for the pieces carried; 10.10 20:56 «I need 13 firewood and have
        # 0»): from the nearest pile or store the census knows, else asked of the neighbours.
        fuel = roast_fuel(ctx.count(ROOTS))
        # (sticks count: the mod feeds the fire with them and counts them as firewood by how long they burn)
        fw = roast_fuel_carried(ctx)
        # The roast splits the logs carried (with an axe) and roasts as many pieces as its firewood takes (Cooking.cs,
        # 18.10 e205): with logs and an axe, or firewood for one piece at least, it goes on — not waiting for a neighbour
        # to give some (17:12 Богумила with 7 firewood and 6 roots: three «I need 10», the wait, the village hungry).
        if fw < fuel and fw < roast_fuel(1) and not (ctx.has("axe") and ctx.count(r"^log-placed-")):
            d = roast_firewood(ctx, ctx.count(ROOTS), "пожарить корни")
            if d:
                yield d
                return
            if neighbour_spare_firewood(ctx):
                return                      # a neighbour has some to spare: it is given (the want)
            d = gather(ctx, "firewood", fuel)   # nobody has any: a log split or a tree felled, as a player would
            if d:
                yield d
                return
            # No axe of its own: the store's axe (then logs are split), else sticks for a few pieces (11.11 «Проба»).
            d = roast_fuel_other(ctx, ctx.count(ROOTS))
            if d:
                yield d
                return
            if not roast_blind_ok(ctx):
                return                      # nothing burns and nothing brings it: no roast sent to fail (the want waits)
        # Something to light the fire with: a firestarter (a dry grass and two sticks) or a lit torch.
        if not ctx.count(r"^firestarter") and not ctx.count(r"^torch-.*-lit-"):
            d = stored_firestarter(ctx)
            if d:
                yield d
                return
            if ctx.count(r"^drygrass$") and ctx.count(r"^stick$") >= 2:
                yield Deed("firestarter", "сделать огниво", ["craft", "what=firestarter", "n=1"], night=True)
                return
            if not ctx.count(r"^drygrass$"):
                w = want_once(ctx, "drygrass", 4, "на огниво")
                if w:
                    yield w
            if ctx.count(r"^stick$") < 2:
                yield gather(ctx, "stick", 4)
            return
        yield Deed("cook-roots", "пожарить корни (%d)" % have, ["cook", "what=" + raw], night=True, ok=r"roasted (?!nothing)",
                   fail=cook_failed)
        return
    # Roots in the village's stores first (12.10: 75 lay in the baskets by the store while Гордей dug 1–3 at a time) —
    # for a roast that can go: the roast set aside (12.11 e25 «Проба» Василиса: «a pot stands on that firepit» three
    # times), the winter stock's roots stay in the store (she took 8 for it and the winter stock put them back, 5 times
    # in two minutes).
    aside = getattr(getattr(ctx, "rt", None), "st", {}).get("aside", {})
    for code in () if aside.get("cook-roots", 0) > time.time() else ("tuleroot", "cattailroot", "papyrusroot"):
        d = from_store(ctx, code, max(4, n))
        if d:
            yield d
            return
    # Dug only as the last resort (12.11: «корни рогоза не копать в целом, или копать в крайнем-крайнем случае:
    # рогоз сам не восстанавливается. Лучше искать ягоды, овощи, добывать мясо, ну и огород и погреб») — eating.roots_ok.
    import eating
    if not eating.roots_ok(ctx):
        return
    where = []
    pos = ctx.pos()
    reeds = find_near(ctx, r"^(reeds|cattails)$")      # the scouting's nearest reeds, when there are none round here
    if reeds and pos and math.dist([reeds[0], reeds[-1]], [pos[0], pos[-1]]) > 48:
        where = ["x=%d" % reeds[0], "z=%d" % reeds[-1]]
    # The stems are cut with a scythe or, in the stone age, a knife (Fieldwork.MowSkill): with neither the cutting fails
    # (17.10 Богумила, bag: one stick — «need scythe» three times, then set aside and again). A flint knife first.
    if not ctx.has("knife") and not ctx.has("scythe"):
        if ctx.count(r"^flint$") or ctx.count(r"^knifeblade-"):
            yield Deed("tool-knife", "каменный нож: срезать рогоз", ["tool", "knife"], night=True)
            return
        w = want_once(ctx, "knife", 1, "срезать рогоз на корни")
        if w:
            yield w
        yield gather(ctx, "flint", 2)
        return
    # None within 64 m: the next look goes out to 160 for two hours (19.10 e325 Смоляной Бор: the reeds by the village
    # cut out, «в 64 м нет» ×6 and the roots set aside for hours, Богумила at 5 %, while tule grew 127 m to the west —
    # Ратибор found it and carried roots home).
    rt = getattr(ctx, "rt", None)
    wide = rt is not None and time.time() - float(rt.flag("roots-wide", 0) or 0) < ROOTS_WIDE_FOR
    radius = ROOTS_FAR if wide else 64

    def no_roots(r, c, msg, wide=wide):
        if reeds_missed(r, c, msg):
            r.st["aside"]["roots"] = time.time() + 30          # the next stems, soon
            return
        if "нет" in (msg or "") and not wide:
            r.set_flag("roots-wide", time.time())
            r.st["aside"]["roots"] = time.time() + 30          # farther, soon
            return
        r.st["aside"]["roots"] = time.time() + (1800 if "нет" in (msg or "") else 300)
    yield Deed("roots", "накопать корней на еду", ["roots", "n=%d" % max(4, n), "r=%d" % radius] + where, night=True,
               ok=r"dug [1-9]|mowed [1-9]", fail=no_roots)


FOREIGN_WANT_OLD = 2 * 3600     # a want of logs of another wood than the village's is worked on this long


def live_log_want(ctx, w):
    """Whether a neighbour's want of logs is still worth felling for: one of the village's own wood always; of another
    wood — while fresh (its asker posts it again while the need lasts). 18.10 e270: Твердислав asked for one oak log at
    12:15 for oak planks he never made (the hut went up in pine); Вышата kept going for oak till night, and Смоляной Бор
    has none near."""
    m = re.fullmatch(r"log-placed-([a-z]+)(?:-(?:ud|we|ns))?", str(w.get("item") or ""))
    if not m or m.group(1) == ctx.wood() or not w.get("at"):
        return True
    return time.time() - float(w["at"]) < FOREIGN_WANT_OLD


def want_once(ctx, item, n, why, site=None):
    """A deed that posts a want for the bot (when it has none open for this item that big). site: {"build", "at"} — for
    which building and where (village.post_want); a want without it is asked with no place."""
    w = next((w for w in ctx.view.get("wants") or [] if w["for"] == ctx.id and w["item"] == item), None)
    if w and int(w["n"]) >= n and (w.get("site") or not site):
        return None
    return Deed("want-" + item, "попросить %s ×%d" % (item, n),
                fn=lambda c: village.post_want(c.data, c.id, c.name(c.id), item, n, why, site=site), night=True)


POT_FUEL = 8                # the pot boils on 8 pieces of peat or firewood (Cooking.cs GatherFireLoad)


def pot_fuel_short(ctx):
    """Peat and firewood short of a pot's boil in the bag (the mod adds only what chests within 16 m hold)."""
    return max(0, POT_FUEL - ctx.count(r"^(firewood|peatbrick.*)$"))


def pot_fuel_deed(ctx, why="на котёл"):
    """The deed that brings the pot's fuel before the pot is set to boil, or None (enough, or nothing to be had): the
    woodshed's firewood, the village's peat, its own logs split, else asked of the neighbours. 14.11 «Проба» валундрагм:
    Ярополк's «каша: 2 порц.» failed «I need 8 firewood and have 6» from three deeds over and over — none looked first."""
    short = pot_fuel_short(ctx)
    if not short:
        return None
    return from_store(ctx, "firewood", short + 4) or from_store(ctx, "peatbrick", short) or own_firewood(ctx) or \
        want_once(ctx, "firewood", POT_FUEL, why)


def own_firewood(ctx):
    """Its own logs split with its own axe before firewood is asked of the neighbours (19.10 18:10 e376: Твердислав with 40
    pine logs and an axe in the bag — «попросить firewood ×6»; all Смоляной Бор asked one another for the same few)."""
    if ctx.has("axe") and ctx.count(r"^log-placed-"):
        return Deed("firewood", "наколоть дров", ["firewood", "n=6"], night=True)
    return None
