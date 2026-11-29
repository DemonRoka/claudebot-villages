"""Сады: the fruit trees of a place's orchard zones (zones.py kind «orchard») kept by code, without the model.

18.10.2026: «разобраться во всей механике фруктовых деревьев, научить ботов их собирать, и организовывать для
этого зоны». The game's rules are in src/Orchard.cs (the mod's `orchard look|pick|cut|plant|graft|clear|site`) and in
docs/game-facts.md; here — who keeps which orchard and what it does next:

  - the keeper of an orchard zone: its assigned worker (the panel's «Исполнитель»), else the place's steward (a village)
    or farmer (the player's base, Аве);
  - a look at the trees (`orchard look box=`) every LOOK_EVERY, and soon after any work there; its answer is the zone's
    memory (claudebots/zones/orchard/<zone>.json: trees, kinds and states, ripe parts, cuttings, the season there);
  - ripe fruit picked (`orchard pick`), carried to a store beyond KEEP for the keeper's own meals;
  - dead cuttings dug out (`orchard clear`), and in spring and summer the free places of the rows planted with cuttings
    (`orchard plant`, rows GAP apart along the trees already standing): cuttings from the bag, the stores, the zone's
    own grown trees (`orchard cut`, an axe) or another orchard's;
  - wild groves round a place (the shared memory of places, claudebots/poi.json) registered as orchard zones of that
    place (auto_zones), so their fruit is picked too.
Every order carries zone=<id>: the mod ends its answer with [zone=<id>], and sync() reads the keeper's events for those
answers — whoever sent the order (the routine, the agent's «сад», a test).
"""
import json
import math
import os
import re
import time
from collections import Counter
from pathlib import Path

import geom
import jsonio
import zones

LOOK_EVERY = 25 * 60        # a look at the trees this often (real seconds): a state lasts game days (a game day ≈ 48 min)
LOOK_AFTER_WORK = 90        # … and this soon after a pick, a planting, a cutting
KEEP = 6                    # fruit kept in the keeper's bag for its meals; the rest to a store
STORE_AT = 24               # carried to a store once this much is in the bag (or when nothing is left to pick)
GAP = 5                     # trees this far apart in the rows (the crowns grow 2–3 blocks round)
CUT_AT_ONCE = 6             # cuttings taken in one go (4 of 10 take root)
SOURCE_FAR = 600            # another orchard as far as this is a source of cuttings
AUTO_EVERY = 30 * 60        # wild groves looked for in the shared memory this often
AUTO_NEAR = 160             # … this near a place's centre (or the base's homes)
AUTO_GAP = 8                # trees this near are one grove
PLANT_SEASONS = ("spring", "summer")

HEAD = re.compile(r"^orchard (-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+): (\d+) trees(?: \(([^)]*)\))?, (\d+) cuttings "
                  r"\((\d+) dead\); ripe (\d+) trees, (\d+) parts with fruit; side ends (\d+), stubs (\d+)"
                  r"(?:, cuttable (\d+))?; (\w+) (-?[\d.]+|\?)C")
TREE = re.compile(r"^tree (-?\d+) (-?\d+) (-?\d+) (.+?) parts=(\d+) ripe=(\d+) ends=(\d+) stubs=(\d+)"
                  r"(?: trunk=(\d+) cuttable=(\d+))?(.*)$")
KIND = re.compile(r"(\w+):(\w+)(?:\(([^)]*)\))?")
CUTTING = re.compile(r"^cutting (-?\d+) (-?\d+) (-?\d+) (\S+) (dead|establishing (\d+)%)")
TAG = re.compile(r"\[zone=([a-z0-9][a-z0-9_-]*)\]")
FRUIT = re.compile(r"^fruit-")

RU_KIND = {"pinkapple": "розовая яблоня", "redapple": "красная яблоня", "yellowapple": "жёлтая яблоня", "cherry": "вишня",
           "pear": "груша", "peach": "персик", "olive": "олива", "orange": "апельсин", "mango": "манго",
           "breadfruit": "хлебное дерево", "lychee": "личи", "pomegranate": "гранат"}
RU_STATE = {"Young": "молодое", "Flowering": "цветёт", "Fruiting": "завязи", "Ripe": "спелые плоды", "Empty": "без плодов",
            "EnterDormancy": "сбрасывает листья", "Dormant": "в покое", "DormantVernalized": "в покое, холод набран",
            "Dead": "погибло", "unknown": "?"}


# ---- zones and keepers ----

def orchard_zones(data):
    return [z for z in zones.registry(data)["zones"].values() if z.get("kind") == "orchard"]


def settings(z):
    """plant: plant the free places of the rows; cut: cuttings may be taken off its trees (19.10 the player about the base's
    orchards: «только чтобы она собирала плоды и ничего не подрезала» — cut=False, plant=False); gap, keep."""
    o = dict(plant=True, cut=True, gap=GAP, keep=KEEP)
    o.update({k: v for k, v in (z.get("orchard") or {}).items() if k in o})
    return o


def rules_text(z):
    """What may be done in the orchard, in words (for the keeper's agent and the refusals)."""
    s = settings(z)
    if not s["cut"] and not s["plant"]:
        return "только собирать спелые плоды; ветки не резать, черенков не брать, не сажать и не прививать"
    if not s["cut"]:
        return "собирать плоды и досаживать черенками со стороны; ветки этого сада не резать"
    if not s["plant"]:
        return "собирать плоды; не сажать"
    return "собирать плоды, брать черенки, досаживать пустые места"


CUT_ACTS = {"cut", "черенки", "graft", "привить"}
PLANT_ACTS = {"plant", "посадить"}


def forbidden(order, data):
    """Why an orchard order may not go (ctl.send, for anyone's — the agent's raw `orchard act=cut` too): it cuts, grafts
    or plants in an orchard whose owner forbade it; None — it may. Orders inside a seq are looked at too."""
    if order.get("do") == "seq":
        for step in order.get("steps") or []:
            why = forbidden(step, data) if isinstance(step, dict) else None
            if why:
                return why
        return None
    if order.get("do") != "orchard":
        return None
    act = str(order.get("act") or str(order.get("text") or "look").split(" ")[0]).lower()
    if act not in CUT_ACTS | PLANT_ACTS:
        return None
    b = order.get("box")
    if isinstance(b, list) and len(b) == 6:
        area = {"boxes": [[min(b[i], b[i + 3]) for i in range(3)] + [max(b[i], b[i + 3]) for i in range(3)]]}
    else:
        p = order.get("pos")
        if isinstance(p, list) and len(p) == 3:
            x, z = p[0], p[2]
        elif order.get("x") is not None and order.get("z") is not None:
            x, z = order["x"], order["z"]
        else:
            return None                 # round the bot: the mod looks there; a keeper's own zones say below
        r = int(order.get("r") or 12)
        area = {"boxes": [[int(x) - r, 0, int(z) - r, int(x) + r, 512, int(z) + r]]}
    try:
        orchards = orchard_zones(data)
    except (OSError, ValueError):
        return None
    for z in orchards:
        if not zones.overlap(z, area):
            continue
        s = settings(z)
        if (act in CUT_ACTS and not s["cut"]) or (act in PLANT_ACTS and not s["plant"]):
            return "в саду «%s» хозяин велел: %s — приказ не отправлен" % (z["name"], rules_text(z))
    return None


def keeper(board, z):
    """The zone's worker (the panel's), else the first by id of its place whose calling likes the household's work
    (worklines «S»; a resident takes a free orchard itself too — occupation «сад»)."""
    if z.get("assignedBot") is not None:
        return int(z["assignedBot"])
    import village
    import worklines
    members = village.residents(board, z.get("place"))
    for k in sorted(members, key=int):
        if worklines.liked(village.calling(members[k])) == "S":
            return int(k)
    return None


def kept_by(data, bot, board=None):
    import village
    board = board if board is not None else village.load(str(data))
    return [z for z in orchard_zones(data) if z.get("status") == "active" and keeper(board, z) == int(bot)]


def take_free(data, bot, pos=None, board=None):
    """An active orchard zone of the resident's place that nobody keeps (a village without roles — «Житница» №73: Весна's
    «сад» failed «не за тобой» by an auto-made wild grove with no keeper) taken under its care: the nearest; None if none."""
    import village
    board = board if board is not None else village.load(str(data))
    place = village.place_of(board, int(bot))
    free = [z for z in orchard_zones(data) if z.get("status") == "active" and z.get("place") == place
            and keeper(board, z) is None]
    if not free:
        return None
    if pos:
        free.sort(key=lambda z: math.dist([centre(z["boxes"][0])[0], centre(z["boxes"][0])[2]], [pos[0], pos[-1]]))
    zid = free[0]["id"]
    with zones._lock(data):
        r = zones.registry(data)
        r["zones"][zid]["assignedBot"] = int(bot)
        r["zones"][zid]["updated"] = time.time()
        zones._write(data, r)
    return zones.get(data, zid)


# ---- the zone's memory ----

def memory_path(data, zid):
    return zones.root(data) / "orchard" / (zid + ".json")


def memory(data, zid):
    return jsonio.read(memory_path(data, zid), {}, kind=dict)


def save(data, zid, m):
    import workplans
    m["updated"] = time.time()
    workplans.atomic(memory_path(data, zid), m)


def parse_look(msg):
    """The mod's `orchard look` answer: its box, totals, trees and cuttings; None if it is not one."""
    lines = (msg or "").splitlines()
    h = HEAD.match(lines[0].strip()) if lines else None
    if not h:
        return None
    g = h.groups()
    out = dict(box=[int(v) for v in g[:6]], trees=int(g[6]), kinds=g[7] or "", cuttings=int(g[8]), deadCuttings=int(g[9]),
               ripeTrees=int(g[10]), ripeParts=int(g[11]), ends=int(g[12]), stubs=int(g[13]),
               cuttable=int(g[14]) if g[14] is not None else 0, season=g[15],
               temp=None if g[16] == "?" else float(g[16]), rows=[], cuts=[])
    for line in lines[1:]:
        line = line.strip()
        t = TREE.match(line)
        if t:
            kinds = [dict(kind=k, state=s, note=n or "") for k, s, n in KIND.findall(t.group(4))]
            rest = t.group(11) or ""
            out["rows"].append(dict(pos=[int(t.group(1)), int(t.group(2)), int(t.group(3))], kinds=kinds,
                                    parts=int(t.group(5)), ripe=int(t.group(6)), ends=int(t.group(7)), stubs=int(t.group(8)),
                                    trunk=int(t.group(9) or 0), cuttable=int(t.group(10) or 0), young=" young" in rest))
            continue
        c = CUTTING.match(line)
        if c:
            out["cuts"].append(dict(pos=[int(c.group(1)), int(c.group(2)), int(c.group(3))], kind=c.group(4),
                                    dead=c.group(5) == "dead", chance=int(c.group(6) or 0)))
    return out


def _events_tail(path, size=262144):
    out = []
    for e in jsonio.tail(path, size=size, kind=dict):
        if e.get("type") == "task" and e.get("do") == "orchard" and e.get("state") in ("done", "ok", "failed", "stopped"):
            out.append(e)
    return out


def act_of(msg):
    m = (msg or "").lstrip()
    for word, act in (("orchard ", "look"), ("picked", "pick"), ("no ripe fruit", "pick"), ("cut ", "cut"),
                      ("took no cutting", "cut"), ("no side branch", "cut"), ("planted", "plant"), ("I have no fruit tree", "plant"),
                      ("grafted", "graft"), ("no stub", "graft"), ("cleared", "clear"), ("no dead cuttings", "clear"),
                      ("site ", "site"), ("no place for an orchard", "site")):
        if m.startswith(word):
            return act
    return "other"


def record(m, e, now=None):
    """One answer of the mod into the zone's memory. Returns the memory changed (or not)."""
    now = now or e.get("t") or time.time()
    msg = TAG.sub("", e.get("msg") or "").strip()
    good = e.get("state") in ("done", "ok")
    act = act_of(msg)
    m.setdefault("last", {})[act] = dict(t=now, ok=good, msg=msg[:400])
    if act == "look" and good:
        look = parse_look(msg)
        if look:
            m["look"] = look
            m["lookAt"] = now
            m.pop("stale", None)
        return m
    if act in ("pick", "cut", "plant", "clear", "graft"):
        m["stale"] = now                                    # look again soon: the trees changed
        look = m.get("look")
        if look:
            # What the answer says changed, till the next look (else the same work comes again before it).
            if act == "pick" and (good or msg.startswith("no ripe fruit")):
                left = re.search(r"(\d+) left on the trees", msg)
                look["ripeParts"] = int(left.group(1)) if left else 0
            elif act == "cut" and good:
                done = re.match(r"cut (\d+) branch", msg)
                look["cuttable"] = max(0, look.get("cuttable", 0) - (int(done.group(1)) if done else 1))
            elif act == "cut" and not good:
                look["cuttable"] = 0
            elif act == "plant" and good:
                at = re.search(r" at ((?:-?\d+ -?\d+ -?\d+;?)+)", msg)
                for p in (at.group(1).split(";") if at else []):
                    xyz = [int(v) for v in p.split()]
                    if len(xyz) == 3:
                        look.setdefault("cuts", []).append(dict(pos=xyz, kind="?", dead=False, chance=0))
            elif act == "clear" and (good or msg.startswith("no dead cuttings")):
                look["deadCuttings"] = 0
                look["cuts"] = [c for c in look.get("cuts", []) if not c["dead"]]
    if act == "pick" and not good and not msg.startswith("no ripe fruit"):
        m["pickAfter"] = now + 600
    if act == "cut" and not good:
        m["cutAfter"] = now + 3 * 3600
        if "axe" in msg:
            m["issue"] = "нет топора для черенков (нож ветку не берёт): " + msg[:160]
    if act == "cut" and good:
        m.pop("issue", None)
    if act == "plant":
        if not good or "no more room here" in msg:
            m["fullUntil"] = now + (6 if not good else 12) * 3600
            m["fullWhy"] = msg[:200]
    if act == "clear" and not good:
        m["clearAfter"] = now + 3600
    return m


def sync(data, bot, zids=None):
    """The keeper's answers to orchard orders since the last look into its events, each into its zone's memory."""
    import ctl
    listed = (ctl.read_json(os.path.join(str(data), "claudebots", "bots.json")) or {}).get("bots") or []
    entry = next((b for b in listed if int(b["id"]) == int(bot)), None)
    if not entry or not entry.get("events"):
        return
    events = _events_tail(os.path.join(str(data), *entry["events"].split("/")))
    if not events:
        return
    by_zone = {}
    known = {z["id"]: z for z in orchard_zones(data)}
    for e in events:
        tag = TAG.search(e.get("msg") or "")
        zid = tag.group(1) if tag else None
        if zid is None:
            look = parse_look(e.get("msg"))
            if look:     # a look the agent asked without the zone: the zone with that very box
                zid = next((z["id"] for z in known.values() if look["box"] in z.get("boxes", [])), None)
        if zid and zid in known and (zids is None or zid in zids):
            by_zone.setdefault(zid, []).append(e)
    for zid, evs in by_zone.items():
        m = memory(data, zid)
        seen = m.get("seen", 0)
        fresh = [e for e in evs if (e.get("t") or 0) > seen]
        if not fresh:
            continue
        for e in fresh:
            record(m, e)
        m["seen"] = max(e.get("t") or 0 for e in fresh)
        save(data, zid, m)


# ---- rows and places ----

def lattice(box, roots, gap):
    """The rows' offset (x mod gap, z mod gap): as most of the trees standing are set, else from the box's corner."""
    if roots:
        (ox, oz), _ = Counter((p[0] % gap, p[2] % gap) for p in roots).most_common(1)[0]
        return ox, oz
    return (box[0] + gap // 2) % gap, (box[2] + gap // 2) % gap


def free_places(box, look, gap):
    """Places of the rows in the box with no tree or living cutting within gap-1 (dead cuttings are cleared first)."""
    taken = [r["pos"] for r in look.get("rows", [])] + [c["pos"] for c in look.get("cuts", []) if not c["dead"]]
    ox, oz = lattice(box, taken, gap)
    sx = box[0] + (ox - box[0]) % gap
    sz = box[2] + (oz - box[2]) % gap
    out = []
    for x in range(sx, box[3] + 1, gap):
        for z in range(sz, box[5] + 1, gap):
            if all(max(abs(p[0] - x), abs(p[2] - z)) >= gap for p in taken):
                out.append([x, z])
    return out, (ox, oz)


def centre(box):
    return [(box[0] + box[3]) / 2.0, (box[1] + box[4]) / 2.0, (box[2] + box[5]) / 2.0]


def sources(data, zid, box, now):
    """Other orchards that have cuttings to spare (by their last look), nearest first."""
    out = []
    c = centre(box)
    for z in orchard_zones(data):
        if z["id"] == zid or z.get("status") != "active" or not settings(z)["cut"]:
            continue
        m = memory(data, z["id"])
        look = m.get("look") or {}
        if not look.get("cuttable") or m.get("cutAfter", 0) > now:
            continue
        b = look["box"]
        d = math.dist(c[::2], centre(b)[::2])
        if d <= SOURCE_FAR:
            out.append((d, z["id"], b))
    return [(zz, b) for _, zz, b in sorted(out)]


# ---- what the keeper does next ----

def plan(data, bot, ctx, now=None):
    """(key, label, command, kind) of the keeper's orchard work now, most needed first: one zone's at a time."""
    now = now or time.time()
    import lifetree
    if lifetree.sleep_night(ctx):  # (no sleep: the night is for work — 17.11 №3)
        return
    import village
    board = village.load(str(data))
    auto_zones(data, board, now)
    mine = kept_by(data, bot, board)
    if not mine:
        return
    sync(data, bot, {z["id"] for z in mine})
    pos = ctx.pos() or [0, 0, 0]
    fruit = ctx.count(FRUIT.pattern)
    used = ctx.used()
    mine.sort(key=lambda z: math.dist(pos[::2], centre(z["boxes"][0])[::2]))
    picks_left = False
    for z in mine:
        zid, box, cfg = z["id"], z["boxes"][0], settings(z)
        m = memory(data, zid)
        look = m.get("look")
        age = now - m.get("lookAt", 0)
        if look is None or age > LOOK_EVERY or (m.get("stale") and now - m["stale"] > LOOK_AFTER_WORK and m["stale"] > m.get("lookAt", 0)):
            yield ("orchard-look-" + zid, "осмотреть сад «%s»" % z["name"],
                   {"do": "orchard", "act": "look", "box": box, "zone": zid}, "look")
            continue
        if look["ripeParts"] > 0 and used < 15 and m.get("pickAfter", 0) <= now:
            picks_left = True
            yield ("orchard-pick-" + zid, "собрать спелые плоды в саду «%s»" % z["name"],
                   {"do": "orchard", "act": "pick", "box": box, "zone": zid}, "harvest")
        if look["deadCuttings"] and m.get("clearAfter", 0) <= now:
            yield ("orchard-clear-" + zid, "убрать засохшие черенки в саду «%s»" % z["name"],
                   {"do": "orchard", "act": "clear", "box": box, "zone": zid}, "harvest")
        if not cfg["plant"] or look.get("season") not in PLANT_SEASONS or m.get("fullUntil", 0) > now:
            continue
        free, (ox, oz) = free_places(box, look, cfg["gap"])
        if not free:
            continue
        have = ctx.count(r"^fruittree-cutting")
        if have:
            yield ("orchard-plant-" + zid, "посадить черенки в саду «%s» (%d мест свободно)" % (z["name"], len(free)),
                   {"do": "orchard", "act": "plant", "box": box, "gap": cfg["gap"], "ox": ox, "oz": oz,
                    "n": min(have, len(free)), "zone": zid}, "plant")
            continue
        want = min(len(free), CUT_AT_ONCE)
        try:
            import stocks
            store, n = stocks.store_with("fruittree-cutting", 1, near=pos, data=str(data))
        except Exception:      # noqa: BLE001 — no census: the trees then
            store, n = None, 0
        if store and n:
            yield ("orchard-take-" + zid, "взять черенки со склада для сада «%s»" % z["name"],
                   {"do": "take", "what": "fruittree-cutting", "pos": list(store[:3]), "n": min(n, want)}, "plant")
            continue
        if used >= 15:
            continue
        if look.get("cuttable") and cfg["cut"] and m.get("cutAfter", 0) <= now:
            yield ("orchard-cut-" + zid, "срезать черенки в саду «%s» для пустых мест" % z["name"],
                   {"do": "orchard", "act": "cut", "box": box, "n": want, "zone": zid}, "plant")
            continue
        for src, sbox in sources(data, zid, box, now)[:1]:
            # The other orchard's own order (its answer is that zone's: [zone=src]); far off, a walk there first — the mod's
            # orchard walks only 160 m by itself.
            c = centre(sbox)
            if math.dist(pos[::2], c[::2]) > 150:
                yield ("orchard-goto-" + src, "сходить в сад %s за черенками для «%s»" % (src, z["name"]),
                       {"do": "goto", "x": c[0], "z": c[2], "near": 8}, "plant")
            else:
                yield ("orchard-cutfrom-" + zid, "срезать черенки в саду %s для «%s»" % (src, z["name"]),
                       {"do": "orchard", "act": "cut", "box": sbox, "n": want, "zone": src}, "plant")
    if fruit >= STORE_AT or (fruit > KEEP and not picks_left and used >= 10):
        yield ("orchard-store", "убрать плоды из сада на склад",
               {"do": "store", "what": "fruit-", "keep": KEEP, "n": max(1, fruit - KEEP)}, "harvest")


def _deed(key, label, cmd, kind):
    import routine
    d = routine.Deed(key, label, ["raw", json.dumps(cmd, ensure_ascii=False)], quiet=True,
                     fine=r"no ripe fruit|no dead cuttings|nothing more to put")
    d.kind = "harvest" if kind in ("harvest", "look", "plant") else kind     # FarmRoutine.ranked: the harvest's turn
    return d


def deeds(ctx, rt):
    """For routine.plan: a village resident's orchard work (it keeps an orchard zone of its village)."""
    try:
        for key, label, cmd, kind in plan(ctx.data, ctx.id, ctx):
            yield _deed(key, label, cmd, kind)
    except (OSError, ValueError, KeyError, TypeError) as ex:
        rt.note("сад: " + str(ex)[:160])


def farm_deeds(rt, ctx, cfg, here_only=False):
    """For farmyard.FarmRoutine: the farmer at the player's base keeps the base's orchards too. here_only: only the work
    of the orchard the farmer stands in (or by) — before the yard's «back to the beds» sends her off half done."""
    pos = ctx.pos() or [0, 0, 0]
    for d in deeds(ctx, rt):
        if here_only:
            zid = d.key.split("-", 2)[-1] if d.key.startswith("orchard-") else None
            z = next((z for z in orchard_zones(ctx.data) if z["id"] == zid), None)
            if not z or not _near_box(z["boxes"][0], pos, 8):
                continue
        yield d


def _near_box(b, p, r):
    return geom.box_flat(b, p) <= r


# ---- orchards round a place, found in the shared memory ----

def place_centre(board, place):
    import village
    v = village.village_of(board, place) if place is not None else None
    if v:
        return v["center"]
    homes = [m["home"] for m in village.residents(board, None).values() if isinstance(m.get("home"), list)]
    if not homes:
        return None
    return [sum(h[0] for h in homes) / len(homes), sum(h[-1] for h in homes) / len(homes)]


def groves(rows, gap=AUTO_GAP):
    """Fruit tree positions grouped: a tree within gap of one in the group joins it."""
    groups = []
    for p in rows:
        near = [g for g in groups if any(max(abs(p[0] - q[0]), abs(p[2] - q[2])) <= gap for q in g)]
        merged = [p]
        for g in near:
            merged += g
            groups.remove(g)
        groups.append(merged)
    return groups


def auto_zones(data, board=None, now=None):
    """Wild (or a player's) fruit trees round a place that no orchard zone covers yet: an orchard zone of that place
    each («Сад у …»), its keeper the place's steward or farmer. Ids orchard-<place>-<n>. Returns the new zones' ids."""
    now = now or time.time()
    stamp = zones.root(data) / "orchard" / "_auto.json"
    last = jsonio.read(stamp, {}, kind=dict).get("at", 0)
    if now - last < AUTO_EVERY:
        return []
    import workplans
    import village
    workplans.atomic(stamp, dict(at=now))
    board = board if board is not None else village.load(str(data))
    poi = jsonio.read(Path(data) / "claudebots" / "poi.json", kind=dict)
    if poi is None:
        return []
    rows = poi.get("rows", [])
    trees = {}
    for r in rows:
        code = str(r.get("code") or "")
        if code.startswith(("fruittree-stem", "fruittree-branch", "fruittree-cutting")) and isinstance(r.get("pos"), list):
            p = r["pos"]
            trees[(p[0], p[2])] = p
    made = []
    existing = orchard_zones(data)
    for place in [None] + [v["id"] for v in board["villages"]]:
        c = place_centre(board, place)
        if not c:
            continue
        near = [p for p in trees.values() if math.dist([p[0], p[2]], c) <= AUTO_NEAR]
        for g in groves(near):
            if any(any(zones.contains(z, p) for p in g) for z in existing):
                continue
            x1, x2 = min(p[0] for p in g) - 3, max(p[0] for p in g) + 3
            z1, z2 = min(p[2] for p in g) - 3, max(p[2] for p in g) + 3
            y1, y2 = min(p[1] for p in g) - 3, max(p[1] for p in g) + 10
            zid, _ = new_id(data, place)
            mid = [(x1 + x2) // 2, (z1 + z2) // 2]
            try:
                if x2 - x1 > 48 or z2 - z1 > 48:
                    continue                        # not one grove: a person draws such an orchard (сад отметить, the panel)
                z = zones.define(data, zid, "Сад у %d %d" % (mid[0], mid[1]), "orchard", [[x1, y1, z1, x2, y2, z2]], place=place,
                                 source=dict(orchard="auto", trees=len(g)))
                with zones._lock(data):
                    r = zones.registry(data)
                    # A wild grove is picked, not planted over; at the player's base nothing is cut either (19.10:
                    # «только собирала плоды и ничего не подрезала»).
                    r["zones"][zid]["orchard"] = dict(plant=False) if place is not None else dict(plant=False, cut=False, byOwner=True)
                    zones._write(data, r)
                z = zones.get(data, zid)
            except ValueError:
                continue
            existing.append(z)
            made.append(zid)
    return made


def new_id(data, place):
    """A free orchard zone id of the place: orchard-<place|base>-<n>, and n."""
    have = zones.registry(data)["zones"]
    n = 1
    while "orchard-%s-%d" % ("base" if place is None else place, n) in have:
        n += 1
    return "orchard-%s-%d" % ("base" if place is None else place, n), n


def site_avoid(data, board, place):
    """Areas a new orchard keeps clear of: the place's zones, plots and buildings (x1,z1,x2,z2)."""
    import village
    out = []
    for z in zones.registry(data)["zones"].values():
        if z.get("place") == place:
            for b in z["boxes"]:
                out.append([b[0], b[2], b[3], b[5]])
    p = village.village_of(board, place) if place is not None else board
    for pl in (p or {}).get("plots") or []:
        a = pl.get("area")
        if isinstance(a, list) and len(a) == 4:
            out.append(a)
    for b in jsonio.read(Path(data) / "claudebots" / "buildings.json", {}, kind=dict).get("boxes", []):
        box = b.get("box")
        if isinstance(box, list) and len(box) == 6:
            out.append([box[0], box[2], box[3], box[5]])
    return out


# ---- words for the agent and the panel ----

def summary(data, z, now=None):
    """One line on an orchard zone: trees by kind and state, ripe parts, cuttings, what was done last."""
    now = now or time.time()
    m = memory(data, z["id"])
    look = m.get("look")
    if not look:
        return "сад «%s» (%s): ещё не осмотрен" % (z["name"], z["id"])
    states = Counter()
    for r in look["rows"]:
        for k in r["kinds"]:
            states["%s — %s" % (RU_KIND.get(k["kind"], k["kind"]), RU_STATE.get(k["state"], k["state"]))] += 1
    parts = ["%s ×%d" % (k, n) for k, n in states.most_common(8)]
    alive = sum(1 for c in look["cuts"] if not c["dead"])
    line = "сад «%s» (%s): деревьев %d%s; спелых веток %d; черенков приживается %d, засохло %d; %s %s°C; осмотр %d мин назад" % (
        z["name"], z["id"], look["trees"], (" (" + ", ".join(parts) + ")") if parts else "", look["ripeParts"], alive,
        look["deadCuttings"], {"spring": "весна", "summer": "лето", "fall": "осень", "winter": "зима"}.get(look["season"], look["season"]),
        "?" if look["temp"] is None else round(look["temp"]), (now - m.get("lookAt", now)) // 60)
    free, _ = free_places(z["boxes"][0], look, settings(z)["gap"])
    if settings(z)["plant"]:
        line += "; свободных мест в рядах %d" % len(free)
    if not settings(z)["cut"]:
        line += "; ветки не резать, черенков не брать"
    if m.get("issue"):
        line += "; беда: " + m["issue"]
    last = max((m.get("last") or {}).items(), key=lambda kv: kv[1].get("t", 0), default=None)
    if last:
        line += "; последнее: %s %s" % (last[0], "ok" if last[1].get("ok") else "не вышло: " + last[1].get("msg", "")[:120])
    return line


def view(data, z):
    """For the panel's zone card (zones.view)."""
    m = memory(data, z["id"])
    look = m.get("look") or {}
    return dict(summary=summary(data, z), lookAt=m.get("lookAt"), ripeParts=look.get("ripeParts"), trees=look.get("trees"),
                cuttings=look.get("cuttings"), issue=m.get("issue"))
