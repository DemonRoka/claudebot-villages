"""«где …» — what a resident asks to find, in its own words, turned into the mod's `see` (Vision.cs: what a player standing
there would see) and into what the village knows (the stores' census, buildings, zones, the shared memory of places).

17.10.2026: «универсальная команда для дешёвого поиска всего, что можно найти, будь это блок, сущность или
особое место… но чтобы боты не абузили: руду под землёй найти нельзя, поверхностные залежи — в радиусе 128 блоков, иначе
перемещаться… симулировать реальное зрение игрока».

parse(words) → a query: {kind: object|block|tree|entity|item|stuff|place, what: [code starts or ~parts], label, wood,
has, n}. kind: object — the game's block entities (anvil, barrel, chest, bloomery…); block — blocks on the surface (ore
outcrops, clay, peat, reeds, berry bushes…); tree; entity — animals, traders, people; item — things lying on the ground;
stuff — a thing kept somewhere (in sight in piles and open racks, in the village's stores by the census); place — the
village's places (cellar, mill, store, plot, pen) by their names on the board, in buildings and zones.
mask_scan(text) — a scan with the cells inside solid ground hidden (no X-ray for the agents' own `scan`).
"""
import math
import re

import jsonio

RANGES = {"block": 128, "tree": 128, "object": 64, "entity": 64, "item": 24}

# (stems at a word's start, kind, what, label). The first that fits wins: longer, more special stems first.
TARGETS = [
    (("сыродут", "домниц", "блумер"), "object", ["bloomery"], "сыродутная печь"),
    (("угольн", "угольная"), "object", ["charcoalpit", "~doorkiln"], "угольная яма / камера"),
    (("ямн",), "object", ["pitkiln"], "ямная печь"),
    (("обжигов", "печь-улей", "улей-печь"), "object", ["doorkiln"], "печь для обжига"),
    (("наковал",), "object", ["anvil"], "наковальня"),
    (("горн",), "object", ["forge"], "горн"),
    (("мех",), "object", ["bellows"], "меха"),
    (("автомолот", "молот"), "object", ["helvehammerbase", "helvehammer"], "автомолот"),
    (("жернов", "мельничн"), "object", ["quern"], "жернова"),
    (("мельниц", "ветряк"), "object", ["windmillrotor"], "мельница (ветряк)"),
    (("костёр", "костер", "костр", "очаг"), "object", ["firepit"], "костёр"),     # (очаг: e16, «где очаг» — «не понял»)
    # «печь» alone is any of them, as a player looking round sees every one (16.11 «Проба» e154: Ульяна's «где печь» —
    # «не вижу» with a pit kiln burning 40 m off; she wrote to the elder «покажи, где печная зона» three times)
    (("печ",), "object", ["oven", "clayoven", "pitkiln", "doorkiln", "bloomery"],
     "печь (любая: хлебная, ямная, для обжига, сыродутная)"),
    (("тигел", "тигл"), "object", ["crucible"], "тигель"),
    (("форм",), "object", ["toolmold", "ingotmold", "moldrack"], "форма"),
    (("пресс",), "object", ["fruitpress"], "пресс"),
    (("бочк", "бочек", "бочон"), "object", ["barrel"], "бочка"),
    (("ведр", "вёдр", "ведер"), "object", ["woodbucket", "bucket"], "ведро"),
    (("кувшин", "сосуд"), "object", ["storagevessel"], "кувшин (сосуд для хранения)"),
    (("горш", "крынк", "горшок"), "object", ["crock", "claypot"], "горшок"),
    (("сундук",), "object", ["chest", "labeledchest", "trunk"], "сундук"),
    (("ящик",), "object", ["crate"], "ящик"),
    (("корзин",), "object", ["stationarybasket", "basket"], "корзина"),
    (("стойк", "полк", "витрин"), "object", ["toolrack", "shelf", "displaycase"], "стойка / полка"),
    (("кормушк", "корыт"), "object", ["trough"], "корыто"),
    (("гнезд", "курятн"), "object", ["henbox"], "гнездо"),
    (("поленниц", "куч"), "object", ["groundstorage"], "куча / поленница"),
    (("кроват",), "object", ["bed"], "кровать"),
    (("телепорт", "транслокат"), "object", ["statictranslocator"], "телепорт"),
    (("люк",), "object", ["trapdoor"], "люк"),
    (("двер",), "object", ["door"], "дверь"),
    (("калитк", "ворот"), "object", ["woodenfencegate", "roughhewnfencegate"], "калитка"),
    (("улей", "улья", "уль"), "block", ["skep", "wildbeehive"], "улей"),
    # blocks on the surface (a player sees an outcrop, not a vein)
    (("медн", "медь", "малахит", "самородн"), "block", ["~nativecopper", "~malachite", "~azurite"], "медь (руда)"),
    (("олов", "касситер"), "block", ["~cassiterite"], "олово (руда)"),
    (("желез", "гематит", "лимонит", "магнетит"), "block", ["~hematite", "~limonite", "~magnetite"], "железо (руда)"),
    (("золот",), "block", ["~gold"], "золото (руда)"),
    (("серебр",), "block", ["~silver"], "серебро (руда)"),
    (("уголь", "угля", "угл"), "block", ["ore-lignite", "ore-bituminouscoal", "ore-anthracite"], "уголь (залежь)"),
    (("руд",), "block", ["ore-", "looseores-"], "руда"),
    # lime rock: ground into lime at a quern (the tanner's lime water; limework.py, 19.10 «Инженер 4»)
    (("известня",), "block", ["rock-limestone", "loosestones-limestone", "rock-chalk", "loosestones-chalk", "~marble"],
     "известняк, мел, мрамор (на известь)"),
    (("мрамор",), "block", ["~marble"], "мрамор"),
    (("известь", "извести", "известью"), "stuff", ["lime"], "известь"),
    (("лейк",), "stuff", ["wateringcan-"], "лейка"),       # (the beds' watering can, clay: e15)
    (("огнеупорн",), "block", ["rawclay-fire"], "огнеупорная глина"),
    (("глин",), "block", ["rawclay-", "clay-"], "глина"),
    (("торф",), "block", ["peat-"], "торф"),
    (("песок", "песк"), "block", ["sand-"], "песок"),
    (("гравий", "гравия"), "block", ["gravel-"], "гравий"),
    (("тростн", "камыш", "рогоз"), "block", ["tallplant-coopersreed", "tallplant-papyrus", "tallplant-tule"], "тростник"),
    # 1.22 fruiting bushes (bushes.py; the 1.21 bigberrybush/smallberrybush are not in this world: 19.10 «где ягоды» found nothing)
    (("ягод", "куст"), "block", ["fruitingbush-"], "ягодные кусты"),
    (("гриб",), "block", ["mushroom-"], "гриб"),
    (("цвет",), "block", ["flower-"], "цветы"),
    (("трав",), "block", ["tallgrass-"], "высокая трава"),
    (("кремн", "кремен"), "block", ["looseflints-"], "кремень на земле"),
    (("камн", "камен", "валун"), "block", ["loosestones-", "looseboulders-"], "камни на земле"),
    (("хворост", "ветк", "палк"), "block", ["loosestick"], "палки на земле"),
    (("лёд", "лед", "льд"), "block", ["lakeice", "ice-"], "лёд"),
    # The sea is salt water (saltwater-*): fish, but no rinsing nor drinking (24.11 «Проба» e286: Ульяна rinsed at the sea
    # «no fresh water … within 32 m» ×3 — «где вода» saw nothing there, as it should: it finds fresh water only)
    (("море", "моря", "морск", "солён", "солен"), "block", ["saltwater-"], "море (солёная вода: не для мытья мисок и питья)"),
    (("вод",), "block", ["water-"], "вода (пресная)"),
    (("почв", "земл", "дёрн", "дерн"), "block", ["soil-"], "почва"),
    (("скал",), "block", ["rock-"], "скала (голый камень)"),
    # creatures
    (("овц", "овец", "муфлон", "баран", "ягн"), "entity", ["sheep"], "овцы / муфлоны"),
    (("свин", "кабан", "поросен", "поросён"), "entity", ["pig"], "свиньи"),
    (("кур", "петух", "цыпл"), "entity", ["chicken"], "куры"),
    (("коз",), "entity", ["goat"], "козы"),
    (("заяц", "зайц", "кролик"), "entity", ["hare"], "зайцы"),
    (("олен", "лос"), "entity", ["deer"], "олени"),
    (("волк", "волч"), "entity", ["wolf"], "волки"),
    (("медвед",), "entity", ["bear"], "медведи"),
    (("лис",), "entity", ["fox"], "лисы"),
    (("енот",), "entity", ["raccoon"], "еноты"),
    (("бродяг", "дрифтер"), "entity", ["drifter"], "бродяги"),
    (("торгов", "купец", "купц"), "entity", ["humanoid-trader", "~trader"], "торговцы"),
    (("игрок", "человек", "люд"), "entity", ["player"], "игроки"),
    (("животн", "зверь", "звер", "скот"), "entity", ["sheep", "pig", "chicken", "goat", "hare", "deer", "wolf", "bear", "fox"], "животные"),
    # things lying about
    (("вещ", "лежит", "добыч"), "item", [], "вещи на земле"),
    (("полен", "дров"), "stuff", ["firewood"], "дрова"),
    # the village's places, known by name (not seen)
    (("погреб", "подвал"), "place", ["погреб", "подвал"], "погреб / подвал"),
    (("склад",), "place", ["склад"], "склад"),
    (("огород", "грядк", "поле"), "place", ["огород", "грядк", "поле"], "огород"),
    (("загон",), "place", ["загон"], "загон"),
    (("мастерск", "кузниц"), "place", ["мастерск", "кузниц"], "мастерская"),
    (("дом", "хижин", "изб"), "place", ["дом", "хижин", "изб"], "дом"),
]
QUERN_STEMS = (("гранит", "rock-granite"), ("андезит", "rock-andesite"), ("базальт", "rock-basalt"), ("перидотит", "rock-peridotite"))
QUERN_RU = {"rock-granite": "гранит", "rock-andesite": "андезит", "rock-basalt": "базальт", "rock-peridotite": "перидотит"}
LIQUIDS = [(r"^вод", "waterportion"), (r"^рассол", "brineportion"), (r"^молок", "milkportion"), (r"^уксус", "vinegarportion"),
           (r"^м[её]д(а|ом|у)?$", "honeyportion"), (r"^сок(а|ом)?$", "juiceportion"), (r"^пив", "ale"), (r"^вин(о|а|ом)?$", "wine")]
# A kept thing named by what it is made into (not a deposit): «медные слитки» are ingots, not copper ore.
ITEM_FIRST = ("слит", "самород", "гвозд", "клещ", "доск", "брёв", "брев", "сено", "сноп", "кирпич", "семен", "семян",
              "инструм", "топор", "кирк", "лопат", "нож", "серп", "кос", "пил", "шкур", "кож", "мук", "зерн", "овощ", "мяс")
TREE_WORDS = ("дерев", "дерев", "рощ", "лес")
# Crops growing (e12, 12.11 «Проба»: «где дикая рожь» — «не понял, что искать», «где семена» — «не вижу», and the garden of
# 373 beds stood on 16): the game's seeds come from broken crops, wild ones too (blocktypes/plant/crop), not from grass.
# «культуры», «злаки», «колосья» are always crops; a crop by name only with «дикий» / «растущий» / «на корню» (else «где
# морковь» is the carrots kept in the stores, as before); with «семена» it is the seeds, a kept thing.
CROP_WORDS = ("культур", "злак", "колос", "колось")
CROP_WILD = ("дик", "растущ", "корню", "полев")
CROP_STEMS = (("репа", "turnip"), ("репу", "turnip"), ("репы", "turnip"), ("турнепс", "turnip"), ("морков", "carrot"),
              ("капуст", "cabbage"), ("подсолн", "sunflower"), ("тыкв", "pumpkin"), ("пастернак", "parsnip"),
              ("полб", "spelt"), ("спельт", "spelt"), ("пшениц", "spelt"), ("рожь", "rye"), ("ржи", "rye"), ("рожью", "rye"),
              ("амарант", "amaranth"), ("арахис", "peanut"), ("фенхел", "fennel"), ("лакриц", "licorice"),
              ("кассав", "cassava"), ("ананас", "pineapple"), ("соя", "soybean"), ("сои", "soybean"), ("сою", "soybean"),
              ("лён", "flax"), ("лен", "flax"), ("льна", "flax"), ("льном", "flax"), ("рис", "rice"), ("риса", "rice"),
              ("лук", "onion"), ("лука", "onion"))
CROP_WHOLE = {"рис", "риса", "лук", "лука", "соя", "сои", "сою", "лен", "льна", "льном", "ржи"}   # whole words only
SEED_WORDS = ("семен", "семян", "семя", "семеч")
# Fruit trees (18.10 «Инженер 4», orchardwork.py): seen by their crowns (fruittree-foliage on top of the columns — the stem
# under its crown is not in sight) and the cuttings on the ground; fruit_trees() makes one line a tree of them.
FRUIT_WORDS = ("яблон", "яблок", "груш", "вишн", "черешн", "персик", "слив", "олив", "апельсин", "манго", "личи", "гранат",
               "фрукт", "плодов", "плодо", "черен")
FRUIT_WHAT = ["fruittree-foliage", "fruittree-cutting", "fruittree-branch"]


def _stem(word, stems):
    w = word.lower().replace("ё", "е")
    return any(w.startswith(s.replace("ё", "е")) for s in stems)


def crop_kinds(words):
    """Growing crops asked for: [] — any crop («дикие культуры», «злаки»), [kinds] by name («дикая рожь» → [rye]); None —
    not crops (no crop word, a crop's name without «дикий»/«растущий», or its seeds: «семена ржи» are a kept thing)."""
    ws = [str(w).lower().replace("ё", "е") for w in words]
    if any(w.startswith(SEED_WORDS) for w in ws):
        return None
    kinds = []
    for w in ws:
        for stem, code in CROP_STEMS:
            s = stem.replace("ё", "е")
            # (short names whole: «лук» not «лукошко», «рис» not «рисунок»; long ones by their start)
            if (w == s if s in CROP_WHOLE else w.startswith(s)) and code not in kinds:
                kinds.append(code)
    general = any(w.startswith(CROP_WORDS) for w in ws) or (
        any(w.startswith(("овощ", "растени")) for w in ws) and any(w.startswith(CROP_WILD) for w in ws))
    if general:
        return kinds
    if kinds and any(w.startswith(CROP_WILD) for w in ws):
        return kinds
    return None


def crop_rows(seen, areas=()):
    """The crops seen, without those on the village's beds (areas [x1, z1, x2, z2] of the garden and plots: the eyes
    before the mod's `wild` was there), each with its ripeness: [(x, y, z, code, metres, rest)]."""
    import farmseason
    out = []
    for x, y, z, code, d, rest in seen:
        if any(min(a[0], a[2]) <= x <= max(a[0], a[2]) and min(a[1], a[3]) <= z <= max(a[1], a[3]) for a in areas or ()):
            continue
        m = re.match(r"^(?:game:)?crop-([a-z]+)-(\d+)$", code)
        if m:
            kind, stage = m.group(1), int(m.group(2))
            p = farmseason.CROPS.get(kind)
            ripe = p is not None and stage >= p[3]
            word = "спелая" if ripe else "зелёная, стадия %d%s" % (stage, " из %d" % p[3] if p else "")
            code = "%s (%s)" % (farmseason.RU.get(kind, kind), word)
        out.append((x, y, z, code, d, rest))
    return out


CROP_FACT = ("Сломанное растение роняет семя: спелое — 1–2 семени и плоды, зелёное — в среднем 0,7 семени и без плодов. "
             "Сломать: dig cells=[[x,y,z],…] only=crop- (выпавшее подбирается). Что стоит на пашне — чья-то грядка.")
SEED_FACT = ("Семена сами на земле не лежат, и трава их не даёт (с неё только сухая трава ножом или косой). Их роняют "
             "сломанные растения: дикие овощи и злаки на простой земле («где дикие культуры») и свои грядки при уборке; "
             "семена деревьев — только для рощи. Ещё семена продаёт торговец-земледелец («traders»).")


def _kept(code):
    """Whether the stores' census holds things of this code (a kept thing, not a block to look for)."""
    try:
        import stocks
        return bool(stocks.where("=" + code.lstrip("=~"), kinds=("store",)))   # (the whole code: «clay-» stays a deposit; inside an agent's «где» — what it knows of them)
    except Exception:      # noqa: BLE001
        return False


def item_code(words):
    """A kept thing by its Russian name (stocks.normalize per word, composed: «медные слитки» → ingot-copper), or None."""
    try:
        import stocks
    except Exception:      # noqa: BLE001
        return None
    base, material, other = None, None, None
    for w in words:
        w = str(w).lower()
        liquid = next((v for k, v in LIQUIDS if re.match(k, w)), None)
        if liquid:
            return liquid
        c = stocks.normalize(w)
        if c == w and re.search("[а-яё]", w):
            continue
        if c.endswith("-"):
            base = c
        elif c in ("copper", "tin", "iron", "bronze", "gold", "silver", "lead", "zinc", "tinbronze", "steel"):
            material = "tinbronze" if c == "bronze" else c
        else:
            other = c
    if base and material:
        return base + material
    return base or (material and "~" + material) or other


def parse(words, wood_code=None):
    """The query from the words after «где»: N, the target, «с …» what it holds (a chest with ingots, a barrel with water)."""
    words = [str(w) for w in words]
    n, rest = None, []
    for w in words:
        if w.isdigit():
            n = int(w)
        else:
            rest.append(w)
    has_words = []
    for i, w in enumerate(rest):
        if w.lower() in ("с", "со", "with"):
            has_words = rest[i + 1:]
            rest = rest[:i]
            break
    q = {"kind": None, "what": [], "label": None, "wood": None, "has": None, "n": n}
    if has_words:
        q["has"] = item_code(has_words)
    # A material and a place together — «каменный дом», «деревянный склад»: a building of the village by what it is made of
    # (buildingmat.py), not the stones lying about (15.11 «Проба» e106: «каменный дом» was read as «камни на земле»)
    import buildingmat
    mats, others = buildingmat.split(rest)
    if mats and others and not q["has"]:
        for stems, kind, what, label in TARGETS:
            if kind == "place" and any(_stem(w, stems) for w in others):
                q.update(kind="place", what=list(what), label=label, mats=mats)
                return q
    # a berry bush, of a kind by name (голубика, смородина красная…) — before the fruit trees («черенки смородины»)
    import bushes
    types, berry = bushes.types_of(rest)
    if berry and not q["has"]:
        what = ["fruitingbush-%s-%s" % (s, t) for t in types for s in ("wild", "grown")] if types else ["fruitingbush-"]
        label = "ягодные кусты" + (" (%s)" % ", ".join(bushes.TYPE_RU[t] for t in types) if types else "")
        q.update(kind="block", what=what, label=label, bush=True)
        return q
    # a fruit tree (яблоня, плодовые деревья, черенки) — before the trees for timber
    if any(_stem(w, FRUIT_WORDS) for w in rest) and not q["has"]:
        q.update(kind="block", what=list(FRUIT_WHAT), label="плодовые деревья", fruit=True)
        return q
    # a tree, or a kind of tree by name (дуб, сосны…)
    wood = next((wood_code(w) for w in rest if wood_code and wood_code(w)), None) if wood_code else None
    if wood or any(_stem(w, TREE_WORDS) for w in rest):
        q.update(kind="tree", wood=wood, label="деревья" + (" (%s)" % wood if wood else ""))
        return q
    if rest and re.match(r"^[a-z0-9~\-]+$", rest[0]) and _kept(rest[0]):
        # a code of a thing the stores keep: where it is kept, not a block (13.11 «Проба» e54: «где grain-rye» looked for
        # a block and said «не вижу», 13 rye lying in the cellar's jug)
        q.update(kind="stuff", has=rest[0], label=rest[0])
        return q
    if rest and re.match(r"^[a-z0-9~\-]+$", rest[0]):          # a code, as `find` took it: a block
        q.update(kind="block", what=[rest[0]], label=rest[0], crop=rest[0].startswith("crop-"))
        return q
    crops = crop_kinds(rest)
    if crops is not None and not q["has"]:
        import farmseason
        q.update(kind="block", what=["crop-%s-" % k for k in crops] or ["crop-"], crop=True,
                 label="растущие культуры" + (" (%s)" % ", ".join(farmseason.RU.get(k, k) for k in crops) if crops else ""))
        return q
    # Lime rock before the other words («камни известняка» — not any stones; «мел», not «мелкий» nor «мельница»).
    if any(w.lower() in ("мел", "мела", "мелу", "мелом") for w in rest):
        q.update(kind="block", what=["rock-chalk", "loosestones-chalk"], label="мел")
        return q
    for stems, kind, what, label in TARGETS:
        if stems[0] in ("известня", "мрамор") and any(_stem(w, stems) for w in rest):
            q.update(kind=kind, what=list(what), label=label)
            return q
    # The rock of a quern (4 whole blocks of it): «камень для жерновов», or the rock by name — not the quern itself.
    named = [code for w in rest for stem, code in QUERN_STEMS if _stem(w, (stem,))]
    if named or (any(_stem(w, ("жернов",)) for w in rest) and any(_stem(w, ("камн", "камен", "глыб", "пород")) for w in rest)):
        codes = named or ["rock-granite", "rock-andesite", "rock-basalt", "rock-peridotite"]
        q.update(kind="block", what=codes, label="камень для жерновов (%s)" % ", ".join(QUERN_RU[c] for c in codes))
        return q
    # A kind of coal by name («каменный уголь», «бурый уголь»): the seam of it, not the stones lying about («каменный» took
    # the first word, 20.11 «Проба» e257: «где каменный уголь» answered with loose stones)
    if any(re.match(r"^уг(?:оль|ля|лю|лём|лем|лей|лях|ли)$", w.lower()) for w in rest) and not q["has"]             and any(_stem(w, ("каменн", "бур", "антрацит")) for w in rest):
        brown = any(_stem(w, ("бур",)) for w in rest)
        q.update(kind="block", what=["ore-lignite"] if brown else ["ore-bituminouscoal", "ore-anthracite"],
                 label="%s уголь (залежь)" % ("бурый" if brown else "каменный"))
        return q
    if any(_stem(w, ITEM_FIRST) for w in rest) and not q["has"]:
        code = item_code(rest)
        if code:
            q.update(kind="stuff", has=code, label=" ".join(rest))
            return q
    # A kiln for pottery by any of its words, whatever comes first («печь обжига», «ямная печь», «печь ямная»; 23.10
    # Мирослав three steps from a pit kiln in the ground: «печь» alone took it for a cooking oven); a pit alone — either pit.
    if any(_stem(w, ("обжиг", "ямн")) for w in rest):
        q.update(kind="object", what=["pitkiln", "doorkiln"], label="печь для обжига (ямная или улей)")
        return q
    if any(w.lower() in ("яма", "ямы", "яму", "ямой", "ям") for w in rest) and not any(_stem(w, ("угольн",)) for w in rest):
        q.update(kind="object", what=["charcoalpit", "pitkiln"], label="яма (угольная или ямная печь)")
        return q
    for w in rest:
        for stems, kind, what, label in TARGETS:
            if _stem(w, stems):
                q.update(kind=kind, what=list(what), label=label)
                if kind == "stuff":
                    q.update(has=what[0], what=[])
                return q
    if q["has"] and not rest:
        q.update(kind="stuff", label=q["has"])
        return q
    code = item_code(rest)
    if code:
        q.update(kind="stuff", has=code, label=" ".join(rest))
    return q


LINE = re.compile(r"^(-?\d+) (-?\d+) (-?\d+) (\S+) \(([\d.]+) m(.*)\)$")


def fruit_trees(seen, n):
    """The fruit tree blocks seen, one row a tree: the crowns' blocks within 2 of each other (along x and z) are one tree,
    its row the nearest of them; a lone cutting is a row of its own."""
    trees = []
    for r in sorted(seen, key=lambda r: r[4]):
        if any(max(abs(r[0] - t[0]), abs(r[2] - t[2])) <= 2 for t in trees):
            continue
        trees.append(r)
    out = []
    for x, y, z, code, d, rest in trees[:n]:
        name = "черенок" if "cutting" in code else "плодовое дерево"
        out.append((x, y, z, name, d, rest))
    return out


def rows(text):
    """The `see` answer's lines: [(x, y, z, code, metres, rest)] and its notes."""
    out, notes = [], []
    for line in (text or "").splitlines():
        m = LINE.match(line.strip())
        if m:
            out.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), float(m.group(5)),
                        m.group(6).lstrip(", ;")))
        elif line.strip():
            notes.append(line.strip())
    return out, notes


SEE_NOTES = [(r"out under the sky", "под открытым небом"), (r"no sky in sight", "неба не видно (под землёй или в доме)"),
             (r"I see none within (\d+) m", r"в \1 м не видно"), (r"part of the land round is not loaded", "часть округи не загружена")]


def ru_note(note):
    note = note.strip("()")
    out = []
    if "out under the sky" in note:
        m = re.search(r"up to (\d+) m", note)
        out.append("под открытым небом, вижу поверхность до %s м и всё вокруг себя" % (m.group(1) if m else "?"))
    if "no sky in sight" in note:
        out.append("неба не видно (под землёй или в доме) — вижу только вокруг себя, до 24 м")
    m = re.search(r"(\d+) closed stores in sight", note)
    if m:
        out.append("закрытых хранилищ на виду: %s — что внутри, отсюда не видно (подойди и загляни, или «склады …»)" % m.group(1))
    if "loading now" in note:
        out.append("часть округи ещё грузится — посмотри снова через несколько секунд")
    elif "not loaded" in note:
        out.append("часть округи не загружена")
    return "; ".join(out)


def ru_rest(rest):
    import bushes
    if bushes.BUSH_REST.search(rest):          # a berry bush's: its berries, its info close (src/Bushes.cs)
        return bushes.ru_rest(rest)
    rest = rest.replace(" logs", " брёвен").replace(" log", " бревно").replace("young", "молодое, рубить рано")
    rest = rest.replace("closed, inside not seen from here", "закрыто, что внутри — не видно отсюда").replace("holds:", "в нём:")
    rest = rest.replace(", player", ", игрок").replace(", trader", ", торговец")
    # a hive's block info and a skep full of comb (src/Vision.cs, e349)
    rest = rest.replace("honeycomb ready", "соты готовы").replace("Nearby flowers:", "цветов рядом:")
    rest = re.sub(r"Population Size: ?(\w+)", lambda m: "пчёл: " + {"Poor": "мало", "Decent": "средне", "Large": "много"}.get(
        m.group(1), m.group(1)), rest)
    rest = re.sub(r"Will swarm in approx\. (\d+) days", r"рой примерно через \1 дн.", rest)
    rest = rest.replace("Will swarm in approx. one day", "рой примерно через день").replace(
        "Will swarm in less than a day", "рой меньше чем через день")
    return rest


def mask_scan(text):
    """A scan as the agent may see it: a cell inside solid ground (no air, water or plant beside it within the scan) is
    shown «#» — what is round the bot's own air, not a vein three blocks into the rock."""
    try:
        import lookaround
        grid, (x1, x2, z1, z2), (ymin, ymax) = lookaround.parse_scan(text)
    except Exception:      # noqa: BLE001
        return text
    open_ = {p for p, c in grid.items() if c in (".", "~") or re.match(r"^(tallgrass|flower|fern|snowlayer|torch)", c or "")}
    hidden = set()
    for p, c in grid.items():
        if p in open_:
            continue
        x, y, z = p
        if not any(q in open_ for q in ((x + 1, y, z), (x - 1, y, z), (x, y + 1, z), (x, y - 1, z), (x, y, z + 1), (x, y, z - 1))):
            hidden.add(p)
    if not hidden:
        return text
    out, y, z = [], None, None
    for line in text.splitlines():
        ym = re.match(r"^y=(-?\d+)$", line.strip())
        if ym:
            y, z = int(ym.group(1)), z1
            out.append(line)
            continue
        if y is not None and line.startswith("  ") and not line.startswith("legend"):
            row = list(line[2:])
            for i in range(min(len(row), x2 - x1 + 1)):
                if (x1 + i, y, z) in hidden:
                    row[i] = "#"
            out.append("  " + "".join(row))
            z += 1
            continue
        if line.startswith("legend"):
            line += ", # не видно (внутри сплошной породы)"
        out.append(line)
    return "\n".join(out)


# A drawn building's kind in the words a resident asks with (a plan being built is not in buildings.json yet).
PLAN_KIND_RU = {"storehouse": "склад", "hut": "дом", "house": "дом", "copy": "дом", "cellar": "погреб"}


def nearest_places(data, words, pos, limit=6, bot=None, mats=None):
    """The village's known places whose name has one of the words: buildings, zones, the board's places and plots.
    Given the asking bot of a village: its own village's only, and the buildings its neighbours are building by a plan
    (14.11 Зарево: Забава asked «где склад» while building her own — and was told only валундрагм's, 945 m off, and set
    off there)."""
    import os
    found = []

    def add(name, at, what):
        if at and len(at) >= 3:
            d = math.hypot(at[0] - pos[0], at[-1] - pos[-1]) if pos else 0
            found.append((d, "%s — %s (%d м, %s)" % (name, " ".join(str(int(v)) for v in at[:3]), d, what)))
    low = [w.lower() for w in words]
    mats = list(mats or [])
    made = []                           # (distance, line): buildings of the wanted kind that are not of the wanted material
    own_vid = own_name = None
    members = []
    if bot is not None:
        try:
            import village
            board = village.load(data)
            own_vid = village.place_of(board, int(bot))
            if own_vid is not None:
                own_name = str((village.village_of(board, own_vid) or {}).get("name") or "")
                members = [m for m in board.get("members") or {}            # («p:<name>» are the players)
                           if str(m).isdigit() and village.place_of(board, int(m)) == own_vid]
        except Exception:      # noqa: BLE001
            own_vid = None
    drawn = set()
    try:
        for b in (jsonio.read(os.path.join(data, "claudebots", "buildings.json"), {}, kind=dict).get("boxes") or []):
            name = str(b.get("name") or "")
            if own_name and b.get("village") and str(b["village"]) != own_name:
                continue
            drawn.add(str(b.get("plan") or ""))
            ru_kind = PLAN_KIND_RU.get(str(b.get("kind") or ""), "")
            if len(b.get("box") or []) == 6 and (any(w in name.lower() for w in low) or (ru_kind and any(w in ru_kind for w in low))):
                bx = b["box"]
                at = [(bx[0] + bx[3]) // 2, bx[1], (bx[2] + bx[5]) // 2]
                if mats:
                    import buildingmat
                    sh = buildingmat.shares(data, b)
                    if not buildingmat.has(sh, mats):
                        d = math.hypot(at[0] - pos[0], at[-1] - pos[-1]) if pos else 0
                        made.append((d, "%s — %s (%d м; стены: %s)" % (name, " ".join(str(int(v)) for v in at), d,
                                                                   buildingmat.words_of(sh) or "не знаю")))
                        continue
                    add(name, at, "постройка; стены: " + buildingmat.words_of(sh))
                else:
                    add(name, at, "постройка")
    except (OSError, ValueError):
        pass
    try:
        import zones
        for z in zones.registry(data)["zones"].values():
            if own_vid is not None and z.get("place") is not None and str(z["place"]) != str(own_vid):
                continue
            name = str(z.get("name") or z.get("id"))
            if any(w in name.lower() for w in low) and z.get("boxes") and not mats:      # (a zone has no walls to be of a material)
                bx = z["boxes"][0]
                add(name, [(bx[0] + bx[3]) // 2, bx[1], (bx[2] + bx[5]) // 2], "зона")
    except Exception:      # noqa: BLE001
        pass
    # Only when no such building or zone stands yet: each neighbour's newest plan of that kind (old drafts stay in the
    # folder: 14.11 валундрагм had six storehouse drafts beside its storehouse).
    for m in members if not found else []:
        folder = os.path.join(data, "claudebots", str(m), "plans")
        try:
            names = [f for f in os.listdir(folder) if f.endswith(".json") and not f.startswith("sample-")]
        except OSError:
            continue
        newest = {}
        for fn in names:
            if fn[:-5] in drawn:
                continue
            try:
                t = os.path.getmtime(os.path.join(folder, fn))
            except OSError:
                continue
            p = jsonio.read(os.path.join(folder, fn), None, kind=dict)
            if p is None:
                continue
            ru = PLAN_KIND_RU.get(str(p.get("kind") or ""))
            o, size = p.get("origin"), p.get("size") or [0, 0]
            if ru and o and any(w in ru for w in low) and t > newest.get(ru, (0,))[0]:
                newest[ru] = (t, fn[:-5], [o[0] + int(size[0]) // 2, o[1], o[2] + int(size[-1]) // 2])
        for ru, (_t, name, at) in newest.items():
            add(ru.capitalize(), at, "строится по чертежу %s" % name)
    found.sort()
    if mats and not found and made:
        # none of that material: said so, with the ones that stand (a player's «каменный дом» may be unwritten yet)
        made.sort()
        return ["такого по материалу в записях нет; есть другие: " + "; ".join(t for _, t in made[:3])]
    return [t for _, t in found[:limit]]
