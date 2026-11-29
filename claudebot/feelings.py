"""Чувства тела словами (docs/soul.md «Чувства»; 20.10: «оно чувствует, что ему нужно поесть, что хочется
уюта и тепла и нужен свой дом»).

feelings_text(data, id) -> строка до 300 знаков, только слова, без чисел: голод и однообразие еды (сытость, группы
питания, последние трапезы), холод и тепло (температура места, укрытие, огонь в нескольких шагах), сырость, свет и темнота,
усталость (бодрость характера), боль (здоровье), одиночество (давно ни с кем — по характеру и своим словам в
actions.jsonl), свой угол (дом и кровать на доске). Пример: «Сыт, но надоела рыба. Зябко — сыро, а огня рядом нет.
Темнеет. Ноги гудят.»

Тон спокойный: настроение лишь окрашивает, срывов нет. Чего тело не знает (нет `senses`), о том
молчит — не выдумывает холод или темноту.
"""
import re
import time

import feelflags
import scene

MAX = 300
MEALS_WINDOW = 3 * 3600         # real seconds: the meals that make «надоело» (a game day is 48 real minutes)
TALK_RECENT = 40 * 60           # its own words this recent: not lonely
LONELY_HOURS = 36               # game hours without a talk (mind_defs.json lonelyHours)

# What a meal is, for «надоела рыба»: (word, gender of «надоел…»).
FOOD_KIND = [(r"^fish-", ("рыба", "f")), (r"^(redmeat|bushmeat|poultry)", ("мясо", "n")), (r"^bread-", ("хлеб", "m")),
             (r"^(porridge|grain-)", ("каша", "f")), (r"^pickledvegetable", ("соленья", "pl")),
             (r"^vegetable-", ("овощи", "pl")), (r"^(fruit-|berr)", ("ягоды да фрукты", "pl")),
             (r"^pie-", ("пироги", "pl")), (r"^cheese", ("сыр", "m")), (r"^mushroom", ("грибы", "pl")),
             (r"^pressedmash", ("выжимки", "pl")), (r"^egg", ("яйца", "pl")), (r"^honey", ("мёд", "m")),
             (r"(meal|stew|soup)", ("похлёбка", "f"))]
TIRED_OF = {"m": "надоел", "f": "надоела", "n": "надоело", "pl": "надоели"}
WANT = {"fruit": "фруктов", "vegetable": "овощей", "grain": "хлеба или каши", "protein": "мяса или рыбы",
        "dairy": "молока или сыра"}
FIRE = re.compile(r"^(firepit-lit|fire$|fire-|forge|clayoven|oven|bloomery|brazier|campfire)")


def _g(female, m, f):
    return f if female else m


def meal_kind(code):
    c = str(code or "").split(":")[-1]
    return next((k for pat, k in FOOD_KIND if re.search(pat, c)), None)


def recent_meals(data, bid, now=None):
    """The kinds of its last meals (newest last), from «ate …» in its events within the last few real hours."""
    now = now or time.time()
    out = []
    for e in scene.tail_lines(scene.events_path(data, bid), 400000):
        msg = str(e.get("msg") or "")
        m = re.match(r"^ate ([^;\s]+)", msg)
        if m and now - float(e.get("t") or 0) <= MEALS_WINDOW:
            if e.get("type") == "task" and out and out[-1][0] == m.group(1) and abs(out[-1][1] - e["t"]) < 5:
                continue            # the order's result repeats the body's own «ate» line
            out.append((m.group(1), float(e.get("t") or 0)))
    return [meal_kind(c) for c, _ in out]


def starving(st):
    """Nothing left in it: the game takes its health hour by hour now."""
    b = st.get("bot") or {}
    sat, top = b.get("sat"), b.get("satMax") or 1500
    return isinstance(sat, (int, float)) and sat / float(top or 1500) < 0.02


def hunger_words(st, data, bid, female):
    b = st.get("bot") or {}
    sat, top = b.get("sat"), b.get("satMax") or 1500
    if not isinstance(sat, (int, float)):
        return ""
    share = sat / float(top or 1500)
    if starving(st):
        # The body dies of it, and it must know (20.10 lab: Борислав and Агафья starved hearing «живот сводит» and
        # «саднят ушибы» while their health went for hunger).
        base = _g(female, "Изголодался: силы уходят с каждым часом, без еды тело скоро не выдержит",
                  "Изголодалась: силы уходят с каждым часом, без еды тело скоро не выдержит")
    elif share < 0.1:
        base = _g(female, "Голоден, живот сводит", "Голодна, живот сводит")
    elif share < 0.3:
        base = "Хочется есть"
    elif share < 0.55:
        base = "Можно бы и перекусить"
    elif share >= 0.8:
        base = _g(female, "Сыт", "Сыта")
    else:
        base = ""
    dull = ""
    meals = [k for k in recent_meals(data, bid) if k]
    if len(meals) >= 3 and len({k[0] for k in meals[-3:]}) == 1:
        word, gender = meals[-1]
        dull = "%s %s" % (TIRED_OF[gender], word)
    else:
        nut = (st.get("senses") or {}).get("nutrition") or {}
        vals = {k: v for k, v in nut.items() if isinstance(v, (int, float))}
        if len(vals) >= 4 and max(vals.values()) >= 0.5 and sum(1 for v in vals.values() if v < 0.15) >= 3:
            low = min((k for k in vals if k in WANT), key=lambda k: (vals[k], k != "vegetable"), default=None)
            if low:
                dull = "всё одно и то же, хочется %s" % WANT[low]
    if base and dull:
        return base + (", но " if share >= 0.55 else ", и ") + dull
    return base or (dull[:1].upper() + dull[1:])


def fire_near(st, r=4.0):
    """True if a fire burns within r steps (the body's sight), None if the body tells nothing of what it sees."""
    sight = st.get("sight")
    if not isinstance(sight, list):
        return None
    for s in sight:
        what = str(s.get("what") or "").split(":")[-1]
        d = s.get("d")
        if not isinstance(d, (int, float)) or d > r:
            continue
        lit = re.search(r"горит|lit\b|burn", str(s.get("extra") or ""), re.I)
        if what.startswith(("firepit-lit", "fire")) or (FIRE.match(what) and lit):
            return True
    return False


def warmth_words(st, female):
    sen = st.get("senses") or {}
    temp = sen.get("temp")
    rain = sen.get("rain") or 0
    wet = bool(sen.get("wet")) or (rain > 0.1 and sen.get("sheltered") is False)
    fire = fire_near(st)
    if not isinstance(temp, (int, float)):
        return _g(female, "Промок", "Промокла") if wet else ""
    eff = temp + (6 if sen.get("indoors") else 3 if sen.get("sheltered") else 0)
    if not feelflags.COLD_WORDS and eff <= 32:
        return _g(female, "Промок", "Промокла") if wet else ""
    if fire and eff < 18:
        return "У огня тепло" + (", одежда сохнет" if wet else "")
    if eff < -12:
        cold = "Мороз пробирает до костей"
    elif eff < -2:
        cold = "Холодно, пальцы стынут"
    elif eff < 6:
        cold = "Зябко"
    elif eff > 32:
        return "Жарко и душно" + (", рубаха липнет к спине" if wet else "")
    else:
        return _g(female, "Промок, но не холодно", "Промокла, но не холодно") if wet else ""
    if wet:
        return cold + (" — сыро, а огня рядом нет" if fire is False else " и сыро")
    return cold + (", а огня рядом нет" if fire is False else "")


def _torch(st):
    hands = (st.get("bot") or {}).get("hands") or {}
    return any(re.search(r"torch.*-lit", str(v or "")) for v in hands.values())


def light_words(st):
    sen = st.get("senses") or {}
    light = sen.get("light")
    torch = _torch(st)
    if not feelflags.DARK_WORDS:
        if isinstance(light, (int, float)):
            return ""
        day = scene.daytime_words(st)
        return "Светает" if day.startswith("раннее утро") else ""
    if isinstance(light, (int, float)):
        if light < 4:
            return "Темно — светит лишь факел" if torch else "Темно, почти ничего не видно"
        if light < 8:
            return "Сумрачно"
        day = scene.daytime_words(st)
        return "Темнеет" if "смерка" in day or "темнеет" in day else ""
    day = scene.daytime_words(st)
    if not day:
        return ""
    if "смерка" in day or "темнеет" in day:
        return "Темнеет"
    if day == "ночь" and not sen.get("indoors"):
        return "Ночь — светит лишь факел" if torch else "Ночь, темно"
    if day.startswith("раннее утро"):
        return "Светает"
    return ""


def _off(st, need):
    """The need is off: for everyone (mind.NEEDS_OFF, 12.11) or by the admin (mind.json frozen)."""
    import mind
    return mind.need_off(st, need)


def tired_words(mind, female):
    rest = (mind.get("needs") or {}).get("rest")
    if not isinstance(rest, (int, float)) or _off(mind, "rest"):
        return ""
    if rest < 0.12:
        return "Глаза слипаются, валишься с ног"
    if rest < 0.3:
        return "Ноги гудят"
    if rest < 0.5:
        return _g(female, "Устал", "Устала")
    return ""


def pain_words(st):
    b = st.get("bot") or {}
    hp, top = b.get("hp"), b.get("hpMax") or 15
    if not isinstance(hp, (int, float)) or not top:
        return ""
    share = hp / float(top)
    if starving(st):        # the health goes for hunger, not for bruises (hunger_words says it)
        return "Еле на ногах" if share < 0.3 else ""
    return "Всё тело болит, еле на ногах" if share < 0.3 else "Раны ноют" if share < 0.6 else \
        "Саднят ушибы" if share < 0.9 else ""


def last_words_at(data, bid):
    """When it last said something itself (say/tell in brain/actions.jsonl), real time, or None."""
    last = None
    for a in scene.tail_lines(scene.brain_path(data, bid, "actions.jsonl"), 200000):
        if re.match(r"^(say|tell)\b", str(a.get("cmd") or "")):
            last = max(last or 0, float(a.get("t") or 0))
    return last


def lonely_words(data, bid, st, mind, female, now=None):
    now = now or time.time()
    said = last_words_at(data, bid)
    if said and now - said < TALK_RECENT:
        return ""
    for s in st.get("sight") or []:
        if s.get("kind") in ("player", "bot") and (s.get("d") or 99) <= 8 and s.get("name") != st.get("name"):
            return ""                                   # someone is right here
    situ = {x[0] for x in mind.get("situ") or [] if isinstance(x, list) and x}
    lonely = "lonely" in situ
    if not mind:
        lonely = said is not None and now - said > 4 * 3600
    elif "lonely" not in situ and isinstance(mind.get("h"), (int, float)) and isinstance(mind.get("lastTalk"),
                                                                                       (int, float)):
        lonely = mind["h"] - mind["lastTalk"] > LONELY_HOURS
    return _g(female, "Давно ни с кем не говорил по душам", "Давно ни с кем не говорила по душам") if lonely else ""


def bag_words(st):
    """How full the bag is, by its places (a stack of 64 clay is one), and what takes the most of them — no word of what
    to do (21.10: «1/20 инвентарь пуст… 19/20 почти полон»; Тимофей's 37 meat lay on the ground by a bag full
    of clay and grass, and he starved)."""
    b = st.get("bot") or {}
    size = ((b.get("inv") or {}).get("backpack") or {}).get("size")
    cap = int(size) - 4 if isinstance(size, (int, float)) and size > 4 else 16     # (its 4 places are the backpacks themselves)
    slots = [i for i in b.get("bag") or [] if i.get("code") and int(i.get("n") or 0) > 0]
    used = len(slots)
    if not used:
        return "Сумка пуста: 0 из %d мест" % cap
    share = used / float(cap)
    head = ("Сумка полна, новое класть некуда" if used >= cap else "Сумка почти полна" if share >= 0.8
            else "Сумка наполовину полна" if share >= 0.5 else "В сумке")
    out = "%s: занято %d из %d мест" % (head, used, cap)
    if share >= 0.5:
        by = {}
        for i in slots:
            by[str(i["code"])] = by.get(str(i["code"]), 0) + 1
        top = [kv for kv in sorted(by.items(), key=lambda kv: -kv[1]) if kv[1] > 1][:3]     # (one place each says nothing)
        if top:
            out += "; больше всего места у: " + ", ".join("%s (%d)" % (scene.ru_name(c, "item"), n) for c, n in top)
    # the tools in it, as a player sees them on the belt (21.10 lab: Любава asked Велимир for his firestarter all
    # evening with her own in her bag, picked up by the body; «огниво пропало с земли»)
    tools = list(dict.fromkeys(scene.ru_name(str(i["code"]), "item") for i in slots if i.get("dur") or i.get("durMax")))
    if tools:
        out += "; инструменты в сумке: " + ", ".join(tools[:6])
    return out


BAG_KINDS = 18                # kinds named in the bag line, the rest «…ещё N» (20.11 e252: «крица» sat in the cut tail, and it said «нет»)


def bag_line(st):
    """The bag in one line, in every soul turn (14.11 «Проба» Путята: «нпс идёт к глине, но его инвентарь полон… агенту
    нужно постоянно отдавать инфу, сколько у него ячеек и чем они заняты»): places taken of the whole, free, bags worn of
    the four holders, what lies in it by kind with counts (the most places first), a bag lying loose to put on, and — when
    nothing more fits — what that means for gathering. Empty when the body is not in the world."""
    import efficiency
    b = (st or {}).get("bot") or {}
    c = efficiency.capacity(b) if b else None
    if not c:
        return ""
    slots = [i for i in b.get("bag") or [] if isinstance(i, dict) and i.get("code") and int(i.get("n") or 0) > 0]
    free = max(0, c["cap"] - c["used"])
    head = "Сумка: занято %d из %d мест, свободно %d; сумок надето %d из %d" % (
        c["used"], c["cap"], free, len(c["bags"]), efficiency.HOLDERS)
    by = {}
    for i in slots:
        code = str(i["code"]).split(":")[-1]
        row = by.setdefault(code, [0, 0])
        row[0] += 1
        row[1] += int(i.get("n") or 1)
    rows = sorted(by.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))
    what = ", ".join("%s ×%d" % (scene.ru_name(code, "item"), n) for code, (_pl, n) in rows[:BAG_KINDS])
    if len(rows) > BAG_KINDS:
        what += ", …ещё %d видов (`bag` — всё)" % (len(rows) - BAG_KINDS)
    out = head + (". Лежит: " + what if what else ". Пуста")
    if free == 0:
        out += (". ПОЛНА: добытое не поместится и пропадёт — сперва освободи место (storeall на склад, give соседу, "
                "лишнее drop), потом за добычей")
    elif free <= 2:
        out += ". Почти полна: за добычей — сперва освободи место"
    loose = [k for k in by if efficiency.bag_places(k)]
    if loose and c["holders"] > 0:
        out += ". Лежит %s — надень: wear what=%s" % (efficiency.bag_name(loose[0]),
                                                    "basket" if loose[0].startswith("basket-") else "backpack")
    return out


def hands_words(st):
    """What its hands hold, in words: 21.10 lab, Тимофей saw a flint knife in Будимир's hand and asked for it; Будимир
    said «ножа у меня при себе нет» — not a lie: his turn told him his bag, never his hands. Empty when they are empty."""
    hands = (st.get("bot") or {}).get("hands") or {}
    out = []
    for side, word in (("right", "в правой"), ("left", "в левой")):
        code = re.sub(r"\s*\(.*$", "", str(hands.get(side) or "")).strip()      # «knife-generic-flint (117/130)»
        if code:
            out.append("%s %s" % (word, scene.ru_name(code, "item")))
    return ("В руках: " + ", ".join(out)) if out else ""


def home_words(data, bid, st):
    m = scene.member(data, bid)
    if not m.get("home") and not m.get("bed"):
        return "Своего угла нет"
    me = scene._me(st)
    if me and scene.where_am_i(data, bid, st, me).startswith("Ты у себя дома"):
        return "Дома, в своём углу"
    return ""


def mood_words(mind):
    out = []
    joy = (mind.get("needs") or {}).get("joy")
    if isinstance(joy, (int, float)) and joy < 0.2 and not _off(mind, "joy"):
        out.append("Скучно, хочется отвлечься")
    mood = mind.get("mood")
    if isinstance(mood, (int, float)):
        if mood < 25:
            out.append("На душе тяжело")
        elif mood > 75:
            out.append("На душе светло")
    return out


def needs_off_words(mind):
    """The admin switched a need off (the panel's «выкл»: mind.json frozen): said every turn, not once — 21.10:
    «выключим голодание и сон… посмотреть, как они отреагируют, пойдёт ли развитие деревни дальше»."""
    import mind as _mind
    fz = mind.get("frozen") or {}
    if _mind.need_gone("rest"):
        # 12.11: rest and leisure off for everyone — said as a fact of this world, not as the admin's switch
        return ("Голода сейчас нет — админ его отключил: есть не нужно. " if fz.get("food") else "") + \
            "Усталости нет: спать и отдыхать не нужно"
    if fz.get("food") and fz.get("rest"):
        return "Голода и усталости сейчас нет — админ их отключил: есть и спать не нужно"
    if fz.get("food"):
        return "Голода сейчас нет — админ его отключил: есть не нужно"
    if fz.get("rest"):
        return "Усталости сейчас нет — админ её отключил: спать не нужно"
    return ""


def feelings_text(data, bid):
    """How its body feels now, in words (≤300 chars), most pressing first."""
    st = scene.state(data, bid)
    b = st.get("bot")
    if not b:
        return "Тела сейчас нет — ты не в мире."
    female = bool(b.get("female"))
    mind = scene.mind_state(data, bid)
    parts = [pain_words(st), hunger_words(st, data, bid, female), warmth_words(st, female), light_words(st),
             tired_words(mind, female), lonely_words(data, bid, st, mind, female), home_words(data, bid, st)]
    parts += mood_words(mind)
    parts = [p for p in parts if p]
    out = ""
    for p in parts:
        line = (out + " " if out else "") + p + "."
        if len(line) > MAX:
            break
        out = line
    return out or "Тело в порядке, ничего не беспокоит."
