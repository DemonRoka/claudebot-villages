"""Цель жителя, как у игрока (03.11.2026; docs/residents-plan.md §2.1, §2.6, шаги 2 и 4).

Игрок держит в голове одну цель («сегодня — медная кирка») и список «потом»; знает, когда цель достигнута (кирка в
сумке); за невозможное не берётся («меди не знаю, где взять»); что пообещал — делает; чужую просьбу посреди своего
дела ставит в очередь («сначала доделаю»). У нас части уже были — здесь проводка между ними, не второй механизм:

  - текущая цель — занятие «цель» (occupation.py: деревце умений skilltree/crafttrees, `хочу <цель> N да`); код ведёт
    её шаг за шагом сам, сверяя с миром (skilltree.run/ready, сторож застоя occupation.watch);
  - признак «готово» — то, что код сверяет по сумке и глазам (skilltree.have ≥ N): sign() — словами для жителя;
  - проверка заранее по графу — skilltree.ready + chain_check; невозможную цель explain() объясняет с корня: не
    весь список нехваток, а то звено, дальше которого пути нет;
  - «потом» — brain/later.json: просьбы посреди цели (occupation.keeps), обещания (promised: слова жителя «сделаю
    тебе мотыгу»), пункты плана дня (dayplan.py → from_plan). Когда цель кончилась или тело свободно — первый пункт,
    который идёт, начинается сам (start_next — occupation.start_then и soul_tick, без агента);
  - чужая просьба посреди своей цели — в «потом»; сразу — только беда, близкий или выгодная сделка (excuse);
  - цель переживает перезапуск: занятие и «потом» — файлы жителя; время простоя службы и сервера не съедает срок
    занятия (occupation.gate → downtime).

Ошибка здесь ничего не держит: слова идут, занятие идёт как прежде.
"""
import jsonio
import os
import re
import time

LATER = "later.json"        # brain/: the resident's «потом» — [{what, arg, words, for, src, said, at, day, i, tries}]
LATER_KEEP = 8              # items at most (the oldest of its own go first; promises stay)
LATER_TTL = 12 * 3600       # an item older than this is forgotten (a plan's item — with its day)
LATER_AFTER = 20            # seconds after the last occupation ended before «потом» takes the body (the old dispatcher's IDLE_AFTER)
SOUL_OWN = 180              # the soul stopped its own occupation this lately: its choice stands (the old dispatcher's SOUL_OWN)
LATER_EVERY = 30            # seconds between two looks at «потом» of one resident
LATER_TRIES = 3             # an item that would not begin so many times: dropped, the soul hears why
LATER_WAIT = 600            # seconds an item that would not begin waits before it is tried again
ASK_FRESH = 300             # a word said to it this lately: the occupation it takes up now is that one's request
DEAL_FRESH = 900            # a deal with the asker this lately: a request of a deal
CLOSE_BOND = 20             # mind.json bond from this: close (soul.people_line «близки тебе»)
CLOSE_REP = 60              # a player's standing from this: close (Deals.cs RepLevel «близкое»)
ROOTS_MAX = 2               # links named in an explanation at most


def _read(p):
    return jsonio.read(p)


def _write(p, obj):
    jsonio.write(p, obj)


def _occ():
    import occupation
    return occupation


def _S():
    import skilltree
    try:
        import crafttrees  # noqa: F401 — the craft trees (медная кирка, тигель, …) registered
    except Exception:      # noqa: BLE001
        pass
    return skilltree


class Notes:
    """The routine's notes of the resident (brain/routine.json), a copy for reading: what was set aside and why. Nothing
    is written back (handles_skilltree's `хочу` and the speech's promises look with it, outside the service)."""

    def __init__(self, data, bot):
        rt = _read(os.path.join(data, "claudebots", str(bot), "brain", "routine.json")) or {}
        self.st = {"aside": dict(rt.get("aside") or {}), "flags": dict(rt.get("flags") or {})}
        self.data, self.id = data, int(bot)

    def flag(self, k, default=None):
        return self.st["flags"].get(k, default)

    def set_flag(self, k, v):
        self.st["flags"][k] = v

    def note(self, text):
        pass


def _send():
    """The body's order sender of bot.py's process (ctl.send): a running deed of the occupation replaced is stopped."""
    try:
        import ctl
        return ctl.send
    except Exception:      # noqa: BLE001
        return None


def ctx_for(data, bot):
    """A look at the world as the resident's routine sees it (routine.Ctx), outside the service: bot.py's commands."""
    import ctl
    import routine
    ctx = routine.Ctx(data, int(bot), ctl.bots_list())
    ctx.rt = Notes(data, bot)
    return ctx


def current(data, bot):
    """The resident's goal now — one function for the turn and the wakes (eng-igrok-telo, шаги 1 и 3): {"kind": "цель"
    (a tree of skills with its sign) | "занятие" (an occupation it took up itself or from «потом») | "диспетчер" (a chore
    the village's code gave it) | "староста" (the elder's), "words", "tid", "n", "sign", "for", "later": [«потом» in
    words]} of its running occupation, or None — no occupation runs («потом» may wait: later_words)."""
    occupation = _occ()
    occ = occupation.load(data, bot)
    if not occupation.running(occ):
        return None
    kind = "староста" if occ.get("by") else "диспетчер" if occ.get("how") == "диспетчер" else (
        "цель" if occ.get("what") == "цель" else "занятие")
    out = {"kind": kind, "words": occupation.goal_words(occ), "tid": None, "n": None, "sign": None,
           "for": (occ.get("later") or {}).get("for"), "later": [item_words(r) for r in later(data, bot)]}
    if occ.get("what") == "цель":
        tid, n = occupation.goal_arg(occ)
        out.update(tid=tid, n=n, sign=sign(tid, n))
    return out


# ---- the goal: its sign, its check, its explanation ----

def sign(tid, n=1, got=None):
    """The goal's «done» in words, as the code checks it (skilltree.have — the bag, the eyes): «в сумке медная кирка ×1»,
    «огонь горит рядом»; with got — how it stands now."""
    S = _S()
    t = S.TREES.get(tid)
    if t is None:
        return "%s ×%d" % (tid, n)
    if t.state:
        out = t.title
        return out + ("" if got is None else (" — да" if got else " — пока нет"))
    out = "при себе %s ×%d" % (t.title, n)
    return out + ("" if got is None else " (сейчас %d)" % got)


def _roots(ctx, rt, tid, n, depth=0, seen=frozenset()):
    """[(tree id, n)] — the links of tree tid's chain past which no way goes from here: on every usable way the first
    need that has no step and waits for no answer, followed down to the tree whose own ways go nowhere."""
    S = _S()
    t = S.TREES.get(tid)
    if t is None or depth > S.DEPTH or tid in seen:
        return []
    seen = seen | {tid}
    got = t.have(ctx)
    out = []
    for w in t.ways:
        if not w.usable(ctx) or S._aside(rt, tid, w.name):
            continue
        try:
            needs = w.needs(ctx, max(1, n - got) if not t.state else 1)
        except Exception:      # noqa: BLE001
            continue
        for nid, k in needs:
            if S.have(ctx, nid) >= k:
                continue
            d, _, _, lf, _ = S._expand(ctx, rt, nid, k, depth + 1, seen)
            if d or lf is not None or S.only_waits(ctx, rt, nid, depth + 1, seen):
                continue
            out += _roots(ctx, rt, nid, k, depth + 1, seen) or [(nid, k)]
            break                           # (this way is stuck at its first stuck need)
    return list(dict.fromkeys(out))


# What a link past which no way goes means to a player, said plainly (the rest: «<что>: не знаю, где взять»).
ROOT_WORDS = {"самородки": "меди не знаю, где взять", "оловянные самородки": "олова не знаю, где взять",
              "касситерит": "олова (касситерита) не знаю, где взять", "железная руда": "железной руды не знаю, где взять",
              "глина": "глины не знаю, где взять", "кремень": "кремня не вижу и не знаю, где взять",
              "палки": "палок не вижу и не знаю, где взять", "брёвна": "брёвен взять не выходит",
              "верхушки рогоза": "рогоза не знаю, где взять", "уголь": "угля взять негде"}


def explain(ctx, rt, tid, n=1, plan=None):
    """A goal with no way from here, in words from its root: «медная кирка ×1 — так не выйдет: меди не знаю, где взять
    (…почему…)», then the plan's own words (what is short)."""
    S = _S()
    t = S.TREES.get(tid)
    plan = plan or S.ready(ctx, tid, n, rt)
    try:
        roots = _roots(ctx, rt, tid, n) or [(tid, n)]
    except Exception:      # noqa: BLE001 — the plan's own words then
        roots = []
    parts = []
    for rid, k in roots[:ROOTS_MAX]:
        rt_ = S.TREES.get(rid)
        head = ROOT_WORDS.get(rid) or "%s: не знаю, где взять" % (rt_.title if rt_ else rid)
        try:
            why = S.why_not(ctx, rt, rid, k)
        except Exception:      # noqa: BLE001
            why = ""
        parts.append(head + (" (%s)" % why[:220] if why else ""))
    title = "%s%s" % (t.title if t else tid, "" if t is None or t.state else " ×%d" % n)
    if not parts:
        return plan.get("words") or "%s — так не выйдет" % title
    whole = str(plan.get("words") or "")
    return "%s — так не выйдет: %s. Весь план: %s" % (title, "; ".join(parts), whole[:300] + ("…" if len(whole) > 300 else ""))


def check(ctx, rt, word, n=1, data=None):
    """The goal checked by the graph before it begins: {"ok": True|False|None, "kind": "tree"|"item"|"occupation"|None,
    "tid", "n", "plan", "chain", "words"}. ok None — not a tree (a thing of the game: `дело цель`, words only)."""
    S = _S()
    hit = S.find(word, data)
    if hit is None:
        return {"ok": False, "kind": None, "n": n, "words": S.unknown(word, data)}
    if hit[0] == "item":
        import recipebook
        return {"ok": None, "kind": "item", "code": hit[1], "label": hit[2], "n": n,
                "words": recipebook.natural_words(hit[1], hit[2]) or
                "деревца «%s» нет; это вещь игры: %s (%s) — путь к ней: дело расчёт what=%s n=%d" % (
                    word, hit[2], hit[1], hit[1], n)}
    if hit[0] == "occupation":
        return {"ok": True, "kind": "occupation", "key": hit[1], "n": n, "words": "занятие %s" % hit[1]}
    if hit[0] == "building":
        return {"ok": None, "kind": "building", "build": hit[1], "n": n, "words": S.building_words(word, hit[1])}
    tid = hit[1]
    n = S.stock_n(tid, n)                   # ore: with its stock (`хочу касситерит 2` → ×8, the player 07.11 «Брод» №45)
    plan = S.ready(ctx, tid, n, rt)
    out = {"kind": "tree", "tid": tid, "n": n, "plan": plan, "chain": {}, "done": bool(plan["done"])}
    if plan["done"]:
        return dict(out, ok=True, words=plan["words"])
    if not plan["leaf"]:
        return dict(out, ok=False, words=explain(ctx, rt, tid, n, plan))
    try:
        chk = S.chain_check(ctx, tid, n, rt, plan)
    except Exception:      # noqa: BLE001 — a broken check leaves the goal as it was
        chk = {}
    out["chain"] = chk
    if chk.get("refuse"):
        return dict(out, ok=False, words="%s; не начинаю: %s" % (plan["words"], chk["refuse"]))
    return dict(out, ok=True, words=plan["words"] + ((". " + chk["words"]) if chk.get("words") else ""))


def arg_of(tid, n):
    return "%s*%d" % (tid.replace(" ", "_"), n)


def begin(data, bot, ctx, tid, n, kv=None, send=None, chk=None):
    """The goal tid ×n begun as the occupation «цель» after its check (h_want's «да», «потом», a promise, the plan):
    (True, the occupation's words) or (False, why not — the check's words or the occupation's refusal)."""
    occupation = _occ()
    kv = dict(kv or {})
    chk = chk or check(ctx, getattr(ctx, "rt", None), tid, n)
    if chk.get("kind") != "tree":
        return False, chk.get("words") or "не цель-деревце"
    to = kv.get("_to")                  # (a goal into a store: what the bag holds is stored, the goal is not over)
    if chk.get("done") and not to:
        return False, chk["words"]
    if not chk.get("ok") and not (to and chk.get("done")):
        return False, chk["words"]
    first = (chk.get("chain") or {}).get("first")
    if first:
        kv["_first"] = arg_of(first[0], first[1])
    said = (chk.get("chain") or {}).get("words") or ""
    out = occupation.command(data, bot, ["цель", arg_of(chk["tid"], n)],
                             dict(kv, минут=kv.get("минут") or 120, почему=kv.get("почему") or "хочу %s ×%d" % (chk["tid"], n)),
                             send=send)
    ok = str(out).startswith("занятие:")
    return ok, ("%s. %s" % (out, said) if said and ok else out)


# ---- «потом» ----

def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", LATER)


def _day(data):
    try:
        import dayplan
        return dayplan.game_day(data)
    except Exception:      # noqa: BLE001
        return None


def later(data, bot, now=None):
    """The resident's «потом», oldest first, without the forgotten ones (too old, a plan of another day)."""
    now = time.time() if now is None else now
    rows = _read(path(data, bot))
    rows = rows if isinstance(rows, list) else []
    day = None
    out = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("what"):
            continue
        if now - float(r.get("at") or 0) > LATER_TTL:
            continue
        if r.get("src") == "план" and r.get("day") is not None:
            day = _day(data) if day is None else day
            if day is not None and r["day"] != day:
                continue
        out.append(r)
    return out


def _save_later(data, bot, rows):
    rows = list(rows)
    while len(rows) > LATER_KEEP:
        own = next((i for i, r in enumerate(rows) if not r.get("for")), 0)
        rows.pop(own)
    _write(path(data, bot), rows)


def item_words(it):
    """«медная кирка ×1 для Ратмира (обещал(а))» of an item of «потом»."""
    if it.get("what") == "цель":
        tid, n = _occ().goal_arg(it)
        w = "%s ×%d" % (tid, n)
    else:
        w = it["what"] + (" " + it["arg"] if it.get("arg") else "")
    if it.get("for"):
        w += " для %s" % it["for"]
    how = {"обещание": "обещал(а)", "просьба": "попросили", "план": "план дня"}.get(it.get("src"))
    return w + (" (%s)" % how if how else "")


def _same(a, b):
    return a.get("what") == b.get("what") and str(a.get("arg") or "") == str(b.get("arg") or "")


def add_later(data, bot, item, now=None):
    """An item put into «потом» (the same thing again — the one there stays, who it is for is added): its place (1…)."""
    now = time.time() if now is None else now
    rows = later(data, bot, now)
    for i, r in enumerate(rows):
        if _same(r, item):
            if item.get("for") and not r.get("for"):
                r["for"], r["src"] = item["for"], item.get("src") or r.get("src")
                _save_later(data, bot, rows)
            return i + 1
    it = {k: v for k, v in item.items() if v not in (None, "")}
    it.setdefault("at", round(now, 1))
    rows.append(it)
    _save_later(data, bot, rows)
    return min(len(rows), LATER_KEEP)


def drop_later(data, bot, k, now=None):
    """Item k (1…) taken off «потом»: the item, or None."""
    rows = later(data, bot, now)
    if not 1 <= k <= len(rows):
        return None
    it = rows.pop(k - 1)
    _save_later(data, bot, rows)
    return it


def later_words(data, bot, now=None):
    rows = later(data, bot, now)
    return "; ".join("%d) %s" % (i + 1, item_words(r)) for i, r in enumerate(rows))


def start(data, bot, item, ctx=None, send=None, now=None):
    """An item of «потом» begun now: (True, words) or (False, why not). A tree goal is checked by the graph first when
    there is a look at the world (ctx); the occupation it becomes keeps the item (occ["later"]) for its end."""
    occupation = _occ()
    now = time.time() if now is None else now
    why = "потом: " + item_words(item)
    kv = {"почему": item.get("why") or why}
    if item.get("minutes"):
        kv["минут"] = item["minutes"]
    if item.get("what") == "цель" and ctx is not None:
        tid, n = occupation.goal_arg(item)
        ok, out = begin(data, bot, ctx, tid, n, kv, send=send)
    else:
        e = occupation.BY_KEY.get(item.get("what"))
        if e is None:
            return False, "такого занятия нет: %s" % item.get("what")
        out = occupation.command(data, bot, [item["what"]] + ([item["arg"]] if item.get("arg") else []), kv, send=send,
                                 now=now)
        ok = str(out).startswith("занятие:")
    if ok:
        keep = {k: item.get(k) for k in ("what", "arg", "for", "src", "said", "day", "i") if item.get(k) is not None}

        def fn(o):
            if not occupation.running(o):
                return False
            o["later"] = keep
        occupation.update(data, bot, fn)
    return ok, out


def _why(data, bot, source, it):
    """The shadow chooser's line for an item of «потом» begun (chooser.py, Д5 step 1): a side look, never fails."""
    try:
        import chooser
        chooser.note(data, bot, source, item_words(it))
    except Exception:      # noqa: BLE001
        pass


def start_next(data, bot, ctx=None, send=None, now=None, via=None):
    """The first item of «потом» that begins now begins (taken off the list): (item, words) or (None, None). One that
    would not begin waits LATER_WAIT, and after LATER_TRIES is dropped — (None, words of it) for the soul.
    via: the caller's name for the shadow chooser's line (next_later), else «goals.start_next»."""
    now = time.time() if now is None else now
    rows = later(data, bot, now)
    dropped = []
    for i, it in enumerate(list(rows)):
        if float(it.get("next") or 0) > now:
            continue
        try:                                # a far trip waits for the dawn in a hostile world (nightwatch): it stays, no try spent
            import nightwatch
            if nightwatch.far_wait(data, bot, it.get("what")):
                continue
        except Exception:      # noqa: BLE001
            pass
        ok, out = start(data, bot, it, ctx=ctx, send=send, now=now)
        cur = later(data, bot, now)
        if ok:
            _save_later(data, bot, [r for r in cur if not _same(r, it)])
            _why(data, bot, via or "goals.start_next", it)
            return it, out
        out = re.sub(r"^нельзя:\s*", "", str(out or ""))
        if re.match(r"^не бросаю цель|^эта цель", out):
            return None, None               # (an occupation runs after all: nothing begins over it)
        for r in cur:
            if _same(r, it):
                r["tries"] = int(r.get("tries") or 0) + 1
                r["next"] = round(now + LATER_WAIT, 1)
                r["why"] = out[:200]
                if r["tries"] >= LATER_TRIES:
                    dropped.append((r, out))
        _save_later(data, bot, [r for r in cur if not any(_same(r, d) for d, _ in dropped)])
    if dropped:
        r, out = dropped[0]
        return None, "[потом] «%s» не выходит (%d раза): %s — снято из «потом»%s." % (
            item_words(r), LATER_TRIES, out[:200], (". Его ждёт %s — скажи честно" % r["for"]) if r.get("for") else "")
    return None, None


def next_later(rt, ctx, now=None):
    """occupation.soul_tick, no occupation and nothing urgent: the first of «потом» begins (True) — by day, not over the
    soul's own stop of a moment ago, not while the body works at an order."""
    occupation = _occ()
    now = time.time() if now is None else now
    flags = rt.st.setdefault("flags", {})
    if now < float(flags.get("later-at") or 0):
        return False
    flags["later-at"] = now + LATER_EVERY
    if not later(rt.data, rt.id, now):
        return False
    last = occupation.load(rt.data, rt.id)
    if occupation.running(last):
        return False
    ended = float((last or {}).get("ended") or 0)
    if ended and now - ended < LATER_AFTER:
        return False
    res = str((last or {}).get("result") or "")
    if last and last.get("status") == "stopped" and now - ended < SOUL_OWN and not re.match(r"сменил занятие|пауза", res):
        return False                        # (the soul stopped its own a moment ago: its choice stands a while)
    if (ctx.body() or {}).get("task"):
        return False
    try:
        import commonboard
        if not commonboard.work_hours(ctx):
            return False
    except Exception:      # noqa: BLE001
        pass
    it, words = start_next(rt.data, rt.id, ctx=ctx, now=now, via="goals.next_later")
    if it is None:
        if words:
            _tell(rt, words)
        return False
    rt.note("потом → %s" % item_words(it))
    return True


def _tell(rt, text):
    try:
        rt.note(text[:200])
    except Exception:      # noqa: BLE001
        pass
    b = getattr(rt, "brain", None)
    if b is not None:
        try:
            b.take({"type": "occupation", "t": time.time(), "msg": text, "what": "потом", "status": "failed"})
        except Exception:      # noqa: BLE001
            pass


def reached(got):
    """The occupation ended at its sign (the goal is there), not by time, a failure or a stop."""
    if (got or {}).get("status") != "done":
        return False
    res = str(got.get("result") or "")
    if got.get("what") == "цель":
        return res.startswith("довольно") or "уже есть" in res
    return not res.startswith("время вышло")


def on_end(data, bot, got):
    """occupation.finish: what its item of «потом» was — a plan's item marked done, a promise: what is left to say or do
    (words for the soul's news), else ""."""
    it = (got or {}).get("later") or {}
    if not it:
        return ""
    ok = reached(got)
    if it.get("src") == "план" and ok and it.get("i") is not None:
        try:
            import dayplan
            dayplan.mark(data, bot, int(it["i"]), it.get("day"))
        except Exception:      # noqa: BLE001
            pass
    if it.get("for") and it.get("src") in ("обещание", "просьба"):
        if ok:
            return " Это обещано (ждёт %s) — отдай (give) или скажи, что готово." % it["for"]
        if got.get("status") == "failed":
            return " Это обещано (ждёт %s) — скажи честно, что не вышло и почему." % it["for"]
    return ""


# ---- someone else's request in the middle of its goal ----

TROUBLE_RX = re.compile(r"помоги|помогите|спаси|умира|голода|тону|горю|горит|пожар|напал|нападают|волк|медвед|"
                        r"застрял|ранен|кровь|беда|выручай", re.I)       # («срочно надо» is no trouble)
PAY_RX = re.compile(r"заплачу|шест[её]р|за\s+\d+|в\s+обмен|взамен|отдам\s+тебе|дам\s+тебе|плачу|награ", re.I)


def _events(data, bot, since):
    try:
        import gocheck
        return gocheck._events(gocheck.events_path(data, bot), since)
    except Exception:      # noqa: BLE001
        return []


REQUEST_RX = re.compile(r"сделай|сделаешь|сделать|принеси|принесёшь|помоги|поможешь|сходи|накопай|наруби|налови|"
                        r"добудь|свари|испеки|скуй|выкуй|отлей|сплети|собери|дай|дашь|нужн|надо|можешь|не\s+мог(?:ла)?\s+бы|"
                        r"прошу|попрошу|просьба|займись|возьмись", re.I)


def _said_to_me(data, bot, now, fresh=ASK_FRESH):
    """The last request said to it (not its own words, not the overseer's hint) within `fresh`: {from, text, rep, t} or
    None — a greeting or a story is no request («привет» before its own choice of fishing is not Ратмир's errand)."""
    rows = [e for e in _events(data, bot, now - fresh) if e.get("type") == "chat" and e.get("toBot")
            and e.get("from") and not str(e.get("from")).lower().startswith(("смотритель", "overseer"))]
    return rows[-1] if rows and REQUEST_RX.search(str(rows[-1].get("text") or "")) else None


def asker(data, bot, kv=None, now=None):
    """Whose request the occupation taken up now is: «для=<кто>» of the order, else the one who spoke to it lately."""
    who = str((kv or {}).get("для") or (kv or {}).get("for") or "").strip(" '\"«»")
    if who:
        return who[:40]
    e = _said_to_me(data, bot, time.time() if now is None else now)
    return str(e.get("from"))[:40] if e else None


def close(data, bot, who):
    """Whether `who` is close to it: a resident it likes much (mind.json bond), its couple, a player of close standing."""
    if not who:
        return False
    low = who.lower()
    m = _read(os.path.join(data, "claudebots", str(int(bot)), "brain", "mind.json")) or {}
    for k, v in (m.get("bond") or {}).items() if isinstance(m.get("bond"), dict) else ():
        if str(k).lower() == low and isinstance(v, (int, float)) and v >= CLOSE_BOND:
            return True
    ids = {str(b.get("name") or "").lower(): str(b.get("id"))
           for b in (_read(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []}
    other = ids.get(low)
    if other:
        rel = _read(os.path.join(data, "claudebots", "relations.json")) or {}
        for pair, p in (rel.get("pairs") or {}).items():
            if set(str(pair).split("-")) == {str(int(bot)), other} and (p or {}).get("state") in ("couple", "married"):
                return True
    rows = [e for e in _events(data, bot, time.time() - 86400) if e.get("type") in ("chat", "tab")
            and str(e.get("from") or "").lower() == low and e.get("rep") is not None]
    return bool(rows) and float(rows[-1]["rep"]) >= CLOSE_REP


def excuse(data, bot, who, now=None):
    """Why a request of `who` may break off its goal that goes (words), or None: беда (its words ask for help), близкий,
    выгодная сделка (it pays, or a deal with it a moment ago)."""
    now = time.time() if now is None else now
    if not who:
        return None
    low = who.lower()
    said = [e for e in _events(data, bot, now - DEAL_FRESH) if str(e.get("from") or e.get("player") or "").lower() == low]
    words = " ".join(str(e.get("text") or "") for e in said if e.get("type") == "chat")
    if TROUBLE_RX.search(words):
        return "беда"
    if close(data, bot, who):
        return "близкий"
    if any(e.get("type") == "deal" for e in said) or PAY_RX.search(words):
        return "сделка"
    return None


# ---- its word is its deed: a promise becomes the goal or an item of «потом» ----
# 23.10–25.10 «Наш»: Михаил «три кирки тебе отдал» (gave one, e491), Клод «пошёл к шахте» and stood (e476), «две
# кирки в сумке» with none (e482). The walk promised is gocheck's (its order checked by the facts), a thing promised to
# be given is deedcheck's; here — a thing promised to be made or got: «сделаю тебе медную кирку», «накопаю глины».

MAKE_RX = re.compile(r"\b(?:сделаю|скую|выкую|откую|сварю|испеку|сплету|накопаю|соберу|нарублю|наколю|добуду|наловлю|"
                     r"отолью|выплавлю|нажгу|обожгу|слеплю|построю|разожгу|пожарю|нажарю|раздобуду|"
                     r"займусь|возьмусь\s+за|приготовлю|изготовлю|смастерю|вырежу|наберу|натаскаю|поймаю)\b", re.I)
NOT_RX = re.compile(r"\bне\s+(?:\w+\s+)?$|\bесли\b|\bбы\b", re.I)
LATER_RX = re.compile(r"\b(?:потом|позже|после|завтра|утром|вечером|(?:когда|как)\s+(?:закончу|доделаю|освобожусь)|"
                      r"сначала\s+(?:доделаю|закончу))\b", re.I)
SKIP_WORDS = {"тебе", "вам", "ему", "ей", "им", "для", "тебя", "вас", "него", "неё", "нее", "них", "сейчас", "сразу",
              "скоро", "уже", "ещё", "еще", "тогда", "и", "а", "но", "же", "то", "это", "эту", "этот", "такую", "такой",
              "новую", "новый", "одну", "один", "пару", "штук", "штуки", "шт", "сам", "сама", "сегодня", "вот", "ну",
              "да", "так", "как", "раз", "немного", "всё", "все", "потом", "позже", "завтра", "утром", "вечером",
              "обязательно", "непременно", "тоже", "мигом"}
NUM_WORDS = {"одну": 1, "один": 1, "одно": 1, "пару": 2, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5,
             "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10}


def _word_is(a, b):
    """One word of speech names one word of a tree's name: the same beginning, all but the ending (кирку — кирка, глины —
    глина, медную — медная), four letters at least — stricter than `хочу`'s look-up (skilltree._same: «соседями» is no
    «сосуд»), since nobody asked for a goal here."""
    a, b = a.replace("ё", "е"), b.replace("ё", "е")
    if a == b:
        return True
    k = max(4, min(len(a), len(b)) - 2)
    return len(a) >= 4 and len(b) >= 4 and a[:k] == b[:k]


def _tree_named(w):
    """The tree whose name or word (all its words) the run of words w is, the longest name first; or None."""
    S = _S()
    ws = w.split()
    best = None
    for t in list(S.TREES.values()):
        for s in (t.id,) + tuple(t.words):
            st = str(s).lower().split()
            if len(st) == len(ws) and all(_word_is(a, b) for a, b in zip(ws, st)):
                if best is None or len(s) > best[1]:
                    best = (t.id, len(s))
    return best[0] if best else None


def _object(scope, names=()):
    """(tree id, n) of what a promise names in the words after its verb, or None: the longest run of words that is a
    tree (_tree_named), past the words for whom («тебе», a name) and the number."""
    S = _S()
    toks = re.findall(r"[А-Яа-яЁёA-Za-z]+|\d+", scope)[:8]
    lows = [t.lower() for t in toks]
    names = {str(x).lower()[:4] for x in names if x and len(str(x)) >= 3}
    n = 1
    words = []
    for t in lows:
        if t.isdigit() and 0 < int(t) < 500:
            n = int(t)
            continue
        if t in NUM_WORDS:
            n = NUM_WORDS[t]
            continue
        if t in SKIP_WORDS or t[:4] in names or len(t) < 3:
            if words:
                break
            continue
        words.append(t)
    words = words[:4]
    for k in range(min(3, len(words)), 0, -1):
        for i in range(0, len(words) - k + 1):
            tid = _tree_named(" ".join(words[i:i + k]))
            if tid:
                return tid, n
    if words:
        try:
            import occupation
            e, rest = occupation.find(words[:2])
            if e is not None and not rest and e["key"] not in ("работа", "роль", "отдых", "у костра", "прогулка"):
                return ("занятие:" + e["key"]), n
        except Exception:      # noqa: BLE001
            pass
    return None


def promises(text, to=None, names=()):
    """Every promise to make or get a thing in the words: [{"tid", "n", "said", "later"}] (a question, «не сделаю»,
    «если…», «сделал бы» — none)."""
    out = []
    for m in re.finditer(r"[^.!?\n;]+[.!?]*", str(text or "")):
        s = m.group().strip()
        if not s or s.endswith("?"):
            continue
        v = MAKE_RX.search(s)
        if not v or NOT_RX.search(s[:v.start()]) or re.search(r"\bбы\b", s):
            continue
        who = tuple(names) + ((to,) if to else ())
        # The thing is named after the verb up to the clause's end, never in «из <чего>» (the material: 25.11 «Проба»
        # e297, Лука's «косу сделаю из оловянной бронзы» became a goal of tin nuggets); or before the verb, as Russian
        # says it as often («тигель тебе обожгу, как закончу со скотом» — Ярополк's promise went to no list at all).
        after = re.split(r"[,:—–]|\bиз\b|\bиз-под\b", s[v.end():], 1)[0]
        obj = _object(after, names=who) or _object(re.split(r"[,:—–]", s[:v.start()])[-1], names=who)
        if not obj:
            continue
        out.append({"tid": obj[0], "n": obj[1], "said": s[:160], "later": bool(LATER_RX.search(s))})
    return out


def promised(data, bot, text, to=None, now=None, ctx=None):
    """Its own words said (speechcheck: they go): each promise to make or get a thing — the goal now (the body free or at
    the dispatcher's chore), else an item of «потом» (its goal goes, or it said «потом»). A promise that cannot be kept
    from here — words why, to say honestly. The words for the agent (printed under its say), or ""."""
    occupation = _occ()
    now = time.time() if now is None else now
    if not occupation.soul_on(data, bot):
        return ""                           # (no soul: its body is the routine's — no goal of its own to set)
    try:
        names = [str(b.get("name")) for b in (_read(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots") or []]
    except Exception:      # noqa: BLE001
        names = []
    found = promises(text, to, names)
    fence = ""
    try:
        import plotfence
        if plotfence.promised_fence(text):
            if ctx is None:
                ctx = ctx_for(data, bot)
            fence = plotfence.promise_words(ctx, text)
    except Exception:      # noqa: BLE001 — a failed look at the board never loses the word's other deeds
        fence = ""
    if not found and not fence:
        return ""
    lines = [fence] if fence else []
    for p in found[:2]:
        if p["tid"].startswith("занятие:"):
            item = {"what": p["tid"].split(":", 1)[1], "arg": "", "for": to, "src": "обещание", "said": p["said"]}
            words = item["what"]
            chk = {"ok": True}
        else:
            if ctx is None:
                ctx = ctx_for(data, bot)
            chk = check(ctx, getattr(ctx, "rt", None), p["tid"], p["n"])
            words = "%s ×%d" % (p["tid"], p["n"])
            if chk.get("done"):
                lines.append("«%s» у тебя уже есть — отдай (give), раз обещал(а)" % words if to else "«%s» уже есть" % words)
                continue
            if not chk.get("ok"):
                lines.append("ты пообещал(а) «%s», но %s. Скажи честно%s, что так не выйдет" % (
                    words, chk["words"][:400], " (%s ждёт)" % to if to else ""))
                continue
            item = {"what": "цель", "arg": arg_of(p["tid"], p["n"]), "for": to, "src": "обещание", "said": p["said"]}
        cur = occupation.load(data, bot)
        if occupation.running(cur) and _same(cur, item):
            if to and not (cur.get("later") or {}).get("for"):
                occupation.update(data, bot, lambda o: o.__setitem__("later", dict(o.get("later") or {}, **{
                    "for": to, "src": "обещание", "said": p["said"]})) if occupation.running(o) else False)
            lines.append("«%s» — это и есть твоя цель сейчас, тело ведёт её" % words)
            continue
        free = not occupation.running(cur) or (cur.get("how") == "диспетчер" and not cur.get("by"))
        if free and not p["later"]:
            ok, out = start(data, bot, item, ctx=ctx, send=_send(), now=now)
            if ok:
                lines.append("слово = дело: «%s» — теперь твоя цель, тело взялось за неё (%s)" % (
                    words, re.sub(r"^занятие:\s*", "", str(out))[:160]))
                continue
            if not str(out).startswith(("не бросаю", "нельзя: эту цель", "нельзя: " + "эту")):
                lines.append("«%s» сейчас не начать: %s — записано в «потом»" % (words, re.sub(r"^нельзя:\s*", "", str(out))[:200]))
        k = add_later(data, bot, item, now)
        now_goal = occupation.goal_words(cur) if occupation.running(cur) else ""
        lines.append("слово = дело: «%s»%s — в «потом» (%d-м)%s" % (
            words, " для %s" % to if to else "", k,
            ("; сначала доделаю «%s», потом тело возьмётся само" % now_goal) if now_goal else "; тело возьмётся само"))
    return "(" + "; ".join(lines) + ")" if lines else ""


# ---- the day's plan as the source of goals (dayplan.py: it was only words in the turn) ----

def from_plan(data, bot, pl, ctx=None, now=None):
    """The items of the day's plan that are goals the code can lead (a tree, an occupation): into «потом» in their order
    (src «план», the day and the item), the first begun now if the body is free. Words for the agent, or ""."""
    occupation = _occ()
    now = time.time() if now is None else now
    if not occupation.soul_on(data, bot):
        return ""                           # (no soul: the plan stays words beside the routine, as before)
    found = []
    for i, it in enumerate((pl or {}).get("items") or []):
        if it.get("done"):
            continue
        text = str(it.get("text") or "")
        v = MAKE_RX.search(text)
        obj = _object(text[v.end():] if v else text)
        if not obj and v is None:
            obj = None
            m = re.match(r"^\s*([А-Яа-яЁё]+(?:ть|ти|чь))\s+(.*)$", text)     # «сделать медную кирку», «накопать глины»
            if m:
                obj = _object(m.group(2))
        if not obj:
            continue
        if obj[0].startswith("занятие:"):
            item = {"what": obj[0].split(":", 1)[1], "arg": ""}
        else:
            item = {"what": "цель", "arg": arg_of(obj[0], obj[1])}
        item.update(src="план", day=pl.get("day"), i=i, said=text[:160])
        found.append((i, item))
    if not found:
        return ""
    if ctx is None and any(it["what"] == "цель" for _, it in found):
        try:
            ctx = ctx_for(data, bot)
        except Exception:      # noqa: BLE001
            ctx = None
    lines = []
    for i, item in found:
        if item["what"] == "цель" and ctx is not None:
            tid, n = occupation.goal_arg(item)
            chk = check(ctx, getattr(ctx, "rt", None), tid, n)
            if chk.get("done"):
                continue
            if not chk.get("ok"):
                lines.append("пункт %d «%s» так не выйдет: %s" % (i + 1, item["said"][:60], chk["words"][:300]))
                continue
        k = add_later(data, bot, item, now)
        lines.append("пункт %d → цель «%s» (в «потом» %d-м)" % (i + 1, item_words(dict(item, src=None)), k))
    cur = occupation.load(data, bot)
    if not occupation.running(cur) or (cur.get("how") == "диспетчер" and not cur.get("by")):
        it, out = start_next(data, bot, ctx=ctx, send=_send(), now=now)
        if it is not None:
            lines.append("тело взялось за «%s»" % item_words(dict(it, src=None)))
        elif out:
            lines.append(out)
    return "; ".join(lines)
