"""Переставить склад — одним делом (27.10 «Железный Брод», игрок в игре: «они перекрыли себе доступ к складу
сундуком»; староста: «кодом, одним делом»). Короб-склад №4 стоял у 512125 116 513831 — на единственном проходе от
заслонки погреба (512125 114–115 513832) к месту снаружи; жители ходили по крыше погреба, а сумки почти у всех полны.

Как игрок: склад опустошают ходками (по месту в сумке), пустой короб поднимают и ставят в другом месте, и пишут его
складом снова.

    blocking(ctx)       склады доски на проходе к погребу: клетки от заслонки к месту снаружи (без самих концов)
    job(ctx)            дело на доске деревни (done «store-move»): какой склад, кто ведёт, на каком шаге
    nodes(ctx, rt)      lifetree: дело жителя рядом (одно на деревню) — выше занятия, ниже еды и сна
    start(ctx, sid)     умение агента `переставить <N>` (macros): дело на себя, распорядок ведёт его сам

Ходка: что лежит в складе (перепись мода), берётся одним видом за раз —
    брёвна       в штабель их породы у склада (woodstack.py; нет места ни в одном — новый штабель, место ищет `site`);
    гниль        в компост (compost.put_steps: хранилище компоста, бочка, куча у огорода);
    прочее       в другие склады деревни с местом (не в сосуды — кроме еды; не за заслонкой погреба; не на проходе);
не уходит никуда — остаётся в коробе, житель говорит об этом деревне. Сумка полна — сначала деревце «место в сумке».
В склад-дом (15.11 Зарево: «построили склад, а хранят снаружи»): `переставить <N> в склад` — тот же путь, но
пустой короб ставится на клетку внутри склада-дома (storeput.inside_cells: вдоль стен, проход от двери свободен), вещи
уходят прежде всего в короба внутри; `переставить склады в склад` (и `all`) — за одним следующий снаружи, пока есть место
внутри: сперва записанные на доске (кроме погреба), потом хранилища переписи у склада деревни, которых на доске нет
(короб, сосуд, сундук; не игрока и не чужое) — легчайший первым, чтобы места внутри росли.
Пустой (по переписи после последней ходки): `dig store=true` поднимает его в сумку (мод: пустое хранилище, с вещами —
нет), запись склада снимается с доски; затем короб ставится у склада деревни на свободную клетку не на проходе к погребу
(storeput.cells) и пишется складом с прежними holds и kind.
"""
import json
import math
import re
import time

KEY = "store-move"
IMP = 7.3                   # a housekeeping deed: above one's occupation (7), below sleep (8) and food (9+)
NEAR = 48                   # a resident this near the store takes the deed (not walked to from the forest)
STALE = 1800                # the one at it gone this long: anyone near takes it on
AGAIN = 600                 # a trip that failed: not again for so long
LEFT_AGAIN = 3600           # nothing more could go anywhere: looked at again after so long
PLACES = 16                 # the bag's places (routine.Ctx.used counts as of a bare body)
LOGS_TRIP = 48              # logs carried at a time at most (three places)
ROT_TRIP = 64               # rot: one place
KIND_RX = {"basket": r"^stationarybasket", "stationarybasket": r"^stationarybasket", "chest": r"^(chest|trunk)-",
           "trunk": r"^(chest|trunk)-", "storagevessel": r"^storagevessel-[a-z]+-fired$"}
OK = r"placed [1-9]|put [1-9]|sealed|were there already"


# ---- where ----

def _cellars(ctx):
    """Records with a seal and the spot outside: the board's cellar (done «cellar») and the stores in a cellar."""
    out = []
    cel = ctx.done("cellar") if hasattr(ctx, "done") else None
    if isinstance(cel, dict):
        out.append(cel)
    out += [s for s in (ctx.view.get("stores") or []) if s.get("seal") and s.get("outside")]
    return out


def way(cel):
    """{(x, z)} of the walk from a cellar's seal to the spot outside, both ends left out (the outside spot is where one
    stands; a store by it is no stopper)."""
    seal = [s for s in (cel or {}).get("seal") or [] if isinstance(s, list) and len(s) >= 3]
    out = (cel or {}).get("outside")
    if not seal or not (isinstance(out, list) and len(out) >= 3):
        return set()
    sx, sz, ox, oz = int(seal[0][0]), int(seal[0][2]), int(out[0]), int(out[-1])
    steps = max(abs(ox - sx), abs(oz - sz))
    return {(sx + round((ox - sx) * i / float(steps)), sz + round((oz - sz) * i / float(steps))) for i in range(1, steps)}


def ways(ctx):
    cells = set()
    for cel in _cellars(ctx):
        cells |= way(cel)
    return cells


def blocking(ctx):
    """Stores that shut a way: of the board (not the cellar's own) on the way down to a cellar, the one by the seal first;
    then those in a doorway or the cell before a door (storeput.door_cells, 16.11 «Проба» Зарево: a vessel set by a bare
    `build` before the storehouse's door shut it), the census's containers the board does not write among them (not a
    player's, not in a cellar). Rows as the board's, "why" — what they shut; census rows {"id": None, "census": True}."""
    cells = ways(ctx)
    out = []
    if cells:
        out = [dict(s, why="cellar") for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("cellar")
               and not s.get("seal") and (int(s["pos"][0]), int(s["pos"][-1])) in cells]
        seal = next(((c.get("seal") or [None])[0] for c in _cellars(ctx) if c.get("seal")), None)
        if seal:
            out.sort(key=lambda s: abs(s["pos"][0] - int(seal[0])) + abs(s["pos"][-1] - int(seal[2])))
    try:
        import storeput
        doors = storeput.door_cells(ctx)
    except Exception:      # noqa: BLE001
        doors = set()
    if not doors:
        return out
    seen = {_key(s["pos"]) for s in out}
    for s in ctx.view.get("stores") or []:
        if s.get("pos") and not s.get("cellar") and not s.get("seal") and _key(s["pos"]) not in seen                 and (int(s["pos"][0]), int(s["pos"][-1])) in doors:
            out.append(dict(s, why="door"))
            seen.add(_key(s["pos"]))
    try:
        import compost
        import stocks
        area = compost.census_area(ctx) if getattr(ctx, "data", None) else None
        shut = stocks.behind_seal(ctx.data) if area else set()
    except Exception:      # noqa: BLE001
        area, shut = None, set()
    for cs in (area or {}).get("stores") or []:
        p = [int(v) for v in (cs.get("pos") or [])[:3]]
        kind = CENSUS_KINDS.get(cs.get("kind"))
        if len(p) < 3 or not kind or _key(p) in seen or tuple(p) in shut or cs.get("pit") or (p[0], p[2]) not in doors:
            continue
        try:
            import ownership
            if ownership.owner_of(ctx.data, p, ctx.id).get("kind") in ("player", "own", "member"):
                continue                    # (someone's chest or a player's — not the village's to carry)
        except Exception:      # noqa: BLE001
            pass
        out.append({"id": None, "pos": p, "holds": HOLDS_OF[kind], "kind": kind, "census": True, "block": cs.get("block"),
                    "why": "door"})
        seen.add(_key(p))
    return out


def _shut(x):
    """What the store shut, in words: «у двери» (a doorway) or «к погребу» (the way down to the cellar)."""
    return "у двери" if (x or {}).get("why") == "door" else "к погребу"


def job(ctx):
    j = ctx.done(KEY) if hasattr(ctx, "done") else None
    return j if isinstance(j, dict) and j.get("pos") else None


def _set_job(c, value, text=None):
    import village
    village.set_done(c.data, c.vid, KEY, value, c.name(c.id), text)


def _store(ctx, sid):
    return next((s for s in ctx.view.get("stores") or [] if str(s.get("id")) == str(sid)), None)


def _key(pos):
    return ",".join(str(int(v)) for v in pos[:3])


def _job_store(ctx, j):
    """The store the deed is about: the board's, or (a container of the census the board does not write: id None) the one
    the job record describes."""
    if j.get("census"):
        return {"id": None, "pos": list(j["pos"][:3]), "holds": j.get("holds") or "", "kind": j.get("kind") or "",
                "census": True, "block": j.get("block"), "why": j.get("why")}
    st = _store(ctx, j.get("id"))
    return dict(st, why=j.get("why")) if st is not None and j.get("why") else st


CENSUS_KINDS = {"stationarybasket": "basket", "storagevessel": "storagevessel", "chest": "chest"}
CENSUS_NEAR = 14                # a census container this near the village's stores (or its spot) is one of its stores
HOLDS_OF = {"basket": "общий запас: еда и всё нужное", "chest": "общий запас: еда и всё нужное",
            "storagevessel": "еда: зерно, овощи, коренья, семена (сосуд — под еду)"}


def outside(ctx, skip=()):
    """The stores outside the storehouse building that go in, the first to take first: the board's (not in a cellar), then
    the census's containers (basket, vessel, chest) standing by the village's stores that the board does not write and
    that are not a player's; the lightest first (what is in them is carried to other stores), the oldest among equals.
    Rows as the board's: {"id", "pos", "holds", "kind"}, with "census": True for the latter (id None)."""
    import storeput
    box = storeput.storehouse(ctx)
    if not box:
        return []
    import compost
    import stocks
    area = compost.census_area(ctx) if getattr(ctx, "data", None) else None
    try:
        shut = stocks.behind_seal(ctx.data)
    except Exception:      # noqa: BLE001
        shut = set()
    board = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("cellar") and not s.get("seal")]
    near = [list(s["pos"][:3]) for s in board] + ([list(ctx.v["spot"][:3])] if isinstance(
        (getattr(ctx, "v", None) or {}).get("spot"), list) and len(ctx.v["spot"]) >= 3 else [])
    skip = set(skip)

    def weight(pos):
        cs = _census_store(area, pos) if area else None
        return sum(_items(cs).values()) if cs else 0
    rows = []
    for s in board:
        if storeput.in_storehouse(box, s["pos"]) or _key(s["pos"]) in skip or s.get("cells") or s.get("kind") == "trunk":
            continue                        # (a trunk of two cells is not moved as one)
        rows.append((weight(s["pos"]), int(s.get("id") or 0), s))
    on_board = {_key(s["pos"]) for s in ctx.view.get("stores") or [] if s.get("pos")}
    for cs in (area or {}).get("stores") or []:
        p = [int(v) for v in (cs.get("pos") or [])[:3]]
        kind = CENSUS_KINDS.get(cs.get("kind"))
        if len(p) < 3 or not kind or _key(p) in on_board or _key(p) in skip or tuple(p) in shut or cs.get("pit")                 or storeput.in_storehouse(box, p) or not near or min(math.dist([p[0], p[2]], [n[0], n[2]]) for n in near) > CENSUS_NEAR:
            continue
        try:
            import ownership
            if ownership.owner_of(ctx.data, p, ctx.id).get("kind") in ("player", "own", "member"):
                continue                    # (someone's chest or a player's — not the village's to carry)
        except Exception:      # noqa: BLE001
            pass
        rows.append((weight(p), 10 ** 6 + p[0] * 1000 + p[2] % 1000, {"id": None, "pos": p, "holds": HOLDS_OF[kind], "kind": kind,
                                                                      "census": True, "block": cs.get("block")}))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]


def _record(ctx, st, base=None, skip=None):
    """The job's record for st (a row of outside()): this resident's, empty, into the building, the queue going on."""
    rec = {"id": st.get("id"), "pos": list(st["pos"][:3]), "holds": st.get("holds") or "", "kind": st.get("kind") or "",
           "by": ctx.id, "name": ctx.name(ctx.id), "t": 0, "stage": "empty", "word": True, "into": True,
           "skip": list(skip if skip is not None else (base or {}).get("skip") or [])}
    if (base or {}).get("all"):
        rec["all"] = True
    if st.get("census"):
        rec["census"] = True
        rec["block"] = st.get("block")
    return rec


def _room_inside(c, used=()):
    """The free cells inside the storehouse building, those in `used` (just set — the board's view lags a tick) not counted."""
    import storeput
    used = {tuple(int(v) for v in u[:3]) for u in used}
    return [cell for cell in storeput.inside_cells(c) if tuple(cell) not in used]


NEED_AGAIN = 6 * 3600           # a «склад-дом» need on the board is not posted again within so long


def _post_left(c):
    """One line on the village's board when stores stay outside after the run (15.11 Зарево: the baskets of logs — no store
    takes them, the stacks are full, the bags have no room), so that it is not silent."""
    import village
    left = outside(c, [])
    if not left:
        return
    now = time.time()
    for n in (getattr(c, "v", None) or {}).get("needs") or []:
        if str(n.get("what") or "").startswith("склад-дом:") and not n.get("done") and now - float(n.get("at") or 0) < NEED_AGAIN:
            return
    logs_only = 0
    area = None
    try:
        import compost
        area = compost.census_area(c)
    except Exception:      # noqa: BLE001
        pass
    for s_ in left:
        its = _items(_census_store(area, s_["pos"])) if area else {}
        logs_only += bool(its) and all(code.startswith("log-placed-") for code in its)
    village.add_need(c.data, c.id, c.name(c.id), "склад-дом: %d склад(ов) снаружи ждут переноса%s — вынести некуда (штабели брёвен полны, "
                     "хранилища полны, в сумках нет места); нужны новые корзины или сосуды — они встанут внутри" % (
                         len(left), (", %d из них — с одними брёвнами" % logs_only) if logs_only else ""))


def _next(c, j, st, text, used=()):
    """The deed's end: the next outside store taken on when the job is the whole queue's and there is room inside the
    building (none: the deed ends there), else the board cleared."""
    skip = list(j.get("skip") or [])
    if st:
        skip.append(_key(st["pos"]))
    nxt = outside(c, skip) if j.get("all") else []
    if nxt and j.get("into") and not _room_inside(c, used):
        _set_job(c, None, text + "; внутри склада-дома места больше нет — остальное остаётся снаружи")
        _post_left(c)
        return
    if nxt:
        _set_job(c, _record(c, nxt[0], j, skip), (text + "; дальше склад %s у %s" % (
            nxt[0].get("id") or "(не на доске)", " ".join(str(v) for v in nxt[0]["pos"][:3]))).lstrip("; "))
    else:
        _set_job(c, None, text + ("; снаружи больше нечего переносить в склад" if j.get("all") else ""))
        if j.get("all") and j.get("into"):
            _post_left(c)


def _census_store(area, pos):
    for s in (area or {}).get("stores") or []:
        if [int(v) for v in (s.get("pos") or [])[:3]] == [int(v) for v in pos[:3]]:
            return s
    return None


def _moved_to(ctx, area, pos, kind=""):
    """[x, y, z] of a store of the kind the census sees within 3 of pos (a step up or down) that the board does not
    write and that is not on the way down — where a store written at pos was carried; None."""
    import stocks
    board = {tuple(int(v) for v in (s.get("pos") or [])[:3]) for s in ctx.view.get("stores") or []}
    way_cells = ways(ctx)
    rx = KIND_RX.get(kind or "")
    best = None
    for s in (area or {}).get("stores") or []:
        p = [int(v) for v in (s.get("pos") or [])[:3]]
        if len(p) < 3 or tuple(p) in board or s.get("kind") in stocks.NOT_STORES or (p[0], p[2]) in way_cells \
                or (rx and not re.search(rx, str(s.get("block") or ""))):
            continue
        d = max(abs(p[0] - pos[0]), abs(p[2] - pos[2]))
        if d <= 3 and abs(p[1] - pos[1]) <= 1 and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


def _items(cs):
    out = {}
    for c, n in ((cs or {}).get("items") or {}).items():
        c = str(c).split(":")[-1]
        if int(n or 0) > 0:
            out[c] = out.get(c, 0) + int(n)
    return out


def _free(ctx):
    try:
        return max(0, PLACES - int(ctx.used() or 0))
    except Exception:      # noqa: BLE001
        return 0


def _seq(steps, label):
    return json.dumps({"do": "seq", "label": label, "steps": steps}, ensure_ascii=False)


def _goto(pos, near=2.5):
    return {"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": near, "optional": True}


def _goto_store(ctx, dst):
    """The walk to a store to put things in: to the store; inside the storehouse building, to its middle (the walls' stores
    all within reach, the door behind)."""
    try:
        import storeput
        if storeput.in_storehouse(storeput.storehouse(ctx), dst):
            return _goto(storeput.inside_stand(ctx), 1.5)
    except Exception:      # noqa: BLE001
        pass
    return _goto(list(dst))


def _aside(rt, sec):
    rt.st.setdefault("aside", {})[KEY] = time.time() + sec


def _touch(c, st, extra=None):
    """The deed on the board as this resident's, at its time (others leave it meanwhile)."""
    j = job(c) or {}
    if j and (str(j.get("id")) != str(st.get("id")) or list(j.get("pos") or [])[:3] != list(st["pos"][:3])):
        j = {}
    rec = dict(j, id=st.get("id"), pos=list(st["pos"][:3]), holds=st.get("holds") or j.get("holds") or "",
               kind=st.get("kind") or j.get("kind") or "", by=c.id, name=c.name(c.id), t=round(time.time()),
               stage=j.get("stage") or "empty")
    if st.get("census"):                     # (a census container: the deed keeps finding it by its place, not by an id)
        rec["census"] = True
        rec["block"] = st.get("block") or rec.get("block")
    if st.get("why"):
        rec["why"] = st["why"]
    rec.update(extra or {})
    _set_job(c, rec)


# ---- one trip ----

def _spare(ctx, area, skip=None):
    """Free vessel places past the food's twelve, the store being emptied (its places go with it) not counted."""
    import stocks
    try:
        try:
            shut = stocks.behind_seal(ctx.data)
        except Exception:      # noqa: BLE001
            shut = set()
        rest = dict(area, stores=[s for s in area.get("stores") or [] if [int(v) for v in (s.get("pos") or [])[:3]] != list(skip or [])
                                  and tuple(int(v) for v in (s.get("pos") or [])[:3]) not in shut])
        return stocks.vessel_spare(rest, ctx.data)
    except Exception:      # noqa: BLE001
        return 0


def _in_cellar(ctx, p):
    import stocks
    try:
        return bool(stocks.cellar_of(p, metas=stocks.cellars(ctx.data)))
    except Exception:      # noqa: BLE001
        return False


def _target(ctx, area, code, skip, free_of, way_cells, into=False):
    """Another store of the place with room for code by the census (the same thing first, then the nearest): not the
    one being emptied, not behind a cellar's seal, not on the way down, never a vessel for what is not food."""
    import stocks
    try:
        shut = stocks.behind_seal(ctx.data)
    except Exception:      # noqa: BLE001
        shut = set()
    food = stocks.group_of(code) == "еда"
    stack = stocks.stack_of(code)
    try:
        metas = stocks.cellars(ctx.data)            # (the cellar's stores: food goes down by its own way, 15.11 cellarkeep)
    except Exception:      # noqa: BLE001
        metas = []
    try:
        import storeput
        box = storeput.storehouse(ctx)
    except Exception:      # noqa: BLE001
        box = None
    best = None
    for s in (area or {}).get("stores") or []:
        p = [int(v) for v in (s.get("pos") or [])[:3]]
        kind = s.get("kind")
        if len(p) < 3 or p == skip or tuple(p) in shut or kind in stocks.NOT_STORES or s.get("pit") \
                or (p[0], p[2]) in way_cells or (metas and stocks.cellar_of(p, metas=metas)):
            continue
        items = _items(s)
        held = items.get(code, 0)
        free = free_of.get(tuple(p), int(s.get("free") or 0))
        if free <= 0 and not (held % stack):
            continue
        if kind == "storagevessel" and not food:
            # (a vessel keeps its places for food; moving into the storehouse building: past the 12 the village keeps it takes
            # anything — stocks.vessel_spare; never the cellar's)
            if not into or _in_cellar(ctx, p) or free_of.setdefault(("spare",), _spare(ctx, area, skip)) <= 0:
                continue
        if kind == "crate" and items and not held:
            continue
        # (the stores inside the storehouse building first: what is carried out goes where everything is to stand)
        rank = (0 if into and box and storeput.in_storehouse(box, p) else 1, 0 if held else 1,
                math.dist([p[0], p[2]], [skip[0], skip[2]]))
        if best is None or rank < best[0]:
            best = (rank, p)
    return best[1] if best else None


def _logs_trip(ctx, rt, st, pos, items, free):
    """(deed or None, words): the logs of one wood out into their stack; a new stack's place looked for first."""
    import routine as r
    import woodstack
    woods = {}
    for c, n in items.items():
        m = re.match(r"^log-placed-([a-z]+)-", c)
        if m:
            woods.setdefault(m.group(1), []).append((c, n))
    for wood, codes in sorted(woods.items(), key=lambda kv: -sum(n for _, n in kv[1])):
        got = woodstack.room_of(ctx, wood)
        if got is None:
            d = woodstack.site_for(ctx, rt, wood)
            if d is not None:
                return d, None
            continue                        # no stack can be had for it now: maybe another wood's
        key, rec = got
        room = len(woodstack.cells(rec)) - max(0, int(rec.get("n") or 0))
        k = min(sum(n for _, n in codes), free * 16, room, LOGS_TRIP)
        if k <= 0:
            continue
        takes, left = [], k
        for c, n in sorted(codes, key=lambda cn: -cn[1]):
            if left <= 0:
                break
            takes.append({"do": "take", "what": "=" + c, "n": min(n, left), "pos": pos})
            left -= min(n, left)
        steps = [_goto(pos)] + takes
        lay = woodstack.lay_cells(rec, k)
        for i in range(0, len(lay), 16):
            steps.append({"do": "build", "cells": lay[i:i + 16], "optional": True})
        laid = woodstack.laid_fn(key)

        def done(state, c, msg, laid=laid):
            laid(state, c, msg)
            _touch(c, st)
        return r.Deed(KEY, "переставить склад: брёвна (%s) ×%d — в штабель у склада %d %d %d" % ((wood, k) + tuple(rec["at"][:3])),
                      ["raw", _seq(steps, "склад с прохода: брёвна в штабель")], ok=OK, claim=True,
                      done=done, fail=lambda state, c, msg, laid=laid: (laid(state, c, msg), _aside(state, 120))), None
    return None, None


def _rot_trip(ctx, rt, area, st, pos, items):
    import compost
    import routine as r
    n = min(items.get("rot", 0), ROT_TRIP)
    if n <= 0:
        return None
    steps, where = compost.put_steps(ctx, area, n)
    if not steps:
        # no compost place yet, or its heaps full: a heap's place looked for (by the garden or beside the full heap,
        # compost.site_deed — None while the heaps have room); none — into a store
        return compost.site_deed(ctx, rt) if not compost.designated(ctx) else None
    return r.Deed(KEY, "переставить склад: гниль ×%d — %s" % (n, where),
                  ["raw", _seq([_goto(pos), {"do": "take", "what": "=rot", "n": n, "pos": pos}] + steps,
                               "склад с прохода: гниль в компост")],
                  ok=OK, claim=True, done=lambda state, c, msg: _touch(c, st),
                  fail=lambda state, c, msg: _aside(state, 120))


def _rest_trip(ctx, area, st, pos, items, free, skip_codes, into=False):
    """The rest into other stores with room; (deed or None, [codes nothing takes])."""
    import routine as r
    import stocks
    way_cells = ways(ctx)
    free_of, picks, nowhere = {}, [], []
    for code, n in sorted(items.items(), key=lambda kv: -kv[1]):
        if code in skip_codes:
            continue
        stack = stocks.stack_of(code)
        while n > 0 and len(picks) < free:
            dst = _target(ctx, area, code, pos, free_of, way_cells, into)
            if dst is None:
                nowhere.append(code)
                break
            k = min(n, stack)
            cs = _census_store(area, dst) or {}
            free_of[tuple(dst)] = free_of.get(tuple(dst), int(cs.get("free") or 0)) - 1
            if cs.get("kind") == "storagevessel" and stocks.group_of(code) != "еда":
                free_of[("spare",)] = free_of.get(("spare",), 0) - 1
            picks.append((code, k, dst))
            n -= k
    if not picks:
        return None, nowhere
    steps = [_goto(pos)] + [{"do": "take", "what": "=" + c, "n": k, "pos": pos, "optional": True} for c, k, _ in picks]
    for dst in dict.fromkeys(tuple(d) for _, _, d in picks):
        steps.append(_goto_store(ctx, dst))
        steps += [{"do": "store", "what": "=" + c, "n": k, "pos": list(dst), "optional": True}
                  for c, k, d in picks if tuple(d) == dst]
    return r.Deed(KEY, "переставить склад: %s — в другие склады" % ", ".join("%s ×%d" % (c, k) for c, k, _ in picks),
                  ["raw", _seq(steps, "склад с прохода: вещи в другие склады")], ok=r"put [1-9]", claim=True,
                  done=lambda state, c, msg: _touch(c, st),
                  fail=lambda state, c, msg: _aside(state, 120)), nowhere


def _say(ctx, rt, text, flag):
    """A word to the village once (per flag) — what stays and why."""
    import routine as r
    if rt.flag(flag):
        return None
    return r.Deed(KEY + "-say", "сказать деревне про склад на проходе", ["say", "to=place", "text=" + text],
                  done=lambda state, c, msg: state.set_flag(flag, time.time()), quiet=True)


def _carry_deed(ctx, rt, st, pos, items, free, block):
    """Into the building and no other store takes what is left (the stores all full, the logs' stacks full — 15.11 Зарево:
    «вынести не могу» for every basket): when it all fits the bag with the store itself, everything is taken into the bag
    and the store lifted in one go; set inside, the bag's load is put into it (`load` of the record)."""
    import stocks
    need = stocks.places_needed(items)
    if not items or need + 1 > PLACES - 3:
        return None
    if need + 1 > free:
        # The bag is packed with its own things (15.11 Зарево: 15–16 of 16): the room tree makes places, a step at a time,
        # as for any resident; none to be made — the store stays outside.
        import skilltree
        return skilltree.step(ctx, rt, skilltree.ROOM, 1)
    takes = [{"do": "take", "what": "=" + c, "n": n, "pos": pos} for c, n in sorted(items.items(), key=lambda kv: -kv[1])]
    return _lift_deed(ctx, rt, st, block, load=dict(items), takes=takes)


def _lift_deed(ctx, rt, st, block=None, load=None, takes=()):
    """The store empty: taken up into the bag (dig store=true), its record off the board, the deed on to «carry». With
    `takes`: its things taken into the bag first (load — what the bag holds of it, put back once it is set)."""
    import routine as r
    import village
    pos = [int(v) for v in st["pos"][:3]]

    def lifted(state, c, msg, st=st):
        if st.get("id") is not None:         # (a census container the board does not write has no record to take off)
            village.remove_store(c.data, c.id, c.name(c.id), st.get("id"))
        _touch(c, st, {"stage": "carry", "block": block, "load": load or None})
    label = ("переставить склад %s: всё в сумку (%d видов) и поднять %s" % (st.get("id") or "из переписи", len(load), st.get("kind") or "склад")
             if load else "переставить склад %s: пустой %s — поднять" % (st.get("id"), st.get("kind") or "склад"))
    return r.Deed(KEY, label,
                  ["raw", _seq([_goto(pos, 2)] + list(takes) + [{"do": "dig", "cells": [pos], "store": True, "pickup": True}],
                               "склад с прохода: поднять пустой")],
                  ok=r"dug 1 of", claim=True, done=lifted, fail=lambda state, c, msg: _aside(state, 120))


def _adopt_deed(ctx, rt, j):
    """The lifted store is not in the bag but stands inside the building, the board not knowing it (the seq that set it was
    broken off by the resident's own order — 15.11 Ульяна, «разведка» in the middle of a carry): its record written, what of
    the load the bag still holds put into it, the deed on."""
    import compost
    import routine as r
    import storeput
    import village
    box = storeput.storehouse(ctx)
    area = compost.census_area(ctx) if getattr(ctx, "data", None) else None
    if not box or not area or not j.get("kind"):
        return None
    on_board = {_key(s["pos"]) for s in ctx.view.get("stores") or [] if s.get("pos")}
    found = None
    for cs in area.get("stores") or []:
        p = [int(v) for v in (cs.get("pos") or [])[:3]]
        if len(p) == 3 and storeput.in_storehouse(box, p) and _key(p) not in on_board                 and CENSUS_KINDS.get(cs.get("kind")) == j.get("kind"):
            found = p
            break
    if not found:
        return None
    steps = [_goto(storeput.inside_stand(ctx), 1.5)]
    for code2, n2 in sorted((j.get("load") or {}).items(), key=lambda kv: -kv[1]):
        held = ctx.count("^" + re.escape(code2) + "$")
        if held > 0:
            steps.append({"do": "store", "what": "=" + code2, "n": min(int(n2), held), "pos": found, "optional": True})

    def adopted(state, c, msg, found=found):
        sid = village.add_store(c.data, c.id, c.name(c.id), found, j.get("holds") or HOLDS_OF.get(j.get("kind"), ""), kind=j.get("kind"))
        _next(c, dict(j, skip=list(j.get("skip") or []) + [_key(j["pos"]), _key(found)]), None,
              "склад %s переставлен в склад-дом: теперь склад %s у %d %d %d" % ((j.get("id") if j.get("id") is not None else "(из переписи)", sid) + tuple(found)),
              used=[found])
    return r.Deed(KEY, "переставить склад %s: он уже стоит внутри у %d %d %d — записать и сложить вещи" % (
        (j.get("id") if j.get("id") is not None else "из переписи",) + tuple(found)),
        ["raw", _seq(steps, "склад с прохода: вещи в поставленный склад")], claim=True, done=adopted,
        fail=adopted)


def _place_deed(ctx, rt, j):
    """The lifted store set by the village's store on a free cell off the way down, written again as it was — inside the
    storehouse building when one stands (storeput.cells puts its inside first), the walk there through its door."""
    import routine as r
    import storeput
    import village
    rx = KIND_RX.get(j.get("kind") or "")
    if not rx and j.get("block"):
        rx = "^" + re.escape(str(j["block"]).split("-")[0])
    got = storeput.carried(ctx, rx)
    if not got:
        return _adopt_deed(ctx, rt, j)
    code, block, kind, _holds = got
    anchor = storeput.anchor_of(ctx)
    pos = ctx.pos()
    if not anchor or not pos:
        return None
    y = anchor[1] if anchor[1] is not None and math.dist([pos[0], pos[-1]], [anchor[0], anchor[-1]]) > 6         else math.floor(pos[1])
    if j.get("into"):
        # Into the building: its free cells only; none left — back on the cell it was lifted from, never on a new one outside
        # (the endless round of 15.11: every store set outside again was moved again)
        cells = storeput.inside_cells(ctx, kind == "storagevessel") or [list(j["pos"][:3])]
    else:
        cells = storeput.cells(ctx, anchor, y, kind == "storagevessel")
    if not cells:
        return None
    cell = cells[rt.flag("store-move-cell", 0) % len(cells)]
    holds, bkind = j.get("holds") or _holds, j.get("kind") or kind
    box = storeput.storehouse(ctx)
    inside = storeput.in_storehouse(box, cell)

    def put(state, c, msg, cell=cell):
        sid = village.add_store(c.data, c.id, c.name(c.id), cell, holds, kind=bkind)
        text = "склад %s %s: теперь склад %s у %d %d %d" % (
            (j.get("id") if j.get("id") is not None else "(из переписи)",
             "переставлен в склад-дом" if inside else "остался на прежнем месте — внутри места нет" if j.get("into")
             else "переставлен с прохода " + _shut(j), sid) + tuple(cell))
        if j.get("into"):
            _next(c, dict(j, skip=list(j.get("skip") or []) + [_key(j["pos"]), _key(cell)]), None, text, used=[cell])
        else:
            _set_job(c, None, text)
    steps = []
    if inside and not storeput.in_storehouse(box, pos):
        steps.append({"do": "goto", "x": cell[0], "z": cell[-1], "near": 1.5, "optional": True})
    elif math.dist([pos[0], pos[-1]], [anchor[0], anchor[-1]]) > 6:
        steps.append({"do": "goto", "x": cell[0], "z": cell[-1], "near": 2, "optional": True})
    steps.append({"do": "build", "what": storeput.sided(ctx, block, cell), "cells": [cell]})
    for code2, n2 in sorted((j.get("load") or {}).items(), key=lambda kv: -kv[1]):
        steps.append({"do": "store", "what": "=" + code2, "n": n2, "pos": list(cell), "optional": True})
    steps.append({"do": "say", "text": ("Переставил(а) склад в склад-дом: %d %d %d." % tuple(cell) if inside else
                                        "Переставил(а) склад с прохода %s на %d %d %d — %s снова можно пройти." % (
                                            (_shut(j),) + tuple(cell) + ("в дверь" if j.get("why") == "door" else "к погребу",))),
                  "optional": True})
    return r.Deed(KEY, "переставить склад %s: поставить %s у %d %d %d" % ((j.get("id") if j.get("id") is not None else "из переписи", code) + tuple(cell)),
                  ["raw", _seq(steps, "склад с прохода: поставить на новое место")], ok=r"placed 1 of 1", claim=True,
                  done=put, fail=lambda state, c, msg: state.set_flag("store-move-cell", state.flag("store-move-cell", 0) + 1))


def deed(ctx, rt, st, j):
    """The deed's next step for this resident: a trip out, the lift, or nothing (and why, said once)."""
    import compost
    import skilltree
    area = compost.census_area(ctx)
    pos = [int(v) for v in st["pos"][:3]]
    if area is None:
        return None                         # (no fresh census: what lies inside is not known)
    cs = _census_store(area, pos)
    c0, r0 = area.get("center"), area.get("r")
    seen = not (c0 and r0) or math.dist([pos[0], pos[2]], [c0[0], c0[-1]]) <= float(r0)
    if cs is None and not seen:
        return None
    if cs is None:
        # The board's store is not there (lifted by hand, moved — 27.10 Железный Брод: №4 written at 512125 116 513831,
        # the basket with its logs standing at 512128 116 513831): the record follows the store standing a step or three
        # off it that the board does not know, else it goes; the way is free either way.
        import routine as r
        import village
        moved = None if st.get("census") else _moved_to(ctx, area, pos, st.get("kind"))

        def gone(c, st=st, moved=moved):
            jj = job(c) or {}
            text = None
            if st.get("id") is not None:
                village.remove_store(c.data, c.id, c.name(c.id), st.get("id"))
            if moved:
                sid = village.add_store(c.data, c.id, c.name(c.id), moved, st.get("holds") or "", kind=st.get("kind") or "")
                text = "склад %s стоит у %d %d %d, не на проходе %s — запись перенесена (склад %s)" % (
                    (st.get("id"),) + tuple(moved) + (_shut(st), sid))
            else:
                text = "склад %s: на его месте у %d %d %d хранилища нет — убран с доски" % ((st.get("id") or "из переписи",) + tuple(pos))
            if jj.get("into"):
                _next(c, jj, st, text)
            else:
                _set_job(c, None, text)
        return r.Deed(KEY + "-gone", "склад %s на проходе %s: на месте его нет — %s" % (
            st.get("id") or "из переписи", _shut(st), "запись туда, где он стоит" if moved else "убрать с доски"), fn=gone)
    items = _items(cs)
    import stocks
    jj0 = job(ctx) or {}
    if jj0.get("into") and not _room_inside(ctx):
        import routine as r
        return r.Deed(KEY + "-full", "склад-дом полон: %s остаётся снаружи" % (st.get("id") or "склад из переписи"),
                      fn=lambda c: (_set_job(c, None, "склад %s остаётся снаружи: внутри склада-дома места нет" % (st.get("id") or "из переписи")),
                                    _post_left(c)))
    if j and float((stocks.census(ctx.data) or {}).get("ts") or 0) <= float(j.get("t") or 0) + 1:
        return None                         # the census has not looked since the last trip
    free = _free(ctx)
    if free < 1:
        return skilltree.step(ctx, rt, skilltree.ROOM, 1)
    if not items:
        return _lift_deed(ctx, rt, st, cs.get("block"))
    d, _ = _logs_trip(ctx, rt, st, pos, items, free)
    if d is not None:
        return d
    d = _rot_trip(ctx, rt, area, st, pos, items)
    if d is not None:
        return d
    logs = {c for c in items if c.startswith("log-placed-")}
    # (the rot with no compost to go to: into a store as the rest — the compost's own deed carries it on later)
    d, nowhere = _rest_trip(ctx, area, st, pos, items, free, logs, bool((job(ctx) or {}).get("into")))
    if d is not None:
        return d
    left = sorted(set(nowhere) | logs)
    jj = job(ctx) or {}
    if jj.get("into") or (st.get("why") or jj.get("why")) == "door":
        # (a store shutting a door: its few things into the bag with it, lifted in one go, put back once it is set — 16.11
        # Зарево, the vessel before the storehouse's door held one fired brick, and every store was full)
        d = _carry_deed(ctx, rt, st, pos, items, free, cs.get("block"))
        if d is not None:
            return d
    if jj.get("into"):
        # Into the building: what cannot be carried out leaves this store outside; the next one is taken (or the deed ends).
        import routine as r
        return r.Deed(KEY + "-left", "склад %s: вынести не могу (%s) — остаётся снаружи, дальше" % (st.get("id") or "из переписи",
                                                                                              ", ".join(left)),
                      fn=lambda c: _next(c, job(c) or jj, st, "склад %s: вынести не могу (%s) — остаётся снаружи"
                                         % (st.get("id") or "из переписи", ", ".join(left))))
    _aside(rt, LEFT_AGAIN)
    # No room for it is the village's stores being full: marked, so the next store is made (occupation.stores_grow) — the
    # words alone grew nothing (16.11 «Проба» e161: Гостомысл «вынести не могу: burnedbrick-red — места на складах нет»).
    try:
        import village
        name = str(((getattr(ctx, "entries", None) or {}).get(ctx.id) or {}).get("name") or ctx.id)
        village.mark_full(ctx.data, ctx.id, name, left)
    except Exception:      # noqa: BLE001
        pass
    return _say(ctx, rt, "Склад %s стоит на проходе %s; вынести не могу: %s — места на складах нет. Пустой — "
                "переставлю." % (st.get("id") or "у %d %d %d" % tuple(pos), _shut(st), ", ".join(left)), "store-move-said-%s-%d" % (st.get("id"), int(time.time() // LEFT_AGAIN)))


def nodes(ctx, rt):
    """(IMP, Deed): the store on the way down to the cellar emptied, lifted and set elsewhere — by one resident of the
    village at a time (the board's done «store-move»), a near one; the agent's `переставить <N>` gives it to itself."""
    if rt is None or getattr(ctx, "vid", None) is None:
        return
    if (rt.st.get("aside") or {}).get(KEY, 0) > time.time():
        return
    try:
        import lifetree
        if lifetree.sleep_night(ctx):  # (no sleep: the night is for work — 17.11 №3)
            return
    except Exception:      # noqa: BLE001
        pass
    j = job(ctx)
    now = time.time()
    mine = j is not None and int(j.get("by") or -1) == int(ctx.id)
    fresh = j is not None and now - float(j.get("t") or 0) < STALE
    if j and not mine and fresh:
        return                              # a neighbour is at it
    if j and j.get("stage") == "carry":
        if mine:
            d = _place_deed(ctx, rt, j)
            if d is not None:
                yield IMP, d
        elif not fresh:
            import routine as r
            yield IMP, r.Deed(KEY + "-drop", "дело «переставить склад» брошено (короб у %s)" % j.get("name"),
                              fn=lambda c: _set_job(c, None, "дело «переставить склад %s» снято: %s давно не ставит короб"
                                                    % (j.get("id"), j.get("name"))))
        return
    st = _job_store(ctx, j) if j else None
    if j and st is None:
        import routine as r
        yield IMP, r.Deed(KEY + "-drop", "дело «переставить склад»: склада %s на доске нет" % j.get("id"),
                          fn=lambda c: _set_job(c, None))
        return
    if st is None:
        got = blocking(ctx)
        st = got[0] if got else None
    if st is None:
        return
    here = ctx.pos()
    if not mine and (not here or math.dist([here[0], here[-1]], [st["pos"][0], st["pos"][-1]]) > NEAR):
        return
    d = deed(ctx, rt, st, j if mine else None)
    if d is not None:
        yield IMP, d


# ---- the agent's word ----

def start_blocking(ctx, st):
    """`переставить` with no number: the first store that shuts a way (blocking()) given to this resident — a census
    container the board does not write among them (no number to name it by)."""
    j = job(ctx)
    if j and int(j.get("by") or -1) != int(ctx.id) and time.time() - float(j.get("t") or 0) < STALE:
        return None, "склад %s уже переставляет %s" % (j.get("id") or "(из переписи)", j.get("name"))
    if j and j.get("stage") == "carry":
        return None, "сначала поставить поднятый склад %s (он в сумке у %s)" % (j.get("id") or "(из переписи)", j.get("name"))
    rec = {"id": st.get("id"), "pos": list(st["pos"][:3]), "holds": st.get("holds") or "", "kind": st.get("kind") or "",
           "by": ctx.id, "name": ctx.name(ctx.id), "t": 0, "stage": "empty", "word": True, "why": st.get("why")}
    if st.get("census"):
        rec["census"] = True
        rec["block"] = st.get("block")
    _set_job(ctx, rec, "%s переставляет склад %s с прохода %s" % (ctx.name(ctx.id), st.get("id") or "(из переписи)", _shut(st)))
    return st, None


def start(ctx, sid, into=False, every=False, first=False):
    """`переставить <N> [в склад]`, `переставить склады в склад`: the deed given to this resident (a store anywhere, not only
    on the way); words for the agent. into: the store goes inside the storehouse building; every: and then the next outside
    (outside(): the board's, the census's by the stores), until nothing is left or the building is full."""
    if every or into:
        import storeput
        box = storeput.storehouse(ctx)
        if not box:
            return None, "склада-дома нет (достроенного склада на доске деревни не записано)"
        if not storeput.inside_cells(ctx):
            return None, "внутри склада-дома свободных мест нет (вдоль стен всё занято; середина и проход от двери свободны)"
        got = outside(ctx)
        if every or first:
            if not got:
                return None, "снаружи складов, которые можно перенести в склад-дом, нет"
            st = got[0]
        else:
            st = _store(ctx, sid)
            if st is not None and storeput.in_storehouse(box, st.get("pos")):
                return None, "склад %s уже внутри склада-дома" % sid
    else:
        st = _store(ctx, sid)
    if st is None:
        return None, "склада %s на доске нет (board — склады деревни)" % sid
    if st.get("cellar") or st.get("seal"):
        return None, "склад %s — в погребе: его не переставляют этим делом" % sid
    j = job(ctx)
    if j and int(j.get("by") or -1) != int(ctx.id) and time.time() - float(j.get("t") or 0) < STALE:
        return None, "склад %s уже переставляет %s" % (j.get("id"), j.get("name"))
    if j and j.get("stage") == "carry":
        return None, "сначала поставить поднятый склад %s (он в сумке у %s)" % (j.get("id"), j.get("name"))
    if every or into:
        rec = _record(ctx, st, {"all": bool(every)}, [])
    else:
        rec = {"id": st.get("id"), "pos": list(st["pos"][:3]), "holds": st.get("holds") or "", "kind": st.get("kind") or "",
               "by": ctx.id, "name": ctx.name(ctx.id), "t": 0, "stage": "empty", "word": True}
    _set_job(ctx, rec, "%s переставляет склад %s%s" % (ctx.name(ctx.id), st.get("id") or "(из переписи)",
                                                      " в склад-дом" + (", потом остальные снаружи" if every else "") if every or into else ""))
    return st, None
