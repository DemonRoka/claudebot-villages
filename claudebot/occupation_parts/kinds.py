"""Part of occupation.py (stage Д4, 28.11): the kinds of occupation, find/parse/precheck/stop, elder's goal and log, how the soul speaks, orders of the body.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind


# key, other names, words (one line), deeds(ctx, rt, occ), village only, a tool it needs, needs an argument, enough(),
# waits() — the occupation runs on with no deed of its own (a work plan's engine has the body)
KINDS = [
    dict(key="работа", aliases=("роль", "по роли", "линия"),
         words="поработать по одной из долгих цепочек: хозяйство, стройка, лес, ремесло или недра (любому; без слова — "
               "та, что тебе по душе)"),
    dict(key="рыбалка", aliases=("рыба", "рыбачить"), words="удочка, пруд, наживка, улов (нужен нож)", deeds=d_fishing,
         tool="knife"),
    dict(key="охота", aliases=("охотиться",), words="дичь поблизости, потом дальше от деревни (нужен нож)", deeds=d_hunt,
         tool="knife", enough=_hunt_enough),
    dict(key="ягоды", aliases=("кусты", "ягодник"), words="спелые ягоды с кустов на виду, потом вокруг", deeds=d_berries),
    dict(key="грибы", aliases=(), words="грибы здесь и вокруг", deeds=_forage("mushroom", "собрать грибы")),
    dict(key="мёд", aliases=("мед", "соты", "улей"), words="соты: с плетёнки, где они готовы, иначе из дикого улья на виду — "
         "разломать, подобрать, отойти от пчёл (ужалят)", deeds=lambda ctx, rt, occ: iter([_deed("occ-honey", "соты из улья",
                                                                                                    ["honey"], fine=r"не видно")])),
    dict(key="пасека", aliases=("плетёнка", "ульи", "пчёлы", "пчелы"), words="ульи-плетёнки: снять готовые соты; сплести "
         "плетёнку (16 верхушек рогоза, 2 глины) и поставить у дикого улья — рой переселится в неё за несколько дней, если "
         "вокруг цветы (нужен нож)", deeds=d_apiary),
    dict(key="корни", aliases=("рогоз", "камыш", "корни рогоза"), words="срезать рогоз и выкопать корни, пожарить их "
         "(нужен нож)", deeds=d_roots, tool="knife", enough=_more(r"^(cattail|tule|papyrus)root$", 8, "корней")),
    dict(key="собирательство", aliases=("сбор", "собирать", "еда"), words="съедобное, что растёт здесь и вокруг",
         deeds=_forage("all", "собрать съедобное")),
    dict(key="сад", aliases=("плоды",), words="свой сад: осмотр, плоды, черенки, посадка", deeds=d_orchard),
    dict(key="скот", aliases=("живность", "яма-ловушка", "ловчая яма", "яйца", "куры", "свиньи"),
         words="яма-ловушка в 2 блока с корытом приманки у звериных троп (кабан, курица, заяц падают и не выбираются; "
         "яма — их загон): осмотреть ямы, забить зайца, курам гнездо, собрать яйца, подсыпать корм; плетень у огорода от "
         "зайцев (нужно корыто — 4 доски, приманка — зерно или овощи)", deeds=d_livestock),
    dict(key="огород", aliases=("грядки",), words="огород деревни: вспахать, посеять, собрать (нужна мотыга)",
         deeds=d_garden, village=True, tool="hoe"),
    dict(key="семена", aliases=("семечки",), words="семена для огорода с диких овощей и злаков вокруг: недозрелые — "
         "если еды у деревни на 3 дня, иначе спелые; собранное посеять", deeds=d_seeds, enough=_seeds_enough),
    dict(key="дрова", aliases=(), words="наколоть дров: из брёвен в сумке, со склада или срубив дерево", deeds=d_firewood,
         enough=_more(r"^firewood$", 16, "дров")),
    dict(key="рубка", aliases=("брёвна", "бревна", "лес"), words="срубить деревья на брёвна", deeds=d_logs,
         enough=_more(r"^log-placed-", 12, "брёвен")),
    dict(key="хворост", aliases=("палки",), words="собрать палки", deeds=d_sticks, enough=_more(r"^stick$", 16, "палок")),
    dict(key="глина", aliases=(), words="накопать глины (нужна лопата)", deeds=d_clay, tool="shovel",
         enough=_more(r"^clay-(red|blue)$", 16, "глины")),
    dict(key="торф", aliases=("торфа", "брикеты"), words="накопать торфа на топливо (нужна лопата)", deeds=d_peat, tool="shovel",
         enough=_more(r"^peatbrick$", 16, "торфа")),
    dict(key="руда", aliases=("медь",), words="подобрать медь, которую видели на земле у деревни", deeds=d_ore,
         village=True),
    dict(key="стройка", aliases=("строить",), words="достроить начатое и строить заказы деревни (материалы — со складов, "
         "снопы на кровлю — свяжет и накосит); строят двое сразу, остальные носят строителю, что он просил", deeds=d_build,
         village=True),
    dict(key="дорога", aliases=("дороги", "улица", "улицы", "тропа", "тропинка"), words="улицы и тропинки деревни из "
         "заказов: взять свободную, расчистить трассу по участкам и покрыть", deeds=d_road, village=True),
    dict(key="погреб", aliases=("подпол", "сосуды", "кувшины", "погреб с сосудами"), words="погреб деревни у склада: "
         "выкопать, обложить кирпичом, поставить два сосуда для еды и закрыть — еда в нём хранится дольше (лопата — своя, со склада или из кремня)",
         deeds=d_cellar, village=True, enough=_cellar_enough, waits=w_cellar),
    dict(key="дом", aliases=("свой дом", "хижина"), words="свой дом: построить, достроить, обставить (без деревни — там, где стоишь)",
         deeds=d_home),
    dict(key="склад", aliases=("склады", "порядок"), words="порядок на складах деревни и в своей сумке", deeds=d_stores,
         village=True),
    dict(key="короб", aliases=("корзина", "хранилище", "общий запас", "сундук", "новое хранилище"),
         words="новое хранилище у склада деревни, из того, что есть: сундук (8 досок, гвозди), ящик (16 досок, пила), "
               "сосуд из глины (обжечь в ямной печи), короб из рогоза — общий запас", deeds=d_box, village=True),
    dict(key="готовка", aliases=("готовить", "приготовить", "жарить", "пожарить", "стряпня"),
         words="сварить блюдо в котелке (мясо, рыба, зерно — сытнее и держит голод), что не пойдёт — пожарить на костре: "
               "из сумки, иначе со склада", deeds=d_cook),
    dict(key="поделиться", aliases=("раздать", "поделиться едой", "раздать еду", "сдать еду", "отдать еду"),
         words="своя готовая еда сверх трёх кусков: голодному соседу рядом, остальное — на склад своей деревни",
         deeds=d_share),
    dict(key="ужин", aliases=("готовить ужин",), words="сварить ужин на всех у костра (с 15:30 до 20:00)",
         deeds=d_supper, village=True),
    dict(key="доска", aliases=(), words="пункт доски деревни: хворост, дрова, глина, рубка, корни, рыбалка, охота, руда "
         "(без пункта — чего меньше всего)", deeds=d_board, village=True),
    dict(key="дело", aliases=(), words="продолжить своё начатое дело (ниточка «дело»)", deeds=d_workplan,
         waits=w_workplan),
    dict(key="поручение", aliases=("поручения",), words="шаги поручений, которые ты взял (ковать …)", deeds=d_errand),
    dict(key="отдых", aliases=("сон", "спать", "отдохнуть"), words="отдохнуть; ночью — спать в своей кровати",
         deeds=d_rest, need="rest"),
    dict(key="прогулка", aliases=("гулять", "пройтись"), words="пройтись вокруг и вернуться", deeds=d_walk, need="joy"),
    dict(key="разведка", aliases=("разведать", "осмотреться", "поиск"),
         words="уйти в сторону шагов на двести и осмотреться: разведка [север|юг|восток|запад|…]", deeds=d_explore),
    dict(key="разведка руды", aliases=("щуп", "пробы", "замеры", "разведка недр"),
         words="руда в толще: чанк за чанком кольцами от центра деревни, в каждом станция проб щупом (место и сумку "
         "код подбирает сам); олово и железо «Хорошая» и выше — на доску деревни (нужен щуп, лопата или кирка)",
         deeds=d_prospect, tool="prospectingpick", own_fails=True),
    dict(key="поход", aliases=("переселение", "переселиться", "искать место", "кочевать", "кочевье"),
         words="уйти далеко (до 700 м) искать место получше: поход <сторона> '<что ищешь: лес, воду, ягоды…>'",
         deeds=d_trek),
    dict(key="у костра", aliases=("костёр", "костер", "у огня"), words="посидеть у огня", deeds=d_fire, need="joy"),
    dict(key="в гости", aliases=("гости", "навестить"), words="дойти до соседа (или игрока) и побыть рядом: в гости <имя>",
         deeds=d_visit, arg=True),
    dict(key="цель", aliases=(), words="деревце умений: хочу <цель> [N] да (огонь, жареное, удочка, дрова…)", deeds=d_goal,
         enough=goal_enough, waits=w_goal, arg=True),
]
# The English names of the skills and orders (AGENT.md, ORDERS.md: `woodcut`, `digclay`, `hunt`…) the agents take for an
# occupation (13.11 «Проба» e45: «занятие woodcut», «занятие digclay» — «такого занятия нет», Ярополк ×2, Марфа ×1, again
# and again): they name the same work, so they find it.
EN_NAMES = {
    "рубка": ("woodcut", "logs", "chop", "fell", "lumber"), "глина": ("digclay", "clay"), "торф": ("peat", "digpeat"),
    "дрова": ("firewood", "chopwood"), "хворост": ("sticks", "stick"), "рыбалка": ("fish", "fishing"),
    "охота": ("hunt", "hunting"), "корни": ("roots", "cattail", "reeds"), "ягоды": ("berries", "bush"),
    "грибы": ("mushrooms", "mushroom"), "собирательство": ("forage", "gather", "foraging"), "сад": ("orchard",),
    "огород": ("farm", "garden", "sow", "harvest", "farming"), "семена": ("seeds", "seed"), "стройка": ("build", "building"),
    "погреб": ("cellar",), "готовка": ("cook", "cooking", "roast"), "разведка": ("scout", "explore", "scouting"),
    "разведка руды": ("prospect", "prospecting"), "поход": ("trek",), "мёд": ("honey",), "пасека": ("apiary",),
    "скот": ("livestock",), "склад": ("store", "stores", "storage"), "дом": ("home", "house"), "руда": ("ore",),
    "поделиться": ("share",), "цель": ("goal",), "отдых": ("rest", "sleep"),
}
for _e in KINDS:
    _more_names = tuple(n for n in EN_NAMES.get(_e["key"], ())
                        if n not in _e["aliases"] and not any(n == k["key"] or n in k["aliases"] for k in KINDS if k is not _e))
    if _more_names:
        _e["aliases"] = tuple(_e["aliases"]) + _more_names
# The occupations of a need switched off for everyone (mind.NEEDS_OFF — 12.11: «пока что в целом убрать такую
# штуку как досуг и отдых»): not offered, not found by `занятие`, one already running ends at its next look.
GONE = {n: e for e in KINDS if e.get("need") for n in (e["key"],) + tuple(e["aliases"])}
CATALOG = [e for e in KINDS if not e.get("need") or not mind.need_gone(e["need"])]
GONE = {n: e for n, e in GONE.items() if e not in CATALOG}
BY_KEY = {e["key"]: e for e in CATALOG}


def find(words):
    """(entry, the words after its name) for the start of words, the longest name first; (None, words) if none."""
    low = [str(w).lower() for w in words]
    names = sorted(((n, e) for e in CATALOG for n in (e["key"],) + tuple(e["aliases"])), key=lambda ne: -len(ne[0].split()))
    for name, e in names:
        parts = name.split()
        if low[:len(parts)] == parts:
            return e, list(words[len(parts):])
    return None, list(words)


def near_names(words, limit=4):
    """The occupations a word that is none of them most likely means: the names that begin like it or hold it, the ones
    spelled alike (difflib), by key, the most alike first."""
    import difflib
    q = str(words[0]).lower().strip("'\"«».,") if words else ""
    if not q:
        return []
    by_name = {}
    for e in CATALOG:
        for n in (e["key"],) + tuple(e["aliases"]):
            by_name.setdefault(n.lower(), e["key"])
    scored = {}
    for n, key in by_name.items():
        r = difflib.SequenceMatcher(None, q, n).ratio()
        stem = len(os.path.commonprefix([q, n]))          # «рубить» ~ «рубка», «глину» ~ «глина»: the same root
        if stem >= 3 or (len(q) >= 3 and (q in n or n in q and len(n) >= 4)):
            r = max(r, 0.6 + stem / 20.0)
        if r >= 0.62:
            scored[key] = max(scored.get(key, 0), r)
    return [k for k, _r in sorted(scored.items(), key=lambda kv: -kv[1])][:limit]


def unknown_words(words):
    """The refusal of a name that is no occupation (a skill's English name, a word of its own): what it likely means and the
    whole list — no guessing the agent has to do."""
    said = " ".join(str(w) for w in words[:2]).strip("'\"«»")
    near = near_names(words)
    out = "такого занятия нет («%s»)" % (said[:40])
    if near:
        out += "; похожие: " + ", ".join("«%s»" % k for k in near)
    out += ". Занятия: " + ", ".join(e["key"] for e in CATALOG)
    out += " — `занятие` без слов покажет, что каждое делает. Английские слова умений (woodcut, digclay, hunt…) — приказы телу, не занятия"
    return out


# ---- what the soul says: занятие … ----

def parse(words, kv):
    """(entry, arg, minutes, why) of `занятие <что> [минут] '<почему>'`; entry None — not one of the catalog."""
    e, rest = find(words)
    why = str(kv.get("почему") or kv.get("why") or "")
    minutes = kv.get("минут") or kv.get("min")
    arg = []
    for i, w in enumerate(rest):
        s = str(w)
        if minutes is None and re.fullmatch(r"\d{1,3}", s):
            minutes = int(s)
            if not why:
                why = " ".join(str(x) for x in rest[i + 1:])
            break
        if " " in s and not why:
            why = " ".join(str(x) for x in rest[i:])
            break
        arg.append(s)
    else:
        if e is not None and not e.get("arg") and e["key"] not in ("доска", "работа") and arg and not why:
            why, arg = " ".join(arg), []
    if e is not None and (e.get("arg") or e["key"] in ("доска", "работа")) and len(arg) > 1 and not why:
        why, arg = " ".join(arg[1:]), arg[:1]          # one word names whom or which item; the rest is why
    m = int(_num(minutes, MINUTES[1])) if minutes is not None else MINUTES[1]
    return e, " ".join(arg).strip(), max(MINUTES[0], min(MINUTES[2], m)), why.strip().strip("'\"«»")


def _bag_codes(state):
    from carried import hand_stack
    b = (state or {}).get("bot") or {}
    out = [str(i.get("code") or "") for i in b.get("bag") or []]
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out.append(str(v.get("code") or ""))
    return out


TOOL_RU = {"knife": "нож", "hoe": "мотыга", "shovel": "лопата", "axe": "топор", "prospectingpick": "щуп"}
FAR_KEYS = ("разведка", "поход", "разведка руды")    # occupations that lead far from food: not begun hungry with nothing to eat on the way
PACK_KEYS = FAR_KEYS + ("охота", "руда")     # … and those that take it farther than lifetree.PACK_FAR: food along first


def work_line(data, bot, arg):
    """The line of work the occupation «работа» is for: the one named, else the one its calling likes (worklines), else
    None. Every line is open to every resident (28.11: no roles)."""
    import village
    import worklines
    got = worklines.parse(arg)
    if got or str(arg or "").strip():
        return got
    return worklines.liked(village.calling((village.load(data).get("members") or {}).get(str(bot))))


def precheck(data, bot, e, arg, state=None, why=""):
    """Why this occupation cannot begin now (words), or None."""
    import village
    if e is None:
        return "такого занятия нет — смотри «занятие»"
    if e["key"] == "работа" and not work_line(data, bot, arg):
        import worklines
        return ("какую работу? «занятие работа <линия> [минут] 'почему'», линии: %s — или занятие-умение"
                % worklines.menu())
    if e.get("village") and village.place_of(village.load(data), bot) is None:
        return "это дело деревни, а ты живёшь не в деревне"
    if e.get("arg") and not arg:
        return "к кому? «занятие в гости <имя> [минут] 'почему'»"
    if state is None:
        state = _read(os.path.join(data, "claudebots", str(int(bot)), "state.json"))
    tool = e.get("tool")
    if tool and state.get("bot") and not any(c.startswith(tool + "-") for c in _bag_codes(state)):
        return "нужен %s в сумке или в руке" % TOOL_RU.get(tool, tool)
    if e["key"] in FAR_KEYS and state.get("bot") and not food_trip({"what": e["key"], "arg": arg, "why": why}):
        # (23.10 lab «к железу»: Милава went scouting 300 m off with satiety ~0 and no food, starved at a cliff; a way out
        # for food goes hungry — 08.11 «Брод» №71: hunger leads to the food)
        import villagewatch
        why = villagewatch.travel_hunger(state["bot"], "в %s" % e["key"])
        if why:
            return why
    if e["key"] in FAR_KEYS and state.get("bot"):
        # A beast killed it lately and it is still bare of a weapon, or one is at its feet: not out into the wild now
        # (26.11 «Проба» e4: Федот went scouting again two minutes after a hyena killed him, and died again; beastwatch.py)
        why = _wild_refuse(data, bot, state)
        if why:
            return why
    if e["key"] == "дело":
        import workplans
        try:
            p = workplans.read(data, bot)
        except ValueError as ex:
            return str(ex)
        if not p or p.get("phase") in workplans.TERMINAL:
            return "начатого дела нет — начни его ниточкой «дело»"
    if e["key"] == "поручение":
        import errands
        if not errands.pending(data, bot):
            return "открытых поручений нет"
    if e["key"] == "разведка руды":
        import prospector
        why = prospector.occupation_refuse(data, bot)
        if why:
            return why
    return None


def routine_job(data, bot):
    rt = _read(os.path.join(data, "claudebots", str(int(bot)), "brain", "routine.json"))
    return rt.get("job") or {}


def owns_body(data, bot, now=None):
    """The routine's body work is the occupation's now: its job runs (bot.py: the soul's own order then stops the
    occupation), or a work plan's step of «дело»."""
    now = time.time() if now is None else now
    occ = load(data, bot)
    if not running(occ):
        return False
    if occ.get("what") == "дело":
        try:
            import workplans
            if workplans.body_owned(data, bot):
                return True
        except Exception:      # noqa: BLE001
            pass
    job = routine_job(data, bot)
    return bool(job.get("id")) and job.get("occ") == occ.get("started") and now - _num(job.get("at")) < 1800


def stop(data, bot, why, status="stopped", resume=True):
    """The soul ended its occupation itself (`занятие стоп|готово`, a new one, its own order): (the occupation as it was,
    the id of the routine's job of it still running or None). No word to the soul — it knows. A rest over the elder's
    goal gives the body back to that goal (resume False: the caller writes the next occupation itself)."""
    got = {}

    def fn(occ):
        if not running(occ):
            return False
        got.update(occ)
        occ.update(status=status, result=why, ended=round(time.time()))
    update(data, bot, fn)
    if not got:
        return None, None
    history(data, bot, dict(got, status=status, result=why, ended=round(time.time())))
    ended(data, bot, got)
    job = routine_job(data, bot)
    jid = job.get("id") if job.get("id") not in (None, "now") and job.get("occ") == got.get("started") else None
    if resume:
        resume_after(data, bot, got)
    return got, jid


# ---- a goal set by the elder (30.10 Железный Брод №18) ----
# The agents took off the goals the elder set them, again and again (eight times that day for the pick, the probe, the
# tin: Тихомир's «медная кирка» → «удочка», «ягоды»; Велимир's «медный щуп» → stop, while his body walked far for sticks;
# Мирослав's «медная кирка» → «поленница» 30 s after; Милава's «касситерит» → «поход за рогозом»): the body going far, giving,
# taking for the goal looked to them like a failure. An occupation the elder set (`хочу … да от=староста`, `занятие …
# от=староста`; the field «by» of occupation.json) the resident does not take off by itself: its stop, another occupation or
# goal answer with words, its own orders to the body leave the goal on (the body takes it up again after them), a rest
# (отдых, у костра — the night, tiredness) only pauses it; it may refuse it in words (`цель отказ '<почему>'`), the elder
# reads that in claudebots/elder-goals.jsonl. The body's own nodes (food, sleep, danger: lifetree) come first as before.
REST_KEYS = ("отдых", "у костра")
ELDER_LOG = "elder-goals.jsonl"     # claudebots/: what became of the goals the elder set (refused, over, failed)


def setter(kv):
    """Who sets an occupation for the resident, not the resident itself: «от=<кто>» of the order (the elder writes
    `хочу <цель> N да от=староста` — through the resident's bot.py too), or CLAUDEBOT_ELDER of the caller's environment;
    None — the resident's own (its agent, the dispatcher, the code)."""
    who = str((kv or {}).get("от") or os.environ.get("CLAUDEBOT_ELDER") or "").strip(" '\"«»")
    return who[:40] or None


def elder_goal(occ):
    """The elder's goal of this occupation: itself (it has «by»), the one a rest paused («after»), else None."""
    if not running(occ):
        return None
    if occ.get("by"):
        return occ
    after = occ.get("after") or {}
    return after if after.get("by") and after.get("what") else None


def goal_words(occ):
    """«медная кирка ×1» of a goal, «разведка руды» of another occupation."""
    if occ.get("what") == "цель":
        tid, n = goal_arg(occ)
        return "%s ×%d" % (tid, n)
    return str(occ.get("what") or "") + (" " + occ["arg"] if occ.get("arg") else "")


def _to(name):
    """«старосте», «смотрителю», «Ратмиру» — to whom a refusal goes."""
    n = str(name or "староста")
    low = n.lower()
    if low.endswith(("а", "я")):
        return n[:-1] + "е"
    if low.endswith(("ь", "й")):
        return n[:-1] + "ю"
    return n + "у"


_XYZ = re.compile(r"^(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(?:,(-?\d+(?:\.\d+)?))?$")


def _job_target(job):
    """Where the routine's job of the goal leads the body ([x, y, z] or [x, z]), from its order, or None."""
    argv = [str(a) for a in job.get("argv") or []]
    kv = dict(a.split("=", 1) for a in argv if "=" in a)
    for a in [kv.get("pos") or ""] + [a for a in argv[1:] if "=" not in a]:
        m = _XYZ.match(a)
        if m:
            return [float(g) for g in m.groups() if g is not None]
    try:
        if "x" in kv and "z" in kv:
            return [float(kv["x"]), float(kv["y"]), float(kv["z"])] if kv.get("y") else [float(kv["x"]), float(kv["z"])]
    except ValueError:
        pass
    return None


def doing(data, bot, occ):
    """What the body does for the occupation now, in words: its job's label and where that is from it («к пруду на
    рыбалку (в сорока шагах к западу)»), "" when no job of it runs."""
    job = routine_job(data, bot)
    if job.get("occ") != occ.get("started") or not job.get("label"):
        return ""
    out = str(job["label"])
    to = _job_target(job)
    here = (_read(os.path.join(data, "claudebots", str(int(bot)), "state.json")).get("bot") or {}).get("pos")
    if to and here:
        try:
            import scene
            w = scene.where_words(here, to if len(to) > 2 else [to[0], here[1], to[1]])
        except Exception:      # noqa: BLE001
            w = ""
        if w and w != "вплотную":
            out += " (%s)" % w
    return out


def held_words(data, bot, occ):
    """The answer to the resident's own stop, occupation or goal over the elder's goal: why not, and what it may do."""
    g = elder_goal(occ) or {}
    if g is occ:
        now = doing(data, bot, occ)
        state = "тело ведёт её дальше" + (" (сейчас — %s)" % now if now else "")
    else:
        state = "после «%s» тело вернётся к ней само" % occ.get("what")
    return ("эту цель («%s») поставил(а) %s — %s. Говорить, есть, отвечать людям можно. Снять цель — цель отказ '<почему>' (уходит %s)"
            % (goal_words(g), g.get("by"), state, _to(g.get("by"))))


def _entry(data, bot):
    bots = jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=(list, dict))
    try:
        rows = bots if isinstance(bots, list) else bots.get("bots") or []
        for b in rows:
            if str(b.get("id")) == str(bot):
                return b
    except AttributeError:
        pass
    return {}


def _name(data, bot):
    return _entry(data, bot).get("name") or str(bot)


def elder_log(data, bot, goal, kind, why):
    """A line for the elder: what became of the goal it set (claudebots/elder-goals.jsonl)."""
    row = {"t": round(time.time(), 1), "bot": int(bot), "name": _name(data, bot), "by": goal.get("by"),
           "goal": goal_words(goal), "kind": kind, "why": str(why or "")[:300]}
    try:
        jsonio.append_line(os.path.join(data, "claudebots", ELDER_LOG), row, makedirs=False)
    except OSError:
        pass
    return tell_player_elder(data, bot, goal, kind, why)


# What the elder-player hears of the goal they set, in the resident's plain words (24.11 «Проба» e278: Забава told LehaBor
# «Не готово, встала: «стройка». попросить вещь ×4» and «достроить: Кузня у склада» — the occupation's key and the routine's
# deed labels; the real reason, the east lantern the build ran out of, only in her call for help, and her own fuller line
# was then held as a repeat of the code's). The work by its building's title or its thing, the reason by what it lacks.
ELDER_TELL = {"отказ": "%s: не возьмусь — %s", "кончилась": "%s: готово. %s", "не вышло": "%s: не вышло — %s",
              "не начато": "%s: не начинал(а) — %s", "встала": "%s: пока не доделал(а) — %s"}
SAY_WHAT = {"склад": "порядок на складе", "доска": "дело с доски", "дело": "моё дело", "роль": "моя работа", "работа": "моя работа",
            "короб": "новый короб у склада", "поделиться": "раздача еды", "в гости": "поход в гости", "поход": "поход"}
TITLE_RX = re.compile(r"(?:достроить|построить|строить|кровля|разобрать|поставить|чертёж)\s*:?\s*«([^»]{2,48})»|"
                      r"(?:достроить|построить)\s*:\s*([^,;:—«»()]{2,48}?)(?=\s*(?:$|[,;:—(]))")
LACK_RX = re.compile(r"(?:ran out of|I need(?: \d+)?|lacks?|ждать|попросить)\s+([a-z][a-z0-9]{2,}(?:-[a-z0-9]+)*)")
GENERIC_THING = ("вещь", "что-то", "блок", "предмет")


def lacks_of(msg):
    """The codes of what the mod's answer says it ran out of / needs («I ran out of lantern-small-east»), at most four."""
    return list(dict.fromkeys(m.group(1) for m in LACK_RX.finditer(str(msg or ""))))[:4]


def thing_word(code):
    """A thing's Russian name by its code, or None when only a generic word comes (hay-normal → «сено из травы» by its
    block hay-normal-ud)."""
    try:
        import scene
    except Exception:      # noqa: BLE001
        return None
    for c in (code, code + "-ud", code + "-north", code + "-up"):
        for kind in ("item", "block"):
            w = scene.ru_name(c, kind)
            if w and w not in GENERIC_THING:
                return w
    return None


def _ru_codes(text):
    return re.sub(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b|\b[a-z]{3,}\b", lambda m: thing_word(m.group(0)) or m.group(0),
                  str(text or ""))


def _plain(text):
    """Words a person may hear: no mod English, no inner words."""
    t = str(text or "").strip()
    if not t or re.search(r"[A-Za-z]{3}|[=_]|\d+,\d+", t):
        return False
    try:
        import speechcheck
        return not speechcheck.system_words(t)
    except Exception:      # noqa: BLE001
        return True


def say_subject(goal):
    """What the goal is about, as the resident names it: the building's title («Кузня у склада») from what was done or
    tried, the tree goal's thing, else the occupation's word — never its catalog key in quotes."""
    det = (goal or {}).get("detail") or {}
    texts = ([str(goal.get("result") or "")] + [str(x) for x in det.get("failed") or []]
             + [str(x) for x in det.get("doneLabels") or []] + [str(goal.get("arg") or ""), str(goal.get("why") or "")])
    for t in texts:
        m = TITLE_RX.search(t)
        if m:
            return (m.group(1) or m.group(2)).strip()
    if goal.get("what") == "цель":
        tid, n = goal_arg(goal)
        return _ru_codes(tid) + (" ×%d" % n if n > 1 else "")
    w = SAY_WHAT.get(goal.get("what")) or str(goal.get("what") or "дело")
    arg = str(goal.get("arg") or "").strip()
    return w + (" " + arg if arg and re.fullmatch(r"[а-яё \-]+", arg, re.I) else "")


def _lack_words(goal, labels):
    """«фонарь, саман (на кровлю)» — what the deeds named ran out of (detail.lack from the mod's whole answers), else
    what their labels and last failures name (ждать hay-normal: кровля …)."""
    det = (goal or {}).get("detail") or {}
    lack = det.get("lack") or {}
    failed = [str(x) for x in det.get("failed") or []]
    out = []
    for label in labels:
        lab = label.strip()
        codes = list(lack.get(lab[:60]) or [])
        last = next((f for f in reversed(failed) if f.startswith(lab + " — ")), "")
        codes += lacks_of(lab) + lacks_of(last)
        roof = " (на кровлю)" if re.search(r"кровл|roof", lab + last, re.I) else ""
        for c in dict.fromkeys(codes):
            w = thing_word(c)
            if w and w + roof not in out:
                out.append(w + roof)
    return ", ".join(out[:3])


def say_why(goal, kind, why):
    """The reason of the elder's word in plain speech: the resident's own words of a refusal, what the work lacks,
    else a plain line."""
    goal = goal or {}
    own = " ".join(str(why or "").split())[:220]
    if kind == "отказ":
        return own if _plain(own) else "не выйдет у меня"
    res = str(goal.get("result") or "")
    if kind in ("встала", "не вышло"):
        if res.startswith(STALLED):
            held = [x for x in re.split(r",\s+(?![^()]*\))", res.split(":", 1)[1] if ":" in res else "") if x.strip()]
        else:
            held = [x.split(" — ", 1)[0] for x in (goal.get("detail") or {}).get("failed") or []][-2:]
        lack = _lack_words(goal, held) or ", ".join(
            w for w in dict.fromkeys(filter(None, (thing_word(c) for c in lacks_of(res)))))
        if lack:
            return "не хватает: " + lack
    plain = _ru_codes(own)
    if _plain(plain) and not plain.startswith(STALLED):
        return plain
    return {"встала": "дальше не идёт, разбираюсь, в чём дело", "не вышло": "не получилось, разбираюсь, в чём дело",
            "не начато": NOT_BEGUN_WHY}.get(kind, "")


CODE_TOLD = "code-told.json"


def told(data, bot, text):
    """Keep the line the code itself said to the elder (brain/code-told.json, the last ten): the resident's own fuller
    word after it is no repeat of its own (speechcheck)."""
    path = os.path.join(data, "claudebots", str(int(bot)), "brain", CODE_TOLD)
    rows = jsonio.read(path, [], kind=list)
    rows = (rows + [{"t": round(time.time(), 1), "text": text}])[-10:]
    try:
        jsonio.write(path, rows)
    except OSError:
        pass


def code_told(data, bot):
    """The lines the code said for this resident (told)."""
    rows = jsonio.read(os.path.join(data, "claudebots", str(int(bot)), "brain", CODE_TOLD), [], kind=list)
    return [str(r.get("text") or "") for r in rows if isinstance(r, dict)]


def elder_speech(goal, kind, why, female=False):
    """The whole line to the elder-player: «Кузня у склада: пока не доделала — не хватает: фонарь.»"""
    subj = say_subject(goal) or "дело"
    reason = say_why(goal, kind, why)
    if kind == "кончилась":
        reason = reason[:1].upper() + reason[1:]
    text = ELDER_TELL[kind] % (subj[:1].upper() + subj[1:], reason)
    text = re.sub(r"([а-яё]+)\(а\)", lambda m: m.group(1) + ("а" if female else ""), text)
    return re.sub(r"\s+", " ", text).strip().rstrip(".:— ") + "."
# (15.11 «Проба» e107: Ярополк's «стройка» ended «done» with «уже пробовал(а) и не вышло: ждать shingle-burned-red» — what
# was left only waited for something — and the elder heard «Готово: «стройка»» twice; the roof was not on)
STALLED = "уже пробовал(а) и не вышло"
# (13.11 «Проба» e56: Ярополк's «дом» for the elder — one look at the table, «тело не нашло, за что тут взяться», and the
# elder got «Готово: «дом».»; he had to take it back himself)
NOT_BEGUN_WHY = "только осмотрел(а), взяться было не за что — нет чертежа, места или того, что для этого нужно"
LOOK_ONLY = re.compile(r"^\s*(осмотреть|осмотр|посмотреть|оглядеть|оглядеться|проверить|поискать|найти|дойти|пройти|сходить)",
                       re.I)


def not_begun(got, status):
    """An occupation over with nothing of its own done: no deed, or looks and walks only, and its end «nothing to do»."""
    if status == "failed":
        return False
    labels = (got.get("detail") or {}).get("doneLabels") or []
    return all(LOOK_ONLY.search(str(x)) for x in labels)          # (none at all: nothing done either)


def left_undone(got, status):
    """An elder's goal «over» only because what was left of it did not go (every deed tried, or waiting for something): not
    done — it stands unfinished, and the elder is told so (the soul's own occupation ends «кончилось» as before)."""
    return (status != "failed" and bool((got or {}).get("by")) and str((got or {}).get("result") or "").startswith(STALLED))


def left_words(result):
    """What the stalled work waits for, in the resident's Russian (the codes of items by their names): «ждать красная
    черепица: на черепичную кровлю»."""
    body = str(result or "")
    body = body.split(":", 1)[1].strip() if body.startswith(STALLED) and ":" in body else body
    try:
        import scene
        body = re.sub(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)*\b", lambda m: scene.ru_name(m.group(0), "item") or m.group(0), body)
    except Exception:      # noqa: BLE001
        pass
    return body[:200]


def elder_kind(got, status):
    """What the elder is told of the goal they set: refused / failed / stalled / not begun / done."""
    if status == "failed":
        return "не вышло"
    if left_undone(got, status):
        return "встала"
    return "не начато" if not_begun(got, status) and "не нашло" in str(got.get("result") or "") else "кончилась"


def tell_player_elder(data, bot, goal, kind, why):
    """The elder who set the goal is a player (village.elder_of; 10.11 testers are the villages' elders): the resident
    tells them in its tab what became of it — a player reads no elder-goals.jsonl. An instant order of the mod (tell: it
    does not stop the body's work). True when the order was written."""
    by = str((goal or {}).get("by") or "").strip()
    if not by or kind not in ELDER_TELL:
        return False
    try:
        import village
        if not village.elder_of(village.load(data), by, bot):
            return False
        # (the code's own result words — the mod's English, «тело …», the catalog's keys — are not said: say_why)
        text = elder_speech(goal, kind, why, bool(_entry(data, bot).get("female")))
        told(data, bot, text)
        folder = os.path.join(data, "claudebots", str(int(bot)), "in")
        ms = int(time.time() * 1000)
        oid = "c%d%d" % (ms % 100000000, os.getpid() % 10)
        jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, oid)), {"id": oid, "do": "tell", "player": by, "text": text})
        return text
    except Exception:      # noqa: BLE001 — a word to the elder, never a broken goal
        return False


def resume_after(data, bot, got, now=None):
    """A rest over the elder's goal is over (its end, the soul's stop): the goal begins again for its minutes. The new
    occupation, or None (no goal waited, or another began meanwhile)."""
    after = (got or {}).get("after") or {}
    if not after.get("by") or not after.get("what"):
        return None
    now = time.time() if now is None else now
    minutes = int(_num(after.get("minutes"), MINUTES[1]))
    occ = dict(what=after["what"], arg=after.get("arg") or "", minutes=minutes, why=after.get("why") or "",
               by=after["by"], started=round(now, 3), until=round(now + minutes * 60), status="running", result="",
               fails=0, done=0, detail={})

    def fn(o):
        if running(o):
            return False
        o.clear()
        o.update(occ)
    return occ if update(data, bot, fn).get("started") == occ["started"] else None


def renew(rt, occ, now=None):
    """The elder's goal at the end of its minutes and still moving (steps done since the last window): another window of
    its minutes, not «время вышло» — a pick of copper takes hours of walks, a pit, a kiln. True: renewed. The soul's own
    occupation the same, OWN_RENEWS times at most (03.11 «живые жители», шаг 1: the occupation ended on the clock while it
    still gave, and the body stood until the agent chose again — the intent goes on while the work goes)."""
    det = occ.get("detail") or {}
    if not occ.get("by") and int(det.get("renews") or 0) >= OWN_RENEWS:
        return False
    now = time.time() if now is None else now
    done = int(occ.get("done") or 0)
    if done <= int(det.get("doneAtRenew") or 0):
        return False
    stamp, minutes = occ.get("started"), int(_num(occ.get("minutes"), MINUTES[1]))

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        o["until"] = round(now + minutes * 60)
        d = o.setdefault("detail", {})
        d["doneAtRenew"] = done
        d["renews"] = int(d.get("renews") or 0) + 1
    return update(rt.data, rt.id, fn).get("until") == round(now + minutes * 60)


OWN_RENEWS = 2              # the soul's own occupation that still gives goes on this many more windows of its minutes


def _paused(occ):
    """What a rest keeps of the elder's goal it pauses."""
    return {k: occ.get(k) for k in ("what", "arg", "minutes", "why", "by")}


def body_order(data, bot, verb=""):
    """For the wrapper (bot.py) before an order to the body: True — the resident is in soul mode, its own order goes
    (any running occupation stops: «сам взялся за другое»); False — the old guard of the routine's job applies."""
    if not soul_on(data, bot):
        return False
    v = str(verb or "").lower()
    if v in READS:
        return True                         # a look into its bag, the stores: no change of mind
    if v in TALK:
        return True                         # a word, a meal, a thing handed to a neighbour: its occupation goes on
    occ = load(data, bot)
    if running(occ) and v in SMALL:
        # any occupation goes on round a give, a meal, a put-away — the soul's own goal too (26.10 Железный Брод: Забава's
        # «хочу медная кирка 1 да» ended «сам взялся за другое (storeall)» when she only made room in her bag, and the
        # dispatcher gave her «впрок-рубка» two minutes later)
        return True
    if running(occ) and occ.get("by"):
        # The elder's goal stays on round its own order (30.10 Железный Брод №18: Велимир's `stop` while his body walked
        # for sticks, Мирослав's «поленница» — the goal was gone): the order goes, the body takes the goal up after it.
        print("(цель «%s» поставил(а) %s — она не снята: после этого приказа тело само вернётся к ней; снять — цель отказ "
              "'<почему>')" % (goal_words(occ), occ.get("by")))
        return True
    plain = running(occ) and not _watched(occ)
    if going(occ) or plain:
        # Its own goal that goes is not dropped for an order (2.7, 30.10 Железный Брод: own goals ended «сам взялся за
        # другое (stop|go|follow|ягоды)» in their first minutes, forty times): the order goes, the body takes the goal up
        # after it; a «stop» holds it a while (the body stands — a talk, a look round). Any other occupation the same
        # (03.11 «живые жители», шаг 1: an occupation ended by a «сходить посмотреть» left the body standing after the
        # goto, 30–47 % of the day empty — the soul's order goes, then the occupation's next step by itself).
        what, quit_, a, it = ("цель «%s»" % goal_words(occ), "хочу стоп", "а", "ней") if not plain else (
            "занятие «%s»" % occ.get("what"), "занятие стоп", "о", "нему")
        if v in STOP_VERBS:
            stamp, until = occ.get("started"), round(time.time() + HOLD_STOP)
            update(data, bot, lambda o: o.__setitem__("holdUntil", until) if running(o) and o.get("started") == stamp
                   else False)
            print("(%s идёт — не снят%s, тело постоит %d с и вернётся к %s само; бросить — %s)" % (
                what, a, HOLD_STOP, it, quit_))
        else:
            print("(%s идёт — не снят%s: после этого приказа тело само вернётся к %s; бросить — %s)" % (what, a, it, quit_))
        return True
    stop(data, bot, "сам взялся за другое%s" % (" (%s)" % verb if verb else ""))
    return True


# ---- Interrupting an occupation for urgent work ----
# A new thing breaks off the soul's own goal that goes (began or moved a step lately: the stall watch) only when it is
# urgent — hungry or hurt and it is food, or the soul says срочно=да — or a link of the goal's own chain (a change of
# approach). Else the goal is carried on and the new one waits: it begins by itself when the goal is over. A rest (сон,
# отдых, у костра) goes as before, and so does the elder's word; a goal that stands may be left at once.
SWITCH_FRESH = 600          # seconds: a goal that began or moved a step this lately goes
HOLD_STOP = 60              # seconds a `stop` holds an occupation that goes (the body stands: a word, a look round), then
                            # it goes on (03.11: 180 s stood after every stop; a talk is a turn of the soul, under a minute)
STOP_VERBS = {"stop", "стоп"}
FOOD_OCC = ("рыбалка", "охота", "ягоды", "грибы", "мёд", "корни", "собирательство", "сад", "готовка", "ужин", "поделиться")
YES_WORDS = ("да", "yes", "1", "true", "срочно")


def going(occ, now=None):
    """An own goal of the trees (not the elder's) that goes: begun or moved a step within SWITCH_FRESH."""
    if not _watched(occ) or occ.get("by"):
        return False
    now = time.time() if now is None else now
    w = (occ.get("detail") or {}).get("watch") or {}
    return now - max(_num(occ.get("started")), _num(w.get("progT"))) < SWITCH_FRESH


def urgent_for(data, bot, key):
    """Why occupation key may break off a goal that goes now, in words, or None: hungry and it is food, hurt."""
    import lifetree
    body = _read(os.path.join(data, "claudebots", str(int(bot)), "state.json")).get("bot") or {}
    f, hp = lifetree.share(body), lifetree.hp_share(body)
    if key in FOOD_OCC and f is not None and f < lifetree.SAT_FEED:
        return "голод"
    if hp is not None and hp < lifetree.HP_HURT:
        return "ранен(а)"
    return None


def keeps(data, bot, cur, e, arg, minutes, why, kv, now):
    """The soul's new occupation while its own goal goes: words of the goal carried on (the new one waits for it in
    «потом», goals.py), or None — the new one goes now. Someone else's request (goals.asker: «для=<кто>», or the one who
    spoke to it a moment ago) breaks it off only in trouble, for one close to it or for a good deal (goals.excuse) — its
    «срочно=да» alone does not (03.11 «жители как игроки»: «сначала доделаю»; Смоллвиль's residents dropped their own for
    every request)."""
    if not going(cur, now) or e["key"] in REST_KEYS:
        return None
    import goals
    who = goals.asker(data, bot, kv, now)
    exc = goals.excuse(data, bot, who, now) if who else None
    urgent = str((kv or {}).get("срочно") or "").strip(" '\"").lower() in YES_WORDS
    if urgent and who and not exc:
        urgent = False                      # (another's «срочно» with no trouble, no bond, no deal: after the goal)
    if urgent or urgent_for(data, bot, e["key"]):
        return None
    if e["key"] == "цель":
        tid, _ = goal_arg({"arg": arg})
        seen = ((cur.get("detail") or {}).get("watch") or {}).get("seen") or {}
        if arg == cur.get("arg") or tid in seen:
            return None                     # the same goal again, or a link of its own chain: a change of approach
    k = goals.add_later(data, bot, dict(what=e["key"], arg=arg, minutes=minutes, why=why, **{"for": who},
                                        src="просьба" if who else "сам"), now)
    step = watch_words(cur, now)
    new = e["key"] + (" " + arg if arg else "")
    return ("не бросаю цель «%s» — она идёт%s; «%s»%s — в «потом» (%d-м), начнётся само, когда она кончится. %s"
            "бросить цель — хочу стоп" % (
                goal_words(cur), " (%s)" % step if step else "", new, " для %s" % who if who else "", k,
                ("Это %s (%s) — можно и сразу: занятие %s срочно=да; " % (exc, who, new)) if exc else
                ("Сразу — только в беде, ради близкого или выгодной сделки (у %s не то); " % who) if who else
                "Срочно — занятие %s срочно=да; " % new))


def start_then(data, bot, got, now=None, ctx=None, said=None):
    """The goal is over: what waited for it begins — the occupation of an old file (its one «then»), else the first of
    «потом» that begins now (goals.start_next: asked for meanwhile, promised, the day's plan). The new occupation, or None;
    an item of «потом» that would not begin for good — its words appended to said."""
    then = (got or {}).get("then") or {}
    if not then.get("what") or BY_KEY.get(then["what"]) is None:
        try:
            import goals
            it, words = goals.start_next(data, bot, ctx=ctx, now=now)
        except Exception:      # noqa: BLE001 — «потом» unreadable: the body is free, as before
            return None
        if words and said is not None:
            said.append(words)
        return load(data, bot) if it is not None else None
    now = time.time() if now is None else now
    minutes = int(_num(then.get("minutes"), MINUTES[1]))
    occ = dict(what=then["what"], arg=then.get("arg") or "", minutes=minutes, why=then.get("why") or "",
               started=round(now, 3), until=round(now + minutes * 60), status="running", result="", fails=0, done=0,
               detail={})
    if precheck(data, bot, BY_KEY[then["what"]], occ["arg"]):
        return None

    def fn(o):
        if running(o):
            return False
        o.clear()
        o.update(occ)
    return occ if update(data, bot, fn).get("started") == occ["started"] else None
