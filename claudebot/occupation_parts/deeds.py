"""Part of occupation.py (stage Д4, 28.11): timings, history, the soul's files, the locked state, and the deeds: food from the wild, garden, wood, clay, building, home.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind

SOUL_FRESH = 15 * 60        # the soul answered within this: alive
TURN_STALE = 30 * 60        # a turnBusy whose file is older than this: a turn that died, not one that runs
AUTOPILOT_AFTER = 10 * 60   # the soul silent this long (and no occupation): the old routine takes the body
FAILS_END = 2               # failures of an occupation's deeds that end it
EMPTY_GRACE = 90            # seconds an occupation may have no deed (a throttled store move, a turn of a kiln) before it ends
EMPTY_NONE = 20             # … when no deed of it is even set aside for a while — nothing to wait for (03.11 «живые
                            # жители»: 90 s of standing after its last deed, a dispatcher's «стройка» twice; a deed set
                            # aside a minute — a scout's step, a busy fire — still waits EMPTY_GRACE)
SAME_DONE = 3               # the same deed ending with the same answer this many times running: nothing comes of it
MINUTES = (5, 30, 240)      # an occupation's least, default and longest time (real minutes)
GAME_HOURS_PER_MIN = 0.5    # the server's day is 48 real minutes (mind.py: speed 30)
# (the hunger thresholds are lifetree's: SAT_EAT, SAT_FEED, SAT_STARVING, SAT_LAST — one tree for the soul and the routine)
EXHAUSTED, WEARY = 0.05, 0.15       # rest share (the character's): instinct sleeps at night below this (alive / silent)
HANDS_AFTER = 45            # the body idle this long by day: its hands find work (03.11 «живые жители»: 330 s — past
                            # the soul's two «без дела» turns — left it standing five minutes each time)
# What the fire roasts into food: meat, fish and the reeds' roots (not hide-raw: RAW_RX takes hides as well) — 21.10 lab:
# Любава starving on a mountain with six cattail roots, the instinct roasted only meat.
MEAT_RAW_RX = r"^(redmeat|bushmeat|poultry)-raw|^fishraw-|^fish-raw$|^(cattail|tule|papyrus)root$"
DIRS = ["восток", "юг", "запад", "север"]

# Answers of the mod that are no failure of a deed, as routine.Routine._failed reads them: the routine itself tries again.
BENIGN = re.compile(r"^not idle:|not loaded|loading it now|try again in a few seconds|the server restarted|dropped: the order "
                    r"came while the server was down|сервер не отвечает|occupied by \d+:\S+|workplace became occupied|"
                    r"unfinished work at smelt|replaced by order|stopped by order")
# Plain answers «nothing here» — that deed is done for this occupation (not a failure, not tried again).
NOTHING = re.compile(r"nothing to forage|foraged nothing|no ripe berries|no berry bushes|no wild \w+ within|в \d+ м нет|"
                     r"nothing ripe|рядом нет|nothing like|no fish|no bite|picked 0\b|harvested 0\b|nothing to (?:pick|do|take)|"
                     r"no food in the stores|nothing to carry|compact: 0 places|no ore lying", re.I)
# The mod's English, said in words to the soul (a little of it; the rest goes as it is, cut short).
WORDS = [(r"no path( to [-\d ]+)?", "нет пути"), (r"stuck on the way", "застрял по дороге"),
         (r"my bag is full|bag is full", "сумка полна"), (r"nothing to forage within (\d+) m[^;]*", r"в \1 м нечего собрать"),
         (r"no ripe berries in sight within (\d+) m[^;]*", r"спелых ягод на виду в \1 м нет"),
         (r"the soonest: \S+ at (-?\d+ -?\d+ -?\d+): berries ripening, ripe in about ([\d.]+) days[^;]*",
          r"ближе всех к сроку куст у \1 — зреет, поспеет дней через \2"),
         (r"the soonest: \S+ at (-?\d+ -?\d+ -?\d+): berries ripening[^;]*", r"ближе всех к сроку куст у \1 — зреет"),
         (r"the soonest: \S+ at (-?\d+ -?\d+ -?\d+): in flower, berries set in about ([\d.]+) days[^;]*",
          r"ближе всех к сроку куст у \1 — цветёт, ягоды дней через \2"),
         (r"the soonest: \S+ at (-?\d+ -?\d+ -?\d+): in flower[^;]*", r"ближе всех к сроку куст у \1 — цветёт"),
         (r"no berry bushes in sight within (\d+) m", r"ягодных кустов на виду в \1 м нет"),
         (r"no wild (\w+) within (\d+) m", r"дичи в \2 м нет"), (r"got away", "дичь ушла"),
         (r"missing ([^;]+)", r"не хватает: \1"), (r"I need an? (\w+)", r"нужен инструмент: \1"),
         (r"could not reach|cannot reach|out of (my )?reach", "не дотянуться"), (r"no level", "нет ровного места"),
         (r"ничего не вышло: ", "")]


class Cannot(Exception):
    """The occupation cannot begin or go on: its words go to the soul as the reason."""


class Finished(Exception):
    """The occupation did what it is (a walk walked, a rest rested): its words close it as done."""


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _read(p):
    return jsonio.read(p, {}, kind=dict)


def _atomic(p, value):
    # (retries: a reader holds it a moment on Windows; was 6 replaces with growing pauses 0.02…0.12 s and one last)
    jsonio.write(p, value, indent=1, retries=6, pause=0.07)


HISTORY = "occupations.jsonl"       # brain/: every occupation as it ended (occupation.json keeps only the last)
HISTORY_KEEP = 400


def history(data, bot, occ):
    """A line of an ended occupation into brain/occupations.jsonl: what, how, status and why (26.10 Железный Брод:
    Забава's goal «медная кирка» was over and occupation.json written anew by the next — why it ended, nowhere)."""
    p = os.path.join(data, "claudebots", str(int(bot)), "brain", HISTORY)
    row = {k: occ.get(k) for k in ("what", "arg", "how", "why", "status", "result", "started", "ended", "done")}
    if occ.get("by"):
        row["by"] = occ["by"]               # the elder set it (№18)
    row["need"] = (occ.get("detail") or {}).get("need")
    try:
        jsonio.append_line(p, row)
        if os.path.getsize(p) > 300 * 1024:
            with open(p, encoding="utf-8") as f:
                rows = f.readlines()[-HISTORY_KEEP:]
            with open(p, "w", encoding="utf-8") as f:
                f.writelines(rows)
    except OSError:
        pass


def ended(data, bot, occ):
    """What an occupation set up for its time is taken off as it ends, however it ends (finish, stop): «разведка руды» —
    the survey's flags in miner.json (prospector.occupation_off)."""
    if occ.get("what") != "разведка руды":
        return
    try:
        import prospector
        prospector.occupation_off(data, bot)
    except Exception:      # noqa: BLE001 — the occupation's end is written all the same
        pass


def recent_history(data, bot, n=10):
    p = os.path.join(data, "claudebots", str(int(bot)), "brain", HISTORY)
    try:
        with open(p, encoding="utf-8") as f:
            rows = f.readlines()[-n:]
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            out.append(json.loads(r))
        except ValueError:
            pass
    return out


# ---- the soul ----

def soul_path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "soul.json")


def soul(data, bot):
    return _read(soul_path(data, bot))


def soul_on(data, bot):
    return bool(soul(data, bot).get("on"))


def soul_alive(data, bot, now=None):
    """On, not limited, and in a turn now or answered within SOUL_FRESH."""
    now = time.time() if now is None else now
    s = soul(data, bot)
    if not s.get("on"):
        return False
    if s.get("limited"):
        until = _num(s.get("limitedUntil"))
        if not until or until > now:
            return False
    if s.get("turnBusy"):
        try:
            if now - os.path.getmtime(soul_path(data, bot)) < TURN_STALE:
                return True
        except OSError:
            pass
    return now - _num(s.get("lastTurn")) < SOUL_FRESH


# ---- the occupation's file ----

def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", "occupation.json")


def load(data, bot):
    return _read(path(data, bot))


@contextlib.contextmanager
def _locked(data, bot):
    """One writer at a time: the soul's handle and the wrapper (bot.py) and the routine (the service) all write it. Not got
    in 2 s (a crashed holder's lock is the OS's to drop): written anyway."""
    p = os.path.join(data, "claudebots", str(int(bot)), "brain", "occupation.lock")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a+b") as stream:
        if os.path.getsize(p) == 0:
            stream.write(b"0")
            stream.flush()
        if os.name == "nt":
            import msvcrt

            def acquire():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(stream, fcntl.LOCK_UN)
        got, deadline = False, time.monotonic() + 2
        while True:
            try:
                acquire()
                got = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.03)
        try:
            yield
        finally:
            if got:
                try:
                    release()
                except OSError:
                    pass


def update(data, bot, fn):
    """fn(occ) changes the occupation in place under the lock; False from it: nothing written. Returns the occupation."""
    with _locked(data, bot):
        occ = load(data, bot)
        if fn(occ) is not False:
            _atomic(path(data, bot), occ)
        return occ


def running(occ):
    return bool(occ) and occ.get("status") == "running"


# ---- the catalog ----

def _routine():
    import routine
    return routine


def _deed(*a, **k):
    return _routine().Deed(*a, **k)


def _start_pos(ctx, occ):
    at = (occ.get("detail") or {}).get("at")
    return at if isinstance(at, list) and len(at) == 3 else ctx.pos()


def _base(occ, rx):
    return int(((occ.get("detail") or {}).get("base") or {}).get(rx, 0))


def _more(rx, n, what):
    """«Enough» of a gathering occupation: n more of it in the bag than at its start."""
    def enough(ctx, rt, occ):
        have = ctx.count(rx)
        if have >= _base(occ, rx) + n:
            return "%s в сумке: %d (+%d)" % (what, have, have - _base(occ, rx))
        return None
    enough.rx = rx
    return enough


def d_fishing(ctx, rt, occ):
    import fishwork
    any_deed = False
    for d in fishwork.plan(ctx, rt):
        any_deed = True
        yield d
    if any_deed:
        return
    # Nothing to do: why, in words (21.10 lab: no pole and nothing to make one of — «делать было нечего», no word why).
    if not ctx.has("knife"):
        raise Cannot("рыбалке нужен нож (наживка, улов) — tool knife")
    if not ctx.count(fishwork.POLE) and fishwork.pole(ctx) is None:
        raise Cannot(fishwork.no_pole_words(ctx))
    if not ctx.center() and not fishwork.good_spot(ctx):
        raise Cannot("рыбное место ищут вокруг своей деревни; без деревни — приказ `fish` у воды, где стоишь")


def d_hunt(ctx, rt, occ):
    # Near first, as hunger() does (19.10 e378: hares and hens 50–200 m off), then the game seen farther (huntwork.py).
    import huntwork                         # (no village too: the round goes from where it stands — huntwork.book_key)
    if not huntwork.armed(ctx):
        # No weapon is no reason to stay home (19.11 «Проба»: «лука нет, на охоту не выйду» — a spear is made in a minute of
        # flint or another hard stone): the spear's own deeds first, the hunt after them
        deeds = huntwork.spear_deeds(ctx, rt)
        if deeds:
            yield from deeds
            return
    why = huntwork.weigh(ctx)               # (09.11 «Житница» №75: no hare chased with bare hands; 13.11 e40: nor hurt — a fox killed her)
    if why:
        raise Cannot(why)
    # (not fit for what bites back — a fox, a raccoon: the near game is the hare only, as a player keeps to small game)
    small = ["what=hare"] if huntwork.weigh(ctx, "fox") else []
    yield _deed("occ-hunt-near", "охота поблизости" + (": заяц" if small else ""), ["hunt", "r=64", "n=3"] + small,
                ok=r"^hunted", fine=r"got away")
    yield from huntwork.plan(ctx, rt)


HUNT_RAW_RX = r"^((redmeat|bushmeat|poultry)-raw|fishraw-.+|fish-raw)$"     # (routine.RAW_MEAT)


def _hunt_enough(ctx, rt, occ):
    """«Enough» of the hunt: a load of raw meat in the bag (huntwork.RAW_HOME), more of it than at the start — the soul
    hears it and chooses what comes next (20.10 e411 Богумила went on from an elk's 11 raw to a hare, the village hungry)."""
    import huntwork
    have, base = ctx.count(HUNT_RAW_RX), _base(occ, HUNT_RAW_RX)
    if have >= huntwork.RAW_HOME and have > base:
        return "сырого мяса в сумке: %d (+%d)" % (have, have - base)
    return None


_hunt_enough.rx = HUNT_RAW_RX


def d_berries(ctx, rt, occ):
    # The bushes in sight picked as a player picks them (src/Bushes.cs, «Инженер 3» 19.10), then a look wider round.
    yield _deed("occ-bush-pick", "собрать ягоды с кустов на виду", ["bush", "act=pick", "n=16", "r=32"])
    import ripebush                         # the ripe ones the village remembers, up to 250 m (08.11 «Брод» №71)
    d = ripebush.deed(ctx, "occ-ripe-bushes", "к спелым ягодам")
    if d is not None:
        yield d
    yield _deed("occ-forage-berry", "поискать ягоды вокруг", ["forage", "what=berry", "r=48", "n=12"],
                ok=r"foraged \S+ x\d")


def d_roots(ctx, rt, occ):
    """Reeds' roots for food (21.10 lab: Тимофей hungry — «занятие рогоз… такого занятия нет», the skill `roots` was
    there): the stems cut (the tops go to baskets and ropes), the roots dug next, then roasted on a fire."""
    if not (ctx.has("knife") or ctx.has("scythe")):
        raise Cannot("рогоз режут ножом — ножа нет: tool knife")
    yield _deed("occ-roots", "срезать рогоз и выкопать корни", ["roots", "n=8"], fine=r"рогоза|только посаженные|не дотянуться")
    if ctx.count(r"^(cattail|tule|papyrus)root$"):
        yield _deed("occ-roots-cook", "пожарить корни", ["cook"])


def _forage(what, label):
    def deeds(ctx, rt, occ):
        at = _start_pos(ctx, occ)
        if not at:
            return
        # Here, then rings of 40 and 80 m; a place the village found empty lately is passed over (foragespots.py, 03.11
        # прогон ×1: 29 «nothing to forage» in 4 days — the same picked-over places looked at again and again); all of
        # them empty — the occupation fails, and the dispatcher gives roots, fish or game instead.
        import foragespots
        sides = ((1, 0), (0, 1), (-1, 0), (0, -1))
        spots = [(at[0], at[-1], "здесь")] + [(at[0] + d * dx, at[-1] + d * dz, "в %d м на %s" % (d, DIRS[i]))
                                              for d in (40, 80, 120, 160) for i, (dx, dz) in enumerate(sides)]
        left = [(i, s) for i, s in enumerate(spots) if not foragespots.empty(ctx.data, s[0], s[1])]
        if not left or foragespots.exhausted(ctx.data, at):
            raise Cannot("вокруг на 160 м всё собрано недавно — корни рогоза, рыбалка или охота")
        # Only the places the order reaches from where the body stands now (e48: the rings are counted from where the
        # occupation began; the body went 150 m off, and «that place is 205 m away (more than 160)» came three times); none
        # within reach — the nearest is walked to first, as a player goes to the place and looks there.
        here = ctx.pos()
        reach = [(i, s) for i, s in left if foragespots.reachable(here, s[0], s[1])]
        if not reach:
            i, (x, z, where) = min(left, key=lambda t: math.dist([here[0], here[-1]], [t[1][0], t[1][1]]))
            yield foragespots.approach(x, z, "occ-forage-go-%d" % i, "дойти до места сбора (%s)" % where)
            return
        for i, (x, z, where) in reach:
            yield _deed("occ-forage-%s-%d" % (what, i), "%s (%s)" % (label, where),
                        ["forage", "what=" + what, "x=%d" % x, "z=%d" % z, "r=32", "n=12"], ok=r"foraged \S+ x\d",
                        fail=foragespots.failed(x, z), done=foragespots.done(x, z))
    return deeds


def d_orchard(ctx, rt, occ):
    import orchardwork
    if not orchardwork.kept_by(ctx.data, ctx.id):
        # (09.11 «Житница» №73: nobody keeps an orchard; the resident takes a free one of its
        # place, a wild grove the village marked included, else lays out a new one by the village: «сад заложить»)
        if orchardwork.take_free(ctx.data, ctx.id, ctx.pos() if hasattr(ctx, "pos") else None) is None:
            yield _deed("occ-orchard-found", "заложить сад у деревни (его веду я)", ["сад", "заложить"],
                        ok=r"заведён")
            return
    import lifetree
    if lifetree.sleep_night(ctx):           # (no sleep: at night with a torch, as a player — 17.11 №3)
        raise Cannot("ночь: в саду ничего не видно, до утра")
    yield from orchardwork.deeds(ctx, rt)


def d_seeds(ctx, rt, occ):
    """Seeds for the garden from the wild crops round the village (seedwork.py; 25.10: the unripe broken for
    their seeds while the food holds out)."""
    import seedwork
    any_deed = False
    for d in seedwork.deeds(ctx, rt, occ):
        any_deed = True
        yield d
    if not any_deed:
        why = seedwork.why_nothing(ctx)
        if int((occ or {}).get("done") or 0):
            raise Finished(why)             # (something sown or gathered before the crops round ran out)
        raise Cannot(why)


def _seeds_enough(ctx, rt, occ):
    """«Enough» of the seeds: the garden sown full since the start (the board's last look), or a load more of seeds."""
    import seedwork
    rec = (ctx.view.get("done") or {}).get(seedwork.DONE_KEY)
    if isinstance(rec, dict) and int(rec.get("n") or 0) <= 0 and _num(rec.get("at")) >= _num(occ.get("started")) - 1:
        return "грядки засеяны, пустых нет"
    have, base = ctx.count(r"^seeds-"), _base(occ, r"^seeds-")
    if have >= base + seedwork.SEEDS_ENOUGH:
        return "семян в сумке: %d (+%d)" % (have, have - base)
    return None


_seeds_enough.rx = r"^seeds-"


BEDS_PER_RESIDENT = 8       # the village's beds wanted: a module of 3 × 3 a resident (09.11 «Житница» №78)


def village_beds(ctx):
    """The beds of the place's gardens on the board: their cells, less the pond modules' water ones."""
    n = 0
    for p in (getattr(ctx, "view", None) or {}).get("plots") or []:
        a = p.get("area")
        if isinstance(a, list) and len(a) == 4 and "огород" in str(p.get("purpose") or ""):
            n += (abs(a[2] - a[0]) + 1) * (abs(a[3] - a[1]) + 1) - len(p.get("centres") or [])
    return n


def field_asleep(ctx):
    """The village's field asleep for the season (farmseason.winter_idle, as gardensite.order judges a new garden: nothing
    grows today and no sowing of the seeds carried opens within two days). False when it cannot be told."""
    try:
        import farmseason
        data = getattr(ctx, "data", None)
        if not data:
            return False
        view = getattr(ctx, "view", None) or {}
        fc = farmseason.forecast(data, view.get("center") or ctx.pos())
        have = sorted({m.group(1) for c, _ in ctx.bag() for m in [re.match(r"^seeds-([a-z]+)$", c or "")] if m})
        return bool(farmseason.winter_idle(fc, have or None))
    except Exception:      # noqa: BLE001 — no forecast, no bag view: not judged
        return False


def garden_more(ctx, rt):
    """A new garden of modules when the beds there are all sown and the village wants more (seeds in the bag or the
    store): seeds taken first, then `till new=true` (gardensite: a pond's modules, else a plot by the village). None —
    enough beds, or no seeds anywhere (09.11 «Житница» №78: Забава's «огород» ended «всё посеянное растёт» with flax,
    spelt, rye, turnip and fennel seeds in stock and nine beds for eight residents)."""
    try:
        want = BEDS_PER_RESIDENT * max(1, len(ctx.residents()))
    except Exception:      # noqa: BLE001
        want = BEDS_PER_RESIDENT
    if village_beds(ctx) >= want:
        return None
    aside = (rt.st.get("aside") or {}) if rt is not None else {}
    if aside.get("garden-more", 0) > time.time():
        return None
    if field_asleep(ctx):
        # Nothing sown grows now: no new garden, no seeds fetched for it (24.11 «Проба» e280: Василиса's «огород» in the
        # winter — «взять семена со склада — на новый огород», then gardensite «пахать и сеять сейчас впустую», the seeds
        # back to the store with the bag's tidying, and the same at the next «огород»; walking 76–94 % of the hour).
        return None
    if ctx.count(r"^seeds-") >= 4:
        return _deed("garden-more", "огород мал (%d грядок на деревню, нужно %d) — заложить новый модулями" % (
            village_beds(ctx), want), ["till", "new=true"], ok=r"tilled [1-9]|sowed [1-9]|placed [1-9]|dug [1-9]",
            fail=lambda r, c, msg: r.st.setdefault("aside", {}).__setitem__("garden-more", time.time() + 1800))
    try:
        import crafttrees
        d = crafttrees._store_rx(ctx, r"^seeds-", 16) if crafttrees.stored_count(ctx, r"^seeds-") >= 4 else None
    except Exception:      # noqa: BLE001
        d = None
    if d is not None:
        d.key, d.label = "garden-more-seeds", "взять семена со склада — на новый огород"
    return d


def d_garden(ctx, rt, occ):
    any_deed = False
    for d in _routine().garden(ctx, rt, ctx.stage()):
        any_deed = True
        yield d
    if any_deed:
        return
    d = garden_more(ctx, rt)
    if d is not None:
        yield d
        return
    # Nothing to do in a winter's field: the season in words, by the game's forecast for the place (25.10:
    # «сезоны» — in the winter the soul did not know why the garden stood empty): «Зима (3 марта): в поле не растёт —
    # ночью −14, днём −1; сеять можно будет с 8 марта (через 5 дней): морковь, пастернак.»
    import farmseason
    fc = farmseason.forecast(ctx.data, ctx.pos())
    have = sorted({m.group(1) for c, _ in ctx.bag() for m in [re.match(r"^seeds-([a-z]+)$", c)] if m})
    if farmseason.winter_idle(fc, have or None):
        # (22.11.2026: told to the board, so the village's need «огород» rests till the next look — villageneeds._winter_field)
        try:
            if getattr(ctx, "vid", None) is not None:
                import village
                village.set_done(ctx.data, ctx.vid, "garden-winter", round(time.time()))
        except Exception:      # noqa: BLE001
            pass
        raise Cannot(farmseason.field_words(fc, have or None))
    said = garden_words(ctx, rt, have)
    if said:
        raise Finished(said)


def garden_words(ctx, rt, have=()):
    """Why the garden has nothing to do now, from the body's own last look at the beds (routine.garden: garden-growing,
    garden-empty, garden-at), in words — «всё посеянное растёт: лён 3,9 из 9 (13 гр.); 22 грядки пусты (14 заросли
    травой) — семян нет: занятие «семена»; снова осмотр через 12 мин» — or "" with no look yet (01.11 Железный Брод
    №37: Забава's «огород» ended «тело не нашло, за что тут взяться (… нужна мотыга)», a hoe in her bag, and her agent
    called the overseer for the hoe; the beds all grew and the empty ones had no seed)."""
    import farmseason
    flag = rt.flag if rt is not None and hasattr(rt, "flag") else (lambda k, d=None: d)
    growing = flag("garden-growing") or {}
    empty, grown_over = (flag("garden-empty") or [0, 0])[:2]
    if not growing and not empty:
        return ""
    out = []
    if growing:
        out.append("всё посеянное растёт: " + ", ".join(
            "%s %s из %d (%d гр.)" % (farmseason.RU.get(c, c), ("%.1f" % st).replace(".", ","), n_st, beds)
            for c, (beds, st, n_st) in sorted(growing.items(), key=lambda kv: -kv[1][0])))
    if empty:
        one = empty % 10 == 1 and empty % 100 != 11
        few = 2 <= empty % 10 <= 4 and not 12 <= empty % 100 <= 14
        part = "%d %s" % (empty, "грядка пуста" if one else "грядки пусты" if few else "грядок пусты")
        if grown_over:
            part += " (%d заросли травой — сначала выполоть: harvest weeds=true)" % grown_over
        part += " — семена есть: %s" % farmseason.names(have) if have else " — семян нет: занятие «семена»"
        out.append(part)
    at = _num(flag("garden-at"))
    if at:
        left = int(max(0, at + 1800 - time.time()) // 60)
        out.append("снова осмотр грядок через %d мин" % left if left else "осмотр грядок — сейчас")
    return "; ".join(out)


def _axe_first(ctx):
    """No axe in the bag: a stone one knapped when there is flint, as a player makes his first axe — else the reason in
    words (20.10 lab: Будимир's «дрова» ended «делать было нечего» with a flint in his bag and no word of the axe)."""
    if ctx.count(r"^axehead-") or ctx.count(r"^flint$"):
        return _deed("tool-axe", "сделать каменный топор", ["tool", "axe"], ok=r"crafted [1-9] axe")
    raise Cannot("нет топора, а для каменного нет кремня — кремень лежит на земле (flint), топор потом: tool axe")


def d_firewood(ctx, rt, occ):
    # The village's fuel is enough (17.11 «Проба» Ульяна took «дрова» again and again for «зима близко, дров около четверти»,
    # with 142 firewood in the piles; the elder: «дрова мне не нужны»): said in counts. A player's errand (от=) is done anyway.
    if not (occ or {}).get("by"):
        import fuelbudget
        if fuelbudget.enough(ctx):
            import storeknow
            n = fuelbudget.need(ctx)
            with storeknow.words(ctx.data, ctx.id):     # (the counts are words: what it knows of)
                h = fuelbudget.have(ctx)
                note = storeknow.note(ctx.data)
            raise Cannot("дров хватает: у деревни дров %d%s%s при нужных на зиму ≈%d — колоть впрок не надо; нужны для дела — "
                         "бери со склада (getstore / из поленницы)" % (
                             h["firewood"], (" и торфа %d" % h["peat"]) if h["peat"] else "", note, n))
    if not ctx.has("axe"):
        yield _axe_first(ctx)
        return
    yield _routine().gather_land(ctx, "firewood", 16)


def d_logs(ctx, rt, occ):
    yield _routine().woodcut(ctx, ctx.wood())


def d_sticks(ctx, rt, occ):
    yield _routine().gather_land(ctx, "stick", 16)


def d_peat(ctx, rt, occ):
    """Peat dug where it is seen (13.11 «Проба» Гостомысл: «занятие торф» ×2 — «такого занятия нет»; fuel for the fires, the
    owner's rule: peat and logs, not sticks): the village's `digpeat` deed (routine.peat_deed), peat not set aside."""
    r = _routine()
    # (17.11 «Проба» Ульяна, Зарево: the old «искал недавно и не нашёл» blocked her twice with the elder leading her to a
    # deposit, and said «дрова или брёвна» with 142 firewood in the piles. The memory is of a place and a time: peat_free
    # looks again from 96+ m away, after a player spoke of peat, when peat was found near since, and, being her own
    # choice, from the same spot after ten minutes.)
    # Known peat first (17.11, Ульяна shown a seam by the elder): the nearest place she remembers or the village found, walked
    # to, then looked at and dug from there — before the memory of an older look from elsewhere and before any other work.
    # A shovel first, as a player takes his (18.11 «Проба» the elder: «если копаете землю обязательно используйте
    # инструмент»; Забава: «Землю без лопаты не копаю, своей нет»): the store's, a stone one knapped, or asked for.
    tool = r.peat_shovel(ctx)
    if tool is False:
        raise Cannot("лопаты нет: на складе не нашлось, сколоть не из чего (кремень и палка), просьба о лопате соседям "
                     "уже висит — торф копают лопатой, не руками; пока другое дело")
    if tool is not None:
        yield tool
        return
    walk = r.peat_walk(ctx)
    if walk is not None:
        yield walk
        return
    at_known = bool(r.peat_spots(ctx)) and r.peat_spots(ctx)[0][0] <= r.PEAT_AT_SPOT      # standing at a place not yet found empty
    if not at_known and not r.peat_free(ctx, deliberate=True):
        import fuelbudget
        import storeknow
        with storeknow.words(ctx.data, ctx.id):
            fuel = fuelbudget.short_words(ctx) + storeknow.note(ctx.data)
        raise Cannot("торфа здесь не видно — смотрела отсюда только что и не нашла (он не растёт заново); %s. Посмотреть "
                     "снова: отойти от этого места метров на сто или пусть игрок покажет залежь (его слово о торфе "
                     "снимает память), через десять минут — и отсюда" % (
                         (fuel + " — торф не срочен") if fuelbudget.enough(ctx)
                         else fuel + ": дрова или брёвна на топливо" if fuel else "дрова или брёвна на топливо"))
    yield r.peat_deed(ctx, 16)


CLAY_ENOUGH = 64            # a full stack of clay in the bag: the occupation «глина» has dug enough


def d_clay(ctx, rt, occ):
    # Not on and on while the occupation lasts (15.11 «Проба» Зарево: Гостомысл's «глина 20» dug 81, then 150 — the bag
    # overflowed, the rest lay on the ground): a stack in the bag ends it; take it to the store or form with it.
    have = ctx.count(r"^clay-")
    if have >= CLAY_ENOUGH:
        raise Finished("глины в сумке %d — хватит; отнеси на склад (storeall) или лепи (form)" % have)
    r = _routine()
    r.clay_free(ctx, deliberate=True)
    d = r.gather_land(ctx, "clay", CLAY_ENOUGH - have)
    if d is None:
        raise Cannot("глине некуда в сумке — сначала освободи место (storeall)")
    if (rt.st.get("aside") or {}).get(d.key, 0) > time.time() and d.key in r.CLAY_KEYS:
        # The dig set aside after a look that saw none (24.11 «Тест-100» e7, e9: Олеся read «уже пробовал(а) и не вышло:
        # накопать глины» and asked the village where the clay is): what a player does next, in words — look farther.
        look = r.clay_looked(ctx)
        ago = int((time.time() - look[2]) // 60) if look else None
        raise Cannot("глины на виду нет: смотрел(а) %sи до 48 м не увидел(а). Найти самому: `где глина` — глаза видят "
                     "поверхность до 128 м; не видно — `занятие поход <север|восток|юг|запад> 'глина'` (сам дойдёт и встанет, "
                     "где увидит), потом снова `занятие глина` — копает там, где стоишь" % (
                         "здесь %d мин назад " % ago if ago is not None else ""))
    yield d


def d_ore(ctx, rt, occ):
    yield from _routine().copper_finds(ctx, rt)


def d_build(ctx, rt, occ):
    """The village's buildings (31.10 Железный Брод №26): its own begun one finished (what it lacks brought, the roof's
    bales tied and mown); none — a board project taken, while fewer than routine.BUILDS_AT_ONCE others build; else, and
    while its own waits, what the builders asked for brought (commonboard.build_help)."""
    r = _routine()
    n = 0
    for d in r.finish_huts(ctx, rt):
        n += 1
        yield d
    if not r.begun_builds(rt):              # one building at a time, as the carpenter (no second one begun)
        for d in r.projects_work(ctx, rt, ctx.wood(), dry=bool(((occ or {}).get("detail") or {}).get("dry")),
                                 new=r.build_room(ctx)):
            n += 1
            yield d
    import commonboard
    for d in commonboard.build_help(ctx, rt):
        n += 1
        yield d
    if not n:
        # Its begun build waits for what is not to be had now (finish_huts: build_waits — no firewood in the stores,
        # nothing to split it from): the occupation ends with that reason, not «делать было нечего» after failed crafts.
        waits = [rec["wait"] for rec in (rt.st.get("huts") or {}).values() if rec.get("wait") and not rec.get("complete")]
        if waits:
            raise Cannot("стройка ждёт — " + waits[0] + "; это записано на доске заказов")
        # No building to do: the village's roads (architect v2, 23.11.2026 — its streets and the paths to the doors).
        for d in d_road(ctx, rt, occ, quiet=True):
            n += 1
            yield d
    if not n:
        # The elder's «стройка» of one project (arg = its number) that another leads: said where it stands and who leads
        # it, not «делать было нечего» (23.11 «Проба» e274: Марфа on the orchard's fence №278, Ярополк its builder, the
        # draft refused by the land for a week — her agent tried `build` with no cells).
        import village
        pid = str((occ or {}).get("arg") or "").strip()
        p = next((q for q in village.projects(ctx.view or {}, states=tuple(village.PROJECT_RU)) if str(q.get("id")) == pid),
                 None) if pid.isdigit() else None
        if p is not None and p.get("builder") not in (None, ctx.id) and p.get("state") not in ("done", "dropped"):
            raise Cannot("заказ %s «%s» (%s) ведёт %s — его распорядок разметит и поставит сам, своими руками ставить не нужно%s; "
                         "помочь — принести, что он просит" % (
                             p["id"], p.get("title"), village.PROJECT_RU.get(p.get("state"), p.get("state")),
                             p.get("builderName") or p.get("builder"),
                             "; разметка пока не выходит: " + str(p["draftWhy"])[:160] if p.get("draftWhy") else ""))


def d_road(ctx, rt, occ, quiet=False):
    """The village's roads (roadwork, roadplan; architect v2, 23.11.2026): a road nobody leads taken, the one this
    resident leads surveyed, cleared and paved section by section; the others' sections helped with (trees, cuts)."""
    import roadwork
    n = 0
    for d in roadwork.plan(ctx, rt):
        n += 1
        yield d
    if not n:
        for d in roadwork.help_plan(ctx, rt):
            n += 1
            yield d
    if not n and not quiet:
        open_roads = [p for p in (ctx.view.get("projects") or []) if p.get("road") and p.get("state") not in ("done", "dropped")]
        mine = next((p for p in open_roads if p.get("builder") == ctx.id), None)
        if mine is not None:
            why = ((mine.get("road") or {}).get("blocked") or {}).get("why") or "следующий участок ещё не готов"
            raise Cannot("своя дорога «%s» стоит: %s (дорога %s)" % (mine.get("title") or mine["id"], str(why)[:200], mine["id"]))
        raise Cannot("дорог деревни в работе нет" if not open_roads else
                     "дороги деревни ведут другие, помочь сейчас нечем (%d в заказах)" % len(open_roads))


CELLAR_VESSELS = 2      # vessels for food in the cellar before it is shut (cellartree.IN_CELLAR)


def d_cellar(ctx, rt, occ):
    """The village's cellar (cellartree.py, 25.10: food keeps longer): dug by the store and lined, two storage
    vessels formed, fired and set in, the doorway shut — the trees «погреб», «сосуд», «сосуд в погребе», as «цель»: nothing
    to do from here ends with what is missing and why (25.10 Железный Брод: Велимир's cellar dug, 8 bricks of 33, the dry
    grass asked of the neighbours — the occupation ended «делать было нечего» twice, no word why)."""
    yield from d_goal(ctx, rt, _cellar_goal(occ))


def _cellar_goal(occ):
    return dict(occ, arg="сосуд_в_погребе*%d" % CELLAR_VESSELS)


def w_cellar(ctx, rt, occ):
    return w_goal(ctx, rt, _cellar_goal(occ))


def _cellar_enough(ctx, rt, occ):
    import skilltree
    k = skilltree.have(ctx, "сосуд в погребе")
    return "погреб закрыт, сосудов для еды в нём: %d" % k if k >= CELLAR_VESSELS else None


def d_home(ctx, rt, occ):
    """Its own home (docs/soul.md «Дом»): begun — built on; none — drafted (the soul is asked to draw it: the routine builds
    its last drawing for it), got together and built; standing — furnished, its crockery and its chest in order."""
    r = _routine()
    me = ctx.id
    rec = (rt.st.get("huts") or {}).get(str(me)) or {}
    if not ctx.hut_center():
        # No village: the hut goes by where it stood when it chose to build (21.10: «Дом без деревни строить
        # можно»; Любава and Марфа had «это дело деревни, а ты живёшь не в деревне»).
        at = _start_pos(ctx, occ)
        if not at:
            raise Cannot("не видно, где ты стоишь — оглядись и начни снова")
        import village
        village.set_camp(ctx.data, me, ctx.name(me), at)
        ctx.members.setdefault(str(me), {})["camp"] = [int(at[0]), int(at[-1])]
    if not ctx.home():
        if rec.get("plan") and not rec.get("complete"):
            yield from r.finish_huts(ctx, rt, only=me)
            return
        for other in ctx.residents():
            # Begun for it by a neighbour's routine (a carpenter of the old playbook): his to finish, not a second hut.
            orec = ((_read(os.path.join(ctx.data, "claudebots", str(other), "brain", "routine.json")).get("huts") or {})
                    .get(str(me)) or {}) if other != me else {}
            if orec.get("plan") and not orec.get("complete"):
                raise Cannot("твой дом уже начал строить %s — он его и достроит" % ctx.name(other))
        # The village architect drew its home (a board order «home»=me, village_architect.py): built by that plan.
        import village
        for p in village.projects(getattr(ctx, "view", None) or {}):
            if p.get("architect") and p.get("plan") and str(p.get("home")) == str(me) and p.get("builder") in (None, me):
                spec = r.project_spec(ctx, rt, p, ctx.wood())
                if spec:
                    yield from r.hut(ctx, rt, "p%d" % p["id"], ctx.wood(), spec)
                    return
        yield from r.hut(ctx, rt, me, ctx.wood())
        return
    if rec.get("plan") and not rec.get("complete"):
        yield from r.finish_huts(ctx, rt, only=me)
        return
    import homes
    yield from homes.furnish(ctx, rt, only=me)
    yield from homes.kit_clear(ctx, rt)
    yield from homes.kit_down(ctx, rt)
    yield from homes.chest_tidy(ctx, rt)
