"""The village's architect (docs/village-architect.md; the player's decision 7, 17.11): a resident or the board asks for a
building, the village's architect — one rare Opus or Sonnet call with the case file — draws it as a composition, places
it on the village's layout; code composes and checks the plan, a fix round when it fails, and the plan goes onto the
board as an order the residents build by the usual path (routine.hut adopts it).

  python claudebot/village_architect.py --data D request <vid> "<что построить>" [--by N] [--for N|name] [--project P]
  python claudebot/village_architect.py --data D run <vid> <rid>        # one request now (the service does it by itself)
  python claudebot/village_architect.py --data D tick                   # the next queued request of any village
  python claudebot/village_architect.py --data D brief <vid> <rid>      # print the case file only (no call)
  python claudebot/village_architect.py --data D list [<vid>]

Files: claudebots/architect/<vid>/{requests/<rid>.json, layout.json, book.md, model, config.json, answers/}, and
claudebots/architect/log.jsonl (every call: model, cost, tokens, seconds). vid "base" — the player's base.
"""
import argparse
import base64
import copy
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import archcheck  # noqa: E402
import archcompose  # noqa: E402
import archknowledge  # noqa: E402
import archrequirements  # noqa: E402
import jsonio  # noqa: E402

SYSTEM_FILE = os.path.join(HERE, "ARCHITECT.md")
DEFAULT_MODEL = "opus"
MODELS = ("opus", "sonnet", "haiku")
ROUNDS = 3                  # calls at most per request: the first and two fix rounds
RUN_TIMEOUT = 600
RUN_BUDGET = 2.0            # dollars at most per call (the CLI's own cap)
DAILY_CAP = 5               # requests a village may make in a day (config.json «dailyCap»; the admin's own do not count)
TERRAIN_WAITS = 3           # service minutes a request waits for the mod's terrain snapshot before it is failed
REQUEUES = 2                # a request left «working» by a stopped service is queued again so many times, then failed
RADIUS = 40                 # the terrain square round the village's centre, each way
MAX_SIDE = 96
STATES = ("queued", "working", "done", "failed", "cancelled", "ask", "proposed", "accepting", "accepted")
BUILD_RX = re.compile(r"^(log|planks|plank|debarked|cobble|stone|rock-|clay|hay|thatch|drygrass|daub|stick|firewood|lantern|"
                      r"torch|ingot|nail|mudbrick|bricks|claybrick|rammed|packeddirt|slanted|door|supportbeam|"
                      r"roughhewn|wattle|reeds|cattail|soil|sand|gravel|metalblock|resin)")
_lock = threading.Lock()


# ---- files ----

def root(data):
    return os.path.join(data, "claudebots", "architect")


def vkey(vid):
    return "base" if vid in (None, "", "base") else str(vid)


def vid_of(key):
    """The board's id of a village key ("base" -> None, "3" -> 3)."""
    if key in (None, "", "base"):
        return None
    return int(key) if str(key).isdigit() else key


def vdir(data, vid):
    return os.path.join(root(data), vkey(vid))


def _read(path, default=None):
    return jsonio.read(path, default)


def _write(path, obj):
    jsonio.write(path, obj, indent=1)


def config(data, vid):
    c = _read(os.path.join(vdir(data, vid), "config.json"), {}) or {}
    m = c.get("model")
    try:
        with open(os.path.join(vdir(data, vid), "model"), encoding="utf-8") as f:
            m = f.read().strip() or m
    except OSError:
        pass
    c["model"] = m if m in MODELS or str(m or "").startswith("claude-") else DEFAULT_MODEL
    return c


def set_config(data, vid, **kv):
    path = os.path.join(vdir(data, vid), "config.json")
    c = _read(path, {}) or {}
    c.update({k: v for k, v in kv.items() if v is not None})
    _write(path, c)
    return c


def set_model(data, vid, model):
    if model not in MODELS:
        raise ValueError("модель архитектора: opus, sonnet или haiku")
    os.makedirs(vdir(data, vid), exist_ok=True)
    with open(os.path.join(vdir(data, vid), "model"), "w", encoding="utf-8") as f:
        f.write(model)


def layout(data, vid):
    lay = _read(os.path.join(vdir(data, vid), "layout.json"), {}) or {}
    lay.setdefault("streets", [])
    lay.setdefault("plots", [])
    return lay


def book(data, vid):
    try:
        with open(os.path.join(vdir(data, vid), "book.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def req_path(data, vid, rid):
    return os.path.join(vdir(data, vid), "requests", "%s.json" % rid)


def load_req(data, vid, rid):
    return _read(req_path(data, vid, rid))


def save_req(data, req):
    req["tUpd"] = round(time.time())
    _write(req_path(data, req["vid"], req["id"]), req)


def requests(data, vid=None):
    """Every request (of one village, or all), newest first."""
    out = []
    base = root(data)
    vids = [vkey(vid)] if vid is not None else (sorted(os.listdir(base)) if os.path.isdir(base) else [])
    for v in vids:
        folder = os.path.join(base, v, "requests")
        if not os.path.isdir(folder):
            continue
        for f in os.listdir(folder):
            if f.endswith(".json"):
                r = _read(os.path.join(folder, f))
                if r:
                    out.append(r)
    return sorted(out, key=lambda r: -(r.get("t") or 0))


def village_on(data, vid):
    """22.11.2026: системные агенты деревни — whether the admin let the architect work for this village (the base and an
    unknown village: yes). Any failure of the board reads as «yes»: the switch must not break the queue."""
    try:
        import village
        return bool(village.agent_on(data, vid_of(vid), "architect"))
    except Exception:      # noqa: BLE001
        return True


REF_MOST = 2                # reference pictures a request (22.11.2026: окно разговора со старостой)
REF_MAX = 5 * 1024 * 1024
NOTE_MAX = 600


def _ref_raw(path):
    """The bytes of a reference picture, or ValueError: PNG only, at most 5 MB (the model call takes no other)."""
    try:
        with open(path, "rb") as f:
            raw = f.read(REF_MAX + 1)
    except (OSError, TypeError):
        raise ValueError("картинки-образца нет: %s" % os.path.basename(str(path)))
    if len(raw) > REF_MAX or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("картинка-образец — PNG до 5 МБ")
    return raw


def ref_paths(data, req):
    """The request's reference pictures as files that exist (at most two)."""
    folder = os.path.join(vdir(data, req.get("vid")), "requests")
    out = []
    for n in (req.get("refImages") or [])[:REF_MOST]:
        if isinstance(n, str) and re.fullmatch(r"[\w-]+\.png", n) and os.path.isfile(os.path.join(folder, n)):
            out.append(os.path.join(folder, n))
    return out


def request(data, vid, text, by=None, by_name=None, for_=None, project=None, builder=None, requirements=None,
            ref_images=None, note=None, origin=None, kind=None):
    """A new request; its id. An open one of the same asker and words: that one's id (given pictures are attached to it
    when it has none). ref_images — PNG files the admin attached (copied beside the request as <rid>-ref-<n>.png, at
    most two); note — why and for whom, in free words; origin — where it came from («admin-chat»), never a name shown
    to residents (22.11.2026: окно разговора со старостой)."""
    if not village_on(data, vid):
        # read by residents too: only that drawing is not available now
        raise ValueError("архитектор для этой деревни сейчас не рисует — попроси позже")
    text = " ".join(str(text or "").split())
    if len(text) < 3:
        raise ValueError("скажи, что построить: архитектор '<что и для чего>'")
    requirements = requirements or {}
    if not isinstance(requirements, dict):
        raise ValueError("условия заказа должны быть объектом")
    ref_images = list(ref_images or [])
    if len(ref_images) > REF_MOST:
        raise ValueError("не больше двух картинок-образцов на заявку")
    raws = [_ref_raw(p) for p in ref_images]
    note = " ".join(str(note or "").split())[:NOTE_MAX]
    with _lock:
        for r in requests(data, vid):
            if project is not None and str(r.get("project")) == str(project) and r.get("state") in ("queued", "working"):
                if requirements and r.get("requirements", {}) != requirements:
                    raise ValueError("заказ уже проектируется (%s); сначала отмени заявку, чтобы изменить условия" % r["id"])
                return r["id"]
            if r.get("state") in ("queued", "working") and str(r.get("by")) == str(by) and r.get("text") == text:
                if r.get("requirements", {}) != requirements:
                    raise ValueError("заявка %s уже открыта с другими условиями; сначала отмени её" % r["id"])
                if raws and not r.get("refImages") and r.get("state") == "queued":
                    _save_refs(data, vid, r, raws)
                    save_req(data, r)
                return r["id"]
        if str(by or "").isdigit():
            # One open request per resident, and a day's cap per village (17.11 the chief engineer: a small model could
            # queue many requests worded differently — each is an Opus call or three).
            mine = next((r for r in requests(data, vid) if r.get("state") in ("queued", "working") and str(r.get("by")) == str(by)), None)
            if mine:
                raise ValueError("у тебя уже есть заявка %s «%s» — дождись ответа архитектора или отмени её (архитектор "
                                 "отменить %s)" % (mine["id"], mine.get("text"), mine["id"]))
            cap = int(config(data, vid).get("dailyCap") or DAILY_CAP)
            day = [r for r in requests(data, vid) if str(r.get("by") or "").isdigit() and time.time() - (r.get("t") or 0) < 86400]
            if len(day) >= cap:
                raise ValueError("архитектор деревни на сегодня занят: %d заявок за сутки (предел деревни %d) — попроси завтра"
                                 % (len(day), cap))
        n = len(requests(data, vid)) + 1
        rid = "r%d-%d" % (n, int(time.time()) % 100000)
        req = {"id": rid, "vid": vkey(vid), "text": text, "by": by, "byName": by_name, "for": for_, "project": project,
               "builder": builder, "state": "queued", "t": round(time.time()), "rounds": [], "cost": 0.0,
               "requirements": requirements}
        if raws:
            _save_refs(data, vid, req, raws)
        if note:
            req["note"] = note
        if origin:
            req["origin"] = str(origin)
        if kind:
            req["kind"] = str(kind)         # (in the first write: the queue never sees it as a building's request)
        save_req(data, req)
    return rid


def _save_refs(data, vid, req, raws):
    folder = os.path.join(vdir(data, vid), "requests")
    os.makedirs(folder, exist_ok=True)
    names = []
    for i, raw in enumerate(raws, 1):
        name = "%s-ref-%d.png" % (req["id"], i)
        with open(os.path.join(folder, name), "wb") as f:
            f.write(raw)
        names.append(name)
    req["refImages"] = names


def redo(data, vid, rid, who="админ"):
    """A drawn or failed request drawn again in its place: its board order dropped (not begun — a begun one stays and a
    new request is made instead), its plot freed, the request queued again. Returns the request id to watch."""
    r = load_req(data, vid, rid)
    if not r or r.get("state") not in ("done", "failed", "cancelled"):
        raise ValueError("заново — только готовую, не вышедшую или отменённую заявку")
    if r.get("projectId") is not None:
        try:
            import village
            b = village.load(data)
            p = next((p for _, pl in village._places(b) for p in pl.get("projects") or [] if p.get("id") == r["projectId"]), {})
            if p.get("state") in ("gather", "build") or p.get("laid"):
                return request(data, vid, r["text"] + " (заново)", by=r.get("by"), by_name=r.get("byName"), for_=r.get("for"),
                               builder=r.get("builder"), requirements=r.get("requirements"),
                               ref_images=ref_paths(data, r) or None, note=r.get("note"), origin=r.get("origin"))
            village.project_set(data, r["projectId"], who, state="dropped", note="архитектор рисует заново (%s)" % rid)
        except ImportError:
            pass
    lay = layout(data, vid)
    for p in lay.get("plots") or []:
        if p.get("request") == rid:
            p.update(state="free", request=None, plan=None)
    _write(os.path.join(vdir(data, vid), "layout.json"), lay)
    r.update(state="queued", plan=None, projectId=None, error=None, redone=round(time.time()))
    save_req(data, r)
    return rid


def agree(data, vid, rid, yes=True, near=None, who=None):
    """The answer to a drawing that left the asked spot (state «ask»): yes — the order goes on the board as drawn; no — the
    request closed, or (near given) drawn again at that spot. Returns words."""
    r = load_req(data, vid, rid)
    if not r or r.get("state") != "ask":
        raise ValueError("заявка %s не ждёт согласия" % rid)
    if yes:
        plan = _read(os.path.join(vdir(data, vid), "plans", (r.get("plan") or "") + ".json"))
        if not plan or not isinstance(r.get("answer"), dict):
            raise ValueError("чертёж заявки %s потерян — попроси заново" % rid)
        r["agreed"] = who or True
        handoff(data, r, r["answer"], plan)
        return "согласно: заказ №%s на доске, строится по чертежу %s" % (r.get("projectId"), r.get("plan"))
    if near is not None:
        reqs = dict(r.get("requirements") or {}, near=[int(near[0]), int(near[-1])])
        r.update(state="queued", plan=None, answer=None, requirements=archrequirements.normalize(reqs), moved=None,
                 redone=round(time.time()))
        save_req(data, r)
        return "архитектор нарисует заново у %d,%d (заявка %s)" % (near[0], near[-1], rid)
    r.update(state="cancelled", error="место не подошло%s" % (" (%s)" % who if who else ""))
    save_req(data, r)
    return "заявка %s закрыта: место не подошло" % rid


def cancel(data, vid, rid, why="отменено"):
    r = load_req(data, vid, rid)
    if r and r.get("state") in ("queued", "failed", "ask"):
        r.update(state="cancelled", error=why)
        save_req(data, r)
        return True
    return False


# ---- the case file ----

def _board(data):
    try:
        import village
        return village.load(data)
    except Exception:       # noqa: BLE001 — a test folder without a board
        return {"villages": [], "members": {}}


def _place(b, vid):
    if vkey(vid) == "base":
        return b
    return next((v for v in b.get("villages") or [] if str(v.get("id")) == str(vid)), None) or {}


def _bots(data):
    d = _read(os.path.join(data, "claudebots", "bots.json"), {}) or {}
    return d.get("bots") or []


def bot_name(data, bid):
    for b in _bots(data):
        if str(b.get("id")) == str(bid):
            return b.get("name")
    m = (_board(data).get("members") or {}).get(str(bid)) or {}
    return m.get("name")


def plans_folder(data, bid):
    for b in _bots(data):
        if str(b.get("id")) == str(bid) and b.get("in"):
            inbox = os.path.join(data, *b["in"].split("/"))
            return os.path.join(os.path.dirname(inbox), "plans")
    return os.path.join(data, "claudebots", str(bid), "plans")


def _box2(b):
    """[x1, z1, x2, z2] of a 6-number box or a 4-number one."""
    if not b:
        return None
    if len(b) >= 6:
        return [min(b[0], b[3]), min(b[2], b[5]), max(b[0], b[3]), max(b[2], b[5])]
    return [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]


def surroundings(data, vid, skip_project=None):
    """What stands and what is set aside round the village: buildings (boxes), plans on the board, zones, roads."""
    obstacles, zones, roads = [], [], []
    bj = _read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}
    for x in bj.get("boxes") or []:
        if x.get("kind") in ("road", "path"):
            roads.append({"name": x.get("name") or x.get("kind"), "points": [[(x["box"][0] + x["box"][3]) / 2.0,
                                                                              (x["box"][2] + x["box"][5]) / 2.0]],
                          "width": max(abs(x["box"][3] - x["box"][0]), abs(x["box"][5] - x["box"][2])) + 1})
            continue
        bx = _box2(x.get("box"))
        if bx:
            obstacles.append({"name": x.get("name") or "постройка %s" % x.get("id"), "box": bx, "kind": x.get("kind"),
                              "owner": x.get("owner"), "plan": x.get("plan"), "village": x.get("village")})
    b = _board(data)
    pl = _place(b, vid)
    for p in pl.get("projects") or []:
        if p.get("state") in ("done", "dropped") or p.get("id") == skip_project:
            continue
        if p.get("road") and (p["road"].get("points")):
            roads.append({"name": p.get("title") or "дорога", "points": [[q[0], q[-1]] for q in p["road"]["points"]],
                          "width": p["road"].get("width") or 3, "street": p["road"].get("street"), "project": p.get("id")})
            continue
        bx = None
        if p.get("plan") and p.get("planBot"):
            plan = _read(os.path.join(plans_folder(data, p["planBot"]), p["plan"] + ".json")) or {}
            bx = _box2(plan.get("box")) or (plan.get("origin") and plan.get("size") and [
                plan["origin"][0], plan["origin"][2], plan["origin"][0] + plan["size"][0] - 1,
                plan["origin"][2] + plan["size"][1] - 1])
        if bx:
            obstacles.append({"name": "заказ %s «%s»" % (p["id"], p.get("title")), "box": bx, "kind": p.get("kind"),
                              "plan": p.get("plan"), "project": p["id"]})
    reg = _read(os.path.join(data, "claudebots", "zones", "registry.json"), {}) or {}
    sites = {s["id"]: s for s in dig_sites(data, reg)}
    for zid, z in (reg.get("zones") or {}).items():
        site = sites.get(zid)
        for bb in z.get("boxes") or []:
            bx = _box2(bb)
            if bx:
                row = {"name": z.get("name") or zid, "box": bx, "kind": z.get("kind")}
                if z.get("kind") == "dig":
                    # A levelling (levelwork): a site made flat at its level, not a thing to keep off (19.11 «Проба» r3:
                    # the player's woodshed spot in «Раскопка №3», levelled to 111, was moved 10 blocks onto the hill).
                    row.update(dig=True, level=(site or {}).get("level"), state=(site or {}).get("state"))
                zones.append(row)
    # Surveyed buildings may have no mod frame (e.g. a player's house); protected yards and entrances are occupied too.
    lay = layout(data, vid)
    known = {tuple(o["box"]) for o in obstacles}
    occupied = [(p, [p.get("box")]) for p in lay.get("plots") or []
                if p.get("existing") or p.get("state") == "built"]
    occupied += [(f, f.get("boxes") or []) for f in lay.get("features") or [] if f.get("protect")]
    for item, boxes in occupied:
        for bb in boxes:
            bx = _box2(bb)
            if bx and tuple(bx) not in known:
                obstacles.append({"name": item.get("title") or item.get("id"), "box": bx,
                                  "kind": item.get("kind") or item.get("use"), "village": vid,
                                  "source": "layout-survey", "allowsStreet": item.get("allowsStreet", False)})
                known.add(tuple(bx))
    return obstacles, zones, roads


LEVEL_STATES_RU = {"look": "осматривают", "confirm": "ждёт «да»", "dig": "копают", "fill": "засыпают низины",
                   "paused": "на паузе", "done": "выровнено"}


def dig_sites(data, reg=None):
    """The levelling zones (kind dig, levelwork.py) that are or will be flat: [{"id", "name", "level", "state", "cols"}] —
    level: the height one stands at once it is done (the ground's top is level - 1); cols {(x, z): the lowest dug cell's y}
    (an edge left in steps stands a block higher). A levelling stopped half-way is no flat site (the land is as it is)."""
    reg = reg if reg is not None else (_read(os.path.join(data, "claudebots", "zones", "registry.json"), {}) or {})
    out = []
    for zid, z in (reg.get("zones") or {}).items():
        if z.get("kind") != "dig" or not z.get("boxes"):
            continue
        n = (z.get("source") or {}).get("level")
        job = _read(os.path.join(data, "claudebots", "levels", "%s.json" % n), {}) if n is not None else {}
        job = job or {}
        state = job.get("state") or ("done" if z.get("status") in ("depleted", "retired") else "dig")
        if state == "stopped":
            continue
        cols = {}
        for bb in z["boxes"]:
            if len(bb) < 6:
                continue
            x1, x2 = sorted((int(bb[0]), int(bb[3])))
            z1, z2 = sorted((int(bb[2]), int(bb[5])))
            y = min(int(bb[1]), int(bb[4]))
            if (x2 - x1 + 1) * (z2 - z1 + 1) > 128 * 128:
                continue
            for x in range(x1, x2 + 1):
                for zz in range(z1, z2 + 1):
                    if y < cols.get((x, zz), 1 << 30):
                        cols[(x, zz)] = y
        if not cols:
            continue
        level = job.get("y") if job.get("y") is not None else min(cols.values())
        out.append({"id": zid, "name": z.get("name") or zid, "level": int(level), "state": state, "cols": cols})
    return out


def levelled(ground, sites):
    """ground(x, z) as it will be once the levellings are done: in a dig zone's column no higher than the cell under its
    lowest dug cell (the hill over the level comes off; a hollow stays a hollow unless filled)."""
    if not sites:
        return ground
    cols = {}
    for s in sites:
        for k, y in s["cols"].items():
            cols[k] = min(cols.get(k, y), y)

    def g(x, z):
        h = ground(x, z)
        y = cols.get((int(x), int(z)))
        if y is None:
            return h
        return y - 1 if h is None or h > y - 1 else h
    return g


def terrain_provider(data, vid, cfg):
    """(ground(x, z) -> y | None, surface(x, z) -> letter | None, how): the mod's terrain snapshots, or the config's flat."""
    flat = (cfg.get("terrain") or {}).get("flat")
    if flat is not None:
        g = int(flat)
        return (lambda x, z: g), (lambda x, z: "g"), "плоская земля на высоте %d (полигон)" % g
    try:
        import terrain
        w = terrain.World(data)

        def gr(x, z):
            r = w.ground(x, z)
            return None if r is None else r[0]

        def su(x, z):
            r = w.ground(x, z)
            return None if r is None else r[1]

        def code(x, z):
            r = w.ground(x, z)
            return None if r is None else r[2]
        su.code = code                      # (the block or fluid on top: salt water told from fresh — nearest_water)
        return gr, su, "снимки местности мода (claudebots/terrain)"
    except Exception:       # noqa: BLE001
        return (lambda x, z: None), (lambda x, z: None), "местность не снята"


# A request by the water: the square is widened to the nearest water (24.11.2026 «Проба», Зарево's pier r12-55087: the
# square ended 18 blocks short of the sea and the architect drew a path to it and no pier).
BY_WATER = re.compile("причал|пристан|мостк|пирс|лодк|лодоч|верф|берег|набережн|мост|сва[ия]|рыбацк|у воды|"
                      "к воде|на воде|в воду|море|океан|озер|рек[аеиу]|пруд|pier|dock|jetty|boat|bridge|shore", re.I)
WATER_LOOK = 160                # how far from the centre the nearest water is looked for


SIDES_RU = {"w": ("запад", "западн"), "e": ("восток", "восточн"), "n": ("север", "северн"), "s": ("юг", "южн")}


def _side(dx, dz):
    return ("n" if dz < 0 else "s") if abs(dz) > abs(dx) else ("w" if dx < 0 else "e")


def nearest_water(surface, center, radius=WATER_LOOK):
    """{side n/e/s/w: (x, z, code, distance)} — the nearest water toward each side of the centre in the snapshots
    (rings outward; ice apart from liquid water, liquid first)."""
    cx, cz = center
    code_of = getattr(surface, "code", lambda a, b: None)
    out = {}
    for d in range(0, radius + 1):
        ring = [(cx + i, cz - d) for i in range(-d, d + 1)] + [(cx + i, cz + d) for i in range(-d, d + 1)]
        ring += [(cx - d, cz + j) for j in range(-d + 1, d)] + [(cx + d, cz + j) for j in range(-d + 1, d)]
        for x, z in ring:
            if surface(x, z) != "~":
                continue
            k = _side(x - cx, z - cz)
            code = code_of(x, z) or "water"
            dist = int(round(((x - cx) ** 2 + (z - cz) ** 2) ** 0.5))
            old = out.get(k)
            if old is None or ("ice" in old[2] and "ice" not in code) or (("ice" in old[2]) == ("ice" in code) and dist < old[3]):
                out[k] = (x, z, code, dist)
        if len(out) == 4 and all("ice" not in v[2] for v in out.values()):
            break
    return out


def water_for(waters, text):
    """The water a request by the water means: the side it names, else the sea when it names one, else the nearest."""
    if not waters:
        return None
    t = (text or "").lower()
    for k, words in SIDES_RU.items():
        if any(w in t for w in words) and k in waters:
            return waters[k]
    if re.search(r"мор|океан|sea|ocean", t):
        salt = [v for v in waters.values() if v[2].startswith("saltwater")]
        if salt:
            return min(salt, key=lambda v: v[3])
    liquid = [v for v in waters.values() if "ice" not in v[2]] or list(waters.values())
    return min(liquid, key=lambda v: v[3])


def water_text(waters, center):
    if not waters:
        return "Вода: в снятой местности на %d блоков от центра воды нет." % WATER_LOOK
    L = ["Ближайшая вода по сторонам от центра (снимки местности):"]
    for k in ("n", "e", "s", "w"):
        if k in waters:
            x, z, code, dist = waters[k]
            kind = "солёная вода (море)" if code.startswith("saltwater") else "лёд" if "ice" in code else "пресная вода"
            L.append("- на %s: %s у x %d, z %d — %d блоков" % (SIDES_RU[k][0], kind, x, z, dist))
    return "\n".join(L)


def _hchar(d):
    if d >= 0:
        return str(min(d, 9))
    return "abcdefghi"[min(-d, 9) - 1]


def terrain_text(ground, surface, box, h0):
    """Two grids: heights against h0 (0–9 up, a–i down: a = -1), the surface (~ water, T tree, B built, # rock, . soil)."""
    x1, z1, x2, z2 = box
    rows_h, rows_s, unknown = [], [], 0
    for z in range(z1, z2 + 1):
        rh, rs = [], []
        for x in range(x1, x2 + 1):
            g = ground(x, z)
            s = surface(x, z)
            if g is None:
                rh.append("?")
                unknown += 1
            else:
                rh.append(_hchar(g - h0))
            rs.append({"~": "~", "L": "~", "T": "T", "B": "B", "#": "#", "C": "B", "F": "B", "_": "~", ":": ":",
                       ",": ","}.get(s, "."))
        rows_h.append("".join(rh))
        rows_s.append("".join(rs))
    flat_h = len(set("".join(rows_h))) == 1
    flat_s = len(set("".join(rows_s))) == 1
    out = ["Местность: квадрат x %d…%d, z %d…%d (север — вверх, строка = z, символ = x). Высота земли против %d:" % (
        x1, x2, z1, z2, h0)]
    if flat_h and flat_s:
        out.append("  вся площадь ровная: земля на %d (%s), поверхность «%s»" % (
            h0, "неизвестно" if rows_h[0][0] == "?" else "0", rows_s[0][0]))
        return "\n".join(out)
    hdr = "".join(str((x // 10) % 10) if x % 10 == 0 else " " for x in range(x1, x2 + 1))
    out.append("       " + hdr)
    for z, r in zip(range(z1, z2 + 1), rows_h):
        out.append("  %5d %s" % (z, r))
    if not flat_s:
        out.append("Поверхность (~ вода, T дерево, B постройка, # камень, : песок, , гравий, . земля/трава):")
        for z, r in zip(range(z1, z2 + 1), rows_s):
            out.append("  %5d %s" % (z, r))
    if unknown:
        out.append("(? — не снято: %d клеток)" % unknown)
    return "\n".join(out)


def obtainable(data, vid, cfg, b=None):
    """What the village has or can get: woods, rocks, clays, roofing, metal, light — from its style, its look round
    (landSeen, woodSeen), its stores; the config's «can» overrides (the polygon)."""
    if cfg.get("can"):
        return dict(cfg["can"])
    b = b or _board(data)
    pl = _place(b, vid)
    st = pl.get("style") or {}
    woods, rocks, clays = set(), set(), set()
    if pl.get("wood"):
        woods.add(pl["wood"])
    for k in ("walls", "floor", "foundation", "roof"):
        p = st.get(k)
        if isinstance(p, dict) and p.get("material"):
            (rocks if p.get("kind") in ("cobble", "cobblestone", "stonebricks") else woods).add(p["material"])
    if st.get("rock"):
        rocks.add(st["rock"])
    if st.get("clay"):
        clays.add(st["clay"])
    land = pl.get("landSeen") or {}
    woods |= {k for k, n in (land.get("trees") or {}).items() if n}
    woods |= {k for k, n in ((pl.get("woodSeen") or {}).get("counts") or {}).items() if n}
    rocks |= {k for k, n in (land.get("rock") or {}).items() if n}
    clays |= {k for k, n in (land.get("clay") or {}).items() if n}
    have = store_totals(data, vid)
    metal = light = False
    for code in have:
        m = re.match(r"^(log-placed|log-grown|planks|plank|debarkedlog)-([a-z]+)", code)
        if m:
            woods.add(m.group(2))
        m = re.match(r"^(stone|cobblestone|rock|stonebricks)-([a-z]+)", code)
        if m:
            rocks.add(m.group(2))
        m = re.match(r"^clay-([a-z]+)", code)
        if m:
            clays.add(m.group(1))
        metal = metal or code.startswith(("lantern", "ingot-copper", "ingot-tinbronze", "ingot-iron"))
        light = light or code.startswith(("lantern", "torch-basic-lit", "torch-", "torchholder"))
    roofing = {"thatch", "sod"} | {("%sclay" % {"blue": "gray"}.get(c, c)) for c in clays} | woods
    if "slate" in rocks:
        roofing.add("slate")
    return {"woods": sorted(woods), "rocks": sorted(rocks), "clays": sorted(clays), "roofing": sorted(roofing),
            "metal": metal or any(c.startswith("lantern") for c in have), "light": light or metal}


def store_totals(data, vid):
    """{code: n} in the village's stores (the census's area of the village) — building things and the rest."""
    c = _read(os.path.join(data, "claudebots", "stores.json"), {}) or {}
    key = "village-%s" % vid if vkey(vid) != "base" else None
    tot = {}
    for a in c.get("areas") or []:
        if key and a.get("key") != key:
            continue
        for s in a.get("stores") or []:
            for code, n in (s.get("items") or {}).items():
                tot[code] = tot.get(code, 0) + int(n or 0)
    return tot


def bag_of(data, bid):
    st = _read(os.path.join(data, "claudebots", str(bid), "state.json"), {}) or {}
    have = {}
    for i in ((st.get("bot") or {}).get("bag") or []):
        if i.get("code"):
            have[i["code"]] = have.get(i["code"], 0) + int(i.get("n") or 1)
    return have


def _plan_summary(plan):
    if not plan:
        return ""
    door = (plan.get("door") or {}).get("side")
    mats = {}
    for c in plan.get("cells") or []:
        k = re.sub(r"-(ud|we|ns|north|south|east|west|free)(-.*)?$", "", c[3])
        mats[k] = mats.get(k, 0) + 1
    top = ", ".join("%s×%d" % kv for kv in sorted(mats.items(), key=lambda kv: -kv[1])[:5])
    return "%s %s, дверь %s, крыша %s; %s" % (plan.get("kind"), "×".join(str(v) for v in plan.get("size") or []),
                                              door or "—", plan.get("shape") or "—", top)


# ---- free sites, counted by code (23.11.2026) ----
# «Проба» r4-24639, six paid rounds: the model reads the place off a 96×96 map of height letters and misses — a door over
# the ground, a box a block into a firing ground, a hill 7 high called «ровное место». What stands where and how high the
# land lies is plain arithmetic: the case file names the places a building of a usual size fits, with the earth each asks.
SITE_SIZES = ((7, 6), (9, 7), (10, 8), (8, 10), (12, 9), (9, 12), (14, 10), (10, 14))   # the main mass, x × z
SITES_PER_SIZE = 2
SITES_R = 44                # blocks from the centre a site is looked for


def _memo2(fn):
    """fn(x, z) read once per column (the land of one case file does not change while it is checked)."""
    seen = {}

    def get(x, z):
        k = (x, z)
        if k not in seen:
            seen[k] = fn(x, z)
        return seen[k]
    return get


def free_sites(ground, surface, obstacles, zones, roads, box, center, sizes=SITE_SIZES, per=SITES_PER_SIZE):
    """[{"size": [w, d], "site": [x, z], "ground": [min, max], "dist", "y", "cut", "fill"}] — for each size the nearest
    places to the centre where the mass with its eaves (a block round it) stands clear: a block of air to every building
    and order, off the zones (a levelling aside), the roads and the water, on land that is seen; and the earth its
    levelling would move (prep_site: y the floor, 0 and 0 — it lies flat). A place whose levelling is too much is left out."""
    seen_g, wild = {}, ground

    def ground(x, z):                       # (a column read once: the levellings below ask the same ones many times)
        k = (x, z)
        if k not in seen_g:
            seen_g[k] = wild(x, z)
        return seen_g[k]
    x0, z0 = max(box[0], center[0] - SITES_R), max(box[1], center[1] - SITES_R)
    x1, z1 = min(box[2], center[0] + SITES_R), min(box[3], center[1] + SITES_R)
    w, d = x1 - x0 + 1, z1 - z0 + 1
    if w < 8 or d < 8:
        return []
    g = [[ground(x0 + i, z0 + j) for j in range(d)] for i in range(w)]
    bad = [[1 if g[i][j] is None else 0 for j in range(d)] for i in range(w)]

    def mark(bx, grow):
        for i in range(max(0, bx[0] - grow - x0), min(w - 1, bx[2] + grow - x0) + 1):
            for j in range(max(0, bx[1] - grow - z0), min(d - 1, bx[3] + grow - z0) + 1):
                bad[i][j] = 1
    for o in obstacles or []:
        mark(o["box"], 1)                   # (the gap of a block archcheck asks: overlap_building)
    for z in zones or []:
        if not (z.get("dig") or z.get("kind") == "dig"):
            mark(z["box"], 0)
    for i in range(w):
        for j in range(d):
            if bad[i][j]:
                continue
            if surface and surface(x0 + i, z0 + j) in ("~", "L"):
                bad[i][j] = 1
                continue
            for r in roads or []:
                dist = archcheck._poly_dist((x0 + i + 0.5, z0 + j + 0.5), r.get("points") or [])
                if dist is not None and dist < float(r.get("width") or 3) / 2.0 + 0.5:
                    bad[i][j] = 1
                    break
    # (sums of bad over rectangles: a place is free when its rectangle holds none)
    acc = [[0] * (d + 1) for _ in range(w + 1)]
    for i in range(w):
        row, up, cur = bad[i], acc[i], acc[i + 1]
        run = 0
        for j in range(d):
            run += row[j]
            cur[j + 1] = up[j + 1] + run
    out = []
    for mw, md in sizes:
        fw, fd = mw + 2, md + 2             # (the eaves: a block round the mass — the plan's box)
        found = []
        for i in range(0, w - fw + 1):
            for j in range(0, d - fd + 1):
                if acc[i + fw][j + fd] - acc[i][j + fd] - acc[i + fw][j] + acc[i][j]:
                    continue
                hs = [g[a][b] for a in range(i, i + fw) for b in range(j, j + fd)]
                lo, hi = min(hs), max(hs)
                dist = math.hypot(x0 + i + fw / 2.0 - center[0], z0 + j + fd / 2.0 - center[1])
                found.append((dist + 6 * (hi - lo), i, j, lo, hi, dist))
        found.sort()
        took = []
        for _, i, j, lo, hi, dist in found[:60]:        # (the nearest and flattest; the rest are farther or steeper)
            if len(took) >= per:
                break
            if any(abs(i - a) < fw and abs(j - b) < fd for a, b in took):
                continue                    # (the same spot a step aside: not another choice)
            # The door's side: the way before it is levelled with the site (or lies flat already) and stands clear too.
            fx, fz = x0 + i, z0 + j
            best = None
            for side, at in (("south", [fx + fw // 2, 0, fz + fd - 2]), ("north", [fx + fw // 2, 0, fz + 1]),
                             ("east", [fx + fw - 2, 0, fz + fd // 2]), ("west", [fx + 1, 0, fz + fd // 2])):
                pseudo = {"box": [fx, 0, fz, fx + fw - 1, 0, fz + fd - 1], "door": {"at": at, "side": side}}
                y = prep_pick(ground, pseudo)
                if y is None:
                    continue
                prep, _ = prep_site(ground, pseudo, y)
                r = prep["rect"]
                if r[0] < x0 or r[1] < z0 or r[2] > x1 or r[3] > z1:
                    continue
                a0, b0, a1, b1 = r[0] - x0, r[1] - z0, r[2] - x0 + 1, r[3] - z0 + 1
                if (prep["cut"] or prep["fill"]) and acc[a1][b1] - acc[a0][b1] - acc[a1][b0] + acc[a0][b0]:
                    continue                # (its levelling would reach a neighbour)
                if (prep["cutDeep"] > PREP_CUT_DEEP or prep["fillDeep"] > PREP_FILL_DEEP
                        or prep["fill"] > prep["cut"] + PREP_FILL_SPARE
                        or prep["cut"] + prep["fill"] > PREP_CELLS * 0.8):
                    continue
                work = prep["cut"] + prep["fill"]
                if best is None or work < best[0] - 8:
                    best = (work, y, prep, [side])
                elif abs(work - best[0]) <= 8:
                    best[3].append(side)
            if best is None:
                continue
            row = {"size": [mw, md], "site": [fx + 1, fz + 1], "ground": [lo, hi], "dist": int(round(dist)),
                   "y": best[1], "cut": best[2]["cut"], "fill": best[2]["fill"], "doors": best[3]}
            took.append((i, j))
            out.append(row)
    return out


def free_sites_text(rows):
    L = ["# Свободные места под постройку (посчитаны кодом по снимку местности)",
         "Каждое стоит чисто: блок воздуха до построек и заказов, вне зон, дорог и воды. `site` — северо-западный угол "
         "первого корпуса (свесы крыши и блок вокруг учтены); размер — корпус по x × по z; «дверь» — стороны, с которых "
         "подход ровный или выравнивается вместе с местом (числа земли — для них). Бери место отсюда; своё по карте "
         "высот — только если ни одно не годится по смыслу, и тогда проверь соседей по списку выше."]
    if not rows:
        L.append("(свободных мест под обычные размеры рядом с центром не нашлось — корпус меньше, два этажа или место дальше)")
    for r in rows:
        land = "земля ровная, %d — пол на %d" % (r["ground"][0], r["y"]) if not (r["cut"] or r["fill"]) else (
            "земля %d–%d — выровнять (site.prepare \"level\", y %d): срезать ~%d, подсыпать ~%d"
            % (r["ground"][0], r["ground"][1], r["y"], r["cut"], r["fill"]))
        doors = ", ".join({"north": "n", "south": "s", "east": "e", "west": "w"}[d] for d in r.get("doors") or [])
        L.append("- корпус до %d×%d: site x %d, z %d — до центра %d; %s%s" % (
            r["size"][0], r["size"][1], r["site"][0], r["site"][1], r["dist"], land, "; дверь: " + doors if doors else ""))
    return "\n".join(L)


def brief(data, req, cfg=None):
    """(text, env) — the case file for the model, and what archcheck needs."""
    cfg = cfg or config(data, req["vid"])
    vid = vid_of(req["vid"])
    b = _board(data)
    pl = _place(b, vid if vid is not None else "base")
    name = pl.get("name") or ("база игрока" if vid is None else str(vid))
    center = cfg.get("center") or pl.get("center") or (pl.get("spot") or [None, None, None])[::2] or None
    if not center or center[0] is None:
        center = (pl.get("baseSpot") or [0, 0, 0])[::2]
    center = [int(center[0]), int(center[-1])]
    ground, surface, how = terrain_provider(data, vid, cfg)
    sites = dig_sites(data)
    ground = levelled(ground, sites)        # (a levelling's ground at its level: the land as the village is making it)
    ground = _memo2(ground)                 # (the checks and settle() ask the same columns over and over)
    h0 = ground(*center)
    if h0 is None:
        h0 = int(cfg.get("y0", 110)) - 1
    lay = layout(data, vid)
    obstacles, zones, roads = surroundings(data, vid, skip_project=req.get("project"))
    # The square: the centre, widened to the layout's plots and what stands near.
    xs, zs = [center[0] - RADIUS, center[0] + RADIUS], [center[1] - RADIUS, center[1] + RADIUS]
    for p in lay.get("plots") or []:
        bx = p.get("box") or []
        if len(bx) == 4:
            xs += [bx[0] - 8, bx[2] + 8]
            zs += [bx[1] - 8, bx[3] + 8]
    box = [min(xs), min(zs), max(xs), max(zs)]
    if box[2] - box[0] + 1 > MAX_SIDE:
        box[0], box[2] = center[0] - MAX_SIDE // 2, center[0] + MAX_SIDE // 2 - 1
    if box[3] - box[1] + 1 > MAX_SIDE:
        box[1], box[3] = center[1] - MAX_SIDE // 2, center[1] + MAX_SIDE // 2 - 1
    waters = nearest_water(surface, center)
    water = water_for(waters, req.get("text")) if BY_WATER.search(req.get("text") or "") else None
    if water:
        # the square reaches the water and a little into it; past MAX_SIDE it slides toward the water, the village's
        # far side given up first
        wx, wz = water[0], water[1]
        for i, w in ((0, wx), (1, wz)):
            lo, hi = box[i], box[i + 2]
            if w - 8 < lo:
                lo = w - 8
                hi = min(hi, lo + MAX_SIDE - 1)
            elif w + 8 > hi:
                hi = w + 8
                lo = max(lo, hi - MAX_SIDE + 1)
            box[i], box[i + 2] = lo, hi

    def near(o):
        bx = o["box"]
        return not (bx[2] < box[0] or bx[0] > box[2] or bx[3] < box[1] or bx[1] > box[3])
    obstacles = [o for o in obstacles if near(o)]
    zones = [z for z in zones if near(z)]
    can = obtainable(data, vid, cfg, b)
    L = []
    L.append("# Заявка %s" % req["id"])
    who = req.get("byName") or req.get("by") or ("админ (через разговор)" if req.get("origin") == "admin-chat" else "доска")
    L.append("Просит: %s%s. Что: «%s»." % (who, " для %s" % req["for"] if req.get("for") else "", req["text"]))
    if req.get("project"):
        p = next((p for p in pl.get("projects") or [] if p.get("id") == req["project"]), None)
        if p:
            L.append("Это заказ доски №%s «%s» (%s): %s" % (p["id"], p.get("title"), p.get("kind"), p.get("why") or ""))
    if req.get("note"):
        L.append("Пояснение к заявке: %s" % req["note"])
    if req.get("kind") and req["kind"] in WORKS_KINDS:
        L.append("Вид заявки: %s — не здание: ответь работами (`works`, раздел «All the village's construction is yours»)."
                 % WORKS_KINDS[req["kind"]])
    # 22.11.2026: окно разговора со старостой — the admin's reference pictures and the village's vision
    refs = ref_paths(data, req)
    if refs:
        L.append("")
        L.append("# Образец")
        L.append("Админ приложил картинку-образец (%d шт.; в первом ходе она перед тобой, в следующих — опирайся на заявку "
                 "и свой прошлый ответ). Возьми с неё облик: форму, пропорции, крышу, материалы, ярусы — насколько позволяют "
                 "блоки, доступные деревне материалы и правила ниже (второй этаж с лестницей внутри — можно). Чего повторить "
                 "нельзя (террасы в склоне, части на разной высоте земли, сваи, мостки, лестницы между уровнями земли, "
                 "чего нет в материалах) — не выдумывай обходом, а назови в `notes` ответа (верхний уровень JSON): что не повторено и почему."
                 % len(refs))
    if vid is not None:
        try:
            import village_elder
            vis = village_elder.vision(data, vid)
        except Exception:      # noqa: BLE001 — no vision known: the brief without it
            vis = None
        if vis and vis.get("text"):
            L.append("")
            L.append("# Замысел деревни (наказ админа)")
            L.append(vis["text"])
            L.append("Постройка должна вести деревню к этому замыслу, насколько позволяют правила; что из замысла пока "
                     "недоступно — скажи в `notes` ответа (верхний уровень JSON).")
    L.append("")
    L.append("# Деревня «%s»" % name)
    L.append("Центр %d, %d (земля %d).%s" % (center[0], center[1], h0, " Точка старосты %s." % pl.get("spot") if pl.get("spot") else ""))
    members = [(k, m) for k, m in (b.get("members") or {}).items()
               if (str(m.get("village")) == str(vid) if vid is not None else not m.get("village"))]
    if members:
        L.append("Жители: " + "; ".join("%s%s" % (m.get("name") or k, " (дом %s)" % m["home"] if m.get("home") else " (без дома)")
                                       for k, m in members[:20]))
    st = pl.get("style") or {}
    if st:
        L.append("Стиль доски: %s" % json.dumps({k: st[k] for k in st if k not in ("by", "at")}, ensure_ascii=False))
    bk = book(data, vid if vid is not None else "base").strip()
    L.append("Книга стиля архитектора:\n" + (bk if bk else "(пусто: это первое здание — задай стиль деревни)"))
    step = ladder_step(pl)
    if step:
        L.append("Ступень развития деревни: %s. Строй из того, что она уже может (раздел «Материалы»: ЕСТЬ и МОЖНО СДЕЛАТЬ); "
                 "лучшее, чего пока нельзя, — в `upgrades` на потом." % step)
    others = other_designs(data, vid, req)
    if others:
        L.append("Что уже нарисовано в других деревнях (их облик не повторяй — эта деревня своя: своё место, земля, "
                 "материалы, люди):\n" + "\n".join("- " + o for o in others))
    L.append("")
    L.append("# Разметка деревни (layout.json)")
    L.append(json.dumps(lay, ensure_ascii=False) if (lay.get("streets") or lay.get("plots")) else
             "(разметки нет: проложи улицу, площадь и участки)")
    L.append("")
    L.append("# Постройки и занятое вокруг (x1, z1, x2, z2)")
    neighbour_designs, recent_techniques = [], []
    for o in obstacles[:40]:
        line = "- %s [%s]%s" % (o["name"], ", ".join(str(v) for v in o["box"]), " — " + o["kind"] if o.get("kind") else "")
        # Its look in a few words (kind, size, roof, masses): the next building is drawn to differ from its neighbours.
        if o.get("plan"):
            folder = plans_folder(data, o.get("owner") if str(o.get("owner") or "").isdigit() else None)                 if str(o.get("owner") or "").isdigit() else None
            pl_ = _read(os.path.join(vdir(data, vid if vid is not None else "base"), "plans", o["plan"] + ".json")) or                 (_read(os.path.join(folder, o["plan"] + ".json")) if folder else None)
            if pl_:
                neighbour_designs.append(pl_.get("designSpec") or pl_)
                recent_techniques += (pl_.get("knowledge") or {}).get("ids", [])
                line += " — %s%s" % (_plan_summary(pl_), "; корпуса: " + ", ".join(
                    "%s %s %s" % (m.get("kind"), m.get("shape") or "", "с крыльцом" if m.get("porch") == "yes" else "")
                    for m in pl_.get("masses") or []) if pl_.get("masses") else "")
        L.append(line)
    if not obstacles:
        L.append("- ничего")
    digs, seen = [], set()
    for z in zones:
        if z.get("dig") and z["name"] not in seen:
            seen.add(z["name"])
            digs.append(z)
    for z in [z for z in zones if not z.get("dig")][:20]:
        L.append("- зона «%s» (%s) [%s]" % (z["name"], z.get("kind"), ", ".join(str(v) for v in z["box"])))
    for z in digs[:10]:
        boxes = [o["box"] for o in zones if o.get("dig") and o["name"] == z["name"]]
        bb = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
        L.append("- раскопка «%s» [%s]%s — НЕ помеха: ровная площадка под стройку%s; высоты местности ниже уже даны "
                 "такими, какой она станет" % (z["name"], ", ".join(str(v) for v in bb),
                                               " (%s)" % LEVEL_STATES_RU.get(z.get("state"), z.get("state")) if z.get("state") else "",
                                               " на высоте %d (пол постройки на %d)" % (z["level"], z["level"]) if z.get("level") is not None else ""))
    for r in roads[:10]:
        L.append("- дорога «%s» шириной %s: %s" % (r["name"], r.get("width"), r["points"][:12]))
    L.append("")
    L.append("# " + how)
    L.append(terrain_text(ground, surface, box, h0))
    L.append(water_text(waters, center))
    L.append("")
    try:
        L.append(free_sites_text(free_sites(ground, surface, obstacles, zones, roads, box, center)))
        L.append("")
    except Exception as ex:      # noqa: BLE001 — the case file without the list: the height map is there
        L.append("# Свободные места: не посчитаны (%s)" % str(ex)[:120])
        L.append("")
    L.append("# Материалы")
    L.append("Деревня может взять: дерево %s; камень %s; глина %s; кровля %s; металл (фонари) %s; свет %s." % (
        ", ".join(can.get("woods") or []) or "—", ", ".join(can.get("rocks") or []) or "—",
        ", ".join(can.get("clays") or []) or "—", ", ".join(can.get("roofing") or []) or "—",
        "есть" if can.get("metal") else "нет", "есть" if can.get("light") else "нет"))
    import archmake
    make = archmake.village(data, vid, can)
    L.append("Что деревня может (инструменты, станки, земля вокруг):")
    L += ["  " + x for x in make.lines()]
    try:                    # architect v2 (23.11.2026): the game's finish and decor, as the village can have them
        import archcatalog
        decor = archcatalog.decor_lines(lambda c: make.status(c)[:2], limit=60,
                                        prefer=list(can.get("woods") or []) + list(can.get("rocks") or []))
        if decor:
            L.append("")
            L.append("# Отделка и декор (блоки игры: как стоит; есть / можно сделать / нельзя пока)")
            L += ["  " + x for x in decor]
    except Exception:      # noqa: BLE001 — the case file without it
        pass
    tot = {k: v for k, v in store_totals(data, vid).items() if BUILD_RX.match(k)}
    if tot:
        L.append("На складах: " + ", ".join("%s %d" % kv for kv in sorted(tot.items(), key=lambda kv: -kv[1])[:30]))
    if str(req.get("by") or "").isdigit():
        bag = {k: v for k, v in bag_of(data, req["by"]).items() if BUILD_RX.match(k)}
        if bag:
            L.append("В сумке у просящего: " + ", ".join("%s %d" % kv for kv in sorted(bag.items(), key=lambda kv: -kv[1])[:20]))
    L.append("")
    if req.get("requirements"):
        L.append(archrequirements.words(req["requirements"]))
    # Include the measured terrain in retrieval, not only words in the request.
    heights = [ground(x, z) for x in range(box[0], box[2]+1, 8) for z in range(box[1], box[3]+1, 8)]
    heights = [h for h in heights if h is not None]
    context = req["text"] + (" склон" if heights and max(heights)-min(heights) >= 3 else "")
    knowledge_text, knowledge = archknowledge.case(context, req["id"], vdir(data, req["vid"]), recent_techniques)
    L.append(knowledge_text)
    L.append("Ответь одним JSON по схеме из инструкции.")
    known = [ground(x, z) is not None for x in range(box[0], box[2] + 1, 4) for z in range(box[1], box[3] + 1, 4)]
    env = {"ground": ground, "surface": surface, "obstacles": obstacles, "zones": zones, "roads": roads, "can": can, "make": make,
           "unknown": 1.0 - (sum(known) / float(len(known))) if known else 1.0, "flat": "полигон" in how,
           "center": center, "h0": h0, "box": box, "knowledge": knowledge, "neighbourDesigns": neighbour_designs,
           "requirements": req.get("requirements") or {}}
    return "\n".join(L), env


# ---- the call ----

def find_cli():
    import brains
    return brains.find_claude()


def ask(data, model, prompt, cwd=None, cli=None, budget=RUN_BUDGET, timeout=RUN_TIMEOUT, system=None, images=None):
    """The model once, as the overseer's watch call: no tools, one turn. (out dict, seconds)."""
    cli = cli or os.environ.get("ARCHITECT_CLI") or find_cli()
    if not cli:
        raise RuntimeError("не найден claude.exe (CLAUDE_CLI, PATH или приложение Claude)")
    argv = [sys.executable, cli] if str(cli).lower().endswith(".py") else [str(cli)]
    cmd = argv + ["-p", "--model", model, "--output-format", "json", "--tools", "", "--permission-mode", "dontAsk",
                  "--system-prompt-file", system or SYSTEM_FILE, "--max-turns", "1", "--no-session-persistence",
                  "--strict-mcp-config", "--disable-slash-commands", "--max-budget-usd", "%g" % budget]
    payload = prompt
    if images:
        if len(images) > 2:
            raise ValueError("архитектор: не больше двух изображений за ход")
        content = [{"type": "text", "text": prompt}]
        for path in images:
            with open(path, "rb") as f:
                raw = f.read(5 * 1024 * 1024 + 1)
            if len(raw) > 5 * 1024 * 1024 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("архитектор: ожидается PNG до 5 МБ")
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                       "data": base64.b64encode(raw).decode("ascii")}})
        cmd[cmd.index("--output-format") + 1] = "stream-json"
        cmd += ["--input-format", "stream-json", "--verbose"]
        payload = json.dumps({"type": "user", "message": {"role": "user", "content": content}}, ensure_ascii=False) + "\n"
    import brains
    import claude_accounts
    cwd = cwd or root(data)
    os.makedirs(cwd, exist_ok=True)
    t0 = time.time()
    r = claude_accounts.run_cli(cmd, input=payload, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                cwd=cwd, env=claude_accounts.env(data, brains.clean_env()), timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if "limit" in (r.stdout or "") and "resets" in (r.stdout or "") and not _switched.get("on"):
        # The subscription's limit: the other profile once, as the residents' brains do (claude_accounts.limited).
        reset = brains.limit_reset(r.stdout)
        acct = claude_accounts.active(data)["name"]
        if reset and claude_accounts.limited(data, acct, reset, argv[0]) != acct:
            _switched["on"] = True
            try:
                return ask(data, model, prompt, cwd=cwd, cli=cli, budget=budget, timeout=timeout, system=system, images=images)
            finally:
                _switched["on"] = False
    try:
        out = claude_accounts.cli_json(r.stdout)
        if not isinstance(out, dict):
            raise ValueError
    except ValueError:
        out = {"is_error": True, "result": (r.stdout or r.stderr or "no answer").strip()[-800:]}
    return out, time.time() - t0


_switched = {"on": False}


def parse(text):
    """The JSON object of the answer (```json fences and words round it skipped)."""
    t = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("в ответе нет JSON")
    return json.loads(t[i:j + 1])


def _tokens(out):
    u = out.get("usage") or {}
    return {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                            "cache_creation_input_tokens")}


# ---- the layout ----

def check_layout(old, new, obstacles):
    """Defects of the layout the answer gives: taken or built plots kept, plots apart from each other and from what
    stands (their own building aside), streets not through buildings."""
    out = []
    plots = new.get("plots") or []
    by_id = {p.get("id"): p for p in plots}
    for p in old.get("plots") or []:
        if p.get("state") in ("taken", "built"):
            q = by_id.get(p.get("id"))
            if not q or list(q.get("box") or []) != list(p.get("box") or []):
                out.append({"code": "layout_plot_moved", "msg": "участок %s (%s) занят — его нельзя менять или убирать"
                            % (p.get("id"), p.get("for") or p.get("use"))})
            elif q.get("state") not in ("taken", "built"):
                out.append({"code": "layout_plot_freed", "msg": "занятый участок %s нельзя объявлять свободным" % p.get("id")})
    protected = {f.get("id"): f for f in new.get("features") or []}
    for f in old.get("features") or []:
        if f.get("protect"):
            q = protected.get(f.get("id"))
            if not q or not q.get("protect") or q.get("boxes") != f.get("boxes"):
                out.append({"code": "layout_protected_area_changed",
                            "msg": "сохранить охраняемую площадку/проход %s и её границы" % f.get("id")})
    for i, p in enumerate(plots):
        bx = p.get("box")
        if not (isinstance(bx, list) and len(bx) == 4 and all(isinstance(v, (int, float)) for v in bx)):
            out.append({"code": "layout_bad_plot", "msg": "участок %s: box [x1,z1,x2,z2]" % p.get("id")})
            continue
        for q in plots[i + 1:]:
            qb = q.get("box")
            if isinstance(qb, list) and len(qb) == 4 and archcheck._box_hit(_box2(bx), _box2(qb), 0):
                out.append({"code": "layout_plots_overlap", "msg": "участки %s и %s накладываются" % (p.get("id"), q.get("id"))})
        if p.get("state") == "free":
            for o in obstacles:
                if archcheck._box_hit(_box2(bx), o["box"], 0):
                    out.append({"code": "layout_plot_on_building", "msg": "свободный участок %s на «%s»" % (p.get("id"), o["name"])})
                    break
    for s in new.get("streets") or []:
        pts = s.get("points") or []
        w = float(s.get("width") or 3)
        for o in obstacles:
            if o.get("allowsStreet"):
                continue
            bx = o["box"]
            hit = any(archcheck._poly_dist((x + 0.5, z + 0.5), pts) < w / 2.0
                      for x in range(int(bx[0]), int(bx[2]) + 1) for z in range(int(bx[1]), int(bx[3]) + 1)) if pts else False
            if hit:
                out.append({"code": "street_through_building", "msg": "улица %s проходит через «%s»" % (s.get("id"), o["name"])})
    return out


# ---- a street bent round what stands on it (27.11.2026) ----
# «Проба», village 1: the village's cellar (routine.cellar_work) was dug on the architect's main street 45 seconds before
# the layout was saved; from then on every drawing failed «street_through_building» — five store requests, fifteen paid
# rounds — though no answer ever touched the street (the model is not to blame and does not move streets), and the
# street's road orders stood refused by the game's road guard («road intersects building Погреб»). A street that
# crosses a building standing is bent round it by code: the crossing part goes round with few turns, kept clear of the
# taken plots; the rest of the street stays as it was; handoff (streets_to_roads) orders the new sections and drops the
# old ones not begun.
BEND_MARGIN = 16                    # blocks round the street the way round may go
BEND_TURN = 6                       # a turn costs as much as that many blocks of way (few turns: a street, not stairs)
BEND_OFF = 0.5                      # a block of way costs this much more for each block it lies off the street's old line
                                    # (the street goes round the building where it stands, not from its first point)
BEND_CELLS = 40000                  # the search's bound


def _hit_rects(o):
    return not o.get("allowsStreet") and isinstance(o.get("box"), (list, tuple)) and len(o["box"]) == 4


def _rect_clear(x, z, r, width):
    """Whether a street point (x, z) of that width keeps off the box r [x1, z1, x2, z2]: half the width off every cell
    centre (check_layout's rule) and outside the box widened by width // 2 (the road order's guard: roadwork.village_road
    refuses a line that touches a building so widened)."""
    pad = int(width) // 2
    if r[0] - pad <= x <= r[2] + pad and r[1] - pad <= z <= r[3] + pad:
        return False
    dx = max(r[0] + 0.5 - x, 0.0, x - (r[2] + 0.5))
    dz = max(r[1] + 0.5 - z, 0.0, z - (r[3] + 0.5))
    return math.hypot(dx, dz) >= width / 2.0


def _seg_clear(a, b, rects, width):
    """Whether the street's segment a → b keeps off the boxes by both rules of _rect_clear."""
    import walking
    half, pad = width / 2.0, int(width) // 2
    for r in rects:
        if not (min(a[0], b[0]) - half - 1 <= r[2] and r[0] <= max(a[0], b[0]) + half + 1
                and min(a[1], b[1]) - half - 1 <= r[3] and r[1] <= max(a[1], b[1]) + half + 1):
            continue
        if walking.intersects(a, b, r, padding=pad):
            return False
        for x in range(int(r[0]), int(r[2]) + 1):
            for z in range(int(r[1]), int(r[3]) + 1):
                if archcheck._seg_dist((x + 0.5, z + 0.5), a, b) < half:
                    return False
    return True


def _way_round(a, b, rects, width, bound):
    """[[x, z], ...] from a to b on the grid, keeping that street's width off the boxes, with the fewest turns for its length; None."""
    import heapq
    x0, z0, x1, z1 = bound
    if not all(_rect_clear(a[0], a[1], r, width) for r in rects) or not all(_rect_clear(b[0], b[1], r, width) for r in rects):
        return None
    free = {}

    def ok(x, z):
        k = (x, z)
        if k not in free:
            free[k] = x0 <= x <= x1 and z0 <= z <= z1 and all(_rect_clear(x, z, r, width) for r in rects)
        return free[k]
    dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
    start, goal = (a[0], a[1]), (b[0], b[1])
    queue = [(abs(goal[0] - start[0]) + abs(goal[1] - start[1]), 0, start, -1)]
    cost, prev = {(start, -1): 0}, {}
    while queue and len(cost) <= BEND_CELLS:
        _, c, at, d = heapq.heappop(queue)
        if c != cost.get((at, d)):
            continue
        if at == goal:
            way, k = [list(at)], (at, d)
            while k in prev:
                k = prev[k]
                way.append(list(k[0]))
            way.reverse()
            out = [way[0]]
            for i in range(1, len(way) - 1):
                p, q, n = way[i - 1], way[i], way[i + 1]
                if (q[0] - p[0], q[1] - p[1]) != (n[0] - q[0], n[1] - q[1]):
                    out.append(q)
            out.append(way[-1])
            return out
        for nd, (dx, dz) in enumerate(dirs):
            nxt = (at[0] + dx, at[1] + dz)
            if not ok(*nxt):
                continue
            nc = c + 1 + BEND_OFF * archcheck._seg_dist(nxt, start, goal) + (BEND_TURN if d not in (-1, nd) else 0)
            if nc < cost.get((nxt, nd), float("inf")):
                cost[(nxt, nd)], prev[(nxt, nd)] = nc, (at, d)
                heapq.heappush(queue, (nc + abs(goal[0] - nxt[0]) + abs(goal[1] - nxt[1]), nc, nxt, nd))
    return None


def _bend_one(pts, width, rects):
    """The street's points bent round the boxes, or None (an end of it inside one, or no way round)."""
    if len(pts) < 2:
        return None
    kept = [pts[0]] + [p for p in pts[1:-1] if all(_rect_clear(p[0], p[1], r, width) for r in rects)] + [pts[-1]]
    xs = [p[0] for p in pts]
    zs = [p[1] for p in pts]
    bound = (min(xs) - BEND_MARGIN, min(zs) - BEND_MARGIN, max(xs) + BEND_MARGIN, max(zs) + BEND_MARGIN)
    out = [kept[0]]
    for a, b in zip(kept, kept[1:]):
        if _seg_clear(a, b, rects, width):
            part = [a, b]
        else:
            part = _way_round(a, b, rects, width, bound)
            if not part:
                return None
        out += [list(p) for p in part[1:]]
    return out


def bend_streets(lay, obstacles):
    """Streets of `lay` that cross a building standing (the check's rule) bent round it in place: (ids of the streets bent,
    warnings). A street with an end inside a building, or no way round, stays as it is — check_layout says so."""
    bent, notes = [], []
    hard = [o for o in obstacles or [] if _hit_rects(o)]
    plots = [p.get("box") for p in lay.get("plots") or []
             if p.get("state") in ("taken", "built") and isinstance(p.get("box"), list) and len(p["box"]) == 4]
    # (copies: the merged layout shares its street rows with the village's own — the old must stay as it was for
    # streets_to_roads to see the change)
    streets = [dict(s) if isinstance(s, dict) else s for s in lay.get("streets") or []]
    for s in streets:
        if not isinstance(s, dict):
            continue
        pts = _pts(s)
        width = float(s.get("width") or 3)
        on = [o for o in hard if check_layout({}, {"streets": [s]}, [o])]
        if not pts or not on:
            continue
        rects = [list(o["box"]) for o in hard]
        new = None
        for extra in (plots, []):           # (kept clear of the taken plots too; if that cannot be, of the buildings only)
            new = _bend_one(pts, width, rects + [list(b) for b in extra])
            if new and not check_layout({}, {"streets": [dict(s, points=new)]}, hard):
                break
            new = None
        if not new:
            continue
        s["points"] = new
        s.pop("roads", None)            # (its orders follow the new line at handoff: streets_to_roads)
        bent.append(s.get("id"))
        notes.append("улица %s шла через %s — код повёл её в обход: %s" % (
            s.get("id"), ", ".join("«%s»" % o["name"] for o in on),
            " → ".join("%d,%d" % (p[0], p[1]) for p in new)))
    if bent:
        lay["streets"] = streets
    return bent, notes


# ---- one request ----

def _log_call(data, rec):
    os.makedirs(root(data), exist_ok=True)
    with _lock:
        jsonio.append_line(os.path.join(root(data), "log.jsonl"), rec)


def merge_survey_layout(old, proposal):
    """The layout after an answer: the village's own with what the answer adds or changes laid over it. The answer need
    not give the layout back whole (23.11.2026 «Проба» r4-24639: 30 KB of it echoed every round, and the third round's
    echo lost 36 of the 51 protected yards and ways — 41 defects for a drawing that was sound). Plots by id: one taken
    or built stays exactly as it was (the answer may only add to its fields what the server does not keep), a free one
    takes the answer's fields, a new one is added, one the answer leaves out stays. Features by id the same way: a
    protected one stays as it was. Streets, the square, the notes: the answer's when it gives them."""
    lay = dict(old, **{k: v for k, v in proposal.items() if k not in ("plots", "features")})
    for key, fixed in (("plots", lambda o: o.get("state") in ("taken", "built")), ("features", lambda o: bool(o.get("protect")))):
        given = [p for p in proposal.get(key) or [] if isinstance(p, dict)] if isinstance(proposal.get(key), list) else []
        by_id = {p.get("id"): p for p in given}
        out, seen = [], set()
        for o in old.get(key) or []:
            seen.add(o.get("id"))
            n = by_id.get(o.get("id"))
            out.append(o if n is None else dict(n, **o) if fixed(o) else dict(o, **n))
        out += [p for p in given if p.get("id") not in seen]
        if out or key in old or key in proposal:
            lay[key] = out
    return lay


# ---- the site made ready: levelled by the residents before the building (23.11.2026) ----
# «Проба», r4-24639: a big store asked for on a slope failed its three rounds — the floor stands a block over the highest
# ground under the building, so its door came out 2–3 over the ground, and no shift of the spot nor another door side
# passed. The admin: «если здание нужно вписать в гору, архитектор должен иметь возможность выкапывать или ровнять
# местность». `site.prepare: "level"` (with `site.y`, the floor's height, or the height picked here): the building's box
# with a block round it and the way before its door are cut down and filled up to the floor's level by the residents
# (levelwork) before the first block is laid; the drawing is checked on the land as it will be.
PREP_MARGIN, PREP_APPROACH = 1, 3   # blocks round the building's box / before its door that are levelled with it
PREP_CUT_DEEP, PREP_FILL_DEEP = 5, 3    # the deepest cut / the highest fill of a column: more is no site, another place
PREP_CELLS = 700                    # blocks cut and filled together at most (a day or two of a village's work)
PREP_FILL_SPARE = 8                 # blocks of fill more than the cut gives: a few hollows filled from the bag or left
# Defects of the PLACE alone (the drawing itself is sound): what settle() may cure without another paid round.
SITE_DEFECTS = {"door_step", "too_steep", "ground_above_floor", "overlap_building", "overlap_zone", "overlap_road",
                "off_plot", "layout_plots_overlap", "layout_plot_on_building", "prepare_too_big", "prepare_overlap"}
SETTLE_R = 3                        # blocks the code may move the site by itself
_SIDE2 = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0), "north": (0, -1), "south": (0, 1), "east": (1, 0),
          "west": (-1, 0)}


def prep_wanted(building):
    site = (building or {}).get("site")
    return isinstance(site, dict) and str(site.get("prepare") or "").strip().lower() in ("level", "yes", "true")


def prep_core(plan):
    """[x1, z1, x2, z2] that must lie flat for a plan: its box (what the check takes for the ground under the
    building: the masses with their eaves, porch and yard) and PREP_APPROACH cells out of its door."""
    rect = list(_box2(plan.get("box")))
    d = plan.get("door") if isinstance(plan.get("door"), dict) else {}
    v = _SIDE2.get(str(d.get("side") or ""))
    if d.get("at") and v:
        ex, ez = d["at"][0] + v[0] * PREP_APPROACH, d["at"][2] + v[1] * PREP_APPROACH
        rect = [min(rect[0], ex - abs(v[1])), min(rect[1], ez - abs(v[0])), max(rect[2], ex + abs(v[1])),
                max(rect[3], ez + abs(v[0]))]
    return rect


def prep_site(ground, plan, y):
    """The levelling a plan with its floor at y asks for: {"rect", "y", "cut", "fill", "cutDeep", "fillDeep", "margin"}
    and the land as it will be, ground(x, z). The core (prep_core) comes down or up to the floor's level; round it a
    margin is levelled with it — as wide as the hill beside it is high, for the cut's edge is left in steps a block
    high (levelland.floors: a column next to higher land outside the work stays a block under it, the next one two)."""
    core, ytop = prep_core(plan), y - 1
    m = PREP_MARGIN
    while m < PREP_CUT_DEEP:
        r = [core[0] - m - 1, core[1] - m - 1, core[2] + m + 1, core[3] + m + 1]
        ring = [ground(x, z) for x in range(r[0], r[2] + 1) for z in range(r[1], r[3] + 1)
                if x in (r[0], r[2]) or z in (r[1], r[3])]
        if max([g - ytop for g in ring if g is not None] or [0]) - 1 <= m:
            break
        m += 1
    rect = [core[0] - m, core[1] - m, core[2] + m, core[3] + m]

    def after(x, z):
        g = ground(x, z)
        if g is None or not (rect[0] <= x <= rect[2] and rect[1] <= z <= rect[3]):
            return g
        if g <= ytop:
            return ytop                             # (a hollow filled)
        return min(g, ytop + max(core[0] - x, x - core[2], core[1] - z, z - core[3], 0))    # (the steps of the edge)
    out = {"rect": rect, "y": y, "margin": m, "cut": 0, "fill": 0, "cutDeep": 0, "fillDeep": 0}
    for x in range(rect[0], rect[2] + 1):
        for z in range(rect[1], rect[3] + 1):
            g = ground(x, z)
            if g is None:
                continue
            d = g - after(x, z)
            if d > 0:
                out["cut"] += d
                out["cutDeep"] = max(out["cutDeep"], d)
            elif d < 0:
                out["fill"] -= d
                out["fillDeep"] = max(out["fillDeep"], -d)
    return out, after


def prep_pick(ground, plan):
    """The floor's height for a site to level when the answer names none: the least earth moved, among the heights
    from which one walks out of the door onto the land beyond the levelled strip (within a block); a tie — the lower
    one (the building set into the hill, not raised on a mound)."""
    core = prep_core(plan)
    hs = [g for g in (ground(x, z) for x in range(core[0], core[2] + 1) for z in range(core[1], core[3] + 1)) if g is not None]
    if not hs:
        return None
    d = plan.get("door") if isinstance(plan.get("door"), dict) else {}
    v = _SIDE2.get(str(d.get("side") or ""))
    beyond = ground(d["at"][0] + v[0] * (PREP_APPROACH + 2), d["at"][2] + v[1] * (PREP_APPROACH + 2)) if d.get("at") and v else None
    best = None
    for y in range(min(hs) + 1, max(hs) + 2):
        s, _ = prep_site(ground, plan, y)
        key = (0 if beyond is None or abs(beyond - (y - 1)) <= 1 else 1,
               0 if s["cutDeep"] <= PREP_CUT_DEEP and s["fillDeep"] <= PREP_FILL_DEEP
               and s["fill"] <= s["cut"] + PREP_FILL_SPARE else 1,
               s["cut"] + s["fill"], y)
        if best is None or key < best[0]:
            best = (key, y)
    return best[1]


# Requests that are not a building (23.11.2026, the player: all construction goes through the architect): the answer
# is site works (claudebot/archsite.py), done by residents as a works order (worksorder.py).
WORKS_KINDS = {"garden": "огород (ячейки 3×3 с водой, ограда, ворота, дорожки)", "fence": "ограда (плетень, забор, ворота)",
               "pen": "загон для скота (ограда, ворота, поилка, кормушка)", "yard": "двор (ограда, ворота, дорожка)",
               "orchard": "сад (ряды деревьев, дорожка, ограда)", "cellar": "погреб (выемка, стены, вход, лестница)",
               "pit": "яма или печь (угольная яма, ямная печь, площадка обжига)", "place": "площадка (поленница, штабель, двор склада)",
               "road": "дорога или тропа", "terrace": "выравнивание, терраса, подпорная стенка, лестница по склону",
               "water": "вода (канава, пруд, колодец, водопровод)", "works": "работы на местности"}


def evaluate_works(answer, env, old_layout, defects):
    """(plan, check result, info) of an answer with site works (no building): expanded over the ground, checked as the
    slope tool checks them, turned into a works plan for the residents (archsite.works_plan)."""
    import archsite
    ground = env.get("ground") or (lambda x, z: None)
    works = answer.get("works")
    if not isinstance(works, list) or not works:
        return None, {"ok": False, "defects": defects + [{"code": "works", "msg": "works: список работ"}],
                      "warnings": [], "facts": {}}, {}
    site = archsite.expand({"works": works, "buildings": []}, ground)
    entry = answer.get("entry") if isinstance(answer.get("entry"), list) and len(answer.get("entry")) == 3 else None
    errs, walk, _ = archsite.check(site, entry)
    defects = defects + [{"code": "works", "msg": e} for e in errs + walk]
    plan = archsite.works_plan(site, str(answer.get("title") or "")[:60])
    if plan is None:
        defects.append({"code": "works", "msg": "работы ничего не меняют на местности"})
    facts = {"cells": len((plan or {}).get("cells") or []), "dig": len((plan or {}).get("dig") or []),
             "till": len((plan or {}).get("till") or []), "water": len((plan or {}).get("water") or [])}
    return plan, {"ok": not defects, "defects": defects, "warnings": [], "facts": facts}, {}


def ladder_step(place):
    """«С0 «Стоянка»» — the village's step on the ladder (village.json `ladder`), or None."""
    sid = (place or {}).get("ladder")
    if not sid:
        return None
    try:
        import ladder
        for s in ladder.load().get("steps") or []:
            if s.get("id") == sid:
                return "%s «%s»" % (sid, s.get("name") or "")
    except Exception:       # noqa: BLE001
        pass
    return str(sid)


def other_designs(data, vid, req, limit=10):
    """One line each for the drawings of the other villages (24.11.2026, the 100-resident test: ten villages asked the same
    «общий склад» and got the same 9×7 pine log store under thatch — the architect saw none of the others)."""
    out = []
    root = os.path.join(data, "claudebots", "architect")
    try:
        dirs = sorted(os.listdir(root))
    except OSError:
        return out
    for d in dirs:
        if str(d) == vkey(vid) or not os.path.isdir(os.path.join(root, d, "plans")):
            continue                # (the base's folder is «base», its vid None — vkey)
        for name in sorted(os.listdir(os.path.join(root, d, "plans")))[-4:]:
            try:
                p = jsonio.read(os.path.join(root, d, "plans", name))
                if p is None:
                    continue
                ms =((p.get("designSpec") or {}).get("masses") or [])
                if not ms:
                    continue
                m = ms[0]
                size = (list(m.get("size") or []) + ["?", "?"])[:2]
                out.append("%s: %s %s×%s, стены %s, крыша %s %s%s" % (
                    p.get("title") or p.get("kind"), m.get("kind"), size[0], size[1],
                    m.get("walls") or "?", m.get("roof") or "?", m.get("roof_shape") or "",
                    ", корпусов %d" % len(ms) if len(ms) > 1 else ""))
            except (OSError, ValueError, AttributeError, TypeError):
                continue            # (a broken drawing of a neighbour: no line, the case file still goes out)
            if len(out) >= limit:
                return out
    return out


def evaluate(answer, env, old_layout, seed=0):
    """(plan or None, check result, info) of one answer: composed, the building and the layout checked."""
    defects = []
    lay = merge_survey_layout(old_layout, answer["layout"]) if isinstance(answer.get("layout"), dict) else dict(old_layout)
    answer["layout"] = lay
    # A street over a building standing bent round it by code (bend_streets): the drawing is checked on the street as
    # it will be, and the road orders of the street's old line (dropped at handoff) are no road to keep off.
    bent, bend_notes = bend_streets(lay, env.get("obstacles") or [])
    if bent:
        env = dict(env, roads=[r for r in env.get("roads") or [] if not r.get("street") or r.get("street") not in bent])
    defects += check_layout(old_layout, lay, env.get("obstacles") or [])
    if answer.get("works") and not isinstance(answer.get("building"), dict):
        return evaluate_works(answer, env, old_layout, defects)
    if str(answer.get("moved") or "").strip() and isinstance(answer.get("building"), dict):
        answer["building"].setdefault("moved", answer["moved"])     # (the asked spot left: why — archrequirements, handoff)
    ground, prep, building = env.get("ground"), None, answer.get("building") or {}
    try:
        if prep_wanted(answer.get("building")) and ground:
            # The site levelled first: the box from a first drawing (its x, z do not hang on the height), the floor's
            # height given or picked, the land under and round it as it will be.
            site = answer["building"]["site"]
            first, _ = archcompose.compose(copy.deepcopy(answer["building"]), ground=ground, seed=seed)
            y = site.get("y")
            y = int(y) if isinstance(y, (int, float)) and not isinstance(y, bool) else prep_pick(ground, first)
            if y is not None:
                # (a height the code picked stays out of the answer: the same answer on another spot picks its own)
                building = dict(answer["building"], site=dict(site, y=y))
                prep, ground = prep_site(ground, first, y)
        plan, info = archcompose.compose(building, ground=ground, seed=seed)
    except archcompose.ComposeError as e:
        return None, {"ok": False, "defects": defects + [{"code": "compose", "msg": str(e)}], "warnings": [], "facts": {}}, {}
    plot = next((p for p in lay.get("plots") or [] if p.get("id") == answer.get("plot")), None)
    cenv = dict(env, plot=plot, streets=lay.get("streets") or [], ground=ground)
    res = archcheck.check(plan, cenv)
    # Only what the village can make now (24.11.2026, the player: «архитектор должен собирать постройки из того, что есть,
    # а уже потом, если такая есть, переделывать»): a block it cannot make yet is a defect, not a wish; the better
    # material goes to `upgrades`.
    try:
        make = env.get("make")
        cant = [m for m in (make.order_list(plan) if make is not None else []) if m["status"] == "нельзя пока"]
    except Exception:       # noqa: BLE001 — no village to ask (a test): as before
        cant = []
    if cant:
        res["defects"].append({"code": "materials_cant", "msg": (
            "деревня этого сейчас не сделает: %s. Построй из того, что есть или можно сделать сейчас (раздел «Материалы»); "
            "лучшее — в upgrades (now → later)" % "; ".join("%s ×%d (%s)" % (m["what"], m["need"], m["how"]) for m in cant[:5]))})
        res["ok"] = False
    if prep:
        rect = prep["rect"]
        if prep["cutDeep"] > PREP_CUT_DEEP or prep["fillDeep"] > PREP_FILL_DEEP or prep["cut"] + prep["fill"] > PREP_CELLS:
            res["defects"].append({"code": "prepare_too_big", "msg": (
                "подготовка места под пол на %d: срезать %d блоков (глубже всего %d), подсыпать %d (выше всего %d) — много: "
                "срез не глубже %d, подсыпка не выше %d, всего не больше %d. Возьми другую высоту пола (site.y) или место ровнее"
                % (prep["y"], prep["cut"], prep["cutDeep"], prep["fill"], prep["fillDeep"], PREP_CUT_DEEP, PREP_FILL_DEEP,
                   PREP_CELLS))})
        elif prep["fill"] > prep["cut"] + PREP_FILL_SPARE:
            # (levelwork fills hollows with the earth its own cut gave — levelwork.earth; a mound has nothing to be made of)
            res["defects"].append({"code": "prepare_too_big", "msg": (
                "подготовка места под пол на %d: подсыпать %d блоков, а срез даёт только %d — насыпь делать не из чего. "
                "Опусти пол (site.y ниже: больше срезать, меньше подсыпать) или возьми место ровнее"
                % (prep["y"], prep["fill"], prep["cut"]))})
        for o in (env.get("obstacles") or []) + [z for z in env.get("zones") or [] if not (z.get("dig") or z.get("kind") == "dig")]:
            if archcheck._box_hit(rect, o["box"], 0):
                res["defects"].append({"code": "prepare_overlap", "msg": "выравнивание места %s задевает «%s» %s — сдвинь постройку"
                                       % (rect, o.get("name"), o["box"])})
                break
        else:
            for r in env.get("roads") or []:
                w = float(r.get("width") or 3)
                if any((lambda d: d is not None and d < w / 2.0 + 0.5)(archcheck._poly_dist((x + 0.5, z + 0.5), r.get("points") or []))
                       for x in range(rect[0], rect[2] + 1) for z in range(rect[1], rect[3] + 1)):
                    res["defects"].append({"code": "prepare_overlap", "msg": "выравнивание места %s задевает дорогу «%s» — "
                                           "сдвинь постройку" % (rect, r.get("name") or "дорога")})
                    break
        if prep["cut"] or prep["fill"]:
            plan["prepare"] = dict(prep, fill=True, filled=prep["fill"])
            res["facts"]["prepare"] = {"rect": rect, "y": prep["y"], "cut": prep["cut"], "fill": prep["fill"]}
            res["warnings"].append("место сначала выровнять под пол на %d: срезать %d, подсыпать %d блоков — жители "
                                   "сделают это до стройки" % (prep["y"], prep["cut"], prep["fill"]))
    if answer.get("plot") and not plot:
        res["defects"].append({"code": "no_plot", "msg": "участка %s нет в разметке" % answer.get("plot")})
    elif not answer.get("plot"):
        res["defects"].append({"code": "no_plot", "msg": "постройка без участка: дай plot — участок разметки, на котором она стоит"})
    res["defects"] = defects + res["defects"] + archrequirements.check(answer.get("building") or {}, plan, env.get("requirements"))
    res["ok"] = not res["defects"]
    res["warnings"] = bend_notes + list(res["warnings"])
    return plan, res, info


def settle(answer, res, env, old_layout, seed=0):
    """A drawing sound in itself whose PLACE alone fails (the door over the ground, a slope, a neighbour a block too
    near) set right by code, with no paid round more: the site moved by up to SETTLE_R blocks (its new plot with it),
    as it is first, then with the site levelled (site.prepare). (answer, plan, res, info, note) of the first that
    passes, or None. 23.11.2026 «Проба» r4-24639: three rounds at 0.2 $ each went into a door two blocks over the
    ground and a box one block into a firing ground."""
    codes = {d.get("code") for d in (res or {}).get("defects") or []}
    b = answer.get("building") if isinstance(answer, dict) else None
    if not codes or not codes <= SITE_DEFECTS or not isinstance(b, dict) or not isinstance(b.get("site"), dict):
        return None
    kept = {p.get("id") for p in (old_layout or {}).get("plots") or [] if p.get("state") in ("taken", "built")}
    asked = prep_wanted(b)
    given = isinstance(b["site"].get("y"), (int, float)) and not isinstance(b["site"].get("y"), bool)
    # (how: the place as answered; levelled at the answer's height; levelled at a height picked for the land there)
    hows = ([("as", False)] if not asked else []) + ([("level", False)] if asked or given else []) + [("level", True)]
    shifts = sorted(((dx, dz) for dx in range(-SETTLE_R, SETTLE_R + 1) for dz in range(-SETTLE_R, SETTLE_R + 1)),
                    key=lambda v: (max(abs(v[0]), abs(v[1])), abs(v[0]) + abs(v[1]), v))
    for how, pick in hows:
        for dx, dz in shifts:
            if (dx, dz) == (0, 0) and (how == "level") == asked and not pick:
                continue                    # (the answer as it came: checked already)
            a = copy.deepcopy(answer)
            site = a["building"]["site"]
            try:
                site["x"], site["z"] = int(site["x"]) + dx, int(site["z"]) + dz
            except (KeyError, TypeError, ValueError):
                return None
            if how == "level":
                site["prepare"] = "level"
                if pick:
                    site.pop("y", None)
            for q in (a.get("layout") or {}).get("plots") or []:
                bx = q.get("box")
                if q.get("id") == a.get("plot") and q.get("id") not in kept and isinstance(bx, list) and len(bx) == 4:
                    q["box"] = [bx[0] + dx, bx[1] + dz, bx[2] + dx, bx[3] + dz]
            plan, r2, info = evaluate(a, env, old_layout, seed=seed)
            if plan is not None and r2["ok"]:
                note = []
                if dx or dz:
                    note.append("место сдвинуто на %d, %d (x, z)" % (dx, dz))
                if plan.get("prepare") and (not asked or pick):
                    note.append("место сначала выравнивается под пол на %s" % plan["prepare"]["y"])
                return a, plan, r2, info, "; ".join(note)
    return None


def run(data, vid, rid, cli=None, model=None):
    """One request through: the case file, up to ROUNDS calls, the plan handed on. Returns the request."""
    req = load_req(data, vid, rid)
    if not req:
        raise ValueError("нет заявки %s" % rid)
    if req.get("kind") == "relayout":
        import relayout
        return relayout.run(data, vid, rid, cli=cli, model=model)
    if req.get("kind") == "style":
        # 22.11.2026: стиль пересматривает архитектор — the village's style, about once a game week (stylereview.py)
        import stylereview
        return stylereview.run(data, req, config(data, req["vid"]), cli=cli, model=model)
    if req.get("state") not in ("queued", "failed"):
        return req
    cfg = config(data, req["vid"])
    model = model or cfg["model"]
    req.update(state="working", model=model, started=round(time.time()), error=None)
    save_req(data, req)
    try:
        # Conditions no plan can meet: rewritten or refused here, before a paid call (19.11 r1/r2: door=w on a woodshed).
        req["requirements"] = archrequirements.normalize(req.get("requirements"))
        text, env = brief(data, req, cfg)
        req["knowledge"] = env.get("knowledge")
        if env["unknown"] > 0.3 and not env["flat"]:
            # The land round the village not seen (the mod's terrain snapshots): asked of the mod, the request waits a
            # few service minutes for it; no blind drawing (17.11 the chief engineer).
            n = int(req.get("terrainWait") or 0) + 1
            if n > TERRAIN_WAITS:
                raise RuntimeError("нет снимка местности вокруг деревни (мод не ответил: сервер выключен?)")
            try:
                import terrain
                b = env["box"]
                terrain.ask(data, [(cx, cz) for cx in range(b[0] // terrain.CS, b[2] // terrain.CS + 1)
                                   for cz in range(b[1] // terrain.CS, b[3] // terrain.CS + 1)])
            except Exception as e:      # noqa: BLE001
                raise RuntimeError("нет снимка местности, и спросить мод не вышло: %s" % e)
            req.update(state="queued", terrainWait=n, note="жду снимок местности от мода (%d из %d)" % (n, TERRAIN_WAITS))
            save_req(data, req)
            return req
        old_lay = layout(data, req["vid"])
        prompt = text
        answers_dir = os.path.join(vdir(data, req["vid"]), "answers")
        os.makedirs(answers_dir, exist_ok=True)
        with open(os.path.join(answers_dir, "%s-brief.txt" % rid), "w", encoding="utf-8") as f:
            f.write(text)
        plan = res = answer = None
        best_valid, refined, vision_done, pending_images = None, False, False, None
        # 22.11.2026: окно разговора со старостой — the admin's reference pictures go with the first round; the
        # self-check renders (archvision) keep the later rounds as before; never more than two images a call.
        refs = ref_paths(data, req)[:2]
        for k in range(ROUNDS):
            images = refs if k == 0 and refs else pending_images
            try:
                extra = {"images": images} if images else {}
                out, secs = ask(data, model, prompt, cwd=vdir(data, req["vid"]), cli=cli, **extra)
            except Exception as ex:
                if best_valid is None:
                    raise
                req["refinementError"] = str(ex)[:200]
                break
            cost = float(out.get("total_cost_usd") or 0)
            rnd = {"t": round(time.time()), "seconds": round(secs, 1), "cost": round(cost, 4), "tokens": _tokens(out),
                   "turns": out.get("num_turns"),
                   "imageViews": ["overview", "front"] if pending_images and images is pending_images else []}
            if k == 0 and refs:
                rnd["refImages"] = len(refs)
            pending_images = None
            req["cost"] = round(float(req.get("cost") or 0) + cost, 4)
            _log_call(data, dict(rnd, vid=req["vid"], rid=rid, model=model, round=k + 1))
            raw = out.get("result") or ""
            with open(os.path.join(answers_dir, "%s-%d.txt" % (rid, k + 1)), "w", encoding="utf-8") as f:
                f.write(raw)
            if out.get("is_error"):
                rnd["error"] = str(raw)[:300]
                req["rounds"].append(rnd)
                save_req(data, req)
                if best_valid is not None:
                    req["refinementError"] = str(raw)[:200]
                    break
                raise RuntimeError("вызов не удался: %s" % str(raw)[:200])
            try:
                answer = parse(raw)
            except ValueError as e:
                rnd["defects"] = [{"code": "json", "msg": str(e)}]
                req["rounds"].append(rnd)
                save_req(data, req)
                prompt = text + "\n\n# Твой прошлый ответ не читается как JSON (%s). Пришли только JSON по схеме." % e
                continue
            seed = (env.get("requirements") or {}).get("seed", zlib.crc32(rid.encode("utf-8")) & 0xffff)
            plan, res, info = evaluate(answer, env, old_lay, seed=seed)
            if plan is not None and not res["ok"] and plan.get("kind") != "works":
                # The place alone at fault: set right by code (a shift of a few blocks, the site levelled) — no round more.
                try:
                    fixed = settle(answer, res, env, old_lay, seed=seed)
                except Exception as ex:      # noqa: BLE001 — the answer stays as it was checked
                    fixed, rnd["settleError"] = None, str(ex)[:200]
                if fixed:
                    rnd["settled"] = {"was": [d.get("code") for d in res["defects"]][:6], "note": fixed[4]}
                    answer, plan, res, info = fixed[:4]
                    if fixed[4]:
                        answer["notes"] = (str(answer.get("notes") or "").strip() + " " + fixed[4][:1].upper() + fixed[4][1:] + ".").strip()
            rnd.update(ok=res["ok"], defects=res["defects"][:12], warnings=res["warnings"][:8], facts=res.get("facts"))
            review = archknowledge.review(answer.get("building") or {}, env.get("neighbourDesigns", [])) if res["ok"] else []
            rnd["designReview"] = review
            if rnd["imageViews"] and req.get("vision"):
                req["vision"]["reviewedRound"] = k + 1
                req["vision"]["observations"] = ((answer.get("building") or {}).get("design") or {}).get("visualReview")
            req["rounds"].append(rnd)
            save_req(data, req)
            if res["ok"]:
                best_valid = (answer, plan, res, review)
                if not vision_done and k + 1 < ROUNDS and cfg.get("visualReview", True) and plan.get("kind") != "works":
                    vision_done = True
                    try:
                        import archvision
                        definitions = cfg.get("visualDefs") or os.path.join(data, "admin-itemdefs.json")
                        vision = archvision.prepare(plan, os.path.join(answers_dir, rid + "-vision"), definitions)
                        req["vision"] = {"html": vision["html"], "views": vision["views"], "report": vision["report"], "candidateRound": k + 1}
                        pending_images = vision["images"]
                        prompt = text + "\n\n# Твой технически исправный вариант\n" + json.dumps(answer, ensure_ascii=False) + archvision.instruction(vision)
                        if review:
                            prompt += "\nКомпозиционные замечания к рассмотрению: " + json.dumps(review, ensure_ascii=False)
                        save_req(data, req)
                        refined = True
                        continue
                    except Exception as ex:
                        req["vision"] = {"skipped": str(ex)[:300]}
                if review and not refined and k + 1 < ROUNDS and cfg.get("designRefine", True) and not all(w.get("exception") for w in review):
                    refined = True
                    prompt = (text + "\n\n# Технически исправный вариант\n" + json.dumps(answer, ensure_ascii=False) +
                              "\n# Композиционные замечания (не оценка красоты)\n" + json.dumps(review, ensure_ascii=False) +
                              "\nРассмотри улучшение, сохрани работоспособность и масштаб заказа. Если решение оправдано назначением, объясни в building.design.exceptions. Пришли весь JSON.")
                    continue
                break
            prompt = (text + "\n\n# Твой прошлый ответ\n" + json.dumps(answer, ensure_ascii=False) +
                      "\n\n# Код проверил его, не годится:\n" + archcheck.words(res, 12) +
                      "\nИсправь и пришли весь ответ заново (JSON).")
        if best_valid is not None:
            answer, plan, res, design_review = best_valid
            req["designReview"] = design_review
            res["warnings"] = list(res["warnings"]) + ["Композиция: " + w["msg"] for w in design_review]
        if not (res and res["ok"]):
            why = archcheck.words(res, 4) if res else "ответ не прочитан"
            req.update(state="failed", error="чертёж не прошёл проверку за %d круга: %s" % (ROUNDS, why), answer=answer)
            save_req(data, req)
            tell(data, req, "Не удалось подготовить проект «%s»: %s" % (req["text"], why.replace("\n", "; ")[:300]))
            return req
        req.update(answer=answer, warnings=res["warnings"], facts=res["facts"])
        handoff(data, req, answer, plan)
        return req
    except Exception as e:      # noqa: BLE001 — a request that broke is failed with the reason, never left «working»
        req.update(state="failed", error=str(e)[:400])
        save_req(data, req)
        why = str(e)
        if "limit" in why.lower() or "resets" in why.lower():
            words = "у подписки кончился лимит вызовов — попроси ещё раз позже"
        elif "не найден claude" in why:
            words = "некому рисовать: не найден claude.exe"
        else:
            words = why[:200]
        tell(data, req, "Не удалось подготовить проект «%s»: %s. Заявка закрыта; повтор возможен позже." % (req["text"], words))
        return req


def _slug(s):
    s = re.sub(r"[^a-z0-9-]+", "-", str(s or "").lower()).strip("-")
    return s[:32] or "building"


def builder_of(data, req):
    """The resident who builds it: the request's, the asker (a resident), else the village's first resident."""
    for v in (req.get("builder"), req.get("by")):
        if str(v or "").isdigit():
            return int(v)
    b = _board(data)
    vid = vid_of(req["vid"])
    for k, m in (b.get("members") or {}).items():
        if k.isdigit() and (str(m.get("village")) == str(vid) if vid is not None else not m.get("village")):
            return int(k)
    return None


def home_for(data, req):
    """The resident a home is for: «для» given (an id or a name), else the asker when the words say «дом»/«хижина»."""
    f = req.get("for")
    if str(f or "").isdigit():
        return int(f)
    if f:
        for b in _bots(data):
            if (b.get("name") or "").lower() == str(f).lower():
                return int(b["id"])
    if re.search(r"\b(дом|хижин|избу|изба|жильё|жилье)", req.get("text") or "", re.I) and \
            not re.search(r"\b(собрани|общ|гост|кузн|склад|баня)", req.get("text") or "", re.I) and str(req.get("by") or "").isdigit():
        return int(req["by"])
    return None


# ---- the streets laid in the world (architect v2, stage 2, 23.11.2026) ----
# Before, a street of the layout was a line on paper: the checks kept doors to it, nobody ever built it. Now a street the
# answer lays or changes becomes the village's road orders, a straight section each (roadwork.village_road: the first
# resident free for it takes it, surveys, clears and paves it), and the new building gets a path from its door to the
# nearest street.
PATH_MIN, PATH_MAX = 3, 48          # a door this far from a street gets a path to it (nearer: the yard path is enough)
ROADS_PER_CALL = 8                  # new street sections ordered at most per drawing (the rest the next time)


def _pts(s):
    out = []
    for p in s.get("points") or []:
        try:
            out.append([int(round(float(p[0]))), int(round(float(p[-1])))])
        except (TypeError, ValueError, IndexError):
            return []
    return out


def _nearest_on(pts, x, z):
    """The nearest point of a polyline to (x, z), rounded to a cell, and its distance."""
    best = None
    for a, b in zip(pts, pts[1:]):
        ax, az, bx, bz = a[0], a[1], b[0], b[1]
        L = (bx - ax) ** 2 + (bz - az) ** 2
        t = 0.0 if not L else max(0.0, min(1.0, ((x - ax) * (bx - ax) + (z - az) * (bz - az)) / float(L)))
        p = [int(round(ax + t * (bx - ax))), int(round(az + t * (bz - az)))]
        d = math.dist(p, [x, z])
        if best is None or d < best[1]:
            best = (p, d)
    return best


def _drop_unbegun_road(data, pid):
    """A road order not begun (no section done, its clearing not past the first) set «dropped»."""
    import village

    def fn(b):
        for _, v in village._places(b):
            for p in v.get("projects") or []:
                if p.get("id") != pid or p.get("state") in ("done", "dropped"):
                    continue
                r = p.get("road") or {}
                if r.get("index", 0) == 0 and not r.get("receipts") and (r.get("preparation") or {}).get("cursor", 0) == 0:
                    p["state"] = "dropped"
                    p["note"] = "улица изменилась: участок больше не на ней"
                return
    village._change(data, fn)


def streets_to_roads(data, vid, old_lay, lay, plan=None, title=""):
    """Road orders for the streets of `lay` that `old_lay` did not have as they are now, and a path from the plan's door to
    the nearest street. Each street gets "roads": [project ids]. Returns (made [{pid, street, from, to, kind}], notes)."""
    import roadwork
    if vid is None:
        return [], []
    old = {s.get("id"): s for s in (old_lay or {}).get("streets") or [] if isinstance(s, dict)}
    made, notes = [], []
    try:                    # (a section of a street already ordered keeps its order: not a new one)
        import village
        before = {p["id"] for p in village._place(village.load(data), vid).get("projects") or [] if p.get("road")}
    except Exception:      # noqa: BLE001
        before = set()
    for s in lay.get("streets") or []:
        if not isinstance(s, dict):
            continue
        pts = _pts(s)
        width = max(1, min(3, int(s.get("width") or 3)))
        was = old.get(s.get("id")) or {}
        if was and _pts(was) == pts and int(was.get("width") or 3) == int(s.get("width") or 3) and was.get("roads"):
            s["roads"] = was["roads"]
            continue
        pids = []
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            if math.dist(a, b) < 2:
                continue
            if sum(1 for m in made if m["kind"] == "street") >= ROADS_PER_CALL:
                notes.append("улица «%s»: остальные участки — в следующий раз (не больше %d за чертёж)" % (s.get("id"), ROADS_PER_CALL))
                pids = None
                break
            try:
                # (the ends in the title: the board takes an open order of the same kind and title for the same one)
                pid = roadwork.village_road(data, vid, a, b, width, title="Улица «%s»: %d,%d → %d,%d" % (
                    s.get("id") or "?", a[0], a[1], b[0], b[1]), street=s.get("id"),
                    paving=s.get("surface") if s.get("surface") in roadwork.SURFACES else None)
            except ValueError as e:
                notes.append("улица «%s», участок %d: %s" % (s.get("id"), k + 1, e))
                continue
            pids.append(pid)
            if pid not in before:
                made.append({"pid": pid, "street": s.get("id"), "from": a, "to": b, "kind": "street"})
        if pids is None:
            continue                        # (not all ordered: the street is looked at again next time)
        # A street changed: its old orders for sections no longer on it, if not begun, dropped (no road the layout lost).
        for pid in was.get("roads") or []:
            if pid not in pids:
                _drop_unbegun_road(data, pid)
        s["roads"] = pids
    door = (plan or {}).get("door") if isinstance((plan or {}).get("door"), dict) else None
    stand = (door or {}).get("stand") or (door or {}).get("at")
    if stand:
        x, z = int(stand[0]), int(stand[-1])
        best = None
        for s in lay.get("streets") or []:
            pts = _pts(s) if isinstance(s, dict) else []
            if len(pts) >= 2:
                got = _nearest_on(pts, x, z)
                if got and (best is None or got[1] < best[1]):
                    best = got
        if best and PATH_MIN <= best[1] <= PATH_MAX:
            try:
                pid = roadwork.village_road(data, vid, [x, z], best[0], 1, title="Тропинка к «%s» (%d,%d)" % (
                    title or "постройке", x, z),
                                            why="Тропинка от двери к улице (разметка архитектора).")
                made.append({"pid": pid, "street": None, "from": [x, z], "to": best[0], "kind": "path"})
            except ValueError as e:
                notes.append("тропинка от двери: %s" % e)
    return made, notes


def handoff(data, req, answer, plan):
    """The plan into the builder's plans folder, an order on the board (or the given one set), the layout and the book
    kept, the asker told."""
    vid = vid_of(req["vid"])
    builder = builder_of(data, req)
    bld = answer.get("building") or {}
    name = "arch-%s-%s" % (req["id"].split("-")[0], _slug(bld.get("name") or plan.get("kind")))
    plan["name"] = name
    plan["title"] = bld.get("title") or req["text"][:60]
    plan["request"] = req["id"]
    plan["rationale"] = answer.get("rationale") or ""
    plan["designSpec"] = {k: bld[k] for k in ("masses", "design") if k in bld}
    plan["knowledge"] = req.get("knowledge")
    plan["requirements"] = req.get("requirements") or {}
    plan["designReview"] = req.get("designReview") or []
    near = (req.get("requirements") or {}).get("near")
    off = archrequirements.near_distance(plan, near) if near else 0
    if near and off > archrequirements.NEAR_KEEP and not req.get("agreed"):
        # The asked spot not kept (the answer's «moved»): no order yet — the asker hears where and why and asks the one who
        # named the spot (19.11 «Проба» r3: «чуть восточнее той точки, там раскопка», built 10 blocks off without a word).
        _write(os.path.join(vdir(data, req["vid"]), "plans", name + ".json"), plan)
        why = str(answer.get("moved") or bld.get("moved") or "").strip() or "так вышло по месту"
        req.update(state="ask", plan=name, answer=answer, moved={"why": why, "off": round(off), "near": near,
                                                                  "at": plan.get("origin")}, asked=round(time.time()))
        msg = ("Проект не встал на точку %s: %s. Нарисовал в %d блоках от неё, у %s. Не строй, пока не спросишь того, кто "
               "назвал место: скажи ему, куда и почему. Согласен — `архитектор да %s`; не согласен — `архитектор нет %s` "
               "(или дай другое место: `архитектор нет %s near=x,z`)." % (
                   ",".join(str(v) for v in near), why, round(off), " ".join(str(v) for v in plan.get("origin") or []),
                   req["id"], req["id"], req["id"]))
        req["told"] = msg
        save_req(data, req)
        tell(data, req, msg)
        return req
    if builder is not None:
        folder = plans_folder(data, builder)
        _write(os.path.join(folder, name + ".json"), plan)
    _write(os.path.join(vdir(data, req["vid"]), "plans", name + ".json"), plan)       # the architect's own copy (panel)
    # The layout: the answer's, the building's plot taken.
    old_lay = layout(data, req["vid"])
    lay = answer.get("layout") if isinstance(answer.get("layout"), dict) else layout(data, req["vid"])
    for p in lay.get("plots") or []:
        if p.get("id") == answer.get("plot"):
            p.update(state="taken", request=req["id"], plan=name)
            if home_for(data, req) is not None:
                p["for"] = bot_name(data, home_for(data, req)) or p.get("for")
    lay["t"] = round(time.time())
    try:                    # the streets laid in the world and a path from the door (architect v2, stage 2)
        made, notes = streets_to_roads(data, vid, old_lay, lay, plan, plan.get("title") or "")
        if made:
            req["roads"] = made
        if notes:
            req["roadNotes"] = notes[:8]
    except Exception as e:      # noqa: BLE001 — the drawing stands without its roads
        req["roadsError"] = str(e)[:200]
    _write(os.path.join(vdir(data, req["vid"]), "layout.json"), lay)
    if str(answer.get("book") or "").strip():
        os.makedirs(vdir(data, req["vid"]), exist_ok=True)
        with open(os.path.join(vdir(data, req["vid"]), "book.md"), "a", encoding="utf-8") as f:
            f.write("\n## %s — %s (%s)\n%s\n" % (time.strftime("%d.%m.%Y"), plan["title"], req["id"], answer["book"].strip()))
    # The board's order.
    pid = None
    home = home_for(data, req)
    kind = plan.get("kind") or "house"
    fill = [str(f) for f in (bld.get("fill") or []) if str(f).strip()][:8] or None
    upgrades = [u for u in (bld.get("upgrades") or []) if isinstance(u, dict) and u.get("now") and u.get("later")][:6] or None
    try:
        import archmake
        mlist = archmake.village(data, vid, obtainable(data, vid, config(data, req["vid"]))).order_list(plan)
    except Exception:       # noqa: BLE001 — the order stands with the plan's own list
        mlist = None
    plan["materialsPlan"] = mlist
    if upgrades:
        plan["upgrades"] = upgrades
    extra = dict(plan=name, planBot=builder, at=plan.get("origin"), architect=req["id"],
                 materials=plan.get("materials"), materialsPlan=mlist, upgrades=upgrades, home=home, fill=fill,
                 worksPlan=True if plan.get("kind") == "works" else None)
    try:
        import village
        if req.get("project"):
            pid = int(req["project"])
            village.project_set(data, pid, "архитектор", **{k: v for k, v in extra.items() if v is not None},
                                builder=builder, state="design" if builder is not None else None,
                                size=plan.get("size"), note="чертёж архитектора %s" % name)
        else:
            mid = plan.get("box") or []
            near = [(mid[0] + mid[3]) // 2, (mid[2] + mid[5]) // 2] if len(mid) == 6 else None
            # (the orderer is printed to residents on the board — «заказал …»: a request with no resident or player behind
            # it, the elder's daily or by the admin's chat, is the village's own; 22.11.2026 review: «архитектор» is a
            # word residents must not read)
            pid = village.project_add(data, vid, req.get("by") if req.get("by") is not None else "деревня", kind,
                                      plan["title"], why=req["text"], prio=3, near=near, size=plan.get("size"),
                                      who=req.get("byName") or "деревня",
                                      **{k: v for k, v in extra.items() if v is not None and k != "fill"})
            if fill:
                village.project_set(data, pid, "архитектор", fill=fill)
            if builder is not None:
                village.project_set(data, pid, "архитектор", builder=builder, state="design")
    except Exception as e:      # noqa: BLE001 — no board (a test folder): the plan stands without an order
        req["boardError"] = str(e)[:200]
    req.update(state="done", plan=name, planBot=builder, projectId=pid, done=round(time.time()))
    save_req(data, req)
    todo = [m for m in (mlist or []) if m["status"] != "есть"][:5]
    have = [m["what"] for m in (mlist or []) if m["status"] == "есть"][:5]
    say = (answer.get("say") or "").strip() or "Нарисовал «%s»." % plan["title"]
    msg = "Проект готов: %s Заказ №%s на доске, чертёж %s у %s." % (
        say, pid if pid is not None else "—", name, " ".join(str(v) for v in plan.get("origin") or []))
    if have:
        msg += " Есть на складах: %s." % ", ".join(have)
    if todo:
        msg += " Сделать: " + "; ".join("%s ещё %d (%s)" % (m["what"], m["need"] - m["have"], m["how"]) for m in todo) + "."
    elif mlist is not None:
        msg += " Всё нужное есть."
    if upgrades:
        msg += " Потом улучшить: " + "; ".join("%s → %s, когда %s" % (u["now"], u["later"], u.get("when") or "будет чем") for u in upgrades) + "."
    roads_made = req.get("roads") or []
    if roads_made:
        msg += " Улицы и тропинки — заказы дорог №%s (занятие «дорога»)." % ", ".join(str(r["pid"]) for r in roads_made[:8])
    req["told"] = msg
    save_req(data, req)
    tell(data, req, msg + " Строится занятием «стройка»." + (" Попросят в другое место — `перенести %s near=x,z`." % pid
                                                              if pid is not None else ""))
    return req


def tell(data, req, text):
    """Private planning result, explicitly not a character's dialogue."""
    import internalroles
    bid = req.get("by")
    if not str(bid or "").isdigit():
        return
    folder = None
    for b in _bots(data):
        if str(b.get("id")) == str(bid) and b.get("in"):
            folder = os.path.join(data, *b["in"].split("/"))
    folder = folder or os.path.join(data, "claudebots", str(bid), "in")
    if not os.path.isdir(os.path.dirname(folder)):
        return
    os.makedirs(folder, exist_ok=True)
    ms = int(time.time() * 1000)
    oid = "x%d" % (ms % 100000000)
    path = os.path.join(folder, "%d-%s.json" % (ms, oid))
    jsonio.write(path, {"id": oid, "do": "hear", "from": "[Служебно]", "internal": True, "source": "architect",
                        "text": (internalroles.NOTE + text)[:900]})


# ---- the service's part ----

# 25.11.2026 (the owner, «Тест-100»: «пускай у каждой деревни будет свой архитектор, точно так же как сейчас свой
# староста»): every village draws on its own — one request of a village at a time, the villages side by side. Before, one
# request of all the villages at a time: ten villages of ten residents queued for hours behind each other's Opus calls.
# The board, the zones and the roads are written under their own locks (village._change, zones._lock).
_busy = {}                  # village key -> the request id drawn now
_busy_lock = threading.Lock()
MAX_PARALLEL = 10           # villages drawing at once at most (each a claude.exe ~250 MB and an Opus call or three)


def busy(vid=None):
    """Is the architect drawing now — for this village (vid given) or for any."""
    with _busy_lock:
        return bool(_busy) if vid is None else vkey(vid) in _busy


def _draw(data, vid, rid, cli):
    try:
        return run(data, vid, rid, cli=cli)
    finally:
        with _busy_lock:
            _busy.pop(vkey(vid), None)


ASK_TTL = 86400            # a drawing off the asked spot (state «ask») not answered this long: closed, the asker told


def expire_asks(data, now=None):
    """Requests waiting for the asker's yes (state «ask») past ASK_TTL: refused, with words to the asker. How many."""
    now = time.time() if now is None else now
    n = 0
    for r in requests(data):
        if r.get("state") == "ask" and now - float(r.get("asked") or r.get("t") or 0) > ASK_TTL:
            r.update(state="cancelled", error="место не подтвердили за сутки — заявка закрыта")
            save_req(data, r)
            mv = r.get("moved") or {}
            tell(data, r, "Проект «%s» не на точке %s так и не подтвердили за сутки — заявка закрыта, заказа нет. Нужен — "
                          "попроси архитектора снова (с точкой, которую назвали)." % (r.get("text"), mv.get("near")))
            n += 1
    return n


def tick(data, cli=None, wait=False):
    """Each village's oldest queued request, begun now in a thread of its own unless that village's architect is drawing
    already (the service calls this every minute). The request ids begun, or None. wait — return when they are drawn."""
    try:
        expire_asks(data)
    except Exception:      # noqa: BLE001 — a broken request file: the queue goes on
        pass
    # 22.11.2026: стиль пересматривает архитектор — every village's first style by code (the architect on or off), then
    # a style review queued once 7 game days went by
    for v in _board(data).get("villages") or []:
        try:
            import stylework
            stylework.first_tick(data, v.get("id"))
        except Exception:      # noqa: BLE001 — the board or the census half-written: next minute
            pass
        try:
            import stylereview
            stylereview.weekly(data, v.get("id"))
        except Exception:      # noqa: BLE001 — the board or the calendar half-written: next minute
            pass
    try:
        orphans(data)
    except Exception:      # noqa: BLE001 — a broken request file: the queue goes on
        pass
    # 22.11.2026: a village whose architect is switched off keeps its requests queued; they run when it is switched on
    queued = [r for r in requests(data) if r.get("state") == "queued" and village_on(data, r.get("vid"))]
    if not queued:
        return None
    first = {}
    for r in sorted(queued, key=lambda r: r.get("t") or 0):
        first.setdefault(vkey(r.get("vid")), r)
    begun = []
    for key, r in sorted(first.items(), key=lambda kv: kv[1].get("t") or 0):
        with _busy_lock:
            if key in _busy or len(_busy) >= MAX_PARALLEL:
                continue
            _busy[key] = r["id"]
        t = threading.Thread(target=_draw, args=(data, r["vid"], r["id"], cli), daemon=True,
                             name="architect-%s" % key)
        t.start()
        begun.append((r["id"], t))
    if wait or cli is not None:             # (a test's own model: it reads the answer after the call)
        for _, t in begun:
            t.join()
    return [rid for rid, _ in begun] or None


def recover(data, age=120):
    """Requests left «working» by a stopped service (called once as the service starts: nothing of its own runs yet):
    queued again."""
    for r in requests(data):
        if r.get("state") == "working" and time.time() - (r.get("tUpd") or 0) > age:
            _requeue(data, r)


ORPHAN_AGE = RUN_TIMEOUT + 600      # s untouched: a «working» request nobody here draws is an orphan


def orphans(data, now=None):
    """Requests «working» that no architect of this service draws and nothing touched past a call's time — their service
    stopped a moment after beginning them (25.11.2026 «Тест-100»: begun 27 s before a reload, younger than recover's
    mark, it stood «working» with no architect, and its village's next request went before it): queued again."""
    now = time.time() if now is None else now
    with _busy_lock:
        drawing = set(_busy.values())
    for r in requests(data):
        if r.get("state") == "working" and r.get("id") not in drawing and now - float(r.get("tUpd") or 0) > ORPHAN_AGE:
            _requeue(data, r)


def _requeue(data, r):
    n = int(r.get("requeued") or 0) + 1
    if n > REQUEUES:
        r.update(state="failed", error="служба останавливалась посреди заявки %d раза — заявка закрыта" % (n - 1))
        save_req(data, r)
        tell(data, r, "Архитектор не довёл «%s»: его прерывали; попроси снова." % r.get("text"))
        return
    r.update(state="queued", requeued=n)
    save_req(data, r)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.environ.get("CLAUDEBOT_DATA") or os.path.join(os.environ.get("APPDATA", ""), "VintagestoryData"))
    ap.add_argument("--cli")
    ap.add_argument("--model")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("request")
    r.add_argument("vid")
    r.add_argument("text")
    r.add_argument("--by")
    r.add_argument("--by-name")
    r.add_argument("--for", dest="for_")
    r.add_argument("--project", type=int)
    r.add_argument("--builder", type=int)
    for n in ("run", "brief"):
        s = sub.add_parser(n)
        s.add_argument("vid")
        s.add_argument("rid")
    sub.add_parser("tick")
    s = sub.add_parser("list")
    s.add_argument("vid", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd == "request":
        by = int(a.by) if a.by and str(a.by).isdigit() else a.by
        print(request(a.data, a.vid, a.text, by=by, by_name=a.by_name, for_=a.for_, project=a.project, builder=a.builder))
    elif a.cmd == "run":
        req = run(a.data, a.vid, a.rid, cli=a.cli, model=a.model)
        print(json.dumps({k: req.get(k) for k in ("id", "state", "model", "cost", "plan", "projectId", "error", "told")},
                         ensure_ascii=False, indent=1))
        for i, rnd in enumerate(req.get("rounds") or []):
            print("round %d: %ss $%s ok=%s %s" % (i + 1, rnd.get("seconds"), rnd.get("cost"), rnd.get("ok"),
                                                 "; ".join(d["code"] for d in rnd.get("defects") or [])))
    elif a.cmd == "brief":
        req = load_req(a.data, a.vid, a.rid)
        print(brief(a.data, req)[0])
    elif a.cmd == "tick":
        req = tick(a.data, cli=a.cli)
        print(req and req.get("state"))
    elif a.cmd == "list":
        for req in requests(a.data, a.vid):
            print("%s %s %s «%s» %s $%s" % (req["vid"], req["id"], req.get("state"), req.get("text"), req.get("plan") or "",
                                           req.get("cost")))


if __name__ == "__main__":
    main()
