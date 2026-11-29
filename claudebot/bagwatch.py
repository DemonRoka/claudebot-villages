"""Что ушло из сумки по делу тела — словами агенту (24.11 «Тест-100», e6/e12/e13).

The body's own orders (the routine: a room in the bag, the yard's piles, a roast) take things out of the bag, and their end's
words do not always say so: «на складскую площадку: lay: skipped (placed 0 of 1 … I ran out of stick)» while the stick just
handed over by Добромир lay on the yard's pile — Отрада: «палки в сумке нет», Добромир: «по журналу отдал»; Велимир's roast
«stopped: replaced by order» with 11 bushmeat in the fire — «мясо из сумки пропало, и в журнале его нет».

Every event of the mod with «bag: …» is a look at the bag; between two looks, what a routine order's end shows gone (and its
words do not show handed, put or crafted) is said to the agent in one line of its next turn, with the order's own words
(where it went). Pure functions here; brains.Brain keeps the last look (Brain._bag_watch).

    parse(msg)            -> ({code: n}, {codes in the hands}) or None (no bag in the words)
    after_give(bag, msg)  -> the bag less what «gave X N code, …» handed over (a give's end has no bag)
    lost(before, after, hands) -> {code: n} gone from the bag (not what is in the hands now)
    line(lost, msg, label)     -> the words for the agent, or None
"""
import re

import items
import jsonio

BAG_RX = re.compile(r"\bbag: ([^|\n]*)$")
HAND_RX = re.compile(r"\bin hand ([a-z][a-z0-9\-]*)")
ROW_RX = re.compile(r"([a-z][a-z0-9\-:]*) x(\d+)")
GAVE_RX = re.compile(r"\bgave \S+ ((?:\d+ [a-z][a-z0-9\-:]*(?:, )?)+)")
FRESH = 15 * 60             # a look at the bag older than this says nothing of what a later order took
LEFT_RX = re.compile(r"left at the fire (-?\d+ -?\d+ -?\d+): ([^;|]*?) — not in the bag")
LAID_RX = re.compile(r"laid (\d+) from the bag onto piles: ([^;|)]*)")
FOOD_RX = items.FOOD_BAG_LOST


def _code(c):
    return str(c or "").split(":")[-1]


def parse(msg):
    """({code: n} of the bag, {codes in the hands}) as the words show them after «bag:», or None."""
    msg = str(msg or "")
    # The last «; bag:» is the order's own end; a step's clipped words may hold another («my bag is full (bag: …)»)
    at = msg.rfind("; bag: ")
    at = at + 2 if at >= 0 else (0 if msg.startswith("bag: ") else -1)
    m = BAG_RX.match(msg, at) if at >= 0 else None
    if not m:
        return None
    bag = {}
    for code, n in ROW_RX.findall(m.group(1)):
        bag[_code(code)] = bag.get(_code(code), 0) + int(n)
    hands = {_code(c) for c in HAND_RX.findall(msg[:at][-400:])}
    return bag, hands


def after_give(bag, msg):
    """The bag less what a give's words handed over («gave Лука 4 firewood»), or the bag as it was."""
    if not bag:
        return bag
    out = dict(bag)
    for m in GAVE_RX.finditer(str(msg or "")):
        for part in m.group(1).split(", "):
            mm = re.match(r"(\d+) (\S+)", part.strip())
            if mm and _code(mm.group(2)) in out:
                out[_code(mm.group(2))] = max(0, out[_code(mm.group(2))] - int(mm.group(1)))
    return out


def lost(before, after, hands=()):
    """{code: n} the bag had before and has fewer of now — not what is in the hands now."""
    if not before or after is None:
        return {}
    hands = set(hands or ())
    return {c: n - after.get(c, 0) for c, n in before.items() if n > after.get(c, 0) and c not in hands}


def gained(before, after):
    """{code: n} the bag has more of now than before."""
    if before is None or not after:
        return {}
    return {c: n - before.get(c, 0) for c, n in after.items() if n > before.get(c, 0)}


# ---- what the resident's own orders brought into the bag (24.11 «Тест-100» e20: Нечай's 18 cattail tops, cut by his own
# order for a basket, given away by the room in his bag 12 min later) ----

GATHER_KEEP = 60 * 60       # its own gathering is kept from the body's gives to neighbours for so long
OWNER_PREFIX = ("a", "c", "p")      # order ids: a — its agent, c — Claude by hand, p — the admin panel (ctl.py)


def owner_order(e):
    """The event is of an order its owner gave (its agent, Claude, the panel), not the body's own (r…, v…, lv…, wp-…)."""
    oid = str(e.get("id") or "")
    return e.get("type") == "task" and oid[:1] in OWNER_PREFIX and not oid.startswith(("lv",)) and oid[1:2].isdigit()


def _gpath(data, bot):
    import os
    return os.path.join(data, "claudebots", str(bot), "brain", "gathered.json")


def _gload(data, bot):
    return jsonio.read(_gpath(data, bot), {}, kind=dict)


def note_gathered(data, bot, got, t=None):
    """Adds what an owner's order brought ({code: n}) to brain/gathered.json; stale rows dropped. True when written."""
    import time
    if not got:
        return False
    now = float(t or time.time())
    rows = {}
    for c, r in _gload(data, bot).items():
        try:
            if now - float(r[0]) < GATHER_KEEP:
                rows[c] = [float(r[0]), int(r[1])]
        except (TypeError, ValueError, IndexError, KeyError):
            continue
    for c, n in got.items():
        was = rows.get(c)
        rows[c] = [round(now, 1), int(n) + (int(was[1]) if was else 0)]
    try:
        jsonio.write(_gpath(data, bot), rows)
    except OSError:
        return False
    return True


def gathered(data, bot, now=None):
    """{code: n} the resident's own orders brought into its bag within GATHER_KEEP."""
    import time
    now = now or time.time()
    out = {}
    for c, r in _gload(data, bot).items():
        try:
            if now - float(r[0]) < GATHER_KEEP:
                out[c] = int(r[1])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _ru(code):
    try:
        import scene
        return scene.ru_name(code) or code
    except Exception:      # noqa: BLE001
        return code


def line(gone, msg, label=""):
    """One line for the agent: what the body's own order took out of the bag and where it went (its own words), or None."""
    msg = str(msg or "")
    where = []
    m = LAID_RX.search(msg)
    if m:
        where.append("положено на кучи складской площадки (%s)" % m.group(2).strip())
    m = LEFT_RX.search(msg)
    if m:
        where.append("лежит в костре у %s (%s) — `roast take=true` заберёт" % (m.group(1), m.group(2).strip()))
    if not gone and not where:
        return None
    if re.search(r"\brot\b|гнил", msg + " " + str(label or "")):
        # food gone by a deed of rot: it spoiled in the bag (the game turns it into rot) and went to the compost as rot
        food = {c: n for c, n in gone.items() if FOOD_RX.search(c)}
        if food:
            gone = {c: n for c, n in gone.items() if c not in food}
            where.append("испортилось и ушло гнилью в компост: " + ", ".join("%s ×%d" % (_ru(c), n) for c, n in food.items()))
    what = ", ".join("%s ×%d" % (_ru(c), n) for c, n in sorted(gone.items(), key=lambda kv: -kv[1])[:6])
    return "%sиз сумки ушло по делу тела%s%s. Это сделало тело, не кто-то чужой: не ищи пропажу и не вини соседа." % (
        ("«%s» — " % label) if label else "", (": " + what) if what else "", ("; " + "; ".join(where)) if where else "")
