"""A door into a doorway and a bed into a house, as a player puts them from the bag (20.11 «Проба» e223, e218).

A resident with a door-solid-oak in the bag stood before Зарево's open cellar doorway, one with a hay bed in his finished
house; `build` refuses things of two cells («takes more than one cell: that one goes up by hand») and asks for cells, so
they asked the players for coordinates and gave the things away. Now the skill `поставить дверь|кровать` names the
building in words (its number, «погреб», «мой дом» or nothing: the one I stand by) and the body finds the place itself —
the mod's doorspot / putdoor, bedspot / putbed (src/DoorBed.cs): a doorway two high between jambs, set from outside; two
cells of the floor with the head to a wall, away from the door, the rest of the floor still one walk.

    target(words, buildings, my_id, here, home)  → (building or None, point or None, why)
    door_order(building, point) / bed_order(building, point)   → the mod's order (without "do")
"""
import re

import geom

HOUSES = ("hut", "house", "longhouse", "copy")
KIND_WORDS = (
    (("погреб", "подвал", "cellar"), ("cellar",)),
    (("склад", "амбар", "storehouse"), ("storehouse", "barn")),
    (("кузн", "smithy"), ("smithy",)),
    (("мастерск", "workshop"), ("workshop",)),
    (("дровяник", "woodshed"), ("woodshed",)),
    (("курятник", "coop"), ("coop",)),
    (("навес", "shelter", "kilnshed"), ("shelter", "kilnshed")),
)
OWN = ("мой", "моём", "моем", "мою", "моего", "свой", "своём", "своем", "свою", "своего", "own", "my")
FILLER = ("в", "во", "у", "на", "к", "проём", "проем", "проёме", "проеме", "двери", "дверь", "дом", "доме", "дома",
          "постройке", "постройки", "постройка", "здание", "здании", "номер", "№", "the", "in", "at", "of", "house")
DOOR_WORDS = ("дверь", "двери", "door", "дверку")
BED_WORDS = ("кровать", "кровати", "постель", "bed", "лежанку")


def strip_flags(words):
    """The words without ctl's flags (`--wait 60`, `--say '…'`): a skill gets them as words (a number in them read as a
    building's number)."""
    out, i, words = [], 0, list(words)
    while i < len(words):
        w = str(words[i])
        if w == "--say" or (w == "--wait" and i + 1 < len(words) and str(words[i + 1]).isdigit()):
            i += 2
            continue
        if not w.startswith("--"):
            out.append(words[i])
        i += 1
    return out


def kind_of(words):
    """'door' / 'bed' by the first word, else None."""
    w = str(words[0]).lower() if words else ""
    if w in DOOR_WORDS:
        return "door"
    if w in BED_WORDS:
        return "bed"
    return None


def _box(b):
    box = (b or {}).get("box") or []
    return [int(v) for v in box] if len(box) == 6 else None


def inside(box, p, grow=0):
    """Whether the point [x, (y,) z] is inside the box (grown by grow on x and z)."""
    if not box or not p:
        return False
    x, z = float(p[0]), float(p[-1])
    return box[0] - grow <= x < box[3] + 1 + grow and box[2] - grow <= z < box[5] + 1 + grow


def _dist(box, p):
    if not box or not p:
        return 1e9
    cx, cz = (box[0] + box[3] + 1) / 2.0, (box[2] + box[5] + 1) / 2.0
    return geom.flat((cx, cz), (float(p[0]), float(p[-1])))


def numbers_of(words):
    """(building number or None, [x, y, z] or None) from the words: a point is x,y,z in one word or the last three
    standalone numbers; a standalone number before them (or alone) is a building's number («в доме 29 1 2 3»)."""
    point, ints = None, []
    for w in words:
        w = str(w).lstrip("№#")
        if "," in w:
            nums = re.findall(r"-?\d+(?:\.\d+)?", w)
            if len(nums) >= 3 and point is None:
                point = [int(float(v)) for v in nums[:3]]
        elif re.match(r"^-?\d+(?:\.\d+)?$", w):
            ints.append(int(float(w)))
    if point is None and len(ints) >= 3:
        point, ints = ints[-3:], ints[:-3]
    return (str(ints[0]) if ints else None), point


def own_house(buildings, my_id, home=None):
    """My house: a house's box I own, else the one round my home's point."""
    mine = [b for b in buildings if str(b.get("owner")) == str(my_id) and b.get("kind") in HOUSES and _box(b)]
    if mine:
        return mine[0]
    if home:
        for b in buildings:
            if b.get("kind") in HOUSES and inside(_box(b), home, 1):
                return b
    return None


def village_of_owner(owner):
    """The village id in an owner like «village-3-cellar», else None."""
    m = re.match(r"^village-(\d+)-", str(owner or ""))
    return int(m.group(1)) if m else None


def ours(b, my_id, vid=None, centre=None):
    """A building the resident may fit a door to without being told which: its own house, or one of its village that is
    nobody's own house (a cellar, a storehouse, a workshop) — not another resident's house, not another village's."""
    owner = str(b.get("owner") or "")
    if owner == str(my_id):
        return True
    if b.get("kind") in HOUSES:
        return False                        # another's house (a resident's, a player's, an order's)
    v = village_of_owner(owner)
    if v is not None and vid is not None and v != vid:
        return False
    if centre and _box(b) and _dist(_box(b), centre) > VILLAGE_R:
        return False
    return True


VILLAGE_R = 96          # a building farther than this from the village's centre is not of the village
NAME_IT = "назови, куда: поставить дверь у дома N / в проём x,y,z"


def target(words, buildings, my_id, here, home=None, kind="door", vid=None, centre=None):
    """What the words name: (building, point, why). A number — the building of that number (buildings.json); «погреб»,
    «склад»… — the nearest of that kind; «мой дом» — my own; a point (x,y,z) — a door: there (the building round it, if
    any); a bed: inside my own house or the house named with it. Nothing — a bed: my own house; a door: my own house when
    I stand by it, else a building of my village I stand in or by (within 3, `ours`), else none: why says to name it."""
    rest = [str(w).lower() for w in words[1:]] if kind_of(words) else [str(w).lower() for w in words]
    num, pt = numbers_of(rest)
    named = None
    if num is not None:
        named = next((b for b in buildings if str(b.get("id")) == num), None)
        if not named:
            return None, None, "постройки №%s нет на карте построек" % num
    if pt:
        if kind == "bed":
            house = named or own_house(buildings, my_id, home)
            if not house:
                return None, None, "кровать ставят в свой дом: своего дома на карте построек нет — поставить кровать в доме N x,y,z"
            if not inside(_box(house), pt):
                return None, None, "клетка %s не в доме «%s» (№%s) — кровать ставят в свой дом или в названный" % (
                    " ".join(map(str, pt)), house.get("name") or house.get("kind"), house.get("id"))
            return house, pt, None
        b = named or next((b for b in buildings if inside(_box(b), pt, 1) and b.get("kind") not in ("pen",)), None)
        return b, pt, None
    if named:
        return named, None, None
    words_ = [w for w in rest if w not in FILLER]
    for keys, kinds in KIND_WORDS:
        if any(w.startswith(k) for w in words_ for k in keys):
            cands = [b for b in buildings if b.get("kind") in kinds and _box(b)]
            mine = [b for b in cands if ours(b, my_id, vid, centre)]
            if not cands:
                return None, None, "постройки такого вида (%s) на карте построек нет" % ", ".join(kinds)
            return min(mine or cands, key=lambda b: _dist(_box(b), here)), None, None
    if any(w in OWN for w in words_) or not words_:
        b = own_house(buildings, my_id, home)
        if b and (words_ or kind == "bed" or inside(_box(b), here, 3)):
            return b, None, None
        if words_ or kind == "bed":
            return None, None, "своего дома на карте построек нет — назови номер дома (board / building) или x,y,z"
    if words_:
        # a building by its name («дом собраний»)
        wanted = " ".join(words_)
        for b in buildings:
            n = str(b.get("name") or "").lower()
            if n and (wanted in n or n in wanted) and _box(b):
                return b, None, None
        return None, None, "не знаю постройку «%s» — номер (board / building), «погреб», «мой дом» или x,y,z" % wanted
    if here:
        near = [b for b in buildings if _box(b) and b.get("kind") not in ("pen", "road", "path") and inside(_box(b), here, 3)
                and ours(b, my_id, vid, centre)]
        if near:
            return min(near, key=lambda b: _dist(_box(b), here)), None, None
    return None, None, NAME_IT


def plan_door_at(building):
    """The door's cell of the building's own plan ({"at"} or a bare [x, y, z]), or None."""
    plan = (building or {}).get("plan_data") or {}
    d = plan.get("door") if isinstance(plan, dict) else None
    if isinstance(d, dict):
        d = d.get("at")
    if isinstance(d, (list, tuple)) and len(d) >= 3:
        return [int(v) for v in d[:3]]
    return None


def door_order(building, point, here=None):
    """putdoor's / doorspot's arguments: the point (near it, r=2); a building — its box, its plan's door cell or middle.
    Neither — {}: the body searches no doorway round the resident (another's door, an alley under an overhang)."""
    o = {}
    box = _box(building)
    if box:
        o["box"] = box
    if point:
        o["near"], o["r"] = list(point), 2
    elif box:
        at = plan_door_at(building)
        if at and inside(box, at, 1):
            o["near"], o["r"] = at, 3
        else:
            o["near"] = [(box[0] + box[3]) // 2, box[1] + 1, (box[2] + box[5]) // 2]
            o["r"] = max(3, min(12, max(box[3] - box[0], box[5] - box[2]) // 2 + 2))
    return o


def bed_order(building, point):
    """putbed's / bedspot's arguments: feet= at the point; a building — its box."""
    o = {}
    if point:
        o["feet"] = list(point)
    box = _box(building)
    if box:
        o["box"] = box
    return o


def name_of(building):
    if not building:
        return "здесь"
    return "%s №%s" % (building.get("name") or building.get("kind") or "постройка", building.get("id"))


def spot_words(kind, msg):
    """The body's English answer for a spot, a line in Russian for the agent (coordinates kept)."""
    m = msg or ""
    if kind == "door":
        a = re.search(r"a doorway at (-?\d+) (-?\d+) (-?\d+), outside to the (\w+)", m)
        if a:
            side = {"north": "север", "south": "юг", "east": "восток", "west": "запад"}.get(a.group(4), a.group(4))
            return "проём %s %s %s, снаружи — %s" % (a.group(1), a.group(2), a.group(3), side)
    else:
        a = re.search(r"feet at (-?\d+) (-?\d+) (-?\d+), head at (-?\d+) (-?\d+) (-?\d+)", m)
        if a:
            return "место: ноги %s %s %s, изголовье %s %s %s (к стене)" % a.groups()
    return m


NO_SPOT_DOOR = ("свободного проёма не нашёл(а): %s. Проём — щель в стене шириной 1 и высотой 2, с перекрытием сверху; "
                "если дверь уже стоит, второй не надо. Назови точку: поставить дверь в проём x,y,z")
NO_SPOT_BED = ("места для кровати не нашёл(а): %s. Нужны две клетки пола под крышей, изголовье к стене, не у двери; "
               "назови точку: поставить кровать x,y,z (ноги)")
