"""Where things are: the stores' census of the mod (claudebots/stores.json: every store round each village's centre and
round the base's stores, once a minute, and what each player online carries), with what every bot has in its bag
(its state.json). The routine asks here instead of walking to the store to look (10.10).

22.11: what the body uses and what a resident knows are two things (storeknow.py). Without `view` every function here
is the whole census — for code and the admin. Words for an agent are made with view=storeknow.view(data, bot): closed
stores as that resident last saw them, no player's pockets.

  python claudebot/stocks.py [what] [--near x,z]      what lies where (all of it without what)
"""
import contextlib
import math
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctl  # noqa: E402
import items  # noqa: E402
import jsonio  # noqa: E402

STALE = 600         # a census older than this (seconds) is not trusted to say «there is none»

KIND_RU = {"chest": "сундук", "storagevessel": "кувшин", "crate": "ящик", "stationarybasket": "корзина", "trunk": "сундук",
           "labeledchest": "сундук", "pile": "куча", "wall": "у стены", "rack": "стойка", "moldrack": "стойка для форм"}
# What lies on the floor, leans on a wall, hangs on a rack, stands in the mold rack: no free places for anything.
NOT_STORES = ("pile", "wall", "rack", "moldrack")
# What the residents' turn line groups the stores' things by (the first group a code fits is its own).
GROUPS = [
    ("мусор", r"^(rot$|gravel-|soil-|bone|feather|plantdebris|rottenfood|flower-)"),
    # (07.11 «Брод» №41: трупные колокольчики с рубленых сосен лежали в погребе как еда — poison.py)
    ("ядовитое", r"^mushroom-(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b"),
    ("еда", items.FOOD_STOCK_GROUP),
    ("дерево", r"^(log-|logquad-|debarkedlog-|plank-|firewood|stick$|resin|treeseed-|bark)"),
    ("камень", r"^(stone-|cobblestone-|rock-|flint|looseflints|loosestones)"),
    ("глина и посуда", r"^(clay-|crock-|bowl-|claypot-|crucible-|storagevessel-|jug-|ingotmold-|toolmold-|shingle-|brick|refractory)"),
    ("металл и уголь", r"^(ingot-|nugget-|ore-|metalplate-|metalnail|workitem-|charcoal|coal|coke)"),
    ("инструменты", r"^((%s)-|tongs|firestarter$|.*head-|.*blade-)" % items.alt(items.tools("spear", "bow", "crowbar", "pan", "bucket", "torch", without=("tongs",)))),
    ("стройка", r"^(slantedroofing|thatch|hay-|door-|ladder-|wattle|roughhewn|toolrack|bed-|glass|planks-|daub|mudbrick|"
                r"packeddirt|drystone|cobblestonestairs|stonepath|crate|chest|basket|stationarybasket)"),
    ("трава и рогоз", r"^(drygrass|cattailtops|papyrustops|rope|reed|tallgrass|seeds-)"),
]


def _load(path):
    return jsonio.read(path)


# A read-only pass (the panel's «Умения и древо», 19.11: 152 s, 99 of them re-reading stores.json and every bot's
# routine.json 135 000 times while the tree checked its goals) opens read_cache(): within it a file is parsed once and
# holdings() built once — a snapshot of the pass. Per thread, so the service and other panel requests read as before;
# the objects are shared within the pass — do not mutate what _read/holdings return there.
_local = threading.local()


@contextlib.contextmanager
def read_cache():
    outer = getattr(_local, "cache", None) is not None
    if not outer:
        _local.cache = {}
    try:
        yield
    finally:
        if not outer:
            _local.cache = None


def pass_memo(key, make):
    """make() once per read-only pass (read_cache), else every time: the pass is a snapshot of a few seconds."""
    cache = getattr(_local, "cache", None)
    if cache is None:
        return make()
    k = ("memo", scope_key()) + tuple(key)
    if k not in cache:
        cache[k] = make()
    return cache[k]


# Inside passes a file is parsed again only when it changed (24.11, the 100-resident test: every poll and every turn's
# prompt parsed all 100 bodies' state.json and routine.json — 70 % of the service's one core in _load). Shared by the
# passes of every thread: the same no-mutation rule as within one pass. Outside a pass — a fresh parse, as ever.
_SHARED = {}


def _load_shared(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    hit = _SHARED.get(path)
    if hit is not None and hit[0] == key:
        return hit[1]
    v = _load(path)
    _SHARED[path] = (key, v)
    return v


def _read(path):
    return pass_memo(("file", path), lambda: _load_shared(path) if getattr(_local, "cache", None) is not None
                     else _load(path))


def census(data=None, view=None):
    if view is not None:
        return view
    seen = knower(data)
    if seen:
        return seen[2]
    return census_full(data)


def census_full(data=None):
    """The whole census, whatever words are being made: for building a view of it, and for a deed chosen mid-words."""
    return _read(os.path.join(data or ctl.data_path(), "claudebots", "stores.json")) or {}


# ---- words are being made for one resident (storeknow.words): the census is then what that resident knows ----

@contextlib.contextmanager
def knowing(data, bot, view):
    """Within it census(), area(), holdings(), where() of this data are the view: words for the agent of `bot`, however
    deep the helper that makes them. Deeds and planners are never called in it. The scope is the thread's own."""
    outer = getattr(_local, "knower", None)
    _local.knower = (os.path.abspath(data or ctl.data_path()), str(bot), view)
    try:
        yield view
    finally:
        _local.knower = outer


def knower(data=None):
    """(data, bot, view) while words are being made for a resident of this data, else None (the body, the admin)."""
    seen = getattr(_local, "knower", None)
    if seen and (data is None or os.path.abspath(data) == seen[0]):
        return seen
    return None


def scope_key():
    """For a cache of anything counted from the census: whose words it was counted for, None for the whole census."""
    seen = getattr(_local, "knower", None)
    return seen[1] if seen else None


@contextlib.contextmanager
def whole():
    """The whole census inside words: a deed's own choice."""
    outer = getattr(_local, "knower", None)
    _local.knower = None
    try:
        yield
    finally:
        _local.knower = outer


def reserved(data=None):
    """Cells whose things are not to be taken: the firewood piles of a charcoal pit (the carpenter's routine, flag
    charpit; 11.10 Ждана went for firewood to the pit's piles under the soil)."""
    data = data or ctl.data_path()
    cells = set()
    for b in ctl.bots_list():
        rt = _read(os.path.join(data, "claudebots", str(b.get("id")), "brain", "routine.json")) or {}
        flags = rt.get("flags") or {}
        pit = flags.get("charpit") or {}
        for k in ("a", "b"):
            if isinstance(pit.get(k), list) and len(pit[k]) >= 3:
                cells.add(tuple(int(v) for v in pit[k][:3]))
        # Pit kilns (the game's kiln is a ground storage too: its firewood showed as a pile to take from).
        for p in [k.get("pit") for k in flags.get("kilns") or [] if isinstance(k, dict)] + list(flags.get("kiln-pits") or []):
            if isinstance(p, list) and len(p) >= 3:
                cells.add(tuple(int(v) for v in p[:3]))
    return cells


def holdings(data=None, view=None):
    """Every place a thing lies: [{where, kind, pos, code, n, t, area}] — stores, bots' bags, players. view: as one
    resident knows it (storeknow.view) — closed stores by its looks, no players."""
    data = data or ctl.data_path()
    if view is not None:
        return _holdings(data, view)
    return pass_memo(("holdings", data), lambda: _holdings(data))


def _holdings(data, view=None):
    out = []
    c = census(data) if view is None else view
    skip = reserved(data)
    for a in c.get("areas") or []:
        for s in a.get("stores") or []:
            if tuple(int(v) for v in (s.get("pos") or [])[:3]) in skip or str(s.get("block") or "").startswith("pitkiln")                     or s.get("pit"):
                continue                    # a charcoal pit's piles (the census sees them, Charcoal.cs InCharcoalPit), a pit kiln's fuel and pieces: not to be taken
            for code, n in (s.get("items") or {}).items():
                out.append({"where": "%s %s" % (KIND_RU.get(s.get("kind"), s.get("kind")), " ".join(str(v) for v in s["pos"])),
                            "kind": "store", "store": s.get("kind"), "pos": s["pos"], "code": code, "n": n, "t": s.get("seen") or a.get("t"),
                            "area": a.get("key"), "free": s.get("free")})
    for p in c.get("players") or []:
        for code, n in (p.get("items") or {}).items():
            out.append({"where": "у %s" % p.get("name"), "kind": "player", "who": p.get("name"), "pos": p.get("pos"),
                        "code": code, "n": n, "t": p.get("t")})
    # Words for a resident (a view, or inside storeknow.words): its own bag, and of the others only what is in their
    # hands — a player sees that, not what lies in another's bag (the owner's decision 23.11).
    seen = (view.get("viewer"), True) if view is not None else ((knower(data)[1], True) if knower(data) else (None, False))
    for b in ctl.bots_list():
        st = _read(os.path.join(data, *b["state"].split("/"))) if b.get("state") else None
        body = (st or {}).get("bot") or {}
        if not body:
            continue
        have = {}
        if not seen[1] or str(b.get("id")) == str(seen[0]):
            for i in body.get("bag") or []:
                have[i.get("code")] = have.get(i.get("code"), 0) + int(i.get("n") or 1)
        hands = body.get("hands") or {}
        from carried import hand_stack
        for h in (hands.get("right"), hands.get("left")):
            stack = hand_stack(h)
            if stack:
                code = stack["code"]
                have[code] = have.get(code, 0) + int(stack.get("n", 1))
        hand_only = seen[1] and str(b.get("id")) != str(seen[0])
        for code, n in have.items():
            if code:
                out.append({"where": ("в руках: %s" if hand_only else "сумка: %s") % b.get("name"), "kind": "bot",
                            "who": b.get("name"), "bot": b.get("id"),
                            "pos": body.get("pos"), "code": code, "n": n, "t": st.get("ts")})
    return out


# What the residents call things (10.10 Тихон asked for «глина», found nothing and went digging, while 139 lay in the
# stores): a Russian word, or the English one an agent may use, is looked up by its codes.
# (26.10 «Железный Брод»: «whereis рогоз» — «нигде не видно» by 75 cattail tops in a basket and a bag; «верхушки рогоза»
# is what the skill tree calls them: the tops first, «рогоз» alone — tops and roots.)
WORDS = {"верхушк": "cattailtops", "рогоз": "cattail", "глин": "clay-", "clay": "clay-", "дров": "=firewood", "полен": "=firewood", "firewood": "=firewood",
         "доск": "plank-", "брев": "log-placed-", "брёв": "log-placed-", "бревн": "log-placed-", "log": "log-placed-",
         "камн": "stone-", "камен": "stone-", "stone": "stone-", "сено": "hay-normal", "сноп": "hay-normal",
         "трав": "=drygrass", "grass": "=drygrass", "кремн": "=flint", "кремен": "=flint", "палк": "=stick",
         "кровл": "slantedroofing", "скат": "slantedroofing", "ящик": "crate", "сундук": "chest", "гвозд": "metalnails",
         "реп": "vegetable-turnip", "семен": "seeds-", "семян": "seeds-", "факел": "torch-", "соломенн": "slantedroofing",
         # (12.10: «склады клещи» found nothing — tools, metal, fuel and kitchen things by their Russian names too)
         "клещ": "tongs", "молот": "hammer", "кирк": "pickaxe", "топор": "axe", "пил": "saw", "нож": "knife",
         "лопат": "shovel", "мотыг": "hoe", "коса": "scythe", "косу": "scythe", "ножниц": "shears", "долот": "chisel",
         "угол": "charcoal", "угл": "charcoal", "слит": "ingot-", "самород": "nugget-", "руд": "ore-", "медь": "copper",
         "медн": "copper", "олов": "tin", "желез": "iron", "бронз": "bronze", "соль": "salt", "мук": "flour-",
         "хлеб": "bread-", "мяс": "meat", "рыб": "fish", "солом": "thatch", "верёв": "rope", "верев": "rope",
         "смол": "resin", "кувшин": "storagevessel", "миск": "bowl-", "горш": "claypot", "тигел": "crucible",
         "форм": "mold", "стойк": "toolrack", "головк": "head-", "гравий": "gravel-", "гравия": "gravel-",
         "почв": "soil-", "земл": "soil-", "гнил": "rot", "морков": "vegetable-carrot", "капуст": "vegetable-cabbage",
         "лук": "vegetable-onion", "зерн": "grain-"}
# (16.11 «Проба»: e169 «запасы сосуд» — «0 видов» by 18 raw vessels in a basket; e178 «склады щуп» — «нет», and the
# prospecting pick the elder gave was «геологический молоток», the game's own name — before «молот»; e174 a poultice)
WORDS = dict({"геологическ": "prospectingpick", "щуп": "prospectingpick", "сосуд": "storagevessel",
              "припарк": "poultice", "бинт": "bandage", "повязк": "bandage"}, **WORDS)

# Ores and their nuggets by name, before the single stems above (01.11 Железный Брод №31: Велимир put 22
# ore-poor-cassiterite-granite into the basket 512128 116 513831 and `whereis касситерит` said «нигде не видно» — no
# word for it; «оловянная руда», «медная руда» went to every ore by «руд», «самородки олова» to every nugget). A chunk of
# ore is <grade>-<ore>-<rock> in its code (ore-poor-cassiterite-granite, crystalizedore-…): «-cassiterite-» is the ore
# and not its nugget. Several kinds: «a|b» (the mod's Matcher takes it too).
# A mineral by its name alone is its ore and its nuggets both, as a player calls them (16.11 «Проба» e164: Лука with
# 160 nugget-bismuthinite in his bag — `склады висмутин` «нет», `whereis висмутин` «нигде не видно», and he asked the
# elder where to put them); «… руда» is the ore, «самородки …» the nuggets.
PHRASES = ((r"оловянн\w* руд|руд\w* олов|касситерит\w* руд|руд\w* касситерит", "-cassiterite-"),
           (r"самород\w* олов|оловянн\w* самород|самород\w* касситерит", "=nugget-cassiterite"),
           (r"касситерит", "-cassiterite-|=nugget-cassiterite"),
           (r"самород\w* мед|медн\w* самород", "=nugget-nativecopper|=nugget-malachite"),
           (r"малахит", "-malachite-|=nugget-malachite"),
           (r"медн\w* руд|руд\w* мед|самородн\w* мед", "-nativecopper-|-malachite-"),
           (r"лимонит", "-limonite-|=nugget-limonite"), (r"гематит", "-hematite-|=nugget-hematite"),
           (r"магнетит", "-magnetite-|=nugget-magnetite"),
           (r"железн\w* руд|руд\w* желез", "-limonite-|-hematite-|-magnetite-"),
           (r"цинков\w* руд|сфалерит\w* руд", "-sphalerite-"), (r"сфалерит", "-sphalerite-|=nugget-sphalerite"),
           (r"висмутов\w* руд|висмутин\w* руд", "-bismuthinite-"), (r"самород\w* висмут", "=nugget-bismuthinite"),
           (r"висмутин", "-bismuthinite-|=nugget-bismuthinite"),
           (r"свинцов\w* руд|галенит\w* руд", "-galena-"), (r"галенит", "-galena-|=nugget-galena"))


def phrase(what):
    """The codes of an ore or its nuggets named in words (PHRASES), or None."""
    w = (what or "").strip().lower().replace("ё", "е")
    for rx, v in PHRASES:
        if re.search(r"(?<![а-я])(?:%s)" % rx, w):
            return v
    return None


_GAME_INDEX = []
GAME_MAX = 24               # more things than this by one word: too vague to look for
ENDINGS2 = ("ой", "ей", "ам", "ям", "ах", "ях", "ом", "ем", "ию", "ия", "ые", "ых", "ую", "ая", "ое", "ий", "ый", "ов", "ев")


def _game_index():
    """[(code, is_item, (name's words…))] of the game's own Russian names (scene._lang: game/lang/ru.json)."""
    if not _GAME_INDEX:
        try:
            import scene
            exact, _ = scene._lang()
        except Exception:      # noqa: BLE001
            exact = {}
        for k, v in exact.items():
            code = re.sub(r"^(?:item-|block-normal-|block-)", "", k)
            words = tuple(re.findall(r"[а-я]+", v.lower().replace("ё", "е")))
            if words:
                _GAME_INDEX.append((code, k.startswith("item-"), words))
    return _GAME_INDEX


def game_words(what):
    """The codes of the things whose name in the game has the word(s) — «клюква», «клюквы» → =fruit-cranberry —, as
    «=a|=b», or None (no word of four letters and more, nothing, or too many: then things carried only).
    16.11 «Проба» e179: Марфа's `склады клюква` — «нет» with 41 cranberries in the stores of валундрагм: WORDS has no
    berries; the game's own names have them all."""
    found = None
    for w in re.findall(r"[а-яё]+", (what or "").lower().replace("ё", "е")):
        if len(w) < 4:
            continue
        # the word without its ending: «клюквы» → «клюкв», «черника» → «черник» (not «черни-ла»)
        stem = w[:-2] if len(w) >= 7 and w[-2:] in ENDINGS2 else w[:-1] if len(w) >= 5 and w[-1] in "аяыиуюеоьй" else w
        # (the noun itself in any case, not a word made of it: «клюквенный сок», «ореховый плот»)
        hit = {(code, item) for code, item, words in _game_index()
               if any(t.startswith(stem) and len(t) - len(stem) <= 3 for t in words) and not code.startswith("handbook")}
        if hit:
            found = hit if found is None else (found & hit or found)
    if not found:
        return None
    codes = sorted(c for c, _ in found)
    if len(codes) > GAME_MAX:
        codes = sorted(c for c, item in found if item)
    if not codes or len(codes) > GAME_MAX:
        return None
    return "|".join("=" + c for c in codes)


COAL_ANY = "charcoal|ore-lignite|ore-bituminouscoal|ore-anthracite|coke"
COAL_RX = r"^(?:(древесн\w*|каменн\w*|бур\w*|ископаем\w*)\s+)?уг(?:оль|ля|лю|лём|лем|лей|лях|ли)$"
COAL_WAYS = ("Где взять уголь: 1) со склада (строки выше: и древесный, и каменный, бурый уголь, антрацит — горн жжёт любой из них; "
             "железу нужны мехи); 2) из своей ямы: `хочу уголь N да` — место, яма, дрова, розжиг, ожидание, выкопать "
             "(прогоревшую пустую яму закладывают заново: `яма заложить`; как устроена — `help угольная-яма`, кто держит — "
             "`coalpit`); 3) залежь каменного/бурого угля выходит на поверхность — `где уголь`, в толще — `vein what=coal`; "
             "4) торговцы — `traders`. Яма — твой собственный путь: не жди, пока покажут ящик или скажут, где взять.")


def coal_words(what):
    """«уголь», «каменный уголь» in a resident's words: the codes of every coal that burns in a forge (the census
    names charcoal only by «уголь» — 20.11 «Проба» e257: `склады уголь` said «нет» over 560 pieces of bituminous coal in
    a crate and the one asking sent the elder to show him a crate). None when it is not a coal word."""
    m = re.match(COAL_RX, (what or "").strip().lower())
    if not m:
        return None
    kind = m.group(1) or ""
    if kind.startswith("древесн"):
        return "charcoal"
    if kind.startswith("каменн"):
        return "ore-bituminouscoal|ore-anthracite"
    if kind.startswith("бур"):
        return "ore-lignite"
    return COAL_ANY


def normalize(what):
    """The code part to look for: as given when it is a code, else the word's codes."""
    w = (what or "").strip().lower()
    if w.startswith("=") or re.match(r"^[a-z0-9\-]+$", w) and w not in ("clay", "log", "stone", "firewood", "grass"):
        return w
    p = phrase(w)
    if p:
        return p
    if re.match(r"^(рожь|ржи\b|ржан|рожью)", w):     # (13.11 «Проба» e54: «где рожь» — «не понял, что искать»)
        return "grain-rye"
    for k, v in WORDS.items():
        if w.startswith(k) or k in w:
            return v
    return game_words(w) or w


def matches(code, what):
    """what: a part of the code (log, plank, slantedroofing-thatch), =code for exactly that one, or several «a|b»."""
    if "|" in what:
        return any(matches(code, p) for p in what.split("|") if p)
    code = (code or "").split(":")[-1]
    if what.startswith("="):
        return code == what[1:]
    return what in code


def where(what, near=None, data=None, kinds=("store", "bot", "player"), view=None):
    """The places holding `what`, nearest store first (then bots, then players), each with how many and how old."""
    rows = [h for h in holdings(data, view) if h["kind"] in kinds and matches(h["code"], what)]

    def key(h):
        d = 0
        if near and h.get("pos"):
            d = math.dist([near[0], near[-1]], [h["pos"][0], h["pos"][-1]])
        return ({"store": 0, "bot": 1, "player": 2}[h["kind"]], d)
    rows.sort(key=key)
    return rows


def store_with(what, n=1, near=None, data=None, area=None, available=None):
    """The nearest store that holds `what` (and, given area, in that census area): (pos, have) — or (None, 0) when the
    census is fresh and none holds it, or (None, None) when the census does not know (old, or that area unseen)."""
    c = census(data)
    if not c or time.time() - (c.get("ts") or 0) > STALE:
        return None, None
    if area and not any(a.get("key") == area for a in c.get("areas") or []):
        return None, None
    rows = [h for h in where(what, near, data, kinds=("store",))
            if (not area or h.get("area") == area) and (available is None or available(h))]
    if not rows:
        return None, 0
    best = max(rows[:3], key=lambda h: h["n"]) if rows[0]["n"] < n else rows[0]
    return best["pos"], best["n"]


def behind_seal(data=None):
    """{(x, y, z)} of the stores of the board behind a cellar's seal: a take or a putaway there goes the cellar's way —
    the seal dug, in, out, the seal back (macros.sealed) — never a walk to the store as to any other (27.10 Железный
    Брод, the player in the game: residents on the cellar's roof, turning — the compost's and restock's takes from its
    vessel)."""
    try:
        import village
        b = village.load(data or ctl.data_path())
    except Exception:      # noqa: BLE001
        return set()
    out = set()
    for v in (b.get("villages") or []) + [b]:
        for s in (v or {}).get("stores") or []:
            p = s.get("pos") or []
            if len(p) >= 3 and (s.get("cellar") or s.get("seal")):
                out.add(tuple(int(c) for c in p[:3]))
    return out


def cellars(data=None):
    """The board's stores behind a cellar's seal (with seal, outside — what macros.sealed takes)."""
    try:
        import village
        b = village.load(data or ctl.data_path())
    except Exception:      # noqa: BLE001
        return []
    return [s for v in (b.get("villages") or []) + [b] for s in (v or {}).get("stores") or []
            if len(s.get("pos") or []) >= 3 and (s.get("cellar") or s.get("seal"))]


def cellar_of(pos, data=None, metas=None):
    """The cellar's store (its board record) a store at pos stands in — that very one, or another vessel in the same
    room (3 cells round, one up or down: the room's floor — 15.11 Зарево: the yard's piles over the cellar, two up on the
    ground, were «в погребе, за заслонкой», sticks ~210 and ore ~40; restock would open the seal for them) —, else None."""
    if not pos or len(pos) < 3:
        return None
    for s in cellars(data) if metas is None else metas:
        if all(abs(int(s["pos"][i]) - int(pos[i])) <= (1 if i == 1 else 3) for i in range(3)):
            return s
    return None


def stores_for(what, n=1, near=None, data=None, area=None, available=None, limit=4, cellar=False):
    """The stores to make up n of `what`, nearest first: [(pos, have)] — as many as it takes, at most `limit` (25.10 e491:
    four iron pickaxes lay one to a chest, and «restock n=4» went to one of them). [] when the census is fresh and none
    holds it, None when the census does not know. cellar: the stores behind a cellar's seal only (they are left out
    otherwise: taken from by the cellar's way, macros.sealed)."""
    c = census(data)
    if not c or time.time() - (c.get("ts") or 0) > STALE:
        return None
    if area and not any(a.get("key") == area for a in c.get("areas") or []):
        return None
    per = {}
    shut = behind_seal(data)
    metas = cellars(data)
    for h in where(what, near, data, kinds=("store",)):
        if (area and h.get("area") != area) or (available is not None and not available(h)):
            continue
        key = tuple(int(v) for v in h["pos"][:3])
        if (key in shut or (cellar and cellar_of(key, metas=metas) is not None)) != bool(cellar):
            continue                        # the cellar's: taken from only by its own way (macros.sealed)
        per[key] = per.get(key, 0) + int(h.get("n") or 0)
    out, total = [], 0
    for key, have in per.items():           # (where() sorts the nearest first; a dict keeps that order)
        if have <= 0:
            continue
        out.append((list(key), have))
        total += have
        if total >= n or len(out) >= limit:
            break
    return out


def ago(t):
    if not t:
        return "?"
    s = time.time() - t
    return "только что" if s < 90 else "%d мин назад" % (s // 60) if s < 3600 else "%d ч назад" % (s // 3600)


# ---- a resident's own place: what its stores hold (12.10, e42: «нпс должны чётко и всегда знать, где и в
# каких сундуках на базе что есть, и иметь возможность провести сканирование всех сундуков на своих базах») ----

def area_key(data, bot):
    """The census area of the bot's place: «village-N», or «base» for the player's base."""
    import village
    vid = village.place_of(village.load(data), int(bot))
    return ("village-%s" % vid) if vid is not None else "base"


def area(data, key, view=None):
    return next((a for a in (census(data) if view is None else view).get("areas") or [] if a.get("key") == key), None)


# ---- the cellar keeps food only (15.11 «Проба»: «не складывать туда всякий мусор, а только еду, когда сам
# погреб будет достроен»): what a cellar's store may hold, what in it is junk, how many places for food are free there ----

# Grain, vegetables, fruit, roots, meat and fish, meals (a bowl, a crock, a pot with one), salted, cured and pickled things,
# dairy, eggs, and the seeds for the next sowing (the vessels keep them too). Not poison mushrooms (group «ядовитое»).
CELLAR_FOOD = items.FOOD_CELLAR
CELLAR_LOW = 12             # free places for food in the cellar's stores: fewer than this and the cellar grows


def cellar_food(code):
    """Whether a thing (its code, or the start of one: «vegetable», «grain-rye») may lie in a cellar's store."""
    c = str(code or "").split(":")[-1].strip().lstrip("=")
    if not c or group_of(c) == "ядовитое":
        return False
    return bool(CELLAR_FOOD.match(c) or CELLAR_FOOD.match(c + "-"))


def in_cellar(pos, data=None, metas=None):
    """Whether a store at pos stands in a cellar (cellar_of: that very store of the board, or one in the same room)."""
    return cellar_of(pos, data, metas) is not None


def cellar_junk(a, data=None, metas=None):
    """[(store row, code, n)] of what lies in the cellar's stores of the census area `a` and is no food, most first."""
    metas = cellars(data) if metas is None else metas
    out = []
    for s in (a or {}).get("stores") or []:
        if s.get("kind") in NOT_STORES or not s.get("pos") or not cellar_of(s["pos"], metas=metas):
            continue
        for code, n in (s.get("items") or {}).items():
            code = str(code).split(":")[-1]
            if int(n or 0) > 0 and not cellar_food(code):
                out.append((s, code, int(n)))
    out.sort(key=lambda r: -r[2])
    return out


def junk_fit(a, data=None, bag_places=12, metas=None):
    """(store row, code, k) of the cellar's junk that can be carried out and put away now: the first of cellar_junk — most
    first — whose k (what the bag's places take, whole stacks) has room in the ordinary stores (room(): the cellar's vessels are
    left out of it); None when no normal store has the room (the carry-out would take it into the bag and find nowhere to put it)."""
    general = room(a, data)[0]
    for s, code, n in cellar_junk(a, data, metas):
        k = min(n, max(1, bag_places) * max(1, stack_of(code)))
        if general >= places_needed({code: k}):
            return s, code, k
    return None


def cellar_food_room(a, data=None, metas=None):
    """(free places, places in all) of the cellar's stores of the census area `a`."""
    metas = cellars(data) if metas is None else metas
    free = total = 0
    for s in (a or {}).get("stores") or []:
        if s.get("kind") in NOT_STORES or not s.get("pos") or not cellar_of(s["pos"], metas=metas):
            continue
        free += int(s.get("free") or 0)
        total += int(s.get("slots") or 0)
    return free, total


VESSEL_FOOD_KEEP = 12       # free places of the village's vessels kept for its food; past them a vessel takes anything


def vessel_spare(a, data=None):
    """Free places of the place's vessels (not the cellar's) past VESSEL_FOOD_KEEP: room for anything, not only food
    (15.11 «Проба», Зарево e121, староста: «не могут нормально разгрузиться на склад, хотя там есть место» — the six
    baskets had 3 free places, the five vessels 37; clay, logs and sticks went round in the bags; 14.11: the
    storage vessels are the village's new stores when the chests are full)."""
    metas = None
    try:
        metas = cellars(data) if data else None
    except Exception:      # noqa: BLE001
        metas = None
    free = 0
    for s in (a or {}).get("stores") or []:
        if s.get("kind") != "storagevessel":
            continue
        if metas and cellar_of(s.get("pos"), metas=metas):
            continue                        # (the cellar's: the food's alone)
        free += int(s.get("free") or 0)
    return max(0, free - VESSEL_FOOD_KEEP)


def room(a, data=None):
    """(free places that take anything, places of that kind in all, free places in empty crates): a crate takes one kind
    only, so its free places are no room for the rest (12.10 the village counted 120 free with every chest full); the
    vessels' free places past the food's (vessel_spare) take anything too."""
    general = total = empty = 0
    general += vessel_spare(a, data)
    for s in (a or {}).get("stores") or []:
        kind, free, slots = s.get("kind"), int(s.get("free") or 0), int(s.get("slots") or 0)
        if kind in NOT_STORES:
            continue
        if kind == "crate":
            if not s.get("items"):
                empty += free
            continue
        if kind == "storagevessel":
            continue                        # kept for food (the village's rule): food_room
        general += free
        total += slots
    return general, total, empty


def food_room(a):
    """(free places, places in all) of the vessels: the village keeps a vessel for food, grain and seeds — there they
    spoil slower (the game takes anything into it: its storageType is read by no code in 1.22, the stand 27.10 put
    64 charcoal in one); 26.10 Железный Брод: «свободно 6 из 28», five of them in the cellar's
    vessel, and the coal and logs found «no store with room»)."""
    free = total = 0
    for s in (a or {}).get("stores") or []:
        if s.get("kind") == "storagevessel":
            free += int(s.get("free") or 0)
            total += int(s.get("slots") or 0)
    return free, total


# ---- what a place uses of a thing (31.10 «Железный Брод» №22: «впрок» dug clay and split firewood up to four times the
# board's stock — 448 clay in the baskets, 256 firewood on the woodpile — while the stores had no place left and the bags
# filled up; the stock ahead is now what the village uses in some days, measured) ----

USE_FILE = "stock-use.json"
USE_EVERY = 0.2             # game days between two samples of a place's stock of a thing
USE_SPAN = 5.0              # game days of samples kept
USE_MIN = 1.0               # game days of samples before the use is told


def game_days(data=None):
    """The game's days since its start (AdminLink calendar: admin-players.json cal.days), None when unknown."""
    cal = (_read(os.path.join(data or ctl.data_path(), "admin-players.json")) or {}).get("cal") or {}
    d = cal.get("days")
    return float(d) if isinstance(d, (int, float)) else None


def use_per_day(data, key, item, have):
    """The place's use of a thing a game day, by its stock `have` (stores and bags) sampled as it is looked at: every drop
    between two samples is use (what was gathered meanwhile hides some — the least use). None until USE_MIN game days of
    samples."""
    data = data or ctl.data_path()
    day = game_days(data)
    if day is None:
        return None
    path = os.path.join(data, "claudebots", USE_FILE)
    raw = _read(path) or {}
    rows = [r for r in (raw.get(key) or {}).get(item) or []
            if isinstance(r, list) and len(r) == 2 and day - USE_SPAN <= float(r[0]) <= day + 0.01]
    if scope_key() is None and (not rows or day - float(rows[-1][0]) >= USE_EVERY):      # (words sample nothing)
        rows.append([round(day, 3), int(have)])
        raw.setdefault(key, {})[item] = rows
        try:
            jsonio.write(path, raw)
        except OSError:
            pass
    if not rows:
        return None
    span = float(rows[-1][0]) - float(rows[0][0])
    if span < USE_MIN:
        return None
    return sum(max(0, int(a[1]) - int(b[1])) for a, b in zip(rows, rows[1:])) / span


# A place's stack of a kind (the game's maxstacksize, 14.10 from the assets): one for tools, pots and furniture; 16
# logs and ropes; 32 firewood and eggs; 128 nuggets; 64 the rest.
STACK_ONE = re.compile(r"^((%s)-|bowl-.*-meal|claypot-.*-cooked|crock-|wateringcan-|basket-normal|"
                       r"backpack|linensack|hunterbackpack|leatherbackpack)" % items.alt(items.tools("spear", "bow", "crowbar", "pan", "fishingpole")))
STACK_SIZES = (("log-", 16), ("logquad-", 16), ("debarkedlog-", 16), ("rope", 16), ("firewood", 32), ("egg", 32),
               ("dough", 32), ("peatbrick", 32), ("butter", 32), ("nugget-", 128), ("woodbucket", 5), ("jug-", 8),
               ("storagevessel-", 4), ("toolmold-", 8), ("ingotmold-", 8), ("bed-", 2))


def stack_of(code):
    code = str(code).split(":")[-1]
    if STACK_ONE.match(code):
        return 1
    for prefix, n in STACK_SIZES:
        if code.startswith(prefix):
            return n
    return 64


def places_needed(items):
    """The fewest places the items {code: n} take, whole stacks."""
    return sum(-(-int(n) // stack_of(c)) for c, n in (items or {}).items())


def group_of(code):
    for name, rx in GROUPS:
        if re.match(rx, code):
            return name
    return "прочее"


def rough(n):
    return str(n) if n < 20 else "~%d" % (int(round(n / 10.0)) * 10)


def _things(a, data=None):
    """{code: total} of the area's stores (the pit kilns' and charcoal pits' fuel left out)."""
    skip = reserved(data)
    out = {}
    for s in (a or {}).get("stores") or []:
        if tuple(int(v) for v in (s.get("pos") or [])[:3]) in skip or str(s.get("block") or "").startswith("pitkiln"):
            continue
        for code, n in (s.get("items") or {}).items():
            code = code.split(":")[-1]
            out[code] = out.get(code, 0) + int(n or 0)
    return out


def short(code):
    """A code without its domain and the turnings the bag does not care about."""
    return re.sub(r"-(ud|free|north|east|south|west|up|down)(?=-|$)", "", code.split(":")[-1])


# The groups a resident looks for first come first in its line; every kind is in it (12.10 Михаил's line showed the six
# most numerous of «metal» — nuggets of hematite and copper — and 11 iron ingots were «and 21 kinds more»: he searched the
# workshop with `find` for 5 minutes and asked the player where the iron was).
BRIEF_ORDER = ["металл и уголь", "инструменты", "глина и посуда", "еда", "дерево", "стройка", "трава и рогоз", "камень",
               "прочее", "мусор"]


# What is eaten as it is (routine.FOOD: cooked, cured, fruit, bread, cheese… — not raw meat, grain, seeds).
READY_FOOD = items.FOOD_READY      # (was a copy of routine.FOOD without «bowl-…-meal»: merged 28.11)


def _vessel_words(free, total):
    if free <= VESSEL_FOOD_KEEP:
        return "; в сосудах — только под еду, зерно и семена: %d из %d" % (free, total)
    return ("; в сосудах свободно %d из %d: %d — под еду, зерно и семена, остальные %d — под что угодно (они уже в «под "
            "любую вещь»)" % (free, total, VESSEL_FOOD_KEEP, free - VESSEL_FOOD_KEEP))


def brief(data, bot, width=3600, view=None):
    """The turn's line: every kind the stores of the bot's place hold, by groups, with rough counts (so the line changes
    only when something does), and how much room is left. Where exactly — «склады <что>»."""
    key = area_key(data, bot)
    a = area(data, key) if view is None else area(data, key, view)
    if not a:
        return ""
    if view is not None:
        import storeknow
        closed_n, unseen, oldest = storeknow.counts(a)
    groups = {}
    for code, n in _things(a, data).items():
        groups.setdefault(group_of(code), []).append((n, short(code)))
    parts = []
    for g in BRIEF_ORDER:
        rows = {}
        for n, code in groups.get(g) or []:
            rows[code] = rows.get(code, 0) + n
        if rows:
            parts.append("%s: %s" % (g, ", ".join("%s %s" % (c, rough(n)) for c, n in sorted(rows.items(), key=lambda kv: -kv[1]))))
    # Food ready to eat, said apart and said when there is none (19.10 e318 Смоляной Бор: «на складе есть еда» from one
    # resident to another, three «еда со склада» FAILED in a row — the «еда» group held raw meat and grain, nothing to eat).
    ready = sum(n for code, n in _things(a, data).items() if READY_FOOD.search(short(code)))
    if ready:
        parts.insert(0, "готовой еды (её берёт getfood): %s" % rough(ready))
    elif view is None:
        parts.insert(0, "готовой еды на складах нет")
    else:
        parts.insert(0, "готовой еды: %s (getfood поищет сам)" % storeknow.absent(a))
    metas = cellars(data)
    down = {}
    for s in a.get("stores") or []:
        if cellar_of(s.get("pos"), metas=metas):
            for code, n in (s.get("items") or {}).items():
                down[short(code)] = down.get(short(code), 0) + int(n or 0)
    if down:                                # (in the counts above too; e54: where it lies, and how it is taken)
        parts.append("из них в погребе, за заслонкой (restock <код> откроет и закроет его сам): %s" % ", ".join(
            "%s %s" % (c, rough(n)) for c, n in sorted(down.items(), key=lambda kv: -kv[1])[:12]))
    general, total, empty = room(a, data)
    food_free, food_total = food_room(a)
    if view is not None:
        # (ages by the hour: the turn's line must change only when something does)
        known = closed_n - unseen
        said = "%d хранилищ: внутрь заглядывал(а) в %d%s%s" % (
            closed_n, known, ", самое давнее — %s" % storeknow.ago(oldest) if known and oldest else "",
            ", %d не смотрел(а)" % unseen if unseen else "")
        free_said = ("в них под любую вещь свободно %d из %d мест%s%s" % (
            general, total, ", пустых ящиков на %d мест" % empty if empty else "",
            _vessel_words(food_free, food_total) if food_total else "")) if known else "есть ли в них место, не знаешь"
        text = "Склады — что знаешь сам(а) (%s, %s): %s. %s" % (a.get("name") or key, said, free_said, "; ".join(parts))
        if len(text) > width:
            text = text[:width].rsplit(";", 1)[0] + "; …"
        return text + (". Где именно — склады <что>, по сундукам — склады все, заглянуть внутрь — склады осмотреть. Кучи, "
                       "стойки и что у стены — на виду; закрытое помнишь таким, каким видел(а), с тех пор могло измениться.")
    head = "Склады (%s, %d хранилищ, перепись %s%s): места под любую вещь свободно %d из %d%s%s" % (
        a.get("name") or key, len([s for s in a.get("stores") or [] if s.get("kind") not in NOT_STORES]), ago(a.get("t")),
        ", часть — по прошлому осмотру" if a.get("missing") else "", general, total,
        ", пустых ящиков на %d мест" % empty if empty else "",
        _vessel_words(food_free, food_total) if food_total else "")
    text = head + ". " + "; ".join(parts)
    if len(text) > width:
        text = text[:width].rsplit(";", 1)[0] + "; …"
    # (e54: «ржи по записям тринадцать» — its memory against the census; the census of now wins)
    return text + (". Где именно — склады <что>, всё по сундукам — склады все, пересмотреть сейчас — склады обновить. "
                   "Числа о запасах в твоей памяти — с того часа, когда записаны: эта перепись новее, верь ей.")


CELLAR_MARK = " — в погребе, за заслонкой"
# (13.11 «Проба» e54: «склады репа» named the cellar's vessel, «restock» said «в общих хранилищах нет», «inspect» of a
# jug by the cellar showed copper and sticks — four residents could not agree where the rye and the turnips were)
CELLAR_HOW = ("Из погреба: restock %s n=… — тело само снимет заслонку, возьмёт и закроет (нужно свободное место в сумке "
              "под заслонку); готовую еду — getfood («еда из погреба»).")


def catalogue(data, bot, what=None, near=None, limit=80, view=None):
    """Lines for «склады»: with what — where it lies in the place (each store, how many, its room); without — every store
    of the place, nearest first, with all it holds."""
    key = area_key(data, bot)
    a = area(data, key) if view is None else area(data, key, view)
    if not a:
        if view is not None:
            return ["склады: у твоего места (%s) хранилищ ты не знаешь — склады обновить" % key]
        return ["склады: перепись ещё не видела твоё место (%s) — склады обновить" % key]
    # A charcoal pit's piles and a pit kiln's fuel left out, as everywhere else (19.10 e337 Смоляной Бор: «склады firewood»
    # named the two piles of Твердислав's burning pit under its soil lid; Чеслава and Олеся went to take from them, «no
    # place to stand where I see the groundstorage», and the roasts waited for firewood).
    skip = reserved(data)
    stores = [s for s in a.get("stores") or [] if (s.get("items") or s.get("kind") not in NOT_STORES)
              and tuple(int(v) for v in (s.get("pos") or [])[:3]) not in skip and not str(s.get("block") or "").startswith("pitkiln")]
    if near:
        stores.sort(key=lambda s: math.dist([near[0], near[-1]], [s["pos"][0], s["pos"][-1]]))
    head = "%s: %d хранилищ, перепись %s%s" % (a.get("name") or key, len(stores), ago(a.get("t")),
                                               " (не прогруженное — по прошлому осмотру, «осмотр N мин назад»)" if a.get("missing") else "")
    if view is not None:
        import storeknow
        closed_n, unseen, _oldest = storeknow.counts(a)
        head = "%s: %d хранилищ — что знаешь сам(а)%s" % (a.get("name") or key, len(stores),
                                                         "; внутрь %d не смотрел(а)" % unseen if unseen else "")
    out = [head]
    metas = cellars(data)
    if what:
        coal = coal_words(what)
        w = coal or normalize(what)
        rows = []
        for s in stores:
            down = CELLAR_MARK if cellar_of(s.get("pos"), metas=metas) else ""
            for code, n in (s.get("items") or {}).items():
                if matches(code, w):
                    room_txt = "свободно %s из %s" % (s.get("free"), s.get("slots"))
                    if view is not None and storeknow.closed(s):
                        room_txt = ("свободно было %s из %s; " % (s.get("free"), s.get("slots"))
                                    if s.get("free") is not None else "") + storeknow.seen_words(s)
                    rows.append("%s ×%d — %s %s%s (%s)" % (
                        code.split(":")[-1], n, KIND_RU.get(s.get("kind"), s.get("kind")), " ".join(str(v) for v in s["pos"]),
                        down, room_txt))
        if not rows:
            if view is not None:
                out.append("%s: %s (искать внутри — склады осмотреть %s; где ещё — whereis %s)" % (
                    w, storeknow.absent(a), what, what))
            else:
                out.append("%s: на складах твоего места нет (где ещё — whereis %s)" % (w, what))
            if coal:
                out.append(COAL_WAYS)
        else:
            out += rows[:limit]
            if view is not None and unseen:
                out.append("(это из того, что видел(а); %d хранилищ не смотрел(а))" % unseen)
            if any(CELLAR_MARK in r for r in rows[:limit]):
                out.append(CELLAR_HOW % (short(w.lstrip("=~")) or "<код>"))
        return out
    for s in stores[:limit]:
        items = ", ".join("%s %d" % (c.split(":")[-1], n) for c, n in sorted((s.get("items") or {}).items(), key=lambda kv: -kv[1]))
        room_txt = "" if s.get("kind") in NOT_STORES else " [свободно %s из %s]" % (s.get("free"), s.get("slots"))
        if view is not None and storeknow.closed(s):
            mark = CELLAR_MARK if cellar_of(s.get("pos"), metas=metas) else ""
            at = "%s %s%s" % (KIND_RU.get(s.get("kind"), s.get("kind")), " ".join(str(v) for v in s["pos"]), mark)
            if not s.get("known"):
                out.append("%s: не заглядывал(а)" % at)
            else:
                out.append("%s%s (%s): %s" % (at, room_txt if s.get("free") is not None else "", storeknow.seen_words(s),
                                              items or "пусто"))
            continue
        if s.get("seen"):
            room_txt += " (осмотр %s)" % ago(s.get("seen"))
        out.append("%s %s%s%s: %s" % (KIND_RU.get(s.get("kind"), s.get("kind")), " ".join(str(v) for v in s["pos"]),
                                      CELLAR_MARK if cellar_of(s.get("pos"), metas=metas) else "", room_txt, items or "пусто"))
    if any(CELLAR_MARK in r for r in out[1:]):
        out.append(CELLAR_HOW % "<код>")
    if len(stores) > limit:
        out.append("…и ещё %d хранилищ (склады <что> — только нужное)" % (len(stores) - limit))
    return out


def rescan(data, wait=20.0):
    """Asks the mod's census for a look now (the file claudebots/census-now); True when a new one came within `wait`."""
    before = census_full(data).get("ts") or 0        # (the file's own time, inside words too)
    try:
        with open(os.path.join(data, "claudebots", "census-now"), "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        return False
    end = time.time() + wait
    seen = 0
    while time.time() < end:
        time.sleep(0.5)
        c = census_full(data)
        ts = c.get("ts") or 0
        if ts > before:
            # The first look comes at once; the mod loads what of the places was not loaded and looks again a few
            # seconds on: that second one is complete.
            seen += 1
            before = ts
            if seen >= 2 or not any(a.get("missing") for a in c.get("areas") or []):
                return True
    return seen > 0


def _place_label(data, row, board=None):
    """Which place a row lies in: «база» / «деревня N» (a store by its census area, a bot by where it lives); None for
    a player."""
    if row.get("kind") == "store":
        key = str(row.get("area") or "")
        return "база" if key == "base" else ("деревня %s" % key.split("-", 1)[1]) if key.startswith("village-") else None
    if row.get("kind") == "bot" and row.get("bot") is not None:
        try:
            import village
            vid = village.place_of(board if board is not None else village.load(data), int(row["bot"]))
            return "база" if vid is None else "деревня %s" % vid
        except Exception:      # noqa: BLE001
            return None
    return None


def describe(what, near=None, data=None, limit=8, bot=None, own_only=False, view=None):
    """Where `what` lies, each with its place («база», «деревня 1»): 13.10 Аве (base) took the village's hay crate for
    her own barn. Given the asking bot, its own place's rows come first; own_only — only those (a soul knows its own
    stores, not another village's, docs/soul.md)."""
    what = normalize(what)
    data = data or ctl.data_path()
    if view is None:
        seen = knower(data)             # inside words (storeknow.words): worded as knowledge
        if seen:
            view, bot = seen[2], seen[1] if bot is None else bot
    rows = where(what, near, data, view=view)
    none = None
    if view is not None:
        import storeknow
        none = "%s: %s" % (what, storeknow.absent_for(data, bot))
    if not rows:
        if none:
            return none
        c = census(data)
        return "%s: нигде не видно (перепись складов %s)" % (what, ago(c.get("ts")) if c else "ещё не было")
    try:
        import village
        board = village.load(data)
    except Exception:      # noqa: BLE001
        board = None
    own = None
    if bot is not None:
        own = _place_label(data, {"kind": "bot", "bot": int(bot)}, board)
    for r in rows:
        r["place"] = _place_label(data, r, board)
        # The asker's own bag is «твоя сумка», not its name: a row «сумка: Ярополк» beside a count of its own was read as
        # whose-is-whose (20.11 «Проба» e248: Марфа took Ярополк's 14 bricks for hers — her own 14 came the minute after)
        if bot is not None and r.get("kind") == "bot" and str(r.get("bot")) == str(bot):
            r["where"] = "твоя сумка"
    if own_only and own:
        rows = [r for r in rows if r.get("place") == own]
        if not rows:
            return none or "%s: на складах твоего места нет" % what
    if own:
        rows.sort(key=lambda r: r.get("place") != own)      # stable: within each, the order of where()
    metas = cellars(data)
    down = [r.get("kind") == "store" and cellar_of(r.get("pos"), metas=metas) is not None for r in rows[:limit]]
    parts = ["%s ×%d — %s%s%s (%s)" % (r["code"], r["n"], r["where"], CELLAR_MARK if d else "",
                                      (" [%s%s]" % (r["place"], " — не твоё место" if own and r["place"] != own else ""))
                                      if r.get("place") else "", ago(r["t"])) for r, d in zip(rows[:limit], down)]
    total = sum(r["n"] for r in rows)
    return "%s: %s %d; %s%s%s" % (what, "всего" if view is None else "знаешь о", total, "; ".join(parts), "; и ещё %d мест" % (len(rows) - limit) if len(rows) > limit else "",
                                     (". " + CELLAR_HOW % short(what.lstrip("=~"))) if any(down) else "")


def main():
    for stream in (sys.stdout,):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    near = None
    args = sys.argv[1:]
    if "--near" in args:
        i = args.index("--near")
        near = [float(v) for v in args[i + 1].split(",")]
        del args[i:i + 2]
    if args:
        print(describe(args[0], near))
        return
    c = census()
    print("перепись складов: %s" % ago(c.get("ts")))
    for a in c.get("areas") or []:
        print("== %s (%s), %d хранилищ" % (a.get("name"), ago(a.get("t")), len(a.get("stores") or [])))
        for s in a.get("stores") or []:
            items = ", ".join("%s ×%d" % kv for kv in sorted((s.get("items") or {}).items(), key=lambda kv: -kv[1]))
            print("  %s %s: %s (свободно %s из %s)" % (KIND_RU.get(s.get("kind"), s.get("kind")), " ".join(str(v) for v in s["pos"]),
                                                       items or "пусто", s.get("free"), s.get("slots")))
    for p in c.get("players") or []:
        print("== у %s: %s" % (p.get("name"), ", ".join("%s ×%d" % kv for kv in sorted((p.get("items") or {}).items(), key=lambda kv: -kv[1]))))


if __name__ == "__main__":
    main()
