"""Part of brains.py (stage Д4, 28.11): polling the events, the routine check, clocks, hunger wake, nudges.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainPoll:
    """Methods of Brain (stage Д4): polling the events, the routine check, clocks, hunger wake, nudges. A mixin: Brain (brains.py) inherits it; no state of its own."""

    # ---- events ----

    def _record_route(self):
        """A route being recorded (routes.py, ниточка `маршрут запись`): the walker's place once a second — the bot's own,
        or the player's it follows (AdminLink's admin-players.json). Its end (a portal, the time up) told to the agent."""
        now = time.time()
        if now - getattr(self, "rec_at", 0) < 1.0:
            return
        self.rec_at = now
        try:
            import routes
            rec = routes.recording(self.runner.data, self.id)
            if not rec:
                return
            pos = None
            if rec.get("who"):
                ap = ctl.read_json(os.path.join(self.runner.data, "admin-players.json")) or {}
                p = next((p for p in ap.get("players") or [] if str(p.get("name") or "").lower() == str(rec["who"]).lower()), None)
                if p and now - float(ap.get("ts") or 0) < 10:
                    pos = [p.get("x"), p.get("y"), p.get("z")]
            else:
                s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
                if now - float(s.get("ts") or 0) < 10:
                    pos = (s.get("bot") or {}).get("pos")
            line = routes.sample(self.runner.data, self.id, pos, now)
            if line:
                self.take({"type": "routine", "t": now, "msg": "[маршрут] " + line})
        except Exception as ex:      # noqa: BLE001 — a recording must never stop the brain
            self.error = "route: %s" % ex

    def poll(self):
        try:
            self._poll()
        finally:
            try:
                self._mark_events()
            except Exception:      # noqa: BLE001 — the mark only helps a restart; it must never stop the brain
                pass

    def _poll(self):
        events, self.offset = ctl.read_events(self.events, self.offset)
        self._record_route()
        self.check_routine()
        import workbridge
        workbridge.reconcile(self)
        import workplan_runtime
        import workplans
        import mechanical_orders
        mechanical = mechanical_orders.holds_body(self.runner.data, self.id)
        if not mechanical:
            workplan_runtime.tick(self, allow_start=False)
        import veinjob
        try:
            veinjob.tick(self)              # a vein worked by its plan: its thread kept, its words to the agent
        except Exception as ex:      # noqa: BLE001 — the vein's plan must never stop the brain
            self.error = "vein: %s" % ex
        import levelwork
        try:
            levelwork.tick(self)            # ground levelled by the village (levelwork.py, 15.11): its thread, its words
        except Exception as ex:      # noqa: BLE001 — the levelling must never stop the brain
            self.error = "level: %s" % ex
        if getattr(self, "resumed", None):
            # What came while the service or the panel restarted (_resume): the agent's part of it, as it would have been
            # taken then; the routine's own orders it recovers by itself, as before.
            gap, self.resumed = self.resumed, []
            for e in gap:
                self._social(e)
                if not workplans.owns(e) and not routine.Routine.owns(e) and not veinjob.owns(e) and not levelwork.owns(e):
                    self.take(e)
        for e in events:
            self._social(e)
            try:
                self._bag_watch(e)          # what a body's order took from the bag, said when its words hide it (bagwatch)
            except Exception as ex:      # noqa: BLE001 — a look at the bag must never stop the brain
                self.error = "bagwatch: %s" % ex
            if workplans.owns(e) or veinjob.owns(e) or levelwork.owns(e):
                continue                      # durable journal reconciles receipts, including after restart
            if routine.Routine.owns(e):         # the routine's own orders: their ends are its business
                if self.routine is not None:
                    job = (getattr(self.routine, "st", None) or {}).get("job") or {}
                    self._routine_job = job if str(job.get("id")) == str(e.get("id")) else {}
                    self.routine.on_event(e, self)
                self._routine_moved(e)
                continue
            try:
                veinjob.notice(self, e)        # ore in sight in its own look: the vein's plan begins by itself
            except Exception as ex:      # noqa: BLE001
                self.error = "vein: %s" % ex
            if e.get("type") == "bot":
                try:                            # died, came back: its things lie at the place of death (deathloot.py)
                    import deathloot
                    deathloot.notice(self.runner.data, self.id, e)
                except Exception as ex:      # noqa: BLE001
                    self.error = "deathloot: %s" % ex
            if e.get("type") in ("notice", "hurt", "bot"):
                try:                            # a dangerous beast met: its mark on the village's map (beastwatch.py)
                    import beastwatch
                    beastwatch.note(self.runner.data, self.id, e)
                except Exception as ex:      # noqa: BLE001
                    self.error = "beastwatch: %s" % ex
            if e.get("type") == "notice" and e.get("what") == "storm":
                try:                            # the storm's stage as it was told (stormwatch.py): shelter, the walk back
                    import stormwatch
                    stormwatch.note(self.runner.data, self.id, e)
                except Exception as ex:      # noqa: BLE001
                    self.error = "storm: %s" % ex
            try:                                # a fight's, a storm's stretch: one wake, then a summary (dangerphase.py)
                import dangerphase
                self.danger = dangerphase.observe(getattr(self, "danger", None), e)
            except Exception as ex:      # noqa: BLE001
                self.error = "danger: %s" % ex
            if e.get("type") == "notice" and e.get("what") == "store_look":
                try:                            # its own look into a store: what changed since, explained (storelook.py)
                    import soulnotes
                    import storelook
                    soulnotes.store_look(self.runner.data, self.id, storelook.explain(self.runner.data, self.id, e))
                except Exception as ex:      # noqa: BLE001
                    self.error = "storelook: %s" % ex
            if e.get("type") == "notice" and e.get("witness"):
                try:                            # a neighbour's death, a blow, a store deed it saw: its own memory (witness.py)
                    import witness
                    witness.on_event(self.runner.data, self.id, e)
                except Exception as ex:      # noqa: BLE001
                    self.error = "witness: %s" % ex
            if e.get("type") == "notice" and e.get("household"):
                try:                            # a beast dead or missing in the pen: its own memory
                    import soulnotes
                    soulnotes.household_event(self.runner.data, self.id, e)
                except Exception as ex:      # noqa: BLE001
                    self.error = "household: %s" % ex
            self.take(e)
        if mechanical:
            # The panel's model-free worker exclusively owns this commission.
            # Existing role receipts are consumed above; model messages wait — but words said to the bot are answered,
            # the body's orders kept out of that turn (bot.py, CLAUDEBOT_MECH_TURN) (21.10 Михаил forged the falx and the
            # cleaver from 20:11 and the player's and Аве's questions lay unanswered for two hours).
            if (self.wake_at and time.time() >= self.wake_at and not self.busy()
                    and any(self._spoken_to(e) for e in self.buffer)):
                self.start_turn()
            return
        hold = overseer_hold(self.runner.data, self.id)
        if hold:
            # The overseer drives this resident for a while (overseer_act.py takeover): neither its agent nor its routine
            # gives orders meanwhile; what was said to it waits in the buffer for its agent after the release.
            self.state = "overseer"
            return
        soul_mode = self.soul()
        if soul_mode:
            # The soul feels its body itself (feelings in every turn) and notices what it sees (scene.py): the mind's
            # canned pokes and the think tree's forks are not for it.
            if minds_on(self.runner.data):
                mind.keeper(self.runner.data).take_news(self.id)
            try:                                # it saw someone take from another's, its chest is short, it was exiled
                import social
                for e in social.take_news(self.runner.data, self.id):
                    self.take(e)
            except Exception as ex:      # noqa: BLE001 — the social layer must never stop the brain
                self.error = "social: %s" % ex
            if time.time() - getattr(self, "seen_at", 0) >= 5:
                self.seen_at = time.time()
                try:
                    import scene
                    scene.impressions_update(self.runner.data, self.id)
                except Exception as ex:      # noqa: BLE001 — its eyes must never stop the brain
                    self.error = "scene: %s" % ex
        elif minds_on(self.runner.data):
            for e in mind.keeper(self.runner.data).take_news(self.id):     # a need at the bottom for long (mind.py)
                self.take(e)
        if self.model_on() and not soul_mode and time.time() - getattr(self, "tree_at", 0) >= 30:
            self.tree_at = time.time()          # the think tree's checks (thinktree.py): a fork the code saw, asked
            try:
                import thinktree
                for e in thinktree.take(self.runner.data, self.id):
                    self.take(e)
            except Exception as ex:      # noqa: BLE001 — the tree must never stop the brain
                self.error = "tree: %s" % ex
        self.clock()
        if self.model_on() and time.time() - getattr(self, "deed_at", 0) >= 60:
            self.deed_at = time.time()          # a deed taken on, not done, and nothing ordered for it (deedcheck.py)
            try:
                import deedcheck
                b = (ctl.read_json(os.path.join(self.runner.data, "claudebots", str(self.id), "state.json")) or {}).get("bot") or {}
                e = deedcheck.tick(self.runner.data, self.id, busy=self.busy() or bool(b.get("task")))
                if e:
                    self.take(e)
                import gocheck                  # «пошёл к …» said, and no walk begun (e476)
                e = gocheck.review(self.runner.data, self.id, busy=self.busy())
                if e:
                    self.take(e)
                e = gocheck.stay_review(self.runner.data, self.id)  # «стою здесь, жду тебя» — and the body went off (e273)
                if e:
                    self.take(e)
                import deathloot                # the things at the place of death: picked up, or why not (once)
                line = deathloot.turn_line(self.runner.data, self.id)
                if line:
                    self.take({"type": "routine", "t": time.time(),     # «подобрал(а)» in its own sex
                               "msg": gender_forms(line, bool(self.entry.get("female")))})
            except Exception as ex:      # noqa: BLE001 — the check must never stop the brain
                self.error = "deed: %s" % ex
        if not self.model_on() and not self.busy():
            self.park_model_events()
        # The events of a turn the usage limit stopped come back once the limit has reset: the bot answers late, not never
        # (10.10: «Деревенские, я нашёл медь…» at 13:12 went unanswered, the limit reset at 13:40, nobody woke them).
        if self.retry_at and time.time() >= self.retry_at and not self.busy():
            self.buffer = self.retry_batch + self.buffer
            self.retry_batch, self.retry_at = [], None
            if self.wake_at is None:
                self.wake_at = time.time()
        self._loop_wake()
        self._danger_due()
        if getattr(self, "budget_hold", False) and self.wake_at is None and not self.busy() and not self._over_budget():
            self.budget_hold = False            # the spend's window passed: what waited under the cap is taken now
            self.state = "idle"
            if self.buffer:
                self.wake_at = time.time()
        if self.wake_at and time.time() >= self.wake_at and not self.busy():
            if self.routine is None or not self.routine.busy():
                self.start_turn()
        # The routine goes on while the agent thinks or waits for its turn (20.10: each turn of ~10 s, each wait before
        # one — up to 140 s at the marks of the day — stood the body; 26–52 % of an hour without an order in Смоляной Бор).
        # The agent's orders do not break the routine's work meanwhile: bot.py holds them back while it has a job.
        if self.routine is not None and not (self.wake_at and time.time() >= self.wake_at and not self.busy()):
            if not workplan_runtime.tick(self):
                self.routine.tick(self, self.runner.entries)

    def _danger_due(self):
        """A fight's or a storm's stretch over (dangerphase.py): its summary wakes the agent once."""
        try:
            import dangerphase
            ev, self.danger = dangerphase.due(getattr(self, "danger", None))
        except Exception as ex:      # noqa: BLE001
            self.error = "danger: %s" % ex
            return
        if ev and self.model_on():
            self.take(ev)

    def _loop_wake(self):
        """The turn a failure held back as a loop (triggers: the third in LOOP_WINDOW) comes LOOP_REST later, if nothing
        woke the agent meanwhile — the failure waits in the buffer for it (e446)."""
        at = getattr(self, "loop_wake_at", None)
        if at and time.time() >= at and not self.busy():
            self.loop_wake_at = None
            if self.wake_at is None and self.buffer:
                self.wake_at = time.time()

    def _social(self, e):
        """Whose it took from, who saw it, a gift or a blow remembered (social.py): every event of a soul, the routine's
        orders too — a take from another's chest is a misdeed whoever gave the order. Sets e["whose"] for the turn's words."""
        try:
            import social
            social.on_event(self.runner.data, self.id, e)
        except Exception as ex:      # noqa: BLE001 — the social layer must never stop the brain
            self.error = "social: %s" % ex

    def check_routine(self):
        """Village work, or an explicitly configured worker in the player's farmyard."""
        now = time.time()
        if now - self.routine_checked < 10:
            return
        self.routine_checked = now
        try:
            b = village.load(self.runner.data)
            lives = village.place_of(b, self.id) is not None
            import farmyard
            yard = farmyard.profile(self.runner.data, self.id, b)
            import courier
            errands = courier.profile(self.runner.data, self.id, b)
            import prospector
            scout = prospector.profile(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            return
        # No place, no profile: a universal hand (idlerest.py) — does what it is told, rests between (12.10 the player).
        # Its old routine's open job is closed by IdleRoutine's recover (left open, it kept bot.py refusing the agent's
        # orders to the body for half an hour).
        # The base's prospector (miner.json "scout", 22.10): chunk after chunk round the base (prospector.py).
        # The pilot's resident (playermode.py, 03.11): no playbook — its body is its own (a soul's:
        # its occupations, instinct, hands and the dispatcher; the others': its orders, hunger, rest and errands).
        import idlerest
        player = self.player()
        wanted = (idlerest.IdleRoutine if player else prospector.ProspectorRoutine if scout else courier.CourierRoutine
                  if errands else farmyard.FarmRoutine if yard else routine.Routine if lives else idlerest.IdleRoutine)
        if self.routine is None or type(self.routine) is not wanted:
            if self.routine is None or not self.routine.busy():
                was = self.routine
                self.routine = wanted(self.runner.data, self.id)
                if wanted is idlerest.IdleRoutine and was is not None and not self.soul() and player:
                    self.take({"type": "routine", "t": time.time(),
                               "msg": "ролей нет: чем заняться, решаешь ты сам — приказы телу твои, распорядок "
                                      "их не держит. Ночлег и отдых тело ведёт само; что съесть или сварить — "
                                      "решаешь ты (голод разбудит строкой «[голод]»); без дела и без своей "
                                      "цели тебя разбудят. Не обещай того, чего не начал"})
                elif wanted is idlerest.IdleRoutine and was is not None and not self.soul():
                    self.take({"type": "routine", "t": time.time(),
                               "msg": "приказы телу твои, распорядок их не держит; между делами "
                                      "тело ждёт твоего приказа. Долгую работу код ведёт ниточкой "
                                      "«поручение <вид>» (виды — help поручение), вещи по просьбе игрока — «ковать <вещь> <n> …», "
                                      "показанное место — «место <имя>». Распорядка у тебя нет: работы «по распорядку» тоже"})

    @staticmethod
    def _crossed(prev, cur, mark):
        """Whether the game clock went past `mark` (hours) between two looks, across midnight too."""
        if cur >= prev:
            return prev < mark <= cur
        return mark > prev or mark <= cur

    def soul_clock(self, now):
        """The soul's moments of the day (soul.py): it wakes up in the morning, it thinks the day over in the evening, and
        when it has nothing to do and nothing happens for long — a free moment. No words of what to do in any of them."""
        import soul
        s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
        b = s.get("bot")
        if now - s.get("ts", 0) > 30 or not b:
            self.last_hour = None
            return
        if not getattr(self, "soul_woke", False):
            # Its body is in the world and the soul has not stirred since the brain started (a service reload, the place
            # switched on, the soul just given): it wakes now, not at the next free moment 20 minutes on (20.10 15:48
            # Смоляной Бор stood four minutes after it appeared — nothing had happened to wake anyone).
            self.soul_woke = True
            last = float((self.last or {}).get("t") or 0)       # its last real turn (log.jsonl), not the brain's start
            # (what lies in its buffer — its spawn, a chest seen — wakes none by itself: it goes with this turn as context)
            if self.wake_at is None and now - last > 120:
                self.take({"type": "clock", "soul": "start", "t": now, "msg": "[пробуждение] Ты здесь, в своём теле."})
        hour = soul.hour_of(s)
        if hour is not None:
            if self.last_hour is not None and self._crossed(self.last_hour, hour, 0.0):
                try:
                    import busyness
                    busyness.mark_midnight(self.runner.data, now)
                except Exception:      # noqa: BLE001
                    pass
            # The pilot's resident (playermode.py) is woken by what happens, not by the clock: a new day wakes it only when
            # it has no goal of its own (with one, «ничего не случилось» — the goal goes on); the evening's thinking the
            # day over is a soul's own (once a game day), not a villager's mark.
            player = self.player()
            if self.last_hour is not None and self._crossed(self.last_hour, hour, soul.MORNING) and not (
                    player and self._goal_now()):
                self.take({"type": "clock", "soul": "morning", "t": now, "msg": "[утро] Новый день."})
            if self.last_hour is not None and self._crossed(self.last_hour, hour, soul.EVENING) and not (
                    player and not self.soul()):
                since = float(self.mem.get("eveningAt") or now - 3600)
                self.mem["eveningAt"] = round(now, 1)
                self.take({"type": "clock", "soul": "evening", "t": now, "msg": soul.evening_text(self.runner.data, self.id, since)})
            self.last_hour = hour
        try:
            import occupation
            occ = occupation.load(self.runner.data, self.id)    # (was occupation.current, which never was: occ always None)
        except Exception:      # noqa: BLE001
            occ = None
        running = bool(occ and occ.get("status") == "running")
        # Standing idle (21.10: «то, что они стоят без дела, меня совсем не устраивает»): measured from when the
        # body was left with nothing — no order, no occupation — not from the last turn, and small news in the buffer
        # («ate a cranberry») no longer holds it back. The lab stood 37–62 % of the day: a turn ended «дальше склад» with no
        # order, and nothing woke Марфа for 25 minutes. Felt at 1.5, then 4, then every 10 minutes while it lasts.
        # Only the body's own work resets it — a deed, an occupation; not a turn of the agent (03.11 «живые жители», шаг 1:
        # a talking turn without an order put the next «без дела» off by 90 s and more each time, round and round).
        # An occupation that runs while the body stands (16.11 «Проба», Забава: her agent paused the routine, the goal «нож»
        # stood 8 minutes, nothing woke her — «running» held the idle clock off): the body does nothing for it, and for
        # a goal always, for another occupation while the routine is paused (a gap between two deeds is no stand: the
        # clock needs it for the first step, 90 s, to go by).
        stands = False
        if running and not b.get("task"):
            try:
                import occupation
                stands = occupation.body_stands(self.runner.data, self.id, occ, now) and (
                    occ.get("what") == "цель" or (self.routine is not None and self.routine.paused()))
            except Exception:      # noqa: BLE001 — as before: a running occupation is no idleness
                stands = False
        if (running and not stands) or b.get("task"):
            self.idle_since, self.idle_wakes = None, 0
        elif getattr(self, "idle_since", None) is None:
            self.idle_since, self.idle_wakes = now, 0
        idle = now - self.idle_since if getattr(self, "idle_since", None) else 0
        step = soul.IDLE_STEPS[min(self.idle_wakes, len(soul.IDLE_STEPS) - 1)]
        if (idle and self.wake_at is None and now - self.last_turn > 45
                and now - max(self.idle_since, getattr(self, "free_at", 0)) >= step):
            self.free_at = now
            self.idle_wakes += 1
            left, off = 0, False
            try:                            # the routine's pause that holds the occupation (e202), or its switch off
                if stands and self.routine is not None and self.routine.paused():
                    if not self.routine.st.get("on", True):
                        off = True
                    else:
                        left = max(1, int(-(-(float(self.routine.st.get("pausedUntil") or 0) - now) // 60)))
            except Exception:      # noqa: BLE001
                left, off = 0, False
            msg = soul.stand_text(idle, occ, left, off) if stands else soul.idle_text(idle)
            if not stands:
                try:                        # the work layer found nothing: why, in its words (worklayer.give)
                    import worklayer
                    if worklayer.on_for_bot(self.runner.data, self.id):
                        msg += worklayer.none_words(self.runner.data, self.id)
                except Exception:      # noqa: BLE001
                    pass
            self.take({"type": "clock", "soul": "free", "t": now, "msg": msg})
        if self.player():
            self._nogoal_clock(now, occ, b, idle)
        if "senses" not in s:
            self._meet(s, now)              # a body without its own notices yet (an older mod): the meeting seen from here

    def _goal_now(self, occ=None):
        """Words of its own goal now (playermode.goal_now), or None."""
        try:
            import playermode
            return playermode.goal_now(self.runner.data, self.id, occ)
        except Exception:      # noqa: BLE001
            return None

    def _nogoal_clock(self, now, occ, b, idle):
        """The pilot's resident whose body is at work, but not at its own (the village dispatcher's occupation, its hands'
        deed while it stood): it is woken to choose a goal after NOGOAL_STEPS — 03.11, after eng-zhivost1 the hands and the
        dispatcher took up an idle body in 20–45 s, and an idle wake («без дела», 90 s) never came: nobody asked the
        resident what it wants. Not while it rests or sleeps, nor while its own order or goal goes."""
        import playermode
        job = (getattr(self.routine, "st", None) or {}).get("job") or {}
        try:                                # (the hunger's reflex: its own wake when it does not mend it)
            import lifetree
            feeding = str(job.get("key") or "") in lifetree.FEED_KEYS
        except Exception:      # noqa: BLE001
            feeding = False
        # (a sit by day between errands of one with no soul — idlerest's «idle-rest», 4 game hours — is the code's, not its
        # choice: it is woken from it as from any work not its own)
        sitting = job.get("key") == "idle-rest" and "ночью" not in str(job.get("label") or "")
        resting = bool(occ and occ.get("status") == "running" and occ.get("what") in playermode.REST_WHAT) or (
            (job.get("argv") or [""])[0] in ("rest", "sleep") and not sitting) or feeding
        village_work = bool(occ and occ.get("status") == "running") or bool(job)
        if idle or resting or not village_work or self._goal_now(occ):
            self.nogoal_since, self.nogoal_wakes = None, 0
            return
        if playermode.later_words(self.runner.data, self.id):
            return                          # («потом» waits: the body takes it up by itself — eng-igrok-cel)
        if getattr(self, "nogoal_since", None) is None:
            self.nogoal_since, self.nogoal_wakes = now, 0
        steps = playermode.NOGOAL_STEPS
        step = steps[min(self.nogoal_wakes, len(steps) - 1)]
        if (self.wake_at is None and now - self.last_turn > 45
                and now - max(self.nogoal_since, getattr(self, "nogoal_at", 0)) >= step):
            self.nogoal_at = now
            self.nogoal_wakes += 1
            what = occ.get("what") if occ and occ.get("status") == "running" else (job.get("label") or "")
            self.take({"type": "clock", "soul": "nogoal", "t": now,
                       "msg": playermode.nogoal_text(now - self.nogoal_since, str(what or "")[:60])})

    def clock(self):
        """The villager's day: wakes at dawn, noon, evening and night of the game, and after a long time idle."""
        now = time.time()
        if now - self.clock_checked < 10:
            return
        self.clock_checked = now
        cfg = self.runner.config()
        self._awaited(now)                  # what it waits for (`ждать`): before the switch, and beside «[утро]» in one turn
        try:
            self._hunger_wake(now)          # (before the clock's own switch: hunger is no mark of the day)
        except Exception as ex:      # noqa: BLE001 — the clock goes on
            self.error = "hunger: %s" % ex
        try:
            self._elder_silent(now)         # the head left its question unanswered (17.11, decision 5)
        except Exception as ex:      # noqa: BLE001 — the clock goes on
            self.error = "elder-silent: %s" % ex
        try:
            self._elder_waits(now)          # it waits for the elder's word, and the word is not needed (22.11)
        except Exception as ex:      # noqa: BLE001 — the clock goes on
            self.error = "elder-waits: %s" % ex
        if not cfg.get("clock", True):
            return
        if self.soul():
            self.soul_clock(now)
            return
        if self.player():
            # The pilot's resident with no soul (playermode.py): woken as a soul is — by what happens, idle, with no goal of
            # its own —, not at the village's marks of 6:30 and 19:00; a player's errand it took still reminds it.
            self.soul_clock(now)
            s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
            if now - s.get("ts", 0) <= 30 and s.get("bot"):
                self._nudge(s["bot"], now)
                self._errand_end(now)
            return
        # A villager's work is its routine's: the model is woken only at the marks of its day (morning, evening), never idle.
        villager = self.routine is not None and not self.routine.paused()
        if villager and not cfg.get("villageDay", True):
            return
        s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
        b = s.get("bot")
        if now - s.get("ts", 0) > 30 or not b:
            self.last_hour = None           # server down or the bot not in the world: nothing to wake for
            return
        if cfg.get("onlyWithPlayers", True) and not s.get("players") and not villager:
            self.last_hour = None
            return
        m = re.search(r"(\d{1,2}):(\d{2})\s*$", s.get("date") or "")
        if m:
            hour = int(m.group(1)) + int(m.group(2)) / 60.0
            if self.last_hour is not None and self._crossed(self.last_hour, hour, 0.0):
                try:                        # the game day's boundary in real time (the panel's «Занятость» by days)
                    import busyness
                    busyness.mark_midnight(self.runner.data, now)
                except Exception:      # noqa: BLE001
                    pass
            if self.last_hour is not None:
                for h, text in (getattr(self.routine, "day_marks", VILLAGE_MARKS) if villager else clock_marks()):
                    if self._crossed(self.last_hour, hour, h):
                        if villager and h < 12:
                            # morning: yesterday's plan goes back to the autopilot; the agent makes today's (dayplan.py)
                            try:
                                import dayplan
                                dayplan.expire(self.runner.data, self.id)
                            except Exception:      # noqa: BLE001
                                pass
                            text = text + PLAN_ASK
                            try:            # a stall of yesterday's plan or of a village goal, said once a day (planstall.py)
                                import planstall
                                text = text + "".join(" " + w for w in planstall.lines(self.runner.data, self.id))
                            except Exception:      # noqa: BLE001
                                pass
                        self.take({"type": "clock", "msg": "%02d:%02d, %s" % (int(h), round(h % 1 * 60), text), "t": now})
            self.last_hour = hour
        self._nudge(b, now)
        self._errand_end(now)
        if villager:
            self._meet(s, now)
            return
        idle = cfg.get("idleMinutes") or 0
        if idle and not b.get("task") and not self.busy() and self.wake_at is None and now - self.last_turn > idle * 60:
            self.last_turn = now
            self.take({"type": "clock", "msg": "давно без дела: %d мин тело ничего не делает" % idle, "t": now})

    def _hunger_wake(self, now):
        """Hungry (under eating.HUNGRY, the share the body used to eat from) while the agent feeds it: a wake with the
        facts — satiety, what is edible in the bag, the stores, the cellar, what the pot would make — every 10 min, under
        a quarter every 4, under a tenth every 2; quiet again once fed over eating.FULL (12.11: «ИИ должен
        самостоятельно решить, что ему нужно съесть … или же приготовить кашу»)."""
        import eating
        if not self.model_on() or not eating.agent_feeds(self, now) or eating.autopilot_eats(self.runner.data, self.id):
            return
        s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
        b = s.get("bot") or {}
        if now - float(s.get("ts") or 0) > 30 or not b or b.get("alive") is False:
            return
        sat, top = b.get("sat"), b.get("satMax")
        if sat is None or not top:
            return
        share = float(sat) / float(top)
        if share >= eating.FULL:
            self.hunger_woke = None
            return
        if share >= eating.HUNGRY:
            return
        if now - float(getattr(self, "hunger_woke", None) or 0) < eating.wake_every(share):
            return
        if eating.FEEDING_RX.match(str(b.get("task") or "")):
            return                          # (its own eat or stew goes now: no wake over it — the next look after it)
        self.hunger_woke = now
        try:
            import storeknow
            with storeknow.words(self.runner.data, self.id):
                ctx = routine.Ctx(self.runner.data, self.id, self.runner.entries)
                text = eating.hunger_text(ctx)
        except Exception:      # noqa: BLE001 — outside a village: the satiety alone
            text = ("[голод] Еда: сытость %d/%d (%d %%). Тело само не ест: что съесть и что сварить, решаешь ты "
                    "(`eat`, `stew`, `getfood`, `help еда`)." % (int(sat), int(top), int(share * 100)))
        self.take({"type": "hunger", "t": now, "msg": text, "sat": int(sat), "satMax": int(top)})

    def _nudge(self, b, now):
        """A player's errand its agent took (todo «for» him) while the body of a bot with no work of its own idles (rests
        between errands, idlerest.py) and the code does nothing for it: one reminder to do a step now or say what is
        missing (12.10 Михаил said «начну следующим ходом» five times and sat by the fire; nothing woke him again)."""
        import idlerest
        if not isinstance(self.routine, idlerest.IdleRoutine) or not self.model_on() or self.busy() or self.wake_at is not None:
            return
        if now - self.last_turn < NUDGE_AFTER or now - getattr(self, "nudged_at", 0) < NUDGE_EVERY:
            return
        task = str(b.get("task") or "")
        if task and not re.match(r"^(rest|sleep) r", task):
            return                          # at work: its own order or an errand's step
        try:
            import errands
            if errands.pending(self.runner.data, self.id):
                return                      # the code is at it (or waits a moment)
            todo = village.todo_list(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            return
        bots = {str(x.get("name") or "") for x in self.runner.entries}
        counts = self.__dict__.setdefault("nudges", {})
        for item in todo:
            who, k = str(item.get("for") or ""), str(item.get("id"))
            present = bool(PRESENT_DEED.search(str(item.get("text") or "")))
            if not who or who in bots or counts.get(k, 0) >= NUDGE_MAX:
                continue
            if present and self._player_away(who):
                continue                    # it sleeps till they come into the game
            if not present and now - float(item.get("t") or 0) > NUDGE_AGE:
                continue
            if self._waits_for(who, float(item.get("t") or 0)):
                continue                    # it asked them and waits for their answer: their word wakes it, not this
            counts[k] = counts.get(k, 0) + 1
            self.nudged_at = now
            self.take({"type": "routine", "t": now,
                       "msg": "[дело] открыто №%s «%s» (просил %s, %d мин назад), а тело без дела. Вещи по просьбе — "
                              "ниточка ковать (код сделает сам), показанное место — место <имя>, иное — приказ телу; "
                              "сказать %s — tell; закрыть — todo done %s 'почему'."
                              % (k, str(item.get("text") or "")[:120], who, (now - float(item.get("t") or now)) // 60, who, k)})
            return
