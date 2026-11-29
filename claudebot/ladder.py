"""Лестница деревни — мотор развития (этап Б плана аудита 22.11; проект docs/ladder.md).

Код показывает жителю, чего деревне не хватает до следующей ступени и почему; выбирает житель. Ни одного вызова
модели, никаких имён в коде и данных.

- данные — claudebot/ladder.json: ступени, у каждой признаки «готово» (check), способ продвинуть (do), склонность (group),
  сезон (season);
- здесь — счёт признаков деревни (True / False / None — «не знаю»: None жителю не показывается и ступень не
  подтверждает); ступень — высшая, чьи ключевые признаки («key» ступени) все True; «упущено» — невыполненные признаки
  ступеней до неё, «дальше» — невыполненные следующей; файл claudebots/ladder/<vid>.json;
- подключения: меню дел (idlemenu.from_ladder), слой работы (worklayer.candidates_raw), строка хода (brains, часть
  «ступень деревни»), замыслы (aims: шаблоны «ступень:<id>»), ворота диспетчера (villageneeds._purpose).

Достигнутая ступень не опускается: хранится в записи деревни (village.json, поле «ladder» — id ступени, ключевые
признаки которой были выполнены).

    python claudebot/ladder.py --data DIR show [vid] [--old]     сухой прогон: ступень и все признаки ✓ / ✗ / ?
                                                                  (только чтение; --old — верить старой переписи складов)
"""
import json
import jsonio
import math
import os
import sys
import time

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ladder.json")
DIR = "ladder"              # claudebots/ladder/<vid>.json
EVERY = 300                 # seconds between two counts of one village (by the cache file's time)
FRESH = 900                 # a count this old still feeds the menu and the work layer
TURN_FRESH = 6 * 3600       # … and the turn's line
LINE_MAX = 300
WINTER_KNOWN_FROM = 7       # the winter's stock is «не знаю» before 1 July (docs/ladder.md, «Проверки»)
TRIES = 4                   # frontier signs dry-checked for the menu at most
# The ladder's words added to the village's purpose (villageneeds._purpose) once this step is reached.
GATES = ((2, "медь"), (3, "олов бронз"), (5, "желез"))
CHECKS = {"village", "each", "done", "built", "homes", "beds", "food_days", "winter", "fuel", "works", "garden", "tree",
          "stores", "placed", "all", "any"}
DOS = {"goal", "occ", "project", "each_goal"}
FOOD_CHECKS = {"food_days", "winter"}
NOT_YET = "пока не умеем"
SEASONS = {12: "зимой", 1: "зимой", 2: "зимой", 3: "весной", 4: "весной", 5: "весной", 6: "летом", 7: "летом", 8: "летом",
           9: "осенью", 10: "осенью", 11: "осенью"}
READONLY = False            # the CLI's dry run: nothing written anywhere (the food budget not put on the board)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:      # noqa: BLE001
        pass


# ---- the data ----

_CACHE = {}


def _kind(chk):
    """The check's kind: its one key of CHECKS (the rest are its parameters: n, per, state)."""
    kinds = [k for k in chk if k in CHECKS]
    if len(kinds) != 1:
        raise ValueError("проверка без вида или с несколькими: %s" % json.dumps(chk, ensure_ascii=False))
    return kinds[0]


def _validate_check(chk, where):
    if not isinstance(chk, dict):
        raise ValueError("%s: проверка не словарь" % where)
    k = _kind(chk)
    if k in ("all", "any"):
        if not isinstance(chk[k], list) or not chk[k]:
            raise ValueError("%s: %s без списка" % (where, k))
        for c in chk[k]:
            _validate_check(c, where)
    elif k in ("village", "placed") and "n" not in chk and "per" not in chk:
        raise ValueError("%s: %s без n или per" % (where, k))
    return k


def _kinds_of(chk):
    k = _kind(chk)
    if k in ("all", "any"):
        out = set()
        for c in chk[k]:
            out |= _kinds_of(c)
        return out
    return {k}


def _dos(sign):
    d = sign.get("do")
    if d is None:
        return []
    return list(d) if isinstance(d, list) else [d]


def load(path=None):
    """The ladder (ladder.json), checked: duplicate ids, an unknown check or way — ValueError. Cached by the file's time."""
    path = path or FILE
    mt = os.path.getmtime(path)
    hit = _CACHE.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    with open(path, encoding="utf-8") as f:
        rec = json.load(f)
    steps = rec.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("в лестнице нет ступеней")
    seen_steps, seen_signs = set(), set()
    for i, st in enumerate(steps):
        if st.get("id") in seen_steps or not st.get("id"):
            raise ValueError("ступень без id или дважды: %s" % st.get("id"))
        seen_steps.add(st["id"])
        st["index"] = i
        for s in st.get("signs") or []:
            sid = s.get("id")
            if not sid or sid in seen_signs:
                raise ValueError("признак без id или дважды: %s" % sid)
            seen_signs.add(sid)
            where = "%s/%s" % (st["id"], sid)
            if not s.get("text"):
                raise ValueError("%s: нет text" % where)
            _validate_check(s.get("check"), where)
            for d in _dos(s):
                if not isinstance(d, dict) or len([k for k in d if k in DOS]) != 1:
                    raise ValueError("%s: непонятный do %s" % (where, json.dumps(d, ensure_ascii=False)))
            s["step"] = st["id"]
            s["food"] = bool(_kinds_of(s["check"]) & FOOD_CHECKS)
        own = {s["id"] for s in st.get("signs") or []}
        if not st.get("key") or not set(st["key"]) <= own or not set(st.get("key_alt") or []) <= own:
            raise ValueError("ступень %s: ключевые признаки (key, key_alt) не из её признаков" % st["id"])
    rec["byId"] = {s["id"]: s for st in steps for s in st.get("signs") or []}
    _CACHE[path] = (mt, rec)
    return rec


def step_index(step_id, L=None):
    L = L or load()
    return next((st["index"] for st in L["steps"] if st["id"] == step_id), -1)


# ---- what the checks read (each one a function: the tests put their own) ----

def _residents(ctx):
    return list(ctx.residents())


def _stored(ctx, rx):
    """The village's stores by the census (routine.stored — None when the census is stale or unreadable)."""
    import routine
    return routine.stored(ctx, rx)


def _census_stale(ctx):
    try:
        import stocks
        c = stocks.census(ctx.data)
        return not c or time.time() - float(c.get("ts") or 0) > stocks.STALE
    except Exception:      # noqa: BLE001
        return True


def _budget(ctx):
    """The village's food budget (villagefood.budget, cached; the dry run — foodbudget's own, nothing put on the board)."""
    hit = getattr(ctx, "_ladder_budget", None)
    if hit is not None:
        return hit
    if READONLY:
        import foodbudget
        b = foodbudget.budget(ctx)
    else:
        import villagefood
        b = villagefood.budget(ctx)
    try:
        ctx._ladder_budget = b
    except Exception:      # noqa: BLE001
        pass
    return b


def _fuel_enough(ctx):
    import fuelbudget
    return fuelbudget.enough(ctx)


def _placed(ctx, rx):
    """(blocks of rx standing in the village's place, known): crafttrees.placed — the census's installed objects of the
    village's area (Census.cs «objects»: anvils, forges, querns, barrels, bloomeries, lanterns…), else one in sight.
    known — the census fresh and its look whole (no chunk unloaded); else a block not found is «не знаю», not «нет»."""
    import crafttrees
    import stocks
    n = int(crafttrees.placed(ctx, rx) or 0)
    a = stocks.area(ctx.data, "village-%s" % ctx.vid) or {}
    known = bool(a) and "objects" in a and not a.get("missing") and not _census_stale(ctx)
    return n, known


def _works(ctx):
    import works
    return works.of_village(ctx.data, ctx.id)


def _bed(ctx, r):
    import beds
    return beds.bed_of(ctx.data, r, getattr(ctx, "board", None))


def _tree_have(ctx, tid):
    import skilltree
    if tid not in skilltree.TREES:
        return None
    return skilltree.have(ctx, tid)


def _month(ctx):
    """The game's month (1–12) at the village, or None (foodbudget.calendar: the forecast, else the date in the state)."""
    if hasattr(ctx, "_ladder_month"):
        return ctx._ladder_month
    try:
        import foodbudget
        doy, dpm, _t = foodbudget.calendar(ctx)
        m = int(doy) // int(dpm) + 1
        m = m if 1 <= m <= 12 else None
    except Exception:      # noqa: BLE001
        m = None
    try:
        ctx._ladder_month = m
    except Exception:      # noqa: BLE001
        pass
    return m


def _projects(ctx):
    return list((getattr(ctx, "view", None) or {}).get("projects") or [])


def _project_kind(p):
    try:
        import routine
        return routine.project_kind(p)
    except Exception:      # noqa: BLE001
        return str(p.get("kind") or "")


# ---- the checks ----

def _need_of(ctx, chk):
    if "n" in chk:
        return max(1, int(chk["n"]))
    return max(1, int(math.ceil(float(chk["per"]) * max(1, len(_residents(ctx))))))


def _all(vals):
    if any(v is False for v in vals):
        return False
    return None if any(v is None for v in vals) else True


def check(ctx, chk):
    """One check of a sign on the village: True, False or None (does not know)."""
    try:
        return _check(ctx, chk)
    except Exception:      # noqa: BLE001 — a check that fails: «не знаю»
        return None


def _check(ctx, chk):
    k = _kind(chk)
    if k == "all":
        return _all([check(ctx, c) for c in chk["all"]])
    if k == "any":
        vals = [check(ctx, c) for c in chk["any"]]
        if any(v is True for v in vals):
            return True
        return None if any(v is None for v in vals) else False
    res = _residents(ctx)
    if k == "village":
        need = _need_of(ctx, chk)
        bags = sum(int(ctx.count(chk["village"], r) or 0) for r in res)
        if bags >= need:
            return True
        st = _stored(ctx, chk["village"])
        if st is None:
            return None
        if bags + int(st) >= need:
            return True
        # Short, and a resident's bag is not known (no body in its state: out of the world) — «не знаю», not «нет».
        return None if any(not (ctx.body(r) or {}) for r in res) else False
    if k == "each":
        if not res:
            return None
        vals = []
        for r in res:
            if ctx.has(chk["each"], r):
                vals.append(True)
            else:
                vals.append(False if (ctx.body(r) or {}) else None)
        return _all(vals)
    if k == "done":
        v = ctx.done(chk["done"])
        if "state" in chk:
            return isinstance(v, dict) and v.get("state") in chk["state"]
        return bool(v)
    if k == "built":
        kind = chk["built"]
        import routine
        if routine.has_built(ctx, kind):
            return True
        done = (getattr(ctx, "view", None) or {}).get("done") or {}
        for key, v in done.items():
            if (key == kind or key.startswith("project-%s-" % kind)) and isinstance(v, dict) \
                    and v.get("state") in ("built", "done"):
                return True
        return False
    if k == "homes":
        return _all([bool(ctx.home(r)) for r in res]) if res else None
    if k == "beds":
        return _all([bool(_bed(ctx, r)) for r in res]) if res else None
    if k == "food_days":
        d = (_budget(ctx) or {}).get("days")
        if d is None:
            return None
        if float(d) >= float(chk["food_days"]):
            return True
        return None if _census_stale(ctx) else False
    if k == "winter":
        w = (_budget(ctx) or {}).get("winter")
        if not w:
            return None
        if not w.get("inWinter"):
            m = int(w.get("doy") or 0) // max(1, int(w.get("dpm") or 1)) + 1
            if m < WINTER_KNOWN_FROM:
                return None
        if float(w.get("short") or 0) <= 0:
            return True
        return None if _census_stale(ctx) else False
    if k == "fuel":
        if _fuel_enough(ctx):
            return True
        return None if _census_stale(ctx) else False
    if k == "works":
        return any(str(r.get("kind")) == chk["works"] for r in _works(ctx) or [])
    if k == "garden":
        if ctx.done("garden"):
            return True
        return any("огород" in str(p.get("purpose") or "") for p in (getattr(ctx, "view", None) or {}).get("plots") or [])
    if k == "tree":
        have = _tree_have(ctx, chk["tree"])
        return None if have is None else have >= int(chk.get("n") or 1)
    if k == "stores":
        return len((getattr(ctx, "view", None) or {}).get("stores") or []) >= int(chk["stores"])
    if k == "placed":
        n, known = _placed(ctx, chk["placed"])
        if n >= _need_of(ctx, chk):
            return True
        return False if known else None
    return None


# ---- the ways ----

def in_season(season, month):
    if not season or month is None:
        return True
    a, b = int(season[0]), int(season[1])
    return a <= month <= b if a <= b else (month >= a or month <= b)


def _wait_word(season):
    return SEASONS.get(int(season[0]), "в свой срок")


def _tree_ok(tid):
    import skilltree
    return tid in skilltree.TREES


def _occ_ok(key):
    import occupation
    return key in occupation.BY_KEY


def way(sign, month=None):
    """(key, arg, do) by which this sign is pushed now, or None — «пока не умеем»: no `do`, its tree not there yet, its
    occupation unknown, or (a list of ways) none in its season."""
    import goals
    for d in _dos(sign):
        if not in_season(d.get("season"), month):
            continue
        if "goal" in d:
            if _tree_ok(d["goal"]):
                return "цель", goals.arg_of(d["goal"], int(d.get("n") or 1)), d
            continue
        if "each_goal" in d:
            if _tree_ok(d["each_goal"]):
                return "цель", goals.arg_of(d["each_goal"], 1), d
            continue
        if "occ" in d:
            if _occ_ok(d["occ"]):
                return d["occ"], str(d.get("arg") or ""), d
            continue
        if "project" in d:
            return "стройка", "", d
    return None


def _row(ctx, s, month):
    met = check(ctx, s["check"])
    wait = _wait_word(s["season"]) if met is False and s.get("season") and not in_season(s["season"], month) else None
    try:
        w = way(s, month)
    except Exception:      # noqa: BLE001
        w = None
    return {"id": s["id"], "step": s["step"], "text": s["text"], "why": s.get("why") or "", "met": met, "wait": wait,
            "do": s.get("do"), "group": s.get("group"), "food": s.get("food", False),
            "how": None if w else NOT_YET, "key": w[0] if w else None, "arg": w[1] if w else None}


def _kept(ctx, L):
    v = getattr(ctx, "v", None)
    if v is None:
        try:
            import village
            v = village.village_of(ctx.board, ctx.vid)
        except Exception:      # noqa: BLE001
            v = None
    return step_index((v or {}).get("ladder"), L) if v else -1


def _key_met(st, rows):
    """The step's key signs (its «key»; «key_any» — one of them is enough; «key_alt» — read instead while a key is
    «не знаю»): True, False or None. Only True confirms the step."""
    by = {r["id"]: r["met"] for r in rows}

    def join(ids, one):
        vals = [by.get(i) for i in ids]
        if one:
            return True if any(v is True for v in vals) else (None if any(v is None for v in vals) else False)
        return _all(vals)
    got = join(st["key"], st.get("key_any"))
    if got is None and st.get("key_alt"):
        got = join(st["key_alt"], False)
    return got


def _open(r):
    """A sign the village lacks and could see to now: met False and not waiting for its season."""
    return r["met"] is False and not r["wait"]


def evaluate(ctx, L=None, every=False):
    """{"step", "index", "name", "of", "gaps", "signs", "next", "season_wait", "strict", "month", "all"} of the village.
    The step: the highest whose key signs are all True, never under the one kept on the village's record (index −1 —
    none yet; strict — the one the keys confirm now). gaps: «упущено» — signs False in the steps up to it; signs: the next
    step's rows; season_wait: the signs up to the next step that wait for their season. «all»: [(step, rows)] of every
    step (the dry run)."""
    L = L or load()
    steps = L["steps"]
    month = _month(ctx)
    kept = _kept(ctx, L)
    every_rows = [(st, [_row(ctx, s, month) for s in st.get("signs") or []]) for st in steps]
    strict = -1
    for st, rows in every_rows:
        if _key_met(st, rows) is True:
            strict = st["index"]
    reached = max(strict, kept)
    gaps = [r for st, rows in every_rows[:reached + 1] for r in rows if _open(r)]
    nxt = every_rows[reached + 1] if reached + 1 < len(steps) else None
    wait = [r for st, rows in every_rows[:reached + 2] for r in rows if r["met"] is False and r["wait"]]
    out = {"step": steps[reached]["id"] if reached >= 0 else None, "index": reached,
           "name": steps[reached]["name"] if reached >= 0 else "", "of": len(steps), "gaps": gaps,
           "signs": nxt[1] if nxt else [], "season_wait": wait, "strict": strict, "month": month,
           "next": {"id": nxt[0]["id"], "index": nxt[0]["index"], "name": nxt[0]["name"]} if nxt else None}
    if every:
        out["all"] = every_rows
    return out


# ---- the line of the turn ----

LINE_ITEMS = 3              # items of each part of the turn's line at most


def line_of(rec):
    """«Деревня на ступени «Железо» (7 из 10). Упущено: …; …. Дальше — «Механика»: ….» (the first step: «Деревня в начале
    пути. До ступени «Стоянка» не хватает: ….»), then «Весной: …» if it fits — stable while the signs are, ≤300."""
    of = int(rec.get("of") or 0)
    idx = int(rec.get("index") if rec.get("index") is not None else -1)
    nxt = rec.get("next")
    gaps = [r["text"] for r in rec.get("gaps") or [] if r.get("met") is False and not r.get("wait")]
    ahead = [r["text"] for r in rec.get("signs") or [] if r.get("met") is False and not r.get("wait")]
    later = {}
    for r in rec.get("season_wait") or []:
        later.setdefault(r["wait"], []).append(r["text"])

    def build(k):
        if idx < 0:
            text = "Деревня в начале пути."
            if nxt and ahead:
                text += " До ступени «%s» не хватает: %s." % (nxt["name"], "; ".join(ahead[:k]))
            return text
        text = "Деревня на ступени «%s» (%d из %d)." % (rec.get("name"), idx + 1, of)
        if gaps:
            text += " Упущено: %s." % "; ".join(gaps[:k])
        if nxt and ahead:
            text += " Дальше — «%s»: %s." % (nxt["name"], "; ".join(ahead[:k]))
        return text
    text = next((t for t in (build(k) for k in range(LINE_ITEMS, 0, -1)) if len(t) <= LINE_MAX), None)
    if text is None:
        return build(1)[:LINE_MAX - 1] + "…"
    for word, items in later.items():
        add = " %s: %s." % (word[:1].upper() + word[1:], "; ".join(items[:LINE_ITEMS]))
        if len(text + add) <= LINE_MAX:
            text += add
    return text


# ---- the file ----

def path(data, vid):
    return os.path.join(data, "claudebots", DIR, "%s.json" % vid)


def read(data, vid):
    """The village's last count, {} when there is none (for the agent's turn and the panel: no Ctx)."""
    if vid is None:
        return {}
    return jsonio.read(path(data, vid), {}, kind=dict)


def _write(data, vid, rec):
    jsonio.write(path(data, vid), rec, indent=1)


def _keep_reached(ctx, ev, L):
    """The step all of whose signs were met — onto the village's record (never lower)."""
    kept = _kept(ctx, L)
    if ev["strict"] <= kept:
        return False
    sid = L["steps"][ev["strict"]]["id"]
    import village

    def fn(b):
        v = village.village_of(b, ctx.vid)
        if v is None or step_index(v.get("ladder"), L) >= ev["strict"]:
            return False
        v["ladder"] = sid
        return True
    done = village._change(ctx.data, fn)
    if done and getattr(ctx, "v", None) is not None:
        ctx.v["ladder"] = sid
    return done


def _open_project(ctx, kind):
    return next((p for p in _projects(ctx) if kind in (p.get("kind"), _project_kind(p))
                 and p.get("state") not in ("done", "dropped")), None)


def _ordered_ever(ctx, kind):
    return any(kind in (p.get("kind"), _project_kind(p)) for p in _projects(ctx))


def _order_projects(ctx, ev, L):
    """A missed or next sign pushed by a project: put on the board once (a project of the kind ever there — not again)."""
    import village
    out = []
    for r in list(ev.get("gaps") or []) + list(ev["signs"]):
        if r["met"] is not False or r["wait"]:
            continue
        d = next((d for d in _dos(L["byId"][r["id"]]) if "project" in d), None)
        if d is None or _ordered_ever(ctx, d["project"]):
            continue
        pid = village.project_add(ctx.data, ctx.vid, ctx.id, d["project"], d.get("title") or r["text"], why=r["why"],
                                  who=ctx.name(ctx.id))
        out.append(pid)
    return out


def record(ev, now):
    """The cache file's record of a count, with its turn line."""
    rec = {"t": round(now, 1), "step": ev["step"], "name": ev["name"], "index": ev["index"], "of": ev["of"],
           "gaps": ev["gaps"], "signs": ev["signs"], "season_wait": ev["season_wait"], "next": ev["next"],
           "month": ev["month"]}
    rec["line"] = line_of(rec)
    return rec


def refresh(rt, ctx, now=None):
    """Counted again at most every EVERY s a village (by the cache file's time) and written to claudebots/ladder/<vid>.json;
    the step reached kept on the village's record; a frontier project put on the board once. The record, or None."""
    now = time.time() if now is None else now
    if getattr(ctx, "vid", None) is None:
        return None
    p = path(ctx.data, ctx.vid)
    try:
        if now - os.path.getmtime(p) < EVERY:
            return None
    except OSError:
        pass
    L = load()
    ev = evaluate(ctx, L)
    rec = record(ev, now)
    _write(ctx.data, ctx.vid, rec)
    if not READONLY:
        try:
            _keep_reached(ctx, ev, L)
        except Exception as ex:      # noqa: BLE001
            _note(rt, "лестница: ступень не записана — %s" % str(ex)[:120])
        try:
            _order_projects(ctx, ev, L)
        except Exception as ex:      # noqa: BLE001
            _note(rt, "лестница: заказ не поставлен — %s" % str(ex)[:120])
    return rec


def _note(rt, text):
    try:
        rt.note(text)
    except Exception:      # noqa: BLE001
        pass


# ---- the candidates: what this resident can push ----

def _running(ctx):
    import occupation
    out = {}
    for r in ctx.residents():
        if r == ctx.id:
            continue
        try:
            o = occupation.load(ctx.data, r)
        except Exception:      # noqa: BLE001
            continue
        if occupation.running(o):
            out[r] = o
    return out


def _neighbour_at(ctx, sid, key, arg, running, each=False):
    """A neighbour runs this sign's work (given for it, the same tree's goal, the same occupation): its id, else None."""
    import occupation
    tid = occupation.goal_arg({"arg": arg})[0] if key == "цель" else None
    for r, o in running.items():
        if (o.get("detail") or {}).get("need") == "лестница:%s" % sid:
            return r
        if each:
            continue                        # (a tool for each: the neighbour makes its own)
        if key == "цель" and o.get("what") == "цель" and occupation.goal_arg(o)[0] == tid:
            return r
        if key != "цель" and o.get("what") == key:
            return r
    return None


def why_words(rec, row, gap=False, L=None):
    """«до ступени «Медь» деревне не хватает: пила — …» (the next step), «упущено на ступени «Стоянка»: … — …» (a gap)."""
    if gap:
        name = next((st["name"] for st in (L or load())["steps"] if st["id"] == row.get("step")), row.get("step") or "?")
        return "упущено на ступени «%s»: %s — %s" % (name, row["text"], row.get("why") or "")
    nxt = (rec.get("next") or {}).get("name") or "?"
    return "до ступени «%s» деревне не хватает: %s — %s" % (nxt, row["text"], row.get("why") or "")


def _past_rec(rec, s, L):
    """A sign of the count rec that stands now (ladder.json) past the next step of rec's: a count made before the sign moved
    (it is counted again every EVERY s) — not offered from it meanwhile."""
    try:
        return step_index(s["step"], L) > int(rec.get("index") if rec.get("index") is not None else -1) + 1
    except Exception:      # noqa: BLE001
        return False


def candidates(rt, ctx, now=None):
    """The signs this resident can push now, from the village's last count — the missed ones first (cheap), then the next
    step's: [{"sign", "key", "arg", "why", "group", "text", "food", "gap"}]. Not: met or unknown, waiting for its season,
    «пока не умеем», a tool for each it has itself, a project not on the board, one a neighbour is at."""
    now = time.time() if now is None else now
    if getattr(ctx, "vid", None) is None:
        return []
    rec = read(ctx.data, ctx.vid)
    if not rec or now - float(rec.get("t") or 0) > FRESH:
        return []
    L = load()
    running = None
    out = []
    rows = [(r, True) for r in rec.get("gaps") or []] + [(r, False) for r in rec.get("signs") or []]
    for row, gap in rows:
        if row.get("met") is not False or row.get("wait"):
            continue
        s = L["byId"].get(row.get("id"))
        if s is None or _past_rec(rec, s, L):
            continue
        w = way(s, rec.get("month"))
        if w is None:
            continue
        key, arg, d = w
        each = "each_goal" in d
        if each:
            kind = s["check"].get("each")
            if kind and ctx.has(kind, ctx.id):
                continue
        if "project" in d and _open_project(ctx, d["project"]) is None:
            continue
        if running is None:
            running = _running(ctx)
        if _neighbour_at(ctx, s["id"], key, arg, running, each):
            continue
        out.append({"sign": s["id"], "key": key, "arg": arg, "why": why_words(rec, row, gap, L), "group": s.get("group"),
                    "text": s["text"], "food": s.get("food", False), "goal": d.get("goal") or d.get("each_goal"),
                    "n": int(d.get("n") or 1), "gap": gap})
    return out


def first_step(ctx, rt, cand):
    """The first step of a candidate's goal in words (goals.check), "" for an occupation or when it cannot be read."""
    if cand.get("key") != "цель" or not cand.get("goal"):
        return ""
    try:
        import goals
        words = str(goals.check(ctx, rt, cand["goal"], cand.get("n") or 1, ctx.data).get("words") or "")
    except Exception:      # noqa: BLE001
        return ""
    return words[:140] + ("…" if len(words) > 140 else "")


# ---- the turn, the gates, the aims ----

def turn_line(data, bid, now=None):
    """The village's step for the soul's turn (one line ≤300, stable while the signs are), "" without a fresh count."""
    now = time.time() if now is None else now
    import village
    vid = village.place_of(village.load(data), bid)
    rec = read(data, vid)
    if not rec or now - float(rec.get("t") or 0) > TURN_FRESH:
        return ""
    return (rec.get("line") or line_of(rec))[:LINE_MAX]


def reached_index(data, vid, v=None):
    """The step reached: the higher of the last count's and the one kept on the village's record."""
    idx = -1
    rec = read(data, vid) if data and vid is not None else {}
    if rec.get("index") is not None:
        idx = int(rec["index"])
    if v and v.get("ladder"):
        idx = max(idx, step_index(v.get("ladder")))
    return idx


def gate_words(data, vid, v=None):
    """The words the reached steps add to the village's purpose (villageneeds._purpose): «медь» after С2, «олов бронз»
    after С3, «желез» after С5."""
    idx = reached_index(data, vid, v)
    return " ".join(w for k, w in GATES if idx >= k)


def sign_state(ctx, sid):
    """(met, words) of one sign now, for an aim's sign: met only when known True."""
    s = load()["byId"][sid]
    m = check(ctx, s["check"])
    return m is True, {True: "есть", False: "пока нет", None: "не знаю"}[m]


def sign_steps(ctx, sid):
    """[(key, arg, why)] to push one sign (an aim's steps): none when met, «пока не умеем», a tool it has itself."""
    s = load()["byId"].get(sid)
    if s is None:                           # (a sign taken out of ladder.json: its aim gives nothing more)
        return []
    if check(ctx, s["check"]) is True:
        return []
    if not in_season(s.get("season"), _month(ctx)):
        return []                           # (the review of B1: an aim of the garden seeded in summer gave «огород» all winter)
    w = way(s, _month(ctx))
    if w is None:
        return []
    key, arg, d = w
    if "each_goal" in d and s["check"].get("each") and ctx.has(s["check"]["each"], ctx.id):
        return []
    if "project" in d and _open_project(ctx, d["project"]) is None:
        return []
    return [(key, arg, "ступень деревни: %s — %s" % (s["text"], s.get("why") or ""))]


AIM_PREFIX = "ступень:"


def past_frontier(data, vid, sid, v=None):
    """True when sign sid belongs to a step past the next one of the village (its aim was seeded when the sign stood
    nearer: a sign moved in ladder.json — 23.11 «железная наковальня» from «Железо» to «Сталь»); False when it is on the
    frontier or before; None — the sign unknown, or the village's step not known at all (no count, none on its record)."""
    s = load()["byId"].get(sid)
    if s is None or vid is None:
        return None
    if not read(data, vid) and not (v or {}).get("ladder"):
        return None
    return step_index(s["step"]) > reached_index(data, vid, v) + 1


def aim_templates():
    """aims.TEMPLATES rows of the ladder's signs: «ступень:<id>» → (words, group, sign, steps). Food signs are not aims."""
    out = {}
    for sid, s in load()["byId"].items():
        if s.get("food") or not s.get("do"):
            continue
        out[AIM_PREFIX + sid] = (s["text"], s.get("group") or "ремесло",
                                 (lambda ctx, sid=sid: sign_state(ctx, sid)),
                                 (lambda ctx, sid=sid: sign_steps(ctx, sid)))
    return out


def frontier_aims(data, vid, now=None):
    """[(template, group)] of the missed and the next step's signs an aim may be seeded from (the missed first): unmet, in
    season, with a way, not food."""
    now = time.time() if now is None else now
    rec = read(data, vid)
    if not rec or now - float(rec.get("t") or 0) > FRESH:
        return []
    def project(r):                         # (a sign pushed by a board project gives an aim no step of its own while the
        d = r.get("do")                     # project is not on the board: such an aim stood dead and kept others from
        return any(isinstance(x, dict) and "project" in x for x in (d if isinstance(d, list) else [d]))   # being seeded)
    L = load()
    return [(AIM_PREFIX + r["id"], r.get("group")) for r in list(rec.get("gaps") or []) + list(rec.get("signs") or [])
            if r.get("met") is False and not r.get("wait") and not r.get("how") and not r.get("food") and not project(r)
            and not (r.get("id") in L["byId"] and _past_rec(rec, L["byId"][r["id"]], L))]


# ---- the dry run ----

MARK = {True: "✓", False: "✗", None: "?"}


def show(data, vid=None, old=False):
    """Print the step and every sign of the village(s), from the data folder only (nothing written)."""
    global READONLY
    READONLY = True
    os.environ["CLAUDEBOT_DATA"] = data
    import ctl
    import routine
    import stocks
    import village
    if old:
        stocks.STALE = 10 ** 12             # (the dry run's own: trust an old census)
    b = village.load(data)
    entries = ctl.bots_list()
    ids = {int(e["id"]) for e in entries if str(e.get("id", "")).isdigit()}
    vids = [int(vid)] if vid is not None else [v["id"] for v in b.get("villages") or []]
    L = load()
    for v_id in vids:
        v = village.village_of(b, v_id)
        if v is None:
            print("нет деревни %s" % v_id)
            continue
        mates = sorted(int(k) for k, m in b["members"].items() if str(k).isdigit() and (m or {}).get("village") == v_id
                       and int(k) in ids)
        if not mates:
            print("%s «%s»: жителей нет" % (v_id, v.get("name")))
            continue
        ctx = routine.Ctx(data, mates[0], entries)
        ev = evaluate(ctx, L, every=True)
        c = stocks.census(data) or {}
        age = time.time() - float(c.get("ts") or 0)
        print("== деревня %s «%s»: жителей %d, месяц %s, перепись складов %d мин назад%s, хранится «%s»" % (
            v_id, v.get("name"), len(mates), ev["month"], age // 60,
            " (старая — склады «не знаю»)" if age > stocks.STALE else "", v.get("ladder") or "—"))
        print("   " + record(ev, time.time())["line"])
        for st, rows in ev["all"]:
            mark = " ← ступень" if st["index"] == ev["index"] else " ← дальше" if ev["next"] and st["id"] == ev["next"]["id"] else ""
            print("  %s %s (ключ: %s %s)%s" % (st["id"], st["name"], " или ".join(st["key"]) if st.get("key_any")
                                              else " и ".join(st["key"]), MARK[_key_met(st, rows)], mark))
            for r in rows:
                print("    %s %s%s%s" % (MARK[r["met"]], r["text"], " (ждёт: %s)" % r["wait"] if r["wait"] else "",
                                      " — %s" % r["how"] if r["how"] else " → %s %s" % (r["key"], r["arg"] or "")))
    return 0


def main(argv):
    data = None
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    old = "--old" in argv
    argv = [a for a in argv if a != "--old"]
    if not argv or argv[0] != "show" or not data:
        print(__doc__.strip().splitlines()[-2].strip())
        return 1
    return show(data, argv[1] if len(argv) > 1 else None, old)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
