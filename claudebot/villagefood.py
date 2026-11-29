"""Еда деревни как работа (Пакет Б1 древа мыслей, docs/vs-thinktree-plan.md §6; 23.10 лаборатория «к железу»: жители
умирали от голода, пока деревня шла «к железу», — Ратмир носил 8 сырого мяса, и никто не жарил впрок).

Важность — по дням запаса на жителя (foodbudget.budget: сумки жителей и склады посёлка): < 0,5 дня → 9,8; < 1 → 9;
< 2 → 7; < 4 → 4; больше — 0 (не сейчас). Дела — что быстрее даёт еду отсюда, первое подходящее:
  1. готовое сверх своих 3 кусков — на склад посёлка (putaway);
  2. сырое в сумке (мясо, рыба, корни) — пожарить у очага деревни (cook);
  3. сырое на складе (перепись) — взять (restock), жарить следующим делом;
  4. овощи и котелок — похлёбка (stew);
  5. рыбалка у воды (fishwork.plan), охота (huntwork.plan);
  6. сбор вокруг и подальше (forage), спелые ягоды; корни (roots) — только крайний случай (eating.roots_ok, 12.11).
Берёт свободный: кто сейчас на линии хозяйства (worklines «S»: своё занятие или по душе) — первым (у остальных важность
на 1 меньше, пока такой свободен; ролей нет — может любой); не больше половины деревни сразу — по routine.CLAIM (deed.claim=True, ключи vfood-*, fish-*, game-*).
Без старосты и без слов агента: дела тихие (quiet), итог — в дневник распорядком.

Зима (02.11, «голод как у игрока ×1», пакет 3; foodbudget.winter): цель деревни по календарю — к 1 ноября запас на
всех до 1 апреля — и что из запаса испортится до еды. Свои дела, со своей важностью (winter_weight: не хватает — 5,5,
как вечернее занятие; отстаём от календаря на четверть и больше — 7,1, выше своего занятия; зимой — 6), а то, что
испортится под рукой, — 7,1 (PRESERVE_IMP):
  З1. засолка мяса любым жителем: сырое мясо и 2 соли на кусок — в пустую бочку деревни, запечатать (20 дней — год
      хранения); соль или мясо со склада; готовую солонину — из бочки (её уберёт «в запас деревни»);
  З2. овощи, зерно, грибы — в сосуды погреба (putaway кладёт еду в погреб первой); лежащие в корзинах — взять оттуда;
  З3. блюдо из котелка — в крынки (`crock fill`), крынки — запечатать вытопленным жиром или воском (`crock seal`);
  З4. погреба нет — строить (дерево «сосуд в погребе», cellartree);
  З5. огород (routine.garden; нужна мотыга), скот (livestock.food_deeds пакета 4, если есть).

    nodes(ctx, rt) → [(важность, routine.Deed)]          (lifetree берёт лучшую, ещё не отложенную)
"""
import math
import re
import time
import geom  # noqa: E402
import thresholds  # noqa: E402
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

FOOD_LINES = ("S",)         # the household's line of work (worklines.py) goes first; anyone may
KEEP = 3                    # ready pieces a resident keeps for itself; the rest goes to the village's store
BUDGET_TTL = 60             # the budget of a place is counted at most this often (it reads the census)
ROAST_RX = r"^(redmeat|bushmeat|poultry)-raw$|^fishraw-|^fish-raw$|^(cattailroot|tuleroot|papyrusroot)$"
NOT_POT_RX = r"^bushmeat-raw$|^(cattailroot|tuleroot|papyrusroot)$"     # raw the pot does not take: roasted (meatystew.json)
NOT_POT_ROOTS = r"^(cattailroot|tuleroot|papyrusroot)$"
STEW_RX = (r"^(vegetable-(onion|turnip|carrot|cabbage|parsnip|pumpkin|cassava|bellpepper|fennel)|pickledvegetable-[a-z]+|"
           r"mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)[a-z]+(-[a-z]+)*)$")
CLAIM_PREFIXES = ("vfood-", "fish-", "hunt-", "game-")
_BUDGET = {}                # (data, place) -> (t, budget)


def importance(days):
    """The work's weight by the days of food a resident (§6)."""
    if days < 0.5:
        return 9.8
    if days < 1:
        return 9.0
    if days < 2:
        return 7.0
    if days < 4:
        return 4.0
    return 0.0


def budget(ctx):
    """foodbudget.budget of the bot's place, counted at most once a minute a place (all its residents ask)."""
    import foodbudget
    import stocks
    key = (ctx.data, ctx.vid if ctx.vid is not None else "base", stocks.scope_key())
    hit = _BUDGET.get(key)
    if hit and time.time() - hit[0] < BUDGET_TTL:
        return hit[1]
    b = foodbudget.budget(ctx)
    _BUDGET[key] = (time.time(), b)
    if key[2] is None:              # (what one resident knows is words, not the village's board)
        _board(ctx, b)
    return b


BOARD_EVERY = 600           # the board's «food-budget» (the panel's line) kept fresh this often (routine.FOOD_BOARD_EVERY)


def _board(ctx, b):
    """The budget onto the village's board when the steward's routine has not kept it (routine.food_watch: a steward only;
    a village of souls has none): the panel's «еда» and «к зиме» lines."""
    if getattr(ctx, "vid", None) is None:
        return
    try:
        import foodbudget
        import village
        rec = ctx.done("food-budget")
        rec = rec if isinstance(rec, dict) else {}
        if time.time() - float(rec.get("at") or 0) < BOARD_EVERY:
            return
        row = foodbudget.board_row(b, rec)
        village.set_done(ctx.data, ctx.vid, "food-budget", row)
        ctx.view.setdefault("done", {})["food-budget"] = row
    except Exception:      # noqa: BLE001 — a board half-written: next time
        pass


def _line(ctx, bid=None):
    """The line of work resident bid is at, read from the board's member as the old role was (a stand-in without the
    board — a look of the soul's body — has no village food work)."""
    b = bid if bid is not None else ctx.id
    return worklines.line_of(getattr(ctx, "data", None), b, member=ctx.members.get(str(b)) or {})


def busy_others(ctx, now=None):
    """The residents of the place at the village's food work now (a claim of theirs, other than this bot)."""
    import routine
    now = now or time.time()
    mates = set(ctx.residents())
    return {b for k, (b, until) in list(routine.CLAIM.items())
            if k.startswith(CLAIM_PREFIXES) and until > now and b != ctx.id and b in mates}


def my_turn(ctx):
    """(may it take the food work, the weight off its importance): no more than half the village at once; one with a
    the household's line of work first — another resident gives way (−1) while such a one is free."""
    res = ctx.residents()
    others = busy_others(ctx)
    if len(others) >= max(1, len(res) // 2):
        return False, 0.0
    if _line(ctx) in FOOD_LINES:
        return True, 0.0
    free_cooks = [r for r in res if r != ctx.id and _line(ctx, r) in FOOD_LINES and r not in others and not ctx.busy(r)]
    return True, (1.0 if free_cooks else 0.0)


def nodes(ctx, rt):
    """(importance, Deed) of the village's food work for this resident now; nothing when the stock is enough or it is
    not its turn."""
    try:
        b = budget(ctx)
    except Exception:      # noqa: BLE001 — no census, no states: nothing to judge by
        return
    w = importance(b["days"])
    # 1. Ready food over its own few — into the store, whatever the budget says: the budget counts the bags too, and the
    # cook's bag is no stock for the others (25.10 Железный Брод: Лада carried 27 roasted pieces and 15 roots 250 m off on
    # a trek, Мирослав hungry at the empty store).
    d = surplus(ctx, rt)
    if d is not None:
        yield max(SURPLUS_IMP, w), d
    ww = winter_weight(b)
    if w <= 0 and ww <= 0 and not spoils_at_hand(b):
        return
    ok, off = my_turn(ctx)
    if not ok:
        return
    if occupied(ctx) and not (b["days"] < CRITICAL and not busy_others(ctx)):
        # An occupation of its own or the elder's goes on (09.11 «Житница» №75: the village's food chores do
        # not take a resident off it — only when it is hungry itself (lifetree's food) or the village is down to under
        # CRITICAL days and nobody else is at the food)
        return
    if w > 0:
        for d in deeds(ctx, rt):
            yield w - off, d
    for imp, d in winter_deeds(ctx, rt, b):
        yield imp - off, d


CRITICAL = thresholds.FOOD_DAYS_CRITICAL    # 0.5 days of food a resident under which the village's food takes even one on an occupation


def occupied(ctx):
    """A running occupation (the elder's, the agent's own; not a rest) — occupation.json."""
    try:
        import occupation
        o = occupation.load(ctx.data, ctx.id)
        return bool(o) and occupation.running(o) and o.get("what") not in getattr(occupation, "REST_KEYS", ())
    except Exception:      # noqa: BLE001
        return False


SURPLUS_IMP = 7.3           # above its own occupation (7): the village's food first
TOOK_WINDOW = 600           # food its agent took out of a store this lately is its to eat, not the village's surplus
TOOK_RX = re.compile(r"^(еда со склада|еда из погреба)\b|^took (\S+ )?(fruit|vegetable|bread|meat|cooked|porridge|cheese|"
                     r"pemmican|pickled|honeycomb)")


def took_food_lately(ctx, now=None):
    """Its agent (an order of its own, id «a…») took food out of a store within TOOK_WINDOW — events.jsonl."""
    now = time.time() if now is None else now
    try:
        import scene
        rows = scene.tail_lines(scene.events_path(ctx.data, ctx.id), 65536)
    except Exception:      # noqa: BLE001
        return False
    for e in reversed(rows or []):
        t = float(e.get("t") or 0)
        if t < now - TOOK_WINDOW:
            break
        if str(e.get("id") or "").startswith("a") and e.get("state") in ("done", "ok") \
                and TOOK_RX.search(str(e.get("msg") or "")):
            return True
    return False
STORE_NEAR = 64             # this near its place's stores (or centre) the surplus is carried there; out far — when back


def surplus(ctx, rt, keep=KEEP, near=STORE_NEAR):
    """A putaway of its ready food over `keep` pieces into its place's stores (not full ones), when it is within `near`
    of them (None: anywhere); None — nothing over, no stores, they are full, far off, set aside."""
    import occupation
    import routine
    if rt is not None and (rt.st.get("aside") or {}).get("vfood-store-%d" % ctx.id, 0) > time.time():
        return None
    # Its own food is not carried off while it is hungry — the body no longer eats by itself (12.11), its agent takes food
    # out of the store to eat it (13.11 «Проба» Ярополк at 36 %: «еда у меня из рук уходит в склад, как только беру» —
    # took cranberry ×16 at 20:18:57, this deed put all 16 back at 20:19:04, his eat failed at 20:19:05, three times).
    # (The routine's bag view lags a few seconds behind, so «keep» saw none of it and all went back.)
    if took_food_lately(ctx):
        return None
    # Full for anything, the vessels may still take food (putaway puts food into a vessel first; 27.10 Железный Брод).
    if not _has_stores(ctx) or occupation.stores_room(ctx)[1] and occupation.food_room(ctx) <= 0:
        return None
    ready = _ready_food(ctx)
    # What it fetched from a store a moment ago is for its work, not the surplus (15.11 «Проба» Марфа, Ярополк: parsnip taken
    # out of the basket for the cellar — «перенести … из корзины в погреб» — and carried to the basket again by this very deed, 13
    # times): as much as was taken stays; and what the cellar takes (vegetables, grain: winter_deeds «в погреб») is not the store's
    # surplus while the cellar has room — the cellar's own deed carries it.
    try:
        import routine
        held = routine.taken_held(ctx)
        ready = [(c, n - min(n, held.get(c, 0))) for c, n in ready]
        free, _out = cellar_room(ctx)
        if free > 0:
            ready = [(c, n) for c, n in ready
                     if not (re.search(CELLAR_RX, c) and n > CELLAR_KEEP and cellar_load_ok(ctx, n - CELLAR_KEEP, True))]
        ready = [(c, n) for c, n in ready if n > 0]
    except Exception:      # noqa: BLE001 — no judging: the surplus as before
        pass
    spare = sum(n for _, n in ready) - keep
    if spare <= 0 or not ready:
        return None
    if near is not None:
        pos = ctx.pos()
        v = getattr(ctx, "view", None) or getattr(ctx, "v", None) or {}
        spots = [s["pos"] for s in v.get("stores") or [] if s.get("pos")] or ([v["center"]] if v.get("center") else [])
        if not pos or not spots or min(math.dist([pos[0], pos[-1]], [p[0], p[-1]]) for p in spots) > near:
            return None
    code, n = ready[0]
    k = min(n, spare)
    if k <= 0:
        return None
    return routine.Deed("vfood-store-%d" % ctx.id, "в запас деревни: готовое %s ×%d (себе — %d)" % (code, k, keep),
                        ["putaway", code, "n=%d" % k], ok=r"put [1-9]", quiet=True, night=True,
                        fail=_aside("vfood-store-%d" % ctx.id, 900))


def _aside(key, secs):
    return lambda r, c, msg: r.st["aside"].__setitem__(key, time.time() + secs)


FIRES = 1                   # the village's fires one may roast at (its hearth): so many cooks at once
COOK_RX = re.compile(r"\b(roast|cook|meal|stew)\b|жар|готовк", re.IGNORECASE)


def cooks(ctx):
    """Names of the other residents of its place at the fire now: the body roasting (its task), or the occupation
    «готовка» running."""
    import occupation
    out = []
    for r in ctx.residents():
        if r == ctx.id:
            continue
        task = (ctx.body(r) or {}).get("task")
        o = occupation.load(ctx.data, r)
        if (task and COOK_RX.search(str(task))) or (occupation.running(o) and o.get("what") == "готовка"):
            out.append(ctx.name(r))
    return out


def _ready_food(ctx):
    """[(code, n)] of the ready food in the bag (not raw, not seeds)."""
    import foodbudget
    out = {}
    for code, n in ctx.bag():
        c = code.split(":")[-1]
        if foodbudget.value(c) and not foodbudget.RAW.search(c):
            out[c] = out.get(c, 0) + int(n)
    return sorted(out.items(), key=lambda kv: -kv[1])


def _stored_raw(ctx):
    """(code, n) of the raw food the place's stores hold most of (the census), or (None, 0)."""
    try:
        import stocks
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id))
        things = stocks._things(a, ctx.data) if a else {}
    except Exception:      # noqa: BLE001
        return None, 0
    raw = {c.split(":")[-1]: int(n) for c, n in things.items() if re.search(ROAST_RX, c.split(":")[-1]) and int(n) > 0}
    if any(re.search(NOT_POT_ROOTS, c) for c in raw):
        try:                # cattail roots only in the last resort (12.11: eating.roots_ok), not fetched to roast at will
            import eating
            if not eating.roots_ok(ctx):
                raw = {c: n for c, n in raw.items() if not re.search(NOT_POT_ROOTS, c)}
        except Exception:      # noqa: BLE001
            raw = {c: n for c, n in raw.items() if not re.search(NOT_POT_ROOTS, c)}
    if not raw:
        return None, 0
    # The soonest to rot first (09.11: «из самых быстро портящихся продуктов»): the census's food rows' freshness
    try:
        import foodstock
        left = {}
        for s in (a or {}).get("stores") or []:
            for r in s.get("food") or []:
                c = str(r.get("code") or "").split(":")[-1]
                if c in raw:
                    left[c] = min(left.get(c, 1e9), foodstock.hours_left(r))
        if left:
            return min(raw.items(), key=lambda kv: (left.get(kv[0], 1e9), -kv[1]))
    except Exception:      # noqa: BLE001
        pass
    return max(raw.items(), key=lambda kv: kv[1])


def _days(ctx):
    try:
        return float(budget(ctx)["days"])
    except Exception:      # noqa: BLE001
        return 0.0


def _has_stores(ctx):
    try:
        import stocks
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
        return bool(a.get("stores")) or bool((ctx.v or {}).get("stores"))
    except Exception:      # noqa: BLE001
        return bool((getattr(ctx, "v", None) or {}).get("stores"))


def deeds(ctx, rt):
    """The village's food deeds in the order the food comes quickest from here (first: what is at hand)."""
    import routine
    me = ctx.id
    Deed = routine.Deed
    # 1. (the surplus into the store: nodes(), whatever the budget — surplus())
    # 2. Raw at hand — to the village's hearth (cook finds it, fetches firewood from the store); not while the fire is
    # someone else's (25.10 Железный Брод: Лада, Ратмир and Будимир at the one fire — «the fire is taken»).
    # The pot before the roast, and the pot's meal into crocks for the stock (09.11: «готовить именно её в
    # котелке, а не есть сырой… много горшочков с готовой едой» — foodstock.py); the roast — what the pot does not take
    # (roots, small game's meat, one piece) or no pot to be had.
    import foodstock
    pot_deeds = foodstock.cook_deeds(ctx, rt, prefix="vfood")
    for d in pot_deeds:
        d.claim = True
        yield d
    # The roast (09.11: «жарить можно только мясо дичи, из которого нельзя приготовить кашу»): with a pot to be
    # had only small game's meat and roots, or a lone piece about to rot; a lone piece of red meat waits for a second;
    # the pot's way all set aside (no bowl, the pot failed) — the roast after all, raw is not left to rot.
    failing = foodstock.stewable(ctx) >= 1 and not pot_deeds
    argv = foodstock.roast_argv(ctx, pot_failing=failing)
    if argv and ctx.count(ROAST_RX) and len(cooks(ctx)) < FIRES:
        yield Deed("vfood-cook-%d" % me, "для деревни: пожарить сырое у очага%s" % (
            " (%s — в котелок не идёт)" % argv[1][5:] if len(argv) > 1 else ""), argv,
            ok=r"roasted (?!nothing)|took [1-9]", quiet=True, claim=True, fail=_aside("vfood-cook-%d" % me, 300))
    # 3. Raw in the store — fetched, cooked next (the pot, else the roast).
    if ctx.used() < 14:
        code, n = _stored_raw(ctx)
        if code:
            yield Deed("vfood-fetch-%d" % me, "для деревни: взять со склада сырое (%s) приготовить" % code,
                       ["restock", code, "n=%d" % min(12, n)], ok=r"took [1-9]", quiet=True, claim=True,
                       fail=_aside("vfood-fetch-%d" % me, 1200))
    # 3a. A crock of the winter's meal carried and an empty bowl: served out to be eaten (Crocks.cs `crock serve`).
    # — only when the village is down to a day (09.11: else the crock is the stock — it keeps longer than a bowl; the hungry
    # serve themselves a bowl, lifetree Е2¼); act= before the words: ctl reads key=value only ahead of them
    if filled_crocks(ctx) and ctx.count(r"^bowl-[a-z]+-fired$") and _days(ctx) < 1:
        yield Deed("vfood-serve-%d" % me, "для деревни: разложить блюдо из крынки по мискам", ["crock", "act=serve", "n=4"],
                   ok=r"served [1-9]", quiet=True, claim=True, fail=_aside("vfood-serve-%d" % me, 1800))
    # 3b. None carried, an empty bowl, and a crock with a meal in a store (the cellar): fetched (macros crockget).
    elif ctx.count(r"^bowl-[a-z]+-fired$") and ctx.used() < 15 and stored_crocks(ctx):
        yield Deed("vfood-crockget-%d" % me, "для деревни: взять крынку с блюдом со склада", ["crockget", "n=1"],
                   ok=r"took [1-9]", quiet=True, claim=True, fail=_aside("vfood-crockget-%d" % me, 1800))
    # 4. A stew: two vegetables a bowl and a pot.
    if ctx.count(STEW_RX) >= 2 and ctx.count(r"^claypot-"):
        yield Deed("vfood-stew-%d" % me, "для деревни: сварить похлёбку", ["stew"], ok=r"cooked|stew|served|bowl",
                   quiet=True, claim=True, fail=_aside("vfood-stew-%d" % me, 1800))
    # 5. The water and the game (their own steps: a pole, a pond, bait; the hunt's own book).
    for mod in ("foodtrade", "fishwork", "huntwork"):       # (foodtrade: bought from a trader when short, 03.11)
        try:
            gen = __import__(mod).plan(ctx, rt)
            d = next(gen, None)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            d.claim, d.quiet = True, True
            yield d
    # 6. What grows round about; the roots by the water only as the last resort (12.11: «рогоз сам не
    # восстанавливается. Лучше искать ягоды, овощи, добывать мясо, ну и огород и погреб» — eating.roots_ok).
    import eating
    roots_ok = eating.roots_ok(ctx)
    if ctx.used() < 14 and (ctx.has("knife") or ctx.has("scythe")) and roots_ok:
        yield Deed("vfood-roots-%d" % me, "для деревни: накопать корней", ["roots", "n=12", "r=64"], ok=r"dug [1-9]|mowed [1-9]",
                   quiet=True, claim=True, fail=_aside("vfood-roots-%d" % me, 900))
    if ctx.used() < 14:
        yield Deed("vfood-forage-%d" % me, "для деревни: собрать съедобное подальше", ["forage", "what=all", "r=64", "n=16"],
                   ok=r"foraged \S+ x\d", quiet=True, claim=True, fail=_aside("vfood-forage-%d" % me, 900))
    # 6½. Ripe berries the village remembers within ripebush.R (08.11 «Брод» №71: 25 ripe bushes 85–250 m out, nobody went)
    if ctx.used() < 14:
        try:
            import ripebush
            d = ripebush.deed(ctx, "vfood-ripe-%d" % me, "для деревни: спелые ягоды")
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            d.claim = True
            yield d
    # 7. Round here all picked (08.11 «Брод» №70: the stores empty, roots «в 64 м нет», forage «nothing within 48 m» — each
    # set aside for hours, the village starving one by one while the elder sent three out by hand, «корни 120»,
    # «собирательство 120»): farther — the reeds the village knows within FAR_ROOTS, then the rings round the village
    # FAR_RINGS out, a spot each, the residents spread over the sides; a spot found empty is passed over (foragespots).
    if ctx.used() < 14 and (ctx.has("knife") or ctx.has("scythe")) and roots_ok:
        yield Deed("vfood-roots-far-%d" % me, "для деревни: корни подальше (до %d м)" % FAR_ROOTS,
                   ["roots", "n=12", "r=%d" % FAR_ROOTS], ok=r"dug [1-9]|mowed [1-9]", quiet=True, claim=True,
                   fail=_aside("vfood-roots-far-%d" % me, 1800))
    if ctx.used() < 14:
        spot = far_spot(ctx)
        if spot is not None:
            import foragespots
            x, z, where = spot
            if not foragespots.reachable(ctx.pos(), x, z):
                yield foragespots.approach(x, z, "vfood-forage-go-%d" % me, "для деревни: дойти до места сбора %s" % where)
                return
            yield Deed("vfood-forage-far-%d" % me, "для деревни: собрать съедобное %s" % where,
                       ["forage", "what=all", "x=%d" % x, "z=%d" % z, "r=32", "n=16"], ok=r"foraged \S+ x\d",
                       quiet=True, claim=True, fail=foragespots.failed(x, z, _aside("vfood-forage-far-%d" % me, 60)),
                       done=foragespots.done(x, z))


FAR_ROOTS = 200             # reeds known this far (macros.s_roots' most: the steward's winter stock, e348)
FAR_RINGS = (40, 80, 120, 160)
DIRS8 = ((1, 0, "восток"), (1, 1, "юго-восток"), (0, 1, "юг"), (-1, 1, "юго-запад"), (-1, 0, "запад"),
         (-1, -1, "северо-запад"), (0, -1, "север"), (1, -1, "северо-восток"))


def far_spot(ctx, now=None):
    """(x, z, words) of the nearest spot round the village's centre not found empty lately — the rings FAR_RINGS out, the
    eight sides, this resident's side first (its number round the sides: not all to the same bush); None when all are."""
    import foragespots
    c = None
    try:
        c = ctx.center()
    except Exception:      # noqa: BLE001
        c = None
    if not c:
        p = ctx.pos()
        c = [p[0], p[-1]] if p else None
    if not c:
        return None
    first = int(ctx.id) % len(DIRS8)
    here = ctx.pos() if hasattr(ctx, "pos") else None
    out = None
    for d in FAR_RINGS:
        for i in range(len(DIRS8)):
            dx, dz, side = DIRS8[(first + i) % len(DIRS8)]
            k = d / (2 ** 0.5) if dx and dz else d
            x, z = int(round(c[0] + dx * k)), int(round(c[-1] + dz * k))
            if foragespots.empty(ctx.data, x, z, now):
                continue
            # The order reaches only r + 128 m from the body (e48): a spot within it first; else the first one left, walked to
            if foragespots.reachable(here, x, z):
                return x, z, "в %d м на %s от деревни" % (d, side)
            out = out or (x, z, "в %d м на %s от деревни" % (d, side))
    return out


# ---- the winter: the stock laid in and kept, as players do (02.11 «голод как у игрока ×1», пакет 3) ----

WINTER_SHORT = 5.5          # short of the winter's goal: an evening's work (lifetree IMP «occupation-evening»)
WINTER_BEHIND = 7.1         # behind the calendar by a quarter of the goal or more: above one's occupation (7)
WINTER_IN = 6.0             # in the winter itself, still short
PRESERVE_IMP = 7.1          # food at hand that spoils before it is eaten — salted, into the cold, sealed — first
RAW_MEAT = r"^(redmeat|poultry|bushmeat|fish)-raw$"     # curedmeat.json allowedVariants (fish-raw: a fillet)
WHOLE_FISH = r"^fishraw-"   # the rod's whole fish: filleted with a knife before the barrel (`fillet`, GroundWork.cs)
FAT_RX = r"^fat$"           # raw fat of the hunt (itemtypes/resource/fat.json) — no canSealCrock until rendered
POT_RX = r"^claypot-[a-z]+-fired$"
RENDER_MAX = 6              # a clay pot's servings at most (pot.json maxServingSize): fat rendered at once
CURE_SALT = 2               # salt a piece of meat (recipes/barrel/curedmeat.json: 2 salt + 1 meat, sealed 480 h)
CURE_MAX = 16               # pieces salted in one barrel at once
CELLAR_RX = r"^(vegetable-(?!cooked)[a-z]+|grain-[a-z]+|flour-[a-z]+|mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)[a-z]+(-[a-z]+)*)$"
NOT_STORES = ("pile", "wall", "rack", "moldrack")      # (stocks.NOT_STORES: nothing is stored there)
CELLAR_KEEP = 4             # of them the resident keeps in its bag (a stew's worth); the rest — into the cellar
CELLAR_LOAD = 3             # a shut cellar is opened for this many more than the bag keeps, not for one
CELLAR_FETCH = 8            # this many lying in a basket outside are carried into the cellar
SEAL_RX = r"^(fat-rendered|beeswax)$"     # canSealCrock (itemtypes/resource/fat-rendered.json, beeswax.json)


def winter_weight(b):
    """The weight of the winter's deeds by its goal (foodbudget.winter): 0 when the stock will last the winter."""
    import foodbudget
    w = (b or {}).get("winter")
    if not w or w["short"] < foodbudget.PORTION:
        return 0.0
    if w["inWinter"]:
        return WINTER_IN
    return WINTER_BEHIND if w["expected"] - w["progress"] >= 0.25 else WINTER_SHORT


def spoils_at_hand(b, rx=None):
    """Food of the stock that spoils before it is eaten (foodbudget.winter «lost»), of codes matching rx (any)."""
    import foodbudget
    w = (b or {}).get("winter") or {}
    return sum(x for c, x in w.get("lost") or [] if rx is None or re.search(rx, c)) >= foodbudget.PORTION


def _bag_rows(ctx):
    try:
        return [i for i in (ctx.body() or {}).get("bag") or [] if isinstance(i, dict)]
    except Exception:      # noqa: BLE001
        return []


def filled_crocks(ctx, sealed=None):
    """Crocks with a meal in the bag (State.cs «servings»), sealed or not as asked (None: any)."""
    return [i for i in _bag_rows(ctx) if str(i.get("code") or "").startswith("crock-") and float(i.get("servings") or 0) > 0
            and (sealed is None or bool(i.get("sealed")) == sealed)]


def stored_crocks(ctx, a=None):
    """Crocks with a meal in the place's stores (the census's «food» rows: servings)."""
    a = _area(ctx) if a is None else a
    return sum(int(i.get("n") or 1) for s in a.get("stores") or [] for i in s.get("food") or []
               if str(i.get("code") or "").startswith("crock-") and float(i.get("servings") or 0) > 0)


def _cooked_pot(ctx):
    return [i for i in _bag_rows(ctx) if re.match(r"^claypot-[a-z]+-cooked$", str(i.get("code") or ""))
            and float(i.get("servings") or 0) > 0]


def _area(ctx):
    try:
        import stocks
        return stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
    except Exception:      # noqa: BLE001
        return {}


def _near(ctx, objs):
    pos = ctx.pos()
    return sorted(objs, key=lambda o: _dist(pos, o.get("pos")))


def free_barrel(ctx, a=None):
    """The village's barrel standing empty and open (the census's objects), nearest first — the compost's own (by the
    garden, compost.barrel) last —, or None."""
    a = _area(ctx) if a is None else a
    bs = [o for o in a.get("objects") or [] if str(o.get("block") or "").split(":")[-1] == "barrel" and o.get("pos")
          and not o.get("sealed") and not o.get("contents") and not o.get("liquid")]
    if len(bs) > 1:
        try:
            import compost
            cb = compost.barrel(ctx, a) or {}
        except Exception:      # noqa: BLE001
            cb = {}
        mine = [o for o in bs if list(o["pos"][:3]) != list(cb.get("pos") or [])[:3]]
        bs = _near(ctx, mine) + [o for o in bs if o not in mine]
        return bs[0]
    return next(iter(bs), None)


def cured_barrel(ctx, a=None):
    """A barrel opened by the game with salted meat done in it (BlockEntityBarrel unseals when its recipe is over)."""
    a = _area(ctx) if a is None else a
    bs = [o for o in a.get("objects") or [] if str(o.get("block") or "").split(":")[-1] == "barrel" and o.get("pos")
          and not o.get("sealed") and any(str(c.get("code") or "").endswith("-cured") for c in o.get("contents") or [])]
    return next(iter(_near(ctx, bs)), None)


def _stored(a, rx):
    """{code: n} of the place's stores matching rx (the census)."""
    out = {}
    for s in a.get("stores") or []:
        for c, n in (s.get("items") or {}).items():
            c = c.split(":")[-1]
            if re.search(rx, c) and int(n or 0) > 0:
                out[c] = out.get(c, 0) + int(n)
    return out


def _room_box(ctx):
    """(x0, x1, z0, z1, y) — the cellar's room (its corner cells' box, the middles in it too), or None."""
    try:
        cel = ctx.done("cellar")
        inside = [[int(v) for v in c[:3]] for c in (cel or {}).get("inside") or [] if isinstance(c, list) and len(c) >= 3]
    except Exception:      # noqa: BLE001
        return None
    if not inside:
        return None
    return (min(c[0] for c in inside), max(c[0] for c in inside), min(c[2] for c in inside), max(c[2] for c in inside), inside[0][1])


def cellar_room(ctx, a=None):
    """(free places in the cellar's stores by the census, {code: n} of cellar food lying outside the cellar): no lined
    cellar — (0, {})."""
    import cellartree
    import foodbudget
    if not cellartree.lined(ctx) or cellartree.walled(ctx):
        return 0, {}                        # (walled off, e63: nothing is carried to a lid that cannot be reached)
    a = _area(ctx) if a is None else a
    cells = foodbudget._cellar_cells(ctx)
    room = _room_box(ctx)
    free, out = 0, {}
    for s in a.get("stores") or []:
        pos = tuple(int(v) for v in (s.get("pos") or [])[:3])
        # A vessel inside the cellar's room is in the cellar, written on the board or not (15.11 e127 «Проба»: the vessel at
        # 48757 110 60716 stood in the room's west middle, not yet a board store — its grain, parsnips and turnips were
        # carried «from the basket into the cellar» 32 at a time into the vessel next to it, ×5 each, take and put back)
        if pos in cells or (room and room[0] <= pos[0] <= room[1] and room[2] <= pos[2] <= room[3] and pos[1] == room[4]):
            # A pile on the cellar's floor, a thing leaning on its wall, a rack: «free places» that hold no vegetable (20.11
            # «Проба» e259: a bowl lying at 48758 110 60717, 3 «free» of 4 — the cellar's every vessel full, yet this said
            # «room», the deed «в погреб» put the parsnips into the nearest basket (macros.cellar_for_food found no vessel
            # with room), the deed «из корзины в погреб» took them out again, 13 times)
            if s.get("kind") not in NOT_STORES:
                free += int(s.get("free") or 0)
            continue
        for c, n in (s.get("items") or {}).items():
            c = c.split(":")[-1]
            if re.search(CELLAR_RX, c) and int(n or 0) > 0:
                out[c] = out.get(c, 0) + int(n)
    return free, out


def cellar_load_ok(ctx, n, room):
    """Whether n of the bag's food are worth the walk down now: an open cellar — any; a shut one — its lid is two blocks into
    the bag (macros.sealed) and a dig and a re-set each time: two free places and a load of CELLAR_LOAD, not one grain."""
    import cellartree
    if cellartree._cel(ctx).get("state") != "sealed":
        return True
    return bool(room) and n >= CELLAR_LOAD


def winter_deeds(ctx, rt, b):
    """(importance, Deed) of the winter's stock for this resident now (З1–З5 of the module's words), the deeds at hand
    first."""
    import routine
    Deed = routine.Deed
    me = ctx.id
    base = winter_weight(b)
    a = _area(ctx)
    room = ctx.used() < 14
    # З1. Meat salted in a barrel (a year's keeping instead of two days): what spoils of it says how soon.
    meat_w = PRESERVE_IMP if spoils_at_hand(b, RAW_MEAT + "|" + WHOLE_FISH) else base
    done_b = cured_barrel(ctx, a)
    if done_b is not None and room:
        p = done_b["pos"]
        yield max(base, WINTER_SHORT), Deed("vfood-cured-%d" % me, "солонина готова: достать из бочки",
                                            ["barrel", "pos=%d,%d,%d" % tuple(p[:3]), "take=true"], ok=r"took [1-9]",
                                            quiet=True, claim=True, fail=_aside("vfood-cured-%d" % me, 1800))
    if meat_w > 0:
        meat, k = ctx.best(RAW_MEAT)
        salt = ctx.count(r"^salt$")
        bar = free_barrel(ctx, a)
        stored_salt = sum(_stored(a, r"^salt$").values())
        if not k and ctx.count(WHOLE_FISH) and bar is not None and salt + stored_salt >= CURE_SALT and ctx.has("knife"):
            # A whole fish goes into no barrel (curedmeat.json takes «fish-raw», the fillet): cut first, as a player.
            yield meat_w, Deed("vfood-fillet-%d" % me, "разделать рыбу ножом: засолить на зиму", ["fillet"],
                               ok=r"worked [1-9]", quiet=True, claim=True, fail=_aside("vfood-fillet-%d" % me, 3600))
        if meat and k and bar is not None:
            m = min(k, salt // CURE_SALT, CURE_MAX)
            if m >= 1:
                p = bar["pos"]
                yield meat_w, Deed("vfood-salt-%d" % me, "засолить мясо на зиму: %s ×%d и соль ×%d в бочку" % (
                    meat, m, CURE_SALT * m), ["barrel", "pos=%d,%d,%d" % tuple(p[:3]),
                                              "put==salt:%d,=%s:%d" % (CURE_SALT * m, meat, m), "seal=true"],
                    ok=r"\bsealed\b", quiet=True, claim=True, fail=_aside("vfood-salt-%d" % me, 3600))
            elif stored_salt >= CURE_SALT and room:
                n = min(stored_salt, CURE_SALT * min(k, CURE_MAX)) - salt
                if n > 0:
                    yield meat_w, Deed("vfood-saltget-%d" % me, "взять соль со склада: засолить мясо", ["restock", "salt",
                                                                                                    "n=%d" % n],
                                       ok=r"took [1-9]", quiet=True, claim=True, fail=_aside("vfood-saltget-%d" % me, 3600))
        elif bar is not None and room and salt + stored_salt >= 2 * CURE_SALT:
            raw = _stored(a, RAW_MEAT)
            if raw:
                code, n = max(raw.items(), key=lambda kv: kv[1])
                n = min(n, CURE_MAX, (salt + stored_salt) // CURE_SALT)
                if n >= 2:
                    yield meat_w, Deed("vfood-meatget-%d" % me, "взять сырое мясо со склада: засолить", ["restock", code,
                                                                                                    "n=%d" % n],
                                       ok=r"took [1-9]", quiet=True, claim=True, fail=_aside("vfood-meatget-%d" % me, 3600))
    # З2. Vegetables, grain, mushrooms into the cellar's vessels (putaway puts food into the cellar first, macros
    # cellar_for_food): from the bag, then from the baskets outside.
    free, outside = cellar_room(ctx, a)
    if free > 0:
        veg_w = max(PRESERVE_IMP if spoils_at_hand(b, r"^(vegetable|grain|flour|mushroom)-") else base, WINTER_SHORT)
        code, k = ctx.best(CELLAR_RX)
        # A shut cellar's lid is two blocks into the bag (macros.sealed: not with fewer places free) and a walk each time:
        # not for a grain or two (13.11 «Проба» e63: «в погреб: grain-rice ×1» ×4, «сумка полна: крышку погреба не снимаю»)
        if code and k > CELLAR_KEEP and cellar_load_ok(ctx, k - CELLAR_KEEP, room):
            yield veg_w, Deed("vfood-cellar-%d" % me, "в погреб: %s ×%d — там лежит дольше" % (code, k - CELLAR_KEEP),
                              ["putaway", code, "n=%d" % (k - CELLAR_KEEP)], ok=r"put [1-9]", quiet=True, claim=True,
                              fail=_aside("vfood-cellar-%d" % me, 1800))
        elif outside and room:
            code, n = max(outside.items(), key=lambda kv: kv[1])
            if n >= CELLAR_FETCH:
                yield veg_w, Deed("vfood-tocellar-%d" % me, "перенести %s из корзины в погреб" % code,
                                  ["restock", code, "n=%d" % min(n, 32)],
                                  ok=r"took [1-9]", quiet=True, claim=True, fail=_aside("vfood-tocellar-%d" % me, 3600),
                                  done=lambda r, c, msg: routine.took_note(r, msg))
    # З3. The meal of a pot into crocks, crocks sealed with rendered fat or beeswax.
    if _cooked_pot(ctx) and ctx.count(r"^crock-[a-z]+-fired$") > len(filled_crocks(ctx)):
        yield max(base, WINTER_SHORT), Deed("vfood-crock-%d" % me, "разложить блюдо из котелка по крынкам на зиму",
                                            ["crock", "fill"], ok=r"filled [1-9]", quiet=True, claim=True,
                                            fail=_aside("vfood-crock-%d" % me, 1800))
    to_seal = filled_crocks(ctx, sealed=False) or (_cooked_pot(ctx) and ctx.count(r"^crock-[a-z]+-fired$"))
    if filled_crocks(ctx, sealed=False) and ctx.count(SEAL_RX):
        yield max(base, PRESERVE_IMP), Deed("vfood-seal-%d" % me, "запечатать крынки жиром или воском",
                                            ["crock", "seal"], ok=r"sealed [1-9]", quiet=True, claim=True,
                                            fail=_aside("vfood-seal-%d" % me, 1800))
    elif to_seal and not ctx.count(SEAL_RX):
        # Nothing to seal with: raw fat rendered in a pot over the fire (recipes/cooking/oil.json «rendered fat»:
        # 1 fat → 1 fat-rendered), as a player renders it; the raw fat from the store when the bag has none.
        fat = ctx.count(FAT_RX)
        if fat and ctx.count(POT_RX):
            k = min(fat, RENDER_MAX)
            yield max(base, PRESERVE_IMP), Deed("vfood-render-%d" % me, "вытопить жир в котелке: запечатать крынки",
                                                ["meal", 'slots=["fat"]', "servings=%d" % k, "bowls=false"],
                                                ok=r"into fat-rendered", quiet=True, claim=True,
                                                fail=_aside("vfood-render-%d" % me, 3600))
        elif not fat and room and sum(_stored(a, FAT_RX).values()):
            n = min(RENDER_MAX, sum(_stored(a, FAT_RX).values()))
            yield max(base, PRESERVE_IMP), Deed("vfood-fatget-%d" % me, "взять жир со склада: вытопить для крынок",
                                                ["restock", "fat", "n=%d" % n], ok=r"took [1-9]", quiet=True, claim=True,
                                                fail=_aside("vfood-fatget-%d" % me, 3600))
    # The sealed crocks into the cellar's store (macros crockstore: the seal dug out and put back).
    if filled_crocks(ctx, sealed=True) and free > 0:
        yield max(base, WINTER_SHORT), Deed("vfood-crockstore-%d" % me, "запечатанные крынки — в погреб",
                                            ["crockstore"], ok=r"stored [1-9]", quiet=True, claim=True,
                                            fail=_aside("vfood-crockstore-%d" % me, 3600))
    if base <= 0:
        return
    # З4. No cellar yet (or not shut with its vessels): the tree «сосуд в погребе» (cellartree), one leaf at a time.
    try:
        import cellartree
        import skilltree
        if cellartree._have_in(ctx) < 1:
            d = next(iter(skilltree.run(ctx, rt, "сосуд в погребе", 1)), None)
            if d is not None:
                yield base, d
    except Exception:      # noqa: BLE001 — the trees not there: no cellar from here
        pass
    # З5. The garden (sow, tend, gather — its own season's checks) and the livestock (пакет 4, livestock.food_deeds).
    if ctx.has("hoe"):
        try:
            d = next(iter(routine.garden(ctx, rt, ctx.stage())), None)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            yield base, d
    try:
        import livestock
        gen = getattr(livestock, "food_deeds", None)
        d = next(iter(gen(ctx, rt)), None) if gen else None
    except Exception:      # noqa: BLE001 — no livestock module yet
        d = None
    if d is not None:
        yield base, d


def line(ctx):
    """The village's food in one line for a look (the panel, the checker): days a resident and the weight now."""
    b = budget(ctx)
    return "еда деревни: %.1f дн. на жителя — важность %.1f" % (b["days"], importance(b["days"]))


def _dist(a, b):
    return geom.flat_or(a, b)
