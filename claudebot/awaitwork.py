"""A wait is not spent far from home, and not for what the hands can get (14.11 «Проба» Путята: «ждёт сухую траву очень
далеко от деревни. Ему стоит или добыть траву самому, или вернуться домой, чтобы добыть её там»). His «сухая трава» tree
had asked the neighbours on the board (skilltree ASK) after its own way («скосить ножом») failed «высокой травы не вижу
отсюда» 150–200 m out; the idle hands then stood on the spot — «жду, пока соседи отдадут: сухая трава — стою, чтобы
передали» (lifetree.idle_hands), where nobody could come to hand it over and no grass was in sight.

    deeds(ctx, rt, tids)   the deeds instead of a bare `wait`, for the trees whose answer is awaited:
                           1. a thing its own hands can get (grass with a knife or a scythe, sticks, flint, stones, clay with a
                              shovel, firewood and logs with an axe, reed tops with a knife): that is done now (routine.gather —
                              the village's store first, then the land, a free place in the bag first), unless it failed lately;
                           2. else, and when that is not possible here, far from the village (over HOME_FAR m from its centre):
                              home first, in hops — a store or a neighbour answers only there;
                           3. else [] — stand and wait where it is (the caller).
"""
import math
import time

HOME_FAR = 48           # metres from the village's centre: farther than this, a wait is for home first
ASIDE = 600             # an own-hands try that failed: not again for so long
WANT_N = 8              # what a trip brings for the wait
# tree → (the thing to gather, the tool it takes: any of these kinds in the bag)
OWN = {"сухая трава": ("drygrass", ("knife", "scythe")), "палки": ("stick", ()), "кремень": ("flint", ()),
       "камни": ("stone", ()), "глина": ("clay", ("shovel",)), "дрова": ("firewood", ("axe",)),
       "брёвна": ("log", ("axe",)), "верхушки рогоза": ("cattailtops", ("knife",))}


def _own_deed(ctx, rt, tid):
    spec = OWN.get(tid)
    if not spec:
        return None
    item, tools = spec
    if tools and not any(ctx.has(t) for t in tools):
        return None
    key = "await-own-" + tid
    if rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time():
        return None
    import routine
    d = routine.gather(ctx, item, WANT_N)
    if d is None:
        return None
    old = d.fail

    def failed(r, c, msg, old=old, key=key):
        r.st.setdefault("aside", {})[key] = time.time() + ASIDE
        if old:
            old(r, c, msg)
    d.fail = failed
    return d


def far_from_home(ctx):
    """Metres to the village's centre when over HOME_FAR, else 0 (no village or no known place: not far)."""
    try:
        c, pos = ctx.center(), ctx.pos()
    except Exception:      # noqa: BLE001
        return 0
    if not c or not pos:
        return 0
    d = math.dist([pos[0], pos[-1]], [c[0], c[-1]])
    return int(d) if d > HOME_FAR else 0


def home_deed(ctx, rt, away):
    import routine
    c = ctx.center()

    def failed(r, c2, msg):
        r.st.setdefault("aside", {})["await-home"] = time.time() + 300
    if rt is not None and (rt.st.get("aside") or {}).get("await-home", 0) > time.time():
        return None
    return routine.Deed("await-home", "жду соседей — но я в %d м от деревни: сперва домой, там и ответят" % away,
                        ["travel", "%d,%d" % (c[0], c[-1])] if away > 60 else ["goto", "x=%d" % c[0], "z=%d" % c[-1], "near=6"],
                        night=True, quiet=True, fail=failed)


def deeds(ctx, rt, tids):
    """See the module's words: [Deed] — what to do instead of standing; [] — stand and wait."""
    for tid in tids:
        d = _own_deed(ctx, rt, tid)
        if d is not None:
            return [d]
    away = far_from_home(ctx)
    if away:
        d = home_deed(ctx, rt, away)
        if d is not None:
            return [d]
    return []
