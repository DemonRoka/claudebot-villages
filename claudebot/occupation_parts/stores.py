"""Part of occupation.py (stage Д4, 28.11): the boxes and stores room, apiary, livestock, cooking, supper, board, rest, fire, walk.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind


BOX_TOPS = 24               # cattail or papyrus tops a reed basket store takes (recipes/grid/stationarybasket.json)
BOX_CELLS = [(2, 0), (0, 2), (-2, 0), (0, -2), (2, 2), (-2, 2), (2, -2), (-2, -2), (3, 0), (0, 3)]
BOX_ROOM_MIN = 4            # free places in the village's stores (census) under this: they are full, one more is woven
BOX_FULL_FRESH = 1800       # a storeall's «места нет» (village.mark_full) this recent, and no store set since: full


def _room_unknown(a):
    """Words only (storeknow's view; the census has no `known`): a closed store here was never looked into, so the free
    places are not known. Not 0: the idle menu told a newcomer «мест почти нет» and to make a new store. Not the
    census's number either: how full a closed store is, is seen from inside only."""
    import stocks
    return any(s.get("known") is False for s in (a or {}).get("stores") or [] if s.get("kind") not in stocks.NOT_STORES)


def stores_room(ctx):
    """(free places of the place's stores by the census or None, why they count as full or None)."""
    free = None
    view = getattr(ctx, "view", None) or getattr(ctx, "v", None) or {}
    try:
        import stocks
        cen = stocks.census(ctx.data)
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id))
        if a and not _room_unknown(a) and time.time() - float(cen.get("ts") or 0) <= 3 * stocks.STALE:
            free = stocks.room(a, ctx.data)[0]
            seen = {tuple(int(v) for v in (s.get("pos") or [])[:3]) for s in a.get("stores") or []}
            for s in view.get("stores") or []:      # set after the census looked: empty yet
                if s.get("pos") and tuple(int(v) for v in s["pos"][:3]) not in seen and time.time() - float(s.get("at") or 0) < 3600 \
                        and s.get("kind") != "storagevessel":           # (a vessel is kept for food: stocks.food_room)
                    free += 8
    except Exception:      # noqa: BLE001
        free = None
    if free is not None and free < BOX_ROOM_MIN:
        return free, "мест почти нет"       # (22.11: the body counts; the agent is not told the census's numbers)
    full = view.get("storesFull") or {}
    newest = max([float(s.get("at") or 0) for s in view.get("stores") or []] + [0])
    # A census after the «места нет» that sees plenty of room outweighs it (14.11: the flag held «full» for half an hour
    # with places free — something was taken out, a store emptied)
    looked = 0.0
    try:
        looked = float(stocks.census(ctx.data).get("ts") or 0)
    except Exception:      # noqa: BLE001
        pass
    if free is not None and free >= 2 * BOX_ROOM_MIN and looked > float(full.get("at") or 0):
        return free, None
    if full and time.time() - float(full.get("at") or 0) < BOX_FULL_FRESH and newest < float(full.get("at") or 0):
        return free, "у %s storeall: места нет для %s" % (full.get("by") or "соседа", ", ".join(full.get("what") or [])[:60])
    return free, None


GROW_AHEAD = 12             # free places outside the vessels (baskets, chests) under this: a new store is made ahead
GROW_TOTAL = 32             # ... a vessel then only while all the places that take anything (its spare too) are under this
GROW_SETTLE = 900           # a store set in the village this lately: the growth ahead is done till the census sees it


def room_outside_vessels(ctx):
    """Free places of the place's baskets, chests and trunks by the census — not the vessels (the food's: the body puts
    nothing else there unless told the very vessel), nor a crate (one kind each), nor the cellar's — with 8 for one set
    since the census looked; None when the census does not know."""
    view = getattr(ctx, "view", None) or getattr(ctx, "v", None) or {}
    try:
        import stocks
        cen = stocks.census(ctx.data)
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id))
        if not a or _room_unknown(a) or time.time() - float(cen.get("ts") or 0) > 3 * stocks.STALE:
            return None
        metas = stocks.cellars(ctx.data)
        free = 0
        for s in a.get("stores") or []:
            if s.get("kind") in stocks.NOT_STORES or s.get("kind") in ("crate", "storagevessel"):
                continue
            if metas and s.get("pos") and stocks.cellar_of(s["pos"], metas=metas):
                continue
            free += int(s.get("free") or 0)
        seen = {tuple(int(v) for v in (s.get("pos") or [])[:3]) for s in a.get("stores") or []}
        for s in view.get("stores") or []:
            if s.get("pos") and tuple(int(v) for v in s["pos"][:3]) not in seen and time.time() - float(s.get("at") or 0) < 3600 \
                    and s.get("kind") not in ("storagevessel", "crate"):
                free += 8
        return free
    except Exception:      # noqa: BLE001
        return None


def stores_grow(ctx, rt=None):
    """(free places, why the village makes a new store now or None): full (stores_room), or — ahead of need — the places
    outside the vessels under GROW_AHEAD, a vessel only while every place that takes anything is under GROW_TOTAL.
    15.11 «Проба» e139: Зарево's baskets 6 free, valundragm's none, the vessels' spare 21 and 18 counted as room — «короб»
    ended at once «у деревни уже есть хранилище, свободно мест: 33» (Гостомысл), «…: 4» (Ульяна), while the bodies put
    nothing but food into a vessel («the only room is in the food vessel», Путята) and the bags stood at 88–95 %, with 337
    clay, 5 raw vessels (Зарево) and two crates, a fired vessel, 38 reed tops (валундрагм) lying in the stores."""
    free, why = stores_room(ctx)
    if why:
        return free, why
    # A store set in the village lately is that growth (the census may not have looked at it yet — its 8 counted, a
    # chest's 16 or a vessel's not): no second one ahead before it is seen
    view = getattr(ctx, "view", None) or getattr(ctx, "v", None) or {}
    if any(time.time() - float(s.get("at") or 0) < GROW_SETTLE for s in view.get("stores") or []):
        return free, None
    other = room_outside_vessels(ctx)
    if other is None or other >= GROW_AHEAD:
        return free, None
    if free is not None and free >= GROW_TOTAL and not stored_box(ctx) and box_way(ctx, rt) == "vessel":
        return free, None           # a vessel more is only the food's room more: enough of it
    return free, "мест вне сосудов мало (сосуды — под еду) — новое хранилище заранее"


# A store ready-made lying in a store, the first that takes anything first (storeput.KINDS; a vessel: the tree «сосуд»)
STORED_BOX = (r"^(chest|trunk)-", r"^stationarybasket", r"^crate$")


def _store_items(ctx):
    """{code: count} of the place's stores by the census (not the cellar's), {} when unknown."""
    try:
        import stocks
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
        metas = stocks.cellars(ctx.data)
    except Exception:      # noqa: BLE001
        return {}
    out = {}
    for s in a.get("stores") or []:
        if metas and s.get("pos") and stocks.cellar_of(s["pos"], metas=metas):
            continue
        for k, v in (s.get("items") or {}).items():
            k = str(k).split(":")[-1]
            out[k] = out.get(k, 0) + int(v or 0)
    return out


def stored_box(ctx):
    """The code of a store ready-made (a chest, a basket, a crate) lying in the village's stores, else None."""
    items = _store_items(ctx)
    for rx in STORED_BOX:
        for k in sorted(items):
            if items[k] > 0 and re.match(rx, k):
                return k
    return None


def _stored_box_deed(ctx, rt):
    """A deed taking a store ready-made out of the village's stores (set by the store on the next look, storeput.deeds),
    or the reed tops for a box the stores hold with the bag's (15.11 «Проба» валундрагм: two crates in a crate by the
    cellar, 38 tops in the baskets — «уже есть хранилище»); None."""
    r = _routine()
    code = stored_box(ctx)
    if code:
        d = r.store_exact(ctx, code, 1)
        if d is not None:
            return d
    have = ctx.count(r"^(cattailtops|papyrustops)$")
    if have < BOX_TOPS:
        items = _store_items(ctx)
        for code in ("cattailtops", "papyrustops"):
            if have + items.get(code, 0) >= BOX_TOPS:
                d = r.store_exact(ctx, code, BOX_TOPS - have)
                if d is not None:
                    return d
    return None


def food_room(ctx):
    """Free places for food in the place's vessels by the census (a vessel set since and not looked at yet: its 12), 0 when
    unknown — the stores «full» for logs may still take food there (27.10 Железный Брод: «склады полны» kept the food in
    every bag)."""
    view = getattr(ctx, "view", None) or getattr(ctx, "v", None) or {}
    try:
        import stocks
        cen = stocks.census(ctx.data)
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id))
        if not a or time.time() - float(cen.get("ts") or 0) > 3 * stocks.STALE:
            return 0
        free = stocks.food_room(a)[0]
        seen = {tuple(int(v) for v in (s.get("pos") or [])[:3]) for s in a.get("stores") or []}
        for s in view.get("stores") or []:
            if s.get("kind") == "storagevessel" and s.get("pos") and tuple(int(v) for v in s["pos"][:3]) not in seen \
                    and time.time() - float(s.get("at") or 0) < 3600:
                free += 12
        return free
    except Exception:      # noqa: BLE001
        return 0


def d_box(ctx, rt, occ):
    """A common store by the village's fire (21.10: «общий запас у костра» — the lab's meat was lost with every
    death, each bag its own): a reed basket store woven of 24 tops (the stone age has no planks for a chest), set by the
    centre and written on the board as the village's store; what goes into it is the residents' own choice
    (`putaway`, `storeall`; taking — `restock`, `getfood`)."""
    import village
    r = _routine()
    c = ctx.center()
    if not c:
        raise Cannot("короб ставят в своей деревне у её огня — деревни нет")
    stores = ctx.view.get("stores") or []
    room = stores_grow(ctx, rt)        # full, or ahead of need: few places outside the vessels (e139)
    if stores and not room[1]:
        mine = [s for s in stores if s.get("bot") == getattr(ctx, "id", None) and time.time() - float(s.get("at") or 0) < 900]
        if mine:
            raise Finished("поставил(а) хранилище у %d %d %d — склад %s на доске" % (*mine[-1]["pos"][:3], mine[-1]["id"]))
        s = stores[0]
        raise Cannot("у деревни уже есть хранилище (%s у %d %d %d)%s: класть — putaway <что> или storeall, брать — restock, getfood"
                     % (s.get("holds") or s.get("kind") or "склад", *s["pos"][:3],
                        ", место в хранилищах ещё есть" if room[0] is not None else ""))
    # One more when they are full (25.10 Железный Брод: eight residents on one basket of 8 places, its free 0, storeall
    # «места нет для: …»): by the store there is, the same way; a chest carried goes instead of a basket.
    # A fired vessel carried goes too (26.10 Железный Брод №7: two in Тихомир's and Забава's bags, «place» was the admin's;
    # the village keeps it for food — storeput.py). A basket that takes anything is woven before it when the tops are in the bag
    # (Забава's bag of coal, logs and molds: a vessel set gave them no place).
    import storeput
    got = storeput.carried(ctx)
    if got and (got[2] != "storagevessel" or ctx.count(r"^(cattailtops|papyrustops)$") < BOX_TOPS):
        yield from storeput.deeds(ctx, rt, room[1] or "")
        return
    if ctx.count(r"^(cattailtops|papyrustops)$") >= BOX_TOPS:
        yield _deed("box-make", "сплести короб-хранилище из рогоза", ["craft", "what=stationarybasket", "n=1"], ok=r"crafted [1-9]")
        return
    # One ready-made in the stores (a chest, a basket, a crate), or the reed tops for one: taken out first, as a player
    # takes the chest he keeps to set it (not for the bag's room: a box carried frees no place)
    if not (occ or {}).get("room"):
        d = _stored_box_deed(ctx, rt)
        if d is not None:
            yield d
            return
    # 14.11: «все сундуки заняты — самостоятельно расширять склады: сундуки в зоне склада, лепка горшков
    # (кувшины-хранилища)…» — the store the village has the makings of: a chest of planks and nails, a crate of planks
    # with a saw, a clay vessel (formed, fired in a pit kiln, set by the store), else the reed box as before.
    way = box_way(ctx, rt)
    if (occ or {}).get("room") and way not in ("chest", "crate"):
        # The tree «место в сумке» (crafttrees._room_box_step) makes room with what the bag holds: a chest or a crate
        # crafted frees a slot; a vessel is no room now (and its tree, the bag full, would come back here)
        return
    if way in ("chest", "crate", "vessel") and not (occ or {}).get("room") and not storeput.has_cell(ctx, way == "vessel"):
        # Made for the store only when it has somewhere to stand (23.11 «Проба» e271: Василиса's chest made, «поставить
        # некуда», carried about in her bag)
        raise Cannot("новое хранилище ставить некуда: у склада и в десяти шагах от него нет свободной ровной клетки "
                     "(вокруг склады, огонь, постройки, грядки) — сперва место: перенести склад (`переставить`) или "
                     "освободить клетку")
    _box_mark(rt, occ, way)
    if way == "chest":
        yield from _box_chest(ctx, rt)
        return
    if way == "crate":
        yield from _box_crate(ctx, rt)
        return
    if way == "vessel":
        yield from _box_vessel(ctx, rt)
        return
    if way != "reeds":
        other = _box_by_others(ctx)
        if other:
            raise Cannot("новое хранилище уже делает %s (сундук или ящик) — второе из тех же досок не нужно" % other)
        raise Cannot(BOX_NONE if ctx.has("knife") or ctx.has("scythe") else
                     "рогоз на короб режут ножом (нужно %d верхушек рогоза или папируса) — ножа нет: tool knife; "
                     "или сундук — 8 досок и гвозди, ящик — 16 досок и пила, сосуд — 36 глины и ямная печь" % BOX_TOPS)
    if not (ctx.has("knife") or ctx.has("scythe")):
        raise Cannot("рогоз на короб режут ножом (нужно %d верхушек рогоза или папируса) — ножа нет: tool knife" % BOX_TOPS)
    if r.bag_no_room(ctx):
        # The bag full: a cut of tops brings none (26.11 «Проба» e2: Яким's «tops +0 (my bag is full)» ×36). As a player:
        # room first — what the bag can do without to a store, else the stackable things onto the yard; nothing to free —
        # the box waits with the words.
        room = None
        try:
            import bagtidy
            room = bagtidy.unload_deed(ctx, rt, keep=[r"^(cattailtops|papyrustops)$"])
        except Exception:      # noqa: BLE001
            room = None
        if room is None:
            try:
                import yard
                room = yard.put_deed(ctx, rt)
            except Exception:      # noqa: BLE001
                room = None
        if room is None:
            raise Cannot("сумка полна — верхушки рогоза на короб класть некуда, а выложить нечего: всё в сумке нужно делам")
        yield room
        return
    d = r.reed_tops_deed(ctx, rt, "нарезать рогоза на короб")
    yield d if d is not None else _box_reeds_look(ctx)


BOX_REEDS_FLAG = "box-reeds-look"
BOX_REEDS_LOOK = 1800       # no reed tops found round about: not looked for again so soon (the scouting's finds next)
BOX_REEDS_R = 64            # how far round the body the look goes (macros.s_tops: stems with tops it sees)


def _box_reeds_look(ctx):
    """Reed tops for the box where none is known: the stems with tops nearest round the body (`roots tops=true`, the
    look of macros.s_tops), cut; the patch cut at written on the board as a find of cattails (the routine's
    reed_tops_deed and the neighbours go there next). None round: not looked for again for BOX_REEDS_LOOK."""
    import village

    def found(r2, c2, msg):
        m = re.search(r"верхушки рогоза у (-?\d+) (-?\d+) (-?\d+)", msg or "")
        if m and c2 is not None and getattr(c2, "vid", None) is not None:
            try:
                village.add_finds(c2.data, c2.vid, [("cattails", [int(m.group(i)) for i in (1, 2, 3)])], c2.name(c2.id))
            except Exception:      # noqa: BLE001
                pass

    def none(r2, c2, msg):
        found(r2, c2, msg)
        _routine().reeds_bag_full(r2, msg)
        if r2 is not None and not re.search(r"mowed [1-9]", msg or ""):
            r2.set_flag(BOX_REEDS_FLAG, time.time() + BOX_REEDS_LOOK)
    return _deed("box-reeds", "поискать рогоз вокруг и нарезать верхушек на короб",
                 ["roots", "tops=true", "n=%d" % BOX_TOPS, "r=%d" % BOX_REEDS_R], ok=_routine().REED_TOPS_OK, done=found, fail=none)


CHEST_PLANKS = 8            # recipes/grid/chest.json: 8 planks round a metal nails-and-strips
CRATE_PLANKS = 16           # recipes/grid/crate.json: 8 × 2 planks, a saw as the tool
BOX_NONE = ("склады полны, а нового хранилища сделать не из чего: сундук — 8 досок и гвозди с полосами "
            "(metalnailsandstrips), ящик — 16 досок и пила, сосуд — 36 глины и ямная печь, короб — 24 верхушки рогоза "
            "(нож): добудь что-то из этого или попроси соседей")


def _village_has(ctx, rx):
    """The bag's and the village's stores' (by the census; unknown — none) count of things matching rx."""
    try:
        stored = _routine().stored(ctx, rx) or 0
    except Exception:      # noqa: BLE001
        stored = 0
    return ctx.count(rx) + int(stored)


def box_way(ctx, rt=None):
    """Which new store the village makes now (d_box), by what it has: «vessel» — one begun (raw in the bag, in a kiln of
    its own); «chest» — 8 planks and nails at hand or in the stores; «crate» — 16 planks and a saw; «vessel» — a fired or a
    raw one in a store; «reeds» — a knife and a reed patch known (no kiln, fuel nor dry sky — before the clay, e8);
    «vessel» — 36 clay; «reeds» — a look round for reeds; «vessel» — the tree «сосуд» has a way from here (clay dug with a
    shovel); None — nothing to make one of."""
    import cellartree
    try:
        import crafttrees
        begun = crafttrees.in_kilns(ctx, r"^storagevessel-")
    except Exception:      # noqa: BLE001
        begun = 0
    if ctx.count(cellartree.VESSEL_RAW) or begun:
        return "vessel"
    # (the planks its own begun building holds are not the box's; one chest or crate a time for the village: a neighbour
    # at one already — not a second of the same planks)
    planks = _village_has(ctx, r"^plank-") - _planks_held(ctx)
    mine = _box_by_others(ctx)
    if planks >= CHEST_PLANKS and _village_has(ctx, r"^metalnailsandstrips-") >= 1 and not mine:
        return "chest"
    if planks >= CRATE_PLANKS and _village_has(ctx, r"^saw-") >= 1 and not mine:
        return "crate"
    # (a raw one lying in the stores is a vessel begun too: the tree «сосуд» takes it out and fires it — 16.11 «Проба»)
    if _village_has(ctx, cellartree.VESSEL_FIRED) or _village_has(ctx, cellartree.VESSEL_RAW):
        return "vessel"
    look = rt if rt is not None else getattr(ctx, "rt", None)
    knife = ctx.has("knife") or ctx.has("scythe")
    # Reeds known and a knife: the basket before a vessel of clay (26.11 «Проба» e8: Тёплый Брод's 175 clay chose «vessel»
    # — to form it, then fire it in a pit kiln with sticks and firewood, in a tropical rain — «короб» failed ×4 in 15 min
    # on «сосуд на склад: …», four reed patches on the board and a knife in every bag; a basket wants a knife and the tops)
    if knife and look is not None and _reeds_known(ctx, look):
        return "reeds"
    if _village_has(ctx, _routine().clay_ok(ctx)) >= cellartree.VESSEL_CLAY:
        return "vessel"
    if knife and look is not None:
        if _routine().reed_tops_deed(ctx, look, "короб") is not None:
            return "reeds"
        # No patch on the board: a look round for reed tops itself, as a player with a knife goes to the water he sees
        # (24.11 «Тест-100» e15: nine new villages, no find on any board — the scouting's words lost — and «короб» ended
        # «не из чего» all night, coopersreed 22 m from a resident; BOX_REEDS_LOOK — not again soon after none was found).
        if float(look.flag(BOX_REEDS_FLAG, 0) or 0) <= time.time():
            return "reeds"
    try:
        import skilltree
        if skilltree.ready(ctx, "сосуд", 1, look).get("leaf"):
            return "vessel"
    except Exception:      # noqa: BLE001
        pass
    return None


def _reeds_known(ctx, rt):
    """A reed patch on the village's board not found cut out or out of reach lately (routine.reed_tops_deed's record) — the
    bag's room aside: a full bag makes room first (d_box)."""
    now = time.time()
    blocked = [p for p in (rt.flag("reed-patches", []) or []) if float(p.get("until") or 0) > now]
    for f in ((getattr(ctx, "view", None) or {}).get("finds") or {}).get("cattails") or []:
        pos = f.get("pos") if isinstance(f, dict) else None
        if pos and not any(math.dist([pos[0], pos[-1]], p["at"]) <= 12 for p in blocked):
            return True
    return False


def _planks_held(ctx):
    """Planks of the bag the resident's own begun building still takes (build_holds)."""
    try:
        codes = sorted({c for c, _n in ctx.bag() if str(c).startswith("plank-")})
    except Exception:      # noqa: BLE001 — no bag to read: nothing held
        return 0
    if not codes:
        return 0
    try:
        return sum(int(v or 0) for v in build_holds(ctx.data, ctx.id, codes, ctx).values())
    except Exception:      # noqa: BLE001
        return 0


def _box_by_others(ctx):
    """The name of a neighbour whose «короб» makes a chest or a crate now, else None."""
    try:
        others = [r for r in ctx.residents() if int(r) != int(ctx.id)]
    except Exception:      # noqa: BLE001
        return None
    for r in others:
        try:
            o = load(ctx.data, r)
        except Exception:      # noqa: BLE001
            continue
        if running(o) and o.get("what") == "короб" and (o.get("detail") or {}).get("box") in ("chest", "crate") \
                and time.time() < float(o.get("until") or 0) + 60:
            try:
                return ctx.name(r)
            except Exception:      # noqa: BLE001
                return str(r)
    return None


def _box_mark(rt, occ, way):
    """The way on the occupation (detail «box»): goal_holds keeps the vessel's clay and the raw vessel then."""
    stamp = (occ or {}).get("started")
    if rt is None or stamp is None or ((occ.get("detail") or {}).get("box") == way):
        return
    try:
        update(rt.data, rt.id, lambda o: o.setdefault("detail", {}).__setitem__("box", way)
               if running(o) and o.get("started") == stamp else False)
        occ.setdefault("detail", {})["box"] = way
    except Exception:      # noqa: BLE001
        pass


def _box_take(ctx, rx, item, want):
    """A deed taking what the bag is short of (want of rx) from the village's stores, or None."""
    k = want - ctx.count(rx)
    return _routine().from_store(ctx, item, k) if k > 0 else None


def _box_chest(ctx, rt):
    held = _planks_held(ctx)
    if ctx.count(r"^plank-") - held < CHEST_PLANKS or not ctx.count(r"^metalnailsandstrips-"):
        d = _box_take(ctx, r"^plank-", "plank", CHEST_PLANKS + held) or _box_take(ctx, r"^metalnailsandstrips-", "metalnailsandstrips", 1)
        if d is None:
            raise Cannot("на сундук нужно %d досок и гвозди с полосами — со склада не взять (сумка полна или склад их не "
                         "отдаёт)" % CHEST_PLANKS)
        yield d
        return
    yield _deed("box-chest", "сделать сундук для склада деревни (склады полны)", ["craft", "what=chest", "n=1"],
                ok=r"crafted [1-9]", night=True)


def _box_crate(ctx, rt):
    if not ctx.has("saw"):
        d = _routine().store_tool(ctx, "saw")
        if d is None:
            raise Cannot("на ящик нужна пила — со склада не взять")
        yield d
        return
    held = _planks_held(ctx)
    if ctx.count(r"^plank-") - held < CRATE_PLANKS:
        d = _box_take(ctx, r"^plank-", "plank", CRATE_PLANKS + held)
        if d is None:
            raise Cannot("на ящик нужно %d досок — со склада не взять" % CRATE_PLANKS)
        yield d
        return
    yield _deed("box-crate", "сделать ящик для склада деревни (склады полны)", ["craft", "what=crate", "n=1"],
                ok=r"crafted [1-9]", night=True)


def _box_vessel(ctx, rt):
    """The tree «сосуд» (cellartree): from a store, out of its own kiln, else formed of 36 clay and fired in a pit kiln
    (`kiln fuel=firewood what=storagevessel`) — the fired one in the bag is set by the store on the next look
    (storeput.deeds above)."""
    import skilltree
    any_ = False
    for d in skilltree.run(ctx, rt, "сосуд", 1):
        any_ = True
        yield d
    if not any_:
        p = skilltree.ready(ctx, "сосуд", 1, rt)
        raise Cannot("сосуд на склад: " + p["words"])


SKEP_TOPS = 16              # a skep: 8 places of 2 cattail or papyrus tops, and 2 clay (recipes/grid/skep.json)
SKEP_RX = r"^skep-(reed|papyrus)-empty-"
SKEP_CELLS = [(1, 0), (0, 1), (-1, 0), (0, -1), (2, 0), (0, 2), (-2, 0), (0, -2), (1, 1), (-1, -1)]
HIVE_LOOK = 64              # the wild hive looked for this far
SKEPS_BY = 2                # skeps by one wild hive at most: each is a hive more that the flowers round must feed
HIVE_BELOW, HIVE_ABOVE = 7, 4      # a hive looks for an empty skep this far under and over it (BlockEntityBeehive's scan)
HIVE_LINE = re.compile(r"^\s*(-?\d+) (-?\d+) (-?\d+) (\S+)", re.M)


def _found(msg):
    """The mod's find answer: [(x, y, z, code)]."""
    return [(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)) for m in HIVE_LINE.finditer(msg or "")]


def d_apiary(ctx, rt, occ):
    """Bees kept as a player keeps them (e349: a wild hive gives its 3 combs once; honeycomb is 300 of satiety and does
    not spoil): a skep full of comb in sight harvested first (honey wild=no); else a skep woven of 16 reed tops and 2 clay
    and set by the wild hive in sight — the hive's bees swarm into an empty skep within 8 blocks round it in some days,
    the sooner the more flowers there are round the hive (more than 3 a hive: BlockEntityBeehive); a populated skep fills
    with comb in some warm days, and is broken for it (the colony goes, the reed tops stay)."""
    stamp = occ.get("started")
    if rt.flag("apiary-honey") != stamp:
        def looked(r2, c2, msg):
            r2.set_flag("apiary-honey", stamp)
        yield _deed("occ-skep-honey", "снять соты с плетёнки, где они готовы", ["honey", "wild=no", "r=32"],
                    fine=r"не готовы|не видно", done=looked, fail=looked)
        return
    hive = rt.flag("apiary-hive")
    if not (isinstance(hive, dict) and hive.get("occ") == stamp):
        def seen(r2, c2, msg):
            hits = [h for h in _found(msg) if h[3].split(":")[-1].startswith("wildbeehive")]
            pos = c2.pos()
            if pos:
                hits.sort(key=lambda h: math.dist([h[0], h[2]], [pos[0], pos[-1]]))
            r2.set_flag("apiary-hive", {"occ": stamp, "at": list(hits[0][:3]) if hits else None})
        yield _deed("occ-skep-hive", "найти дикий улей", ["find", "what=wildbeehive", "r=%d" % HIVE_LOOK], done=seen,
                    fail=lambda r2, c2, msg: r2.set_flag("apiary-hive", {"occ": stamp, "at": None}))
        return
    at = hive.get("at")
    if not at:
        raise Cannot("дикого улья в %d м не видно — плетёнку ставят у дикого улья, рой переселяется из него (где улей, "
                     "разведка)" % HIVE_LOOK)
    if hive.get("skeps") is None:
        def counted(r2, c2, msg):
            h = dict(r2.flag("apiary-hive") or {})
            h["skeps"] = [list(s) for s in _found(msg) if s[3].split(":")[-1].startswith("skep-")]
            r2.set_flag("apiary-hive", h)
        yield _deed("occ-skep-count", "посмотреть, есть ли у улья плетёнки", ["find", "what=skep-", "x=%d" % at[0],
                    "z=%d" % at[2], "r=8"], done=counted,
                    fail=lambda r2, c2, msg: r2.set_flag("apiary-hive", dict(r2.flag("apiary-hive") or {}, skeps=[])))
        return
    empty = [s for s in hive["skeps"] if "-empty-" in s[3]]
    if empty:
        raise Finished("у дикого улья (%d %d %d) уже стоит пустая плетёнка (%d %d %d): рой переселится в неё за несколько "
                       "дней, если вокруг улья цветут цветы" % (tuple(at) + tuple(empty[0][:3])))
    if len(hive["skeps"]) >= SKEPS_BY:
        raise Finished("у дикого улья (%d %d %d) уже %d плетёнки — больше цветы вокруг не прокормят" % (tuple(at) + (len(hive["skeps"]),)))
    skep, have = ctx.best(SKEP_RX)
    if not skep:
        if ctx.count(r"^(cattailtops|papyrustops)$") >= SKEP_TOPS and ctx.count(_routine().clay_ok(ctx)) >= 2:
            yield _deed("occ-skep-make", "сплести плетёнку-улей", ["craft", "what=skep", "n=1"], ok=r"crafted [1-9]")
            return
        if ctx.count(_routine().clay_ok(ctx)) < 2:
            # red or blue (materials.py: the fire clay is kept for the oven and fire bricks)
            yield _deed("occ-skep-clay", "взять со склада глины на плетёнку", ["restock", "clay", "n=2"], ok=r"took")
            raise Cannot("на плетёнку нужно 2 глины (и %d верхушек рогоза) — глины нет: занятие глина" % SKEP_TOPS)
        if not (ctx.has("knife") or ctx.has("scythe")):
            raise Cannot("рогоз на плетёнку режут ножом (нужно %d верхушек рогоза или папируса) — ножа нет: tool knife" % SKEP_TOPS)
        d = _routine().reed_tops_deed(ctx, rt, "нарезать рогоза на плетёнку")
        yield d if d is not None else _deed("occ-skep-reeds", "нарезать рогоза рядом на плетёнку",
                                            ["mow", "what=coopersreed", "r=32", "swings=16"], ok=r"mowed [1-9]")
        return
    pos = ctx.pos()
    if not pos:
        return
    if math.dist([pos[0], pos[-1]], [at[0] + 0.5, at[2] + 0.5]) > 4.5:
        yield _deed("occ-skep-go", "к дикому улью с плетёнкой", ["goto", "x=%d" % at[0], "y=%d" % at[1], "z=%d" % at[2], "near=3"],
                    quiet=True)
        return
    y = int(math.floor(pos[1] + 0.01))
    if not -HIVE_BELOW <= y - at[1] <= HIVE_ABOVE:
        raise Cannot("улей у %d %d %d на %d блоков выше земли: рой ищет пустую плетёнку не ниже %d блоков под ульем — "
                     "поставь её повыше (на подставку)" % (at[0], at[1], at[2], at[1] - y, HIVE_BELOW))
    k = int(rt.flag("apiary-cell") or 0)
    if k >= len(SKEP_CELLS):
        rt.set_flag("apiary-cell", 0)
        raise Cannot("у улья не нашлось свободного места на земле для плетёнки")
    dx, dz = SKEP_CELLS[k]
    cell = [int(math.floor(pos[0])) + dx, y, int(math.floor(pos[-1])) + dz]

    def set_(r2, c2, msg, cell=cell):
        r2.set_flag("apiary-cell", 0)
        h = dict(r2.flag("apiary-hive") or {})
        h["skeps"] = (h.get("skeps") or []) + [cell + [skep]]
        r2.set_flag("apiary-hive", h)
    yield _deed("occ-skep-put", "поставить плетёнку у дикого улья", ["build", "what=" + skep, "cells=[[%d,%d,%d]]" % tuple(cell)],
                ok=r"placed 1 of 1", done=set_, fail=lambda r2, c2, msg: r2.set_flag("apiary-cell", k + 1))


def d_livestock(ctx, rt, occ):
    """Livestock as players get it (02.11, «голод как у игрока»; livestock.py): its pits with a trough of bait by the
    animals' ground looked over — the hares and the surplus to meat, a hen box for the hens, the eggs, the trough fed —
    the village's hen boxes emptied of eggs, a wattle fence ordered round a garden with hares about it, a new pit dug
    where pigs, hens or hares are seen."""
    import livestock
    try:
        yield from livestock.plan(ctx, rt)
    except livestock.Waiting as ex:
        raise Finished(str(ex)) from ex
    except livestock.Cannot as ex:
        raise Cannot(str(ex)) from ex


def d_stores(ctx, rt, occ):
    r = _routine()
    first = True
    for d in r.store_order(ctx, rt):
        first = False
        yield d
    kind = ctx.kind()
    for d in r.tidy(ctx, kind if kind in r.KEEP else "_"):
        first = False
        yield d
    import commonboard
    d = commonboard.carry_home(ctx, rt)
    if d is not None:
        first = False
        yield d
    if first:
        # Nothing of the body's tidying, and the soul carries a load (13.11 «Проба», Ярополк: 38 maple logs, «склад» ended
        # three times «тело не нашло, за что тут взяться» — the stores were full and said nothing of it): the ways that exist
        # for a load, else the facts.
        yield from stores_ways(ctx, rt)


def stores_ways(ctx, rt):
    """What the body can do with what the bag carries when the occupation is «склад» and its tidying found nothing: logs onto
    the log stack (woodstack.py) or into a store with room, the stackable things onto the yard (yard.py), a store carried
    (a chest, a basket, a fired vessel, a crate) set by the village's store (storeput.py); with none of it possible, the
    facts as a Cannot."""
    if getattr(ctx, "vid", None) is None:
        return
    import woodcutter
    import woodstack
    import yard
    import storeput
    r = _routine()
    logs = ctx.count(r"^log-placed-")
    wood = woodstack._wood_of(ctx, 1) if logs else None
    keep = max(woodstack.KEEP, woodstack.work_keep(ctx, rt, wood)) if logs else 0
    logs_full = bool(logs) and woodcutter.stores_full(ctx, rt, "log-placed-")
    yard_full = yard.stores_full(ctx)
    made = []
    if logs > keep:
        if logs_full:
            made += list(woodstack.put_deeds(ctx, rt, keep=woodstack.KEEP, least=1))
        else:
            code = "log-placed-%s-ud" % wood
            made.append(_deed("occ-stores-logs", "на склад: брёвна %s ×%d" % (wood, logs - keep),
                              ["putaway", code, "n=%d" % (logs - keep)], ok=r"put [1-9]",
                              fail=lambda r2, c2, msg, code=code: r.store_full(r2, c2, msg, code)))
    if yard_full:
        d = yard.put_deed(ctx, rt)
        if d is not None:
            made.append(d)
    if storeput.carried(ctx):
        made += list(storeput.deeds(ctx, rt, "склады полны" if yard_full or logs_full else ""))
    if made:
        yield from made
        return
    carried = [(c, n) for c, n in ctx.bag() if c and not re.match(r"^(firewood|torch|stick|food)", c)]
    if not (logs_full or yard_full) or not carried:
        return
    free, why = stores_room(ctx)
    facts = ["склады деревни полны (%s)" % (why or "мест нет")]
    if logs:
        stacks = woodstack.records(ctx)
        if logs <= keep:
            facts.append("брёвен в сумке %d — меньше того, что нужно твоей работе (%d), штабель их не берёт" % (logs, keep))
        elif len(stacks) >= woodstack.MAX_STACKS and woodstack.room_of(ctx, wood) is None:
            facts.append("штабелей у склада уже %d из %d и места для %s в них нет" % (len(stacks), woodstack.MAX_STACKS, wood))
        else:
            facts.append("штабель брёвен не вышел (место под него ищется приказом site у склада; `штабель` скажет, что с ним)")
    ways = ["`штабель сложить` — брёвна блоками на землю у склада", "занятие короб — новое хранилище у склада (рогоз, сундук, "
            "обожжённый сосуд или ящик из сумки ставятся рядом со складом)", "отдать соседу — give"]
    if yard_full:
        ways.insert(1, "складская площадка — камни, доски, слитки, руда стопками на землю у склада (yard)")
    raise Cannot("; ".join(facts) + ". Что есть: " + "; ".join(ways))


RAW_RX = r"(^fishraw-|-raw($|-))"
STEW_RX = r"^(vegetable-[a-z]+|mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)[a-z]+(-[a-z]+)*)$"     # (macros.STEW_VEG)


def d_cook(ctx, rt, occ):
    """Roast what is raw: its own bag first, else raw meat or fish from the stores of its place (21.10 Богумила wanted
    to fry Ратибор's fish from the chest and found no such occupation — «занятие приготовить»). The cook skill goes to a
    fire by itself; «what» narrows it (занятие готовка рыба). The pot first (02.11 голод ×1, пакет 2): a meal of meat, fish
    or grain — the pot and a bowl from the store when the bag lacks them — feeds more and holds the hunger off; what the
    pot does not take is roasted."""
    import lifetree
    arg = str(occ.get("arg") or "").strip().lower()
    want = {"рыба": "fishraw", "рыбу": "fishraw", "мясо": "redmeat-raw"}.get(arg)
    pot = lifetree.kit_at_hand(ctx)
    if ctx.count(RAW_RX) <= 0 and not (pot and lifetree.meal_servings(ctx)):
        for code in ([want] if want else ["fishraw", "fish-raw", "redmeat-raw", "poultry-raw", "bushmeat-raw"]):
            # Only what the stores of its place hold by the census (None — the census does not know: tried): not every
            # kind of raw food in turn, each one refused (24.11 «Тест-100» e2: Росава's «взять со склада сырое» —
            # fishraw, redmeat-raw, poultry-raw — «в общих хранилищах … не нашло» one after another, the stores empty of it).
            stored = _routine().stored(ctx, "^" + re.escape(code))
            if stored is not None and stored <= 0:
                continue
            yield _deed("occ-cook-take-" + code, "взять со склада сырое (%s)" % code, ["restock", code, "n=8"])
        if pot and not want:
            yield _deed("occ-cook-take-grain", "взять со склада зерно на кашу", ["restock", "grain-", "n=8"])
    yield from lifetree.meal_deeds(ctx, rt, "occ-stew", "сварить блюдо в котелке")
    yield _deed("occ-cook", "пожарить сырое на костре", ["cook"] + (["what=" + want] if want else []))


def d_share(ctx, rt, occ):
    """Its own ready food shared, beyond a few pieces of its own (20.10 e417 16:35 Богумила with redmeat-cooked ×15 in her
    bag — «жареное мясо пока держу при себе» — Чеслава at 44 %, Вышата off fishing «есть хочется»; the soul had no word
    for it but `putaway`, and the overseer's said it): a hungry neighbour near fed first (routine.feed_hungry), then a kind
    at a time, the most first, into the stores of its place."""
    r = _routine()
    yield from r.feed_hungry(ctx)
    spare, keep = r.food_spare(ctx)
    if not spare:
        raise Finished("своей готовой еды сверх %d кусков не осталось" % r.SHORT_KEEP)
    if ctx.vid is None:
        raise Finished("складов своей деревни нет — сверх своего можно отдать соседу (give)")
    full = stores_room(ctx)[1]
    if full:
        raise Finished("склады деревни полны (%s) — сверх своего: соседу (give) или новое хранилище (занятие короб)" % full)
    for code, n in sorted(spare.items(), key=lambda kv: -kv[1]):
        yield _deed("occ-share-" + code, "в общий запас: %s ×%d (себе — %d)" % (code, n, keep[code]),
                    ["putaway", code, "n=%d" % n], ok=r"put [1-9]|положил")


def d_supper(ctx, rt, occ):
    r = _routine()
    h = ctx.hour()
    if h is not None and not (r.SUPPER_COOK <= h < r.SUPPER_END):
        raise Cannot("ужин варят с 15:30 до 20:00 по игре, а сейчас %d:%02d" % (int(h), int(h % 1 * 60)))
    yield from r.supper_call(ctx, rt)
    yield from r.supper(ctx, rt)


BOARD_WORDS = {"хворост": "sticks", "палки": "sticks", "дрова": "firewood", "глина": "clay", "рубка": "logs",
               "брёвна": "logs", "бревна": "logs", "корни": "roots", "рыбалка": "fish", "рыба": "fish", "охота": "hunt",
               "руда": "ore", "медь": "ore", "сухая трава": "drygrass", "трава": "drygrass", "растопка": "drygrass"}


def d_board(ctx, rt, occ):
    import commonboard
    item = BOARD_WORDS.get((occ.get("arg") or "").strip().lower())
    if item is None:                        # no item named: the one the village is shortest of now
        off = commonboard.off_items(ctx)
        now = time.time()
        for share, it, words in commonboard.order(ctx):
            # (its stock under the board's, a capped one under its cap, and room where it lies — 31.10 Железный Брод №22)
            if float((off.get(it) or [0])[0]) <= now and commonboard.wanted(ctx, it, share):
                item = it
                break
        if item is None:
            raise Cannot("на доске деревни сейчас нет нужного: запасы полны или класть некуда")
        occ.setdefault("detail", {})["item"] = item
    # A named item too: its stock reached (or no place for it) ends the occupation, not one more round of splitting and
    # storing (19.11 e233: «доска: дрова» with 128 firewood of 64 wanted).
    done_words = commonboard.reached(ctx, item)
    d = commonboard.carry_home(ctx, rt)
    if d is not None:
        yield d                             # (what it carries over a bag's worth goes to the store first)
    if done_words:
        raise Finished(done_words)
    words = next((w for it, w, _, _ in commonboard.ITEMS if it == item), None) or {
        "fish": "рыбалка", "hunt": "охота", "ore": "руда"}.get(item, item)
    for d in commonboard.item_deeds(ctx, rt, item):
        if d is None or d.fn is not None:
            continue
        d.claim = True
        if not d.label.startswith("доска"):
            d.label = "доска: %s — %s" % (words, d.label)
        yield commonboard._tied(d, item)


def w_workplan(ctx, rt, occ):
    """«дело»: the work plan's own engine (workplan_runtime, brains.py) runs it; the occupation lasts while it is open."""
    import workplans
    try:
        p = workplans.read(ctx.data, ctx.id)
    except ValueError as ex:
        raise Cannot(str(ex))
    if not p or p.get("phase") in workplans.TERMINAL:
        raise Finished(workplans.brief(ctx.data, ctx.id) or "дела нет")
    return True


def d_workplan(ctx, rt, occ):
    return iter(())


def d_errand(ctx, rt, occ):
    import errands
    d = errands.next_deed(ctx, rt)
    if d is not None:
        yield d


def _fire_of(ctx):
    """The fire it sits by: the village's meeting place, its fire, the base's lodging fire."""
    if ctx.vid is not None:
        import villageplaces
        place = villageplaces.meeting(ctx, leisure=True)
        if place:
            return place
        fire = ctx.done("campfire")
        if fire:
            return {"pos": fire, "name": "костёр деревни"}
    try:
        import idlerest
        fire = idlerest.lodging(ctx.data, ctx.id)[1]
    except Exception:      # noqa: BLE001
        fire = None
    return {"pos": fire, "name": "свой костёр"} if fire else None


def _hours(occ):
    return round(max(0.25, min(12.0, _num(occ.get("minutes"), MINUTES[1]) * GAME_HOURS_PER_MIN)), 2)


DAY_REST = 2.0              # a rest by day is a breather: at most this many game hours


def _mark_night(rt, occ):
    """The rest is a night's (kept in the file: the occupation's minutes no longer end it, the morning does)."""
    det = occ.setdefault("detail", {})
    if det.get("night"):
        return
    det["night"] = True
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        o.setdefault("detail", {})["night"] = True
    if getattr(rt, "data", None) is not None:
        update(rt.data, rt.id, fn)


def _till_morning(ctx):
    """«until=…» of a rest at night, or None by day. Dark by the clock (20–6): till 6. Its character's hours of sleep
    running on past 6 (to 7 or 8): till the next whole hour — never «until=6» after six, which is six tomorrow, a whole
    day sat out (20.10 lab ab: all six lay down again at 06:04)."""
    h = ctx.hour()
    if h is not None and (h >= 20 or h < 6):
        return "until=6"
    if h is not None and h < 12 and ctx.night():
        return "until=%d" % (int(h) + 1)
    return None


def d_rest(ctx, rt, occ):
    if (occ.get("detail") or {}).get("rested"):
        raise Finished("отдохнул")
    import beds
    bed = beds.bed_of(ctx.data, ctx.id)
    # Night: a rest till morning, not a nap of the occupation's minutes (20.10 lab: «отдых 120, сплю до утра» at 21:00
    # was a two-hour nap that woke it and held the hurried night).
    till = _till_morning(ctx)
    det = occ.setdefault("detail", {})
    if till:
        _mark_night(rt, occ)
    elif det.get("night") or _num(occ.get("minutes"), 0) >= 240:
        # A night's rest is over with the morning — not the rest of its minutes sat out by day (20.10 lab ab: «отдых
        # 600» at night, then `rest hours=12` at 06:01 — four sat till evening).
        raise Finished("утро: ночь прошла")
    if till and bed:
        yield _deed("occ-sleep", "спать в своей кровати", ["sleep", "bed=%d,%d,%d" % tuple(bed), till],
                    night=True, ok=r"morning came|got up", done=_mark("rested"))
    home = ctx.home()
    spot = ["x=%d" % home[0], "z=%d" % home[-1], "r=4"] if home else []
    yield _deed("occ-rest", "отдохнуть" + (" у своего дома" if home else ""),
                ["rest"] + spot + ([till] if till else ["hours=%g" % min(DAY_REST, _hours(occ))]), night=True,
                done=_mark("rested"))


def d_fire(ctx, rt, occ):
    if (occ.get("detail") or {}).get("rested"):
        raise Finished("посидел у огня")
    place = _fire_of(ctx)
    if not place:
        raise Cannot("костра поблизости не знаю — его можно развести (campfire build=true)")
    import villageplaces
    argv = villageplaces.rest_args(place, _hours(occ))
    till = _till_morning(ctx)
    if till:
        _mark_night(rt, occ)
        # dark: by the fire till morning, not a nap that wakes it and holds the hurried night (as d_rest)
        argv = [a for a in argv if not a.startswith("hours=")] + [till]
    yield _deed("occ-fire", "посидеть у огня: %s" % place.get("name", "костёр"), argv, night=True, done=_mark("rested"))


def d_walk(ctx, rt, occ):
    at = _start_pos(ctx, occ)
    if not at:
        return
    step = int((occ.get("detail") or {}).get("step") or 0)
    pts = [(at[0] + 25, at[-1] + 10, "к востоку"), (at[0] + 5, at[-1] + 30, "к югу"), (at[0] - 25, at[-1] + 5, "к западу"),
           (at[0], at[-1], "назад")]
    if step >= len(pts):
        raise Finished("прошёлся вокруг и вернулся")
    x, z, where = pts[step]
    yield _deed("occ-walk-%d" % step, "прогулка: %s" % where, ["goto", "x=%d" % x, "z=%d" % z, "near=3"],
                done=_mark("step", step + 1), fail=_mark("step", step + 1))
