"""Нужды деревни — единый источник «чего деревне не хватает» (Д5, шаг 3 «одни нужды», 29.11.2026; docs/d5-one-chooser.md).

Каталог NEEDS: нужда → её занятие (key, arg) → проверка (ctx → слова нужды или None) — те же ~28 проверок `_n_*`
(еда, посуда, растопка, склады, огород, стройка, доска, впрок, разведка…) для слоя работы (worklayer.py), меню дел души
(idlemenu.py), старосты (village_elder.py), замыслов (aims.py) и прочих. Здесь же общие помощники: `doable` /
`doable_why` (сухой первый взгляд занятия), `_taken` (нужда у соседа), `_village_count`, `_food_days`, `VILLAGE_WIDE`,
`remember_goal` (своя цель, прерванная ночью), `lifetree_kit`.

Прежний выбор «диспетчера» (look/choose, журнал dispatcher.jsonl, dispatcher-off.json, флаг village.json → dispatcher)
убран 29.11.2026: он был выключен везде. Работу выдаёт слой работы; без него — собственный выбор агента и меню дел.
Модуль назывался dispatcher.py; тег how=«диспетчер» остался только в старых файлах occupation.json (HOW).
"""
import thresholds
import re
import time

FOOD_LOW = thresholds.FOOD_DAYS_FIRST       # 3.0 days of food = foodbudget ALARM_DAYS: under this, food first
COOK_RAW = 3                # raw meat or fish in its bag: it cooks
SEEDS_RX = r"^seeds-"
MEAT_RAW_RX = r"^(redmeat|bushmeat|poultry)-raw$|^fishraw-|^fish-raw$"
HOW = "диспетчер"           # the old dispatcher's occupation tag (kept: old occupation.json files carry it)


def _routine():
    import routine
    return routine


def _occ():
    import occupation
    return occupation


# ---- what the village needs ----

def _food_days(ctx):
    import commonboard
    return commonboard.food_days(ctx)


def _village_count(ctx, rx):
    R = _routine()
    try:
        stored = R.stored(ctx, rx) or 0
    except Exception:      # noqa: BLE001
        stored = 0
    return stored + sum(ctx.count(rx, r) for r in ctx.residents())


def _garden(ctx):
    return [p for p in ctx.view.get("plots") or [] if "огород" in str(p.get("purpose") or "")]


def _cellar_open(ctx):
    cel = (ctx.view.get("done") or {}).get("cellar")
    return not (isinstance(cel, dict) and cel.get("state") == "sealed")


def _food_low(ctx):
    d = _food_days(ctx)
    return d is not None and d < FOOD_LOW, d


# need id, its occupation (key, arg), its check (ctx → words of the need or None), the parts it is first for, only its own
# (the need is in this resident's bag: no one else takes it)
def _n_errand(ctx):
    import errands
    return "открытое поручение" if errands.pending(ctx.data, ctx.id) else None


def _n_food(kind):
    def check(ctx):
        low, d = _food_low(ctx)
        return "еды в деревне на %.1f дн." % d if low else None
    return check


def lifetree_kit(ctx):
    """The pot and a bowl in its bag, or in the village's stores (lifetree.kit_at_hand)."""
    import lifetree
    return lifetree.kit_at_hand(ctx)


def _n_cook(ctx):
    k = ctx.count(MEAT_RAW_RX)
    stock = 0
    if k < COOK_RAW:
        # Raw meat, fish or grain in the stores and a pot in the village, the food short of FOOD_COOK days: cooked into
        # meals before it spoils (02.11 голод ×1, пакет 2: a meal feeds half again the roast and holds the hunger off)
        # (the pot and a bowl in its bag or in the stores: a neighbour carrying the village's pot is the cook — this one
        # would only roast the stores' raw)
        d = _food_days(ctx)
        if d is None or d >= FOOD_COOK or not lifetree_kit(ctx):
            return None
        try:
            import crafttrees
            stock = crafttrees.stored_count(ctx, STEW_STOCK_RX)
        except Exception:      # noqa: BLE001
            stock = 0
        if stock < COOK_STOCK:
            return None
    import villagefood
    if len(villagefood.cooks(ctx)) >= villagefood.FIRES:
        return None                         # the fire is a neighbour's now (25.10: three at one fire, «the fire is taken»)
    if stock:
        return "на складе сырого мяса, рыбы и зерна ×%d — сварить блюда в котелке" % stock
    if lifetree_kit(ctx):
        return "в сумке сырое ×%d — сварить в котелке, что пойдёт, остальное пожарить" % k
    return "в сумке сырое ×%d — пожарить у очага" % k


# The village's pot and bowls (02.11 голод ×1, пакет 2; docs/food-survival.md §5: «глиняный котелок + 4 миски с первых
# дней», not only the supper's hostess of the roles' routine): none in the bags and the stores — the tree «посуда» (a pot
# and three bowls, one pit kiln: crafttrees.py); a pot but bowls fewer than BOWLS_LOW — bowls.
POT_ANY = r"^claypot-[a-z]+-(fired|cooked)$"
BOWL_ANY = r"^bowl-[a-z]+-(fired|meal)$"
BOWLS_LOW = 2
BOWLS_MORE = 4              # bowls formed at once when the pot is there (four quarter pieces: one kiln)
FOOD_COOK = thresholds.FOOD_DAYS_COOK       # 5.0 days of food under which the stores' raw things are cooked into meals
COOK_STOCK = 4              # raw pieces (or grain) in the stores worth a cooking
STEW_STOCK_RX = r"^(redmeat|poultry|fish)-raw$|^grain-[a-z]+$"


def _goal_running(ctx, *tids):
    """A neighbour at the goal of one of these trees now (its occupation «цель» by the work layer or its own `хочу`)."""
    occ = _occ()
    for r in ctx.residents():
        if r == ctx.id:
            continue
        o = occ.load(ctx.data, r)
        if occ.running(o) and o.get("what") == "цель" and occ.goal_arg(o)[0] in tids:
            return True
    return False


DISHES_FED = thresholds.SAT_EAT             # 0.45: under this share of satiety a resident gets food first, not the dishes (lifetree.SAT_EAT)


def _n_dishes(ctx):
    if _goal_running(ctx, "посуда", "миска", "котелок"):
        return None
    try:
        b = ctx.body() or {}
        if b.get("sat") is not None and b.get("satMax") and float(b["sat"]) / float(b["satMax"]) < DISHES_FED:
            return None                     # a hungry one goes for food; a fed neighbour takes the dishes
    except (TypeError, ValueError):
        pass
    pots, bowls = _village_count(ctx, POT_ANY), _village_count(ctx, BOWL_ANY)
    if not pots:
        return ("в деревне нет котелка — котелок и миски: блюдо сытнее жарки и держит голод", "цель", "посуда*1")
    if bowls >= BOWLS_LOW:
        return None
    n = ctx.count(r"^bowl-[a-z]+-fired$") + BOWLS_MORE
    return ("котелок есть, мисок в деревне %d — слепить и обжечь %d" % (bowls, BOWLS_MORE), "цель", "миска*%d" % n)


KINDLING = 0.5              # share of the board's stock (commonboard.ITEMS) under which kindling for the fire is wanted


def _n_kindling(ctx):
    """Firewood and dry grass for the fire, in the village's stores (03.11 прогон ×1: 11 + 11 roasts failed «костёр не
    сложился» — no dry grass, no firewood — and the cook went to roast with empty hands): under KINDLING of the board's
    stock — the board's item (occupation «доска», commonboard.item_deeds), firewood first."""
    import commonboard
    for item, words in (("firewood", "дрова"), ("drygrass", "сухая трава")):
        row = next((r for r in commonboard.ITEMS if r[0] == item), None)
        if row is None:
            continue
        # peat in the stores is the fire's fuel as firewood is (12.11: peat first — the board's «торф» digs it)
        rx = r"^(firewood|peatbrick)$" if item == "firewood" else row[2]
        share = commonboard.shortage(ctx, rx, row[3], unknown=1.0)
        if share < KINDLING and commonboard.no_room(ctx, item) is None:
            return ("растопка у огня: %s — запас %.1f нормы" % (words, share), "доска", words)
    return None


BREAD_GRAIN = 8             # grain in the bags and stores worth a baking
BREAD_FOOD = thresholds.FOOD_DAYS_BREAD     # 6.0 days of food under which it is baked (grain keeps for months, bread for days)


def _n_bread(ctx):
    """Grain in the village and its quern and clay oven known (the census): bread — 300 a grain, a quarter more than in a
    porridge (docs/food-survival.md §2); only while the food is short of BREAD_FOOD days."""
    d = _food_days(ctx)
    if d is None or d >= BREAD_FOOD or _goal_running(ctx, "хлеб"):
        return None
    import crafttrees
    if crafttrees.bread_place(ctx) is None:
        return None
    k = _village_count(ctx, crafttrees.GRAIN)
    if k < BREAD_GRAIN:
        return None
    n = ctx.count(r"^bread-") + min(8, k)
    return ("зерна в деревне ×%d, жернова и печь есть — испечь хлеб" % k, "цель", "хлеб*%d" % n)


RAIN_RECENT = 6 * 3600      # rain felt in the village within this: the hearth's canopy is wanted


def _n_shelter(ctx):
    """The village's hearth in the open while it rains (or rained lately: a resident felt it — Senses.cs): a canopy over
    it (naves.py, the tree «навес над очагом»; 03.11: «дождь тушит костёр, а НПС его зажигают»)."""
    import naves
    h = naves.hearth(ctx)
    if not h or naves.hearth_roofed(ctx) or _goal_running(ctx, "навес над очагом"):
        return None
    seen = naves.rain_seen(ctx)
    if seen is None or seen > RAIN_RECENT:
        return None
    return ("дождь гасит очаг деревни (%d %d) — навес над ним" % (h[0], h[2]), "цель", "навес_над_очагом*1")


def _first_store(ctx):
    """No store of the village's own on its board at all (09.11 «Житница» №74: a new village, the only chests about a
    trader's camp — not ours; bags of 14–16 of 16 with berries and nowhere to put them, «чтобы рубить — сумка полна»):
    the first store is the need, before «full»."""
    return not ctx.view.get("stores") and getattr(ctx, "vid", None) is not None


def _n_box(ctx):
    if _first_store(ctx):
        full = "своего склада у деревни нет — первый склад"
    else:
        # full, or ahead of need: few places outside the vessels (15.11 «Проба» e139: the vessels' spare counted as room,
        # no new store while the bags stood full)
        full = _occ().stores_grow(ctx, getattr(ctx, "rt", None))[1]
    if not full:
        return None
    # what it is woven of, at hand or known where (25.10 Железный Брод: «короб» with no reed tops and none known — failed)
    # (a fired vessel in the bag too — it takes the food out of the baskets; 26.10 Железный Брод №7, storeput.py)
    # 14.11 the player («расширять склады — сундуки, кувшины-хранилища»): planks and nails for a chest, planks and a saw for
    # a crate, clay for a vessel (or one begun) — occupation.box_way, what the box occupation makes then
    carried = ctx.count(r"^(stationarybasket|chest-|trunk-|crate$|storagevessel-[a-z]+-fired$)")
    if not (carried
            or ctx.count(r"^(cattailtops|papyrustops)$") >= _occ().BOX_TOPS
            or _stored_box(ctx)
            or _box_way(ctx)):
        return None
    if not carried and ctx.count(r"^(cattailtops|papyrustops)$") < _occ().BOX_TOPS:
        try:
            import routine
            # (one free place takes all 24 tops: a stack of 64)
            if routine.bag_no_room(ctx, 1):
                # A full bag cannot take the tops it is woven of (26.11 «Проба» e13: Ярополк's «короб» ended «сумка полна —
                # верхушки класть некуда» while two neighbours had places free): a neighbour with room takes it
                return None
        except Exception:      # noqa: BLE001
            pass
    return "склады полны (%s)" % full


def _stored_box(ctx):
    """A store ready-made in the stores, or reed tops enough for one there with the bag's (occupation._stored_box_deed)."""
    try:
        occ = _occ()
        if occ.stored_box(ctx):
            return True
        tops = ctx.count(r"^(cattailtops|papyrustops)$")
        items = occ._store_items(ctx)
        return any(tops + items.get(c, 0) >= occ.BOX_TOPS for c in ("cattailtops", "papyrustops"))
    except Exception:      # noqa: BLE001
        return False


def _box_way(ctx):
    try:
        return _occ().box_way(ctx, getattr(ctx, "rt", None))
    except Exception:      # noqa: BLE001
        return None


def _n_box_reeds(ctx):
    """The stores full and no reeds known to weave a box of: a scouting for them, before any stock ahead (31.10 Железный
    Брод №22: the baskets full, no cattails on the board — «короб» never given — and «впрок» filled the bags instead)."""
    full = "своего склада нет" if _first_store(ctx) else _occ().stores_room(ctx)[1]
    if not full or _n_box(ctx):
        return None
    finds = ctx.view.get("finds") or {}
    if finds.get("cattails"):
        return None                         # known, set aside a while (routine.reed_tops_deed): not scouted for again
    d = _food_days(ctx)
    if d is None or d < SCOUT_FOOD:
        return None
    # (the sides already scouted were read from the old dispatcher's journal, removed 29.11.2026: it was empty, the first
    # side comes; round the village looked at, the agents' word next — routine.baskets tells them)
    side = SCOUT_SIDES[0]
    return ("склады полны (%s), а рогоза на новый короб не знаем — разведать %s" % (full, side), "разведка", side)


WINTER_LOOK = 24 * 3600     # s the garden's «зима, в поле не растёт» keeps the need closed before one more look


def _winter_field(ctx):
    """Nothing grows in the field now and no sowing opens in the coming days (farmseason.winter_idle). 22.11.2026 «Проба»,
    February: «огород» stood open all winter and was refused «Зима: в поле не растёт» some 790 times a day — the need is
    not a need then. Only after the garden's own work has said so lately (done «garden-winter», occupation.py): the first
    pass of a winter still gathers what stands ripe and clears the beds, and once a day the field is looked at again.
    False when the forecast is not known."""
    try:
        said = (ctx.view.get("done") or {}).get("garden-winter")
        if not (isinstance(said, (int, float)) and time.time() - said < WINTER_LOOK):
            return False
        import farmseason
        return bool(farmseason.winter_idle(farmseason.forecast(ctx.data, ctx.pos())))
    except Exception:      # noqa: BLE001
        return False


def _n_garden(ctx):
    if not _garden(ctx):
        return None
    if _winter_field(ctx):
        return None
    k = _village_count(ctx, SEEDS_RX)
    return "огород есть, семян ×%d" % k if k > 0 else None


def _n_seeds(ctx):
    """The garden's beds stand empty and the village has no seeds for them, the food for FOOD_LOW days: the wild crops
    round broken for their seeds, unripe too (seedwork; 25.10). Not «собирательство»: it takes only the ripe
    ones (25.10 Железный Брод: Забава and Будимир in turn — «делать было нечего»)."""
    if not _garden(ctx):
        return None
    d = _food_days(ctx)
    if d is None or d < FOOD_LOW:
        return None
    import seedwork
    k = _village_count(ctx, SEEDS_RX)
    beds = seedwork.empty_beds(ctx)
    if beds is None:
        return "огород есть, а семян нет" if k <= 0 else None
    if beds[0] <= k:
        return None
    return "на огороде пустых грядок %d, семян в деревне ×%d" % (beds[0], k)


STOCK_SEEN_FRESH = 2 * 3600     # an `animals` look (livestock.py stock-seen) this recent still counts


def _n_stock(ctx):
    """Livestock (03.11, пакет 4 доделки; livestock.py, «занятие скот»): a pit of its own whose trough has under 3
    portions or whose hen box holds eggs; or pigs, hens or hares seen — in sight now or by its last look round — and
    fewer than two pits of its own. Only what the resident itself saw (its routine's flags, its eyes' sight[])."""
    import livestock
    rt = getattr(ctx, "rt", None)
    pits = livestock.pits_look(rt) if rt is not None else []
    for p in pits:
        eggs = sum(n for _, n in p.get("nests") or [])
        if eggs:
            return "в гнезде ямы-ловушки %d %d %d яиц ×%d" % (tuple(p["at"]) + (eggs,))
        tr = p.get("trough")
        if tr is None or tr[1] < livestock.LOW:
            return "в корыте ямы-ловушки %d %d %d %s" % (tuple(p["at"]) + ("пусто" if tr is None else "%d порц." % tr[1],))
    if len(pits) >= livestock.PITS_MOST:
        return None
    kinds = set()
    seen = rt.flag("stock-seen") if rt is not None else None
    if isinstance(seen, dict) and time.time() - float(seen.get("t") or 0) < STOCK_SEEN_FRESH:
        kinds |= {a[0] for a in seen.get("list") or [] if a[0] in livestock.WANT}
    for s in (ctx.state() or {}).get("sight") or []:
        m = re.match(r"^(?:game:)?(pig|chicken|hare)-", str(s.get("what") or ""))
        if m and s.get("kind") == "entity":
            kinds.add(m.group(1))
    if not kinds:
        return None
    return "%s рядом, своих ям-ловушек %d" % (", ".join(sorted(livestock.KIND_RU.get(k, k) for k in kinds)), len(pits))


def _n_cellar(ctx):
    if not _cellar_open(ctx):
        return None
    cel = (ctx.view.get("done") or {}).get("cellar")
    return "погреб %s" % ("не закрыт (%s)" % cel.get("state") if isinstance(cel, dict) else "не начат")


def _n_board(ctx):
    return "общая доска: чего меньше всего"


HELPERS = 2                 # helpers of «стройка» a builder with wants has at once


def _homes(ctx):
    """The residents' own homes and the dwellings the village built (village.DWELLINGS)."""
    import village
    own = sum(1 for r in ctx.residents() if ctx.home(r))
    return own + sum(1 for p in ctx.view.get("projects") or [] if p.get("state") == "done" and p.get("kind") in village.DWELLINGS)


def _helping(ctx, at):
    """Neighbours at «стройка» who build nothing of the board themselves (at: the builders): the helpers now."""
    occ = _occ()
    n = 0
    for r in ctx.residents():
        if r == ctx.id or r in at:
            continue
        o = occ.load(ctx.data, r)
        n += bool(occ.running(o) and o.get("what") == "стройка")
    return n


def _n_road(ctx):
    """The village's roads (architect v2, 23.11.2026 — the architect's streets and the paths from the doors, roadwork):
    its own road not finished, or one nobody leads yet."""
    mine = free = None
    for p in (getattr(ctx, "view", None) or {}).get("projects") or []:
        r = p.get("road")
        if not r or p.get("state") in ("done", "dropped"):
            continue
        if p.get("builder") == ctx.id:
            # (its own road standing at an obstacle that is no tree — stairs, water, a cliff: not this need now, the road's
            # own words say why — `дорога N`; short of paving stock it is work: the routine brings it)
            blocked = r.get("blocked") or {}
            if blocked and not blocked.get("tree") and not blocked.get("materials"):
                continue
            mine = mine or p
        elif p.get("builder") is None:
            free = free or p
    if mine:
        return "своя дорога «%s» не кончена" % (mine.get("title") or mine["id"])
    if free:
        return "дорога деревни «%s» — никто не ведёт" % (free.get("title") or free["id"])
    return None


def _n_build(ctx):
    """The village's buildings (31.10 Железный Брод №26: «если жителям нечем заняться, пускай строят дома»;
    three orders on the board, five residents at «делать было нечего» by turns, no need here gave «стройка»): its own
    building begun goes on; a board project with nobody at it, while fewer than routine.BUILDS_AT_ONCE build; else the
    builders' wants brought (HELPERS a builder); no order open and fewer homes than residents — the village orders the
    next (village.project_auto). «стройка» decides which of these the body does."""
    import commonboard
    import village
    R = _routine()
    rt = getattr(ctx, "rt", None)
    open_ = R.projects_open(ctx)
    begun = sorted(R.begun_builds(rt)) if rt is not None else []
    if begun:
        return "своя стройка не кончена: %s" % (R.project_title(ctx, begun[0]) or begun[0])
    mine = next((p for p in open_ if p.get("builder") == ctx.id and p.get("state") != "idea"), None)
    if mine:
        return "свой заказ «%s» не кончен" % (mine.get("title") or mine["kind"])
    free = [p for p in open_ if R.project_free(ctx, p)]
    if free and R.build_room(ctx):
        return "заказ «%s» (срочность %s) — строить" % (free[0].get("title") or free[0]["kind"], free[0].get("prio", 3))
    wants = commonboard.build_wants(ctx)
    if wants and _helping(ctx, commonboard.builders(ctx)) < HELPERS * len({w["for"] for w, _ in wants}):
        w, short = wants[0]
        return "помочь стройке: %s просит %s ×%d" % (ctx.name(w["for"]), w["item"], short)
    if open_ or getattr(ctx, "menu_dry", False):
        return None                         # (the idle menu only looks: no order is put on the board by it — idlemenu.py)
    got = village.project_auto(ctx.data, ctx.vid, ctx.id, ctx.name(ctx.id), _homes(ctx), len(ctx.residents()),
                               idle="свободным нечего делать (%s)" % ctx.name(ctx.id))
    if not got:
        return None
    # this look sees it (the occupation's dry run): the order as the board has it now
    p = next((p for p in (village.village_of(village.load(ctx.data), ctx.vid) or {}).get("projects") or []
              if p.get("id") == got[0]), None)
    if p is not None:
        ctx.view.setdefault("projects", []).append(p)
    return got[1]


# The stage's goal (25.10 Железный Брод, сутки 44: «свободным нечего дать» — seeds none, the reeds mown, the berries
# picked; the village's purpose «… к железу: … медь …»): its copper tools, one resident a tool.
STAGE_TREES = (("медь", ("медная кирка", "медный топор", "медная лопата", "медная мотыга")),
               ("желез", ("медная кирка", "медный топор", "медная лопата")))


STAGE_AT_ONCE = 2           # residents at the stage's tools at once (20 nuggets and 11 coal a casting)
# (the copper axe is «axe-felling-copper» in the game: 27.10 Железный Брод, Милава's — «медный топор — никто не делает»)
COPPER_RX = {"медная кирка": r"^pickaxe-copper", "медный топор": r"^axe-(felling-)?copper", "медная лопата": r"^shovel-copper",
             "медная мотыга": r"^hoe-copper"}


def _purpose(ctx):
    import village
    v = village.village_of(getattr(ctx, "board", None) or {"villages": []}, getattr(ctx, "vid", None)) or {}
    p = v.get("purpose") or {}
    words = p.get("text") if isinstance(p, dict) else str(p or "")
    try:                                    # the steps of the village's ladder reached open its metal (ladder.gate_words)
        import ladder
        words = str(words or "") + " " + ladder.gate_words(getattr(ctx, "data", None), getattr(ctx, "vid", None), v)
    except Exception:      # noqa: BLE001 — no ladder: the purpose alone
        pass
    return (str(words or "") + " " + " ".join(str(n.get("what") or "") for n in v.get("needs") or [] if not n.get("done"))).lower()


def _scout_keeps(ctx):
    """The one with a prospecting pick is the village's scout: no tool of the stage for it while the scouting has found
    no tin nor iron worth a mine (27.10 Железный Брод: Мирослав, the only pick, was given «медный топор» in the morning
    instead of his «разведка руды»)."""
    if not ctx.count(r"^prospectingpick-"):
        return False
    try:
        import oredeep
        return not (oredeep.best(ctx, "tin") or oredeep.best(ctx, "iron"))
    except Exception:      # noqa: BLE001
        return True


# Bronze after copper (01.11 Железный Брод №31): once the copper stage's tools are all in the village and tin is at hand
# (cassiterite or its nuggets in the bags or the stores: a cast takes 2 tin nuggets with 18 of copper), its bronze tools —
# for a purpose of iron, tin or bronze (a bronze pickaxe takes iron ore, a copper one does not).
BRONZE_STAGE = ("бронзовая кирка", "бронзовый топор", "бронзовая лопата", "бронзовый щуп")
BRONZE_WORDS = ("желез", "олов", "бронз")
BRONZE_TIN = 2              # tin nuggets (or chunks of poor cassiterite, a nugget each) the village needs for a cast


def _tin_at_hand(ctx):
    try:
        import crafttrees
        rxs = (crafttrees.TIN_NUGGET, crafttrees.TIN_ORE_RX)
        return sum(ctx.count(rx, r) for rx in rxs for r in ctx.residents()) + sum(crafttrees.stored_count(ctx, rx) for rx in rxs)
    except Exception:      # noqa: BLE001
        return 0


def _stage_rx(tid):
    import skilltree
    if tid in BRONZE_STAGE:
        import crafttrees
        tool = next(t for t, _g, _w, title in crafttrees.BRONZE_TOOLS if title == tid)
        return crafttrees.bronze_tool_rx(tool)
    return COPPER_RX.get(tid) or skilltree._tree_rx(tid)


def _stage_missing(ctx, trees, making):
    """The first of these tools nobody in the village has (in a bag or its stores) nor makes now, or None."""
    import skilltree
    for tid in trees:
        if tid in making or tid not in skilltree.TREES:
            continue
        rx = _stage_rx(tid)
        if rx and any(ctx.count(rx, r) for r in ctx.residents()):
            continue
        try:
            import crafttrees
            if rx and crafttrees.stored_count(ctx, rx):
                continue                    # one in the village's stores is the village's too
        except Exception:      # noqa: BLE001
            pass
        return tid
    return None


def _n_stage(ctx):
    """The first tool of the stage's goal nobody in the village has nor makes now; the copper ones done and tin at hand,
    the bronze ones."""
    words = _purpose(ctx)
    key, trees = next(((k, t) for k, t in STAGE_TREES if k in words), ("", ()))
    if not trees:
        return None
    occ = _occ()
    making = set()
    for r in ctx.residents():
        o = occ.load(ctx.data, r)
        if occ.running(o) and o.get("what") == "цель":
            making.add(occ.goal_arg(o)[0])
    if len(making & (set(trees) | set(BRONZE_STAGE))) >= STAGE_AT_ONCE:
        return None                         # the copper of the village goes round so many casters at most
    if _scout_keeps(ctx):
        return None
    tid = _stage_missing(ctx, trees, making)
    if tid is None and not (making & set(trees)) and any(k in words for k in BRONZE_WORDS) and _tin_at_hand(ctx) >= BRONZE_TIN:
        key = "бронза"
        tid = _stage_missing(ctx, BRONZE_STAGE, making)
    if tid is None:
        return None
    return "по цели деревни (%s): %s — никто не делает" % (key, tid), "цель", tid.replace(" ", "_") + "*1"


# The copper under the finds (26.10 Железный Брод №10: «вернуться к местам, где находили поверхностную медь —
# там подземные запасы близко, добыть руду быстрее, чем промывкой»): the stage's copper from the vein, to one with a
# copper pickaxe (or with one in the store, when no free neighbour carries one), while the village's chunks are few.
ORE_ENOUGH = 24             # chunks of copper ore in the bags and stores (some 100 nuggets): no more digging meanwhile


def _n_vein(ctx):
    words = _purpose(ctx)
    if not any(k in words for k, _t in STAGE_TREES):
        return None
    import crafttrees
    if not crafttrees.vein_can(ctx):
        return None
    if not crafttrees.pick_at_hand(ctx) and any(ctx.count(crafttrees.PICK_RX, r) for r in _free_others(ctx)):
        return None                         # a free neighbour with its own pickaxe takes it
    have = sum(ctx.count(crafttrees.COPPER_ORE_RX, r) for r in ctx.residents()) + crafttrees.stored_count(ctx, crafttrees.COPPER_ORE_RX)
    if have >= ORE_ENOUGH:
        return None
    cands = crafttrees.under_finds(ctx, rt=getattr(ctx, "rt", None))
    if not cands:
        return None
    bits, d, fid, _spot = cands[0]
    return ("медь из жилы под находкой %s (видели %d кусочков, %d м) — быстрее промывки" % (fid, bits, d), "цель",
            "медная_руда*%d" % (crafttrees.ore_have(ctx) + 8))


DEEP_ENOUGH = 16            # chunks of tin (iron) ore in the bags and stores: no more digging meanwhile
DEEP_WORDS = ("желез", "олов", "бронз")


def _n_deep(group):
    """Tin, then iron out of the ground at the village's best pick reading (oredeep.py; its floor falls as the scouting
    drags on — 27.10): the tree «касситерит» / «железная руда» by a resident with a pickaxe strong enough."""
    def check(ctx):
        if not any(k in _purpose(ctx) for k in DEEP_WORDS):
            return None
        import oredeep
        g = oredeep.GROUPS[group]
        if not oredeep.can(ctx, group):
            return None
        if oredeep.pick_tier(ctx) < g["tier"] and any(
                ctx.count(oredeep.pick_rx(g["tier"]), r) for r in _free_others(ctx)):
            return None                     # a free neighbour with its own pickaxe takes it
        have = sum(ctx.count(g["rx"], r) for r in ctx.residents()) + oredeep.stored(ctx, g["rx"])
        if have >= DEEP_ENOUGH:
            return None
        return ("%s из толщи — %s" % (g["word"], oredeep.status(ctx, group)), "цель",
                "%s*%d" % (g["tree"].replace(" ", "_"), oredeep.have(ctx, group) + 8))
    return check


# Stocks ahead: what the board stops at (commonboard.FULL ×its stock) and more, while nothing else is to be had — up to
# what the village uses in AHEAD_DAYS game days (stocks.use_per_day; 31.10 Железный Брод №22: «впрок» at 3.4 of 4 board
# stocks of clay — 448 in the baskets — and 2.3 of firewood, the woodpile full at 256, every basket full: the loads stayed
# in the bags and the real work stood), never under AHEAD_MIN of the board's, never over AHEAD; and only with room where
# it lies (commonboard.no_room).
AHEAD = 4.0
AHEAD_MIN = 1.0
AHEAD_DAYS = 3.0


def ahead_norm(ctx, item, per, have):
    """(the stock ahead in the board's stocks, words of it): AHEAD_DAYS of the measured use, AHEAD until it is measured."""
    try:
        import stocks
        use = stocks.use_per_day(ctx.data, "village-%s" % ctx.vid, item, have) if have is not None else None
    except Exception:      # noqa: BLE001
        use = None
    if use is None:
        return AHEAD, ""
    top = min(AHEAD, max(AHEAD_MIN, AHEAD_DAYS * use / float(per)))
    return top, ", расход ~%d в день" % round(use)


def _n_ahead(item):
    def check(ctx):
        import commonboard
        row = next((r for r in commonboard.ITEMS if r[0] == item), None)
        if row is None:
            return None
        share = commonboard.shortage(ctx, row[2], row[3], unknown=-1.0)
        known = share >= 0
        share = share if known else 0.5     # (the census does not know: in the middle, as the board has it)
        per = row[3] * max(1, len(ctx.residents()))
        top, said = ahead_norm(ctx, item, per, share * per if known else None)
        if share >= top or commonboard.no_room(ctx, item):
            return None
        return "впрок: %s (запас %.1f нормы из %.1f%s)" % (row[1], share, top, said)
    return check


SCOUT_SIDES = ("север", "восток", "юг", "запад")
SCOUT_FOOD = thresholds.FOOD_DAYS_SCOUT     # 1.0 days of food at least before one goes scouting


def _n_scout(ctx):
    """One resident scouts a side for what the village lacks (round it all is mown and picked), with food at home."""
    d = _food_days(ctx)
    if d is None or d < SCOUT_FOOD:
        return None
    occ = _occ()
    gone = [occ.load(ctx.data, r) for r in ctx.residents() if r != ctx.id]
    if any(occ.running(o) and o.get("what") in ("разведка", "поход") for o in gone):
        return None
    k = int(time.time() // 3600) % len(SCOUT_SIDES)
    side = SCOUT_SIDES[k]
    return "вокруг выкошено и собрано — разведать %s: семена, рогоз, ягоды, озёра, руда" % side, "разведка", side


GOAL_KEEP = 4 * 3600        # its goal broken off by the night or by time is taken up again within this
# «разведка руды» too (27.10 Железный Брод: Мирослав's scouting, begun in the evening, stopped by his own «отдых» for the
# night three minutes later — no probe taken — and in the morning nobody took it up again, the work layer neither).
GOAL_KEYS = ("цель", "погреб", "разведка руды")


def _goal_broken(occ):
    """The soul's own goal («цель», «погреб») over not by failure nor by its own change of mind: by its time, the night,
    its sleep."""
    if not occ or occ.get("what") not in GOAL_KEYS or occ.get("how") == HOW and occ.get("status") == "failed":
        return False
    st, res = occ.get("status"), str(occ.get("result") or "")
    if occ.get("what") == "разведка руды":
        # The scouting is the village's long work: left for a small thing of the soul's own («сменил занятие на «глина»»,
        # «сам взялся за другое (come)»), or failed for want of food to take along, it is taken up again too — only its
        # own «занятие стоп» / «хватит» ends it (27.10 Железный Брод: Мирослав's went to «глина», «дрова», the night, and
        # the starosta restarted it by hand every morning).
        if st == "done":
            return res.startswith("время вышло")
        if st == "stopped":
            return bool(re.search(r"сменил занятие|сам взялся за другое|\((rest|sleep|nap|lie|bed|sit)\)|отдых|сон|спать|ноч|утр",
                                  res))
        return st == "failed" and bool(re.search(r"ед[аыу]|сытост|голод", res))
    if st == "done":
        return res.startswith("время вышло")
    if st == "stopped":
        return bool(re.search(r"\((rest|sleep|nap|lie|bed|sit)\)|отдых|сон|спать|ноч|утр", res))
    return False


def remember_goal(rt, ctx, last, now):
    """Its goal broken off by the night or by time, kept to be taken up again (25.10 Железный Брод: Забава's «медная
    кирка», the mould formed and waiting for the kiln, was given «собирательство» in the morning instead)."""
    flags = rt.st.setdefault("flags", {})
    # Every occupation ended since the last look, not only the last one: the soul takes up the next of its own within
    # seconds, and a look sees that one (27.10 Железный Брод: Мирослав's scouting stopped 15:51:44, his «отдых» began
    # 15:51:51 — the scouting was never seen ended, and the morning gave him the stage's copper axe).
    seen = float(flags.get("dispatch-hist") or 0)
    rows = []
    if ctx is not None:
        try:
            rows = [r for r in _occ().recent_history(ctx.data, ctx.id, 10) if float(r.get("ended") or 0) > seen]
        except Exception:      # noqa: BLE001
            rows = []
    for r in rows:
        _remember_one(flags, r, now)
    if rows:
        flags["dispatch-hist"] = max(float(r.get("ended") or 0) for r in rows)
    _remember_one(flags, last, now)


def _remember_one(flags, last, now):
    if _goal_broken(last):
        old = flags.get("dispatch-goal") or {}
        # A failure for want of food keeps the first time it was kept: offered again and failing again while hungry,
        # it ends after GOAL_KEEP all the same.
        at = old.get("at") if last.get("status") == "failed" and old.get("what") == last.get("what") and old.get("at") \
            else round(float(last.get("ended") or now))     # (kept from its end: an old row is no fresh goal)
        flags["dispatch-goal"] = {"what": last.get("what"), "arg": last.get("arg") or "", "at": at,
                                  "started": last.get("started")}
    elif last and last.get("what") in GOAL_KEYS and last.get("status") in ("failed", "running")             and last.get("what") == (flags.get("dispatch-goal") or {}).get("what"):
        flags.pop("dispatch-goal", None)    # (another goal running keeps the one broken off: 27.10 the scouting)


def _n_goal(ctx):
    rt = getattr(ctx, "rt", None)
    g = ((rt.st.get("flags") or {}).get("dispatch-goal") if rt is not None else None) or {}
    if not g or time.time() - float(g.get("at") or 0) > GOAL_KEEP:
        return None
    occ = _occ()
    if g.get("what") not in ("цель", "погреб"):
        # (no tree to count: an occupation with no end of its own — the scouting — goes on where the night broke it off)
        return "своё занятие «%s» прервано (ночь, мелкое дело, еда) — продолжить" % g.get("what"), g.get("what"), g.get("arg") or ""
    import skilltree
    tid, n = occ.goal_arg(occ._cellar_goal(g) if g.get("what") == "погреб" else g)
    try:
        if skilltree.have(ctx, tid) >= n:
            rt.st["flags"].pop("dispatch-goal", None)
            return None
    except Exception:      # noqa: BLE001
        pass
    return "своя цель «%s» не кончена — продолжить" % tid, g.get("what"), g.get("arg") or ""


NEEDS = (
    ("поручение", ("поручение", ""), _n_errand, "", True),
    # The pot and bowls before the food (03.11 прогон ×1: with the food always under FOOD_LOW the dishes never came up and
    # the village ate raw and roasted only): one resident at it — the potter by part if free, not a hungry one — while
    # the rest get the food («котелок с первых дней», docs/food-survival.md §5)
    # (own: a neighbour at any other goal does not take these — _goal_running keeps them one resident's)
    # (by name: a test of other needs sets the village's dishes aside — villageneeds._n_dishes = lambda ctx: None)
    ("посуда", ("цель", ""), lambda ctx: _n_dishes(ctx), "глин обжиг гончар potter очаг повар", True),
    ("еда-рыба", ("рыбалка", ""), _n_food("fish"), "рыб", False),
    ("еда-охота", ("охота", ""), _n_food("hunt"), "охот", False),
    ("еда-сбор", ("собирательство", ""), _n_food("gather"), "собират ягод", False),
    ("еда-корни", ("корни", ""), _n_food("roots"), "корн рогоз собират", False),
    ("готовка", ("готовка", ""), _n_cook, "очаг повар жар", True),
    # (by name: tests of other needs set it aside — villageneeds._n_kindling = lambda ctx: None)
    ("растопка", ("доска", ""), lambda ctx: _n_kindling(ctx), "дрова дерев плотник очаг повар", False),
    ("своя цель", ("цель", ""), _n_goal, "", True),
    ("навес", ("цель", ""), lambda ctx: _n_shelter(ctx), "очаг повар стро плотник", True),
    ("хлеб", ("цель", ""), lambda ctx: _n_bread(ctx), "хлеб пекар печ мельн очаг повар", True),
    ("короб", ("короб", ""), _n_box, "корзин рогоз дерев плотник carpenter", False),
    ("огород", ("огород", ""), _n_garden, "огород farmer", False),
    ("семена", ("семена", ""), _n_seeds, "огород семен собират", False),
    ("скот", ("скот", ""), lambda ctx: _n_stock(ctx), "скот живност охот курятн свин", True),
    ("погреб", ("погреб", ""), _n_cellar, "глин обжиг погреб potter", False),
    ("медь-жила", ("цель", ""), _n_vein, "", False),
    ("олово-шахта", ("цель", ""), _n_deep("tin"), "", False),
    ("железо-шахта", ("цель", ""), _n_deep("iron"), "", False),
    ("стадия", ("цель", ""), _n_stage, "медь кузн плавк кирк", False),
    # (its own: «стройка» shares the board's projects itself — one builder a project, routine.BUILDS_AT_ONCE, helpers)
    ("стройка", ("стройка", ""), _n_build, "", True),
    ("дорога", ("дорога", ""), _n_road, "дорог улиц тропин стро плотник", False),
    ("рогоз на короб", ("разведка", ""), _n_box_reeds, "разведк корзин рогоз", False),     # (a new store before stocks)
    ("доска", ("доска", ""), _n_board, "", False),
    ("впрок-рубка", ("рубка", ""), _n_ahead("logs"), "дерев рубк дров плотник woodcutter", False),
    ("впрок-дрова", ("дрова", ""), _n_ahead("firewood"), "дрова дерев", False),
    # sticks for the village at a grove by one resident (26.11 «Проба» e9: none on the board — the kiln's and the knives'
    # sticks asked of the neighbours one by one, a dozen lines of chat in a quarter hour)
    ("впрок-палки", ("хворост", ""), _n_ahead("sticks"), "хворост дерев собират", False),
    ("впрок-глина", ("глина", ""), _n_ahead("clay"), "глин обжиг potter", False),
    ("разведка", ("разведка", ""), _n_scout, "разведк", False),
)


# ---- who is free, who has it ----

def _taken(ctx, need, key=None):
    """A neighbour runs the occupation given for this need, or the same occupation of its own (Велимир at his
    cellar): its name, else None. (The board's «доска» has items of its own: commonboard's lease.)"""
    occ = _occ()
    for r in ctx.residents():
        if r == ctx.id:
            continue
        o = occ.load(ctx.data, r)
        if occ.running(o) and ((o.get("detail") or {}).get("need") == need or (key and key != "доска" and o.get("what") == key)):
            return ctx.name(r)
    return None


def _free_others(ctx):
    occ = _occ()
    out = []
    for r in ctx.residents():
        if r == ctx.id or not (occ.soul(ctx.data, r) or {}).get("on"):
            continue
        if not occ.running(occ.load(ctx.data, r)) and not ((ctx.body(r) or {}).get("task")):
            out.append(r)
    return out


# What is the village's, not one resident's: its failure is everybody's (25.10 Железный Брод: no seeds on the wild
# grasses round the village two days running — «семена» gave Забава and Будимир «собирательство» in turn, «делать было
# нечего»).
VILLAGE_WIDE = {"семена", "еда-сбор", "еда-корни",      # (what grows round the village is the same for all)
                "посуда", "хлеб",           # (no clay round, no quern that grinds: the same for all — 02.11 пакет 2)
                "навес"}                    # (no soil to be had round the hearth: the same for all — 03.11)


DRY_LOOK = 6                # deeds of an occupation looked at in its dry run


def doable(rt, ctx, key, arg, now):
    """The occupation's first look, dry: «enough» already, «cannot», or no deed the body could take now — not given (25.10
    Железный Брод, «после» worse than «до»: «делать было нечего» after «готовка» with nothing raw, «доска» — «тело не
    нашло, за что взяться»; each empty try a minute or two of standing)."""
    occ = _occ()
    e = occ.BY_KEY.get(key)
    if e is None or e.get("deeds") is None:
        return e is not None
    fake = {"what": key, "arg": arg, "started": round(now, 3), "until": now + 1800, "minutes": 30, "status": "running",
            "detail": {"at": [0, 0, 0], "base": {}, "dry": True}}
    try:
        if e.get("enough") is not None and e["enough"](ctx, rt, fake):
            return False
        for i, d in enumerate(e["deeds"](ctx, rt, fake)):
            if i >= DRY_LOOK:
                break
            if occ._usable(rt, ctx, d, now):
                return True
    except Exception:      # noqa: BLE001 — Cannot, Finished, a slip of a skill: not doable now
        return False
    return False


NO_START = "тело не нашло, с чего начать здесь"


def doable_why(rt, ctx, key, arg, now):
    """Why `doable` says no, in words (None when it would say yes): the words of a Cannot/Finished the first look raised,
    «уже хватает» when its «enough» holds, else the generic NO_START (the deeds themselves have no refusal words)."""
    occ = _occ()
    e = occ.BY_KEY.get(key)
    if e is None:
        return "такого занятия нет"
    if e.get("deeds") is None:
        return None
    fake = {"what": key, "arg": arg, "started": round(now, 3), "until": now + 1800, "minutes": 30, "status": "running",
            "detail": {"at": [0, 0, 0], "base": {}, "dry": True}}
    try:
        if e.get("enough") is not None and e["enough"](ctx, rt, fake):
            return "уже хватает"
        for i, d in enumerate(e["deeds"](ctx, rt, fake)):
            if i >= DRY_LOOK:
                break
            if occ._usable(rt, ctx, d, now):
                return None
    except Exception as ex:      # noqa: BLE001 — Cannot, Finished, a slip of a skill
        words = str(ex).strip() if isinstance(ex, (occ.Cannot, occ.Finished)) else ""
        return words[:100] or NO_START
    return NO_START
