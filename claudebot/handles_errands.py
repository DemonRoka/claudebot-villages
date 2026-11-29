"""Поручения игрока и места бота (12.10, кузнец базы Михаил: игрок велел сковать и закалить кирки, а агент не нашёл
мастерскую, «запомнил» место некуда и только отвечал в чат).

  ковать                                   что поручено и как идёт
  ковать кирка 4 [закалка 4] [для Имя] [железо|бронза|медь]   N инструментов — делает код (errands.py)
  ковать снять N | ковать заново N
  место                                    мои места
  место <имя> [x,y,z] ['заметка']          запомнить (без точки — где стою сейчас)
  место <имя> убрать
"""
import math
import os
import re
import time

import handles
from handles import Fail, handle
import errands
import places

EXTRA_TOOLS = {'зубило': 'chisel-', 'фалькс': 'blade-falx-', 'ножницы': 'shears-',
               'ключ': 'wrench-', 'лом': 'crowbar-'}
# The words players and agents use for them (15.10 e143: the player «фальц», Михаил «серп-лезвие»), checked before the
# head-and-stick tools: «ножницы» starts with «нож» and went to the knife.
EXTRA_STEMS = [('зубил', 'зубило'), ('долот', 'зубило'), ('chisel', 'зубило'), ('фальк', 'фалькс'), ('фальц', 'фалькс'),
               ('фалх', 'фалькс'), ('falx', 'фалькс'), ('blade-falx', 'фалькс'), ('bladehead-falx', 'фалькс'),
               ('серп', 'фалькс'), ('ножниц', 'ножницы'), ('shears', 'ножницы'), ('ключ', 'ключ'), ('wrench', 'ключ'),
               ('лом', 'лом'), ('crowbar', 'лом')]


def extra_word(x):
    x = str(x or '').lower()
    return next((word for stem, word in EXTRA_STEMS if x.startswith(stem)), None)


# Players' words for things the game names otherwise (21.10 the player «мясницкий нож» — the game's «тесак», cleaver; the
# «нож» in it went to the knife).
BOOK_ALIASES = (('мясниц', 'тесак'),)
BOOK_SKIP = ('закал', 'прочност', 'эффект', 'мощност', 'предел', 'макс', 'шедевр')


def deed_busy(data, bot):
    """Its common deed still going (or done but not handed over), or its orders already waiting in the queue: a new one
    goes after them (mechanical_queue starts the next when the deed is over)."""
    import mechanical_queue
    import workplans
    p = workplans.read(data, bot)
    if p and (p.get('job') or p.get('phase') not in workplans.TERMINAL or
              (p.get('mechanical') and not p.get('mechanicalSettled'))):
        return True
    return any(r.get('bot') == bot and r.get('phase') in ('queued', 'review') for r in mechanical_queue.read(data)['items'])


def book_words(w):
    for stem, name in BOOK_ALIASES:
        if any(x.startswith(stem) for x in w):
            w = [name if x.startswith(stem) else x for x in w if not (x.startswith('нож') and not x.startswith('ножниц'))]
    return w


def book_item(data, w, who, metal):
    """Anything else the game's recipes make, by its Russian name or code (21.10: «чего он не динамически
    определяется со всех доступных рецептов» — Михаил found no «тесак» in the lists above and ordered a knife, then a
    falx): the finished thing, not its part (the cleaver, not its blade), of the metal named, else iron."""
    import recipebook
    name = [x for i, x in enumerate(w) if not x.isdigit() and not x.startswith(BOOK_SKIP) and x not in ('на', 'до', 'для')
            and not (i and w[i - 1] == 'для') and x != str(who or '').lower().replace('ё', 'е') and not errands.metal_word(x)]
    if not name:
        raise Fail("что сделать? кирка, мотыга, лопата, топор, молот, пила, коса, нож, щуп — или любая вещь из рецептов игры "
                   "по-русски (тесак, фалькс, зубило…)")
    book = recipebook.load(data)
    found = [c for c in book.matches(' '.join(name)) if c in book.outputs]
    if not found:
        raise Fail("«%s» нет в рецептах игры; поищи название: рецепт %s" % (' '.join(name), ' '.join(name)))
    want = metal or 'iron'
    same = [c for c in found if c.endswith('-' + want)]
    found = same or [c for c in found if not any(c.endswith('-' + m) for m in errands.METALS)] or found
    parts = {o for c in found for rec in book.outputs.get(c, []) for q in rec['needs'] for o in q['options']}
    found = [c for c in found if c not in parts] or found
    if len(found) > 1:
        raise Fail(book.choices(found) + "\n(ковать <точное название или код> [N] [закалка N])")
    return found[0]


def heat_mode(words, kv):
    value = str(kv.get('режим') or kv.get('mode') or '').lower()
    if value in ('power', 'efficiency', 'эффективность') or any(x.startswith(('эффект', 'мощност')) for x in words):
        return 'power'
    if value in ('durability', 'прочность') or any(x.startswith('прочност') for x in words):
        return 'durability'
    if value:
        raise Fail('Режим закалки: на прочность (mode=durability) или на эффективность (mode=power).')
    return None

BRICKS = ("огнеупорный кирпич (refractorybrick-raw-tier1) — в сетке 2 огнеупорной глины + дроблёный кварц + дроблёный "
          "боксит (crushed-quartz, crushed-bauxite); дробят их только на дробилке (pulverizer) с механической силой, "
          "обжигают потом. Посмотри, есть ли дроблёное: python bot.py whereis crushed-; нет — скажи игроку, чего не хватает")


def _me():
    e = handles.me()
    return int(e["id"]), e.get("name") or str(e["id"])


def _state(bot):
    import ctl
    return ctl.read_json(ctl.bot_path("state", bot)) or {}


def _routine_kind(bot, board):
    """Which routine the panel runs for it: errands go only with IdleRoutine (no village, no yard, no courier work)."""
    import village
    if village.place_of(board, bot) is not None:
        return "village"
    try:
        import farmyard
        if farmyard.profile(handles.data(), bot, board):
            return "yard"
        import courier
        if courier.profile(handles.data(), bot, board):
            return "courier"
    except Exception:      # noqa: BLE001
        pass
    return "idle"


def _stock(rx, area):
    """[(code, n, pos)] of the stores in the area whose codes match rx."""
    try:
        import stocks
        r = re.compile(rx)
        return [(h["code"], int(h.get("n") or 0), h.get("pos")) for h in stocks.holdings(handles.data())
                if h.get("kind") == "store" and h.get("area") == area and r.search(h.get("code") or "") and h.get("pos")]
    except Exception:      # noqa: BLE001
        return []


def _precheck(word, n, metal, quench, area, mode='durability'):
    """What there is for it now, in words (the agent tells the player from this)."""
    tool, head, forgeable, forms = errands.TOOLS[word]
    metals = [metal] if metal else list(errands.METALS)
    alt = "|".join(metals)
    heads = _stock(r"^%s(%s)$" % (re.escape(head), alt), area)
    ingots = _stock(r"^ingot-(%s)$" % alt, area)
    out = []
    have = sum(k for _, k, _ in heads)
    if heads:
        by = {}
        for code, k, pos in heads:
            by.setdefault(code, [0, pos])[0] += k
        out.append("головки: " + ", ".join("%s ×%d (%s)" % (c, v[0], " ".join(str(x) for x in v[1][:3])) for c, v in by.items()))
    if have < n:
        if ingots and forgeable:
            out.append("на остальные — ковка из слитков (%s)" % ", ".join(sorted({c for c, _, _ in ingots})))
        else:
            out.append("на %d — нет ни головок, ни слитков: сделаю сколько выйдет" % (n - have) if have
                       else "ни головок, ни слитков на складах не знаю — если код их не найдёт, пока не из чего")
    if quench:
        ferrous = [c for c, _, _ in heads + ingots if c.rsplit("-", 1)[-1] in errands.FERROUS]
        if not ferrous:
            out.append("закалка: игра закаляет только железо и сталь (у меди и бронзы закалка ничего не даёт) — эти будут без неё")
        else:
            out.append("закалка %s %s — %s, после каждой отпуск; следующая — только пока её риск раскола ниже %d%%" % (
                'на эффективность' if mode == 'power' else 'на прочность',
                "×%d" % quench,
                'без глины' if mode == 'power' else 'с огнеупорной глиной', errands.MAX_RISK))
    if not _stock(r"^stick$", area):
        out.append("палок на складах не знаю — не найду, наломаю с деревьев")
    return "; ".join(out)


@handle("ковать", "<кирка|мотыга|лопата|топор|молот|пила|коса|нож|щуп|любая вещь из рецептов игры: тесак, фалькс, зубило…> [N] [закалка N] [на прочность|на эффективность] [для Имя] [металл] | закалка N|до предела [номер] | снять N | заново N",
        "сделать игроку инструменты по его просьбе — работу ведёт код: найдёт мастерскую, головки, палки, металл; без слов — что поручено",
        who="all", aliases=("скуй", "сковать", "smithtools"),
        help="""Игрок просит сковать или собрать инструменты — не обещай «начну потом», а поручи это коду одной командой:
  ковать кирка 4 закалка 4 для <ник>
  ковать топор 4 железо закалка 4 на прочность
  ковать зубило 1 железо закалка 1 на прочность
  ковать фалькс 1 железо закалка 1 на эффективность
Эффективность (mode=power) — закалка без глины: игровой бонус урона и скорости добычи, где вещь их использует.
Прочность (mode=durability, по умолчанию) — с глиной. После каждого прохода идёт отпуск.
Зубило, ножницы, ключ и лом закаляются целиком. Фалькс — сначала его клинок, потом сборка на рукоять.
Любую другую вещь называй, как в игре, — команда найдёт её в рецептах игры (тесак, он же мясницкий нож; железный тесак;
cleaver-iron); несколько похожих — покажет варианты.
Эти заказы ведёт общий механический исполнитель; управление ими в НПС → Деревня → Крафт, агенты ему не нужны.
Код сам найдёт мастерскую (наковальню и горн; запишет место «кузня»), возьмёт головки со складов (нет — выкует из слитков
на наковальне), у железа и стали закалит головку на прочность с отпусками и только потом насадит её на палку (палки наломает
сам), отдаст игроку (если он рядом) или положит в сундук, откуда брал головки, — и скажет тебе «[поручение] готово» или
чего не хватает. Порядок для каждой головки: ковка → закалка и отпуск (сколько велено) → насадка на палку.
Закаливают головку (навершие) до насадки, а не готовый инструмент: просят закалённые топоры, лопаты, кирки — это
«ковать топор N закалка K», а не smith + craft и не «дело цель» (так головки остаются без закалки).
Сколько закаливать: сколько попросил игрок, а не сказал — решаешь ты, кузнец, по своему характеру и запасам (слитки,
огнеупорная глина): простая работа — 1–2, добрый инструмент — 3–4, шедевр — «закалка до предела»: закалка за закалкой,
пока риск раскола следующей (после отпуска) ниже 15 %. Каждая закалка — шанс раскола (головка пропадает, код выкует новую
из следующего слитка): при малых запасах не рискуй.
  ковать              что поручено и что сейчас делается
  ковать закалка 3 6           сменить число закалок у поручения №6 (до предела — «ковать закалка до предела 6»)
  ковать снять 1      не нужно больше
  ковать заново 1     попробовать снова (принесли металл, палки)
Металл можно назвать: железо, сталь, бронза, медь. Медь и бронзу игра не закаляет — так и скажи игроку.""")
def h_smith(words, kv):
    import village
    bot, name = _me()
    data = handles.data()
    board = village.load(data)
    w = book_words([str(x).lower().replace("ё", "е") for x in words])
    mode = heat_mode(w, kv)
    if not w and not kv:
        import workplans
        p = workplans.read(data, bot)
        if p.get('mechanical') and p.get('phase') not in workplans.TERMINAL:
            return workplans.brief(data, bot) + '; управление — НПС → Деревня → Крафт'
        ones = errands._read(data, bot)["list"][-6:] + [dict(e, id="?") for e in errands.open_ones(data, bot) if e.get("id") == "?"]
        if not ones:
            return "поручений нет. Поручить: ковать кирка 4 [закалка 4] [для Имя]"
        return "; ".join(errands.describe(e) for e in ones)
    if w and w[0] in ("снять", "отменить", "drop") or w and w[0].startswith(("заново", "снова", "again")):
        if len(w) < 2 or not w[1].isdigit():
            raise Fail("какое? ковать %s <номер> (номера — ковать)" % w[0])
        eid = int(w[1])
        if not any(e.get("id") == eid for e in errands._read(data, bot)["list"]):
            raise Fail("поручения №%d нет (ковать — список)" % eid)
        errands.request(data, bot, {"op": "drop" if w[0] in ("снять", "отменить", "drop") else "again", "id": eid})
        return "поручение №%d %s" % (eid, "снято" if w[0] in ("снять", "отменить", "drop") else "снова в работе")
    if any(x.startswith(("кирпич", "огнеупор", "brick")) for x in w):
        raise Fail(BRICKS)
    upto = any(x.startswith(("предел", "макс", "шедевр", "max")) for x in w) or str(kv.get("закалка", "")).startswith(("пред", "макс"))
    word = next((extra_word(x) for x in w + [kv.get('what')] if extra_word(x)), None)
    if not word:
        word = next((errands.tool_word(x) for x in w if errands.tool_word(x)), None) or errands.tool_word(kv.get("what"))
    if not word and w and w[0].startswith("закал"):
        # How many quenches, decided again for a running errand: the player's word or the smith's own (15.10).
        nums = [int(x) for x in w[1:] if x.isdigit()]
        q = errands.UPTO if upto else (nums.pop(0) if nums else None)
        if q is None:
            raise Fail("сколько? ковать закалка 3 [номер] или ковать закалка до предела [номер]")
        ones = [e for e in errands.open_ones(data, bot) if e.get("id") != "?"]
        e = next((x for x in ones if nums and x.get("id") == nums[0]), None) if nums else (ones[0] if len(ones) == 1 else None)
        if e is None:
            raise Fail("какое поручение? ковать закалка %s <номер> (номера — ковать)" % ("до предела" if upto else q))
        if not 0 <= q <= 1000:
            raise Fail('Число циклов — целое от 0 до 1000.')
        rec = {"op": "set", "id": e["id"], "quench": q, "upto": upto}
        if mode:
            rec['heatMode'] = mode
        errands.request(data, bot, rec)
        return "поручение №%s: закалка %s — %s" % (
            e["id"], "до предела (пока риск раскола следующей ниже %d%%)" % errands.MAX_RISK if upto else "×%d" % q,
            "уже сделанные головки не перекаливаются; та, что в работе, идёт дальше по новому числу")
    kind = _routine_kind(bot, board)
    if word and kind != "idle" and word not in EXTRA_TOOLS:
        raise Fail({"village": "ты живёшь в деревне: кузнечные заказы там — ниточка forge, инструменты — распорядок мастера",
                    "yard": "тебя ведёт распорядок двора — поручения ковать не для тебя",
                    "courier": "у тебя работа связного (поручение тоннель или рейс) — сначала поручение снять"}[kind])
    nums = [int(x) for x in w if x.isdigit()]
    quench = int(kv.get("закалка", kv.get("quench", 0)) or 0)
    if not quench:
        for i, x in enumerate(w):
            if x.startswith("закал") and i + 1 < len(w) and w[i + 1].isdigit():
                quench = int(w[i + 1])
                if quench in nums:
                    nums.remove(quench)
            elif x.startswith("закал"):
                quench = quench or 1
    n = max(1, min(errands.MAX_N, int(kv.get("n", nums[0] if nums else 1))))
    if not 0 <= quench <= 1000:
        raise Fail('Число циклов — целое от 0 до 1000.')
    quench = errands.UPTO if upto else quench
    who = kv.get("для") or kv.get("for")
    if not who:
        for i, x in enumerate(w):
            if x == "для" and i + 1 < len(words):
                who = str(words[i + 1])
    metal = errands.metal_word(kv.get("металл") or kv.get("metal")) or next((errands.metal_word(x) for x in w if errands.metal_word(x)), None)
    # Not one of the head-and-stick tools above: the game's recipes say what it is, the common executor makes it.
    item = (EXTRA_TOOLS[word] + (metal or 'iron')) if word in EXTRA_TOOLS else None if word else book_item(data, w, who, metal)
    if item:
        import mechanical_orders
        players = mechanical_orders.known_players(data, _state(bot).get('players') or [])
        recipient = ''
        if who:
            recipient = next((p['key'] for p in mechanical_orders.recipients(data, players)
                              if p['name'].casefold() == str(who).casefold()), None)
            if not recipient:
                raise Fail('Получатель «%s» не найден: нет такого жителя или игрока сервера; выбери его в НПС → Деревня → '
                           'Крафт.' % who)
        if upto:
            raise Fail('Для механического заказа укажи число циклов: явный заказ выполняется независимо от рекомендации по риску.')
        args = dict(bot=bot, item=item, n=n, recipient=recipient, heat=(mode or 'durability') if quench else 'none',
                    cycles=quench or 1)
        heat = ('закалка на эффективность' if mode == 'power' else 'закалка на прочность') if quench else 'без закалки'
        try:
            if deed_busy(data, bot):
                # Another deed going on: after it, in the common queue, as the panel's «Крафт» puts it (21.10:
                # the cleaver after the falx — «Уже есть дело», and the order was lost).
                import mechanical_queue
                row = mechanical_queue.add(data, args, players)
                return 'Принято в очередь после текущего дела: %s; %s. Начнётся само, когда текущее дело закончится. ' \
                       'Управление: НПС → Деревня → Крафт.' % (row['spec']['name'], heat)
            p = mechanical_orders.create(data, args, players)
        except ValueError as ex:        # no quench for it, a broken queue: said in words
            raise Fail('%s: %s' % (item, ex))
        return 'Принято: %s; %s. Код выполнит работу без агента. Управление: НПС → Деревня → Крафт.' % (p['name'], heat)
    for e in errands.open_ones(data, bot):
        if e.get("word") == word:
            raise Fail("уже поручено: %s. Снять — ковать снять %s" % (errands.describe(e), e.get("id")))
    m = (board.get("members") or {}).get(str(bot)) or {}
    area = ("village-%s" % m["village"]) if m.get("village") is not None else "base"
    rec = {"op": "add", "kind": "tools", "word": word, "n": n, "quench": quench, "for": str(who or ""), "t": round(time.time())}
    if mode:
        rec['heatMode'] = mode
    if upto:
        rec["upto"] = True
    if metal:
        rec["metal"] = metal
    errands.request(data, bot, rec)
    forms = errands.TOOLS[word][3]
    import storeknow                # (the words of what there is: by what it knows — the code's smith finds the rest)
    with storeknow.words(data, bot):
        pre = _precheck(word, n, metal, quench, area, mode or 'durability')
        pre += storeknow.note(data)
    # Which metal, said with the acceptance: the agent wrote no metal for «железные лопаты» (18.10 e245) and never heard
    # that the code would take whatever ingot lay at hand.
    what = ("из %s" % errands.METAL_RU.get(metal, metal)) if metal else \
        "металл не назван — с закалкой это железо или сталь" if quench else \
        "металл не назван — возьму, какой есть (железо раньше бронзы); нужен определённый — «ковать снять» и снова с металлом"
    return "принято: %d %s%s%s (%s) — код возьмётся через несколько секунд. %s" % (
        n, errands.plural(n, forms), " для " + who if who else "",
        ", закалка до предела" if upto else ", закалка ×%d" % quench if quench else "", what, pre)


@handle("место", "[<имя> [x,y,z] ['заметка'] | <имя> убрать]",
        "мои места: запомнить место (где стою или x,y,z), которое показал игрок; без слов — список; потом go <имя>",
        aliases=("места", "place-name", "запомнить"),
        help="""Игрок показал место (мастерская, яма для обжига, сундук с рудой) — запомни его, а не пиши «запомнил»:
  место яма                         где я стою сейчас
  место яма 511800,107,511726 'яма для обжига под мастерской'
  место яма убрать
  место                             список (он и так виден в начале каждого хода)
Дойти потом: python bot.py go яма.""")
def h_place(words, kv):
    bot, _ = _me()
    data = handles.data()
    if not words and not kv:
        ln = places.line(data, bot)
        return ln or "мест не записано. Запомнить: место <имя> (где стою) или место <имя> x,y,z"
    name = str(words[0]) if words else str(kv.get("name") or "")
    rest = [str(x) for x in words[1:]]
    if rest and rest[0].lower() in ("убрать", "забыть", "удалить", "-", "drop"):
        return ("место «%s» забыто" % name) if places.drop(data, bot, name) else ("места «%s» и не было" % name)
    pos = None
    at = kv.get("at") or kv.get("pos")
    for x in ([at] if at else []) + rest:
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)[ ,]+(-?\d+(?:\.\d+)?)[ ,]+(-?\d+(?:\.\d+)?)\s*", str(x))
        if m:
            pos = [math.floor(float(v)) for v in m.groups()]
            if str(x) in rest:
                rest.remove(str(x))
            break
    if pos is None:
        b = (_state(bot).get("bot") or {})
        p = b.get("pos")
        if not p:
            raise Fail("не знаю, где я (тела нет в мире): место <имя> x,y,z")
        pos = [math.floor(float(v)) for v in p[:3]]
    if not re.search(r"[A-Za-zА-Яа-яЁё]", name):
        raise Fail("имя места — словом: место кузня, место яма")
    note = " ".join(rest).strip(" '\"")
    rec = places.put(data, bot, name, pos, note)
    return "запомнил: %s — %s%s. Дойти: go %s" % (places.key(name), " ".join(str(v) for v in rec["pos"]),
                                                  " (%s)" % note if note else "", places.key(name))


@handle("маршрут", "[запись <имя> [слова=a,b] [за Имя] | стоп | отмена | <имя> [удалить | слова a,b | обратно]]",
        "маршруты: записать дорогу (иду сам или за игроком), посмотреть, поправить; идти по нему — go <имя>",
        aliases=("маршруты", "route", "routes", "путь"),
        help="""Дорога, которую поиск пути не находит сам (ступени в погреб, проход к порталу, лаз в шахту), — маршрутом:
  маршрут                                  маршруты, что идут рядом отсюда (и в начале хода — строка «Маршруты отсюда»)
  маршрут запись погреб слова=погреб,подвал   начать запись: дальше иди сам (go, goto) или за игроком (follow)
  маршрут запись погреб за <ник>          записывать путь игрока: он идёт, ты следом
  маршрут стоп                             сохранить (то же имя заменяет старый: изменилась дорога — перезапиши)
  маршрут отмена                           бросить запись
  маршрут погреб                           что это за маршрут
  маршрут погреб слова погреб,подвал       слова, по которым его зовут
  маршрут погреб обратно                   сделать обратный путь («погреб обратно»)
  маршрут погреб удалить
Идти: go погреб — с ближайшей к тебе точки маршрута, не обязательно с первой. Не дошёл по маршруту — перезапиши его.
Портал по дороге запись видит сама: маршрут кончается на нём.""")
def h_route(words, kv):
    import routes
    bot, name = _me()
    data = handles.data()
    w = [str(x) for x in words]
    low = [x.lower().replace("ё", "е") for x in w]
    st = _state(bot)
    here = (st.get("bot") or {}).get("pos")
    if not w:
        rec = routes.recording(data, bot)
        line = routes.near_line(data, here, limit=12)
        head = ("идёт запись «%s» (%d точек) — маршрут стоп. " % (rec["name"], len(rec.get("points") or []))) if rec else ""
        all_n = len(routes.load(data))
        return head + (line or "рядом маршрутов нет") + " Всего маршрутов: %d." % all_n
    if low[0] in ("стоп", "stop", "сохранить", "конец"):
        return routes.stop(data, bot, by=name)
    if low[0] in ("отмена", "cancel", "бросить"):
        return "запись брошена" if routes.cancel(data, bot) else "запись и не шла"
    if low[0] in ("запись", "записать", "record", "заново"):
        if len(w) < 2:
            raise Fail("какое имя? маршрут запись <имя> [слова=a,b] [за Имя]")
        rest = w[1:]
        who = kv.get("за") or kv.get("who")
        if "за" in [x.lower() for x in rest]:
            i = [x.lower() for x in rest].index("за")
            if i + 1 < len(rest):
                who = rest[i + 1]
            rest = rest[:i]
        rname = " ".join(rest).strip(" '\"")
        if not rname:
            raise Fail("какое имя? маршрут запись <имя>")
        words_kv = kv.get("слова") or kv.get("words") or ""
        if isinstance(words_kv, list):
            words_kv = ",".join(str(x) for x in words_kv)
        rwords = [x.strip().lower() for x in str(words_kv).split(",") if x.strip()] or [rname.split()[0].lower()]
        if not here and not who:
            raise Fail("не знаю, где я (тела нет в мире)")
        routes.start(data, bot, rname, rwords, who=str(who) if who else None)
        return ("пишу маршрут «%s»%s: иди %s — каждую секунду беру место, на ступенях каждую точку. Дошёл — маршрут стоп."
                % (rname, " (слова: %s)" % ", ".join(rwords),
                   "за %s (follow player=%s), он ведёт" % (who, who) if who else "сам (go, goto, follow)"))
    # A route by its name: show, edit, delete, reverse.
    all_routes = routes.load(data)
    key = " ".join(w)
    for cut in range(len(w), 0, -1):
        cand = " ".join(w[:cut])
        r = next((x for x in all_routes if routes.matches(x, cand)), None)
        if r:
            key, op = cand, low[cut:]
            break
    else:
        raise Fail("маршрута «%s» нет. Список — маршрут; записать — маршрут запись <имя>" % key)
    if not op:
        return routes.describe(r, here) + "; от %s до %s" % (" ".join(map(str, r.get("from") or (r.get("path") or [["?"]])[0])),
                                                             " ".join(map(str, r.get("to") or [])))
    if op[0] in ("удалить", "delete", "убрать"):
        routes.save(data, [x for x in all_routes if x is not r])
        return "маршрут «%s» удалён" % r["name"]
    if op[0] in ("слова", "words"):
        new = [x.strip().lower() for x in " ".join(w[len(key.split()) + 1:]).replace(" ", ",").split(",") if x.strip()]
        if not new:
            raise Fail("какие слова? маршрут %s слова погреб,подвал" % r["name"])
        r["words"] = new
        routes.save(data, all_routes)
        return "маршрут «%s»: слова %s" % (r["name"], ", ".join(new))
    if op[0] in ("обратно", "назад", "back"):
        path = [list(p) for p in r.get("path") or []]
        if not path:
            raise Fail("у «%s» нет точек — обратный путь не из чего" % r["name"])
        start_pt = r.get("from")
        # The way back: the same points the other way, then the route's start (a block's middle).
        back_path = list(reversed(path[:-1])) + ([[start_pt[0] + 0.5, start_pt[1], start_pt[2] + 0.5]] if start_pt else [])
        if not back_path:
            raise Fail("у «%s» одна точка — обратный путь не из чего" % r["name"])
        back = {"name": r["name"] + " обратно", "words": [x + "-обратно" for x in r.get("words") or []] or ["обратно"],
                "from": [math.floor(v) for v in path[-1]], "to": [math.floor(v) for v in back_path[-1]],
                "path": back_path, "by": name, "t": round(time.time()), "uses": 0, "fails": 0}
        all_routes = [x for x in all_routes if x.get("name") != back["name"]] + [back]
        routes.save(data, all_routes)
        return "сделан обратный путь «%s» (%d точек); идти — go %s" % (back["name"], len(back["path"]), back["words"][0])
    raise Fail("что сделать с «%s»? удалить, слова a,b, обратно — или маршрут запись %s заново" % (r["name"], r["name"]))
