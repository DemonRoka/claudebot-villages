"""Распорядок (routine): the everyday work of a village's residents, done without the model.

A resident of a village whose brain is an agent lives by its routine. The routine (run by brains.py in the admin panel
every few seconds while the bot is free) picks the next deed from the village's playbook by the line of work the bot
is at (worklines.py: its own choice, else what its calling likes — no roles since 28.11) and by what the village already has, starts it as a ready-made skill (macros.py) or an order of the mod, and waits for its end: no
model, no tokens. The agent wakes only to talk with people, for deals, and when a deed failed twice (the routine sets it
aside and tells the agent, which decides what to do instead).

The playbook, stage by stage (the village's stage is worked out from what its residents have):
  1 «Каменные инструменты»: flint and sticks; the crafter knaps knives for everyone and an axe for the carpenter;
  2 «Запасы и огонь»: logs and firewood (carpenter), dry grass cut with a knife (steward), stones (crafter), a campfire
    by the centre;
  3 «Хижины»: a hut for every resident round the centre (the carpenter drafts and builds, the steward makes hay bales,
    the crafter helps with logs), a shovel and a hoe;
  4 «Порядок и ремёсла»: a signpost at the centre, clay when there is some near, more stocks.
Residents hand each other what they lack: whoever lacks a thing posts a want on the village's board, whoever has it spare
gives it (give player=Name). Orders of the routine have ids starting with "r": their ends are the routine's, not news
for the agent.

Lines of work (worklines.py, open to everyone): S household (garden, pens, cooking, stores), C building, W forest,
M crafts (tools, clay, forge), N the deep (mine). «the steward», «the crafter» below: whoever works at that line now.

State of bot N: claudebots/N/brain/routine.json. For the agent (python bot.py routine …) and Claude (ctl.py --bot N routine …):
  routine                    what it does now and what is set aside, the village's stage
  routine skip <deed> [min]  set a deed aside (60 min; 0 cancels its delay)
  routine pause [min] | resume
"""
import collections
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import items  # noqa: E402
import jsonio  # noqa: E402
import thresholds  # noqa: E402
import village  # noqa: E402
import smithwork  # noqa: E402
import deliveries  # noqa: E402
import handoffs  # noqa: E402
import effects  # noqa: E402
import eating  # noqa: E402
import roads  # noqa: E402
import materials  # noqa: E402 — which clay (wood, stone…) a thing is made of, and what a rare kind is kept for
# Ordinary clay, red or blue: what bowls, pots, molds, crucibles, mud bricks are made of; fire clay is kept for the oven
# and fire bricks (materials.py, 15.11) and counted apart.
CLAY_OK = materials.rx("clay")


# The parts of this module (claudebot/routine_parts/*.py): executed, in this order, into this very namespace, so every
# function still lives in the module `routine` (tests patch routine.X, other modules call routine.X). Each part holds
# one topic; none is importable alone. SOURCE_FILES: routine.py and its parts, for whatever reads the source as text.
PARTS = ("core", "needs", "gather", "kiln", "building", "pens", "hut", "metal", "household", "cli")
SOURCE_FILES = (os.path.abspath(__file__),) + tuple(os.path.join(HERE, "routine_parts", p + ".py") for p in PARTS)


def _load_parts():
    doc = __doc__                      # the part's own docstring would replace the module's when exec'd
    for path in SOURCE_FILES[1:]:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), globals())
    globals()["__doc__"] = doc


_load_parts()

if False:       # never runs: tells the compiler these names are imports of this module (as in one file)
    import lifetree
    from plandoor import plan_door
    import farmseason


def life_first(ctx, rt, then=None):
    """Д5 step 5 (docs/d5-one-chooser.md): the life tree's danger and body nodes (lifetree.life_pairs, soul=False; layers
    беда and тело, chooser.INTERRUPTING) ahead of the playbook (`then`, else plan()). A resident without the soul, the
    soul's «работа» and the autopilot so choose by the same layers as soul_tick: danger and the body first, then the
    playbook (layer 5). Till 29.11 the playbook had none of the tree's storm shelter, wounds or night rest — only
    cut_for_life's break-off."""
    try:
        import chooser
        import lifetree
        if getattr(ctx, "rt", None) is None:
            ctx.rt = rt
        # The tree's own survival nodes only (things after death, the storm, wounds, hunger, the night): the providers'
        # nodes are work by the code (the village's food forage stands at 9,0–9,8) — not the body of this resident
        # (the review and the full test run of step 5: the pilot's resident was sent to forage for the village).
        for imp, d in lifetree._survival(ctx, rt, False, True, None):
            if chooser.layer_of_importance(imp) in chooser.INTERRUPTING:
                d.life_imp = imp
                yield d
    except Exception as ex:      # noqa: BLE001 — the tree broken: the playbook as before
        try:
            rt.note("дерево: %s: %s" % (type(ex).__name__, str(ex)[:120]))
        except Exception:      # noqa: BLE001
            pass
    yield from (plan(ctx, rt) if then is None else then)


def life_deed(ctx, rt, now=None):
    """The first of life_first's tree nodes not set aside, for the routines with a pick of their own (the farm, the
    courier, the prospector, the idle rest): the same danger and body first as in Routine.tick. None: their own pick."""
    now = time.time() if now is None else now
    aside = (getattr(rt, "st", None) or {}).get("aside") or {}
    for d in life_first(ctx, rt, then=()):
        if d is None or getattr(d, "fn", None) is not None or aside.get(d.key, 0) > now:
            continue
        try:                                # (the same filters as Routine.tick's pick)
            import lifetree
            if lifetree.sleep_night(ctx) and not d.night:
                continue
            cl = CLAIM.get(d.key) if d.claim else None
            if cl and cl[0] != rt.id and cl[1] > now:
                continue
            if give_no_room(ctx, d):
                continue
        except Exception:      # noqa: BLE001 — a filter broken: the deed as it is
            pass
        return d
    return None


class Routine:
    def __init__(self, data, bot):
        self.data, self.id = data, int(bot)
        self.path = os.path.join(data, "claudebots", str(self.id), "brain", "routine.json")
        self.st = ctl.read_json(self.path) or {}
        try:
            # The file as loaded is no news to take in (11.10 `routine resume` from ctl.py read the paused file back in
            # its own save and stayed paused).
            self.saved_at = os.path.getmtime(self.path)
        except OSError:
            self.saved_at = 0
        for k, v in (("on", True), ("fails", {}), ("aside", {}), ("flags", {}), ("log", []), ("asks", [])):
            self.st.setdefault(k, v)
        self.aside_edits_seen = {k: v["at"] for k, v in (self.st.get("aside-edits") or {}).items()}
        self.thread = None
        self.next_at = 0
        self.last_ctx = None
        self.recovered = False          # a job from before a restart: its end looked up once in the events
        self.free_seen = 0              # looks in a row that found the bot free while a job was awaited
        self.brain = None               # the bot's agent (brains.Brain), to tell it what the routine cannot do
        self.lock = threading.Lock()
        handoffs.remember(HOLD, self.st.get("handoff"))
        handoffs.restore_claim(CLAIM, self.id, self.st.get("job"), JOB_TIMEOUT)

    def save(self):
        self.take_outside()
        self.apply_aside_edits()
        jsonio.write(self.path, self.st, indent=1)
        try:
            self.saved_at = os.path.getmtime(self.path)
        except OSError:
            pass

    def take_outside(self):
        """What `ctl.py routine skip|pause|resume|on|off|build` wrote into the file since this routine last saved it
        (10.10 an agent's `routine pause` and a building it commissioned were lost: the panel's routine wrote over them)."""
        try:
            t = os.path.getmtime(self.path)
        except OSError:
            return
        if t <= getattr(self, "saved_at", 0) + 0.01:
            return
        other = ctl.read_json(self.path) or {}
        self.saved_at = t
        for k, v in (other.get("aside") or {}).items():
            if v > self.st["aside"].get(k, 0):
                self.st["aside"][k] = v
        edits = self.st.setdefault("aside-edits", {})
        for k, v in (other.get("aside-edits") or {}).items():
            if v["at"] > edits.get(k, {}).get("at", 0):
                edits[k] = v
        self.apply_aside_edits()
        for k in ("pausedUntil", "pausedBy", "on"):
            if k in other:
                self.st[k] = other[k]
        for name, rec in (other.get("huts") or {}).items():
            if rec.get("project") and name not in (self.st.get("huts") or {}):
                self.st.setdefault("huts", {})[name] = rec
        # Bills of wares (routine make / unmake): new ones taken, cancelled ones dropped, finished ones not taken back.
        gone = set(other.get("bills-cancel") or []) | set(self.st.get("bills-done") or [])
        mine = {b["id"] for b in self.st.get("bills") or []}
        self.st["bills"] = [b for b in self.st.get("bills") or [] if b["id"] not in gone] + \
            [b for b in other.get("bills") or [] if b["id"] not in mine and b["id"] not in gone]
        self.st["bills-cancel"] = other.get("bills-cancel") or self.st.get("bills-cancel") or []
        # Which order goes first (handles_craft `forge|pottery первым N`): {bill id or «#<want id>»: 1..5}, merged; the
        # entries of bills no longer open are dropped (ware_orders sorts by them).
        news = other.get("bills-prio") if isinstance(other.get("bills-prio"), dict) else {}
        if news or self.st.get("bills-prio"):
            prio = dict(self.st.get("bills-prio") or {}, **news)
            live = {b.get("id") for b in self.st["bills"]}
            self.st["bills-prio"] = {k: v for k, v in prio.items() if str(k).startswith("#") or k in live}
        # The crafter's smelting fire chosen from outside (handles_craft `hearth`), once per edit as aside-edits: the flag
        # forge-fire, and the fire of a batch still to be smelted (smeltwork; one at its casts keeps its own).
        ff = other.get("forge-fire-set")
        if isinstance(ff, dict) and type(ff.get("at")) is int and ff["at"] > (self.st.get("forge-fire-set") or {}).get("at", 0):
            self.st["forge-fire-set"] = ff
            fire = ff.get("fire")
            if isinstance(fire, list) and len(fire) == 3 and all(type(v) is int for v in fire):
                self.st["flags"]["forge-fire"] = list(fire)
                act = self.st["flags"].get("smelt-active")
                if isinstance(act, dict) and act.get("phase") == "smelt":
                    self.st["flags"]["smelt-active"] = dict(act, fire=list(fire))
        # A work plan checked again from its first stage (handles_build `workplan заново N`): {project id: at}, once per
        # edit — its progress (sitework[pid]) dropped; sitework.plan scans every stage anew.
        resets = other.get("sitework-reset")
        for pid, at in (resets.items() if isinstance(resets, dict) else ()):
            if type(at) is int and at > (self.st.get("sitework-reset") or {}).get(pid, 0):
                self.st.setdefault("sitework-reset", {})[pid] = at
                (self.st.get("sitework") or {}).pop(str(pid), None)

    def apply_aside_edits(self):
        """Explicit CLI changes may shorten a delay; each revision applies once, preserving later failure backoff."""
        for key, edit in (self.st.get("aside-edits") or {}).items():
            if edit["at"] > self.aside_edits_seen.get(key, 0):
                self.st["aside"][key] = edit["until"]
                self.aside_edits_seen[key] = edit["at"]

    def flag(self, k, default=None):
        return self.st["flags"].get(k, default)

    def set_flag(self, k, v):
        self.st["flags"][k] = v

    @staticmethod
    def night_key(ctx):
        return (ctx.state().get("date") or "").rsplit(",", 1)[0]

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def paused(self):
        return not self.st.get("on", True) or time.time() < self.st.get("pausedUntil", 0)

    def note(self, text):
        self.st["log"].append([round(time.time()), text])
        del self.st["log"][:-30]

    @staticmethod
    def owns(e):
        return e.get("type") == "task" and str(e.get("id", "")).startswith(PREFIX)

    # ---- events of its own orders ----

    def on_event(self, e, brain=None):
        with self.lock:                 # the poll thread and a just-started deed may both see the end
            job = self.st.get("job")
            if not job or str(e.get("id")) != job["id"]:
                return
            state = e.get("state")
            if state not in ("done", "failed", "stopped", "rejected", "ok"):
                return
            self.st["job"] = None
            # The next look at once, not at the next tick (20.10: «после каждого мелкого дела распорядок ждёт 5
            # секунд»: a store, a take, a store again — up to 5 s stood after each); a second for the state to settle.
            self.next_at = min(self.next_at, time.time() + 1)
        self._release_handoff()
        msg = e.get("msg") or ""
        # The world's verdict (effects.py): «done», and nothing it carries or where it stands changed as the order is for —
        # a failure «ничего не изменилось» (25.10 e490: Горазд's «вернуться на базу» done ~40 times, the store took nothing).
        worked, words = effects.settle(self, job, state, msg, e.get("t"))
        if worked is False and state in ("done", "ok") and not (job.get("progress") and re.search(job["progress"], msg or "")):
            state, msg = "failed", "ничего не изменилось (%s): %s" % (words, msg)
        if job.get("occ"):
            import occupation
            occupation.settled(self, job, state, msg)     # a soul's occupation counts its deeds' ends
        if self._stuck(msg, brain, job):
            self.st["fails"].pop(job["key"], None)      # it was stuck, not the deed: again soon
            self.st["aside"][job["key"]] = time.time() + 20
        elif state in ("done", "ok") and job.get("ok") and not re.search(job["ok"], msg):
            self._failed(job, "ничего не вышло: " + msg, brain)
        elif state in ("done", "ok"):
            self._done(job, msg)
        elif state == "stopped":
            self._release(job)
            self.note("прервано: %s" % job["label"])
        elif state == "failed" and job.get("fine") and re.search(job["fine"], msg):
            FAIL.pop((self.id, job.get("id")), None)
            self._done(job, msg)            # its plain answer, not a failure (Deed.fine)
        else:
            self._failed(job, msg, brain)
        self.st['workReceipt'] = e
        self.save()
        import workbridge
        workbridge.settled(self, job, e)

    def _release(self, job):
        self._release_handoff()
        if job.get("key") == "vessel-put" and job.get("id") not in (None, "now"):
            # Even an interrupted placement may have put the real vessel down.
            # Reconcile that exact cell before spending another fired vessel.
            import vesselwork
            vesselwork.remember(self, self.last_ctx or Ctx(self.data, self.id, ctl.bots_list()), job.get("argv") or [])
        cl = CLAIM.get(job["key"])
        if cl and cl[0] == self.id:
            CLAIM.pop(job["key"], None)

    def _release_handoff(self):
        self.st.pop("holding", None)    # also accepts saved jobs from before keyed receiving holds
        lease = self.st.pop("handoff", None)
        if not lease:
            return
        handoffs.forget(HOLD, lease)
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=PREFIX, PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(lease["to"]),
                            "receive", "key=" + lease["key"], "sec=0"],
                           capture_output=True, env=env, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            self.note("не удалось снять ожидание передачи; оно истечёт само")

    def _build_hook(self, job, failed):
        """The end of a hut's or the storehouse's build when its hook was lost (the panel restarted while the bot built:
        10.10 the storehouse stood at 93 of 127 and its plan was forgotten): from the routine's own records."""
        key = job.get("key") or ""
        m = re.match(r"^hut-finish-(\w+)$", key)
        if m:
            t = m.group(1)
            who = int(t) if t.isdigit() else t
            at = ((self.st.get("huts") or {}).get(t) or {}).get("at") or [0, 0, 0]
        elif re.match(r"^(hut|store|proj)-build", key) and (self.st.get("hut") or {}).get("at"):
            # (proj-: a board project's build; 11.10 the garden pen stood 32 of 32 while the panel restarted, and stayed
            # «gathering» on the board)
            who, at = self.st["hut"].get("for"), self.st["hut"]["at"]
        else:
            return None
        if failed:
            return lambda r, c, msg, who=who, at=at: hut_unfinished(r, c, who, at, msg)
        return lambda r, c, msg, who=who, at=at: hut_built(r, c, who, at, msg)

    def _regen_hook(self, job, good):
        """The hook of a job begun before the panel restarted (hooks live in memory: 11.10 three sessions restarted the
        panel every ten minutes and the ends of kilns, gives and digs went unheeded): the playbook asked once more for the
        deed of that key, which carries the same hook when the bot's state still calls for it."""
        if job.get("id") in (None, "now") or not job.get("key"):
            return None
        try:
            ctx = Ctx(self.data, self.id, ctl.bots_list())
            if ctx.vid is None:
                return None
            import construction_resume
            import roadwork
            recovered = roadwork.recover(job, good)
            if recovered is not None:
                return recovered
            recovered = construction_resume.recover_hook(self, job, good)
            if recovered is not None:
                return recovered
            import minework
            recovered = minework.recover_hook(job, good)
            if recovered is not None:
                return recovered
            import kilnretry
            recovered = kilnretry.recover_hook(job, good)
            if recovered is not None:
                return recovered
            import prospectwork
            recovered = prospectwork.recover_hook(job, good)
            if recovered is not None:
                return recovered
            import construction_resume
            recovered = construction_resume.recover_hook(self, job, good)
            if recovered is not None:
                return recovered
            import smeltwork
            recovered = smeltwork.recover_hook(self, job, good)
            if recovered is not None:
                return recovered
            # A completed craft/transfer may no longer be wanted by plan() after a panel restart.
            import woodcutter
            recovered = woodcutter.recover_hook(job, good)
            if recovered is not None:
                return recovered
            for d in plan(ctx, self):
                if d is not None and d.key == job["key"]:
                    return d.done if good else d.fail
        except Exception:      # noqa: BLE001
            return None
        return None

    def _done(self, job, msg):
        self._release(job)
        self.st["fails"].pop(job["key"], None)
        self.st.setdefault("streak", {}).pop(job["key"], None)
        self.st.setdefault("failTimes", {}).pop(job["key"], None)
        self.st.setdefault("occupied", {}).pop(job["key"], None)
        self.note("сделано: %s" % job["label"])
        if job.get("key") == "vessel-put":
            DONE.pop((self.id, job["id"]), None)
            return                     # vessel-pending is registered only after a separate native inspection
        want = re.fullmatch(r"give-(\d+)", job.get("key") or "")
        if want:
            DONE.pop((self.id, job["id"]), None)
            c = self.last_ctx or Ctx(self.data, self.id, ctl.bots_list())
            got = deliveries.apply_want(self, c, int(want[1]), job.get("argv") or [], msg, job.get("id"))
            if not got:
                self.note("вручение не подтверждено: просьба сохранена — " + (msg or "")[:160])
            return
        m = re.match(r"^ware-(give|store|put)-(b\d+)$", job.get("key") or "")
        if m:
            # Same receipt path before and after a panel restart, even when the
            # delivered items have already left the bag and plan() cannot recreate
            # this deed. The persisted command identifies its actual item/cells.
            DONE.pop((self.id, job["id"]), None)
            c = self.last_ctx or Ctx(self.data, self.id, ctl.bots_list())
            got = deliveries.apply(self, c, m[2], m[1], job.get("argv") or [], msg, job.get("id"))
            if not got and any(b["id"] == m[2] for b in self.st.get("bills") or []):
                self.note("доставка не подтверждена: заказ сохранён — " + (msg or "")[:160])
            return
        cb = DONE.pop((self.id, job["id"]), None) or self._build_hook(job, False) or self._regen_hook(job, True)
        noted = dict(self.flag("taken") or {})
        km = re.search(r"the kiln at (-?\d+) (-?\d+) (-?\d+) burns", msg or "")
        if km and job.get("key") in ("kiln", "kiln-yard", "kiln-finish"):
            import warebatch
            cb = warebatch.record          # exact native contents survive loss of the original closure
        if job.get("key") in ("kiln-take", "kiln-leftover") and re.search(r"took .+ out of the pit at -?\d+ -?\d+ -?\d+", msg or ""):
            import warebatch
            cb = warebatch.taken
        if cb:
            try:
                cb(self, self.last_ctx or Ctx(self.data, self.id, ctl.bots_list()), msg)
            except Exception as ex:      # noqa: BLE001
                self.note("после «%s»: %s" % (job["label"], ex))
        if STORE_TAKE_RX.search(msg or "") and (self.flag("taken") or {}) == noted:
            # Whatever deed took it out of a store, the tidy-ups leave it in the bag for TAKEN_KEEP (23.11 «Проба» e266:
            # «взять еды с собой в дорогу» took redmeat-cooked ×3 and «в запас деревни: готовое … (себе — 3)» carried 2 back
            # five seconds later — that deed's done hook noted nothing, the surplus saw only what the bag held). A deed
            # whose own hook noted it (restock: took_note) is not counted twice.
            try:
                took_note(self, msg)
            except Exception:      # noqa: BLE001
                pass

    def _failed(self, job, msg, brain):
        try:
            self._failed_body(job, msg, brain)
        finally:
            self._scout_aside(job)

    def _scout_aside(self, job):
        """A step of the survey on a soul's occupation «разведка руды» (prospector.occupation_deeds) waits two minutes at
        most, as the base scout's own routine has it (ProspectorRoutine._failed): its hook moves the place on (another
        station, side, approach, chunk), and the village's half hour after two quiet failures stood the scouting still."""
        key = str(job.get("key") or "")
        if not key.startswith("miner-"):
            return
        try:
            import minework
            import prospector
            p = minework.profile(self.data, self.id)
            deep = any(m.get("deep") and m.get("id") == p.get("active") for m in p.get("mines") or [])
            if not p.get(prospector.OCC) and not deep:      # (and a soul's deep mine, oredeep.py: its steps the same)
                return
        except Exception:      # noqa: BLE001
            return
        if (self.st.get("streak") or {}).get(key, 0) >= 3 and not deep:
            return                          # (the deep mine counts its own tries and closes: oredeep.WALK_TRIES)
        # A minute, not two: an occupation with no deed for occupation.EMPTY_GRACE (90 s) is over — on the stand 27.10 the
        # soul's goal «железная руда» ended while its walk to the mine's mouth waited out its 120 s.
        aside = self.st.setdefault("aside", {})
        if aside.get(key, 0) > time.time() + SCOUT_ASIDE:
            aside[key] = time.time() + SCOUT_ASIDE

    def _failed_body(self, job, msg, brain):
        key = job["key"]
        self._release(job)
        if (msg or "").startswith("not idle:"):
            self.st["aside"][key] = time.time() + 5
            return                         # a newer/manual order owns the body; don't interrupt or wake the model
        if re.search(r"not loaded|loading it now|try again in a few seconds", msg or ""):
            # The place is loading: again in a moment, no failure. Still not loaded time after time (12.10: Ждана's find
            # 28 times in an hour — a far place the bot lets go of as it walks): 10 s, 30 s, 1.5 min… up to 10 min.
            seen = self.st.setdefault("unloaded", {})
            last = seen.get(key) or [0, 0]
            n = last[1] + 1 if time.time() - last[0] < 900 else 1
            seen[key] = [time.time(), n]
            self.st["aside"][key] = time.time() + min(600, 10 * 3 ** (n - 1))
            return
        if "the server restarted" in (msg or ""):
            self.st["aside"][key] = time.time() + 5      # cut off by a restart of the server: simply again
            self.note("оборвано перезапуском сервера: %s" % job["label"])
            return
        if SERVER_DOWN.search(msg or ""):
            # Given while the server lay or stopped (the mod's «dropped» at its start, ctl's «сервер не отвечает»): no
            # failure of the deed — again once the server writes the state (19.10 21:05 e392: Твердислав's «вернуться к
            # складу (flint)» counted failed, his find ×3 a loop in the overseer's report).
            self.st["aside"][key] = time.time() + 20
            self.note("сервер не отвечал: %s — снова, когда встанет" % job["label"])
            return
        if re.search(r"unfinished work at smelt\b", msg or ""):
            # The record of an earlier smelt (cut short by a restart, or one that failed before its crucible went on the
            # fire: «нужно 60 самородков, есть 20») held every next smelt (19.10 e374 Вышата: smelt, release, smelt — the
            # agent round and round, the routine never). A smelt takes up itself what an earlier one left on the fire (the
            # crucible loaded or with the copper set in it), so the record is let go (plan(): smelt-release) and the smelt
            # tried again: no failure of the deed.
            self.set_flag("smelt-release", time.time())
            self.st["aside"][key] = time.time() + 10
            self.note("плавку держала старая запись рабочего места — снимаю её: %s" % job["label"])
            return
        if re.search(r"unfinished work at meal\b", msg or ""):
            # (the same for a meal: the record of one left at the fire by an earlier pot — plan(): meal-release, and the meal
            # tried again; 15.11 «Проба» Путята, «stew» ×8 «прежнее дело не закончено»)
            self.set_flag("meal-release", time.time())
            self.st["aside"][key] = time.time() + 10
            self.note("варку держала старая запись рабочего места — снимаю её: %s" % job["label"])
            return
        busy = re.search(r"occupied by \d+:\S+|workplace became occupied", msg or "")
        if busy:
            # A place another resident works at (the mod's reason «busy»: «next: wait for the occupied resource»): a
            # player waits his turn at the fire, it is no failure of the deed (18.10 e272: Твердислав at 20% with roots,
            # the village fire «occupied by 15:roast», then «by 11:roast» — three of them set his roast aside for half an
            # hour). Again soon, a little later each time (45 s … 5 min), no streak, no question to the agent; a holder
            # gone stale the mod itself lets go of (Workplaces.cs).
            seen = self.st.setdefault("occupied", {})
            last = seen.get(key) or [0, 0]
            n = last[1] + 1 if time.time() - last[0] < 1800 else 1
            seen[key] = [time.time(), n]
            self.st["aside"][key] = time.time() + min(300, 45 * 2 ** (n - 1))
            self.note("жду очереди: %s — %s" % (job["label"], busy.group(0)))
            return
        if (job.get("argv") or [])[:1] == ["kiln"]:
            import kilnretry
            if kilnretry.weather(self, msg):
                # Rain or snow on an open pit (15.10): no fault of the deed — the open pits wait for a clear sky, a
                # roofed place for firing goes on (kiln_work); no streak, no question to the agent. Again a little later
                # each time while it rains (1, 2, 4, 8, 10 min) — not every minute with the body standing between (03.11
                # «живые жители»: Забава and Мирослав tried the unlit pit 19 times in 15 min, idle a minute each time).
                seen = self.st.setdefault("wet", {})
                last = seen.get(key) or [0, 0]
                n = last[1] + 1 if time.time() - last[0] < 1800 else 1
                seen[key] = [time.time(), n]
                self.st["aside"][key] = time.time() + min(kilnretry.WET_WAIT, 60 * 2 ** (n - 1))
                self.note("печь ждёт ясной погоды: %s — %s" % (job["label"], reason_of(msg)[:140]))
                # The deed's own hook hears it too (naves: «a roof first», a roof record the kiln proved wrong forgotten) —
                # this early return skipped it, and the tree never learned the pit was wet (03.11).
                cb = FAIL.pop((self.id, job.get("id")), None)
                if cb:
                    try:
                        cb(self, self.last_ctx or Ctx(self.data, self.id, ctl.bots_list()), msg)
                    except Exception as ex:      # noqa: BLE001
                        self.note("после неудачи «%s»: %s" % (job["label"], ex))
                return
        self.st.setdefault("failAt", {})[key] = time.time()     # when it last failed (the overseer shows fresh ones only)
        # Failures in a row since the deed last came out (fails below is reset when the agent is asked; this is not).
        # From the third one on the deed rests ever longer: 30 min, 1 h, 2 h, 4 h (13.10 the overseer: what will never
        # mend itself came back every half hour for a day — the coop's door behind birch leaves, a kiln gone out).
        streak = self.st.setdefault("streak", {})
        streak[key] = streak.get(key, 0) + 1
        times = self.st.setdefault("failTimes", {})     # the last few, for the overseer's «в окне ×M»
        times[key] = (times.get(key) or [])[-7:] + [round(time.time())]
        cb = FAIL.pop((self.id, job.get("id")), None) or self._build_hook(job, True) or self._regen_hook(job, False)
        fails_before = self.st["fails"].get(key, -1)
        if cb:
            try:
                cb(self, self.last_ctx or Ctx(self.data, self.id, ctl.bots_list()), msg)
            except Exception as ex:      # noqa: BLE001
                self.note("после неудачи «%s»: %s" % (job["label"], ex))
        if cb and self.st["fails"].get(key, -1) == 0 and fails_before != 0:
            streak[key] = 1                # the hook saw progress (a road learned a new column to go round): a fresh try
        longer = time.time() + min(4 * 3600, 1800 * 2 ** (streak[key] - 3)) if streak[key] >= 3 else 0
        if cb:
            if not job.get("quiet"):
                # The hook may set it aside longer; one that does not, left the deed for 30 s only, and it came back
                # forever (11.10 supper-cook: «no usable existing kitchen firepit» every 30 s from 23:16 on). The third
                # failure in a row sets it aside for half an hour, and longer each time; a success clears the count (_done).
                n = self.st["fails"].get(key, 0) + 1
                self.st["fails"][key] = n
                self.st["aside"][key] = max(self.st["aside"].get(key, 0), time.time() + (1800 if n >= 3 else 30), longer)
                self.note("не вышло%s: %s — %s" % (" (%d раза подряд, откладываю на %d мин)" % (
                    streak[key], (self.st["aside"][key] - time.time()) // 60) if n >= 3 else "", job["label"], msg[:160]))
                if streak[key] == 3:
                    # Once in a streak the agent hears of it, with the mod's reason (not the bag's list that hid it).
                    self.ask(brain, "дело «%s» (%s) не вышло 3 раза подряд: %s. Отложил на %d мин. Реши, как быть: обойти "
                                    "(сделай иначе 1–2 командами), попросить других (need add …) или отложить дольше "
                                    "(routine skip %s 120)." % (job["label"], key, reason_of(msg),
                                                                (self.st["aside"][key] - time.time()) // 60, key))
                return
            # A quiet deed (the common work): counted as any, two in a row set it aside for a while.
        n = self.st["fails"].get(key, 0) + 1
        self.st["fails"][key] = n
        self.note("не вышло (%d): %s — %s" % (n, job["label"], msg[:160]))
        # A craft short of ingredients is no failure of the deed: it asks for them.
        m = re.search(r"missing (.*?);", msg)
        if job["argv"][:1] == ["craft"] and m and not m.group(1).strip() and self.last_ctx is not None:
            # An older mod lists nothing missing when one thing fills several cells: what it takes, less what the bag has.
            t = re.search(r"it takes (.*?); missing", msg)
            if t:
                parts = []
                for part in t.group(1).split(", "):
                    mm = re.match(r"(\S+?)(?:-\*)? x(\d+)", part)
                    if mm and "(tool)" not in part:
                        short = int(mm.group(2)) - self.last_ctx.count(r"^" + re.escape(norm(mm.group(1)).rstrip("-*")))
                        if short > 0:
                            parts.append("%s x%d" % (mm.group(1), short))
                m = re.search(r"missing (.*?);", "missing %s;" % ", ".join(parts))
        if job["argv"][:1] == ["craft"] and m and self.last_ctx is not None:
            lack = {}
            for part in m.group(1).split(", "):
                mm = re.match(r"(\S+?)(?:-\*)? x(\d+)", part)
                if mm and mm.group(1) not in ("knife", "axe") and "(tool)" not in part:
                    item = norm(mm.group(1)).rstrip("-*")
                    lack[item] = lack.get(item, 0) + int(mm.group(2))
            wanted_for = self.st.get("first-for") or ""
            if key.startswith("craft-first-") and wanted_for and any(
                    i.startswith(wanted_for) or wanted_for.startswith(i) for i in lack):
                # The part's recipe takes the thing it is made for (19.10 e331: cattail tops cut from a reed basket, for
                # the basket): that recipe is no way to it — for 6 hours the part is asked for and waited on, not crafted.
                part_of = key[len("craft-first-"):]
                loops = {k: v for k, v in (self.flag("first-loop") or {}).items() if float(v or 0) > time.time()}
                loops[part_of] = time.time() + 6 * 3600
                self.set_flag("first-loop", loops)
                self.note("%s не сделать: её рецепт берёт %s — прошу у соседей и жду" % (part_of, wanted_for))
                self.st["aside"][key] = time.time() + 30
                return
            if "thatch" in lack and store_exact(self.last_ctx, "thatch", lack["thatch"]):
                # Thatch lies in the village's stores (12.10: 68 in the crate by the store while Тихон had bales tied for
                # it, and Ждана carried dry grass to and fro for them): fetched from there first.
                self.st["first"] = "thatch"
                self.st["first-n"] = self.last_ctx.count(r"^thatch$") + lack["thatch"]
                self.st["aside"][key] = time.time() + 30
                return
            if "thatch" in lack:
                # Thatch is cut from finished roofing; roofing comes from hay bales (2 make 4): ask for bales instead.
                lack["hay-normal"] = lack.get("hay-normal", 0) + int(math.ceil(lack.pop("thatch") / 2.0))
            if "hay-normal" in lack:
                # Bales are 8 dry grass each: tied by the bot itself when it has the grass (10.10 Тихон held 33 and waited
                # for bales), and the neighbours' spare grass asked for (the player: «оставьте себе нужное, остальное Тихону»).
                grass = self.last_ctx.count(r"^drygrass$")
                if grass >= 8:
                    self.st["first"] = "hay-normal"
                    self.st["first-n"] = self.last_ctx.count(r"^hay-normal") + 2     # two more bales: four roofing
                    self.st["aside"][key] = time.time() + 30
                    return
                village.post_want(self.data, self.id, self.last_ctx.name(self.id), "drygrass", 8 * lack["hay-normal"] - grass,
                                  "на снопы: " + job["label"])
            stored = None
            for item, n in lack.items():
                if WANTABLE.match(item):        # parts it makes itself (a ridge for a ridge end) are crafted, not asked for
                    # In the village's stores: fetched from there first (plan's «first»), not asked of the neighbours
                    # (12.10: «если ему что-то нужно, в первую очередь обращаться к общим складам»).
                    if stored is None and store_exact(self.last_ctx, item, n):
                        stored = (item, n)
                        continue
                    village.post_want(self.data, self.id, self.last_ctx.name(self.id), item, n, "на " + job["label"])
            parts = [i for i in lack if not WANTABLE.match(i)]
            if parts:
                self.st["first"] = parts[0]     # a part it makes itself: crafted first (plan), then this again
                if not key.startswith("craft-first-"):
                    what = next((a[5:].lstrip("=") for a in job["argv"] if a.startswith("what=")), "")
                    self.st["first-for"] = norm(what) if what else ""
                # As many as the craft lacks (12.10 «стол: missing plank-* x5» with 2 planks in the bag: without first-n
                # the 2 counted as done at once, and 71 planks in the start chest were never fetched — 6 tries).
                self.st["first-n"] = self.last_ctx.count(r"^" + re.escape(parts[0])) + lack[parts[0]]
            elif stored:
                self.st["first"] = stored[0]
                self.st["first-n"] = self.last_ctx.count(r"^" + re.escape(stored[0]) + "$") + stored[1]
                self.st["aside"][key] = time.time() + 30
                return
            # Short again and again (10.10 winter: no hay for the roofing, a try every 2 minutes): a longer wait each
            # time, up to half an hour; the fails count resets when it comes out.
            self.st["aside"][key] = time.time() + min(1800, 120 * n)
            return
        # Never shorter than a hook set it (12.10 a path's 12 hours of rest became 22 minutes here) nor than the streak asks.
        aside = self.st["aside"]
        if n >= FAILS_TO_ASK and job.get("quiet"):
            aside[key] = max(aside.get(key, 0), time.time() + SET_ASIDE // 2, longer)
            self.st["fails"][key] = 0
        elif n >= FAILS_TO_ASK:
            aside[key] = max(aside.get(key, 0), time.time() + SET_ASIDE, longer)
            self.st["fails"][key] = 0
            self.ask(brain, "дело «%s» (%s) не вышло %d раза: %s. Отложил на %d мин. Реши, как быть: обойти (сделай иначе "
                            "1–2 командами), попросить других (need add …) или отложить дольше (routine skip %s 120)."
                     % (job["label"], key, n, reason_of(msg), (aside[key] - time.time()) // 60, key))
        else:
            aside[key] = max(aside.get(key, 0), time.time() + 90, longer)

    def _stuck(self, msg, brain, job=None):
        """Repeated immobility requests a route review, never an unchecked teleport.

        The old centre+1 rescue put Добрыня beside the village fire on 11.10;
        rest stayed there and he burned. Keep ordinary failure/backoff handling
        and the unfinished job's state until an actual way out is found.
        """
        moved = None
        if job and job.get("pos") and self.last_ctx is not None:
            now = Ctx(self.data, self.id, ctl.bots_list()).pos()
            if now:
                moved = math.dist([job["pos"][0], job["pos"][-1]], [now[0], now[-1]])
        # StripSkill always explains why high leaves remain. That annotation
        # says nothing about the resident's ability to walk away from the tree.
        path_message = (msg or "").replace("(higher ones out of reach stay)", "")
        signs = re.search(r"no path|keeps walking away|out of (my )?reach|could not reach|cannot reach|stuck on the way", path_message)
        if signs and not re.search(r"felled|dug [1-9]|picked up|went|walked|arrived", msg) and (moved is None or moved < 2):
            self.st["stuck"] = self.st.get("stuck", 0) + 1
        else:
            self.st["stuck"] = 0
            return False
        if self.st["stuck"] < 2 or self.last_ctx is None:
            return False
        self.st["stuck"] = 0
        now = time.time()
        self.set_flag("path-blocked", {"at": now, "pos": self.last_ctx.pos(), "job": (job or {}).get("key"),
                                       "why": (msg or "")[:240]})
        if now - (self.flag("path-help-at") or 0) >= 600:
            self.set_flag("path-help-at", now)
            self.note("нет пути из текущего места: требуется проверить выход, перенос не выполнялся")
            self.ask(brain, "Не удалось выйти из текущего места после двух попыток. Положение: %s. "
                     "Проверь выход из шахты или обход препятствия; незавершённое дело сохранено. "
                     "Причина: %s" % (self.last_ctx.pos(), (msg or "")[:180]), important=True)
        return False                       # _failed keeps the real failure and its retry delay

    def _guarded(self, deeds):
        """The playbook's deeds; an error in it (a bug in one part of it) does not stop the look silently (11.10 a TypeError
        in hut() stood Тихон still for 9 minutes, unseen): noted in the log once in 10 minutes with where it was, the
        traceback in brain/routine-error.txt, and the deeds before it still count."""
        try:
            for d in deeds:
                yield d
        except Exception as ex:      # noqa: BLE001
            import traceback
            now = time.time()
            if now - getattr(self, "err_at", 0) > 600:
                self.err_at = now
                tb = traceback.format_exc()
                where = re.findall(r"in (\w+)\n", tb)
                self.note("ошибка распорядка: %s: %s (%s)" % (type(ex).__name__, str(ex)[:120], " → ".join(where[-3:])))
                try:
                    with open(os.path.join(os.path.dirname(self.path), "routine-error.txt"), "w", encoding="utf-8") as f:
                        f.write(time.strftime("%d.%m %H:%M:%S\n") + tb)
                except OSError:
                    pass
                self.save()

    def ask(self, brain, text, important=False):
        import occupation
        text = occupation.ask_filter(self, text, important)     # a soul hears only its own work's questions, unprompted
        if text is None:
            return False
        brain = brain or self.brain
        now = time.time()
        # A building to design (or its draft turned down), a building finished: the builder's own turns, rare and worth
        # it — counted apart, 6 an hour, so the routine's other asks do not use them up (11.10 «твой чертёж не годится»
        # never reached Тихон: the hour's 4 asks were spent).
        key = "asksImportant" if important else "asks"
        self.st[key] = [t for t in self.st.get(key) or [] if now - t < 3600]
        if len(self.st[key]) >= (6 if important else ASKS_PER_HOUR) or brain is None:
            self.note("агенту не сказано (лимит): " + text[:120])
            return False
        self.st[key].append(now)
        brain.take({"type": "routine", "msg": text, "t": now})
        return True

    # ---- a look, every few seconds while the bot is free ----

    def tick(self, brain, entries):
        import occupation
        if time.time() - float(getattr(self, "halfbuilt_at", 0) or 0) >= 600:
            # The village's leftover buildings (halfbuilt.py, 14.11 the player «разобрать их или достроить»): its own plans
            # looked over, forgotten, queued to finish or to take down — a soul's too, before its occupation's gate.
            try:
                import halfbuilt
                c = Ctx(self.data, self.id, entries)
                c.rt = self
                with self.lock:
                    halfbuilt.tend(self, c)
            except Exception as e:      # noqa: BLE001 — the census half-written: next look
                self.halfbuilt_at = time.time()
                self.note("недострои: %s" % str(e)[:160])
        if time.time() - float(getattr(self, "prices_at", 0) or 0) >= 30:
            # The personal price list's sales against the hand-overs (pricelist.py, 17.11): a pay received, the goods given,
            # a pay overdue becomes a debt the resident remembers — a soul's too, before its occupation's gate.
            self.prices_at = time.time()
            try:
                import pricelist
                for line in pricelist.settle(self.data, self.id):
                    self.note("прайс: %s" % line[:160])
            except Exception as e:      # noqa: BLE001 — the file half-written: next look
                self.note("прайс: %s" % str(e)[:160])
        try:
            # Its stroll zone (the mod walks an idle body back into it, however far) by its village: a moved village left
            # every zone 30 km off (26.11 «Проба» e1) — a soul's too, before its occupation's gate.
            import homezone
            homezone.tend(self, entries)
        except Exception as e:      # noqa: BLE001 — the next look
            self.note("зона прогулки: %s" % str(e)[:160])
        if occupation.gate(self, brain, entries):
            return                          # a resident with a soul: its occupation and instinct (occupation.py)
        now = time.time()
        self.brain = brain
        self.take_outside()
        # (22.11.2026: стиль пересматривает архитектор — the village's first style is the service's, not a resident's
        # turn: stylework.first_tick from village_architect.tick; no question to any resident, no review here)
        if now < self.next_at or self.busy() or self.paused() or handoffs.held(HOLD, self.id, now) or vein_holds(self):
            return
        self.next_at = now + TICK
        job = self.st.get("job")
        if job:
            if not self.recovered:
                self.recovered = True
                self.recover(entries, brain)
                return
            if self.cut_for_life(entries, job):
                return                      # (А4: the tree's node first — the next look gives it)
            if (job.get("argv") or [""])[0] == "rest" and now - float(job.get("at") or now) > 20 \
                    and self.cut_rest_for_food(entries, job):
                return
            if (job.get("argv") or [""])[0] in ("rest", "sleep") and now - float(self.flag("food-watch-at") or 0) > FOOD_BOARD_EVERY:
                # The food budget kept by the steward through the night too (her plan waits while she sits or sleeps).
                self.set_flag("food-watch-at", now)
                try:
                    fc = Ctx(self.data, self.id, entries)
                    fc.rt = self
                    if fc.kind() == "S":
                        for fd in food_watch(fc, self):
                            fd.fn(fc)
                except Exception:      # noqa: BLE001 — the census half-written: next time
                    pass
            free = not Ctx(self.data, self.id, entries).busy()
            self.free_seen = self.free_seen + 1 if free else 0
            if now - job["at"] > JOB_TIMEOUT or (self.free_seen >= 3 and now - job["at"] > 120):
                # Its end went by unseen (the panel restarted meanwhile): the bot is free, the job is over.
                self.note("итог не пришёл: %s" % job["label"])
                self._release(job)
                self.st["job"] = None
                self.save()
            return
        self.recovered = True
        ctx = Ctx(self.data, self.id, entries)
        e = ctx.entries.get(self.id)
        if e:
            self.events_path = os.path.join(self.data, *e["events"].split("/"))
        if ctx.vid is None:
            return                          # not a villager (any more)
        s = ctx.state()
        if not ctx.body() or now - s.get("ts", 0) > ctl.SERVER_SILENT:
            return                          # out of the world or the server is down (e392: 30 s let orders be dropped)
        if ctx.body().get("task"):
            return                          # busy with someone else's order
        self.last_ctx = ctx
        effects.release(self, s)            # a deed held for going round: free again once it carries or stands otherwise
        # Something it asked for is ready with a neighbour: it stands by (up to 2 min) to be handed it.
        if expecting(ctx):
            self.st["waitSince"] = self.st.get("waitSince") or now
            if now - self.st["waitSince"] < 120:
                return
        else:
            self.st["waitSince"] = 0
        stage = ctx.stage()
        if ctx.view.get("stage") != stage and self.id == ctx.residents()[0]:
            village.set_stage(self.data, ctx.vid, stage, "этап %d: «%s»" % (stage, STAGES.get(stage, "?")))
        deed = None
        # The priorities of kinds of work are gone (17.10: «удалим систему приоритетности работ в целом и
        # оставим это на откуп субагенту»): the routine goes down its playbook; the agent decides what is more important.
        pick = None
        off = admin_off(self.data, self.id)             # deeds the admin turned off in the panel (routine-admin.json)
        off = off + [str(k) for k in self.st.get("ownOff") or []]      # … and the resident's agent (routine off <дело>)
        # A `routine skip KEY` (the overseer, the agent) holds the deeds under KEY too: 17.10 21:09 the overseer's skip
        # yard-hay-mow did not hold Аве's yard-hay-mow-zone-… tiles, she mowed 0 at 21:16, 21:17, 21:18 (e189).
        held = [k for k, v in (self.st.get("aside-edits") or {}).items()
                if isinstance(v, dict) and float(v.get("until") or 0) > now and self.st["aside"].get(k, 0) > now]
        wood_open = not wood_decided(ctx)
        style_open = not style_decided(ctx)
        # A wattle fence being drawn or built (its deeds proj-draft, proj-build) is of sticks: no wait (12.11 e16).
        fence_free = (wood_open or style_open) and wattle_fence(fence_target(ctx, (self.st.get("hut") or {}).get("for")))
        for d in tool_checked(ctx, self, self._guarded(life_first(ctx, self))):
            if d is None:
                continue
            if self.st["aside"].get(d.key, 0) > now:
                continue
            if fence_free and d.key.startswith("proj-"):
                pass
            elif wood_open and WOOD_DEEDS.match(d.key):
                continue                    # felling and building wait for the village's wood to be chosen (11.11)
            elif style_open and STYLE_DEEDS.match(d.key):
                continue                    # new buildings are drawn in the village's style, once it has one (12.11)
            if held and any(d.key.startswith(k + "-") for k in held):
                continue
            if off and any(d.key == k or d.key.startswith(k + "-") for k in off):
                continue
            import lifetree
            if lifetree.sleep_night(ctx) and not d.night:  # (no sleep: the night is for work — 17.11 №3)
                continue
            cl = CLAIM.get(d.key) if d.claim else None
            if cl and cl[0] != self.id and cl[1] > now:
                continue                    # a neighbour is at it
            if give_no_room(ctx, d):
                continue                    # their bag full: given once it has room (e416)
            if eating.blocked(ctx, self, d):
                continue                    # eats while its agent chooses its food; roots not as the last resort (12.11)
            if pick is not None:
                v = pick.offer(d)           # take: now; skip: its kind is off; keep: look further; enough: the best seen
                if v == "skip":
                    continue
                if v == "keep":
                    continue
                deed = d if v == "take" else pick.best()
                break
            deed = d
            break
        else:
            if pick is not None:
                deed = pick.best()
        if deed is None:
            # Standing with nothing to do is written down (the panel's «Занятость» tells it from a wait for the agent).
            import busyness
            busyness.mark_empty(self, now)
            import occupation
            if occupation.idle(self, now):
                return                      # a soul chooses its work when it wants: no «по распорядку дел нет»
            # Nothing in the playbook (10.10 21:19 every resident stood: homes, the storehouse and its chests, the cellar,
            # the signpost all done; the player: «больше самостоятельности и активности»): the agent thinks of work.
            if not ctx.night() and now - self.st.get("idle-asked", 0) > IDLE_ASK:
                self.st["idle-asked"] = now
                # What the village lacks, said in the ask itself: an agent told only «do something useful» walked about and
                # talked (11.10 Тихон led three times from the fire to his house and back in three minutes).
                needs = "; ".join((n.get("what") or "")[:70] for n in ctx.view.get("needs") or [] if not n.get("done"))[:300]
                wants = "; ".join("%s просит %s ×%s" % (w.get("name"), w.get("item"), w.get("n"))
                                  for w in ctx.view.get("wants") or [] if w.get("for") != self.id)[:300]
                # A village with a player elder (11.11: «если полезных дел прямо сейчас нет, НПС должен подойти к
                # старосте деревни и спросить, чем ему заняться, а не просто стоять без дела»): the elder, not the fire.
                pls = ctx.view.get("players") or {}
                fw = str((ctx.view.get("founded") or {}).get("who") or "")
                elders = [(m or {}).get("name") or k[2:] for k, m in pls.items() if village.is_elder(m) or k == fw]
                # (12.11: facts, not a menu of deeds — the agent decides what to take up, or to rest)
                online = {p.lower() for p in players_online(ctx.data)}
                idle_end = ("Староста %s %s — у него можно спросить, чем заняться (`come player=%s`)." % (
                    elders[0], "в игре" if elders[0].lower() in online else "сейчас не в игре", elders[0]) if elders else "")
                self.ask(brain, "По распорядку дел нет. "
                                + ("Нужды деревни: %s. " % needs if needs else "Нужд на доске нет. ")
                                + ("Просят соседи: %s. " % wants if wants else "")
                                + ("Цель деревни: %s. " % ctx.view["purpose"]["text"]
                                   if isinstance(ctx.view.get("purpose"), dict) and ctx.view["purpose"].get("text") else "")
                                + idle_end + " Чего сколько на складах — `whereis <вещь>`, что вокруг — `scout x,z`.")
                self.save()
            return
        if deed.claim:
            CLAIM[deed.key] = (self.id, now + JOB_TIMEOUT)
        self.st["current"] = {"key": deed.key, "label": deed.label, "stage": stage}
        if deed.fn is not None:                 # a change of the board: here and now
            try:
                deed.fn(ctx)
                self.note("сделано: %s" % deed.label)
            except Exception as ex:      # noqa: BLE001
                self.note("не вышло: %s — %s" % (deed.label, ex))
                self.st["aside"][deed.key] = now + 300
            self.save()
            return
        import workbridge
        if workbridge.promote(self, ctx, deed):
            return
        if getattr(self, "occ_stamp", None) and getattr(deed, "life_imp", None) is None:
            deed.occ = self.occ_stamp           # the soul's «работа»: its jobs are the occupation's (occupation.owns_body;
            #                                     a tree's danger or body deed is no step of it — Д5 step 5)
        try:                                    # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
            import chooser
            board = str(deed.key).startswith("board-") or str(deed.label).startswith("доска")
            imp = getattr(deed, "life_imp", None)
            if imp is not None:             # (Д5 step 5: a node of the tree, ahead of the playbook)
                import lifetree
                key = next((k for k, v in lifetree.IMP.items() if v == imp), None)
                src = "lifetree:%s" % key if "lifetree:%s" % key in chooser.SOURCES else "lifetree:other"
                chooser.note(self.data, self.id, src, deed.label, layer=chooser.layer_of_importance(imp))
            else:
                chooser.note(self.data, self.id, "commonboard" if board else "routine.playbook", deed.label)
        except Exception:      # noqa: BLE001
            pass
        self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
        self.thread.start()

    def cut_rest_for_food(self, entries, job):
        """Sitting by the fire with food over its need while a neighbour near starves: the rest is cut short, the next tick
        hands the food over (feed_hungry; 19.10 e333: Твердислав «rest до 21:04 и снова rest» beside Чеслава at 22 %)."""
        if time.time() - float(self.flag("rest-cut-at") or 0) < 300:
            return False
        try:
            ctx = Ctx(self.data, self.id, entries)
            ctx.rt = self
            d = next(iter(feed_hungry(ctx)), None)
        except Exception:      # noqa: BLE001 — a half-written state: the next tick
            return False
        if d is None:
            return False
        self.set_flag("rest-cut-at", time.time())
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=PREFIX, PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(self.id), "stop"],
                           capture_output=True, env=env, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return False
        self.note("отдых прерван: %s" % d.label)
        self._release(job)
        self.st["job"] = None
        self.next_at = 0
        self.save()
        return True

    def cut_for_life(self, entries, job):
        """A deed in progress looked over against the survival tree every lifetree.CHECK_EVERY (А4, plan §7.3): its things
        after death, the last chance, starving with food at hand — the deed is stopped and the next look gives the tree's
        node (a food deed is not stopped for food)."""
        import lifetree
        if str(job.get("key") or "") in lifetree.FEED_KEYS or time.time() - float(self.flag("life-check-at") or 0) < lifetree.CHECK_EVERY:
            return False
        self.set_flag("life-check-at", time.time())
        try:
            ctx = Ctx(self.data, self.id, entries)
            ctx.rt = self
            why = lifetree.urgent(ctx, self)
        except Exception:      # noqa: BLE001 — a half-written state: the next look
            return False
        if not why:
            return False
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=PREFIX, PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(self.id), "stop"],
                           capture_output=True, env=env, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return False
        self.note("дело «%s» прервано: %s" % (job.get("label"), {"loot": "вещи после смерти", "storm": "буря времени — под крышу", "night": "ночь, зверь рядом — к своим","last": "последний шанс — голод",
                                                               "starving": "голод, еда при себе"}.get(why, why)))
        self._release(job)
        self.st["job"] = None
        self.next_at = 0
        self.save()
        return True

    def _start(self, deed, brain):
        """Starts a deed through ctl.py (its orders get ids starting with r) and remembers the job to wait for. A deed
        with force (lifetree: starving, its things after death) goes without ifidle — the mod puts it in place of the
        body's order —, and the agent's own order it breaks off is kept to be given back (lifetree.resume_deed)."""
        force = bool(getattr(deed, "force", False))
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=PREFIX,
                   CLAUDEBOT_IFIDLE="1", PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        if force:
            env.pop("CLAUDEBOT_IFIDLE", None)
            try:
                import lifetree
                lifetree.remember_interrupted(self.data, self.id)
            except Exception:      # noqa: BLE001
                pass
        if deed.hold is not None:
            lease = handoffs.lease(self.id, deed.hold)
            self.st["handoff"] = lease
            self.st["holding"] = deed.hold
            handoffs.remember(HOLD, lease)
            self.save()
            entry = (self.last_ctx.entries.get(int(deed.hold)) or {}) if self.last_ctx is not None else {}
            receiver = ctl.read_json(os.path.join(self.data, *entry["state"].split("/"))) if entry.get("state") else {}
            hold = handoffs.hold_args(receiver, lease["key"])
            if hold:
                try:
                    subprocess.run([sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(deed.hold)] + hold,
                                   capture_output=True, env=env, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except (OSError, subprocess.TimeoutExpired):
                    self.note("получателю не дошло ожидание передачи; подойду к нему сам")
        cmd = [sys.executable, os.path.join(HERE, "ctl.py"), "--bot", str(self.id)] + deed.argv
        env['CLAUDEBOT_ROUTINE_WORK'] = json.dumps(dict(bot=self.id, key=deed.key, label=deed.label,
            argv=deed.argv, ok=deed.ok, quiet=deed.quiet, claim=deed.claim, fine=deed.fine,
            pos=self.last_ctx.pos() if self.last_ctx is not None else None), ensure_ascii=False)
        returncode = 0
        looked = animals_looked(self, deed.argv)
        try:
            if looked is not None:
                out = looked                    # (the same look a moment ago: its answer, no question to the mod — e11)
            else:
                r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                out = (r.stdout or "") + (r.stderr or "")
                returncode = r.returncode
                animals_note(self, deed.argv, out)
        except subprocess.TimeoutExpired:
            out = "нельзя: не ответил за 240 с"
            returncode = 1
        except OSError as ex:
            out = "нельзя: не удалось запустить приказ: " + str(ex)
            returncode = 1
        out = out.strip()
        if "Traceback (most recent call last)" in out:
            # The journal keeps 160 characters: of a trace only its first frame («ctl.py line 890, in <module>», e370) —
            # the error's own last line is what the overseer and the admin need; the whole trace goes to a file.
            try:
                with open(os.path.join(self.data, "claudebots", str(self.id), "routine-error.txt"), "a",
                          encoding="utf-8") as f:
                    f.write("%s %s %s\n%s\n" % (time.strftime("%d.%m %H:%M:%S"), deed.label, deed.argv, out))
            except OSError:
                pass
            out = "нельзя: ошибка — %s (стек в routine-error.txt)" % out.strip().splitlines()[-1][:200]
            returncode = returncode or 1
        m = re.search(r"\b(%s\d+)\b" % PREFIX, out)
        quick = deed.argv[0] == "construct" and "dry=true" in deed.argv
        job = {"id": m.group(1) if m else None, "key": deed.key, "label": deed.label, "argv": deed.argv, "at": time.time(),
               "ok": deed.ok, "quiet": deed.quiet, "claim": deed.claim, "fine": getattr(deed, "fine", None),
               "progress": getattr(deed, "progress", None),
               "pos": self.last_ctx.pos() if self.last_ctx is not None else None}
        if self.last_ctx is not None and effects.expect(deed.argv):
            # What it carries and where it stands as the deed was chosen: the world's verdict on its end (effects.py).
            try:
                job["before"] = effects.snapshot(self.last_ctx.state())
            except Exception:      # noqa: BLE001 — no verdict then
                pass
        if getattr(deed, "own_fail", False):
            job["ownFail"] = True               # its hooks handle a failure (oredeep: the deep mine) — occupation.settled
        occ = getattr(deed, "occ", None) or getattr(self, "occ_stamp", None)
        if occ:
            job["occ"] = occ                    # a deed of a soul's occupation (occupation.py; «работа» of any line)
        if quick or returncode or (not m and not out.startswith("нельзя")):
            # Answered at once (a dry run, a question): its answer is the result.
            if self._stuck(out, brain):
                self.save()
                return
            job["id"] = "now"
            failed = returncode or out.startswith("нельзя") or "failed" in out.split("\n")[-1] or \
                (not quick and "не хватает" in out) or (deed.ok and not re.search(deed.ok, out))
            worked, words = effects.settle(self, job, "failed" if failed else "done", out)
            if worked is False:
                failed, out = True, "ничего не изменилось (%s): %s" % (words, out)     # done, the world the same
            if failed:
                if deed.fail:
                    FAIL[(self.id, "now")] = deed.fail
                if job.get("occ"):
                    import occupation
                    occupation.settled(self, dict(job, ok=None), "failed", out)
                self._failed(job, out, brain)
            else:
                if deed.done:
                    DONE[(self.id, "now")] = deed.done
                if job.get("occ"):
                    import occupation
                    occupation.settled(self, dict(job, ok=None), "done", out)
                self._done(job, out)
        elif m:
            if deed.done:
                DONE[(self.id, job["id"])] = deed.done
            if deed.fail:
                FAIL[(self.id, job["id"])] = deed.fail
            self.st["job"] = job
            self.note("начато: %s" % deed.label)
            # A quick order (a craft) may have ended before the job was noted here: its end is in the events already.
            time.sleep(0.5)
            self.find_end(brain)
        else:
            job["id"] = "now"
            effects.settle(self, job, "failed", out)
            if deed.fail:
                FAIL[(self.id, "now")] = deed.fail
            if job.get("occ"):
                import occupation
                occupation.settled(self, dict(job, ok=None), "failed", out)
            self._failed(job, out, brain)
        if job["id"] == "now":
            self.next_at = min(self.next_at, time.time() + 1)      # answered at once: the next look soon, as on_event
        self.save()

    def recover(self, entries, brain):
        """After a restart: the end of the job it was waiting for may already be in the bot's events."""
        e = next((x for x in entries if int(x["id"]) == self.id), None)
        if e:
            self.events_path = os.path.join(self.data, *e["events"].split("/"))
        self.find_end(brain)

    def find_end(self, brain):
        """Looks for the end of the awaited job in the tail of the bot's events (it may have gone by unseen)."""
        job = self.st.get("job")
        path = getattr(self, "events_path", None)
        if not job or not path:
            return
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                f.seek(max(0, size - 400000))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return
        for line in reversed(lines):
            if job["id"] not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("id") == job["id"] and ev.get("state") in ("done", "failed", "stopped", "rejected", "ok"):
                self.on_event(ev, brain)
                return

    # ---- for the agent and the panel ----

    def summary(self):
        cur = self.st.get("current") or {}
        aside = {k: v for k, v in self.st["aside"].items() if v > time.time()}
        out = {"on": self.st.get("on", True), "paused": self.paused(), "job": (self.st.get("job") or {}).get("label"),
               "current": cur.get("label"), "stage": cur.get("stage"), "aside": sorted(aside)}
        if self.st.get("log"):
            out["last"] = self.st["log"][-1][1]
        return out

    def line(self):
        s = self.summary()
        if s["paused"]:
            # 12.10: выключенный (on: false — включает админ) и поставленный на паузу (до времени) — разное; Клод называл
            # выключенный распорядок «на паузе», а админ в панели видел «вкл».
            if not s["on"]:
                return "распорядок: выключен (включает админ)"
            return "распорядок: на паузе до %s (routine resume)" % time.strftime(
                "%H:%M", time.localtime(float(self.st.get("pausedUntil") or 0)))
        bits = ["распорядок: этап %s «%s»" % (s["stage"], STAGES.get(s["stage"] or 0, "?")) if s["stage"] else "распорядок"]
        if s["job"]:
            bits.append("сейчас: " + s["job"])
        elif s.get("last"):
            # no job: its last line, not «current» — the deed chosen last stays there after it ended (e190: Михаил's
            # «сейчас: отдать Аве», done two days before)
            bits.append("без дела, последнее: " + s["last"])
        if s["aside"]:
            bits.append("отложено: " + ", ".join(s["aside"]))
        rounds = effects.held(self)
        if rounds:
            bits.append("по кругу, пока здесь всё так же, не берусь: " + ", ".join("«%s»" % lb for _, lb in rounds))
        if self.st.get("bills"):
            bits.append("заказы изделий: " + ", ".join("%s ×%d%s" % (WARE_RU.get(b["ware"], b["ware"]), b["n"], " для " + b["for"] if b.get("for") else "")
                                                     for b in self.st["bills"]))
        return "; ".join(bits)


# What one resident asks another for: raw goods others make (the parts it crafts itself it does not ask for).
WANTABLE = re.compile(r"^(hay-normal|drygrass|log-placed-|stick$|flint$|stone-|clay-|firewood$|food$|knife$|axe$|shovel$|hoe$|soil-)")

DONE = {}       # (bot, job id) -> what to do when that job ends well
FAIL = {}       # (bot, job id) -> what to do when it fails
HOLD = {}       # (receiver, delivery key) -> deadline; each giver releases only its own meeting


if __name__ == "__main__":
    argv = sys.argv[1:]
    b = None
    if "--bot" in argv:
        i = argv.index("--bot")
        b = argv[i + 1]
        del argv[i:i + 2]
    sys.exit(cli(argv, b))
