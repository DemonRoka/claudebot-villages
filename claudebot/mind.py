"""Характер жителя (MIND.md): нужды, мысли, настроение, черты, расписание, отношения, подсказки агенту.

Считается без нейросети: поток Keeper в процессе панели (или brains.py) раз в 10 с читает state.json каждого бота из
claudebots/bots.json и новые строки его событий и пишет claudebots/N/brain/mind.json. Числа и слова — в mind_defs.json.
Агент видит итог одной строкой (line) и дёргает за ниточки командами `python bot.py mind …`; их просьбы ложатся в
claudebots/N/brain/mind-in.jsonl и берутся на следующем взгляде (mind.json пишет только характер).

  python claudebot/mind.py [--data PATH] show [N]       как живут боты (по mind.json)
  python claudebot/mind.py [--data PATH] replay N       прогнать все события бота в чистый характер (проверка чисел)
  ctl.py --bot N mind [feel|like|schedule] …            агенту и админу
  ctl.py --bot N mind trait add|rm <черта> | thought rm <номер> | debug mood= rest= joy= | reset     только админу
Срывов и вдохновений нет (пользователь, 10.10): настроение влияет на речь агента и на то, как часто житель отдыхает.
"""
import json
import math
import os
import random
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402

# A chain of the routine (seq) whose label says it serves the need: the urgent stop leaves it be (urgent()).
SERVES_SEQ = re.compile(r"готовк|жар|поесть|еда|еду|ед[ыа]\b|сон|спать|отдых|инстинкт|cook|roast|eat|meal|food|sleep|rest",
                        re.IGNORECASE)

TICK = 10                   # seconds between looks
MAX_STEP = 12.0             # game hours: a longer jump of the clock (the server stood, a restart) counts as this
STALE = 60                  # seconds: an older state.json means the server is down or the bot is out of the world
RESUME_AFTER = 1800         # seconds: a mind.json older than this goes on from now (its gap is not replayed)
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
DATE_RE = re.compile(r"(\d{1,2})\s+([а-яё]+)\s+(\d+)\s+года,\s*(\d{1,2}):(\d{2})")
SLOT_NAMES = {"sleep": "сон", "work": "работа", "joy": "досуг", "any": "любое"}
SOC_STACK = 5               # memories of one kind about one bot that count towards the opinion of it

# Big works that went well: «хорошо поработал».
WORKED = [re.compile(p) for p in (r"placed ([1-9]\d*) of \1\b",r"took .*-fired", r"\bfired\b.*storagevessel", r"poured|cast [1-9]",
                                   r"forged|smithed", r"formed .*(storagevessel|crucible|ingotmold)", r"felled ([5-9]|\d\d+) ")]
FOUND = re.compile(r"new find|find #|found (native)?copper|found .*ore|nearest: .*(clay|copper|tin)")
NOT_A_FAILURE = re.compile(r"not loaded|loading it now|restarted|interrupted|try again|busy|stopped|cancel")

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


# The agents' instructions about the character (AGENT.md's {mind}): there only while characters are on.
AGENT_SECTION = """## Характер
- В начале хода — строка «Характер: …»: настроение (0–100), сытость, главные мысли с числами и черты. Усталости и скуки сейчас нет: отдыхать, сидеть у костра и спать не нужно. Говори и решай в характере: доволен — охотнее, обижен — сдержанно. Черты — это ты: нелюдим говорит мало, болтун — охотно.
- Событие «[характер] …» — нужда давно на дне, а распорядок её не закрыл; разговор с соседом — `say to=near`.
- `mind` — подробно о себе. Важное из разговора (похвалили, обидели, обрадовался) запиши мыслью: `mind feel '<Имя> похвалил мой дом' mood=4` (до ±10, за день всего ±20, срок `days=` до 3). Мнение о боте-соседе — `mind like Имя ±N 'за что'` (до ±5). Черты ты не меняешь.
- Соседи-боты — живые люди тебе: в строке «Характер» — «к соседям: <Имя> +24 приятели…» (мнение −100…100 копится от разговоров, помощи, твоих `mind like`). Событие «[общение] …» — вы оба свободны рядом: можешь заговорить ВСЛУХ `python bot.py say to=near 'Имя, …'` (по-человечески: о дне, о деревне, о нём, шутка, совет, забота, сплетня; 1–2 фразы) или промолчать. Тебя назвали вслух — ответь так же вслух, если есть что сказать; разговор сам затихнет, на «ага» и «спасибо» не отвечай. Деловые просьбы соседу — по-прежнему лично (`tell`).
- Чувства: симпатия растёт сама, решаешь ты. Признаться — `mind court Имя '<слова>'` (только когда правда тянет и мнение высокое; не торопи, не навязывайся). Тебе признались — событие «[отношения]»: `mind accept Имя` (взаимно — вы пара) или `mind decline Имя` и пара мягких слов через `say`. Пара давно и крепко — `mind marry Имя '<слова>'` (свадьба; позовите соседей к костру, можно жить в одном доме). Разлад — `mind part Имя`. Ревность, обиды, примирения — по характеру, словами и `mind like Имя ±N`.
- Праздник: событие «[праздник] …» — праздник у костра, сказать вслух — `say to=near`. Объявить праздник по своему поводу — `python bot.py routine feast '<повод>'`: вечером распорядок накроет праздничный ужин у костра.
"""


# ---- needs switched off for everyone ----
# 12.11: «Пока что в целом убрать такую штуку как досуг и отдых, потому что с ней связано много проблем. К
# примеру, НПС могут подойти к деревенскому костру и начать жечь дрова просто так.» Rest (бодрость) and leisure (досуг)
# are off for every resident, as the admin's «выкл» of one (off()): full, not ticking, no thoughts, no nudges, their hours
# are hours of anything — no nap, no night's sleep or sit at the fire, no evening at the fire, no soul's occupation
# «отдых», «у костра», «прогулка», «в гости» (occupation.py), no bars in the panel. Taking a need out of this set brings
# it all back. Read through need_off() — never the mind.json «frozen» alone.
NEEDS_OFF = frozenset(("rest", "joy"))


def need_off(st, need):
    """Whether this need is off for the resident whose mind.json is st (None: no character): off for everyone
    (NEEDS_OFF), or switched off by the admin (frozen)."""
    return need in NEEDS_OFF or bool(((st or {}).get("frozen") or {}).get(need))


def need_gone(need):
    """Off for everyone (not the admin's choice): its bar, its −/+ and its words are gone, not shown «выкл»."""
    return need in NEEDS_OFF


# ---- on or off: the flag claudebots/minds-on of the data folder (as brains-on for the agents) ----

_FLAG = {}


def enabled(data):
    """Whether characters live in this data folder: claudebots/minds-on exists (looked at most every 5 s). Off: no
    Keeper looks, the routine lives by its own hours, the agents get no line — as if mind.py were not there."""
    now = time.time()
    hit = _FLAG.get(data)
    if hit and now - hit[1] < 5:
        return hit[0]
    on = os.path.exists(os.path.join(data, "claudebots", "minds-on"))
    _FLAG[data] = (on, now)
    return on


# ---- the numbers (mind_defs.json, read again when changed) ----

_DEFS = {"at": None, "d": None}


def defs():
    # Its date looked at once a second at most (28.11, stage Г: a card's view() asked defs() ~70 times, each a stat of
    # the file — 0.45 s of the 2.1 s the panel spent on 100 residents' cards of «Тест-100»).
    now = time.monotonic()
    if _DEFS["d"] is not None and now - _DEFS.get("seen", -10) < 1:
        return _DEFS["d"]
    _DEFS["seen"] = now
    path = os.path.join(HERE, "mind_defs.json")
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        stamp = None
    if _DEFS["d"] is None or stamp != _DEFS["at"]:
        with open(path, encoding="utf-8") as f:
            _DEFS["d"] = json.load(f)
        _DEFS["at"] = stamp
    return _DEFS["d"]


# ---- the character's catalog (traits.py, traits.json; 20.10: «каждый непись имеет ряд черт, вплоть до всяких
# негативных») — the mind reads only the bodily part of it (mind_defs.json «traits»); the soul lives by the rest ----

def _traits_mod():
    try:
        import traits as tm
        return tm
    except Exception:      # noqa: BLE001 — without the catalog the mind goes on with its own ids
        return None


def canon_trait(t):
    """A trait's id in the catalog («заботливая» of before 20.10 → «заботливый»); an unknown one as it is."""
    tm = _traits_mod()
    try:
        return (tm.canon(t) if tm else None) or t
    except Exception:      # noqa: BLE001
        return t


def known_traits():
    """Every trait an admin may give: the catalog's and the mind's own."""
    tm = _traits_mod()
    out = list(tm.all_ids()) if tm else []
    return out + [t for t in defs()["traits"] if t not in out]


def trait_desc(t):
    """A few words on a trait for the panel: the mind's own, else what the neighbours notice (the catalog's)."""
    d = (defs()["traits"].get(t) or {}).get("desc")
    if d:
        return d
    tm = _traits_mod()
    try:
        x = tm.get(t) if tm else None
        return tm.sexed(x["others"], False) if x else ""
    except Exception:      # noqa: BLE001
        return ""


def game_hours(date, dpm=9):
    """«9 декабря 1 года, 13:06» -> game hours since the world began (months of dpm days)."""
    m = DATE_RE.search(date or "")
    if not m or m.group(2) not in MONTHS:
        return None
    day, month, year = int(m.group(1)), MONTHS.index(m.group(2)), int(m.group(3))
    days = ((year - 1) * 12 + month) * dpm + (day - 1)
    return days * 24 + int(m.group(4)) + int(m.group(5)) / 60.0


def clock_of(h):
    return h % 24 if h is not None else None


def in_span(hour, span):
    a, b = span
    return a <= hour < b if a <= b else (hour >= a or hour < b)


def spans_of(hours):
    """24 painted hours -> {kind: [start, end]}: the longest run of each kind, across midnight too."""
    out = {}
    for kind in ("sleep", "joy", "work"):
        if all(h == kind for h in hours):
            out[kind] = [0, 24]
            continue
        best = None
        for s in range(24):
            if hours[s] != kind or hours[(s - 1) % 24] == kind:
                continue                        # not where a run of it begins
            n = 0
            while n < 24 and hours[(s + n) % 24] == kind:
                n += 1
            if best is None or n > best[1]:
                best = (s, n)
        if best:
            out[kind] = [best[0], (best[0] + best[1]) % 24]
    return out


def hhmm(hour):
    """21 -> «21», 5.5 -> «5:30»."""
    h, m = int(hour), int(round((hour - int(hour)) * 60))
    return "%d:%02d" % (h, m) if m else "%d" % h


def word_for(mood, female=False):
    words = defs().get("moodWordsF") if female else None
    for edge, word in words or defs()["moodWords"]:
        if mood >= edge:
            return word
    return "?"


# ---- one bot's mind ----

class Mind:
    def __init__(self, data, entry):
        self.data, self.entry = data, entry
        self.id = int(entry["id"])
        self.name = entry.get("name") or str(self.id)
        self.dir = os.path.join(data, "claudebots", str(self.id), "brain")
        self.path = os.path.join(self.dir, "mind.json")
        self.inbox = os.path.join(self.dir, "mind-in.jsonl")
        self.events_path = os.path.join(data, *entry["events"].split("/"))
        self.state_path = os.path.join(data, *entry["state"].split("/"))
        self.st = ctl.read_json(self.path) or {}
        if self.st and time.time() - self.st.get("ts", 0) > RESUME_AFTER:
            # Looked at long ago (switched off, the panel down): it goes on from now, the time between is not lived
            # through at once (hours of events, 12 h of tiredness in one look).
            self.st.pop("h", None)
            self.st.pop("off", None)
        self.news = []
        self.situ = []              # the situational thoughts of the last look: [(key, label, mood)]
        self.activity = None
        self._fresh()

    def _fresh(self):
        d = defs()
        st = self.st
        st.setdefault("v", 1)
        st.setdefault("needs", {"rest": d["needs"]["rest"]["start"], "joy": d["needs"]["joy"]["start"], "food": None})
        st.setdefault("mem", [])
        st.setdefault("chit", {})           # bot name -> [cumulated chitchat opinion, game hour of the last]
        st.setdefault("bond", {})           # bot name -> lasting liking from talks and the agent's opinions (§14)
        st.setdefault("feel", [])           # [game hour, |mood|] of the agent's own thoughts (a day's limit)
        st.setdefault("log", [])
        if "traits" not in st:
            st["traits"] = self.guess_traits()
            st["traitsAuto"] = True
        if "off" not in st:                 # what happened before the mind began is not its past
            try:
                st["off"] = os.path.getsize(self.events_path)
            except OSError:
                st["off"] = 0

    def guess_traits(self):
        """1–2 traits from the words of the bot's character (persona), when nobody chose any."""
        text = (self.entry.get("persona") or "").lower()
        out = []
        for rx, trait in defs()["traitWords"]:
            if re.search(rx, text) and trait not in out:
                out.append(trait)
        return out[:2]

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        self.st["ts"] = round(time.time(), 1)
        self.st["name"] = self.name
        self.st["situ"] = [[k, label, round(m, 1)] for k, label, m in self.situ]
        self.st["activity"] = self.activity
        jsonio.write(self.path, self.st, indent=1)

    def note(self, text):
        self.st["log"].append([round(time.time()), text])
        del self.st["log"][:-40]

    # ---- the traits ----

    def traits(self):
        """Its traits: its character (claudebots/N/traits.json, traits.py) when it has one, else the mind's own (the
        admin's choice, or guessed from its persona); old ids read as the catalog's. Only their bodily part acts here."""
        tm = _traits_mod()
        own = None
        if tm is not None and getattr(self, "data", None) is not None:
            try:
                own = tm.ids(self.data, getattr(self, "id", None))
            except Exception:      # noqa: BLE001 — a broken file: the mind's own
                own = None
        return [canon_trait(t) for t in (own if own is not None else self.st.get("traits") or [])]

    def mult(self, key):
        """The product of the traits' factors for key (1 when none has it)."""
        d = defs()
        m = 1.0
        for t in self.traits():
            v = (d["traits"].get(t) or {}).get(key)
            if isinstance(v, (int, float)) and key not in ("mood", "shift"):
                m *= v
        return m

    def rate(self, need):
        """How fast the need runs down, the admin's factor for this resident (1: as everyone's; 11.11: «чтобы
        усталость у них копилась тоже в 4 раза медленнее» — as the hunger's 0.25 in the body)."""
        try:
            v = float((self.st.get("rates") or {}).get(need, 1.0))
        except (TypeError, ValueError):
            return 1.0
        return v if 0 < v <= 4 else 1.0

    def trait_sum(self, key):
        d = defs()
        return sum((d["traits"].get(t) or {}).get(key, 0) for t in self.traits())

    def has_trait(self, t):
        return canon_trait(t) in self.traits()

    # ---- the schedule ----

    line = None                 # the line of work it is at now (worklines.py; Keeper sets it every look) — no roles
    calling = ""                # its words of who it takes itself to be (village.calling: roleplay)
    entry = None                # its record in bots.json (a mind read from its file has one too: _from_file)
    sleeper = True              # someone puts it to bed when tired: a villager's routine or its agent (Keeper sets it)

    def schedule(self):
        """The hours of sleep, leisure and work: the agent's own choice over its role's (or the default), shifted by an
        early bird's or a night owl's trait when nobody chose it; the hours of none of them are «any». Hours painted in
        the panel (24 hourly slots): their longest run of each kind (the routine's bedtime and waking)."""
        if self.hours():
            return spans_of(self.st["hours"])
        d = defs()
        base = dict((d.get("lineSchedule") or {}).get(self.line) or d["schedule"])
        own = self.st.get("sched") or {}
        shift = 0 if own else self.trait_sum("shift")
        out = {k: [(v[0] + shift) % 24, (v[1] + shift) % 24] for k, v in base.items()}
        out.update({k: list(v) for k, v in own.items()})
        return out

    def hours(self):
        """The 24 hours painted in the panel (sleep, work, joy, any each), or None."""
        h = self.st.get("hours")
        return h if isinstance(h, list) and len(h) == 24 else None

    def off(self, need):
        """The admin switched this need off in the panel (13.10: «если админ ставит нужду на паузу, мысли,
        которые отвечают за эту нужду — есть, спать — не должны работать»): it stays full, does not tick, gives no
        thoughts, and its hours are hours of anything — no bed at night (rest), no evening at the fire (joy). Rest and
        leisure are off for everyone since 12.11 (NEEDS_OFF)."""
        return need_off(self.st, need)

    def slot(self, hour):
        """What this game hour is for: sleep, joy, work or any (the hours of a need switched off: any)."""
        s = self._slot_raw(hour)
        if (s == "sleep" and self.off("rest")) or (s == "joy" and self.off("joy")):
            return "any"
        return s

    def _slot_raw(self, hour):
        """The hour by the schedule alone (the panel's «Расписание» shows and edits this one)."""
        if hour is None:
            return "any"
        if self.hours():
            return self.st["hours"][int(hour) % 24]
        s = self.schedule()
        for k in ("sleep", "joy", "work"):
            if k in s and in_span(hour, s[k]):
                return k
        return "any"

    # ---- a look ----

    def update(self, world):
        """One look: the state file, the new events, the requests of the commands; returns the news for the agent."""
        d = defs()
        s = ctl.read_json(self.state_path) or {}
        b = s.get("bot") or None
        fresh = bool(b) and time.time() - s.get("ts", 0) < STALE
        events, off = ctl.read_events(self.events_path, self.st.get("off", 0))
        self.st["off"] = off
        h = game_hours(s.get("date"), world.get("dpm", 9)) if fresh else None
        prev = self.st.get("h")
        # The game's own night skip (the only player asleep: 11 game hours in two minutes) is no sleepless night for a
        # bot awake meanwhile (13.10 Клод 93 → 45 % in a minute): its tiredness grows only by the clock's normal pace.
        now_real, prev_real = time.time(), self.st.get("hAt")
        if h is None:
            h_now = prev
            dt = 0.0
        else:
            dt = 0.0 if prev is None or h < prev else min(MAX_STEP, h - prev)
            self.st["h"] = h_now = h
            self.st["hAt"] = now_real
        self.awake_dt = dt
        if dt and prev_real:
            normal = max(0.0, now_real - prev_real) * float(world.get("speed") or 30) / 3600.0
            if dt > 3 * normal + 0.25:
                self.awake_dt = min(dt, normal * 1.5 + 0.1)
        self._inbox(h_now)
        if h_now is None:
            for e in events:            # news without a clock (the server just started): kept for when it runs
                pass
            self.save()
            return self._take_news()
        self.activity = activity(b) if fresh else "away"
        # What it was doing when the clock jumped (the look before): a night the game skipped is slept by the one who
        # lay in bed then, not charged by what it does at this look — up already, «morning came» (13.10 e66: six bots
        # at 0 % in the morning after the nights went by in minutes).
        self.skip_act = self.st.get("act")
        self.st["act"] = self.activity
        if fresh:
            self._needs(b, dt)
        for e in events:
            try:
                self.on_event(e, h_now, world)
            except Exception as ex:      # noqa: BLE001
                self.note("событие не разобрано: %s" % ex)
        self._idle_clock(dt)
        self._bond_decay(dt)
        self.situ = self._situational(b if fresh else None, world, h_now)
        self._expire(h_now)
        self._mood(dt)
        self._nudges(dt)
        self.save()
        return self._take_news()

    def _take_news(self):
        out, self.news = self.news, []
        return out

    # ---- needs ----

    def _needs(self, b, dt):
        d = defs()["needs"]
        n = self.st["needs"]
        if b.get("sat") is not None and b.get("satMax"):
            n["food"] = max(0.0, min(1.0, b["sat"] / float(b["satMax"])))
        a = self.activity
        # The share of the time at the clock's normal pace (all of it, but for a night the game skipped) goes by what it
        # does now; the skipped share by what it was doing when the skip began (in bed: slept; by the fire: rested).
        live = min(dt, getattr(self, "awake_dt", dt))
        skip = dt - live
        before = getattr(self, "skip_act", None)
        if skip > 0 and before == "sleep":
            n["rest"] += d["rest"]["bed"] * skip
        elif skip > 0 and before == "rest":
            n["rest"] += d["rest"]["seated"] * skip
        if a == "sleep":
            n["rest"] += d["rest"]["bed"] * (live if skip > 0 else dt)
        elif a == "rest":
            n["rest"] += d["rest"]["seated"] * (live if skip > 0 else dt)
        elif self.sleeper:
            n["rest"] -= d["rest"]["awake"] * self.mult("rest.awake") * self.rate("rest") * live
        # (a neighbour at the base without a routine or an agent has no one to put it to bed: its tiredness does not
        # grow — 11.10 Аве at 0 % «валится с ног» dragged her mood down with nothing to mend it)
        if a == "work":
            n["joy"] -= d["joy"]["work"] * self.mult("joy.work") * dt
        elif a == "rest":
            n["joy"] += d["joy"]["fire"] * dt
        elif a == "idle":
            n["joy"] += (d["joy"]["stroll"] - d["joy"]["idle"]) * dt
        n["rest"] = max(0.0, min(1.0, n["rest"]))
        n["joy"] = max(0.0, min(1.0, n["joy"]))
        for k in ("rest", "joy"):           # выключенная нужда (у всех или админом): на максимуме, не убывает
            if self.off(k):
                n[k] = 1.0

    def joy_gain(self, amount, h):
        """Joy from talk, capped per game hour."""
        d = defs()["needs"]["joy"]
        hour = int(h)
        t = self.st.get("talk") or [hour, 0.0]
        if t[0] != hour:
            t = [hour, 0.0]
        got = max(0.0, min(amount, d["talkPerHour"] - t[1]))
        t[1] += got
        self.st["talk"] = t
        self.st["needs"]["joy"] = min(1.0, self.st["needs"]["joy"] + got)

    def _idle_clock(self, dt):
        if self.activity == "idle":
            self.st["idle"] = self.st.get("idle", 0.0) + dt
        elif self.activity in ("work", "sleep"):
            self.st["idle"] = 0.0

    # ---- thoughts ----

    def remember(self, key, h, about=None, text=None, mood=None, days=None, src="event", fem=None):
        """A memory: the same one again (same key and about) is one more of a stack up to its limit, the oldest goes.
        fem: the one it is about is a woman (its label then takes the female form)."""
        d = defs()
        td = d["thoughts"].get(key)
        if td is None:
            return
        if td.get("onlyTrait") and not self.has_trait(td["onlyTrait"]):
            return
        f = self.mult(key)
        m = (td["mood"] if mood is None else mood) * f
        days = td["days"] if days is None else days
        if td.get("opinion") and about:
            self._opinion_memory(key, about, td, h)
        if f == 0 or (m == 0 and not td.get("opinion")) or days <= 0:
            return
        same = [x for x in self.st["mem"] if x["k"] == key and x.get("about") == about and (key != "own" or x.get("text") == text)]
        if len(same) >= td.get("stack", 1):
            oldest = min(same, key=lambda x: x["at"])
            self.st["mem"].remove(oldest)
        rec = {"k": key, "at": round(h, 2), "until": round(h + days * 24, 2), "m": round(m, 2), "about": about, "text": text, "src": src}
        if fem:
            rec["fem"] = True
        self.st["mem"].append(rec)

    def label_of(self, td, key, about=None, fem=False):
        """A thought's words in the right gender: of the bot itself, or of the one it is about (genderOf: about)."""
        female = fem if td.get("genderOf") == "about" else bool((self.entry or {}).get("female"))
        label = (td.get("labelF") if female and td.get("labelF") else td.get("label")) or key
        return label.replace("{about}", about or "кто-то")

    def _opinion_memory(self, key, about, td, h):
        if td.get("opinionCap"):            # chitchat: cumulated up to a cap, fades without meetings
            c = self.st["chit"].get(about) or [0.0, h]
            c = [min(td["opinionCap"], self._chit_now(c, h) + td["opinion"]), round(h, 2)]
            self.st["chit"][about] = c
            return
        soc = self.st.setdefault("soc", [])
        same = [x for x in soc if x["k"] == key and x["about"] == about]
        if len(same) >= SOC_STACK:              # the same deed of the same one counts at most SOC_STACK times
            soc.remove(min(same, key=lambda x: x["until"]))
        soc.append({"k": key, "about": about, "v": td["opinion"], "until": round(h + td.get("opinionDays", 5) * 24, 2)})

    @staticmethod
    def _chit_now(c, h):
        return max(0.0, c[0] - max(0.0, h - c[1]) / 24.0)

    def opinions(self):
        """Of other bots: each next one of the same deed of the same one counts ×stackFactor (as the thoughts)."""
        h = self.st.get("h") or 0
        fac = defs()["stackFactor"]
        groups = {}
        for x in self.st.get("soc") or []:
            groups.setdefault((x["k"], x["about"]), []).append(x)
        out = {}
        for (k, about), xs in groups.items():
            xs.sort(key=lambda x: -x["until"])
            out[about] = out.get(about, 0) + sum(x["v"] * fac ** i for i, x in enumerate(xs))
        for name, c in self.st["chit"].items():
            out[name] = out.get(name, 0) + self._chit_now(c, h)
        for name, v in (self.st.get("bond") or {}).items():
            out[name] = out.get(name, 0) + v
        return {k: round(max(-100, min(100, v)), 1) for k, v in out.items() if abs(v) >= 0.05}

    # ---- bonds (§14) ----

    def bond_add(self, name, v):
        """Lasting liking of another bot: a gain slows down as it grows (bondMax), a loss does not."""
        d = defs()["bonds"]
        b = self.st.setdefault("bond", {})
        cur = b.get(name, 0.0)
        cap = d["bondMax"]
        if v > 0:
            v *= max(0.1, 1 - max(0.0, cur) / cap)
        b[name] = round(max(-cap, min(cap, cur + v)), 2)

    def _bond_decay(self, dt):
        if dt <= 0:
            return
        dec = defs()["bonds"]["decayPerDay"] * dt / 24.0
        b = self.st.setdefault("bond", {})
        for k, v in list(b.items()):
            v = v - dec if v > 0 else v + dec
            if abs(v) < 0.05:
                del b[k]
            else:
                b[k] = round(v, 2)

    def talked(self, who, h, world):
        """A talk in words with another bot (a line by name, aloud near): the liking grows by the pair's chemistry, bad
        chemistry makes talks rub; a little joy, as chitchat."""
        d = defs()["bonds"]
        ids, traits = world.get("bots", {}), world.get("traits", {})
        oid = ids.get(who.lower())
        if oid is None:
            return
        chem = chemistry(self.id, self.traits(), oid, traits.get(who.lower()))
        # A talk counts by the hour, not by the line: at most talkPerHour of liking a game hour from one neighbour.
        got = self.st.setdefault("talkGot", {})
        hour, sofar = got.get(who) or [int(h), 0.0]
        if hour != int(h):
            hour, sofar = int(h), 0.0
        gain = d["talkGain"] * (0.5 + chem)
        if gain > 0:
            gain = max(0.0, min(gain, d["talkPerHour"] - sofar))
        got[who] = [hour, round(sofar + max(0.0, gain), 2)]
        self.bond_add(who, gain)
        self.remember("talked_bot", h, about=who)
        self.joy_gain(defs()["needs"]["joy"]["chitchat"] * self.mult("joy.talk"), h)
        self.st["lastTalk"] = round(h, 2)

    def bond_op(self, op, r, h):
        """The agent's step in a romance (court, accept, decline, marry, part): what it means for both sides. The other
        side's thought, liking and news go through relations.json (the Keeper hands them on)."""
        rd = defs()["bonds"]["romance"]
        other = _entry(self.data, (r.get("about") or "").strip())
        if other is None or int(other["id"]) == self.id:
            raise ValueError("нет такого соседа-бота: %s" % r.get("about"))
        oid, oname = int(other["id"]), other.get("name") or str(other["id"])
        ofem, mefem = bool(other.get("female")), bool((self.entry or {}).get("female"))
        text = (r.get("text") or "").strip().strip("'\"")[:160]
        now = time.time()
        me_word = lambda m, f: f if mefem else m        # noqa: E731
        with _BONDS_LOCK:
            rel = bonds_load(self.data)
            key = pair_key(self.id, oid)
            pair = rel["pairs"].get(key) or {}
            mine, _ = partner_of(rel, self.id)
            asks = [a for a in rel["asks"] if a["from"] == oid and a["to"] == self.id]

            def tell(msg, mem=None, bond=0.0):
                rel["tell"].append({"to": oid, "msg": msg, "mem": mem, "about": self.name, "fem": mefem, "bond": bond, "t": now})

            def log(text2):
                rel["log"].append([round(now), text2])
            if op == "court":
                if not can_court(self.entry or {"id": self.id}, other):
                    raise ValueError("с %s — только дружба" % oname)
                if mine is not None:
                    raise ValueError("вы уже пара" if mine == oid else "у тебя уже есть пара")
                if partner_of(rel, oid)[0] is not None:
                    raise ValueError("%s уже в паре" % oname)
                last = [a for a in rel["asks"] if a["from"] == self.id and a["to"] == oid and a["kind"] == "court"]
                if last and h - last[-1].get("h", -1e9) < rd["askCooldownHours"]:
                    raise ValueError("ты уже %s — жди ответа" % me_word("признался", "призналась"))
                rel["asks"].append({"from": self.id, "to": oid, "kind": "court", "text": text, "h": round(h, 2), "t": round(now)})
                tell(("[отношения] %s %s тебе в симпатии%s. Ответь по своему характеру и чувствам (твоё мнение о %s — в строке «Характер»): "
                      "python bot.py mind accept %s — взаимно, станете парой; mind decline %s — отказать (и мягко скажи пару слов через say); "
                      "можно и подумать, ответить позже.") % (self.name, me_word("признался", "призналась"), (": «%s»" % text) if text else "",
                                                             "ней" if mefem else "нём", self.name, self.name))
                log("%s → %s: признание в симпатии" % (self.name, oname))
                self.note("призналась в симпатии: %s" % oname if mefem else "признался в симпатии: %s" % oname)
                out = "%s узнает о твоём признании; ответ придёт событием «[отношения]»" % oname
            elif op == "accept":
                if not asks:
                    raise ValueError("%s тебе ничего не %s" % (oname, "предлагала" if ofem else "предлагал"))
                ask = asks[-1]
                if ask["kind"] == "marry":
                    problem = marriage_accept_problem(rel, self.id, oid, ask)
                    if problem:
                        raise ValueError(problem)
                    rel["asks"] = [a for a in rel["asks"] if {a["from"], a["to"]} != {self.id, oid}]
                    rel["pairs"][key] = dict(pair, state="married", wed=round(h, 2), tw=round(now))
                    self.remember("wedding", h, about=oname)
                    self.bond_add(oname, 10)
                    tell("[отношения] %s %s — у вас свадьба! Позовите соседей к костру и скажите им; дальше можете жить в одном доме."
                         % (self.name, me_word("согласился", "согласилась")), mem="wedding", bond=10)
                    log("свадьба: %s и %s" % (oname, self.name))
                    out = "свадьба! теперь вы с %s муж и жена" % oname
                else:
                    if mine is not None:
                        raise ValueError("у тебя уже есть пара")
                    if partner_of(rel, oid)[0] is not None:
                        raise ValueError("%s уже в паре с другим" % oname)
                    rel["asks"] = [a for a in rel["asks"] if {a["from"], a["to"]} != {self.id, oid}]
                    rel["pairs"][key] = {"state": "couple", "since": round(h, 2), "t": round(now), "by": oid}
                    # The other confessions to either of them lapse.
                    rel["asks"] = [a for a in rel["asks"] if a["kind"] != "court" or not ({a["from"], a["to"]} & {self.id, oid})]
                    self.remember("said_yes", h, about=oname)
                    self.bond_add(oname, 8)
                    tell("[отношения] %s %s взаимностью — теперь вы пара." % (self.name, me_word("ответил", "ответила")), mem="loved_back", bond=8)
                    log("%s и %s теперь пара" % (oname, self.name))
                    out = "теперь вы с %s пара" % oname
            elif op == "decline":
                if not asks:
                    raise ValueError("%s тебе ничего не %s" % (oname, "предлагала" if ofem else "предлагал"))
                ask = asks[-1]
                rel["asks"] = [a for a in rel["asks"] if {a["from"], a["to"]} != {self.id, oid}]
                self.remember("said_no", h, about=oname)
                tell("[отношения] %s %s тебе%s." % (self.name, me_word("отказал", "отказала"), (": «%s»" % text) if text else ""),
                     mem="turned_down", bond=-3)
                log("%s → %s: отказ" % (self.name, oname))
                out = "отказ%s передан" % ("" if not text else " и слова")
            elif op == "marry":
                if pair.get("state") != "couple":
                    raise ValueError("сначала станьте парой" if pair.get("state") != "married" else "вы уже женаты")
                if h - pair.get("since", h) < rd["marryAfterHours"]:
                    raise ValueError("вы пара совсем недавно — пусть пройдёт хотя бы %d игровых суток" % (rd["marryAfterHours"] // 24))
                if self.opinions().get(oname, 0) < rd["marryOpinion"]:
                    raise ValueError("ты ещё не так %s к %s" % (me_word("привязан", "привязана"), oname))
                if any(a["from"] == self.id and a["to"] == oid and a["kind"] == "marry" for a in rel["asks"]):
                    raise ValueError("предложение свадьбы уже передано — дождись ответа")
                rel["asks"].append({"from": self.id, "to": oid, "kind": "marry", "text": text, "h": round(h, 2), "t": round(now)})
                tell("[отношения] %s %s тебе свадьбу%s. %s — python bot.py mind accept %s; нет — mind decline %s." %
                     (self.name, me_word("предложил", "предложила"), (": «%s»" % text) if text else "", "Согласен" if mefem else "Согласна",
                      self.name, self.name))
                log("%s → %s: предложение свадьбы" % (self.name, oname))
                out = "предложение передано — ответ придёт событием «[отношения]»"
            elif op == "part":
                if pair.get("state") not in ("couple", "married"):
                    raise ValueError("вы с %s не пара" % oname)
                rel["pairs"][key] = dict(pair, state="parted", parted=round(h, 2), tp=round(now))
                rel["asks"] = [a for a in rel["asks"] if {a["from"], a["to"]} != {self.id, oid}]
                self.remember("parted", h, about=oname)
                self.bond_add(oname, -10)
                tell("[отношения] %s %s с тобой%s." % (self.name, me_word("расстался", "рассталась"), (": «%s»" % text) if text else ""),
                     mem="parted", bond=-10)
                log("%s и %s расстались" % (self.name, oname))
                out = "вы расстались"
            else:
                raise ValueError("не знаю: %s" % op)
            bonds_save(self.data, rel)
        self.note("отношения: %s" % out)
        return out

    def take_tell(self, x, h):
        """What another bot's step in a romance means for this one (relations.json tell): a thought and liking."""
        if x.get("mem"):
            self.remember(x["mem"], h, about=x.get("about"), fem=x.get("fem"))
        if x.get("bond"):
            self.bond_add(x.get("about"), float(x["bond"]))
        if x.get("msg"):
            self._news(x["msg"])

    def on_event(self, e, h, world):
        kind = e.get("type")
        bots = world.get("bots", {})
        if kind == "bot":
            msg = e.get("msg") or ""
            m = re.match(r"ate ([^\s;]+)", msg)
            if m:
                self.ate(m.group(1), h)
                if re.match(r"^bowl-[a-z]+-meal$", m.group(1)):
                    self.ate_together(h, world)         # a bowl of the village's supper, with whoever sits by
                return
            if msg.startswith("the bot died"):
                self.remember("died", h)
                return
            # «got 2 hay-normal-ud from Ждана; in hand …; bag: …»: the giver's name ends at the «;»
            m = re.match(r"got (\d+) ([^\s;]+) from ([^;]+)", msg)
            if m:
                who = m.group(3).strip()
                if who.lower() in bots:
                    self.remember("helped_by", h, about=who, fem=world.get("female", {}).get(who.lower()))
                elif not self._recent("gift", who, h):
                    self.remember("gift", h, about=who)
            return
        if kind == "task":
            self.task(e, h)
            return
        if kind == "chat":
            # A neighbour's line aloud, near, that calls this bot by name: a talk in words (§14). (Older mods mark it only
            # overheard: then the name in the line tells.)
            if e.get("fromBot") and e.get("aloud") and (e.get("toBot") or self._named_in(e.get("text") or "")):
                self.talked(e.get("from") or "?", h, world)
                return
            if not e.get("toBot"):
                return
            who = e.get("from") or "?"
            self.st["lastTalk"] = round(h, 2)
            if e.get("fromBot"):
                # A personal line spoken face to face is a conversation too;
                # remote coordination remains an ordinary contact, not proximity.
                distance = e.get("dist")
                if e.get("private") and isinstance(distance, (int, float)) and 0 <= distance <= 8:
                    self.talked(who, h, world)
                else:
                    self.remember("chitchat", h, about=who)
            elif e.get("why") != "maybe":       # a line without a name heard near is not yet a talk with it
                self.joy_gain(defs()["needs"]["joy"]["talk"] * self.mult("joy.talk"), h)
                self.remember("talked_player", h)
            return
        if kind == "say":
            if e.get("to") or e.get("re"):     # a word to someone: not alone (the joy is in being spoken to)
                self.st["lastTalk"] = round(h, 2)
            # Its own line aloud to a neighbour bot near (named, and the neighbour heard it): a talk in words (§14).
            re_ = (e.get("re") or "").lower()
            if e.get("aloud") and re_ in bots and re_ != self.name.lower() and any((x or "").lower() == re_ for x in e.get("heard") or []):
                self.talked(e.get("re"), h, world)
            return
        if kind == "gift":
            if not self._recent("gift", e.get("from"), h):
                self.remember("gift", h, about=e.get("from"))
            return
        if kind == "rep":
            if float(e.get("delta") or 0) <= -5:
                who = e.get("player") or ""
                self.remember("hit", h, about=who, fem=world.get("female", {}).get(who.lower()))
            return
        if kind == "deal" and e.get("event") == "done":
            self.remember("deal_done", h)
            return
        if kind == "find":
            self.remember("found", h)

    def _named_in(self, text):
        """Whether a line calls this bot by its name in any case (Ждана, Ждане, Ждану; Тихон, Тихону)."""
        name = self.name.lower()
        stem = name[:-1] if name[-1:] in "аяьй" else name
        for w in re.findall(r"[а-яёa-z]+", text.lower()):
            if w.startswith(stem) and len(w) <= len(name) + 2:
                return True
        return False

    def _recent(self, key, about, h, within=0.2):
        return any(x["k"] == key and x.get("about") == about and h - x["at"] < within for x in self.st["mem"])

    def ate_together(self, h, world):
        """A bowl eaten with neighbours near (8 m): a thought and a little liking for each (§14, the village's supper)."""
        mine = (world.get("pos") or {}).get(self.id)
        if not mine:
            return
        near = [name for bid, name in (world.get("names") or {}).items()
                if bid != self.id and (world.get("pos") or {}).get(bid) and math.dist(mine, world["pos"][bid]) <= 8]
        if not near:
            return
        self.remember("supper_together", h)
        for name in near:
            self.bond_add(name, defs()["bonds"].get("supperGain", 1.0))

    def ate(self, code, h):
        f = defs()["food"]
        if re.search(f["fine"], code):
            self.remember("ate_fine", h)
            self.st["needs"]["joy"] = min(1.0, self.st["needs"]["joy"] + defs()["needs"]["joy"]["fineFood"])
        elif re.search(f["cooked"], code):
            self.remember("ate_cooked", h)
        elif re.search(f["raw"], code) and not re.search(f["neutral"], code):
            self.remember("ate_raw", h)

    def task(self, e, h):
        state, do, msg = e.get("state"), e.get("do") or "", e.get("msg") or ""
        oid = str(e.get("id") or "")
        if do in ("sleep", "rest") and state in ("done", "failed", "stopped"):
            self.st["restAt"] = round(h, 2)     # a nap or a rest ended (well or not): no new nap for a while
        if state == "done":
            if do == "sleep" and "morning came" in msg:     # slept its time out (not got up after a few seconds)
                self.remember("slept_bed", h)
            elif do == "rest" and re.search(r"\btill 0?[4-7]:\d\d", msg):     # the night by a fire (till morning; a nap ends later)
                self.remember("slept_fire", h)
                if (self.world_temp is not None) and self.world_temp < 0:
                    self.remember("slept_cold", h)
            m = re.match(r"gave (\S+) \d+", msg)
            if do == "give" and m:
                self.remember("helped_other", h, about=m.group(1))
            if any(rx.search(msg) for rx in WORKED):
                self.remember("worked_well", h)
            if FOUND.search(msg):
                self.remember("found", h)
        elif state == "failed" and oid[:1] in ("r", "a", "d") and not NOT_A_FAILURE.search(msg):
            self.remember("failing", h)

    world_temp = None

    def _situational(self, b, world, h):
        d = defs()
        sd = d["situational"]
        n = self.st["needs"]
        out = []

        def add(key, text=None, mood=None, factor_key=None):
            x = sd[key]
            if x.get("onlyTrait") and not self.has_trait(x["onlyTrait"]):
                return
            f = self.mult(factor_key or key)
            m = (x["mood"] if mood is None else mood) * f
            if f == 0 or m == 0:
                return
            out.append((key, text if "{text}" in x["label"] else (text or self.label_of(x, key)), m))
        # A need the admin switched off gives no thoughts at all (no «голоден», «устал», «скучно», nor «отдохнул» from a
        # full bar that is only full because it is pinned).
        food = n.get("food")
        if food is not None and not self.off("food"):
            if food < 0.1:
                add("starving")
            elif food < 0.3:
                add("hungry")
        if not self.off("rest"):
            if n["rest"] < 0.1:
                add("exhausted")
            elif n["rest"] < 0.3:
                add("tired")
        if not self.off("joy"):
            if n["joy"] < 0.1:
                add("joyless")
            elif n["joy"] < 0.3:
                add("bored")
            elif n["joy"] >= 0.9:
                add("rested")
        m = (world.get("members") or {}).get(str(self.id)) or {}
        if m.get("home"):
            add("home")
        elif str(self.id) in world.get("hutOwners", ()):
            add("home_unready")             # a house of its own stands (a building's frame), but it is not its home yet
        elif m.get("village") is not None and world.get("stages", {}).get(m.get("village"), 0) >= 3:
            add("homeless")
        last = self.st.get("lastTalk")
        if last is None:
            self.st["lastTalk"] = round(h, 2)
        elif h - last > d["lonelyHours"] and self.mult("lonely") > 0:
            add("lonely", factor_key="lonely")
        if self.st.get("idle", 0) > d["idleHoursRestless"]:
            add("restless")
        if self.activity == "rest":
            add("cozy_fire")
        # A couple (§14): glad when the other is near, misses them after long apart.
        pid, pstate = partner_of(world.get("rel"), self.id)
        self.st["partner"] = [(world.get("names") or {}).get(pid) or "?", pstate] if pid is not None else None
        if pid is not None:
            rd = d["bonds"]["romance"]
            pname = (world.get("names") or {}).get(pid) or "?"
            pf = (world.get("female") or {}).get(pname.lower())
            mine, theirs = (world.get("pos") or {}).get(self.id), (world.get("pos") or {}).get(pid)
            if mine and theirs and math.dist(mine, theirs) <= rd["nearR"]:
                self.st["partnerSeen"] = round(h, 2)
                add("partner_near", ("рядом любимая — %s" if pf else "рядом любимый — %s") % pname)
            elif h - self.st.setdefault("partnerSeen", round(h, 2)) > rd["missHours"]:
                add("partner_far", "%s давно не рядом" % pname)
        tm = self.trait_sum("mood")
        if tm:
            names = [t for t in self.traits() if d["traits"].get(t, {}).get("mood")]
            out.append(("trait_mood", ", ".join(names), tm))
        # The village's stage went up: everyone living there is glad.
        vid = m.get("village")
        if vid is not None:
            stage = world.get("stages", {}).get(vid)
            if stage is not None:
                if self.st.get("stage") is not None and stage > self.st["stage"]:
                    self.remember("stage_up", h)
                self.st["stage"] = stage
        return out

    def _expire(self, h):
        self.st["mem"] = [x for x in self.st["mem"] if x["until"] > h]
        self.st["soc"] = [x for x in self.st.get("soc") or [] if x["until"] > h]
        self.st["feel"] = [x for x in self.st["feel"] if h - x[0] < 24]
        for name in [k for k, c in self.st["chit"].items() if self._chit_now(c, h) <= 0]:
            del self.st["chit"][name]

    def thoughts(self):
        """All thoughts now, strongest first: [(label, mood, hours left or None, key)]; a stack counts each next ×factor."""
        d = defs()
        h = self.st.get("h") or 0
        groups = {}
        for x in self.st["mem"]:
            groups.setdefault((x["k"], x.get("about"), x.get("text")), []).append(x)
        out = []
        for (k, about, text), xs in groups.items():
            td = d["thoughts"].get(k) or {}
            fac = td.get("factor", d["stackFactor"])
            xs.sort(key=lambda x: -x["at"])
            total = sum(x["m"] * fac ** i for i, x in enumerate(xs))
            label = self.label_of(td, k, about, any(x.get("fem") for x in xs)).replace("{text}", text or "")
            if len(xs) > 1:
                label += " ×%d" % len(xs)
            out.append((label, total, max(x["until"] for x in xs) - h, k))
        for k, label, m in self.situ:
            out.append((label, m, None, k))
        out.sort(key=lambda t: -abs(t[1]))
        return out

    def target(self):
        return max(0.0, min(100.0, 50.0 + sum(t[1] for t in self.thoughts())))

    def _mood(self, dt):
        tgt = self.target()
        cur = self.st.get("mood")
        if cur is None:
            cur = tgt
        step = defs()["moodSeek"] * dt
        cur += max(-step, min(step, tgt - cur))
        self.st["mood"] = round(cur, 2)
        self.st["target"] = round(tgt, 1)

    # ---- what to do now: the needs against the work, by numbers (MIND.md §8) ----

    def priorities(self):
        """Choose between needs and work by taking the highest score (the routine handles food)."""
        p = defs()["priorities"]
        n, st = self.st["needs"], self.st
        slot = self.slot(clock_of(st.get("h")))
        rest, joy, mood = n["rest"], n["joy"], st.get("mood") if st.get("mood") is not None else 50
        sleep = p["sleepSlot"] if slot == "sleep" else p["tired"] if slot == "any" and rest < p["tiredBelow"] else 0
        h = st.get("h")
        if slot != "sleep" and h is not None and h - st.get("restAt", -1e9) < p.get("napCooldownHours", 2):
            sleep = 0                       # just napped (or the nap was cut short): no nap again so soon
        if rest < p["exhaustedBelow"]:
            sleep = p["exhausted"]          # falls off its feet: before any work
        fun = (p["joySlot"] if slot == "joy" and joy < p["joySlotBelow"] else
               p["bored"] if slot == "any" and (joy < p["boredBelow"] or mood < defs()["lowMoodJoy"]) else 0)
        if self.off("rest"):
            sleep = 0                       # (off — for everyone since 12.11, NEEDS_OFF — beats no work, whatever its number)
        if self.off("joy"):
            fun = 0
        return {"slot": slot, "sleep": sleep, "joy": fun, "work": p["work"][slot]}

    def picker(self):
        """The routine's picker by this bot's priorities of the kinds of work; None when it has none of its own (the
        routine keeps its own order, as before)."""
        return Picker(dict(self.st["work"])) if self.st.get("work") else None

    def work(self):
        """Every kind of work with this bot's priority (its own, else the default)."""
        w = defs()["work"]
        own = self.st.get("work") or {}
        return {k: own.get(k, w["default"]) for k in w["kinds"]}

    def wants(self):
        """What beats the work now: "sleep", "joy" or None."""
        p = self.priorities()
        best = max(("sleep", "joy"), key=lambda k: p[k])
        return best if p[best] > p["work"] else None

    def nodes(self, ctx, Deed):
        """(importance, Deed) of its needs for the life's sorter (lifetree, docs/vs-thinktree-plan.md §6) — for a soul
        too (the routine's plan leaves the character out in the soul's mode): the night's sleep in its bed (8), a nap when
        tired (8) or falling off its feet (9.6), leisure by the fire (6–7). The work's weight is the sorter's own."""
        p = self.priorities()
        # The hour by the body's own clock now (its state's date), not the character's last look: a night skipped while
        # the body rested left «h» at 22:28, and at 06:02 the night's rest «until=6» was given — it waited a whole day for
        # the next six (25.10 Железный Брод, six residents sat till 10:40 and their souls' occupations never began).
        now_h = ctx.hour() if hasattr(ctx, "hour") else None
        night = self.slot(now_h) == "sleep" if now_h is not None else p["slot"] == "sleep"
        if night and p["slot"] == "sleep" and p["sleep"] > 0 and self.st.get("h"):
            yield p["sleep"], self._night(ctx, Deed)
        for kind in ("sleep", "joy"):
            if p[kind] <= 0 or (kind == "sleep" and p["slot"] == "sleep"):
                continue
            d = next(iter(self.deeds(ctx, Deed, want=kind)), None)
            if d is not None:
                yield p[kind], d

    def _night(self, ctx, Deed):
        """The night's sleep: its own bed till morning, else where it stands by the fire."""
        head = None
        try:
            import beds
            head = beds.bed_of(ctx.data, ctx.id)
        except Exception:      # noqa: BLE001
            head = None
        if head:
            return Deed("mind-night-bed", "ночь: спать в своей кровати", ["sleep", "bed=%d,%d,%d" % tuple(head[:3]), "until=6"],
                        night=True, ok=r"morning came|got up",
                        fail=lambda r, c, msg: r.st["aside"].__setitem__("mind-night-bed", time.time() + 1800))
        hearth = None
        try:                                # the village's hearth, not the nearest fire (a trader's camp, 25.10)
            import village
            h = village.hearth_of(ctx.board, ctx.vid) if getattr(ctx, "vid", None) is not None else None
            hearth = [int(v) for v in (h.get("pos") if isinstance(h, dict) else h)[:3]] if h else None
        except Exception:      # noqa: BLE001
            hearth = None
        if hearth:
            return Deed("mind-night", "ночь: спать у очага деревни", ["rest", "firepit=%d,%d,%d" % tuple(hearth), "until=6"],
                        night=True, quiet=True)
        return Deed("mind-night", "ночь: спать у огня", ["rest", "until=6"], night=True, quiet=True)

    def deeds(self, ctx, Deed, want=None):
        """The character's deeds for the routine's plan (right after food): a nap when tiredness beats the work, an hour
        by the village's fire when leisure does. The night's sleep is the routine's evening(), by this schedule.
        want: «sleep» or «joy» asked by the sorter (nodes), whatever the work's weight."""
        from walking import approach
        import villageplaces
        p = defs()["priorities"]
        asked = want
        want = asked or self.wants()
        if want is None and self.priorities()["slot"] == "joy" and self.st.get("h"):
            # The evening's leisure in company (11.10, a living village): rested or not, a resident joins the neighbours
            # sitting at the village's fire (as colonists gather at a campfire) — there they talk (chitchat, §14).
            place = villageplaces.meeting(ctx, leisure=True)
            fire = place["pos"] if place else None
            day = (ctx.state().get("date") or "").rsplit(",", 1)[0]
            if fire and self.line == "S" and self.st.get("hostDay") != day:
                # The hostess sits down at the fire first, once an evening: the others come to her (and talk there).
                def sat(r2, c2, msg, day=day):
                    self.st["hostDay"] = day
                yield approach(ctx, Deed("mind-gather", "вечер: " + place["name"] + ", позвать соседей",
                           villageplaces.rest_args(place, p["leisureHours"]), night=True, quiet=True,
                           done=sat, fail=sat), fire)
                return
            if fire:
                for r in ctx.residents():
                    if r == ctx.id:
                        continue
                    pos, task = ctx.pos(r), (ctx.state(r).get("bot") or {}).get("task") or ""
                    if pos and str(task).startswith("rest") and math.dist([pos[0], pos[-1]], [fire[0], fire[-1]]) <= 8:
                        yield approach(ctx, Deed("mind-gather", "посидеть с соседями: %s (%s там)" % (place["name"], ctx.name(r)),
                                   villageplaces.rest_args(place, p["leisureHours"]), night=True, quiet=True), fire)
                        return
            return
        if want is None or self.priorities()["slot"] == "sleep" or not self.st.get("h"):
            return
        n = self.st["needs"]
        fire, home = ctx.done("campfire"), ctx.home()
        spot = fire or home
        at = ["x=%d" % spot[0], "z=%d" % spot[-1], "r=8"] if spot else []
        if want == "sleep":
            head = None
            try:                            # its own bed (the hut's plan, as the routine's evening() finds it)
                import routine
                plan = routine.hut_plan(ctx, ctx.id) if home else None
                head = ((plan or {}).get("bed") or {}).get("head")
            except Exception:      # noqa: BLE001
                head = None
            label = "вздремнуть: устал (бодрость %d%%)" % (n["rest"] * 100)
            if head:
                # Got up after a few seconds (the mod: «got up early»): no use going back to bed at once — 10.10 on the
                # server a nap ended in 5 s and began again ten times a minute. The bed is set aside, the fire next.
                aside = p.get("napBedAsideMin", 30) * 60
                yield approach(ctx, Deed("mind-nap-bed", label, ["sleep", "bed=%d,%d,%d" % tuple(head), "hours=%g" % p["napHours"]], night=True,
                           ok=r"morning came", fail=lambda r, c, msg: r.st["aside"].__setitem__("mind-nap-bed", time.time() + aside)), head)
            yield approach(ctx, Deed("mind-nap", label, ["rest"] + at + ["hours=%g" % p["napHours"]], night=True, quiet=True), spot)
        else:
            place = villageplaces.meeting(ctx, leisure=True)
            argv = villageplaces.rest_args(place, p["leisureHours"]) if place else ["rest"] + at + ["hours=%g" % p["leisureHours"]]
            yield approach(ctx, Deed("mind-leisure", "%s (досуг %d%%)" % ("посидеть: " + place["name"] if place else "отдохнуть", n["joy"] * 100),
                       argv, night=True, quiet=True), place["pos"] if place else spot)

    # ---- nudges: a need at the bottom for long, which the routine did not mend, is told to the agent ----

    def _nudges(self, dt):
        """Exhausted and not sleeping, or joyless for many hours: the agent hears it once (until the need comes back
        up), at most wakesPerHour nudges an hour."""
        d = defs()
        low = self.st.setdefault("low", {})
        told = self.st.setdefault("told", {})
        n = self.st["needs"]
        for key, x in d.get("nudges", {}).items():
            need = "rest" if "rest" in x else "joy"
            edge = x[need]
            resting = self.activity in ("sleep", "rest")
            if n[need] < edge and not resting:
                low[key] = low.get(key, 0.0) + dt
            elif n[need] >= edge * 3 or resting:
                low[key] = 0.0
                told.pop(key, None)
            if low.get(key, 0) >= x["hours"] and not told.get(key):
                now = time.time()
                wakes = [t for t in self.st.get("wakes", []) if now - t < 3600]
                if len(wakes) >= d["agent"]["wakesPerHour"]:
                    continue
                self.st["wakes"] = wakes + [now]
                told[key] = True
                self.note("подсказка агенту: %s" % {"exhausted": "валится с ног", "joyless": "давно без отдыха"}.get(key, key))
                self._news(x["text"] % low[key])

    def _news(self, text):
        self.news.append({"type": "mind", "msg": text, "t": time.time()})

    # ---- requests of the commands (mind-in.jsonl) ----

    def _inbox(self, h):
        try:
            with open(self.inbox, encoding="utf-8") as f:
                lines = f.read().splitlines()
            os.remove(self.inbox)
        except OSError:
            return
        for line in lines:
            try:
                r = json.loads(line)
                self.apply(r, h if h is not None else (self.st.get("h") or 0))
            except Exception as ex:      # noqa: BLE001
                self.note("просьба не выполнена: %s (%s)" % (line[:80], ex))

    def apply(self, r, h):
        op = r.get("op")
        lim = defs()["agent"]
        if op == "feel":
            mood = float(r.get("mood") or 0)
            if r.get("src") == "agent":
                used = sum(x[1] for x in self.st["feel"] if h - x[0] < 24)
                mood = max(-lim["feelMax"], min(lim["feelMax"], mood))
                room = max(0.0, lim["feelPerDay"] - used)
                mood = math.copysign(min(abs(mood), room), mood)
                self.st["feel"].append([round(h, 2), abs(mood)])
            days = max(0.05, min(3.0, float(r.get("days") or 1)))
            self.remember("own", h, about=r.get("about"), text=(r.get("text") or "").strip()[:80], mood=mood, days=days, src=r.get("src", "agent"))
            self.note("своя мысль: %s (%+g)" % (r.get("text"), mood))
        elif op == "like":
            v = float(r.get("v") or 0)
            if r.get("src") == "agent":
                v = max(-lim["likeMax"], min(lim["likeMax"], v))
            self.st.setdefault("soc", []).append({"k": "like", "about": r["about"], "v": v, "until": round(h + 10 * 24, 2), "why": r.get("why")})
            self.bond_add(r["about"], v * defs()["bonds"]["likeToBond"])     # and a little lasts (§14)
            self.note("мнение: %s %+g%s" % (r["about"], v, " (%s)" % r["why"] if r.get("why") else ""))
        elif op in ("court", "accept", "decline", "marry", "part"):
            self.bond_op(op, r, h)
        elif op == "hours":
            hs = None if r.get("reset") else r.get("hours")
            if hs is not None and (len(hs) != 24 or any(x not in SLOT_NAMES for x in hs)):
                raise ValueError("нужно 24 часа: sleep, work, joy или any")
            self.st["hours"] = list(hs) if hs else None
            if hs:
                self.st["sched"] = None
            self.note("расписание по часам: %s" % ("своё" if hs else "по линии работы"))
        elif op == "schedule":
            self.st["hours"] = None             # spans of the agent's command replace painted hours
            self.st["sched"] = r.get("sched") or None
            self.note("расписание: %s" % (", ".join("%s %d–%d" % (SLOT_NAMES[k], a, b) for k, (a, b) in self.st["sched"].items())
                                          if self.st["sched"] else "по умолчанию"))
        elif op == "work":
            own = {} if r.get("reset") else dict(self.st.get("work") or {})
            for k, v in (r.get("set") or {}).items():
                if k in defs()["work"]["kinds"]:
                    own[k] = max(0, min(4, int(v)))
            own = {k: v for k, v in own.items() if v != defs()["work"]["default"]}
            self.st["work"] = own or None
            self.note("работы: %s" % (", ".join("%s %s" % (k, v or "выкл") for k, v in own.items()) or "по распорядку"))
        elif op == "trait":
            known = set(known_traits())
            tr = [canon_trait(t) for t in self.st.get("traits") or []]
            for t in r.get("add") or []:
                c = canon_trait(t)
                if c in known and c not in tr:
                    tr.append(c)
            gone = {canon_trait(t) for t in r.get("rm") or []}
            tr = [t for t in tr if t not in gone]
            self.st["traits"], self.st["traitsAuto"] = tr, False
            tm = _traits_mod()          # a resident with a character file: the admin's change goes there too
            if tm is not None:
                try:
                    tm.edit(self.data, self.id, add=r.get("add") or [], rm=r.get("rm") or [])
                except Exception as ex:      # noqa: BLE001
                    self.note("traits.json не изменён: %s" % ex)
            self.note("черты: %s" % ", ".join(self.traits()))
        elif op == "forget":
            i = int(r.get("n", 0)) - 1
            mem = sorted(self.st["mem"], key=lambda x: -abs(x["m"]))
            if 0 <= i < len(mem):
                self.st["mem"].remove(mem[i])
        elif op == "debug":
            n = self.st["needs"]
            for k in ("rest", "joy"):
                if r.get(k) is not None:
                    n[k] = max(0.0, min(1.0, float(r[k])))
            if r.get("mood") is not None:
                self.st["mood"] = float(r["mood"])
        elif op == "need":
            # The admin's −/+ and «выкл» by a need's bar in the panel (13.10: «поднять уровень нужд вручную…
            # и кнопка отключения нужды: перестаёт тикать и ставится в максимальном запасе на паузу»). Сытость сама —
            # тело в игре (панель меняет её консолью); здесь у неё только отметка «выключена».
            k = r.get("need")
            if k not in ("food", "rest", "joy"):
                raise ValueError("нужда food|rest|joy")
            if need_gone(k):
                raise ValueError("%s сейчас убран%s у всех (12.11)" % (defs()["needs"][k]["label"], "" if k == "joy" else "а"))
            fz = self.st.setdefault("frozen", {})
            if r.get("rate") is not None and k != "food":      # расход нужды у этого жителя (11.11): 0,25 — вчетверо медленнее
                v = float(r["rate"])
                if not 0.05 <= v <= 4:
                    raise ValueError("расход — от 0,05 до 4")
                rates = self.st.setdefault("rates", {})
                if abs(v - 1.0) < 1e-9:
                    rates.pop(k, None)
                else:
                    rates[k] = round(v, 3)
                self.note("админ: %s убывает ×%s" % (defs()["needs"][k]["label"].lower(), ("%g" % v).replace(".", ",")))
                return
            if r.get("freeze") is not None:
                if r["freeze"]:
                    fz[k] = True
                    if k == "rest" and r.get("nightFreeBefore") is not None:
                        self.st["nightFreeBefore"] = bool(r["nightFreeBefore"])     # вернуть, когда включат снова
                else:
                    fz.pop(k, None)
                    if k == "rest":
                        self.st.pop("nightFreeBefore", None)
            n = self.st["needs"]
            if k != "food":
                if r.get("add") is not None:
                    n[k] = max(0.0, min(1.0, float(n.get(k) or 0) + float(r["add"])))
                if r.get("set") is not None:
                    n[k] = max(0.0, min(1.0, float(r["set"])))
                if fz.get(k):
                    n[k] = 1.0
            if r.get("freeze") is not None:
                a = "" if k == "joy" else "а"          # досуг — он, сытость и бодрость — она
                what = ("выключен%s (на максимуме, не убывает)" % a) if fz.get(k) else ("снова включён" if k == "joy" else "снова включена")
            elif r.get("add") is not None:
                what = "%+d%%" % round(float(r["add"]) * 100)
            else:
                what = "= %d%%" % round(float(r.get("set") or 0) * 100)
            self.note("админ: %s %s" % (defs()["needs"][k]["label"].lower(), what))
        elif op == "reset":
            keep = {k: self.st[k] for k in ("off", "h", "traits", "traitsAuto", "sched") if k in self.st}
            self.st = keep
            self._fresh()

    # ---- what others see ----

    def line(self):
        """The agent's line: mood, needs, the strongest thoughts, traits, the hour's slot."""
        st = self.st
        if st.get("mood") is None:
            return ""
        n = st["needs"]
        parts = ["настроение %d (%s)" % (st["mood"], word_for(st["mood"], (self.entry or {}).get("female")))]
        needs = []
        if n.get("food") is not None:
            needs.append("сытость %d%%" % (n["food"] * 100))
        needs += ["%s %d%%" % (w, n[k] * 100) for k, w in (("rest", "бодрость"), ("joy", "досуг")) if not need_gone(k)]
        if needs:
            parts.append(", ".join(needs))
        th = [t for t in self.thoughts() if abs(t[1]) >= 1][:4]
        if th:
            parts.append(", ".join("%+d %s" % (round(t[1]), t[0]) for t in th))
        if self.traits():
            parts.append("черты: " + ", ".join(self.traits()))
        slot = self.slot(clock_of(st.get("h")))
        if slot != "any":                   # (rest and leisure off: «любое» says nothing)
            parts.append("сейчас час «%s»" % SLOT_NAMES[slot])
        rel = self.relations_line()
        if rel:
            parts.append(rel)
        want = self.wants()
        if want:
            parts.append("тянет %s" % ("поспать" if want == "sleep" else "отдохнуть"))
        return "Характер: " + " · ".join(parts)

    def relations_line(self):
        """«к соседям: Тихон +24 приятели, Добрыня +9; пара — Тихон» (only those it knows at all)."""
        op = self.opinions()
        bots = {n.lower() for n in (self.st.get("bond") or {})} | {n.lower() for n in self.st.get("chit") or {}}
        items = sorted(((k, v) for k, v in op.items() if k.lower() in bots or abs(v) >= 3), key=lambda kv: -abs(kv[1]))[:4]
        out = ", ".join("%s %+d%s" % (k, round(v), (" " + level_word(v)) if level_word(v) else "") for k, v in items)
        p = self.st.get("partner")
        if p:
            out = (out + "; " if out else "") + ("в браке — %s" if p[1] == "married" else "пара — %s") % p[0]
        return ("к соседям: " + out) if out else ""

    def routine_log(self, n=25):
        """The last lines of the routine's log (claudebots/N/brain/routine.json): the panel's «Журнал» (read again only
        when the file changes)."""
        path = os.path.join(self.data, "claudebots", str(self.id), "brain", "routine.json")
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            return []
        cache = getattr(self, "_rlog", None)
        if not cache or cache[0] != stamp:
            st = ctl.read_json(path) or {}
            cache = self._rlog = (stamp, [x for x in st.get("log") or [] if isinstance(x, list) and len(x) == 2][-n:])
        return cache[1]

    def view(self):
        """For the panel's card."""
        st = self.st
        d = defs()
        h = st.get("h")
        sched = [self._slot_raw(i) for i in range(24)]     # the schedule as painted (a need switched off does not repaint it)
        return {"id": self.id, "name": self.name, "mood": st.get("mood"), "target": st.get("target"),
                "word": word_for(st["mood"], (self.entry or {}).get("female")) if st.get("mood") is not None else None,
                "needs": [{"k": k, "label": d["needs"][k]["label"], "v": st["needs"].get(k),
                           "off": bool((st.get("frozen") or {}).get(k)),
                           "rate": (st.get("rates") or {}).get(k)} for k in ("food", "rest", "joy") if not need_gone(k)],
                "needsGone": sorted(NEEDS_OFF),
                "thoughts": [{"label": t[0], "mood": round(t[1], 1), "left": round(t[2], 1) if t[2] is not None else None} for t in self.thoughts()],
                "traits": [{"name": t, "desc": trait_desc(t)} for t in self.traits()],
                "traitsAuto": st.get("traitsAuto", False),
                "sched": sched, "hour": clock_of(h), "slot": self.slot(clock_of(h)),
                "pri": self.priorities(), "wants": self.wants(), "line": self.line, "calling": self.calling,
                "work": self.work(), "workOwn": st.get("work") or {}, "workKinds": d["work"]["kinds"],
                "schedOwn": bool(self.hours() or st.get("sched")), "routineLog": self.routine_log(),
                "opinions": self.opinions(), "levels": {k: level_word(v) for k, v in self.opinions().items()},
                "bond": st.get("bond") or {}, "partner": st.get("partner"),
                "activity": self.activity or st.get("activity"), "h": h, "ts": st.get("ts"),
                "log": st.get("log", [])[-8:]}


def work_kind(deed):
    """The kind of work of a routine's deed (mind_defs.json work): None for what is no work (needs, gives to neighbours,
    the bag's tidying, the evening): those keep the routine's order. By the playbook's function it was made in first
    (a log from the store inside hut() is building), then by its key, then for a common deed (from the store, a want, a
    craft, a gather) by its thing, else by the role's branch."""
    w = defs()["work"]
    key = getattr(deed, "key", "") or ""
    where = getattr(deed, "where", None) or []
    if any(fn in w["needFunctions"] for fn in where):
        return None                     # made for a need (roots dug when hungry, the night's sleep, a neighbour's want)
    if re.match(w["always"], key) and not any(fn in w["byFunction"] or fn in w["byRole"] for fn in where):
        return None                     # (a want or a give made inside a work is that work's)
    for fn in where:
        if fn in w["byFunction"]:
            return w["byFunction"][fn]
    for rx, kind in w["byKey"]:
        if re.match(rx, key):
            return kind
    if "common" in where:
        return w["byRole"]["common"]    # the village's common work: soil wanted for a path is the path's
    m = re.match(r"^(restock|want|craft|gather|drop)-(.+)$", key)
    if m:
        for rx, kind in w["byItem"]:
            if re.match(rx, m.group(2)):
                return kind
    for fn in where:
        if fn in w["byRole"]:
            return w["byRole"][fn]
    return "прочее"


class Picker:
    """Picks the routine's next deed by the bot's priorities of the kinds of work: what is no work
    is taken at once in the routine's order; a kind at 0 is skipped; the first deed of priority 1 is taken at once; else
    the best of the first `look` work deeds (by priority, then by the routine's order)."""

    def __init__(self, prio):
        self.prio, self.seen, self._best = prio, 0, None
        self.look = defs()["work"]["look"]
        self.default = defs()["work"]["default"]

    def offer(self, d):
        kind = work_kind(d)
        if kind is None:
            return "take"
        p = self.prio.get(kind, self.default)
        if p <= 0:
            return "skip"
        if p == 1:
            return "take"
        self.seen += 1
        if self._best is None or p < self._best[0]:
            self._best = (p, d)
        return "enough" if self.seen >= self.look else "keep"

    def best(self):
        return self._best[1] if self._best else None


def activity(b):
    """What the bot is doing by its state's task: sleep, rest, idle or work."""
    task = (b or {}).get("task") or ""
    verb = task.split(" ")[0] if task else ""
    if verb == "sleep":
        return "sleep"
    if verb == "rest":
        return "rest"
    if verb in ("", "wait", "idle", "look") or verb.startswith("idle-"):
        return "idle"
    return "work"


# ---- all the bots of a data folder ----

class Keeper:
    def __init__(self, data):
        self.data = data
        self.minds = {}
        self.news = {}
        self.lock = threading.Lock()
        self.thread = None
        self.stop = threading.Event()
        self.wake = threading.Event()       # nudge(): the next look now, not in TICK (the admin's −/+ in the panel)
        self.error = None
        self.last = 0

    def world(self, entries):
        import village
        w = {"bots": {(b.get("name") or "").lower(): b["id"] for b in entries}, "dpm": 9, "members": {}, "stages": {},
             "female": {(b.get("name") or "").lower(): bool(b.get("female")) for b in entries}}
        p = ctl.read_json(os.path.join(self.data, "admin-players.json")) or {}
        cal = p.get("cal") or {}
        w["dpm"] = cal.get("dpm") or 9
        w["speed"] = cal.get("speed") or 30         # game seconds a real second
        w["temp"] = (cal.get("home") or {}).get("temp")
        boxes = (ctl.read_json(os.path.join(self.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
        w["hutOwners"] = {str(x.get("owner")) for x in boxes if x.get("kind") in ("hut", "house")}
        # The bonds (§14): names, traits (of the last look), where each one is, the couples.
        w["names"] = {b["id"]: b.get("name") for b in entries}
        w["traits"] = {(m.name or "").lower(): m.traits() for m in self.minds.values()}
        w["pos"] = {}
        for b in entries:
            s = ctl.read_json(os.path.join(self.data, *b["state"].split("/"))) or {}
            if (s.get("bot") or {}).get("pos") and time.time() - s.get("ts", 0) < STALE:
                w["pos"][b["id"]] = s["bot"]["pos"]
        try:
            w["rel"] = bonds_load(self.data)
        except Exception:      # noqa: BLE001
            w["rel"] = {}
        try:
            board = village.load(self.data)
            w["members"] = board.get("members") or {}
            for v in board.get("villages") or []:
                try:
                    w["stages"][v["id"]] = int(village.view(board, place=v["id"]).get("stage") or 0)
                except Exception:      # noqa: BLE001
                    pass
        except Exception:      # noqa: BLE001
            pass
        return w

    def poll(self):
        d = ctl.read_json(os.path.join(self.data, "claudebots", "bots.json")) or {}
        entries = [b for b in d.get("bots") or [] if not b.get("removing") and b.get("events") and b.get("state")]
        w = self.world(entries)
        Mind.world_temp = w.get("temp")
        errors = []
        for b in entries:
            try:
                m = self.minds.get(b["id"])
                if m is None:
                    m = Mind(self.data, b)
                    with self.lock:
                        self.minds[b["id"]] = m
                m.entry, m.name = b, b.get("name") or m.name
                mem = w["members"].get(str(b["id"])) or {}
                import village
                import worklines
                m.calling = village.calling(mem)
                m.line = worklines.line_of(self.data, b["id"], member=mem)
                import farmyard, courier
                m.sleeper = (mem.get("village") is not None or b.get("brain") == "agent"
                             or bool(farmyard.profile(self.data, b["id"])) or courier.rest_capable(self.data, b["id"]))
                if not m.sleeper and m.st.get("needs", {}).get("rest", 1) < 0.5:
                    m.st["needs"]["rest"] = 0.8     # (tired from before: a neighbour without a routine is rested again)
                news = m.update(w)
            except Exception as ex:      # noqa: BLE001  (one bot's trouble does not stop the others)
                errors.append("%s: %s" % (b.get("name"), ex))
                continue
            if news or b["id"] in self.news:         # a bot without an agent never takes its news: the last few, an hour
                now = time.time()
                with self.lock:
                    self.news[b["id"]] = [x for x in self.news.get(b["id"], []) + news if now - x["t"] < 3600][-5:]
        with self.lock:
            for bid in [k for k in self.minds if k not in {b["id"] for b in entries}]:
                del self.minds[bid]
        try:
            self.hand_tells()
        except Exception as ex:      # noqa: BLE001
            errors.append("отношения: %s" % ex)
        try:
            self.feast_news(entries, w)
        except Exception as ex:      # noqa: BLE001
            errors.append("праздник: %s" % ex)
        try:
            self.care_news(entries, w)
        except Exception as ex:      # noqa: BLE001
            errors.append("забота: %s" % ex)
        try:
            self.chitchat(entries, w)
        except Exception as ex:      # noqa: BLE001
            errors.append("болтовня: %s" % ex)
        try:
            self.urgent(entries)
        except Exception as ex:      # noqa: BLE001
            errors.append("срочное: %s" % ex)
        self.error = "; ".join(errors) or None
        self.last = time.time()

    def chitchat(self, entries, w):
        """Two free neighbours near each other in the hours of leisure or «any», both short of leisure: now and then they
        turn to each other with a gesture; nothing goes into the chat (MIND.md §10). Leisure +8 %, opinion +0.66 each."""
        d = defs()["chitchat"]
        free = []
        for b in entries:
            m = self.minds.get(b["id"])
            if m is None or m.activity not in ("rest", "idle") or m.st.get("h") is None or not b.get("in"):
                continue
            h = m.st["h"]
            slot = m.slot(clock_of(h))
            # In the hours of leisure, or sitting at the fire, neighbours talk whether they are bored or not (11.10: with
            # leisure at 100 % nobody ever said a word); in «any» hours only those short of leisure.
            if slot not in ("joy", "any") or (m.st["needs"]["joy"] >= d["joyBelow"] and slot != "joy" and m.activity != "rest"):
                continue
            if h - m.st.get("chitAt", -1e9) < d["cooldownHours"]:
                continue
            pos = ((ctl.read_json(m.state_path) or {}).get("bot") or {}).get("pos")
            if pos:
                free.append((m, b, pos))
        random.shuffle(free)
        used = set()
        for i, (a, ba, pa) in enumerate(free):
            for c, bc, pc in free[i + 1:]:
                if a.id in used or c.id in used or math.dist(pa, pc) > d["r"]:
                    continue
                if random.random() > d["chance"] * a.mult("chitchat") * c.mult("chitchat"):
                    continue
                used |= {a.id, c.id}
                for me, entry, other in ((a, ba, c), (c, bc, a)):
                    self.order(entry, {"do": "look", "player": other.name, "sec": d["lookSec"]})
                    self.order(entry, {"do": "emote", "what": random.choice(d["emotes"])})
                    h = me.st["h"]
                    me.remember("chitchat", h, about=other.name)
                    n = me.st["needs"]
                    n["joy"] = min(1.0, n["joy"] + defs()["needs"]["joy"]["chitchat"] * me.mult("joy.talk"))
                    me.st["chitAt"] = me.st["lastTalk"] = round(h, 2)
                    me.note("%s с соседом: %s" % ("поболтала" if (me.entry or {}).get("female") else "поболтал", other.name))
                    me.save()
                try:
                    self.talk_prompt((a, ba), (c, bc), w)
                except Exception as ex:      # noqa: BLE001
                    a.note("повод для разговора не вышел: %s" % ex)

    talk_times = ()

    def talk_prompt(self, one, two, w):
        """Two free neighbours met (chitchat): now and then one of them — the chattier — hears it may speak in words (an
        agent's turn, «[общение] …»); the other wakes when called by name aloud and answers, as it will. At most
        pairCooldownHours game hours a pair and perHour prompts a real hour for all (§14)."""
        t = defs()["bonds"]["talk"]
        if any(e.get("brain") not in ("agent", "session") for _, e in (one, two)) or random.random() > t["chance"]:
            return
        now = time.time()
        self.talk_times = [x for x in self.talk_times if now - x < 3600]
        if len(self.talk_times) >= t["perHour"]:
            return
        (a, ea), (c, ec) = one, two
        h = a.st.get("h") or 0
        key = pair_key(a.id, c.id)
        if h - (a.st.get("talkAt") or {}).get(key, -1e9) < t["pairCooldownHours"]:
            return
        # Who speaks first: the chatterbox, the gladder, the one more fond of the other; a little chance either way.
        def eager(m, other):
            return m.mult("chitchat") + (m.st.get("mood") or 50) / 100.0 + m.opinions().get(other.name, 0) / 50.0 + random.random() * 0.6
        me, other, oe = (a, c, ec) if eager(a, c) >= eager(c, a) else (c, a, ea)
        for m in (a, c):
            m.st.setdefault("talkAt", {})[key] = round(h, 2)
        self.talk_times.append(now)
        op = me.opinions().get(other.name, 0)
        lvl = level_word(op)
        fem = bool(oe.get("female"))
        doing = {"rest": "сидит у огня", "idle": "без дела"}.get(other.activity, "рядом")
        try:
            import village
            role = (other.calling or "")[:60]
        except Exception:      # noqa: BLE001
            role = ""
        mood = word_for(other.st["mood"], fem) if other.st.get("mood") is not None else ""
        tired = (" устала" if fem else " устал") if other.st["needs"]["rest"] < 0.3 else ""
        rel = w.get("rel") or {}
        pid, pstate = partner_of(rel, me.id)
        if pid == other.id:
            bond = " Вы %s — можно и о своём, о вас двоих." % ("муж и жена" if pstate == "married" else "пара")
        else:
            bond = " Ты к %s: %+d%s." % (("ней" if fem else "нему"), round(op), (" (" + lvl + ")") if lvl else "")
            rd = defs()["bonds"]["romance"]
            if (pid is None and partner_of(rel, other.id)[0] is None and can_court(me.entry, oe)
                    and op >= rd["opinion"] and chemistry(me.id, me.traits(), other.id, other.traits()) >= rd["chem"]):
                bond += (" %s тебе симпатичен%s. Если по характеру и ко времени — можно осторожно показать это, а когда почувствуешь, что пора, "
                         "признаться: python bot.py mind court %s '<слова>'. Не торопи." % ("Она" if fem else "Он", "а" if fem else "", other.name))
        try:                                # what the other did lately, as neighbours know it (its diary, a real hour)
            import village
            news = [l for l in village.diary_aged(self.data, other.id, 3) if re.search(r"\((только что|\d+ мин)", l)][-2:]
            news = [re.sub(r"^- \([^)]*\) ", "", l)[:90] for l in news]
        except Exception:      # noqa: BLE001
            news = []
        if news:
            bond = " У %s сегодня: %s." % ("неё" if fem else "него", "; ".join(news)) + bond
        msg = ("[общение] Рядом %s%s — %s%s%s. Вы оба свободны. Хочешь — заговори %s вслух: python bot.py say to=near '%s, …' "
               "(о прошедшем дне, о деревне, о %s, пошути, спроси совета, поделись заботой; игроки рядом тоже услышат). "
               "Не хочется — промолчи.%s" % (other.name, (", " + role) if role else "", doing, (", " + mood) if mood else "", tired,
                                            "с ней" if fem else "с ним", other.name, "ней самой" if fem else "нём самом", bond))
        with self.lock:
            self.news.setdefault(me.id, []).append({"type": "mind", "msg": msg, "t": now})
        me.note("повод заговорить: %s" % other.name)
        a.save()
        c.save()

    def care_news(self, entries, w):
        """The caring ones look after the others (11.10, the steward «заботливая»): a neighbour low in mood (< 40), hungry or
        lonely for long — its agent hears «[забота] …» (who, why) and may bring food, sit by, say a kind word. At most once
        in 4 game hours for one neighbour, two a real hour for one carer."""
        carers = [(self.minds.get(b["id"]), b) for b in entries if b.get("brain") in ("agent", "session")]
        carers = [(m, b) for m, b in carers if m is not None and (m.line == "S" or m.has_trait("заботливый"))]
        if not carers:
            return
        now = time.time()
        for m, b in carers:
            h = m.st.get("h")
            if h is None or m.activity in ("sleep", "away"):
                continue
            told = m.st.setdefault("careAt", {})
            m.st["careWakes"] = [t for t in m.st.get("careWakes") or [] if now - t < 3600]
            if len(m.st["careWakes"]) >= 2:
                continue
            members = w.get("members") or {}
            place = (members.get(str(m.id)) or {}).get("village")
            for o in self.minds.values():
                if o.id == m.id or o.st.get("mood") is None or o.activity in ("away",) or h - told.get(str(o.id), -1e9) < 4:
                    continue
                if (members.get(str(o.id)) or {}).get("village") != place or o.id not in (w.get("pos") or {}):
                    continue                    # only the neighbours of its own place, in the world now
                keys = {k for k, _l, _v in o.situ}
                why = []
                if o.st["mood"] < 40:
                    why.append("невесел%s (настроение %d)" % ("а" if (o.entry or {}).get("female") else "", o.st["mood"]))
                if keys & {"hungry", "starving"}:
                    why.append("голоден" if not (o.entry or {}).get("female") else "голодна")
                if "lonely" in keys:
                    why.append("давно ни с кем не говорил%s" % ("а" if (o.entry or {}).get("female") else ""))
                if not why:
                    continue
                top = [t[0] for t in o.thoughts() if t[1] < -2][:2]
                told[str(o.id)] = round(h, 2)
                m.st["careWakes"].append(now)
                with self.lock:
                    self.news.setdefault(m.id, []).append({"type": "mind", "t": now, "msg": (
                        "[забота] %s %s%s. По характеру можно позаботиться: отнести горячего или еды (give), посидеть рядом, "
                        "сказать доброе слово (tell или вслух рядом) — или оставить, если не до того." % (
                            o.name, ", ".join(why), (" — у %s на душе: %s" % ("неё" if (o.entry or {}).get("female") else "него", "; ".join(top))) if top else ""))})
                m.note("забота: %s (%s)" % (o.name, ", ".join(why)))
                m.save()
                break

    def feast_news(self, entries, w):
        """A feast at the village's fire (the steward's supper on a holiday, routine.feast_reason): each agent sitting by
        the fire (12 m) hears it once a feast — a toast, a wish, a story, as people at a feast say (§14)."""
        board = ctl.read_json(os.path.join(self.data, "claudebots", "village.json")) or {}
        feasts = []
        for v in board.get("villages") or []:
            s = (v.get("done") or {}).get("supper")
            if isinstance(s, dict) and s.get("feast") and s.get("fire"):
                feasts.append(s)
        if not feasts:
            return
        for b in entries:
            m = self.minds.get(b["id"])
            if m is None or b.get("brain") not in ("agent", "session"):
                continue
            st = ctl.read_json(m.state_path) or {}
            day = (st.get("date") or "").rsplit(",", 1)[0]
            pos = (st.get("bot") or {}).get("pos")
            for s in feasts:
                key = "%s|%s" % (s.get("day"), s.get("feast"))
                if s.get("day") != day or not pos or m.st.get("feastTold") == key \
                        or math.dist([pos[0], pos[-1]], [s["fire"][0], s["fire"][-1]]) > 12:
                    continue
                m.st["feastTold"] = key
                host = w.get("names", {}).get(s.get("by")) or "хозяйка"
                with self.lock:
                    self.news.setdefault(m.id, []).append({"type": "mind", "t": time.time(), "msg": (
                        "[праздник] %s — у костра праздничный ужин (накрыла %s), соседи рядом. Скажи вслух тост, пожелание или байку "
                        "к случаю — python bot.py say to=near '…', поздравь виновника, если он есть; одной-двумя фразами, в своём "
                        "характере." % (s["feast"].capitalize(), host))})
                m.note("праздник: %s" % s["feast"])
                m.save()

    def hand_tells(self):
        """News of the bonds for the other side (relations.json tell): to its mind (a thought, liking) and its agent."""
        with _BONDS_LOCK:
            rel = bonds_load(self.data)
            if not rel["tell"]:
                return
            keep = []
            for x in rel["tell"]:
                m = self.minds.get(int(x["to"]))
                if m is None or m.st.get("h") is None:
                    keep.append(x)
                    continue
                m.take_tell(x, m.st["h"])
                m.save()
                news, m.news = m.news, []
                if news:
                    with self.lock:
                        self.news[m.id] = (self.news.get(m.id, []) + news)[-5:]
            rel["tell"] = keep
            bonds_save(self.data, rel)

    def urgent(self, entries):
        """Check urgent needs even during work: a villager falling off its feet or starving is
        taken off a long work of its routine (stop: the routine plans again, and its food and its nap come first). Only
        the routine's own works (ids on r) and not those that serve the need; orders of the agent, the admin, deals go on.
        At most once a game hour a bot."""
        u = defs()["urgent"]
        for b in entries:
            m = self.minds.get(b["id"])
            h = m.st.get("h") if m is not None else None
            if h is None or not b.get("in") or m.activity in ("sleep", "rest", "away"):
                continue
            task = (((ctl.read_json(m.state_path) or {}).get("bot") or {}).get("task") or "").split()
            if len(task) < 2 or not task[1].startswith("r") or task[0] in u["serves"]:
                continue
            if task[0] == "seq" and SERVES_SEQ.search(" ".join(task[2:])):
                continue        # a chain that feeds or rests it (23.10 lab: «готовка» of the starving Мирослав was stopped)
            n = m.st["needs"]
            import lifetree                 # (the threshold is the survival tree's: the share the food need is of sat)
            why = ("голодает" if n.get("food") is not None and n["food"] < lifetree.SAT_STARVING else
                   "валится с ног" if n["rest"] < u["rest"] else None)
            # Hunger with no food to be had would stop the work over and over: at most every 4 game hours (tired: 2).
            last = (m.st.get("urgentAt") or {}) if isinstance(m.st.get("urgentAt"), dict) else {}
            if not why or h - last.get(why, -1e9) < u["everyHours"].get(why, 2):
                continue
            last[why] = round(h, 2)
            m.st["urgentAt"] = last
            self.order(b, {"do": "stop"})
            m.note("срочное: %s — работа «%s» прервана" % (why, task[0]))
            m.save()

    def order(self, entry, order):
        """An order of the character to its bot (ids start with m: the agents do not count them as news)."""
        folder = os.path.join(self.data, *entry["in"].split("/"))
        os.makedirs(folder, exist_ok=True)
        ms = int(time.time() * 1000)
        order["id"] = "m%d%d" % (ms % 100000000, random.randint(0, 9))
        name = "%d-%s.json" % (ms, order["id"])
        jsonio.write(os.path.join(folder, name), order)

    def run(self):
        while not self.stop.is_set():
            if enabled(self.data):          # the flag off: nothing is looked at or written (it may come back on)
                try:
                    self.poll()
                except Exception as ex:      # noqa: BLE001
                    self.error = str(ex)
                    print("mind: %s" % ex, file=sys.stderr)
            elif self.minds:
                with self.lock:
                    self.minds.clear()
                    self.news.clear()
            if self.wake.wait(TICK):
                self.wake.clear()

    def nudge(self):
        """The next look right now (a request just written to mind-in.jsonl is applied and shown at once)."""
        self.wake.set()

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.run, daemon=True, name="claudebot-mind")
            self.thread.start()
        return self

    def take_news(self, bid):
        with self.lock:
            return self.news.pop(int(bid), [])

    def line(self, bid):
        m = self.minds.get(int(bid))
        try:
            return m.line() if m else ""
        except Exception:      # noqa: BLE001  (the agent's turn goes on without it)
            return ""

    def views(self):
        out = {}
        with self.lock:
            minds = list(self.minds.items())
        for k, m in minds:
            try:
                out[str(k)] = m.view()
            except Exception as ex:      # noqa: BLE001
                out[str(k)] = {"id": k, "name": m.name, "error": str(ex)}
        return out


_KEEPERS = {}
_KEEPERS_LOCK = threading.Lock()


def keeper(data, start=True):
    """The one Keeper of a data folder in this process (the panel and brains.py share it)."""
    key = os.path.normcase(os.path.abspath(data))
    with _KEEPERS_LOCK:
        k = _KEEPERS.get(key)
        if k is None:
            k = _KEEPERS[key] = Keeper(data)
        return k.start() if start else k


def stop_keeper(data):
    """Stop this process's Keeper of a data folder (the panel hands the characters back to the service: two Keepers
    would be two writers of mind.json). True when there was one."""
    key = os.path.normcase(os.path.abspath(data))
    with _KEEPERS_LOCK:
        k = _KEEPERS.pop(key, None)
    if k is not None:
        k.stop.set()
        k.wake.set()
    return k is not None


def line_from_file(data, bid):
    """The agent's line from mind.json (when no Keeper runs in this process)."""
    st = ctl.read_json(os.path.join(data, "claudebots", str(bid), "brain", "mind.json"))
    if not st or time.time() - st.get("ts", 0) > 300:
        return ""
    return _from_file(data, bid, st).line()


def _from_file(data, bid, st):
    """A mind read from its mind.json (to show it, not to change it)."""
    m = Mind.__new__(Mind)
    m.st, m.situ, m.id, m.name = st, [tuple(x) for x in st.get("situ") or []], int(bid), st.get("name")
    m.activity, m.news = st.get("activity"), []
    board = _shared_json(os.path.join(data, "claudebots", "village.json")) or {}
    import village
    import worklines
    mem = ((board.get("members") or {}).get(str(bid)) or {})
    m.calling = village.calling(mem)
    m.line = worklines.line_of(data, bid, member=mem)
    m.entry = _entry(data, bid, shared=True) or {}
    m.data = data       # view() reads routine.json and the rest beside it (17.10: without it every card said «ещё считается»)
    m.dir = os.path.join(data, "claudebots", str(int(bid)), "brain")
    m.path = os.path.join(m.dir, "mind.json")
    return m


# ---- bonds between the bots: liking, friends, couples (MIND.md §14) ----
# Each mind keeps its own liking of the others (st["bond"], with its memories and chitchat: opinions()); what both sides
# share — couples and the asks between them — lies in claudebots/relations.json. Only the Keeper's thread writes it
# (it applies the agents' requests); news for the other side wait there in "tell" until the Keeper hands them on.

_BONDS_LOCK = threading.Lock()


def bonds_path(data):
    return os.path.join(data, "claudebots", "relations.json")


def bonds_load(data):
    st = ctl.read_json(bonds_path(data)) or {}
    st.setdefault("pairs", {})      # "3-4": {"state": couple|married|parted, "since": game hour, "t": time, "by": id}
    st.setdefault("asks", [])       # {"from": id, "to": id, "kind": court|marry, "text": …, "h": game hour, "t": time}
    st.setdefault("tell", [])       # for the other side: {"to": id, "msg": …, "mem": thought, "about": name, "bond": ±N}
    st.setdefault("log", [])        # [time, text]
    return st


def bonds_save(data, st):
    path = bonds_path(data)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    now = time.time()
    st["log"] = st["log"][-80:]
    st["asks"] = [a for a in st["asks"] if now - a.get("t", 0) < 3 * 86400]
    st["tell"] = [x for x in st["tell"] if now - x.get("t", 0) < 86400]
    jsonio.write(path, st, indent=1)


def pair_key(a, b):
    a, b = sorted((int(a), int(b)))
    return "%d-%d" % (a, b)


def partner_of(rel, bid):
    """The bot's partner (id) and how they are (couple, married), or (None, None)."""
    for k, p in (rel or {}).get("pairs", {}).items():
        if p.get("state") in ("couple", "married"):
            a, b = (int(x) for x in k.split("-"))
            if int(bid) in (a, b):
                return (b if a == int(bid) else a), p["state"]
    return None, None


def marriage_accept_problem(rel, me, other, ask):
    """An old proposal cannot revive a parted pair or override a later relationship."""
    pair = rel["pairs"].get(pair_key(me, other)) or {}
    if (pair.get("state") != "couple" or partner_of(rel, me)[0] != other
            or partner_of(rel, other)[0] != me
            or ask.get("h", -1) < pair.get("since", float("inf"))):
        return "предложение свадьбы устарело: отношения изменились, нужно новое предложение"
    return None


def chemistry(a, traits_a, b, traits_b):
    """How well two bots get on by nature, −1…1, the same every time: a seed of the pair plus their traits (same traits
    bring them closer, clashing ones apart: a chatterbox and a loner)."""
    import hashlib
    d = defs()["bonds"]["chemTraits"]
    seed = int(hashlib.md5(pair_key(a, b).encode()).hexdigest()[:8], 16) / float(0xFFFFFFFF)
    c = seed - 0.4                                   # mostly they get on a little; some pairs rub
    ta, tb = {canon_trait(t) for t in traits_a or ()}, {canon_trait(t) for t in traits_b or ()}
    c += d["same"] * len(ta & tb)
    for x, y, v in d["clash"] + d["match"]:
        if (x in ta and y in tb) or (y in ta and x in tb):
            c += v
    return round(max(-1.0, min(1.0, c)), 2)


def level_word(v, female_about=False):
    """The word for an opinion: друзья, приятели, не ладят, враги (or '')."""
    for edge, word in defs()["bonds"]["levels"]:
        if v >= edge:
            return word
    return ""


def can_court(me_entry, other_entry):
    """Whether these two could be a couple at all (by default a man and a woman)."""
    if not me_entry or not other_entry or int(me_entry["id"]) == int(other_entry["id"]):
        return False
    return defs()["bonds"]["romance"]["sameSex"] or bool(me_entry.get("female")) != bool(other_entry.get("female"))


def bond_check(data, bot, op, name):
    """What would stop this step of a romance, said at once to the agent (the Keeper applies it 10 s later): or None."""
    me, other = _entry(data, bot), _entry(data, name)
    if other is None or me is None or int(other["id"]) == int(me["id"]):
        return "нет такого соседа-бота: %s" % name
    rel = bonds_load(data)
    mine, _ = partner_of(rel, me["id"])
    pair = rel["pairs"].get(pair_key(me["id"], other["id"])) or {}
    asks = [a for a in rel["asks"] if a["from"] == int(other["id"]) and a["to"] == int(me["id"])]
    if op == "court":
        if not can_court(me, other):
            return "с %s — только дружба" % other.get("name")
        if mine is not None:
            return "вы уже пара" if mine == int(other["id"]) else "у тебя уже есть пара"
        if partner_of(rel, other["id"])[0] is not None:
            return "%s уже в паре" % other.get("name")
    if op in ("accept", "decline") and not asks:
        return "%s тебе ничего не предлагал(а)" % other.get("name")
    if op == "accept" and asks[-1]["kind"] == "marry":
        return marriage_accept_problem(rel, int(me["id"]), int(other["id"]), asks[-1])
    if op == "marry" and pair.get("state") != "couple":
        return "вы уже в браке" if pair.get("state") == "married" else "сначала станьте парой"
    if op == "marry" and any(a["from"] == int(me["id"]) and a["to"] == int(other["id"])
                              and a["kind"] == "marry" for a in rel["asks"]):
        return "предложение свадьбы уже передано — дождись ответа"
    if op == "part" and pair.get("state") not in ("couple", "married"):
        return "вы с %s не пара" % other.get("name")
    return None


def bonds_view(data):
    """For the panel and the CLI: the couples and the latest news of the bonds."""
    rel = bonds_load(data)
    names = {int(b["id"]): b.get("name") for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []}
    pairs = []
    for k, p in rel["pairs"].items():
        a, b = (int(x) for x in k.split("-"))
        pairs.append({"a": names.get(a, a), "b": names.get(b, b), "state": p.get("state"), "since": p.get("t")})
    asks = [{"from": names.get(x["from"], x["from"]), "to": names.get(x["to"], x["to"]), "kind": x["kind"], "text": x.get("text"), "t": x.get("t")}
            for x in rel["asks"]]
    return {"pairs": pairs, "asks": asks, "log": rel["log"][-12:]}


# ---- commands: ctl.py --bot N mind …, python bot.py mind … ----

_SHARED = {}        # path -> (mtime_ns, size, what it holds)


def _shared_json(path):
    """A file every resident's card reads (village.json, bots.json), parsed once while it stands unchanged (28.11, stage Г:
    «Тест-100», the panel's cards of 100 residents read each of them 100 times a poll). Only to read: the value is shared."""
    try:
        s = os.stat(path)
    except OSError:
        return None
    hit = _SHARED.get(path)
    if hit and hit[0] == s.st_mtime_ns and hit[1] == s.st_size:
        return hit[2]
    v = ctl.read_json(path)
    if v is not None:           # (a file being replaced just then: read again next time, not kept as empty)
        _SHARED[path] = (s.st_mtime_ns, s.st_size, v)
    return v


def _entry(data, bot, shared=False):
    """The resident's record in bots.json. shared: from the parsed file the cards share (_shared_json), not to be changed."""
    path = os.path.join(data, "claudebots", "bots.json")
    d = (_shared_json(path) if shared else ctl.read_json(path)) or {}
    for b in d.get("bots") or []:
        if str(b["id"]) == str(bot) or (b.get("name") or "").lower() == str(bot).lower():
            return b
    return None


def _send(data, bid, req):
    path = os.path.join(data, "claudebots", str(bid), "brain", "mind-in.jsonl")
    jsonio.append_line(path, req)
    st = ctl.read_json(os.path.join(data, "claudebots", str(bid), "brain", "mind.json")) or {}
    if time.time() - st.get("ts", 0) > 60:          # no Keeper is looking (the panel is down): applied right here
        e = _entry(data, bid)
        if e:
            Mind(data, e).update(Keeper(data).world([e]))
        return "принято"
    return "принято (характер учтёт за 10 с)"


def _kv(args):
    kv, words = {}, []
    for a in args:
        if "=" in a and not a.startswith("'"):
            k, v = a.split("=", 1)
            kv[k] = v
        else:
            words.append(a)
    return kv, " ".join(words).strip().strip("'\"")


def _span(v):
    m = re.match(r"^(\d{1,2})-(\d{1,2})$", v or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 24:
        raise ValueError("часы как 22-6")
    return [int(m.group(1)), int(m.group(2)) % 24]


def show(data, bid):
    e = _entry(data, bid)
    st = ctl.read_json(os.path.join(data, "claudebots", str(e["id"] if e else bid), "brain", "mind.json"))
    if not st:
        return "характера ещё нет (панель его заведёт за 10 с)"
    m = _from_file(data, e["id"] if e else bid, st)
    out = [m.line()]
    for i, t in enumerate(m.thoughts(), 1):
        out.append("  %2d. %+5.1f %s%s" % (i, t[1], t[0], " (ещё %.0f ч)" % t[2] if t[2] is not None else ""))
    s = m.schedule()
    out.append("расписание: " + ", ".join("%s %s–%s" % (SLOT_NAMES[k], hhmm(v[0]), hhmm(v[1])) for k, v in s.items()) + ", остальное — любое")
    op = m.opinions()
    if op:
        out.append("мнения: " + ", ".join("%s %+g" % kv for kv in sorted(op.items(), key=lambda kv: -abs(kv[1]))))
    if st.get("log"):
        out.append("недавно: " + "; ".join(x[1] for x in st["log"][-4:]))
    return "\n".join(out)


def cli(args, bot, data):
    """`mind` for an agent (CLAUDEBOT_ID_PREFIX a) or the admin."""
    agent = os.environ.get("CLAUDEBOT_ID_PREFIX") == "a"
    who = "agent" if agent else "admin"
    if not enabled(data):
        print("характер выключен (нет claudebots/minds-on)")
        return 1
    if not args or args[0] in ("show", "how"):
        print(show(data, bot))
        return 0
    verb, rest = args[0], args[1:]
    kv, text = _kv(rest)
    try:
        if verb == "feel":
            if not text:
                print("нужно: mind feel '<что чувствую>' mood=±N [days=N] [about=Имя]")
                return 1
            print(_send(data, bot, {"op": "feel", "text": text, "mood": float(kv.get("mood", 0)), "days": float(kv.get("days", 1)),
                                    "about": kv.get("about"), "src": who}))
            return 0
        if verb == "like":
            name = (rest[0] if rest else "").strip()
            vals = [a for a in rest[1:] if re.match(r"^[+-]?\d+(\.\d+)?$", a)]
            if not name or not vals:
                print("нужно: mind like Имя ±N '<за что>'")
                return 1
            why = " ".join(a for a in rest[1:] if a not in vals).strip("'\"")
            print(_send(data, bot, {"op": "like", "about": name, "v": float(vals[0]), "why": why, "src": who}))
            return 0
        if verb == "schedule":
            if text in ("default", "сброс", "по умолчанию") or not kv:
                print(_send(data, bot, {"op": "schedule", "sched": None, "src": who}))
                return 0
            sched = {}
            for k, name in (("sleep", "sleep"), ("joy", "joy"), ("work", "work")):
                if kv.get(k):
                    sched[name] = _span(kv[k])
            print(_send(data, bot, {"op": "schedule", "sched": sched, "src": who}))
            return 0
        if verb == "work":
            # (12.11: the priorities of kinds of work are gone since 17.10 — the routine does not read them, routine.py
            # «pick = None»; the command only says so)
            print("приоритетов работ нет: распорядок идёт своим ходом, что важнее — решаешь ты (приказы телу, план, хочу)")
            return 1
        if verb in ("court", "accept", "decline", "marry", "part"):
            name = (rest[0] if rest else "").strip().strip("'\"")
            words = " ".join(rest[1:]).strip().strip("'\"")
            if not name:
                print("нужно: mind %s Имя ['слова']" % verb)
                return 1
            why = bond_check(data, bot, verb, name)
            if why:
                print("нельзя: %s" % why)
                return 1
            print(_send(data, bot, {"op": verb, "about": name, "text": words, "src": who}))
            return 0
        if verb == "bonds":
            v = bonds_view(data)
            print("пары: " + (", ".join("%s и %s (%s)" % (p["a"], p["b"], {"couple": "пара", "married": "в браке", "parted": "расстались"}.get(p["state"], p["state"]))
                                         for p in v["pairs"]) or "нет"))
            for a in v["asks"]:
                print("  ждёт ответа: %s → %s (%s) %s" % (a["from"], a["to"], {"court": "симпатия", "marry": "свадьба"}.get(a["kind"]), a.get("text") or ""))
            for t, text in v["log"][-6:]:
                print("  %s %s" % (time.strftime("%d.%m %H:%M", time.localtime(t)), text))
            return 0
        if verb in ("trait", "thought", "debug", "reset") and agent:
            print("это меняет только админ")
            return 1
        if verb == "trait":
            if len(rest) < 2 or rest[0] not in ("add", "rm"):
                print("черты: " + ", ".join(known_traits()))
                return 1
            names = [x.strip() for x in " ".join(rest[1:]).split(",")]
            bad = [x for x in names if canon_trait(x) not in known_traits()]
            if bad and rest[0] == "add":
                print("нет таких черт: %s; есть: %s" % (", ".join(bad), ", ".join(known_traits())))
                return 1
            print(_send(data, bot, {"op": "trait", rest[0]: names, "src": who}))
            return 0
        if verb == "thought" and rest[:1] == ["rm"] and len(rest) > 1:
            print(_send(data, bot, {"op": "forget", "n": int(rest[1]), "src": who}))
            return 0
        if verb == "debug":
            req = {"op": "debug", "src": who}
            for k in ("mood", "rest", "joy"):
                if k in kv:
                    req[k] = float(kv[k])
            print(_send(data, bot, req))
            return 0
        if verb == "reset":
            print(_send(data, bot, {"op": "reset", "src": who}))
            return 0
    except ValueError as ex:
        print("нельзя: %s" % ex)
        return 1
    print("mind: show | feel '<что>' mood=±N [days=] [about=] | like Имя ±N '<за что>' | schedule sleep=22-6 joy=19-22 work=6-19"
          " | work [вид=0..4 …|reset] | court|accept|decline|marry|part Имя ['слова'] | bonds"
          + ("" if agent else " | trait add|rm <черта> | thought rm <N> | debug mood= rest= joy= | reset"))
    return 1


# ---- a check: all of a bot's events replayed into a clean mind ----

def replay(data, bot, out_dir=None, verbose=True):
    """Feeds every event of a bot into a fresh mind in a scratch folder, stepping the game clock by the events' real
    times (1 real second = 1/120 game hour, as cal.speed 30) and the activity by its tasks' starts and ends."""
    import tempfile
    e = _entry(data, bot)
    if e is None:
        raise SystemExit("нет бота %s" % bot)
    out_dir = out_dir or tempfile.mkdtemp(prefix="mind-replay-")
    m = Mind.__new__(Mind)
    m.data, m.entry, m.id, m.name = data, e, int(e["id"]), e.get("name")
    m.dir = out_dir
    m.path = os.path.join(out_dir, "mind.json")
    m.inbox = os.path.join(out_dir, "mind-in.jsonl")
    m.events_path = os.path.join(data, *e["events"].split("/"))
    m.st, m.news, m.situ, m.activity = {"off": 0}, [], [], "idle"
    m._fresh()
    events, _ = ctl.read_events(m.events_path, 0)
    world = Keeper(data).world([b for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots", [])])
    # The game clock: the state's date now, back by the real seconds (time stood while the server was down: gaps > 10 min count 10 min).
    s = ctl.read_json(os.path.join(data, *e["state"].split("/"))) or {}
    h_end = game_hours(s.get("date"), world.get("dpm", 9)) or 5000.0
    gaps = 0.0
    for a, b2 in zip(events, events[1:]):
        gaps += min(600.0, max(0.0, b2.get("t", 0) - a.get("t", 0)))
    h = h_end - gaps / 120.0
    running = {}
    last_t = events[0].get("t", 0) if events else 0
    marks, day_mark = [], None
    for ev in events:
        t = ev.get("t", last_t)
        dt = min(600.0, max(0.0, t - last_t)) / 120.0
        last_t = t
        h += dt
        m.st["h"] = h
        m.activity = "idle"
        if running:
            verb = list(running.values())[-1]
            m.activity = activity({"task": verb})
        m._needs({"sat": None}, dt)
        msg = ev.get("msg") or ""
        sat = re.search(r"saturation (\d+)/(\d+)", msg)
        if sat:
            m.st["needs"]["food"] = int(sat.group(1)) / float(sat.group(2))
        if ev.get("type") == "task":
            if ev.get("state") in ("accepted", "started"):
                running[ev.get("id")] = ev.get("do") or ""
            elif ev.get("state") in ("done", "failed", "stopped", "rejected", "ok"):
                running.pop(ev.get("id"), None)
        m.on_event(ev, h, world)
        m._idle_clock(dt)
        m.situ = m._situational(None, world, h)
        m._expire(h)
        m._mood(dt)
        m._nudges(dt)
        day = int(h // 6)
        if day != day_mark:
            day_mark = day
            marks.append("%s  %s" % (time.strftime("%m-%d %H:%M", time.localtime(t)), m.line()))
    m.save()
    if verbose:
        print("\n".join(marks[-40:]))
        print("\n" + show_from(m))
    return m


def show_from(m):
    out = [m.line()]
    for i, t in enumerate(m.thoughts(), 1):
        out.append("  %2d. %+5.1f %s%s" % (i, t[1], t[0], " (ещё %.0f ч)" % t[2] if t[2] is not None else ""))
    op = m.opinions()
    if op:
        out.append("мнения: " + ", ".join("%s %+g" % kv for kv in op.items()))
    return "\n".join(out)


def main(argv):
    data = ctl.data_path()
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    if not argv or argv[0] == "show":
        ids = argv[1:] or [str(b["id"]) for b in (ctl.read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots", [])]
        for bid in ids:
            print("== %s" % bid)
            print(show(data, bid))
        return 0
    if argv[0] == "replay":
        out = None
        if "--out" in argv:
            i = argv.index("--out")
            out = argv[i + 1]
            del argv[i:i + 2]
        replay(data, argv[1], out)
        return 0
    if argv[0] == "run":
        k = Keeper(data)
        while True:
            k.poll()
            time.sleep(TICK)
    print(__doc__)
    return 1


def nodes(ctx, rt=None):
    """(importance, Deed) of the resident's character for the life's sorter (lifetree), a soul's too; nothing when the
    characters are off here (claudebots/minds-on) or it has none."""
    try:
        import routine
        m = routine.mind_of(ctx)
    except Exception:      # noqa: BLE001
        return
    if m is None:
        return
    yield from m.nodes(ctx, routine.Deed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
