"""Проверка результата дела по изменениям, которые видит житель. Житель получает сводку недавних действий,
чтобы не повторять неудачный шаг в той же обстановке.

До сих пор итог дела распорядка — слова мода: «done» и шаблон `ok=`. Смотритель задним числом (раз в 30 мин) ловил
«туда-обратно ×N, каждая ходьба «сделано»» (overseer.pingpong, e490: Горазд 25.10 15:14–15:24 ~40 раз «вернуться на базу:
сумка полна» ↔ «подойти к центру чанка», а склад не брал); житель сам «сделано, но ничего не изменилось» не видел.

Здесь — сверка до/после по тому, что житель знает как игрок, без рентгена: своя сумка (что и сколько), руки (и износ
инструмента — им работали), жидкости в сосудах при себе, где стоит. Снимок «до» берёт Routine._start из состояния, по
которому распорядок выбрал дело; «после» — первое состояние, записанное модом после конца дела (settle ждёт его до 2,5 с).
Ожидание — по виду приказа (EXPECT): ходьба — сдвинулся; «сдать/отдать» — сумка убыла; «взять/собрать» — прибавилось;
«сделать/съесть/наполнить» — в сумке, руках или сосудах что-то стало иначе. Простой ответ «пусто здесь» (Deed.fine,
occupation.NOTHING, «already») — не провал и не успех: судит сам распорядок.

Итог:
- «без толку» (done, а мир тот же) — Routine.on_event ведёт дело как неудачу «ничего не изменилось: …» (её счёт, откладка,
  вопрос агенту на втором разе — как у шаблона ok=);
- то же дело из той же обстановки (место ±3 м, сумка, руки, сосуды) с тем же итогом — по кругу: на третьем разе за
  WINDOW (на втором, если оно и так без толку) оно отложено, пока обстановка та же (hold; release() снимает откладку, как
  только сумка или место стали иначе), не дольше HOLD, затем дольше с каждым кругом;
- последние дела с «сработало / без толку / не вышло / прервано» — rt.st["effects"] (панель: routine.plan_list),
  brain/effects.jsonl (журнал), строка агенту (recent_line: brains, без отдельных пробуждений).
"""
import hashlib
import json
import math
import os
import re
import time

import ctl

KEEP = 8                    # records in routine.json (the agent is shown the last LINE_N of them)
LINE_N = 6
LINE_FRESH = 40 * 60        # the agent's line shows deeds of the last 40 minutes only
WINDOW = 20 * 60            # repeats of a deed from the same situation looked for within this
SAME_AGAIN = 3              # runs from the same situation to the same end, this one counted: going round
SAME_AGAIN_NO = 2           # … when the run changed nothing at all
HOLD = 30 * 60              # a deed going round waits so long at most while the situation stays (longer each time)
HOLD_MAX = 4 * 3600
NEAR = 3.0                  # metres: the same place
MOVED = 2.0                 # metres: a walk that moved
STATE_WAIT = 4.0            # seconds the end's state may be waited for (the mod writes it every second)
STATE_AFTER = 0.25          # … written this long after the end at least: a write of the same second may predate it
STALE = 30                  # an end seen later than this (after a restart): no verdict
LOG_KEEP = 400              # lines of brain/effects.jsonl kept

WALK = {"goto", "travel", "walk", "go", "climb", "approach", "come", "home", "fishspot"}
OUT = {"store", "storeall", "putaway", "give", "sow", "plant", "feed"}
IN = {"take", "restock", "pickup", "forage", "harvest", "getfood", "roots", "digup", "stones", "flint", "firewood", "chop",
      "woodcut", "worms", "casts", "pan", "collect", "gather"}
CHANGE = {"craft", "tool", "form", "eat", "meal", "stew", "barrel", "rinse", "seq"}     # (not «raw»: any command of a module)
EXPECT = dict([(v, "walk") for v in WALK] + [(v, "out") for v in OUT] + [(v, "in") for v in IN] +
              [(v, "change") for v in CHANGE])
# The mod's plain answers «nothing to do here» (besides Deed.fine and occupation.NOTHING): no verdict of ours.
PLAIN = re.compile(r"\balready\b|nothing to |nothing (?:put|left|there)|\bno need\b|уже ", re.I)
HAND_DUR = re.compile(r"\((\d+)/\d+\)")


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def snapshot(state):
    """What the resident knows of itself: {"ts", "pos", "bag" {code: n}, "hands" {code: n}, "wear" {code: durability},
    "liq" {…}} — or None (out of the world)."""
    b = (state or {}).get("bot") or {}
    pos = b.get("pos")
    if not pos or not isinstance(pos, list) or len(pos) < 3:
        return None
    bag, hands, wear = {}, {}, {}
    for i in b.get("bag") or []:
        if not isinstance(i, dict):
            continue
        c = str(i.get("code") or "")
        if not c:
            continue
        bag[c] = bag.get(c, 0) + int(_num(i.get("n"), 1))
        if i.get("dur") is not None:
            wear[c] = wear.get(c, 0) + int(_num(i.get("dur")))
    for side, v in ((b.get("hands") or {}).items() if isinstance(b.get("hands"), dict) else ()):
        if isinstance(v, dict) and v.get("code"):
            c, n, dur = str(v["code"]), int(_num(v.get("n"), 1)), v.get("dur")
        elif isinstance(v, str) and v.strip():
            parts = v.split()
            c = parts[0]
            q = re.fullmatch(r"x(\d+)", parts[1]) if len(parts) > 1 else None
            n = int(q.group(1)) if q else 1
            m = HAND_DUR.search(v)
            dur = m.group(1) if m else None
        else:
            continue
        hands[c] = hands.get(c, 0) + n
        if dur is not None:
            wear["hand:" + c] = wear.get("hand:" + c, 0) + int(_num(dur))
    liq = b.get("heldLiquids") if isinstance(b.get("heldLiquids"), dict) else {}
    return {"ts": _num((state or {}).get("ts")), "pos": [round(_num(v), 1) for v in pos[:3]], "bag": bag, "hands": hands,
            "wear": wear, "liq": liq}


def sig(snap):
    """The situation, short: the place and a hash of what it carries (bag, hands, wear, vessels)."""
    if not snap:
        return None
    h = hashlib.md5(json.dumps([snap.get("bag"), snap.get("hands"), snap.get("wear"), snap.get("liq")],
                               sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
    return {"p": snap["pos"], "h": h}


def same(a, b):
    """Two situations alike: within NEAR metres (and two blocks up or down), carrying the very same."""
    if not a or not b or a.get("h") != b.get("h"):
        return False
    p, q = a.get("p") or [0, 0, 0], b.get("p") or [0, 0, 0]
    return math.dist([p[0], p[2]], [q[0], q[2]]) <= NEAR and abs(p[1] - q[1]) <= 2


def expect(argv):
    """The kind of change the order is for (EXPECT), or None: no verdict (a question, a rest, words, a walk's look)."""
    # `chop cancel=true` lets a hung felling go: nothing comes into the bag by it, and it is no failure for that (16.11 «Проба»,
    # e148: Гостомысл's «снять зависшую рубку» ×3 — «ничего не добавилось», the deed set aside, the felling stayed hung)
    if argv and str(argv[0]).lower() == "chop" and any(str(a).lower() in ("cancel=true", "cancel=1") for a in argv[1:]):
        return None
    return EXPECT.get(str((argv or [""])[0]).lower()) if argv else None


def _delta(a, b):
    """{code: change} of two {code: n}."""
    out = {}
    for c in set(a) | set(b):
        d = b.get(c, 0) - a.get(c, 0)
        if d:
            out[c] = d
    return out


def _words(d, limit=4):
    parts = sorted(d.items(), key=lambda kv: -abs(kv[1]))
    s = ", ".join("%s%d %s" % ("+" if n > 0 else "−", abs(n), c) for c, n in parts[:limit])
    return s + (" …" if len(parts) > limit else "")


def judge(kind, before, after, msg=""):
    """(worked, words): True — the change the order is for is there; False — not; None — can't tell (no kind, no
    snapshot, a plain answer «nothing here»)."""
    if not kind or not before or not after:
        return None, ""
    if PLAIN.search(msg or ""):
        return None, "простой ответ"
    bag = _delta(before.get("bag") or {}, after.get("bag") or {})
    hands = _delta(before.get("hands") or {}, after.get("hands") or {})
    wear = _delta(before.get("wear") or {}, after.get("wear") or {})
    liq = before.get("liq") != after.get("liq")
    p, q = before.get("pos") or [0, 0, 0], after.get("pos") or [0, 0, 0]
    moved = math.dist([p[0], p[2]], [q[0], q[2]])
    stuff = dict(bag)
    for c, n in hands.items():
        stuff[c] = stuff.get(c, 0) + n
    things = _words(stuff)
    if kind == "walk":
        if moved >= MOVED:
            return True, "сдвинулся на %d м" % round(moved)
        m = re.search(r"arrived at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)", msg or "")
        if m and math.dist([float(m.group(1)), float(m.group(3))], [p[0], p[2]]) <= NEAR:
            return None, "уже был там"
        return False, "не сдвинулся с места"
    if kind == "out":
        if any(n < 0 for n in stuff.values()):
            return True, "сумка: " + things
        return False, "сумка не убыла" + ("" if not stuff else " (" + things + ")")
    if kind == "in":
        if any(n > 0 for n in stuff.values()):
            return True, "сумка: " + things
        if wear:
            # (the tool worked — a felling whose logs the same skill carried to the stack: woodcut)
            return True, "износ инструмента" + ("; сумка: " + things if stuff else "")
        return False, "в сумке ничего не прибавилось" + ("" if not stuff else " (" + things + ")")
    # change: anything it carries otherwise (a craft, a meal, a vessel filled, a tool worn by the work)
    if stuff or liq or wear:
        return True, ("сумка: " + things) if stuff else ("сосуды" if liq else "износ инструмента")
    return False, "ничего не изменилось: сумка та же"


def state_after(data, bot, t_end, wait=STATE_WAIT):
    """The bot's state written after t_end (the mod writes it every second), waited for up to `wait` seconds — or None:
    none so fresh came, and an older one would judge the end by the bag before it. «Брод» №27 (01.11 16:5x): Будимир's
    craft ended 138.56 with 8 slantedroofing-thatch-east-free in the bag; a state written a moment earlier passed the
    old «ts ≥ end − 0.05», still without them — «ничего не изменилось: сумка та же»."""
    path = os.path.join(data, "claudebots", str(bot), "state.json")
    end = time.time() + max(0.0, wait)
    while True:
        s = ctl.read_json(path) or {}
        if _num(s.get("ts")) >= _num(t_end) + STATE_AFTER:
            return s
        if time.time() >= end:
            return None
        time.sleep(0.3)


def settle(rt, job, state, msg, t_end=None, wait=STATE_WAIT):
    """The world's verdict on a routine job that ended (Routine.on_event, Routine._start's answer at once). Records it,
    sets a deed going round aside while its situation stays. Returns (worked, words) — worked False: done, but the world
    did not change as the order is for (the caller counts it a failure)."""
    try:
        return _settle(rt, job, state, msg, t_end, wait)
    except Exception as ex:      # noqa: BLE001 — the check must never stop the routine
        try:
            rt.note("проверка итога: %s" % str(ex)[:120])
        except Exception:      # noqa: BLE001
            pass
        return None, ""


def _settle(rt, job, state, msg, t_end, wait):
    before = job.get("before")
    kind = expect(job.get("argv"))
    if not before or not kind:
        return None, ""
    msg = msg or ""
    now = time.time()
    if t_end and now - _num(t_end) > STALE:
        return None, ""                     # an end found after a restart (Routine.find_end): the world has moved on since
    ok_state = state in ("done", "ok")
    fine = (job.get("fine") and re.search(job["fine"], msg)) or _nothing(msg)
    words_off = bool(job.get("ok") and not re.search(job["ok"], msg))      # «ничего не вышло» by its own words (on_event)
    after = snapshot(state_after(rt.data, rt.id, t_end or now, wait)) if state != "stopped" else None
    worked, words = (None, "")
    if ok_state and not fine and not words_off:
        worked, words = judge(kind, before, after, msg)
    if state == "stopped":
        how = "прервано"
    elif fine:
        how = "пусто"
    elif not ok_state or words_off:
        how = "не вышло"
    else:
        how = {True: "да", False: "без толку", None: "?"}[worked]
    b, a = sig(before), sig(after)
    rec = {"t": round(now), "key": job.get("key"), "label": str(job.get("label") or job.get("key") or "")[:80],
           "how": how, "why": words or _short(msg), "b": b, "a": a}
    recs = rt.st.setdefault("effects", [])
    # Going round: the same deed from the same situation to the same end again (each «done» — e490's walks — or each
    # without effect); a run that failed or was cut short is the failure counts' business, not this.
    if b and a and how in ("да", "?", "без толку"):
        alike = [r for r in recs if r.get("key") == rec["key"] and now - r.get("t", 0) <= WINDOW
                 and r.get("how") in ("да", "?", "без толку", "по кругу") and same(r.get("b"), b) and same(r.get("a"), a)]
        need = SAME_AGAIN_NO if how == "без толку" else SAME_AGAIN
        if len(alike) + 1 >= need:
            rec["how"] = "по кругу"
            rec["why"] = "%d-й раз отсюда с тем же итогом (%s)" % (len(alike) + 1, words or _short(msg))
            _hold(rt, job, b, now)
    recs.append(rec)
    del recs[:-KEEP]
    _log(rt, job, rec, state, msg)
    if rec["how"] == "по кругу" and worked is not False:
        return None, rec["why"]             # done as done — it is held, not failed
    return worked, words


def _nothing(msg):
    try:
        import occupation
        return bool(occupation.NOTHING.search(msg or ""))
    except Exception:      # noqa: BLE001
        return False


def _short(msg):
    return re.split(r"[;.] (?:in hand|bag:)", str(msg or ""))[0][:100]


def _hold(rt, job, b, now):
    """The deed waits while the situation stays (release() lets it go once it changes), HOLD at most, longer each round."""
    key = job.get("key")
    holds = rt.st.setdefault("effect-hold", {})
    last = holds.get(key) or {}
    n = int(last.get("n") or 0) + 1 if now - _num(last.get("until")) < 2 * 3600 else 1
    until = now + min(HOLD_MAX, HOLD * 2 ** (n - 1))
    holds[key] = {"sit": b, "until": round(until), "n": n, "label": str(job.get("label") or key)[:80]}
    aside = rt.st.setdefault("aside", {})
    aside[key] = max(aside.get(key, 0), until)
    rt.note("по кругу: «%s» — отсюда с тем же итогом уже не раз; пока здесь всё так же, не берусь (до %s)" % (
        job.get("label") or key, time.strftime("%H:%M", time.localtime(until))))


def release(rt, state):
    """The deeds held for going round whose situation is no more — it carries other things now (bag, hands, vessels):
    their aside dropped, the deed may come again (the routine's tick, before it picks). Not the place: the hold is set
    where the deed ended, and going away and back with the same bag is the very round (stand 01.11: a walk held at the
    chunk's centre was let go at once, and the round went on)."""
    holds = rt.st.get("effect-hold") or {}
    if not holds:
        return []
    now = time.time()
    cur = sig(snapshot(state))
    out = []
    for key, h in list(holds.items()):
        if _num(h.get("until")) <= now:
            continue                            # (kept: the next round's hold is longer)
        if cur is None or (h.get("sit") or {}).get("h") == cur.get("h"):
            continue
        aside = rt.st.setdefault("aside", {})
        if abs(_num(aside.get(key)) - _num(h.get("until"))) <= 1:
            aside.pop(key, None)                # (an aside set by others since — longer — stays)
        h["until"] = round(now)
        out.append(key)
    return out


def held(rt, now=None):
    """[(key, label)] of the deeds held now for going round."""
    now = time.time() if now is None else now
    return [(k, h.get("label") or k) for k, h in (rt.st.get("effect-hold") or {}).items() if _num(h.get("until")) > now]


def _log(rt, job, rec, state, msg):
    path = os.path.join(rt.data, "claudebots", str(rt.id), "brain", "effects.jsonl")
    line = {"t": rec["t"], "key": rec["key"], "label": rec["label"], "do": (job.get("argv") or [""])[0],
            "state": state, "effect": rec["how"], "why": rec["why"], "msg": _short(msg)}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        if os.path.getsize(path) > 200 * 1024:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()[-LOG_KEEP:]
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines)
    except OSError:
        pass


MARK = {"да": "✓", "без толку": "✗", "по кругу": "✗", "не вышло": "✗", "прервано": "…", "пусто": "·", "?": "·"}


def recent(data, bot, n=LINE_N, fresh=LINE_FRESH):
    """The last deeds of the routine with their verdicts (rt.st["effects"]), freshest last."""
    st = ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "routine.json")) or {}
    now = time.time()
    return [r for r in st.get("effects") or [] if now - _num(r.get("t")) <= fresh][-n:]


def recent_line(data, bot):
    """One line for the agent's turn (brains): the body's last deeds, did they work, and the rule — or ""."""
    recs = recent(data, bot)
    if not recs:
        return ""
    bits = ["%s «%s» — %s%s" % (MARK.get(r.get("how"), "·"), r.get("label"), r.get("how"),
                                ": " + r["why"] if r.get("why") and r.get("how") != "да" else
                                (" (%s)" % r["why"] if r.get("why") else "")) for r in recs]
    bad = any(r.get("how") in ("без толку", "по кругу", "не вышло") for r in recs)
    return ("Последние дела тела (по тому, что видно: сумка, место): " + "; ".join(bits) + "." +
            (" Что не сработало, не повторяй так же в той же обстановке — сначала измени что-то (место, сумку) или "
             "возьмись за другое." if bad else ""))
