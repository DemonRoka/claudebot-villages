"""The elder's standing duty «склад и место»: room in the bags and in the stores (27.11.2026 «Проба»: all ten residents'
bags full, mostly with clay — 175, 129… —, dry grass, sticks and raw pots; Тёплый Брод had one basket of 8 places, none free,
and ground piles; Солнечная Поляна a basket and one vessel; the owner: «Я бы предпочёл отдать старейшине приоритетную
подсказку о расширении инвентаря НПС и складов, хранилище — это важно»).

No model here, as with bags (bagduty.py) and spears (armsduty.py). Two parts:

  - measure(data, vid): the numbers in code — residents with full bags, bag places taken of all, bags on the back,
    the village's stores by the census (containers, places, free places that take anything, the vessels' food room,
    ground piles), the surplus carried and stored (clay, dry grass, sticks, reed tops, raw ware…), and what store the
    village can make now, in the order that fits a fresh village: a reed or papyrus basket store, the store's yard
    (piles on the ground — not clay nor dry grass: the game lays neither), a storage vessel of 36 clay, a chest or a
    crate of planks. short — the bags or the stores short of room: the elder's digest then opens with «Главное сейчас:
    место» (village_elder._sec_room), bagduty sets bags for more residents, sooner, first in priority, and the elder's
    own tasks that send someone for more raw stuff are refused;
  - tick(data, vid): the duty itself, at most two tasks of the elder (eldertasks), each first in priority:
      «box»  — the stores short: the work layer's need «короб» (a new store: the occupation takes what the village has —
               reed tops, clay for a vessel, planks — occupation.box_way) for the WHO_MOST residents who can carry the
               makings; no store to make of anything known — «рогоз на короб» (a look round for reed tops);
               done when the stores have room again (or a new store stands since the task was set);
      «room» — the bags short: the goal «место в сумке» (crafttrees: unload to the stores, food to a vessel, logs to the
               stack, a new store by the store from the bag, piles on the yard, a neighbour…) for the fullest residents
               whose goal checks out; a resident with ROOM_OK places free leaves it; none left — done.
    Past its days a task is dropped; the next not before AGAIN_DAYS. All the numbers fine — every open task done.

The tasks carry by = DUTY_BY: the elder's daily run keeps them standing (village_elder.STANDING) and refuses the same lever
from the model (ref «need:короб», «goal:место_в_сумке*1»); its digest names them so the model does not repeat them.
"""
import math
import os
import re
import time

import ctl
import eldertasks

DUTY_BY = "store"
ROOM_TID = "место в сумке"
FULL_FREE = 1               # a bag with this many free places or fewer counts as full
FULL_SHARE = 0.4            # the bags short: so many of the residents (and at least FULL_MOST) have full bags
FULL_MOST = 2
# the stores short: as the work layer's «короб» judges them (stores_short_of — occupation.BOX_ROOM_MIN, GROW_AHEAD)
ROOM_OK = 4                 # a resident with so many free places leaves the «room» task
WHO_MOST = 2                # residents the «box» task names
ROOM_WHO_MOST = 3           # residents the «room» task names
CHECK_MOST = 5              # goals checked by the graph in one look (a check costs 1–5 s)
DAYS = 2                    # a task stands so many game days after the one it was set on
AGAIN_DAYS = 0              # after a task closed: the next one of its kind not before so many game days …
SETTLE = 900                # … nor before so many seconds (the census sees a new store a minute or more late)
EVERY = 600                 # seconds between two looks at one village
BUDGET = 8.0                # seconds of one service step at most (tick_all)
NONE_BACKOFF = 3600         # nobody could take the «room» goal: looked again after this
CENSUS_STALE = 1800         # the census older than this: the stores are not judged (no «box» task opened or closed)
MEMO_SEC = 60               # measure() reused this long (bagduty asks it too)
STATE = "storeduty.json"    # claudebots/elder/<vid>/: {"at", "day": {kind: the day its last task closed}, "tried", "whyNot"}
BOX_TOPS = 24               # reed tops a basket store takes (occupation.BOX_TOPS)
VESSEL_CLAY = 36            # clay a storage vessel takes (cellartree.VESSEL_CLAY)
CHEST_PLANKS, CRATE_PLANKS = 8, 16

# What is carried or stored beyond need — the stuff that fills the bags: (words, codes)
SURPLUS = (("глина", r"^clay-"), ("сухая трава", r"^drygrass$"), ("палки", r"^stick$"), ("дрова", r"^firewood$"),
           ("верхушки рогоза и папируса", r"^(cattail|papyrus)tops$"), ("кремень", r"^flint$"), ("уголь", r"^charcoal$"),
           ("сырая посуда", r"^(bowl|crock|claypot|storagevessel|jug|clayplanter)-.*-raw$"),
           ("сырцовый кирпич", r"^mudbrick-"))
# The raw things a task of the elder must not send residents for while room is short (village_elder.room_refusal)
RAW_TASK_RX = re.compile(r"^(глин|палк|палок|хворост|сухая_трав|трав|кремен|кремн|сено)", re.I)
RAW_NEEDS = ("впрок-глина", "впрок-палки", "впрок-рубка", "впрок-дрова")
STORE_RX = re.compile(r"склад|хранилищ|амбар|кладов|сарай|навес.{0,20}(вещ|запас|припас)|короб|сундук|сосуд", re.I)
ARCH_OPEN = ("queued", "working", "ask", "proposed", "accepting")
CONTAINERS = ("chest", "trunk", "labeledchest", "stationarybasket", "basket", "crate", "storagevessel")
KIND_RU = {"chest": "сундук", "trunk": "сундук", "labeledchest": "сундук", "stationarybasket": "корзина-короб",
           "basket": "корзина", "crate": "ящик", "storagevessel": "сосуд"}
_memo = {}


def _state_path(data, vid):
    return os.path.join(eldertasks.folder(data, vid), STATE)


def _state(data, vid):
    s = ctl.read_json(_state_path(data, vid))
    return s if isinstance(s, dict) else {}


def _save_state(data, vid, s):
    import workplans
    os.makedirs(eldertasks.folder(data, vid), exist_ok=True)
    workplans.atomic(_state_path(data, vid), s)


# ---- the numbers ----

def _bag_items(body):
    out = {}
    for i in (body or {}).get("bag") or []:
        if isinstance(i, dict) and i.get("code"):
            c = str(i["code"]).split(":")[-1]
            out[c] = out.get(c, 0) + int(i.get("n") or 1)
    return out


def _sum(things, rx):
    return sum(int(n or 0) for c, n in (things or {}).items() if re.search(rx, str(c)))


def _area(data, vid):
    import stocks
    cen = stocks.census(data)
    return stocks.area(data, "village-%s" % vid), float(cen.get("ts") or 0)


def stores_of(data, vid):
    """The village's stores by the census: {"kinds": {kind: n}, "n" containers, "slots", "free" (places that take
    anything, stocks.room), "food": [free, all] (the vessels), "piles", "t" (the census's time)} or None unknown."""
    import stocks
    a, ts = _area(data, vid)
    if a is None:
        return None
    try:
        metas = stocks.cellars(data)
    except Exception:      # noqa: BLE001
        metas = None
    kinds, slots = {}, 0
    piles = outside = 0
    for s in a.get("stores") or []:
        k = s.get("kind")
        if k in stocks.NOT_STORES:
            piles += 1 if k == "pile" else 0
            continue
        if k in CONTAINERS:
            kinds[k] = kinds.get(k, 0) + 1
            slots += int(s.get("slots") or 0)
        # (the baskets', chests' free places — not a vessel's, the food's, nor a crate's, one kind each, nor the cellar's:
        # what occupation.room_outside_vessels counts for the work layer's «короб»)
        if k not in ("crate", "storagevessel") and not (metas and s.get("pos") and stocks.cellar_of(s["pos"], metas=metas)):
            outside += int(s.get("free") or 0)
    free = stocks.room(a, data)[0]
    return {"kinds": kinds, "n": sum(kinds.values()), "slots": slots, "free": free, "outside": outside,
            "food": list(stocks.food_room(a)), "piles": piles, "t": ts, "things": stocks._things(a, data)}


def _grow_limits():
    """(full under, grow ahead under, no growth ahead over) of the work layer's «короб» (occupation.stores_room,
    stores_grow): the duty judges the stores as the need does, so its task reaches a resident."""
    try:
        import occupation
        return occupation.BOX_ROOM_MIN, occupation.GROW_AHEAD, occupation.GROW_TOTAL
    except Exception:      # noqa: BLE001
        return 4, 12, 32


def stores_short_of(st):
    """Whether the stores are short of room as the work layer's «короб» judges them: no store at all, fewer than
    BOX_ROOM_MIN places that take anything, or fewer than GROW_AHEAD outside the vessels while all of them are under
    GROW_TOTAL."""
    if st is None:
        return False
    full_under, ahead_under, total_over = _grow_limits()
    return st["n"] == 0 or st["free"] < full_under or (st.get("outside", 0) < ahead_under and st["free"] < total_over)


def measure(data, vid, bots=None, now=None, memo=True):
    """The village's room in numbers (see the module's words). None when it has no residents."""
    import bagduty
    import village_elder
    now = time.time() if now is None else now
    key = (str(data), str(vid))
    m = _memo.get(key)
    if memo and bots is None and m and now - m[0] < MEMO_SEC:
        return m[1]
    bots = village_elder.living(data, vid) if bots is None else bots
    if not bots:
        return None
    people, carried = [], {}
    for k in bots:
        body = bagduty._body(data, k)
        bag = bagduty.bag_of(data, k)
        if not bag:
            continue
        items = _bag_items(body)
        for c, n in items.items():
            carried[c] = carried.get(c, 0) + n
        people.append(dict(bag, id=str(k), name=bots.get(k, str(k)), knife=any(re.match(r"^(knife|scythe)-", c) for c in items),
                           holders=max(0, 4 - bag["worn"])))
    if not people:
        return None
    full = [p for p in people if p["free"] <= FULL_FREE]
    st = None
    try:
        st = stores_of(data, vid)
    except Exception:      # noqa: BLE001 — the census unknown: the bags alone
        st = None
    stale = st is None or now - float(st.get("t") or 0) > CENSUS_STALE
    stored = (st or {}).get("things") or {}
    n = len(people)
    need_free = _grow_limits()[1]
    bags_short = len(full) >= max(FULL_MOST, int(math.ceil(FULL_SHARE * n)))
    stores_short = stores_short_of(st)
    out = {"vid": str(vid), "n": n, "people": people, "full": [p["id"] for p in full],
           "noBag": [p["id"] for p in people if p["worn"] == 0],
           "worn": sum(p["worn"] for p in people), "wearing": sum(1 for p in people if p["worn"] > 0),
           "slots": sum(p["cap"] for p in people), "used": sum(p["used"] for p in people),
           "free": sum(p["free"] for p in people), "stores": st, "stale": stale, "needFree": need_free,
           "carried": {w: _sum(carried, rx) for w, rx in SURPLUS}, "stored": {w: _sum(stored, rx) for w, rx in SURPLUS},
           "bagsShort": bags_short, "storesShort": stores_short, "short": bags_short or stores_short}
    out["make"] = can_make(data, vid, carried, stored, people)
    out["arch"] = open_store_order(data, vid)
    if memo:
        _memo[key] = (now, out)
    return out


def can_make(data, vid, carried, stored, people):
    """[(kind, words, ready)] of the stores the village can make, in the order that fits a fresh village; ready — the makings
    are at hand now (else words say what is missing)."""
    out = []
    tops = _sum(carried, r"^(cattail|papyrus)tops$") + _sum(stored, r"^(cattail|papyrus)tops$")
    knife = any(p.get("knife") for p in people)
    reeds, done = False, {}
    try:
        view = _view(data, vid)
        finds, done = view.get("finds") or {}, view.get("done") or {}
        reeds = bool(finds.get("cattails") or finds.get("reeds") or finds.get("papyrus"))
    except Exception:      # noqa: BLE001
        pass
    if tops >= BOX_TOPS:
        out.append(("reeds", "короб из рогоза или папируса (24 верхушки, есть %d) — 8 мест" % tops, True))
    elif knife:
        out.append(("reeds", "короб из рогоза или папируса (24 верхушки, есть %d; нарезать ножом%s) — 8 мест" % (
            tops, ", заросли известны" if reeds else ", где растёт — не знаем"), reeds))
    yards = [k for k in done if k == "yard" or re.match(r"^yard-\d+$", str(k))]
    out.append(("yard", "площадка у склада: палки, верхушки, сырая посуда — стопками на землю (%s; глину и сухую траву "
                        "игра на землю не кладёт)" % ("площадок %d" % len(yards) if yards else "ещё нет"), True))
    clay = _sum(carried, r"^clay-") + _sum(stored, r"^clay-")
    if clay >= VESSEL_CLAY:
        out.append(("vessel", "сосуд-хранилище из лишней глины (36 на сосуд, глины %d — на %d) с обжигом в ямной печи — "
                              "12 мест" % (clay, clay // VESSEL_CLAY), True))
    planks = _sum(carried, r"^plank-") + _sum(stored, r"^plank-")
    nails = _sum(carried, r"^metalnailsandstrips-") + _sum(stored, r"^metalnailsandstrips-")
    saw = _sum(carried, r"^saw-") + _sum(stored, r"^saw-")
    if planks >= CHEST_PLANKS and nails:
        out.append(("chest", "сундук: 8 досок и гвозди (досок %d) — 16 мест" % planks, True))
    elif planks >= CRATE_PLANKS and saw:
        out.append(("crate", "ящик: 16 досок и пила (досок %d) — под один вид вещей" % planks, True))
    else:
        out.append(("chest", "сундук: 8 досок и гвозди (досок %d%s)" % (planks, ", гвоздей нет" if not nails else ""),
                    False))
    return out


def _view(data, vid):
    import village
    return village.view(village.load(data), place=int(vid) if str(vid).isdigit() else vid)


def open_store_order(data, vid):
    """Words of an open store order — the architect's request or the board's project of a store — or None."""
    try:
        import village_architect
        for r in village_architect.requests(data, vid):
            if r.get("state") in ARCH_OPEN and STORE_RX.search(str(r.get("text") or "")):
                return "заявка архитектору %s «%s»" % (r.get("id"), str(r.get("text") or "")[:60])
    except Exception:      # noqa: BLE001
        pass
    try:
        import village
        for p in village.projects(_view(data, vid)):
            if p.get("kind") in ("storehouse", "store", "shed") or STORE_RX.search(str(p.get("title") or "")):
                return "заказ №%s «%s» (%s)" % (p.get("id"), str(p.get("title") or p.get("kind"))[:60], p.get("state") or "")
    except Exception:      # noqa: BLE001
        pass
    return None


def short(data, vid, bots=None):
    """Whether the village is short of room (the bags or the stores); False when unknown."""
    try:
        m = measure(data, vid, bots)
    except Exception:      # noqa: BLE001
        return False
    return bool(m and m["short"])


def _top(d, most=6):
    rows = sorted(((w, n) for w, n in (d or {}).items() if n), key=lambda kv: -kv[1])[:most]
    return ", ".join("%s %d" % kv for kv in rows)


def lines(m, rec=None, names=None):
    """The digest's section «Главное сейчас: место» — [] when the room is fine."""
    if not m or not m["short"]:
        return []
    names = names or {}

    def nm(ids):
        return ", ".join(names.get(i, i) for i in ids)
    out = []
    head = "Сумки полны у %d из %d жителей (занято %d из %d мест, свободно %d на всех)" % (
        len(m["full"]), m["n"], m["used"], m["slots"], m["free"])
    head += "; сумки за спиной у %d из %d%s." % (m["wearing"], m["n"], ", без сумки за спиной: " + nm(m["noBag"]) if m["noBag"] else "")
    out.append(head)
    st = m.get("stores")
    if st is None:
        out.append("Склады: перепись не знает складов деревни.")
    else:
        kinds = ", ".join("%s ×%d" % (KIND_RU.get(k, k), n) for k, n in sorted(st["kinds"].items())) or "ни одного"
        out.append("Склады: %s — %d мест, под любую вещь свободно %d, в корзинах и сундуках %d (нужно хотя бы %d); в сосудах "
                   "под еду свободно %d из %d; куч на земле %d%s." % (
                       kinds, st["slots"], st["free"], st.get("outside", 0), m["needFree"], st["food"][0], st["food"][1],
                       st["piles"], " (перепись давняя)" if m.get("stale") else ""))
    carried, stored = _top(m["carried"]), _top(m["stored"])
    if carried or stored:
        out.append("Лишнее в сумках: %s; на складах: %s." % (carried or "—", stored or "—"))
    mk = "; ".join("%d) %s%s" % (i, w, "" if ok else " — пока нет") for i, (_k, w, ok) in enumerate(m["make"], 1))
    out.append("Что можно сделать для места, по порядку: 0) сумка за спину каждому (корзина из 10 верхушек — +3 места); "
               + mk + ".")
    mine = [t for t in (rec or {}).get("tasks") or [] if t.get("by") == DUTY_BY and t.get("status", "open") == "open"]
    out.append("Пока места мало, место — прежде прочих дел, кроме голода и беды. Сумки за спину и «склад и место» ведутся "
               "сами%s — не повторяй. Глину, траву, палки впрок не назначай — не примутся. Заявка архитектору на склад — "
               "только если открытой нет (сейчас: %s)." % (
                   " (" + "; ".join("%s «%s» — %s" % (t.get("id"), t.get("title"), nm([str(w) for w in t.get("who") or []])
                                                      or "кто свободен") for t in mine) + ")" if mine else "",
                   m.get("arch") or "нет"))
    return out


def task_refusal(m, lv):
    """Words refusing one of the elder's tasks (a lever's dict) while room is short — more raw stuff gathered — or None."""
    if not m or not m["short"] or not lv:
        return None
    if str(lv.get("need") or "") in RAW_NEEDS:
        return "место: сумки и склады полны — сначала хранилище, а не запас впрок"
    if lv.get("kind") == "goal" and RAW_TASK_RX.match(str(lv.get("arg") or "")):
        return "место: сумки и склады полны — сырья и так много, сначала хранилище"
    return None


def order_refusal(m, text):
    """Words refusing an architect's request for a store while one is open, or None."""
    if not m or not m.get("arch") or not STORE_RX.search(str(text or "")):
        return None
    return "заявка на склад уже открыта: %s" % m["arch"]


# ---- the duty ----

def _open(rec, kind):
    return next((t for t in rec.get("tasks") or [] if t.get("by") == DUTY_BY and t.get("duty") == kind
                 and t.get("status", "open") == "open"), None)


def can_room(data, bot):
    """(True, words) when the goal «место в сумке» checks out for this resident now; (False, words) else."""
    import goals
    try:
        ctx = goals.ctx_for(data, bot)
        r = goals.check(ctx, ctx.rt, ROOM_TID, 1, data=data)
    except Exception as ex:      # noqa: BLE001
        return False, "%s: %s" % (type(ex).__name__, ex)
    return r.get("ok") is True and not r.get("done"), str(r.get("words") or "")


def tick(data, vid, now=None, bots=None, force=False):
    """One look at one village (at most every EVERY seconds): keeps the open tasks, or sets new ones. What was done in
    words, or None."""
    now = time.time() if now is None else now
    st = _state(data, vid)
    if not force and now - float(st.get("at") or 0) < EVERY:
        return None
    st["at"] = round(now)
    try:
        return _tick(data, vid, now, st, bots)
    finally:
        _save_state(data, vid, st)


def _closed(st, kind, day, now):
    for k, v in (("day", day), ("closedAt", round(now))):
        got = st.get(k) if isinstance(st.get(k), dict) else {}
        got[kind] = v
        st[k] = got


def _again(st, kind, day, now):
    """A new task of this kind may be set: AGAIN_DAYS after the last closed, and SETTLE seconds (the census sees a store set
    a minute or more late, the bags unloaded the same)."""
    d = (st.get("day") if isinstance(st.get("day"), dict) else {}).get(kind)
    at = (st.get("closedAt") if isinstance(st.get("closedAt"), dict) else {}).get(kind)
    return (d is None or day >= int(d) + AGAIN_DAYS) and (at is None or now - float(at) >= SETTLE)


def _keep(data, vid, rec, t, m, day, st, bots, now):
    """The open task kept, thinned or closed by the numbers: words of a change, or None."""
    by_id = {p["id"]: p for p in m["people"]}
    who = [str(w) for w in t.get("who") or []]
    if t["duty"] == "box":
        grown = (m["stores"] or {}).get("n", 0) > int(t.get("stores") or 0)
        if int(t.get("until") or day) < day:
            t["status"], t["note"] = "dropped", "срок вышел"
        elif m["stale"]:                    # (the census old: the stores not judged, only the days)
            return None
        elif grown:
            t["status"], t["note"] = "done", "новое хранилище стоит"
        elif not m["storesShort"]:
            t["status"], t["note"] = "done", "место на складах есть: свободно %d" % (m["stores"] or {}).get("free", 0)
        else:
            return None
    else:
        left = [w for w in who if w in by_id and by_id[w]["free"] < ROOM_OK]
        if not left or not m["bagsShort"] and not any(by_id[w]["free"] <= FULL_FREE for w in left):
            t["status"], t["note"] = "done", "место в сумках есть: " + (", ".join(bots.get(w, w) for w in who) or "—")
        elif int(t.get("until") or day) < day:
            t["status"], t["note"] = "dropped", "срок вышел"
        elif left != who:
            t["who"] = left
            return "%s: осталось: %s" % (t["id"], ", ".join(bots.get(w, w) for w in left))
        else:
            return None
    _closed(st, t["duty"], day, now)
    return "%s: %s" % (t["id"], t["note"])


def _box_task(data, vid, rec, m, day, now, bots):
    """The «box» task: the work layer's need «короб» for the residents who can carry the makings, or None."""
    # (ready: reed tops enough, a knife and reeds known, clay for a vessel, planks — the box has something to be made of;
    # else a look round for reeds: a knife alone, no reeds known, is no box — 27.11 review)
    ready = [k for k, _w, ok in m["make"] if ok and k != "yard"]
    need = "короб" if ready else "рогоз на короб"
    first = next((w for k, w, ok in m["make"] if k != "yard" and ok), None)
    # who: room in the bag for the makings (a full bag takes no reed tops — villageneeds._n_box), a knife for the reeds
    ranked = sorted(m["people"], key=lambda p: (-p["free"], not p.get("knife"), int(p["id"]) if p["id"].isdigit() else 0))
    who = [p["id"] for p in ranked[:WHO_MOST]]
    st = m["stores"] or {}
    why = ("склады полны: под любую вещь свободно %d мест из %d, а сумки забиты — нужно новое хранилище%s" % (
        st.get("free", 0), st.get("slots", 0), ": " + first.split(":")[0] if first else ""))
    title = "сделать новое хранилище у склада" if need == "короб" else "найти рогоз или папирус на короб"
    return {"kind": "need", "need": need, "key": need if need == "короб" else "разведка", "arg": "", "title": title,
            "why": why, "who": who, "prio": 1, "from": day, "until": day + DAYS, "status": "open", "note": "",
            "lever": "место", "ref": "need:%s" % need, "by": DUTY_BY, "duty": "box", "stores": st.get("n", 0),
            "made": round(now)}


def _room_task(data, vid, rec, m, day, now, st, bots):
    import goals
    need = sorted((p for p in m["people"] if p["free"] <= FULL_FREE), key=lambda p: (p["free"], -p["used"]))
    picked, why_not = [], []
    for p in need[:CHECK_MOST]:
        ok, words = can_room(data, p["id"])
        if ok:
            picked.append(p)
            if len(picked) >= ROOM_WHO_MOST:
                break
        else:
            why_not.append("%s: %s" % (p["name"], words[:120]))
    if not picked:
        st["tried"], st["whyNot"] = round(now), why_not[:3]
        return None
    st.pop("whyNot", None)
    st.pop("tried", None)
    arg = goals.arg_of(ROOM_TID, 1)
    top = _top(m["carried"], 3)
    why = ("сумка полна — ничего не взять и не сделать: сначала разгрузить на склад, еду — в сосуд, лишнее — на складскую "
           "площадку или соседу%s; места нет — сделать корзину или сумку за спину" % (" (в сумках: %s)" % top if top else ""))
    return {"kind": "goal", "need": None, "key": "цель", "arg": arg, "title": "освободить место в сумке", "why": why,
            "who": [p["id"] for p in picked], "prio": 1, "from": day, "until": day + DAYS, "status": "open", "note": "",
            "lever": "место", "ref": "goal:%s" % arg, "by": DUTY_BY, "duty": "room", "made": round(now)}


def _tick(data, vid, now, st, bots):
    import bagduty
    day = eldertasks.today(data)
    if day is None:
        return None
    import village_elder
    bots = village_elder.living(data, vid) if bots is None else bots
    m = measure(data, vid, bots, now, memo=False)
    if m is None:
        return None
    _memo[(str(data), str(vid))] = (now, m)
    rec = eldertasks.load(data, vid)
    said, changed = [], False
    for kind in ("box", "room"):
        t = _open(rec, kind)
        if t is not None:
            w = _keep(data, vid, rec, t, m, day, st, bots, now)
            if w:
                said.append(w)
                changed = True
    for kind in ("box", "room"):
        if _open(rec, kind) is not None or not _again(st, kind, day, now):
            continue
        task = None
        if kind == "box" and m["storesShort"] and not m["stale"]:
            task = _box_task(data, vid, rec, m, day, now, bots)
        elif kind == "room" and m["bagsShort"]:
            if st.get("tried") and now - float(st["tried"]) < NONE_BACKOFF:
                continue
            task = _room_task(data, vid, rec, m, day, now, st, bots)
        if task is None:
            continue
        task["id"] = bagduty._new_id(data, vid, rec)
        rec["tasks"] = [task] + list(rec.get("tasks") or [])
        changed = True
        said.append("%s: %s — %s" % (task["id"], task["title"], ", ".join(bots.get(k, k) for k in task["who"]) or "кто свободен"))
    if changed:
        eldertasks.save(data, vid, rec)
    return "; ".join(said) or None


def tick_all(data, vids, now=None, budget=None):
    """tick() for the villages given, the longest unlooked first, while the step's seconds last; one village's failure
    never stops the others. [(vid, words)] of what was done."""
    out = []
    budget = BUDGET if budget is None else budget
    t0 = time.time()
    for vid in sorted(vids, key=lambda v: float(_state(data, v).get("at") or 0)):
        if time.time() - t0 > budget:
            break
        try:
            r = tick(data, vid, now)
        except Exception as ex:      # noqa: BLE001
            r = "ошибка: %s: %s" % (type(ex).__name__, str(ex)[:160])
        if r:
            out.append((vid, r))
    return out
