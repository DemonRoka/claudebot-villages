"""`ждать <чего>`: what a resident waits for, held by the code while its body works on (22.11, the audit's A2).

The audit of «Проба» 19–21.11: `wait` was 7 % of all commands, in rows of up to 21, and the body stood through each. Now
the resident says WHAT it waits for; nothing is sent to the mod and no occupation is touched, so the idle machinery
(«потом», the work giver, idle hands, the menu) has the body as ever. One record in brain/waitfor.json:

    <name>               that one comes within NEAR m or speaks to the resident (already near: a word of theirs)
    утро | рассвет       the resident's morning by the game's hour (soul.MORNING, the same moment as «[утро]»)
    <N> мин              so many real minutes
    печь | яму | процесс the first of its own burning works (works.json, a parked goal's: parked.py) is ready or out

A wait ends once: what was awaited, or its time (DEFAULT_MIN real minutes; a longer one when the thing's own end is known
to be later; MAX_MIN at most) gives one clock event that wakes a turn, and the record is gone.

    command(data, bot, words, kv)    → the answer of `ждать …`; ValueError — why not (handles_wait.py)
    check(data, bot, now, e)         → the clock event of a wait that ended, or None (brains._awaited: every 10 s, and at
                                       once on a line said to it or a work's «ready»); no wait — one small read
    line(data, bot)                  → «Ждёшь: …» for the turn, "" when none
"""
import math
import os
import re
import time

import jsonio

FILE = "waitfor.json"
NEAR = 8.0                  # metres: «came up»
AWAY = 12.0                 # metres: one who stood near at the start went off — coming up again counts
DEFAULT_MIN, MAX_MIN = 20, 60
ETA_SPARE = 3               # minutes past a known end (a kiln's, the dawn's) before «не дождался»
DAY_ENDS = 17.0             # from this game hour on «утро» is the next one
FRESH = 30                  # seconds: an older state.json says nothing (the server down: the wait holds)

STOP = ("стоп", "stop", "отмена", "хватит", "не")
MORNING_WORDS = ("утро", "утра", "утром", "рассвет", "рассвета")
UNITS = {"минуту": 1, "полчаса": 30, "час": 60}
WORKS = {("печь", "печи", "печку", "обжиг", "обжига"): ("kiln", "bloomery"),
         ("ямную", "ямная", "ямной"): ("kiln",),
         ("яму", "яма", "ямы"): ("kiln", "charcoal"),              # (residents call a pit kiln «яма» too)
         ("угольную", "угольная", "угольной", "уголь"): ("charcoal",),
         ("процесс", "процессы", "процесса"): ("kiln", "charcoal", "bloomery")}
FILLER = ("пока", "до", "когда", "подойдёт", "подойдет", "придёт", "придет", "ответит", "догорит", "готова")
STATE_RU = {"ready": "готова", "out": "погасла", "gone": "выгорела"}
FORMS = "`ждать <имя>`, `ждать утро`, `ждать 10 мин`, `ждать печь` (или яму, процесс); снять — `ждать стоп`"


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def _read(p):
    return jsonio.read(p)


def read(data, bot):
    """The wait that is on, or None."""
    w = _read(path(data, bot))
    return w if isinstance(w, dict) and w.get("kind") and w.get("until") else None


def _write(data, bot, w):
    """w written, or with None the wait taken off; False when the file would not let (Windows: being read just then)."""
    p = path(data, bot)
    if w is not None:
        try:
            jsonio.write(p, w, retries=4, pause=0.02)
            return True
        except PermissionError:
            return False
    for _ in range(5):
        try:
            if os.path.exists(p):
                os.remove(p)
            return True
        except OSError:
            time.sleep(0.02)
    return False


def _still(data, bot, w):
    """The wait looked at is still the one on (the agent's process may have put another in its place meanwhile)."""
    cur = read(data, bot)
    return cur is not None and cur.get("id") == w.get("id")


def _bots(data):
    return (_read(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []


def _state(data, bot, bots=None):
    entry = next((b for b in (_bots(data) if bots is None else bots) if str(b.get("id")) == str(bot)), {})
    rel = entry.get("state") or "claudebots/%d/state.json" % int(bot)
    return _read(os.path.join(data, *rel.split("/"))) or {}


def _minutes(sec):
    return max(1, int(math.ceil((sec - 1.0) / 60.0)))       # (a second over is no minute more: «1 мин», not «2»)


# ---- what is waited for ----

def _duration(text):
    """(the text without its «N мин» at the end, N or None)."""
    last = text.rsplit(" ", 1)
    if last[-1] in UNITS and not (len(last) > 1 and last[0][-1:].isdigit()):     # («час», but «2 часа», «1 час»: by the number)
        return (last[0] if len(last) > 1 else ""), UNITS[last[-1]]
    m = re.search(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*(мин\w*|м|min|час\w*|ч)?\.?$", text, re.I)
    if not m:
        return text, None
    hours = (m.group(2) or "").lower().startswith("ч")
    return text[:m.start()].strip(), float(m.group(1).replace(",", ".")) * (60 if hours else 1)


def _work_kinds(words):
    """The kinds of works these words name — all of them must be such words —, or ()."""
    out = set()
    for w in words:
        found = next((kinds for names, kinds in WORKS.items() if w in names), None)
        if not found:
            return ()
        # «ямную печь», «угольную яму»: the narrower of the two words
        out = (out & set(found) or out | set(found)) if out else set(found)
    return tuple(sorted(out))


def _people(data, bot, state, bots):
    """[(name, the resident's id or None)]: whom one may wait for — the residents, the players known to the server."""
    out = [(str(b["name"]), b.get("id")) for b in bots if b.get("name") and str(b.get("id")) != str(bot)]
    players = [p.get("name") for p in state.get("players") or []]
    players += [p.get("name") for p in (_read(os.path.join(data, "admin-players.json")) or {}).get("players") or []]
    try:
        import presence
        players += [x.get("name") for x in presence.sessions(data)]
    except Exception:      # noqa: BLE001 — no journal of sessions: who is in the game, then
        pass
    names = {n.casefold() for n, _ in out}
    for n in players:
        if n and str(n).casefold() not in names:
            names.add(str(n).casefold())
            out.append((str(n), None))
    return out


def _person(said, people):
    """The one of `people` this word calls, in a case of it too («ждать <имя в винительном>») or in other letters, or None."""
    import ctl
    said = said.strip(" @,.!").casefold()

    def bare(w):                            # without the case's ending of one letter
        return re.sub(r"[аеёиоуыэюяьй]$", "", w) if len(w) > 3 else w

    def sound(w):
        s = ctl.name_skeleton(w)
        return s if len(s) >= 3 else w

    for same in (lambda n: n.casefold() == said,
                 lambda n: bare(n.casefold()) == bare(said),
                 lambda n: sound(n) in (sound(said), sound(said[:-1]))):
        found = [p for p in people if same(p[0])]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _distance(data, w, state):
    """Metres to the one waited for, or None (not in the world, not known)."""
    try:
        me = (state.get("bot") or {}).get("pos")
        if w.get("who") is not None:
            other = _state(data, w["who"])
            if time.time() - float(other.get("ts") or 0) > FRESH:
                return None
            pos = (other.get("bot") or {}).get("pos")
        else:
            pos = next((p.get("pos") for p in state.get("players") or []
                        if str(p.get("name")).casefold() == str(w.get("name")).casefold()), None)
        return math.dist([float(v) for v in me[:3]], [float(v) for v in pos[:3]]) if me and pos else None
    except (TypeError, ValueError):
        return None


def _hour(state):
    import soul
    return soul.hour_of(state)


def _is_morning(hour):
    import soul
    return hour is not None and soul.MORNING <= hour < DAY_ENDS


def _to_morning(data, hour, now):
    """Real seconds till the morning, or None (the calendar not known or standing)."""
    import soul
    import waitnote
    cal = waitnote.calendar(data, now)
    if cal is None or not cal[2]:
        return None
    return ((soul.MORNING - (cal[0] if hour is None else hour)) % 24.0) * 3600.0 / cal[1]


def _own_works(data, bot, kinds, now):
    """The resident's own works of these kinds that burn now: the mod's (works.json) and its parked goals'."""
    import parked
    import works
    found = [dict(kind=r.get("kind"), pos=r["pos"], until=r.get("until") or 0, mod=True)
             for r in works.of_bot(data, bot) if r.get("state") == "burning"]
    for g in parked.rows(data, bot):
        found += [dict(kind=w.get("kind"), pos=w.get("pos"), until=w.get("until") or 0, mod=bool(w.get("mod")))
                  for w in g.get("works") or [] if isinstance(w.get("pos"), list)]
    out = {}
    for w in found:
        key = (w["kind"], tuple(int(v) for v in w["pos"]))
        if w["kind"] in kinds and key not in out and parked.state(data, bot, w, now) == "burning":
            out[key] = w
    return list(out.values())


def _work_words(w):
    import works
    return "%s у %d,%d" % (works.KIND_RU.get(w.get("kind"), w.get("kind")), int(w["pos"][0]), int(w["pos"][2]))


def what_words(w):
    kind = w.get("kind")
    if kind == "person":
        return "%s — %s" % (w.get("name"), "слова тебе" if w.get("near") else "подойдёт или заговорит")
    if kind == "morning":
        return "утро"
    if kind == "timer":
        return "%d мин" % w.get("minutes", 0)
    return " или ".join(_work_words(x) for x in w.get("works") or [])


def _same(a, b):
    """The same thing waited for, for as long (a work is its kind and place: the mod moves its `until`)."""
    def key(w):
        return (w.get("kind"), w.get("name"), w.get("asked"),
                sorted((x["kind"], list(x["pos"])) for x in w.get("works") or []))
    return key(a) == key(b)


def line(data, bot, now=None):
    """The turn's one line while a wait is on."""
    now = time.time() if now is None else now
    w = read(data, bot)
    if not w:
        return ""
    return "Ждёшь: %s (ещё %s%d мин; снять — ждать стоп)." % (
        what_words(w), "" if w["kind"] == "timer" else "до ", _minutes(w["until"] - now))


# ---- the command ----

def command(data, bot, words, kv=None, now=None):
    """`ждать …`. ValueError: what is wrong, in the resident's Russian."""
    now = time.time() if now is None else now
    text = " ".join(str(w) for w in words).strip(" '\"")
    low = text.lower().split()
    cur = read(data, bot)
    if low and low[0] in STOP:
        if not cur:
            return "Ты ничего не ждёшь."
        if not _write(data, bot, None):
            raise ValueError("ожидание не снялось — повтори `ждать стоп`")
        return "Больше не ждёшь: %s." % what_words(cur)
    asked = (kv or {}).get("мин")
    if not low and asked is None:
        return (line(data, bot, now) or "Ты ничего не ждёшь.") + " Можно: %s." % FORMS
    while low and low[0] in FILLER:
        low, text = low[1:], text.split(None, 1)[1] if " " in text else ""
    while low and low[-1] in FILLER:
        low, text = low[:-1], text.rsplit(None, 1)[0] if " " in text else ""
    text, minutes = _duration(text)
    if asked is not None:
        try:
            minutes = float(asked)
        except (TypeError, ValueError):
            raise ValueError("мин=<число минут>")
    capped = minutes is not None and minutes > MAX_MIN
    if minutes is not None:
        minutes = max(1, min(MAX_MIN, int(math.ceil(minutes))))

    bots = _bots(data)
    state = _state(data, bot, bots)
    low = text.lower().split()
    kinds = _work_kinds(low)
    w, eta, notes = {}, None, []
    if not low:
        if minutes is None:
            raise ValueError("чего ждать? %s" % FORMS)
        w = dict(kind="timer")
    elif all(x in MORNING_WORDS for x in low):
        hour = _hour(state)
        if _is_morning(hour):
            raise ValueError("утро уже наступило — сейчас день (%d:%02d игрового времени)" % (int(hour), int(hour % 1 * 60)))
        w = dict(kind="morning")
        eta = _to_morning(data, hour, now)
    elif kinds:
        burning = _own_works(data, bot, kinds, now)
        if not burning:
            raise ValueError("твоего такого сейчас ничего не горит (что готово и что идёт — `процессы`); просто срок — "
                             "`ждать 10 мин`")
        w = dict(kind="work", works=burning)
        ends = [float(x["until"]) - now for x in burning if float(x["until"]) > now]
        eta = min(ends) if ends else None
    else:
        who = _person(text, _people(data, bot, state, bots))
        if not who:
            raise ValueError("не знаю, кого или чего ждать: «%s». Можно: %s" % (text[:40], FORMS))
        w = dict(kind="person", name=who[0], who=who[1])
        d = _distance(data, w, state)
        w["near"] = d is not None and d <= NEAR
        if who[1] is None and d is None:
            notes.append("%s сейчас не в игре." % who[0])
    w["asked"] = minutes

    if cur and _same(cur, w) and cur["until"] > now:
        # said again (the waits came in rows): the same wait, its time is not begun anew
        return "Уже так и есть. " + line(data, bot, now)

    if minutes is None:
        minutes = DEFAULT_MIN if eta is None else max(DEFAULT_MIN, _minutes(eta) + ETA_SPARE)
        if minutes > MAX_MIN:
            minutes = MAX_MIN
            notes.append("Это позже, чем через %d мин: тогда разбужу и скажу, как дела." % MAX_MIN)
    elif capped:
        notes.append("Дольше %d мин не ждут." % MAX_MIN)
    w.update(id="%.6f" % now, since=round(now, 1), minutes=minutes, until=round(now + minutes * 60, 1))
    if not _write(data, bot, w):
        raise ValueError("ожидание не записалось — повтори")
    if cur:
        notes.insert(0, "Прежнее ожидание снято: %s." % what_words(cur))
    return " ".join([line(data, bot, now),
                     "Тело свободно и работает; событие разбудит тебя, повторять не нужно."] + notes)


# ---- the end of a wait ----

def _tag(data, bot, met):
    female = any(b.get("female") for b in _bots(data) if str(b.get("id")) == str(bot))
    return "[%sдождал%s]" % ("" if met else "не ", "ась" if female else "ся")


def _spoke(w, e, now):
    """The event is a line of the one waited for, said to the resident since the wait began."""
    if not e or e.get("type") != "chat" or not e.get("toBot") or float(e.get("t") or now) < w["since"] - 1:
        return False
    if w.get("who") is not None:
        return str(e.get("fromBot")) == str(w["who"])
    return not e.get("fromBot") and str(e.get("from")).casefold() == str(w.get("name")).casefold()


def _met(data, bot, w, state, now, e):
    """What happened, in words, when the awaited thing did; else None."""
    kind = w["kind"]
    if kind == "timer":
        return "прошло %d мин." % w["minutes"] if now >= w["until"] else None
    if kind == "person":
        if _spoke(w, e, now):
            return "%s говорит тебе: «%s»" % (w["name"], " ".join(str(e.get("text") or "").split())[:120])
        d = _distance(data, w, state)
        if w.get("near"):
            # (only seen further off: one look that did not read their state is no going away — and then no coming up)
            if d is not None and d > AWAY and _still(data, bot, w):
                w["near"] = False           # went off: coming up again will count
                _write(data, bot, w)
        elif d is not None and d <= NEAR:
            return "%s рядом, в %d м." % (w["name"], round(d))
        return None
    if kind == "morning":
        hour = _hour(state)
        return "утро: %d:%02d игрового времени." % (int(hour), int(hour % 1 * 60)) if _is_morning(hour) else None
    import parked
    for x in w.get("works") or []:
        if parked.state(data, bot, x, now) == "done":
            import works
            r = next((r for r in works.rows(data) if r.get("kind") == x["kind"] and r["pos"] == x["pos"]), {})
            return "%s — %s." % (_work_words(x), STATE_RU.get(r.get("state"), "догорела"))
    return None


def _missed(data, w, state, now):
    """How it stands when the time ran out."""
    if w["kind"] == "person":
        d = _distance(data, w, state)
        return ("рядом, но молчит" if d is not None and d <= NEAR else
                "сейчас в %d м" % round(d) if d is not None else "не видно в мире")
    if w["kind"] == "morning":
        import waitnote
        return waitnote.short_clock(data, now) or "утра ещё нет"
    left = [float(x.get("until") or 0) - now for x in w.get("works") or []]
    left = [x for x in left if x > 0]
    return "ещё горит, около %d мин" % _minutes(min(left)) if left else "ещё горит"


def check(data, bot, now=None, e=None):
    """The one event of a wait that ended now (the wait is cleared with it), or None. e: what the resident just heard."""
    w = read(data, bot)
    if not w:
        return None
    now = time.time() if now is None else now
    state = _state(data, bot)
    heard = w["kind"] == "person" and _spoke(w, e, now)
    if not heard and (now - float(state.get("ts") or 0) > FRESH or not state.get("bot")):
        return None                         # no body in the world to wake for: the wait holds
    got = _met(data, bot, w, state, now, e)
    if got:
        msg = "%s %s" % (_tag(data, bot, True), got)
    elif now >= w["until"]:
        what = w["name"] if w["kind"] == "person" else what_words(w)
        msg = "%s %s за %d мин: %s." % (_tag(data, bot, False), what, w["minutes"], _missed(data, w, state, now))
    else:
        return None
    if not _still(data, bot, w) or not _write(data, bot, None):
        return None                         # replaced or stopped meanwhile — or not cleared: no event twice
    return {"type": "clock", "soul": "awaited", "wait": w["kind"], "t": now, "msg": msg}
