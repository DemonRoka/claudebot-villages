"""Свои вещи после смерти (23.10: «целая куча вещей от смерти лежит не подобранной»; лаборатория «к железу»
15:48: Забава умерла от голода у костра, очнулась в центре и пошла за ягодами, а сумка лежала у костра — в мире
droppedItemsTimer=600, через 10 минут вещи исчезают).

Как игрок: очнулся — сначала бегом к месту смерти и собрать своё, пока не пропало. Кодом, без хода агента:
  - notice(): мод пишет «the bot died (Hunger) at x y z; its things are on the ground» — запомнить место, время и что было
    в сумке (последнее «bag: …» в событиях перед смертью, но не раньше прошлого возрождения); «came back to life» —
    места открыты (brain/deathloot.json);
  - каждое место смерти за TIMER помнится отдельно (25.11 «Проба», бойня в бурю: житель умирал по 30–40 раз у точки
    возрождения, одна запись на бота затиралась каждой новой смертью — настоящие вещи лежали у первого места, а тело
    ходило к последнему, с пустой сумкой); сначала — то, что пропадёт раньше;
  - deed(): дело распорядка/инстинкта «подобрать свои вещи у места смерти» — дойти и pickup (и своё брошенное оружие:
    pickup берёт свои копья, eng-glina caca2769); перебивает дела и приказы души (urgent), пока не вышло время;
  - не идти в монстров: пока буря «вот-вот»/бушует, пока у места или у тела враждебное существо замечено в последние
    DANGER_SEEN с, пока идёт бой — ждать (вещи помнятся, время идёт), как ждёт игрок за дверью;
  - после итога — сверка с сумкой (проверяющий): чего из бывшего в сумке нет — ещё заход шире, пока есть время; не
    вышло (далеко, нет пути, время кончилось) — честно агенту и строка соседу рядом;
  - agent_gate(): пока тело идёт за вещами, приказы телу от агента ждут (говорить можно), как у плана жилы. `stop` —
    пауза на HOLD с (агент видит опасность или хочет остановить тело — тело стоит), потом тело само вернётся за вещами,
    когда будет безопасно; бросить вещи совсем — только `stop вещи` (25.11: Haiku давал `stop` в бою, чтобы тело
    остановилось, и каждый такой `stop` молча бросал все вещи — у 6 из 7 погибших в бойне);
  - news(): к новости о смерти — «вещи у x y z, пропадут через ~10 мин; тело само идёт их подобрать».
Голод: умирающий от голода (< 10 %) с едой в сумке сперва ест (инстинкт eng-uroki), потом идёт за вещами.
"""
import geom
import json
import jsonio
import os
import re
import time

TIMER = 600                 # the world's droppedItemsTimer: things on the ground vanish after it
MARGIN = 30                 # a walk begun this close to the end is no use
FAR = 400                   # further than this from the place of death: not walked (said so, a neighbour asked)
TRIES = 3
HOLD = 90                   # s: the agent's plain `stop` holds the walk back this long (not drops it)
DANGER_SEEN = 60            # s: a hostile creature seen this recently near the place (or the body) — not walked
DANGER_NEAR = 16            # m
FIGHT_QUIET = 20            # s after a fight's end or a blow before walking back
EMPTY_AFTER_BACK = 120      # s: a death this soon after coming back with no bag word since — nothing was carried
MERGE = 4                   # m: spots this close are one walk
KEEP = 12                   # spots kept at most
DROP_WORDS = ("вещи", "бросить", "брось", "бросаю", "forget", "drop", "loot")
DIED_RX = re.compile(r"^the bot died(?: \(([^)]*)\))? at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
BACK_RX = re.compile(r"^the bot came back to life at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
BAG_RX = re.compile(r"\bbag: (.*?)(?:$|; next:|\)$)")
THROWN_RX = re.compile(r"thrown and lying near: ([^;(]*)")
from thresholds import SAT_LOOT_EAT as STARVING     # 0.10: under this, with food in the bag, it eats first (the survival tree's threshold)
OPEN = ("open", "going")


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "deathloot.json")


def load(data, bot):
    """The record: {"spots": [{t, pos, cause, before, state, tries, …}], "hold": until, …}. An old single-death record
    (before 25.11) is read as one spot."""
    d = jsonio.read(_path(data, bot), None, kind=dict)
    if d is None:
        return {"spots": []}
    if "spots" not in d:
        old = dict(d)
        d = {"spots": [old] if old.get("pos") else [], "told": old.get("told")}
    if not isinstance(d.get("spots"), list):
        d["spots"] = []
    return d


def save(data, bot, d):
    p = _path(data, bot)
    try:
        jsonio.write(p, d)
    except OSError:
        pass


def _bag_of(msg):
    """{code: n} of a «bag: a x2, b x1» list."""
    m = BAG_RX.search(msg or "")
    out = {}
    for part in (m.group(1).split(", ") if m else []):
        mm = re.match(r"([\w:\-]+) x(\d+)", part.strip())
        if mm:
            out[mm.group(1)] = out.get(mm.group(1), 0) + int(mm.group(2))
    return out


def _tail(data, bot, size=400000):
    return jsonio.tail(os.path.join(data, "claudebots", str(bot), "events.jsonl"), size=size, kind=dict)


def _last_bag(data, bot, before, window=900, since=0.0):
    """What the bag held before the death: the last «bag: …» in its events (within `window`, and not before `since` —
    the last coming back: what was carried before an earlier death lies at that earlier place)."""
    best, seen = {}, False
    for e in _tail(data, bot):
        msg = str(e.get("msg") or "")
        if "bag: " not in msg:
            continue
        if max(before - window, since) <= float(e.get("t") or 0) <= before:
            seen = True
            best = _bag_of(msg)
    return best, seen


def _spots(d):
    return [s for s in d.get("spots") or [] if isinstance(s, dict) and s.get("pos")]


def notice(data, bot, e):
    """The mod's word of its death or its coming back (an event of type «bot»): the record, or None."""
    if e.get("type") != "bot":
        return None
    msg = str(e.get("msg") or "")
    m = DIED_RX.match(msg)
    if m:
        t = float(e.get("t") or time.time())
        d = load(data, bot)
        last_back = max([float(s.get("back") or 0) for s in _spots(d)] + [0.0])
        before, seen = _last_bag(data, bot, t, since=last_back)
        thrown = THROWN_RX.search(msg)
        s = {"state": "dead", "t": round(t, 1), "cause": m.group(1) or "", "pos": [float(m.group(i)) for i in (2, 3, 4)],
             "before": before, "tries": 0}
        if thrown:
            s["thrown"] = thrown.group(1).strip()
        if not before and not thrown and not seen and last_back and t - last_back < EMPTY_AFTER_BACK:
            # Killed right after coming back, nothing taken since: the bag was empty — no walk for it.
            s.update(state="ended", how="empty", ended=round(t, 1), told=round(t, 1))
        d["spots"] = _prune(_spots(d) + [s], t)
        d.pop("told", None)
        save(data, bot, d)
        return d
    m = BACK_RX.match(msg)
    if m:
        d = load(data, bot)
        changed = False
        for s in _spots(d):
            if s.get("state") == "dead":
                s["state"], s["back"] = "open", round(float(e.get("t") or time.time()), 1)
                s["spawn"] = [float(m.group(i)) for i in (1, 2, 3)]
                changed = True
        if changed:
            save(data, bot, d)
        return d
    return None


def _prune(spots, now):
    """Spots whose things are gone for good and told long ago are let go. Every live spot (dead, open, going) is kept —
    the first death of a massacre holds the real bag, 30 empty deaths after it must not push it out; of the ended ones
    only the newest, up to KEEP in all."""
    live = [s for s in spots if s.get("state") in ("dead",) + OPEN]
    ended = [s for s in spots if s.get("state") not in ("dead",) + OPEN and now - float(s.get("t") or 0) < TIMER + 600]
    ended = ended[-max(0, KEEP - len(live)):] if len(live) < KEEP else []
    return sorted(live + ended, key=lambda s: float(s.get("t") or 0))


def left(s, now=None):
    """Seconds left before the things of a spot vanish."""
    return float(s.get("t") or 0) + TIMER - (now or time.time())


def _dist(a, b):
    return geom.dist3([float(v) for v in a[:3]], [float(v) for v in b[:3]]) if a and b else 1e9


def _open(d, now=None):
    """The spots still to walk to, what vanishes first first."""
    now = now or time.time()
    return sorted((s for s in _spots(d) if s.get("state") in OPEN and left(s, now) >= MARGIN), key=lambda s: float(s["t"]))


def danger(data, bot, s, here=None, now=None, tail=None):
    """Why the walk back to spot `s` waits now (words), or None: the storm on, a hostile creature seen near the place or
    the body lately, a fight just now — what a player sees from where they stand."""
    now = now or time.time()
    try:
        import stormwatch
        st = stormwatch.stage(data, bot, now)
        if st in stormwatch.DANGER:
            return "буря времени (%s)" % st
    except Exception:      # noqa: BLE001
        pass
    try:                    # a hostile night (29.11): the same creatures wait there; the things are fetched in the morning
        import nightwatch
        if nightwatch.hostile_night(data, bot):
            return "ночь — за вещами утром"
    except Exception:      # noqa: BLE001
        pass
    for e in reversed(tail if tail is not None else _tail(data, bot, 200000)):
        t = float(e.get("t") or 0)
        if now - t > DANGER_SEEN:
            break
        kind = e.get("type")
        if kind == "fight" or (kind == "hurt" and e.get("source") == "Entity"):
            if now - t <= FIGHT_QUIET:
                return "бой только что"
            continue
        if kind == "bot" and DIED_RX.match(str(e.get("msg") or "")) and _dist(_died_pos(e), s["pos"]) <= DANGER_NEAR \
                and float(e.get("t") or 0) > float(s.get("t") or 0) + 1:
            return "у этого места меня снова убили"
        if kind == "notice" and e.get("what") == "creature" and e.get("hostile") and isinstance(e.get("pos"), list):
            if _dist(e["pos"], s["pos"]) <= DANGER_NEAR or (here and _dist(e["pos"], here) <= DANGER_NEAR):
                return "рядом %s" % (e.get("name") or e.get("code") or "враждебное существо")
    return None


def _died_pos(e):
    m = DIED_RX.match(str(e.get("msg") or ""))
    return [float(m.group(i)) for i in (2, 3, 4)] if m else None


def _held(d, now=None):
    return float(d.get("hold") or 0) > (now or time.time())


def urgent(ctx):
    """Its things lie at the place of its death, there is time and it is safe: the instinct goes before the soul's order."""
    d = load(ctx.data, ctx.id)
    now = time.time()
    spots = _open(d, now)
    if not spots or _held(d, now):
        return False
    b = ctx.body() or {}
    if re.search(r"\bpickup\b|свои вещи", str(b.get("task") or "")):
        return False                        # it is at it already
    tail = _tail(ctx.data, ctx.id, 200000)          # (read once for all the spots)
    if all(danger(ctx.data, ctx.id, s, b.get("pos"), now, tail) for s in spots):
        return False
    return not _eat_first(ctx)


def _eat_first(ctx):
    """Starving (under STARVING) with food in the bag: eating comes first (the hunger instinct)."""
    b = ctx.body() or {}
    sat, smax = b.get("sat"), b.get("satMax")
    if sat is None or not smax or float(sat) >= STARVING * float(smax):
        return False
    try:
        import routine
        return bool(ctx.count(routine.FOOD.pattern))
    except Exception:      # noqa: BLE001
        return False


def deed(ctx, rt=None):
    """The routine's deed «to the place of death, pick up its things», or None."""
    import routine
    d = load(ctx.data, ctx.id)
    now = time.time()
    changed = False
    for s in _spots(d):
        if s.get("state") in OPEN and left(s, now) < MARGIN:
            _close(ctx.data, ctx.id, s, "time")
            changed = True
    here = (ctx.body() or {}).get("pos")
    if here:
        for s in _open(d, now):
            if _dist(here, s["pos"]) > FAR:
                _close(ctx.data, ctx.id, s, "far")
                changed = True
    if changed:
        d.pop("told", None)                         # (its end is news for the next turn)
        save(ctx.data, ctx.id, d)
    spots = _open(d, now)
    if not spots or _held(d, now) or _eat_first(ctx):
        return None
    why, s = None, None
    tail = _tail(ctx.data, ctx.id, 200000)
    for cand in spots:                              # the first that vanishes and is safe to walk to now
        w = danger(ctx.data, ctx.id, cand, here, now, tail)
        if not w:
            s = cand
            break
        why = why or w
    if s is None:
        if d.get("wait") != why:
            d["wait"], d["waitAt"] = why, round(now, 1)
            save(ctx.data, ctx.id, d)
        return None
    d.pop("wait", None)
    x, y, z = (int(round(v)) for v in s["pos"])
    r = 10 + 6 * int(s.get("tries") or 0)          # a wider look on each try: things roll and scatter
    order = {"do": "seq", "label": "свои вещи у места смерти", "steps": [
        {"do": "goto", "x": x, "y": y, "z": z, "near": 2, "optional": True},
        {"do": "pickup", "r": r}]}
    st = s["t"]

    def done(r_, c, msg, st=st):
        check(c.data, c.id, msg, st)

    def fail(r_, c, msg, st=st):
        dd = load(c.data, c.id)
        ss = _spot(dd, st)
        if ss is None:
            return
        ss["tries"] = int(ss.get("tries") or 0) + 1
        ss["last"] = (msg or "")[:200]
        if ss["tries"] >= TRIES or left(ss) < MARGIN:
            _close(c.data, c.id, ss, "failed")
        else:
            ss["state"] = "open"
        dd.pop("told", None)
        save(c.data, c.id, dd)
    s["state"] = "going"
    save(ctx.data, ctx.id, d)
    more = len(spots) - 1
    return routine.Deed("instinct-loot", "инстинкт: свои вещи у места смерти (пропадут через %d мин)%s" % (
        max(1, left(s, now) // 60), "; ещё мест: %d" % more if more else ""),
        ["raw", json.dumps(order, ensure_ascii=False)], night=True, done=done, fail=fail)


def _spot(d, t):
    return next((s for s in _spots(d) if abs(float(s.get("t") or 0) - float(t)) < 0.05), None)


def _bag_now(data, bot):
    s = jsonio.read(os.path.join(data, "claudebots", str(bot), "state.json"))
    if s is None:
        return {}
    b = s.get("bot") or {}
    out = {}
    for i in b.get("bag") or []:
        out[i.get("code") or ""] = out.get(i.get("code") or "", 0) + int(i.get("n") or 1)
    for h in ("right", "left"):
        v = (b.get("hands") or {}).get(h)
        if isinstance(v, str) and v.strip():
            out[v.split()[0]] = out.get(v.split()[0], 0) + 1
        elif isinstance(v, dict) and v.get("code"):
            out[v["code"]] = out.get(v["code"], 0) + int(v.get("n") or 1)
    return out


def missing(before, now):
    """{code: n} of what the bag held before the death and does not now (worn and eaten aside: that is the bag)."""
    return {c: n - now.get(c, 0) for c, n in before.items() if n - now.get(c, 0) > 0}


def check(data, bot, msg="", t=None):
    """After the pick-up at the spot of time `t` (the oldest open one if None): what was in the bag before that death,
    is it now? All — done; not all, time left — one more wider look; else — the end, said so. The open spots within
    reach of the same pick-up (MERGE m) are looked at the same way."""
    d = load(data, bot)
    spots = _open(d) if t is None else [s for s in [_spot(d, t)] if s is not None]
    if not spots:
        return
    walked = spots[0]
    bag = _bag_now(data, bot)
    for s in _spots(d):
        if s is not walked and not (s.get("state") in OPEN and _dist(s["pos"], walked["pos"]) <= MERGE):
            continue
        gone = missing(s.get("before") or {}, bag)
        s["tries"] = int(s.get("tries") or 0) + 1
        s["last"] = (msg or "")[:200]
        if not gone:
            _close(data, bot, s, "done")
        elif s["tries"] >= TRIES or left(s) < MARGIN:
            s["gone"] = gone
            _close(data, bot, s, "short")
        else:
            s["state"], s["gone"] = "open", gone
    d.pop("told", None)
    save(data, bot, d)


def _close(data, bot, s, how):
    """A spot ended (in the record the caller saves): done, or why not; the diary says so."""
    s["state"], s["how"], s["ended"] = "done" if how == "done" else "ended", how, round(time.time(), 1)
    if how == "empty":
        return
    where = "%d %d %d" % tuple(int(round(v)) for v in s.get("pos") or [0, 0, 0])
    try:
        import village
        if how == "done":
            village.diary_add(data, bot, "свои вещи у места смерти подобраны (%s)" % where)
        else:
            village.diary_add(data, bot, "не собрала свои вещи у места смерти (%s): %s" % (where, words(s)))
    except Exception:      # noqa: BLE001
        pass


def words(s):
    """Why the things of a spot were not all picked up, in words."""
    how = s.get("how")
    gone = ", ".join("%s ×%d" % kv for kv in list((s.get("gone") or {}).items())[:6])
    if how == "far":
        return "место смерти дальше %d м от места, где я ожил(а)" % FAR
    if how == "time":
        return "не успел(а): прошло больше %d минут, вещи исчезли" % (TIMER // 60)
    if how == "short":
        return "не нашлось: %s" % (gone or "часть вещей")
    if how == "dropped":
        return "сам(а) бросил(а) (stop вещи)"
    return "до места не дойти: %s" % (s.get("last") or "нет пути")


def news(data, bot, e):
    """A line for the death's news in its turn: where the things are, how long they last, what the body does."""
    d = load(data, bot)
    if e.get("type") != "bot":
        return None
    msg = str(e.get("msg") or "")
    spots = [s for s in _spots(d) if s.get("state") in ("dead",) + OPEN and left(s) > 0 and s.get("how") != "empty"]
    if not spots:
        return None
    where = "; ".join("%d %d %d (~%d мин)" % (tuple(int(round(v)) for v in s["pos"]) + (max(0, int(left(s) // 60)),))
                      for s in spots[:4])
    if DIED_RX.match(msg):
        return ("вещи лежат у мест смерти: %s — потом пропадут; очнёшься — тело само пойдёт их подобрать, когда там не "
                "будет монстров и бури (приказы телу подождут)." % where)
    if BACK_RX.match(msg):
        return ("тело пойдёт к местам смерти подбирать свои вещи: %s — как только там безопасно; приказы телу подождут, "
                "говорить можно. stop — пауза; бросить вещи совсем — stop вещи." % where)
    return None


def agent_gate(data, bot, args, free):
    """While the body goes for its things, the agent's orders to the body wait: (text, exit code) or None. `stop` holds
    the walk back for HOLD s (the body stops; it goes again once that is past and it is safe); `stop вещи` drops them."""
    if not args or args[0] in free:
        return None
    d = load(data, bot)
    spots = _open(d)
    if args[0] == "stop":
        if spots:
            if any(a.lower().strip(",.!") in DROP_WORDS for a in args[1:]):
                for s in spots:
                    s["last"] = "агент: stop вещи — вещи брошены"
                    _close(data, bot, s, "dropped")
                d.pop("hold", None)
            else:
                d["hold"], d["holdWhy"] = round(time.time() + HOLD, 1), "агент: stop"
                for s in spots:
                    if s.get("state") == "going":
                        s["state"] = "open"
            d.pop("told", None)
            save(data, bot, d)
        return None
    if not any(s.get("state") == "going" for s in spots) or _held(d):
        return None
    s = next(s for s in spots if s.get("state") == "going")
    return ("Тело сейчас идёт к месту смерти и подбирает свои вещи (пропадут через ~%d мин) — приказ телу не отдан. "
            "Говорить можно; как соберёт — тело снова твоё. Остановить на время — stop; бросить вещи совсем — stop вещи."
            % max(1, int(left(s) // 60)), 2)


def turn_line(data, bot):
    """The ends of the gatherings for the agent's next turn, once: «picked up all» or why not, and the neighbour to ask;
    while the walk back waits for safety — why it waits."""
    d = load(data, bot)
    if d.get("told"):
        return None
    ended = [s for s in _spots(d) if s.get("state") in ("done", "ended") and not s.get("told") and s.get("how") != "empty"]
    waiting = _open(d)
    if not ended and not (waiting and d.get("wait")):
        return None
    now = round(time.time(), 1)
    for s in ended:
        s["told"] = now
    d["told"] = now
    save(data, bot, d)
    parts = []
    for s in ended[-4:]:
        where = "%d %d %d" % tuple(int(round(v)) for v in s.get("pos") or [0, 0, 0])
        if s.get("how") == "done":
            parts.append("подобрал(а) свои вещи у места смерти (%s): всё, что было в сумке, снова при мне" % where)
        else:
            parts.append("свои вещи у места смерти (%s) собрать не вышло — %s" % (where, words(s)))
    if waiting and d.get("wait"):
        parts.append("за вещами у %s тело пойдёт, когда станет безопасно (сейчас: %s; пропадут через ~%d мин)" % (
            "%d %d %d" % tuple(int(round(v)) for v in waiting[0]["pos"]), d["wait"], max(0, int(left(waiting[0]) // 60))))
    line = "[вещи] " + "; ".join(parts) + "."
    if any(s.get("how") != "done" for s in ended):
        line += " Скажи честно тем, кто рядом (или старосте), и попроси подобрать, если они ближе."
    return line
