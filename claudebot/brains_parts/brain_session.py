"""Part of brains.py (stage Д4, 28.11): session start, memory files, the wrapper, persona and soul files.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainSession:
    """Methods of Brain (stage Д4): session start, memory files, the wrapper, persona and soul files. A mixin: Brain (brains.py) inherits it; no state of its own."""

    @staticmethod
    def _head(path):
        """The events file's first line, short: tells the same file from one started anew (the mod moves a big one to .old)."""
        try:
            with open(path, "rb") as f:
                return hashlib.md5(f.readline(256)).hexdigest()[:12]
        except OSError:
            return None

    def _resume(self):
        """Where its reading of the events stood before the service or the panel restarted (brain/events-at.json): what
        came meanwhile and what waited in its buffer are taken up again, not dropped as old. 19.10 18:28:16 e382: the
        server's restart broke Чеслава's walk to the reeds («interrupted… give it again»), the service reloaded at 18:28:56
        and began reading at the end of the file — her agent never heard of it, and she stood by the fire having said
        «иду», till the overseer's hint at 18:35 (five reloads 18:20–18:45 that evening). Older than RESUME_WITHIN, or no
        mark: what happened before we started is not news."""
        self.resumed = []
        mark = self._load(EVENTS_MARK)
        if not isinstance(mark, dict) or time.time() - float(mark.get("t") or 0) > RESUME_WITHIN:
            _, end = ctl.read_events(self.events)
            return end
        head, start = mark.get("head"), int(mark.get("offset") or 0)
        if head and self._head(self.events) == head:
            gap, end = ctl.read_events(self.events, start)
        else:                               # started anew since: the rest of the old file, then the new one's
            gap = ctl.read_events(self.events + ".old", start)[0] if head and self._head(self.events + ".old") == head else []
            new, end = ctl.read_events(self.events)
            gap += [e for e in new if float(e.get("t") or 0) >= float(mark.get("t") or 0) - 5]
        self.resumed = gap                  # taken at the first poll (its routine known by then)
        self.buffer = [e for e in mark.get("buffer") or [] if isinstance(e, dict)][-60:]
        self.retry_batch = [e for e in mark.get("retry") or [] if isinstance(e, dict)]
        if self.retry_batch:
            self.retry_at = float(mark.get("retryAt") or time.time())
        if self.buffer and mark.get("wake"):
            self.wake_at = time.time() + DEBOUNCE
        self.last_resume = {"at": round(time.time(), 1), "gap": round(time.time() - float(mark.get("t") or 0), 1),
                            "events": len(gap), "buffer": len(self.buffer), "retry": len(self.retry_batch)}
        return end

    def _mark_events(self, force=False):
        """Where its reading stands and what waits in its buffer, for _resume after a restart: on a change at most every
        2 s, at once when a turn takes the buffer, else once a minute (its time is how fresh the mark is)."""
        now = time.time()
        last = self.buffer[-1] if self.buffer else {}
        sig = (self.offset, len(self.buffer), last.get("t"), last.get("type"), last.get("id"), len(self.retry_batch),
               bool(self.wake_at))
        since = now - getattr(self, "marked_at", 0)
        if not force and (since < 2 or (sig == getattr(self, "marked", None) and since < 60)):
            return
        rec = {"t": round(now, 1), "offset": self.offset, "head": self._head(self.events), "buffer": self.buffer[-60:],
               "retry": self.retry_batch, "retryAt": self.retry_at, "wake": bool(self.wake_at),
               "lastResume": getattr(self, "last_resume", None)}       # (what the last restart took up: for the admin)
        try:
            jsonio.write(os.path.join(self.dir, EVENTS_MARK), rec, default=str)
        except (OSError, TypeError, ValueError):
            return                          # (the panel reading it this moment: the next poll writes it)
        self.marked, self.marked_at = sig, now

    def _seed_from_log(self):
        """The last turn and the turns of the last hour from log.jsonl: a panel restart neither blanks the brain's card
        (11.10: after a restart only Аве, who had a turn since, showed a cost) nor resets the hourly limit."""
        log_path = os.path.join(self.dir, "log.jsonl")
        if not os.path.exists(log_path):
            return
        recs = jsonio.tail(log_path, size=300000, kind=dict)
        now = time.time()
        s = self._session()
        if s and "cost" not in s:           # a session begun before 18:45 12.10 logged the CLI's running total as each turn's cost
            run = [r for r in recs if r.get("sessionTurns") and float(r.get("t") or 0) >= float(s.get("at") or 0) - 1]
            s["cost"] = float(run[-1].get("cost") or 0) if run else 0.0
        recs = [r for r in recs if not r.get("memory")]     # (its memory squeezed is not a turn)
        if recs:
            self.last = recs[-1]
        self.turn_times = [float(r.get("t") or 0) for r in recs if now - float(r.get("t") or 0) < 3600]

    # ---- files ----

    def _load(self, name):
        return jsonio.read(os.path.join(self.dir, name))

    def _save_mem(self):
        jsonio.write(os.path.join(self.dir, "brain.json"), self.mem, indent=1)

    def _write_wrapper(self):
        text = WRAPPER.format(id=self.id, here=HERE, data=self.runner.data)
        path = os.path.join(self.dir, "bot.py")
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def _handles(self):
        """This bot's handles (handles.py: decisions over the mechanisms of 11.10), a line each; reloaded when an area
        module changes, so a new handle reaches the agents without a panel restart."""
        try:
            import importlib
            import handles
            stamp = max(os.path.getmtime(os.path.join(HERE, m + ".py")) for m in ["handles"] + handles.AREAS
                        if os.path.exists(os.path.join(HERE, m + ".py")))
            if stamp != getattr(self.runner, "_handles_at", None):
                for m in handles.AREAS:
                    sys.modules.pop(m, None)
                importlib.reload(handles)
                self.runner._handles_at = stamp
            text = handles.index_for(self.id, self.runner.data)
        except Exception as ex:      # noqa: BLE001
            text = "(список ниточек недоступен: %s; смотри python bot.py ниточки)" % ex
        return text or "(своих ниточек нет)"

    def _own_handles(self):
        """The names of this bot's own handles (handles.mine), for its short list of abilities; None — all, as before."""
        try:
            import handles
            return {h["name"] for h in handles.mine(self.id, self.runner.data)}
        except Exception:      # noqa: BLE001
            return None

    def soul(self):
        runner, bid = getattr(self, "runner", None), getattr(self, "id", None)
        data = getattr(runner, "data", None)
        return bool(data and bid is not None and soul_on(data, bid))     # (a brain half-built, as in tests: no soul)

    def player(self):
        """The resident lives as a player (playermode.py, the pilot of 03.11): its body is its own, it is
        woken by what happens, its turns go on in a chain."""
        runner, bid = getattr(self, "runner", None), getattr(self, "id", None)
        try:
            import playermode
            return playermode.on(getattr(runner, "data", None), bid)
        except Exception:      # noqa: BLE001 — a broken playermode.py leaves the residents as they were
            return False

    def chain(self):
        """The run of its turns in the player's mode (playermode.Chain): empty answers in a row, «задумался»."""
        if getattr(self, "_chain", None) is None:
            import playermode
            self._chain = playermode.Chain()
        return self._chain

    def _write_soul(self):
        """The soul's system prompt (SOUL.md): who it is in this world, how a body and a self live together, how it speaks;
        the mechanics of the mod are not in it but in its manual (`help <тема>`), and what its body can do is a short list."""
        snapshot = ctl.read_json(ctl.bot_path("state", self.id)) or {}
        e = self.entry
        female = bool(e.get("female"))
        try:
            import manual
            abilities = manual.abilities_text(None, own=self._own_handles())
            index = manual.index_text()
        except Exception:      # noqa: BLE001 — the manual not there yet: the old lists, short
            abilities = self.runner.skills(snapshot)[:3000]
            index = "(справочник по темам: python bot.py help <тема>)"
        others = ", ".join(str(b.get("name")) for b in self.runner.entries if b["id"] != self.id and b.get("name")) or "нет"
        text = read_template("SOUL.md")
        try:                                # the pilot's residents (playermode.py): its lines, not the routine's
            import playermode
            text = playermode.blocks(text, self.player())
        except Exception:      # noqa: BLE001
            pass
        import worldfacts                   # the world's creatures by the admin's switch (hostileToBots; 22.11)
        try:
            text = worldfacts.blocks(text, worldfacts.peaceful(self.runner.data))
        except Exception:      # noqa: BLE001
            text = worldfacts.blocks(text, False)
        import wary                         # wary residents by the server's switch (claudebots/wary.json; 26.11)
        try:
            text = wary.blocks(text, wary.on(self.runner.data))
        except Exception:      # noqa: BLE001
            text = wary.blocks(text, False)
        try:                                # everything common in its village (commune.py): the rule, else nothing
            import commune
            common = commune.rule_for(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            common = ""
        try:                                # the work layer (worklayer.py, decision 2 of 17.11): the body is never idle
            import worklayer
            if worklayer.on_for_bot(self.runner.data, self.id):
                text = text.replace(worklayer.SOUL_IDLE, worklayer.SOUL_BUSY)
        except Exception:      # noqa: BLE001
            pass
        for k, v in {
            "{commune}": common,
            "{name}": e.get("name") or "Житель",
            "{sex}": ("женщина: о себе говоришь в женском роде (пришла, сделала)" if female
                      else "мужчина: о себе говоришь в мужском роде (пришёл, сделал)"),
            "{abilities}": abilities,
            "{manual}": index,
            "{others}": others,
        }.items():
            text = text.replace(k, v)
        text = gender_forms(text, female)
        self.persona_sig = hashlib.md5(text.encode("utf-8")).hexdigest()[:12]
        path = os.path.join(self.dir, "persona.md")
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return path
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def _write_persona(self):
        if self.soul():
            return self._write_soul()
        import capabilities
        snapshot = ctl.read_json(ctl.bot_path("state", self.id)) or {}
        e = self.entry
        female = bool(e.get("female"))
        text = read_template()
        player = self.player()
        try:                                # the pilot's residents (playermode.py): its lines, not the routine's
            import playermode
            text = playermode.blocks(text, player)
        except Exception:      # noqa: BLE001
            pass
        import wary                         # wary residents by the server's switch (claudebots/wary.json; 26.11)
        try:
            text = wary.blocks(text, wary.on(self.runner.data))
        except Exception:      # noqa: BLE001
            text = wary.blocks(text, False)
        persona =(e.get("persona") or "").strip() or "Характер пока не задан: будь дружелюбным, спокойным и работящим."
        others = ", ".join("%s (%s)" % (b.get("name"), "бот, мозг: " + {"agent": "агент", "session": "Claude", "none": "нет"}.get(b.get("brain"), "?"))
                           for b in self.runner.entries if b["id"] != self.id) or "нет"
        skills = handles = orders = None
        if player:
            # The command reference cut down to the main (03.11 «жители как игроки»: 115 KB of instructions, a weak
            # model loses its way in them): the soul's short list of what the body can do and the manual's topics.
            try:
                import manual
                skills, handles, orders = manual.abilities_text(None, own=self._own_handles()), manual.index_text(), \
                    "Подробно о любом приказе — python bot.py help <имя>; весь список — python bot.py skills."
            except Exception:      # noqa: BLE001 — the manual not there: the full lists, as for everyone
                skills = handles = orders = None
        for k, v in {
            "{name}": e.get("name") or "Бот",
            "{id}": str(self.id),
            "{sex}": "женщина; о себе говори в женском роде (пришла, сделала)" if female else "мужчина; о себе говори в мужском роде (пришёл, сделал)",
            "{persona}": persona,
            "{others}": others,
            "{skills}": skills if skills is not None else self.runner.skills(snapshot),
            "{handles}": handles if handles is not None else self._handles(),
            "{orders}": orders if orders is not None else capabilities.orders(ORDERS_INDEX, snapshot),
            "{ironworks}": capabilities.iron_instructions(snapshot),
            "{mind}": mind.AGENT_SECTION if minds_on(self.runner.data) else "",    # the character (mind.py), when on
            "{memory}": MEMORY_ON_TEXT if self._memory_on() else MEMORY_OFF_TEXT,
        }.items():
            text = text.replace(k, v)
        text = gender_forms(text, female)
        self.persona_sig = hashlib.md5(text.encode("utf-8")).hexdigest()[:12]
        path = os.path.join(self.dir, "persona.md")
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return path         # the same: the file (and the model's prompt cache) stays as it is
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def _seen(self):
        try:
            with open(os.path.join(self.dir, "seen.txt"), encoding="utf-8") as f:
                return set(f.read().split())
        except (OSError, AttributeError):
            return set()

    def log(self, rec):
        with open(os.path.join(self.dir, "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
