"""Part of occupation.py (stage Д4, 28.11): service occupations, finish, the goal's stall watch.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind


# Service steps of an occupation (01.11 Железный Брод №29): what keeps its body going — a put-away to the village's stores,
# room in the bag, the walk home with the bag full, a take from the store, food along — not the occupation's own work.
# Velimir's «касситерит ×12» from the elder ended «уже пробовал(а) и не вышло: сдать на склад деревни: stick ×4» with the
# vein found: the put-away was set down as tried, the bag filled again, nothing else was offered. Such a step that does not
# go is set aside a while (SERVICE_ASIDE), not «tried» for good; it counts no failure, and while only such steps wait the
# occupation waits too (a goal that stands long is the stall watch's).
SERVICE_KEY = re.compile(r"^(scout-store-|scout-home-bag|scout-bag|restock-|site-room-|room-|tree-room|bagjunk|shed-|"
                         r"instinct-pack|pack-|vfood-surplus|getfood|store-|deep-room|"
                         # the kiln's wait for a clear sky (crafttrees._rain_wait, 26.11 «Проба» e6): no deed of its own
                         r"tree-kiln-rain|"
                         # the walk to the garden (routine.garden_far): a way there, retried, never «tried and failed» for
                         # good (13.11 «Проба» e62: Марфа's «огород» said «уже пробовал(а) и не вышло: дойти до огорода
                         # перегонами» while she sowed in it — the walk had failed once on «не записан вход», e59)
                         r"garden-walk)")
SERVICE_LABEL = re.compile(r"на склад|место в сумке|вернуться в (?:деревню|на базу)|взять со склада|еды с собой|"
                           r"освободить сумку|лишнее", re.I)
SERVICE_ASIDE = 300


def is_service(key, label=""):
    """A service step of an occupation (SERVICE_KEY, SERVICE_LABEL), not its own work."""
    return bool(SERVICE_KEY.match(str(key or "")) or SERVICE_LABEL.search(str(label or "")))


def finish(rt, occ, status, result, brain=None):
    """The occupation is over: written, noted, and told to the soul in words (not when the soul ended it itself)."""
    stamp = occ.get("started")
    got = {}

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        o.update(status=status, result=result, ended=round(time.time()))
        got.update(o)
    update(rt.data, rt.id, fn)
    if not got:
        return
    history(rt.data, rt.id, got)
    ended(rt.data, rt.id, got)
    if got.get("by"):                       # the elder hears what became of its goal (№18)
        kind = elder_kind(got, status)
        to_elder = elder_log(rt.data, rt.id, got, kind, left_words(result) if kind == "встала" else result)
    else:
        to_elder = None
    back = resume_after(rt.data, rt.id, got)
    said = []
    # (what the soul asked for while the goal went — keeps —, promised, planned: goals.py «потом»)
    nxt = None if back else start_then(rt.data, rt.id, got, ctx=getattr(rt, "last_ctx", None), said=said)
    det = got.get("detail") or {}
    what = got.get("what") + (" " + got["arg"] if got.get("arg") else "")
    did = det.get("doneLabels") or []
    done_part = ("сделано: %s" % ", ".join(did)) if did else "ничего не сделано"
    if status == "failed":
        text = "[занятие] не вышло: «%s» — %s. %s." % (what, result, done_part[0].upper() + done_part[1:])
    elif not_begun(got, status) and "не нашло" in str(result or ""):
        # not «кончилось … сделано: осмотреть стол»: it is not done, and not «готово» to anyone (e56)
        text = "[занятие] не начато: «%s» — %s; %s. Это не «готово»: дела нет%s." % (
            what, done_part.replace("сделано", "только"), result,
            ", старосте так и сказано" if got.get("by") else "")
    elif left_undone(got, status):
        # not «кончилось … готово»: what is left does not go; the elder is told «встала», not «готово» (e107)
        text = "[занятие] встало: «%s» — %s; %s. Это не «готово»: дело не закончено%s." % (
            what, done_part, result, ", старосте так и сказано" if got.get("by") else "")
    else:
        text = "[занятие] кончилось: «%s» — %s; %s." % (what, done_part, result)
    if det.get("nothing") and status != "failed":
        text += " Пусто: %s." % "; ".join(det["nothing"][-2:])
    if isinstance(to_elder, str):           # (e278: what it heard — a truer reason of your own you may still tell)
        text += " %s услышал(а) от тебя: «%s» — знаешь причину точнее, скажи своими словами." % (got.get("by"), to_elder)
    try:                                    # a promise's or a plan's item: what is left to say (goals.on_end)
        import goals
        text += goals.on_end(rt.data, rt.id, got)
    except Exception:      # noqa: BLE001
        goals = None
    if back:
        text += " Тело вернулось к цели «%s» (её поставил(а) %s)." % (goal_words(back), back.get("by"))
    elif nxt and nxt.get("later") and goals is not None:
        text += " Из «потом» тело взялось за «%s»." % goals.item_words(nxt["later"])
    elif nxt:
        text += " Тело взялось за «%s», как ты просил(а), пока шла цель." % goal_words(nxt)
    if said:
        text += " " + " ".join(said)
    try:
        rt.note(text[:200])
    except Exception:      # noqa: BLE001
        pass
    b = brain or getattr(rt, "brain", None)
    quiet = False
    if got.get("how") == "работа":
        # The work layer's occupation (worklayer.py): «готово» is quiet — the soul reads it in its next turn's news;
        # a failure is the giver's to weigh (the second in a row wakes the agent: worklayer.settle)
        quiet = status in ("done", "failed")
    elif status in ("done", "failed") and not got.get("by") and not back and not nxt:
        # The soul's own occupation over, and the work layer has the next deed for the body (the chief engineer, 17.11:
        # «make the end of a soul-chosen occupation quiet too when the giver has a next deed»): news for its next turn
        try:
            import worklayer
            last = getattr(rt, "last_ctx", None)
            if last is not None and worklayer.on_for(last):
                nxt_work = worklayer.candidates(last, rt, 1)
                if nxt_work:
                    quiet = True
                    text += " Дальше тело само возьмётся за «%s» — %s." % (
                        nxt_work[0]["key"] + (" " + nxt_work[0]["arg"] if nxt_work[0]["arg"] else ""), nxt_work[0]["why"])
        except Exception:      # noqa: BLE001 — as before: the end wakes it
            quiet = False
    if not back and not nxt:
        # The end of an occupation is a free moment: the menu is counted at the body's next look (soul_tick — not here: a
        # count is 0.3–1 s and finish may run in an order's handler); a menu older than this end is not shown (idlemenu).
        try:
            import idlemenu
            idlemenu.dirty(rt)
        except Exception:      # noqa: BLE001
            pass
    if b is not None:
        try:
            ev = {"type": "occupation", "t": time.time(), "msg": text, "what": got.get("what"), "status": status}
            if quiet:
                ev["quiet"] = True
            b.take(ev)
        except Exception:      # noqa: BLE001 — the soul hears it at its next look at `занятие`
            pass


# ---- Detecting a goal that has stopped progressing ----
# A goal of the trees (`хочу … да`) is a chain of steps; a step is done by what the resident knows — the bag, the eyes
# (skilltree.have), not by what deeds ran. 30.10 Железный Брод: Тихомир's «касситерит ×12» dug two steps down and two up in
# its shaft 42 times in 16 minutes, every one «сделано», not a piece more. When for GOAL_STALL seconds of the goal's own
# time no step moved (no thing of the chain more, no new place reached) — or one step drags on past GOAL_STEP — the goal
# stops with a report in words: the step, what was tried and how it went, whether the body moved. The ways tried
# meanwhile are set aside (another way next time), what was done stays done: `хочу …` again goes on from the same step.
# The goal's own time stands while the body does another's deed (a chore of the tree, the soul's order, a wait for a kiln
# or an answer).
GOAL_STALL = 600            # seconds of the goal's own time with no step moved: stalled
GOAL_STEP = 2400            # seconds on one step at most, moving or not
WATCH_EVERY = 20            # seconds between two looks at the plan (skilltree.ready)
NEW_PLACE = 12              # metres from every place the goal stood at before: new ground is a step too (a trek, a shaft)
PLACES_KEEP = 40
STALL_ASIDE = 1800          # a way tried in a stall is set aside so long
STALLS = "goal-stalls.jsonl"     # brain/: every stall of a goal
STALL_HELP = 2              # the same goal stalled so many times within STALL_SPAN: the overseer hears it
STALL_SPAN = 3 * 3600
OUTCOME = {"worked": "сработало", "useless": "без толку", "failed": "не вышло", "stopped": "прервано"}


def _watched(occ):
    return running(occ) and occ.get("what") == "цель"


GOAL_BEAT = 60              # the goal's clock marks the service up and the body in the world at most this often (beatAt)
GOAL_GAP = 180              # no mark for longer: the service or the server stood (or the resident was paused) — not its time


def _since(w, now):
    """The goal's own seconds since its clock's last mark (clockAt), the time the service or the world stood left out:
    after a gap with no mark (beatAt, the plan's look checkAt) only up to the last mark counts (02.11 «Железный Брод»:
    Мирослав's «бронзовая кирка» — «застой … 1200 мин без сдвига» right after 20 h of the stand switched off)."""
    start = _num(w.get("clockAt"), now)
    last = max(start, _num(w.get("beatAt")), _num(w.get("checkAt")))
    return max(0.0, (last if now - last > GOAL_GAP else now) - start)


def _tick_clock(w, now, ours):
    if w.get("ours"):
        w["active"] = round(_num(w.get("active")) + _since(w, now), 1)
    w["clockAt"] = round(now, 1)
    w["ours"] = bool(ours)


def _active(w, now):
    """The goal's own time so far (seconds)."""
    return _num(w.get("active")) + (_since(w, now) if w.get("ours") else 0.0)


def _state_file(rt, entries):
    """The bot's state file when it is there, else None."""
    try:
        e = next((x for x in entries or [] if int(x.get("id")) == int(rt.id)), None)
        p = os.path.join(rt.data, *e["state"].split("/")) if e else None
        return p if p and os.path.exists(p) else None
    except (TypeError, ValueError, KeyError, AttributeError):
        return None


def _world_up(rt, entries, now):
    """The mod writes the bot's state file every second while the server runs: written lately — the body is in the world."""
    import routine
    try:
        e = next((x for x in entries or [] if int(x.get("id")) == int(rt.id)), None)
        p = os.path.join(rt.data, *e["state"].split("/")) if e else None
        return bool(p) and now - os.path.getmtime(p) <= routine.ctl.SERVER_SILENT
    except (OSError, TypeError, ValueError, KeyError):
        return False


def beat(rt, occ, now):
    """Each look of the soul while the service runs and the body is in the world: the goal's clock marked (beatAt) at most
    once a GOAL_BEAT — the time between two marks further apart than GOAL_GAP is no goal's time (_since)."""
    if not _watched(occ):
        return
    w = (occ.get("detail") or {}).get("watch") or {}
    if not w.get("ours") or now - _num(w.get("beatAt")) < GOAL_BEAT:
        return
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        ww = o.setdefault("detail", {}).setdefault("watch", {})
        if ww.get("ours"):
            # a gap behind: what was the goal's up to the last mark is counted, the clock goes on from now
            start = _num(ww.get("clockAt"), now)
            last = max(start, _num(ww.get("beatAt")), _num(ww.get("checkAt")))
            if now - last > GOAL_GAP:
                ww["active"] = round(_num(ww.get("active")) + max(0.0, last - start), 1)
                ww["clockAt"] = round(now, 1)
        ww["beatAt"] = round(now, 1)
    try:
        update(rt.data, rt.id, fn)
    except Exception:      # noqa: BLE001 — the mark missed: the next look marks
        pass


def clock(rt, now, ours):
    """The goal's own time goes (ours) or stands: one write when it changes."""
    occ = load(rt.data, rt.id)
    if not _watched(occ) or bool(((occ.get("detail") or {}).get("watch") or {}).get("ours")) == bool(ours):
        return
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        _tick_clock(o.setdefault("detail", {}).setdefault("watch", {}), now, ours)
    update(rt.data, rt.id, fn)


def launched(rt, occ, deed, now):
    """A deed goes in the soul's look (soul_tick): the goal's or another's (its clock), and which way of which tree."""
    if not _watched(occ):
        return
    ours = getattr(deed, "occ", None) == occ.get("started") and getattr(deed, "later", None) != "wait"
    way = [getattr(deed, "tree", None), getattr(deed, "way", None)] if ours else None
    if not ours and not ((occ.get("detail") or {}).get("watch") or {}).get("ours"):
        return
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        w = o.setdefault("detail", {}).setdefault("watch", {})
        _tick_clock(w, now, ours)
        if way and way[0] and way[1] and way not in (w.get("ways") or []):
            w["ways"] = (w.get("ways") or [])[-7:] + [way]
    update(rt.data, rt.id, fn)


def tried_once(rt, stamp, label, kind, msg=""):
    """What became of a deed of the goal, for the stall's words: worked / useless / failed / stopped; «pending» — done, and
    whether it worked the next look at the plan says (a thing more, a step moved)."""
    def fn(o):
        if not _watched(o) or o.get("started") != stamp:
            return False
        w = o.setdefault("detail", {}).setdefault("watch", {})
        if kind == "pending":
            w["pending"] = (w.get("pending") or [])[-7:] + [[label, round(time.time(), 1)]]
            return
        c = w.setdefault("tried", {}).setdefault(label[:60], {})
        c[kind] = int(c.get(kind) or 0) + 1
        if kind == "failed" and msg:
            c["why"] = words(msg)[:80]
    update(rt.data, rt.id, fn)


def _dist(a, b):
    try:
        return geom.dist3([float(v) for v in a[:3]], [float(v) for v in b[:3]])
    except (TypeError, ValueError, IndexError):
        return 0.0


def watch(rt, ctx, occ, now):
    """The goal's plan at this look, as the resident knows it: a step moved or not. The stall's words when it stands too
    long, else None. Never raises (a broken look leaves the goal as it was)."""
    w0 = (occ.get("detail") or {}).get("watch") or {}
    if now - _num(w0.get("checkAt")) < WATCH_EVERY:
        return None
    try:
        import skilltree
        tid, n = goal_arg(occ)
        p = skilltree.ready(ctx, tid, n, rt)
        rows = {m: (int(k), int(h)) for m, k, h in p.get("missing") or []}
        first = (occ.get("detail") or {}).get("first") or {}
        if first.get("tid") and not first.get("done"):
            rows[first["tid"]] = (int(first.get("n") or 1), skilltree.have(ctx, first["tid"]))
            p = dict(p, leaf=first["tid"])     # (its step now: the food)
        for m in w0.get("seen") or {}:
            if m not in rows:
                rows[m] = (int((w0.get("need") or {}).get(m) or 1), skilltree.have(ctx, m))
        pos = ctx.pos()
        ts = _num((ctx.state() or {}).get("ts"))
    except Exception as ex:      # noqa: BLE001
        try:
            rt.note("цель: сторож застоя — %s: %s" % (type(ex).__name__, str(ex)[:100]))
        except Exception:      # noqa: BLE001
            pass
        return None
    stamp = occ.get("started")
    out = {}

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        w = o.setdefault("detail", {}).setdefault("watch", {})
        first = "seen" not in w
        w["checkAt"] = round(now, 1)
        if first and "clockAt" not in w:
            _tick_clock(w, now, True)
        old = w.get("seen") or {}
        need = w.setdefault("need", {})
        moved = [m for m, (k, h) in rows.items() if m in old and h > int(old[m])]
        for m, (k, h) in rows.items():
            if m in old and int(old[m]) < k <= h:
                t = skilltree.TREES.get(m)
                title = t.title if t else m
                if title not in (w.get("done") or []):
                    w["done"] = (w.get("done") or [])[-9:] + [title]
            need[m] = k
        w["seen"] = {m: h for m, (k, h) in rows.items()}
        places = w.get("places") or []
        fresh = bool(pos) and bool(places) and all(_dist(pos, q) > NEW_PLACE for q in places)
        if pos and (not places or fresh):
            w["places"] = (places + [[round(float(v), 1) for v in pos[:3]]])[-PLACES_KEEP:]
        progress = bool(moved) or fresh
        act = _active(w, now)
        late = []
        for label, t in w.get("pending") or []:
            if progress or ts > _num(t) + 1:
                c = w.setdefault("tried", {}).setdefault(str(label)[:60], {})
                kind = "worked" if progress else "useless"
                c[kind] = int(c.get(kind) or 0) + 1
            else:
                late.append([label, t])
        w["pending"] = late
        if first or progress:
            # the stall's count starts over from here: the ways and deeds tried, the place it stands at
            w.update(progAt=round(act, 1), progT=round(now, 1), ways=[], tried={},
                     at=[round(float(v), 1) for v in pos[:3]] if pos else None)
        if p.get("leaf") != w.get("leaf"):
            w.update(leaf=p.get("leaf"), stepAt=round(act, 1))
        if p.get("leaf") and not first and act - _num(w.get("progAt")) >= int(_num(o.get("stall"), GOAL_STALL)):
            out["kind"] = "stall"
        elif p.get("leaf") and not first and act - _num(w.get("stepAt")) >= int(_num(o.get("step"), GOAL_STEP)):
            out["kind"] = "step"
        if out:
            out.update(w=json.loads(json.dumps(w)), act=act)
    try:
        update(rt.data, rt.id, fn)
    except Exception:      # noqa: BLE001
        return None
    if not out:
        return None
    return stall_words(out["w"], out["act"], out["kind"], pos)


def _count_words(c):
    k = sum(int(c.get(x) or 0) for x in OUTCOME)
    parts = [(OUTCOME[x], int(c.get(x) or 0)) for x in OUTCOME if c.get(x)]
    how = parts[0][0] if len(parts) == 1 else ", ".join("%s %d" % (word, m) for word, m in parts)
    if c.get("why"):
        how += ": " + c["why"]
    return k, how


def stall_words(w, act, kind, pos):
    """«застой: шаг «глина» — 10 мин без сдвига; пробовал: «копать глину» ×3 (без толку), «к глине» ×1 (не вышло: нет
    пути); с места не сдвинулся»."""
    import skilltree
    leaf = w.get("leaf")
    lt = skilltree.TREES.get(leaf)
    step = lt.title if lt else str(leaf)
    if kind == "stall":
        head = "застой: шаг «%s» — %d мин без сдвига" % (step, (act - _num(w.get("progAt"))) // 60)
    else:
        head = "застой: шаг «%s» тянется %d мин" % (step, (act - _num(w.get("stepAt"))) // 60)
    rows = sorted(((_count_words(c), label) for label, c in (w.get("tried") or {}).items()), key=lambda r: -r[0][0])
    tried = ", ".join("«%s» ×%d (%s)" % (label, k, how) for (k, how), label in rows[:4] if k)
    out = [head, "пробовал: " + tried if tried else "дел этого шага не было"]
    at = w.get("at")
    if at and pos:
        d = _dist(at, pos)
        out.append("с места не сдвинулся" if d < 8 else "отошёл на %d м от места, где был" % d)
    if w.get("done"):
        out.append("уже сделано: " + ", ".join(w["done"]))
    return "; ".join(out)


def _stalls(data, bot, goal, now=None):
    """The stalls of this goal (its words) within STALL_SPAN, oldest first."""
    now = time.time() if now is None else now
    out = []
    try:
        with open(os.path.join(data, "claudebots", str(int(bot)), "brain", STALLS), encoding="utf-8") as f:
            for raw in f:
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if r.get("goal") == goal and now - _num(r.get("t")) < STALL_SPAN:
                    out.append(r)
    except OSError:
        pass
    return out


def stalled(rt, occ, said):
    """The goal stood too long: the ways tried meanwhile set aside, the stall written down (the diary — the problem feed;
    the second within STALL_SPAN — the overseer too), the goal over with the report; the soul decides what next."""
    import skilltree
    w = (occ.get("detail") or {}).get("watch") or {}
    ways = [tw for tw in w.get("ways") or [] if isinstance(tw, list) and len(tw) == 2]
    for tid, way in ways:
        skilltree._set_aside(rt, tid, way, STALL_ASIDE)
        rt.st.setdefault("flags", {})["why-" + skilltree._key(tid, way)] = said.split(";")[0][:160]
    try:
        rt.save()
    except Exception:      # noqa: BLE001
        pass
    goal = goal_words(occ)
    now = time.time()
    row = {"t": round(now, 1), "goal": goal, "step": w.get("leaf"), "words": said[:600], "done": w.get("done") or [],
           "ways": ways, "by": occ.get("by")}
    p = os.path.join(rt.data, "claudebots", str(int(rt.id)), "brain", STALLS)
    try:
        jsonio.append_line(p, row)
    except OSError:
        pass
    try:
        import village
        village.diary_add(rt.data, rt.id, "цель «%s» — %s" % (goal, said[:300]))
    except Exception:      # noqa: BLE001
        pass
    times = len(_stalls(rt.data, rt.id, goal, now))
    if times >= STALL_HELP:
        try:
            beat = _read(os.path.join(rt.data, "claudebots", "service.json"))
            if (beat.get("parts") or {}).get("overseer"):
                hp = os.path.join(rt.data, "claudebots", "overseer", "help.jsonl")
                jsonio.append_line(hp, {"t": round(now, 1), "bot": int(rt.id), "name": _name(rt.data, rt.id),
                                        "text": ("[застой цели] «%s» стоит %d-й раз за 3 ч — %s" % (goal, times, said))[:600]})
        except Exception:      # noqa: BLE001
            pass
    off = ", ".join(dict.fromkeys("«%s» (%s)" % (way, skilltree.TREES[tid].title if tid in skilltree.TREES else tid)
                                  for tid, way in ways))
    tail = ("Сделанное остаётся%s. Дальше: сменить подход — снова «хочу %s да» (тело продолжит с того же шага другим "
            "способом, если он есть), попросить соседа или позвать смотрителя") % (
               "; способ %s отложен на %d мин" % (off, STALL_ASIDE // 60) if off else "", goal.replace(" ×", " "))
    finish(rt, occ, "failed", "%s. %s" % (said, tail))


def resumed(data, bot, arg, now=None):
    """A goal begun again after it stalled (within STALL_SPAN): {"step", "done", "stalls"} for its detail and its line."""
    tid, n = goal_arg({"arg": arg})
    rows = _stalls(data, bot, "%s ×%d" % (tid, n), now)
    if not rows:
        return None
    last = rows[-1]
    return {"step": last.get("step"), "done": last.get("done") or [], "stalls": len(rows)}


def watch_words(occ, now=None):
    """The goal's step in the soul's line: «шаг «глина», без сдвига 3 мин», "" without a watch."""
    import skilltree
    now = time.time() if now is None else now
    w = (occ.get("detail") or {}).get("watch") or {}
    if not w.get("leaf"):
        return ""
    lt = skilltree.TREES.get(w["leaf"])
    ago = int((_active(w, now) - _num(w.get("progAt"))) // 60)
    out = "шаг «%s», %s" % (lt.title if lt else w["leaf"], "сдвиг только что" if ago < 1 else "без сдвига %d мин" % ago)
    if w.get("done"):
        out += ", сделано: " + ", ".join(w["done"][-4:])
    return out
