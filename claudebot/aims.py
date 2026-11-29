"""Замыслы жителя — 1–3 долгие личные цели с признаком «готово» (docs/work-layer.md §5; разбор 17.11, пункт Д).

A goal of «хочу нож» lives minutes; an aim lives for weeks: «посуда на всех», «поленница на зиму», «запас еды». Its sign
is checked by the code in the world (the census of the stores and the bags, the food budget, the board); its steps are
occupations the work giver (worklayer.py) favours. With none, the code sets the first by the resident's strongest
inclination; the soul sees it in its turn and may set its own (stage 2: `замысел …`).

claudebots/N/brain/aims.json  {"aims": [{id, tpl, words, group, by, since, status: active|done|dropped, doneAt, why}]}

    TEMPLATES[tpl] = (words, group, sign(ctx) -> (met, progress words), steps(ctx) -> [(key, arg, why)])
    active(data, bot) -> [aim]           seed(ctx) -> aim | None (one set by the code when none is active)
    look(ctx) -> [aim reached now]       steps(ctx) -> [(key, arg, why, aim)] of the active aims
    words(ctx) -> «замысел: посуда на всех (2 из 3 мисок)»
"""
import jsonio
import os
import re
import time

import thresholds

FILE = "aims.json"
MAX_ACTIVE = 3
LOOK_EVERY = 120            # seconds between two looks at the signs of one resident's aims
KEEP_DONE = 20

POT_RX = r"^claypot-[a-z]+-(fired|cooked)$"
BOWL_RX = r"^bowl-[a-z]+-(fired|meal)$"
FIREWOOD_RX = r"^firewood$"
FIREWOOD_AIM = 48
FOOD_AIM = thresholds.FOOD_DAYS_AIM         # 3.0 days of food: the aim «запас еды»


def _count(ctx, rx):
    import villageneeds
    return int(villageneeds._village_count(ctx, rx) or 0)


def _residents(ctx):
    try:
        return max(1, len(ctx.residents()))
    except Exception:      # noqa: BLE001
        return 1


# ---- the templates: words, group, sign, steps ----

def _dishes_sign(ctx):
    pots, bowls, want = _count(ctx, POT_RX), _count(ctx, BOWL_RX), _residents(ctx)
    return pots >= 1 and bowls >= want, "котелков %d из 1, мисок %d из %d" % (pots, bowls, want)


CLAY_ENOUGH = 24            # clay in the bag and the village's stores: this much, no digging for the dishes


def _clay_short(ctx):
    """The dishes' clay is short: under CLAY_ENOUGH in the bag and the stores together (26.11 «Проба» e13: «глина на посуду»
    offered to Ярополк with 111 clay in his bag and 128 in the village's one basket — the bags of Тёплый Брод filled with clay,
    ~500 of it, the stores full, no room left for the tops of a new basket)."""
    try:
        import occupation
        return occupation._village_has(ctx, r"^clay-") < CLAY_ENOUGH
    except Exception:      # noqa: BLE001
        return True


def _dishes_steps(ctx):
    pots, bowls, want = _count(ctx, POT_RX), _count(ctx, BOWL_RX), _residents(ctx)
    clay = [("глина", "", "глина на посуду")] if _clay_short(ctx) else []
    if pots < 1:
        return [("цель", "посуда*1", "котелка в деревне нет")] + clay
    if bowls < want:
        return [("цель", "миска*%d" % (ctx.count(r"^bowl-[a-z]+-fired$") + min(4, want - bowls)),
                 "мисок %d, а жителей %d" % (bowls, want))] + [(k, a, "глина на миски") for k, a, _w in clay]
    return []


def _fuel(ctx):
    """(fuel the village has, what it wants): firewood, aged firewood and peat bricks as the census and the bags hold them,
    against fuelbudget.need (17.11: the sign counted only «firewood» and a flat 48 — the aged firewood and the peat were
    not fuel to it)."""
    import fuelbudget
    return fuelbudget.have(ctx)["fuel"], fuelbudget.need(ctx)


def _wood_sign(ctx):
    n, aim = _fuel(ctx)
    return n >= aim, "дров %d из %d" % (n, aim)


def _wood_steps(ctx):
    n, aim = _fuel(ctx)
    if n >= aim:
        return []
    return [("дрова", "", "дров на зиму %d из %d" % (n, aim)),
            ("рубка", "", "брёвна на дрова")]


def _food_days(ctx):
    import commonboard
    d = commonboard.food_days(ctx)
    return float(d) if d is not None else 0.0


def _food_sign(ctx):
    d = _food_days(ctx)
    return d >= FOOD_AIM, "еды на %.1f дн. из %.0f" % (d, FOOD_AIM)


def _food_steps(ctx):
    why = "запас еды на %.1f дн. из %.0f" % (_food_days(ctx), FOOD_AIM)
    return [("рыбалка", "", why), ("ягоды", "", why), ("корни", "", why), ("охота", "", why), ("готовка", "", why),
            ("собирательство", "", why)]


def _cellar_sign(ctx):
    cel = ((getattr(ctx, "view", None) or {}).get("done") or {}).get("cellar")
    ok = isinstance(cel, dict) and cel.get("state") == "sealed"
    return ok, "погреб закрыт" if ok else "погреба ещё нет"


def _cellar_steps(ctx):
    return [("погреб", "", "погреб деревни"), ("глина", "", "глина на сосуды")]


TEMPLATES = {
    "посуда": ("посуда на всех: котелок и по миске на жителя", "гончарное дело", _dishes_sign, _dishes_steps),
    "поленница": ("поленница на зиму: %d дров у деревни" % FIREWOOD_AIM, "лес", _wood_sign, _wood_steps),
    "запас еды": ("запас еды деревни на %.0f дня" % FOOD_AIM, "собирательство", _food_sign, _food_steps),
    "погреб": ("погреб деревни с сосудами", "гончарное дело", _cellar_sign, _cellar_steps),
}
# The template the code proposes first for a resident whose strongest group is this. Never a food aim (decision 4 of 17.11:
# all the food is the agent's — the code does not go after food on its own); the soul may set one itself (stage 2).
BY_GROUP = {"гончарное дело": "посуда", "лес": "поленница", "стройка": "поленница", "кузнечное дело": "поленница",
            "камень": "посуда", "охота": "поленница", "рыбалка": "посуда", "собирательство": "погреб",
            "готовка": "посуда", "земледелие": "погреб", "скотина": "поленница", "горное дело": "поленница",
            "разведка": "поленница", "ремесло": "посуда"}
SEED_NOT = {"запас еды"}
PROPOSED = "предложено"     # by the code: the soul sees it may drop or replace it
# The village's ladder (ladder.py): an aim of each sign of it, «ступень:<id>» — its sign the ladder's check, its steps
# the sign's way. Food signs are none (ladder.aim_templates leaves them out, as SEED_NOT here).
LADDER_ERROR = None
try:
    import ladder as _ladder
    for _tpl, _t in _ladder.aim_templates().items():
        TEMPLATES.setdefault(_tpl, _t)
except Exception as _ex:      # noqa: BLE001 — no ladder: the templates above alone
    LADDER_ERROR = "%s: %s" % (type(_ex).__name__, _ex)


def _ladder_first(ctx, now=None):
    """{group: [template]} of the village's frontier signs an aim may be seeded from (ladder.frontier_aims)."""
    try:
        import ladder
        out = {}
        for tpl, g in ladder.frontier_aims(ctx.data, getattr(ctx, "vid", None), now):
            if tpl in TEMPLATES:
                out.setdefault(g, []).append(tpl)
        return out
    except Exception:      # noqa: BLE001
        return {}


# ---- the file ----

def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def load(data, bot):
    rec = jsonio.read(path(data, bot), kind=dict)
    if rec is not None and isinstance(rec.get("aims"), list):
        return rec
    return {"aims": []}


def _save(data, bot, rec):
    act = [a for a in rec["aims"] if a.get("status") == "active"]
    old = [a for a in rec["aims"] if a.get("status") != "active"][-KEEP_DONE:]
    rec["aims"] = old + act
    jsonio.write(path(data, bot), rec, indent=1)


def active(data, bot):
    return [a for a in load(data, bot)["aims"] if a.get("status") == "active"]


def add(data, bot, tpl, by="код", why="", now=None):
    now = time.time() if now is None else now
    if tpl not in TEMPLATES:
        return None
    rec = load(data, bot)
    if any(a.get("tpl") == tpl and a.get("status") == "active" for a in rec["aims"]):
        return None
    if sum(1 for a in rec["aims"] if a.get("status") == "active") >= MAX_ACTIVE:
        return None
    words, group = TEMPLATES[tpl][0], TEMPLATES[tpl][1]
    aim = {"id": "a%d" % int(now * 1000), "tpl": tpl, "words": words, "group": group, "by": by, "since": round(now),
           "status": "active", "why": why}
    rec["aims"].append(aim)
    _save(data, bot, rec)
    return aim


def _done_lately(rec, tpl, within=6 * 3600, now=None):
    now = time.time() if now is None else now
    return any(a.get("tpl") == tpl and a.get("status") == "done" and now - float(a.get("doneAt") or 0) < within
               for a in rec["aims"])


def seed(ctx, now=None):
    """None active: the code sets the first by the strongest inclination (an aim met already is passed over)."""
    import inclines
    data, bot = ctx.data, ctx.id
    rec = load(data, bot)
    if any(a.get("status") == "active" for a in rec["aims"]):
        return None
    w = inclines.load(data, bot).get("w") or {}
    first = _ladder_first(ctx, now)         # (the ladder's frontier first in each inclination, then its own template)
    order = []
    for _v, g in sorted(((v, g) for g, v in w.items()), reverse=True):
        order += first.get(g, []) + [BY_GROUP.get(g, "посуда")]
    order += [t for t in TEMPLATES if t not in order and not t.startswith("ступень:")]
    for tpl in dict.fromkeys(order):
        if tpl in SEED_NOT or tpl not in TEMPLATES or _done_lately(rec, tpl, now=now):
            continue
        try:
            met, _ = TEMPLATES[tpl][2](ctx)
        except Exception:      # noqa: BLE001 — a sign that cannot be read: not this one
            continue
        if met:
            continue
        return add(data, bot, tpl, PROPOSED, "по склонности", now)
    return None


def aim_words(a):
    """An aim in words for the soul: a proposed one says it may be dropped or replaced."""
    return "%s%s%s" % (a.get("words"), " (%s)" % a["progress"] if a.get("progress") else "",
                       " — предложено, можно сменить" if a.get("by") == PROPOSED else "")


PAST_FRONTIER = "ступень деревни дальше: это дело пока не её"


def _past_frontier(ctx, a):
    """A ladder aim the code proposed whose sign now stands past the village's next step (ladder.past_frontier: a sign
    moved in ladder.json — 23.11 «Проба»: three residents held «ступень:ianvil», the iron anvil, seeded at the step «Железо»
    where it stood, after it went to «Сталь»). One the soul chose itself is its own: kept."""
    tpl = str(a.get("tpl") or "")
    if a.get("by") != PROPOSED or not tpl.startswith("ступень:"):
        return False
    try:
        import ladder
        return ladder.past_frontier(ctx.data, getattr(ctx, "vid", None), tpl[len("ступень:"):],
                                    getattr(ctx, "v", None)) is True
    except Exception:      # noqa: BLE001 — not judged: kept
        return False


def look(ctx, now=None):
    """The signs of the active aims looked at (every LOOK_EVERY): the aims reached now, marked done."""
    now = time.time() if now is None else now
    rt = getattr(ctx, "rt", None)
    flags = rt.st.setdefault("flags", {}) if rt is not None else {}
    if now < float(flags.get("aims-at") or 0):
        return []
    flags["aims-at"] = now + LOOK_EVERY
    rec = load(ctx.data, ctx.id)
    out = []
    for a in rec["aims"]:
        if a.get("status") != "active" or a.get("tpl") not in TEMPLATES:
            continue
        if _past_frontier(ctx, a):
            a.update(status="dropped", doneAt=round(now), why=PAST_FRONTIER)
            continue
        try:
            met, said = TEMPLATES[a["tpl"]][2](ctx)
        except Exception:      # noqa: BLE001
            continue
        a["progress"] = said
        if met:
            a.update(status="done", doneAt=round(now))
            out.append(dict(a))
    _save(ctx.data, ctx.id, rec)
    return out


def steps(ctx):
    """[(key, arg, why, aim)]: the next steps of the active aims, each a candidate of the work giver."""
    out = []
    for a in active(ctx.data, ctx.id):
        t = TEMPLATES.get(a.get("tpl"))
        if t is None:
            continue
        try:
            for key, arg, why in t[3](ctx):
                out.append((key, arg, why, a))
        except Exception:      # noqa: BLE001
            continue
    return out


def words(ctx):
    act = active(ctx.data, ctx.id)
    if not act:
        return ""
    return "замысл%s: %s" % ("ы" if len(act) > 1 else "", "; ".join(aim_words(a) for a in act))


def drop(data, bot, k, why=""):
    rec = load(data, bot)
    act = [a for a in rec["aims"] if a.get("status") == "active"]
    hit = next((a for i, a in enumerate(act, 1) if str(k) in (str(i), a.get("id"), a.get("tpl"))
                or re.search(re.escape(str(k)), a.get("words", ""), re.I)), None)
    if hit is None:
        return None
    hit.update(status="dropped", doneAt=round(time.time()), why=why)
    _save(data, bot, rec)
    return hit
