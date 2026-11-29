"""Small agents for the ClaudeBot bots: each bot whose brain is "agent" (claudebots/bots.json) gets its own.

An agent is a Claude Code session in print mode (claude -p) on a small model, resumed turn after turn, so it
remembers the bot's life. A turn starts when the bot needs its mind: chat addressed to it that the mod did not handle
by itself, the end of an order the agent gave and did not wait for, the bot's own news (hungry, died, back to life).
The agent sees the new events and the bot's state, and acts only through `python bot.py ...` in its own folder (ctl.py
for its own bot, nothing else); it speaks with `bot.py say ...`.

Files of bot N: claudebots/N/brain/ in the server's data folder: bot.py, persona.md (its instructions, rewritten each
turn from AGENT.md and the bot's name, sex and character), brain.json (its session), log.jsonl (its turns), seen.txt.
claudebots/brains.json: what every agent is doing, for the admin panel.

  python claudebot/brains.py [--data PATH]      runs the agents (the admin panel runs them itself)
  python claudebot/brains.py status [--data PATH]
"""
import functools
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402
import routine  # noqa: E402
import village  # noqa: E402
import villageline  # noqa: E402
try:
    import mind  # noqa: E402  (characters: mind.py, on with claudebots/minds-on)
except Exception:      # noqa: BLE001  (a broken mind.py must not stop the agents)
    mind = None


# The parts of this module (claudebot/brains_parts/*.py): executed, in this order, into this very namespace, so every
# function still lives in the module `brains` (tests patch brains.X, other modules call brains.X). Each part holds
# one topic; none is importable alone. SOURCE_FILES: brains.py and its parts, for whatever reads the source as text.
PARTS = ("base", "wrapper", "brain_session", "brain_poll", "brain_waits", "brain_prompts", "brain_soulprompt", "brain_memory", "brain_elder", "brain_turn")
SOURCE_FILES = (os.path.abspath(__file__),) + tuple(os.path.join(HERE, "brains_parts", p + ".py") for p in PARTS)


def _load_parts():
    doc = __doc__                      # the part's own docstring would replace the module's when exec'd
    for path in SOURCE_FILES[1:]:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), globals())
    globals()["__doc__"] = doc


_load_parts()


class Brain(_BrainSession, _BrainPoll, _BrainWaits, _BrainPrompts, _BrainSoulPrompt, _BrainMemory, _BrainElder, _BrainTurn):
    """One bot's agent: watches its events, wakes the agent, keeps its session."""

    def __init__(self, runner, entry):
        self.runner = runner
        self.id = entry["id"]
        self.entry = entry
        self.dir = os.path.join(runner.data, "claudebots", str(self.id), "brain")
        os.makedirs(self.dir, exist_ok=True)
        self.events = os.path.join(runner.data, *entry["events"].split("/"))
        self.offset = 0                 # (_resume below: where the reading stood before a restart)
        self.buffer = []
        self.wake_at = None
        self.retry_batch, self.retry_at = [], None     # a turn the Claude usage limit stopped: again after the reset
        self.thread = None
        self.state = "idle"
        self.last = None            # {t, ok, result, steps, sec}
        self.error = None
        self.turn_times = []
        self.bot_talk_times = []
        self.own_fails = []         # (time, order) of the agent's own orders that failed: a loop is not woken again
        self.loop_wake_at = None    # … but once, LOOP_REST later
        self.news_at = {}
        self.last_hour = None       # game hour at the last look (for the dawn/noon/evening/night wakes)
        self.last_turn = time.time()
        self.clock_checked = 0
        self.mem = self._load("brain.json") or {}
        self.routine = None             # a villager's everyday work without the model (routine.py)
        self.routine_checked = 0
        self.offset = self._resume()
        self._seed_from_log()
        self._write_wrapper()

    ROUTINE_MOVED = re.compile(r"\b(fed|took|put \d+|gave|crafted|sowed|planted)\b")

    EFFORTS = ("low", "medium", "high", "xhigh", "max")
    # A model's effort when the resident has no word of its own (14.11, after the A/B/C hour in
    # operations/model-abc/REPORT.md: Haiku on high did 5 of 8 steps at $0.13/h, on low 4 at $0.05/h, Sonnet low 4 at $0.79/h).
    DEFAULT_EFFORT = {"haiku": "high"}


class Runner:
    """All agents of one server's data folder."""

    def __init__(self, data):
        self.data = data
        self.claude = find_claude()
        self.login_ok = None
        self.login_checked = 0
        self.entries = []
        self.brains = {}
        self.stop_flag = threading.Event()
        self._ref = None
        self._ref_at = None
        self.procs = set()          # the claude calls going on (run_tree): stop() kills their trees
        self.started_at = self.loop_at = time.time()       # loop_at: the last whole pass of the loop
        self.turn_at = 0            # the last turn begun or ended, any resident
        self.thread = None
        self.lanes = {}             # lane index -> its thread (Runner._lane), when the heads poll in lanes
        self.lane_lap = {}          # lane index -> when it last polled each of its residents once
        self.lane_now = {}          # lane index -> (the resident it polls, since when)
        self.lane_map = {}          # a resident's place (village id; None — the base) -> its lane index
        self.lane_gen = 0           # lanes of an older generation end after their poll (the count of lanes changed)
        self._lane_threads = []     # every lane begun (threads_left: one still in a poll after stop)
        self._slot_lock = threading.Lock()
        self._slot_grants = []      # turns let go this second (their threads may not be alive yet)
        self._free = (0, None)      # (when, the PC's free MB)

    def lanes_wanted(self):
        """How many lanes the heads poll in: 1 — the one loop (fewer than POLL_LANES_FROM residents, or pollLanes 1)."""
        try:
            n = int(self.config().get("pollLanes") or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            n = 1 if len(self.brains) < POLL_LANES_FROM else POLL_LANES
        places = len(set(self.lane_map)) or 1
        return max(1, min(n, places, 32))

    def free_mb(self):
        now = time.time()
        if now - self._free[0] > 5:
            self._free = (now, free_mb())
        return self._free[1]

    def turn_slot(self, player=False):
        """May one more turn begin now? Not over maxTurns going on at once (a player's word — 4 over that), nor while the
        PC's free memory is under turnReserveMB + one turn's TURN_MB; a first turn always may."""
        cfg = self.config()
        try:
            cap = int(cfg.get("maxTurns") or MAX_TURNS)
        except (TypeError, ValueError):
            cap = MAX_TURNS
        try:
            reserve = int(cfg.get("turnReserveMB") or TURN_RESERVE_MB)
        except (TypeError, ValueError):
            reserve = TURN_RESERVE_MB
        if player:
            cap, reserve = cap + 4, max(0, reserve - 500)
        with self._slot_lock:
            now = time.time()
            self._slot_grants = [t for t in self._slot_grants if now - t < 1.0]
            going = sum(1 for b in list(self.brains.values()) if b.busy()) + len(self._slot_grants)
            if going >= cap:
                return False
            free = self.free_mb()
            if going and free is not None and free < reserve + TURN_MB:
                return False
            self._slot_grants.append(now)
            return True

    def stop(self):
        """The heads stop: the loop at its next pass, every claude call going on — with its children — at once (a restart
        of the service, or of the heads alone, left them running: their bot.py orders came on top of the new turns').
        The number of calls killed."""
        self.stop_flag.set()
        procs = list(self.procs)
        for p in procs:
            kill_tree(p.pid)
        return len(procs)

    def silence(self, now=None):
        """How long the heads are silent (service.watch_brains): loop — since the loop's last whole pass (it writes
        brains.json); turn — since a turn last began or ended; waiting — residents with events for their agent, or
        thinking, not held by a limit, the budget, the login or the overseer; stuck — those thinking past the timeout."""
        now = time.time() if now is None else now
        waiting, stuck = 0, []
        for b in list(self.brains.values()):
            try:
                if not b.model_on() or b.state in ("limit", "budget", "login", "no-cli", "overseer") or b.retry_at:
                    continue
                if b.busy():
                    waiting += 1
                    if now - getattr(b, "turn_started", now) > TURN_TIMEOUT + 120:
                        stuck.append(b.id)
                elif b.buffer:
                    waiting += 1
            except Exception:      # noqa: BLE001
                continue
        return {"loop": now - self.loop_at, "turn": now - max(self.turn_at, self.started_at), "waiting": waiting,
                "stuck": stuck}

    def threads_left(self):
        """[names] of this Runner's threads still going after stop() — its loop, its turns: stuck in Python (a thread is
        not killed from outside), only a restart of the whole service ends them."""
        out = []
        if self.thread is not None and self.thread.is_alive():
            out.append("цикл")
        out += [t.name.replace("claudebot-lane-", "полоса ") for t in list(self._lane_threads) if t.is_alive()]
        out += [str(b.entry.get("name") or b.id) for b in list(self.brains.values()) if b.busy()]
        return out

    def config(self):
        """claudebots/brains-config.json over the defaults (read again every 10 s)."""
        now = time.time()
        if now - getattr(self, "_cfg_at", 0) > 10:
            self._cfg_at = now
            cfg = dict(DEFAULT_CONFIG)
            cfg.update(ctl.read_json(os.path.join(self.data, "claudebots", "brains-config.json")) or {})
            self._cfg = cfg
        return self._cfg

    def budget(self):
        """The agents' spend (all of them) over the last hour and day against the admin's caps in brains-config.json
        (budgetHourUsd, budgetDayUsd; null or none: no cap); over — "hour" or "day" when reached. Looked at every 15 s."""
        now = time.time()
        if getattr(self, "_budget", None) is not None and now - self._budget_at < 15:
            return self._budget
        cfg = self.config()
        caps = []
        for k in ("budgetHourUsd", "budgetDayUsd"):
            try:
                v = float(cfg.get(k))
                caps.append(v if v >= 0 else None)
            except (TypeError, ValueError):
                caps.append(None)
        hour, day = agent_spend(self.data, [b["id"] for b in self.entries] or list(self.brains), now)
        over = "hour" if caps[0] is not None and hour >= caps[0] else "day" if caps[1] is not None and day >= caps[1] else None
        self._budget = {"hourUsd": round(hour, 4), "dayUsd": round(day, 4), "capHourUsd": caps[0], "capDayUsd": caps[1],
                        "over": over}
        self._budget_at = now
        return self._budget

    def ready(self):
        if not self.claude:
            return False
        if not self.login_ok and time.time() - self.login_checked > 30:
            self.login_checked = time.time()
            self.watch_account(force=True)
        return bool(self.login_ok)

    def watch_account(self, force=False):
        """The Claude account may be switched while the villages live (17.10: a second subscription when the first one hit
        its weekly limit). Every 2 min — or at once when claudebots/account-changed appears (a manual switch: the panel's
        button or `python claudebot/brains.py account`) — the CLI is asked which account it runs under; on a change every
        agent waiting for the old account's limit is let go at once, and the CLI path is looked up again (an update of the
        desktop app moves it). The sessions go on: their transcripts are local files, the same for any account."""
        flag = os.path.join(self.data, "claudebots", "account-changed")
        manual = os.path.exists(flag)
        now = time.time()
        if not (force or manual or now - getattr(self, "_acct_at", 0) > 120):
            return
        self._acct_at = now
        if manual:
            try:
                os.remove(flag)
            except OSError:
                pass
            self.claude = find_claude() or self.claude
        st = auth_status(self.claude, self.data) if self.claude else None
        if st is None and self.claude and not os.path.isfile(self.claude):
            self.claude = find_claude()
            st = auth_status(self.claude, self.data) if self.claude else None
        self.login_ok = bool(st and st.get("loggedIn"))
        key = account_key(st)
        old = getattr(self, "account", None)
        self.account = key
        self.plan = (st or {}).get("subscriptionType")
        if key and (manual or (old and key != old)):
            freed = 0
            for b in self.brains.values():
                if b.retry_at or b.state in ("limit", "login", "error"):
                    b.buffer = b.retry_batch + b.buffer
                    b.retry_batch, b.retry_at = [], None
                    if b.buffer:
                        b.wake_at = now + 1
                    freed += 1
            self.account_log = {"t": round(now, 1), "from": old, "to": key, "plan": self.plan, "freed": freed,
                                "manual": manual}
            try:
                with open(os.path.join(self.data, "claudebots", "account-log.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(self.account_log) + "\n")
            except OSError:
                pass

    def skills(self, snapshot=None):
        """The ready-made skills, a line per area (macros.py), for the agents' instructions."""
        path = os.path.join(HERE, "macros.py")
        try:
            # macros.py runs its parts (macros_parts/*.py) in its own namespace: a change in any of them reloads the skills
            stamp = max(os.path.getmtime(p) for p in [path] + glob.glob(os.path.join(HERE, "macros_parts", "*.py")))
        except OSError:
            stamp = None
        if getattr(self, "_skills", None) is None or stamp != getattr(self, "_skills_at", None):
            try:
                import importlib
                import macros
                importlib.reload(macros)
                self._skills = macros.index()
            except Exception as ex:      # noqa: BLE001
                self._skills = "(список умений недоступен: %s; смотри python bot.py skills)" % ex
            self._skills_at = stamp
        if snapshot is not None:
            import macros
            return macros.index(snapshot)
        return self._skills

    def reference(self):
        path = os.path.join(HERE, "ORDERS.md")
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            stamp = None
        if self._ref is None or stamp != self._ref_at:          # read again when the file is changed
            try:
                with open(path, encoding="utf-8") as f:
                    self._ref = f.read()
            except OSError:
                self._ref = "(описание приказов не найдено: смотри python bot.py help)"
            self._ref_at = stamp
        return self._ref

    def refresh(self):
        os.environ["CLAUDEBOT_DATA"] = self.data
        self.entries = ctl.bots_list()
        # A villager whose brain is a Claude session keeps its routine too: its body works the day as ever, only no small
        # model is woken (11.10 09:16 all three villagers were set to session and would have stood idle).
        try:
            board = village.load(self.data)
        except Exception:      # noqa: BLE001
            board = None
        import farmyard
        import courier
        wanted = {b["id"]: b for b in self.entries if not b.get("removing") and (
            b.get("brain") == "agent"
            or (b.get("brain") == "session" and board is not None and (
                village.place_of(board, b["id"]) is not None or farmyard.profile(self.data, b["id"], board)
                or courier.profile(self.data, b["id"], board))))}
        for bid, b in wanted.items():
            if bid in self.brains:
                self.brains[bid].entry = b
            else:
                nb = Brain(self, b)
                # Restore every resident's in-flight shared errands before
                # polling anyone, including owners later in the bot-id order.
                # (In the dict only after it: a lane polls what is in the dict.)
                nb.check_routine()
                self.brains[bid] = nb
            try:
                self.brains[bid].lane_key = village.place_of(board, bid) if board is not None else None
            except Exception:      # noqa: BLE001
                self.brains[bid].lane_key = None
        for bid in list(self.brains):
            if bid not in wanted and not self.brains[bid].busy():
                del self.brains[bid]
        # A lane per place, in a steady order (a village's residents always in one lane; more places than lanes — some
        # lanes serve two or more villages, each whole).
        keys = sorted({getattr(b, "lane_key", None) for b in list(self.brains.values())}, key=lambda k: (k is not None, str(k)))
        self.lane_map = {k: i for i, k in enumerate(keys)}

    def _safe_budget(self):
        try:
            return self.budget()
        except Exception:      # noqa: BLE001
            return None

    def sync_eating(self):
        """claudebots/<id>/autoeat for every bot of the list (eating.sync, 12.11: «тело не должно есть
        автоматически»): there only while its agent is away and the fallback claudebots/autopilot-eats.json is on — the
        mod's body (Hunger.cs, Night.cs), the routine and the life tree eat for it then; else its agent chooses."""
        try:
            import eating
            self.autoeat = eating.sync(self.data, [b.get("id") for b in self.entries or []], self.brains)
        except Exception as ex:      # noqa: BLE001 — the brains go on; the flags as they were
            print("brains: eating: %s" % ex, file=sys.stderr)

    def write_status(self):
        s = {"ts": round(time.time(), 1), "pid": os.getpid(), "cli": self.claude, "loggedIn": self.login_ok,
             "account": getattr(self, "account", None), "plan": getattr(self, "plan", None),
             "accountChange": getattr(self, "account_log", None), "budget": self._safe_budget(),
             "model": DEFAULT_MODEL, "loopAt": round(self.loop_at, 1), "turnAt": round(self.turn_at, 1),
             "lanes": len(self.lanes) or 1, "laneLap": {str(i): round(t, 1) for i, t in list(self.lane_lap.items())},
             "laneNow": {str(i): [bid, round(t, 1)] for i, (bid, t) in list(self.lane_now.items())},
             "turnsGoing": sum(1 for b in list(self.brains.values()) if b.busy()), "freeMB": self.free_mb(),
             "bots": [b.status() for b in list(self.brains.values())]}
        path = os.path.join(self.data, "claudebots", "brains.json")
        try:
            jsonio.write(path, s)
        except OSError:
            pass
        return s

    def run(self):
        last_list = last_status = 0
        self.ready()
        if mind is not None:
            mind.keeper(self.data)          # the bots' characters (shared with the panel); they look only with minds-on
        while not self.stop_flag.is_set():
            now = time.time()
            lanes = 1
            try:
                if now - last_list > 3:
                    last_list = now
                    self.refresh()
                lanes = self.lanes_wanted()
                if lanes <= 1:
                    self._end_lanes()
                    for b in list(self.brains.values()):
                        if self.stop_flag.is_set():
                            break           # (stopped while a poll stood: the new heads poll them)
                        self._poll_one(b)
                        self._sample_flag()
                else:
                    self._keep_lanes(lanes)
                if now - last_status > 2 and not self.stop_flag.is_set():
                    last_status = now
                    self.ready()            # notices a login made meanwhile (checks at most every 30 s)
                    self.watch_account()    # a switched Claude account: the agents waiting for a limit go on at once
                    self.sync_eating()      # who eats for each resident now: its agent, or the fallback (eating.py)
                    self.write_status()
                    self._sample_flag()     # claudebots/heads-sample: where the threads stand (sample_stacks)
            except Exception as ex:      # noqa: BLE001
                print("brains: %s" % ex, file=sys.stderr)
            if lanes <= 1:
                self.loop_at = time.time()
            else:
                # A whole pass in lanes: every lane went once round its residents (a lane that hangs keeps it old — the
                # service's watch restarts the heads as ever).
                laps = [self.lane_lap.get(i, now) for i in range(lanes)]
                self.loop_at = min(laps) if laps else time.time()
            self.stop_flag.wait(0.4)
        self._end_lanes()

    def _poll_one(self, b):
        """One resident's poll; never two at once for one resident (a lane changed, the one loop came back)."""
        lock = b.__dict__.setdefault("_poll_lock", threading.Lock())
        if not lock.acquire(blocking=False):
            return False
        now = time.time()
        try:
            # One poll is a snapshot of the stores and the bags (stocks.read_cache): 23.11 the 100-resident
            # test — every holdings() of a poll re-read all 100 bodies' state.json and routine.json, 92 000
            # opens for ten polls (50 s), and a pass of the heads took over 8 minutes.
            with _read_cache():
                b.poll()    # one bot's broken routine must not stop the others' (11.10 wares() fell on a name)
            b.poll_error = None
            b.poll_ok_at = now
        except Exception as ex:      # noqa: BLE001
            print("brains %s: %s" % (b.id, ex), file=sys.stderr)
            b.poll_error = "%s: %s" % (type(ex).__name__, ex)
            b.last_poll_error = {"at": now, "message": b.poll_error}
        finally:
            b.polled_at = time.time()
            lock.release()
        return True

    def _keep_lanes(self, n):
        """n lanes going (a new count: the old lanes end after their poll, new ones begin)."""
        if len(self.lanes) != n or any(not t.is_alive() for t in self.lanes.values()):
            if len(self.lanes) != n:
                self.lane_gen += 1
                self.lane_lap = {}
            gen = self.lane_gen
            for i in range(n):
                t = self.lanes.get(i)
                if t is not None and t.is_alive() and getattr(t, "gen", None) == gen:
                    continue
                self.lane_lap[i] = time.time()
                t = threading.Thread(target=self._lane, args=(i, n, gen), daemon=True, name="claudebot-lane-%d" % i)
                t.gen = gen
                self.lanes[i] = t
                self._lane_threads = [x for x in self._lane_threads if x.is_alive()] + [t]
                t.start()
            for i in list(self.lanes):
                if i >= n:
                    del self.lanes[i]

    def _end_lanes(self):
        if self.lanes:
            self.lane_gen += 1
            self.lanes = {}
            self.lane_lap = {}

    def sample_stacks(self, secs=30.0, every=0.01):
        """Where this process's threads stand (claudebots/heads-sample → heads-sample.txt, 24.11: the 100-resident test,
        the service at a whole core and nobody knew on what): every `every` s, each thread's innermost frames of our code
        are counted; a thread waiting (a lock, a pipe, a sleep) is counted apart. Nothing is changed."""
        import collections
        import traceback
        here = os.path.dirname(os.path.abspath(__file__)).lower()
        waits = {"wait", "acquire", "sleep", "communicate", "_readerthread", "_wait_for_tstate_lock", "select", "read",
                 "readline", "accept", "_communicate", "join"}
        stacks, names, busy = collections.Counter(), collections.Counter(), collections.Counter()
        me = threading.get_ident()
        end, n = time.time() + secs, 0
        while time.time() < end:
            n += 1
            label = {t.ident: t.name for t in threading.enumerate()}
            for tid, fr in list(sys._current_frames().items()):
                if tid == me:
                    continue
                tb = traceback.extract_stack(fr)
                if not tb:
                    continue
                name = label.get(tid, "?")
                kind = "turn" if name.startswith("Thread-") else name
                idle = tb[-1].name in waits
                names[(kind, "wait" if idle else "run")] += 1
                if idle:
                    continue
                ours = [f for f in tb if f.filename.lower().startswith(here)]
                key = " < ".join("%s:%s" % (os.path.basename(f.filename)[:-3], f.name) for f in reversed(ours[-8:]))
                stacks[(kind if kind != "turn" else "turn", key + " | " + tb[-1].name)] += 1
                busy[key.split(" < ")[0] if key else tb[-1].name] += 1
            time.sleep(every)
        out = ["heads sample %s, %.0f s, %d looks" % (time.strftime("%d.%m %H:%M:%S"), secs, n), "",
               "threads (looks running / waiting):"]
        for (kind, st), c in sorted(names.items(), key=lambda kv: -kv[1]):
            out.append("  %-22s %-4s %d" % (kind, st, c))
        out += ["", "innermost function of ours, running:"]
        out += ["  %5d  %s" % (c, k) for k, c in busy.most_common(30)]
        out += ["", "stacks running:"]
        out += ["  %5d  %-16s %s" % (c, k[0], k[1]) for k, c in stacks.most_common(60)]
        label = {t.ident: t.name for t in threading.enumerate()}
        for tid, fr in sorted(sys._current_frames().items(), key=lambda kv: label.get(kv[0], "")):
            if label.get(tid, "").startswith("claudebot-lane"):
                bid = self.lane_now.get(int(label[tid].rsplit("-", 1)[1]), (None,))[0]
                out += ["", "%s (resident %s) now:" % (label[tid], bid)]
                out += ["    %s:%s %s" % (os.path.basename(f.filename), f.lineno, f.name)
                        for f in traceback.extract_stack(fr) if f.filename.lower().startswith(here)]
        with open(os.path.join(self.data, "claudebots", "heads-sample.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")

    def _sample_flag(self):
        flag = os.path.join(self.data, "claudebots", "heads-sample")
        if os.path.exists(flag) and not getattr(self, "_sampling", False):
            try:
                os.remove(flag)
            except OSError:
                return
            self._sampling = True

            def go():
                try:
                    self.sample_stacks()
                finally:
                    self._sampling = False
            threading.Thread(target=go, daemon=True, name="claudebot-sample").start()

    def _due(self, b, now):
        return bool(b.wake_at and now >= b.wake_at and not b.busy())

    def _lane(self, idx, n, gen):
        """One lane of the heads: its places' residents polled one at a time, round and round; a resident whose turn is
        due (its wake time come, no turn going) goes before the round's others, at most every 3 s (its turn may wait for
        its routine or a slot)."""
        done = set()
        extra = False               # the last poll was a due resident's second in this round: the next is the round's
        while not self.stop_flag.is_set() and self.lane_gen == gen:
            try:
                now = time.time()
                mine = [b for b in list(self.brains.values()) if self.lane_map.get(getattr(b, "lane_key", None), 0) % n == idx]
                left = [b for b in mine if b.id not in done]
                if not left:
                    self.lane_lap[idx] = now
                    done = set()
                    if not mine:
                        self.stop_flag.wait(0.5)
                        continue
                    left = mine
                due = [b for b in mine if self._due(b, now) and now - float(getattr(b, "polled_at", 0) or 0) >= 3]
                first = [b for b in due if b.id not in done]
                again = [b for b in due if b.id in done]
                if first:
                    b, extra = first[0], False
                elif again and not extra:
                    b, extra = again[0], True
                else:
                    b, extra = left[0], False
                self.lane_now[idx] = (b.id, time.time())
                if self._poll_one(b):
                    done.add(b.id)
                else:
                    done.add(b.id)
                    self.stop_flag.wait(0.05)
            except Exception as ex:      # noqa: BLE001 — the lane goes on
                print("brains lane %s: %s" % (idx, ex), file=sys.stderr)
                self.stop_flag.wait(1)
        return

    def start_thread(self):
        t = threading.Thread(target=self.run, daemon=True, name="claudebot-brains")
        self.thread = t
        t.start()
        return t


def main(argv):
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    if argv and argv[0] == "status":
        print(json.dumps(ctl.read_json(os.path.join(data, "claudebots", "brains.json")), ensure_ascii=False, indent=1))
        return 0
    if argv and argv[0] == "account":
        # the Claude account was switched by hand: the running agents look again at once and go on under it
        with open(os.path.join(data, "claudebots", "account-changed"), "w", encoding="utf-8") as f:
            f.write(str(time.time()))
        print("account change noted: the agents will re-check the Claude login within a few seconds")
        return 0
    r = Runner(data)
    print("brains for %s; claude: %s; logged in: %s" % (data, r.claude, r.ready()), flush=True)
    r.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
