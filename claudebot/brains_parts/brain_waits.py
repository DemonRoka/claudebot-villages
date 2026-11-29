"""Part of brains.py (stage Д4, 28.11): waiting for people, silent elder, errands, take(), witnesses, partners.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainWaits:
    """Methods of Brain (stage Д4): waiting for people, silent elder, errands, take(), witnesses, partners. A mixin: Brain (brains.py) inherits it; no state of its own."""

    def _player_away(self, who):
        """AdminLink's fresh list of who is in the game (admin-players.json) does not have `who`; no fresh list — not away."""
        ap = ctl.read_json(os.path.join(self.runner.data, "admin-players.json")) or {}
        if time.time() - float(ap.get("ts") or 0) > 120:
            return False
        return not any(str(p.get("name") or "").casefold() == who.casefold() for p in ap.get("players") or [])

    def _waits_for(self, who, since):
        """It spoke to `who` after `since` (asked, said what it waits for) and `who` has not spoken to it after that: the
        next step is theirs (17.10 20:48 and 21:03, e187: Михаил woken twice to his open deed, twice «жду решения заказчика,
        новые приказы не отдаю»)."""
        path = getattr(self, "events", None)
        if not path:
            return False
        try:
            events, _ = ctl.read_events(path, max(0, os.path.getsize(path) - 300000))
        except OSError:
            return False
        said = heard = 0.0
        low = who.casefold()
        for e in events:
            t = float(e.get("t") or 0)
            if e.get("type") == "say" and (str(e.get("to") or "").casefold() == low
                                           or str(e.get("text") or "").casefold().startswith(low)):
                said = max(said, t)
            elif e.get("type") == "chat" and str(e.get("from") or "").casefold() == low and e.get("toBot"):
                heard = max(heard, t)
        return said > since and said > heard

    def _elder_silent(self, now):
        """The elder does not answer (17.11, решение 5: «если долго не отвечает, житель решает сам»; review item Е):
        the resident asked its village's head (a player elder, or a resident the admin made the head) a question — its own say
        to them with «?» — and after ELDER_SILENT seconds they have said nothing to it. Once per question the agent gets
        that as a fact («староста молчит N мин»), not an order: the choice is its own, it may tell the elder what it did."""
        if not self.model_on() or self.wake_at is not None or self.busy() or now - getattr(self, "silent_checked", 0) < 20:
            return
        self.silent_checked = now
        path = getattr(self, "events", None)
        marks = self.__dict__.get("asked_at") or {}      # its own questions (take): without a recent one there is nothing to read
        told = self._silent_told()
        due = {n: t for n, t in marks.items() if ELDER_SILENT <= now - t < ELDER_SILENT_MAX and round(t, 1) not in told}
        for n in [n for n, t in marks.items() if now - t >= ELDER_SILENT_MAX]:
            marks.pop(n, None)
        if not path or not due:
            return
        try:
            board = village.load(self.runner.data)
            vid = village.place_of(board, self.id)
            heads = [(h["name"], h["kind"]) for h in village.head_of(board, vid) if h["key"] != str(self.id)] if vid is not None else []
            heads = [(h, k) for h, k in heads if h.casefold() in due]
            if not heads:
                return
            events, _ = ctl.read_events(path, max(0, os.path.getsize(path) - 200000))
        except Exception:      # noqa: BLE001 — a mark, never a broken clock
            return
        mine = [str(x).casefold() for x in [self.entry.get("name")] + list(self.entry.get("aliases") or []) if x]
        for h, kind in heads:
            low = h.casefold()
            asked = None
            for e in events:
                t = float(e.get("t") or 0)
                if e.get("type") == "say" and "?" in str(e.get("text") or "") and now - t < ELDER_SILENT_MAX and (
                        low in (str(e.get("to") or "").casefold(), str(e.get("re") or "").casefold())
                        or str(e.get("text") or "").casefold().lstrip("@").startswith(low)):
                    asked = e
                elif asked is not None and e.get("type") == "chat" and str(e.get("from") or "").casefold() == low                         and t > float(asked.get("t") or 0) and (
                            e.get("toBot") or e.get("private") or e.get("tab")
                            or any(m in str(e.get("text") or "").casefold() for m in mine)):
                    asked = None            # they answered it (a line to it, private, or naming it): no silence
            if asked is None or now - float(asked["t"]) < ELDER_SILENT or round(float(asked["t"]), 1) in told:
                continue
            told.append(round(float(asked["t"]), 1))
            self._silent_save(told)
            away = kind == "player" and self._player_away(h)
            self.take({"type": "clock", "soul": "elder-silent", "t": now,
                       "msg": "[староста молчит] %s не ответил(а) уже %d мин на твой вопрос «%s»%s. Решение за тобой: что сделал "
                              "бы игрок на твоём месте — то и делай; сделанное можно сказать ему одной строкой." % (
                                  h, (now - float(asked["t"])) // 60, " ".join(str(asked.get("text") or "").split())[:120],
                                  " (его нет в игре)" if away else "")})
            return

    def _elder_waits(self, now):
        """_elder_silent's sibling, for a wait with no question (22.11, audit 5.4: «медь без слова старосты не трогаю…
        жду слова старосты» a day after the elder's «решайте сами»): its memory or its last turns wait for the elder, and
        the elder has said «decide yourselves» or is out of the game for memrules.ELDER_AWAY_H. One wake an episode, and
        none when a turn has told it already."""
        if not self.model_on() or self.wake_at is not None or self.busy() or now - getattr(self, "waits_checked", 0) < ELDER_WAITS_EVERY:
            return
        self.waits_checked = now
        import memrules
        msg = memrules.wake(self.runner.data, self.id, now)
        if msg:
            self.take({"type": "clock", "soul": "elder-silent", "t": now, "msg": msg})

    def _silent_told(self):
        """The questions already reported as unanswered (their times), kept in brain/silent-told.json: a restart of the service
        does not tell the agent the same silence again."""
        told = self.__dict__.get("silent_told")
        if told is None:
            raw = ctl.read_json(os.path.join(self.dir, "silent-told.json"))
            told = self.silent_told = [float(x) for x in raw if isinstance(x, (int, float))][-20:] if isinstance(raw, list) else []
        return told

    def _silent_save(self, told):
        del told[:-20]
        try:
            jsonio.write(os.path.join(self.dir, "silent-told.json"), told, ensure_ascii=True)
        except OSError:
            pass

    def _errand_end(self, now):
        """The errand of a hand (courier.json assigned_until: the tunnel for so many hours) ran out: once,
        the agent hears it — the work stands now (13.10 Клод's ran out at 00:33, and at 11:02 he still told the player
        «проходку копает распорядок»; the player: «уже 2 дня не работаешь над прокладыванием туннеля»)."""
        if not self.model_on():
            return
        raw = ctl.read_json(os.path.join(self.runner.data, "claudebots", str(self.id), "courier.json"))
        until = raw.get("assigned_until") if isinstance(raw, dict) and raw.get("work") else None
        if not isinstance(until, (int, float)) or isinstance(until, bool) or until > now or now - until > 7200:
            return
        if raw.get("road_help"):
            import roadcarry                # the road errand holds till the road is done: nothing ran out
            if roadcarry.active(village.load(self.runner.data), raw["road_help"]):
                return
        if self.__dict__.get("errand_told") == until:
            return
        self.errand_told = until
        try:
            import handles_trade
            where = handles_trade._tunnel_line(raw, self.id, full=False)
        except Exception:      # noqa: BLE001
            where = "проходка %s" % raw.get("work")
        self.take({"type": "routine", "t": now,
                   "msg": "[поручение] кончилось в %s: %s — теперь эту работу никто не делает. Продлить — ниточка «поручение "
                          "%s <часов>»; нет — скажи игроку честно, что работа стоит." % (
                              time.strftime("%H:%M", time.localtime(until)), where, "пол" if raw.get("road") else "тоннель")})

    def _meet(self, s, now):
        """A player comes up to the villager after a long while away (40 min out of 24 m): it greets him as a neighbour
        would — what it is busy with, what is new, what it would ask (11.10: «не болванчики»). Only the
        villager nearest to him, one turn per meeting."""
        seen = getattr(self, "met_seen", None)
        if seen is None:
            # (the panel just started: who stands near now is no news — the panel restarts often)
            self.met_seen = {p.get("name"): now for p in s.get("players") or [] if float(p.get("dist") or 999) <= 24}
            return
        for p in s.get("players") or []:
            name, d = p.get("name"), float(p.get("dist") or 999)
            if not name or d > 24:
                continue
            away = now - seen.get(name, 0)
            seen[name] = now
            if d > 12 or away < 2400 or not self._nearest_to(p):
                continue
            if self.soul():                 # a moment, not a script: what to do with it is the soul's own
                self.take({"type": "clock", "soul": "meet", "t": now,
                           "msg": "[встреча] Подошёл %s — давно не виделись (%s)." % (
                               name, "часа два, не меньше" if away > 7200 else "с час")})
                continue
            self.take({"type": "clock", "t": now,
                       "msg": "к тебе подошёл %s (в %d м), давно не виделись. Поздоровайся по-своему, как сосед: коротко "
                              "скажи, чем занят или что нового у тебя и в деревне, можешь о чём-то попросить или "
                              "предложить (say — услышит он)." % (name, d)})

    def _awaited(self, now, e=None):
        """What the resident waits for (`ждать`, waitfor.py): when it happened or the time ran out, one event that wakes
        a turn. Looked at by the clock (each 10 s) and at once on what may end it (take: a line, a work's «ready»)."""
        data = getattr(getattr(self, "runner", None), "data", None)
        bid = getattr(self, "id", None)
        if not data or bid is None:
            return                          # (a brain half-built, as in tests)
        try:
            import waitfor
            got = waitfor.check(data, bid, now, e)
        except Exception as ex:      # noqa: BLE001 — the wait's check must never stop the brain
            self.error = "waitfor: %s" % ex
            return
        if got:
            self.take(got)

    def _waiting_line(self):
        """«Ждёшь: …» while a wait is on (waitfor.py), else ""."""
        try:
            import waitfor
            return waitfor.line(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            return ""

    def _nearest_to(self, p):
        """Whether this bot is the villager nearest to the player p (the others leave the greeting to it)."""
        mine = float(p.get("dist") or 999)
        for b in self.runner.entries:
            if b["id"] == self.id or b.get("brain") != "agent":
                continue
            st = ctl.read_json(os.path.join(self.runner.data, *b["state"].split("/"))) or {}
            for q in st.get("players") or []:
                if q.get("name") == p.get("name") and float(q.get("dist") or 999) < mine:
                    return False
        return True

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def _stopped(self):
        flag = getattr(self.runner, "stop_flag", None)
        return bool(flag is not None and flag.is_set())

    def model_on(self):
        """The small model is woken only for a bot whose brain is "agent"; a session-brained villager only has its routine."""
        return self.entry.get("brain") == "agent"

    def take(self, e):
        import internalroles
        if internalroles.notice(e):
            e = dict(e, type="internal", internal=True, toBot=False)
        kind = e.get("type")
        state = e.get("state")
        if kind == "chat" and isinstance(e.get("pos"), list) and "herePos" not in e:
            # Where the hearer stood (the speaker's place is in the event): the words say which way the speaker is, as
            # the game's map shows a player the others (21.10 lab: Будимир 511 m off thought he was nearly at Марфа's).
            try:
                b = (ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}).get("bot") or {}
                if b.get("pos"):
                    e["herePos"] = [round(float(v), 1) for v in b["pos"][:3]]
            except Exception:      # noqa: BLE001
                pass
        if kind == "task" and e.get("do") == "seq" and state in ("done", "failed") and str(e.get("msg") or "").startswith("иду: "):
            try:                            # a walk by a route: its count (routes.py), for the list and the overseer
                import routes
                msg = str(e.get("msg") or "")
                r = next((r for r in routes.load(self.runner.data) if "«%s»" % r.get("name") in msg[:300]
                          or msg[5:].startswith(str(r.get("name")))), None)
                if r is not None:
                    routes.mark(self.runner.data, r["name"], state == "done" and "FAILED" not in msg, msg)
            except Exception:      # noqa: BLE001
                pass
        if kind == "chat" and not e.get("fromBot") and re.search(r"торф|peat", str(e.get("text") or ""), re.I):
            try:                            # a player spoke of peat within hearing: «no peat in sight» is looked at anew
                routine.peat_shown_mark(self.runner.data, self.id)
            except Exception:      # noqa: BLE001
                pass
        if not self.model_on():
            # The session reads its bot's events itself; what only the routine or the character would tell an agent is
            # kept for it in asks.jsonl.
            if kind in ("routine", "mind", "clock", "tree", "occupation", "social", "hunger", "internal"):
                try:
                    with open(os.path.join(self.dir, "asks.jsonl"), "a", encoding="utf-8") as f:
                        f.write(json.dumps(e, ensure_ascii=False) + "\n")
                except OSError:
                    pass
            return
        if kind == "task" and state in ("started", "progress", "accepted"):
            return
        if kind == "task" and str(e.get("id", "")).startswith("m"):
            return                  # the character's own gestures (mind.py: chitchat): not news
        self._deed_check(e)
        if kind == "chat" and not e.get("fromBot") and not to_overseer(self.runner.data, e):
            self._elder_all(e)              # the elder's line with no name: for the whole village near them (11.11)
            self._elder_unload(e)           # «жители, освободите сумки»: the routine's unload for all, no agent woken (e170)
            self._note_heard(e)             # whom the player's line was for: the hard guard of errands «от=» (errandguard.py)
        if kind in ("chat", "internal"):    # the elder's «решайте сами» / «без меня не …», their own or relayed (memrules.py)
            try:
                import memrules
                memrules.note_event(self.runner.data, self.id, e)
            except Exception as ex:      # noqa: BLE001 — the event is news whatever becomes of the note
                self.error = "memrules: %s" % ex
        if kind == "chat" and e.get("fromBot") and e.get("aloud") and e.get("toBot"):
            self._called_other(e)           # «PlayerA, миска … от Луки»: for PlayerA, Лука only named in it (e57)
        if kind == "task" and state == "ok" and str(e.get("id", "")).startswith("a"):
            if e.get("do") in QUERIES and str(e.get("id", "")) not in self._seen():
                # A question it did not wait for (or whose answer came after its turn): kept for its next turn, wakes none
                # (12.10 Михаил's «find anvil» went by unseen; _prompt drops it if bot.py saw it after all).
                self.buffer.append(e)
                del self.buffer[:-60]
                return
            if not (e.get("do") == "say" and "nobody" in str(e.get("msg") or "")):
                return              # answers to the agent's own quick orders: it waited for them
            # (but a say nobody heard, said aloud with no one within 16 m, is news for its next turn: tell reaches anyone)
        if kind == "task" and str(e.get("id", "")) in self._seen():
            return                  # what the agent read itself (a skill's question to the mod): not news
        if kind == "chat" and (e.get("look") or e.get("lookBlock") or e.get("lookEntity")) and self.soul():
            try:                            # where the speaker looks: «вот это», «сюда» — at=взгляд (scene.py)
                import scene
                scene.note_look(self.runner.data, self.id, e)
            except Exception:      # noqa: BLE001
                pass
        if kind == "notice" and not self.soul():
            if e.get("village") or e.get("witness") or e.get("what") == "store_look" or e.get("household"):
                # (or what it witnessed: a neighbour's death, a blow, a deed at a store — Witness.cs; context, no turn)
                # (or the household's news: a ripe field, the pen, the storm — Household.cs)
                # a player's block in its own village (StoreJournal.cs): every resident hears of it — context, no turn
                self.buffer.append(e)
                del self.buffer[:-60]
            return                          # the body's noticing is for a soul; the old agent has its own wakes
        if kind == "say" and (e.get("to") or e.get("re")):
            if not hasattr(self, "said_to"):
                self.said_to = {}
            self.said_to[e.get("to") or e.get("re")] = time.time()     # (an answer to it without a question wakes no turn)
            if "?" in str(e.get("text") or ""):                        # a question: _elder_silent looks only after one (17.11)
                self.__dict__.setdefault("asked_at", {})[str(e.get("to") or e.get("re")).casefold()] = float(e.get("t") or time.time())
        if kind == "chat" and e.get("fromBot") and not e.get("toBot") and self._named_aloud(e):
            # A neighbour said it aloud near and called this bot by its name (a talk by the fire, «Тихон, …»): said to it
            # (11.10, Ждана's social layer; the mod since Manager.BotSaidAloud marks it so itself).
            e["toBot"], e["why"] = True, "name"
        if (kind == "chat" and e.get("why") == "place" and not e.get("fromBot") and not self._named_aloud(dict(e, private=False))
                and self._names_neighbour(e)):
            # A player's line in the place's chat that calls another resident by name («Михаил, как дела?»): context for
            # the rest, no turn (12.10: such lines woke Аве 21 times in four hours only to decide to keep silent).
            self.buffer.append(e)
            del self.buffer[:-60]
            return
        if kind == "chat" and e.get("why") == "place" and e.get("fromBot") and not self._named_aloud(dict(e, private=False)):
            # A neighbour's announcement in the place's chat (12.10): every resident gets it «to bot» — read as context,
            # it wakes no turn unless it calls this bot by name (else the residents would wake one another in a chain).
            self.buffer.append(e)
            del self.buffer[:-60]
            return
        if kind == "chat" and e.get("fromBot") and not e.get("toBot"):
            return                  # another bot's words overheard near it, said to someone else: not news (context in _conversation)
        self.buffer.append(e)
        del self.buffer[:-60]
        woke = self.triggers(e)
        if woke and kind != "clock" and getattr(self, "_chain", None) is not None:
            self._chain.real()              # (the pilot's «задумался» is over: something really happened)
        quiet = self._elder_quiet(e) if woke else 0
        if quiet:
            # a long word of the elder, line by line (elderplan.py): the turn comes when they have stopped, every line more
            # pushes it back — and takes the whole word at once
            self.wake_at = time.time() + quiet
        elif woke and self.wake_at is None:
            self.wake_at = time.time() + DEBOUNCE + self._maybe_wait(e)
        if (kind == "chat" and e.get("toBot")) or (kind == "occupation" and e.get("status") == "unparked") or (
                kind == "notice" and e.get("what") == "ready"):
            # What may be the thing it waits for: looked at now, so «[дождался]» goes with this event in one turn (and
            # wakes one where the event alone would not: a neighbour's short answer, the very word waited for)
            self._awaited(time.time(), e)

    def _deed_check(self, e):
        """The checker by the facts (deedcheck.py): a request said to it sets a
        checkable deed («переплавь всё серебро», «отдай мне мясо»); its own order's end checks the open ones against the
        bag and the events — not done, the facts go to its next turn (22.10 12:46 Михаил crushed one sort of the silver
        ore and had 30 more of three sorts in his bag)."""
        try:
            import deedcheck
            if e.get("type") in ("bot", "task", "gift"):
                try:                        # hand-overs and what became of them, for its turn (handlog.py, e179; a gift — a price list's pay too)
                    import handlog
                    handlog.note(self.runner.data, self.id, e)
                except Exception:      # noqa: BLE001
                    pass
            if e.get("type") == "chat" and e.get("toBot") and not e.get("handled") and e.get("text"):
                deedcheck.capture(self.runner.data, self.id, str(e.get("text")), e.get("from"),
                                  src="житель" if e.get("fromBot") else "игрок", why=e.get("why"), private=bool(e.get("private")))
                if not e.get("fromBot"):
                    try:                    # a thing a player gave for an errand («посади корни») is kept for it (errandhold.py)
                        import errandhold
                        errandhold.note(self.runner.data, self.id, e.get("from"), str(e.get("text")), why=e.get("why"))
                    except Exception:      # noqa: BLE001
                        pass
            elif e.get("type") == "bot":
                import deathloot            # its death's news: where its things lie and for how long
                verdict = deathloot.news(self.runner.data, self.id, e)
                if verdict:
                    e["verdict"] = verdict
            elif e.get("type") == "task":
                try:
                    import passledger       # who gave whom what: sticks and boards are not passed round the ring (e72)
                    passledger.note(self.runner.data, self.id, e)
                except Exception:      # noqa: BLE001
                    pass
                import handover             # putting away that put nothing is no «done», a failed lighting no fire
                verdict = handover.verdict(self.runner.data, self.id, e)
                if verdict:
                    e["verdict"] = verdict
                try:
                    import errandhold       # the planting done: what it planted is no longer kept for it
                    errandhold.release_on(self.runner.data, self.id, e)
                except Exception:      # noqa: BLE001
                    pass
                ev = deedcheck.after_order(self.runner.data, self.id, e)
                if ev:
                    self.take(ev)
        except Exception as ex:      # noqa: BLE001 — the check must never stop the brain
            self.error = "deed: %s" % ex

    def _commune(self):
        """It lives in a village where everything is common (commune.py)."""
        try:
            import commune
            return commune.member_vid(self.runner.data, self.id) is not None
        except Exception:      # noqa: BLE001
            return False

    def _witness_wakes(self, e, now):
        """A witness notice seen (Witness.cs) that wakes the soul at once, past the notices' interval: a death; an attack
        (repeated blows) once a minute for a pair of victim and striker (FlushHurt tells it every 5 s while it lasts);
        a store seen from outside never (only «rummaged there», a background memory — the user's scheme 21.11).
        The rest wait as ever."""
        what = e.get("what")
        if what == "death":
            return True
        if what == "hit":
            if not e.get("repeated"):
                return False
            pair = (str(e.get("bot") or e.get("who") or ""), str(e.get("by") or "?"))
            told = self.__dict__.setdefault("witness_hits", {})
            if now - told.get(pair, 0) < WITNESS_HIT_GAP:
                return False
            told[pair] = now
            if len(told) > 50:
                for k in [k for k, t in told.items() if now - t > WITNESS_HIT_GAP]:
                    told.pop(k, None)
            return True
        return False

    def _work_layer(self):
        """The resident lives under the work layer (worklayer.py): looked up at most once a minute."""
        now = time.time()
        if now - getattr(self, "_wl_at", 0) > 60:
            self._wl_at = now
            try:
                import worklayer
                self._wl_on = worklayer.on_for_bot(self.runner.data, self.id)
            except Exception:      # noqa: BLE001
                self._wl_on = False
        return bool(getattr(self, "_wl_on", False))

    def _bot_line_wakes(self, e, now):
        """Under the work layer a neighbour's line wakes a turn when it asks (a question, a request) or opens a talk (none
        from that speaker for BOT_TALK_NEW); thanks and «вот, держи» chains are news for the next turn (17.11 stand: half
        the turns were «спасибо» — «не за что»)."""
        text = str(e.get("text") or "")
        last = self.__dict__.setdefault("bot_lines_at", {})
        last[e.get("from")] = now
        return "?" in text or bool(BOT_ASKS.search(text))

    def _routine_moved(self, e):
        """The routine's own order that took things into the bag or spent them from it (fed a trough, took feed from a
        crate, stored, crafted): a context line for the agent's next turn, waking none. 18.10 e277: the routine fed the
        11 hay Аве's agent had just made, the agent never saw it, then searched the bag, the ground and the crate for
        «the lost sheaves», and stored back as its own the 16 the routine took for the trough."""
        if not self.model_on() or e.get("state") != "done":
            return
        msg = re.split(r"[;.] in hand ", str(e.get("msg") or ""))[0]      # (the bag's list after it: its status shows it)
        parts = [p for p in msg.split(" | ") if self.ROUTINE_MOVED.search(p)]
        if not parts:
            return
        label = (msg.split(":")[0][:40] + ": ") if e.get("do") == "seq" and len(parts) < len(msg.split(" | ")) else ""
        job = getattr(self, "_routine_job", None) or {}
        if not label and str(job.get("id")) == str(e.get("id")) and str(job.get("key") or "").startswith("give-"):
            # A give by the village's board of asks (routine.gives): whose ask, and that the body gave it, not the agent
            # (24.11 «Тест-100» e20: Велена saw «тело по занятию (give): gave Любава 3 stick» and «ушли сами, без моего приказа»)
            label = "по заявке соседа на доске деревни — твоё тело отдало само то, что твоим делам не нужно: "
        who = "тело по занятию" if self.soul() else "распорядок сам, не ты"     # (the soul's routine works only its choice)
        if self._commune():
            # Everything common in its village (commune.py, «Брод» №24): what the work took or gave is for the work — no
            # «тело само, я не приказывал», no account of whose it was (31.10 the residents argued it for hours).
            who = "для дела, в деревне всё общее"
        line = {"type": "routine", "t": e.get("t") or time.time(), "moved": True,
                "msg": "%s (%s): %s%s" % (who, e.get("do"), label, " | ".join(parts)[:220])}
        moved = [b for b in self.buffer if b.get("moved")]
        drop = {id(b) for b in moved[:-3]}           # the last few: context, not a flood of the routine's chores
        self.buffer = [b for b in self.buffer if id(b) not in drop] + [line]
        del self.buffer[:-60]

    def _routine_shown(self, e):
        """Whether _routine_moved puts this end of a routine order before the agent (it said what it moved)."""
        if e.get("state") != "done":
            return False
        msg = re.split(r"[;.] in hand ", str(e.get("msg") or ""))[0]
        return any(self.ROUTINE_MOVED.search(p) for p in msg.split(" | "))

    def _bag_watch(self, e):
        """The bag as the mod's words show it («…; bag: …»), event by event: what the end of a body's own order (the routine)
        took out of it and its words hide — the agent is told in its next turn, with where it went (bagwatch.py; 24.11
        «Тест-100» e6: the yard laid Отрада's stick just handed over, «placed 0 of 1» — «палки в сумке нет»; e13: Велимир's
        11 bushmeat left in his fire by a roast cut off — «мясо из сумки пропало, и в журнале его нет»)."""
        import bagwatch
        msg = str(e.get("msg") or "")
        mine = routine.Routine.owns(e) and e.get("type") == "task"
        label = msg.split(":")[0][:40] if e.get("do") == "seq" and ":" in msg else ""
        last = getattr(self, "_bag_seen", None)
        seen = bagwatch.parse(msg)
        if seen is None:
            if last and "gave " in msg and e.get("state") in ("done", "ok"):
                self._bag_seen = (last[0], bagwatch.after_give(last[1], msg))
            if mine and e.get("state") in ("stopped", "failed") and bagwatch.LEFT_RX.search(msg):
                self._bag_said(bagwatch.line({}, msg, label), e)
            return
        bag, hands = seen
        t = float(e.get("t") or time.time())
        if mine and last and e.get("state") in ("done", "failed", "stopped") and t - last[0] < bagwatch.FRESH \
                and not self._routine_shown(e):
            gone = bagwatch.lost(bagwatch.after_give(last[1], msg), bag, hands)
            self._bag_said(bagwatch.line(gone, msg, label), e)
        if last and e.get("type") == "task" and bagwatch.owner_order(e) and t - last[0] < bagwatch.FRESH:
            # What the resident's own order brought into the bag: its own on purpose, not «spare» for the body's gives
            # (24.11 «Тест-100» e20: Нечай cut 18 cattail tops for his basket, and 12 min later the room in his bag gave
            # them to Велимира — «рогоз мой тебе ушёл сам … мне он нужен на короб»)
            bagwatch.note_gathered(self.runner.data, self.id, bagwatch.gained(bagwatch.after_give(last[1], msg), bag), t)
        self._bag_seen = (t, bag)

    def _bag_said(self, text, e):
        if not text or not self.model_on():
            return
        who = "тело по занятию" if self.soul() else "распорядок сам, не ты"
        line = {"type": "routine", "t": e.get("t") or time.time(), "moved": True,
                "msg": "%s (%s): %s" % (who, e.get("do"), text[:300])}
        moved = [b for b in self.buffer if b.get("moved")]
        drop = {id(b) for b in moved[:-3]}
        self.buffer = [b for b in self.buffer if id(b) not in drop] + [line]
        del self.buffer[:-60]

    def _names_neighbour(self, e):
        """Whether a line calls another bot of the list by its name (any case) among its first words."""
        words = re.findall(r"[а-яёa-z]+", str(e.get("text") or "").lower())[:4]
        for b in self.runner.entries:
            name = str(b.get("name") or "").lower()
            if b["id"] == self.id or len(name) < 3:
                continue
            stem = name[:-1] if name[-1:] in "аяьй" else name
            if any(w.startswith(stem) and len(w) <= len(name) + 2 for w in words):
                return True
        return False

    def _named_aloud(self, e):
        """A bot's line heard aloud that names this bot in any case (Ждана, Ждане, Ждану; Тихон, Тихону) among its first
        words, as mind.Mind._named_in does."""
        if e.get("private"):
            return False
        name = str(self.entry.get("name") or "").lower()
        if not name:
            return False
        stem = name[:-1] if name[-1:] in "аяьй" else name
        words = re.findall(r"[а-яёa-z]+", str(e.get("text") or "").lower())[:4]
        return any(w.startswith(stem) and len(w) <= len(name) + 2 for w in words)

    def _maybe_wait(self, e):
        """A player's line without a name (why «maybe») reaches every bot near: 10.10 «Кто у нас строитель?» got three
        answers, and Ждана owned up to Тихон's slip. The bot at the line of work the line is about goes first, else the nearest;
        each next one waits MAYBE_WAIT more and sees in its turn what was answered already (_answered)."""
        if e.get("type") == "clock":
            if e.get("soul") == "awaited" and e.get("wait") != "morning":
                return 0                    # what it waited for is its own moment, no mark of the day
            # The marks of the day wake every villager at the same game minute: one after another (20 s apart by id), so
            # each sees in its turn what the others said (12.10 at 19:00 three greeted the player within a second).
            return 20 * (int(self.id) % 8)
        if e.get("type") != "chat" or e.get("why") not in ("maybe", "group", "place") or e.get("fromBot"):
            return 0
        text = (e.get("text") or "").lower()
        sp = e.get("pos") or [0, 0, 0]
        board = village.load(self.runner.data)
        rank = []
        for b in self.runner.entries:
            if b.get("brain") != "agent":
                continue
            st = ctl.read_json(os.path.join(self.runner.data, *b["state"].split("/"))) or {}
            pos = (st.get("bot") or {}).get("pos")
            # «Всем …» reaches every bot in the world: all of them in the queue (12.10 the village, 7 km from the player,
            # was out of it — no wait — and four answered «всем отдыхать» within a second).
            if e.get("why") == "place":
                # a line in the chat of a place (12.10): only that place's residents are in the queue, wherever they are
                vid = village.place_of(board, b["id"])
                if ("base" if vid is None else str(vid)) != str(e.get("place")):
                    continue
                pos = pos or sp
            elif not pos or (e.get("why") != "group" and abs(pos[0] - sp[0]) + abs(pos[-1] - sp[-1]) > 128):
                continue
            import worklines
            mine = worklines.about(text, worklines.line_of(self.runner.data, b["id"],
                                                           member=board["members"].get(str(b["id"])) or {}))
            rank.append((not mine, abs(pos[0] - sp[0]) + abs(pos[-1] - sp[-1]), b["id"]))
        rank.sort()
        k = next((i for i, r in enumerate(rank) if r[2] == self.id), len(rank))
        return MAYBE_WAIT * k

    def _answered(self, batch):
        """What other bots already said to the speakers of this turn's «maybe» lines (since the line)."""
        lines = [e for e in batch if e.get("type") == "chat" and e.get("why") in ("maybe", "group", "place") and not e.get("fromBot")]
        if not lines:
            return []
        out = []
        for b in self.runner.entries:
            if b["id"] == self.id or b.get("brain") not in ("agent", "session"):
                continue
            try:
                path = os.path.join(self.runner.data, *b["events"].split("/"))
                with open(path, "rb") as f:
                    f.seek(max(0, os.path.getsize(path) - 32768))
                    tail = f.read().decode("utf-8", "replace").splitlines()[1:]
            except (OSError, KeyError):
                continue
            for line in tail:
                try:
                    s = json.loads(line)
                except ValueError:
                    continue
                if s.get("type") != "say":
                    continue
                for e in lines:
                    if s.get("t", 0) >= e.get("t", 0) and (s.get("re") == e.get("from") or (e.get("from") or "?") in (s.get("text") or "")[:40]):
                        out.append("%s: %s" % (b.get("name"), (s.get("text") or "")[:160]))
                        break
        return out[-4:]

    def _partners(self, batch):
        """Whom the players of this turn's lines (not naming this bot) were talking with just before: another bot that
        answered them in the 150 s before the line (12.10: «если я говорю с одним жителем и отвечаю ему,
        остальные должны держать контекст разговора и сами решать, нужно ли вообще отвечать»)."""
        lines = [e for e in batch if e.get("type") == "chat" and not e.get("fromBot")
                 and e.get("why") not in ("name", "tab", "talk", "panel", "look", "asked")]
        if not lines:
            return []
        last = {}
        for b in self.runner.entries:
            if b["id"] == self.id or b.get("brain") not in ("agent", "session"):
                continue
            try:
                path = os.path.join(self.runner.data, *b["events"].split("/"))
                with open(path, "rb") as f:
                    f.seek(max(0, os.path.getsize(path) - 32768))
                    tail = f.read().decode("utf-8", "replace").splitlines()[1:]
            except (OSError, KeyError):
                continue
            for line in tail:
                try:
                    s = json.loads(line)
                except ValueError:
                    continue
                if s.get("type") != "say":
                    continue
                who = s.get("re") or s.get("to")
                for e in lines:
                    if who == e.get("from") and e.get("t", 0) - 150 <= s.get("t", 0) <= e.get("t", 0):
                        if s.get("t", 0) > last.get(who, (0, ""))[0]:
                            last[who] = (s.get("t", 0), b.get("name"))
        now = time.time()
        return ["%s сейчас разговаривает с ботом %s (тот ответил ему %d с назад): строка без твоего имени, скорее всего, "
                "продолжает тот разговор — промолчи, если она не про тебя и не про твою работу." % (p, n, max(0, now - t))
                for p, (t, n) in last.items()]
