"""«Пошёл к шахте» — а тело стоит (e476, 23.10 22:50 Клод, бот 1 «Нашего»).

Игрок: «Клод, иди копать дальше». Агент ответил «Я пошёл к шахте игрока, на гематит (505555 82 507898)» и дал
`descend` к месту в 7338 м; мод отказал сразу («walk over the land to it first»), а агент за 9 минут этого не увидел:
часовой предел ходов был выбран (45 из 40), провал ждал в очереди, пока не написал смотритель. Тогда он дал `travel`
(телепорт Центральная → Узловая) и к 23:01 стоял у входа.

Здесь кодом, без модели:
  - gate(): `descend` дальше DESCEND_FAR по земле — не уходит, агенту в том же ходу: спуск — только у места, сначала
    `travel x,z` (сам идёт через телепорты), у входа — descend (как игрок: сначала дойти, потом спускаться);
  - said(): его слова (say/tell, итог хода) «пошёл/иду/спускаюсь …» — обещание дороги, запомнено (brain/going.json);
  - review(): через GRACE после обещания — начат ли путь: его приказ дороги (goto, travel, seq, descend …) принят и не
    упал, или тело занято приказом. Нет — одно событие «проверка дела» с фактами (какой приказ упал и почему, где тело,
    как дойти); оно срочное (urgent): будит и сверх часового предела ходов, как слово игрока.
Ошибка проверки ничего не держит.
"""
import json
import jsonio
import math
import os
import re
import time

DESCEND_FAR = 64            # Descend.cs DescendMaxDist: farther the mod refuses the descent
GRACE = 60                  # seconds after the words for the walk's order to be given and taken
SINCE = 180                 # its orders this long before the words count (the order may come first in the same turn)
TTL = 1800                  # a promise older than this is forgotten
MOVE = {"goto", "go", "travel", "seq", "descend", "come", "follow", "portal", "walk", "route", "climb", "scout"}
GO_RX = re.compile(r"\b(?:пош[её]л|пошла|пошли|ид[уёе]м?|выхожу|выдвигаюсь|направляюсь|отправляюсь|спускаюсь|бегу|"
                   r"двинулс[яь]|двигаюсь|возвращаюсь|топаю)\b[^.!?]{0,40}?\b(?:к|ко|на|в|во|до|домой|обратно|туда|"
                   r"сюда|наверх|вниз)\b", re.I)       # (a way somewhere: «иду спать» is no walk)
NOT_RX = re.compile(r"\bне\s+(?:\w+\s+)?(?:пош|ид[уёе]|выхож|спуска|могу)|\b(?:позже|завтра|утром|вечером|когда|если|"
                    r"как\s+только)\b|\bчто\s+(?:я\s+)?(?:пош|ид[уёе])", re.I)   # («сказал, что иду к пруду»: told, not said)
# e14 (12.11 Проба): Лука «Иду к грядкам у пруда», 8 s later `stop` and «понял, это было для Марфы, я остановился у
# центра» — and at 18:09 the check still asked him «дойди или честно скажи», so he said it a second time. Words that take
# the walk back end the promise; so does a walk the agent stopped with its own order.
STAY_RX = re.compile(r"\b(?:останов\w*|стою|стоим|остаюсь|никуда)\b|\bне\s+(?:\w+\s+)?(?:пош|ид[уёе]|дош)", re.I)
OWN_STOP_RX = re.compile(r"\bstopped by order a\d+")


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "going.json")


def _read(p):
    return jsonio.read(p)


def _save(data, bot, going):
    p = _path(data, bot)
    try:
        if going is None:
            if os.path.exists(p):
                os.remove(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(going, f, ensure_ascii=False)
    except OSError:
        pass


def _entry(data, bot):
    for b in (_read(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []:
        if str(b.get("id")) == str(bot):
            return b
    return {}


def state_path(data, bot):
    return os.path.join(data, *(_entry(data, bot).get("state") or "claudebots/%s/state.json" % bot).split("/"))


def events_path(data, bot):
    return os.path.join(data, *(_entry(data, bot).get("events") or "claudebots/%s/events.jsonl" % bot).split("/"))


def _body(data, bot):
    return (_read(state_path(data, bot)) or {}).get("bot") or {}


def _place(args):
    """x, y, z of a descend's words (x= y= z=, pos=[x,y,z], or three numbers), or None."""
    kv = dict(a.split("=", 1) for a in args[1:] if "=" in a)
    try:
        if kv.get("pos"):
            v = [float(s) for s in re.split(r"[ ,]+", kv["pos"].strip("[] ")) if s]
            return v[:3] if len(v) >= 3 else None
        if kv.get("x") and kv.get("z"):
            return [float(kv["x"]), float(kv.get("y") or 0), float(kv["z"])]
        nums = [float(a) for a in re.split(r"[ ,]+", " ".join(a for a in args[1:] if "=" not in a)) if a]
        return nums[:3] if len(nums) >= 3 else None
    except ValueError:
        return None


def gate(data, bot, args):
    """Text for the agent (the order is not given), or None: a descent to a place far over the land; a walk by memory
    (`at=память:N`) to a far place seen long ago — soulmem.trip_gate, once."""
    if args and any(str(a).lower().startswith("at=памят") for a in args[1:]):
        try:
            import soulmem
            return soulmem.trip_gate(data, bot, args)
        except Exception:      # noqa: BLE001 — the check failed: the order goes as before
            return None
    if not args or args[0] != "descend":
        return None
    goal = _place(args)
    pos = _body(data, bot).get("pos")
    if not goal or not pos:
        return None
    far = math.dist([pos[0], pos[2]], [goal[0], goal[2]])
    if far <= DESCEND_FAR:
        return None
    return ("descend не отдан: до места %d м, а спуск — только рядом с ним (до %d м). Сначала дойди: "
            "python bot.py travel %d,%d — сам идёт через телепорты и пешком (итог придёт событием); у входа — descend. "
            "Игроку не говори «пошёл», пока travel не принят." % (far, DESCEND_FAR, goal[0], goal[2]))


# ---- «стою здесь, жду тебя» — and the body walks off (23.11 «Проба» e273) ----
# 16:18 Лука to Марфа «Стою здесь, в доме собраний, жду тебя с бревном» — true that moment; in the same turn `restock
# plank-maple` took him to the store, then the occupation to the north. Марфа came to an empty house. A word to wait is
# kept like a word to go: an order that takes the body away is not given at the first try, and a body that went off anyway
# is told the truth (one event: where it said it waits, where it is, that the one awaited goes there).
WAIT_RX = re.compile(r"\b(?:жду|подожду|ожидаю|буду\s+ждать)\s+(?:\w+\s+){0,2}?(?:тебя|вас|здесь|тут|на\s+месте)\b|"
                     r"\b(?:стою|остаюсь)\s+(?:\w+\s+){0,1}?(?:здесь|тут|на\s+месте)\b", re.I)   # («буду здесь через час»: no wait)
NOT_WAIT_RX = re.compile(r"\bне\s+(?:\w+\s+)?(?:жду|подожду|стою|остаюсь|буду)|\b(?:завтра|утром|вечером|потом)\b", re.I)
STAY_TTL = 900              # s: a word to wait holds so long (then the one awaited is late, and the body may go)
STAY_OFF = 10.0             # m: farther than this from where it said it waits — it went off
STAY_MOVES = MOVE | {"restock", "storeall", "putaway", "getfood", "занятие", "поход", "explore", "gather", "forage",
                     "chop", "dig", "mine", "hunt"}


def _stay_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "staying.json")


def _save_stay(data, bot, rec):
    p = _stay_path(data, bot)
    try:
        if rec is None:
            if os.path.exists(p):
                os.remove(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
    except OSError:
        pass


def staying(data, bot, now=None):
    """The word to wait that holds now ({at, words, to, pos}), or None."""
    rec = _read(_stay_path(data, bot))
    now = time.time() if now is None else now
    if not rec or now - float(rec.get("at") or 0) > STAY_TTL:
        return None
    return rec


def _wait_words(text):
    for s in re.findall(r"[^.!?\n]+[.!?]*", str(text or "")):
        s = s.strip()
        if not s.endswith("?") and WAIT_RX.search(s) and not NOT_WAIT_RX.search(s) and not GO_RX.search(s):
            return s
    return None


def _came(data, rec, pos_of):
    """The one awaited stands by it now (a resident by its state; a player by the server's list of them)."""
    to = str(rec.get("to") or "").lower()
    if not to:
        return False
    here = rec.get("pos") or []
    if here and rec.get("bot") is not None:     # a player: by the players its body sees (state.json «players»)
        for pl in (_read(state_path(data, rec["bot"])) or {}).get("players") or []:
            p = pl.get("pos")
            if str(pl.get("name") or "").lower() == to and p:
                return math.dist([p[0], p[2]], [here[0], here[2]]) <= STAY_OFF
    for b in (_read(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []:
        name = str(b.get("name") or "").lower()
        if name and (name == to or name[:4] == to[:4]):
            p = pos_of(b)
            return bool(p and here) and math.dist([p[0], p[2]], [here[0], here[2]]) <= STAY_OFF
    return False


def stay_gate(data, bot, args, now=None):
    """An order that takes the body away soon after its word to wait for someone: not given at the first try (the same
    order again goes). Text for the agent, or None."""
    if not args or args[0] not in STAY_MOVES:
        return None
    now = time.time() if now is None else now
    rec = staying(data, bot, now)
    if not rec or rec.get("gated"):
        return None
    to = str(rec.get("to") or "").lower()
    target = " ".join(str(a) for a in args[1:]).lower()
    if to and args[0] in ("follow", "come", "go", "goto") and to[:4] in target:
        return None                         # (to the one awaited: that is the meeting, not walking off)
    rec["gated"] = round(now, 1)
    _save_stay(data, bot, rec)
    who = rec.get("to") or "тот, кого ждёшь,"
    return ("не отдано: в %s ты сказал(а) %s«%s» — с этим приказом тело уйдёт, и %s придёт к пустому месту. Подожди "
            "(`ждать %s`) или сперва скажи, куда уходишь и когда вернёшься. Всё же идти — отдай тот же приказ ещё раз."
            % (time.strftime("%H:%M", time.localtime(rec["at"])), (rec["to"] + " ") if rec.get("to") else "",
               rec.get("words", "")[:120], who,
               rec.get("to") or "<имя>"))


def stay_review(data, bot, now=None):
    """A word to wait and the body gone off from that place: one event with where it is now, else None."""
    rec = staying(data, bot, now)
    if not rec:
        if os.path.exists(_stay_path(data, bot)):
            _save_stay(data, bot, None)
        return None
    now = time.time() if now is None else now
    here = rec.get("pos") or []
    pos = _body(data, bot).get("pos") or []
    if not here or not pos:
        return None
    if _came(data, rec, lambda b: ((_read(os.path.join(data, *str(b.get("state") or "").split("/"))) or {}).get("bot")
                                   or {}).get("pos") if b.get("state") else None):
        _save_stay(data, bot, None)         # the one awaited came: the word is kept
        return None
    off = math.dist([pos[0], pos[2]], [here[0], here[2]])
    if off <= STAY_OFF:
        return None
    _save_stay(data, bot, None)
    who = rec.get("to") or ""
    return {"type": "deed", "t": round(now, 1),
            "msg": "в %s ты сказал(а) %s«%s» у %d %d, а тело ушло оттуда — сейчас в %d м, у %d %d. %s идёт к прежнему "
                   "месту. Вернись туда или скажи, где ты теперь." % (
                       time.strftime("%H:%M", time.localtime(rec["at"])), (who + " ") if who else "",
                       rec.get("words", "")[:120], here[0], here[2], off, pos[0], pos[2],
                       (who or "Тот, кого ты ждёшь,"))}


def said(data, bot, text, now=None, to=None):
    """Its words promise a walk («пошёл к шахте», «иду к тебе», «спускаюсь к жиле»): remembered for review(). A word to
    wait («стою здесь, жду тебя») — for stay_gate() and stay_review()."""
    try:
        w = _wait_words(text) if to is not None else None   # (only words said: say/tell; not the turn's summary)
        if w:
            pos = _body(data, bot).get("pos")
            whom = str(to or "").strip().lstrip("@")
            if whom.lower() in ("near", "all", "все", "") or whom.lower().startswith("place:"):
                m = re.match(r"^\s*([A-Za-zА-Яа-яЁё0-9_]{2,24})\s*,", str(text or ""))
                whom = m.group(1) if m else ""
            if pos:
                _save_stay(data, bot, {"at": round(time.time() if now is None else now, 1), "words": w[:160], "bot": bot,
                                       "to": whom or None, "pos": [round(float(v), 1) for v in pos[:3]]})
    except Exception:      # noqa: BLE001 — the walk's check goes on
        pass
    back = False
    for s in re.findall(r"[^.!?\n]+[.!?]*", str(text or "")):
        s = s.strip()
        if s.endswith("?") or not GO_RX.search(s) or NOT_RX.search(s):
            back = back or (not s.endswith("?") and bool(STAY_RX.search(s)))
            continue                        # (a question, «не иду», «пойду утром», «если …»: no promise now)
        now = time.time() if now is None else now
        _save(data, bot, {"at": round(now, 1), "words": s[:160]})
        return True
    if back and os.path.exists(_path(data, bot)):
        _save(data, bot, None)              # «я остановился», «не дошёл, стою у центра»: the walk taken back in words
    return False


def _orders(events, since):
    """Its own walk orders since then: {id: (do, last state, msg)}."""
    out = {}
    for e in events:
        if e.get("type") != "task" or not str(e.get("id", "")).startswith("a") or float(e.get("t") or 0) < since:
            continue
        oid = str(e["id"])
        do = e.get("do") or (out.get(oid) or ("",))[0]
        if do not in MOVE:
            continue
        out[oid] = (do, e.get("state"), str(e.get("msg") or ""))
    return out


def _events(path, since, tail=400000):
    return [e for e in jsonio.tail(path, size=tail, kind=dict) if float(e.get("t") or 0) >= since]


def review(data, bot, busy=False, now=None, events=None):
    """A promise of a walk with no walk begun: one event for its next turn (urgent), else None."""
    going = _read(_path(data, bot))
    if not going:
        return None
    now = time.time() if now is None else now
    at = float(going.get("at") or 0)
    if now - at > TTL:
        _save(data, bot, None)
        return None
    if busy or now - at < GRACE:
        return None
    b = _body(data, bot)
    if b.get("task"):
        _save(data, bot, None)              # the body works at an order: on its way (or doing what it said)
        return None
    if events is None:
        events = _events(events_path(data, bot), at - SINCE)
    orders = _orders(events, at - SINCE)
    if any(st in ("done", "ok") for _do, st, _m in orders.values()):
        _save(data, bot, None)              # it went (and came)
        return None
    if any(st in ("accepted", "started", "progress") for _do, st, _m in orders.values()):
        return None                         # (still on its way: the order's end wakes it)
    _save(data, bot, None)
    pos = b.get("pos") or []
    here = " ".join("%d" % math.floor(v) for v in pos[:3]) if pos else "?"
    bad = [(do, msg) for do, st, msg in orders.values() if st in ("failed", "rejected", "stopped")]
    if bad and OWN_STOP_RX.search(bad[-1][1]):
        return None                         # (its own later order ended the walk: its decision, no broken word)
    if bad:
        do, msg = bad[-1]
        why = "твой %s не вышел: %s" % (do, msg.split("; next:")[0][:200])
    else:
        why = "приказа на дорогу не было"
    hint = ""
    if re.search(r"\bm off\b|walk over the land|too far|далеко", " ".join(m for _d, m in bad)):
        hint = " Далеко — python bot.py travel x,z (сам идёт через телепорты), у места — descend или dig."
    return {"type": "deed", "t": round(now, 1), "urgent": True,
            "msg": "ты сказал «%s», а тело стоит у %s: %s.%s Дойди или честно скажи, что не идёшь." % (
                going.get("words", "")[:120], here, why, hint)}
