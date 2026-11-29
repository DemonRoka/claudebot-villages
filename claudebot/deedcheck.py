"""Проверяющий по факту. После задания отдельный проверяющий смотрит на
сумку, сундуки и блоки и решает, выполнено ли оно; нет — конкретное замечание, и исполнитель пробует снова с ним).

Улика: 22.10 12:44 игрок дал Михаилу (бот 9) много серебряной руды разных сортов: «всё переплавить и отлить в
слитки». Агент раздробил один сорт, сказал «из руды вышло 49, остаток … оставлю», а в сумке лежали
ore-rich-quartz_nativesilver-shale ×13, ore-medium-… ×5, ore-poor-… ×12; в 12:54 «всю руду раздробил» — а ещё 3 куска.
Добил только после двух замечаний игрока. И старое той же породы: «сказал “отдал”, а give не было» (e293, e310, e415).

Здесь всё кодом, без модели:
  1. Дело с проверяемой целью (capture): слова игрока жителю («переплавь всё серебро», «отдай мне мясо», «сложи сено в
     амбар», «сделай 3 кирки»), своё обещание жителя («отдам тебе 5 брёвен»), todo add. Цель — что (по коду вещи; все
     сорта и породы одного металла — одно дело), сколько, кому/куда: kind use|give|store|make.
  2. Сверка (status) — сумка и руки (state.json), передачи и выработка в событиях (gave, crafted, cast, put).
  3. Когда сверять: житель говорит «готово/всё/больше нет/отдал» (speechcheck зовёт claim — неправда не уходит, одна
     строка фактов); кончился его приказ (brains.take → after_order: замечание в следующий ход, тот и так будет);
     дело стоит без приказов (tick, раз в IDLE). Выполнено — тихо: дело закрыто, строка в дневник.
  4. Предел: LIMIT неудачных сверок одного дела — дело «не вышло»: житель честно говорит игроку, почему, дело уходит
     смотрителю (help.jsonl), сам больше не повторяет.
Ошибка проверки ничего не держит и не ломает ход.
"""
import json
import jsonio
import os
import re
import time

LIMIT = 4                   # failed checks of one deed: then it is given up, told honestly, the overseer gets it
OPEN_TTL = 4 * 3600         # an open deed older than this is dropped (the talk moved on)
IDLE = 600                  # an open unmet deed with no order of its own this long: a remark wakes it
INGOT = 20                  # nuggets or bits to an ingot (100 units, 5 each): fewer left is «на сколько хватит»
MAX_OPEN = 4

# Metals: (word stem, metal, the ore minerals of it in the codes, its name in the remarks).
METALS = [
    (r"серебр", "silver", r"nativesilver", "серебро"),
    (r"золот", "gold", r"nativegold", "золото"),
    (r"мед(?:ь|и|ью|н)", "copper", r"nativecopper|malachite", "медь"),
    (r"олов", "tin", r"cassiterite", "олово"),
    (r"свин(?:ец|ц)", "lead", r"galena", "свинец"),
    (r"цинк", "zinc", r"sphalerite", "цинк"),
    (r"висмут", "bismuth", r"bismuthinite", "висмут"),
    (r"желез", "iron", r"limonite|hematite|magnetite", "железо"),
    (r"титан", "titanium", r"ilmenite", "титан"),
    (r"никел", "nickel", r"pentlandite", "никель"),
]
OF_METAL = {"silver": "серебра", "gold": "золота", "copper": "меди", "tin": "олова", "lead": "свинца", "zinc": "цинка",
            "bismuth": "висмута", "iron": "железа", "titanium": "титана", "nickel": "никеля"}
GRADES = {"rich": "богатой", "medium": "средней", "poor": "бедной", "bountiful": "обильной"}
COAL = r"bituminouscoal|lignite|anthracite"
# Things by words: (word regex, item code regex, name).
THINGS = [
    (r"бр[её]в[её]?н\w*|бревн\w*", r"^log-", "брёвна"),
    (r"полен\w*|полень\w*|дров\w*", r"^firewood$", "дрова"),
    (r"палк\w*|палок|палочк\w*", r"^stick$", "палки"),
    (r"факел\w*", r"^torch-", "факелы"),
    (r"мяс\w*", r"meat|poultry", "мясо"),
    (r"сен[оау]|сена", r"^hay", "сено"),
    (r"сух\w* трав\w*", r"^drygrass$", "сухая трава"),
    (r"кор(?:ень|н[иейя]\w*|ешк\w*|ешок)", r"root$", "корни"),
    (r"глин\w*", r"^clay-", "глина"),
    # A knife before its stuff: «кремневый нож, что я тебе отдал, верни» is the knife (24.11 «Тест-100» e10: Вышата's words
    # became Любомир's give-flint deed, failed four times); «кремнёвый/медный …» is what a thing is made of, not flint.
    (r"нож(?:ик)?\w*", r"^knife-", "ножи"),
    (r"кремень|кремн(?:я|ю|ем|е|и|ей|ям|ями|ях)(?![а-яё])|кремешк\w*", r"^flint$", "кремень"),
    (r"лопат\w*", r"^shovel-", "лопаты"),
    (r"топор\w*", r"^axe-", "топоры"),
    (r"кирк[аиуео]\w*|кирок", r"^pickaxe-", "кирки"),
    (r"мотыг\w*", r"^hoe-", "мотыги"),
    (r"досок|доск\w*", r"^plank-", "доски"),
    (r"гвозд\w*", r"^metalnails", "гвозди"),
    (r"уг(?:ол[ья]?|л[яьеи]\w*)", r"^charcoal$|^ore-(?:%s)" % COAL, "уголь"),
    (r"зерн\w*", r"^grain-", "зерно"),
    (r"рыб\w*", r"^fish-", "рыба"),
    (r"ягод\w*", r"^fruit-", "ягоды"),
    (r"шкур\w*", r"^hide-", "шкуры"),
    (r"камн\w*|камен\w*|камуш\w*", r"^stone-", "камни"),
    (r"руд\w*", r"^ore-(?!%s)" % COAL, "руда"),
    (r"самород\w*", r"^nugget-", "самородки"),
    (r"кусоч\w*|кусочк\w*", r"^(?:metalbit|nugget)-", "кусочки"),
    (r"слит\w*", r"^ingot-", "слитки"),
]
NUMBER_WORDS = {"один": 1, "одна": 1, "одно": 1, "одну": 1, "два": 2, "две": 2, "пару": 2, "три": 3, "четыре": 4,
                "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "двенадцать": 12,
                "пятнадцать": 15, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "сто": 100}

ALL_RX = re.compile(r"\b(?:вс[её]|всю|всей|весь|всех|целиком|до конца|остат\w*)\b|сколько хватит", re.I)
USE_RX = re.compile(r"\b(?:пере?плав\w*|распла\w*|раздроб\w*|дроб[иь]\w*|перекуй\w*|перекова\w*|переработ\w*|"
                    r"отле[йя]\w*|отлить|отолью|переплавлю|раздроблю)", re.I)
GIVE_RX = re.compile(r"\b(?:дай|дайте|отдай\w*|передай\w*|принеси\w*|верни\w*|отдам|передам|принесу|верну|отнеси|отнесу|"
                     r"занеси|занесу|отдать|передать|принести|вернуть|отнести|занести)\b", re.I)
# (imperatives only: «положил(а) 11 палок в сундук, возьми там» — Марфа, 14.11 — is her report, not an order for the
# hearer to put sticks away: `положи\w*` took the past «положил», and the check waited for sticks of someone else's)
STORE_RX = re.compile(r"\b(?:(?:сложи|положи|убери|разложи)(?:те|-ка)?|сложу|положу|уберу|отнеси|отнесу|занеси|занесу|"
                      r"разложу|спрячь|убрать|отнести|занести)\b", re.I)
PLACE_RX = re.compile(r"\b(?:в|на)\s+(?:\w+\s+)?(амбар\w*|склад\w*|сундук\w*|ящик\w*|корзин\w*|погреб\w*|кладов\w*|"
                      r"хранилищ\w*|сарай\w*|стойк\w*)", re.I)
MAKE_RX = re.compile(r"\b(?:сделай\w*|сделаю|скрафти\w*|изготов\w*|выкуй\w*|выкую|скуй\w*|скую|свари\w*|сварю|испеки|"
                     r"испеку|сплети|сплету|накопай\w*|накопаю|собери\w*|соберу|наруби\w*|нарублю|добудь\w*|добуду|"
                     r"налови\w*|наловлю|отлей\w*|отолью|нажги|нажгу|наколи|наколю|сделать|выковать|сковать|сварить|"
                     r"испечь|сплести|накопать|нарубить|добыть|наловить)\b", re.I)
HOLD_RX = re.compile(r"\b(?:собери\w*|соберу|достань\w*|достану|набери\w*|наберу|запаси\w*|запасу|раздобудь\w*|"
                     r"возьми\w*|найди\w*)\b", re.I)
GAVE_RX = re.compile(r"\b(?:отдал|передал|принес|принёс|отнес|отнёс|вручил)\w*", re.I)
# «All at once»: the asker wants it in one hand-over, not piece by piece (16.11 «Проба» e168: the elder «наколи все и потом
# принеси оптом» — Ульяна gave her 256 firewood by 4–12, the check itself said «получил(а) 40 из 256 … отдай»).
BULK_RX = re.compile(r"\bоптом\b|\b(?:все|всё)\s+(?:разом|сразу)\b|\bсразу\s+(?:все|всё)\b|\bразом\b|"
                     r"\bодн(?:им|ой)\s+(?:разом|ходкой|партией|кучей)\b|\bза\s+(?:один|1)\s+раз\b|\bне\s+по\s+частям\b|"
                     r"\bне\s+(?:по\s+)?(?:одной|немногу|чуть-чуть|понемногу)\b", re.I)
# ...said in an ask to bring or give (17.11 review of e168: «сразу всё не успею» is no ask; «оптом» alone is).
BULK_ASK_RX = re.compile(r"\bоптом\b|\b(?:дай|дайте|отдай\w*|передай\w*|принеси\w*|неси\w*|несите|занеси\w*|отнеси\w*|"
                         r"тащи\w*|притащи\w*|вези|привези\w*|доставь\w*|верни\w*|собери\w*|накопи\w*|копи|наколи\w*|"
                         r"набери\w*|сложи\w*)\b", re.I)
PROMISE_RX = re.compile(r"\b(?:отдам|передам|принесу|верну|отнесу|занесу|сложу|положу|уберу|разложу|переплавлю|"
                        r"раздроблю|отолью|перекую|сделаю|выкую|скую|сварю|испеку|сплету|накопаю|соберу|нарублю|"
                        r"добуду|наловлю|нажгу|наколю)\b", re.I)
# Words of a deed done: «готово», «всё раздробил», «больше нет», «отдал тебе».
DONE_RX = re.compile(r"\bготов[оа]?\b|\b(?:сделал|сделала|закончил|закончила|доделал|доделала|раздробил\w*|переплавил\w*|"
                     r"отлил\w*|отдал\w*|передал\w*|сложил\w*|положил\w*|убрал\w*|отн[её]с\w*|перен[её]с\w*|выковал\w*)\b|"
                     r"\bбольше\s+(?:нет|нечего|ничего)\b|\bне\s+осталось\b|\bвс[её]\s+(?:сделан\w*|готов\w*)", re.I)
# …but not when it says itself that it is not done: «раздробил не всё», «ещё не», «осталось 30».
NOT_DONE_RX = re.compile(r"\bне\s+вс[её]\b|\bещ[её]\s+не\b|\bне\s+(?:до)?(?:сделал|закончил|раздробил|переплавил|отдал)|"
                         r"остал\w*\s+(?:ещё\s+)?\d|\bпотом\b|\bсейчас\s+(?:дроблю|плавлю|отдам|сделаю)", re.I)


def _dir(data, bot):
    return os.path.join(data, "claudebots", str(bot))


def _read(path):
    return jsonio.read(path)


def _path(data, bot):
    return os.path.join(_dir(data, bot), "brain", "deeds.json")


def load(data, bot):
    d = _read(_path(data, bot))
    return d if isinstance(d, dict) and isinstance(d.get("deeds"), list) else {"deeds": []}


def save(data, bot, book):
    path = _path(data, bot)
    try:
        jsonio.write(path, book, indent=1)
    except OSError:
        pass


def open_deeds(book, now=None):
    now = now or time.time()
    return [d for d in book["deeds"] if d.get("state") == "open" and now - float(d.get("t") or 0) < OPEN_TTL]


# ---- the goal from words ----

def _metal_of_words(text, near=None):
    """(metal, minerals, name) named in the words; several — the one nearest to position `near` (the verb: «как
    закончишь серебряные слитки, отлей ещё свинцов» is lead), else the first."""
    found = []
    for stem, metal, minerals, name in METALS:
        for m in re.finditer(r"(?<![а-яё])" + stem, text, re.I):
            found.append((m.start(), (metal, minerals, name)))
    if not found:
        return None
    if near is None:
        return min(found)[1]
    return min(found, key=lambda f: abs(f[0] - near))[1]


def _number(text, at):
    """How many: a number among the three words right before the thing (`at`) — «сделай 3 железные кирки», «пять
    брёвен»; a number elsewhere (coordinates, «сытость 38%», «у тебя 12 корней») is not the deed's."""
    if at is None:
        return None
    for w in reversed(re.findall(r"[а-яёa-z0-9]+", text[:at].lower())[-3:]):
        if w.isdigit():
            return int(w) if 0 < int(w) < 1000 else None
        if w in NUMBER_WORDS:
            return NUMBER_WORDS[w]
    return None


def _thing(text, metal=None, after=None, floor=0):
    """{label, rx, metal, at} of the thing named in the words, or None: the first thing word after the verb (`after`),
    else the first. A metal with ore/nuggets/bits words or none — every raw stage of it (all sorts and rocks of its ore
    are one deed). floor: looking back from the verb stops there (another verb before it: «сделай Милаве лоток из
    бревна … и отдай ей» — the log is the tray's stuff, not what is given)."""
    low = text.lower()
    found = []
    for word, rx, name in THINGS:
        for m in re.finditer(r"(?<![а-яё])(?:%s)" % word, low):
            found.append((m.start(), (word, rx, name)))
    found.sort(key=lambda f: f[0])
    if after is None:
        pick = found[0] if found else None
    else:
        # after the verb in its clause («отдай мне 5 брёвен»), else before it in its sentence («руду, что достанешь, всю
        # отдай Михаилу, пускай он слитки отливает» is the ore); never another sentence («щуп кую. Принесу тебе»)
        end = re.compile(r"[,.!?;]").search(low, after)
        pick = next((f for f in found if after < f[0] < (end.start() if end else len(low))), None)
        if pick is None:
            start = max([low.rfind(c, 0, after) for c in ".!?;"] + [floor - 1])
            pick = next((f for f in reversed(found) if start < f[0] < after), None)
    named = pick[1] if pick else None
    out = _thing_of(named, metal)
    if out:
        out["at"] = pick[0] if pick else None
    return out


def _thing_of(named, metal):
    if metal:
        m, minerals, mname = metal
        stage = named[2] if named else ""
        if stage == "слитки":
            return {"label": "слитки (%s)" % mname, "rx": r"^ingot-%s$" % m, "metal": m}
        if stage in ("", "руда", "самородки", "кусочки"):
            return {"label": "%s: руда, самородки, кусочки" % mname,
                    "rx": r"^(?:ore-\w+-(?:quartz_)?(?:%s)-|nugget-(?:%s)$|metalbit-%s$)" % (minerals, minerals, m), "metal": m}
        if named:                           # «железные кирки»: the thing of that metal
            return {"label": "%s (%s)" % (named[2], mname), "rx": named[1].rstrip("-$") + r".*%s" % m, "metal": None}
    if named:
        return {"label": named[2], "rx": named[1], "metal": None}
    return None


def _thing_in_bag(text, after, codes):
    """A thing not in THINGS, by the game's Russian names of what lies in the bag (scene.ru_name: «капусту» —
    vegetable-cabbage «капуста»): the nouns of the verb's clause against those names. {label, rx, metal, at} or None."""
    try:
        import scene
    except Exception:      # noqa: BLE001
        return None
    low = text.lower()
    end = re.compile(r"[,.!?;]").search(low, after + 1)
    clause = low[after:end.start() if end else len(low)]
    words = [(m.start() + after, m.group()) for m in re.finditer(r"[а-яё]{4,}", clause)][1:]   # (the verb itself off)
    # The place is no thing: «отнести на склад деревни» — «деревни» is whose store, not the wooden tongs in the bag
    # (23.11 «Проба» e269: Марфа's «уголь в яме готов. Можно выкопать и отнести на склад деревни?» became Ярополк's
    # store-the-tongs deed, failed four times). Off: the place phrase with the word after it, a word right after a
    # preposition («у курятника», «в яме»).
    off = set()
    for pm in PLACE_RX.finditer(clause):
        nxt = re.compile(r"\s*([а-яё]+)").match(clause, pm.end())
        off.update(range(pm.start() + after, (nxt.end() if nxt else pm.end()) + after))
    for pm in re.finditer(r"(?<![а-яё])(?:в|во|на|к|ко|у|до|из|от|по|под|над|за|при|около|возле)\s+([а-яё]+)", clause):
        off.update(range(pm.start(1) + after, pm.end(1) + after))
    words = [(at, w) for at, w in words if at not in off]
    for at, w in words:
        stem = w[:max(4, len(w) - 2)]
        hit = []
        for c in codes:
            name = str(scene.ru_name(c) or "").lower()
            if any(x.startswith(stem) for x in re.findall(r"[а-яё]+", name)):
                hit.append((c, name))
        if hit:
            return {"label": hit[0][1], "rx": "^(?:%s)$" % "|".join(re.escape(c) for c, _ in hit), "metal": None, "at": at}
    return None


# A give of what the hearer is yet to get: a verb of its own in the future before the give («добудешь», «наберёшь»,
# «поймаешь», «сделаешь») or «когда/если/как только …» — the deed waits for a new one, the bag's own are not asked.
LATER_GET_RX = re.compile(r"(?<![а-яё])[а-яё]{2,}(?:ешь|ёшь|ишь)(?![а-яё])|\b(?:когда|если|как только|как будет|будет)\b",
                          re.I)
SENTENCE_RX = re.compile(r"[^.!?;\n]+")
PRONOUN_RX = re.compile(r"\b(?:ему|ей|им|него|неё|нее|них)\b", re.I)
VERBS = (USE_RX, MAKE_RX, GIVE_RX, STORE_RX)


def parse_all(text, speaker=None, names=(), codes=(), me=None):
    """Every checkable goal of a request, sentence by sentence (23.10 lab: «Мирослав голодает до смерти. Отдай ему мясо
    сейчас, give. Потом принеси мне 6 головок рогоза» is meat for Мирослав and reeds for the elder — not meat for the
    elder; «у тебя 7 кусков мяса: отдай Мирославу 3 сразу, 2 Забаве» is 3 for him and 2 for her). me: its own name (a
    line begins with it: «Ратмир, …» is no one to give to)."""
    t = str(text or "")
    out, seen = [], set()
    for m in SENTENCE_RX.finditer(t):
        if not any(v.search(m.group()) for v in VERBS):
            continue
        for g in _request(t[:m.end()], m.start(), speaker, names, codes, me):
            key = (g["kind"], g["thing"]["rx"], g.get("to"))
            if key not in seen:
                seen.add(key)
                g["text"] = m.group().strip()[:200] if len(t) > 200 else t.strip()
                out.append(g)
    return out


def _request(t, start, speaker, names, codes, me):
    """The goals of the sentence that begins at `start` of t (t ends with it: what was said before it is its context)."""
    sent = t[start:]
    use, make = USE_RX.search(sent), MAKE_RX.search(sent)
    give, store = GIVE_RX.search(sent), STORE_RX.search(sent)
    # «верну ей уголь», «отдам», «принесу» are the speaker's own promise, not a request to the hearer (15.11 «Проба»:
    # Ярополк's «верну ей уголь» heard by Василиса became her give-coal deed, open an hour and a half)
    use, make, give, store = [None if m and PROMISE_RX.fullmatch(m.group().lower()) else m for m in (use, make, give, store)]
    if not (use or make or give or store):
        return []
    if use or (make and not give):
        verb = use or make
    elif give and make and make.start() < give.start():
        # «наколи 10 поленьев … и отдай Мирославу»: the give is of what was made — its thing is the make's object, in
        # the first words after it; «сделай Милаве лоток из бревна … и отдай ей» — a tray, not a thing we know: nothing
        obj = _object(t, start + make.start(), start + make.end(), codes)
        if not obj:
            return []
        n_made = _number(t, obj.get("at"))
        whom = _whom(t, start, start + give.end(), speaker, names, me)
        return [_goal("give", obj, k if k is not None else n_made, False, who, None) for who, k in whom]
    else:
        verb = give or store
    at = start + verb.start()
    metal = _metal_of_words(t, at)
    thing = _thing(t, metal, at, start)
    if not thing and codes and (give or store):
        thing = _thing_in_bag(t, at, codes)
    if not thing:
        return []
    every = bool(ALL_RX.search(sent))
    n = _number(t, thing.pop("at", None)) if (thing.get("at") or 0) > at else None
    place = PLACE_RX.search(sent)
    raw = bool(metal) and (thing.get("metal") or thing["rx"].startswith("^ingot"))
    if raw and (use or (make and every)):
        # «переплавь всё серебро», «из всей руды и кусочков серебра изготовь слитки»: none of its raw metal left;
        # «отлей 3 слитка серебра» — three ingots
        if n and not every and thing["rx"].startswith("^ingot"):
            return [_goal("make", thing, n, every, None, place)]
        return [_goal("use", _thing_of((None, None, "руда"), metal), None, True, None, place)]
    if use and not metal and re.search(r"руд", sent, re.I):
        return []                           # «переплавь руду» with no metal: not one deed to check
    if store and place:
        return [_goal("store", thing, n, every, None, place)]
    if give:
        whom = _whom(t, start, at + len(verb.group()), speaker, names, me)
        out = [_goal("give", thing, k if k is not None else (n if len(whom) == 1 else None), every, who, place)
               for who, k in whom]
        if LATER_GET_RX.search(sent[:give.start()]):
            # «Шкуру добудешь, отдай мне»: the one still to be got, not one in the bag now (24.11 «Тест-100» e10: Боян's
            # mouflon hide — Аким's fox hide in his bag was asked of him four times, «передачи Боян (шкуры) нет»)
            for g in out:
                g["later"] = True
        return out
    if make and n:
        return [_goal("make", thing, n, every, None, place)]
    return []


def _object(t, vstart, vend, codes=(), words=4):
    """The thing named among the first `words` words after a verb (names and «мне» are words too), or None."""
    m = re.compile(r"\s*(?:\S+\s*){1,%d}" % words).match(t, vend)
    if not m:
        return None
    th = _thing(t[:m.end()], None, vstart, vend)          # (floor at the verb's end: no looking back)
    if th is None and codes:
        th = _thing_in_bag(t[:m.end()], vstart, codes)
    return th


def _goal(kind, thing, n, every, to, place):
    thing.pop("at", None)
    return {"kind": kind, "thing": dict(thing), "n": None if kind == "use" else n, "all": every or kind == "use",
            "to": to, "where": place.group(1).lower() if place else None}


def _whom(t, start, after, speaker, names, me):
    """[(whom, how many or None)] a give of the sentence is for: its parts after the verb, split at commas — a name in
    a part (with the number in it: «Мирославу 3 сразу, 2 Забаве»), «мне» — the speaker, «ему/ей» — the last one named
    before the verb (not the hearer itself, whose name begins the line)."""
    end = re.compile(r"[.!?;\n]").search(t, after)
    seg = t[after:end.start() if end else len(t)]
    out = []
    for part in seg.split(","):
        who = _name_in(part, names, me)
        if not who and re.search(r"\b(?:мне|нам)\b", part, re.I):
            who = speaker
        if not who and PRONOUN_RX.search(part):
            who = _last_named(t[:after], names, me)
        if who and all(w != who for w, _ in out):
            out.append((who, _number_in(part)))
    return out


def _name_in(text, names, me):
    for nm in names:
        if nm and len(nm) >= 3 and not _same(nm, me) and re.search(
                r"(?<![А-Яа-яЁёA-Za-z])" + re.escape(nm[:max(3, len(nm) - 2)]), text, re.I):
            return nm
    return None


def _last_named(text, names, me):
    best = None
    for nm in names:
        if not nm or len(nm) < 3 or _same(nm, me):
            continue
        for m in re.finditer(r"(?<![А-Яа-яЁёA-Za-z])" + re.escape(nm[:max(3, len(nm) - 2)]), text, re.I):
            if best is None or m.start() > best[0]:
                best = (m.start(), nm)
    return best[1] if best else None


def _number_in(part):
    for w in re.findall(r"[а-яёa-z0-9]+", part.lower()):
        if w.isdigit():
            return int(w) if 0 < int(w) < 1000 else None
        if w in NUMBER_WORDS:
            return NUMBER_WORDS[w]
    return None


def parse(text, speaker=None, own=False, names=(), codes=(), me=None):
    """A checkable goal from the words, or None: {kind, thing, n, all, to, where, text}. own — its own words (a promise
    in the first person); else a request said to it (its first goal: parse_all has them all). names: the people and
    residents it knows (whom to give); codes: what lies in its bag (a thing not in THINGS is looked for there by its
    Russian name)."""
    if not own:
        gs = parse_all(text, speaker, names, codes, me)
        return gs[0] if gs else None
    t = " " + str(text or "") + " "
    if own:
        # Its own words are a deed only as a promise: a verb of its own in the future, not under «не» («отдам тебе пять
        # брёвен», «раздроблю и отолью всё»); «у меня только руда», «отлиты», «отдавать нечего» are no promises.
        verb = PROMISE_RX.search(t)
        if not verb or re.search(r"\bне\s*$", t[:verb.start()]):
            return None
        at = verb.start()
        use, make = USE_RX.match(t, at), MAKE_RX.match(t, at)
        give, store = GIVE_RX.match(t, at), STORE_RX.match(t, at)
        # what it promises is said after the verb in its sentence («железные лопаты готовы. Отдам, как будешь рядом» —
        # the shovels' iron is no promise of iron)
        end = re.compile(r"[.!?;]").search(t, at)
        scope = t[at:end.start() if end else len(t)]
        metal = _metal_of_words(scope)
        thing = _thing(scope, metal, 0)
    else:
        use, make, give, store = USE_RX.search(t), MAKE_RX.search(t), GIVE_RX.search(t), STORE_RX.search(t)
        verb = use or make or give or store
        metal = _metal_of_words(t, verb.start() if verb else None)
        thing = _thing(t, metal, verb.start() if verb else None)
    if not thing and verb and codes and (give or store):
        thing = _thing_in_bag(own and scope or t, verb.start() if not own else 0, codes)
    if not thing:
        return None
    said = scope if own else t
    every = bool(ALL_RX.search(said))
    n = _number(said, thing.pop("at", None))
    place = PLACE_RX.search(t)
    kind = None
    raw = bool(metal) and (thing.get("metal") or thing["rx"].startswith("^ingot"))
    if raw and (use or (make and every)):
        # «переплавь всё серебро», «из всей руды и кусочков серебра изготовь слитки»: none of its raw metal left;
        # «отлей 3 слитка серебра» — three ingots
        if n and not every and thing["rx"].startswith("^ingot"):
            kind = "make"
        else:
            kind, thing = "use", _thing_of((None, None, "руда"), metal)
    elif use and not metal and re.search(r"руд", t, re.I):
        return None                         # «переплавь руду» with no metal: not one deed to check
    elif store and place:
        kind = "store"
    elif give:
        kind = "give"
    elif make and n:
        kind = "make"
    if not kind:
        return None
    to = None
    if kind == "give":
        if re.search(r"\b(?:мне|нам)\b", t, re.I) and not own:
            to = speaker
        else:
            for nm in names:                # (its own promise: the name after the verb, else the one it speaks to)
                if nm and len(nm) >= 3 and re.search(r"(?<![А-Яа-яЁё])" + re.escape(nm[:max(3, len(nm) - 2)]),
                                                     said if own else t[verb.start():], re.I):
                    to = nm
                    break
            if not to and own:
                to = speaker
        if not to:
            return None                     # given to whom — not said: nothing to check against
    return {"kind": kind, "thing": thing, "n": None if kind == "use" else n, "all": every or kind == "use",
            "to": to, "where": place.group(1).lower() if place else None, "text": str(text).strip()[:200]}


# ---- the facts ----

def bag(data, bot):
    """{code: n} of the bag and the hands (state.json)."""
    s = _read(os.path.join(_dir(data, bot), "state.json")) or {}
    b = s.get("bot") or {}
    out = {}

    def add(code, n):
        if code:
            out[code] = out.get(code, 0) + int(n or 1)
    for i in b.get("bag") or []:
        add(i.get("code"), i.get("n"))
    for h in ("right", "left"):
        v = (b.get("hands") or {}).get(h)
        if isinstance(v, dict):
            add(v.get("code"), v.get("n"))
        elif isinstance(v, str) and v.strip():
            p = v.split()
            q = re.fullmatch(r"x(\d+)", p[1]) if len(p) > 1 else None
            add(p[0], int(q.group(1)) if q else 1)
    return out


def have(bag_, rx):
    return {c: n for c, n in bag_.items() if re.search(rx, c.split(":")[-1])}


def events_since(data, bot, since, tail=600000):
    path = os.path.join(_dir(data, bot), "events.jsonl")
    return [e for e in jsonio.tail(path, size=tail, kind=dict) if float(e.get("t") or 0) >= since]


def gives(events, rx):
    """[(to, n, code)] of the gives that ended in the events (the routine's too)."""
    out = []
    for e in events:
        if e.get("type") == "task" and e.get("do") in ("give", "seq") and e.get("state") in ("done", "ok"):
            for m in re.finditer(r"\bgave (\D+?) (\d+) ([\w:\-]+)", str(e.get("msg") or "")):
                if re.search(rx, m.group(3).split(":")[-1]):
                    out.append((m.group(1).strip(), int(m.group(2)), m.group(3)))
    return out


def made(events, thing):
    """How many of the thing its crafts and casts made (crafted N code; cast … took K casts of the metal)."""
    n = 0
    for e in events:
        if e.get("type") != "task" or e.get("state") not in ("done", "progress"):
            continue
        msg = str(e.get("msg") or "")
        if e.get("state") == "done":
            # (a craft's progress lines «crafted 15 …» are summed in its done line as the last one: take only the done)
            for m in re.finditer(r"\bcrafted (\d+) ([\w:\-]+)", msg):
                if re.search(thing["rx"], m.group(2)):
                    n += int(m.group(1))
            m = re.search(r"\bcast \d+ units of (\w+): took (\d+) casts?", msg)
            if m and re.search(thing["rx"], "ingot-" + m.group(1)):
                n += int(m.group(2))
    return n


def stored(events):
    return sum(int(m.group(1)) for e in events if e.get("type") == "task" and e.get("state") in ("done", "ok")
               for m in re.finditer(r"\bput (\d+) items? into", str(e.get("msg") or "")))


def _same(a, b):
    a, b = str(a or "").lower().strip("@ "), str(b or "").lower().strip("@ ")
    return bool(a and b) and a[:4] == b[:4]


def _ore_words(code, n):
    m = re.match(r"^ore-(\w+)-", code)
    grade = GRADES.get(m.group(1), "") if m else ""
    return "%d %s (%s)" % (n, grade or "руды", code) if grade else "%d (%s)" % (n, code)


def status(data, bot, deed, now=None):
    """(done?, the facts in one line, what to do). By the bag, the hands and its events since the deed began."""
    th, kind = deed["thing"], deed["kind"]
    b = bag(data, bot)
    mine = have(b, th["rx"])
    ev = events_since(data, bot, float(deed.get("t") or 0) - 5)
    if kind == "use":
        metal = th.get("metal")
        ores = {c: n for c, n in mine.items() if c.startswith("ore-")}
        loose = sum(n for c, n in mine.items() if not c.startswith("ore-"))
        ingots = sum(n for c, n in b.items() if c == "ingot-%s" % metal)
        if not ores and loose < INGOT:
            of = OF_METAL.get(metal, metal)
            return True, "руды %s в сумке нет, самородков и кусочков %d (на слиток мало); слитков %s: %d" % (
                of, loose, of, ingots), ""
        parts = []
        if ores:
            parts.append("руда: " + ", ".join(_ore_words(c, n) for c, n in sorted(ores.items(), key=lambda kv: -kv[1])))
        if loose >= INGOT:
            parts.append("самородков и кусочков %d — это ещё на %d слит(ка)" % (loose, loose // INGOT))
        if metal == "iron":
            todo = "руду — в сыродутную печь (bloomery), потом крицу проковать"
        else:
            todo = ("раздроби каждый сорт (craft), потом отлей (smelt)" if ores else "отлей (smelt)")
        return False, "в сумке ещё " + "; ".join(parts), todo
    given = gives(ev, th["rx"])
    try:                                    # its receiver's bag was full: put in the store and told where (handover.py)
        import handover
        given += [(r["to"], int(r["n"]), r["code"]) for r in handover.recent(data, bot, float(deed.get("t") or 0) - 5)
                  if re.search(th["rx"], str(r.get("code") or ""))]
    except Exception:      # noqa: BLE001
        pass
    if kind == "give":
        to = deed.get("to")
        got = sum(n for who, n, _c in given if _same(who, to))
        left = sum(mine.values())
        if deed.get("later") and not got:
            new = left - int(deed.get("base") or 0)
            if new <= 0:
                # (not due yet: «добудешь — отдай»; None — no remark, no try counted)
                return None, "%s ещё не добыт(о): в сумке столько же, сколько было, когда %s просил(а)" % (
                    th["label"], to), "сначала добудь, потом отдай %s" % to
            left = new                      # the ones got since the asking are the deed's
        if deed.get("n"):
            if got >= deed["n"]:
                return True, "%s получил(а) %d (%s)" % (to, got, th["label"]), ""
            if deed.get("bulk"):
                need = deed["n"] - got
                return False, "%s просил(а) принести разом: получено %d из %d, копишь — при себе %d из %d (%s)" % (
                    to, got, deed["n"], min(left, need), need, th["label"]), \
                    ("отдай всё одним give (give player=%s list=…:%d)" % (to, need) if left >= need else
                     "не отдавай по частям: копи (в сумке, лишнее — на склад), отдай все %d одним give, когда наберутся" % need)
            return False, "%s получил(а) %d из %d (%s)%s" % (to, got, deed["n"], th["label"], "; в сумке %d" % left if left else ""), \
                "отдай (give player=%s …)%s" % (to, "" if left else " — сначала возьми (take)")
        if got and (not deed.get("all") or not left):
            return True, "%s получил(а) %d (%s)" % (to, got, th["label"]), ""
        if got:
            return False, "%s получил(а) %d, а в сумке ещё %d (%s): %s" % (
                to, got, left, th["label"], ", ".join("%s ×%d" % kv for kv in mine.items())), "отдай и их (give)"
        return False, "передачи %s (%s) с начала дела нет%s" % (to, th["label"], "; в сумке %d" % left if left else "; в сумке их нет"), \
            "отдай (give player=%s …)%s" % (to, "" if left else " — сначала возьми (take)")
    if kind == "store":
        left = sum(mine.values())
        put = stored(ev)
        base = int(deed.get("base") or 0)
        if deed.get("n") and not deed.get("all"):
            if base - left >= deed["n"] and put:
                return True, "убрано %d (%s)" % (base - left, th["label"]), ""
            return False, "убрано %d из %d (%s), в сумке %d" % (max(0, base - left), deed["n"], th["label"], left), \
                "положи (store/putaway)"
        if not left and (put or base):
            return True, "в сумке %s нет, положено" % th["label"], ""
        if not left:
            return False, "в сумке %s нет и ничего не положено с начала дела" % th["label"], "возьми и положи (take, store)"
        return False, "в сумке ещё %d (%s): %s" % (left, th["label"], ", ".join("%s ×%d" % kv for kv in mine.items())), \
            "положи и их (store/putaway%s)" % (" в %s" % deed["where"] if deed.get("where") else "")
    # make
    n = int(deed.get("n") or 1)
    got = max(made(ev, th), sum(mine.values()) - int(deed.get("base") or 0) + sum(x[1] for x in given))
    if got >= n:
        return True, "сделано %d (%s)" % (got, th["label"]), ""
    return False, "сделано %d из %d (%s)" % (max(0, got), n, th["label"]), "доделай остальное"


# ---- the deeds ----

def _names(data):
    out = []
    b = _read(os.path.join(data, "claudebots", "bots.json")) or {}
    out += [str(x.get("name") or "") for x in b.get("bots") or []]
    p = _read(os.path.join(data, "admin-players.json")) or {}
    out += [str(x.get("name") or "") for x in p.get("players") or []]
    try:                                    # every player the server knows, in the game now or not (the player away)
        import mechanical_orders
        out += [x["name"] for x in mechanical_orders.known_players(data)]
    except Exception:      # noqa: BLE001
        pass
    return [x for x in out if x]


CANCEL_RX = re.compile(r"\b(?:не надо|не нужно|отмен\w*|(?<!сколько )хватит(?! на\b| ли\b)|забудь|не переплавляй|"
                       r"не отдавай|стоп)\b", re.I)


def cancel(data, bot, who, text):
    """The one who asked takes it back («не надо», «хватит», «отмена»): its open deeds dropped quietly."""
    if not CANCEL_RX.search(str(text or "")):
        return 0
    book = load(data, bot)
    n = 0
    for d in open_deeds(book):
        if _same(d.get("who"), who) and _about(d, str(text)):
            d["state"], d["ended"] = "dropped", round(time.time(), 1)
            n += 1
    if n:
        save(data, bot, book)
    return n


NOT_ASKERS = ("смотритель", "overseer", "инженер", "архитектор", "[служебно]")


def _to_another(data, bot, text):
    """The words call another resident by name among their first words, and not this one (brains._names_neighbour)."""
    b = _read(os.path.join(data, "claudebots", "bots.json")) or {}
    words = re.findall(r"[а-яёa-z]+", str(text or "").lower())[:4]

    def named(name):
        name = str(name or "").lower()
        if len(name) < 3:
            return False
        stem = name[:-1] if name[-1:] in "аяьй" else name
        return any(w.startswith(stem) and len(w) <= len(name) + 2 for w in words)
    others = mine = False
    for x in b.get("bots") or []:
        if str(x.get("id")) == str(bot):
            mine = named(x.get("name"))
        elif named(x.get("name")):
            others = True
    return others and not mine


def drop(data, bot, nid, why=""):
    """The agent takes a deed off itself (`проверь снять N 'почему'`): it will not do it, and says so."""
    book = load(data, bot)
    ds = open_deeds(book)
    if not str(nid).isdigit() or not 1 <= int(nid) <= len(ds):
        return None
    d = ds[int(nid) - 1]
    d["state"], d["ended"], d["why"] = "dropped", round(time.time(), 1), why
    save(data, bot, book)
    _diary(data, bot, "снял дело с проверки: %s — %s" % (d.get("text"), why or "без причины"))
    return d


ACCOUNT_RX = re.compile(r"верн|возвра|долг|долж|задолж|по записи|сверк|сверим|не тво|не мо[её]|не мой|не моя|чужо|чужое",
                        re.I)


def _account(data, bot, g, who, text):
    """A give that only settles whose a thing is («верни кирку», «отдам при сверке по записи», «должен тебе поленья») between
    residents of a village where everything is common (commune.py, «Брод» №24): no deed to check — nobody owes anything
    there, and the checks kept them returning things in the middle of their goals. Since 24.11 («Тест-100», the owner:
    «слишком много разговоров о возврате долга, что кому должен») any give between them, not only one of account words: a
    neighbour's thing for the work is handed when the work asks, nobody is held to it (e10: Аким «должен» Бояну a hide)."""
    if g.get("kind") != "give":
        return False
    try:
        import commune
        import opinions
        to_k = opinions.key_for(data, g.get("to")) if g.get("to") else None
        who_k = opinions.key_for(data, who) if who else None
        if to_k and who_k and str(to_k) != str(who_k):
            return False        # «отдай Мирославу мясо» — the asker sends it to a third: the work's order, checked as ever
        if who_k and not commune.resident_pair(data, bot, who_k) and not commune.same(data, bot, who_k):
            return False        # a player asked: its request as ever
        other = to_k or who_k
        # (another village's resident too: no debts between villages either — the owner's 24.11; a player's deed stays)
        return bool(other) and (commune.same(data, bot, other) or commune.resident_pair(data, bot, other))
    except Exception:      # noqa: BLE001
        return False


ADDRESSED = ("private", "name", "talk", "reply")      # the mod's «why» of a line said to this one


def _names_me(data, bot, text):
    """The words call this resident by name among their first words (any case)."""
    b = _read(os.path.join(data, "claudebots", "bots.json")) or {}
    me = next((str(x.get("name") or "").lower() for x in b.get("bots") or [] if str(x.get("id")) == str(bot)), "")
    if len(me) < 3:
        return False
    stem = me[:-1] if me[-1] in "аяьй" else me
    return any(w.startswith(stem) and len(w) <= len(me) + 2 for w in re.findall(r"[а-яёa-z]+", str(text or "").lower())[:4])


def _wary(data):
    try:
        import wary
        return wary.on(data)
    except Exception:      # noqa: BLE001
        return False


def capture(data, bot, text, who=None, src="игрок", own=False, now=None, todo=None, why=None, private=False):
    """Opens a deed from the words if they set a checkable goal; the open deed of the same kind and thing is replaced
    (said again, said otherwise). The deed or None. A resident's line is a request to this one only when it is said to it
    (private, its name, a talk with it): overheard, it is someone else's deed (15.11 «Проба»: Марфа's «дай мне красной глины»
    to the elder became Лука's and Василисы's give-clay deed for 38 hours)."""
    now = now or time.time()
    if src in ("игрок", "житель"):
        if str(who or "").lower().startswith(NOT_ASKERS):
            return None                     # the overseer's hints are advice to it, not a deed someone asked for
        if _to_another(data, bot, text):
            return None                     # «Клод, раскопай угольную яму» heard by Михаил near: Клод's deed
        if src == "житель" and not (private or why in ADDRESSED or _names_me(data, bot, text)):
            return None                     # a neighbour's line to someone else, overheard
    if not own and src == "игрок" and cancel(data, bot, who, text):
        return None
    if not own and src == "игрок" and _wary(data):
        # A wary server (wary.py): a player's request is no deed of the resident's until it says it will do it (its own
        # words are captured by speechcheck, own=True) — it may refuse, bargain or put it off.
        return None
    bulk = not own and who and BULK_RX.search(str(text or "")) and BULK_ASK_RX.search(str(text or ""))
    if bulk:
        mark_bulk(data, bot, who, now)      # «принеси оптом»: its open give deeds are one hand-over now (e168)
    try:
        names, codes = _names(data) + ([who] if who else []), list(bag(data, bot))
        if own:
            gs = [g for g in [parse(text, who, own=True, names=names, codes=codes)] if g]
        else:
            gs = parse_all(text, who, names, codes, me=_name(data, bot))
    except Exception:      # noqa: BLE001
        return None
    gs = [g for g in gs if not _account(data, bot, g, who, text)]
    if not gs:
        return None
    book = load(data, bot)
    keep = [d for d in book["deeds"]]
    for d in keep:
        if d.get("state") == "open" and now - float(d.get("t") or 0) >= OPEN_TTL:
            d["state"] = "old"
    b = bag(data, bot)
    new = []
    for i, g in enumerate(gs):
        same = [d for d in keep if d.get("state") == "open" and d["kind"] == g["kind"] and d["thing"]["rx"] == g["thing"]["rx"]
                and (_same(d.get("to"), g.get("to")) or not (d.get("to") or g.get("to")))]
        if same and own:
            continue                    # its own words over the player's: the player's deed stands
        for d in same:
            d["state"] = "replaced"
        # «собери / достань / набери 64 кремня» is about having them, not making more: what is in the bag already counts
        # (14.11 валундрагм: Ярополк had 64 flint when the elder's words came — «сделано 0 из 64» ever after)
        hold = g["kind"] == "make" and HOLD_RX.search(str(text or ""))
        g.update({"id": "d%d%d" % (int(now * 10), i), "t": round(now, 1), "src": src, "who": who, "state": "open",
                  "attempts": 0, "base": 0 if hold else sum(have(b, g["thing"]["rx"]).values())})
        if bulk and g["kind"] == "give":
            g["bulk"] = True
        elif g["kind"] == "give" and any(d.get("bulk") for d in same):
            g["bulk"] = True                # said again with its number: still all at once
        if todo is not None:
            g["todo"] = todo
        keep.append(g)
        new.append(g)
    if not new:
        return None
    g = new[0]
    opened = [d for d in keep if d.get("state") == "open"]
    for d in opened[:-MAX_OPEN]:
        d["state"] = "old"
    book["deeds"] = [d for d in keep if d.get("state") == "open"] + \
        [d for d in keep if d.get("state") != "open"][-20:]
    save(data, bot, book)
    return g


def mark_bulk(data, bot, who, now=None):
    """The asker's open give deeds (to it) are to go in one hand-over. The number of deeds marked."""
    book = load(data, bot)
    k = 0
    for d in open_deeds(book, now):
        if d.get("kind") == "give" and _same(d.get("to"), who) and not d.get("bulk"):
            d["bulk"] = True
            k += 1
    if k:
        save(data, bot, book)
    return k


def bulk_refusal(data, bot, order, now=None):
    """Why an agent's give of a part goes against its asker's «принеси разом» (words), or None. The open give deed of that
    receiver marked bulk, with a number, whose thing the give carries: the give must hold all that is left of it."""
    to = str(order.get("player") or "").strip().lstrip("@")
    if order.get("do") != "give" or not to or order.get("part"):
        return None
    specs = []
    for p in str(order.get("list") or "").split(","):
        if p.strip():
            c, _, k = p.partition(":")
            specs.append((c.strip().lstrip("="), int(k) if k.strip().isdigit() else None))
    if order.get("what"):
        specs.append((str(order["what"]).strip().lstrip("="), int(order["n"]) if str(order.get("n") or "").isdigit() else None))
    for d in open_deeds(load(data, bot), now):
        if d.get("kind") != "give" or not d.get("bulk") or not d.get("n") or not _same(d.get("to"), to):
            continue
        for code, k in specs:
            if not code or not re.search(d["thing"]["rx"], code):
                continue
            ok, facts, todo = status(data, bot, d, now)
            if ok:
                return None
            got = sum(n for who, n, _c in gives(events_since(data, bot, float(d.get("t") or 0) - 5), d["thing"]["rx"])
                      if _same(who, to))
            need = int(d["n"]) - got
            mine = sum(have(bag(data, bot), d["thing"]["rx"]).values())
            going = mine if k is None else min(k, mine)
            if going >= need:
                return None
            return ("не отправлено: %s просил(а) принести %s разом, не по частям — копи: при себе %d из %d. Отдашь всё одним "
                    "give, когда наберётся; место в сумке — лишнее на склад. Отдать часть всё же (сам(а) попросил(а)) — give … part=true"
                    % (to, d["thing"]["label"], mine, need))
    return None


def _about(deed, text, data=None, bot=None):
    """The words are about this deed: its thing named, or its metal, or nothing named at all (a deed asked of it: «всё
    готово»; its own promise is spoken of by its thing only — «сделал головку» is no word on «сделаю, нужно 20 меди»)."""
    t = " " + text.lower() + " "
    th = _thing(t, _metal_of_words(t))
    if th is None:
        if deed.get("src") == "слово":
            return False
        if deed["kind"] == "give" and GAVE_RX.search(t) and data is not None:
            # «Милава, копьё отдал», «рогоз тебе отдал»: what it handed over a moment ago, of another thing, is what the
            # words are about — not this deed (23.10 lab: Ратмир's spear for Милава was held against «лоток из бревна»)
            ev = events_since(data, bot, time.time() - 180, tail=200000)
            recent = [c for _w, _n, c in gives(ev, r".")]
            try:
                import handover
                recent += [str(r.get("code") or "") for r in handover.recent(data, bot, time.time() - 180)]
            except Exception:      # noqa: BLE001
                pass
            if recent and not any(re.search(deed["thing"]["rx"], c.split(":")[-1]) for c in recent):
                return False
        return True
    dt = deed["thing"]
    if th["rx"] == dt["rx"] or th["label"] == dt["label"]:
        return True
    if dt.get("metal"):                     # «всю руду раздробил», «слитки готовы» of a deed of silver
        return th.get("metal") == dt["metal"] or (not th.get("metal") and th["label"] in ("руда", "самородки", "кусочки", "слитки")) \
            or th["rx"] == r"^ingot-%s$" % dt["metal"]
    return False


def _fail(data, bot, deed, facts, todo):
    """LIMIT failed checks: given up — the overseer gets it; the resident is told to say so honestly."""
    deed["state"] = "failed"
    deed["ended"] = round(time.time(), 1)
    try:
        path = os.path.join(data, "claudebots", "overseer", "help.jsonl")
        jsonio.append_line(path, {"t": round(time.time(), 1), "bot": bot, "name": _name(data, bot),
                                  "text": ("[проверка дела] %d раз не сошлось: «%s» (%s). Факт: %s" % (
                                      deed.get("attempts"), deed.get("text"), deed.get("who") or "сам", facts))[:600]})
    except OSError:
        pass
    _diary(data, bot, "не вышло дело (проверка %d раз): %s — %s" % (deed.get("attempts"), deed.get("text"), facts))
    return ("«%s» — проверка не сошлась %d раз: %s. Хватит пробовать так же: скажи %s честно, что не выходит и почему "
            "(одной фразой, по фактам). Дело передано смотрителю." % (
                deed.get("text"), deed.get("attempts"), facts, deed.get("who") or "тем, кому обещал"))


def _name(data, bot):
    b = _read(os.path.join(data, "claudebots", "bots.json")) or {}
    return next((x.get("name") for x in b.get("bots") or [] if str(x.get("id")) == str(bot)), str(bot))


def _diary(data, bot, text):
    try:
        import village
        village.diary_add(data, bot, text[:240])
    except Exception:      # noqa: BLE001
        pass


def _close(data, bot, deed, facts):
    deed["state"] = "done"
    deed["ended"] = round(time.time(), 1)
    _diary(data, bot, "проверено, сделано: %s — %s" % (deed.get("text"), facts))


def _remark(deed, facts, todo, drop=True):
    return "«%s» (%s, %s) — ещё не сделано: %s.%s%s" % (
        _short(deed.get("text")), deed.get("who") or "сам", time.strftime("%H:%M", time.localtime(deed["t"])), facts,
        (" Что сделать: %s." % todo) if todo else "",
        " (Не возьмёшься — «проверь снять» и скажи прямо.)" if drop and deed.get("attempts") else "")


def _short(text, n=90):
    text = str(text or "")
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "…"


def claim(data, bot, text, to=None):
    """Its words say a deed is done («готово», «всю руду раздробил», «больше нет», «отдал тебе»): checked against the
    facts. None — let the words go (no such words, no open deed about them, or done: then closed quietly); else one line
    for the agent (speechcheck holds the words)."""
    # its questions and requests are no report of a thing done («можно мне кусок из кострища?»)
    text = " ".join(s for s in re.findall(r"[^.!?]+[.!?]*", text) if not s.strip().endswith("?"))
    if not DONE_RX.search(text) or NOT_DONE_RX.search(text):
        return None
    book = load(data, bot)
    now = time.time()
    out = None
    for d in open_deeds(book, now):
        if to and d.get("who") and not _same(to, d["who"]) and not _same(to, d.get("to")):
            continue
        if not _about(d, text, data, bot):
            continue
        ok, facts, todo = status(data, bot, d)
        if ok:
            _close(data, bot, d, facts)
            continue
        if ok is None:
            continue                        # not due yet («добудешь — отдай»): no word is a lie about it
        d["attempts"] = int(d.get("attempts") or 0) + 1
        d["remarked"] = round(now, 1)
        d["left"] = facts
        if d["attempts"] >= LIMIT:
            out = _fail(data, bot, d, facts, todo)
        else:
            out = "ты говоришь, что сделано, а " + _remark(d, facts, todo, drop=False) + " Сделай, потом скажи."
        break
    save(data, bot, book)
    return out


def after_order(data, bot, e):
    """Its own order ended (brains.take, an a-order done or failed): an open deed checked. Done — closed quietly, None;
    not done — an event «deed» with the facts for its next turn (that turn comes anyway: the order's end wakes it). A
    check with nothing changed since the last one is a failed try."""
    if e.get("type") != "task" or e.get("state") not in ("done", "failed") or not str(e.get("id", "")).startswith("a"):
        return None
    if e.get("do") in ("say", "tell", "look", "status", "find", "stock", "inspect", "see", "где"):
        return None
    return _review(data, bot, "order")


def tick(data, bot, busy=False):
    """An open deed not done, and no order of its own for IDLE (it stopped at it): a remark wakes it. None or the event."""
    if busy:
        return None
    return _review(data, bot, "idle")


def _review(data, bot, why):
    book = load(data, bot)
    now = time.time()
    deeds = open_deeds(book, now)
    if not deeds:
        if any(d.get("state") == "open" for d in book["deeds"]):
            for d in book["deeds"]:
                if d.get("state") == "open":
                    d["state"] = "old"
            save(data, bot, book)
        return None
    lines = []
    for d in deeds:
        ok, facts, todo = status(data, bot, d)
        if ok:
            _close(data, bot, d, facts)
            continue
        if ok is None:
            continue                        # not due yet: no remark, no try
        if d.get("src") == "слово":
            continue                        # its own promise is checked when it says it is kept («отдала», claim)
        if why == "idle":
            last = max(float(d.get("remarked") or 0), float(d.get("t") or 0), _last_order(data, bot))
            if now - last < IDLE:
                continue
        elif d.get("left") == facts:
            continue                        # nothing new about it since it was told (it works at another thing now)
        if why == "idle":
            d["attempts"] = int(d.get("attempts") or 0) + 1      # it stopped at it: a try that came to nothing
        d["remarked"] = round(now, 1)
        d["left"] = facts
        if d["attempts"] >= LIMIT:
            lines.append(_fail(data, bot, d, facts, todo))
        else:
            lines.append(_remark(d, facts, todo))
    save(data, bot, book)
    if not lines:
        return None
    return {"type": "deed", "t": round(now, 1), "msg": " | ".join(lines)}


def _last_order(data, bot):
    """When its last own order (a…) was sent or ended, by the journal of its commands and the events."""
    t = 0.0
    try:
        with open(os.path.join(_dir(data, bot), "brain", "actions.jsonl"), encoding="utf-8") as f:
            for raw in f.readlines()[-20:]:
                try:
                    a = json.loads(raw)
                except ValueError:
                    continue
                if re.search(r"\bsent a\d+", str(a.get("out") or "")):
                    t = max(t, float(a.get("t") or 0))
    except OSError:
        pass
    return t


def todo_done(data, bot, item, insist=False):
    """`todo done N` of an errand that a deed stands for: the facts first. None — let it go; else why not."""
    book = load(data, bot)
    text = str((item or {}).get("text") or "")
    for d in open_deeds(book):
        if d.get("todo") != (item or {}).get("id") and not (d.get("src") == "todo" and d.get("text") == text):
            continue
        ok, facts, todo = status(data, bot, d)
        if ok:
            _close(data, bot, d, facts)
            save(data, bot, book)
            return None
        if ok is None:
            return None                     # not due yet («добудешь — отдай»)
        if insist:                          # done otherwise, it says again: off the list, not checked further
            d["state"], d["ended"] = "insisted", round(time.time(), 1)
            save(data, bot, book)
            return None
        d["attempts"] = int(d.get("attempts") or 0) + 1
        d["remarked"] = round(time.time(), 1)
        d["left"] = facts
        msg = _fail(data, bot, d, facts, todo) if d["attempts"] >= LIMIT else _remark(d, facts, todo)
        save(data, bot, book)
        return msg
    return None


def lines(data, bot):
    """Its open deeds as the agent may ask for them («проверь»)."""
    book = load(data, bot)
    out = []
    for i, d in enumerate(open_deeds(book), 1):
        ok, facts, todo = status(data, bot, d)
        out.append("%d. %s «%s» (%s; попыток %d из %d): %s%s" % (
            i, "✓ сделано" if ok else "•", d.get("text")[:100], d.get("who") or "сам", int(d.get("attempts") or 0), LIMIT,
            facts, "" if ok or not todo else "; " + todo))
        if ok:
            _close(data, bot, d, facts)
    save(data, bot, book)
    return (out or ["открытых дел с проверкой нет"]) + village_lines(data, bot)


def village_lines(data, bot):
    """The village's common deeds by the facts (Пакет Б: villagefood, hearthwork): the days of food a resident and the
    weight of the food work, the hearth burning or out. [] when there is no village or no states."""
    try:
        import ctl
        import routine
        ctx = routine.Ctx(data, bot, ctl.bots_list())
        if ctx.vid is None:
            return []
        import villagefood
        import hearthwork
        out = [villagefood.line(ctx)]
        h = hearthwork.hearth(ctx)
        if h:
            lit = hearthwork.seen_lit(ctx, h)
            out.append("очаг деревни %d %d %d: %s" % (tuple(h) + ({True: "горит", False: "погас", None: "никто не видит"}[lit],)))
        return out
    except Exception:      # noqa: BLE001
        return []
