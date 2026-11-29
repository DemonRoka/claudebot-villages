"""Меню дел — «что сейчас стоит сделать и почему» в ходе души без дела (решение от 17.11 №1: «меню дел — да;
выбирает сам житель»; docs/architecture-review-2026-11-17.md, часть 4, пункт В).

На «Пробе» 11–16.11 житель без занятия получал «[без дела] Стоишь, руки пустые» — и ни слова о том, что деревне нужно:
из 581 таких хода 201 кончился вообще без приказа телу («жду», «стою», «до утра»). Haiku плохо придумывает дело с нуля,
но хорошо выбирает из списка. Здесь — этот список: 3–5 дел, каждое проверено кодом заранее — занятие есть, начать его
можно здесь и сейчас (precheck: инструмент, деревня; сухой прогон первых шагов: есть из чего, есть где). Урок «Железного
Брода» (25.10): дело, которое нельзя начать, хуже, чем никакого, — такое в меню не попадает.

Откуда дела:
- «потом» жителя (goals.later) — то, что он сам себе отложил, обещал, наметил на день;
- нужды деревни — те же 28 проверок, что у слоя работы (villageneeds.NEEDS: еда, посуда, растопка, склады, огород, стройка,
  доска, впрок…), но не одна первая, а все, что проходят; занятое соседом — мимо;
- свет: в темноте без горящего факела — сделать или зажечь его (решение №3: ночью работают, как игроки);
- EXTRA — сюда другие слои кладут свои источники: fn(rt, ctx, now) → [item] (слой работы, архитектор).
И всегда последней строкой — «своё».

Ничего не навязывается: меню — только строки хода. Житель выбирает сам, по нраву, или делает своё.

Когда: occupation.soul_tick — жителю с душой без занятия и без срочного, раз в EVERY с; occupation.finish — сразу, когда занятие
кончилось (ход «[занятие] …» придёт с меню). Пишется в claudebots/N/brain/menu.json; ход души (brains._soul_prompt)
читает его, если повод хода — «без дела», пробуждение, утро или конец занятия, а занятия сейчас нет.
"""
import jsonio
import os
import re
import time

FILE = "menu.json"
EVERY = 90                  # seconds between two counts for one idle resident (a count is 0.3–1 s on «Проба»'s data)
FRESH = 300                 # a count this old is still shown in a turn
MAX = 5                     # options at most (and «своё» after them)
NEED_MAX = 4                # of them from the village's needs
LATER_TRIES = 3             # items of its «потом» dry-run at most in one count
DUSK, DAWN = 20.0, 5.0      # the dark (turnfacts.DUSK/DAWN)
LIT_RX = r"^torch-.*-lit-"
UNLIT_RX = r"^torch-.*-extinct-"
EXTRA = []                  # fn(rt, ctx, now) -> [{"title", "why", "cmd", "src"}]: other layers' options


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def _write(data, bot, rec):
    p = path(data, bot)
    try:
        jsonio.write(p, rec, indent=1)
    except OSError:
        pass


def read(data, bot):
    return jsonio.read(path(data, bot), {}, kind=dict)


# ---- commands ----

def command_of(key, arg):
    """What the soul writes to begin it: `хочу <цель> [N] да` for a tree's goal, else `занятие <что> [арг]`."""
    if key == "цель":
        import occupation
        tid, n = occupation.goal_arg({"arg": arg})
        return "хочу %s%s да" % (tid, " %d" % n if n > 1 else "")
    return "занятие %s%s" % (key, (" " + str(arg)) if arg else "")


def title_of(key, arg):
    if key == "цель":
        import occupation
        return occupation.goal_arg({"arg": arg})[0]
    return key + ((" " + str(arg)) if arg else "")


# ---- the dry check: can it begin here and now ----

# What came to nothing lately is not offered again (17.11, the chief engineer by liveliness.py: of «Проба»'s 380 «done»
# goals 227 were empty — «уже есть», «уже пробовал», «тело не нашло»): its own occupation of the same thing failed or came
# empty within OWN_SPOIL; a neighbour's came empty here (the place is the same for all) within PLACE_SPOIL; one it stopped
# itself a moment ago — its choice stands STOPPED_SPOIL.
OWN_SPOIL = 2 * 3600
PLACE_SPOIL = 3600
STOPPED_SPOIL = 600
HISTORY_TAIL = 80           # last lines of each occupations.jsonl looked at
EMPTY_RX = re.compile(r"уже есть|уже пробовал|тело не нашло|нечего делать|делать было нечего|не нашло, за что", re.I)


def _same(row, key, arg):
    if row.get("what") != key:
        return False
    if key == "цель":
        import occupation
        return occupation.goal_arg(row)[0] == occupation.goal_arg({"arg": arg})[0]
    return str(row.get("arg") or "") == str(arg or "")


def _tail(data, bot):
    import occupation
    p = os.path.join(data, "claudebots", str(int(bot)), "brain", occupation.HISTORY)
    return jsonio.tail(p, n=HISTORY_TAIL, size=64 * 1024, kind=dict)


def spoiled(ctx, key, arg, now, tails=None):
    """Why this is not offered now (words), or None: it came to nothing lately — its own, or a neighbour's here."""
    tails = {} if tails is None else tails
    for r in [ctx.id] + [x for x in ctx.residents() if x != ctx.id]:
        if r not in tails:
            tails[r] = _tail(ctx.data, r)
        for row in reversed(tails[r]):
            if not _same(row, key, arg):
                continue
            ago = now - float(row.get("ended") or 0)
            res = str(row.get("result") or "")
            st = row.get("status")
            empty = st == "done" and EMPTY_RX.search(res)
            if r == ctx.id:
                if (st == "failed" or empty) and ago < OWN_SPOIL:
                    return "%s %d мин назад: %s" % ("не вышло" if st == "failed" else "пусто", ago // 60, res[:80])
                if st == "stopped" and ago < STOPPED_SPOIL:
                    return "сам(а) остановил(а) %d мин назад" % (ago // 60)
            elif empty and ago < PLACE_SPOIL:
                return "у %s пусто %d мин назад: %s" % (ctx.name(r), ago // 60, res[:80])
            break                           # (its latest of the same thing decides)
    return None


def have_already(ctx, key, arg):
    """A tree's goal whose thing is already at hand (skilltree.have — the bag, the stores it knows): «уже есть»."""
    if key != "цель":
        return False
    try:
        import occupation
        import skilltree
        tid, n = occupation.goal_arg({"arg": arg})
        return skilltree.have(ctx, tid) >= n
    except Exception:      # noqa: BLE001 — cannot judge: the dry run decides
        return False


HAVE_WORDS = "уже есть"
STOPPED_WORDS = "сам(а) остановил(а)"     # (the start of spoiled's words for its own stop)
GOAL_NO = "так не выйдет"                 # (goals.explain's words: no way goes from here to the goal)
GOAL_NO_MAX = 160


def goal_refusal(rt, ctx, key, arg):
    """A goal («цель») the graph check refuses — the words `хочу <цель>` would answer (goals.check ok False: no way goes
    from here, its root unknown): «так не выйдет: <корень>»; None for an occupation, a goal that may begin, a check that
    cannot judge. The dry run (villageneeds.doable) looks at the first deeds only, and they can be usable while the goal as a
    whole cannot be reached (22.11 «Проба», валундрагм: «железная наковальня» offered as startable — its first deed, forging
    the blooms into ingots, could be taken — while `хочу железная наковальня` answered «так не выйдет»; the resident then
    asked a neighbour for a hammer «for the anvil»). The menu and `хочу` say the same now."""
    if key != "цель":
        return None
    # Once per goal in a look (a ctx is one tick's snapshot): the dispatcher's choice and the menu after it ask the same
    # goals, and a check walks the whole chain — up to 1.4 s on «Проба» (23.11, Лука: «железная наковальня»).
    seen = getattr(ctx, "_goal_refusals", None)
    if seen is None:
        seen = {}
        try:
            ctx._goal_refusals = seen
        except Exception:      # noqa: BLE001 — a ctx that takes no attribute: checked every time
            pass
    if arg not in seen:
        seen[arg] = _goal_refusal(rt, ctx, arg)
    return seen[arg]


def _goal_refusal(rt, ctx, arg):
    try:
        import goals
        import occupation
        tid, n = occupation.goal_arg({"arg": arg})
        chk = goals.check(ctx, rt, tid, n, ctx.data)
    except Exception:      # noqa: BLE001 — a check that cannot judge: the dry run decides
        return None
    if not isinstance(chk, dict) or chk.get("ok") is not False or chk.get("done"):
        return None
    words = str(chk.get("words") or "").strip()
    if GOAL_NO + ": " in words:
        words = words.split(GOAL_NO + ": ", 1)[1].split(". Весь план", 1)[0]
    elif "не начинаю: " in words:
        words = words.split("не начинаю: ", 1)[1]
    words = words[:GOAL_NO_MAX] + ("…" if len(words) > GOAL_NO_MAX else "")
    return "%s: %s" % (GOAL_NO, words) if words else GOAL_NO


def why_not(rt, ctx, key, arg, now):
    """None when the occupation can begin here and now, else the short words why not: no such occupation, spoiled (its
    words), «уже есть», the precheck's refusal, a goal the graph check refuses (goal_refusal), the dry run's
    (villageneeds.doable_why)."""
    import villageneeds
    import occupation
    e = occupation.BY_KEY.get(key)
    if e is None:
        return "такого занятия нет"
    tails = getattr(ctx, "_menu_tails", None)
    if tails is None:
        tails = {}
        try:
            ctx._menu_tails = tails
        except Exception:      # noqa: BLE001
            pass
    sp = spoiled(ctx, key, arg, now, tails)
    if sp:
        return sp
    if have_already(ctx, key, arg):
        return HAVE_WORDS
    try:
        pre = occupation.precheck(ctx.data, ctx.id, e, arg, state=ctx.state())
        if pre:
            return str(pre)
    except Exception:      # noqa: BLE001 — a precheck that cannot judge: not offered
        return "не удалось проверить"
    refused = goal_refusal(rt, ctx, key, arg)
    if refused:
        return refused
    if villageneeds.doable(rt, ctx, key, arg, now):
        return None
    try:
        return villageneeds.doable_why(rt, ctx, key, arg, now) or villageneeds.NO_START
    except Exception:      # noqa: BLE001
        return villageneeds.NO_START


def startable(rt, ctx, key, arg, now):
    """The occupation exists, nothing of the same came to nothing lately (spoiled), its goal's thing is not at hand already,
    its precheck passes (tool, village, food for a trek…) and its first deeds have one the body could take now
    (villageneeds.doable: «enough» already, «cannot», nothing to take — not offered). Why not: why_not."""
    return why_not(rt, ctx, key, arg, now) is None


# ---- the sources ----

def from_later(rt, ctx, now):
    """Its own «потом» (goals.py): what it put off, promised, planned — the items not waiting after a failure."""
    import goals
    out, tried = [], 0
    for it in goals.later(ctx.data, ctx.id, now):
        if float(it.get("next") or 0) > now:
            continue
        if tried >= LATER_TRIES:
            break                           # (a dry run each: the first few only)
        tried += 1
        key, arg = it.get("what"), it.get("arg") or ""
        if startable(rt, ctx, key, arg, now):
            how = {"обещание": "ты обещал(а)", "просьба": "тебя просили", "план": "твой план дня"}.get(it.get("src"),
                                                                                                    "ты отложил(а) на потом")
            out.append({"src": "потом", "title": goals.item_words(it), "why": how, "cmd": command_of(key, arg)})
        if len(out) >= 2:
            break
    return out


BLOCKED_MAX = 2             # needs of the village shown as «нужно, но сейчас не начать» at most
LADDER_SRC = "развитие"


def from_ladder(rt, ctx, now):
    """The village's ladder (ladder.py, docs/ladder.md): at most one sign of its next step this resident can begin now
    («до ступени «Медь» деревне не хватает: пила — …»), and one that cannot begin now, with its reason and the goal's
    first step. Right after «потом»: the cap of MAX does not cut it."""
    import ladder
    if getattr(ctx, "vid", None) is None:
        return []
    out, blocked = [], []
    for c in ladder.candidates(rt, ctx, now)[:ladder.TRIES]:
        if out and blocked:
            break
        reason = why_not(rt, ctx, c["key"], c["arg"], now)
        item = {"src": LADDER_SRC, "need": "лестница:%s" % c["sign"], "title": title_of(c["key"], c["arg"]),
                "why": c["why"]}
        if reason is None:
            if not out:
                out.append(dict(item, cmd=command_of(c["key"], c["arg"])))
        elif not blocked and not _nothing_to_do(reason):
            # (a goal refused by the graph check carries its root already: the first step would say it again)
            first = "" if str(reason).startswith(GOAL_NO) else ladder.first_step(ctx, rt, c)
            blocked.append(dict(item, blocked=str(reason) + ("; первый шаг: %s" % first if first else "")))
    return out + blocked


def _nothing_to_do(reason):
    """A reason that means there is nothing to tell: it is at hand already, its own stop a moment ago, no such deed."""
    r = str(reason)
    return (r == HAVE_WORDS or r == "уже хватает" or r.startswith(STOPPED_WORDS)
            or r.startswith("такого занятия нет"))


def from_needs(rt, ctx, now):
    """The village's needs (villageneeds.NEEDS) that pass, as the work layer scores and dry-checks them (worklayer.py) —
    not only the first one; a need a neighbour is at, or that failed here lately: left out. The menu only shows: it does
    so whether or not the layer gives work to this resident."""
    if getattr(ctx, "vid", None) is None:
        return []
    try:
        import worklayer
        return worklayer.menu_items(rt, ctx, now, NEED_MAX)
    except Exception:      # noqa: BLE001 — a layer that cannot judge: no needs in the menu
        return []


def dark(hour):
    return hour is not None and (hour >= DUSK or hour < DAWN)


def from_light(rt, ctx, now):
    """In the dark, no lit torch in the hands or the bag: one to make or light (the body holds a lit torch from the bag in
    its left hand by itself where it is dark — Night.cs TorchTick; 19.10: «факел в руке — достаточно»)."""
    try:
        hour = ctx.hour()
    except Exception:      # noqa: BLE001
        hour = None
    if not dark(hour) or ctx.count(LIT_RX):
        return []
    if ctx.count(UNLIT_RX):
        return [{"src": "свет", "title": "зажечь факел",
                 "why": "темно, а факел в сумке не горит — зажги у горящего костра, и тело само понесёт его в левой руке",
                 "cmd": "rest hours=0.1"}]
    sticks = ctx.count(r"^stick$")
    grass = ctx.count(r"^drygrass$")
    tops = ctx.count(r"^cattailtops$")
    if sticks and (grass >= 2 or tops):
        return [{"src": "свет", "title": "факел",
                 "why": "темно, а факела нет; палка и %s в сумке — сделай и зажги у костра (`rest hours=0.1`), дальше "
                        "работай с ним" % ("сухая трава" if grass >= 2 else "рогоз"),
                 "cmd": "craft what=torch-basic-extinct-up"}]
    return []


def from_pots(rt, ctx, now):
    """Cooked food carried about (17.11, Зарево: «таскали горшки с собой»): pots and crocks beyond one portion pot
    into the cellar when it has room (potfood.py; the same fact as in the turn, here as a deed to choose)."""
    import potfood
    import scene
    sc = potfood.scan(scene.state(ctx.data, ctx.id))
    k_pots, k_crocks = potfood.surplus(sc)
    k_bowls = potfood.surplus_bowls(sc)
    if not (k_pots or k_crocks or k_bowls) or (sc["rotten"] and k_pots) or potfood.cellar_room(ctx.data, ctx.id) <= 0:
        return []
    return [{"src": "погреб", "title": "отнести еду впрок в погреб",
             "why": "в сумке котелков и крынок с блюдом больше, чем нужно на порцию себе, а в погребе есть место",
             "cmd": "crockstore pots=true" if (k_pots or k_bowls) else "crockstore"}]


SOURCES = (from_later, from_ladder, from_needs, from_light, from_pots)

# 22.11.2026: виртуальный староста — the village's tasks of the day (eldertasks.py) as the village's own needs: first in the
# menu, at most ELDER_MAX startable and ELDER_BLOCKED not; the same sign or need from another source is not shown again.
ELDER_SRC = "деревне нужно"
ELDER_MAX = 2
ELDER_BLOCKED = 1


def from_elder(rt, ctx, now):
    """The village's tasks of the day this resident may take: the startable ones with their command, one that cannot begin
    now with its reason. By the work layer's candidates and checks (worklayer.elder_menu), whether or not it gives work."""
    import eldertasks
    import worklayer
    if getattr(ctx, "vid", None) is None:
        return []
    tasks, _off = worklayer.elder_tasks(ctx)
    if not tasks:
        return []
    rows = [(t, c.key, c.arg, why, c.base) for t, c, why in worklayer.elder_menu(rt, ctx, now)]
    out, blocked = [], []
    for t, key, arg, why, base in rows:
        nk = eldertasks.need_key(t)
        item = {"src": ELDER_SRC, "need": nk, "title": str(t.get("title") or title_of(key, arg)),
                "why": str(t.get("why") or ""), "covers": [x for x in (nk, t.get("need"), base) if x]}
        if why is None:
            if len(out) < ELDER_MAX:
                out.append(dict(item, cmd=command_of(key, arg)))
        elif len(blocked) < ELDER_BLOCKED and not _nothing_to_do(why) and not str(why).startswith("не буду"):
            blocked.append(dict(item, blocked=str(why)))
    return out + blocked


from_elder.first = True                     # (compute_all: before the other sources)
EXTRA.append(from_elder)


def compute(rt, ctx, now=None):
    """The options for this resident now: [{"src", "title", "why", "cmd"}], at most MAX, each one startable."""
    return compute_all(rt, ctx, now)[0]


def compute_all(rt, ctx, now=None):
    """(options, blocked): the options as compute; blocked — the village's needs that cannot be begun now,
    [{"src", "need", "title", "why", "blocked"}] (no "cmd"), at most BLOCKED_MAX."""
    now = time.time() if now is None else now
    out, seen, blocked = [], set(), []
    covered = set()                         # needs a village task stands for: not offered again by another source
    fns = list(SOURCES) + list(EXTRA)
    fns = [f for f in fns if getattr(f, "first", False)] + [f for f in fns if not getattr(f, "first", False)]
    try:
        import worklayer
        memo = worklayer.elder_memo(ctx)    # (the village's tasks read once for the whole count)
    except Exception:      # noqa: BLE001
        memo = False
    try:
        for fn in fns:
            _merge(_source(rt, ctx, now, fn), out, seen, blocked, covered)
    finally:
        if memo:
            worklayer.elder_memo(ctx, False)
    light = [x for x in out if x.get("src") == "свет"]
    rest = [x for x in out if x.get("src") != "свет"]
    elder = [x for x in rest if x.get("src") == ELDER_SRC]
    if elder:                               # (the light, «потом» and the ladder are not cut by them: one kept at least)
        sure = len(light) + sum(1 for x in rest if x.get("src") in ("потом", LADDER_SRC))
        drop = elder[max(1, min(len(elder), MAX - sure)):]
        rest = [x for x in rest if not any(x is d for d in drop)]
    return (light + rest)[:MAX], blocked    # (the light first in the dark: the rest is done by it)


def _source(rt, ctx, now, fn):
    try:
        return fn(rt, ctx, now) or []
    except Exception as ex:      # noqa: BLE001 — a broken source: the others still give theirs
        try:
            rt.note("меню дел: %s — %s" % (getattr(fn, "__name__", "?"), str(ex)[:120]))
        except Exception:      # noqa: BLE001
            pass
        return []


def _merge(got, out, seen, blocked, covered):
    """One source's items into the lists: startable once by its command, blocked up to BLOCKED_MAX, a need a village task
    stands for — not again."""
    for it in got:
        if "covers" in it:
            cov = it.pop("covers") or ()
        elif it.get("need") in covered:
            continue
        else:
            cov = ()
        covered.update(cov)
        if not it.get("cmd") and it.get("blocked"):
            if len(blocked) < BLOCKED_MAX:
                blocked.append({k: v for k, v in it.items() if k != "cmd"})
            continue
        if it.get("cmd") and it["cmd"] not in seen:
            seen.add(it["cmd"])
            out.append(it)


def dirty(rt):
    """An occupation ended (occupation.finish): counted again at the body's next look, not waiting for EVERY."""
    rt.st.setdefault("flags", {})["menu-at"] = 0


def refresh(rt, ctx, now=None, force=False):
    """Counted again (every EVERY s, or at once when forced) and written to brain/menu.json; the options."""
    now = time.time() if now is None else now
    flags = rt.st.setdefault("flags", {})
    if not force and now < float(flags.get("menu-at") or 0):
        return None
    flags["menu-at"] = now + EVERY
    try:
        import storeknow                # the menu is words (22.11): what is offered, and what is blocked and why — by what the resident knows
        scope = storeknow.words(ctx.data, ctx.id)
        scope.__enter__()
    except Exception:      # noqa: BLE001 — no view: the menu knows no store
        import stocks
        scope = stocks.knowing(ctx.data, ctx.id, {})
        scope.__enter__()
    try:
        items, blocked = compute_all(rt, ctx, now)
    finally:
        scope.__exit__(None, None, None)
    _write(ctx.data, ctx.id, {"t": round(now, 1), "items": items, "blocked": blocked})
    return items


# ---- in the turn ----

WAKES = ("free", "start", "morning")        # the clock's soul wakes (brains.soul_clock) a menu goes with


def wanted(batch):
    """This turn's reason is a free moment: «без дела», the awakening, the morning, an occupation's end."""
    for e in batch or ():
        if e.get("type") == "clock" and e.get("soul") in WAKES:
            return True
        if e.get("type") == "occupation":
            return True
    return False


WAIT_END = 8.0              # seconds a turn of an occupation's end waits for the body's fresh count (soul_tick is 5 s apart)


def ended_in(batch):
    return any(e.get("type") == "occupation" for e in batch or ())


def turn_lines(data, bot, now=None, wait=0.0):
    """The menu's lines for a turn, or [] (no fresh count, an occupation running, nothing startable). wait: seconds to wait
    for a count made after the last occupation ended (the turn's own thread — brains._turn —, not the service's loop)."""
    if wait and now is None:
        until = time.time() + wait
        while time.time() < until:
            try:
                import occupation
                occ = occupation.load(data, bot)
                if occupation.running(occ) or float(read(data, bot).get("t") or 0) >= float((occ or {}).get("ended") or 0):
                    break
            except Exception:      # noqa: BLE001
                break
            time.sleep(0.5)
    now = time.time() if now is None else now
    ended = 0.0
    try:
        import occupation
        occ = occupation.load(data, bot)
        if occupation.running(occ):
            return []
        ended = float((occ or {}).get("ended") or 0)
    except Exception:      # noqa: BLE001
        pass
    rec = read(data, bot)
    items = rec.get("items") or []
    t = float(rec.get("t") or 0)
    blocked = rec.get("blocked") or []
    if (not items and not blocked) or now - t > FRESH or t < ended:
        return []                           # (stale, or counted before the last occupation ended: not its world now)
    out = []
    if items:
        out.append("Что сейчас стоит сделать (код проверил: начать можно здесь и сейчас; выбираешь ты — по себе, или своё):")
    for i, it in enumerate(items, 1):
        out.append("%d. %s — %s: `%s`" % (i, it.get("title") or "?", it.get("why") or "", it["cmd"]))
    if blocked:
        out.append("Нужно деревне, но сейчас не начать:")
        for it in blocked:
            out.append("- %s — %s. Мешает: %s." % (it.get("title") or "?", str(it.get("why") or "").rstrip("."),
                                                   str(it.get("blocked") or "?").rstrip(".")))
    out.append("Или своё — чего хочешь сам: `хочу <что>` покажет, выйдет ли.")
    return out
