"""Part of macros.py (stage Д4, 28.11): roads, signposts, notes, plans, offers, crushing, bloom and forge, autohammer.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


@skill("roadto", "<место> [width=2] [from=место]", "проложить каменную дорогу отсюда (или from=) до места", "стройка")
def s_road(words, kv):
    p, name = place(words)
    if p is None:
        raise Fail("дорога ведёт к месту: home, store N, plot N, center, x,z")
    a = bot_pos()
    if kv.get("from"):
        a, _ = place([kv["from"]])
    width = int(kv.get("width", 2))
    length = dist(a, p)
    if length > 96:
        import roadwork
        try:
            pid=roadwork.create(ctl.data_path(),me()["id"],[int(a[0]),int(a[-1])],[int(p[0]),int(p[-1])],width,
                               title="Дорога до "+name)
        except ValueError as exc:
            raise Fail(str(exc)) from exc
        print("Дальняя дорога сохранена как заказ %s; осмотр/работа по участкам, статус: дорога %s"%(pid,pid))
        return
    blocks = int(length * width) + 2
    # Blocks in the bag, or stones for them (the road digs its own cells for their soil and makes the blocks).
    have = count_in_bag("stonepath") + count_in_bag("stone-") // 4
    if have < min(blocks, 8):
        raise Fail("на дорогу %d м нужно ~%d блоков дороги (4 камня и почва на блок), есть на %d: камни со склада (restock stone) или stones" % (length, blocks, have))
    way = roads.through(ctl.data_path(), [[int(a[0]), int(a[-1])], [int(p[0]), int(p[-1])]], width)
    if not way or len(way) < 2:
        raise Fail("нет дороги в обход зданий: выбери начало и конец снаружи, у входа")
    o = {"do": "road", "path": way, "width": width}
    return chain([o], "дорога до %s" % name)


@skill("signpost", "", "поставить здесь указатель со стрелками к дому, складам, участкам, центру", "стройка")
def s_signpost(words, kv):
    here = bot_pos()
    if not here:
        raise Fail("меня нет в мире")
    b = board()
    targets = []
    m = b["members"].get(str(me()["id"]), {})
    for mid, mm in b["members"].items():
        if mm.get("home"):
            targets.append((mm["home"], "Дом " + (mm.get("name") or mid)))
    for s in b.get("stores") or []:
        targets.append((s["pos"], "Склад"))
    if b.get("center"):
        targets.append((b["center"], "Центр"))
    dirs = {}
    keys = ["s", "se", "e", "ne", "n", "nw", "w", "sw"]       # by angle from +z toward +x
    for pos, text in targets:
        dx, dz = pos[0] - here[0], pos[-1] - here[-1]
        if math.hypot(dx, dz) < 6:
            continue
        ang = math.atan2(dx, dz)
        k = keys[int(round(ang / (math.pi / 4))) % 8]
        dirs.setdefault(k, text[:12])
    if not dirs:
        raise Fail("некуда показывать: далёких мест на доске нет")
    cell = [int(math.floor(here[0])) + 1, int(math.floor(here[1])), int(math.floor(here[2]))]
    steps = []
    if count_in_bag("signpost") == 0:
        steps.append({"do": "craft", "what": "signpost", "n": 1})
    steps.append({"do": "sign", "x": cell[0], "y": cell[1], "z": cell[2], "what": "signpost", "dirs": dirs})
    return chain(steps, "указатель: " + ", ".join("%s→%s" % kv for kv in dirs.items()))


@skill("label", "<x,y,z> <текст>", "надпись на табличке или сундуке с надписью", "стройка")
def s_label(words, kv):
    if len(words) < 2:
        raise Fail("label x,y,z текст")
    p = words[0] if isinstance(words[0], list) else [int(v) for v in str(words[0]).split(",")]
    return chain([{"do": "sign", "x": p[0], "y": p[1], "z": p[2], "text": " ".join(str(w) for w in words[1:])}], "надпись")


# ---- деревня ----

@skill("note", "<текст>", "записать в дневник, что случилось или что узнал (факт; планы и обещания — todo)", "деревня", free=True)
def s_note(words, kv):
    text = " ".join(str(w) for w in words)
    village.diary_add(ctl.data_path(), me()["id"], text)
    # A plan written as news goes stale and is read later as a task (11.10 «кровлю склада доделаю» after it was built).
    if re.search(r"(?i)\b(сделаю|доделаю|займусь|пойду|схожу|отолью|начну|буду|собираюсь|потом|позже|завтра)\b", text):
        print("записано. Это похоже на план: дела держи в списке — todo add '…', сделал — todo done N")
    else:
        print("записано")


@skill("план", "['дело 1; дело 2; …' | готово N]",
       "мой план на сегодня, своими словами (что хочу сделать и в каком порядке); готово N — пункт сделан; без слов — показать",
       "деревня", free=True)
def s_dayplan(words, kv):
    import dayplan
    try:
        dayplan.run(ctl.data_path(), me()["id"], list(words))
    except ValueError as ex:
        print(ex)


@skill("этапы", "[готово ['что вышло'] | раздать <Имя> '<что делать>' | отказ '<почему>']",
       "длинное поручение старосты по этапам: где оно, этап готов (староста узнает, если просил доклад), роль соседу от имени "
       "старосты, отказ; без слов — показать", "деревня", free=True)
def s_elderplan(words, kv):
    import elderplan
    elderplan.run(ctl.data_path(), me()["id"], ctl.bots_list(), list(words))


@skill("смотритель", "'<что случилось и что уже пробовал>'",
       "позвать смотрителя: застрял, не выходит дело, не понимаешь, что делать (он придёт быстро и поможет)", "деревня")
def s_call_overseer(words, kv):
    text = " ".join(str(w) for w in words).strip()
    if not text:
        print("напиши, что случилось: смотритель 'застрял в яме у склада, unstuck не помог'")
        return
    m = me()
    beat = ctl.read_json(os.path.join(ctl.data_path(), "claudebots", "service.json")) or {}
    if not (beat.get("parts") or {}).get("overseer"):
        # Nobody keeps watch here (a lab: claudebots/lab-only, or the service down): no promise of help that never
        # comes — the call goes out into silence (20.10, the soul lab: Ульяна waited for an overseer the lab had none of;
        # the player: «очень похоже на религию… по факту его нет»).
        village.diary_add(ctl.data_path(), m["id"], "звал смотрителя — никто не отозвался: " + text[:160])
        print("Ты позвал — но никто не отозвался. Тишина. Выкручиваться придётся самому (или с теми, кто рядом).")
        return
    path = os.path.join(ctl.data_path(), "claudebots", "overseer", "help.jsonl")
    rec = {"t": round(time.time(), 1), "bot": m["id"], "name": m.get("name"), "text": text[:600]}
    pos = bot_pos()
    if pos:         # where it stood: the overseer sees whether it has got out by itself since (e342)
        rec["pos"] = [round(float(v), 1) for v in pos]
    jsonio.append_line(path, rec)
    village.diary_add(ctl.data_path(), m["id"], "позвал смотрителя: " + text[:200])
    print("смотритель позван, он посмотрит в ближайшие минуты; пока не повторяй то, что не выходит")


@skill("todo", "[add '<дело>' [for=Имя] | done N ['почему снял']]",
       "мои дела: что я взял на себя (просьба игрока, обещание соседу); сделал или отпало — done N, в дневник ляжет само", "деревня", free=True)
def s_todo(words, kv):
    data, bot = ctl.data_path(), me()["id"]
    if words and words[0] == "add":
        text = " ".join(str(w) for w in words[1:]).strip()
        if not text:
            raise Fail("todo add '<что сделать>' [for=Имя]")
        nid = village.todo_add(data, bot, text, kv.get("for"))
        print("дело №%s записано" % nid)
        try:                                # a checkable goal in it: checked by the facts at «done» (deedcheck.py)
            import deedcheck
            deedcheck.capture(data, bot, text, kv.get("for"), src="todo", todo=nid)
        except Exception:
            pass
        return
    if words and words[0] in ("done", "drop", "rm"):
        if len(words) < 2:
            raise Fail("todo done N ['почему снял, если не сделано']")
        why = " ".join(str(w) for w in words[2:]).strip() or None
        if not why and words[0] == "done":
            # «сделал» checked by the facts first (deedcheck.py, 23.10): the bag and the events say otherwise — not taken
            # off; the same done again within 3 minutes goes (it insists), as its words do (speechcheck).
            try:
                import deedcheck
                it = next((i for i in village.todo_list(data, bot) if str(i["id"]) == str(words[1])), None)
                memo = os.path.join(data, "claudebots", str(bot), "brain", "todo-insist.json")
                last = (ctl.read_json(memo) or {}).get(str(words[1])) or 0
                insist = time.time() - float(last) < 180
                no = deedcheck.todo_done(data, bot, it, insist=insist) if it else None
            except Exception:
                no = None
            if no:
                try:
                    with open(memo, "w", encoding="utf-8") as f:
                        json.dump({str(words[1]): round(time.time(), 1)}, f)
                except OSError:
                    pass
                raise Fail("не снято (проверка дела): " + no + " Если сделано иначе (отдано, положено в другое место) — "
                           "todo done N ещё раз.")
        it = village.todo_done(data, bot, words[1], why)
        if it is None:
            # a want asked of the neighbours, by its thing (todo shows «todo done crate» by each)
            w = next((w for w in village.my_wants(data, bot) if str(w.get("item")) == str(words[1])), None)
            if w is not None:
                village.drop_want(data, w.get("for"), w["item"])
                print("просьба снята: %s ×%s%s" % (w["item"], w.get("n"), (" — " + why) if why else ""))
                return
            raise Fail("нет дела №%s (todo — список; просьбу соседям снимает todo done <вещь>)" % words[1])
        print(("снято: %s" % it["text"]) if why else ("сделано: %s" % it["text"]))
        return
    lines = village.my_errands(data, bot)
    print("\n".join(lines) if lines else "дел нет")


@skill("plan", "", "что делать сейчас: распорядок роли на этот час, нужды, нехватка запасов", "деревня", free=True)
def s_plan(words, kv):
    s = state()
    hour = None
    m = re.search(r"(\d{1,2}):(\d{2})", s.get("date") or "")
    if m:
        hour = int(m.group(1))
    b = board()
    mm = b["members"].get(str(me()["id"]), {})
    part = "день"
    if hour is not None:
        part = "ночь" if hour >= 22 or hour < 5 else "утро" if hour < 11 else "день" if hour < 18 else "вечер"
    print("сейчас %s (%s)" % (part, s.get("date", "?")))
    if village.calling(mm):
        print("кем себя считаешь: %s — это твои слова; браться можно за любое дело" % village.calling(mm))
    print("ролей нет — чем заняться, решаешь сам; долгая работа по одной из цепочек — занятие работа <линия>")
    needs = [n for n in b["needs"] if not n.get("done")][-3:]
    if needs:
        print("нужды: " + "; ".join(n["what"] for n in needs))
    if b.get("targets"):
        print("цели запасов: " + ", ".join("%s %s" % (k, t["n"]) for k, t in b["targets"].items()) + " (сверить: supplies)")
    if part == "ночь" and not _no_rest():           # (rest off: the night is for work as the day — no going home)
        print("совет: gohome")


# ---- торговля ----

@skill("offer", "<игрок> <цена> <умение> [его аргументы]", "предложить сделку: работа-умение за плату (сначала оплата)", "торговля")
def s_offer(words, kv):
    """Например: offer <ник> bread:2:хлеба woodcut n=5 — нарублю 5 деревьев за 2 хлеба. Цена: что:сколько:название,…
    или даром. Мод сам возьмёт плату, сделает работу и скажет «Готово»."""
    if len(words) < 3:
        raise Fail("offer <игрок> <цена> <умение> [аргументы]")
    player, price, sk = str(words[0]), str(words[1]), str(words[2])
    f = names().get(sk)
    if not f:
        raise Fail("нет умения %s" % sk)
    order = f[4](words[3:], {k: v for k, v in kv.items() if k != "text"})
    if not isinstance(order, dict):
        raise Fail("это умение нельзя продать работой")
    task = dict(order)
    task.pop("queue", None)
    text = kv.get("text") or (f[2] if len(f[2]) < 60 else sk)
    oid = ctl.send({"do": "deal", "player": player, "price": price, "task": task, "text": text})
    st, msg = None, ""
    path = ctl.bot_path("events")
    deadline = time.time() + 15
    _, offset = ctl.read_events(path)
    offset = max(0, offset - 20000)
    while time.time() < deadline and st is None:
        events, offset = ctl.read_events(path, offset)
        for e in events:
            if e.get("id") == oid and e.get("state") in ("ok", "failed"):
                st, msg = e.get("state"), e.get("msg", "")
        time.sleep(0.25)
    ctl.mark_seen(oid)
    print(("предложено: " if st == "ok" else "не вышло: ") + msg)


def _xyz(v):
    """x,y,z (or a list) as [x, y, z] of ints, else None."""
    if isinstance(v, list) and len(v) >= 3:
        return [int(float(a)) for a in v[:3]]
    parts = [p for p in re.split(r"[ ,]+", str(v or "").strip()) if p]
    try:
        return [int(float(a)) for a in parts[:3]] if len(parts) >= 3 else None
    except ValueError:
        return None


# 25.10 e485 Михаил: 700 кусков гематита из ящика — по партии за ход агента (take 26 → craft 130 → store, снова take…),
# 18 ходов за окно. Одной работой — crushwork.py.
@skill("дробить", "[what=nugget-…] [from=x,y,z] [to=x,y,z]",
       "всю руду ящика — в самородки одной работой (партиями, пока есть руда и место)", "склад")
def s_crush(words, kv):
    """Руда — в ящике (по переписи складов): from=x,y,z — этот ящик, иначе ближний ящик своего места с рудой этого
    металла (what=nugget-… или кусок ore-…; без what — металл руды ближнего ящика). Самородки — в to=x,y,z, иначе туда,
    где такие самородки уже лежат, иначе в тот же ящик. Партия — столько кусков, сколько сумка вместит вместе с их
    самородками (самородков с куска — по игре). Нужен молот в сумке. Одна команда — до 40 шагов цепочки; руды больше —
    итог скажет «ещё ~N — снова `дробить`»."""
    import crushwork
    import stocks
    data = ctl.data_path()
    here = bot_pos()
    at = _xyz(kv.get("from") or kv.get("at"))
    to = _xyz(kv.get("to"))
    want = str(kv.get("what") or (words[0] if words else "") or "").lstrip("=").split(":")[-1]
    nugget = None
    if want:
        nugget = want if want.startswith("nugget-") else crushwork.nugget_of(want)
        if not nugget:
            raise Fail("what=nugget-<руда> (nugget-hematite, nugget-nativecopper…) или кусок ore-<сорт>-<руда>-<порода>")
    have = {}
    for code, n in bag_items():
        c = str(code or "").split(":")[-1]
        have[c] = have.get(c, 0) + int(n or 1)
    if not any(crushwork.HAMMER.match(c) for c in have):
        raise Fail("руду дробят молотом, а молота в сумке нет: возьми (restock hammer) или сделай")
    rows = stocks.holdings(data)
    area = None if at else stocks.area_key(data, me()["id"])
    nugget, src = crushwork.sources_of([r for r in rows if r.get("kind") != "store" or not_others(r)], nugget, at, here, area)
    if at and not src:
        # The census has not seen that store yet (or is old): its contents asked of the body now.
        st, msg = ask({"do": "stock", "x": at[0], "y": at[1], "z": at[2], "r": 0, "vr": 0}, 15)
        seen = [dict(kind="store", pos=at, code=m.group(1), n=int(m.group(2)))
                for m in re.finditer(r"(?<![a-z\-])((?:crystalized)?ore-[a-z_\-]+) x(\d+)", msg or "")]
        nugget, src = crushwork.sources_of(seen, nugget, at)
    bag_ore = sum(n for c, n in have.items() if nugget and crushwork.nugget_of(c) == nugget)
    if not src and not bag_ore:
        if at:
            raise Fail("в ящике %s руды%s нет" % (",".join(map(str, at)), " в " + nugget if nugget else ""))
        raise Fail("руды%s тело в хранилищах твоего места не нашло. %s" % (
            " в " + nugget if nugget else "", described("ore-", here, 4)))
    if src and here and dist(src[0]["pos"], here) > FAR_STORE:
        raise Fail("ящик с рудой далеко (%d м): сначала вернись к нему" % dist(src[0]["pos"], here))
    to = to or crushwork.nugget_store(rows, nugget, here, area) or (src[0]["pos"] if src else None)
    if not to:
        raise Fail("куда сдавать самородки? to=x,y,z")
    steps, info = crushwork.plan(src, bag_room(), nugget, to, bag_ore)
    if not steps:
        raise Fail("в сумке нет места даже на одну партию с самородками: освободи места (storeall) и повтори")
    return chain(steps, crushwork.label(nugget, info))


@skill("bloom", "[все | build [N] | status | take | forge [n=] [forge=x,y,z] [anvil=x,y,z]] [pos=x,y,z] [n=120] [what=nugget-hematite]",
       "сыродутные печи: поставить, заложить и разжечь, состояние, забрать крицы; bloom forge — отковать крицы в слитки руками у горна с мехами", "инструменты")
def s_bloom(words, kv):
    """Печи пачкой:
      bloom build 3        поставить 3 новые печи в ряд рядом с теми, что стоят (нет ни одной — у места «печи» или «кузня»)
      bloom все [n=120]    заложить и разжечь все готовые печи в 12 м — полной загрузкой (120 самородков), пока хватает руды
      bloom status         все печи рядом: горит, готово (крица), пустая, заложена, но не горит — смотри здесь, не по памяти
      bloom take           забрать крицы из всех готовых (печь разбирается, кирпичи — в сумку)
      bloom forge [n=3]    крицы в слитки железа РУКАМИ, без автомолота, как игрок: кузня деревни по переписи (горн с мехами,
                           наковальня бронзовая или лучше в 8 м; forge=/anvil= — эти), клещи, молоток и уголь — из сумки или со
                           складов, крицы — из сумки или хранилищ у наковальни; греет крицу мехами, клещами на наковальню, бьёт
                           молотком, остывшую греет снова; одна крица — один слиток, ~70 ударов и 2–3 нагрева; слитки — на склад.
                           Не отказывай «не умею»: это умеет любой житель. Итог — по событию дела («forged k of n … ingot-iron»).
    Место не выбирай сам: build без pos= ставит печь в ряд к стоящим, на твёрдом, не в проходе у калитки или двери.
    Одна печь: bloom pos=x,y,z n=20 (или 40…120) — соберёт печь там, если её нет, и разожжёт.
    Нужны 12 обожжённых огнеупорных кирпичей (burnedbrick-fire) на печь либо готовые основание и труба, железные
    самородки, по 1 древесному углю на 20 самородков и огниво/горящий факел. Материалы — из сумки и хранилищ в 16 м.
    n — вся загрузка печи, не добавка. Плавка — 10 игровых часов, идёт сама. Пока горит, разбор запрещён: руда пропадёт.
    Не обещай слиток: крицу ещё надо отбить (autohammer или smith).
    """
    import places
    w = [str(x).lower() for x in words]
    if kv.get("action") == "forge" or (w and w[0].startswith(FORGE_WORDS)):
        return bloom_forge([x for x in words[1:]] if w and not str(w[0]).isdigit() else words, kv)
    many = any(x in ("все", "всё", "all", "разом") for x in w) or bool(kv.get("all"))
    action = kv.get("action") or next((x for x in w if x in ("start", "status", "take", "build")), None) \
        or ("status" if any(x.startswith(("состоя", "статус")) for x in w) else
            "take" if any(x.startswith(("забра", "взять", "крицы")) for x in w) else
            "build" if any(x.startswith(("постав", "постро", "нов")) for x in w) else "start")
    if action not in ("start", "status", "take", "build"):
        raise Fail("bloom все | build [N] | status | take, или bloom pos=x,y,z n=…")
    pos = kv.get("pos") if isinstance(kv.get("pos"), list) and len(kv["pos"]) == 3 else None
    if action in ("status", "take"):
        # e281: the player asked «есть ещё непереработанная крица?»; Михаил looked only at the bloomeries of his memory
        # (gone: a finished one is taken apart for its bloom), answered «не вижу» — and the 18 blooms he had stored
        # himself at 20:15 lay in the chest. The blooms already out of the bloomeries are said with the status.
        try:
            import stocks
            print("Крицы вне печей, что ты знаешь: " + described("ironbloom", bot_pos(), 4)
                  + ". Нет печи у места — значит её разобрали (готовую разбирают, чтобы взять крицу); старые координаты из памяти не ищи.")
        except Exception:       # noqa: BLE001
            pass
    order = {k: v for k, v in kv.items() if k not in ("action", "all")}
    order.update(do="bloomery", action=action)
    if action == "build":
        nums = [int(x) for x in w if x.isdigit()]
        order["count"] = int(kv.get("count") or (nums[0] if nums else 1))
        if pos is None:
            # Beside those standing; with none — at the place shown for them (the player 14:32: «ставить печи здесь,
            # расширяя вправо» — Михаил's place «печи»), else at the smithy.
            me = ctl.bot_entry()["id"]
            near = places.find(ctl.data_path(), me, "печи") or places.find(ctl.data_path(), me, "кузня")
            if near:
                order["near"] = list(near)[:3]
        return order
    if pos is None or many:
        if pos is None:
            near = places.find(ctl.data_path(), ctl.bot_entry()["id"], "печи")
            if near:
                order["near"] = list(near)[:3]
        order["all"] = True
        return order
    if action == "start":
        build = {k: v for k, v in order.items() if k in ("pos", "side", "for")}
        order = chain([dict(build, do="bloomery", action="build"), order], "сыродутная плавка", kv.get("queue", False))
    return order


SOFT_ANVIL = re.compile(r"^anvil-(copper|gold|silver|lead|tin|zinc|bismuth|stone)")   # tier 1 and less: no iron on it
FORGE_WORDS = ("forge", "ков", "отков", "перек", "руками", "слит")
BLOOM_COAL = 3              # charcoal a bloom by hand takes at most (two or three heats at the bellows), +2 to light
BLOOM_MAX = 8               # blooms in one go (a bronze hammer lasts some 70 blows a bloom)
HAMMER_RX = r"^hammer-(copper|tinbronze|bismuthbronze|blackbronze|gold|silver|iron|meteoriciron|steel)$"


def _pos3(v):
    if isinstance(v, list) and len(v) >= 3:
        return [int(v[0]), int(v[1]), int(v[2])]
    return None


def bloom_smithy(forge=None, anvil=None):
    """(forge, anvil, why) — the village's smithy for blooms by hand, by the census's objects: a forge with bellows beside it
    (without them a bloom comes out at 750 °C and cools after a blow or two: docs/game-facts.md «Тайминги ковки») and an
    anvil of bronze or better (ItemIronBloom.GetRequiredAnvilTier: 2) within 8 m of it; forge=/anvil= named: those."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
    except Exception:       # noqa: BLE001
        a = {}
    objs = [(str(o.get("block") or ""), _pos3(o.get("pos"))) for o in a.get("objects") or []]
    forges = [p for b, p in objs if p and b.startswith("forge")]
    bellows = [p for b, p in objs if p and b.startswith("bellows")]
    anvils = [(p, b) for b, p in objs if p and b.startswith("anvil-")]
    here = bot_pos()
    if forge:
        forges = [forge]
    if not forges:
        return None, None, "у твоего места нет горна (поставь горн или назови forge=x,y,z)"

    def blown(f):
        return any(b[1] == f[1] and abs(b[0] - f[0]) + abs(b[2] - f[2]) == 1 for b in bellows)

    def hard(p, b):
        return not SOFT_ANVIL.match(b)

    ranked = []
    for f in forges:
        cands = [(p, b) for p, b in anvils if dist(p, f) <= 8] if not anvil else [(anvil, "anvil")]
        good = [(p, b) for p, b in cands if hard(p, b)]
        if not good:
            continue
        p = min(good, key=lambda x: dist(x[0], f))[0]
        ranked.append(((0 if blown(f) else 1, dist(f, here) if here else 0), f, p))
    if not ranked:
        soft = [b for p, b in anvils if SOFT_ANVIL.match(b)]
        return None, None, ("у горна только мягкая наковальня (%s): железо куют на бронзовой или лучше" % soft[0] if soft
                            else "у горна в 8 м нет наковальни (бронзовой или лучше)")
    ranked.sort()
    if ranked[0][0][0]:
        return ranked[0][1], ranked[0][2], "у этого горна нет мехов: крица без них выходит еле ковкой (750 °C)"
    return ranked[0][1], ranked[0][2], None


def _kit_steps(rx, code_word, n, required, fail):
    """The take of n of rx from the village's stores (restock's way); [] when carried already or (not required) none."""
    if count_rx(rx) >= n:
        return []
    try:
        import stocks
        here = bot_pos()
        best = None
        for h in stocks.holdings(ctl.data_path()):
            c = str(h.get("code") or "").split(":")[-1]
            if h.get("kind") != "store" or not re.match(rx, c) or int(h.get("n") or 0) < 1:
                continue
            d = dist(h.get("pos") or here, here) if here and h.get("pos") else 0
            if best is None or d < best[0]:
                best = (d, c)
        code = best[1] if best else None
    except Exception:       # noqa: BLE001
        code = None
    if not code:
        if required:
            raise Fail(fail)
        return []
    try:
        o = s_restock(["=" + code], {"n": n - count_rx(rx)})
    except Fail as why:
        if required:
            raise Fail("%s: %s" % (code_word, why))
        return []
    return list(o.get("steps") or [])


def count_rx(rx):
    return sum(k for c, k in bag_items() if c and re.match(rx, c))


BLOOM_LABEL = "крицы в слитки руками"


def bloom_forging_now():
    """The order id of a bloom forging running now — a `bloom forge` (its seq's progress names the label) or a plain
    `smith` of blooms (its «smith work: ironbloom» line) — or None; another smith (a plate, an axe head) is none."""
    task = str((state().get("bot") or {}).get("task") or "")
    m = re.match(r"(?:seq|smith) (\S+):", task)
    if not m:
        return None
    path = ctl.bot_path("events")
    try:
        start = max(0, os.path.getsize(path) - 400000)
    except OSError:
        return None
    evs, _ = ctl.read_events(path, start)
    marks = (BLOOM_LABEL, "smith work: ironbloom")
    return m.group(1) if any(e.get("id") == m.group(1) and any(k in str(e.get("msg") or "") for k in marks) for e in evs) else None


def bloom_begun(anvil, forge):
    """Blooms begun at this smithy by the census: on its anvil (half worked, cooled) or in its forge — smith resumes them
    first (17.11 «Проба»: Ярополк's 5th bloom left on the anvil when he ran from a bowtorn)."""
    try:
        import stocks
        a = stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])) or {}
    except Exception:       # noqa: BLE001
        return 0
    n = 0
    for o in a.get("objects") or []:
        if _pos3(o.get("pos")) in (anvil, forge):
            n += sum(int(c.get("n") or 0) for c in o.get("contents") or [] if str(c.get("code") or "").split(":")[-1] == "ironbloom")
    return n


def bloom_forge(words, kv):
    """bloom forge [n=] [forge=x,y,z] [anvil=x,y,z]: крицы в слитки руками у горна с мехами, без автомолота."""
    # 17.11 «Проба»: Ярополк's agent ran `bloom forge n=5` again in its next turn, a minute after the first, and the new
    # order replaced the forging with the hot bloom just out of the forge in his hand.
    running = bloom_forging_now()
    if running and not kv.get("replace"):
        raise Fail("уже куёшь крицы (дело %s идёт: горн, наковальня, молоток); не начинай заново — итог придёт событием дела, "
                   "ход — `статус`. Отменить — stop" % running)
    nums = [int(x) for x in words if str(x).isdigit()]
    forge, anvil, why = bloom_smithy(_pos3(kv.get("forge")), _pos3(kv.get("anvil")))
    if not forge:
        raise Fail(why)
    carried = count_rx(r"^ironbloom$")
    try:
        import stocks
        stored = sum(int(h.get("n") or 0) for h in stocks.holdings(ctl.data_path())
                     if h.get("kind") == "store" and str(h.get("code") or "").split(":")[-1] == "ironbloom"
                     and h.get("pos") and dist(h["pos"], anvil) <= 16)
    except Exception:       # noqa: BLE001
        stored = 0
    begun = bloom_begun(anvil, forge)
    n = int(kv.get("n") or (nums[0] if nums else max(1, min(BLOOM_MAX, (carried + begun) or 3))))
    n = max(1, min(64, n))
    if carried + stored + begun < 1:
        try:
            import stocks
            where = described("ironbloom", anvil, 3)
        except Exception:   # noqa: BLE001
            where = ""
        raise Fail("крицы нет ни в сумке, ни в хранилищах у наковальни %s. %s" % (",".join(map(str, anvil)), where))
    steps = []
    steps += _kit_steps(r"^tongs", "клещи", 1, True, "нужны клещи: в сумке и на складах нет (хочу клещи)")
    steps += _kit_steps(HAMMER_RX, "молоток", 1, True, "нужен молоток (бронзовый или лучше): в сумке и на складах нет")
    # The coal of one go at most (BLOOM_MAX blooms: the smith takes more from chests by the forge, HeatAtForge)
    coal = BLOOM_COAL * min(n, BLOOM_MAX) + 2
    steps += _kit_steps(r"^charcoal$", "уголь", coal, count_rx(r"^charcoal$") < 3,
                        "нужен древесный уголь для горна: в сумке и на складах нет (хочу уголь)")
    if not count_rx(r"^(firestarter|torch-basic-lit)"):
        steps += _kit_steps(r"^firestarter", "огниво", 1, False, "")
    if carried + begun < n and not stored:
        steps += _kit_steps(r"^ironbloom$", "крица", n - begun, False, "")
    # Places the bag needs: a new kind taken (its stacks), and the ingots if none is carried yet.
    takes = {}
    for s in steps:
        if isinstance(s, dict) and s.get("do") == "take":
            code = str(s.get("what") or "").lstrip("=")
            takes[code] = max(takes.get(code, 0), int(s.get("n") or 1))
    slots = sum(-(-k // 64) for code, k in takes.items() if not count_rx("^" + re.escape(code) + "$"))
    slots += 0 if count_rx(r"^ingot-iron$") else 1
    if bag_room() < slots:
        raise Fail("в сумке мало места: нужно %d (инструмент, уголь, крицы, слитки), свободно %d — освободи (storeall) и повтори"
                   % (slots, bag_room()))
    steps += hops_to(anvil, near=2)
    steps.append({"do": "smith", "what": "ironbloom", "n": n, "anvil": anvil, "forge": forge})
    # Only the ingots of this forging to the store: the ones carried before stay in the bag (keep=).
    had = count_rx(r"^ingot-iron$")
    alt = store_with_room("ingot-iron", anvil, holding=True) or store_with_room("ingot-iron", anvil)
    put = by_census(alt, "=ingot-iron", 9999) if alt else [{"do": "store", "what": "=ingot-iron", "n": 9999, "optional": True}]
    for s in put:
        if s.get("do") == "store" and had:
            s["keep"] = had
    steps += put
    if why:
        print("внимание: " + why)
    print("кузня: горн %s, наковальня %s; криц %d (в сумке %d, остальные — из хранилищ у наковальни%s); слитки — на склад %s"
          % (",".join(map(str, forge)), ",".join(map(str, anvil)), n, carried,
             ", начатых на наковальне и в горне %d — их первыми" % begun if begun else "",
             ",".join(map(str, alt)) if alt else "рядом"))
    return chain(steps, BLOOM_LABEL + " ×%d" % n)


@skill("autohammer", "pos=x,y,z [forge=x,y,z] [n=все крицы из сумки] [hand=x,y,z|false] [action=work|build|install|anvil|status|clutch|drive]",
       "собрать автомолот или отбить крицы механическим приводом (без n — все из сумки; пока молот бьёт, житель с молотком бьёт ту же крицу руками рядом)", "инструменты")
def s_autohammer(words, kv):
    """pos — основание автомолота (для action=clutch — рычаг муфты).
    build side=west anvil=anvil-tinbronze hammer=helvehammer-tinbronze ставит основу,
    anvil from=x,y,z переносит указанную пустую наковальню под существующий молот;
    занятую заготовкой не трогает, повтор после переноса не разбирает её снова.
    кулачок через 1 блок и наковальню через 3 блока по side, затем устанавливает молот
    с рукоятью. Материалы — готовые детали в сумке/сундуках, наковальня бронзовая или лучше.
    Ось кулачка перпендикулярна молоту: west/east -> ns, north/south -> we; под кулачком
    или над ним нужна опора. Требуется готовый привод от ветряка. Сначала find/inspect
    и план места, не копируй координаты чужой мельницы. Над рычагом молота нужен просвет.
    clutch engaged=true включает доступную муфту. drive pos=блок показывает его сеть
    и скорость. После загрузки мира при вращающемся роторе и network=0 у включённой
    передачи один раз выключи и включи муфту, затем проверь status снова.
    status проверяет молот, кулачок,
    помехи, вращение и заготовку. Без вращения работа откажет, попроси наладить привод.
    work n=1..64: указанное число ironbloom, клещи, горн (forge=), уголь и огниво. Бот нагревает крицу,
    кладёт на наковальню; остывшую подогреет с сохранением формы. Пока молот бьёт, бот
    молотком (из сумки или со склада рядом) бьёт ту же крицу руками (быстрее, особенно в слабый
    ветер) и к сроку уходит к мехам за следующей; нет молотка — молот бьёт один. Бьёт ли руками — по
    событиям дела («hammered the bloom under the helve by hand», «no blows by hand»).
    hand=x,y,z — вторую крицу ковать на той наковальне; hand=false — только молот.
    Чужую заготовку не снимает. При остановке привода крица остаётся на наковальне:
    исправь причину и повтори work. Слиток подтверждён только итогом с ingot-iron.
    После частичного результата n — только оставшееся число, уже собранные слитки учти по сумке.
    """
    action = kv.get("action", words[0] if words else "work")
    if action not in ("work", "build", "install", "anvil", "status", "clutch", "drive"):
        raise Fail("action=work|build|install|anvil|status|clutch|drive")
    if not isinstance(kv.get("pos"), list) or len(kv["pos"]) != 3:
        raise Fail("нужна проверенная точка основания: pos=x,y,z")
    return dict(kv, do="helve", action=action)
