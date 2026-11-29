"""Part of brains.py (stage Д4, 28.11): the prompt of the soul, lifted lines, buildings, the conversation.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainSoulPrompt:
    """Methods of Brain (stage Д4): the prompt of the soul, lifted lines, buildings, the conversation. A mixin: Brain (brains.py) inherits it; no state of its own."""

    @by_knowledge
    def _soul_prompt(self, batch, known=None):
        """The soul's turn (docs/soul.md «Ход души»): who it is, then now — a scene, its body, its occupation, what it saw on
        its way —, what comes back to its mind, what happened; its people, village, promises only when they changed. No
        coordinates, no numbers, no «answer with a deed»: it is a life, not a task."""
        import soul
        data, bid = self.runner.data, self.id
        read = self._seen()
        batch = [e for e in batch if not (e.get("type") == "task" and e.get("state") == "ok"
                                          and str(e.get("id", "")).startswith("a") and str(e.get("id", "")) in read)]
        out, sent, same = [], {}, []

        def part(key, name, block):
            block = [x for x in block if x]
            if not block:
                return
            sig = hashlib.md5("\n".join(block).encode("utf-8")).hexdigest()[:12]
            sent[key] = sig
            if known is not None and (known.get("sent") or {}).get(key) == sig:
                same.append(name)
            else:
                out.extend(block)

        part("lifted", "что больше не держит", self._lifted_lines())     # first: it undoes what the memory says
        try:
            import soulmem
            me = soulmem.self_text(data, bid)
        except Exception:      # noqa: BLE001
            me = ""
        if me:
            part("self", "Я", ["Я (это ты, твоими словами):", me])
        else:
            part("awakening", "пробуждение", [soul.awakening(data, bid, self.entry)])
        try:                                # its nature from birth, good and dark (traits.py)
            import traits
            nature = traits.soul_text(data, bid)
        except Exception:      # noqa: BLE001
            nature = ""
        if nature:
            part("traits", "нрав", ["Твой нрав и прошлое (от рождения):", nature])
        state = ctl.read_json(os.path.join(data, *self.entry["state"].split("/"))) or {}
        pos = (state.get("bot") or {}).get("pos")
        scene_line = feel = ""
        impressions = []
        try:
            import scene
            scene_line = scene.scene_text(data, bid)[0]
            impressions = scene.impressions_take(data, bid) or []
        except Exception as ex:      # noqa: BLE001
            scene_line = "(глаза не отвечают: %s)" % ex
        try:
            import feelings
            feel = feelings.feelings_text(data, bid)
        except Exception:      # noqa: BLE001
            feel = ""
        occ_line = ""
        try:
            import occupation
            occ_line = occupation.line(data, bid)
        except Exception:      # noqa: BLE001
            occ_line = ""
        out.append("Сейчас: " + (scene_line or "—"))
        if feel:
            out.append("Тело: " + feel)
        try:
            body_st = scene.state(data, bid)
            out.append(". ".join(x for x in (feelings.hands_words(body_st), feelings.bag_line(body_st) or feelings.bag_words(body_st)) if x) + ".")
            off = feelings.needs_off_words(scene.mind_state(data, bid))
            if off:
                out.append(off + ".")
        except Exception:      # noqa: BLE001
            pass
        try:                                # failed orders, what it gave, how far from home, a tool running out, what the goal lacks
            import turnfacts
            out += turnfacts.lines(data, bid, body_st)
        except Exception:      # noqa: BLE001
            pass
        fl = self._food_line()
        if fl:
            out.append(fl)
        out.append(occ_line or "Занятия нет.")
        waiting = self._waiting_line()
        if waiting:
            out.append(waiting)
        try:                                # a free moment: what is worth doing now, checked by the code (idlemenu.py, 17.11 №1)
            import idlemenu
            if idlemenu.wanted(batch):
                out += idlemenu.turn_lines(data, bid, wait=idlemenu.WAIT_END if idlemenu.ended_in(batch) else 0.0)
        except Exception:      # noqa: BLE001
            pass
        part("deeds", "последние дела тела", [self._deeds_line()])
        mine_works, village_works = self._works()
        if mine_works:                      # its kilns and charcoal pits left to burn: ready, out, or still at it
            out += ["Твои печи и ямы:"] + ["- " + x for x in mine_works]
        try:                                # kilns burn side by side; a fired vessel is room in the store (kilnbatch.py, 12.11)
            import kilnbatch
            out += kilnbatch.turn_lines_of(data, bid)
        except Exception:      # noqa: BLE001
            pass
        part("works", "работы деревни", ["Печи и ямы деревни (у других):"] + ["- " + x for x in village_works]
             if village_works else [])
        try:                                # the trees of skills: «можно / почти / нужно», the forks (skillsignal.py)
            import skillsignal
            sig = skillsignal.lines(data, bid)
        except Exception:      # noqa: BLE001
            sig = []
        part("skills", "умения", ["Умения (хочу <цель> — посмотреть, … да — начать):"] + ["- " + x for x in sig] if sig else [])
        if impressions:
            out += ["По дороге ты видел:"] + ["- " + x for x in impressions[:8]]
        words = []
        for e in batch:
            w = None
            try:
                import scene
                w = scene.event_words(e, self.runner.data)
            except Exception:      # noqa: BLE001
                w = event_line(e)
            if w:
                words.append(shown(w)[:CHAT_CHARS])
        try:
            import soulmem
            context = " ".join([scene_line, feel, occ_line] + words + impressions)
            try:                            # a night rule lifted in a peaceful world does not come back (memrules.py, 22.11)
                import memrules
                hidden = memrules.night_hidden(data, bid)
            except Exception as ex:      # noqa: BLE001
                self.error = "memrules: %s" % ex
                hidden = set()
            recalled = soulmem.surface(data, bid, context, k=3, near_pos=pos, exclude=hidden)
        except Exception:      # noqa: BLE001
            recalled = []
        try:                                # an old prohibition does not come back through recall (memrules.py; the ranking as it was)
            import memrules
            recalled = memrules.recalled(data, bid, memrules.night_cut(data, bid, recalled))
        except Exception as ex:      # noqa: BLE001 — recalled as they are
            self.error = "memrules: %s" % ex
        if recalled:
            out += ["Вспоминается:"] + ["- [%s] %s" % (m.get("id"), m.get("line") or m.get("text")) for m in recalled]
        if words:
            out += ["Что случилось:"] + ["- " + w for w in words[-20:]]
            if any(re.search(r"рубк|рубит|дерев", w, re.I) for w in words):
                try:                        # the day's felling as facts (woodcutter.felling_lines, e-felling 13.11)
                    import woodcutter
                    out += woodcutter.felling_lines(data, bid)
                except Exception:      # noqa: BLE001
                    pass
        try:                                # an apology, forgiveness, a promise, a kind word, «уважаешь ли?»: wake the
            import relhint                  # resident to its own judgement of them (relhint.py, 22.11)
            out += relhint.moment_lines(data, bid, batch)
        except Exception:      # noqa: BLE001
            pass
        moved = moved_counts(batch, state)
        if moved:
            out.append(moved)
        try:                                # talk on things that changed hands: the book's passes, exact (e18, 24.11)
            import passledger
            passes = passledger.turn_line(data, bid, batch)
            if passes:
                out.append(passes)
        except Exception:      # noqa: BLE001
            pass
        answered = self._answered(batch)
        if answered:
            out += ["На эту строку уже ответили другие:"] + answered
        out += self._partners(batch)
        convo = self._conversation({e.get("seq") for e in batch}, since=(known or {}).get("since") or 0)
        if convo:
            out += ["Разговор до этого:"] + convo
        try:                                # its own opinions with their reasons, the character's liking under them
            import opinions
            people = opinions.people_line(data, bid)
        except Exception:      # noqa: BLE001
            people = soul.people_line(data, bid)
        part("people", "люди", [people])
        try:
            vline = village.soul_line(data, bid)
        except Exception:      # noqa: BLE001 — the community's helpers not there yet: its purpose, as before
            try:
                vline = villageline.purpose_line(data, bid, village.load(data))
            except Exception:      # noqa: BLE001
                vline = ""
        part("village", "деревня", [vline])
        try:                                # the village's step and what its next one lacks (ladder.py, docs/ladder.md)
            import ladder
            part("ladder", "ступень деревни", [ladder.turn_line(data, bid)])
        except Exception:      # noqa: BLE001 — no ladder line: the turn as before
            pass
        try:                                # how much of the stores it does not know: a count or a «нет» above is of the rest
            import storeknow
            n, unseen, _oldest = storeknow.counts(storeknow.own_area(data, bid))
            if unseen:
                part("storeknow", "что знаешь о складах", [
                    "Склады: внутрь %d из %d хранилищ своего места не заглядывал(а). Что там — не знаешь: «нет», «мало» о "
                    "запасах деревни — только о том, что видел(а). Заглянуть — `склады осмотреть`." % (unseen, n)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # the elder's standing words for the whole village (village.py, 11.11 e3)
            words = village.elder_words_line(data, bid)
        except Exception:      # noqa: BLE001
            words = ""
        part("elderwords", "слово старосты", [words])
        try:                                # how the village is ruled: the elder leads, or each by themselves (village.py, 17.11)
            part("governance", "правление", [village.governance_line(data, bid)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # the elder's long word with stages, one errand (elderplan.py, 13.11)
            import elderplan
            part("elderplan", "поручение старосты", [elderplan.line(data, bid, ctl.bots_list())])
        except Exception:      # noqa: BLE001
            pass
        try:                                # the village's leftover buildings and what was decided (halfbuilt.py, 14.11)
            import halfbuilt
            part("halfbuilt", "недострои", [halfbuilt.turn_line(data, bid)])
            # its own board builds: begun, how far, why they stand, «стройка» builds them (16.11 «Проба» заказ 183:
            # Ярополк told the elder «дом собраний не начат» of his own build, 29 of 161 cells up)
            part("ownbuild", "твои стройки", [halfbuilt.board_line(data, bid)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # begun clay forms left on the ground (clayforms.py, 16.11)
            import clayforms
            part("clayforms", "начатые заготовки", [clayforms.turn_line(data, bid)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # ground levelled by the village (levelwork.py, 15.11)
            import levelwork
            part("level", "выравнивание", [levelwork.turn_line(data, bid)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # the winter's stock of its place, in words (foodbudget.soul_words, 02.11)
            import foodbudget
            import villagefood
            import storeknow
            stock = foodbudget.soul_words(villagefood.budget(routine.Ctx(data, bid, ctl.bots_list())))
            if stock:
                stock += storeknow.note(data)
        except Exception:      # noqa: BLE001
            stock = ""
        part("winter", "запас еды на зиму", [stock])
        try:                                # the village's fuel against the winter's need, in counts (fuelbudget.py, 17.11:
            import fuelbudget               # Ульяна took the food share for firewood — «дров около четверти» — with 142 in piles)
            import storeknow
            fuel = fuelbudget.words(routine.Ctx(data, bid, ctl.bots_list()))
            part("fuel", "топливо деревни", [fuel + storeknow.note(data) if fuel else fuel])
        except Exception:      # noqa: BLE001
            pass
        try:
            errands = village.my_errands(data, bid, village.load(data))
        except Exception:      # noqa: BLE001
            errands = []
        if errands:
            part("errands", "обещания", ["Ты обещал (сделал — todo done N, отпало — todo done N 'почему'):"] + errands)
        try:                                # its plan for the day, if it made one (no «the routine works» for a soul)
            import dayplan
            pl = dayplan.line(data, bid)
            stalls = []
            try:                            # an item that stands for days, a village goal that keeps failing (A8):
                import planstall            # its own guard — the plan line survives whatever it does
                stalls = planstall.lines(data, bid)
            except Exception:      # noqa: BLE001
                pass
            part("plan", "план дня", ([pl] if pl and "не составлен" not in pl else []) + stalls)
        except Exception:      # noqa: BLE001
            pass
        try:
            with open(os.path.join(data, "claudebots", str(bid), "brain", "goal.md"), encoding="utf-8") as f:
                goal = " ".join(f.read().split())[:500]
            # (no nickname: the admin is «админ» to a soul — 20.10: «без упоминания ников»)
            part("goal", "просьба админа", ["Админ (из уголка админа) просил тебя: " + goal] if goal else [])
        except OSError:
            pass
        try:                                # its own lessons «не вышло» whose cause the masters mended since (fixlog.py)
            import fixlog
            extra = fixlog.marks_for(data, bid, fixlog.soul_lessons(data, bid), soul=True)
        except Exception:      # noqa: BLE001
            extra = []
        self._fix_part(part, sent, known, extra)
        if same:
            out.append("Как и прежде (выше, в памяти): %s." % ", ".join(same))
        loops = {}
        for t, do in self.own_fails:
            if time.time() - t < LOOP_WINDOW:
                loops[do] = loops.get(do, 0) + 1
        player = self.player()
        stuck = self._stuck_lines(loops) if player else []
        loops = [do for do, n in loops.items() if n >= 2 and not (player and n >= LOOP_FAILS)]
        if loops:
            out.append("Уже несколько раз подряд не вышло: %s." % ", ".join(str(x) for x in loops))
        out += stuck
        if player:                          # (the pilot's soul: its goal, or that it has none — playermode.py)
            out.append(self._player_tail())
        self.prompt_sent = sent
        return "\n".join(out)

    def _lifted_lines(self):
        """Its memory's prohibitions and waits whose reason is gone, as facts for the top of the turn (memrules.py, 22.11)."""
        try:
            import memrules
            out = [gender_forms(x, bool(self.entry.get("female"))) for x in memrules.turn_lines(self.runner.data, self.id)]
        except Exception as ex:      # noqa: BLE001 — the turn goes on without it
            self.error = "memrules: %s" % ex
            out = []
        try:                                # a promise its memory keeps, let go by the one it was given to (relhint, e267)
            import relhint
            out += [gender_forms(x, bool(self.entry.get("female"))) for x in relhint.memory_lines(self.runner.data, self.id)]
        except Exception as ex:      # noqa: BLE001
            self.error = "relhint: %s" % ex
        try:                                # its old accounts with its neighbours: none hold (commune.py, the owner's 24.11)
            import commune
            out += [gender_forms(x, bool(self.entry.get("female"))) for x in commune.memory_lines(self.runner.data, self.id)]
        except Exception as ex:      # noqa: BLE001
            self.error = "commune: %s" % ex
        return out

    def _deeds_line(self):
        """The body's last deeds by the routine with the world's verdict — did they work, by its bag and place
        (effects.py): included in an existing turn without waking the agent."""
        try:
            import effects
            return effects.recent_line(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            return ""

    def _soul_mark(self, **fields):
        """The soul's marks in soul.json (its last turn, a turn under way, the limit): the routine's instinct and autopilot
        read them to know whether the soul is there (occupation.py)."""
        if not self.soul():
            return
        try:
            import soul
            soul.mark(self.runner.data, self.id, **fields)
        except Exception:      # noqa: BLE001
            pass

    def _buildings(self, board):
        """The village's buildings as they stand now, one line: the diary keeps old news (11.10 Тихон twice told the player
        the store was unfinished, built since 20:26)."""
        vid = (board["members"].get(str(self.id)) or {}).get("village")
        v = next((x for x in board.get("villages") or [] if str(x.get("id")) == str(vid)), None) if vid else None
        if not v:
            return ""
        done = v.get("done") or {}
        parts = []
        states = {"built": "построен", "sealed": "готов", "vessels": "строится", "line": "строится", "dig": "копается"}
        for key, name in (("storehouse", "склад"), ("cellar", "погреб")):
            d = done.get(key)
            if isinstance(d, dict):
                parts.append("%s — %s" % (name, states.get(d.get("state"), d.get("state") or "есть")))
        ready, unready = [], []
        for bid, m in board["members"].items():
            if str(m.get("village")) != str(vid):
                continue
            rt = ctl.read_json(os.path.join(self.runner.data, "claudebots", str(bid), "brain", "routine.json")) or {}
            for who, rec in (rt.get("huts") or {}).items():
                if not str(who).isdigit():
                    continue
                nm = (board["members"].get(str(who)) or {}).get("name") or who
                (ready if rec.get("complete") else unready).append(nm)
        if ready:
            parts.append("дома достроены: " + ", ".join(ready))
        if unready:
            parts.append("дома не достроены: " + ", ".join(unready))
        line = ("Постройки деревни сейчас (дневник может отставать): " + "; ".join(parts)) if parts else ""
        try:
            import routine
            mine = routine.build_need_text(self.runner.data, self.id)      # its own build: what it holds of what it takes
            pb = village.projects_brief(v, me=self.id, mine=mine)          # what each open project really is (village.py)
        except Exception:      # noqa: BLE001
            pb = ""
        return (line + ("\n" if line and pb else "") + pb) if (line or pb) else ""

    def _conversation(self, seen, n=6, window=1800, since=0):
        """The last lines said to or by the bot (before this turn's events): a turn without memory does not remember the
        one before; with memory only those since its last turn (since)."""
        path = ctl.bot_path("events", self.id)
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                f.seek(max(0, size - 65536))
                tail = f.read().decode("utf-8", "replace").splitlines()[1:]
        except OSError:
            return []
        out = []
        now = time.time()
        for line in tail:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("seq") in seen or now - e.get("t", 0) > window or e.get("t", 0) <= since:
                continue
            t = time.strftime("%H:%M", time.localtime(e.get("t", now)))
            if e.get("type") == "chat" and (e.get("toBot") or e.get("fromBot")):
                how = " (лично)" if e.get("private") else "" if e.get("toBot") else " (рядом, не мне)"
                out.append("%s %s%s: %s" % (t, e.get("from", "?"), how, (e.get("text") or "")[:600]))
            elif e.get("type") == "say":
                to = " → " + e["to"] if e.get("to") else " (вслух)" if e.get("aloud") else ""
                out.append("%s я%s: %s" % (t, to, (e.get("text") or "")[:600]))
        return out[-n:]
