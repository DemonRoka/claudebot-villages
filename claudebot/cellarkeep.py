"""Погреб держит только еду и растёт, когда мест под еду мало (15.11 «Проба»: «склад в погребе тоже нужно
расширять. И не складывать туда всякий мусор, а только еду, когда сам погреб будет достроен»).

  forbidden(order, data)   ctl.send's last look at a `store` into a cellar's store (alone or in a seq): words when it is not
                           food, or the cellar is not yet dug and lined (state not «vessels» / «sealed»); every path that puts
                           things away goes through it, whoever built the order (macros, the routine's deeds, an agent's raw)
  nodes(ctx, rt)          for lifetree (PROVIDERS): (importance, Deed) —
                             the cellar's junk carried out (`cellarclear`: what lies in its stores and is no food goes to the
                             ordinary stores; one resident at a time),
                             the cellar grown while its places for food run low (CELLAR_LOW free): one more vessel into a free
                             cell of the room (routine.vessels, claimed), and, when no cell is left, a need on the board —
                             «расширить погреб» — for the elder and the residents to see.

The food rule itself — stocks.cellar_food; the room's cells — cellartree.room_cells; putaways — macros (store_with_room leaves
the cellar's stores out, `cellar_for_food` is the only way food goes down).
"""
import re
import time

IMP_JUNK = 7.1              # above an occupation (7), below a resident's own food and sleep
IMP_GROW = 6.6
IMP_NEED = 6.0
JUNK_KEY = "cellar-junk-out"
NEED_MARK = "погреб: расширить"       # the board need's start (found again by it, closed when the room is enough)
NEED_EVERY = 6 * 3600


# ---- the guard of ctl.send ----

def _pos(step):
    p = step.get("pos")
    if isinstance(p, list) and len(p) >= 3:
        try:
            return [int(float(v)) for v in p[:3]]
        except (TypeError, ValueError):
            return None
    if all(step.get(k) is not None for k in ("x", "y", "z")):
        try:
            return [int(float(step[k])) for k in ("x", "y", "z")]
        except (TypeError, ValueError):
            return None
    return None


def _cellar_state(data, meta):
    """The state of the cellar the store `meta` stands in (done «cellar» of its village or the base), None when unknown."""
    try:
        import village
        b = village.load(data)
    except Exception:      # noqa: BLE001
        return None
    for v in (b.get("villages") or []) + [b]:
        for s in (v or {}).get("stores") or []:
            if list(s.get("pos") or [])[:3] == list(meta.get("pos") or [])[:3]:
                cel = ((v or {}).get("done") or {}).get("cellar")
                return cel.get("state") if isinstance(cel, dict) else None
    return None


def _carried(data=None):
    try:
        import ctl
        return ctl.carried_codes()
    except Exception:      # noqa: BLE001
        return []


def check(data, pos, what, metas=None):
    """Words why `what` may not be stored at pos (a store in a cellar), else None."""
    import stocks
    meta = stocks.cellar_of(pos, data, metas)
    if not meta:
        return None
    state = _cellar_state(data, meta)
    if state is not None and state not in ("vessels", "sealed"):
        return ("погреб ещё не достроен (его копают или обкладывают): в него пока ничего не кладут. Складывай в обычные склады "
                "деревни; еда пойдёт в погреб, когда он будет готов")
    w = str(what or "").strip()
    if not w or w in ("all", "everything", "*"):
        return "в погреб кладут только еду: назови, что именно (зерно, овощи, мясо…) — всё подряд туда не кладут"
    carried = _carried(data)
    codes = []
    for part in [p.strip() for p in w.split("|") if p.strip()]:
        hit = [c for c in carried if stocks.matches(c, part)]
        codes += hit or [part.lstrip("=")]
    bad = [c for c in codes if not (stocks.cellar_food(c) or stocks.cellar_food(c + "-"))]
    if bad:
        return ("в погреб кладут только еду, а %s — не еда: это в обычный склад (putaway / storeall). Из погреба лишнее "
                "выносит `cellarclear`" % ", ".join(sorted(set(bad))[:4]))
    return None


def forbidden(order, data):
    """Words when the order (a store, or a seq with one) would put something into a cellar's store it may not hold, else None.
    A failure of the look itself never stops an order."""
    try:
        do = order.get("do")
        if do == "store":
            steps = [order]
        elif do == "seq":
            steps = [s for s in order.get("steps") or [] if isinstance(s, dict) and s.get("do") == "store"]
        else:
            return None
        import stocks
        metas = stocks.cellars(data)
        if not metas or not steps:
            return None
        for st in steps:
            pos = _pos(st)
            if pos is None:
                continue
            why = check(data, pos, st.get("what"), metas)
            if why:
                return why
    except Exception:      # noqa: BLE001
        return None
    return None


# ---- the cellar's food room and its growth ----

def _area(ctx):
    import stocks
    return stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}


def food_room(ctx, a=None):
    """(free, total) places for food in the cellar's stores by the census."""
    import stocks
    return stocks.cellar_food_room(_area(ctx) if a is None else a, ctx.data)


def low(ctx):
    """The cellar is finished, has a store in it and fewer than CELLAR_LOW places for food are free there."""
    import cellartree
    import stocks
    cel = cellartree._cel(ctx)
    if not cellartree.finished(cel):
        return False
    free, total = food_room(ctx)
    return total > 0 and free < stocks.CELLAR_LOW


def growable(ctx):
    """Another vessel may go into the room: the cellar is finished, short of places and has a free cell."""
    import cellartree
    return low(ctx) and bool(cellartree.free_cells(ctx))


def _open_need(ctx):
    return next((n for n in (ctx.view.get("needs") or []) if not n.get("done") and str(n.get("what") or "").startswith(NEED_MARK)), None)


# ---- deeds ----

def junk_deed(ctx, rt):
    """The deed carrying the cellar's junk out (macros `cellarclear`), or None."""
    import cellartree
    import routine as R
    import stocks
    cel = cellartree._cel(ctx)
    if not cel or not (cel.get("inside") or cel.get("seal")):
        return None
    if time.time() - float(rt.flag("cellar-junk-at", 0) or 0) < 90:        # (the census is a minute old)
        return None
    a = _area(ctx)
    junk = stocks.cellar_junk(a, ctx.data)
    if not junk:
        return None
    if cel.get("state") == "sealed" and cel.get("seal") and cellartree.walled(ctx):
        return None
    lid = len(cel.get("seal") or []) if cel.get("state") == "sealed" else 0
    if 16 - int(ctx.used() or 0) < lid + 2:
        return None
    # Carried out only where an ordinary store has room for it: else the take would fill the bag and the put fail, again and again
    if stocks.junk_fit(a, ctx.data, 16 - int(ctx.used() or 0) - lid) is None:
        rt.st.setdefault("aside", {})[JUNK_KEY] = time.time() + 900
        return None

    def mark(state, c, msg):
        state.set_flag("cellar-junk-at", round(time.time()))
    what = ", ".join(c for _, c, _n in junk[:3])
    return R.Deed(JUNK_KEY, "вынести из погреба лишнее: %s (в погребе — только еда)" % what, ["cellarclear"],
                  ok=r"put [1-9]", quiet=True, claim=True, done=mark,
                  fail=lambda r, c, msg: r.st["aside"].__setitem__(JUNK_KEY, time.time() + 900))


def need_deeds(ctx, rt):
    """(importance, Deed): the board's need «расширить погреб» put once when the cellar's places for food are few and no cell
    of its room is free (a second room dug and lined is the elder's and the residents' work: a village project to see), and
    closed when the room is enough again."""
    import cellartree
    import routine as R
    import stocks
    import village
    cel = cellartree._cel(ctx)
    if not cellartree.finished(cel) or not isinstance(cel, dict):
        return
    need = _open_need(ctx)
    free, total = food_room(ctx)
    if need is not None and total > 0 and free >= 2 * stocks.CELLAR_LOW:
        yield IMP_NEED, R.Deed("cellar-need-done", "погреб: мест хватает — нужду закрыть", quiet=True, night=True,
                               fn=lambda c, n=need: village.done_need(c.data, c.id, c.name(c.id), n["id"]))
        return
    if need is not None or not low(ctx) or cellartree.free_cells(ctx):
        return
    if time.time() - float(rt.flag("cellar-need-at", 0) or 0) < NEED_EVERY:
        return
    text = ("%s погреб — под еду места почти нет, а все места под сосуды в его комнате заняты: нужен второй зал "
            "(копать рядом и обложить кирпичом, как первый) или более длинный погреб" % NEED_MARK)

    def put(c, text=text):
        rt.set_flag("cellar-need-at", round(time.time()))
        village.add_need(c.data, c.id, c.name(c.id), text)
    yield IMP_NEED, R.Deed("cellar-need", "погреб тесен: записать нужду «расширить погреб»", quiet=True, night=True, fn=put)


def nodes(ctx, rt):
    """(importance, Deed) for lifetree."""
    if rt is None or getattr(ctx, "vid", None) is None:
        return
    import cellartree
    import routine as R
    cel = cellartree._cel(ctx)
    if not cel:
        return
    d = junk_deed(ctx, rt)
    if d is not None:
        yield IMP_JUNK, d
    if growable(ctx):
        try:
            d = next(iter(R.vessels(ctx, rt)), None)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            yield IMP_GROW, d
    yield from need_deeds(ctx, rt)
