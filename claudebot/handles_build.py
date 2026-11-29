"""Ниточки стройки: лавки у костра, полы в постройках, таблички и ход работ по планам.

On 11.10 the carpenter's session drew these by hand for Тихон: a three-seat birch bench south of the village fire (cells,
slab turns, kept clear of moulds, saplings and the new path; attached to project 136 with whenWaiting), the smithy's
cobble floor (26 cells over the gravel, its 9 posts kept; project 251) and a warning sign by the pit (its cell, the
reading spot, the angle, the words, the need it closes, the project it waits for). A small agent cannot draw cells, so
these handles take the decision in a few words, draw the cells from one scan of the place, check them as the mechanisms
do, and write exactly what those read:

  bench    -> plans/<name>.json + <name>-work.json (sitework.py: one exact build stage) and a project on the board
  floor    -> the same for a building's floor (replace over the ground actually seen; posts, walls and things kept)
  notice   -> plans/signwork-<id>.json (signwork.py: material, inspection, the sign, the words read back)
  workplan -> where sitework.py stands on the projects (routine.json -> sitework[pid]); `workplan заново N` writes the
              builder's routine.json sitework-reset {pid: at}: Routine.take_outside drops sitework[pid] once per edit
              and sitework.plan scans every stage again from the first

Attaching a ready plan, priorities and cancelling stay `village project set N workplan=… | prio N p | drop N`.
The carpenter's routine builds and verifies; nothing here moves a bot (scan and find are quick questions to the mod).
Plans go to the village carpenter's folder (he builds them); the board changes through village.py under its lock.

The think tree's checks of the building (the end of this file; thinktree.py looks every half minute, no model)
wake the carpenter's agent at a fork the routine does not settle: build-waits, fire-bare, notice-stuck.
"""
import plandoor
import math
import os
import re
import time
from types import SimpleNamespace

import ctl
import jsonio
from handles import handle, Fail, data, me, read_json, write_json

SIDES = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
SIDE_WORDS = {"n": "n", "north": "n", "север": "n", "с": "n", "s": "s", "south": "s", "юг": "s", "ю": "s",
              "e": "e", "east": "e", "восток": "e", "в": "e", "w": "w", "west": "w", "запад": "w", "з": "w"}
SIDE_RU = {"n": "север", "s": "юг", "e": "восток", "w": "запад"}
TO_SIDE_RU = {"n": "к северу", "s": "к югу", "e": "к востоку", "w": "к западу"}
SIDE_NAME = {"n": "north", "s": "south", "e": "east", "w": "west"}
# A back slab lies in its cell against the seat, on the side toward the fire (11.10: the south bench's backs "north",
# the east one's "west"; checked by native inspect in the private sandbox, bench-physical.json).
BACK_FACE = {"n": "south", "s": "north", "e": "west", "w": "east"}
WOOD_WORDS = {"берёза": "birch", "береза": "birch", "сосна": "pine", "дуб": "oak", "клён": "maple", "клен": "maple",
              "лиственница": "larch", "акация": "acacia", "орех": "walnut", "кипарис": "baldcypress", "секвойя": "redwood",
              "эбен": "ebony", "капок": "kapok", "старое": "aged"}
# What a new block may take the place of (the bench stage's replaceable: grass and snow, never a flower or a sapling).
SOFT = re.compile(r"^(air$|tallgrass-|snowlayer-)")
# Firm ground to sit on; paths (packed earth, stone paths) are walked on and nothing is put on them.
GROUND = re.compile(r"^(soil-|forestfloor|gravel-|sand-|rock-|cobblestone-|planks-|clay|rawclay|peat|mudbrick|stonebricks)")
PATHS = re.compile(r"^(packeddirt|stonepath)")
# What a floor block may replace (the ground under a building); rock wants a pickaxe: kept as it is.
FLOOR_GROUND = re.compile(r"^(soil-|forestfloor|gravel-|sand-|packeddirt|cobblestone-|planks-|stonepath|clay-|rawclay|peat|mudbrick-)")
HEADER = re.compile(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)")
# Buildings a floor goes into (not a fence, a path, a bench row, a cellar in the rock).
FLOOR_KINDS = {"hut", "house", "longhouse", "storehouse", "barn", "workshop", "woodshed", "smithy", "shelter",
               "kilnshed", "stall", "coop"}
KIND_WORDS = {"smithy": "кузня кузница", "storehouse": "склад амбар", "woodshed": "дровяник дрова", "workshop": "мастерская",
              "shelter": "навес", "kilnshed": "навес печи обжиг", "stall": "лавка прилавок рынок", "coop": "курятник",
              "hut": "дом изба хижина", "house": "дом изба", "longhouse": "изба длинный дом", "barn": "амбар хлев сарай",
              "cellar": "погреб", "pen": "огород загон", "benches": "лавки скамьи", "path": "дорожка подход", "floor": "пол"}
BLOCK_RU = [("unseen-body", "там кто-то стоит"), ("sapling", "саженец"), ("toolmold", "глиняная форма"), ("flower", "цветок"),
            ("fruitingbush", "куст"), ("firepit", "кострище"), ("chest", "сундук"), ("log", "бревно"), ("signpost", "указатель"),
            ("sign-", "табличка"), ("plankslab", "лавка"), ("fern", "папоротник"), ("leaves", "листва"), ("storagevessel", "кувшин")]
OPEN = ("idea", "design", "gather", "build")


def ru_block(code):
    return next((ru for pre, ru in BLOCK_RU if str(code).startswith(pre)), str(code))


# ---- plumbing ----

def ask(order, timeout=20):
    """A quick question to the mod (scan, find): (state, text); asked again while the place loads (as macros.found)."""
    import macros
    st, msg = None, ""
    for _ in range(3):
        st, msg = macros.ask(dict(order), timeout)
        if st == "failed" and "not loaded" in (msg or ""):
            time.sleep(3)
            continue
        break
    return st, msg


def look(box):
    """One scan of a box: code(x, y, z) -> its block, "air", "unseen-body" (a bot or a player stands there), or None
    for what the scan did not show (outside it, water, an unknown letter)."""
    import sitework
    if math.prod(box[i + 3] - box[i] + 1 for i in range(3)) > 4096:
        raise Fail("место велико для одного осмотра (больше 4096 блоков)")
    st, msg = ask({"do": "scan", "box": [int(v) for v in box]})
    m = HEADER.search(msg or "")
    if st not in ("ok", "done") or not m:
        raise Fail("осмотр места не вышел: %s" % ((msg or "мир не ответил — сервер выключен?")[:140]))
    try:
        cells = sitework.scan_cells(msg)
    except (ValueError, TypeError):
        raise Fail("осмотр места не прочитан")
    x0, x1, z0, z1 = (int(v) for v in m.groups())
    ys = {int(v) for v in re.findall(r"(?m)^y=(-?\d+)\s*$", msg)}

    def code(x, y, z):
        if not (x0 <= x <= x1 and z0 <= z <= z1 and y in ys):
            return None
        c = cells.get((x, y, z), "air")
        return None if c == "?" else c.removeprefix("game:")
    return code


def village_ctx():
    """The routine's view of the asking bot's village (routine.Ctx); a resident of the base gets «нельзя»."""
    import routine
    c = routine.Ctx(data(), me()["id"], ctl.bots_list())
    if c.vid is None:
        raise Fail("ты живёшь не в деревне: лавки, полы и таблички — для построек деревни")
    return c


def builder_of(c):
    """The village's carpenter (he builds what is drawn here); the asker himself when he is one. The carpenter's routine
    takes up projects and signs from the village's stage 4 on (routine.carpenter)."""
    import routine
    b = c.id if c.kind() == "C" else c.who("C")
    if b is None:
        raise Fail("в деревне нет плотника — строить некому")
    if c.stage() < 4:
        raise Fail("заказы построек и таблички плотник берёт с этапа 4 «%s» (сейчас этап %d)" % (routine.STAGES[4], c.stage()))
    return b


def plans_folder(bot):
    return os.path.join(data(), "claudebots", str(bot), "plans")


def routine_state(bot):
    """A bot's routine.json as last saved (read only: the running routine owns it)."""
    return read_json(os.path.join(data(), "claudebots", str(bot), "brain", "routine.json"), {}) or {}


_boxes = {}


def box_list():
    """The mod's building frames (buildings.json), read again only when the file changed (asked per candidate cell)."""
    path = os.path.join(data(), "claudebots", "buildings.json")
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return []
    if key not in _boxes:
        b = read_json(path, {}) or {}
        rows = b.get("boxes") if isinstance(b, dict) else b
        _boxes.clear()
        _boxes[key] = [r for r in rows or [] if len(r.get("box") or []) == 6]
    return _boxes[key]


def plan_file(name):
    """A building plan by name from the bots' plans (the carpenter who built it keeps it), or None."""
    if not name or not re.fullmatch(r"[A-Za-z0-9_-]+", str(name)):
        return None
    for b in ctl.bots_list() or [{"id": me()["id"]}]:
        plan = read_json(os.path.join(plans_folder(b["id"]), name + ".json"))
        if plan:
            return plan
    return None


def free_name(folder, base):
    name, k = base, 1
    while os.path.exists(os.path.join(folder, name + ".json")) or os.path.exists(os.path.join(folder, name + "-work.json")):
        k += 1
        name = "%s-%d" % (base, k)
    return name


def remove_files(folder, *names):
    for n in names:
        try:
            os.remove(os.path.join(folder, n + ".json"))
        except OSError:
            pass


def flag(kv, key):
    return kv.get(key) in (True, "true", "1", 1, "да")


def text_of(kv, key):
    v = kv.get(key)
    if v is None:
        return None
    return (",".join(str(x) for x in v) if isinstance(v, list) else str(v)).strip().strip("'\"") or None


def prio_of(kv, default=3):
    if kv.get("prio") is None:
        return default
    if not str(kv["prio"]).isdigit() or not 1 <= int(kv["prio"]) <= 5:
        raise Fail("prio — число от 1 (срочно) до 5")
    return int(kv["prio"])


def project_of(c, pid):
    return next((p for p in c.view.get("projects") or [] if p["id"] == pid), None)


def sign_jobs(bot):
    """The sign intents in a bot's plans as signwork reads them (a broken one would stop the carpenter: left out)."""
    import signwork
    folder = plans_folder(bot)
    try:
        files = sorted(f for f in os.listdir(folder) if f.startswith("signwork-") and f.endswith(".json"))
    except OSError:
        return []
    out = []
    for f in files:
        try:
            out.append(signwork.validate(read_json(os.path.join(folder, f))))
        except (ValueError, TypeError, AttributeError):
            continue
    return out


def planned_cells(c):
    """Cells of the place's open work plans (any stage) and of its signs not yet put up: {(x, y, z): (what, project
    id or None)}."""
    import sitework
    out = {}
    for p in c.view.get("projects") or []:
        if not p.get("workplan") or p.get("state") not in OPEN:
            continue
        try:
            work = sitework.load(SimpleNamespace(data=c.data, id=int(p.get("builder") or c.id)), p["workplan"])
        except (ValueError, OSError, TypeError):
            continue
        for st in work["stages"]:
            for cell in st["cells"]:
                out.setdefault(tuple(cell[:3]), ("заказ %d «%s»" % (p["id"], p.get("title")), p["id"]))
    for bot in c.residents():
        done = routine_state(bot).get("signwork") or {}
        for job in sign_jobs(bot):
            if job.get("enabled") is not False and not (done.get(job["id"]) or {}).get("done"):
                out.setdefault(tuple(job["at"]), ("табличка %s" % job["id"], None))
                out.setdefault(tuple(job["stand"]), ("место чтения таблички %s" % job["id"], None))
    return out


def keep_off(c):
    """(x, z) a new thing keeps off, with why: the place's plots and the cells before the buildings' doors."""
    import routine
    out = {}
    for p in c.view.get("plots") or []:
        a = p.get("area") or []
        if len(a) == 4:
            for x in range(min(a[0], a[2]), max(a[0], a[2]) + 1):
                for z in range(min(a[1], a[3]), max(a[1], a[3]) + 1):
                    out.setdefault((x, z), "участок «%s»" % (p.get("purpose") or p.get("id")))
    for (x, z), name in routine.door_yards(c).items():
        out.setdefault((x, z), "вход в «%s»" % name)
    return out


def on_building(x, z):
    """The registered building whose footprint holds x, z, or None."""
    for b in box_list():
        bx = b["box"]
        if bx[0] <= x <= bx[3] and bx[2] <= z <= bx[5]:
            return b
    return None


def progress(c, p):
    """Where sitework.py stands on a project with a work plan, as a short Russian phrase."""
    import sitework
    if p.get("state") == "done":
        return "готово и проверено"
    if p.get("state") == "dropped":
        return "отменено"
    builder = int(p.get("builder") or c.id)
    try:
        work = sitework.load(SimpleNamespace(data=c.data, id=builder), p["workplan"])
    except (ValueError, OSError, TypeError) as e:
        return "план %s не читается: %s" % (p["workplan"], e)
    stages = work["stages"]
    st = (routine_state(builder).get("sitework") or {}).get(str(p["id"]))
    if not st:
        return "не начато (%d эт., %d клеток)" % (len(stages), sum(len(s["cells"]) for s in stages))
    if st.get("name") != p["workplan"]:
        return "начато по другому плану (%s): нужен новый заказ" % st.get("name")
    i = int(st.get("phase") or 0)
    if i >= len(stages):
        return "все этапы проверены, заказ закрывается"
    stage = stages[i]
    head = "этап %d/%d «%s»" % (i + 1, len(stages), stage.get("label") or stage["key"])
    if "remaining" in st:
        left = len(st["remaining"])
        if stage["kind"] == "delegate":
            return "%s: копать %d — ждёт соседа с киркой" % (head, left)
        return "%s: осталось %d из %d%s" % (head, left, len(stage["cells"]), ", работа идёт" if st.get("action") else "")
    return "%s: осмотр перед работой" % head


def queue_hint(c, p):
    """Why a work plan waits (routine.py: one site at a time; a begun building first, unless the plan is more urgent,
    or small, all building, and marked to be done in its pauses)."""
    import sitework
    import village
    builder = int(p.get("builder") or c.id)
    st = routine_state(builder)
    begun = [k for k, r in (st.get("huts") or {}).items() if not r.get("complete")]
    if p.get("state") not in OPEN:
        return ""
    if not begun:
        # projects_work: the open projects by urgency and age, a takedown and the one being got together first.
        cur = str((st.get("hut") or {}).get("for") or "")          # ("p<id>" for a project, as projects_work reads it)
        order = village.projects(c.view)
        order.sort(key=lambda q: (q.get("kind") != "takedown", "p%d" % q["id"] != cur))
        ahead = []
        for q in order:
            if q["id"] == p["id"]:
                break
            if q.get("builder") in (None, builder) or q.get("state") == "idea":
                ahead.append(q.get("title") or q["kind"])
        return "в очереди за «%s» (срочнее: village project prio %d 1)" % ("», «".join(ahead[:2]), p["id"]) if ahead else ""
    if any(not re.fullmatch(r"p\d+", k) for k in begun):
        return "ждёт: плотник достраивает жильё или склад деревни"
    prios = [(project_of(c, int(k[1:])) or {}).get("prio", 3) for k in begun]
    if p.get("prio", 3) < min(prios or [3]):
        return "срочнее начатой стройки — идёт сейчас"
    try:
        work = sitework.load(SimpleNamespace(data=c.data, id=builder), p["workplan"])
        small = all(s["kind"] == "build" for s in work["stages"]) and \
            len({tuple(cell[:3]) for s in work["stages"] for cell in s["cells"]}) <= sitework.BATCH
    except (ValueError, OSError, TypeError):
        small = False
    if p.get("whenWaiting") is True and small:
        return "делается в паузах начатой стройки"
    names = [(project_of(c, int(k[1:])) or {}).get("title") or k for k in begun]
    return "ждёт конца стройки «%s» (срочнее: village project prio %d 1)" % (", ".join(names), p["id"])


def materials_line(cells):
    """What the cells take: the pieces and, by sitework's own recipes, what they are made of."""
    import sitework
    import routine
    count = {}
    for cell in cells:
        k = routine.norm(cell[3])
        count[k] = count.get(k, 0) + 1
    out = []
    for k, n in sorted(count.items()):
        recipe = sitework.recipe_for(k)
        if recipe:
            batches = math.ceil(n / recipe[0])
            raw = ", ".join("%s ×%d" % (r.rstrip("-"), per * batches) for r, per in recipe[1].items())
            out.append("%s ×%d (из %s)" % (k, n, raw))
        else:
            out.append("%s ×%d (попросит на доске)" % (k, n))
    return "; ".join(out)


def reusable(c, kind, builder):
    """An open idea of this kind with no plan and nothing begun of it (the carpenter's own «Лавки у костра»)."""
    st = routine_state(builder)
    for p in c.view.get("projects") or []:
        if p.get("kind") != kind or p.get("state") != "idea" or p.get("workplan"):
            continue
        if "p%d" % p["id"] in (st.get("huts") or {}) or str((st.get("hut") or {}).get("for")) == "p%d" % p["id"]:
            continue
        return p
    return None


def attach(c, builder, kind, title, why, prio, near, size, work_name, small, reuse=None):
    """The project for a drawn plan (an idea of that kind nobody began, else a new one), the plan attached as
    `village project set N workplan=` does it: builder, state build; small ones done in a begun building's pauses."""
    import village
    entry = me()
    if reuse is not None:
        pid = reuse["id"]
    else:
        pid = village.project_add(c.data, c.vid, entry["id"], kind, title, why, prio, near=near, size=size,
                                  who=entry.get("name"))
        p = next((q for q in village.view(village.load(c.data), bot=entry["id"])["projects"] if q["id"] == pid), {})
        if p.get("workplan") and p["workplan"] != work_name:
            raise Fail("заказ «%s» уже есть (%d) со своим планом: другое название — title='…'" % (title, pid))
    err = village.project_set(c.data, pid, entry.get("name"), workplan=work_name, builder=builder, state="build",
                              redo=False, prio=prio, near=near, size=size, whenWaiting=True if small else None,
                              title=title if reuse is not None else None)
    if err:
        raise Fail("доска не приняла: %s" % err)
    return pid


# ---- benches round the village's fire ----

def village_fire(c, near=None):
    """The fire benches go round: the board's campfire (or the one by near=x,z) as the mod finds it, [x, y, z]."""
    spot = near or c.done("campfire")
    if not spot:
        raise Fail("у деревни нет костра: лавки ставят у огня (сначала костёр)")
    _, msg = ask({"do": "find", "what": "firepit", "r": 4 if near else 8, "x": int(spot[0]), "z": int(spot[-1])})
    pits = []
    for line in (msg or "").splitlines():
        m = re.match(r"^\s*(-?\d+) (-?\d+) (-?\d+) (\S+)", line)
        if m and "construct" not in m.group(4):
            pits.append(([int(m.group(1)), int(m.group(2)), int(m.group(3))], m.group(4)))
    if not pits:
        raise Fail("костра у %s,%s не видно: %s" % (int(spot[0]), int(spot[-1]), (msg or "мир не ответил")[:100]))
    exact = [p for p, _ in pits if p[0] == int(spot[0]) and p[2] == int(spot[-1])]
    lit = [p for p, k in pits if "lit" in k]
    return (exact or lit or [pits[0][0]])[0]


def seat_counts(seat, fire):
    """RestSeats.cs: a seat is taken within 3.45 m of the fire (its block, 0.3 up) and at least 1.8 m aside of it."""
    s = (seat[0] + 0.5, seat[1] + 0.5, seat[2] + 0.5)
    f = (fire[0] + 0.5, fire[1] + 0.3, fire[2] + 0.5)
    return math.dist(s, f) <= 3.4 and math.hypot(s[0] - f[0], s[2] - f[2]) >= 1.8


def bench_bad(code, seats, backs, keep, planned, stores):
    """Why these cells will not do for a bench (the first reason), or None."""
    for x, y, z in seats + backs:
        here, under = code(x, y, z), code(x, y - 1, z)
        if here is None or under is None:
            return "не видно %d %d %d" % (x, y, z)
        if not SOFT.match(here):
            return "%s у %d %d %d" % (ru_block(here), x, y, z)
        if PATHS.match(under):
            return "дорожка под %d %d %d" % (x, y, z)
        if not GROUND.match(under):
            return "%s под %d %d %d" % (ru_block(under), x, y, z)
        if (x, z) in keep:
            return keep[(x, z)]
        if (x, y, z) in planned:
            return "там задумано: " + planned[(x, y, z)][0]
    for x, y, z in seats:
        for dy in (1, 2):
            if code(x, y + dy, z) != "air":
                return "над сиденьем %s" % ru_block(code(x, y + dy, z) or "не видно")
    xs = [c[0] for c in seats + backs]
    zs = [c[2] for c in seats + backs]
    box = [min(xs), min(zs), max(xs), max(zs)]
    # As routine.check_design: no store within 2 of the bench, no registered building within 1.
    for s in stores:
        if box[0] - 2 <= s[0] <= box[2] + 2 and box[1] - 2 <= s[-1] <= box[3] + 2:
            return "рядом склад у %d %d" % (s[0], s[-1])
    for b in box_list():
        bx = b["box"]
        if not (box[2] + 1 < bx[0] or bx[3] < box[0] - 1 or box[3] + 1 < bx[2] or bx[5] < box[1] - 1):
            return "рядом постройка «%s»" % (b.get("name") or b.get("plan"))
    return None


def design_bench(code, fire, seats, sides, keep, planned, stores):
    """The first bench that fits: seats 3 (else 2) blocks from the fire on a side, centred on it, a back behind each;
    ({side, y, seats, backs}, None) or (None, {side: the first reason it would not do})."""
    fx, fy, fz = fire
    why = {}
    for d in (3, 2):
        for side in sides:
            vx, vz = SIDES[side]
            px, pz = -vz, vx
            for start in sorted(range(1 - seats, 1), key=lambda s: abs(2 * s + seats - 1)):
                offs = list(range(start, start + seats))
                for y in (fy, fy - 1, fy + 1):
                    sc = [[fx + vx * d + px * o, y, fz + vz * d + pz * o] for o in offs]
                    if not all(seat_counts(s, fire) for s in sc):
                        continue
                    bc = [[s[0] + vx, y, s[2] + vz] for s in sc]
                    bad = bench_bad(code, sc, bc, keep, planned, stores)
                    if bad is None:
                        return {"side": side, "y": y, "seats": sc, "backs": bc}, None
                    why.setdefault(side, bad)
    return None, why


BENCH_HELP = """Лавка у костра деревни: сиденья из плит и спинка за каждым; жители садятся на неё вечером у огня.
  bench                          что с лавками сейчас
  bench [side=n|s|e|w] [seats=1..4] [wood=порода] [title='…'] [why='…'] [prio=1..5] [dry=true]
Место ищу сам по осмотру: 2–3 блока от огня, ровная земля; не на дорожке, саженцах, формах, участках и у дверей.
side — с какой стороны от костра (n север, s юг, e восток, w запад; без него — первая свободная); seats — сколько
мест (по умолчанию 3); wood — дерево (birch, pine, oak…; по умолчанию дерево деревни), на место 2 доски.
dry=true — только показать, где встанет. Строитель сам добудет доски, сделает плиты, поставит и проверит.
Отменить — village project drop N; срочнее — village project prio N 1."""


@handle("bench", "[side=n|s|e|w] [seats=3] [wood=порода] [dry=true]",
        "лавка со спинкой у костра деревни: место по осмотру, плотник строит и проверяет", who=("village",),
        help=BENCH_HELP, aliases=("скамья", "лавочка"))
def h_bench(words, kv):
    c = village_ctx()
    builder = builder_of(c)
    if not words and not kv:
        ps = [p for p in c.view.get("projects") or [] if p.get("kind") == "benches" and p.get("state") != "dropped"]
        if not ps:
            return "лавок у костра нет. Новая: bench [side=n|s|e|w] [seats=3] [wood=порода]"
        return "лавки: " + "; ".join("%d «%s» — %s" % (p["id"], p.get("title"), progress(c, p) if p.get("workplan") else
                                     "готово" if p.get("state") == "done" else "без плана (распорядок положит брёвна)")
                                     for p in ps[-4:])
    if words and len(str(words[0])) > 1 and str(words[0]).lower() in SIDE_WORDS and "side" not in kv:
        kv["side"] = words[0]               # «bench восток» (not «в» of «в центре»)
    sides = ["s", "w", "e", "n"]
    if kv.get("side") is not None:
        if str(kv["side"]).lower() not in SIDE_WORDS:
            raise Fail("side — n, s, e или w (север, юг, восток, запад)")
        sides = [SIDE_WORDS[str(kv["side"]).lower()]]
    seats = kv.get("seats", 3)
    if not str(seats).isdigit() or not 1 <= int(seats) <= 4:
        raise Fail("seats — от 1 до 4")
    seats = int(seats)
    prio = prio_of(kv)
    import house
    wood = str(kv.get("wood") or c.wood()).lower()
    wood = WOOD_WORDS.get(wood, wood)
    if wood not in house.WOODS:
        raise Fail("wood — порода дерева: %s" % ", ".join(house.WOODS))
    near = kv.get("near")
    if isinstance(near, str) and near.lower() in ("center", "центр", "fire", "костёр", "костер", "площадь"):
        near = None
    if near is not None and not (isinstance(near, list) and len(near) in (2, 3)):
        raise Fail("near — x,z другого костра; без него — у костра деревни")
    fire = village_fire(c, near)
    code = look([fire[0] - 5, fire[1] - 2, fire[2] - 5, fire[0] + 5, fire[1] + 3, fire[2] + 5])
    stores = [s["pos"] for s in c.view.get("stores") or [] if s.get("pos")]
    keep, planned = keep_off(c), planned_cells(c)
    found, why = design_bench(code, fire, seats, sides, keep, planned, stores)
    places = "%d %s" % (seats, "место" if seats == 1 else "места")
    if not found:
        fewer = next((k for k in range(seats - 1, 0, -1) if design_bench(code, fire, k, sides, keep, planned, stores)[0]), None)
        raise Fail("лавку на %s у костра поставить негде (%s)%s" % (
            places, "; ".join("%s: %s" % (SIDE_RU[s], w) for s, w in why.items()) or "ни одна сторона не подходит",
            "; на %d — есть: bench seats=%d%s" % (fewer, fewer, " side=" + sides[0] if len(sides) == 1 else "") if fewer else ""))
    s, y = found["side"], found["y"]
    cells = [cc + ["plankslab-%s-down-free" % wood] for cc in found["seats"]] + \
            [cc + ["plankslab-%s-%s-free" % (wood, BACK_FACE[s])] for cc in found["backs"]]
    xs, zs = [cc[0] for cc in cells], [cc[2] for cc in cells]
    mid = found["seats"][len(found["seats"]) // 2]
    vx, vz = SIDES[s]
    where = "%s от костра %d %d %d" % (TO_SIDE_RU[s], fire[0], fire[1], fire[2])
    if flag(kv, "dry"):
        return "черновик: лавка на %s %s (сиденья %s); нужно %s; не заказано" % (
            places, where, " ".join("%d,%d" % (cc[0], cc[2]) for cc in found["seats"]), materials_line(cells))
    title = text_of(kv, "title") or "Лавка у костра — %s" % SIDE_RU[s]
    for p in c.view.get("projects") or []:
        if p.get("title") == title and p.get("state") in OPEN:
            raise Fail("лавка «%s» уже заказана (%d) — другое название: title='…'" % (title, p["id"]))
    folder = plans_folder(builder)
    name = free_name(folder, "bench-%s-%s-%05d" % (wood, s, int(time.time()) % 100000))
    final = {"name": name, "kind": "benches", "origin": [min(xs), y, min(zs)],
             "size": [max(xs) - min(xs) + 1, max(zs) - min(zs) + 1], "gate": [mid[0] - vx, y, mid[2] - vz],
             "cells": cells, "wood": wood, "fire": fire, "side": SIDE_NAME[s],
             "seats": [[cc[0] + 0.5, y + 0.5, cc[2] + 0.5] for cc in found["seats"]],
             "by": me()["id"], "made": "handles_build bench"}
    work = {"version": 1, "name": name + "-work", "resultPlan": name,
            "stages": [{"key": "bench", "kind": "build", "label": "собрать и проверить лавку у костра", "exact": True,
                        "replaceable": r"^(tallgrass|snowlayer)",
                        "scanBox": [min(xs) - 1, y - 1, min(zs) - 1, max(xs) + 1, y + 2, max(zs) + 1], "cells": cells}]}
    write_json(os.path.join(folder, name + ".json"), final)
    write_json(os.path.join(folder, name + "-work.json"), work)
    try:
        import routine
        import sitework
        sitework.load(SimpleNamespace(data=c.data, id=builder), name + "-work")
        bad = routine.check_design(routine.Ctx(c.data, builder, ctl.bots_list()),
                                   SimpleNamespace(st=routine_state(builder)), "bench-" + s, name)
        if bad:
            raise Fail("место не годится: %s" % bad)
        reuse = reusable(c, "benches", builder)
        pid = attach(c, builder, "benches", title if reuse is None or kv.get("title") else None,
                     text_of(kv, "why") or "посидеть у огня вечером (%s)" % places, prio,
                     [fire[0], fire[2]], final["size"], name + "-work", True, reuse)
    except Exception:
        remove_files(folder, name, name + "-work")
        raise
    return "лавка заказана: заказ %d — %s из %s %s; нужно %s. Строитель сам сделает, поставит и проверит" % (
        pid, places, wood, where, materials_line(cells))


# ---- a building's floor ----

def building_of(c, words):
    """A registered building by words: its name, its kind in Russian, plan, box number, «мой дом», «дом Жданы».
    (Not routine.PROJECT_ALIASES: those name what to build — «баня» is drawn as a hut — not what stands.)"""
    text = " ".join(str(w) for w in words).lower().replace("ё", "е")
    tokens = [t for t in re.split(r"[\s,.;:«»\"'_]+", text) if t]
    rows = box_list()
    if not tokens:
        raise Fail("какую постройку? Например: кузня, склад, дом <Имя соседа>, мой дом")
    hits = []
    for b in rows:
        if tokens == [str(b.get("id"))] or b.get("plan") == text:
            return b
        kind = str(b.get("kind") or "")
        hay = " ".join([str(b.get("name") or ""), kind, KIND_WORDS.get(kind, ""), str(b.get("plan") or "")]).lower().replace("ё", "е")
        score = 0
        for t in tokens:
            if t in ("мой", "мою", "моя", "мое", "свой", "свою", "my"):
                score += 2 if str(b.get("owner")) == str(c.id) else -5
            elif len(t) >= 3 and (t[:4] if len(t) > 4 else t) in hay:
                score += 1
        if score > 0:
            hits.append((score, b))
    if not hits:
        raise Fail("постройки «%s» в рамках нет. Есть: %s" % (text, ", ".join(str(b.get("name")) for b in rows[:10])))
    best = max(s for s, _ in hits)
    top = [b for s, b in hits if s == best]
    if len(top) > 1:
        raise Fail("какая именно: %s — скажи точнее или номером" % ", ".join("%s (%s)" % (b.get("name"), b.get("id")) for b in top[:6]))
    return top[0]


def floor_block(c, kv):
    """The floor's block from material= words: (code, Russian name)."""
    import house
    raw = str(kv.get("material") or "cobble").lower().replace("ё", "е")
    kind, _, mat = raw.partition(":")
    if kind in ("cobble", "cobblestone", "булыжник", "камень", "stone"):
        # The rock: the one named, else the village's (its style's rock, its stone parts, what the look round it found);
        # not known — the resident names it (12.11: no claystone of the code's own).
        rock = mat or _village_rock(c)
        if not rock or not re.fullmatch(r"[a-z]+", rock):
            raise Fail("material=cobble:<порода камня> — какой камень есть у деревни (например cobble:andesite); "
                       "что лежит вокруг — survey")
        return "cobblestone-%s" % rock, "булыжник"
    if kind in ("packeddirt", "dirt", "земля", "утоптанная"):
        return "packeddirt", "утоптанная земля"
    if kind in ("planks", "plank", "boards", "доски"):
        wood = WOOD_WORDS.get(mat, mat) or c.wood()
        if wood not in house.WOODS:
            raise Fail("material=planks:<порода>: %s" % ", ".join(house.WOODS))
        return house.block(("planks", wood), "ud"), "доски"
    raise Fail("material — cobble (булыжник), packeddirt (утоптанная земля) или planks (доски)")


def _village_rock(c):
    """The rock of the resident's village (stylework.rock_of: its style, else what the look round it found), or None."""
    import stylework
    import village
    try:
        v = village.village_of(c.board, c.vid) if getattr(c, "vid", None) is not None and getattr(c, "board", None) else None
        return stylework.rock_of((getattr(c, "view", None) or {}).get("style"), v)
    except Exception:      # noqa: BLE001 — no board: not known
        return None


def design_floor(code, plan, target):
    """The floor of a building from its plan and a scan: the ground layer under its footprint, not under its walls,
    posts, door, bed, its plan's own floor or what stands on it. (cells, replaced codes, {why kept: n}, kept cells)."""
    x0, y0, z0 = plan["origin"]
    w, d = plan["size"][0], plan["size"][-1]
    y = y0 - 1
    walls = {(cc[0], cc[2]) for cc in plan.get("cells") or [] if cc[1] == y0}
    own = {(cc[0], cc[2]) for cc in plan.get("cells") or [] if cc[1] == y}
    door = plandoor.plan_door(plan).get("at")
    if isinstance(door, list):
        walls.add((door[0], door[-1]))
    for k in ("head", "feet"):
        v = (plan.get("bed") or {}).get(k)
        if isinstance(v, list):
            walls.add((v[0], v[-1]))
    cells, codes, kept, kept_cells = [], set(), {}, []

    def keep(x, z, why):
        kept[why] = kept.get(why, 0) + 1
        kept_cells.append([x, y, z])
    for x in range(x0, x0 + w):
        for z in range(z0, z0 + d):
            if (x, z) in walls:
                keep(x, z, "стены и столбы")
                continue
            if (x, z) in own:
                keep(x, z, "пол по чертежу")
                continue
            here, above, below = code(x, y, z), code(x, y + 1, z), code(x, y - 1, z)
            if here is None or above is None or here == "unseen-body":
                keep(x, z, "не видно")
                continue
            if above != "unseen-body" and not SOFT.match(above):
                keep(x, z, "на полу " + ru_block(above))
                continue
            if here == target:
                cells.append([x, y, z, target])
            elif SOFT.match(here):
                if below is not None and (GROUND.match(below) or PATHS.match(below)):
                    cells.append([x, y, z, target])
                    if here != "air":
                        codes.add(here)
                else:
                    keep(x, z, "яма")
            elif FLOOR_GROUND.match(here):
                cells.append([x, y, z, target])
                codes.add(here)
            else:
                keep(x, z, "порода или чужое")
    return cells, codes, kept, kept_cells


FLOOR_HELP = """Пол в постройке деревни: земля под ней меняется на настоящие блоки; стены, столбы, дверь, лежанка и вещи на полу остаются.
  floor                          что с полами сейчас
  floor <постройка> [material=cobble|packeddirt|planks[:порода]] [title='…'] [prio=1..5] [dry=true]
Постройка — словами из рамок: кузня, склад, дровяник, дом <Имя соседа>, мой дом (или номер рамки). material: cobble —
булыжник (cobble:<порода>; без породы — камень деревни из её стиля или осмотра округи; 8 камней и глина на 2 блока), packeddirt — утоптанная земля (6 почвы на 6),
planks — доски-блоки (их распорядок попросит на доске). Уровень пола не меняется. dry=true — только показать.
Строитель сам принесёт, выложит и проверит. Отменить — village project drop N; срочнее — village project prio N 1."""


@handle("floor", "<постройка> [material=cobble|packeddirt|planks] [dry=true]",
        "пол в постройке: булыжник, утоптанная земля или доски; плотник кладёт и проверяет", who=("village",),
        help=FLOOR_HELP, aliases=("пол",))
def h_floor(words, kv):
    c = village_ctx()
    builder = builder_of(c)
    if not words and not kv:
        ps = [p for p in c.view.get("projects") or [] if p.get("kind") == "floor" and p.get("state") != "dropped"]
        if not ps:
            return "полов не заказано. Новый: floor <постройка> material=cobble|packeddirt|planks"
        return "полы: " + "; ".join("%d «%s» — %s" % (p["id"], p.get("title"), progress(c, p) if p.get("workplan") else p.get("state"))
                                    for p in ps[-4:])
    if kv.get("building") and not words:
        words = [text_of(kv, "building")]
    box = building_of(c, words)
    kind = str(box.get("kind") or "")
    plan = plan_file(box.get("plan"))
    kind = str((plan or {}).get("kind") or kind)
    if kind not in FLOOR_KINDS:
        raise Fail("«%s» — %s: пол кладут в домах, складах, мастерских и под навесами" % (box.get("name"), kind or "не постройка"))
    if not plan or len(plan.get("origin") or []) != 3 or len(plan.get("size") or []) < 2:
        raise Fail("чертежа постройки «%s» (%s) не нашёл" % (box.get("name"), box.get("plan")))
    target, ru = floor_block(c, kv)
    prio = prio_of(kv)
    x0, y0, z0 = plan["origin"]
    w, d = plan["size"][0], plan["size"][-1]
    y = y0 - 1
    scan_box = [x0 - 1, y - 1, z0 - 1, x0 + w, y + 2, z0 + d]
    code = look(scan_box)
    cells, codes, kept, kept_cells = design_floor(code, plan, target)
    keep_line = ", ".join("%s %d" % kv2 for kv2 in kept.items()) or "ничего"
    if not cells:
        raise Fail("в «%s» класть пол некуда: %s" % (box.get("name"), keep_line))
    todo = [cc for cc in cells if code(cc[0], cc[1], cc[2]) != target]
    if not todo:
        raise Fail("пол в «%s» уже из %s" % (box.get("name"), ru))
    planned = planned_cells(c)
    clash = next((planned[tuple(cc[:3])] for cc in cells if tuple(cc[:3]) in planned), None)
    if clash:
        raise Fail("этот пол уже в работе: %s%s" % (clash[0], " (отменить — village project drop %d)" % clash[1]
                                                     if clash[1] is not None else ""))
    if flag(kv, "dry"):
        return "черновик: пол в «%s» на уровне %d — %d клеток (%s), не трогаю: %s; нужно %s; не заказано" % (
            box.get("name"), y, len(cells), ru, keep_line, materials_line(todo))
    import routine
    door = plandoor.plan_door(plan) or routine.front_door(plan) or {}
    side = door.get("side") if door.get("side") in ("north", "south", "east", "west") else None
    gate = door.get("at") if isinstance(door.get("at"), list) else None
    if not gate:
        # No door drawn: the middle of the side toward the village's centre, a step outside.
        cx, cz = (c.center() or [x0, z0])[0], (c.center() or [x0, z0])[-1]
        mx, mz = x0 + w // 2, z0 + d // 2
        if abs(cx - mx) >= abs(cz - mz):
            side, gate = ("east", [x0 + w, y0, mz]) if cx > mx else ("west", [x0 - 1, y0, mz])
        else:
            side, gate = ("south", [mx, y0, z0 + d]) if cz > mz else ("north", [mx, y0, z0 - 1])
    stage = {"key": "floor", "kind": "build", "label": "настелить пол (%s): %s" % (ru, box.get("name")), "exact": True,
             "scanBox": scan_box, "cells": cells}
    if codes:
        # Only the ground actually seen there may be dug out for it (a chest put down meanwhile stops the work).
        ground = sorted(cc for cc in codes if not SOFT.match(cc))
        soft = "".join("|" + s for s in ("tallgrass-", "snowlayer-") if any(cc.startswith(s) for cc in codes))
        stage.update(replace=True, replaceable="^(?:(?:%s)$%s)" % ("|".join(re.escape(cc) for cc in ground) or "(?!)", soft))
    folder = plans_folder(builder)
    slug = re.sub(r"[^a-z0-9]+", "-", str(box.get("plan") or kind).lower()).strip("-")[:24] or "building"
    name = free_name(folder, "floor-%s-%05d" % (slug, int(time.time()) % 100000))
    final = {"name": name, "kind": "floor", "origin": [x0, y, z0], "size": [w, d], "gate": [gate[0], gate[1], gate[-1]],
             "front": side, "cells": cells, "kept": kept_cells, "building": box.get("name"), "buildingPlan": box.get("plan"),
             "material": target, "by": me()["id"], "made": "handles_build floor"}
    work = {"version": 1, "name": name + "-work", "resultPlan": name, "stages": [stage]}
    title = text_of(kv, "title") or "Пол: %s (%s)" % (box.get("name"), ru)
    for p in c.view.get("projects") or []:
        if p.get("title") == title and p.get("state") in OPEN:
            raise Fail("пол «%s» уже заказан (%d) — другое название: title='…'" % (box.get("name"), p["id"]))
    write_json(os.path.join(folder, name + ".json"), final)
    write_json(os.path.join(folder, name + "-work.json"), work)
    try:
        import sitework
        sitework.load(SimpleNamespace(data=c.data, id=builder), name + "-work")
        pid = attach(c, builder, "floor", title, text_of(kv, "why") or "ровный пол: %s" % ru, prio,
                     [x0 + w // 2, z0 + d // 2], [w, d], name + "-work", len(cells) <= sitework.BATCH)
    except Exception:
        remove_files(folder, name, name + "-work")
        raise
    return "пол заказан: заказ %d «%s» — %d клеток на уровне %d, не трогаю: %s; нужно %s. Строитель сам принесёт, выложит и проверит" % (
        pid, title, len(cells), y, keep_line, materials_line(todo))


# ---- signs (signwork.py) ----

def sign_state(bot, job, st=None):
    """A sign's state in words, from its builder's routine.json (signwork[id])."""
    if job.get("enabled") is False:
        return "отменена"
    st = (st if st is not None else routine_state(bot).get("signwork") or {}).get(job["id"]) or {}
    if st.get("done"):
        return "стоит, надпись прочитана"
    if st.get("problem"):
        return "беда: " + st["problem"]
    if st.get("verified"):
        return "прочитана, закрывается"
    if st.get("action") or st.get("target"):
        return "в работе"
    return "ждёт очереди"


def bot_here(c):
    s = c.state()
    p = (s.get("bot") or {}).get("pos") or s.get("lastPos")
    return [p[0], p[1], p[-1]] if p else None


def spot_of(c, word):
    """Where a sign goes, from a word: {point [x, y|None, z], face [x, z] (the readers' side), ring (from, to), key}."""
    import routine
    w = str(",".join(str(v) for v in word) if isinstance(word, list) else word).strip().lower().replace("ё", "е")
    here = bot_here(c)
    if re.fullmatch(r"-?\d+(\.\d+)?,-?\d+(\.\d+)?(,-?\d+(\.\d+)?)?", w):
        v = [int(math.floor(float(t))) for t in w.split(",")]
        point = [v[0], v[1], v[2]] if len(v) == 3 else [v[0], None, v[1]]
        return {"point": point, "face": [here[0], here[2]] if here else None, "ring": (0, 2), "key": "pt"}
    if w in ("here", "здесь", "тут"):
        if not here:
            raise Fail("тебя нет в мире: скажи место словом")
        p = [int(math.floor(v)) for v in here]
        return {"point": p, "face": [here[0], here[2]], "ring": (1, 3), "key": "here"}
    if w in ("center", "центр", "площадь", "костер", "fire", "village", "деревня"):
        fire = None
        if c.done("campfire"):
            try:
                fire = village_fire(c)
            except Fail:
                fire = None
        cc = c.center() or [0, 0]
        point = fire or [cc[0], None, cc[-1]]
        # By the plaza's edge, read from the fire's side; on the side toward whoever asks. Out of the benches' ring:
        # their seats are 2-3 blocks from the fire, the backs one further.
        return {"point": point, "face": [point[0], point[2]], "toward": [here[0], here[2]] if here else None,
                "ring": (5, 7), "key": "center"}
    m = re.fullmatch(r"(store|склад)\s*(\d*)", w)
    if m:
        stores = [s for s in c.view.get("stores") or [] if s.get("pos")]
        s = next((s for s in stores if s["id"] == int(m.group(2))), None) if m.group(2) else (stores[0] if stores else None)
        if not s:
            raise Fail("такого склада на доске нет")
        p = s["pos"]
        return {"point": list(p), "face": [p[0], p[-1]], "ring": (2, 4), "key": "store%s" % s["id"]}
    m = re.fullmatch(r"p(\d+)|заказ\s*(\d+)", w)
    if m:
        pid = int(m.group(1) or m.group(2))
        p = project_of(c, pid)
        g = (p or {}).get("gate") or (p or {}).get("near") or ([p["at"][0], p["at"][-1]] if (p or {}).get("at") else None)
        if not g:
            raise Fail("у заказа %d нет места на доске" % pid)
        return {"point": [g[0], p["at"][1] if p.get("at") else None, g[-1]], "face": [g[0], g[-1]], "ring": (2, 4),
                "key": "p%d" % pid}
    # A resident's home (its door); «дом»/«home» alone: the asker's own.
    tokens = [t for t in re.split(r"[\s:_]+", w) if t]
    owner = c.id if tokens in (["home"], ["дом"], ["домой"], ["мой", "дом"]) else None
    if owner is None:
        for r in c.residents():
            n = (c.name(r) or "").lower().replace("ё", "е")
            if n and any(len(t) >= 3 and t[:4] == n[:4] for t in tokens):
                owner = r
                break
    if owner is not None:
        door = plandoor.plan_door(routine.hut_plan(c, owner))
        p = door.get("stand") or door.get("at") or c.home(owner)
        if not p:
            raise Fail("у %s нет дома на доске" % c.name(owner))
        return {"point": list(p), "face": [p[0], p[-1]], "ring": (2, 4), "key": "home%d" % owner}
    b = building_of(c, tokens)
    plan = plan_file(b.get("plan"))
    door = (plandoor.plan_door(plan) or (routine.front_door(plan) if plan else {}) or {})
    p = door.get("stand") or door.get("at")
    if not p:
        bx = b["box"]
        p = [(bx[0] + bx[3]) // 2, bx[1], (bx[2] + bx[5]) // 2]
    return {"point": list(p), "face": [p[0], p[-1]], "ring": (2, 4), "key": "b%s" % b.get("id")}


def stand_y(code, x, z, around, ys):
    """The y one can stand at in a column, as signwork inspects it (soft body and head, firm floor): near `around`, or
    the highest in ys when the height is not known."""
    import signwork
    order = [around + k for k in (0, -1, 1, -2, 2)] if around is not None else list(ys)
    for y in order:
        here, below, head = code(x, y, z), code(x, y - 1, z), code(x, y + 1, z)
        if None not in (here, below, head) and signwork.SOFT.search(here) and signwork.SOFT.search(head) \
                and signwork.SUPPORT.search(below):
            return y
    return None


def design_sign(code, spot, keep, planned, ys=()):
    """The sign's cell and its reading spot from a scan: (at, stand), or (None, why)."""
    px, py, pz = spot["point"]
    rmin, rmax = spot["ring"]
    face = spot.get("face") or [px, pz]
    toward = spot.get("toward") or face
    ring = sorted(((x, z) for x in range(px - rmax, px + rmax + 1) for z in range(pz - rmax, pz + rmax + 1)
                   if rmin <= max(abs(x - px), abs(z - pz)) <= rmax),
                  key=lambda q: (max(abs(q[0] - px), abs(q[1] - pz)), round(math.dist(q, toward), 1), q))
    for x, z in ring:
        if (x, z) in keep or on_building(x, z):
            continue
        y = stand_y(code, x, z, py, ys)
        if y is None or (x, y, z) in planned or PATHS.match(code(x, y - 1, z) or ""):
            continue                        # (a sign on a path is in everyone's way)
        best = None
        for sx in range(x - 2, x + 3):
            for sz in range(z - 2, z + 3):
                if (sx, sz) == (x, z) or on_building(sx, sz):
                    continue
                sy = stand_y(code, sx, sz, y, ys)
                if sy is None or abs(sy - y) > 1 or (sx, sy, sz) in planned:
                    continue
                dist = math.dist([x, y, z], [sx, sy, sz])
                if not 1 <= dist <= 3.5:
                    continue
                rank = (round(math.dist([sx, sz], face), 1), abs(dist - 2), sx, sz)
                if best is None or rank < best[0]:
                    best = (rank, [sx, sy, sz])
        if best:
            return [x, y, z], best[1]
    return None, "рядом нет ровной земли не на дорожке, не в постройке, не на участке и не у дверей"


NOTICE_HELP = """Табличка с надписью на ножке (2 доски и палка): плотник сделает, поставит, впишет слова и сам их прочтёт.
  notice                                  таблички сейчас; notice list — все по строке
  notice '<текст>' at=<место> [need=N] [after=N] [dry=true]
  notice cancel <id>                      отменить ещё не поставленную
Место: центр (у костра), склад [N], дом (мой) или имя жителя (у его двери), постройка словом (кузня, склад-дом…),
pN — у заказа N, здесь, x,z. Клетку и место, откуда читать, выбираю по осмотру: не на дорожке, не у дверей, не в
постройке. Новая строка — \\n, до 200 знаков. need=N — нужда доски, которую табличка закроет; after=N — ставить,
когда заказ N готов. dry=true — только показать место."""


@handle("notice", "'<текст>' at=<место> [need=N] [after=N]",
        "табличка с надписью: место словом, плотник ставит и читает надпись", who=("village",),
        help=NOTICE_HELP, aliases=("табличка",))
def h_notice(words, kv):
    import signwork
    c = village_ctx()
    builder = builder_of(c)
    jobs = sign_jobs(builder)
    done = routine_state(builder).get("signwork") or {}
    if (not words and not kv) or words[:1] == ["list"]:
        if not jobs:
            return "табличек нет. Новая: notice '<текст>' at=центр|склад|дом|имя|кузня|x,z"
        if words[:1] == ["list"]:
            return "\n".join("%s «%s» у %s — %s" % (j["id"], j["text"].replace("\n", " / ")[:40],
                                                    " ".join(map(str, j["at"])), sign_state(builder, j, done)) for j in jobs)
        states = [sign_state(builder, j, done) for j in jobs]
        live = [j for j, s in zip(jobs, states) if s not in ("стоит, надпись прочитана", "отменена")]
        return "таблички: стоят %d, в работе %d%s (все: notice list)" % (
            states.count("стоит, надпись прочитана"), len(live),
            ": " + "; ".join("%s — %s" % (j["id"], sign_state(builder, j, done)) for j in live[:3]) if live else "")
    if str(words[0]).lower() in ("cancel", "отмена", "отменить") if words else False:
        if len(words) < 2:
            raise Fail("notice cancel <id> (id — из notice list)")
        sid = str(words[1]).lower()
        path = os.path.join(plans_folder(builder), "signwork-%s.json" % sid)
        job = read_json(path) if re.fullmatch(r"[a-z0-9-]{1,48}", sid) else None
        if not job:
            raise Fail("нет таблички %s (notice list)" % sid)
        if (done.get(sid) or {}).get("done"):
            raise Fail("табличка %s уже стоит: снять её — работа руками" % sid)
        job["enabled"] = False
        signwork.validate(job)
        write_json(path, job)
        return "табличка %s отменена" % sid
    text = " ".join(str(w) for w in words).strip().strip("'\"").replace("\\n", "\n").strip()
    if not text:
        raise Fail("какие слова? notice '<текст>' at=<место>")
    if len(text) > 200:
        raise Fail("надпись длинна для таблички: до 200 знаков (сейчас %d)" % len(text))
    if kv.get("at") is None:
        raise Fail("где? at=центр | склад | дом | имя жителя | кузня | pN | здесь | x,z")
    job = {"version": 1, "text": text}
    if kv.get("need") is not None:
        need = kv["need"]
        if not str(need).isdigit() or not any(n.get("id") == int(need) and not n.get("done") for n in c.view.get("needs") or []):
            raise Fail("нужды %s на доске нет или она закрыта" % need)
        job["need"] = int(need)
    if kv.get("after") is not None:
        if not str(kv["after"]).isdigit() or not project_of(c, int(kv["after"])):
            raise Fail("заказа %s на доске нет" % kv["after"])
        job["afterProject"] = int(kv["after"])
    for j in jobs:
        if j.get("enabled") is not False and j["text"] == text and not (done.get(j["id"]) or {}).get("done"):
            raise Fail("такая табличка уже заказана: %s (%s)" % (j["id"], sign_state(builder, j, done)))
    spot = spot_of(c, kv["at"])
    px, py, pz = spot["point"]
    r = spot["ring"][1] + 2
    ys = ()
    if py is None:
        # The height is not known (x,z): a tall scan, the ground found column by column from the top.
        here = bot_here(c)
        guess = int(here[1]) if here and math.dist([here[0], here[2]], [px, pz]) < 96 else 118
        code = look([px - r, guess - 12, pz - r, px + r, guess + 12, pz + r])
        ys = range(guess + 11, guess - 12, -1)
    else:
        code = look([px - r, py - 3, pz - r, px + r, py + 3, pz + r])
    at, stand = design_sign(code, spot, keep_off(c), planned_cells(c), ys)
    if at is None:
        raise Fail("табличку у «%s» поставить некуда: %s" % (kv["at"], stand))
    folder = plans_folder(builder)
    sid = "%s-%05d" % (spot["key"], int(time.time()) % 100000)
    k = 1
    while os.path.exists(os.path.join(folder, "signwork-%s.json" % sid)):
        k += 1
        sid = "%s-%05d-%d" % (spot["key"], int(time.time()) % 100000, k)
    angle = int(round(math.degrees(math.atan2(stand[0] - at[0], stand[2] - at[2])) / 45.0)) * 45
    job.update(id=sid, at=at, stand=stand, angle=angle, by=me()["id"], place=str(kv["at"]))
    signwork.validate(job)
    where = "%d %d %d (читать с %d %d %d)" % (at[0], at[1], at[2], stand[0], stand[1], stand[2])
    if flag(kv, "dry"):
        return "черновик: табличка «%s» у %s; не заказано" % (text.replace("\n", " / ")[:60], where)
    write_json(os.path.join(folder, "signwork-%s.json" % sid), job)
    return "табличка заказана: %s у %s; плотник сделает (2 доски и палка), поставит и прочтёт%s" % (
        sid, where, "; после заказа %d" % job["afterProject"] if job.get("afterProject") else "")


# ---- where the work plans stand ----

WORKPLAN_HELP = """Ход работ по планам (sitework): лавки, полы, подготовка мест — что делается, что ждёт и почему.
  workplan              коротко по открытым заказам с планом
  workplan N            этапы заказа N: что сделано, что осталось, чего ждёт
  workplan list         планы в моей папке, не привязанные ни к одному заказу
  workplan заново N     проверить заказ N снова с первого этапа: распорядок заново осмотрит каждый этап в мире
                        (сделанное засчитается само, а то, что разрыли или убрали, сделает снова)
Привязать план — village project set N workplan=<имя>; срочнее — village project prio N 1; делать в паузах большой
стройки — village project set N whenWaiting=true; отменить — village project drop N."""
AGAIN_WORDS = ("заново", "снова", "сначала", "again", "redo", "recheck", "перепроверить", "проверить")


def _save_routine(path, obj):
    """routine.json written atomically through a temporary file of its own (the panel's Routine.save uses
    routine.json.tmp: two writers of one temporary file could tear it)."""
    try:
        jsonio.write(path, obj, indent=1, retries=39)
    except PermissionError:                 # the panel is reading it right now (Windows)
        raise Fail("файл распорядка занят панелью — попробуй ещё раз")


def _workplan_again(c, words):
    """`workplan заново N`: the builder's routine checks the work plan from its first stage again — routine.json
    sitework-reset {pid: at} (Routine.take_outside drops sitework[pid] once per edit); the file's own progress is dropped
    too, for a panel that is not running."""
    import sitework
    num = next((int(n) for n in (str(w).lower().lstrip("p") for w in words) if n.isdigit()), None)
    if num is None:
        raise Fail("какой заказ? workplan заново N (номер — workplan)")
    p = project_of(c, num)
    if not p or not p.get("workplan"):
        raise Fail("у заказа %s нет плана работ" % num)
    if p.get("state") not in OPEN:
        raise Fail("заказ %d уже %s — проверять нечего (переделать — village project redo %d)" % (
            num, "готов" if p.get("state") == "done" else p.get("state"), num))
    builder = int(p.get("builder") or c.id)
    try:
        work = sitework.load(SimpleNamespace(data=c.data, id=builder), p["workplan"])
    except (ValueError, OSError, TypeError) as e:
        raise Fail("план %s не читается: %s" % (p["workplan"], e))
    path = os.path.join(data(), "claudebots", str(builder), "brain", "routine.json")
    st = read_json(path, {}) or {}
    job = st.get("job") or {}
    if str(job.get("key") or "").startswith("site-%d-" % num) and time.time() - float(job.get("at") or 0) < 1800:
        raise Fail("по этому плану сейчас идёт работа («%s») — подожди её конца" % job.get("label"))
    was = (st.get("sitework") or {}).get(str(num)) or {}
    phase = int(was.get("phase") or 0) if was.get("name") == p["workplan"] else 0
    (st.get("sitework") or {}).pop(str(num), None)
    st.setdefault("sitework-reset", {})[str(num)] = time.time_ns()
    _save_routine(path, st)
    return "заказ %d «%s»: работы проверят заново с этапа 1 из %d (был этап %d) — распорядок %s осмотрит каждый этап" % (
        num, p.get("title"), len(work["stages"]), min(phase, len(work["stages"]) - 1) + 1, c.name(builder))


@handle("workplan", "[N | list | заново N]", "как идут работы по планам: этап, сколько осталось, чего ждёт; заново N — проверить снова",
        who="all", help=WORKPLAN_HELP, aliases=("работы",))
def h_workplan(words, kv):
    import sitework
    c = village_ctx()
    if any(str(w).lower() in AGAIN_WORDS for w in words):
        return _workplan_again(c, [w for w in words if str(w).lower() not in AGAIN_WORDS])
    ps = [p for p in c.view.get("projects") or [] if p.get("workplan") and p.get("state") in OPEN
          and int(p.get("builder") or c.id) == c.id]
    if not words:
        if not ps:
            return "открытых работ по планам нет (лавка — bench, пол — floor; готовый план — village project set N workplan=…)"
        out = []
        for p in sorted(ps, key=lambda q: (q.get("prio", 3), q.get("t", 0)))[:4]:
            hint = queue_hint(c, p)
            out.append("%d «%s»: %s%s" % (p["id"], p.get("title"), progress(c, p), "; " + hint if hint else ""))
        return "\n".join(out)
    if words[0] == "list":
        attached = {str(p.get("workplan")) for p in c.view.get("projects") or []}     # (a finished one's too: used)
        try:
            files = sorted(f[:-5] for f in os.listdir(plans_folder(c.id)) if f.endswith(".json"))
        except OSError:
            files = []
        out = []
        for name in files:
            if name in attached or name.startswith("signwork-"):
                continue
            try:
                work = sitework.load(SimpleNamespace(data=c.data, id=c.id), name)
            except (ValueError, OSError, TypeError, KeyError):
                continue
            out.append("%s (%d эт., %d клеток)" % (name, len(work["stages"]), sum(len(s["cells"]) for s in work["stages"])))
        return ("свободные планы: " + "; ".join(out[-8:]) + "; привязать — village project set N workplan=<имя>") if out \
            else "свободных планов нет"
    if not str(words[0]).isdigit():
        raise Fail("workplan [N | list]")
    p = project_of(c, int(words[0]))
    if not p or not p.get("workplan"):
        raise Fail("у заказа %s нет плана работ" % words[0])
    builder = int(p.get("builder") or c.id)
    try:
        work = sitework.load(SimpleNamespace(data=c.data, id=builder), p["workplan"])
    except (ValueError, OSError, TypeError) as e:
        raise Fail("план %s не читается: %s" % (p["workplan"], e))
    st = (routine_state(builder).get("sitework") or {}).get(str(p["id"])) or {}
    phase = int(st.get("phase") or 0) if st.get("name") == p["workplan"] else -1
    parts = []
    for i, s in enumerate(work["stages"]):
        mark = " ✓" if p.get("state") == "done" or i < phase else (" ← сейчас" if i == phase else "")
        left = " (осталось %d)" % len(st["remaining"]) if i == phase and "remaining" in st else ""
        what = {"dig": "копать", "delegate": "копать соседу с киркой", "build": "класть"}[s["kind"]]
        parts.append("%d) %s «%s» %d%s%s" % (i + 1, what, s.get("label") or s["key"], len(s["cells"]), left, mark))
    hint = queue_hint(c, p)
    return "%d «%s» (%s, срочность %s): %s%s" % (p["id"], p.get("title"), p.get("state"), p.get("prio", 3),
                                                 "; ".join(parts), "; " + hint if hint else "")


# ---- the think tree's checks of the building (thinktree.py: looked at every half minute, no model) ----
#
#   build-waits   a building material the carpenter asked for on the board two hours ago and nobody gave: who has it,
#                 who makes it, what the stores keep, another wood or material for a bench or a floor drawn here, the
#                 project off;
#   fire-bare     the village's fire with nothing to sit on (the routine's idea of logs lying round it gives no seats:
#                 RestSeats takes plank slabs): a bench with a back, or not, is the model's choice;
#   notice-stuck  a sign that will never go up (it waits for a project that was dropped) or whose problem the routine
#                 told of two hours ago is still there: cancel it, put it up elsewhere, clear the place.
# Not here: a building finished — the routine itself asks the agent to tell of it (hut_built, sitework.complete) and the
# steward's supper turns into a housewarming by itself (routine.feast_reason); the smithy the crafter's bills wait for —
# handles_craft's smith-blocked. Checks only read files (the board, states, the census, plans, routine.json).

try:
    from thinktree import Finding, check
except ImportError:         # a checkout without the think tree: the handles still work
    Finding = None

    def check(*_args, **_kv):
        return lambda func: func

BUILDERS = ("line:C",)     # alerts for whoever is at building now (worklines.py); anyone may build
BUILD_WAIT = 2 * 3600       # a building material asked for this long ago and still not given
SIGN_WAIT = 2 * 3600        # a sign's problem still there this long after the routine told the agent of it
BUILD_ITEMS = re.compile(r"^(dig:|plank|log-|firewood|stick|cobblestone-|stone-|soil-|packeddirt|hay-|drygrass|shingle-|"
                         r"slantedroofing|clay|door-|sign-|ladder|wattle|resin|supportbeam|cattailtops|daubraw|sand-|mudbrick)")
# Who makes what a building takes — the lines of work (worklines.py) whose neighbours to ask first when nobody carries
# it (anyone may make anything: no roles since 28.11).
MAKERS = [("dig:", ("M", "N")), ("plank", ("W",)), ("log-", ("W",)), ("firewood", ("W",)),
          ("stick", ("W",)), ("resin", ("W",)), ("shingle-", ("M",)),
          ("clay", ("M",)), ("cobblestone-", ("M", "N")), ("stone-", ("M", "N")),
          ("hay-", ("S",)), ("drygrass", ("S",)), ("cattailtops", ("S",))]


def _rstate(base, bot):
    """A bot's routine.json in a given data folder (read only)."""
    return ctl.read_json(os.path.join(base, "claudebots", str(bot), "brain", "routine.json")) or {}


def _is(item, code):
    """A want's item (a code or its beginning: plank-birch, stone-, clay) and a thing's code."""
    item, code = str(item), str(code)
    return code == item or code.startswith(item if item.endswith("-") else item + "-")


def _bag_of(view, bid):
    """{code: n} of a bot's bag, packs and hands, from its state."""
    from carried import hand_stack
    b = view.state(bid).get("bot") or {}
    out = {}
    for i in (b.get("bag") or []) + (b.get("packs") or []):
        if isinstance(i, dict) and i.get("code"):
            out[i["code"]] = out.get(i["code"], 0) + int(i.get("n", 1))
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out[v["code"]] = out.get(v["code"], 0) + int(v.get("n", 1))
    return out


def _census(view):
    """{code: n} the stores of the bot's village keep, by the mod's census (claudebots/stores.json)."""
    import stocks                   # (through stocks: inside words it is what the resident knows — storeknow.py)
    census = stocks.census(view.data) or {}
    key = "village-%s" % (view.village or {}).get("id")
    out = {}
    for a in census.get("areas") or []:
        if a.get("key") == key:
            for s in a.get("stores") or []:
                for code, n in (s.get("items") or {}).items():
                    out[code] = out.get(code, 0) + int(n or 0)
    return out


def _neighbours(view):
    """{bot id: member} of the other residents of the bot's village."""
    vid = (view.village or {}).get("id")
    return {int(k): m for k, m in (view.board.get("members") or {}).items()      # (bots: players' keys are "p:Name")
            if str(k).isdigit() and vid is not None and m.get("village") == vid and int(k) != view.bot}


def _work(view, p):
    """A project's work plan (sitework.load from this builder's plans), or None."""
    import sitework
    try:
        return sitework.load(SimpleNamespace(data=view.data, id=view.bot), p["workplan"])
    except (ValueError, OSError, TypeError, KeyError):
        return None


def _takes(view, p):
    """What a project of this builder takes: its work plan's cells and their makings, or the plan of the building begun
    for it with the makings of its pieces (clay roofing -> shingles, a solid door -> planks)."""
    import routine
    import sitework
    out = set()
    if p.get("workplan"):
        for st in (_work(view, p) or {}).get("stages") or []:
            for cell in st["cells"] if st["kind"] == "build" else []:
                code = routine.norm(cell[3])
                out.add(code)
                out |= set((sitework.recipe_for(code) or (0, {}))[1])
        return out
    rec = (_rstate(view.data, view.bot).get("huts") or {}).get("p%d" % p["id"]) or {}
    if rec.get("complete") or not rec.get("plan"):
        return out
    plan = ctl.read_json(os.path.join(view.data, "claudebots", str(view.bot), "plans", "%s.json" % rec["plan"])) or {}
    pending = list(routine.plan_need(plan))
    while pending:
        code = pending.pop()
        if code in out:
            continue
        out.add(code)
        pending.extend(routine.makings_of(code, 1))
    return out


def _project_for(view, item):
    """The open project of this builder the wanted thing is for: a delegated dig of its work plan, a cell of it or a
    making of one."""
    for p in (view.village or {}).get("projects") or []:
        if p.get("state") not in OPEN or str(p.get("builder")) != str(view.bot):
            continue
        if item.startswith("dig:"):
            if p.get("workplan") and item[4:].startswith(str(p["workplan"])):
                return p
            continue
        if any(_is(item, code) or _is(code, item) for code in _takes(view, p)):
            return p
    return None


def _boards_woods(view, but):
    """[(wood, boards)] the village's residents carry or its stores keep, most first: woods a bench takes (not `but`)."""
    import house
    count = {}
    for bag in [_bag_of(view, view.bot), _census(view)]:      # (23.11: the neighbours' bags are not seen)
        for code, n in bag.items():
            m = re.fullmatch(r"plank-([a-z]+)", code)
            if m and m.group(1) != but and m.group(1) in house.WOODS:
                count[m.group(1)] = count.get(m.group(1), 0) + n
    return sorted(count.items(), key=lambda kv: -kv[1])


def _village_wood(view):
    """The village's wood: its style's wooden walls, else the one its elder or builder chose (village.json «wood»), else
    None (12.11: no pine of the code's own — the resident chooses)."""
    import stylework
    v = view.village or {}
    if stylework.routine_srub(v.get("style")) and not v.get("wood"):
        return None                 # (the old «Срубы» of pine the routine wrote itself: nobody's choice)
    walls = (v.get("style") or {}).get("walls")
    if isinstance(walls, dict) and walls.get("kind") in ("logs", "planks", "debarked") and walls.get("material"):
        return walls["material"]
    if isinstance(walls, str) and ":" in walls and walls.split(":", 1)[0] in ("logs", "planks", "debarked"):
        return walls.split(":", 1)[1] or v.get("wood") or None
    return v.get("wood") or None


@check("build-waits", "Стройка ждёт материал", who=BUILDERS, cooldown=120, prio=4)
def c_build_waits(view):
    """A building material the carpenter asked for on the board two hours ago that nobody gave (the neighbours'
    routines give only what they have spare, the routine itself only waits): whom to ask, another wood or material for
    a bench or a floor drawn here, or the project off — the model's choice."""
    v = view.village
    if not v:
        return None
    now = time.time()
    old = [w for w in v.get("wants") or [] if str(w.get("for")) == str(view.bot) and w.get("at")
           and BUILD_ITEMS.match(str(w.get("item") or "")) and now - float(w["at"]) > BUILD_WAIT]
    if not old:
        return None
    w = min(old, key=lambda w: float(w["at"]))
    item, n = str(w["item"]), int(w.get("n") or 1)
    near = _neighbours(view)
    holders = sorted(((sum(c for code, c in _bag_of(view, bid).items() if _is(item, code)), bid) for bid in near), reverse=True)
    holders = [(c, bid) for c, bid in holders if c > 0]       # (the body's: only whether asking may help)
    import worklines
    makers = [bid for bid, m in sorted(near.items())
              if any(item.startswith(pre) and worklines.line_of(getattr(view, "data", None), bid, member=m) in lines
                     for pre, lines in MAKERS)]
    stored = 0 if item.startswith("dig:") else sum(c for code, c in _census(view).items() if _is(item, code))
    p = _project_for(view, item)
    text = "просьба #%s «%s»%s висит %d ч, никто не дал%s%s%s." % (
        w.get("id"), "копать %s" % item[4:] if item.startswith("dig:") else "%s ×%d" % (item, n),
        " (%s)" % w["why"] if w.get("why") else "", (now - float(w["at"])) // 3600,
        "; это для заказа %d «%s»" % (p["id"], p.get("title")) if p else "",
        # (23.11: whose bag holds it is not seen — who makes it is the village's knowledge; ask in chat)
        "; делают: " + ", ".join(view.entry(bid).get("name") for bid in makers[:2]) if makers else "",
        "; на складах деревни: %d" % stored if stored else "")
    options = []
    whom = makers[0] if makers else None
    if whom is not None:
        options.append("попросить сделать: tell player=%s '…'" % view.entry(whom).get("name"))
    if holders:
        options.append("спросить соседей вслух: say to=near 'у кого есть %s?'" % item.rstrip("-"))
    if stored:
        options.append("взять со склада: restock %s n=%d" % (item.rstrip("-"), n))
    if p is not None:
        work = _work(view, p) if p.get("workplan") else None
        final = ctl.read_json(os.path.join(view.data, "claudebots", str(view.bot), "plans", "%s.json" % work["resultPlan"])) \
            if work else None
        if p.get("kind") == "benches" and item.startswith("plank"):
            m = re.search(r"plank(?:slab)?-([a-z]+)", item)
            wood = m.group(1) if m else None
            woods = _boards_woods(view, wood)
            alt, boards = woods[0] if woods else (_village_wood(view) if _village_wood(view) != wood else None, 0)
            if alt:
                options.append("лавка из другого дерева%s: village project drop %d, потом bench wood=%s" % (
                    " (досок plank-%s в деревне: %d)" % (alt, boards) if boards else "", p["id"], alt))
        elif p.get("kind") == "floor" and (final or {}).get("building"):
            alt = "packeddirt" if re.match(r"^(stone-|clay|cobblestone-)", item) else "cobble"
            options.append("пол из другого: village project drop %d, потом floor %s material=%s" % (p["id"], final["building"], alt))
        elif re.match(r"^(shingle-|slantedroofing)", item):
            import handles
            if handles.find("pottery"):
                options.append("заказать черепицу гончару: pottery черепица %d для=%s" % (n, view.name))
            if p.get("kind") not in ("smithy", "kilnshed"):
                options.append("солома вместо черепицы: village project set %d roof=thatch" % p["id"])
        if p.get("kind") in ("benches", "floor"):
            options.append("снять заказ: village project drop %d" % p["id"])
    return Finding(text, key="%s:%s" % (w.get("id"), w.get("at")), options=options[:5])


def _bench_frames(view, fire):
    """The mod's frames of benches by the fire (kind benches, BenchSeatsNear looks 4 blocks round it)."""
    b = ctl.read_json(os.path.join(view.data, "claudebots", "buildings.json")) or {}
    rows = b.get("boxes") if isinstance(b, dict) else b
    return [r for r in rows or [] if r.get("kind") == "benches" and len(r.get("box") or []) == 6
            and r["box"][0] - 4 <= fire[0] <= r["box"][3] + 4 and r["box"][2] - 4 <= fire[-1] <= r["box"][5] + 4]


@check("fire-bare", "У костра не на чем сидеть", who=BUILDERS, cooldown=720, prio=3)
def c_fire_bare(view):
    """The village's fire with nothing to sit on: no bench drawn (a work plan) or standing (a frame of benches by the
    fire); only the routine's idea of logs lying round it (no seats: RestSeats takes plank slabs) or nothing at all.
    Whether a bench goes there, where and of what wood is the model's choice."""
    v = view.village
    if not v or int(v.get("stage") or 0) < 4:
        return None
    fire = (v.get("done") or {}).get("campfire")
    if not fire:
        return None
    benches = [p for p in v.get("projects") or [] if p.get("kind") == "benches" and p.get("state") != "dropped"]
    if any(p.get("workplan") for p in benches) or _bench_frames(view, fire):
        return None
    if any(p.get("state") in ("design", "gather", "build") for p in benches):
        return None                 # the routine has begun its own logs: not now
    idea = next((p for p in benches if p.get("state") == "idea"), None)
    logs = next((p for p in benches if p.get("state") == "done"), None)
    where = "%d %d" % (fire[0], fire[-1])
    if idea:
        text = "распорядок задумал «%s» (заказ %d) — брёвна лёжа вокруг костра %s: на них не сидят, жители сидят на земле." % (
            idea.get("title"), idea["id"], where)
    elif logs:
        text = "у костра %s лежат брёвна («%s»), но сидеть на них нельзя — жители сидят на земле." % (where, logs.get("title"))
    else:
        text = "у костра деревни %s не на чем сидеть: ни лавки, ни заказа на неё." % where
    return Finding(text, key="%s:%s" % (where, idea["id"] if idea else "logs" if logs else "none"),
                   # (12.11: tools, not one ready design — how many seats, which side, of what wood, or something else)
                   options=["лавка со спинкой: bench [side=n|s|e|w] [seats=<n>] [wood=<порода>]%s" % (
                                " (возьмёт заказ %d)" % idea["id"] if idea else ""),
                            "посмотреть место: bench dry=true",
                            "своя постройка у огня: village project add <вид> '<название>' near=%s" % where.replace(" ", ",")])


def _sign_intents(base, bot):
    """The sign intents of a bot's plans in a given data folder, as signwork reads them."""
    import signwork
    folder = os.path.join(base, "claudebots", str(bot), "plans")
    try:
        files = sorted(f for f in os.listdir(folder) if f.startswith("signwork-") and f.endswith(".json"))
    except OSError:
        return []
    out = []
    for f in files:
        try:
            out.append(signwork.validate(ctl.read_json(os.path.join(folder, f))))
        except (ValueError, TypeError, AttributeError):
            continue
    return out


@check("notice-stuck", "Табличка не встаёт", who=BUILDERS, cooldown=180, prio=4)
def c_notice_stuck(view):
    """A sign that will never go up — it waits for a project that was dropped (signwork.eligible never opens) — or whose
    problem the routine told the agent of (signwork asks once per reason) and that is still there two hours on: cancel
    it, put it up elsewhere or clear the place."""
    v = view.village
    if not v:
        return None
    projects = {p["id"]: p for p in v.get("projects") or []}
    state = _rstate(view.data, view.bot).get("signwork") or {}
    seen = view.mem.setdefault("signProblem", {})
    now = time.time()
    live, found = set(), None
    for job in _sign_intents(view.data, view.bot):
        st = state.get(job["id"]) or {}
        if job.get("enabled") is False or st.get("done"):
            continue
        words = "'%s'" % job["text"].replace("\n", "\\n").replace("'", "’")
        title = job["text"].replace("\n", " / ")[:60]
        after = job.get("afterProject")
        if after and (projects.get(after) or {}).get("state") in (None, "dropped"):
            if found is None:
                place = job.get("place") or "%d,%d" % (job["at"][0], job["at"][2])
                found = Finding("табличка %s «%s» ждёт заказа %d, а его %s — сама она не встанет." % (
                    job["id"], title, after, "сняли" if after in projects else "нет на доске"),
                    key="%s:after:%s" % (job["id"], after),
                    options=["отменить: notice cancel %s" % job["id"],
                             "поставить без условия: notice cancel %s, потом notice %s at=%s" % (job["id"], words, place)])
            continue
        problem = st.get("problem")
        if not problem:
            continue
        live.add(job["id"])
        first = seen.get(job["id"])
        if not first or first[0] != problem:
            seen[job["id"]] = [problem, now]
            view.dirty = True
            continue
        if found is None and now - float(first[1]) > SIGN_WAIT:
            found = Finding("табличка %s «%s» у %d %d %d не встаёт %d ч: %s." % (
                job["id"], title, job["at"][0], job["at"][1], job["at"][2], (now - float(first[1])) // 3600, problem),
                key="%s:%s" % (job["id"], problem[:60]),
                options=["в другом месте: notice cancel %s, потом notice %s at=<место>" % (job["id"], words),
                         "убрать помеху у %d %d %d самому или попросить (tell)" % tuple(job["at"]),
                         "отменить: notice cancel %s" % job["id"]])
    for k in [k for k in seen if k not in live]:
        del seen[k]
        view.dirty = True
    return found


# ---- leftover buildings: the village's begun and left ones (halfbuilt.py, 14.11) ----

HALFBUILT_HELP = """Недострои — начатые и брошенные постройки деревни (каждый житель сам смотрит свои чертежи раз в 10 минут):
  недострой                    список: что, чьё, сколько стоит, что решено и почему; начатые заказы доски — с их строителем
                               (свой заказ достраивает занятие «стройка»)
  недострой достроить <имя>    в очередь стройки (занятие «стройка» или «дом» достроит)
  недострой разобрать <имя>    разобрать свои блоки (в сумку), чертёж забыть
  недострой оставить <имя>     пусть стоит как есть
Решает хозяин чертежа; слово старосты («недострои разобрать», «склад достроить») — сильнее правила."""
HALFBUILT_SAY = {"достроить": "finish", "finish": "finish", "разобрать": "takedown", "снести": "takedown",
                 "takedown": "takedown", "оставить": "keep", "keep": "keep", "забыть": "forget", "forget": "forget"}


@handle("недострой", "[достроить|разобрать|оставить <имя>]", "начатые и брошенные постройки деревни: что с ними решено; решить иначе",
        who="village", help=HALFBUILT_HELP, aliases=("недострои", "halfbuilt"))
def h_halfbuilt(words, kv):
    import halfbuilt
    import routine
    c = village_ctx()
    bots = c.residents()
    names = {b: c.name(b) for b in bots}
    items = halfbuilt.village_items(data(), bots, names)
    if not words:
        # The board's own builds begun and standing (16.11 «Проба»: Ярополк asked `недострой`, heard «недостроев нет» of his
        # own «Дом собраний», 29 of 161 cells up, and told the elder it was not begun): listed with their builder.
        board = []
        for b in bots:
            try:
                ps = halfbuilt.board_builds(data(), b)
            except Exception:      # noqa: BLE001
                ps = []
            for p in ps:
                if p.get("laid") or p.get("begun"):
                    board.append("%s — %s" % (halfbuilt.board_words(p), "строишь ты: достроит твоё занятие «стройка» (`занятие стройка`)"
                                              if b == c.id else "строит %s, достроит его занятие «стройка» (материалы — ему: "
                                                               "`заявки`)" % names.get(b, b)))
        if not items:
            return "\n".join(board + ["других недостроев нет" if board else
                                      "недостроев нет (свои чертежи житель смотрит раз в 10 минут)"])
        out = list(board)
        for i in items[:10]:
            if i.get("gone"):
                out.append("%s (%s): %s — сделано (%s)" % (i["name"], i["who"], halfbuilt.VERDICT_RU.get(i["verdict"], i["verdict"]),
                                                          i.get("why") or ""))
            else:
                out.append("%s (%s): %s у %s,%s — %d из %d; %s: %s" % (
                    i["name"], i["who"], halfbuilt.KIND_RU.get(i["kind"], i["kind"]), i["at"][0], i["at"][2],
                    i.get("laid") or 0, i.get("cells") or 0, halfbuilt.VERDICT_RU.get(i["verdict"], i["verdict"]), i.get("why") or ""))
        return "\n".join(out)
    verdict = HALFBUILT_SAY.get(str(words[0]).lower())
    if verdict is None or len(words) < 2:
        raise Fail("недострой достроить|разобрать|оставить <имя чертежа> (имена — `недострой`)")
    name = str(words[1]).removesuffix(".json")
    if not os.path.exists(os.path.join(plans_folder(c.id), name + ".json")):
        owner = next((b for b in bots if os.path.exists(os.path.join(plans_folder(b), name + ".json"))), None)
        if owner is None:
            raise Fail("чертежа %s нет ни у кого в деревне" % name)
        raise Fail("чертёж %s — у %s: решает он(а); скажи ему лично" % (name, c.name(owner)))
    halfbuilt.say_word(data(), c.id, name, verdict, c.name(c.id))
    return "%s: %s — решено; распорядок сделает при следующем осмотре (до 10 мин)" % (
        name, halfbuilt.VERDICT_RU[verdict])


# 19.11 «Проба», заказ 367: the player-elder told a resident «снеси дровник», then «переносим» — she answered «не умею
# ломать блоки». A building of the village is taken down whole (finished or begun) or moved, by one command (takedown.py).
MOVE_HELP = """снести <постройка> ['почему'] [от=<староста>]
    разобрать постройку деревни целиком — готовую или начатую: только её блоки (по чертежу и тому, что стоит), инструмент
    берётся сам, блоки — в сумку, потом на склад; сундук или корзина с вещами не ломается (сперва опустошить). Чертёж
    убирается отовсюду: заказ доски, рамка, участок, «потом». <постройка> — номер заказа (`village project list`), имя
    чертежа (`недострой`), `рамка <номер|имя>` или вид словом («дровяник»), когда такой один.
    Кто решает: своё и брошенное — сам (скажи почему); чужое — по слову старосты: `от=<имя старосты>` (и игрока-старосты) —
    он должен был сказать это тебе (или всем) в чате за последние полчаса; или админ. Чужой брошенный чертёж — только его
    хозяин или по слову старосты; чей-то дом, постройку не деревни, без чертежа — нельзя.
перенести <постройка> near=x,z [doorside=n|s|e|w] [от=<староста>]
    то же, и архитектор рисует её заново у точки near= (вид и условия прежние; doorside — сторона входа, у навеса и
    дровяника — открытая сторона); потом занятие «стройка» ставит. Не начатый заказ — просто новое место.
Разбирает строитель постройки (или ты) занятием «стройка» — не за один приказ, переживает перезапуск.
Не говори «не умею ломать»: умеешь — этими словами. Склад на проходе — другое: `переставить <номер склада>`; наковальню
— `help наковальня`."""


def _takedown_args(words, kv):
    """(target words, why, elder) of `снести`/`перенести`: «'почему'» — the words after the target that are not it."""
    elder = kv.get("от") or kv.get("from") or kv.get("староста")
    why = str(kv.get("почему") or kv.get("why") or "").strip()
    return [str(w) for w in words], why, (str(elder).strip() if elder else None)


def _takedown_target(c, words):
    import takedown
    residents = [int(b) for b in c.residents()]
    # «заказ 367 потому что …», «дровяник 'мешает'»: the first one or two words name it, the rest is why
    for n in (1, 2):
        try:
            return takedown.resolve(data(), c.vid, words[:n], residents), " ".join(words[n:]).strip("'\" ")
        except ValueError as ex:
            err = ex
    raise Fail(str(err))


@handle("снести", "<постройка> ['почему'] [от=<староста>]", "разобрать постройку деревни целиком (готовую или начатую): "
        "только её блоки, чертёж убрать отовсюду", who="village", help=MOVE_HELP,
        aliases=("снеси", "разобрать-постройку", "сломать", "сломай", "демонтаж"))
def h_take_down(words, kv):
    import takedown
    c = village_ctx()
    if not words:
        raise Fail("снести <номер заказа | имя чертежа | рамка N | вид> ['почему'] [от=<староста>] (help снести)")
    words, why, elder = _takedown_args(words, kv)
    target, rest = _takedown_target(c, words)
    why = why or rest
    if not elder and not why and str(c.id) not in (str(target.get("builder")), str(target.get("for"))):
        raise Fail("скажи почему (`снести %s 'почему'`) или чьё это слово (`от=<староста>`)" % (target.get("project") or target.get("plan")))
    try:
        _job, text = takedown.order(data(), c.vid, c.id, c.name(c.id), target, why, elder=elder)
    except ValueError as ex:
        raise Fail(str(ex))
    return text + " Скажи тому, кто просил, что разбираешь."


@handle("перенести", "<постройка> near=x,z [doorside=n|s|e|w] [от=<староста>]", "перенести постройку деревни: разобрать "
        "и нарисовать заново у точки", who="village", help=MOVE_HELP,
        aliases=("перенеси", "перенос", "передвинуть", "передвинь"))
def h_move_building(words, kv):
    import takedown
    import village
    c = village_ctx()
    words, why, elder = _takedown_args(words, kv)
    if not words:
        raise Fail("перенести <номер заказа | вид> near=x,z [doorside=…] (help перенести)")
    near = kv.get("near")
    if near is None:
        raise Fail("куда? `перенести %s near=x,z` (точка, которую назвали; где стоишь — `status`)" % words[0])
    v = near if isinstance(near, list) else str(near).split(",")
    try:
        near = [int(float(v[0])), int(float(v[-1]))]
    except (ValueError, IndexError):
        raise Fail("near=x,z — две координаты")
    side = None
    if kv.get("doorside"):
        side = {"north": "n", "south": "s", "east": "e", "west": "w"}.get(str(kv["doorside"]), str(kv["doorside"]))
        if side not in ("n", "s", "e", "w"):
            raise Fail("doorside=n|s|e|w")
    target, rest = _takedown_target(c, words)
    if target.get("project") is None:
        raise Fail("«%s» — не заказ доски: снести (`снести %s`), потом новая заявка `архитектор '<что>' near=x,z`"
                   % (target.get("title"), target.get("plan")))
    if not target.get("plan"):
        # nothing drawn or begun yet: only its place changes
        ch = {"near": near, "note": "новое место %d,%d (%s)" % (near[0], near[1], c.name(c.id))}
        if side:
            ch["doorside"] = side
        err = village.project_set(data(), int(target["project"]), c.name(c.id), **ch)
        if err:
            raise Fail(err)
        return "заказ %s «%s»: место теперь у %d,%d — нарисуют там" % (target["project"], target.get("title"), near[0], near[1])
    try:
        _job, text = takedown.order(data(), c.vid, c.id, c.name(c.id), target, why or rest or "перенос",
                                    elder=elder, move={"near": near, "doorside": side})
    except ValueError as ex:
        raise Fail(str(ex))
    return text + " Скажи тому, кто просил, что переносишь."
