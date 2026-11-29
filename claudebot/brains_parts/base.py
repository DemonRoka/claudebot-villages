"""Part of brains.py (stage Д4, 28.11): settings and timings, the agent's limits, processes, accounts.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


def _read_cache():
    """stocks.read_cache() — a poll's snapshot of the stores and bags; a no-op if stocks cannot be loaded."""
    try:
        import stocks
        return stocks.read_cache()
    except Exception:      # noqa: BLE001
        import contextlib
        return contextlib.nullcontext()


def minds_on(data):
    return mind is not None and mind.enabled(data)

DEFAULT_MODEL = "haiku"
TURN_TIMEOUT = 420          # seconds for one turn of the agent
MAX_AGENT_STEPS = 8         # tool calls and answers within one turn: a turn is a decision, the work is the mod's
# Dollars (API prices) a turn may spend at most, the CLI stops it beyond; None — no cap (21.10: the 0.15 of
# Haiku stopped every first Sonnet turn at its first step, ~0.16 for the instructions' cache, with nothing said).
TURN_BUDGET = None
EVENT_CHARS = 300           # an event line in the prompt is cut to this
CHAT_CHARS = 1600           # but not what was said to the bot: a chat line keeps its words (12.10 the place chat's
                            # label took 250 of the 300, and three residents said the player's lines came cut off)
# Each agent's own memory (12.10: «каждый бот запоминал свои действия, историю, время от времени забывал самые
# старые данные и пережимал контент», длинная память до 100k на Haiku): its session goes on from turn to turn (claude -p
# --resume), so it sees what it did, what came of it and what was said. When the session nears memoryTokens (brains-config.json,
# default 100k; Haiku's price is five times over 100k), the agent itself rewrites its memory short (memory.md: the oldest goes,
# the lessons, places, people and the last hours stay) and the next turn starts a new session from it plus its last commands
# (actions.jsonl, what bot.py printed to it). A section of the turn's prompt the session has already seen unchanged is not sent again.
MEMORY_TOKENS = 100000
MEMORY_SQUEEZE_AT = 0.75    # of memoryTokens: squeeze after the turn that reached it
MEMORY_WORDS = 700          # the squeezed memory, at most
MEMORY_ACTIONS = 15         # its last commands carried into the new session as they were
ORDER_ID_RX = re.compile(r"(?:\bsent |\(итог придёт событием )(a\d{6,})\b")
MEMORY_JOURNAL = 80         # its last commands a squeeze reads when the session itself is out of reach (another profile)
MEMORY_ON_TEXT = ("Ты помнишь свои прошлые ходы: что видел, что приказал и чем это кончилось — всё это выше, в твоей памяти. "
                  "Опирайся на неё: не повторяй то, что уже не вышло, доводи начатое, помни, что обещал. Память не бесконечна: "
                  "когда она переполнится, тебя попросят сжать её — давнее уйдёт, главное останется. В начале хода не повторяется "
                  "то, что не изменилось с прошлого хода. Дневник и список дел всё равно веди: их видят соседи и админ.")
MEMORY_OFF_TEXT = "Ходы не помнят друг друга: помнят дневник и список дел."
MEMORY_SQUEEZE = ("[память] Твоя память почти заполнена. Сейчас она будет сжата: следующий ход начнётся с того, что ты напишешь "
                  "сейчас, а всё остальное забудется. Не вызывай команд — сразу напиши свою память заново, не больше %d слов, "
                  "по разделам:\n"
                  "1. Люди: игроки и соседи — кто что просил, что я обещал и не сделал, кто как ко мне относится "
                  "и что изменилось после разговоров (извинения, прощение, обещания — к кому стал(а) теплее или холоднее).\n"
                  "2. Уроки: что получается и как именно (какой командой), что НЕ получается и почему (ошибки, места, где застревал), "
                  "чего не делать.\n"
                  "3. Места и вещи: где что лежит и стоит (координаты), мои инструменты и запасы; что лежит на складах — "
                  "с часом, когда видел («рожь 13 в кувшине погреба, заглядывал 20:30»): это память, с тех пор могли взять или положить.\n"
                  "4. Последние часы: что делал по порядку и чем кончилось; что начато и не закончено.\n"
                  "Самое давнее и неважное выбрось. Пиши только то, что видел в итогах команд и событиях, без догадок. "
                  "Ответ — только этот текст.") % MEMORY_WORDS
# The engineers fixed what a lesson says fails (fixlog.py, 23.10: «не осилил» — повод вернуться позже, а не
# вечный запрет): the squeeze rewrites such a lesson by what came of it.
MEMORY_FIXED = ("Эти уроки перепиши по пометкам: вышло после починки — в «Получается»; снова не вышло — оставь в «Не "
                "получается» с новой датой и что ответило; ещё не пробовал — оставь, дописав «починено <дата>, попробовать».")
MEMORY_FIXED_SOUL = "Помни это, когда будешь писать о том, что у тебя не выходило: что поправили — можно пробовать снова."
DEBOUNCE = 1.5              # wait a moment after a trigger: a player often writes two lines
# The heads poll in lanes (Runner._lane) from this many residents on: a lane per village (a village never split, its
# residents polled one at a time — its board, its claims, its stores as before), up to POLL_LANES lanes side by side. 24.11
# the 100-resident test: one loop polled all 100 one by one, a pass ~3 min, a word to a resident waited 1.5–3 min for its
# turn, ~3 turns an hour each against 40 allowed. A poll is mostly file opens (~280 a poll; io.open frees the GIL), so
# lanes side by side do go faster. Below the mark — the one loop as ever. brains-config.json "pollLanes": 1 — the one loop
# always; N — N lanes at most.
POLL_LANES_FROM = 30
POLL_LANES = 12
# The turns going on at once (each a claude.exe ~240 MB, 24.11) are bounded: brains-config.json "maxTurns" (default
# MAX_TURNS), and a new turn waits while the PC's free memory is under "turnReserveMB" + TURN_MB (one turn always goes).
MAX_TURNS = 40
TURN_MB = 240
TURN_RESERVE_MB = 2500
HOURLY_LIMIT = 40           # turns per bot per hour; beyond that the bot only does what the mod does by itself
# … by its model (23.10, лаборатория «к железу»: Haiku villagers spent 40 turns in 40 minutes and stood 20 at «limit»;
# Haiku is cheap). brains-config.json "hourlyTurns": {"haiku": 100, "sonnet": 40, "default": 40} over these, and a bot's
# own "hourlyTurns" in brains.json over both (hourly_limit).
HOURLY_BY_MODEL = {"haiku": 300}  # 11.11: «расширить лимит хайку в 3 раза» (было 100; староста-тест упирался)
ELDER_HOLD = 15 * 60        # after the elder's word this long, the resident's orders go before the routine's deed (11.11)
ELDER_SILENT, ELDER_SILENT_MAX = 120, 1500     # s: the head has not answered its question this long → «староста молчит» (once); older asks are forgotten
ELDER_WAITS_EVERY = 300     # s: how often the clock looks for a wait on the elder that no longer holds (memrules.py)
ELDER_THREAD = 120          # s: the elder's unnamed line this soon after one naming a resident goes on that talk (11.11)
ELDER_QUIET = 40            # s: a long word of the elder (elderplan.py) is read when they have been silent this long
ELDER_BURST_GAP = 90        # s: the elder's next line this soon after the last one is the same word
ELDER_BURST_MAX = 240       # s: the longest the resident waits for the elder to finish a word
ELDER_EARSHOT = 50         # m: the elder's unnamed line is for every resident of their village this near (Manager.HearRange)
# A line for many: plural imperatives («собирайте», «идите», «добудьте») — the village's even while the elder looks at one.
ELDER_MANY = re.compile(r"[а-я]{2,}(?:йте|ите|ьте)\b")
# The mod's words for everyone (Manager.AllBotsWords) besides «все», which is also «всё».
ELDER_ALL_WORDS = {"всем", "боты", "ботам", "деревенские", "деревенским", "жители", "жителям", "селяне", "селянам",
                   "соседи", "соседям", "ребята", "народ",
                   "слушайте", "послушайте", "внимание"}     # (Manager.FirstAllWords; «слушайте все, …»)
BOT_TALK_LIMIT = (4, 600)   # turns woken by other bots: at most 4 per 10 minutes (no endless bot chatter)
# Under the work layer (worklayer.py, the chief engineer 17.11): a neighbour's line wakes only when it asks or opens a talk
BOT_TALK_NEW = 600
WITNESS_HIT_GAP = 60        # a seen attack wakes a soul at once at most once a minute for a victim and striker (Witness.cs)
NOTICE_GAP_WORK = 300      # … and a notice (but a person arriving, a fire, a thing ready) at most once in 5 minutes
NOTICE_DANGER = re.compile(r"wolf|bear|hyena|drifter|locust|bell|shiver|bowtorn|eidolon|erel|boar|sawtooth|gazelle-.*male|"
                           r"moose-.*male|elk-.*male|deer-.*male", re.I)    # … and only a beast that may attack
WILDFIRE = re.compile(r"^fire(?:$|-)")   # the block «fire» itself (Eyes.cs group "fire"): not a kiln, a hearth, a forge lit
NOTICE_CLOSE = 12           # m: a beast that may attack this near is news each time (not once in playermode.NOTICE_KIND)
BOT_ASKS = re.compile(r"\b(?:дай|дашь|отдай|принеси|помоги|поможешь|сходи|сделай|сделаешь|можешь|сможешь|подскажи|скажи|"
                      r"покажи|нужн[аоы]? (?:ли|тебе)|давай|пойдём|пойдем|иди|приходи|подойди|верни|возьми)\b", re.I)
# Under the work layer the routine's reports of a deed done are news for the next turn, not a turn of their own
ROUTINE_NEWS = re.compile(r"^\[дело\] Дело «[^»]*»: выполнено|^\[маршрут\]|выполнено и проверено")
LOOP_WINDOW, LOOP_FAILS = 600, 3   # the agent's own order failing this many times in this long: not woken for it again
LOOP_REST = 120             # … at once: such a failure wakes it this much later, if nothing woke it meanwhile (e446)
PAY_WAKE = 60               # s: rusty gears a player hands over (a price list's pay) wake the agent at most this often
NEWS_COOLDOWN = 1200        # "hungry" wakes the agent at most once per 20 minutes
# Where its reading of the events stands, with what waits in its buffer (brain/events-at.json): a service or panel started
# within RESUME_WITHIN of the last mark takes up what came meanwhile instead of starting at the end of the file (e382).
EVENTS_MARK, RESUME_WITHIN = "events-at.json", 900
QUERIES = {"find", "finds", "stock", "inspect", "animals", "traps", "survey", "scan", "traders"}   # the mod's questions: answers only
# A player's open errand (todo «for» him) while the body of a bot with no routine work idles: the agent reminded after
# this long without a turn, at most once in NUDGE_EVERY, NUDGE_MAX times an errand (12.10 Михаил said «начну следующим
# ходом» and stood by the fire for half an hour: nothing woke him again).
NUDGE_AFTER, NUDGE_EVERY, NUDGE_MAX, NUDGE_AGE = 240, 900, 3, 6 * 3600
# An errand that wants the player there — a thing handed to him, «когда он в игре»: not nudged while he is out of the game
# (22.10 19:14 e459: Клод woken to «Отдать игроку 3 льняных мешка, когда он в игре», the give failed «no such player»
# as at 19:10); when he comes, nudged however old it is.
PRESENT_DEED = re.compile(r"когда\s+(?:он\s+|она\s+)?(?:будет\s+)?(?:в\s+игре|зайд|прид|появ|войд|онлайн)|\b(?:отда|переда|вруч)",
                          re.IGNORECASE)
MAYBE_WAIT = 15             # a line without a name: each bot after the first waits this much more (an answer takes ~10 s)

# The day of a villager: the agent wakes at these game hours to plan, check and wind up its work, and after a long
# time with nothing to do. claudebots/brains-config.json may change it: {"clock": true, "idleMinutes": 20, "onlyWithPlayers": true}.
# (12.11: the time and the tools, not an order of the day — the agent decides)
CLOCK_MARKS = [(6, "утро, начало игрового дня. План дня — plan; дела — приказами телу"),
               (18, "вечер, скоро темно. Сложить вещи — storeall, итог дня — note, домой — gohome")]
# … while rest is off (mind.NEEDS_OFF, 12.11; 17.11: the night is for work, as the day): no dark and no going home.
CLOCK_MARKS_NO_REST = CLOCK_MARKS[:1] + [(18, "вечер. Сложить вещи — storeall, итог дня — note")]


def clock_marks():
    """The agent's (not a villager's) game hours to wake at: CLOCK_MARKS, or CLOCK_MARKS_NO_REST while rest is off."""
    try:
        import mind
        return CLOCK_MARKS_NO_REST if mind.need_off(None, "rest") else CLOCK_MARKS
    except Exception:      # noqa: BLE001
        return CLOCK_MARKS


DEFAULT_CONFIG = {"clock": True, "idleMinutes": 30, "onlyWithPlayers": True, "villageDay": True,
                  "memory": True, "memoryTokens": MEMORY_TOKENS}
# A villager's day (its work is the routine's): the agent wakes to think as a person — at morning what it wants of the day
# beyond the routine (an order of wares, a building, a trip, a word with a neighbour or a player), at evening to wind up
# (11.10: «сверхинициативные», «не болванчики»). Cheap: two short turns a game day (48 min).
# 12.11: the time and what happens round the resident, with the tools — not «сделай сейчас (1)… (2)…» or a seat order.
VILLAGE_MARKS = [(6.5, "утро нового дня. Пока ты молчишь, тело ведёт распорядок (строка «распорядок» выше), пока ты не "
                       "велишь иного: любое дело — твоё, ролей нет. Сказать соседу — tell player=<Имя> '…'; заказ изделий — routine make …; постройка — "
                       "village project …; просьба деревне — need add; разведка — scout. Говорить, заказывать и записывать "
                       "можно и пока тело занято делом."),
                 # (12.11: «убрать досуг и отдых» — no evening at the fire, the body does not go there)
                 (19.0, "вечер. Сказать рядом — say to=near '<Имя>, …', далёкому — tell; запись в дневник — note. Игроки "
                        "рядом слышат всех жителей сразу.")]

PLAN_ASK = (" И составь план дня, как игрок: python bot.py план 'дело 1; дело 2; …' — что сам хочешь сделать сегодня "
            "по нуждам деревни, запасам, погоде и своему характеру, и выполняй его своими приказами; сделал пункт — "
            "python bot.py план готово N. Пока ты молчишь, тело ведёт распорядок.")

# The main orders of the mod, a line per area: the agent's instructions name them, `bot.py help <order>` tells the rest.
ORDERS_INDEX = (
    "- общие зоны селения: зона список; зона паспорт ID; зона создать ID тип=… box=x1,y1,z1,x2,y2,z2; зона сохранить ID имя=… (черновик дела); зона запуск ID процедура=ID; help зона\n"
    "- ходьба: goto x= z= [y=] | player= | path=[[x,y,z],…]; come [player=]; follow [player=]; wait sec=; stop; climb dir=up|down; steps [clean|keep] (свои ступени из сумки; goto … steps=keep|off; help ступени)\n"
    "- речь: tell player=Имя '<текст>' (лично, где бы он ни был); say '<текст>' ('Имя, …' — лично ему; без имени — собеседнику, иначе вслух в 16 м); emote what=wave|nod|bow|shrug|laugh|cheer; look player= | x= y= z=\n"
    "- вещи: pickup [what=] [r=]; give what= n= player=; drop what= n=; fetch what=; take what= n= [pos=]; store [what=] [pos=]; compact [pos=]; eat; heal [what=] (припарку или бинт — на свою рану); craft what= [n=]; wear\n"
    "- повесить, поставить: hang what= [pos=x,y,z] (на настенную стойку, со свободным крючком в 12 м); stash what= [pos=] "
    "(прислонить к стене, как Shift+ПКМ, — только инструменты: топор, кирка, пила, молот…; траву, брёвна, дрова к стене "
    "не ставят);build what=<код> cells=[[x,y,z]] [n=] (поставить блок или положить вещь на пол/стол); "
    "умение onwall <что> [место] — взять со склада и повесить (нет крючков — к стене); дверь и кровать из сумки — "
    "умение поставить дверь [дома N | погреба | в проём x,y,z] / поставить кровать [в доме N | x,y,z] (место находит само)\n"
    "- отмыть от гнили: rinse [from=x,y,z] [what=] — миски, котелки, вёдра с гнилью (гниль не выливается): к воде, бросить "
    "в воду и подобрать пустыми, гниль — в сумку (на компост); from= — сначала поднять стоящее на земле ведро, как правым кликом\n"
    "- работа: chop wood=порода leaves=none|prune; лесотчет; stop target=ID; chop resume=true|cancel=true; forage [what=berry|mushroom|crop]; mow [what=]; strip; plant; dig cells=|box=|plan=; mine what=; pan; till area=; harvest; sow; "
    "feed [need=true]; campfire; roast what=; meal; knap what=; form what=; kiln; smelt (самородки → в форму); "
    "smith what= recipe= [n=] (из готового слитка — головка, пластина, гвозди; крица → слиток руками, без автомолота: умение bloom forge n=3 — кузня, инструмент и уголь сами; слиток не переплавлять; горн "
    "разжигать отдельно не нужно — smith, quench, helve сами кладут уголь и разжигают огнивом или горящим факелом из сумки); "
    "наковальня: take pos=<наковальня> (снять заготовку в сумку), relocate from= to=|forge=|helve= (перенести пустую наковальню "
    "или меха), weldanvil [metal=] [at=] (сварить железную наковальню из двух половин; help наковальня); "
    "charcoal; bloomery action=build|start|status|take pos=; helve action=build|install|status|clutch|work pos= [n=] "
    "(крицы пачкой: пока молот бьёт крицу, с молотком в сумке бьёшь ту же крицу руками рядом, к сроку греешь следующую; "
    "hand=x,y,z — вторую крицу на той наковальне, hand=false — только молот; слитки — в сумку, на склад в конце)\n"
    "- хозяйство: hunt [what=hare|deer|…] [r=48] (нужен нож; домашних не трогает); attack entity=<номер> (бой со зверем, скотиной или игроком — тело ведёт его само до конца; жителей и торговцев нельзя); animals [r=]; lead [animal=номер] (вышедших из загона — на верёвке обратно); trap [what=small|large] [bait=] [x= z=]; traps [take=true]; release x= z=; barrel [water=] [put=код:n] [seal=true] [take=true]; groundwork what=hide-soaked-… (скоблить ножом); stew\n"
    "- выпечка: grind what= [n=]; water; dough [n=]; bake what=dough|pie [n=]; pie check=true fill=… → pie fill=… bake=true; meal recipes=true; meal check=true slots=[…]; slice\n"
    "- стройка: site w= d=; build plan=|cells=|what=; образец снять x,y,z [имя] (дом, что стоит, — чертежом) → образец поставить <имя> [near=x,z] [face=]; beam from= to= | plan=; road path=[[x,z],…]; sign pos= text= | what=signpost dirs={…}; chisel pos=\n"
    "- осмотр (сразу, без работы): inspect x= y= z= (блоки В ТОЧКЕ; найти вещь — `где <что>`, а не inspect); find what= [r=]; scan box=; map [r=]; pathcheck x= z=; stock [r=]; state\n"
    "- деревня: village; calling '<кем себя считаешь>'; doing '…'; home x,y,z; plot x1,z1,x2,z2; need add|done; diary; todo [add '…' for=Имя | done N]; "
    "торговля: deal player= price= task={…}; trade …; rep player= delta=\n"
    "- торговцы игры (за ржавые шестерёнки gear-rusty): traders [what=] (кто рядом и кого видел, что продаёт и покупает, цены за партию); "
    "barter trader=ID sell=код:штук,… buy=код:штук,… (дойдёт, продаст лишнее, купит нужное)")

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


def find_claude():
    """The Claude Code command line: CLAUDE_CLI, `claude` on PATH, or the newest one of the Claude desktop app."""
    env = os.environ.get("CLAUDE_CLI")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("claude")
    if found:
        return found
    best, best_ver = None, ()
    cands = glob.glob(os.path.join(os.environ.get("APPDATA", ""), "Claude", "claude-code", "*", "*", "claude.exe"))
    cands += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages", "Claude_*", "LocalCache", "Roaming",
                                    "Claude", "claude-code", "*", "*", "claude.exe"))
    # since the desktop app 2.4x (October 2026) the CLI lives in %LOCALAPPDATA%\Claude-Data\claude_<id>\claude-code
    cands += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Claude-Data", "*", "claude-code", "*", "*",
                                    "claude.exe"))
    for exe in cands:
        ver = os.path.basename(os.path.dirname(os.path.dirname(exe)))
        try:
            key = tuple(int(x) for x in ver.split("."))
        except ValueError:
            continue
        if key > best_ver:
            best, best_ver = exe, key
    return best


LIMIT_RE = re.compile(r"limit.*?resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I | re.S)
WEEK_LIMIT_RE = re.compile(r"limit.*?resets\s+([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I | re.S)
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def hourly_limit(model, cfg=None, entry=None):
    """Turns per hour for a bot on this model: its own "hourlyTurns" (brains.json), else brains-config.json "hourlyTurns"
    by the model's family (haiku, sonnet, opus — a part of the model's name) or its "default", else HOURLY_BY_MODEL,
    else HOURLY_LIMIT."""
    own = (entry or {}).get("hourlyTurns")
    if isinstance(own, (int, float)) and own > 0:
        return int(own)
    name = str(model or DEFAULT_MODEL).lower()
    for table in ((cfg or {}).get("hourlyTurns"), HOURLY_BY_MODEL):
        if not isinstance(table, dict):
            continue
        for fam, n in table.items():
            if fam != "default" and fam.lower() in name and isinstance(n, (int, float)) and n > 0:
                return int(n)
        if isinstance(table.get("default"), (int, float)) and table["default"] > 0:
            return int(table["default"])
    return HOURLY_LIMIT


def limit_reset(text):
    """When the Claude usage limit named in an agent's answer resets ("You've hit your session limit · resets 1:40pm"),
    a minute after it as a timestamp; None when the answer is about something else."""
    m = LIMIT_RE.search(text or "")
    w = WEEK_LIMIT_RE.search(text or "")
    if w and not m:
        # weekly limit: "resets Oct 17, 10pm (Europe/Kyiv)"
        mon = MONTHS.get(w.group(1)[:3].lower())
        h, mi, ap = int(w.group(3)), int(w.group(4) or 0), (w.group(5) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if not mon or h > 23 or mi > 59:
            return None
        lt = time.localtime()
        t = time.mktime((lt.tm_year, mon, int(w.group(2)), h, mi, 0, 0, 0, -1))
        if t < time.time() - 86400 * 180:
            t = time.mktime((lt.tm_year + 1, mon, int(w.group(2)), h, mi, 0, 0, 0, -1))
        return t + 60
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    now = time.time()
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, mi, 0, 0, 0, -1))
    if t <= now:
        t += 86400
    return t + 60


_SPEND = {}         # log.jsonl path -> ((size, mtime), [(t, cost)] of its last day)


def agent_spend(data, bots, now=None):
    """Dollars the bots' agents spent (their log.jsonl: the CLI's own total_cost_usd) in the last hour and day."""
    now = now or time.time()
    hour = day = 0.0
    for bid in bots:
        path = os.path.join(data, "claudebots", str(bid), "brain", "log.jsonl")
        try:
            st = os.stat(path)
            got = _SPEND.get(path)
            if got is None or got[0] != (st.st_size, st.st_mtime):
                rows = []
                with open(path, "rb") as f:
                    f.seek(max(0, st.st_size - 3000000))
                    for line in f.read().decode("utf-8", "replace").splitlines():
                        if '"cost"' not in line:
                            continue
                        try:
                            r = json.loads(line)
                            t, c = float(r.get("t") or 0), r.get("cost")
                        except (ValueError, TypeError, AttributeError):
                            continue
                        if isinstance(c, (int, float)) and now - t < 90000:
                            rows.append((t, float(c)))
                got = _SPEND[path] = ((st.st_size, st.st_mtime), rows)
        except OSError:
            continue
        for t, c in got[1]:
            day += c if now - t < 86400 else 0
            hour += c if now - t < 3600 else 0
    return hour, day


def transient_retry(fn, *args, tries=4, pause=.4):
    """fn(*args), again after a short wait when a file another process holds for an instant refuses it (Windows: the
    journal being swapped in, a scanner — «[Errno 13] Permission denied»). A turn's preparation (the prompt's readings
    of the work journals) must not cost the resident its whole turn for that (21.11 e265); a lock that stays is raised."""
    for attempt in range(tries):
        try:
            return fn(*args)
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(pause * (attempt + 1))


def clean_env():
    """The environment for an agent: without the variables of a Claude Code session this may run in."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE_CODE_") or k.startswith("CLAUDE_AGENT_") or k in
                   ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PREVIEW_CLASSIFIER_FLOOR", "ANTHROPIC_BASE_URL"))}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


KILL_WAIT = 10              # seconds for a killed call's pipes to close (a child that escaped the tree holds them)


def free_mb():
    """The PC's free physical memory, MB (Windows: GlobalMemoryStatusEx); None where it is not known."""
    try:
        import ctypes

        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = _Mem()
        m.dwLength = ctypes.sizeof(_Mem)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return int(m.ullAvailPhys // 1048576)
    except Exception:      # noqa: BLE001 — not Windows, no ctypes: no memory gate
        pass
    return None


def kill_tree(pid):
    """A process with all it started (claude.exe → bash → python bot.py …). subprocess.run's timeout kills only the
    claude.exe and then, on Windows, waits for its pipes without a limit — the children still hold them (30.10 Железный
    Брод №19)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal
            if os.getpgid(int(pid)) != os.getpgid(0):          # (its own group: run_tree starts it so)
                os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
            else:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:      # noqa: BLE001 — gone already
        pass


def run_tree(cmd, input=None, timeout=None, procs=None, **kw):
    """subprocess.run for a claude call (capture_output, text, …) that leaves nothing behind: on the timeout its whole tree
    is killed and the pipes are waited for KILL_WAIT at most, then TimeoutExpired as subprocess.run. procs — a set the
    running process is kept in meanwhile (Runner.stop kills them: a restart of the service left a turn's claude going on,
    its bot.py orders too, with nobody to read its answer)."""
    if kw.pop("capture_output", False):
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    elif "stdin" not in kw:
        kw["stdin"] = subprocess.DEVNULL
    if os.name != "nt":
        kw.setdefault("start_new_session", True)
    p = subprocess.Popen(cmd, **kw)
    if procs is not None:
        procs.add(p)
    try:
        try:
            out, err = p.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p.pid)
            try:
                p.kill()
                p.communicate(timeout=KILL_WAIT)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
            raise subprocess.TimeoutExpired(cmd, timeout)
        except BaseException:
            kill_tree(p.pid)
            raise
    finally:
        if procs is not None:
            procs.discard(p)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def overseer_hold(data, bid):
    """The overseer's takeover of a resident (claudebots/N/brain/overseer-hold.json {"until", "by", "why"}) while it lasts,
    else None (an expired one is removed)."""
    path = os.path.join(data, "claudebots", str(bid), "brain", "overseer-hold.json")
    h = jsonio.read(path)
    if h is None:
        return None
    if not isinstance(h, dict) or float(h.get("until") or 0) <= time.time():
        try:
            os.remove(path)
        except OSError:
            pass
        return None
    return h


def auth_status(claude, data=None):
    """The CLI's `auth status` (logged in, which account and plan) under the active profile, or None."""
    try:
        env = clean_env()
        if data:
            import claude_accounts
            env = claude_accounts.env(data, env)
        r = run_tree([claude, "auth", "status"], capture_output=True, text=True, encoding="utf-8",       # (in the heads'
                     timeout=30, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # loop itself)
        out = json.loads(r.stdout)
        return out if isinstance(out, dict) else None
    except Exception:
        return None


def logged_in(claude):
    return bool((auth_status(claude) or {}).get("loggedIn"))


def account_key(status):
    """Which Claude account the CLI works under now (17.10, the player switches between two subscriptions): a short
    fingerprint of its email and organisation, never the email itself in the files."""
    if not status or not status.get("loggedIn"):
        return None
    import hashlib
    raw = "%s|%s" % (status.get("email") or "", status.get("orgId") or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
