"""Part of occupation.py (stage Д4, 28.11): reading the line, the command, refusing, the gate, the idle state, instinct, the next deed, the soul's tick.

Not importable alone: occupation.py executes this file into its own namespace (exec, in the order of occupation.PARTS),
so every name here lives in the module `occupation`: tests' patch.object(occupation, ...) and `occupation.X` work as before.
"""
if False:       # never runs: tells the compiler which names occupation.py imports, so `re.sub(...)` compiles as in one file
    import contextlib, geom, json, jsonio, math, os, random, re, time, mind


# What does not stop an occupation (25.10 Железный Брод: the dispatcher's «короб», «погреб», «доска» stopped a minute
# later by «bag», «give» — «сам взялся за другое (bag)»): reading; and round the dispatcher's, the small things.
READS = {"bag", "inv", "inventory", "stores", "склады", "склад", "занятие", "хочу", "люди", "status", "events", "help"}
# Nor, round any occupation, a word, a meal or a thing given (25.10: Мирослав's give of coal to Забава stopped his own).
TALK = {"say", "tell", "eat", "give"}
SMALL = {"give", "eat", "drop", "putaway", "storeall", "pickup", "take", "restock", "getfood", "equip", "hold", "wear",
         "unwear", "say", "tell"}


def _ago(t, now):
    m = int(max(0, now - _num(t)) // 60)
    return "только что" if m < 1 else "%d мин назад" % m


def line(data, bot, now=None):
    """The occupation in one line for the soul's turn («Сейчас — занятие»), "" when there is none, none ended lately and
    nothing waits in «потом». A goal says its sign of «done» as the code checks it (goals.sign: the bag, the eyes — 25.10
    e482: the agent believed two picks were in its bag), and «потом» what waits for it (goals.py)."""
    now = time.time() if now is None else now
    occ = load(data, bot)
    out = _line(data, bot, occ, now)
    try:
        import goals
        idle = idle_words(data, bot, occ, now)
        if idle:
            out += "; " + idle
        if running(occ) and occ.get("what") == "цель":
            tid, n = goal_arg(occ)
            seen = ((occ.get("detail") or {}).get("watch") or {}).get("seen") or {}
            out += "; готово, когда: %s" % goals.sign(tid, n, seen.get(tid))
            if (occ.get("later") or {}).get("for"):
                out += " — это для %s" % occ["later"]["for"]
        rest = goals.later_words(data, bot, now)
        if rest:
            out = (out + "; " if out else "Занятия нет; ") + "потом: " + rest
    except Exception:      # noqa: BLE001 — the line as it was
        pass
    try:                    # goals parked while their kiln or pit burns (parked.py): they come back by themselves
        import parked
        put = parked.words(data, bot, now)
        if put:
            out = (out + "; " if out else "Занятия нет — руки свободны; ") + put
    except Exception:      # noqa: BLE001
        pass
    try:                    # the work layer (worklayer.py): the body takes its work itself — why this, and the resident's own
        import worklayer
        if worklayer.on_for_bot(data, bot):
            out = (out + ". " if out else "") + worklayer.turn_words(data, bot, occ)
    except Exception:      # noqa: BLE001
        pass
    return out


IDLE_STATE = 90         # seconds: the body's state this fresh is the body's now (an older one: the server is down)


def body_stands(data, bot, occ, now):
    """The occupation runs and the body does nothing for it: its state is fresh with no task, no job of this occupation
    in the routine, no work plan that has the body (16.11 «Проба», Забава: the agent paused the routine, the goal stood
    8 minutes and nothing woke it — brains.clock asks this, idle_words says it)."""
    if not running(occ):
        return False
    st = _read(os.path.join(data, "claudebots", str(int(bot)), "state.json"))
    body = st.get("bot") or {}
    if not body or now - _num(st.get("ts"), now) > IDLE_STATE or body.get("task") or body.get("alive") is False:
        return False
    job = routine_job(data, bot)
    if job.get("id") and job.get("occ") == occ.get("started") and now - _num(job.get("at")) < 1800:
        return False
    try:
        import workplans
        if workplans.body_owned(data, bot):
            return False
    except Exception:      # noqa: BLE001
        pass
    return True


def idle_words(data, bot, occ, now):
    """«тело стоит без дела: …» when a goal runs and the body does nothing (13.11 «Проба», Василиса: «хочу форма топора» ran
    20 minutes, the state's task None, and her turn read «тело ведёт цель» — she answered «тело занято формой, жду», nobody
    went to light the pits). Said plainly with what the goal still lacks (the watch's need against what it sees), so the
    agent acts; "" when a job of the goal runs, a work plan has the body, or the state is old."""
    if not (running(occ) and occ.get("what") == "цель") or not body_stands(data, bot, occ, now):
        return ""
    w = (occ.get("detail") or {}).get("watch") or {}
    seen, need = w.get("seen") or {}, w.get("need") or {}
    lack = ["%s %s из %s" % (k, int(_num(seen.get(k))), int(_num(n))) for k, n in need.items() if _num(seen.get(k)) < _num(n)]
    return ("тело сейчас стоит без дела — цель сама не идёт, пока ты не отдашь приказ%s. Реши, что дальше, и отдай приказ в этом "
            "же ходе (в печах и ямах у деревни может лежать недожжённое: `где печь обжига`)" % (
                " (не хватает: " + ", ".join(lack[:5]) + ")" if lack else ""))


def elsewhere_words(data, bot, job, now):
    """What the hands do that is not the occupation's (the board's work, the instinct: its job carries no stamp of the
    occupation while the occupation waits for logs or a kiln), «…», else "" (14.11 «Проба» e97: Забава said «дом строю» and
    the turn's line said only «занятие: дом» — the hands walked 100 m to a copper find of the board; the elder wrote «слова
    не сходятся с делом»). Said only while the body works: a task in its state, fresh."""
    if not (job.get("id") and job.get("label")) or now - _num(job.get("at")) > 900:
        return ""
    st = _read(os.path.join(data, "claudebots", str(int(bot)), "state.json"))
    body = st.get("bot") or {}
    if not body.get("task") or now - _num(st.get("ts"), now) > IDLE_STATE:
        return ""
    return "«%s» — это работа распорядка, не твоего занятия; если слова о занятии не про неё, так и скажи" % job["label"]


def _line(data, bot, occ, now):
    if not occ:
        return ""
    what = occ.get("what") + (" " + occ["arg"] if occ.get("arg") else "")
    if running(occ):
        left = max(0, int((_num(occ.get("until")) - now) // 60))
        step = watch_words(occ, now) if occ.get("what") == "цель" else ""
        if step:
            what += " (%s)" % step          # (its step and whether it moves: the stall watch)
        if occ.get("by"):
            # The elder's goal (№18): what the body does for it and where, so a walk far, a give, a take is seen as the
            # goal's way and not as a failure to be stopped.
            now_doing = doing(data, bot, occ)
            return ("тело ведёт цель «%s» (поставил(а) %s, ещё %d мин%s): %s; сделано %d, неудач %d. Её не снимай сам(а): "
                    "говорить, есть, отвечать людям можно, свои приказы телу — тоже (потом оно вернётся к цели); "
                    "отказаться — цель отказ '<почему>'" % (
                        goal_words(occ), occ.get("by"), left, ", «%s»" % occ["why"] if occ.get("why") else "",
                        ("%s; " % step if step else "") + ("сейчас — " + now_doing if now_doing else
                                                            "тело выбирает следующий шаг"),
                        int(occ.get("done") or 0), int(occ.get("fails") or 0)))
        job = routine_job(data, bot)
        doing_now = job.get("label") if job.get("occ") == occ.get("started") else None
        aside = None if doing_now else elsewhere_words(data, bot, job, now)
        after = elder_goal(occ)
        return "занятие: %s (ещё %d мин%s)%s; сделано %d, неудач %d%s" % (
            what, left, ", «%s»" % occ["why"] if occ.get("why") else "",
            " — сейчас: " + doing_now if doing_now else (" — НО руки сейчас заняты не им: " + aside if aside else ""),
            int(occ.get("done") or 0), int(occ.get("fails") or 0),
            "; после — цель «%s» (поставил(а) %s): тело вернётся к ней само" % (goal_words(after), after.get("by"))
            if after else "")
    if occ.get("status") == "parked":
        return ""                           # (a goal parked while its kiln burns: parked.words says it — line())
    if now - _num(occ.get("ended")) < 3600:
        return "занятие %s %s (%s): %s" % (what, {"done": "кончилось", "failed": "не вышло", "stopped": "остановлено",
                                                  "refused": "снято отказом", "parked": "отложено"}.get(
            occ.get("status"), occ.get("status")), _ago(occ.get("ended"), now), occ.get("result") or "")
    return ""


def command(data, bot, words, kv, send=None, now=None):
    """`занятие` (now and the catalog), `занятие <что> [минут] '<почему>'`, `занятие стоп ['почему']`, `занятие готово`.
    send(order): gives the body an order (the handle's ctl.send) — the stop of the old occupation's running deed."""
    now = time.time() if now is None else now
    if not soul_on(data, bot):
        return "нельзя: режим души у тебя выключен — тело живёт по распорядку"
    w0 = str(words[0]).lower() if words else ""
    if not words:
        out = [line(data, bot, now) or "занятия нет — тело ждёт твоих приказов"]
        held = _held(data, bot)
        if held:
            out.append("распорядок отметил (тебе не говорил): " + " | ".join(held))
        out.append("Занятия (занятие <что> [минут] '<почему>'; занятие стоп; занятие готово):")
        out += ["- %s — %s" % (e["key"], e["words"]) for e in CATALOG]
        return "\n".join(out)
    by = (kv or {}).get("_by")             # the elder's order (setter(kv) of the handle), else the resident's own
    cur = load(data, bot)
    if w0 in ("отказ", "отказаться"):
        return refuse(data, bot, str((kv or {}).get("почему") or " ".join(str(w) for w in words[1:])).strip(" '\"«»"),
                      send)
    if w0 in ("стоп", "stop", "хватит", "бросить", "готово", "done", "сделано") and not by and running(cur) and cur.get("by"):
        return "нельзя: " + held_words(data, bot, cur)
    if w0 in ("стоп", "stop", "хватит", "бросить"):
        old, jid = stop(data, bot, " ".join(str(w) for w in words[1:]).strip("'\"") or "сам остановил")
        off = _parked_stop(data, bot, by, nothing_runs=not old)
        if not old and off:
            return off
        if not old:
            return "занятия нет — останавливать нечего"
        if off:
            off = "; " + off
        if jid and send:
            try:
                send({"do": "stop", "target": jid})
            except Exception:      # noqa: BLE001 — the deed ends by itself then
                pass
        back = elder_goal(load(data, bot))
        if back and back.get("by"):
            return "занятие «%s» остановлено; тело вернулось к цели «%s» (её поставил(а) %s)%s" % (
                old.get("what"), goal_words(back), back.get("by"), off or "")
        return "занятие «%s» остановлено; тело свободно%s" % (old.get("what"), off or "")
    if w0 in ("готово", "done", "сделано"):
        old, _ = stop(data, bot, " ".join(str(w) for w in words[1:]).strip("'\"") or "сам решил, что хватит", "done")
        return "занятие «%s» закончено" % old.get("what") if old else "занятия нет"
    e, arg, minutes, why = parse(words, kv)
    gone = next((GONE[n] for n in (" ".join(str(w) for w in words[:2]).lower(), str(words[0]).lower() if words else "")
                 if n in GONE), None) if e is None else None
    if gone is not None:
        return ("нельзя: занятия «%s» сейчас нет — усталости и скуки нет, спать, отдыхать и сидеть у огня без дела не "
                "нужно; выбери дело (`занятие` — список)" % gone["key"])
    if e is None:
        return "нельзя: " + unknown_words(words)
    held = None if by else elder_goal(cur)
    after = None
    if held is not None and e is not None:
        same = e["key"] == held.get("what") and arg == (held.get("arg") or "")
        if same and held is cur:
            return "эта цель («%s») уже идёт — её поставил(а) %s; тело ведёт её%s" % (
                goal_words(held), held.get("by"), (": сейчас — " + doing(data, bot, cur)) if doing(data, bot, cur) else "")
        if same:
            by = held.get("by")             # back to the elder's goal after a rest: it is the elder's still
            minutes = int(_num(held.get("minutes"), minutes))
            why = held.get("why") or why
        elif e["key"] in REST_KEYS:
            after = _paused(held)           # a rest pauses it: the goal comes back when the rest is over
        else:
            return "нельзя: " + held_words(data, bot, cur)
    if not by and e is not None:
        kept = keeps(data, bot, cur, e, arg, minutes, why, kv, now)
        if kept:
            return kept
        try:                                # a hostile night (29.11): far trips wait for the dawn, written into «потом»
            import nightwatch
            import goals
            dawn = nightwatch.far_wait(data, bot, e["key"])
        except Exception:      # noqa: BLE001
            dawn = None
        if dawn:
            k = goals.add_later(data, bot, dict(what=e["key"], arg=arg, minutes=minutes, why=why, src="сам"), now)
            return "ночью далеко не хожу — запишу на утро: «%s» — в «потом» (%d-м), начнётся само с рассветом." % (
                e["key"] + (" " + arg if arg else ""), k)
    reason = precheck(data, bot, e, arg, why=why)
    if reason:
        return "нельзя: " + reason
    if e["key"] == "цель":
        try:                                # parked while its kiln or pit burns (parked.py): it comes back by itself
            import parked
            for g in parked.rows(data, bot):
                w = (g.get("works") or [None])[0]
                if (g.get("what"), g.get("arg")) == ("цель", arg) and w and parked.state(data, bot, w, now) == "burning":
                    return ("цель «%s» уже отложена: %s ещё горит — тело вернётся к ней само, когда мод скажет «готово». "
                            "Пока займись другим (`процессы` — что горит)" % (parked.goal_words(g), parked._where(w)))
        except Exception:      # noqa: BLE001
            pass
    if by:
        try:                                # the elder's new goal replaces its parked ones: they do not come back
            import parked
            parked.drop_where(data, bot, lambda g: bool(g.get("by")) and (g.get("what"), g.get("arg")) != (e["key"], arg))
        except Exception:      # noqa: BLE001
            pass
    if e["key"] == "дело":
        import workplans                    # «продолжить своё дело»: a paused one goes on (as `дело продолжить`)
        try:
            if workplans.read(data, bot).get("paused"):
                workplans.control(data, bot, "resume")
        except ValueError as ex:
            return "нельзя: " + str(ex)
    old, jid = stop(data, bot, ("пауза на «%s»: цель продолжится после" % e["key"]) if after and held is cur
                    else "сменил занятие на «%s»" % e["key"], resume=False)
    if jid and send:
        try:
            send({"do": "stop", "target": jid})
        except Exception:      # noqa: BLE001
            pass
    elif by and send:
        cut_trek(data, bot, send)
    occ = dict(what=e["key"], arg=arg, minutes=minutes, why=why, started=round(now, 3), until=round(now + minutes * 60),
               status="running", result="", fails=0, done=0, detail={})
    if by:
        occ["by"] = by
    if after:
        occ["after"] = after
    back = resumed(data, bot, arg, now) if e["key"] == "цель" else None
    if back:                                # (begun again after a stall: what was done stays done — the stall watch)
        occ["detail"].update(resumed=back, watch={"done": back["done"]})
    if e["key"] == "цель" and isinstance((kv or {}).get("_to"), dict):
        occ["detail"]["to"] = kv["_to"]                 # its destination store (goalstore.py): done when it lies there
    if e["key"] == "цель" and (kv or {}).get("_first"):
        ftid, fn_ = goal_arg({"arg": kv["_first"]})     # food first: the chain checked before it began (skilltree.chain_check)
        occ["detail"]["first"] = {"tid": ftid, "n": fn_}
    if e["key"] == "цель" and _num((kv or {}).get("застой")) > 0:
        occ["stall"] = int(_num(kv["застой"]) * 60)     # minutes without a step moved (a stand, a slow goal)
        occ["step"] = occ["stall"] * 4
    update(data, bot, lambda o: (o.clear(), o.update(occ)))
    freed = lift_pause(data, bot, now, e["key"])
    import skilltree
    st = skilltree.TREES.get((back or {}).get("step"))
    return "занятие: %s%s на %d мин%s%s%s%s" % (
        e["key"], " " + arg if arg else "", minutes,
        "; продолжаю с шага «%s»%s, на котором встал(а)" % (
            st.title if st else back["step"], " (уже сделано: %s)" % ", ".join(back["done"]) if back["done"] else "")
        if back and back.get("step") else "",
        " (прежнее «%s» остановлено)" % old.get("what") if old and not (after and held is cur) else "",
        "; цель «%s» (её поставил(а) %s) — после него тело вернётся к ней само" % (goal_words(after), after.get("by"))
        if after else "",
        "; распорядок был на паузе ещё %d мин — снял: пока он на паузе, тело занятия не ведёт" % freed if freed else
        "; " + ROUTINE_OFF if routine_off(data, bot) else "")


# 24.11 «Тест-100» e14: Будимир's routine was off (Life's old rule for bot 1), «хочу топор да» answered «занятие: цель…»,
# and for half a night his agent told the neighbours «тело над ним работает» — nothing ever ran.
ROUTINE_OFF = ("распорядок выключен (в панели) — тело занятие само не ведёт: делай приказами сам (`tool axe`, `digclay` …) "
               "или скажи смотрителю")


def routine_off(data, bot):
    """The resident's routine switched off (brain/routine.json «on»: false — the panel, Life): its body takes no deed."""
    try:
        rt = jsonio.read(os.path.join(data, "claudebots", str(int(bot)), "brain", "routine.json"), {}, kind=dict)
    except (TypeError, ValueError):
        return False
    return rt.get("on", True) is False


LIFE_JOB = re.compile(r"^(eat|meal|pause-meal|food|sleep|bed|home|flee|fire|warm|campfire|cook|roast|drink)")


def cut_trek(data, bot, send):
    """An errand from the elder or a player given while a far walk of the routine runs (e201, 17.11 «Проба» Путята: the board's
    «охота: к месту поохотиться (47643, 61079)», 335 m across a lake, began 18 s before the elder's «помоги добыть весь рогоз»;
    the occupation waited the walk out — 2½ minutes — and began its «корни» 270 m from the reeds the player stood at: «рогоза
    в 48 м нет», «уже пробовал(а) и не вышло»). The walk is stopped: the errand goes first. Only a walk (travel, go), never a
    life job (food, sleep, fire). True when a stop was sent."""
    job = routine_job(data, bot)
    jid = job.get("id")
    argv = job.get("argv") or []
    if jid in (None, "now") or not send or not argv or str(argv[0]) not in ("travel", "go", "goto"):
        return False
    if LIFE_JOB.match(str(job.get("key") or "")):
        return False
    try:
        send({"do": "stop", "target": jid})
    except Exception:      # noqa: BLE001 — the walk ends by itself then
        return False
    return True


def lift_pause(data, bot, now=None, key=None):
    """The routine's pause lifted by an occupation set (e202, 17.11 «Проба» Василиса: `routine pause 480` at 19:09, then
    «занятие дрова» — the body does an occupation only while the routine runs (soul_tick stops at the pause), the hands stood
    for ten minutes, «топор и бревна есть, а колка ни разу не вышла»: no order was ever sent). An occupation is the wish
    for the body to work by itself; the pause was for the hands to be the agent's. Minutes the pause had left, 0 when it
    was none. Left as it is: the routine switched off by the panel, the overseer's pause, the elder's gathering hold, a pause
    the agent asked to keep (`routine pause N держать`), and any pause under a rest (`отдых`, `у костра`)."""
    now = time.time() if now is None else now
    if key in REST_KEYS:
        return 0
    try:
        import routine
        rt = routine.Routine(data, bot)
        left = float(rt.st.get("pausedUntil") or 0) - now
        if left <= 0 or rt.st.get("pausedBy") in ("overseer", "elder", "hold"):
            return 0
        rt.st["pausedUntil"] = 0
        rt.st["pausedBy"] = ""
        rt.save()
        return max(1, int(math.ceil(left / 60)))
    except Exception:      # noqa: BLE001 — the pause stays: the stand text says so
        return 0


def _parked_stop(data, bot, by, nothing_runs):
    """A stop over the goals parked while their kiln burns (parked.py): the elder's stop (by) takes off the elder's parked
    goals; the soul's own stop, when nothing else runs, its own parked ones — the elder's stay (only `цель отказ`).
    Words of what was taken off or kept, "" when none were parked."""
    try:
        import parked
    except Exception:      # noqa: BLE001
        return ""
    if by:
        off = parked.drop_where(data, bot, lambda g: bool(g.get("by")))
        return ("отложенная цель снята: %s — тело к ней не вернётся" % ", ".join("«%s»" % parked.goal_words(g) for g in off)
                if off else "")
    if not nothing_runs:
        left = parked.rows(data, bot)
        return ("отложенные цели остались: %s (снять: процессы бросить N)" % ", ".join(
            "«%s»" % parked.goal_words(g) for g in left)) if left else ""
    off = parked.drop_where(data, bot, lambda g: not g.get("by"))
    kept = parked.elder_rows(data, bot)
    out = []
    if off:
        out.append("отложенная цель снята: %s — тело к ней не вернётся" % ", ".join("«%s»" % parked.goal_words(g) for g in off))
    if kept:
        out.append("цель старосты отложена и остаётся: %s — снять только отказом: цель отказ '<почему>'" % ", ".join(
            "«%s» (%s)" % (parked.goal_words(g), g.get("by")) for g in kept))
    return "; ".join(out)


def refuse(data, bot, why, send=None):
    """`цель отказ '<почему>'`: the resident takes off the goal the elder set it, with words the elder reads
    (claudebots/elder-goals.jsonl); its own occupation — stopped as `занятие стоп`. An elder's goal parked while its kiln
    burns (parked.py) is refused the same way, when no elder's goal runs."""
    if why:                                 # «Железа нет, вся крица ушла» with 45 blooms in the bag: the facts first (20.11 «Проба»)
        try:
            import speechtruth
            facts = speechtruth.absence_gate(data, bot, why)
        except Exception:      # noqa: BLE001
            facts = None
        if facts:
            return "нельзя: " + facts + " Тогда повтори отказ, если правда нечем."
    occ = load(data, bot)
    if not running(occ) or elder_goal(occ) is None:
        try:
            import parked
            pg = parked.elder_rows(data, bot)
        except Exception:      # noqa: BLE001
            pg = []
        if pg:
            g = pg[0]
            if not why:
                return "нельзя: скажи почему — цель отказ '<почему>': %s прочтёт" % g.get("by")
            parked.drop_goal(data, bot, g)
            history(data, bot, dict(g, status="refused", result="отказ: " + why, started=None, ended=round(time.time())))
            elder_log(data, bot, g, "отказ", why)
            return "отложенная цель «%s» снята; отказ передан %s: «%s»" % (goal_words(g), _to(g.get("by")), why)
    if not running(occ):
        return "цели нет — отказываться не от чего"
    g = elder_goal(occ)
    if g is None:
        old, jid = stop(data, bot, why or "сам остановил")
        if jid and send:
            try:
                send({"do": "stop", "target": jid})
            except Exception:      # noqa: BLE001
                pass
        return "занятие «%s» было твоим — остановлено; тело свободно" % old.get("what")
    if not why:
        return "нельзя: скажи почему — цель отказ '<почему>': %s прочтёт" % g.get("by")
    if g is occ:
        old, jid = stop(data, bot, "отказ: " + why, status="refused", resume=False)
        if jid and send:
            try:
                send({"do": "stop", "target": jid})
            except Exception:      # noqa: BLE001
                pass
    else:                                   # resting: the paused goal is not taken up again
        update(data, bot, lambda o: o.pop("after", None) if running(o) else False)
        history(data, bot, dict(g, status="refused", result="отказ: " + why, started=None, ended=round(time.time())))
    elder_log(data, bot, g, "отказ", why)
    return "цель «%s» снята; отказ передан %s: «%s»" % (goal_words(g), _to(g.get("by")), why)


# ---- what the routine was going to tell the soul ----

HELD_KEEP = 6
OWN_ASKS = {"роль", "работа", "дом", "стройка", "поручение"}     # occupations whose own questions (a drawing, a build's end) go to it


def _held_path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", "asks-held.jsonl")


def _held(data, bot, n=3):
    try:
        with open(_held_path(data, bot), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f.read().splitlines()[-n:] if x.strip()]
    except (OSError, ValueError):
        return []
    return [str(r.get("msg") or "")[:160] for r in rows]


def clean(text):
    """A routine's line without its instructions how to talk («скажи … по-своему», «своими словами»): the soul's voice is
    its own (docs/soul.md: «Шаблонные подсказки … убираются»)."""
    out = re.sub(r"[^.!?]*(?:по-своему|своими словами|повод поговорить|Скажи об этом|расскажи соседям)[^.!?]*[.!?]?", "",
                 text or "")
    return re.sub(r"\s{2,}", " ", out).strip()


def ask_filter(rt, text, important=False):
    """routine.Routine.ask: the text to tell its agent, or None. Not in soul mode: as it was. In soul mode only the
    questions of the work the soul chose itself (a drawing for its house in «дом», a build's end in «стройка») and only
    important ones, without the code's lines how to talk; the rest is kept for `занятие` (asks-held.jsonl)."""
    data, bot = getattr(rt, "data", None), getattr(rt, "id", None)
    if data is None or bot is None or not soul_on(data, bot):
        return text
    occ = load(data, bot)
    if important and running(occ) and occ.get("what") in OWN_ASKS:
        t = clean(text)
        if t:
            return t
    try:
        p = _held_path(data, bot)
        jsonio.append_line(p, {"t": round(time.time()), "msg": clean(text)[:300]})
        with open(p, encoding="utf-8") as f:
            rows = f.read().splitlines()
        if len(rows) > 4 * HELD_KEEP:
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(rows[-HELD_KEEP:]) + "\n")
    except OSError:
        pass
    try:
        rt.note("душе не сказано (её выбор): " + (text or "")[:100])
    except Exception:      # noqa: BLE001
        pass
    return None


# ---- the routine's side: the gate, the soul's look, the ends ----

def downtime(rt, occ, entries, now):
    """The time the service or the server stood is no occupation's time (03.11 «жители как игроки»: the goal survives a
    restart — a goal of two hours ended «время вышло» at the first look after the PC was off for the night, and the body
    stood till the agent chose again). While the body is out of the world the occupation's clock does not run out
    (rt.occ_up_at None: gate's «время вышло» waits); back after more than GOAL_GAP, its «until» is put off by the time
    away. The first look of a new service: away since its occupation's file was last written. The occupation (as now)."""
    last = getattr(rt, "occ_up_at", None)
    if not _world_up(rt, entries, now) and _state_file(rt, entries) is not None:
        # (its state file there and old: the server stands; no file at all — nothing known, the clock runs as before)
        if last is not None:
            rt.occ_down_from = last
        rt.occ_up_at = None
        return occ
    since = last
    if since is None:
        since = getattr(rt, "occ_down_from", None)
        if since is None:                   # (the service's own last writes: the occupation, the routine's notes)
            marks = []
            for p in (path(rt.data, rt.id), os.path.join(rt.data, "claudebots", str(int(rt.id)), "brain", "routine.json")):
                try:
                    marks.append(os.path.getmtime(p))
                except OSError:
                    pass
            since = max(marks) if marks else now
    rt.occ_up_at, rt.occ_down_from = now, None
    gap = now - float(since)
    if gap <= GOAL_GAP:
        return occ
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        o["until"] = round(_num(o.get("until"), now) + gap)
        o.setdefault("detail", {})["away"] = round(_num((o.get("detail") or {}).get("away")) + gap)
    try:
        return update(rt.data, rt.id, fn)
    except Exception:      # noqa: BLE001 — not put off: as before
        return occ


def gate(rt, brain, entries, now=None):
    """The first thing of every look of the routine (its kinds too). True: the look is the soul's — the occupation's
    deeds and the instinct (soul_tick), the routine's own tick must not run. False: the routine's own tick as before (no
    soul mode; the occupation «работа» (old «роль») — rt.soul_mode set, its deeds tagged; the autopilot — rt.soul_mode off)."""
    now = time.time() if now is None else now
    rt.occ_stamp = None
    rt.soul_mode = False
    if getattr(rt, "data", None) is None or not soul_on(rt.data, rt.id):
        return False
    alive = soul_alive(rt.data, rt.id, now)
    flags = rt.st.setdefault("flags", {})
    if alive:
        if flags.pop("soul-silent-since", None) is not None and flags.pop("autopilot", None):
            rt.note("душа снова здесь: автопилот выключен")
    else:
        flags.setdefault("soul-silent-since", now)
    occ = load(rt.data, rt.id)
    if running(occ):
        occ = downtime(rt, occ, entries, now)
    # (a night's rest lasts till morning whatever minutes were named: 20.10 lab ab, Любава's «отдых 0» ran out every five
    # minutes, woke her, she lay down again and the hurried night stopped each time — the morning ends it, d_rest)
    if running(occ) and now >= _num(occ.get("until")) and not (occ.get("detail") or {}).get("night") \
            and getattr(rt, "occ_up_at", None) is not None:
        if not renew(rt, occ, now):
            finish(rt, occ, "done", "время вышло", brain)
        occ = load(rt.data, rt.id)
    run = running(occ)
    if run and occ.get("what") in ("работа", "роль"):
        rt.soul_mode = True
        rt.occ_stamp = occ.get("started")
        return False
    if not run and not alive and now - _num(flags.get("soul-silent-since"), now) > AUTOPILOT_AFTER and not _player(rt):
        # (the pilot's resident has no playbook to fall back on — playermode.py: its instinct, hands and the dispatcher go on)
        if not flags.get("autopilot"):
            flags["autopilot"] = now
            rt.note("душа молчит %d мин: автопилот — прежний распорядок, пока она не ответит"
                    % ((now - _num(flags.get("soul-silent-since"), now)) // 60))
        return False
    rt.soul_mode = True
    soul_tick(rt, brain, entries, occ if run else None, alive, now)
    return True


def _player(rt, data=None, bot=None):
    """The pilot's resident (playermode.py)."""
    try:
        import playermode
        return playermode.on(getattr(rt, "data", None) if rt is not None else data,
                             getattr(rt, "id", None) if rt is not None else bot)
    except Exception:      # noqa: BLE001
        return False


def idle(rt, now=None):
    """routine.Routine.tick found no deed. True in soul mode (no «ask the agent for work»: the soul chooses when it
    wants); «работа» with nothing for a while is over."""
    now = time.time() if now is None else now
    if getattr(rt, "data", None) is None or not soul_on(rt.data, rt.id):
        return False
    occ = load(rt.data, rt.id)
    if running(occ) and occ.get("what") in ("работа", "роль") and occ.get("started") == getattr(rt, "occ_stamp", None):
        _empty(rt, occ, now, "по этой работе сейчас дел нет")
    return True


def _empty(rt, occ, now, why, grace=None):
    """No deed for the occupation at this look: over once that lasts grace (EMPTY_GRACE, or EMPTY_NONE)."""
    grace = EMPTY_GRACE if grace is None else grace
    since = (occ.get("detail") or {}).get("emptySince")
    if since is None:
        stamp = occ.get("started")

        def fn(o):
            if not running(o) or o.get("started") != stamp:
                return False
            o.setdefault("detail", {})["emptySince"] = round(now, 1)
        update(rt.data, rt.id, fn)
        return
    if now - _num(since) >= grace:
        if int(occ.get("done") or 0) or occ.get("what") in ("работа", "роль"):
            finish(rt, occ, "done", why)
        else:
            last = ((occ.get("detail") or {}).get("failed") or [None])[-1]     # what failed before, it is the why
            finish(rt, occ, "failed", "делать было нечего: " + why + ("; до того: %s" % last if last else ""))


def _unempty(rt, stamp):
    """A deed came again: the occupation's wait for «nothing to do» starts anew."""
    def fn(o):
        if not running(o) or o.get("started") != stamp or "emptySince" not in (o.get("detail") or {}):
            return False
        o["detail"].pop("emptySince", None)
    update(rt.data, rt.id, fn)


def _usable(rt, ctx, d, now, tried=()):
    import routine
    if d is None or d.key in tried:
        return False
    if rt.st["aside"].get(d.key, 0) > now:
        return False
    off = routine.admin_off(rt.data, rt.id)
    if off and any(d.key == k or d.key.startswith(k + "-") for k in off):
        return False
    cl = routine.CLAIM.get(d.key) if d.claim else None
    if cl and cl[0] != rt.id and cl[1] > now:
        return False
    if routine.eating.blocked(ctx, rt, d):
        return False                            # eats while its agent chooses its food; roots not as the last resort (12.11)
    return not routine.give_no_room(ctx, d)     # (their bag full, e416)


def order_holds(body, deed):
    """The body is at an order, and the deed chosen is not one that may take its place (only a node's forced deed goes
    without ifidle): nothing is sent this look (26.11 «Проба» e3)."""
    return bool((body or {}).get("task")) and (deed is None or not getattr(deed, "force", False))


OUT_FAR = 400               # metres from the village's centre: a resident with no occupation this far out goes home first
HOME_WALK_MAX = 3000        # … unless it is farther than a walk (a teleport, a moved village): then it is the admin's case
HOME_ASIDE = 600


def home_first(ctx, rt, now=None):
    """The walk to its village when the body, between occupations, stands over OUT_FAR from the centre (26.11 «Проба»
    e1: a scouting after a scouting, each from where the last one ended), or None: near enough, no village, or farther
    than a walk."""
    now = time.time() if now is None else now
    c, pos = ctx.center(), ctx.pos()
    if not c or not pos or float((rt.st.get("aside") or {}).get("home-far", 0) or 0) > now:
        return None
    away = math.dist([pos[0], pos[-1]], [c[0], c[-1]])
    if away <= OUT_FAR or away > HOME_WALK_MAX:
        return None

    def failed(r, c2, msg):
        r.st.setdefault("aside", {})["home-far"] = time.time() + HOME_ASIDE
    return _routine().Deed("home-far", "домой: я в %d м от деревни — дальше дела оттуда" % away,
                           ["travel", "%d,%d" % (c[0], c[-1])], night=True, quiet=True, fail=failed)


def _hands(ctx, rt, sat=None, smax=None):
    """Idle hands by day: lifetree.idle_hands (kept for the callers of before)."""
    import lifetree
    yield from lifetree.idle_hands(ctx, rt, float(sat) / float(smax) if sat is not None and smax else None)


def instinct(ctx, rt, alive):
    """The soul's body, every look its tree of survival (lifetree.survival, 23.10 Пакет А — one tree for the soul and the
    routine): its things after death, an order a hunger broke off given back, food (Е1–Е12), a hungry neighbour fed,
    dead tired at night — its own bed, idle hands by day."""
    import lifetree
    yield from lifetree.survival(ctx, rt, soul=True, alive=alive, hands_after=HANDS_AFTER)


def _begin(rt, ctx, occ, now):
    """What the occupation notes at its first look: where it began and what the bag held (its «enough»)."""
    det = occ.get("detail") or {}
    if det.get("at") is not None:
        return occ
    e = BY_KEY.get(occ.get("what")) or {}
    base = {}
    if e.get("enough") is not None:
        rx = getattr(e["enough"], "rx", None)
        if rx:
            base[rx] = ctx.count(rx)
    pos = ctx.pos()
    stamp = occ.get("started")

    def fn(o):
        if not running(o) or o.get("started") != stamp:
            return False
        d = o.setdefault("detail", {})
        d["at"] = [int(v) for v in pos] if pos else [0, 0, 0]
        d["base"] = base
    if e.get("key") == "склад" and ctx.vid is not None:
        try:                                # the stores sorted now, not at their 10 minutes (routine.sort_asked)
            p = os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "sort-now")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "a").close()
            os.utime(p, None)
        except OSError:
            pass
    return update(rt.data, rt.id, fn)


def next_deed(rt, ctx, occ, now):
    """The occupation's next deed, or None (it is over, or has nothing at this look)."""
    e = BY_KEY.get(occ.get("what"))
    if e is None or e.get("deeds") is None:
        finish(rt, occ, "failed", "такого занятия нет")
        return None
    occ = _begin(rt, ctx, occ, now)
    if not running(occ):
        return None
    tried = set((occ.get("detail") or {}).get("tried") or [])
    held = []                               # deeds there were, but set aside or tried already at this look
    services = []                           # … each a service step of it or not (is_service)
    try:
        if e.get("enough") is not None:
            got = e["enough"](ctx, rt, occ)
            if got:
                raise Finished("довольно: " + got)
        if e.get("waits") is not None and e["waits"](ctx, rt, occ):
            clock(rt, now, False)           # (a neighbour's answer awaited: no stall meanwhile)
            return None
        if occ.get("what") == "цель":
            stuck = watch(rt, ctx, occ, now)
            if stuck:
                stalled(rt, occ, stuck)
                return None
        if occ.get("what") in PACK_KEYS and not (occ.get("detail") or {}).get("packed"):
            # Food along before going far (А3, plan §4.2 node 9; 23.10 lab: Милава went scouting 300 m off with none and
            # starved at a cliff): a few pieces from the store, once; none to be had and the belly half empty — not begun.
            # More than it takes for the way stays in the store (25.10 Железный Брод: Лада went 250 m off with 42 pieces,
            # the village's roasted food all of it).
            import lifetree
            import villagefood
            # A meal eaten for its pause before the way (02.11 голод ×1, пакет 2: while its delay lasts the satiety does not
            # fall — players eat a meal before a long trip, not at the threshold); cooked first of the bag's things
            d = lifetree.pause_meal(ctx, rt)
            if d is not None:
                d.occ = occ.get("started")
                return d
            d = villagefood.surplus(ctx, rt, keep=lifetree.PACK_MIN * 2, near=None)
            if d is not None:
                d.occ = occ.get("started")
                return d
            occ.setdefault("detail", {})["packed"] = True
            update(rt.data, rt.id, lambda o: o.setdefault("detail", {}).__setitem__("packed", True) if running(o) else False)
            d = lifetree.pack_food(ctx, rt)
            if d is not None:
                d.occ = occ.get("started")
                return d
            short = lifetree.pack_short(ctx, rt)
            if short and not food_trip(occ):    # (the hunt, a trek for berries: the food is out there — №71)
                raise Cannot(short)
        for d in _routine().tool_checked(ctx, rt, e["deeds"](ctx, rt, occ)):
            svc = d is not None and is_service(d.key, d.label)
            if _usable(rt, ctx, d, now, () if svc else tried):     # (a service step: aside a while, never tried for good)
                if (occ.get("detail") or {}).get("emptySince") is not None:
                    _unempty(rt, occ.get("started"))
                d.occ = occ.get("started")
                return d
            if d is not None:
                held.append(d.label)
                services.append(svc)
    except Cannot as why:
        finish(rt, occ, "failed", str(why))
        return None
    except Finished as what:
        finish(rt, occ, "done", str(what))
        return None
    except Exception as ex:      # noqa: BLE001 — a broken skill ends the occupation, never loops
        import traceback
        try:
            with open(os.path.join(rt.data, "claudebots", str(rt.id), "brain", "routine-error.txt"), "w",
                      encoding="utf-8") as f:
                f.write(time.strftime("%d.%m %H:%M:%S occupation\n") + traceback.format_exc())
        except OSError:
            pass
        rt.note("занятие «%s»: ошибка %s: %s" % (occ.get("what"), type(ex).__name__, str(ex)[:120]))
        finish(rt, occ, "failed", "умение сломалось (ошибка кода %s) — это для инженера" % type(ex).__name__)
        return None
    if held and all(services):
        # Only its service steps now, set aside a while (a put-away to full stores, the walk home): it waits for them, not
        # «делать было нечего» (01.11 Железный Брод №29: its «nothing to do» from before the night ended the goal the
        # moment the body woke); a goal that stands so is the stall watch's (watch)
        if (occ.get("detail") or {}).get("emptySince") is not None:
            _unempty(rt, occ.get("started"))
        return None
    # Why there is nothing, in words (20.10 lab: four in the wild heard «больше тут делать нечего» and stood): what was
    # tried or set aside after a failure, else what the body last answered for it — not the catalog's description of the
    # occupation (01.11 Железный Брод №37: «(… нужна мотыга)» read as the reason, with the hoe in the bag)
    if held:
        why = "уже пробовал(а) и не вышло: %s" % ", ".join(dict.fromkeys(held))
    else:
        last = ((occ.get("detail") or {}).get("nothing") or [])[-2:]
        why = "тело не нашло, за что тут взяться" + (": последнее — %s" % "; ".join(last) if last else "")
    if occ.get("how") == "диспетчер" and not int(occ.get("done") or 0) and not int(occ.get("fails") or 0):
        # The dispatcher's occupation with nothing at its very first look: over at once (its need set aside by the
        # dispatcher, dispatcher._settle), not EMPTY_GRACE of standing (03.11 «живые жители»: the dry run saw a deed,
        # the live look none)
        finish(rt, occ, "failed", "делать было нечего: " + why)
        return None
    _empty(rt, occ, now, why, EMPTY_GRACE if held else EMPTY_NONE)
    return None


SWEEP_EVERY = 15            # seconds between two looks at the sign of a goal while the routine is paused


def sweep_met(rt, entries, occ, now, brain=None):
    """A goal whose sign is met ends even while the routine is paused (`routine pause`, the agent's own): soul_tick's
    look stops at the pause before next_deed, where the check of «довольно» is (16.11 «Проба», Забава: «хочу нож» —
    she made the knife herself, paused the routine, the goal stood 8 minutes with the knife in her bag). True: it ended."""
    if not (running(occ) and occ.get("what") == "цель") or now - _num(getattr(rt, "sweep_at", 0)) < SWEEP_EVERY:
        return False
    rt.sweep_at = now
    try:
        import routine
        ctx = routine.Ctx(rt.data, rt.id, entries)
        if not ctx.body() or now - _num(ctx.state().get("ts")) > IDLE_STATE:
            return False                    # (the server is down: nothing to see)
        ctx.rt = rt
        got = goal_enough(ctx, rt, occ)
    except Exception as ex:      # noqa: BLE001 — not looked: the next look
        try:
            rt.note("цель: проверка на паузе — %s: %s" % (type(ex).__name__, str(ex)[:100]))
        except Exception:      # noqa: BLE001
            pass
        return False
    if not got:
        return False
    rt.last_ctx = ctx
    finish(rt, occ, "done", "довольно: " + got, brain)
    return True


def end_met(data, bot, tid, n, words):
    """`хочу <цель> N да` for a goal that is already met: the same goal still running as an occupation ends at once with
    «довольно: …» (16.11 «Проба», Забава: «нож: уже есть (1)» was told, the occupation «цель нож*1» ran on). The
    occupation's words as ended, or ""."""
    cur = load(data, bot)
    if not _watched(cur):
        return ""
    t0, n0 = goal_arg(cur)
    if t0 != tid or n0 > n or (cur.get("detail") or {}).get("to"):
        return ""                           # (another goal, or one into a store: its own end)
    old, _ = stop(data, bot, "довольно: " + str(words)[:160], "done")
    return "цель «%s» закончена: %s" % (goal_words(old), words) if old else ""


def _why(rt, source, what, layer=None, candidates=None, interrupts=None, occ=None):
    """The shadow chooser's line (chooser.py, Д5 step 1): what began, by whom, in which layer. A side look: it never fails
    the body's work and changes nothing."""
    try:
        import chooser
        chooser.note(rt.data, rt.id, source, what, layer=layer, candidates=candidates, interrupts=interrupts,
                     current=chooser.current_of(rt, occ))
    except Exception:      # noqa: BLE001
        pass


def _why_deed(rt, pairs, at, deed, occ, best, home, hands):
    """Which place gave the deed soul_tick starts (a tree node, home, the idle hands, the occupation), as the shadow chooser's
    line. pairs: the tree's (importance, Deed) list, at: the index of the node taken (or None)."""
    try:
        import chooser
        import lifetree
        label = str(getattr(deed, "label", "") or getattr(deed, "key", ""))
        tree = best is not None and deed is best[1]
        if tree:
            key = next((k for k, v in lifetree.IMP.items() if v == best[0]), None)
            src = "lifetree:%s" % key if "lifetree:%s" % key in chooser.SOURCES else "lifetree:other"
            layer = chooser.layer_of_importance(best[0])
        elif home is not None and deed is home:
            src, layer = "home_first", None
        elif hands:
            src, layer = "lifetree:hands", None
        else:
            src, layer = ("occupation.elder" if occ is not None and occ.get("by") else "occupation.deed"), None
        board = str(getattr(deed, "key", "")).startswith("board-") or label.startswith("доска")
        if board and not tree:
            src, layer = "commonboard", None
        cands = []
        if tree:
            for imp, d in (pairs or [])[at or 0:(at or 0) + 3]:
                k = next((k for k, v in lifetree.IMP.items() if v == imp), None)
                s = "lifetree:%s" % k if "lifetree:%s" % k in chooser.SOURCES else "lifetree:other"
                cands.append((s, getattr(d, "label", "") or getattr(d, "key", ""), chooser.layer_of_importance(imp), imp))
        else:
            cands.append((src, label, layer or chooser.layer_of(src)[0], None))
            if best is not None:
                s = "lifetree:%s" % next((k for k, v in lifetree.IMP.items() if v == best[0]), None)
                cands.append((s if s in chooser.SOURCES else "lifetree:other", getattr(best[1], "label", ""),
                              chooser.layer_of_importance(best[0]), best[0]))
        _why(rt, src, label, layer=layer, candidates=cands, interrupts=bool(tree and occ is not None), occ=occ)
    except Exception:      # noqa: BLE001
        pass


def breaks_off(rt, ctx, occ, best, note=True):
    """Д5 step 4, the one rule of breaking off (docs/d5-one-chooser.md): may the tree's best node take the body from the
    running occupation, between its deeds? Only беда and тело (chooser.INTERRUPTING: storm, wounds, hunger, sleep, a
    starving neighbour), the agent's own order a forced deed broke off coming back (resume), and a bag too full for the
    occupation to go on (bagtidy.IMP_FULL — a step of the deed itself). Anything else — a share, the elder's word, the
    bag's tidying, the village's hearth, rot to the compost — waits for the occupation's end: a «waited» line, once.
    Before (till 29.11) any node at or over the occupation's importance (7 by day) broke it off."""
    import lifetree
    if best is None or best[0] < lifetree.occupation_importance(ctx, occ):
        return False
    try:
        import bagtidy
        import chooser
        imp = best[0]
        full_bag = imp == bagtidy.IMP_FULL and getattr(best[1], "key", None) == "bag-unload"   # (by its deed, not the
        # number alone: «Проба» 29.11 — a tree-seed planting of the same 7,6 broke off goals as if it were the full bag)
        if imp == lifetree.IMP.get("resume") or full_bag or chooser.layer_of_importance(imp) in chooser.INTERRUPTING:
            return True
        if not note:
            return False
        key = next((k for k, v in lifetree.IMP.items() if v == imp), None)
        src = "lifetree:%s" % key if "lifetree:%s" % key in chooser.SOURCES else "lifetree:other"
        chooser.waited(rt.data, rt.id, src, str(getattr(best[1], "label", "") or getattr(best[1], "key", "")),
                       chooser.current_of(rt, occ))
        return False
    except Exception:      # noqa: BLE001 — the rule's own failure: the tree as before
        return True


def soul_tick(rt, brain, entries, occ, alive, now):
    """One look of the soul's body: wait for the job running; else instinct, else the occupation's next deed."""
    import routine
    rt.brain = brain
    rt.take_outside()
    if occ is not None and not rt.busy() and rt.paused() and sweep_met(rt, entries, occ, now, brain):
        return
    if now < rt.next_at or rt.busy() or rt.paused() or routine.handoffs.held(routine.HOLD, rt.id, now) or routine.vein_holds(rt):
        return
    rt.next_at = now + routine.TICK
    if occ is not None and _world_up(rt, entries, now):
        beat(rt, occ, now)                  # (the goal's clock: the service up, the body in the world)
    job = rt.st.get("job")
    if job:
        if not rt.recovered:
            rt.recovered = True
            rt.recover(entries, brain)
            return
        if rt.cut_for_life(entries, job):
            return                          # (А4: an occupation's deed in progress gives way to the tree's node)
        free = not routine.Ctx(rt.data, rt.id, entries).busy()
        rt.free_seen = rt.free_seen + 1 if free else 0
        if now - _num(job.get("at"), now) > routine.JOB_TIMEOUT or (rt.free_seen >= 3 and now - _num(job.get("at"), now) > 120):
            rt.note("итог не пришёл: %s" % job.get("label"))
            rt._release(job)
            rt.st["job"] = None
            rt.save()
        return
    rt.recovered = True
    ctx = routine.Ctx(rt.data, rt.id, entries)
    e = ctx.entries.get(rt.id)
    if e:
        rt.events_path = os.path.join(rt.data, *e["events"].split("/"))
    s = ctx.state()
    if not ctx.body() or now - s.get("ts", 0) > routine.ctl.SERVER_SILENT:
        return
    try:                                    # starving: its elder hears «X голодает» (villagewatch.py, 23.10 lab)
        import villagewatch
        villagewatch.hunger_check(rt.data, rt.id, ctx.body(), now)
    except Exception:      # noqa: BLE001
        pass
    flags = rt.st.setdefault("flags", {})
    import lifetree
    if ctx.body().get("task") and not lifetree.urgent(ctx, rt):
        flags.pop("idle-since", None)
        if occ is not None:
            clock(rt, now, False)           # (the goal's own time stands meanwhile: the stall watch)
        return                              # its own order (the soul's) or another's: the body is busy with it
    if occ is not None:
        flags.pop("idle-since", None)
    else:
        flags.setdefault("idle-since", now)  # (idle hands: lifetree.idle_hands)
    rt.last_ctx = ctx
    ctx.rt = rt
    try:                                    # the village's ladder counted (ladder.py: once in 300 s a village, by its file)
        import ladder
        ladder.refresh(rt, ctx, now)
    except Exception as ex:      # noqa: BLE001 — no count: the menu and the work layer go without the ladder
        err = "лестница: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120])
        if flags.get("ladder-err") != err:  # (noted once, not every look)
            flags["ladder-err"] = err
            rt.note(err)
    # The sorter (plan §6): the tree's nodes and the providers' (village food, the hearth, the character's sleep and
    # leisure), against the soul's occupation at its own importance (7 by day); the best usable one goes.
    best = None
    try:                                    # the work layer gives the work: no idle hands (node 11) beside it
        import worklayer
        work_on = worklayer.on_for(ctx)
    except Exception:      # noqa: BLE001
        work_on = False
    pairs = lifetree.life_pairs(ctx, rt, soul=True, alive=alive, hands_after=None if work_on else HANDS_AFTER)
    best_at, side_taken, home = None, False, None       # (the shadow chooser's notes: the node taken, the hands, home)
    for i, (imp, d) in enumerate(pairs):
        if _usable(rt, ctx, d, now):
            best = (imp, d)
            best_at = i
            break
    if occ is not None and best is not None and not breaks_off(rt, ctx, occ, best):
        # Д5 step 4: the first node waits for the occupation's end — the first one under it that may break off goes
        # (the review: the hearth's duty 8,5 waiting at night must not hide sleep 8,0, the bag's wear a full bag)
        for i, (imp, d) in enumerate(pairs[best_at + 1:], best_at + 1):
            if breaks_off(rt, ctx, occ, (imp, d), note=False) and _usable(rt, ctx, d, now):
                best, best_at = (imp, d), i
                break
    deed = best[1] if best else None
    if order_holds(ctx.body(), deed):
        # The body is at an order and only an urgent node let this look go on (its things after death, a storm): only that
        # node's own forced deed may take the body's place. Its deed not ready at this look (set aside, not safe yet), a
        # plain deed sent with ifidle only hears «not idle» again and again (26.11 «Проба» e3: Федот walked to his bag by
        # his agent's `go`, the routine's «дойти до рощи за палками» ×14 in a minute).
        if occ is not None:
            clock(rt, now, False)
        return
    try:                                    # a parked goal whose work is done comes back (parked.py, 15.11)
        import parked
        if parked.tick(rt, ctx, occ, now, brain):
            _why(rt, "parked.resume", "вернулась отложенная цель", interrupts=occ is not None, occ=occ)
            rt.save()
            return
    except Exception as ex:      # noqa: BLE001 — parked goals unreadable: the occupation as it is
        rt.note("отложенные: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120]))
    held_off = occ is not None and _num(occ.get("holdUntil")) > now     # (a `stop` over a goal that goes: body_order)
    stays = occ is not None and not breaks_off(rt, ctx, occ, best)      # (Д5 step 4: the one rule of breaking off)
    if held_off:
        clock(rt, now, False)
        if stays:
            return                          # (the body stands: no idle hands meanwhile, what is urgent goes)
    if occ is not None and not held_off and stays:
        # The body's reflex first: out of a pit it was stuck in, then the work (routine.unstuck_deed).
        d = routine.unstuck_deed(ctx, rt)
        d = d if _usable(rt, ctx, d, now) else next_deed(rt, ctx, occ, now)
        if d is not None and getattr(d, "later", None) == "wait" and getattr(d, "work", None) and not held_off:
            # A goal that has only its own burning work to wait for (a kiln, a charcoal pit): parked, the body free for
            # other work till the mod says it is done (15.11: «предпочитают просто ждать около ямы») — parked.py
            try:
                import parked
                if parked.park(rt, ctx, occ, d, now, brain):
                    _why(rt, "parked.park", str(getattr(d, "label", "") or "цель отложена"), occ=occ)
                    rt.save()
                    return
            except Exception as ex:      # noqa: BLE001 — not parked: it waits as before
                rt.note("отложить цель: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120]))
        if d is None or getattr(d, "later", None) == "wait":
            # Its slow work goes by itself (a kiln, a pit, a barrel), or it waits for a neighbour's answer, or has no deed
            # at this look: the hands meanwhile at something of their own, the next look back to it (03.11 «живые
            # жители», шаг 3 — a player hunts while the kiln burns; the body sat an hour by it). The goal's clock stands
            # meanwhile (the side deed is no step of it).
            side = next((x for x in _hands(ctx, rt) if _usable(rt, ctx, x, now)), None)
            if side is not None:
                d = side
                side_taken = True
        deed = d or deed
    # No occupation, nothing urgent, and far out: home first, then the next work from there (26.11 «Проба» e1). Each scouting
    # or trek sets out from where the body stands, the work layer gives the next one there — the resident drifted out 200 m
    # an occupation with nothing to bring it back (Яким 250 m out, one scouting after another).
    home = home_first(ctx, rt, now) if occ is None and (best is None or best[0] < lifetree.occupation_importance(ctx, occ)) else None
    if home is not None and _usable(rt, ctx, home, now):
        deed = home
    elif occ is None and (best is None or best[0] < lifetree.occupation_importance(ctx, occ)):
        # No occupation and nothing urgent: first what the resident itself has in «потом» (a request it put off, its
        # promise, its plan for the day — goals.py), by itself, without its agent; it runs from the next look.
        try:                                # Д5 step 2: an older common work stood back for the occupation just over —
            import chooser                  # this look is its gap (it starts at the next one, before the soul's tick)
            if chooser.owed(rt.data, rt.id, now):
                return
        except Exception:      # noqa: BLE001
            pass
        try:
            import goals
            if goals.next_later(rt, ctx, now):
                rt.save()
                return
        except Exception as ex:      # noqa: BLE001 — «потом» broken: the work layer next, as before
            rt.note("потом: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120]))
        if work_on:
            # The work layer (worklayer.py, decision 2 of 17.11: «тело всегда при деле»): the next meaningful deed by the
            # village's need × its inclination × nearness, dry-checked and booked — in place of the old dispatcher and the
            # idle hands; it runs from the next look.
            try:
                import worklayer
                if worklayer.give(rt, ctx, now):
                    rt.save()
                    return
            except Exception as ex:      # noqa: BLE001 — the giver broken: the body lives as before
                rt.note("работа: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120]))
        # Nothing of its own: what is worth doing now, checked — the soul's «без дела» turn shows it as a menu (idlemenu.py,
        # the player 17.11 №1: «меню дел — да; выбирает сам житель»). Only counted and written here: nothing begins by it.
        try:
            import idlemenu
            idlemenu.refresh(rt, ctx, now)
        except Exception as ex:      # noqa: BLE001 — no menu: the turn comes without it
            rt.note("меню дел: ошибка %s: %s" % (type(ex).__name__, str(ex)[:120]))
    if deed is None:
        return
    _why_deed(rt, pairs, best_at, deed, occ, best, home, side_taken and deed is not (best[1] if best else None))
    if occ is not None:
        launched(rt, occ, deed, now)
    if deed.claim:
        routine.CLAIM[deed.key] = (rt.id, now + routine.JOB_TIMEOUT)
    rt.st["current"] = {"key": deed.key, "label": deed.label}
    if deed.fn is not None:                 # a change of the board: here and now
        try:
            deed.fn(ctx)
            rt.note("сделано: %s" % deed.label)
            if getattr(deed, "occ", None):
                settled(rt, {"key": deed.key, "label": deed.label, "occ": deed.occ}, "done", "")
        except Exception as ex:      # noqa: BLE001
            rt.note("не вышло: %s — %s" % (deed.label, ex))
            rt.st["aside"][deed.key] = now + 300
            if getattr(deed, "occ", None):
                settled(rt, {"key": deed.key, "label": deed.label, "occ": deed.occ}, "failed", str(ex))
        rt.save()
        return
    import threading
    import workbridge
    if workbridge.promote(rt, ctx, deed):
        return
    rt.thread = threading.Thread(target=rt._start, args=(deed, brain), daemon=True)
    rt.thread.start()


def words(msg):
    """The mod's answer in a few words for the soul."""
    import routine
    t = routine.reason_of(msg or "", 200)
    for rx, ru in WORDS:
        t = re.sub(rx, ru, t)
    return t[:160].strip(" ;,")


def settled(rt, job, state, msg):
    """The end of a routine job (Routine.on_event, Routine._start's answer at once): the occupation's count. A failure is
    remembered with what was tried, its deed not offered again; FAILS_END of them end the occupation."""
    stamp = job.get("occ")
    if not stamp:
        return
    msg = msg or ""
    benign = BENIGN.search(msg) or state == "stopped"
    ok = state in ("done", "ok") and (not job.get("ok") or re.search(job["ok"], msg))
    if state == "failed" and job.get("fine") and re.search(job["fine"], msg):
        ok = True
    if not ok and job.get("progress") and re.search(job["progress"], msg):
        ok = True                           # (a step of it moved — blocks set, the building not done yet: no failure)
    key, label = job.get("key") or "?", job.get("label") or job.get("key") or "?"
    # «Nothing» is no answer of a deed whose own mark of success is there (01.11 Железный Брод №29: «на склад: stick: … put 4
    # items into the container | 6.store: skipped (nothing like that in my bag)» — done, read as «пусто», never again)
    nothing = bool(NOTHING.search(msg)) and not (ok and job.get("ok"))
    svc = is_service(key, label)
    tried_once(rt, stamp, label, "stopped" if benign else "useless" if nothing else "pending" if ok else "failed", msg)
    if benign:
        return
    end, aside = [], []

    def fn(occ):
        if not running(occ) or occ.get("started") != stamp:
            return False
        det = occ.setdefault("detail", {})
        tried = det.setdefault("tried", [])
        if occ.get("what") in ("работа", "роль"):   # the line's playbook keeps its own failures (set aside, asked): counted only
            det.pop("emptySince", None)     # it had work after all: the wait for «nothing by the line» starts anew
            occ["done" if ok else "failedDeeds"] = int(occ.get("done" if ok else "failedDeeds") or 0) + 1
            if ok:
                det["doneLabels"] = ([x for x in det.get("doneLabels") or [] if x != label] + [label])[-5:]
            return
        lack = lacks_of(msg)
        if lack:                            # what this deed ran out of, from the mod's whole answer (e278: the words are cut)
            det.setdefault("lack", {})[label[:60]] = lack
        elif ok and label[:60] in (det.get("lack") or {}):
            det["lack"].pop(label[:60], None)
        if svc and (nothing or not ok):
            # A service step of it (a put-away, room in the bag, the walk home, a take from the store) that did not go:
            # set aside a while, not a deed of it that failed — no count, never «tried» for good, no end of the goal
            det["service"] = (det.get("service") or [])[-3:] + ["%s — %s" % (label, words(msg))]
            aside.append(key)
            return
        if nothing:
            if key not in tried:
                tried.append(key)
            det["nothing"] = (det.get("nothing") or [])[-3:] + ["%s — %s" % (label, words(msg))]
            if ok:
                occ["done"] = int(occ.get("done") or 0)
            return
        if ok:
            occ["done"] = int(occ.get("done") or 0) + 1
            det["doneLabels"] = ([x for x in det.get("doneLabels") or [] if x != label] + [label])[-5:]
            same = det.get("last") == [key, msg[:120]]
            det["same"] = int(det.get("same") or 0) + 1 if same else 1
            det["last"] = [key, msg[:120]]
            if det["same"] >= SAME_DONE and svc:
                aside.append(key)           # (a service step: a while, not for good)
            elif det["same"] >= SAME_DONE and key not in tried:
                tried.append(key)           # the same answer again and again: nothing more comes of it
            return
        occ["fails"] = int(occ.get("fails") or 0) + 1
        det["failed"] = (det.get("failed") or [])[-4:] + ["%s — %s" % (label, words(msg))]
        if (BY_KEY.get(occ.get("what")) or {}).get("own_fails") or job.get("ownFail"):
            # Its skill's hooks move on after a failure (the survey: another station, side, chunk — prospector): not
            # offered again is no deed of it, and two of them are no end; nothing at all to do ends it (_empty).
            return
        if key not in tried:
            tried.append(key)
        # (only its own deeds' failures end it: one of a step whose hooks move on — a leaf out of reach of the building,
        # 01.11 Железный Брод — counts in «неудач», not to the end)
        occ["endFails"] = int(occ.get("endFails") or 0) + 1
        if occ["endFails"] >= FAILS_END:
            end.append(dict(occ))
    update(rt.data, rt.id, fn)
    for k in aside:
        rt.st.setdefault("aside", {})[k] = max(_num(rt.st["aside"].get(k)), time.time() + SERVICE_ASIDE)
    if end:
        occ = end[0]
        finish(rt, occ, "failed", "; ".join((occ.get("detail") or {}).get("failed") or []))
