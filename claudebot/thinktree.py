"""Дерево мыслей (think tree). Checks read the world without the model. Reactions handle what the checks find:
- the routine (routine.py, farmyard.py, courier.py) and the mod do the work and the everyday choices themselves;
- the CHECKS of this file (and of the areas' handles_*.py) look every half minute at what lies in the files — offers of
  the neighbours, promises, wants, the bot's own profiles — and notice a FORK where a mind is wanted: a deal, a promise,
  a choice of what to make;
- a check's REACTION is a question to the bot's agent, «[дерево] …», with the handles (ниточки) that answer it; or,
  for a check marked react="auto", the code's own answer (a handle or a skill run at once, no model).
The agent sees and pulls its own tree: `bot.py tree` (what is checked, what fired), `tree off <check>` (not woken by it),
`tree on <check>`, `tree now` (what would fire now, without waking anyone).

A check: @check(name, title, who=..., react="ask"|"auto", cooldown=minutes, prio=…) on `def f(view)` that returns None
or Finding(text, key, options, auto). `key` names the very thing seen (an offer's quote, a promise's id): the same thing
is not asked about twice in a day. At most HOURLY tree questions an hour per bot (the model's limits are shared).
"""
import copy
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctl  # noqa: E402
import jsonio  # noqa: E402

CHECKS = {}
HOURLY = 4                  # tree questions per bot per hour, at most
SAME_KEY_HOURS = 24         # the same thing seen again is not asked about within this time
LOOK_EVERY = 30             # seconds between looks (brains.py calls take() on every poll)


class Finding:
    def __init__(self, text, key=None, options=(), auto=None):
        self.text, self.key, self.options, self.auto = text, key, list(options), auto


def check(name, title, who="all", react="ask", cooldown=60, prio=5):
    def deco(func):
        CHECKS[name] = dict(name=name, title=title, who=tuple(who) if isinstance(who, (list, tuple, set)) else (who,),
                            react=react, cooldown=cooldown, prio=prio, func=func, area=func.__module__)
        return func
    return deco


def load():
    import handles
    handles.load()          # the areas' modules register their checks as they load


# ---- what a check sees ----

class View:
    """A bot's world as files tell it, read lazily once per look."""

    def __init__(self, data, bot, mem=None):
        self.data, self.bot = data, int(bot)
        self._c = {}
        self.mem = mem if mem is not None else memory(data, bot)    # the tree's memory: a check may keep notes in it
        self.dirty = False

    def _get(self, k, f):
        if k not in self._c:
            try:
                self._c[k] = f()
            except Exception:      # noqa: BLE001 — a missing file is "nothing seen"
                self._c[k] = None
        return self._c[k]

    @property
    def entries(self):
        return self._get("entries", lambda: ctl.read_json(os.path.join(self.data, "claudebots", "bots.json")).get("bots", []))

    def entry(self, bot=None):
        bot = self.bot if bot is None else int(bot)
        return next((b for b in self.entries or [] if b["id"] == bot), {"id": bot, "name": str(bot)})

    @property
    def name(self):
        return self.entry().get("name") or str(self.bot)

    def state(self, bot=None):
        e = self.entry(bot)
        path = e.get("state") or "claudebots/%d/state.json" % e["id"]
        return self._get("state%d" % e["id"], lambda: ctl.read_json(os.path.join(self.data, *path.split("/"))) or {})

    @property
    def board(self):
        return self._get("board", lambda: ctl.read_json(os.path.join(self.data, "claudebots", "village.json")) or {})

    @property
    def member(self):
        return (self.board.get("members") or {}).get(str(self.bot)) or {}

    @property
    def village(self):
        vid = self.member.get("village")
        return next((v for v in self.board.get("villages") or [] if v.get("id") == vid), None)

    @property
    def bag(self):
        """{code: n} of the bag, the packs and the hands."""
        def read():
            b = self.state().get("bot") or {}
            out = {}
            for i in (b.get("bag") or []) + (b.get("packs") or []):
                if isinstance(i, dict) and i.get("code"):
                    out[i["code"]] = out.get(i["code"], 0) + int(i.get("n", 1))
            from carried import hand_stack
            for h in ("right", "left"):
                v = hand_stack((b.get("hands") or {}).get(h))
                if v:
                    out[v["code"]] = out.get(v["code"], 0) + int(v.get("n", 1))
            return out
        return self._get("bag", read) or {}

    def has(self, part):
        return sum(n for c, n in self.bag.items() if part.lstrip("=") == c or (not part.startswith("=") and part in c))

    @property
    def todo(self):
        return self._get("todo", lambda: ctl.read_json(os.path.join(self.data, "claudebots", str(self.bot), "brain", "todo.json")) or [])

    @property
    def mind(self):
        return self._get("mind", lambda: ctl.read_json(os.path.join(self.data, "claudebots", str(self.bot), "brain", "mind.json")) or {})

    def offers(self):
        """[(seller entry, offer)] of the other bots, from their state."""
        out = []
        for e in self.entries or []:
            if e["id"] == self.bot:
                continue
            for o in ((self.state(e["id"]).get("trade") or {}).get("offers") or []):
                out.append((e, o))
        return out

    @property
    def my_offers(self):
        return (self.state().get("trade") or {}).get("offers") or []


# ---- a bot's tree: what fired, what it muted ----

def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "tree.json")


def memory(data, bot):
    m = ctl.read_json(_path(data, bot)) or {}
    for k in ("fired", "keys", "last"):
        m.setdefault(k, {})
    m.setdefault("muted", [])
    m.setdefault("asked", [])
    return m


def save(data, bot, m):
    jsonio.write(_path(data, bot), m, indent=1)


def mine(view):
    import handles
    board = view.board
    entry = view.entry()
    return sorted((c for c in CHECKS.values() if handles.fits(dict(who=c["who"]), entry, board)), key=lambda c: -c["prio"])


def evaluate(data, bot, now=None, dry=False):
    """The checks of this bot that fire now: [(check, finding)]; recorded unless dry."""
    load()
    now = now or time.time()
    m = memory(data, bot)
    view = View(data, bot, m)
    told = None                         # the same checks' eyes when words are made of what it knows (made at need)
    m["asked"] = [t for t in m["asked"] if now - t < 3600]
    out = []
    for c in mine(view):
        if c["name"] in m["muted"]:
            continue
        if now - m["fired"].get(c["name"], 0) < c["cooldown"] * 60:
            continue
        try:
            f = c["func"](view)         # whether there is anything to decide at all: by the census, as the body sees it
            if f is not None:
                # What it is told and offered: by what it knows of the stores (22.11, storeknow.py) — a need that is
                # none by its knowledge wakes nobody, a need that is none by the census neither.
                import storeknow
                if told is None:
                    told = View(data, bot, copy.deepcopy(m))
                with storeknow.words(data, bot):
                    f = c["func"](told)
        except Exception as ex:      # noqa: BLE001 — one broken check must not stop the tree
            f = None
            m.setdefault("errors", {})[c["name"]] = "%s: %s" % (type(ex).__name__, ex)
        if f is None:
            continue
        if isinstance(f, str):
            f = Finding(f)
        seen = m["keys"].get(c["name"]) or {}
        if f.key is not None and now - seen.get(str(f.key), 0) < SAME_KEY_HOURS * 3600:
            continue
        if c["react"] == "ask" and len(m["asked"]) + sum(1 for x, _ in out if x["react"] == "ask") >= HOURLY:
            break
        out.append((c, f))
    if not dry and out:
        for c, f in out:
            m["fired"][c["name"]] = now
            if f.key is not None:
                keys = m["keys"].setdefault(c["name"], {})
                keys[str(f.key)] = now
                for k in [k for k, t in keys.items() if now - t > SAME_KEY_HOURS * 3600]:
                    del keys[k]
            m["last"][c["name"]] = [now, f.text[:300]]
            if c["react"] == "ask":
                m["asked"].append(now)
        save(data, bot, m)
    elif not dry and (view.dirty or m.get("errors")):
        save(data, bot, m)
    return out


def take(data, bot, now=None):
    """Events for the bot's agent (brains.py): one per question; auto reactions run here, at once."""
    out = []
    for c, f in evaluate(data, bot, now):
        if c["react"] == "auto" and f.auto:
            _run(data, bot, f.auto)
            continue
        opts = (" Варианты: " + "; ".join(f.options) + ".") if f.options else ""
        out.append({"type": "tree", "check": c["name"], "t": time.time(),
                    "msg": "%s: %s%s Не нужно — промолчи." % (c["title"], f.text, opts)})
    return out


def _run(data, bot, argv):
    """A reaction of the code itself: a handle or a skill for this bot, as the routine runs its orders (own process)."""
    env = dict(os.environ, CLAUDEBOT_DATA=data, CLAUDEBOT_BOT=str(bot), CLAUDEBOT_ID_PREFIX="t")
    try:
        subprocess.run([sys.executable, os.path.join(HERE, "ctl.py")] + [str(a) for a in argv], env=env, timeout=60,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


# ---- the agent's view: bot.py tree ----

def cli(args, bot=None, data=None):
    data = data or ctl.data_path()
    bot = int(bot or ctl.bot_entry()["id"])
    load()
    m = memory(data, bot)
    verb = args[0] if args else "show"
    if verb in ("off", "on") and len(args) > 1:
        name = args[1]
        if name not in CHECKS:
            print("нет такой проверки: %s (python bot.py tree)" % name)
            return 1
        muted = set(m["muted"])
        (muted.add if verb == "off" else muted.discard)(name)
        m["muted"] = sorted(muted)
        save(data, bot, m)
        print("проверка %s %s" % (name, "больше не будит" if verb == "off" else "снова будит"))
        return 0
    if verb == "now":
        found = evaluate(data, bot, dry=True)
        print("\n".join("%s — %s" % (c["name"], f.text) for c, f in found) or "сейчас ничего не срабатывает")
        return 0
    view = View(data, bot)
    now = time.time()
    lines = []
    for c in mine(view):
        last = m["last"].get(c["name"])
        when = " (было %d мин назад: %s)" % ((now - last[0]) // 60, last[1][:80]) if last else ""
        mark = "выкл" if c["name"] in m["muted"] else ("сам" if c["react"] == "auto" else "будит")
        lines.append("- %s [%s] — %s%s" % (c["name"], mark, c["title"], when))
    print("\n".join(lines) or "проверок для тебя нет")
    return 0


# ---- the general checks (the areas add theirs in handles_*.py) ----

def _courier_on(view):
    """The resident is on a courier's errand (courier.profile: its courier.json and an errand; no roles since 28.11)."""
    try:
        import courier
        return bool(courier.profile(view.data, view.bot))
    except Exception:      # noqa: BLE001
        return False


def _buy_hint(view, seller, o):
    """How this bot can take the offer: in person nearby; through a trip (the courier, the seller in another place:
    11.10 Клод tried `come` to Гордей three times, the village lies beyond a translocator); else by word."""
    import handles
    name = seller.get("name")
    mine = view.state().get("bot") or {}
    theirs = view.state(seller["id"]).get("bot") or {}
    board = view.board.get("members") or {}
    same_place = (board.get(str(view.bot)) or {}).get("village") == (board.get(str(seller["id"])) or {}).get("village")
    far = not (mine.get("pos") and theirs.get("pos")) or (
        (mine["pos"][0] - theirs["pos"][0]) ** 2 + (mine["pos"][2] - theirs["pos"][2]) ** 2) > 200 ** 2
    if not same_place or far:
        g = o.get("give") or {}
        price = sum(int(p.get("n") or 0) for p in o.get("price") or [])
        if handles.find("trip") and _courier_on(view):
            return "trip buy %s %s:%s price=%d, потом courier market (рейс через портал)" % (
                name, str(g.get("what") or "").lstrip("="), g.get("n", 1), price)
        return "далеко: договорись словами (tell player=%s '…') или попроси связного деревни, если он есть (board)" % name
    if handles.find("buy"):
        return "buy %s %s (подойди к продавцу на 4 м)" % (name, o.get("id"))
    return "trade act=buy player=%s item=%s quote=%s (подойди на 4 м)" % (name, o.get("id"), o.get("quote"))


def _goods(o):
    g = o.get("give") or {}
    price = ", ".join("%s %s" % (p.get("n"), p.get("name") or p.get("what")) for p in o.get("price") or []) or "даром"
    return "%s ×%s за %s" % (str(g.get("what") or "?").lstrip("="), g.get("n", 1), price)


@check("offer", "Тебе предлагают", prio=8)
def c_offer(view):
    """Another bot published an offer for this bot by name, or for a thing this bot asked for on the board."""
    wants = [w for w in ((view.village or {}).get("wants") or []) if w.get("for") == view.bot]
    for seller, o in view.offers():
        if not o.get("give") or o.get("task"):
            continue
        what = str((o.get("give") or {}).get("what") or "").lstrip("=")
        named = str(o.get("buyer") or "").lower() == view.name.lower()
        asked = any(w.get("item") and (w["item"] in what or what in w["item"]) for w in wants)
        if o.get("buyer") and not named:
            continue
        if named or asked:
            return Finding("%s предлагает %s%s — «%s»" % (seller.get("name"), _goods(o), " (это для тебя)" if named else "",
                                                          str(o.get("text") or "")[:120]),
                           key="%s:%s:%s" % (seller["id"], o.get("id"), o.get("quote")),
                           options=["купить: " + _buy_hint(view, seller, o), "ответить: tell player=%s '…'" % seller.get("name")])
    return None


@check("promise", "Обещание висит", cooldown=90, prio=6)
def c_promise(view):
    """A promise of the bot's list of errands (todo) older than two hours: do it or take it off with a reason."""
    now = time.time()
    old = [t for t in view.todo if now - float(t.get("t") or now) > 2 * 3600]
    if not old:
        return None
    t = min(old, key=lambda t: float(t.get("t") or now))
    return Finding("«%s»%s — %d ч назад" % (str(t.get("text"))[:160], (" (для %s)" % t["for"]) if t.get("for") else "",
                                            (now - float(t["t"])) // 3600),
                   key=t.get("id"), options=["сделать (умение или ниточка)", "снять: todo done %s '<почему>'" % t.get("id")])


@check("stale-offer", "Твоё предложение висит", cooldown=120, prio=3)
def c_stale_offer(view):
    """The bot's own offer nobody took for three hours: keep it, change the price or take it off."""
    now = time.time()
    seen = view.mem.setdefault("offerSeen", {})
    live = {o.get("quote") for o in view.my_offers}
    for q in [q for q in seen if q not in live]:
        del seen[q]
        view.dirty = True
    for o in view.my_offers:
        first = seen.get(o.get("quote"))
        if first is None:
            seen[o.get("quote")] = now
            view.dirty = True
            continue
        if now - first > 3 * 3600:
            import handles
            take_off = "unsell %s" % o.get("id") if handles.find("unsell") else "trade list=offer act=del item=%s" % o.get("id")
            return Finding("%s (%s) — %s, никто не взял уже %d ч" % (o.get("id"), _goods(o), ("для " + o["buyer"]) if o.get("buyer") else "для всех",
                                                                     (now - first) // 3600),
                           key=o.get("quote"), options=["оставить как есть", "снять: " + take_off, "напомнить покупателю (tell)"])
    return None
