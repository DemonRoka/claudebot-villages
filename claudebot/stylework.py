"""The village's building style, looked at again now and then (12.10: «стиль деревни не развивается вовсе,
персонажи получают новые инструменты, новые материалы, а стиль как был, так и остался… дать задание мастеру или
строителю пересматривать его время от времени и оценивать, стоит ли что-то менять, исходя из обстоятельств: доступных
ресурсов, населения»).

The code counts: what the village's stores and its residents' bags hold, the tools, the people, the stage, what one
hut of each material takes (a hut of the village, 5×6: 39 wall blocks, 40 roofing pieces, a floor of 12, a foundation
of 18). 22.11.2026: стиль пересматривает архитектор — residents are asked nothing any more: the first style is made by
code of what lies round the village (first), and the village's architect looks at it about once a game week
(stylereview.py: keep or apply below). The handle «стиль» only shows it. New buildings follow the board's style
(routine.hut, architect.py); standing ones stay as they are.

    python claudebot/stylework.py [--data <folder>] [--village N]     the facts and options, as the builder sees them
"""
import collections
import items
import jsonio
import math
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import village  # noqa: E402

HUT = {"walls": 39, "roof": 40, "floor": 12, "foundation": 18}     # a hut of the village (Ждана's, Тихон's: 5×6)
REVIEW_EVERY = 9 * 48 * 60      # a game month: 9 days of 48 real minutes
REVIEW_MIN = 3600               # however things change, not again within the hour
PLENTY = 2                     # «clearly enough» for the routine's own step: materials for two huts at least

# One unit of a part (a wall block, a roofing piece, a floor or foundation block): its kind, the words, the tool.
# What the materials give is counted in units by units() below (the game's recipes: a log and a saw — 12 boards, 4
# boards — a planks block; 8 stones and a clay — 2 cobblestones; 2 hay bales — 4 thatch roofing; 3 shingles — 2 clay
# roofing; 6 boards — a wooden roofing; 8 dry grass, 4 clay and soil — 4 mud bricks; the Master forms 12 shingles of 6
# clay). 22.11.2026 (the owner: «дома могут строиться даже вообще не из дерева… проявлять фантазию, опираясь на то, что
# доступно»): cob walls (survival/recipes/grid/cob.json: 5 dry grass and 4 soil — 10 cob blocks, no tool, no clay;
# house.block «cob» → cob-none) and a sod roof (roofing.json: 2 dry grass, a log, a soil — 4 sod roofing; house.py
# ROOFING «sod») — both made by hand in the stone age and laid by the same build as the other parts.
OPTIONS = {
    "walls": [("logs", "брёвна — срубы", None), ("planks", "доски — тёсаные стены", "saw"),
              ("mudbrick", "саманный кирпич", None), ("cobble", "булыжник", None),
              ("daub", "мазанка: плетень и обмазка", None), ("cob", "глинобит: земля с сухой травой", None)],
    "roof": [("thatch", "солома", None), ("clay", "черепица (не горит)", None), ("shingles", "деревянный тёс", "saw"),
             ("sod", "дёрн", None)],
    "floor": [("", "земляной", None), ("packeddirt", "утоптанная земля", None), ("planks", "дощатый", "saw"),
              ("cobble", "булыжный", None)],
    "foundation": [("", "без фундамента", None), ("cobble", "булыжный", None)],
}
PART_RU = {"walls": "стены", "roof": "крыша", "floor": "пол", "foundation": "фундамент"}
TOOL_RU = {"saw": "пила"}
# The routine's own step when the builder does not answer (12.11: not a fixed ladder any more): an option better than
# the one now (this rank), of what lies round the village (the survey), the stocks for two huts at least.
RANK = {"roof": {"thatch": 1, "sod": 1, "shingles": 2, "clay": 3},
        "walls": {"daub": 1, "cob": 1, "logs": 2, "mudbrick": 2, "planks": 3, "cobble": 3},
        "floor": {"": 0, "packeddirt": 1, "planks": 2, "cobble": 2},
        "foundation": {"": 0, "cobble": 1}}
NAME_WALLS = {"logs": "Срубы", "planks": "Тёсаные избы", "mudbrick": "Саманные дома", "cobble": "Каменные дома",
              "daub": "Мазанки", "cob": "Глинобитные дома"}
NAME_ROOF = {"thatch": "соломой", "clay": "черепицей", "shingles": "тёсом", "sod": "дёрном"}
# Clay tiles by the clay: red and fire clay fired in a pit give red and fire tiles; blue clay's tiles come out blue,
# and the game has no roofing of them (slantedroofing-*clay: black, brown, cream, fire, gray, orange, red, tan) — blue
# clay roofs only from a beehive kiln (cream, gray, black): gray is written, and the builder is told so.
CLAY_ROOF = {"red": "red", "fire": "fire", "blue": "gray"}
CLAY_RU = {"blue": "синяя", "red": "красная", "fire": "огнеупорная"}
ROOF_SHAPES = {"gable": "двускатная", "shed": "односкатная", "hip": "вальмовая", "flat": "плоская"}
BY = "деревня"              # who the residents read made or changed the style (22.11.2026: no resident, no system word)
LAND_FAILS = 2              # looks round the middle that did not go: then the style is made without one

RAW = [("logs", r"^log-placed-"), ("boards", r"^plank-"), ("planksblock", r"^planks-"), ("stones", r"^stone-"),
       ("cobble", r"^cobblestone-[a-z]+$"), ("clay", r"^clay-(blue|red)$"), ("sand", r"^sand-"), ("soil", r"^soil-"),
       ("drygrass", r"^drygrass$"), ("hay", r"^hay-normal"), ("thatch", r"^thatch$"), ("sticks", r"^stick$"),
       ("shingles", r"^shingle-burned-"), ("mudbrick", r"^mudbrick-"), ("packeddirt", r"^packeddirt$"),
       ("roof-thatch", r"^slantedroofing\w*-thatch"), ("roof-clay", r"^slantedroofing\w*-\w+clay"),
       ("roof-wood", r"^slantedroofing\w*-(pine|birch|oak|maple|larch|acacia|kapok|baldcypress|ebony|walnut|redwood|purpleheart)")]
TOOLS = {k: r"^%s-" % k for k in items.BUILD_TOOLS}
TOOLS_RU = {"saw": "пила", "chisel": "долото", "pickaxe": "кирка", "hammer": "молот", "axe": "топор", "knife": "нож",
            "shovel": "лопата"}
ROCK_RU = {"granite": "гранит", "claystone": "глинистый сланец", "peridotite": "перидотит", "sandstone": "песчаник",
           "shale": "сланец", "andesite": "андезит", "basalt": "базальт", "limestone": "известняк", "slate": "сланец (slate)"}
WOODS = ("pine", "birch", "oak", "maple", "larch", "acacia", "kapok", "baldcypress", "ebony", "walnut", "redwood", "purpleheart")


# ---- what the village has ----

def stock(data, vid, residents):
    """(raw Counter of the groups above, Counter of codes, set of tools): the village's stores (the census) and its
    residents' bags."""
    import stocks
    raw, codes, tools = collections.Counter(), collections.Counter(), collections.Counter()
    for h in stocks.holdings(data):
        if not ((h.get("kind") == "store" and h.get("area") == "village-%s" % vid)
                or (h.get("kind") == "bot" and h.get("bot") in residents)):
            continue
        code, n = str(h.get("code") or "").split(":")[-1], int(h.get("n") or 0)
        codes[code] += n
        if code == "soil-medium-none":
            raw["soilmedium"] += n          # (a sod roof takes this soil only: roofing.json)
        for key, rx in RAW:
            if re.search(rx, code):
                raw[key] += n
                break
        for t, rx in TOOLS.items():
            if re.search(rx, code):
                tools[t] += n
    return raw, codes, tools


def units(part, kind, raw, tools, colour=None):
    """How many units (wall blocks, roofing pieces, floor blocks) of this kind the village's things make, and what
    limits it ("" when nothing). colour: a mudbrick's (light takes sand)."""
    saw = tools.get("saw", 0) > 0
    boards = raw["boards"] + (12 * raw["logs"] if saw else 0) + 4 * raw["planksblock"]
    cobble = raw["cobble"] + 2 * min(raw["stones"] // 8, raw["clay"])
    clay_for_shingles = raw["clay"]
    if kind == "":
        return 10 ** 6, ""
    if kind == "logs":
        return raw["logs"], "брёвна"
    if kind == "planks":
        return (raw["planksblock"] + boards // 4 if saw else raw["planksblock"]), ("" if saw else "нет пилы")
    if kind == "cobble":
        return cobble, "камни и глина"
    if kind == "mudbrick":
        # Dark: 8 dry grass, 4 clay, a soil — 4 bricks; light: 8 clay and a sand more (the game's mudbricks.json).
        if colour == "light":
            return raw["mudbrick"] + 4 * min(raw["drygrass"] // 8, raw["clay"] // 8, raw["soil"], raw["sand"]), \
                "трава, глина, почва, песок"
        return raw["mudbrick"] + 4 * min(raw["drygrass"] // 8, raw["clay"] // 4, raw["soil"]), "трава, глина, почва"
    if kind == "daub":
        return min(raw["sticks"], raw["soil"], raw["drygrass"] // 2, raw["sand"], raw["clay"]), ("песка нет" if not raw["sand"] else "песок")
    if kind == "cob":
        return 10 * min(raw["drygrass"] // 5, raw["soil"] // 4), "сухая трава и почва"
    if kind == "sod":
        return 4 * min(raw["drygrass"] // 2, raw["logs"], raw["soilmedium"]), "сухая трава, брёвна, почва средней плодородности"
    if kind == "packeddirt":
        return raw["packeddirt"] + raw["soil"], "почва"
    if kind == "thatch":
        return raw["roof-thatch"] + 2 * raw["hay"] + raw["thatch"] // 4, "снопы"
    if kind == "clay":
        return raw["roof-clay"] + (2 * (raw["shingles"] + 2 * clay_for_shingles)) // 3, "черепица и глина"
    if kind == "shingles":
        return raw["roof-wood"] + (boards // 6 if saw else 0), ("" if saw else "нет пилы")
    return 0, "?"


def _kind(value):
    """The kind of a style part as the board keeps it ({"kind": "logs", "material": "pine"}, a code or None)."""
    if not value:
        return ""
    if isinstance(value, dict):
        return str(value.get("kind") or "")
    v = str(value)
    if v.startswith("slantedroofing"):
        return "clay" if "clay" in v else "thatch" if "thatch" in v else "sod" if "-sod" in v else "shingles"
    return v.split(":")[0].split("-")[0]


def _material(value):
    return value.get("material") if isinstance(value, dict) else None


def value_of(kind, wood, rock, colour=None, brick=None):
    """The board's text for a kind: logs → logs:<the village's wood>, cobble → cobble:<its rock>, clay → clay:<the
    tiles of its clay>, mudbrick → mudbrick:<brick>, '' → none. None when the material is not known (12.11: no pine,
    granite or red clay of the code's own — the village's choice, else what was found round it)."""
    if kind in ("logs", "planks", "shingles"):
        return "%s:%s" % (kind, wood) if wood else None
    if kind == "cobble":
        return "cobble:%s" % rock if rock else None
    if kind == "mudbrick":
        return "mudbrick:%s" % (brick or "dark")
    if kind == "clay":
        return "clay:%s" % CLAY_ROOF.get(colour, colour) if colour else None
    return kind


UNKNOWN = {"wood": "порода дерева не выбрана (village wood)", "rock": "порода камня не известна: камня вокруг деревни "
           "не нашли", "clay": "глины рядом не нашли"}


def _needs(kind):
    """What a kind's board value takes that may be unknown: wood, rock, clay — or None."""
    return "wood" if kind in ("logs", "planks", "shingles") else "rock" if kind == "cobble" else "clay" if kind == "clay" else None


# ---- what lies round the village (the survey: Survey.cs) ----

def land_counts(msg):
    """The survey's answer as counts: trees, rock (bare, under the soil, loose stones, by kind), clay (by colour), sand,
    gravel (by kind), reeds, grass, soil, water, peat, flint. {} when it is no survey's answer."""
    s = str(msg or "")
    if "trees (trunks):" not in s:
        return {}

    def num(label):
        m = re.search(re.escape(label) + r":\s*(\d+)", s)
        return int(m.group(1)) if m else 0

    def top(label):
        m = re.search(re.escape(label) + r":\s*([^;]*)", s)
        if not m or m.group(1).strip().startswith("none"):
            return {}
        return {k: int(v) for k, v in re.findall(r"([a-z]+) (\d+)", m.group(1))}
    rock = collections.Counter()
    for label in ("bare rock (cliffs, outcrops)", "rock 1-3 blocks under the soil", "loose stones on the ground"):
        rock.update(top(label))
    where = re.search(r"around (-?\d+) (-?\d+) \(r (\d+)", s)
    return {"trees": top("trees (trunks)"), "rock": dict(rock), "bare": top("bare rock (cliffs, outcrops)"),
            "clay": top("clay near the surface"), "sand": top("sand"), "gravel": top("gravel"),
            "reeds": num("reeds (cattail, papyrus, tule)"), "grass": num("tall grass (dry grass, thatch)"),
            "soil": num("soil"), "water": num("water"), "peat": num("peat"), "flint": num("flint on the ground"),
            "where": [int(where.group(1)), int(where.group(2)), int(where.group(3))] if where else None}


def _most(d):
    d = {k: v for k, v in (d or {}).items() if v}
    return max(d, key=d.get) if d else None


def _most_clay(d):
    """The most of red and blue clay: the fire clay is kept for the oven and fire bricks (materials.py, 15.11),
    not the village's clay for roofs, mud bricks and pots."""
    return _most({k: v for k, v in (d or {}).items() if k != "fire"})


def routine_srub(st):
    """The «Срубы» the routine wrote by itself before 12.11 (carpenter's deed «style»: logs of ctx.wood() — pine by
    default — under thatch, «избы из брёвна pine под соломой…»): its wood is nobody's choice. Every village of «Наш»
    and «Проба» had one; their wood is asked for as if none were chosen (set_wood then rewrites the walls)."""
    walls = (st or {}).get("walls")
    mat = walls.get("material") if isinstance(walls, dict) else None
    return bool(mat) and (st or {}).get("text") == "избы из брёвна %s под соломой, грубые двери, у каждого своя" % mat


def rock_of(st, v=None):
    """The village's rock: its style's (rock, else a stone part's material), else the most of what the look round it
    found (landSeen); None when nothing is known (12.11: no granite of the code's own)."""
    st = st or {}
    if st.get("rock"):
        return st["rock"]
    for part in ("foundation", "walls", "floor"):
        p = st.get(part)
        if isinstance(p, dict) and p.get("kind") in ("cobble", "cobblestone", "stonebricks") and p.get("material"):
            return p["material"]
    return _most(((v or {}).get("landSeen") or {}).get("rock"))


def clay_of(st, v=None):
    """The village's clay colour (blue, red, fire): its style's, else the most of what the look round it found; None."""
    return (st or {}).get("clay") or _most_clay(((v or {}).get("landSeen") or {}).get("clay"))


def land_has(land, kind, brick=None):
    """Whether what a kind is made of lies round the village (True / False), None when nobody looked."""
    if not land or not land.get("at"):
        return None
    trees = sum((land.get("trees") or {}).values())
    rock = sum((land.get("rock") or {}).values())
    clay = sum((land.get("clay") or {}).values())
    sand = sum((land.get("sand") or {}).values())
    grass = int(land.get("grass") or 0) + int(land.get("reeds") or 0)
    soil = int(land.get("soil") or 0)
    return {"logs": trees >= 6, "planks": trees >= 6, "shingles": trees >= 6, "cobble": rock >= 8 and clay > 0,
            "mudbrick": clay >= 5 and grass >= 10 and soil > 0 and (brick != "light" or sand > 0),
            "daub": trees >= 3 and soil > 0 and grass >= 10 and sand > 0 and clay > 0,
            "thatch": grass >= 30, "clay": clay >= 5, "packeddirt": soil > 0, "cob": soil > 0 and grass >= 10,
            "sod": soil > 0 and grass >= 10 and trees >= 3, "": True}.get(kind)


def facts(data, vid, wood=None):
    """Everything the builder weighs: the style now, its age and last review, the people, the stage, the tools, the
    stocks and, for every part, each option: units the village could make, huts that is, what is missing. wood — the
    wood to count with when none is chosen (the first style forced after its wait: first_tick)."""
    b = village.load(data)
    v = village.village_of(b, vid) or {}
    pl = village._place(b, vid)
    st = pl.get("style") or {}
    members = b.get("members") or {}
    residents = sorted(int(k) for k, m in members.items() if str(k).isdigit() and (m or {}).get("village") == vid)
    homes = sum(1 for r in residents if (members.get(str(r)) or {}).get("home"))
    projects = [p for p in v.get("projects") or [] if p.get("kind") not in ("takedown", "floor", "path", "road", "repair")]
    ahead = sum(1 for p in projects if p.get("state") not in ("done", "dropped")) + max(0, len(residents) - homes)
    built = sum(1 for p in projects if p.get("state") == "done") + homes
    raw, codes, tools = stock(data, vid, set(residents))
    land = v.get("landSeen") or {}
    # The style's wood, else the one the elder or the builder chose (village wood); not chosen — none (11.11: the
    # village's wood is people's choice, not the code's; the wooden options wait for it).
    chosen_wood = next((m for m in (_material(st.get("walls")) if _kind(st.get("walls")) in ("logs", "planks")
                                    and not (routine_srub(st) and not v.get("wood")) else None,
                                    v.get("wood")) if m in WOODS), None)
    if not chosen_wood and wood in WOODS:
        chosen_wood = wood
    wood = chosen_wood
    # The rock and the clay: the style's (the builder named them), else the most of what the look round the village found
    # (the survey: bare rock, rock under the soil, loose stones; clay near the surface), else the most in the stores and
    # bags; nothing known — none (12.11: no granite and no red clay of the code's own).
    rocks = collections.Counter({c.split("-", 1)[1]: n for c, n in codes.items() if re.fullmatch(r"stone-[a-z]+", c)})
    clays = collections.Counter({c.split("-", 1)[1]: n for c, n in codes.items() if re.fullmatch(r"clay-(blue|red|fire)", c)})
    rock = st.get("rock") or _most(land.get("rock")) or _most(rocks)
    colour = st.get("clay") or _most_clay(land.get("clay")) or _most_clay(clays)
    sand = raw["sand"] or sum((land.get("sand") or {}).values())
    walls_now = st.get("walls")
    brick = _material(walls_now) if _kind(walls_now) == "mudbrick" and _material(walls_now) else ("light" if sand else "dark")
    current = {p: _kind(st.get(p)) for p in OPTIONS}
    known = {"wood": wood, "rock": rock, "clay": colour}
    opts = {}
    for part, rows in OPTIONS.items():
        opts[part] = []
        for kind, ru, tool in rows:
            u, limit = units(part, kind, raw, tools, brick if kind == "mudbrick" else None)
            huts = 99 if kind == "" else u // HUT[part]
            missing_tool = tool if tool and not tools.get(tool) else None
            need = _needs(kind)
            unknown = UNKNOWN[need] if need and not known[need] else None
            if kind == "mudbrick":
                ru = "%s (%s)" % (ru, "светлый, с песком" if brick == "light" else "тёмный")
            if kind == "clay" and colour == "blue":
                ru = ru + " — из синей глины: серая, только печь-улей"
            opts[part].append({"kind": kind, "ru": ru, "value": value_of(kind, wood, rock, colour, brick), "huts": huts,
                               "units": u, "limit": limit, "tool": missing_tool, "now": kind == current.get(part),
                               "unknown": unknown, "local": land_has(land, kind, brick)})
    review = st.get("review") or {}
    return {"vid": vid, "name": (v.get("name") or "деревня"), "style": st, "current": current, "wood": wood, "rock": rock,
            "clay": colour, "brick": brick, "land": land, "woodChosen": bool(chosen_wood), "woodSeen": v.get("woodSeen") or {},
            "people": len(residents), "residents": residents, "homes": homes, "built": built, "ahead": ahead,
            "stage": int(v.get("stage") or 1), "tools": dict(tools), "raw": dict(raw), "options": opts,
            "review": review, "chosenAt": st.get("at"), "date": _date(data, residents),
            "woodHeld": _most(collections.Counter({w: n for c, n in codes.items() for w in WOODS
                                                   if re.match(r"^(log-placed|plank|planks|firewood)-%s(-|$)" % w, c)}))}


def _date(data, residents):
    import ctl
    for r in residents:
        e = next((x for x in ctl.bots_list() if x.get("id") == r), None)
        s = ctl.read_json(os.path.join(data, *e["state"].split("/"))) if e and e.get("state") else None
        if s and s.get("date"):
            return s["date"]
    return None


def signature(f):
    """What a review is about: when this changes, the style is worth another look (the stage, the people, the tools,
    which options became plentiful)."""
    plenty = sorted("%s:%s" % (p, o["kind"]) for p, rows in f["options"].items() for o in rows
                    if o["kind"] and not o["tool"] and o["huts"] >= PLENTY)
    return "|".join([str(f["stage"]), str(f["people"]), ",".join(sorted(t for t in f["tools"] if f["tools"][t])),
                     ",".join(plenty)])


def due(f, now=None):
    """(True, why) when the style wants a look: never looked at and chosen over a game month ago, a game month since the
    last review, or things changed (signature) and an hour went by."""
    now = now or time.time()
    r = f["review"]
    last = float(r.get("at") or 0)
    chosen = float(f.get("chosenAt") or 0)
    if not f["style"]:
        return False, "стиля ещё нет"
    if now - last < REVIEW_MIN:
        return False, "пересматривали меньше часа назад"
    if not last:
        return (True, "стиль выбран %s и ни разу не пересматривался" % _ago(chosen, now)) if now - chosen > REVIEW_EVERY else \
            (False, "стиль выбран недавно")
    if now - last >= REVIEW_EVERY:
        return True, "прошёл игровой месяц с прошлого пересмотра"
    if r.get("sig") and r["sig"] != signature(f):
        return True, "в деревне многое изменилось с прошлого пересмотра"
    return False, "пересматривали %s" % _ago(last, now)


def _ago(t, now=None):
    if not t:
        return "давно"
    s = (now or time.time()) - float(t)
    return "%d мин назад" % (s // 60) if s < 3600 else "%d ч назад" % (s // 3600) if s < 172800 else "%d дн. назад" % (s // 86400)


# ---- what the builder reads ----

def describe(f, why=None):
    """The facts and options in a few lines of Russian, for the handle and the architect's case file (22.11.2026: no
    «who chose» and no «how to change it» — residents build by the style, they do not choose it)."""
    st, raw, tools = f["style"], f["raw"], f["tools"]
    r = f["review"]
    parts = ", ".join("%s — %s" % (PART_RU[p], _ru(p, f["current"].get(p))) for p in OPTIONS)
    head = "Стиль деревни «%s»%s: %s." % (st.get("name") or "без названия", " (с %s)" % _ago(st.get("at")) if st else "",
                                          parts if st else "ещё не сложился")
    if st.get("text"):
        head += " " + str(st["text"]).strip()
    if r.get("at"):
        head += " Последний пересмотр — %s: %s." % (_ago(r["at"]), "оставлен как есть" if r.get("decision") == "keep"
                                                    else "изменён: " + str(r.get("change") or ""))
    tool_text = ", ".join("%s %d" % (TOOLS_RU[t], n) if n > 1 else TOOLS_RU[t] for t, n in sorted(tools.items()) if n and t in TOOLS_RU)
    lines = [head + (" Повод: %s." % why if why else ""),
             "Деревня: жителей %d, домов %d, построек всего %d, впереди %d; этап %d%s." % (
                 f["people"], f["homes"], f["built"], f["ahead"], f["stage"], "; " + f["date"] if f.get("date") else ""),
             "Инструменты: %s." % (tool_text or "нет"),
             "Запасы (склады и сумки): брёвен %d, досок %d, камня %d, булыжника %d, глины %d, черепицы %d, снопов %d, "
             "сухой травы %d, почвы %d, песка %d, палок %d." % (
                 raw.get("logs", 0), raw.get("boards", 0), raw.get("stones", 0), raw.get("cobble", 0), raw.get("clay", 0),
                 raw.get("shingles", 0), raw.get("hay", 0), raw.get("drygrass", 0), raw.get("soil", 0), raw.get("sand", 0),
                 raw.get("sticks", 0)),
             land_text(f.get("land")),
             "Материалы деревни: дерево — %s; камень — %s; глина — %s." % (
                 f.get("wood") or "не выбрано (village wood)", ROCK_RU.get(f.get("rock"), f.get("rock")) if f.get("rock")
                 else "не известен", CLAY_RU.get(f.get("clay"), f.get("clay")) if f.get("clay") else "не найдена"),
             "Варианты на одну избу 5×6 (сколько изб хватит запасов; «рядом» — материал лежит вокруг деревни):"]
    for part, rows in f["options"].items():
        bits = []
        for o in rows:
            if o["kind"] == "":
                bits.append("%s%s" % (o["ru"], " — сейчас" if o["now"] else ""))
                continue
            how = o["unknown"] if o.get("unknown") else ("нужна %s" % TOOL_RU.get(o["tool"], o["tool"])) if o["tool"] else \
                ("хватит на %d" % o["huts"] if o["huts"] else "запасов нет (%s)" % o["limit"] if o["limit"] else "запасов нет")
            near = {True: ", рядом есть", False: ", рядом нет"}.get(o.get("local"), "")
            bits.append("%s%s — %s%s" % (o["ru"], " (сейчас)" if o["now"] else "", how, near))
        lines.append("- %s: %s" % (PART_RU[part], "; ".join(bits)))
    more = [x for x in (
        "форма крыши %s" % ROOF_SHAPES.get(st.get("roofShape"), st.get("roofShape")) if st.get("roofShape") else "",
        "высота стен %s" % st["height"] if st.get("height") else "",
        "отделка: %s" % ", ".join(village.part_text(a) for a in st["accents"]) if st.get("accents") else "") if x]
    if more:
        lines.append("Ещё в стиле: %s." % ", ".join(more))
    return "\n".join(lines)


def land_text(land):
    """What the look round the village found, in a line (or that nobody looked)."""
    if not land or not land.get("at"):
        return "Округу деревни ещё не осматривали (survey)."
    import handles_forest

    def top(d, ru=None, n=4):
        items = sorted(((k, v) for k, v in (d or {}).items() if v), key=lambda kv: -kv[1])[:n]
        return ", ".join("%s %d" % ((ru or {}).get(k) or k, v) for k, v in items) or "нет"
    trees = {k: handles_forest.wood_ru(k) for k in (land.get("trees") or {})}
    return ("Вокруг деревни (осмотр %s): деревья — %s; камень — %s; глина — %s; песок — %s; трава высокая %d, тростник %d, "
            "почва %d, вода %d." % (_ago(land.get("at")), top(land.get("trees"), trees), top(land.get("rock"), ROCK_RU),
                                    top(land.get("clay"), CLAY_RU), top(land.get("sand")), int(land.get("grass") or 0),
                                    int(land.get("reeds") or 0), int(land.get("soil") or 0), int(land.get("water") or 0)))


# ---- the decision ----

def _change_board(data, vid, fn):
    def go(b):
        pl = village._place(b, vid)
        st = dict(pl.get("style") or {})
        fn(st)
        pl["style"] = st
        return None
    return village._change(data, go)


def keep(data, vid, bot, name, why, f=None, review_extra=None, text=None):
    """The style looked at and kept: the review is written down (its time, who, why, what it was about). bot None: no
    resident's diary (the village's own review); review_extra — admin-facing fields of the review record; text — a new
    description of the same style."""
    sig = signature(f) if f else None
    rec = {"at": round(time.time()), "by": name, "decision": "keep", "why": str(why or "")[:300], "sig": sig}
    rec.update(review_extra or {})

    def fn(st):
        st["review"] = rec
        if text:
            st["text"] = str(text)[:600]
    _change_board(data, vid, fn)
    if bot is not None:
        village.diary_add(data, bot, "пересмотрел стиль деревни: оставил как есть%s" % (" — " + why if why else ""))
    return "стиль оставлен как есть"


EXTRA_RU = {"rock": "камень", "clay": "глина", "roofShape": "форма крыши", "height": "высота стен", "accents": "отделка"}


def apply(data, vid, bot, name, changes, why, f=None, newname=None, text=None, review_extra=None):
    """changes {part: kind} — set on the board (village.set_style), the old and new written to the style's history.
    Besides the parts: rock (a rock code), clay (blue|red|fire), roofShape, height, accents — as they are. The rock and
    the clay named come first: the parts made of them take them (cobble:<rock>, clay:<the tiles of the clay>).
    text — the style's description for people (else the why); bot None — no resident's diary; review_extra — admin-facing
    fields of the review record."""
    f = f or facts(data, vid)
    st0 = f["style"]
    fields, said = {}, []
    for k in ("rock", "clay", "roofShape", "height", "accents"):
        if k in changes and changes[k] not in (None, ""):
            fields[k] = changes[k]
            old = st0.get(k)
            said.append("%s: %s → %s" % (EXTRA_RU[k], village.part_text(old) if isinstance(old, (dict, str)) and old else
                                         old or "—", _extra_ru(k, changes[k])))
    if fields.get("rock") or fields.get("clay"):
        f = dict(f, rock=fields.get("rock") or f["rock"], clay=fields.get("clay") or f["clay"])
        known = {"wood": f["wood"], "rock": f["rock"], "clay": f["clay"]}
        f["options"] = {p: [dict(o, value=value_of(o["kind"], f["wood"], f["rock"], f["clay"], f.get("brick")),
                                 unknown=o["unknown"] if _needs(o["kind"]) and not known[_needs(o["kind"])] else None)
                            for o in rows] for p, rows in f["options"].items()}
    for part, kind in changes.items():
        if part not in OPTIONS:
            continue
        o = next((x for x in f["options"][part] if x["kind"] == kind), None)
        if o is None:
            raise ValueError("нет такого варианта: %s %s" % (PART_RU.get(part, part), kind))
        if o["tool"]:
            raise ValueError("для «%s» нужна %s, а её в деревне нет" % (o["ru"], TOOL_RU.get(o["tool"], o["tool"])))
        if o.get("unknown") or not o.get("value") and kind:
            raise ValueError("«%s»: %s" % (o["ru"], o.get("unknown") or "материал не известен"))
        fields[part] = o["value"]
        said.append("%s: %s → %s" % (PART_RU[part], _ru(part, f["current"].get(part)), o["ru"]))
    # The rock and the clay of the style's stone and tiles follow a new rock or clay (a cobble wall of granite stays
    # granite only while the village's rock is granite).
    for part in OPTIONS:
        if part in fields or not st0.get(part):
            continue
        k = _kind(st0.get(part))
        if (k == "cobble" and fields.get("rock")) or (k == "clay" and fields.get("clay")):
            fields[part] = value_of(k, f["wood"], f["rock"], f["clay"])
    if not fields and not newname:
        raise ValueError("нечего менять")
    walls = changes.get("walls", f["current"].get("walls"))
    roof = changes.get("roof", f["current"].get("roof"))
    fields["name"] = newname or (st0.get("name") if st0.get("name") and not ({"walls", "roof"} & set(changes)) else None) \
        or "%s под %s" % (NAME_WALLS.get(walls, "Дома"), NAME_ROOF.get(roof, "крышей"))
    if text or why:
        fields["text"] = str(text or why)[:600]
    err = village.set_style(data, bot, name, fields, place=vid)
    if err:
        raise ValueError(err)
    sig = signature(facts(data, vid))
    change = "; ".join(said) or "название «%s»" % fields["name"]

    def note(st):
        hist = list(st.get("history") or [])
        hist.append({"at": round(time.time()), "by": name, "from": st0.get("name"), "to": fields["name"], "change": change,
                     "why": str(why or "")[:300]})
        st["history"] = hist[-12:]
        st["review"] = dict({"at": round(time.time()), "by": name, "decision": "change", "change": change,
                             "why": str(why or "")[:300], "sig": sig}, **(review_extra or {}))
    _change_board(data, vid, note)
    if bot is not None:
        village.diary_add(data, bot, "сменил стиль деревни на «%s»: %s%s" % (fields["name"], change, " — " + why if why else ""))
    return "стиль деревни теперь «%s»: %s. Новые постройки — в нём." % (fields["name"], change)


def _ru(part, kind):
    o = next((x for x in OPTIONS[part] if x[0] == (kind or "")), None)
    return o[1].split(" — ")[0] if o else (kind or "—")


def _extra_ru(k, v):
    if k == "rock":
        return ROCK_RU.get(v, v)
    if k == "clay":
        return CLAY_RU.get(v, v)
    if k == "roofShape":
        return ROOF_SHAPES.get(v, v)
    if k == "accents":
        return ", ".join(village.part_text(village.style_part(a)) for a in (v if isinstance(v, list) else str(v).split(","))
                         if str(a).strip()) or "нет"
    return str(v)


def fallback(f):
    """The routine's own choice when the builder does not answer: one part a review, to an option better than the one
    now (RANK) whose material lies round the village (the look: not judged when nobody looked), its tool there and the
    stocks for two huts at least (more when more are ahead) — the best of such, most huts at a tie; else {} (keep).
    12.11: not one ladder for every village (thatch → tiles, logs → boards) — a village by a clay bank tiles its roofs,
    one on bare rock lays stone, one in the forest keeps its logs."""
    best = None
    order = ("roof", "walls", "foundation")         # (floors: only the builder's choice; a tie goes to the roof first)
    for part in order:
        now = f["current"].get(part) or ""
        rank_now = RANK[part].get(now, 0)
        for o in f["options"][part]:
            if not o["kind"] or o["now"] or RANK[part].get(o["kind"], 0) <= rank_now:
                continue
            if o["tool"] or o.get("unknown") or not o.get("value") or o.get("local") is False:
                continue
            if o["huts"] < max(PLENTY, f["ahead"]):
                continue
            key = (RANK[part][o["kind"]] - rank_now, -order.index(part), o["huts"])
            if best is None or key > best[0]:
                best = (key, {part: o["kind"]})
    return best[1] if best else {}


# ---- the first style: made of what lies round the village (12.11) ----

def _land_scores(land):
    """How plentiful round the village each stone-age wall and roof is (1 — enough to build of; more — more of it):
    {part: {kind: score}} from the look. 22.11.2026: a village need not be wooden — clay by a bank, stone on outcrops,
    earth and grass on a meadow."""
    trees = sum((land.get("trees") or {}).values())
    rock = sum((land.get("rock") or {}).values())
    bare = sum((land.get("bare") or {}).values())
    clay = sum((land.get("clay") or {}).values())
    sand = sum((land.get("sand") or {}).values())
    grass = int(land.get("grass") or 0) + int(land.get("reeds") or 0)
    soil = int(land.get("soil") or 0)
    walls = {"logs": trees / 6.0 if trees >= 6 else 0,
             "cobble": (bare / 50.0 + rock / 100.0) if rock >= 8 and clay > 0 else 0,
             "mudbrick": clay / 5.0 if clay >= 5 and grass >= 10 and soil else 0,
             "daub": min(trees / 3.0, clay / 5.0) if trees >= 3 and clay and sand and grass >= 10 and soil else 0,
             "cob": grass / 60.0 if soil and grass >= 10 else 0}
    roof = {"thatch": grass / 30.0 if grass >= 30 else 0,
            "sod": min(grass / 30.0, trees / 3.0) if soil and grass >= 10 and trees >= 3 else 0,
            "clay": clay / 10.0 if clay >= 5 else 0}
    return {"walls": walls, "roof": roof}


def _pick(cands, seed):
    """One of the kinds that fit, stable for the village (its seed): two villages on the same land differ when there
    are several to choose of."""
    import zlib
    if not cands:
        return None
    n = int(seed) if str(seed).lstrip("-").isdigit() else zlib.crc32(str(seed).encode())
    return sorted(cands)[n % len(cands)]


def first_fallback(f, seed=0):
    """The village's first style, made by code (first): of what lies round the village (the look) and what the
    residents can make now with stone-age tools — {changes} for apply. 22.11.2026: not always logs under thatch — the
    walls and the roof are of what the land gives most (scores: forest — logs; clay — mud brick, daub; outcrops —
    cobble; a meadow — cob; grass — thatch; grass and a few trees — sod; clay — tiles); of those about as plentiful as
    the most, the village's seed chooses one. No look (it failed): the old order. A stone foundation on bare rock;
    packed earth floors on soil. The rock and the clay found are written in it; the roof's shape by the seed too."""
    import random
    land = f.get("land") or {}
    opt = {p: {o["kind"]: o for o in rows} for p, rows in f["options"].items()}

    def ok(part, kind):
        o = opt[part].get(kind)
        return o is not None and not o["tool"] and not o.get("unknown") and (o.get("value") or not kind) \
            and o.get("local") is not False

    ch = {}
    scores = _land_scores(land) if land.get("at") else {"walls": {}, "roof": {}}
    for part, salt in (("walls", 0), ("roof", 1)):
        fit = {k: s for k, s in scores[part].items() if s >= 1 and ok(part, k)}
        top = max(fit.values()) if fit else 0
        key = int(seed) + 7 * salt if str(seed).isdigit() else "%s:%s" % (seed, salt)
        kind = _pick([k for k, s in fit.items() if s >= top / 2.0], key)
        if kind:
            ch[part] = kind
    if "walls" not in ch:
        trees = sum((land.get("trees") or {}).values())
        bare = sum((land.get("bare") or {}).values())
        first_walls = ["logs"] if trees >= 6 or not land.get("at") else ["cobble"] if bare >= 100 else []
        for kind in first_walls + ["mudbrick", "cobble", "daub", "cob", "logs"]:
            if ok("walls", kind):
                ch["walls"] = kind
                break
    if "roof" not in ch:
        for kind in ("thatch", "shingles", "clay"):
            if ok("roof", kind) and (kind != "thatch" or opt["roof"]["thatch"].get("local") is not False):
                ch["roof"] = kind
                break
    ch.setdefault("roof", "thatch")         # the stone age's only roof without tools: hay bales (asked for if none)
    if ok("foundation", "cobble") and sum((land.get("bare") or {}).values()) >= 20:
        ch["foundation"] = "cobble"
    if ok("floor", "packeddirt") and land.get("at"):
        ch["floor"] = "packeddirt"
    if f.get("rock"):
        ch["rock"] = f["rock"]
    if f.get("clay"):
        ch["clay"] = f["clay"]
    rng = random.Random("%s:%s" % (f.get("vid"), seed))
    ch["roofShape"] = rng.choice(["gable", "gable", "shed"]) if ch["roof"] == "thatch" else rng.choice(["gable", "hip", "shed"])
    return ch


def first_due(f, ctx=None):
    """(True, why) when the village has no style and may be given its first: its wood chosen (village wood — the style's
    logs are of it), round it looked at (or the look failed LAND_FAILS times)."""
    if f["style"]:
        return False, "стиль уже есть"
    seen = f.get("woodSeen") or {}
    if not f.get("woodChosen") and not (seen and not seen.get("counts") and int(seen.get("r") or 0) >= 192):
        return False, "сначала порода деревни"          # (no trees even 192 m round: a style without wood may be made)
    land = f.get("land") or {}
    if not land.get("at") and int(land.get("fails") or 0) < LAND_FAILS:
        return False, "округу ещё не осмотрели"
    return True, "у деревни ещё нет стиля"


_first_lock = threading.Lock()


def first(data, vid, seed=None, f=None, force=False):
    """The village's first style, made by code at once (22.11.2026: стиль пересматривает архитектор — nobody is asked):
    when first_due holds (force: whatever is known — the wait for the look and the wood is over), first_fallback's style
    is written with by «деревня». Returns the board's words, or None."""
    with _first_lock:
        f = f or facts(data, vid)
        ok, _why = first_due(f)
        if not (ok or force and not f["style"]) or village._place(village.load(data), vid).get("style"):
            return None
        changes = first_fallback(f, seed=vid if seed is None else seed)
        said = ", ".join("%s — %s" % (PART_RU[p], _ru(p, changes.get(p))) for p in ("walls", "roof") if changes.get(p))
        land = f.get("land") or {}
        text = ("Первый стиль деревни — из того, что растёт и лежит вокруг: %s." if land.get("at") else
                "Первый стиль деревни: %s.") % said
        why = "из того, что вокруг: %s" % land_text(land)[:200]
        return apply(data, vid, None, BY, changes, why, f, text=text)


FIRST_LOOK_WAIT = 600       # real seconds a village without a style waits for its look and its wood, then gets one anyway
_first_seen = {}            # vid -> the time first_tick last looked (at most once a minute)


def _wait_path(data, vid):
    return os.path.join(data, "claudebots", "architect", "base" if vid is None else str(vid), "config.json")


def _wait_since(data, vid, v=None, write_now=None):
    """When the village began to wait for its first style: its founding's time, else the first time first_tick saw it
    without one (kept in the architect's per-village config.json «styleWaitSince»; write_now: written if missing)."""
    t = ((v or {}).get("founded") or {}).get("t")
    if isinstance(t, (int, float)):
        return float(t)
    c = jsonio.read(_wait_path(data, vid), {}, kind=dict)
    if isinstance(c.get("styleWaitSince"), (int, float)):
        return float(c["styleWaitSince"])
    if write_now is not None:
        import village_architect
        village_architect.set_config(data, vid, styleWaitSince=round(write_now))
        return float(write_now)
    return None


def first_wait_over(data, vid, v=None, now=None, grace=120):
    """True when a village has waited for its first style past FIRST_LOOK_WAIT (and a loop's minute or two): the
    drafts must not wait any longer (routine.style_decided)."""
    since = _wait_since(data, vid, v)
    return since is not None and (now or time.time()) - since > FIRST_LOOK_WAIT + grace


def first_tick(data, vid, now=None):
    """The village's first style, from the service's loop (village_architect.tick; 22.11.2026: a village-level thing,
    not a resident's turn — a village of souls or with its builder dead got none). The look and the wood known — the
    land's style at once; otherwise, after FIRST_LOOK_WAIT, of whatever is known: the wood chosen, else the one most
    seen round it, else the most held in its stores, else the first of WOODS. Returns the board's words, or None."""
    now = time.time() if now is None else now
    if now - _first_seen.get(vid, 0) < 60:
        return None
    _first_seen[vid] = now
    b = village.load(data)
    v = village.village_of(b, vid)
    if v is None or v.get("style"):
        return None
    f = facts(data, vid)
    if first_due(f)[0]:
        return first(data, vid, f=f)
    since = _wait_since(data, vid, v, write_now=now)
    if now - since < FIRST_LOOK_WAIT:
        return None
    seen = (v.get("woodSeen") or {}).get("counts") or {}
    wood = f.get("wood") or _most(seen) or f.get("woodHeld") or WOODS[0]
    return first(data, vid, f=facts(data, vid, wood=wood), force=True)


# ---- the routine's part ----

def builder(ctx):
    """Who looks round the village for its first style (the survey) and has it written: the carpenter, else the Master,
    else the first resident (22.11.2026: nobody chooses it — any village gets one)."""
    rs = ctx.residents() if hasattr(ctx, "residents") else []
    return ctx.who("C") or ctx.who("M") or (rs[0] if rs else None)


def style_value(st, part):
    """The board's part as construct takes it (walls=logs:pine, roof=clay:red), or None."""
    p = (st or {}).get(part)
    if not p:
        return None
    if isinstance(p, str):
        return p
    return p.get("kind") + (":" + p["material"] if p.get("material") else "")


def main(argv):
    data, vid = None, 1
    if "--data" in argv:
        data = argv[argv.index("--data") + 1]
    if "--village" in argv:
        vid = int(argv[argv.index("--village") + 1])
    import ctl
    data = data or ctl.data_path()
    f = facts(data, vid)
    print(describe(f, due(f)[1]))
    if f["style"]:
        print("one step the numbers favour:", fallback(f) or "keep")
    else:
        print("first style:", first_due(f)[1], "— made by code:", first_fallback(f, vid))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
