"""«Деревня живёт» (12.10, LIFE.md): каждое место — деревня или база игрока — живёт само из уголка админа, без сессии
Claude. У каждого места свой выключатель («НПС → Деревня»).

Что велено — claudebots/life.json в папке данных сервера:
    {"version": 3,
     "places": {"1": {"on": true}, "base": {"on": null}},
     "bots": {"3": {"on": true, "model": "haiku", "wander": true, "routine": true}, ...}}
places[место].on — деревня (её номер) или база игрока ("base"): true — живёт, false — выключена, null (или нет записи) —
ручной режим: Life её жителей не трогает. Чьё место — по доске (village.json → members[N].village; нет деревни — база).
bots[N].on — бот участвует (так у всех, кого админ не исключил кнопкой «Не участвует»).

Выключатель (12.10: «включать или выключать всех, кто входит именно в состав деревни… выключаю — все её
неписи прямо сейчас уходят из мира, как будто я убрал их сам; включение — спавнить всех повторно в районе центра
деревни»). Щелчок — и следующий шаг панели (сразу) делает всё для всех жителей места разом, бок о бок:
  включить: кто не в мире — появляется у центра деревни (на кольце в 4–10 блоках от центра, мимо рамок построек, складов
      и костра; житель базы — на своём последнем месте, иначе у дома), потом агент (brain=agent, модель, прогулки),
      распорядок как велено; у бота без распорядка — nightFree=true (такой бот не держит ускорение ночи);
  выключить: тело сразу уходит из мира (вещи при нём), как кнопкой ⏏ в карточке, — у всех жителей места разом, участников
      и исключённых; затем агент гаснет (brain=none wander=false) и распорядок выключается. Дальше Life их не трогает,
      пока место снова не включат.
Щелчок в панели, а шаги делает служба (service.py) — у них разные Life: просьба «разом» идёт через claudebots/life-rush.json
{место: когда}, служба забирает его за доли секунды (19.10: пометка жила только в памяти панели, служба её затирала и
шла по шагу в 15 с — агенты, распорядки, тела последними, через 2–4 минуты).
Пока место живёт, панель раз в 30 с (пока есть что делать — раз в 10 с) делает по одному шагу: возвращает выпавших из
мира (сервер перезапущен, а тело не нашлось — у центра деревни), доделывает не вышедшее (повтор через 1, 5, 15, 30 мин;
«место не загружено» — сразу, это мод его грузит). Ручное не оспаривает: у жителя, которого после включения убрали из
мира или выключили ему агента или распорядок (кнопкой панели или командой), — «оставлен вручную»: Life его не трогает
до следующего включения места.
Тело не ставится, пока оно может быть в мире само: сервер только что запущен (тело грузится) или бот умер (через 10 с
встанет у точки возрождения).
life.json старше версии 3 переводится при чтении: прежний общий выключатель («on») становится выключателем каждого места
с жителями, «участвует: нет» снимается (так раньше уводили бота из-под общего выключателя), despawnOnPause уходит.
Приказы — подпроцессы ctl.py с CLAUDEBOT_DATA этой папки (id на «p», как у панели). Своя память (что сделано, что не
вышло и когда повторить, кто оставлен вручную, журнал) — claudebots/life-state.json.

    python claudebot/life.py [--data PATH] [status]                    что велено и что есть
    python claudebot/life.py [--data PATH] on|off|manual [1|base]       место живёт / выключено / ручной режим (без места — все)
    python claudebot/life.py [--data PATH] bot 3 on=false               бот не участвует (ещё model=sonnet wander=false routine=false)
    python claudebot/life.py [--data PATH] tick                         один шаг сейчас (панель делает это сама)
    python claudebot/life.py [--data PATH] spots 1                      где появятся жители деревни 1
    python claudebot/life.py [--data PATH] costs                        расход агентов за час и сутки

costs(data) — расход агентов по claudebots/N/brain/log.jsonl (для /api/costs панели и строки «Расход агентов»).
"""
import json
import jsonio
import math
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
CTL = os.path.join(HERE, "ctl.py")

MODELS = ("haiku", "sonnet", "opus")
VERSION = 3             # life.json: 3 — a switch of its own for each place (a village, the base)
BASE = "base"           # the player's base in life.json's places
FRESH = 30              # a state file older than this: the mod is not writing it
SETTLE = 120            # the server just started: a body may still be loading this long, no new one is put over it
DEAD_WAIT = 300         # a bot that died comes back by itself in 10 s; no new body over it for this long
SPAWN_GAP = 60          # after a spawn order, no other for this long (its body may be appearing)
CREATE_WAIT = 45        # a bot just created, never in the world yet: the panel writes its place on the board right after
                        # the mod's answer, and the admin may click where it appears — no body for it this long
BACKOFF = (60, 300, 900, 1800)  # a step that did not go: again after these, by the failures in a row
NOT_LOADED_TRIES = 8    # «the place is not loaded» is the mod loading it: tried again at once this many times
RINGS = (5, 6, 7, 4, 8, 9, 10)  # blocks from a village's centre where its residents appear when it comes on
SPOT_GAP = 3            # residents appear at least this far from each other
RUSH_TIMEOUT = 150      # a switch's steps for all the place's residents at once: the tick waits for them no longer
RUSH_FILE = "life-rush.json"    # {place: when} — a switch pressed in one process (the panel) for the Life that ticks
OFF_ORDER = ("despawn", "set", "routine")   # an off place: the bodies leave first (at once), then agents, then routines
LOG_KEEP = 40
try:
    from agent_cost import WINDOW_USD, WEEK_USD, kind_of     # the plan's yardsticks (measured 11.10)
except Exception:      # noqa: BLE001
    WINDOW_USD, WEEK_USD, kind_of = 200.0, 1300.0, None
RESULT_RE = re.compile(r"\[(\w+) (\S+) (ok|done|failed|rejected|stopped)\][ \t]?(.*)$", re.M)


class LifeError(ValueError):
    """A wrong value for Life.set (the text is for the admin)."""


def _read(path):
    return jsonio.read(path, None, retries=4, pause=0.05)       # the file may be being replaced right now


def _write(path, obj):
    jsonio.write(path, obj, indent=1, retries=10)       # a reader has it open just now (Windows): os.replace is retried


def _bool(v, what):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on", "да", "вкл"):
        return True
    if s in ("0", "false", "no", "off", "нет", "выкл"):
        return False
    raise LifeError("«%s»: нужно да или нет, а не «%s»" % (what, v))


def _g(e, he, she):
    return she if (e or {}).get("female") else he


def place_key(v):
    """A place's key in life.json: a village's id as a string, "base" for the player's base (None, "", "база" too)."""
    if v is None or str(v).strip().lower() in ("", "base", "none", "null", "база"):
        return BASE
    s = str(v).strip()
    if s.isdigit():
        return str(int(s))
    raise LifeError("Нет такого места: «%s» (номер деревни или base)" % v)


def bots_of(data):
    d = _read(os.path.join(str(data), "claudebots", "bots.json"))
    return [b for b in (d or {}).get("bots") or [] if isinstance(b, dict) and "id" in b]


def result_of(code, out, kind):
    """(state, message) of an order run through ctl.py: its result line «[do id state] msg»."""
    if kind == "routine":
        last = out.strip().splitlines()[-1] if out.strip() else ""
        return ("ok" if code == 0 else "failed"), last
    m = None
    for m in RESULT_RE.finditer(out or ""):
        pass
    if m:
        return m.group(3), m.group(4).strip()
    if "no result after" in (out or ""):
        return "timeout", "мод не ответил"
    return "failed", (out.strip().splitlines()[-1] if (out or "").strip() else "нет ответа")


class Life:
    """Each place as the admin wants it (life.json) and the steps that bring the world to it: a switch's steps for all
    the place's residents at once, after that one order a tick."""

    def __init__(self, data, run=None, clock=time.time):
        self.data = str(data)
        self.run = run or self._run_ctl          # (args) -> (returncode, output); tests give their own
        self.clock = clock
        self.lock = threading.RLock()           # life.json and the memory (short); never held over an order
        self.tick_lock = threading.Lock()       # one tick at a time
        self._err = (None, 0)                   # the last error of a tick and when it was logged
        self.up_since = None                    # when the tick first saw the server running (None: down)
        self.up = None                          # the server as the last tick saw it
        self.pending = False                    # the last tick found work to do (the panel then comes sooner)
        self._nf = (-1e9, None, None)           # (looked at, does the mod know nightFree, its sources' stamp)
        self._spot_cache = {}                   # place -> (when, the points by its centre): a status asks for every bot
        self.rush_pause = 2.0                   # a switch's step the mod answered «loading the place»: again after this
        self._mem_stamp = None                  # life-state.json as this Life last read or wrote it
        self.mem = self._load_mem()

    # ---- files ----

    def _path(self, *parts):
        return os.path.join(self.data, "claudebots", *parts)

    def _stamp(self, path):
        try:
            st = os.stat(path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def _load_mem(self):
        path = self._path("life-state.json")
        self._mem_stamp = self._stamp(path)
        mem = _read(path) or {}
        if not isinstance(mem, dict):
            mem = {}
        for k, v in (("wants", {}), ("restDone", {}), ("fails", {}), ("spawnAt", {}), ("nightFree", {}), ("log", []),
                     ("hand", {}), ("settled", {}), ("rush", {}), ("goneAt", {})):
            if not isinstance(mem.get(k), type(v)):
                mem[k] = v
        return mem

    def _mem_fresh(self, ticking=False):
        """The memory as the other process last wrote it: the panel's Life only shows and switches while the service's
        ticks (19.10: the panel showed its own log from its start; a «left by hand» it wrote was lost). Not while a tick of
        this Life runs (it is the writer then), except the tick itself at its start."""
        if self.tick_lock.locked() and not ticking:
            return
        with self.lock:
            if self._stamp(self._path("life-state.json")) != self._mem_stamp:
                self.mem = self._load_mem()

    def _save_mem(self):
        try:
            with self.lock:
                path = self._path("life-state.json")
                _write(path, self.mem)
                self._mem_stamp = self._stamp(path)
        except (OSError, RuntimeError, ValueError):
            pass

    def _ask_rush(self, asks):
        """A switch pressed: its places for whichever Life ticks (this one or the service's), claudebots/life-rush.json."""
        if not asks:
            return
        path = self._path(RUSH_FILE)
        raw = _read(path)
        raw = raw if isinstance(raw, dict) else {}
        raw.update(asks)
        _write(path, raw)

    def _take_rush(self):
        """The switches pressed since the last tick, from claudebots/life-rush.json (taken away: each one is done once)."""
        path = self._path(RUSH_FILE)
        taken = path + ".taken"
        try:
            os.replace(path, taken)
        except OSError:
            return {}
        raw = _read(taken)
        try:
            os.remove(taken)
        except OSError:
            pass
        return {str(k): v for k, v in raw.items()} if isinstance(raw, dict) else {}

    def _bots(self):
        return bots_of(self.data)

    def _board(self):
        """The village board (village.json): who lives where; an empty one if it cannot be read."""
        try:
            import village
            b = village.load(self.data)
            return b if isinstance(b, dict) else {"members": {}, "villages": []}
        except Exception:      # noqa: BLE001
            return {"members": {}, "villages": []}

    @staticmethod
    def _village(board, key):
        return next((v for v in (board or {}).get("villages") or [] if str(v.get("id")) == str(key)), None)

    def _place_of(self, board, bid):
        """The bot's place: its village's id as a string, or "base" (no village, or its village is gone)."""
        m = ((board or {}).get("members") or {}).get(str(bid)) or {}
        vid = m.get("village")
        return str(vid) if vid is not None and self._village(board, vid) else BASE

    def place_name(self, key, board=None):
        if key == BASE:
            return "база игрока"
        v = self._village(board if board is not None else self._board(), key)
        return (v or {}).get("name") or "деревня %s" % key

    def _bot_default(self, bid):
        """A bot that takes part: on Haiku, strolling, with its routine — every bot alike. (Bot 1's routine once followed its
        own file, the old courier's on «Наш»; on a fresh server that file was the one Life itself had switched off while the
        bot was out of the life — 24.11 «Тест-100» e14: Будимир, bot 1, stood half a night with his goal «топор» and the
        flint and sticks in the bag, his routine off. A bot whose routine is to stay off says so in life.json: routine=false.)"""
        return {"on": True, "model": "haiku", "wander": True, "routine": True}

    def defaults(self, bots=None):
        """A new life.json: every place by hand (no switch yet), every bot takes part, on Haiku, strolling, routine."""
        bots = self._bots() if bots is None else bots
        return {"version": VERSION, "places": {}, "bots": {str(e["id"]): self._bot_default(e["id"]) for e in bots}}

    def _migrate(self, raw):
        """An older life.json: up to 2 one switch for every bot (and before 2 «despawnOnPause»). 12.10 each place has its
        own: the old one goes to every place that has residents now; «on: false» of a bot was how it was kept from under
        that one switch (or how a change by hand ended it) — every bot takes part again."""
        raw.pop("despawnOnPause", None)
        for rec in (raw.get("bots") or {}).values():
            if isinstance(rec, dict) and rec.get("on") is False:
                rec["on"] = True
        if not isinstance(raw.get("places"), dict):
            on = raw.get("on")
            on = on if on in (True, False) else None
            board = self._board()
            keys = {self._place_of(board, e["id"]) for e in self._bots()}
            raw["places"] = {k: {"on": on} for k in sorted(keys)}
        raw.pop("on", None)
        raw["version"] = VERSION

    def _raw(self):
        """life.json as it is, brought to VERSION first (and written back so): None while there is no file."""
        raw = _read(self._path("life.json"))
        if not isinstance(raw, dict):
            return None
        if int(raw.get("version") or 1) < VERSION:
            with self.lock:
                raw = _read(self._path("life.json"))
                if isinstance(raw, dict) and int(raw.get("version") or 1) < VERSION:
                    self._migrate(raw)
                    try:
                        _write(self._path("life.json"), raw)
                    except OSError:
                        pass
        return raw if isinstance(raw, dict) else None

    def config(self, board=None):
        """life.json filled in: {"places": {key: True|False|None}, "bots": {id: {on, model, wander, routine, place}}, "on"}
        — every place that has residents is there (None: by hand); a bot it does not name takes part; "on" for the old
        callers: True — some place lives, False — some is off and none lives, None — all by hand. None while there is no
        file."""
        raw = self._raw()
        if raw is None:
            return None
        board = board if board is not None else self._board()
        places = {}
        for k, rec in (raw.get("places") if isinstance(raw.get("places"), dict) else {}).items():
            on = rec.get("on") if isinstance(rec, dict) else rec
            try:
                places[place_key(k)] = on if on in (True, False) else None
            except LifeError:
                pass
        cfg = {"places": places, "bots": {}}
        listed = raw.get("bots") if isinstance(raw.get("bots"), dict) else {}
        for bid in [str(e["id"]) for e in self._bots()] + list(listed):
            if bid in cfg["bots"]:
                continue
            rec = listed.get(bid)
            d = self._bot_default(bid)
            if isinstance(rec, dict):
                for k in ("on", "wander", "routine"):
                    if isinstance(rec.get(k), bool):
                        d[k] = rec[k]
                if rec.get("model") in MODELS:
                    d["model"] = rec["model"]
            d["place"] = self._place_of(board, bid)
            places.setdefault(d["place"], None)
            cfg["bots"][str(bid)] = d
        vals = list(places.values())
        cfg["on"] = True if any(v is True for v in vals) else False if any(v is False for v in vals) else None
        return cfg

    def _ensure_flags(self):
        """The agents and the characters on (claudebots/brains-on, minds-on); the panel starts the agents itself."""
        for name in ("brains-on", "minds-on"):
            path = self._path(name)
            if not os.path.exists(path):
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write("on")
                except OSError:
                    pass

    # ---- what the admin wants ----

    def set(self, on=None, bot=None, place=None, **fields):
        """Writes life.json. Without bot: on True (the place lives), False (off: its residents' agents and routines off,
        their bodies out of the world), "manual" (Life keeps off it) for place — a village's id or "base", None for every
        place that has residents; the next tick does the switch for all its residents at once. With bot: whether it takes
        part («on: true» also ends «left by hand»), and its model, wander, routine. Returns a line for the admin; a wrong
        value raises LifeError."""
        self._raw()                                 # an old file is brought to VERSION first
        self._mem_fresh()
        board = self._board()
        keys, e, asks = [], None, {}
        with self.lock:
            raw = _read(self._path("life.json"))
            if not isinstance(raw, dict):
                raw = self.defaults()
            for k in ("bots", "places"):
                if not isinstance(raw.get(k), dict):
                    raw[k] = {}
            raw.pop("on", None)
            raw["version"] = VERSION
            bots = {str(x["id"]): x for x in self._bots()}
            if bot is None:
                if fields:
                    raise LifeError("Нет такой настройки места: %s (выключенное место уводит всех своих жителей из мира всегда)"
                                    % ", ".join(fields))
                if on is not None:
                    val = None if on == "manual" else _bool(on, "деревня живёт")
                    if place is None or str(place).strip().lower() in ("all", "все", "*"):
                        keys = sorted({self._place_of(board, b) for b in bots} | set(raw["places"]))
                    else:
                        k = place_key(place)
                        if k != BASE and not self._village(board, k):
                            raise LifeError("Нет деревни %s" % place)
                        keys = [k]
                    now = round(self.clock(), 1)
                    for k in keys:
                        raw["places"][k] = {"on": val}
                        if val is not None:
                            self.mem["rush"][k] = now           # the next tick: the switch for all its residents at once
                        else:
                            self.mem["rush"].pop(k, None)
                    if val is not None:
                        asks = {k: now for k in keys}           # for the service's Life (it ticks, not the panel's)
            else:
                key = str(bot).strip()
                if not key.isdigit():
                    key = next((k for k, x in bots.items() if str(x.get("name") or "").lower() == key.lower()), key)
                if key not in bots and key not in raw["bots"]:
                    raise LifeError("Нет бота %s" % bot)
                e = bots.get(key) or {"id": key, "name": "бот " + key}
                rec = raw["bots"].setdefault(key, self._bot_default(key))
                if on is not None:
                    rec["on"] = _bool(on, "участвует")
                    if rec["on"]:                       # back into its place's life: whatever was done by hand ends
                        self.mem["hand"].pop(key, None)
                        self.mem["settled"].pop(key, None)
                for k, v in fields.items():
                    if k == "model":
                        v = str(v or "").strip().lower()
                        if v not in MODELS:
                            raise LifeError("Модель агента — haiku или sonnet, а не «%s»" % v)
                        rec["model"] = v
                    elif k in ("wander", "routine"):
                        rec[k] = _bool(v, {"wander": "прогулки", "routine": "распорядок"}[k])
                    else:
                        raise LifeError("Нет такой настройки бота: %s" % k)
            raw["changed"] = round(self.clock())
            _write(self._path("life.json"), raw)
            if any((raw["places"].get(k) or {}).get("on") is True for k in keys):
                self._ensure_flags()
            self.pending = True
            self._save_mem()
            self._ask_rush(asks)                    # last: the tick that takes it reads life.json as written above
        cfg = self.config(board)
        if bot is None:
            if on is None:
                return "Сохранено"
            return "; ".join(self._switch_text(cfg, k, board) for k in keys) or "Мест с жителями нет"
        rec = cfg["bots"][str(e["id"])]
        name = e.get("name") or "Бот"
        where = self.place_name(rec["place"], board)
        if on is not None and not rec["on"]:
            return "«%s» не участвует: при включении места («%s») Life %s не трогает (при выключении уходит из мира со всеми)" % (
                name, where, _g(e, "его", "её"))
        bits = ["агент %s" % rec["model"].capitalize(), "прогулки " + ("вкл" if rec["wander"] else "выкл"),
                "распорядок " + ("вкл" if rec["routine"] else "выкл")]
        return "«%s» %s (%s): %s" % (name, "участвует" if rec["on"] else "не участвует", where, ", ".join(bits))

    def _switch_text(self, cfg, key, board):
        name = self.place_name(key, board)
        who = [e.get("name") or "бот" for e in self._bots() if self._place_of(board, e["id"]) == key]
        val = cfg["places"].get(key)
        if val is None:
            return "«%s»: ручной режим — Life её жителей не трогает" % name
        if val:
            part = [e.get("name") or "бот" for e in self._bots()
                    if self._place_of(board, e["id"]) == key and cfg["bots"][str(e["id"])]["on"]]
            return "«%s» живёт: %s %s, агенты и распорядок включаются" % (
                name, ", ".join(part) or "жителей нет", "выходят в мир у центра" if key != BASE else "выходят в мир")
        return "«%s» выключена: %s уходят из мира (вещи при них), агенты и распорядок гаснут" % (
            name, ", ".join(who) or "никто")

    def mark_hand(self, bot, why):
        """Someone changed a resident by hand while its place lives (the panel tells at once, a tick sees it later): Life
        leaves it so until its place is switched on again."""
        bid = str(bot)
        with self.lock:
            self.mem["hand"][bid] = {"why": why, "t": round(self.clock(), 1)}
            self.mem["settled"].pop(bid, None)
            self._save_mem()
        e = next((x for x in self._bots() if str(x["id"]) == bid), {"id": bid, "name": "бот " + bid})
        self._log(e, "%s: %s — до следующего включения места Life %s не трогает" % (e.get("name") or "бот", why,
                                                                                    _g(e, "его", "её")), None)

    # ---- what is ----

    def _state(self, e):
        rel = e.get("state") or "claudebots/%s/state.json" % e["id"]
        return _read(os.path.join(self.data, *rel.split("/")))

    def _routine_on(self, bid):
        rt = _read(self._path(str(bid), "brain", "routine.json"))
        return not isinstance(rt, dict) or rt.get("on", True) is not False

    def _events_tail(self, e, size=65536, kinds=("bot",)):
        rel = e.get("events") or "claudebots/%s/events.jsonl" % e["id"]
        out = []
        try:
            with open(os.path.join(self.data, *rel.split("/")), "rb") as f:
                f.seek(0, 2)
                end = f.tell()
                f.seek(max(0, end - size))
                lines = f.read().decode("utf-8", "replace").splitlines()[1 if end > size else 0:]
        except OSError:
            return out
        marks = ['"%s"' % k for k in kinds]
        for line in lines:
            if not any(m in line for m in marks):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") in kinds:
                out.append(ev)
        return out

    def _removed_since(self, e, t):
        """Whether the bot was taken out of the world (a despawn order that went) after t."""
        for ev in self._events_tail(e, kinds=("task",)):
            if ev.get("do") == "despawn" and ev.get("state") == "ok" and float(ev.get("t") or 0) > t \
                    and str(ev.get("msg") or "").startswith("removed"):
                return True
        return False

    def _body_wait(self, e, now):
        """Why a bot not seen in the world must not get a new body now (it may come in by itself); None: it may."""
        bid = str(e["id"])
        if now - float(self.mem["spawnAt"].get(bid) or 0) < SPAWN_GAP:
            return "только что поставлен — ждёт, пока появится"
        started = into = died = back = created = gone = 0.0
        for ev in self._events_tail(e):
            msg, t = str(ev.get("msg") or ""), float(ev.get("t") or 0)
            if ev.get("do") == "despawn" and ev.get("state") in ("ok", "done"):
                gone = t                        # taken out of the world (its place switched off, ⏏): no body comes back
            elif msg.startswith("server started"):
                started = t
            elif msg.startswith("bot ") and " created" in msg:
                created = t
            elif msg.startswith("bot is in the world"):
                into = t
            elif msg.startswith("the bot died"):
                died = t
            elif msg.startswith("the bot came back to life"):
                back = t
        # 17.10 Богумила, made for Смоляной Бор, was put at the base 1.4 s after her creation: Life took her for a base
        # neighbour before the panel had joined her to the village.
        if created and into < created and now - created < CREATE_WAIT:
            return "только что %s — ждёт, где %s жить" % (_g(e, "создан", "создана"), _g(e, "ему", "ей"))
        if died > back and now - died < DEAD_WAIT:
            return "%s — встанет у точки возрождения сам" % _g(e, "умер", "умерла")
        # Life's own note of the take-out too: the mod begins a bot's events anew with each server start, so the despawn
        # of last night is not in them (15.11 «Проба»: the bodies waited the 2 minutes again, then came one by one)
        gone = max(gone, float(self.mem.get("goneAt", {}).get(bid) or 0))
        start = started or (self.up_since or 0)
        # Taken out of the world before this start (14.11 «Проба»: валундрагм was switched off for the night, then on
        # with the server — Life waited the 2 minutes for bodies that could not come, the player placed them by hand).
        out_before = gone > into and (not start or gone < start)
        if start and into < start and now - start < SETTLE and not out_before:
            return "сервер только что запущен — тело может ещё загружаться"
        return None

    def _rest_off(self, bid):
        """The admin switched its rest off in the panel (mind.json frozen.rest, 13.10): it does not sleep, so it must not
        hold the night's hurry either."""
        import mind
        st = _read(os.path.join(self.data, "claudebots", str(bid), "brain", "mind.json")) or {}
        return mind.need_off(st, "rest")            # (off for everyone since 12.11: mind.NEEDS_OFF)

    def _knows_night_free(self, now):
        """Whether the server's mod knows nightFree (a field of the bots' list, 12.10): its sources in Mods; and their
        stamp, so a field the mod did not keep is asked for again only when the mod changes."""
        at, known, stamp = self._nf
        if now - at < 60:
            return known, stamp
        src = os.path.join(self.data, "Mods", "claudebot", "src")
        known, stamp = None, None
        try:
            files = sorted(os.path.join(src, f) for f in os.listdir(src) if f.endswith(".cs"))
            stamp = round(max(os.path.getmtime(f) for f in files), 1) if files else None
            known = False
            for f in sorted(files, key=lambda p: not p.endswith("Manager.cs")):
                with open(f, encoding="utf-8", errors="replace") as fh:
                    if "nightFree" in fh.read():
                        known = True
                        break
        except (OSError, ValueError):
            pass
        self._nf = (now, known, stamp)
        return known, stamp

    # ---- where residents appear ----

    def spots(self, key, board=None):
        """Where a village's residents appear when it comes on: points on rings of 4–10 blocks round its centre, out of
        the buildings' frames (claudebots/buildings.json, and a block round them), off the stores (stores.json, a block
        round), 3 blocks or more from its campfire, SPOT_GAP or more from each other; the mod puts the bot on the ground
        of that column. [] for the base or a village with no centre."""
        hit = self._spot_cache.get(key)
        if hit and abs(self.clock() - hit[0]) < 5:
            return hit[1]
        board = board if board is not None else self._board()
        v = self._village(board, key) if key != BASE else None
        c = (v or {}).get("center")
        if not isinstance(c, (list, tuple)) or len(c) < 2:
            return []
        cx, cz = int(c[0]), int(c[-1])
        boxes = []
        for b in (_read(self._path("buildings.json")) or {}).get("boxes") or []:
            bx = b.get("box") if isinstance(b, dict) else None
            if isinstance(bx, list) and len(bx) == 6:
                boxes.append((min(bx[0], bx[3]) - 1, min(bx[2], bx[5]) - 1, max(bx[0], bx[3]) + 1, max(bx[2], bx[5]) + 1))
        stores = []
        for a in (_read(self._path("stores.json")) or {}).get("areas") or []:
            for s in (a.get("stores") or []) if isinstance(a, dict) else []:
                p = s.get("pos") if isinstance(s, dict) else None
                if isinstance(p, list) and len(p) == 3:
                    stores.append((int(p[0]), int(p[2])))
        fires = []
        done = v.get("done") or {}
        for f in (done.get("campfire"), (done.get("supper") or {}).get("fire") if isinstance(done.get("supper"), dict) else None):
            if isinstance(f, list) and len(f) >= 2:
                fires.append((int(f[0]), int(f[-1])))
        out = []
        for r in RINGS:
            for k in range(12):
                a = math.radians(k * 30 + (15 if r % 2 == 0 else 0))
                x, z = cx + int(round(r * math.cos(a))), cz + int(round(r * math.sin(a)))
                if any(b[0] <= x <= b[2] and b[1] <= z <= b[3] for b in boxes):
                    continue
                if any(abs(x - sx) <= 1 and abs(z - sz) <= 1 for sx, sz in stores):
                    continue
                if any((x - fx) ** 2 + (z - fz) ** 2 < 9 for fx, fz in fires):
                    continue
                if any((x - ox) ** 2 + (z - oz) ** 2 < SPOT_GAP ** 2 for ox, oz in out):
                    continue
                out.append((x, z))
        out = out or [(cx, cz)]
        self._spot_cache[key] = (self.clock(), out)
        return out

    def _spot(self, key, bid, board=None):
        """The bot's own point by its village's centre: by its place among the residents (ids in order)."""
        board = board if board is not None else self._board()
        sp = self.spots(key, board)
        if not sp:
            return None
        ids = sorted(int(e["id"]) for e in self._bots() if self._place_of(board, e["id"]) == key)
        i = ids.index(int(bid)) if int(bid) in ids else 0
        return sp[i % len(sp)]

    # ---- the steps ----

    def _failed_recently(self, key, now):
        f = self.mem["fails"].get(key)
        if not f or f.get("n", 0) <= 0:
            return None
        wait = BACKOFF[min(f["n"], len(BACKOFF)) - 1]
        left = float(f.get("at") or 0) + wait - now
        return left if left > 0 else None

    def _spawn_step(self, e, st, key=BASE, board=None):
        bid, name = str(e["id"]), e.get("name") or "бот"
        done = "%s %s в мир" % (name, _g(e, "вышел", "вышла"))
        if key != BASE:                         # a village's resident: by its centre (12.10)
            at = self._spot(key, bid, board)
            if at:
                return {"key": bid + ":spawn", "kind": "spawn",
                        "args": ["--bot", bid, "place", "x=%d" % at[0], "z=%d" % at[1], "--wait", "30"],
                        "text": "%s появляется у центра деревни" % name, "done": done}
        pos = st.get("lastPos") if isinstance(st, dict) else None
        if isinstance(pos, list) and len(pos) == 3:
            order = {"do": "spawn", "pos": [round(float(v), 2) for v in pos]}
            return {"key": bid + ":spawn", "kind": "spawn", "args": ["--bot", bid, "raw", json.dumps(order), "--wait", "20"],
                    "text": "%s выходит в мир на своё место" % name, "done": done}
        try:                                    # never in the world: by its home (village.py)
            import village
            at = village.spawn_for(board if board is not None else village.load(self.data), int(bid))
        except Exception:      # noqa: BLE001
            at = None
        if not at:
            return None
        return {"key": bid + ":spawn", "kind": "spawn",
                "args": ["--bot", bid, "place", "x=%d" % int(at[0]), "z=%d" % int(at[2]), "--wait", "30"],
                "text": "%s впервые выходит в мир — у дома" % name, "done": done}

    def _plan(self, cfg, e, up, now, board=None):
        """What one bot needs: (want, steps, wait). want — live (its place lives and it takes part), rest (its place is
        off: every resident, taking part or not), free (its place lives, the admin left it out; or it is being removed),
        hand (its place lives, but after the switch it was changed by hand — so until the next switch-on), manual (its
        place has no switch on or off); steps — [{key, kind, args, text}] in order; wait — why something it needs is not
        now (or None)."""
        bid = str(e["id"])
        if cfg is None:
            return "manual", [], None
        rec = cfg["bots"].get(bid) or dict(self._bot_default(bid), place=BASE)    # not named in life.json: it takes part
        on = cfg["places"].get(rec.get("place", BASE))
        if on is None:
            return "manual", [], None
        if e.get("removing") or (on and not rec["on"]):
            return "free", [], None
        if on and self.mem["hand"].get(bid):
            return "hand", [], None
        want = "live" if on else "rest"
        if want == "rest" and self.mem["restDone"].get(bid) and self.mem["wants"].get(bid) == "rest":
            return want, [], None           # off all through already: its own business now, until the next switch
        st = self._state(e) or {}
        fresh = now - float(st.get("ts") or 0) < FRESH
        in_world = fresh and bool(st.get("bot"))
        brain, model = e.get("brain") or "agent", e.get("model") or "haiku"
        wander = e.get("wander", True) is not False
        rt_on = self._routine_on(bid)
        name = e.get("name") or "бот"
        steps, wait = [], None
        if want == "live":
            if not in_world:
                if not up:
                    wait = "сервер выключен"
                elif not fresh:
                    wait = "мод не пишет состояние бота"
                else:
                    wait = self._body_wait(e, now)
                    if wait is None:
                        s = self._spawn_step(e, st, rec.get("place", BASE), board)
                        if s is None:
                            wait = "нет места, где %s был%s: поставьте %s кнопкой 🧍 на карте" % (
                                _g(e, "он", "она"), _g(e, "", "а"), _g(e, "его", "её"))
                        else:
                            steps.append(s)
            nf_want = not rec["routine"] or self._rest_off(bid)       # (бодрость выключена админом: не спит — ночь не держит)
            nf_need = bool(e.get("nightFree", False)) != nf_want
            if nf_need:
                known, stamp = self._knows_night_free(now)
                tried = self.mem["nightFree"].get(bid) or {}
                if known is False or (tried and tried.get("stamp") == stamp and tried.get("want") == nf_want):
                    nf_need = False             # the mod does not know it (yet): asked again when the mod changes
            if brain != "agent" or model != rec["model"] or wander != rec["wander"] or nf_need:
                args = ["set", "bot=%s" % bid, "brain=agent", "model=%s" % rec["model"],
                        "wander=%s" % str(rec["wander"]).lower()]
                if nf_need:
                    args.append("nightFree=%s" % str(nf_want).lower())
                bits = ["агент %s" % rec["model"].capitalize(), "прогулки " + ("вкл" if rec["wander"] else "выкл")]
                if nf_need and nf_want:
                    bits.append("ночь не держит")
                if up:
                    steps.append({"key": bid + ":set", "kind": "set", "args": args + ["--wait", "20"],
                                  "text": "%s: %s" % (name, ", ".join(bits)), "nightFree": nf_want if nf_need else None,
                                  "brainOff": brain != "agent"})
                else:
                    wait = wait or "сервер выключен"
            if rt_on != rec["routine"]:
                verb = "on" if rec["routine"] else "off"
                steps.append({"key": bid + ":routine", "kind": "routine", "args": ["--bot", bid, "routine", verb],
                              "text": "%s: распорядок %s" % (name, "включён" if rec["routine"] else "выключен")})
        else:
            if in_world:                    # every resident leaves the world first (one already out: nothing to do)
                steps.append({"key": bid + ":despawn", "kind": "despawn", "args": ["--bot", bid, "despawn", "--wait", "20"],
                              "text": "%s уходит из мира, вещи при %s" % (name, _g(e, "нём", "ней")),
                              "done": "%s %s из мира, вещи при %s" % (name, _g(e, "ушёл", "ушла"), _g(e, "нём", "ней"))})
            elif not fresh:
                wait = "сервер выключен" if not up else "мод не пишет состояние бота"
            if brain != "none" or wander:
                if up:
                    steps.append({"key": bid + ":set", "kind": "set",
                                  "args": ["set", "bot=%s" % bid, "brain=none", "wander=false", "--wait", "20"],
                                  "text": "%s: агент выключен, прогулки выкл" % name})
                else:
                    wait = wait or "сервер выключен"
            if rt_on:
                steps.append({"key": bid + ":routine", "kind": "routine", "args": ["--bot", bid, "routine", "off"],
                              "text": "%s: распорядок выключен" % name})
        return want, steps, wait

    def _steps(self, cfg, e, up, now, board=None):
        """The next step of one bot: (want, step, wait) — the first of its plan not waiting after a failure."""
        want, steps, wait = self._plan(cfg, e, up, now, board)
        for s in steps:
            left = self._failed_recently(s["key"], now)
            if left is None:
                return want, s, wait
            f = self.mem["fails"].get(s["key"]) or {}
            wait = wait or "повтор через %d мин: %s" % (max(1, round(left / 60)), f.get("msg") or "не вышло")
        return want, None, wait

    def _by_hand(self, e, steps):
        """A resident Life had settled, changed by hand since (a panel button, a command): what was done, or None. Model
        and strolls are only settings — Life puts them back; the agent, the routine and the body are the admin's."""
        bid = str(e["id"])
        kinds = {s["kind"] for s in steps}
        if any(s["kind"] == "set" and s.get("brainOff") for s in steps):
            return "агента выключили вручную"
        if "routine" in kinds:
            return "распорядок %s вручную" % ("выключили" if self._routine_on(bid) is False else "включили")
        if "spawn" in kinds and self._removed_since(e, float(self.mem["settled"].get(bid) or 0)):
            return "%s из мира вручную" % _g(e, "убран", "убрана")
        return None

    # ---- a tick ----

    def tick(self, server_running):
        """A switch just pressed: its steps for all the place's residents at once; otherwise one step toward life.json
        (at most one order). Never raises. Another tick still running: nothing."""
        if not self.tick_lock.acquire(blocking=False):
            return
        try:
            self._tick(bool(server_running))
        except Exception as ex:      # noqa: BLE001 — the panel's thread must go on
            text, at = self._err
            msg = "шаг «Деревня живёт» упал: %s: %s" % (type(ex).__name__, ex)
            if msg != text or self.clock() - at > 600:      # the same error again: in the log once in 10 min
                self._err = (msg, self.clock())
                self._log(None, msg, False)
        finally:
            self.tick_lock.release()

    def _tick(self, up):
        now = self.clock()
        self.up = up
        if not up:
            self.up_since = None
        elif self.up_since is None:
            self.up_since = now
        self._mem_fresh(ticking=True)
        asked = self._take_rush()
        board = self._board()
        cfg = self.config(board)
        changed = False
        on = cfg["on"] if cfg else None
        if self.mem.get("lastOn") != on:
            self.mem["lastOn"] = on
            changed = True
        with self.lock:
            for k, t in asked.items():
                self.mem["rush"][k] = t
            rush = [k for k in self.mem["rush"] if cfg and k in cfg["places"] and cfg["places"][k] is not None]
            for k in [k for k in self.mem["rush"] if k not in rush]:
                del self.mem["rush"][k]
                changed = True
        if rush:
            self._rush(cfg, rush, up, board)
            now = self.clock()
            changed = True
        todo, wants = [], {}
        for e in self._bots():
            bid = str(e["id"])
            want, steps, wait = self._plan(cfg, e, up, now, board)
            if want == "live" and self.mem["settled"].get(bid):
                why = self._by_hand(e, steps)
                if why:
                    self.mark_hand(bid, why)
                    want, steps, wait = "hand", [], None
            step = None
            for s in steps:
                left = self._failed_recently(s["key"], now)
                if left is None:
                    step = s
                    break
                wait = wait or "повтор"
            wants[bid] = want
            if want == "live" and not steps and wait is None and not self.mem["settled"].get(bid):
                self.mem["settled"][bid] = round(now, 1)        # as wanted: from now on a change is the admin's
                changed = True
            if want != "live" and bid in self.mem["settled"]:
                del self.mem["settled"][bid]
                changed = True
            if want == "rest" and self.mem["wants"].get(bid) != "rest":
                self.mem["restDone"][bid] = False       # a new switch-off: its steps once
                changed = True
            elif want == "rest" and not steps and wait is None and not self.mem["restDone"].get(bid):
                self.mem["restDone"][bid] = True        # off all through: left alone until the next switch
                changed = True
            if want != "rest" and bid in self.mem["restDone"]:
                del self.mem["restDone"][bid]
                changed = True
            if step is not None:
                todo.append((e, step))
        if wants != self.mem["wants"]:
            self.mem["wants"] = wants
            changed = True
        self.pending = bool(todo)
        if todo:
            # An off place: the bodies leave first (as ⏏ in a bot's card, 19.10), then the agents, then the
            # routines; a living one goes bot by bot (into the world, its brain, its routine).
            rank = {kind: i for i, kind in enumerate(OFF_ORDER)}
            todo.sort(key=lambda es: rank.get(es[1]["kind"], 0) if wants.get(str(es[0]["id"])) == "rest" else 0)
            e, step = todo[0]
            # The same step of several residents (bodies into the world after the server's start, bodies out): all of
            # them side by side, not one a step (15.11: «жители должны сразу спавниться и сразу деспавниться»)
            same = [(x, s) for x, s in todo if s["kind"] == step["kind"] and s["kind"] in ("spawn", "despawn")
                    and wants.get(str(x["id"])) == wants.get(str(e["id"]))]
            if len(same) > 1:
                threads = [threading.Thread(target=self._do, args=(x, s, now), daemon=True, name="life-batch")
                           for x, s in same]
                for t in threads:
                    t.start()
                until = time.time() + RUSH_TIMEOUT
                for t in threads:
                    t.join(max(0.0, until - time.time()))
            else:
                self._do(e, step, now)
            changed = True
        if changed:
            self._save_mem()

    def _rush(self, cfg, keys, up, board):
        """A switch just pressed for these places: every step of every resident at once, as the admin would by hand —
        the residents side by side, each one's steps in order (switched off: out of the world, agent, routine; on: into
        the world by the centre, agent, routine). A place switched on starts afresh: nothing «by hand», no failures."""
        now = self.clock()
        live, rest = [], []
        for e in self._bots():
            bid = str(e["id"])
            k = (cfg["bots"].get(bid) or {}).get("place", BASE)
            if k not in keys:
                continue
            with self.lock:
                if cfg["places"].get(k) is True:
                    for m in ("hand", "settled", "spawnAt"):
                        self.mem[m].pop(bid, None)
                    for s in ("spawn", "set", "routine", "despawn"):
                        self.mem["fails"].pop("%s:%s" % (bid, s), None)
                else:
                    self.mem["restDone"].pop(bid, None)
                    self.mem["wants"].pop(bid, None)
            want, steps, wait = self._plan(cfg, e, up, now, board)
            if steps:
                (live if want == "live" else rest).append((e, steps))

        def run(e, steps):
            for s in steps:
                for _ in range(NOT_LOADED_TRIES):
                    if self._do(e, s, self.clock()) != "loading":
                        break
                    time.sleep(self.rush_pause)

        def side_by_side(jobs, until):
            threads = [threading.Thread(target=run, args=j, daemon=True, name="life-rush") for j in jobs]
            for t in threads:
                t.start()
            for t in threads:
                t.join(max(0.0, until - time.time()))

        until = time.time() + RUSH_TIMEOUT
        # Off: the bodies leave first — all the residents side by side, as ⏏ in each one's card (19.10: «чтобы
        # оно мгновенно сворачивало ботов из мира»; before, they stood in the world for minutes while the agents and the
        # routines went off) — then the agents, then the routines. On: each resident into the world, its agent, its
        # routine; the residents side by side.
        for kind in OFF_ORDER:
            side_by_side([(e, [s for s in steps if s["kind"] == kind]) for e, steps in rest
                          if any(s["kind"] == kind for s in steps)], until)
        side_by_side(live, until)
        with self.lock:
            for k in keys:
                self.mem["rush"].pop(k, None)

    def _do(self, e, step, now):
        """Runs one step (an order through ctl.py) and keeps its outcome: "ok", "loading" (the mod is loading the place:
        again at once) or "failed"."""
        bid, kind = str(e["id"]), step["kind"]
        if kind == "spawn":
            with self.lock:
                self.mem["spawnAt"][bid] = now
        try:
            code, out = self.run(step["args"])
        except Exception as ex:      # noqa: BLE001
            code, out = 1, "не запустился ctl.py: %s" % ex
        state, msg = result_of(code, out or "", kind)
        ok = state in ("ok", "done")
        with self.lock:
            fails = self.mem["fails"]
            f = fails.get(step["key"]) or {"n": 0}
            if kind == "spawn" and not ok and "not loaded" in msg:
                f["loads"] = f.get("loads", 0) + 1
                self.mem["spawnAt"].pop(bid, None)          # the next try puts it there (the place is loading now)
                if f["loads"] < NOT_LOADED_TRIES:
                    fails[step["key"]] = f
                    loading = True
                else:
                    loading = False
            else:
                loading = False
            if not loading and kind == "set" and ok and step.get("nightFree") is not None:
                # The mod keeps nightFree only if it knows it (12.10): the list tells; not kept — not asked again until
                # the mod's sources change.
                entry = next((x for x in self._bots() if str(x.get("id")) == bid), {})
                if bool(entry.get("nightFree", False)) != step["nightFree"]:
                    self.mem["nightFree"][bid] = {"stamp": self._knows_night_free(now)[1], "want": step["nightFree"],
                                                  "at": round(now)}
                else:
                    self.mem["nightFree"].pop(bid, None)
            if not loading and ok and kind == "despawn":
                self.mem.setdefault("goneAt", {})[bid] = round(now, 1)
            elif not loading and ok and kind == "spawn":
                self.mem.setdefault("goneAt", {}).pop(bid, None)
            if not loading:
                if ok:
                    fails.pop(step["key"], None)
                else:
                    f["n"] = f.get("n", 0) + 1
                    f["at"] = round(now)
                    f["msg"] = msg[:200]
                    fails[step["key"]] = f
                    if kind == "spawn" and state != "timeout":
                        self.mem["spawnAt"].pop(bid, None)      # refused: no body is coming (unanswered: one may be)
        if loading:
            self._log(e, step["text"] + " — место загружается, поставлю следующим шагом", None)
            return "loading"
        if ok:
            self._log(e, step.get("done") or step["text"], True)
            return "ok"
        self._log(e, "%s — не вышло: %s" % (step["text"], msg[:160]), False)
        return "failed"

    def _log(self, e, text, ok):
        rec = {"t": round(self.clock(), 1), "bot": int(e["id"]) if e and str(e["id"]).isdigit() else None,
               "name": (e or {}).get("name"), "text": text, "ok": ok}
        with self.lock:
            self.mem["log"] = (self.mem["log"] + [rec])[-LOG_KEEP:]
            self.mem["last"] = rec
            self._save_mem()

    # ---- for the panel ----

    def status(self, server_running=None):
        """{"on", "managed", "places": {key: {on, name, kind, bots, inWorld, rush}}, "bots": {id: {name, place, inWorld,
        brain, model, routine, wander, want, hand, next, wait, fail}}, "last", "log", "serverUp", "pending", "flags"} —
        what is wanted, what is, what comes next. Reads files only (never waits for a tick's order). server_running: as
        the caller sees it (else the last tick's)."""
        self._mem_fresh()
        now = self.clock()
        board = self._board()
        cfg = self.config(board)
        base = cfg or dict(self.defaults(), places={})
        asked = _read(self._path(RUSH_FILE))
        rushing = set(self.mem["rush"]) | set(asked if isinstance(asked, dict) else ())
        up = bool(server_running) if server_running is not None else self.up
        out = {}
        for e in self._bots():
            bid = str(e["id"])
            rec = (cfg["bots"].get(bid) if cfg else None) or dict(self._bot_default(bid), place=self._place_of(board, bid))
            if "place" not in rec:
                rec = dict(rec, place=self._place_of(board, bid))
            st = self._state(e) or {}
            fresh = now - float(st.get("ts") or 0) < FRESH
            try:
                want, step, wait = self._steps(cfg, e, bool(up), now, board)
            except Exception as ex:      # noqa: BLE001
                want, step, wait = "free", None, "ошибка: %s" % ex
            fail = None
            for key in (bid + ":spawn", bid + ":set", bid + ":routine", bid + ":despawn"):
                f = self.mem["fails"].get(key)
                if f and f.get("n"):
                    fail = f.get("msg")
                    break
            out[bid] = {"name": e.get("name"), "female": bool(e.get("female")), "place": rec["place"],
                        "inWorld": fresh and bool(st.get("bot")),
                        "fresh": fresh, "brain": e.get("brain") or "agent", "model": e.get("model") or "haiku",
                        "wander": e.get("wander", True) is not False, "routine": self._routine_on(bid),
                        "nightFree": bool(e.get("nightFree", False)),
                        "want": {"state": want, "on": rec["on"], "model": rec["model"], "wander": rec["wander"],
                                 "routine": rec["routine"]},
                        "hand": (self.mem["hand"].get(bid) or {}).get("why"),
                        "next": step["text"] if step else None, "wait": wait, "fail": fail}
        places = {}
        keys = [BASE] + [str(v.get("id")) for v in board.get("villages") or [] if v.get("id") is not None]
        for k in list((cfg or base)["places"]) + [x["place"] for x in out.values()]:
            if k not in keys:
                keys.append(k)
        for k in keys:
            ids = [int(b) for b, x in out.items() if x["place"] == k]
            places[k] = {"on": (cfg or base)["places"].get(k), "name": self.place_name(k, board),
                         "kind": "base" if k == BASE else "village", "bots": ids,
                         "inWorld": sum(1 for b in ids if out[str(b)]["inWorld"]), "rush": k in rushing}
        return {"on": cfg["on"] if cfg else None, "managed": bool(cfg) and any(v is not None for v in cfg["places"].values()),
                "despawnOnPause": True, "places": places, "bots": out, "last": self.mem.get("last"),
                "log": list(self.mem["log"][-12:]), "serverUp": up, "pending": self.pending or bool(rushing),
                "flags": {"brains": os.path.exists(self._path("brains-on")), "minds": os.path.exists(self._path("minds-on"))},
                "nightFreeKnown": self._knows_night_free(now)[0]}

    def _run_ctl(self, args, timeout=90):
        env = dict(os.environ, CLAUDEBOT_DATA=self.data, CLAUDEBOT_ID_PREFIX="p", PYTHONIOENCODING="utf-8")
        for k in ("CLAUDEBOT_BOT", "CLAUDEBOT_IFIDLE", "CLAUDEBOT_PLAYER_TURN"):
            env.pop(k, None)
        try:
            r = subprocess.run([sys.executable, CTL] + [str(a) for a in args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
        except subprocess.TimeoutExpired:
            return 124, "ctl.py не ответил за %d с" % timeout
        except OSError as ex:
            return 1, "не запустился ctl.py: %s" % ex


# ---- what the agents cost ----

_TURNS = {}         # log path -> ((size, mtime), [(t, cost, ok, kind, limited)] of the last 25 hours)
_TURNS_LOCK = threading.Lock()


def _turns(path, now):
    try:
        st = os.stat(path)
    except OSError:
        return []
    stamp = (st.st_size, st.st_mtime)
    with _TURNS_LOCK:
        got = _TURNS.get(path)
    if got is not None and got[0] == stamp:
        return got[1]
    rows = []
    try:
        with open(path, "rb") as f:
            f.seek(max(0, st.st_size - 4000000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        try:
            t = float(r.get("t") or 0)
        except (TypeError, ValueError):
            continue
        if now - t > 90000:
            continue
        c = r.get("cost")
        c = float(c) if isinstance(c, (int, float)) and c >= 0 else 0.0
        kind = None
        if kind_of is not None:
            try:
                kind = kind_of(r)
            except Exception:      # noqa: BLE001
                kind = None
        rows.append((t, c, bool(r.get("ok")), kind, "limit" in str(r.get("result") or "")))
    with _TURNS_LOCK:
        _TURNS[path] = (stamp, rows)
    return rows


def _cap(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def costs(data, bots=None, now=None):
    """What the bots' agents cost (claudebots/N/brain/log.jsonl: the CLI's own total_cost_usd, API prices) — per bot
    and in all, for the last hour, 5 hours and 24 hours — with the plan's yardsticks (agent_cost.py: a 5-hour window of
    Max 5x ≈ $200, a week ≈ $1300) and the caps of brains-config.json (budgetHourUsd, budgetDayUsd)."""
    data = str(data)
    now = now or time.time()
    bots = bots_of(data) if bots is None else bots
    tot = {k: {"turns": 0, "usd": 0.0} for k in ("hour", "five", "day")}
    rows_out = []
    for e in bots:
        rows = _turns(os.path.join(data, "claudebots", str(e["id"]), "brain", "log.jsonl"), now)
        part = {}
        for k, span in (("hour", 3600), ("five", 5 * 3600), ("day", 86400)):
            sel = [r for r in rows if now - r[0] < span]
            part[k] = {"turns": len(sel), "usd": round(sum(r[1] for r in sel), 4)}
            tot[k]["turns"] += len(sel)
            tot[k]["usd"] += sum(r[1] for r in sel)
        day = [r for r in rows if now - r[0] < 86400]
        kinds = {}
        for r in day:
            if r[3]:
                kinds[r[3]] = kinds.get(r[3], 0) + 1
        part["day"]["perHour"] = round(len(day) / 24.0, 1)
        rows_out.append({"id": e["id"], "name": e.get("name"), "brain": e.get("brain") or "agent",
                         "model": e.get("model") or "haiku", "hour": part["hour"], "five": part["five"], "day": part["day"],
                         "fails": sum(1 for r in day if not r[2]), "limited": sum(1 for r in day if r[4]),
                         "last": max((r[0] for r in rows), default=None),
                         "kinds": sorted(kinds.items(), key=lambda kv: -kv[1])[:4]})
    for v in tot.values():
        v["usd"] = round(v["usd"], 4)
    tot["day"]["perHour"] = round(tot["day"]["turns"] / 24.0, 1)
    cfg = _read(os.path.join(data, "claudebots", "brains-config.json")) or {}
    cap_h, cap_d = _cap(cfg.get("budgetHourUsd")), _cap(cfg.get("budgetDayUsd"))
    over = "hour" if cap_h is not None and tot["hour"]["usd"] >= cap_h else \
        "day" if cap_d is not None and tot["day"]["usd"] >= cap_d else None
    return {"t": round(now, 1), "bots": rows_out, "hour": tot["hour"], "five": tot["five"], "day": tot["day"],
            "hourWindowPct": round(100 * tot["hour"]["usd"] / WINDOW_USD, 3),
            "windowPct": round(100 * tot["five"]["usd"] / WINDOW_USD, 3),
            "dayWeekPct": round(100 * tot["day"]["usd"] / WEEK_USD, 3),
            "windowUsd": WINDOW_USD, "weekUsd": WEEK_USD,
            "budget": {"hourUsd": cap_h, "dayUsd": cap_d, "over": over}}


# ---- the command line ----

def _show(life):
    s = life.status()
    print("сервер: %s" % {True: "работает", False: "выключен", None: "ещё не смотрел"}[s["serverUp"]])
    for k, p in s["places"].items():
        if not p["bots"] and p["on"] is None:
            continue
        mode = {True: "живёт", False: "выключена", None: "ручной режим (Life не трогает)"}[p["on"]]
        print("«%s» (%s): %s; в мире %d из %d" % (p["name"], k, mode, p["inWorld"], len(p["bots"])))
        for bid in p["bots"]:
            b = s["bots"][str(bid)]
            w = b["want"]
            print("  %s %-8s %-6s %s, мозг %s/%s, распорядок %s; велено: %s%s%s%s" % (
                bid, b["name"], w["state"], "в мире" if b["inWorld"] else "не в мире", b["brain"], b["model"],
                "вкл" if b["routine"] else "выкл",
                ("участвует, %s, прогулки %s, распорядок %s" % (w["model"], "вкл" if w["wander"] else "выкл",
                                                                "вкл" if w["routine"] else "выкл")) if w["on"] else "не участвует",
                "; вручную: " + b["hand"] if b["hand"] else "", "; дальше: " + b["next"] if b["next"] else "",
                "; ждёт: " + b["wait"] if b["wait"] else ""))
    for r in s["log"][-6:]:
        print("  %s %s%s" % (time.strftime("%H:%M", time.localtime(r["t"])), r["text"], "" if r["ok"] is not False else " ✗"))


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:      # noqa: BLE001
            pass
    argv = list(argv)
    data = None
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    if data is None:
        import ctl
        data = ctl.data_path()
    life = Life(data)
    verb = argv[0] if argv else "status"
    try:
        if verb in ("on", "off", "manual"):
            print(life.set(on={"on": True, "off": False, "manual": "manual"}[verb], place=argv[1] if len(argv) > 1 else None))
        elif verb == "bot" and len(argv) > 1:
            kv = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
            on = kv.pop("on", None)
            print(life.set(on=on, bot=argv[1], **kv))
        elif verb == "set":
            kv = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
            print(life.set(**kv))
        elif verb == "tick":
            import ctl
            up = any(time.time() - float((ctl.read_json(os.path.join(data, *e["state"].split("/"))) or {}).get("ts") or 0) < FRESH
                     for e in bots_of(data) if e.get("state"))
            life.tick(up)
            _show(life)
        elif verb == "spots" and len(argv) > 1:
            board = life._board()
            k = place_key(argv[1])
            ids = sorted(int(e["id"]) for e in life._bots() if life._place_of(board, e["id"]) == k)
            for bid in ids:
                at = life._spot(k, bid, board)
                print("%s %s" % (bid, "%d %d" % at if at else "—"))
            print("все точки: %s" % ", ".join("%d %d" % p for p in life.spots(k, board)[:16]))
        elif verb == "costs":
            c = costs(data)
            print("за час $%.3f (%d ходов, ≈%.2f%% окна) · за 5 ч $%.3f (≈%.2f%% окна) · за сутки $%.3f (%d ходов, ≈%.2f%% недели)" % (
                c["hour"]["usd"], c["hour"]["turns"], c["hourWindowPct"], c["five"]["usd"], c["windowPct"],
                c["day"]["usd"], c["day"]["turns"], c["dayWeekPct"]))
            for b in c["bots"]:
                if b["day"]["turns"]:
                    print("  %s %-8s час: %d / $%.3f; сутки: %d / $%.3f (%.1f/ч)" % (
                        b["id"], b["name"], b["hour"]["turns"], b["hour"]["usd"], b["day"]["turns"], b["day"]["usd"],
                        b["day"]["perHour"]))
        else:
            _show(life)
    except LifeError as ex:
        print("нельзя: %s" % ex)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
