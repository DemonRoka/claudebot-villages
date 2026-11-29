"""A goal put aside while its own slow work goes by itself, as a player leaves a kiln to fire and goes chopping (15.11
the player: «нпс не могут заниматься несколькими делами одновременно. Условно заложить что-то обжигаться в яму, а самим,
пока она обжигается, рубить дерево или лепить что-то ещё. В итоге очень часто они предпочитают просто ждать около ямы»).

What held the body: a goal of the trees (`хочу …`, occupation «цель») whose next step needs what a burning pit kiln or a
smouldering charcoal pit gives had only crafttrees._wait to offer — walk to the pit, rest an hour by it, look again; the
occupation held the one slot all the while, so «потом», the dispatcher and the agent's own choice never got the body, and
a new goal of the agent would have stopped this one. On «Проба» 13–15.11: 61 burns, 1622 min burning, the body idle 1082
of them (67 %) — Ярополк 14.11 20:13–20:36 rested by his charcoal pit eleven times in a row.

Now such a goal is parked instead (occupation.soul_tick, at the wait deed): the occupation is closed with status
«parked», kept in brain/parked.json with the work it waits for (the mod's record in claudebots/works.json, Ready.cs:
kiln, charcoal, bloomery), and the soul hears that its hands are free and the goal comes back by itself. The body goes on
with «потом», the dispatcher, idle hands, or what its agent chooses. When the mod's record says the work is no longer
burning (ready, gone out, burnt away, taken), the goal is due: it comes back as the occupation as soon as none runs —
first step, the take-out. Never in place of a running one (Д5 step 4, the owner 29.11: hands-on work is not broken off,
what is ready waits; till then a goal due SWAP_AFTER took the place of the resident's own running goal).

    park(rt, ctx, occ, deed, now, brain)  → True: the goal parked (a wait deed of a burning work of its own, PARK_MIN left)
    tick(rt, ctx, occ, now, brain)        → True: a parked goal came back (the occupation changed: the caller looks again)
    rows(data, bot) / due(data, bot, now) → the parked goals / those whose work is done
    words(data, bot, now)                 → «отложено: …» for the soul's line
    lines(data, bot, now)                 → `процессы`: what burns in the village and what of its own waits for it
    drop(data, bot, i)                    → a parked goal forgotten (`процессы бросить N`)
"""
import os
import time

import jsonio

FILE = "parked.json"        # brain/: {"goals": [{what, arg, minutes, why, by, stall, step, first, label, works, parkedAt, ...}]}
PARK_MIN = 240              # seconds still to burn at least: less — stand by it, the take-out is near (a player waits too)
KEEP = 4                    # parked goals at most (the oldest forgotten)
LATE = 7200                 # seconds past its expected end: a work the mod still calls burning (its land unloaded) is looked at
SNAP = ("what", "arg", "minutes", "why", "by", "stall", "step")
NOT_PARKED = ("работа", "роль", "отдых", "у костра")     # occupations never parked: a line's playbook, a rest
KIND_RU = {"kiln": "ямная печь", "charcoal": "угольная яма", "bloomery": "сыродутная печь",
           "rain": "ямная печь под дождём"}       # (rain: a kiln that waits for the sky, kilnretry.rain_hold — 26.11 e6)


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


FORGOT_SHOWN = 3600         # seconds a goal forgotten for room (KEEP) is still told in the resident's line


def _file(data, bot):
    return jsonio.read(path(data, bot), {}, kind=dict)


def rows(data, bot):
    return [r for r in (_file(data, bot).get("goals") or []) if isinstance(r, dict) and r.get("what")]


def forgot(data, bot, now=None):
    """The goals forgotten lately because more than KEEP were parked: [{goal, t}]."""
    now = time.time() if now is None else now
    return [f for f in _file(data, bot).get("forgot") or [] if now - _num(f.get("t")) < FORGOT_SHOWN]


def _save(data, bot, goals, now=None):
    """The parked goals written; past KEEP the oldest are forgotten — kept a while in «forgot» for the resident's line.
    Returns the goals forgotten now."""
    now = time.time() if now is None else now
    gone = goals[:-KEEP] if len(goals) > KEEP else []
    left_ = forgot(data, bot, now) + [{"goal": goal_words(g), "by": g.get("by"), "t": round(now)} for g in gone]
    p = path(data, bot)
    jsonio.write(p, {"goals": goals[-KEEP:], "forgot": left_[-KEEP:]}, indent=1)
    return gone


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _same_pos(a, b):
    try:
        return int(a[0]) == int(b[0]) and int(a[2]) == int(b[2]) and abs(int(a[1]) - int(b[1])) <= 1
    except (TypeError, ValueError, IndexError):
        return False


_WORKS = {}                 # data → (monotonic read time, file mtime, rows | None): one read per CACHE_FOR, no waits
CACHE_FOR = 5.0


def _works(data):
    """The mod's records (claudebots/works.json, Ready.cs), or None when the file is missing or half written (the mod
    deletes and moves it in on each save: a look in that instant sees nothing) — then there is no news, not «done»."""
    p = os.path.join(data, "claudebots", "works.json")
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        mtime = None
    c = _WORKS.get(data)
    if c is not None and c[1] == mtime and time.monotonic() - c[0] < CACHE_FOR:
        return c[2]
    out = None
    if mtime is not None:
        v = jsonio.read(p, None, kind=dict)
        if v is not None:
            out = [r for r in (v.get("works") or []) if isinstance(r, dict) and isinstance(r.get("pos"), list)
                   and len(r["pos"]) == 3]
    _WORKS[data] = (time.monotonic(), mtime, out)
    return out


def _row(data, bot, w):
    """The mod's record of the work w (one cell holds one work: by its kind and place), or None."""
    for r in _works(data) or []:
        if r.get("kind") == w.get("kind") and _same_pos(r.get("pos"), w.get("pos")):
            return r
    return None


def state(data, bot, w, now=None):
    """«burning» while the work w burns, else «done» (ready, gone out, burnt away, taken out, or long past its end)."""
    now = time.time() if now is None else now
    if w.get("mod") and _works(data) is None:
        # no readable record (being rewritten, or gone with the server's folder): no news — but not for ever
        return "burning" if now < _num(w.get("until")) + LATE else "done"
    r = _row(data, bot, w)
    if r is not None:
        if r.get("state") != "burning":
            return "done"
        # the later of the two ends, as left() judges it (17.11 e157 «Проба»: the record's end was hours stale — the pit
        # lit 11:44 still burned at 15:05 by the mod's own «still burns» — so the goal was parked «до 15:36» by left()
        # and came back «догорела» by this at once, every 10 s for 8 min)
        return "burning" if now < max(_num(r.get("until"), now), _num(w.get("until"))) + LATE else "done"
    if w.get("mod"):
        return "done"                                  # (the mod's record gone: taken out, dug out — the goal looks itself)
    if w.get("kind") == "rain" and _rain_over(data, bot):
        return "done"                                  # (the sky cleared over the village: the kiln goes now — e6)
    return "burning" if now < _num(w.get("until")) else "done"      # (a work only the tree noted: by its time)


def _rain_over(data, bot):
    try:
        import kilnretry
        return kilnretry.rain_over(data, bot)
    except Exception:      # noqa: BLE001 — no senses read: by its time
        return False


def left(ctx, w, now=None):
    """Seconds the work w still burns by what is known (the mod's record, its «still burns» answer — kilnsite.burn_left)."""
    now = time.time() if now is None else now
    r = _row(ctx.data, ctx.id, w)
    if r is not None and r.get("state") != "burning":
        return 0.0
    out = max(_num(w.get("until")), _num((r or {}).get("until"))) - now
    if w.get("kind") == "kiln":
        try:
            import kilnsite
            out = max(out, kilnsite.burn_left(ctx, w["pos"]))
        except Exception:      # noqa: BLE001
            pass
    return max(0.0, out)


def _where(w):
    p = w.get("pos") or [0, 0, 0]
    return "%s у %d,%d" % (KIND_RU.get(w.get("kind"), w.get("kind") or "работа"), int(p[0]), int(p[2]))


def goal_words(g):
    tid, _, n = str(g.get("arg") or "").partition("*")
    return "%s ×%s" % (tid.replace("_", " "), n or "1") if g.get("what") == "цель" else \
        str(g.get("what") or "") + (" " + g["arg"] if g.get("arg") else "")


def _tell(rt, brain, text, status):
    try:
        rt.note(text[:200])
    except Exception:      # noqa: BLE001
        pass
    b = brain or getattr(rt, "brain", None)
    if b is not None:
        try:
            b.take({"type": "occupation", "t": time.time(), "msg": text, "what": "цель", "status": status})
        except Exception:      # noqa: BLE001 — the soul reads it in its line (`занятие`, `процессы`)
            pass


def _close(rt, occ, status, result, now):
    """The running occupation occ closed with status (no «then», no elder's word: it is not over, only put aside)."""
    import occupation
    stamp = occ.get("started")
    got = {}

    def fn(o):
        if not occupation.running(o) or o.get("started") != stamp:
            return False
        got.update(o)
        o.update(status=status, result=result, ended=round(now))
    occupation.update(rt.data, rt.id, fn)
    if got:
        occupation.history(rt.data, rt.id, dict(got, status=status, result=result, ended=round(now)))
    return got


def _keep(rt, got, works_, label, now, swapped=False):
    g = {k: got.get(k) for k in SNAP if got.get(k) is not None}
    first = (got.get("detail") or {}).get("first")
    if first:
        g["first"] = first
    g.update(label=label, works=works_, parkedAt=round(now), done=int(got.get("done") or 0))
    if swapped:
        g["swapped"] = True
        g["dueAt"] = round(now)
    goals = [r for r in rows(rt.data, rt.id) if (r.get("what"), r.get("arg")) != (g.get("what"), g.get("arg"))]
    goals.append(g)
    gone = _save(rt.data, rt.id, goals, now)
    for old in gone:                        # (more than KEEP parked: the oldest forgotten — said, not silent)
        try:
            rt.note(("отложенных целей больше %d: забыта «%s»" % (KEEP, goal_words(old)))[:200])
        except Exception:      # noqa: BLE001
            pass
        if old.get("by"):
            try:
                import occupation
                occupation.elder_log(rt.data, rt.id, old, "встала", "отложенных целей слишком много — эта забыта")
            except Exception:      # noqa: BLE001
                pass
    g["_gone"] = gone
    return g


def park(rt, ctx, occ, deed, now=None, brain=None):
    """A goal's wait deed for a work of its own that burns PARK_MIN more at least: the goal parked, the body free. True: parked."""
    import occupation
    now = time.time() if now is None else now
    w = getattr(deed, "work", None)
    # any occupation whose deed is this wait: a goal (`хочу …`), «короб», «посуда» … (16.11 «Проба», бот 9: «короб» rested
    # by its kiln 47793 61012 for 40 min) — not a role's playbook, not a rest
    if not w or getattr(deed, "later", None) != "wait" or not occupation.running(occ) \
            or occ.get("what") in NOT_PARKED:
        return False
    rest = left(ctx, w, now)
    if rest < PARK_MIN:
        return False
    work = {"kind": w.get("kind"), "pos": [int(v) for v in w["pos"]], "until": round(now + rest), "what": w.get("what") or ""}
    if _row(rt.data, rt.id, work) is not None:
        work["mod"] = True                  # the mod keeps it (works.json): its record gone later means done
    till = time.strftime("%H:%M", time.localtime(now + rest))
    again = any((r.get("what"), r.get("arg")) == (occ.get("what"), occ.get("arg"))
                and any(_same_pos(x.get("pos"), work["pos"]) for x in r.get("works") or []) for r in rows(rt.data, rt.id))
    # the parked row first, then the occupation closed: a crash between leaves the goal running, never lost
    g = _keep(rt, occ, [work], getattr(deed, "label", "") or "", now)
    gone = g.pop("_gone", [])
    rain = work.get("kind") == "rain"
    got = _close(rt, occ, "parked", ("отложена: %s — ждёт ясной погоды (не дольше чем до %s), тело свободно" if rain else
                                     "отложена: %s горит до %s — тело свободно, вернётся по «готово»") % (_where(work), till), now)
    if not got:
        drop_goal(rt.data, rt.id, g)        # (it ended or changed meanwhile: no parked copy of it)
        return False
    said = []
    nxt = None
    try:                # what the soul asked for meanwhile, promised, planned — now (goals «потом»)
        nxt = occupation.start_then(rt.data, rt.id, {}, now=now, ctx=ctx, said=said)
    except Exception:      # noqa: BLE001
        nxt = None
    noun = ("цель", "отложена", "к цели") if g.get("what") == "цель" else ("занятие", "отложено", "к нему")
    if rain:
        text = ("[занятие] %s «%s» %s: дождь льёт на открытую яму (%s) — обжечь сейчас нельзя, печь погаснет. Руки свободны; "
                "кончится дождь (или через %d мин, до %s) — тело само вернётся %s." % (
                    noun[0], goal_words(g), noun[1], _where(work), max(1, int(rest // 60)), till, noun[2]))
    else:
        text = ("[занятие] %s «%s» %s: %s горит ещё около %d мин (до %s) — стоять у неё не нужно, руки свободны. "
                "Когда мод скажет «готово», тело само вернётся %s (забрать и дальше)." % (
                    noun[0], goal_words(g), noun[1], _where(work), max(1, int(rest // 60)), till, noun[2]))
    if nxt and nxt.get("what"):
        text += " Пока — «%s»." % occupation.goal_words(nxt)
    else:
        text += " Пока займись другим сам(а): дерево, глина, лепка, огород, `хочу …`, `занятие …`; что горит — `процессы`."
    if said:
        text += " " + " ".join(said)
    if gone:
        text += " Отложенных целей больше %d — забыта: %s." % (KEEP, ", ".join("«%s»" % goal_words(x) for x in gone))
    if again and not nxt and not gone:
        # begun anew while its work still burns (the agent's `хочу` again): put aside again without waking the soul a
        # second time — its line says it (no loop of «отложена» ↔ `хочу`)
        try:
            rt.note(("снова отложена (её работа ещё горит): " + goal_words(g))[:200])
        except Exception:      # noqa: BLE001
            pass
        return True
    _tell(rt, brain, text, "parked")
    return True


def due(data, bot, now=None):
    """The parked goals whose works are all done (oldest first), each marked with the time it became due (dueAt)."""
    now = time.time() if now is None else now
    goals = rows(data, bot)
    out, changed = [], False
    for g in goals:
        if all(state(data, bot, w, now) == "done" for w in g.get("works") or []):
            if not g.get("dueAt"):
                g["dueAt"] = round(now)
                changed = True
            out.append(g)
    if changed:
        try:
            _save(data, bot, goals)
        except OSError:
            pass
    return out


def _resume(rt, g, now):
    """The parked goal g as the running occupation again (a fresh window of its minutes); None: one runs already."""
    import occupation
    minutes = int(_num(g.get("minutes"), 60)) or 60
    occ = dict(what=g["what"], arg=g.get("arg") or "", minutes=minutes, why=g.get("why") or "", started=round(now, 3),
               until=round(now + minutes * 60), status="running", result="", fails=0, done=0,
               detail={"unparked": {"at": round(now), "works": g.get("works") or [], "parkedAt": g.get("parkedAt")}})
    for k in ("by", "stall", "step"):
        if g.get(k) is not None:
            occ[k] = g[k]
    if g.get("first"):
        occ["detail"]["first"] = g["first"]
    try:
        back = occupation.resumed(rt.data, rt.id, occ["arg"], now)
        if back:
            occ["detail"].update(resumed=back, watch={"done": back["done"]})
    except Exception:      # noqa: BLE001
        pass

    def fn(o):
        if occupation.running(o):
            return False
        o.clear()
        o.update(occ)
    if occupation.update(rt.data, rt.id, fn).get("started") != occ["started"]:
        return None
    _save(rt.data, rt.id, [r for r in rows(rt.data, rt.id) if (r.get("what"), r.get("arg")) != (g["what"], g.get("arg"))])
    return occ


def tick(rt, ctx, occ, now=None, brain=None):
    """At the soul's look: a due parked goal back when no occupation runs (the elder's first). True: the occupation
    changed (the caller looks again next time)."""
    import occupation
    now = time.time() if now is None else now
    ready = due(rt.data, rt.id, now)
    if not ready:
        return False
    g = next((x for x in ready if x.get("by")), ready[0])     # the elder's goal first
    if occupation.running(occ):
        if (occ.get("what"), occ.get("arg")) == (g.get("what"), g.get("arg")):
            drop_goal(rt.data, rt.id, g)         # the same goal runs again already (the agent began it anew)
            return False
        # Д5 step 4 (the owner 29.11: «старался не прерывать задачи тех дел которые можно закончить здесь и сейчас»): what
        # is ready waits — the kiln's pots stay in the pit, the charcoal in its pit — till the running occupation ends.
        # (Till 29.11 a goal due 20 min took the place of the resident's own running goal.)
        return False
    back = _resume(rt, g, now)
    if back is None:
        return False
    w = (g.get("works") or [{}])[0]
    r = _row(rt.data, rt.id, w) if w else None
    how = {"ready": "готова", "out": "погасла", "gone": "выгорела"}.get((r or {}).get("state"), "догорела")
    text = "[занятие] %s %s — тело вернулось к цели «%s»: забрать и дальше по цели." % (_where(w), how, goal_words(g)) if w \
        else "[занятие] тело вернулось к цели «%s», отложенной ради другой." % goal_words(g)
    if occupation.running(occ) and occ.get("started") != back.get("started") and w:
        text += " «%s» отложено — вернётся после." % occupation.goal_words(occ)
    _tell(rt, brain, text, "unparked")
    return True


def drop_goal(data, bot, g):
    _save(data, bot, [r for r in rows(data, bot) if (r.get("what"), r.get("arg")) != (g.get("what"), g.get("arg"))])


def drop(data, bot, i):
    goals = rows(data, bot)
    if not 1 <= i <= len(goals):
        return None
    g = goals.pop(i - 1)
    _save(data, bot, goals)
    return g


def words(data, bot, now=None):
    """«отложено: цель «уголь ×18» — ждёт угольная яма у 48763,60719 (ещё ~12 мин)» for the soul's line, "" when none."""
    now = time.time() if now is None else now
    out = []
    for g in rows(data, bot):
        w = (g.get("works") or [None])[0]
        if w is None:
            out.append("«%s» — вернётся после текущего" % goal_words(g))
        elif state(data, bot, w, now) == "done":
            out.append("«%s» — %s готова, тело вернётся к ней, как освободится" % (goal_words(g), _where(w)))
        else:
            rest = max(0, _num(w.get("until")) - now)
            out.append("«%s» — ждёт: %s (%s)" % (goal_words(g), _where(w),
                                                  "ещё около %d мин" % (rest // 60) if rest > 90 else "вот-вот"))
    lost = forgot(data, bot, now)
    if lost:
        out.append("забыты (отложенных было больше %d): %s" % (KEEP, ", ".join("«%s»" % f.get("goal") for f in lost)))
    return ("отложено: " + "; ".join(out)) if out else ""


def elder_rows(data, bot):
    """The parked goals the elder set (by)."""
    return [g for g in rows(data, bot) if g.get("by")]


def drop_where(data, bot, pred):
    """The parked goals matching pred taken off (none comes back): the list taken off."""
    goals = rows(data, bot)
    off = [g for g in goals if pred(g)]
    if off:
        _save(data, bot, [g for g in goals if not pred(g)])
    return off


def lines(data, bot, now=None):
    """`процессы`: what burns or is done in the resident's village (works.json) and its own parked goals."""
    now = time.time() if now is None else now
    out = []
    try:
        import works
        rows_ = works.of_village(data, bot)
        out.append("Идёт само (печи, ямы, горны деревни):" if rows_ else "Сейчас ничего само не горит (печей, ям, горнов деревни в работе нет).")
        out += ["- " + works.line(w, bot) for w in rows_]
    except Exception as ex:      # noqa: BLE001
        out.append("список работ не прочитан: %s" % ex)
    goals = rows(data, bot)
    if goals:
        out.append("Мои отложенные цели (вернусь к ним сам(а), когда работа готова):")
        for i, g in enumerate(goals, 1):
            w = (g.get("works") or [None])[0]
            st = "после текущего занятия" if w is None else (
                "работа готова — вернусь, как освобожусь" if state(data, bot, w, now) == "done" else "ждёт: " + _where(w))
            out.append("%d. «%s» — %s" % (i, goal_words(g), st))
        out.append("Забыть отложенную: процессы бросить N.")
    return "\n".join(out)
