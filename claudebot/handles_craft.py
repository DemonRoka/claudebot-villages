"""Handles of the crafts: the village's Мастер (role crafter — miner, potter, smith; bot 5 Добрыня on the live server)
and what the neighbours ask of him.

What the session that drove Добрыня on 11.10 decided by hand, each as one line of a small agent:

  prospect   the rock the routine's scouting looks for (`routine prospect quern`, its state read as JSON before):
             prospectwork.py reads claudebots/N/brain/prospect.json at every look; its own cli writes the file.
  forge      a smithing bill (a saw for Тихон, a chisel): the crafter's routine takes new bills and cancels out of
             routine.json (Routine.take_outside); smithwork.py forges them once the smithy has its forge and anvil.
  pottery    a bill of clay wares (flowerpots by the doors, a planter for Ждана): formed, fired in the pit kilns of the
             place for firing, then given or set down (routine.wares, kiln_work, wares_out).
  paths      the plaza's paths of the common work (routine.common, path_deed, pathreserve): one counts as laid (11.10
             the player laid his own to the woodshed: the board's done path-p119) or is laid again.

The hooks of 12.10 (decisions the panel's routine kept only in memory):
  hearth     the fire the crafter smelts on: routine.json forge-fire-set {fire, at} — Routine.take_outside sets the flag
             forge-fire (and a batch's smelt-active.fire while it is still to be smelted), once per edit.
  forge/pottery `первым <номер>` / prio=1..5: routine.json bills-prio {bill id | «#<want id>»: prio} (take_outside
             merges it), or a new bill's own prio; routine.ware_orders sorts by it, wares_out gives in that order.
  vessels    where the next storage vessel goes: claudebots/<crafter>/brain/vessels.json {"to": "cellar"|"store"|<store
             id>}, read by routine.vessels at every look.
  prospect дальше  a find turned down: prospect.json skip [[x,y,z]…]; prospectwork.state searches on from the next
             place (the cursor kept), prospectwork.result never takes that place again.

forge and pottery are `routine make|bills|unmake` made simpler for a small model (their help says so): Russian names
in any form («миски», «пилу»), the recipient written by its exact name (a bill «для Тихону» is never settled:
deliveries.given matches the name the mod reports), places as words (склад, двери), and with no words the state of the
smithy or of the kilns: what is there and what the work waits for.

The think tree's checks of the crafts (thinktree.py: looked at every half minute, no model) wake the crafter's agent at
a fork the routine cannot settle itself:
  prospect-result  the scouting found a rock of its goal (it stops there and digs nothing) or went round for nothing;
  craft-waits      a want of the crafter's work (charcoal, firewood, rope…) open on the board for two hours: whom to ask;
  smith-blocked    a smithing bill waits three hours for the smithy the carpenter still builds.

"""
import plandoor
import contextlib
import io
import math
import os
import re
import time

import ctl
import jsonio
import village
from handles import Fail, data, handle, me, read_json

try:
    from thinktree import Finding, check
except ImportError:         # a checkout without the think tree: the handles still work
    Finding = None

    def check(*_args, **_kv):
        return lambda func: func

# Rock names as the game's Russian has them (lang/ru.json, rock-<code>).
ROCK_RU = {"granite": "гранит", "andesite": "андезит", "basalt": "базальт", "peridotite": "перидотит",
           "claystone": "аргиллит", "shale": "глинистый сланец", "sandstone": "песчаник", "limestone": "известняк",
           "chalk": "мел", "chert": "кремнистый сланец", "conglomerate": "конгломерат", "phyllite": "филлит",
           "slate": "аспидный сланец", "bauxite": "боксит", "marble": "мрамор", "obsidian": "обсидиан",
           "suevite": "зювит"}
ROCK_STEMS = [("гранит", "granite"), ("андезит", "andesite"), ("базальт", "basalt"), ("перидотит", "peridotite"),
              ("аргиллит", "claystone"), ("песчаник", "sandstone"), ("известняк", "limestone"),
              ("конгломерат", "conglomerate"), ("филлит", "phyllite"), ("боксит", "bauxite"), ("мрамор", "marble"),
              ("обсидиан", "obsidian"), ("зювит", "suevite")]
SLATES = {"глинист": "shale", "кремнист": "chert", "аспидн": "slate"}     # «… сланец»: three rocks of the game
DIRS = ["востоку", "юго-востоку", "югу", "юго-западу", "западу", "северо-западу", "северу", "северо-востоку"]

# Wares by the stems of their Russian names (any case and number); the first match wins.
POTTERY = [("цветоч", "flowerpot"), ("черепиц", "shingle"), ("кирпич", "brick"), ("кашпо", "planter"),
           ("крынк", "crock"), ("кувшинч", "jug"), ("миск", "bowl"), ("котел", "pot"), ("котл", "pot"),
           ("горш", "pot"), ("лейк", "wateringcan")]
SMITH = [("пил", "saw"), ("долот", "chisel"), ("гвозд", "nails"), ("скоб", "nails"), ("пластин", "plate")]
MAX_N = {"shingle": 96, "brick": 64, "nails": 32, "plate": 8, "saw": 4, "chisel": 4}     # else 16 a bill
CANCEL = ("снять", "сними", "отменить", "отмени", "отмена", "убрать", "убери", "cancel", "unmake")
FOR_WORDS = ("для", "кому", "for")
SELF_WORDS = ("себе", "мне", "me", "self")
FILLER = ("к", "ко", "у", "на", "в", "во", "и", "шт", "штук", "штуки", "штука", "x", "×", "до")
DOOR_WARES = ("flowerpot", "planter")       # the decorative ones go by the doors

# The think tree's checks of the crafts.
CRAFTER = ("line:M", "line:N")     # alerts for whoever is at the crafts or the deep now (worklines.py)
WANT_WAIT = 2 * 3600        # a want of the crafter's work this old and still open: the neighbours' routines did not give it
SMITH_WAIT = 3 * 3600       # a smithing bill this old while the smithy is still being built
CRAFT_INPUTS = re.compile(r"^(charcoal|clay|rope|firewood|drygrass|stick|tongs|nugget|ingot|cobblestone|stone-|plank|log|"
                          r"cattailtops)")
# Whom to ask first for a thing: the lines of work that make it (worklines.py; anyone may — no roles since 28.11).
PRODUCERS = {"charcoal": ("C", "W"), "firewood": ("W", "C"), "log": ("W", "C"),
             "plank": ("C", "W"), "stick": ("W", "C"), "drygrass": ("S",),
             "rope": ("S",), "cattailtops": ("S",)}
SELF_MADE = {"clay": "digclay n=16", "stick": "sticks", "firewood": "firewood n=8", "drygrass": "hay"}


# ---- plumbing ----

def _rfile(bid):
    return os.path.join(data(), "claudebots", str(bid), "brain", "routine.json")


def _save_json(path, obj):
    """Atomically, as handles.write_json, but through a temporary file of its own: the panel's Routine.save writes
    routine.json.tmp, and two writers of one temporary file could leave a torn routine.json."""
    try:
        jsonio.write(path, obj, indent=1, retries=39)   # 40 tries of the replace
    except PermissionError:                             # the panel is reading it right now (Windows)
        raise Fail("файл занят панелью — попробуй ещё раз")


def _quiet(fn, *args):
    """Runs a mechanism's own cli and keeps what it printed: (exit code, text)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args)
    return rc or 0, buf.getvalue().strip()


def _ctx(bot):
    import routine
    return routine.Ctx(data(), bot, ctl.bots_list())


class _View:
    """A routine's state read from its file (for routine's readers that take an rt: ware_orders, in_kilns)."""

    def __init__(self, st):
        self.st = st

    def flag(self, k, default=None):
        return (self.st.get("flags") or {}).get(k, default)


def _low(w):
    return str(w).lower().replace("ё", "е").strip(".,!?;:«»\"'()")


def _stem(name):
    n = name.lower()
    return n[:-1] if n[-1:] in "аяьй" and len(n) > 2 else n


def _named(word, name):
    """The word is this name in any case (Ждана, Ждане, Ждану; Тихон, Тихону), as mind.Mind._named_in."""
    w = _low(word)
    return bool(name) and len(w) >= 2 and w.startswith(_stem(name).replace("ё", "е")) and len(w) <= len(name) + 2


def _players():
    """Players the bots know: online now (a state's players) or met in trade (its rep)."""
    out = []
    for b in ctl.bots_list():
        st = read_json(os.path.join(data(), *str(b.get("state") or "x").split("/")), {})
        for p in st.get("players") or []:
            if p.get("name") and p["name"] not in out:
                out.append(p["name"])
        for name in ((st.get("trade") or {}).get("rep") or {}):
            if name not in out:
                out.append(name)
    return out


def _bot_names(ctx):
    """The residents' names first, then the other bots'."""
    names = [ctx.name(r) for r in ctx.residents()]
    return names + [b["name"] for b in ctl.bots_list() if b.get("name") and b["name"] not in names]


def _person(word, ctx):
    """A bot (residents first) or a known player by a word in any case: its exact name. Fail if nobody."""
    if isinstance(word, int) or str(word).isdigit():
        names = [b.get("name") for b in ctl.bots_list() if str(b.get("id")) == str(word)]
        if names and names[0]:
            return names[0]
    names = _bot_names(ctx)
    for n in names:
        if _named(word, n):
            return n
    for p in _players():
        if p.lower() == str(word).lower():
            return p
    raise Fail("не знаю, кто это: «%s» (жители: %s)" % (word, ", ".join(ctx.name(r) for r in ctx.residents())))


def _crafter(ctx):
    cid = ctx.who("M")
    if cid is None:
        # 16.11 «Проба» e180: Марфа wanted to fire 48 shingles for Ярополк herself and got only «no one with the role» — in a
        # village where each does what is needed (souls, no crafter) the order has no one to go to, but the work has a way.
        raise Fail("заказа тут некому принять: никто в деревне сейчас не за ремеслом (гончарня, кузня) — каждый делает сам. "
                   "Сделай сама/сам: `дело цель what=<код> n=<сколько>` (черепица — shingle-burned-red, кирпич — burnedbrick-red, "
                   "гвозди — metalnailsandstrips-copper) или `хочу <вещь>` (миски, кувшин, клещи); или попроси соседа словами")
    return cid


def _gen(name):
    """A name in the genitive, for «к дому Жданы»: Ждана → Жданы, Добрыня → Добрыни, Гордей → Гордея, Тихон → Тихона."""
    if name.endswith("я") or name.endswith("а") and name[-2:-1] in "гкхжчшщ":
        return name[:-1] + "и"
    if name.endswith("а"):
        return name[:-1] + "ы"
    if name[-1:] in "йь":
        return name[:-1] + "я"
    if name[-1:].lower() in "бвгджзклмнпрстфхцчшщ":
        return name + "а"
    return name


def _where(center, pos):
    """«в 140 м к востоку от центра» for a point."""
    if not center or not pos:
        return ""
    dx, dz = pos[0] - center[0], pos[-1] - center[1]
    d = math.hypot(dx, dz)
    if d < 8:
        return "у центра деревни"
    return "в %d м к %s от центра" % (round(d), DIRS[int(round(math.atan2(dz, dx) / (math.pi / 4))) % 8])


# ---- prospect: what rock the crafter's scouting looks for ----

def _rocks(words):
    """Rock codes from words in Russian or English («гранит, базальт», «жернова»); Fail on an unknown or vague one."""
    import prospectwork
    toks = [t for t in re.split(r"[\s,;]+", " ".join(_low(w) for w in words)) if t]
    if any(t.startswith("жернов") or t == "quern" for t in toks):
        return list(prospectwork.QUERN_ROCKS)
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        i += 1
        if t in ("и", "или", "порода", "породу", "породы", "искать", "ищи", "найди", "камень"):
            continue
        slate = next((code for stem, code in SLATES.items() if t.startswith(stem)), None)
        if slate:
            if i < len(toks) and toks[i].startswith("слан"):      # сланец, сланца, сланцы
                i += 1
            code = slate
        elif t.startswith("слан"):
            raise Fail("какой сланец: глинистый (shale), кремнистый (chert) или аспидный (slate)?")
        elif t.startswith("кремен") or t.startswith("кремн"):
            raise Fail("кремень — не порода: его собирают на земле (flint)")
        elif t in prospectwork.ROCKS:
            code = t
        elif re.fullmatch(r"мел(а|у|ом)?", t) or t == "chalk":
            code = "chalk"
        else:
            code = next((c for stem, c in ROCK_STEMS if t.startswith(stem)), None)
        if not code or code not in prospectwork.ROCKS:
            raise Fail("не знаю породы «%s»; есть: %s, или жернова" % (t, ", ".join(ROCK_RU[r] for r in sorted(prospectwork.ROCKS))))
        if code not in out:
            out.append(code)
    if not out:
        raise Fail("какую породу искать? например: prospect гранит,базальт или prospect жернова")
    return out


def _rocks_ru(codes):
    return ", ".join(ROCK_RU.get(c, c) for c in codes or [])


def _found_text(center, f):
    pos = f.get("pos") or []
    return "%s%s у %s (%s)" % (ROCK_RU.get(f.get("rock"), f.get("rock")), " под почвой" if f.get("buried") else " на виду",
                               " ".join(str(v) for v in pos), _where(center, pos))


def _prospect_line(bot):
    import prospectwork
    cfg = read_json(prospectwork.path(data(), bot), {})
    st = read_json(_rfile(bot), {})
    work = (st.get("flags") or {}).get("prospect")
    ctx = _ctx(bot)
    off = "" if st.get("on", True) else " (распорядок выключен — сейчас никто не ходит)"
    if not cfg.get("on"):
        line = "разведка породы не задана (prospect гранит,базальт или prospect жернова)"
        if work and work.get("found"):
            line += "; прошлая находка — " + _found_text(ctx.center(), work["found"])
        return line + off
    rocks = _rocks_ru(cfg.get("rocks"))
    total = len(list(prospectwork.points(ctx.center()))) if ctx.center() else 25
    if not work or work.get("request") != cfg.get("request"):
        return "разведка назначена (%s), распорядок ещё не начал: %d мест до 330 м, ходит с 7 до 15 ч по игре%s" % (
            rocks, total, off)
    hist = work.get("history") or []
    seen = sorted({r for h in hist for r in h.get("rocks") or []})
    lost = sum(1 for h in hist if h.get("result") == "unreachable")
    turned = sum(1 for h in hist if h.get("result") == "rejected")
    done = "осмотрено %d из %d мест%s%s%s" % (work.get("cursor", 0), total, ", не дойти: %d" % lost if lost else "",
                                              ", отвергнуто находок: %d" % turned if turned else "",
                                              "; видел: " + _rocks_ru(seen) if seen else "")
    if work.get("status") == "found" and work.get("found"):
        if list(work["found"].get("pos") or []) in prospectwork.skipped(cfg):
            return "находку %s отвергли — распорядок пойдёт искать дальше, когда дойдёт черёд; %s%s" % (
                _found_text(ctx.center(), work["found"]), done, off)
        return "нашёл: %s; %s. Поиск стоит — осмотри место (scout, inspect), добывать начинай сам; не годится — " \
               "prospect дальше%s" % (_found_text(ctx.center(), work["found"]), done, off)
    if work.get("status") == "exhausted":
        return "все %d мест осмотрены — %s нет; задай другую породу или prospect стоп%s" % (total, rocks, off)
    wait = (work.get("after") or 0) - time.time()
    return "ищу %s: %s%s%s" % (rocks, done, "; повтор через %d мин" % math.ceil(wait / 60) if wait > 0 else "", off)


NEXT_WORDS = ("дальше", "далее", "next", "пропусти", "пропустить", "мимо", "другую", "другое", "отвергнуть", "отвергаю")


def _prospect_next(bot, words):
    """The find the scouting stopped at turned down: its place into prospect.json skip (prospectwork.state lets it go
    and searches on from the next place, the cursor kept; prospectwork.result never takes it again)."""
    import prospectwork
    path = prospectwork.path(data(), bot)
    cfg = read_json(path, {}) or {}
    if not cfg.get("on"):
        raise Fail("разведка не задана — нечего продолжать (prospect <порода>)")
    work = ((read_json(_rfile(bot), {}) or {}).get("flags") or {}).get("prospect") or {}
    found = work.get("found") or {}
    if work.get("request") != cfg.get("request") or work.get("status") != "found" or len(found.get("pos") or []) != 3:
        raise Fail("находки, которую можно отвергнуть, нет — %s" % _prospect_line(bot))
    pos = [int(v) for v in found["pos"]]
    skip = prospectwork.skipped(cfg)
    if pos in skip:
        return "эту находку уже отвергли: %s" % _prospect_line(bot)
    cfg["skip"] = (skip + [pos])[-64:]
    _save_json(path, cfg)
    why = " ".join(str(w) for w in words).strip().strip("'\"")[:120]
    if why:
        village.diary_add(data(), bot, "разведка: отверг находку %s у %s — %s" % (
            ROCK_RU.get(found.get("rock"), found.get("rock")), " ".join(map(str, pos)), why))
    return "находку отвергаю (%s у %s); ищу %s дальше — со следующего места маршрута" % (
        ROCK_RU.get(found.get("rock"), found.get("rock")), " ".join(map(str, pos)), _rocks_ru(cfg.get("rocks")))


@handle("prospect", "[гранит,базальт… | жернова | дальше | стоп]",
        "что ищет разведка породы (до 330 м от центра); дальше — находка не годится; без слов — как идёт поиск",
        who="all", aliases=("порода",), help="""
Что ищет твоя разведка пород. Распорядок сам обходит 25 мест до 330 м от центра деревни (днём, с 7 до 15 ч по игре),
осматривает породы и записывает находки на доску. Нашёл подходящую — поиск стоит: место осмотри сам (scout, inspect),
добывать — тоже тебе (распорядок ничего не ломает).
  prospect                  как идёт: что ищу, сколько мест осмотрено, что нашёл
  prospect жернова          порода на жернова: гранит, андезит, базальт или перидотит
  prospect гранит,базальт   свои породы (по-русски или кодом: granite, basalt…)
  prospect дальше 'мало породы'   находка не годится: искать дальше со следующего места (её больше не предложит)
  prospect стоп             больше не ходить
Та же цель ещё раз ничего не сбрасывает; новая — поиск с начала маршрута.
Это `routine prospect` — только по-русски и с понятным ответом.""")
def prospect(words, kv):
    import prospectwork
    bot = me()["id"]
    if not words:
        return _prospect_line(bot)
    if _low(words[0]) in NEXT_WORDS:
        return _prospect_next(bot, words[1:])
    stop = _low(words[0]) in ("стоп", "stop", "off", "хватит", "отмена", "отменить", "нет", "не")
    rocks = [] if stop else _rocks(words)
    rc, out = _quiet(prospectwork.cli, data(), bot, ["off" if stop else ",".join(rocks)])
    if rc:
        raise Fail(out or "не вышло")
    if stop:
        return "разведка остановлена: новых походов не будет (идущий переход может закончиться)"
    if "уже записано" in out:
        return "эта цель уже задана (%s): обследованные места помнятся — %s" % (_rocks_ru(rocks), _prospect_line(bot))
    return ("разведка: ищу %s — распорядок обойдёт 25 мест до 330 м от центра (с 7 до 15 ч по игре); находку только "
            "запишет, добывать — тебе" % _rocks_ru(rocks))


# ---- forge and pottery: bills to the village's crafter (routine make / bills / unmake) ----

def _ware_of(word, family):
    """The ware a word names (a key of routine.WARES), None if none; Fail on a ware of the other craft."""
    import routine
    import smithwork
    w = _low(word)
    if w in routine.WARES or w.rstrip("s") in routine.WARES:
        key = w if w in routine.WARES else w.rstrip("s")
    elif w.startswith("кувшин") and not w.startswith("кувшинч"):
        raise Fail("большие кувшины-хранилища гончар деревни лепит сам для складов и погреба; маленький — «кувшинчик»")
    else:
        key = next((k for stem, k in POTTERY + SMITH if w.startswith(stem)), None)
    if key is None:
        return None
    smith = key in smithwork.PRODUCTS
    if family == "pottery" and smith:
        raise Fail("«%s» — работа кузни: forge %s" % (word, w))
    if family == "forge" and not smith:
        raise Fail("«%s» — работа гончара: pottery %s" % (word, w))
    return key


def _order_words(words, kv, family, names=()):
    """What a model's words order: dict(ware, n, who (a word), place 'doors'|'store'|None, why); names: the bots', so
    that «миски Ждане» without «для» is for her."""
    o = dict(ware=None, n=None, who=None, place=None, why=[])
    toks = list(words)
    i = 0
    while i < len(toks):
        raw = str(toks[i])
        i += 1
        if " " in raw.strip():
            o["why"].append(raw.strip())        # a phrase in quotes: what it is for
            continue
        w = _low(raw)
        m = re.fullmatch(r"[x×]?(\d+)(шт|штук|штуки)?", w)
        if m and o["n"] is None:
            o["n"] = int(m.group(1))
            continue
        if w in FILLER or not w:
            continue
        if w in FOR_WORDS:
            if i < len(toks):
                o["who"] = str(toks[i])
                i += 1
            continue
        if w in SELF_WORDS:
            o["who"] = "self"
            continue
        if w.startswith("двер") or w == "doors":
            o["place"] = "doors"
            continue
        if w.startswith("склад") or w == "store":
            o["place"] = "store"
            continue
        key = _ware_of(w, family)
        if key is not None:
            if o["ware"] is None:
                o["ware"] = key
            elif {o["ware"], key} == {"flowerpot", "pot"}:
                o["ware"] = "flowerpot"         # «цветочные горшки», «горшок цветочный»
            elif o["ware"] != key:
                raise Fail("по одному изделию за раз: %s или %s?" % (o["ware"], key))
            continue
        if o["who"] is None and any(_named(w, n) for n in names):
            o["who"] = raw                      # a name without «для»: for that one
            continue
        o["why"].append(raw)
    for k in ("для", "кому", "for"):
        if kv.get(k) not in (None, ""):
            o["who"] = kv[k]
    where = kv.get("куда", kv.get("to"))
    if where not in (None, ""):
        lw = _low(where)
        if lw.startswith("двер") or lw == "doors":
            o["place"] = "doors"
        elif lw.startswith("склад") or lw == "store":
            o["place"] = "store"
        else:
            raise Fail("куда — только склад или двери (места словами, не координаты)")
    if kv.get("n") not in (None, ""):
        try:
            o["n"] = int(kv["n"])
        except (TypeError, ValueError):
            raise Fail("n= — число")
    for k in ("зачем", "why"):
        if kv.get(k) not in (None, ""):
            o["why"].append(str(kv[k]))
    o["why"] = " ".join(o["why"]).replace("=", "-").strip()[:120]
    return o


def _bill_text(b, ctx=None):
    import routine
    to = b.get("for") or ("двери домов" if b.get("to") == "doors" else "место" if b.get("to") else "склад")
    p = b.get("prio")
    mark = "" if p in (None, 3) else ", первым" if p == 1 else ", приоритет %s" % p
    return "%s ×%d → %s (%s%s)" % (routine.WARE_RU.get(b["ware"], b["ware"]), int(b.get("n") or 0), to, b["id"], mark)


FIRST_WORDS = ("первым", "первый", "первая", "первой", "первое", "первую", "сначала", "вперёд", "вперед", "first")


def _prio(v):
    """prio= of an order: 1 (first) .. 5 (last), 3 an ordinary one."""
    try:
        p = int(str(v).strip())
    except ValueError:
        raise Fail("prio — число от 1 (первым) до 5 (последним), обычный заказ — 3")
    if not 1 <= p <= 5:
        raise Fail("prio — от 1 (первым) до 5 (последним), обычный заказ — 3")
    return p


def _queue(ctx, cid, st, family):
    """The crafter's open orders of one craft as his routine takes them (routine.ware_orders: by priority), each with
    its key in bills-prio (a bill's id, a want's «#<id>»)."""
    import routine
    import smithwork
    cctx = ctx if ctx.id == cid else _ctx(cid)
    out = []
    for o in routine.ware_orders(cctx, _View(st)):
        if (o["ware"] in smithwork.PRODUCTS) == (family == "forge"):
            out.append(dict(o, key=o["id"] if o["src"] == "bill" else "#%s" % o["id"]))
    return out


def _order_text(ctx, o):
    if o["src"] == "bill":
        return _bill_text(o)
    import routine
    p = o.get("prio")
    return "%s ×%d → %s (просьба #%s%s)" % (routine.WARE_RU.get(o["ware"], o["ware"]), int(o["n"]), ctx.name(o["for"]), o["id"],
                                           "" if p in (None, 3) else ", первым" if p == 1 else ", приоритет %s" % p)


def _bill_prio(ctx, family, words, prio):
    """An open order of the crafter put in its place in his queue: bills-prio of his routine.json {key: prio}
    (Routine.take_outside merges it, ware_orders sorts by it; a bill's id, a want's «#<id>»). The crafter places any
    order; a neighbour only its own."""
    cid = _crafter(ctx)
    path = _rfile(cid)
    st = read_json(path, {}) or {}
    queue = _queue(ctx, cid, st, family)
    craft = "кузнеца" if family == "forge" else "гончара"
    if not queue:
        raise Fail("открытых заказов %s нет" % ("кузнецу" if family == "forge" else "гончару"))
    toks = [_low(w) for w in words]
    keys = [t for t in toks if re.fullmatch(r"b\d+", t)] + ["#%s" % t.lstrip("#") for t in toks if re.fullmatch(r"#?\d+", t)]
    if keys:
        hits = [o for o in queue if o["key"] in keys]
    else:
        o = _order_words(words, {}, family, _bot_names(ctx))
        hits = [q for q in queue if (o["ware"] is None or q["ware"] == o["ware"])
                and (not o["who"] or o["who"] == "self" or _named(o["who"], q.get("for") if isinstance(q.get("for"), str)
                                                                       else ctx.name(q["for"]) if q.get("for") else ""))]
    if not hits:
        raise Fail("нет такого заказа; в очереди %s: %s" % (craft, "; ".join(_order_text(ctx, q) for q in queue[:5])))
    if len(hits) > 1:
        raise Fail("уточни номер: %s" % "; ".join(_order_text(ctx, q) for q in hits[:5]))
    o = hits[0]
    myname = ctx.name(ctx.id)
    mine = (o.get("for") == ctx.id) if o["src"] == "want" else myname in (o.get("by"), o.get("for"))
    if ctx.id != cid and not mine:
        raise Fail("порядок чужих заказов решает %s (кто делает заказы) — попроси его или того, чей заказ" % ctx.name(cid))
    wants = {"#%s" % w.get("id") for w in ctx.view.get("wants") or []}
    bills = {b.get("id") for b in st.get("bills") or []}
    pr = {k: v for k, v in (st.get("bills-prio") or {}).items() if k in wants or k in bills}
    pr[o["key"]] = prio
    st["bills-prio"] = pr
    _save_json(path, st)
    after = _queue(ctx, cid, st, family)
    place = next((i for i, q in enumerate(after, 1) if q["key"] == o["key"]), 0)
    o = dict(o, prio=prio)
    return "%s — теперь %s в очереди %s (из %d)" % (_order_text(ctx, o), "первый" if place == 1 else "%d-й" % place, craft,
                                                    len(after))


def _bill_add(ctx, family, o):
    """A bill as `routine make` writes it, into the crafter's routine.json (other keys kept): the panel's routine takes
    it in Routine.take_outside. Returns (bill, crafter id)."""
    import routine
    import smithwork
    cid = _crafter(ctx)
    myname = ctx.name(ctx.id)
    ware = o["ware"]
    if ware is None:
        names = [routine.WARE_RU[k] for k in routine.WARES if (k in smithwork.PRODUCTS) == (family == "forge")]
        raise Fail("что сделать? %s" % ", ".join(names))
    n = o["n"] if o["n"] is not None else routine.WARES[ware][3]
    if n < 1 or n > MAX_N.get(ware, 16):
        raise Fail("%s: за один заказ от 1 до %d" % (routine.WARE_RU[ware], MAX_N.get(ware, 16)))
    who, place = o["who"], o["place"]
    if place == "doors" and ware not in DOOR_WARES:
        raise Fail("к дверям ставят только цветочные горшки и кашпо")
    if who and place:
        raise Fail("или для=Имя, или %s — одно из двух" % ("двери" if place == "doors" else "склад"))
    if who == "self":
        who = None if ctx.id == cid else myname           # the crafter's own pieces go to the store
    elif who:
        who = _person(who, ctx)
        if who == ctx.name(cid):
            who = None                                     # (the crafter does not hand things to himself)
    elif place is None and ctx.id != cid:
        who = myname                                       # a neighbour orders for itself
    b = {"ware": ware, "n": n, "t": round(time.time()), "by": myname, "why": o["why"]}
    if o.get("prio") not in (None, 3):
        b["prio"] = o["prio"]                              # (its place in the queue: routine.ware_orders)
    if who:
        b["for"] = who
    if place == "doors":
        cells = routine.door_cells(ctx)
        if not cells:
            raise Fail("у домов не нашёл дверей в чертежах — ставить некуда")
        b["to"] = "doors"
        b["n"] = max(n, len(cells))
    path = _rfile(cid)
    st = read_json(path, {})
    used = {x.get("id") for x in st.get("bills") or []} | set(st.get("bills-done") or []) | set(st.get("bills-cancel") or [])
    k = int(time.time() * 10 % 10 ** 7)
    while "b%d" % k in used:
        k = (k + 1) % 10 ** 7
    b = dict({"id": "b%d" % k}, **b)
    st.setdefault("bills", []).append(b)
    _save_json(path, st)
    return b, cid


def _bill_cancel(ctx, family, words):
    """A bill taken off as `routine unmake` does it: out of bills, its id into bills-cancel."""
    import smithwork
    cid = _crafter(ctx)
    path = _rfile(cid)
    st = read_json(path, {})
    mine = [b for b in st.get("bills") or [] if (b.get("ware") in smithwork.PRODUCTS) == (family == "forge")]
    if not mine:
        raise Fail("открытых заказов %s нет" % ("кузнецу" if family == "forge" else "гончару"))
    ids = [_low(w) for w in words if re.fullmatch(r"b\d+", _low(w))]
    if ids:
        hits = [b for b in mine if b["id"] in ids]
    else:
        o = _order_words(words, {}, family)
        hits = [b for b in mine if (o["ware"] is None or b["ware"] == o["ware"])
                and (not o["who"] or o["who"] == "self" or _named(o["who"], b.get("for") or ""))]
    if not hits:
        raise Fail("нет такого заказа; открытые: %s" % "; ".join(_bill_text(b) for b in mine))
    if len(hits) > 1:
        raise Fail("уточни номер: %s" % "; ".join(_bill_text(b) for b in hits))
    b = hits[0]
    myname = ctx.name(ctx.id)
    if ctx.id != cid and myname not in (b.get("by"), b.get("for")):
        raise Fail("заказ %s делал не ты — попроси того, кто его делает (%s), или того, кто заказал (%s)" % (b["id"], ctx.name(cid), b.get("by")))
    st["bills"] = [x for x in st.get("bills") or [] if x["id"] != b["id"]]
    st["bills-cancel"] = ((st.get("bills-cancel") or []) + [b["id"]])[-30:]
    _save_json(path, st)
    active = ((st.get("flags") or {}).get("smith-active") or {}).get("ware")
    tail = "; начатое изделие докуют" if family == "forge" and active == b["ware"] else ""
    return "заказ снят: %s%s" % (_bill_text(b), tail)


def _bag_hidden(ctx, cid):
    """Words for a resident (storeknow.words) about another's bag: not seen (the owner's decision 23.11)."""
    import routine
    seen = routine.stocks_knower(ctx.data)
    return bool(seen) and str(cid) != str(seen[1])


def _smithy(ctx, cid, st):
    """The smithy as the crafter's routine sees it: (what is there, what the next piece waits for or None)."""
    import routine
    import smithwork
    body = ctx.body(cid)
    hidden = _bag_hidden(ctx, cid)

    def station(key, rx, word):
        if smithwork.station(ctx.done(key)):
            return "%s: стоит" % word
        if hidden:
            return "%s: не стоит" % word
        return "%s: %s" % (word, "в сумке" if body and ctx.count(rx, cid) else "нет")
    things = [station("forge", r"^forge$", "горн"), station("anvil", r"^anvil-", "наковальня")]
    ingots = ctx.count(r"^ingot-copper$", cid)
    if body and hidden:
        things.append("что у %s в сумке — не видно" % ctx.name(cid))
        body = None                 # (nor what the next piece waits for from the bag)
    elif body:
        things.append("молот: %s, клещи: %s" % ("есть" if ctx.has("hammer", cid) else "нет",
                                                 "есть" if ctx.count(r"^tongs", cid) else "нет"))
        things.append("слитков меди %d, самородков %d, угля %d" % (
            ingots, ctx.count(r"^nugget-nativecopper$", cid), ctx.count(r"^charcoal$", cid)))
    elif not hidden:
        things.append("%s сейчас не в мире — сумки не видно" % ctx.name(cid))
    wait = None
    if not (smithwork.station(ctx.done("forge")) and smithwork.station(ctx.done("anvil"))):
        p = routine.smithy_project(ctx)
        if not p:
            wait = "кузню — её ещё не заказали плотнику"
        elif p.get("state") != "done":
            wait = "кузню (заказ %s: %s)" % (p["id"], village.PROJECT_RU.get(p.get("state"), p.get("state")))
        else:
            wait = "горн и наковальню в кузне — %s поставит сам" % ctx.name(cid)
    elif body and not ctx.has("hammer", cid):
        wait = "медный молот"
    elif body and ingots < 1:
        wait = "медный слиток — отольёт сам (20 самородков, 12 угля, тигель, форма для слитков)"
    return things, wait


PRIO_KEYS = ("prio", "приоритет", "очередь")


def _queue_word(ctx, family, words, kv):
    """`первым <номер>` or `<номер> prio=N`: an open order put in its place (the answer), else None — a new order."""
    prio = next((_prio(kv[k]) for k in PRIO_KEYS if kv.get(k) not in (None, "")), None)
    if words and _low(words[0]) in FIRST_WORDS:
        return _bill_prio(ctx, family, words[1:], 1 if prio is None else prio)
    if prio is not None and words and all(re.fullmatch(r"b\d+|#?\d+", _low(w)) for w in words):
        return _bill_prio(ctx, family, words, prio)
    return None


@handle("forge", "[пила|долото|гвозди|пластина] [N] [для=Имя|склад] ['зачем'] [prio=1..5] | первым <номер> | снять <номер>",
        "заказ кузнецу деревни, его место в очереди; без слов — кузня: что есть, чего ждёт работа, заказы",
        who="village", aliases=("ковка",), help="""
Заказ кузнецу деревни (кто — в ответе на заказ): пила, долото, гвозди и скобы (по 4), медная пластина. Кузнец сам отливает слитки и
куёт, когда в кузне стоят горн и наковальня, потом отдаёт тому, для кого заказ, или кладёт на склад.
  forge                              кузня: что есть, чего ждёт работа, открытые заказы (по очереди)
  forge пила                         заказ (без «для» — на склад)
  forge пила для=<Имя> 'для досок'   для соседа (имя в любом падеже), зачем — в кавычках
  forge гвозди 8 склад prio=1        на склад деревни, первым в очереди (1 — первым … 5 — последним, обычно 3)
  forge первым b7135873              этот заказ вперёд (свой; кузнец — любой); forge b7135873 prio=4 — подождёт
  forge снять b7135873               снять свой заказ (кузнец снимает любой); начатое изделие докуют
То же, что `routine make|bills|unmake`, но слова любые («пилу», «соседу по имени») и имя проверяется.""")
def forge(words, kv):
    import routine
    import smithwork
    ctx = _ctx(me()["id"])
    if words and _low(words[0]) in CANCEL:
        return _bill_cancel(ctx, "forge", words[1:])
    placed = _queue_word(ctx, "forge", words, kv)
    if placed:
        return placed
    cid = _crafter(ctx)
    if not words and not kv:
        st = read_json(_rfile(cid), {})
        things, wait = _smithy(ctx, cid, st)
        bills = [b for b in _queue(ctx, cid, st, "forge") if b["src"] == "bill"]
        active = ((st.get("flags") or {}).get("smith-active") or {}).get("ware")
        return "Кузня (%s): %s. Заказы: %s%s.%s" % (
            ctx.name(cid), ", ".join(things), "; ".join(_bill_text(b) for b in bills) or "нет",
            "; куётся: %s" % routine.WARE_RU.get(active, active) if active else "",
            " Ждёт: %s." % wait if wait else (" Куёт по очереди." if bills else ""))
    o = _order_words(words, kv, "forge", _bot_names(ctx))
    o["prio"] = next((_prio(kv[k]) for k in PRIO_KEYS if kv.get(k) not in (None, "")), None)
    b, cid = _bill_add(ctx, "forge", o)
    _things, wait = _smithy(ctx, cid, read_json(_rfile(cid), {}))
    return "заказ — делает %s: %s — %s" % (
        ctx.name(cid), _bill_text(b), ("выкует, когда будут %s" % wait) if wait else "выкует по очереди и отдаст")


def _kilns(ctx, cid, st):
    """The kilns burning and the raw pieces the crafter carries: one text."""
    import routine
    import smithwork
    now = time.time()
    lit = []
    for k in (st.get("flags") or {}).get("kilns") or []:
        what = ", ".join("%s %d" % (routine.WARE_RU.get(w, w), n) for w, n in (k.get("wares") or {}).items())
        if k.get("vessel"):
            what = ", ".join(x for x in ("кувшин-хранилище", what) if x)
        left = (k.get("ready") or (k.get("t") or now) + 1500) - now
        lit.append("%s — %s" % (what or "что-то", "готово, ждёт выгрузки" if left <= 0 else "ещё ~%d мин" % math.ceil(left / 60)))
    text = "Печи: %s" % ("%d горит (%s)" % (len(lit), "; ".join(lit)) if lit else "не горят")
    if not ctx.body(cid):
        return text + "; %s сейчас не в мире — сырого в сумке не видно" % ctx.name(cid)
    if _bag_hidden(ctx, cid):
        return text + "; что у гончара (%s) в сумке — не видно" % ctx.name(cid)
    raw = []
    for key, (_fired, raw_rx, *_x) in routine.WARES.items():
        n = ctx.count(raw_rx, cid) if key not in smithwork.PRODUCTS else 0
        if n:
            raw.append("%s %d" % (routine.WARE_RU.get(key, key), n))
    vessels = ctx.count(r"^storagevessel-.*-raw", cid)
    if vessels:
        raw.append("кувшин-хранилище %d" % vessels)
    return text + "; сырое у гончара (%s): %s" % (ctx.name(cid), ", ".join(raw) or "нет")


def _pottery_orders(ctx, cid, st):
    """The open orders of clay wares (neighbours' wants first, then bills), each kind with how far it got."""
    import routine
    import smithwork
    view = _View(st)
    cctx = ctx if ctx.id == cid else _ctx(cid)
    groups = {}
    for o in routine.ware_orders(cctx, view):
        if o["ware"] in smithwork.PRODUCTS:
            continue
        g = groups.setdefault(o["ware"], {"n": 0, "refs": []})
        g["n"] += int(o["n"])
        f = o.get("for")
        whom = ctx.name(f) if isinstance(f, int) else (f or ("двери" if o.get("to") == "doors" else "склад"))
        p = o.get("prio")
        g["refs"].append("%s %s%s" % (whom, "#%s" % o["id"] if o.get("src") == "want" else o["id"],
                                      "" if p in (None, 3) else " первым" if p == 1 else " приоритет %s" % p))
    out = []
    for key, g in groups.items():
        fired, raw = routine.WARES[key][0], routine.WARES[key][1]
        if _bag_hidden(ctx, cid):        # (another's bag: how many it carries is not seen — the kilns are)
            out.append("%s %d (%s) — в печи %d" % (routine.WARE_RU.get(key, key), g["n"], ", ".join(g["refs"]),
                                                   routine.in_kilns(view, key)))
            continue
        out.append("%s %d (%s) — обожжено %d, сырых %d, в печи %d" % (
            routine.WARE_RU.get(key, key), g["n"], ", ".join(g["refs"]), cctx.count(fired, cid), cctx.count(raw, cid),
            routine.in_kilns(view, key)))
    return out


@handle("pottery", "[черепица|миски|крынки|горшок|кашпо|…] [N] [для=Имя|склад|двери] ['зачем'] [prio=1..5] | первым <номер> | "
        "снять <номер>", "заказ гончару деревни, его место в очереди; без слов — печи, сырое и заказы",
        who="village", aliases=("гончар", "обжиг"), help="""
Заказ гончару деревни (кто — в ответе на заказ): черепица (по 12), кирпич (по 4), миски (по 4), крынки (по 4), горшок-котелок,
кувшинчик, кашпо, цветочный горшок, лейка. Гончар лепит из глины склада, обжигает в ямных печах на площадке обжига
(до 3 печей сразу) и отдаёт тому, для кого заказ, ставит у дверей или несёт на склад.
  pottery                                    печи: что горит и когда готово; сырое у гончара; заказы и сколько готово
  pottery миски 4                            заказ (без «для» — на склад)
  pottery черепица 24 для=<Имя> 'крыша кузни' prio=1     первым в очереди (1 — первым … 5 — последним, обычно 3)
  pottery цветочные горшки двери             по горшку у двери каждого дома (и кашпо)
  pottery первым b7116082                    этот заказ вперёд (свой; гончар — любой); просьба с доски — первым #12
  pottery b7116082 prio=4                    подождёт за другими
  pottery снять b7116082                     снять свой заказ (гончар снимает любой)
Очередь: по приоритету; при равном — сначала просьбы соседей на доске, потом заказы по порядку.
То же, что `routine make|bills|unmake`, но слова любые («миски», «соседу по имени») и имя проверяется.""")
def pottery(words, kv):
    ctx = _ctx(me()["id"])
    if words and _low(words[0]) in CANCEL:
        return _bill_cancel(ctx, "pottery", words[1:])
    placed = _queue_word(ctx, "pottery", words, kv)
    if placed:
        return placed
    cid = _crafter(ctx)
    st = read_json(_rfile(cid), {})
    if not words and not kv:
        orders = _pottery_orders(ctx, cid, st)
        more = " и ещё %d" % (len(orders) - 4) if len(orders) > 4 else ""
        return "%s.\nЗаказы на глину: %s%s." % (_kilns(ctx, cid, st), "; ".join(orders[:4]) or "нет", more)
    o = _order_words(words, kv, "pottery", _bot_names(ctx))
    o["prio"] = next((_prio(kv[k]) for k in PRIO_KEYS if kv.get(k) not in (None, "")), None)
    b, cid = _bill_add(ctx, "pottery", o)
    queue = _queue(ctx, cid, read_json(_rfile(cid), {}) or {}, "pottery")
    ahead = next((i for i, q in enumerate(queue) if q["key"] == b["id"]), len(queue))
    return "заказ — делает %s: %s — слепит, обожжёт и %s%s" % (
        ctx.name(cid), _bill_text(b), "отдаст" if b.get("for") else "поставит у дверей" if b.get("to") else "отнесёт на склад",
        "; перед ним в очереди: %d" % ahead if ahead else "")


# ---- hearth: the fire the crafter smelts copper on ----

FIRE_WORDS = ("костёр", "костер", "костра", "костру", "костром", "кострище", "очаг", "огонь", "fire", "campfire", "лавки")
CENTER_WORDS = ("центр", "центра", "центру", "площадь", "площади", "center")
HEARTH_FAR = 100            # a smelting fire this far from the village's centre at most (the smithy's ring is 40–66 m)
SMELT_JOBS = ("smelt-", "smith-cast", "smith-recover", "casts-")
FIND_FIRE = re.compile(r"^\s*(-?\d+) (-?\d+) (-?\d+) (?:game:)?(firepit\S*)")


def _ask(order, timeout=15):
    """One quick question to the mod for this bot (inspect, find): (state, text); asked again while the place loads."""
    import macros
    st, msg = None, ""
    for _ in range(2):
        st, msg = macros.ask(dict(order), timeout)
        if st == "failed" and "not loaded" in (msg or ""):
            time.sleep(3)
            continue
        break
    return st, msg or ""


def _look(cell):
    """The block in a cell as the mod sees it (inspect): (code, the rest of its line); Fail when it does not answer."""
    st, msg = _ask({"do": "inspect", "pos": [int(v) for v in cell]})
    if st not in ("ok", "done"):
        raise Fail("осмотр не вышел: %s" % ((msg or "мир не ответил — сервер выключен?")[:120]))
    m = re.search(r"(?m)^%d %d %d: (\S+)(.*)$" % tuple(int(v) for v in cell), msg)
    if not m:
        raise Fail("осмотр не показал клетку %d %d %d" % tuple(cell))
    return m.group(1).removeprefix("game:"), m.group(2)


def _is_fire(code):
    return code.startswith("firepit") and not code.startswith("firepit-construct")


def _fire_near(spot, r=8):
    """The firepit by a place (the mod's find): its cell, the one at the very column first, else the nearest."""
    st, msg = _ask({"do": "find", "what": "firepit", "r": r, "x": int(spot[0]), "z": int(spot[-1])})
    if st not in ("ok", "done"):
        raise Fail("костёр не найти: %s" % ((msg or "мир не ответил — сервер выключен?")[:120]))
    pits = []
    for line in msg.splitlines():
        m = FIND_FIRE.match(line)
        if m and _is_fire(m.group(4)):
            pits.append([int(m.group(1)), int(m.group(2)), int(m.group(3))])
    if not pits:
        raise Fail("у %d,%d костра нет (в %d м)" % (int(spot[0]), int(spot[-1]), r))
    exact = [p for p in pits if p[0] == int(spot[0]) and p[2] == int(spot[-1])]
    return (exact or sorted(pits, key=lambda p: math.hypot(p[0] - spot[0], p[2] - spot[-1])))[0]


def _hearth_cell(ctx, words, kv):
    """The cell the words name: x,y,z (exactly), x,z (the fire in that column), костёр (the village's), центр."""
    at = kv.get("at") or kv.get("pos")
    if isinstance(at, list):
        words = [",".join(str(v) for v in at)]
    w = _low(" ".join(str(x) for x in words)).replace(" ", "")
    m = re.fullmatch(r"(-?\d+),(-?\d+),(-?\d+)", w)
    if m:
        return [int(v) for v in m.groups()], "точка"
    m = re.fullmatch(r"(-?\d+),(-?\d+)", w)
    if m:
        return _fire_near([int(m.group(1)), int(m.group(2))], 2), "у %s,%s" % m.groups()
    if any(w.startswith(f) for f in FIRE_WORDS):
        fire = ctx.done("campfire")
        if not isinstance(fire, list) or len(fire) < 2:
            raise Fail("костра деревни на доске нет — назови точку x,y,z")
        return _fire_near(fire), "костёр деревни"
    if any(w.startswith(c) for c in CENTER_WORDS):
        if not ctx.center():
            raise Fail("у тебя нет деревни — центра нет")
        return _fire_near(ctx.center()), "у центра"
    raise Fail("какой костёр? hearth x,y,z | hearth костёр (деревни) | hearth центр")


def _hearth_line(ctx, st):
    flags = st.get("flags") or {}
    fire = flags.get("forge-fire")
    act = flags.get("smelt-active")
    batch = ""
    if isinstance(act, dict) and act.get("fire"):
        batch = "; партия «%s» плавится на %s" % (act.get("ru") or act.get("key"), " ".join(map(str, act["fire"])))
    if not isinstance(fire, list) or len(fire) != 3:
        return "костёр для плавки не выбран — распорядок сам найдёт костёр деревни, когда будет что плавить%s" % batch
    chosen = (st.get("forge-fire-set") or {}).get("fire") == fire
    return "плавлю на костре %s (%s)%s%s" % (" ".join(map(str, fire)), _where(ctx.center(), fire) or "?",
                                             ", выбран словом" if chosen else ", нашёл распорядок", batch)


@handle("hearth", "[x,y,z | костёр | центр]",
        "на каком костре плавить медь (формы — рядом); без слов — какой сейчас",
        who="all", aliases=("очаг",), help="""
Костёр, на котором твой распорядок плавит медь: инструменты, наковальню, кузнечные слитки. Новые литейные формы
он ставит в 2–3 блоках от этого костра (поставленные остаются, где стоят).
  hearth                 какой костёр сейчас и идёт ли партия
  hearth костёр          костёр деревни (с доски)
  hearth центр           костёр у центра деревни
  hearth 505491,117,507972   точная клетка костра; hearth 505491,507972 — костёр в этом столбце
Костёр проверяется в мире (осмотр): кострище, а не заготовка, не дальше 100 м от центра. Пока идёт плавка или на
прежнем костре стоит тигель — не меняется: сначала доплавь там.""")
def hearth(words, kv):
    ctx = _ctx(me()["id"])
    if ctx.vid is None:
        raise Fail("медь плавят в деревне, а ты живёшь не в деревне")
    path = _rfile(ctx.id)
    st = read_json(path, {}) or {}
    if not words and not kv:
        return _hearth_line(ctx, st)
    cell, how = _hearth_cell(ctx, words, kv)
    code, _rest = _look(cell)
    if not _is_fire(code):
        raise Fail("в %d %d %d не кострище, а %s" % (cell[0], cell[1], cell[2], code))
    c = ctx.center()
    if c and math.hypot(cell[0] - c[0], cell[2] - c[-1]) > HEARTH_FAR:
        raise Fail("костёр дальше %d м от центра деревни — для плавки далеко" % HEARTH_FAR)
    flags = st.setdefault("flags", {})
    old = flags.get("forge-fire")
    if old == cell:
        return "и так плавлю здесь: " + _hearth_line(ctx, st)
    job = st.get("job") or {}
    if str(job.get("key") or "").startswith(SMELT_JOBS) and time.time() - float(job.get("at") or 0) < 1800:
        raise Fail("идёт плавка («%s») — костёр меняют после неё" % job.get("label"))
    if isinstance(old, list) and len(old) == 3:
        try:
            old_code, old_rest = _look(old)
        except Fail:
            old_code, old_rest = "", ""
        if _is_fire(old_code) and "crucible" in old_rest:
            raise Fail("на прежнем костре %s стоит тигель — сначала доплавь там (или забери тигель)" % " ".join(map(str, old)))
    flags["forge-fire"] = list(cell)
    act = flags.get("smelt-active")
    moved = isinstance(act, dict) and act.get("phase") == "smelt"
    if moved:
        flags["smelt-active"] = dict(act, fire=list(cell))
    # (Routine.take_outside takes forge-fire-set in once: the panel's routine keeps its flags in memory.)
    st["forge-fire-set"] = {"fire": list(cell), "at": time.time_ns(), "by": ctx.name(ctx.id), "how": how}
    _save_json(path, st)
    return "плавить буду на костре %d %d %d (%s)%s" % (
        cell[0], cell[1], cell[2], _where(c, cell) or how,
        "; начатая партия «%s» — тоже здесь" % (act.get("ru") or act.get("key")) if moved else "")


# ---- vessels: where the next storage vessel goes ----

VESSEL_CELLAR = ("погреб", "cellar", "подпол")
VESSEL_STORE = ("склад", "store", "у склада")
VESSEL_DEFAULT = ("обычно", "как", "сам", "сама", "сами", "auto", "default", "сброс", "снять", "отмена")


def _vessels_line(ctx, cid, cfg):
    import routine
    cctx = ctx if ctx.id == cid else _ctx(cid)
    stores = cctx.view.get("stores") or []
    by_store = [s for s in stores if (s.get("kind") or "") == "storagevessel" and not s.get("cellar")]
    in_cellar = [s for s in stores if s.get("cellar")]
    cel = cctx.done("cellar")
    import cellartree
    corners = len(cellartree.room_cells(cel)) if isinstance(cel, dict) else 0     # (the corners and the two side middles)
    opened = isinstance(cel, dict) and (cel.get("state") == "vessels" or bool(cel.get("rock") and cel.get("state") == "sealed"
                                                                             and cel.get("seal")))
    st = read_json(_rfile(cid), {}) or {}
    raw = cctx.count(r"^storagevessel-.*-raw", cid) if cctx.body(cid) else 0
    burning = sum(1 for k in (st.get("flags") or {}).get("kilns") or [] if k.get("vessel"))
    to = cfg.get("to")
    room = corners if to == "cellar" else 2
    if to in (None, "cellar") and opened and len(in_cellar) < min(room, corners):
        nxt = "в погреб"
    elif len(by_store) >= routine.VESSELS:
        nxt = "никуда: у складов уже %d — больше гончар не лепит" % len(by_store)
    else:
        s = next((s for s in stores if type(to) is int and s.get("id") == to), None)
        nxt = "к складу %s" % s["id"] if s else "к первому складу"
    word = {None: "как заведено (два в погреб, остальные к складу)", "cellar": "в погреб", "store": "к складу"}.get(
        to, "к складу %s" % to)
    return "Кувшины: у складов %d, в погребе %d%s; в работе: сырых %d, в печи %d. Решено: %s; следующий — %s." % (
        len(by_store), len(in_cellar), " из %d мест" % corners if corners else " (погреба нет)", raw, burning, word, nxt)


@handle("vessels", "[погреб | склад [N] | обычно]",
        "куда гончар ставит новые кувшины-хранилища: в погреб или к складу; без слов — где они и куда следующий",
        who="all", aliases=("кувшины",), help="""
Кувшины-хранилища лепит и обжигает гончар деревни; куда ставить готовый — решаете вы (гончар или тот, кто ведёт двор).
  vessels               сколько у складов и в погребе, сколько в работе, куда пойдёт следующий
  vessels погреб        в погреб, пока там есть свободный угол (потом — к складу)
  vessels склад         к первому складу деревни;   vessels склад 7 — к складу 7 (номер — village)
  vessels обычно        как заведено: два в погреб, остальные к первому складу
Всего у складов держат до 4 кувшинов; в погреб — сколько в нём углов.""")
def vessels(words, kv):
    ctx = _ctx(me()["id"])
    if ctx.vid is None:
        raise Fail("кувшины ставит гончар деревни, а ты живёшь не в деревне")
    cid = _crafter(ctx)
    path = os.path.join(data(), "claudebots", str(cid), "brain", "vessels.json")
    cfg = read_json(path, {}) or {}
    if not words and not kv:
        return _vessels_line(ctx, cid, cfg)
    toks = [t for t in (_low(w) for w in words) if t not in ("в", "во", "к", "ко", "у", "на", "ставить", "ставь")] or [""]
    num = next((int(t) for t in toks[1:] if t.isdigit()), None)
    if kv.get("n") is not None or kv.get("id") is not None:
        num = _prio_num(kv.get("n", kv.get("id")))
    if any(toks[0].startswith(x) for x in VESSEL_CELLAR):
        cel = ctx.done("cellar")
        to = "cellar"
        tail = "" if isinstance(cel, dict) and cel.get("inside") else " (погреба пока нет — до тех пор к складу)"
    elif any(toks[0].startswith(x) for x in VESSEL_STORE):
        to, tail = "store", ""
        if num is not None:
            s = next((s for s in ctx.view.get("stores") or [] if s.get("id") == num and s.get("pos")), None)
            if s is None:
                raise Fail("склада %d на доске нет (склады — village)" % num)
            if s.get("cellar"):
                raise Fail("склад %d — в погребе: скажи vessels погреб" % num)
            to = num
    elif toks[0] in VESSEL_DEFAULT:
        to, tail = None, ""
    else:
        raise Fail("куда? vessels погреб | vessels склад [N] | vessels обычно")
    if to is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        _save_json(path, {"to": to, "at": round(time.time()), "by": ctx.name(ctx.id)})
    return _vessels_line(ctx, cid, {} if to is None else {"to": to}) + tail


def _prio_num(v):
    try:
        return int(str(v).strip())
    except ValueError:
        raise Fail("номер склада — число")


# ---- paths: the plaza's paths of the common work ----

def _path_rows(ctx):
    """The paths routine.common lays: one for every resident's hut and every finished building with a way in, with
    done (the board), short (a resident's routine waits for soil for it) and aside (its next try, the latest)."""
    import routine
    rows = []
    for rid in ctx.residents():
        if ctx.home(rid):
            rows.append({"key": str(rid), "title": "к дому %s" % _gen(ctx.name(rid)), "name": ctx.name(rid), "entry": True})
    for p in ctx.view.get("projects") or []:
        if p.get("kind") == "takedown" or p.get("state") != "done" or not p.get("plan"):
            continue
        plan = read_json(os.path.join(ctx.data, "claudebots", str(p.get("builder") or ctx.id), "plans", p["plan"] + ".json"), {})
        door = plandoor.plan_door(plan) or routine.front_door(plan)
        rows.append({"key": "p%d" % p["id"], "title": "к «%s» (p%d)" % (p.get("title") or p.get("kind"), p["id"]),
                     "pid": p["id"], "words": p.get("title") or "", "entry": bool(door.get("stand"))})
    states = [read_json(_rfile(rid), {}) for rid in ctx.residents()]
    for row in rows:
        row["done"] = ctx.done("path-" + row["key"])
        row["short"] = any((s.get("flags") or {}).get("path-short-" + row["key"]) for s in states)
        row["aside"] = max([(s.get("aside") or {}).get("path-" + row["key"], 0) for s in states] + [0])
    return rows


def _path_find(rows, words):
    """The path a word names (a resident's name in any case, a building's title or its number p129): (row, word)."""
    for w in words:
        t = _low(w)
        m = re.fullmatch(r"p?(\d+)", t)
        if m:
            hits = [r for r in rows if r.get("pid") == int(m.group(1))]
        else:
            hits = [r for r in rows if r.get("name") and _named(t, r["name"])]
            if not hits and len(t) >= 4:
                stem = t[:max(4, len(t) - 2)]
                hits = [r for r in rows if r.get("pid") and any(x.startswith(stem) for x in re.findall(r"[а-яa-z]+", _low(r["words"])))]
        if len(hits) > 1:
            raise Fail("уточни: %s" % ", ".join(r["title"] for r in hits))
        if hits:
            return hits[0], w
    raise Fail("к чему дорожка? имя жителя (его дом), название постройки или её номер: %s" % ", ".join(r["title"] for r in rows))


@handle("paths", "[готова|заново <к чему> 'почему']",
        "дорожки от площади к домам и постройкам: какие готовы; принять проложенную игроком или проложить заново",
        who="village", aliases=("дорожки",), help="""
Дорожки от площади к домам и к готовым постройкам кладут все жители в общих делах (утоптанная земля или камень).
  paths                                         какие готовы, какие нет и почему
  paths готова огород 'игрок проложил свою'     считать проложенной: больше её не класть и почву под неё не держать
  paths заново <Имя> 'дорожку разрыли'          проложить снова (когда до неё дойдут общие дела)
К чему — имя жителя (его дом), название постройки или её номер (p129). Почему — в кавычках.""")
def paths(words, kv):
    ctx = _ctx(me()["id"])
    if ctx.vid is None:
        raise Fail("живу не в деревне: дорожек от площади нет")
    rows = _path_rows(ctx)
    if not words:
        laid = [r for r in rows if r["entry"]]
        todo = [r for r in laid if not r["done"]]
        line = "Дорожки от площади: готовы %d из %d" % (len(laid) - len(todo), len(laid))
        now = time.time()
        parts = []
        for r in todo[:4]:
            why = ("не хватило утоптанной земли (ждёт 6 почвы)" if r["short"] else
                   "отложена ещё ~%d мин" % math.ceil((r["aside"] - now) / 60) if r["aside"] > now else "в очереди общих дел")
            parts.append("%s — %s" % (r["title"], why))
        return line + ("; не готовы: " + "; ".join(parts) if parts else "") + "."
    verb = _low(words[0])
    accept = verb in ("готова", "готово", "готов", "проложена", "принять", "прими", "done")
    again = verb in ("заново", "снова", "переложить", "again", "redo")
    if not accept and not again:
        raise Fail("paths готова <к чему> 'почему' или paths заново <к чему>")
    rest = [w for w in words[1:] if _low(w) not in ("к", "ко", "до", "дом", "дому", "дорожка", "дорожку", "хижина", "хижине")]
    one = [w for w in rest if " " not in str(w).strip()]
    row, used = _path_find(rows, one)
    why = " ".join(str(w).strip() for w in rest if w is not used) or str(kv.get("почему") or kv.get("why") or "")
    myname = ctx.name(ctx.id)
    if not row["entry"]:
        raise Fail("дорожку %s и так не кладут: в чертеже нет входа" % row["title"])
    if accept:
        if row["done"]:
            return "дорожка %s уже готова" % row["title"]
        if not why:
            raise Fail("скажи почему, в кавычках: paths готова %s 'игрок проложил свою'" % used)
        rec = {"kind": "accepted", "at": round(time.time()), "by": myname, "note": why[:160]}
        village.set_done(data(), ctx.vid, "path-" + row["key"], rec, myname,
                         "дорожка %s считается готовой: %s" % (row["title"], why[:120]))
        return "записал: дорожка %s готова (%s) — общие дела её больше не кладут, почву под неё не держат" % (
            row["title"], why[:80])
    if not row["done"]:
        return "дорожка %s и так не готова — её проложат в общих делах" % row["title"]
    village.set_done(data(), ctx.vid, "path-" + row["key"], None, myname,
                     "дорожку %s проложат заново%s" % (row["title"], ": " + why[:120] if why else ""))
    return "дорожку %s проложат заново — кто-то из жителей в общих делах, когда дойдёт черёд" % row["title"]


# ---- the think tree's checks of the crafts (thinktree.py): read only, every half minute, no model ----

def _vjson(view, *parts):
    """A file of the bot's data folder as the check's view sees it ({} when missing)."""
    return ctl.read_json(os.path.join(view.data, "claudebots", *[str(p) for p in parts])) or {}


def _vbag(view, bid):
    """{code: n} of another bot's bag, from its state."""
    out = {}
    for i in ((view.state(bid).get("bot") or {}).get("bag") or []):
        if isinstance(i, dict) and i.get("code"):
            out[i["code"]] = out.get(i["code"], 0) + int(i.get("n", 1))
    return out


def _matches(item, code):
    """A want's item (a code or its beginning: charcoal, clay, stone-) and a code of a thing."""
    return code == item or code.startswith(item if item.endswith("-") else item + "-")


def _stored(view, item):
    """How many of it the mod's census of the stores saw in the bot's village (claudebots/stores.json)."""
    import stocks                   # (through stocks: inside words it is what the resident knows — storeknow.py)
    census = stocks.census(view.data) or {}
    key = "village-%s" % (view.village or {}).get("id")
    return sum(n for area in census.get("areas") or [] if area.get("key") == key
               for s in area.get("stores") or [] for code, n in (s.get("items") or {}).items() if _matches(item, code))


def _neighbours(view):
    """{bot id: member} of the residents of the bot's village but itself."""
    vid = (view.village or {}).get("id")
    return {int(k): m for k, m in (view.board.get("members") or {}).items()      # (bots: players' keys are "p:Name")
            if str(k).isdigit() and m.get("village") == vid and vid is not None and int(k) != view.bot}


def _online(view):
    return [p.get("name") for p in view.state().get("players") or [] if p.get("name")]


@check("prospect-result", "Разведка породы кончилась", who=CRAFTER, cooldown=60, prio=5)
def c_prospect_result(view):
    """The crafter's scouting found a rock of its goal (the routine stops there and digs nothing) or went round all its
    places for nothing: the next step (look at the place, dig, another rock, a player's word) is the model's."""
    cfg = _vjson(view, view.bot, "brain", "prospect.json")
    if not cfg.get("on"):
        return None
    work = (_vjson(view, view.bot, "brain", "routine.json").get("flags") or {}).get("prospect") or {}
    if not work or work.get("request") != cfg.get("request"):
        return None
    center = (view.village or {}).get("center")
    if work.get("status") == "found" and work.get("found"):
        import prospectwork
        pos = work["found"].get("pos") or [0, 0, 0]
        if list(pos) in prospectwork.skipped(cfg):
            return None                     # turned down already: the routine searches on
        return Finding("нашёл %s; поиск стоит, сам распорядок не добывает" % _found_text(center, work["found"]),
                       key="%s:found:%s" % (cfg.get("request"), ",".join(str(v) for v in pos)),
                       options=["осмотреть место: scout %d,%d" % (pos[0], pos[-1]),
                                "не годится — искать дальше по маршруту: prospect дальше 'почему'",
                                "искать другие породы (маршрут с начала): prospect <порода,порода>",
                                "закончить поиск: prospect стоп"])
    if work.get("status") == "exhausted":
        players = _online(view)
        return Finding("обошёл все места до 330 м от центра — %s не нашёл" % _rocks_ru(cfg.get("rocks")),
                       key="%s:exhausted" % cfg.get("request"),
                       options=["искать другую породу: prospect <порода>"]
                       + (["спросить, где видел: tell player=%s '…'" % players[0]] if players else [])
                       + ["закончить поиск: prospect стоп"])
    return None


@check("craft-waits", "ремесло давно ждёт", who=CRAFTER, cooldown=120, prio=4)
def c_craft_waits(view):
    """The crafter's own want of something its work takes (charcoal for a smelt, firewood and dry grass for a kiln, rope
    for the tongs) open on the board for two hours: the neighbours' routines give only what they have spare, so whom to
    ask in person — or to get it oneself — is the model's choice."""
    v = view.village
    if not v:
        return None
    now = time.time()
    old = [w for w in v.get("wants") or [] if w.get("for") == view.bot and CRAFT_INPUTS.match(str(w.get("item") or ""))
           and now - float(w.get("at") or now) > WANT_WAIT]
    if not old:
        return None
    w = min(old, key=lambda w: float(w.get("at") or now))
    item, n, stem = str(w["item"]), int(w.get("n") or 1), str(w["item"]).split("-")[0]
    near = _neighbours(view)
    holders = sorted(((sum(c for code, c in _vbag(view, bid).items() if _matches(item, code)), view.entry(bid).get("name"))
                      for bid in near), reverse=True)
    holders = [(c, name) for c, name in holders if c > 0]
    import worklines
    makers = [view.entry(bid).get("name") for bid, m in near.items()
              if worklines.line_of(getattr(view, "data", None), bid, member=m) in PRODUCERS.get(stem, ())]
    stored = _stored(view, item)
    text = "просьба #%s «%s ×%d»%s висит %d ч, никто не дал%s%s" % (
        w.get("id"), item, n, " (%s)" % w["why"] if w.get("why") else "", (now - float(w["at"])) // 3600,
        "; делают: " + ", ".join(makers) if makers else "",        # (23.11: whose bag holds it is not seen)
        "; на складах деревни: %d" % stored if stored else "")
    whom = makers[0] if makers else None
    options = ["попросить лично: tell player=%s '…'" % whom] if whom else []
    if holders:
        options.append("спросить соседей вслух: say to=near 'у кого есть %s?'" % item.rstrip("-"))
    if stem in SELF_MADE:
        options.append("добыть самому: " + SELF_MADE[stem])
    if not options and _online(view):
        options.append("попросить игрока: tell player=%s '…'" % _online(view)[0])
    return Finding(text, key="%s:%s" % (w.get("id"), w.get("at")), options=options)


@check("smith-blocked", "Кузнечный заказ ждёт кузню", who=CRAFTER, cooldown=180, prio=4)
def c_smith_blocked(view):
    """A smithing bill three hours old while the smithy the carpenter builds is still not done (no forge and anvil in
    it): the routine only waits. Pushing the building on (its priority, a word to the builder, roof shingles the crafter
    can make) or taking the bill off is the model's choice."""
    import smithwork
    v = view.village
    if not v:
        return None
    done = v.get("done") or {}
    if smithwork.station(done.get("forge")) and smithwork.station(done.get("anvil")):
        return None
    p = next((p for p in v.get("projects") or [] if p.get("kind") == "smithy" and p.get("state") not in ("done", "dropped")), None)
    if p is None:
        return None             # (none yet: the routine orders it with the copper hammer; done: it sets the forge and anvil)
    now = time.time()
    bills = [b for b in _vjson(view, view.bot, "brain", "routine.json").get("bills") or []
             if b.get("ware") in smithwork.PRODUCTS and b.get("id") and now - float(b.get("t") or now) > SMITH_WAIT]
    if not bills:
        return None
    b = min(bills, key=lambda b: float(b.get("t") or now))
    import worklines
    builder = p.get("builder") or next((bid for bid, m in _neighbours(view).items()
                                        if worklines.line_of(getattr(view, "data", None), bid, member=m) == "C"), None)
    bname = view.entry(builder).get("name") if builder else None
    note = str(p.get("note") or "")
    options = ["поднять срочность кузни: village project prio %d 1" % p["id"]] if int(p.get("prio") or 3) > 1 else []
    if bname and int(builder) != view.bot:
        options.append("спросить строителя: tell player=%s '…'" % bname)
        if re.search(r"redclay|blueclay|shingle|черепиц", note):
            options.append("сделать черепицу на крышу: pottery черепица 12 для=%s" % bname)
    options.append("снять заказ: forge снять %s" % b["id"])
    return Finding("%s ждёт %d ч: кузня (заказ %d) — %s%s" % (
        _bill_text(b), (now - float(b["t"])) // 3600, p["id"], village.PROJECT_RU.get(p.get("state"), p.get("state")),
        "; " + note[:100] if note else ""), key="%s:%s:%s" % (b["id"], p["id"], p.get("state")), options=options)
