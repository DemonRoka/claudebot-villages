"""The villages' service (17.10.2026): one process that keeps the residents' agents (brains.Runner, with the characters),
«Деревня живёт» (life.py), the overseer and the engineer conveyor — apart from the admin panel, so that restarting the
panel (or the panel falling) does not stop the villages. The panel starts it if it is not running and only shows and
switches things; it reads the service's files (brains.json, life-state.json, overseer files, service.json).

  python claudebot/service.py [--data PATH] run        in the foreground (the panel starts it detached)
  python claudebot/service.py [--data PATH] start      detached, if not running
  python claudebot/service.py [--data PATH] stop | restart | status
  python claudebot/service.py [--data PATH] reload     restart once the engineer's run is over (its Python deployed)

  claudebots/service.json   heartbeat every 5 s: {"pid", "ts", "started", "parts": {...}, "errors": {...}}
  claudebots/service-stop   a request to stop (the running service sees it within 5 s)
  claudebots/service-reload a request to restart when the engineer is not busy (a restart in its run orphans it: the
                            run's claude goes on, its result is never recorded — 17.10)
Agents run only while claudebots/brains-on exists (the panel's «🧠 Агенты»), as before.
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402
# Our own tooling (the engineer conveyor, tests, deploys) lives in dev/ beside claudebot/ since 10.11 — only in the repo;
# a packaged mod has no dev/ and the service lives without the engineer.
DEV = os.path.join(os.path.dirname(HERE), "dev")

BEAT = 5
LIFE_EVERY = 30
LIFE_SOON = 10
OVERSEER_EVERY = 30
ENGINEER_EVERY = 60
ARCHITECT_EVERY = 60            # the villages' architect: one queued request at a time (village_architect.py, 17.11)
MECHANICAL_EVERY = 4            # the panel's loop did them: mechanical orders every 4 s, rebuilds' results every 10 s,
REBUILDS_EVERY = 10             # spawn points once a minute (servicework.py, 28.11, stage Д1)
SPAWNS_EVERY = 60
ELDER_EVERY = 60               # the villages' virtual elder: one village's run at most (village_elder.py, 22.11.2026)
SERVER_FRESH = 30               # admin-players.json (AdminLink, every 2 s) younger than this: the server takes orders
# The heads (brains.Runner) silent this long — no whole pass of their loop (brains.json not written), or no turn begun or
# ended while residents wait — are restarted alone (30.10 Железный Брод №19: 13 min without a turn, the service alive;
# the elder's reload brought them back). Above a turn's timeout (brains.TURN_TIMEOUT 420 s), so a long turn is no silence.
HEADS_SILENT = 480
HEADS_LEFT = 90                 # the old heads' threads still going this long after (stuck in Python): the service reloads
# The server off this long (no fresh admin-players.json): the agents and the overseer sleep till it is back (10.11
# the player: «когда я выключаю сервер, и службы ботов должны отключаться» — the heads waited for turns that could not
# come, the watchdog restarted them every 8 min). Longer than a restart of a deploy's, so a restart does not wake them twice.
SERVER_GONE = 90


def paths(data):
    cb = os.path.join(data, "claudebots")
    return {"beat": os.path.join(cb, "service.json"), "stop": os.path.join(cb, "service-stop"),
            "brains_on": os.path.join(cb, "brains-on"), "log": os.path.join(cb, "service.log"),
            "reload": os.path.join(cb, "service-reload"), "lock": os.path.join(cb, "service.lock"),
            "rush": os.path.join(cb, "life-rush.json"), "events": os.path.join(cb, "service-events.jsonl")}


def claim(path):
    """The one service of a data folder: an exclusive lock on claudebots/service.lock, held while the process lives and
    let go by the system when it ends (19.10 17:08 a reload's own restart and the panel's «службы нет — поднять» started
    two at once: neither had beaten yet, both ran). The open file, or None when another service holds it."""
    f = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def alive(pid):
    if not pid:
        return False
    try:
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259                                             # STILL_ACTIVE
        os.kill(int(pid), 0)
        return True
    except Exception:      # noqa: BLE001
        return False


def running(data):
    """The service's heartbeat, if it is alive (a fresh beat of a living pid)."""
    b = ctl.read_json(paths(data)["beat"])
    if isinstance(b, dict) and time.time() - float(b.get("ts") or 0) < BEAT * 4 and alive(b.get("pid")):
        return b
    return None


def server_up(data):
    try:
        return time.time() - os.path.getmtime(os.path.join(data, "admin-players.json")) < SERVER_FRESH
    except OSError:
        return False


class Service:
    def __init__(self, data):
        self.data = data
        self.p = paths(data)
        self.brains = None
        self.life = None
        self.overseer = None
        self.engineer = None
        self.errors = {}
        self.started = time.time()
        self.next = {"life": 0, "overseer": 0, "engineer": 0, "architect": 0, "elder": 0,
                     "mechanical": 0, "rebuilds": 0, "spawns": 0}
        self.work = None                # servicework.Work: mechanical orders, rebuilds' results, spawn points (28.11, Д1)
        self.elder_on = False           # some village has its virtual elder on (service.json parts «elder»)
        self.threads = {}
        self.heads = {"restarts": 0}    # the watchdog's restarts of the heads (service.json "heads")
        self.old_heads = None           # (Runner, when) stopped by it: its threads looked at HEADS_LEFT later
        self.down_since = self.started  # the server not seen since (a service started with it off sleeps SERVER_GONE on)
        self.asleep = False             # the server off: no agents, no overseer (sleep_check)

    def sleep_check(self, now=None):
        """The server off SERVER_GONE: the agents stop and the overseer waits; the server back — both wake. The panel's
        switch of the agents (claudebots/brains-on) stays as the admin left it."""
        now = time.time() if now is None else now
        if server_up(self.data):
            self.down_since = None
            if self.asleep:
                self.asleep = False
                self.log("сервер снова работает — агенты и смотритель просыпаются")
                self.event({"type": "wake"})
            return
        if self.down_since is None:
            self.down_since = now
        # (not seen since the service began — down_since is its start: asleep at once, no agents started for nothing)
        if self.asleep or (now - self.down_since < SERVER_GONE and self.down_since != self.started):
            return
        self.asleep = True
        killed = 0
        if self.brains is not None:
            killed = self.brains.stop()
            self.brains = None
        self.log("сервер выключен — агенты и смотритель спят, пока он не заработает (остановлено вызовов claude: %d)"
                 % (killed or 0))
        self.event({"type": "sleep", "killed": killed or 0})

    def village_cmds(self):
        """Players' /деревня in the game's chat (the mod's VillageCommand.cs: claudebots/village-cmds/in/<id>.json): the
        answer of village.player_command goes to village-cmds/out/<id>.json, which the mod tells the player (10.11
        the player: the elder lays the village's point where they stand). Returns how many were answered."""
        box = os.path.join(self.data, "claudebots", "village-cmds")
        inbox, outbox = os.path.join(box, "in"), os.path.join(box, "out")
        try:
            for n in os.listdir(outbox):        # answers nobody took (the server restarted meanwhile): gone in 10 min
                if time.time() - os.path.getmtime(os.path.join(outbox, n)) > 600:
                    os.remove(os.path.join(outbox, n))
        except OSError:
            pass
        try:
            names = sorted(n for n in os.listdir(inbox) if n.endswith(".json"))
        except OSError:
            return 0
        if not names:
            return 0
        import village
        os.makedirs(outbox, exist_ok=True)
        done = 0
        for n in names:
            path = os.path.join(inbox, n)
            try:
                with open(path, encoding="utf-8") as f:
                    req = json.load(f)
            except (OSError, ValueError):
                if time.time() - os.path.getmtime(path) > 30:      # a half-written or broken one: not answered for ever
                    os.remove(path)
                continue
            try:
                text = village.player_command(self.data, req.get("player"), req.get("pos"), req.get("text"))
            except Exception as ex:      # noqa: BLE001
                self.log("команда /деревня: %s" % traceback.format_exc()[-800:])
                text = "не вышло: %s" % ex
            out = {"id": req.get("id"), "uid": req.get("uid"), "player": req.get("player"), "text": text}
            jsonio.write(os.path.join(outbox, n), out)
            os.remove(path)
            self.log("/деревня %s от %s: %s" % (req.get("text") or "", req.get("player"), text))
            done += 1
        return done

    def elder_spawns(self):
        """claudebots/elder-spawns.json — {player: [x, y, z]}: the player elders' village points, by which the mod sets
        where they come back after a death (VillageCommand.cs). Written when village.json changed and the map with it."""
        board = os.path.join(self.data, "claudebots", "village.json")
        try:
            stamp = os.path.getmtime(board)
        except OSError:
            return
        if stamp == getattr(self, "_elders_at", None):
            return
        self._elders_at = stamp
        import village
        spawns = {"elders": village.elder_spawns(village.load(self.data))}
        path = os.path.join(self.data, "claudebots", "elder-spawns.json")
        if jsonio.read(path) == spawns:
            return
        jsonio.write(path, spawns)
        self.log("точки возрождения старост: %s" % (spawns["elders"] or "нет старост"))

    def permadeath_sweep(self):
        """The dead for good (permadeath.py; the mod lists them in bots.json «dead»): out of their village, their bookings
        and wants let go — once each; the revived back. Read only when bots.json changed."""
        path = os.path.join(self.data, "claudebots", "bots.json")
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            return
        if stamp == getattr(self, "_dead_at", None):
            return
        import permadeath
        for line in permadeath.sweep(self.data):
            self.log("пермасмерть: %s" % line)
        self._dead_at = stamp

    def _cmds_waiting(self):
        try:
            return any(n.endswith(".json") for n in os.listdir(os.path.join(self.data, "claudebots", "village-cmds", "in")))
        except OSError:
            return False

    def log(self, msg):
        try:
            with open(self.p["log"], "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%d.%m %H:%M:%S"), msg))
        except OSError:
            pass

    def _part(self, name, fn):
        """One part's step in a thread of its own (a step never overlaps the previous one); errors are kept, not raised."""
        t = self.threads.get(name)
        if t is not None and t.is_alive():
            return

        def run():
            try:
                fn()
                self.errors.pop(name, None)
            except Exception as ex:      # noqa: BLE001
                self.errors[name] = "%s: %s" % (type(ex).__name__, ex)
                self.log("%s: %s" % (name, traceback.format_exc()[-1500:]))

        t = threading.Thread(target=run, daemon=True, name="service-" + name)
        self.threads[name] = t
        t.start()

    def keep_brains(self):
        on = os.path.exists(self.p["brains_on"]) and not self.asleep
        if on and self.brains is None:
            import brains
            self.brains = brains.Runner(self.data)
            self.brains.start_thread()
            self.log("агенты запущены (claude: %s)" % self.brains.claude)
        elif not on and self.brains is not None:
            self.brains.stop()
            self.brains = None
            self.log("агенты остановлены")

    def event(self, rec):
        """A line of claudebots/service-events.jsonl: what the service did by itself."""
        try:
            jsonio.append_line(self.p["events"], dict({"t": round(time.time(), 1)}, **rec), makedirs=False)
        except OSError:
            pass

    def watch_brains(self, now=None):
        """The heads' watchdog: silent HEADS_SILENT (brains.Runner.silence) — they are restarted alone, as a reload of
        theirs: the old Runner stops (its claude calls killed with their children), the next keep_brains starts new ones,
        which take up every resident's events from its marks. The old one's threads still going HEADS_LEFT later are stuck
        in Python, which no one stops from outside: the whole service reloads (service-reload, as `service.py reload`)."""
        now = time.time() if now is None else now
        old = self.old_heads
        if old is not None and now - old[1] >= HEADS_LEFT:
            self.old_heads = None
            left = old[0].threads_left() if hasattr(old[0], "threads_left") else []
            if left:
                self.log("старые головы не отпустили (%s) — перезапуск службы" % ", ".join(left))
                self.event({"type": "heads-reload", "left": left})
                with open(self.p["reload"], "w", encoding="utf-8") as f:
                    f.write(str(now))
        r = self.brains
        if r is None or not hasattr(r, "silence"):
            return None
        s = r.silence(now)
        if s["loop"] >= HEADS_SILENT:
            why = "цикл голов стоит %d мин (brains.json не пишется)" % (s["loop"] // 60)
        elif s["turn"] >= HEADS_SILENT and s["waiting"]:
            why = "ни одного хода %d мин, ждут ход %d" % (s["turn"] // 60, s["waiting"])
        else:
            return None
        if s.get("stuck"):
            why += "; ход висит у %s" % ", ".join(str(x) for x in s["stuck"])
        killed = r.stop()
        self.brains = None                  # (keep_brains starts new ones at the next beat)
        self.old_heads = (r, now)
        self.heads = {"restarts": self.heads.get("restarts", 0) + 1, "at": round(now, 1), "why": why, "killed": killed}
        self.log("головы молчат: %s — перезапуск голов (остановлено вызовов claude: %d)" % (why, killed))
        self.event({"type": "heads-restart", "why": why, "killed": killed, "loopSec": round(s["loop"]),
                    "turnSec": round(s["turn"]), "waiting": s["waiting"], "stuck": s.get("stuck") or []})
        return why

    def life_step(self):
        self.life_at = time.time()
        if self.life is None:
            import life
            self.life = life.Life(self.data)
        self.life.tick(server_up(self.data))
        self.next["life"] = time.time() + (LIFE_SOON if getattr(self.life, "pending", False) else LIFE_EVERY)

    def nap(self, sec):
        """Sleeps up to sec; a switch of «Деревня живёт» pressed in the panel (claudebots/life-rush.json) brings the life
        step at once (19.10: an off village must leave the world at once, as ⏏ in each bot's card)."""
        end = time.time() + sec
        while time.time() < end and not os.path.exists(self.p["stop"]):
            if self._cmds_waiting():            # a player's /деревня: answered within a second, not after the beat
                self._part("village-cmds", self.village_cmds)
            if os.path.exists(self.p["rush"]) and time.time() - getattr(self, "life_at", 0) > 1.0:
                t = self.threads.get("life")
                if t is None or not t.is_alive():
                    self.next["life"] = 0
                    return
            time.sleep(0.2)

    def architect_step(self):
        """The villages' architect (docs/village-architect.md): requests left half-done by a stop are queued again, then the
        oldest queued one is drawn — one model call or three, the plan checked and put on the board."""
        import village_architect
        if not getattr(self, "_arch_recovered", False):
            village_architect.recover(self.data)
            self._arch_recovered = True
        village_architect.tick(self.data)

    def elder_step(self):
        """The villages' virtual elder (docs/village-elder.md, 22.11.2026: виртуальный староста): a village due — a new game
        morning or a new step of its ladder — gets one model call and its tasks."""
        import village_elder
        self.elder_on = village_elder.any_on(self.data)
        if self.elder_on:
            village_elder.tick(self.data)

    def elderchat_step(self):
        """One admin's message to a village's elder answered (village_elder.chat_tick; nothing waits — a look at a file)."""
        import village_elder
        village_elder.chat_tick(self.data)

    def _work(self):
        if self.work is None:
            import servicework
            self.work = servicework.Work(self.data, runner=lambda: self.brains, server_up=lambda: server_up(self.data))
        return self.work

    def mechanical_step(self):
        """The admin's mechanical orders (mechanical_orders.Worker): the queue advanced, the plans' commands put to bots."""
        self._work().keep_mechanical()

    def rebuilds_step(self):
        """The results of the houses' rebuilds (claudebots/rebuilds.json) by the builders' events."""
        self._work().watch_rebuilds()

    def spawns_step(self):
        """The residents' spawn points (a village's resident comes back at its centre): only with the server up."""
        self._work().keep_spawns()

    def overseer_step(self):
        if self.overseer is None:
            import overseer
            self.overseer = overseer.Overseer(self.data)
        self.overseer.tick()

    def engineer_step(self):
        if self.engineer is None:
            if not os.path.exists(os.path.join(DEV, "engineer.py")):
                if not getattr(self, "_no_engineer", False):
                    self._no_engineer = True
                    self.log("инженера нет (dev/engineer.py — только в репозитории разработчиков): служба без него")
                return
            if DEV not in sys.path:
                sys.path.append(DEV)
            import engineer
            self.engineer = engineer.Engineer(self.data)
        self.engineer.tick()

    def beat(self):
        rec = {"pid": os.getpid(), "ts": round(time.time(), 1), "started": round(self.started, 1),
               "parts": {"brains": self.brains is not None, "life": self.life is not None,
                         "overseer": self.overseer is not None, "engineer": self.engineer is not None,
                         "elder": bool(self.elder_on),
                         "engineerBusy": bool(self.engineer and self.engineer.busy()),
                         "overseerBusy": bool(self.overseer and self.overseer.busy()),
                         "serverUp": server_up(self.data), "asleep": self.asleep},
               "heads": self.heads, "errors": self.errors}
        jsonio.write(self.p["beat"], rec)

    def check_handles(self):
        """The residents' handles (ниточки) at start: an area that did not load drops all its handles from every bot
        without a word (10.11 осмотр команд №3) — say it in the service's log, where the admin looks."""
        try:
            import handles
            handles.load()
            for m, why in handles.ERRORS.items():
                self.log("ниточки: не загрузилась область %s — %s" % (m, why[:200]))
                self.errors["handles"] = "%s: %s" % (m, why[:200])
        except Exception as ex:      # noqa: BLE001
            self.log("ниточки: не загрузились — %s" % ex)
            self.errors["handles"] = str(ex)

    def move_first_bot_files(self):
        """Bot 1's files of old at the data folder's root -> claudebots/1/, as every bot's (28.11, ctl.move_first_bot_files).
        Only with the server off: a running server moves them itself at its start (Manager.cs MoveFirstBotFiles), and one
        of an older mod still writes them at the root."""
        if server_up(self.data):
            return
        try:
            for old, new in ctl.move_first_bot_files(self.data):
                self.log("бот 1: %s → %s" % (old, new))
        except Exception as ex:      # noqa: BLE001 — never stops the service
            self.log("бот 1: файлы не перенесены — %s" % ex)

    def move_roles(self):
        """Old boards: the residents' roles -> words of their calling, the role «elder» -> the office (28.11, no roles;
        village.migrate_roles). Written once; the board reads them so anyway."""
        try:
            import village
            n = village.migrate_roles(self.data)
            if n:
                self.log("ролей больше нет: %d жителей — роль стала словами «кем себя считает»" % n)
        except Exception as ex:      # noqa: BLE001 — never stops the service
            self.log("роли не перенесены — %s" % ex)

    def run(self):
        other = running(self.data)
        if other and int(other.get("pid") or 0) != os.getpid():
            print("служба уже работает (pid %s)" % other.get("pid"))
            return 1
        self._held = claim(self.p["lock"])
        if self._held is None:
            print("служба уже запускается или работает (claudebots/service.lock занят)")
            return 1
        try:
            os.remove(self.p["stop"])
        except OSError:
            pass
        self.log("служба запущена, pid %d" % os.getpid())
        self.move_first_bot_files()
        self.move_roles()
        self.check_handles()
        while not os.path.exists(self.p["stop"]):
            now = time.time()
            try:
                self.sleep_check(now)
            except Exception:      # noqa: BLE001 — never stops the service
                self.log("сон без сервера: %s" % traceback.format_exc()[-800:])
            try:
                self.keep_brains()
            except Exception as ex:      # noqa: BLE001
                self.errors["brains"] = str(ex)
            try:
                self.watch_brains(now)
            except Exception:      # noqa: BLE001 — the watchdog must never stop the service
                self.log("сторож голов: %s" % traceback.format_exc()[-800:])
            if now >= self.next["life"]:
                self.next["life"] = now + 600               # until the step itself sets the next one
                self._part("life", self.life_step)
            # A lab (claudebots/lab-only, operations/soul-lab): only the residents and Life — no overseer, and never the
            # engineer, whose deploys go to the live server (20.10: the soul's social lab beside the live «Наш»).
            lab = os.path.exists(os.path.join(self.data, "claudebots", "lab-only"))
            # What the admin panel ran in its own loop until 28.11 (stage Д1: the panel only shows). Mechanical orders and the
            # rebuilds' results look at files, asleep too; the spawn points need the server (the step itself looks).
            if now >= self.next["mechanical"]:
                self.next["mechanical"] = now + MECHANICAL_EVERY
                self._part("mechanical", self.mechanical_step)
            if now >= self.next["rebuilds"]:
                self.next["rebuilds"] = now + REBUILDS_EVERY
                self._part("rebuilds", self.rebuilds_step)
            if now >= self.next["spawns"] and not self.asleep:
                self.next["spawns"] = now + SPAWNS_EVERY
                self._part("spawns", self.spawns_step)
            if now >= self.next["overseer"] and not lab and not self.asleep:
                self.next["overseer"] = now + OVERSEER_EVERY
                self._part("overseer", self.overseer_step)
            if now >= self.next["architect"] and not self.asleep:
                self.next["architect"] = now + ARCHITECT_EVERY
                self._part("architect", self.architect_step)
            if now >= self.next["elder"] and not self.asleep:      # (a lab keeps it: the elder plans, it deploys nothing)
                self.next["elder"] = now + ELDER_EVERY
                self._part("elder", self.elder_step)
            # The admin's chat with the elder (22.11.2026: окно разговора со старостой): every beat, its own part, asleep
            # too — the admin may talk to the elder while the game server is off.
            self._part("elderchat", self.elderchat_step)
            if now >= self.next["engineer"] and not lab:
                self.next["engineer"] = now + ENGINEER_EVERY
                self._part("engineer", self.engineer_step)
            try:
                self.elder_spawns()
            except Exception:      # noqa: BLE001
                self.log("точки старост: %s" % traceback.format_exc()[-600:])
            try:
                self.permadeath_sweep()
            except Exception:      # noqa: BLE001 — never stops the service
                self.log("пермасмерть: %s" % traceback.format_exc()[-600:])
            try:
                self.beat()
            except OSError:
                pass
            if os.path.exists(self.p["reload"]) and not (self.engineer and self.engineer.busy()):
                self.reload()
            self.nap(BEAT)
        self.log("служба остановлена по запросу")
        if self.brains is not None:
            killed = self.brains.stop()     # (their claude calls with them: a reload left them going, unread)
            if killed:
                self.log("остановлено вызовов claude: %d" % killed)
        try:
            os.remove(self.p["stop"])
            os.remove(self.p["beat"])
        except OSError:
            pass
        return 0


    def reload(self):
        """A restart asked for (service-reload): by a detached `restart` of its own, which stops this one and starts anew."""
        try:
            os.remove(self.p["reload"])
        except OSError:
            return
        self.log("перезапуск по запросу (reload)")
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008     # DETACHED_PROCESS
        subprocess.Popen([sys.executable, os.path.join(HERE, "service.py"), "--data", self.data, "restart"], cwd=HERE,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)


def start(data):
    if running(data):
        return "уже работает"
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008     # DETACHED_PROCESS
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("python.exe") and os.path.exists(exe[:-10] + "pythonw.exe"):
        exe = exe[:-10] + "pythonw.exe"
    subprocess.Popen([exe, os.path.join(HERE, "service.py"), "--data", data, "run"], cwd=HERE,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    for _ in range(40):
        time.sleep(0.5)
        if running(data):
            return "запущена"
    return "не ответила за 20 с — см. claudebots/service.log"


def stop(data, wait=30):
    b = running(data)
    if not b:
        return "не работает"
    with open(paths(data)["stop"], "w", encoding="utf-8") as f:
        f.write(str(time.time()))
    for _ in range(wait * 2):
        time.sleep(0.5)
        if not alive(b.get("pid")):
            return "остановлена"
    return "не остановилась за %d с" % wait


def main(argv):
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    cmd = argv[0] if argv else "status"
    if cmd == "run":
        return Service(data).run()
    if cmd == "start":
        print(start(data))
    elif cmd == "stop":
        print(stop(data))
    elif cmd == "restart":
        print(stop(data))
        print(start(data))
    elif cmd == "reload":
        b = running(data)
        if not b:
            print(start(data))
        else:
            with open(paths(data)["reload"], "w", encoding="utf-8") as f:
                f.write(str(time.time()))
            busy = (b.get("parts") or {}).get("engineerBusy")
            print("перезапустится, когда инженер закончит прогон" if busy else "перезапустится в ближайшие 5 с")
    elif cmd == "status":
        print(json.dumps(running(data) or {"running": False}, ensure_ascii=False, indent=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
