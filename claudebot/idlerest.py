"""A bot with no role and no place of work — a universal hand (12.10, the player about Клод: «он должен выполнять любую
работу, которую ему скажут, а в остальное время отдыхать, поэтому я и выставил ему без роли»).

Without a routine its body stood wherever the last order left it, never slept (and held the night's hurry), and the
open job of its old routine kept refusing its agent's orders. IdleRoutine does only that: when the body has had nothing
to do for IDLE_BEFORE minutes, it rests — by its own fire if one is near (courier.json work_lodging.fire), else where it
stands — and at night it sleeps in its bed (work_lodging.bed) when that is near. Any order ends the rest at once: the
jobs' keys start with "idle-", which bot.py lets every order pass (WRAPPER in brains.py). No clock wakes of the agent: it
wakes when someone speaks to it (and, brains._nudge, when a player's errand it took waits while its body idles).

A player's request to make things (ниточка `ковать`) is an errand the code does (errands.py): its steps go before any
rest, keys «errand-…», and their failures go through the errand's own hooks.
"""
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

import ctl
import errands
import routine

IDLE_BEFORE = 120           # seconds with no job before it sits down
HANDS_AFTER = 45            # the pilot's resident with no role (playermode.py): idle this long by day — the village board
NEAR = 64                   # its bed or fire within this: walked to; farther — rests where it stands
NIGHT = (22, 6)
EXHAUSTED = 0.05            # the character's «валится с ног» (mind_defs urgent.rest): sleep before any errand


def rest_need(ctx):
    """The body's rest (0..1, the character's), 1.0 when there is no character to tell."""
    try:
        import workrest
        return workrest.needs(ctx)[1]
    except Exception:      # noqa: BLE001
        return 1.0


def lodging(data, bot):
    """Its bed and fire (courier.json work_lodging), when the profile has them."""
    cfg = ctl.read_json(os.path.join(data, "claudebots", str(bot), "courier.json")) or {}
    home = cfg.get("work_lodging") or {}

    def point(p):
        return p if isinstance(p, list) and len(p) == 3 and all(isinstance(v, (int, float)) for v in p) else None
    bed = point(home.get("bed"))
    if bed is None:
        try:                                # its own bed on the board (beds.py; 13.10 Михаил had none and slept by the fire)
            import beds
            bed = beds.bed_of(data, bot)
        except Exception:      # noqa: BLE001
            bed = None
    return bed, point(home.get("fire"))


class IdleRoutine(routine.Routine):
    day_marks = []              # no clock wakes: it is told what to do

    def tick(self, brain, entries):
        import occupation
        if occupation.gate(self, brain, entries):
            return                          # a resident with a soul: its occupation and instinct (occupation.py)
        self.brain = brain
        now = time.time()
        if not hasattr(self, "idle_since"):
            self.idle_since = now
        # The agent's `routine pause` (written into the file by its bot.py): seen before the pause is looked at (12.10
        # Михаил's agent paused it to start work, and two minutes later the rest sat him down by the fire again).
        self.take_outside()
        if now < self.next_at or self.busy() or self.paused():
            return
        self.next_at = now + 5
        ctx = routine.Ctx(self.data, self.id, entries)
        if self.st.get("job"):
            self.recover(entries, brain)
            job = self.st.get("job")
            if job and not ctx.busy() and now - job["at"] > 120:
                self.st["job"] = None           # ended without news (a restart): it simply rests again later
                self.save()
            elif job and str(job.get("key")).startswith("idle-") and job.get("id") not in (None, "now") \
                    and job.get("id") != getattr(self, "stopped_id", None) and errands.ready(self.data, self.id) \
                    and not self._sleeping_off(ctx, job) and self._errand_due(ctx):
                # An errand came while it sat by the fire: up at once (the routine's own orders wait for an idle body).
                self.stopped_id = job["id"]
                self._stop_body()
            self.idle_since = now
            return
        if not ctx.body() or not ctx.pos():
            return
        if ctx.busy():
            self.idle_since = now               # at an order: no rest till it is done and a while has passed
            return
        self.last_ctx = ctx
        self.events_path = os.path.join(self.data, ctx.entries[self.id]["events"])
        # Falling off its feet: to bed first, the errand after (13.10 Михаил at 0 % — the character stopped his tempering
        # every 4 minutes, the errand started it again from the forge, 14 times in half an hour: no pickaxe and no sleep,
        # though he had told the player «сначала посплю»).
        if rest_need(ctx) < EXHAUSTED:
            deed = self.rest_deed(ctx)
            if deed is not None and self.st["aside"].get(deed.key, 0) <= now:
                self.st["current"] = {"key": deed.key, "label": deed.label}
                self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
                self.thread.start()
            return
        ctx.rt = self
        # (Д5 step 5 leaves this routine as it is: its residents are driven by their agent or a player — the pilot's
        # resident's only reflex is its hunger below; the tree's other nodes would take the body from its driver.)
        # The pilot's resident with no role and no soul (playermode.py, 03.11): its hunger is its body's reflex, as the
        # routine's is (lifetree.food) — no role's playbook keeps it fed any more, and its agent is not woken to eat.
        if self._player():
            try:
                import lifetree
                deed = next((d for d in lifetree.food(ctx, self, soul=False)
                             if d is not None and d.fn is None and self._aside(d.key) <= now), None)
            except Exception as ex:      # noqa: BLE001 — a half-written state: the next look
                deed = None
                if now - getattr(self, "err_at", 0) > 600:
                    self.err_at = now
                    self.note("ошибка голода: %s: %s" % (type(ex).__name__, str(ex)[:160]))
            if deed is not None:
                self.st["current"] = {"key": deed.key, "label": deed.label}
                self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
                self.thread.start()
                return
        # A player's errand the agent gave the code (errands.py, ниточка `ковать`): its next step first, no waiting.
        try:
            deed = errands.next_deed(ctx, self)
        except Exception as ex:      # noqa: BLE001 — a broken errand must not stop the rest
            deed = None
            if now - getattr(self, "err_at", 0) > 600:
                self.err_at = now
                self.note("ошибка поручения: %s: %s" % (type(ex).__name__, str(ex)[:160]))
                self.save()
        if deed is not None and self._aside(deed.key) <= now:
            self.st["current"] = {"key": deed.key, "label": deed.label}
            self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
            self.thread.start()
            return
        if self._player() and now - self.idle_since >= HANDS_AFTER:
            # … and its hands by day find what the village is really short of — sticks, firewood, clay, logs, roots — by
            # the census against a stock per resident (commonboard.py: no role in it), before it sits down; its agent is
            # asked meanwhile what it wants of its own (brains «без цели»).
            try:
                import commonboard
                deed = next((d for d in commonboard.deeds(ctx, self) if self._aside(d.key) <= now), None)
            except Exception:      # noqa: BLE001 — the census half-written: the rest, as before
                deed = None
            if deed is not None:
                self.st["current"] = {"key": deed.key, "label": deed.label}
                self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
                self.thread.start()
                return
        if now - self.idle_since < IDLE_BEFORE:
            return
        deed = self.rest_deed(ctx)
        if deed is None or self.st["aside"].get(deed.key, 0) > now:
            return
        self.st["current"] = {"key": deed.key, "label": deed.label}
        self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
        self.thread.start()

    def _player(self):
        try:
            import playermode
            return playermode.on(self.data, self.id)
        except Exception:      # noqa: BLE001
            return False

    def _stop_body(self):
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX=routine.PREFIX, PYTHONIOENCODING="utf-8")
        env.pop("CLAUDEBOT_BOT", None)
        env.pop("CLAUDEBOT_IFIDLE", None)
        try:
            subprocess.run([sys.executable, os.path.join(routine.HERE, "ctl.py"), "--bot", str(self.id), "stop"],
                           capture_output=True, env=env, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            pass

    def rest_deed(self, ctx):
        pos, h = ctx.pos(), ctx.hour()
        bed, fire = lodging(self.data, self.id)
        near = lambda p: p is not None and pos is not None and math.dist([p[0], p[-1]], [pos[0], pos[-1]]) <= NEAR
        night = h is not None and (h >= NIGHT[0] or h < NIGHT[1])
        # A need the admin switched off in the panel (13.10: «мысли, отвечающие за нужду — есть, спать — не
        # должны работать»): rest off — no sleep, by night or by day; rest and leisure both off — no rest at all, it waits.
        # Both are off for everyone since 12.11 (mind.NEEDS_OFF: «убрать досуг и отдых»): it waits for an order.
        import mind
        m = routine.mind_of(ctx)
        off = lambda k: mind.need_off(m.st if m is not None else None, k)
        if off("rest"):
            if off("joy"):
                return None
            night = False
        # Dead tired by day: to bed for as long as it takes (the character's rest: +0.143 a game hour in a bed), not the
        # fire (13.10 Клод at 13 % sat by the forge's fire and went to bed only when the player said so).
        rest = rest_need(ctx)               # (no character: 1.0 — by the clock as before)
        if (night or rest < 0.3) and near(bed):
            argv = ["sleep", "bed=" + json.dumps(bed)]
            if not night:
                argv.append("hours=%g" % round(max(1.0, min(8.0, (0.85 - rest) / 0.143)), 1))
            return routine.Deed("idle-sleep", "спать между поручениями" if night else "поспать днём: валюсь с ног", argv, night=True)
        # An errand waiting a little (a forged head cooling, a store looked at again): a short sit, not four hours — but
        # not when it falls off its feet (no bed near: it sits till rested).
        short = errands.pending(self.data, self.id) and rest >= EXHAUSTED
        argv = ["rest"] + ([] if night else ["hours=%g" % (0.5 if short else 4)])
        if near(fire) and self.st.get("rest-here", 0) < time.time():
            argv.append("firepit=" + json.dumps(fire))
        return routine.Deed("idle-rest", "отдыхать между поручениями" if not night else "отдыхать ночью", argv, night=True)

    @staticmethod
    def _sleeping_off(ctx, job):
        """Not to be got up for an errand: falling off its feet, or asleep in its bed and not rested yet (a minute in bed
        lifts it over EXHAUSTED; the errand woke it then, and it was at 0 % again in the next hours)."""
        rest = rest_need(ctx)
        return rest < EXHAUSTED or (job.get("key") == "idle-sleep" and rest < 0.6)

    def _errand_due(self, ctx):
        """An errand's next step can start now: not set aside by the routine (13.10 Михаил's rest was stopped every two
        minutes for an errand step set aside for half an hour — 16 times in an hour, and no rest)."""
        try:
            ctx.rt = self
            d = errands.next_deed(ctx, self)
        except Exception:      # noqa: BLE001
            return False
        return d is not None and self._aside(d.key) <= time.time()

    def _aside(self, key):
        """Until when the deed is set aside: by its own key, or an errand's step by the skip of its kind (`routine skip
        quench` holds errand-quench too: 18.10 19:44 the overseer set quench aside for an hour, and the errand quenched
        Михаил's next shovel head at 19:52 — e271)."""
        until = float(self.st["aside"].get(key, 0))
        kind = key[len("errand-"):] if key.startswith("errand-") else None
        if kind and kind in (self.st.get("aside-edits") or {}):
            until = max(until, float(self.st["aside"].get(kind, 0)))
        return until

    def _start(self, deed, brain):
        # A step that leaves a thing at a station marks it as it goes (errands.py: a head into the forge — the restart of
        # the server or another order may cut it off with no end of the deed seen, 18.10 e276).
        started = getattr(deed, "started", None)
        if started is not None:
            try:
                started()
            except Exception:      # noqa: BLE001
                pass
        return super()._start(deed, brain)

    def _done(self, job, msg):
        super()._done(job, msg)
        self.idle_since = time.time()

    def _failed(self, job, msg, brain):
        key = str(job.get("key") or "")
        if key.startswith("errand-") or (self._player() and not key.startswith("idle-")):
            # (the pilot's own deeds — its hunger, the village board — fail as the routine's do: their hooks set the deed
            # or the board's item aside, the second failure asks its agent)
            # An errand's step: its own hook says what next (errands.py); the routine's count and wait as anywhere.
            routine.Routine._failed(self, job, msg, brain)
            self.idle_since = time.time()
            return
        # An order took over (replaced), or no bed: no news for the agent; tried again after the next idle while.
        self._release(job)
        msg = msg or ""
        if "the server restarted" in msg:
            # Cut off by a restart: simply again (13.10 Клод's rest by the forge waited 10 minutes after the deploy at
            # 10:28, walked off meanwhile and could not get back to the raised hearth).
            self.st["aside"][job["key"]] = time.time() + 5
        elif re.search(r"stuck on the way|no path|cannot get closer|caught", msg):
            self.st["rest-here"] = time.time() + 1800        # the fire cannot be reached from here: it sits where it stands
            self.st["aside"][job["key"]] = time.time() + 30
        elif "replaced by order" not in msg and "stopped" not in msg:
            self.st["aside"][job["key"]] = time.time() + 600
        self.idle_since = time.time()
