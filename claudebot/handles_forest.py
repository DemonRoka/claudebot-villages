"""Ниточки лесного хозяйства (11.10, Гордей — лесоруб деревни): the forest's decisions of the model over the mechanisms
the forestry session built and verified that day. The model decides what, how much, who and where; the routine and the
mod do the work and check it in the world.

  timber   what the village keeps of the forest's goods: village targets (village.set_target, as `village target`)
           in words — logs by wood, firewood, sticks, resin, planks, quarter logs, corners. woodcutter.plan fells, splits
           and gathers up to them, timberwork.plan makes the timber from them (real grid recipes).
  coalpit  who keeps the village's charcoal pit: done["charcoal-duty"] on the board (charcoal_duty.py), handed on only
           while the pit is empty — a woodcutter adopts its place and scans it first, the carpenter works it as before.
  resin    resin in the bag, kept and promised (sales.py: native trade offers); where the trip for a promised batch is
           (forest_scout.py); the far trips paused or let go on — aside-edits of their deeds, as `routine skip` writes
           them (Routine.take_outside takes them in). A promise itself is a trade offer (sell / trade list=offer).
           The next trip's point (`resin к …`): claudebots/N/brain/resin-heading.json {x, z, at} — forest_scout.plan
           takes a heading newer than its memory's headingAt once (target, a deadline of 10 min), then the circuit
           goes on where it was.
  sapling  a free sapling moved (the mod's `transplant`, Transplanting.cs): found by a place in words (the mod's find),
           its new cell chosen from a scan as the mod checks a site; the ticket (claudebots/N/transplant.json) shown,
           resumed, retargeted, cancelled.

The think tree's checks of the forest (thinktree.py: looked at every half minute, read only, no model) wake the agent
at a fork of these mechanisms the code leaves to it:
  resin-ready     the promised batch of resin is all in the bag: tell the buyer, take it to him
  coalpit-keeper  a neighbour asks for charcoal and the pit's keeper is away: take the pit (only when coalpit беру passes)
  sapling-stuck   a transplant was left half done and nothing goes on with it: go on, plant elsewhere, call it off
"""
import json
import math
import os
import re
import time

import ctl
from handles import handle, Fail, data, me, read_json, write_json

try:
    from thinktree import Finding, check
except ImportError:         # a checkout without the think tree: the handles still work
    Finding = None

    def check(*_args, **_kv):
        return lambda func: func


def _w(word):
    """A word as matched: lower case, ё as е, without quotes and punctuation round it."""
    return str(word).strip().strip("'\"«».,;:!?()").lower().replace("ё", "е")


def _hm(t):
    return time.strftime("%H:%M", time.localtime(t))


def _ctx():
    import routine
    return routine.Ctx(data(), me()["id"], ctl.bots_list())


def _routine_file(bot, folder=None):
    """A bot's routine as the panel last saved it (claudebots/N/brain/routine.json); folder: the data folder."""
    return read_json(os.path.join(folder or data(), "claudebots", str(bot), "brain", "routine.json"), {})


# The woods of the game's trees (code, Russian, stems): woods.py, the foundation layer; the same names here.
from woods import WOODS, WOOD_CODES, wood_of, wood_ru  # noqa: E402,F401


DIRS = ["востоку", "юго-востоку", "югу", "юго-западу", "западу", "северо-западу", "северу", "северо-востоку"]


def _bearing(center, point):
    """«в 110 м к востоку» from the village's centre (x east, z south)."""
    if not center:
        return ""
    dx, dz = point[0] - center[0], point[-1] - center[-1]
    d = math.hypot(dx, dz)
    if d < 3:
        return "у центра"
    k = int(round(math.degrees(math.atan2(dz, dx)) / 45.0)) % 8
    return "в %d м к %s от центра" % (d, DIRS[k])


# ---- timber: what the village keeps of the forest's goods ----

# Goods without a wood: (Russian, the woodcutter's default when no target is set, the most a target may ask).
FIXED = {"firewood": ("дрова", 32, 512), "stick": ("палки", 32, 512), "resin": ("смола", 8, 64)}
PRODUCT_RU = (
    (r"log-placed-([a-z]+)", "брёвна"),
    (r"plank-([a-z]+)", "доски"),
    (r"debarkedlog-([a-z]+)-ud", "окорённые брёвна"),
    (r"logquad-placed-([a-z]+)-ud", "четвертины"),
    (r"logquad-debarked-([a-z]+)-ud", "окорённые четвертины"),
    (r"logquad-barkedcorner-([a-z]+)-north", "углы"),
    (r"logquad-debarkedcorner-([a-z]+)-north", "окорённые углы"),
)
GOOD_STEMS = (("plank", ("доск", "досок", "plank")), ("quad", ("четверт", "logquad", "quarter")),
              ("corner", ("углов", "corner")), ("log", ("брев", "бревн", "log")), ("firewood", ("дров", "firewood")),
              ("stick", ("палк", "палок", "прут", "stick")), ("resin", ("смол", "resin")))
CORNER_WORDS = {"угол", "углы", "уголки", "уголков"}
TOOL_RU = {"saw": "пила", "axe": "топор", "hammer": "молоток"}
MOST = 256


def good_label(code):
    """«доски берёза» for a forest good's code; None for anything else."""
    if code in FIXED:
        return FIXED[code][0]
    for rx, ru in PRODUCT_RU:
        m = re.fullmatch(rx, code)
        if m and m[1] in WOOD_CODES:
            return "%s %s" % (ru, wood_ru(m[1]))
    return None


def _good_kind(word):
    w = _w(word)
    if w in CORNER_WORDS:
        return "corner"
    for kind, stems in GOOD_STEMS:
        if w.startswith(stems):
            return kind
    return None


def valid_good(code):
    """A code the forestry mechanisms read: woodcutter's log goals and fixed goods, timberwork's recipes."""
    import timberwork
    if code in FIXED:
        return True
    m = re.fullmatch(r"log-placed-([a-z]+)", code)
    if m:
        return m[1] in WOOD_CODES
    spec = timberwork.recipe(code)
    return bool(spec) and spec[4] in WOOD_CODES


def _good_code(kind, wood, debarked):
    return {"plank": "plank-%s" % wood,
            "quad": ("logquad-debarked-%s-ud" if debarked else "logquad-placed-%s-ud") % wood,
            "corner": ("logquad-debarkedcorner-%s-north" if debarked else "logquad-barkedcorner-%s-north") % wood,
            "log": ("debarkedlog-%s-ud" if debarked else "log-placed-%s") % wood,
            "debarked": "debarkedlog-%s-ud" % wood}.get(kind, kind)


def _stock_rx(code):
    return (r"^%s-" % re.escape(code)) if code.startswith("log-placed-") else r"^%s$" % re.escape(code)


def _goal(ctx, code):
    """The goal the woodcutter's routine works to (its defaults when no target is set), as woodcutter.plan reads it."""
    import routine as r
    import woodcutter as w
    if code == "log-placed-" + ctx.wood():
        return w.target(ctx, code, w.target(ctx, "log", w.LOG_TARGET))
    if code == "resin":
        return w.target(ctx, code, r.RESIN_KEEP)
    if code in FIXED:
        return w.target(ctx, code, FIXED[code][1])
    return w.target(ctx, code, 0)


def _timber_row(ctx, code):
    import routine as r
    stock = r.stored(ctx, _stock_rx(code))
    have = ctx.count(_stock_rx(code))
    goal = _goal(ctx, code)
    stock = "?" if stock is None else stock
    mine = " (+%d у меня)" % have if have else ""
    if not goal:
        return "%s: не копим (на складах %s%s)" % (good_label(code) or code, stock, mine)
    mark = "" if code in (ctx.view.get("targets") or {}) else " (обычно)"
    return "%s %d%s/%s%s" % (good_label(code) or code, goal, mark, stock, mine)


def _timber_show(ctx):
    targets = ctx.view.get("targets") or {}
    wood = ctx.wood()
    codes = ["log-placed-" + wood]
    codes += sorted(c for c in targets if c.startswith("log-placed-") and c != codes[0] and good_label(c))
    codes += ["firewood", "stick", "resin"]
    codes += sorted(c for c in targets if good_label(c) and c not in codes)
    out = "лесной запас деревни (цель/на складах): " + ", ".join(_timber_row(ctx, c) for c in codes)
    # What the neighbours asked for on the board: the routine brings it before the stock (gives, timberwork).
    asked = []
    for w in ctx.view.get("wants") or []:
        label = good_label(re.sub(r"^(log-placed-[a-z]+)-(?:ud|ns|we)$", r"\1", str(w.get("item") or "")))
        if label and w.get("for") != ctx.id:
            asked.append("%s ×%s (%s)" % (label, w.get("n"), w.get("name") or ctx.name(w["for"])))
    return out + ("\nсоседи просят: " + ", ".join(asked) if asked else "")


@handle("timber", "[что] [порода] [сколько] ['зачем']",
        "лесной запас деревни: сколько держать брёвен, дров, палок, смолы, досок, четвертин, углов (0 — не копить); "
        "без слов — цели и что есть", who="all", aliases=("лесзапас", "древесина"))
def h_timber(words, kv):
    """Сколько лесного добра держит деревня на складах — это цели деревни (village target); распорядок лесоруба рубит,
колет, собирает и делает доски, четвертины и углы, пока цель не набрана. Смола сверх цели — ещё и под обещания (resin).
  timber                              все лесные цели: цель/на складах (+ сколько у меня)
  timber доски берёза 24 'для лавки'  копить 24 берёзовые доски (нужна пила; сделает распорядок)
  timber брёвна дуб 16                копить дубовые брёвна (рубка найдёт дубовую рощу)
  timber дрова 48 | палки 40 | смола 12
  timber четвертины сосна 6 | углы сосна 3 | окорённые брёвна сосна 4 | окорённые углы сосна 3
  timber доски берёза 0               больше не копить
Порода по умолчанию — дерево стройки деревни (сосна). Без числа — показать одну цель."""
    ctx = _ctx()
    ws = list(words)
    if not ws and "n" not in kv:
        return _timber_show(ctx)
    kind = wood = None
    debarked = False
    n = kv.get("n")
    why = kv.get("why") or kv.get("зачем") or ""
    rest = []
    for i, word in enumerate(ws):
        w = _w(word)
        if n is None and re.fullmatch(r"\d+", w):
            n = int(w)
            rest = [str(x) for x in ws[i + 1:]]
            break
        if " " in str(word).strip():           # a quoted phrase: what it is for
            rest = [str(x) for x in ws[i:]]
            break
        if w.startswith("окор") or w == "debarked":
            debarked = True
            continue
        if valid_good(w):
            kind, wood = w, None
            continue
        k = _good_kind(w)
        if k:
            kind = k
            continue
        sp = wood_of(w)
        if sp:
            wood = wood or sp
            continue
        if w == "уголь" or w.startswith("угл") and w not in CORNER_WORDS:
            raise Fail("уголь не копится целью: его делают в угольной яме по просьбам соседей (coalpit)")
        raise Fail("не понял «%s»: что копить — брёвна, дрова, палки, смола, доски, четвертины, углы" % word)
    if kind is None:
        if debarked:
            kind = "debarked"
        else:
            raise Fail("что копить? timber доски берёза 24 (брёвна, дрова, палки, смола, доски, четвертины, углы)")
    if kind in FIXED or valid_good(kind):
        code = kind
    else:
        code = _good_code(kind, wood or ctx.wood(), debarked)
    if not valid_good(code):
        raise Fail("такого лесного добра нет: %s" % code)
    if n is None:
        return _timber_row(ctx, code)
    if isinstance(n, float) or not isinstance(n, int) or n < 0:
        raise Fail("сколько — целое число от 0")
    most = FIXED[code][2] if code in FIXED else MOST
    if n > most:
        raise Fail("%d — слишком много для склада деревни; не больше %d" % (n, most))
    why = (str(why) or " ".join(rest)).strip().strip("'\"")[:120]
    import village
    entry = me()
    village.set_target(data(), entry["id"], entry.get("name"), code, n, why)
    ctx = _ctx()
    if n == 0:
        default = _goal(ctx, code)
        return "больше не копим: %s%s" % (good_label(code), "; распорядок держит по-обычному %d" % default if default else "")
    import routine as r
    import timberwork
    stock = r.stored(ctx, _stock_rx(code))
    out = "копим %s: %d (%s) — на складах %s; делает распорядок лесоруба" % (
        good_label(code), n, code, "?" if stock is None else stock)
    spec = timberwork.recipe(code)
    if spec:
        lack = [t for t in spec[3] if not ctx.has(t)]
        if lack:
            out += "; нужен инструмент: %s — в сумке нет (распорядок спросит сам)" % ", ".join(TOOL_RU.get(t, t) for t in lack)
    elif code.startswith("log-placed-") and code != "log-placed-" + ctx.wood():
        groves = len((ctx.view.get("finds") or {}).get("trees " + code.split("-")[2]) or [])
        out += "; рощ этой породы на доске: %d" % groves
    return out


# ---- coalpit: who keeps the village's charcoal pit ----

PIT_RU = {None: "места ещё нет", "site": "место выбрано, яма не выкопана", "dug": "выкопана, пустая",
          "ringed": "заложена и засыпана, ждёт розжига", "lit": "горит"}
TAKE = {"беру", "возьму", "взять", "заберу", "моя", "себе", "take", "mine"}
GIVE = {"отдаю", "отдам", "отдать", "передаю", "передам", "передать", "give"}


def _pit_idle(pit):
    """No firewood laid, nothing burning or ready in it (by its keeper's routine): the only time it changes hands."""
    st = (pit or {}).get("state")
    return st in (None, "site") or (st == "dug" and not (pit.get("laid") or []))


def _pit_text(pit):
    pit = pit or {}
    st = pit.get("state")
    text = PIT_RU.get(st, str(st))
    if st == "dug" and pit.get("laid"):
        text = "выкопана, заложено поленниц: %d из 2" % len(pit["laid"])
    if st == "lit":
        obs = pit.get("observation")
        text = "уголь готов, ждёт выемки" if pit.get("checked") or obs == "ready" else \
            "горит" + (" (готов к %s)" % _hm(pit["ready"]) if pit.get("ready", 0) > time.time() else "")
    return text


def _keeper(ctx, duty):
    if isinstance(duty, dict) and type(duty.get("owner")) is int:
        return duty["owner"]
    return ctx.who("C")             # no assignment: the carpenter's routine keeps it, as before 11.10


def _resident_named(ctx, words):
    """A resident of the bot's place by its name in any case (Тихону, Жданы, Гордея)."""
    for word in words:
        w = _w(word)
        for bid in ctx.residents():
            name = _w(ctx.name(bid))
            stem = name[:-1] if len(name) > 3 and name[-1] in "аяйь" else name
            if w == name or (len(stem) >= 3 and w.startswith(stem)):
                return bid
    return None


def _coal_show(ctx, duty, keeper):
    import routine as r
    pit = (_routine_file(keeper).get("flags") or {}).get("charpit") if keeper else None
    where = None
    if isinstance(duty, dict) and isinstance(duty.get("pit"), dict) and duty["pit"].get("a"):
        where = duty["pit"]["a"]
    elif pit and pit.get("a"):
        where = pit["a"]
    who = ctx.name(keeper) if keeper else "никто"
    if isinstance(duty, dict) and type(duty.get("owner")) is int:
        who += " (прежде — %s)" % ctx.name(duty["from"]) if type(duty.get("from")) is int and duty["from"] != keeper else ""
    elif keeper:
        who += " (плотник, по старому порядку)"
    wants = ["%s ×%s" % (w.get("name") or ctx.name(w["for"]), w["n"]) for w in ctx.view.get("wants") or []
             if w.get("item") == "charcoal" and w.get("for") != keeper]
    stock = r.stored(ctx, r"^charcoal$")
    # the coal of the rock burns in a forge too, and lay in a crate unseen while «на складах 0» (20.11 e257)
    fossil = r.stored(ctx, r"^ore-(lignite|bituminouscoal|anthracite)$")
    more = " (и каменного/бурого угля %d — горн жжёт и его)" % fossil if fossil else ""
    return "угольная яма%s: держит %s; %s. Угля просят: %s; на складах %s%s." % (
        " у %s (%s)" % (" ".join(map(str, where)), _bearing(ctx.center(), where)) if where else "",
        who, _pit_text(pit) if keeper else "никто не ведёт", ", ".join(wants) or "никто", "?" if stock is None else stock, more)


def _handover(ctx, duty, keeper, new, folder=None):
    """Whether the pit can go from its keeper to `new` now, as `coalpit беру|отдаю` checks it: (its place or None, the
    new keeper's kind W|C); Fail says why not. folder: the data folder (the think tree's view has its own)."""
    import charcoal_duty
    kind = ctx.kind(new)
    if kind not in ("W", "C"):
        raise Fail("%s — не лесоруб и не плотник: яму ведут только они" % ctx.name(new))
    keeper_rt = _routine_file(keeper, folder) if keeper else {}
    pit = (keeper_rt.get("flags") or {}).get("charpit") or {}
    if keeper and not _pit_idle(pit):
        raise Fail("сейчас нельзя: у %s яма %s — передают только пустую, когда уголь вынут" % (ctx.name(keeper), _pit_text(pit)))
    job = keeper_rt.get("job") or {}
    if str(job.get("key") or "").startswith("charpit") and time.time() - float(job.get("at") or 0) < 1800:
        raise Fail("%s сейчас работает у ямы («%s») — подожди конца дела" % (ctx.name(keeper), job.get("label")))
    place = charcoal_duty.geometry(duty) if isinstance(duty, dict) else None
    if place is None and pit.get("a"):
        place = charcoal_duty.geometry({"pit": pit})
    own = (_routine_file(new, folder).get("flags") or {}).get("charpit") or {}
    if own.get("a") and not _pit_idle(own):
        raise Fail("у %s в памяти яма %s — так её не передать; скажи админу" % (ctx.name(new), _pit_text(own)))
    if kind == "C" and own.get("a"):
        place = charcoal_duty.geometry({"pit": own}) or place      # the carpenter works the pit he remembers
    if kind == "W":
        if place is None and pit.get("a"):
            raise Fail("яму у %s лесоруб принять не может: её форма записана не полностью — скажи админу" % ctx.name(keeper))
        if place is None:
            raise Fail("места под яму ещё нет: его выбирает и копает плотник по первой просьбе угля — тогда и бери")
        if own.get("a") and any(own.get(k) != place[k] for k in ("a", "b", "lid", "top")):
            # charcoal_duty.plan adopts the duty's place only when it remembers none: it would stand idle.
            raise Fail("у %s в памяти другая яма (у %s) — сам распорядок её не сменит; скажи админу"
                       % (ctx.name(new), " ".join(map(str, own["a"]))))
    return place, kind


@handle("coalpit", "[беру | отдаю <Имя>]",
        "угольная яма деревни: кто её держит и что в ней; взять себе или передать лесорубу/плотнику (только пустую)",
        who="all", aliases=("угольнаяяма",))
def h_coalpit(words, kv):
    """Угольную яму деревни ведёт один житель — лесоруб или плотник: закладывает дрова, засыпает, разжигает, вынимает
уголь, когда соседи просят угля (просьба charcoal на доске). Кто её держит — решение жителей.
  coalpit                кто держит яму, что в ней, кто просит угля
  coalpit беру           взять яму себе
  coalpit отдаю <Имя>    передать соседу (лесорубу или плотнику); без имени — плотнику
Передать можно только пустую яму (дрова не заложены, уголь не горит и вынут) и не посреди дела у ямы. Новый хозяин-лесоруб
сначала осмотрит её сам; плотник ведёт её своим распорядком."""
    import charcoal_duty
    import village
    ctx = _ctx()
    if ctx.vid is None:
        raise Fail("угольная яма — дело деревни, а ты живёшь не в деревне")
    duty = charcoal_duty.assignment(ctx)
    keeper = _keeper(ctx, duty)
    ws = [_w(x) for x in words]
    if not ws:
        return _coal_show(ctx, duty, keeper)
    if ws[0] in TAKE:
        new = ctx.id
    elif ws[0] in GIVE:
        new = _resident_named(ctx, ws[1:]) if ws[1:] else ctx.who("C")
        if new is None:
            raise Fail("кому? coalpit отдаю <Имя> — лесорубу или плотнику своей деревни")
    else:
        raise Fail("coalpit [беру | отдаю <Имя>]")
    if new == keeper:
        if ctx.kind(new) not in ("W", "C"):
            raise Fail("%s — не лесоруб и не плотник: яму ведут только они" % ctx.name(new))
        return "яма и так у %s: %s" % ("тебя" if new == ctx.id else ctx.name(new), _coal_show(ctx, duty, keeper))
    place, kind = _handover(ctx, duty, keeper, new)
    entry = me()
    record = {"owner": int(new), "from": keeper, "by": entry.get("name"), "at": round(time.time())}
    if place:
        record["pit"] = place
    text = "угольную яму держит теперь %s%s" % (ctx.name(new), " (прежде — %s)" % ctx.name(keeper) if keeper else "")
    village.set_done(data(), ctx.vid, "charcoal-duty", record, by=entry.get("name"), text=text)
    return text + ("; новый хозяин сначала осмотрит её" if kind == "W" else "; дальше её ведёт распорядок плотника")


# ---- resin: the batch promised and the trips for it ----

PAUSE = {"пауза", "стоп", "отложи", "отложить", "хватит", "pause", "stop"}
GO_ON = {"дальше", "продолжай", "продолжить", "снова", "иди", "resume", "go"}
# The deeds of a far trip for resin (woodcutter.resin, forest_scout.plan); the walk and survey of a chosen point carry it.
TRIP_KEYS = ("forestry-resin-scout-plan", "forestry-resin-provisions", "forestry-resin-scout-timeout",
             "forestry-resin-scout-rest", "forestry-resin-route", "forestry-resin-approach")
TRIP_POINT = ("forestry-resin-scout-walk_%d_%d", "forestry-resin-scout-survey_%d_%d")


def trip_keys(rt):
    """The keys of the far trips' deeds now: the fixed ones, and the walk and survey of the point being made for."""
    import forest_scout
    keys = list(TRIP_KEYS)
    point = (rt.flag(forest_scout.KEY) or {}).get("target")
    if isinstance(point, list) and len(point) == 2:
        keys += [k % tuple(point) for k in TRIP_POINT]
    keys += [k for k in rt.st.get("aside-edits") or {} if k.startswith(("forestry-resin-scout-walk_",
                                                                        "forestry-resin-scout-survey_")) and k not in keys]
    return keys


def _paused_until(rt):
    now = time.time()
    edits = rt.st.get("aside-edits") or {}
    return max([edits[k]["until"] for k in trip_keys(rt) if edits.get(k, {}).get("until", 0) > now] or [0])


def _price(o):
    return ", ".join("%s %s" % (p.get("n"), p.get("name") or p.get("what")) for p in o.get("price") or []) or "даром"


def _offer_good(o):
    """The code an offer gives (without = and game:), or ""."""
    return str((o.get("give") or {}).get("what") or "").removeprefix("=").removeprefix("game:")


def _resin_show(ctx, rt):
    import forest_scout
    import routine as r
    import sales
    import woodcutter as w
    carried = ctx.count(r"^resin$")
    stock = r.stored(ctx, r"^resin$")
    keep = w.target(ctx, "resin", r.RESIN_KEEP)
    promised = sales.keep(ctx, "resin")
    offers = [o for o in (ctx.state().get("trade") or {}).get("offers") or [] if r.norm(_offer_good(o)) == "resin"]
    line = "смола: в сумке %d, на складах %s; деревня держит %d" % (carried, "?" if stock is None else stock, keep)
    if promised:
        line += "; обещано %d (%s)" % (promised, "; ".join("%s: %s, цена %s" % (
            o.get("id"), ("покупатель " + o["buyer"]) if o.get("buyer") else "любому", _price(o)) for o in offers))
    else:
        import handles
        line += "; обещаний нет (обещать партию — %s)" % ("sell" if handles.find("sell") else "trade list=offer act=add …")
    exp = rt.flag(forest_scout.KEY) or {}
    now = time.time()
    paused = _paused_until(rt)
    head = forest_scout.heading(rt)
    if promised <= carried:
        trip = "дальний поход не нужен" + (": обещанное уже в сумке" if promised else "")
        if head:
            trip += "; твоё направление к %s ждёт обещания" % ",".join(map(str, head["point"]))
    elif paused:
        trip = "дальние походы на паузе до %s (снять: resin дальше)" % _hm(paused)
    elif head:
        trip = "поход пойдёт к %s (%s) — твоё направление" % (",".join(map(str, head["point"])),
                                                             _bearing(ctx.center(), head["point"]))
    elif isinstance(exp.get("target"), list):
        trip = "идёт поход: к %s (%s)" % (",".join(map(str, exp["target"])), _bearing(ctx.center(), exp["target"]))
    elif exp.get("after", 0) > now:
        trip = "поход отдыхает до %s (%s)" % (_hm(exp["after"]), str(exp.get("last") or "")[:80])
    else:
        trip = "поход пойдёт сам, когда ближние сосны осмотрены (направление %d из %d)" % (
            int(exp.get("index", 0)) + 1, len(forest_scout.RINGS) * 8)
    pines = len((ctx.view.get("finds") or {}).get("trees pine") or [])
    return "%s\n%s; сосновых рощ на доске %d, найдено походами %d" % (line, trip, pines, len(forest_scout.groves(rt)))


HEADING_TO = {"к", "ко", "в", "во", "на", "туда", "to"}
HEADING_FAR = 360           # the routine works only within 400 m of the centre (a survey takes 32 round the point)
HEADING_DEFAULT = 240       # a direction alone: the middle ring of the circuit
COMPASS = {"север": (0, -1), "юг": (0, 1), "восток": (1, 0), "запад": (-1, 0), "северо-восток": (1, -1),
           "северо-запад": (-1, -1), "юго-восток": (1, 1), "юго-запад": (-1, 1)}
CIRCUIT = {"кругу", "круг", "сам", "сама", "обычно", "снять", "отмена"}


def _compass(word):
    """A direction in any case (к северу, на северо-восток): (dx, dz) or None."""
    w = _w(word)
    for name, d in sorted(COMPASS.items(), key=lambda kv: -len(kv[0])):
        if w.startswith(name):
            return d
    return None


def _lift_trip_pause(rt, now):
    """The far trips' pause (resin пауза) taken off, as `resin дальше`: True if there was one."""
    edits = rt.st.setdefault("aside-edits", {})
    keys = [k for k in trip_keys(rt) if edits.get(k, {}).get("until", 0) > now]
    for k in keys:
        rt.st["aside"][k] = now
        edits[k] = {"at": time.time_ns(), "until": now}
    return bool(keys)


def _resin_heading(ctx, rt, words, kv):
    """`resin к …`: the next far trip's point (forest_scout.plan takes resin-heading.json once, newer than its last)."""
    import forest_scout
    import routine as r
    import sales
    path = forest_scout.heading_path(data(), ctx.id)
    ws = [x for x in words if _w(x) not in HEADING_TO]
    joined = ",".join(_w(x) for x in ws)
    if re.fullmatch(r"-?\d+,-?\d+", joined):
        ws = [joined]                                   # «505667, 507970» written apart
    if ws and _w(ws[0]) in CIRCUIT:
        if os.path.exists(path):
            os.remove(path)
        return "направление снято: дальние походы — по кругу, как выбирает распорядок"
    center = ctx.center()
    if not center:
        raise Fail("у тебя нет деревни — походы за смолой ведёт распорядок деревни")
    d = _compass(ws[0]) if ws else None
    if d:
        far = next((int(_w(x)) for x in ws[1:] if _w(x).isdigit()), HEADING_DEFAULT)
        if not 40 <= far <= HEADING_FAR:
            raise Fail("на сколько метров? от 40 до %d (по умолчанию %d)" % (HEADING_FAR, HEADING_DEFAULT))
        k = far / math.hypot(*d)
        point, name = [int(center[0] + d[0] * k), int(center[-1] + d[1] * k)], "%d м к %s" % (far, _w(ws[0]))
    else:
        if not ws and not (kv.get("x") is not None and kv.get("z") is not None):
            raise Fail("куда? resin к x,z | к северу [метров] | к роще у склада | к кругу (снять)")
        if kv.get("x") is not None and kv.get("z") is not None:
            ws = ["%s,%s" % (kv["x"], kv["z"])]
        p, name, _exact = _place(ctx, ws)
        point = [int(p[0]), int(p[-1])]
    dist = math.hypot(point[0] - center[0], point[1] - center[-1])
    if dist > HEADING_FAR:
        raise Fail("%d м от центра — дальше %d м распорядок не ходит (там он не работает)" % (dist, HEADING_FAR))
    write_json(path, {"x": point[0], "z": point[1], "at": time.time(), "by": me().get("name"), "where": name})
    lifted = _lift_trip_pause(rt, time.time())
    if lifted:
        rt.save()
    import handles
    promised, carried = sales.keep(ctx, "resin"), ctx.count(r"^resin$")
    tail = ("пойду, как освобожусь" if promised > carried else
            "поход пойдёт, когда будет обещанная партия (обещать — %s)" % ("sell" if handles.find("sell") else "trade list=offer"))
    return "следующий поход за смолой — к %d,%d (%s, %s)%s; %s" % (
        point[0], point[1], name, _bearing(center, point), "; пауза походов снята" if lifted else "", tail)


@handle("resin", "[пауза [часы] | дальше | к x,z | к северу [м] | к <место> | к кругу]",
        "смола: сколько есть, держим и обещано; дальний поход за обещанной партией: куда, пауза, снова в путь",
        who="all", aliases=("смола",))
def h_resin(words, kv):
    """Смолу собирает распорядок: у ближних сосен, а под обещанную партию (предложение в торговле — sell или trade
list=offer) ходит и дальше — по известным сосновым рощам, потом разведкой по кругу в 180–320 м от деревни.
  resin              сколько смолы, сколько держим, кому обещано, где поход
  resin пауза 4      не ходить в дальние походы за смолой 4 часа (по умолчанию 3, до 24); обещание остаётся,
                     текущий переход доделается
  resin дальше       снять паузу
  resin к 505667,507970      следующий поход — туда (осмотрит сосны в 32 м вокруг), потом снова по кругу
  resin к северу [300]       по стороне света от центра (по умолчанию 240 м, до 360)
  resin к складу 3 | к дому <Имя> | к кругу (снять своё направление)
Отказаться от обещания — снять предложение в торговле."""
    import routine as r
    ctx = _ctx()
    rt = r.Routine(data(), ctx.id)
    ws = [_w(x) for x in words]
    if not ws and kv.get("x") is None:
        return _resin_show(ctx, rt)
    if not ws or ws[0] in HEADING_TO or re.fullmatch(r"-?\d+(,-?\d+)?", ws[0]) or _compass(ws[0]):
        return _resin_heading(ctx, rt, words, kv)
    now = time.time()
    if ws[0] in PAUSE:
        said = str(kv.get("часы", kv.get("h", ws[1] if len(ws) > 1 else "3")))
        m = re.match(r"(\d+(?:[.,]\d+)?)", said)
        if not m and not said.startswith("час"):
            raise Fail("resin пауза <часы> — число от 0.5 до 24")
        hours = float(m[1].replace(",", ".")) if m else 1.0
        if not 0.5 <= hours <= 24:
            raise Fail("пауза — от 0.5 до 24 часов")
        until = now + hours * 3600
        edits = rt.st.setdefault("aside-edits", {})
        for k in trip_keys(rt):
            rt.st["aside"][k] = until
            edits[k] = {"at": time.time_ns(), "until": until}
        rt.save()
        return "дальние походы за смолой отложены до %s (%g ч); обещание и ближние сосны — как были; снять: resin дальше" % (
            _hm(until), hours)
    if ws[0] in GO_ON:
        edits = rt.st.setdefault("aside-edits", {})
        keys = [k for k in trip_keys(rt) if edits.get(k, {}).get("until", 0) > now]
        if not keys:
            return "походы и так не на паузе; " + _resin_show(ctx, rt).split("\n")[-1]
        for k in keys:
            rt.st["aside"][k] = now
            edits[k] = {"at": time.time_ns(), "until": now}
        rt.save()
        import forest_scout
        after = (rt.flag(forest_scout.KEY) or {}).get("after", 0)
        return "дальние походы за смолой снова разрешены" + (
            "; сам поход отдыхает до %s" % _hm(after) if after > now else "")
    raise Fail("resin [пауза [часы] | дальше]")


# ---- sapling: one free sapling moved to a better place ----

FROM_MARK = {"от", "у", "из", "с", "со", "from"}
TO_MARK = {"к", "ко", "в", "во", "на", "до", "под", "to"}
NEAR_WORDS = {"возле", "около", "рядом", "близ"}
CANCEL = {"отмена", "отменить", "отмени", "cancel"}
RESUME = {"дальше", "продолжить", "продолжай", "снова", "resume"}
FILLER = {"саженец", "саженца", "саженцы", "саженцу", "деревце", "деревца", "росток", "sapling", "пересадить", "перенести",
          "пересади", "перенеси", "и", "the"}
STAGE_RU = {"lifting": "выкапываю", "carrying": "несу в сумке", "planted": "посажен", "cancelled": "отменена"}
FAR = 64                # the mod's limit: a planting site within 64 blocks (32 up or down)
AROUND = 5              # a named place: its new cell within this many blocks of it


def _ticket_file(folder, entry):
    """The mod's per-bot ticket (Transplanting.cs TransplantPath): next to the bot's `in` folder."""
    inbox = os.path.join(folder, *(entry.get("in") or "claudebots/%s/in" % entry.get("id")).split("/"))
    return os.path.join(os.path.dirname(inbox), "transplant.json")


def ticket_path():
    return _ticket_file(data(), me())


def _pending(ticket):
    return bool(ticket) and ticket.get("stage") not in ("planted", "cancelled")


def _ticket_line(t):
    if not t:
        return "пересадок ещё не было"
    return "пересадка %s: %s → %s — %s" % (t.get("what"), " ".join(map(str, t.get("from") or [])),
                                           " ".join(map(str, t.get("to") or [])), STAGE_RU.get(t.get("stage"), t.get("stage")))


def _last_order():
    """The end of the bot's last transplant order, from its events (a site refused writes no ticket): a line or ""."""
    path = ctl.bot_path("events")
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if '"transplant"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "task" and e.get("do") == "transplant" and e.get("state") != "progress":
            return "последний приказ %s (%s): %s" % (e.get("id"), e.get("state"), str(e.get("msg") or "")[:160])
    return ""


def _place(ctx, phrase):
    """A place in words → (point [x, z] or [x, y, z], its name, exact). exact: coordinates, the very column."""
    ws = [x for x in phrase if _w(x) not in NEAR_WORDS]
    if not ws:
        raise Fail("какое место? x,z, центр, костёр, склад, дом Имя, здесь")
    if isinstance(ws[0], list):
        return [int(v) for v in ws[0]], "точка", True
    w = _w(ws[0])
    rest = [_w(x) for x in ws[1:]]
    m = re.fullmatch(r"(-?\d+),(-?\d+)(?:,(-?\d+))?", w)
    if m:
        return ([int(m[1]), int(m[2]), int(m[3])] if m[3] else [int(m[1]), int(m[2])]), "точка", True
    if w.startswith("центр") or w.startswith("площад") or w == "center":
        c = ctx.center()
        if not c:
            raise Fail("у тебя нет деревни — центра нет")
        return [c[0], c[-1]], "центр деревни", False
    if w.startswith(("кост", "лавк", "лавоч", "скам", "очаг")) or w in ("bench", "fire"):
        fire = ctx.done("campfire")
        if not isinstance(fire, list) or len(fire) < 2:
            raise Fail("костра деревни на доске нет")
        return [fire[0], fire[-1]], "костёр с лавками", False
    if w.startswith("склад") or w == "store":
        stores = ctx.view.get("stores") or []
        if not stores:
            raise Fail("складов на доске нет")
        if rest and rest[0].isdigit():
            s = next((s for s in stores if s["id"] == int(rest[0])), None)
            if not s:
                raise Fail("нет склада %s" % rest[0])
        else:
            here = ctx.pos() or stores[0]["pos"]
            s = min(stores, key=lambda s: math.dist([s["pos"][0], s["pos"][-1]], [here[0], here[-1]]))
        return list(s["pos"]), "склад %s" % s["id"], False
    if w.startswith(("дом", "хижин", "изб")) or w == "home":
        who = _resident_named(ctx, rest) if rest else ctx.id
        if who is None:
            raise Fail("чей дом? дом Имя (жителя деревни)")
        h = ctx.home(who)
        if not h:
            raise Fail("на доске нет дома: %s" % ctx.name(who))
        return list(h), "дом: %s" % ctx.name(who), False
    if w in ("здесь", "тут", "меня", "себя", "мной", "here", "сюда"):
        p = ctx.pos()
        if not p:
            raise Fail("меня нет в мире")
        return [int(math.floor(p[0])), int(math.floor(p[1])), int(math.floor(p[2]))], "здесь", False
    if w.startswith("участ") or w == "plot":
        if not rest or not rest[0].isdigit():
            raise Fail("какой участок? участок N")
        p = next((p for p in ctx.view.get("plots") or [] if p["id"] == int(rest[0])), None)
        if not p:
            raise Fail("нет участка %s" % rest[0])
        a = p["area"]
        return [(a[0] + a[2]) // 2, (a[1] + a[3]) // 2], "участок %s" % p["id"], False
    who = _resident_named(ctx, ws)
    if who is not None and ctx.home(who):
        return list(ctx.home(who)), "дом: %s" % ctx.name(who), False
    raise Fail("не знаю место «%s»: x,z, центр, костёр, склад [N], дом Имя, участок N, здесь" % ws[0])


def _find_sapling(point, exact, wood):
    """The nearest free sapling (of the wood) at a place, by the mod's find: (x, y, z, code) or None."""
    import macros
    x, z = int(math.floor(point[0])), int(math.floor(point[-1]))
    hits = [h for h in macros.found("sapling-" + (wood + "-" if wood else ""), 2 if exact else 10, 12, x, z)
            if re.fullmatch(r"sapling-[a-z]+-free", ctl.unsnowed(h[3].split(":")[-1]))]
    if exact and len(point) == 3:
        hits = [h for h in hits if list(h[:3]) == list(point)] or hits
    hits.sort(key=lambda h: math.dist([h[0], h[2]], [x, z]))
    return hits[0] if hits else None


def _open(code):
    return code in ("air", "me") or str(code).startswith(("tallgrass", "flower", "fern", "snowlayer"))


TREE = re.compile(r"^(log-(grown|resin|resinharvested)-|logsection-grown|sapling-)")


def _scan(box):
    import macros
    msg = ""
    for _ in range(3):
        st, msg = macros.ask({"do": "scan", "box": box}, 20)
        if st in ("ok", "done") and "columns x" in (msg or ""):
            return msg
        if "not loaded" not in (msg or ""):
            break
        time.sleep(3)                       # the mod loads the place on the first ask: ask again
    raise Fail("не вышло осмотреть место: %s" % (msg or "нет ответа")[:120])


def _column(code, cx, cz, ys, rects, source):
    """The cell over the ground of a column as the mod checks a site (GoodForSapling, RoomForTree with gap 3): (cell, None)
    or (None, why)."""
    import walking
    if any(walking.contains((cx, cz), rect, 1) for rect in rects):
        return None, "постройка"
    ground = None
    for y in range(max(ys) - 1, min(ys) - 1, -1):
        c = code(cx, y, cz)
        if c and str(c).startswith(("soil-", "forestfloor")) and _open(code(cx, y + 1, cz)):
            ground = y
            break
    if ground is None:
        return None, "нет открытой почвы"
    cell = [cx, ground + 1, cz]
    if source and [source[0], source[2]] == [cx, cz]:
        return None, "то же место"
    if any(not _open(code(cx, cell[1] + i, cz)) for i in range(1, 5) if code(cx, cell[1] + i, cz) is not None):
        return None, "над ним крона или крыша"
    # (The sapling itself counts too: the mod checks the new site before it is lifted, so 3 blocks off at least.)
    for dx in range(-2, 3):
        for dz in range(-2, 3):
            for dy in range(-2, 4):
                c = code(cx + dx, cell[1] + dy, cz + dz)
                if c and TREE.match(str(c)):
                    return None, "дерево или саженец ближе 3 блоков"
    return cell, None


def _site(ctx, point, exact, name, source):
    """The cell to plant in: the very column named, or the nearest good one within AROUND of a named place (2 off it)."""
    import routine as r
    import walking
    x, z = int(math.floor(point[0])), int(math.floor(point[-1]))
    reach = 0 if exact else AROUND
    if abs(x - source[0]) > FAR + reach or abs(z - source[2]) > FAR + reach:
        raise Fail("слишком далеко: саженец переносят не дальше %d блоков от того места, где он растёт" % FAR)
    yc = int(point[1]) if len(point) == 3 else int(source[1])
    msg = _scan([x - reach - 2, yc - 8, z - reach - 2, x + reach + 2, yc + 8, z + reach + 2])
    read = r._scan_code(msg)
    if not read:
        raise Fail("осмотр места не прочитан")
    code, (_, _, _, _, ys) = read
    rects = [b["rectangle"] for b in walking.load_buildings(data())]
    cols = [(x, z)] if exact else sorted(((cx, cz) for cx in range(x - reach, x + reach + 1)
                                          for cz in range(z - reach, z + reach + 1)
                                          if 2 <= math.dist((cx, cz), (x, z)) <= reach
                                          and abs(cx - source[0]) <= FAR and abs(cz - source[2]) <= FAR),
                                         key=lambda p: math.dist(p, (x, z)))
    why = {}
    for cx, cz in cols:
        cell, bad = _column(code, cx, cz, ys, rects, source)
        if cell:
            return cell
        why[bad] = why.get(bad, 0) + 1
    if exact:
        raise Fail("в %d,%d саженец не посадить: %s — выбери другое место" % (x, z, next(iter(why))))
    raise Fail("у места «%s» не нашёл клетки под саженец в %d блоках (%s) — назови точку x,z" % (
        name, reach, ", ".join("%s: %d" % kv for kv in why.items())))


def _fits(src, dst):
    if list(src) == list(dst):
        raise Fail("это то же место")
    if abs(src[0] - dst[0]) > FAR or abs(src[2] - dst[2]) > FAR or abs(src[1] - dst[1]) > FAR // 2:
        raise Fail("слишком далеко: саженец переносят не дальше %d блоков" % FAR)


@handle("sapling", "[порода] [от <место>] к <место> | дальше | отмена",
        "пересадить саженец (до 64 м): место — x,z, центр, костёр, склад, дом Имя, здесь; без слов — как идёт пересадка",
        who="all", aliases=("пересадить",), body=True)
def h_sapling(words, kv):
    """Пересадить один свободный саженец на другое место (до 64 блоков): выкопать, подобрать, посадить — как игрок.
Новое место проверяется до того, как саженец тронут: плодородная земля, свободно над ним, рядом нет деревьев.
  sapling                                   как идёт пересадка
  sapling сосна у костра к дому <Имя>       сосенку с места у лавок — к дому соседа (клетку выберу сам, в 5 блоках)
  sapling берёза от 505488,507976 в 505468,507948    точные точки x,z
  sapling к 505470,507950                   прежняя пересадка не закончена: посадить её саженец в другом месте
  sapling дальше                            продолжить прерванную пересадку
  sapling отмена                            отменить незаконченную (саженец в сумке или на земле останется)
Места: x,z, центр, костёр (лавки), склад [N], дом [Имя], участок N, здесь. Порода — по-русски (сосна, берёза, дуб…);
без «от» ищу саженец рядом с собой. Нужна одна свободная ячейка в сумке. Итог придёт событием."""
    import macros
    ctx = _ctx()
    ticket = read_json(ticket_path(), None)
    pending = _pending(ticket)
    ws = list(words)
    low = [_w(x) for x in ws]
    if not ws and not kv:
        last = _last_order()
        return _ticket_line(ticket) + ("\n" + last if last else "")
    if low and low[0] in CANCEL:
        if not pending:
            return "отменять нечего: " + _ticket_line(ticket)
        oid = ctl.send({"do": "transplant", "cancel": True})
        return "отменяю: %s (итог придёт событием %s)" % (_ticket_line(ticket), oid)
    if low and low[0] in RESUME:
        if not pending:
            raise Fail("незаконченной пересадки нет: " + _ticket_line(ticket))
        oid = ctl.send({"do": "transplant", "from": ticket["from"], "to": ticket["to"], "what": ticket["what"]})
        return "продолжаю: %s (итог придёт событием %s)" % (_ticket_line(ticket), oid)
    wood, mode, phrase, loose = None, None, {"from": [], "to": []}, []
    for word, w in zip(ws, low):
        if w in FROM_MARK or (w in NEAR_WORDS and mode is None):
            mode = "from"
            continue
        if w in TO_MARK:
            mode = "to"
            continue
        if w in FILLER:
            continue
        sp = wood_of(w) if mode is None or not phrase[mode] else None
        if sp and not re.fullmatch(r"-?\d+,.*", w):
            wood = wood or sp
            continue
        (phrase[mode] if mode else loose).append(word)
    for key in ("from", "to"):
        if kv.get(key) is not None:
            phrase[key] = [kv[key]] if isinstance(kv[key], list) else str(kv[key]).split()
    if loose:
        if not phrase["to"]:
            phrase["to"], loose = [loose[-1]], loose[:-1]
        if loose and not phrase["from"]:
            phrase["from"] = loose
    if kv.get("what"):
        wood = wood_of(str(kv["what"]).replace("sapling-", "").split("-")[0]) or wood
    if not phrase["to"]:
        raise Fail("куда? sapling [порода] [от <место>] к <место>")
    if pending:
        if phrase["from"] or (wood and not str(ticket.get("what", "")).startswith("sapling-%s-" % wood)):
            raise Fail("прежняя пересадка не закончена (%s): sapling дальше, sapling к <место> — другое место для неё, "
                       "или sapling отмена" % _ticket_line(ticket))
        to_point, to_name, to_exact = _place(ctx, phrase["to"])
        src = list(ticket["from"])
        dst = _site(ctx, to_point, to_exact, to_name, src)
        _fits(src, dst)
        oid = ctl.send({"do": "transplant", "from": src, "to": dst, "what": ticket["what"], "retarget": True})
        return "начато: саженец %s — на новое место %s (%s); итог придёт событием %s" % (
            ticket["what"], " ".join(map(str, dst)), to_name, oid)
    if macros.bag_room() < 1:
        raise Fail("нужна одна свободная ячейка в сумке (лишнее на склад: storeall)")
    if phrase["from"]:
        from_point, from_name, from_exact = _place(ctx, phrase["from"])
    else:
        p = ctx.pos()
        if not p:
            raise Fail("меня нет в мире")
        from_point, from_name, from_exact = [int(math.floor(p[0])), int(math.floor(p[2]))], "рядом со мной", False
    hit = _find_sapling(from_point, from_exact, wood)
    if not hit:
        raise Fail("саженца%s у места «%s» нет (смотрел в %d блоках)" % (
            " (" + wood_ru(wood) + ")" if wood else "", from_name, 2 if from_exact else 10))
    src, what = [hit[0], hit[1], hit[2]], hit[3].split(":")[-1]
    to_point, to_name, to_exact = _place(ctx, phrase["to"])
    dst = _site(ctx, to_point, to_exact, to_name, src)
    _fits(src, dst)
    oid = ctl.send({"do": "transplant", "from": src, "to": dst, "what": what})
    return "начато: пересадка %s %s (%s) → %s (%s); итог придёт событием %s" % (
        what, " ".join(map(str, src)), from_name, " ".join(map(str, dst)), to_name, oid)


# ---- the think tree's checks of the forest (thinktree.py): read only, every half minute, no model ----

STUCK = 20 * 60             # a transplant ticket untouched this long, with no transplant going on, is left half done
NEAR = 8                    # a buyer this near can pay now (the mod's deals: in 8 m)
GO_FAR = 200                # farther than this a walk to the buyer is no errand (the base is 7 km off: the metro, words)


def _dist_to(view, name):
    """How far the one named (a player online or a bot) stands from this bot, in metres; None when not known."""
    for p in view.state().get("players") or []:
        if p.get("name") == name and p.get("dist") is not None:
            return float(p["dist"])
    here = (view.state().get("bot") or {}).get("pos")
    for e in view.entries or []:
        if e.get("name") == name and e.get("id") != view.bot:
            pos = (view.state(e["id"]).get("bot") or {}).get("pos")
            if here and pos:
                return math.dist(here, pos)
    return None


@check("resin-ready", "Партия смолы собрана", who=("line:W",), cooldown=120, prio=6)
def c_resin_ready(view):
    """A trade offer of this bot promises resin and the bag holds the whole batch now (the routine gathered it): the
    handing over is a deal — the buyer pays and the mod gives; this bot tells him or takes it to him."""
    have = view.bag.get("resin", 0)
    for o in view.my_offers:
        n = (o.get("give") or {}).get("n")
        if _offer_good(o) != "resin" or type(n) is not int or n <= 0 or have < n:
            continue
        buyer = o.get("buyer")
        text = "в сумке %d смолы — партия %s собрана (%s, цена %s)" % (
            have, o.get("id"), ("покупатель " + buyer) if buyer else "для любого", _price(o))
        options = []
        if buyer:
            d = _dist_to(view, buyer)
            if d is not None:
                text += "; %s %s" % (buyer, "рядом — может купить сейчас" if d <= NEAR else
                                     "в %d м" % d if d <= GO_FAR else "далеко, в %d м" % d)
            options.append("сказать покупателю: tell player=%s 'Смола готова: %d комков. Приходи за ней.'" % (buyer, n))
            if d is not None and NEAR < d <= GO_FAR:
                options.append("отнести: go %s" % buyer)
        options.append("посмотреть: resin")
        return Finding(text, key="%s:ready" % (o.get("quote") or o.get("id")), options=options)
    return None


def _away(view, ctx, keeper):
    """Why the pit's keeper does not work it now (gone, lives elsewhere, its routine off, out of the world), or None."""
    if keeper is None:
        return "у ямы нет хозяина"
    name = ctx.name(keeper)
    if not any(e.get("id") == keeper for e in view.entries or []):
        return "%s больше не житель" % name
    if keeper not in ctx.residents():
        return "%s живёт не здесь" % name
    if _routine_file(keeper, view.data).get("on") is False:
        return "%s: распорядок выключен" % name
    st = view.state(keeper)
    if time.time() - float(st.get("ts") or 0) < 120 and not st.get("bot"):
        return "%s: нет в мире" % name
    return None


@check("coalpit-keeper", "Угольную яму некому вести", who=("line:W", "line:C"), cooldown=60, prio=5)
def c_coalpit_keeper(view):
    """A neighbour asks for charcoal, and the one who keeps the village's pit is away: the pit stands. Shown only when
    this bot could take the pit now (the same checks as `coalpit беру`)."""
    wants = [w for w in (view.village or {}).get("wants") or [] if w.get("item") == "charcoal" and w.get("for") != view.bot]
    if not wants:
        return None
    import charcoal_duty
    import routine
    ctx = routine.Ctx(view.data, view.bot, view.entries or [])
    duty = charcoal_duty.assignment(ctx)
    keeper = _keeper(ctx, duty)
    if keeper == view.bot:
        return None                         # its own routine works the pit
    why = _away(view, ctx, keeper)
    if not why:
        return None
    try:
        _handover(ctx, duty, keeper, view.bot, view.data)
    except Fail:
        return None
    w = wants[0]
    asker = w.get("name") or ctx.name(w["for"])
    pit = (_routine_file(keeper, view.data).get("flags") or {}).get("charpit") if keeper else None
    return Finding("%s просит угля ×%s, а яму держит %s (%s); яма %s" % (
        asker, w.get("n"), ctx.name(keeper) if keeper else "никто", why, _pit_text(pit)),
        key="%s:%s" % (w.get("id"), keeper),
        options=["взять яму себе: coalpit беру", "посмотреть: coalpit", "ответить: tell player=%s '…'" % asker])


@check("sapling-stuck", "Пересадка не закончена", who=("line:W",), cooldown=60, prio=4)
def c_sapling_stuck(view):
    """A transplant was left half done (the sapling being lifted or carried in the bag) and no transplant goes on: go on
    with it, plant it elsewhere, or call it off."""
    path = _ticket_file(view.data, view.entry())
    ticket = ctl.read_json(path)
    if not _pending(ticket):
        return None
    try:
        idle = time.time() - os.path.getmtime(path)
    except OSError:
        return None
    task = str((view.state().get("bot") or {}).get("task") or "")
    if idle < STUCK or task.split(" ", 1)[0] == "transplant":
        return None
    return Finding("%s; с ней ничего не делается %d мин" % (_ticket_line(ticket), idle // 60),
                   key="%s:%s" % (ticket.get("key"), ticket.get("stage")),
                   options=["продолжить: sapling дальше", "посадить в другом месте: sapling к <место>",
                            "отменить: sapling отмена"])
