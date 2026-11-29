"""Part of routine.py (stage Д3, 28.11): copper and tools, veins, smelting, the smithy, anvil, casting, charcoal pits.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def copper_finds(ctx, rt):
    """Copper lying on the ground round the village (the mod's finds: bits of native copper the residents saw), picked
    up: the nuggets are the village's first metal."""
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    lst = finds.get("finds") if isinstance(finds, dict) else finds
    c = ctx.center()
    if not c:
        return
    best = None
    off = rt.flag("copper-off") or {}
    for f in lst or []:
        if "copper" not in str(f.get("ore")) or not f.get("lying") or f.get("state") in ("dug", "empty"):
            continue
        if (off.get(str(f.get("id"))) or [0, 0])[1] > time.time():
            continue                        # could not be reached lately
        # The spot where bits lie (its 4th number: how many), not the find's first (19.10 Вышата, find 108: the first
        # spot 504743 127 515128, the one bit at 504742 118 515131 — out of the look's ±8 in height, «no ore lying
        # within 10 m» 403 times running, every 6 s).
        spots = [s for s in f.get("spots") or [] if isinstance(s, list) and len(s) >= 3]
        spot = max(spots, key=lambda s: s[3] if len(s) > 3 and isinstance(s[3], (int, float)) else 0) if spots else None
        if not isinstance(spot, list) or len(spot) < 3 or spot[1] < 60:
            continue                        # a spot deep down (y 1: no bit lies there) is not walked to
        d = math.dist([spot[0], spot[2]], c)
        if d <= 340 and (best is None or d < best[0]):     # (the copper scouting goes 320 out)
            best = (d, f["id"], spot)
    if best:
        _, fid, spot = best

        def unreached(r, c2, msg, fid=fid):
            # 13.10 find 70, 248 m out on a ridge: a straight walk from the bed, stuck at the wall of the own hut, 14 times
            # since the evening before. Two ways that fail: the find rests a day.
            if not re.search(r"stuck|no path|cannot get closer|cannot reach|caught", msg or ""):
                return
            o = r.flag("copper-off") or {}
            n = (o.get(str(fid)) or [0, 0])[0] + 1
            o[str(fid)] = [0, time.time() + 86400] if n >= 2 else [n, 0]
            r.set_flag("copper-off", o)
            if n >= 2:
                village.diary_add(c2.data, c2.id, "к меди (находка %s) не дошёл дважды — отложил на сутки" % fid)

        def reached(r, c2, msg, fid=fid):
            o = r.flag("copper-off") or {}
            if re.search(r"no ore lying", msg or ""):
                o[str(fid)] = [0, time.time() + 7 * 86400]     # nothing lies there now: the find rests a week
                r.set_flag("copper-off", o)
            elif o.pop(str(fid), None) is not None:
                r.set_flag("copper-off", o)
        here = ctx.pos()
        if here and math.dist([here[0], here[-1]], [spot[0], spot[2]]) > 60:
            # Far: walked in hops of 30 m round the buildings first (macros travel), the bits picked up from close by.
            yield Deed("copper-%s-way" % fid, "дойти к меди (находка %s) перегонами" % fid, ["travel", "%d,%d,%d" % tuple(spot[:3])],
                       quiet=True, done=reached, fail=unreached)
            return
        yield Deed("copper-%s" % fid, "подобрать медь (находка %s)" % fid,
                   ["ores", "what=copper", "take=true", "r=10", "x=%d" % spot[0], "y=%d" % spot[1], "z=%d" % spot[2]],
                   quiet=True, done=reached, fail=unreached)


# ---- the copper age (the player, 10.10: «финальная цель деревни — развиться до как минимум медного века, для
# использования инструментов… по большей части самостоятельно»). The crafter pans sand and gravel for nuggets of native
# copper (the veins under the finds want a copper pickaxe first), forms a crucible and a tool mold (kiln_work fires
# them), and asks for charcoal, which the carpenter burns in a pit; the copper is smelted on the village's fire, cast,
# hafted on a stick and given to whom it is for: a pickaxe for the crafter, an axe and a shovel for the carpenter, a
# hoe for the steward.

# The hammer second: native copper ore from a vein (the pickaxe digs it) gives nuggets only crushed with a hammer
# (4 from a medium chunk); the vein by the village holds some 90 nuggets — the rest of the tools.
COPPER_TOOLS = [("pickaxe", "M"), ("hammer", "M"), ("axe", "C"), ("hoe", "S"), ("shovel", "C"), ("axe", "W")]
TOOL_RU = {"pickaxe": "кирка", "hammer": "молот", "axe": "топор", "hoe": "мотыга", "shovel": "лопата", "prospectingpick": "щуп"}
MADE = {"axe": "axe-felling-copper"}       # the made tool's code (else <tool>-copper)
# Tools whose head a clay mold casts (toolmold-<clay>-fired-<tool>, form what=<tool>), hafted on a stick: what a resident
# may ask the crafter for on the board besides the village's own set (20.10 e404: Нарам's prospecting pick broke, his
# want «prospectingpick-copper» lay on the board, and Вышата poured the copper into the pickaxe's mold).
CAST_TOOLS = ("pickaxe", "hammer", "axe", "hoe", "shovel", "prospectingpick")
# Clay a tool's mold takes (the server's clayform recipes: 12–14 lumps, one spare), not 24 for every one (20.10 e407:
# Вышата with 8 clay and no clay within 7 km — 24 sent him looking for 16 more where 6 would do).
MOLD_CLAY = {"pickaxe": 14, "axe": 13, "shovel": 13, "hoe": 15, "hammer": 14, "prospectingpick": 15}
NUGGETS = 20            # a tool mold takes 100 units: 20 nuggets of native copper (5 units each)
# Charcoal for one smelt of 20 nuggets: the mod starts on ceil((180 + 1.5 * 20) / 40) + 2 = 8, but a cold fire and a
# fresh crucible burn more (19.10 20:06 Вышата: 9 charcoal burned out before the copper melted, «no fuel for the fire»,
# the crucible left on the fire loaded); 11, the same count by units (100), and what the melting did not need comes back.
SMELT_FUEL = 11
FORMED_WAIT = 3 * 3600  # a piece formed and not back from the kiln in this long is taken as lost: formed again
PAN_WOODS = r"^log-placed-(birch|oak|maple|pine|acacia|kapok|redwood|larch|baldcypress|walnut)-ud$"


def cast_wants(ctx):
    """The copper tools the village's board asks the crafter for (a want of <tool>-copper, axe-felling-copper):
    [(tool, bot, want id)], oldest first."""
    out = []
    for w in ctx.view["wants"]:
        item = str(w.get("item") or "")
        tool = next((t for t in CAST_TOOLS if item in (MADE.get(t, t + "-copper"), t + "-copper")), None)
        try:
            bid = int(w["for"])
        except (KeyError, TypeError, ValueError):
            continue
        if tool and bid in ctx.entries:
            out.append((tool, bid, w.get("id")))
    return out


# A village's goal that wants metal (12.11: «Цель деревни — медный век» is no goal of every village any more;
# the elder's `/деревня цель`, the admin's purpose, the elder's standing word or the village's own wants say it).
COPPER_GOAL = re.compile(r"мед(ь|и\b|ью|н)|бронз|желез|стал[ьи]\b|металл|кузн|кузец|наковальн|плавк|литей|"
                         r"copper|bronze|iron|steel|metal|smith|anvil", re.I)


def copper_goal(ctx):
    """The village's goal needs copper: its purpose (text or the aim «механики игры» — every craft of the game, smelting
    too) or a standing word of its elder names metal. Without it the routine makes only the copper tools asked for."""
    v = getattr(ctx, "v", None) or {}
    p = v.get("purpose") or {}
    if "mechanics" in (p.get("aims") or []):
        return True
    words = [str(p.get("text") or "")] + [str(w.get("text") or "") for w in v.get("elderWords") or [] if isinstance(w, dict)]
    return any(COPPER_GOAL.search(t) for t in words)


def copper_requirements(ctx):
    """Each resident has personal tools; another resident of a role does not share the first one's. A copper tool a
    resident asked for on the board comes first: its work waits on it (e404, a miner without his prospecting pick).
    The village's own set (COPPER_TOOLS) only when its goal needs copper (copper_goal)."""
    asked = [(tool, bid) for tool, bid, _w in cast_wants(ctx)]
    if not copper_goal(ctx):
        return list(dict.fromkeys(asked))
    return list(dict.fromkeys(asked + [(tool, bid) for tool, role in COPPER_TOOLS
                                       for bid in ctx.residents() if ctx.kind(bid) == role]))


def copper_tool_rx(tool):
    """Bronze and later tools already meet a copper-age requirement."""
    stem = MADE.get(tool, tool + "-copper").rsplit("-", 1)[0]
    return r"^%s-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$" % re.escape(stem)


def copper_next(ctx):
    """The next copper tool the village makes, (tool, bot), or None when every one has its own."""
    return next(iter(copper_todo(ctx)), None)


def goals_line(data, bot):
    """The village's metal as it stands, one line of facts for every resident's turn: who has which copper tool, the
    nuggets, ore and charcoal in the village (12.11: no «цель — медный век», no split of the work between the
    neighbours — the goal is the elder's or the village's own, the agents decide who does what). "" with no metal at all."""
    try:
        ctx = Ctx(data, bot, ctl.bots_list())
    except Exception:      # noqa: BLE001
        return ""
    if ctx.vid is None:
        return ""
    res = list(ctx.residents())
    have = []
    for b in res:
        tools = [TOOL_RU.get(t, t) for t in CAST_TOOLS if ctx.count(copper_tool_rx(t), b)]
        if tools:
            have.append("%s — %s" % (ctx.name(b), ", ".join(tools)))
    nug = sum(ctx.count(r"^nugget-nativecopper$", b) for b in res)
    chunks = sum(ctx.count(r"^ore-[a-z]+-nativecopper", b) for b in res)
    coal = sum(ctx.count(r"^charcoal$", b) for b in res)
    # The store's chunks are copper too (e401: Вышата «самородков в деревне мало» with 200 chunks in the chests), and each
    # head has its own mold (e404: the prospecting pick's copper went into the pickaxe's).
    stored_ore = stored(ctx, COPPER_ORE) or 0
    if not (have or nug or chunks or stored_ore or cast_wants(ctx) or copper_goal(ctx)):
        return ""
    finds = ctl.read_json(os.path.join(data, "claudebots", "finds.json")) or {}
    tin = [f for f in (finds.get("finds") if isinstance(finds, dict) else finds) or [] if f.get("ore") == "cassiterite"]
    asked = ["%s (%s)" % (TOOL_RU.get(t, t), ctx.name(b)) for t, b, _w in cast_wants(ctx)]
    return ("Медь в деревне: медные инструменты — %s. %s самородков %d, кусков медной руды %d, угля %d; на складах "
            "кусков руды %d. Одна вещь — %d самородков и %d угля на плавку.%s%s Головку инструмента льют в его форму "
            "toolmold-*-fired-<инструмент> (лепка form what=<инструмент>, обжиг в ямной печи, у костра smelt metal=copper "
            "mold=…); чужая форма даст чужую головку. Кусок руды — в самородки молотом в сетке (craft "
            "what=nugget-nativecopper). Олово для бронзы: %s." % (
                "; ".join(have) or ("ни у кого не видно" if stocks_knower(data) else "ни у кого"), "У тебя и в руках соседей" if stocks_knower(data) else "У жителей",
                nug, chunks, coal, stored_ore, NUGGETS, SMELT_FUEL,
                " Просят на доске: %s." % ", ".join(asked) if asked else "",
                " Наковальня — %d самородков." % ANVIL_NUGGETS if not ctx.done("anvil") and not ctx.count(r"^anvil-") else "",
                "найдено (находка %s)" % tin[0]["id"] if tin else "не находили"))


def ideas(data, bot):
    """A few things the resident could take up on its own today (its morning turn shows them): what its role can make or
    start that the village lacks now. The crafter's here; other roles may add theirs (IDEAS)."""
    try:
        ctx = Ctx(data, bot, ctl.bots_list())
    except Exception:      # noqa: BLE001
        return []
    if ctx.vid is None:
        return []
    fn = IDEAS.get(ctx.kind())
    try:
        all_ = list(fn(ctx)) if fn else []
    except Exception:      # noqa: BLE001
        return []
    if len(all_) > 4:                           # a different few each game day (48 minutes)
        k = int(time.time() // 2880) % len(all_)
        all_ = (all_[k:] + all_[:k])
    return all_[:4]


def players_online(data):
    """The players in the game now (AdminLink's admin-players.json, fresh within 10 minutes), bots left out: whom a
    resident could ask or trade with (12.11: the ideas named the player in every world)."""
    p = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    if time.time() - float(p.get("ts") or 0) > 600:
        return []
    bl = ctl.read_json(os.path.join(data, "claudebots", "bots.json"))
    bots = {str(b.get("name") or "").lower() for b in (bl.get("bots") if isinstance(bl, dict) else None) or []}
    return [str(x.get("name")) for x in p.get("players") or [] if x.get("name") and str(x.get("name")).lower() not in bots]


def smith_name(data, bot):
    """The name of a smith of the bot's place (a resident who calls itself a smith, else one at the crafts' line; not the
    bot itself), or None — as prospector.smith_of does (12.11: the texts named «Михаил», the smith of one world's base)."""
    try:
        b = village.load(data)
        vid = village.place_of(b, int(bot))
        names = {int(e["id"]): e.get("name") for e in ctl.bots_list()}
    except Exception:      # noqa: BLE001
        return None
    import worklines
    near = [(k, m) for k, m in sorted(village.residents(b, vid).items()) if int(k) != int(bot) and names.get(int(k))]
    for k, m in near:
        if "кузн" in village.calling(m).lower():
            return names[int(k)]
    for k, m in near:
        if worklines.line_of(data, int(k), member=m or {}) == "M":
            return names[int(k)]
    return None


def smith_words(data, bot, word):
    """«ковать — кузнец <Имя> (ковать <word>)», or that no smith lives here; and the players."""
    who = smith_name(data, bot)
    return ("ковать — кузнец %s (`ковать %s`)" % (who, word) if who else "кузнеца здесь нет") + "; " + players_note(data)


def players_note(data):
    """«игроки в игре: A, B (tell player=<ник> / offer <ник>)», or «игроков в игре нет»."""
    on = players_online(data)
    return ("игроки в игре: %s (`tell player=<ник> '…'`, мена — `offer <ник> …`)" % ", ".join(on)) if on else "игроков в игре сейчас нет"


def crafter_ideas(ctx):
    """What the village lacks that a crafter's hands make (facts and the command; how many and for whom — the agent's)."""
    rt = Routine(ctx.data, ctx.id)
    bills = {b["ware"] for b in rt.st.get("bills") or []}
    s = ctx.who("S")
    if s and "wateringcan" not in bills and not ctx.count(r"^wateringcan-", s):
        yield "лейки у %s (огород) нет — лепка `routine make wateringcan <n> for=<кому>`" % ctx.name(s)
    # Not what the stores hold plenty of already (13.10 e65: «крынки для еды» every morning — 26 crocks lay in the
    # village's stores, empty, and the player: «зачем вы их напекаете, если все они пустые?»).
    if "flowerpot" not in bills and (stored(ctx, r"^flowerpot-") or 0) < 2:
        yield "цветочных горшков в деревне нет — `routine make flowerpot <n>` (to=doors — к дверям домов)"
    p = smithy_project(ctx)
    if p and p.get("state") != "done" and "shingle" not in bills:
        yield "кузня (заказ %s) не достроена, черепицы на складах %d — `routine make shingle <n> for=<кто кроет>`" % (
            p.get("id"), stored(ctx, r"^shingle") or 0)
    if ctx.count(r"^nugget-nativecopper$") < NUGGETS and copper_next(ctx):
        yield "самородков меди %d из %d на вещь; %s" % (ctx.count(r"^nugget-nativecopper$"), NUGGETS, players_note(ctx.data))
    if s and "crock" not in bills and (stored(ctx, r"^crock-") or 0) + ctx.count(r"^crock-", s) < 6:
        yield "крынок на складах и у %s: %d — `routine make crock <n> for=<кому>`" % (
            ctx.name(s), (stored(ctx, r"^crock-") or 0) + ctx.count(r"^crock-", s))
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    if copper_goal(ctx) and not any(f.get("ore") == "cassiterite" for f in (finds.get("finds") if isinstance(finds, dict) else finds) or []):
        yield "олова (касситерита, для бронзы) в округе не находили; %s" % players_note(ctx.data)


IDEAS = {"M": crafter_ideas}


def copper_asks(ctx):
    """The charcoal the next smelt takes, asked of the neighbours before the crafter's other work (the carpenter's pit
    takes an hour or more): when the village's store has none."""
    if not copper_next(ctx):
        return
    # Enough for the tools still to make in one smelt (11.10: two tools, 9 charcoal; the village's basket held 5 and
    # nothing was asked for until the copper was ready — then an hour's wait for the carpenter's pit).
    # One reusable mold per tool type: two neighbours needing axes require two pours.
    pending = collections.Counter(tool for tool, _bid in copper_todo(ctx))
    need = sum(smelt_fuel(NUGGETS * sum(n > batch for n in pending.values()))
               for batch in range(max(pending.values(), default=0)))
    stored = 0
    try:
        import stocks
        stored = sum(h["n"] for h in stocks.where("=charcoal", data=ctx.data, kinds=("store",)) if h.get("area") == "village-%s" % ctx.vid)
    except Exception:      # noqa: BLE001
        pass
    coal = ctx.count(r"^charcoal$")
    if coal + stored >= need:
        return
    w = want_once(ctx, "charcoal", need - coal - stored, "на плавку меди: %s" % ", ".join(TOOL_RU.get(t, t) for t, _b in copper_todo(ctx)))
    if w:
        yield w


ONE_A_PLACE = re.compile(r"^(crock|claypot|storagevessel|crucible|flowerpot|planter|.*mold)")


def kiln_places(contents):
    """Bag places what a kiln holds will take: wares of one to a place (crocks, pots, vessels, crucibles, molds) each
    their own, the rest a place a kind."""
    if not isinstance(contents, dict):
        return 0
    return sum(int(n) if ONE_A_PLACE.match(code) else 1 for code, n in contents.items())


def copper_room(ctx, places=3):
    """Room in the crafter's bag for the copper work (a pan, the crucible, a mold, charcoal, the cast head): whole
    stacks of what it can spare go to the store (soil, a second stack of logs or stones)."""
    bag = ctx.body().get("bag") or []
    if ctx.used() <= 16 - places or not ctx.view["stores"] or ctx.rt is None:
        return None
    # Whole stacks only free a place: what the crafter has no use for goes whole (soil, logs — 11.10 a single stack of 14
    # birch logs and one of 35 stones kept the bag full, and the copper vein was not dug); the stones once the forge is
    # made; of the rest a second stack.
    forge = bool(ctx.done("forge") or ctx.count(r"^forge$") or stored(ctx, r"^forge$"))
    reserved = construction_need(ctx)
    # Chunks of ore while the nuggets are enough or there is no hammer to crush them (19.10 e383 Вышата: 123 poor chunks,
    # two places, a full bag for hours; the store keeps them, ore_from_store takes what a smelt is short of), and a head
    # cast for a tool nobody waits for (20.10: the pickaxe's head of the copper poured into the wrong mold).
    crush = ctx.count(r"^hammer-") and ctx.count(r"^nugget-nativecopper$") < NUGGETS
    todo = {t for t, _b in copper_todo(ctx)} if ctx.vid is not None else set(CAST_TOOLS)
    heads = "|".join(re.escape(t) for t in CAST_TOOLS if t not in todo)
    # The forge made for a smithy not built yet (20.10 12:22: a place of Вышата's 16 for a day, no sticks from the store
    # for the kiln — «my bag is full»): in the store till the smithy stands (smithy fetches it then).
    smithy_up = bool(smithy_cells(ctx, smithy_project(ctx))) if ctx.vid is not None else True
    # Clay while a copper mold or a crucible is still to form, or a ware ordered; else it waits in the store (20.10 12:29:
    # 21 clay after both molds were formed, the bag full for the kiln's firewood).
    molds = ctx.rt.flag("molds") or {}
    to_form = not ctx.count(r"^crucible-") or any(not molds.get(t) and not ctx.count(r"^toolmold-.*-(fired|raw)-%s$" % t)
                                                  for t in todo if ctx.vid is not None)
    clay_keep = 32 if to_form else 16 if any(o["ware"] not in smithwork.PRODUCTS for o in ware_orders(ctx, ctx.rt)) else 0
    held = taken_held(ctx)          # what it took from a store a moment ago stays (15.11: clay and soil taken, put back, taken)
    for rx, keep in ((r"^soil-", len(ctx.rt.flag("pits-fill") or [])), (r"^(gravel|sand)-", 0),
                     (r"^log-placed-", 0 if ctx.count(r"^pan-") else 2), (r"^stone-", 0 if forge else 32),
                     (r"^cobblestone-", 0 if forge else 7), (r"^drygrass$", 12), (r"^vegetable-", 4),
                     (r"^axe-", 1), (r"^knifeblade-", 0 if ctx.has("knife") else 1),
                     (COPPER_ORE.pattern, 10 ** 6 if crush else 0), (r"^(%s)head-copper$" % heads if heads else r"(?!)", 0),
                     (r"^forge$", 1 if smithy_up else 0), (clay_ok(ctx), clay_keep)):
        keep = max(keep, sum(n for code, n in reserved.items() if re.search(rx, code)), held_in(held, rx))
        # (not bowls: clay() keeps three bowls and pots, and put away it forms new ones)
        have = ctx.count(rx)
        for i in sorted((i for i in bag if re.search(rx, i.get("code") or "")), key=lambda i: i.get("n", 1)):
            code, n = i["code"], i.get("n", 1)
            if have - n < keep or ctx.rt.flag("nostore-" + code, 0) > time.time():
                continue
            pos, center = ctx.pos(), ctx.center()
            if pos and center and math.dist([pos[0], pos[-1]], center) > 60:
                return Deed("copper-return-store", "вернуться с добычей к складам деревни",
                            ["travel", "%d,%d" % tuple(center)], quiet=True)
            return Deed("room-" + code, "место в сумке для меди: на склад %s ×%d" % (code, n), ["putaway", code, "n=%d" % n],
                        night=True, ok=r"put [1-9]", fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
    return None


def pan_spots(ctx):
    """Where to pan: by the water the scouting found (lake and river beds are sand and gravel), nearest the centre
    first; then the sand and gravel a look round found."""
    c = ctx.center() or [0, 0]
    spots = sorted(([f["pos"][0], f["pos"][-1]] for f in (ctx.view.get("finds") or {}).get("water") or []),
                   key=lambda p: math.dist(p, c))
    for p in (ctx.rt.flag("pan-extra") or []) if ctx.rt is not None else []:
        if all(math.dist(p, q) > 16 for q in spots):
            spots.append(p)
    return spots


def pan_beds_from_scan(msg):
    """Where to pan in a scan of shallows: gravel or sand within 8 blocks of water a block deep to stand in; the ones with
    something on top (turf, grass, reeds — not water, not stone) get it dug away (dig, up to 6), the place to pan from
    is the first of them. {"dig": [[x, y, z], ...], "at": [x, z]} or None."""
    g = _scan_code(msg)
    if not g:
        return None
    code, (x0, x1, z0, z1, ys) = g
    pann = re.compile(r"^(gravel-|sand-)")
    bottom = re.compile(r"^(gravel-|sand-|soil-|rock-|rawclay|forestfloor|peat)")
    cover = re.compile(r"^(soil-|tallgrass|tallplant|flower|fern|forestfloor|snowlayer|peat)")
    plant = re.compile(r"^(tallgrass|tallplant|flower|fern|snowlayer)")

    def is_air(c):
        return c in ("air", "me")
    wade = [(x, z) for y in ys for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)
            if code(x, y, z) == "water" and bottom.match(code(x, y - 1, z) or "") and is_air(code(x, y + 1, z))]
    if not wade:
        return None
    open_, covered = [], []
    for y in ys:
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                if not pann.match(code(x, y, z) or "") or not any(math.dist((x, z), w) <= 8 for w in wade):
                    continue
                up, up2 = code(x, y + 1, z), code(x, y + 2, z)
                if is_air(up):
                    open_.append((x, y, z))
                # Turf one block thick (grass or reeds on it at most), or reeds or grass right on it: a hole of one.
                elif cover.match(up or "") and (is_air(up2) or plant.match(up2 or "")):
                    covered.append((x, y, z))
    if open_:
        return {"dig": [], "at": [open_[0][0], open_[0][2]], "dug": True}
    if not covered:
        return None
    w0 = wade[0]
    covered.sort(key=lambda p: math.dist((p[0], p[2]), w0))
    dig = []
    for x, y, z in covered[:6]:
        if not is_air(code(x, y + 2, z)):
            dig.append([x, y + 2, z])                   # the grass or reeds on the turf first
        dig.append([x, y + 1, z])
    return {"dig": dig, "at": [covered[0][0], covered[0][2]]}


def vein_from_scan(msg):
    """The native copper ore in a scan, with what covers it (soil, rock: two blocks at most), as dig cells column by
    column from the top; None when there is none."""
    g = _scan_code(msg)
    if not g:
        return None
    code, (x0, x1, z0, z1, ys) = g
    ore = re.compile(r"^ore-[a-z]+-nativecopper")
    cols = {}
    for y in ys:
        for x in range(x0, x1 + 1):
            for z in range(z0, z1 + 1):
                if ore.match(code(x, y, z) or ""):
                    cols.setdefault((x, z), []).append(y)
    cells = []
    deep = 0
    for (x, z), yy in sorted(cols.items()):
        top = max(yy)
        above = []
        for y in range(top + 1, top + 4):
            c = code(x, y, z)
            if c in (None, "air", "me") or str(c).startswith(("tallgrass", "flower", "fern", "snowlayer")):
                break
            above.append(y)
        if len(above) > 2 or any(code(x, y, z) == "water" for y in above):
            deep += len(yy)                     # deeper, or under water: left for a shaft (oredig)
            continue
        if any(re.match(r"^(ore-|crystalizedore-)", str(code(x, y, z) or "")) and not ore.search(str(code(x, y, z)).replace("crystalized", ""))
               for y in above):
            # Under another ore (quartz needs an iron pickaxe): passed by, not planned — one such block stopped the whole
            # dig (11.10 find 5: «took 0 blocks of the vein … too weak for ore-quartz-claystone»; 13.10 find 16 the same).
            continue
        cells += [[x, y, z] for y in sorted(above, reverse=True)] + [[x, y, z] for y in sorted(yy, reverse=True)]
    if cells:
        return {"cells": cells}
    return {"deep": deep} if deep else None


def find_spot(ctx, fid):
    """A find's first spot [x, y, z] (finds.json), or None."""
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    for f in (finds.get("finds") if isinstance(finds, dict) else finds) or []:
        if f.get("id") == fid:
            return (f.get("spots") or [None])[0]
    return None


def built_near(ctx, spot, pad):
    """Whether a place lies within pad blocks of a plot of the board, a building's site or a hut (a shaft is no
    neighbour for a house or a garden)."""
    if not spot:
        return True
    x, z = spot[0], spot[2] if len(spot) >= 3 else spot[1]
    for p in ctx.view.get("plots") or []:
        a = p.get("area")
        if a and a[0] - pad <= x <= a[2] + pad and a[1] - pad <= z <= a[3] + pad:
            return True
    for p in ctx.view.get("projects") or []:
        at = p.get("at") or p.get("near")
        if at and len(at) >= 2 and math.dist([x, z], [at[0], at[-1]]) < pad + 4:
            return True
    for r in ctx.residents():
        h = ctx.home(r)
        if h and math.dist([x, z], [h[0], h[-1]]) < pad:
            return True
    return False


VEIN_PLAN = 2       # vein plans that pass other ores by (13.10); older ones are planned anew
VEIN_FAR = 400      # a copper find farther than this from the village's centre is no vein of its own (copper_vein)


NUGGET_STACK = 128     # the game's maxstacksize of a nugget (itemtypes/resource/nugget.json)


def nugget_room(ctx):
    """Whether the nuggets of a crushed chunk (up to 5, a rich one) go into the bag: a free place, or the nuggets' own
    stack with room for them."""
    n = ctx.count(r"^nugget-nativecopper$")
    return ctx.used() < 16 or bool(n and n % NUGGET_STACK and NUGGET_STACK - n % NUGGET_STACK >= 5)


def nugget_space(ctx):
    """How many nuggets the bag takes now: the free places and what the nuggets' own stack lacks."""
    n = ctx.count(r"^nugget-nativecopper$")
    return max(0, 16 - ctx.used()) * NUGGET_STACK + (NUGGET_STACK - n % NUGGET_STACK if n % NUGGET_STACK else 0)


# Nuggets a chunk of native copper ore crushes into (ore-graded.json metalUnits / 5: poor 15, medium 20, rich 25,
# bountiful 35 units).
ORE_NUGGETS = {"poor": 3, "medium": 4, "rich": 5, "bountiful": 7}
COPPER_ORE = re.compile(r"^ore-(poor|medium|rich|bountiful)-nativecopper-")


def ore_nuggets(ctx):
    """The nuggets the chunks of native copper ore in the bag crush into."""
    out = 0
    for i in ctx.body().get("bag") or []:
        m = COPPER_ORE.match(i.get("code") or "")
        if m:
            out += ORE_NUGGETS[m.group(1)] * int(i.get("n", 1))
    return out


def ore_from_store(ctx, need):
    """Chunks of native copper ore from the village's stores, the richest first, as many as the nuggets short of `need`
    take (20.10 e401: 32 rich and 11 medium chunks lay in Смоляной Бор's chest — some 200 nuggets — while Вышата, a copper
    hammer in his bag, went 200 m out for bits); None when none lie there or none are short."""
    short = need - ctx.count(r"^nugget-nativecopper$") - ore_nuggets(ctx)
    if short <= 0:
        return None
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return None
        area = ("village-%s" % ctx.vid) if ctx.v else "base"
        by = {}
        for h in stocks.holdings(ctx.data):
            code = h["code"].split(":")[-1]
            if h["kind"] == "store" and h.get("area") == area and COPPER_ORE.match(code):
                by[code] = by.get(code, 0) + int(h["n"])
    except Exception:       # noqa: BLE001
        return None
    for code, n in sorted(by.items(), key=lambda kv: -ORE_NUGGETS[COPPER_ORE.match(kv[0]).group(1)]):
        per = ORE_NUGGETS[COPPER_ORE.match(code).group(1)]
        d = store_exact(ctx, code, min(n, -(-short // per)))
        if d:
            return d
    return None


def copper_vein(ctx, rt, need=None):
    """With a copper pickaxe: the native copper under the finds (a surface deposit lies a block or two down) dug out,
    the chunks picked up; with a copper hammer they are crushed into nuggets (`need`: crushed till the bag holds so many,
    else all the chunks the bag has room for)."""
    if ctx.count(r"^hammer-") and ctx.count(r"^ore-[a-z]+-nativecopper"):
        if not nugget_room(ctx):
            # No place for the nuggets (19.10 Вышата crushed 53 chunks in a full bag: the mod put each three on the ground,
            # some 160 nuggets lost): the nuggets to the store first, else no crushing till the bag is tidied.
            nug = ctx.count(r"^nugget-nativecopper$")
            if nug and ctx.view.get("stores") and rt.flag("nostore-nugget-nativecopper", 0) < time.time():
                yield Deed("copper-stow", "на склад: самородки меди — место под дробление",
                           ["putaway", "nugget-nativecopper", "n=%d" % nug], night=True, ok=r"put [1-9]",
                           fail=lambda r, c, msg: store_full(r, c, msg, "nugget-nativecopper"))
            return
        # No more than the bag takes (the mod's craft goes on till the chunks run out: what does not fit falls on the
        # ground), and with a need, no more than it (the chunks keep in a third of the places).
        room = nugget_space(ctx)
        n = room if need is None else min(room, max(1, need - ctx.count(r"^nugget-nativecopper$")))
        yield Deed("crush-ore", "раздробить медную руду молотом", ["craft", "what=nugget-nativecopper", "n=%d" % max(1, n)],
                   night=True)
        return
    if not ctx.count(r"^pickaxe-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)"):
        return
    if rt.flag("vein-pick"):                    # the chunks of the last dig, before they lie long
        yield Deed("vein-pickup", "собрать куски медной руды", ["pickup", "what=ore-", "r=12"], quiet=True,
                   done=lambda r, c, msg: r.set_flag("vein-pick", None), fail=lambda r, c, msg: r.set_flag("vein-pick", None))
        return
    vein = rt.flag("vein")
    home = ctx.center()
    if vein and vein.get("cells") and home and math.dist([vein["cells"][0][0], vein["cells"][0][2]], home) > VEIN_FAR:
        # A vein of another place (20.10 13:09: find 11's, by the first village, 7 km from Смоляной Бор — «к медной жиле»
        # timed out, «dug nothing» ×3): not this village's.
        rt.set_flag("vein", None)
        vein = None
    if vein and vein.get("xray"):
        import veinmap
        mv = veinmap.load(ctx.data).get(str(vein.get("find"))) or {}
        if mv.get("trap") and not mv.get("exit"):
            rt.set_flag("vein", None)           # its shaft has no way up any more (13.10 find 5): not back in there
            vein = None
    if vein and vein.get("cells") and vein.get("plan") != VEIN_PLAN:
        # Planned before other ores were passed by (13.10 find 16: quartz among the cells, «too weak» every two hours):
        # the plan dropped, the find looked at again.
        fid = vein.get("find")
        rt.set_flag("vein", None)
        if fid is not None:
            rt.set_flag("veins-seen", [x for x in (rt.flag("veins-seen") or []) if x != fid])
        vein = None
    if vein and vein.get("cells"):
        if ctx.used() >= 15:
            return                              # room for the chunks first (the bag is tidied)
        cells = vein["cells"][:24]
        pos = ctx.pos()
        # There first: far off, its land is not loaded and the dig takes every cell for open air (11.10 «dug 0 of 24; got
        # nothing» from the village, 100 m off — the ore was all there).
        if pos and math.dist([pos[0], pos[-1]], [cells[0][0], cells[0][2]]) > 12 and time.time() - rt.flag("vein-went", 0) > 600:
            rt.set_flag("vein-went", time.time())   # (once: the dig itself loads the land and walks to the cells since 11.10)
            # In hops, each one's land loaded first (copperscout: a single goto of 100 m found no path, 11.10), and a look
            # for copper bits there on the way.
            yield Deed("vein-go", "к медной жиле у находки %s" % vein.get("find"),
                       ["copperscout", "%d,%d" % (cells[0][0], cells[0][2]), "r=8"], quiet=True)
            return

        def dug(r, c, msg, n=len(cells)):
            v = dict(r.flag("vein") or {})
            # A partial pass does not identify all unfinished cells (the mod lists at most 12).
            # Keep the batch for a retry; already-open cells are safely skipped by DigSkill.
            if not re.search(r"not dug yet|not all|stopped|left on purpose", msg or ""):
                v["cells"] = (v.get("cells") or [])[n:]
            r.set_flag("vein", v)
            r.set_flag("vein-pick", True)
            village.diary_add(c.data, c.id, "копал медную жилу у находки %s" % v.get("find"))

        def too_hard(r, c, msg):
            # A block the pickaxe cannot take among the cells (planned before vein_from_scan passed other ores by): the
            # plan dropped, the find looked at again once with the new plan (13.10 find 16: «too weak for ore-quartz»
            # every two hours).
            if "too weak" not in (msg or ""):
                return
            v = r.flag("vein") or {}
            r.set_flag("vein", None)
            fid = v.get("find")
            again = r.flag("veins-relook") or []
            if fid is not None and fid not in again:
                r.set_flag("veins-relook", again + [fid])
                r.set_flag("veins-seen", [x for x in (r.flag("veins-seen") or []) if x != fid])
        yield Deed("vein-dig", "копать медную жилу", ["dig", "cells=" + json.dumps(cells, separators=(",", ":")), "pickup=false"],
                   ok=r"dug \d+ of", done=dug, fail=too_hard)   # (standing by it, «dug 0 of 24»: someone dug them out already)
        return
    # A vein a shaft has reached (oredig): mapped whole once, then mined by the map, corridors round the quartz
    # (veinmap.py; 13.10: «полное сканирование жилы… типа XRay, но только после того, как до неё докопались»).
    import veinmap
    d = veinmap.deed(ctx, rt)
    if d is not None and ctx.used() < 15:
        yield d
        return
    shafts = [sid for sid in rt.flag("shafts") or [] if not built_near(ctx, find_spot(ctx, sid), 10)
              and not veinmap.trapped(ctx.data, sid)]
    if shafts and ctx.used() < 15:
        sid = shafts[0]                         # (not by a plot or a building: 11.10 find 8 lies by the smithy's site)

        def shaft_end(r, c2, msg, sid=sid):
            r.set_flag("shafts", [x for x in (r.flag("shafts") or []) if x != sid])
            village.diary_add(c2.data, c2.id, "прокопал шахту к медной жиле у находки %s" % sid)
        yield Deed("vein-shaft-%s" % sid, "шахта к медной жиле под находкой %s" % sid, ["oredig", "find=%s" % sid],
                   ok=r"ore|dug|took", done=shaft_end, fail=shaft_end)
        return
    finds = ctl.read_json(os.path.join(ctx.data, "claudebots", "finds.json")) or {}
    lst = finds.get("finds") if isinstance(finds, dict) else finds
    c = ctx.center() or [0, 0]
    done = set(rt.flag("veins-seen") or [])
    again = rt.flag("veins-relook") or []
    cands = []
    for f in lst or []:
        spot = (f.get("spots") or [None])[0]
        # A vein «dug» with no ore got (a shaft down to it, stopped by a block too hard): looked at once more (13.10
        # the player: «мини шахта недалеко, где медь ещё не докопали, но они уже о ней забыли» — find 5, 43 m from the
        # centre, «took 0 blocks of the vein … too weak for ore-quartz-claystone» on 11.10).
        unfinished = f.get("state") == "dug" and not f.get("got") and f.get("id") not in again
        if "copper" not in str(f.get("ore")) or (f.get("id") in done and not unfinished) or not isinstance(spot, list) \
                or len(spot) < 3 or spot[1] < 60 or veinmap.trapped(ctx.data, f.get("id")):
            continue
        if math.dist([spot[0], spot[2]], c) <= VEIN_FAR:        # (another village's finds are not this one's veins)
            cands.append((math.dist([spot[0], spot[2]], c), f["id"], spot))
    if not cands:
        return
    _, fid, spot = min(cands)

    def seen(r, c2, msg, fid=fid, relook=fid in done):
        v = vein_from_scan(msg)
        r.set_flag("veins-seen", [x for x in (r.flag("veins-seen") or []) if x != fid] + [fid])
        if relook and fid not in (r.flag("veins-relook") or []):
            r.set_flag("veins-relook", (r.flag("veins-relook") or []) + [fid])     # (a find is looked at again once)
        if v and v.get("deep"):
            # Under more than two blocks of rock: a shaft down to it (oredig spirals down beside the bit's column, follows
            # the vein it meets and brings the chunks up).
            r.set_flag("shafts", (r.flag("shafts") or []) + [fid])
            village.diary_add(c2.data, c2.id, "под находкой %s медь глубже — %d блоков руды, нужна шахта" % (fid, v["deep"]))
        elif v:
            v["find"] = fid
            v["plan"] = VEIN_PLAN
            r.set_flag("vein", v)
            village.diary_add(c2.data, c2.id, "нашёл медную жилу у находки %s: %d блоков копать" % (fid, len(v["cells"])))
    yield Deed("vein-scan-%s" % fid, "осмотреть медную жилу под находкой %s" % fid,
               ["scan", "box=%d,%d,%d,%d,%d,%d" % (spot[0] - 6, spot[1] - 10, spot[2] - 6, spot[0] + 6, spot[1] + 1, spot[2] + 6)],
               night=True, quiet=True, done=seen)


def vein_holds(rt):
    """The vein's plan has the body (veinjob.py: its orders one after another, the gaps between them short): no deed of
    the routine or the occupation in between (26.10 Железный Брод №10: the plan begun under a find by the tree's oredig)."""
    try:
        import veinjob
        if veinjob.active(rt.data, rt.id):
            return True
    except Exception:      # noqa: BLE001
        pass
    try:                                # (and ground levelled by the village: levelwork.py, 15.11)
        import levelwork
        return levelwork.holds(rt.data, rt.id)
    except Exception:      # noqa: BLE001
        return False


def copper_nuggets(ctx, rt, need=NUGGETS):
    """Nuggets of native copper (`need` of them): the village's store, its chunks of ore crushed with the hammer, bits
    lying round the village, else panned by water with a wooden pan (15 loads in 100 give one)."""
    # The village's own first (19.10 e367 Вышата: 71 nuggets in the store's basket, and the routine sent him to a find
    # 200 blocks off): the store, then the ore chunks — the store's as many as are short (e401), with those already in
    # the bag crushed (copper_vein's first deed with a hammer).
    d = from_store(ctx, "nugget", need)
    if d:
        yield d
    if ctx.count(r"^hammer-"):
        d = ore_from_store(ctx, need)
        if d:
            yield d
    if ctx.count(r"^hammer-") and ctx.count(r"^ore-[a-z]+-nativecopper"):
        yield from copper_vein(ctx, rt, need)
    yield from copper_finds(ctx, rt)        # (each of these set aside, the next way is tried)
    yield from copper_vein(ctx, rt)
    if not ctx.count(r"^pan-"):
        if not ctx.count(PAN_WOODS):
            d = gather(ctx, "log-placed-" + ctx.wood(), 2)
            if d:
                yield d
            return
        yield Deed("craft-pan", "вырезать деревянный лоток для промывки", ["craft", "what=pan-wooden", "n=1"])
        return
    spots = pan_spots(ctx)
    k = rt.flag("pan-spot", 0)
    if k >= len(spots):
        # Shallows by the reeds and cattails (they grow in water a block deep, often on gravel): the turf, reeds or
        # grass over the gravel by the water dug away, as a player would (the game pans only ground with air above).
        sites = sorted(([f["pos"][0], f["pos"][1], f["pos"][-1]] for kind in ("reeds", "cattails")
                        for f in (ctx.view.get("finds") or {}).get(kind) or []), key=lambda p: math.dist([p[0], p[-1]], ctx.center() or p[::2]))
        beds = rt.flag("pan-beds")
        j = rt.flag("pan-site", 0)
        if not beds and j < len(sites):
            sx, sy, sz = sites[j]

            def seen(r, c2, msg, j=j):
                b = pan_beds_from_scan(msg)
                if b:
                    r.set_flag("pan-beds", b)
                else:
                    r.set_flag("pan-site", j + 1)
            yield Deed("pan-scan-%d" % j, "осмотреть мелководье у камыша (%d, %d)" % (sx, sz),
                       ["scan", "box=%d,%d,%d,%d,%d,%d" % (sx - 8, sy - 4, sz - 8, sx + 8, sy + 2, sz + 8)],
                       night=True, quiet=True, done=seen, fail=lambda r, c2, msg, j=j: r.set_flag("pan-site", j + 1))
            return
        if beds and beds.get("dig") and not beds.get("dug"):
            yield Deed("pan-bed", "снять дёрн над гравием у воды", ["dig", "cells=" + json.dumps(beds["dig"], separators=(",", ":")), "pickup=false"],
                       quiet=True, done=lambda r, c2, msg: r.set_flag("pan-beds", dict(r.flag("pan-beds") or {}, dug=True)),
                       fail=lambda r, c2, msg: (r.set_flag("pan-beds", None), r.set_flag("pan-site", r.flag("pan-site", 0) + 1)))
            return
        if beds:
            bx, bz = beds["at"]

            def bed_panned(r, c2, msg):
                if re.search(r"stopped: no (gravel|sand)", msg or ""):
                    r.set_flag("pan-beds", None)    # panned out: the shallows looked at again (more turf to lift)
            yield Deed("pan-bed-pan", "промыть гравий на медь у камыша", ["pan", "x=%d" % bx, "z=%d" % bz, "r=10", "n=40"],
                       ok=r"panned [1-9]", quiet=True, done=bed_panned,
                       fail=lambda r, c2, msg: (r.set_flag("pan-beds", None), r.set_flag("pan-site", r.flag("pan-site", 0) + 1)))
            return
        # Copper lying on the ground farther out (winter: the shallows are frozen, 11.10 lakeice at the reeds):
        # rings 200, 260 and 320 blocks round the village, eight ways each; what is found is picked up and remembered.
        i = rt.flag("copper-scout", 0)
        c = ctx.center()
        if c and i < 24:
            ring, a = (200, 260, 320)[i // 8], math.radians(45 * (i % 8) + 22.5 * (i // 8))
            x, z = int(c[0] + ring * math.cos(a)), int(c[1] + ring * math.sin(a))

            def went(r, c2, msg, i=i, ring=ring):
                r.set_flag("copper-scout", i + 1)
                spots = {}
                for m in re.finditer(r"#(\d+) nativecopper \(copper\) at (-?\d+) -?\d+ (-?\d+): (\d+)", msg or ""):
                    spots[m.group(1)] = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
                if spots:
                    n = sum(v[2] for v in spots.values())
                    village.diary_add(c2.data, c2.id, "в разведке в %d блоках на %s нашёл медь: кусков %d, мест %d (%s)" % (
                        ring, DIRS[i % 8], n, len(spots), ", ".join("у %d %d" % v[:2] for v in list(spots.values())[:4])))
            yield Deed("copper-scout-%d" % i, "поискать медь в %d блоках на %s" % (ring, DIRS[i % 8]), ["copperscout", "%d,%d" % (x, z)],
                       quiet=True, done=went, fail=went)
            return
        if not rt.flag("pan-asked"):
            rt.set_flag("pan-asked", time.time())
            rt.ask(None, "самородков меди %d из %d на одну форму, а песка и гравия у воды вокруг деревни распорядок не нашёл. "
                         "Искать: scout x,z (вода с песчаным или галечным дном), промывка — pan x= z= r=16 n=40."
                   % (ctx.count(r"^nugget-nativecopper$"), NUGGETS))
        elif time.time() - rt.flag("pan-asked") > 4 * 3600:
            rt.set_flag("pan-spot", 0)          # the spots again: sand settles anew, the beds have more than one layer
            rt.set_flag("pan-asked", None)
        return
    if (rt.flag("pan-wait") or 0) > time.time():
        return
    x, z = spots[k]

    def panned(r, c2, msg, k=k):
        if re.search(r"stopped: no (gravel|sand|water)|no water to stand", msg or ""):
            r.set_flag("pan-spot", k + 1)      # this bed is panned out: the next one

    def pan_failed(r, c2, msg, k=k):
        if re.search(r"no water to stand", msg or "") and r.flag("pan-nowater") != k:
            # Once a spot, the panning rests instead (13.10 a pan still loaded from the last job looked for water where
            # the bot stood, not at the spot: all eight spots were condemned in 36 s).
            r.set_flag("pan-nowater", k)
            r.set_flag("pan-wait", time.time() + 600)
            return
        r.set_flag("pan-nowater", None)
        r.set_flag("pan-spot", k + 1)
    yield Deed("pan-%d" % k, "промыть песок на медь (%d, %d)" % (x, z), ["pan", "x=%d" % x, "z=%d" % z, "r=16", "n=40"],
               ok=r"panned [1-9]", quiet=True, done=panned, fail=pan_failed)


def copper_todo(ctx):
    """The copper tools still to make, in order: [(tool, bot)]."""
    out = []
    for tool, b in copper_requirements(ctx):
        if not ctx.count(copper_tool_rx(tool), b):
            out.append((tool, b))
    return out


def copper_set_made(ctx):
    """The village's copper tools are made: its goal wanted copper and every resident has its own (or the old «медный
    век» mark, set before 12.11)."""
    if ctx.done("copper-age"):
        return True
    return copper_goal(ctx) and bool(copper_requirements(ctx)) and not copper_todo(ctx)


def copper_ready(ctx, rt):
    """The copper tool worked on next: the first in order already under way (made, or its head cast), else the first
    whose mold there is (by the fire or fired in the bag), else the first in order (19.10 Смоляной Бор: the hoe's mold
    wanted 24 clay and none could be dug, while the axe's mold by the fire would cast the woodcutters' axes)."""
    todo = copper_todo(ctx)
    if not todo:
        return None
    molds = rt.flag("molds") or {}
    for tool, b in todo:
        if ctx.count(r"^" + re.escape(MADE.get(tool, tool + "-copper")) + "$") or ctx.count(r"^%shead-copper" % tool):
            return tool, b
    for tool, b in todo:
        if molds.get(tool) or ctx.count(r"^toolmold-.*-fired-%s$" % tool):
            return tool, b
    return todo[0]


def smelt_fuel(nuggets):
    """Charcoal a smelt of so many nuggets takes (Smelting.cs: ceil((180 + 1.5 n) / 40) + 2)."""
    return int(math.ceil((180 + 1.5 * nuggets) / 40.0)) + 2


def copper_molds(ctx, rt):
    """Every copper tool still to make gets its mold formed now, one after another (11.10: a mold a smelt took a kiln,
    8 charcoal and a smelt each; formed together they are fired three at once and filled by one smelt)."""
    formed = rt.flag("copper-formed") or {}
    molds = rt.flag("molds") or {}
    for tool, b in copper_todo(ctx):
        if ctx.count(r"^%shead-copper" % tool):
            continue                            # cast already: hafted by copper_age
        if molds.get(tool) or ctx.count(r"^toolmold-.*-(fired|raw)-%s$" % tool) or time.time() - formed.get(tool, 0) < FORMED_WAIT:
            continue
        if ctx.count(clay_ok(ctx)) < MOLD_CLAY.get(tool, 24):
            d = from_store(ctx, "clay", 32)
            if d:
                yield d
            return
        code, _ = ctx.best(clay_ok(ctx))
        yield Deed("form-" + tool, "слепить литейную форму: %s" % TOOL_RU.get(tool, tool),
                   ["form", "what=" + tool, "n=1", "clay=" + code.split("-")[1]], ok=r"toolmold",
                   done=lambda r, c, msg, tool=tool: r.set_flag("copper-formed", dict(r.flag("copper-formed") or {}, **{tool: time.time()})))
        return


def copper_waiting_target(ctx, rt):
    """Useful raw copper reserve while fuel/molds are pending, not endless mining."""
    need = NUGGETS * len(copper_todo(ctx))
    if not ctx.done("anvil") and not ctx.count(r"^anvil-"):
        need += ANVIL_NUGGETS
    orders = {}
    for order in ware_orders(ctx, rt):
        key = order["ware"]
        if key in smithwork.PRODUCTS:
            orders[key] = orders.get(key, 0) + order["n"]
    smith_batches = 0
    for key, quantity in orders.items():
        finished, intermediate, _recipe, batch = smithwork.PRODUCTS[key]
        left = max(0, quantity - ctx.count(smithwork.exact(finished))
                   - (ctx.count(smithwork.exact(intermediate)) if intermediate else 0))
        smith_batches += math.ceil(left / batch) * smithwork.INGOTS.get(key, 1)
    need += NUGGETS * max(0, smith_batches - ctx.count(r"^ingot-copper$"))
    return max(NUGGETS, need)


def copper_age(ctx, rt):
    """The crafter's way to the village's copper tools, one tool at a time (COPPER_TOOLS): what is made goes to whom it
    is for; a cast head is hafted; else the crucible, the mold, the nuggets and the charcoal are got ready, the mold is
    set down by the village's fire and the copper smelted and cast. While the kiln or the charcoal pit works, nothing:
    the rest of the crafter's work goes on."""
    nxt = copper_ready(ctx, rt)
    if not nxt:
        return          # (12.11: no «медный век» deed — the goal is the village's own; copper_set_made says the set is made)
    tool, target = nxt
    if not ctx.body(target):
        return                                  # unknown inventory is not proof that the village has finished
    made, head = MADE.get(tool, tool + "-copper"), "%shead-copper" % tool
    ru = TOOL_RU.get(tool, tool)
    keep = 1 if (tool, ctx.id) in copper_requirements(ctx) else 0
    if target != ctx.id and ctx.count(r"^" + re.escape(made) + "$") > keep:
        if handoffs.can_receive(ctx.state(target)):
            # Asked for on the board: the give settles the want (gives() hands it over the same way when they are near).
            wid = next((w for t, b, w in cast_wants(ctx) if t == tool and b == target), None)
            args = ["give", "what==" + made, "n=1", "player=" + ctx.name(target)]

            def given(r, c, msg, t=target, ru=ru, wid=wid, args=args):
                village.diary_add(c.data, c.id, "отдал %s медный инструмент: %s" % (c.name(t), ru))
                if wid is not None:
                    deliveries.apply_want(r, c, wid, args, msg)
            yield Deed("give-" + made, "отдать медный инструмент (%s): %s" % (ru, ctx.name(target)),
                       args, night=True, hold=target, done=given)
        return
    if ctx.count(r"^" + re.escape(head)):
        if not ctx.count(r"^stick$"):
            d = gather(ctx, "stick", 4)
            if d:
                yield d
            return

        def hafted(r, c, msg, ru=ru, target=target):
            village.diary_add(c.data, c.id, "сделал медный инструмент: %s%s" % (ru, "" if target == c.id else " для " + c.name(target)))
            # A moment of the village's story, not routine news: the agent tells it in its own words.
            r.set_flag("copper-made", r.flag("copper-made", 0) + 1)
            r.ask(None, "ты насадил медную головку на рукоять — готов медный инструмент: %s%s (%s по счёту в деревне)%s."
                  % (ru, "" if target == c.id else " для " + c.name(target), r.flag("copper-made"),
                     "" if target == c.id else "; отдаст его распорядок сам"))
        yield Deed("haft-" + tool, "насадить медную голову на рукоять: %s" % ru, ["craft", "what=" + made, "n=1"], done=hafted)
        return
    # A cast left in its mold by the fire (11.10 an order of Добрыня's agent cut the smelt short while the first pickaxe
    # head cooled): taken out (the mod's `casts`); an empty mold says so at once, looked at again in half an hour.
    molds = rt.flag("molds") or {}
    # A smelt begun and not seen to end (a restart of the server while the casts hardened: 11.10 the hammer's): the casts
    # are looked for a minute and a half after it, else every half hour.
    poured = rt.flag("smelt-at") and time.time() - rt.flag("smelt-at") > 90
    if molds.get(tool) and (time.time() - rt.flag("casts-at-" + tool, 0) > 1800 or poured):
        def looked(r, c, msg, tool=tool):
            r.set_flag("casts-at-" + tool, time.time())
            r.set_flag("smelt-at", None)
        yield Deed("casts-" + tool, "вынуть отливку из формы: %s" % ru, ["casts", "molds=[[%d,%d,%d]]" % tuple(molds[tool]), "wait=120"],
                   quiet=True, ok=r"took [1-9]", done=looked, fail=looked)
    d = copper_room(ctx)
    if d:
        yield d
        return
    d = store_exact(ctx, head, 1)               # a head of it put away while nobody waited for one: hafted, not cast anew
    if d:
        yield d
        return
    formed = rt.flag("copper-formed") or {}
    code, _ = ctx.best(clay_ok(ctx))
    color = ["clay=" + code.split("-")[1]] if code else []

    def form(key, what, label, clay_n, ok):
        """The deeds to it, each tried in turn (one set aside, the next)."""
        if ctx.count(clay_ok(ctx)) < clay_n:
            # None in the stores: dug where it lies, or asked for (19.10 e332 Вышата: 10 clay, the stores without any —
            # the copper stood silent, not one deed, till his agent dug 51). Each way in turn: 20.10 11:33 «digclay» was set
            # aside for two hours (no clay within 48 m) and the ask behind it never went out — «по распорядку дел нет».
            short = clay_n - ctx.count(clay_ok(ctx))
            return [d for d in (from_store(ctx, "clay", clay_n + 8), gather_land(ctx, "clay", short),
                                want_once(ctx, "clay-red", short + 8, "на медь: " + label)) if d]

        def marked(r, c, msg, key=key):
            r.set_flag("copper-formed", dict(r.flag("copper-formed") or {}, **{key: time.time()}))
        return [Deed("form-" + key, label, ["form", "what=" + what, "n=1"] + color, ok=ok, done=marked)]
    # The crucible (fired, or with copper set in it from a smelt cut short).
    crucible = ctx.count(r"^crucible-.*-(fired|smelted)$")
    if not crucible and not ctx.count(r"^crucible-.*-raw$"):
        # One put down by the fire (11.10 Добрыня's agent dropped it there): picked up, not formed anew.
        lying = next((i for i in ctx.state().get("items") or [] if re.match(r"^crucible-.*-(fired|smelted)$", i.get("code") or "")), None)
        fire, pos = rt.flag("forge-fire"), ctx.pos()
        if lying:
            yield Deed("crucible-pickup", "поднять тигель с земли", ["pickup", "what==" + lying["code"], "r=10"], quiet=True)
            return
        # One left on the village's fire by a smelt cut short (19.10 a restart of the server while the hammer's copper
        # melted: the crucible stayed in the firepit with the copper set in it, and the routine went to dig clay for a new
        # one): looked for there, and the smelt run again — the mod melts the set copper anew and pours it. Whenever the
        # bag has none, not only after a smelt was seen begun: 19.10 20:06 a smelt left the crucible on the fire loaded with
        # 20 nuggets when the charcoal ran out, the look for the casts cleared «smelt-at», and the routine dug clay again.
        if fire and not rt.flag("crucible-in-fire") and time.time() - rt.flag("crucible-fire-looked", 0) > 600:
            def fire_seen(r, c2, msg):
                r.set_flag("crucible-fire-looked", time.time())
                hit = re.search(r"\b(crucible-[a-z]+-(?:smelted|fired))\b", msg or "")
                r.set_flag("crucible-in-fire", hit.group(1) if hit else None)
            yield Deed("crucible-fire-look", "поглядеть, не остался ли тигель в костре",
                       ["inspect", "x=%d" % fire[0], "y=%d" % fire[1], "z=%d" % fire[2]], night=True, quiet=True,
                       done=fire_seen, fail=lambda r, c2, msg: r.set_flag("crucible-fire-looked", time.time()))
            return
        if fire and rt.flag("crucible-in-fire"):
            crucible = 1
        elif fire and pos and math.dist([pos[0], pos[-1]], [fire[0], fire[-1]]) > 6 and time.time() - rt.flag("crucible-looked", 0) > 1800:
            yield Deed("crucible-look", "поискать тигель у костра", ["goto", "x=%d" % fire[0], "z=%d" % fire[-1], "near=2"], quiet=True,
                       done=lambda r, c, msg: r.set_flag("crucible-looked", time.time()),
                       fail=lambda r, c, msg: r.set_flag("crucible-looked", time.time()))
            return
    if not crucible:
        import homes
        # Put away in the village's store (19.10 22:05 Вышата's agent stored it with the clay and the ore): taken back,
        # not formed anew of the clay the tools' molds want.
        d = from_store(ctx, "crucible", 1)
        if d:
            yield d
            return
        d = homes.fetch(ctx, r"^crucible-[a-z]+-fired$", 1, "тигель к плавке")    # set down at home (homes.kit_down)
        if d:
            yield d
            return
    if not crucible and not ctx.count(r"^crucible-.*-raw$") and time.time() - formed.get("crucible", 0) > FORMED_WAIT:
        yield from form("crucible", "crucible", "слепить тигель для меди", 8, r"crucible")
        return
    # The mold of this tool: in the bag fired, or set down by the fire already (it is used again).
    molds = rt.flag("molds") or {}
    mold, _ = ctx.best(r"^toolmold-.*-fired-%s$" % tool)
    if not molds.get(tool) and not mold and not ctx.count(r"^toolmold-.*-raw-%s$" % tool) \
            and time.time() - formed.get(tool, 0) > FORMED_WAIT:
        yield from form(tool, tool, "слепить литейную форму: %s" % ru, MOLD_CLAY.get(tool, 24), r"toolmold")
        return
    # Charcoal: from the store when the copper is ready for it; none in the store — asked for (the carpenter burns it).
    nug = ctx.count(r"^nugget-nativecopper$")
    coal = ctx.count(r"^charcoal$")
    if coal < SMELT_FUEL:
        d = from_store(ctx, "charcoal", SMELT_FUEL - coal)
        if d and nug >= NUGGETS and crucible and (mold or molds.get(tool)):
            yield d
            return
        if not d:
            w = want_once(ctx, "charcoal", SMELT_FUEL - coal, "на плавку меди (%s)" % ru)
            if w:
                yield w
    if nug < NUGGETS:
        yield from copper_nuggets(ctx, rt)
        return
    if not crucible or not (mold or molds.get(tool)) or coal < SMELT_FUEL:
        # Prepare copper only for actual tools, the anvil and open smithing bills.
        # With 244 nuggets already ready, waiting for charcoal used to open a
        # fresh shaft every time instead of leaving time for the village's work.
        target = copper_waiting_target(ctx, rt)
        if nug < target:
            # The store's chunks first, a smelt's worth or two at a time (20.10 13:09: waiting for the mold and the
            # charcoal, Вышата was sent to dig the vein of find 11 near the first village, 7 km off — «не ответил за 240 с»
            # — with 400 chunks of native copper in Смоляной Бор's chests).
            # (taken only with places to spare: copper_room puts chunks back once the nuggets are enough and the bag is
            # near full)
            if ctx.count(r"^hammer-") and ctx.used() <= 13:
                d = ore_from_store(ctx, min(target, nug + 2 * NUGGETS))
                if d:
                    yield d
            yield from copper_vein(ctx, rt, min(target, nug + 2 * NUGGETS) if ctx.count(COPPER_ORE.pattern) else None)
        return
    fire = rt.flag("forge-fire")
    if not fire:
        c = ctx.done("campfire") or ctx.center()

        def seen(r, c2, msg):
            m = re.search(r"(-?\d+) (-?\d+) (-?\d+) (?:game:)?firepit(?!-construct)", msg or "")
            if not m:
                raise RuntimeError("у центра деревни нет костра")
            r.set_flag("forge-fire", [int(v) for v in m.groups()])
        yield Deed("forge-fire", "найти костёр деревни для плавки", ["find", "what=firepit", "x=%d" % c[0], "z=%d" % c[-1], "r=6"],
                   night=True, quiet=True, done=seen)
        return
    # Every fired mold of a tool still to make is set by the fire (this tool's first), so one smelt fills them all.
    for t2, _b in [(tool, target)] + [x for x in copper_todo(ctx) if x[0] != tool]:
        m2, _ = ctx.best(r"^toolmold-.*-fired-%s$" % t2)
        if molds.get(t2) or not m2:
            continue
        offs = [(2, 0), (0, 2), (-2, 0), (0, -2), (2, 2), (-2, 2), (2, -2), (-2, -2), (3, 0), (0, 3), (-3, 0), (0, -3)]
        taken = [list(v) for v in molds.values()]
        k = rt.flag("mold-cell", 0) % len(offs)
        for _ in range(len(offs)):
            if [fire[0] + offs[k][0], fire[1], fire[2] + offs[k][1]] not in taken:
                break
            k = (k + 1) % len(offs)
        cell = [fire[0] + offs[k][0], fire[1], fire[2] + offs[k][1]]
        yield Deed("mold-put-" + t2, "поставить форму у костра: %s" % TOOL_RU.get(t2, t2), ["build", "what=" + m2, "cells=[[%d,%d,%d]]" % tuple(cell)],
                   ok=r"placed 1 of 1",
                   done=lambda r, c2, msg, cell=cell, t2=t2: (r.set_flag("molds", dict(r.flag("molds") or {}, **{t2: cell})),
                                                             r.set_flag("casts-at-" + t2, time.time())),    # (empty: no cast to look for yet)
                   fail=lambda r, c2, msg, k=k: r.set_flag("mold-cell", k + 1))
        return
    # The molds one smelt fills: this tool's and the next ones' set by the fire, as far as the nuggets and the charcoal go.
    fill = list(dict.fromkeys([tool] + [t2 for t2, _b in copper_todo(ctx)
                                      if t2 != tool and molds.get(t2) and not ctx.count(r"^%shead-copper" % t2)]))
    n = max(1, min(len(fill), nug // NUGGETS))
    while n > 1 and smelt_fuel(NUGGETS * n) > coal:
        n -= 1
    fill = fill[:n]
    cell = molds[tool]
    # Tongs in the left hand for the hot crucible (the player, 11.10: «ты чего руками раскалённый тигель взял?»):
    # six sticks and a rope (vines from the trees, or cattail tops; the players brought some).
    left = str((ctx.body().get("hands") or {}).get("left") or "")
    if not left.startswith("tongs"):
        if ctx.count(r"^tongs"):
            yield Deed("tongs-hold", "взять клещи в левую руку", ["equip", "what=tongs", "hand=left"])
            return
        d = from_store(ctx, "tongs", 1)         # put away by the tidying (11.10 they lay in the reed basket by the store)
        if d:
            yield d
            return
        if ctx.count(r"^rope$") and ctx.count(r"^stick$") >= 6:
            yield Deed("tongs-make", "сделать клещи (прихват) для тигля", ["craft", "what=tongs", "n=1"])
            return
        if ctx.count(r"^stick$") < 6:
            d = gather(ctx, "stick", 8)
            if d:
                yield d
            return
        if ctx.count(r"^cattailtops$") >= 6:
            yield Deed("rope-make", "свить верёвку из верхушек рогоза", ["craft", "what=rope", "n=1"])
            return
        w = want_once(ctx, "rope", 1, "на клещи для тигля")
        if w:
            yield w
        return

    rus = ", ".join(TOOL_RU.get(t2, t2) for t2 in fill)

    def cast(r, c2, msg, rus=rus):
        r.set_flag("smelt-at", None)
        r.set_flag("crucible-in-fire", None)
        r.set_flag("smelts", r.flag("smelts", 0) + 1)
        village.diary_add(c2.data, c2.id, "выплавил медь и отлил в формы: %s" % rus)
        if r.flag("smelts") == 1:
            r.ask(None, "ты выплавил первую медь деревни и отлил головки (%s); распорядок насадит их на рукояти сам." % rus)

    def not_cast(r, c2, msg, fill=fill):
        r.set_flag("crucible-in-fire", None)    # looked for on the fire again before the next try
        if re.search(r"not an empty mold|no empty mold", msg or ""):
            r.set_flag("molds", {k: v for k, v in (r.flag("molds") or {}).items() if k not in fill})
    rt.set_flag("smelt-at", time.time())        # (cleared when its casts are taken; a restart leaves it for the look above)
    yield Deed("smelt-" + tool, "выплавить медь и отлить: %s" % rus,
               ["smelt", "metal=copper", "molds=" + json.dumps([molds[t2] for t2 in fill], separators=(",", ":")),
                "firepit=%d,%d,%d" % tuple(fire), "take=true"],
               ok=r"took [1-9]", done=cast, fail=not_cast)


# ---- the smithy: the village's next step after the copper tools (the player, 11.10: «бесконечное развитие, новые
# специализированные постройки, новые механики»). With a copper hammer the crafter orders a smithy of the carpenter (the
# board's project, kind smithy, forge and anvil inside), makes a forge of cobblestone (8 stones and a clay make 2, the
# forge takes 7) and sets it in the smithy once it stands. When every resident has a copper tool he forms the anvil's
# mold (750 voxels), fires it, sets it by the village's fire, gathers 180 nuggets (900 units) and 14 charcoal, casts the
# anvil and sets it by the forge. Then the smith's work (smith: nails and strips, plates, a chisel).

FORGE_COBBLE = 7
ANVIL_NUGGETS = 180
ANVIL_FUEL = 14         # charcoal for 180 nuggets (Smelting.cs: ceil((180 + 1.5 * 180) / 40) + 2)
COBBLE_ROCK = r"^stone-(andesite|chalk|chert|conglomerate|limestone|claystone|granite|sandstone|shale|basalt|peridotite|phyllite|slate)$"


def smithy_project(ctx):
    """The board's smithy (a project of kind smithy, any state but dropped), or None."""
    for p in ctx.view.get("projects") or []:
        if p.get("kind") == "smithy" and p.get("state") != "dropped":
            return p
    return None


def smithy_cells(ctx, p):
    """Floor cells inside the built smithy (by its plan): along the walls, far from the door first; [] until it stands."""
    if not p or p.get("state") != "done" or not p.get("plan"):
        return []
    builder = p.get("builder") or ctx.who("C") or ctx.id
    plan = ctl.read_json(os.path.join(plans_of(ctx, builder), p["plan"] + ".json"))
    if not plan or not plan.get("origin") or not plan.get("size"):
        return []
    x0, y0, z0 = plan["origin"]
    w, d = plan["size"]
    door = plan_door(plan).get("at")
    cells = []
    for x in range(x0 + 1, x0 + w - 1):
        for z in range(z0 + 1, z0 + d - 1):
            if not (x in (x0 + 1, x0 + w - 2) or z in (z0 + 1, z0 + d - 2)):
                continue                            # the middle stays free to work in
            if door and abs(x - door[0]) + abs(z - door[-1]) <= 2:
                continue                            # the way in
            cells.append([x, y0, z])
    if door:
        cells.sort(key=lambda c: -(abs(c[0] - door[0]) + abs(c[2] - door[-1])))
    # The carpenter's smithy is a shed open on its front (towards the centre): the forge and the anvil by the back wall.
    front = str(plan.get("front") or "")[:1].lower()
    back = {"n": lambda c: -c[2], "s": lambda c: c[2], "w": lambda c: -c[0], "e": lambda c: c[0]}.get(front)
    if back:
        cells.sort(key=back)                        # farthest from the open front first
    return cells


def smithy(ctx, rt):
    """The smithy ordered (a copper hammer in hand: the crafter wants a place to forge), the forge made and set in it."""
    import villageplaces
    yield from villageplaces.civic_projects(ctx, rt)
    p = smithy_project(ctx)
    hammer = ctx.count(r"^hammer-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$")
    if not p and (hammer or (copper_goal(ctx) and copper_set_made(ctx))) and not ctx.done("forge"):
        def post(c):
            pid = village.project_add(c.data, c.vid, c.id, "smithy", "Кузня", "горн и наковальня деревни: ковать медь, потом бронзу",
                                      2, ring="мастерские", fill=["forge", "anvil"], who=c.name(c.id))
            village.diary_add(c.data, c.id, "задумал кузню и заказал её плотнику (заказ %s): горн сложу сам, наковальню отолью" % pid)
            if c.rt is not None:
                c.rt.ask(None, "ты заказал плотнику кузню (заказ %s на доске). Горн распорядок сложит сам из булыжника, наковальню "
                               "отольёт из меди, когда у всех будут медные инструменты. Скажи строителю лично, какой видишь кузню и "
                               "зачем она деревне — коротко, по-своему." % pid)
        yield Deed("smithy-order", "задумать кузню (заказ плотнику)", fn=post, night=True)
        return
    if p and ctx.done("forge"):
        # The smithy stands with its forge: next, a roof over the place for firing (pit kilns go out in the rain on open
        # ground; under clay shingles they burn whatever the weather) — the carpenter's kind kilnshed.
        yard = rt.flag("kiln-yard") or []
        if yard and not any(q.get("kind") == "kilnshed" and q.get("state") != "dropped" for q in ctx.view.get("projects") or []) \
                and not ctx.done("kilnshed"):
            def shed(c, at=yard[0]):
                pid = village.project_add(c.data, c.vid, c.id, "kilnshed", "Навес над обжигом",
                                          "чтобы дождь не гасил ямные печи", 3, near=[at[0], at[-1]], roof="clay:red",
                                          who=c.name(c.id))
                village.diary_add(c.data, c.id, "задумал навес над площадкой обжига (заказ %s плотнику)" % pid)
            yield Deed("kilnshed-order", "задумать навес над обжигом (заказ плотнику)", fn=shed, night=True)
        return
    if not p:
        return
    if ctx.count(r"^forge$"):
        cells = smithy_cells(ctx, p)
        if not cells:
            return                                  # waits for the building
        k = rt.flag("forge-cell", 0) % len(cells)
        cell = cells[k]

        def put(r, c, msg, cell=cell):
            village.set_done(c.data, c.vid, "forge", cell, c.name(c.id), "горн в кузне")
            village.diary_add(c.data, c.id, "сложил горн в кузне")
        yield Deed("forge-put", "поставить горн в кузне", ["build", "what=forge", "cells=[[%d,%d,%d]]" % tuple(cell)],
                   ok=r"placed 1 of 1", done=put, fail=lambda r, c, msg: r.set_flag("forge-cell", r.flag("forge-cell", 0) + 1))
        return
    if stored(ctx, r"^forge$"):
        # Made already and put away while the smithy is not built (copper_room: a place in the bag, e383): fetched when
        # the smithy stands, never made anew meanwhile (e406: stones taken for a second forge's cobble and put back).
        if smithy_cells(ctx, p):
            d = store_exact(ctx, "forge", 1)
            if d:
                yield d
        return
    cob = ctx.count(r"^cobblestone-")
    if cob >= FORGE_COBBLE:
        yield Deed("forge-craft", "сложить горн из булыжника", ["craft", "what=forge", "n=1"], night=True)
        return
    # Cobblestone: 8 stones of one rock and a clay make 2.
    rock, stones = ctx.best(COBBLE_ROCK)
    if stones < 8:
        d = from_store(ctx, "stone", 32)
        if d:
            yield d
        return
    if not ctx.count(clay_ok(ctx)):
        d = from_store(ctx, "clay", 8)
        if d:
            yield d
        return
    n = min(FORGE_COBBLE + 1 - cob, 2 * (stones // 8), 2 * ctx.count(clay_ok(ctx)))
    yield Deed("cobble", "булыжник на горн (%d из %d)" % (cob, FORGE_COBBLE), ["craft", "what=cobblestone-" + rock.split("-")[1], "n=%d" % max(2, n)],
               night=True, ok=r"crafted [1-9]")


def anvil_work(ctx, rt):
    """Every resident has a copper tool: the anvil (900 units of copper) cast in its mold by the village's fire, then set
    by the forge in the smithy."""
    if not (copper_goal(ctx) and copper_set_made(ctx)) or ctx.done("anvil"):
        return
    p = smithy_project(ctx)
    code, _ = ctx.best(r"^anvil-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$")
    if code:
        cells = smithy_cells(ctx, p)
        forge = ctx.done("forge")
        if not cells or not isinstance(forge, list):
            return                                  # the smithy and its forge first
        cells = sorted((c for c in cells if c != forge), key=lambda c: abs(abs(c[0] - forge[0]) + abs(c[2] - forge[-1]) - 2))
        k = rt.flag("anvil-cell", 0) % max(1, len(cells))
        cell = cells[k]

        def put(r, c, msg, cell=cell, code=code):
            village.set_done(c.data, c.vid, "anvil", cell, c.name(c.id), "наковальня в кузне (%s)" % code)
            village.diary_add(c.data, c.id, "поставил наковальню в кузне — теперь можно ковать")
            r.ask(None, "наковальня стоит в кузне рядом с горном — в деревне теперь можно ковать (гвозди и скобы, пластины, "
                        "долото). Скажи об этом соседям по-своему.")
        yield Deed("anvil-put", "поставить наковальню у горна", ["build", "what=" + code, "cells=[[%d,%d,%d]]" % tuple(cell)],
                   ok=r"placed 1 of 1", done=put, fail=lambda r, c, msg: r.set_flag("anvil-cell", r.flag("anvil-cell", 0) + 1))
        return
    yield from metal_cast(ctx, rt, "anvil", "наковальня", ANVIL_NUGGETS, ANVIL_FUEL, 30)


def metal_cast(ctx, rt, key, ru, nuggets, fuel, clay_n):
    """A thing cast whole of copper in a clay mold by the village's fire (the anvil): the mold formed and fired, set by
    the fire, the nuggets and the charcoal got, tongs in the left hand, smelted, poured and taken out."""
    if rt.flag("smelt-active"):
        return
    molds = rt.flag("molds") or {}
    if molds.get(key) and time.time() - rt.flag("casts-at-" + key, 0) > 1800:
        yield Deed("casts-" + key, "вынуть отливку из формы: %s" % ru, ["casts", "molds=[[%d,%d,%d]]" % tuple(molds[key]), "wait=120"],
                   quiet=True, ok=r"took [1-9]", done=lambda r, c, msg, key=key: (r.set_flag("casts-at-" + key, time.time()),
                                                                                   r.set_flag("molds", {k: v for k, v in (r.flag("molds") or {}).items() if k != key})),
                   fail=lambda r, c, msg, key=key: r.set_flag("casts-at-" + key, time.time()))
    if not ctx.count(r"^crucible-.*-(fired|smelted)$"):
        return                                      # the copper age's crucible (copper_age forms one when it is lost)
    formed = rt.flag("copper-formed") or {}
    mold, _ = ctx.best(r"^toolmold-.*-fired-%s$" % key)
    if not molds.get(key) and not mold and not ctx.count(r"^toolmold-.*-raw-%s$" % key) and time.time() - formed.get(key, 0) > FORMED_WAIT:
        if ctx.count(clay_ok(ctx)) < clay_n:
            d = from_store(ctx, "clay", clay_n + 6)
            if d:
                yield d
            return
        code, _ = ctx.best(clay_ok(ctx))
        yield Deed("form-" + key, "слепить литейную форму: %s" % ru, ["form", "what=" + key, "n=1", "clay=" + code.split("-")[1]],
                   ok=r"toolmold", done=lambda r, c, msg, key=key: r.set_flag("copper-formed", dict(r.flag("copper-formed") or {}, **{key: time.time()})))
        return
    coal = ctx.count(r"^charcoal$")
    if coal < fuel:
        d = from_store(ctx, "charcoal", fuel - coal)
        if d:
            yield d
            return
        w = want_once(ctx, "charcoal", fuel - coal, "на плавку меди (%s)" % ru)
        if w:
            yield w
    nug = ctx.count(r"^nugget-nativecopper$")
    if nug < nuggets:
        d = from_store(ctx, "nugget", nuggets - nug)
        if d:
            yield d
            return
        yield from copper_nuggets(ctx, rt, nuggets)
        return
    if coal < fuel or not (mold or molds.get(key)):
        return
    fire = rt.flag("forge-fire")
    if not fire:
        return                                      # (copper_age found it for the tools)
    if not molds.get(key):
        offs = [(3, 0), (0, 3), (-3, 0), (0, -3), (3, 2), (-3, 2), (3, -2), (-3, -2)]
        k = rt.flag("mold-cell-" + key, 0) % len(offs)
        cell = [fire[0] + offs[k][0], fire[1], fire[2] + offs[k][1]]
        yield Deed("mold-put-" + key, "поставить форму у костра: %s" % ru, ["build", "what=" + mold, "cells=[[%d,%d,%d]]" % tuple(cell)],
                   ok=r"placed 1 of 1",
                   done=lambda r, c2, msg, cell=cell, key=key: r.set_flag("molds", dict(r.flag("molds") or {}, **{key: cell})),
                   fail=lambda r, c2, msg, key=key: r.set_flag("mold-cell-" + key, r.flag("mold-cell-" + key, 0) + 1))
        return
    left = str((ctx.body().get("hands") or {}).get("left") or "")
    if not left.startswith("tongs"):
        if ctx.count(r"^tongs"):
            yield Deed("tongs-hold", "взять клещи в левую руку", ["equip", "what=tongs", "hand=left"])
        else:
            d = from_store(ctx, "tongs", 1)
            if d:
                yield d
        return
    cell = molds[key]

    import smeltwork
    yield smeltwork.claim(ctx, rt, key, ru, fire, cell)



# The charcoal pit (the carpenter's): two firewood piles sunk a block into the ground side by side, the lid (a firepit
# the game turns into the pit) on one, soil round the lid and over the other, closed on top once lit; dug out when it
# has burnt (charcoal piles: 8 strokes a cell). The place is kept: the next pit goes into the same hole.
CHARPIT_FIREWOOD = 32   # a full pile; a pile gives a quarter of its firewood in charcoal, three quarters on average


def _scan_code(msg):
    """A scan's answer as a function (x, y, z) -> its code ("air", "me", a code; None outside), with the box's x, z
    ranges and its layers; None when it is no scan."""
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    legend = {}
    for part in re.split(r"[,;]\s*", (msg or "").split("legend:", 1)[-1].strip()):
        bits = part.strip().split(" ", 1)
        if len(bits) == 2 and len(bits[0]) == 1:
            legend[bits[0]] = bits[1].strip()
    if not m or not legend:
        return None
    x0, x1, z0, z1 = (int(v) for v in m.groups())
    layers, cur = {}, None
    for line in (msg or "").splitlines():
        t = line.strip()
        ly = re.match(r"^y=(-?\d+)$", t)
        if ly:
            cur = int(ly.group(1))
            layers[cur] = []
        elif cur is not None and t and not t.startswith("legend") and line.startswith("  "):
            layers[cur].append(t)

    def code(x, y, z):
        rows = layers.get(y)
        if not rows or not (0 <= z - z0 < len(rows)) or not (0 <= x - x0 < len(rows[z - z0])):
            return None
        ch = rows[z - z0][x - x0]
        return "air" if ch == "." else "me" if ch in "@P" else legend.get(ch, "?")
    return code, (x0, x1, z0, z1, sorted(layers))


def charpit_from_scan(msg, avoid=()):
    """A place for the charcoal pit from a scan: two cells of soil side by side (the piles' hole) with firm ground under
    and round them, open above, the lid's ring and top open or firm, nothing that burns (wood, leaves, hay, kilns,
    fires) within two blocks, not on the board's plots (avoid: [x1, z1, x2, z2], kept 2 blocks off); nearest the middle
    of the scan."""
    g = _scan_code(msg)
    if not g:
        return None
    code, (x0, x1, z0, z1, ys) = g
    dig = re.compile(r"^(soil-|forestfloor)")
    firm = re.compile(r"^(soil-|forestfloor|rock-|gravel-|rawclay|claybricks|cobble|mudbrick|packeddirt)")
    burns = re.compile(r"^(log|leaves|plank|hay|pitkiln|firepit|charcoalpit|groundstorage|fence|door|bed-|chest|crate|"
                       r"storagevessel|basket|stationarybasket|thatch|slantedroofing|sapling|fruitingbush)")

    def is_open(c):
        # Snow on the ground is open too (22.11 «Проба», winter: every scan round the village answered «no place» — a
        # snowlayer over each cell of soil — and the pit's place was never found till the thaw); the dig takes it off.
        return c in ("air", "me") or str(c).startswith(("tallgrass", "frostedtallgrass", "flower", "fern", "snowlayer"))

    def is_firm(c):
        return c is not None and firm.match(c) is not None
    mx, mz = (x0 + x1) / 2, (z0 + z1) / 2
    best, bd = None, 1e9
    for y in ys:
        for x in range(x0 + 1, x1):
            for z in range(z0 + 1, z1):
                for dx, dz in ((1, 0), (0, 1)):
                    cells = [(x, y, z), (x + dx, y, z + dz)]
                    if not all(dig.match(code(*p) or "") and is_firm(code(p[0], y - 1, p[2])) for p in cells):
                        continue
                    ring = [(p[0] + ex, y, p[2] + ez) for p in cells for ex, ez in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                    if not all(q in cells or is_firm(code(*q)) for q in ring):
                        continue
                    up = [(p[0], y + 1, p[2]) for p in cells]
                    if not all(is_open(code(*q)) for q in up):
                        continue
                    lid, top = up[0], (x, y + 2, z)
                    lidring = [(x + ex, y + 1, z + ez) for ex, ez in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                    if not all(is_open(code(*q)) or is_firm(code(*q)) for q in lidring) or not is_open(code(*top)):
                        continue
                    if any(x1 - 2 <= xx <= x2 + 2 and z1 - 2 <= zz <= z2 + 2 for x1, z1, x2, z2 in avoid
                           for xx, zz in ((x, z), (x + dx, z + dz))):
                        continue
                    if any(burns.match(code(xx, yy, zz) or "") for xx in range(x - 2, x + dx + 3)
                           for zz in range(z - 2, z + dz + 3) for yy in range(y, y + 3)):
                        continue
                    d = (x - mx) ** 2 + (z - mz) ** 2
                    if d < bd:
                        best, bd = {"a": list(cells[0]), "b": list(cells[1]), "lid": list(lid), "top": list(top),
                                    "ring": [list(q) for q in lidring if is_open(code(*q))]}, d
    return best


def charpit_spots(ctx):
    """Where to look for the pit's place: rings round the centre, 16 and 24 blocks out, nearest the place for firing
    first (the village's fires together)."""
    c = ctx.center()
    if not c:
        return []
    near = c
    for p in ctx.view.get("plots") or []:
        if KILN_ZONE.search((p.get("purpose") or "").lower()) and p.get("area"):
            x1, z1, x2, z2 = p["area"]
            near = [(x1 + x2) / 2, (z1 + z2) / 2]
    spots = [[int(c[0] + r * math.cos(math.radians(a))), int(c[1] + r * math.sin(math.radians(a)))]
             for r in (16, 24) for a in range(0, 360, 45)]
    return sorted(spots, key=lambda p: math.dist(p, near))


def charcoal_pit(ctx, rt):
    """Charcoal the others asked for (the crafter, for smelting): a pit begun only then, carried on to the end once
    begun. Firewood from the store or split from logs; soil from the hole, the store, a neighbour."""
    import charcoal_duty
    if not charcoal_duty.allowed(ctx):
        return
    pit = rt.flag("charpit") or {}
    state = pit.get("state")
    wanted = sum(int(w["n"]) for w in ctx.view["wants"] if w["item"] == "charcoal" and w["for"] != ctx.id)
    if (state in (None, "site") or state == "dug" and not pit.get("laid")) and wanted <= ctx.count(r"^charcoal$"):
        return

    def put(**kv):
        p = dict(rt.flag("charpit") or {})
        p.update(kv)
        rt.set_flag("charpit", p)

    if not pit.get("a"):
        spots = charpit_spots(ctx)
        k = pit.get("k", 0)
        if k >= len(spots):
            if not pit.get("asked"):
                put(asked=time.time())
                rt.ask(None, "для плавки меди нужен уголь, а места под угольную яму у деревни я не нашёл (ровная почва, "
                             "без деревьев и построек рядом). Выбери место сам и скажи админу или соседям.")
            elif time.time() - pit["asked"] > 4 * 3600:
                rt.set_flag("charpit", {})
            return
        sx, sz = spots[k]
        y = int((ctx.pos() or [0, 117])[1])

        def found(r, c, msg, k=k):
            spot = charpit_from_scan(msg, [p["area"] for p in c.view.get("plots") or [] if p.get("area")])
            p = dict(r.flag("charpit") or {})
            if spot:
                p.update(spot, state="site")
            else:
                p["k"] = k + 1
            r.set_flag("charpit", p)
        yield Deed("charpit-scan-%d" % k, "найти место под угольную яму",
                   ["scan", "box=%d,%d,%d,%d,%d,%d" % (sx - 4, y - 6, sz - 4, sx + 4, y + 4, sz + 4)],
                   night=True, quiet=True, done=found, fail=lambda r, c, msg, k=k: put(k=k + 1))
        return
    a, b, lid, top, ring = pit["a"], pit["b"], pit["lid"], pit["top"], pit.get("ring") or []
    where = "%d %d" % (a[0], a[2])
    if state == "site":
        def dug(r, c, msg):
            if re.search(r"not dug yet", msg or ""):
                raise RuntimeError("яма под угольную яму не выкопана: " + (msg or "")[:120])
            put(state="dug", laid=[])
        yield Deed("charpit-dig", "выкопать яму под угольную яму (%s)" % where, ["dig", "cells=[[%d,%d,%d],[%d,%d,%d]]" % tuple(a + b)],
                   ok=r"dug [1-9]", done=dug, fail=lambda r, c, msg: put(a=None, state=None, k=pit.get("k", 0) + 1))
        return
    if state == "dug":
        laid = pit.get("laid") or []
        cell = next((p for p in (a, b) if p not in laid), None)
        if cell:
            if ctx.count(r"^firewood$") < CHARPIT_FIREWOOD:
                d = gather(ctx, "firewood", CHARPIT_FIREWOOD)
                if d:
                    yield d
                return
            # replace=true: the pit's own cell, earth back in it is dug out first (15.10, смотритель e77: soil in its second
            # cell 505499 116 507955 — «taken by soil-low-normal (replace=true to dig it out first)» ten times; Гордей
            # told everyone he «could not light it»).
            yield Deed("charpit-pile", "сложить поленницу в угольную яму", ["build", "what=firewood", "n=%d" % CHARPIT_FIREWOOD,
                                                                         "cells=[[%d,%d,%d]]" % tuple(cell), "replace=true"],
                       ok=r"placed 1 of 1|1 were there already",
                       done=lambda r, c, msg, cell=cell: put(laid=(r.flag("charpit") or {}).get("laid", []) + [cell]))
            return
        # Soil round the lid and over the second pile, one more to close the top once lit.
        soil_n = len(ring) + 1
        if ctx.count(r"^soil-") < soil_n:
            d = from_store(ctx, "soil", soil_n)
            if d:
                yield d
                return
            if ctx.has("shovel"):           # 11.10 Тихон with a shovel in the bag asked the others for 5 soil
                yield Deed("dig-soil", "накопать почвы на угольную яму", ["digup", "soil-", "n=%d" % (soil_n - ctx.count(r"^soil-") + 1), "r=24"])
                return
            w = want_once(ctx, "soil-", soil_n - ctx.count(r"^soil-"), "засыпать угольную яму")
            if w:
                yield w
            return
        if ring:
            soil, _ = ctx.best(r"^soil-")
            yield Deed("charpit-cover", "засыпать угольную яму землёй", ["build", "cells=" + json.dumps([q + [soil] for q in ring], separators=(",", ":"))],
                       ok=HUT_DONE, done=lambda r, c, msg: put(state="ringed"))
            return
        put(state="ringed")
        return
    if state == "ringed":
        fix = pit.get("fix") or []
        if fix and ctx.count(r"^soil-") >= len(fix) + 1:
            soil, _ = ctx.best(r"^soil-")
            yield Deed("charpit-fix", "заделать щели угольной ямы", ["build", "replace=true", "cells=" + json.dumps([q + [soil] for q in fix], separators=(",", ":"))],
                       done=lambda r, c, msg: put(fix=[]))
            return
        for item, n in (("drygrass", 1), ("firewood", 4)):
            if ctx.count(r"^%s$" % item) < n:
                d = gather(ctx, item, n + 2)
                if d:
                    yield d
                return
        if ctx.count(r"^soil-") < 1:
            put(state="dug")                    # the soil for the top first
            return

        def lit(r, c, msg):
            m = re.search(r"about (\d+) min", msg or "")
            put(state="lit", ready=time.time() + (int(m.group(1)) if m else 25) * 60 + 600, checked=False)
            village.diary_add(c.data, c.id, "разжёг угольную яму: уголь для плавки меди")

        def unlit(r, c, msg):
            if "lit, but" in (msg or ""):
                put(state="lit", ready=time.time() + 35 * 60, topfix=True, checked=False)
                return
            gaps = [[int(v) for v in g] for g in re.findall(r"(-?\d+) (-?\d+) (-?\d+)", (msg or "").split("gaps", 1)[-1])]
            if "not closed" in (msg or "") and gaps:
                put(fix=gaps[:8], state="ringed")
        yield Deed("charpit-light", "разжечь угольную яму", ["charcoal", "at=%d,%d,%d" % tuple(lid)], ok=r"is lit", done=lit, fail=unlit)
        return
    if state == "lit":
        if pit.get("topfix") and ctx.count(r"^soil-"):
            soil, _ = ctx.best(r"^soil-")
            yield Deed("charpit-top", "закрыть верх угольной ямы", ["build", "cells=" + json.dumps([top + [soil]], separators=(",", ":"))], night=True,
                       done=lambda r, c, msg: put(topfix=False))
            return
        import charcoalwork
        if not pit.get("checked"):
            check = charcoalwork.observe(ctx, rt, pit, put)
            if check:
                yield check
            return
        cells = [[b[0], b[1] + 1, b[2]], top] + [lid] * 8 + [a] * 8 + [b] * 8

        def dug_out(r, c, msg):
            put(checked=False, nextCheck=0)  # partial work or a neighbour's harvest: let the next scan decide
        # The cover over the piles is whatever closed it (e398: packeddirt on the top), dug off as the charcoal is.
        yield Deed("charpit-out", "вынуть уголь из угольной ямы", ["dig", "cells=" + json.dumps(cells, separators=(",", ":")),
                   "only=" + charcoalwork.DIG], ok=r"dug \d+ of",
                   done=dug_out)


ROOT_STOCK = 12             # raw roots a resident the stores keep for the winter (they never spoil: e348)
ROOT_STOCK_R = 200          # how far the steward digs for the stock
REPLANT_EVERY = 3           # one root of so many dug for the stock is planted back by the water (the patch regrows)
REPLANT_FOR = 3600          # how long a patch dug waits for its replanting
