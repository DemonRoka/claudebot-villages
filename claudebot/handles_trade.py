"""Ниточки торговли и связного (handles.py, area «trade & courier»).

For every bot, the NPC market of the mod (Market.cs, Deals.cs `trade`):
- `market` reads the neighbours' offers from their state.json (seller, id, goods, price in rusty gears);
- `forsale` / `unsell` publish and take off the bot's own offer: one instant `trade` order each;
- `buy` looks up the seller's current offer revision itself (its quote) and sends one `trade act=buy`; further than 4 m
  it sends one `come` instead and asks to repeat;
- `keepfood` writes the body's food reserve (claudebots/N/food-reserve.json, FoodReserve.cs): food carried for someone
  that the bot must not eat. The courier's file holds its trip's cargo too: its own part is `agent` {code: n}, which
  merchant.sync_food keeps and adds to the cargo's keep.
For the courier (Клод, courier.py / merchant.py / excavation.py / workrest.py):
- `courier` switches its profile (claudebots/1/courier.json) between the market trip and the tunnel;
- `trip` writes the trades of the trip into the profile (merchant.py walks, buys, sells, delivers, returns the cash);
- `tunnel` reads the excavation's checkpoint and the last scan (excavation.inspect); `tunnel pause N` holds the
  digging only (courier.json hold_until, excavation.held: eating, unloading, rest and sleep go on), `tunnel go` resumes.
The think tree's checks of the area (thinktree.py), the courier's forks the code sees but does not decide:
`want-carried` (a villager's want the courier carries), `trip-ready` (the planned trip can start), `trip-done` (the trip
is settled and the courier stands idle in its mode).
The model decides what, with whom, how much and the words; the routes, the tunnel plan and the lodging stay as the
sessions verified them on 11.10. The courier's memory (routine.json → courier: ledger, checkpoint) lives in the panel's
Routine and is only read here: it is saved over from memory, never merged.
"""
import contextlib
import difflib
import io
import json
import math
import os
import re
import tempfile
import time

import ctl
import items
from handles import Fail, data, handle, me, read_json, write_json
from thinktree import Finding, check

GEAR = "gear-rusty"
CODE_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$")    # Market.cs MarketCode, FoodReserve.cs LiteralFoodCode
NEAR = 3.2              # merchant.approach walks up when further (Market.cs trades within 4 m)
COME_MAX = 64           # `buy` walks up to the seller by itself only this far
ANSWER_WAIT = 15        # seconds for the mod's answer to an instant order (trade)
FRESH = 30              # an older state: the bot is not in the world, or the server is silent
MAX_N, MAX_GEARS = 256, 64      # merchant.valid: a trade's quantity and gears
MAX_CAPITAL = 4096      # merchant.valid: the trips' capital, added up over all trips
TRADE_ID = re.compile(r"^t(\d+)$")
TOOLS = items.tool_prefixes(items.tools("spear", "bow"), dashless=("tongs",))       # the courier's own work, not wares
_KNOWN = {}             # data folder -> the game's codes (admin-itemdefs.json)


# ---- words ----

def _gw(n, acc=False):
    """1 шестерёнка (за 1 шестерёнку), 2 шестерёнки, 5 шестерёнок."""
    n = int(n)
    if n % 10 == 1 and n % 100 != 11:
        return "%d %s" % (n, "шестерёнку" if acc else "шестерёнка")
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "%d шестерёнки" % n
    return "%d шестерёнок" % n


def _za(n):
    return "за " + _gw(n, acc=True)


def _pl(n, one, few, many):
    """1 сделка, 2 сделки, 5 сделок."""
    n = int(n)
    if n % 10 == 1 and n % 100 != 11:
        return "%d %s" % (n, one)
    return "%d %s" % (n, few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many)


def _case(name, gen):
    """A name in the genitive (у Жданы, у Гордея, у Клода) or the dative (Ждане, Гордею, Клоду); Аве stays Аве."""
    low = name[-1:].lower()
    if low == "а":
        return name[:-1] + ("и" if name[-2:-1].lower() in "гкхжчшщ" else "ы") if gen else name[:-1] + "е"
    if low == "я":
        return name[:-1] + ("и" if gen else "е")
    if low == "й":
        return name[:-1] + ("я" if gen else "ю")
    if low in "еиоуыэюь":
        return name
    return name + ("а" if gen else "у")


def _ago(sec):
    m = max(0, int(sec // 60))
    return "только что" if m < 1 else "%d мин назад" % m if m < 90 else "%d ч назад" % (m // 60)


def _dist_text(d):
    return "в %d м" % d if d < 1000 else "далеко (%.1f км)" % (d / 1000)


def _text(rest, kv, known):
    """The model's words: the loose words, and a «ключ=значение» inside them that was not a known key."""
    parts = [str(w) for w in rest]
    parts += ["%s=%s" % (k, v) for k, v in kv.items() if k not in known]
    return " ".join(parts).strip().strip("'\"").strip()


# ---- the bots ----

def _entries():
    return ctl.bots_list() or [me()]


def _entry(bid, entries=None):
    return next((e for e in entries or _entries() if e["id"] == int(bid)), {"id": int(bid), "name": str(bid)})


def _name(bid, entries=None):
    return _entry(bid, entries).get("name") or str(bid)


def _stem(name):
    n = name.lower()
    return n[:-1] if n[-1:] in "аяьй" else n


def _bot(word, entries=None):
    """A bot of bots.json by its id or its name in any case (Ждана, Ждане; Гордею; Клоду); None if none."""
    entries = entries if entries is not None else _entries()
    w = str(word or "").strip().strip(",.!?:;'\"").lower()
    if not w:
        return None
    if w.isdigit():
        return next((e for e in entries if e["id"] == int(w)), None)
    exact = [e for e in entries if (e.get("name") or "").lower() == w]
    if exact:
        return exact[0]
    hits = [e for e in entries if e.get("name") and w.startswith(_stem(e["name"])) and len(w) <= len(e["name"]) + 2]
    return hits[0] if len(hits) == 1 else None


def _bag_of(bot):
    """(code, n) of the bot's bag, as its state shows it."""
    st = _state({"id": int(bot)})
    return [(i.get("code"), int(i.get("n", 1))) for i in (st.get("bot") or {}).get("bag") or []]


def _state(entry):
    rel = entry.get("state") or "claudebots/%d/state.json" % entry["id"]
    return read_json(os.path.join(data(), *rel.split("/")), {}) or {}


def _alive(st):
    """A fresh state with the body in the world."""
    return bool(st) and time.time() - float(st.get("ts") or 0) <= FRESH and bool(st.get("bot"))


def _pos(st):
    return (st.get("bot") or {}).get("pos")


def _in_bag(st, code):
    """Exactly this code in the bag: Market.cs pays and takes from the bag, not from the hands."""
    return sum(int(i.get("n", 1)) for i in (st.get("bot") or {}).get("bag") or [] if i.get("code") == code)


def _carried(st, code):
    """In the bag and the hands (the routine's count, merchant.py counts so)."""
    from carried import hand_stack
    b = st.get("bot") or {}
    n = _in_bag(st, code)
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v and v.get("code") == code:
            n += int(v.get("n", 1))
    return n


def _task(st):
    return str((st.get("bot") or {}).get("task") or "")


def _idle(st):
    """Market.cs trades only with no work in hand, or resting / waiting."""
    t = _task(st).split()
    return not t or t[0] in ("rest", "wait")


# ---- the market's offers ----

def _gears(offer):
    """The price in rusty gears if it is exactly that (what Market.cs takes); None: an offer for players."""
    price = offer.get("price") or []
    if len(price) == 1 and str(price[0].get("what") or "").lstrip("=") == GEAR:
        return int(price[0].get("n") or 0)
    return None


def _goods(offer):
    """(code, n) of a carried ware; None for a work (task) or a broad matcher."""
    g = offer.get("give") or {}
    what = str(g.get("what") or "").lstrip("=")
    if what.startswith("game:"):
        what = what[5:]
    if offer.get("task") or not CODE_RX.match(what):
        return None
    return what, int(g.get("n") or 1)


def _offer_line(o):
    g, p = _goods(o), _gears(o)
    what = "%s ×%d" % g if g else "«%s»" % str(o.get("text") or "")[:50]
    if p is not None:
        price = _za(p)
    else:
        price = "за " + (", ".join("%s ×%s" % (x.get("name") or x.get("what"), x.get("n")) for x in o.get("price") or []) or "даром")
    return "%s %s %s%s" % (o.get("id"), what, price, " (для %s)" % _case(str(o["buyer"]), True) if o.get("buyer") else "")


def _offer_id(word, prefix="o"):
    w = str(word or "").strip().lower()
    if w.isdigit():
        return prefix + w
    return w if re.match(r"^%s\d+$" % prefix, w) else None


def _mine_offers(st):
    return (st.get("trade") or {}).get("offers") or []


def _known():
    """The game's codes (admin-itemdefs.json, AdminLink writes it at the server's start); None if it is not there."""
    folder = data()
    if folder not in _KNOWN:
        items = read_json(os.path.join(folder, "admin-itemdefs.json"), None)
        _KNOWN[folder] = {str(x.get("c"))[5:] for x in items or [] if isinstance(x, dict) and str(x.get("c") or "").startswith("game:")}
    return _KNOWN[folder] or None


def _code(word):
    """An exact item code as the bag shows it (Market.cs, FoodReserve.cs: no matchers); checked against the game's."""
    c = str(word or "").strip().lstrip("=").lower()
    if c.startswith("game:"):
        c = c[5:]
    if not CODE_RX.match(c):
        raise Fail("«%s» — не точный код вещи (как в сумке: vegetable-onion, resin, clay-red)" % word)
    known = _known()
    if known is not None and c not in known:
        # «onion» → vegetable-onion, seeds-onion before crop-onion-4: a whole word of the code first, then the shortest.
        near = sorted((k for k in known if c in k), key=lambda k: (not (k.endswith("-" + c) or k.startswith(c + "-")), len(k)))[:4] or \
            difflib.get_close_matches(c, [k for k in known if k[:2] == c[:2]], 3, 0.75)
        raise Fail("в игре нет вещи %s%s" % (c, " — может, " + ", ".join(near) if near else ""))
    return c


def _count(value, what, lo, hi):
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if type(value) is not int or not lo <= value <= hi:
        raise Fail("%s — целое число от %d до %d" % (what, lo, hi))
    return value


def _code_n(words, kv, lo=1, hi=MAX_N):
    """'resin:8', 'resin 8' or 'resin n=8': the code, how many, and the words left."""
    if not words:
        raise Fail("что? <код>:<сколько>, например resin:8")
    first, rest = str(words[0]), [str(w) for w in words[1:]]
    n = kv.get("n")
    if ":" in first:
        first, _, n = first.partition(":")
    elif n is None and rest and rest[0].isdigit():
        n = rest.pop(0)
    code = _code(first)
    if n is None or n == "":
        raise Fail("сколько? %s:<сколько>" % code)
    return code, _count(n, "сколько", lo, hi), rest


def _price(kv, rest):
    p = kv.get("price", kv.get("gears"))
    if p is None and rest and rest[0].isdigit():
        p = rest.pop(0)
    if p is None:
        raise Fail("цена? price=<шестерёнок> (ржавые шестерёнки, от 1 до %d)" % MAX_GEARS)
    return _count(p, "цена в шестерёнках", 1, MAX_GEARS)


def _ask(order):
    """One instant order to this bot and its answer (the mod's `trade` answers at once): (state, msg)."""
    import macros
    return macros.ask(order, ANSWER_WAIT)


def _silent(oid_hint=""):
    return "приказ отправлен, но мод не ответил за %d с (сервер не отвечает?) — он выполнит его, когда прочтёт%s" % (
        ANSWER_WAIT, oid_hint)


# ---- the courier's profile, ledger and checkpoint (read only, except courier.json) ----

def _courier_path(bot):
    return os.path.join(data(), "claudebots", str(bot), "courier.json")


def _routine_file(bot, folder=None):
    """routine.json of the bot; folder — the data folder (a think-tree check passes its view's), else ctl's."""
    return read_json(os.path.join(folder or data(), "claudebots", str(bot), "brain", "routine.json"), {}) or {}


def _memory(bot, folder=None):
    """The courier routine's memory as it last saved it (courier.py: routine.json → courier)."""
    return _routine_file(bot, folder).get("courier") or {}


def _ledger(bot, folder=None):
    m = _memory(bot, folder).get("market") or {}
    return m.get("trades") or {}, int(m.get("returned") or 0)


class _Shim:
    """merchant.closing() reads a routine's memory: a copy of the saved one, nothing written back."""

    def __init__(self, mem):
        self.mem = json.loads(json.dumps(mem))

    def memory(self):
        return self.mem


def _courier(need=True):
    """(bot, board, the profile as written, the profile as courier.py accepts it or None)."""
    import courier
    import village
    bot = me()["id"]
    board = village.load(data())
    raw = read_json(_courier_path(bot), None)
    if not isinstance(raw, dict):
        raise Fail("у тебя нет профиля связного — его заводит админ")
    cfg = courier.profile(data(), bot, board)
    if need and cfg is None:
        raise Fail("профиль связного выключен или неверен — включает и чинит админ; сейчас ничего не меняю")
    return bot, board, raw, cfg


def _disabled_line(raw):
    until = raw.get("assigned_until")
    if raw.get("enabled") is True and isinstance(until, (int, float)) and not isinstance(until, bool):
        # A hand whose errand ran out (12.10: «включает и чинит админ» — Клод waited an hour for an admin
        # while the three hours of the tunnel errand were simply over).
        return ("поручения сейчас нет%s — тело отдыхает между делами. Продолжить проходку: поручение тоннель [часов]"
                % (" (проходка была поручена до %s)" % time.strftime("%H:%M", time.localtime(until)) if until else ""))
    return "связной выключен: профиль %s — включает и чинит админ (режим в профиле: %s)" % (
        "отключён" if raw.get("enabled") is not True else "не проходит проверку", MODES.get(raw.get("mode"), raw.get("mode")))


def _check_profile(cfg, bot, board):
    """courier.profile — the courier's own reader — on a candidate, in a scratch folder: what it would accept."""
    import courier
    with tempfile.TemporaryDirectory(prefix="courier-check-") as tmp:
        path = os.path.join(tmp, "claudebots", str(bot), "courier.json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False)
        return courier.profile(tmp, bot, board)


def _commit(cand, raw, bot, board):
    """Writes the profile after the courier's own checks, and reads it back as the panel will; else puts it back."""
    import courier
    import merchant
    if cand.get("trades") is not None and not merchant.valid(cand):
        if not isinstance(cand.get("treasury"), list):
            raise Fail("в профиле нет казны (treasury) — её задаёт админ")
        if not 0 < int(cand.get("capital") or 0) <= MAX_CAPITAL:
            raise Fail("капитал рейсов в профиле вышел бы за %d шестерёнок — нужен новый учёт рейсов, скажи админу" % MAX_CAPITAL)
        raise Fail("сделки рейса не прошли проверку связного (merchant.valid) — не записываю")
    if _check_profile(cand, bot, board) is None:
        raise Fail("связной не принял бы такой профиль — не записываю")
    path = _courier_path(bot)
    write_json(path, cand)
    if courier.profile(data(), bot, board) is None:
        write_json(path, raw)
        raise Fail("после записи профиль не прочитался — вернул как было")


def _spot(cfg, pos):
    """Where the courier is for its plans: "village", "home" (on the surface round the base: the trip's first leg walks
    from there), "away" (underground — the tunnel, the cellar — or far off), None (not in the world)."""
    if not pos:
        return None
    if math.dist(pos, cfg["village"]) < 180:
        return "village"
    base = cfg["base"]
    if math.hypot(pos[0] - base[0], pos[2] - base[2]) <= cfg.get("radius", 180) and pos[1] >= base[1] - 4:
        return "home"
    return "away"


SPOT = {"village": "в деревне", "home": "у дома", "away": "под землёй или в пути", None: "не в мире"}
MODES = {"market": "торговый рейс", "excavation": "проходка", None: "доставка по договорам"}


def _routine_line(bot):
    st = _routine_file(bot)
    if st.get("on") is False:
        return "распорядок выключен (включает админ)"
    left = float(st.get("pausedUntil") or 0) - time.time()
    if left > 0:
        return "распорядок на паузе ещё %d мин" % (left // 60 + 1)
    return "распорядок идёт"


def _trip_view(raw, bot, folder=None):
    """The trip as merchant.py sees it: pending trades (not done), in flight (a quote taken), purchases still to hand
    over, cash still to return; closing — merchant.closing() on the saved memory."""
    import merchant
    recs, returned = _ledger(bot, folder)
    trades = [t for t in raw.get("trades") or [] if isinstance(t, dict) and t.get("id") and t.get("side") in ("buy", "sell")
              and all(type(t.get(k)) is int for k in ("peer", "n", "gears")) and t.get("code")]

    def rec(t):
        return recs.get(t["id"]) or {}
    pending = [t for t in trades if not rec(t).get("done")]
    flying = [t for t in pending if rec(t).get("quote")]
    hand_over = [(t, t["n"] - int(rec(t).get("delivered") or 0)) for t in trades
                 if t.get("side") == "buy" and t.get("deliver") and rec(t).get("done") and t["n"] > int(rec(t).get("delivered") or 0)]
    balance = int(raw.get("capital") or 0) + sum(t["gears"] * (1 if t["side"] == "sell" else -1) for t in trades)
    cash = 0 if pending else max(0, balance - returned)
    closing = False
    if trades and isinstance(raw.get("treasury"), list):
        try:
            closing = merchant.closing(_Shim(_memory(bot, folder)), raw)
        except (KeyError, TypeError):
            closing = False
    return dict(trades=trades, pending=pending, flying=flying, hand_over=hand_over, cash=cash, closing=closing,
                done=len(trades) - len(pending), returned=returned)


def _trade_text(t, entries, treasury=None):
    who = _name(t["peer"], entries)
    if t["side"] == "buy":
        s = "купить у %s %s ×%d %s" % (_case(who, True), t["code"], t["n"], _za(t["gears"]))
        d = t.get("deliver") or {}
        if d.get("bot"):
            s += " → %s" % _name(d["bot"], entries)
        elif d.get("store"):
            s += " → казна" if d["store"] == treasury else " → склад %s" % " ".join(str(v) for v in d["store"])
    else:
        s = "продать %s %s ×%d %s" % (_case(who, False), t["code"], t["n"], _za(t["gears"]))
    return "%s [%s]" % (s, t["id"])


def _next_id(raw, recs):
    used = [int(raw.get("trade_seq") or 0)]
    for tid in [t.get("id") for t in raw.get("trades") or [] if isinstance(t, dict)] + list(recs):
        m = TRADE_ID.match(str(tid))
        if m:
            used.append(int(m.group(1)))
    return "t%d" % (max(used) + 1)


def _deliver(to, raw, board, entries, bot):
    """to= of a purchase: whom the courier hands it to at home — a resident of the base, the treasury, a base store."""
    w = str(to).strip().lower()
    if w in ("казна", "казну", "treasury"):
        return {"store": list(raw["treasury"])}
    m = re.match(r"^(?:склад|store)-?(\d+)$", w)
    if m:
        s = next((s for s in board.get("stores") or [] if s.get("id") == int(m.group(1))), None)
        if not s:
            raise Fail("на доске базы нет склада %s" % m.group(1))
        if math.dist(s["pos"], raw["base"]) > raw.get("radius", 180):
            raise Fail("склад %s не на базе" % m.group(1))
        return {"store": list(s["pos"])}
    b = _bot(to, entries)
    if not b or b["id"] == bot:
        raise Fail("кому отдать дома? to=Имя (житель базы), to=казна или to=склад<N>")
    if ((board.get("members") or {}).get(str(b["id"])) or {}).get("village") is not None:
        raise Fail("%s живёт в деревне — дома рейс отдаёт жителю базы, в казну или на склад" % b["name"])
    return {"bot": b["id"]}


def _set_mode(new, bot, board, raw, cfg):
    """courier.json → mode: "market" (the trip) or "excavation" (the tunnel), after the checks the routine would hit."""
    import excavation
    if raw.get("mode") == new:
        return "уже %s" % MODES[new]
    st = _state(_entry(bot))
    spot = _spot(raw, _pos(st)) if _alive(st) else None
    trip = _trip_view(raw, bot)
    cand = dict(raw)
    cand["mode"] = new
    if new == "market":
        if not trip["pending"] and not trip["closing"]:
            raise Fail("в рейсе нет новых сделок — сначала trip buy|sell …")
        recs, _ = _ledger(bot)
        for t in trip["trades"]:
            terms = (recs.get(t["id"]) or {}).get("terms")
            if terms and terms != [t[k] for k in ("side", "peer", "code", "n", "gears")]:
                raise Fail("условия сделки %s изменены после начала — нужна новая сделка (trip drop, trip buy|sell)" % t["id"])
        if spot == "away":
            raise Fail("ты под землёй (тоннель, погреб) или далеко от дома — рейс начинается от дома: дождись, пока "
                       "распорядок выведет тебя наверх (разгрузка, ночлег), потом courier market")
    else:
        p = excavation.document(data(), bot, str(raw.get("work") or ""))
        if not p:
            raise Fail("плана проходки нет или он не читается — его чертит админ")
        ex = _memory(bot).get("excavation") or {}
        if ex.get("signature") and ex["signature"] != p["_signature"]:
            raise Fail("план проходки изменён после начала — нужна сверка (админ)")
        if ex.get("work") in (None, raw.get("work")) and int(ex.get("index") or 0) >= len(p["segments"]):
            raise Fail("проходка %s уже закончена (%d участков) — новый план чертит админ" % (raw.get("work"), len(p["segments"])))
        if spot == "village":
            raise Fail("ты в деревне — проходка у дома: сначала рейс вернёт тебя (courier market доведёт дорогу)")
        if raw.get("mode") == "market" and (trip["flying"] or trip["closing"]):
            busy = [t["id"] for t in trip["flying"]] or ["отдать купленное или вернуть деньги в казну"]
            raise Fail("рейс не закрыт (%s) — распорядок доведёт его в режиме рейса, потом courier tunnel" % ", ".join(busy))
    _commit(cand, raw, bot, board)
    tail = "" if spot else " (тебя сейчас нет в мире — начнёт, когда появишься)"
    if new == "market":
        need = sum(t["gears"] for t in trip["pending"] if t["side"] == "buy")
        have = _carried(st, GEAR)
        if need > have:
            tail += "; на покупки — %s, при себе %s: возьми из казны (take what==%s n=%d pos=%s)" % (
                _gw(need), _gw(have), GEAR, need - have, ",".join(str(v) for v in raw["treasury"]))
        return "режим: торговый рейс (%s) — распорядок сам пойдёт в деревню; %s%s" % (
            _pl(len(trip["pending"]), "сделка", "сделки", "сделок"), _routine_line(bot), tail)
    return "режим: проходка %s — распорядок вернётся к забою по плану; %s%s" % (raw.get("work"), _routine_line(bot), tail)


def _tunnel_line(raw, bot, full=True):
    import excavation
    work = raw.get("work")
    if not work:
        return "проходки нет"
    p = excavation.document(data(), bot, str(work))
    if not p:
        return "план проходки %s не читается" % work
    ex = _memory(bot).get("excavation") or {}
    idx = int(ex.get("index") or 0) if ex.get("work") in (None, work) else 0
    segs = p["segments"]
    length = int(p.get("length") or sum(len(s["stations"]) for s in segs))
    if idx >= len(segs):
        out = "проходка %s закончена: %d участков, %d м" % (work, len(segs), length)
        if raw.get("road"):
            import tunnelroad
            out += "; " + tunnelroad.line(p, raw, _memory(bot).get("road") or {})
        return out
    line = "проходка %s: участок %d из %d, пройдено ~%d из %d м" % (
        work, idx + 1, len(segs), sum(len(s["stations"]) for s in segs[:idx]), length)
    if ex.get("signature") and ex["signature"] != p["_signature"]:
        return line + "; план изменён после начала — нужна сверка (админ)"
    scan = ex.get("scan") or {}
    if scan.get("index") == idx and scan.get("message"):
        remaining, error = excavation.inspect(segs[idx], scan["message"])
        if error and error.startswith("Под будущим проходом нет пола"):
            # 12.10: not a stop any more — the routine lays the void as it digs (tunnelfill.py)
            line += "; впереди пустота под полом — распорядок закладывает её сам (настил), ждать никого не нужно"
        elif error:
            line += "; стоит: %s" % error if full else "; стоит (подробно: tunnel)"
            if full:
                line += " (осмотр %s)" % _ago(time.time() - float(scan.get("at") or 0))
        elif remaining:
            line += "; на участке осталось %d клеток" % len(remaining)
    return line


def _span(hours, kind):
    if len(hours) != 24 or kind not in hours or all(h == kind for h in hours):
        return None
    parts = []
    for s in range(24):
        if hours[s] == kind and hours[(s - 1) % 24] != kind:
            e = s
            while hours[(e + 1) % 24] == kind:
                e = (e + 1) % 24
            parts.append("%d–%d" % (s, (e + 1) % 24))
    return ", ".join(parts)


def _rest_line(raw, bot):
    import mind
    import workrest
    if not workrest.enabled(raw):
        return "отдых связного не настроен (нет постели и пути) — отдыхает по распорядку"
    m = read_json(os.path.join(data(), "claudebots", str(bot), "brain", "mind.json"), {}) or {}
    hours = m.get("hours") if mind.enabled(data()) else None
    sleep, joy = (_span(hours, "sleep"), _span(hours, "joy")) if hours else ("22–6", "19–22")
    needs = m.get("needs") or {}
    tired = ", бодрость %d%%, досуг %d%%" % (round(100 * float(needs.get("rest", .8))), round(100 * float(needs.get("joy", .6)))) \
        if needs else ""
    return "смена: сон %s, досуг %s%s; ночлег — своя постель у дома (часы — mind schedule)" % (sleep or "—", joy or "—", tired)


# ==== the market: every bot ====

@handle("market", "[продавец|код]", "что продают соседи-боты за шестерёнки: продавец, номер, вещь, сколько, цена, для кого",
        aliases=("рынок",),
        help="""Рынок ботов: предложения соседей (их выставляют ниточкой forsale), из их состояния.
  market                все предложения;  market Гордей — только его;  market resin — только эта вещь
Строка: «Гордей o1: resin ×8 за 2 шестерёнки — для тебя, в 12 м». Купить — buy <продавец> <номер>, рядом (до 4 м).
Предложения «для Имя» купит только он. Цены не в шестерёнках — для игроков (по ссылке [Торговля] во вкладке бота).""")
def h_market(words, kv):
    """The neighbours' offers (state.json → trade.offers) that a bot can buy: a ware for rusty gears."""
    mine = me()
    entries = _entries()
    want = " ".join(str(w) for w in words).strip()
    seller = _bot(want, entries) if want else None
    code = want.lstrip("=").lower() if want and not seller else None
    my = _state(mine)
    here = _pos(my) if _alive(my) else None
    lines, players_only = [], 0
    for e in entries:
        if e["id"] == mine["id"] or (seller and e["id"] != seller["id"]):
            continue
        st = _state(e)
        for o in _mine_offers(st):
            g, p = _goods(o), _gears(o)
            if g is None or p is None:
                players_only += 1
                continue
            if code and code not in g[0]:
                continue
            notes = []
            if o.get("buyer"):
                notes.append("для тебя" if str(o["buyer"]).lower() == (mine.get("name") or "").lower()
                             else "для %s" % _case(str(o["buyer"]), True))
            else:
                notes.append("всем")
            if not _alive(st):
                notes.append("продавца нет в мире")
            elif here and _pos(st):
                notes.append(_dist_text(math.dist(here, _pos(st))))
            lines.append("%s %s: %s ×%d %s — %s" % (e.get("name"), o.get("id"), g[0], g[1], _za(p), ", ".join(notes)))
    if not lines:
        who = " у %s" % _case(seller["name"], True) if seller else ""
        return "сейчас%s ничего не продаётся за шестерёнки%s" % (
            who, "; ещё %d предложений только для игроков" % players_only if players_only else "")
    tail = "у тебя %s в сумке; купить — buy <продавец> <номер> (рядом, до 4 м)" % _gw(_in_bag(my, GEAR))
    return "\n".join(lines[:12] + (["… и ещё %d" % (len(lines) - 12)] if len(lines) > 12 else []) + [tail])


def _my_offers_line(st):
    offers = _mine_offers(st)
    if not offers:
        return "у тебя ничего не выставлено; выставить — forsale <код>:<сколько> price=<шестерёнок> '<слова>'"
    return "мои предложения: %s — снять: unsell <номер>" % "; ".join(_offer_line(o) for o in offers)


def _trip_guard(code=None, offer=None, seller=None):
    """The courier's own trip owns its trades: a hand-made trade beside it would spoil the trip's ledger."""
    bot = me()["id"]
    if read_json(_courier_path(bot), None) is None:
        return
    try:
        _, board, raw, cfg = _courier(need=False)
    except Fail:
        return
    if cfg is None or raw.get("mode") != "market":
        return
    trip = _trip_view(raw, bot)
    if not trip["pending"] and not trip["closing"]:
        return
    import merchant
    for t in trip["pending"]:
        if offer is not None and t["side"] == "buy" and t["peer"] == seller and merchant.matches(offer, t):
            raise Fail("это покупка рейса %s — её сделает распорядок связного сам" % t["id"])
        if code is not None and t["code"] == code and t["side"] == "sell":
            raise Fail("эту вещь продаёт рейс (%s) — партию выставит распорядок сам" % t["id"])
    if offer is not None:
        raise Fail("идёт торговый рейс: лишняя покупка сломает его счёт — добавь её в рейс (trip buy …)")


@handle("forsale", "<код>:<сколько> price=<шестерёнок> '<слова>' [buyer=Имя]",
        "выставить свою вещь на продажу за ржавые шестерёнки (соседям и игрокам; buyer= — только ему); без слов — мои",
        aliases=("продам",),
        help="""Выставить партию своей вещи на рынок ботов (и в список [Торговля] для игроков):
  forsale resin:8 price=2 'Восемь комков смолы, как договорились' buyer=<Имя>
Код — точный, как в сумке; цена — ржавые шестерёнки (gear-rusty), 1–64; слова увидит покупатель.
buyer=Имя — партия только для этого соседа-бота (игроку buyer не ставь: он заказывает по ссылке).
Товар держи в сумке: покупают сразу целиком, рядом (до 4 м). Пока предложение висит, распорядок его бережёт и не отдаёт.
Без слов — мои предложения. Снять — unsell <номер>. Сделка с игроком за работу — offer.""")
def h_forsale(words, kv):
    """One `trade list=offer act=add` order: price = one stack of rusty gears, give = an exact code (Market.cs)."""
    mine = me()
    my = _state(mine)
    if not words and not kv:
        return _my_offers_line(my)
    code, n, rest = _code_n(words, kv)
    if code == GEAR:
        raise Fail("шестерёнки — это деньги, их не продают")
    price = _price(kv, rest)
    text = _text(rest, kv, ("n", "price", "gears", "buyer", "contract"))
    if not text:
        raise Fail("нужны слова для покупателя в кавычках: forsale %s:%d price=%d '…'" % (code, n, price))
    order = {"do": "trade", "list": "offer", "act": "add", "price": "%s:%d:шестерёнок" % (GEAR, price),
             "give": {"what": "=" + code, "n": n}, "text": text[:300]}
    buyer = None
    if kv.get("buyer"):
        b = _bot(kv["buyer"])
        if not b:
            raise Fail("buyer — только сосед-бот по имени; игроку buyer не ставь: он закажет по ссылке [Торговля]")
        if b["id"] == mine["id"]:
            raise Fail("себе не продают")
        buyer = order["buyer"] = b["name"]
    if kv.get("contract"):
        if not re.fullmatch(r"[A-Za-z0-9-]{1,48}", str(kv["contract"])):
            raise Fail("contract — короткое имя уговора: буквы, цифры, дефис")
        order["contract"] = str(kv["contract"])
    for o in _mine_offers(my):
        if _goods(o) == (code, n) and _gears(o) == price and (o.get("buyer") or None) == buyer:
            raise Fail("такое уже выставлено: %s" % o.get("id"))
    _trip_guard(code=code)
    st, msg = _ask(order)
    if st is None:
        return _silent()
    if st != "ok":
        raise Fail("мод не выставил: %s" % msg)
    oid = msg.split()[-1] if msg.startswith("added") else "?"
    have = _in_bag(my, code)
    short = "" if have >= n else "; в сумке пока %d из %d — купить смогут, когда наберётся вся партия" % (have, n)
    return "выставлено %s: %s ×%d %s%s%s" % (oid, code, n, _za(price), " для %s" % _case(buyer, True) if buyer else " всем", short)


@handle("unsell", "<номер>", "снять своё предложение с рынка (номер o1…; без слов — мои предложения)",
        help="""Снять своё предложение: unsell o2 (или unsell 2). Без слов — что у тебя выставлено.
Партию рейса связного снимает trip drop <сделка>.""")
def h_unsell(words, kv):
    """One `trade list=offer act=del` order for an offer of this bot."""
    mine = me()
    my = _state(mine)
    if not words:
        return _my_offers_line(my)
    oid = _offer_id(words[0])
    if not oid:
        raise Fail("номер предложения: unsell o1")
    offers = _mine_offers(my)
    found = next((o for o in offers if o.get("id") == oid), None)
    if my and not found:
        raise Fail("у тебя нет предложения %s; %s" % (oid, _my_offers_line(my)))
    if found and found.get("contract") and read_json(_courier_path(mine["id"]), None) is not None:
        raw = read_json(_courier_path(mine["id"]), {}) or {}
        if any(t.get("id") == found["contract"] and t.get("side") == "sell" for t in raw.get("trades") or []):
            raise Fail("это партия рейса %s — отмени сделку: trip drop %s (предложение снимется)" % (found["contract"], found["contract"]))
    st, msg = _ask({"do": "trade", "list": "offer", "act": "del", "item": oid})
    if st is None:
        return _silent()
    if st != "ok":
        raise Fail("мод не снял: %s" % msg)
    return "снято %s%s" % (oid, ": " + _offer_line(found).split(" ", 1)[1] if found else "")


@handle("buy", "<продавец> <номер>", "купить предложение соседа-бота за шестерёнки: цену и номер сверю сам; далеко — сначала подойду",
        body=True, aliases=("куплю",),
        help="""Купить партию у соседа-бота: buy Гордей o1 (номер — из market). Платишь ржавыми шестерёнками из сумки.
Сверяю сам: предложение ещё висит, цена в шестерёнках, оно не отложено для другого, шестерёнок хватает, продавец не занят.
Обмен целиком и сразу (мод проверяет обе сумки). Дальше 4 м — сначала подойду к продавцу (до 64 м), потом повтори buy.
Связной покупает в деревне рейсом: trip buy … Без слов — что выставлено для тебя.""")
def h_buy(words, kv):
    """One `trade act=buy player= item= quote=` order with the quote of the offer's current revision (Market.cs)."""
    mine = me()
    entries = _entries()
    my = _state(mine)
    if not words:
        mine_name = (mine.get("name") or "").lower()
        for_me = []
        for e in entries:
            if e["id"] != mine["id"]:
                for o in _mine_offers(_state(e)):
                    if str(o.get("buyer") or "").lower() == mine_name and _goods(o) and _gears(o) is not None:
                        for_me.append("%s %s" % (e.get("name"), _offer_line(o)))
        return "у тебя %s; %s" % (_gw(_in_bag(my, GEAR)), "для тебя выставлено: " + "; ".join(for_me) if for_me
                                  else "для тебя ничего не выставлено (всё — market)")
    oid = next((_offer_id(w) for w in words if _offer_id(w)), None)
    who = next((w for w in words if not _offer_id(w)), None)
    seller = _bot(who, entries) if who else None
    if not seller or not oid:
        raise Fail("buy <продавец> <номер>, например buy Гордей o1 (номера — market)")
    if seller["id"] == mine["id"]:
        raise Fail("у себя не покупают")
    st = _state(seller)
    if not _alive(st):
        raise Fail("%s сейчас нет в мире (или сервер молчит)" % seller["name"])
    offer = next((o for o in _mine_offers(st) if o.get("id") == oid), None)
    if not offer:
        others = [_offer_line(o) for o in _mine_offers(st)]
        raise Fail("у %s нет предложения %s%s" % (_case(seller["name"], True), oid, "; есть: " + "; ".join(others) if others else ""))
    goods, cost = _goods(offer), _gears(offer)
    if goods is None:
        raise Fail("%s — это работа или неточная вещь, бот так не купит" % oid)
    if cost is None:
        raise Fail("%s продаётся не за шестерёнки — это для игроков" % oid)
    if not offer.get("quote"):
        raise Fail("у %s старое предложение без ревизии — пусть выставит заново (forsale)" % oid)
    if offer.get("buyer") and str(offer["buyer"]).lower() != (mine.get("name") or "").lower():
        raise Fail("%s отложено для %s" % (oid, _case(str(offer["buyer"]), True)))
    if not _alive(my):
        raise Fail("тебя сейчас нет в мире")
    have = _in_bag(my, GEAR)
    if have < cost:
        raise Fail("цена — %s, а у тебя в сумке %s" % (_gw(cost), _gw(have)))
    _trip_guard(offer=offer, seller=seller["id"])
    if not _idle(my):
        raise Fail("сначала закончи своё дело (%s)" % _task(my))
    if not _idle(st):
        raise Fail("%s сейчас занят%s делом (%s) — подожди" % (seller["name"], "а" if seller.get("female") else "", _task(st).split(":")[0]))
    d = math.dist(_pos(my), _pos(st))
    if d > NEAR:
        if d > COME_MAX:
            if read_json(_courier_path(mine["id"]), None) is not None:
                # The courier buys in the village on its trip (the gears are counted at home, merchant.py).
                raise Fail("%s %s — купи рейсом: trip buy %s %s:%d price=%d, потом courier market" % (
                    seller["name"], _dist_text(d), seller["name"], goods[0], goods[1], cost))
            raise Fail("%s %s — торгуют рядом; сначала дойди (go %s)" % (seller["name"], _dist_text(d), seller["name"]))
        oid2 = ctl.send({"do": "come", "player": seller["name"]})
        return "иду к %s (%s, приказ %s) — подойду, повтори: buy %s %s" % (_case(seller["name"], False), _dist_text(d), oid2,
                                                                           seller["name"], oid)
    state, msg = _ask({"do": "trade", "act": "buy", "player": seller["name"], "item": oid, "quote": offer["quote"]})
    if state is None:
        return _silent()
    if state != "ok":
        raise Fail("обмен не состоялся: %s" % msg)
    return "куплено: %s ×%d у %s %s" % (goods[0], goods[1], _case(seller["name"], True), _za(cost))


@handle("keepfood", "[<код>:<сколько> ['для кого']]", "не съесть ношу: держать столько этой еды для другого (0 — снять); без слов — что держу",
        aliases=("груз",),
        help="""Резерв еды в сумке (FoodReserve мода): несёшь еду для другого — бот не съест её ниже этого числа (оставит не меньше N).
  keepfood vegetable-onion:6 'для гостей' держать 6 луковиц;   keepfood vegetable-onion:0 — снять;   keepfood — что держу
Свои выставленные на продажу вещи мод бережёт и так. У связного груз рейса (сделки trip buy … to=Имя) бережёт рейс сам,
keepfood — твоё сверх него.""")
def h_keepfood(words, kv):
    """claudebots/N/food-reserve.json → keep {code: n}; the mod reads it every 3 s (FoodReserve.cs); other keys and
    entries (farmmilk's woodbucket) stay. The courier's file holds its trip's cargo too (merchant.sync_food): the
    agent's part is kept apart as `agent` {code: n}, and keep = the cargo's + the agent's."""
    bot = me()["id"]
    path = os.path.join(data(), "claudebots", str(bot), "food-reserve.json")
    doc = read_json(path, {}) or {}
    if not isinstance(doc, dict) or (doc and (doc.get("version") != 1 or not isinstance(doc.get("keep"), dict))):
        raise Fail("файл резерва испорчен — скажи админу")
    import courier
    cfg = courier.profile(data(), bot)
    cargo = bool(cfg is not None and cfg.get("reserve_food"))
    keep = dict(doc.get("keep") or {})
    if cargo:
        part = doc.get("agent", keep if doc.get("owner") == "agent" else {})
        mine = {c: n for c, n in (part.items() if isinstance(part, dict) else ()) if type(n) is int and n > 0}
        trip = {c: n - mine.get(c, 0) for c, n in keep.items() if type(n) is int and n - mine.get(c, 0) > 0}
    else:
        mine, trip = keep, {}
    why = dict(doc.get("why") or {})
    if not words:
        native = _state(me()).get("foodReserve") or {}
        if not keep:
            return "ничего не держу; своё выставленное на продажу мод бережёт сам"
        sure = "мод подтвердил" if native.get("keep") == keep and not native.get("error") else \
            "мод ещё не подтвердил%s" % (": " + native["error"] if native.get("error") else "")
        line = "держу: %s" % ("; ".join("%s %d%s" % (c, n, " — " + why[c] if why.get(c) else "") for c, n in mine.items())
                              or "своего ничего")
        if trip:
            line += "; груз рейса: %s (его бережёт рейс)" % "; ".join("%s %d" % kv_ for kv_ in trip.items())
        return "%s (%s)" % (line, sure)
    code, n, rest = _code_n(words, kv, lo=0, hi=4096)          # FoodReserve.cs takes 0..4096
    if doc.get("owner") == "household-dairy" and code == "woodbucket" and n < 16:
        raise Fail("ведро с молоком бережёт дойка (не меньше 16) — это её правило, его не снимают")
    note = _text(rest, kv, ("n",))
    if n:
        mine[code] = n
        if note:
            why[code] = note[:80]
    else:
        mine.pop(code, None)
        why.pop(code, None)
    total = dict(trip)
    for c, v in mine.items():
        total[c] = min(4096, total.get(c, 0) + v)
    if len(total) > 64:
        raise Fail("больше 64 видов не держат")
    new = dict(doc, version=1, keep=total, why={c: w for c, w in why.items() if c in mine})
    if cargo:
        new["agent"] = mine
        new.setdefault("owner", "courier")
    new.setdefault("owner", "agent")
    if len(json.dumps(new, ensure_ascii=False, indent=1).encode("utf-8")) > 8000:
        raise Fail("резерв слишком длинный (мод читает до 8 КБ)")
    write_json(path, new)
    have = _carried(_state(me()), code)
    tail = "; с грузом рейса держу %d" % total[code] if cargo and code in trip and code in total else ""
    if not n:
        return "больше не держу %s%s" % (code, "; груз рейса — как был" if cargo and code in trip else "")
    return "держу %s ×%d%s; при себе %d — мод перечитает за 3 с%s" % (code, n, " (" + note[:80] + ")" if note else "", have, tail)


# ==== the courier: Клод ====

@handle("courier", "[market|tunnel]", "режим связного: торговый рейс в деревню или проходка; без слов — что сейчас и где",
        who="all", aliases=("связной",),
        help="""Режим связного (профиль claudebots/1/courier.json; работу делает распорядок без нейросети):
  courier            что сейчас: режим, рейс, проходка, смена
  courier market     торговый рейс: сделки из trip — дорога в деревню, покупки, продажи, доставка домой, деньги в казну
  courier tunnel     проходка ветки метро по плану: забой, осмотр, вывоз породы, еда, ночлег
Рейс начинается от дома (не из тоннеля); проходка — у дома (из деревни сначала вернёт рейс). Незакрытый рейс (идёт
покупка, не отдано купленное, не возвращены деньги) распорядок доводит сам — тогда tunnel ещё нельзя.""")
def h_courier(words, kv):
    bot, board, raw, cfg = _courier(need=bool(words))
    if cfg is None:
        return _disabled_line(raw)
    w = str(words[0]).lower() if words else ""
    if w in ("market", "trip", "рейс", "торговля", "торговать"):
        return _set_mode("market", bot, board, raw, cfg)
    if w in ("tunnel", "excavation", "проходка", "тоннель", "копать"):
        return _set_mode("excavation", bot, board, raw, cfg)
    if w:
        raise Fail("courier market | courier tunnel (без слов — что сейчас)")
    st = _state(_entry(bot))
    spot = _spot(raw, _pos(st)) if _alive(st) else None
    trip = _trip_view(raw, bot)
    if trip["pending"]:
        t = "рейс: в плане %s (%s; подробно: trip)" % (_pl(len(trip["pending"]), "сделка", "сделки", "сделок"),
                                                       ", ".join(x["id"] for x in trip["pending"]))
    elif trip["closing"]:
        t = "рейс: сделки прошли, осталось отдать купленное или вернуть деньги в казну"
    else:
        t = "рейс: новых сделок нет (закрыто %d)" % trip["done"]
    return "связной: %s; %s; ты %s\n%s | %s\n%s" % (
        MODES.get(raw.get("mode"), raw.get("mode")), _routine_line(bot), SPOT[spot], t, _tunnel_line(raw, bot, full=False),
        _rest_line(raw, bot))


@handle("trip", "[buy|sell <житель> <код>:<сколько> price=<шест.> | drop <tN> | food <код>]",
        "сделки торгового рейса в деревню: купить, продать, отменить, своя еда в дорогу; без слов — что в рейсе",
        who="all", aliases=("рейс",),
        help="""Сделки торгового рейса связного (их исполняет распорядок: дорога, обмен рядом, доставка, деньги в казну):
  trip                                         что в рейсе: сделки, деньги, дорожная еда
  trip buy <Имя> vegetable-onion:6 price=1 to=<Имя> купить у жителя деревни; to= — кому отдать дома
                                                     (житель базы, казна или склад<N> базы); без to= — себе
  trip sell <Имя> clay-red:32 price=1 '<Имя>, привёз глину, как договорились'   продать; слова увидит покупатель
  trip drop t5                                 отменить не начатую сделку (выставленная партия снимется)
  trip food pickledvegetable-turnip [sat=900] | trip food off   своя еда: поесть перед выездом
Цена — ржавые шестерёнки. Договорись словами заранее: продавец сам выставляет партию (forsale … buyer=<твоё имя>),
покупатель сам её берёт (buy <имя продавца> <номер>). Сначала все покупки, потом продажи. Деньги на покупки бери из казны сам
(take what==gear-rusty n=<сколько> pos=<казна>). Начать рейс — courier market.""")
def h_trip(words, kv):
    bot, board, raw, cfg = _courier(need=bool(words))
    if cfg is None:
        return _disabled_line(raw)
    verb = str(words[0]).lower() if words else ""
    if verb in ("buy", "купить", "sell", "продать"):
        return _trip_add("buy" if verb in ("buy", "купить") else "sell", words[1:], kv, bot, board, raw)
    if verb in ("drop", "отменить", "cancel"):
        return _trip_drop(words[1:], bot, board, raw)
    if verb in ("food", "еда"):
        return _trip_food(words[1:], kv, bot, board, raw)
    if verb:
        raise Fail("trip buy|sell <житель> <код>:<сколько> price=<шест.> … | trip drop <tN> | trip food <код> (без слов — что в рейсе)")
    entries = _entries()
    trip = _trip_view(raw, bot)
    st = _state(_entry(bot))
    recs, _ = _ledger(bot)
    parts = []
    for t in trip["pending"]:
        s = _trade_text(t, entries, raw.get("treasury"))
        if (recs.get(t["id"]) or {}).get("quote"):
            s += " (идёт)"
        parts.append(s)
    for t, left in trip["hand_over"]:
        parts.append("отдать дома: %s ×%d [%s]" % (t["code"], left, t["id"]))
    if trip["cash"]:
        parts.append("вернуть в казну %s" % _gw(trip["cash"]))
    head = "рейс: " + ("; ".join(parts) if parts else "новых сделок нет") + " (закрыто %d)" % trip["done"]
    need = sum(t["gears"] for t in trip["pending"] if t["side"] == "buy")
    have = _carried(st, GEAR)
    money = "на покупки — %s, при себе %s" % (_gw(need), _gw(have))
    if need > have and isinstance(raw.get("treasury"), list):
        money += " (из казны: take what==%s n=%d pos=%s)" % (GEAR, need - have, ",".join(str(v) for v in raw["treasury"]))
    food = raw.get("travel_food") or {}
    eat = "; в дорогу ест %s (при себе %d)" % (food["code"], _carried(st, food["code"])) if food.get("code") else ""
    mode = "" if raw.get("mode") == "market" else "; сейчас %s — начать рейс: courier market" % MODES.get(raw.get("mode"), raw.get("mode"))
    return "%s\n%s%s%s" % (head, money if trip["pending"] else "деньги: вернул в казну всего %s" % _gw(trip["returned"]), eat, mode)


def _trip_add(side, words, kv, bot, board, raw):
    entries = _entries()
    if not words:
        raise Fail("trip %s <житель деревни> <код>:<сколько> price=<шестерёнок>" % side)
    if raw.get("mode") == "market":
        # The money and the cargo are counted at home before leaving (merchant.plan): a purchase added on the road has
        # no gears in the bag, and a pending trade keeps the courier in the village.
        st = _state(_entry(bot))
        if _alive(st) and _spot(raw, _pos(st)) != "home":
            raise Fail("рейс уже в пути — новые сделки, когда вернёшься домой (лишнее можно снять: trip drop)")
    peer = _bot(words[0], entries)
    if not peer or peer["id"] == bot:
        raise Fail("с кем? имя жителя деревни: trip %s <Имя> vegetable-onion:6 price=1" % side)
    if ((board.get("members") or {}).get(str(peer["id"])) or {}).get("village") is None:
        raise Fail("%s живёт не в деревне — рейс торгует в деревне; с соседом по базе — give/tell" % peer["name"])
    code, n, rest = _code_n(words[1:], kv)
    if code == GEAR:
        raise Fail("шестерёнки — это деньги рейса, их не покупают и не продают")
    gears = _price(kv, rest)
    recs, _ = _ledger(bot)
    trades = [t for t in raw.get("trades") or [] if isinstance(t, dict)]
    for t in trades:
        if not (recs.get(t.get("id")) or {}).get("done") and (t.get("side"), t.get("peer"), t.get("code")) == (side, peer["id"], code):
            raise Fail("такая сделка уже в рейсе: %s — изменить: trip drop %s, потом заново" % (t["id"], t["id"]))
    tid = _next_id(raw, recs)
    t = {"id": tid, "side": side, "peer": peer["id"], "code": code, "n": n, "gears": gears}
    cand = dict(raw)
    if side == "buy":
        if kv.get("to"):
            if not isinstance(raw.get("treasury"), list):
                raise Fail("в профиле нет казны (treasury) — её задаёт админ")
            t["deliver"] = _deliver(kv["to"], raw, board, entries, bot)
        cand["capital"] = int(raw.get("capital") or 0) + gears
    else:
        text = _text(rest, kv, ("n", "price", "gears", "to"))
        if not text:
            raise Fail("нужны слова для %s в кавычках: trip sell %s %s:%d price=%d '…'" % (_case(peer["name"], False), peer["name"], code, n, gears))
        t["text"] = text[:300]
    cand["trades"] = trades + [t]
    cand["trade_seq"] = int(tid[1:])
    _commit(cand, raw, bot, board)
    me_name = me().get("name") or "связной"
    if side == "buy":
        how = "%s выставит партию %s: forsale %s:%d price=%d buyer=%s — скажи %s (tell player=%s '…')" % (
            peer["name"], "сама" if peer.get("female") else "сам", code, n, gears, me_name, _case(peer["name"], False), peer["name"])
    else:
        have = _carried(_state(_entry(bot)), code)
        how = "Партию выставит распорядок в деревне, %s купит её %s (buy %s <номер>) — договорись с %s словами%s" % (
            peer["name"], "сама" if peer.get("female") else "сам", me_name, "ней" if peer.get("female") else "ним",
            "; в сумке пока %d из %d — до выезда собери" % (have, n) if have < n else "")
    start = "" if raw.get("mode") == "market" else "; начать рейс — courier market"
    return "в рейс добавлено %s: %s. %s%s" % (tid, _trade_text(t, entries, raw.get("treasury")).rsplit(" [", 1)[0], how, start)


def _trip_drop(words, bot, board, raw):
    trades = [t for t in raw.get("trades") or [] if isinstance(t, dict)]
    tid = str(words[0]).strip() if words else None
    if tid and not any(x.get("id") == tid for x in trades):
        tid = _offer_id(tid, "t")             # «5» → t5
    t = next((x for x in trades if x.get("id") == tid), None) if tid else None
    if not t:
        raise Fail("какую? trip drop <tN>; в рейсе: %s" % (", ".join(x.get("id") for x in trades) or "ничего"))
    recs, _ = _ledger(bot)
    rec = recs.get(t["id"]) or {}
    if rec.get("done"):
        raise Fail("сделка %s уже состоялась — её не отменить" % t["id"])
    offer = None
    if t["side"] == "buy" and rec.get("quote"):
        raise Fail("покупка %s уже идёт — дождись итога" % t["id"])
    if t["side"] == "sell":
        st = _state(_entry(bot))
        offer = next((o for o in _mine_offers(st) if o.get("contract") == t["id"]), None)
        if rec.get("quote") and not offer:
            if not st or time.time() - float(st.get("ts") or 0) > FRESH:
                raise Fail("сервер молчит — не видно, продана ли партия %s; отменю, когда будет видно" % t["id"])
            raise Fail("партия %s исчезла с рынка — возможно, уже куплена; дождись сверки распорядка" % t["id"])
    cand = dict(raw)
    cand["trades"] = [x for x in trades if x is not t]
    if t["side"] == "buy":
        cand["capital"] = int(raw.get("capital") or 0) - t["gears"]
        if cand["capital"] <= 0:
            raise Fail("капитал рейса не сходится — отменить %s может только админ" % t["id"])
    _commit(cand, raw, bot, board)
    line = "отменено %s: %s" % (t["id"], _trade_text(t, _entries(), raw.get("treasury")).rsplit(" [", 1)[0])
    if offer:
        state, msg = _ask({"do": "trade", "list": "offer", "act": "del", "item": offer["id"]})
        line += "; партия %s снята с рынка" % offer["id"] if state == "ok" else \
            "; партию %s снять не вышло (%s) — unsell %s" % (offer["id"], msg or "мод молчит", offer["id"])
    return line


def _trip_food(words, kv, bot, board, raw):
    cand = dict(raw)
    if words and str(words[0]).lower() in ("off", "нет", "none"):
        cand.pop("travel_food", None)
        _commit(cand, raw, bot, board)
        return "своей еды в дорогу больше не ем перед выездом"
    if not words:
        food = raw.get("travel_food") or {}
        return "в дорогу: %s, ест перед выездом, если сытость ниже %s" % (food["code"], food.get("sat", 900)) if food.get("code") \
            else "своя еда в дорогу не задана: trip food <код>"
    code = _code(words[0])
    sat = _count(kv.get("sat", 900), "sat (сытость, ниже которой поесть)", 100, 1500)
    cand["travel_food"] = {"code": code, "sat": sat}
    _commit(cand, raw, bot, board)
    have = _carried(_state(_entry(bot)), code)
    return "в дорогу: %s, поесть перед выездом при сытости ниже %d; при себе %d" % (code, sat, have)


def _hold_line(raw):
    """The digging held (courier.json hold_until, excavation.held): «; забой на паузе ещё N мин …» or ""."""
    import excavation
    left = excavation.held(raw) - time.time()
    return "; забой на паузе ещё %d мин (еда и сон идут; tunnel go — продолжить)" % math.ceil(left / 60) if left > 0 else ""


@handle("поручение", "[дорога [N] | тоннель [часов] | пол [часов] | булыжник да|нет | цельные да|нет | снять]",
        "без роли работу ведёт код: «дорога» (с деревенскими), «тоннель» (проходка), «пол» (пол тоннеля); без слов — что поручено",
        who=(1,), aliases=("errand", "поручить"),
        help="""Житель без роли: поручения берёт сам, между поручениями тело отдыхает.
Большую работу ведёт код, ты её только включаешь и честно отчитываешься:
  поручение                 что поручено, сколько осталось, как идёт (дорога деревни, участок тоннеля, что мешает)
  поручение дорога [607]    помогать деревенским строить их дорогу (до шахты): код сам берёт булыжник из дома на базе,
                            ведёт тебя через телепорт и засыпает низины на участках, где нужна насыпь, вместе с бригадой
                            деревни; держится, пока дорога не готова (часов нет). Номер — если дорог несколько
  поручение тоннель [3]     проходка ветки метро на 3 часа (1–8): распорядок сам идёт к забою, осматривает, копает,
                            пустоту под полом закладывает булыжником по ходу копки, вывозит породу, ест и спит
  поручение пол [4]         дорога по полу выкопанного тоннеля на 4 часа (1–8): блок пола под проходом вынимается и на
                            его место ложится каменная дорожка, вровень, во всю ширину, как у входа;
                            сначала середина от входа до комнаты телепорта, потом края. Дорожку (4 камня и почва) код
                            крафтит сам: почва — из сундуков базы, камни — твои и со складов; клетки берёт из плана
  поручение булыжник [да|нет]  договорённость: добытый камень перед сдачей — в булыжник (8 камней и глина → 2 блока,
                            вчетверо меньше мест; глина со складов базы), булыжник — на склад. Действует, пока не снимешь
  поручение цельные [да|нет]  проходка выкапывает камни целыми блоками, где это возможно (внутри выемки: камень бьётся
                            последним, когда все соседи вынуты, — игра роняет его целиком); цельные — на склад к булыжнику
  поручение снять           хватит: снова отдыхаешь между поручениями (снимает всё, и дорогу тоже — только по слову игрока)
Просят строить дорогу с деревенскими — «поручение дорога»; про тоннель, настил или пол тоннеля — «тоннель»/«пол». Не обещай
сделать руками и не проси игрока показать место или «с какого участка начать»: участки знает код. Об успехах говори по
строке «поручение» (проверено N из M участков, уложено N из M), не по памяти.""")
def h_errand(words, kv):
    import village as _village
    bot, board, raw, cfg = _courier(need=False)
    now = time.time()
    until = raw.get("assigned_until") if isinstance(raw.get("assigned_until"), (int, float)) else 0
    w = str(words[0]).lower().replace("ё", "е") if words else ""
    import roadcarry
    road = roadcarry.active(board, raw.get("road_help"))
    if not w:
        if road:
            return "поручено: %s; %s" % (roadcarry.line(board, road["id"], _bag_of(bot)), _routine_line(bot))
        if until <= now:
            return ("поручений нет: тело отдыхает между делами. Помогать строить дорогу деревни — поручение дорога; "
                    "проходка — поручение тоннель [часов]")
        return "поручено: %s, ещё %d мин; %s; %s%s" % ("пол тоннеля" if raw.get("road") else "тоннель", (until - now) // 60,
                                                     _tunnel_line(raw, bot), _routine_line(bot), _hold_line(raw))
    if w in ("снять", "хватит", "стоп", "stop", "off", "отбой"):
        if until <= now and not road:
            return "поручений и так нет"
        cand = dict(raw)
        cand["assigned_until"] = 0
        gone = cand.pop("road_help", None)
        path = _courier_path(bot)
        write_json(path, cand)
        return "поручение снято%s: после текущего дела тело отдыхает" % (
            " (и помощь на дороге %s — вернуть: поручение дорога %s)" % (gone, gone) if gone else "")
    if w.startswith(("тоннел", "проход", "настил", "копа", "tunnel")):
        hours = kv.get("часов", kv.get("h", words[1] if len(words) > 1 else 3))
        try:
            hours = max(1.0, min(8.0, float(hours)))
        except (TypeError, ValueError):
            raise Fail("сколько часов? поручение тоннель 3 (от 1 до 8)")
        cand = dict(raw)
        cand["assigned_until"] = round(now + hours * 3600)
        cand["mode"] = "excavation"
        cand.pop("hold_until", None)
        _commit(cand, raw, bot, board)
        return ("поручено: проходка на %g ч — распорядок сам пойдёт к забою, будет копать и закладывать пустоту под полом; "
                "%s" % (hours, _tunnel_line(cand, bot)))
    if w.startswith(("цельн", "whole")):
        # 14.10: «пускай ведёт раскопки, выкапывая цельные камни» — a standing way of digging, like the cobble.
        on = not (len(words) > 1 and str(words[1]).lower() in ("нет", "no", "off", "выкл", "снять"))
        cand = dict(raw)
        cand["whole_rock"] = on
        _commit(cand, raw, bot, board)
        return ("записано: проходка копает так, чтобы камни внутри выемки выпадали целыми блоками (их бьёт последними, когда "
                "вокруг всё вынуто); цельные камни — на склад рядом с булыжником. У стен, пола и потолка тоннеля камень "
                "целым не выйдет — там остаётся мелкий камень" if on else "записано: проходка копает блок за блоком, как раньше")
    if w.startswith(("булыж", "cobble")):
        # A standing agreement, not a task with hours (14.10 e103: «мы же договорились, что ты булыжник крафтишь из
        # всего камня, что добываешь» — said in chat, never kept by the routine).
        on = not (len(words) > 1 and str(words[1]).lower() in ("нет", "no", "off", "выкл", "снять"))
        cand = dict(raw)
        cand["cobble"] = on
        _commit(cand, raw, bot, board)
        return ("договорённость записана: добытый камень перед сдачей — в булыжник (8 камней и глина → 2 блока; глину беру "
                "на складах базы), булыжник — на склад" if on else "договорённость снята: камень сдаю как есть")
    rest = " ".join(str(x).lower().replace("ё", "е") for x in words[1:])
    floor = w.startswith(("пол", "мост", "pave")) or re.search(r"тоннел|туннел|метро|\bпол", rest)
    if w.startswith(("дорог", "road", "насып", "помо", "шахт")) and not floor:
        # 15.10 e141: «дорогу должен строить не по полу тоннеля, а до шахты, и помогать деревенским».
        import village as _v
        roads = [p for _, v in _v._places(board) for p in v.get("projects", [])
                 if roadcarry.active(board, p.get("id")) and ((p.get("road") or {}).get("preparation") or {}).get("phase") == "clear"]
        num = next((int(x) for x in re.findall(r"\d+", rest) if int(x) > 8), None)
        if num is not None:
            known = roads
            roads = [p for p in roads if p["id"] == num]
            if not roads:
                raise Fail("дороги %d в работе нет; строят: %s" % (num, ", ".join("%d «%s»" % (p["id"], p.get("title")) for p in known)
                                                                  or "сейчас ни одной"))
        if not roads:
            raise Fail("сейчас ни одну дорогу не строят (нет участков в работе). Пол тоннеля — поручение пол [часов]")
        if len(roads) > 1:
            raise Fail("дорог в работе несколько — назови номер: " + ", ".join(
                "поручение дорога %d («%s»)" % (p["id"], p.get("title")) for p in roads))
        cand = dict(raw)
        cand["road_help"] = roads[0]["id"]
        cand.pop("hold_until", None)
        _commit(cand, raw, bot, board)
        return "поручено: %s" % roadcarry.line(board, roads[0]["id"], _bag_of(bot))
    if w.startswith(("дорог", "пол", "мост", "road", "pave")):
        hours = kv.get("часов", kv.get("h", next((x for x in words[1:] if re.fullmatch(r"\d+(\.\d+)?", str(x))), 4)))
        try:
            hours = max(1.0, min(8.0, float(hours)))
        except (TypeError, ValueError):
            raise Fail("сколько часов? поручение пол 4 (от 1 до 8)")
        cand = dict(raw)
        cand["assigned_until"] = round(now + hours * 3600)
        cand["mode"] = "excavation"
        cand["road"] = True
        cand.pop("hold_until", None)
        _commit(cand, raw, bot, board)
        return ("поручено: дорога по полу тоннеля на %g ч — распорядок сам возьмёт почву и камни на базе, сделает каменную "
                "дорожку и будет класть её вместо пола, от входа к телепорту; %s" % (hours, _tunnel_line(cand, bot)))
    raise Fail("какое поручение? сейчас умею: поручение дорога [N] | поручение тоннель [часов] | поручение пол [часов] | поручение булыжник да|нет | поручение цельные да|нет | поручение снять")


@handle("tunnel", "[go | pause <мин>]", "проходка ветки метро: где забой и что мешает; go — продолжить, pause N — пауза копки",
        who="all", aliases=("проходка",),
        help="""Проходка по готовому плану (claudebots/N/plans/<план>.json; новых клеток модель не задаёт):
  tunnel             участок, сколько пройдено, что мешает (по последнему осмотру забоя)
  tunnel go          продолжить: режим проходки (как courier tunnel), снять паузу копки (и паузу распорядка, если была)
  tunnel pause 30    не копать 30 мин (до 240): забой ждёт, а еда, разгрузка, отдых и сон идут как обычно —
                     например, чтобы сделать что-то руками или переждать
Распорядок сам осматривает участок, копает, вывозит породу, ест и ночует; встал на препятствии (нет пола, вода,
постройка) — ждёт решения: скажи игроку или админу, что нужно (мост, обход).""")
def h_tunnel(words, kv):
    bot, board, raw, cfg = _courier(need=bool(words))
    if cfg is None:
        return _disabled_line(raw)
    w = str(words[0]).lower() if words else ""
    if not w:
        mode = "" if raw.get("mode") == "excavation" else "; сейчас %s — вернуться: tunnel go" % MODES.get(raw.get("mode"), raw.get("mode"))
        return "%s; %s%s%s" % (_tunnel_line(raw, bot), _routine_line(bot), _hold_line(raw), mode)
    import excavation
    import routine
    if w in ("go", "продолжить", "дальше", "resume"):
        line = _set_mode("excavation", bot, board, raw, cfg) if raw.get("mode") != "excavation" else "режим уже проходка"
        fresh = read_json(_courier_path(bot), None) or raw          # (_set_mode may have written it)
        held = excavation.held(fresh) > time.time()
        if "hold_until" in fresh:
            cand = dict(fresh)
            cand.pop("hold_until")
            _commit(cand, fresh, bot, board)
        rt = _routine_file(bot)
        paused = rt.get("on") is not False and float(rt.get("pausedUntil") or 0) > time.time()
        if paused:
            with contextlib.redirect_stdout(io.StringIO()):
                routine.cli(["pause", "0"], bot=bot, data=data())
        if held or paused:
            line += "; пауза снята"
        if rt.get("on") is False:
            line += "; распорядок выключен — включает админ"
        return line
    if w in ("pause", "пауза", "stop", "стоп"):
        if raw.get("mode") != "excavation":
            raise Fail("сейчас идёт %s, не проходка" % MODES.get(raw.get("mode"), raw.get("mode")))
        mins = words[1] if len(words) > 1 else kv.get("min", 30)
        mins = _count(mins, "минут паузы", 1, 240)
        cand = dict(raw)
        cand["hold_until"] = int(time.time() + mins * 60)
        _commit(cand, raw, bot, board)              # excavation.plan reads it: no way to the face, no scan, no dig
        off = "; распорядок выключен — включает админ" if _routine_file(bot).get("on") is False else ""
        return "проходка на паузе %d мин: забой ждёт, еда, отдых и сон идут как обычно; продолжить раньше — tunnel go%s" % (
            mins, off)
    raise Fail("tunnel | tunnel go | tunnel pause <мин>")


# ==== the think tree's checks (thinktree.py): the courier's forks — the code sees them, the model decides ====
# They run in the panel's process for every agent-driven bot, every 30 s: only view.data / view.bot, never ctl's own
# folder or bot; read only.

def _tree_courier(view):
    """(the courier's profile as courier.py accepts it, its routine's saved memory); (None, {}) if it has none."""
    import courier
    try:
        cfg = courier.profile(view.data, view.bot, view.board)
    except Exception:      # noqa: BLE001 — a half-written profile is "nothing seen"
        cfg = None
    if not cfg:
        return None, {}
    return cfg, _memory(view.bot, view.data)


def _tree_home(cfg, view):
    """The courier is in the world, by its house, with no work of the mod in hand."""
    st = view.state()
    return _alive(st) and _spot(cfg, _pos(st)) == "home" and not _task(st)


@check("want-carried", "Деревня просит то, что у тебя есть", who=("errand",), cooldown=60, prio=5)
def c_want_carried(view):
    """A villager asked on its board (wants) for a thing the courier carries: the villagers' routines give each other
    their spare, but nothing carries it from the base — whether to bring it on the trip, for what price and with what
    words, is the model's. One question per want and ware (key)."""
    cfg, mem = _tree_courier(view)
    if not cfg:
        return None
    recs = (mem.get("market") or {}).get("trades") or {}
    planned = {(t.get("peer"), t.get("code")) for t in cfg.get("trades") or []
               if t.get("side") == "sell" and not (recs.get(t.get("id")) or {}).get("done")}
    members = view.board.get("members") or {}
    names = {e["id"]: e.get("name") for e in view.entries or []}
    bag = view.bag
    for v in view.board.get("villages") or []:
        for w in v.get("wants") or []:
            item = str(w.get("item") or "").lstrip("=")
            who = w.get("for")
            if not item or ":" in item or type(who) is not int or who == view.bot or \
                    (members.get(str(who)) or {}).get("village") is None:
                continue
            # As the routine reads a want: the item is a code or the start of one (plank- → plank-birch).
            hits = {c: n for c, n in bag.items() if (c == item or c.startswith(item)) and CODE_RX.match(c)
                    and c != GEAR and not c.startswith(TOOLS)}
            if not hits:
                continue
            code, have = max(hits.items(), key=lambda kv: kv[1])
            if (who, code) in planned:
                continue
            name = names.get(who) or w.get("name") or str(who)
            n = max(1, min(int(w.get("n") or 1), have))
            why = str(w.get("why") or "").strip()
            return Finding("%s просит на доске %s ×%s%s — у тебя %d %s" % (
                               name, item, w.get("n") or 1, " (%s)" % why[:80] if why else "", have, code),
                           key="%s:%s" % (w.get("id"), code),
                           options=["отвезти рейсом: trip sell %s %s:%d price=<шестерёнок> '<слова>'" % (name, code, n),
                                    "сказать %s: tell player=%s '…'" % (_case(name, False), name)])
    return None


@check("trip-ready", "Рейс можно начинать", who=("errand",), cooldown=30, prio=6)
def c_trip_ready(view):
    """The trip's trades wait while the courier digs (the profile's mode is not «market»); now every seller has put out
    its batch as agreed (merchant.matches), the gears and the wares to sell are in the bag and the courier is up by its
    house: going now or later is the model's (only it switches the mode). Key: the trades and the sellers' quotes."""
    import merchant
    cfg, _ = _tree_courier(view)
    if not cfg or cfg.get("mode") == "market":
        return None
    trip = _trip_view(cfg, view.bot, view.data)
    if not trip["pending"] or trip["flying"] or not _tree_home(cfg, view):
        return None
    quotes = []
    for t in trip["pending"]:
        if t["side"] == "buy":
            seller = view.state(t["peer"])
            if not seller or time.time() - float(seller.get("ts") or 0) > FRESH:
                return None
            offer = next((o for o in (seller.get("trade") or {}).get("offers") or []
                          if merchant.matches(o, t) and o.get("buyer") in (None, view.name)), None)
            if offer is None:
                return None
            quotes.append(str(offer.get("quote")))
        elif view.has("=" + t["code"]) < t["n"]:
            return None
    need = sum(t["gears"] for t in trip["pending"] if t["side"] == "buy")
    if view.has("=" + GEAR) < need:
        return None
    entries = view.entries or [{"id": view.bot, "name": view.name}]
    ready = (["продавцы выставили партии"] if quotes else []) + (["%s на покупки при тебе" % _gw(need)] if need else []) + \
        (["товар на продажу при тебе"] if any(t["side"] == "sell" for t in trip["pending"]) else []) + ["ты у дома"]
    return Finding("%s — %s" % ("; ".join(_trade_text(t, entries, cfg.get("treasury")) for t in trip["pending"]), ", ".join(ready)),
                   key="%s|%s" % (",".join(sorted(t["id"] for t in trip["pending"])), ",".join(sorted(quotes))),
                   options=["начать рейс: courier market", "убрать сделку: trip drop <tN>"])


@check("trip-done", "Рейс закрыт", who=("errand",), cooldown=60, prio=4)
def c_trip_done(view):
    """Every trade went through, the purchases are handed over and the cash is back in the treasury (merchant.closing
    is over), and the courier, still in the trip's mode, stands by its house with nothing to do: back to the tunnel or a
    new trip is the model's choice. Key: the trades of the profile (a new trip adds its own)."""
    cfg, _ = _tree_courier(view)
    if not cfg or cfg.get("mode") != "market":
        return None
    trip = _trip_view(cfg, view.bot, view.data)
    if not trip["trades"] or trip["pending"] or trip["closing"] or trip["hand_over"] or not _tree_home(cfg, view):
        return None
    return Finding("все сделки прошли (%s), купленное отдано, в казну вернул всего %s — ты дома без дела" % (
                       _pl(len(trip["trades"]), "сделка", "сделки", "сделок"), _gw(trip["returned"])),
                   key=",".join(sorted(t["id"] for t in trip["trades"])),
                   options=(["вернуться к проходке: courier tunnel"] if cfg.get("work") else []) +
                           ["новый рейс: trip buy|sell <житель> <код>:<сколько> price=<шест.>, потом courier market"])


# ---- the personal price list (pricelist.py, 17.11: no trade window — a list said in words, a plain give) ----

PRICE_HELP = """Личный прайс — твой список «товар — цена», который ты предлагаешь игроку словами в чате (окна торговли нет).
  прайс                                          что в прайсе, открытые сделки, кто тебе должен
  прайс <код>:<сколько> цена=<шест.> [где=…] [для=<игрок>] [партий=N] '<слова>'   добавить строку
      цена=3 — три ржавые шестерёнки; цена=2:bread-spelt-perfect — две вещи; несколько — через запятую
      где=сумка (так по умолчанию) | где=<номер склада> (склад деревни, погреб, торговый дом) | где=x,y,z (свой сундук)
      для=<игрок> — личная строка только для него
  прайс убрать pN                                убрать строку
  прайс слова [для=<игрок>]                      готовая фраза с прайсом, чтобы сказать в чат (можно своими словами)
Договорились — `продать <игрок> pN [партий=N] [первым=я|он]`: кто отдаёт первым, решаешь ты (по умолчанию — по доверию:
своим даёшь первым, незнакомцу — сначала плата; кто не платил — платит первым всегда). Игрок платит, отдав шестерёнки из рук
(Shift+ПКМ по тебе); товар отдаёшь ты сам. Шестерёнки, отданные за 2 минуты до сделки, тоже засчитаются — запиши сделку
сразу, как он заплатил. Неоплаченное через 20 минут становится долгом: ты это заметишь и запомнишь.
Не вышло отдать (товара на складе не оказалось) или передумал — `продать отмена sN ['почему']`: плату вернёшь сам.
Продаёшь только своё и деревенское: не из сундука игрока или соседа, не то, что держит цель или поручение, не свою еду и
не последний инструмент."""


@handle("прайс", "[<код>:<сколько> цена=… [где=…] [для=…] '<слова>' | убрать pN | слова]",
        "личный список «товар — цена»: предлагаешь его игроку словами; без слов — что в нём, сделки и долги",
        aliases=("цены", "pricelist"), help=PRICE_HELP)
def h_price(words, kv):
    import pricelist as pl
    bot = me()["id"]
    d = data()
    first = str(words[0]).lower() if words else ""
    try:
        if not words and not kv:
            pl.settle(d, bot)
            return pl.turn_line(d, bot) or "прайс пуст. Добавить: прайс <код>:<сколько> цена=<шест.> '<слова>' (help прайс)"
        if first in ("убрать", "снять", "del"):
            lid = str(words[1]) if len(words) > 1 else ""
            pl.remove_line(d, bot, lid)
            return "убрано %s" % lid
        if first in ("слова", "сказать", "фраза"):
            who = kv.get("для") or kv.get("for")
            line = pl.say_words(d, bot, who)
            return ("скажи сам или своими словами: «%s»" % line) if line else "в прайсе нет ничего%s" % (" для %s" % who if who else "")
        code, n, rest = _code_n(words, kv, hi=pl.MAX_N)
        price = pl.parse_price(kv.get("цена", kv.get("price")))
        where = pl.where_of(d, bot, kv.get("где", kv.get("where")))
        buyer = kv.get("для") or kv.get("for")
        stock = kv.get("партий", kv.get("stock"))
        stock = _count(stock, "партий", 1, 64) if stock is not None else None
        text = _text(rest, kv, ("n", "цена", "price", "где", "where", "для", "for", "партий", "stock"))
        line = pl.add_line(d, bot, code, n, price, where, buyer and str(buyer), stock, text)
    except pl.Refusal as r:
        raise Fail(str(r))
    note = ""
    if where["kind"] == "bag":
        can, why = pl.for_sale(d, bot, code)
        if can < n:
            note = "; сейчас в сумке на продажу %d из %d%s" % (can, n, " (не продаётся: %s)" % ", ".join(why) if why else "")
    return "в прайсе %s: %s%s. Предложи словами (прайс слова), договоритесь — продать <игрок> %s" % (
        line["id"], pl.line_words(line), note, line["id"])


@handle("продать", "<игрок> pN [партий=N] [первым=я|он] | sN | отмена sN",
        "сделка по прайсу: записать, кто отдаёт первым, и отдать товар (из сумки или сходив к сундуку)",
        help=PRICE_HELP, body=True)
def h_sell_price(words, kv):
    import macros
    import pricelist as pl
    bot = me()["id"]
    d = data()
    ws = [str(w) for w in words]
    try:
        pl.settle(d, bot)
        if ws and ws[0].lower() in ("отмена", "отменить", "cancel"):
            why = _text(ws[2:], kv, ()) or "Сделка не состоялась."
            s, back = pl.cancel(d, bot, ws[1] if len(ws) > 1 else "", why)
            if back:
                oid = macros.start(back, "возвращаю плату %s: %s" % (s["player"], pl.price_words([{"what": c, "n": n} for c, n in s["got"].items() if n])))
                pl.started(d, bot, s["id"], oid, refund=True)
                return "отменено %s; плату возвращаю %s и говорю ему почему" % (s["id"], s["player"])
            return "отменено %s (%s, %s ×%d); платы не было" % (s["id"], s["player"], pl.ru(s["code"]), s["n"])
        if len(ws) == 1 and re.fullmatch(r"s\d+", ws[0]):
            pl.retry(d, bot, ws[0])                     # a failed or stopped hand-over: on again
            with pl.edit(d, bot) as doc:
                s = pl.find_sale(doc, ws[0])
                if s is None or s["state"] not in ("paid", "give", "pay"):
                    raise pl.Refusal("отдать можно по сделке, где очередь твоя: %s" % (pl.STATE_RU.get((s or {}).get("state"), "нет такой")))
                if s["state"] == "pay":
                    n, open_ = pl.debt_of(doc, s["player"])
                    if open_ or n >= pl.DEBTS_PAY_FIRST:
                        raise pl.Refusal("%s ещё не заплатил, а платить первым ему положено (долги: %d)" % (s["player"], n))
                    s["state"] = "give"
                    s["first"] = "me"
                    s["hand_t"] = time.time()
        else:
            if len(ws) < 2:
                raise pl.Refusal("продать <игрок> pN [партий=N] [первым=я|он]  или  продать sN (отдать по сделке)")
            first = {"я": "me", "me": "me", "он": "them", "она": "them", "them": "them"}.get(str(kv.get("первым") or "").lower())
            if kv.get("первым") and not first:
                raise pl.Refusal("первым=я или первым=он")
            parcels = _count(kv.get("партий", 1), "партий", 1, 64)
            s, why = pl.open_sale(d, bot, ws[0], ws[1], parcels, first)
            if s["state"] == "pay":
                return "сделка %s: %s платит первым (%s) — %s за %s ×%d. Скажи ему цену; когда отдаст шестерёнки, отдай товар: продать %s" % (
                    s["id"], s["player"], why, pl.price_words(s["pay"]), pl.ru(s["code"]), s["n"], s["id"])
    except pl.Refusal as r:
        raise Fail(str(r))
    doc = pl.load(d, bot)
    s = pl.find_sale(doc, s["id"])
    if (s.get("where") or {}).get("kind") == "bag":
        can, why = pl.for_sale(d, bot, s["code"])
        if can < s["n"]:
            raise Fail("в сумке на продажу %d из %d%s" % (can, s["n"], " (не продаётся: %s)" % ", ".join(why) if why else ""))
    oid = macros.start(pl.give_order(s), "отдаю %s ×%d игроку %s%s" % (
        pl.ru(s["code"]), s["n"], s["player"],
        "" if (s.get("where") or {}).get("kind") == "bag" else ", сперва сходив за ним " + pl.where_words(s["where"])))
    pl.started(d, bot, s["id"], oid)                # a cancel stops this very order; its failure or stop is matched by it
    after = "оплата уже есть — сделка закроется, когда отдашь" if s["state"] == "paid" else \
        "жду от него %s %d минут, потом это долг" % (pl.price_words(s["pay"]), pl.PAY_WINDOW // 60)
    return "сделка %s: отдаю %s ×%d; %s" % (s["id"], pl.ru(s["code"]), s["n"], after)
