"""Checks of an architect's plan by code before anyone touches the world (docs/village-architect.md, «Проверка кодом»).

check(plan, env) -> {"ok", "defects": [{"code", "msg", "at"?}], "warnings": [...], "facts": {...}}
env (all optional):
  ground(x, z) -> the top solid ground y (None: not known); surface(x, z) -> a letter as terrain.kind_of (~ water, T tree)
  obstacles: [{"name", "box": [x1, z1, x2, z2]}]  — buildings, open projects with plans, other plots' houses
  zones: [{"name", "box": [x1, z1, x2, z2]}];  roads: [{"name", "points": [[x, z], ...], "width": w}]
  plot: {"id", "box": [x1, z1, x2, z2], "faces": "s"} — the layout's plot for it;  streets: [{"points": [[x, z]...]}]
  can: {"woods": [...], "rocks": [...], "clays": [...], "roofing": [...], "metal": bool, "light": bool}
The rules: benchmark/architecture_3x3/shared/RELOAD_RULES.md, orientation_rules.json, the owner's playability notes
(memory «Удобство построек для игрока»: no jumps, headroom, furniture facing a free cell)."""
import math
import re

SIDE_VEC = {"north": (0, 0, -1), "south": (0, 0, 1), "east": (1, 0, 0), "west": (-1, 0, 0)}
SHORT = {"n": "north", "s": "south", "e": "east", "w": "west"}
# Full blocks a thing can lean on or stand on.
SOLID = re.compile(r"^(log-placed|log-grown|debarkedlog|planks-|cobblestone|stonebricks|mudbrick|cob-|rammed|daub-|"
                   r"claybricks|hay-normal|packeddirt|stonepath|soil|rock-|chiseled|microblock|agedstonebricks|"
                   r"polishedrock|drystone)")
WALL_HUNG = re.compile(r"^(shelf-normal|toolrack|tapestry|painting|torchholder-[a-z]+-(empty|filled)|moldrack|sign-wall)-(north|south|east|west)$")
WALL_LANTERN = re.compile(r"^lantern-(small|large)?-?(north|south|east|west)$")
HANG = re.compile(r"^(lantern(-small|-large)?-down|chandelier)")
ON_FLOOR = re.compile(r"^(lantern(-small|-large)?-up|barrel|table-|chest-|stationarybasket-|crate|trunk|firewood|"
                      r"plankslab|bed-|storagevessel|clayoven|firepit|forge|anvil|quern|chair|groundstorage)")
PILES = re.compile(r"^(firewood|groundstorage)$")
# Stores that stand on one another (a chest on a chest, a crate on a crate, a trunk on a trunk): blocks of their own, no
# ground storage — the game keeps them after a restart (23.11.2026: a storehouse's stores two high).
STACKS = re.compile(r"^(chest-|labeledchest-|trunk-|crate$)")
# A trunk (a chest of two cells) set at a cell takes the next one too: the game's multiblock (chest-trunk.json).
TRUNK_OTHER = {"north": (1, 0), "east": (0, 1), "south": (-1, 0), "west": (0, -1)}


_CAT = {}


def _catalog(code):
    """(class, support offset or None) of a block by the game's catalog (archcatalog); (None, None) without it."""
    if code not in _CAT:
        try:
            import archcatalog
            _CAT[code] = (archcatalog.cls(code), archcatalog.support(code))
        except Exception:      # noqa: BLE001 — no catalog: the old rules only
            _CAT[code] = (None, None)
    return _CAT[code]


def trunk_other(x, y, z, code):
    """The second cell of a trunk-<side> set at (x, y, z); None for anything else."""
    if not str(code).startswith("trunk-"):
        return None
    d = TRUNK_OTHER.get(_suffix(code))
    return (x + d[0], y, z + d[1]) if d else None
VESSELS = re.compile(r"^(storagevessel|crock|claypot)")
LIGHT = re.compile(r"^(lantern|torchholder-[a-z]+-filled|oillamp|chandelier|torch-)")
PATH_CELL = re.compile(r"^(packeddirt|stonepath-free|stonepath-snow)$")    # a path in the ground: may leave the plot for the street
FACED = re.compile(r"^(chest|stationarybasket|trunk|clayoven|forge)-?.*-(north|south|east|west)$")
ROOFING = re.compile(r"^slantedroofing[a-z]*-([a-z]+)-")
HOUSE_KINDS = ("hut", "house", "longhouse", "workshop", "storehouse", "barn", "coop")
OPEN_KINDS = ("woodshed", "shelter", "smithy", "kilnshed", "stall")      # (archrequirements.OPEN: no door, an open side)
UTILITY_KINDS = OPEN_KINDS + ("coop",)       # small utility buildings: a roof in scale with them (4b)


def _solid(code):
    """A full block a thing leans on or stands on: the old list, or a solid block of the game's catalog (plaster,
    hardened clay, glass, carved logs, shingle blocks… — architect v2: a shelf on a plaster wall is held)."""
    if not code:
        return False
    if SOLID.match(code):
        return True
    k, _ = _catalog(code)
    return k == "solid" and not re.match(r"^(sand|gravel)-", code)


def _suffix(code):
    m = re.search(r"-(north|south|east|west)(-free)?$", code)
    return m.group(1) if m else None


def _box_hit(a, b, margin=0):
    return not (a[2] + margin < b[0] or b[2] + margin < a[0] or a[3] + margin < b[1] or b[3] + margin < a[1])


def _seg_dist(p, a, b):
    ax, az = a
    bx, bz = b
    px, pz = p
    dx, dz = bx - ax, bz - az
    L = dx * dx + dz * dz
    t = 0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / L))
    return math.hypot(px - (ax + t * dx), pz - (az + t * dz))


def _poly_dist(p, pts):
    if not pts:
        return None
    if len(pts) == 1:
        return math.hypot(p[0] - pts[0][0], p[1] - pts[0][1])
    return min(_seg_dist(p, pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _nearest_on(p, pts):
    best, bd = None, None
    for i in range(max(1, len(pts) - 1)):
        a = pts[i]
        b = pts[i + 1] if i + 1 < len(pts) else pts[i]
        dx, dz = b[0] - a[0], b[1] - a[1]
        L = dx * dx + dz * dz
        t = 0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L))
        q = (a[0] + t * dx, a[1] + t * dz)
        d = math.hypot(p[0] - q[0], p[1] - q[1])
        if bd is None or d < bd:
            best, bd = q, d
    return best, bd


def materials_of(code):
    """(family, name) pairs a block code takes: ("wood", "oak"), ("rock", "granite"), ("roofing", "thatch"), ("metal", "")."""
    out = []
    m = re.match(r"^(log-placed|planks|debarkedlog|plankslab|supportbeam|door-solid|roughhewnfence|roughhewnfencegate|woodenpath)-([a-z]+)", code)
    if m:
        out.append(("wood", m.group(2)))
    m = re.match(r"^(cobblestone|stonebricks)-([a-z]+)", code)
    if m:
        out.append(("rock", m.group(2)))
    m = ROOFING.match(code)
    if m:
        out.append(("roofing", m.group(1)))
    if code.startswith("lantern"):
        out.append(("metal", "lantern"))
    if code.startswith("claybricks"):
        out.append(("clay", "fire"))
    return out


def check(plan, env=None):
    env = env or {}
    ground = env.get("ground")
    surface = env.get("surface")
    cells = {(c[0], c[1], c[2]): c[3] for c in plan.get("cells") or []}
    defects, warnings = [], []
    facts = {"cells": len(cells)}

    def bad(code, msg, at=None, limit=6):
        if sum(1 for d in defects if d["code"] == code) >= limit:
            return
        d = {"code": code, "msg": msg}
        if at is not None:
            d["at"] = list(at)
        defects.append(d)

    def gy(x, z):
        return ground(x, z) if ground else None

    def solid_at(x, y, z):
        c = cells.get((x, y, z))
        if c is not None:
            return _solid(c)
        g = gy(x, z)
        if g is not None and y <= g:
            return True
        return False

    door = plan.get("door") or {}
    bed = plan.get("bed") or {}
    taken = set(cells)
    if door.get("at"):
        a = tuple(door["at"])
        taken |= {a, (a[0], a[1] + 1, a[2])}
    if bed.get("head"):
        taken |= {tuple(bed["head"]), tuple(bed["feet"])}
    for (x, y, z), code in cells.items():
        o = trunk_other(x, y, z, code)
        if o:
            if o in cells:
                bad("trunk_cell_taken", "%s в %s занимает и %s, а там %s" % (code, (x, y, z), o, cells[o]), o)
            taken.add(o)

    if bed.get("head"):
        for k in ("head", "feet"):
            c = tuple(bed[k])
            if c in cells:
                bad("bed_blocked", "кровать (её ставит код) занимает %s и %s, а там %s — убери деталь оттуда или bed: none у "
                    "корпуса, где не спят" % (bed["head"], bed["feet"], cells[c]), c)

    def free(x, y, z):
        if (x, y, z) in taken:
            return False
        g = gy(x, z)
        return g is None or y > g

    # 0. Stock is no cell of a building (planstock, 19.11): firewood, stacks, piles — a place in plan["storage"].
    try:
        import planstock
        stock = [(k, c) for k, c in cells.items() if planstock.is_stock(c)]
    except ImportError:
        stock = []
    if stock:
        bad("stock_in_plan", "%d клеток запаса в чертеже (например %s в %s): дрова и кучи — не блоки постройки; дай им место "
            "в building.storage [{\"at\": [dx,dy,dz], \"what\": \"firewood\"}]" % (len(stock), stock[0][1], stock[0][0]), stock[0][0])

    # 0b. Places for stock: on solid ground or floor, free, never one over another (a pile on a pile falls at a restart).
    spots = {tuple(int(v) for v in s["at"][:3]) for s in plan.get("storage") or [] if isinstance(s, dict) and s.get("at")}
    # (a place for a chest, a trunk or a crate — the stores of a storehouse, 24.11.2026 — may stand on one of its own kind:
    # the game keeps a chest on a chest, a crate on a crate; only piles fall)
    boxes = {tuple(int(v) for v in s["at"][:3]): str(s.get("code") or "").split("-")[0] for s in plan.get("storage") or []
             if isinstance(s, dict) and s.get("at") and str(s.get("code") or "").startswith(("chest", "trunk", "crate"))}
    for (x, y, z) in sorted(spots):
        stacked = (x, y, z) in boxes and boxes.get((x, y - 1, z)) == boxes[(x, y, z)]
        if (x, y - 1, z) in spots and not stacked:
            bad("pile_on_pile", "место под запас в %s над другим местом — куча на куче, игра снимет верхнюю" % ((x, y, z),), (x, y, z))
        elif (x, y, z) in cells:
            bad("storage_taken", "место под запас в %s занято (%s)" % ((x, y, z), cells[(x, y, z)]), (x, y, z))
        elif not stacked and not solid_at(x, y - 1, z):
            bad("object_without_support", "место под запас в %s: под ним пусто" % ((x, y, z),), (x, y, z))

    # 1. What the game takes away after a restart.
    for (x, y, z), code in cells.items():
        if WALL_HUNG.match(code):
            v = SIDE_VEC[_suffix(code)]
            if not solid_at(x + v[0], y, z + v[2]):
                bad("wall_item_without_support", "%s в %s: нет сплошного блока со стороны %s — игра снимет его после "
                    "перезапуска" % (code, (x, y, z), _suffix(code)), (x, y, z))
        elif WALL_LANTERN.match(code):
            v = SIDE_VEC[_suffix(code)]
            if not solid_at(x - v[0], y, z - v[2]):
                bad("wall_lantern_without_support", "%s в %s: настенному фонарю нужна стена с противоположной стороны"
                    % (code, (x, y, z)), (x, y, z))
        elif HANG.match(code):
            if not solid_at(x, y + 1, z):
                bad("hanging_without_support", "%s в %s: над подвесным нет блока" % (code, (x, y, z)), (x, y, z))
        elif ON_FLOOR.match(code):
            below = cells.get((x, y - 1, z))
            if PILES.match(code) and below and PILES.match(below):
                bad("pile_on_pile", "%s в %s: куча на куче — игра снимет верхнюю" % (code, (x, y, z)), (x, y, z))
            elif VESSELS.match(code) and below and VESSELS.match(below):
                bad("vessel_on_vessel", "%s в %s: сосуд на сосуде — снимется" % (code, (x, y, z)), (x, y, z))
            elif STACKS.match(code) and below and STACKS.match(below):
                pass                        # (a store on a store: they stay)
            elif not solid_at(x, y - 1, z) and not (below or "").startswith(("slantedroofing", "plankslab")):
                bad("object_without_support", "%s в %s: под ним пусто" % (code, (x, y, z)), (x, y, z))
        elif re.match(r"^glasspane-.*-(ns|ew)$", code):
            # A pane lies in its wall's line: -ns thin along z — in a wall running west–east; -ew in one running north–south
            # (pane.json selection boxes). Turned across, it stands in the window like a fin.
            along_x = solid_at(x - 1, y, z) or solid_at(x + 1, y, z)
            along_z = solid_at(x, y, z - 1) or solid_at(x, y, z + 1)
            want = "ns" if along_x and not along_z else "ew" if along_z and not along_x else None
            if want and not code.endswith("-" + want):
                bad("pane_turned", "%s в %s: стекло поперёк стены — здесь нужно …-%s" % (code, (x, y, z), want), (x, y, z))
        else:
            # Any other block of the game's catalog (architect v2, 23.11.2026): its class says what holds it — a wall at
            # its back (shelves, racks, paintings, signs), a ceiling (hung lights), a firm block below (furniture, stores).
            k, sup = _catalog(code)
            if sup is None:
                continue
            below = cells.get((x, y - 1, z))
            if k == "floor" and below and STACKS.match(code) and STACKS.match(below):
                continue
            if solid_at(x + sup[0], y + sup[1], z + sup[2]):
                continue
            if k == "floor" and re.search(r"(slantedroofing|slab|stairs)", below or ""):
                continue                    # (on a slab or a stair: it stands on its top)
            where = (x + sup[0], y + sup[1], z + sup[2])
            if k == "wall":
                bad("wall_item_without_support", "%s в %s: позади (%s) нет сплошного блока — игра снимет его после "
                    "перезапуска" % (code, (x, y, z), where), (x, y, z))
            elif k == "hang":
                bad("hanging_without_support", "%s в %s: над ним нет блока" % (code, (x, y, z)), (x, y, z))
            else:
                bad("object_without_support", "%s в %s: под ним пусто" % (code, (x, y, z)), (x, y, z))

    # 2. Nothing hangs in the air: every cell joined face to face to one that stands on the ground.
    if cells:
        start = [k for k in cells if solid_at(k[0], k[1] - 1, k[2]) and (k[0], k[1] - 1, k[2]) not in cells
                 or (gy(k[0], k[2]) is not None and k[1] <= gy(k[0], k[2]) + 1)]
        if not ground:
            ymin = min(k[1] for k in cells)
            start = [k for k in cells if k[1] == ymin]
        seen = set(start)
        todo = list(start)
        while todo:
            x, y, z = todo.pop()
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                n = (x + dx, y + dy, z + dz)
                if n in cells and n not in seen:
                    seen.add(n)
                    todo.append(n)
        loose = [k for k in cells if k not in seen]
        facts["floating"] = len(loose)
        for k in loose[:4]:
            bad("floating", "%s в %s ни на что не опирается (не связано с землёй)" % (cells[k], k), k)

    # 3. The door: its doorway clear, a way to it from outside and in from it without a jump.
    kind = plan.get("kind")
    y0 = (plan.get("origin") or [0, 0, 0])[1]
    walk_start = None
    if door.get("at"):
        ax, ay, az = door["at"]
        side = door.get("side") or "south"
        v = SIDE_VEC.get(side, (0, 0, 1))
        for y in (ay, ay + 1):
            if (ax, y, az) in cells:
                bad("doorway_blocked", "проём двери %s занят: %s" % ((ax, y, az), cells[(ax, y, az)]), (ax, y, az))
        out = (ax + v[0], ay, az + v[2])
        inn = (ax - v[0], ay, az - v[2])
        for name, c in (("перед дверью", out), ("за дверью", inn)):
            if not (free(*c) and free(c[0], c[1] + 1, c[2])):
                bad("door_approach_blocked", "%s %s занято" % (name, c), c)
            elif not solid_at(c[0], c[1] - 1, c[2]):
                g = gy(c[0], c[2])
                if g is not None and g < c[1] - 1:
                    bad("door_step", "%s %s: земля на %d ниже порога — входить прыжком; нужна ступень или пол ниже"
                        % (name, c, c[1] - 1 - g), c)
        for sv in ((v[2], 0, v[0]), (-v[2], 0, -v[0])):
            j = (ax + sv[0], ay, az + sv[2])
            if not solid_at(*j) and kind in HOUSE_KINDS:
                warnings.append("у двери %s сбоку нет стены (%s)" % ((ax, ay, az), j))
        walk_start = inn
        facts["door"] = {"at": door["at"], "side": side}
    elif kind in HOUSE_KINDS:
        bad("no_door", "у дома нет двери")

    # 4. Inside: from the door, on the floor, two blocks of headroom, to the bed and every store's front.
    boxes = [m["box"] for m in plan.get("masses") or []] or ([[plan["origin"][0], plan["origin"][2],
                                                              plan["origin"][0] + plan["size"][0] - 1,
                                                              plan["origin"][2] + plan["size"][1] - 1]]
                                                            if plan.get("origin") and plan.get("size") else [])

    rooms = [m["box"] for m in plan.get("masses") or [] if m.get("kind") in HOUSE_KINDS] or boxes

    def interior(x, z):
        return any(b[0] < x < b[2] and b[1] < z < b[3] for b in rooms)

    def walkable(x, z):
        return free(x, y0, z) and free(x, y0 + 1, z) and solid_at(x, y0 - 1, z)

    reach = set()
    if walk_start and kind in HOUSE_KINDS:
        if walkable(walk_start[0], walk_start[2]):
            todo = [(walk_start[0], walk_start[2])]
            reach.add(todo[0])
            links = {(l["at"][0], l["at"][2]) for l in plan.get("links") or []}
            while todo:
                x, z = todo.pop()
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    n = (x + dx, z + dz)
                    if n in reach:
                        continue
                    if (interior(*n) or n in links) and walkable(*n):
                        reach.add(n)
                        todo.append(n)
        else:
            bad("no_way_in", "за дверью %s нельзя встать (пол, просвет 2 блока)" % (walk_start,), walk_start)
        inner_free = [(x, z) for b in rooms for x in range(b[0] + 1, b[2]) for z in range(b[1] + 1, b[3]) if walkable(x, z)]
        cut = [c for c in inner_free if c not in reach]
        facts["inside"] = {"walkable": len(inner_free), "reached": len(reach)}
        if cut:
            bad("room_cut_off", "%d клеток пола внутри не достать от двери (например %s): мебель или стена поперёк прохода"
                % (len(cut), list(cut[0])), (cut[0][0], y0, cut[0][1]))
        # The way up (23.11.2026 «Проба», the big store: chests took the first step's place and stood under the rest —
        # nobody went up without a jump): the first step on the floor, a place before it reached from the door, two
        # blocks of air over every step.
        steps = [tuple(int(v) for v in c[:3]) for c in plan.get("stairs") or []]
        for k, c in enumerate(steps):
            code = cells.get(c, "")
            if "stairs" not in code:
                bad("stair_blocked", "ступень %d лестницы в %s — там %s, а не ступень" % (k + 1, c, code or "пусто"), c)
            # Three blocks over every step but the top one: one stepping onto the next is still half over this one, his
            # head a third of a block into the cell three over it (a body ~1.85 on the next step's lower half).
            for dy in ((1, 2, 3) if k + 1 < len(steps) else (1, 2)):
                up = (c[0], c[1] + dy, c[2])
                if up in cells:
                    bad("stair_no_headroom", "над ступенью %d в %s занято (%s в %s): по лестнице не пройти в рост — "
                        "голова упрётся" % (k + 1, c, cells[up], up), up)
                    break
        if len(steps) > 1:
            if steps[0][1] != y0:
                bad("stair_off_floor", "лестница начинается в %s, а пол на %d: первая ступень — на полу" % (steps[0], y0),
                    steps[0])
            before = (2 * steps[0][0] - steps[1][0], 2 * steps[0][2] - steps[1][2])
            if before not in reach:
                bad("stair_unreachable", "перед первой ступенью (%s) не встать от двери: сундук, стена или мебель"
                    % (list(before),), (before[0], y0, before[1]))
        if bed.get("head"):
            near = [(bed[k][0] + dx, bed[k][2] + dz) for k in ("head", "feet") for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            if not any(n in reach for n in near):
                bad("bed_unreachable", "к кровати %s не подойти от двери" % (bed["head"],), bed["head"])
        for (x, y, z), code in cells.items():
            if FACED.match(code) and y == y0:
                v = SIDE_VEC[_suffix(code)]
                # A chest's suffix is its back, the wall it stands against; a basket's faces the room (storeput.sided).
                front = (x + v[0], z + v[2]) if code.startswith("stationarybasket") else (x - v[0], z - v[2])
                if interior(x, z) and front not in reach:
                    bad("furniture_front_blocked", "%s в %s: перед ним (%s) не встать" % (code, (x, y, z), list(front)), (x, y, z))
        for b in plan.get("beams") or []:
            # Check the entire segment, including its 1/4-block thickness. A
            # diagonal can cross the door near one end while its midpoint is safe.
            steps = max(1, int(math.ceil(math.dist(b[:3], b[3:6]) * 16)))
            for j in range(steps + 1):
                p = [b[i] + (b[i+3] - b[i]) * j / steps for i in range(3)]
                if p[1] + .125 <= y0 or p[1] - .125 >= y0 + 2:
                    continue
                touched = [(x, z) for x in (math.floor(p[0] - .124), math.floor(p[0] + .124))
                           for z in (math.floor(p[2] - .124), math.floor(p[2] + .124))]
                if any(q in reach for q in touched):
                    bad("beam_headroom", "балка %s пересекает проход на высоте %.2f над полом" % (b[:6], p[1] - y0))
                    break

    # 4b. Headroom and scale (19.11 «Проба» заказ 367: «огромная высокая крыша, войти — только один блок»: the
    # woodshed's low roof edge stood a block over its open front, its 45° lean-to on a span of 4 rose twice its walls).
    for m in plan.get("masses") or []:
        mb, mk = m.get("box"), m.get("kind")
        if not mb:
            continue
        open_kind = mk in OPEN_KINDS
        xs = range(mb[0], mb[2] + 1) if open_kind else range(mb[0] + 1, mb[2])
        zs = range(mb[1], mb[3] + 1) if open_kind else range(mb[1] + 1, mb[3])
        low = []
        for x in xs:
            for z in zs:
                if not (free(x, y0, z) and solid_at(x, y0 - 1, z)) or free(x, y0 + 1, z):
                    continue
                over = cells.get((x, y0 + 1, z)) or ""
                # (in a closed house only a roof over the floor counts: a stair's underside, a beam are judged elsewhere)
                if open_kind or ROOFING.match(over):
                    low.append(((x, y0 + 1, z), over))
        facts.setdefault("lowHeadroom", 0)
        facts["lowHeadroom"] += len(low)
        if low:
            bad("low_headroom", "%s: %d клеток пола, где над полом только 1 блок воздуха (например %s — там %s): войти и стоять "
                "надо в рост, 2 блока; подними стены (height) или низкий край крыши" % (
                    mk, len(low), list(low[0][0]), low[0][1] or "блок"), low[0][0])
        opening = m.get("door") or m.get("front")
        if open_kind and opening and mk != "stall":      # (a stall's front is its counter: served across it)
            # The open side: somewhere along it one steps in under the roof standing up.
            side = SIDE_VEC.get(SHORT.get(opening, opening))
            if side:
                edge = ([(x, mb[3] if side[2] > 0 else mb[1]) for x in range(mb[0] + 1, mb[2])] if side[2] else
                        [(mb[2] if side[0] > 0 else mb[0], z) for z in range(mb[1] + 1, mb[3])])
                if edge and not any(free(x, y0, z) and free(x, y0 + 1, z) for x, z in edge):
                    bad("no_way_in", "%s: с открытой стороны (%s) не войти в рост — 2 блока воздуха над полом нигде"
                        % (mk, opening), (edge[0][0], y0, edge[0][1]))
        if mk in UTILITY_KINDS:
            roof = [k for k, c in cells.items() if ROOFING.match(c) and mb[0] <= k[0] <= mb[2] and mb[1] <= k[2] <= mb[3]]
            if roof:
                w, d = mb[2] - mb[0] + 1, mb[3] - mb[1] + 1
                rise = max(k[1] for k in roof) - min(k[1] for k in roof) + 1
                top = max(k[1] for k in cells if mb[0] <= k[0] <= mb[2] and mb[1] <= k[2] <= mb[3]) - y0 + 1
                rise_max, top_max = max(3, math.ceil(min(w, d) / 2.0)), max(6, min(w, d) + 2)
                facts.setdefault("roof", {})[m.get("id") or mk] = {"rise": rise, "height": top}
                if rise > rise_max or top > top_max:
                    bad("roof_out_of_scale", "%s %d×%d: крыша поднимается на %d рядов, высота %d блоков — для маленькой "
                        "хозяйственной постройки не больше %d рядов крыши и %d в высоту. Скат в 45° поднимается на свой "
                        "пролёт: у навеса-пристройки (woodshed) делай пролёт ската 2–3 (открытой стороной вдоль длинной), "
                        "шире — двускатную крышу (shelter, ridge вдоль длинной стороны)" % (
                            mk, w, d, rise, top, rise_max, top_max))

    # 5. Light in a home.
    lights = [k for k, c in cells.items() if LIGHT.match(c)]
    facts["lights"] = len(lights)
    if kind in ("hut", "house", "longhouse", "workshop") and not any(interior(k[0], k[2]) for k in lights):
        if (env.get("can") or {}).get("light"):
            bad("no_light", "внутри нет света, а фонарь или факел деревне доступен — поставь у двери или над столом")
        else:
            warnings.append("внутри нет света (фонарей и факелов у деревни нет — повесить потом)")

    # 6. The place: not on another building, zone or road; on its plot, its door to the street; not in water.
    pb = plan.get("box") or ([min(b[0] for b in boxes), 0, min(b[1] for b in boxes), max(b[2] for b in boxes), 0,
                              max(b[3] for b in boxes)] if boxes else None)
    if pb:
        fp = [pb[0], pb[2], pb[3], pb[5]]
        facts["footprint"] = fp
        for o in env.get("obstacles") or []:
            if _box_hit(fp, o["box"], 1):
                bad("overlap_building", "место задевает «%s» %s (нужен зазор хотя бы в блок)" % (o.get("name"), o["box"]))
        late = set()
        for o in env.get("zones") or []:
            if not _box_hit(fp, o["box"], 0):
                continue
            if o.get("dig") or o.get("kind") == "dig":
                # A levelling: a flat site in the making (its ground is given at its level), built on, not kept off.
                if o.get("state") not in (None, "done") and o.get("name") not in late:
                    late.add(o.get("name"))
                    warnings.append("место на раскопке «%s» — её ещё не докопали: стройка после неё" % o.get("name"))
                continue
            bad("overlap_zone", "место в зоне «%s» %s" % (o.get("name"), o["box"]))
        for r in env.get("roads") or []:
            w = float(r.get("width") or 3)
            hit = next(([x, z] for x in range(fp[0], fp[2] + 1) for z in range(fp[1], fp[3] + 1)
                        if (lambda d: d is not None and d < w / 2.0 + 0.5)(_poly_dist((x + 0.5, z + 0.5), r.get("points") or []))),
                       None)
            if hit:
                bad("overlap_road", "место на дороге «%s» у %s" % (r.get("name") or "дорога", hit))
        if surface:
            wet = trees = 0
            for x in range(fp[0], fp[2] + 1):
                for z in range(fp[1], fp[3] + 1):
                    s = surface(x, z)
                    wet += s in ("~", "L")
                    trees += s == "T"
            if wet:
                bad("in_water", "под местом %d клеток воды" % wet)
            if trees:
                warnings.append("на месте %d деревьев — срубить до стройки" % trees)
        if ground:
            hs = [ground(x, z) for x in range(fp[0], fp[2] + 1) for z in range(fp[1], fp[3] + 1)]
            if any(h is None for h in hs):
                bad("no_terrain", "под местом %d клеток земли не снято (снимок местности мода) — рисовать вслепую нельзя"
                    % sum(1 for h in hs if h is None))
            hs = [h for h in hs if h is not None]
            if hs:
                facts["ground"] = {"min": min(hs), "max": max(hs)}
                if max(hs) > y0 - 1:
                    bad("ground_above_floor", "земля под постройкой выше пола на %d — пол на %d" % (max(hs) - y0 + 1, y0))
                if min(hs) < y0 - 4:
                    bad("too_steep", "под постройкой перепад %d: выбери ровнее (фундамент выше 3 блоков)" % (y0 - 1 - min(hs)))
        plot = env.get("plot")
        if plot and plot.get("box"):
            b = plot["box"]
            # The path from the door to the street lies in the ground and goes where the street is — out of the plot
            # when the plot does not touch the street (17.11 «Медная Гавань»: the common house failed «off_plot» on
            # all three rounds for its own path to the square). The building itself stays on its plot.
            core = [c for c in plan.get("cells") or [] if not PATH_CELL.match(str(c[3]).split(":")[-1])]
            cfp = [min(c[0] for c in core), min(c[2] for c in core), max(c[0] for c in core), max(c[2] for c in core)] \
                if core else fp
            if not (b[0] <= cfp[0] and cfp[2] <= b[2] and b[1] <= cfp[1] and cfp[3] <= b[3]):
                bad("off_plot", "постройка %s выходит за свой участок %s %s" % (cfp, plot.get("id"), b))
        streets = [s for s in env.get("streets") or [] if s.get("points")]
        if streets and door.get("at") and kind in HOUSE_KINDS + ("smithy", "stall", "shelter"):
            v = SIDE_VEC.get(door.get("side") or "south")
            p = (door["at"][0] + 0.5, door["at"][2] + 0.5)
            q, dist = min((_nearest_on(p, s["points"]) for s in streets), key=lambda t: t[1])
            if q is not None and dist > 1.5:
                dot = (q[0] - p[0]) * v[0] + (q[1] - p[1]) * v[2]
                facts["street"] = {"dist": round(dist, 1)}
                if dot <= 0:
                    bad("door_away_from_street", "дверь смотрит на %s, а улица в другой стороне (ближайшая точка %s)"
                        % (door.get("side"), [round(q[0]), round(q[1])]))
                if dist > 24:
                    warnings.append("до улицы от двери %.0f блоков" % dist)

    # 7. Materials the village has or can get: what it has, can make with its tools and land; not what it can't yet.
    can = env.get("can")
    make = env.get("make")
    if make is not None:
        seen = {}
        for c in list(cells.values()) + [door.get("code") or ""] + [b[6] for b in plan.get("beams") or []]:
            if c and c not in seen:
                seen[c] = make.status(c)
        cant = {}
        for c, (st, how, key) in seen.items():
            if st == "cant":
                cant.setdefault(key, how)
        facts["materials"] = {k: st for c, (st, how, k) in seen.items()}
        for key, how in list(cant.items())[:6]:
            bad("material_unavailable", "%s: %s — возьми то, что деревня может сейчас, и запиши улучшение на потом в "
                "building.upgrades" % (key, how))
    elif can:
        need = {}
        for c in list(cells.values()) + [door.get("code") or ""] + [b[6] for b in plan.get("beams") or []]:
            for fam, name in materials_of(c):
                need.setdefault(fam, set()).add(name)
        facts["families"] = {k: sorted(v) for k, v in need.items()}
        for fam, label in (("wood", "дерева"), ("rock", "камня"), ("roofing", "кровли")):
            have = set(can.get({"wood": "woods", "rock": "rocks", "roofing": "roofing"}[fam]) or [])
            if not have:
                continue
            miss = sorted(need.get(fam, set()) - have)
            if miss:
                bad("material_unavailable", "%s: %s — у деревни нет и взять негде (есть: %s)"
                    % (label, ", ".join(miss), ", ".join(sorted(have))))
        if need.get("metal") and not can.get("metal"):
            bad("material_unavailable", "фонари — металл, у деревни его нет: факел в держателе или без света")
    return {"ok": not defects, "defects": defects, "warnings": warnings, "facts": facts}


def words(res, limit=8):
    """The defects in a few lines, for the architect's fix round and the resident."""
    out = ["- %s: %s" % (d["code"], d["msg"]) for d in res["defects"][:limit]]
    if len(res["defects"]) > limit:
        out.append("- … и ещё %d" % (len(res["defects"]) - limit))
    return "\n".join(out)
