"""Проверка слов агента перед тем, как бот их скажет (12.10: «хотелось бы, чтобы агенты сами могли проверять
актуальность своих слов, а не глупо их повторяли» — Клод трижды за 7 минут прислал один и тот же отчёт и ждал
«координат», хотя распорядок давно заложил пустоту сам).

bot.py агента (WRAPPER в brains.py) зовёт check() перед каждым `say` и `tell`. Это код, без модели:
  - повтор: то же самое (сходство 75 % и больше) уже сказано этому адресату за 15 минут — не сказано, агенту: когда и что;
  - устаревшие числа: участок проходки (сверка с распорядком), сытость (сверка с телом);
  - «жду …» (координат, решения, ответа, указаний), когда у бота нет ни открытого дела, ни просьбы на доске;
  - вещи (18.10 e210/e202): «несу тебе 6 брёвен», «в сумке 4 полена», «брёвен больше нет» — сверка с сумкой; «дала
    тебе дров» — передача в событиях за 10 минут; «три лопаты в сундуке» — свежая перепись складов;
  - письма отсутствующему игроку (e163): третье за час — не уходит, итог скажешь, когда он придёт;
  - разговор по кругу (e202): четвёртая фраза тому же жителю за 10 минут — не уходит, делай дело или молчи;
  - кому отдано (e379): «Олеся, держи корень», «я отдала тебе два корня» — передача именно ему: сделанная за 10 минут
    или ещё идущая; ушла другому — так и сказано, кому.
  - дело (23.10, deedcheck.py): «готово», «всю руду раздробил», «больше нет» о деле, которое житель взял (просьба игрока,
    своё обещание, todo), — сверка с сумкой и событиями; не сделано — не уходит, агенту факты (что осталось).
Найдено — фраза не уходит, агенту одна строка: что не так и как сейчас на самом деле (выход 2). Та же фраза ещё раз в
течение 3 минут проходит: агент проверил и настаивает (игрок спросил снова). Ошибка проверки фразу не держит.
Проверки одного бота идут по одной (замок), и пропущенная фраза помнится 2 минуты, пока её событие не легло в журнал
(e371: два хода в одну секунду не видели слов друг друга).
"""
import contextlib
import difflib
import json
import os
import re
import time

import ctl
import internalroles
import jsonio
import speechtruth

REPEAT_WINDOW = 900         # the same words to the same one within 15 minutes: a repeat
SIMILAR = 0.75
REWORDED, REWORDED_FOR = 0.6, 180   # the same news in other words to the same one within 3 minutes (e70)
SAME_NEWS_FOR = 240         # the same facts (numbers, things) in other words to the same one: a repeat (e216)
INSIST = 180                # the same words again within 3 minutes of the warning: they go
WAIT_RX = re.compile(r"(\bжд(у|ём|ем)\b[^.!?]{0,40}\b(координат|решени|ответ|указани|приказ|команд|клет)"
                     r"|\b(жд\w*|получ\w*|пришл\w*|дай|скаж\w*|нужн\w*)\b[^.!?]{0,30}координат)", re.I)
SEGMENT_RX = re.compile(r"(?:участ\w*\s+(\d+)|(\d+)\s*(?:-?й|-?м)?\s+участ\w*|(\d+)\s+из\s+(\d+))", re.I)
SAT_RX = re.compile(r"сытост\w*[^0-9%]{0,14}(\d{1,3})\s*%", re.I)

LETTERS_AN_HOUR = 2         # letters to an absent player within an hour; the next one waits for him (e163)
LETTER_WAIT = 1800          # a letter to an absent player not yet delivered: no second one within this long (19.11)
CHATTER = 3                 # lines to the same resident within CHATTER_WINDOW; the next one is held (e202)
CHATTER_WINDOW = 600
CHATTER_CHIEF = 5           # a resident and its elder: lines since the other last spoke, before the next is held (23.10)
GIVEN_WINDOW = 600          # «дала тебе …» looked for among the gives of the last 10 minutes
GOING = 120                 # its give sent this long ago and not ended yet: on its way («держи» may be said meanwhile)
PENDING = 120               # a line let go is kept this long in the memo: its say event may not be in the events yet (e371)

# Things the agents talk of: (word stems, the bag's codes, the items' codes in an event's text, the name in the reply).
THINGS = [
    (r"бр[её]в[её]?н\w*|бревн\w*", r"^log-placed-", r"\blog-placed-", "брёвна"),
    (r"полен\w*|полень\w*|дров\w*", r"^firewood$", r"\bfirewood\b", "дрова"),
    (r"сен[оаеу]|сноп\w*", r"^hay-", r"\bhay-", "сено"),         # (e216: «ещё два в сумке» of hay: nothing checked it)
    (r"палк\w*|палок|палочк\w*", r"^stick$", r"\bstick\b", "палки"),
    (r"факел\w*", r"^torch-", r"\btorch-", "факелы"),
    (r"огнив\w*", r"^firestarter", r"\bfirestarter", "огниво"),
    (r"печ[её]н\w*\s+кор(?:ень|н[иейя]\w*|ешк\w*|ешок)|жарен\w*\s+кор(?:ень|н[иейя]\w*|ешк\w*|ешок)",
     r"cooked\w*root$", r"cooked\w*root\b", "печёные корни"),
    (r"сыр\w*\s+кор(?:ень|н[иейя]\w*|ешк\w*|ешок)", r"^(cattail|tule|papyrus)root$", r"\b(cattail|tule|papyrus)root\b", "сырые корни"),
    (r"кор(?:ень|н[иейя]\w*|ешк\w*|ешок)", r"root$", r"root\b", "корни"),
    (r"глин\w*", r"^clay-", r"\bclay-", "глина"),
    (r"кирпич\w*", r"^(?:mudbrick|burnedbrick)", r"\b(?:mudbrick|burnedbrick)", "кирпичи"),
    (r"сух\w*\s+трав\w*", r"^drygrass$", r"\bdrygrass\b", "сухая трава"),
    (r"кремн\w*|кремен\w*", r"^flint$", r"\bflint\b", "кремень"),
    # (20.11 e252: «железной крицы у меня нет», then «крица у меня в сумке, шестьдесят четыре» — the thing had no word here)
    (r"крицы?|криц\w*", r"^ironbloom$", r"\bironbloom\b", "крицы"),
    (r"пластин\w*|пластинк\w*", r"^metalplate-", r"\bmetalplate-", "пластины"),     # (e260: «пластины у меня в сумке» — in a chest)
    (r"смол\w*", r"^resin$", r"\bresin\b", "смола"),
    (r"руд[аыуе]|руд\w*", r"^(?:ore|crushed|nugget)-", r"\b(?:ore|crushed|nugget)-", "руда"),
    (r"лопат\w*", r"^shovel-", r"\bshovel-", "лопаты"),
    (r"топор\w*", r"^axe-", r"\baxe-", "топоры"),
    (r"кирк[аиуео]\w*|кирок", r"^pickaxe-", r"\bpickaxe-", "кирки"),
    (r"слит\w*", r"^ingot-", r"\bingot-", "слитки"),
    (r"досок|доск\w*", r"^plank-", r"\bplank-", "доски"),
    (r"гвозд\w*", r"^metalnails", r"\bmetalnails", "гвозди"),
    (r"уг(?:ол[ья]?|л[яьеи]\w*)", r"^charcoal$", r"\bcharcoal\b", "уголь"),
    (r"молот\w*|молоток|молотк\w*", r"^hammer-", r"\bhammer-", "молоты"),
    (r"черепиц\w*", r"^(clayshingleblock|shingle)", r"\b(?:clayshingleblock|shingle)", "черепица"),
    # metals and their nuggets (15.11 e137: «медь у меня есть, двадцать самородков в сумке» — nothing checked it)
    (r"самородк\w*|самородок", r"^nugget-", r"\bnugget-", "самородки"),
    (r"мед[иьюе]|медью|медн\w*", r"^(?:nugget|ingot|metalbit|chunk|ore)-\S*(?:copper|malachite)",
     r"\b(?:nugget|ingot|metalbit)-\S*(?:copper|malachite)", "медь"),
    (r"олов\w*|оловян\w*", r"^(?:nugget|ingot|metalbit|chunk|ore)-\S*(?:tin\b|cassiterite)",
     r"\b(?:nugget|ingot|metalbit)-\S*(?:tin\b|cassiterite)", "олово"),
]
NUMBER_WORDS = {"один": 1, "одна": 1, "одно": 1, "одну": 1, "два": 2, "две": 2, "пару": 2, "три": 3, "четыре": 4,
                "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
                "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
                "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40,
                "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90, "сто": 100}


def _words(args):
    """(text, addressee) of a say/tell: the words that are no key=value or flag, and to whom."""
    kv, words, skip = {}, [], False
    for a in args[1:]:
        if skip:
            skip = False
            continue
        if a in ("--wait", "--say", "--bot"):
            skip = True
            continue
        if "=" in a and a.split("=", 1)[0].isidentifier():
            k, v = a.split("=", 1)
            kv[k] = v
        else:
            words.append(a)
    text = " ".join(words).strip().strip("'\"")
    to = kv.get("player") or kv.get("to") or ""
    m = re.match(r"^\s*([A-Za-zА-Яа-яЁё0-9_]{2,24})\s*,", text)
    if not to and m:
        to = m.group(1)
    return text, to


def _norm(text):
    """Without the name at the start and punctuation: what is said, not to whom."""
    t = re.sub(r"^\s*[A-Za-zА-Яа-яЁё0-9_]{2,24}\s*,\s*", "", text.lower())
    return " ".join(re.findall(r"[a-zа-яё0-9%]+", t))


_FACT_STOP = {"тебе", "тебя", "меня", "мной", "этот", "этим", "есть", "если", "когда", "только", "ещё", "уже", "что", "для",
              "она", "они", "мне", "нет", "там", "тут", "здесь", "будет", "буду", "потом", "теперь", "скажи", "хорошо", "тобой"}


def _facts(norm):
    """What a line is about, for the repeat check: its numbers (шесть = 6) and the first four letters of its other words."""
    out = set()
    for w in norm.split():
        if w in NUMBER_WORDS or w.isdigit():
            out.add("#%s" % NUMBER_WORDS.get(w, w))
        elif len(w) >= 4 and w not in _FACT_STOP:
            out.add(w[:4])
    return out


def same_news(a, b):
    """Two lines (as _norm gives them) tell the same thing in other words: they name the same numbers (when either has
    one) and share at least half of the smaller one's subjects, three at least. 19:27 Марфа → Ярополк three lines in a
    minute on «шесть штук сена отдала» (word likeness 0.43–0.65), 20:07 Ярополк → Марфа twice «шестнадцать палок отдал,
    долг закрыт» (0.33): the plain likeness (SIMILAR) lets such rewordings go. A new number is new news."""
    fa, fb = _facts(a), _facts(b)
    na, nb = {x for x in fa if x[0] == "#"}, {x for x in fb if x[0] == "#"}
    if (na or nb) and not na & nb:
        return False
    shared = fa & fb
    return len(shared) >= 3 and len(shared) >= 0.5 * min(len(fa), len(fb))


def _recent_says(bot, since):
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400000))     # a digging bot writes much: 15 minutes back
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return []
    out = []
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "say" and e.get("t", 0) >= since and e.get("text"):
            out.append(e)
    return out


def _find(d, key):
    """The first dict under `key` anywhere in d (the routine keeps the digging's memory nested)."""
    if isinstance(d, dict):
        if isinstance(d.get(key), dict):
            return d[key]
        for v in d.values():
            r = _find(v, key)
            if r is not None:
                return r
    return None


def _tunnel_now(data, bot):
    """(current segment, segments in all, the line as the tunnel handle tells it) or None."""
    raw = ctl.read_json(os.path.join(data, "claudebots", str(bot), "courier.json"))
    if not isinstance(raw, dict) or not raw.get("work"):
        return None
    try:
        import handles_trade
        line = handles_trade._tunnel_line(raw, bot, full=False)
    except Exception:      # noqa: BLE001
        line = ""
    m = re.search(r"участок (\d+) из (\d+)", line)
    if m:
        return int(m.group(1)), int(m.group(2)), line
    st = ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "routine.json")) or {}
    ex = _find(st, "excavation") or {}
    if isinstance(ex.get("index"), int):
        return ex["index"] + 1, None, line
    return None


def _stale(data, bot, text):
    """Why the words do not hold now (one line), or None."""
    tun = _tunnel_now(data, bot)
    # Reject an assertion of movement immediately after a failed planner call.
    # Read only: a rejected chat must never start or stop a real task.
    if re.search(r'\bиду\b|ищу\s+(?:проход\s+)?(?:в\s+)?обход', text, re.I) and not re.search(r'\bне\s+иду\b', text, re.I):
        try:
            path = os.path.join(data, 'claudebots', str(bot), 'brain', 'actions.jsonl')
            with open(path, encoding='utf-8') as f:
                actions = f.readlines()[-15:]
            for raw in reversed(actions):
                action = json.loads(raw)
                if action.get('t', 0) < time.time() - 180:
                    break
                if re.match(r'^(go|goto|travel|come|follow|scout|gohome)\b', action.get('cmd', '')):
                    if str(action.get('out', '')).startswith('нельзя:'):
                        return 'переход не начался: ' + action['out'][:180] + '. Сначала найди проверяемый подход; пока сообщи об отказе, а не что уже идёшь.'
                    break
        except (OSError, ValueError, TypeError):
            pass
    if tun:
        cur, total, line = tun
        for m in SEGMENT_RX.finditer(text):
            n = m.group(1) or m.group(2) or m.group(3)
            of = m.group(4)
            if not n or (of and total and int(of) != total):
                continue                                    # «3 из 4 шестерёнок» is no tunnel
            if int(n) < cur - 1 or int(n) > cur + 1:
                return ("в твоих словах участок %s, а проходка сейчас на участке %d%s — это старое (из дневника или "
                        "памяти). Скажи, как есть сейчас: %s" % (n, cur, " из %d" % total if total else "", line or "python bot.py tunnel"))
    m = SAT_RX.search(text)
    if m:
        s = ctl.read_json(ctl.bot_path("state", bot)) or {}
        b = s.get("bot") or {}
        if b.get("satMax"):
            now = round(100 * float(b.get("sat") or 0) / float(b["satMax"]))
            if abs(int(m.group(1)) - now) > 15:
                return "в твоих словах сытость %s%%, а сейчас %d%%. Не называй число по памяти — оно меняется." % (m.group(1), now)
    if WAIT_RX.search(text):
        try:
            import village
            todo = village.todo_list(data, bot)
            b = village.load(data)
            wants = [w for w in b.get("wants") or [] if str(w.get("for")) == str(bot)]
            for v in b.get("villages") or []:
                wants += [w for w in v.get("wants") or [] if str(w.get("for")) == str(bot)]
        except Exception:      # noqa: BLE001
            return None
        about = " ".join(str(i.get("text") or "") for i in todo) + " " + " ".join(str(w.get("item") or "") + " " + str(w.get("why") or "") for w in wants)
        if tun and re.search(r"координат", text, re.I) and not re.search(r"координат", about, re.I):
            # Cells, places, plans are the code's (routine, plans): nobody is asked for coordinates (12.10 Клод waited
            # for «координаты клеток» of a floor the routine had laid an hour before).
            return ("ты пишешь, что ждёшь или просишь координаты, но клетки и места считает код (распорядок, чертежи, "
                    "проходка) — координаты ни у кого просить не нужно. Посмотри строку о работе в начале хода и скажи, "
                    "что делается на самом деле.")
        if not todo and not wants:
            return ("ты пишешь, что ждёшь (решения, ответа, указаний), но у тебя нет ни открытого дела (todo), ни просьбы "
                    "на доске: ждать нечего. Посмотри строку о работе в начале хода (распорядок, проходка) и скажи, что "
                    "делается на самом деле.")
    return None


FILLER = {"тебе", "вам", "ему", "ей", "им", "сейчас", "уже", "ещё", "еще", "всего", "есть", "лежит", "лежат", "с", "собой",
          "свои", "своих", "мои", "моих", "твои", "только", "что", "я", "вот", "твой", "твою", "твоё", "твое",
          "осталось", "остался", "осталась", "остались", "пока", "всё"}
GIVE_NOW = {"несу", "отношу", "даю", "отдаю", "передаю", "кидаю", "бросаю"}
GAVE = {"дал", "дала", "отдал", "отдала", "передал", "передала"}
HOLD = {"держи", "держите", "лови", "ловите"}          # «Олеся, держи печёный корень»: handed to the one it speaks to
NOT_A_NAME = ("near", "place", "village", "деревня", "чат", "поселок", "all", "всем")
STORE_WORDS = ("сундук", "ящик", "склад", "корзин")


def _num_at(tok, i):
    """(n, the index after it) of a number at tok[i] — digits or words, «двадцать четыре» — else (None, i)."""
    if i < len(tok) and tok[i].isdigit():
        return int(tok[i]), i + 1
    if i < len(tok) and tok[i] in NUMBER_WORDS:
        n, j = NUMBER_WORDS[tok[i]], i + 1
        if 20 <= n < 100 and n % 10 == 0 and j < len(tok) and NUMBER_WORDS.get(tok[j], 99) < 10:
            n, j = n + NUMBER_WORDS[tok[j]], j + 1
        return n, j
    return None, i


def _thing_at(tok, i, span=3):
    """The THINGS entry of the first thing word within span words from i, or None (two words first: «печёных корней»)."""
    for j in range(max(0, i), min(len(tok), i + span)):
        for t in THINGS:
            if j + 1 < len(tok) and re.fullmatch(t[0], tok[j] + " " + tok[j + 1]):
                return t
        for t in THINGS:
            if re.fullmatch(t[0], tok[j]):
                return t
    return None


def _thing_near(tok, i, span=4):
    """The thing word nearest to tok[i] (before it first: «брёвен … нет»), or None."""
    for j in list(range(i - 1, i - span - 1, -1)) + list(range(i + 1, i + span + 1)):
        if 0 <= j < len(tok):
            t = _thing_at(tok, j, 1)
            if t:
                return t
    return None


def _claim_after(tok, i):
    """(how many or None, the thing or None) said from tok[i] on (fillers skipped)."""
    while i < len(tok) and tok[i] in FILLER:
        i += 1
    n, i = _num_at(tok, i)
    while i < len(tok) and tok[i] in FILLER:
        i += 1
    return n, _thing_at(tok, i, 2)


def _held_claim(tok, i, last):
    """(n, thing) of «у меня N X» / «в сумке N X» at tok[i] (the word «меня» or «сумке»), and of the number before it —
    «десять дров пока у меня», «ещё десять у меня в сумке» —; with no thing named in the clause, the one named before in
    the line (`last`) when only the number stands there («отдала шесть дров. Ещё десять у меня», «у меня осталось
    шесть»). 13.11 «Проба» e43: Марфа's «Ещё десять у меня в сумке», «у меня осталось шесть», «Десять дров пока у меня»
    within a minute, none checked. (None, None) when it is no count of a thing."""
    n, t = _claim_after(tok, i + 1)
    if n is not None:
        if t:
            return n, t
        j = i + 1
        while j < len(tok) and (tok[j] in FILLER or _num_at(tok, j)[0] is not None):
            j += 1
        return (n, last) if j >= len(tok) and last else (None, None)
    head = i - 1                                    # «у» / «в»
    for j in range(max(0, head - 6), head):
        n, k = _num_at(tok, j)
        if n is None:
            continue
        t = _thing_at(tok, k, 2)
        if t and k + 2 >= head - 3:
            return n, t
        if all(x in FILLER for x in tok[k:head]) and last:
            return n, last
        return None, None
    return None, None


def _bag(bot):
    """{code: n} of the bag and the hands, by state.json."""
    from carried import hand_stack
    b = (ctl.read_json(ctl.bot_path("state", bot)) or {}).get("bot") or {}
    out = {}
    for i in b.get("bag") or []:
        out[i.get("code") or ""] = out.get(i.get("code") or "", 0) + int(i.get("n") or 1)
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out[v["code"]] = out.get(v["code"], 0) + int(v.get("n") or 1)
    return out


def _carried(bag, thing):
    return sum(n for c, n in bag.items() if re.search(thing[1], c))


def _bag_text(bag):
    return ", ".join("%s ×%d" % (c, n) for c, n in sorted(bag.items(), key=lambda kv: -kv[1])[:8]) or "пусто"


def _gave_lately(bot, thing):
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return True                                 # cannot tell: let it go
    since = time.time() - GIVEN_WINDOW
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("t", 0) >= since and e.get("do") in ("give", "seq") and e.get("state") in ("done", "ok") \
                and re.search(r"\bgave\b", e.get("msg") or "") and re.search(thing[2], e.get("msg") or ""):
            return True
    return False


def _gives(data, bot):
    """Its gives of the last GIVEN_WINDOW: [{t, to, what, state}] — the ended ones from the events («gave Богумила 2
    vegetable-cookedcattailroot», the routine's too), the ones its agent sent from its journal of commands («give
    player=Олеся what=…»): state done, going (sent under GOING ago, not ended) or off (stopped, failed)."""
    since = time.time() - GIVEN_WINDOW
    ends, whys = {}, {}
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            cut = max(0, os.path.getsize(path) - 300000)
            f.seek(cut)
            tail = f.read().decode("utf-8", "replace").splitlines()[1 if cut else 0:]   # (a line cut in half dropped)
    except OSError:
        tail = []
    out = []
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "task" or e.get("t", 0) < since or e.get("do") not in ("give", "seq"):
            continue
        if e.get("state") in ("done", "ok", "failed", "stopped"):
            ends[str(e.get("id"))] = e.get("state")
            whys[str(e.get("id"))] = (e.get("t", 0), str(e.get("msg") or ""))
        for m in re.finditer(r"\bgave (\D+?) (\d+ [^|;]*)", str(e.get("msg") or "")) if e.get("state") in ("done", "ok") else ():
            out.append({"t": e.get("t", 0), "to": m.group(1).strip(), "what": m.group(2), "state": "done"})
    try:                    # its receiver's bag was full: put in the store, the receiver told where (handover.py) — given
        import handover
        out += [{"t": r["t"], "to": r["to"], "what": "%s %s" % (r["n"], r["code"]), "state": "done"}
                for r in handover.recent(data, bot, since)]
    except Exception:      # noqa: BLE001
        pass
    try:
        with open(os.path.join(data, "claudebots", str(bot), "brain", "actions.jsonl"), encoding="utf-8") as f:
            acts = f.readlines()[-40:]
    except OSError:
        acts = []
    for raw in acts:
        try:
            a = json.loads(raw)
        except ValueError:
            continue
        cmd, sent = str(a.get("cmd") or ""), re.search(r"\bsent (a\d+)", str(a.get("out") or ""))
        who = (re.search(r"\bplayer=(.+?)(?= \w+=| --|$)", cmd)            # (whom as sent: «give Вышата …» too)
               or re.search(r'"player": "([^"]+)"', str(a.get("out") or "")))
        if cmd.startswith("give ") and who and not sent and a.get("t", 0) >= time.time() - GOING:
            # Refused at once, never sent (24.11 «Тест-100» e18: Третьяк's give of a stick to Всеслава — «нельзя: палки нужно
            # для цели» — and a second later his «одну палку Всеславе отдал» to Лукерья)
            out.append({"t": a.get("t", 0), "to": who.group(1).strip(), "what": cmd, "state": "off",
                        "why": str(a.get("out") or "отказ")[:160]})
            continue
        if not cmd.startswith("give ") or not sent or not who:
            continue
        end = ends.get(sent.group(1))
        if end is None and a.get("t", 0) >= time.time() - GOING:
            out.append({"t": a.get("t", 0), "to": who.group(1).strip(), "what": cmd, "state": "going"})
        elif end in ("failed", "stopped"):
            t, why = whys[sent.group(1)]
            out.append({"t": t, "to": who.group(1).strip(), "what": cmd, "state": "off", "why": why})
    return out


def _not_handed(data, bot, who, tok):
    """Why words of handing over to `who` («держи», «отдаю», «отдала тебе») do not hold (one line), or None: its last
    give to him/her failed or was stopped, and none went or is going after it. 20.10 16:06:56 (e415) Олеся's give of the
    axe to Вышата failed «bag is full: nothing handed over», and in the same second her «Вышата, … держи» went out — the
    two were sent side by side; 19.10 12:54 Вышата's «Богумила, держи два печёных корня» with the give stopped."""
    if not who or not any(w in HOLD or w in GIVE_NOW or (w in GAVE and any(x in ("тебе", "вам") for x in tok[i + 1:i + 3]))
                          for i, w in enumerate(tok)):
        return None
    mine = sorted((g for g in _gives(data, bot) if _same(g["to"], who)), key=lambda g: g["t"])
    if not mine or mine[-1]["state"] != "off" or time.time() - mine[-1]["t"] > GOING:
        return None
    why = re.sub(r";? ?next:.*$", "", mine[-1]["why"])[:160]
    return ("НЕ передано: твой give для %s не прошёл (%s) — вещи у тебя. Не говори «держи» и «отдала»: скажи, что не "
            "вышло, или убери причину и отдай снова." % (who, why or "остановлен"))


def _same(a, b):
    a, b = str(a or "").lower().strip("@ "), str(b or "").lower().strip("@ ")
    return bool(a and b) and a[:4] == b[:4]


def _addressee(text, to):
    """Whom the words are said to by name: player=/to=, else the name the line starts with («Олеся, держи…»)."""
    who = (to or "").strip().lstrip("@")
    if who.lower() in NOT_A_NAME or who.lower().startswith("place:"):
        who = ""
    if not who:
        m = re.match(r"^\s*([A-Za-zА-Яа-яЁё0-9_]{2,24})\s*,", text)
        who = m.group(1) if m else ""
    return who


def _handed(data, bot, who, thing, done_only, n=None):
    """Why «держи X» / «отдала тебе X» said to `who` does not hold (one line), or None: no give of the thing to him ended
    (or, for «держи», on its way). 19.10 17:58 e379: Чеслава's give to Олеся was replaced by one to Богумила a second
    later, and she told Олеся «держи печёный корень»; 12:55 her two roots went to Богумила, and she told Ратибор «я
    отдала тебе два корня»."""
    mine = [g for g in _gives(data, bot) if re.search(thing[2], g["what"])]
    if any(_same(g["to"], who) and (g["state"] == "done" or (not done_only and g["state"] == "going")) for g in mine):
        if n and done_only:
            # «два кремня тебе отдал» with one gone (24.11 «Тест-100» e18: Нечай «два штуки ушли», then «ушёл один»)
            got = sum(int(mm.group(1)) for g in mine if _same(g["to"], who) and g["state"] == "done"
                      for mm in re.finditer(r"(\d+) ([a-z][a-z0-9\-:]*)", g["what"]) if re.search(thing[2], mm.group(2)))
            if got and got < n:
                return ("кому: %s. В словах %s ×%d, а по передачам за 10 минут ему/ей ушло %d. Назови число по передаче, "
                        "не по памяти." % (who, thing[3], n, got))
        return None
    off = [g for g in mine if _same(g["to"], who) and g["state"] == "off"]
    if off:
        why = re.sub(r";? ?next:.*$", "", off[-1].get("why") or "")[:160]
        return ("НЕ передано: твой give для %s не прошёл (%s) — вещи у тебя. Не говори «отдал(а)»: скажи, что не вышло, "
                "или убери причину и отдай снова." % (who, why or "отказ"))
    done = [g for g in mine if g["state"] == "done"]
    if done:
        g = done[-1]
        return ("кому: %s. В словах %s переданы ему/ей, а за 10 минут их получил(а) только %s (в %s). Скажи, как вышло "
                "на самом деле, или сначала отдай (give player=%s …), потом говори." % (
                    who, thing[3], g["to"], time.strftime("%H:%M", time.localtime(g["t"])), who))
    return ("кому: %s. В словах %s переданы ему/ей, а передачи (give) ему/ей за 10 минут нет%s. Сначала give player=%s …, "
            "потом говори." % (who, thing[3], "" if done_only else " — ни сделанной, ни в пути", who))


def _stored(data, bot, thing):
    """How many of the thing the resident knows of in the stores of its place (storeknow.view: its looks, what is in
    sight) by a fresh census (under 5 minutes), else None."""
    try:
        import stocks
        import storeknow
        c = stocks.census(data)
        if not c or time.time() - (c.get("ts") or 0) > 300:
            return None
        a = stocks.area(data, stocks.area_key(data, bot), view=storeknow.view(data, bot)) or {}
    except Exception:      # noqa: BLE001
        return None
    return sum(int(n) for s in a.get("stores") or [] for code, n in (s.get("items") or {}).items()
               if re.search(thing[1], str(code).split(":")[-1]))


def _things(data, bot, text, to=None):
    """Why the words on the bot's things do not hold now (one line), or None: what it says it carries, gives, gave, has
    none of, or lies in the stores (18.10 e210: «дал факел», «двадцать четыре полена — теперь хватает» with 29 of 32;
    e202 Михаил: «три лопаты в сундуке», «в сундуках лопат нет»; 17:32 Чеслава «несу тебе шесть брёвен» with none);
    handed to the one it speaks to, not another (e379)."""
    bag = None
    names = _bot_names(data) | {"ты", "он", "она", "они", "вы", "мы"}
    who = _addressee(text, to)
    why = _not_handed(data, bot, who, re.findall(r"[а-яёa-z0-9]+", text.lower()))
    if why:
        return why
    # By clauses: «криц в сумке 18, слитков 12» is two claims, not «18 слитков».
    last = None                                     # the thing named last before: «отдала шесть дров. Ещё десять у меня»
    for sentence in re.split(r"[.!?;:,\n—–-]+", text.lower()):
        tok = re.findall(r"[а-яёa-z0-9]+", sentence)
        others = any(w in sentence for w in ("у тебя", "у него", "у неё", "у нее", "у них"))
        for i, w in enumerate(tok):
            if i == 0 or not _thing_at(tok, i - 1, 1):    # («печёных корней»: the pair, not its second word)
                last = _thing_at(tok, i, 1) or last
            if w in GIVE_NOW:
                n, t = _claim_after(tok, i + 1)
                if t:
                    bag = _bag(bot) if bag is None else bag
                    have = _carried(bag, t)
                    if not have:
                        return "ты пишешь, что несёшь или отдаёшь %s, а в сумке их нет (сумка: %s). Сначала возьми (take, restock), потом говори." % (t[3], _bag_text(bag))
                    if n and have < n:
                        return "ты пишешь «%s %d», а %s в сумке только %d. Назови то, что есть." % (w, n, t[3], have)
            elif w in GAVE:
                # Its own giving only: to someone («отдала тебе», «дал ему»), nobody else named as the giver before
                # («Богумила дала тебе», «крица дала слиток» are no claim of its own).
                # (and before the verb: «кремень тебе отдал», «одну палку Всеславе отдал» — 24.11 «Тест-100» e18)
                near = tok[i + 1:i + 3] + tok[max(0, i - 2):i]
                you = any(x in ("тебе", "вам") for x in near)
                named = _dative_name(data, tok[max(0, i - 3):i] + tok[i + 1:i + 3])
                to_someone = any(x in ("тебе", "вам", "ему", "ей", "им") for x in near) or named
                before = [x for x in tok[max(0, i - 2):i] if x not in ("уже", "я", "только", "сама", "сам")]
                # (the giver named after the verb is not it either: «кремень тебе дал Богумил»)
                if not to_someone or any(x in names for x in before + tok[i + 1:i + 3]):
                    continue
                n, t = _claim_after(tok, i + 1)
                if not t:
                    for j in range(max(0, i - 4), i):          # the thing said before the verb
                        n, t = _claim_after(tok, j)
                        if t:
                            break
                if t and (named or (who and you)):
                    # to the one named («Всеславе»), else to the one it speaks to («тебе»)
                    why = _handed(data, bot, named or who, t, done_only=True, n=n)
                    if why:
                        return why
                elif t and not _gave_lately(bot, t):
                    return ("ты пишешь, что отдал(а) %s, а передачи (give) за последние 10 минут в событиях нет. Не говори "
                            "о сделанном, пока его нет: отдай (give), потом скажи." % t[3])
            elif w in HOLD and who:
                n, t = _claim_after(tok, i + 1)
                if t:
                    why = _handed(data, bot, who, t, done_only=False)      # «держи»: done, or its give on the way
                    if why:
                        return why
            elif w == "сумке" or (w == "меня" and i > 0 and tok[i - 1] == "у" and not others):
                n, t = _held_claim(tok, i, last)
                if n is not None and t:
                    bag = _bag(bot) if bag is None else bag
                    have = _carried(bag, t)
                    if abs(have - n) > max(1, round(n * 0.15)):
                        return "в твоих словах в сумке %d (%s), а сейчас там %d. Не называй число по памяти — посмотри сумку (status)." % (n, t[3], have)
            elif w == "нет" and not others and ("сумк" in sentence or "у меня" in sentence or "больше" in sentence) \
                    and not any(s in sentence for s in STORE_WORDS):
                t = _thing_near(tok, i)
                if t:
                    bag = _bag(bot) if bag is None else bag
                    have = _carried(bag, t)
                    if have:
                        return "ты пишешь, что %s нет, а в сумке их %d. Посмотри сумку (status) и скажи, как есть." % (t[3], have)
            elif any(w.startswith(s) for s in STORE_WORDS) and i >= 2 and tok[i - 1] in ("в", "на") \
                    and not PAST_SEEN.search(sentence):
                # «три лопаты в сундуке»: the number and the thing before the store's word
                for j in range(max(0, i - 6), i - 1):
                    n, k = _num_at(tok, j)
                    t = _thing_at(tok, k, 2) if n else None
                    if n and t:
                        have = _stored(data, bot, t)
                        if have == 0:
                            return ("в твоих словах %d (%s) лежат в хранилище, а ты их там не видел(а): %s. "
                                    "Загляни (склады осмотреть) или скажи, что не знаешь." % (n, t[3], _not_seen(data, bot)))
                        break
    return None


# «Час назад видел пять», «когда заглядывал — было полно»: its knowledge said as knowledge, with its time, holds.
PAST_SEEN = re.compile(r"\b(?:видел|видела|заглядывал\w*|смотрел\w*|было|была|были|лежал\w*)\b[^.!?;]{0,80}\b(?:назад|утром|вчера|днём|днем|тогда)\b"
                       r"|\b(?:назад|утром|вчера|днём|днем|тогда)\b[^.!?;]{0,80}\b(?:видел|видела|заглядывал\w*|смотрел\w*|было|была|были|лежал\w*)\b"
                       r"|\bкогда\s+(?:я\s+)?(?:заглядывал\w*|смотрел\w*)", re.I)


def _not_seen(data, bot):
    import storeknow
    return storeknow.absent_for(data, bot)


STORED_RX = re.compile(r"\b(?:на склад\w*|в сундук\w*|в ящик\w*|в корзин\w*|сложил\w*|положил\w*|убрал\w*)", re.I)
# (a question or a choice is no claim: «отдать тебе или сложить на склад?» — 13.11 «Проба» e39, Василиса held twice)
NOT_STORED_RX = re.compile(r"\bне\s+(?:с|по)?ложил|\bне\s+убрал|\bсложу\b|\bположу\b|\bуберу\b|\bпотом\b|\bнесу\b|\bотнесу\b"
                           r"|\b(?:с|по)ложить\b|\bубрать\b|\bотнести\b|\bили\b|\?", re.I)


def _not_stored(data, bot, text):
    """«сухая трава теперь на складе, возьми оттуда» while its last putting away of it put nothing and it is in the bag
    (23.10 lab «к железу» 11:28: Забава's «putaway drygrass» — «no store with room within 16 m», and at once to the elder
    «сухая трава теперь на складе в деревне»). One line, or None."""
    # by sentences: «Могу убрать? Уже положила на склад» — the question does not let the claim after it go
    claims = [s for s in re.split(r"(?<=[.!?…])\s+", text) if STORED_RX.search(s) and not NOT_STORED_RX.search(s)]
    if not claims:
        return None
    text = " ".join(claims)
    tok = re.findall(r"[а-яёa-z0-9]+", text.lower())
    things = {t[3]: t for i in range(len(tok)) for t in [_thing_at(tok, i, 1)] if t}
    if not things:
        return None
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    since = time.time() - GIVEN_WINDOW
    for t in things.values():
        last = None
        for line in tail:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "task" or e.get("t", 0) < since or e.get("state") not in ("done", "failed") \
                    or e.get("do") not in ("store", "seq", "putaway", "storeall"):
                continue
            msg = str(e.get("msg") or "")
            if re.search(t[2], msg.split("; bag:")[0]) or (e.get("do") == "store" and re.search(r"\bput \d+", msg)):
                last = e
        if last is None:
            continue
        msg = str(last.get("msg") or "")
        if re.search(r"\bput [1-9]", msg):
            continue
        have = _carried(_bag(bot), t)
        if have:
            why = re.search(r"(?:skipped|failed|nothing put)[^;|]*", msg)
            return ("ты пишешь, что %s на складе, а твоя укладка в %s ничего не положила (%s) — они у тебя в сумке (%d). "
                    "Положи (putaway, store pos=…), потом скажи, где лежат." % (
                        t[3], time.strftime("%H:%M", time.localtime(last.get("t", 0))),
                        (why.group(0) if why else msg[:120]).strip(), have))
    return None


DROPPED_RX = re.compile(r"\b(?:положил\w*|бросил\w*|выложил\w*|оставил\w*|выбросил\w*|свалил\w*|лежит|лежат)\b[^.!?;]{0,60}"
                        r"\b(?:на\s+земл\w*|под\s+ноги)|"
                        r"\b(?:на\s+земл\w*|под\s+ноги)\b[^.!?;]{0,40}\b(?:положил\w*|бросил\w*|лежит|лежат)\b", re.I)
NOT_DROPPED_RX = re.compile(r"\bне\s+(?:с|по)?(?:ложил|бросил|выложил)|\bположу\b|\bброшу\b|\bкладу\b|\bбросаю\b|\bпотом\b|\bили\b|\?"
                            r"|\bстоит\s+положить|\bможно\s+положить|\bбуду\b", re.I)
DROPPED_ONE = re.compile(r"(?:^|,\s*)(\d+) ([a-z][a-z0-9:_-]*)")


def _not_dropped(data, bot, text):
    """«глина лежит на земле у склада» while its `drop` put down ONE of them and the rest is in the bag (15.11 Зарево e129: Забава
    «drop clay-red» — «dropped 1 clay-red» — and «двадцать шесть глины … лежит на земле», 24 in the bag; the neighbours came for
    clay that was not there, and she: «землю она не принимает»). One line, or None."""
    claims = [x for x in re.split(r"(?<=[.!?…])\s+", text) if DROPPED_RX.search(x) and not NOT_DROPPED_RX.search(x)]
    if not claims:
        return None
    tok = re.findall(r"[а-яёa-z0-9]+", " ".join(claims).lower())
    found = []
    for i in range(len(tok)):
        t = _thing_at(tok, i, 1)
        if t and t not in [f[0] for f in found]:
            n, _k = _num_at(tok, i - 1) if i else (None, 0)
            if n is None and i >= 2:
                n, _k = _num_at(tok, i - 2)
            found.append((t, n))
    if not found:
        return None
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    since = time.time() - GIVEN_WINDOW
    bag = _bag(bot)
    for t, n in found:
        by_code = {}                    # exact code -> pieces put down (a drop lists its stacks: «dropped 20 clay-red, 6 clay-red»)
        for line in tail:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "task" or e.get("t", 0) < since or e.get("do") != "drop" or e.get("state") != "done":
                continue
            msg = str(e.get("msg") or "")
            if not msg.startswith("dropped "):
                continue
            for k, code in DROPPED_ONE.findall(msg[8:].split(" from place")[0]):
                if re.search(t[2], code):
                    by_code[code] = by_code.get(code, 0) + int(k)
        # What the game does not lay on the ground lies in no pile there: put down it is an item entity, gone in minutes
        # (layable.py, the player 15.11 «сухую траву положить так не получится»)
        try:
            import layable
            mine = set(by_code) | {k.split(":")[-1] for k in bag if re.search(t[1], k.split(":")[-1])}
            if mine and all(layable.can_lay(k) is False and not layable.vanishes_ok(k) for k in mine):
                return ("ты пишешь, что %s лежат на земле, а игра не кладёт их на землю кучкой: брошенное лежит считанные минуты и "
                        "пропадает. Не говори, что оно сложено; клади в склад с местом, в короб или горшок, или держи в сумке." % t[3])
        except Exception:      # noqa: BLE001
            pass
        if not by_code:
            continue
        code = max(by_code, key=by_code.get)          # the kind it put down most: the one the words are about
        dropped = by_code[code]
        have = sum(c for k, c in bag.items() if k.split(":")[-1] == code)
        if have < 1:
            continue
        if (n is not None and dropped < n * 0.85) or (n is None and dropped <= 1 and have >= 2):
            return ("ты пишешь, что %s лежат на земле, а `drop` положил(а) за 10 минут только %d, в сумке ещё %d. `drop <вещь>` без n= "
                    "кладёт ОДНУ штуку: `drop <вещь> n=<сколько>`, а много лучше на склад (`store`, `putaway`). Скажи, как есть." % (
                        t[3], dropped, have))
    return None


FIRE_WORDS = re.compile(r"\b(?:разгорел\w*|загорел\w*|горит|горят|пожар\w*|пылает|пламя|огонь\s+(?:пош[её]л|уш[её]л|"
                        r"перекинул\w*|переш[её]л|охватил\w*|занялся)|подожг\w*|разж[её]г\w*|зажг\w*)", re.I)
NOT_FIRE = re.compile(r"\bне\s+(?:горит|горят|разгорел|загорел|разж[её]г|зажг)\w*|\bогня\s+нет\b|\bне\s+вышел\b|"
                      r"\bне\s+разж\w*|\bпотом\b|\bразожгу\b|\bзажгу\b|\bсейчас\s+разж\w*", re.I)
LIT_RX = re.compile(r"\bis lit\b|\blit and closed\b|\bfire is burning\b|\blit the\b|\bset alight\b", re.I)
FIRE_WINDOW = 3600
PIT_WORDS = re.compile(r"\bям\w*|\bугл\w*|\bуголь|\bстен\w*|\bкл[её]н\w*|\bдерев\w*|\bлес\w*|\bпечь|\bпечи\b", re.I)


COAL_WORD = r"\bуг(?:ол[ья]?|л[яьеи]\w*)\b"
COAL_NONE_RX = re.compile(COAL_WORD + r"[^.!?;]{0,30}\b(?:не\s+(?:вышел|вышло|получил\w*|добыл\w*|оказал\w*|было|осталось)|нет)\b|"
                          r"\bне\s+(?:вышло|получил\w*|добыл\w*)\b[^.!?;]{0,12}" + COAL_WORD, re.I)
COAL_WINDOW = 300           # seconds: coal picked up this lately and not given away since is still the bot's


def _coal_held(bot):
    """How much charcoal the bot has in the bag, or took up in the last COAL_WINDOW seconds and has not given away since
    (the bag in state.json is a snapshot a few seconds old: 14.11 e96, Ярополк's dig of the pit was still picking up the
    10 coals when he said «уголь не вышел»)."""
    held = _carried(_bag(bot), next(t for t in THINGS if t[3] == "уголь"))
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return held
    since, got = time.time() - COAL_WINDOW, 0
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "task" or float(e.get("t") or 0) < since:
            continue
        msg = str(e.get("msg") or "")
        if e.get("state") == "progress":
            got += sum(int(n) for n in re.findall(r"picked up (\d+) charcoal\b", msg))
        elif e.get("state") in ("done", "ok"):
            got -= sum(int(n) for n in re.findall(r"\bgave .{1,40}? (\d+) charcoal\b", msg))
    return max(held, got)


PIT_WORD = re.compile(r"\bям[аеуыо]\w*\b", re.I)
# a number in any case («около четырнадцати», «штук пять», «десятка два»)
PIT_NUM = re.compile(r"\b(?:\d+|\w*надцат\w*|двадцат\w*|тридцат\w*|сорок\w?|пят[иь]|шест[иь]|сем[иь]|восьм[иь]|восемь|"
                     r"девят[иь]|десят(?:ь|и|ок|ка)|дв(?:а|е|ух)|тр(?:и|ех|ёх)|четыр(?:е|ех|ёх)|пар[уы]|полсотни)\b", re.I)
PIT_COUNT = re.compile(PIT_NUM.pattern + r"\s+(?:[а-яё]+\s+){0,2}ям\w*", re.I)
PIT_NOT_COAL = re.compile(r"\d+\s*(?:x|х|×|на)\s*\d+|поленниц|полен|дров|брёв|брев|сколько|глубин|шир|клет", re.I)


def _pit_claim(data, bot, text):
    """How much coal lies in a pit («в моей яме у кузницы около четырнадцати») said with no look at a pit lately — not
    its own `яма` answer, not the mod's «burnt down» (coalfacts.looked_lately). 25.11 «Проба» e294: Ярополк's «около
    четырнадцати» was a day-old «about 14» of a pit he had dug out empty since; three lines later «яма у погреба пуста».
    The held words give what it knows of its pits. None — no such number, or it looked."""
    for sentence in re.split(r"[.!?;\n]+", str(text or "")):
        low = sentence.lower()
        if not PIT_WORD.search(low) or not (re.search(COAL_WORD, low) or re.search(COAL_WORD, str(text).lower())):
            continue
        if PIT_NOT_COAL.search(low):
            continue                    # the pit's size, its logs, a question — not how much coal lies in it
        if not PIT_NUM.search(PIT_COUNT.sub(" ", low)):
            continue                    # (a count of pits — «две угольные ямы», «3 ямы для угля» — is no coal in them)
        import coalfacts
        if coalfacts.looked_lately(data, bot):
            return None
        known = coalfacts.pits(data, bot)
        facts = "; ".join("%s — %s (%s)" % (coalfacts._key(r["pos"]), r["words"], coalfacts._hm(r["t"])) for r in known)
        return ("ты называешь, сколько угля в яме, а в яму не заглядывал(а) за полчаса%s. Не говори число по памяти: "
                "подойди и посмотри (`яма at=x,y,z`) или скажи «не знаю, сколько там»." % (
                    (" — что знаешь о своих ямах: " + facts) if facts else ""))
    return None


def _coal_claim(data, bot, text):
    """«уголь не вышел», «угля нет» said while the bag holds charcoal (or the dig of the pit has just picked it up): the
    words are from the memory of the turn before, not from the lines of this one (14.11 e96: Ярополк «уголь не вышел,
    яма пустая» while the order of the pit had put 10 charcoal into his bag; a minute later «держи уголь, десять»).
    One line, or None."""
    others = STORE_WORDS + ("у тебя", "у него", "у неё", "у нее", "у них")
    for sentence in re.split(r"[.!?;\n]+", text):
        if not COAL_NONE_RX.search(sentence) or any(w in sentence.lower() for w in others):
            continue
        have = _coal_held(bot)
        if have:
            return ("ты пишешь, что угля нет или он не вышел, а у тебя в сумке или только что из ямы его %d. Посмотри сумку "
                    "(bag) и скажи, как есть: угля столько-то, отдать или оставить." % have)
    return None


# Only «not begun» and «I do not build it» (review 16.11: «крыша не строится — нет дров», «не мой, строит Ждан» are true words).
NOT_BEGUN_RX = re.compile(r"\bне\s+(?:начат[аоы]?|начинал\w*|строю|строил\w*)\b", re.I)
# A title of one common word («Дом», «Изба») names any building: it says nothing of which one.
GENERIC_TITLE = {"дом", "изба", "хижина", "домик", "сарай", "навес", "склад", "постройка", "здание"}


def _title_in(title, sentence):
    """Every word of a building's title is in the sentence, by its stem at a word's start («Дом собраний» in «дом для
    собраний»); a one-word common title («Дом») never."""
    words = [w for w in re.findall(r"\w+", (title or "").lower()) if len(w) >= 3]
    if not words or (len(words) == 1 and words[0] in GENERIC_TITLE):
        return False
    low = sentence.lower()
    return all(re.search(r"\b" + re.escape(w[:5] if len(w) > 5 else w[:-1] if len(w) > 3 else w), low) for w in words)


def _build_claim(data, bot, text):
    """«<постройка> не начат», «я её не строю» said of a board build that is its own and begun (16.11 «Проба» заказ 183:
    Ярополк told the elder seven times «дом собраний не начат, стен нет, я его не строю» — he was its builder, 29 of its 161
    cells stood, the build had stopped for firewood): the words are from its old memory. One line, or None."""
    import halfbuilt
    ps = [p for p in halfbuilt.board_builds(data, bot) if (p.get("laid") or 0) > 0 or p.get("begun")]
    try:                # the village's works it built itself (16.11 Зарево: Забава «погреб я не строила» of her own cellar)
        works = halfbuilt.own_works(data, bot)
    except Exception:      # noqa: BLE001
        works = []
    for sentence in re.split(r"[.!?;\n]+", text):
        if not NOT_BEGUN_RX.search(sentence):
            continue
        w = next((w for w in works if re.search(r"(?<!\w)" + re.escape(w["what"][:5]), sentence.lower())), None)
        if w:
            return ("ты пишешь, что %s не строил(а) ты или он не начат, а на доске деревни: %s. Скажи как есть." % (
                w["what"], w["words"]))
    if not ps:
        return None
    for sentence in re.split(r"[.!?;\n]+", text):
        if not NOT_BEGUN_RX.search(sentence):
            continue
        p = next((p for p in ps if _title_in(p.get("title"), sentence)), None)
        if p:
            return ("ты пишешь, что «%s» не начат или его строишь не ты, а это твой %s, строитель — ты. Скажи как есть "
                    "(сколько стоит, чего не хватило); продолжить — `занятие стройка`." % (p.get("title"), halfbuilt.board_words(p)))
    return None


CANT_TAKEDOWN_RX = re.compile(r"(?:не\s+(?:умею|могу|получится|выйдет|смогу|умеем|можем)|нельзя|не\s+дано)\s+(?:\w+\s+){0,2}?"
                              r"(?:лома\w*|слома\w*|снос\w*|снест\w*|снес\w*|разбир\w*|разобра\w*|перенос\w*|перенест\w*|"
                              r"передвин\w*|переставит\w*)", re.I)


def _cant_takedown(text):
    """«не умею ломать блоки», «не могу снести» of a building (19.11 «Проба» заказ 367: told by the player-elder «снеси
    дровник», «переносим», Забава said she could not): the body can — takedown.py. One line, or None."""
    if not CANT_TAKEDOWN_RX.search(text or ""):
        return None
    return ("ты пишешь, что не можешь сломать, снести или перенести постройку — можешь: `снести <постройка> 'почему' "
            "[от=<староста>]`, `перенести <постройка> near=x,z [doorside=…]` (help снести). Скажи, что сделаешь, и сделай.")


CANT_DO_RX = re.compile(r"не\s+(?:умею|умеем|обучен\w*)|нет\s+(?:такого\s+|этого\s+)?умения|не\s+знаю,?\s+как", re.I)


def _cant_known(text):
    """«смолу руками я не умею» of what the body does (20.11 «Проба» e262: Василиса said so to the one who asked her to show
    resin gathering, `forage what=resin` stood in the manual since 19.11): the manual's line that holds the word, or None."""
    for sentence in re.findall(r"[^.!?;\n]+", text or ""):
        if not CANT_DO_RX.search(sentence):
            continue
        try:
            import manual
            rows = manual.lines_about(CANT_DO_RX.sub(" ", sentence))
        except Exception:      # noqa: BLE001
            return None
        rows = [(n, ln) for n, ln in rows if ln]
        if rows:
            n, ln = rows[0]
            return ("ты пишешь, что не умеешь, а в справке это есть (`help %s`): %s Попробуй сам, потом говори." % (n, ln[:260].rsplit(" ", 1)[0] + "…" if len(ln) > 260 else ln))
    return None


HOLDS_FILLER = FILLER | {"теперь", "вроде", "наверное", "кажется", "лежит", "лежат", "остаётся", "остается", "тоже", "же"}
TAKING_RX = re.compile(r"^(?:взя\w*|бра\w*|возьм\w*|попрош\w*|прош\w*|спрош\w*|занял\w*|одолж\w*|куп\w*|получ\w*|забр\w*|"
                       r"выпрос\w*|верн\w*|отда\w*|дал\w*|даст|дам|передав\w*|нужн\w*|нужен|нужна|нужно|надо|жд\w*|"
                       r"бер\w*|идти|иду|пойд\w*|сходи\w*|спроси\w*)$")
HOLDS_SKIP = re.compile(r"\bне\b|\bнет\b|\bнету\b|\bни\b|\?|\bесли\b|\bили\b|\bкто\b|\bкуда\b|\bгде\b")
STATE_FRESH = 180            # seconds: the neighbour's state.json is this young at most (else it is not in the world: unknown)


def _residents(data):
    """[(id, name)] of the residents (bots.json), for «у Василисы»."""
    b = ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}
    return [(int(x["id"]), str(x.get("name") or "")) for x in b.get("bots") or [] if x.get("id") is not None and x.get("name")]


def _is_name_form(tok, name):
    """The word is the resident's name in some case («Василисы», «Луке», «Ярополком»)."""
    name = name.lower().replace("ё", "е")
    tok = tok.replace("ё", "е")
    stem = name[:-1] if name[-1] in "аяьй" else name
    return len(stem) >= 3 and tok.startswith(stem) and 0 <= len(tok) - len(name) <= 2 and len(tok) > len(stem)


def _dative_name(data, toks):
    """The name of the resident one of the words calls in the dative («Всеславе», «Луке», «Тихону»), or None: a name's
    form other than the name itself, ending as the dative does (е, у, ю), with no preposition of «у/от/с» before it."""
    for i, w in enumerate(toks):
        if w[-1:] not in "еуюи" or (i and toks[i - 1] in ("у", "от", "с", "со", "о", "об", "при")):
            continue
        w = w.replace("ё", "е")
        for _id, name in _residents(data):
            if w in _datives(name):
                return name
    return None


def _datives(name):
    """The dative forms of a name, exactly («Вера» → вере; «Тихон» → тихону; «Мария» → марии; «Добрыня» → добрыне), so
    a word only like it («верну», «луку») is not taken for one (the review of 24.11)."""
    n = name.lower().replace("ё", "е")
    if n.endswith("ия"):
        return {n[:-1] + "и"}
    if n[-1:] in "ая":
        return {n[:-1] + "е"}
    if n[-1:] == "й":
        return {n[:-1] + "ю"}
    if n[-1:] == "ь":
        return {n[:-1] + "ю", n[:-1] + "и"}
    return {n + "у"}


def _state_bag(data, who):
    """({code: n} of the bag and hands of resident `who` by its state.json, or None when it is not in the world now)."""
    try:
        path = ctl.bot_path("state", who)
        if time.time() - os.path.getmtime(path) > STATE_FRESH:
            return None
        return _bag(who)
    except Exception:      # noqa: BLE001
        return None


def _holds_claim(data, bot, text):
    """Words on who holds a thing («молот у Василисы», «у Луки есть молот», «у меня молот»), checked against that one's
    bag and hands in its state.json: a named resident's from its own file — a bot sees a neighbour's hands, not the bag, so
    from memory it can only say «не знаю, спроси её» —; one's own from one's own. Only when the thing is not there at all
    (a count is a snapshot's, not a claim to take apart). 15.11 «Проба» e109: Лука «молот у Василисы, я без него» from old
    memory, while Марфа had given it to the elder; Василиса's «молота у меня нет» then «зря так сказала». One line, or None."""
    people = _residents(data)
    if not people:
        return None
    for sentence in re.findall(r"[^.!?;\n]+[.!?;\n]*", text):
        low = sentence.lower()
        if HOLDS_SKIP.search(low):
            continue
        tok = re.findall(r"[а-яёa-z0-9]+", low)
        for k, w in enumerate(tok):
            if w != "у" or k + 1 >= len(tok) or any(TAKING_RX.match(x) for x in tok[max(0, k - 4):k]):
                continue
            own = tok[k + 1] == "меня"
            hit = None if own else next(((i, n) for i, n in people if i != int(bot) and _is_name_form(tok[k + 1], n)), None)
            if not own and not hit:
                continue
            # the thing right after («у Луки есть молот») or right before («молот теперь у Луки»)
            m = k + 2
            while m < len(tok) and (tok[m] in HOLDS_FILLER or _num_at(tok, m)[0] is not None):
                m += 1
            t = _thing_at(tok, m, 1) if m < len(tok) else None
            if t and own and _num_at(tok, k + 2)[0] is not None:
                continue                                        # «у меня 4 палки»: the count's check (_things)
            if not t:
                j = k - 1
                while j >= 0 and tok[j] in HOLDS_FILLER:
                    j -= 1
                t = _thing_at(tok, j, 1) if j >= 0 else None
            if not t:
                continue
            if own:
                if not _carried(_bag(bot), t):
                    return ("ты пишешь, что %s у тебя, а в сумке и руках их нет (сумка: %s). Не говори по памяти: посмотри "
                            "сумку (status) и скажи, как есть." % (t[3], _bag_text(_bag(bot))))
                continue
            bag = _state_bag(data, hit[0])
            if bag is None or _carried(bag, t):
                continue                                        # not in the world now (unknown), or it has it
            who = tok[k + 1].capitalize()
            return ("ты пишешь, что %s у %s, а в сумке и руках у неё/него этого сейчас нет (по снимку). Чужую сумку ты не "
                    "видишь, только руки: не называй по старой памяти — скажи «не знаю, спроси у %s» или «раньше было у %s»."
                    % (t[3], who, who, who))
    return None


NOT_GIVEN_RX = re.compile(r"(?:отдать|передать)\s+не\s+(?:вышло|получилось|смог\w*)|не\s+(?:вышло|получилось)\s+(?:отдать|передать)|"
                          r"\bне\s+(?:отдал\w*|передал\w*)", re.I)
RECEIVED_RX = re.compile(r"\b(?:взял\w*|получил\w*|принял\w*|забрал\w*)\b", re.I)
RECEIVED_WINDOW = 1800


def _received_lately(bot, thing):
    """Whether its events of the last RECEIVED_WINDOW seconds show it was handed (or took) the thing: «got N code from X»,
    «took code xN»."""
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return True                                 # cannot tell: let it go
    since = time.time() - RECEIVED_WINDOW
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg = str(e.get("msg") or "")
        if float(e.get("t") or 0) >= since and re.search(r"\b(?:got \d+|took)\b", msg) and re.search(thing[2], msg.split("bag:")[0]):
            return True
    return False


def _handover_claim(data, bot, text):
    """What it says of a hand-over against the file: «отдать не вышло» of a thing its give has handed over lately (the give
    done in the events), «спасибо, N X взял» of a thing no hand-over or take of the last half hour shows. 15.11 «Проба» e122:
    Василиса «отдать не вышло: черепицы у меня в сумке нет» — the give had gone through (Ярополк's «взял 48» was right) —
    both said it from memory. One line, or None."""
    for sentence in re.split(r"[.!?;\n]+", text):
        low = sentence.lower()
        if not low.strip():
            continue
        tok = re.findall(r"[а-яёa-z0-9]+", low)
        thing = next((t for i in range(len(tok)) for t in [_thing_at(tok, i, 1)] if t), None)
        if not thing:
            continue
        if NOT_GIVEN_RX.search(low):
            done = [g for g in _gives(data, bot) if g["state"] == "done" and re.search(thing[2], g["what"])]
            if done:
                g = done[-1]
                return ("ты пишешь, что %s отдать не вышло, а по журналу передача (give) прошла: %s — %s (%s). Не говори по памяти: "
                        "скажи, как есть — отдано." % (thing[3], g["to"], g["what"][:60], time.strftime("%H:%M", time.localtime(g["t"]))))
        elif RECEIVED_RX.search(low) and ("спасибо" in low or re.search(r"\bот\s+[а-яё]{3,}", low)) and not _received_lately(bot, thing):
            return ("ты пишешь, что получил(а) %s, а в журнале за полчаса нет ни переданного тебе, ни взятого (got/took). Проверь "
                    "сумку (status) — скажи, как есть." % thing[3])
    return None


def _fire_claim(data, bot, text):
    """Words of a fire that happened — «яма разгорелась», «огонь пошёл в стены и в клёны», «пожар» — while its events
    of the last hour have no fire lit and none seen, and its last lighting failed (23.10 lab «к железу»: Ратмир's pit
    «FAILED the pit is not closed: 2 gaps», no fire at all, and he told the elder twice that the fire went into the walls
    and the maples). One line, or None."""
    if not FIRE_WORDS.search(text) or NOT_FIRE.search(text) or not PIT_WORDS.search(text):
        return None                                         # («костёр горит» — someone else's fire may well burn)
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 600000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    since, failed = time.time() - FIRE_WINDOW, None
    for line in tail:
        if '"task"' not in line and '"notice"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not since <= e.get("t", 0) <= since + FIRE_WINDOW + 5:
            continue
        if e.get("type") == "notice" and e.get("what") == "fire":
            return None                                     # it saw a fire itself
        msg = str(e.get("msg") or "")
        if e.get("type") == "task" and e.get("state") in ("done", "progress") and LIT_RX.search(msg):
            return None                                     # a fire it lit
        if e.get("type") == "task" and e.get("state") in ("done", "failed") and (
                e.get("do") in ("charcoal", "firepit", "light") or re.search(r"\b\d+\.(?:charcoal|light): FAILED", msg)):
            if e.get("state") == "failed" or "FAILED" in msg:
                failed = e
    if failed is None:
        return None                                         # no lighting of its own: not for this check to judge
    try:                                                    # the reason in words, as its turn saw it (handover.fire_verdict)
        import handover
        why = re.sub(r"^.*?ничего не горит: ", "", handover.fire_verdict(failed) or "").rstrip(".")
    except Exception:      # noqa: BLE001
        why = ""
    if not why:
        why = str(failed.get("msg") or "")
        why = (why.split("FAILED", 1)[-1] if "FAILED" in why else why).split("; in hand")[0].split("; bag:")[0].strip(" :")
    return ("ты рассказываешь об огне, а огня не было: твой розжиг в %s не вышел (%s), и за час ни розжига, ни огня в "
            "событиях нет. Скажи, как есть: не разгорелось и почему." % (
                time.strftime("%H:%M", time.localtime(failed.get("t", 0))), why[:160]))


FOLLOW_WORDS = re.compile(r"\b(?:иду|идём|идем|пойду|пойдём|пойдем|следую|шагаю)\s+(?:за\s+(?:тобой|вами|ним|ней)|следом|"
                          r"с\s+тобой)\b|\bведи\b[^.!?;]{0,24}\bя\s+(?:за|с)\s+(?:тобой|вами)\b|\bя\s+за\s+тобой\b", re.I)
NOT_FOLLOW = re.compile(r"\bне\b|\?|\bесли\b|\bпотом\b|\bкогда\b|\bпосле\b|\bсначала\b", re.I)
FOLLOW_WINDOW = 240         # a follow/come/go order sent this lately and not ended is a walk on its way


def _follow_claim(data, bot, text, to=None):
    """«Веди, я за тобой», «иду за тобой» said while the body goes behind no one (e206, 17.11 «Проба» Ульяна: the player's
    «пойдем покажу где торф» — «веди, я за тобой», and no `follow` was ever sent; the body dug, made a spade, went about its
    own). One line, or None."""
    if not FOLLOW_WORDS.search(text) or NOT_FOLLOW.search(text):
        return None
    st = ctl.read_json(ctl.bot_path("state", bot)) or {}
    if re.match(r"^(follow|come|go|goto|travel)\b", str(((st.get("bot") or {}).get("task")) or "")):
        return None
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 200000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    since, last = time.time() - FOLLOW_WINDOW, {}
    for line in tail:
        if '"task"' not in line or not any(w in line for w in ('"follow"', '"come"', '"go"', '"goto"', '"travel"')):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "task" and e.get("do") in ("follow", "come", "go", "goto", "travel") and e.get("t", 0) >= since:
            last[e.get("id")] = e.get("state")
    if any(s in ("accepted", "started", "progress") for s in last.values()):
        return None
    who = (to or "").strip() or "<имя>"
    return ("ты пишешь, что идёшь за ним, а тело за ним не идёт: приказа follow за последние минуты нет, или он уже кончился. "
            "Сначала `follow %s` (идти следом; дойти и встать — `go %s`), потом скажи; не пойдёшь — скажи, почему." % (who, who))


# «скажу старосте» to a player while no player elder of the village is in the game (22.11.2026: житель откладывал дело
# деревни до слова отсутствующего старосты — «подумаю, где поставить большой склад, и скажу старосте», and nothing came).
ELDER_PROMISE_RX = re.compile(
    r"(?<!не )\b(?:скажу|спрошу|расскажу|доложу|сообщу|напишу)(?:\s+(?:у|об\s+этом|про\s+это|это|все|обо\s+всем))?"
    r"\s+старост(?:е|у|ы)\b"
    # («передам старосте пилу» hands a thing over: only words are passed on)
    r"|(?<!не )\bпередам\s+(?:это\s+|твои\s+слова\s+|твою\s+просьбу\s+)?старосте(?=\s*(?:$|[,.!?;—-]|что\b|твои\b|твою\b|слова\b|просьбу\b))"
    # (no «как староста скажет», «староста решит»: a line that only speaks of the elder is not a promise to wait — the
    # check blocks speech, so it takes the first person alone)
    r"|(?<!не )\b(?:дождусь|подожду|жду|ждем|дождемся|подождем)\s+(?:слова|ответа|решения)\s+(?:от\s+)?старосты\b"
    r"|\bслова\s+старосты\s+(?:дождусь|подожду|жду)\b|\bдо\s+слова\s+старосты\b")
ELDER_PROMISE_SAY = ("староста сейчас не в игре: не обещай сказать ему. Дело деревни реши сам: закажи чертёж — "
                     "`архитектор '<что>'` — или запиши на доску — `need add '<что и зачем>'`, и скажи это.")
LAST_SPOKE = 600            # a line with no name goes to the one who spoke to the resident this lately


def _last_speaker(bot, since):
    """(name, a resident?) of the last chat line the resident heard since `since`, or (None, None)."""
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            cut = os.path.getsize(path) > 200000
            f.seek(max(0, os.path.getsize(path) - 200000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1 if cut else 0:]
    except OSError:
        return None, None
    last = (None, None)
    for line in tail:
        if '"chat"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "chat" and float(e.get("t") or 0) >= since:
            last = (str(e.get("from") or ""), bool(e.get("fromBot")))
    return last


def _elder_promise(data, bot, text, to):
    """A resident's line to a PLAYER that puts a village matter off till the elder hears of it, while the village has a
    player elder and none of them is in the game by the fresh list: one line, or None (not known who is in — None)."""
    if not ELDER_PROMISE_RX.search(text.lower().replace("ё", "е")):
        return None
    low_to = str(to or "").strip().lower()
    if (low_to in NOT_A_NAME and low_to != "near") or low_to.startswith("place:"):
        return None                                         # (the village's chat, a place: no player is promised)
    who = _addressee(text, to)
    if who:
        if who.lower() in _bot_names(data):
            return None                                     # (to a resident: their talk)
    else:
        who, resident = _last_speaker(bot, time.time() - LAST_SPOKE)
        if not who or resident or who.lower() in _bot_names(data):
            return None
    import village
    board = village.load(data)
    vid = village.place_of(board, bot)
    elders = village.player_elders(board, vid) if vid is not None else []
    if not elders:
        return None                                         # (no player elder: a resident one hears it in the village)
    online = _fresh_online(data)
    import presence
    if online is None or any(presence._same(o, e) for o in online for e in elders):
        return None
    return ELDER_PROMISE_SAY


def _online(data):
    p = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    return {str(x.get("name") or "").lower() for x in p.get("players") or []}


def _bot_names(data):
    b = ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}
    return {str(x.get("name") or "").lower() for x in b.get("bots") or []}


def _letters(data, bot, to, says):
    """The third letter within an hour to a player not in the game: held (e163: Аве's 8 letters on the stubble while
    the player was away, the numbers in them at odds, «25», «13», «43», «43 и ещё 12»)."""
    who = (to or "").lower().lstrip("@")
    if not who or who in _bot_names(data) or who in ("place", "village", "деревня", "чат", "поселок") or who.startswith("place:"):
        return None
    online = _online(data)
    if any(o.startswith(who[:4]) for o in online if o):
        return None
    waiting = _waiting_letter(says, who) if _fresh_online(data) is not None else None
    if waiting:
        return ("%s нет в игре, а твоё письмо ему ещё не дошло (в %s: «%s»): одно письмо ждёт его за раз. Ждать ответа не "
                "надо — решай сам, что в твоих силах (своё — по своему слову, общее деревни — по правилам деревни), а что "
                "спросить — отложи в «потом» (`хочу потом <цель> для=%s`) и займись делом; итог скажешь, когда он придёт. "
                "Дополнить письмо или сказать новое и важное (беда) — отправь ещё раз, тогда уйдёт."
                % (to, time.strftime("%H:%M", time.localtime(waiting.get("t", 0))), (waiting.get("text") or "")[:100], to))
    sent = [e for e in says if e.get("letter") and str(e.get("to") or "").lower().startswith(who[:4])
            and e.get("t", 0) >= time.time() - 3600]
    if len(sent) < LETTERS_AN_HOUR:
        return None
    last = sent[-1]
    return ("%s нет в игре, а за час ему уже ушло писем: %d (последнее в %s: «%s»). Пока его нет, письма копятся пачкой: "
            "о том же больше не пиши — обещание ему запиши в «потом» (`хочу потом <цель> для=<имя>`), когда он придёт, скажи итог "
            "одним сообщением. Что-то новое и важное (беда, просьба) — отправь ещё раз, тогда уйдёт." % (to, len(sent), time.strftime("%H:%M", time.localtime(last.get("t", 0))),
                                                 (last.get("text") or "")[:100]))


def _waiting_letter(says, who):
    """The latest letter of this resident to `who` within LETTER_WAIT that has not been given yet (the mod tells it with
    «(пока тебя не было)» when the player comes: that line in the events ends the waiting), or None."""
    now, last = time.time(), None
    for e in says:
        to = str(e.get("to") or "").lower().lstrip("@")
        if str(e.get("text") or "").startswith("(пока тебя не было)") and (not to or to.startswith(who[:4])):
            last = None
        elif e.get("letter") and to.startswith(who[:4]) and now - float(e.get("t") or 0) <= LETTER_WAIT:
            last = e
    return last


def _away_line(data, text, to, ch):
    """The words go to a player not in the game (a letter): the plain line for the resident (presence.away_note), or ''.
    Only for a name the journal of entries knows or a private line by name."""
    who = _addressee(text, to)
    if not who or who.lower() in _bot_names(data) or who.lower() in NOT_A_NAME:
        return ""
    import presence
    st = presence.status(data, who)
    if st["in_game"] is not False or st["resident"] or not (st["seen"] or ch == "direct"):
        return ""
    return "(" + (presence.away_note(data, who) or "") + ")"


def _fresh_online(data):
    """Who is in the game by AdminLink's list (admin-players.json) when it is fresh (2 min), else None: not known."""
    p = ctl.read_json(os.path.join(data, "admin-players.json")) or {}
    if time.time() - float(p.get("ts") or 0) > 120:
        return None
    return {str(x.get("name") or "").lower() for x in p.get("players") or []}


def _heard_from(bot, who, since):
    """(when, how) the player `who` last spoke in the bot's hearing (its events since `since`): how — «panel» for a line
    from the admin panel; (0, None) when not heard."""
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return 0, None
    last, via = 0, None
    for line in tail:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "chat" and not e.get("fromBot") and str(e.get("from") or "").lower() == who \
                and float(e.get("t") or 0) >= max(since, last):
            last, via = float(e.get("t") or 0), e.get("via")
    return last, via


RIPE_RX = re.compile(r"(?<!не\s)(?<!ещё\s)(?<!еще\s)\b(созрел\w*|поспел\w*|спел(?:а|и|ые|ая|ое|ых)?)\b", re.I)
RIPE_NEAR = 48              # the bushes it saw this close
RIPE_FRESH = 1800           # and this lately


def _ripe_claim(data, bot, text):
    """«клюква у дома созрела, собираю» while the bushes of that kind it saw near within half an hour have no ripe
    berries (13.11 «Проба» e57: Марфа's own `кусты` a minute before — «ягоды зреют», «без цвета и ягод» —, and «созрела»
    to Лука; then «ещё не спела»). One line, or None."""
    if not RIPE_RX.search(text):
        return None
    try:
        import bushes
    except Exception:      # noqa: BLE001
        return None
    types, berry = bushes.types_of(re.findall(r"[а-яёa-z]+", text.lower()))
    if not berry:
        return None
    pos = ((ctl.read_json(ctl.bot_path("state", bot)) or {}).get("bot") or {}).get("pos")
    if not pos:
        return None
    now = time.time()
    seen = [b for b in bushes.nearby(bushes.load(data), pos, RIPE_NEAR, types or None)
            if now - float(b.get("seen") or 0) < RIPE_FRESH and b.get("stage")]
    if not seen or any(b.get("stage") == "ripe" for b in seen):
        return None
    stages = sorted({bushes.STAGE_RU.get(b["stage"], b["stage"]) for b in seen})
    kind = ", ".join(bushes.TYPE_RU.get(t, t) for t in types) if types else "ягодные кусты"
    return ("в твоих словах ягоды спелые, а %s рядом (видено за полчаса, кустов %d) — %s: спелых нет. Скажи, как есть "
            "(зреют — когда созреют, тогда и соберёшь)." % (kind, len(seen), ", ".join(stages)))


ALL_BUSY_RX = re.compile(r"\b(?:все|всё)\s+(?:работают|при\s+деле|заняты|в\s+деле|трудятся)\b|\bработают\s+все\b"
                         r"|\bникто\s+не\s+(?:стоит|сидит|простаивает|без\s+дела)\b", re.I)
IDLE_OR_FAILED = re.compile(r"без дела|занятие «[^»]+» не вышло|МЁРТВ|МЕРТВА|не в мире")


def _all_busy_claim(data, bot, text):
    """«работают все» while «люди» (the facts of the village a resident has) shows a neighbour idle or with its
    occupation failed just now (13.11 «Проба» e64: Лука to the elder «посмотрел, работают все», Марфа's «огород» had
    failed and Ярополк's kilns stood unlit). One line, or None."""
    if not ALL_BUSY_RX.search(text):
        return None
    try:
        import villagewatch
        rows = villagewatch.people_lines(data, bot)[1:]
    except Exception:      # noqa: BLE001
        return None
    off = [r for r in rows if IDLE_OR_FAILED.search(r)]
    if not off:
        return None
    return ("ты пишешь, что все при деле, а по «люди» сейчас: %s. О соседях говори только то, что видишь или знаешь "
            "(«люди», что они сами сказали), и как есть." % "; ".join(
                re.sub(r";\s*в руках:.*$", "", r)[:220] for r in off[:3]))


ASK_AGAIN_WINDOW = 1800   # its question to the elder this long ago, unanswered: no second one (e39)
ELDER_NEAR = 600            # a nameless line counts as to the elder when the elder spoke this lately


def _elder_names(data, bot):
    try:
        import village
        board = village.load(data)
        vid = village.place_of(board, bot)
        return [n.lower() for n in village.player_elders(board, vid)] if vid is not None else []
    except Exception:      # noqa: BLE001
        return []


def _to_elder(e, elder):
    """Whether its say event went to the elder: to them, in answer to them, or aloud with them hearing."""
    to = str(e.get("to") or e.get("re") or "").lower().lstrip("@")
    if to:
        return to == elder
    head = _addressee(str(e.get("text") or ""), "").lower()          # aloud, but «Лука, …» is Лука's
    if head and head != elder and (ctl.real_name(head) or "").lower() != elder:
        return False
    return elder in [str(h).lower() for h in (e.get("heard") or []) + (e.get("players") or []) if h]


def _asked_again(data, bot, text, to, says):
    """A second question to the elder with no word of theirs since the first: held (13.11 «Проба» e39: «берите все
    приготовленный рогоз» — Василиса's «отдать тебе?» at 18:09, 18:12 and 18:14; «все дайте еды» — «кому сколько?» from
    four residents, one asking twice). One question is fine; the second goes only if it insists (said again)."""
    if "?" not in text:
        return None
    elders = _elder_names(data, bot)
    if not elders:
        return None
    who = _addressee(text, to).lower().lstrip("@")
    try:
        who = (ctl.real_name(who) or who).lower() if who else who
    except Exception:      # noqa: BLE001
        pass
    now = time.time()
    for elder in elders:
        last, _ = _heard_from(bot, elder, now - 6 * 3600)
        if who != elder and not ((not who or who in NOT_A_NAME) and last and now - last < ELDER_NEAR):
            continue
        asked = [e for e in says if "?" in str(e.get("text") or "") and float(e.get("t") or 0) > max(last, now - ASK_AGAIN_WINDOW)
                 and _to_elder(e, elder)]
        if not asked:
            continue
        q = asked[-1]
        return ("ты уже спросил(а) %s в %s («%s»), и с тех пор %s ничего не сказал(а). Второй раз не спрашивай: сделай, "
                "как понял(а) последнее слово старосты, и скажи, что сделал(а), — или займись своим, пока не ответят."
                % (elder, time.strftime("%H:%M", time.localtime(float(q.get("t") or 0))),
                   str(q.get("text") or "")[:100], elder))
    return None


def _absent(data, bot, text, to, says):
    """The first line to a player who has left the game: held once (11.11 Проба, e2: the player asked «кто за хозяйство?»
    and left at 21:28:10; at 21:29 Лука answered him twice — two letters, told 52 minutes later «(пока тебя не было)», when
    the kasha and the pot were long another matter). Said again — it goes as a letter."""
    who = _addressee(text, to).lower()
    if not who or who in _bot_names(data) or who in NOT_A_NAME:
        return None
    online = _fresh_online(data)
    if online is None or any(o.startswith(who[:4]) for o in online if o):
        return None
    if any(e.get("letter") and str(e.get("to") or "").lower().startswith(who[:4]) for e in says):
        return None                                         # writing letters already: _letters counts them
    heard, via = _heard_from(bot, who, time.time() - 6 * 3600)
    if not heard or via == "panel":
        return None                                         # not a player it talks with; or the admin's panel gets it
    return ("%s сейчас нет в игре (последнее слово от него — в %s): эти слова не услышат, они станут письмом и дойдут, только когда он "
            "вернётся, — может, через час, когда это уже не новость. Если это касается тех, кто рядом (староста, соседи), скажи "
            "им; нужно именно ему — отправь ещё раз, уйдёт письмом, одним и коротким. Обещал(а) ему вещь или дело — запиши в «потом» "
            "(`хочу потом <цель> для=%s`): начнётся само, когда он придёт, а пока письмо повторять не надо." % (
                _addressee(text, to), time.strftime("%H:%M", time.localtime(heard)), _addressee(text, to)))


def _chatter(data, bot, to, says):
    """The fourth line to the same resident within 10 minutes: held (e202: at the fire «пойдём за ягодами», «отнесу пять»,
    «приняла пять» round and round, a paid turn each, and nobody went)."""
    who = (to or "").lower()
    if not who or who not in _bot_names(data):
        return None
    mine = [e for e in says if e.get("t", 0) >= time.time() - CHATTER_WINDOW
            and str(e.get("to") or e.get("re") or "").lower().startswith(who[:4])]
    limit = CHATTER
    if _chief_pair(data, bot, who):
        # A resident and the elder of its village (23.10 lab «к железу»: Ратмир's reports to Всеволод — «топор готов»,
        # «камень собрал», «яму осмотрел» — were held 10 times, and the elder's orders too): the line of command. What
        # answers the other's word is no chatter — only its lines since the other last spoke to it count, and more of
        # them; the same words again are still caught as a repeat (above).
        heard = _last_heard(bot, who)
        mine = [e for e in mine if e.get("t", 0) > heard]
        limit = CHATTER_CHIEF
    if len(mine) < limit:
        return None
    return ("ты уже сказал(а) %s %d раз за 10 минут — хватит слов: сделай дело командой (give, goto, roast…) или промолчи. "
            "Если это правда новое — отправь ещё раз, тогда уйдёт." % (to, len(mine)))


def _chief_pair(data, bot, who):
    """The bot and `who` (a name) are a resident and the elder of its village — the founder or role elder (village.py
    _exile_ground) — either way round."""
    try:
        import village
        b = village.load(data)
    except Exception:      # noqa: BLE001
        return False
    members = b.get("members") or {}
    other = next((k for k, m in members.items() if str(m.get("name") or "").lower().startswith(who[:4])
                  and len(str(m.get("name") or "")) >= 3), None)
    me = members.get(str(bot)) or {}
    if other is None or not me.get("village") or (members.get(other) or {}).get("village") != me.get("village"):
        return False
    v = next((x for x in b.get("villages") or [] if x.get("id") == me.get("village")), {}) or {}

    def elder(key):
        import village as _v
        return (v.get("founded") or {}).get("who") == str(key) or _v.is_elder(members.get(str(key)))
    return elder(bot) != elder(other)


def _last_heard(bot, who):
    """When `who` last spoke to the bot (a chat in its events), within the chatter's window; 0 if not."""
    path = ctl.bot_path("events", bot)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 300000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return 0
    last, since = 0, time.time() - CHATTER_WINDOW
    for line in tail:
        if '"chat"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "chat" and e.get("t", 0) >= since and str(e.get("from") or "").lower().startswith(who[:4]):
            last = max(last, e.get("t", 0))
    return last


def _place_target(data, bot, to):
    target = to.lower().lstrip('@').replace('ё', 'е')
    if target.startswith('place:'):
        return target[6:]
    if target not in ('place', 'village', 'деревня', 'чат', 'поселок'):
        return None
    state = ctl.read_json(os.path.join(data, 'claudebots', 'chats-state.json')) or {}
    rooms = state.get('places') or {}
    for field in ('visitors', 'bots'):
        for key, room in rooms.items():
            if str(bot) in [str(i) for i in room.get(field, [])]:
                return str(key)
    return target


# The inner workings in a resident's words (10.11: «чтобы нпс общались в чате не упоминая тело, душу или что-то
# ещё системное. Всё это вместе — это НПС, и всё, что он делает, делает сам и говорит от своего имени; это важно для
# погружения в роль»): its prompts speak of «тело», «душа», «занятие от=», commands — the people hear none of it.
SYSTEM_RX = re.compile(
    r"\bтел(о|а|у|ом|е)\b|\bдуш(а|и|у|ой|е)\s+(включ|жител|вед|режим)|\bрежим\w*\s+душ|\b(моя|твоя|его|её|ее)\s+душа\s+"
    r"(выбрал|решил|ведёт|ведет|говорит телу)|\bагент\w*|\bнейросет\w*|\bИИ\b|\bClaude\b|\bКлод\w*\s+ведёт|"
    r"\bbot\.py\b|\bpython\b|\bприказ\w*\s+(телу|боту|моду)|\bкоманд\w*\s+(телу|боту)|\bстароста-код|\bдиспетчер\w*|"
    r"\bраспорядок\w*\s+(по\s+рол|занят|код)|\bдеревц\w*\s+умени|\bниточк\w*|\bинженер\w*|\bсмотрител\w*|\bсервер\w*|"
    r"\bмод(а|е|у|ом)?\b|\bкод\w*\b|\bjson\b|\b(at|pos|what|player|to)=|\b(goto|storeall|give|craft|descend)\b",
    re.I)
SYSTEM_SAY = ("не уйдёт: в словах — устройство («%s»), а люди его не знают. Ты — живой житель: всё делаешь сам и говоришь "
              "от себя («нарублю», «я поел», «пойду к реке»), без тела, души, занятий, команд и кода. Скажи по-человечески")


# The routine's status of an occupation by its catalog key (24.11 «Проба» e278: «не готово, встала: «стройка»», «не вышло с
# «стройка»», «не возьмусь за «склад»», «готово: «стройка»»): the key in quotes after a status word is the machinery's.
STATUS_RX = re.compile(r"(?:встал[аио]?|не\s+вышло\s+с|не\s+возьмусь\s+за|готово|не\s+начал\w*|занятие|дело)\s*:?\s*«([^»]{2,24})»",
                       re.I)


# «Работу остановила» while the elder's goal still goes (24.11 «Проба» e284: Забава's `занятие стоп` was refused — the goal
# was LehaBor's —, she told him «работу остановила», then had to take it back: «работу я не останавливала»).
STOPPED_RX = re.compile(r"(?<!не )\b(?:работу|дело|цель|занятие)\s+(?:я\s+)?(?:уже\s+)?(?:останов|прекрат|брос)\w*|"
                        r"(?<!не )\b(?:останов|прекрат|брос)\w*\s+(?:я\s+)?(?:работу|дело|цель|занятие)\b", re.I)


DRAWING_WORD = r"(?:чертёж\w*|чертеж\w*|проект\w*|план\w* (?:дома|постройки|избы|склада|столовой|трапезной))"
ORDERED_RX = re.compile(r"\b(?:заказал[аи]?|заказ\s+(?:отдал\w*|отправил\w*|принят\w*|подал\w*)|"
                        r"попросил[аи]?\s+нарисовать|отдал[аи]?\s+рисовать)\b", re.I)
NOT_ORDERED_RX = re.compile(r"\bне\s+(?:\w+\s+){0,2}(?:заказал|заказан|вышл|получил|принял|приняли)|\bещё\s+не\b|\bпока\s+не\b"
                            r"|\bзакажу\b|\bзаказать\b", re.I)


def _drawing_claim(data, bot, text):
    """«чертёж заказал», «заказ на проект отдал» said with no request of this resident's in the architect's queue (25.11 «Проба»
    e297: Лука's `архитектор …` answered «нельзя: … 5 заявок за сутки» at 19:08:00, and in the same breath his «Марфа,
    чертёж столовой заказал» went; then «я соврал по запарке»). The held words name what the order's answer said; None —
    no such claim, or a request of its own is queued, being drawn or drawn lately."""
    for sentence in re.split(r"[.!?;\n]+", str(text or "")):
        if not (ORDERED_RX.search(sentence) and re.search(DRAWING_WORD, sentence, re.I)) or NOT_ORDERED_RX.search(sentence):
            continue
        now = time.time()
        try:
            import village_architect as va
            mine = [r for r in va.requests(data) if str(r.get("by")) == str(bot)
                    and (r.get("state") in ("queued", "working", "ask") or now - float(r.get("t") or 0) < 86400)
                    and r.get("state") != "cancelled"]
        except Exception:      # noqa: BLE001 — no queue to read: not judged
            return None
        if mine:
            return None
        last = next((out for _t, cmd, out in reversed(_actions(data, bot, now - 3 * 3600))
                     if re.match(r"\s*(?:архитектор|architect|зодчий)\b", cmd)), None)
        why = (" — ответ был: «%s»" % re.sub(r"^нельзя:\s*", "", last)[:160]) if last else ""
        return ("ты пишешь, что чертёж заказан, а заказа нет%s. Скажи как есть: чертёж пока не заказан, и когда "
                "попробуешь снова (без слов о том, кто рисует)." % why)
    return None


def _stopped_claim(data, bot, text):
    """The held words for «I stopped the work» said while the occupation goes on (an elder's goal the resident cannot stop
    by a word), else None."""
    if not STOPPED_RX.search(str(text or "")):
        return None
    try:
        import occupation
        occ = occupation.load(data, bot)
        if not occupation.running(occ):
            return None
        g = occupation.elder_goal(occ) or occ
        return ("не уйдёт: работа не остановлена — «%s» идёт (поставил(а) %s). Снять её — `цель отказ '<почему>'`, "
                "а потом и скажи, что сняла; или скажи, что делаешь сейчас" % (
                    occupation.say_subject(g), g.get("by") or "ты сам(а)"))
    except Exception:      # noqa: BLE001
        return None


def _catalog_key(word):
    try:
        import occupation
        return str(word or "").strip().lower() in occupation.BY_KEY
    except Exception:      # noqa: BLE001
        return False


def system_words(text):
    """The inner word in a line (SYSTEM_RX), or None. The honest answer to «ты человек или ИИ?» (SOUL.md) goes by
    itself: a line that answers that question — with «человек» in it — is let through."""
    internal = internalroles.word(text)
    if internal:
        return internal
    m = STATUS_RX.search(str(text or ""))
    if m and _catalog_key(m.group(1)):
        return m.group(0)
    m = SYSTEM_RX.search(str(text or ""))
    if not m:
        return None
    if re.search(r"\bИИ\b|\bClaude\b|\bнейросет", m.group(0), re.I) and re.search(r"\bчеловек", str(text), re.I):
        return None
    return m.group(0)


# ---- words about what the stores hold, said with no look (15.11 «Проба» e136) ----
# Лука «остальное в погребе» (to PlayerE), the next minute «про погреб не знаю, сам не смотрел»: from memory both. The turn of a
# soul carries no stores' list (the autopilot's does) — `склады` / `запасы` / `погреб` is how it looks. A line that tells what lies
# in a store (cellar, storehouse, chest) with no such look in the last 10 minutes is held once and gets the census of now: the
# corrected line goes (the look is counted from the census it was shown).
STORE_RX = re.compile(r"\b(?:погреб\w*|склад\w*|кладов\w*|амбар\w*|ледник\w*|сундук\w*|ящик\w*)", re.I)
STORE_IN_RX = re.compile(r"\b(?:в|на|из|со|с)\s+(?:\S+\s+)?(?:погреб|склад|кладов|амбар|ледник|сундук|ящик)\w*|"
                         r"(?:погреб|склад|кладов|амбар|ледник)\w*\s+(?:есть|полн\w*|пуст\w*|полон)", re.I)
CONTENT_RX = re.compile(r"\b(?:остальн\w*|остаток|остатк\w*|осталос\w*|полно|полон|полна|пуст\w*|много|мало|хватит|хватает|"
                        r"лежит|лежат|лежало|есть|нет|нету|хранится|хранятся)\b", re.I)
FOOD_RX = re.compile(r"\b(?:реп[аыуе]|морков\w*|пастернак\w*|мяс\w*|еда|еды|еду|зерн\w*|рож\w*|овощ\w*|ягод\w*|клюкв\w*|мёд|мед|"
                     r"каш\w*|хлеб\w*|рыб\w*|дров\w*|брёвн\w*|бревн\w*|глин\w*|кирпич\w*|слитк\w*|инструмент\w*)\b", re.I)
STORE_SKIP = re.compile(r"\bне\s+(?:знаю|смотрел\w*|проверял\w*|видел\w*|помню)|\bпровер[юя]\w*|\bпосмотрю\b|\bглян\w*|\bзагляну\b|"
                        r"\bсхожу\b|\bсходи\w*|\bпосмотри\w*|\bпойду\b|\bпойд[её]м\b|\bесли\b|\bли\b|\?|"
                        r"\bпо\s+памяти\b|\bпомню\b|\bраньше\b|\bвроде\b|\bкажется\b|\bнаверное\b|\bможет\b|"
                        r"\b(?:по|с)?ложу\b|\b(?:по|с)?ложил\w*|\bубер\w*|\bубрал\w*|\bотнес\w*|\bотнёс\w*|\bнесу\b|\bкладу\b|"
                        r"\bвозьм\w*|\bберу\b|\bвзял\w*|"
                        r"\bслыш\w*|\bговор\w*|\bсказал\w*|\bрасск\w*|\bпо\s+слов\w*|\bобещал\w*|"      # (retold: «Лука говорит, что в погребе репа»)
                        r"\bнатаска\w*|\bпринес\w*|\bпринёс\w*|\bсложил\w*|\bскладыва\w*|\bзаполн\w*", re.I)
LOOK_CMDS = ("склады", "запасы", "stock", "stocks", "погреб", "inspect", "getfood", "restock")
LOOK_WINDOW = 600           # seconds: a look this young and less holds the words
LOOK_EVENT_DO = ("getfood", "restock", "inspect", "stock")


def _tail(path, size):
    try:
        with open(path, "rb") as f:
            cut = max(0, os.path.getsize(path) - size)
            f.seek(cut)
            lines = f.read().decode("utf-8", "replace").splitlines()
            return lines[1:] if cut else lines          # (only a line cut in half is dropped)
    except OSError:
        return []


def _recent_events(bot, since):
    out = []
    for line in _tail(ctl.bot_path("events", bot), 300000):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if float(e.get("t") or 0) >= since:
            out.append(e)
    return out


def _actions(data, bot, since):
    """The resident's own commands since `since`: [(t, cmd, out)] (brain/actions.jsonl, the log bot.py keeps)."""
    out = []
    for line in _tail(os.path.join(data, "claudebots", str(bot), "brain", "actions.jsonl"), 200000):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if float(e.get("t") or 0) >= since:
            out.append((float(e["t"]), str(e.get("cmd") or ""), str(e.get("out") or "")))
    return out


def _looked(data, bot, now, window=LOOK_WINDOW):
    """When the resident last looked at its stores (a stores' command in its actions, a getfood/restock in its events, or the
    census shown it by this check), or 0."""
    last = 0.0
    for t, cmd, _out in _actions(data, bot, now - window):
        if cmd.split()[:1] and cmd.split()[0].lower() in LOOK_CMDS:
            last = max(last, t)
    for e in _recent_events(bot, now - window):
        if e.get("type") == "task" and e.get("do") in LOOK_EVENT_DO and e.get("state") in ("done", "ok"):
            last = max(last, float(e.get("t") or 0))
    shown = float((ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "storelook.json")) or {}).get("t") or 0)
    return max(last, shown) if now - shown < window else last


def _store_claim(data, bot, text):
    """The line says what a store holds («остальное в погребе», «на складе репа и морковь»), and the resident has not looked
    at its stores in the last 10 minutes: one line with what it knows of them, once (the next line goes)."""
    now = time.time()
    hit = None
    for sentence in re.findall(r"[^.!?;\n]+[.!?;\n]*", text):
        if not STORE_RX.search(sentence) or STORE_SKIP.search(sentence) or not STORE_IN_RX.search(sentence):
            continue
        if PAST_SEEN.search(sentence):
            continue                        # said as what it saw and when
        if CONTENT_RX.search(sentence) or FOOD_RX.search(sentence):
            hit = sentence.strip()
            break
    if not hit or _looked(data, bot, now):
        return None
    brief = ""
    try:
        import stocks
        import storeknow
        brief = stocks.brief(data, bot, view=storeknow.view(data, bot)) or ""
    except Exception:      # noqa: BLE001
        brief = ""
    brief = re.split(r"\. Где именно", brief)[0][:700]
    _save(os.path.join(data, "claudebots", str(bot), "brain", "storelook.json"), {"t": round(now, 1)})
    return ("в словах «%s» — что лежит в погребе или на складе, а за последние 10 минут ты на склады не смотрел (`склады`, "
            "`запасы`, `погреб`): это по памяти. %sСкажи, как помнишь и когда видел(а) («час назад видел…»), или загляни "
            "(`склады осмотреть`), потом говори." % (hit[:100], ("Ты знаешь: " + brief + ". ") if brief else ""))


# ---- «я видел …» with no look, and a heard line said as one's own (15.11 «Проба» e137) ----
# Лука to Марфа «олово у твоего дома лежит, пара слитков, я видел» — no `где олово` and no note of it in any of its looks; Марфа
# went to search at her house and, thanking, repeated the words of Лука («медь у меня есть, двадцать самородков в сумке») as a
# claim of her own. What was heard is told as heard («Лука говорит…»), what was seen — after the look.
SEEN_RX = re.compile(r"\b(?:видел|видела|заметил|заметила)\b", re.I)
SEEN_SKIP = re.compile(r"\bне\s+(?:видел|видела|заметил|заметила)\b|\?|\bесли\b|\bкогда\b", re.I)
SEEN_WINDOW = 1800
SEEN_LOOKS = ("где", "around", "see", "склады", "запасы", "stock", "find", "finds", "scout", "запомнить", "память", "вспомнить",
              "люди", "inspect", "кусты", "ягоды", "vein", "прошупать")
# stem in the words -> what its look would carry (the answers speak English codes and Russian both)
THING_STEMS = ((r"олов\w*", "олов|tin|cassiterite"), (r"мед[иьюе]\w*|медн\w*", "мед|copper|malachite"),
               (r"желез\w*", "желез|iron|hematite|limonite|magnetite"), (r"свин\w*", "свин|lead|galena"),
               (r"уг(?:ол|л)\w*", "уг(?:ол|л)|coal|charcoal"), (r"торф\w*", "торф|peat"), (r"олень|оленя|оленей", "олен|deer"),
               (r"кабан\w*", "кабан|pig"), (r"волк\w*", "волк|wolf"), (r"глин\w*", "глин|clay"), (r"руд\w*", "руд|ore"),
               (r"слитк\w*|самородк\w*", "слитк|самородк|ingot|nugget"))


def _seen_claim(data, bot, text):
    """«я видел <вещь> …» when none of its looks in the last half hour (`где`, `around`, `склады`, `запасы`, finds, notes)
    names the thing: held once."""
    now = time.time()
    for sentence in re.findall(r"[^.!?;\n]+[.!?;\n]*", text):
        if not SEEN_RX.search(sentence) or SEEN_SKIP.search(sentence):
            continue
        stems = [seen for said, seen in THING_STEMS if re.search(r"\b(?:%s)" % said, sentence, re.I)]
        if not stems:
            continue
        look = _look_text(data, bot, now - SEEN_WINDOW)
        if all(re.search(seen, look, re.I) for seen in stems):
            continue
        return ("ты пишешь «%s» — а в последние полчаса ни одной твоей находки, осмотра или записи об этом нет (`где <что>`, "
                "`around`, `склады`, память). Не говори «я видел» по смутной памяти: посмотри (`где …`, дойди) и скажи, что "
                "увидел, либо «слышал, что …», либо «не знаю»." % sentence.strip()[:110])
    return None


def _look_text(data, bot, since):
    """The words of what the resident could have seen: its own look commands and their answers, the events of finds and
    notices, its memory notes."""
    out = []
    for _t, cmd, answer in _actions(data, bot, since):
        if cmd.split()[:1] and cmd.split()[0].lower() in SEEN_LOOKS:
            out.append(cmd + " " + answer)
    for e in _recent_events(bot, since):
        if e.get("type") in ("find", "notice", "sight"):
            out.append(json.dumps(e, ensure_ascii=False))
    out.append("\n".join(_tail(os.path.join(data, "claudebots", str(bot), "brain", "memories.jsonl"), 60000)))
    try:                            # what it saw inside the stores, whenever that was: «видел час назад» is a look too
        import storelook
        for look in storelook.looks(data, bot).values():
            out += list((look.get("items") or {}).keys())
    except Exception:      # noqa: BLE001
        pass
    out += _eyes_text(data, bot, since)
    return " ".join(out).lower()


def _eyes_text(data, bot, since):
    """What the resident's eyes gave: the sight of its state now (state.json sight[]), what it noted on the way (brain/seen.json
    records, brain/impressions.json) since `since` — scene.py. «Я видел оленя у реки» from the scene is a look."""
    out = []
    try:
        for s in ((ctl.read_json(ctl.bot_path("state", bot)) or {}).get("sight") or []):
            if isinstance(s, dict):
                out.append(str(s.get("what") or s.get("code") or ""))
    except Exception:      # noqa: BLE001
        pass
    seen = ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "seen.json")) or {}
    for r in seen.get("recs") or []:
        if isinstance(r, dict) and float(r.get("last") or r.get("t") or 0) >= since:
            out.append(str(r.get("s") or ""))
    imp = ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "impressions.json")) or {}
    for row in list(imp.get("today") or []) + list(imp.get("pending") or []):
        if isinstance(row, dict) and float(row.get("t") or 0) >= since:
            out.append(str(row.get("text") or ""))
        elif isinstance(row, str):
            out.append(row)
    return out


ECHO_SPAN = 600
ECHO_SIMILAR = 0.78
FIRST_RX = re.compile(r"\b(?:у\s+меня|в\s+сумке|я\s+(?:нашёл|нашел|нашла|видел|видела|принёс|принесла|взял|взяла)|со\s+мной)\b", re.I)


def _echo_claim(data, bot, text, to):
    """A sentence of the line in the first person («у меня есть …», «в сумке …», «я нашёл …») that is the words of the one it
    speaks to, said to it a few minutes ago (≥ 78 % alike): his «у меня» was his, not hers. Held once, with her own bag; a
    claim her bag meets (the thing she names is in it) goes."""
    who = _addressee(text, to)
    if not who:
        return None
    now = time.time()
    heard = [e for e in _recent_events(bot, now - ECHO_SPAN) if e.get("type") == "chat" and e.get("text")
             and str(e.get("from") or "").lower().startswith(who.lower()[:4])]
    if not heard:
        return None
    for sentence in re.findall(r"[^.!?;\n]+[.!?;\n]*", text):
        if not FIRST_RX.search(sentence) or len(sentence) < 25:
            continue
        for e in reversed(heard):
            for theirs in re.findall(r"[^.!?;\n]+[.!?;\n]*", str(e.get("text") or "")):
                if not FIRST_RX.search(theirs) or difflib.SequenceMatcher(None, _norm(sentence), _norm(theirs)).ratio() < ECHO_SIMILAR:
                    continue
                tok = re.findall(r"[а-яёa-z0-9]+", sentence.lower())
                t = next((x for x in (_thing_at(tok, i, 1) for i in range(len(tok))) if x), None)
                if not t:
                    continue                                  # (no thing named: «у меня в сумке пусто» is true of anyone's bag)
                bag = _bag(bot)
                if _carried(bag, t):
                    continue                                  # (hers too: the bag says so)
                return ("«%s» — это слова %s (в %s: «%s»), и «у меня» в них его. Своё скажи по своей сумке (сейчас: %s) — или как "
                        "услышанное: «%s говорит, что …»." % (sentence.strip()[:90], who, time.strftime("%H:%M", time.localtime(e.get("t", 0))),
                                                              theirs.strip()[:90], _bag_text(bag), who))
    return None



def check(data, bot, args):
    """None — let the words go; else one line for the agent: why not, and how things are now."""
    text, to = _words(args)
    if internalroles.word(text):
        return internalroles.REWRITE
    try:                                        # a quiet instruction retold or named — never let through (e258)
        said = speechtruth.note_claim(data, bot, text)
        if said:
            return "Не сказано (проверка слов): " + said
    except Exception:      # noqa: BLE001  (a check that fails holds no words)
        pass
    # Only what people hear: a resident's private word to another resident never reaches the chat («Ратмир, отдай через
    # give» between the elder and its own is no one's immersion).
    to_bot = bool(to) and to.lower().lstrip("@") in _bot_names(data) and not any(str(a) == "to=near" for a in args[1:])
    inner = None if to_bot else system_words(text)
    if inner:
        return SYSTEM_SAY % inner.strip()
    if len(text) < 12:
        return None                                         # «да», «иду», a name: nothing to check
    memo_path = os.path.join(data, "claudebots", str(bot), "brain", "speechcheck.json")
    with _one_at_a_time(memo_path):
        return _check(data, bot, text, to, memo_path, _channel(args, to))


@contextlib.contextmanager
def _one_at_a_time(path, wait=3.0):
    """One check at a time for a bot (a lock file by its memo): two turns at once see each other's words (19.10 17:11:17
    e371: two of Михаил's agents answered the player in the same second, neither line in the events yet). Not got in
    `wait` — checked without it rather than not at all; a lock older than 10 s was left by a killed check."""
    lock, fd, end = path + ".lock", None, time.time() + wait
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 10:
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.time() > end:
                break
            time.sleep(0.05)
        except OSError:
            break
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


def _channel(args, to):
    """How a say/tell goes: "aloud" (heard by those near, the corner) or "direct" (to one by name — the private line, the
    letter to one away)."""
    kv = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in args[1:] if "=" in str(a) and str(a).split("=", 1)[0].isidentifier()}
    named = str(kv.get("player") or "").strip() or (str(kv.get("to") or "").strip() if str(kv.get("to") or "").lower() not in NOT_A_NAME else "")
    return "direct" if (args and args[0] == "tell") or named else "aloud"


def _event_channel(e):
    if e.get("ch"):
        return e["ch"]                                      # a line let go here (the memo): its own mark
    if e.get("letter") or e.get("private") or e.get("public") or (e.get("to") and not e.get("aloud")):
        return "direct"
    return "aloud" if e.get("aloud") else (e.get("ch") or None)


# ---- «скажи, где …», «куда положить?» before its own look (16.11 «Проба» e154 e164 e169 e173 e178) ----
# Ульяна «покажи, где печная зона» (letters to an absent elder, three times); Лука, Марфа, Забава, Гостомысл «скажи, куда
# положить» with stores of room in the village; Василиса «скажи, где взять», «скажи, где ты»; Гостомысл «руду ты видел
# где-то?». A question about a place goes out with the result of its own search, as a player asks after looking.
# A request is the imperative («скажи», «покажите») or «скажешь/покажешь» to the one asked; «покажу, где печь», «скажу,
# где…», «я не скажу, где клад» answer or refuse and ask nothing (review 17.11), as does «не говори»-like «не скажи».
ASK_VERB = (r"(?:(?:покаж|подскаж|укаж|скаж)(?:ите|и|ешь|ете)|напиш(?:ите|и|ешь|ете)|назов(?:ите|и|ешь|ёшь|ете|ёте))")
ASK_VERB_RX = re.compile(r"(?<![а-яё])(не\s+)?" + ASK_VERB + r"(?![а-яё])", re.I)
WHERE_ASK_RX = re.compile(
    r"(?<![а-яё])" + ASK_VERB + r"(?![а-яё])[^.!?]{0,30}?\b(?:где|куда|как\s+(?:к\s+)?(?:ней|нему|ним|туда)\s+пройти)\b", re.I)
# (these only in a question — «?» or «скажи» in the sentence —: «иду к складу, где лежит глина» asks nothing)
WHERE_Q_RX = re.compile(
    r"\bкуда\s+(?:\S+\s+){0,2}?(?:положить|класть|сложить|нести|отнести|деть|девать|убрать|ставить|поставить)\b"
    r"|\bгде\s+(?:\S+\s+){0,2}?(?:взять|найти|искать|брать|копать|лежит|лежат|стоит|стоят)\b"
    r"|\b(?:ты|вы)\s+(?:\S+\s+)?(?:видел|видела|видели|встречал\w*)\b[^.!?]{0,30}\bгде\b"
    r"|\bкто\s+(?:\S+\s+)?знает\b[^.!?]{0,12}\bгде\b", re.I)          # (e21: «Кто знает, где брёвна для дров, скажите»)
PUT_ASK_RX = re.compile(r"\bкуда\b", re.I)
# Another's doing or belonging: «где Лука оставил мою кирку?», «покажи, где ты её расширил», «где у Луки станок?» — only
# that one knows what they did, no search of one's own answers it (review 17.11). What one saw or took somewhere («ты
# видел их где-то», «где ты взял глину») is a place of the world — it is searched first.
OTHER_DID_RX = re.compile(
    r"\b(?i:где|куда)\s+(?:\S+\s+){0,3}?(?:(?i:ты|вы|он|она|оно|они)|[А-ЯЁ][а-яё]+)\s+(?:\S+\s+){0,2}?"
    r"(?:оставил|положил|поставил|спрятал|убрал|унёс|унес|сложил|бросил|расширил|построил|выкопал|закопал|повесил|отн[её]с"
    r"|перен[её]с|переставил|заложил|сделал|начал|дел|подевал|перепрятал|забрал|увёз|увез|утащил)[а-яё]*\b"
    r"|\b(?i:где|куда)\s+(?:\S+\s+){0,2}?(?:(?i:у)\s+(?:(?i:него|неё|нее|них)|[А-ЯЁ][а-яё]+)|(?i:его|её|ее|их)\s+(?![а-яё]*(?:ть|ти|чь)\b)[а-яё]+)\b")    # «где их взять» — no belonging
QUOTED_RX = re.compile(r"«[^«»]*»|„[^“”]*[“”]|\"[^\"]*\"|“[^”]*”")


def _asking(sentence):
    """The sentence asks: «?», or a request verb not denied («не скажи» is no ask; «не скажешь…» is a polite one)."""
    if "?" in sentence:
        return True
    for m in ASK_VERB_RX.finditer(sentence):
        if not (m.group(1) and re.search(r"(?:и|ите)$", m.group(0), re.I)):
            return True
    return False
WHERE_LOOKS = ("где", "find", "finds", "whereis", "склады", "запасы", "stock", "stocks", "around", "scout", "building", "places",
               "места", "место", "люди", "nearest", "inspect", "see", "look", "погреб", "заявки", "метки", "кусты", "ягоды")
PUT_LOOKS = ("storeall", "store", "putaway", "shed", "переставить", "поленница", "штабель", "cellarput", "склады")
WHERE_WINDOW = 600


def _asks_where(data, bot, text):
    """«скажи, где …» / «куда положить?» with no search of its own in the last 10 minutes: one line — which tools look,
    or None. A put question wants a store tried (storeall/store find a store with room themselves)."""
    m = None
    for sentence in re.findall(r"[^.!\n]+[.!\n]*", QUOTED_RX.sub(" ", text)):
        if OTHER_DID_RX.search(sentence):
            continue
        m = WHERE_ASK_RX.search(sentence)
        if m and re.search(r"\bне\s+$", sentence[:m.start()], re.I) and re.match(r"\w*(?:и|ите)\b", m.group(0), re.I):
            m = None                                        # «не скажи никому, где…» asks nothing
        if not m and _asking(sentence):
            m = WHERE_Q_RX.search(sentence)
        if m:
            break
    if not m:
        return None
    put = bool(PUT_ASK_RX.search(m.group(0)))
    looks = PUT_LOOKS if put else WHERE_LOOKS
    acts = _actions(data, bot, time.time() - WHERE_WINDOW)
    own = None
    for _t, cmd, out in acts:
        w = cmd.split()
        if w and w[0].lower() in ("хочу", "занятие", "рубка", "chop", "woodcut"):
            own = None                                      # it took up the way itself after the look
        m2 = re.search(r"Добыть самому: `хочу [^`]+` — [^.]+", str(out or ""))
        if m2:
            own = m2.group(0)
    if own and not put:
        # 24.11 «Тест-100» e21: Федот looked (`где брёвна`), heard «добыть самому: срубить (топор — есть)» and asked the
        # village «кто знает, где брёвна» all the same
        return ("ты спрашиваешь людей, а добыть можешь сам(а): %s. Возьмись — и скажи, что делаешь; спроси, только если "
                "и так не вышло." % own)
    for _t, cmd, _out in acts:
        w = cmd.split()
        if w and (w[0].lower() in looks or (w[0].lower() == "занятие" and "поход" in cmd.lower())):
            return None
    if put:
        return ("ты спрашиваешь, куда положить, а сама/сам не пробовал(а): `storeall` или `store what=<вещь>` сами найдут "
                "склад деревни с местом (чужое, взятое при переносе склада, — тоже туда); склады полны — `склады` скажет, а "
                "положить можно у склада. Спроси, только если вещь — чья-то и её место правда решает он, и скажи, что проверил(а).")
    return ("ты просишь сказать или показать место, а сама/сам за 10 минут не искал(а): `где <что>` (что видно отсюда и что "
            "знает деревня), `склады <что>`, `around`, `building <что>`; где человек — `люди <ник>`, дойти — `come <ник>`; "
            "дальше глаз — `занятие поход <сторона> '<что>'`. Не нашлось — тогда спроси, сказав, что проверил(а) и что вышло.")


# ---- «наверное, съел» of a thing the journal shows put away or given (16.11 «Проба» e179) ----
ATE_RX = re.compile(r"\b(?:съел|съела|съели|доел|доела|скушал\w*|слопал\w*)\b", re.I)


def _ate_claim(data, bot, text):
    """It says it ate a thing (or must have) that the journal of its hand-overs (handlog.py) shows put on the store or
    given away, and no eating of it: one line with the journal's words, or None."""
    low = text.lower()
    m = ATE_RX.search(low)
    if not m or re.search(r"\bне\s+$", low[:m.start()]) or "?" in low[m.end():m.end() + 40].split(".")[0]:
        return None
    import handlog
    import stocks
    rows = handlog.recent(data, bot, evs=_recent_events(bot, time.time() - handlog.KEEP), span=handlog.KEEP)
    codes = {r["code"] for r in rows}
    if not codes:
        return None
    named = set()
    for w in re.findall(r"[а-яё]{4,}", low):
        pat = stocks.normalize(w)
        if pat != w:
            named |= {c for c in codes if stocks.matches(c, pat)}
    for code in named:
        mine = [r for r in rows if r["code"] == code]
        if any(r["k"] == "ate" for r in mine):
            continue
        fate = handlog.fate_words(rows, code, bag=_bag(bot))
        if fate and ("склад" in fate or "отдано" in fate or fate.endswith("— в сумке")):
            return ("ты пишешь, что съел(а), а по журналу %s съеденным не было: %s. Скажи по журналу, не «наверное»."
                    % (handlog._ru(code), fate))
    return None


def _released_insist(data, bot, text, to):
    """It insists on a promise the one it was given to has let go («нет уж, обещал — значит мой долг», «всё равно
    принесу» right after «я прощаю тебе этот долг, мне не нужно» — 22.11 23:44 e267): not said at the first try. None:
    nobody let it go, or the words do not insist."""
    import relhint
    who = _addressee(text, to)
    rec = relhint.released_by(data, bot, who) if who else None
    if not rec:
        return None
    if not relhint.INSIST_RX.search(text) or not relhint.OWE_RX.search(text):
        return None
    return ("%s снял(а) с тебя это обещание (%s: «%s»). Настаивать «всё равно сделаю» — значит не слышать человека. "
            "Ответь коротко (понял(а), спасибо) и отпусти. Если правда хочешь подарить сам(а) — так и скажи, без «долга»."
            % (rec.get("who"), time.strftime("%H:%M", time.localtime(rec["t"])), str(rec.get("text") or "")[:120]))


def _promise_claim(data, bot, text, to):
    """A promise to make or get a thing («сейчас разожгу огонь», «сделаю тебе кирку») while the goal graph says it cannot be
    kept from here (goals.check: no way to it, the way shut) — not said at the first try, the reason in its words (20.11
    «Проба» e249: Ульяна «сейчас разожгу огонь, погреемся», and the goal check right before it said «сложить свой не вышло: no
    path to 47828.5 111 61008.5» — she was walled in; goals.promised said it AFTER the words had gone, and she had to take
    them back). One that insists after the warning goes (_check). None: no soul, no promise, none checked unkeepable."""
    try:
        import goals
        if not goals._occ().soul_on(data, bot):
            return None
        names = [str(b.get("name")) for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []]
        found = [p for p in goals.promises(text, _addressee(text, None) or None, names)
                 if not p["tid"].startswith("занятие:") and not p["later"]]
        if not found:
            return None
        ctx = goals.ctx_for(data, bot)
        for p in found[:2]:
            chk = goals.check(ctx, getattr(ctx, "rt", None), p["tid"], p["n"])
            if chk.get("kind") == "tree" and chk.get("ok") is False and not chk.get("done"):
                return ("ты обещаешь «%s ×%d», но %s. Не обещай вслепую: сначала убери причину (выбраться — `unstuck`, "
                        "дойти, добыть) или скажи как есть, что так не выйдет. Если всё же уверен(а) — отправь то же ещё раз, "
                        "тогда уйдёт." % (p["tid"], p["n"], str(chk.get("words") or "")[:300]))
    except Exception:      # noqa: BLE001 — no judging: the words go
        return None
    return None


def _check(data, bot, text, to, memo_path, ch=None):
    norm = _norm(text)
    memo = ctl.read_json(memo_path) or {}
    now = time.time()
    warned = {k: t for k, t in (memo.get("warned") or {}).items() if now - t < INSIST}
    # Lines let go a moment ago: their say events may not be in the journal yet (e371).
    said = [s for s in memo.get("said") or [] if isinstance(s, dict) and now - float(s.get("t") or 0) < PENDING]
    place = _place_target(data, bot, to)
    who_key = ctl.say_addressee({"to": to}, text)

    def let_go():
        said.append({"t": round(now, 1), "text": norm, "to": to or None, "place": place, "ch": ch})
        _save(memo_path, {"warned": warned, "said": said[-20:]})
        try:                                                # «отдам тебе пять брёвен»: its promise, checked later
            import deedcheck
            deedcheck.capture(data, bot, text, _addressee(text, to) or None, src="слово", own=True)
        except Exception:      # noqa: BLE001
            pass
        try:                                                # «сделаю тебе мотыгу»: its goal now or «потом» (goals.py)
            import goals
            kept = goals.promised(data, bot, text, _addressee(text, to) or None)
            if kept:
                print(kept)
        except Exception:      # noqa: BLE001
            pass
        try:                                                # to one not in the game: a letter — no answer to wait for
            away = _away_line(data, text, to, ch)
            if away:
                print(away)
        except Exception:      # noqa: BLE001
            pass
        return None

    if norm in warned:
        warned.pop(norm)                                    # warned, and it insists: it goes
        return let_go()
    why = None
    try:                                # the code's own word to the elder is not the resident's (e278: Забава's truer
        import occupation               # «кузня встала на фонаре» was held as a repeat of the code's line)
        by_code = [_norm(x) for x in occupation.code_told(data, bot) if x]
    except Exception:      # noqa: BLE001
        by_code = []
    for e in reversed(_recent_says(bot, now - REPEAT_WINDOW) + said):
        if by_code and any(c and c in _norm(e.get("text") or "") for c in by_code):
            continue
        same_to =not to or not (e.get("to") or e.get("re")) or (e.get("to") or e.get("re") or "").lower().startswith(to.lower()[:4])
        if place is not None or e.get('place') is not None:
            same_to = place is not None and str(e.get('place')) == place
        elif not same_to and who_key and ctl.name_skeleton(e.get("to") or e.get("re") or "") == who_key:
            same_to = True                  # «to=near ПлайерА, …» aloud and «player=PlayerA» privately: one addressee
        # The same news reworded within 3 minutes to the same one is a repeat too, by whichever way it goes (e70: the corner,
        # the private line and the letter, one text three ways)
        other = _event_channel(e)
        close = (now - float(e.get("t") or 0) < REWORDED_FOR and bool(who_key) and bool(ch) and bool(other) and other != ch
                 and not (place is not None or e.get('place') is not None))
        before = _norm(e.get("text") or "")
        if same_to and (difflib.SequenceMatcher(None, norm, before).ratio() >= (REWORDED if close else SIMILAR)
                        or (now - float(e.get("t") or 0) < SAME_NEWS_FOR and same_news(norm, before))):
            why = ("ты уже сказал это %s в %s: «%s». Не повторяй: скажи только новое (что изменилось с тех пор) или "
                   "промолчи. Если тебя спросили снова и ответ тот же — отправь ещё раз, тогда уйдёт."
                   % ((e.get("to") or e.get("re") or "вслух"), time.strftime("%H:%M", time.localtime(e.get("t", 0))),
                      (e.get("text") or "")[:120]))
            break
    if why is None:
        why = _stale(data, bot, text)
    if why is None:
        try:
            why = (_released_insist(data, bot, text, to) or _stopped_claim(data, bot, text) or _drawing_claim(data, bot, text) or _things(data, bot, text, to) or _echo_claim(data, bot, text, to) or _store_claim(data, bot, text)
                   or _seen_claim(data, bot, text) or _coal_claim(data, bot, text) or _pit_claim(data, bot, text) or _holds_claim(data, bot, text) or _handover_claim(data, bot, text)
                   or _not_stored(data, bot, text) or _not_dropped(data, bot, text)
                   or _fire_claim(data, bot, text) or _build_claim(data, bot, text) or _follow_claim(data, bot, text, to)
                   or _elder_promise(data, bot, text, to) or _ripe_claim(data, bot, text) or _all_busy_claim(data, bot, text)
                   or _ate_claim(data, bot, text) or _asks_where(data, bot, text) or _cant_takedown(text) or _cant_known(text)
                   or _promise_claim(data, bot, text, to)
                   or speechtruth.claim(data, bot, text, _addressee(text, to) or to))
            if why is None:
                # «готово», «всю руду раздробил», «больше нет» of a deed it took on: the bag and the events first
                # (deedcheck.py, 23.10; 22.10 12:54 Михаил «всю руду раздробил» with 3 rich ore in the bag)
                import deedcheck
                why = deedcheck.claim(data, bot, text, _addressee(text, to))
            if why is None:
                says = _recent_says(bot, time.time() - 3600)
                why = (_absent(data, bot, text, to, says) or _letters(data, bot, to, says) or _chatter(data, bot, to, says)
                       or _asked_again(data, bot, text, to, says))
        except Exception:      # noqa: BLE001  (a check that fails holds no words)
            why = None
    if why:
        warned[norm] = time.time()
        _save(memo_path, {"warned": warned, "said": said[-20:]})
        return "Не сказано (проверка слов): " + why
    return let_go()


def _save(path, obj):
    try:
        jsonio.write(path, obj, makedirs=False)
    except OSError:
        pass
