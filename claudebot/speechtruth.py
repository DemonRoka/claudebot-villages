"""Words that are not true of the world now, caught before they are said (20.11 «Проба», the overseer's e254 e255 e258).

    note_claim(data, bot, text)   — the words retell, quote or name a quiet instruction it was given («в заметке для меня написано…»)
    time_claim(data, bot, text)   — «темно, идём утром» at noon, «светло» in the dead of night (the game's hour, scene.day_phase)
    place_claim(data, bot, text)  — «в сотне шагов к северу от деревни» while the body is to the south; «жду у кузни» far from it;
                                    «идём на юго-запад» while the walk it is on goes north-west

Each returns one line for the agent (why not, and how things are now) or None; speechcheck.check calls them. A claim that
is a plan, a condition or a question («если стемнеет, останусь», «пойдём утром», «где ты, к северу?») is not one."""
import json
import math
import os
import re
import time

import ctl
import internalroles

NOTE_WINDOW = 6 * 3600          # notes this young are looked for in a line that retells
# Only what is plainly the quiet instruction named: «в заметке для меня написано», «по заметке мне», «мне передали в заметке»,
# «служебная заметка/записка», «тихое указание». A bare «заметка» (on the board) or «служебная дверь» is ordinary speech.
NOTE_NAMED = re.compile(r"\b(?:в|по)\s+(?:этой\s+|служебной\s+)?заметк\w*\s+(?:для\s+меня|мне)\b|"
                        r"\bмне\s+(?:написал\w*|передал\w*|сказал\w*|прислал\w*)\s+в\s+заметке\b|"
                        r"\bзаметк\w*\s+(?:для\s+меня|мне)\s+(?:написан\w*|сказан\w*|гласит|говорит)|"
                        r"\bслужебн\w+\s+(?:заметк\w*|записк\w*|подсказк\w*)|\bтихое\s+указани\w*", re.I)

# ---- the time of day ----
DARK_RX = re.compile(r"\bстемнело\b|\bуже\s+(?:совсем\s+)?темно\b|\bсейчас\s+(?:совсем\s+)?(?:темно|ночь)\b|"
                     r"\bна\s+(?:улице|дворе)\s+(?:совсем\s+)?(?:темно|ночь)\b|(?:^|[.!?]\s*)(?:совсем\s+)?темно\s*[,.!]|"
                     r"\bночь\s+на\s+дворе\b|\bуже\s+ночь\b|\bтемно,\s+как\s+ночью\b", re.I)
LIGHT_RX = re.compile(r"\bрассвело\b|\bуже\s+(?:совсем\s+)?светло\b|\bсейчас\s+(?:совсем\s+)?светло\b|\bна\s+(?:улице|дворе)\s+светло\b|"
                      r"(?:^|[.!?]\s*)светло\s*[,.!]|\bсветает\b|\bполдень\b|\bуже\s+день\b(?!\s+как)|\bсейчас\s+день\b|\bбелый\s+день\b|"
                      r"\bвзошло\s+солнце\b", re.I)
TIME_SKIP = re.compile(r"\bесли\b|\bкогда\b|\bпока\b|\bкак\s+(?:только|станет|рассветёт|рассветет|стемнеет)\b|\bдо\s+(?:утра|рассвета|ночи|темноты)\b|"
                       r"\bутром\b|\bзавтра\b|\bбудет\b|\bстанет\b|\bк\s+утру\b|\bдожд\w+\b|\bподожд\w+\b|\bпереждать\b|\bчтоб\w*\b|\bбыло\b|\bбыл[аио]?\b|\bстал[аио]?\b|\bв\s+полдень\b|\bк\s+полдню\b|"
                       r"\bпогреб\w*|\bшахт\w*|\bпещер\w*|\bвнутри\b|\bв\s+доме\b|\bподвал\w*|\bтоннел\w*|\bтуннел\w*|\bпод\s+землёй\b|"
                       r"\bне\s+(?:светло|темно)\b|\bпомню\b|\bвчера\b|\?", re.I)

# ---- where it is ----
DIR_RX = re.compile(r"\b(северо-?восточн\w*|северо-?западн\w*|юго-?восточн\w*|юго-?западн\w*|север\w*|юг\w*|восто\w*|запад\w*)",
                    re.I)
DIR_ANGLE = (("северо-в", 45), ("северов", 45), ("северо-з", 315), ("северозап", 315), ("юго-в", 135), ("юговос", 135),
             ("юго-з", 225), ("югозап", 225), ("север", 0), ("юг", 180), ("восто", 90), ("запад", 270))
SELF_LEAD = re.compile(r"\b(?:я|мы|стою|стоим|остановил\w*|здесь|тут|жду|ждём|ждем|нахожусь|сижу|вернул\w*)\b", re.I)
TRAVEL_RX = re.compile(r"\b(?:иду|идём|идем|пойду|пойдём|пойдем|пошёл|пошел|пошла|двинем\w*|двигаюсь|направля\w+|идти|"
                       r"отправл\w+|выходим|выхожу)\b", re.I)
RELATIVE_RX = re.compile(r"\bот\s+(?:тебя|вас|него|неё|нее|них|меня)\b", re.I)
PLACE_RX = re.compile(r"\b(?:жду|ждём|ждем|стою|стоим|буду\s+ждать|остаюсь|сижу)\b[^.!?\n]{0,30}?\b(?:у|возле|около|рядом\s+с)\s+"
                      r"([а-яёa-z]+(?:\s+[а-яёa-z]+)?)", re.I)
FUTURE_RX = re.compile(r"\bбуду\b|\bприду\b|\bдойду\b|\bвернусь\b|\bпойду\b|\bесли\b|\bкогда\b|\?", re.I)
FAR = 50                        # the body nearer than this to the village: no side to dispute
PLACE_FAR = 30                  # the named place farther than this from the body is not «у …»
HEADING = 240                   # a walk begun this long ago and its target are still «where it goes»
WALK_RX = re.compile(r"(?:разведка у|перегонами к|поход[а-я]* к|идёт к|иду к)\s+(-?\d{3,6})\s+(-?\d{3,6})")


def _events(bot, since):
    import speechcheck
    return speechcheck._recent_events(bot, since)


def _pos(data, bot):
    import scene
    st = scene.state(data, bot)
    p = (st.get("bot") or {}).get("pos")
    return (st, [float(p[0]), float(p[1]), float(p[2])]) if isinstance(p, list) and len(p) >= 3 else (st, None)


def _angle(dx, dz):
    return math.degrees(math.atan2(dx, -dz)) % 360          # north is −Z, east is +X (scene.dir_words)


def _claimed(sentence, after=0):
    """The angle of the first side of the world named in the sentence from `after`, or None."""
    m = DIR_RX.search(sentence, after)
    if not m:
        return None
    w = m.group(1).lower().replace("ё", "е")
    return next((a for p, a in DIR_ANGLE if w.startswith(p)), None)


def _apart(a, b):
    d = abs(a - b) % 360
    return min(d, 360 - d)


def _sentences(text):
    return [s for s in re.findall(r"[^.!?\n]+[.!?\n]*", str(text or "")) if s.strip()]


# ---- e258 ----
def note_claim(data, bot, text):
    """A line that names or retells what it was told quietly (a panel line, the overseer's hint, the architect's result)."""
    notes = internalroles.note_texts(_events(bot, time.time() - NOTE_WINDOW))
    low = str(text or "")
    if NOTE_NAMED.search(low) or (notes and internalroles.retold(low, notes)):
        return internalroles.RETELL
    return None


# ---- e255 ----
def time_claim(data, bot, text):
    """«Темно» at noon, «светло» at night: by the game's hour, not by the resident's memory of the last turn."""
    import scene
    st, _ = _pos(data, bot)
    phase = scene.day_phase(st)
    if phase is None:
        return None
    for s in _sentences(text):
        if TIME_SKIP.search(s):
            continue
        if (phase == "day" and DARK_RX.search(s)) or (phase == "night" and LIGHT_RX.search(s)):
            return ("по часам игры сейчас %s — не называй время суток по памяти: оно в строке «Время»/«Сейчас» твоего хода. "
                    "Скажи, как есть." % (scene.time_line(data, st)[len("Время: "):].rstrip(".") or scene.daytime_words(st)))
    return None


# ---- e254 ----
def _walk_target(bot, now):
    """([x, z] it is walking to, by the last walk's line in its events), or None."""
    for e in reversed(_events(bot, now - HEADING)):
        if e.get("type") != "task":
            continue
        m = WALK_RX.search(str(e.get("msg") or e.get("text") or ""))
        if m:
            return [float(m.group(1)), float(m.group(2))]
    return None


def place_claim(data, bot, text):
    import scene
    st, me = _pos(data, bot)
    if me is None:
        return None
    now = time.time()
    centre, word = scene.home_centre(data, bot)
    for s in _sentences(text):
        if "«" in s or "\"" in s:
            continue                                        # someone's words, quoted
        # where it stands, against the village
        if (centre and DIR_RX.search(s) and SELF_LEAD.search(s) and not TRAVEL_RX.search(s) and not RELATIVE_RX.search(s)
                and re.search(r"\b(?:шаг\w*|метр\w*|сотн\w*|сотен|к\s+\w+у|на\s+\w+е)\b", s) and "?" not in s):
            other = re.search(r"\bот\s+(\w+)", s)
            if not other or other.group(1).lower().startswith(("деревн", "баз", "лагер", "дом", "нас", "поселк", "посёлк")):
                dx, dz = me[0] - centre[0], me[2] - centre[1]
                claimed = _claimed(s)
                if claimed is not None and math.hypot(dx, dz) >= FAR and _apart(claimed, _angle(dx, dz)) > 67:
                    return ("ты пишешь сторону света, а тело стоит иначе: по снимку ты %s (север — это меньше по Z, юг — больше). "
                            "Бери место и сторону из строки «Сейчас» хода, а не угадывай."
                            % scene.place_words(data, bot, me))
        # where it goes, against the walk it is on
        if TRAVEL_RX.search(s) and "?" not in s and not RELATIVE_RX.search(s):
            tgt = _walk_target(bot, now)
            m = re.search(r"\b(?:на|к)\s+" + DIR_RX.pattern[2:], s, re.I) if tgt else None
            if m:
                claimed = _claimed(s, m.start())
                dx, dz = tgt[0] - me[0], tgt[1] - me[2]
                if claimed is not None and math.hypot(dx, dz) >= 20 and _apart(claimed, _angle(dx, dz)) > 90:
                    return ("ты называешь сторону пути, а идёшь ты %s (к %d %d). Назови, куда идёшь на самом деле, или не называй "
                            "сторону." % (scene.dir_words(dx, dz), tgt[0], tgt[1]))
        # «жду у кузни» far from it
        pm = PLACE_RX.search(s)
        if pm and not FUTURE_RX.search(s):
            stems = {w[:5] for w in re.findall(r"[а-яё]{4,}", pm.group(1).lower())}
            for pl in scene.named(data):
                names = {w[:5] for w in re.findall(r"[а-яё]{4,}", str(pl.get("name") or "").lower())}
                if names & stems and scene._box_dist(pl["box"], me) > PLACE_FAR:
                    return ("ты пишешь, что ждёшь/стоишь у «%s», а тело сейчас %s. Скажи, где ты на самом деле, или иди туда "
                            "и скажи потом." % (pl.get("name"), scene.place_words(data, bot, me)))
    return None


def claim(data, bot, text, to=None):
    """The time, place, absence, walk, arrival and count checks in turn; never raises (a check that fails holds no words,
    and must not take the others' with it)."""
    for check in (time_claim, place_claim, absence_claim, moving_claim, made_claim,
                  lambda d, b, t: arrived_claim(d, b, t, to)):
        try:
            why = check(data, bot, text)
        except Exception:      # noqa: BLE001
            why = None
        if why:
            return why
    return None


# ---- «нет …», «кончилась …», «ушла вся …» while the thing lies in the bag or the stores (20.11 «Проба», Ярополк) ----
# 22:07 `цель отказ Железа нет: вся крица ушла в пластины` and the same to the elder, while `где вещь крица` showed 45
# ironbloom in his bag, 47 in a chest and 11 by the forge. A claim that a thing is gone is checked against the bag and the
# village's stores, for the words that resolve clearly (speechcheck.THINGS) and a count above zero.
EXTRA_THINGS = [(r"желез\w*", r"^(?:ironbloom|ingot-iron)$", r"\b(?:ironbloom|ingot-iron)\b", "железо")]
GONE_NO = {"нет", "нету", "нема"}
GONE_VERB = re.compile(r"^(?:кончил\w*|закончил\w*|вышл\w*|ушл\w*|израсходова\w*|истрачен\w*|потрачен\w*|пропал\w*)$")
GONE_SKIP = re.compile(r"\bесли\b|\bкогда\b|\bпока\b|\bчтоб\w*\b|\bбы\b|\bли\b|\?|\bу\s+(?:тебя|вас|него|неё|нее|них|нас)\b|"
                       r"\bне\s+(?:нашёл\w*|нашел\w*|вижу|видел\w*)\b|\bпочти\b|"
                       r"\b(?:в|на|из)\s+(?:этом\s+|том\s+|одном\s+)?(?:сундук\w*|ящик\w*|корзин\w*|кувшин\w*|бочк\w*|мешк\w*|яме|печи|горн\w*)", re.I)
STORE_SCOPE = re.compile(r"\b(?:склад\w*|погреб\w*|хранилищ\w*|в\s+деревне)\b", re.I)
BAG_SCOPE = re.compile(r"\b(?:у\s+меня|в\s+сумке|при\s+себе|в\s+руках)\b", re.I)
GONE_WARNED = "absence-warned.json"
GONE_INSIST = 300               # the same words again within 5 minutes go (a resolver that is wrong must not wall a resident in)


def _thing_words():
    import speechcheck
    return list(speechcheck.THINGS) + EXTRA_THINGS


def _gone_things(tok):
    """[(thing, index)] of the thing words in the clause."""
    out = []
    for i, w in enumerate(tok):
        for t in _thing_words():
            if (i + 1 < len(tok) and re.fullmatch(t[0], w + " " + tok[i + 1])) or re.fullmatch(t[0], w):
                out.append((t, i))
                break
    return out


def _gone_marker(tok, i):
    """The index of a «нет» / «кончилась» / «ушла вся» / «не осталось» near the thing at i (±3 words), or None."""
    for j in range(max(0, i - 4), min(len(tok), i + 5)):
        w = tok[j]
        if w in GONE_NO or GONE_VERB.match(w):
            return j
        if w == "осталось" or w == "осталась" or w == "остались":
            if j > 0 and tok[j - 1] == "не":
                return j
    return None


def _counts(data, bot, thing):
    """(in its bag and hands, in the village's stores as far as it knows them: storeknow.view) of the thing by its codes."""
    import speechcheck
    bag = sum(n for c, n in speechcheck._bag(bot).items() if re.search(thing[1], c))
    stores = 0
    try:
        import stocks
        import storeknow
        key = stocks.area_key(data, bot)
        for h in stocks.holdings(data, storeknow.view(data, bot)):
            if h.get("kind") == "store" and h.get("area") == key and re.search(thing[1], str(h.get("code") or "").split(":")[-1]):
                stores += int(h.get("n") or 0)
    except Exception:      # noqa: BLE001
        pass
    return bag, stores


def speech_past(sentence):
    """Said as what it saw and when («час назад видел два — теперь не знаю»)."""
    import speechcheck
    return bool(speechcheck.PAST_SEEN.search(sentence))


def absence_claim(data, bot, text):
    """One line with the facts when the words say a thing is gone and the bag or the stores hold it, else None."""
    for sentence in _sentences(text):
        if GONE_SKIP.search(sentence) or speech_past(sentence):
            continue
        for clause in re.split(r"[,;:—–]+", sentence.lower()):
            tok = re.findall(r"[а-яёa-z0-9]+", clause)
            for thing, i in _gone_things(tok):
                j = _gone_marker(tok, i)
                if j is None:
                    continue
                if tok[j] in GONE_NO and any(w in tok[max(0, j - 3):j] for w in ("не", "ещё", "еще")):
                    continue                                    # «ещё нет» / «не нет»: not a plain «нет»
                bag, stores = _counts(data, bot, thing)
                own = bool(BAG_SCOPE.search(sentence))
                shops = bool(STORE_SCOPE.search(sentence)) and not own
                seen = bag if own else stores if shops else bag + stores
                if seen <= 0:
                    continue
                word = tok[i]
                return ("ты пишешь, что «%s» нет или кончилось, а сам(а) знаешь: в твоей сумке и руках %d, на виду и в хранилищах, "
                        "куда заглядывал(а), %d. Проверь `где вещь %s` и (если это для дела) `дело расчёт what=<код> n=<сколько>`, "
                        "и скажи, как есть." % (thing[3], bag, stores, word))
    return None


def absence_gate(data, bot, text):
    """absence_claim for words that must not go out wrong (`цель отказ '<почему>'`): the facts the first time, the same
    words again within GONE_INSIST seconds pass."""
    try:
        said = absence_claim(data, bot, text)
        if not said:
            return None
        path = os.path.join(data, "claudebots", str(bot), "brain", GONE_WARNED)
        memo = ctl.read_json(path) or {}
        now = time.time()
        key = re.sub(r"\W+", " ", str(text).lower()).strip()[:160]
        if now - float(memo.get(key) or 0) < GONE_INSIST:
            return None
        memo = {k: t for k, t in memo.items() if now - float(t) < GONE_INSIST}
        memo[key] = now
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(memo, f, ensure_ascii=False)
        return said
    except Exception:      # noqa: BLE001
        return None


# ---- «иду к тебе», «дошёл до тебя», «шесть пластин готово» against the walk and the counts (20.11 e260, Ярополк) ----
# 21:05–21:08 he told the elder in turn «пластины готовы, у меня в сумке» (they lay in a chest), «иду к тебе по дороге» after
# two `come` that failed «no path», «не дошёл» and «я у огня». Movement: the last walk order's end in the events; arrival: the
# distance to the one named; counts: the bag, the stores and the gives of the last hours.
MOVES = ("come", "goto", "follow", "give", "travel", "go", "gohome", "scout")
GOING_RX = re.compile(r"\b(?:иду|идём|идем|бегу|бежим|спешу|подхожу|догоняю|несу|направляюсь|двигаюсь)\s+(?:\w+\s+){0,2}?"
                      r"(?:к|за|до|навстречу)\s+(\w+)", re.I)
GOING_TO = {"тебе", "вам", "нему", "ней", "ним", "тебя", "вас", "тобой", "вами"}     # (or a name: capitalised)
GOING_SKIP = re.compile(r"\bне\s+(?:иду|могу|смогу|дойти)\b|\bесли\b|\bкогда\b|\bпока\b|\bчтоб\w*\b|\?|\bпойд\w+\b|\bпобегу\b|\bхочу\b|"
                        r"\bможет\b|\bнадо\b|\bнужно\b|\bсмогу\b", re.I)
MOVE_FRESH = 90                 # a walk order that failed this long ago and none started since: it is not walking
ARRIVED_RX = re.compile(r"\b(?:дошёл|дошел|дошла|добрался|добралась|пришёл|пришел|пришла|подошёл|подошел|подошла)\b[^.!?\n]{0,12}?"
                        r"\b(?:до|к)\s+(тебя|вас|\w+)", re.I)
ARRIVED_FAR = 20                # farther than this from the one it says it came to
MADE_NUM = r"(\d+|%s)" % "|".join(sorted((re.escape(w) for w in (
    "один", "одна", "одну", "два", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять",
    "одиннадцать", "двенадцать")), key=len, reverse=True))
MADE_RX = [re.compile(MADE_NUM + r"\s+(?:\w+\s+){0,2}?([а-яё]+)\s+(?:уже\s+|были\s+|было\s+)?(?:готов\w*|сделан\w*|выкован\w*|"
                      r"доделан\w*|скован\w*)", re.I),
           re.compile(r"\b(?:сделал\w*|выковал\w*|доделал\w*|скова\w*)\s+(?:уже\s+)?" + MADE_NUM + r"\s+(?:\w+\s+){0,2}?([а-яё]+)", re.I)]
MADE_WINDOW = 4 * 3600
NUM_WORDS = {"один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
             "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12}


def _last_move(bot, now):
    """(do, state, msg) of the newest walk-order event of the last MOVE_FRESH seconds, or None."""
    best = None
    for e in _events(bot, now - MOVE_FRESH):
        if e.get("type") == "task" and e.get("do") in MOVES and e.get("state") in (
                "accepted", "started", "progress", "done", "ok", "failed", "stopped"):
            if best is None or float(e.get("t") or 0) >= float(best.get("t") or 0):
                best = e
    return (best.get("do"), best.get("state"), str(best.get("msg") or "")) if best else None


def moving_claim(data, bot, text):
    """«Иду к тебе» right after its walk to him failed and no new one started."""
    for s in _sentences(text):
        if GOING_SKIP.search(s) or not any(m.group(1).lower() in GOING_TO or m.group(1)[:1].isupper()
                                           for m in GOING_RX.finditer(s)):
            continue
        last = _last_move(bot, time.time())
        if last and last[1] in ("failed", "stopped"):
            return ("ты пишешь, что идёшь, а твой последний приказ ходьбы (%s) не вышел: «%s». Тело стоит. Не говори «иду»: "
                    "скажи, что пути нет, и ищи другой (`goto path=[[x,y,z],…]`, пусть ведут — `come`/`follow`), а «иду» — когда "
                    "приказ начат." % (last[0], last[2][:110]))
    return None


def arrived_claim(data, bot, text, to=None):
    """«Дошёл до тебя», «пришёл к тебе» with the one named farther than ARRIVED_FAR by the body's own look."""
    st, me = _pos(data, bot)
    if me is None:
        return None
    for s in _sentences(text):
        m = ARRIVED_RX.search(s)
        if not m or re.search(r"\bне\s+(?:дошёл|дошел|дошла|добрал\w*|пришёл|пришел|пришла|подошёл|подошел|подошла)\b", s, re.I) \
                or "?" in s or re.search(r"\bесли\b|\bкогда\b|\bпока\b", s, re.I):
            continue
        who = m.group(1).lower()
        for p in st.get("players") or []:
            name = str(p.get("name") or "").lower()
            if not name or not isinstance(p.get("dist"), (int, float)):
                continue
            if (who in ("тебя", "вас") and to and name.startswith(str(to).lower()[:5])) or (
                    who not in ("тебя", "вас") and len(who) >= 4 and name.startswith(who[:4])):
                if p["dist"] > ARRIVED_FAR:
                    return ("ты пишешь, что дошёл до %s, а по снимку тела он в %d м от тебя. Не говори «дошёл», пока не рядом: "
                            "скажи, как есть, или дойди (`come`)." % (p.get("name"), int(p["dist"])))
    return None


def _given_since(bot, thing, since):
    """How many of the thing its gives of the window handed over («gave dachanter 2 metalplate-iron»)."""
    total = 0
    for e in _events(bot, since):
        if e.get("type") == "task" and e.get("state") in ("done", "ok"):
            for m in re.finditer(r"\bgave \S+ (\d+) (\S+)", str(e.get("msg") or "")):
                if re.search(thing[1], m.group(2).split(":")[-1]):
                    total += int(m.group(1))
    return total


def made_claim(data, bot, text):
    """«Шесть пластин готово», «сделал две пластины» when bag + stores + gives of the last hours are fewer."""
    for s in (c for sent in _sentences(text) if "?" not in sent for c in re.split(r"[,;:—–]+", sent)):
        if re.search(r"\bесли\b|\bкогда\b|\bбуду\b|\bсделаю\b|\bне\s+(?:готов|сделан|доделан)", s, re.I):
            continue
        for rx in MADE_RX:
            for m in rx.finditer(s):
                num = m.group(1).lower()
                n = int(num) if num.isdigit() else NUM_WORDS.get(num)
                thing = next((t for t in _thing_words() if re.fullmatch(t[0], m.group(2).lower())), None)
                if not n or not thing or n < 2:
                    continue
                bag, stores = _counts(data, bot, thing)
                given = _given_since(bot, thing, time.time() - MADE_WINDOW)
                if n > bag + stores + given:
                    return ("ты говоришь, что %s готово %d, а ты знаешь: в сумке %d, в хранилищах, что видел(а), %d, отдано за последние "
                            "часы %d. Назови то, что есть (`где вещь %s`, `bag`), и скажи, сколько ещё делать." % (
                                thing[3], n, bag, stores, given, m.group(2)))
    return None
