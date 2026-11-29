"""The vein worked by its plan with the body — the code's work, not the agent's (22.10 e456: «чтобы НПС не
смотрел самостоятельно, а я имел план…»; e457: «в этой жиле, что добывал код, осталось ещё очень много кварца, но НПС его
проигнорировал» — Клод's `vein` took 96 blocks an order, three orders, then his agent called the rest out of reach; e455:
out of the working his «иду перегонами» failed on its first leg ten times over).

A resident sees a block of ore (its agent's `vein`, a look that names ore) → start(): the job claudebots/<N>/vein-job.json,
carried by a thread of the service (tick() from brains._poll) through its phases:
  survey — the land read box by box (`scan`) round the block seen, the vein followed to its ends, the way the body walks
           out read on to the sky (veinplan.unread_way), else the land over the place up to the sky for a stair
           (veinplan.vein_cells, sky_found);
  plan   — veinplan.make_plan(): the steps in order, the way out, the trips; claudebots/veins/<id>.json; a line in the
           place's chat and to the agent;
  dig    — CHUNK steps an order (`dig cells=…`: the mod walks to each block and picks up what falls), the body taken to
           the chunk's place by the plan's walk first when it is far; each chunk looked at after (a scan): a step done
           is open now; one not — missed, with the mod's reason; two chunks in a row with nothing done — the land read
           again and the rest planned anew;
  trip   — the bag nearly full: to the place the work began, out by the plan's way (goto path, route=true: its steps a
           block each, room over them), home (`travel`), the bag into the stores (`storeall`), and back in the same way;
  done   — all steps tried: a last trip, the vein's sum in the chat.
While the job lives the agent's body orders are held (agent_gate, bot.py): it talks; `жила пауза|стоп` hands the body
back. Its orders' ids start with «v» (owns()): their ends are this file's, not the agent's.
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
import veinplan as vp

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = "v"
CHUNK = 16                  # steps an order
CHUNK_SPAN = 8              # blocks from the place an order began to the place of one of its steps
MAX_TILES = 48
EXIT_TILES = 24             # boxes read for the way out on foot past the vein's
SKY_TILES = 10              # boxes read up over the place for a stair (no way out on foot)
METRO_FROM = 600            # farther than this a walk to the work goes by the translocators that work (macros.METRO_FROM)
APPROACH = 6                # steps of the plan's walk to a chunk's place over which the body is taken there by it
LIVE = ("survey", "plan", "dig", "trip", "finish")
FREE_SLOTS = 3              # a trip when fewer places are free in the bag
HUNGRY = thresholds.SAT_ABS_VEIN_MEAL  # 450 (30 %, was 400 before 28.11), in the mod's satiety units (0..1500), not a share: satiety under which a trip ends with a meal
SAID_AGAIN = 6 * 3600       # a vein's plan said in the place's chat once in this long, however often it is taken up again
THREADS = {}
LOCK = threading.Lock()
ORE_ITEM = re.compile(r"^(ore-|stone-|clearquartz|crystal|nugget-|gem-|flint|coal|lignite|anthracite|gravel-|sand-|soil-)")
# The game's tiers (assets: itemtypes/tool/pickaxe.json toolTierByType; blocktypes/stone/rock.json, crackedrock.json — 2;
# ore-graded.json, ore-ungraded.json requiredMiningTierByType, the rest of the ores 2): what a pickaxe of a metal breaks.
PICK_TIER = {"copper": 2, "gold": 2, "silver": 2, "tinbronze": 3, "bismuthbronze": 3, "blackbronze": 3, "iron": 4,
             "meteoriciron": 4, "steel": 5}
ORE_TIER = {"flint": 0, "limonite": 3, "hematite": 3, "magnetite": 3, "quartz": 3, "bituminouscoal": 3, "anthracite": 3,
            "borax": 3, "cinnabar": 3, "pentlandite": 4, "uranium": 4, "wolframite": 4, "rhodochrosite": 4, "diamond": 4,
            "emerald": 4, "chromite": 5, "platinum": 5, "ilmenite": 5}
PICK_WORDS = {2: "медная или лучше", 3: "бронзовая или железная", 4: "железная или стальная", 5: "стальная"}
# The mod's dig stopped for want of a tool (Mining.cs): «bare hands are too weak for rock-granite (tier 0, needs 2, a pickaxe)».
TOO_WEAK = re.compile(r"(?:bare hands are|my (\S+) is) too weak for (\S+) \(tier (\d+), needs (\d+)(?:, a pickaxe)?\)")


def tier_needed(code):
    """The tier of pickaxe the block of the plan needs (0: none — soil, gravel)."""
    code = str(code or "")
    m = vp.mineral(code)
    if m:
        return ORE_TIER.get(m, ORE_TIER.get(m.split("_")[0], 2))
    return 2 if code.startswith(("rock-", "crackedrock-")) else 0


GIVE_UP = 3                 # places a block was hit from in vain: then the plans leave it (and say so)


def note_bad_stand(vein, cell, stand):
    """The plan's place `stand` the body hit `cell` from in vain, kept in the vein's file (veinplan: not from there again)."""
    k = "%d,%d,%d" % tuple(int(v) for v in cell[:3])
    ps = vein.setdefault("badStands", {}).setdefault(k, [])
    p = [int(v) for v in stand[:3]]
    if p not in ps:
        ps.append(p)


def bad_stands(vein):
    """{cell: [stands]} of the vein's file: the places its blocks were hit from in vain."""
    out = {}
    for k, ps in (vein.get("badStands") or {}).items():
        try:
            c = tuple(int(v) for v in k.split(","))
        except ValueError:
            continue
        out[c] = [tuple(int(v) for v in p[:3]) for p in ps if isinstance(p, list) and len(p) >= 3]
    return out


def carried_bad(data, continues, ore):
    """The badStands of the earlier veins `continues` names, for the cells of `ore`: {"x,y,z": [stands]}."""
    bad = {}
    for vid in continues or {}:
        for c, ps in bad_stands(vp.load(data, vid) or {}).items():
            if c in ore:
                k = "%d,%d,%d" % c
                have = bad.setdefault(k, [])
                have += [list(p) for p in ps if list(p) not in have]
    return bad


def left_to_try(vein):
    """The ore the plan left or missed that a plan made again may still get (not given up): [cell]."""
    plan = vein.get("plan") or {}
    steps = plan.get("steps") or []
    gave = {c for c, ps in bad_stands(vein).items() if len(ps) >= GIVE_UP}
    out = [tuple(x["c"]) for x in plan.get("left") or [] if not x.get("gaveUp") and vp.family(x.get("code"))]
    for k in vein.get("missed") or {}:
        n = int(k)
        if 0 < n <= len(steps) and vp.family(steps[n - 1]["code"]):
            out.append(tuple(steps[n - 1]["c"]))
    return [c for c in out if c not in gave]


class Stop(Exception):
    """The job was paused or stopped from outside (the agent, the admin): the thread ends quietly."""


class Fail(Exception):
    pass


# ---- the job's file ----

def job_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "vein-job.json")


def read_job(data, bot):
    return ctl.read_json(job_path(data, bot)) or None


def write_job(data, bot, job):
    jsonio.write(job_path(data, bot), job)


def update(data, bot, fn):
    with LOCK:
        job = read_job(data, bot) or {}
        fn(job)
        write_job(data, bot, job)
        return job


def active(data, bot):
    job = read_job(data, bot)
    return bool(job and job.get("phase") in LIVE)


def owns(e):
    return e.get("type") == "task" and str(e.get("id", "")).startswith(PREFIX)


def start(data, bot, seed=None, why="", by="agent", entry=None, plan_only=False):
    """A new job (the old one done, paused or stopped is replaced). Words for the one who asked. entry: where the work
    begins (a place the resident walked to the vein by), read from afar — the body stays where it is; plan_only: the plan
    made and shown, the body not taken till «жила дальше» (a vein a resident saw before, its plan wanted now)."""
    old = read_job(data, bot)
    if old and old.get("phase") in LIVE:
        return "план жилы уже ведётся (%s): «жила» — где он" % old.get("phase")
    job = {"phase": "survey", "seed": [int(v) for v in seed[:3]] if seed else None, "why": why, "by": by,
           "at": time.time(), "notes": [], "log": [[round(time.time()), "начато: %s" % (why or by)]]}
    if entry:
        job["entry"] = [int(v) for v in entry[:3]]
    if plan_only:
        job["planOnly"] = True
    with LOCK:
        write_job(data, bot, job)
    return "жилу читает код целиком и строит план выработки; тело ведёт план само. «жила» — план и ход работы"


def set_phase(data, bot, phase, why):
    """жила пауза|стоп|дальше (the agent, the admin)."""
    def fn(job):
        job["phase"] = phase
        job.setdefault("log", []).append([round(time.time()), why])
        del job["log"][:-40]
    return update(data, bot, fn)


# ---- the agent's side ----

def agent_gate(data, bot, args, free):
    """(text, code) for bot.py, or None: its `vein` to dig starts the plan; while the plan holds the body, its other
    orders to the body are held."""
    if not args:
        return None
    verb = args[0]
    kv = dict(a.split("=", 1) for a in args[1:] if "=" in a)
    if verb == "vein" and str(kv.get("act", "dig")).lower() != "look":
        seed = None
        for k in ("at", "pos"):
            if kv.get(k):
                try:
                    seed = [int(float(v)) for v in re.split(r"[ ,]+", kv[k].strip("[]"))][:3]
                except ValueError:
                    seed = None
        return start(data, bot, seed, "агент: vein %s" % " ".join(args[1:]), "agent"), 0
    if verb in ("stop", "жила", "vein") or verb in free:
        return None
    job = read_job(data, bot)
    if job and job.get("phase") in LIVE:
        return ("Тело ведёт план жилы (%s; «жила» — что сделано и что дальше). Отвечай словами. Если игрок просит другое "
                "— сначала «жила пауза» (или «жила стоп»), потом приказ." % job.get("phase"), 2)
    return None


ORE_AT = re.compile(r'"code":"((?:ore|crystalizedore)-[a-z_-]+)","pos":\[(-?\d+),(-?\d+),(-?\d+)\]')


def notice(brain, e):
    """A result of the agent's own order that shows ore in sight (vein act=look, a vein dug with ore left): the plan
    begins by itself (19:05: «как только НПС… видит первый её блок, должен запускаться скрипт»)."""
    if e.get("type") != "task" or e.get("state") not in ("done", "ok"):
        return
    msg = str(e.get("msg") or "")
    if not msg.startswith("vein "):
        return
    data, bot = brain.runner.data, brain.id
    if (ctl.read_json(os.path.join(data, "claudebots", str(bot), "miner.json")) or {}).get("scout"):
        return          # the base's scout measures chunk after chunk (prospector.py): a vein it sees is the map's, not its work
    job = read_job(data, bot)
    if job and (job.get("phase") in LIVE or job.get("phase") in ("paused", "stopped")
                and time.time() - float(job.get("at") or 0) < 3600):
        return          # (one paused or stopped by someone lately: not begun again behind their back)
    m = ORE_AT.search(msg)
    left = re.search(r'"left":(\d+)', msg)
    if m:
        seed = [int(m.group(2)), int(m.group(3)), int(m.group(4))]
    elif left and int(left.group(1)) > 0:
        seed = None
    else:
        return
    start(data, bot, seed, "увидел жилу (%s)" % (m.group(1) if m else "руда рядом"), "auto")


def tick(brain):
    """From brains._poll: the job's words to the agent, its thread kept alive."""
    data, bot = brain.runner.data, brain.id
    try:
        sweep(data, bot)                # (finds over veins finished before: written dug — e240)
    except Exception:      # noqa: BLE001 — no finds, no veins: nothing to write
        pass
    p = job_path(data, bot)
    if not os.path.exists(p):
        return
    with LOCK:
        job = read_job(data, bot)
        if not job:
            return
        notes = job.get("notes") or []
        if notes:
            job["notes"] = []
            write_job(data, bot, job)
    for n in notes:
        brain.take({"type": "routine", "t": time.time(), "msg": "[жила] " + n})
    if job.get("phase") not in LIVE:
        return
    key = (data, bot)
    th = THREADS.get(key)
    if th is not None and th.is_alive():
        return
    entry = getattr(brain, "entry", None) or next((b for b in ctl.read_json(os.path.join(data, "claudebots", "bots.json"))
                                                   .get("bots", []) if int(b["id"]) == int(bot)), None)
    th = threading.Thread(target=run, args=(data, bot, entry), daemon=True, name="vein-%s" % bot)
    THREADS[key] = th
    th.start()
    try:                                    # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
        import chooser
        chooser.note(data, bot, "veinjob", "план жилы: %s" % str(job.get("phase") or "")[:40])
    except Exception:      # noqa: BLE001
        pass


def run(data, bot, entry):
    w = Worker(data, bot, entry)
    try:
        w.go()
    except Stop:
        pass
    except Exception as ex:      # noqa: BLE001 — the job stops with its reason, the brain goes on
        try:
            with open(os.path.join(data, "claudebots", str(bot), "vein-error.txt"), "a", encoding="utf-8") as f:
                f.write("%s\n%s\n" % (time.strftime("%d.%m %H:%M:%S"), traceback.format_exc()))
        except OSError:
            pass
        w.end("failed", "план жилы остановлен: %s" % str(ex)[:200])


# ---- the work ----

class Worker:
    def __init__(self, data, bot, entry):
        self.data, self.bot, self.entry = data, int(bot), entry or {}
        self.events = os.path.join(data, *self.entry.get("events", "claudebots/%d/events.jsonl" % self.bot).split("/"))
        self.state_path = os.path.join(data, *self.entry.get("state", "claudebots/%d/state.json" % self.bot).split("/"))
        self.name = self.entry.get("name") or str(bot)
        self.broke = []                 # «my pickaxe-iron broke» of the orders (Wear.cs): the agent hears none of them

    # -- the body and its orders --

    def body(self):
        return (ctl.read_json(self.state_path) or {}).get("bot") or {}

    def feet(self):
        p = self.body().get("pos")
        if not p:
            raise Fail("нет состояния тела (сервер молчит?)")
        return [int(math.floor(p[0])), int(math.floor(p[1] + 0.01)), int(math.floor(p[2]))]

    def bag(self):
        """(slots, used, kept): the bag's places, those taken, those of what stays in it (tools, food, all but mined)."""
        b = self.body()
        try:
            from routine import bag_slots
            slots = 16 + sum(bag_slots(g) for g in b.get("gear") or [])
        except Exception:      # noqa: BLE001
            slots = 16
        items = b.get("bag") or []
        kept = sum(1 for i in items if not ORE_ITEM.match(str(i.get("code") or "")))
        return slots, len(items), kept

    def picks(self):
        """The pickaxes the body has in its hands and its bag: [(tier, code)], the best first."""
        from carried import hand_stack
        b = self.body()
        hands = b.get("hands") or {}
        codes = [(hand_stack(hands.get(k)) or {}).get("code") for k in ("right", "left")]
        codes += [i.get("code") for i in b.get("bag") or []]
        out = []
        for c in codes:
            c = str(c or "").split(":")[-1]
            if c.startswith("pickaxe-"):
                out.append((PICK_TIER.get(c.split("-")[1], 0), c))
        return sorted(out, reverse=True)

    def check(self):
        job = read_job(self.data, self.bot) or {}
        if job.get("phase") not in LIVE:
            raise Stop()
        return job

    def order(self, argv, timeout=900):
        """An order through ctl.py (its id «v…»), waited for: (state, msg). One the server's restart cut off (or dropped,
        or refused while it was down) is given again when it is up — the plan goes on (22.10 20:22 live: a deploy of
        another session restarted the server while Клод walked to his working, «interrupted: the server restarted»)."""
        for _ in range(4):
            st, msg = self._order(argv, timeout)
            if not re.search(r"server restarted|server was down|сервер не отвечает|dropped:", msg):
                return st, msg
            self.note("сервер перезапускался — повторяю «%s»" % argv[0], agent=False)
            for _ in range(60):             # up to 5 minutes for the server
                time.sleep(5)
                self.check()
                if time.time() - float((ctl.read_json(self.state_path) or {}).get("ts") or 0) < 10:
                    break
        return st, msg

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
                if e.get("id") == oid and e.get("state") == "progress" and re.search(r"\bbroke\b", str(e.get("msg") or "")):
                    self.broke.append(str(e.get("msg")))
                if e.get("id") == oid and e.get("state") in ("done", "failed", "stopped", "rejected", "ok", "dropped"):
                    if e.get("state") == "stopped":
                        if (read_job(self.data, self.bot) or {}).get("phase") in LIVE:     # («жила стоп» stays a stop)
                            self.end("paused", "приказ «%s» остановлен — план жилы на паузе («жила дальше» — "
                                     "продолжить)" % argv[0])
                        raise Stop()
                    return e.get("state"), str(e.get("msg") or "")
            time.sleep(0.5)
            if int(time.time()) % 10 == 0:
                self.check()
        return "failed", "нет итога за %d с" % timeout

    def travel(self, goal, timeout=1200):
        """A walk far (`travel`: legs over the land), taken again from where it stopped while each try brings the body
        nearer (22.10 20:25 live: Клод's second leg to the working «no path», the chain stopped after two — the next try,
        legs from where he stood, is another way). (state, msg) of the last try."""
        target = [goal[0], goal[1] if len(goal) == 3 else self.feet()[1], goal[-1]]
        flat = lambda: math.dist([self.feet()[0], self.feet()[2]], [target[0], target[2]])
        was = flat()
        if was > METRO_FROM:
            # Far: by the translocators that work, as the agent's `travel` goes (macros.metro_trip; 23.10 e471 live: Клод
            # at the base, the player's mine 6.4 km off through Центральная → Узловая — the mod's travel walks it all).
            trip = None
            import macros
            try:
                os.environ.setdefault("CLAUDEBOT_DATA", self.data)      # (metro.plan reads ctl.data_path(); the service sets it)
                trip = macros.metro_trip(self.feet(), [target[0], target[2]], events=self.events)
            except macros.Fail as ex:
                # A translocator on the way that did not send the body again and again: not stood in once more, nor walked
                # into by `travel` after it (25.10 e481: the plan and travel by turns, four times 40 s in Центральная's).
                return "failed", str(ex)
            except Exception:      # noqa: BLE001 — no way by them: on foot as before
                trip = None
            if trip:
                self.note("иду через телепорты: %s" % trip[1], agent=False)
                self.order(["raw", json.dumps({"do": "seq", "steps": trip[0], "label": "жила: через телепорты к %d %d" % (
                    target[0], target[2])}, ensure_ascii=False)], timeout * 2)
                was = flat()
                if was <= 3:
                    return "done", "через телепорты"
        for _ in range(4):
            st, msg = self.order(["travel", ",".join("%d" % v for v in goal)], timeout)
            now = flat()
            if st in ("done", "ok") or now <= 3 or was - now < 4:
                return st, msg
            was = now
        return st, msg

    def scan(self, box):
        for _ in range(5):
            st, msg = self.order(["scan", "box=" + json.dumps(box, separators=(",", ":"))], 60)
            if st in ("ok", "done"):
                g = vp.parse_scan(msg)
                if g is not None:
                    return g
            if "not loaded" not in msg:
                raise Fail("скан %s не вышел: %s" % (box, msg[:160]))
            time.sleep(3)
        raise Fail("место %s не загружается" % box)

    def say(self, text):
        try:
            self.order(["say", "to=place", "text=" + text], 30)
        except Stop:
            raise
        except Exception:      # noqa: BLE001 — words are not the work
            pass

    def note(self, text, agent=True):
        def fn(job):
            job.setdefault("log", []).append([round(time.time()), text])
            del job["log"][:-40]
            if agent:
                job.setdefault("notes", []).append(text)
        update(self.data, self.bot, fn)

    def go_on(self, phase, **more):
        """The job on to its next phase — unless it was paused or stopped from outside meanwhile."""
        def fn(job):
            if job.get("phase") in LIVE:
                job["phase"] = phase
                job.update(more)
        return update(self.data, self.bot, fn)

    def end(self, phase, text):
        def fn(job):
            job["phase"] = phase
            job.setdefault("log", []).append([round(time.time()), text])
            del job["log"][:-40]
            job.setdefault("notes", []).append(text)
        update(self.data, self.bot, fn)

    # -- the phases --

    def go(self):
        job = self.check()
        if job.get("phase") == "survey":
            self.survey(job)
            job = self.check()
        if job.get("phase") == "plan":
            self.make(job)
            job = self.check()
        while job.get("phase") in ("dig", "trip"):
            if job.get("phase") == "trip":
                self.trip(job)
            else:
                self.dig(job)
            job = self.check()
        if job.get("phase") == "finish":
            self.finish(job)

    def survey(self, job):
        here = tuple(job["entry"]) if job.get("entry") else self.feet()
        seed = tuple(job["seed"]) if job.get("seed") else None
        if seed and math.dist(here, seed) > 12 and not job.get("entry"):
            # A vein named from afar («жила начать x,y,z» at home): to it first, the work begins where the body stands.
            self.note("иду к жиле %s" % " ".join(map(str, seed)), agent=False)
            st, msg = self.travel(seed, 1200)
            here = self.feet()
            if math.dist(here, seed) > 12:
                raise Fail("до жилы не дошёл (%s)" % msg[:200])
        grid, tiles = {}, set()
        queue = [vp.tile_of(here)] + ([vp.tile_of(seed)] if seed else [])
        ore = set()
        while queue and len(tiles) < MAX_TILES:
            t = queue.pop(0)
            if t in tiles:
                continue
            grid.update(self.scan(vp.tile_box(t)))
            tiles.add(t)
            if seed is not None and seed not in grid:
                continue                    # (the block named: its box comes next in the queue)
            if seed is None or vp.family(grid.get(seed)) is None:
                # (the block named is dug already: the ore nearest it, else the ore nearest where the work begins)
                seed = (self.seen_ore(grid, seed) if seed else None) or self.seen_ore(grid, here)
                if seed is None:
                    if len(tiles) == 1:     # the ore in sight may lie in the next box
                        queue += [(t[0] + dx, t[1] + dy, t[2] + dz) for dx, dy, dz in vp.FACES]
                    continue
            ore, need = vp.vein_cells(grid, seed)
            # The vein as earlier plans read it: its cells still ore are its parts too, however much of it is worked out
            # between them (e471 live 23:36: 55 of the 388 blocks left, the rest beyond 8 rows of the working).
            for c in self.earlier(grid.get(seed), ore):
                if c in ore:
                    continue
                if c not in grid:
                    need.add(vp.tile_of(c))
                elif vp.family(grid[c]) == vp.family(grid[seed]):
                    more, need2 = vp.vein_cells(grid, c)
                    ore |= more
                    need |= need2
            todo = sorted(need - tiles, key=lambda n: math.dist(n, vp.tile_of(seed)))
            queue = [n for n in todo if n not in tiles] + [n for n in queue if n not in todo]
        if seed is None or not ore:
            self.end("failed", "руды в виду не нашёл: плана нет" + self.left_near(here))
            raise Stop()
        # The way out: on foot as the body came in, read on past the vein's boxes; none — the land over the place up to
        # the sky, a box higher each time, for a stair.
        walk = self.read_out(grid, tiles, here)
        for _ in range(SKY_TILES):
            if walk or vp.sky_found(grid, here):
                break
            hx, _hy, hz = vp.tile_of(here)
            top = max(u[1] for u in tiles if u[0] == hx and u[2] == hz)
            grid.update(self.scan(vp.tile_box((hx, top + 1, hz))))
            tiles.add((hx, top + 1, hz))
        fam = vp.family(grid[seed])
        vid = vp.new_id(self.data, seed)
        cells = sorted([list(c) + [grid[c]] for c in ore])
        vein = {"id": vid, "bot": self.bot, "name": self.name, "fam": fam, "seed": list(seed), "entry": here,
                "at": time.time(), "tiles": sorted(list(t) for t in tiles), "cells": cells, "grid": vp.grid_pack(grid),
                "mined": [], "missed": {}, "trips": 0, "planV": 0, "sky": bool(walk) or vp.sky_found(grid, here),
                "continues": dict(getattr(self, "continues", {}))}
        # The places its blocks were hit from in vain by the plans before (the same vein taken up again, `vein at=` from
        # the agent after «не достаю»): not planned from them again, read before this vein's file is written over.
        bad = carried_bad(self.data, vein["continues"], ore)
        if bad:
            vein["badStands"] = bad
        vp.save(self.data, vein)

        def fn(j):
            j["phase"] = "plan"
            j["vein"] = vid
            j["seed"] = list(seed)
        update(self.data, self.bot, fn)
        self.note("жила %s прочитана: %d блоков, %d коробок скана%s" % (
            fam, len(ore), len(tiles), "" if vein["sky"] else " (неба над местом не дочитал)"), agent=False)

    def earlier(self, code, ore):
        """The cells of earlier veins of this mineral that share a block with `ore` (the plans' files); their ids and
        when their plans were made in self.continues (the same vein taken up again)."""
        fam = vp.family(code)
        if not hasattr(self, "_earlier"):
            self._earlier = [(v.get("fam"), {tuple(c[:3]) for c in v.get("cells") or []}, v.get("id"),
                              float(v.get("planAt") or v.get("at") or 0)) for v in vp.all_veins(self.data)]
        out = set()
        self.continues = getattr(self, "continues", {})
        for f, cells, vid, at in self._earlier:
            if f == fam and cells & ore:
                out |= cells
                self.continues[vid] = at
        return out

    def left_near(self, here, r=32):
        """Words for a look that found no ore: the blocks of ore this resident's plans left near here, with why and how
        to take one (25.10 e480 live: the hematite's plan ended 10:05 «52 блоков руды, не взято 1» — 505542 81 507890,
        «can't see it from where I stand»; at 10:11 the agent's `vein` from 12 m off: «руды в виду не нашёл: плана нет»,
        and nobody knew where the last block was)."""
        # The last plan worked here only: an older one's leavings were the next one's work (its steps' numbers are of
        # plans made again, no way to tell which of its cells were taken after).
        mine = [v for v in vp.all_veins(self.data) if int(v.get("bot") or 0) == self.bot and v.get("plan")
                and math.dist(v.get("seed") or here, here) <= 2 * r]
        if not mine:
            return ""
        v = max(mine, key=lambda v: float(v.get("planAt") or v.get("at") or 0))
        plan = v["plan"]
        left = [(tuple(c["c"]), c.get("why") or "") for c in plan.get("left") or []]
        left += [(tuple(plan["steps"][int(k) - 1]["c"]), why) for k, why in (v.get("missed") or {}).items()
                 if int(k) - 1 < len(plan["steps"]) and vp.family(plan["steps"][int(k) - 1]["code"])]
        left = [(c, why) for c, why in left if math.dist(c, here) <= r]
        if not left:
            return ""
        best = min((math.dist(c, here), c, why, len(left)) for c, why in left)
        d, c, why, n = best
        xyz = ",".join(str(v) for v in c)
        return ("; мои планы оставили здесь руды: %d бл., ближний %s в %d м%s — «vein at=%s» начнёт план с него"
                % (n, " ".join(str(v) for v in c), round(d), " («%s»)" % why if why else "", xyz))

    def said_lately(self, vein):
        """The plan of a vein taken up again (its cells an earlier plan's, made within SAID_AGAIN): the place's chat heard
        «План выработки жилы…» then — not again (e478: 23:36 and 23:40 twice for the same hematite)."""
        return any(time.time() - at < SAID_AGAIN for vid, at in (vein.get("continues") or {}).items())

    def seen_ore(self, grid, here):
        """The nearest block of ore with an open face within 8 blocks: the one it saw."""
        best = None
        for c, code in grid.items():
            if not vp.family(code) or math.dist(c, here) > 8:
                continue
            if not any(vp.is_open(grid.get((c[0] + fx, c[1] + fy, c[2] + fz))) for fx, fy, fz in vp.FACES):
                continue
            if best is None or math.dist(c, here) < math.dist(best, here):
                best = c
        return best

    def read_out(self, grid, tiles, here):
        """The way out on foot read on (grid and tiles grow): box after box where the walk from here goes on past what was
        read, till it comes out under the sky or EXIT_TILES boxes are read. True: a walk out is read (or here is under the
        sky). 23.10 e471 live: the player's staircase down to the hematite left the vein's boxes at y 103, the plan saw no
        way out on foot and cut a stair of its own up to the land — «клод… начал выкапываться на поверхность вместо того
        чтобы просто копать руду»."""
        for _ in range(EXIT_TILES + 1):
            land = vp.Land(grid)
            start = vp.start_of(land, here)
            if land.surface(start):
                return True
            walk = vp.walk_out(land, start)
            if walk:
                t = vp.sky_unsure(grid, walk[-1])       # (a cave's high roof at the edge of what was read is no sky)
                if t is None or t in tiles:
                    return True
                more = [t]
            else:
                more = [t for t in vp.unread_way(grid, start) if t not in tiles]
                if not more:
                    return False
            if len(tiles) >= MAX_TILES + EXIT_TILES:
                return False
            try:
                grid.update(self.scan(vp.tile_box(more[0])))
            except Fail as ex:
                self.note("путь наружу дальше не прочитал: %s" % str(ex)[:120], agent=False)
                return False
            tiles.add(more[0])
        return False

    def make(self, job, again=False):
        vein = vp.load(self.data, job["vein"])
        grid = vp.grid_unpack(vein["grid"])
        ore = {tuple(c[:3]) for c in vein["cells"] if vp.family(grid.get(tuple(c[:3]))) == vein["fam"]}
        slots, used, kept = self.bag()
        # A plan made again in the middle of the work goes on with the section the work was in: from the place of the
        # last step taken (not from the start again, the body sent back to the vein's first corner).
        old = (vein.get("plan") or {}).get("steps") or []
        done = int(vein.get("next") or 0)
        begin = old[min(done, len(old)) - 1]["stand"] if again and done and old else None
        # Cells the body failed at twice wait for the end (the glean tries them once more): no loop on them (e471).
        avoid = [tuple(int(v) for v in k.split(",")) for k, n in (vein.get("tries") or {}).items() if n >= 2]
        # The places a block was hit from in vain are not planned again: another place, or a way cut to it; a block failed
        # from GIVE_UP places is left, and said so (18.11 e220 «Проба» Гостомысл: three blocks of copper planned from the
        # same places plan after plan, «dug nothing», the vein «выбрана» with them left three times over).
        bad = bad_stands(vein)
        gave = {c for c in ore if len(bad.get(c, ())) >= GIVE_UP}
        plan = vp.make_plan(grid, ore - gave, vein["entry"], {"free": slots - used, "slots": slots, "kept": kept},
                            begin=begin, avoid=avoid, bad_stands=bad)
        plan["left"] = (plan.get("left") or []) + [
            {"c": list(c), "code": grid.get(c), "why": "не далось телу ни с одного из %d мест — оставлено" % len(bad[c]),
             "gaveUp": True} for c in sorted(gave)]
        vein["plan"] = plan
        vein["planV"] = int(vein.get("planV") or 0) + 1
        vein["planAt"] = time.time()
        vein["next"] = 0
        vp.save(self.data, vein)

        def fn(j):
            # (one paused or stopped from outside meanwhile stays so: 25.10 e480 live, the agent's «жила стоп» at 09:34:25
            # was undone by the plan made again two seconds later — «его тут же перезапустил инженер»)
            if j.get("phase") in LIVE:
                j["phase"] = "paused" if j.get("planOnly") and not again else "dig"
            j["next"] = 0
            j["fails"] = 0
        job = update(self.data, self.bot, fn)
        line = "%s жила %s у %s: %s" % ("новый план:" if again else "План:", vein["fam"], " ".join(map(str, vein["seed"])),
                                      vp.summary(plan))
        if job.get("phase") == "paused":
            self.note(line + ". План ждёт: «жила дальше» — пойти и копать по нему; «жила» — список шагов.")
            raise Stop()
        if job.get("phase") not in LIVE:
            raise Stop()
        # A plan made again is the same vein worked on: in the job's log, no word to the agent (e478 live 23.10 23:47–00:06:
        # «новый план» five times in 30 minutes, 188 → 66 blocks, each a turn «тело ведёт план само» — 15–17 turns, $0.5).
        self.note(line + ". Тело ведёт план само; «жила» — список шагов.", agent=not again)
        if not again and not self.said_lately(vein):
            self.say("План выработки жилы %s (%d блоков): %d шагов, %s. Список — «Мир → Карта → Руды» в уголке админа." % (
                vein["fam"], plan["ore"], len(plan["steps"]),
                "выход ходом" if plan["exit"]["kind"] == "walk" else "сначала лестница наружу" if plan["exit"]["kind"] == "stair"
                else "выхода по плану нет"))

    def dig(self, job):
        vein = vp.load(self.data, job["vein"])
        steps = vein["plan"]["steps"]
        i = int(job.get("next") or 0)
        if job.get("replan"):
            update(self.data, self.bot, lambda j: j.pop("replan", None))
            self.again(job, "план заново по слову админа")
            return
        if i >= len(steps):
            missed = [k for k in vein.get("missed") or {} if vp.family(steps[int(k) - 1]["code"])]
            left = [x for x in vein["plan"].get("left") or [] if not x.get("gaveUp")]      # (given up: not tried again)
            if (missed or left) and not job.get("gleaned"):
                # The ore a walk or a reach missed, or the plan left (under gravel in a plan of before the overburden):
                # the land read again and the rest planned anew, once (22.10 live: Клод left 4 of 112 by a cell the
                # game's way would not take).
                update(self.data, self.bot, lambda j: j.update(gleaned=True))
                vein["tries"] = {}              # (the cells put off: tried once more now)
                vp.save(self.data, vein)
                self.again(job, "добрать пропущенное и оставленное: %d блоков руды" % (len(missed) + len(left)))
                return
            self.go_on("finish")
            return
        # A pickaxe that breaks what is left, in the hands or the bag, before the walk to the work and each chunk: none —
        # to the stores for one, or the plan waits with why; no blow of bare hands (25.10 e480).
        need = max([tier_needed(s["code"]) for s in steps[i:]] + [int(job.get("needTier") or 0)])
        if need and (self.picks() or [(0, "")])[0][0] < need:
            self.no_pick(job, need)
            return
        # The way out is cut before anything else, a full bag or not: a trip needs it (22.10 sandbox: the bag full of the
        # last work at the start, the trip went first, «no way out on foot», the plan failed in 10 s).
        n_exit = sum(1 for s in steps if s["kind"] == "exit")
        start = vein["plan"]["start"]
        near = lambda: min(math.dist(self.feet(), s["stand"]) for s in steps) <= 16
        if not near():
            # Away from the work (a plan made from afar, the work taken up again from home): to where it begins.
            # By the plan's way out where it walks (to its top over the land, then down its cells — the way a trip comes
            # back in), not the mod's travel to a place under the ground (e471: 24 blocks under the player's mine mouth).
            self.note("иду к выработке %s" % " ".join(map(str, start)), agent=False)
            ex = vein["plan"]["exit"]
            msg = ""
            if len(ex.get("path") or []) > 1 and (ex["kind"] == "walk" or i >= n_exit):
                try:
                    self.back(vein, None)
                except Fail as f:
                    msg = str(f)
            if not near():
                st, msg = self.travel(start, 1200)
            if not near():
                raise Fail("до выработки не дошёл: %s" % msg[:200])
        slots, used, _kept = self.bag()
        if i >= n_exit and slots - used < FREE_SLOTS:
            self.go_on("trip")
            return
        chunk = steps[i:min(i + CHUNK, n_exit)] if i < n_exit else steps[i:i + CHUNK]
        # One order works one place: it ends before a step whose place is far from where the order began (a section left
        # for the next), so the mod's pick-up after it walks that place only, not back over the vein.
        for k in range(1, len(chunk)):
            if math.dist(chunk[k]["stand"], chunk[0]["stand"]) > CHUNK_SPAN:
                chunk = chunk[:k]
                break
        cells = [s["c"] for s in chunk]
        self.approach(vein, chunk[0]["stand"])
        self.broke = []
        # Each block with the plan's place to hit it from: the mod walks there, not at the block in the rock (e471).
        st, msg = self.order(["dig", "cells=" + json.dumps(cells, separators=(",", ":")),
                              "stands=" + json.dumps([s["stand"] for s in chunk], separators=(",", ":"))], 1200)
        xs, ys, zs = zip(*cells)
        box = [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
        wide = [box[0] - 2, box[1] - 1, box[2] - 2, box[3] + 2, box[4] + 2, box[5] + 2]     # (the places and steps round it too)
        if (wide[3] - wide[0] + 1) * (wide[4] - wide[1] + 1) * (wide[5] - wide[2] + 1) <= 4096:
            box = wide
        if (box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1) <= 4096:
            look = self.scan(box)
        else:                                   # (a chunk spread wide: a look at each of its cells)
            look = {}
            for c in cells:
                look.update(self.scan(list(c) + list(c)))
        why = reason(msg)
        weak = TOO_WEAK.search(msg)
        if weak:
            # Stopped for want of a tool (the pickaxe broke, or one too weak for the rock): the blocks left are no body's
            # failure — not put off, not planned anew; the chunk goes on from its first block not taken, with a pickaxe.
            # 25.10 e480 live 09:32–09:34: both of Клод's iron pickaxes broke, «bare hands are too weak» eight times, the
            # plan made again seven times over it, 44 → 24 blocks, the cells counted as the body's misses.
            first = next((k for k, s in enumerate(chunk) if not vp.is_open(look.get(tuple(s["c"])))), len(chunk))
            for s in chunk[:first]:
                if vp.family(s["code"]):
                    vein["mined"].append(s["n"])
            vein["next"] = i + first
            vp.save(self.data, vein)
            told = max(int(weak.group(4)), int(job.get("needTier") or 0))
            job = update(self.data, self.bot, lambda j: j.update(next=i + first, needTier=told, fails=0))
            self.note("шаги %d–%d: выкопано %d, дальше нечем: %s" % (i + 1, i + len(chunk), first, weak.group(0)), agent=False)
            self.no_pick(job, max([told] + [tier_needed(s["code"]) for s in steps[i + first:]]))
            return
        done = 0
        full = "bag is full" in msg
        # Gravel or sand come down into what was taken (one taken with something loose beside it after all): the land
        # read again and planned anew — the fall cleared from the top as overburden, the plan not given up.
        fell = [s for s in chunk if vp.loose(look.get(tuple(s["c"]))) and not vp.loose(s["code"])]
        for s in chunk:
            c = tuple(s["c"])
            if vp.is_open(look.get(c)):
                done += 1
                if vp.family(s["code"]):
                    vein["mined"].append(s["n"])
            else:
                vein["missed"][str(s["n"])] = why or "не выкопан"
                k = "%d,%d,%d" % c
                tries = vein.setdefault("tries", {})
                tries[k] = int(tries.get(k) or 0) + 1
                if not full and s.get("stand"):
                    # (a bag full stopped the order: its blocks were not tried, the place is no failure)
                    note_bad_stand(vein, c, s["stand"])
        vein["next"] = i + len(chunk)
        vp.save(self.data, vein)

        def fn(j):
            j["next"] = i + len(chunk)
            j["fails"] = 0 if done else int(j.get("fails") or 0) + 1
            if full and j.get("phase") in LIVE:
                j["phase"] = "trip"
        job = update(self.data, self.bot, fn)
        if self.broke:
            self.note("сломалось в работе: %s — при себе кирок: %s" % (
                "; ".join(self.broke[:3]), ", ".join(c for _t, c in self.picks()) or "ни одной"))
        self.note("шаги %d–%d: выкопано %d из %d%s" % (i + 1, i + len(chunk), done, len(chunk),
                                                     "; " + why if why and done < len(chunk) else ""), agent=False)
        if fell:
            self.again(job, "осыпалось сыпучее в %d клеток — зачищаю сверху" % len(fell))
        elif job.get("fails", 0) >= 2:
            self.again(job, "два куска подряд ничего не вышло (%s)" % (why or "?"))
        elif done < len(chunk) and i + len(chunk) < len(steps):
            # Steps missed: the plan after them stood on them dug (a way through one, a place on one) — the rest planned
            # anew on the land as the look after this chunk shows it (23.10 e471 sandbox: one block of the vein left out of
            # reach, the next chunk's way and places were on it — 3 of 16, the body on a floor that was to be dug).
            self.again(job, "промахов в куске %d — дальше по земле, как она есть" % (len(chunk) - done), look=look)

    def again(self, job, why, look=None):
        """The rest planned anew: on the land read again (all its boxes), or — look: a scan just taken round the work —
        on the land the plan knows (its steps done open) with that look over it."""
        vein = vp.load(self.data, job["vein"])
        if look is not None:
            land = self.land_now(vein)
            grid = dict(land.grid)
            grid.update({c: "air" for c in land.dug})
            grid.update(look)
        else:
            if int(vein.get("rescans") or 0) >= 12:
                self.end("finish", "план жилы переделывался 12 раз — заканчиваю: " + why)
                return
            grid = {}
            for t in vein["tiles"]:
                grid.update(self.scan(vp.tile_box(tuple(t))))
            # (a plan of before e471, or the way out changed: the walk out read on again)
            tiles = {tuple(t) for t in vein["tiles"]}
            self.read_out(grid, tiles, vein["entry"])
            vein["tiles"] = sorted(list(t) for t in tiles)
            vein["rescans"] = int(vein.get("rescans") or 0) + 1
        vein["grid"] = vp.grid_pack(grid)
        # The missed steps were the old plan's: counted, and the new plan's steps start clean.
        vein["missedBefore"] = int(vein.get("missedBefore") or 0) + len(vein.get("missed") or {})
        vein["missed"] = {}
        vp.save(self.data, vein)
        self.note("план переделываю: %s" % why, agent=False)
        self.make(job, again=True)

    def walk(self, points, why):
        pts = [[p[0] + .5, p[1], p[2] + .5] for p in points]
        st, msg = self.order(["goto", "path=" + json.dumps(pts, separators=(",", ":")), "route=true", "near=1"], 600)
        if st not in ("done", "ok"):
            raise Fail("%s: %s" % (why, msg[:200]))

    def land_now(self, vein):
        """The land as the plan has opened it so far: the read blocks, the steps done (not those missed) open."""
        land = vp.Land(vp.grid_unpack(vein["grid"]))
        for s in vein["plan"]["steps"][:int(vein.get("next") or 0)]:
            if str(s["n"]) not in (vein.get("missed") or {}):
                land.dug.add(tuple(s["c"]))
        return land

    def approach(self, vein, stand):
        """To the place a chunk is dug from by the plan's walk (goto path, its cells a block each), when it is more than
        APPROACH steps off — not by the mod's own way to each block. 23.10 e471 live 20:11: the place of the first step
        23 blocks up the player's staircase, the game's way to the block failed and the mod cut a staircase of its own up
        through the granite beside his (122 stones for 10 blocks of the plan). Not walked (no walk by the plan from
        where the body is, or it stopped short): the dig finds its way as before."""
        land = self.land_now(vein)
        feet = vp.start_of(land, self.feet())
        if math.dist(feet, stand) <= 2 or not land.stand(feet):
            return
        reach = land.reach(feet)
        s = tuple(stand)
        if s not in reach or reach[s][0] <= APPROACH:
            return
        path, c = [], s
        while c is not None:
            path.append(list(c))
            c = reach[c][1]
        path.reverse()
        try:
            self.walk(path[1:], "к месту копки по плану")
        except Fail as ex:
            self.note("к месту копки %s по плану не дошёл (%s) — дальше тело ищет путь само" % (
                " ".join(map(str, stand)), str(ex)[:120]), agent=False)

    def way_back(self, vein, here):
        """The cells from about here back to where the work began, through what the plan opened, a walk the body takes
        (a block up or down only with 3 of room) — not the game's search, which offers what the body cannot climb
        (e455: «the way I found failed at 511848 105 511457», ten times)."""
        plan = vein["plan"]
        land = self.land_now(vein)
        reach = land.reach(tuple(plan["start"]))
        near = min(reach, key=lambda c: math.dist(c, here))
        if math.dist(near, here) > 2.5:
            return None
        out, c = [], near
        while c is not None:
            out.append(list(c))
            c = reach[c][1]
        return out

    def out(self, vein):
        """To where the work began, then up the plan's way out to the sky. Already away from the work (a restart in the
        middle of a trip): nothing to climb out of."""
        plan = vein["plan"]
        start = plan["start"]
        here = self.feet()
        if min(math.dist(here, s["stand"]) for s in plan["steps"] or [{"stand": start}]) > 16 and math.dist(here, start) > 16:
            return None
        if math.dist(here, start) > 1.5:
            back = self.way_back(vein, here)
            self.walk(back[1:] if back and len(back) > 1 else [start], "к месту, откуда начата выработка")
        ex = plan["exit"]
        n_exit = sum(1 for s in plan["steps"] if s["kind"] == "exit")
        cut = all(str(s["n"]) not in vein["missed"] for s in plan["steps"][:n_exit]) and int(vein.get("next") or 0) >= n_exit
        if ex["kind"] in ("walk", "stair") and len(ex["path"]) > 1 and (ex["kind"] == "walk" or cut):
            self.walk(ex["path"][1:], "наружу по плану")
            return ex["path"][-1]
        st, msg = self.order(["unstuck"], 600)
        if st not in ("done", "ok"):
            raise Fail("наружу не вышел: %s" % msg[:200])
        return None

    def back(self, vein, top):
        """From the stores back to the work: to the top of the way out, down it to where the work began."""
        plan = vein["plan"]
        ex = plan["exit"]
        n_exit = sum(1 for s in plan["steps"] if s["kind"] == "exit")
        if not top and len(ex.get("path") or []) > 1 and (ex["kind"] == "walk" or int(vein.get("next") or 0) >= n_exit):
            top = ex["path"][-1]                # (a trip taken up again after a restart: the way in is still the plan's)
        if top:
            st, msg = self.travel(top, 900)
            if st not in ("done", "ok"):
                raise Fail("обратно к выходу не дошёл: %s" % msg[:200])
            self.walk(list(reversed(plan["exit"]["path"][:-1])), "вниз к выработке")
        else:
            st, msg = self.travel(plan["start"], 900)
            if st not in ("done", "ok"):
                raise Fail("обратно к выработке не дошёл: %s" % msg[:200])

    def home(self):
        """Where the stores are: its village's centre, else its home on the base."""
        try:
            import village
            b = village.load(self.data)
            vid = village.place_of(b, self.bot)
            v = village.village_of(b, vid) if vid is not None else None
            if v and v.get("center"):
                return v["center"]
            m = (village.view(b, bot=self.bot).get("members") or {}).get(str(self.bot)) or {}
            return m.get("home") or (m.get("spawn") or {}).get("pos") or self.body().get("spawn")
        except Exception:      # noqa: BLE001
            return self.body().get("spawn")

    def unload(self):
        """The mined things into the stores: the bot's own unloading chests if it has them («жила склад»; 22.10 the player
        to Клод: «тащи всё домой во временные сундуки разгрузки»), else every kind to its store (`storeall`)."""
        chests = chests_of(self.data, self.bot)
        if not chests:
            st, msg = self.order(["storeall"], 900)
            return st in ("done", "ok"), msg
        # The unloading chests in another place (the base, the work by Узловая): there by the translocators first, and no
        # store from afar (25.10 e484: Клод «до дома не дошёл», then six stores at the base's trunk 7.3 km off, each «too
        # far for one walk»).
        far = lambda: min(math.dist([self.feet()[0], self.feet()[2]], [c[0], c[2]]) for c in chests)
        if far() > METRO_FROM:
            self.travel(min(chests, key=lambda c: math.dist([self.feet()[0], self.feet()[2]], [c[0], c[2]])), 1200)
            if far() > 64:
                return False, "сундуки разгрузки в %d м, в другом посёлке: дойти до них не вышло" % far()
        put, msg = 0, ""
        kinds = sorted({str(i.get("code")) for i in self.body().get("bag") or [] if ORE_ITEM.match(str(i.get("code") or ""))})
        for code in kinds:
            for c in chests:
                st, msg = self.order(["store", "what==" + code, "n=9999", "pos=" + json.dumps(c, separators=(",", ":"))], 300)
                if st in ("done", "ok") and re.search(r"put [1-9]", msg):
                    put += 1
                    if not any(str(i.get("code")) == code for i in self.body().get("bag") or []):
                        break
        return put > 0 or not kinds, msg

    def stored_pick(self, need):
        """(code, where, known): a pickaxe of tier ≥ need in the stores by the census, the nearest home first; code None
        and known True — the census (fresh) holds none; known False — it cannot say (old)."""
        try:
            import stocks
            home = self.home()
            rows = [h for h in stocks.where("pickaxe-", near=home, data=self.data, kinds=("store",))
                    if PICK_TIER.get((str(h["code"]).split(":")[-1].split("-") + ["", ""])[1], 0) >= need]
            if rows:
                return str(rows[0]["code"]).split(":")[-1], rows[0].get("where") or "", True
            c = stocks.census(self.data) or {}
            return None, "", bool(c) and time.time() - float(c.get("ts") or 0) <= stocks.STALE
        except Exception:      # noqa: BLE001 — no census: it cannot say
            return None, "", False

    def no_pick(self, job, need):
        """No pickaxe in the hands or the bag that breaks what is left (need: the game's tier): the plan does not dig with
        bare hands, nor is it made again over that. To the stores for one when the census shows one there (or cannot say);
        none there — the plan waits, said as it is (25.10 e480 live: the agent believed two iron pickaxes in the bag — the
        plan's orders and their «my pickaxe-iron broke» are not the agent's to hear)."""
        have = self.picks()
        broke = "; ".join(sorted(set(self.broke)))
        self.broke = []
        head = "%sкирки по силе нет: нужна %s (тир %d), при себе %s" % (
            "в работе " + broke + "; " if broke else "", PICK_WORDS.get(need, "тира %d" % need), need,
            ", ".join(c for _t, c in have) or "ни одной")
        code, where, known = self.stored_pick(need)
        if code is None and known:
            self.end("paused", head + ". В хранилищах деревни тело такой не нашло — план жилы на паузе (без кирки не копаю): "
                     "добудь кирку (кузнец, сосед), потом «жила дальше»")
            raise Stop()
        if job.get("pickTrips", 0) >= 1 and code is None:
            self.end("paused", head + ". Со склада взять не вышло — план жилы на паузе: принеси кирку, потом «жила дальше»")
            raise Stop()
        self.note(head + ". Иду за киркой на склад и сгружаю добытое, потом обратно к жиле")
        self.go_on("trip", tool=need)

    def fetch_pick(self, need):
        """A pickaxe of tier ≥ need taken from the stores (`restock`), the body at home: '' when it is in the bag now, else
        why not."""
        code, _where, _known = self.stored_pick(need)
        codes = [code] if code else [c for _t, c in sorted((t, "pickaxe-" + m) for m, t in PICK_TIER.items() if t >= need)][:3]
        msg = ""
        for c in codes:
            st, msg = self.order(["restock", c, "n=1"], 300)
            time.sleep(2)                       # (the body's state written after the take)
            if (self.picks() or [(0, "")])[0][0] >= need:
                return ""
        return msg[:200] or "кирки на складе нет"

    def trip(self, job, final=False):
        vein = vp.load(self.data, job["vein"])
        tool = 0 if final else int(job.get("tool") or 0)
        self.note("сумка полна — несу на склад" if not final and not tool else "иду за киркой на склад" if tool
                  else "жила выбрана — несу остаток на склад", agent=not tool)
        top = self.out(vein)
        h = self.home()
        if h:
            # Home first; a walk that stops short is no end of the trip — the store order walks the last bit itself.
            st, msg = self.travel([h[0], h[-1]], 900)
            if st not in ("done", "ok"):
                self.note("до дома не дошёл (%s) — несу к складу оттуда, где стою" % msg[:120], agent=False)
        stored, msg = self.unload()
        if (self.body().get("sat") or thresholds.SAT_ABS_MAX) < HUNGRY:
            self.order(["eat"], 120)
        vein = vp.load(self.data, job["vein"])
        vein["trips"] = int(vein.get("trips") or 0) + 1
        vp.save(self.data, vein)
        slots, used, _k = self.bag()
        self.note("ходка %d: %s" % (vein["trips"], "сгрузил" if stored else "склады не приняли: " + msg[:120]), agent=False)
        if slots - used < FREE_SLOTS and not final:
            self.end("paused", "сумка после ходки всё ещё полна (%s): план жилы на паузе — нужно место на складе, потом "
                     "«жила дальше»" % (msg[:120] if not stored else "сгрузил не всё"))
            raise Stop()
        if final:
            return
        if tool:
            update(self.data, self.bot, lambda j: j.update(pickTrips=int(j.get("pickTrips") or 0) + 1))
            why = self.fetch_pick(tool)
            if why:
                self.end("paused", "кирку (%s) со склада не взял: %s — план жилы на паузе: принеси кирку, потом «жила дальше»"
                         % (PICK_WORDS.get(tool, "тира %d" % tool), why))
                raise Stop()
            self.note("кирка при себе: %s — возвращаюсь к жиле" % ", ".join(c for _t, c in self.picks()))
            update(self.data, self.bot, lambda j: (j.pop("tool", None), j.update(pickTrips=0)))
        self.back(vein, top)
        self.go_on("dig")

    def finish(self, job):
        vein = vp.load(self.data, job["vein"])
        slots, used, kept = self.bag()
        if used - kept > 0:
            self.trip(job, final=True)
            vein = vp.load(self.data, job["vein"])
        mined = len(vein.get("mined") or [])
        left = len(vein["plan"]["left"]) + sum(1 for k in vein.get("missed") or {}
                                                if vp.family(vein["plan"]["steps"][int(k) - 1]["code"]))
        vein["done"] = time.time()
        line = "Жила %s у %s выбрана по плану: %d блоков руды%s, ходок на склад %d." % (
            vein["fam"], " ".join(map(str, vein["seed"])), mined, ", не взято %d" % left if left else "", vein.get("trips", 0))
        # The sum in the place's chat once for what it says (18.11 e220 «Проба» Гостомысл: «жила дальше» on a vein worked
        # out finished it again — the same «7 блоков руды, не взято 3» three times in 8 minutes, only the trips counted
        # up); a vein taken up again that got nothing more is no news either.
        said = [mined, left]
        if said != vein.get("saidSum") and not (mined == 0 and vein.get("continues")):
            vein["saidSum"] = said
            vp.save(self.data, vein)
            self.say(line)
        else:
            vp.save(self.data, vein)
        # The finds of ore over this vein: written dug now (19.11 «Проба» e240 — find #23 stayed «not dug» after its vein was
        # taken whole on 14.11, and its `oredig` went down the worked-out ground three times: «жила не пускает вниз, ход
        # закрыт»). An instant order (`finds` does not take the body off its work).
        for f in finds_over(self.data, vein):
            _send(self.data, self.bot, mark_argv(f, vein, self.name))
        self.end("done", line)




# ---- the finds of ore over a vein taken whole ----

FIND_OVER = 3           # a find's bit this near a block of the vein across (x, z) …
FIND_DEPTH = 12         # … and up to this many over it: that vein's find (oredig: «the vein lies 1-10 blocks straight below»)
SWEEP_EVERY = 900       # seconds between two looks for finds over veins finished before (sweep)
_swept = {}


def _vein_cells(vein):
    return [c for c in (vein or {}).get("cells") or [] if isinstance(c, (list, tuple)) and len(c) >= 3]


def over_vein(find, vein):
    """Whether a find of ore (finds.json) lies over a vein's blocks: the same family, a bit within FIND_OVER across of a block
    of it and 0..FIND_DEPTH above it."""
    fam = str((find or {}).get("ore") or "").split("_")[0]
    if not fam or fam != str((vein or {}).get("fam") or ""):
        return False
    cells = _vein_cells(vein)
    for s in (find or {}).get("spots") or []:
        if not isinstance(s, (list, tuple)) or len(s) < 3:
            continue
        for c in cells:
            if abs(s[0] - c[0]) <= FIND_OVER and abs(s[2] - c[2]) <= FIND_OVER and 0 <= s[1] - c[1] <= FIND_DEPTH:
                return True
    return False


def finds_over(data, vein, finds=None):
    """The finds not dug yet that lie over a finished vein (its plan's «done»): [find]."""
    if not (vein or {}).get("done"):
        return []
    if finds is None:
        raw = ctl.read_json(os.path.join(data, "claudebots", "finds.json")) or {}
        finds = raw.get("finds") if isinstance(raw, dict) else raw
    return [f for f in finds or [] if isinstance(f, dict) and f.get("id") is not None
            and f.get("state") not in ("dug", "empty") and over_vein(f, vein)]


def taken_under(data, find, veins=None):
    """The finished vein a find lies over, or None (crafttrees.under_finds leaves such finds out)."""
    for v in vp.all_veins(data) if veins is None else veins:
        if v.get("done") and over_vein(find, v):
            return v
    return None


def mark_argv(find, vein, by):
    cells = _vein_cells(vein)
    low = min(int(c[1]) for c in cells) if cells else None
    argv = ["finds", "find=%d" % int(find["id"]), "dug=true", "got=%d" % len(vein.get("mined") or []), "by=%s" % by,
            "note=жилу под ней выбрал план жилы %s" % vein.get("id")]
    if low is not None:
        argv.insert(3, "vein=%d" % low)
    return argv


def sweep(data, bot, now=None):
    """Veins finished before this check: their finds written dug, by an order to this bot (the mod's memory of finds is one
    for all), at most once per SWEEP_EVERY per data folder. The orders' ids; [] when nothing to write."""
    now = time.time() if now is None else now
    if now - _swept.get(data, 0) < SWEEP_EVERY:
        return []
    _swept[data] = now
    raw = ctl.read_json(os.path.join(data, "claudebots", "finds.json")) or {}
    finds = raw.get("finds") if isinstance(raw, dict) else raw
    if not finds:
        return []
    sent = []
    for v in vp.all_veins(data):
        for f in finds_over(data, v, finds):
            sent.append(_send(data, bot, mark_argv(f, v, "план жилы")))
            f["state"] = "dug"              # (one order per find, even when two veins lie under it)
    return [s for s in sent if s]


def _send(data, bot, argv):
    """An order written into the bot's folder (an instant one: `finds` does not take the body off its work)."""
    order = {"do": argv[0]}
    for a in argv[1:]:
        k, v = a.split("=", 1)
        order[k] = ctl.convert(v)
    oid = "%s%d" % (PREFIX, int(time.time() * 1000) % 100000000)
    order["id"] = oid
    folder = ctl.bot_path("in", bot)
    try:
        jsonio.write(os.path.join(folder, "%d-%s.json" % (int(time.time() * 1000), oid)), order)
    except OSError:
        return None
    return oid


def chests_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "vein-store.json")


def chests_of(data, bot):
    return [c for c in (ctl.read_json(chests_path(data, bot)) or {}).get("chests") or [] if isinstance(c, list) and len(c) == 3]


def set_chests(data, bot, chests):
    os.makedirs(os.path.dirname(chests_path(data, bot)), exist_ok=True)
    with open(chests_path(data, bot), "w", encoding="utf-8") as f:
        json.dump({"chests": chests, "at": time.time()}, f, ensure_ascii=False)


def reason(msg):
    """The mod's reason a dig left blocks, short: «out of reach», «needs a pickaxe of tier 3»…"""
    m = re.search(r"\[([^\]]+)\]", msg or "")
    if m:
        return m.group(1)[:160]
    m = re.search(r"stopped: ([^)]+)\)", msg or "")
    if m:
        return m.group(1)[:160]
    if "out of reach" in (msg or ""):
        return "out of reach"
    if msg and not msg.startswith("dug "):
        return msg[:160]
    return ""


# ---- words ----

def status(data, bot, first=None, n=12):
    """The job and its plan in words (the handle «жила», the panel)."""
    job = read_job(data, bot)
    if not job:
        return "плана жилы нет: он начинается сам, когда видишь руду (vein — тоже начинает)"
    vein = vp.load(data, job["vein"]) if job.get("vein") else None
    head = "план жилы: %s" % {"survey": "читаю жилу", "plan": "строю план", "dig": "копаю по плану", "trip": "ходка на склад",
                              "finish": "заканчиваю", "done": "выбрана", "paused": "пауза", "stopped": "остановлен",
                              "failed": "не вышел"}.get(job.get("phase"), job.get("phase"))
    if not vein or not vein.get("plan"):
        last = (job.get("log") or [[0, ""]])[-1][1]
        return head + ("; " + last if last else "")
    plan = vein["plan"]
    nxt = int(vein.get("next") or 0)
    head += "; %s; сделано шагов %d из %d, руды взято %d, промахов %d, ходок %d" % (
        vp.summary(plan), nxt, len(plan["steps"]), len(vein.get("mined") or []), len(vein.get("missed") or {}),
        vein.get("trips", 0))
    start = nxt if first is None else max(0, first - 1)
    return head + "\n" + vp.steps_text(plan, start, n)


def main(argv):
    """python claudebot/veinjob.py --data <folder> status <bot> | plan <bot> x,y,z [entry=x,y,z] [--go] | pause|go|stop|replan <bot>
    plan: the vein of the block x,y,z read and planned (from afar when entry= names where the work begins); the body is not
    taken till «жила дальше» (or --go). The service's brain carries the job (tick); this only writes it."""
    data = argv[argv.index("--data") + 1] if "--data" in argv else ctl.data_path()
    args = [a for i, a in enumerate(argv) if a != "--data" and (i == 0 or argv[i - 1] != "--data")]
    verb, bot = args[0], int(args[1])
    xyz = lambda s: [int(v) for v in re.split(r"[ ,]+", s)][:3]
    if verb == "status":
        print(status(data, bot, n=40))
    elif verb == "plan":
        entry = next((xyz(a[6:]) for a in args if a.startswith("entry=")), None)
        print(start(data, bot, xyz(args[2]), "админ: план жилы", "admin", entry=entry, plan_only="--go" not in args))
    elif verb in ("pause", "go", "stop"):
        print(set_phase(data, bot, {"pause": "paused", "go": "dig", "stop": "stopped"}[verb], "админ: " + verb).get("phase"))
    elif verb == "replan":                  # the land read again and the rest planned anew at the next chunk
        print(update(data, bot, lambda j: j.update(replan=True)).get("phase"))


if __name__ == "__main__":
    main(sys.argv[1:])
