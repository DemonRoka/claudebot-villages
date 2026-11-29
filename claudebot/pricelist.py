"""Личный прайс жителя (17.11: «Между игроками торгового окна нет, и пускай между игроком и НПС его тоже не
будет. НПС может по желанию или запросу игрока составить личный список цена–товар и предлагать его просто словами в чате.
Этот список хранится с указанием предметов, и НПС должен помнить, где этот предмет лежит… Когда игрок передаёт ему
шестерёнки, тот передаёт предмет, или наоборот — решает сам торговец. Если игрок получил товар, но не заплатил, НПС может
через какое-то время обнаружить это автоматической проверкой и запомнить»).

No window, no links, nothing the mod sells by itself: the resident keeps a list, says it in words, and the goods and the
pay go by the plain hand-overs of the game — a player's Shift+right click (the mod's «gift» event), the resident's `give`.
The facts of who gave what come from the hand-over log (handlog.py, e179); this module only reads them.

claudebots/N/brain/pricelist.json:
  {"next": 4,
   "lines": [{"id": "p1", "code", "n", "price": [{"what", "n"}], "where": {"kind": bag|own|store, "pos", "store", "label"},
              "for": "Игрок"|null, "stock": parcels left|null, "text", "t"}],
   "sales": [{"id": "s1", "line", "player", "code", "n", "parcels", "pay": [{"what", "n"}], "got": {code: n},
              "first": me|them, "state", "t", "gave_t", "due", "paid_t"}],
   "used": {"<t>|<k>|<code>|<who>|<n>|<seq>": pieces counted}   hand-over rows (or parts of one) already counted,
   "checked": t                                  the last check (a gap: time the check could not watch),
   "debts": {"<player>": {"n": unpaid times, "open": [sale ids], "last": t}}}
A sale: first=them — «pay» (waits for the pay) → «paid» (the resident gives: `продать sN`) → «done»; first=me — «give»
(the resident gives now) → «gave» (waits for the pay till `due`) → «done», or past `due` → «debt» (an opinion of the player
down, the debt remembered, a word to the soul; paid later → «done», the debt cleared, and within GRACE of the due the
opinion and the count given back). «pay» not paid in PAY_EXPIRES → «expired»; «paid»/«give» not handed over in
HAND_EXPIRES, or its fetch (`seq` «продажа sN») failed → «refund» when pay came (give it back: `продать отмена sN`), else
«expired». Cancelled or expired before any goods went — the line's parcels come back.

The check (settle): every hand-over row of the hand-over log and of the resident's own events file (re-read: the service's
event loop skips what came while it was down longer than brains.RESUME_WITHIN) is applied first — gears split across the
player's open sales oldest first, gears given up to PREPAY before a sale counted to it — and only then the times. The 20
minutes count only while the check watches with the server up: a gap (the service off, the server down) moves the dues on.

Where the goods lie: the bag; its own chest (ownership → own: `моё`, its home's chests); a store of its village on the board —
the village's, the cellar, a trading house (its `holds`/`kind` says «торг»). Never a player's chest, another resident's,
another village's, nor a store kept for a building (goalstore project). From the bag only what nothing holds: what its goal,
the elder's tools, a begun building or a player's errand hold (occupation.goal_holds), its own FOOD_KEEP pieces of ready
food and the `keepfood` reserve, its last tool of a kind when none of that kind is in its hands.
"""
import contextlib
import json
import os
import re
import threading
import time

import jsonio

FILE = "pricelist.json"
GEAR = "gear-rusty"
MAX_LINES = 24
MAX_N = 4096
MAX_PRICE = 256
PAY_WINDOW = 20 * 60        # s: the player has this long to pay for what the resident gave first
PAY_EXPIRES = 60 * 60       # s: a sale waiting for the pay first is dropped after this
TRUST_FIRST = 20            # the resident's trust in the player (its opinion + the mod's rep) from which it gives first
DEBTS_PAY_FIRST = 2         # this many unpaid times (or one unpaid now): the player pays first, always
FOOD_KEEP = 3               # pieces of ready food the resident keeps for itself (routine.SHORT_KEEP)
DEBT_OPINION = -3           # the opinion of a player who did not pay (opinions.AUTO_STEP)
GRACE = 60 * 60             # s after the due: a debt paid this soon gives the opinion and the count back
HAND_EXPIRES = 30 * 60      # s: a sale whose goods the resident did not hand over in this long is refunded or dropped
PREPAY = 120                # s: gears the player gave this long before the sale was struck count as its pay
GAP = 150                   # s between two checks (or the server's state this old): time the check could not watch
STATE_STALE = 90            # s: the resident's state older than this — the server is down, nothing can be handed over
EVENTS_TAIL = 4 << 20       # bytes of the resident's events file re-read by the check at most (read from the end back)
DEBT_RESCAN = 300           # s before the last check an open debt's pay is looked for (its sale's own time is long past)
DEBT_WATCH = 7 * 86400      # s: a debt older than this is remembered (debts, «pays first») but no more watched for pay
LATE = 2 * 3600             # s: goods handed over this late after a sale was refunded, expired or cancelled still count
STOP_RETRY = 15 * 60        # s: a fetch stopped (by the resident's next order) may be retried this long, then refund
LOCK_WAIT = 8               # s waited for the file's lock; then Busy (nothing changed)
LOCK_STALE = 30             # s: a lock this old was left by a dead process
USED_KEEP = 400
CODE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$")
STATE_RU = {"pay": "ждёт оплату", "paid": "оплачено — отдай товар", "give": "отдай товар", "gave": "отдал, ждёт оплату",
            "debt": "долг", "done": "готово", "expired": "снято", "cancelled": "отменено",
            "refund": "не вышло отдать — верни плату", "refunded": "плата возвращена"}
OPEN = ("pay", "paid", "give", "gave", "debt", "refund")
_LOCK = threading.RLock()


class Refusal(Exception):
    """A refusal in the resident's words."""


class Busy(Refusal):
    """The file's lock not had in time: nothing changed (the check skips this tick)."""


# ---- the file ----

def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def load(data, bot):
    doc = jsonio.read(path(data, bot), {}, kind=dict)
    doc.setdefault("next", 1)
    for k in ("lines", "sales"):
        if not isinstance(doc.get(k), list):
            doc[k] = []
    for k in ("debts", "used"):
        if not isinstance(doc.get(k), dict):
            doc[k] = {}
    return doc


def save(data, bot, doc):
    """Atomically (a temporary file, then replace); the callers that change it hold edit()'s lock."""
    p = path(data, bot)
    if len(doc["used"]) > USED_KEEP:
        keys = sorted(doc["used"], key=lambda k: float(k.split("|")[0] or 0))
        doc["used"] = {k: doc["used"][k] for k in keys[-USED_KEEP:]}
    doc["sales"] = [s for s in doc["sales"] if s["state"] in OPEN or time.time() - float(s.get("t") or 0) < 6 * 3600][-60:]
    jsonio.write(p, doc, indent=1)


@contextlib.contextmanager
def _locked(data, bot):
    """The file's lock across the service (routine.tick, the turn) and the agent's bot.py (the handles): a lock file made
    exclusively. Fails closed: not had in LOCK_WAIT s — Busy (the check skips its tick, a handle says «повтори»). A lock
    left by a dead process (older than LOCK_STALE s) is taken over by renaming it away — a rename only one taker wins."""
    lock = path(data, bot) + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd = None
    with _LOCK:
        deadline = time.time() + LOCK_WAIT
        while fd is None:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(lock) > LOCK_STALE:
                        away = "%s.stale.%d.%d" % (lock, os.getpid(), threading.get_ident())
                        os.rename(lock, away)           # the one that renames it takes it over
                        os.remove(away)
                        continue
                except OSError:
                    pass                                # another took it over first, or it is gone: try again
            if time.time() > deadline:
                raise Busy("прайс сейчас занят другой записью — повтори через минуту")
            time.sleep(0.05)
        try:
            yield
        finally:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


@contextlib.contextmanager
def edit(data, bot):
    """load → change → save under the lock: `with edit(d, b) as doc: …` (an exception inside saves nothing)."""
    with _locked(data, bot):
        doc = load(data, bot)
        yield doc
        save(data, bot, doc)


def _id(doc, prefix):
    n = int(doc.get("next") or 1)
    doc["next"] = n + 1
    return "%s%d" % (prefix, n)


# ---- words ----

def gears(n):
    n = int(n)
    if n % 10 == 1 and n % 100 != 11:
        return "%d шестерёнку" % n
    return "%d %s" % (n, "шестерёнки" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "шестерёнок")


def ru(code):
    try:
        import scene
        return scene.ru_name(code, "item") or code
    except Exception:      # noqa: BLE001
        return code


def price_words(price):
    return ", ".join(gears(p["n"]) if p["what"] == GEAR else "%s ×%d" % (ru(p["what"]), p["n"]) for p in price) or "даром"


def where_words(where):
    k = (where or {}).get("kind")
    if k == "own":
        return "в своём сундуке %s" % " ".join(map(str, where["pos"]))
    if k == "store":
        return "на %s (%s)" % (where.get("label") or "складе", " ".join(map(str, where["pos"])))
    return "в сумке"


def line_words(x, short=False):
    s = "%s ×%d — %s" % (ru(x["code"]), x["n"], price_words(x["price"]))
    if x.get("stock"):
        s += ", партий %d" % x["stock"]
    if not short:
        s += ", %s" % where_words(x.get("where"))
        if x.get("for"):
            s += ", только для %s" % x["for"]
    return s


# ---- parsing the agent's words ----

def parse_price(value):
    """«3» (gears), «3:gear-rusty», «2:bread-spelt-perfect», «2:bread-…,1:flint» → [{"what", "n"}]."""
    out = []
    for part in [p for p in re.split(r"[,;]", str(value or "")) if p.strip()]:
        bits = [b.strip() for b in part.split(":")]
        if not bits[0].isdigit():
            bits = bits[::-1]
        if not bits or not bits[0].isdigit():
            raise Refusal("цена — число шестерёнок (цена=3) или «число:код» вещи (цена=2:bread-spelt-perfect)")
        n, what = int(bits[0]), (bits[1] if len(bits) > 1 and bits[1] else GEAR).removeprefix("game:")
        if not 1 <= n <= MAX_PRICE or not CODE.match(what):
            raise Refusal("цена — от 1 до %d, код вещи точный" % MAX_PRICE)
        out.append({"what": what, "n": n})
    if not out:
        raise Refusal("цена? цена=<шестерёнок> или цена=<число>:<код вещи>")
    return out


def where_of(data, bot, word):
    """где= → {"kind", "pos", "store", "label"}; Refusal in words when the resident may not sell from there."""
    w = str(word if word is not None else "").strip().lower()
    if isinstance(word, (list, tuple)):
        w = " ".join(str(v) for v in word)
    if w in ("", "сумка", "сумке", "bag", "у меня"):
        return {"kind": "bag"}
    nums = [int(v) for v in re.findall(r"-?\d+", w)]
    store = None
    try:
        import goalstore
        if len(nums) == 1 or len(nums) == 3:
            store = goalstore.resolve(data, " ".join(map(str, nums)) if len(nums) == 3 else str(nums[0]))
    except Exception:      # noqa: BLE001
        store = None
    if store is None and len(nums) != 3:
        raise Refusal("где лежит? где=сумка, где=<номер склада> или где=x,y,z (свой сундук)")
    pos = store["pos"] if store else nums
    import ownership
    info = ownership.owner_of(data, pos, int(bot))
    rel, whose = ownership.relation(data, info, int(bot))
    if store:
        if store.get("project"):
            raise Refusal("склад №%s держат для стройки — из него не продают" % store.get("id"))
        if rel == "other" or ownership.is_player(info.get("who")):
            raise Refusal("склад №%s не твоей деревни (%s) — из него не продают" % (store.get("id"), whose))
        holds = str(store.get("holds") or "")
        label = "торговом доме" if "торг" in holds.lower() else "складе №%s%s" % (store.get("id"), " (%s)" % holds if holds else "")
        return {"kind": "store", "pos": [int(v) for v in pos], "store": store.get("id"), "label": label}
    if rel == "own" or (info.get("commune") and rel != "other"):
        # (its village has everything common — commune.py, the default since 24.11: a chest of its village is as its own
        # for a sale to a player; the players' trade stays as it was)
        return {"kind": "own", "pos": [int(v) for v in pos]}
    raise Refusal("этот сундук не твой (%s) — продают своё: из сумки, из своего сундука (`моё здесь`) или со склада деревни" % whose)


# ---- the state of the resident (its bag) ----

def state_of(data, bot):
    rel = "claudebots/%d/state.json" % int(bot)
    for b in jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or []:
        if int(b.get("id") or 0) == int(bot) and b.get("state"):
            rel = b["state"]
    return jsonio.read(os.path.join(data, *rel.split("/")), {}) or {}


def _bag(st):
    return [(str(i.get("code") or "").removeprefix("game:"), int(i.get("n") or 1))
            for i in ((st or {}).get("bot") or {}).get("bag") or [] if not i.get("rotten")]


def _food_keep(bag):
    import foodbudget
    import routine
    counts = {}
    for code, n in bag:
        if routine.FOOD.match(code) and not code.startswith(("bowl-", "pie")):
            counts[code] = counts.get(code, 0) + n
    keep, left = {}, FOOD_KEEP
    for code in sorted(counts, key=lambda k: -foodbudget.value(k)):
        if left <= 0:
            break
        keep[code] = min(left, counts[code])
        left -= keep[code]
    return keep


def _tool_kind(code):
    import routine
    m = routine.TOOLS.match(code or "")
    return m.group(0).rstrip("-") if m else None


def kept(data, bot, code, st=None):
    """How many of code the resident keeps in its bag whatever it sells: its goal's and errands' holds, its own food and the
    keepfood reserve, its last tool of a kind. With why, in words: (n, [reasons])."""
    st = state_of(data, bot) if st is None else st
    bag = _bag(st)
    n, why = 0, []
    try:
        import occupation
        g = int(occupation.goal_holds(data, int(bot), [code]).get(code, 0) or 0)
        if g > 0:
            n += g
            why.append("%d под цель или поручение" % g)
    except Exception:      # noqa: BLE001 — the goal's record unread: its holds unknown this time
        pass
    f = _food_keep(bag).get(code, 0)
    reserve = int((((st or {}).get("foodReserve") or {}).get("keep") or {}).get(code, 0) or 0)
    if f or reserve:
        n += f + reserve
        why.append("%d своя еда" % (f + reserve))
    kind = _tool_kind(code)
    if kind:
        from carried import hand_stack
        body = (st or {}).get("bot") or {}
        hands = {_tool_kind((hand_stack((body.get("hands") or {}).get(h)) or {}).get("code") or "") for h in ("right", "left")}
        if kind not in hands:
            n += 1
            why.append("последний инструмент")
    return n, why


def for_sale(data, bot, code, st=None):
    """(pieces of code in the bag the resident may sell now, the reasons the rest is kept)."""
    st = state_of(data, bot) if st is None else st
    have = sum(n for c, n in _bag(st) if c == code)
    keep, why = kept(data, bot, code, st)
    return max(0, have - keep), (why if keep and have else [])


# ---- the list ----

def add_line(data, bot, code, n, price, where, buyer=None, stock=None, text=""):
    code = str(code).removeprefix("game:")
    if not CODE.match(code) or code == GEAR:
        raise Refusal("товар — точный код вещи (как в сумке), не шестерёнки")
    if type(n) is not int or not 1 <= n <= MAX_N:
        raise Refusal("сколько — от 1 до %d" % MAX_N)
    if stock is not None and (type(stock) is not int or not 1 <= stock <= 64):
        raise Refusal("партий — от 1 до 64")
    with edit(data, bot) as doc:
        if len(doc["lines"]) >= MAX_LINES:
            raise Refusal("в прайсе уже %d строк — убери лишнее (прайс убрать pN)" % MAX_LINES)
        for x in doc["lines"]:
            if (x["code"], x["n"], x["price"], x.get("for")) == (code, n, price, buyer):
                raise Refusal("такое уже есть: %s" % x["id"])
        line = {"id": _id(doc, "p"), "code": code, "n": n, "price": price, "where": where, "for": buyer or None,
                "stock": stock, "text": str(text or "")[:200], "t": round(time.time())}
        doc["lines"].append(line)
    return line


def remove_line(data, bot, lid):
    with edit(data, bot) as doc:
        left = [x for x in doc["lines"] if x["id"] != lid]
        if len(left) == len(doc["lines"]):
            raise Refusal("в прайсе нет %s" % lid)
        doc["lines"] = left


def lines_for(doc, player=None):
    """The lines a player may hear: the open ones and the ones made for that player; a line sold out (stock 0) is not said."""
    return [x for x in doc["lines"] if (not x.get("for") or (player and x["for"].lower() == str(player).lower()))
            and x.get("stock") != 0]


def say_words(data, bot, player=None):
    """The list as a plain sentence to say in the chat (the resident's own words may replace it)."""
    xs = lines_for(load(data, bot), player)
    if not xs:
        return ""
    return "Могу продать: %s. Шестерёнки или товар — из рук в руки." % "; ".join(line_words(x, short=True) for x in xs)


# ---- trust ----

def trust(data, bot, player, st=None):
    """The resident's trust in the player: its own opinion (opinions.py) and the mod's rep of the player, -100..100."""
    v = 0.0
    carried = None                  # the mod's standing of a player is THE number (opinions.standing, 22.11): its own
    try:                            # opinions.json rows are the reasons for it — not summed with it a second time
        import opinions
        carried = opinions.standing(data, int(bot), str(player))
        if carried is None:
            v += opinions.opinion(data, int(bot), str(player))      # key_for: a neighbour's id (or no standing yet)
    except Exception:      # noqa: BLE001
        pass
    if carried is not None:
        return max(-100.0, min(100.0, float(carried)))
    st = state_of(data, bot) if st is None else st
    rep = (((st or {}).get("trade") or {}).get("rep") or {})
    for name, r in rep.items():
        if str(name).lower() == str(player).lower():
            v += float((r or {}).get("rep") if isinstance(r, dict) else r or 0)
    return max(-100.0, min(100.0, v))


def debt_of(doc, player):
    d = doc["debts"].get(str(player).lower()) or {}
    return int(d.get("n") or 0), list(d.get("open") or [])


def who_first(data, bot, player, doc=None, st=None):
    """(me | them, why): who gives first by default — the resident gives first to whom it trusts and who owes it nothing."""
    doc = load(data, bot) if doc is None else doc
    n, open_ = debt_of(doc, player)
    if open_:
        return "them", "он ещё не заплатил за прошлое (%s)" % ", ".join(open_)
    if n >= DEBTS_PAY_FIRST:
        return "them", "он уже %d раз не платил" % n
    t = trust(data, bot, player, st)
    if t >= TRUST_FIRST:
        return "me", "доверяешь ему (%d)" % t
    return "them", "доверия пока мало (%d)" % t


# ---- a sale ----

def at_place(data, where, code):
    """Pieces of code in the chest or store a line names, by the stores' census (stocks.py; an unknown place: 0)."""
    try:
        import goalstore
        return int(goalstore.count_in(data, list(where["pos"]), "^%s$" % re.escape(code)))
    except Exception:      # noqa: BLE001
        return 0


def _booked(doc, code, where, but=None):
    """Pieces of code that open sales not handed over yet book at that place (the bag, or a chest by its position)."""
    key = (where or {}).get("pos") if (where or {}).get("kind") != "bag" else "bag"
    out = 0
    for s in doc["sales"]:
        w = s.get("where") or {}
        if s["id"] != but and s["code"] == code and s["state"] in ("pay", "paid", "give") \
                and ((w.get("pos") if w.get("kind") != "bag" else "bag") == key):
            out += int(s["n"]) - int(s.get("gave_n") or 0)
    return out


def open_sale(data, bot, player, lid, parcels=1, first=None, st=None):
    """A deal struck in words: the sale recorded with who goes first, its goods booked. Refusal in words."""
    st = state_of(data, bot) if st is None else st
    with edit(data, bot) as doc:
        line = next((x for x in doc["lines"] if x["id"] == lid), None)
        if line is None:
            raise Refusal("в прайсе нет %s" % lid)
        if line.get("for") and line["for"].lower() != str(player).lower():
            raise Refusal("%s — только для %s" % (lid, line["for"]))
        if line.get("stock") == 0:
            raise Refusal("%s распродано (партий не осталось)" % lid)
        if type(parcels) is not int or parcels < 1 or (line.get("stock") and parcels > line["stock"]):
            raise Refusal("партий — от 1 до %s" % (line.get("stock") or "сколько есть"))
        pieces = line["n"] * parcels
        busy = _booked(doc, line["code"], line["where"])
        if line["where"]["kind"] == "bag":
            can, why = for_sale(data, bot, line["code"], st)
            if can - busy < pieces:
                raise Refusal("в сумке на продажу %d %s, нужно %d%s" % (
                    max(0, can - busy), ru(line["code"]), pieces, " (не продаётся: %s)" % ", ".join(why) if why else ""))
        else:
            there = at_place(data, line["where"], line["code"])
            if there - busy < pieces:
                raise Refusal("%s сейчас %d %s%s, нужно %d — сходи посмотри или убери строку (прайс убрать %s)" % (
                    where_words(line["where"]), max(0, there - busy), ru(line["code"]),
                    " (ещё %d обещано по другим сделкам)" % busy if busy else "", pieces, lid))
        default, why = who_first(data, bot, player, doc, st)
        if first not in (None, "me", "them"):
            raise Refusal("первым=я или первым=он")
        if first == "me" and default == "them" and why.startswith(("он ещё", "он уже")):
            raise Refusal("первым ты не отдаёшь: %s — пусть платит первым" % why)
        if first and first != default:
            why = "так решил ты; по доверию было бы %s" % ("тебе первым" if default == "me" else "ему первым платить")
        first = first or default
        sale = {"id": _id(doc, "s"), "line": lid, "player": str(player), "code": line["code"], "n": pieces, "parcels": parcels,
                "pay": [{"what": p["what"], "n": p["n"] * parcels} for p in line["price"]], "got": {},
                "where": line["where"], "first": first, "state": "give" if first == "me" else "pay", "t": round(time.time(), 1)}
        sale["clock"] = sale["hand_t"] = sale["t"]     # the clocks of its expiries (a gap of the check moves them on)
        if not any(s["state"] in OPEN for s in doc["sales"]):
            doc["checked"] = sale["t"]              # nothing was watched till now: no gap before this sale
        if line.get("stock"):
            line["stock"] -= parcels                # 0: sold out, kept so a cancel gives the parcels back
        doc["sales"].append(sale)
    return sale, why


def give_order(sale):
    """The order that hands the sale's goods to the player: from the bag a give; from a chest — walk, take, give."""
    n = int(sale["n"]) - int(sale.get("gave_n") or 0)
    give = {"do": "give", "player": sale["player"], "what": "=" + sale["code"], "n": n}
    w = sale.get("where") or {}
    if w.get("kind") in ("own", "store") and w.get("pos"):
        x, y, z = w["pos"]
        return {"do": "seq", "label": "продажа %s" % sale["id"],
                "steps": [{"do": "take", "what": "=" + sale["code"], "n": n, "x": x, "y": y, "z": z}, give]}
    return give


def refund_order(sale, why):
    """The pay received for a sale given back to the player, with a word to them: a seq of gives and a private line."""
    got = [(c, n) for c, n in (sale.get("got") or {}).items() if n > 0]
    if not got:
        return None
    steps = [{"do": "give", "player": sale["player"], "what": "=" + c, "n": n} for c, n in got]
    steps.append({"do": "say", "to": sale["player"], "text": "Возвращаю плату за %s: %s. %s" % (
        ru(sale["code"]), price_words([{"what": c, "n": n} for c, n in got]), why)[:300]})
    return {"do": "seq", "label": "возврат %s" % sale["id"], "steps": steps}


def find_sale(doc, sid):
    return next((s for s in doc["sales"] if s["id"] == sid), None)


def _give_back_parcels(doc, s):
    """A sale that ends with no goods handed over: its parcels back on its line."""
    if int(s.get("gave_n") or 0) > 0:
        return
    line = next((x for x in doc["lines"] if x["id"] == s.get("line")), None)
    if line is not None and line.get("stock") is not None:
        line["stock"] += int(s.get("parcels") or 1)


def _entry_path(data, bot, kind):
    """The resident's «in» folder or «events» file, as bots.json names them."""
    rel = "claudebots/%d/%s" % (int(bot), {"in": "in", "events": "events.jsonl"}[kind])
    for b in jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or []:
        if int(b.get("id") or 0) == int(bot) and b.get(kind):
            rel = b[kind]
    return os.path.join(data, *rel.split("/"))


def started(data, bot, sid, oid, refund=False):
    """The order of a sale was sent (`продать sN` — the hand-over; `продать отмена sN` — the refund): its id and time. The
    sale's stop and failure are matched by them, and an older stop or failure is no news."""
    with edit(data, bot) as doc:
        s = find_sale(doc, sid)
        if s is not None:
            if refund:
                s["refund_oid"], s["refund_t"] = oid, round(time.time(), 1)
            else:
                s["oid"], s["fetch_t"] = oid, round(time.time(), 1)
                s.pop("stopped", None)
                s.pop("stopped_t", None)


def _stop(data, bot, s, key):
    """The sale's own order (key: oid — the hand-over, refund_oid — the refund) stopped if it still runs or waits: the mod's
    `stop target=` stops that order only. Sent once per order."""
    oid = s.get(key)
    if not oid or oid in (s.get("stop_sent") or []):
        return False
    try:
        folder = _entry_path(data, bot, "in")
        ms = int(time.time() * 1000)
        sid = "c%d%d" % (ms % 100000000, os.getpid() % 10)
        jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, sid)), {"do": "stop", "target": oid, "id": sid},
                     ensure_ascii=True)
    except OSError:
        return False
    s.setdefault("stop_sent", []).append(oid)
    return True


def _close(data, bot, doc, s, state, now=None):
    """The sale ends without its goods handed over: its hand-over order stopped, its parcels back on the line."""
    s["state"] = state
    s["closed_t"] = round(time.time() if now is None else now, 1)
    _stop(data, bot, s, "oid")
    _give_back_parcels(doc, s)


def cancel(data, bot, sid, why="Сделка не состоялась."):
    """The resident calls a sale off before its goods went: (the sale, the refund order or None). Its hand-over order is
    stopped; pay already received is given back (refund_order); the parcels go back on the line."""
    with edit(data, bot) as doc:
        s = find_sale(doc, sid)
        if s is None or s["state"] not in ("pay", "paid", "give", "refund") or int(s.get("gave_n") or 0) > 0:
            raise Refusal("отменить можно сделку, по которой ты ещё не отдал товар: %s" % sid)
        order = refund_order(s, why)
        _close(data, bot, doc, s, "refunded" if order else "cancelled")
    return s, order


def retry(data, bot, sid):
    """`продать sN` again: a sale whose hand-over failed or stopped («refund» not yet given back) is on again."""
    with edit(data, bot) as doc:
        s = find_sale(doc, sid)
        if s is None:
            raise Refusal("нет сделки %s" % sid)
        if s["state"] == "refund":
            s["state"] = "paid" if _paid_full(s) else "give"
            s["hand_t"] = round(time.time(), 1)
            _rebook(doc, s)
        return s


# ---- the check: who paid, who got, who owes ----

T_RX = re.compile(rb'"t":\s*(-?\d+(?:\.\d+)?)')


def _event_lines(data, bot, since):
    """The resident's events newer than `since`, oldest first, read from the end of its events file back in blocks and
    stopped at the first older one (EVENTS_TAIL at most); only the kinds that can be a hand-over or a sale's order are
    parsed (the time read before any parsing)."""
    out = []
    try:
        with open(_entry_path(data, bot, "events"), "rb") as f:
            f.seek(0, 2)
            pos, read, carry = f.tell(), 0, b""
            while pos > 0 and read < EVENTS_TAIL:
                n = min(1 << 16, pos)
                pos -= n
                read += n
                f.seek(pos)
                lines = (f.read(n) + carry).split(b"\n")
                carry = lines.pop(0) if pos > 0 else b""
                older = False
                for line in reversed(lines):
                    ts = T_RX.findall(line)
                    if not ts:
                        continue
                    if float(ts[-1]) < since:           # the event's own «t» is its last key (Ev)
                        older = True
                        break
                    if b'"gift"' in line or (b'"type":"bot"' in line and b"got " in line) or (
                            b'"type":"task"' in line and (b'"do":"give"' in line or b'"do":"seq"' in line)):
                        out.append(line)
                if older:
                    break
    except OSError:
        return []
    events = []
    for line in reversed(out):
        try:
            events.append(json.loads(line.decode("utf-8", errors="replace")))
        except ValueError:
            continue
    return events


def _key(r):
    return "%s|%s|%s|%s|%s|%s" % (r.get("t"), r.get("k"), r.get("code"), str(r.get("who") or "").lower(), r.get("n"), r.get("seq", ""))


def _same(a, b):
    return str(a or "").strip().lower() == str(b or "").strip().lower()


def _all_rows(data, bot, since, rows=None):
    """(hand-over rows from the log and from the events, each once, oldest first; the sales' seq orders that ended
    [{id, state, t, msg}]). An old log row (no seq) is the same as an event row of the same time, kind, thing, person, count."""
    import handlog
    ends = []
    if rows is None:
        try:
            logged = handlog._load(data, bot)
        except Exception:      # noqa: BLE001
            logged = []
        evrows = []
        for e in _event_lines(data, bot, since):
            if e.get("type") == "task" and e.get("do") == "seq" and e.get("state") in ("failed", "stopped", "done"):
                ends.append({"id": e.get("id"), "state": e.get("state"), "t": float(e.get("t") or 0), "msg": str(e.get("msg") or "")})
            evrows.extend(handlog.rows_of(e))
        rows = list(evrows)
        plain = {_key(dict(r, seq="")) for r in evrows}
        rows += [r for r in logged if float(r.get("t") or 0) >= since
                 and (r.get("seq") is not None or _key(dict(r, seq="")) not in plain)]
    out, seen = [], set()
    for r in rows:
        k = _key(r)
        if k not in seen and r.get("k") in ("got", "gave"):
            seen.add(k)
            out.append(r)
    out.sort(key=lambda r: (float(r.get("t") or 0), int(r.get("seq") or 0)))
    return out, ends


def _debt(data, bot, doc, s, now, news):
    s["state"] = "debt"
    s["debt_t"] = round(now)
    d = doc["debts"].setdefault(s["player"].lower(), {"n": 0, "open": []})
    d["n"] = int(d.get("n") or 0) + 1
    d.setdefault("open", []).append(s["id"])
    d["last"] = round(now)
    what = "не заплатил(а) за %s ×%d (%s) — отдал(а) ему %d мин назад" % (
        ru(s["code"]), s["n"], price_words(s["pay"]), (now - float(s.get("gave_t") or now)) // 60)
    news.append("%s %s; можешь напомнить ему словами" % (s["player"], what))
    s["debt_drop"] = 0
    try:
        import opinions
        made = opinions.note(data, int(bot), s["player"], DEBT_OPINION, what, name=s["player"])
        if isinstance(made, (tuple, list)) and made and isinstance(made[0], (int, float)):
            s["debt_drop"] = made[0]                # what the opinion really lost (a day's cap may give less)
    except Exception:      # noqa: BLE001
        pass
    try:
        import social
        social.tell(data, int(bot), "Долг: %s %s." % (s["player"], what), what="debt", player=s["player"])
    except Exception:      # noqa: BLE001
        pass
    try:                                    # a wary server (wary.py): the mod's standing falls too — a broken deal
        import wary
        if wary.on(data):
            wary.send_rep(data, bot, s["player"], wary.UNPAID, "did not pay")
    except Exception:      # noqa: BLE001
        pass


def _debt_paid(data, bot, doc, s, now, news):
    d = doc["debts"].setdefault(s["player"].lower(), {"n": 0, "open": []})
    d["open"] = [i for i in d.get("open") or [] if i != s["id"]]
    late = float(s.get("paid_t") or now) - float(s.get("due") or now)
    if late <= GRACE:
        # Paid soon after all (a slow hand, a gap of the check): the debt is not held against the player — the count back,
        # and the opinion as much as it really lost.
        d["n"] = max(0, int(d.get("n") or 0) - 1)
        drop = float(s.get("debt_drop") or 0)
        if drop < 0:
            try:
                import opinions
                opinions.note(data, int(bot), s["player"], -drop, "всё-таки заплатил(а) за %s" % ru(s["code"]), name=s["player"])
            except Exception:      # noqa: BLE001
                pass
        s["debt_drop"] = 0
        try:                                # (wary.py: the mod's standing given back too)
            import wary
            if wary.on(data):
                wary.send_rep(data, bot, s["player"], -wary.UNPAID, "paid after all")
        except Exception:      # noqa: BLE001
            pass
        news.append("%s заплатил(а) за %s ×%d, хоть и позже — не в обиде" % (s["player"], ru(s["code"]), s["n"]))
    else:
        news.append("%s заплатил(а) долг за %s ×%d — %s" % (s["player"], ru(s["code"]), s["n"], price_words(s["pay"])))


def _shift(s, by):
    """Time the check could not watch: the sale's clocks move on by it (its own times — t, paid_t — stay: the hand-overs
    of the gap are matched by them)."""
    for k in ("clock", "due", "hand_t", "stopped_t"):
        if s.get(k) is not None:
            s[k] = round(float(s[k]) + by, 1)


def _paid_full(s):
    return all(s["got"].get(p["what"], 0) >= p["n"] for p in s["pay"])


def _rebook(doc, s):
    """Parcels given back to the line when the sale closed are taken again (the sale is on after all)."""
    if s.get("closed_t") is None:
        return
    line = next((x for x in doc["lines"] if x["id"] == s.get("line")), None)
    if line is not None and line.get("stock") is not None:
        line["stock"] = max(0, line["stock"] - int(s.get("parcels") or 1))
    s.pop("closed_t", None)


def _watch(doc, now):
    """The sales the check looks at: the open ones (a debt only DEBT_WATCH long), and the ones closed without their goods
    lately (LATE) — goods handed over after a cancel, a refund or an expiry still count."""
    out = []
    for s in doc["sales"]:
        if s["state"] == "debt" and now - float(s.get("debt_t") or now) > DEBT_WATCH:
            continue
        if s["state"] in OPEN or (s["state"] in ("expired", "cancelled", "refunded")
                                  and now - float(s.get("closed_t") or 0) <= LATE):
            out.append(s)
    return out


def _pay_order(sales):
    """Whom a pay goes to: the sales still waiting (newest first — the one just agreed is what the player pays for), then
    the debts, oldest first."""
    waiting = [s for s in sales if s["state"] in ("pay", "give", "gave", "refund")]
    debts = [s for s in sales if s["state"] == "debt"]
    return sorted(waiting, key=lambda s: -float(s["t"])) + sorted(debts, key=lambda s: float(s["t"]))


def settle(data, bot, now=None, rows=None, alive=None):
    """The hand-overs against the sales: pay received, goods given (late ones too), then the times — a pay overdue, a
    hand-over not made, a fetch failed or stopped. Returns the news in words, one per sale whose state changed (the debts
    also go to the opinions and, for a soul, to its turn). rows — hand-over rows instead of the log and the events (tests);
    alive — the server is up. The file busy — this tick is skipped."""
    now = time.time() if now is None else now
    news = []
    if not _watch(load(data, bot), now):
        return news                         # nothing to watch: nothing read, nothing written
    try:
        with edit(data, bot) as doc:
            _settle(data, bot, doc, now, rows, alive, news)
    except Busy:
        return []
    return news


def _settle(data, bot, doc, now, rows, alive, news):
    watch = _watch(doc, now)
    last = float(doc.get("checked") or 0)
    if alive is None:
        alive = now - float((state_of(data, bot) or {}).get("ts") or 0) <= STATE_STALE
    # 0. Time the check could not watch (the service off, the server down): no clock runs through it.
    gap = now - last if last else 0
    gapped = bool(last) and (gap > GAP or not alive)
    if gapped:
        for s in watch:
            _shift(s, gap)
    doc["checked"] = round(now, 1)
    if not watch:
        return
    # From where to read: what came since the last check (a little before it), and a sale struck since then from its pay
    # ahead (PREPAY); never the whole history of an old debt.
    starts = [float(s["t"]) - PREPAY for s in watch if not last or float(s["t"]) > last - DEBT_RESCAN]
    since = min(starts + ([last - DEBT_RESCAN] if last else []))
    allrows, ends = _all_rows(data, bot, since, rows)
    used = doc["used"]
    # 1. Every hand-over first.
    for r in allrows:
        k = _key(r)
        left = int(r.get("n") or 0) - int(used.get(k, 0))
        if left <= 0:
            continue
        rt = float(r.get("t") or 0)
        mine = [s for s in watch if _same(r.get("who"), s["player"])]
        if r["k"] == "got":
            for s in _pay_order(mine):
                if rt < float(s["t"]) - PREPAY:
                    continue
                need = {p["what"]: p["n"] for p in s["pay"]}.get(r["code"], 0) - s["got"].get(r["code"], 0)
                if need <= 0:
                    continue
                take = min(need, left)
                s["got"][r["code"]] = s["got"].get(r["code"], 0) + take
                left -= take
                used[k] = int(used.get(k, 0)) + take
                if _paid_full(s):
                    s["paid_t"] = round(max(rt, float(s["t"])), 1)
                    was = s["state"]
                    if was in ("pay", "give"):
                        s["state"] = "paid"
                        s["hand_t"] = s["paid_t"]
                        news.append("%s заплатил(а) %s за %s ×%d — отдай товар: продать %s" % (
                            s["player"], price_words(s["pay"]), ru(s["code"]), s["n"], s["id"]))
                    elif was == "gave":
                        s["state"] = "done"
                        news.append("%s заплатил(а) за %s ×%d — сделка %s закрыта" % (s["player"], ru(s["code"]), s["n"], s["id"]))
                    elif was == "debt":
                        s["state"] = "done"
                        _debt_paid(data, bot, doc, s, now, news)
                if left <= 0:
                    break
            continue
        if r["code"] == GEAR or any(r["code"] == p["what"] for s in mine for p in s["pay"]):
            # The resident gave the pay back (a refund): it is no longer received.
            for s in mine:
                if not s.get("refund_t") or rt < float(s["refund_t"]) - 1 or s["got"].get(r["code"], 0) <= 0:
                    continue
                take = min(left, s["got"][r["code"]])
                s["got"][r["code"]] -= take
                left -= take
                used[k] = int(used.get(k, 0)) + take
                if s["state"] == "done" and int(s.get("gave_n") or 0) >= s["n"] and not _paid_full(s):
                    s["state"] = "gave"                     # goods out and the pay back: it is owed again
                    s["due"] = round(now + PAY_WINDOW)
                    news.append("%s получил(а) и товар, и плату назад за %s ×%d — жду от него %s" % (
                        s["player"], ru(s["code"]), s["n"], price_words(s["pay"])))
                if left <= 0:
                    break
            if left <= 0:
                continue
        for s in mine:
            if r["code"] != s["code"] or rt < float(s["t"]) - 1:
                continue
            late = s["state"] in ("refund", "expired", "cancelled", "refunded")
            if s["state"] not in ("paid", "give") and not late:
                continue
            take = min(int(s["n"]) - int(s.get("gave_n") or 0), left)
            if take <= 0:
                continue
            s["gave_n"] = int(s.get("gave_n") or 0) + take
            left -= take
            used[k] = int(used.get(k, 0)) + take
            if s["gave_n"] >= s["n"]:
                s["gave_t"] = rt
                if late:
                    # Handed over after all — after a cancel, a refund or an expiry: the goods are out, so the sale is on.
                    _rebook(doc, s)
                    if s["state"] == "refunded":
                        _stop(data, bot, s, "refund_oid")   # its refund not yet gone: kept (what went is counted above)
                    s.pop("why", None)
                    if _paid_full(s):
                        s["state"] = "done"
                        news.append("товар %s ×%d всё-таки ушёл к %s, плата у тебя — сделка %s закрыта" % (
                            ru(s["code"]), s["n"], s["player"], s["id"]))
                    else:
                        s["state"] = "gave"
                        s["due"] = round(max(rt + PAY_WINDOW, now + 5 * 60))
                        news.append("товар %s ×%d всё-таки ушёл к %s после отмены — жду от него %s" % (
                            ru(s["code"]), s["n"], s["player"], price_words(s["pay"])))
                elif s["state"] == "paid":
                    s["state"] = "done"
                else:
                    s["state"] = "gave"
                    # given inside a gap of the check: the unwatched part of it does not count either
                    s["due"] = round(rt + PAY_WINDOW + (max(0.0, now - max(rt, last)) if gapped else 0))
            if left <= 0:
                break
    # 2. The sales' hand-over orders that ended: failed — refund; stopped (the resident's next order cut it) — it may try
    # again for STOP_RETRY (`продать sN`), a stop of our own (a cancel) is no news.
    for s in watch:
        if s["state"] not in ("paid", "give") or int(s.get("gave_n") or 0):
            continue
        for e in ends:
            mine = e["id"] == s.get("oid") if s.get("oid") else e["msg"].startswith("продажа %s:" % s["id"])
            if not mine or e["t"] < float(s.get("fetch_t") or s["t"]) - 1:
                continue
            if e["state"] == "failed":
                _cannot(data, bot, doc, s, "не вышло взять товар: %s" % e["msg"][:160], news)
                break
            if e["state"] == "stopped" and e["id"] not in (s.get("stop_sent") or []) and not s.get("stopped"):
                s["stopped"], s["stopped_t"] = e["msg"][:160], e["t"]
                news.append("поход за товаром по сделке %s прерван — повтори: продать %s" % (s["id"], s["id"]))
    # 3. Then the times.
    for s in watch:
        if s["state"] == "gave" and alive and now > float(s.get("due") or now + 1):
            _debt(data, bot, doc, s, now, news)
        elif s["state"] == "pay" and now - float(s.get("clock") or s["t"]) > PAY_EXPIRES:
            _cannot(data, bot, doc, s, "плату так и не принесли", news)
        elif s["state"] in ("paid", "give") and not int(s.get("gave_n") or 0) and (
                now - float(s.get("hand_t") or s["t"]) > HAND_EXPIRES
                or (s.get("stopped") and now - float(s.get("stopped_t") or now) > STOP_RETRY)):
            _cannot(data, bot, doc, s, "товар не отдан за %d мин" % (HAND_EXPIRES // 60) if not s.get("stopped")
                    else "поход за товаром прерван и не повторён", news)


def _cannot(data, bot, doc, s, why, news):
    """A sale that cannot be completed: pay received → «refund» (the resident gives it back: `продать отмена sN`), else
    dropped; its hand-over order stopped, its parcels back on the line."""
    paid = any(n > 0 for n in (s.get("got") or {}).values())
    _close(data, bot, doc, s, "refund" if paid else "expired")
    s["why"] = why[:200]
    if paid:
        line = "сделка %s с %s не вышла (%s) — верни плату: продать отмена %s (или повтори: продать %s)" % (
            s["id"], s["player"], why, s["id"], s["id"])
        news.append(line)
        try:
            import social
            social.tell(data, int(bot), line[0].upper() + line[1:] + ".", what="refund", player=s["player"])
        except Exception:      # noqa: BLE001
            pass
    else:
        news.append("сделка %s с %s снята: %s" % (s["id"], s["player"], why))


def held(data, bot):
    """{code: n} of the bag the open sales hold till they are handed over (sales.required counts them)."""
    out = {}
    for s in load(data, bot)["sales"]:
        if s["state"] in ("pay", "paid", "give") and (s.get("where") or {}).get("kind") == "bag":
            out[s["code"]] = out.get(s["code"], 0) + int(s["n"]) - int(s.get("gave_n") or 0)
    return out


def turn_line(data, bot, now=None):
    """«прайс: …; сделки: …» for its turn, empty when it has no list and no open sale."""
    now = time.time() if now is None else now
    try:
        settle(data, bot, now)
    except Exception:      # noqa: BLE001
        pass
    doc = load(data, bot)
    parts = []
    shown = [x for x in doc["lines"] if x.get("stock") != 0]
    if shown:
        parts.append("прайс: " + "; ".join("%s %s" % (x["id"], line_words(x)) for x in shown[:6])
                     + ("; и ещё %d" % (len(shown) - 6) if len(shown) > 6 else ""))
    opened = [s for s in doc["sales"] if s["state"] in OPEN]
    if opened:
        def one(s):
            w = "%s %s: %s ×%d за %s — %s" % (s["id"], s["player"], ru(s["code"]), s["n"], price_words(s["pay"]), STATE_RU[s["state"]])
            if s["state"] == "gave":
                w += " (ещё %d мин)" % max(0, (float(s["due"]) - now) // 60)
            if s["state"] in ("paid", "give"):
                w += (" (поход за товаром прерван — повтори)" if s.get("stopped") else "") + ": продать %s" % s["id"]
            if s["state"] == "refund":
                w += " (%s): продать отмена %s" % (s.get("why") or "", s["id"])
            if s["state"] == "debt":
                w += " — можешь напомнить словами"
            return w
        parts.append("сделки: " + "; ".join(one(s) for s in opened[:5]))
    if not parts:
        return ""
    return " | ".join(parts)
