"""The command line of ctl.py (the verbs of `bot.py` and `ctl.py`): a command's words into an order, the village board's
commands, the question's scope. It sits above the foundation: ctl.py (orders, state, events) knows nothing of the
handles, the skills and the routine that the verbs reach; ctl.main is this module's main (ctl.__getattr__).

Usage and the verbs — in ctl.py's module doc (`ctl.py --help`)."""
import contextlib
import json
import math
import os
import re
import sys
import time

import ctl
import items
import jsonio


def _form_clay(order):
    """The clay of a form by the material table (materials.py, 15.11: no fire clay for bowls, molds, crucibles
    while red or blue can be had): the bag's red/blue chosen, fire clay swapped or refused; a swap or a last resort said."""
    import materials
    try:
        import macros
        st = ctl.read_json(ctl.bot_path("state"))
        items = macros.bag_items(st)
        pos = ((st or {}).get("bot") or {}).get("pos")
        bid = ctl.bot_entry()["id"]
        try:
            import stocks
            area = stocks.area_key(ctl.data_path(), bid)
        except Exception:      # noqa: BLE001
            area = None
    except Exception:      # noqa: BLE001 — the bag unread: the order as it is (the mod still keeps fire clay back)
        return
    try:
        note = materials.form_order(order, items, data=ctl.data_path(), near=pos, area=area)
    except materials.Kept as why:
        raise ctl.Refused(str(why))
    if note:
        print(note)
        materials.note_last_resort(ctl.data_path(), bid, note)


def project_cmd(village, data, args):
    """village project …: the place's projects (buildings it wants); the carpenter's routine takes them by prio."""
    entry = ctl.bot_entry()
    b = village.load(data)
    vid = village.place_of(b, entry["id"])
    kv = {k: v for k, v in (a.split("=", 1) for a in args if "=" in a)}
    words = [a for a in args if "=" not in a]
    if words[:1] == ["add"] and len(words) > 2:
        near = ctl.convert(kv["near"]) if kv.get("near") else None
        size = ctl.convert(kv["size"]) if kv.get("size") else None
        if (near is not None and not isinstance(near, list)) or (size is not None and not isinstance(size, list)):
            print(ctl.PROJECT_USE)
            return 1
        fill = [f for f in kv.get("fill", "").split(",") if f] or None
        prio = int(kv["prio"]) if kv.get("prio", "").isdigit() else 3
        by = kv.get("for") or entry["id"]
        at = ctl.convert(kv["at"]) if kv.get("at") else None
        pid = village.project_add(data, vid, by, words[1], " ".join(words[2:]).strip(), kv.get("why", ""), prio, near,
                                  kv.get("ring"), size, fill, who=entry.get("name"), material=kv.get("material"),
                                  at=at if isinstance(at, list) and len(at) == 3 else None, side=kv.get("side"),
                                  depth=int(kv["depth"]) if kv.get("depth", "").isdigit() else None,
                                  plan=kv.get("plan"), planBot=int(kv["planBot"]) if kv.get("planBot", "").isdigit() else None)
        print("project %s on the board: %s; the carpenter's routine takes it by prio" % (pid, " ".join(words[2:])))
        return 0
    if words[:1] in (["done"], ["drop"]) and len(words) > 1 and words[1].isdigit():
        err = village.project_set(data, int(words[1]), entry.get("name"), state="done" if words[0] == "done" else "dropped",
                                  note=" ".join(words[2:]).strip() or None)
        print("failed: " + err if err else "ok")
        return 1 if err else 0
    if words[:1] == ["set"] and len(words) > 1 and words[1].isdigit():
        # Its place, size, material, wording: a project already drafted at another place is drawn anew there (redo).
        ch = {}
        if "whenWaiting" in kv:
            if kv["whenWaiting"].lower() not in ("true", "false"):
                print("failed: whenWaiting must be true or false")
                return 1
            ch["whenWaiting"] = kv["whenWaiting"].lower() == "true"
        if "prio" in kv:
            if not kv["prio"].isdigit():
                print("failed: prio must be an integer from 1 to 5")
                return 1
            ch["prio"] = max(1, min(5, int(kv["prio"])))
        for k in ("near", "size"):
            if kv.get(k):
                v = ctl.convert(kv[k])
                if not isinstance(v, list) or len(v) < 2:
                    print(ctl.PROJECT_USE)
                    return 1
                ch[k] = [int(v[0]), int(v[-1])]
        for k in ("material", "title", "why", "ring", "roof", "plan"):
            if kv.get(k):
                ch[k] = kv[k]
        if kv.get("fill"):
            ch["fill"] = [f for f in kv["fill"].split(",") if f]
        if kv.get("doorside"):
            # the side of the way in (a woodshed's, a shelter's: its open side) — the architect's condition when it redraws
            side = {"north": "n", "south": "s", "east": "e", "west": "w"}.get(kv["doorside"], kv["doorside"])
            if side not in ("n", "s", "e", "w"):
                print("failed: doorside is n, s, e or w")
                return 1
            ch["doorside"] = side
        b = village.load(data)
        p = next((p for _, pl in village._places(b) for p in pl.get("projects") or [] if p["id"] == int(words[1])), None)
        if p is None:
            print("failed: no project %s" % words[1])
            return 1
        if kv.get("workplan"):
            import sitework
            from types import SimpleNamespace
            builder = int(p.get("builder") or entry["id"])
            try:
                sitework.load(SimpleNamespace(data=data, id=builder), kv["workplan"])
            except (ValueError, OSError) as ex:
                print("failed: " + str(ex))
                return 1
            ch.update(workplan=kv["workplan"], builder=builder, state="build", redo=False)
        elif p.get("state") in ("design", "gather", "build", "done") and any(k in ch for k in ("near", "size", "material", "roof", "doorside")):
            ch["redo"] = True               # (one standing already: taken down and put up anew there)
            if p.get("state") == "done":
                ch["state"] = "design"
        err = village.project_set(data, int(words[1]), entry.get("name"), **ch)
        print("failed: " + err if err else "ok" + (": the carpenter draws it anew (what stands of it comes down first)" if ch.get("redo") else ""))
        return 1 if err else 0
    if words[:1] in (["move"], ["takedown"]) and len(words) > 1 and words[1].isdigit():
        # A building of the village moved (taken down, drawn anew at near=) or taken down whole (takedown.py, 19.11 «Проба»
        # заказ 367). As the bot: its own or by its elder's word (от=<староста>); CLAUDEBOT_ADMIN=1 — the admin's order.
        import takedown
        residents = [int(k) for k, m in (b.get("members") or {}).items() if str(k).isdigit() and m.get("village") == vid]
        try:
            target = takedown.resolve(data, vid, [words[1]], residents)
            move = None
            if words[0] == "move":
                near = ctl.convert(kv["near"]) if kv.get("near") else None
                if not isinstance(near, list) or len(near) < 2:
                    print("failed: project move N near=x,z [doorside=n|s|e|w]")
                    return 1
                side = {"north": "n", "south": "s", "east": "e", "west": "w"}.get(kv.get("doorside"), kv.get("doorside"))
                move = {"near": [int(near[0]), int(near[-1])], "doorside": side if side in ("n", "s", "e", "w") else None}
                if not target.get("plan"):
                    ch = {"near": move["near"]}
                    if move["doorside"]:
                        ch["doorside"] = move["doorside"]
                    err = village.project_set(data, int(words[1]), entry.get("name"), **ch)
                    print("failed: " + err if err else "ok: not begun — its place is %d,%d now" % tuple(move["near"]))
                    return 1 if err else 0
            _job, text = takedown.order(data, vid, entry["id"], entry.get("name"), target,
                                        " ".join(words[2:]).strip() or kv.get("why") or ("перенос" if move else "снос"),
                                        elder=kv.get("от") or kv.get("elder"), move=move,
                                        admin=os.environ.get("CLAUDEBOT_ADMIN") == "1")
        except ValueError as ex:
            print("failed: " + str(ex))
            return 1
        print("ok: " + text)
        return 0
    if words[:1] == ["redo"] and len(words) > 1 and words[1].isdigit():
        # Drawn again elsewhere: what of it stands is taken down first (the carpenter's routine).
        err = village.project_set(data, int(words[1]), entry.get("name"), redo=True, note=" ".join(words[2:]).strip() or None)
        print("failed: " + err if err else "ok: the carpenter takes down what stands of it and draws it anew")
        return 1 if err else 0
    if words[:1] == ["prio"] and len(words) > 2 and words[1].isdigit() and words[2].isdigit():
        err = village.project_set(data, int(words[1]), entry.get("name"), prio=max(1, min(5, int(words[2]))))
        print("failed: " + err if err else "ok")
        return 1 if err else 0
    if words[:1] in ([], ["list"]):
        place = village.view(b, entry["id"])
        ps = village.projects(place, None if words[1:2] == ["all"] else ("idea", "design", "gather", "build"))
        print("\n".join(village.project_line(p) for p in ps) if ps else "заказов построек нет")
        return 0
    print(ctl.PROJECT_USE)
    return 1


def village_cmd(verb, args):
    """The village board and the bot's diary (village.py): files in the data folder, the mod is not asked."""
    import village
    data = ctl.data_path()
    if verb == "village":
        if args[:1] == ["style"]:           # the village's building style (village.py set_style; house.py reads it)
            fields = {}
            for a in args[1:]:
                if "=" in a:
                    k, v = a.split("=", 1)
                    fields[k.strip()] = v
            entry = ctl.bot_entry()
            if not fields:
                b = village.load(data)
                print(village.style_line(b, village.place_of(b, entry["id"])))
                return 0
            if os.environ.get("CLAUDEBOT_ADMIN") != "1":
                # 22.11.2026: стиль пересматривает архитектор — a resident reads the style, the admin's hand may still
                # set it (CLAUDEBOT_ADMIN=1); the words are the same the `стиль` command gives.
                import handles_style
                print("failed: " + handles_style.REFUSAL)
                return 1
            err = village.set_style(data, entry["id"], entry.get("name"), fields)
            b = village.load(data)
            print("failed: " + err if err else "ok: " + village.style_line(b, village.place_of(b, entry["id"])))
            return 1 if err else 0
        if args[:1] == ["store"]:           # the village's stores: village store add x,y,z <what> | village store rm <n>
            entry = ctl.bot_entry()
            if args[1:2] == ["add"] and len(args) > 2:
                pos = ctl.convert(args[2])
                if not isinstance(pos, list) or len(pos) != 3:
                    print("village store add x,y,z <what is kept there>")
                    return 1
                # Not a chest of some ruin under the ground, nor one far off (11.11 Проба: Лука wrote a chest of the
                # underground ruins down as «сундук деревни»; the routine cooked by it and all the residents crowded down
                # there). The routine's own stores (mines, cellars) go on the board by its code, not by this word.
                b0 = village.load(data)
                v0 = village.village_of(b0, village.place_of(b0, entry["id"]))
                if v0:
                    c0, sp0 = v0["center"], v0.get("spot")
                    far = math.dist([pos[0], pos[2]], c0)
                    if far > 64:
                        print("failed: это в %d м от середины деревни — склад деревни ставят у неё (до 64 м)" % far)
                        return 1
                    if sp0 and pos[1] < sp0[1] - 6:
                        print("failed: сундук на %d блоков ниже середины деревни — это не склад деревни (руины, пещера). "
                              "Склад ставят у середины, на поверхности; припасы под землёй — в погреб" % (sp0[1] - pos[1]))
                        return 1
                print("store %s on the board" % village.add_store(data, entry["id"], entry.get("name"), pos, " ".join(args[3:]).strip()))
                return 0
            if args[1:2] == ["rm"] and len(args) > 2 and args[2].isdigit():
                err = village.remove_store(data, entry["id"], entry.get("name"), int(args[2]))
                print("failed: " + err if err else "ok")
                return 1 if err else 0
            print("village store add x,y,z <what> | village store rm <n>")
            return 1
        if args[:1] == ["wood"]:            # the village's wood, chosen by its builder (11.11): village wood <порода>
            entry = ctl.bot_entry()
            b0 = village.load(data)
            vid0 = village.place_of(b0, entry["id"])
            if vid0 is None:
                print("failed: живу не в деревне — породу выбирают для деревни")
                return 1
            if len(args) < 2:
                import handles_forest
                v0 = village.village_of(b0, vid0) or {}
                seen = (v0.get("woodSeen") or {}).get("counts") or {}
                print("порода деревни: %s; вокруг растёт: %s. Выбрать: village wood <порода> (код породы или по-русски)"
                      % (handles_forest.wood_ru(v0["wood"]) if v0.get("wood") else "не выбрана",
                         ", ".join("%s (%s) %d" % (handles_forest.wood_ru(w), w, n)
                                   for w, n in sorted(seen.items(), key=lambda kv: -kv[1])) or "не смотрели"))
                return 0
            wood, err = village.set_wood(data, vid0, " ".join(args[1:]), by=entry.get("name") or str(entry["id"]))
            import handles_forest
            print("failed: " + err if err else "ok: деревня рубит лес и строит из породы %s (%s)"
                  % (handles_forest.wood_ru(wood), wood))
            return 1 if err else 0
        if args[:1] == ["target"]:          # what the village keeps in stock: village target <what> <n> [why] (n=0 drops it)
            if len(args) < 3 or not args[2].isdigit():
                print("village target <what> <n> [why]   (n=0: no longer)")
                return 1
            entry = ctl.bot_entry()
            village.set_target(data, entry["id"], entry.get("name"), args[1], int(args[2]), " ".join(args[3:]).strip())
            print("ok")
            return 0
        if args[:1] == ["trees"]:           # the elder's rule about felling: village trees ['не рубить орех' | 'рубить клён можно'] (13.11)
            entry = ctl.bot_entry()
            b = village.load(data)
            vid = village.place_of(b, entry["id"])
            v = village.village_of(b, vid)
            if v is None:
                print("failed: ты живёшь не в деревне — правила о деревьях здесь нет")
                return 1
            text = " ".join(args[1:]).strip().strip("'\"")
            if not text:
                print(village.tree_rules_line(data, entry["id"], b) or "Староста деревни «%s» правила о деревьях не писал; "
                      "плодовые деревья не рубят никогда." % v["name"])
                return 0
            elders = village.player_elders(b, vid)
            rule = village.parse_tree_words(text)
            if not elders or not rule:
                print("failed: правило пишу только по слову старосты-игрока, в форме «не рубить орех», «рубить клён можно»")
                return 1
            r = village.set_tree_rule(data, vid, rule, elders[0], text)
            print("ok: правило о деревьях записано — %s; жители видят его в каждом ходе" % village.tree_rules_words(r))
            return 0
        if args[:1] == ["word"]:            # the elder's word for the whole village: village word ['<text>' | rm N] (e3)
            entry = ctl.bot_entry()
            b = village.load(data)
            vid = village.place_of(b, entry["id"])
            v = village.village_of(b, vid)
            if v is None:
                print("failed: ты живёшь не в деревне — слова старосты здесь нет")
                return 1
            if args[1:2] == ["rm"] and len(args) > 2 and args[2].lstrip("№").isdigit():
                gone = village.drop_elder_word(data, vid, int(args[2].lstrip("№")))
                print("ok: снято «%s»" % gone if gone else "failed: слова №%s нет" % args[2])
                return 0 if gone else 1
            text = " ".join(args[1:]).strip().strip("'\"")
            if not text:
                print(village.elder_words_line(data, entry["id"], b) or "У деревни «%s» нет записанного слова старосты." % v["name"])
                return 0
            elders = village.player_elders(b, vid)
            if not elders:
                print("failed: у деревни нет старосты-игрока — слово деревне даёт староста")
                return 1
            n = village.add_elder_word(data, vid, text, elders[0], via=entry.get("name"))
            print("ok: слово старосты №%s записано — все жители «%s» видят его в каждом ходе; старосте скажи коротко, что "
                  "передал" % (n, v["name"]))
            return 0
        if args[:1] == ["project"]:         # buildings the place wants (village.py projects; the carpenter builds them)
            return project_cmd(village, data, args[1:])
        # Places: the player's base (no village) and the villages, each round its centre.
        kv = {k: v for k, v in (a.split("=", 1) for a in args if "=" in a)}
        words = [a for a in args if "=" not in a]
        if words[:1] in (["new"], ["center"], ["rename"], ["remove"], ["join"]) and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
            # The admin's, as `purpose` (23.10 census: a resident's agent could found, move, rename or remove a village and
            # put itself in one, unchecked). A resident asks to join with words: `деревня вступить <деревня> '<почему>'`.
            print("нельзя: основать, перенести, переименовать или убрать деревню и записать в неё — дело админа (панель "
                  "«Поселения»). Попроситься в деревню — `деревня вступить <деревня> '<почему>'`; смотреть — `village`")
            return 1
        if words[:1] == ["new"]:            # village new <name> x,z purpose='why it is founded' [aims=efficiency,mechanics]
            pos = ctl.convert(words[-1]) if len(words) > 2 else None
            if not isinstance(pos, list) or len(pos) not in (2, 3):
                print("village new <name> x,z purpose='зачем деревня' [aims=efficiency,mechanics]")
                return 1
            if kv.get("aims") and not village.aims_of(kv["aims"]):
                print("failed: aims — %s" % ", ".join(village.AIMS))
                return 1
            vid = village.new_village(data, " ".join(words[1:-1]), pos, by=kv.get("by") or "админ",
                                      purpose=kv.get("purpose"), aims=kv.get("aims"))
            b = village.load(data)
            p = (village.village_of(b, vid) or {}).get("purpose")
            print("village %s founded; %s" % (vid, "цель: " + village.purpose_text(p) if p else
                                             "цели нет — запишите: village purpose '<зачем деревня>' vid=%s" % vid))
            return 0
        if words[:1] == ["purpose"]:        # village purpose ['<why the village is>'] [aims=…] [vid=N]: show or set it
            b = village.load(data)
            vid = int(kv["vid"]) if kv.get("vid", "").isdigit() else village.place_of(b, ctl.bot_entry()["id"])
            v = village.village_of(b, vid)
            if v is None:
                print("failed: %s (vid=N — номер деревни)" % ("нет деревни %s" % vid if vid is not None else
                                                              "это база игрока, у неё нет цели деревни"))
                return 1
            text = " ".join(words[1:]).strip() or None
            if text is None and "aims" not in kv:
                p = v.get("purpose") or {}
                print("Цель деревни «%s»: %s" % (v["name"], village.purpose_text(p) + " (записал %s)" % (p.get("by") or "?")
                                                 if p.get("text") else "не записана — village purpose '<текст>' [aims=…] vid=%s" % vid))
                return 0
            if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
                print("нельзя: цель деревни задаёт админ, когда её основывает (смотреть — village purpose)")
                return 1
            err = village.set_purpose(data, vid, text, kv.get("aims"), by=kv.get("by") or "админ")
            if err:
                print("failed: " + err)
                return 1
            print("ok: " + village.purpose_text(village.village_of(village.load(data), vid).get("purpose")))
            return 0
        if words[:1] in (["center"], ["rename"], ["remove"]):   # village center x,z | rename <name> | remove [vid=N]
            b = village.load(data)
            vid = int(kv["vid"]) if kv.get("vid", "").isdigit() else village.place_of(b, ctl.bot_entry()["id"])
            if vid is None:
                print("failed: at the player's base, no village (vid=N picks one)")
                return 1
            if words[0] == "center":
                pos = ctl.convert(words[1]) if len(words) > 1 else None
                if not isinstance(pos, list) or len(pos) not in (2, 3):
                    print("village center x,z [vid=N]")
                    return 1
                err = village.set_center(data, vid, pos)
            elif words[0] == "rename":
                err = village.rename_village(data, vid, " ".join(words[1:]))
            else:
                err = village.remove_village(data, vid)
            print("failed: " + err if err else "ok")
            return 1 if err else 0
        if words[:1] == ["join"]:           # --bot N village join <vid>|base: where the bot lives
            entry = ctl.bot_entry()
            to = words[1] if len(words) > 1 else ""
            if not (to.isdigit() or to == "base"):
                print("village join <village number>|base")
                return 1
            err = village.join(data, entry["id"], entry.get("name"), int(to) if to.isdigit() else None)
            print("failed: " + err if err else "ok")
            return 1 if err else 0
        if words[:1] == ["all"]:            # every place's board
            b = village.load(data)
            for vid, _ in village._places(b):
                print("\n".join(village.summary(data, ctl.bots_list(), place=vid)[1:] if vid is not None else village.summary(data, ctl.bots_list())))
                print()
            return 0
        entry = ctl.bot_entry()
        for line in village.summary(data, ctl.bots_list(), bot=entry["id"]):
            print(line)
        return 0
    entry = ctl.bot_entry()
    bid, name = entry["id"], entry.get("name")
    text = " ".join(args).strip()
    err = None
    if verb == "role":
        # No roles since 28.11: every deed is anyone's. The old command answers what there is instead.
        import worklines
        print("Ролей нет: любое дело — твоё, ничего не закрыто. Кем себя считаешь — твои слова: calling '<слова>'. "
              "Поработать по одной из долгих цепочек — занятие работа <линия> (%s)." % worklines.menu())
        return 1
    elif verb == "calling":
        if not text:
            print("calling '<кем себя считаешь — твои слова>' (calling - — стереть); сейчас: %s"
                  % (village.calling((village.load(data).get("members") or {}).get(str(bid))) or "ничего"))
            return 1
        err = village.set_calling(data, bid, name, text, "сам")
    elif verb == "doing":
        err = village.set_doing(data, bid, name, text)
    elif verb == "home":
        pos = ctl.convert(args[0]) if args else None
        if not isinstance(pos, list) or len(pos) != 3:
            print("home x,y,z")
            return 1
        err = village.set_home(data, bid, name, pos)
    elif verb == "plot":
        area = ctl.convert(args[0]) if args else None
        if not isinstance(area, list) or len(area) != 4:
            print("plot x1,z1,x2,z2 [purpose]")
            return 1
        err = village.claim_plot(data, bid, name, area, " ".join(args[1:]).strip())
    elif verb == "unplot":
        if not args or not args[0].isdigit():
            print("unplot <plot number>")
            return 1
        err = village.free_plot(data, bid, name, int(args[0]))
    elif verb == "need":
        if args[:1] == ["add"] and len(args) > 1:
            print("need %s added" % village.add_need(data, bid, name, " ".join(args[1:])))
            return 0
        if args[:1] == ["done"] and len(args) > 1 and args[1].isdigit():
            err = village.done_need(data, bid, name, int(args[1]))
        else:
            print("need add <what> | need done <n>")
            return 1
    elif verb == "diary":
        if args[:1] == ["add"] and len(args) > 1:
            village.diary_add(data, bid, " ".join(args[1:]))
        else:
            n = int(args[1]) if args[:1] == ["-n"] and len(args) > 1 and args[1].isdigit() else 40
            lines = village.diary_read(data, bid, n)
            print("\n".join(lines) if lines else "(the diary is empty)")
            return 0
    if err:
        print("failed: " + err)
        return 1
    print("ok")
    return 0


def recipient_full(order, data=None):
    """Why a give to a resident whose bag is full cannot go (words with the next step), or None: every place of its bag
    taken and no stack of the thing there with room (routine.bag_full_for). 16.11 «Проба» e161: Путята's give to
    Гостомысл, «bag is full: nothing handed over» three times in 45 s, Забава's the same; the agent's next step was the
    mod's «check access, obstruction and free storage»."""
    who = str(order.get("player") or "").strip().lstrip("@")
    if order.get("do") != "give" or not who:
        return None
    sk = ctl.name_skeleton(who)
    rid = None
    for b in ctl.bots_list():
        n = str(b.get("name") or "")
        if n and (n.casefold() == who.casefold() or (len(sk) >= 3 and ctl.name_skeleton(n) == sk)):
            rid = int(b["id"])
            break
    if rid is None:
        return None
    codes = []
    if isinstance(order.get("list"), str):
        codes = [p.split(":", 1)[0] for p in order["list"].split(",") if p.strip()]
    elif order.get("what"):
        codes = [str(order["what"])]
    codes = [c.strip().split(":")[-1] if not c.strip().startswith("game:") else c.strip()[5:] for c in codes]
    codes = [c for c in codes if c and c != "all" and not re.search("[а-яё]", c, re.I)]
    if not codes:
        return None
    import routine
    ctx = routine.Ctx(data or ctl.data_path(), int(ctl.bot_entry()["id"]), ctl.bots_list())
    if not ctx.body(rid).get("bag"):
        return None                                 # its bag unknown: the mod says
    full = [c.lstrip("=") for c in codes if routine.bag_full_for(ctx, c, rid)]
    if len(full) < len(codes):
        return None
    try:                                            # its body sheds its junk now (handover._make_room, as after a failed give)
        import handover
        asked = handover._make_room(data or ctl.data_path(), int(ctl.bot_entry()["id"]), who, order)
    except Exception:      # noqa: BLE001
        asked = False
    return ("у %s сумка полна (%d мест занято), места под %s нет — give не пройдёт, вещи остались у тебя.%s Дальше: %s."
            % (who, ctx.used(rid), ", ".join(full), " Его тело уже выкладывает лишнее." if asked else "", ctl.FULL_RECEIVER))


def layable_refusal(order):
    """The line that refuses the agent's drop of a thing the game does not lay on the ground — the order's own, or a step of its
    seq — or None (layable.refusal: the thing lays, is junk meant to vanish, goes to the woodpile, or force=true)."""
    import layable
    steps = order.get("steps") if order.get("do") == "seq" and isinstance(order.get("steps"), list) else [order]
    for st in steps:
        if isinstance(st, dict) and st.get("do") == "drop" and not st.get("force"):
            no = layable.refusal(str(st.get("what") or st.get("text") or ""))
            if no:
                return no
    return None


def _kiln_words(order):
    """kiln as the residents write it: «kiln take» (the word, not take=true), «kiln 48740 112 60727» (the pit as bare
    numbers); and a bare «kiln» with no raw pieces in the bag while its own pit went out unfired — that pit again. 13.11
    «Проба» e46: Ярополк's bowls lay in the pit 48740,112,60727 that the rain put out; «kiln take» and «kiln 48740 112
    60727» both went as a new firing — «nothing to fire: no raw clay pieces in my bag», and he told «миски в печи»,
    «миски не обожглись» by turns."""
    text = order.get("text")
    if isinstance(text, str) and text.strip():
        words = text.strip().lower().split()
        nums = re.findall(r"-?\d+(?:\.\d+)?", text)
        if words and words[0] in ctl.KILN_TAKE_WORDS:
            order.pop("text")
            order["take"] = True
            nums = re.findall(r"-?\d+(?:\.\d+)?", " ".join(words[1:]))
        if len(nums) == 3 and order.get("at") is None and not re.search(r"[a-zа-яё]{3,}", re.sub(
                r"\b(take|at)\b", "", " ".join(w for w in words if w not in ctl.KILN_TAKE_WORDS)), re.I):
            order.pop("text", None)
            order["at"] = [int(float(v)) for v in nums]
    if order.get("take") or order.get("at") is not None or order.get("text") or order.get("what"):
        return
    try:
        import kilnbatch
        import macros
        import works
        if kilnbatch.loads(macros.bag_items()):
            return
        out = [w for w in works.of_bot(ctl.data_path(), ctl.bot_entry()["id"]) if w.get("kind") == "kiln" and w.get("state") == "out"]
    except Exception:      # noqa: BLE001 — no knowing: as it was
        return
    if out:
        order["at"] = list(out[-1]["pos"])
        print("(сырого в сумке нет, а твоя яма %s погасла с сырым внутри — разжигаю её снова)" % ",".join(
            str(v) for v in out[-1]["pos"]))


def _follow_far(order):
    """(the walk in legs to where the one followed stands now, metres, name) when that one is farther than FOLLOW_LEGS,
    else None (near, unknown, or no walk: the follow goes as it is)."""
    who = str(order.get("player") or order.get("to") or "").strip()
    if not who or who.lower() in ("near", "nearest", "ближний"):
        return None
    try:
        import macros
        import scene
        data, bid = ctl.data_path(), ctl.bot_entry()["id"]
        pos = scene._person_pos(data, bid, who)
        if pos is None:
            low = who.lower()
            for e in scene.entries(data):
                if str(e.get("name") or "").lower() == low:
                    pos = (scene.state(data, e.get("id")).get("bot") or {}).get("pos")
                    who = e.get("name")
                    break
        here = macros.bot_pos()
        if not pos or not here:
            return None
        d = macros.dist(pos, here)
        if d <= ctl.FOLLOW_LEGS:
            return None
        walk = macros.s_travel(["%d,%d" % (int(pos[0]), int(pos[-1]))], {})
        return (walk, d, who) if isinstance(walk, dict) and walk.get("do") else None
    except Exception:      # noqa: BLE001 — no walk ahead: the follow as it was
        return None


def _spare_hoe(order):
    """A till longer than the hoes carried can last: a spare hoe knapped first, if flint and a stick are in the bag.

    The game wears a hoe one point a cell (flint 40); the mod takes the next hoe from the bag when one breaks, else
    fails «need hoe». 11.11 «Проба» e7: Марфа's flint hoe broke every ~40 cells, each strip failed half-way, she knapped
    one hoe, sent till again, and it broke again (×6 «need hoe» with 22 flint and 2 sticks in the bag)."""
    want = ctl._till_cells(order)
    if not want:
        return order
    import macros
    b = (macros.state().get("bot") or {})
    left, hoes = 0, 0
    for i in b.get("bag") or []:
        if str(i.get("code") or "").startswith("hoe-"):
            hoes += 1
            left += int(i.get("dur") or i.get("durMax") or 0)
    for h in ("right", "left"):
        v = (b.get("hands") or {}).get(h)
        code = v.get("code") if isinstance(v, dict) else str(v or "").split(" ")[0]
        if str(code).startswith("hoe-"):
            hoes += 1
            m = re.search(r"\((\d+)/\d+\)", v if isinstance(v, str) else "")
            left += int(m.group(1)) if m else int((v.get("dur") if isinstance(v, dict) else 0) or 0)
    if left >= want or hoes >= 3:
        return order            # enough wear left, or spares carried already
    # No hoe at all (11.11 «Проба» e10: Марфа's agent sent till ×4 right after «my hoe-flint broke», «need hoe» each
    # time, flint and a stick in the bag): one knapped first too, the same way — the till's own «need hoe» says the rest
    # when there is nothing to make it of.
    bag = dict()
    for c, n in macros.bag_items():
        bag[c] = bag.get(c, 0) + n
    if not bag.get("stick") or not (bag.get("flint") or macros.count_in_bag("hoehead-")):
        return order
    try:
        spare = [dict(s, optional=True) for s in macros.s_tool(["hoe"], {})["steps"]]   # a failed knap leaves the till
    except Exception:      # noqa: BLE001 — no spare: the till as it was
        return order
    if not hoes:
        print("(мотыги нет — сперва делаю её из кремня и палки)")
        return macros.chain(spare + [order], "мотыга и вспашка")
    print("(мотыги хватит на %d клеток из %d — сперва делаю запасную)" % (left, want))
    return macros.chain(spare + [order], "запасная мотыга и вспашка")


def inspect_without_place(order):
    """`inspect` names no place (e256, 20.11 «Проба»: «inspect клюква», «inspect» bare — the mod's «where? give x,z» each
    time, and the one who wanted pines asked the elder where they are). inspect reads the blocks at a POINT; a thing's
    name is a search: what is wanted is looked for with `где` (eyes of the body, the village's knowledge, what the
    residents remember), nothing named — the surroundings (`around`). Prints the way and its answer: 0 when answered here,
    None when the order is one with a place (goes to the mod as it is)."""
    if order.get("do") != "inspect" or any(order.get(k) is not None for k in ctl.INSPECT_PLACE_KEYS):
        return None
    words = str(order.get("what") or order.get("text") or "").split()
    import macros
    if words:
        print("(inspect читает блоки в точке — `inspect x= y= z=`; «%s» — вещь, а не точка: искать её — `где %s`, вот ответ)"
              % (" ".join(words), " ".join(words)))
        macros.run("где", words)
    else:
        print("(inspect читает блоки в точке — `inspect x= y= z=`; точки нет, показываю, что вокруг: `around`. "
              "Искать вещь, а не точку — `где <что>`, `деревья`, `scout x,z`)")
        macros.run("around", [])
    return 0


def main(argv):
    """A command; an agent's question is answered by what that resident knows of the stores (storeask.answering)."""
    scope = contextlib.nullcontext()
    if argv and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        import storeask
        scope = storeask.answering(argv[0], list(argv[1:]))
    with scope:
        return _main(argv)


def _main(argv):
    argv = list(argv)
    if "--bot" in argv:
        i = argv.index("--bot")
        if i + 1 >= len(argv):
            print("--bot needs a bot id or name")
            return 1
        ctl.selected_bot = argv[i + 1]
        # macros.py imports ctl as a module of its own (this file runs as __main__): it finds the bot here.
        os.environ["CLAUDEBOT_BOT"] = ctl.selected_bot
        del argv[i:i + 2]
    if not argv or argv[0] in ("-h", "--help"):
        print(ctl.__doc__)
        return 0
    verb = argv[0]
    if verb == "help":                  # a skill's, handle's or order's help, a manual topic; bare — the manual's topics
        import macros
        macros.run("help", argv[1:])
        return 0
    if verb == "bots":
        ctl.print_bots()
        return 0
    if verb in ctl.VILLAGE_VERBS:
        return village_cmd(verb, argv[1:])
    if verb == "routine":               # a villager's routine (routine.py): show, skip <deed> [min], pause [min], resume, next
        import routine
        return routine.cli(argv[1:], bot=ctl.bot_entry()["id"], data=ctl.data_path())
    if verb == "mind":                  # the bot's character (mind.py): needs, thoughts, mood, traits, schedule
        import mind
        return mind.cli(argv[1:], bot=ctl.bot_entry()["id"], data=ctl.data_path())
    if verb in ("tree", "дерево"):     # the bot's think tree (thinktree.py): its checks, what fired; off|on <check>, now
        import thinktree
        return thinktree.cli(argv[1:], bot=ctl.bot_entry()["id"], data=ctl.data_path())
    if verb == "target":
        if len(argv) > 1:
            if argv[1] not in ctl.TARGETS:
                print("unknown target, use: " + ", ".join(ctl.TARGETS))
                return 1
            with open(ctl.TARGET_FILE, "w", encoding="utf-8") as f:
                f.write(argv[1])
        print("%s -> %s" % (ctl.target_name(), ctl.data_path()))
        return 0
    if verb == "state":
        ctl.print_state()
        return 0
    if verb == "events":
        n = int(argv[2]) if len(argv) > 2 and argv[1] == "-n" else 20
        events, _ = ctl.read_events(ctl.bot_path("events"))
        for e in events[-n:]:
            print(ctl.format_event(e))
        return 0

    # A ready-made skill (macros.py): a whole errand in one command.
    import macros
    if macros.run(verb, argv[1:]):
        return 0
    # A handle (handles.py): a decision of the model over a mechanism of 11.10 (a profile, a plan, a promise).
    import handles
    if handles.run(verb, argv[1:]):
        return 0

    wait = None
    args = list(argv[1:])
    say = None
    if "--say" in args:                 # a line the bot says as the order starts
        i = args.index("--say")
        say = args[i + 1]
        del args[i:i + 2]
    if "--wait" in args:
        i = args.index("--wait")
        wait = 60
        if i + 1 < len(args) and args[i + 1].isdigit():
            wait = int(args[i + 1])
            del args[i + 1]
        del args[i]
    if verb == "raw":
        order = json.loads(args[0])
    else:
        order = {"do": verb}
        words = []
        last = None
        for a in args:
            # (find: key=value after the word too — «find мельница r=64»; other orders keep a text with «=» in it whole.
            # An order of things too: its text is a thing's name, never with «=» in it — 26.11 «Проба» e7: Беляна's
            # «drop soil-medium-none n=28» went as the text «soil-medium-none n=28», «I have no soil-medium-none n=28»
            # ×3 with 28 of it in the bag, and the form was the one ctl's own hint (drop_note) told her to use)
            if "=" in a and (not words or verb == "find" or verb in ctl.TAIL_KV_ORDERS) and a.split("=", 1)[0].isidentifier():
                k, v = a.split("=", 1)
                order[k] = ctl.convert(v)
                last = k
            elif last == "list" and ctl.list_goes_on(order.get("list"), a):
                # A thing's name of two words in a list (e194, 17.11 «Проба» Марфа: `give list=ржаное зерно:5` — the list
                # «ржаное» went without its count, one grain given of five, «зерно:5» left as a text): the words join it
                order["list"] += " " + a
            else:
                last = None
                words.append(a)
        if words:
            order["text"] = " ".join(words)
    if order.get("do") == "fetch":
        # A thing that is no tool, not in the bag, lying in the village's stores: taken from there (e251, macros.fetch_in_stores)
        try:
            got = macros.fetch_in_stores(order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as it was
            got = None
        if got:
            print("fetch: %s нет в сумке, — иду за ним по хранилищам деревни (`restock %s`)" % (got[0], " ".join(got)))
            if macros.run("restock", got):
                return 0
    if order.get("do") in ctl.POINT_ORDERS:
        ctl._point_words(order)
    if order.get("do") == "inspect":
        answered = inspect_without_place(order)
        if answered is not None:
            return answered
    if order.get("do") == "till" and not any(k in order for k in ("area", "cells")):
        # No place given: a new garden. In a village it is construction — the architect lays it out (3×3 cells round
        # water, by a lake or watered from a bucket, a fence: 23.11.2026, the player); the resident tills it by his plan
        # (worksorder.py). Outside a village (a player's base) the old way: gardensite picks the place.
        try:
            import village
            vid = village.place_of(village.load(ctl.data_path()), ctl.bot_entry()["id"])
        except Exception:       # noqa: BLE001
            vid = None
        if vid is not None:
            import village_architect as va
            # (a garden asked for already — waiting, drawn, or drawn today: its order, not another Opus call; 24.11 review)
            prev = next((r for r in va.requests(ctl.data_path(), vid) if r.get("kind") == "garden" and (
                r.get("state") in ("queued", "working") or (r.get("state") == "done" and time.time() - (r.get("t") or 0) < 86400))),
                None)
            if prev is not None:
                print("огород уже просили у архитектора (%s, %s): %s — паши и носи воду по заказу на доске (занятие «стройка»)"
                      % (prev["id"], prev.get("state"), "ждёт чертежа" if prev.get("state") != "done" else "чертёж готов"))
                return 0
            try:
                rid = va.request(ctl.data_path(), vid, "огород: грядки ячейками 3×3 с водой в центре, плетень с калиткой",
                                 by=int(ctl.bot_entry()["id"]), by_name=ctl.bot_entry().get("name"), kind="garden")
            except ValueError as e:
                print("нельзя: новый огород — просьба архитектору, она не принята: %s" % e)
                return 3
            print("новый огород — просьба архитектору (%s): место, ячейки, воду и плетень нарисует он; план придёт заказом "
                  "на доску, тогда паши и носи воду по нему (занятие «стройка»)" % rid)
            return 0
        # (25.10 «Железный Брод»: Забава's `till` → «which cells?», then a walk for water, and no garden — the place
        # chosen as a player looks the land over: level soil by water, near the village, nobody's)
        import gardensite
        try:
            order = gardensite.order(order, macros.ask, ctl.data_path(), ctl.bot_entry()["id"], ctl.bot_entry().get("name"),
                                     macros.board(), macros.bag_items(), macros.bot_pos())
        except gardensite.NoSite as why:
            print("нельзя: %s" % why)
            return 3
    if order.get("do") == "plant":
        # Reed roots with no place: by the water the village knows, as a player walks to it (reedsite.py, 16.11 «Проба»:
        # Путята's `plant what=cattailroot` at the stores — «no fertile ground by water … within 6 m», no walk to water)
        try:
            import reedsite
            if reedsite.wants_site(order):
                import routine
                rctx = routine.Ctx(ctl.data_path(), ctl.bot_entry()["id"], ctl.bots_list())
                order = reedsite.order(order, macros.board(), macros.bot_pos(), macros.ask, rctx)
        except Exception:      # noqa: BLE001 — no judging: the order goes as it was
            pass
    if order.get("do") == "till":
        order = _spare_hoe(order)
    if isinstance(order.get("wood"), str) and not order["wood"].isascii():
        # A kind of tree in Russian (11.11: Ярополк's `chop wood=клён` found «no matching tree» by maples 7 m off): the
        # game's code (maple), as `деревья` names them.
        try:
            import handles_forest
            code = handles_forest.wood_of(order["wood"])
            if code:
                order["wood"] = code
        except Exception:      # noqa: BLE001 — the word as it was
            pass
    if order.get("do") in ctl.WHOM_ORDERS:
        ctl._whom_words(order)
    if order.get("do") == "give" and isinstance(order.get("text"), str):
        ctl._give_words(order)
    if order.get("do") == "form":
        ctl._form_words(order)
        try:
            _form_clay(order)
        except ctl.Refused as why:
            print("нельзя: %s" % why)
            return 3
    if order.get("do") == "tell" and str(order.get("player") or "").strip().lower() in ctl.ADMIN_WORDS:
        # A soul sees the panel's lines as «Админ» (scene.py, no nickname): its answer goes to whoever wrote from the panel last
        admin = ctl.last_panel_speaker()
        if admin:
            order["player"] = admin
    if "count" in order and "n" not in order:
        # how many is n= to the mod; «count=» was taken for one at a time (20.10 lab ab: Любава gave Тимофей 6 berries
        # by give … count=6, the body gave one, she gave again with count=5, 4, 3…)
        order["n"] = order.pop("count")
    if order.get("do") == "find":
        for k in ("what", "text"):
            if isinstance(order.get(k), str):
                order[k] = ctl.find_word(order[k])
    if order.get("do") in ctl.ITEM_ORDERS + ("store",):
        ctl.count_suffix(order)
    if order.get("do") in ctl.ITEM_ORDERS:
        try:
            ctl._item_words(order)
        except ctl.Refused as why:
            print(why)
            return 3
    if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and ctl._through_lids(order):
        print("нельзя: сквозь крышку не видно. Что знаешь — `склады [<что>]`, заглянуть внутрь — `склады осмотреть "
              "[рядом|<что>]` (тело дойдёт и откроет)")
        return 3
    if order.get("do") == "fireout":
        ctl._fire_words(order)
    if order.get("do") in ctl.EXACT_ORDERS:
        ctl._exact_own(order)
    if order.get("do") in ("say", "tell") or order.get("do") in ctl.WHOM_ORDERS:
        ctl._known_names(order)
        try:
            far = ctl.aloud_margin(order)
        except Exception:      # noqa: BLE001 — no judging: the line goes as it is
            far = None
        if far:
            print(far)
    if order.get("do") == "give" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        try:
            gone = ctl.recipient_gone(order) or recipient_full(order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            gone = None
        if not gone:
            # «принеси оптом»: a part of the asked number is not handed over (deedcheck.bulk_refusal, e168)
            try:
                import deedcheck
                gone = deedcheck.bulk_refusal(ctl.data_path(), ctl.bot_entry()["id"], order)
            except Exception:      # noqa: BLE001
                gone = None
        order.pop("part", None)
        if gone:
            print("нельзя: %s" % gone)
            return 3
        try:
            import holds
            held = holds.own_give_note(ctl.data_path(), ctl.bot_entry()["id"], order)
        except Exception:      # noqa: BLE001 — no note
            held = ""
        if held:
            print(held)
    if order.get("do") == "kiln":
        _kiln_words(order)
    if os.environ.get("CLAUDEBOT_ID_PREFIX", "c") not in ("a", "c", "p"):
        # The code's own order to eat (the routine, a vein's job, an errand's handle): only on the fallback (12.11
        # the player: «тело не должно есть автоматически» — eating.py; claudebots/<id>/autoeat written by the service).
        try:
            import eating
            if eating.order_eats(order) and not eating.autopilot_eats(ctl.data_path(), ctl.bot_entry()["id"]):
                print("нельзя: тело само не ест — что съесть, решает житель (агент); запасной путь выключен")
                return 3
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            pass
    if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # Hungry and on its way to food: the agent's own order that takes the body elsewhere waits (occupation.hunger_order,
        # 01.11 Железный Брод №34)
        try:
            import occupation
            why = occupation.hunger_order(ctl.data_path(), ctl.bot_entry()["id"], order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            why = None
        if why:
            print("нельзя сейчас: %s" % why)
            return 3
        # A soul's «follow» ends by itself (07.11 Железный Брод №44: Велимир followed Милава 20 min after his soul went quiet,
        # his occupation «короб» waiting behind the order the whole time): minutes=10 unless it says how long.
        if order.get("do") == "follow" and order.get("minutes") is None:
            try:
                import occupation
                if occupation.soul_on(ctl.data_path(), ctl.bot_entry()["id"]):
                    order["minutes"] = ctl.FOLLOW_SOUL_MINUTES
                    print("(следую %d мин, потом тело свободно; дольше — follow … minutes=N)" % ctl.FOLLOW_SOUL_MINUTES)
            except Exception:      # noqa: BLE001 — no judging: the order goes as before
                pass
    if order.get("do") in ("give", "drop", "store", "putaway") and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # The agent's own order does not take away what the elder's goal works with (31.10 Железный Брод №23: Тихомир gave
        # the copper pickaxe of his «касситерит» away «по записи», the goal ended): occupation.elder_order — force or not
        try:
            import occupation
            kept, words = occupation.elder_order(ctl.data_path(), ctl.bot_entry()["id"], order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            kept, words = order, ""
        if kept is None:
            print("нельзя: %s" % words)
            return 3
        if words:
            print(words)
        order = kept
    if order.get("do") == "give" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and not order.pop("force", None):
        # the agent's own give of what the soul's goal in hand still takes (occupation.drop_guard, 08.11 «Брод» №68)
        try:
            import occupation
            why = occupation.drop_guard(ctl.data_path(), ctl.bot_entry()["id"], order.get("what"), order.get("n"), verb="give")
            # a list too (16.11 «Проба»: «give list=cobblestone-shale:12,…» took the elder's cobble out of a goal in hand)
            for part in ([] if why or not order.get("list") else str(order["list"]).split(",")):
                code, _, k = part.strip().partition(":")
                why = occupation.drop_guard(ctl.data_path(), ctl.bot_entry()["id"], code, k or None, verb="give")
                if why:
                    break
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            why = None
        if why:
            print("нельзя: %s" % why)
            return 3
    if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # What the game does not lay on the ground (dry grass, clay…) put down is an item entity: gone in minutes (layable.py,
        # 15.11). Refused with where it goes instead — a drop, and a drop step of its own seq; thrown away on
        # purpose — force=true.
        try:
            no = layable_refusal(order)
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            no = None
        if no:
            print(no)
            return 3
    if order.get("do") == "drop" and not order.pop("force", None):
        # what the soul's goal in hand needs is not thrown out for room (occupation.drop_guard)
        try:
            import occupation
            why = occupation.drop_guard(ctl.data_path(), ctl.bot_entry()["id"], order.get("what"), order.get("n"))
        except Exception:      # noqa: BLE001 — no judging: the order goes as before
            why = None
        if why:
            print("нельзя: %s" % why)
            return 3
        # Firewood and logs are never thrown at the feet: onto the woodpile, into a store, onto the log stack (woodpile.py,
        # 27.10 Железный Брод: «на полу у костра лежит целая куча рубленой древесины» — agents' drops of 1–32 firewood)
        try:
            import woodpile
            instead = woodpile.instead_of_drop(order)
        except Exception as ex:      # noqa: BLE001 — woodpile.Refused: nowhere — kept in the bag; else the drop as before
            if type(ex).__name__ == "Refused":
                print("нельзя: %s" % ex)
                return 3
            if re.match(r"^=?(firewood|log)", str(order.get("what") or order.get("text") or "")):
                print("нельзя: дрова и брёвна под ноги не бросают (укладка не вышла: %s) — держи в сумке" % str(ex)[:160])
                return 3
            instead = None
        if instead:
            print("не под ноги — %s" % str(instead.get("label") or "").split(": ", 1)[-1])
            order = instead
    if order.get("do") == "drop" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # `drop <вещь>` with no n= puts ONE down (15.11 Зарево e129: Забава «drop clay-red» → «dropped 1», and to the neighbours
        # «двадцать шесть глины лежит на земле у склада», 24 still in the bag; then «землю она не принимает»): said now
        try:
            note = ctl.drop_note(order, macros.bag_items())
        except Exception:      # noqa: BLE001 — no note: the order as it was
            note = ""
        if note:
            print(note)
    if order.get("do") == "take" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # A tool or weapon already carried is not taken from a store (e204, 17–18.11 «Проба» Путята: `take what=spear` ×5 with
        # his flint spear in the bag, a drifter near — «no container nearby has that» each time): in the hand by `equip`
        try:
            note = ctl.take_own_note(order, macros.bag_items())
        except Exception:      # noqa: BLE001 — no note: the order as it was
            note = ""
        if note:
            print("нельзя: %s" % note)
            return 3
    if order.get("do") == "pickup" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # (said, not refused: the same kind may lie on the ground too — the pickup goes on)
        try:
            note = ctl.pickup_own_note(order, macros.bag_items())
        except Exception:      # noqa: BLE001
            note = ""
        if note:
            print(note)
    if order.get("do") in ("store", "take"):
        # A container in another place: there by the translocators, the order at the end (e484, macros.far_container).
        try:
            far = macros.far_container(order)
        except macros.Fail as why:
            print("нельзя: %s" % why)
            return 3
        if far:
            order = far
    if order.get("do") == "kiln":
        # More raw pieces than one pit takes (12.11 «Проба»: ten storage vessels fired one at a time, 40 min each): a
        # chain of kilns, each in its own pit, all lit at once; take=true — every finished pit near (kilnbatch.py).
        try:
            import kilnbatch
            order, note = kilnbatch.order(order, macros.bag_items())
            if note:
                print(note)
        except Exception:      # noqa: BLE001 — no batch: the one kiln as before
            pass
    if os.environ.get("CLAUDEBOT_ID_PREFIX", "c") not in ("p", "c") and (
            order.get("do") == "kiln" or (order.get("do") == "seq" and any(isinstance(s, dict) and s.get("do") == "kiln"
                                                                          for s in order.get("steps") or []))):
        # Pits only at the village's one place for firing (13.11 «Проба»: a kiln lit in front of the cellar's door): every
        # new kiln gets its at= there; a pit named elsewhere, or on a door front, a path, a plot — refused (kilnsite.py).
        try:
            import kilnsite
            order = kilnsite.for_order(order)
        except Exception as ex:      # noqa: BLE001 — not in a village or nothing known: the order as it was
            if type(ex).__name__ == "Refused":
                print("нельзя: %s" % ex)
                return 3
    if order.get("do") == "kiln" or (order.get("do") == "seq" and any(isinstance(s, dict) and s.get("do") == "kiln"
                                                                     for s in order.get("steps") or [])):
        # What the kiln lacks (dry grass, sticks, fuel) fetched from the stores first, as a player does (13.11 Василиса)
        try:
            import kilnbatch
            order, fetched = kilnbatch.fuel_steps(order, macros.bag_items())
            if fetched:
                print(fetched)
        except Exception:      # noqa: BLE001 — the kiln's own word if it lacks
            pass
    if order.get("do") == "build" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # A store set by the agent in the ground's own top cell (15.11 Зарево e124: «у склада места заняты лесной
        # подстилкой» — forest floor is the ground): on it, as a player sets one (storebuild.py)
        try:
            import storebuild
            order, note = storebuild.lift(order, ctl.data_path())
            if note:
                print(note)
        except Exception:      # noqa: BLE001 — the order as it was
            pass
    if order.get("do") == "build" and str(order.get("plan") or "").startswith("sample-"):
        # A sample taken from the world (macros.s_sample) holds its blocks relative to its corner: not a plan to build.
        print("нельзя: %s — образец, а не чертёж; копию ставит образец поставить %s [near=x,z | at=x,y,z] [face=n|s|e|w]"
              % (order["plan"], order["plan"][7:]))
        return 1
    if order.get("do") == "build" and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a":
        # A plan with a pit (a cellar): dug first, as a player digs before laying stone in the ground (e29, macros.with_dig)
        try:
            dug = macros.with_dig(order)
        except Exception:      # noqa: BLE001 — no pit known: the build as before
            dug = order
        if dug is not order:
            print("сначала котлован по чертежу (ступени к двери, потом комната), потом кладка")
            order = dug
    if say:
        order["say"] = say
    manager = order.get("do") in ctl.MANAGER_VERBS
    if manager and wait is None:
        wait = 20                       # the manager answers at once
    wait_note = ""
    if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") == "wait":
        # A wait is real seconds of standing, no more (e229: ten minutes of 5-s waits for a kiln, «ночь не кончается»): the
        # answer says it with the game's hour and what burns. A long wait or a second one soon after is not sent: what
        # is waited for is `ждать <чего>`, the body free (waitnote.py, waitfor.py — 22.11, the audit's A2)
        try:
            import waitnote
            ready, wait_note = waitnote.prepare(order, ctl.data_path(), ctl.bot_entry()["id"],
                                                os.path.join(os.path.dirname(ctl.bot_path("in")), "brain", "recent-orders.json"))
        except Exception:      # noqa: BLE001 — the wait as it was
            ready, wait_note = order, ""
        if ready is None:
            print(wait_note)
            return 3
        order = ready
    try:
        # Only what the agent typed itself: the code's own orders (a handle's or skill's find, its retries) send what
        # they need (18.10 16:29 Вышата's bed handle asked find twice in 3 s and fell on «Refused»)
        rec = None
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") == "give" and order.get("player"):
            # A thing given to a neighbour who gave it us, or passed on at once, goes round the ring (15.11 e135)
            try:
                import passledger
                why = passledger.block_reason(ctl.data_path(), ctl.bot_entry()["id"], order) \
                    or passledger.carry_reason(ctl.data_path(), ctl.bot_entry()["id"], order)
            except Exception:      # noqa: BLE001 — the book must never stop a give
                why = None
            if why:
                raise ctl.Refused(why)
        elif order.get("do") == "give" and order.get("player"):
            # The code's own give for a neighbour's want carries it too (its one carrier: e155/e161)
            try:
                import passledger
                passledger.carry_reason(ctl.data_path(), ctl.bot_entry()["id"], order, refuse=False)
            except Exception:      # noqa: BLE001
                pass
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") not in ctl.MANAGER_VERBS + ctl.QUERIES_AGAIN:
            rec = ctl._agent_repeat(order)
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") == "wait":
            # a wait is an order of its own and ends the one before it: 21.10 Велимир sent kiln take=true, campfire,
            # campfire light=true, each with a wait after it «for the result», and none of them got done
            busy = ctl._busy_with()
            if busy:
                raise ctl.Refused("не отправлено: тело занято (%s, %.0f с) — wait прервал бы это дело. Итог придёт событием: "
                              "заканчивай ход. Прервать дело — stop." % (busy[1], busy[2]))
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") == "follow" and not order.get("queue"):
            far = _follow_far(order)
            if far:
                # 23.11 «Проба» e268: Марфа `follow Василиса` at 440 m — the body follows within one walk only, the mod
                # said «no path … walls or a drop in between … too far for one walk», she told her «пешком пути нет: стена
                # или обрыв» and the plan «к соснам вместе» stayed words. Far: to where the one is now in legs first
                # (as `go <имя>`), the follow queued after it.
                walk, d, who = far
                wid = ctl.send(walk)
                order["queue"] = True
                print("до %s %d м — следом за один переход не пойти: иду перегонами туда, где %s сейчас (итог придёт "
                      "событием %s); дойду — тело пойдёт следом само." % (who, d, who, wid))
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and order.get("do") == "give" and not order.get("queue"):
            far = _follow_far(order)
            if far:
                # 26.11 «Тест-100» e1: a give to one 85–475 m off — «keeps walking away» / «no path» ×386 in a night, and the
                # giver asked the other to «стой на месте». A player carries it over: to where the one stands now in legs first,
                # the give queued after it (as `follow` far off).
                walk, d, who = far
                wid = ctl.send(walk)
                order["queue"] = True
                print("до %s %d м — за один заход не дойти: иду перегонами туда, где %s сейчас (итог придёт событием %s); "
                      "дойду — отдам сам, просить стоять не надо." % (who, d, who, wid))
        oid = ctl.send(order)
        if order.get("do") == "follow":
            try:
                import followchain
                followchain.record(ctl.data_path(), ctl.bot_entry()["id"], order.get("player") or order.get("to"), oid,
                                   order.get("minutes"))
            except Exception:      # noqa: BLE001 — the book is only a guard
                pass
        if rec and rec.get("sig"):
            ctl._note_order_id(rec, oid)
    except ctl.Refused as why:
        print(why)
        return 3
    print("sent %s%s: %s" % (oid, "" if manager else " to bot %s" % ctl.bot_entry()["id"], json.dumps(order, ensure_ascii=False)))
    if wait_note:
        print(wait_note)
    if wait:
        return 0 if ctl.wait_for(oid, wait, manager) else 2
    return 0
