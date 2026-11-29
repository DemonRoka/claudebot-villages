"""An honest `wait`: what it is, what the clock and the fires say, and a way out of waiting turn after turn.

19.11 «Проба» e229: a resident stood by the fire at night, sending `wait` every 13 s for ten minutes («Ждать — готово» each
time) for a pit kiln that had 20–40 minutes to burn; another read «ещё около 22 мин» that «did not shrink» and wrote to the
overseer «не знаю, идёт ли время при ожидании»; a third got «the morning came: it is 8.4 o'clock» at 21:01 — the game's
hour against the wall clock of the event lines, which the resident could not tell apart. The mod's `wait` is five seconds
of real time and nothing else (WaitSkill): it speeds nothing up, and the resident was told neither the game's hour nor
how long the night and the fire have really left. Now the order's answer and the done event say it.

22.11, the audit's A2 (waits were 7 % of all commands, the body standing through each): the body's `wait` is only a few
seconds of standing. A long one or a second one soon after is not sent — waiting itself is `ждать <чего>` (waitfor.py),
which leaves the body at work. (Until then a repeated short wait was stretched to a minute.)

    clock_words(data)               → «игровое время ~22:40, ночь; рассвет (6:00) через ~15 мин настоящих»
    fires_words(data, bot)          → «ямная печь …: ещё около 22 мин (до 19:51)» of the village's burning works
    prepare(order, data, bot, path) → (the order, the note for its answer), or (None, why it is not sent)
    gate(args, path)                → why a typed `wait …` will not be sent, or None (bot.py, before it touches the body)
    done_words(data, bot=None)      → the line the done event of a wait carries
"""
import os
import time

import jsonio

DAWN, DUSK = 6.0, 20.0         # the hours rest and the night's end go by (Night.cs WakeAt, scene.daytime_words)
FRESH = 180                    # seconds: the calendar line (admin-players.json) older than this is not trusted
SHORT = 30                     # a wait of this many seconds or more is waiting, not standing: not sent
AGAIN = 180                    # seconds after a sent wait in which another one is not sent
USE_WAITFOR = ("не отправлено: жди через `ждать <чего>` (имя, утро, 10 мин, печь) — тело тем временем работает, а "
               "событие само разбудит тебя, когда дождёшься; `wait` — только постоять несколько секунд.")


def _read(path):
    return jsonio.read(path)


def calendar(data, now=None):
    """(the game's hour now, game seconds a real second, whether the calendar runs) from the admin bridge's calendar line,
    carried on to `now` by the speed; None when the line is missing or old."""
    now = time.time() if now is None else now
    p = _read(os.path.join(data, "admin-players.json")) or {}
    cal = p.get("cal") or {}
    ts, hour, speed = p.get("ts"), cal.get("hour"), cal.get("speed")
    if not isinstance(ts, (int, float)) or not isinstance(hour, (int, float)) or not isinstance(speed, (int, float)) \
            or speed <= 0 or now - ts > FRESH:
        return None
    run = cal.get("run") is not False
    h = (hour + ((now - ts) * speed / 3600.0 if run else 0.0)) % 24.0
    return h, float(speed), run


def _hm(h):
    h %= 24.0
    m = int(round((h - int(h)) * 60))
    return "%d:%02d" % ((int(h) + (m // 60)) % 24, m % 60)


def _real(game_hours, speed):
    """Real seconds of so many game hours."""
    return game_hours * 3600.0 / speed


def _span(sec):
    m = int(round(sec / 60.0))
    return "меньше минуты" if m < 1 else "%d мин" % m if m < 120 else "%d ч %d мин" % (m // 60, m % 60)


def clock_words(data, now=None):
    """The game's hour and the time left to dawn (at night) or dusk (by day), in real minutes too; "" when unknown."""
    c = calendar(data, now)
    if c is None:
        return ""
    h, speed, run = c
    if h >= 22 or h < 4:
        name = "ночь"
    elif h < DAWN:
        name = "раннее утро, светает"
    elif h < 12:
        name = "утро"
    elif h < 17:
        name = "день"
    elif h < DUSK:
        name = "вечер"
    else:
        name = "поздний вечер, темнеет"
    if not run:
        return "Игровое время %s (%s), но календарь сейчас стоит (в мире никого нет или время остановлено): ни ночь, ни печь не идут." % (_hm(h), name)
    if DAWN <= h < DUSK:
        ahead, what = DUSK - h, "темноты (%d:00)" % DUSK
    else:
        ahead, what = (DAWN - h) % 24.0, "рассвета (%d:00)" % DAWN
    game = "%d ч %02d мин" % (int(ahead), int(round((ahead - int(ahead)) * 60)) % 60)
    return ("Игровое время %s (%s) — это часы игры, а не часы в строках событий. До %s ещё %s игровых = %s настоящих "
            "(игровой час ≈ %s настоящих)." % (_hm(h), name, what, game, _span(_real(ahead, speed)), _span(_real(1, speed))))


def short_clock(data, now=None, ahead=True):
    """One clause: «22:40 по игровым часам, до рассвета ещё ~15 мин настоящих»; "" when unknown. ahead=False: the hour
    alone — the scene's «Сейчас» (22.11: a countdown to dawn in every night turn read as a reason to wait for it; the
    minutes are told to an explicit `ждать утро` / `wait`)."""
    c = calendar(data, now)
    if c is None:
        return ""
    h, speed, run = c
    if not run:
        return "%s по игровым часам, календарь стоит" % _hm(h)
    if not ahead:
        return "%s по игровым часам" % _hm(h)
    if DAWN <= h < DUSK:
        ahead, what = DUSK - h, "темноты"
    else:
        ahead, what = (DAWN - h) % 24.0, "рассвета"
    return "%s по игровым часам, до %s ещё ~%s настоящих" % (_hm(h), what, _span(_real(ahead, speed)))


def fires_words(data, bot, now=None, limit=3):
    """What still burns in the resident's village — each fire's time left in real minutes and the clock time it is done."""
    now = time.time() if now is None else now
    try:
        import works
        rows = works.of_village(data, bot)
    except Exception:      # noqa: BLE001
        return ""
    out = []
    for w in rows:
        if w.get("state") != "burning" or not w.get("until"):
            continue
        left = float(w["until"]) - now
        if left <= 0:
            continue
        out.append((left, "%s %s: ещё около %d мин (до %s)%s" % (
            works.KIND_RU.get(w.get("kind"), w.get("kind")), ",".join(str(v) for v in w["pos"]), max(1, int(left // 60)),
            time.strftime("%H:%M", time.localtime(float(w["until"]))),
            (" — %s" % w["what"]) if w.get("what") and w.get("kind") == "kiln" else "")))
    out.sort(key=lambda x: x[0])
    return "; ".join(t for _, t in out[:limit])


def seconds(order):
    """The seconds a wait asks for: sec=, or a bare number («wait 120» means it, though the mod would stand 5)."""
    for v in (order.get("sec"), order.get("text")):
        try:
            if v:
                return float(v)
        except (ValueError, TypeError):
            pass
    return 5.0


def refusal(order, recent_path, now=None):
    """Why this `wait` is not sent: it is long, or one went out within AGAIN (recent-orders.json: an order with no id was
    never sent — the body was busy), else None."""
    now = time.time() if now is None else now
    if seconds(order) >= SHORT:
        return USE_WAITFOR
    for r in _read(recent_path) or []:
        if r.get("do") == "wait" and r.get("id") and now - float(r.get("t") or 0) < AGAIN:
            return USE_WAITFOR
    return None


def gate(args, recent_path, now=None):
    """bot.py, before a `wait` ends an occupation as any order to the body would: the refusal of the typed words, or None."""
    if args[:1] != ["wait"]:
        return None
    order, skip = {}, False
    for a in args[1:]:
        if skip:
            skip = False
        elif a in ("--wait", "--say"):
            skip = True
        elif a.startswith("sec="):
            order["sec"] = a[4:]
        else:
            order.setdefault("text", a)
    return refusal(order, recent_path, now)


def prepare(order, data, bot, recent_path, now=None):
    """The agent's `wait`: (the order, the note it is answered with), or (None, why it is not sent). A wait is real
    seconds of standing and nothing more."""
    now = time.time() if now is None else now
    why = refusal(order, recent_path, now)
    if why:
        return None, why
    parts = ["Ожидание — просто %d с настоящего времени стоя на месте: ночь, печь и всё остальное идут своим ходом и "
             "от него не ускоряются." % seconds(order)]
    clock = clock_words(data, now)
    if clock:
        parts.append(clock)
    fires = fires_words(data, bot, now)
    if fires:
        parts.append("Горит: %s." % fires)
    return order, " ".join(parts)


def done_words(data, bot=None, now=None):
    """The line a finished wait's event carries for the resident's next turn."""
    parts = ["ждал на месте, ничего не изменилось и не ускорилось (ожидание — только секунды настоящего времени)"]
    clock = clock_words(data, now)
    if clock:
        parts.append(clock)
    if bot is not None:
        fires = fires_words(data, bot, now)
        if fires:
            parts.append("Горит: %s." % fires)
    return " ".join(parts)
