"""What a resident holds back — «придержу»: the owner's own word that the code's gives leave a thing alone.

20.11 «Проба» e247: Забава told Гостомысл «бревно не дам сейчас, эти брёвна для дома игрока» — and the board's want (заявка 392)
gave it to him a few minutes later, the routine not knowing she had changed her mind; the same with Ульяна's flint, which she
had said was for the player's shovel. A word spoken is no state of the body: nothing in the queue read it.

`придержать <что>[:сколько] ['зачем'] [минут=N]` (handles_stock.py) writes `claudebots/N/brain/holds.json`; the code's own
gives (the routine's wants, the supper, an errand's give — every give not sent by the agent or the panel) are checked against
it at the point of sending (ctl.send) and when the routine looks for what it can spare (routine.gives): the thing is kept
back, to the number or whole, until it is let go, its time is up, or the owner gives it itself (its own order always goes).
"""
import os
import time

import jsonio

FILE = "holds.json"
TTL_MIN = 180               # a hold without minutes= lasts this long: a word is not forever
MAX_ROWS = 12
CODE_PREFIXES = ("a", "p", "c", "o")      # who is not «the code»: the agent's own order, the panel, a console, the overseer


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", FILE)


def _read(data, bot):
    return jsonio.read(_path(data, bot), [], kind=list)


def load(data, bot, now=None):
    """[{what, n, why, until}] of the live holds (n 0 — the whole of it)."""
    now = time.time() if now is None else now
    return [r for r in _read(data, bot) if isinstance(r, dict) and r.get("what") and float(r.get("until") or 0) > now]


def _save(data, bot, rows):
    jsonio.write(_path(data, bot), rows)


def code_of(word):
    """The code part a word or code stands for (as the stores' census looks it up): «бревно» → log-placed-."""
    import stocks
    return stocks.normalize(str(word or ""))


def hold(data, bot, what, n=0, why="", minutes=None, now=None):
    """A thing held back: n of it (0 — all). One row per thing: said again, it is the new word. Returns the row."""
    now = time.time() if now is None else now
    key = code_of(what)
    rows = [r for r in load(data, bot, now) if r["what"].lstrip("=") != key.lstrip("=")]
    if len(rows) >= MAX_ROWS:
        raise ValueError("уже %d строк: сначала сними ненужное (придержать снять <что>)" % len(rows))
    row = {"what": key, "n": max(0, int(n or 0)), "why": str(why or "")[:80],
           "until": round(now + 60 * float(minutes or TTL_MIN)), "t": round(now)}
    _save(data, bot, rows + [row])
    return row


def release(data, bot, what, now=None):
    """The hold on a thing let go. True if there was one."""
    key = code_of(what)
    rows = load(data, bot, now)
    left = [r for r in rows if r["what"].lstrip("=") != key.lstrip("=")]
    if len(left) == len(rows):
        return False
    _save(data, bot, left)
    return True


def _bag(data, bot):
    out = {}
    b = (jsonio.read(os.path.join(data, "claudebots", str(bot), "state.json"), {}, kind=dict)).get("bot") or {}
    for i in b.get("bag") or []:
        if i.get("code"):
            out[str(i["code"])] = out.get(str(i["code"]), 0) + int(i.get("n") or 1)
    for h in (b.get("hands") or {}).values():
        if isinstance(h, dict) and h.get("code"):
            out[str(h["code"])] = out.get(str(h["code"]), 0) + int(h.get("n") or 1)
    return out


def _matches(code, key):
    import stocks
    return stocks.matches(code, key)


def kept(data, bot, code, have=None, now=None):
    """How many pieces of `code` the resident holds back now (0 — none; all of `have` for a whole hold)."""
    rows = [r for r in load(data, bot, now) if _matches(code, r["what"])]
    if not rows:
        return 0
    if have is None:
        have = _bag(data, bot).get(code, 0)
    return max(have if not r["n"] else r["n"] for r in rows)


def _wanted(order):
    """[(code, n)] a give order hands over."""
    import handover
    try:
        return handover._wanted(order)
    except Exception:      # noqa: BLE001 — no reading: nothing to judge
        return []


def blocks(data, bot, order, now=None):
    """The words why a give of the code's own cannot go (a held thing), or None. The agent's own give is not asked."""
    if order.get("do") != "give" or os.environ.get("CLAUDEBOT_ID_PREFIX", "c") in CODE_PREFIXES:
        return None
    live = load(data, bot, now)
    if not live:
        return None
    bag = _bag(data, bot)
    for code, n in _wanted(order):
        for r in live:
            if not _matches(code, r["what"]):
                continue
            have = sum(v for c, v in bag.items() if _matches(c, r["what"]))
            held = have if not r["n"] else r["n"]
            if have - max(1, int(n or 1)) < held:
                return ("придержано: %s%s — слово владельца, заявки и распорядок это не отдают (до %s)"
                        % (r["what"].lstrip("=~"), " — " + r["why"] if r.get("why") else "",
                           time.strftime("%H:%M", time.localtime(r["until"]))))
    return None


def own_give_note(data, bot, order, now=None):
    """A line for the agent that gives what it holds back by itself, or ''. Its order goes: the hold is its own word."""
    if order.get("do") != "give":
        return ""
    live = load(data, bot, now)
    for code, _n in _wanted(order):
        for r in live:
            if _matches(code, r["what"]):
                return ("(ты придерживаешь %s — отдаёшь сам(а): это твоё решение; придержанное остаётся придержанным для "
                        "заявок, снять — `придержать снять %s`)" % (r["what"].lstrip("=~"), r["what"].lstrip("=~")))
    return ""


def words(data, bot, now=None):
    """The holds in one line for the agent, or ''."""
    rows = load(data, bot, now)
    if not rows:
        return ""
    return "; ".join("%s%s%s до %s" % (r["what"].lstrip("=~"), (" ×%d" % r["n"]) if r["n"] else " (всё)",
                                       (" — " + r["why"]) if r.get("why") else "",
                                       time.strftime("%H:%M", time.localtime(r["until"]))) for r in rows)
