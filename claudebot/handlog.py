"""Hand-overs of a resident and what became of the things, for its turn (16.11 «Проба» e179, e174).

21:52 Марфа asked Лука whether he had taken her cranberries «или я её куда-то дела?», Лука answered «ты сама мне принесла
вчера… наверное, съел, не запомнил», and Марфа «тут я ошиблась в записях». The facts: at 20:03:58 Марфа gave Лука 12
cranberries, and a second later his body put them on the store. Both spoke from memory; the turn showed hand-overs of the
last half hour only (turnfacts), and «уже в сумке» even when the body had put them away.

Every hand-over event of the resident goes into `claudebots/N/brain/handlog.json` as it comes (brains.py, the event
loop; the events file is rotated and its tail may hold less than an hour): got (from whom), gave (to whom), stored (the
body put away on a store), ate. `line()` says the last SPAN of them in one line — who, what, how many, how long ago — and
for a thing received, where it went after: still in the bag, put on the store, eaten, given on.
"""
import os
import re
import time

import jsonio

SPAN = 3 * 3600             # the hand-overs of this long are said in the turn
KEEP = 6 * 3600             # and kept in the file this long
MAX_ROWS = 120
SHOW = 5
GOT_RX = re.compile(r"\bgot (\d+) ([a-z][a-z0-9:_-]*) from ([^;]+?)(?:;|$)")       # «got 12 fruit-cranberry from Марфа; …»
GAVE_RX = re.compile(r"\bgave (.+?) (\d+ [a-z][a-z0-9:_-]*(?:, \d+ [a-z][a-z0-9:_-]*)*)")    # «gave Лука 12 fruit-cranberry»
THING_RX = re.compile(r"(\d+) ([a-z][a-z0-9:_-]*)")
STORE_HEAD = re.compile(r"^на склад: ([a-z0-9:_, -]+):")                         # the routine's «на склад: a, b: 1.goto …»
ATE_RX = re.compile(r"\bate ([a-z][a-z0-9:_-]*)")
DROP_RX = re.compile(r"\bdropped (\d+) ([a-z][a-z0-9:_-]*)")                           # «dropped 2 claypot-earthyorange-fired»


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "handlog.json")


def _load(data, bot):
    return jsonio.read(_path(data, bot), [], kind=list)


def rows_of(e):
    """The hand-over rows of one event: [{t, k, who, code, n[, seq]}] — k got / gave / stored / ate; seq — the event's own
    number in the mod's stream, so two like stacks handed over within the same tenth of a second stay two (pricelist.py)."""
    out = _rows_of(e)
    if e.get("seq") is not None:
        for r in out:
            r["seq"] = int(e["seq"])
    return out


def _rows_of(e):
    t = round(float(e.get("t") or time.time()), 1)
    msg = str(e.get("msg") or "")
    out = []
    if e.get("type") == "gift":
        # A player handed it something (Shift+right click, Deals.cs HandOver): got from that player — a pay of the price
        # list too (pricelist.py, 17.11). One handed back for a full bag is no hand-over.
        if e.get("from") and e.get("what") and not e.get("returned"):
            out.append({"t": t, "k": "got", "who": str(e["from"]).strip(), "code": str(e["what"]).split(":")[-1],
                        "n": int(e.get("n") or 1)})
        return out
    if e.get("type") == "bot":
        m = GOT_RX.search(msg)
        if m:
            out.append({"t": t, "k": "got", "who": m.group(3).strip(), "code": m.group(2).split(":")[-1], "n": int(m.group(1))})
        return out
    if e.get("type") != "task" or e.get("state") not in ("done", "ok"):
        return out
    head = msg.split(" | ")[0]
    if e.get("do") in ("give", "seq"):
        for who, things in GAVE_RX.findall(msg):
            for n, code in THING_RX.findall(things):
                out.append({"t": t, "k": "gave", "who": who.strip(), "code": code.split(":")[-1], "n": int(n)})
    if e.get("do") == "seq":
        m = STORE_HEAD.match(head)
        if m and re.search(r"\bput \d+ items?\b", msg):
            for code in m.group(1).split(","):
                if code.strip():
                    out.append({"t": t, "k": "stored", "who": "", "code": code.strip(), "n": 0})
    if e.get("do") in ("drop", "seq"):                 # put on the ground: where it may lie yet (itemtrail.py, e213)
        for n, code in DROP_RX.findall(msg):
            out.append({"t": t, "k": "dropped", "who": "", "code": code.split(":")[-1], "n": int(n)})
    if e.get("do") == "eat":
        m = ATE_RX.search(msg)
        if m:
            out.append({"t": t, "k": "ate", "who": "", "code": m.group(1).split(":")[-1], "n": 1})
    return out


def note(data, bot, e):
    """An event of the resident: its hand-over rows into the file. True when written."""
    new = rows_of(e)
    if not new:
        return False
    now = time.time()
    rows = [r for r in _load(data, bot) if now - float(r.get("t") or 0) < KEEP]
    have = {(r.get("t"), r.get("k"), r.get("code"), r.get("who"), r.get("n"), r.get("seq")) for r in rows}
    rows += [r for r in new if (r["t"], r["k"], r["code"], r["who"], r["n"], r.get("seq")) not in have]
    try:
        jsonio.write(_path(data, bot), rows[-MAX_ROWS:])
    except OSError:
        return False
    return True


def _ago(sec):
    if sec < 90:
        return "только что"
    m = int(sec // 60)
    return "%d мин назад" % m if m < 60 else "%d ч %d мин назад" % (m // 60, m % 60) if m % 60 else "%d ч назад" % (m // 60)


def _bag_codes(st):
    b = (st or {}).get("bot") or {}
    out = {}
    for i in b.get("bag") or []:
        c = str(i.get("code") or "").split(":")[-1]
        out[c] = out.get(c, 0) + int(i.get("n") or 1)
    try:                        # a bag worn on the back is no part of the bag list (e228: the basket Путята gave Ульяна was put on)
        import efficiency
        for w in efficiency.worn(b):
            out["worn:" + w["code"]] = out.get("worn:" + w["code"], 0) + 1
    except Exception:      # noqa: BLE001
        pass
    try:
        from carried import hand_stack
    except Exception:      # noqa: BLE001
        return out
    for h in ((b.get("hands") or {}).get("right"), (b.get("hands") or {}).get("left")):
        v = hand_stack(h)
        if v:
            c = str(v["code"]).split(":")[-1]
            out[c] = out.get(c, 0) + int(v.get("n") or 1)
    return out


def _ru(code):
    try:
        import scene
        name = scene.ru_name(code, "item")
    except Exception:      # noqa: BLE001
        name = ""
    return name if name and name != "вещь" else code


def _gen(name):
    try:
        import scene
        return scene.person_gen(name)
    except Exception:      # noqa: BLE001
        return name


def _dat(name):
    return name                 # (a name as it is: «Луке» would need the declension the agent does itself)


def _fate(row, later, bag, now):
    """Where a thing received went after: the first later row of the same code, or the bag now."""
    for r in later:
        if r["code"] != row["code"]:
            continue
        if r["k"] == "stored":
            return "потом убрано на склад (%s)" % _ago(now - r["t"])
        if r["k"] == "ate":
            return "съедено"
        if r["k"] == "gave":
            return "отдано дальше: %s" % r["who"]
    if bag.get(row["code"]):
        return "в сумке"
    return "надета на спину (в списке сумки её нет)" if bag.get("worn:" + row["code"]) else "в сумке сейчас нет"


def recent(data, bot, evs=None, span=SPAN, now=None):
    """The rows of the last `span` seconds, the file's and the events' given (deduplicated), oldest first."""
    now = time.time() if now is None else now
    rows = [r for r in _load(data, bot) if now - float(r.get("t") or 0) < span]
    seen = {(r.get("t"), r.get("k"), r.get("code"), r.get("who")) for r in rows}
    for e in evs or []:
        for r in rows_of(e):
            if now - r["t"] < span and (r["t"], r["k"], r["code"], r["who"]) not in seen:
                seen.add((r["t"], r["k"], r["code"], r["who"]))
                rows.append(r)
    rows.sort(key=lambda r: r["t"])
    return rows


def fate_words(rows, code, now=None, bag=None):
    """What the journal says of a thing: «от Марфы клюква ×12 (1 ч 48 мин назад) — потом убрано на склад», or ""."""
    now = time.time() if now is None else now
    got = [i for i, r in enumerate(rows) if r["code"] == code and r["k"] == "got"]
    if got:
        r = rows[got[-1]]
        return "от %s %s ×%d (%s) — %s" % (_gen(r["who"]), _ru(code), r["n"], _ago(now - r["t"]),
                                          _fate(r, rows[got[-1] + 1:], bag or {}, now))
    mine = [r for r in rows if r["code"] == code and r["k"] in ("gave", "stored")]
    if mine:
        r = mine[-1]
        return ("%s ×%d отдано: %s (%s)" % (_ru(code), r["n"], r["who"], _ago(now - r["t"])) if r["k"] == "gave"
                else "%s убрано на склад (%s)" % (_ru(code), _ago(now - r["t"])))
    return ""


def line(data, bot, evs=None, st=None, now=None):
    """One line of the hand-overs of the last SPAN, newest first, or ""."""
    now = time.time() if now is None else now
    rows = recent(data, bot, evs, SPAN, now)
    if not any(r["k"] in ("got", "gave") for r in rows):
        return ""
    if st is None:
        try:
            import scene
            st = scene.state(data, bot)
        except Exception:      # noqa: BLE001
            st = {}
    bag = _bag_codes(st)
    # the same hand-over in parts within two minutes (a give of 12 in two rounds) is one
    merged = []
    for i, r in enumerate(rows):
        if r["k"] not in ("got", "gave"):
            continue
        m = merged[-1] if merged else None
        if m and m["row"]["k"] == r["k"] and m["row"]["who"] == r["who"] and m["row"]["code"] == r["code"] \
                and r["t"] - m["last"] < 120:
            m["n"] += r["n"]
            m["last"], m["i"] = r["t"], i
            continue
        merged.append({"row": r, "n": r["n"], "last": r["t"], "i": i})
    parts = []
    for m in reversed(merged[-SHOW:]):
        r = m["row"]
        what = "%s ×%d" % (_ru(r["code"]), m["n"])
        if r["k"] == "got":
            parts.append("от %s — %s, %s, %s" % (_gen(r["who"]), what, _ago(now - m["last"]), _fate(r, rows[m["i"] + 1:], bag, now)))
        else:
            parts.append("ты → %s — %s, %s" % (_dat(r["who"]), what, _ago(now - m["last"])))
    return "Передачи за 3 ч (по журналу, не по памяти): " + "; ".join(parts) + "."
