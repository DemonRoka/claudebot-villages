"""Четыре числа живости жителей — для вкладки панели «Занятость» (пункт К разбора 17.11, docs/architecture-review-2026-11-17.md).

    python claudebot/liveliness.py [--data PATH] [--window hour|day|test|mark1…] [--anchor now|last] [--json]
                                   [--since "ДД.ММ ЧЧ:ММ"] [--until "ДД.ММ ЧЧ:ММ"]

Читает только файлы жителей (ничего не пишет, кроме отметок), без модели:
  claudebots/N/events.jsonl(.old) (путь берётся из bots.json, как в efficiency.py),
  claudebots/N/brain/log.jsonl (ходы агента), actions.jsonl (команды агента), occupations.jsonl (занятия и цели).

Знаменатель — время жителя «в мире»: от первой до последней записи, пока между соседними записями не больше GAP_OFF
секунд (дольше — сервер стоял); от «server started» назад к последней записи — тоже не в мире; despawn → place/spawn —
не в мире. Окно, где сервер лежал, не считается ни простоем, ни делом.

1. «Осмысленное дело» — доля времени «в мире», когда шло занятие (occupations.jsonl, кроме отказов и пустых итогов
   «тело не нашло…», «делать было нечего») или приказ телу из дела (ходьба, работа; не речь, не вопросы, не ожидание, не
   сон). Отдельно — только занятия (как в разборе: «треть времени») и только приказы. Сон/отдых — своей долей, не простой.
2. «Без дела» без приказа — ходы агента с побудкой «[без дела]» (log.jsonl), после которых за время хода (от начала
   до конца и три секунды) телу не ушёл ни один приказ: команды речи, вопросов и памяти (say, tell, wait, stop, status,
   запомнить, где…) и отклонённые команды приказом не считаются.
3. Свои цели и занятия: из occupations.jsonl (кроме порученных старостой — ключ by) по времени конца: «готово» (done;
   «пустых» — где итог «уже есть»/«уже пробовал»/«не нашло»), «оборвано» (stopped), «не вышло» (failed). Отложенные
   (parked) и отказы (refused) не в зачёт. Пункты плана дня: сколько записано (`план …`) и отмечено `план готово N`.
4. Ходов агента в час на жителя и доллары в час на жителя: log.jsonl (поля t, cost) ÷ часы «в мире».

Отметки: `claudebots/liveliness-marks.json` — «с этого момента менялось то-то» (кнопка в панели): окно «с отметки».
"""
import json
import os
import re
import sys
import time
from bisect import bisect_left, bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import efficiency as ef  # noqa: E402
import jsonio  # noqa: E402

GAP_OFF = 900            # между соседними записями жителя больше этого (с) — его не было в мире (сервер стоял)
RESTART_GAP = 120        # «server started» после тишины длиннее этого: от последней записи до него не было в мире
LOOKBACK = 3600          # приказы и занятия, начатые до окна, но идущие в нём
MAX_SEG = 1800           # приказ без конца длится не дольше (с)
MAX_OCC = 7200           # занятие без правдоподобного конца длится не дольше (с)
MIN_ONLINE = 300         # меньше «в мире» (с) — доли не считаем
TURN_TAIL = 3.0          # приказ телу, ушедший так скоро после конца хода, всё ещё его (с)
MARK_KEEP = 40

# приказы телу, которые не дело: речь, ожидание, ответы-вопросы (как IDLE_DO/TALK в operations/zhivost)
NONWORK_DO = {"rest", "sleep", "sit", "idle", "wait", "follow", "stop", "lookaround", "emote", "say", "tell", "status",
              "see", "find", "scan", "inv", "look", "census", "where", "whereis"}
# команды агента, которые телу приказа не дают: речь, вопросы, память, справка
NOT_ORDER = {"say", "tell", "wait", "ждать", "stop", "запомнить", "note", "status", "где", "whereis", "help", "склады", "люди",
             "проверь", "todo", "рецепт", "процессы", "сцена", "bag", "план", "смотритель", "дело", "around", "inspect",
             "need", "building", "tool", "routine", "find", "see", "look", "inv", "census", "scan", "память", "diary"}
REFUSED = re.compile(r"^(?:нельзя|не |Не |Тело |уже на месте|\(слово)|\) нельзя:")
EMPTY_RESULT = re.compile(r"тело не нашло|делать было нечего|нечего делать", re.I)
ALREADY = re.compile(r"уже есть|уже пробовал|тело не нашло|нечего делать|делать было нечего", re.I)   # «готово», хотя делать нечего
IDLE_WAKE = "[без дела]"
WINDOWS = ("hour", "day", "test")


# ---- reading ----

def _t_of(line):
    """The time of a jsonl line: the first key in the agent's journals ({"t": …, "cmd": …}), the last in the mod's events."""
    if line.startswith('{"t"'):
        i = line.find(",", 5)
        s = line[line.find(":") + 1:i if i > 0 else None].strip().rstrip("}")
        try:
            return float(s)
        except ValueError:
            return None
    i = line.rfind('"t":')
    if i < 0:
        return None
    s = line[i + 4:].strip().rstrip("}").strip().rstrip(",")
    try:
        return float(s)
    except ValueError:
        return None


def _stream(path, since, until, keep=None):
    """Lines of a jsonl as (t, line) with since <= t <= until (a file is read through: they are small and in time order)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            t = _t_of(line)
            if t is None or t < since or t > until:
                continue
            if keep is not None and not keep(line):
                continue
            yield t, line


def _json(line):
    try:
        x = json.loads(line)
    except ValueError:
        return None
    return x if isinstance(x, dict) else None


def _brain(data, bot, name):
    return os.path.join(data, "claudebots", str(bot), "brain", name)


def _present(stamps, cuts, since, until):
    """Intervals of the time «there»: consecutive records ≤ GAP_OFF apart, less the cuts, clipped to the window."""
    stamps = sorted(set(stamps))
    iv = []
    for a, b in zip(stamps, stamps[1:]):
        if b - a <= GAP_OFF:
            iv.append([a, b])
    return ef._clip(ef._minus(iv, cuts), since, until)


def _segments(orders, lo, hi):
    """Orders of the events as [start, end, 'deed'|'rest'|'other'] — never counted twice (a chain is cut by its step lines)."""
    segs = []
    live = [r for r in orders if r["state"] not in ("ok", "rejected")]
    for i, rec in enumerate(live):
        a = rec["start"]
        b = rec["end"]
        if b is None:
            b = live[i + 1]["start"] if i + 1 < len(live) else a
        b = min(b, a + MAX_SEG)
        if rec["do"] == "seq" and rec["steps"]:
            steps = sorted(rec["steps"])
            for j, (t, _, verb) in enumerate(steps):
                sa = a if j == 0 else t
                sb = steps[j + 1][0] if j + 1 < len(steps) else b
                segs.append([sa, min(sb, sa + MAX_SEG), _kind(verb)])
        else:
            segs.append([a, b, _kind(rec["do"])])
    segs.sort(key=lambda s: s[0])
    cut, edge = [], None
    for a, b, k in segs:
        if edge is not None and a < edge:
            a = edge
        if b > a:
            cut.append([a, b, k])
            edge = b if edge is None else max(edge, b)
    return [[a, b, k] for a, b, k in cut if b > lo and a < hi]


def _kind(verb):
    v = str(verb or "")
    if v in ("rest", "sleep"):
        return "rest"
    if v in NONWORK_DO:
        return "other"
    return "deed"


# ---- one resident ----

def resident(data, entry, since, until):
    """Raw counters and seconds of one resident over [since, until] (derive() turns them into the four numbers)."""
    bid = int(entry["id"])
    lo = since - LOOKBACK
    stamps, evs = [], []
    path = ef._events_path(data, entry)
    for p in (path + ".old", path):
        for t, line in _stream(p, lo, until + 1):
            if t >= since - GAP_OFF:
                stamps.append(t)
            if '"task"' in line or '"bot"' in line:
                e = _json(line)
                if e:
                    e["t"] = t
                    evs.append(e)
    evs.sort(key=lambda e: (e["t"], e.get("seq") or 0))

    turns = [(t, e) for t, line in _stream(_brain(data, bid, "log.jsonl"), since - 60, until)
             for e in [_json(line)] if e]
    actions = [(t, e) for t, line in _stream(_brain(data, bid, "actions.jsonl"), since - 60, until)
               for e in [_json(line)] if e]
    occs = _occupations(data, bid)
    stamps += [t for t, _ in turns] + [t for t, _ in actions]
    for o in occs:
        for k in ("started", "ended"):
            if o.get(k) and since - GAP_OFF <= float(o[k]) <= until:
                stamps.append(float(o[k]))

    # when it was not there: before «server started» after a silence, and out of the world (despawn … place/spawn)
    cuts, out_since = [], None
    seen = sorted(stamps)
    for e in evs:
        if e.get("type") == "bot" and str(e.get("msg") or "").startswith("server started"):
            i = bisect_left(seen, e["t"]) - 1           # the record before the start (any kind, not only orders)
            if i >= 0 and e["t"] - seen[i] > RESTART_GAP:
                cuts.append([seen[i], e["t"]])
        if e.get("type") == "task" and e.get("state") == "ok":
            if e.get("do") == "despawn":
                out_since = e["t"]
            elif e.get("do") in ("place", "spawn") and out_since is not None:
                cuts.append([out_since, e["t"]])
                out_since = None
    if out_since is not None:
        cuts.append([out_since, until])
    there = _present(stamps, cuts, since, until)

    # 1. the time with a meaningful occupation or deed
    occ_all, occ_real = [], []
    for o in occs:
        a, b = _num(o.get("started")), _num(o.get("ended"))
        if a is None or b is None or o.get("status") == "refused":
            continue
        b = min(b, a + MAX_OCC)
        if b <= a:
            continue
        occ_all.append([a, b])
        if not EMPTY_RESULT.search(str(o.get("result") or "")):
            occ_real.append([a, b])
    segs = _segments(ef._orders([e for e in evs if e.get("type") == "task"]), since, until)
    deeds = ef._merge([[a, b] for a, b, k in segs if k == "deed"])
    rest = ef._merge([[a, b] for a, b, k in segs if k == "rest"])
    busy = ef._merge(occ_real + deeds)
    sec = lambda iv: ef._len(_and(iv, there))  # noqa: E731
    online = ef._len(there)
    busy_s = sec(busy)
    rest_s = ef._len(_and(ef._minus(rest, busy), there))

    # 2. «без дела» turns without an order to the body
    idle_turns = idle_no = 0
    acts_t = [t for t, _ in actions]
    for t, e in turns:
        if not (since <= t <= until) or IDLE_WAKE not in " ".join(str(x) for x in (e.get("trigger") or [])):
            continue
        idle_turns += 1
        t1 = t + float(e.get("sec") or 0) + TURN_TAIL
        mine = actions[bisect_left(acts_t, t - 1):bisect_right(acts_t, t1)]
        if not any(_is_order(a) for _, a in mine):
            idle_no += 1

    # 3. the resident's own goals and occupations by their end; the day plan's items
    g = {"done": 0, "done_empty": 0, "cut": 0, "failed": 0, "parked": 0, "refused": 0, "elder": 0}
    for o in occs:
        end = _num(o.get("ended"))
        if end is None or not (since <= end <= until):
            continue
        if o.get("by"):
            g["elder"] += 1
            continue
        st = o.get("status")
        if st == "done":
            g["done"] += 1
            g["done_empty"] += 1 if ALREADY.search(str(o.get("result") or "")) else 0
        elif st == "stopped":
            g["cut"] += 1
        elif st == "failed":
            g["failed"] += 1
        elif st in ("parked", "refused"):
            g[st] += 1
    plan_set = plan_done = 0
    for t, a in actions:
        cmd = str(a.get("cmd") or "")
        if not cmd.startswith("план ") or REFUSED.search(str(a.get("out") or "")):
            continue
        m = re.match(r"план\s+(?:готово|done|сделано)\s+(\d+)", cmd)
        if m:
            plan_done += 1
        else:
            plan_set += sum(1 for x in cmd[5:].replace("\n", ";").split(";") if x.strip())

    # 4. turns and cost of the agent
    n = len([1 for t, _ in turns if since <= t <= until])
    cost = sum(float(e.get("cost") or 0) for t, e in turns if since <= t <= until)

    return {"online": online, "busy": busy_s, "occ_any": sec(ef._merge(occ_all)), "occ": sec(ef._merge(occ_real)),
            "deed": sec(deeds), "rest": rest_s, "idle_turns": idle_turns, "idle_no_order": idle_no,
            "turns": n, "cost": cost, "plan_set": plan_set, "plan_done": plan_done, **{"g_" + k: v for k, v in g.items()}}


def _occupations(data, bid):
    out = []
    path = _brain(data, bid, "occupations.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                x = _json(line)
                if x:
                    out.append(x)
    return out


def _num(v):
    try:
        return float(v) if v else None
    except (TypeError, ValueError):
        return None


def _and(a, b):
    return ef._minus(a, ef._minus(a, b))


def _is_order(rec):
    """A command of the agent that sent an order to the body or began an occupation (not speech, a question, memory)."""
    cmd = str(rec.get("cmd") or "").strip()
    verb = cmd.split(" ")[0].lower()
    if not verb or verb in NOT_ORDER:
        return False
    return not REFUSED.search(str(rec.get("out") or ""))


# ---- the numbers ----

SUM_KEYS = ("online", "busy", "occ_any", "occ", "deed", "rest", "idle_turns", "idle_no_order", "turns", "cost",
            "plan_set", "plan_done", "g_done", "g_done_empty", "g_cut", "g_failed", "g_parked", "g_refused", "g_elder")


def total(rows):
    out = {k: 0 for k in SUM_KEYS}
    for r in rows:
        for k in SUM_KEYS:
            out[k] += r.get(k) or 0
    return out


def derive(raw):
    """The four numbers (and what they are made of) from raw counters; None where there is too little to say."""
    on = raw["online"]
    ok = on >= MIN_ONLINE
    pct = lambda v: round(100.0 * v / on, 1) if ok else None  # noqa: E731
    h = on / 3600.0
    fin = raw["g_done"] + raw["g_cut"] + raw["g_failed"]
    d = {"hours": round(h, 2),
         "busy_pct": pct(raw["busy"]), "occ_pct": pct(raw["occ"]), "occ_any_pct": pct(raw["occ_any"]),
         "deed_pct": pct(raw["deed"]), "rest_pct": pct(raw["rest"]),
         "idle_pct": round(max(0.0, 100.0 - 100.0 * (raw["busy"] + raw["rest"]) / on), 1) if ok else None,
         "idle_turns": raw["idle_turns"], "idle_no_order": raw["idle_no_order"],
         "idle_no_order_pct": round(100.0 * raw["idle_no_order"] / raw["idle_turns"], 1) if raw["idle_turns"] else None,
         "goals_done": raw["g_done"], "goals_done_empty": raw["g_done_empty"], "goals_cut": raw["g_cut"],
         "goals_failed": raw["g_failed"], "goals_parked": raw["g_parked"], "goals_refused": raw["g_refused"],
         "goals_elder": raw["g_elder"], "goals_finished": fin,
         "goals_done_pct": round(100.0 * raw["g_done"] / fin, 1) if fin else None,
         "goals_done_real": raw["g_done"] - raw["g_done_empty"],
         "plan_set": raw["plan_set"], "plan_done": raw["plan_done"],
         "turns": raw["turns"], "cost": round(raw["cost"], 3),
         "turns_h": round(raw["turns"] / h, 1) if h >= 0.05 else None,
         "cost_h": round(raw["cost"] / h, 4) if h >= 0.05 else None}
    return d


# ---- windows and marks ----

def _marks_path(data):
    return os.path.join(data, "claudebots", "liveliness-marks.json")


def marks(data):
    raw = ctl.read_json(_marks_path(data)) or {}
    return [m for m in raw.get("marks") or [] if isinstance(m, dict) and isinstance(m.get("t"), (int, float))]


def add_mark(data, label, now=None):
    now = time.time() if now is None else now
    label = " ".join(str(label or "").split())[:80] or "отметка"
    ms = (marks(data) + [{"t": round(now, 1), "label": label}])[-MARK_KEEP:]
    path = _marks_path(data)
    jsonio.write(path, {"marks": ms})
    return ms


def _first_and_last(data, entries):
    """The first and the last record time of the residents' agent logs and events (the test's span)."""
    first, last = None, None
    for e in entries:
        bid = int(e["id"])
        paths = [_brain(data, bid, "log.jsonl"), ef._events_path(data, e) + ".old", ef._events_path(data, e)]
        for p in paths:
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    t = _t_of(line)
                    if t:
                        first = t if first is None else min(first, t)
                        break
            try:
                with open(p, "rb") as f:
                    f.seek(0, 2)
                    f.seek(max(0, f.tell() - 4000))
                    tail = f.read().decode("utf-8", "replace").splitlines()
            except OSError:
                continue
            for line in reversed(tail):
                t = _t_of(line)
                if t:
                    last = t if last is None else max(last, t)
                    break
    return first, last


def parse_time(s, now=None):
    """'ДД.ММ ЧЧ:ММ' (this year), 'ГГГГ-ММ-ДД ЧЧ:ММ' or epoch seconds."""
    s = str(s).strip()
    try:
        return float(s)
    except ValueError:
        pass
    year = time.localtime(time.time() if now is None else now).tm_year
    for fmt, add in (("%d.%m %H:%M", True), ("%d.%m", True), ("%Y-%m-%d %H:%M", False), ("%Y-%m-%d", False)):
        try:
            tm = time.strptime(s, fmt)
        except ValueError:
            continue
        if add:
            tm = time.struct_time((year,) + tuple(tm[1:]))
        return time.mktime(tm)
    raise ValueError("не разобрать время: " + s)


def window(data, entries, key="day", anchor="now", since=None, until=None, now=None):
    """{key, label, from, to, latest, first}: hour (the last hour), day (24 h), test (everything there is), markN (since the
    N-th newest mark), or explicit since/until. anchor «last»: count back from the last record, not from now."""
    now = time.time() if now is None else now
    first, last = _first_and_last(data, entries)
    end = until if until is not None else (last if anchor == "last" and last else now)
    label = key
    if since is not None:
        start, key, label = since, "range", "заданное окно"
    elif key == "hour":
        start, label = end - 3600, "последний час"
    elif key == "test":
        start, label = first if first else end - 86400, "весь тест"
    elif key.startswith("mark"):
        ms = sorted(marks(data), key=lambda m: m["t"], reverse=True)
        i = int(key[4:] or 1) - 1 if key[4:].isdigit() else 0
        if i >= len(ms):
            start, label = end - 86400, "отметки нет — сутки"
        else:
            start, label = ms[i]["t"], "с отметки «%s»" % ms[i].get("label", "")
    else:
        key, start, label = "day", end - 86400, "последние сутки"
    return {"key": key, "label": label, "from": round(start), "to": round(end), "latest": round(last) if last else None,
            "first": round(first) if first else None}


# ---- the report ----

def report(data, key="day", anchor="now", since=None, until=None, bots=None, now=None):
    """{window, marks, villages: [{name, total, bots: [{bot, name, …derive()}]}], total}."""
    import village
    now = time.time() if now is None else now
    entries = [e for e in ef.entries(data)]
    w = window(data, entries, key, anchor, since, until, now)
    board = village.load(data)
    groups = {}
    rows_all = []
    for e in entries:
        bid = int(e["id"])
        if bots and bid not in bots:
            continue
        vid = village.place_of(board, bid)
        if vid is None and not bots:
            continue
        v = village.village_of(board, vid) if vid is not None else None
        place = (v or {}).get("name") or ("база" if vid is not None else "")
        try:
            raw = resident(data, e, w["from"], w["to"])
        except Exception as ex:      # noqa: BLE001 — one broken file must not blank the table
            groups.setdefault(place, []).append({"bot": bid, "name": e.get("name") or str(bid), "error": str(ex)[:140]})
            continue
        if raw["online"] <= 0 and not raw["turns"]:
            continue
        row = dict(derive(raw), bot=bid, name=e.get("name") or str(bid), _raw=raw)
        groups.setdefault(place, []).append(row)
        rows_all.append(raw)
    villages = []
    for place, rows in sorted(groups.items(), key=lambda kv: -sum((r.get("hours") or 0) for r in kv[1])):
        raws = [r["_raw"] for r in rows if "_raw" in r]
        villages.append({"name": place, "total": derive(total(raws)), "bots": [{k: v for k, v in r.items() if k != "_raw"} for r in rows]})
    return {"window": w, "now": round(now), "total": derive(total(rows_all)), "villages": villages,
            "marks": sorted(marks(data), key=lambda m: m["t"], reverse=True)[:8]}


# ---- audit numbers (A9 of docs/audit-2026-11-22.md): shares of the agent's turns, per resident and total ----

WAITING = re.compile(r"\b(?:стою|жду|подожду|посижу|сижу у огня|до утра)\b", re.I)
TRIVIAL_NOTICE = {"item", "fire", "creature", "store"}
_LABEL = re.compile(r"^\s*(?:\d{1,2}:\d{2}:\d{2}\s+)?\[([^\]]*)\]\s*(.*)$", re.S)


def _trivial_label(label):
    """A wake-up label that is no reason to think: echo of own speech, a finished wait, a plain notice."""
    m = _LABEL.match(str(label))
    if not m:
        return False
    tag, rest = m.group(1).strip(), m.group(2)
    if tag.startswith("bot says") or tag.startswith("bot tells"):
        return True
    if re.match(r"wait\b.*\bdone$", tag):
        return True
    if tag == "notice":
        j = rest.strip()
        try:
            x = json.loads(j[j.index("{"):]) if "{" in j else None
        except ValueError:
            x = None
        return isinstance(x, dict) and x.get("what") in TRIVIAL_NOTICE
    return False


def _bot_ids(data, bots=None):
    base = os.path.join(data, "claudebots")
    ids = []
    if os.path.isdir(base):
        ids = sorted(int(n) for n in os.listdir(base) if n.isdigit() and os.path.isdir(os.path.join(base, n)))
    return [b for b in ids if not bots or b in bots]


def _audit_raw(data, bid, since, until):
    r = {"turns": 0, "hours": set(), "steps1": 0, "steps2": 0, "waiting": 0, "trivial": 0, "cost": 0.0,
         "occ": 0, "occ_done": 0, "occ_stopped": 0, "occ_failed": 0, "occ_sec": []}
    path = _brain(data, bid, "log.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="ignore") as f:
            for ln in f:
                if '"trigger"' not in ln:
                    continue
                e = _json(ln)
                if not e or not isinstance(e.get("trigger"), list):
                    continue
                t = _num(e.get("t"))
                if t is None or t < since or t > until:
                    continue
                r["turns"] += 1
                r["hours"].add(int(t // 3600))
                steps = e.get("steps")
                r["steps1"] += 1 if steps == 1 else 0
                r["steps2"] += 1 if steps == 2 else 0
                r["waiting"] += 1 if WAITING.search(str(e.get("result") or "")) else 0
                trig = e["trigger"]
                r["trivial"] += 1 if trig and all(_trivial_label(x) for x in trig) else 0
                r["cost"] += float(e.get("cost") or 0)
    for o in _occupations(data, bid):
        end, a = _num(o.get("ended")), _num(o.get("started"))
        if end is None or end < since or end > until:
            continue
        r["occ"] += 1
        st = o.get("status")
        if st in ("done", "stopped", "failed"):
            r["occ_" + st] += 1
        if a is not None and end >= a:
            r["occ_sec"].append(end - a)
    return r


def _audit_derive(r):
    n, k = r["turns"], r["occ"]
    pct = lambda v, d: round(100.0 * v / d, 1) if d else None  # noqa: E731
    secs = sorted(r["occ_sec"])
    med = None
    if secs:
        m = len(secs) // 2
        med = secs[m] if len(secs) % 2 else (secs[m - 1] + secs[m]) / 2.0
    return {"turns": n, "turns_per_hour": round(n / len(r["hours"]), 1) if r["hours"] else None,
            "no_command_pct": pct(r["steps1"], n), "one_command_pct": pct(r["steps2"], n),
            "waiting_pct": pct(r["waiting"], n), "trivial_wake_pct": pct(r["trivial"], n),
            "occupations": {"count": k, "done_pct": pct(r["occ_done"], k), "stopped_pct": pct(r["occ_stopped"], k),
                            "failed_pct": pct(r["occ_failed"], k), "median_sec": round(med) if med is not None else None},
            "cost_usd": round(r["cost"], 3)}


def audit_numbers(data, since=None, until=None, bots=None):
    """{'bots': {id: numbers}, 'total': numbers}: shares of the agent's real turns (log.jsonl lines with «trigger») and of
    finished occupations (by end time) in [since, until]. «steps» is tool calls + 1: 1 means the turn gave no command."""
    since = 0.0 if since is None else float(since)
    until = time.time() + 60 if until is None else float(until)
    out, tot = {}, {"turns": 0, "hours": set(), "steps1": 0, "steps2": 0, "waiting": 0, "trivial": 0, "cost": 0.0,
                    "occ": 0, "occ_done": 0, "occ_stopped": 0, "occ_failed": 0, "occ_sec": []}
    for bid in _bot_ids(data, bots):
        r = _audit_raw(data, bid, since, until)
        out[bid] = _audit_derive(r)
        for k, v in r.items():
            if k == "hours":
                tot[k] |= {(bid, h) for h in v}      # one clock hour of one resident counts once
            elif k == "occ_sec":
                tot[k] += v
            else:
                tot[k] += v
    # turns per hour of the total: turns over resident-hours with a turn
    d = _audit_derive(tot)
    return {"bots": out, "total": d}


def audit_text(res):
    f = lambda v: "—" if v is None else str(v).replace(".", ",")  # noqa: E731
    head = "%-6s %6s %7s %9s %9s %8s %9s %6s %7s %7s %7s %8s" % (
        "жит.", "ходов", "ход/ч", "без ком.%", "1 ком.%", "стою%", "пустяк.%", "зан.", "готов%", "оборв%", "не вых%", "$")
    rows = [head]
    for name, d in list(res["bots"].items()) + [("ВСЕ", res["total"])]:
        o = d["occupations"]
        rows.append("%-6s %6d %7s %9s %9s %8s %9s %6d %7s %7s %7s %8s" % (
            name, d["turns"], f(d["turns_per_hour"]), f(d["no_command_pct"]), f(d["one_command_pct"]), f(d["waiting_pct"]),
            f(d["trivial_wake_pct"]), o["count"], f(o["done_pct"]), f(o["stopped_pct"]), f(o["failed_pct"]), f(d["cost_usd"])))
    return "\n".join(rows)


def audit_main(argv):
    opts = {"--data": None, "--days": None, "--since": None, "--until": None, "--bots": None}
    argv = list(argv)
    while argv:
        a = argv.pop(0)
        if a in opts and argv:
            opts[a] = argv.pop(0)
    data = opts["--data"] or ctl.data_path()
    until = parse_time(opts["--until"]) if opts["--until"] else None
    since = parse_time(opts["--since"]) if opts["--since"] else None
    if since is None and opts["--days"]:
        since = (until or time.time()) - 86400.0 * float(opts["--days"])
    bots = {int(x) for x in opts["--bots"].split(",") if x.strip()} if opts["--bots"] else None
    print(audit_text(audit_numbers(data, since, until, bots)))
    return 0


def line(d):
    """One line of the four numbers."""
    f = lambda v, s="": "—" if v is None else ("%s%s" % (str(v).replace(".", ","), s))  # noqa: E731
    return ("дело %s · «без дела» без приказа %s из %s (%s) · цели готово %s из %s (оборвано %s, не вышло %s) · "
            "ходов/ч %s · $/ч %s · в мире %s ч" % (
                f(d["busy_pct"], "%"), d["idle_no_order"], d["idle_turns"], f(d["idle_no_order_pct"], "%"),
                d["goals_done"], d["goals_finished"], d["goals_cut"], d["goals_failed"],
                f(d["turns_h"]), f(d["cost_h"]), f(d["hours"])))


def main(argv):
    if argv and argv[0] == "audit":
        return audit_main(argv[1:])
    data = ctl.data_path()
    opts = {"--data": None, "--window": "day", "--anchor": "now", "--since": None, "--until": None}
    argv = list(argv)
    as_json = "--json" in argv
    if as_json:
        argv.remove("--json")
    while argv:
        a = argv.pop(0)
        if a in opts and argv:
            opts[a] = argv.pop(0)
    data = opts["--data"] or data
    r = report(data, opts["--window"], opts["--anchor"],
               parse_time(opts["--since"]) if opts["--since"] else None,
               parse_time(opts["--until"]) if opts["--until"] else None)
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    w = r["window"]
    fm = lambda t: time.strftime("%d.%m %H:%M", time.localtime(t))  # noqa: E731
    print("%s: %s — %s" % (w["label"], fm(w["from"]), fm(w["to"])))
    print("ВСЕ    " + line(r["total"]))
    for v in r["villages"]:
        print("== %s: %s" % (v["name"] or "без места", line(v["total"])))
        for b in v["bots"]:
            print("  %-12s %s" % (b["name"][:12], b.get("error") or line(b)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
