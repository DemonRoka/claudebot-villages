"""Глаза и уши души (docs/soul.md «Глаза и уши», §5; 20.10: «существо, что живёт внутри этого мира» — не
таблица координат, а то, что видно и слышно, словами).

scene_text(data, id) -> (text, items): что видно сейчас — время суток, погода и пора года, где я (у каких мест, под
крышей ли), заметное вокруг под номерами [1]..[n] с расстоянием и стороной света, люди по имени (что держат), соседи
(что делают), звери, вещи — по-русски, без кодов, координат и точных чисел. Номера сцены — в brain/scene.json, по ним
обёртка bot.py переводит `at=N` в место (resolve_at); `at=взгляд` — куда смотрит последний, кто к тебе обратился
(note_look кладёт это из события чата).

Впечатления: impressions_update (обёртка зовёт раз в несколько секунд) отмечает в brain/seen.json, что уже видено, и
новое заметное (торговец, руда, спелые кусты, грибы, звери, вещи на земле вдали от дома) копит в brain/impressions.json
словами с местом от названных мест; impressions_take отдаёт накопленное следующему ходу («по дороге ты видел»),
impressions_today — всё за игровой день для вечерних размышлений.

event_words(ev) — событие events.jsonl по-человечески (чат, итоги дел, notice §5, подарок, сделка, отношение, тело).

Тело пишет в state.json `senses{}` и `sight[]` (§5); пока их нет — сцена из players[], items[] и состояний соседей.
Оси игры: север — −Z, восток — +X.
"""
import fnmatch
import math
import os
import re
import threading
import time

import geom
import jsonio

HERE = os.path.dirname(os.path.abspath(__file__))
LANG_FILE = os.path.join(os.environ.get("APPDATA", ""), "Vintagestory", "assets", "game", "lang", "ru.json")
TEXT_MAX = 900              # the scene's text, chars
ITEMS_MAX = 9               # numbered things in a scene
NEAR_PLACE = 30             # a named place farther than this is not «where I am»
PENDING_MAX = 12            # impressions kept for the next turn
TODAY_MAX = 40              # impressions kept for the evening
NEW_PER_LOOK = 3            # new impressions from one look round
DPM = 9                     # days per month in this world (docs/game-facts.md)
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря")
DATE_RE = re.compile(r"(\d+)\s+([а-я]+)\s+(\d+)\s+года,\s*(\d+):(\d+)")

_LOCK = threading.RLock()       # brain files written from the turn's thread and the events' thread
_CACHE = {}                     # path -> (mtime, parsed) for the big shared files


# ---- files ----

def _read(path, default=None):
    return jsonio.read(path, default, retries=3, pause=0.05)    # 4 tries: the mod or a neighbour may be replacing it right now


def _cached(path, default=None):
    """A shared file read again only when it changed (village.json, buildings.json, zones, bots.json)."""
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return default
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    value = _read(path, default)
    _CACHE[path] = (stamp, value)
    return value


def _write(path, obj):
    try:
        jsonio.write(path, obj, retries=39)     # 40 tries of the replace: a reader holds it open for a moment (Windows)
    except PermissionError:
        pass                                    # (given up as before: the temp file is removed, no error)


def brain_path(data, bid, name):
    return os.path.join(data, "claudebots", str(bid), "brain", name)


def entries(data):
    return (_cached(os.path.join(data, "claudebots", "bots.json"), {}) or {}).get("bots") or []


def entry(data, bid):
    """The bot's record in bots.json (its files), or the default names."""
    for b in entries(data):
        if str(b.get("id")) == str(bid):
            return b
    return {"id": int(bid), "events": "claudebots/%s/events.jsonl" % bid, "state": "claudebots/%s/state.json" % bid}


def state(data, bid):
    st = _read(os.path.join(data, *entry(data, bid)["state"].split("/")), {}) or {}
    return clock_synced(data, st)


def clock_synced(data, st):
    """One game hour for every line of a turn (20.11 «Проба» e255: «темно, идём утром» and a minute later «полдень, светло» —
    the scene's time of day came from the body's last snapshot, its «до рассвета» clause from the admin bridge's calendar,
    and the night is sped up). The bridge's calendar, fresh, wins over the snapshot's `senses.hour`."""
    try:
        import waitnote
        c = waitnote.calendar(data)
    except Exception:      # noqa: BLE001
        c = None
    if c and isinstance(st, dict):
        st = dict(st, senses=dict(st.get("senses") or {}, hour=round(c[0], 2)))
    return st


def events_path(data, bid):
    return os.path.join(data, *entry(data, bid)["events"].split("/"))


def tail_lines(path, size=262144):
    """The last lines of a JSONL file, parsed (the first, maybe cut, line dropped)."""
    return jsonio.tail(path, size=size)


def board(data):
    return _cached(os.path.join(data, "claudebots", "village.json"), {}) or {}


def member(data, bid):
    return ((board(data).get("members") or {}).get(str(bid))) or {}


def home_centre(data, bid):
    """(centre [x, z], word for «от …»): the bot's village centre, or the base's spot."""
    b, m = board(data), member(data, bid)
    vid = m.get("village")
    v = next((v for v in b.get("villages") or [] if str(v.get("id")) == str(vid)), None) if vid is not None else None
    if v and v.get("center"):
        return [v["center"][0], v["center"][-1]], "деревни"
    spot = b.get("baseSpot")
    if spot:
        return [spot[0], spot[-1]], "базы"
    return None, None


def mind_state(data, bid):
    return _read(brain_path(data, bid, "mind.json"), {}) or {}


# ---- Russian names (never codes) ----

# Short everyday words for things a scene often has, before the game's own (often long) names.
OWN_WORDS = [
    # (16.11 «Проба» e171: `eat` of a pot's meal said «съедено: вещь» — the game names neither by its own words)
    (r"^bowl-[a-z]+-meal$", "миска с блюдом"), (r"^claypot-[a-z]+-cooked$", "котелок с блюдом"),
    (r"^humanoid-trader|^trader", "торговец"), (r"^fruittree-cutting", "черенок плодового дерева"),
    (r"^fruittree-", "плодовое дерево"), (r"^trunk", "большой сундук"), (r"^labeledchest|^chest", "сундук"),
    (r"^clayoven", "глиняная печь"), (r"^bloomery", "сыродутная печь"), (r"^log-grown-|^log-resin", "дерево"),
    (r"^log-", "бревно"), (r"^storagevessel", "кувшин"), (r"^groundstorage", "сложенные вещи"),
    (r"^haystack", "стог сена"), (r"^toolrack", "стойка для инструментов"), (r"^lantern", "фонарь"),
    (r"^pie-", "пирог"), (r"^(water|saltwater)", "вода"), (r"^lakeice", "лёд на воде"),
    (r"^firepit-lit|^fire$|^fire-", "горящий костёр"), (r"^firepit", "кострище"), (r"^stationarybasket", "корзина"),
    (r"^woodbucket", "ведро"), (r"^door-", "дверь"), (r"^(chiseledblock|microblock)", "резная кладка"),
    (r"^multiblock", "часть большой постройки"), (r"^statictranslocator", "старинный переход"),
    (r"^looseflints", "кремень на земле"), (r"^loosestones", "камни на земле"), (r"^looseboulders", "валуны"),
    (r"^loosestick", "палки на земле"), (r"^pig-", "свинья"), (r"^drifter", "дрифтер"), (r"^player$", "человек"),
    (r"^tallgrass", "высокая трава"), (r"^soil-", "земля"), (r"^rock-", "камень"), (r"^crate", "ящик"),
    (r"^bed-", "кровать"), (r"^torch", "факел"), (r"^plankslab|^bench", "лавка"),
]
GENERIC = {"block": "что-то", "entity": "зверь", "item": "вещь", "trader": "торговец", "player": "человек",
           "bot": "житель"}
_LANG = {"exact": None, "pats": None}
_NAMES = {}


def _lang():
    if _LANG["exact"] is None:
        exact, pats = {}, []
        raw = jsonio.read(LANG_FILE, {}, kind=dict, encoding="utf-8-sig")
        for k, v in raw.items():
            if not isinstance(v, str) or "{" in v or not k.startswith(("item-", "block-")):
                continue
            if "*" in k or "?" in k:
                head = re.split(r"[*?]", k, 1)[0]
                pats.append((-len(k.replace("*", "").replace("?", "")), head, k, v))
            else:
                exact[k] = v
        pats.sort()
        _LANG["exact"], _LANG["pats"] = exact, pats
    return _LANG["exact"], _LANG["pats"]


def _from_lang(code, kind):
    exact, pats = _lang()
    keys = ["item-" + code, "block-" + code, "block-normal-" + code]
    if kind in ("entity", "trader", None):
        keys.insert(0, "item-creature-" + code)
    for k in keys:
        if k in exact:
            return exact[k]
    for _, head, pat, v in pats:
        if any(k.startswith(head) and fnmatch.fnmatchcase(k, pat) for k in keys):
            return v
    return None


def _low(word):
    return word[:1].lower() + word[1:] if word[:1].isupper() and not word[1:2].isupper() else word


def ru_name(code, kind=None):
    """A thing's Russian name by its code: our short word, the game's own name, or a plain word for its kind."""
    c = str(code or "").split(":")[-1].strip().lower()
    c = re.sub(r"\s*x\d+$", "", c)
    if not c:
        return GENERIC.get(kind, "что-то")
    key = (c, kind)
    if key in _NAMES:
        return _NAMES[key]
    name = next((w for pat, w in OWN_WORDS if re.search(pat, c)), None)
    if not name:
        name = _from_lang(c, kind)
        if name:
            if kind in ("entity", "trader", None) and c.split("-")[0] in ANIMALS:
                name = re.sub(r"\s*\([^)]*\)", "", name)
            name = _low(name.strip())
    if not name and re.match(r"^[а-яё]", c):
        name = c                                    # already words (a name the body gave)
    if not name:
        name = ANIMALS.get(c.split("-")[0]) or GENERIC.get(kind, "что-то")
    _NAMES[key] = name
    return name


ANIMALS = {"sheep": "овца", "pig": "свинья", "chicken": "курица", "goat": "коза", "hare": "заяц", "deer": "олень",
           "wolf": "волк", "bear": "медведь", "fox": "лиса", "raccoon": "енот", "drifter": "дрифтер", "moose": "лось",
           "tameddeer": "ручной олень", "hyena": "гиена", "salmon": "рыба", "fish": "рыба", "gazelle": "газель",
           "bighorn": "баран", "elk": "лось", "butterfly": "бабочка", "beemob": "пчёлы", "locust": "саранча",
           "bell": "колокол", "eidolon": "идол", "shiver": "дрожь", "bowtorn": "лучник-скелет"}
DANGER = ("wolf", "bear", "drifter", "hyena", "locust", "bowtorn", "shiver", "eidolon", "lion", "panther")
# Creatures that shoot from afar (26.11 «Проба» e10: the bowtorn's arrows killed Ярополк at 21 m; the agents, reading
# «bowtorn-surface ran at me», called it «боров» and went at it with spears)
RANGED = ("bowtorn",)
HARMLESS = ("hare", "raccoon", "chicken", "gazelle", "butterfly", "salmon", "fish", "fox", "deer")
PROJECTILE_RU = {"bowtorn": "стрела боуторна"}
RANGED_NOTE = "враг, стреляет издалека: в открытую на него не идти — укрыться за стеной, деревом, холмом или уйти из-под выстрела"


def creature_head(code):
    """The creature's kind of a code («bowtorn» of «bowtorn-surface» and of its arrow «bowtornprojectile»), or None when
    the code is no creature the game names."""
    c = str(code or "").split(":")[-1].strip().lower()
    if not re.match(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", c):
        return None
    head = c.split("-")[0]
    if head.endswith("projectile") and len(head) > len("projectile"):
        head = head[:-len("projectile")]
    if head in ANIMALS or head in DANGER or head in _creature_heads():
        return head
    return None


_HEADS = []


def _creature_heads():
    """The first parts of the creatures' codes the game's lang names (item-creature-<code>), read once."""
    if not _HEADS:
        try:
            _HEADS.append({k[len("item-creature-"):].split("-")[0] for k in _lang()[0] if k.startswith("item-creature-")})
        except Exception:      # noqa: BLE001
            _HEADS.append(set())
    return _HEADS[0]


def creature_note(code, hostile=None, short=False):
    """The short danger words of a creature: shoots from afar, an enemy, harmless — or "" when not known."""
    head = creature_head(code)
    if head is None:
        return "враг" if hostile else ""
    if head in RANGED:
        return "враг, стреляет издалека" if short else RANGED_NOTE
    if head in DANGER or hostile:
        return "враг, нападает"
    if head in HARMLESS:
        return "безобидный"
    return ""


def creature_words(code, hostile=None, short=False):
    """«поверхностный боуторн (враг, стреляет издалека…)» — the game's own Russian name with the danger words; the arrow of
    a creature as its arrow («стрела боуторна»)."""
    c = str(code or "").split(":")[-1].strip().lower()
    head = creature_head(c)
    if head is not None and c.split("-")[0].endswith("projectile"):
        name = PROJECTILE_RU.get(head) or "выстрел: %s" % ru_name(head, "entity")
    else:
        name = ru_name(c, "entity")
    note = creature_note(c, hostile, short)
    return "%s (%s)" % (name, note) if note else name


# ---- words for numbers, distances and directions ----

STEPS = [(1.5, "вплотную"), (2.5, "в двух шагах"), (3.5, "в трёх шагах"), (4.5, "в четырёх шагах"),
         (6.5, "в пяти шагах"), (8.5, "в семи шагах"), (12.5, "в десяти шагах"), (17.5, "в пятнадцати шагах"),
         (22.5, "в двадцати шагах"), (27.5, "в двадцати пяти шагах"), (35, "в тридцати шагах"),
         (45, "в сорока шагах"), (55, "в пятидесяти шагах"), (65, "в шестидесяти шагах"), (75, "в семидесяти шагах"),
         (90, "в восьмидесяти шагах"), (125, "в сотне шагов"), (175, "в полутора сотнях шагов"),
         (250, "в паре сотен шагов"), (400, "в трёх сотнях шагов"), (700, "в полуверсте"), (1500, "в версте"),
         (float("inf"), "очень далеко")]
SECTORS = ("к северу", "к северо-востоку", "к востоку", "к юго-востоку", "к югу", "к юго-западу", "к западу",
           "к северо-западу")


def dist_words(d):
    return next(w for top, w in STEPS if d < top)


def dir_words(dx, dz):
    """The side of the world toward (dx, dz): north is −Z, east is +X."""
    if abs(dx) < 0.5 and abs(dz) < 0.5:
        return ""
    ang = math.degrees(math.atan2(dx, -dz)) % 360
    return SECTORS[int((ang + 22.5) // 45) % 8]


def count_words(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    return "" if n <= 1 else "пара" if n == 2 else "несколько" if n <= 5 else "много" if n <= 64 else "очень много"


def where_words(frm, to):
    """«в десяти шагах к северу», «вплотную», «прямо над тобой» — where `to` is from `frm`."""
    if not frm or not to:
        return ""
    dx, dz = to[0] - frm[0], to[-1] - frm[-1]
    dy = (to[1] - frm[1]) if len(to) > 2 and len(frm) > 2 else 0
    d = math.hypot(dx, dz)
    if d < 1.5:
        return "прямо над тобой" if dy > 2.5 else "прямо под тобой" if dy < -2.5 else "вплотную"
    out = "%s %s" % (dist_words(d), dir_words(dx, dz))
    if dy > 3 and dy > d / 3:
        out += ", выше"
    elif dy < -3 and -dy > d / 3:
        out += ", ниже"
    return out


# ---- the genitive of a place's name («у амбара», «внутри главного дома», «от плетня») ----

PREPS = {"с", "со", "у", "в", "во", "для", "на", "под", "к", "ко", "от", "по", "из", "вокруг", "за", "над", "при",
         "возле", "около", "и", "—", "-"}
ADJ_ENDS = ("ый", "ий", "ой", "ая", "яя", "ое", "ее", "ые", "ие")
NOUN_GEN = {"загоны": "загонов", "печи": "печей", "грядки": "грядок", "ворота": "ворот", "жернова": "жерновов",
            "меха": "мехов", "сени": "сеней", "лавки": "лавок", "ульи": "ульев", "ясли": "яслей", "уголь": "угля",
            "огонь": "огня", "путь": "пути", "мать": "матери", "дочь": "дочери", "лёд": "льда", "лед": "льда",
            "сад": "сада", "рот": "рта", "угол": "угла", "котёл": "котла", "котел": "котла", "орёл": "орла",
            "костёр": "костра", "костер": "костра", "ветер": "ветра", "пень": "пня", "ров": "рва", "мох": "мха",
            "постройки": "построек", "кровати": "кроватей", "дрова": "дров", "запасы": "запасов"}


def _adj_gen(w):
    if w.endswith(("ый", "ой")):
        return w[:-2] + "ого"
    if w.endswith("ий"):
        return w[:-2] + ("ого" if w[-3:-2] in "гкх" else "его")
    if w.endswith("ая"):
        return w[:-2] + ("ей" if w[-3:-2] in "чщ" else "ой")
    if w.endswith("яя"):
        return w[:-2] + "ей"
    if w.endswith("ое"):
        return w[:-2] + "ого"
    if w.endswith("ее"):
        return w[:-2] + "его"
    if w.endswith(("ые", "ие")):
        return w[:-2] + ("ых" if w.endswith("ые") else "их")
    return w


def _noun_gen(w):
    low = w.lower()
    if low in NOUN_GEN:
        return w[:1] + NOUN_GEN[low][1:] if w[:1].isupper() else NOUN_GEN[low]
    if low.endswith(("ая", "яя")):                      # a noun that is an adjective: мастерская, столовая
        return _adj_gen(w)
    if low.endswith("ень"):
        return w[:-3] + "ня"
    if low.endswith("ок") and len(low) > 4:
        return w[:-2] + "ка"
    if low.endswith("ец") and len(low) > 4:
        return w[:-2] + "ца"
    if low.endswith("й"):
        return w[:-1] + "я"
    if low.endswith("ь"):
        return w[:-1] + "и"
    if low.endswith("а"):
        return w[:-1] + ("и" if low[-2:-1] in "гкхжшчщ" else "ы")
    if low.endswith("я"):
        return w[:-1] + "и"
    if low.endswith("ище"):
        return w[:-1] + "а"
    if low.endswith("ие"):
        return w[:-1] + "я"
    if low.endswith("о"):
        return w[:-1] + "а"
    if low.endswith("е"):
        return w[:-1] + "я"
    if low.endswith("ы"):
        return w[:-1] + "ов"
    if low.endswith("ки"):
        return w[:-2] + "ок"
    if low.endswith("и"):
        return w[:-1] + "ей"
    if re.match(r"^[а-яё]+$", low):
        return w + "а"                                  # a consonant: амбар → амбара
    return None


SOFT_PLURAL = {"верхние", "нижние", "ближние", "дальние", "летние", "зимние", "крайние", "средние", "задние",
               "передние", "осенние", "весенние", "ранние", "поздние", "синие", "древние", "здешние", "лишние"}


def _adjective(word):
    """An adjective before its noun («главный», «общая», «старые»), not a noun in -ие («здание», «строение»)."""
    w = word.lower()
    if w.endswith("ие"):
        return w[-3:-2] in "гкхжшчщ" or w in SOFT_PLURAL
    return w.endswith(ADJ_ENDS)


def genitive(name):
    """«Главный дом (жильё, склады)» → «главного дома», «огород» → «огорода», «Смоляной Бор» → «Смоляного Бора»;
    a name it cannot decline — «места «…»». Leading adjectives and the head noun change, the rest stays."""
    s = re.sub(r"\s*\([^)]*\)", "", str(name or "")).strip()
    if not re.search(r"\s[—-]\s", s):
        s = s.replace("-", " ")                 # own places are written «начало-тоннеля»
    words = s.split()
    if not words:
        return "этого места"
    cyr = re.compile(r"^[А-Яа-яЁё]+$")
    out, i = [], 0
    while i < len(words) - 1 and cyr.match(words[i]) and _adjective(words[i]) \
            and cyr.match(words[i + 1]) and words[i + 1].lower() not in PREPS:
        out.append(_adj_gen(words[i]))
        i += 1
    head = _noun_gen(words[i]) if cyr.match(words[i]) else None
    if head is None:
        return "места «%s»" % s
    out.append(head)
    out += words[i + 1:]
    lead = [w for w in words[:i + 1] if cyr.match(w)]
    proper = len(lead) > 1 and all(w[:1].isupper() for w in lead)      # a proper name: «Смоляной Бор»
    if not proper:
        out[0] = _low(out[0])
    return " ".join(out)


def accusative(name, animate=False):
    """«смотрит на …», «ставит …»: «наковальня из бронзы» → «наковальню из бронзы», «волк» → «волка» (animate),
    «сундук», «дрова» — as they are. Leading adjectives and the head noun change, the rest stays."""
    words = str(name or "").split()
    cyr = re.compile(r"^[А-Яа-яЁё]+$")
    if not words or not cyr.match(words[0]):
        return str(name or "")
    i = 0
    while i < len(words) - 1 and cyr.match(words[i]) and _adjective(words[i]) and cyr.match(words[i + 1]) \
            and words[i + 1].lower() not in PREPS:
        i += 1
    head = words[i].lower()
    fem = head.endswith(("а", "я")) and head not in NOUN_GEN
    out = []
    for k, w in enumerate(words):
        low = w.lower()
        if k < i:                                           # an adjective
            if low.endswith("ая"):
                w = w[:-2] + "ую"
            elif low.endswith("яя"):
                w = w[:-2] + "юю"
            elif animate and low.endswith(("ый", "ий", "ой", "ые", "ие")):      # «большого мазаму»
                w = _adj_gen(w)
        elif k == i:                                        # the head noun
            if low.endswith("ая"):
                w = w[:-2] + "ую"
            elif fem and low.endswith("а"):
                w = w[:-1] + "у"
            elif fem and low.endswith("я"):
                w = w[:-1] + "ю"
            elif animate and re.search(r"[бвгджзклмнпрстфхцчшщ]$", low):
                w = person_gen(w)
            elif animate and low.endswith(("й", "ь")):
                w = w[:-1] + "я"
        out.append(w)
    return " ".join(out)


def person_acc(name):
    """A person in the accusative: Михаил → Михаила, Ждана → Ждану, Добрыня → Добрыню; Аве and PlayerA stay unchanged."""
    return " ".join(accusative(w, animate=True) if re.match(r"^[А-Яа-яЁё]+$", w) and w.lower()[-1] not in "еиоуюэы"
                    else w for w in str(name or "").split())


def person_dat(name):
    """A person's name in the dative («сказано Ульяне»): Ульяна → Ульяне, Лука → Луке, Евдокия → Евдокии, Михаил → Михаилу,
    Добрыня → Добрыне; a name not Russian, or ending in a vowel that does not decline (Аве), stays as it is; «A, B» each."""
    out = []
    for part in str(name or "").split(", "):
        w = part.strip()
        low = w.lower()
        if not re.match(r"^[а-яё]+$", low) or low[-1] in "еиоуюэы":
            out.append(w)
        elif low.endswith("ия"):
            out.append(w[:-1] + "и")
        elif low[-1] in "ая":
            out.append(w[:-1] + "е")
        elif low[-1] in "йь":
            out.append(w[:-1] + "ю")
        else:
            out.append(w + "у")
    return ", ".join(out)


def person_gen(name):
    """A person's name in the genitive: Михаил → Михаила, Ждана → Жданы, Гордей → Гордея; Аве and PlayerA stay unchanged."""
    out = []
    for w in str(name or "").split():
        low = w.lower()
        if not re.match(r"^[а-яё]+$", low) or low[-1] in "еиоуюэы":
            out.append(w)
        elif low[-1] == "й":
            out.append(w[:-1] + "я")
        elif low[-1] == "а":
            out.append(w[:-1] + ("и" if low[-2:-1] in "гкхжшчщ" else "ы"))
        elif low[-1] == "я":
            out.append(w[:-1] + "и")
        elif low[-1] == "ь":
            out.append(w)
        else:
            out.append(w + "а")
    return " ".join(out) or "кого-то"


# ---- time, season, weather ----

def clock(st):
    """(hour of day, share of the year 0..1) from the body's senses or the state's date; None where unknown."""
    sen = st.get("senses") or {}
    hour = sen.get("hour")
    frac = None
    m = DATE_RE.search(str(st.get("date") or ""))
    if m and m.group(2) in MONTHS:
        day, month = int(m.group(1)), MONTHS.index(m.group(2))
        h = int(m.group(4)) + int(m.group(5)) / 60.0
        if hour is None:
            hour = h
        frac = ((month * DPM + day - 1 + h / 24.0) / (12.0 * DPM)) % 1.0
    return hour, frac


def day_key(st):
    m = DATE_RE.search(str(st.get("date") or ""))
    return "%s %s %s" % m.group(1, 2, 3) if m else time.strftime("%Y-%m-%d")


SEASON_RU = {"spring": "весна", "summer": "лето", "fall": "осень", "autumn": "осень", "winter": "зима"}
SEASONS = ((0.2164, "spring"), (0.4685, "summer"), (0.726, "fall"), (0.9726, "winter"))


def season_words(st):
    sen = st.get("senses") or {}
    _, frac = clock(st)
    season = str(sen.get("season") or "").lower() or None
    part = ""
    if frac is not None:
        bounds = [0.0] + [b for b, _ in SEASONS] + [1.0]
        names = ["winter", "spring", "summer", "fall", "winter"]
        i = next(k for k in range(5) if frac < bounds[k + 1])
        a, b = bounds[i], bounds[i + 1]
        if names[i] == "winter":            # winter runs across the new year
            a, b = (0.9726, 1.2164) if frac >= 0.9726 else (-0.0274, 0.2164)
        pos = (frac - a) / (b - a)
        season = season or names[i]
        if season == names[i]:
            part = "ранняя " if pos < 0.33 else "поздняя " if pos > 0.67 else ""
    if not season or season not in SEASON_RU:
        return ""
    word = SEASON_RU[season]
    if part and word == "лето":
        part = "раннее " if part.startswith("ран") else "позднее "
    return part + word


def daytime_words(st):
    hour, _ = clock(st)
    if hour is None:
        return ""
    dl = (st.get("senses") or {}).get("daylight")
    h = hour % 24
    import feelflags                            # (22.11: while the dark does nothing, no dark in the time word either)
    dark = feelflags.DARK_WORDS
    if dark and dl is not None and dl < 0.15 and 7 <= h < 18:
        return "темно, как ночью"
    if h < 4 or h >= 22:
        return "ночь"
    if h < 6:
        return "раннее утро, светает"
    if h < 10:
        return "утро"
    if h < 12:
        return "позднее утро"
    if h < 14:
        return "полдень"
    if h < 17:
        return "день"
    if h < 20:
        return "вечер" if not dark or dl is None or dl > 0.5 else "вечер, смеркается"
    return "поздний вечер, темнеет" if dark else "поздний вечер"


def time_line(data, st):
    """The time of day in plain words, the same one the scene opens with: «Время: день (14:00 по игровым часам)», no
    countdown to dusk or dawn (22.11). The agent's turn (not the soul's, whose scene has it) carries it (20.11 e255)."""
    word = daytime_words(st)
    if not word:
        return ""
    try:
        import waitnote
        part = waitnote.short_clock(data, ahead=False)
    except Exception:      # noqa: BLE001
        part = ""
    return "Время: %s%s." % (word, " (%s)" % part if part else "")


def day_phase(st):
    """«day» (full daylight hours, light), «night» (the dead of night), or None between: the words that say the other
    are no claim to hold (speechtruth.time_claim)."""
    hour, _ = clock(st)
    if hour is None:
        return None
    h = hour % 24
    dl = (st.get("senses") or {}).get("daylight")
    if h >= 22 or h < 4:
        return "night"
    if 7 <= h < 18 and (dl is None or dl >= 0.3):
        return "day"
    return None


def weather_words(st):
    sen = st.get("senses") or {}
    out = []
    rain, temp = sen.get("rain"), sen.get("temp")
    snow = temp is not None and temp <= 0
    if sen.get("storm"):
        out.append("буря" if snow else "гроза")
    if isinstance(rain, (int, float)) and rain > 0.05:
        if snow:
            out.append("метёт снег" if rain > 0.6 else "идёт снег" if rain > 0.2 else "падает редкий снег")
        else:
            out.append("льёт дождь" if rain > 0.6 else "идёт дождь" if rain > 0.2 else "моросит")
    if isinstance(temp, (int, float)):
        word = ("лютый мороз" if temp < -15 else "морозно" if temp < -3 else "холодно" if temp < 4 else
                "прохладно" if temp < 12 else "тепло" if temp < 26 else "жарко")
        try:                                # (22.11: no words of cold while the cold does nothing to a resident —
            import feelflags                # feelflags.COLD_WORDS; «лютый мороз» in every winter «Сейчас» kept them indoors:
            cold_off = not feelflags.COLD_WORDS   # «до хижины идти по морозу — жду рассвета здесь»)
        except Exception:      # noqa: BLE001
            cold_off = False
        if not (cold_off and temp < 4):     # («холодно», «морозно», «лютый мороз»; «прохладно» and warmer are said)
            out.append(word)
    return ", ".join(out)


# ---- named places round the bot ----

def _box_of(b):
    return b if b and len(b) == 6 else None


def named(data):
    """Every named place of the world: buildings and zones ({name, box, enclosed, owner}), one per name and box."""
    root = os.path.join(data, "claudebots")
    key = ("named", data)
    stamps = []
    for p in (os.path.join(root, "buildings.json"), os.path.join(root, "zones", "registry.json")):
        try:
            stamps.append(os.path.getmtime(p))
        except OSError:
            stamps.append(None)
    hit = _CACHE.get(key)
    if hit and hit[0] == stamps:
        return hit[1]
    out, seen = [], set()

    def add(name, box, enclosed, owner=None, parts=1):
        box = _box_of(box)
        if not name or not box:
            return
        k = (str(name).lower(), tuple(int(v) for v in box))
        if k in seen:
            return
        seen.add(k)
        out.append({"name": str(name), "box": [int(v) for v in box], "enclosed": enclosed, "owner": owner,
                    "parts": parts})
    bld = _read(os.path.join(root, "buildings.json"), {}) or {}
    for b in bld.get("boxes") or []:
        if b.get("kind") in ("road", "path", "takedown"):
            continue
        add(b.get("name"), b.get("box"), b.get("kind") not in ("pen", "benches", "plaza", "fence", "garden"),
            str(b.get("owner")) if b.get("owner") is not None else None)
    reg = _read(os.path.join(root, "zones", "registry.json"), {}) or {}
    for zid, z in (reg.get("zones") or {}).items():
        for bx in z.get("boxes") or []:
            add(z.get("name") or zid, bx, str(zid).startswith("building-") or z.get("kind") in ("home", "charcoal"),
                parts=len(z.get("boxes") or []))
    _CACHE[key] = (stamps, out)
    return out


def own_places(data, bid):
    """The bot's own named places (brain/places.json): {name, pos}."""
    raw = _read(brain_path(data, bid, "places.json"), {}) or {}
    out = []
    for name, v in raw.items() if isinstance(raw, dict) else ():
        pos = (v or {}).get("pos") if isinstance(v, dict) else None
        if pos and len(pos) >= 3:
            out.append({"name": str(name).replace("-", " "), "pos": pos})
    return out


def _inside(box, p, pad=0):
    return all(box[i] - pad <= p[i] < box[i + 3] + 1 + pad for i in range(3))


def _box_dist(box, p):
    dy = max(box[1] - p[1], 0, p[1] - box[4] - 1)
    return geom.box_flat(box, p) + (dy if dy > 4 else 0)


def _box_point(box, p):
    """The point of a box nearest to p (for «к северу от амбара»: from its wall, not its middle)."""
    return [min(max(p[0], box[0]), box[3] + 1), min(max(p[1], box[1]), box[4] + 1), min(max(p[2], box[2]), box[5] + 1)]


def nearest_place(data, bid, p, limit=NEAR_PLACE):
    """(name, point, distance) of the nearest named place to p — the bot's own first among equals — or None."""
    best = None
    for pl in own_places(data, bid):
        d = math.dist([pl["pos"][0], pl["pos"][-1]], [p[0], p[-1]])
        if d <= limit and (best is None or d < best[2] - 2):
            best = (pl["name"], pl["pos"], d)
    for pl in named(data):
        d = _box_dist(pl["box"], p)
        if d <= limit and (best is None or d < best[2] - 2):
            best = (pl["name"], _box_point(pl["box"], p), d)
    return best


def place_words(data, bid, p):
    """Where a point is, in words, from the named places and the village: «у амбара», «в сорока шагах к западу от
    кузни», «далеко к северу от деревни»."""
    near = nearest_place(data, bid, p)
    if near:
        name, at, d = near
        return "у " + genitive(name) if d <= 6 else "%s от %s" % (where_words(at, p).split(",")[0], genitive(name))
    centre, word = home_centre(data, bid)
    if not centre:
        return ""
    d = math.hypot(p[0] - centre[0], p[-1] - centre[-1])
    side = dir_words(p[0] - centre[0], p[-1] - centre[-1])
    if d <= 15:
        return "посреди " + word
    if d <= 400:
        return "%s %s от %s" % (dist_words(d), side, word)
    return "%s %s от %s" % ("очень далеко" if d > 1500 else "далеко", side, word)


def where_am_i(data, bid, st, me):
    """«Ты у себя дома, под крышей», «Ты посреди огорода хозяйства», «Ты в сорока шагах к западу от деревни»."""
    sen = st.get("senses") or {}
    m = member(data, bid)
    home = m.get("home") or m.get("bed")
    inside = sorted((pl for pl in named(data) if _inside(pl["box"], me)),       # the smallest, a one-box zone first
                    key=lambda pl: (math.prod(pl["box"][i + 3] - pl["box"][i] + 1 for i in range(3)), pl["parts"]))
    mine = [pl for pl in inside
            if pl["enclosed"] and (pl.get("owner") == str(bid) or (home and _inside(pl["box"], home)))]
    if mine:
        where = "у себя дома" + ("" if mine[0].get("owner") == str(bid) else ", внутри " + genitive(mine[0]["name"]))
    elif home and math.dist(me, home) <= 4 and sen.get("indoors") is not False:
        where = "у себя дома"
    elif inside:
        pl = next((x for x in inside if x["enclosed"]), inside[0])
        open_air = sen.get("indoors") is False and sen.get("sheltered") is False     # in its yard, not under its roof
        where = ("у " if open_air else "внутри ") + genitive(pl["name"]) if pl["enclosed"] else \
            "посреди " + genitive(pl["name"])
    elif home and math.dist(me, home) <= 8:
        where = "у своего дома"
    else:
        where = place_words(data, bid, me)
    roof = ""
    if sen.get("indoors") and not (inside and inside[0]["enclosed"]) and not where.startswith("у себя"):
        roof = "в помещении"
    elif sen.get("sheltered") and not sen.get("indoors"):
        roof = "под крышей"
    elif sen.get("sheltered") is False and (sen.get("rain") or 0) > 0.05:
        roof = "под открытым небом"
    trees = sum(1 for s in st.get("sight") or [] if re.match(r"^(log-grown|leaves|tree)", str(s.get("what") or "")))
    forest = "в лесу" if trees >= 4 and not inside else ""
    parts = [x for x in (forest, where, roof) if x]
    return "Ты " + ", ".join(parts) if parts else ""


# ---- what is in sight ----

def _pos(v):
    return [float(x) for x in v[:3]] if v and len(v) >= 3 else None


def _me(st):
    b = st.get("bot") or {}
    return _pos(b.get("pos"))


# What other bots do, from the mod's own captions (src/BotMap.cs Doing) and a few more.
DOING_MORE = {"rest": "отдыхает", "sleep": "спит", "sit": "сидит", "milk": "доит", "orchard": "работает в саду",
              "bush": "у ягодных кустов", "water": "носит воду", "helve": "работает у молота", "produce": "готовит",
              "bloomery": "плавит в сыродутной печи", "roadprep": "готовит дорогу", "unstuck": "выбирается",
              "fish": "рыбачит", "hunt": "охотится", "close": "закрывает", "open": "открывает",
              "forage": "собирает дары леса", "workplace": "работает", "seq": "занят делом", "trap": "ставит силки",
              "minestair": "копает шахту", "travel": "идёт", "scout": "ходит на разведку", "bushes": "у ягодных кустов"}
_DOING = {}


def doing_map():
    if not _DOING:
        try:
            with open(os.path.join(HERE, "src", "BotMap.cs"), encoding="utf-8") as f:
                text = f.read()
            i = text.index("Doing = new")
            _DOING.update(re.findall(r'\["([^"]+)"\] = "([^"]+)"', text[i:text.index("};", i)]))
        except (OSError, ValueError):
            pass
        for k, v in DOING_MORE.items():
            _DOING.setdefault(k, v)
    return _DOING


def bot_doing(b):
    """What a bot body does now, in words («косит сено»), from its state's bot{}."""
    task = str(b.get("task") or "")
    if task:
        verb = task.split()[0]
        if verb == "seq":
            m = re.search(r":\s*([а-яё][^:;|]{3,40})", task)
            if m:
                return "занят делом: " + m.group(1).strip()
        return doing_map().get(verb, "занят делом")
    if b.get("idle") == "stroll":
        return "гуляет"
    if b.get("idle") == "hold":
        return "ждёт на месте"
    return "ничем не занята" if b.get("female") else "ничем не занят"


_PEERS = {}             # state path -> (read at, snapshot): the neighbours' bodies, shared by every head for PEERS_TTL
PEERS_TTL = 3.0         # s (23.11 the 100-resident test: each head's poll read all 100 state files — 10 000 opens a pass of
                        # the heads, ~10 ms each while the mod rewrites them; the pass took over 8 minutes)


def peer_state(data, bid):
    """Another bot's body snapshot as bots_round needs it (where it is, what it does), at most PEERS_TTL old."""
    path = os.path.join(data, *entry(data, bid)["state"].split("/"))
    now = time.time()
    got = _PEERS.get(path)
    if got and now - got[0] < PEERS_TTL:
        return got[1]
    st = _read(path, {}) or {}
    _PEERS[path] = (now, st)
    return st


def bots_round(data, bid, me, r=40):
    """Other bots in the world within r: [{name, pos, d, doing, female}]."""
    out = []
    now = time.time()
    for e in entries(data):
        if str(e.get("id")) == str(bid):
            continue
        st = peer_state(data, e.get("id"))
        b = st.get("bot") or {}
        p = _pos(b.get("pos"))
        if not p or now - float(st.get("ts") or 0) > 300:
            continue
        d = math.dist(p, me)
        if d <= r:
            out.append({"name": b.get("name") or e.get("name") or "житель", "pos": p, "d": d, "doing": bot_doing(b),
                        "female": bool(b.get("female", e.get("female")))})
    return out


def _extra_words(extra, kind, what):
    """The body's note on a thing («спелое», «12», «держит pickaxe-iron») in words: «спелые», «много», «в руке
    железная кирка»."""
    if extra is None or extra == "":
        return ""
    if isinstance(extra, (int, float)):
        return count_words(extra)
    s = str(extra)
    out = []
    held = re.search(r"(?:держит|holds?|held|в руке)[:\s]+([a-z0-9][a-z0-9:\-]*)", s, re.I)
    if held:
        out.append("в руке " + ru_name(held.group(1), "item"))
        s = s.replace(held.group(0), " ")
    # «ripening» is not ripe (27.10 Железный Брод: Велимир and Мирослав saw «спелые» bushes in «Сейчас», the eyes' stage
    # was ripening, and the pick said «no ripe berries» — three calls for help in a day).
    if re.search(r"ripening|зреют|зреет", s, re.I):
        out.append("зреют")
    elif re.search(r"спел|\bripe\b|созрел", s, re.I):
        out.append("урожай поспел" if str(what).startswith("crop-") else "спелые")
    elif re.search(r"цвет|flower", s, re.I):
        out.append("цветёт")
    if re.search(r"горит|lit\b|burn", s, re.I):
        out.append("горит")
    n = re.search(r"(?:^|[\s×x])(\d+)(?:\s*(?:шт|pcs|items?)\b|$|\s)", s)
    if n and count_words(n.group(1)):
        out.append(count_words(n.group(1)))
    elif re.search(r"много|many|lots", s, re.I):
        out.append("много")
    words = re.sub(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b|\d+|[a-z]+", " ", s)        # the body's own Russian stays
    words = re.sub(r"\b(спел\w*|зрел\w*|горит|много|шт)\b", " ", words, flags=re.I)
    words = re.sub(r"[\s,;/]+", " ", words).strip(" .,;:")
    if words and re.search(r"[а-яё]{3}", words) and len(words) <= 40:
        out.append(words)
    return ", ".join(dict.fromkeys(out))


def things(data, bid, st, me):
    """What is in sight, nearest people first: [{what, kind, name, label, pos, d, words, n}] (grouped kinds)."""
    my_name = (st.get("bot") or {}).get("name") or st.get("name")
    raw = []
    sight = st.get("sight")
    doings = None
    if isinstance(sight, list):
        for s in sight:
            p = _pos(s.get("pos"))
            if not p:
                continue
            kind = str(s.get("kind") or "block")
            what = str(s.get("what") or "").split(":")[-1]
            name = s.get("name")
            if kind == "bot" and name == my_name:
                continue
            d = s.get("d") if isinstance(s.get("d"), (int, float)) else (math.dist(p, me) if me else 0)
            words = _extra_words(s.get("extra"), kind, what)
            if kind == "entity" and _calm_beast(data, what, s.get("extra") == "hostile"):
                words = ", ".join(x for x in (words, CALM_WORDS) if x)
            if kind == "player":
                label = name or "человек"
            elif kind == "bot":
                if doings is None:
                    doings = {b["name"]: b["doing"] for b in bots_round(data, bid, me or p, r=200)}
                label = name or "житель"
                if not words and name in doings:
                    words = doings[name]
            elif kind == "trader":
                label = "торговец" + (" " + name if name and "торгов" not in str(name).lower() else "")
            else:
                label = ru_name(what, kind)
                # a nickname only when it is one: the body names a creature by its kind too («Курица», «Петух»,
                # «Детёныш зайца-русака (самец)» — 20.10 lab: «детёныш зайца-русака по кличке Детёныш зайца-русака»)
                plain = re.sub(r"\s*\([^)]*\)\s*$", "", str(name or "")).strip().lower()
                if name and kind == "entity" and plain not in (label.lower(), str(what).lower()):
                    label += " по кличке " + str(name)
                if kind == "block":         # whose a chest, a bed is — as anyone of the place knows (ownership.py)
                    try:
                        import ownership
                        if ownership.is_container(what):
                            whose = ownership.label(data, p, bid)
                            if whose:
                                words = ", ".join(x for x in (whose, words) if x)
                    except Exception:      # noqa: BLE001 — the eyes see on without it
                        pass
            raw.append({"what": what or kind, "kind": kind, "name": name, "label": label, "pos": p, "d": float(d),
                        "words": words})
    elif me:
        for pl in st.get("players") or []:
            p = _pos(pl.get("pos"))
            d = pl.get("dist") if isinstance(pl.get("dist"), (int, float)) else (math.dist(p, me) if p else 999)
            if p and d <= 48:
                raw.append({"what": "player", "kind": "player", "name": pl.get("name"), "label": pl.get("name") or
                            "человек", "pos": p, "d": float(d),
                            "words": "в руке " + ru_name(pl["held"], "item") if pl.get("held") else ""})
        for b in bots_round(data, bid, me, r=32):
            raw.append({"what": "bot", "kind": "bot", "name": b["name"], "label": b["name"], "pos": b["pos"],
                        "d": b["d"], "words": b["doing"]})
        for it in st.get("items") or []:
            p = _pos(it.get("pos"))
            if p:
                raw.append({"what": str(it.get("code") or "").split(":")[-1], "kind": "item", "name": None,
                            "label": ru_name(it.get("code"), "item"), "pos": p, "d": math.dist(p, me),
                            "words": "", "n": it.get("n") or 1})

    def order(t):            # people, then a trader or a dangerous beast, then the rest nearest first
        if t["kind"] in ("player", "bot"):
            return 0, t["d"]
        if t["kind"] == "trader" or (t["kind"] == "entity" and str(t["what"]).split("-")[0] in DANGER):
            return 1, t["d"]
        return 2, t["d"]
    raw.sort(key=order)
    out = []
    for t in raw:
        if t["kind"] not in ("player", "bot", "trader"):
            g = next((o for o in out if o["label"] == t["label"] and o["kind"] == t["kind"] and o["words"] == t["words"]
                      and math.dist(o["pos"], t["pos"]) <= 12), None)
            if g:
                g["n"] = g.get("n", 1) + t.get("n", 1)
                continue
        out.append(dict(t, n=t.get("n", 1)))
    out.sort(key=order)
    return out


def _thing_line(t, me):
    label = t["label"]
    many = count_words(t.get("n", 1))
    if many:
        label += ", их тут %s" % many if t["kind"] == "entity" else ", " + many
    words = t.get("words") or ""
    where = where_words(me, t["pos"]) if me else ""
    return "%s%s%s" % (label, " (%s)" % words if words else "", " — " + where if where else "")


# ---- the scene ----

def scene_text(data, bid):
    """(text, items): what the resident sees now, in words, and its numbered things (also brain/scene.json)."""
    st = state(data, bid)
    me = _me(st)
    if not me:
        text = "Тебя сейчас нет в мире: тело не стоит на земле."
        _save_scene(data, bid, [])
        return text, []
    head = [x for x in (daytime_words(st), season_words(st), weather_words(st)) if x]
    first = (", ".join(head)[:1].upper() + ", ".join(head)[1:] + ".") if head else ""
    try:                                        # the game's hour (e229: «ночь не кончается»); no countdown to dawn (22.11)
        import waitnote
        clock_part = waitnote.short_clock(data, ahead=False)
    except Exception:      # noqa: BLE001
        clock_part = ""
    if clock_part:
        first = (first[:-1] + " (" + clock_part + ").") if first.endswith(".") else (clock_part[:1].upper() + clock_part[1:] + ".")
    where = where_am_i(data, bid, st, me)
    fought = fight_words(st)                    # a creature set on it, now or lately (Defense.cs)
    try:
        danger = danger_words(data, bid, me)    # the village's dangerous places near (Beasts.cs, e186)
    except Exception:      # noqa: BLE001 — the scene goes on without it
        danger = ""
    if danger:
        fought = (fought + ". " + danger) if fought else danger
    try:
        import followchain               # whom it follows and who follows it: who leads (e235/e236)
        led = followchain.words(data, bid)
    except Exception:      # noqa: BLE001 — the scene goes on without it
        led = ""
    text = " ".join(x for x in (first, (where + ".") if where else "", (fought + ".") if fought else "", led) if x)
    seen = things(data, bid, st, me)
    items, lines = [], []
    for t in seen:
        if len(items) >= ITEMS_MAX:
            break
        n = len(items) + 1
        line = "[%d] %s" % (n, _thing_line(t, me))
        if len(text) + len(" Видно: ") + sum(len(x) + 2 for x in lines) + len(line) > TEXT_MAX - 40:
            break
        lines.append(line)
        items.append({"n": n, "what": t["what"], "kind": t["kind"], "name": t.get("name") or t["label"],
                      "label": t["label"], "pos": [int(math.floor(v)) for v in t["pos"]]})
    if lines:
        text += " Видно: " + "; ".join(lines) + "."
        if len(seen) > len(items):
            text += " И ещё кое-что поодаль."
    else:
        text += " Ничего заметного вокруг."
    _save_scene(data, bid, items)
    return text.strip()[:TEXT_MAX], items


def _save_scene(data, bid, items):
    path = brain_path(data, bid, "scene.json")
    with _LOCK:
        cur = _read(path, {}) or {}
        cur.update(t=round(time.time(), 1), items=items)
        _write(path, cur)


def resolve_at(data, bid, token):
    """`at=N` → the place of the scene's N-th thing (people where they are now); `at=взгляд` → where the last one who
    spoke to the bot looked. [x, y, z] or None."""
    tok = str(token or "").strip().strip("[]«»\"'.").lower()
    sc = _read(brain_path(data, bid, "scene.json"), {}) or {}
    if tok.isdigit():
        n = int(tok)
        it = next((i for i in sc.get("items") or [] if int(i.get("n", 0)) == n), None)
        if not it:
            return None
        if it.get("kind") in ("player", "bot"):
            now = _person_pos(data, bid, it.get("name"))
            if now:
                return [int(math.floor(v)) for v in now]
        return list(it.get("pos") or []) or None
    if tok.startswith(("взгляд", "look", "туда", "куда")):
        lk = sc.get("look") or {}
        ent = lk.get("entity") or {}
        if ent.get("name"):
            now = _person_pos(data, bid, ent.get("name"))
            if now:
                return [int(math.floor(v)) for v in now]
        p = ent.get("pos") or lk.get("pos")
        return [int(math.floor(float(v))) for v in p[:3]] if p and len(p) >= 3 else None
    return None


def _person_pos(data, bid, name):
    if not name:
        return None
    st = state(data, bid)
    for pl in st.get("players") or []:
        if pl.get("name") == name and pl.get("pos"):
            return pl["pos"]
    for e in entries(data):
        if e.get("name") == name:
            b = state(data, e.get("id")).get("bot") or {}
            if b.get("pos"):
                return b["pos"]
    return None


def note_look(data, bid, event):
    """A chat to this bot with where the speaker looks (look, lookBlock, lookEntity): kept for `at=взгляд`."""
    e = event or {}
    if e.get("toBot") is False or e.get("fromBot"):
        return False
    ent = e.get("lookEntity") if isinstance(e.get("lookEntity"), dict) else None
    pos = e.get("look")
    if not pos and not (ent and ent.get("pos")):
        return False
    look = {"by": e.get("from"), "t": e.get("t") or round(time.time(), 1), "pos": pos, "block": e.get("lookBlock"),
            "entity": ent, "at": e.get("pos"), "held": e.get("held")}
    path = brain_path(data, bid, "scene.json")
    with _LOCK:
        cur = _read(path, {}) or {}
        cur["look"] = look
        _write(path, cur)
    return True


def look_words(e):
    """«смотрит на сундук», «смотрит на Аве» — for the chat line."""
    ent = e.get("lookEntity") if isinstance(e.get("lookEntity"), dict) else None
    if ent and (ent.get("name") or ent.get("code")):
        return "смотрит на " + (person_acc(ent["name"]) if ent.get("name") else
                                accusative(ru_name(ent.get("code"), "entity"), animate=True))
    if e.get("lookBlock"):
        return "смотрит на " + accusative(ru_name(e["lookBlock"], "block"))
    if e.get("look"):
        return "смотрит куда-то"
    return ""


# ---- impressions on the way ----

def _species(what, kind):
    w = str(what or "")
    if kind in ("entity", "trader"):
        return "-".join(w.split("-")[:2])
    return re.sub(r"-(ripe|flowering|empty|unripe|lit|extinct|cold|north|south|east|west|up|down|ud|ns|we|free|"
                  r"snow\d?|normal|\d+)$", "", re.sub(r"-(ripe|flowering|empty|unripe)(-|$)", r"\2", w))


def notability(t, home_d):
    """How worth noticing a thing is (0 — not at all), and how far it lies from home (inside the village fewer things
    are news: its own pens, beds and chests are seen every day)."""
    kind, what, words = t["kind"], str(t["what"]), t.get("words") or ""
    head = what.split("-")[0]
    if kind in ("player", "bot"):
        return 0
    if kind == "trader" or head == "humanoid":
        return 5
    if kind == "entity":
        if head in DANGER:
            return 4
        if head in ("tameddeer",) or home_d < 60:
            return 0
        return 2
    if re.match(r"^(looseores|ore-)", what):
        return 4
    if what.startswith("rawclay"):              # clay out on the surface: pots, bricks, a kiln (20.10 lab: Борислав passed it)
        return 3
    if re.match(r"^(statictranslocator|ruin)", what) or "ruin" in what:
        return 4
    if re.match(r"^(fruittree-foliage|fruittree-branch)", what):
        return 3 if "спел" in words or home_d > 60 else 0
    if what.startswith("fruitingbush"):
        return 3 if "спел" in words else (2 if home_d > 60 else 0)
    if what.startswith("mushroom"):
        return 2
    if re.match(r"^(firepit-lit|fire$|fire-)", what):
        return 2 if home_d > 60 else 0
    if re.match(r"^(chest|trunk|crate|storagevessel|labeledchest)", what):
        return 2 if home_d > 120 else 0
    if re.match(r"^(water|lakeice|saltwater)", what):
        return 1 if home_d > 120 else 0
    if kind == "item":
        return 1 if home_d > 40 else 0
    if what.startswith("crop-") and "поспел" in words:
        return 1 if home_d > 120 else 0
    return 0


def _radius(t):
    return 40 if t["kind"] in ("entity", "trader") else 6 if t["kind"] == "item" else 4


def _forget_after(rec):
    return 3600 if rec.get("k") in ("entity", "trader") else 86400 if rec.get("k") == "item" else 7 * 86400


def impressions_update(data, bid, now=None):
    """One look round: what is new and notable goes to brain/impressions.json as pending words. Returns the new lines.
    The first look of a soul only learns what is round it (no flood of «впервые вижу» for its own yard)."""
    now = now or time.time()
    st = state(data, bid)
    me = _me(st)
    if not me:
        return []
    seen_path, imp_path = brain_path(data, bid, "seen.json"), brain_path(data, bid, "impressions.json")
    sight = st.get("sight")
    if isinstance(sight, list):
        found = things(data, bid, dict(st, players=[]), me)
    else:
        found = [t for t in things(data, bid, st, me) if t["kind"] == "item"]   # no eyes yet: only what lies about
    centre, _ = home_centre(data, bid)
    with _LOCK:
        seen = _read(seen_path, None)
        seen = seen if isinstance(seen, dict) else None
        eyes = isinstance(sight, list)
        first = seen is None or (eyes and not seen.get("eyes"))         # its first look, or its first with eyes
        seen = seen or {}
        recs = [r for r in seen.get("recs") or [] if now - r.get("last", 0) < _forget_after(r)]
        new = []
        for t in found:
            sp = _species(t["what"], t["kind"]) + ("|спелые" if "спел" in (t.get("words") or "") else "")
            rec = next((r for r in recs if r["s"] == sp and math.dist(r["p"], t["pos"]) <= _radius(t)), None)
            if rec:
                rec["last"] = now
                rec["p"] = [round(v) for v in t["pos"]]
                continue
            recs.append({"s": sp, "k": t["kind"], "p": [round(v) for v in t["pos"]], "t": now, "last": now})
            home_d = math.hypot(t["pos"][0] - centre[0], t["pos"][-1] - centre[-1]) if centre else 999
            score = notability(t, home_d)
            if not first and score >= 1:
                new.append((score, t))
        del recs[:-3000]
        _write(seen_path, {"recs": recs, "ts": round(now, 1), "eyes": eyes})
        if not new:
            return []
        new.sort(key=lambda x: (-x[0], x[1]["d"]))
        lines = []
        for score, t in new[:NEW_PER_LOOK]:
            words = t.get("words") or ""
            many = count_words(t.get("n", 1))
            what = t["label"] + (" (%s)" % words if words else "") + (", " + many if many else "")
            where = place_words(data, bid, t["pos"])
            lines.append(what + (" — " + where if where else ""))
        imp = _read(imp_path, {}) or {}
        day = day_key(st)
        if imp.get("day") != day:
            imp["today"] = []
            imp["day"] = day
        for line in lines:
            rec = {"t": round(now, 1), "text": line}
            imp.setdefault("pending", []).append(rec)
            imp.setdefault("today", []).append(rec)
        imp["pending"] = imp["pending"][-PENDING_MAX:]
        imp["today"] = imp["today"][-TODAY_MAX:]
        _write(imp_path, imp)
        return lines


def seen_blocks(data, bid, rx, pos=None, r=None):
    """What this resident's own eyes saw of the blocks of code rx (brain/seen.json, kept a week), nearest to pos first:
    [{"code", "pos": [x, y, z], "t", "d"}] (d: metres from pos, None without pos); within r of pos when r is given.
    24.11 «Тест-100» e9: Савва saw red clay 140 m south-east on his walk, the village knew nothing of it, and his «глина»
    dug from where it had looked before — «уже пробовал(а) и не вышло»."""
    rec = _read(brain_path(data, bid, "seen.json"), None)
    out = []
    for row in (rec.get("recs") if isinstance(rec, dict) else None) or []:
        p = row.get("p") if isinstance(row, dict) else None
        if row.get("k") != "block" or not (isinstance(p, list) and len(p) == 3) or not re.search(rx, str(row.get("s") or "")):
            continue
        d = math.hypot(p[0] - pos[0], p[2] - pos[-1]) if pos else None
        if r is not None and d is not None and d > r:
            continue
        out.append({"code": str(row["s"]).split("|")[0], "pos": [int(v) for v in p], "t": float(row.get("last") or row.get("t") or 0),
                    "d": d})
    out.sort(key=lambda x: (x["d"] if x["d"] is not None else 0, -x["t"]))
    return out


def impressions_take(data, bid):
    """What it saw on its way since its last turn (words), cleared for the next."""
    path = brain_path(data, bid, "impressions.json")
    with _LOCK:
        imp = _read(path, {}) or {}
        out = [r.get("text") for r in imp.get("pending") or [] if r.get("text")]
        if out:
            imp["pending"] = []
            _write(path, imp)
        return out


def impressions_today(data, bid):
    """Everything it noticed today (the game's day), for the evening's thinking over."""
    imp = _read(brain_path(data, bid, "impressions.json"), {}) or {}
    if imp.get("day") and imp.get("day") != day_key(state(data, bid)):
        return []
    return [r.get("text") for r in imp.get("today") or [] if r.get("text")]


# ---- events in words ----

IRREGULAR_INF = {"идёт": "идти", "ищет": "искать", "пашет": "пахать", "жжёт": "жечь", "куёт": "ковать", "ест": "есть",
                 "несёт": "нести", "берёт": "брать", "передаёт": "передавать", "лезет": "лезть", "ждёт": "ждать",
                 "торгуется": "торговаться", "торгует": "торговать", "режет": "резать", "спит": "спать",
                 "моет": "мыть", "пьёт": "пить", "плывёт": "плыть", "печёт": "печь", "даёт": "давать",
                 "встаёт": "вставать", "сидит": "сидеть", "стоит": "стоять", "доит": "доить", "носит": "носить",
                 "кладёт": "класть", "ведёт": "вести", "везёт": "везти", "рубит": "рубить", "сеет": "сеять"}


def infinitive(phrase):
    """«рубит лес» → «рубить лес», «собирает урожай» → «собирать урожай» (the first word only)."""
    words = str(phrase or "").split()
    if not words:
        return ""
    w = words[0]
    if w in IRREGULAR_INF:
        inf = IRREGULAR_INF[w]
    elif w.endswith("ется"):
        inf = w[:-4] + "ться"
    elif w.endswith("ится"):
        inf = w[:-4] + "иться"
    elif w.endswith(("ает", "яет", "еет")):
        inf = w[:-2] + "ть"                 # копает → копать, закаляет → закалять
    elif w.endswith("ует"):
        inf = w[:-3] + "овать"
    elif w.endswith("ит"):
        inf = w + "ь"
    else:
        inf = w
    return " ".join([inf] + words[1:])


def _deed(ev):
    """What the task was, as an infinitive: «рубить лес», or the routine's own label («убрать урожай в погреб»)."""
    msg = str(ev.get("msg") or "")
    m = re.match(r"^([а-яёА-ЯЁ][^:|]{2,60}?):\s", msg)
    if m and not re.search(r"[a-z]{3}", m.group(1)):
        return m.group(1).strip()
    verb = str(ev.get("do") or "")
    step = re.match(r"^\d+\.(\w+):", msg)
    if verb == "seq" and step:
        verb = step.group(1)                    # a chain of the soul's own steps: its first step's deed
    words = doing_map().get(verb)
    if verb == "seq" or not words:
        return "дело"
    return infinitive(words)


def clean(msg, limit=110):
    """An English body message made short and code-free: no coordinates, bag lists, hints or JSON; codes in Russian."""
    s = str(msg or "")
    s = re.split(r";\s*(?:in hand|bag:|next:)|\s*next:|\s*\(give it again|; cargo rules", s)[0]
    s = re.sub(r"\{.*?\}", "", s)
    s = re.sub(r"(?:at|to|from|near|by)?\s*-?\d{5,7}(?:\.\d+)?[ ,]+-?\d{1,3}(?:\.\d+)?[ ,]+-?\d{5,7}(?:\.\d+)?", "", s)
    s = re.sub(r"\b([a-z][a-z0-9]*(?:-[a-z0-9]+)+)\b(?:\s*x(\d+))?",
               lambda m: ru_name(m.group(1)) + ((" (" + count_words(m.group(2)) + ")") if m.group(2) and
                                                count_words(m.group(2)) else ""), s)
    s = re.sub(r"\s+", " ", s).strip(" ;,:.")
    return s[:limit].rsplit(" ", 1)[0] + "…" if len(s) > limit else s


FAR_SIDES = {"east": "восток", "south-east": "юго-восток", "south": "юг", "south-west": "юго-запад", "west": "запад",
             "north-west": "северо-запад", "north": "север", "north-east": "северо-восток"}

FAIL_WORDS = [
    (r"not loaded|did not load", "место далеко — мир там ещё не прогрузился"),
    (r"^nothing ripe|picked nothing", "спелого ничего нет"),
    (r"server restarted", "мир перезапустился посреди дела"),
    (r"server was down|while the server", "приказ пришёл, пока мир спал, и потерялся"),
    (r"nothing to forage", "поблизости нечего собрать"),
    (r"keeps walking away", "не догнать — уходит"),
    (r"stuck on the way", "застрял по дороге"),
    # (20.10 lab: Агафья below a cliff by the lake took these two for «застряла в земле» and dug herself in)
    (r"no way out on foot within \d+ m .*spawn", "к месту, где ты появился(ась), пешком отсюда пути не нашлось (обрыв, "
                                                 "стены или путь слишком длинный) — это не значит, что ты в яме: посмотри, куда "
                                                 "можно идти (around)"),
    (r"no path to .* on foot; steps from my bag", "пешком туда не подняться — круто вверх: обойти стороной или сложить "
                                                  "ступени из блоков земли или камня"),
    (r"^no path|no way out|could not get to|skipped \(no path", "не пройти: путь закрыт"),
    (r"not in the world", "тебя нет в мире"),
    (r"no matching items in the container", "нужных вещей там нет"),
    (r"nothing put", "положить нечего — в сумке нет таких вещей или там нет места"),
    (r"it got away", "добыча ушла"),
    (r"does not get hot enough", "горн не разогреть как надо — нужен уголь и мехи"),
    (r"unfinished (?:work|forestry job)", "прежнее дело не закончено"),
    (r"empty milking container", "нужно пустое ведро для дойки"),
    (r"nothing to eat", "есть нечего"),
    # (the game's «Огниво» is a bow drill: 20.10 lab — «кремень есть, стали нет», a night with no fire for five)
    (r"fire starter or a lit torch|nothing to light|torch or a firestarter",
     "нечем разжечь: нужен горящий факел или огниво — оно из сухой травы и двух палок (craft what=firestarter, help огонь)"),
    (r"firestarter is used up", "огниво истёрлось — нужно новое: сухая трава и две палки (craft what=firestarter)"),
    # (20.10 lab: Ульяна with 48 oak logs in her bag tried the fire seven times — logs are split into firewood first)
    (r"need \d+ firewood", "не хватает топлива — торф (`где торф`, digpeat) горит как дрова; брёвна сначала колют на "
     "дрова топором (firewood n=8); палки в костёр — только если больше нечего (в ямную печь 8 палок идут всегда)"),
    # (21.10 lab: the fire's failures in English — Будимир starved with meat in his bag)
    (r"need \d+ dry grass", "для нового кострища нужна сухая трава — её косят ножом (mow), без ножа не нарезать"),
    (r"no usable existing kitchen firepit", "готового кострища рядом нет — сложить новое: campfire build=true"),
    (r"does not stack with mine", "на этом костре жарится чужое — дождаться или развести свой огонь"),
    (r"nothing raw to roast", "жарить нечего: сырого мяса, рыбы или корней в сумке нет"),
    (r"колоть дрова нечем", "колоть дрова нечем: нужен топор"),
    (r"still burns", "печь ещё горит"),
    (r"holds another workpiece", "там лежит другая заготовка"),
    (r"no forge within", "горна поблизости нет"),
    (r"bag is full", "сумка полна"),
    (r"no matching tree", "по этому месту дерева, которое рубят, нет (плодовое дерево не рубят, срубленное уже срублено — "
     "деревья не пропадают); ближайшее настоящее — в ответе, его место назовёт `find what=tree`"),
    (r"hammer broke", "молоток сломался"),
    (r"axe broke while felling", "топор сломался, пока рубил: ствол стоит, с другим топором — доруби"),
    (r"ready for milking", "некого доить"),
    (r"no wild game", "дичи поблизости нет"),
    (r"no such player or bot", "такого нет в мире"),
    (r"nothing to temper", "отпускать нечего"),
    (r"^no (?:trough|container)", "там нет нужной посуды"),
    (r"dug nothing", "ничего не выкопано"),
    (r"fed nothing", "покормить некого или нечем"),
    (r"not idle", "занят другим"),
    (r"no empty beds", "свободных грядок нет"),
    (r"at most \d+ steps", "слишком длинная цепочка дел"),
    (r"^error", "что-то сломалось в теле"),
]
NOTHING_WORDS = [
    (r"nothing to pick up", "лежащих вещей рядом нет (кремень и камни на земле — не вещи, их собирают: flint, stones)"),
    (r"nothing to forage|foraged nothing", "собрать нечего — спелого рядом нет"),
]
REASON_WORDS = {"no_path": "не пройти", "not_loaded": "место ещё не прогружено", "no_item": "не хватает нужной вещи",
                "blocked": "мешает другое", "busy": "занят другим делом"}
DONE_WORDS = [
    (r"^arrived", "на месте"), (r"^next to (\S+)", r"рядом с \1"), (r"^fed\b", "животные накормлены"),
    (r"^put \d+ items? into", "вещи сложены"), (r"^felled", "деревья срублены"), (r"^picked \d+ ripe", "урожай собран"),
    (r"^\d+ beds: (\d+) ripe", "грядки осмотрены"), (r"^quenched", "закалено"),
    (r"^done in \d+ blows", "поковка готова"),
    (r"^rested by the fire", "отдохнул у огня"), (r"mowed", "трава скошена"), (r"^fresh water", "вода рядом есть"),
    (r"^placed (\d+) of (\d+)", None), (r"^dug \d+ of \d+", "выкопано"), (r"^crafted \d+ (\S+)", None),
    (r"^ate (\S+)", None), (r"^told|^said", ""),
]


STORE_SKIP = re.compile(r"\b\d+\.store: skipped \(nothing put: ([^|;]*)")
STORE_PUT = re.compile(r"\b\d+\.store: put \d+ items?")


def nothing_stored(msg):
    """Why a chain «на склад: …» that ended «done» put nothing into any store (every `store` step skipped), in words, or ''.

    20.11 «Проба» e248: Марфа's `putaway торфяной брикет` (the Russian word, not the code) walked to the store, both its
    `store` steps skipped «nothing like that in my bag», the chain ended «done» and read «Дело — готово: на месте»; the 14 bricks
    stayed in the bag, and she wrote to the overseer that putaway and store «answer готово»."""
    s = str(msg or "")
    skips = STORE_SKIP.findall(s)
    if not s.startswith("на склад") or not skips or STORE_PUT.search(s):
        return ""
    why = skips[0]
    if "nothing like that in my bag" in why:
        return ("такой вещи нет в сумке и руках (имя не то? назови её кодом, как в `bag`, или `putaway <код>`; "
                "может, она уже в складе)")
    if "container is full" in why:
        alt = re.search(r"a store with room nearby: ([^|;]*)", s)
        return "склад полон%s" % ((" — свободный рядом: " + alt.group(1).strip()) if alt else ", свободного рядом нет")
    return clean(why)


def _done_gist(msg):
    s = str(msg or "")
    for pat, word in DONE_WORDS:
        m = re.search(pat, s)
        if not m:
            continue
        if pat.startswith("^placed"):
            # «placed 1 of 1; in hand chest-east»: one chest stood, the next of the bag went to the hand. 23.11 «Проба»
            # e273: Лука heard «поставлено всё», saw «в правой сундук» and took back his true «мой сундук стоит» with a
            # false «я ошибся, он у меня в руке» — what stands and what is in the hand now, said apart.
            n, of = m.group(1), m.group(2)
            if n != of:
                got = "поставлено не всё: %s из %s" % (n, of)
            else:
                got = "поставлено — стоит в мире" if n == "1" else "поставлено всё (%s) — стоит в мире" % n
            hand = re.search(r";\s*in hand ([a-z][a-z0-9-]*)", s)
            if hand and m.group(1) != "0":
                got += "; в руке теперь %s — следующий из сумки, а поставленное стоит" % ru_name(hand.group(1), "item")
            return got
        if pat.startswith("^crafted"):
            return "сделано: " + ru_name(m.group(1), "item")
        if pat.startswith("^ate"):
            return "съедено: " + ru_name(m.group(1).rstrip(";"), "item")
        return m.expand(word) if word else ""
    return ""


def _task_words(ev):
    st = ev.get("state")
    if st in ("accepted", "progress", "ok", "paused", "stopped", None):
        return None
    deed = _deed(ev)
    deed_cap = deed[:1].upper() + deed[1:] if deed != "дело" else "Дело"
    msg = str(ev.get("msg") or "")
    inner = re.split(r"FAILED\s*|skipped\s*", msg)[-1] if re.search(r"FAILED|skipped", msg) else msg
    if st == "started":
        return "Начато: %s." % deed if deed != "дело" else None
    whose = " ".join(str(ev.get("whose") or "").split())     # a take: what and whose it was (social.on_event)
    if st == "done":
        if whose:
            return "%s — готово: %s." % (deed_cap, whose)
        none = nothing_stored(msg)
        if none:
            return "%s — не вышло: на склад ничего не ушло — %s." % (deed_cap, none)
        body = re.sub(r"^(?:[а-яёА-ЯЁ][^:|]*:\s*)?\d+\.\w+:\s*", "", msg)       # «label: 1.goto: arrived …»
        if re.match(r"^(nothing|no )", body):
            # Done with nothing done is no «готово» (20.10 lab ab: Никита heard «Подбирать — готово» for «nothing to
            # pick up» and thought the flint went into his bag and vanished)
            why = next((w for pat, w in NOTHING_WORDS if re.search(pat, body)), None) or clean(body)
            return "%s — ничего: %s." % (deed_cap, why)
        gist = _done_gist(body)
        return "%s — готово%s." % (deed_cap, ": " + gist if gist else "")
    if st == "failed":
        why = next((w for pat, w in FAIL_WORDS if re.search(pat, inner, re.I)), None)
        if not why:
            why = REASON_WORDS.get(ev.get("reason"))
            detail = clean(inner)
            # (no_item too: «не хватает нужной вещи» alone — 21.10 lab, Никита twice at the kiln asking «блоков или подпорок?»
            # while the body said «I lack drygrass 0/10»)
            if detail and re.search(r"[a-zа-яё]{3}", detail, re.I) and (not why or ev.get("reason") in ("other", "no_item")):
                why = (why + " — " if why else "") + detail
        far = re.search(r"it is (\d+) m off to the ([a-z-]+): too far", inner)
        if far:
            # (21.10 lab: Будимир set off to Марфа's fire «шагах в ста» — she was 2.4 km off, and he heard «путь закрыт»)
            why = (why or "не пройти") + " — это в %s шагах на %s: за один переход не дойти, только походом" % (
                far.group(1), FAR_SIDES.get(far.group(2), far.group(2)))
        return "%s — не вышло: %s%s." % (deed_cap, why or "не получилось", " (до того %s)" % whose if whose else "")
    return None


DEATH = {"Hunger": "от голода", "Suffocation": "задохнувшись", "Fire": "в огне", "Frost": "от мороза",
         "Gravity": "разбившись при падении", "Drown": "утонув", "Poison": "от яда", "Crushing": "раздавленным"}


def _body_words(msg):
    s = str(msg or "")
    m = re.match(r"^ate ([^;]+)", s)
    if m:
        return "Съедено: %s." % ru_name(m.group(1).strip(), "item")
    if s.startswith("hungry"):
        return "Живот сводит от голода, а своей еды в сумке нет."
    m = re.match(r"^the bot died \(([^)]*)\)", s)
    if m:
        why = m.group(1)
        by = re.search(r"by (\S+)", why)
        cause = ("напал " + ru_name(by.group(1), "entity")) if by else DEATH.get(why.split()[0] if why else "", "")
        # its thrown spears and arrows lying near (src/Body.cs): pickup there takes them with the rest
        thrown = re.search(r"thrown and lying near: ([^(;]+)", s)
        weapons = ", ".join(ru_name(w.split(" x")[0].strip(), "item") for w in thrown.group(1).split(",")) if thrown else ""
        return "Тело погибло%s. Вещи остались там, где оно упало%s; скоро снова очнёшься." % (
            (" — " + cause) if cause else "",
            (", рядом лежит и брошенное: %s — `pickup` там подберёт и его" % weapons) if weapons else "")
    if "came back to life" in s:
        return "Жизнь вернулась: ты снова в мире."
    if s.startswith("stepped out of the fire"):        # Wounds.cs FireStepTick (07.11 «Брод» №38)
        return "Обожглась/обжёгся о костёр и шагнул(а) из огня. У огня держись в шаге от него, не вплотную."
    m = re.match(r"^got (\d+) (\S+) from ([^;]+)", s)
    if m:
        many = count_words(m.group(1))
        return "От %s получено: %s%s." % (person_gen(m.group(3).strip()), ru_name(m.group(2), "item"),
                                          (", " + many) if many else "")
    return None


NOTICE = {"placed": "%s ставит %s", "broke": "%s ломает %s", "item": "%s бросает на землю %s"}

FIGHT_END = {"killed": "%s убит(а)", "died": "%s убил(а) тебя", "gone": "%s ушёл(ла)", "unreachable": "%s ушёл(ла) туда, где не достать",
             "long": "%s всё ещё рядом после трёх минут боя", "broke": "бой оборвался (%s)",
             "long unsafe": "биться стало небезопасно, а оторваться не вышло — %s всё ещё преследует тебя, это не победа",
             "retreated": "биться стало небезопасно — ты ушёл(ла) от врага (%s), это не победа: снова на него так же не нападать"}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    return ("%d" % f) if f == int(f) else ("%.1f" % f).replace(".", ",")


def _retreat_words(ev):
    """{"type": "fight", "retreat": true} (Defense.cs, e186): a beast stronger than the body struck it — the body steps out of
    its reach instead of a fight it loses; said plainly, with what to do («баран бодается — к загону пока не подходить»)."""
    beast = creature_words(ev.get("by"), short=True) if ev.get("by") else "зверь"     # (with its danger: e10)
    hp, top = ev.get("hp"), ev.get("hpMax")
    health = (", здоровье %s из %s" % (round(float(hp), 1), round(float(top), 1))) if hp is not None and top else ""
    blow = (" (бьёт по %s)" % _num(ev["blow"])) if ev.get("blow") else ""
    chase = ev.get("chase")
    reach = "кто ударит его или его стадо, на того кидается" + ((" и гонит до %s шагов" % _num(chase)) if chase else "")
    if ev.get("state") == "start":
        return "%s %s — сильнее тебя%s: тело отходит из его досягаемости, дело бросает%s." % (
            beast[:1].upper() + beast[1:], "кинулся(ась) на тебя" if ev.get("charged") else "ударил(а) тебя", blow, health)
    if ev.get("result") == "died":
        return "%s убил(а) тебя, пока ты отходил(а)." % (beast[:1].upper() + beast[1:])
    return ("%s сильнее тебя%s — ты отошёл(шла) из его досягаемости%s. Не трогать его и к нему пока не подходить: %s; с тем, "
            "что у тебя в руках, его не одолеть (только металлическим копьём издали, здоровым и сытым, или оставить в покое)." % (
                beast[:1].upper() + beast[1:], blow, health, reach))


def _fight_with(code):
    return "голыми руками" if not code or code == "hands" else ru_name(code, "item")


def _fight_words(ev):
    """{"type": "fight"} (Defense.cs): the body turned on a creature that struck it (or on one that set on a neighbour)."""
    if ev.get("retreat"):
        return _retreat_words(ev)
    beast = creature_words(ev.get("by"), short=True) if ev.get("by") else "зверь"     # (with its danger: e10)
    helping = ev.get("helping")
    hp, top = ev.get("hp"), ev.get("hpMax")
    health = (", здоровье %s из %s" % (round(float(hp), 1), round(float(top), 1))) if hp is not None and top else ""
    if ev.get("state") == "start" and ev.get("hostile"):
        # a wary village drives a player off (src/Wary.cs): why the body went at him
        why = {"struck": "%s бьёт тебя нарочно — ты бьёшь в ответ",
               "theft": "%s у тебя на глазах обокрал(а) деревню — ты гонишь вора",
               "harm": "%s у тебя на глазах вредит деревне — ты гонишь его прочь",
               "near": "%s, которого ты не терпишь, не ушёл после твоего слова — ты гонишь его",
               "help": "%s бьётся с твоим соседом (%s) — ты пришёл(ла) на помощь"}.get(ev["hostile"], "ты гонишь %s прочь")
        who = ev.get("by") or "игрок"
        text = why % ((who, helping or "сосед") if ev["hostile"] == "help" else (who,))
        return "%s (%s)%s. Тело гонит его, пока не уйдёт подальше; не у места появления мира." % (
            text, _fight_with(ev.get("with")), health)
    if ev.get("state") == "start":
        if helping:
            return "На %s напал(а) %s — ты бьёшь его (%s)%s." % (helping, beast, _fight_with(ev.get("with")), health)
        return "На тебя напал(а) %s — ты повернулся(ась) и бьёшь (%s)%s." % (beast, _fight_with(ev.get("with")), health)
    res = ev.get("result") or "broke"
    if res == "long" and ev.get("unsafe"):      # CombatSafety.cs: the getaway timed out (45 s), not the fight
        res = "long unsafe"
    end = FIGHT_END.get(res, FIGHT_END["broke"]) % beast
    who = ("Бой за %s: " % helping) if helping else "Бой: "
    parts = ["ударов попало %s из %s" % (ev.get("hits", 0), ev.get("blows", 0))]
    if (ev.get("group") or 0) > 1:
        parts.append("на тебя шли сразу %d" % int(ev["group"]))
    if ev.get("helpers"):
        parts.append("помогали " + ", ".join(ev["helpers"]))
    tail = ""
    if ev.get("carcass"):
        tail = " Туша #%s лежит там (hunt animal=%s — разделать)." % (ev["carcass"], ev["carcass"])
    return "%s%s (%s)%s.%s" % (who, end, "; ".join(parts), health, tail)


DANGER_NEAR = 96          # m: the village's dangerous places told when this near (claudebots/dangers.json, Beasts.cs)
DANGER_MOST = 2


def danger_words(data, bid, me):
    """The village's dangerous beasts near the body (Beasts.cs NoteDanger, e186): one that struck a resident lately, or was met
    angry where a walk was going; each «… — не трогать и туда пока не подходить», nearest first, at most DANGER_MOST."""
    if not me:
        return ""
    led = _cached(os.path.join(data, "claudebots", "dangers.json"), {}) or {}
    now = time.time()
    near = []
    for o in led.get("places") or []:
        at = _pos(o.get("at"))
        if not at or float(o.get("until") or 0) < now:
            continue
        d = math.hypot(at[0] - me[0], at[2] - me[2])
        if d <= DANGER_NEAR:
            near.append((d, at, o))
    near.sort(key=lambda x: x[0])
    out = []
    for d, at, o in near[:DANGER_MOST]:
        beast = ru_name(o.get("by"), "entity") if o.get("by") else "зверь"
        named = place_words(data, bid, at)
        where = ("%s (%s)" % (named, where_words(me, at)) if d > 6 else named) if named else where_words(me, at)
        struck = o.get("how") == "struck"
        how = ("бил(а) %s" % (person_acc(o["who"]) if o.get("who") else "жителей")) if struck else "разъярён(а)"
        chase = o.get("chase")
        mins = max(1, int((float(o.get("until") or now) - now) // 60))
        out.append("%s %s %s%s — не трогать и туда пока не подходить: кто ударит его или его стадо, на того кидается%s "
                   "(ещё ~%d мин)" % (
                       beast[:1].upper() + beast[1:], where, how, (", бьёт по " + _num(o["blow"])) if o.get("blow") else "",
                       (" и гонит до %s шагов" % _num(chase)) if chase else "", mins))
    return ("Опасно: " + "; ".join(out)) if out else ""


def fight_words(st):
    """The fight now, or the last one within ten minutes, from the state (Defense.cs FightJson), for «Сейчас»."""
    b = st.get("bot") or {}
    f = b.get("fight")
    if f:
        beast = ru_name(f.get("by"), "entity") if f.get("by") else "зверь"
        d = f.get("d")
        where = (" (%s)" % dist_words(float(d))) if isinstance(d, (int, float)) else ""
        if f.get("retreat"):
            return "%s сильнее тебя%s — ты отходишь из его досягаемости" % (beast[:1].upper() + beast[1:], where)
        if f.get("helping"):
            return "Ты бьёшься с %s%s: он напал на %s" % (beast, where, f["helping"])
        many = ", всего на тебя идут %d" % int(f["group"]) if (f.get("group") or 0) > 1 else ""
        return "На тебя напал(а) %s%s%s — ты бьёшься (%s)" % (beast, where, many, _fight_with(f.get("with")))
    last = b.get("lastFight")
    if last and time.time() - float(last.get("t") or 0) < 600:
        beast = ru_name(last.get("by"), "entity") if last.get("by") else "зверь"
        res = last.get("result")
        if last.get("retreat") and res != "died":
            return "Недавно %s ударил(а) тебя и оказался(ась) сильнее — ты отошёл(шла); к нему пока не подходить" % beast
        end = {"killed": "убит(а)", "died": "ты погиб(ла)", "gone": "ушёл(ла)", "unreachable": "ушёл(ла) туда, где не достать",
               "long": "так и бродит рядом",
               "retreated": "биться стало небезопасно, ты ушёл(ла); снова так же не нападать"}.get(res, "бой оборвался")
        if res == "long" and last.get("unsafe"):
            end = "биться стало небезопасно, а оторваться не вышло; снова так же не нападать"
        whose = ("на %s напал(а) %s" % (last["helping"], beast)) if last.get("helping") else ("на тебя напал(а) %s" % beast)
        return "Недавно %s — %s%s" % (whose, end, ", туша лежит неподалёку" if last.get("carcass") else "")
    return ""


def _held_words(text):
    """«3 stick, 2 rot» (StoreJournal.cs ItemsText: n code) in words: «палка ×3, гниль ×2»."""
    out = []
    for part in str(text).split(", "):
        n, _, code = part.partition(" ")
        out.append("%s ×%s" % (ru_name(code, "item") or code, n) if n.isdigit() and code else part)
    return ", ".join(out)


DEATH_CAUSE = {"Hunger": "от голода", "Suffocation": "задохнулся(лась)", "Fire": "в огне", "Poison": "от яда"}
DEATH_SOURCE = {"Fall": "разбился(лась), упав", "Drown": "утонул(а)"}


def witness_words(ev):
    """What a resident saw or heard of a neighbour's death or of a blow at one (Witness.cs, docs/witnesses.md): seen — who,
    what happened, by whom if the striker was seen too; heard — only that something happened there."""
    what, who, by = ev.get("what"), ev.get("who"), ev.get("by")
    d = ev.get("d")
    where = dist_words(float(d)) if isinstance(d, (int, float)) else "рядом"
    p = ev.get("pos") if isinstance(ev.get("pos"), list) and len(ev.get("pos")) == 3 else None
    at = " (место: %s)" % ",".join(str(int(round(float(v)))) for v in p) if p else ""
    if by and ev.get("player"):
        striker = "%s (игрок)" % by
    elif by:                                    # a beast: its name in Russian («Rooster» → петух)
        beast = ru_name(ev.get("byCode"), "entity") if ev.get("byCode") else ""
        striker = (beast[:1].upper() + beast[1:]) if beast else by
    else:
        striker = ""
    if what == "death":
        if not ev.get("seen"):
            return "Неподалёку (%s) кто-то вскрикнул и затих — что там случилось, ты не видел(а)%s." % (where, at)
        if striker:
            how = "%s убил(а) %s" % (striker, person_acc(who) or "жителя")
        elif ev.get("byUnseen"):
            how = "%s убит(а) — кем, ты не разглядел(а)" % (who or "Житель")
        else:
            cause = DEATH_SOURCE.get(str(ev.get("source") or "")) or DEATH_CAUSE.get(str(ev.get("cause") or "")) or "упал(а) и не встал(а)"
            how = "%s %s" % (who or "Житель", cause)
        return "Ты видел(а) своими глазами (%s): %s. Вещи погибшего остались лежать там, где он(а) упал(а)%s." % (where, how, at)
    if not ev.get("seen"):
        return "Неподалёку (%s) шум драки — кого-то бьют, кого и кто, ты не видел(а)%s." % (where, at)
    victim = person_acc(who) or "жителя"
    hurt = " — %s едва держится на ногах" % who if isinstance(ev.get("hpShare"), (int, float)) and ev["hpShare"] < 0.35 else ""
    if ev.get("repeated"):
        blows = ev.get("blows")
        many = " (ударов: %s)" % blows if isinstance(blows, int) and blows >= 2 else ""
        if striker:
            return "Ты видел(а) (%s): %s снова и снова бьёт %s%s — это нападение%s." % (where, striker, victim, many, hurt)
        return "Ты видел(а) (%s): кто-то бьёт %s%s — кто, не разглядел(а)%s." % (where, victim, many, hurt)
    if striker:
        return "Ты видел(а) (%s): %s задел(а) %s — один удар, может, случайно%s." % (where, striker, victim, hurt)
    return "Ты видел(а) (%s): кто-то задел %s — кто, не разглядел(а)%s." % (where, victim, hurt)


CALM_WORDS = "первым не нападёт"


def _calm_beast(data, code, hostile=False):
    """A beast that bites, in a world where beasts start no fight with a resident (worldfacts.peaceful): the fact goes
    right by the beast's name. 22.11 «Проба»: the persona's words on it stood a hundred lines from «волк — в шестидесяти
    шагах», and residents dropped the hunt, the felling and a neighbour's errand at the sight of it, night after night."""
    if not data or not (hostile or str(code or "").split(":")[-1].split("-")[0] in DANGER):
        return False
    try:
        import worldfacts
        return worldfacts.peaceful(data)
    except Exception:      # noqa: BLE001
        return False


def _notice_words(ev, data=None):
    what, by = ev.get("what"), ev.get("by")
    thing = ru_name(ev.get("code"), "entity" if what == "creature" else "block") if ev.get("code") else ""
    d = ev.get("d")
    where = dist_words(float(d)) if isinstance(d, (int, float)) else ""
    tail = (" — " + where) if where else ""
    spilled = ("; из него высыпалось: %s" % _held_words(ev.get("held"))) if isinstance(ev.get("held"), str) and ev.get("held") else ""
    if ev.get("household"):
        # the field ripe or withered, the pen's young, dead or missing, rot, a store shorter, the storm (Household.cs)
        import household
        return household.words(ev)
    if what in ("store", "broke_store"):
        # a player at a store that this resident saw from outside (StoreJournal.cs StoreSeen): who rummaged where — what
        # was taken it cannot see; it finds out only when it opens that store itself (store_look, storelook.py)
        import worldlog
        if ev.get("unseen"):                    # it saw the store, not who stood at it
            by = "Кто-то (кто — ты не разглядел(а))"
        if what == "broke_store":
            return "%s разбил(а) %s%s." % (by or "Кто-то", worldlog._where(ev), tail)
        return "%s копался(лась) в хранилище (%s)%s — что взял(а) или положил(а), со стороны не видно." % (
            by or "Кто-то", worldlog._where(ev), tail)
    if what == "store_look":
        import storelook
        return storelook.words(ev)
    if what in ("death", "hit"):
        return witness_words(ev)
    if ev.get("far") and what in ("placed", "broke"):
        # in the resident's village, out of its sight (StoreJournal.cs PlaceAt): what changed and where, not who
        verb = "поставили" if what == "placed" else "сломали"
        return "В деревне %s %s%s%s." % (verb, accusative(thing) or "что-то", tail, spilled)
    if what in NOTICE and by:
        return (NOTICE[what] % (by, accusative(thing) or "что-то")) + tail + spilled + "."
    if what == "placed":
        return "Рядом поставили %s%s." % (accusative(thing) or "что-то", tail)
    if what == "broke":
        return "Рядом сломали %s%s." % (accusative(thing) or "что-то", tail)
    if what == "worn":
        # (25.10 Железный Брод: Забава's flint hoe wore out at the 40th cell — the village looked for a lost hoe)
        return "Твой инструмент сломался от износа: %s — нужен новый." % (ru_name(ev.get("code"), "item") or "инструмент")
    if what == "item":
        return "На землю упала вещь: %s%s." % (thing or "что-то", tail)
    if what == "creature":
        calm = " (%s)" % CALM_WORDS if _calm_beast(data, ev.get("code"), bool(ev.get("hostile"))) else ""
        return "Рядом зверь: %s%s%s." % (thing or "кто-то", tail, calm)
    if what == "trader":
        return "Неподалёку торговец%s%s." % ((" " + by) if by and "торгов" not in str(by).lower() else "", tail)
    if what == "fire":
        return "Рядом горит огонь%s%s." % ((": " + thing) if thing and thing != "горящий костёр" else "", tail)
    if what == "arrive":
        return "Подходит %s%s." % (by or "кто-то", tail)
    if what == "ready":
        # a pit kiln fired, a charcoal pit burnt down — of its own or of a neighbour (Ready.cs, 23.10 iron lab)
        p = ev.get("pos") if isinstance(ev.get("pos"), list) and len(ev.get("pos")) == 3 else None
        at = ",".join(str(v) for v in p) if p else ""
        own = bool(ev.get("mine"))
        items = ev.get("items") or ""
        if ev.get("work") == "kiln":
            whose = "твоя ямная печь" if own else "ямная печь, что разжёг %s," % (by or "сосед")
            if ev.get("state") == "ready":
                return "Обжиг готов: %s у %s — внутри %s. Забрать: kiln take=true at=%s." % (whose, at, items, at)
            return "Не обожглось: %s у %s погасла (дождь или снег?). Разжечь снова: kiln at=%s." % (whose, at, at)
        whose = "твоя угольная яма" if own else "угольная яма, что разжёг %s," % (by or "сосед")
        if ev.get("state") == "ready":
            return "Уголь готов: %s у %s прогорела — %s. Выкопать: яма выкопать at=%s." % (whose, at, items, at)
        return "Угля нет: %s у %s выгорела дотла (щель в засыпке?)." % (whose, at)
    return ("%s рядом: %s%s." % (by, thing, tail)) if by and thing else None


HANDLED = {"stop": "тело уже остановилось", "wait": "тело уже ждёт на месте", "follow": "ты уже идёшь следом",
           "come": "ты уже идёшь к нему", "refused": "ты уже отказал", "pay": "сделка уже оплачена",
           "decline": "от сделки ты уже отказался", "cold": "с ним ты не разговариваешь",
           "unload": "сумку уже разгружает распорядок: ненужное — на склад, нужное остаётся"}


# 12.11: the elder's word is a mechanic, not a script — who speaks, how an errand becomes a goal the body does
# not drop, how to refuse it (occupation.refuse: the elder reads the reason in claudebots/elder-goals.jsonl).
ELDER_WORDS = ("это %(who)s, староста твоей деревни «%(village)s». Поручение старосты принять — целью: хочу <цель> [N] да "
               "от=%(who)s или занятие <что> [минут] 'почему' от=%(who)s; такую цель тело ведёт до конца и само не "
               "снимает. Каждое поручение само по себе: отмена одного («забудь про X») снимает только X, другие "
               "поручения старосты остаются. Отказаться — цель отказ '<почему>' (причину староста прочтёт). Что в "
               "деревне — «люди»")
# (14.11 «Проба»: the elder «лука иди добывай палки быстро», then «забудь про эти формы» — Лука dropped the sticks too
# («раз формы отменяешь, палки для их обжига не нужны»), and the elder had to say «иди за палками» again.)


def _chat_words(e):
    who = e.get("from") or "кто-то"
    if e.get("via") == "panel":
        # The admin's line from the panel: «админ», never the nickname typed in the panel's «from» (20.10: «боты
        # должны просто понимать, это сообщение от админа или нет, без упоминания ников»)
        who = "Админ"
    ctx = ["из уголка админа"] if e.get("via") == "panel" else []
    d = e.get("dist")
    far = isinstance(d, (int, float)) and d > 64
    # Far: which way and how far, when the hearer's place was noted (brains.take) — «издалека» alone sent Будимир round
    # for a day after a voice 500 m off.
    away = ""
    if far and isinstance(e.get("pos"), list) and isinstance(e.get("herePos"), list):
        away = ", издалека — %s" % where_words(e["herePos"], e["pos"])
    if e.get("tab") or e.get("private") or e.get("why") == "private":
        ctx.append("лично тебе" + (away or (", издалека" if far else "")))
    elif e.get("why") == "place" or (e.get("place") is not None and not e.get("tab")):
        ctx.append("в чате «%s»" % (e.get("placeName") or e.get("place") or "деревни"))
    if isinstance(d, (int, float)) and not far and not any(c.startswith("издалека") for c in ctx):
        ctx.append(dist_words(float(d)))
    elif far and not any("издалека" in c for c in ctx):
        ctx.append(away[2:] if away else "издалека")
    if not far:
        lw = look_words(e)
        if lw:
            ctx.append(lw + " — [взгляд]")
        if e.get("held"):
            ctx.append("в руке " + ru_name(e["held"], "item"))
    if e.get("toBot") and e.get("why") == "maybe":
        ctx.append("не по имени — может, и не тебе")
    elif e.get("toBot") and e.get("why") == "group":
        ctx.append("всем жителям")
    elif e.get("overseer"):                 # e64: «смотрящий, …» — the overseer's, passed to it
        ctx.append("это смотрителю, не тебе — ему передано; за него не отвечай")
    elif e.get("toBot") is False and not e.get("fromBot"):
        # e14: whom it is for — brains._elder_all (they look at, go on talking with, answer that one)
        to = str(e.get("elderTo") or "")
        if to and e.get("elderHow") == "look":
            ctx.append("говорит не тебе — смотрит на " + person_acc(to))
        elif to:
            # 24.11 «Проба»: «говорит не тебе» alone, with a name in the line, was read as «ты помощник» — say whom it was said to
            ctx.append("сказано %s, не тебе — поручение его/её, не бери; можешь предложить помощь" % person_dat(to)
                       + (" (только что спросил(а))" if e.get("elderHow") == "asked" else
                          " (разговор с ним/ней идёт)" if e.get("elderHow") in ("talk", "other") else ""))
        else:
            ctx.append("говорит не тебе")
    elif e.get("toBot") is False and e.get("fromBot") and e.get("elderTo"):
        # e57: a neighbour aloud calls another first; this one is only named in the line
        ctx.append("говорит не тебе — зовёт %s, ты только упомянут(а)" % e["elderTo"])
    elif e.get("toBot") and e.get("why") in ("look", "asked", "talk") and not e.get("fromBot"):
        ctx.append({"look": "без имени — смотрит на тебя", "asked": "без имени — ответ на твой вопрос",
                    "talk": "без имени — продолжает разговор с тобой"}[e["why"]])
    if e.get("fromBot") and e.get("aloud"):
        ctx.append("вслух рядом")
    if e.get("elderBot"):
        # 17.11 (решение 6): житель, которого админ сделал головой деревни, при правлении «староста ведёт» — его слово
        # слово деревни, как слово игрока-старосты
        ctx.append("это %s, староста твоей деревни «%s» (житель; его слово — слово деревни, поручение возьми целью)"
                   % (who, e["elderBot"]) if e.get("toBot") is not False else
                   "это %s, староста твоей деревни «%s» — не тебе" % (who, e["elderBot"]))
    if e.get("elderFree"):
        ctx.append("это %s, староста твоей деревни «%s»; деревня живёт «каждый сам»: его слово — просьба соседа, не приказ; "
                   "берёшь ли — решаешь сам(а)" % (who, e["elderFree"]))
    if e.get("elder") and e.get("toBot") is False:
        ctx.append("это %s, староста твоей деревни «%s»" % (who, e["elder"]))
    elif e.get("elder"):
        # 10.11: the player is the elder of my village — their word is the village's (brains._mark_elder)
        ctx.append(ELDER_WORDS % {"who": who, "village": e["elder"]})
        if e.get("elderAll"):               # (11.11: no name — for every resident near; one short answer, not a neighbour's)
            ctx.append("без имени — всем жителям рядом" + ("" if e.get("ack") is not None else "; соседи слышат и отвечают тоже"))
        if e.get("elderWord"):              # (e3: «передай всем, что …» — written for the whole village)
            ctx.append("это слово всей деревне — записано словом старосты №%s, его видят все жители" % e["elderWord"])
    if e.get("elder") and e.get("toBot") and e.get("merged"):
        ctx.append("%s строк подряд склеены: это ОДНО слово старосты, читай целиком" % e["merged"])
    if e.get("elder") and e.get("toBot") and e.get("errand"):
        ctx.append("это поручение из %s этапов, записано: «Поручение старосты» в главной цели — веди по этапам (этапы)" % e["errand"])
    if e.get("elder") and e.get("toBot") and e.get("come"):
        # 13.11 «Проба» «Зарево» (gather.py): «подойдите ко мне» — «наколю и приду» не было ходьбой
        ctx.append({"started": "зовёт прийти к нему: ты уже идёшь (код начал ходьбу) — не обещай «приду», ты в пути; "
                               "брошенное дело потом продолжится",
                    "near": "зовёт прийти к нему: ты уже рядом",
                    "no": "зовёт прийти к нему, но ходьба не началась (%s) — пойди сам, когда сможешь (go %s), или скажи, "
                          "почему нет" % (e.get("comeWhy") or "?", who),
                    "lead": "зовёт идти за ним: ты уже идёшь следом (код начал follow на несколько минут) — не обещай «иду», "
                            "ты в пути; брошенное дело потом продолжится",
                    "leadNo": "зовёт идти за ним, но ходьба не началась (%s) — пойди следом сам (follow %s), когда сможешь, "
                              "или скажи, почему нет" % (e.get("comeWhy") or "?", who)}.get(e["come"], ""))
    if e.get("elder") and e.get("toBot") and e.get("ack") is not None:
        # (один отвечает вслух за всех, остальные молчат: не пять одинаковых «поняли»)
        ctx.append("соседи слышали тоже: отвечаешь ему вслух за всех ТЫ — одна короткая строка своими словами (say to=near), "
                   "остальные молчат" if e["ack"] else
                   "вслух за всех отвечает %s — ты молчишь (без «слушаю» и «понял»), делаешь, что сказано" % e.get("ackBy"))
    if e.get("elder") and e.get("toBot") and e.get("level"):
        ctx.append(e["level"])              # (levelwork.elder_word, 15.11: the levelling begun, or what is missing)
    if e.get("elder") and e.get("toBot") and e.get("kiln"):
        ctx.append(e["kiln"])               # (kilnsite.elder_word, 15.11: «здесь печная» — the firing zone entered, or why not)
    if e.get("elder") and e.get("toBot") and e.get("centre"):
        ctx.append("говорит, где будет середина деревни: задать её может только он, стоя на месте: /деревня здесь "
                   "[название] — скажи ему это строкой (кто отвечает за всех) и не начинай там стройку сам")
    if e.get("wary"):                       # a wary server (wary.py, src/Wary.cs): how it and its village stand with him
        try:
            import wary
            ctx.append(wary.standing_words(e))
        except Exception:      # noqa: BLE001
            pass
    if e.get("cold") or e.get("handled") == "cold":
        ctx.append(HANDLED["cold"])
    elif e.get("handled"):
        ctx.append(HANDLED.get(e["handled"], ""))
    ctx = [c for c in ctx if c]
    return "%s%s: «%s»" % (who, " (%s)" % ", ".join(ctx) if ctx else "", str(e.get("text") or "").strip())


def _say_words(e):
    text = str(e.get("text") or "").strip()
    if e.get("to"):
        return "Твои слова для %s: «%s»" % (e["to"], text)
    if e.get("placeName") or e.get("place"):
        return "Твои слова в чате «%s»: «%s»" % (e.get("placeName") or e.get("place"), text)
    heard = [h for h in e.get("heard") or [] if h] + [p for p in e.get("players") or [] if p]
    return "Твои слова вслух%s: «%s»" % (" (слышали: %s)" % ", ".join(dict.fromkeys(heard)) if heard else "", text)


def _deal_words(e):
    d = e.get("deal") or {}
    if e.get("event") == "refused":             # the body said nothing for the soul (Talk.DealAnswer): why, in words
        return "%s — про сделку: %s. Ответь сам, если хочешь." % (e.get("player") or "Кто-то", clean(e.get("why"), 120))
    if e.get("event") == "tradeShown":          # a player looks at what it sells and wants (Deals.cs)
        return "%s смотрит, что у тебя на обмен (%s)." % (e.get("player") or "Кто-то", e.get("repLevel") or "незнакомец")
    if e.get("event") == "bought":
        w = e.get("want") or {}
        return "Сделка: %s принёс(ла) то, что ты просил — %s." % (
            e.get("player") or "кто-то", w.get("text") or ru_name(w.get("what"), "item"))
    price = ", ".join(ru_name(p.get("what"), "item") + (" (%s)" % count_words(p.get("n")) if count_words(p.get("n"))
                                                         else "") for p in d.get("price") or [])
    states = {"offered": "предложена", "paid": "оплачена", "stopped": "отменена", "done": "выполнена",
              "failed": "сорвалась", "accepted": "принята"}
    return "Сделка с %s %s: %s%s." % (d.get("player") or "кем-то", states.get(e.get("event"), "изменилась"),
                                       str(d.get("text") or "").strip() or "без слов",
                                       "; цена — " + price if price else "")


WARY_WHY = {"took from our store": "кража из склада деревни", "broke our store": "разбил склад деревни",
            "broke our building": "ломает постройку деревни", "struck our animal": "бил скотину деревни",
            "killed our animal": "убил скотину деревни", "shot me": "выстрел в тебя",
            "did not pay": "не заплатил за взятое",
            "paid after all": "всё-таки заплатил"}      # (src/Wary.cs, pricelist.py: a wary server's misdeeds)


def _rep_why(why):
    s = str(why or "")
    m = re.match(r"gave me (\d+) (\S+)", s)
    if m:
        return "подарок: " + ru_name(m.group(2), "item")
    m = re.match(r"brought me (.+)", s)
    if m:
        return "принесли то, что ты просил"
    if s == "hit me":
        return "удар"
    m = re.match(r"(.+?)(?: \((.+) told\))?$", s)
    if m and m.group(1) in WARY_WHY:
        return WARY_WHY[m.group(1)] + (" — %s видел(а)" % m.group(2) if m.group(2) else "")
    m = re.match(r"hit me \((.+) told\)$", s)
    if m:
        return "ударил(а) %s — тот рассказал" % person_acc(m.group(1))
    m = re.match(r"hit (.+)", s)
    if m:
        return "ударили " + m.group(1)
    return clean(s, 60) if s else ""


def event_words(ev, data=None):
    """An events.jsonl line as the soul hears it, in Russian words; None for what is noise to it. data: the server's
    folder, for what the world's switches change in the words (a beast that starts no fight)."""
    e = ev or {}
    kind = e.get("type") or e.get("kind")
    import internalroles
    if kind == "internal" or internalroles.notice(e):
        # (e258: no word «заметка» — a resident retold it; the body of the note without its wrapper)
        return "Тихое указание (не разговор; сделай, не пересказывая и не называя его): " + internalroles.strip_note(e.get("text"))
    if kind == "chat":
        return _chat_words(e)
    if kind == "task":
        return _task_words(e)
    if kind == "notice":
        return _notice_words(e, data)
    if kind == "say":
        return _say_words(e)
    if kind == "gift":
        many = count_words(e.get("n"))
        if e.get("returned"):                   # (soul mode: no canned words — the bag was full, it went back)
            return "%s хотел(а) отдать тебе %s, но сумка полна — вещь вернулась." % (
                e.get("from") or "Кто-то", ru_name(e.get("what"), "item"))
        return "Подарок от %s: %s%s." % (person_gen(e.get("from")), ru_name(e.get("what"), "item"),
                                         (", " + many) if many else "")
    if kind == "deal":
        return _deal_words(e)
    if kind == "wary":                          # src/Wary.cs: a misdeed is told by its "rep" event; the warning is the body's own
        if e.get("kind") == "warn":
            return "%s, которого ты не терпишь, подошёл близко — ты велел(а) ему уйти; не уйдёт — тело прогонит его." % (
                e.get("player") or "Кто-то")
        return None
    if kind == "rep":
        delta = e.get("delta") or 0
        why = _rep_why(e.get("why"))
        if why and (str(e.get("why") or "").split(" (")[0] in WARY_WHY or re.match(r"hit me \(.+ told\)$", str(e.get("why")))):
            return "Ты теперь %s к %s: %s." % ("теплее" if delta > 0 else "холоднее", person_dat(e.get("player") or "кому-то"), why)
        return "%s теперь относится к тебе %s%s." % (e.get("player") or "Кто-то", "теплее" if delta > 0 else "холоднее",
                                                     " (%s)" % why if why else "")
    if kind == "tab":
        return "%s открыл(а) с тобой личный разговор." % (e.get("from") or "Кто-то")
    if kind == "hurt":                          # the body hurt (eng-zima: {"type": "hurt", by, dmg, hp, hpMax, more})
        by = str(e.get("by") or "")
        who = {"fall": "падение", "hunger": "голод", "drown": "вода", "fire": "огонь", "": "что-то"}.get(by) or (
            creature_words(by, short=True) if re.match(r"^[a-z][a-z0-9-]*$", by) else by)
        hp, top = e.get("hp"), e.get("hpMax")
        if (by == "fire" or str(e.get("kind") or "").lower() == "fire") and str(e.get("source") or "") == "Internal":
            # 07.11 «Брод» №40: Будимир упал в яму горящей печи и загорелся сам
            return "Горишь: тело занялось от огня — уйди от огня и печи, вода гасит%s." % (
                ", здоровье %s из %s" % (round(float(hp), 1), round(float(top), 1)) if hp is not None and top else "")
        if by == "fire" or (by == "block" and str(e.get("kind") or "").lower() == "fire"):
            # 07.11 «Брод» №38: «Больно: block» — Лада решила, что отравилась грибом, а стояла в огне очага
            return "Ожог: стоишь в огне или вплотную к нему — это огонь, не болезнь и не отрава; шагни от него%s." % (
                ", здоровье %s из %s" % (round(float(hp), 1), round(float(top), 1)) if hp is not None and top else "")
        return "Больно: %s%s%s." % (who, " (ударов: %s)" % e["more"] if e.get("more") else "",
                                     ", здоровье %s из %s" % (round(float(hp), 1), round(float(top), 1))
                                     if hp is not None and top else "")
    if kind == "fight":
        return _fight_words(e)
    if kind == "bot":
        m = re.match(r"^got (\d+) (\S+) from ([^;]+)", str(e.get("msg") or "")) if e.get("commune") else None
        if m:                                   # (a village where everything is common — social.on_event marks it)
            many = count_words(m.group(1))
            return "%s передал(а) тебе %s%s — для дела, в деревне всё общее." % (
                m.group(3).strip(), ru_name(m.group(2), "item"), (", " + many) if many else "")
        return _body_words(e.get("msg"))
    if kind == "find":
        ore = e.get("ore")
        thing = ru_name("looseores-%s-%s" % (ore, e.get("rock") or "granite"), "block") if ore else "руда"
        return "На земле — %s: под ними, должно быть, жила." % thing
    if kind == "barter":
        def lot(x):              # «4 gear-rusty» → «ржавая шестерёнка (несколько)»
            m = re.match(r"^\s*(\d+)\s+(\S+)", str(x))
            if not m:
                return clean(x, 40)
            many = count_words(m.group(1))
            return ru_name(m.group(2), "item") + (" (%s)" % many if many else "")
        sold = ", ".join(lot(x) for x in e.get("sold") or [])
        bought = ", ".join(lot(x) for x in e.get("bought") or [])
        parts = [("продано: " + sold) if sold else "", ("куплено: " + bought) if bought else ""]
        return "Торг у торговца%s: %s." % ((" " + e["name"]) if e.get("name") else "",
                                           "; ".join(p for p in parts if p) or "ничего не вышло")
    if kind == "error":
        return "Тело не поняло твой приказ: ошибка в записи."
    if kind in ("clock", "routine", "mind", "tree", "occupation", "social"):
        msg = str(e.get("msg") or "").strip()      # (social: what it saw others take, its chest short, an exile — social.py)
        return msg or None
    return None
