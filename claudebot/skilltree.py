"""Деревца умений — small goals the agent can pull on (docs/skill-trees.md; Пакет Е, eng-uroki 23.10). 23.10:
«реализовать такие деревья не только для выживания — небольшими логическими деревцами, которые сможет дёргать сам
агент: когда дерево даст сигнал о доступности, или агент сам найдёт дерево и решит, что его результат ему нужен».

A tree is a goal with a result (a thing ×N, or a state: a fire burns near), a check «is it there?», its ways in order,
each way with what it needs (other trees, by count) and its step (one deed of the routine's or the body's). Nothing new
underneath: the steps are the routine's own (gather, gather_land, hay, roots, from_store), the body's skills (`tool`,
`cook`, `fish`, `hunt`, `campfire`, `craft`) — the tree only says which one now.

    TREES                      the registry, id → Tree (§3.1–3.3 ★: палки, кремень, сухая трава, брёвна, дрова, нож,
                               топор, копьё, огниво, огонь, очаг, готовое, жареное, похлёбка, улов, дичь, удочка, and
                               what they lean on: верёвка, верхушки рогоза, сырое); the crafts and the state nodes
                               (глина, обжиг, котелок, тигель, формы, уголь, медь, вода рядом…) — crafttrees.py (Пакет И)
    find(word)                 a word → ("tree", id) | ("item", code, label) | ("occupation", key) | None — one
                               mapping for `хочу`: trees, the game's things (recipebook), occupations
    have(ctx, id)              how many there are (a state: 1 or 0) — as a player sees it: the bag, the eyes (sight)
    ready(ctx, id, n)          the plan in words: done or not, the way, what is missing and how it is got, the leaf now
    run(ctx, rt, id, n)        the deeds now, the nearest leaf first (then the alternatives): a failure sets its way
                               aside, the next look takes the next
    signal(ctx, ids)           «можно / почти / нужно» of the given trees (for the soul's turn; Пакет З)

Executed one leaf at a time, like `дело`'s step_for: after each deed the next look works it out again (the world
changed). Through the occupation «цель» (occupation.py: its deeds are run(), its «enough» is have() ≥ N) the soul's
`хочу <цель> [N] да` goes as any occupation: two failures end it, the soul hears what came of it.
"""
import math
import re
import threading
import time

ASIDE = 600                 # seconds a way that failed is set aside
DEPTH = 6                   # trees within trees at most (a guard against a loop of needs)
NEAR_FIRE = 16
HEARTH_NEAR = 64


def _routine():
    import routine
    return routine


def _count(ctx, rx):
    try:
        return int(ctx.count(rx) or 0)
    except Exception:      # noqa: BLE001
        return 0


def _has(ctx, kind):
    try:
        return bool(ctx.has(kind))
    except Exception:      # noqa: BLE001
        return _count(ctx, r"^%s-" % kind) > 0


def _sight(ctx):
    try:
        return (ctx.state() or {}).get("sight") or []
    except Exception:      # noqa: BLE001
        return []


def _fire_near(ctx, r=NEAR_FIRE, lit=True):
    """A firepit the body sees within r ([x, y, z]), burning (lit) or any; None. As a player: its eyes, not a map."""
    pos = ctx.pos() if hasattr(ctx, "pos") else None
    best = None
    for s in _sight(ctx):
        what = str(s.get("what") or "") if isinstance(s, dict) else ""
        if not re.match(r"^firepit" + ("-lit" if lit else ""), what):
            continue
        if lit is False and "construct" in what:
            continue
        q = s.get("pos")
        if not (isinstance(q, list) and pos):
            continue
        d = math.dist([q[0], q[-1]], [pos[0], pos[-1]])
        if d <= r and (best is None or d < best[0]):
            best = (d, q)
    return [int(c) for c in best[1][:3]] if best else None


def _hearth(ctx):
    try:
        import village
        return village.hearth_of(ctx.board, ctx.vid) if getattr(ctx, "vid", None) is not None else None
    except Exception:      # noqa: BLE001
        return None


class Way:
    """One way to a tree's result: what it needs (other trees: [(id, n)], or a function of ctx, n) and its step (a
    function ctx, rt, n → Deed, None when it cannot be taken now)."""

    def __init__(self, name, needs=(), step=None, when=None, words="", why=None, hint=None):
        self.name, self._needs, self.step, self.when, self.words = name, needs, step, when, words
        self.why = why              # ctx → why it does not go now, in words (when() false): instead of «сейчас не годится»
        self.hint = hint            # ctx → where its stuff is, in words, when its step does not go yet (the plan's «не хватает»)

    def needs(self, ctx, n):
        return list(self._needs(ctx, n) if callable(self._needs) else self._needs)

    def usable(self, ctx):
        return self.when is None or bool(self.when(ctx))


class Tree:
    """A goal: id, its words (for `хочу`), what it is in words, how many there are (have: ctx → int), its ways."""

    def __init__(self, id, words, title, have, ways, state=False, unit="", hidden=False, stock=0):
        self.id, self.words, self.title, self._have, self.ways, self.state, self.unit = id, words, title, have, ways, state, unit
        self.hidden = hidden        # a step of others (a raw piece before the kiln): not in `хочу`'s list, found by its words
        # Got at least this many when it is got at all (ore: a mine is dug for several casts, not one — the player 07.11 через
        # старосту «Брода»: «руду добывать нормальным количеством, с запасом, а не ровно под одну отливку»); stock_n()
        self.stock = stock

    def have(self, ctx):
        try:
            return int(self._have(ctx) or 0)
        except Exception:      # noqa: BLE001
            return 0


def stock_n(tid, n):
    """A goal's count with the tree's stock: max(n, stock) — `хочу касситерит 2` digs 8."""
    t = TREES.get(tid)
    return max(int(n or 1), int(getattr(t, "stock", 0) or 0)) if t is not None else n


TREES = {}


def tree(t):
    TREES[t.id] = t
    return t


def _key(tid, way):
    return "tree-%s-%s" % (tid, way)


def _set_aside(rt, tid, way, secs=ASIDE):
    if rt is not None:
        rt.st.setdefault("aside", {})[_key(tid, way)] = time.time() + secs


def _aside(rt, tid, way):
    return rt is not None and (rt.st.get("aside") or {}).get(_key(tid, way), 0) > time.time()


def _wrap(d, rt, tid, way):
    """The step's failure sets its way aside too (the next look takes the next way)."""
    if d is None:
        return None
    old = d.fail

    own = getattr(d, "own_fail", False)     # a step whose hooks handle its failure (oredeep: the deep mine's next try)

    def fail(r, c, msg, old=old, tid=tid, way=way, own=own):
        if not own:
            _set_aside(r, tid, way)
        if r is not None:                   # (why, for the words of a refusal: ready() — «отложен до …: <ответ>»)
            r.st.setdefault("flags", {})["why-" + _key(tid, way)] = str(msg or "")[:160]
        if old:
            old(r, c, msg)
    d.fail = fail
    d.tree = tid
    d.way = way                             # (a goal's stall sets this way aside: occupation.stalled)
    return d


# ---- the registry: leaves (§3.1) ----

def _g(item):
    return lambda ctx, rt, n: _routine().gather(ctx, item, n)


def _gl(item):
    return lambda ctx, rt, n: _routine().gather_land(ctx, item, n)


def _store_first(*codes):
    """The village's stores first for a raw thing (26.10 Железный Брод: Забава's tree went for reed tops to the water and
    to the neighbours with 49 tops and 45 sticks in the basket 3 m off): the exact code from the store the census finds."""
    def step(ctx, rt, n):
        for code in codes:
            d = _routine().store_exact(ctx, code, n)
            if d is not None:
                return d
        return None
    return step


tree(Tree("палки", ("палки", "палка", "хворост", "stick", "sticks"), "палки", lambda c: _count(c, r"^stick$"),
          [Way("со склада", step=_store_first("stick")), Way("с земли", step=_gl("stick"))], unit="шт"))
tree(Tree("кремень", ("кремень", "flint", "камни"), "кремень", lambda c: _count(c, r"^flint$"),
          [Way("со склада или с земли", step=_g("flint"))]))
tree(Tree("сухая трава", ("сухая трава", "трава", "сено", "drygrass"), "сухая трава", lambda c: _count(c, r"^drygrass$"),
          [Way("скосить ножом", needs=[("нож", 1)], step=_g("drygrass"))]))
def _tops_step(ctx, rt, n):
    """Tops cut where the reeds grow nearest (`roots tops=true`, where `roots` finds the reeds; 25.10 Железный Брод: the old step
    cut only at patches the board had written down, and from `хочу` not at all — «не выходит отсюда»)."""
    R = _routine()
    if R.bag_no_room(ctx, 2 if float(rt.flag(R.REEDS_BAG_FULL, 0) or 0) > time.time() else 1) if rt is not None \
            else R.bag_no_room(ctx):
        # The bag full: a cut brings no tops (26.11 «Проба» e2: Яким's goal «сумка за спину» — «mowed 1 coopersreed (my bag
        # is full); tops +0» ×36 in five minutes, each counted done). Room first, as a player: what the bag can do without
        # to a store, else the stackable things onto the yard; nothing to free — no way here now.
        try:
            import bagtidy
            d = bagtidy.unload_deed(ctx, rt, keep=[r"^(cattailtops|papyrustops)$"])
        except Exception:      # noqa: BLE001
            d = None
        if d is None and rt is not None:
            try:
                import yard
                d = yard.put_deed(ctx, rt)
            except Exception:      # noqa: BLE001
                d = None
        return d
    # (r=160: 08.11 «Брод» №71 Милава — «нет рогоза в 64 м», no pole, no fish; the reeds farther were never looked for)
    return R.Deed("reed-tops", "нарезать верхушек рогоза", ["roots", "tops=true", "r=160", "n=%d" % max(8, min(32, n))],
                  ok=R.REED_TOPS_OK, quiet=True, fail=lambda r, c, msg: R.reeds_bag_full(r, msg))


tree(Tree("верхушки рогоза", ("верхушки рогоза", "рогоз", "cattailtops"), "верхушки рогоза",
          lambda c: _count(c, r"^cattailtops$") + _count(c, r"^papyrustops$"),
          [Way("со склада", step=_store_first("cattailtops", "papyrustops")),
           Way("нарезать у воды", needs=[("нож", 1)], step=_tops_step, words="рогоза рядом не видно — где рогоз")]))
tree(Tree("брёвна", ("брёвна", "бревно", "брёвен", "бревна", "log", "logs"), "брёвна", lambda c: _count(c, r"^log-placed-"),
          [Way("срубить", needs=[("топор", 1)], step=_g("log"))]))


def _firewood_step(ctx, rt, n):
    # Split from the logs only: the store is its own way («со склада»). 07.11 «Брод» №43: the census still showed a woodpile
    # already emptied — the take failed «no container» and set «наколоть» aside with it, 5 logs and an axe in Мирослав's bag,
    # and his goal waited 30 min for a neighbour's charcoal instead of making its own pit's firewood.
    R = _routine()
    if _count(ctx, r"^log-placed-") and _has(ctx, "axe"):
        return R.Deed("firewood", "наколоть дров", ["firewood", "n=%d" % max(4, n)])
    return None


tree(Tree("дрова", ("дрова", "дров", "полено", "поленья", "firewood"), "дрова", lambda c: _count(c, r"^firewood"),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "firewood", n)),
           Way("наколоть", needs=lambda c, n: [("топор", 1), ("брёвна", max(1, (n + 3) // 4))], step=_firewood_step)]))


# ---- building materials: a saw, planks, stones, cobblestone (16.11 «Проба»: the elder asked Ярополк for 50 planks and
# 100 stone blocks for the meeting house; `хочу доски`, `хочу камень` had no tree — «камень» was taken for flint) ----

PLANKS_PER_LOG = 12         # recipes/grid/plank.json: a log and a saw → 12 planks
COBBLE_BATCH = 32           # cobblestone made a batch at a time: its stones (4 a piece) and clay fit the bag
STONES_PER_COBBLE = 4       # 8 stones and a clay → 2 cobblestone (`cobble`)


def _stored(ctx, prefix):
    """{code: n} of prefix in the village's stores (the census)."""
    try:
        import stocks
        rows = stocks.where(prefix, ctx.pos(), ctx.data, kinds=("store",))
    except Exception:      # noqa: BLE001
        return {}
    out = {}
    for h in rows:
        code = str(h.get("code") or "").split(":")[-1]
        if re.match(r"^%s[a-z]+$" % re.escape(prefix), code):
            out[code] = out.get(code, 0) + int(h.get("n") or 0)
    return out


def _rock(ctx):
    """The rock to work: the stones (then cobblestone) the body carries most of, else the village's rock (its style, what
    the look round found), else the stones its stores hold most of; None. Any rock does for «камень» — the elder's «камень
    или глинистый сланец» (16.11) — one rock at a time for the cobblestone made of it."""
    for rx in (r"^stone-[a-z]+$", r"^cobblestone-[a-z]+$"):
        try:
            code, _n = ctx.best(rx)
        except Exception:      # noqa: BLE001
            code = None
        if code:
            return code.split("-")[1]
    try:
        import stylework
        import village
        v = village.village_of(ctx.board, ctx.vid) if getattr(ctx, "vid", None) is not None else None
        r = stylework.rock_of((v or {}).get("style"), v)
        if r:
            return r
    except Exception:      # noqa: BLE001
        pass
    held = _stored(ctx, "stone-")
    return max(held, key=held.get).split("-")[1] if held else None


def _from_stores(prefix):
    """The step that takes the most-held code of prefix from the stores (stones of any rock, cobblestone of any)."""
    def step(ctx, rt, n):
        held = _stored(ctx, prefix)
        for code in sorted(held, key=held.get, reverse=True):
            d = _routine().store_exact(ctx, code, n)
            if d is not None:
                return d
        return None
    return step


def _log_wood(ctx):
    try:
        code, _n = ctx.best(r"^log-placed-[a-z]+-")
    except Exception:      # noqa: BLE001
        code = None
    return code.split("-")[2] if code else None


def _planks_step(ctx, rt, n):
    wood = _log_wood(ctx)
    if not wood or not _has(ctx, "saw"):
        return None
    return _routine().Deed("planks-" + wood, "напилить досок (%s)" % wood, ["craft", "what=plank-" + wood, "n=%d" % max(1, n)],
                           ok=r"crafted [1-9]")


def _stone_code(ctx):
    rock = _rock(ctx)
    return "stone-" + rock if rock else None


def _stones_loose(ctx, rt, n):
    code = _stone_code(ctx)
    if not code:
        return None
    return _routine().Deed("tree-stones-" + code[6:], "собрать камни (%s) с земли" % code[6:],
                           ["stones", "what=" + code[6:], "n=%d" % max(4, min(64, n)), "r=48"], ok=r"stone", quiet=True)


def _rock_place(ctx):
    """A known place of the village's rock in the open: the board's finds («rock <порода>»), the nearest; None."""
    rock = _rock(ctx)
    if not rock:
        return None
    finds = ((getattr(ctx, "view", None) or {}).get("finds") or {}).get("rock " + rock) or []
    me = ctx.pos() if hasattr(ctx, "pos") else None
    best = None
    for f in finds:
        p = f.get("pos") if isinstance(f, dict) else None
        if isinstance(p, list) and len(p) >= 3:
            d = math.dist([p[0], p[-1]], [me[0], me[-1]]) if me else 0
            if best is None or d < best[0]:
                best = (d, p)
    return best[1] if best else None


def _stones_mined(ctx, rt, n):
    p = _rock_place(ctx)
    if p is None or not _has(ctx, "pickaxe"):
        return None
    x, y, z = (int(v) for v in p[:3])
    rock = _rock(ctx)
    # A rock block breaks into 2–3 stones (the game's drop): half as many blocks (limework.gather)
    return _routine().Deed("tree-mine-" + rock, "наломать камня (%s) киркой у %d %d" % (rock, x, z),
                           ["mine", "what=rock-" + rock, "x=%d" % x, "y=%d" % y, "z=%d" % z, "ymin=%d" % (y - 2),
                            "ymax=%d" % (y + 2), "r=6", "n=%d" % max(2, min(32, n // 2))], ok=r"mined [1-9]|stone")


def _cobble_step(ctx, rt, n):
    rock = _rock(ctx)
    if not rock:
        return None
    k = max(2, min(COBBLE_BATCH, n))
    return _routine().Deed("tree-cobble-" + rock, "сложить булыжник (%s) ×%d" % (rock, k),
                           ["craft", "what=cobblestone-" + rock, "n=%d" % k], ok=r"crafted [1-9]")


tree(Tree("пила", ("пила", "пилу", "пилы", "saw"), "пила", lambda c: 1 if _has(c, "saw") else 0,
          [Way("со склада", step=lambda c, rt, n: _routine().store_tool(c, "saw"))], unit=""))
tree(Tree("доски", ("доски", "доска", "досок", "доску", "plank", "planks"), "доски", lambda c: _count(c, r"^plank-"),
          [Way("распилить брёвна", needs=lambda c, n: [("пила", 1), ("брёвна", max(1, -(-n // PLANKS_PER_LOG)))],
               step=_planks_step)], unit="шт"))
tree(Tree("камень", ("камень", "камня", "камней", "камни породы", "stone"), "камни породы",
          lambda c: _count(c, r"^stone-[a-z]+$"),
          [Way("со склада", step=_from_stores("stone-")),
           Way("собрать с земли", step=_stones_loose, words="камней породы на земле рядом нет"),
           Way("наломать киркой", needs=[("медная кирка", 1)], step=_stones_mined,
               when=lambda c: _rock_place(c) is not None,
               why=lambda c: "где выход породы (%s), не знаю: найди глазами — `где rock-%s`" % (_rock(c) or "?", _rock(c) or "shale"))],
          unit="шт"))
tree(Tree("булыжник", ("булыжник", "булыжника", "булыжники", "cobblestone", "каменные блоки", "блоки камня"), "булыжник",
          lambda c: _count(c, r"^cobblestone-[a-z]+$"),
          [Way("со склада", step=_from_stores("cobblestone-")),
           Way("сложить из камней и глины", needs=lambda c, n: [("камень", STONES_PER_COBBLE * min(COBBLE_BATCH, n)),
                                                              ("глина", max(1, -(-min(COBBLE_BATCH, n) // 2)))],
               step=_cobble_step)], unit="шт"))


# ---- tools (§3.2) ----

def _tool(kind, label):
    def step(ctx, rt, n):
        return _routine().Deed("tool-" + kind, "сделать каменный %s" % label, ["tool", kind], ok=r"crafted|knapped|made")
    return step


# The stone ones the game knaps (recipes/knapping: knife, hatchet, hoe, shovel, spear): a plain word is the cheapest —
# from the store, else of flint; the copper one by its own words, or when there is no stone one to be had (the end of
# this file). 25.10 Железный Брод: «хочу мотыга» led to the copper hoe only — Забава saved copper, a crucible, a mold
# and charcoal for two days for what flint makes in a minute.
#
# Flint is not the only stone the game knaps (recipes/knapping/stone-*.json: chert, granite, andesite, basalt, obsidian,
# peridotite as well; a shale or limestone is not knappable). 19.11 «Проба» Зарево: shale only round the village, «кремня
# нет» — and nobody thought of the spear («лука нет, на охоту не выйду»). So a tool has a third way, of the hard stone
# the body carries, the village stores or its eyes find; flint stays the first when it is known to be near.
HARD_ROCKS = ("chert", "granite", "andesite", "basalt", "obsidian", "peridotite")
HARD_RX = r"^stone-(%s)$" % "|".join(HARD_ROCKS)
HARD_SPARE = 2              # stones of one rock a knapping wants (one laid on the ground, one chipped; the mod: Knapping.cs)


def _hard_carried(ctx):
    """(rock, n): the knappable rock the body carries most of (n stones of it), else (None, 0)."""
    try:
        code, n = ctx.best(HARD_RX)
    except Exception:      # noqa: BLE001
        code, n = None, 0
    return (code.split("-")[1], int(n or 0)) if code else (None, 0)


def _hard_stored(ctx):
    """{rock: n} of the knappable stones in the village's stores (the census)."""
    return {c.split("-")[1]: n for c, n in _stored(ctx, "stone-").items() if c.split("-")[1] in HARD_ROCKS and n > 0}


def _hard_seen(ctx):
    """A knappable rock lying in the open that the body knows: the village's own rock (style), the board's finds
    («rock granite», «stones granite»), what its eyes see (loose stones, a boulder, an outcrop); None."""
    pos = ctx.pos() if hasattr(ctx, "pos") else None
    best = None
    for s in _sight(ctx):
        m = re.match(r"^(?:loosestones|looseboulders|rock|boulder)-(%s)\b" % "|".join(HARD_ROCKS), str(s.get("what") or "")) \
            if isinstance(s, dict) else None
        q = s.get("pos") if m else None
        if m and isinstance(q, list) and pos:
            d = math.dist([q[0], q[-1]], [pos[0], pos[-1]])
            if best is None or d < best[0]:
                best = (d, m.group(1))
    if best:
        return best[1]
    finds = (getattr(ctx, "view", None) or {}).get("finds") or {}
    for key in finds:
        m = re.match(r"^(?:rock|stones) (%s)$" % "|".join(HARD_ROCKS), str(key))
        if m and finds[key]:
            return m.group(1)
    rock = _rock(ctx)
    return rock if rock in HARD_ROCKS else None


def _hard_known(ctx):
    """The rock a tool could be knapped of (carried, stored or known in the open), else None."""
    r, n = _hard_carried(ctx)
    if r:
        return r
    held = _hard_stored(ctx)
    if held:
        return max(held, key=held.get)
    return _hard_seen(ctx)


def _flint_known(ctx):
    """Flint is near: carried, in a store, in the eyes, or a place of it on the board."""
    if _count(ctx, r"^flint$"):
        return True
    try:
        import stocks
        pos, _n = stocks.store_with("=flint", 1, near=ctx.pos())
        if pos:
            return True
    except Exception:      # noqa: BLE001
        pass
    if any(isinstance(s, dict) and re.match(r"^looseflints", str(s.get("what") or "")) for s in _sight(ctx)):
        return True
    return bool(((getattr(ctx, "view", None) or {}).get("finds") or {}).get("flint"))


def _hard_stones_stored(ctx, rt, n):
    held = _hard_stored(ctx)
    for rock in sorted(held, key=held.get, reverse=True):
        d = _routine().store_exact(ctx, "stone-" + rock, max(HARD_SPARE, n))
        if d is not None:
            return d
    return None


def _hard_stones_loose(ctx, rt, n):
    rock = _hard_carried(ctx)[0] or _hard_seen(ctx)        # (more of the rock already carried: `stones what=` looks 48 m round)
    if not rock:
        return None
    return _routine().Deed("tree-hard-" + rock, "собрать камни (%s) с земли — на каменный инструмент" % rock,
                           ["stones", "what=" + rock, "n=%d" % max(4, min(16, n + 2)), "r=48"], ok=r"stone", quiet=True)


tree(Tree("твёрдый камень", ("твёрдый камень", "твердый камень", "камень для тесания", "knappable"), "твёрдый камень для тесания",
          lambda c: _hard_carried(c)[1],
          [Way("со склада", step=_hard_stones_stored),
           Way("собрать с земли", step=_hard_stones_loose, when=lambda c: _hard_known(c) is not None,
               words="твёрдого камня (гранит, андезит, базальт…) на виду нет — найди глазами: `где loosestones-granite`")],
          unit="шт", hidden=True))


def _tool_hard(kind, label):
    """The tool knapped of the hard stone the body carries most of: `tool <kind> stone=<rock>` (the mod takes that rock, lays one
    stone on the ground, knaps the other on it; the game's recipes name the rocks)."""
    def step(ctx, rt, n):
        rock, k = _hard_carried(ctx)
        if not rock or k < HARD_SPARE:
            return None
        return _routine().Deed("tool-%s-%s" % (kind, rock), "сделать каменный %s из камня %s" % (label, rock),
                               ["tool", kind, "stone=" + rock], ok=r"crafted|knapped|made")
    return step


for _id, _kind, _words in (("нож", "knife", ("нож", "ножик", "knife")), ("топор", "axe", ("топор", "axe")),
                           ("копьё", "spear", ("копьё", "копье", "spear")),
                           ("мотыга", "hoe", ("мотыга", "мотыгу", "мотыги", "hoe"))):
    tree(Tree(_id, _words, _id, (lambda kind: lambda c: 1 if _has(c, kind) else 0)(_kind),
              [Way("со склада", step=(lambda kind: lambda c, rt, n: _routine().store_tool(c, kind))(_kind)),
               # flint when it is known near (or no other stone is): the cheapest, as before
               Way("сделать из кремня", needs=[("кремень", 2), ("палки", 1)], step=_tool(_kind, _id),
                   when=lambda c: _flint_known(c) or _hard_known(c) is None),
               # else of a hard stone: the way the body is carrying, the stores hold or its eyes see
               Way("сделать из твёрдого камня", needs=[("твёрдый камень", HARD_SPARE), ("палки", 1)],
                   step=_tool_hard(_kind, _id), when=lambda c: _hard_known(c) is not None,
                   words="кремня и твёрдого камня (гранит, андезит, базальт…) рядом нет")], unit=""))

tree(Tree("огниво", ("огниво", "firestarter"), "огниво", lambda c: _count(c, r"^firestarter"),
          [Way("со склада", step=lambda c, rt, n: _routine().from_store(c, "firestarter", 1)),
           Way("сделать", needs=[("сухая трава", 1), ("палки", 2)],
               step=lambda c, rt, n: _routine().Deed("firestarter", "сделать огниво", ["craft", "what=firestarter", "n=1"],
                                                     ok=r"crafted"))]))


def _rope_step(ctx, rt, n):
    return _routine().Deed("rope", "свить верёвку из верхушек рогоза", ["craft", "what=rope", "n=%d" % max(1, n)], ok=r"crafted")


tree(Tree("верёвка", ("верёвка", "веревка", "верёвки", "rope"), "верёвка", lambda c: _count(c, r"^rope$") + _count(c, r"^flaxtwine$"),
          [Way("со склада", step=_store_first("rope", "flaxtwine")),
           Way("свить из рогоза", needs=lambda c, n: [("верхушки рогоза", 6 * max(1, n))], step=_rope_step)]))


def _pole_step(ctx, rt, n):
    R = _routine()
    d = R.from_store(ctx, "fishingpole-simple-wood", 1)
    if d is not None:
        return d
    return R.Deed("fish-pole", "сделать удочку", ["craft", "what=fishingpole-simple-wood", "n=1"], ok=r"crafted")


tree(Tree("удочка", ("удочка", "удочку", "fishingpole", "снасть"), "удочка", lambda c: _count(c, r"^fishingpole-"),
          [Way("сделать", needs=[("палки", 3), ("верёвка", 3)], step=_pole_step)]))


# ---- fire and food (§3.3) ----

FED_FRESH = 600            # seconds the body's own «campfire at X is burning» stands for «a fire burns here»
FED_RX = re.compile(r"campfire at (-?\d+) (-?\d+) (-?\d+) is burning")


def _fed(r, c, msg):
    """A fire deed done: the fire the body itself lit or fed («campfire at X Y Z is burning») is remembered — the hands
    that just put the wood in know it burns, the eyes may not see it (behind a wall, the look 5 s old)."""
    m = FED_RX.search(str(msg or ""))
    if m and r is not None:
        try:
            r.set_flag("fire-fed", {"pos": [int(m.group(i)) for i in (1, 2, 3)], "t": time.time()})
        except Exception:      # noqa: BLE001
            pass


def _fire_fed(ctx, r=NEAR_FIRE):
    """The fire the body last lit or fed (_fed), fresh and within r of it now, and not seen gone out; None.
    18.11 «Проба» Ярополк (e221): `campfire build=true` reuses any firepit within 16 m (Cooking.cs, no line of sight) — the
    one by the store 48728 112 60721 behind a wall — and said «is burning; fuel 8» each time, while «огонь горит рядом»
    looked for it with the eyes only: the goal never done, 14 deeds in 3 minutes of `campfire` + `взять firewood` (+4)."""
    rt = getattr(ctx, "rt", None)
    try:
        f = rt.flag("fire-fed") if rt is not None else None
    except Exception:      # noqa: BLE001
        f = None
    if not isinstance(f, dict) or time.time() - float(f.get("t") or 0) > FED_FRESH:
        return None
    q, pos = f.get("pos"), ctx.pos() if hasattr(ctx, "pos") else None
    if not (isinstance(q, list) and len(q) >= 3 and pos) or math.dist([q[0], q[-1]], [pos[0], pos[-1]]) > r:
        return None
    for s in _sight(ctx):
        if isinstance(s, dict) and [int(c) for c in (s.get("pos") or [])[:3]] == [int(c) for c in q[:3]] \
                and not str(s.get("what") or "").startswith("firepit-lit"):
            return None             # seen there gone out (or no firepit any more)
    return [int(c) for c in q[:3]]


def _fire_have(ctx):
    return 1 if _fire_near(ctx) or _fire_fed(ctx) else 0


def _light_step(ctx, rt, n):
    pit = _fire_near(ctx, lit=False)
    if not pit:
        return None
    return _routine().Deed("fire-light", "разжечь кострище рядом", ["campfire", "firepit=%d,%d,%d" % tuple(pit), "light=true"],
                           ok=r"burning|lit", quiet=True, done=_fed)


def _build_step(ctx, rt, n):
    return _routine().Deed("fire-build", "сложить и разжечь свой костёр", ["campfire", "build=true", "light=true"],
                           ok=r"burning|lit", quiet=True, done=_fed)


def _hearth_step(ctx, rt, n):
    h = _hearth(ctx)
    pos = ctx.pos() if hasattr(ctx, "pos") else None
    if not h or not pos or math.dist([h[0], h[-1]], [pos[0], pos[-1]]) > HEARTH_NEAR:
        return None
    return _routine().Deed("fire-hearth", "разжечь очаг деревни", ["campfire", "firepit=%d,%d,%d" % tuple(h), "light=true"],
                           ok=r"burning|lit", quiet=True, done=_fed)


tree(Tree("огонь", ("огонь", "костёр", "костер", "развести огонь", "fire"), "огонь горит рядом", _fire_have,
          [Way("разжечь кострище рядом", needs=[("огниво", 1)], step=_light_step,
               when=lambda c: _fire_near(c, lit=False) is not None),
           Way("очаг деревни", needs=[("огниво", 1)], step=_hearth_step, when=lambda c: _hearth(c) is not None),
           Way("сложить свой", needs=[("огниво", 1), ("дрова", 4)], step=_build_step)], state=True))


def _hearth_have(ctx):
    h = _hearth(ctx)
    return 1 if h and [int(c) for c in list(h)[:3]] in (_fire_near(ctx, r=HEARTH_NEAR), _fire_fed(ctx, r=HEARTH_NEAR)) else 0


# The village's hearth as a player gets one (24.11 «Тест-100» e16: Ратибор's «очаг 1» from the elder in Берёзовка, a fresh
# village with no hearth marked and no fire in it — the tree's one way, «разжечь очаг», wanted the hearth's place and
# answered «очаг деревни горит: не знаю, где взять» with a firestarter in his bag): the hearth walked to and lit; none
# marked — the fire at the village's fire place looked for (naves: the board's campfire, else the centre) and marked; none
# there — one built there, lit and marked the village's hearth.
HEARTH_AT = 24              # this near, the campfire order walks the last steps itself (ReachFor); farther — walked to first


def _walk_to(ctx, p, key, label):
    """A walk to [x, z] (or [x, y, z]) when farther than HEARTH_AT, else None."""
    pos = ctx.pos() if hasattr(ctx, "pos") else None
    if not pos:
        return None
    d = math.dist([p[0], p[-1]], [pos[0], pos[-1]])
    if d <= HEARTH_AT:
        return None
    argv = ["goto", "x=%d" % p[0], "z=%d" % p[-1], "near=3"] if d <= 110 else ["travel", "%d,%d" % (p[0], p[-1])]
    return _routine().Deed(key, label, argv, quiet=True)


def _hearth_gone(r, c, msg):
    """The hearth marked is no firepit any more (taken, burnt away): the mark comes off — the next look builds one."""
    if re.search(r"no firepit at", str(msg or "")) and getattr(c, "vid", None) is not None:
        try:
            import village
            village.set_hearth(c.data, c.vid, None, c.id, c.name(c.id) if hasattr(c, "name") else "деревня")
        except Exception:      # noqa: BLE001
            pass


def _hearth_light_step(ctx, rt, n):
    h = _hearth(ctx)
    if not h:
        return None
    walk = _walk_to(ctx, h, "hearth-go", "дойти до очага деревни (%d %d)" % (h[0], h[2]))
    if walk is not None:
        return walk
    return _routine().Deed("fire-hearth", "разжечь очаг деревни", ["campfire", "firepit=%d,%d,%d" % tuple(h), "light=true"],
                           ok=r"burning|lit", quiet=True, done=_fed, fail=_hearth_gone)


def _hearth_place(ctx):
    """[x, z] where the village's fire is or should be (naves.fire_hint), or None."""
    try:
        import naves
        return naves.fire_hint(ctx)
    except Exception:      # noqa: BLE001
        return None


def _hearth_unsought(ctx):
    try:
        import naves
        return not naves.hearth_sought(ctx)
    except Exception:      # noqa: BLE001
        return False


def _hearth_look_step(ctx, rt, n):
    try:
        import naves
        return naves._hearth_mark_step(ctx, rt, n)
    except Exception:      # noqa: BLE001
        return None


HEARTH_BUILT = re.compile(r"campfire at (-?\d+) (-?\d+) (-?\d+)")


def _hearth_build_step(ctx, rt, n):
    spot = _hearth_place(ctx)
    if not spot or getattr(ctx, "vid", None) is None:
        return None
    walk = _walk_to(ctx, spot, "hearth-go", "дойти до места очага деревни (%d %d)" % tuple(spot))
    if walk is not None:
        return walk

    def built(r, c, msg):
        _fed(r, c, msg)
        m = HEARTH_BUILT.search(str(msg or ""))
        if m:
            import village
            village.set_hearth(c.data, c.vid, [int(m.group(i)) for i in (1, 2, 3)], c.id,
                               c.name(c.id) if hasattr(c, "name") else "деревня")
    return _routine().Deed("hearth-build", "сложить и разжечь очаг деревни",
                           ["campfire", "build=true", "light=true", "x=%d" % spot[0], "z=%d" % spot[1]],
                           ok=r"burning|lit", quiet=True, done=built)


tree(Tree("очаг", ("очаг", "очаг деревни", "hearth"), "очаг деревни горит", _hearth_have,
          [Way("разжечь очаг", needs=[("огниво", 1), ("дрова", 2)], step=_hearth_light_step,
               when=lambda c: _hearth(c) is not None),
           Way("найти костёр деревни", step=_hearth_look_step,
               when=lambda c: _hearth(c) is None and _hearth_place(c) is not None and _hearth_unsought(c)),
           Way("сложить очаг деревни", needs=[("огниво", 1), ("дрова", 4)], step=_hearth_build_step,
               when=lambda c: _hearth(c) is None and _hearth_place(c) is not None,
               why=lambda c: "у деревни нет места для очага: ни центра, ни костра на доске")],
          state=True))


def _food_rx():
    return _routine().FOOD


tree(Tree("готовое", ("готовое", "еда", "поесть", "food"), "готовая еда в сумке", lambda c: _count(c, _food_rx().pattern),
          [Way("со склада", step=lambda c, rt, n: _routine().Deed("getfood", "взять еду со склада", ["getfood", "n=%d" % max(2, n)],
                                                                   ok=r"took", quiet=True),
               when=lambda c: getattr(c, "vid", None) is not None or (getattr(c, "view", None) or {}).get("stores"))]))

RAW = r"^((redmeat|bushmeat|poultry)-raw|fishraw-.+)$"
COOKED = r"^((redmeat|bushmeat|poultry)-cooked|fish-.*cooked|fishcooked-.+|cattailroot-cooked|.*root-roasted)"


def _raw_have(ctx):
    R = _routine()
    return _count(ctx, R.RAW_MEAT) + _count(ctx, R.ROOTS)


def _cook_step(ctx, rt, n):
    R = _routine()
    if _count(ctx, R.RAW_MEAT):
        code, k = ctx.best(R.RAW_MEAT)
        return R.Deed("cook-meat", "пожарить сырое (%s ×%d)" % (code, k), ["cook", "what=" + code], night=True,
                      ok=r"roasted (?!nothing)", fail=R.cook_failed)
    if _count(ctx, R.ROOTS):
        return R.Deed("cook-roots", "пожарить корни", ["cook"], night=True, ok=r"roasted (?!nothing)", fail=R.cook_failed)
    return None


tree(Tree("жареное", ("жареное", "жареная", "жарить", "пожарить", "жарка", "roast", "cooked"), "жареное в сумке",
          lambda c: _count(c, COOKED),
          [Way("пожарить своё сырое", needs=lambda c, n: [("сырое", n)], step=_cook_step),
           Way("свой огонь и пожарить", needs=lambda c, n: [("сырое", n), ("огонь", 1)], step=_cook_step)]))


def _roots_step(ctx, rt, n):
    for d in _routine().roots_food(ctx, max(4, n)):
        if d is not None:
            return d
    return None


tree(Tree("сырое", ("сырое", "мясо", "сырое мясо", "raw"), "сырое мясо, рыба или корни", _raw_have,
          [Way("дичь", needs=lambda c, n: [("дичь", n)], when=lambda c: _has(c, "knife") or _count(c, r"^spear-")),
           Way("улов", needs=lambda c, n: [("улов", n)], when=lambda c: _count(c, r"^fishingpole-")),
           Way("корни", step=_roots_step),
           Way("дичь с ножом", needs=lambda c, n: [("нож", 1), ("дичь", n)])]))

def _seeds_step(ctx, rt, n):
    """Seeds from the wild crops round the village (seedwork: the unripe broken while the food holds out, else the ripe;
    25.10), its next deed — the land looked over, a patch looked at, the crops broken (gathered, not sown:
    the tree wants them in the bag; the occupation «семена» sows)."""
    import seedwork
    return next(iter(seedwork.gather(ctx, rt)), None)


tree(Tree("семена", ("семена", "семян", "семечки", "seeds"), "семена для огорода", lambda c: _count(c, r"^seeds-"),
          [Way("с диких овощей и злаков", step=_seeds_step, words="диких культур вокруг не видно")], unit="шт"))

tree(Tree("улов", ("улов", "рыба", "рыбу", "наловить", "fish"), "сырая рыба", lambda c: _count(c, r"^fishraw-"),
          [Way("наловить", needs=[("удочка", 1)],
               step=lambda c, rt, n: _routine().Deed("fish-catch", "наловить рыбы", ["fish", "n=%d" % max(1, n), "bait=auto"],
                                                     quiet=True))]))

tree(Tree("дичь", ("дичь", "охота", "добыча", "game"), "сырое мясо дичи", lambda c: _count(c, r"^(redmeat|bushmeat|poultry)-raw"),
          # (a weapon first — 09.11 «Житница» №75: no hare chased with bare hands; the knife butchers)
          [Way("поохотиться", needs=lambda c, n: ([] if _count(c, r"^(spear-|bow-|sling)") else [("копьё", 1)])
               + ([] if _count(c, r"^knife-") else [("нож", 1)]),
               step=lambda c, rt, n: _routine().Deed("hunt-game", "поохотиться на мелкую дичь", ["hunt", "r=64", "n=%d" % max(1, n)],
                                                     ok=r"^hunted", quiet=True))]))


# (the fired pot and bowl are trees of the crafts, crafttrees.py: from the store, out of a kiln, or formed and fired)
# (the pot's dishes by their names too — 16.11 «Проба» e151: Марфа's «хочу каша», «не знаю такой цели»; a porridge is the
# stew's grain way, macros._porridge)
tree(Tree("похлёбка", ("похлёбка", "похлебка", "суп", "stew", "каша", "уха", "уху", "рагу", "блюдо", "porridge"), "похлёбка в котелке",
          lambda c: _count(c, r"^claypot-[a-z]+-cooked") + _count(c, r"^bowl-.*-meal"),
          [Way("сварить", needs=lambda c, n: [("котелок", 1), ("миска", 1), ("сырое", 2)],
               step=lambda c, rt, n: _routine().Deed("stew", "сварить похлёбку", ["stew"], ok=r"cooked|served|stew"))]))
NEEDS_TOOLS = {}            # a tree with no way from here, what it waits for in words (none now: the crafts are trees)


def armed(ctx):
    """A weapon for game in the bag (a spear, a bow, a sling)."""
    return _count(ctx, r"^(spear-|bow-|sling)") > 0


def spear_way(ctx):
    """Of what a spear is made here, in words — for the hunter without a weapon (huntwork): the stores' spear, the flint, the
    hard stone it carries or knows lying near, else where to look. No bow is no reason not to hunt."""
    if _routine().store_tool(ctx, "spear") is not None:
        return "копьё лежит на складе — взять"
    if _count(ctx, r"^flint$") >= 2 or _flint_known(ctx):
        return "копьё из кремня и палки"
    rock = _hard_known(ctx)
    if rock:
        return "копьё из камня %s (твёрдый, тешется как кремень) и палки" % rock
    return ("кремня и твёрдого камня (гранит, андезит, базальт, обсидиан…) на виду нет — найди: `где кремень`, "
            "`где loosestones-granite` и т. п.; сланец и известняк не тешутся")


def spear_deeds(ctx, rt):
    """The deeds of the next step toward a spear (the tree «копьё»: the store's, of flint, of a hard stone), for a hunter that
    has no weapon — the hunt starts the spear itself instead of stopping (19.11 «Проба»: «лука нет, на охоту не выйду»).
    [] — nothing to be done from here now (no stone, no flint known: spear_way says where to look)."""
    if have(ctx, "копьё") >= 1:
        return []
    return list(run(ctx, rt, "копьё", 1))


# ---- words → a goal ----

def _norm(w):
    return re.sub(r"\s+", " ", str(w or "").strip().lower().replace("ё", "е"))


def _stem(t):
    return t if len(t) <= 3 else t[:max(3, len(t) - 2)]


def _same(w, s):
    """The word w names s: equal, a beginning of it, or every word of s by its stem («сухую траву» — «сухая трава»)."""
    if w == s or (len(w) >= 4 and s.startswith(w)) or (len(s) >= 4 and w.startswith(s)):
        return True
    wt, st = w.split(), s.split()
    return len(wt) == len(st) and all(a.startswith(_stem(b)[:4]) and len(a) >= 3 for a, b in zip(wt, st))


# A command whose aim a tree is (manual.SYNONYMS: one way in for an aim, Пакет К). `supper` chooses the common supper's
# dish — a stew, not a roast (10.11 осмотр команд №8): its tree is the stew's.
COMMAND_TREE = {"getfood": "готовое", "cook": "жареное", "roast": "жареное", "supper": "похлёбка", "copperscout": "самородки", "roots": "сырое",
                "hunt": "дичь", "fish": "улов", "campfire": "огонь", "firewood": "дрова", "kiln": "обжиг",
                "charcoal": "уголь", "digclay": "глина", "smelt": "отливка кирки", "pan": "самородки"}


def _command_tree(w):
    """The tree of a command's word, or of an old word of it (manual.SYNONYMS), or None."""
    canon = w
    try:
        import manual
        for c, olds in manual.SYNONYMS.items():
            if w == c or w in (_norm(o) for o in olds):
                canon = c
                break
    except Exception:      # noqa: BLE001
        pass
    tid = COMMAND_TREE.get(canon)
    return tid if tid in TREES else None


# A building's name is no tree: it is drawn by the village's architect and built from its plan (`construct <kind>` files
# the request; macros._architect_instead). 19.11 «Проба»: the elder asked Забава for a «дровник», `хочу дровник` matched the
# tree «дрова» by its beginning («дрова ×1: со склада») and the woodshed was never asked for.
BUILDINGS = {
    "дровник": "woodshed", "дровяник": "woodshed", "дровница": "woodshed", "поленница под крышей": "woodshed",
    "хижина": "hut", "избушка": "hut", "шалаш": "hut", "дом": "house", "изба": "house", "длинный дом": "longhouse",
    "дом собраний": "longhouse", "амбар": "storehouse", "склад": "storehouse", "сарай": "barn", "хлев": "barn",
    "мастерская": "workshop", "навес": "shelter", "кузня": "smithy", "кузница": "smithy", "навес для печи": "kilnshed",
    "лавка": "stall", "прилавок": "stall", "курятник": "coop", "загон": "pen",
}


def building(word):
    """The construct kind a word names (дровник → woodshed), or None."""
    w = _norm(word)
    for name in sorted(BUILDINGS, key=len, reverse=True):
        if w == name or (len(w) >= 5 and _same(w, name) and w[:5] == name[:5]):
            return BUILDINGS[name]
    return None


def building_words(word, kind):
    return ("«%s» — это постройка, её не делают руками по деревцу: чертёж рисует архитектор деревни. Заявка — "
            "`construct %s` (место — near=x,z, дверь — doorside=n|s|e|w; dry=true — только посмотреть заявку); "
            "готовый план придёт на доску заказом, тогда строй его" % (word, kind))


MATERIAL_RX = re.compile(r"желез|стальн|бронзов|оловянн|висмутов|серебрян|золот|свинцов|цинков|медн")


def find(word, data=None):
    """A word → ("tree", id) | ("building", kind) | ("item", code, label) | ("occupation", key) | None: a tree named
    exactly first, then a building («дровник» is not «дрова»), then the trees by the longest word, the game's things
    (recipebook), the occupations."""
    w = _norm(word)
    if not w:
        return None
    best = None
    for t in TREES.values():
        for s in (t.id,) + tuple(t.words):
            s = _norm(s)
            if _same(w, s):
                rank = (w == s, len(s))         # the word itself first («уголь» is not «угольная яма»), then the longest
                if best is None or rank > best[1]:
                    best = (t.id, rank)
    if best and best[1][0]:
        return ("tree", best[0])
    # A material said in words the tree does not have («кирка железная» is no «медная кирка»: 20.11 «Проба» the goal
    # `хочу кирка железная` began the copper tree): the thing is looked up in the game's book instead
    mat = MATERIAL_RX.search(w)
    if best and mat and mat.group(0) not in _norm(best[0]):
        best = None
    kind = building(w)
    if kind:
        return ("building", kind)
    if best:
        return ("tree", best[0])
    tid = _command_tree(w)
    if tid:
        return ("tree", tid)
    if data is not None:
        try:
            import recipebook
            book = recipebook.load(data)
            code = book.resolve(word)
            return ("item", code, book.label(code))
        except Exception:      # noqa: BLE001 — not a thing of the game (or several): the occupations
            pass
    try:
        import occupation
        e, rest = occupation.find(str(word).split())
        if e is not None and not rest:
            return ("occupation", e["key"])
    except Exception:      # noqa: BLE001
        pass
    return None


def unknown(word, data=None):
    """Why a word is no goal (find() gave None), in words for the resident: the game's things it fits when several do
    (07.11 «Брод» №39: «хочу мешок» → «не знаю такой цели» — the game has a linen sack and two mining bags), else the
    list (`хочу`)."""
    if data is not None:
        try:
            import recipebook
            recipebook.load(data).resolve(word)
        except Exception as e:      # noqa: BLE001
            msg = str(e)
            if "ящик для склада" in msg or isinstance(e, getattr(recipebook, "Natural", ())):
                return msg
            if "несколько" in msg:
                names = [l.strip("- ").split(" [")[0] for l in msg.splitlines()[1:] if l.strip().startswith("-")]
                if names:
                    return "«%s» — в игре это несколько вещей: %s; скажи точнее: хочу %s" % (
                        word, ", ".join(names[:6]), names[0].lower())
    close = close_goals(word)
    return ("не знаю такой цели: «%s»%s — все цели: хочу. `хочу` — вещь или умение (хочу мешок, хочу погреб); дело на время — "
            "`занятие <что>`; пойти куда-то — `go <место>` (места: `places`)" % (
                word, " — близкие: " + ", ".join(close) if close else ""))


def close_goals(word, n=6):
    """The goals and occupations a word is near (e60: Лука's «хочу уйти» — a verb, no goal): by the word's stem, then by
    spelling — the real names, to say what to ask for."""
    import difflib
    w = _norm(word)
    names = {}
    for t in TREES.values():
        for s in (t.id,) + tuple(t.words):
            names.setdefault(_norm(s), "хочу " + t.id)
    try:
        import occupation
        for e in occupation.CATALOG:
            for s in (e["key"],) + tuple(e["aliases"]):
                names.setdefault(_norm(s), "занятие " + e["key"])
    except Exception:      # noqa: BLE001
        pass
    out = []
    if len(w) >= 3:
        stem = w[:max(3, len(w) - 2)]
        out += [v for k, v in names.items() if stem in k.split() or any(p.startswith(stem) for p in k.split())]
    for k in difflib.get_close_matches(w, list(names), n=n, cutoff=0.55):
        out.append(names[k])
    seen = []
    for v in out:
        if v not in seen:
            seen.append(v)
    return seen[:n]


def have(ctx, tid):
    t = TREES.get(tid)
    return t.have(ctx) if t else 0


# ---- the plan: ready() and run() ----

def only_waits(ctx, rt, tid, depth=0, seen=frozenset()):
    """Tree tid has no step now only for a while — a neighbour's answer to its want awaited (ASK_WAIT), or a way whose
    short needs only wait so: the other needs of the way it is under go on meanwhile, the goal is not dropped for it
    (30.10 Железный Брод №16: Велимир's «хочу медный щуп 1 да» — «не выходит отсюда» for the kiln's sticks, asked of the
    neighbours on the board 2 min before; the raw mold, the copper and the crucible in his bag). A way set aside after a
    failure is no wait (it may fail again): that one refuses as before."""
    t = TREES.get(tid)
    if t is None or rt is None or depth > DEPTH or tid in seen:
        return False
    seen = seen | {tid}
    for w in t.ways:
        if not w.usable(ctx):
            continue
        if w.name == ASK_WAY and asking(rt, tid):
            return True
        if _aside(rt, tid, w.name):
            continue                        # (set aside after a failure: no wait — it may fail again; the old refusal)
        try:
            needs = [(nid, k) for nid, k in w.needs(ctx, 1) if have(ctx, nid) < k]
        except Exception:      # noqa: BLE001
            continue
        if needs and all(only_waits(ctx, rt, nid, depth + 1, seen) for nid, k in needs):
            return True
    return False


def _expand(ctx, rt, tid, n, depth, seen):
    """(done, way, missing, leaf, steps): done — there are n; way — the way taken; missing — [(id, n, have)] of every tree
    on the way that is short; leaf — the tree id whose step comes now (None: none can be taken); steps — leaves to go."""
    t = TREES.get(tid)
    if t is None:
        return False, None, [(tid, n, 0)], None, 0
    got = t.have(ctx)
    if got >= n:
        return True, None, [], None, 0
    if depth > DEPTH or tid in seen:
        return False, None, [(tid, n, got)], None, 0
    seen = seen | {tid}
    fallback = waited = None
    for w in t.ways:
        if w.name == ASK_WAY and asking(rt, tid) and ask_covers(ctx, tid, n - got):
            break                           # asked a neighbour, its answer awaited: not the slow way meanwhile
        if not w.usable(ctx) or _aside(rt, tid, w.name):
            continue
        short, leaf, steps, ok, waits = [], None, 0, True, False
        for nid, k in w.needs(ctx, n - got if not t.state else 1):
            d, _, miss, lf, st = _expand(ctx, rt, nid, k, depth + 1, seen)
            if d:
                continue
            short += miss
            steps += st
            if lf is None:
                if only_waits(ctx, rt, nid, depth + 1, seen):
                    waits = waits or nid    # (only waits for an answer: the other needs' leaves meanwhile)
                else:
                    ok = False
            elif leaf is None:
                leaf = lf
        if ok and waits and leaf is None:
            # Nothing else of this way to do now: the answer awaited is its leaf (the goal waits — occupation.w_goal),
            # unless another way goes now.
            if waited is None:
                waited = (False, w.name, [(tid, n, got)] + short, waits, steps + 1)
            continue
        if not ok:
            if fallback is None:
                fallback = (False, w.name, [(tid, n, got)] + short, None, 0)
            continue
        if leaf is None:
            if w.step is None:
                continue
            try:                            # (a step that cannot go now — the store has none — is no way)
                if w.step(ctx, rt, max(1, n - got)) is None:
                    continue
            except Exception:      # noqa: BLE001
                continue
            leaf = tid
        return False, w.name, ([(tid, n, got)] + short), leaf, steps + 1
    return waited or fallback or (False, None, [(tid, n, got)], None, 0)


def _how(ctx, rt, tid, k):
    """How a missing piece is got from here, in a few words: the first of its ways whose step goes now (the store has it,
    the ore to crush lies in the store …), or None. 07.11 «Железный Брод» №42: the plan said «самородки олова 0 из 2» and
    Мирослав gave up the bronze probe «олова в округе нет» — 18 cassiterite lay in the village's basket, the tree's own way
    («раздробить касситерит молотом», the chunks from the store) unsaid."""
    t = TREES.get(tid)
    if t is None:
        return None
    for w in t.ways:
        if w.step is None or not w.usable(ctx):
            continue
        try:
            if w.step(ctx, rt, k) is not None:
                return "можно: %s" % w.name
        except Exception:      # noqa: BLE001
            continue
    for w in t.ways:
        try:
            h = w.hint(ctx) if w.hint else None
        except Exception:      # noqa: BLE001
            h = None
        if h:
            return h
    return None


def ready(ctx, tid, n=1, rt=None):
    """The plan of tree tid ×n in words: {"done", "have", "way", "missing": [(id, n, have)], "leaf", "steps", "words"}."""
    t = TREES.get(tid)
    if t is None:
        return {"done": False, "have": 0, "way": None, "missing": [], "leaf": None, "steps": 0,
                "words": "нет такого деревца: %s" % tid}
    done, way, missing, leaf, steps = _expand(ctx, rt, tid, n, 0, frozenset())
    got = t.have(ctx)
    if done:
        words = "%s: уже есть%s" % (t.title, "" if t.state else " (%d)" % got)
    else:
        parts = []
        for mid, k, h in missing[1:]:
            mt = TREES.get(mid)
            how = _how(ctx, rt, mid, max(1, k - h))
            parts.append("%s %s%s" % (mt.title if mt else mid, "нет" if mt and mt.state else "%d из %d" % (h, k),
                                      " (%s)" % how if how else ""))
        lack = "; не хватает: " + ", ".join(dict.fromkeys(parts)) if parts else ""
        if leaf:
            lt = TREES.get(leaf)
            words = "%s%s: %s%s; способ — %s; сейчас — %s; шагов ≈ %d" % (
                t.title, "" if t.state else " ×%d" % n, "нет" if t.state else "есть %d" % got, lack,
                way,                    # (23.11: who carries it is not said — another's bag is not seen)
                (lt.title if lt else leaf) + (" — жду ответа соседей" if only_waits(ctx, rt, leaf) else ""), steps)
        else:
            why = NEEDS_TOOLS.get(tid)
            words = "%s%s: не выходит отсюда%s%s — %s" % (t.title, "" if t.state else " ×%d" % n, lack,
                                                        " (нужно: %s)" % why if why else "", why_not(ctx, rt, tid, n))
        head = _room_first(ctx, rt, tid) if not leaf or _no_place(ctx) else None
        if head:
            words = head[0] + ". " + words
            if head[1]:
                way, leaf, steps = head[1], ROOM, steps + 1
    return {"done": done, "have": got, "way": way, "missing": missing, "leaf": leaf, "steps": steps, "words": words}


# ---- check the chain before it begins (23.10 «Деревня к железу»: five
# deaths of hunger on the way to copper) ----
# ready() already walks every link: a tool there or a way to it (a neighbour's too), a recipe the game knows, the raw
# stuff the resident has seen; a link that does not go from here refuses the goal in words. What it does not weigh is the
# body: a long chain eats. Its steps × STEP_MIN real minutes at the server's day (48 min) and the resident's pace of
# hunger give the satiety it takes; the belly over SAT_FEED and the food in the bag are what it has. Short — food first
# (a tree of food goes before the goal: from the store, else roasted of what it can get); short by more than half and no
# food to be had — not begun.
STEP_MIN = 3.0              # real minutes a step of a chain takes, about (30.10 Железный Брод: медная кирка, 11 in 29 min)
LONG = 5                    # steps from this many on: the chain is weighed for food
FOOD_TREES = ("готовое", "жареное", "сырое", "улов", "дичь", "корни", "похлёбка", "семена")
FIRST_MIN, FIRST_MAX = 2, 8     # pieces of food put first
PIECE = 150                 # satiety of a piece of food, about (a roasted root 100, meat 280)
NIGHT_AT = 20.0             # the game's hour the body goes to sleep, about (mind: night)


def chain_check(ctx, tid, n=1, rt=None, plan=None):
    """The body weighed against the chain of tree tid ×n: {"steps", "minutes", "need", "own", "first": (food tree, k) or
    None, "refuse": words or None, "words": the check in words ("" for a short chain or food)}."""
    plan = plan if plan is not None else ready(ctx, tid, n, rt)
    steps = int(plan.get("steps") or 0)
    out = {"steps": steps, "minutes": 0, "need": 0, "own": 0, "first": None, "refuse": None, "words": ""}
    if plan.get("done") or steps < LONG or tid in FOOD_TREES:
        return out
    import foodbudget
    import lifetree
    minutes = steps * STEP_MIN
    hours = minutes * 0.5                   # game hours (occupation.GAME_HOURS_PER_MIN)
    pace = foodbudget.paces(getattr(ctx, "data", None) or ".").get(str(getattr(ctx, "id", "")), 1.0)
    need = int(foodbudget.DAILY * pace * hours / 24.0)
    body = ctx.body() or {}
    try:
        sat, smax = float(body.get("sat") or 0), float(body.get("satMax") or 1500)
    except (TypeError, ValueError):
        sat, smax = 0.0, 1500.0
    bag = sum(foodbudget.value(i.get("code")) * int(i.get("n") or 1) for i in body.get("bag") or [] if isinstance(i, dict))
    own = int(max(0.0, sat - lifetree.SAT_FEED * smax) + bag)
    out.update(minutes=int(minutes), need=need, own=own)
    said = ["цепочка ≈%d шагов (≈%d мин, ≈%d ч игры)" % (steps, minutes, hours)]
    if own >= need:
        said.append("еды хватит (нужно ≈%d сытости, есть ≈%d)" % (need, own))
    else:
        k = max(FIRST_MIN, min(FIRST_MAX, int(math.ceil((need - own) / float(PIECE)))))
        food = None
        if lifetree.store_food(ctx):
            food = ("готовое", k)
        else:
            p = ready(ctx, "жареное", k, rt)
            if p.get("leaf"):
                food = ("жареное", k)
        if food:
            t = TREES.get(food[0])
            out["first"] = food
            said.append("еды не хватит (нужно ≈%d сытости, есть ≈%d) — сначала еда: %s ×%d" % (
                need, own, t.title if t else food[0], k))
        elif own * 2 < need:
            out["refuse"] = ("еды на эту цепочку не хватит (нужно ≈%d сытости, есть ≈%d), а добыть её отсюда не выходит — "
                             "%s. Сначала еда: рыбалка, охота, корни, собирательство или попросить у соседей" % (
                                 need, own, why_not(ctx, rt, "жареное", k)))
            said.append(out["refuse"])
        else:
            said.append("еды впритык (нужно ≈%d сытости, есть ≈%d), добыть отсюда нечем — по дороге есть своё" % (need, own))
    try:
        h = ctx.hour()
    except Exception:      # noqa: BLE001
        h = None
    try:                                    # (no sleep in this world: the night is no break of the way — 17.11 №3)
        import mind
        sleeps = not mind.need_off(None, "rest")
    except Exception:      # noqa: BLE001
        sleeps = True
    if sleeps and h is not None and 6 <= h < NIGHT_AT and h + hours > NIGHT_AT:
        said.append("ночь застанет в пути (сейчас %d:00, до ночи ≈%d ч) — тело уснёт и потом вернётся к цели" % (
            h, NIGHT_AT - h))
    out["words"] = "Проверка цепочки: " + "; ".join(said)
    return out


ROOM = "место в сумке"


def _bag_full(ctx, tid):
    rt_ = TREES.get(ROOM)
    return tid != ROOM and rt_ is not None and not rt_.have(ctx)


def _no_place(ctx):
    try:
        return ctx.used() >= 16
    except Exception:      # noqa: BLE001
        return False


def _room_first(ctx, rt, tid):
    """The bag full and the tree goes nowhere from here: (words for the first line, the way that makes room or None) —
    26.10 Железный Брод: Забава 16 of 16, the stores full, the copper ×47 in the basket 3 m off, and the tree's words
    «со склада: шаг отсюда не идёт» far down the line. None when the bag has room."""
    if not _bag_full(ctx, tid):
        return None
    try:
        used = ctx.used()
    except Exception:      # noqa: BLE001
        used = 16
    try:
        import occupation
        full = occupation.stores_room(ctx)[1]
    except Exception:      # noqa: BLE001
        full = None
    d, way, _miss, leaf, _st = _expand(ctx, rt, ROOM, 1, 0, frozenset())
    said = "Сумка полна (%d из 16)%s" % (used, ", склады полны (%s)" % full if full else "")
    if leaf:
        return "%s — сначала место: %s" % (said, way), way
    return "%s — места не сделать: %s" % (said, why_not(ctx, rt, ROOM, 1)), None


def why_not(ctx, rt, tid, n=1, depth=0, seen=frozenset()):
    """Why tree tid has no step from here, in words (25.10 Железный Брод: «не выходит отсюда» with no reason): its ways
    one by one — not now, set aside till when and what came of it, the need that is stuck (and why that one is), a step
    that does not go from here."""
    t = TREES.get(tid)
    if t is None:
        return "нет такого деревца: %s" % tid
    if depth > DEPTH or tid in seen:
        return "%s: по кругу" % t.title
    seen = seen | {tid}
    got = t.have(ctx)
    out = []
    for w in t.ways:
        if not w.usable(ctx):
            said = None
            if w.why is not None:
                try:
                    said = w.why(ctx)
                except Exception:      # noqa: BLE001 — the plain words then
                    said = None
            out.append(said or ("у соседей по деревне нет" if w.name == ASK_WAY else "«%s» сейчас не годится" % w.name))
            continue
        if _aside(rt, tid, w.name):
            until = (rt.st.get("aside") or {}).get(_key(tid, w.name), 0)
            said = ((rt.st.get("flags") or {}).get("why-" + _key(tid, w.name)) or "").strip()
            if w.name == ASK_WAY:
                out.append("%s; жду до %s" % (said or "попросил(а) у соседей", time.strftime("%H:%M", time.localtime(until))))
                continue
            out.append("«%s» не вышло, снова — после %s%s" % (w.name, time.strftime("%H:%M", time.localtime(until)),
                                                             ": " + said if said else ""))
            continue
        stuck = None
        for nid, k in w.needs(ctx, max(1, n - got) if not t.state else 1):
            if have(ctx, nid) >= k:
                continue
            d, _, _, lf, _ = _expand(ctx, rt, nid, k, depth + 1, seen)
            if not d and lf is None:
                nt = TREES.get(nid)
                stuck = "нужно %s — %s" % (nt.title if nt else nid, why_not(ctx, rt, nid, k, depth + 1, seen))
                break
        if stuck:
            out.append(stuck)
            continue
        if w.name == ASK_WAY and rt is not None:
            out.append(((rt.st.get("flags") or {}).get("why-" + _key(tid, w.name)) or w.words).strip())
            continue
        if not w.words and w.name.startswith("со склада"):
            out.append(store_why(ctx, rt, tid))
            continue
        out.append(w.words or "«%s»: шаг отсюда не идёт" % w.name)
    return "; ".join(dict.fromkeys(out[:5])) or "способов нет"


def store_why(ctx, rt, tid):
    """The words of _store_why, made by what the resident knows of the stores (storeknow.words, 22.11): they are only
    words — the step itself was looked for in the census."""
    try:
        import storeknow
        data, bot = ctx.data, ctx.id
    except Exception:      # noqa: BLE001 — a ctx of no resident (tests): as it is
        return _store_why(ctx, rt, tid)
    with storeknow.words(data, bot):
        return _store_why(ctx, rt, tid)


def _none_known(ctx):
    """«со склада» with none of it in what the words may tell: not «нет» but how much it knows; the full bag all the same."""
    import storeknow
    said = "«со склада»: %s" % storeknow.absent_for(ctx.data, ctx.id)
    try:
        if ctx.used() >= 16:
            said += "; и сумка полна (%d из 16) — сначала место" % ctx.used()
    except Exception:      # noqa: BLE001
        pass
    return said


def _store_why(ctx, rt, tid):
    """Why «со склада» does not go, in words: the census old, none in the village's stores, there but the bag full, put
    aside after a failure (26.10 Железный Брод: «со склада: шаг отсюда не идёт» for the sticks and the reed tops that lay in
    the basket 3 m off — Забава's bag 16 of 16)."""
    rx = _tree_rx(tid)
    try:
        import stocks
        cen = stocks.census(ctx.data)
        age = time.time() - float(cen.get("ts") or 0)
        if not cen or age > stocks.STALE:
            return "«со склада»: перепись складов старая (%d мин) — что там лежит, не знаю (census-now)" % (age // 60)
        if rx is None:
            return _none_known(ctx)
        a = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
        hits = []
        for st in a.get("stores") or []:
            k = sum(int(n) for code, n in (st.get("items") or {}).items() if re.search(rx, str(code).split(":")[-1]))
            if k:
                hits.append((k, st.get("pos")))
    except Exception:      # noqa: BLE001
        return "«со склада»: шаг отсюда не идёт (склады не прочесть)"
    if not hits:
        try:
            return _none_known(ctx)
        except Exception:      # noqa: BLE001
            return "«со склада»: не знаю, есть ли"
    k, pos = max(hits, key=lambda h: h[0])
    at = "у %s" % " ".join(str(v) for v in (pos or [])[:3])
    try:
        if ctx.used() >= 16 and not ctx.count(rx):
            return "«со склада»: есть ×%d %s, но сумка полна (%d из 16) — сначала место" % (k, at, ctx.used())
    except Exception:      # noqa: BLE001
        pass
    flags = (rt.st.get("flags") or {}) if rt is not None else {}
    late = [v for key, v in flags.items() if key.startswith("nostore-") and isinstance(v, (int, float)) and v > time.time()
            and re.search(rx, key[len("nostore-"):])]
    if late:
        return "«со склада»: есть ×%d %s, но склад отложен после неудачи до %s" % (
            k, at, time.strftime("%H:%M", time.localtime(max(late))))
    return "«со склада»: есть ×%d %s, но взять не вышло (склад чужой или путь не найден)" % (k, at)


# A deed's `later` (crafttrees.py): "wait" — slow work of its own going on (a kiln, a charcoal pit burns): the next needs
# of the same way first, the wait last; "batch" — a kiln that is not full yet: one more raw piece formed now goes in with
# it (a crucible and a pot fired together, §3.4 «партией»), any other deed after it (the kiln burns while one gathers).
LATER = ("batch", "wait")


def _in_order(sub, later):
    """The deeds of a need (sub) with those put off (later): a forming first, then the batches, the rest, the waits."""
    batch = [d for d in later if getattr(d, "later", None) == "batch"]
    wait = [d for d in later if getattr(d, "later", None) != "batch"]
    if sub and (getattr(sub[0], "argv", None) or [""])[0] == "form":
        return sub + batch + wait
    return batch + sub + wait


def run(ctx, rt, tid, n=1, _depth=0, _seen=frozenset(), _room=True):
    """The deeds of tree tid ×n now: the nearest leaf of the first way that can go first, then those of the next ways
    (the consumer takes the first usable — the routine's aside, claims). Nothing when it is there already."""
    t = TREES.get(tid)
    if t is None or _depth > DEPTH or tid in _seen:
        return
    got = t.have(ctx)
    if got >= n:
        return
    if _room and _depth == 0 and _bag_full(ctx, tid):
        # the bag tight: what the tree has from here, else room made; not a place free at all: room first — a take, a
        # cut, a pan would not go in (_room_first)
        order = ((ROOM, 1), (tid, n)) if _no_place(ctx) else ((tid, n), (ROOM, 1))
        for one, k in order:
            got_any = False
            for d in run(ctx, rt, one, k, 0, _seen, _room=False):
                got_any = True
                yield d
            if got_any:
                return
        return
    seen = _seen | {tid}
    for w in t.ways:
        if w.name == ASK_WAY and asking(rt, tid) and ask_covers(ctx, tid, n - got):
            # Asked a neighbour, its answer awaited: not the slow way of its own meanwhile (25.10 Железный Брод: Забава's
            # coal asked of Мирослав ×7 — and while she waited the tree laid a charcoal pit of her own, dug its soil)
            return
        if not w.usable(ctx) or _aside(rt, tid, w.name):
            continue
        blocked = False
        later = []                      # deeds that may wait for the next needs (LATER)
        for nid, k in w.needs(ctx, n - got if not t.state else 1):
            if have(ctx, nid) >= k:
                continue
            sub = list(run(ctx, rt, nid, k, _depth + 1, seen))
            if not sub:
                blocked = True
                if only_waits(ctx, rt, nid, _depth + 1, seen):
                    continue                # it waits (an answer, a short aside): the next need meanwhile (№16)
                break
            blocked = True              # (its own step after the need is met: the next look)
            if all(getattr(d, "later", None) for d in sub):
                later += sub            # a kiln burns, or one not full yet: the next need meanwhile
                continue
            for d in _in_order(sub, later):
                yield d
            later = []
            break
        for d in _in_order([], later):
            yield d
        if blocked:
            continue
        if w.step is not None:
            d = _wrap(w.step(ctx, rt, n - got), rt, tid, w.name)
            if d is not None:
                yield d


def step(ctx, rt, tid, n=1):
    """The tree's own step now (no needs gone after): the first way whose needs are met and whose step can go — the one
    implementation of a roast, a fish, a hunt, a getfood for whoever calls (the survival tree's «Еда»). None: none."""
    t = TREES.get(tid)
    if t is None:
        return None
    for w in t.ways:
        if w.step is None or not w.usable(ctx) or _aside(rt, tid, w.name):
            continue
        if any(have(ctx, nid) < k for nid, k in w.needs(ctx, n)):
            continue
        d = w.step(ctx, rt, n)
        if d is not None:
            return _wrap(d, rt, tid, w.name)
    return None


# A thing's code → the tree that gets it (for `дело`'s raw leaves, Пакет Ж: workplan_runtime.prepare asks leaf()).
CODE_TREE = ((r"^stick$", "палки"), (r"^flint$", "кремень"), (r"^drygrass$", "сухая трава"), (r"^cattailtops$", "верхушки рогоза"),
             (r"^log(-placed-.*)?$", "брёвна"), (r"^firewood", "дрова"), (r"^firestarter", "огниво"),
             (r"^(rope|flaxtwine)$", "верёвка"), (r"^fishingpole-", "удочка"), (r"^knife-", "нож"), (r"^axe-", "топор"),
             (r"^spear-", "копьё"), (r"^fishraw-", "улов"), (r"^(redmeat|bushmeat|poultry)-raw$", "дичь"))


def tree_of(code):
    c = str(code or "").split(":")[-1]
    return next((tid for rx, tid in CODE_TREE if re.match(rx, c)), None)


def leaf(ctx, item, n=1):
    """The deed now towards n of the thing item (a code) by its tree — the nearest leaf, which may be a need of it (a
    knife before the dry grass); None when no tree gets it or none can go (the caller gathers as before)."""
    tid = tree_of(item)
    if tid is None:
        return None
    for d in run(ctx, getattr(ctx, "rt", None), tid, max(1, int(n or 1))):
        return d
    return None


def signal(ctx, ids, rt=None):
    """«можно» (1–2 steps), «почти» (a way, more steps), «далеко» (no way from here) of the trees given: [(id, mark, words)]."""
    out = []
    for tid in ids:
        p = ready(ctx, tid, 1, rt)
        if p["done"]:
            continue
        mark = "можно" if p["leaf"] and p["steps"] <= 2 else "почти" if p["leaf"] else "далеко"
        out.append((tid, mark, p["words"]))
    return out


# ---- a neighbour of its village carries it (25.10 Железный Брод: Мирослав's «хочу уголь 47» stuck on «кремень 1 из 2 —
# со склада: шаг отсюда не идёт; с земли не вышло», with 39 flints in the bags of the village and no store at all): the
# last way of a thing — asked on the board (village.post_want); the neighbour's body gives by itself what it does not
# keep for its own work (routine.gives — for a soul too: lifetree). What the village knows of each other's bags, as
# `люди` does.
# tree → (the bag's code, the want's item, what a neighbour keeps: not asked of one who has no more than that). «глина» is
# red or blue: the fire clay is kept (materials.py), and routine.gives hands red/blue for a want of «clay-».
ASK = {"палки": (r"^stick$", "stick", 0), "кремень": (r"^flint$", "flint", 0), "сухая трава": (r"^drygrass$", "drygrass", 8),
       "верхушки рогоза": (r"^cattailtops$", "cattailtops", 0), "брёвна": (r"^log-placed-", "log-placed-", 0),
       "дрова": (r"^firewood$", "firewood", 6), "огниво": (r"^firestarter", "firestarter", 1), "верёвка": (r"^rope$", "rope", 0),
       "глина": (r"^clay-(red|blue)$", "clay-", 0), "лопата": (r"^shovel-", "shovel", 1), "нож": (r"^knife-", "knife", 1),
       "топор": (r"^axe-", "axe", 1), "мотыга": (r"^hoe-", "hoe", 1), "уголь": (r"^charcoal$", "charcoal", 0)}
# The building materials (16.11): a neighbour's saw is lent as any tool; planks, stones, cobblestone asked for.
ASK.update({"пила": (r"^saw-", "saw", 0), "доски": (r"^plank-", "plank-", 0), "камень": (r"^stone-[a-z]+$", "stone-", 0),
            "булыжник": (r"^cobblestone-[a-z]+$", "cobblestone-", 0)})
# A neighbour's before a slow way of one's own (25.10 Железный Брод: coal in the neighbours' bags, a pit of hours).
ASK_BEFORE = {"уголь": "своя угольная яма"}
# Fired molds and crucibles pass from hand to hand (27.10 Железный Брод: the copper axe went Ратмир → Забава → Лада, four
# fired axe molds in the village, and Лада's tree went to her empty kiln, then formed a new one): a neighbour's before
# one's own kiln.
for _tool, _gen in (("pickaxe", "кирки"), ("axe", "топора"), ("shovel", "лопаты"), ("hoe", "мотыги"), ("hammer", "молота"),
                    ("prospectingpick", "щупа")):
    _rx = r"^toolmold-[a-z]+-fired-%s$" % _tool
    ASK["форма " + _gen] = (_rx, _rx, 0)
    ASK_BEFORE["форма " + _gen] = "из своей печи"
# A spare prospecting pick of a neighbour before a cast of one's own (30.10 Железный Брод №15: the deep mine's need —
# one pick per neighbour is his own: a soul keeps its tool, routine.gives).
ASK["медный щуп"] = (r"^prospectingpick-", "prospectingpick", 1)
ASK_BEFORE["медный щуп"] = "насадить на рукоять"
ASK["тигель"] = (r"^crucible-[a-z]+-fired$", r"^crucible-[a-z]+-fired$", 0)
ASK_BEFORE["тигель"] = "из своей печи"
# A neighbour's hammer and pickaxes before a cast of one's own (08.11 «Брод» №66: «в деревне всё общее» — the
# hammer in Мирослав's bag, Велимир's copper ore uncrushed, «не знаю, где взять»): the holder gives what its own goal does
# not hold (routine.gives — goal_holds), its one tool a soul keeps unless the giver has two.
ASK["медный молот"] = (r"^hammer-", "hammer", 0)
ASK_BEFORE["медный молот"] = "насадить на рукоять"
ASK["медная кирка"] = (r"^pickaxe-(copper|gold|silver|tinbronze|bismuthbronze|blackbronze|iron|steel)$", "pickaxe", 1)
ASK_BEFORE["медная кирка"] = "насадить на рукоять"
ASK_WAY = "у соседа"
ASK_WAIT = 600              # seconds the goal waits for the neighbours' answer to its want before it asks again
ASK_TIMES = 3               # asked so many times within ASK_SPAN and not given: not asked again for now
ASK_SPAN = 5400


HELD_TTL = 60               # seconds a neighbour's held count (its goal, its deed, its building) is taken as known
_HELD = {}


def held_by(ctx, r, rx):
    """How many of rx the resident r keeps for its own goal, deed or begun building — what its routine.gives does not
    give (08.11 «Брод» №68: Мирослав's 11 charcoal all held by his «anvil-tinbronze» deed and his forge; Велимир's tree
    said «есть у Мирослав ×11», asked, got nothing, and only then turned to a pit of its own). 0 when not known."""
    try:
        code, have = ctx.best(rx, r)
    except Exception:      # noqa: BLE001
        return 0
    if not code or not have:
        return 0
    import stocks
    key = (getattr(ctx, "data", None), int(r), code, stocks.scope_key())
    hit = _HELD.get(key)
    if hit and time.time() - hit[0] < HELD_TTL:
        return hit[1]
    n = 0
    try:
        import ctl
        import occupation
        import routine
        import workbridge
        rc = routine.Ctx(ctx.data, int(r), ctl.bots_list())
        n = int(occupation.goal_holds(ctx.data, int(r), [code], rc).get(code, 0) or 0)
        n = max(n, int((workbridge.required(rc) or {}).get(code) or 0))
    except Exception:      # noqa: BLE001 — not known: nothing held, as before
        n = 0
    _HELD[key] = (time.time(), n)
    return n


def holders(ctx, rx, keep=0):
    """[(name, id, spare)] of the other residents of its place who carry it over `keep` and over what their own goal,
    deed or building holds (held_by), the most first."""
    try:
        res = list(ctx.residents())
    except Exception:      # noqa: BLE001
        return []
    out = []
    for r in res:
        if r == ctx.id:
            continue
        try:
            k = int(ctx.count(rx, r) or 0)
        except Exception:      # noqa: BLE001
            k = 0
        if k > keep:
            k -= held_by(ctx, r, rx)
        if k > keep:
            out.append((ctx.name(r), r, k - keep))
    return sorted(out, key=lambda x: -x[2])


def holders_words(ctx, tid):
    """«Велимир ×9, Тихомир ×8»: who of its village has the tree's thing to spare."""
    a = ASK.get(tid)
    return ", ".join("%s ×%d" % (h[0], h[2]) for h in holders(ctx, a[0], a[2])[:3]) if a else ""


def _asked(rt, tid):
    if rt is None:
        return []
    now = time.time()
    return [t for t in ((rt.st.get("flags") or {}).get("asked-" + tid) or []) if now - float(t) < ASK_SPAN]


def ask_covers(ctx, tid, k):
    """The neighbours' spare of the tree's thing makes up k: worth waiting for their answer; short of it, one's own slow
    way goes on meanwhile (27.10 Железный Брод: Ратмир's «хочу уголь 24» — Тихомир ×9 to spare, the own pit held back
    for the answer and the goal not set at all; the village's coal 9, a casting 11)."""
    a = ASK.get(tid)
    if not a:
        return True
    try:
        return sum(h[2] for h in holders(ctx, a[0], a[2])) >= k
    except Exception:      # noqa: BLE001
        return True


def asking(rt, tid):
    """Its want for the tree's thing posted within ASK_WAIT: the answer is awaited."""
    asked = _asked(rt, tid)
    return bool(asked) and time.time() - float(asked[-1]) < ASK_WAIT


def awaited(ctx, rt):
    """[tree title] of its asks on the board whose answer is awaited now and not come yet (asking, and short still)."""
    return [TREES[tid].title for tid in awaited_ids(ctx, rt)]


def awaited_ids(ctx, rt):
    """[tree id] of the same."""
    if rt is None:
        return []
    out = []
    for k in list((rt.st.get("flags") or {}).keys()):
        if not k.startswith("asked-"):
            continue
        tid = k[len("asked-"):]
        if tid in TREES and asking(rt, tid):
            a = ASK.get(tid)
            try:
                short = a is None or not _count(ctx, a[0])
            except Exception:      # noqa: BLE001
                short = True
            if short:
                out.append(tid)
    return out


def _ask_way(tid, rx, item, keep):
    def step(ctx, rt, n):
        names = holders_words(ctx, tid)
        if not names:
            return None
        if len(_asked(rt, tid)) >= ASK_TIMES:
            rt.st.setdefault("flags", {})["why-" + _key(tid, ASK_WAY)] = "просил(а) %d раза — не дали" % ASK_TIMES
            return None

        def post(cx, rt=rt, n=n, names=names):
            import village
            village.post_want(cx.data, cx.id, cx.name(cx.id), item, int(n), "для «%s»" % TREES[tid].title)
            if rt is not None:
                _set_aside(rt, tid, ASK_WAY, ASK_WAIT)
                flags = rt.st.setdefault("flags", {})
                flags["why-" + _key(tid, ASK_WAY)] = "попросил(а) на доске ×%d" % n
                flags["asked-" + tid] = _asked(rt, tid) + [round(time.time())]
        return _routine().Deed("ask-" + re.sub(r"[^a-z]+", "-", item).strip("-"), "попросить у соседей %s ×%d" % (TREES[tid].title, n),
                               fn=post, night=True)
    def needs(ctx, n):
        # Room for it first: a full bag with none of it takes nothing (25.10 Железный Брод: Забава's «дайте сухой
        # травы» — «Забава's bag is full: nothing handed over», twice, from Велимир and Мирослав).
        if not _count(ctx, rx):
            try:
                import crafttrees
                if not crafttrees.bag_room(ctx, 1):
                    return [("место в сумке", 1)]
            except Exception:      # noqa: BLE001
                pass
        return []
    return Way(ASK_WAY, needs=needs, step=step, when=lambda c: bool(holders(c, rx, keep)), words="у соседей — спросить вслух (что в чужих сумках, не видно)")


def add_ask_ways():
    """«у соседа» into the trees of ASK (and the copper way): again at the end of crafttrees — imported first, it has its
    trees registered only after this module ran (27.10: the mold trees had no «у соседа» in that order)."""
    for tid, (rx, item, keep) in ASK.items():
        if tid in TREES and not any(w.name == ASK_WAY for w in TREES[tid].ways):
            ways = TREES[tid].ways
            at = next((i for i, w in enumerate(ways) if w.name == ASK_BEFORE.get(tid)), len(ways))
            ways.insert(at, _ask_way(tid, rx, item, keep))
    for tid, copper in (("топор", "медный топор"), ("лопата", "медная лопата"), ("мотыга", "медная мотыга")):
        if tid in TREES and copper in TREES and not any(w.name == COPPER_WAY for w in TREES[tid].ways):
            TREES[tid].ways.append(Way(COPPER_WAY, needs=[(copper, 1)]))


# The copper tool last: only when the stone one is not to be had (no flint known, none in the store, none to ask for).
COPPER_WAY = "медный, если из кремня нельзя"
add_ask_ways()


def waiting(ctx):
    """Its own want on the board for a tree's thing, posted within ASK_WAIT: what it waits for, in words, else None."""
    now = time.time()
    items = {a[1]: tid for tid, a in ASK.items()}
    for w in (getattr(ctx, "view", None) or {}).get("wants") or []:
        if str(w.get("for")) == str(ctx.id) and w.get("item") in items and now - float(w.get("at") or 0) < ASK_WAIT:
            return "жду от соседей: %s ×%s" % (TREES[items[w["item"]]].title, w.get("n"))
    return None



# ---- what the goal in hand needs of the bag: not thrown away (25.10 Железный Брод: Забава, «хочу медная кирка да», threw
# out her 11 dry grass and the firewood for room, then asked the neighbours for dry grass for the kiln) ----

def needed(ctx, tid, n=1, depth=0, seen=frozenset(), out=None):
    """{tree id: n} of the trees under tid's ways (all of them, the alternatives too: what may be wanted on the way). The
    needs of one way add up — the kiln's 8 sticks, the haft's 1 and the tongs' 6 are 15 (30.10 Железный Брод №17: by the
    most of them, 8, Велимир's «место в сумке» gave away 2 of the 10 sticks just brought him for his «медный щуп», and
    8 of his dry grass); alternatives take the most; a need there is already (a crucible in the bag) counts itself only,
    not what it would be made of.
    Counted once per look (the ctx): keep_for asks it for every code of the bag, and a full bag asks it again from inside
    a tree's own look (a way «со склада» → room_first → bagtidy → goal_holds → keep_for) — 23.11.2026 «Проба»: Лука with a
    full bag and the big store's long list stood the heads' loop of the whole service for over 15 minutes."""
    memo = None
    if depth == 0 and not seen:
        try:
            memo = ctx.__dict__.setdefault("_needed_memo", {})
        except AttributeError:
            memo = None
    key = (tid, int(n or 1))
    if memo is not None and key in memo:
        got = memo[key]
    else:
        got = _needed(ctx, tid, n, depth, seen)
        if memo is not None:
            memo[key] = got
    if out is None:
        return dict(got)
    for k, v in got.items():
        out[k] = max(out.get(k, 0), v)
    return out


def _needed(ctx, tid, n, depth, seen):
    t = TREES.get(tid)
    if t is None or depth > DEPTH or tid in seen:
        return {}
    best = {}
    for w in t.ways:
        if w.name == ASK_WAY:
            continue
        try:
            ns = w.needs(ctx, max(1, n))
        except Exception:      # noqa: BLE001
            continue
        way = {}
        for nid, k in ns:
            sub = {nid: int(k)} if have(ctx, nid) >= k else _needed(ctx, nid, k, depth + 1, seen | {tid})
            for key, v in sub.items():
                way[key] = way.get(key, 0) + v
        for key, v in way.items():
            best[key] = max(best.get(key, 0), v)
    best[tid] = max(best.get(tid, 0), int(n))
    return best


def _tree_rx(tid):
    if tid in ASK:
        return ASK[tid][0]
    return next((rx for rx, t in CODE_TREE if t == tid), None)


# What a tree's thing is made of where its way names no need (the copper nuggets' «раздробить руду молотом» takes the ore
# in the bag, as it finds it): tree → the tree of its raw thing, kept while the thing is short (01.11 Железный Брод №35:
# Мирослав's «бронзовая кирка» took 5 chunks of copper ore and «место в сумке» gave them to Милава). crafttrees fills it.
RAW_OF = {}


def needed_now(ctx, tid, n=1):
    """needed() over the way the plan takes now only (ready's way: the first that goes from here), not every way of the
    goal's tree: 24.11 «Тест-100» e14 — Будимир's «топор ×1», knapped of flint, held 64 sticks and 16 flint for the copper
    axe's way (its charcoal pits, the mold's kiln) and refused his neighbours the sticks he had over. Below that way its
    needs keep every alternative (what may be wanted on the way, needed()). No way goes now — all of needed()."""
    memo = None
    try:
        memo = ctx.__dict__.setdefault("_needed_now_memo", {})
    except AttributeError:
        pass
    key = (tid, int(n or 1))
    if memo is not None and key in memo:
        return dict(memo[key])
    # Not again from inside its own plan: _expand → usable → holders → goal_holds → keep_for came back here with the same
    # goal, and again, hundreds deep (24.11 «Тест-100», Липняк: one resident's poll stood over 5 minutes and its whole
    # village with it). Inside — needed(), as before e14.
    busy = _NEEDED_NOW_BUSY.__dict__.setdefault("keys", set())
    if key in busy:
        return dict(needed(ctx, tid, n))
    busy.add(key)
    try:
        return _needed_now(ctx, tid, n, memo, key)
    finally:
        busy.discard(key)


_NEEDED_NOW_BUSY = threading.local()


def _needed_now(ctx, tid, n, memo, key):
    got = None
    t = TREES.get(tid)
    if t is not None:
        try:
            _done, way, _miss, leaf, _st = _expand(ctx, getattr(ctx, "rt", None), tid, max(1, int(n or 1)), 0, frozenset())
        except Exception:      # noqa: BLE001
            way = leaf = None
        w = next((w for w in t.ways if w.name == way), None) if way else None
        if w is not None and leaf is not None:
            got = {}
            try:
                for nid, k in w.needs(ctx, max(1, int(n or 1))):
                    sub = {nid: int(k)} if have(ctx, nid) >= k else needed(ctx, nid, k)
                    for kk, v in sub.items():
                        got[kk] = got.get(kk, 0) + v
            except Exception:      # noqa: BLE001
                got = None
            if got is not None:
                got[tid] = max(got.get(tid, 0), int(n or 1))
    if got is None:
        got = needed(ctx, tid, n)
    if memo is not None:
        memo[key] = got
    return dict(got)


def keep_for(ctx, tid, n, code):
    """(tree, how many it needs, words) if the goal tid ×n needs the thing of this code, else None — the raw thing of a
    need too (RAW_OF), as many as the need is short."""
    code = str(code or "").split(":")[-1].lstrip("=")
    raw = None
    for nid, k in needed_now(ctx, tid, n).items():
        rx = _tree_rx(nid)
        if rx and nid != tid and TREES.get(nid) and not TREES[nid].state and re.search(rx, code):
            return nid, k, TREES[nid].title
        rid = RAW_OF.get(nid)
        rrx = _tree_rx(rid) if rid else None
        if raw is None and rrx and TREES.get(rid) and re.search(rrx, code):
            short = k - have(ctx, nid)
            if short > 0:
                raw = (rid, short, TREES[rid].title)
    return raw


# The trees of the crafts (Пакет И: clay, the kiln, charcoal, copper) and the state nodes (water, a station, room in the
# bag): their own module, registered into TREES here. Guarded: a slip there must not take the food and fire trees (the
# survival tree, lifetree.food, stands on them) down with it. Last in this module: crafttrees takes add_ask_ways and the
# rest from here as it loads — imported in the middle, it failed half-way (01.11 Железный Брод №31: «AttributeError:
# partially initialized module 'skilltree' has no attribute 'add_ask_ways'»), no craft tree was there (`хочу` knew no
# copper or bronze), and a later import of it elsewhere (bagjunk) put its trees in while bare `хочу` went over them:
# «ошибка в ниточке хочу (RuntimeError)».
# (A function called right below, not two imports at the module's level: the same imports at the same moment, but the
# import graph has no top-level cycle skilltree ↔ crafttrees ↔ cellartree — stage Д2, operations/layers.)
def _load_trees():
    global CRAFTS_ERROR, CELLAR_ERROR
    CRAFTS_ERROR = None
    try:
        import crafttrees  # noqa: F401
    except Exception as _ex:      # noqa: BLE001
        CRAFTS_ERROR = "%s: %s" % (type(_ex).__name__, _ex)
    # The cellar, its vessels and crocks (25.10: food keeps longer): cellartree.py, over crafttrees' clay and kiln.
    CELLAR_ERROR = None
    try:
        import cellartree  # noqa: F401
    except Exception as _ex:      # noqa: BLE001
        CELLAR_ERROR = "%s: %s" % (type(_ex).__name__, _ex)


_load_trees()
