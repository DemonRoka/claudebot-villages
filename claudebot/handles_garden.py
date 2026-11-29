"""Ниточки огорода и двора хозяйки (роль steward): what the steward's model decides about the village garden and the
flowers by the doors. The decision only; the routine does the work and checks it in the world.

    python bot.py garden                          the garden: each bed's crop, soil and state, water, seeds
    python bot.py garden 3 полба                  bed 3 sows spelt («любое» — the mod's crop rotation)
    python bot.py garden 1 лён 2 лук              several beds at once
    python bot.py garden 2 почва средняя          bed 2 gets medium soil («все» — every bed; «как есть» — no upgrade)
    python bot.py garden вода нет                 no water basins in the beds (the plan's "irrigate": false)
    python bot.py supper каша [сегодня]           the supper's dish (brain/supper.json, routine.supper_dishes)
    python bot.py flowerpot                       the flower intentions and how they stand
    python bot.py flowerpot незабудка у двери Тихона
    python bot.py flowerpot убрать у двери Тихона

garden writes bedCrops / bedSoil / irrigate of the garden's plan (the steward's pen project on the board; the plan lies
in its builder's plans): gardenwork.layout reads them at every look, the routine sows that crop on that bed from the seeds
in her bag, gardensoil.py replaces worse ground with soil of that grade (from the village's stores, else a want) and
gardenwork.irrigation fills the water basins only while "irrigate" is not false.
supper writes claudebots/N/brain/supper.json {"dish": vegetablestew|meatystew|porridge, "day": a game day or null}:
routine.supper cooks that dish (two cooking slots of meat or grain, as the game's recipes take them) and the vegetable
stew when there is too little for it.
flowerpot writes an intention into claudebots/N/brain/plantings.json (plantwork.py, one per pot): the routine checks the
pot, takes the flower from the stores or digs the wild one named here, and plants it (game hours 6–15).
Neither writes routine.json: the panel's routine keeps that file in memory and writes over it.

The think tree's checks at the end (thinktree.py) wake the steward's agent at forks of these mechanisms: a bed with
nothing to sow, a flower that will not go into its pot, a supper without vegetables while somebody else has them.
"""
import plandoor
import math
import os
import re
import time

import ctl
import geom
from handles import handle, Fail, data, me, read_json, write_json

# ---- words ----

CROPS = {"flax": "лён", "onion": "лук", "spelt": "полба", "turnip": "репа", "carrot": "морковь", "parsnip": "пастернак",
         "cabbage": "капуста", "pumpkin": "тыква", "rice": "рис", "rye": "рожь", "soybean": "соя", "sunflower": "подсолнух",
         "peanut": "арахис", "cassava": "кассава", "amaranth": "амарант", "bellpepper": "перец", "fennel": "фенхель",
         "licorice": "лакрица", "pineapple": "ананас"}
CROPS_GEN = {"flax": "льна", "onion": "лука", "spelt": "полбы", "turnip": "репы", "carrot": "моркови", "parsnip": "пастернака",
             "cabbage": "капусты", "pumpkin": "тыквы", "rice": "риса", "rye": "ржи", "soybean": "сои", "sunflower": "подсолнуха",
             "peanut": "арахиса", "cassava": "кассавы", "amaranth": "амаранта", "bellpepper": "перца", "fennel": "фенхеля",
             "licorice": "лакрицы", "pineapple": "ананаса"}
CROP_STEMS = [("лен", "flax"), ("льн", "flax"), ("лук", "onion"), ("полб", "spelt"), ("реп", "turnip"), ("морков", "carrot"),
              ("пастернак", "parsnip"), ("капуст", "cabbage"), ("тыкв", "pumpkin"), ("рис", "rice"), ("рож", "rye"),
              ("ржи", "rye"), ("соя", "soybean"), ("сою", "soybean"), ("сои", "soybean"), ("подсолн", "sunflower"),
              ("арахис", "peanut"), ("кассав", "cassava"), ("маниок", "cassava"), ("амарант", "amaranth"),
              ("перец", "bellpepper"), ("перц", "bellpepper"), ("фенхел", "fennel"), ("лакриц", "licorice"),
              ("солодк", "licorice"), ("ананас", "pineapple")]
ANY_CROP = ("любое", "любая", "любую", "любой", "любые", "any", "севооборот", "чередовать", "чередование", "rotation")
# The soil grades of gardensoil.GRADES, worst first, as the game names them in Russian (compost is «высокой плодородности»).
GRADE_RU = {"verylow": "бесплодная", "low": "низкая", "medium": "средняя", "compost": "высокая", "high": "чернозём"}
GRADE_STEMS = [("verylow", "verylow"), ("бесплод", "verylow"), ("низк", "low"), ("бедн", "low"), ("скудн", "low"),
               ("low", "low"), ("средн", "medium"), ("medium", "medium"), ("высок", "compost"), ("хорош", "compost"),
               ("плодород", "compost"), ("компост", "compost"), ("compost", "compost"), ("чернозем", "high"),
               ("богат", "high"), ("high", "high")]
NO_GRADE = ("есть", "нет", "без", "none", "обычная", "обычную", "прежняя", "прежнюю", "любая", "любую")
SOIL_WORDS = ("почв", "soil", "земл", "грунт")
ALL_WORDS = ("все", "всех", "всем", "all", "каждой", "каждую", "обе")
ORDINALS = (("перв", 1), ("втор", 2), ("трет", 3), ("четв", 4), ("пят", 5), ("шест", 6))
BED_FILLER = ("грядка", "грядке", "грядку", "грядки", "грядок", "грядкам", "bed", "beds", "на", "в", "во", "под", "и",
              "до", "как", "-", "—", "=", "посей", "сеять", "посеять", "сей", "crop", "культура", "культуру")

# Flowers a pot takes (flower.json and flower-lupine.json: plantContainable for small and large containers).
FLOWERS = {"catmint": "кошачья мята", "daffodil": "нарцисс", "forgetmenot": "незабудка", "edelweiss": "эдельвейс",
           "heather": "вереск", "horsetail": "хвощ", "lilyofthevalley": "ландыш", "orangemallow": "оранжевая мальва",
           "wilddaisy": "дикая маргаритка", "westerngorse": "карликовый дрок", "cowparsley": "коровья петрушка",
           "goldenpoppy": "золотой мак", "cornflower": "василёк", "bluebell": "голубой колокольчик", "woad": "вайда",
           "mugwort": "полынь", "redtopgrass": "полевица", "ghostpipewhite": "белый подъельник",
           "ghostpipepink": "розовый подъельник", "ghostpipered": "красный подъельник", "lupine-blue": "синий люпин",
           "lupine-orange": "оранжевый люпин", "lupine-purple": "фиолетовый люпин", "lupine-red": "красный люпин",
           "lupine-white": "белый люпин"}
FLOWER_STEMS = [("кошач", "catmint"), ("котовник", "catmint"), ("мят", "catmint"), ("нарцисс", "daffodil"),
                ("незабуд", "forgetmenot"), ("эдельвейс", "edelweiss"), ("вереск", "heather"), ("хвощ", "horsetail"),
                ("ландыш", "lilyofthevalley"), ("мальв", "orangemallow"), ("маргаритк", "wilddaisy"), ("ромашк", "wilddaisy"),
                ("дрок", "westerngorse"), ("петрушк", "cowparsley"), ("купыр", "cowparsley"), ("мак", "goldenpoppy"),
                ("василек", "cornflower"), ("васильк", "cornflower"), ("колокольч", "bluebell"), ("вайд", "woad"),
                ("полын", "mugwort"), ("полевиц", "redtopgrass"), ("подъельник", "ghostpipe"), ("подьельник", "ghostpipe"),
                ("люпин", "lupine")]
# Kinds that come in colours: the colour words, and the stem every colour's code starts with.
COLORS = {"lupine": [("син", "blue"), ("голуб", "blue"), ("blue", "blue"), ("оранж", "orange"), ("рыж", "orange"),
                     ("orange", "orange"), ("фиолет", "purple"), ("сирен", "purple"), ("лилов", "purple"),
                     ("purple", "purple"), ("красн", "red"), ("red", "red"), ("бел", "white"), ("white", "white")],
          "ghostpipe": [("бел", "white"), ("white", "white"), ("роз", "pink"), ("pink", "pink"), ("красн", "red"),
                        ("red", "red")]}
KIND_STEM = {"lupine": ("flower-lupine-", "люпин"), "ghostpipe": ("flower-ghostpipe", "подъельник")}
DOOR_WORDS = ("двер", "дом", "крыльц", "порог", "хат", "избу", "избы", "door", "home", "house")
MINE_WORDS = ("мой", "моя", "моей", "мою", "моего", "моему", "свой", "своя", "своей", "свою", "своего", "своему", "себя",
              "меня", "my", "mine")
CENTER_WORDS = ("центр", "площад", "костр", "center", "centre", "plaza")
STORE_WORDS = ("склад", "store")
REMOVE_WORDS = ("убрать", "убери", "снять", "сними", "отмена", "отменить", "remove", "drop", "cancel")
PLACE_WORDS = ("у", "возле", "около", "рядом", "к", "ко", "перед", "at", "by", "near")

FIND_LINE = re.compile(r"^(-?\d+) (-?\d+) (-?\d+) (\S+) \(([\d.]+) m\)$")
POT_R, POINT_R, WILD_R = 2, 6, 48          # how far a pot is looked for by a door, by a named place; a wild flower
CENTER_MAX = 128                            # plantwork.deeds plants only within this of the village's centre
ASK_TIMEOUT = 10


def _norm(w):
    return str(w).strip().strip(".,;:!?'\"«»()").lower().replace("ё", "е")


def _ctx():
    import routine
    return routine.Ctx(data(), me()["id"], ctl.bots_list())


_known = {}


def _game_knows(code):
    """The code is in the game's item and block list AdminLink wrote (admin-itemdefs.json); True when there is no list."""
    path = os.path.join(data(), "admin-itemdefs.json")
    if path not in _known:
        try:
            with open(path, encoding="utf-8") as f:
                _known[path] = f.read()
        except OSError:
            _known[path] = None
    text = _known[path]
    return text is None or ('"game:%s"' % code) in text


def _stock(c, code):
    """How many of an exact code: (in my bag, in the stores of my village, elsewhere: other places' stores, others' bags)."""
    import stocks
    mine = c.count(r"^%s$" % re.escape(code))
    village_n = other = 0
    for row in stocks.where("=" + code, data=c.data):
        if row["kind"] == "bot" and row.get("bot") == c.id:
            continue                            # (counted from the same state.json above)
        if row["kind"] == "store" and row.get("area") == "village-%s" % c.vid:
            village_n += row["n"]
        else:
            other += row["n"]
    return mine, village_n, other


def _flags(c):
    """The routine's flags as the panel last saved them (read only: the panel's routine writes this file)."""
    st = read_json(os.path.join(c.data, "claudebots", str(c.id), "brain", "routine.json"), {}) or {}
    return st.get("flags") or {}


def _cap(text):
    return text[:1].upper() + text[1:]


def _gen(name):
    """A resident's name after «у двери»: Тихон → Тихона, Ждана → Жданы, Добрыня → Добрыни, Гордей → Гордея, Аве → Аве."""
    if not name or not name[-1].isalpha() or not re.match(r"[а-яё]", name[-1].lower()):
        return name
    last, stem = name[-1].lower(), name[:-1]
    if last == "а":
        return stem + ("и" if stem[-1:].lower() in "гкхжчшщ" else "ы")
    if last == "я":
        return stem + "и"
    if last == "й":
        return stem + "я"
    if last in "еиоуыэю" or last == "ь":
        return name
    return name + "а"


# ---- garden: the crop and the soil of each bed ----

def routine_garden_project(c):
    import routine
    return routine.garden_project(c)


def _own_garden_line(c):
    """No fence of the steward's: the garden of one's own hands (gardensite — `till` with no area), or that there is
    none, and the field's season by the forecast (farmseason)."""
    import farmseason
    mine = next((p for p in c.view.get("plots") or [] if str(p.get("bot")) == str(c.id)
                 and "огород" in str(p.get("purpose") or "")), None)
    area = list(mine["area"]) if mine else (c.view.get("done") or {}).get("garden")
    have = sorted({m.group(1) for code, _ in c.bag() for m in [re.match(r"^seeds-([a-z]+)$", code)] if m})
    at = [(area[0] + area[2]) / 2.0, (area[1] + area[3]) / 2.0] if isinstance(area, list) and len(area) == 4 else c.pos()
    field = farmseason.field_words(farmseason.forecast(c.data, at), have or None)
    seeds = ", ".join("%s %d" % (CROPS.get(k, k), c.count(r"^seeds-%s$" % k)) for k in have) or "нет"
    if isinstance(area, list) and len(area) == 4:
        head = "Огород без плетня: %s %d..%d, %d..%d (%d×%d)%s. Семена у меня: %s." % (
            "мой участок" if mine else "огород деревни", area[0], area[2], area[1], area[3], area[2] - area[0] + 1,
            area[3] - area[1] + 1, " — участок %s на доске" % mine.get("id") if mine else "", seeds)
    else:
        head = ("Огорода нет. till без участка: сам выберу место (ровная почва у воды, близко к деревне), вспашу, посею "
                "и запишу на доску; плетень — заказ плотнику, для начала не нужен. Семена у меня: %s." % seeds)
    return head + ("\nПоле: " + field if field else "")

def _garden(c):
    """The steward's garden as gardenwork sees it: (project, plan path, plan, design). Fails with what is missing."""
    import routine
    import gardenwork
    if c.vid is None:
        raise Fail("огород с грядками ведёт распорядок деревни, а я живу не в деревне")
    p = routine.garden_project(c)
    if not p:
        raise Fail("огорода с плетнём у меня ещё нет: распорядок сам закажет его плотнику (этап 3, нужна мотыга)")
    path = os.path.join(c.data, "claudebots", str(p.get("builder") or ""), "plans", "%s.json" % p.get("plan"))
    plan = read_json(path) if p.get("builder") and p.get("plan") else None
    if not plan:
        raise Fail("чертежа огорода (заказ %s, %s) ещё нет: грядки выбирают, когда плотник начертит" % (p.get("id"), p.get("state")))
    if "beds" not in plan:
        raise Fail("в этом огороде нет отдельных грядок: сеет севооборот мода (sow), культуру по грядкам не задать")
    design = gardenwork.layout(c, p)
    if not design or design.get("invalid"):
        raise Fail("чертёж огорода с ошибкой (%s) — скажи админу" % (design or {}).get("invalid"))
    return p, path, plan, design


def _crop_of(w):
    if w in ANY_CROP:
        return None
    m = re.fullmatch(r"(?:seeds-)?([a-z]+)", w)
    if m and m.group(1) in CROPS:
        return m.group(1)
    for stem, code in CROP_STEMS:
        if w.startswith(stem):
            return code
    raise Fail("не знаю культуру «%s»: %s — или «любое» (севооборот)" % (w, ", ".join(CROPS.values())))


def _grade_of(w):
    if w in NO_GRADE:
        return None
    for stem, grade in GRADE_STEMS:
        if w.startswith(stem):
            return grade
    raise Fail("не знаю почву «%s»: %s — или «как есть»" % (w, ", ".join(GRADE_RU.values())))


def _bed_changes(words, kv, n):
    """{bed: crop} and {bed: grade} from the words: «3 полба», «1 лён 2 лук», «2 почва средняя», «все почва высокая»."""
    tokens = []
    for w in words:
        k, eq, v = str(w).partition("=")
        tokens += [k, v] if eq and k.strip().isdigit() else [w]     # «3=полба»
    crops, grades = {}, {}
    cur, soil_next = None, False

    def beds_or_all():
        return cur if cur is not None else list(range(n))
    for raw in tokens:
        w = _norm(raw)
        if not w:
            continue
        if soil_next:
            if w in BED_FILLER:
                continue                        # «почва до средней», «почва как есть»
            for b in beds_or_all():
                grades[b] = _grade_of(w)
            soil_next = False
            continue
        num = int(w) if w.isdigit() else next((i for stem, i in ORDINALS if w.startswith(stem)), None)
        if num is not None:
            if not 1 <= num <= n:
                raise Fail("грядки %s нет: их %d (1–%d)" % (num, n, n))
            cur = [num - 1]
            continue
        if w in ALL_WORDS:
            cur = list(range(n))
            continue
        if w in BED_FILLER:
            continue
        if w.startswith(SOIL_WORDS):
            soil_next = True
            continue
        crop = _crop_of(w)
        if cur is None:
            raise Fail("какой грядке? Номер перед культурой: garden 3 %s" % w)
        for b in cur:
            crops[b] = crop
    if soil_next:
        raise Fail("какая почва? %s или «как есть»" % ", ".join(GRADE_RU.values()))
    for k in ("soil", "почва", "земля", "grade"):
        if k in kv:
            for b in beds_or_all():
                grades[b] = _grade_of(_norm(kv[k]))
    for k in ("crop", "культура", "what"):
        if k in kv:
            if cur is None:
                raise Fail("какой грядке? garden 3 %s" % kv[k])
            for b in cur:
                crops[b] = _crop_of(_norm(kv[k]))
    return crops, grades


def _bed_list(idx, n):
    idx = sorted(idx)
    if len(idx) == n and n > 1:
        return "все грядки"
    if len(idx) > 2 and idx == list(range(idx[0], idx[-1] + 1)):
        return "грядки %d–%d" % (idx[0] + 1, idx[-1] + 1)
    return ("грядка " if len(idx) == 1 else "грядки ") + ", ".join(str(i + 1) for i in idx)


def _seeds_text(c, crop):
    mine, village_n, other = _stock(c, "seeds-" + crop)
    text = "семена %s: у меня %d, на складах деревни %d" % (CROPS_GEN.get(crop, crop), mine, village_n)
    if other:
        text += ", у других %d (попроси или купи)" % other
    elif not mine and not village_n:
        text += " — собери дикие или купи"
    return text


def _garden_line(c, p, design):
    import routine
    flags = _flags(c)
    work, ground = flags.get("garden-work") or {}, flags.get("garden-ground") or {}
    key = design["key"]
    wk = work if work.get("layout") == key else {}
    gk = ground if ground.get("layout") == key else {}
    soil = design.get("soil") or [None] * len(design["beds"])
    beds = []
    for i, crop in enumerate(design["crops"]):
        w, g = (wk.get("beds") or {}).get(str(i)) or {}, (gk.get("beds") or {}).get(str(i)) or {}
        if w.get("tilled"):
            state = "вспахана"
        elif g.get("prepared"):
            state = "вспашка отложена: не вся земля пашется" if w.get("after", 0) > time.time() else "вспахать"
        elif g.get("after", 0) > time.time():
            state = "подготовка отложена: " + str(g.get("notice") or "грунт не проверен")[:60]
        elif g.get("targets"):
            state = "заменить почву: %d кл." % len(g["targets"])
        else:
            state = "осмотреть грунт"
        beds.append("%d %s, почва %s, %s" % (i + 1, CROPS.get(crop, crop) if crop else "любое", GRADE_RU.get(soil[i], "как есть"),
                                             state))
    water = wk.get("water") or {}
    filled = sum(1 for i in range(len(design["water"])) if (water.get(str(i)) or {}).get("filled"))
    built = "стоит" if p.get("state") == "done" else "ещё строится: %s" % p.get("state")
    first = "Огород «%s» (заказ %s, %s%s): %s." % (p.get("title") or "огород", p.get("id"), built,
                                                   ", принят" if wk.get("ready") else "", "; ".join(beds))
    seeds = ", ".join("%s %d" % (CROPS[x], c.count(r"^seeds-%s$" % x)) for x in sorted({x for x in design["crops"] if x}))
    # Which of the seeds carried still ripen before the frost if sown now (routine.crop_season, by the forecast); the
    # routine sows those, the bed's own crop first.
    have = sorted({m.group(1) for code, _ in c.bag() for m in [re.match(r"^seeds-([a-z]+)$", code)] if m})
    season = {k: routine.crop_season(c, k) for k in have}
    season = {k: (routine.sowing_time(c) if v is None else v) for k, v in season.items()}
    timely = [k for k in have if season[k] is True]
    hot = [k for k in have if season[k] == "heat"]
    late = [k for k in have if not season[k]]
    sowing = ("сейчас до мороза успеют: " + ", ".join(CROPS.get(k, k) for k in timely) if timely else
              "из моих семян сейчас ничего не успеет без потерь" if have else "семян нет")
    if hot:
        sowing += "; в жару (урожай вполовину, сею, когда других нет): " + ", ".join(CROPS.get(k, k) for k in hot)
    if late:
        sowing += "; посеянные сейчас не вызреют (мороз, жара или холодное поле): " + ", ".join(CROPS.get(k, k) for k in late)
    second = "Лунки с водой: %d из %d%s. Сев: %s; перед севом полю траву. Семена у меня: %s%sвсего %d." % (
        filled, len(design["water"]), "" if design.get("irrigate", True) else " (полив выключен: garden вода да — включить)",
        sowing, seeds, ", " if seeds else "", c.count(r"^seeds-"))
    # The field's season here by the game's forecast (farmseason, 25.10 «сезоны»): winter, the days till the sowing.
    import farmseason
    b0 = design["beds"][0] if design.get("beds") else None
    fc = farmseason.forecast(c.data, [(b0[0] + b0[3]) / 2.0, (b0[2] + b0[5]) / 2.0] if b0 else None)
    third = farmseason.field_words(fc, have or None)
    return first + "\n" + second + ("\nПоле: " + third if third else "")


WATER_WORDS = ("вод", "полив", "лунк", "water", "irrigat")
WATER_KEYS = ("вода", "полив", "water", "irrigate")
YES_WORDS = ("да", "вкл", "включи", "включить", "включен", "on", "yes", "true", "поливать", "лей", "нужна", "нужен")
NO_WORDS = ("нет", "выкл", "выключи", "выключить", "выключен", "off", "no", "false", "не", "хватит", "стоп", "не надо")


def _garden_water(c, p, path, plan, design, words, kv):
    """`garden вода да|нет`: the plan's "irrigate" (gardenwork.irrigation reads it first; not part of the layout's key, so
    the beds keep their preparation)."""
    import gardenwork
    toks = [_norm(w) for w in words if _norm(w)] + [_norm(kv[k]) for k in WATER_KEYS if k in kv]
    n = len(design["water"])
    if not toks:
        return "Полив %s: лунок с водой в чертеже %d. garden вода да | garden вода нет" % (
            "включён" if design.get("irrigate", True) else "выключен", n)
    if toks[0] in YES_WORDS:
        on = True
    elif toks[0] in NO_WORDS:
        on = False
    else:
        raise Fail("garden вода да | garden вода нет")
    if not n:
        raise Fail("в чертеже огорода нет лунок для воды — поливать нечего")
    if design.get("irrigate", True) == on:
        return "уже так: полив %s" % ("включён" if on else "выключен")
    new = dict(plan, irrigate=on)
    write_json(path, new)
    after = gardenwork.layout(c, p)             # the mechanism's own reader must take it, the beds' key unchanged
    if not after or after.get("invalid") or after.get("irrigate") != on or after["key"] != design["key"]:
        write_json(path, plan)
        raise Fail("чертёж огорода не принял (%s) — оставила как было" % (after or {}).get("invalid"))
    work = _flags(c).get("garden-work") or {}
    water = (work.get("water") or {}) if work.get("layout") == design["key"] else {}
    filled = sum(1 for i in range(n) if (water.get(str(i)) or {}).get("filled"))
    if on:
        return "Полив включён: распорядок устроит воду в лунках грядок (с водой %d из %d; нужно ведро)." % (filled, n)
    return "Полив выключен: лунки с водой больше не устраиваются (уже с водой %d из %d — остаются)." % (filled, n)


@handle("garden", "[N культура …] [почва сорт] [вода да|нет]",
        "огород за плетнём: что сеять на грядке N (лён, лук, полба… или «любое»), до какой почвы улучшить, поливать ли",
        who="all", aliases=("огород",),
        help="""Огород с грядками: решаешь ты, работу делает распорядок.
  garden                         как стоят грядки: культура, почва, вспахана ли; вода; семена
  garden 3 полба                 на грядке 3 сеять полбу (только из семян в твоей сумке)
  garden 1 лён 2 лук 4 любое     несколько грядок сразу; «любое» — культуру выбирает севооборот мода
  garden 2 почва средняя         улучшить почву грядки 2 до средней (почву несёт со склада деревни, нет — попросит)
  garden все почва высокая       для всех грядок; сорта: бесплодная, низкая, средняя, высокая, чернозём, «как есть»
  garden вода нет                не устраивать воду в лунках грядок (garden вода да — снова); вспашка и сев как были
Сеется то, что по прогнозу вызреет до мороза (help сезоны), из семян в сумке. Без плетня: till без участка — свой огород.
Семян нет — restock seeds-<код> со склада, попроси соседа или купи.""")
def h_garden(words, kv):
    c = _ctx()
    if not words and not kv and c.vid is not None and not routine_garden_project(c):
        return _own_garden_line(c)
    p, path, plan, design = _garden(c)
    n = len(design["beds"])
    if not words and not kv:
        return _garden_line(c, p, design)
    if (words and _norm(words[0]).startswith(WATER_WORDS)) or any(k in kv for k in WATER_KEYS):
        rest = words[1:] if words and _norm(words[0]).startswith(WATER_WORDS) else words
        return _garden_water(c, p, path, plan, design, rest, kv)
    crops_set, grades_set = _bed_changes(words, kv, n)
    if not crops_set and not grades_set:
        raise Fail("что поменять? garden 3 полба | garden 2 почва средняя")
    for crop in set(crops_set.values()) - {None}:
        if not _game_knows("seeds-" + crop):
            raise Fail("семян seeds-%s в игре нет" % crop)
    for grade in set(grades_set.values()) - {None}:
        if not _game_knows("soil-%s-none" % grade):
            raise Fail("почвы soil-%s-none в игре нет" % grade)
    crops = list(design["crops"])
    soil = list(design.get("soil") or [None] * n)
    out, new_crops, new_grades = [], [], []
    crop_changed = soil_changed = False
    for crop in sorted(set(crops_set.values()), key=lambda x: x or ""):
        idx = [b for b, v in crops_set.items() if v == crop and crops[b] != crop]
        if not idx:
            continue
        was = sorted({CROPS.get(crops[b], crops[b]) if crops[b] else "любое" for b in idx})
        for b in idx:
            crops[b] = crop
        out.append("%s — %s (было: %s)" % (_bed_list(idx, n), CROPS[crop] if crop else "любое (севооборот)", ", ".join(was)))
        crop_changed = True
        if crop:
            new_crops.append(crop)
    for grade in sorted(set(grades_set.values()), key=lambda x: x or ""):
        idx = [b for b, v in grades_set.items() if v == grade and soil[b] != grade]
        if not idx:
            continue
        was = sorted({GRADE_RU.get(soil[b], "как есть") for b in idx})
        for b in idx:
            soil[b] = grade
        out.append("%s: почва %s (было: %s)" % (_bed_list(idx, n), GRADE_RU.get(grade, "как есть"), ", ".join(was)))
        soil_changed = True
        if grade:
            new_grades.append(grade)
    if not out:
        return "уже так — ничего не меняла"
    import gardenwork
    new = dict(plan)
    new["bedCrops"] = crops
    if grades_set or "bedSoil" in plan:
        new["bedSoil"] = soil
    write_json(path, new)
    after = gardenwork.layout(c, p)             # the mechanism's own reader must take what was written
    if not after or after.get("invalid") or after["crops"] != crops or (after.get("soil") or [None] * n) != soil:
        write_json(path, plan)
        raise Fail("чертёж огорода не принял (%s) — оставила как было" % (after or {}).get("invalid"))
    tail = [_seeds_text(c, crop) for crop in sorted(set(new_crops))]
    for grade in sorted(set(new_grades)):
        mine, village_n, _other = _stock(c, "soil-%s-none" % grade)
        tail.append("почвы soil-%s-none у меня %d, на складах деревни %d%s" % (
            grade, mine, village_n, "" if mine + village_n else " — распорядок попросит на доске"))
    then = []
    if crop_changed:
        then.append("посеянное дорастёт, новое распорядок посеет из семян в сумке")
    if soil_changed:
        then.append("почву распорядок заменит днём (6–15 ч)")
    return "Огород: %s. %s%s." % ("; ".join(out), (_cap("; ".join(tail)) + ". ") if tail else "", _cap("; ".join(then)))


# ---- flowerpot: which flower into which pot ----

def _flower(tokens, kv):
    """(the stem wild ones are looked for by, the exact code or None — any colour, indices of the words used), or None."""
    extra = [_norm(kv[k]) for k in ("what", "цветок", "flower") if k in kv]
    words = tokens + extra
    for i, w in enumerate(words):
        m = re.fullmatch(r"(?:flower-)?([a-z-]+?)(?:-(?:free|snow))?", w)
        key = m.group(1) if m and (m.group(1) in FLOWERS or m.group(1) in COLORS) else None
        if key is None:
            key = next((k for stem, k in FLOWER_STEMS if w.startswith(stem)), None)
        if key is None:
            continue
        used = {i}
        if key in COLORS:
            colour = None
            for j, other in enumerate(words):
                col = next((cl for stem, cl in COLORS[key] if other.startswith(stem)), None) if j != i else None
                if col:
                    colour, used = col, used | {j}
                    break
            if colour is None:
                return KIND_STEM[key][0], None, used
            key = "lupine-" + colour if key == "lupine" else key + colour
        code = "flower-%s-free" % key
        return code[:-len("free")], code, used
    return None


def _flower_ru(code):
    m = re.fullmatch(r"flower-(.+)-(?:free|snow)", code or "")
    return FLOWERS.get(m.group(1), code) if m else code


def _stem_ru(stem, code):
    if code:
        return _flower_ru(code)
    return next((ru for st, ru in KIND_STEM.values() if st == stem), stem)


def _ask(order):
    """A quick question to the mod (find answers at once, the body's work goes on): (state, text); state None — no
    answer (the server is down or busy)."""
    import macros
    return macros.ask(order, ASK_TIMEOUT)


def _find(what, pos, r):
    """Blocks whose code holds `what` within r of pos, as the mod sees them: [[x,y,z], code] nearest first; None — no
    answer. An area not loaded yet is asked again once."""
    order = {"do": "find", "what": what, "r": int(r)}
    if len(pos) >= 3:
        order["pos"] = [int(math.floor(pos[0])), int(math.floor(pos[1])), int(math.floor(pos[2]))]
    else:
        order.update(x=int(math.floor(pos[0])), z=int(math.floor(pos[-1])))
    for attempt in range(2):
        st, msg = _ask(dict(order))
        if st == "failed" and "not loaded" in (msg or "") and attempt == 0:
            time.sleep(3)
            continue
        if st not in ("ok", "done"):
            return None
        out = []
        for line in (msg or "").splitlines():
            m = FIND_LINE.match(line.strip())
            if m:
                out.append(([int(m.group(1)), int(m.group(2)), int(m.group(3))], m.group(4)))
        return out
    return None


def _flat(a, b):
    return geom.flat(a, b)


def _pots_near(pos, r):
    """Flowerpots and planters standing within r of pos: [[x,y,z], code] nearest first; None — the mod did not answer."""
    found = []
    for what in ("flowerpot", "planter"):
        got = _find(what, pos, r)
        if got is None:
            return None
        found += [(p, code) for p, code in got if "-raw" not in code and re.match(r"^(flowerpot|clayplanter|planter)", code)]
    seen, out = set(), []
    for p, code in sorted(found, key=lambda pc: (_flat(pc[0], pos), abs(pc[0][1] - pos[1]) if len(pos) >= 3 else 0)):
        if tuple(p) not in seen:
            seen.add(tuple(p))
            out.append((p, code))
    return out


def _door_cell(c, bid):
    """The cell beside a resident's hut door where the crafter sets a flowerpot (as routine.door_cells: a step out of the
    door, then a step aside), or None."""
    import routine
    door = plandoor.plan_door(routine.hut_plan(c, bid))
    at, side = door.get("at"), door.get("side")
    o = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(side)
    if not at or not o:
        return None
    return [at[0] + o[0] + o[1], at[1], at[2] + o[1] + o[0]]


def _whose_door(c, pot):
    for r in c.residents():
        cell = _door_cell(c, r)
        if cell and _flat(cell, pot) <= 1.5 and abs(cell[1] - pot[1]) <= 1:
            return r
    return None


def _named(w):
    """The bot this word names (any case: Тихона, Ждане), or None."""
    for b in ctl.bots_list():
        name = _norm(b.get("name") or "")
        if len(name) >= 3 and w.startswith(name[:max(3, len(name) - 1)]):
            return int(b["id"])
    return None


def _place(c, words, kv, used):
    """Where the pot is: dict(kind=exact|door|point, pos, text[, owner]). words: (as written, normalized) pairs."""
    at = kv.get("at") or kv.get("pot")
    if isinstance(at, list) and len(at) == 3:
        return dict(kind="exact", pos=[int(v) for v in at], text="в %d,%d,%d" % tuple(at))
    rest = [(raw, w) for i, (raw, w) in enumerate(words) if i not in used]
    for _raw, w in rest:
        if re.fullmatch(r"-?\d+,-?\d+,-?\d+", w):
            p = [int(v) for v in w.split(",")]
            return dict(kind="exact", pos=p, text="в %d,%d,%d" % tuple(p))
    for _raw, w in rest:
        if re.fullmatch(r"-?\d+,-?\d+", w):
            p = [int(v) for v in w.split(",")]
            return dict(kind="point", pos=p, text="у %d,%d" % tuple(p))
    for _raw, w in rest:
        if w.startswith(CENTER_WORDS):
            cen = c.center()
            return dict(kind="point", pos=[cen[0], cen[-1]], text="у центра деревни")
        if w.startswith(STORE_WORDS):
            st = [s for s in c.view.get("stores") or [] if s.get("pos")]
            if not st:
                raise Fail("складов на доске нет")
            here = c.pos() or [c.center()[0], 0, c.center()[-1]]
            s = min(st, key=lambda s: _flat(s["pos"], here))
            return dict(kind="point", pos=list(s["pos"]), text="у склада %s" % s.get("id"))
    owner, placing = None, False
    for raw, w in rest:
        if w in MINE_WORDS:
            owner = c.id
            break
        bid = _named(w)
        if bid is not None:
            owner = bid
            break
        if w in PLACE_WORDS or w.startswith(DOOR_WORDS):
            placing = True                      # a name may follow: «у двери Тихона», «возле Гордея»
        elif placing and raw[:1].isupper():
            raise Fail("не знаю жителя «%s»: скажи «у двери <Имя>», «у моей двери», «у центра», «у склада» или at=x,y,z" % raw)
        # other words («душистую», «красивый») say nothing of the place
    owner = c.id if owner is None else owner
    if owner not in c.residents():
        raise Fail("%s живёт не в деревне — горшки у той двери не мои" % c.name(owner))
    cell = _door_cell(c, owner)
    if cell is None:
        raise Fail("не знаю, где дверь дома %s (дома по чертежу плотника нет)" % _gen(c.name(owner)))
    return dict(kind="door", pos=cell, owner=owner, text="у моей двери" if owner == c.id else "у двери %s" % _gen(c.name(owner)))


def _pick_pot(c, place, goals):
    """(pot, note): the pot this place means. A pot whose flower an intention already planted is not taken again."""
    flags = _flags(c).get("plantwork") or {}
    by_pot = {tuple(g["pot"]): g for g in goals}
    r = 1 if place["kind"] == "exact" else POT_R if place["kind"] == "door" else POINT_R
    pots = _pots_near(place["pos"], r)
    if pots is None:
        if place["kind"] == "point":
            raise Fail("сервер не ответил, не нашла горшка %s — повтори позже или дай at=x,y,z" % place["text"])
        return list(place["pos"]), " Есть ли там горшок, не проверила: сервер не ответил — проверит распорядок."
    if place["kind"] == "exact":
        pots = [pc for pc in pots if pc[0] == list(place["pos"])]
    if not pots:
        hint = " — закажи горшок: routine make flowerpot 1 to=%d,%d,%d" % tuple(place["pos"]) if len(place["pos"]) == 3 else ""
        raise Fail("%s нет горшка или кашпо%s" % (place["text"], hint))
    free = [p for p, _code in pots if tuple(p) not in by_pot]
    if free:
        return free[0], ""
    open_ = [p for p, _code in pots if not (flags.get(by_pot[tuple(p)]["id"]) or {}).get("done")]
    if open_:
        return open_[0], ""
    planted = ", ".join(_flower_ru(by_pot[tuple(p)]["plant"]) for p, _code in pots)
    raise Fail("горшки %s уже с цветами (%s) — нужен новый горшок: routine make flowerpot …" % (place["text"], planted))


def _blocked_areas(c):
    """Where flowers may be somebody's planting: the buildings' frames (2 blocks round) and the plots of every place."""
    rects = []
    boxes = read_json(os.path.join(c.data, "claudebots", "buildings.json"), {}) or {}
    for b in boxes.get("boxes") or []:
        box = b.get("box") or []
        if len(box) == 6:
            x1, _y1, z1, x2, _y2, z2 = box
            rects.append((min(x1, x2) - 2, min(z1, z2) - 2, max(x1, x2) + 2, max(z1, z2) + 2))
    for place in [c.board] + list(c.board.get("villages") or []):
        for p in place.get("plots") or []:
            a = p.get("area") or []
            if len(a) == 4:
                rects.append((min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])))
    return rects


def _wild(c, stem, pot):
    """(wild flowers the routine may dig near the pot [[x,y,z], code] nearest first, how many are under snow); None —
    the mod did not answer."""
    got = _find(stem, pot, WILD_R)
    if got is None:
        return None, 0
    rects, ok, snow = _blocked_areas(c), [], 0
    for p, code in got:
        if not code.startswith(stem):
            continue
        if code != ctl.unsnowed(code):
            snow += 1
            continue
        if not code.endswith("-free") or any(x1 <= p[0] <= x2 and z1 <= p[2] <= z2 for x1, z1, x2, z2 in rects):
            continue
        ok.append((p, code))
    return ok, snow


def _supply(c, stem, code, pot):
    """(exact code, source cell or None, words): where the flower comes from — my bag, the village's stores, else a wild
    one the routine digs (plantwork's source)."""
    import stocks
    for have, _n in c.bag():
        if (have == code) if code else (have.startswith(stem) and have.endswith("-free")):
            return have, None, "цветок у меня в сумке"
    area = "village-%s" % c.vid
    rows = [r for r in stocks.where("=" + code if code else stem, near=pot, data=c.data, kinds=("store",))
            if r.get("area") == area and r["code"].endswith("-free")]
    if rows:
        return rows[0]["code"], None, "цветок на складе деревни (%s)" % rows[0]["where"]
    wild, snow = _wild(c, stem, pot)
    name = _stem_ru(stem, code)
    if wild is None:
        raise Fail("«%s» нет ни у меня, ни на складах деревни, а найти дикий не вышло: сервер не ответил — повтори позже" % name)
    if not wild:
        raise Fail("«%s» нет ни у меня, ни на складах деревни, и в %d м от горшка дикий не растёт%s — выбери другой цветок"
                   % (name, WILD_R, " (есть только под снегом — до весны)" if snow else ""))
    p, have = wild[0]
    return have, p, "выкопает дикий у %d,%d,%d (%d м от горшка)" % (p[0], p[1], p[2], round(_flat(p, pot)))


def _pot_text(c, pot):
    r = _whose_door(c, pot)
    if r is None:
        return "в %d,%d,%d" % tuple(pot)
    return "у моей двери" if r == c.id else "у двери %s" % _gen(c.name(r))


def _pot_status(goal, flags):
    st = (flags.get("plantwork") or {}).get(goal["id"]) or {}
    if st.get("done"):
        return "растёт"
    if st.get("after", 0) > time.time():
        why = st.get("result") or ""
        why = why.split("FAILED", 1)[-1].strip() if "FAILED" in why else why.split(":", 1)[-1].strip()
        return "отложено (повтор через %d мин): %s" % (int((st["after"] - time.time()) // 60) + 1, why[:90])
    return "ждёт распорядка (днём, 6–15 ч)"


def _pots_line(c, goals):
    if not goals:
        return "Цветов в горшках не поручено. Пример: flowerpot незабудка у двери <Имя соседа> (горшки ставит гончар: routine make flowerpot … to=doors)."
    flags = _flags(c)
    parts = ["%d) %s %s: %s" % (i + 1, _flower_ru(g["plant"]), _pot_text(c, g["pot"]), _pot_status(g, flags))
             for i, g in enumerate(goals[:8])]
    more = "; и ещё %d" % (len(goals) - 8) if len(goals) > 8 else ""
    return "Цветы в горшках: " + "; ".join(parts) + more + "."


@handle("flowerpot", "[цветок] [у двери Имя | у моей двери | у центра | at=x,y,z] | убрать …",
        "посадить цветок в горшок у чьей-то двери (или у центра, склада): распорядок принесёт и посадит днём",
        who="all", aliases=("цветы", "цветок"),
        help="""Цветы в горшках у домов: решаешь ты, какой и где; распорядок сам возьмёт цветок со склада деревни (или
выкопает дикий рядом — не из чужих дворов, грядок и построек) и посадит днём (6–15 ч). Один горшок — одно поручение.
  flowerpot                              что поручено и как идёт
  flowerpot незабудка у двери <Имя>      в горшок у двери соседа (без места — у твоей двери)
  flowerpot люпин красный у центра       в горшок у центра деревни; «у склада»; at=x,y,z — точный горшок
  flowerpot убрать у двери <Имя>         снять поручение (убрать 2 — по номеру, убрать все)
Цветы: кошачья мята, незабудка, ромашка (дикая маргаритка), василёк, колокольчик, ландыш, нарцисс, мак, мальва,
вереск, эдельвейс, люпин (синий, красный, белый…), полынь, хвощ, вайда, дрок, полевица, подъельник.
Горшка нет — закажи: routine make flowerpot 1 to=doors (по горшку к каждой двери).""")
def h_flowerpot(words, kv):
    import plantwork
    c = _ctx()
    if c.vid is None:
        raise Fail("цветы в горшках сажает распорядок деревни, а я живу не в деревне")
    goals = plantwork.goals(c.data, c.id)
    pairs = [(str(w), _norm(w)) for w in words if _norm(w)]
    tokens = [w for _raw, w in pairs]
    if not tokens and not kv:
        return _pots_line(c, goals)
    if tokens and tokens[0] in REMOVE_WORDS:
        return _unplant(c, goals, pairs[1:], kv)
    spec = _flower(tokens, kv)
    if spec is None:
        raise Fail("какой цветок? Например: flowerpot незабудка у двери <Имя соседа> (help flowerpot — все цветы)")
    stem, code, used = spec
    if code and not _game_knows(code):
        raise Fail("цветка %s в игре нет" % code)
    place = _place(c, pairs, kv, used)
    pot, note = _pick_pot(c, place, goals)
    cen = c.center()
    if cen and _flat(pot, cen) > CENTER_MAX:
        raise Fail("горшок дальше %d блоков от центра деревни — туда распорядок сажать не ходит" % CENTER_MAX)
    have, source, how = _supply(c, stem, code, pot)
    why = str(kv.get("why") or kv.get("зачем") or "").strip() or place["text"]
    try:
        goal = plantwork.intention(pot, have, source, why)
    except ValueError as e:
        raise Fail(str(e))
    old = next((g for g in goals if g["pot"] == goal["pot"]), None)
    entries = [g for g in goals if g["pot"] != goal["pot"]]
    if len(entries) >= 32:
        raise Fail("уже 32 поручения — сначала убери ненужные (flowerpot убрать …)")
    plantwork.write_goals(c.data, c.id, entries + [goal])
    if goal["id"] not in {g["id"] for g in plantwork.goals(c.data, c.id)}:     # the mechanism's own reader takes it
        raise Fail("поручение не записалось — скажи админу")
    instead = " (вместо: %s)" % _flower_ru(old["plant"]) if old and old["plant"] != goal["plant"] else ""
    return "Поручено: %s → горшок %s (%d,%d,%d)%s; %s.%s Распорядок посадит днём (6–15 ч)." % (
        _flower_ru(have), _pot_text(c, pot), pot[0], pot[1], pot[2], instead, how, note)


def _unplant(c, goals, pairs, kv):
    import plantwork
    if not goals:
        return "поручений с цветами нет"
    tokens = [w for _raw, w in pairs]
    if not tokens and not kv:
        raise Fail("что убрать? flowerpot убрать у двери <Имя> | убрать 2 | убрать все")
    if tokens and tokens[0] in ALL_WORDS:
        drop = list(goals)
    elif tokens and tokens[0].isdigit():
        i = int(tokens[0]) - 1
        if not 0 <= i < len(goals):
            raise Fail("поручения %s нет: их %d (flowerpot — список)" % (tokens[0], len(goals)))
        drop = [goals[i]]
    else:
        place = _place(c, pairs, kv, set())
        r = 0.5 if place["kind"] == "exact" else POT_R + 0.5 if place["kind"] == "door" else POINT_R
        drop = [g for g in goals if _flat(g["pot"], place["pos"]) <= r
                and (len(place["pos"]) < 3 or abs(g["pot"][1] - place["pos"][1]) <= 2)]
        if not drop:
            raise Fail("%s поручений нет (flowerpot — список)" % place["text"])
    gone = {g["id"] for g in drop}
    plantwork.write_goals(c.data, c.id, [g for g in goals if g["id"] not in gone])
    return "Снято: %s. Уже начатая посадка этим не прерывается, посаженное остаётся в горшке." % "; ".join(
        "%s %s" % (_flower_ru(g["plant"]), _pot_text(c, g["pot"])) for g in drop)


# ---- supper: the dish of the village's supper ----

# Words of the dishes the routine's supper cooks (routine.SUPPER_DISHES: what the mod's `meal` makes of two cooking slots
# of one kind); None — back to the ordinary stew.
DISH_STEMS = [("мясн", "meatystew"), ("мяс", "meatystew"), ("жарк", "meatystew"), ("рагу", "meatystew"),
              ("рыб", "meatystew"), ("птиц", "meatystew"), ("курят", "meatystew"), ("meatystew", "meatystew"),
              ("каш", "porridge"), ("зерн", "porridge"), ("крупа", "porridge"), ("porridge", "porridge"),
              ("похл", "vegetablestew"), ("овощ", "vegetablestew"), ("суп", "vegetablestew"), ("vegetablestew", "vegetablestew"),
              ("обычн", None), ("как", None), ("сброс", None), ("любое", None), ("сам", None)]
DISH_WHAT = {"vegetablestew": ("овощей", "2 овоща"), "meatystew": ("мяса или рыбы", "2 куска сырого мяса, птицы или рыбы"),
             "porridge": ("зерна", "2 зерна")}
TODAY_WORDS = ("сегодня", "today", "нынче", "вечером")


def _supper_path(c):
    return os.path.join(c.data, "claudebots", str(c.id), "brain", "supper.json")


def _dish_stock(c, rx):
    """A dish's ingredients: (in my bag, in my village's stores by the census)."""
    import stocks
    r = re.compile(rx)
    area = "village-%s" % c.vid
    stored = sum(int(h.get("n") or 0) for h in stocks.holdings(c.data)
                 if h["kind"] == "store" and h.get("area") == area and r.match(str(h.get("code") or "")))
    return c.count(rx), stored


def _supper_line(c, pick):
    import routine
    day = routine.Routine.night_key(c)
    s = routine.supper_today(c, routine.Routine(c.data, c.id))
    if s:
        now = "сегодня ужин: %s (подано %d)" % (s.get("what") or "готов", len(s.get("served") or []))
    elif _flags(c).get("supper-skip") == day:
        now = "сегодня ужина не будет: не из чего"
    else:
        now = "сегодня ещё не варили (с 15:30 у костра деревни)"
    dish = pick.get("dish") if pick.get("dish") in routine.SUPPER_DISHES and pick.get("day") in (None, day) else "vegetablestew"
    word = "%s%s" % (routine.SUPPER_DISHES[dish][0], " (на сегодня)" if pick.get("day") and dish == pick.get("dish") else
                     " (каждый день)" if dish != "vegetablestew" else ", как обычно")
    mine, stored = _dish_stock(c, routine.SUPPER_DISHES[dish][1])
    return "%s; блюдо: %s — %s у меня %d, на складах деревни %d (на миску %s)." % (
        now, word, DISH_WHAT[dish][0], mine, stored, DISH_WHAT[dish][1])


@handle("supper", "[похлёбка | мясная | каша] [сегодня]",
        "что варить на общий ужин: похлёбка из овощей, мясная похлёбка, каша; без слов — ужин сегодня и из чего",
        who="all", aliases=("ужин",),
        help="""Общий ужин у костра деревни варит распорядок (с 15:30): котелок, миски, дрова — сам. Блюдо выбираешь ты:
  supper                   ужин сегодня, какое блюдо и сколько для него припасов (сумка, склады деревни)
  supper каша              каша из зерна (полба, рожь…) — каждый день, пока не скажешь иначе
  supper мясная сегодня    мясная похлёбка (сырое мясо, птица или рыба) — только сегодня, потом снова похлёбка
  supper похлёбка          как обычно: похлёбка из овощей (лук, репа, морковь, капуста…, соленья)
На миску — 2 штуки; не хватает выбранного — распорядок сварит похлёбку из овощей. Грибы и соль в котёл не кладёт.""")
def h_supper(words, kv):
    import routine
    c = _ctx()
    if c.vid is None:
        raise Fail("общий ужин варят у костра деревни, а я живу не в деревне")
    path = _supper_path(c)
    pick = read_json(path, {}) or {}
    toks = [_norm(w) for w in list(words) + [kv[k] for k in ("what", "блюдо", "dish") if k in kv] if _norm(w)]
    if not toks:
        return _supper_line(c, pick)
    found = [d for t in toks for stem, d in DISH_STEMS if t.startswith(stem)]
    today = any(t in TODAY_WORDS for t in toks)
    if not found and not today:
        raise Fail("какое блюдо? похлёбка (из овощей), мясная похлёбка, каша")
    dish = next((d for d in found if d in ("meatystew", "porridge")), None) or "vegetablestew"
    day = routine.Routine.night_key(c)
    if dish == "vegetablestew" and not today:
        if os.path.exists(path):
            os.remove(path)
    else:
        write_json(path, {"dish": dish, "day": day if today else None, "at": round(time.time()), "by": me().get("name")})
    rt = routine.Routine(c.data, c.id)
    refused = rt.flag("supper-dish-failed") == day and dish != "vegetablestew"
    rt.st["flags"].pop("supper-dish-failed", None)  # (only to ask the reader: a refused mix of today stays refused)
    if routine.supper_dishes(c, rt)[0] != dish:     # the routine's own reader must take it
        raise Fail("распорядок не принял выбор — скажи админу")
    mine, stored = _dish_stock(c, routine.SUPPER_DISHES[dish][1])
    short = "" if mine + stored >= 2 else "; сейчас нет ни у меня, ни на складах — сварю похлёбку из овощей"
    if refused:
        short += "; сегодня игра этот котёл уже не приняла — сегодня похлёбка, завтра снова попробую"
    return "Ужин%s: %s — %s у меня %d, на складах деревни %d (на миску %s)%s." % (
        " сегодня" if today else "", routine.SUPPER_DISHES[dish][0] + ("" if today or dish != "vegetablestew" else ", как обычно"),
        DISH_WHAT[dish][0], mine, stored, DISH_WHAT[dish][1], short)


# ---- the think tree (thinktree.py): forks of the steward's work where her own decision is wanted ----
# The checks look at the files every half minute (no model, no orders, no questions to the mod, nothing written but the
# tree's own memory) and wake the agent only where the routine cannot go on by itself; the options are the commands
# that answer it.

try:
    from thinktree import check, Finding
except ImportError:      # a panel from before the think tree: the handles above work without it
    def check(*_args, **_kw):
        return lambda func: func
    Finding = None

STUCK_HOURS = 3          # a flower intention failing this long is a fork (the routine retries every 10 min by day)


def _v_flags(view):
    """The steward's routine flags as the panel last saved them, read once per look (read only)."""
    path = os.path.join(view.data, "claudebots", str(view.bot), "brain", "routine.json")
    return view._get("garden-flags", lambda: (ctl.read_json(path) or {}).get("flags") or {}) or {}


def _v_garden(view):
    """(the design of the steward's garden with beds, a context for the routine's readers) when it stands; else None."""
    import gardenwork
    import routine
    from types import SimpleNamespace
    v = view.village
    if not v:
        return None
    c = SimpleNamespace(data=view.data, id=view.bot, view={"projects": v.get("projects") or []},
                        state=lambda bid=None: view.state(bid))
    p = routine.garden_project(c)
    if not p or p.get("state") != "done":
        return None
    d = gardenwork.layout(c, p)        # (no rt: a look only, no flags migrated)
    return (d, c) if d and not d.get("invalid") else None


def _holders(view, rx, seen=False):
    """Who else has what matches rx: [dict(kind=store|bot|player, who, where, code, n, area)] — the census's stores and
    players, the other bots' bags (their state files); never my own bag. seen: for the resident's words — the stores as it
    knows them, no players' pockets (storeknow.view); the whole census only decides whether there is a need at all."""
    import stocks
    out = []
    if seen:
        import storeknow
        census = storeknow.view(view.data, view.bot)
    else:
        census = stocks.census(view.data) or {}
    for a in census.get("areas") or []:
        for s in a.get("stores") or []:
            for code, n in (s.get("items") or {}).items():
                if rx.match(code):
                    out.append(dict(kind="store", who=None, code=code, n=int(n), area=a.get("key"),
                                    where="%s %s" % (stocks.KIND_RU.get(s.get("kind"), s.get("kind") or "склад"),
                                                     " ".join(str(v) for v in s.get("pos") or []))))
    for p in census.get("players") or []:
        for code, n in (p.get("items") or {}).items():
            if rx.match(code):
                out.append(dict(kind="player", who=p.get("name"), code=code, n=int(n), area=None, where="у " + str(p.get("name"))))
    for e in view.entries or []:
        if e["id"] == view.bot:
            continue
        body = view.state(e["id"]).get("bot") or {}
        if seen:                # (23.11: another's bag is not seen — only what it holds in its hands)
            from carried import hand_stack
            rows = [hand_stack((body.get("hands") or {}).get(h)) for h in ("right", "left")]
            rows = [r for r in rows if r]
        else:
            rows = (body.get("bag") or []) + (body.get("packs") or [])
        for i in rows:
            if isinstance(i, dict) and rx.match(str(i.get("code") or "")):
                out.append(dict(kind="bot", who=e.get("name"), code=i["code"], n=int(i.get("n", 1)), area=None,
                                where=("в руках: %s" if seen else "сумка: %s") % e.get("name"), hand=bool(seen)))
    return out


def _selling(view, rx):
    """Offers of the other bots that give what matches rx, for anyone or for me: [(seller entry, offer)]."""
    out = []
    for seller, o in view.offers():
        what = str((o.get("give") or {}).get("what") or "").lstrip("=")
        if o.get("task") or not rx.match(what):
            continue
        if o.get("buyer") and str(o["buyer"]).lower() != view.name.lower():
            continue
        out.append((seller, o))
    return out


def _thing_ru(code):
    import routine
    m = re.fullmatch(r"seeds-([a-z]+)", code)
    if m:
        return "семена " + CROPS_GEN.get(m.group(1), m.group(1))
    m = re.fullmatch(r"(pickled)?vegetable-([a-z]+)", code)
    if m:
        return ("соленья: " if m.group(1) else "") + routine.VEG_RU.get(m.group(2), m.group(2))
    return code


def _where_text(view, rows, limit=3):
    """Where the things lie, nearest kinds first: the village's stores, the neighbours' bags, players, other stores."""
    vk = "village-%s" % view.member.get("village")
    agg = {}
    for r in rows:
        if r["kind"] == "store":
            mine = r["area"] == vk
            label, order = "%s (%s)" % (r["where"], "склад деревни" if mine else "база" if r["area"] == "base" else r["area"]), 0 if mine else 3
        elif r["kind"] == "bot":
            label, order = "у %s %s" % (_gen(r["who"]), "в руках" if r.get("hand") else "в сумке"), 1
        else:
            label, order = "у игрока %s" % r["who"], 2
        codes = agg.setdefault((order, label), {})
        codes[r["code"]] = codes.get(r["code"], 0) + r["n"]
    parts = ["%s: %s" % (label, ", ".join("%s ×%d" % (_thing_ru(c), n) for c, n in sorted(codes.items(), key=lambda kv: -kv[1])[:3]))
             for (_order, label), codes in sorted(agg.items())[:limit]]
    return "; ".join(parts) + ("; и ещё %d мест" % (len(agg) - limit) if len(agg) > limit else "")


ASK_ALOUD = "спросить соседей вслух: say to=near 'у кого есть %s?'"


def _askers(view, rows, sells):
    """The options to get the things: fetch from the village's store, ask a neighbour or a player, ask the base's courier,
    buy an offer."""
    import thinktree
    vk = "village-%s" % view.member.get("village")
    opts = []
    store = sorted(((r["n"], r["code"]) for r in rows if r["kind"] == "store" and r["area"] == vk), reverse=True)
    if store:
        opts.append("взять со склада деревни: restock %s" % store[0][1])
    asked = []
    for r in rows:
        if r["kind"] in ("bot", "player") and r["who"] not in asked and len(asked) < 2:
            asked.append(r["who"])
            opts.append("попросить: tell player=%s '…'" % r["who"])
    if any(r["kind"] == "store" and r["area"] == "base" for r in rows):
        names = {int(e["id"]): e.get("name") for e in view.entries or []}
        import courier as _courier
        courier = next((names[int(k)] for k, m in (view.board.get("members") or {}).items()     # (players' "p:Name" skipped)
                        if str(k).isdigit() and int(k) in names and names[int(k)] not in asked
                        and _courier.profile(getattr(view, "data", None) or ctl.data_path(), int(k), view.board)), None)
        if courier:
            opts.append("попросить привезти с базы: tell player=%s '…'" % courier)
    if not store:
        opts.append("поискать в хранилищах, куда не заглядывал(а): склады осмотреть")
    for seller, o in sells[:1]:
        opts.append("купить: " + thinktree._buy_hint(view, seller, o))
    return opts


@check("garden-seeds", "Грядке нечего сеять", who=("line:S",), cooldown=120, prio=5)
def c_garden_seeds(view):
    """Sowing time, the garden tilled, a bed not sown yet whose crop has no seeds in the bag (the routine sows only from
    the bag): another crop for that bed, or its seeds fetched, asked for or bought."""
    import routine
    g = _v_garden(view)
    if not g:
        return None
    d, c = g
    if not routine.sowing_time(c):
        return None
    work = _v_flags(view).get("garden-work") or {}
    beds = work.get("beds") or {}
    n = len(d["beds"])
    if work.get("layout") != d["key"] or not (work.get("ready") or all((beds.get(str(i)) or {}).get("tilled") for i in range(n))):
        return None
    lacking = [(i, crop) for i, crop in enumerate(d["crops"])
               if "sown" not in (beds.get(str(i)) or {}) and not view.has("=seeds-" + crop if crop else "seeds-")]
    if not lacking:
        return None
    i, crop = lacking[0]
    rx = re.compile(r"^seeds-%s$" % crop if crop else r"^seeds-[a-z]+$")
    rows, sells = _holders(view, rx, seen=True), _selling(view, rx)
    names = ", ".join("%d (%s)" % (j + 1, CROPS.get(cr, cr) if cr else "любое") for j, cr in lacking)
    text = "сев идёт, а грядке %s сеять нечего: %s" % (
        names, "семян %s у меня нет" % CROPS_GEN.get(crop, crop) if crop else "у меня нет никаких семян")
    where = _where_text(view, rows)
    if where:
        text += ". Есть: " + where
    if sells:
        import thinktree
        text += ". Продают: " + "; ".join("%s — %s" % (s.get("name"), thinktree._goods(o)) for s, o in sells[:2])
    text += "."
    carried = sorted(((m, c_[len("seeds-"):]) for c_, m in view.bag.items()
                      if c_.startswith("seeds-") and c_[len("seeds-"):] in CROPS and c_[len("seeds-"):] != crop), reverse=True)
    options = ["сеять другое: garden %d %s" % (i + 1, CROPS[carried[0][1]])] if carried else []
    options += _askers(view, rows, sells)
    if any(r["kind"] == "bot" for r in _holders(view, rx)):
        options.append(ASK_ALOUD % ("семена %s" % CROPS_GEN.get(crop, crop) if crop else "семена"))
    if not options:
        options.append("попросить на доске: need add 'семена %sдля огорода'" % ("%s " % CROPS_GEN.get(crop, crop) if crop else ""))
    return Finding(text, key="%s:%s" % (d["key"], ",".join("%d=%s" % (j, cr or "any") for j, cr in lacking)), options=options)


@check("garden-no-seeds", "Огороду деревни нечем сеять", who=("line:S",), cooldown=60, prio=5)
def c_garden_no_seeds(view):
    """Sowing time, the village has a garden (its board's «garden» or a plot «огород»), its beds not all sown by the last
    look, and no seeds anywhere — the bag, the stores, the neighbours, a seller (e12, 12.11 «Проба»: 373 beds, 16 sown,
    four residents saying «семян нет» and waiting; the elder's purpose was «одни пашут, другие собирают семена»). The need
    is said with where seeds come from in the game; what to do is the resident's."""
    import routine
    import seedwork
    import seewords
    from types import SimpleNamespace
    v = view.village
    if not v:
        return None
    ctx = SimpleNamespace(data=view.data, id=view.bot, view=v, state=lambda bid=None: view.state(bid))
    area = seedwork.garden_area(ctx)
    if not area:
        return None
    try:
        if not routine.sowing_time(ctx):
            return None
    except Exception:      # noqa: BLE001 — no game date: not the time to say it
        return None
    rx = re.compile(r"^seeds-[a-z]+$")
    if any(rx.match(c) for c in view.bag) or _holders(view, rx) or _selling(view, rx):
        return None
    rec = (v.get("done") or {}).get(seedwork.DONE_KEY)
    empty = None
    if isinstance(rec, dict) and list(rec.get("area") or []) == list(area):
        if not int(rec.get("n") or 0):
            return None                     # (all sown by the last look)
        empty = "пустых грядок %d из %d" % (int(rec["n"]), int(rec.get("beds") or 0))
    text = "огород деревни у %d,%d (%s): семян нет ни у меня, ни на складах, ни у соседей. %s" % (
        (area[0] + area[2]) // 2, (area[1] + area[3]) // 2, empty or "пустые ли грядки — harvest look=true",
        seewords.SEED_FACT)
    known = seedwork.remembered_wild(view.data, v.get("center") or area[:2], [area] + [list(p["area"]) for p in
                                     v.get("plots") or [] if p.get("area")])
    if known:                               # what the residents saw (poimemory, e17): where to look first
        text += " Помнят жители: " + ", ".join("%s %d %d %d" % (c, p[0], p[1], p[2]) for c, p, _ in known) + "."
    options = ["посмотреть дикие растения вокруг: где дикие культуры",
               "сломать найденные ради семян: dig cells=[[x,y,z],…] only=crop-",
               "торговцы рядом и что продают: traders",
               "help ферма — как растёт и откуда семена"]
    day = None
    try:
        import dayplan
        day = dayplan.game_day(view.data)
    except Exception:      # noqa: BLE001
        pass
    return Finding(text, key="no-seeds:%s:%s" % (",".join(map(str, area)), day), options=options)


@check("flowerpot-stuck", "Цветок не сажается", who=("line:S",), cooldown=180, prio=4)
def c_flowerpot_stuck(view):
    """A flower intention (plantwork.py) failing for hours — no pot there, the pot taken, no such flower to be had, no way
    to it: the routine only retries; take it off, or another flower or pot."""
    import plantwork
    goals = plantwork.goals(view.data, view.bot)
    state = _v_flags(view).get("plantwork") or {}
    seen = view.mem.setdefault("potStuck", {})
    live = {g["id"] for g in goals}
    for k in [k for k in seen if k not in live or (state.get(k) or {}).get("done")]:
        del seen[k]
        view.dirty = True
    now = time.time()
    for n, g in enumerate(goals, 1):
        st = state.get(g["id"]) or {}
        if st.get("done") or not st.get("after"):
            continue                    # planted, or not failing now (the routine is at it or waits for the day)
        if g["id"] not in seen:
            seen[g["id"]] = now         # first seen failing: its hours count from here
            view.dirty = True
            continue
        if now - seen[g["id"]] < STUCK_HOURS * 3600:
            continue
        low = str(st.get("result") or "").lower()
        at = "at=%d,%d,%d" % tuple(g["pot"])
        drop = "снять: flowerpot убрать %d" % n
        if "no flowerpot or planter" in low:
            kind, why = "no-pot", "горшка там нет"
            options = ["заказать горшок: routine make flowerpot 1 to=%d,%d,%d" % tuple(g["pot"]), drop]
        elif "already holds" in low or "someone already planted" in low:
            kind, why = "taken", "в горшке уже другое растение"
            options = [drop, "в другой горшок: flowerpot %s у двери <Имя>" % _flower_ru(g["plant"])]
        elif re.search(r"нет цветка|no carried|nothing to take|took nothing|no flower", low):
            kind, why = "no-flower", "такого цветка нет ни в запасах, ни на месте сбора"
            options = ["другой цветок: flowerpot <цветок> %s" % at, drop]
        elif re.search(r"no path|could not get|cannot reach|stuck|caught", low):
            kind, why = "no-way", "не дойти до горшка или до цветка"
            options = [drop, "в другой горшок: flowerpot %s у двери <Имя>" % _flower_ru(g["plant"])]
        else:
            kind, why = "other", (low.split("failed", 1)[-1].strip() or "посадка не подтверждена")[:100]
            options = [drop, "другой цветок: flowerpot <цветок> %s" % at]
        try:
            import routine
            where = _pot_text(routine.Ctx(view.data, view.bot, view.entries or []), g["pot"])
        except Exception:      # noqa: BLE001 — the coordinates say it too
            where = "в %d,%d,%d" % tuple(g["pot"])
        return Finding("«%s» %s не сажается уже %d ч: %s." % (
            _flower_ru(g["plant"]), where if where.startswith("у ") else "в горшок " + where[2:], (now - seen[g["id"]]) // 3600, why),
            key="%s:%s" % (g["id"], kind), options=options)
    return None


@check("supper-veg", "Ужину не из чего", who=("line:S",), cooldown=240, prio=5)
def c_supper_veg(view):
    """Today the routine gave up the village's supper (flag supper-skip: under two vegetables a bowl in her bag and the
    village's stores) while a neighbour carries vegetables, a store elsewhere keeps them or a bot sells them."""
    import routine
    day = (view.state().get("date") or "").rsplit(",", 1)[0]
    if not day or _v_flags(view).get("supper-skip") != day:
        return None
    rx = re.compile(routine.VEG)
    rows, sells = _holders(view, rx, seen=True), _selling(view, rx)
    carried = not rows and any(r["kind"] == "bot" for r in _holders(view, rx))     # (a neighbour's bag: the body knows)
    if not rows and not sells and not carried:
        return None                     # nobody has any: nothing to decide (the routine forages and roasts roots itself)
    text = "сегодня общего ужина не будет: у меня и на складах деревни меньше двух овощей на миску"
    where = _where_text(view, rows)
    if where:
        text += ". Овощи есть: " + where
    if sells:
        import thinktree
        text += ". Продают: " + "; ".join("%s — %s" % (s.get("name"), thinktree._goods(o)) for s, o in sells[:2])
    options = _askers(view, rows, sells)
    if carried or any(r["kind"] == "bot" for r in _holders(view, rx)):
        options.append(ASK_ALOUD % "овощи на ужин")      # (23.11: whose bag holds them is not seen — asked aloud)
    return Finding(text + ".", key=day, options=options)
