"""Master plan (генплан) of the residents' places (14.10: «унифицировать всю систему планирования и
строительства: дороги, тракты, тоннели, будущие постройки и т. д. должны сначала полностью планироваться… исходя из
сканирования всей территории, и потом по ней математическими методами простраивать участки»).

One document for everything planned or built: roads with their whole profile (sections measured on the way and the rest
reckoned now from the terrain snapshots of the mod — terrain.py), tunnels, buildings from their blueprints, the board's
plots, buildings as they stand (the mod's frames) and the world's ruins. Every object keeps its final state cell by
cell ([x, y, z, code], "air" — taken out), what stops it (conflicts) and how far it has come. The panel's 3D view draws
the terrain as it is, as it will be, and the difference. claudebots/genplan.json is the saved copy.
"""
import math
import os
import time

import ctl
import jsonio
import terrain

FILL = "soil-medium-normal"         # what fills a hole under a road in the «after» view
CLEAR = 3                           # a road's headroom (RoadFormationReady: three free cells over the floor)
VILLAGE_R = 64                      # the terrain round a village's centre the view shows


def _read(path, default=None):
    return jsonio.read(path, default, encoding="utf-8-sig")


def plan_file(data, bot, name):
    folder = os.path.join("claudebots", str(bot), "plans")
    return _read(os.path.join(data, folder, str(name) + ".json"))


def _bbox(cells, pad=0):
    xs = [c[0] for c in cells]
    ys = [c[1] for c in cells]
    zs = [c[2] for c in cells]
    return [min(xs) - pad, min(ys), min(zs) - pad, max(xs) + pad, max(ys), max(zs) + pad]


# ---- roads: the mod's RoadStrip and Classify, the routine's profile ----

def road_strip(a, b, width):
    """The columns of a road section, in the mod's order (RoadPreparation.cs RoadStrip)."""
    ax, az, bx, bz = a[0] + .5, a[1] + .5, b[0] + .5, b[1] + .5
    length = math.sqrt((bx - ax) ** 2 + (bz - az) ** 2)
    if length < .1:
        return []
    n = int(math.ceil(length / .5))
    out, seen = [], set()
    for k in range(n + 1):
        for w in range(width):
            t = k / n
            off = w - math.floor((width - 1) / 2.0)
            x = math.floor(ax + (bx - ax) * t - (bz - az) / length * off)
            z = math.floor(az + (bz - az) * t + (bx - ax) / length * off)
            if (x, z) not in seen:
                seen.add((x, z))
                out.append((x, z))
    return out


def _in_box(x, z, box):
    return box[0] <= x <= box[3] and box[2] <= z <= box[5]


def observe(world, strip, ruins, frames):
    """What the mod's survey would answer for a strip, from the snapshots; None while some column is not scanned."""
    cols = []
    for x, z in strip:
        g = world.ground(x, z)
        if g is None:
            return None
        y, kind, code = g
        blocked = None
        if kind in ("~", "L"):
            blocked = "water: a separate bridge plan is required"
        else:
            for f in frames:
                if _in_box(x, z, f["box"]) and f.get("kind") not in ("road", "path", "takedown"):
                    blocked = "road intersects building %s at %d,%d; route around it" % (f.get("name") or "footprint", x, z)
                    break
            ruin = terrain.in_ruin(ruins, x, y, z)
            if blocked is None and not ruin and (kind in ("B", "C", "A", "H", "F", "f", "c") or (
                    kind == "#" and not code.startswith(("rock-", "ore-", "stonepath", "crackedrock-")))):
                blocked = "road would cover built or cultivated ground %s at %d,%d; route around it" % (code, x, z)
        cols.append(dict(x=x, z=z, y=y, kind=kind, paved=code == "packeddirt" or code.startswith("stonepath"),
                         tree=kind == "T", blocked=blocked))
    return dict(mode="survey", columns=cols)


LOOSE_ROOF = ("gravel-", "sand-", "air", "muddygravel")


def vector_cells(world, profile):
    """Final state of a vector road's section (roadplan.vector_*, RoadPreparation.cs): an open cut down to the line, or
    under a firm roof (TUNNEL_*) a tunnel of the passage alone; under the line the dip filled up to the floor."""
    import roadplan
    out = []
    for x, y, z in profile:
        g = world.ground(x, z)
        gy = g[0] if g else y
        roof = [world.code(x, y2, z) or "air" for y2 in range(y + roadplan.PASSAGE, y + roadplan.PASSAGE + roadplan.TUNNEL_ROOF)]
        tunnel = gy - y >= roadplan.TUNNEL_COVER and not any(c.startswith(LOOSE_ROOF) for c in roof)
        top = y + roadplan.PASSAGE - 1 if tunnel else max(gy, y + roadplan.PASSAGE - 1)
        for y2 in range(y, top + 1):
            out.append([x, y2, z, "air"])
        y2 = y - 1
        while y2 >= y - 1 - roadplan.FILL_DEEP:
            code = world.code(x, y2, z)
            if code is None or not (code == "air" or code.startswith(terrain.PLANT) or code.startswith(terrain.LOOSE)
                                    or (world.fluid(x, y2, z) or "air") != "air"):
                break
            out.append([x, y2, z, FILL])
            y2 -= 1
    return out


def road_cells(world, profile, vector=False):
    """Final state of a road section: the headroom taken out, a tree over the way felled to its top (the woodcutter fells
    whole trees in the corridor), a hole under the floor filled. A vector road: vector_cells."""
    if vector:
        return vector_cells(world, profile)
    out = []
    for x, y, z in profile:
        for dy in range(CLEAR):
            out.append([x, y + dy, z, "air"])
        col = world.column(x, z)
        top = int(col.rain[z - col.z0, x - col.x0]) if col is not None and col.rain is not None else y + CLEAR
        for y2 in range(y + CLEAR, top + 1):
            code = world.code(x, y2, z)
            if code is None:
                break
            if code == "air":
                continue
            if not code.startswith(terrain.TREE + terrain.LEAVES + terrain.PLANT):
                break
            out.append([x, y2, z, "air"])
        under = world.code(x, y - 1, z)
        if under is not None and (under == "air" or under.startswith(terrain.PLANT) or under.startswith(terrain.LOOSE)):
            out.append([x, y - 1, z, FILL])
    return out


def roads(data, board, world, ruins, frames):
    import roadplan
    out = []
    for v in board.get("villages") or []:
        for p in v.get("projects") or []:
            r = p.get("road")
            if p.get("kind") != "road" or not r or len(r.get("points") or []) < 2:
                continue
            pts, width = r["points"], int(r.get("width") or 2)
            prep = r.get("preparation") or {}
            cursor = int(prep.get("cursor", r.get("index", 0)) or 0)
            secs = prep.get("sections") or {}
            sections, cells, conflicts = [], [], []
            anchor, fixed = None, None
            known = reckoned = 0
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                s = secs.get(str(i)) or {}
                status = "done" if i < cursor else "active" if i == cursor else "planned"
                prof, why, source = s.get("profile"), None, "measured"
                if prof is None:
                    obs = observe(world, road_strip(a, b, width), ruins, frames)
                    if obs is None:
                        source, why = "unknown", "местность не снята"
                    else:
                        try:
                            if r.get("vector"):
                                # The straight line's levels; shallow water under it is filled (RoadFillColumns).
                                for c in obs["columns"]:
                                    if (c.get("blocked") or "").startswith("water"):
                                        c["blocked"] = None
                                prof = roadplan.vector_profile(r, obs)["profile"]
                            else:
                                prof = roadplan.profile(obs, anchor, fixed)["profile"]
                            source = "reckoned"
                        except ValueError as e:
                            why = str(e)
                            source = "conflict"
                            bad = next((c for c in obs["columns"] if c.get("blocked")), None) or (obs["columns"] or [None])[0]
                            conflicts.append(dict(at=[bad["x"], bad["y"], bad["z"]] if bad else [a[0], 0, a[1]],
                                                  why="участок %d: %s" % (i + 1, why)))
                if (s.get("blocked") or {}).get("why"):
                    why = s["blocked"]["why"]
                    conflicts.append(dict(at=[a[0], (prof[0][1] if prof else 0), a[1]], why="участок %d стоит: %s" % (i + 1, why)))
                if prof:
                    known += source == "measured"
                    reckoned += source == "reckoned"
                    cells += road_cells(world, prof, bool(r.get("vector")))
                    endc = next((c for c in prof if c[0] == b[0] and c[2] == b[1]), prof[-1])
                    anchor, fixed = list(endc), prof
                else:
                    anchor, fixed = None, None
                sections.append(dict(i=i, a=a, b=b, status=status, source=source, why=why,
                                     stage=s.get("stage"), y=(prof[0][1] if prof else None)))
            total = len(pts) - 1
            xs = [q[0] for q in pts]
            zs = [q[1] for q in pts]
            ys = [c[1] for c in cells] or [0]
            out.append(dict(
                id="road-%s" % p["id"], layer="road", kind="road", title=p.get("title") or "Дорога %s" % p["id"],
                place="v%s" % v.get("id"), state="done" if p.get("state") == "done" else "build" if cursor > 0 else "plan",
                source=dict(project=p["id"]), builder=p.get("builder"), width=width, points=pts,
                bbox=[min(xs) - width, min(ys), min(zs) - width, max(xs) + width, max(ys), max(zs) + width],
                progress=dict(done=min(cursor, total), total=total,
                              text="расчищено %d из %d участков; профиль: измерен %d, рассчитан %d" % (min(cursor, total), total, known, reckoned)),
                sections=sections, cells=cells, conflicts=conflicts))
    return out


# ---- buildings from blueprints ----

def _plan_cells(plan):
    cells = [list(c[:3]) + [c[3] if len(c) > 3 else "air"] for c in plan.get("cells") or [] if len(c) >= 3]
    for c in plan.get("dig") or []:
        if len(c) >= 3:
            cells.append([c[0], c[1], c[2], "air"])
    import plandoor
    d = plandoor.plan_door(plan)
    if isinstance(d, dict) and d.get("at"):
        cells.append(list(d["at"][:3]) + [d.get("code") or "door-crude"])
    bed = plan.get("bed") or {}
    if isinstance(bed, dict) and bed.get("head"):
        code = bed.get("code") or "bed-hay"
        side = bed.get("side") or "north"
        cells.append(list(bed["head"][:3]) + ["%s-head-%s" % (code, side)])
        if bed.get("feet"):
            cells.append(list(bed["feet"][:3]) + ["%s-feet-%s" % (code, side)])
    return cells


STATE = {"done": "done", "build": "build", "design": "plan", "idea": "idea", "dropped": "dropped"}


def buildings(data, board):
    out, planned = [], set()
    names = {str(k): (m.get("name") or "") for k, m in (board.get("members") or {}).items()}
    bots = {str(b["id"]): b.get("name") for b in (_read(os.path.join(data, "claudebots", "bots.json"), {}) or {}).get("bots", [])}
    for v in board.get("villages") or []:
        for p in v.get("projects") or []:
            if p.get("kind") == "road" or p.get("state") == "dropped":
                continue
            plan = plan_file(data, p.get("builder"), p["plan"]) if p.get("plan") and p.get("builder") else None
            cells = _plan_cells(plan) if plan else []
            at = p.get("at") or (plan or {}).get("origin")
            if not cells and not at:
                continue
            if p.get("plan"):
                planned.add(p["plan"])
            bbox = _bbox(cells) if cells else [at[0], at[1] if len(at) > 2 else 0, at[-1], at[0], at[1] if len(at) > 2 else 0, at[-1]]
            out.append(dict(id="proj-%s" % p["id"], layer="building", kind=p.get("kind"), title=p.get("title") or p.get("kind"),
                            place="v%s" % v.get("id"), state=STATE.get(p.get("state"), p.get("state") or "plan"),
                            source=dict(project=p["id"], plan=p.get("plan")), builder=p.get("builder"), bbox=bbox, cells=cells,
                            progress=dict(text=p.get("note") or ""), conflicts=[]))
    # Residents' houses the carpenter built (routine.json huts), not ordered as projects.
    for bid in os.listdir(os.path.join(data, "claudebots")) if os.path.isdir(os.path.join(data, "claudebots")) else []:
        rt = _read(os.path.join(data, "claudebots", bid, "brain", "routine.json"), {}) if bid.isdigit() else {}
        for key, h in (rt.get("huts") or {}).items():
            if not isinstance(h, dict) or not h.get("plan") or h["plan"] in planned or str(key).startswith("p"):
                continue
            plan = plan_file(data, bid, h["plan"])
            if not plan:
                continue
            planned.add(h["plan"])
            cells = _plan_cells(plan)
            if not cells:
                continue
            who = bots.get(str(key)) or names.get(str(key)) or str(key)
            out.append(dict(id="hut-%s-%s" % (bid, key), layer="building", kind=plan.get("kind") or "hut",
                            title="Дом: %s" % who, place="v1", state="done" if h.get("complete") else "build",
                            source=dict(builder=int(bid), plan=h["plan"], owner=key), builder=int(bid), bbox=_bbox(cells),
                            cells=cells, progress=dict(text="" if h.get("complete") else "не хватило: %s" % (h.get("lack") or "?")),
                            conflicts=[]))
    return out


# ---- tunnels ----

def tunnels(data):
    out = []
    folder = os.path.join(data, "claudebots", "1", "plans")
    rt = _read(os.path.join(data, "claudebots", "1", "brain", "routine.json"), {}) or {}
    exc = (rt.get("courier") or {}).get("excavation") or {}
    for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        p = _read(os.path.join(folder, n))
        if not isinstance(p, dict) or not p.get("segments") or not all("dig" in s for s in p["segments"][:1]):
            continue
        name = n[:-5]
        done = int(exc.get("index") or 0) if exc.get("work") == name else 0
        cells = []
        for s in p["segments"]:
            cells += [[c[0], c[1], c[2], "air"] for c in s.get("dig") or [] if len(c) >= 3]
        if not cells:
            continue
        total = len(p["segments"])
        out.append(dict(id="tunnel-%s" % name, layer="tunnel", kind="tunnel", title="Тоннель %s" % name, place="base",
                        state="done" if done >= total else "build" if done else "plan", source=dict(plan=name, bot=1),
                        builder=1, bbox=_bbox(cells), cells=cells,
                        progress=dict(done=min(done, total), total=total, text="пройдено %d из %d участков" % (min(done, total), total)),
                        conflicts=[]))
    return out


# ---- what stands and what the board holds ----

OPEN_RU = {"build": "строится", "gather": "сбор материалов", "design": "чертёж", "idea": "задумка"}


def unfinished_plans(data, board):
    """{plan name: words} of the plans begun and not finished: the board's open projects and the residents' building
    queues (routine.json huts, complete false). A building box (buildings.json) is a frame round a plan — the panel puts
    one round every build it knows, finished or not (16.11 «Проба»: «Дом собраний», 29 of 161 cells, stood in the plan as
    «box-14 стоит»)."""
    out = {}
    for v in board.get("villages") or []:
        for p in v.get("projects") or []:
            if p.get("plan") and p.get("state") not in ("done", "dropped"):
                out[p["plan"]] = "заказ %s: %s" % (p.get("id"), p.get("note") or OPEN_RU.get(p.get("state"), p.get("state") or ""))
    folder = os.path.join(data, "claudebots")
    for bid in os.listdir(folder) if os.path.isdir(folder) else []:
        if not bid.isdigit():
            continue
        rt = _read(os.path.join(folder, bid, "brain", "routine.json"), {}) or {}
        for key, h in (rt.get("huts") or {}).items():
            if isinstance(h, dict) and h.get("plan") and not h.get("complete"):
                out.setdefault(h["plan"], "не хватило: %s" % h["lack"] if h.get("lack") else "строится")
    return out


def asbuilt(data, board=None):
    out = []
    try:
        open_plans = unfinished_plans(data, board if board is not None else
                                      _read(os.path.join(data, "claudebots", "village.json"), {}) or {})
    except Exception:       # noqa: BLE001 — the board half-written: every frame as it is
        open_plans = {}
    for b in (_read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}).get("boxes") or []:
        box = b.get("box")
        if not box or len(box) != 6:
            continue
        seen = time.strftime("%d.%m %H:%M", time.localtime(b.get("scanned") or 0))
        why = open_plans.get(b.get("plan")) if b.get("plan") else None
        out.append(dict(id="box-%s" % b.get("id"), layer="asbuilt", kind=b.get("kind") or "building",
                        title=b.get("name") or "постройка", place="v1" if b.get("village") else "base",
                        state="build" if why is not None else "done",
                        source=dict(box=b.get("id"), plan=b.get("plan")), bbox=list(box), cells=[], conflicts=[],
                        progress=dict(text=("недостроен (%s): в рамке %s блоков; осмотрено %s" % (why, b.get("blocks", "?"), seen))
                                      if why is not None else "стоит; осмотрено %s" % seen)))
    return out


def plots(board, world):
    out = []
    for v in board.get("villages") or []:
        for pl in v.get("plots") or []:
            a = pl.get("area")
            if not a or len(a) != 4:
                continue
            g = world.ground((a[0] + a[2]) // 2, (a[1] + a[3]) // 2)
            y = g[0] if g else 0
            out.append(dict(id="plot-%s" % pl.get("id"), layer="plot", kind="plot",
                            title="Участок: %s (%s)" % (pl.get("name") or "?", pl.get("purpose") or "?"), place="v%s" % v.get("id"),
                            state="done", source=dict(plot=pl.get("id")), bbox=[a[0], y, a[1], a[2], y + 1, a[3]], cells=[],
                            conflicts=[], progress=dict(text=pl.get("purpose") or "")))
    return out


def architect_plots(data, board, world):
    """The architect's cadastral layout is also visible in the master plan; never a build order."""
    out = []
    for v in board.get("villages") or []:
        vid = v.get("id")
        if not str(vid).isdigit():
            continue
        lay = _read(os.path.join(data, "claudebots", "architect", str(vid), "layout.json"), {}) or {}
        entries = [(p, [p.get("box")], "plot") for p in lay.get("plots") or []]
        entries += [(f, f.get("boxes") or [], "survey") for f in lay.get("features") or []]
        for item, boxes, kind in entries:
            boxes = [a for a in boxes if isinstance(a, list) and len(a) == 4 and all(isinstance(c, (int, float)) for c in a)]
            if not boxes:
                continue
            a = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
            g = world.ground(int((a[0] + a[2]) // 2), int((a[1] + a[3]) // 2))
            y = g[0] if g else 0
            state = ("done" if item.get("state") == "built" else "build" if item.get("existing") else "plan") \
                if kind == "plot" else ("done" if item.get("existing") else "plan")
            out.append(dict(id="archplot-v%s-%s-%s" % (vid, kind, item.get("id")), layer="plot", kind=kind,
                            title=item.get("title") or "Участок %s" % item.get("id"), place="v%s" % vid,
                            state=state, source=dict(village=vid, architectPlot=item.get("id"), survey=kind == "survey"),
                            bbox=[a[0], y, a[1], a[2], y + 1, a[3]], areas=boxes, cells=[], conflicts=[],
                            progress=dict(text=item.get("notes") or item.get("state") or "разметка")))
    return out


def ruins_layer(ruins):
    out = []
    for code, b in ruins:
        if "ruin" not in code.lower():
            continue
        out.append(dict(id="ruin-%d-%d-%d" % (b[0], b[1], b[2]), layer="ruin", kind="ruin", title="Развалины (%s)" % code.split("/")[-1],
                        place=None, state="done", source=dict(structure=code), bbox=list(b), cells=[], conflicts=[],
                        progress=dict(text="поставлены генератором мира")))
    return out


# ---- checks over the whole plan ----

def check(objects, world):
    """Conflicts between planned objects (one cell wanted two ways) and with the ground (a block that would be built over
    something else built); added to each object's conflicts."""
    owner = {}
    for o in objects:
        if o["state"] in ("done", "dropped") or not o.get("cells"):
            continue
        for x, y, z, code in o["cells"]:
            k = (x, y, z)
            if k in owner and owner[k][1] != code:
                other = owner[k][0]
                if len(o["conflicts"]) < 40:
                    o["conflicts"].append(dict(at=[x, y, z], why="та же клетка нужна «%s» по-другому" % other["title"]))
            else:
                owner[k] = (o, code)
    for o in objects:
        if o["layer"] != "building" or o["state"] not in ("plan", "build", "idea") or not o.get("cells"):
            continue
        n = 0
        for x, y, z, code in o["cells"]:
            have = world.code(x, y, z)
            if have in (None, "air", code) or terrain.natural(have) or have.startswith(terrain.PLANT + terrain.LOOSE + terrain.LEAVES):
                continue
            if code == "air" or have.split("-")[0] == code.split("-")[0]:
                continue
            n += 1
            if n <= 5:
                o["conflicts"].append(dict(at=[x, y, z], why="на месте блока %s стоит %s" % (code, have)))


def needed_columns(objects, board):
    """Chunk columns the view and the reckoning need — round each village's centre and under every object — with how
    deep each must go ({(cx, cz): ymin or None}: a tunnel or a cellar under the ground needs its own depth)."""
    cols = {}

    def need(cx, cz, low=None):
        lows = [v for v in (cols.get((cx, cz)), low) if v is not None]
        cols[(cx, cz)] = min(lows) if lows else None

    for v in board.get("villages") or []:
        c = v.get("center")
        if c and len(c) >= 2:
            for x in range(c[0] - VILLAGE_R, c[0] + VILLAGE_R + 1, terrain.CS):
                for z in range(c[-1] - VILLAGE_R, c[-1] + VILLAGE_R + 1, terrain.CS):
                    need(x // terrain.CS, z // terrain.CS)
    for o in objects:
        if o["layer"] in ("ruin", "error"):
            continue
        b = o.get("bbox")
        if not b:
            continue
        low = b[1] - 2 if o.get("cells") else None
        xs = list(range(b[0] - 2, b[3] + 3, 16)) + [b[3] + 2]
        zs = list(range(b[2] - 2, b[5] + 3, 16)) + [b[5] + 2]
        for x in xs:
            for z in zs:
                need(x // terrain.CS, z // terrain.CS, low)
    return cols


def build(data):
    board = _read(os.path.join(data, "claudebots", "village.json"), {}) or {}
    world = terrain.World(data)
    ruins = terrain.structures(data)
    frames = (_read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}).get("boxes") or []
    objects = []
    for part in (lambda: roads(data, board, world, ruins, frames), lambda: buildings(data, board), lambda: tunnels(data),
                 lambda: plots(board, world), lambda: architect_plots(data, board, world),
                 lambda: asbuilt(data, board), lambda: ruins_layer(ruins)):
        try:
            objects += part()
        except Exception as e:      # noqa: BLE001 — one broken source must not hide the rest of the plan
            objects.append(dict(id="error-%d" % len(objects), layer="error", kind="error", title="Ошибка сборки генплана",
                                place=None, state="error", bbox=None, cells=[], conflicts=[dict(at=None, why=repr(e))],
                                progress=dict(text=repr(e))))
    check(objects, world)
    places = [dict(id="v%s" % v.get("id"), name=v.get("name"), center=v.get("center"))
              for v in board.get("villages") or [] if v.get("center")]
    if board.get("baseSpot"):
        bs = board["baseSpot"]
        places.append(dict(id="base", name="без деревни", center=[bs[0], bs[-1]]))     # одно имя месту в панели (обзор № 8)
    have = terrain.columns(data)
    need = needed_columns(objects, board)
    return dict(version=1, ts=round(time.time(), 1), places=places, objects=objects,
                terrain=dict(scanned=len(have), needed=len(need),
                             missing=sorted([k[0], k[1]] for k in need if k not in have)[:400], state=terrain.state(data)),
                need=[[k[0], k[1], v] for k, v in sorted(need.items())])


def scan(data, plan, place=None, force=False, only_missing=True):
    """Ask the mod for the plan's terrain (all of it, or one place's), each column as deep as its objects go."""
    have = terrain.columns(data)
    cols = []
    centre = None
    if place:
        p = next((q for q in plan["places"] if q["id"] == place), None)
        centre = p and p.get("center")
    for cx, cz, low in plan.get("need") or []:
        if only_missing and not force and (cx, cz) in have:
            continue
        if centre and max(abs(cx * terrain.CS + 16 - centre[0]), abs(cz * terrain.CS + 16 - centre[-1])) > 900:
            continue
        cols.append((cx, cz, low))
    if cols:
        terrain.ask(data, cols, force=force)
    return len(cols)


def save(data, plan):
    path = os.path.join(data, "claudebots", "genplan.json")
    jsonio.write(path, plan)


def summary(plan):
    """The plan without its cells (for lists)."""
    objs = []
    for o in plan["objects"]:
        s = {k: v for k, v in o.items() if k != "cells"}
        s["cellCount"] = len(o.get("cells") or [])
        objs.append(s)
    return dict(plan, objects=objs)


def cells_in(plan, cx, cz, ids=None):
    """The final state of the plan's unfinished objects inside a chunk column (for the «after» view); finished ones only
    when asked by id (a standing house is shown as it stands, not as its old blueprint)."""
    x0, z0 = cx * terrain.CS, cz * terrain.CS
    out = []
    for o in plan["objects"]:
        if not o.get("cells") or o["state"] == "dropped" or (ids and o["id"] not in ids):
            continue
        if o["state"] == "done" and not ids:
            continue
        b = o.get("bbox")
        if b and (b[3] < x0 or b[0] >= x0 + terrain.CS or b[5] < z0 or b[2] >= z0 + terrain.CS):
            continue
        out += [c for c in o["cells"] if x0 <= c[0] < x0 + terrain.CS and z0 <= c[2] < z0 + terrain.CS]
    return out


def diff(world, cells):
    """What a set of final cells changes: (dig, place) — blocks to take out, blocks to put (with their codes)."""
    dig, place = [], []
    for x, y, z, code in cells:
        have = world.code(x, y, z)
        if have is None:
            continue
        if code == "air":
            if have != "air":
                dig.append([x, y, z])
        elif ctl.unsnowed(have) != ctl.unsnowed(code):
            if have != "air" and not have.startswith(terrain.PLANT):
                dig.append([x, y, z])
            place.append([x, y, z, code])
    return dig, place


if __name__ == "__main__":
    import sys
    data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "VintageStoryServer")
    p = build(data)
    for o in p["objects"]:
        print("%-28s %-9s %-6s cells %5d conflicts %2d  %s" % (o["id"], o["layer"], o["state"], len(o.get("cells") or []),
                                                              len(o.get("conflicts") or []), (o.get("progress") or {}).get("text", "")[:70]))
    print("terrain:", p["terrain"]["scanned"], "scanned,", p["terrain"]["needed"], "needed,", len(p["terrain"]["missing"]), "missing")
