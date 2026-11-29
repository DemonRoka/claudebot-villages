"""Who follows whom among the residents — and no circle of followers.

19.11 «Проба» e235/e236: Лука follow Марфа, Марфа follow Лука, Василиса follow Марфа; Путята follow Гостомысл and Гостомысл
follow Путята. Each walks after the one who walks after him, so nobody goes anywhere — and the player's «рыбачить на восток»
or «к соснам» stands undone for hours. A body does not know the leader of another body, so the order's send (ctl.send) keeps
a small book: `claudebots/follow-links.json` {bot id: {to, id, t, minutes}}, checked against the follower's own events (an
order that ended is no link). A follow whose target is — directly or by a chain of live follows — following the follower
is refused with words who leads; the scene tells each one whom it follows and who follows it.

Only residents are in the book: a follow after a player ends at the player, a player is no part of a circle."""
import os
import re
import time

import jsonio

LINKS = "follow-links.json"
OPEN_STATES = ("accepted", "started", "progress")
NO_END = 3600               # a follow with no minutes= is trusted this long without its events (its end got lost)
YOUNG = 600                 # a link this young stands before its first event came
TAIL = 262144


def _read(path, default=None):
    return jsonio.read(path, default)


def _path(data):
    return os.path.join(data, "claudebots", LINKS)


def _norm(word):
    return re.sub(r"[^a-zа-яё0-9]", "", str(word or "").lower().replace("ё", "е"))


def residents(data):
    """[{id, name}] from bots.json."""
    d = _read(os.path.join(data, "claudebots", "bots.json"), {}) or {}
    return [{"id": int(b["id"]), "name": str(b.get("name") or "")} for b in d.get("bots") or [] if b.get("id") is not None]


def resident(data, word, bots=None):
    """The resident a word names (a name in any case, a nick's first four letters like ctl's «за Богумилой»), or None."""
    w = _norm(word)
    if not w:
        return None
    bots = residents(data) if bots is None else bots
    for b in bots:
        n = _norm(b["name"])
        if n and n == w:
            return b
    for b in bots:
        n = _norm(b["name"])
        if n and len(w) >= 4 and n[:4] == w[:4]:
            return b
    return None


def _task_state(data, bot_id, oid):
    """The last state of one order in the bot's events (its tail), or None if it is not there."""
    path = os.path.join(data, "claudebots", str(bot_id), "events.jsonl")
    last = None
    for e in jsonio.tail(path, size=TAIL, kind=dict):
        if e.get("type") == "task" and e.get("id") == oid:
            last = e.get("state")
    return last


def alive(data, bot_id, link, now=None):
    now = time.time() if now is None else now
    if not isinstance(link, dict) or not link.get("to"):
        return False
    age = now - float(link.get("t") or 0)
    minutes = float(link.get("minutes") or 0)
    if age > (minutes * 60 + 120 if minutes else NO_END):
        return False
    st = _task_state(data, bot_id, link.get("id")) if link.get("id") else None
    if st is None:
        return age <= YOUNG
    return st in OPEN_STATES


def live_links(data, now=None):
    """{follower id: link} of the follows still going."""
    book = _read(_path(data), {}) or {}
    return {int(k): v for k, v in book.items() if str(k).isdigit() and alive(data, int(k), v, now)}


def record(data, bot_id, to, oid, minutes=None, now=None):
    """A follow of a resident after another is noted; a follow of anyone else (a player) clears the bot's link."""
    book = _read(_path(data), {}) or {}
    target = resident(data, to)
    key = str(int(bot_id))
    if target:
        book[key] = {"to": target["name"], "id": oid, "t": time.time() if now is None else now,
                     "minutes": minutes or 0}
    elif key in book:
        del book[key]
    else:
        return
    _write(data, book)


def clear(data, bot_id):
    """The bot's link ended by another order of its own (a stop, a goto): out of the book."""
    book = _read(_path(data), {}) or {}
    if str(int(bot_id)) in book:
        del book[str(int(bot_id))]
        _write(data, book)


def _write(data, book):
    try:
        jsonio.write(_path(data), book)
    except OSError:
        pass


def circle(data, bot_id, to, links=None):
    """The names that make a circle if bot_id follows `to`: [to, next, … , me] — or None.

    Walks from the target along live follows; reaching the follower closes it. A circle that does not hold the follower
    (others only) is not this order's doing: it stops at the first name seen twice."""
    links = live_links(data) if links is None else links
    bots = residents(data)
    me = next((b for b in bots if b["id"] == int(bot_id)), None)
    t = resident(data, to, bots)
    if not me or not t:
        return None
    chain, seen = [t], set()
    cur = t
    while cur["id"] not in seen and len(chain) < 30:
        if cur["id"] == me["id"]:
            return [b["name"] for b in chain]
        seen.add(cur["id"])
        nxt = links.get(cur["id"])
        if not nxt:
            return None
        n = resident(data, nxt.get("to"), bots)
        if not n:
            return None
        chain.append(n)
        cur = n
    return None


def refusal(data, bot_id, order):
    """The words that a follow closing a circle is refused with, or None."""
    if order.get("do") != "follow":
        return None
    to = order.get("player") or order.get("to")
    if not to:
        return None
    me = next((b for b in residents(data) if b["id"] == int(bot_id)), None)
    t = resident(data, to)
    if me and t and t["id"] == me["id"]:
        return "нельзя: за собой не ходят"
    ring = circle(data, bot_id, to)
    if not ring:
        return None
    names = ring[:-1] if me and ring[-1] == me["name"] else ring
    if len(names) == 1:
        who = "%s уже идёт за тобой" % names[0]
    else:
        who = "по цепочке за тобой уже идут: " + ", ".join(
            "%s (за %s)" % (a, b) for a, b in zip(names, names[1:] + ["тобой"]))
    return ("нельзя: %s — ходить друг за другом по кругу нельзя, никто так не дойдёт. Ведёшь ты: иди к цели сам "
            "(go / travel / своё дело), они пойдут следом" % who)


def words(data, bot_id):
    """One line for the scene: whom this resident follows and who follows it (live follows only), or ''."""
    try:
        links = live_links(data)
        bots = residents(data)
        me = next((b for b in bots if b["id"] == int(bot_id)), None)
        if not me:
            return ""
        out = []
        mine = links.get(me["id"])
        if mine:
            out.append("Ты идёшь следом за %s: пока не передумал — ведёт он." % mine.get("to"))
        behind = [str(v.get("to") and next((b["name"] for b in bots if b["id"] == k), "")) for k, v in links.items()
                  if (resident(data, v.get("to"), bots) or {}).get("id") == me["id"]]
        behind = [n for n in behind if n]
        if behind:
            out.append("За тобой идут: %s — ведёшь ты, их ждать не нужно, иди к цели." % ", ".join(behind))
        return " ".join(out)
    except Exception:      # noqa: BLE001 — the scene goes on without it
        return ""
