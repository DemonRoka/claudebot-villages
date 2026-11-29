"""Part of macros.py (stage Д4, 28.11): cooking, stews, honey, roots, bread, food from stores, farm, hay, reeds.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


# ---- еда ----

# Vegetables are not roasted on a fire (the game has no roasted onion): they go into a clay pot as a stew (11.10: Ждана's
# agent sent «cook» with onions twelve times running and the roast failed each time).
ROAST_RAW = r"^((redmeat|bushmeat|poultry)-raw|fishraw-|fish-raw$|(cattail|tule|papyrus)root$)"     # what a campfire roasts for food
# What a meaty stew takes (recipes/cooking/meatystew.json: two of them, then a vegetable or mushroom and a fruit if there
# are) — not bushmeat nor a whole fish (fishraw-…: filleted it is fish-raw).
STEW_MEAT = re.compile(r"^(redmeat|poultry|fish)-raw$")
STEW_FRUIT = re.compile(r"^fruit-[a-z]+$")


def _meat_stew(bag, meat, veg, kv):
    """A meaty stew (21.10: «котелок и рыбалка должны решить это хоть частично»; the lab starved with meat in
    its bags): two slots of meat, a vegetable or mushroom and a fruit when there are enough of them for every serving.
    The pot holds as many servings as the meat gives (up to 6); served into the bowls there are, the rest kept in the pot
    for later (`meal serve=true` into a bowl emptied by eating)."""
    left = dict(meat)
    order = sorted(left, key=left.get, reverse=True)
    one = order[0]
    if len(order) > 1 and left[one] < 2 * min(left[one], left[order[1]]):
        servings = min(left[one], left[order[1]])
        slots = [one, order[1]]
    else:
        servings = left[one] // 2
        slots = [one, one]
    servings = max(1, min(6, int(kv.get("servings") or servings), servings))
    for pool in (veg, {c: n for c, n in bag.items() if STEW_FRUIT.match(c)}):
        c = max(pool, key=pool.get) if pool else None
        if c and pool[c] >= servings:
            slots.append(c)
    bowls = sum(n for c, n in bag.items() if re.match(r"^bowl-[a-z]+-fired$", c))
    pit = village_fire()
    step = {"do": "meal", "slots": slots, "servings": servings, "bowls": bowls > 0 and not _keep(kv)}
    if pit:
        step["firepit"] = pit
    return chain([step], "мясная похлёбка: %d порц." % servings)


STEW_GRAIN = re.compile(r"^grain-[a-z]+$")


def _porridge(bag, grain, veg, kv):
    """A porridge of the grain carried: two slots of the grain it has most of (a serving takes one of each slot), a
    vegetable and a fruit with it when there are enough for every serving; served into the bowls, the rest in the pot."""
    one = max(grain, key=grain.get)
    servings = max(1, min(6, int(kv.get("servings") or grain[one] // 2), grain[one] // 2))
    slots = [one, one]
    for pool in (veg, {c: n for c, n in bag.items() if STEW_FRUIT.match(c)}):
        c = max(pool, key=pool.get) if pool else None
        if c and pool[c] >= servings:
            slots.append(c)
    pit = village_fire()
    step = {"do": "meal", "slots": slots, "servings": servings, "bowls": not _keep(kv)}
    if pit:
        step["firepit"] = pit
    return chain([step], "каша: %d порц." % servings)


STEW_VEG =re.compile(r"^(vegetable-(onion|turnip|carrot|cabbage|parsnip|pumpkin|cassava|bellpepper|fennel)|pickledvegetable-[a-z]+|mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)[a-z]+(-[a-z]+)*)$")   # (mushroom-chanterelle-normal)


def village_fire():
    """The fire the village roasts at: its hearth (`деревня очаг`, village.json), else the old board's campfire."""
    b = village.load(ctl.data_path())
    hearth = village.hearth_of(b, village.place_of(b, me()["id"]))
    foreign = claimed_cells()                # a trader's camp fire is not the village's (25.10 «Железный Брод»)
    if hearth and tuple(int(v) for v in hearth[:3]) not in foreign:
        return hearth
    fire = (board().get("done") or {}).get("campfire")
    pits = [h for h in found("firepit", 8, 4, fire[0], fire[-1]) if "construct" not in h[3]] if fire else []
    pits = [h for h in pits if tuple(int(v) for v in h[:3]) not in foreign]
    return list(pits[0][:3]) if pits else None


def claimed_cells():
    """{(x, y, z)} of the stores and works in another's claim round the bot's place (the census's «claimed»)."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
    except Exception:      # noqa: BLE001
        return set()
    return {tuple(int(v) for v in s["pos"][:3]) for s in (a.get("claimed") or []) + (a.get("claimedObjects") or [])
            if isinstance(s.get("pos"), list) and len(s["pos"]) >= 3}


ROOT_CODES = re.compile(r"^(cattail|tule|papyrus)root$")
ROOTS_LAST_SHARE = 0.25     # roots are roasted by the hands themselves only below this share of the bar, with no other food


def errand_kept(carried):
    """{code: n} of the bag's things a player's errand keeps (errandhold.py), {} when none."""
    try:
        import errandhold
        return errandhold.holds(ctl.data_path(), me()["id"], list(carried))
    except Exception:      # noqa: BLE001
        return {}


def roots_last_resort(carried):
    """Cattail roots are food in the last resort only (12.11): the bar below a quarter, and in the bag no
    ready food and no raw meat or fish to roast (16.11 «Проба»: Путята, fed and with meat in the bag, roasted all 63 roots)."""
    try:
        import routine
        b = state().get("bot") or {}
        top, sat = float(b.get("satMax") or 0), float(b.get("sat") or 0)
        if not top or sat >= ROOTS_LAST_SHARE * top:
            return False
        return not any(routine.FOOD.match(c) or re.match(routine.RAW_MEAT, c) for c in carried)
    except Exception:      # noqa: BLE001
        return False


@skill("cook", "[what=сырое]", "пожарить сырое из сумки (мясо, корни) на костре у центра деревни, иначе на своём; овощи и грибы — сварить похлёбку в котелке (stew)", "еда")
def s_cook(words, kv):
    raw = kv.get("what")
    if raw and re.search("[а-яё]", str(raw), re.I):
        # In Russian (21.10 lab: «cook what=сырое» from the help's own words — «I need 1 сырое»): the thing carried by its
        # game name (25.10 «Железный Брод»: «краппи» — the white crappie in Милава's hand), or the kind (рыба, мясо, корни),
        # else whatever raw is in the bag.
        word = str(raw)
        codes = [c for c, _n in bag_items() if c]
        got = ctl.roast_words(word, codes)
        if got and got.startswith("="):
            raw = got[1:]
        elif got:
            parts = got.split("|")
            raw = next((c for c in codes if any(p in c for p in parts)), None)
            if raw is None and not re.search(r"сыр|вс[её]", word, re.I):
                raise Fail(ctl.roast_left(word, codes)[len("не отправлено: "):])
            raw = "fishraw" if raw and raw.startswith("fishraw") else raw
        elif not re.search(r"сыр|вс[её]", word, re.I):
            raise Fail(ctl.roast_left(word, codes)[len("не отправлено: "):])
        else:
            raw = None
    if raw and STEW_VEG.match(raw):
        return s_stew(words, kv)
    import fishcut
    carried = {}
    for c, n in bag_items():
        if c:
            carried[c] = carried.get(c, 0) + n
    # A big fish is cut with a knife first, as in the game (fishraw.json GroundStoredProcessable: a pike — 7 pieces of
    # fish-raw and 3 bones), and its pieces roast; small fish the game keeps for bait roast whole (25.10).
    cut = [(c, n) for c, n in carried.items() if fishcut.big(c)] if (not raw or str(raw).startswith("fishraw")) else []
    pre, keep_n = [], None
    # What a player gave for an errand («возьми корни и посади», errandhold.py) is not roasted (16.11 «Проба» Путята: PlayerE's
    # 63 cattail roots «to plant by the village» went on the fire, and the village ate them); the rest of the stack may.
    kept = errand_kept(carried)
    if raw and kept and not kv.get("force"):
        mine = [c for c in carried if raw in c and c in kept]
        if mine and sum(carried[c] - kept[c] for c in mine) <= 0:
            import errandhold
            row = errandhold.holder(ctl.data_path(), me()["id"], mine[0])
            raise Fail("%s не жарю: %s — сделай это поручение, а не хочешь — скажи игроку и `проверь вещи снять`; "
                       "пожарить всё же — cook what=%s force=true" % (mine[0], errandhold.line(row) if row else "они для чужого поручения", mine[0]))
        if mine:
            keep_n = sum(carried[c] - kept[c] for c in mine)         # (the roast takes this many: the kept ones stay)
    if cut and count_in_bag("knife-"):
        pre = [{"do": "fillet", "what": "=" + c, "n": n} for c, n in cut]
        raw = "fish-raw"
    if not raw:
        # (not «raw» anywhere in the code: hide-raw is no food — the roast took a hide for the meat)
        b = state().get("bot") or {}
        hungry = b.get("satMax") and float(b.get("sat") or 0) < 0.25 * float(b["satMax"])
        keep = bool(count_in_bag("fishingpole-")) and not hungry       # a fisher keeps a couple of small fish for the hook
        skipped_roots = False
        for c, n in carried.items():
            if not re.match(ROAST_RAW, c):
                continue
            if ROOT_CODES.match(c) and not roots_last_resort(carried):
                skipped_roots = True
                continue                # cattail is food in the last resort only (12.11), not what the hands find first
            if kept.get(c):
                if n <= kept[c]:
                    continue            # (all of it is kept for a player's errand)
                raw, keep_n = c, n - kept[c]
                break
            if keep and fishcut.bait(c):
                if n <= fishcut.KEEP_BAIT:
                    continue
                raw, keep_n = c, n - fishcut.KEEP_BAIT
                break
            raw = c
            break
    if not raw:
        if any(STEW_VEG.match(c or "") for c, n in bag_items()):
            return s_stew(words, kv)
        if skipped_roots:
            raise Fail("нечего жарить: сырого мяса и рыбы в сумке нет; корни рогоза — крайний случай (сыт или есть другая еда), "
                       "сами не жарятся: решил жарить — cook what=cattailroot")
        raise Fail("нечего жарить: сырого мяса и корней в сумке нет")
    pit = village_fire()
    # The firewood the roast takes (the mod: ceil(n·32/24) + 2, from chests within 16 m only): the rest from the store
    # the census names first (12.10 Ждана, five times «I need 18 firewood and have 6»; the woodshed was 20 m off).
    if keep_n is not None:
        pieces = keep_n
    elif pre:
        pieces = sum(fishcut.pieces(c) * n for c, n in cut) + carried.get("fish-raw", 0)
    else:
        pieces = sum(n for c, n in bag_items() if c and raw in c)
    need = min(32, -(-max(1, pieces) * 32 // 24) + 2)
    have = count_in_bag("firewood")
    fetch = []
    if have < need:
        try:
            import stocks
            # Only the stores of the bot's own place (18.10 e209: with none in Смоляной Бор the census named a
            # woodpile of another village 7 km off, the take was skipped and the roast failed for firewood).
            pos, _n = stocks.store_with("=firewood", need - have, near=bot_pos(),
                                        area=stocks.area_key(ctl.data_path(), me()["id"]))
        except Exception:       # noqa: BLE001
            pos = None
        if pos:
            fetch = [{"do": "take", "what": "=firewood", "n": need - have, "pos": pos, "optional": True}]
    import unreachable
    if pit and unreachable.blocked(ctl.data_path(), "firepit", pit):
        # No way to the village's fire from here lately (18.10 e225: Богумила at 504739 515026 sent again and again to
        # 504822 116 514927 — «could not get to see the firepit-lit … (no path)» — her own fire burning 2 m off): the
        # nearest fire there is, or one of its own.
        print("к костру деревни сейчас пути нет: жарю на ближнем")
        pit = None
    roast = {"do": "roast", "what": raw}
    if keep_n is not None:
        roast["n"] = keep_n                     # (the rest of the small fish stays for the hook)
    label = "разделать рыбу и " if pre else ""
    if pit:                                     # the village's fire by the centre
        return chain(pre + fetch + [dict(roast, firepit=pit)], label + "готовка у костра деревни")
    # A fire of its own: by the village's store, with the store's firewood and dry grass in hand first — the pit takes
    # 4 firewood and 1 dry grass, the roast its own (the mod takes them from chests within 16 m only). 03.11 прогон ×1:
    # 11 + 11 roasts «костёр не сложился» — the cook built where it stood, 40–150 m from the baskets, with empty hands.
    take, at = own_fire_supplies(need)
    fire = {"do": "campfire", "build": True, "optional": True}
    if at:
        fire.update(x=at[0], y=at[1], z=at[2])
    return chain(pre + take + [fire, dict(roast, build=True)], label + ("готовка у склада" if at else "готовка"))


FIREPIT_WOOD = 4            # a firepit is built of 4 firewood and 1 dry grass (Cooking.cs CampfireSkill)


def own_fire_supplies(need):
    """(take steps, [x, y, z] by a store of its place or None): the firewood (need + the pit's) and a dry grass the bag
    lacks, from the stores the census names — and the store holding them as the place for the fire."""
    want = {"=firewood": max(0, need + FIREPIT_WOOD - count_in_bag("firewood")),
            "=drygrass": max(0, 1 - count_in_bag("drygrass"))}
    take, at = [], None
    try:
        import stocks
        area = stocks.area_key(ctl.data_path(), me()["id"])
        here = bot_pos()
        for what, n in want.items():
            if n <= 0:
                continue
            pos, _have = stocks.store_with(what, n, near=here, area=area)
            if pos and (not here or dist(pos, here) <= 96):
                take.append({"do": "take", "what": what, "n": n, "pos": pos, "optional": True})
                at = at or [int(pos[0]), int(pos[1]), int(pos[2])]
        if at is None:
            a = stocks.area(ctl.data_path(), area) or {}
            spots = [s["pos"] for s in a.get("stores") or [] if isinstance(s.get("pos"), list)]
            if spots and here:
                p = min(spots, key=lambda q: dist(q, here))
                if dist(p, here) <= 96:
                    at = [int(p[0]), int(p[1]), int(p[2])]
    except Exception:       # noqa: BLE001
        return [], None
    return take, at


@skill("stew", "[servings=N] [what=код,код] [keep=true]", "сварить блюдо в глиняном котелке на костре деревни и разложить по мискам: два куска сырого мяса или рыбы на миску (крупную рыбу разделает ножом), иначе два овоща, иначе два зерна (каша); котелка или мисок в сумке нет — тело само возьмёт их со склада; блюдо сытнее жарки и держит голод; keep=true — весь котелок впрок, без мисок (потом crock fill — по крынкам)", "еда")
def s_stew(words, kv):
    bag = {}
    for c, n in bag_items():
        if c:
            bag[c] = bag.get(c, 0) + n
    # keep=true: the whole pot for the stock — no bowls, the meal stays in the pot for the crocks (09.11: «можно
    # делать много горшочков с готовой едой и набирать потом её тарелками из них»)
    keep = _keep(kv)
    # The pot and the bowls the bag lacks: taken from the village's store on the way, one command (12.11: «кашу
    # готовить нужно в приоритете» — the agent chooses the meal, the body does the steps).
    pre = []
    full_pot = next((c for c in bag if re.match(r"^claypot-[a-z]+-cooked$", c)), None)
    if full_pot and not any(re.match(r"^claypot-[a-z]+-fired$", c) for c in bag):
        # «cooked» is a pot with a meal still in it, not a fired empty one (14.11 Василиса, e71). The pot is freed the way a
        # player frees it, in this very order (16.11 «Проба» e151/e171: Путята with three pots of leftovers, `eat` a portion
        # at a time, `stew` refused ×20 and his 7 raw pieces waited; Василиса's pot had gone to rot)
        pre += free_cooked_pots(bag)
    if not any(re.match(r"^claypot-[a-z]+-fired$", c) for c in bag):
        pre += _kit_from_store(bag, r"^claypot-[a-z]+-fired$", 1,
                               "нужен пустой глиняный котелок (claypot-…-fired), на складах его нет: закажи (routine make pot) "
                               "или найди: whereis claypot; миски — routine make bowl")
    # Eaten only from a bowl: a portion out of the pot into a fired bowl (21.10 stand: a stew of 3 cooked, and «nothing
    # to eat» with the full pot in the bag) — none, and the stew would wait uneaten.
    if not keep and not any(re.match(r"^bowl-[a-z]+-fired$", c) for c in bag):
        pre += _kit_from_store(bag, r"^bowl-[a-z]+-fired$", 2,
                               "похлёбку едят из обожжённой миски — в сумке её нет, и в хранилищах тело не нашло (миска: form what=bowl "
                               "из глины, обжечь в kiln; или routine make bowl)")
    order = _stew_order(bag, kv, keep)
    if pre:
        order["steps"] = pre + list(order.get("steps") or [])
        order["label"] = "посуда со склада, " + str(order.get("label") or "блюдо")
    return order


COOKED_POT_RX = r"^claypot-[a-z]+-cooked$"


def _bag_rows():
    try:
        return [i for i in ((state().get("bot") or {}).get("bag") or []) if isinstance(i, dict) and i.get("code")]
    except Exception:      # noqa: BLE001
        return []


def cooked_pot_words(rows=None):
    """«claypot-red-cooked (5 порц. похлёбки), …» — the carried pots with a meal, by their servings (State.cs FoodInfo)."""
    rows = _bag_rows() if rows is None else rows
    out = []
    for r in rows:
        c = str(r.get("code") or "")
        if not re.match(COOKED_POT_RX, c):
            continue
        sv = r.get("servings")
        out.append("%s (%s)" % (c, ("%g порц." % float(sv)) + (" %s" % r["recipe"] if r.get("recipe") else "")
                                if sv else "блюдо или гниль"))
    return ", ".join(out)


def free_cooked_pots(bag):
    """The steps that free the pot for a new meal when the bag holds only pots with a meal in them, as a player does it
    (16.11 «Проба» e151/e171): a pot gone to rot washed out in water (`rinse`, Rinse.cs; nothing rotten — done at once);
    the meal poured into the empty crocks carried (`crock fill`); what is left — the pots with their meal — into the
    village's food stock, the cellar first (a meal pot keeps there and anyone serves a bowl of it), and an empty pot taken
    from the store instead. The bag (counts) is changed as if done. Fail in words when no empty pot is to be had."""
    cooked = [c for c in bag if re.match(COOKED_POT_RX, c)]
    words = cooked_pot_words() or ", ".join(cooked)
    rows = _bag_rows()
    rotten = [r for r in rows if r.get("rotten") and re.match(COOKED_POT_RX, str(r.get("code") or ""))]
    if rotten:
        # A pot gone to rot is washed out first and is the pot then (State.cs «rotten», Rinse.cs): it never goes to the
        # stores, where the census would count it as food (17.11 review of e151: rinse failed far from water, the
        # rotten pot went to the cellar). No water near — the rinse's refusal says so, the pot stays in the bag.
        for r in rotten:
            c = str(r.get("code"))
            n = int(r.get("n") or 1)
            bag[c] = bag.get(c, 0) - n
            if bag[c] <= 0:
                bag.pop(c, None)
            fired = re.sub(r"-cooked$", "-fired", c)
            bag[fired] = bag.get(fired, 0) + n
        return [{"do": "rinse", "what": "claypot"}]
    steps = [{"do": "rinse", "what": "claypot", "optional": True}]
    empty_crocks = sum(int(r.get("n") or 1) for r in rows
                       if re.match(r"^crock-[a-z]+-fired$", str(r.get("code") or "")) and not r.get("servings"))
    if empty_crocks:
        steps.append({"do": "crock", "act": "fill", "optional": True})
        servings = sum(float(r.get("servings") or 0) * int(r.get("n") or 1) for r in rows
                       if re.match(COOKED_POT_RX, str(r.get("code") or "")))
        if servings and empty_crocks * 4 >= servings:
            # the crocks take it all (4 a crock): the pot comes out of it empty, fired — nothing more to fetch
            for c in cooked:
                bag.pop(c, None)
                fired = re.sub(r"-cooked$", "-fired", c)
                bag[fired] = bag.get(fired, 0) + 1
            return steps
    try:
        for c in cooked:
            steps += _no_second_walk(steps, store_steps(c, 9999, exact=True))
        steps += _kit_from_store(bag, r"^claypot-[a-z]+-fired$", 1, "пустого котелка (claypot-…-fired) нет на складах")
    except Fail as why:
        raise Fail("в сумке только котелок с блюдом: %s — новое в него не сварить. Как игрок: остаток съесть мисками (eat "
                   "или crock serve — порция в пустую миску), разлить по крынкам (crock fill) или отнести в запас деревни "
                   "(putaway %s — в погреб) и взять пустой котелок; сгнившее — отмыть в воде (rinse). Сейчас не "
                   "вышло: %s; новый котелок — routine make pot" % (words, cooked[0], why))
    for c in cooked:
        bag.pop(c, None)
    return steps


def _kit_from_store(bag, rx, n, fail):
    """The steps taking a pot or bowls (rx) from the village's store (restock's way), the bag counted as if it had them;
    Fail(fail) when no store holds any."""
    code = None
    try:
        import stocks
        here = bot_pos()
        best = None
        for h in stocks.holdings(ctl.data_path()):
            c = str(h.get("code") or "").split(":")[-1]
            if h.get("kind") != "store" or not re.match(rx, c) or int(h.get("n") or 0) < 1:
                continue
            d = dist(h.get("pos") or here, here) if here and h.get("pos") else 0
            if best is None or d < best[0]:
                best = (d, c)
        code = best[1] if best else None
    except Exception:       # noqa: BLE001
        code = None
    if not code:
        raise Fail(fail)
    try:
        o = s_restock(["=" + code], {"n": n})
    except Fail as why:
        raise Fail("%s; со склада не взять: %s" % (fail.split(",")[0], why))
    bag[code] = bag.get(code, 0) + n
    return list(o.get("steps") or [])


def _stew_order(bag, kv, keep):
    want = [w for w in str(kv.get("what") or "").split(",") if w]
    veg = {c: n for c, n in bag.items() if STEW_VEG.match(c) and (not want or c in want)}
    meat = {c: n for c, n in bag.items() if STEW_MEAT.match(c) and (not want or c in want)}
    enough_meat = max(meat.values() or [0]) >= 2 or sum(1 for n in meat.values() if n >= 1) >= 2
    if not enough_meat and not want and any(c.startswith("knife-") for c in bag):
        # A big whole fish is cut with a knife first (the pot takes fish-raw, not a whole fish: meatystew.json), as s_cook
        # does before the fire (02.11 голод ×1, пакет 2: a fish roasted whole feeds ~200, its pieces in the pot 375 each
        # and hold the hunger off a while)
        import fishcut
        cut = [(c, n) for c, n in bag.items() if fishcut.big(c)]
        pieces = sum(fishcut.pieces(c) * n for c, n in cut) + bag.get("fish-raw", 0)
        if cut and pieces >= 2:
            step = {"do": "meal", "slots": ["fish-raw", "fish-raw"], "servings": max(1, min(6, pieces // 2)), "bowls": not keep}
            pit = village_fire()
            if pit:
                step["firepit"] = pit
            return chain([{"do": "fillet", "what": "=" + c, "n": n} for c, n in cut] + [step],
                         "разделать рыбу и сварить уху: %d порц." % step["servings"])
    if enough_meat:
        return _meat_stew(bag, meat, veg, kv)
    if sum(veg.values()) < 2:
        # Grain in the pot: a porridge (porridge.json — two to four slots of grain; 240 a grain in a meal against 60 raw,
        # with no quern nor oven: the first way to eat the grain, docs/food-survival.md §2)
        grain = {c: n for c, n in bag.items() if STEW_GRAIN.match(c) and (not want or c in want)}
        if grain and max(grain.values()) >= 2:
            return _porridge(bag, grain, veg, kv)
        raise Fail("для похлёбки нужно 2 сырых куска мяса, рыбы или птицы, 2 овоща или гриба (лук, репа, морковь, грибы…) "
                   "или 2 зерна на кашу")
    bowls = sum(n for c, n in bag.items() if re.match(r"^bowl-[a-z]+-fired$", c))
    servings = int(kv.get("servings") or max(1, min(6, 6 if keep else bowls or 1)))
    slots = []
    left = dict(veg)
    while len(slots) < 2:
        c = max(left, key=left.get) if left else None
        if c is None or left[c] < 1:
            break
        if left[c] < servings:
            servings = max(1, left[c])
        slots.append(c)
        left[c] -= servings
        if left[c] <= 0:
            left.pop(c)
    if len(slots) < 2:
        raise Fail("овощей не хватает на два места в котелке")
    pit = village_fire()
    step = {"do": "meal", "slots": slots, "servings": servings, "bowls": not keep}
    if pit:
        step["firepit"] = pit
    return chain([step], "похлёбка: %d мисок" % servings if pit else "похлёбка на своём костре")


def _keep(kv):
    """stew keep=true: the whole pot kept for the crocks, no bowls."""
    return str(kv.get("keep", "")).lower() in ("true", "1", "да", "yes")


@skill("honey", "[r=32] [wild=no]", "соты: с плетёнки, где они готовы, иначе из дикого улья — улей на виду разломать (пчёлы "
       "вылетят и ужалят), соты подобрать, отойти; wild=no — только с плетёнок (дикий улей — их рой)", "еда")
def s_honey(words, kv):
    """A wild beehive broken for its honeycomb, as a player does (21.10: two residents at a hive with smoke and a knife,
    and nothing the body could do). The game drops about
    three combs and lets the bees out; the bot steps away from them after. A skep in sight full of comb comes first (e349:
    the game drops 3 combs and some reed tops, the colony goes with it; one still filling is not broken)."""
    r = max(8, min(64, int(kv.get("r", 32))))
    wild = str(kv.get("wild", "")).lower() not in ("no", "нет", "0", "false")
    import seewords as sw
    st, msg = ask({"do": "see", "kind": "object", "what": ["skep"], "n": 12, "r": r}, 20)
    skeps, _ = sw.rows(msg if st in ("ok", "done") else "")
    ready = [row for row in skeps if "honeycomb ready" in row[5]]
    if ready:
        x, y, z, code = ready[0][:4]
        only = "skep"
    elif not wild:
        if skeps:
            raise Fail("в плетёнках на виду соты ещё не готовы: %s" % "; ".join(
                "%d %d %d — %s" % (row[0], row[1], row[2], sw.ru_rest(row[5]) or "пчёлы") for row in skeps[:3]))
        raise Fail("заселённой плетёнки в %d м не видно" % r)
    else:
        hits = found("wildbeehive", r, 12)
        if not hits:
            raise Fail("дикого улья и плетёнки с готовыми сотами в %d м не видно" % r)
        x, y, z, code = hits[0]
        only = "wildbeehive"
    here = bot_pos() or [x, y, z]
    dx, dz = here[0] - x, here[-1] - z
    d = max(1.0, math.hypot(dx, dz))
    away = [int(x + dx / d * 12), int(z + dz / d * 12)]
    # back the way it came and on its own level: without y the goto aims at the top of the land, which in a gorge is
    # the cliff over its head (21.10 Тимофей at a hive by the water: «no walk to … 165», pillars up a 44-block wall)
    # (a skep's reed tops are picked up too: the next skep is woven of them)
    pick = [{"do": "pickup", "what": "honeycomb", "r": 8, "optional": True}] + (
        [{"do": "pickup", "what": "cattailtops", "r": 8, "optional": True}, {"do": "pickup", "what": "papyrustops", "r": 8, "optional": True}]
        if only == "skep" else [])
    return chain([{"do": "dig", "cells": [[x, y, z]], "only": only}] + pick +
                 [{"do": "goto", "x": away[0], "y": int(here[1]), "z": away[1], "near": 3, "optional": True}],
                 ("соты с плетёнки у %d %d %d" if only == "skep" else "соты из улья у %d %d %d") % (x, y, z))


@skill("roots", "[n=8] [r=48] [tops=true]", "корни рогоза, камыша или папируса на еду — крайний случай: рогоз сам не восстанавливается (сначала ягоды, грибы, дичь, рыба, огород, погреб); срезать стебли, потом выкопать корни (жарить: cook); tops=true — только верхушки рогоза ножом (верёвка, корзина)", "еда")
def s_roots(words, kv):
    if str(kv.get("tops", "")).lower() in ("true", "1", "да", "yes"):
        return s_tops(words, kv)
    n, r = int(kv.get("n", 8)), max(8, min(200, int(kv.get("r", 48))))      # 200: the steward's winter stock (e348)
    here = bot_pos() or [0, 0, 0]
    at = [kv["x"], kv["z"]] if kv.get("x") is not None and kv.get("z") is not None else [here[0], here[-1]]
    hits = []
    for kind in ROOT_REEDS:                     # their roots all cook into the same food
        # 64 nearest, not 12: the stems cut a moment ago lay beyond the 12 whole ones nearest, and every look cut 4 more
        # (19.10 e338 Вышата hungry at 13:33–13:39: «срезать стебли (корни — следом)» ×12, 48 stems cut, no root dug).
        hits += found("tallplant-%s-" % kind, r, 64, kv.get("x"), kv.get("z"))
    hits.sort(key=lambda h: dist([h[0], h[2]], at))
    import poimemory
    if not hits:
        # None there now: the residents' memory of reeds round here forgotten (e394: «Помню …» sent them to the same
        # cut-out thickets again and again).
        poimemory.forget(ctl.data_path(), REEDS_RX, at, min(r, poimemory.FORGET_R))
        raise Fail("рогоза, камыша и папируса в %d м нет" % r)
    import reedplant
    young = reedplant.cells(ctl.data_path())           # planted back lately: left to grow (reedplant.py)
    hits = [h for h in hits if (h[0], h[1], h[2]) not in young]
    if not hits:
        raise Fail("в %d м только посаженные недавно кусты — пусть отрастут" % r)
    # Stems the mower could not get to (on a cell one cannot stand on, out in the water): left for a while, not chosen
    # first again and again (19.10 e381/e394 Твердислав 21:10: «504659 112 514883 is not a place to stand», then «mowed 0
    # … that I can walk to», and the same stem the next time).
    import unreachable
    far = unreachable.active(ctl.data_path(), REED_UNREACHABLE)
    reach = [h for h in hits if not any(dist([h[0], h[2]], p) <= 2 for p in far)]
    if not reach:
        raise Fail("рогоз в %d м есть, но до стеблей не дотянуться (в воде или на круче) — нужно искать другие заросли" % r)
    hits = reach
    cut = [h for h in hits if "-harvested-" in h[3]]
    if cut:                                     # cut stems: the root comes out with the plant
        cells = [[x, y, z] for x, y, z, _ in cut[:n]]
        # The patch named in the label (routine.roots_dug plants a third back there, not where the order was given: 12.11
        # «Проба» e31, the replanting sent to the village's centre, no water there, «planted nothing» ×3).
        return chain([{"do": "dig", "cells": cells, "only": "|".join(ROOT_REEDS)}],
                     "корни: %d у %d %d" % (len(cells), cells[0][0], cells[0][2]))
    x, y, z, code = hits[0]                     # whole ones: cut first (the tops go to baskets), the roots next time
    kind = next(k for k in ROOT_REEDS if "-%s-" % k in code)
    return chain([{"do": "mow", "what": kind, "x": x, "z": z, "r": 8, "swings": n}],
                 # (21.10 lab: Будимир read «корни — следом» as the body's own next step and stood 22 minutes «жду итога»)
                 "срезать стебли у %d %d %d (за корнями — ещё раз roots)" % (x, y, z))


REEDS_RX = r"^tallplant-(coopersreed|tule|papyrus)-"
REED_UNREACHABLE = "reed-cut"           # unreachable.json: stems the mower could not get to (routine.reeds_missed)
TOPS_REEDS = ("coopersreed", "papyrus")     # their tops: cattailtops, papyrustops (rope, baskets)


def s_tops(words, kv):
    # The tree «верхушки рогоза» (skilltree.py; 25.10 Железный Брод: «хочу верхушки рогоза 18 да» — «не выходит отсюда», the
    # gathering only cut at reed patches the board had written down): the stems with tops nearest, as `roots` finds them.
    n = max(1, min(64, int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 18))))
    r = max(8, min(200, int(kv.get("r", 48))))         # (200 as `roots`: «Брод» №71 — the reeds 64 m off all cut)
    if not (count_in_bag("knife-") or count_in_bag("scythe-")):
        raise Fail("верхушки режут ножом (или косой), а его нет — хочу нож")
    here = bot_pos() or [0, 0, 0]
    hits = []
    for kind in TOPS_REEDS:
        hits += found("tallplant-%s-" % kind, r, 64, kv.get("x"), kv.get("z"))
    whole = [h for h in hits if "-harvested-" not in h[3]]
    if not whole:
        raise Fail("рогоза с верхушками в %d м нет%s" % (r, " — здесь всё срезано, верхушки отрастут" if hits else
                                                          " — посмотри, где он растёт: где рогоз"))
    import unreachable
    far = unreachable.active(ctl.data_path(), REED_UNREACHABLE)
    reach = [h for h in whole if not any(dist([h[0], h[2]], p) <= 2 for p in far)]
    if not reach:
        raise Fail("рогоз в %d м есть, но до стеблей не дотянуться (в воде или на круче) — нужно искать другие заросли" % r)
    reach.sort(key=lambda h: dist([h[0], h[2]], [here[0], here[-1]]))
    x, y, z, code = reach[0]
    kind = next(k for k in TOPS_REEDS if "-%s-" % k in code)
    return chain([{"do": "mow", "what": kind, "x": x, "z": z, "r": 8, "swings": n}],
                 "верхушки рогоза у %d %d %d" % (x, y, z))


ROOT_REEDS = ("coopersreed", "tule", "papyrus")


def village_station(prefix):
    """[x, y, z] of the nearest work object of the bot's place whose block begins with prefix (the census's «objects»:
    quern-granite, clayoven-west), or None."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
    except Exception:       # noqa: BLE001
        return None
    here = bot_pos()
    rows = [o["pos"][:3] for o in a.get("objects") or []
            if str(o.get("block") or "").startswith(prefix) and isinstance(o.get("pos"), list) and len(o["pos"]) >= 3]
    if not rows:
        return None
    return [int(v) for v in (min(rows, key=lambda p: dist(p, here)) if here else rows[0])]


@skill("bread", "[n=4]", "испечь хлеб: смолоть зерно, замесить тесто (вода из ведра), испечь в глиняной печи", "еда")
def s_bread(words, kv):
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 4))
    steps = []
    # The village's quern and clay oven by the census (02.11 голод ×1, пакет 2): the body walks to each (the skills look
    # only 16 m round without them; the base's quern and oven stand 17 m apart)
    quern, oven = village_station("quern-"), village_station("clayoven")
    need = max(0, n - count_in_bag("dough-"))
    if need:
        flour = count_in_bag("flour-")
        if flour < need:
            steps.append(dict({"do": "grind", "what": "grain", "n": need - flour, "optional": True},
                              **({"quern": quern} if quern else {})))
        steps.append({"do": "dough", "n": need})
    steps.append(dict({"do": "bake", "what": "dough", "n": n}, **({"oven": oven} if oven else {})))
    return chain(steps, "хлеб")


@skill("piebake", "<начинка> [top=false]", "пирог: тесто, 4 начинки по 2 на столе, выпечка в печи, нарезка на 4 куска", "еда")
def s_piebake(words, kv):
    fill = kv.get("fill") or (",".join(str(w) for w in words) if words else None)
    if not fill:
        raise Fail("какая начинка? например: piebake fruit-redapple (8 штук) или piebake vegetable-cabbage,redmeat-raw")
    top = kv.get("top", True) is not False
    steps = []
    need = max(0, (4 if top else 2) - count_in_bag("dough-"))
    if need:
        flour = count_in_bag("flour-")
        if flour < need:
            steps.append({"do": "grind", "what": "grain", "n": need - flour, "optional": True})
        steps.append({"do": "dough", "n": need})
    steps.append({"do": "pie", "fill": fill, "top": top})
    steps.append({"do": "slice", "optional": True})
    return chain(steps, "пирог")


# A place in a full bag for food, cheapest first (01.11 Железный Брод №34: Будимир at satiety 290 and falling, ~60 pieces in
# the stores, «еда со склада: … 2.take: FAILED my bag is full» again and again — his bag the hut's hay, logs, two flint
# axes). Hunger comes before what an occupation or a building holds, by one place only.
ROOM_CHEAP = ("drygrass", "stick", "cattailtops", "papyrustops", "flint", "stone-", "soil-", "gravel-", "sand-", "rot",
              "charcoal", "thatch", "plank-")
# Never onto the ground for it: firewood and logs lying by the village's fire are swept up again into the bag (woodpile
# sweep — the store is by the fire: a circle), hay is the roof's
ROOM_NEVER = re.compile(r"^(firewood|log-|hay-)")


def food_room():
    """[(code, n)] to put on the ground by the store before food is taken into a full bag, or [] (a place is free): the
    second of a tool first, then the thing nothing of which the goal and the building hold, then the cheapest; one place."""
    if bag_room() > 0:
        return []
    slots = [(str(i.get("code") or ""), int(i.get("n") or 1)) for i in (state().get("bot") or {}).get("bag") or []]
    if not slots:
        return []
    from routine import FOOD, TOOLS, VALUABLE, WEARABLE

    def tool(code):
        return bool(TOOLS.match(code) or TOOLS.match(code + "-"))     # (a bare «tongs» too)
    tools = {}
    for code, k in slots:
        if tool(code):
            tools.setdefault(re.sub(r"-.*", "", code), []).append((code, k))
    for kind, got in tools.items():
        if len(got) > 1:
            return [got[-1]]                # (a second axe: the one left is the one worked with)
    total, places = {}, {}
    for code, k in slots:
        total[code] = total.get(code, 0) + k
        places[code] = places.get(code, 0) + 1
    try:
        import occupation
        held = occupation.goal_holds(ctl.data_path(), me()["id"], list(total))
    except Exception:      # noqa: BLE001
        held = {}

    def rank(code):
        return next((i for i, p in enumerate(ROOM_CHEAP) if code.startswith(p)), len(ROOM_CHEAP))
    may = [c for c in total if places[c] == 1 and not (tool(c) or FOOD.search(c) or WEARABLE.match(c)
                                                       or VALUABLE.search(c) or ROOM_NEVER.match(c))]
    # what the game would not lay on the ground (dry grass, clay: gone in minutes) goes only when nothing else will (15.11)
    may = [c for c in may if layable.can_lay(c) is not False or layable.vanishes_ok(c)] or may
    # the cheap kinds first — of them, what nothing holds (the goal, the building); other things (a crucible, a mould)
    # only when no cheap one is in the bag at all
    pick = min(may, key=lambda c: (rank(c) == len(ROOM_CHEAP), bool(held.get(c)), rank(c), total[c])) if may else None
    return [(pick, total[pick])] if pick else []


@skill("getfood", "[n=16]", "взять еду со склада (по умолчанию 16 — на несколько часов)", "еда")
def s_getfood(words, kv):
    n = int(kv.get("n", 16))
    # The bag full: a place made at the store first (food_room) — no «take: FAILED my bag is full» while starving
    # (force: a hungry one makes room even with a thing the game does not lay — food_room picks the layable first; the mod ignores the key)
    room = [{"do": "drop", "what": "=" + c, "n": k, "optional": True, "force": True} for c, k in food_room()]
    # (no «meal»: bowls left from a supper may be spoiled — 12.10 three were taken, «took» counted, nothing to eat in them)
    # What the routine counts as food too (19.10 e312: the agent counted «около 16 еды», and the take without the census
    # asked only for bread, meat, vegetables… — «no container has that»). Not mushrooms by a part of the name: some are
    # poison (the census's exact codes take the good ones, routine.FOOD).
    what = "bread|meat-cooked|cooked|vegetable|pickledlegume|pickledvegetable|fruit|cheese|pemmican|porridge|honeycomb"
    view, here = board(), bot_pos()
    stores = view.get("stores") or []
    fresh = none_own = False
    # Actual stock outranks a board label: an old 'food cellar' entry may be empty
    # or gone while the player has put food in the ordinary central chest.
    try:
        import stocks
        from routine import FOOD
        census = stocks.census()
        fresh = bool(census) and time.time() - (census.get("ts") or 0) <= stocks.STALE
        area = "village-%s" % view["id"] if view.get("kind") == "village" else "base"
        rows = [h for h in stocks.holdings() if fresh and h["kind"] == "store" and h.get("area") == area
                and h.get("n", 0) > 0 and FOOD.search(h["code"].split(":")[-1])
                and (not here or dist(h["pos"], here) <= FAR_STORE) and not_others(h)]
        none_own = fresh and not rows
        if rows:
            # The ordinary stores before the cellar's (27.10 Железный Брод: Будимир's food for the way went down into the
            # cellar for 3 cranberries with ~70 pieces in the baskets — and its lid did not go back, the take «failed»).
            try:
                shut = stocks.behind_seal()
            except Exception:      # noqa: BLE001
                shut = set()
            open_rows = [h for h in rows if tuple(int(v) for v in h["pos"][:3]) not in shut]
            chosen = min(open_rows or rows, key=lambda h: dist(h["pos"], here) if here else 0)
            pos = chosen["pos"]
            grab = {"do": "take", "what": "=" + chosen["code"].split(":")[-1], "n": n, "pos": pos}
            take = room + [grab]
            # (a cellar's store on the board names one vessel; the census may pick another in the same room: 12.10
            # Добрыня walked down the ladder into the shut lid — «something blocks the way down»)
            meta = next((s for s in stores if s.get("seal") and s.get("pos")
                         and all(abs(s["pos"][i] - pos[i]) <= (2 if i == 1 else 3) for i in range(3))), None)
            if meta:
                grab["optional"] = True     # a failed take must still close the cellar
                return chain(sealed(meta, take), "еда из погреба")
            if route_to(pos):
                return chain(via_route(pos, take), "еда со склада")
            return chain([{"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": 2.5, "optional": True}] + take, "еда со склада")
    except Exception:       # noqa: BLE001
        pass
    if none_own and _soul_body():
        # A soul's body takes food by itself only from its own and the commons: the census knew none there, and a take
        # with no store named would let the game pick the nearest chest — maybe a neighbour's.
        raise Fail("в общих хранилищах и в твоих тело готовой еды не нашло (из чужих сундуков тело само не берёт: чужое — только "
                   "если сам решишь, take pos=…)")
    if not fresh:
        for s in stores:
            if here and dist(s["pos"], here) > FAR_STORE:
                continue
            h = (s.get("holds") or "").lower()
            if any(k in h for k in ("vegetable", "bread", "хлеб", "еда", "food", "meat", "мяс", "fruit", "cheese", "meal")):
                grab = {"do": "take", "what": what, "n": n, "pos": s["pos"]}
                take = room + [grab]
                if s.get("seal"):
                    grab["optional"] = True
                    return chain(sealed(s, take), "еда из погреба")
                return chain(via_route(s["pos"], take), "еда со склада")
    return chain(room + [{"do": "take", "what": what, "n": n}], "еда со склада")


def route_to(pos):
    """A route of points to a store the game's search cannot find in one go (the base's cellar: carved steps it does not
    walk), from claudebots/routes.json in the data folder: {"to": [x,y,z], "path": [[…]], "back": [[…]]}; else None."""
    here = bot_pos()
    for r in ctl.read_json(os.path.join(ctl.data_path(), "claudebots", "routes.json")) or []:
        if not r.get("path") or math.dist(r["to"], pos) > 6:
            continue
        # A route from a given place (out of the cellar) only from there; one without (into the cellar) from anywhere
        # but close by the store itself.
        if r.get("from"):
            if here and dist(r["from"], here) <= 15:
                return r
        elif not here or dist(pos, here) > 12:
            return r
    return None


def via_route(pos, steps):
    """The steps at a store, walked to by its route and out again by the way back, if it has one."""
    r = route_to(pos)
    if not r:
        return steps
    import routes
    k, _d = routes.nearest_index(r, bot_pos())
    out = [{"do": "goto", "path": r["path"][min(k, len(r["path"]) - 1):]}] + steps
    if r.get("back"):
        out.append({"do": "goto", "path": r["back"], "optional": True})
    return out


# ---- ферма ----

@skill("farm", "[r=8]", "обход грядок: собрать спелое, выполоть траву с пустых и засеять их", "ферма")
def s_farm(words, kv):
    # Without r=: the whole of the bot's own garden plot from the board (8 m round the bot left half of it out).
    # The grass on bare beds is pulled first (weeds=true): no seed goes in where it stands (17.10 e156).
    mine = None if kv.get("r") else next((p for p in board().get("plots") or [] if p.get("bot") == me()["id"]), None)
    if mine:
        a = list(mine["area"])
        return chain([{"do": "harvest", "area": a, "weeds": True, "optional": True},
                      {"do": "sow", "area": a, "optional": True}], "грядки")
    r = int(kv.get("r", 8))
    return chain([{"do": "harvest", "r": r, "weeds": True, "optional": True}, {"do": "sow", "r": r, "optional": True}], "грядки")


@skill("fertilize", "[what=bonemeal|potash|saltpeter|compost] [n=1]", "удобрить грядки своего огорода удобрением из сумки (по горсти на грядку, сперва самые бедные)", "ферма")
def s_fertilize(words, kv):
    o = {"do": "sow", "fertilize": True, "n": int(kv.get("n", 1))}
    if kv.get("what") or words:
        o["what"] = str(kv.get("what") or words[0])
    mine = None if kv.get("r") else next((p for p in board().get("plots") or [] if p.get("bot") == me()["id"]), None)
    if mine:
        o["area"] = list(mine["area"])
    else:
        o["r"] = int(kv.get("r", 8))
    start(o, "удобряю грядки")


@skill("feedall", "[r=16]", "положить животным корм, сколько им нужно сейчас", "ферма")
def s_feedall(words, kv):
    r = int(kv.get("r", 16))
    steps = []
    # No hay with me: a few bales from the board's hay store first (the barn's lower crate), as a farmer takes an armful.
    if not any(c.startswith("hay-") for c, n in bag_items()):
        s = store_for("hay")
        here = bot_pos()
        if s and (not here or dist(s["pos"], here) <= FAR_STORE):
            steps.append({"do": "take", "what": "hay", "n": 8, "pos": s["pos"], "optional": True})
    # Hay first, for those who eat it (mouflons and sheep: the player's rule, the vegetables stay for the pigs and people);
    # then whatever else they eat, for what is still wanted.
    steps += [{"do": "feed", "need": True, "what": "hay", "r": r, "optional": True},
              {"do": "feed", "need": True, "r": r, "optional": True}]
    return chain(steps, "кормёжка")


@skill("hay", "[r=12] [swings=] [x= z=]", "накосить сухой травы где угодно, не только на полях: без точки — сам оглядится, "
       "как игрок, и пойдёт туда, где высокой травы гуще (коса, а без неё — нож: по пучку за взмах)", "ферма")
def s_hay(words, kv):
    mow = {"do": "mow", "r": int(kv.get("r", 12))}
    if kv.get("swings"):
        mow["swings"] = int(kv["swings"])
    if kv.get("x") is not None and kv.get("z") is not None:     # mow round that spot (the bot walks there)
        mow["x"], mow["z"] = kv["x"], kv["z"]
    else:
        spot = _grass_in_sight(int(kv.get("r", 12)))
        if spot:
            mow["x"], mow["z"] = spot[0], spot[1]
    return chain([mow, {"do": "pickup", "what": "drygrass", "r": 10, "optional": True}], "покос")


def _grass_in_sight(r):
    """Where to mow, found as a player finds it — by looking round (`see`, the eyes of «где»): the tall grass in sight,
    the spot with most of it within 6 m. None: grass enough within r already (mow here), or none in sight — then the
    answer says why (under a roof one sees only round oneself). 10.11: Аве asked «накоси травы» looked over the
    marked fields only, with dry grass all round the house: «у неё есть зрение, как у игрока»."""
    import seewords as sw
    try:
        st, msg = ask({"do": "see", "kind": "block", "what": ["tallgrass-", "frostedtallgrass-"], "n": 48}, 20)
    except Fail:
        return None
    if st not in ("ok", "done"):
        return None
    rows, notes = sw.rows(msg)
    rows = [row for row in rows if "-eaten" not in str(row[3])]          # grazed short: the scythe has nothing to cut
    if sum(1 for row in rows if row[4] <= r) >= 6:
        return None                                                     # a field of it round me already
    if not rows:
        why = " ".join(sw.ru_note(x) for x in notes if x.startswith("(")).strip("; ")
        raise Fail("высокой травы не вижу отсюда%s. Выйди на открытое место или туда, где не был, и посмотри снова "
                   "(`где трава`), потом hay." % ((" — " + why) if why else ""))

    def thick(row):
        return sum(1 for o in rows if abs(o[0] - row[0]) <= 6 and abs(o[2] - row[2]) <= 6)
    best = max(rows, key=lambda row: (thick(row), -row[4]))
    print("вижу высокую траву гуще всего у %d %d (%d м) — иду косить туда" % (best[0], best[2], best[4]))
    return best[0], best[2]


@skill("reeds", "", "нарезать рогоза у воды", "ферма")
def s_reeds(words, kv):
    return chain([{"do": "mow", "what": "coopersreed", "r": 16}], "рогоз")
