"""Еда в котелке и заготовки впрок (09.11: «НПС должны по возможности делать заготовки еды и готовить
именно её в котелке, а не есть сырой. Сырой можно есть только в случае, если совсем нет возможности что-то приготовить.
Так же можно делать много горшочков с готовой едой и набирать потом её тарелками из них — такая еда в погребе хранится
дольше, чем сырое мясо»). На «Железном Броде» жарили и сразу ели, запаса не было — зима, голод, три смерти.

Порядок готовки: котелок (похлёбка, уха, каша) > жарка > сырое. Жарка — корни, мясо мелкой дичи (в котелок не идут),
один кусок, или котелка, огня, дров нет. Заготовка, когда запаса деревни меньше STOCK_DAYS на жителя:
  1. котелок с блюдом в сумке и пустая крынка — разлить по крынкам (crock fill);
  2. крынка с блюдом — запечатать жиром или воском, если есть (crock seal); в погреб (crockstore), если он есть;
  3. сырое для котелка (2+ куска мяса, рыбы, птицы; 2+ зерна) — весь котелок впрок (stew keep=true), когда крынки под
     рукой; иначе — блюдо в миски (stew), как раньше;
  4. котелка, крынок нет в сумке — со склада; крынок нет и на складе — слепить (дерево «крынка»).
Есть из запаса (lifetree): крынка в сумке и миска — `crock serve`; крынки в погребе — `crockget`, миску со склада.

    cook_deeds(ctx, rt, stock)   дела котелка для этого жителя: [Deed] по порядку (stock: заготовлять ли впрок)
    stewable(ctx)                сколько сырого в сумке идёт в котелок (порций)
    short(ctx)                   запаса деревни меньше нормы (дней на жителя)
"""
import time

import thresholds

STOCK_DAYS = thresholds.FOOD_DAYS_STOCK     # 3.0: the village's food under this many days a resident: the pot's meal goes into crocks
POT_RX = r"^claypot-[a-z]+-fired$"
COOKED_POT_RX = r"^claypot-[a-z]+-cooked$"
BOWL_RX = r"^bowl-[a-z]+-fired$"
CROCK_RX = r"^crock-[a-z]+-fired$"      # an empty fired crock (a filled one is crock-…-fired too, with servings: State.cs)
SEAL_RX = r"^(fat-rendered|beeswax)$"
CROCKS_MAKE = 2             # crocks made at a time when there are none anywhere
AGAIN = 900


def _aside(key, secs):
    def fn(rt, ctx, msg):
        rt.st.setdefault("aside", {})[key] = time.time() + secs
    return fn


def _off(rt, key):
    return rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time()


def empty_crocks(ctx):
    """Empty fired crocks in the bag (a filled one carries «servings»: villagefood.filled_crocks)."""
    import villagefood
    full = sum(int(i.get("n") or 1) for i in villagefood.filled_crocks(ctx))
    return max(0, ctx.count(CROCK_RX) - full)


def stewable(ctx):
    """Servings the bag's raw things make in a pot (lifetree.meal_servings: meat two a serving, else vegetables, else
    grain)."""
    import lifetree
    return lifetree.meal_servings(ctx)


def short(ctx):
    try:
        import villagefood
        return villagefood.budget(ctx)["days"] < STOCK_DAYS
    except Exception:      # noqa: BLE001
        return False


def _stored(ctx, rx):
    try:
        import crafttrees
        return crafttrees.stored_count(ctx, rx)
    except Exception:      # noqa: BLE001
        return 0


def _from_store(ctx, rx, n, key, label):
    try:
        import crafttrees
        d = crafttrees._store_rx(ctx, rx, n)
    except Exception:      # noqa: BLE001
        d = None
    if d is not None:
        d.key, d.label, d.quiet = key, label, True
        d.fail = _aside(key, AGAIN)
    return d


def pot_at_hand(ctx):
    return bool(ctx.count(POT_RX)) or _stored(ctx, POT_RX) > 0


# ---- what spoils first (09.11: «готовить кашу из самых быстро портящихся продуктов с оставшимся меньшим сроком
# до гнили») — the body's bag rows carry «fresh» (game hours left) or «spoil» (past it: Crocks.cs FoodInfo) ----

STEW_MEAT_RX = r"^(redmeat|poultry|fish)-(raw|cured)$"      # meatystew.json protein: red meat, poultry, fish (not bushmeat)
NOT_POT_RX = r"^bushmeat-raw$|^(cattailroot|tuleroot|papyrusroot)$"     # in no meal recipe: roasted
NOT_POT_MEAT_RX = r"^bushmeat-raw$"                                      # (the roots only in the last resort: roots_last_resort)
SOON_ROT = 12.0             # game hours left: a piece the pot cannot take yet (one alone) is roasted rather than rots


def hours_left(row):
    if row.get("spoil") is not None:
        return -100.0 * float(row.get("spoil") or 0)
    if row.get("fresh") is not None:
        return float(row["fresh"])
    return 1e9


def perishable_first(ctx, rx):
    """[(hours left, code, n)] of the bag's rows matching rx, the soonest to rot first."""
    import re
    import villagefood
    out = {}
    for r in villagefood._bag_rows(ctx):
        c = str(r.get("code") or "")
        if re.search(rx, c):
            h, n = out.get(c, (1e9, 0))
            out[c] = (min(h, hours_left(r)), n + int(r.get("n") or 1))
    if not out:
        for c, n in (ctx.bag() if hasattr(ctx, "bag") else []):
            if re.search(rx, c):
                out[c] = (1e9, n)
    return sorted((h, c, n) for c, (h, n) in out.items())


def stew_what(ctx):
    """`what=` for the pot when the bag holds more than one kind of meat: the kinds nearest to rot first, enough for two a
    serving, and the vegetables and mushrooms for the extras; [] — the pot's own choice will do."""
    meat = perishable_first(ctx, STEW_MEAT_RX)
    if len(meat) < 2:
        return []
    take, got = [], 0
    for _h, c, n in meat:
        take.append(c)
        got += n
        if got >= 2 and len(take) >= 1 and (n >= 2 or len(take) >= 2):
            break
    import lifetree
    veg = [c for _h, c, _n in perishable_first(ctx, lifetree.STEW_VEG_RX)]
    return ["what=" + ",".join(take + veg)]


ROOTS_LAST_SHARE = 0.25     # the bar below which roots may be roasted by the hands themselves (macros.ROOTS_LAST_SHARE)


def roots_last_resort(ctx):
    """Cattail roots are food in the last resort only (12.11: «рогоз сам не восстанавливается»): the bar below a
    quarter and no other food in the bag — ready food, raw meat or fish. 16.11 «Проба»: Путята, fed and with meat in the bag,
    roasted all 63 roots a player had given him to plant."""
    try:
        import lifetree
        import routine
        f = lifetree.share(ctx.body() or {})
        if f is None or f >= ROOTS_LAST_SHARE:
            return False
        return not ctx.count(routine.FOOD.pattern) and not ctx.count(routine.RAW_MEAT)
    except Exception:      # noqa: BLE001
        return False


def roast_argv(ctx, starving=False, pot_failing=False):
    """The roast's order, or None — what may be roasted (09.11: «Жарить мясо можно, но только мясо дичи, из
    которого нельзя приготовить кашу»): with a pot to be had, only what no recipe takes (small game's meat, roots), or a
    lone piece about to rot; starving, the pot failing, no pot anywhere — whatever is raw."""
    import routine
    roots = bool(ctx.count(routine.ROOTS)) and roots_last_resort(ctx)
    if not ctx.count(routine.RAW_MEAT) and not roots:
        return None
    if starving or pot_failing or not pot_at_hand(ctx):
        return ["cook"]
    code, _ = ctx.best(NOT_POT_RX if roots else NOT_POT_MEAT_RX)
    if not code and not ctx.count(r"^knife-"):
        code, _ = ctx.best(r"^fishraw-")    # a whole fish goes into the pot only cut with a knife (fish-raw)
    if code:
        return ["cook", "what=" + code]
    soon = perishable_first(ctx, routine.RAW_MEAT)
    if soon and soon[0][0] < SOON_ROT and stewable(ctx) < 1:
        return ["cook", "what=" + soon[0][1]]
    return None


def cook_deeds(ctx, rt, stock=None, prefix="stock"):
    """The pot's deeds for this resident, in order (the caller takes the first not set aside)."""
    import routine
    Deed = routine.Deed
    me = ctx.id
    stock = short(ctx) if stock is None else stock
    out = []

    def add(d):
        if d is not None and not _off(rt, d.key):
            out.append(d)
    import villagefood
    cooked = villagefood._cooked_pot(ctx)
    filled = villagefood.filled_crocks(ctx)
    # 1. A cooked pot and an empty crock: into the crocks (they keep it; the pot is free for the next).
    if cooked and empty_crocks(ctx):
        add(Deed("%s-fill-%d" % (prefix, me), "разлить блюдо из котелка по крынкам — впрок", ["crock", "fill"],
                 ok=r"filled [1-9]", quiet=True, fail=_aside("%s-fill-%d" % (prefix, me), AGAIN)))
    # 2. Filled crocks: sealed when there is fat or wax, then into the cellar.
    if villagefood.filled_crocks(ctx, sealed=False) and ctx.count(SEAL_RX):
        add(Deed("%s-seal-%d" % (prefix, me), "запечатать крынки жиром или воском — хранятся вдесятеро дольше",
                 ["crock", "seal"], ok=r"sealed [1-9]", quiet=True, fail=_aside("%s-seal-%d" % (prefix, me), 1800)))
    if filled:
        try:
            free, _ = villagefood.cellar_room(ctx)
        except Exception:      # noqa: BLE001
            free = 0
        if free > 0 and not (cooked and empty_crocks(ctx)):
            add(Deed("%s-crockstore-%d" % (prefix, me), "крынки с блюдом — в погреб", ["crockstore"], ok=r"stored [1-9]",
                     quiet=True, fail=_aside("%s-crockstore-%d" % (prefix, me), 3600)))
    n = stewable(ctx)
    if n < 1:
        return out
    # 3. Raw for the pot: the whole pot for the crocks when the village is short, else a meal into the bowls.
    if not ctx.count(POT_RX):
        if not cooked:
            add(_from_store(ctx, POT_RX, 1, "%s-pot-%d" % (prefix, me), "взять котелок со склада — сварить, а не жарить"))
        elif _stored(ctx, POT_RX) > 0 and not empty_crocks(ctx) and not routine.pot_fuel_short(ctx):
            # Only pots with a meal carried, the raw waiting: `stew` frees one itself — the leftovers into the village's
            # stock, an empty pot from the store (16.11 «Проба» e151: Путята's 7 raw pieces waited by three full pots)
            add(Deed("%s-stew-%d" % (prefix, me), "сварить блюдо: котелок с остатком — в запас деревни, пустой — со склада",
                     ["stew"] + stew_what(ctx), night=True, ok=r"cooked", quiet=True, fail=_aside("%s-stew-%d" % (prefix, me), AGAIN)))
        return out
    if not cooked and routine.pot_fuel_short(ctx):
        # the pot's fuel before a boil (14.11 Ярополк: «I need 8 firewood and have 6» over and over)
        add(routine.pot_fuel_deed(ctx, "на котёл: сварить впрок"))
        return out
    crocks = empty_crocks(ctx)
    make_crocks = False
    if stock and not cooked:
        if crocks or _stored(ctx, CROCK_RX):
            if crocks < min(2, n):
                add(_from_store(ctx, CROCK_RX, 2, "%s-crockget-%d" % (prefix, me), "взять пустые крынки со склада — под заготовку"))
            if crocks:
                add(Deed("%s-batch-%d" % (prefix, me), "сварить котелок впрок (%d порц.) — разлить по крынкам" % n,
                         ["stew", "keep=true"] + stew_what(ctx), night=True, ok=r"cooked", quiet=True,
                         fail=_aside("%s-batch-%d" % (prefix, me), AGAIN)))
        else:
            make_crocks = rt is not None
    # 4. A meal into the bowls (a bowl from the store when the bag has none) — the pot before the roast either way.
    if not cooked:
        if not ctx.count(BOWL_RX):
            add(_from_store(ctx, BOWL_RX, 2, "%s-bowl-%d" % (prefix, me), "взять миски со склада — сварить блюдо"))
        else:
            add(Deed("%s-stew-%d" % (prefix, me), "сварить блюдо в котелке, а не жарить", ["stew"] + stew_what(ctx), night=True,
                     ok=r"cooked", quiet=True, fail=_aside("%s-stew-%d" % (prefix, me), AGAIN)))
    # 5. No crocks anywhere: made (3 clay each, fired four to a kiln) — the tree «крынка», one step at a time; after the
    # meal of the raw at hand (the raw does not wait for the kiln), the next pot goes into them.
    if make_crocks:
        try:
            import skilltree
            d = next(iter(skilltree.run(ctx, rt, "крынка", CROCKS_MAKE)), None)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            d.quiet = True
            add(d)
    return out


def eat_deeds(ctx, rt, k, pct):
    """Eating from the stock (lifetree, hungry with no ready food): a crock in the bag served into a bowl; crocks in the
    stores fetched; a bowl from the store when the bag has none."""
    import routine
    import villagefood
    out = []
    if _off(rt, k):
        return out
    bowl = ctx.count(BOWL_RX)
    if villagefood.filled_crocks(ctx):
        if bowl:
            out.append(routine.Deed(k, "наложить блюдо из крынки в миску — голод %d%%" % pct, ["crock", "act=serve", "n=1"],
                                    night=True, ok=r"served [1-9]", quiet=True, fail=_aside(k, 600)))
        else:
            d = _from_store(ctx, BOWL_RX, 1, k + "-bowl", "взять миску со склада — поесть из крынки")
            if d is not None:
                out.append(d)
        return out
    try:
        stored = villagefood.stored_crocks(ctx)
    except Exception:      # noqa: BLE001
        stored = 0
    if stored and (bowl or _stored(ctx, BOWL_RX)):
        out.append(routine.Deed(k + "-get", "взять крынку с блюдом из погреба — голод %d%%" % pct, ["crockget", "n=1"],
                                night=True, ok=r"took [1-9]", quiet=True, fail=_aside(k + "-get", 900)))
    return out
