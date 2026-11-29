"""Part of brains.py (stage Д4, 28.11): a turn: names heard, _turn, status.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainTurn:
    """Methods of Brain (stage Д4): a turn: names heard, _turn, status. A mixin: Brain (brains.py) inherits it; no state of its own."""

    def _loose_all(self, text):
        """The mod called everyone only by a first «все» — which is also «всё» («все иди» = «всё, иди», 12.11 e14)."""
        words = re.findall(r"[а-яёa-z]+", str(text or "").lower().replace("ё", "е"))
        return bool(words) and words[0] == "все" and not any(w in ELDER_ALL_WORDS for w in words)

    def _looked_at(self, e):
        """The id of the resident the speaker looks at (the mod's lookEntity), or None."""
        ent = e.get("lookEntity") if isinstance(e.get("lookEntity"), dict) else None
        if not ent or ent.get("bot") is None:
            return None
        try:
            bot = int(ent["bot"])
        except (TypeError, ValueError):
            return None
        return bot if any(str(b.get("id")) == str(bot) for b in self.runner.entries) else None

    def _names_of(self, ids):
        return ", ".join(str(b.get("name")) for b in self.runner.entries if b.get("id") in ids or str(b.get("id")) in
                         {str(i) for i in ids}) or "?"

    def elder_turn(self, batch):
        """The elder spoke in this turn, or within ELDER_HOLD: its orders go before the routine's deed (11.11,
        the test of Демонград: «сейчас распорядок меня занял» — Лютобор's shovel for the elder waited for the routine's
        tree seeds, Злата's vessels for its hay to Данила; bot.py held them back, the elder's word being turns before)."""
        if any(e.get("elder") and e.get("toBot") for e in batch):
            return True
        return time.time() - getattr(self, "elder_word_at", 0) < ELDER_HOLD

    def _turn(self, batch):
        t0 = time.time()
        self._mark_elder(batch)
        self._elder_errand(batch)
        self._elder_gather(batch)
        self._elder_level(batch)
        self._elder_kiln(batch)
        rec = {"t": round(t0, 1), "events": len(batch), "trigger": [ctl.format_event(e) for e in batch][-3:]}
        memory, persona, env = False, None, None
        soul_mode = self.soul()
        player = self.player()      # (the pilot «жители как игроки»: a longer turn, its run of turns watched)
        steps = MAX_AGENT_STEPS
        if player:
            import playermode
            steps = playermode.STEPS
            rec["player"] = True
        if soul_mode:
            rec["soul"] = True
            self._soul_mark(turnBusy=True, turnAt=round(t0, 1))
        try:
            persona = self._write_persona()
            model = self.entry.get("model") or DEFAULT_MODEL
            import claude_accounts
            acct = claude_accounts.active(self.runner.data)["name"]
            env = claude_accounts.env(self.runner.data, clean_env())       # the active Claude profile (subscription)
            memory = self._memory_on()
            sess = self._session() if memory else None
            # The admin cleaned its memory (brain/memory-renew; 14.10 the stores' old «full, does not take, do not repeat»):
            # a new session from memory.md as it lies — a squeeze would write the old beliefs back from the session.
            renew = os.path.join(self.dir, "memory-renew")
            if os.path.exists(renew):
                if sess:
                    self.mem["session"] = None
                    self._save_mem()
                    sess = None
                    rec["memory"] = "renewed"
                try:
                    os.remove(renew)
                except OSError:
                    pass
            if sess and (sess.get("persona") != self.persona_sig or sess.get("model") != model):
                # Its instructions or its model changed: the CLI keeps a session's system prompt as it was at its start, so
                # the memory is squeezed and the turn starts a new session with the new ones.
                self._squeeze(sess, persona, env)
                sess = None
            build = self._soul_prompt if soul_mode else self._prompt
            # The prompt is a snapshot of the stores and the bags too (stocks.read_cache, as a poll): 24.11 the 100-resident
            # test, a sample of the service — 70 % of its one core in stocks._load, mostly in turns' prompts, each holdings()
            # and reserved() of a prompt re-reading all 100 bodies' state.json and routine.json; polls stood 15–35 s.
            with _read_cache():
                prompt = transient_retry(build, batch, {"sent": sess.get("sent") or {}, "since": sess.get("lastAt") or 0}
                                         if sess else None)
            new_session = None
            if memory and not sess:
                new_session = str(uuid.uuid4())
                block = self._memory_block()
                prompt = (block + "\n" + prompt) if block else prompt
            # A player spoke to the bot (or paid, or gave a thing) in this turn: its orders may cut the routine's work short
            # (bot.py holds them back otherwise).
            if any((e.get("type") == "chat" and e.get("toBot") and not e.get("fromBot")) or e.get("type") in ("deal", "gift")
                   for e in batch) or self.elder_turn(batch):
                env["CLAUDEBOT_PLAYER_TURN"] = "1"
            elif self.talk_only(batch) and not soul_mode and not player:     # (a soul's body is its own even when a neighbour speaks)
                # Only a neighbour's words woke it: a talk, the body stays at its work (bot.py refuses its orders now).
                env["CLAUDEBOT_TALK_TURN"] = "1"
                prompt = ("[разговор] Тебя разбудили только слова соседа. Ответь ему коротко словами (или промолчи, если "
                          "ответа не нужно); работу тела ведёт распорядок — приказы телу в этом ходе не отдаются.\n" + prompt)
            import mechanical_orders
            try:
                holds = transient_retry(mechanical_orders.holds_body, self.runner.data, self.id)
            except OSError:          # the journal stays shut: the turn goes on without the note (words and orders as usual)
                holds = False
            if holds:
                # The code's worker carries a commission with the body (_poll): words only, its orders wait for the end.
                env["CLAUDEBOT_MECH_TURN"] = "1"
                prompt = ("[заказ] Тело ведёт заказ кода (строка «Дело» — какой и сколько осталось). Отвечай словами; "
                          "приказы телу до конца заказа не отдаются.\n" + prompt)
            refused = self.mem.pop("denied", None)
            if refused:
                prompt = ("[приказы] Прошлая команда не прошла: «%s». Команды телу — ровно `python bot.py <команда>` (ты уже в "
                          "своей папке), без пути к файлу и без cd; так они проходят. Повтори нужное так.\n"
                          % refused_words(refused)) + prompt
            if self.mem.pop("capped", None):
                # Its last turn used all its steps (14.11 e69: 5-8 recipe/`дело расчёт` lookups, then a command the cap cut
                # off): said once, the lookups cut — not the cap raised (every step reads the whole session again).
                prompt = ("[лимит] Прошлый ход ты потратил на справки и уткнулся в лимит шагов (%d). В ходе — не больше %d "
                          "команд: сначала то, что решает дело (приказ, ответ), потом, если остались шаги, справки; один рецепт "
                          "и один расчёт на вещь, повторять не надо.\n" % (steps, steps - 2)) + prompt
            # The last line said to it came in the chat of its place (12.10: «если я пишу в деревне — чтобы и
            # отвечали в деревне»): a plain say goes there (bot.py), as an answer in the general chat goes to the general.
            said = [e for e in batch if e.get("type") == "chat" and e.get("toBot") and not e.get("fromBot")]
            if said and (said[-1].get("why") == "place" or said[-1].get("place") is not None):
                env["CLAUDEBOT_PLACE_TURN"] = "1"
                env["CLAUDEBOT_PLACE_KEY"] = str(said[-1].get("place") or "")
            out = self._run(self._cmd(model, persona, steps, session=new_session, resume=sess and sess["id"]),
                            prompt, env)
            text = str(out.get("result") or "")
            if sess and out.get("is_error") and "conversation found" in text.lower():
                # its session is gone (the CLI's files cleared): a new one from its squeezed memory
                sess, new_session = None, str(uuid.uuid4())
                block = self._memory_block()
                prompt = ((block + "\n") if block else "") + build(batch)
                out = self._run(self._cmd(model, persona, steps, session=new_session), prompt, env)
                text = str(out.get("result") or "")
            sid = sess["id"] if sess else new_session
            if memory and sid and out.get("session_id") == sid:
                s = sess or {"id": sid, "at": round(t0, 1), "turns": 0, "persona": self.persona_sig, "model": model, "sent": {}}
                self._turn_cost(out, s)
                s["turns"] = s.get("turns", 0) + 1
                s["lastAt"] = round(t0, 1)
                s["ctx"] = self._context_of(out)
                if not out.get("is_error"):
                    s["sent"] = dict(s.get("sent") or {}, **(getattr(self, "prompt_sent", None) or {}))
                self.mem["session"] = s
                rec.update(ctx=s["ctx"], sessionTurns=s["turns"])
            rec["promptChars"] = len(prompt)
            usage = out.get("usage") or {}
            if usage:
                rec["tokens"] = {k: usage.get(k) for k in ("input_tokens", "cache_read_input_tokens",
                                                           "cache_creation_input_tokens", "output_tokens")}
            self.mem["turns"] = self.mem.get("turns", 0) + 1
            self.mem["model"] = model
            self._save_mem()
            # A turn that used all its steps is no failure (14.11 e69: ~1% of the turns, $0.004 each, its commands all done —
            # only the closing words are lost): not an error to the panel, the overseer or the failure counters.
            capped = bool(out.get("is_error")) and self.capped_run(out, text)
            if capped:
                rec["capped"] = True
                self.mem["capped"] = True
                text = "(the turn ended at the step limit)"
                self._save_mem()
            ok = not out.get("is_error") or capped
            if "Not logged in" in text:
                self.runner.login_ok = False
            rec.update(ok=ok, result=text[:600], steps=out.get("num_turns"), cost=out.get("total_cost_usd"),
                       sec=round(time.time() - t0, 1), model=model)
            if ok:
                try:                    # «я пошёл к шахте» in its answer: a walk promised, checked by the facts (e476)
                    import gocheck
                    gocheck.said(self.runner.data, self.id, text)
                except Exception:      # noqa: BLE001
                    pass
            denied = [str((d.get("tool_input") or {}).get("command") or d.get("tool_name"))[:300]
                      for d in out.get("permission_denials") or [] if isinstance(d, dict)]
            if denied:                  # commands the CLI refused (text outside quotes splits a command): what exactly
                rec["denied"] = denied
                self.mem["denied"] = denied[0]      # told in its next turn: it does not retry a refused call by itself
            self.error = None if ok else text[:300]
            reset = None if ok else limit_reset(text)
            if reset:
                # this subscription is spent until its reset: the next logged-in profile takes over at once
                nxt = claude_accounts.limited(self.runner.data, acct, reset, self.runner.claude)
                if nxt != acct:
                    reset = time.time() + 3
                    rec["account"] = "%s → %s" % (acct, nxt)
                else:                   # no other profile: every resident waits for the reset (limit_hold)
                    self.runner.limit_until = max(float(getattr(self.runner, "limit_until", 0) or 0), reset)
                self.retry_batch, self.retry_at = batch, reset
                rec["retryAt"] = time.strftime("%H:%M", time.localtime(reset))
        except subprocess.TimeoutExpired:
            rec.update(ok=False, result="the turn took longer than %d s and was stopped" % TURN_TIMEOUT, sec=TURN_TIMEOUT)
            self.error = rec["result"]
        except Exception as ex:          # noqa: BLE001
            rec.update(ok=False, result="error: %s" % ex, sec=round(time.time() - t0, 1))
            self.error = rec["result"]
        if player and rec.get("ok"):
            # The run of its turns (playermode.Chain): a turn that set the body to nothing — only words,
            # notes, looks — counts; EMPTY_PAUSE of them in a row and the clock's wakes (idle, no goal, morning) are
            # silent a while: it «задумался», whatever really happens wakes it as before.
            try:
                import playermode
                cmds = playermode.turn_commands(self.dir, t0 - 1, time.time() + 1)
                rec["deed"] = any(playermode.deed_in(c.get("cmd"), c.get("out")) for c in cmds)
                if self.chain().after_turn(cmds) == "pondering":
                    rec["ponder"] = round(self.chain().ponder_until, 1)
            except Exception as ex:      # noqa: BLE001 — the watch must never stop the brain
                self.error = "chain: %s" % ex
        self.log(rec)
        self.last = rec
        self.last_turn = self.runner.turn_at = time.time()
        if soul_mode:
            # (a turn the limit stopped: the soul is out until the reset — its instinct and autopilot may step in)
            until = self.retry_at if self.retry_batch else None
            self._soul_mark(turnBusy=False, lastTurn=round(self.last_turn, 1), ok=bool(rec.get("ok")),
                            limited=bool(until), limitedUntil=until)
        sess = self._session() if memory else None
        if sess and persona and (sess.get("ctx") or 0) >= self._memory_limit() * MEMORY_SQUEEZE_AT:
            try:                            # full: squeezed now, while the bot has nothing to say (the next turn starts fresh)
                import claude_accounts
                self._squeeze(sess, persona, claude_accounts.env(self.runner.data, clean_env()))
            except Exception as ex:      # noqa: BLE001
                self.error = "memory: %s" % ex
        self.state = "idle" if rec.get("ok") else "error"

    def _memory_status(self):
        """For the panel: how full its memory is, how many turns its session has, how often it was squeezed."""
        if not self._memory_on():
            return {"on": False}
        s = self._session() or {}
        return {"on": True, "ctx": s.get("ctx") or 0, "limit": self._memory_limit(), "turns": s.get("turns") or 0,
                "since": s.get("at"), "squeezes": self.mem.get("squeezes", 0), "squeezedAt": self.mem.get("memoryAt")}

    def _over_budget(self):
        try:
            return self.runner.budget().get("over")
        except Exception:      # noqa: BLE001 — a broken cap never stops the agents
            return None

    def status(self):
        try:
            budget = self.runner.budget()
        except Exception:      # noqa: BLE001
            budget = None
        return {"id": self.id, "name": self.entry.get("name"), "state": self.state if self.model_on() else "session",
                "busy": self.busy(), "budget": budget,
                "turnFor": round(time.time() - getattr(self, "turn_started", 0)) if self.busy() else None,
                "model": self.entry.get("model") or DEFAULT_MODEL, "turns": self.mem.get("turns", 0),
                "turnsHour": len([t for t in self.turn_times if time.time() - t < 3600]),
                "waiting": len(self.buffer), "last": self.last, "error": self.error,
                "routine": self.routine.summary() if self.routine is not None else None,
                "memory": self._memory_status(),
                "pollError": getattr(self, "poll_error", None),
                "pollOkAt": getattr(self, "poll_ok_at", None),
                "lastPollError": getattr(self, "last_poll_error", None)}
