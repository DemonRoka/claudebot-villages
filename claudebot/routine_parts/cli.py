"""Part of routine.py (stage Д3, 28.11): the command line of the routine.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def bills_cli(rt, data, bot, args):
    """routine make <ware> [n] [for=Имя] [to=store|x,y,z;x,y,z] ['зачем'] | routine bills | routine unmake <номер>.
    Bills go to the village's crafter (Мастер), whoever orders them."""
    verb = args[0]
    ctx = Ctx(data, bot, ctl.bots_list())
    crafter_id = ctx.who("M") or bot
    crt = rt if crafter_id == bot else Routine(data, crafter_id)
    if verb == "bills":
        bl = crt.st.get("bills") or []
        wants = [w for w in ctx.view["wants"] if ware_of(w["item"])]
        if not bl and not wants:
            print("заказов нет (routine make <изделие> [n] [for=Имя] [to=store|x,y,z]; изделия: %s)" % ", ".join(WARES))
        for b in bl:
            print("  %s: %s ×%d %s%s" % (b["id"], WARE_RU.get(b["ware"], b["ware"]), b["n"],
                                       ("для " + b["for"]) if b.get("for") else ("куда: %s" % (b.get("to") or "склад")),
                                       (" — " + b["why"]) if b.get("why") else ""))
        for w in wants:
            print("  просьба #%s: %s ×%s для %s — %s" % (w["id"], w["item"], w["n"], ctx.name(w["for"]), w.get("why") or ""))
        return 0
    if verb == "unmake":
        bid = args[1] if len(args) > 1 else ""
        if not any(b["id"] == bid for b in crt.st.get("bills") or []):
            print("нет заказа %s (routine bills)" % bid)
            return 1
        crt.st["bills"] = [b for b in crt.st.get("bills") or [] if b["id"] != bid]
        crt.st["bills-cancel"] = ((crt.st.get("bills-cancel") or []) + [bid])[-30:]
        crt.save()
        print("заказ %s снят" % bid)
        return 0
    words = [a for a in args[1:] if "=" not in a]
    kv = dict(a.split("=", 1) for a in args[1:] if "=" in a)
    ware = (words[0] if words else "").lower()
    ware = {"черепица": "shingle", "кирпич": "brick", "горшок": "pot", "миска": "bowl", "крынка": "crock", "лейка": "wateringcan",
            "кашпо": "planter", "кувшинчик": "jug", "цветочный": "flowerpot", "bricks": "brick", "shingles": "shingle",
            "пила": "saw", "гвозди": "nails", "долото": "chisel", "пластина": "plate"}.get(ware, ware)
    if ware not in WARES:
        print("не знаю изделия «%s»; есть: %s" % (ware, ", ".join("%s (%s)" % (k, WARE_RU[k]) for k in WARES)))
        return 1
    n = next((int(w) for w in words[1:] if w.isdigit()), int(kv.get("n", WARES[ware][3])))
    why = " ".join(w for w in words[1:] if not w.isdigit())
    if ware not in smithwork.PRODUCTS and not kv.get("to") and kv.get("force") != "true":
        # Not for the store what it holds plenty of already (13.10 e65: 26 empty crocks lay in the village's stores).
        lying = stored(ctx, WARES[ware][0]) or 0
        if lying >= max(6, n):
            print("на складах уже лежит %s ×%d — не заказываю ещё (нужно правда — force=true; на места — to=…)"
                  % (WARE_RU[ware], lying))
            return 1
    b = {"id": "b%d" % int(time.time() * 10 % 10 ** 7), "ware": ware, "n": max(1, min(192, n)), "t": round(time.time()),
         "by": ctx.name(bot), "why": why[:120]}
    if kv.get("for"):
        b["for"] = kv["for"]
    to = kv.get("to")
    if ware in smithwork.PRODUCTS and to and to != "store":
        print("кузнечное изделие доставляется for=Имя или to=store; размещать его как глиняный блок нельзя")
        return 1
    if to == "doors":
        b["to"] = "doors"
        b["n"] = max(b["n"], len(door_cells(ctx)))
    elif to and to != "store":
        try:
            b["to"] = [[int(v) for v in cell.split(",")] for cell in to.split(";") if cell]
        except ValueError:
            print("to= — store или x,y,z[;x,y,z]")
            return 1
    crt.st.setdefault("bills", []).append(b)
    crt.save()
    print("заказ %s, делает %s: %s ×%d%s — распорядок %s и %s" % (
        b["id"], ctx.name(crafter_id), WARE_RU[ware], b["n"], (" (" + why + ")") if why else "",
        "выкует и соберёт" if ware in smithwork.PRODUCTS else "сделает и обожжёт",
        ("отдаст " + b["for"]) if b.get("for") else ("поставит на места" if b.get("to") else "отнесёт на склад")))
    return 0


def cli(args, bot=None, data=None):
    """routine [show] | skip <deed> [min] | pause [min] | resume | next (what it would do now) | build <plan> (a building
    the builder drew itself: queued, its materials got together, built)."""
    data = data or ctl.data_path()
    bot = int(bot or ctl.bot_entry()["id"])
    rt = Routine(data, bot)
    verb = args[0] if args else "show"
    if verb == "prospect":
        import prospectwork
        return prospectwork.cli(data, bot, args[1:])
    if verb == "skip" and len(args) > 1:
        mins = int(args[2]) if len(args) > 2 and args[2].isdigit() else 60
        rt.st["aside"][args[1]] = time.time() + mins * 60
        rt.st.setdefault("aside-edits", {})[args[1]] = {"at": time.time_ns(), "until": rt.st["aside"][args[1]]}
        rt.save()
        print("запрошено снятие отсрочки: %s" % args[1] if mins == 0 else "отложено: %s на %d мин" % (args[1], mins))
    elif verb == "pause":
        mins = int(args[1]) if len(args) > 1 and args[1].isdigit() else 30
        rt.st["pausedUntil"] = time.time() + mins * 60
        # Who paused (an occupation set lifts only the agent's own pause: occupation.lift_pause): the overseer, the elder's
        # gathering (gather.hold_routine: `elder`), or the agent's pause meant to stay (`держать`, e.g. a rest a player asked)
        words = [str(a).lower() for a in args[1:]]
        rt.st["pausedBy"] = ("overseer" if os.environ.get("CLAUDEBOT_ID_PREFIX") == "o" else "elder" if "elder" in words
                             else "hold" if ("держать" in words or "hold" in words) else "agent")
        rt.save()
        print("распорядок на паузе %d мин" % mins)
        try:                    # an occupation set stands meanwhile: its deeds are the routine's (e202)
            import occupation
            occ = occupation.load(data, bot)
            if occupation.running(occ):
                print("(занятие «%s» на время паузы стоит — тело его не ведёт; `routine resume` вернёт; пауза, которую занятия не снимают, — `routine pause N держать`)" % occ.get("what"))
        except Exception:      # noqa: BLE001
            pass
    elif verb == "resume":
        rt.st["pausedUntil"] = 0
        rt.st["pausedBy"] = ""
        rt.st["on"] = True
        rt.save()
        print("распорядок снова идёт")
    elif verb == "build" and len(args) > 1:
        name = args[1][:-5] if args[1].endswith(".json") else args[1]
        ctx = Ctx(data, bot, ctl.bots_list())
        ctx.rt = rt
        drawn = ctl.read_json(os.path.join(plans_dir(ctx), name + ".json"))
        if not drawn or not drawn.get("cells"):
            print("нет чертежа %s: сначала construct <вид> … dry=true" % name)
            return 1
        why = check_design(ctx, rt, name, name)
        if why:
            print("чертёж %s не годится: %s" % (name, why))
            return 1
        # Built by the village's carpenter: a plan another resident drew goes to its plans and its routine.
        builder = ctx.who("C") or bot
        if builder != bot:
            folder = os.path.join(data, "claudebots", str(builder), "plans")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(drawn, f, ensure_ascii=False)
            rt = Routine(data, builder)
        rt.st.setdefault("huts", {})[name] = {"plan": name, "at": drawn.get("origin"), "complete": False, "lack": None,
                                              "project": True, "kind": drawn.get("kind"), "by": bot}
        rt.save()
        if builder != bot:
            print("передал плотнику (%s): " % ctx.name(builder), end="")
        print("в очереди стройки: %s (%s у %s); материалы распорядок соберёт сам" % (
            name, drawn.get("kind"), " ".join(str(v) for v in drawn.get("origin") or [])))
    elif verb == "feast":
        # A feast asked for (a resident's or the admin's word: a guest, a birthday, a good deed done): today's supper at the
        # village's fire is a feast (feast_reason), the steward calls everyone, the agents there say toasts.
        why = " ".join(args[1:]).strip().strip("'\"")
        ctx = Ctx(data, bot, ctl.bots_list())
        if ctx.vid is None or not why:
            print("нужно: routine feast '<повод>' (живущему в деревне)")
            return 1
        day = Routine.night_key(ctx)
        village.set_done(data, ctx.vid, "feastAsk", {"day": day, "why": why[:80], "by": ctx.name(bot)}, ctx.name(bot),
                         "%s объявляет праздник: %s" % (ctx.name(bot), why[:80]))
        print("праздник сегодня (%s): %s — хозяйка накроет ужин у костра с 15:30, если будет котелок и миски" % (day, why[:80]))
    elif verb in ("make", "bills", "unmake"):
        return bills_cli(rt, data, bot, args)
    elif verb in ("off", "on") and len(args) > 1:
        # The agent above its routine (11.11: «ИИ должен быть строго выше распорядка и иметь возможность прерывать
        # его, править или переписывать»): one deed (its key or the start of it, as `routine next` shows) turned off for
        # good, or on again — as the admin's «выкл» in the panel, but the resident's own.
        key = args[1].strip()
        own = rt.st.setdefault("ownOff", [])
        if verb == "off":
            if key not in own:
                own.append(key)
            print("дело «%s» выключено в моём распорядке (вернуть: routine on %s)" % (key, key))
        else:
            hit = [k for k in own if k == key or k.startswith(key)]
            rt.st["ownOff"] = [k for k in own if k not in hit]
            print("дело «%s» снова в моём распорядке" % key if hit else "«%s» и так не выключено" % key)
        rt.save()
    elif verb in ("off", "on"):
        rt.st["on"] = verb == "on"
        rt.save()
        print("распорядок " + ("включён" if verb == "on" else "выключен"))
    elif verb == "add" and len(args) > 1:
        text = " ".join(args[1:]).strip().strip("'\"")[:200]
        items = rt.st.setdefault("ownItems", [])
        n = max([int(i.get("n") or 0) for i in items] + [0]) + 1
        items.append({"n": n, "text": text, "at": round(time.time())})
        rt.save()
        print("в мой распорядок записан пункт №%d: %s (видно в каждом ходе; выполняй своими приказами; убрать: routine rm %d)"
              % (n, text, n))
    elif verb == "rm" and len(args) > 1:
        items = rt.st.get("ownItems") or []
        left = [i for i in items if str(i.get("n")) != args[1]]
        rt.st["ownItems"] = left
        rt.save()
        print("пункт №%s убран" % args[1] if len(left) < len(items) else "нет пункта №%s" % args[1])
    elif verb == "list":
        ctx = Ctx(data, bot, ctl.bots_list())
        off = admin_off(data, bot) + [str(k) for k in rt.st.get("ownOff") or []]
        if ctx.vid is not None:
            n = 0
            for d in plan(ctx, rt):
                if d is None:
                    continue
                mark = " (выключено)" if any(d.key == k or d.key.startswith(k + "-") for k in off) else \
                    " (отложено)" if rt.st["aside"].get(d.key, 0) > time.time() else ""
                print("  %s%s: %s" % (d.key, mark, d.label))
                n += 1
                if n >= 15:
                    break
        for k in rt.st.get("ownOff") or []:
            print("  выключено мной: %s" % k)
        for i in rt.st.get("ownItems") or []:
            print("  мой пункт №%s: %s" % (i.get("n"), i.get("text")))
    elif verb == "next":
        ctx = Ctx(data, bot, ctl.bots_list())
        if ctx.vid is None:
            print("живу не в деревне: распорядка нет")
            return 0
        print("этап %d «%s»" % (ctx.stage(), STAGES.get(ctx.stage())))
        n = 0
        for d in plan(ctx, rt):
            if d is None:
                continue
            aside = rt.st["aside"].get(d.key, 0) > time.time()
            print("  %s%s: %s%s" % (d.key, " (отложено)" if aside else "", d.label, " → " + " ".join(d.argv) if d.argv else ""))
            n += 1
            if n >= 6:
                break
        if not n:
            print("  дел нет")
    else:
        print(rt.line())
        for t, text in rt.st["log"][-6:]:
            print("  %s %s" % (time.strftime("%H:%M", time.localtime(t)), text))
    return 0
