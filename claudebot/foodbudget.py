"""The food a place has, in satiety, and how many days it lasts all its residents (19.10 e346: «еда
главнейший аспект… колонисты в будущем смогут умирать от голода… решить вопрос с едой радикально»; the numbers —
research/food/README.md on eng/smolyanoy: a resident uses some 1000–1400 satiety a game day at work, a roasted root
gives 100, raw roots never spoil). Raw food counts as what it gives roasted; seeds, rot and grain for sowing do not.

The winter (02.11, the player «голод как у игрока ×1», пакет 3; docs/food-survival.md §9–10): the village's goal by the
calendar — by the end of October the food for every resident until April, by the real daily use (DAILY) — and how much
of the stock spoils before it is eaten, by the game's own rules of perishing: each food's fresh and spoil hours
(itemtypes/food/*.json), the store's temperature (InWorldContainer.GetPerishRate), the cellar (≤ 5 °C), the storage
vessel (storagevessel.json: vegetables ×0.75, grain ×0.5), the crock (BlockCrock: a meal sealed with fat or beeswax ×0.1,
open ×0.85), the bag (×1, no cold). The village eats first what spoils first, as a player does.

    budget(ctx)          {sat, days, residents, perDay, rawRoots, pieces, winter}
    winter(...)          {need, have, usable, spoiled, short, toWinter, days, …} — the winter's goal and its progress
    words(b)             the budget and the winter in the residents' words (the steward, the household line)
    soul_words(b)        the same without numbers, for a soul's turn

  python claudebot/foodbudget.py <bot>        the line of that bot's place
"""
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jsonio  # noqa: E402
import thresholds  # noqa: E402

# ↓ THE one place of a resident's daily use: satiety a resident uses in a game day at the world's playerHungerSpeed 1 and
# its own pace 1 — as a player: 15,5 h awake, ~75 % of it moving (2765 a day) and the rest standing (691), 8,5 h asleep
# (691) ≈ 1700 (пакет 1 «голод ×1», eng-golod-telo, замер тела на стенде 02.11: стоя 674, ходьба 2830, сон 704).
# The world's playerHungerSpeed and the bot's hunger × hungerScale multiply it (paces()); skilltree, villagefood, the
# winter's goal and the panel all read it from here.
DAILY = 1700
COLD = 1.2                  # the winter outside a room: up to +25 % below +2 °C (harshWinters, EntityBehaviorHunger)
ALARM_DAYS = thresholds.FOOD_DAYS_ALARM     # 3: under this: the alarm (the steward's agent, the overseer)
LOW_DAYS = thresholds.FOOD_DAYS_LOW         # 10: under this: food comes before the building (the line says so)
PORTION = 400           # one serving of a meal (a bowl; a crock holds 4, a pot up to 6): the winter's goal in servings

# Satiety of one piece as eaten (raw: as it comes off the fire). The game's nutritionProps of 1.22; the first match.
SAT = [
    (r"^(cattailroot|tuleroot|papyrusroot)$", 100),
    (r"^vegetable-cookedcattailroot$", 100),
    (r"^redmeat-cured$", 200),          # the barrel's salted meat (redmeat.json, poultry.json, bushmeat.json)
    (r"^poultry-cured$", 150),
    (r"^bushmeat-cured$", 90),
    (r"^fish-cured$", 75),              # a salted fillet (fishfillet.json)
    (r"^redmeat-", 280),
    (r"^bushmeat-", 150),
    (r"^poultry-", 200),
    (r"^fish-", 100),
    (r"^fishraw-", 100),        # the rod's catch (20.10 Ратибор: fishraw-freshwater-walleye-… ×5, counted as nothing)
    # A big fish roasted (itemtypes/food/fishchunk.json: satiety 100 × its size; 20.10 Богумила's fishchunk-standard-4-cooked)
    (r"^fishchunk-\w+-9-", 900),
    (r"^fishchunk-\w+-7-", 700),
    (r"^fishchunk-\w+-4-", 400),
    (r"^fishchunk-", 200),
    (r"^bread-", 300),
    (r"^pemmican-", 400),
    (r"^cheese-", 300),
    (r"^honeycomb$", 300),
    (r"^vegetable-cabbage$", 300),
    (r"^vegetable-pumpkin$", 300),
    (r"^vegetable-", 100),
    (r"^pickled(?:vegetable|legume)-", 100),
    (r"^fruit-", 80),
    (r"^mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)", 80),
    (r"^bowl-.*-meal$", 400),
    (r"^egg-", 80),
    (r"^grain-", 60),
    (r"^flour-", 60),
]
RAW_ROOTS = re.compile(r"^(cattailroot|tuleroot|papyrusroot)$")
RAW = re.compile(r"^(cattailroot|tuleroot|papyrusroot)$|-raw$|^fishraw-|^(grain|flour)-")     # food once cooked
MEAL_BOX = re.compile(r"^(crock-[a-z]+-fired|claypot-[a-z]+-cooked|bowl-[a-z]+-meal)$")     # a meal's servings inside


def value(code):
    """Satiety of one piece of code, 0 for what is no food."""
    c = (code or "").split(":")[-1]
    if c.startswith("fishraw-"):
        # A whole fish as it roasts or is cut: a pike — 7 pieces of 100 (or one chunk of 700), a chub — one (fishcut.py)
        import fishcut
        return 100 * max(1, fishcut.pieces(c))
    for rx, sat in SAT:
        if re.search(rx, c):
            return sat
    return 0


def item_value(i):
    """Satiety of one piece of an item row ({code, n, servings?}) as the body or the census reports it: a crock, a cooked
    pot or a bowl of a meal by its servings (State.cs / Census.cs «servings»), anything else by value(). A crock or a pot
    with no word of servings counts nothing (an empty one looks the same by its code)."""
    i = i or {}
    c = str(i.get("code") or "").split(":")[-1]
    if MEAL_BOX.match(c) and i.get("servings") is not None:
        return int(round(float(i.get("servings") or 0) * PORTION))
    if c.startswith("crock-") or c.startswith("claypot-"):
        return 0
    return value(c)


# ---- perishing: the game's rules (VSSurvivalMod 1.22, assets survival/itemtypes/food/*.json) ----

# (code, fresh hours, spoil hours, food category) — the first match; None: does not perish (raw roots, honey).
SHELF = [
    (r"^(cattailroot|tuleroot|papyrusroot)$", None),
    (r"^honeycomb$", None),
    (r"^vegetable-cooked(cattail|papyrus)root$", (48, 18, "vegetable")),     # a roasted root keeps two days
    (r"^vegetable-pumpkin$", (216, 72, "vegetable")),
    (r"^vegetable-onion$", (672, 120, "vegetable")),
    (r"^vegetable-cassava$", (240, 48, "vegetable")),
    (r"^vegetable-bellpepper$", (288, 72, "vegetable")),
    (r"^vegetable-", (504, 96, "vegetable")),
    (r"^(redmeat|poultry|bushmeat|fish)-cured$", (8760, 4380, "protein")),        # the barrel's salted meat: a year
    (r"^(redmeat|poultry|bushmeat)-raw$|^fishraw-|^fish-raw$|^fishfillet-.*raw", (36, 24, "protein")),
    (r"^(redmeat|poultry|bushmeat)-|^fish-|^fishchunk-|^fishfillet-", (120, 36, "protein")),
    (r"^fruit-cranberry$", (96, 12, "fruit")),
    (r"^fruit-(orange|mango|lychee|pomegranate)$", (360, 48, "fruit")),
    (r"^fruit-(pinkapple|redapple|yellowapple|pear|breadfruit)$", (960, 48, "fruit")),
    (r"^fruit-", (48, 12, "fruit")),
    (r"^mushroom-", (432, 72, "vegetable")),
    (r"^grain-", (2160, 224, "grain")),
    (r"^flour-", (4320, 336, "grain")),
    (r"^bread-.*-charred$", (420, 60, "grain")),
    (r"^bread-", (192, 36, "grain")),
    (r"^pickledvegetable-", (1800, 240, "vegetable")),
    (r"^pickledlegume-", (4320, 432, "vegetable")),
    (r"^cheese-waxed", (8640, 12, "dairy")),
    (r"^cheese-blue", (5400, 12, "dairy")),
    (r"^cheese-", (4320, 12, "dairy")),
    (r"^egg-", (120, 24, "protein")),
    (r"^pemmican-dried-salted", (2000, 96, "protein")),
    (r"^pemmican-dried", (1000, 48, "protein")),
    (r"^pemmican-", (66, 18, "protein")),
]
# A meal keeps by its recipe's perishableProps (recipes/cooking/*.json): a stew or a soup 144/36 h, porridge and
# scrambled eggs 96, jam 1080.
MEAL_SHELF = {"porridge": (96, 24, "meal"), "scrambledeggs": (96, 36, "meal"), "jam": (1080, 180, "meal")}
MEAL_DEFAULT = (144, 36, "meal")
VESSEL_MUL = {"vegetable": 0.75, "grain": 0.5}     # storagevessel.json spoilSpeedMulByFoodCat
CROCK_SEALED = 0.1          # BlockCrock: a meal sealed with fat or beeswax (canSealCrock)
CROCK_OPEN = 0.85
CELLAR_T = 5.0              # a closed small room underground holds at most 5 °C (InWorldContainer.GetPerishRate)
DAY_HOURS = (4, 10, 16, 22)     # a day's temperature looked at these hours (its rate averaged)
# The month's mean temperature of a temperate place at sea level (no forecast from AdminLink): January first.
MONTH_T = (-6, -4, 2, 8, 13, 17, 20, 19, 15, 9, 3, -3)


def shelf(i):
    """(fresh hours, spoil hours, category) of an item row or code, None when it does not perish (or is no food)."""
    if isinstance(i, dict):
        c = str(i.get("code") or "").split(":")[-1]
        if MEAL_BOX.match(c):
            return MEAL_SHELF.get(str(i.get("recipe") or ""), MEAL_DEFAULT)
    else:
        c = str(i or "").split(":")[-1]
    for rx, sh in SHELF:
        if re.search(rx, c):
            return sh
    return None


def perish_rate(t):
    """How fast food perishes in a store at t °C (InWorldContainer.GetPerishRate, 1.22): 3^(t/19 − 1.2) − 0.1, kept
    within 0.1–2.4 — 0.26 at 5 °C (a cellar), 0.75 at 20 °C, 0.1 in a frost."""
    return max(0.1, min(2.4, 3 ** (t / 19.0 - 1.2) - 0.1))


def speed(row, temps):
    """The rate this row perishes at on a day of `temps` (°C at DAY_HOURS): the bag ×1 whatever the weather (the bot's
    bag is an inventory of its own, no room, no climate); a store by the day's temperature; a cellar's at most CELLAR_T;
    a vessel by the food's category; a crock by its seal."""
    where = row.get("where") or "store"
    if where == "bag" or not temps:
        rate = 1.0
    else:
        rate = sum(perish_rate(min(t, CELLAR_T) if where == "cellar" else t) for t in temps) / float(len(temps))
    sh = shelf(row)
    if row.get("vessel") and sh:
        rate *= VESSEL_MUL.get(sh[2], 1.0)
    c = str(row.get("code") or "")
    if c.startswith("crock-"):
        rate *= CROCK_SEALED if row.get("sealed") else CROCK_OPEN
    return rate


def spoilage(rows, per_day, temps, eat_from=0, days=0):
    """The stock followed day by day as the game ages it: nothing eaten before `eat_from` (kept for the winter), then
    `per_day` satiety a day, what spoils soonest first (a piece past its fresh hours gives less — the game's
    FoodSpoilSatLossMul 1 − spoil level — and nothing once rotten). temps(d) → °C at DAY_HOURS of day d from now.
    {total, eaten, left, spoiled, lost: {code: satiety lost}}."""
    stacks = []
    for r in rows:
        sat, n = item_value(r), float(r.get("n") or 1)
        if sat <= 0 or n <= 0:
            continue
        sh = shelf(r)
        gone = 0.0
        if sh and r.get("spoil"):
            gone = sh[0] + float(r["spoil"]) * sh[1]
        elif sh and r.get("fresh") is not None:
            gone = max(0.0, sh[0] - float(r["fresh"]))
        stacks.append({"sat": float(sat), "n": n, "n0": n, "sh": sh, "gone": gone, "row": r, "eaten": 0.0})

    def level(st):
        sh = st["sh"]
        if not sh or st["gone"] <= sh[0]:
            return 0.0
        return min(1.0, (st["gone"] - sh[0]) / float(max(1, sh[1])))

    def hours_left(st, sp):
        sh = st["sh"]
        return 1e12 if not sh else (sh[0] + sh[1] - st["gone"]) / max(1e-6, sp)

    total = sum(st["sat"] * st["n"] for st in stacks)
    for d in range(max(0, int(days))):
        t = temps(d) if temps else None
        sp = [speed(st["row"], t) for st in stacks]
        if d >= eat_from and per_day > 0:
            want = float(per_day)
            for k in sorted(range(len(stacks)), key=lambda k: hours_left(stacks[k], sp[k])):
                st = stacks[k]
                v = st["sat"] * (1.0 - level(st))
                if want <= 0:
                    break
                if st["n"] <= 0 or v <= 0:
                    continue
                take = min(st["n"], want / v)
                st["n"] -= take
                st["eaten"] += take * v
                want -= take * v
        for st, s in zip(stacks, sp):
            if not st["sh"] or st["n"] <= 0:
                continue
            st["gone"] += 24.0 * s
            if st["gone"] >= st["sh"][0] + st["sh"][1]:
                st["n"] = 0.0           # rot
        if all(st["n"] <= 0 for st in stacks):
            break
    eaten = sum(st["eaten"] for st in stacks)
    left = sum(st["n"] * st["sat"] * (1.0 - level(st)) for st in stacks)
    lost = {}
    for st in stacks:
        k = str(st["row"].get("code") or "").split(":")[-1]
        x = st["n0"] * st["sat"] - st["eaten"] - st["n"] * st["sat"] * (1.0 - level(st))
        if x > 0.5:
            lost[k] = lost.get(k, 0.0) + x
    return {"total": total, "eaten": eaten, "left": left, "spoiled": max(0.0, total - eaten - left), "lost": lost}


# ---- the stock: the residents' bags and the place's stores, each where it lies ----

def _cellar_cells(ctx):
    """{(x, y, z)} of the village's cellar: the room's cells on the board (done «cellar») and the stores the board
    writes in it."""
    cells = set()
    try:
        cel = ctx.done("cellar")
    except Exception:      # noqa: BLE001
        cel = None
    if isinstance(cel, dict):
        try:
            import cellartree
            room = cellartree.room_cells(cel)       # (the corners and the two side middles: 15.11 the cellar grows)
        except Exception:      # noqa: BLE001
            room = cel.get("inside") or []
        cells |= {tuple(int(v) for v in c[:3]) for c in room if isinstance(c, list) and len(c) >= 3}
    view = getattr(ctx, "view", None) or {}
    for s in view.get("stores") or [] if isinstance(view, dict) else []:
        if s.get("cellar") and s.get("pos"):
            cells.add(tuple(int(v) for v in s["pos"][:3]))
    return cells


def stock(ctx):
    """[{code, n, where: bag|store|cellar, vessel?, fresh?, spoil?, servings?, sealed?, recipe?}] — every food of the
    place: the residents' bags (State.cs rows) and the place's stores by the census (its «food» rows when the mod writes
    them — freshness, servings, seal —, else its «items» by code)."""
    rows = []
    for r in list(ctx.residents()):
        for i in (ctx.body(r) or {}).get("bag") or []:
            if isinstance(i, dict) and item_value(i) and not i.get("rotten"):
                rows.append(dict(i, where="bag"))
    try:
        import stocks
        area = stocks.area(ctx.data, stocks.area_key(ctx.data, ctx.id)) or {}
        skip = stocks.reserved(ctx.data)
    except Exception:      # noqa: BLE001 — no census yet: the bags alone
        return rows
    cellar = _cellar_cells(ctx)
    for s in area.get("stores") or []:
        pos = tuple(int(v) for v in (s.get("pos") or [])[:3])
        if pos in skip or str(s.get("block") or "").startswith("pitkiln"):
            continue
        where = "cellar" if pos in cellar else "store"
        vessel = str(s.get("kind") or "") == "storagevessel" or str(s.get("block") or "").startswith("storagevessel")
        told = {}
        for i in s.get("food") or []:
            if isinstance(i, dict) and i.get("code"):
                code = str(i["code"]).split(":")[-1]
                told[code] = told.get(code, 0) + int(i.get("n") or 1)
                if item_value(dict(i, code=code)):
                    rows.append(dict(i, code=code, where=where, vessel=vessel))
        for code, n in (s.get("items") or {}).items():
            code = code.split(":")[-1]
            n = int(n or 0) - told.get(code, 0)      # (what the «food» rows did not tell: raw roots, an older census)
            if n > 0 and item_value({"code": code}):
                rows.append({"code": code, "n": n, "where": where, "vessel": vessel})
    return rows


def budget(ctx):
    """{sat, days, residents, perDay, rawRoots, pieces, winter} of the bot's place: the residents' bags and the place's
    stores."""
    rows = stock(ctx)
    pieces = {}
    sat = 0
    for i in rows:
        code = str(i.get("code") or "").split(":")[-1]
        n = int(i.get("n") or 1)
        pieces[code] = pieces.get(code, 0) + n
        sat += item_value(i) * n
    residents = list(ctx.residents())
    pace = paces(ctx.data)
    world = world_hunger(ctx.data)
    per_day = max(DAILY * 0.05, sum(DAILY * pace.get(str(r), world) for r in residents)) if residents else DAILY * world
    b = {"sat": sat, "days": sat / float(per_day), "residents": len(residents), "perDay": int(per_day),
         "rawRoots": sum(n for c, n in pieces.items() if RAW_ROOTS.match(c)), "pieces": sum(pieces.values())}
    try:
        b["winter"] = winter(rows, per_day, len(residents), *calendar(ctx))
    except Exception:      # noqa: BLE001 — no date, no state: the days alone
        b["winter"] = None
    return b


# ---- the winter's goal by the calendar ----

WINTER_FROM = 11            # the winter's food is eaten from 1 November (food-survival §10: зима с конца октября)
WINTER_TILL = 4             # until 1 April: the first sowing, greens and game again
PREP_FROM = 7               # from 1 July the stock is laid in (the progress expected grows to 1 by the winter)
MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
             "декабря")


def _dpm(data):
    """Days a month of the world: AdminLink's calendar, the world's config (admin-worldconfig.json), else 9."""
    for name, get in (("admin-players.json", lambda d: (d.get("cal") or {}).get("dpm")),
                      ("admin-worldconfig.json", lambda d: (d.get("active") or d.get("current") or {}).get("daysPerMonth"))):
        try:
            v = get(jsonio.read(os.path.join(str(data), name), {}))
            if v:
                return int(v)
        except (ValueError, TypeError, AttributeError):
            continue
    return 9


def calendar(ctx):
    """(day of the year from 0, days a month, temps) of the bot's place: the game's date in its state («1 апреля 4 года,
    19:01») or AdminLink's forecast; temps(d) — °C at DAY_HOURS of the day d from now (the forecast of the place, else
    the month's mean)."""
    fc = None
    try:
        import farmseason
        fc = farmseason.forecast(ctx.data, ctx.pos() if hasattr(ctx, "pos") else None)
    except Exception:      # noqa: BLE001
        fc = None
    if fc is not None:
        dpm, doy = fc.dpm, int(fc.days) % fc.n
        base = int(fc.days) * 24

        def temps(d):
            return [fc.temp(base + d * 24 + h) for h in DAY_HOURS]
        return doy, dpm, temps
    dpm = _dpm(ctx.data)
    m = re.match(r"(\d{1,2})\s+([а-яё]+)", (ctx.state() or {}).get("date") or "")
    if not m or m.group(2) not in MONTHS_RU:
        raise ValueError("no date")
    doy = MONTHS_RU.index(m.group(2)) * dpm + min(dpm, int(m.group(1))) - 1
    return doy, dpm, month_temps(doy, dpm)


def month_temps(doy, dpm):
    """temps(d) by the month's mean (MONTH_T), a flat day: no forecast."""
    year = 12 * dpm

    def temps(d):
        t = MONTH_T[min(11, ((doy + d) % year) // dpm)]
        return [t] * len(DAY_HOURS)
    return temps


def winter(rows, per_day, residents, doy, dpm, temps):
    """The winter's goal on day `doy` of the year: from 1 November to 1 April the village eats only its stock, per_day a
    day and the cold's more (COLD: outside a room below +2 °C). Before the winter — need: the whole winter; usable: what of the stock now lives to be eaten in it (kept
    untouched till then). In the winter — what is left of it from today. {need, have, usable, spoiled, short, toWinter,
    days, inWinter, expected, progress, residents, perDay, lost: [(code, satiety)…]}."""
    year = 12 * dpm
    start, end = (WINTER_FROM - 1) * dpm, (WINTER_TILL - 1) * dpm
    in_winter = doy >= start or doy < end
    if in_winter:
        eat_from, days = 0, (end - doy) % year
    else:
        eat_from = start - doy
        days = eat_from + (end + year - start)
    eat_days = days - eat_from
    eat = float(per_day) * COLD
    sim = spoilage(rows, eat, temps, eat_from, days)
    usable = sim["eaten"] + sim["left"]
    need = eat * eat_days
    prep = (PREP_FROM - 1) * dpm
    expected = 1.0 if in_winter else max(0.0, min(1.0, (doy - prep) / float(max(1, start - prep))))
    return {"need": need, "have": sim["total"], "usable": usable, "spoiled": sim["spoiled"],
            "short": max(0.0, need - usable), "toWinter": eat_from, "days": eat_days, "inWinter": in_winter,
            "expected": expected, "progress": (usable / need) if need > 0 else 1.0, "residents": residents,
            "perDay": per_day, "dpm": dpm, "doy": doy,
            "lost": sorted(((c, round(x)) for c, x in sim["lost"].items()), key=lambda kv: -kv[1])[:4]}


# How each kind is kept longer, in a player's way (food-survival §9) — said for what spoils most.
KEEP_HINTS = [
    (r"^(redmeat|poultry|bushmeat)-raw$|^fishraw-|^fish-raw$", "сырое мясо и рыба",
     "засолить в бочке (2 соли на кусок, 20 дней — потом год; целую рыбу — сначала разделать ножом) или сварить в рагу"),
    (r"^(redmeat|poultry|bushmeat)-cooked$|^fish-cooked|^fishchunk-", "жареное мясо", "съесть первым — держится 5 дней"),
    (r"^vegetable-cooked", "печёные корни", "жарить по нужде, а сырые корни хранить — сырые не портятся"),
    (r"^vegetable-|^mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)", "овощи", "в сосуд в погребе (овощи там лежат вчетверо дольше)"),
    (r"^grain-|^flour-", "зерно", "в сосуд в погребе (зерно там лежит вдвое дольше ещё)"),
    (r"^fruit-", "ягоды и плоды", "съесть первыми или сварить с мёдом в варенье"),
    (r"^bread-", "хлеб", "съесть первым"),
    (r"^(crock|claypot|bowl)-", "блюда", "в крынки и запечатать жиром или воском, крынки — в погреб"),
]


def _kind_of(code):
    for rx, name, how in KEEP_HINTS:
        if re.search(rx, code):
            return name, how
    return None, None


def _date(day, dpm):
    year = 12 * dpm
    day %= year
    m = min(11, day // dpm)
    return "%d %s" % (day - m * dpm + 1, MONTHS_RU[m])


def winter_words(w):
    """The winter's goal and its progress in a resident's words (numbers in servings of PORTION satiety)."""
    if not w:
        return ""
    res = max(1, int(w["residents"] or 1))
    need, usable = w["need"] / PORTION, w["usable"] / PORTION
    spoiled, short = w["spoiled"] / PORTION, w["short"] / PORTION
    till = _date((WINTER_TILL - 1) * w["dpm"], w["dpm"])
    if w["inWinter"]:
        head = "зима: до %s %d дн. — нужно ещё ≈%d порций" % (till, w["days"], round(need))
    else:
        head = "запас на зиму (с 1 ноября до %s, %d дн.; до зимы %d дн.): нужно ≈%d порций" % (
            till, w["days"], w["toWinter"], round(need))
    text = head + " (по %d сытости; ≈%d на жителя)" % (PORTION, round(need / res))
    text += " — в запасе ≈%d, до еды доживёт ≈%d" % (round(w["have"] / PORTION), round(usable))
    if spoiled >= 1:
        kinds = []
        for code, _ in w["lost"]:
            name, how = _kind_of(code)
            if name and name not in [k for k, _ in kinds]:
                kinds.append((name, how))
        text += ", испортится ≈%d%s" % (round(spoiled), (" (%s)" % ", ".join(k for k, _ in kinds)) if kinds else "")
    if short >= 1:
        text += "; не хватает ≈%d (≈%d на жителя)" % (round(short), round(short / res))
        if not w["inWinter"] and w["progress"] < w["expected"] - 0.1:
            text += " — отстаём от календаря"
    else:
        text += "; на зиму хватит"
    hows = []
    for code, _ in w["lost"]:
        name, how = _kind_of(code)
        if how and how not in [h for _, h in hows]:
            hows.append((name, how))
    if hows and spoiled >= 1:
        text += ". Сберечь: " + "; ".join("%s — %s" % nh for nh in hows[:3])
    return text


def soul_words(b):
    """The winter's stock for a soul's turn: no numbers, a share and the way it goes (docs/soul.md: a life, not a task)."""
    w = (b or {}).get("winter")
    if not w:
        return ""
    p = w["progress"]
    share = ("почти ничего" if p < 0.05 else "около десятой части" if p < 0.15 else "около четверти" if p < 0.35
             else "около половины" if p < 0.65 else "большая часть" if p < 0.95 else "всё")
    if w["inWinter"]:
        text = "Зима. Запаса еды деревни до весны %s." % ("хватит" if p >= 0.95 else "почти нет" if p < 0.05
                                                              else "— %s нужного" % share)
    else:
        soon = w["toWinter"] / float(max(1, w["dpm"]))
        when = ("через несколько дней" if w["toWinter"] <= 3 else "меньше чем через месяц" if soon < 1
                else "через месяц" if soon < 2 else "через %d месяца" % round(soon) if soon < 5 else "через полгода")
        # («еды», said twice: 17.11 «Проба» Ульяна read «запасено около четверти нужного» as the firewood's share)
        text = "Зима %s; еды на неё %s." % (when, "почти ничего не запасено" if p < 0.05 else "запасено %s нужного" % share)
    names = []
    for code, _ in w["lost"]:
        name, how = _kind_of(code)
        if name and name not in names:
            names.append(name)
    if names and w["spoiled"] >= PORTION:
        text += " До зимы испортится часть запаса: %s." % ", ".join(names[:2])
    return text


def words(b):
    """The budget in the residents' words."""
    days = b["days"]
    text = "еды на всех ≈%d сытости — на %s (%d жителей × ~%d в сутки; сырых корней в запасе %d)" % (
        b["sat"], ("%.1f дн." % days) if days < 10 else ("%d дн." % int(days)), b["residents"],
        b["perDay"] // max(1, b["residents"]), b["rawRoots"])
    if days < ALARM_DAYS:
        text += " — ТРЕВОГА: меньше %d дней, еда прежде стройки и всего прочего" % ALARM_DAYS
    elif days < LOW_DAYS:
        text += " — мало (меньше %d дней): добывать еду прежде стройки" % LOW_DAYS
    w = winter_words(b.get("winter"))
    if w:
        text += "; " + w
    return text


def board_row(b, rec=None):
    """The budget as the board keeps it (done «food-budget», the panel's «Поселения»): the days and the winter's goal."""
    import time
    rec = rec if isinstance(rec, dict) else {}
    row = {"at": round(time.time()), "sat": int(b["sat"]), "days": round(b["days"], 1), "rawRoots": b["rawRoots"],
           "residents": b["residents"], "perDay": b["perDay"],
           "daily": int(b["perDay"] // max(1, b["residents"] or 1)), "alarmAt": rec.get("alarmAt")}
    w = b.get("winter")
    if w:
        row["winter"] = {"need": round(w["need"] / PORTION), "usable": round(w["usable"] / PORTION),
                         "have": round(w["have"] / PORTION), "spoiled": round(w["spoiled"] / PORTION),
                         "short": round(w["short"] / PORTION), "toWinter": w["toWinter"], "days": w["days"],
                         "inWinter": w["inWinter"], "progress": round(w["progress"], 3),
                         "expected": round(w["expected"], 3), "portion": PORTION,
                         "lost": [_kind_of(c)[0] or c for c, _ in w["lost"][:3]]}
    return row


def world_hunger(data):
    """The world's playerHungerSpeed (GlobalConstants.HungerSpeedModifier, players and bots alike; «Наш» 0,5): the saved
    world's config as AdminLink writes it (admin-worldconfig.json «active», «current»), else serverconfig.json's
    WorldConfiguration (a new world's), else 1."""
    try:
        d = jsonio.read(os.path.join(str(data), "admin-worldconfig.json"), {})
        for k in ("active", "current"):
            v = (d.get(k) or {}).get("playerHungerSpeed")
            if v not in (None, ""):
                return float(v)
    except (ValueError, TypeError, AttributeError):
        pass
    try:
        v = ((jsonio.read(os.path.join(str(data), "serverconfig.json"), {}, encoding="utf-8-sig").get("WorldConfig")
              or {}).get("WorldConfiguration") or {}).get("playerHungerSpeed")
        if v not in (None, ""):
            return float(v)
    except (ValueError, TypeError, AttributeError):
        pass
    return 1.0


def paces(data):
    """{bot id: how fast it gets hungry, a player's pace at playerHungerSpeed 1 = 1}: bots.json «hunger» of each times its
    «hungerScale» (the admin panel's «Расход еды НПС», 25.10) times the world's playerHungerSpeed (world_hunger)."""
    m = jsonio.read(os.path.join(str(data), "claudebots", "bots.json"))
    if m is None:
        return {}
    scale = float(m.get("hungerScale") or 1) * world_hunger(data)
    return {str(b.get("id")): float(b.get("hunger") or 1) * scale for b in m.get("bots") or []}


def daily(data, bot=None):
    """A resident's satiety a game day in this world: DAILY × playerHungerSpeed × its own pace (bot None: a pace of 1)."""
    if bot is None:
        return DAILY * world_hunger(data)
    p = paces(data)
    return DAILY * p.get(str(bot), world_hunger(data))


def bag_words(rows):
    """A bag's food in satiety, for the resident's own line (20.10 e400: Богумила with 14 blueberries and 10 roasted roots
    in the list of her bag said «своей еды почти нет»): «своя еда в сумке ≈2520 сытости — 26 шт. (…); сырое ≈… —
    пожарить (…)», "" with none. rows: [(code, n)]."""
    ready, raw = {}, {}
    for code, n in rows:
        c = (code or "").split(":")[-1]
        if value(c):
            side = raw if RAW.search(c) else ready
            side[c] = side.get(c, 0) + int(n or 0)

    def part(d):
        return sum(value(c) * n for c, n in d.items()), sum(d.values()), ", ".join(
            "%s×%d" % kv for kv in sorted(d.items(), key=lambda kv: -value(kv[0]) * kv[1]))
    out = []
    if ready:
        sat, n, what = part(ready)
        out.append("своя еда в сумке ≈%d сытости — %d шт. (%s)" % (sat, n, what))
    if raw:
        sat, n, what = part(raw)
        out.append("сырое ≈%d — пожарить (%s)" % (sat, what))
    return "; ".join(out)


def main(argv):
    import ctl
    import routine
    bot = int(argv[0]) if argv else 11
    ctx = routine.Ctx(ctl.data_path(), bot, ctl.bots_list())
    b = budget(ctx)
    print(words(b))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
