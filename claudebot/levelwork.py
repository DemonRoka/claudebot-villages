"""Levelling ground with the body — a village's work the code carries out (levelland.py: the land's side).

15.11 «Проба», Зарево: the elder asked Путята to cut the hills west of the store down to 111 — «не видел холмы»; the elder in
валундрагм got it done only by showing the layer himself. the player: «такую очистку упаковать в навык».

A levelling is a dig zone of the village («Раскопка», zones.py kind "dig": the player 15.11 — like the mine, a volume
zone, everything natural inside it is taken out, the work is done when the zone is empty) and its work
(claudebots/levels/<n>.json), begun by a resident's `выровнять …` or by the elder's
word to it (brains._elder_level); any resident may help (`выровнять помочь`): each takes the next part of it. Its phases:
  look — three ways: «до Y» — the zone set over what is above the level, the steps of its edges left out; a zone drawn
         by hand in the panel — its boxes as they are; the player's corner marks — little pits dug at the corners, found
         in sight, the zone set from them and said back before any digging (`выровнять да N`). The one who began it
         walks to the place (the side of the store, the elder's spot…) and reads the land there
         (scans, as the body stands by it): the ground's height over the place, the hills over the level, what stands on
         them; the words of it to the agent and in the village's chat; `смотреть` ends the work there;
  dig  — the cells over the level, layer by layer from the top: a part (≤16 cells of a layer, near each other) taken by a
         worker, dug (`dig`, only natural ground), looked at after (a scan): open — done; not — tried again, after three
         tries left with the mod's reason; a part waits while one over it within a block is not done; a full bag — the
         earth into the hollows of the work (when asked), a store of the village that holds no food, else the spoil heap;
  fill — the hollows filled to the level, stone or gravel left on top covered with soil; then the sum in the chat.
While a resident works at it its body is the work's (routine.vein_holds, the agent's orders held: agent_gate); hungry (or
the night, while sleep is a need at all — _no_sleep) — the body is let go a while (the agent eats), the work waits for it. A restart of the server or the
service: the work goes on from the parts not done (each looked at again).
"""
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import traceback

import ctl
import jsonio
import thresholds
import levelland as ll
import veinjob
import veinplan as vp

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = "lv"
LIVE = ("look", "dig", "fill")
FREE_SLOTS = 3
HUNGRY = thresholds.SAT_LEAVE_WORK  # 0.3: satiety share under which the body is let go to eat
REST = 15 * 60              # how long a body let go stays its own
NIGHT = (22, 5)             # game hours of sleep: the work waits (only while sleep is a need — _no_sleep)


def _no_sleep():
    """Sleep is off for everyone (mind.NEEDS_OFF, 12.11): the night is for work too (17.11 the player №3)."""
    try:
        import mind
        return mind.need_off(None, "rest")
    except Exception:      # noqa: BLE001
        return False

CLAIM = 20 * 60             # a part taken by a worker is its own this long
TRIES = 3
MAX_WORKERS = 4
THREADS = {}
LOCK = threading.Lock()
OPEN_STATES = LIVE + ("paused", "confirm")
# what digging the land gives (only what the work brought is carried off: what the bag held before stays — a crafter's
# stones and flint, 15.11 review)
EARTH_ITEM = re.compile(r"^(soil-|forestfloor|gravel-|sand-|muddygravel|claygravel|stone-|flint|clay-|rawclay|ore-|crystal|"
                        r"clearquartz)")
# a store named for earth or stone — never one of food, nor «разное» (it keeps food too)
EARTH_STORE = re.compile(r"(земл|грунт|камн|камен|глин|песок|песк|гравий|строймат|отвал)")
DEEPEST = 12                # a level this much under the ground of the place: a mistake to ask about, not a pit to dig
MARKS_R = 24                # how far round the speaker the corner marks are looked for


def folder(data):
    return os.path.join(data, "claudebots", "levels")


def path(data, n):
    return os.path.join(folder(data), "%d.json" % int(n))


def read(data, n):
    return ctl.read_json(path(data, n)) or None


def write(data, job):
    p = path(data, job["n"])
    jsonio.write(p, job)


def _flock(data):
    """The levellings' lock across processes (the service's threads, the agents' bot.py)."""
    import workplaces
    return workplaces._lock(data, "_levels")


def update(data, n, fn):
    with LOCK, _flock(data):
        job = read(data, n)
        if job is None:
            return None
        out = fn(job)
        write(data, job)
        return job if out is None else out


def jobs(data, vid=None, live=False):
    out = []
    try:
        names = os.listdir(folder(data))
    except OSError:
        return out
    for name in names:
        if not re.fullmatch(r"\d+\.json", name):
            continue
        j = ctl.read_json(os.path.join(folder(data), name))
        if not j or (vid is not None and j.get("vid") != vid) or (live and j.get("state") not in OPEN_STATES):
            continue
        out.append(j)
    return sorted(out, key=lambda j: j["n"])


def _next_n(data):
    return max([j["n"] for j in jobs(data)] + [0]) + 1


def log(job, text, bot=None, agent=True):
    job.setdefault("log", []).append([round(time.time()), text])
    del job["log"][:-40]
    if agent:
        for b in ([bot] if bot is not None else list(job.get("workers") or {})):
            job.setdefault("notes", {}).setdefault(str(b), []).append(text)


# ---- the village round the work ----

def _board(data):
    import village
    return village, village.load(data)


def place_of(data, bot):
    village, b = _board(data)
    vid = village.place_of(b, bot)
    return vid, village.village_of(b, vid) if vid is not None else None


def store_box(data, v):
    """[x1, z1, x2, z2] of the village's store: its storehouse building, else its stores (not the food vessels first)."""
    for box in (ctl.read_json(os.path.join(data, "claudebots", "buildings.json")) or {}).get("boxes") or []:
        if box.get("kind") == "storehouse" and v and box.get("village") == v.get("name"):
            b = box["box"]
            return [b[0], b[2], b[3], b[5]]
    stores = (v or {}).get("stores") or []
    rows = [s for s in stores if s.get("kind") != "storagevessel"] or stores
    if rows:
        xs, zs = [s["pos"][0] for s in rows], [s["pos"][2] for s in rows]
        return [min(xs), min(zs), max(xs), max(zs)]
    return None


def guards(data, v):
    """Rectangles not dug or heaped on: every building's box and a block round it, the stores, the village's fire."""
    out = []
    for box in (ctl.read_json(os.path.join(data, "claudebots", "buildings.json")) or {}).get("boxes") or []:
        b = box.get("box")
        if b and len(b) == 6:
            out.append([b[0] - 1, b[2] - 1, b[3] + 1, b[5] + 1])
    for s in (v or {}).get("stores") or []:
        p = s.get("pos")
        if p:
            out.append([p[0] - 1, p[2] - 1, p[0] + 1, p[2] + 1])
    for k in ("spot", "center"):
        p = (v or {}).get(k)
        if p:
            out.append([p[0] - 2, p[-1] - 2, p[0] + 2, p[-1] + 2])
    for p in (v or {}).get("plots") or []:
        a = p.get("area")
        if a and len(a) == 4:
            out.append([min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])])
    return out


def resolve(data, bot, spec, here=None):
    """The place of a parsed word (levelland.parse, or the agent's): (words, look rectangle, side or None, y or None, error).
    here: where «здесь» is (the speaker's feet)."""
    vid, v = place_of(data, bot)
    y = spec.get("y")
    if y is None and spec.get("levelOf"):
        ref_y = None
        if spec["levelOf"] == "склад":
            s = [s for s in (v or {}).get("stores") or [] if s.get("pos")]
            ref_y = s[0]["pos"][1] if s else None
        ref_y = ref_y or ((v or {}).get("spot") or [0, None])[1]
        y = int(ref_y) if ref_y else None
    if spec.get("zone"):
        import zones
        try:
            z = zones.get(data, spec["zone"])
        except ValueError as ex:
            return None, None, None, y, str(ex)
        u = ll.union(z["boxes"])
        return "зона «%s»" % z["name"], [u[0], u[2], u[3], u[5]], None, u[1], None
    if spec.get("rect"):
        r = spec["rect"]
        return "участок %d,%d–%d,%d" % tuple(r), r, None, y, None
    ref, side = spec.get("ref"), spec.get("side")
    box, words = None, None
    if ref == "склад":
        box = store_box(data, v)
        words = "склада"
        if box is None:
            return None, None, None, y, "у деревни нет склада — назови место иначе (здесь, x1,z1,x2,z2)"
    elif ref == "центр":
        c = (v or {}).get("spot") or (v or {}).get("center")
        if not c:
            return None, None, None, y, "у тебя нет деревни с серединой — назови место иначе"
        box, words = [c[0], c[-1], c[0], c[-1]], "середины деревни"
    elif ref == "дом":
        _, b = _board(data)
        h = (b["members"].get(str(bot)) or {}).get("home")
        if not h:
            return None, None, None, y, "своего дома нет — назови место иначе"
        box, words = [h[0], h[-1], h[0], h[-1]], "дома"
    else:
        p = here or (veinjob.Worker(data, bot, _entry(data, bot)).body().get("pos"))
        if not p:
            return None, None, None, y, "не знаю, где ты стоишь"
        x, z = int(math.floor(p[0])), int(math.floor(p[-1]))
        if spec.get("marks"):
            r = spec.get("r") or MARKS_R
            return "по ямкам-меткам", ll.around([x, z], r), None, y, None
        if not side:
            r = spec.get("r") or ll.HERE_R
            return "здесь (r=%d)" % r, ll.around([x, z], r), None, y, None
        box, words = [x, z, x, z], "этого места"
    if not side:
        r = spec.get("r") or ll.HERE_R + 4
        return "у %s (r=%d)" % (words, r), [box[0] - r, box[1] - r, box[2] + r, box[3] + r], None, y, None
    return "%s от %s" % (ll.SIDE_WORDS[side], words), ll.side_rect(box, side), side, y, None


# ---- begun, joined, let go ----

def start(data, bot, spec, by="agent", who=None, here=None, look_only=False, heap=None):
    """A new levelling of the bot's village (one that is live at the same place and level: joined instead). Words."""
    words, look, side, y, err = resolve(data, bot, spec, here)
    if err:
        return "нельзя: " + err
    mode = "zone" if spec.get("zone") else "marks" if spec.get("marks") else "level"
    if y is None and mode == "level":
        return ("нельзя: не сказано, до какой высоты — до=<высота> (как показывает игра под ногами: у склада стоишь на "
                "%s)" % (_yard_y(data, bot) or "?"))
    vid, v = place_of(data, bot)
    for j in jobs(data, vid, live=True):
        same = (j.get("zone") == spec.get("zone")) if mode == "zone" else (
            j.get("mode", "level") == mode and j.get("y") == y and _overlap(j["look"], look))
        if same:
            if str(bot) in (j.get("workers") or {}):
                return "уже выравниваю: %s" % line(j)
            return join(data, bot, j["n"])
        if who and j.get("from") == who and j.get("state") in ("look", "confirm"):
            update(data, j["n"], lambda jj: (jj.update(state="stopped"), log(jj, "заменено новым словом старосты")))
    job = {"vid": vid, "village": (v or {}).get("name"), "by": int(bot), "from": who, "why": by, "where": words,
           "mode": mode, "zone": spec.get("zone"), "look": look, "side": side, "y": int(y) if y is not None else None,
           "fill": bool(spec.get("fill")), "state": "look", "at": time.time(),
           "lookOnly": bool(look_only), "workers": {str(bot): {"t": time.time()}}, "done": [], "missed": {}, "tries": {},
           "claims": {}, "filled": 0, "covered": 0, "heaped": 0, "stored": 0, "notes": {}, "log": []}
    if heap:
        job["heap"] = {"centre": [int(heap[0]), int(heap[-1])], "named": True}
    log(job, "начато: %s%s%s%s" % (words, " до %d" % y if y is not None else "", ", засыпать низины" if job["fill"] else "",
                                    " (слово старосты %s)" % who if who else ""), agent=False)
    os.makedirs(folder(data), exist_ok=True)
    with LOCK, _flock(data):
        n = job["n"] = _next_n(data)
        write(data, job)
    if mode == "marks":
        return ("Раскопка №%d: иду смотреть ямки-метки по углам; что нашёл — скажу и спрошу, прежде чем копать "
                "(«выровнять да %d» — копать)." % (n, n))
    if mode == "zone":
        return ("Раскопка №%d: %s — иду смотреть, потом тело вынимает всё в зоне само, слоями сверху. «выровнять» — ход "
                "работы, «выровнять пауза» — тело снова твоё." % (n, words))
    return ("Выравнивание №%d: %s до %d. Сначала иду посмотреть место — что там выше %d, скажу и поставлю зону раскопки; "
            "потом тело срезает само, слоями сверху. «выровнять» — ход работы, «выровнять пауза» — тело снова твоё."
            % (n, words, y, y))


def _yard_y(data, bot):
    _vid, v = place_of(data, bot)
    s = [s for s in (v or {}).get("stores") or [] if s.get("pos")]
    return s[0]["pos"][1] if s else ((v or {}).get("spot") or [0, None])[1]


def _overlap(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def join(data, bot, n):
    def fn(j):
        if j.get("state") not in OPEN_STATES:
            return "нельзя: выравнивание №%d уже %s" % (n, STATE_RU.get(j.get("state"), j.get("state")))
        w = j.setdefault("workers", {})
        if str(bot) not in w and len(w) >= MAX_WORKERS:
            return "нельзя: на выравнивании №%d уже %d — хватает" % (n, len(w))
        w[str(bot)] = {"t": time.time()}
        if j.get("state") == "paused":
            j["state"] = "dig" if j.get("batches") is not None else "look"
            if j["state"] == "look":
                j["by"] = int(bot)              # (the one who began it gone: the one who comes looks)
        if j.get("fillBy") is not None and str(j["fillBy"]) not in w:
            j.pop("fillBy", None)
        log(j, "%s взялся помогать" % bot, agent=False)
        return "Помогаю с выравниванием №%d: %s" % (n, line(j, _names(data)))
    out = update(data, n, fn)
    return out if isinstance(out, str) else "нельзя: нет выравнивания №%d" % n


def leave(data, bot, n, why="пауза"):
    """The bot's body let go of the work (the others go on; nobody left — the work is paused)."""
    def fn(j):
        w = j.setdefault("workers", {})
        w.pop(str(bot), None)
        for k, c in list((j.get("claims") or {}).items()):
            if c[0] == int(bot):
                j["claims"].pop(k)
        if not w and j.get("state") in LIVE:
            j["state"] = "paused"
        log(j, "%s отошёл: %s" % (bot, why), agent=False)
        return "Выравнивание №%d: тело снова твоё (%s)%s." % (n, why, "; работа на паузе — «выровнять дальше»" if not w else
                                                                 "; остальные продолжают")
    out = update(data, n, fn)
    return out if isinstance(out, str) else "нельзя: нет выравнивания №%d" % n


def stop(data, n, why, by=None):
    def fn(j):
        j["state"] = "stopped"
        log(j, "остановлено: %s" % why)
        return "Выравнивание №%d остановлено: %s." % (n, why)
    out = update(data, n, fn)
    j = read(data, n) or {}
    if j.get("zone") and j.get("mode") != "zone":
        _zone_status(data, j["zone"], "retired")
    return out if isinstance(out, str) else "нельзя: нет выравнивания №%d" % n


def confirm(data, bot, n):
    """«выровнять да N»: the zone set from the marks dug — the work begins (the one who says it works at it)."""
    def fn(j):
        if j.get("state") != "confirm":
            return "нельзя: раскопка №%d не ждёт подтверждения (%s)" % (n, STATE_RU.get(j.get("state"), j.get("state")))
        j["state"] = "dig"
        j.setdefault("workers", {})[str(bot)] = {"t": time.time()}
        log(j, "подтверждено — копаю", agent=False)
        return "Раскопка №%d: копаю зону %s — %d блоков." % (n, j.get("zone"), sum(len(b) for b in j.get("batches") or []))
    out = update(data, n, fn)
    j = read(data, n) or {}
    if isinstance(out, str) and not out.startswith("нельзя") and j.get("zone"):
        _zone_status(data, j["zone"], "active")
    return out if isinstance(out, str) else "нельзя: нет раскопки №%d" % n


def _zone_status(data, zid, value):
    try:
        import zones
        zones.status(data, zid, value)
    except Exception:      # noqa: BLE001 — the zone's mark is the panel's; the work goes on without it
        pass


def open_zones(data, vid):
    """Dig zones of the village drawn by hand with no work at them: [(id, name)]."""
    try:
        import zones
        busy = {j.get("zone") for j in jobs(data, vid) if j.get("state") in OPEN_STATES}
        return [(zid, z["name"]) for zid, z in zones.registry(data)["zones"].items()
                if z.get("kind") == "dig" and z.get("place") == vid and z.get("status") in ("active", "planned")
                and zid not in busy and not (z.get("source") or {}).get("level")]
    except Exception:      # noqa: BLE001
        return []


def mine(data, bot):
    """The live job this bot works at, or None."""
    for j in jobs(data, live=True):
        if str(bot) in (j.get("workers") or {}):
            return j
    return None


def holds(data, bot):
    """The body is the levelling's now (the routine and the occupation hold their deeds; the agent's orders wait)."""
    try:
        j = mine(data, bot)
    except Exception:      # noqa: BLE001
        return False
    if not j or j.get("state") not in LIVE:
        return False
    w = j["workers"].get(str(bot)) or {}
    return float(w.get("rest") or 0) <= time.time() and not (j["state"] == "look" and int(j["by"]) != int(bot))


def owns(e):
    return e.get("type") == "task" and str(e.get("id", "")).startswith(PREFIX)


# ---- words ----

STATE_RU = {"look": "смотрю место", "confirm": "ждёт подтверждения (выровнять да N)", "dig": "срезаю", "fill": "засыпаю и покрываю", "done": "готово", "paused": "на паузе",
            "stopped": "остановлено", "failed": "сорвалось"}


def counts(j):
    """(dug cells, all cells, left on purpose)."""
    bs = j.get("batches") or []
    done = set(j.get("done") or [])
    dug = sum(int(j.get("dugIn", {}).get(str(i), len(b))) for i, b in enumerate(bs) if i in done)
    allc = sum(len(b) for b in bs)
    missed = sum(len(bs[int(i)]) for i in (j.get("missed") or {}) if int(i) < len(bs))
    return dug, allc, missed


def line(j, names=None):
    names = names or {}
    who = ", ".join(names.get(str(b), str(b)) for b in j.get("workers") or {}) or "никто"
    lv = j.get("y") is not None and j.get("mode", "level") == "level"
    s = "№%d %s%s — %s" % (j["n"], j.get("where") or "", " до %d" % j["y"] if lv else "",
                          STATE_RU.get(j.get("state"), j.get("state")))
    if j.get("zone"):
        s += " [зона %s]" % j["zone"]
    if j.get("batches") is not None:
        dug, allc, missed = counts(j)
        s += ": срезано %d из %d блоков" % (dug, allc)
        if missed:
            s += ", оставлено %d" % missed
        if j.get("fillCells"):
            s += ", засыпано %d из %d" % (j.get("filled", 0), len(j["fillCells"]))
    if j.get("state") in LIVE + ("paused",):
        s += "; работают: %s" % who
    if j.get("from"):
        s += " (просил староста %s)" % j["from"]
    return s


def turn_line(data, bot):
    """The village's levellings for a resident's turn (its own first): what is done, what is left, how to help."""
    try:
        vid, _v = place_of(data, bot)
        rows = [j for j in jobs(data, vid) if j.get("state") in OPEN_STATES
                or time.time() - float(j.get("ended") or 0) < 3 * 3600]
        drawn = open_zones(data, vid)
    except Exception:      # noqa: BLE001
        return ""
    if not rows and not drawn:
        return ""
    names = _names(data)
    out = []
    for j in rows:
        s = line(j, names)
        if j.get("state") in LIVE and str(bot) not in j.get("workers", {}) and len(j.get("workers") or {}) < MAX_WORKERS:
            s += " — помочь: выровнять помочь %d" % j["n"]
        if str(bot) in j.get("workers", {}):
            s += " — это твоя работа, тело ведёт её само (выровнять пауза — отойти)"
        out.append(s)
    for zid, name in drawn:
        out.append("зона раскопки «%s» (%s) нарисована, работы нет — взяться: выровнять зона %s" % (name, zid, zid))
    return "Выравнивание земли и раскопки в деревне: " + "; ".join(out)


def _entry(data, bot):
    """The bot's bots.json record (where its state and events are)."""
    try:
        return next((b for b in ctl.read_json(os.path.join(data, "claudebots", "bots.json")).get("bots", [])
                     if int(b["id"]) == int(bot)), {})
    except Exception:      # noqa: BLE001
        return {}


def _names(data):
    try:
        return {str(b["id"]): b.get("name") or str(b["id"]) for b in
                ctl.read_json(os.path.join(data, "claudebots", "bots.json")).get("bots", [])}
    except Exception:      # noqa: BLE001
        return {}


def status(data, bot, n=None):
    vid, _v = place_of(data, bot)
    rows = [j for j in jobs(data, vid) if n is None or j["n"] == n]
    if not rows:
        return "Выравниваний нет. Начать: выровнять <к западу от склада | здесь r=8 | x1,z1,x2,z2> до=<высота> [засыпать=да]"
    names = _names(data)
    out = []
    for j in rows[-4:] if n is None else rows:
        out.append(line(j, names))
        if j.get("seen"):
            out.append("  видел: " + j["seen"])
        if n is not None or j.get("state") in LIVE:
            for t, text in (j.get("log") or [])[-5:]:
                out.append("  %s %s" % (time.strftime("%H:%M", time.localtime(t)), text))
    return "\n".join(out)


# ---- the elder's word ----

PENDING_FOR = 3 * 3600      # a height said without a place waits this long for the place


def _pending_path(data):
    return os.path.join(folder(data), "pending.json")


def elder_word(data, bot, e):
    """The elder's line to this resident about levelling ground: the work begun or joined; words for its agent (scene.py
    shows them by the line), None — no such word. A height said without a place («холм снести по 111, давай покажу
    какой») waits for the place («срезать холмы западнее нашего склада») — the next line of the same elder."""
    spec = ll.parse(e.get("text"))
    if not spec:
        return None
    who = e.get("from") or "?"
    os.makedirs(folder(data), exist_ok=True)
    pend = ctl.read_json(_pending_path(data)) or {}
    key = "%s|%s" % (who, place_of(data, bot)[0])
    old = pend.get(key) or {}
    if time.time() - float(old.get("t") or 0) > PENDING_FOR:
        old = {}
    if spec.get("y") is None and not spec.get("levelOf"):
        spec["y"] = old.get("y")
        spec["fill"] = old.get("fill") if spec.get("fill") is None else spec["fill"]
    if spec.get("marks"):
        out = start(data, bot, spec, by="elder", who=who, here=e.get("pos"))
        if out.startswith("нельзя"):
            return "о раскопке по ямкам-меткам: " + out
        return ("о раскопке по ямкам-меткам — код уже начал: %s Ответь старосте коротко; скажешь ему, что нашёл, он "
                "согласится — выровнять да <N>" % out)
    named_place = bool(spec.get("side") or spec.get("ref"))
    if spec.get("y") is not None or not named_place:
        pend[key] = {"y": spec.get("y") or old.get("y"), "fill": spec.get("fill"), "t": time.time()}
        jsonio.write(_pending_path(data), pend)
    if not named_place:
        return ("о выравнивании земли%s, но где — не сказано: место назовёт староста или покажет — тогда выровнять здесь "
                "до=%s (или «к западу от склада» и т.п.); пока ничего не копай" % (
                    " до %d" % spec["y"] if spec.get("y") else "", spec.get("y") or "<высота>"))
    if spec.get("y") is None:
        return ("о выравнивании земли (%s), но до какой высоты — не сказано: спроси уровень (как показывает игра под ногами, "
                "у склада — %s), потом выровнять … до=<высота>" % (spec.get("ref") or "", _yard_y(data, bot) or "?"))
    out = start(data, bot, spec, by="elder", who=who, here=e.get("pos"))
    if out.startswith("нельзя"):
        return "о выравнивании земли: " + out
    return ("о выравнивании земли — код уже начал: %s Ответь старосте коротко своими словами; отказаться — выровнять стоп "
            "<N> 'почему'" % out)


# ---- the agent's side ----

FREE_VERBS = ("выровнять", "выравнять", "холм", "stop", "say", "tell", "status", "see", "где", "look", "eat", "help")


def agent_gate(data, bot, args, free):
    """(text, code) for bot.py while the levelling holds the body: its orders to the body wait; words go."""
    if not args or args[0] in FREE_VERBS or args[0] in free:
        return None
    if not holds(data, bot):
        return None
    j = mine(data, bot)
    return ("Тело ведёт выравнивание земли №%d (%s; «выровнять» — что сделано). Отвечай словами. Если нужно другое — "
            "сначала «выровнять пауза», потом приказ." % (j["n"], STATE_RU.get(j.get("state"))), 2)


def tick(brain):
    """From brains._poll: the work's words to this resident, its thread kept alive while the body is the work's."""
    data, bot = brain.runner.data, brain.id
    if not os.path.isdir(folder(data)):
        return
    for j in jobs(data):
        notes = (j.get("notes") or {}).get(str(bot)) or []
        if notes:
            update(data, j["n"], lambda jj: (jj.get("notes") or {}).pop(str(bot), None))
            for text in notes:
                brain.take({"type": "routine", "t": time.time(), "msg": "[выравнивание] " + text})
    j = mine(data, bot)
    if not j or not holds(data, bot):
        return
    key = (data, bot)
    th = THREADS.get(key)
    if th is not None and th.is_alive():
        return
    entry = getattr(brain, "entry", None) or _entry(data, bot)
    th = threading.Thread(target=run, args=(data, bot, j["n"], entry), daemon=True, name="level-%s" % bot)
    THREADS[key] = th
    th.start()
    try:                                    # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
        import chooser
        chooser.note(data, bot, "levelwork", "выравнивание земли №%s" % j.get("n"), current=chooser.occupation_now(data, bot))
    except Exception:      # noqa: BLE001
        pass


def run(data, bot, n, entry):
    w = Worker(data, bot, entry, n)
    try:
        w.go()
    except veinjob.Stop:
        pass
    except Exception as ex:      # noqa: BLE001 — the work stops for this body with its reason, the brain goes on
        try:
            with open(os.path.join(data, "claudebots", str(bot), "level-error.txt"), "a", encoding="utf-8") as f:
                f.write("%s\n%s\n" % (time.strftime("%d.%m %H:%M:%S"), traceback.format_exc()))
        except OSError:
            pass
        msg = leave(data, bot, n, "сорвалось: %s" % str(ex)[:160])
        update(data, n, lambda j: log(j, msg, bot))


# ---- the work ----

class Worker(veinjob.Worker):
    """The body at a levelling (veinjob.Worker's body, orders and walks; its own job file and order ids)."""

    def __init__(self, data, bot, entry, n):
        super().__init__(data, bot, entry)
        self.n = n
        self.base = None

    def job(self):
        return read(self.data, self.n) or {}

    def check(self):
        j = self.job()
        if j.get("state") not in LIVE or str(self.bot) not in (j.get("workers") or {}):
            raise veinjob.Stop()
        if float((j["workers"][str(self.bot)] or {}).get("rest") or 0) > time.time():
            raise veinjob.Stop()
        return j

    def note(self, text, agent=True):
        update(self.data, self.n, lambda j: log(j, text, self.bot if agent else None, agent))

    def tell_all(self, text):
        update(self.data, self.n, lambda j: log(j, text))

    def _order(self, argv, timeout):
        self.check()
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=PREFIX, PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        env.pop("CLAUDEBOT_IFIDLE", None)
        try:
            size = os.path.getsize(self.events)
        except OSError:
            size = 0
        cmd = [sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(self.bot)] + list(argv)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        m = re.search(r"\b(%s\d+)\b" % PREFIX, out)
        if not m:
            return "failed", out or "приказ не ушёл"
        oid = m.group(1)
        offset = max(0, size - 4000)
        deadline = time.time() + timeout
        while time.time() < deadline:
            evs, offset = ctl.read_events(self.events, offset)
            for e in evs:
                if e.get("id") == oid and e.get("state") in ("done", "failed", "stopped", "rejected", "ok", "dropped"):
                    if e.get("state") == "stopped":
                        # (someone stopped the body — the agent's `stop`, a player): this body leaves the work
                        msg = leave(self.data, self.bot, self.n, "приказ «%s» остановлен" % argv[0])
                        self.note(msg)
                        raise veinjob.Stop()
                    return e.get("state"), str(e.get("msg") or "")
            time.sleep(0.5)
            if int(time.time()) % 10 == 0:
                self.check()
        return "failed", "нет итога за %d с" % timeout

    def scan(self, box):
        """The land of a box: {(x, y, z): code}, air and water included."""
        for _ in range(6):
            st, msg = self.order(["scan", "box=" + json.dumps(box, separators=(",", ":"))], 60)
            if st in ("ok", "done"):
                g = vp.parse_scan(msg)
                if g is not None:
                    return g
            if "not loaded" not in msg:
                raise veinjob.Fail("осмотр %s не вышел: %s" % (box, msg[:160]))
            time.sleep(3)
        raise veinjob.Fail("место %s не загружается" % box)

    def read_land(self, rect, ylo, yhi, up=48):
        """The land over rect from ylo up: scan bands, a band higher while the ground reaches the top of what was read.
        (cells, columns, ylo, top read)."""
        cells, hi = {}, yhi
        ylo = max(1, ylo)                   # (the world's floor: a superflat stand's ground lies at y 2)
        for b in ll.bands(rect, ylo, yhi):
            cells.update(self.scan(b))
        cols = ll.columns(cells, rect, ylo, hi)
        while any(c["ceil"] for c in cols.values()) and hi < yhi + up:
            lo2, hi2 = hi + 1, hi + ll.BAND
            xs = [k[0] for k, c in cols.items() if c["ceil"]]
            zs = [k[1] for k, c in cols.items() if c["ceil"]]
            sub = [min(xs), min(zs), max(xs), max(zs)]
            for b in ll.bands(sub, lo2, hi2):
                cells.update(self.scan(b))
            hi = hi2
            cols = ll.columns(cells, rect, ylo, hi)
        return cells, cols, ylo, hi

    # -- needs --

    def needs(self):
        """Hungry, or the night: the body let go a while (the agent eats, sleeps), the work waits for it."""
        b = self.body()
        sat, top = b.get("sat"), b.get("satMax") or 1500
        why = None
        if sat is not None and float(sat) / max(1.0, float(top)) < HUNGRY:
            why = "голоден — поешь, потом работа продолжится сама"
        else:
            m = re.search(r"(\d{1,2}):(\d\d)\s*$", str((ctl.read_json(self.state_path) or {}).get("date") or ""))
            if m and (int(m.group(1)) >= NIGHT[0] or int(m.group(1)) < NIGHT[1]) and not _no_sleep():
                why = "ночь — отдых, утром продолжу"
        if why:
            def fn(j):
                w = j["workers"].get(str(self.bot))
                if w is not None:
                    w["rest"] = time.time() + REST
                log(j, "перерыв: " + why, self.bot)
            update(self.data, self.n, fn)
            raise veinjob.Stop()

    # -- the phases --

    def go(self):
        j = self.check()
        # What the bag held when this body took the work: never carried off as dug earth.
        w = j["workers"].get(str(self.bot)) or {}
        if w.get("bag0") is None:
            base = self._bag_counts()
            update(self.data, self.n, lambda jj: (jj["workers"].get(str(self.bot)) or {}).update(bag0=base))
            w["bag0"] = base
        self.base = w["bag0"]
        if j["state"] == "look":
            if int(j["by"]) != self.bot:
                raise veinjob.Stop()           # (the one who began it looks; the helpers come when the parts are made)
            self.look(j)
            j = self.check()
        while j["state"] == "dig":
            self.needs()
            if self.room() < FREE_SLOTS:
                self.unload(j)
            i = self.claim()
            if i is None:
                j = self.check()
                if self.all_dug(j):
                    update(self.data, self.n, lambda jj: jj.update(state="fill") if jj.get("state") == "dig" else None)
                else:
                    time.sleep(15)              # (the parts left are another's, or wait for one over them)
            else:
                self.dig(j, i)
            j = self.check()
        if j["state"] == "fill":
            if j.get("fillBy") is not None and str(j["fillBy"]) not in j.get("workers", {}):
                update(self.data, self.n, lambda jj: jj.pop("fillBy", None))
                j = self.check()
            if j.get("fillBy") not in (None, self.bot):
                leave(self.data, self.bot, self.n, "срезано, засыпку ведёт другой")
                raise veinjob.Stop()
            update(self.data, self.n, lambda jj: jj.update(fillBy=self.bot))
            self.fill(j)
            self.finish()

    def look(self, j):
        if j.get("mode") == "zone":
            return self.look_zone(j)
        if j.get("mode") == "marks":
            return self.look_marks(j)
        look = j["look"]
        mid = [(look[0] + look[2]) // 2, (look[1] + look[3]) // 2]
        feet = self.feet()
        # To the place first: the edge of the look nearest the body (a player walks up and looks).
        if math.dist([feet[0], feet[2]], mid) > 24:
            edge = [min(max(feet[0], look[0]), look[2]), min(max(feet[2], look[1]), look[3])]
            self.note("иду посмотреть: %s" % j["where"], agent=False)
            self.travel([edge[0], edge[1]], 900)
        ytop = j["y"] - 1
        if j.get("side"):
            cells, cols, ylo, yhi = self.read_land(look, ytop - 4, ytop + ll.BAND - 4)
        else:                               # (the place asked, and a block round it read: its edge's neighbours)
            cells, cols, ylo, yhi = self.read_land([look[0] - 1, look[1] - 1, look[2] + 1, look[3] + 1], ytop - 4,
                                                   ytop + ll.BAND - 4)
        vid, v = place_of(self.data, self.bot)
        g = guards(self.data, v)
        if j.get("side"):
            area = ll.work_area(cols, ytop, [look[0] + 1, look[1] + 1, look[2] - 1, look[3] - 1], g)
        else:
            area = list(look)
        tops = sorted(c["top"] for c in cols.values() if c["top"] is not None)
        ground = tops[len(tops) // 2] if tops else ytop
        if ytop < ground - DEEPEST:
            self.end_look("до %d — это на %d ниже земли тут (%d): похоже, ошибка в высоте; переспроси, до какой высоты "
                          "срезать" % (j["y"], ground - ytop, ground + 1))
            return
        p = ll.plan(cells, cols, ytop, area, j.get("fill"), g) if area else {"dig": [], "fill": [], "cover": [], "kept": {}, "floors": {}}
        seen = ll.seen_words(j["where"], j["y"], cols, area or look, p, look if j.get("side") else None)
        self.set_work(j, p, seen, area or look, cols, after="dig")

    def end_look(self, why, state="stopped"):
        def fn(jj):
            jj["state"], jj["ended"] = state, time.time()
            log(jj, why, self.bot)
        update(self.data, self.n, fn)
        j = self.job()
        self.say(("%s, " % j["from"] if j.get("from") else "") + why)
        if j.get("zone") and j.get("mode") != "zone":
            _zone_status(self.data, j["zone"], "retired")

    def make_zone(self, j, boxes, status):
        """The dig zone of the work in the village's zones (the panel's «Мир → Зоны»): its id, or None."""
        if j.get("zone") or not boxes:
            return j.get("zone")
        try:
            import zones
            zid = "dig-%d" % j["n"]
            zones.define(self.data, zid, ("Раскопка №%d: %s" % (j["n"], j.get("where") or ""))[:100], "dig", boxes,
                         place=j.get("vid"), source={"level": j["n"], "by": self.bot, "from": j.get("from")})
            zones.status(self.data, zid, status)
            return zid
        except Exception as ex:      # noqa: BLE001 — the work goes on without the panel's zone
            self.note("зону раскопки не записать: %s" % str(ex)[:120], agent=False)
            return None

    def set_work(self, j, p, seen, area, cols, after="dig"):
        """The plan made the work: its parts, its zone; the words said."""
        bs = ll.batches(p["dig"])
        zid = j.get("zone")
        if bs and j.get("mode") != "zone":
            zid = self.make_zone(j, ll.zone_boxes(p["dig"]), "planned" if after == "confirm" else "active")
        if zid and j.get("mode") != "zone":
            seen += "; зона раскопки %s" % zid
        area = area

        def fn(jj):
            jj.update(area=area, seen=seen, batches=[[c[:3] for c in b] for b in bs], zone=zid,
                      codes=[[c[3] for c in b] for b in bs], deps=ll.deps(bs), fillCells=p["fill"], cover=p["cover"],
                      kept=p["kept"], lookedAt=time.time(), groundTop=_tops(cols))
            if jj.get("state") != "look":
                return
            if jj.get("lookOnly") or (not bs and not p["fill"]):
                jj["state"], jj["ended"] = "done", time.time()
            elif after == "confirm":
                jj["state"] = "confirm"
                jj["workers"] = {}
            else:
                jj["state"] = "dig"
            log(jj, "посмотрел — " + seen, self.bot)
        update(self.data, self.n, fn)
        j = self.job()
        if j.get("state") == "done" and zid and j.get("mode") != "zone":
            _zone_status(self.data, zid, "retired" if bs else "depleted")
        whom = ("%s, " % j["from"]) if j.get("from") else ""
        tail = {"dig": ". Начинаю копать сверху.", "confirm": ". Копать так? (да — начну)"}.get(j.get("state"), ".")
        self.say("%sпосмотрел %s" % (whom, seen[:1].lower() + seen[1:] if seen else "") + tail)

    def look_zone(self, j):
        """A zone drawn by hand: everything natural in its boxes, as they are (no steps: the zone is what was asked)."""
        import zones
        z = zones.get(self.data, j["zone"])
        u = ll.union(z["boxes"])
        self.walk_to([u[0], u[2], u[3], u[5]], j)
        rect = [u[0] - 1, u[2] - 1, u[3] + 1, u[5] + 1]
        cells, cols, _lo, _hi = self.read_land(rect, u[1] - 1, u[4] + 1, up=12)
        vid, v = place_of(self.data, self.bot)
        p = ll.zone_plan(cells, z["boxes"], guards(self.data, v))
        seen = "%s (%d..%d × %d..%d, высота %d..%d): вынуть %d блоков" % (
            j["where"], u[0], u[3], u[2], u[5], u[1], u[4], len(p["dig"]))
        if p["kept"]:
            seen += "; не трогаю: " + ", ".join("%s %d" % (ll.KEPT_RU.get(k, k), n) for k, n in p["kept"].items())
        _zone_status(self.data, j["zone"], "active")
        self.set_work(j, p, seen, [u[0], u[2], u[3], u[5]], cols)

    def look_marks(self, j):
        """Corner marks a player dug (a block, or a short shaft, taken out at the corners), in sight round the place: the
        zone from them, said back, the digging only after «да» (a wrong guess caught before a block goes)."""
        look = j["look"]
        self.walk_to(look, j)
        feet = self.feet()
        cells, cols, _lo, _hi = self.read_land(look, feet[1] - 8, feet[1] + 8, up=16)
        marks = ll.find_marks(cols)
        rect, why = ll.marks_rect(marks)
        if rect is None:
            self.end_look("ямки-метки: %s. Выкопай по блоку в углах (2 по диагонали или 4), на ровном месте, и позови "
                          "снова" % why, "failed")
            return
        bottom = j["y"] if j.get("y") is not None else min(m[2] for m in marks) + 1
        tops = [c["top"] for (x, z), c in cols.items() if c["top"] is not None
                and rect[0] <= x <= rect[2] and rect[1] <= z <= rect[3]]
        high = max(tops) if tops else bottom
        if high < bottom:
            self.end_look("ямки нашёл (%d..%d × %d..%d), но выше %d там земли нет — копать нечего"
                          % (rect[0], rect[2], rect[1], rect[3], bottom), "done")
            return
        box = [rect[0], bottom, rect[1], rect[2], high, rect[3]]
        vid, v = place_of(self.data, self.bot)
        p = ll.zone_plan(cells, [box], guards(self.data, v))
        seen = ("нашёл %d угловые ямки: %d..%d × %d..%d, глубина до %d (встанешь на %d) — ставлю зону раскопки, %d блоков"
                % (len(marks), rect[0], rect[2], rect[1], rect[3], bottom, bottom, len(p["dig"])))
        if p["kept"]:
            seen += "; не трогаю: " + ", ".join("%s %d" % (ll.KEPT_RU.get(k, k), n) for k, n in p["kept"].items())
        update(self.data, self.n, lambda jj: jj.update(y=bottom))
        self.set_work(self.job(), p, seen, rect, cols, after="confirm")

    def walk_to(self, rect, j):
        mid = [(rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2]
        feet = self.feet()
        if math.dist([feet[0], feet[2]], mid) > 24:
            edge = [min(max(feet[0], rect[0]), rect[2]), min(max(feet[2], rect[1]), rect[3])]
            self.note("иду посмотреть: %s" % j["where"], agent=False)
            self.travel([edge[0], edge[1]], 900)

    def claim(self):
        """The next part for this body: not done, not another's, nothing over it left; the nearest of the highest layer."""
        feet = self.feet()

        def fn(j):
            bs = j.get("batches") or []
            done = set(j.get("done") or []) | {int(k) for k in (j.get("missed") or {})}
            now = time.time()
            claims = {int(k): c for k, c in (j.get("claims") or {}).items() if now - c[1] < CLAIM}
            mine_ = [i for i, c in claims.items() if c[0] == self.bot and i not in done]
            if mine_:
                return mine_[0]
            best = None
            for i, b in enumerate(bs):
                if i in done or i in claims:
                    continue
                if any(d not in done for d in j["deps"][i]):
                    continue
                key = (-b[0][1], math.dist([feet[0], feet[2]], [b[0][0], b[0][2]]))
                if best is None or key < best[0]:
                    best = (key, i)
            if best is None:
                j["claims"] = {str(k): c for k, c in claims.items()}
                return -1
            claims[best[1]] = [self.bot, now]
            j["claims"] = {str(k): c for k, c in claims.items()}
            return best[1]
        i = update(self.data, self.n, fn)
        return None if not isinstance(i, int) or i < 0 else i

    def all_dug(self, j):
        done = set(j.get("done") or []) | {int(k) for k in (j.get("missed") or {})}
        return all(i in done for i in range(len(j.get("batches") or [])))

    def dig(self, j, i):
        held = j.get("held") or {}
        cells = [c for c in j["batches"][i] if int(held.get("%d,%d" % (c[0], c[2]), -999)) <= c[1]]
        if not cells:                       # (all under a block left above them: not dug from under it)
            def skip(jj):
                jj.get("claims", {}).pop(str(i), None)
                jj.setdefault("missed", {})[str(i)] = "под оставленным блоком"
                jj.setdefault("dugIn", {})[str(i)] = 0
                jj.setdefault("done", []).append(i)
            update(self.data, self.n, skip)
            return
        x, y, z = cells[0]
        feet = self.feet()
        if math.dist([feet[0], feet[2]], [x, z]) > 20:
            self.travel([x, y + 1, z], 600)
        st, msg = self.order(["dig", "cells=" + json.dumps(cells, separators=(",", ":")), "only=" + ll.DIG_ONLY,
                              "want=true"], 900)
        xs, ys, zs = zip(*cells)
        look = self.scan([min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)])
        left = [c for c in cells if ll.NATURAL.match(look.get(tuple(c), "air"))]
        weak = veinjob.TOO_WEAK.search(msg)
        why = veinjob.reason(msg)

        def fn(jj):
            jj.get("claims", {}).pop(str(i), None)
            if not left:
                jj.setdefault("done", []).append(i)
                jj.get("tries", {}).pop(str(i), None)
                return
            t = int(jj.setdefault("tries", {}).get(str(i)) or 0) + 1
            jj["tries"][str(i)] = t
            if weak or t >= TRIES or "refus" in msg or "protected" in msg or "claim" in msg:
                jj.setdefault("missed", {})[str(i)] = (("нужна кирка: " + weak.group(0)) if weak else (why or msg[:120]))
                jj.setdefault("dugIn", {})[str(i)] = len(cells) - len(left)
                jj.setdefault("done", []).append(i)
                jj["missed"][str(i)] = jj["missed"][str(i)][:160]
                for c in left:
                    k = "%d,%d" % (c[0], c[2])
                    jj.setdefault("held", {})[k] = max(int(jj["held"].get(k, -999)), c[1])
                log(jj, "оставил %d блоков слоя %d у %d %d: %s" % (len(left), y, x, z, jj["missed"][str(i)]), agent=False)
        update(self.data, self.n, fn)
        if "bag is full" in msg:
            self.unload(self.job())

    # -- the earth --

    def room(self):
        slots, used, _kept = self.bag()
        return slots - used

    def _bag_counts(self):
        out = {}
        for it in self.body().get("bag") or []:
            c = str(it.get("code") or "").split(":")[-1]
            out[c] = out.get(c, 0) + int(it.get("n") or it.get("count") or it.get("size") or 1)
        return out

    def earth(self):
        """[(code, n)] of the dug earth in the bag: what the work brought (what the bag held before it stays)."""
        base = self.base or {}
        out = {}
        for c, n in self._bag_counts().items():
            if EARTH_ITEM.match(c) and n - int(base.get(c, 0)) > 0:
                out[c] = n - int(base.get(c, 0))
        return sorted(out.items(), key=lambda kv: (0 if kv[0].startswith("soil-") else 1, kv[0]))

    def lay_fill(self, cells, label):
        """Earth blocks of the bag laid in cells (a fill, a cover): the soil first. How many were laid."""
        pool = [c for c, n in self.earth() if ll.FILL_ITEM.match(c) for _ in range(n)]
        cells = cells[:len(pool)]
        if not cells:
            return 0
        laid = 0
        for k in range(0, len(cells), 16):
            part = [c[:3] + [pool[k + m]] for m, c in enumerate(cells[k:k + 16])]
            st, msg = self.order(["build", "cells=" + json.dumps(part, separators=(",", ":"))], 600)
            m = re.search(r"placed (\d+)", msg)
            laid += int(m.group(1)) if m else 0
        self.note("%s: положил %d" % (label, laid), agent=False)
        return laid

    def unload(self, j):
        """A full bag: the earth into the hollows of the work (when asked), a store of the village without food, else the
        spoil heap; what does not lie in a heap (stones, flint) beside it."""
        j = self.job()
        fills = j.get("fillCells") or []
        at = int(j.get("filled") or 0)
        if at < len(fills):
            part = fills[at:at + 32]
            self.lay_fill(part, "засыпка низин")
            update(self.data, self.n, lambda jj: jj.update(filled=int(jj.get("filled") or 0) + len(part)))
        if self.room() >= FREE_SLOTS + 2:
            return
        if self.to_stores():
            return
        self.to_heap()
        if self.room() < FREE_SLOTS:
            msg = leave(self.data, self.bot, self.n, "сумка полна землёй, а сложить её некуда — скажи, где отвал: "
                                                      "выровнять отвал=x,z (или поставь сундук под землю у склада)")
            self.note(msg)
            raise veinjob.Stop()

    def to_stores(self):
        """The earth into the village's stores that keep no food (a chest or a crate named for it); True when the bag has
        room after."""
        _vid, v = place_of(self.data, self.bot)
        stores = [s for s in (v or {}).get("stores") or [] if s.get("pos") and s.get("kind") != "storagevessel"
                  and EARTH_STORE.search(str(s.get("holds") or "").lower())]
        if not stores:
            return False
        put = 0
        for code, n in self.earth():
            for s in stores:
                st, msg = self.order(["store", "what==" + code, "n=%d" % n, "pos=" + json.dumps(s["pos"], separators=(",", ":"))], 300)
                if st in ("done", "ok") and re.search(r"put [1-9]", msg):
                    put += 1
                    break
        update(self.data, self.n, lambda jj: jj.update(stored=int(jj.get("stored") or 0) + put))
        return self.room() >= FREE_SLOTS + 2

    def heap_place(self, j):
        """The heap's centre and its land: (centre [x, z], base top, columns) — the named one, else beside the work; a
        heap full (j["heapsFull"]) — the next place round the first."""
        h = j.get("heap") or {}
        full = [list(c) for c in j.get("heapsFull") or []]
        _vid, v = place_of(self.data, self.bot)
        g = guards(self.data, v)
        area = j.get("area") or j["look"]
        centre = (v or {}).get("spot") or (v or {}).get("center") or [area[0], 0, area[1]]
        first = h["centre"] if h.get("named") else ll.heap_spot(j["look"], area, [centre[0], centre[-1]])
        tries = ([h["centre"]] if h.get("centre") else []) + [first] + [
            [first[0] + dx, first[1] + dz] for dx, dz in ((0, 12), (0, -12), (12, 0), (-12, 0), (12, 12), (-12, -12),
                                                          (12, -12), (-12, 12))]
        ytop = j["y"] - 1
        for c in tries:
            if list(c) in full:
                continue
            rect = ll.around(c, ll.HEAP_R)
            named = bool(h.get("named")) and list(c) == list(h["centre"])
            if not named and any(_overlap(rect, r) for r in g + [area]):
                continue
            cells, cols, _lo, _hi = self.read_land(rect, ytop - 6, ytop + 10, up=0)
            bad = sum(1 for k, col in cols.items() if col["what"] or col["top"] is None)
            if bad > 3 and not named:
                continue
            base = h.get("base") if list(h.get("centre") or []) == list(c) else None
            if base is None:
                base = (cols.get(tuple(c)) or {}).get("top") or ytop
            update(self.data, self.n, lambda jj: jj.update(heap={"centre": list(c), "base": base, "named": named}))
            return c, base, cols
        return None, None, None

    def to_heap(self):
        """The earth of the bag poured in the heap (a full one — the next beside it); stones, flint and such laid in a pile
        at its foot."""
        laid_all, where = 0, None
        for _ in range(4):
            j = self.job()
            blocks = [(code, n) for code, n in self.earth() if ll.FILL_ITEM.match(code)]
            n = sum(k for _c, k in blocks)
            if not n:
                break
            c, base, cols = self.heap_place(j)
            if c is None:
                break
            spots = ll.heap_cells(cols, tuple(c), base, n)
            laid = self.lay_fill(spots, "отвал у %d %d" % (c[0], c[1])) if spots else 0
            laid_all += laid
            where = where or c
            if len(spots) < n:              # the heap took all it holds
                update(self.data, self.n, lambda jj: (jj.setdefault("heapsFull", []).append(list(c)), jj.pop("heap", None)
                                                      if not (jj.get("heap") or {}).get("named") else None))
            if not laid:
                break
        j = self.job()
        c = (j.get("heap") or {}).get("centre") or where
        if c is not None:
            base = (j.get("heap") or {}).get("base") or j["y"] - 1
            foot = [c[0] + ll.HEAP_R + 1, base + 1, c[1]]
            for code in [code for code, _n in self.earth() if not ll.FILL_ITEM.match(code)]:
                self.order(["lay", "what=" + code, "cells=" + json.dumps([foot], separators=(",", ":"))], 300)
        update(self.data, self.n, lambda jj: jj.update(heaped=int(jj.get("heaped") or 0) + laid_all))
        if laid_all and not j.get("heapSaid"):
            update(self.data, self.n, lambda jj: (jj.update(heapSaid=True),
                                                   log(jj, "землю складываю отвалом у %d %d (другое место: выровнять "
                                                           "отвал=x,z)" % (where[0], where[1]))))

    def fill(self, j):
        """The hollows filled to the level, a top of stone or gravel covered with soil (dug out first)."""
        j = self.job()
        fills = j.get("fillCells") or []
        at = int(j.get("filled") or 0)
        laid = 0
        for again in range(2):              # (a second pass: a cell a part left — a build answers «were there» for the rest)
            k = at if again == 0 else 0
            while k < len(fills):
                self.needs()
                part = fills[k:k + 32]
                if not [c for c, _n in self.earth() if ll.FILL_ITEM.match(c)]:
                    break
                laid += self.lay_fill(part, "засыпка низин")
                k += len(part)
                update(self.data, self.n, lambda jj: jj.update(filled=max(int(jj.get("filled") or 0), k)))
        if fills and laid == 0 and at < len(fills):
            self.note("засыпать нечем: вынутой земли в сумке нет — низин осталось %d" % (len(fills) - at))
        cover = (j.get("cover") or [])[int(j.get("covered") or 0):]
        soil = sum(n for c, n in self.earth() if c.startswith("soil-"))
        cover = cover[:soil]
        if cover:
            st, msg = self.order(["dig", "cells=" + json.dumps(cover, separators=(",", ":")), "only=" + ll.DIG_ONLY,
                                  "want=true"], 900)
            laid = self.lay_fill(cover, "почва поверх камня")
            update(self.data, self.n, lambda jj: jj.update(covered=int(jj.get("covered") or 0) + laid))

    def finish(self):
        if [c for c, _n in self.earth()]:
            if not self.to_stores():
                self.to_heap()
        j = self.job()
        left = sum(n for _c, n in self.earth())
        dug, allc, missed = counts(j)
        zone_left = None
        if j.get("zone"):
            # The zone looked at once more: the natural blocks still in it, but those the plan leaves (steps, trees, water).
            try:
                import zones
                boxes = zones.get(self.data, j["zone"])["boxes"]
                planned = {tuple(c) for b in j.get("batches") or [] for c in b}
                seen = {}
                for b in boxes:
                    for sb in ll.bands([b[0], b[2], b[3], b[5]], b[1], b[4]):
                        seen.update(self.scan(sb))
                zone_left = sum(1 for k, c in seen.items() if ll.NATURAL.match(c) and k in planned)
                _zone_status(self.data, j["zone"], "depleted" if zone_left == 0 else "paused")
            except Exception:      # noqa: BLE001 — no look after: the parts' own looks stand
                zone_left = None
        reasons = sorted({w.split(":")[0] for w in (j.get("missed") or {}).values()})
        text = "%s %s%s: вынуто %d блоков из %d%s%s%s%s." % (
            "Выровнял" if j.get("mode", "level") == "level" else "Раскопал", j.get("where") or "",
            " до %d" % j["y"] if j.get("mode", "level") == "level" else "", dug, allc,
            ", оставлено %d (%s)" % (missed, ", ".join(reasons)[:120]) if missed else "",
            ", низин засыпано %d" % j.get("filled", 0) if j.get("fillCells") else "",
            ", в отвал %d" % j.get("heaped", 0) if j.get("heaped") else "",
            ", почвой покрыто %d" % j.get("covered", 0) if j.get("covered") else "") + (
            " Зона %s пуста." % j["zone"] if zone_left == 0 else " В зоне %s осталось %d блоков." % (j["zone"], zone_left)
            if zone_left else "") + (
            " В сумке осталось земли %d — сложить некуда (отвал=x,z или сундук под землю)." % left if left else "")
        whom = ("%s, " % j["from"]) if j.get("from") else ""
        self.say(whom + text[0].lower() + text[1:])

        def fn(jj):
            jj["state"], jj["ended"] = "done", time.time()
            log(jj, text)
        update(self.data, self.n, fn)


def _tops(cols):
    """{"x,z": top} of the ground read (for the panel and a look again)."""
    return {"%d,%d" % k: c["top"] for k, c in cols.items() if c["top"] is not None}
