"""Part of routine.py (stage Д3, 28.11): base: the bot's mind, Deed and Ctx, the playbook plan(), paths, quarry, plaza, survey, gives.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def mind_of(ctx):
    """The bot's character (mind.py, MIND.md) when this process keeps one: its schedule and the deeds of its needs (a nap
    when tired, an hour by the fire for leisure). None: the routine lives by its own hours, as before."""
    try:
        import mind
        if not mind.enabled(ctx.data):          # claudebots/minds-on: characters are switched on in this folder
            return None
        return mind.keeper(ctx.data, start=False).minds.get(ctx.id)
    except Exception:      # noqa: BLE001
        return None


def deed_where():
    """The playbook's functions a deed is made in, innermost first, up to plan(): its kind of work comes from them
    (mind.work_kind: a log taken from the store inside hut() is building, inside carpenter() it is the forest's)."""
    out = []
    f = sys._getframe(2)                        # 0 this, 1 Deed.__init__, 2 the function that made it
    while f is not None and len(out) < 12:
        if f.f_code.co_name == "plan":
            break
        if f.f_globals.get("__name__") == __name__:
            out.append(f.f_code.co_name)
        f = f.f_back
    return out


PREFIX = "r"                    # ids of the routine's orders
TICK = 5                        # seconds between looks while the bot is free
FAILS_TO_ASK = 2                # a deed that failed this many times in a row is set aside and the agent is told
SET_ASIDE = 45 * 60
SCOUT_ASIDE = 60                # a failed step of a soul's scouting or deep mine waits at most this (Routine._scout_aside)


def reason_of(msg, n=300):
    """The mod's answer without what the bot carries («; in hand …; bag: …»): cut at 300 characters, the bag's list hid
    the reason itself (12.10 the coop: «door: the doorway … is not clear (leaves-grown4-birch)» came after it)."""
    m = re.sub(r";?\s*in hand [^;|]*", "", msg or "")
    m = re.sub(r";?\s*bag: [^|]*", "", m)
    return re.sub(r"\s+", " ", m).strip()[:n]
JOB_TIMEOUT = 30 * 60           # a job whose end never came is forgotten after this
# An order given while the server lay or stopped (the mod's word at its start, ctl.send's refusal): no failure (e392)
SERVER_DOWN = re.compile(r"dropped: the order came while the server was down|сервер не отвечает")
ASKS_PER_HOUR = 12             # the agent is woken by the routine at most this often (11.11: «расширить лимит
                                # в 3 раза» — «агенту не сказано (лимит)» in the test of Демонград; was 4)
# A resident with nothing in its playbook wakes its agent at most this often. Since the common board (commonboard.py) is
# the playbook's end, nothing there means the board is empty too (20.10: «пустой распорядок не ждёт 20 минут»).
IDLE_ASK = 5 * 60
NIGHT = (22, 5)                 # game hours: only quick deeds (gives, crafting) at night

STAGES = {1: "Каменные инструменты", 2: "Запасы и огонь", 3: "Хижины", 4: "Порядок и ремёсла", 5: "Обжитая деревня"}
# Tools the crafter makes, in this order: (tool, for whom — the line its neighbour works at). Stage 1 waits for a knife in
# every resident's bag, so the miner and a resident at no line (17.10 Смоляной Бор) get one too — else a new village never
# got past it.
TOOL_PLAN = [("knife", "M"), ("axe", "C"), ("knife", "S"), ("knife", "C"), ("axe", "M"), ("shovel", "M"), ("hoe", "S"),
             ("shovel", "C"), ("axe", "W"), ("knife", "W"), ("knife", "N"), ("knife", None)]
# The routine's own drafts (no answer from the builder in DESIGN_WAIT, or three drafts rejected): the parts the
# residents can make now — a gable or a shed roof is slopes, halves and a ridge, all from hay bales (a hip roof's corners
# take thatch cut from roofing: only when the style asks for it); plank doors and beams take a saw. Before 12.11 the
# same for every village (door=crude, beams=none, chimney=none, a gable): now by the style, the tools and the seed of the
# village and the resident (draft_opts).
HUT_OPTS = ["door=crude", "beams=none", "chimney=none", "roofshape=gable"]
# The storehouse: empty inside (the player, 10.10: «first the building, then fill it»), else as the huts.
STORE_OPTS = ["stores=none", "door=crude", "beams=none", "chimney=none", "roofshape=gable"]
HUT_SIZES = [(5, 6), (6, 5), (5, 5), (6, 6), (5, 7), (7, 5)]
STORE_SIZES = [(7, 6), (6, 7), (7, 7), (8, 6)]


def draft_seed(ctx, target):
    """The seed of the routine's own draft of a building: by the village (its centre: two worlds' «village 1» differ)
    and whom or what it is for (12.11: was 100 + the resident, 77 the storehouse, 300 + a project — the same houses in
    every village)."""
    import zlib
    c = (ctx.hut_center(target if str(target).isdigit() else None) if hasattr(ctx, "hut_center") else None) \
        or (ctx.center() if hasattr(ctx, "center") else None) or [0, 0]
    return zlib.crc32(("%d,%d|%s|%s" % (int(c[0]), int(c[-1]), getattr(ctx, "vid", None), target)).encode()) % 100000


def draft_opts(ctx, target, kind, sized=True):
    """The routine's own draft's options (construct): within what the village can build now and its style — the door
    of planks and beams with a saw in the village (and its wood chosen), else a crude door and none; the roof's shape the
    style's, else a gable or a shed by the seed (hip and flat only when the style says); the walls' height the style's;
    the size by the seed (sized: huts and the storehouse; a project keeps its own). Stable for the same village, target
    and tools — a change redraws only a building not begun (hut())."""
    import random
    st = (getattr(ctx, "view", None) or {}).get("style") or {}
    rng = random.Random(draft_seed(ctx, target))
    saw = any(ctx.has("saw", r) for r in ctx.residents()) if hasattr(ctx, "residents") else False
    wood = ctx.wood() if wood_decided(ctx) else ""
    opts = []
    if kind == "storehouse":
        opts.append("stores=none")
    opts.append("door=solid:%s" % wood if saw and wood else "door=crude")
    opts.append("beams=%s" % (rng.choice(["plates", "none"]) if saw and wood else "none"))
    stone = any(stylework_kind(st.get(p)) == "cobble" for p in ("walls", "foundation"))
    opts.append("chimney=%s" % (rng.choice(["yes", "none"]) if stone and kind != "storehouse" else "none"))
    shape = st.get("roofShape") if st.get("roofShape") in ("gable", "shed", "hip", "flat") else rng.choice(["gable", "gable", "shed"])
    opts.append("roofshape=" + shape)
    if st.get("height"):
        opts.append("height=%d" % max(2, min(3 if kind == "hut" else 5, int(st["height"]))))
    if sized:
        w, d = rng.choice(HUT_SIZES if kind == "hut" else STORE_SIZES)
        opts.append("size=%d,%d" % (w, d))
    return opts


def stylework_kind(p):
    """A style part's kind ({"kind": "cobble", ...}, "cobble:andesite", a code) — stylework._kind."""
    import stylework
    return stylework._kind(p)
# What is food in a bag (forage picks only the mushrooms that do no harm; these few never are).
FOOD = items.FOOD_READY       # (the pattern lives in items.py: stocks.READY_FOOD is the same one)

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


def norm(code):
    """A code without its turning (as macros.norm: the bag holds one turn of a piece, a plan wants another)."""
    if (code or "").startswith("daubraw"):
        return "daubraw"                    # raw daub of any colour (its sand's)
    code = re.sub(r"((?:fence|wattle)gate-[a-z]+)-[nw]-", r"\1-n-", code or "")      # a gate either way is the same thing in the bag
    return re.sub(r"-(north|east|south|west|ud|ns|we|up|down|free|snow\d?)(?=-|$)", "", code)


def stocks_knower(data):
    """(data, bot, view) while words are made for a resident of this data (stocks.knower), else None."""
    try:
        import stocks
        return stocks.knower(data)
    except Exception:      # noqa: BLE001
        return None


def tool_rx(kind):
    return r"^%s-" % kind


# Places a worn bag adds (wearable/bag/*.json quantitySlots): a reed basket 3, a backpack 6 (sturdy 8), a hunter's 4…
BAG_SLOTS = [("basket-", 3), ("backpack-normal", 6), ("backpack-sturdy", 8), ("hunterbackpack", 4), ("linensack", 5),
             ("miningbagsturdy", 14), ("miningbag", 12)]


def bag_slots(code):
    """Places one worn bag adds: by the longest prefix of BAG_SLOTS that fits (12.10: a miningbagsturdy was counted as a
    miningbag too, 14 + 12)."""
    c = str(code or "").split(":")[-1]
    fits = [(len(pre), n) for pre, n in BAG_SLOTS if c.startswith(pre)]
    return max(fits)[1] if fits else 0


class Deed:
    """One step of the routine: a skill or an order of the mod (argv for ctl.py), or a small change of the board (fn)."""

    def __init__(self, key, label, argv=None, fn=None, night=False, done=None, ok=None, quiet=False, hold=None, fail=None,
                 claim=False, fine=None):
        self.key, self.label, self.argv, self.fn, self.night, self.done = key, label, argv, fn, night, done
        # A failure of the mod that is the deed's plain answer (a look over the beds: «nothing ripe»): done, not failed
        # (13.10 Ждана's harvest looks counted as failures, and the third in a row set the harvest aside for hours).
        self.fine = fine
        self.claim = claim          # a common deed of the village: while one resident does it, the others leave it
        self.fail = fail            # what to do when it fails (a store found empty: the land next time)
        self.hold = hold            # a bot that waits for this deed (the one a thing is given to: it stands still)
        self.ok = ok                # a pattern its result must show to count as done (else: nothing came of it)
        self.quiet = quiet          # its failures are set aside without waking the agent (foraging an empty spot)
        self.where = deed_where()   # the playbook's functions it was made in (its kind of work, mind.py)


class Ctx:
    """What one look of the routine sees: the board of the bot's village, the residents and their state files."""

    def __init__(self, data, bot, entries):
        self.data, self.id = data, int(bot)
        self.entries = {int(e["id"]): e for e in entries}
        self.board = village.load(data)
        self.vid = village.place_of(self.board, self.id)
        self.v = village.village_of(self.board, self.vid)
        self.view = village.view(self.board, bot=self.id)
        self.members = self.view["members"]
        self._states = {}
        self.rt = None                  # the routine looking (its flags)

    # ---- the bots ----

    def state(self, bid=None):
        bid = int(bid or self.id)
        if bid not in self._states:
            e = self.entries.get(bid)
            self._states[bid] = ctl.read_json(os.path.join(self.data, *e["state"].split("/"))) if e else {}
        s = self._states[bid] or {}
        # Words for a resident (storeknow.words): another's bag is out of sight — its hands, its gear, where it stands
        # are not (the owner's decision 23.11). Every count of «у жителей …» made in words goes through here.
        seen = stocks_knower(self.data)
        if seen and str(bid) != str(seen[1]) and isinstance(s.get("bot"), dict) and (s["bot"].get("bag") or s["bot"].get("packs")):
            hidden = self.__dict__.setdefault("_hidden", {})
            if bid not in hidden:
                hidden[bid] = dict(s, bot=dict(s["bot"], bag=[], packs=[]))
            return hidden[bid]
        return s

    def body(self, bid=None):
        return self.state(bid).get("bot") or {}

    def bag(self, bid=None):
        """(code, n) of what the bot carries. A bowl or pot gone to rot (the mod marks it «rotten») is not food: not
        counted here at all (12.10 Добрыня kept three such bowls of the supper and tried to eat them every evening
        instead of coming to the fire) — rotten() counts them, rinse_bowls() takes them to water."""
        from carried import hand_stack
        b = self.body(bid)
        out = [(i.get("code") or "", i.get("n", 1)) for i in b.get("bag") or [] if not i.get("rotten")]
        for h in ("right", "left"):
            v = hand_stack((b.get("hands") or {}).get(h))
            if v:
                out.append((v["code"], v.get("n", 1)))
        return out

    def used(self, bid=None):
        """Places taken in the bag as if it had the 16 of a bare body: the places of the baskets and backpacks worn are
        taken off (11.10 Добрыня with 3 reed baskets and a backpack, 31 places, had 20 taken and his routine took the bag
        for full: the copper vein was never dug)."""
        b = self.body(bid)
        extra = sum(bag_slots(g) for g in b.get("gear") or [])
        return max(0, len(b.get("bag") or []) - extra)

    def count(self, rx, bid=None):
        r = re.compile(rx)
        return sum(n for c, n in self.bag(bid) if r.search(c))

    def rotten(self, bid=None):
        """Bowls and pots of rot in the bag (the mod's «rotten» mark)."""
        return sum(int(i.get("n", 1)) for i in self.body(bid).get("bag") or [] if i.get("rotten"))

    def best(self, rx, bid=None):
        """The code matching rx this bot has most of, and how many."""
        r = re.compile(rx)
        by = {}
        for c, n in self.bag(bid):
            if r.search(c):
                by[c] = by.get(c, 0) + n
        return max(by.items(), key=lambda kv: kv[1]) if by else (None, 0)

    def busy(self, bid=None):
        """At work (its state shows a task), or not known (no fresh state): not to be disturbed."""
        s = self.state(bid)
        if not s or time.time() - s.get("ts", 0) > 30:
            return True
        return bool((s.get("bot") or {}).get("task"))

    def has(self, tool, bid=None):
        return self.count(tool_rx(tool), bid) > 0

    def kind(self, bid=None):
        """The line of work resident bid is at now (worklines.line_of: its choice, else what its calling likes), or None.
        Never a limit: it only picks the playbook's chain and whom to ask first."""
        b = int(bid or self.id)
        cache = self.__dict__.setdefault("_lines", {})
        if b not in cache:
            import worklines
            cache[b] = worklines.line_of(self.data, b, member=self.members.get(str(b)) or {})
        return cache[b]

    def residents(self):
        return sorted(int(k) for k in self.members if int(k) in self.entries)

    def who(self, kind):
        return next((r for r in self.residents() if self.kind(r) == kind), None)

    def name(self, bid):
        return (self.entries.get(int(bid)) or {}).get("name") or str(bid)

    def pos(self, bid=None):
        return self.body(bid).get("pos")

    def hour(self):
        m = re.search(r"(\d{1,2}):(\d{2})\s*$", self.state().get("date") or "")
        return int(m.group(1)) + int(m.group(2)) / 60.0 if m else None

    def night(self):
        h = self.hour()
        m = mind_of(self)
        if m is not None and h is not None:
            return m.slot(h) == "sleep"         # the hours of sleep of its character (by role, traits, the agent's choice)
        return h is not None and (h >= NIGHT[0] or h < NIGHT[1])

    def center(self):
        return self.v["center"] if self.v else None

    def hut_center(self, bid=None):
        """What a hut goes round: the village's centre, else the spot a resident with no village settled on (village.set_camp)."""
        return self.center() or (self.members.get(str(bid or self.id)) or {}).get("camp")

    def done(self, key):
        return self.view["done"].get(key)

    def home(self, bid=None):
        return (self.members.get(str(bid or self.id)) or {}).get("home")

    def wood(self):
        """The wood the village builds with: its style's walls (logs:<wood>), else the one its elder or builder chose (the
        board's «wood»: village_wood_deed, village.set_wood). Not chosen yet: the tree most seen round the village (its
        look, woodSeen) only as a name, else "" (any log: log-placed-…) — the routine's felling and building wait
        meanwhile (WOOD_DEEDS). 12.11: no pine of the code's own any more (the base too: its trees, or any log)."""
        st = self.view.get("style") or {}
        w = st.get("walls")
        vid, board = getattr(self, "vid", None), getattr(self, "board", None)
        v = (village.village_of(board, vid) or {}) if vid is not None and board else {}
        seen = (v.get("woodSeen") or {}).get("counts") or {}
        import stylework
        own = isinstance(w, dict) and w.get("kind") in ("logs", "planks", "debarked") \
            and not (stylework.routine_srub(st) and not v.get("wood"))     # (the old «Срубы» of pine: nobody's choice)
        return (w.get("material") if own else None) or v.get("wood") or (max(seen, key=seen.get) if seen else "")

    def stage(self):
        """The village's stage: worked out from what its residents have, never below the one reached (a broken knife
        does not throw the village back: the crafter makes a new one first anyway)."""
        return max(self._stage(), int(self.view.get("stage") or 1))

    def _stage(self):
        res = self.residents()
        c = self.who("C")
        if not all(self.has("knife", r) for r in res) or (c is not None and not self.has("axe", c)):
            return 1
        if not self.done("campfire"):
            return 2
        if not all(self.home(r) for r in res):
            return 3
        # 5 «Обжитая деревня» (12.11: no «Медный век» for every village): the copper its goal wants is made, or — a goal
        # without metal — the crafts of stage 4 stand (the stall at the end of GROWTH's first chain).
        if copper_set_made(self) or (not copper_goal(self) and has_built(self, "stall")):
            return 5
        return 4


# ---- the playbook ----

UNSTUCK_EVERY = 600     # a try to get out (the mod's unstuck) at most this often


def unstuck_deed(ctx, rt):
    """The mod marks the bot stuck (3 min in place and 3 «no path» in 10: state.json "stuck"): out by itself first, as a
    player climbs out of a pit or finds a way round (the mod's unstuck: it climbs, steps, walks to where the way is
    open); that failing, to its spawn point (the village's centre, its home) on free ground 3 blocks or more from any
    fire — the mod's unstuck tp=true (12.10 Добрыня fell 14 blocks into a ravine scouting for copper and was sent
    walking 64 times, «no path» every time; the old centre+1 rescue of 11.10 had put him in the village's fire)."""
    stuck = (ctx.state() or {}).get("stuck")
    if not stuck:
        return None
    now = time.time()
    last = rt.flag("unstuck") or {}
    at = float(last.get("at") or 0)
    # On foot first; when that failed (walls or a drop all round), the spawn point a minute later, not ten.
    on_foot_failed = bool(last.get("failed")) and not last.get("tp")
    if now - at < (60 if on_foot_failed else UNSTUCK_EVERY):
        return None
    tp = on_foot_failed and now - at < 4 * UNSTUCK_EVERY

    def done(r, c, msg):
        r.set_flag("unstuck", {"at": time.time(), "failed": False, "tp": tp})
        village.diary_add(c.data, c.id, "выбрался: %s" % (msg or "")[:140])

    def failed(r, c, msg):
        r.set_flag("unstuck", {"at": time.time(), "failed": True, "tp": tp})
    return Deed("unstuck-tp" if tp else "unstuck", "выбраться: отсюда нет пути" + (" — к своей точке возрождения" if tp else ""),
                # (or the skill's chain up a mine's stair first: «…: 1.spiral: … | 2.unstuck: not stuck …» — macros.s_unstuck)
                ["unstuck"] + (["tp=true"] if tp else []), ok=r"(^|\d\.unstuck: )(not stuck|walked out|stepped out|moved to)",
                done=done, fail=failed, night=True)


WOOD_ASK_WAIT = 600        # seconds the routine waits for the builder's or the elder's choice of wood before its own
# The routine's deeds that need the village's wood: they wait while it is not chosen (logs of any kind for firewood still go).
WOOD_DEEDS = re.compile(r"^(woodcut-(?!cancel|resume|any)|wood-go-|wood-scout-|hut-draft|hut-build|store-draft|store-build|"
                        r"proj-draft|proj-build|crate-make|crate-planks)")


def wood_decided(ctx):
    """The village's wood is chosen: its style names the walls, or the elder / the builder chose (village.json «wood»)."""
    vid, board = getattr(ctx, "vid", None), getattr(ctx, "board", None)
    if vid is None or not board or not isinstance(getattr(ctx, "view", None), dict):
        return True                     # the base, or a look without the board (a test's ctx): nothing to wait for
    st = ctx.view.get("style") or {}
    import stylework
    # (the «Срубы» of pine the routine wrote by itself before 12.11 is no choice: the wood is asked for — stylework)
    return bool((village.village_of(board, vid) or {}).get("wood")
                or (isinstance(st.get("walls"), dict) and st["walls"].get("material") and not stylework.routine_srub(st)))


# The routine's deeds that draw a new building: they wait while the village has no style (stylework.first makes it).
STYLE_DEEDS = re.compile(r"^(hut-draft|store-draft|proj-draft|design-ask-)")


def style_decided(ctx):
    """The village has its style (the base, a look without the board: nothing to wait for). 22.11.2026: стиль
    пересматривает архитектор — the service's loop makes the first one (stylework.first_tick): at once when the land
    and the wood are known, else after its wait; past that wait the drafts never wait longer."""
    vid, board = getattr(ctx, "vid", None), getattr(ctx, "board", None)
    if vid is None or not board or not isinstance(getattr(ctx, "view", None), dict) or not getattr(ctx, "v", None):
        return True
    if ctx.view.get("style"):
        return True
    import stylework
    return stylework.first_wait_over(getattr(ctx, "data", None), vid, ctx.v)


def village_wood_deed(ctx, rt):
    """The kind of wood a village fells and builds with is chosen by people, not by the code (11.11: «порода
    дерева по умолчанию — это сверх плохо, такие вещи должен решить или староста, или НПС, что строит»; until then it was
    pine wherever the village stood — Ярополк went for pine among maples and oaks). Not chosen yet: one look round the
    village's middle (64 m) for what grows there, then the question to the resident's agent (the builder's first) — it
    answers `village wood <порода>` or asks the elder (`/деревня лес <порода>`); no answer in WOOD_ASK_WAIT — the routine
    chooses by the look (most trees) and writes it in the log, as with the village's style. Returns a deed, or None."""
    if wood_decided(ctx):
        return None
    v = village.village_of(ctx.board, ctx.vid) or {}
    seen = v.get("woodSeen") or {}
    counts = seen.get("counts") or {}
    now = time.time()
    # The look: 64 m round the middle, nothing there — 192 m; nothing even there — once more an hour later (saplings grow).
    radius = None
    if not seen:
        radius = 64
    elif not counts and int(seen.get("r") or 64) < 192:
        radius = 192
    elif not counts and now - float(seen.get("at") or 0) > 3600:
        radius = 192
    if radius:
        c = ctx.center() or ctx.pos()
        if not c:
            return None
        cx_, cz_ = c[0], c[-1]

        def looked(r, cx, msg, vid=ctx.vid, radius=radius):
            got = {}
            for m in re.finditer(r"log-grown-([a-z]+)-", msg or ""):
                got[m.group(1)] = got.get(m.group(1), 0) + 1

            def fn(b):
                vv = village.village_of(b, vid)
                if vv is not None and not vv.get("wood"):
                    old = vv.get("woodSeen") or {}
                    vv["woodSeen"] = {"counts": got, "at": round(time.time()), "r": radius}
                    if old.get("asked"):
                        vv["woodSeen"]["asked"] = old["asked"]
            village._change(cx.data, fn)
        return Deed("village-wood-look", "оглядеть, какой лес растёт вокруг деревни",
                    ["find", "what=tree", "r=%d" % radius, "n=48", "x=%d" % cx_, "z=%d" % cz_], night=True, quiet=True,
                    done=looked, fail=looked)
    import handles_forest
    grows = ", ".join("%s (%s, %d)" % (handles_forest.wood_ru(w), w, n)
                      for w, n in sorted(counts.items(), key=lambda kv: -kv[1])) or "деревьев рядом не видно"
    asked = float(seen.get("asked") or 0)
    # The question goes to the builder (the carpenter, else the Master, as for the style; nobody of them — whoever looks):
    # one agent asked, not every resident's.
    asker = ctx.who("C") or ctx.who("M") or ctx.id
    if not asked and asker == ctx.id and now - float(rt.flag("wood-ask-tried") or 0) > 300:
        rt.set_flag("wood-ask-tried", now)
        elders = village.player_elders(ctx.board, ctx.vid)
        text = ("ВОПРОС ТЕБЕ: из какой породы деревне рубить лес и строить (склады, дома, балки)? Порода не выбрана, и "
                "распорядок не рубит и не строит наугад. Вокруг деревни растут: %s. Решаешь ты%s; ответ — команда "
                "`village wood <порода>` (код породы или по-русски). Без ответа через %d минут "
                "распорядок выберет ту, которой больше всего."
                % (grows, " или спроси старосту %s в чате (староста выбирает сам: /деревня лес <порода>)" % ", ".join(elders)
                   if elders else "", WOOD_ASK_WAIT // 60))
        if rt.ask(None, text, important=True):
            def fn(b, vid=ctx.vid):
                vv = village.village_of(b, vid)
                if vv is not None and vv.get("woodSeen") and not vv["woodSeen"].get("asked"):
                    vv["woodSeen"]["asked"] = round(time.time())
            village._change(ctx.data, fn)
            rt.note("порода деревни: спросил агента (вокруг: %s)" % grows)
        return None
    # Nobody answered: the most common tree. Waited from the question, or — nobody could be asked (no agent, a soul busy
    # with its own work) — twice as long from the look.
    since, wait = (asked, WOOD_ASK_WAIT) if asked else (float(seen.get("at") or now), 2 * WOOD_ASK_WAIT)
    if now - since >= wait and counts:
        wood = max(counts, key=counts.get)
        got, err = village.set_wood(ctx.data, ctx.vid, wood, by="%s (распорядок: ответа не было, больше всего растёт %s)"
                                    % (ctx.name(ctx.id), handles_forest.wood_ru(wood)))
        if got:
            rt.note("порода деревни: ответа не было — выбрал %s (больше всего вокруг)" % handles_forest.wood_ru(wood))
            if asked and asker == ctx.id:
                rt.ask(None, "Порода деревни: ответа не было, распорядок выбрал %s — её вокруг больше всего. Не согласен — "
                       "`village wood <порода>`." % handles_forest.wood_ru(wood), important=True)
    return None


LAND_LOOK_R = 40        # the look round the village's middle for its style (the survey takes up to 48)


def land_look_deed(ctx, rt):
    """A village with no style yet: its builder (stylework.builder: the carpenter, else the Master, else the first
    resident) walks to the middle and looks round (the survey: trees, rock, clay, sand, reeds, grass) — the first
    style is made of it by code (stylework.first; 12.11: villages must not all look the same, residents build of what
    is round them). Once; a failed look again in 10 minutes, twice at most (stylework.LAND_FAILS). None when not due."""
    import stylework
    if not getattr(ctx, "v", None) or not getattr(ctx, "board", None) or ctx.view.get("style"):
        return None
    who = stylework.builder(ctx)
    if who not in (None, ctx.id):
        return None
    seen = (village.village_of(ctx.board, ctx.vid) or {}).get("landSeen") or {}
    if seen.get("at") or int(seen.get("fails") or 0) >= stylework.LAND_FAILS \
            or time.time() - float(seen.get("failedAt") or 0) < 600:
        return None
    c = ctx.center()
    if not c:
        return None

    def looked(r, cx, msg, vid=ctx.vid):
        land = stylework.land_counts(msg)
        village.set_land(cx.data, vid, land if land else {"failed": True}, by=cx.name(cx.id))
        if land:
            village.diary_add(cx.data, cx.id, "осмотрел округу деревни: %s" % stylework.land_text(dict(land, at=time.time()))[:300])

    return Deed("village-land-look", "осмотреть округу деревни: из чего здесь строить",
                ["survey", "x=%d" % int(c[0]), "z=%d" % int(c[-1]), "r=%d" % LAND_LOOK_R], ok=r"trees \(trunks\)",
                done=looked, fail=lambda r, cx, msg, vid=ctx.vid: village.set_land(cx.data, vid, {"failed": True}))


def plan(ctx, rt):
    """The deeds the bot could do now, most needed first (the routine takes the first not set aside)."""
    ctx.rt = rt
    import veinmap
    d = veinmap.exit_deed(ctx, rt)              # out of a mapped mine by its ladder first: walking finds no way up
    if d is not None:
        yield d
    try:                                        # back from death: its things at the place of death before they vanish
        import deathloot
        d = deathloot.deed(ctx, rt)
    except Exception:      # noqa: BLE001
        d = None
    if d is not None:
        yield d
    if ctx.kind() == "N":
        import minework
        yield from minework.plan(ctx, rt)
        return
    me, kind, stage = ctx.id, ctx.kind(), ctx.stage()
    d = unstuck_deed(ctx, rt)
    if d is not None:
        yield d
    if rt.flag("smelt-release"):
        # An old smelt's record of the workplace held the smelt (_failed, e374): let go, then the smelt again.
        yield Deed("smelt-release", "снять брошенную запись плавки (рабочее место smelt)", ["workplace", "action=release", "name=smelt"],
                   night=True, quiet=True, done=lambda r, c, msg: r.set_flag("smelt-release", None),
                   fail=lambda r, c, msg: r.set_flag("smelt-release", None))
    if rt.flag("meal-release"):
        # An old meal's record of the fire held the next meal (15.11 «Проба» Путята: «unfinished work at meal»): let go, then
        # the meal again (the same as the smelt's just above).
        yield Deed("meal-release", "снять брошенную запись варки (рабочее место meal)", ["workplace", "action=release", "name=meal"],
                   night=True, quiet=True, done=lambda r, c, msg: r.set_flag("meal-release", None),
                   fail=lambda r, c, msg: r.set_flag("meal-release", None))
    d = village_wood_deed(ctx, rt)
    if d is not None:
        yield d
    d = land_look_deed(ctx, rt)
    if d is not None:
        yield d
    yield from gives(ctx)
    yield from feed_hungry(ctx)
    yield from hunger(ctx)
    yield from share_food_short(ctx, rt)        # the village short of food: the steward's own over a meal to the stores (e400)
    yield from supper_host(ctx, rt)             # the steward's supper on the fire: served before a nap (Ждана's)
    m = mind_of(ctx)
    if m is not None and not soul_mode(rt):
        yield from m.deeds(ctx, Deed)           # its character: a nap when tiredness beats the work, leisure by the fire
    # A part a craft was short of that the bot makes itself (a ridge before a ridge end): made first.
    # Made already when some lies on the ground by the bot (a full bag drops what is crafted: 10.10 Тихон made ridges
    # twice into a full bag, 8 lay at his feet); never crafted into a full bag.
    first = rt.st.get("first")
    lying = first and any((i.get("code") or "").startswith(first) for i in ctx.state().get("items") or [])
    if first and (ctx.count(r"^" + re.escape(first)) >= rt.st.get("first-n", 1) or lying):
        rt.st.pop("first", None)
        rt.st.pop("first-n", None)
        rt.st.pop("first-for", None)
    elif (first and first.startswith("plank-") and not any(ctx.has("saw", r) for r in ctx.residents())
          and not store_exact(ctx, first, 1)):
        # Boards are sawn: with no saw in the village and none in the stores they cannot come first (18.10 Твердислав:
        # «craft plank-oak: missing saw-copper (tool)» over and over for a table).
        rt.note("доски %s не сделать: пилы в деревне нет" % first)
        rt.st.pop("first", None)
        rt.st.pop("first-n", None)
    elif first and ctx.used() < 16:
        yield prepare_build_part(ctx, first, max(1, rt.st.get("first-n", 2) - ctx.count(r"^" + re.escape(first))))
    yield from wear(ctx, rt)
    d = bag_compact(ctx, ctx.body().get("bag") or [])      # part stacks laid together first: a place freed for nothing
    if d:
        yield d
    yield from trunks_set(ctx, rt)              # a chest of two cells carried: into the storehouse as a store (e366)
    yield from tidy(ctx, kind)
    pos = ctx.pos()
    if pos and ctx.used() < 15:
        for i in ctx.state().get("items") or []:
            if TOOLS.match(i.get("code") or "") and not ctx.has(i["code"].split("-")[0])                     and math.dist([i["pos"][0], i["pos"][-1]], [pos[0], pos[-1]]) < 6:
                yield Deed("pickup-tool", "подобрать инструмент: %s" % i["code"], ["pickup", "what==" + i["code"], "r=8"], night=True)
                break
    yield from supper_guest(ctx, rt)            # the steward's supper at the fire: come, eat, the bowl back (Ждана's)
    yield from rinse_bowls(ctx, rt)
    if not soul_mode(rt):
        yield from evening(ctx, rt)             # (a soul goes to bed when it chooses: «занятие отдых», the instinct)
    import roadwork
    yield from roadwork.help_plan(ctx, rt)
    # Tree seeds into the groves after the road's work (15.10: Гордей went to the grove for seeds and planting, its turn
    # before the road's, while section 33 waited for him to fell one pine).
    yield from seeds(ctx, rt)
    # The village's orchards (zones «Сад»): their keeper looks at the trees, picks the ripe fruit before it falls, plants
    # the free places of the rows in spring and summer (orchardwork.py, 18.10 «Инженер 4»).
    import orchardwork
    yield from orchardwork.deeds(ctx, rt)
    # Roots in the bag that are no food, into the village's bed (zone «Рогоз»; the game wants fertile ground only — reedwork.py)
    import reedwork
    yield from reedwork.deeds(ctx, rt)
    import errandhold               # what a player gave for an errand and a roast put on the fire: taken back (src/FireOut.cs)
    yield from errandhold.deeds(ctx, rt)
    # A hide from the hunt tanned without a word (tannery.py, 19.10 «Инженер 4»): the common work «кожа» begun.
    import tannery
    yield from tannery.deeds(ctx, rt)
    # The stores in order (store_order: each kind into its own crate): before the role's work when the chests take no new
    # thing any more (12.10 every chest full, bags full, things carried to and fro), else after it.
    if stage >= 2 and (store_room(ctx) or 0) < 8:
        yield from store_order(ctx, rt)
    # The village's common work (landscaping, scouting) takes a turn now and then whatever the role, and whenever the
    # role has nothing to do.
    if stage >= 3 and time.time() - rt.flag("common-at", 0) > COMMON_EVERY and not soul_mode(rt):
        yield from common(ctx, rt, stage)
    if kind == "M":
        yield from crafter(ctx, rt, stage)
    elif kind == "C":
        yield from carpenter(ctx, rt, stage)
    elif kind == "W":
        yield from woodcutter(ctx, rt, stage)
    elif kind == "S":
        yield from steward(ctx, rt, stage)
    if stage >= 3:
        # The house (homes.py): the carpenter furnishes the residents' houses, everyone sets its crockery down at home
        # and keeps its own things in its own chest.
        import homes
        if kind == "C" and not soul_mode(rt):
            yield from homes.furnish(ctx, rt)
        yield from homes.kit_clear(ctx, rt)
        yield from homes.kit_down(ctx, rt)
        yield from homes.chest_tidy(ctx, rt)
    if stage >= 2:
        yield from store_order(ctx, rt)
    if stage >= 3 and not soul_mode(rt):
        yield from common(ctx, rt, stage)
    if stage >= 3:
        yield from stock_up(ctx, rt, kind)
    # Nothing above for now (done, set aside, held): the village's common board — sticks, clay, felling, roots, fish,
    # ore, whatever the role, in the hours of work (commonboard.py; 20.10: «никогда не стоять без дела»).
    # A soul takes a board's item when it chooses (`занятие доска <пункт>`), not by itself.
    if not soul_mode(rt):
        import commonboard
        yield from commonboard.deeds(ctx, rt)


def soul_mode(rt):
    """The resident lives by its soul and works a line of work now (occupation.py «работа», docs/soul.md): the village's
    management — the common work's turns, the board's pick, the carpenter's own projects and huts for others, leisure and
    bed by the clock — is the residents' own choice, not the playbook's (20.10: «Каждый непись — это личность, а
    не роль»). Never set for a resident without a soul, nor on the autopilot."""
    return bool(getattr(rt, "soul_mode", False))


# ---- the village's common work: every resident's, whatever its role ----

COMMON_EVERY = 20 * 60      # a resident takes a turn at the common work at least this often
DIRT_PATHS = True           # roads of packed earth (Infra.cs PathBlocks: on the server since 10.10 15:50)
CLAIM = {}                  # a common deed a resident took up: key -> (bot, until); the others leave it meanwhile
DIRS = ["восток", "юго-восток", "юг", "юго-запад", "запад", "северо-запад", "север", "северо-восток"]
SCOUT_RINGS = (60, 100, 150)


def cdeed(key, label, argv, mark=None, done=None, fail=None, ok=None):
    """A deed of the common work: its end (well or not) is the resident's turn done; mark: a flag of the village's
    board set to the time it was done (when it is due again is reckoned from it)."""
    def ended(r, c, msg, good):
        r.set_flag("common-at", time.time())
        if mark and good:
            village.set_done(c.data, c.vid, mark, round(time.time()))
        hook = done if good else fail
        if hook:
            hook(r, c, msg)
    return Deed(key, label, argv, ok=ok, quiet=True, claim=True,
                done=lambda r, c, msg: ended(r, c, msg, True), fail=lambda r, c, msg: ended(r, c, msg, False))


def around_hut(plan, a, b):
    """The points from a to b round a hut (its cells' box, two blocks out) when the straight line would cross it:
    [a, b] or [a, corner, b]."""
    cells = (plan or {}).get("cells") or []
    if not cells:
        return [a, b]
    xs, zs = [c[0] for c in cells], [c[2] for c in cells]
    x0, x1, z0, z1 = min(xs) - 2, max(xs) + 2, min(zs) - 2, max(zs) + 2

    def crosses(p, q):
        for i in range(41):
            x, z = p[0] + (q[0] - p[0]) * i / 40.0, p[1] + (q[1] - p[1]) * i / 40.0
            if x0 < x < x1 and z0 < z < z1:
                return True
        return False
    if not crosses(a, b):
        return [a, b]
    corners = ([x0, z0], [x0, z1], [x1, z0], [x1, z1])
    best = None
    # One corner, or two along a side (a door on the far side): the shortest way that keeps off the hut.
    for way in [[c] for c in corners] + [[c, d] for c in corners for d in corners if c != d and (c[0] == d[0] or c[1] == d[1])]:
        pts = [a] + way + [b]
        if any(crosses(pts[i], pts[i + 1]) for i in range(len(pts) - 1)):
            continue
        d = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
        if best is None or d < best[0]:
            best = (d, pts)
    return best[1] if best else [a, b]


def due(ctx, key, every):
    """The mark `key` (a time stamp on the board) is older than `every` seconds. A mark that is a record (a dict: a place
    laid out under that name) is no stamp — not due by it (e18, 12.11)."""
    t = ctx.done(key)
    if t is not None and not isinstance(t, (int, float)):
        return False
    return time.time() - (t or 0) > every


def front_door(plan):
    """An open building's way in (a canopy, a stall, a pen's gate): the middle of its front, two steps out."""
    o, size, side = plan.get("origin"), plan.get("size"), plan.get("front")
    if plan.get("gate"):
        g = plan["gate"]
        if side not in ("north", "south", "east", "west"):
            import walking          # a pen drawn before 13.11 kept no side: read off where its gate stands (e59)
            side = walking.edge_side(g, walking.plan_rect(plan, {})) or side
        o2 = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(side, (0, 1))
        return {"at": g, "side": side, "stand": [g[0] + 2 * o2[0], g[1], g[2] + 2 * o2[1]]}
    if not o or not size or side not in ("north", "south", "east", "west"):
        return {}
    x0, y0, z0 = o
    w, d = size[0], size[1]
    at = {"south": [x0 + w // 2, y0, z0 + d - 1], "north": [x0 + w // 2, y0, z0],
          "east": [x0 + w - 1, y0, z0 + d // 2], "west": [x0, y0, z0 + d // 2]}[side]
    o2 = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}[side]
    return {"at": at, "side": side, "stand": [at[0] + 2 * o2[0], y0, at[2] + 2 * o2[1]]}


# Orders of the board that are no buildings of their own (12.10 «Булыжный пол кузницы» got a path of its own: its end lay
# on the forge's floor, the mod refused column after column — admin/buildings.py NOT_BUILDINGS alike).
UNPATHED = {"takedown", "floor", "path", "road", "benches", "repair", "yard", "cellardoor"}


def path_deed(ctx, rt, key, label, to, plan, door, end):
    """A path from the plaza's edge to a door (its stand): stones when the bag has them, else packed earth; None when
    the door is by the plaza already, or the path waits for soil."""
    c = ctx.center()
    # The last stretch comes straight to the door from its side (a line from the plaza may cross the building).
    out = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(door.get("side"), (0, 0))
    near = [int(end[0]) + 3 * out[0], int(end[-1]) + 3 * out[1]]
    dx, dz = end[0] - c[0], end[-1] - c[1]
    d = math.hypot(dx, dz)
    if d < 10:
        return None
    start = [int(round(c[0] + dx / d * 6)), int(round(c[1] + dz / d * 6))]
    need = int(math.ceil(d - 6)) + 1
    # Stone (4 stones a block) when the bag has enough, else packed earth (6 soil make 6; the road digs its own).
    mat = "stonepath-free" if ctx.count(r"^stone-") >= 4 * need or ctx.count(r"^stonepath") >= need else "packeddirt"
    if mat == "packeddirt" and not DIRT_PATHS:
        return None                         # the mod on the server makes no packed earth yet
    # Packed earth comes 6 at a time: the last few cells of a path take soil from a neighbour's bag.
    if mat == "packeddirt" and rt.flag("path-short-%s" % key) and not ctx.count(r"^packeddirt$") and ctx.count(r"^soil-.*-none$") < 6:
        missing = 6 - ctx.count(r"^soil-.*-none$")
        return (from_store(ctx, "packeddirt", 6) or from_store(ctx, "soil-low-none", missing)
                or want_once(ctx, "soil-low-none", missing, "хвост дорожки"))
    way = roads.through(ctx.data, [start, near, [int(end[0]), int(end[-1])]], 1, plan)
    if not way or len(way) < 2:
        return None
    return cdeed("path-%s" % key, label,
                 ["road", "path=" + json.dumps(way, separators=(",", ":")),
                  "width=1", "what=" + mat],
                 ok=r"placed \d+ of \d+",
                 done=lambda r2, c2, msg, key=key, to=to: roads.finished(r2, c2, key, to, msg),
                 fail=lambda r2, c2, msg, key=key: roads.failed(r2, c2, key, msg))


QUARRY_RING, QUARRY_DIRS = 56, 12


def board_done(data, vid, key):
    """A done mark of the place as the board has it now (a deed's hook runs with the view the deed was planned with:
    13.10 the plaza's holes were marked done after one part of four)."""
    return (village._place(village.load(data), vid).get("done") or {}).get(key)


def ground_keeper(ctx):
    """Who of the village sees to its ground (the quarry, the plaza's holes): the carpenter, else the first resident —
    one, not all of them (13.10 three went for soil to fill the same three holes, four scanned the same twelve spots)."""
    return ctx.who("C") or min(ctx.residents() or [ctx.id])


def quarry_score(msg):
    """Of a scan's columns: how many have soil or forest floor on top (natural ground under grass, leaves, snow), less
    10 for every block the tops lie apart beyond one (a level place digs in layers)."""
    import cellar
    import holes
    cells = cellar.parse_scan(msg or "")
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    ys = [int(v) for v in re.findall(r"^y=(-?\d+)$", msg or "", re.M)]
    if not cells or not m or not ys:
        return 0
    x0, x1, z0, z1 = (int(v) for v in m.groups())
    tops = holes.tops(cells, [x0, min(ys), z0, x1, max(ys), z1])
    # medium soil or better only (09.11 «Житница» №80: the beds' soil — low soil is no soil for them)
    soil = [y for (x, z), y in tops.items() if y is not None and re.match(r"^soil-(medium|compost|high)-", cells.get((x, y, z), ""))]
    return len(soil) - 10 * max(0, (max(soil) - min(soil) - 1) if soil else 99)


def quarry_work(ctx, rt):
    """The village's quarry, where its soil is dug (macros.ground_rule): a 9×9 plot «карьер» 56 blocks out where soil
    lies on top and level, picked as the garden's ground was (soil_flat over 12 scans), clear of the board's plots and
    the buildings' boxes; once, by whoever comes to it first. 12–13.10 the residents dug some 60 blocks of soil out of
    the plaza for a path's tail; the player: «землю лучше копать где-то не в центре деревни»."""
    c = ctx.center()
    if not c:
        return
    quarry = next((p for p in ctx.view.get("plots") or [] if re.search(r"карьер|quarry", (p.get("purpose") or "").lower())
                   and p.get("area")), None)
    if quarry:
        empty = ctx.done("quarry-empty")
        if ctx.id == ground_keeper(ctx) and isinstance(empty, dict) and list(empty.get("area") or []) == list(quarry["area"]):
            yield Deed("quarry-grow", "карьер выбран до дна — расширить на соседнюю землю", fn=lambda c2, q=quarry: quarry_grow(c2, q),
                       quiet=True, night=True)
        return
    if ctx.id != ground_keeper(ctx) or rt.flag("quarry-nothing") == rt.night_key(ctx):
        return                                  # another's, or looked round today with nothing found: tomorrow again
    scans = rt.flag("quarry-look") or {}
    boxes = [e["box"] for e in (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
             if len(e.get("box") or []) == 6]
    taken = [p["area"] for p in ctx.view.get("plots") or [] if p.get("area")] + [[e[0], e[2], e[3], e[5]] for e in boxes]
    cy = int((ctx.pos() or [0, 117, 0])[1])
    for i in range(QUARRY_DIRS):
        a = math.radians(360.0 / QUARRY_DIRS * i + 7)
        x, z = int(c[0] + QUARRY_RING * math.cos(a)), int(c[1] + QUARRY_RING * math.sin(a))
        if str(i) in scans:
            continue
        if any(t[0] - 6 <= x <= t[2] + 6 and t[1] - 6 <= z <= t[3] + 6 for t in taken):
            scans[str(i)] = [x, z, 0]             # by a plot or a building: not here
            rt.set_flag("quarry-look", scans)
            continue

        def seen(r, c2, msg, i=i, x=x, z=z):
            s2 = r.flag("quarry-look") or {}
            s2[str(i)] = [x, z, quarry_score(msg)]
            r.set_flag("quarry-look", s2)
        yield Deed("quarry-scan-%d" % i, "присмотреть место для карьера (%d из %d)" % (i + 1, QUARRY_DIRS),
                   ["scan", "box=%d,%d,%d,%d,%d,%d" % (x - 4, cy - 8, z - 4, x + 4, cy + 8, z + 4)], done=seen,
                   fail=lambda r, c2, msg, i=i, x=x, z=z: r.set_flag("quarry-look", dict(r.flag("quarry-look") or {}, **{str(i): [x, z, 0]})),
                   quiet=True, night=True)
        return
    best = max(scans.values(), key=lambda v: v[2]) if scans else None
    if not best or best[2] < 40:
        if rt.flag("quarry-nothing") != rt.night_key(ctx):
            rt.set_flag("quarry-nothing", rt.night_key(ctx))
            rt.set_flag("quarry-look", None)          # looked at again the next day
            village.diary_add(ctx.data, ctx.id, "места под карьер (ровной почвы сверху) в 56 блоках от центра не нашёл")
        return

    def claim(c2, best=best):
        village.claim_plot(c2.data, c2.id, c2.name(c2.id), [best[0] - 4, best[1] - 4, best[0] + 4, best[1] + 4], "карьер")
        village.diary_add(c2.data, c2.id, "отвёл место под карьер у %d %d: землю берём там, не у площади" % (best[0], best[1]))
        c2.rt.set_flag("quarry-look", None)
    yield Deed("quarry-claim", "отвести место под карьер (%d %d)" % (best[0], best[1]), fn=claim, quiet=True, night=True)


QUARRY_GROW = (6, 4, 2)     # blocks a dug-out quarry is widened by on every side, the most that fits first


def quarry_grow(ctx, quarry):
    """A quarry dug out to the bottom (macros.dig_found marks it, done «quarry-empty»): widened round about by as much as
    keeps off the buildings and other plots (19.10 e317 Смоляной Бор: plot 682, 9×9, empty; widened by hand to 23×25,
    «digup soil- n=12» gave 12 at once); nothing fits — let go, and a new one is looked for (quarry_work)."""
    boxes = [e["box"] for e in (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
             if len(e.get("box") or []) == 6]
    a = [int(v) for v in quarry["area"]]
    for pad in QUARRY_GROW:
        new = [a[0] - pad, a[1] - pad, a[2] + pad, a[3] + pad]
        if any(not (new[2] + 2 < b[0] or b[3] < new[0] - 2 or new[3] + 2 < b[2] or b[5] < new[1] - 2) for b in boxes):
            continue
        if village.set_plot_area(ctx.data, quarry["id"], new, by=ctx.name(ctx.id)) is None:
            village.set_done(ctx.data, ctx.vid, "quarry-empty", None)
            village.diary_add(ctx.data, ctx.id, "карьер выбран до дна — расширил его на %d блоков во все стороны" % pad)
            return
    village.free_plot(ctx.data, None, ctx.name(ctx.id), quarry["id"])
    village.set_done(ctx.data, ctx.vid, "quarry-empty", None)
    if getattr(ctx, "rt", None) is not None:
        ctx.rt.set_flag("quarry-look", None)
        ctx.rt.set_flag("quarry-nothing", None)
    village.diary_add(ctx.data, ctx.id, "карьер выбран до дна, расширить некуда — ищу место под новый")


HOLES_R = 22                # the plaza's square looked at for holes: so far every way round the centre (four scans)


def charpit_rects(ctx, rt=None):
    """[x1, z1, x2, z2] of the village's charcoal pits (each keeper's flag, the board's duty): the hole is kept for the
    next burn (20.10 09:47 e398: the plaza's fill put soil in the second cell of Твердислав's dug-out pit)."""
    duty = ctx.done("charcoal-duty")
    pits = [duty.get("pit")] if isinstance(duty, dict) else []
    def tree_pit(p):
        # The pit a goal's tree dug (crafttrees, flag tree-charpit: cells) is kept the same way: dug out, it waits empty
        # for the next burn (22.11 «Проба»: both such holes by the cellar stood filled and grown over).
        cells = [c for c in (p or {}).get("cells") or [] if isinstance(c, list) and len(c) == 3] if isinstance(p, dict) else []
        return {"a": cells[0], "b": cells[-1]} if cells else None
    for r in ctx.residents():
        st = ctl.read_json(os.path.join(ctx.data, "claudebots", str(r), "brain", "routine.json")) or {}
        pits.append((st.get("flags") or {}).get("charpit"))
        pits.append(tree_pit((st.get("flags") or {}).get("tree-charpit")))
    if rt is not None:
        pits.append(rt.flag("charpit"))
        pits.append(tree_pit(rt.flag("tree-charpit")))
    out = []
    for p in pits:
        if isinstance(p, dict) and all(isinstance(p.get(k), list) and len(p[k]) == 3 for k in ("a", "b")):
            a, b = p["a"], p["b"]
            box = [min(a[0], b[0]), min(a[2], b[2]), max(a[0], b[0]), max(a[2], b[2])]
            if box not in out:
                out.append(box)
    try:
        # A pit of a size asked for (22.11: ямы любого размера до 11×11×11, bigpit.py): its dug hole waits for its burn
        # the same, not filled level with the ground.
        import bigpit
        for box in bigpit.rects(ctx.data):
            if box not in out:
                out.append(box)
    except Exception:      # noqa: BLE001 — no registry read: the pits above stand
        pass
    return out


def plaza_holes(ctx, rt):
    """Holes in the ground of the village's middle filled level with it (holes.py), every 6 hours: the square round the
    centre scanned in four parts, then what is to fill, 16 cells at a time, with soil from the bag, a store or the
    quarry. The cellar's lid too when it is off (12.10 17:23 it came off and stayed so: no soil in a full bag). Not in
    the buildings' boxes, the cellar, the firing ground (its kilns' pits), the charcoal pits or the garden."""
    import holes
    c = ctx.center()
    todo = ctx.done("plaza-holes-todo") or {}
    if ctx.id != ground_keeper(ctx):
        # A deep fill marked «anyone» (14.10 the collapse by road 607: the keeper's bag full of roofing and hay for the
        # building, «my bag is full» at the gravel crate): any resident with room in the bag fills it, one at a time.
        if not (todo.get("anyone") and todo.get("cells") and 16 - ctx.used() >= 4):
            return
    elif todo.get("anyone") and todo.get("cells") and 16 - ctx.used() < 4:
        return                              # the keeper's bag full: the marked fill is left to the others
    if not todo.get("cells") and not due(ctx, "plaza-holes", 6 * 3600):
        return
    if not todo.get("cells"):
        parts = todo.get("parts") or []
        quads = [(-HOLES_R, -HOLES_R, 0, 0), (1, -HOLES_R, HOLES_R, 0), (-HOLES_R, 1, 0, HOLES_R), (1, 1, HOLES_R, HOLES_R)]
        i = next((k for k in range(4) if k not in parts), None)
        if i is None:
            village.set_done(ctx.data, ctx.vid, "plaza-holes", round(time.time()))
            village.set_done(ctx.data, ctx.vid, "plaza-holes-todo", None)
            return
        q = quads[i]
        box = [c[0] + q[0], 112, c[1] + q[1], c[0] + q[2], 118, c[1] + q[3]]
        cellar = ctx.done("cellar") if isinstance(ctx.done("cellar"), dict) else {}
        skip = [[e["box"][0], e["box"][2], e["box"][3], e["box"][5]]
                for e in (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
                if len(e.get("box") or []) == 6]
        skip += [p["area"] for p in ctx.view.get("plots") or [] if p.get("area") and re.search(r"обжиг|kiln|огород|garden|карьер", (p.get("purpose") or "").lower())]
        if cellar.get("room"):
            rm = cellar["room"]
            skip.append([rm[0] - 1, rm[2] - 1, rm[3], rm[5]])
        skip += [[s[0], s[2], s[0], s[2]] for s in cellar.get("seal") or []]
        skip += charpit_rects(ctx, rt)          # with its ring and lid: holes.find skips a cell round each

        def seen(r, c2, msg, i=i, box=box, skip=skip, cellar=cellar):
            import cellar as cellarmod
            cells = cellarmod.parse_scan(msg) or {}
            t = board_done(c2.data, c2.vid, "plaza-holes-todo") or {}
            found = holes.find(cells, box, skip) if cells else []
            # The cellar's lid, if it is off and lies in this part.
            for s in cellar.get("seal") or []:
                if box[0] <= s[0] <= box[3] and box[2] <= s[2] <= box[5] and cells and (s[0], s[1], s[2]) not in cells:
                    found.append(list(s[:3]) + ["lid"])
            t["parts"] = sorted(set((t.get("parts") or []) + [i]))
            t["cells"] = (t.get("cells") or []) + [f for f in found if f not in (t.get("cells") or [])]
            village.set_done(c2.data, c2.vid, "plaza-holes-todo", t)
        yield cdeed("plaza-holes-scan-%d" % i, "площадь: посмотреть, нет ли ям (%d из 4)" % (i + 1),
                    ["scan", "box=" + ",".join(map(str, box))], done=seen,
                    fail=lambda r, c2, msg, i=i: village.set_done(c2.data, c2.vid, "plaza-holes-todo", dict(
                        board_done(c2.data, c2.vid, "plaza-holes-todo") or {},
                        parts=sorted(set(((board_done(c2.data, c2.vid, "plaza-holes-todo") or {}).get("parts") or []) + [i])))))
        return
    batch = todo["cells"][:16]
    # A deep hole marked so (todo «gravel»: 14.10 the collapse by road 607, 103 cells, the village's soil only in a
    # resident's own chest and the quarry out of reach) is filled with gravel from the stores as well: it lies firm in
    # a hole filled from the bottom. The plaza's own shallow holes keep to soil.
    fills = r"^(soil-.*-none|gravel-[a-z]+)$" if todo.get("gravel") else r"^soil-.*-none$"
    have = [(code, n) for code, n in ctx.bag() if re.match(fills, code)]
    if sum(n for _, n in have) < len(batch):
        need = len(batch) - sum(n for _, n in have)
        d = from_store(ctx, "soil", need)
        if not d and todo.get("gravel"):
            d = store_exact(ctx, todo["gravel"] if isinstance(todo["gravel"], str) else "gravel-claystone", need)
        # The quarry dug out («нет soil- там, где можно копать»): two hours, not once a minute (18.10 13:47–17:30, e253,
        # e256: Твердислав tens of times), the agent told once by the streak.
        yield d or cdeed("plaza-holes-soil", "накопать почвы в карьере — засыпать ямы на площади", ["digup", "soil-", "n=%d" % need],
                         fail=lambda r, c2, msg: r.st["aside"].__setitem__("plaza-holes-soil", time.time() + 7200)
                         if "нет soil-" in (msg or "") else None)
        return
    fill, pool = [], [code for code, n in have for _ in range(n)]
    for cell in batch:
        fill.append(cell[:3] + [pool.pop(0)])

    def filled(r, c2, msg, batch=batch):
        t = board_done(c2.data, c2.vid, "plaza-holes-todo") or {}
        t["cells"] = [x for x in t.get("cells") or [] if x not in batch]
        if not t["cells"]:
            village.diary_add(c2.data, c2.id, "засыпал ямы на площади почвой")
        if not t["cells"] and len(t.get("parts") or []) >= 4:
            village.set_done(c2.data, c2.vid, "plaza-holes", round(time.time()))
            village.set_done(c2.data, c2.vid, "plaza-holes-todo", None)
        else:
            village.set_done(c2.data, c2.vid, "plaza-holes-todo", t)    # the parts not looked at yet: next
    yield cdeed("plaza-holes-fill", "площадь: засыпать ямы (%d)" % len(fill), ["build", "cells=" + json.dumps(fill, separators=(",", ":"))],
                ok=r"placed [1-9]|were there", done=filled, fail=filled)


def common(ctx, rt, stage):
    """What every resident does for the village, as players do: the plaza round the centre and its own yard kept
    clear (tall grass trimmed for hay, loose stones picked up), stone paths from the plaza to the huts' doors, and
    the land round about scouted ring after ring (60, 100, 150 blocks out): what is where goes on the board (finds),
    and the routine sends people there (clay, groves, reeds for roots, berries)."""
    c = ctx.center()
    if not c:
        return
    import pathreserve
    d = pathreserve.reconcile(ctx)
    if d is not None:
        yield d
    # The tanner's search for limestone (limework.py, 19.10 «Инженер 4»): gathered where known, else looked for farther.
    import limework
    yield from limework.deeds(ctx, rt)
    # Where the village's soil is dug (not the plaza), and the plaza's holes filled.
    if hasattr(rt, "flag"):
        yield from quarry_work(ctx, rt)
        yield from plaza_holes(ctx, rt)
    # The plaza: loose stones picked up, the grass trimmed (every 3 hours).
    if due(ctx, "plaza-stones", 3 * 3600):
        yield cdeed("plaza-stones", "площадь: собрать камни", ["stones", "n=12", "r=12", "x=%d" % c[0], "z=%d" % c[1]],
                    mark="plaza-stones", fail=lambda r, c2, msg: village.set_done(c2.data, c2.vid, "plaza-stones", round(time.time())))
    if due(ctx, "plaza-grass", 3 * 3600) and (ctx.has("knife") or ctx.has("scythe")):
        yield cdeed("plaza-grass", "площадь: подстричь траву", ["hay", "r=11", "swings=30", "x=%d" % c[0], "z=%d" % c[1]],
                    mark="plaza-grass", fail=lambda r, c2, msg: village.set_done(c2.data, c2.vid, "plaza-grass", round(time.time())))
    # Its own yard round the hut (every 4 hours).
    h = ctx.home()
    # (its mark is «homeyard-N»: «yard», «yard-2»… on the board are the village's storage yards, yard.py — 12.11 «Проба»
    # e18: Ярополк's «yard-3» was the yard by the store, a dict, and due() fell; the old «yard-N» stamps are just ignored.)
    if h and due(ctx, "homeyard-%d" % ctx.id, 4 * 3600) and (ctx.has("knife") or ctx.has("scythe")):
        yield cdeed("yard-%d" % ctx.id, "двор у своей хижины", ["hay", "r=6", "swings=16", "x=%d" % h[0], "z=%d" % h[-1]],
                    mark="homeyard-%d" % ctx.id,
                    fail=lambda r, c2, msg: village.set_done(c2.data, c2.vid, "homeyard-%d" % c2.id, round(time.time())))
    # Stone paths from the plaza's edge to every hut's door and to every building of the board's projects (one at a
    # time; the road digs its own soil, the blocks take 4 stones each: from the village's store).
    for r in ctx.residents():
        if not ctx.home(r) or ctx.done("path-%d" % r):
            continue
        hp = hut_plan(ctx, r)
        door = plan_door(hp)
        d = path_deed(ctx, rt, str(r), "дорожка от площади к хижине: %s" % ctx.name(r), "хижине %s" % ctx.name(r), hp, door,
                      door.get("stand") or ctx.home(r))
        if d is not None:
            yield d
            return
    for p in ctx.view.get("projects") or []:
        if p.get("kind") in UNPATHED or p.get("state") != "done" or not p.get("plan") or ctx.done("path-p%d" % p["id"]):
            continue
        pp = ctl.read_json(os.path.join(plans_of(ctx, p.get("builder") or ctx.id), p["plan"] + ".json")) or {}
        door = plan_door(pp) or front_door(pp)
        if not door.get("stand"):
            continue
        d = path_deed(ctx, rt, "p%d" % p["id"], "дорожка от площади: %s" % p.get("title"), "«%s»" % p.get("title"), pp, door,
                      door["stand"])
        if d is not None:
            yield d
            return
    # Scouting: the next spot nobody has looked round yet (each one once; the board keeps what was found).
    explored = set(ctx.view.get("explored") or [])
    import beastwatch
    if beastwatch.wild_refuse(ctx.data, ctx.id, ctx.state(), ctx.pos()):
        return                  # a beast killed it lately and it has no weapon, or one is at its feet (e4, beastwatch.py)
    for i in range(len(SCOUT_RINGS) * 8):
        if i in explored:
            continue
        ring, k = SCOUT_RINGS[i // 8], i % 8
        a = math.radians(45 * k + (22.5 if ring == 100 else 0))
        # Not a spot up on the ridge (18.10: Вышата's scouting «60 блоков на юго-восток» walked up to 504840 129 514947 and
        # stuck there): a little nearer or farther that way; all of it up there — looked at as done.
        import ridge
        ref = ridge.ref_of(getattr(ctx, "data", None), c, ctx.home())
        spots = [(int(c[0] + d * math.cos(a)), int(c[1] + d * math.sin(a))) for d in (ring, ring - 15, ring + 15)]
        low = [s for s in spots if not ridge.high(getattr(ctx, "data", None), s[0], s[1], ref) and not ridge.wet(getattr(ctx, "data", None), s[0], s[1])]   # (nor on the water: «Зарево», 13.11)
        if not low:
            village.mark_explored(ctx.data, ctx.vid, i)
            continue
        x, z = low[0]
        if beastwatch.on_way(ctx.data, ctx.pos(), [x, z]) is not None:
            continue            # a dangerous beast met that way lately: the spot waits (not marked explored), the next one
        yield cdeed("explore-%d" % i, "разведка: %d блоков на %s" % (ring, DIRS[k]), ["scout", "%d,%d" % (x, z)],
                    ok=r"around -?\d+", done=lambda r2, c2, msg, i=i, ring=ring, k=k: scouted(r2, c2, msg, i, "%d блоков на %s" % (ring, DIRS[k])),
                    fail=lambda r2, c2, msg, i=i: village.mark_explored(c2.data, c2.vid, i) if "не дойти" in (msg or "") or "no path" in (msg or "") else None)
        break


FIND_WORDS = {"berry bushes": "ягодные кусты", "mushrooms": "грибы", "wild crops": "дикие злаки и овощи", "clay": "глина",
              "reeds": "камыш", "cattails": "рогоз", "water": "вода", "salt water (sea)": "море (солёная вода)",
              "stones": "камни", "flint": "кремень"}


def survey_finds(msg):
    """The finds a survey's answer names (its «nearest: <kind> x y z, …»): [(kind, [x, y, z])]. In a chain (scout) the
    answer ends with the bag: «; bag: …» and «…; in hand …» are not part of the last find."""
    m = re.search(r"nearest: (.*)$", msg or "")
    finds = []
    for part in (m.group(1).split(", ") if m else []):
        mm = re.match(r"(.+?) (-?\d+) (-?\d+) (-?\d+)(?:$|[;|])", part.strip())
        if mm:
            finds.append((mm.group(1), [int(mm.group(2)), int(mm.group(3)), int(mm.group(4))]))
    return finds


def record_survey(c, msg):
    """A survey's finds onto its village's board (village.add_finds); (finds, how many new). Any resident's look round
    — the routine's scouting and the occupation «разведка» alike (24.11 «Тест-100» e15: the occupation's surveys wrote
    nothing, no village had a find of reeds, and the box store was «не из чего» all night)."""
    finds = survey_finds(msg)
    if not finds or c is None or getattr(c, "vid", None) is None:
        return finds, 0
    return finds, village.add_finds(c.data, c.vid, finds, c.name(c.id))


def scouted(r, c, msg, i, where):
    """A survey's answer onto the board: the nearest place of each find (berries, clay, reeds, groves by wood...)."""
    finds, new = record_survey(c, msg)
    village.mark_explored(c.data, c.vid, i)
    import stylework
    land = stylework.land_counts(msg)
    if land:
        village.set_land(c.data, c.vid, land, by=c.name(c.id))     # what lies round the village: its style's materials
    words = [FIND_WORDS.get(k, k.replace("trees ", "лес: ")) for k, _ in finds]
    village.set_done(c.data, c.vid, "scout-last", round(time.time()), c.name(c.id),
                     "разведка (%s): %s" % (where, ", ".join(words) if words else "ничего примечательного"))
    if new:
        village.diary_add(c.data, c.id, "разведал округу (%s): %s" % (where, ", ".join(words)))


def find_near(ctx, kind, far_from_center=0):
    """The board's nearest find of a kind (kind: a name or a regex over names), [x, y, z] or None."""
    c = ctx.center()
    best, bd = None, 1e9
    for k, lst in (ctx.view.get("finds") or {}).items():
        if k != kind and not re.match(kind, k):
            continue
        for f in lst:
            d = math.dist([f["pos"][0], f["pos"][-1]], c) if c else 0
            if d >= far_from_center and d < bd:
                best, bd = f["pos"], d
    return best


def gives(ctx, own_tool=False):
    """What the others want and this bot has spare: given first (the night too). own_tool: a soul's (no role to say what
    it works with) — its one knife, axe, shovel, firestarter stay with it."""
    # Not what it asks for itself (11.10 Ждана and Добрыня, both short of firewood, handed the same 2 pieces back and
    # forth for minutes).
    # A tool asked for that the asker has by now (its own want too): the want is over, closed on the board, not met again by
    # every neighbour who sees it (07.11 «Железный Брод» №49: «axe ×1» wants of eight residents, some two weeks old, their
    # axes long in their bags — five flint axes went to Мирослав one after another, the givers' own; his bag full of them)
    stale = set()
    for w in ctx.view["wants"]:
        item = w["item"]
        if (item in dict(TOOL_PLAN) or item == "firestarter") and int(w["for"]) in ctx.entries:
            try:
                rx = tool_rx(item) if item in dict(TOOL_PLAN) else r"^" + re.escape(item)
                if ctx.count(rx, int(w["for"])) >= int(w.get("n") or 1):
                    village.drop_want(ctx.data, int(w["for"]), item)
                    stale.add(id(w))
            except Exception:      # noqa: BLE001 — not known: as before
                pass
    mine = {w["item"] for w in ctx.view["wants"] if w["for"] == ctx.id and id(w) not in stale}
    for w in ctx.view["wants"]:
        if w["for"] == ctx.id or int(w["for"]) not in ctx.entries or w["item"] in mine or id(w) in stale:
            continue
        item = w["item"]
        rx = tool_rx(item) if item in dict(TOOL_PLAN) else (r"^" + re.escape(item)) if not item.startswith("^") else item
        if item == "food":
            rx = FOOD.pattern
        if item in ("clay-", "clay"):
            rx = CLAY_OK            # «глина» asked of a neighbour is red or blue: the fire clay is kept (materials.py)
        code, have = ctx.best(rx)
        keep = 1 if item in dict(TOOL_PLAN) and (item, ctx.kind()) in TOOL_PLAN else 0
        if item == "food":
            keep = 1
        if own_tool and (item in dict(TOOL_PLAN) or item == "firestarter"
                         or re.match(r"^\^?(prospectingpick|pickaxe)", item)):
            keep = max(keep, 1)     # (and its one pick: 30.10 Железный Брод №15 — the deep mine asks a neighbour's spare)
        if own_tool and item == "food":
            keep = max(keep, SHORT_KEEP - ctx.count(FOOD.pattern) + have)     # a soul keeps its 3 pieces of all it carries
        if item == "drygrass":
            keep = 8                        # its own torches and tinder; the rest goes (the player, 10.10 20:18)
        if item == "firewood":
            # Its own night by the fire (evening asks 6 when under 3) and the roast of what raw it carries stay: 18.10
            # 14:15–14:30 (e242) the same 6 firewood went Олеся → Богумила → Вышата → Олеся, 82 lines on the board in 15
            # minutes, each giving its own and asking 6 back «на ночь у костра».
            raw = ctx.count(ROOTS) + ctx.count(r"^(redmeat|bushmeat|poultry)-raw$")
            keep = max(keep, 6, roast_fuel(raw) if raw else 0)
        import charcoal_duty
        if item == "firewood" and charcoal_duty.working(ctx, ctx.rt):
            keep = CHARPIT_FIREWOOD + 4     # split for the charcoal pit (11.10 Тихон gave Ждана the pit's firewood)
        keep = max(keep, charcoal_duty.keep(ctx, code))
        keep = max(keep, building_keeps(ctx, item))     # what its own building being got together takes
        if code:
            try:
                # What its own goal in hand holds (a fired mold asked for by a neighbour: 27.10 Железный Брод).
                import occupation
                keep = max(keep, occupation.goal_holds(ctx.data, ctx.id, [code], ctx).get(code, 0))
            except Exception:      # noqa: BLE001
                pass
            try:
                # … and what its deed in hand works with (workbridge.required: its tools and stuff — 08.11 «Брод» №66:
                # a hammer or a crucible asked for is given only when its own deed does not take it)
                import workbridge
                held = (workbridge.required(ctx) or {}).get(code)
                if held:
                    keep = max(keep, int(held))
            except Exception:      # noqa: BLE001
                pass
        import sales
        keep += sales.keep(ctx, code)     # an advertised trading batch is not a free gift
        if code:
            try:
                # The guards it lacked (bagtidy.own_holds: its aims and «потом», a parked goal, what a neighbour just gave
                # it, what its own orders gathered within the hour): not the goal in hand only (24.11 «Тест-100» e20:
                # Велена's 3 sticks, handed her by Лютобор and Твердислав for her hearth, went on to Любава by the board 6 min
                # later — «ушли сами, без моего приказа: их отдало правило деревни … очагу нужны»)
                import bagtidy
                keep = max(keep, bagtidy.own_holds(ctx, [code]).get(code, 0))
            except Exception:      # noqa: BLE001
                pass
        if code and item in PLENTY_ITEMS and have >= PLENTY_TIMES * int(w["n"] or 1) + PLENTY_KEEP:
            # A cheap thing it has in plenty goes, whatever its plans reserve (09.11 «Житница» №83: Ждан's 131 dry grass
            # all «held» by his work plan and his building, Будимир by him with 31 raw meat and no tinder for a fire)
            keep = min(keep, have - int(w["n"] or 1))
        if code:                # (after the plenty rule: a word held is not a plan)
            try:
                import holds
                keep = max(keep, holds.kept(ctx.data, ctx.id, code, have))     # «придержу» — the owner's own word (e247)
            except Exception:      # noqa: BLE001
                pass
        k = min(int(w["n"]), have - keep)
        if not code or k <= 0:
            continue
        if not handoffs.can_receive(ctx.state(w["for"])):
            continue                        # given when they are free: a bot at work walks away from the giver
        a, b = ctx.pos(), ctx.pos(w["for"])
        if a and b and math.dist([a[0], a[-1]], [b[0], b[-1]]) > 80 and item != "food":
            continue                        # far apart (11.10 Добрыня was to walk 266 m back from scouting with 4 bowls)
        if give_blocked(ctx, w["for"]):
            continue                        # no way to them from about here lately (e389)
        try:
            import passledger
            if passledger.gave_us(ctx.data, ctx.id, w["for"], code):
                continue                    # the asker gave us this very thing lately: not handed back round the ring (e72)
        except Exception:      # noqa: BLE001
            pass
        try:
            no_room = not ctx.count(r"^" + re.escape(code) + "$", w["for"]) and ctx.used(w["for"]) >= 16
        except Exception:      # noqa: BLE001 — not known: as before
            no_room = False
        if no_room:
            continue                        # its bag full, none of it to add to: nothing goes in (25.10 Забава, twice)
        full = (rt_flag(ctx, "give-full") or {}).get(str(w["for"]), 0)
        if full > time.time():
            continue
        wid = w["id"]
        args = ["give", "what==" + code, "n=%d" % k, "player=" + ctx.name(w["for"])]
        yield Deed("give-%s" % wid, "отдать %s ×%d: %s" % (code, k, ctx.name(w["for"])),
                   args, night=True, hold=int(w["for"]), claim=True,
                   done=lambda rr, c, msg, wid=wid, args=args: deliveries.apply_want(rr, c, wid, args, msg),
                   fail=lambda rr, c, msg, to=w["for"]: give_failed(rr, c, to, msg))


GIVE_NO_WAY = 600           # a neighbour with no way to them from about here: not walked at again before this
PLENTY_ITEMS = ("drygrass", "stick", "cattailtops", "flaxfibers", "firewood", "soil-medium-none", "soil-low-none", "flint")
PLENTY_TIMES, PLENTY_KEEP = 3, 8    # «in plenty»: three times the ask and eight more — then given whatever is reserved


def give_failed(rt, ctx, to, msg):
    """No way to the one it was for (19.10 e389: Чеслава's «отдать firewood ×4: Богумила» began again at 20:17, 20:22
    and 20:26 from the same grove over a drop, each a minute of «no way over the land»): remembered with where from.
    Their bag full: not given again for GIVE_FULL (25.10 Железный Брод: Велимир tried Забава's full bag twice in 15 s)."""
    if re.search(r"bag is full|no room in", msg or ""):
        full = dict(rt.flag("give-full") or {})
        full[str(to)] = time.time() + GIVE_FULL
        rt.set_flag("give-full", full)
        return
    if not re.search(r"no path|no way|stuck on the way|cannot get closer|could not get through", msg or ""):
        return
    pos = ctx.pos() or [0, 0, 0]
    blocked = dict(rt.flag("give-no-way") or {})
    blocked[str(to)] = {"until": time.time() + GIVE_NO_WAY, "from": [round(pos[0]), round(pos[-1])]}
    rt.set_flag("give-no-way", blocked)


GIVE_FULL = 300             # a neighbour's full bag: not given to again before this


def rt_flag(ctx, key):
    rt = getattr(ctx, "rt", None)
    return rt.flag(key) if rt is not None else None


def give_blocked(ctx, to):
    """Given up on lately from about here (within 8 m of where the walk failed): another place, another try."""
    rt = getattr(ctx, "rt", None)
    rec = ((rt.flag("give-no-way") if rt is not None else None) or {}).get(str(to))
    if not rec or rec.get("until", 0) <= time.time():
        return False
    pos = ctx.pos()
    return not pos or math.dist([pos[0], pos[-1]], rec["from"]) <= 8


def give_no_room(ctx, d):
    """A give to a resident whose bag takes none of it: 16 places of 16 taken (the worn bags' places counted off) and no
    part stack of the thing there. Left while so, whoever's deed it is (20.10 12:03–13:50 e416: Вышата 16 of 16 — Чеслава's
    give-964 three times in a row, Твердислав's sticks, «Вышата's bag is full: nothing handed over»); its owner's tidying
    frees a place. A player is not a resident: things go at their feet."""
    argv = getattr(d, "argv", None) or []
    if argv[:1] != ["give"]:
        return False
    name = next((a[len("player="):] for a in argv if a.startswith("player=")), None)
    to = next((i for i, e in ctx.entries.items() if name and e.get("name") == name), None)
    if to is None or ctx.used(to) < 16:
        return False
    codes = [a[len("what="):].lstrip("=") for a in argv if a.startswith("what=")]
    for a in argv:
        if a.startswith("list="):
            codes += [p.split(":")[0].lstrip("=") for p in a[len("list="):].split(",") if p]
    if not codes:
        return False
    import stocks
    for i in ctx.body(to).get("bag") or []:
        code = i.get("code") or ""
        if code in codes and int(i.get("n", 1)) < stocks.stack_of(code):
            return False
    try:
        # Its body sheds its junk for it (bagjunk.py, 25.10 Железный Брод: strawberries for a hungry neighbour whose bag
        # was full of flowers and soil): the give goes once there is room.
        import bagjunk
        if not bagjunk.asked(ctx.data, to):
            bagjunk.request(ctx.data, to, ctx.id, ",".join(codes))
    except Exception:      # noqa: BLE001
        pass
    return True
