"""Слой работы — выдатчик работы под агентом: «тело всегда при своём деле» (решение 2, 17.11.2026;
docs/work-layer.md; разбор docs/architecture-review-2026-11-17.md, вариант 1).

The resident's inclinations (inclines.py), aims (aims.py), and veto («не буду») guide the choice
(docs/work-selection.md, «Выбор работы»). Every few seconds a resident with no occupation, running order or urgent
need gets the next meaningful deed —

    score = village need × inclination × nearness × «не бросать начатое» + aim bonus   (± a little chance)

— dry-checked before it is given (item З: the tool, the food for the way, the one booking — a need a neighbour has, a
failure here «because …» for the resident or the whole village —, the veto, and a dry first look of the occupation:
«enough» already, «cannot», no usable deed). 25.10–08.11 «Железный Брод» taught that giving without that check is worse
than not giving.

What it gives is an occupation of occupation.CATALOG (how="работа"), the same way as the soul's `занятие X`: every skill
(32 occupations, the providers, the craft trees) stays; the soul's own occupation or order replaces it at once
(occupation.body_order). An end «готово» is quiet — the soul sees it in its next turn; the second failure in a row of
the same work wakes it with both reasons; an aim reached wakes it. It never eats (decision 4) and knows no work hours
(decision 3: they work at night as players do).

On: village.json villages[i].worklayer "on" (and soul.json worklayer not false). While on, the idle
hands (lifetree node 11) do not run for that resident: their needs are the giver's sources.

Journal: claudebots/N/brain/work.jsonl {t, kind: give|end|none|aim, key, arg, need, score, why, top, status, result}

    python claudebot/worklayer.py [--data DIR] on|off|status <village id>
    python claudebot/worklayer.py [--data DIR] show <bot>        its candidates now (dry, from the files)
"""
import json
import math
import os
import random
import re
import sys
import time

import jsonio
import thresholds

HOW = "работа"
EVERY = (6, 10)             # seconds between two looks at one free resident
AFTER_END = 8               # the last occupation over this lately: a breath first (its «готово» is written)
SOUL_OWN = 180              # the soul stopped its own occupation this lately: its choice stands
JITTER = 0.05
KEEP_BEGUN = 1.5            # its own goal broken off by the night or by time: taken up again before the rest
AIM_BONUS = 0.5
OWN_CRAFT = 0.25            # a craft of a strong inclination with no need of the village: still something to do
OWN_CRAFT_FROM = 1.3        # … from this weight
FAR_W = 0.7
NEAR_SCALE = 150.0
STOPPED_ASIDE = 600         # the soul stopped the given occupation: not the same again so soon
WAKE_FAILS = 2              # failures in a row of the same work that wake the agent
NEED_BOOK_PAD = 300         # a need booked for the occupation's minutes and this much more
JOURNAL = "work.jsonl"
JOURNAL_KEEP = 3000

# The need's weight (villageneeds.NEEDS, the same checks): the food and the dishes first, the stock ahead and scouting last.
NEED_W = {"поручение": 1.0, "посуда": 0.9, "еда-рыба": 0.95, "еда-охота": 0.9, "еда-сбор": 0.95, "еда-корни": 0.9,
          # (короб: only when the stores are full — the bags fill and every work stands; over scouting and new dishes, e13)
          "готовка": 0.85, "растопка": 0.7, "своя цель": 0.8, "навес": 0.6, "хлеб": 0.6, "короб": 0.9, "огород": 0.65,
          "семена": 0.5, "скот": 0.5, "погреб": 0.6, "медь-жила": 0.5, "олово-шахта": 0.45, "железо-шахта": 0.45,
          "стадия": 0.55, "стройка": 0.6, "дорога": 0.45, "рогоз на короб": 0.4, "доска": 0.5, "впрок-рубка": 0.35, "впрок-дрова": 0.4,
          "впрок-глина": 0.35, "впрок-палки": 0.45, "разведка": 0.3}
NEED_DEFAULT = 0.4
LADDER_W = 0.55             # a sign of the village's ladder (ladder.py): as «стадия», under the food and the dishes
# 22.11.2026: виртуальный староста — the village's tasks of the day (eldertasks.py) come as the village's own needs: above
# an ordinary need (стройка 0.6, a ladder sign 0.55), under a player's errand (1.0) and the food (0.9–0.95); by prio 1…3
ELDER_W = {1: 0.85, 2: 0.75, 3: 0.65}
POSTPONE_K = 0.35           # a need put off for now: still there when nothing else is, never first
# what guards life is never put off — nor the new store when the stores are full (the need is there only then): every work
# stands on the full bags (26.11 «Проба» e13: the elder put «короб» off to day 42, «рогоза поблизости нет», with 64 papyrus
# stems with tops 66–160 m off — the cut had asked only for coopersreed)
POSTPONE_NEVER = ("поручение", "еда-", "готовка", "посуда", "короб")
ELDER_WHY_KEEP = 60         # the need's own words kept after the task's why while this short
# What grows round the village is the same for all: a failure of these is the village's (17.11 stand: unripe berries given
# to Велимир, then Забава, then Велимир again, «уже пробовал(а) и не вышло» each time)
VILLAGE_WIDE_KEYS = {"ягоды", "грибы", "собирательство", "корни", "семена", "мёд"}
OWN_CRAFT_KEYS = {"лес": ("дрова", "рубка", "торф"), "гончарное дело": ("глина",), "собирательство": ("ягоды", "корни"),
                  "рыбалка": ("рыбалка",), "охота": ("охота",), "земледелие": ("огород",), "готовка": ("готовка",),
                  "разведка": ("разведка",), "стройка": ("стройка",), "горное дело": ("разведка руды",)}


def _occ():
    import occupation
    return occupation


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ---- on / off ----

def village_on(ctx):
    import village
    v = village.village_of(getattr(ctx, "board", None) or {"villages": []}, getattr(ctx, "vid", None))
    return bool(v) and str(v.get("worklayer") or "").lower() in ("on", "true", "1", "да")


def resident_on(data, bot):
    s = _occ().soul(data, bot) or {}
    return bool(s.get("on")) and s.get("worklayer") is not False


def on_for(ctx):
    try:
        return getattr(ctx, "vid", None) is not None and village_on(ctx) and resident_on(ctx.data, ctx.id)
    except Exception:      # noqa: BLE001
        return False


def on_for_bot(data, bot):
    """The same from the files (brains.py, lifetree): no Ctx at hand."""
    try:
        import village
        board = village.load(data)
        vid = village.place_of(board, int(bot))
        v = village.village_of(board, vid)
        return bool(v) and str(v.get("worklayer") or "").lower() in ("on", "true", "1", "да") and resident_on(data, bot)
    except Exception:      # noqa: BLE001
        return False


def set_flag(data, vid, on):
    import village

    def fn(b):
        v = village.village_of(b, int(vid))
        if v is None:
            return "нет деревни %s" % vid
        v["worklayer"] = "on" if on else "off"
        return "слой работы деревни «%s»: %s" % (v.get("name"), "включён" if on else "выключен")
    return village._change(data, fn)


# ---- the journal ----

def _jpath(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", JOURNAL)


def journal(data, bot, row):
    p = _jpath(data, bot)
    try:
        jsonio.append_line(p, dict(row, t=round(time.time(), 1)))
        if os.path.getsize(p) > 2_000_000:
            with open(p, encoding="utf-8") as f:
                lines = f.readlines()[-JOURNAL_KEEP:]
            jsonio.write_text(p, "".join(lines))
    except OSError:
        pass


def recent(data, bot, n=20):
    try:
        with open(_jpath(data, bot), encoding="utf-8") as f:
            lines = f.readlines()[-500:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
        if len(out) >= n:
            break
    return out


# ---- the candidates ----

class Cand:
    __slots__ = ("key", "arg", "need", "why", "w", "aim", "keep", "score", "group", "own", "base", "elder")

    def __init__(self, key, arg, need, why, w, aim=None, keep=1.0, own=False):
        self.key, self.arg, self.need, self.why, self.w = key, arg or "", need, why, w
        self.aim, self.keep, self.own, self.score, self.group = aim, keep, own, 0.0, None
        self.base, self.elder = None, None      # a village task's: the plain need it stands for, the task's id

    def words(self):
        return "%s%s" % (self.key, " " + self.arg if self.arg else "")

    def row(self):
        return {"key": self.key, "arg": self.arg, "need": self.need, "score": round(self.score, 3), "why": self.why}


def _needs(ctx):
    import villageneeds
    for need, (key, arg), check, _keys, own in villageneeds.NEEDS:
        try:
            words = check(ctx)
        except Exception:      # noqa: BLE001 — a need that cannot be judged: not this one
            words = None
        if not words:
            continue
        if isinstance(words, tuple):
            words, key, arg = words
        yield Cand(key, arg, need, str(words), NEED_W.get(need, NEED_DEFAULT),
                   keep=KEEP_BEGUN if need == "своя цель" else 1.0, own=own)


def candidates_raw(ctx):
    """Every candidate with its weight (not yet scored, nor checked), the same (key, arg) once."""
    import aims
    import inclines
    out = {}
    seen = {}               # need -> (key, arg) it came with (a village task finds its need though another took the slot)

    def put(c):
        k = (c.key, c.arg)
        seen.setdefault(c.need, k)
        old = out.get(k)
        if old is None or c.w * c.keep > old.w * old.keep:
            if old is not None and old.aim and not c.aim:
                c.aim = old.aim
            out[k] = c
        elif c.aim and not old.aim:
            old.aim = c.aim
    for c in _needs(ctx):
        put(c)
    try:                    # the village's ladder (ladder.py): its next step's signs, as «стадия»; the sign's inclination
        import ladder
        for lc in ladder.candidates(getattr(ctx, "rt", None), ctx, time.time()):
            c = Cand(lc["key"], lc["arg"], "лестница:%s" % lc["sign"], lc["why"], LADDER_W, own=lc["key"] == "цель")
            c.group = lc.get("group")
            put(c)
    except Exception:      # noqa: BLE001 — no ladder: the needs as before
        pass
    try:                    # (before the tools: a task's tool comes with the task's weight, a put-off need's waits too)
        _elder(ctx, out, seen)
    except Exception:      # noqa: BLE001 — a task file that cannot be read so: the candidates as they are
        pass
    steps = aims.steps(ctx)
    for key, arg, why, aim in steps:
        hit = next((c for (k, a), c in out.items() if k == key and (a == arg or not arg)), None)
        if hit is not None:
            hit.aim = aim
            continue
        put(Cand(key, arg, "замысел:%s" % aim.get("tpl"), "замысел «%s»: %s" % (aim.get("words"), why), 0.45, aim=aim,
                 own=True))
    # A work whose tool is not in the bag: the tool first, by its tree (`хочу лопата`: from the store, or made of flint) —
    # as a player makes a shovel before digging clay (17.11 stand: «глина» for «посуда» refused «нужна лопата» all hour)
    occ = _occ()
    try:
        bag = occ._bag_codes(ctx.state())
    except Exception:      # noqa: BLE001
        bag = []
    for c in list(out.values()):
        tool = (occ.BY_KEY.get(c.key) or {}).get("tool")
        if not tool or any(str(x).startswith(tool + "-") for x in bag) or tool not in occ.TOOL_RU:
            continue
        name = occ.TOOL_RU[tool]
        t = Cand("цель", "%s*1" % name, "орудие:%s" % tool, "для «%s» нужен %s: %s" % (c.key, name, c.why),
                 c.w * 0.95, aim=c.aim, keep=c.keep, own=True)
        put(t)
    w = inclines.load(ctx.data, ctx.id).get("w") or {}
    for g, v in w.items():
        if v < OWN_CRAFT_FROM:
            continue
        for key in OWN_CRAFT_KEYS.get(g, ()):
            if not any(k == key for k, _a in out):
                put(Cand(key, "", "своё:%s" % key, "своё ремесло (%s)" % g, OWN_CRAFT, own=True))
    return list(out.values())


# ---- the village's tasks of the day (22.11.2026: виртуальный староста; eldertasks.py) ----

def elder_tasks(ctx):
    """(the tasks this resident may take, {need: why} put off) while the village's elder is on, else ([], {}). Read once
    per count: a caller that sets ctx._elder_memo = {} (idlemenu.compute_all, elder_menu) shares the one read."""
    memo = getattr(ctx, "_elder_memo", None)
    if isinstance(memo, dict) and "got" in memo:
        return memo["got"]
    got = _elder_read(ctx)
    if isinstance(memo, dict):
        memo["got"] = got
    return got


def _elder_read(ctx):
    vid = getattr(ctx, "vid", None)
    if vid is None:
        return [], {}
    try:
        import eldertasks
        import village
        board = getattr(ctx, "board", None)
        if isinstance(board, dict) and board.get("villages") is not None:     # (the board the context holds: no 2nd load)
            v = village.village_of(board, vid)
            on = village._agent_flag(v, "elder") if v is not None else village.AGENT_DEFAULT.get("elder", False)
        else:
            on = village.agent_on(ctx.data, vid, "elder")
        if not on:
            return [], {}
        rec = eldertasks.load(ctx.data, vid)
        if not rec.get("tasks") and not rec.get("postpone"):
            return [], {}
        # (eldertasks.active / for_bot / postponed over one read of the file)
        day = eldertasks.today(ctx.data)
        act = sorted((t for t in rec["tasks"] if t.get("status", "open") == "open"
                      and int(t.get("from") or 0) <= day <= int(t.get("until") or day)),
                     key=lambda t: (int(t.get("prio") or 2), str(t.get("id"))))
        mine = [t for t in act if eldertasks.suits(t, ctx.id) is not False]
        off = {str(p["need"]): str(p.get("why") or "") for p in rec["postpone"] if day <= int(p.get("until") or day)}
        return mine, off
    except Exception:      # noqa: BLE001 — unread: as if there were none
        return [], {}


def _elder_w(task):
    return ELDER_W.get(int(_num(task.get("prio"), 2)), ELDER_W[2])


def _elder_why(task, words):
    why = str(task.get("why") or "").strip() or str(words or "")
    if words and words != why and len(str(words)) <= ELDER_WHY_KEEP:
        why = "%s — %s" % (why.rstrip("."), words)
    return why


def _elder(ctx, out, seen):
    """The tasks laid over the candidates (in place): a task of a need the layer has takes that candidate (its need
    «староста:<id>», its weight up, the task's why); a goal task is a candidate of its own, booked as a shared need; a need
    put off weighs less. A task with no candidate now (its need not open) is not made up."""
    tasks, off = elder_tasks(ctx)
    if not tasks and not off:
        return
    import eldertasks
    for t in tasks:
        nk = eldertasks.need_key(t)
        if t.get("kind") == "goal":
            if str(t.get("key") or "цель") != "цель" or not t.get("arg"):
                continue
            k = ("цель", str(t["arg"]))
            old = out.get(k)
            c = Cand("цель", k[1], nk, _elder_why(t, ""), _elder_w(t), aim=old.aim if old else None, own=False)
            c.base = old.need if old is not None else None
        else:
            want = str(t.get("need") or ("стройка" if t.get("kind") == "project" else ""))
            # («project»: the layer's «стройка» does not say which order — the board's order decides; it is boosted whole)
            c = next((x for x in out.values() if x.need == want and x.elder is None), None)
            if c is None and want in seen:
                x = out.get(seen[want])
                c = x if x is not None and x.elder is None else None
            if c is None:
                continue
            c.base, c.need = want, nk
            c.w = max(c.w, _elder_w(t))
            c.why = _elder_why(t, c.why)
        c.elder = str(t.get("id"))
        out[(c.key, c.arg)] = c
    for c in out.values():
        if c.elder is None and c.need in off and not str(c.need).startswith(POSTPONE_NEVER):
            c.w *= POSTPONE_K
            c.why = "%s (подождёт%s)" % (c.why, ": " + off[c.need] if off[c.need] else "")


def elder_menu(rt, ctx, now=None):
    """The menu's view of the tasks (idlemenu.from_elder) under the layer: [(task, its candidate, why not now | None)];
    a task with no candidate now is left out."""
    now = time.time() if now is None else now
    own_memo = elder_memo(ctx)              # (candidates_raw below reads the same tasks: one read)
    try:
        return _elder_menu(rt, ctx, now)
    finally:
        if own_memo:
            elder_memo(ctx, False)


def elder_memo(ctx, on=True):
    """Start (True: one was started here) or end the one read of the tasks for a count."""
    try:
        if not on:
            ctx._elder_memo = None
            return False
        if isinstance(getattr(ctx, "_elder_memo", None), dict):
            return False
        ctx._elder_memo = {}
        return True
    except Exception:      # noqa: BLE001 — a context that keeps no attributes: read each time
        return False


def _elder_menu(rt, ctx, now):
    tasks, _off = elder_tasks(ctx)
    if not tasks:
        return []
    no, _first = veto(ctx.data, ctx.id, now)
    ctx.menu_dry = True                     # (villageneeds._n_build: no order put on the board by a mere look)
    try:
        cands = candidates_raw(ctx)
        out = []
        for t in tasks:
            c = next((x for x in cands if x.elder == str(t.get("id"))), None)
            if c is not None:
                out.append((t, c, blocked(rt, ctx, c, now, no)))
    finally:
        ctx.menu_dry = False
    return out


def _near(ctx, key):
    occ = _occ()
    if key in occ.FAR_KEYS:
        return FAR_W
    e = occ.BY_KEY.get(key) or {}
    if not e.get("village"):
        return 1.0
    pos = ctx.pos()
    spots = [s["pos"] for s in (ctx.view.get("stores") or []) if s.get("pos")] or (
        [ctx.view["center"]] if ctx.view.get("center") else [])
    if not pos or not spots:
        return 1.0
    d = min(math.dist([pos[0], pos[-1]], [p[0], p[-1]]) for p in spots)
    return 1.0 / (1.0 + d / NEAR_SCALE)


def score(ctx, cands, rng=None):
    import inclines
    rng = rng or random
    for c in cands:
        c.group = c.group or inclines.group_of(c.key, c.arg)      # (a ladder's sign comes with its own group)
        incl = inclines.weight(ctx.data, ctx.id, c.group)
        c.score = c.w * incl * _near(ctx, c.key) * c.keep + (AIM_BONUS if c.aim else 0.0)
        c.score *= 1.0 + rng.uniform(-JITTER, JITTER)
    return sorted(cands, key=lambda c: -c.score)


# ---- the veto (stage 2 commands write it; the giver reads it now) ----

VETO = "veto.json"          # brain/: {"no": {key: {until, why}}, "first": {key: {until, why}}}


def veto(data, bot, now=None):
    now = time.time() if now is None else now
    raw = jsonio.read(os.path.join(data, "claudebots", str(int(bot)), "brain", VETO), {}) or {}
    live = lambda d: {k: v for k, v in (d or {}).items() if _num((v or {}).get("until")) > now}     # noqa: E731
    return live(raw.get("no")), live(raw.get("first"))


# ---- the dry check: can it start? ----

def _need_key(ctx, need):
    return "need:%s:%s" % (ctx.vid, need)


def _fail_what(c):
    return c.need if not str(c.need).startswith(("замысел:", "своё:")) else c.key


HUNGRY_TRIP = thresholds.SAT_EAT  # 0.45         # satiety share under which no far work is given (lifetree.SAT_EAT: its own food is eaten
                            # from here — what and when is the agent's, decision 4; the giver only does not send it away)


def _hungry(ctx):
    try:
        b = ctx.body() or {}
        return b.get("sat") is not None and b.get("satMax") and float(b["sat"]) / float(b["satMax"]) < HUNGRY_TRIP
    except (TypeError, ValueError):
        return False


def _holds_need(data, bot, need):
    """The resident's occupation runs and is the one given for this need (else its booking is stale)."""
    o = _occ().load(data, bot)
    d = o.get("detail") or {} if o else {}
    # (a village task's occupation holds its plain need too: detail «base»)
    return _occ().running(o) and (d.get("need") == need or (d.get("base") is not None and d.get("base") == need))


def _goal_taken(ctx, arg):
    """A neighbour runs a goal of the same tree (a village task's goal: as a ladder's, ladder._neighbour_at): its name."""
    occ = _occ()
    tid = occ.goal_arg({"arg": arg})[0]
    for r in ctx.residents():
        if r == ctx.id:
            continue
        o = occ.load(ctx.data, r)
        if occ.running(o) and o.get("what") == "цель" and occ.goal_arg(o)[0] == tid:
            return ctx.name(r)
    return None


EMPTY_DONE = re.compile(r"уже есть|уже пробовал|тело не нашло|нечего делать|делать было нечего|не за что", re.I)


def empty_done(occ):
    """«готово» that did nothing (liveliness.ALREADY): «уже есть», «уже пробовал», «тело не нашло» — no success."""
    return not int(occ.get("done") or 0) and (bool(EMPTY_DONE.search(str(occ.get("result") or "")))
                                              or str(occ.get("result") or "").startswith("довольно"))


def blocked(rt, ctx, c, now, no=None):
    """Why this candidate cannot be given now (words), or None."""
    import booking
    import villageneeds
    occ = _occ()
    if no and c.key in no:
        return "не буду: %s" % ((no[c.key] or {}).get("why") or "сам(а) так сказал(а)")
    try:                    # a hostile night (29.11): work in the village and near it; far trips wait for the dawn
        import nightwatch
        far = nightwatch.far_wait(ctx.data, ctx.id, c.key, ctx.state())
    except Exception:      # noqa: BLE001
        far = None
    if far:
        return far
    if c.key in occ.PACK_KEYS and _hungry(ctx):
        return "далеко, а живот пустеет — сначала еда (твоё решение)"
    if not c.own:
        for need in (c.need,) + ((c.base,) if c.base else ()):     # (a village task's: its plain need booked too)
            h = booking.holder(ctx.data, _need_key(ctx, need), now)
            if h and h.get("who") is not None and int(h["who"]) != int(ctx.id):
                if _holds_need(ctx.data, h["who"], need):
                    return "уже у соседа: %s" % ctx.name(h["who"])
                booking.release(ctx.data, _need_key(ctx, need))     # (a stale booking: its occupation is over — no ping-pong)
        if c.elder is not None and c.key == "цель":
            # (a task's goal: not any neighbour's goal — the same task, its plain need, or the same tree)
            who = villageneeds._taken(ctx, c.need) or (c.base and villageneeds._taken(ctx, c.base)) or _goal_taken(ctx, c.arg)
        else:
            who = villageneeds._taken(ctx, c.need, c.key) or (c.base and villageneeds._taken(ctx, c.base, c.key))
        if who:
            return "уже у соседа: %s" % who
    whats = (_fail_what(c),) + ((c.base,) if c.base and not str(c.base).startswith(("замысел:", "своё:")) else ())
    for what in whats:
        for scope in (booking.scope_bot(ctx.id), booking.scope_village(ctx.vid)):
            f = booking.failed(ctx.data, scope, what, now)
            if f:
                return "здесь не вышло%s: %s" % (" у деревни" if scope.startswith("v") else "", f.get("why") or "")
    if (rt.st.get("aside") or {}).get("work-" + c.key, 0) > now:
        return "отложено"
    try:                    # came to nothing lately (its own, or a neighbour's here), or its thing at hand (idlemenu, 17.11)
        import idlemenu
        tails = getattr(ctx, "_menu_tails", None)
        if tails is None:
            tails = {}
            try:
                ctx._menu_tails = tails
            except Exception:      # noqa: BLE001
                pass
        why = idlemenu.spoiled(ctx, c.key, c.arg, now, tails)
        if why:
            return why
        if idlemenu.have_already(ctx, c.key, c.arg):
            return "уже есть"
    except Exception:      # noqa: BLE001 — not judged so: the checks below
        pass
    if c.key == "цель" and c.arg:
        # A goal of the trees: by the graph first (goals.check — «меди не знаю, где взять», «уже есть»), not by its first
        # deed only (17.11 stand: «посуда» given, failed at its first look «не выходит отсюда»)
        try:
            import goals
            tid, _, n = c.arg.partition("*")
            chk = goals.check(ctx, rt, tid.replace("_", " "), int(_num(n, 1)) or 1, ctx.data)
            if chk.get("done"):
                return "уже есть"
            if chk.get("ok") is False:
                return str(chk.get("words") or "так не выйдет")[:160]
        except Exception:      # noqa: BLE001 — not checked by the graph: the dry look below
            pass
    why = occ.precheck(ctx.data, ctx.id, occ.BY_KEY.get(c.key), c.arg, state=ctx.state())
    if why:
        return why
    if not villageneeds.doable(rt, ctx, c.key, c.arg, now):
        return "сейчас не за что взяться"
    return None


def candidates(ctx, rt=None, n=5, now=None):
    """The best n candidates that pass the dry check: [{key, arg, need, score, why}] — for the soul's menu too."""
    now = time.time() if now is None else now
    rt = rt or getattr(ctx, "rt", None)
    no, first = veto(ctx.data, ctx.id, now)
    cands = score(ctx, candidates_raw(ctx))
    for c in cands:
        if c.key in first:
            c.score += 2.0
    cands.sort(key=lambda c: (layer(c, first), -c.score))
    out = []
    for c in cands:
        if rt is not None and blocked(rt, ctx, c, now, no):
            continue
        out.append(c.row())
        if len(out) >= n:
            break
    return out


def menu_items(rt, ctx, now=None, n=4):
    """The soul's idle menu (idlemenu.from_needs) under the work layer: its best dry-checked candidates as menu items."""
    import idlemenu
    ctx.menu_dry = True                     # (villageneeds._n_build: no order put on the board by a mere look)
    try:
        rows = candidates(ctx, rt, n, now)
    finally:
        ctx.menu_dry = False
    return [{"src": "работа" if not str(r["need"]).startswith("замысел:") else "замысел", "need": r["need"],
             "title": idlemenu.title_of(r["key"], r["arg"]), "why": r["why"], "cmd": idlemenu.command_of(r["key"], r["arg"])}
            for r in rows]


# ---- the ends of what it gave ----

def settle(rt, ctx, last, now):
    """The giver's last occupation is over: its result journaled; done — the habit grows, its failure ladder cleared;
    failed — the failure booked for the resident (the village's for a need that is the same for all), and the second
    failure in a row wakes the agent; stopped by the soul — not the same again for a while."""
    import booking
    import inclines
    flags = rt.st.setdefault("flags", {})
    occ = _occ()
    if not last or occ.running(last) or flags.get("work-seen") == last.get("started"):
        return None
    flags["work-seen"] = last.get("started")
    if last.get("how") != HOW:
        return None
    det = last.get("detail") or {}
    need = det.get("need") or last.get("what")
    key = last.get("what")
    st, res = last.get("status"), str(last.get("result") or "")
    booking.release_all(ctx.data, ctx.id, "need:%s:" % ctx.vid)
    journal(ctx.data, ctx.id, {"kind": "end", "key": key, "arg": last.get("arg") or "", "need": need, "status": st,
                               "result": res[:200], "empty": st == "done" and (occ.not_begun(last, st) or empty_done(last)), "secs": round(_num(last.get("ended"), now) - _num(last.get("started"), now))})
    fails = flags.setdefault("work-fails", {})
    what = need if not str(need).startswith(("замысел:", "своё:")) else key
    if st == "done" and not occ.not_begun(last, st) and not empty_done(last):
        inclines.grew(ctx.data, ctx.id, key, last.get("arg") or "")
        booking.cleared(ctx.data, booking.scope_bot(ctx.id), what)
        fails.pop(key, None)
        return None
    if st == "stopped":
        rt.st.setdefault("aside", {})["work-" + key] = now + STOPPED_ASIDE
        return None
    # failed, or «done» with nothing begun: a failure here, with its reason
    import villageneeds
    wide = need in villageneeds.VILLAGE_WIDE or key in VILLAGE_WIDE_KEYS or (det.get("base") or "") in villageneeds.VILLAGE_WIDE
    scope = booking.scope_village(ctx.vid) if wide else booking.scope_bot(ctx.id)
    booking.fail(ctx.data, scope, what, res or st, at=(det.get("at") or None), who=ctx.id, now=now)
    row = fails.setdefault(key, {"n": 0, "why": []})
    row["n"] = int(row.get("n") or 0) + 1
    row["why"] = (list(row.get("why") or []) + [res[:160]])[-WAKE_FAILS:]
    if row["n"] >= WAKE_FAILS:
        fails.pop(key, None)
        _wake(rt, "[работа] «%s» дважды не вышло: %s. Тело пока возьмётся за другое; если знаешь, как помочь делу, — "
                  "скажи или возьми сам." % (key + (" " + last["arg"] if last.get("arg") else ""), "; ".join(row["why"])),
              "failed")
    return None


def _wake(rt, text, status="done"):
    b = getattr(rt, "brain", None)
    try:
        rt.note(text[:200])
    except Exception:      # noqa: BLE001
        pass
    if b is not None:
        try:
            b.take({"type": "occupation", "t": time.time(), "msg": text, "what": "работа", "status": status})
        except Exception:      # noqa: BLE001
            pass


def _aims(rt, ctx, now):
    import aims
    try:
        for a in aims.look(ctx, now):
            journal(ctx.data, ctx.id, {"kind": "aim", "status": "done", "tpl": a.get("tpl"), "why": a.get("words"),
                                       "secs": round(now - _num(a.get("since"), now))})
            _wake(rt, "[замысел] Достигнут: «%s» (%s)." % (a.get("words"), a.get("progress") or "готово"))
        new = aims.seed(ctx, now)
        if new is not None:
            journal(ctx.data, ctx.id, {"kind": "aim", "status": "set", "tpl": new.get("tpl"), "why": new.get("words")})
    except Exception as ex:      # noqa: BLE001 — the aims unread: the work goes on without them
        rt.note("замыслы: %s: %s" % (type(ex).__name__, str(ex)[:120]))


# ---- the look ----

def free(rt, ctx, last, now):
    """Why this resident is not the giver's now (words), or None."""
    occ = _occ()
    if occ.running(last):
        return "занят: %s" % last.get("what")
    ended = _num((last or {}).get("ended"))
    if ended and now - ended < AFTER_END:
        return "только что освободился"
    if last and last.get("how") != HOW and last.get("status") == "stopped" and now - ended < SOUL_OWN \
            and not re.match(r"сменил занятие|пауза", str(last.get("result") or "")):
        return "душа сама остановила своё"
    if (ctx.body() or {}).get("task"):
        return "тело занято"
    if rt.paused():
        return "распорядок на паузе"
    return None


def _why(ctx, c, cands):
    """The shadow chooser's line for the work given (chooser.py, Д5 step 1): the elder's task is layer 4, the rest 5; the
    candidates are this one and the next ranked after it. A side look: it never fails the giver."""
    try:
        import chooser

        def src(x):
            return "worklayer.elder" if x.elder is not None else "worklayer.give"
        at = cands.index(c)
        chooser.note(ctx.data, ctx.id, src(c), c.words(), candidates=[(src(x), x.words(), None, x.score) for x in cands[at:at + 3]])
    except Exception:      # noqa: BLE001
        pass


WORD_NEEDS = ("поручение", "своя цель")       # the word: a player's errand, the resident's own goal broken off
VILLAGE_BODY = ("еда-", "готовка")              # the village's food: beside the elder's tasks, never under the stock


def layer(c, first=()):
    """Д5 step 4 (chooser layers; the owner 29.11: the elder's duty goes over what the code finds worth doing): 3 the word
    (an errand, its own goal, what its agent put first), 4 the village's duties (the elder's task) and its food, 5 the
    rest. Inside a layer, by score as before."""
    need = str(c.need or "")
    if need in WORD_NEEDS or c.key in first:
        return 3
    if c.elder is not None or need.startswith(VILLAGE_BODY):
        return 4
    return 5


def give(rt, ctx, now=None):
    """occupation.soul_tick, a resident without an occupation and nothing urgent: an occupation given (True), or
    nothing (False — its reason in flags «work-none» for the soul's «без дела»)."""
    now = time.time() if now is None else now
    flags = rt.st.setdefault("flags", {})
    if now < _num(flags.get("work-at")):
        return False
    flags["work-at"] = now + random.uniform(*EVERY)
    if not on_for(ctx):
        return False
    occ = _occ()
    last = occ.load(ctx.data, ctx.id)
    settle(rt, ctx, last, now)
    try:
        import villageneeds
        villageneeds.remember_goal(rt, ctx, last, now)     # (its own goal broken off by the night: «своя цель»)
    except Exception:      # noqa: BLE001
        pass
    _aims(rt, ctx, now)
    if free(rt, ctx, last, now):
        return False
    no, first = veto(ctx.data, ctx.id, now)
    cands = score(ctx, candidates_raw(ctx))
    for c in cands:
        if c.key in first:
            c.score += 2.0
    cands.sort(key=lambda c: (layer(c, first), -c.score))
    refused = []
    for c in cands:
        why = blocked(rt, ctx, c, now, no)
        if why:
            refused.append("%s — %s" % (c.words(), why))
            continue
        said = occ.command(ctx.data, ctx.id, [c.key] + ([c.arg] if c.arg else []), {"почему": c.why}, now=now)
        if not str(said).startswith("занятие:"):
            import booking
            booking.fail(ctx.data, booking.scope_bot(ctx.id), _fail_what(c), str(said)[:200], who=ctx.id, now=now)
            refused.append("%s — %s" % (c.words(), str(said)[:80]))
            continue
        minutes = occ.MINUTES[1]

        def fn(o, c=c):
            if not occ.running(o):
                return False
            o["how"] = HOW
            d = o.setdefault("detail", {})
            d["need"] = c.need
            if c.base:
                d["base"] = c.base                  # (a village task's plain need: neighbours see it held)
            d["score"] = round(c.score, 3)
            if c.aim:
                d["aim"] = c.aim.get("tpl")
        cur = occ.update(ctx.data, ctx.id, fn) or {}
        minutes = int(_num(cur.get("minutes"), minutes))
        if not c.own:
            import booking
            booking.book(ctx.data, _need_key(ctx, c.need), ctx.id, minutes * 60 + NEED_BOOK_PAD, for_=c.words(), now=now)
            if c.base:                              # (the plain need too: no neighbour takes it by the plain way meanwhile)
                booking.book(ctx.data, _need_key(ctx, c.base), ctx.id, minutes * 60 + NEED_BOOK_PAD, for_=c.words(),
                             now=now)
        flags.pop("work-none", None)
        top = [x.row() for x in cands[:3]]
        rt.note("работа: %s — %s" % (c.words(), c.why))
        journal(ctx.data, ctx.id, {"kind": "give", "key": c.key, "arg": c.arg, "need": c.need, "score": round(c.score, 3),
                                   "why": c.why, "aim": (c.aim or {}).get("tpl"), "top": top,
                                   "refused": refused[:6]})
        _why(ctx, c, cands)
        return True
    words = "; ".join(refused[:4]) if refused else "у деревни нужд нет, своих замыслов и ремёсел — тоже"
    if flags.get("work-none") != words:
        journal(ctx.data, ctx.id, {"kind": "none", "why": words[:400]})
    flags["work-none"] = words
    return False


def none_words(data, bot):
    """Why the giver found nothing at its last look (for the soul's «без дела»), or ""."""
    flags = (jsonio.read(os.path.join(data, "claudebots", str(int(bot)), "brain", "routine.json"), {}) or {}).get("flags") or {}
    w = flags.get("work-none")
    return (" Работы не нашлось: %s." % str(w)[:300]) if w else ""


# SOUL.md's line of before, and what stands in its place for a resident under the work layer (brains.persona)
SOUL_IDLE = "никто не ведёт тебя по распорядку: не выберешь ничего — тело просто постоит."
SOUL_BUSY = ("никто не ведёт тебя по распорядку, но и стоять тело не станет: само берёт дело по нуждам деревни, твоим "
             "склонностям и замыслам (в «Сейчас» видно, какое и почему). Выбирать занятие на каждый шаг не нужно — твоё "
             "дело говорить с людьми, решать развилки, держать замыслы; своё `занятие …` — когда хочешь другого.")


def turn_words(data, bot, occ=None):
    """For the soul's turn: the body takes its work itself — this one and why; its inclinations and aims; how to change."""
    import aims
    import inclines
    out = []
    if occ and _occ().running(occ) and occ.get("how") == HOW:
        out.append("Тело само взялось за «%s» — %s" % (occ.get("what") + (" " + occ["arg"] if occ.get("arg") else ""),
                                                       occ.get("why") or "по нужде деревни"))
    else:
        out.append("Тело само берёт дело по нуждам деревни, твоим склонностям и замыслам")
    try:
        out.append(inclines.words(data, bot))
    except Exception:      # noqa: BLE001
        pass
    try:
        rec = aims.load(data, bot)
        act = [a for a in rec["aims"] if a.get("status") == "active"]
        if act:
            out.append("замыслы: " + "; ".join(aims.aim_words(a) for a in act))
    except Exception:      # noqa: BLE001
        pass
    out.append("выбирать занятие не нужно: тело при деле само. Своё `занятие …` — только если хочешь другого, чем оно "
               "занято (или если кто-то попросил)")
    return ". ".join(out)


def main(argv):
    data = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    if len(argv) >= 3 and argv[1] in ("on", "off"):
        print(set_flag(data, int(argv[2]), argv[1] == "on"))
        return 0
    if len(argv) >= 3 and argv[1] == "show":
        for r in recent(data, int(argv[2]), 15):
            print(json.dumps(r, ensure_ascii=False)[:300])
        return 0
    if len(argv) >= 3 and argv[1] == "status":
        import village
        v = village.village_of(village.load(data), int(argv[2]))
        print("слой работы: %s" % ((v or {}).get("worklayer") or "off"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
