"""The village architect's answer made into a plan (docs/village-architect.md): masses drawn by architect.design, joined,
set on the ground, with a few whitelisted details — one plan in the format `build plan=` reads (cells, door, bed, beams,
materials). Pure: the ground comes as a function (x, z) -> ground y (the top solid block), or None for flat ground.

The answer's building part:
  {"name": "dom-ivana", "title": "Дом Ивана", "site": {"x": X, "z": Z, "y": Y?}, "facing": "s",
   "masses": [{"id": "main", "kind": "house", "at": [0, 0], "size": [9, 6], "height": 3, "walls": "logs:oak", ...},
              {"id": "wing", "kind": "workshop", "at": [9, 1], "size": [5, 5], "joins": "main", ...}],
   "details": [{"code": "lantern-up", "at": [dx, dy, dz]}, {"code": "roughhewnfence-oak-ew-free", "from": [..], "to": [..]}]}
site is the north-west corner of the first mass at floor level (y: the first air above the ground; left out — the highest
ground under the building and one); a mass's "at" and a detail's "at" are offsets from the site (dy 0 = the floor level).
"""
import math
import os
import re
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import architect  # noqa: E402
import house  # noqa: E402

MASS_KINDS = ("hut", "house", "longhouse", "storehouse", "barn", "workshop", "woodshed", "shelter", "smithy", "kilnshed",
              "stall", "coop")
MASS_KEYS = ("walls", "lower", "upper", "gable", "corners", "frame", "foundation", "floor", "roof", "chimney", "beam_wood",
             "stores", "roof_shape", "ridge", "door", "door_kind", "windows", "porch", "beams", "overhang", "storeys",
             "upper_height", "jetty", "crates", "tiers")
SHED_SPAN = 4               # a lean-to roof over more rows than this is roofed as a gable (the high wall grows a block a row)
ACCENTS = 200               # detail cells at most besides fences and paths (17.11: 40; 23.11.2026 architect v2: the
                            # whole game's finish and decor — sills, shutters, panes, shelves, eaves — by the building's
                            # sense, not a token handful)
OPPOSITE = {"n": "s", "s": "n", "e": "w", "w": "e"}
SIDE_WORDS = {"north": "n", "south": "s", "east": "e", "west": "w", "n": "n", "s": "s", "e": "e", "w": "w"}

# Details the architect may add cell by cell: what a resident can set by hand from an item, with how it stands after a
# restart (benchmark/architecture_3x3/shared/RELOAD_RULES.md; CLAUDE.md «суффикс стороны — стена, на которую опирается»).
#   floor: a solid block under it; hang: a solid block over it; wall: the solid block on the side of its suffix;
#   fence: on the ground or a block (a line of them is joined by the game); path: lies in the ground's place.
DETAILS = [
    (r"^lantern-(small|large)-up$", "floor", "фонарь на полу/столбе"),
    (r"^lantern-(small|large)-down$", "hang", "фонарь под потолком (блок сверху)"),
    (r"^torchholder-aged-(empty|filled)-(north|south|east|west)$", "wall", "держатель факела на стене (суффикс — стена)"),
    (r"^(roughhewnfence-[a-z]+|wattle-sticks)-(ew|ns)-free$", "fence", "изгородь (тёс или плетень)"),
    (r"^(roughhewnfencegate-[a-z]+-(n|w)-closed-free|wattlegate-sticks-(n|w)-closed-left-free)$", "fence", "калитка"),
    (r"^log-placed-[a-z]+-(ud|we|ns)$", "floor", "бревно (столб, скамья, колода)"),
    (r"^plankslab-[a-z]+-down-free$", "floor", "доска-полублок (скамья, ступень)"),
    (r"^table-normal$", "floor", "стол"),
    (r"^barrel$", "floor", "бочка"),
    (r"^chest-(north|south|east|west)$", "floor", "сундук (суффикс — стена за ним, крышка в комнату)"),
    (r"^hay-normal-ud$", "floor", "сноп сена"),
    (r"^(packeddirt|stonepath-free)$", "path", "дорожка (в землю)"),
    (r"^(cobblestone|stonebricks)-[a-z]+$", "floor", "камень (бортик, ступень, колодец)"),
    (r"^planks-[a-z]+-(ud|we|ns)$", "floor", "доски блоком"),
    (r"^debarkedlog-[a-z]+-(ud|we|ns)$", "floor", "окорённое бревно (столб, балка-акцент, обвязка)"),
    (r"^daub-[a-z]+-normal$", "floor", "мазанка (беленая вставка)"),
    (r"^mudbrick-(light|dark)$", "floor", "саман"),
    (r"^firewood$", "floor", "поленница (только в дровянике или под навесом)"),
]


# Codes of other game versions or a slip of the model's: the 1.22 registry has lantern-small-*/lantern-large-* only.
ALIASES = {"lantern-up": "lantern-small-up", "lantern-down": "lantern-small-down"}


class ComposeError(ValueError):
    pass


def detail_kind(code):
    """How a detail stands: floor | hang | wall | fence | path (DETAILS), or by the game's catalog (archcatalog, architect
    v2: any block the resident's build sets) — solid | trim | pane | floor | wall | hang | fence | path; None — not a
    detail (a door, a bed, a carpet on a face, a thing of several cells…: detail_refusal says why)."""
    for rx, kind, _ in DETAILS:
        if re.match(rx, code):
            return kind
    try:
        import archcatalog
        k = archcatalog.cls(code)
    except Exception:      # noqa: BLE001 — no catalog: the old list only
        return None
    return k if k and k != "unsupported" else None


def detail_refusal(code):
    """Why a code is no detail, in words for the model."""
    try:
        import archcatalog
        f = archcatalog.family(code)
    except Exception:      # noqa: BLE001
        f = None
    if f is None:
        return ("«%s» нет среди блоков игры (каталог) — проверь код: порода/цвет/сторона из вариантов семейства" % code)
    return ("«%s» стройка жителя по клеткам не ставит (%s): двери — door/door_kind, кровать — по коду, ковры и "
            "гобелены ложатся на грань блока, горшки — на землю запасом, многоклеточное — руками" % (code, f.get("name_ru") or f.get("code")))


def _free_beams(P, entries, origin):
    """Explicit decorative segments; existing build/beam path performs placement.

    Anchor proximity is a composition guard, not a physics simulation. Existing
    archcheck still checks clearance and resource feasibility after compilation.
    """
    if not isinstance(entries, list) or len(entries) > 32:
        raise ComposeError("building.beams: список не больше 32 балок")
    def point(value):
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise ComposeError("балка: from/to [dx,dy,dz]")
        try:
            p = [float(v) for v in value]
        except (TypeError, ValueError):
            raise ComposeError("балка: координаты должны быть числами")
        if any(not math.isfinite(v) or abs(v) > 64 or abs(v * 16 - round(v * 16)) > 1e-6 for v in p):
            raise ComposeError("балка: конечные координаты кратные 1/16, в пределах 64 блоков от site")
        return [p[i] + origin[i] for i in range(3)]
    def anchored(p):
        q = [math.floor(v) for v in p]
        for x in range(q[0] - 1, q[0] + 2):
            for y in range(q[1] - 1, q[1] + 2):
                for z in range(q[2] - 1, q[2] + 2):
                    if (x, y, z) in P.code and all(max(c - v, v - c - 1, 0) <= .25 for c, v in zip((x, y, z), p)):
                        return True
        return False
    for item in entries:
        if not isinstance(item, dict) or not re.fullmatch(r"supportbeam-[a-z]+", str(item.get("code", ""))):
            raise ComposeError("балка: code supportbeam-<wood>")
        a, b = point(item.get("from")), point(item.get("to"))
        if not .25 <= math.dist(a, b) <= 16:
            raise ComposeError("балка: длина от 0.25 до 16 блоков")
        if not anchored(a) or not anchored(b):
            raise ComposeError("балка: оба конца должны примыкать к конструкции (не дальше 1/4 блока)")
        # The game's beam skill creates a host at the START cell. A segment
        # drawn on a face can look correct yet start inside its solid wall.
        if tuple(math.floor(v) for v in a) in P.code:
            if tuple(math.floor(v) for v in b) not in P.code:
                a, b = b, a
            else:
                raise ComposeError("балка: начальная клетка должна быть свободна; вынеси линию наружу от стены на 1/16 блока")
        P.beam(a, b, item["code"])


def _side(v, default=None):
    if v in (None, ""):
        return default
    s = SIDE_WORDS.get(str(v).strip().lower())
    if not s:
        raise ComposeError("сторона «%s»: n/s/e/w" % v)
    return s


def _args(m, at, seed):
    """An argparse-like namespace for architect.design from a mass of the answer."""
    a = SimpleNamespace(kind=m["kind"], at=list(at), size=tuple(m["size"]), height=m.get("height"), furnishing=None,
                        seed=seed, style="none", name=None, gate=None)
    for k in MASS_KEYS:
        v = m.get(k)
        if v is None and k == "roof_shape":
            v = m.get("roofShape")
        setattr(a, k, None if v in ("", None) else str(v))
    if a.overhang is None:
        a.overhang = "half"
    for k in ("porch",):
        if getattr(a, k) is not None and getattr(a, k) not in ("yes", "no"):
            setattr(a, k, "yes" if str(getattr(a, k)).lower() in ("true", "1", "да") else "no")
    if a.door is not None:
        a.door = _side(a.door)
    # A lean-to roof rises a block a row (architect.shed_roof): over more than 4 rows its high wall stands taller than two
    # storeys under a stepped slope — «жутко не нравится… выглядит слишком нереалистично» (the player, 23.11.2026, the
    # cliff village's pottery 6 deep). Only a small lean-to keeps it; a deeper one is roofed as a gable.
    if a.roof_shape == "shed":
        w, d = m["size"]
        span = (d if a.door in ("n", "s") else w) if a.door else max(w, d)
        if span > SHED_SPAN:
            a.roof_shape = "gable"
    return a


def footprint(m, x0, z0):
    w, d = m["size"]
    return (x0, z0, x0 + w - 1, z0 + d - 1)


def inside(box, x, z):
    return box[0] <= x <= box[2] and box[1] <= z <= box[3]


def shared_side(a, b):
    """The side of box b that lies on box a's edge (b joined to a), with the shared run of cells; None when apart."""
    ax0, az0, ax1, az1 = a
    bx0, bz0, bx1, bz1 = b
    if bz0 == az1 and bx0 <= ax1 and bx1 >= ax0:           # b south of a, its north wall on a's south wall
        return "n", [(x, az1) for x in range(max(ax0, bx0) + 1, min(ax1, bx1))]
    if bz1 == az0 and bx0 <= ax1 and bx1 >= ax0:
        return "s", [(x, az0) for x in range(max(ax0, bx0) + 1, min(ax1, bx1))]
    if bx0 == ax1 and bz0 <= az1 and bz1 >= az0:
        return "w", [(ax1, z) for z in range(max(az0, bz0) + 1, min(az1, bz1))]
    if bx1 == ax0 and bz0 <= az1 and bz1 >= az0:
        return "e", [(ax0, z) for z in range(max(az0, bz0) + 1, min(az1, bz1))]
    return None


def _line(a, b):
    """Cells of a straight run (along x, z or y) from a to b, both included."""
    if sum(1 for i in range(3) if a[i] != b[i]) > 1:
        raise ComposeError("ряд деталей %s→%s: только по прямой (x, z или y)" % (a, b))
    n = max(abs(b[i] - a[i]) for i in range(3))
    return [tuple(a[i] + (0 if n == 0 else round((b[i] - a[i]) * k / n)) for i in range(3)) for k in range(n + 1)]


def _yard(P, yard, gy, y0, info, doors):
    """Cells of a yard's fence, gate and path (added to P); [] when there is no door to face."""
    if not doors:
        raise ComposeError("двор: у дома нет двери — калитку ставить не к чему")
    try:
        margin = max(1, min(6, int(yard.get("margin") or 2)))
    except (TypeError, ValueError):
        raise ComposeError("двор: margin — число от 1 до 6")
    fence = str(yard.get("fence") or "")
    m = re.match(r"^roughhewnfence-([a-z]+)", fence)
    if m:
        piece, gate_ns, gate_we = ("roughhewnfence-%s-ew-free" % m.group(1), "roughhewnfencegate-%s-n-closed-free" % m.group(1),
                                   "roughhewnfencegate-%s-w-closed-free" % m.group(1))
    elif fence.startswith("wattle"):
        piece, gate_ns, gate_we = "wattle-sticks-ew-free", "wattlegate-sticks-n-closed-left-free", "wattlegate-sticks-w-closed-left-free"
    else:
        raise ComposeError("двор: fence — roughhewnfence-<порода> или wattle")
    low = [k for k in P.code if y0 - 1 <= k[1] <= y0 + 2]
    x1, x2 = min(k[0] for k in low) - margin, max(k[0] for k in low) + margin
    z1, z2 = min(k[2] for k in low) - margin, max(k[2] for k in low) + margin
    d = doors[0]
    side = d.get("side") or "south"
    ax, _, az = d["at"]
    gate = {"south": (ax, z2), "north": (ax, z1), "east": (x2, az), "west": (x1, az)}[side]
    ring = [(x, z) for x in range(x1, x2 + 1) for z in (z1, z2)] + [(x, z) for z in range(z1 + 1, z2) for x in (x1, x2)]
    out = []
    for x, z in ring:
        g = gy.get((x, z), y0 - 1) if gy else y0 - 1
        y = g + 1
        code = (gate_ns if side in ("north", "south") else gate_we) if (x, z) == gate else piece
        if P.has(x, y, z):
            continue
        P.put(x, y, z, code)
        out.append([x, y, z, code, "fence"])
    # The path from the cell before the door to the gate (in the ground).
    v = {"south": (0, 1), "north": (0, -1), "east": (1, 0), "west": (-1, 0)}[side]
    x, z = ax + v[0], az + v[1]
    path = str(yard.get("path") or "stonepath-free")
    if path not in ("stonepath-free", "packeddirt"):
        path = "stonepath-free"
    while (x, z) != gate and abs(x - gate[0]) + abs(z - gate[1]) < 12:
        g = gy.get((x, z), y0 - 1) if gy else y0 - 1
        if not P.has(x, g, z) and not P.has(x, g + 1, z):
            P.put(x, g, z, path)
            out.append([x, g, z, path, "path"])
        x, z = x + v[0], z + v[1]
    info["yard"] = {"box": [x1, z1, x2, z2], "gate": list(gate)}
    return out


def compose(spec, ground=None, seed=0):
    """(plan dict, info) for a building answer; raises ComposeError with a plain reason."""
    if spec.get("design") is not None and not isinstance(spec["design"], dict):
        raise ComposeError("building.design: объект с замыслом и выбранными приёмами")
    for unsupported in ("ops", "micro", "chisel", "chisels", "terrain", "cellar", "dormers"):
        if spec.get(unsupported):
            raise ComposeError("%s: обычная стройка жителей пока не исполняет этот приём; выбери поддерживаемые корпуса, детали и балки" % unsupported)
    site = spec.get("site") or {}
    try:
        sx, sz = int(site["x"]), int(site["z"])
    except (KeyError, TypeError, ValueError):
        raise ComposeError("site: нужны x и z северо-западного угла")
    masses = spec.get("masses") or []
    if not masses:
        raise ComposeError("masses: хотя бы один корпус")
    if len(masses) > 4:
        raise ComposeError("masses: не больше четырёх корпусов")
    boxes = []
    for i, m in enumerate(masses):
        if m.get("kind") not in MASS_KINDS:
            raise ComposeError("корпус %s: вид «%s» не из %s" % (m.get("id") or i, m.get("kind"), ", ".join(MASS_KINDS)))
        try:
            w, d = int(m["size"][0]), int(m["size"][1])
            off = m.get("at") or [0, 0]
            ox, oz = int(off[0]), int(off[-1])
        except (KeyError, TypeError, ValueError, IndexError):
            raise ComposeError("корпус %s: size [w,d] и at [dx,dz]" % (m.get("id") or i))
        if not (3 <= w <= 16 and 3 <= d <= 16):
            raise ComposeError("корпус %s: размер от 3×3 до 16×16" % (m.get("id") or i))
        m["size"] = [w, d]
        boxes.append(footprint(m, sx + ox, sz + oz))
    # The floor level: given, or the highest ground under the masses and one (the floor replaces the ground there).
    gy = {}
    if ground:
        for b in boxes:
            for x in range(b[0] - 1, b[2] + 2):
                for z in range(b[1] - 1, b[3] + 2):
                    g = ground(x, z)
                    if g is not None:
                        gy[(x, z)] = g
    inner = [gy[(x, z)] for b in boxes for x in range(b[0], b[2] + 1) for z in range(b[1], b[3] + 1) if (x, z) in gy]
    if site.get("y") not in (None, ""):
        y0 = int(site["y"])
    elif inner:
        y0 = max(inner) + 1
    else:
        raise ComposeError("site.y не дан, а земли под местом не видно")

    P = architect.Plan()
    ids = {}
    info = {"masses": [], "links": [], "notes": [], "y0": y0}
    main = None
    beds, doors, spots, stairs = [], [], [], []
    owner = {}                              # cell -> the mass index that set it
    for i, m in enumerate(masses):
        mid = str(m.get("id") or "m%d" % i)
        ids[mid] = i
        b = boxes[i]
        m = dict(m)
        joins = m.get("joins")
        link = None
        if i > 0:
            # A wing: joined to an earlier mass (given, or the one it touches); its door is the way through to it.
            j = ids.get(str(joins)) if joins not in (None, "") else next(
                (k for k in range(i) if shared_side(boxes[k], b)), None)
            if j is None and joins not in (None, ""):
                raise ComposeError("корпус %s примыкает к «%s», а такого корпуса раньше нет" % (mid, joins))
            sh = shared_side(boxes[j], b) if j is not None else None
            if j is not None and not sh:
                raise ComposeError("корпус %s не примыкает стеной к «%s»: их рамки %s и %s должны делить линию стены"
                                   % (mid, masses[j].get("id") or j, boxes[j], b))
            if sh:
                side, run = sh
                if m["kind"] in ("woodshed",):
                    m["door"] = OPPOSITE[side]          # a lean-to: its back wall on the main wall, open to the outside
                elif m["kind"] in architect.OPEN_KINDS:
                    m["door"] = m.get("door") or OPPOSITE[side]
                elif m.get("link", True) is not False:
                    m["door"] = side                    # the doorway through the shared wall
                    link = (j, side, run)
                if not run:
                    raise ComposeError("корпус %s и «%s» делят слишком короткий кусок стены" % (mid, masses[j].get("id") or j))
        a = _args(m, (b[0], y0, b[1]), (seed + i * 7919) & 0xffff)
        try:
            Pm, pm, _wood = architect.design(a)
        except ValueError as e:
            raise ComposeError("корпус %s: %s" % (mid, e))
        for (x, y, z) in Pm.order:
            code = Pm.code[(x, y, z)]
            if P.has(x, y, z):
                continue                            # an earlier mass's cell stays (the main wall is the shared wall)
            if i > 0 and any(inside(boxes[k], x, z) for k in range(i)) and y >= y0 - 1:
                continue                            # nothing of a wing inside the main mass (its roof, its overhang)
            P.put(x, y, z, code)
            owner[(x, y, z)] = i
        P.beams.extend(bm for bm in Pm.beams)
        P.notes.extend(n for n in Pm.notes if "second door" not in n)
        if link:
            j, side, run = link
            gx, gz = sorted(run)[len(run) // 2]
            door_at = (pm.get("door") or {}).get("at")
            if door_at and (door_at[0], door_at[2]) in run:
                gx, gz = door_at[0], door_at[2]
            for y in (y0, y0 + 1):
                P.drop(gx, y, gz)
            info["links"].append({"from": masses[j].get("id") or j, "to": mid, "at": [gx, y0, gz]})
        elif pm.get("door") and i == 0:
            doors.append(pm["door"])
        elif pm.get("door") and i > 0:
            doors.append(pm["door"])               # a wing standing apart with its own way in: a second door order
        spots += pm.get("storage") or []         # (a woodshed's places for firewood: planstock — stock, not cells)
        stairs += [c for c in pm.get("stair") or [] if P.code.get(tuple(c)) and "stairs" in P.code[tuple(c)]]
        if pm.get("bed") and str(m.get("bed", "")).lower() not in ("none", "no", "false", "0"):
            beds.append(pm["bed"])          # (bed: none — a hall, a workshop: nobody sleeps there)
        info["masses"].append({"id": mid, "kind": m["kind"], "box": list(b), "door": (pm.get("door") or {}).get("side"),
                               "shape": pm.get("shape"), "porch": pm.get("porch"), "front": pm.get("front")})
        if i == 0:
            main = pm

    # The ground lower than the floor under a mass's walls: the foundation (or the corners' material) down to it.
    if gy:
        for i, b in enumerate(boxes):
            m = masses[i]
            mat = house.part(m.get("foundation") or m.get("lower") or m.get("corners") or m.get("walls"))
            fill_code = None
            try:
                fill_code = house.block(mat, "ud") if mat and mat[0] != "code" else None
            except ValueError:
                fill_code = None
            ring = [(x, z) for x in range(b[0], b[2] + 1) for z in (b[1], b[3])] + \
                   [(x, z) for z in range(b[1] + 1, b[3]) for x in (b[0], b[2])]
            low = 0
            for x, z in ring:
                g = gy.get((x, z))
                if g is None or g >= y0 - 1:
                    continue
                if fill_code is None:
                    raise ComposeError("корпус %s: земля ниже пола на %d, а фундамента нет — foundation=…"
                                       % (m.get("id") or i, y0 - 1 - g))
                for y in range(g + 1, y0):
                    if not P.has(x, y, z):
                        P.put(x, y, z, fill_code)
                        low += 1
            if low:
                info["notes"].append("корпус %s: фундамент до земли, %d блоков" % (m.get("id") or i, low))

    # Details, cell by cell or in straight runs. A detail may take a cell the masses drew (`"replace": true`: a pane in a
    # wall, a shelf for a log, a stair for a plank under the eaves) — never a doorway or a step.
    import planstock
    details = []
    keep = {}
    for d in doors:
        a = d.get("at") if isinstance(d, dict) else d
        if isinstance(a, (list, tuple)) and len(a) >= 3:
            keep[(a[0], a[1], a[2])] = keep[(a[0], a[1] + 1, a[2])] = "дверной проём"
    for c in stairs:
        keep[tuple(c[:3])] = "ступень лестницы"
    # (the bed's place: archcheck «bed_blocked» names it — the bed is set by code after the cells)
    for k, dt in enumerate(spec.get("details") or []):
        code = str(dt.get("code") or "")
        code = ALIASES.get(code, code)
        kind = detail_kind(code)
        if not kind:
            raise ComposeError("деталь %d: %s" % (k, detail_refusal(code)))
        take = str(dt.get("replace") or "").lower() in ("1", "true", "yes", "да")
        if dt.get("from") is not None and dt.get("to") is not None:
            pts = _line([int(v) for v in dt["from"]], [int(v) for v in dt["to"]])
        else:
            try:
                pts = [tuple(int(v) for v in dt["at"])]
            except (KeyError, TypeError, ValueError):
                raise ComposeError("деталь %d (%s): at [dx,dy,dz] или from/to" % (k, code))
        if len(pts) > 64:
            raise ComposeError("деталь %d (%s): ряд длиннее 64" % (k, code))
        for (dx, dy, dz) in pts:
            x, y, z = sx + dx, y0 + dy, sz + dz
            if kind == "path":
                g = gy.get((x, z), y0 - 1) if gy else y0 - 1
                y = g
            if P.has(x, y, z):
                if P.code[(x, y, z)] == code:
                    continue
                if kind == "path":
                    continue
                if not take:
                    raise ComposeError("деталь %s в %s: клетка занята (%s) — встать вместо неё: \"replace\": true"
                                       % (code, (dx, dy, dz), P.code[(x, y, z)]))
                if (x, y, z) in keep:
                    raise ComposeError("деталь %s в %s: клетку держит %s — её не заменить" % (code, (dx, dy, dz), keep[(x, y, z)]))
                P.drop(x, y, z)
                details = [d for d in details if tuple(d[:3]) != (x, y, z)]     # (a detail put over another: one counts)
            elif (x, y, z) in keep:
                raise ComposeError("деталь %s в %s: клетку держит %s" % (code, (dx, dy, dz), keep[(x, y, z)]))
            if planstock.is_stock(code):
                spots.append(planstock.spot((x, y, z)))       # (a woodpile: a place for the stock, left free)
                continue
            P.put(x, y, z, code)
            details.append([x, y, z, code, kind])
    # Places for stock the answer names itself: building.storage [{"at": [dx, dy, dz], "what": "firewood", "hint": …}].
    for k, st in enumerate(spec.get("storage") or []):
        try:
            dx, dy, dz = (int(v) for v in st["at"])
        except (KeyError, TypeError, ValueError):
            raise ComposeError("место под запас %d: at [dx,dy,dz]" % k)
        x, y, z = sx + dx, y0 + dy, sz + dz
        if P.has(x, y, z):
            raise ComposeError("место под запас %s: клетка занята (%s) — место под дрова остаётся пустым" % ((dx, dy, dz), P.code[(x, y, z)]))
        spots.append(planstock.spot((x, y, z), str(st.get("what") or "firewood"), st.get("hint"), st.get("cap")))
    # A yard: a fence round the house on the ground (each piece on its own column's ground), a gate before the door, a
    # path from the door to it (17.11 the chief engineer: «a fenced yard or garden per home»).
    yard = spec.get("yard")
    if isinstance(yard, dict):
        details += _yard(P, yard, gy, y0, info, doors)
    info["details"] = details
    accents = [d for d in details if d[4] not in ("fence", "path")]
    if len(accents) > ACCENTS:
        raise ComposeError("акцентов %d — не больше %d клеток (изгороди и дорожки не в счёт)" % (len(accents), ACCENTS))

    if not main:
        raise ComposeError("первый корпус не нарисован")
    _free_beams(P, spec.get("beams", []), [sx, y0, sz])
    plan = {"kind": masses[0]["kind"], "name": spec.get("name") or "arch", "title": spec.get("title") or "",
            "origin": [boxes[0][0], y0, boxes[0][1]],
            "size": [boxes[0][2] - boxes[0][0] + 1, boxes[0][3] - boxes[0][1] + 1],
            # The box of everything (masses, porch, details, yard): what the place must keep clear of the neighbours.
            "box": [min([b[0] for b in boxes] + [k[0] for k in P.code]), y0 - 1, min([b[1] for b in boxes] + [k[2] for k in P.code]),
                    max([b[2] for b in boxes] + [k[0] for k in P.code]), max(c[1] for c in P.code) if P.code else y0,
                    max([b[3] for b in boxes] + [k[2] for k in P.code])],
            "cells": P.cells(), "replace": True, "architect": True}
    # (front, open: the side a door-less main mass — woodshed, shelter, stall — stands open to; archrequirements reads its
    # «door» condition there)
    for k in ("shape", "ridge", "windows", "beamsStyle", "porch", "chimney", "front", "open"):
        if main.get(k) is not None:
            plan[k] = main[k]
    if doors:
        plan["door"] = doors[0]
        if len(doors) > 1:
            plan["doors"] = doors           # (the build sets one; the rest are door orders after it)
            info["notes"].append("ещё %d двер(и) — отдельным приказом после стройки" % (len(doors) - 1))
    if beds:
        plan["bed"] = beds[0]
    if stairs:
        plan["stairs"] = stairs             # (archcheck: the way up — the first step on the floor, room over each)
    if P.beams:
        plan["beams"] = P.beams
        # Segments may extend a little beyond walls. Include their thickness in
        # the occupied envelope so plots/neighbours are checked too.
        for b in P.beams:
            for i in range(3):
                plan["box"][i] = min(plan["box"][i], math.floor(min(b[i], b[i+3]) - .125))
                plan["box"][i+3] = max(plan["box"][i+3], math.ceil(max(b[i], b[i+3]) + .125) - 1)
    # Stock is never a cell of the plan (planstock, 19.11): the masses' places for it, and a detail «firewood» — a place
    # too; a place a later cell took is no place.
    taken = {tuple(c[:3]) for c in plan["cells"]}
    plan["storage"] = [s for s in spots if tuple(s["at"][:3]) not in taken]
    planstock.normalize(plan)
    if not plan["storage"]:
        plan.pop("storage")
    door_code = (plan.get("door") or {}).get("code", "")
    plan["materials"] = house.materials(plan["cells"], door_code, "hay" if plan.get("bed") else "none")
    for d in doors[1:]:
        plan["materials"][d["code"]] = plan["materials"].get(d["code"], 0) + 1
    if P.beams:
        by_wood = {}
        for b in P.beams:
            wood = b[6].split("-", 1)[1]
            amount, segments = by_wood.get(wood, (0, 0))
            by_wood[wood] = (amount + math.ceil(math.dist(b[:3], b[3:6])), segments + 1)
        for wood, (amount, segments) in by_wood.items():
            plan["materials"]["support beams (%s): saw + debarked log = 3; %d beams" % (wood, segments)] = amount
    plan["notes"] = P.notes + info["notes"]
    plan["masses"] = info["masses"]
    plan["links"] = info["links"]
    return plan, info
