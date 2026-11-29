"""A goal with a destination, and a store kept for a project (16.11 «Проба» валундрагм, заказ 183).

the elder asked Ярополк for 50 planks and 100 stone blocks «сложить в сундук для стройматериалов». The goals ended at «при
себе ×N»; then his own `storeall` put the 46 granite cobblestones into the common vessel (where the same lay), and the
neighbours' asks pulled more away. Here:

  - a goal «цель» may have a destination store (`хочу булыжник 100 склад=14 да`): its sign is what lies IN that store,
    its last step is storing there, and what it made stays in the bag till then (occupation.goal_holds);
  - a store labelled for a project (village store with "project": id — `хочу … склад=N` of a goal for an elder's build,
    or the board) is the project's: nobody but its builder takes from it, and the one filling it does not take back what it
    filled (routine.from_store, store_exact — reserved()).
"""
import os
import re

STACK = 64                  # a full stack of what the goal makes in the bag: stored at once, the rest made after


def _routine():
    import routine
    return routine


def stores(data):
    """[(village id, store)] of the board."""
    import village
    b = village.load(data)
    out = []
    for v in b.get("villages") or []:
        for s in v.get("stores") or []:
            out.append((v.get("id"), s))
    return out


def resolve(data, word):
    """The store a word names: its number on the board («14», «№14») or x,y,z — {id, pos, holds, project} or None."""
    w = str(word or "").strip().lstrip("№#")
    nums = [int(v) for v in re.findall(r"-?\d+", w)]
    for _vid, s in stores(data):
        if (len(nums) == 1 and int(s.get("id") or -1) == nums[0]) or (len(nums) == 3 and list(s.get("pos") or []) == nums):
            return {"id": s.get("id"), "pos": [int(v) for v in s["pos"][:3]], "holds": s.get("holds") or "",
                    "project": s.get("project")}
    return None


def count_in(data, pos, rx):
    """How many of rx lie in the store at pos, by the census (stocks)."""
    try:
        import stocks
        rows = stocks.where("", list(pos), data, kinds=("store",))
    except Exception:      # noqa: BLE001
        return 0
    r = re.compile(rx)
    return sum(int(h.get("n") or 0) for h in rows
               if list(h.get("pos") or []) == list(pos) and r.search(str(h.get("code") or "").split(":")[-1]))


def words(to):
    return "склад %s%s" % (to.get("id"), " «%s»" % to["holds"] if to.get("holds") else "")


def run(ctx, rt, tid, n, to, Finished, Cannot):
    """The goal tid ×n into the store `to`: done when it lies there; the bag's of it stored when it is all there with the
    store's, or a stack is full, or nothing more is to be made now; else the tree's next leaf for what is still short."""
    import skilltree
    rx = skilltree._tree_rx(tid)
    if not rx:
        raise Cannot("цель «%s» в склад не носится: не знаю, что она за вещь" % tid)
    stored = count_in(ctx.data, to["pos"], rx)
    if stored >= n:
        raise Finished("в %s лежит %s — сколько нужно (%d)" % (words(to), skilltree.TREES[tid].title, n))
    no = refused(rt, to)
    if no:
        # The store would not take it (a crate keeps one kind: 16.11 store 14 held planks, the cobblestones went to a vessel,
        # and the goal's «со склада» took them back out of it): ended with why, not round and round.
        raise Cannot("%s не берёт %s: %s — назови другой: хочу %s %d склад=<номер> да" % (
            words(to), skilltree.TREES[tid].title, no, tid, n))
    carried = {}
    for c, k in ctx.bag():
        code = str(c or "").split(":")[-1]
        if re.search(rx, code):
            carried[code] = carried.get(code, 0) + int(k or 1)
    have = sum(carried.values())
    if carried and (have + stored >= n or max(carried.values()) >= STACK):
        yield store_deed(ctx, to, carried, tid)
        return
    any_ = False
    for d in skilltree.run(ctx, rt, tid, n - stored):
        any_ = True
        yield d
    if any_:
        return
    if carried:
        yield store_deed(ctx, to, carried, tid)
        return
    p = skilltree.ready(ctx, tid, n - stored, rt)
    raise Cannot("%s (в %s ещё нет нужных %d)" % (p["words"], words(to), n))


REFUSED = 1800              # a store that would not take the goal's thing: the goal ends with why for so long


def _rkey(to):
    return "goalstore-no-%d-%d-%d" % tuple(to["pos"][:3])


def refused(rt, to):
    """Why the destination did not take the goal's thing lately (its store deed failed «nothing put»), else None."""
    st = getattr(rt, "st", None) if rt is not None else None
    rec = ((st or {}).get("flags") or {}).get(_rkey(to)) or {}
    import time
    return rec.get("why") if time.time() - float(rec.get("t") or 0) < REFUSED else None


def store_deed(ctx, to, carried, tid):
    code, k = max(carried.items(), key=lambda kv: kv[1])

    def failed(r, c, msg, to=to):
        if r is not None and re.search(r"nothing put|full for|keeps one kind|no chest with room", str(msg or "")):
            import time
            why = "ящик держит один вид вещей" if "one kind" in str(msg) else "в нём нет места"
            r.st.setdefault("flags", {})[_rkey(to)] = {"why": why, "t": round(time.time()), "msg": str(msg)[:200]}
    return _routine().Deed("goal-store-" + code, "положить %s ×%d в %s" % (code, k, words(to)),
                           ["store", "what==" + code, "n=%d" % k, "pos=%d,%d,%d" % tuple(to["pos"])], ok=r"put [1-9]",
                           fail=failed)


def unfit(data, to, rx):
    """Why the store cannot be the goal's destination, by what is known now (a crate holds one kind: another kind lies in
    it already), else None."""
    kind = next((s.get("kind") for _vid, s in stores(data) if list(s.get("pos") or []) == list(to["pos"])), "")
    if kind != "crate":
        return None
    try:
        import stocks
        rows = [h for h in stocks.where("", list(to["pos"]), data, kinds=("store",)) if list(h.get("pos") or []) == list(to["pos"])]
    except Exception:      # noqa: BLE001
        return None
    other = sorted({str(h.get("code") or "").split(":")[-1] for h in rows if not re.search(rx, str(h.get("code") or "").split(":")[-1])})
    return "это ящик, а ящик держит один вид вещей — в нём уже другой вид" if other else None


def enough(ctx, tid, n, to):
    """The words of a goal with a destination that is there, else None (occupation.goal_enough)."""
    import skilltree
    rx = skilltree._tree_rx(tid)
    if not rx:
        return None
    stored = count_in(ctx.data, to["pos"], rx)
    return ("в %s лежит %s — сколько нужно (%d)" % (words(to), skilltree.TREES[tid].title, n)) if stored >= n else None


# ---- a project's store ----

def mark(data, bot, name, to, project):
    """The store `to` labelled for a board project (its builder and the goal's filler take from it, nobody else)."""
    import village
    village.add_store(data, bot, name, to["pos"], to.get("holds") or "стройматериалы", project=int(project))


def reserved(ctx, pos):
    """True when this resident is not to take from the store at pos: the destination of its own goal in hand (what it
    fills, it does not take back — the cobblestone tree's «со склада» would empty the very store it fills), or a store kept
    for an open project that it does not build."""
    try:
        pos = [int(v) for v in list(pos)[:3]]
    except (TypeError, ValueError):
        return False
    try:
        import occupation
        occ = occupation.load(ctx.data, ctx.id)
        to = (occ.get("detail") or {}).get("to") or {}
        if occupation.running(occ) and list(to.get("pos") or []) == pos:
            return True
    except Exception:      # noqa: BLE001
        pass
    s = next((s for _vid, s in stores(ctx.data) if list(s.get("pos") or []) == pos), None)
    if not s or s.get("project") in (None, ""):
        return False
    try:
        import village
        b = village.load(ctx.data)
        p = next((p for v in b.get("villages") or [] for p in v.get("projects") or [] if p.get("id") == s["project"]), None)
    except Exception:      # noqa: BLE001
        p = None
    if p is None or p.get("state") in ("done", "dropped"):
        return False
    return str(p.get("builder")) != str(ctx.id)
