"""Part of macros.py (stage Д4, 28.11): the skill registry, bag and place helpers, help topics, status, scouting.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable

SKILLS = []         # (name, args, summary, category, func)
CATS = ["осмотр", "ходьба", "разговор", "дерево", "камень и земля", "инструменты", "еда", "ферма", "склад", "стройка",
        "деревня", "торговля"]


FREE_SKILLS = set()     # skills of words only (look, read, write a note or a plan): no job of the body


def skill(name, args, summary, cat, free=False):
    """free=True: the skill moves no body (it reads, prints or writes words) — bot.py lets it through while the routine
    is at a job, as handles with body=False (10.11 осмотр команд №1: `план` was held back from the residents asked
    for it every morning)."""
    def deco(f):
        SKILLS.append((name, args, summary, cat, f))
        if free:
            FREE_SKILLS.add(name)
        return f
    return deco


def names():
    return {s[0]: s for s in SKILLS}


def free_names():
    """The skills bot.py never holds back (see skill(free=True))."""
    return set(FREE_SKILLS)


class Fail(Exception):
    pass


# ---- plumbing ----

def parse(argv):
    """Words and key=value pairs (values converted as ctl.py does)."""
    words, kv = [], {}
    for a in argv:
        if "=" in a and a.split("=", 1)[0].isidentifier():
            k, v = a.split("=", 1)
            kv[k] = ctl.convert(v)
        else:
            words.append(a)
    return words, kv


def ask(order, timeout=30):
    """A quick question to the bot (find, stock, site...): its answer (state, text). Not news for the brain later."""
    oid = ctl.send(dict(order))
    ctl.mark_seen(oid)
    path = ctl.bot_path("events")
    _, offset = ctl.read_events(path)
    offset = max(0, offset - 20000)
    deadline = time.time() + timeout
    while time.time() < deadline:
        events, offset = ctl.read_events(path, offset)
        for e in events:
            if e.get("id") == oid and e.get("state") in ("ok", "done", "failed", "stopped", "rejected"):
                return e.get("state"), e.get("msg") or ""
        time.sleep(0.25)
    return None, "no answer in %d s" % timeout


def start(order, note):
    """A work the bot does now (in place of what it did; queue=true after it); its end wakes the brain."""
    oid = ctl.send(dict(order))
    print("начато: %s (итог придёт событием %s)" % (note, oid))
    return oid


def plan_file(name):
    """A plan of the bot's plans folder by its name (architect.py writes them), or None."""
    folder = os.path.join(os.path.dirname(ctl.bot_path("in")), "plans")
    return jsonio.read(os.path.join(folder, str(name) + ".json"))


def dig_step(plan, name):
    """The dig before a plan's build (a cellar's stair and pit), or None: what the plan itself builds there is kept, so
    a second build after a half of it never digs its own walls out again (keep= of the plan's blocks)."""
    if not (plan or {}).get("dig"):
        return None
    codes = sorted({str(c[3]) for c in plan.get("cells") or [] if len(c) > 3}
                   | {str((plan.get("door") or {}).get("code") or "")} - {""})
    step = {"do": "dig", "plan": name}
    if codes:
        step["keep"] = "|".join(codes)
    return step


def with_dig(order):
    """An agent's own `build plan=NAME` of a plan with a pit (12.11 «Проба» e29: Ярополк drew a cellar dry=true, then
    `build plan=cellar-13496` from the ground — 5 of 54 laid, the floor 4 below him out of reach): the dig first, the
    build after it, one order. Any other order as it is."""
    if order.get("do") != "build" or not order.get("plan") or order.get("cells") or order.get("box"):
        return order
    dig = dig_step(plan_file(order["plan"]), order["plan"])
    if not dig:
        return order
    return chain([dig, dict(order)], "котлован, потом стройка %s" % order["plan"])


MEAL_SKIP = {"id", "do", "workplace", "workplaceSpec", "ifidle", "queue", "n", "pos", "x", "y", "z", "firepit"}


def meal_release(steps):
    """The steps with the record of an old meal let go first when it would hold this one: the mod answers a meal that differs
    from the pot left unfinished at the fire (other slots, servings: «каша: 1 порц.» after «2 порц.») «unfinished work at meal;
    finish it, or let it go» (Workplaces.cs) — and so every stew after it (15.11 «Проба» Путята: «каша» ×8 in 5 minutes,
    `stop` helped for one try). The record only; what is in the pot is the next meal's to deal with."""
    first = next((i for i, st in enumerate(steps or []) if isinstance(st, dict) and st.get("do") == "meal"), None)
    if first is None:
        return steps
    try:
        import workplaces
        rec = workplaces.memory(ctl.data_path(), me()["id"]).get("meal") or {}
        if rec.get("phase") not in ("working", "interrupted"):
            return steps
        old = json.loads(rec.get("signature") or "{}")
        old.pop("do", None)
        new = {k: v for k, v in steps[first].items() if k not in MEAL_SKIP}
        if old == new:
            return steps                    # the same meal again: it goes on with the pot as it is
    except Exception:      # noqa: BLE001 — no ledger read: the steps as they were
        return steps
    return list(steps[:first]) + [{"do": "workplace", "action": "release", "name": "meal", "optional": True}] + list(steps[first:])


def chain(steps, label, queue=False):
    steps = meal_release(steps)
    order = {"do": "seq", "steps": steps, "label": label}
    if queue:
        order["queue"] = True
    return order


def state():
    return ctl.read_json(ctl.bot_path("state")) or {}


def me():
    return ctl.bot_entry()


def board():
    """The board of the bot's own place: its village, or the player's base (village.view)."""
    return village.view(village.load(ctl.data_path()), bot=me()["id"])


def member():
    return board()["members"].get(str(me()["id"]), {})


def bot_pos():
    s = state()
    b = s.get("bot") or {}
    return b.get("pos") or s.get("lastPos")


BAG_SLOTS = [("basket-", 3), ("backpack-normal", 6), ("backpack-sturdy", 8), ("hunterbackpack", 4), ("linensack", 5),
             ("miningbagsturdy", 14), ("miningbag", 12)]       # (as routine.BAG_SLOTS)
LEDGE = 4           # a find this far up or down from the bot's feet lies on a ledge or down a drop (the mod's EdgeGuard: 4)


def bag_slots(code):
    """Places one worn bag adds: by the longest prefix that fits (a miningbagsturdy is not a miningbag too; routine.bag_slots)."""
    c = str(code or "").split(":")[-1]
    fits = [(len(pre), n) for pre, n in BAG_SLOTS if c.startswith(pre)]
    return max(fits)[1] if fits else 0


def bag_room():
    """Free places in the bag: 16 of the body and those of the baskets and backpacks worn, less the places taken."""
    b = state().get("bot") or {}
    extra = sum(bag_slots(g) for g in b.get("gear") or [])
    return max(0, 16 + extra - len(b.get("bag") or []))


def bag_items(s=None):
    """[(code, n)] of the bag and the hands (s: a state already read — another bot's, by its number)."""
    from carried import hand_stack
    b = ((s if s is not None else state()).get("bot") or {})
    out = []
    for i in b.get("bag") or []:
        out.append((i.get("code"), i.get("n", 1)))
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out.append((v["code"], v.get("n", 1)))
    return out


def count_in_bag(part):
    return sum(n for c, n in bag_items() if c and part in c)


def dist(a, b):
    return geom.flat(a, b)


def place(words, kv=None):
    """A named place → ([x, y, z] or [x, z]), its name. Raises Fail."""
    if not words and isinstance(kv, dict) and kv.get("x") is not None and kv.get("z") is not None:
        # x= z= [y=] as the orders write it (18.10 e228: Богумила's «go x=504739 z=515026» was «куда?»)
        try:
            v = [float(kv["x"]), float(kv["y"]), float(kv["z"])] if kv.get("y") is not None else [float(kv["x"]), float(kv["z"])]
            return v, "точка"
        except (TypeError, ValueError):
            pass
    if not words:
        raise Fail("куда? home, store [N], plot [N], center, имя игрока или x,z")
    w0 = str(words[0]).lower()
    rest = words[1:]
    b = board()
    m = b["members"].get(str(me()["id"]), {})
    if isinstance(words[0], list):
        return words[0], "точка"
    # x z / x y z with spaces, as a player writes them (25.10 Железный Брод: Милава's «go 512123 513829» was taken for a
    # player «512123» — «no such player or bot in the world»)
    nums = " ".join(str(w) for w in words).replace(",", " ").split()
    if len(nums) in (2, 3) and all(re.match(r"^-?\d+(\.\d+)?$", t) for t in nums):
        return [float(t) for t in nums], "точка"
    if re.match(r"^-?\d+(\.\d+)?,-?\d+", w0):
        v = [float(x) for x in w0.split(",")]
        return v, "точка"
    if w0 in ("home", "дом", "домой"):
        if not m.get("home"):
            raise Fail("дом не записан на доске (village: home x,y,z)")
        return m["home"], "дом"
    if w0 in ("store", "склад", "stores", "склады"):
        st = b.get("stores") or []
        if not st:
            raise Fail("складов на доске нет (village store add x,y,z «что»)")
        if rest and str(rest[0]).isdigit():
            s = next((s for s in st if s["id"] == int(rest[0])), None)
            if not s:
                raise Fail("нет склада %s" % rest[0])
        else:
            # The nearest store one walks to — not a vessel in the cellar behind its lid (19.11 and 20.11 «Проба» e245:
            # Гостомысл's `go store` from the east led to the cellar's corner 47837 109 61010, eight times in an hour; down
            # there he was walled in when a neighbour shut the lid).
            here = bot_pos()
            open_ = [s for s in st if not s.get("cellar") and not s.get("seal")] or st
            s = min(open_, key=lambda s: dist(s["pos"], here)) if here else open_[0]
        if (s.get("cellar") or s.get("seal")) and (s.get("seal") or village_cellar()):
            out = s.get("outside") or (village_cellar() or {}).get("outside")
            if out:
                # (by its number: to its lid's outside spot; in — the skills that open the lid and shut it behind)
                return list(out), "склад %s (%s) — у входа в погреб, внутрь не захожу: класть и брать — putaway, restock, getfood, crockstore, crockget (сами снимут заслонку и закроют за собой)" % (
                    s["id"], s.get("holds") or "разное")
        return s["pos"], "склад %s (%s)" % (s["id"], s.get("holds") or "разное")
    if w0 in ("plot", "участок"):
        plots = b.get("plots") or []
        if rest and str(rest[0]).isdigit():
            p = next((p for p in plots if p["id"] == int(rest[0])), None)
        else:
            p = next((p for p in plots if p.get("bot") == me()["id"]), None)
        if not p:
            raise Fail("нет такого участка")
        a = p["area"]
        return [(a[0] + a[2]) / 2, (a[1] + a[3]) / 2], "участок %s" % p["id"]
    if w0 in ("center", "центр", "деревня", "village"):
        c = b.get("center")
        if not c:
            raise Fail("я живу на базе игрока, а не в деревне: центра нет")
        return [c[0] + 0.5, c[1] + 0.5], "центр деревни"
    # Another village by its name: «go Смоляной Бор» — far off, by the translocators (s_go, metro_trip).
    wanted = " ".join(str(w) for w in words).lower()
    for v in village.load(ctl.data_path()).get("villages") or []:
        n = (v.get("name") or "").lower()
        if n and v.get("center") and (wanted == n or (len(wanted) >= 4 and n.startswith(wanted))):
            c = v["center"]
            return [c[0] + 0.5, c[-1] + 0.5], "посёлок «%s»" % v["name"]
    import places                        # its own places (ниточка `место`: кузня, яма — what a player showed it)
    p = places.find(ctl.data_path(), me()["id"], " ".join(str(w) for w in words))
    if p:
        return [p[0] + 0.5, p[1], p[2] + 0.5], "место «%s»" % " ".join(str(w) for w in words)
    import namedbuildings
    known = namedbuildings.find(ctl.data_path(), " ".join(str(w) for w in words), bot_pos())
    if known:
        return known
    return None, str(words[0])            # a player or a bot by name


def _soul_body():
    """This bot lives in the soul's mode (soul.py)."""
    try:
        import soul
        return soul.on(ctl.data_path(), ctl.bot_entry()["id"])
    except BaseException:      # noqa: BLE001
        return False


def not_others(h):
    """A store the body may pick by itself (a census row with pos): for a soul, not someone else's — its own, its place's
    commons, nobody's. Taking from another's chest is the soul's own choice (`take pos=…`, `restock … at=N`), and social.py
    tells it whose it was. For the others every store, as before."""
    try:
        if not _soul_body():
            return True
        import ownership
        data, me = ctl.data_path(), ctl.bot_entry()["id"]
        rel, _ = ownership.relation(data, ownership.owner_of(data, h["pos"], me), me)
        return rel != "other"
    except BaseException:      # noqa: BLE001
        return True


def store_for(part, anything=False):
    """A store of the board that keeps this (by its "holds" words), else None; anything: else a store of «разное»."""
    words = {
        "log": ("брев", "брёв", "лес", "дерев", "log"), "firewood": ("дров", "firewood"), "plank": ("доск", "plank"),
        "stone": ("кам", "stone"), "clay": ("глин", "clay"), "flint": ("кремн", "flint"), "drygrass": ("трав", "сено", "grass"),
        "seeds": ("семен", "seed"), "stick": ("палк", "stick"),
        # Food: into the clay vessels («еда: зерно, овощи, коренья»).
        "vegetable": ("овощ", "еда", "vegetable"), "grain": ("зерн", "злак", "grain"), "fruit": ("фрукт", "ягод", "еда", "fruit"),
    }
    keys = next((v for k, v in words.items() if k in part), (part,))
    stores = board().get("stores") or []
    for s in stores:
        h = (s.get("holds") or "").lower()
        if any(k in h for k in keys):
            return s
    # The vessels by the first store keep «разное» (10.10: 160 pine logs and 64 planks lay there while Тихон felled
    # trees and the signpost waited for planks): such a store is gone to, and the take looks in every store round it.
    for s in stores if anything else []:
        if "разн" in (s.get("holds") or "").lower():
            return dict(s, any=True)
    return None


def found(what, r=24, n=12, x=None, z=None, wood=None):
    """Blocks with `what` in their code near the bot (or round x, z): the mod's find, [(x, y, z, code)]. r up to 512
    (beyond 64 the mod looks chunk by chunk, loaded ones); wood= with what=tree: only that kind of tree."""
    o = {"do": "find", "what": what, "r": r}
    if n > 12:
        o["n"] = min(64, n)               # the mod gives the 12 nearest unless told
    if x is not None and z is not None:
        o["x"], o["z"] = x, z
    if wood:
        o["wood"] = wood
    st, msg = ask(dict(o), 25)
    # The mod asks again by itself while the place loads (18.10 e145, up to ~10 s): one more ask after that, not three
    if "not loaded" in (msg or ""):
        time.sleep(3)
        st, msg = ask(dict(o), 25)
    out = []
    for line in (msg or "").splitlines():
        m = re.match(r"^\s*(-?\d+) (-?\d+) (-?\d+) (\S+)", line)
        if m:
            out.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)))
    return out[:n]


TOOL_WORDS = items.tools("spear", "bow", "torch", "crude")
FOOD_WORDS = ("bread", "meat", "fish", "poultry", "berry", "fruit", "vegetable", "cheese", "meal", "porridge", "soup",
              "stew", "egg", "honey", "pie", "cooked", "bushmeat", "mushroom", "grain", "flour")


# ---- осмотр ----

@skill("skills", "", "этот список", "осмотр", free=True)
def s_skills(words, kv):
    import capabilities
    snapshot = state()
    by_cat = {}
    for name, args, summary, cat, _ in SKILLS:
        if not capabilities.supported(name, snapshot):
            continue
        by_cat.setdefault(cat, []).append("%s%s — %s" % (name, " " + args if args else "", summary))
    for cat in CATS:
        if cat in by_cat:
            print("[%s] %s" % (cat, "; ".join(by_cat[cat])))
    import handles
    mine = handles.mine()
    if mine:
        print("[ниточки] " + "; ".join("%s%s — %s" % (h["name"], " " + h["args"] if h["args"] else "", h["summary"])
                                       for h in mine))


# Questions that are no skill or order (15.10: Аве asked `help open` twice, got «нет такого умения» and told the player for
# an hour «команды открыть калитку у меня нет», standing by the gate her own walks had just opened and shut behind her).
GATES_HELP = (
    "Двери и калитки отдельной команды не нужно: когда идёшь (go, goto, любое дело с ходьбой), ходьба сама открывает "
    "дверь или калитку на пути и закрывает её за собой. Закрытая калитка после прохода — так и должно быть, это не "
    "препятствие. Загон с животными ходьба обходит, пока есть другой путь; когда дело внутри (корм, забой, сбор), "
    "она сама открывает калитку загона, входит и сразу закрывает за собой. "
    "Животных у калитки не ждёт. Кто выскочил — ходьба ведёт его обратно на "
    "верёвке; беглеца снаружи заводят приказом `lead` или `lead animal=<номер>` (нужна `rope` в сумке). `gates=false` — "
    "калитки загонов не открывать вовсе. Что за калиткой — `pathcheck x= z=` (строки door … pen gate) или `feed look=true`.")
HELP_TOPICS = {w: GATES_HELP for w in ("open", "открыть", "открой", "калитка", "калитки", "калитку", "дверь", "двери",
                                       "ворота", "gate", "gates", "door", "doors")}
# 14.10 22:46 Тихон в яме: «лестницы у меня в сумке, но ставить её в стенку не умею»; Гордей 23:06: «подашь ступень на 112»
# (смотритель e119). Выбираться ходьба умеет сама (Pits.cs): лестница из сумки к стене, ступени, подкоп.
PIT_HELP = (
    "Из ямы, шахты или тупика отдельной команды «поставить лестницу» не нужно: любая ходьба (go, goto, дело с ходьбой) "
    "сама выбирается наверх, как игрок, — ставит к стенке лестницу из сумки (ladder-stick-*), иначе вырубает ступени "
    "или подкладывает блок из сумки. Тело стоит на месте (`status`: stuck, или итог «no path») — `unstuck`: путь к дому "
    "или ближайшее место, откуда он открыт. Готовая лестница рядом — `climb dir=up`. Только если и `unstuck` ответил "
    "«no way out on foot» — дальше без чужой помощи не выйти: где стоишь (`status`) и что пробовано — игроку (`tell`).\n"
    "Уступ, скала, обрыв (итог «no path … walls or a drop», «stuck on the way»): та же ходьба сама ставит ступени из сумки, "
    "как игрок: на уступ 2–6 блоков — столбик под ноги (прыжок и блок), с обрыва 4–16 — столбик на краю, который разбирает "
    "под собой, спускаясь (блоки возвращаются в сумку). Блоки — земля, гравий, песок, булыжник, каменный блок, дорожный "
    "камень, брёвна; галька (stone-…) — предмет, не блок (8 гальки с глиной — 2 булыжника, craft). Без блоков ходьба сходит "
    "сама: назад по своим ступеням, снимая их, иначе накопает землю рядом, иначе вырубит спуск в краю обрыва у себя под "
    "ногами (как игрок; `unstuck` делает то же). Итог «I need N block(s)…» — только если ничего из этого нельзя: накопай "
    "(`dig`) там, где можно копать, или принеси и иди снова. Ступени не ставятся в домах, на "
    "дорогах и в чужих владениях. Свои ступени: `steps` — где стоят; `steps clean` — снять временные (в сумку); "
    "`steps keep` — оставить для всех. Постоянная лестница вместо столбика — `goto … steps=keep` (место, где ходят часто, "
    "получает её само после трёх переходов); не строить — `goto … steps=off`.")
# («яма» alone is the charcoal pit — the manual's «угольная-яма»: 23.10 census, «help яма» answered with getting out of one)
HELP_TOPICS.update({w: PIT_HELP for w in ("лестница", "лестницу", "лестницы", "ladder", "выбраться", "из ямы", "застряла",
                                          "застрял", "ступень", "ступени", "hole", "stuck", "steps",
                                          "уступ", "скала", "скалу", "обрыв", "столб", "столбик", "склон")})
# 15.10 Михаил: «снять заготовку с наковальни моей командой не получилось: наковальня не хранилище», «наковальню не снять: она
# рабочая, обычная раскопка её не отдаёт», «в справочнике нет рецепта скрепления частей наковальни» (смотритель e138, e139).
ANVIL_HELP = (
    "Наковальня, меха, сборка наковальни — приказы телу:\n"
    "- снять заготовку или слиток с наковальни: `take pos=x,y,z` (точка — сама наковальня; заготовка уходит в сумку, "
    "с рецептом и жаром в ответе). Продолжить ковку той же заготовки — снова `smith … recipe=<то же>`.\n"
    "- перенести пустую наковальню или меха: `relocate from=x,y,z to=x,y,z`; к горну — `relocate from=<меха> forge=<горн>` (свободную клетку рядом с горном код ищет сам, меха носиком к нему); под автомолот — `relocate from=<наковальня> "
    "helve=<основание молота>` (место под ударом код считает сам). Меха сами встают носиком к горну рядом с новым местом "
    "(`side=` — если горна нет). Заготовку с наковальни перед переносом снять. Обычный `dig` рабочее оборудование не трогает.\n"
    "- железная (метеоритная, стальная) наковальня из двух половин: `weldanvil [metal=iron] [at=x,y,z]` — основание "
    "раскаляется и ставится, сверху бура (powder-borax), раскалённый верх, 12 ударов молотом. Нужны обе выкованные "
    "половинки (smith … recipe=anvilpart-base-iron и recipe=anvilpart-top-iron), бура, молот, клещи и горн с мехами "
    "(раскаляет основание выше ~950 °C; второй горн рядом надёжнее: верх ждёт в нём раскалённым). Место `at=` — у горна верха, "
    "лучше назвать самому. "
    "`рецепт наковальня` — то же словами.\n"
    "- найти: `find what=меха` (bellows), `find what=автомолот` (helvehammerbase), `find what=наковальня`.")
HELP_TOPICS.update({w: ANVIL_HELP for w in ("наковальня", "наковальню", "наковальни", "anvil", "меха", "мехи", "bellows",
                                           "weldanvil", "сварка", "сварить", "автомолот")})
# («перенести», «перенос», «relocate» — a building's move now: the handle `перенести` (handles_build.MOVE_HELP, which
# names the anvil's help too); 19.11 «Проба» заказ 367: told «переносим» the woodshed, the resident read the anvil's text)
# 15.10 e130 Добрыня: «руду пока не дроблю, для этого у меня нет умения».
# 22.10 eng-kovka: Михаил's «craft what=nugget-nativesilver n=46» (46 chunks, as this said) made 48 nuggets of a dozen chunks
# and stopped — n counts the nuggets (CraftSkill); the rich, medium and poor chunks stayed in the bag.
# 15.11 «Проба» e126: Василиса, asked to grind 64 calcined flint, asked `help дробить`, read the ore text and told the elder
# «жернова дробят руду, не кремень» — the quern grinds flint powder, flour, salt, bone meal, lime (the game's grindingProps).
QUERN_HELP = ("Жернов (quern) мелет не руду, а то, у чего в игре есть помол: зерно → мука, галит → соль, кость → костная мука, "
              "известняк, мел, мрамор → известь, ОБОЖЖЁННЫЙ КРЕМЕНЬ (calcined-flint) → порошок кремня (powder-flint; из него с глиной "
              "делают огнеупорную глину, `help гончарное`). Руду жерновом не дробят — её дробят молотом (`help дробить`).\n"
              "- `grind what==calcined-flint [n=64] [quern=x,y,z]` — смолоть всё такое из сумки (знак `==` — именно этот код); "
              "`grind what=grain-spelt`, `grind what=halite`. Жернов — в 16 м (или `quern=x,y,z`; `building жернова` найдёт), тело "
              "само берёт нужное из ближних хранилищ, крутит (4 с на штуку) и забирает помол в сумку. За раз до 64 штук: больше — "
              "ещё приказ.\n"
              "- Просят смолоть то, что «уже лежит там»: сперва посмотри сама — `склады calcined-flint`, `где обожжённый кремень`, "
              "`around`; найдёшь — `grind`. «Нет» в сумке — ещё не «нет в деревне».")
ORE_HELP = ("(Это про руду. Кремень, зерно, соль, кость, известняк мелет жернов — `help жернов`.)\n"
            "Руда из жилы (кусок ore-poor|medium|rich|bountiful-<руда>-<порода>) дробится в самородки обычным крафтом с "
            "молотом. Вся руда металла из сумки — `craft what=nugget-nativesilver` БЕЗ n: все сорта (бедная, средняя, "
            "богатая, очень богатая) и все породы, пока руда не кончится. n= — это число САМОРОДКОВ, не кусков "
            "(`n=40` — дробить, пока не выйдет 40). Самородков с куска: у меди бедный 3, средний 4, богатый 5, очень "
            "богатый 7. Олово — nugget-cassiterite, свинец — nugget-galena, серебро — nugget-nativesilver. После — `bag`: "
            "кусков ore-…-<руда> не должно остаться. `рецепт nugget-<руда>` — то же словами.\n"
            "- Руда в ящике (много кусков) — `дробить [what=nugget-hematite] [from=x,y,z] [to=x,y,z]` одной командой: тело "
            "само берёт куски партиями (сколько сумка вместит вместе с самородками), дробит и сдаёт самородки в ящик, пока "
            "руда или место не кончатся; итог — одной строкой. Не take/craft/store по партии за ход.\n"
            "- Плавка `smelt metal=silver` без nuggets= плавит столько, сколько берут все пустые формы в 6 м от костра: "
            "форма слитка — 100 единиц = 20 самородков (одна пара форм — 2 слитка, 40 самородков). Тигель берёт больше "
            "(4 стопки, до 500 самородков = 25 слитков): `smelt metal=silver nuggets=160` плавит всё сразу, разливает по "
            "формам, вынимает остывшие слитки и доливает остаток (застыл в тигле — снова на огонь). Проще всего — "
            "`дело цель what=ingot-silver n=<сколько>`: сначала раздробит всю руду, потом плавит всё разом.")
# 26.10 «Железный Брод»: rot ×20 in the village's baskets of food (compost.py).
COMPOST_HELP = ("Гниль (rot) — не в короба с едой: тело само носит её в компост посёлка (compost.py) — в хранилище со "
                "словом «компост» на доске (`village store add x,y,z 'компост'`), иначе в бочку у огорода, иначе в "
                "компостную кучу у огорода (место найдёт само, кучей на землю, как игрок). Гниль из общих коробов с едой "
                "тоже уносит туда. В бочке 64 гнили запечатываются: через 480 игровых часов — 16 компоста; компост "
                "вынимается и идёт на огород (удобрение грядки, `fertilize what=compost`); ещё он — сырьё чернозёма "
                "(сетка: 4 компоста, 2 костной муки, 8 угольного порошка). Бочка — 4 доски и 4 палки, `build what=barrel` "
                "у огорода.")
HELP_TOPICS.update({w: COMPOST_HELP for w in ("компост", "гниль", "rot", "compost")})
# («руда» alone is the manual's «руда-жилы»; crushing has its own words)
HELP_TOPICS.update({w: ORE_HELP for w in ("дробить", "дроблю", "раздробить", "самородки", "nugget", "crush")})
HELP_TOPICS.update({w: QUERN_HELP for w in ("жернов", "жернова", "жернову", "жерновах", "жерновом", "quern", "смолоть", "молоть",
                                           "помол", "мелю", "подробить", "измельчить", "порошок", "powder-flint", "calcined-flint",
                                           "обожжённый кремень", "обожжённого кремня", "обожженный кремень", "обожженного кремня")})
# 15.10 e143 Михаил: `help quench`, `help закалка` — «нет такого умения»; сказал игроку «отдельного умения закалки для
# фалькса в моих командах нет» (приказ quench был, но в ORDERS.md только в приёмах, без своей строки).
QUENCH_HELP = (
    "Закалка и отпуск — приказ телу `quench` (help quench — подробно):\n"
    "- `quench what=<код> mode=power` — на эффективность (без глины); `mode=durability` — на прочность (огнеупорная глина "
    "в сумке); после каждой закалки отпуск `quench what=<код> temper=true`. Годится любая железная или стальная вещь, "
    "которую игра закаляет: головки, клинок фалькса bladehead-falx-iron, целые зубило, ножницы, ключ, лом, клещи.\n"
    "- Игрок просит сковать и закалить — одна команда, дальше код сам: `ковать фалькс железо закалка 4 на эффективность "
    "для Имя`, `ковать зубило железо закалка 2 для Имя` (фалькс игроки зовут и «фальц»).\n"
    "- Готовую вещь (фалькс уже на рукояти) игра не закаляет повторно: закаляют клинок до сборки.\n"
    "Инструменты целиком (что из чего, ковать, сумки) — `help инструменты`.")
HELP_TOPICS.update({w: QUENCH_HELP for w in ("закалка", "закалку", "закалки", "закалить", "закаливать", "отпуск",
                                            "temper", "фалькс", "фальц", "falx", "зубило", "chisel")})
# 18.10 «Инженер 4»: плодовые деревья и сады (orchardwork.py, src/Orchard.cs) — ниточка «сад».
FRUIT_HELP = (
    "Плодовые деревья (яблони, груши, вишни, персики, оливы…) — ниточка `сад` (help сад — всё о них):\n"
    "- плодоносят раз в год: зимой покой (набирают холод), весной цветут, потом завязи, спелые плоды держатся ≈9–12 дней;\n"
    "- плоды — с каждой ветки и листвы кроны: `сад собрать` (или `orchard act=pick box=…`), с земли достаётся почти вся крона;\n"
    "- черенок — ветка, срубленная ТОПОРОМ (нож не берёт): `сад черенки`; посадить в почву — `сад посадить` (приживается ≈4 из "
    "10, при 12 °C и теплее), привить на обрубок боковой ветки — `сад привить` (≈6 из 10);\n"
    "- сад — это зона «Сад» посёлка: `сад` — что в садах, `сад заложить` — новый сад у посёлка, `сад отметить x,z` — дикий; "
    "распорядок сам собирает спелое и досаживает пустые места;\n"
    "- найти деревья: «где плодовые деревья», «где яблоня».")
HELP_TOPICS.update({w: FRUIT_HELP for w in ("яблоня", "яблони", "яблоко", "яблоки", "груша", "груши", "вишня", "персик",
                                           "плоды", "фрукты", "фрукт", "черенок", "черенки", "прививка", "привить", "fruit",
                                           "orchard", "fruittree")})

@skill("help", "[тема|умение|приказ]", "справочник: без слов — его темы; тема — как это делается; умение или приказ — "
       "подробности по нему", "осмотр", free=True)
def s_help(words, kv):
    # 20.10 «Душа жителя»: the mechanics left the prompt for the manual (manual.py, manual/*.md). A skill, handle or order
    # keeps its own help; a topic of the same name or alias is named after it («см. также»); `help тема <имя>` — the topic.
    import manual
    words = [str(w) for w in words]
    if not words or (len(words) == 1 and words[0].lower() in manual.TOPIC_WORDS):
        print(manual.help_text())
        return
    if words[0].lower() in manual.TOPIC_WORDS:
        print(manual.get(" ".join(words[1:])) or manual.missing(" ".join(words[1:])))
        return
    phrase = " ".join(words)
    text = help_of(words[0])
    if text is None:
        print(manual.get(phrase) or manual.missing(phrase))
        return
    # «см. также» ends the last line, not a line of its own: a handle's help keeps its length (test_farm: ≤ 12 lines)
    also = [t for t in manual.find(phrase) if t != words[0]]
    same = manual.synonym_note(words[0])        # one way in for one aim (manual.SYNONYMS, 23.10 census)
    print(text.rstrip() + (" (см. также: %s)" % ", ".join("help " + t for t in also) if also else "") + (" " + same if same else ""))


def help_of(name):
    """The help of one skill, handle or order (or a question in HELP_TOPICS); None when the name is none of them."""
    if name.lower() in HELP_TOPICS:
        return HELP_TOPICS[name.lower()]
    import capabilities
    why = capabilities.unavailable(name, state())
    if why:
        return why
    sk = names().get(name)
    if sk:
        doc = (sk[4].__doc__ or "").strip()
        return "%s %s — %s%s" % (name, sk[1], sk[2], ("\n" + doc) if doc else "")
    import handles
    text = handles.help_line(name)
    if text:
        return text
    # An order of the mod: its lines in ORDERS.md (the bullet that names it and what is indented under it). A bullet
    # nested under a group counts too («Выпечка» → `water`, `grind`, `dough`: 10.11 осмотр команд №5, `help water` found
    # nothing) — then what is indented deeper than it.
    lines = open(os.path.join(HERE, "ORDERS.md"), encoding="utf-8").read().splitlines()
    out, depth = [], None
    for ln in lines:
        m = re.match(r"^(\s*)- (\[[МР/]+\] )?`%s[ `]" % re.escape(name), ln)
        if m:
            depth = len(m.group(1))
            out.append(ln.strip())
            continue
        if depth is not None:
            if ln.strip() and len(ln) - len(ln.lstrip()) > depth:
                out.append(ln)
            else:
                depth = None
    return "\n".join(out) if out else None


@skill("status", "", "я одной строкой: где, здоровье, сытость, работа, руки, главное в сумке, кто рядом", "осмотр", free=True)
def s_status(words, kv):
    print(status_line())


def status_line(bot=None):
    """The bot's own line: where, health, food, bag, who is near. bot: by its number, not by CLAUDEBOT_BOT — the
    service builds its agents' turns side by side in threads, and one environment for all gave a turn its neighbour's
    line (19.10 15:36 e356: four turns at once after a restart, Твердислав got Богумила's name and bag)."""
    s = ctl.read_json(ctl.bot_path("state", bot)) or {}
    b = s.get("bot")
    if not b:
        return "меня нет в мире (последний раз у %s)" % ctl.fmt_pos(s.get("lastPos"))
    bag = {}
    for c, n in bag_items(s):
        key = re.sub(r"-(north|east|south|west|ud|ns|we|free|snow)$", "", c or "?")
        bag[key] = bag.get(key, 0) + n
    top = sorted(bag.items(), key=lambda kv: -kv[1])[:10]
    near = ["%s %sм" % (p["name"], int(p.get("dist", 0))) for p in s.get("players", []) if p.get("dist", 999) < 64]
    c = village.view(village.load(ctl.data_path()), bot=int(bot or me()["id"])).get("center")
    at = b.get("pos")
    if c and at:
        near.append("центр деревни %sм" % int(dist(at, c)))
    import efficiency           # how many places, which bags are worn (the places the mod itself counts)
    import foodbudget           # the bag's food as a store in satiety, not a list of things (e400)
    food = foodbudget.bag_words(bag_items(s))
    # The body as it is, not as the agent supposes (22.10 e451: Клод «я уже спустился, стою на y=109» swimming at 109
    # with no bank to climb out on).
    body = " (плыву в воде)" if b.get("swimming") else ""
    return ("%s у %s%s, hp %s/%s, еда %s/%s, %s; сумка (%s): %s%s; %s; рядом: %s; %s" % (
        b.get("name"), ctl.fmt_pos(b.get("pos")), body, b.get("hp"), b.get("hpMax"), b.get("sat"), b.get("satMax"),
        "занят: " + b["task"] if b.get("task") else ("гуляю" if b.get("idle") == "stroll" else "свободен"),
        efficiency.bag_brief(efficiency.capacity(b)),
        ", ".join("%s×%s" % kv for kv in top) or "пусто", " (ещё %d видов)" % (len(bag) - 10) if len(bag) > 10 else "",
        food or "своей еды в сумке нет", ", ".join(near) or "никого", s.get("date", "")))


@skill("bag", "", "всё в сумке и руках", "осмотр", free=True)
def s_bag(words, kv):
    # A half-forged piece says what it is becoming and how hot (15.10 e138 Михаил looked for «заготовку верха» in 16 m
    # while it lay in his own bag as «workitem-iron»).
    from carried import hand_stack
    b = (state().get("bot") or {})
    rows = list(b.get("bag") or []) + [v for v in (hand_stack((b.get("hands") or {}).get(h)) for h in ("right", "left")) if v]
    out = []
    for i in rows:
        code = str(i.get("code") or "").split(":")[-1]
        extra = []
        if i.get("shaping"):
            extra.append("заготовка: " + str(i["shaping"]))
        if isinstance(i.get("temp"), (int, float)) and i["temp"] >= 100:
            extra.append("%d °C" % i["temp"])
        # A bush cutting's traits and its place, as the game's tooltip tells them: two blackberry cuttings told apart and
        # the bad one dropped by its place (21.10 20:43 e430: Клод «различить черенки ежевики в сумке не могу», dropped both).
        if i.get("traits") or code.startswith("fruitingbushcutting-"):
            import bushes
            extra.append(bushes.traits_ru(i.get("traits") or []))
            if i.get("slot") is not None:
                extra.append("место %s: drop slot=%s" % (i["slot"], i["slot"]))
        out.append("%s×%s%s" % (code, i.get("n", 1), " (%s)" % ", ".join(extra) if extra else ""))
    print(", ".join(out) or "пусто")


@skill("around", "[r=24]", "что вокруг для дела: деревья, камень, глина, вода, трава (бот сходит и посмотрит)", "осмотр")
def s_around(words, kv):
    st, msg = ask({"do": "survey", "r": int(kv.get("r", 24))}, 90)
    print(msg if st else "нет ответа: " + msg)


def round_ridge(here, p, steps):
    """Hops up on a ridge the walk does not climb, on the straight line between two low places (18.10 e226: Богумила's
    hops to the centre at 504750 128 515003, 504768 128 514984… over the gravel ridge, «no path» at each; Вышата walked
    round it at 112–117): the way round over the terrain snapshot (ridge.low_way, a block up a step), else each such hop
    moved aside to low ground. The last step (the goal) stays as it is."""
    import ridge
    import walking
    if not steps or not bot_pos() or len(here) != 3:
        return steps
    data = ctl.data_path()
    x, z = int(p[0]), int(p[-1])
    end_y = p[1] if len(p) == 3 else ridge.ground(data, x, z)
    ref = max(v for v in (here[1], end_y) if v)
    # Water on the hops' line, the goal on land: round it on foot too, not swum across (27.10 Железный Брод: Будимир's
    # hops between the garden and the maples west went over the big lake — «swam 21 m of it; I am swimming there»).
    swim = None if ridge.wet(data, x, z) else ridge.swim_on(data, [[here[0], here[-1]]] + [[st["x"], st["z"]] for st in steps])
    if swim or any("y" not in st and ridge.high(data, st["x"], st["z"], ref, rise=ridge.HOP_RISE) for st in steps[:-1]):
        way = ridge.low_way(data, here, [x, z], [b["rectangle"] for b in walking.load_buildings(data)])
        if way and len(way) <= 38:
            steps = [dict(do="goto", x=q[0], z=q[1], near=3.0) for q in way[:-1]] + steps[-1:]
            print(("в обход воды у %d %d: %d точек" % (swim[0], swim[1], len(way))) if swim else "в обход гряды: %d точек" % len(way))
        elif swim:
            print("через воду у %d %d: посуху пути не нашлось (снимок местности) — часть пути вплавь" % tuple(swim))
    prev = here
    for st in steps[:-1]:
        if "y" not in st:
            st["x"], st["z"] = ridge.detour(data, prev, [x, z], [st["x"], st["z"]], ref)
        prev = [st["x"], st["z"]]
    return steps


def load_ahead(steps):
    """The land of a walk's hops asked to load ahead (a find with once=true: the mod answers at once, loading it) — once for
    each chunk of the land, not for each hop in it (e309: 12 «part of that area is not loaded» in 3 s from Нарам's walks,
    taken by the overseer for a loop), and three of them at most — a third of the way, two thirds and the end (19.10 e320:
    a walk of 200 m still asked 12 times in 3 s); the hops load the rest as they go. 20.10 e399: the scout asked for each of
    its hops (up to 39) — 10–14 «not loaded» before each scout of Твердислав and Богумила, «find ×11 ПЕТЛЯ»."""
    chunks = []
    for st in steps:
        if "x" not in st or "z" not in st:
            continue
        chunk = (int(st["x"]) // 32, int(st["z"]) // 32, st)
        if not any(c[:2] == chunk[:2] for c in chunks):
            chunks.append(chunk)
    if len(chunks) > 3:
        chunks = [chunks[len(chunks) // 3], chunks[2 * len(chunks) // 3], chunks[-1]]
    for _cx, _cz, st in chunks:
        ask({"do": "find", "what": "log", "r": 2, "x": int(st["x"]), "z": int(st["z"]), "once": True}, 10)
    return len(chunks)


@skill("scout", "<x,z> [r=32]", "дойти до места и осмотреться (survey): что там есть и где ближайшее", "осмотр")
def s_scout(words, kv):
    p, name = place(words, kv)
    if p is None:
        raise Fail("scout x,z")
    x, z = int(p[0]), int(p[-1])
    import walking
    here = bot_pos()
    if not here:
        raise Fail("для разведки нужно находиться в мире")
    try:
        points = walking.waypoints(here, p, walking.load_buildings(ctl.data_path()))
    except walking.RouteError as exc:
        raise Fail("scout: " + str(exc))
    if len(points) > 39:
        raise Fail("разведка дальше 39 перегонов: выбери промежуточную точку")
    try:
        # A dangerous beast met that way lately (beastwatch.py): said, not refused — going there armed is its own choice.
        import beastwatch
        beast = beastwatch.on_way(ctl.data_path(), here, [x, z])
        if beast is not None:
            print("осторожно: на пути %s — копьё в руку (`equip what=spear`) или другой дорогой"
                  % beastwatch.words(ctl.data_path(), beast, here))
    except Exception:      # noqa: BLE001
        pass
    # Every leg is required. A failed approach must never be reported as a
    # successful survey of the destination from the bot's previous location.
    steps = round_ridge(here, p, [dict(do="goto", **point) for point in points])
    load_ahead(steps)
    steps.append({"do": "survey", "x": x, "z": z, "r": int(kv.get("r", 32))})
    return chain(steps,
                 "разведка у %d %d" % (x, z))


@skill("building", "<слово|x,z|место> [r=6]", "осмотреть постройку: подвал и комнаты под землёй с входами (люк, лестница, "
       "ступени, дверь), жернова, вал, ветряк, горн, двери, хранилища и что в них", "осмотр", free=True)
def s_building(words, kv):
    # 13.10: «нужно дать агентам инструменты для поиска, чтобы они могли сами находить такие вещи» — Аве искала
    # мельницу и подвал под ней и просила игрока показать. The point: a place (x,z, store, plot, own places) or a word
    # for find (ctl.find_word: мельница → windmillrotor, жернова → quern…); the scan round it is read by lookaround.py.
    if not words:
        raise Fail("building <слово|x,z|место>: мельница, жернова, горн, наковальня, сундук, люк… или x,z")
    import lookaround
    import stocks
    here = bot_pos()
    p, why = place(words)
    if p is None:
        w = " ".join(str(x) for x in words)
        code = ctl.find_word(w)
        hits = found(code, r=int(kv.get("find_r", 64)), n=1)
        if not hits:
            raise Fail("«%s» (%s) в 64 м не нашлось — подойди ближе (go, scout) или дай x,z" % (w, code))
        x, y, z, c = hits[0]
        p, why = [x, y, z], "%s у %d %d %d" % (c, x, y, z)
    x, z = p[0], p[-1]
    y = p[1] if len(p) == 3 else (here[1] if here else 115)
    # The ground the bot walks on, when it is near: a windmill's rotor stands 14 blocks over it (13.10 the first try
    # scanned the tower from y 116 up and saw no cellar), and the scan reaches 13 below it for one.
    if here and math.hypot(here[0] - x, here[-1] - z) <= 64:
        y = here[1]
    box = lookaround.box_round(x, z, y, r=int(kv.get("r", 6)))
    st, msg = ask({"do": "scan", "box": box}, 30)
    for _ in range(3):
        if "not loaded" not in (msg or ""):
            break
        time.sleep(3)                       # the mod loads the place on the first ask
        st, msg = ask({"do": "scan", "box": box}, 30)
    if st not in ("ok", "done"):
        raise Fail("скан не вышел: %s" % (msg or "")[:200])
    try:
        rows = stocks.holdings()
    except Exception:      # noqa: BLE001
        rows = []
    print(("Точка: %s. " % why) + lookaround.describe(msg, here, rows))


@skill("copperscout", "x,z [r=96]", "сходить туда и поискать куски меди на земле: подобрать (самородки), место запомнится в находках", "камень и земля")
def s_copperscout(words, kv):
    # Winter (11.10): the shallows freeze, panning stops; copper comes from the bits lying over surface deposits.
    p, name = place(words)
    if p is None:
        raise Fail("copperscout x,z")
    x, z = int(p[0]), int(p[-1])
    found("log", 2, 1, x, z)            # the place loaded first (as scout)
    # In hops of ~45 blocks: a walk of 200 at once finds no path (11.10: «no path to 505345 126 507828», the look round
    # was then at home); a hop that finds none is skipped, the next one tried.
    here = bot_pos() or [x, 0, z]
    d = dist([here[0], here[-1]], [x, z])
    hops = max(1, int(d // 45))
    steps = [{"do": "goto", "x": int(here[0] + (x - here[0]) * k / hops), "z": int(here[-1] + (z - here[-1]) * k / hops),
              "near": 10, "optional": True} for k in range(1, hops + 1)]
    for st in steps[:-1]:
        # Every hop's land asked for once, so the mod loads it while the bot walks the hops before it (unloaded, its
        # height is not known: «no path to … 1 …»).
        ask({"do": "find", "what": "log", "r": 2, "x": st["x"], "z": st["z"]}, 10)
    # Every ore lying round there remembered (tin for bronze, lead…: the finds), the copper picked up. A mod since 11.10
    # looks 128 m round over the land itself (Ores.cs SurfaceBits); an older one takes 48 at most.
    r = int(kv.get("r", 96))
    return chain(steps + [{"do": "ores", "what": "all", "take": False, "r": r, "optional": True},
                          {"do": "ores", "what": "copper", "take": True, "r": r}], "медь у %d %d" % (x, z))
