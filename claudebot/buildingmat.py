"""What a census building is made of, for «где каменный дом» (15.11 «Проба» e106: Лука не нашёл «каменный дом» по слову
игрока — «каменный» в разборе `где` стало «камни на земле», а дом потерялся, и он просил показать).

The mod's census (claudebots/buildings/<id>.json: the box's `palette` of block codes and `cells`, one palette index per
block of the box) says what the walls are of. A resident asks by the words a player uses — material and kind: «каменный дом»,
«деревянный склад», «глиняный дом» — and finds the building by itself, as a player finds one by looking.

    split(words)               (the materials named in the words, the rest of the words)
    shares(data, building)     {material: share of the building's blocks of walls and floors}
    words_of(shares)           «камень 12%, брёвна 70%» for the answer
"""
import os
import re

import jsonio

# the materials as a player names them: (stems of the adjective, key)
ADJECTIVES = (
    (("каменн", "булыжн", "валунн"), "stone"),
    (("бревенч", "брёвен", "срубов"), "log"),
    (("досчат", "дощат"), "plank"),
    (("деревянн", "древесн"), "wood"),        # logs and planks both
    (("глинян", "саманн", "мазан", "кирпичн"), "clay"),
    (("соломенн", "тростников"), "thatch"),
)
# the codes of the blocks: key -> regex of the block code
CODES = {
    "stone": re.compile(r"^(cobblestone|stonebrick|rock-|polishedrock|chiseled|stone-)"),
    "log": re.compile(r"^(log-placed|debarkedlog|log-)"),
    "plank": re.compile(r"^(planks-|plank-)"),
    "clay": re.compile(r"^(mudbrick|bricks?-|claybrick|daub|clayshingleblock)"),
    "thatch": re.compile(r"^(thatch|hay-|straw)"),
}
RU = {"stone": "камень", "log": "брёвна", "plank": "доски", "clay": "глина и кирпич", "thatch": "солома"}
# (a plank wall and a log wall are both «wood»)
GROUPS = {"wood": ("log", "plank")}
NOT_WALL = re.compile(r"^(air|slantedroofing|bed-|door-|tallgrass|forestfloor|soil-|sand-|gravel-|multiblock|trapdoor|torch|"
                      r"chest|storagevessel|stationarybasket|quern|groundstorage|crock|claypot|bowl)")

_cache = {}         # path -> (mtime, shares)


def split(words):
    """([materials named], [the other words]) of a query: «каменный дом» -> (["stone"], ["дом"])."""
    mats, rest = [], []
    for w in words or []:
        lw = str(w).lower().replace("ё", "е")
        key = next((k for stems, k in ADJECTIVES if any(lw.startswith(s.replace("ё", "е")) for s in stems)), None)
        if key and len(lw) > 5:
            mats.append(key)
        else:
            rest.append(w)
    return mats, rest


def _read(path):
    return jsonio.read(path)


def shares(data, building):
    """{material key: share (0..1)} of what the building's blocks of walls and floors are made of (the roof, doors, beds,
    air, ground and what stands in it left out), or {} when the census has no snapshot of it."""
    path = os.path.join(data, "claudebots", "buildings", "%s.json" % building.get("id"))
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    snap = _read(path) or {}
    pal, cells = snap.get("palette") or [], snap.get("cells") or []
    count = {}
    for i in cells:
        try:
            code = str(pal[int(i)]).split(":")[-1]
        except (IndexError, ValueError, TypeError):
            continue
        if NOT_WALL.match(code):
            continue
        for key, rx in CODES.items():
            if rx.match(code):
                count[key] = count.get(key, 0) + 1
                break
    total = sum(count.values())
    out = {k: n / float(total) for k, n in count.items()} if total else {}
    for group, keys in GROUPS.items():
        out[group] = sum(out.get(k, 0) for k in keys)
    _cache[path] = (mtime, out)
    return out


def has(sh, mats, least=0.3):
    """The building is of every named material (at least `least` of its walls and floors — a cobble hearth is not a stone house)."""
    return bool(sh) and all(sh.get(m, 0) >= least for m in mats)


def words_of(sh):
    """«брёвна 80%, камень 12%» — the main materials of the walls, as said."""
    items = sorted(((v, k) for k, v in sh.items() if k in RU and v >= 0.05), reverse=True)
    return ", ".join("%s %d%%" % (RU[k], round(v * 100)) for v, k in items[:3])
