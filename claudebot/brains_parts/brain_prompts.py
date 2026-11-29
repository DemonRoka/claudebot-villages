"""Part of brains.py (stage Д4, 28.11): triggers, starting a turn, the prompt of the agent.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainPrompts:
    """Methods of Brain (stage Д4): triggers, starting a turn, the prompt of the agent. A mixin: Brain (brains.py) inherits it; no state of its own."""

    def triggers(self, e):
        """Whether the event wakes the agent: the rules below, then the danger's stretch (dangerphase.py) — inside a fight
        or a storm its events wake once at most (25.11 «Проба»: 223 turns in 20 minutes of a massacre)."""
        base = Brain._triggers_base(self, e)         # (unbound: tests call it on a stand-in self)
        try:
            import dangerphase
            return dangerphase.gate(getattr(self, "danger", None), e, base)
        except Exception as ex:      # noqa: BLE001
            self.error = "danger: %s" % ex
            return base

    def _triggers_base(self, e):
        kind = e.get("type")
        now = time.time()
        if kind == "danger":                # the end of a fight's or a storm's stretch (dangerphase.py): once
            return True
        if kind == "internal":
            return True  # a private planning/help result, never a player's chat order
        if kind == "chat":
            # Only what is said to this bot wakes it (toBot): a bot's private line to it, a player's line in its tab or one the
            # mod gave it (its name, the bot near the player, the one they talk with), a line naming it or «Всем…» said near
            # it. Words overheard near it, said to someone else, wake nobody.
            if not e.get("toBot") or e.get("handled"):
                return False
            # The same words from the same speaker again within 5 minutes (12.10 the player's «всем отдыхать» came in
            # the bot's tab and again from the panel; Клод answered both): in the conversation already, no new turn.
            said_key = (e.get("from"), " ".join(re.findall(r"\w+", str(e.get("text") or "").lower())))
            heard = getattr(self, "heard_lines", {})
            heard = {k: t for k, t in heard.items() if now - t < 300}
            if said_key in heard:
                self.heard_lines = heard
                return False
            heard[said_key] = now
            self.heard_lines = heard
            if e.get("fromBot") and not e.get("private") and "?" not in str(e.get("text") or ""):
                # A talk aloud by the fire among several bots (each line names the next one): two such wakes in 3 minutes
                # whoever speaks, not one per speaker (12.10: 11 lines in 38 s at the fire, three speakers).
                aloud = [t for t in getattr(self, "aloud_any", []) if now - t < 180]
                if len(aloud) >= 2:
                    self.aloud_any = aloud
                    return False
                self.aloud_any = aloud + [now]
            if e.get("fromBot"):
                if not e.get("private") and float(e.get("dist") or 0) > 100:
                    return False            # aloud far away (an older mod let every bot hear every bot): no talk across the world
                if self._work_layer() and not self._bot_line_wakes(e, now):
                    return False            # (under the work layer: a neighbour's thanks or news, no question — next turn's)
                # A neighbour's answer to what this bot just said to it, with no question in it («иду», «договорились»,
                # «жду у костра»): no new turn — 11.10 Тихон and Добрыня said «жду у костра» to each other four times in a
                # minute. It stays in the conversation for the next turn.
                said = getattr(self, "said_to", {}).get(e.get("from"), 0)
                if "?" not in str(e.get("text") or "") and now - said < 90:
                    # Aloud by the fire (a talk the players near see): one such answer still wakes a turn, so a talk gets
                    # its two or three lines (Ждана's wish); a private echo never.
                    if not hasattr(self, "aloud_wakes"):
                        self.aloud_wakes = {}
                    recent = [t for t in self.aloud_wakes.get(e.get("from"), []) if now - t < 90]
                    if e.get("private") or recent:
                        return False
                    self.aloud_wakes[e.get("from")] = recent + [now]
                n, per = BOT_TALK_LIMIT
                self.bot_talk_times = [t for t in self.bot_talk_times if now - t < per]
                if len(self.bot_talk_times) >= n:
                    return False
                self.bot_talk_times.append(now)
            return True
        if kind == "task":
            oid = str(e.get("id", ""))
            if e.get("state") == "failed" and "loading it now" in str(e.get("msg") or ""):
                # The land there is loading: no news of the agent's doing (a find's answer comes in its own step, brains'
                # bot.py asks again by itself; a skill's look-ahead before its hops): no turn, not one of its failures — 20.10
                # e399: 10–14 of them before each scout of Твердислав and Богумила, «твой приказ find не вышел несколько раз».
                return False
            nothing_done = (e.get("state") == "done" and e.get("do") == "seq" and
                            all(s in ("skipped", "FAILED") for s in re.findall(r"\d+\.[a-z]+: (\w+)", str(e.get("msg") or ""))
                                or ["ok"]))
            if (e.get("state") == "failed" or nothing_done) and oid.startswith("a") and oid not in self._seen():
                # A skill «done» with every step skipped did nothing either (11.10 Аве carried 371 hay to the barn four
                # times in a minute: «no path» each time, the chain still reported done).
                # The same order failing again and again (11.10 Ждана's agent gave «roast» 12 times in 2 minutes): from
                # the third failure in 10 minutes it is no news; the next turn is told not to repeat it (_prompt).
                what = e.get("do") if e.get("do") != "seq" else str(e.get("msg") or "seq").split(":")[0][:40]   # a skill: its label
                self.own_fails = [x for x in self.own_fails if now - x[0] < LOOP_WINDOW] + [(now, what)]
                why = self.__dict__.setdefault("fail_why", {})
                why[what] = (why.get(what) or [])[-2:] + [str(e.get("verdict") or e.get("msg") or "")[:160]]
                if sum(1 for x in self.own_fails if x[1] == what) >= LOOP_FAILS:
                    if self.player():
                        # The pilot's resident (playermode.py): the third failure is a turn now, once, with the reasons
                        # (_stuck_lines) — the deed «stopped and explained»; its next failures in the window wake none.
                        import playermode
                        return playermode.explain_once(self.chain(), what, LOOP_WINDOW, now)
                    # Not at once, but not never: with no other news a resident whose third walk in ten minutes failed
                    # stood 24 minutes (22.10 e446 Клод, three gotos to three places while scouting for bushes; his routine
                    # rests, nothing else woke him). Its turn comes LOOP_REST later, told not to repeat the order (_prompt).
                    if getattr(self, "loop_wake_at", None) is None:
                        self.loop_wake_at = now + LOOP_REST
                    return False
            if e.get("state") == "done" and self._work_layer():
                return False                # (under the work layer the body goes on by itself: a done order is news)
            if e.get("state") == "done" and e.get("do") == "wait":
                # The end of a wait is no news (22.11, the audit of «Проба»: 8 % of the turns were woken by nothing but
                # «wait … done», waits came in rows of up to 21): what the resident waited for wakes it by itself — a
                # word, a job's end, the morning; with nothing of that the idle clock does («[без дела]» with the menu
                # of deeds), and the body's idle hands take a deed meanwhile.
                return False
            return e.get("state") in ("done", "failed") and oid.startswith("a") and oid not in self._seen()
        if kind == "clock":
            if e.get("soul") in ("free", "nogoal", "morning") and self.player() and self.chain().pondering(now):
                return False                # «задумался» (playermode.Chain): the clock is silent; what happens wakes it
            return True
        if kind == "occupation":            # its occupation ended or failed (occupation.py): what next is its own
            # (the work layer's own «готово» is quiet: news for the next turn, no turn of its own — worklayer.py)
            return not e.get("quiet")
        if kind == "hunger":                # hungry, and nobody eats for it but its agent (_hunger_wake, eating.py)
            return True
        if kind == "social":                # it saw someone take another's, its own chest is short, it was exiled
            return True
        if kind == "hurt":
            # The body was hurt (eng-zima's Hunting.cs/… {"type": "hurt", by, dmg, hp, hpMax}): a soul hears it — at once
            # when its health is low (the survival tree's HP_HURT), else at most once in two minutes.
            if not self.soul():
                return False
            if e.get("kind") == "Heal" or e.get("source") == "Revive" or e.get("by") == "revive":
                return False                # coming back to life (hp 0 before the heal): the «came back» news says it
            import lifetree
            hp, top = e.get("hp"), e.get("hpMax")
            low = hp is not None and top and float(hp) < lifetree.HP_HURT * float(top)
            if low or now - getattr(self, "hurt_at", 0) >= 120:
                self.hurt_at = now
                return True
            return False
        if kind == "fight":
            # The body fought back a creature that struck it, or helped a neighbour against one (Defense.cs): it fights by
            # itself, so the start is context only; the end (killed, it went off, a carcass lying there) is news, at most
            # once in two minutes.
            if e.get("state") != "end" or now - getattr(self, "fight_at", 0) < 120:
                return False
            self.fight_at = now
            return True
        if kind == "notice":
            # What the body noticed (docs/soul.md §5): a person coming up, a beast, a fire, a stranger at the trader's
            # cart, someone breaking or building next to it — a moment that may matter; a thing dropped near is only seen.
            # A storm of them wakes it at most once in two minutes; the rest wait for its turn in the buffer.
            if e.get("what") == "item":
                return False
            # What is only seen (22.11, the audit of «Проба» 19–21.11: 18 % of 3850 turns were woken by nothing but the end
            # of a wait, a pig or a hare walking by, a pit kiln or a hearth burning — 1930 «pitkiln burning» and 895
            # «firepit-lit» notices passed the gap as «a fire»): a beast that cannot hurt and a tended fire are the next
            # turn's context («Что случилось»), no turn of their own. A wildfire and a beast that may attack still wake.
            danger = bool(e.get("hostile")) or bool(NOTICE_DANGER.search(str(e.get("code") or "")))
            if e.get("what") == "creature" and not danger:
                return False                # (a raccoon by the store is no turn; a wolf is)
            if e.get("what") == "creature" and not e.get("witness"):
                # (22.11, the night audit: in a world whose creatures start no fight with a resident — the switch
                # hostileToBots off, worldfacts.peaceful — a wolf seen is context only; a blow and a fight's end wake)
                import worldfacts
                if worldfacts.peaceful(self.runner.data):
                    return False
            if e.get("what") == "fire" and not WILDFIRE.match(str(e.get("code") or "")):
                return False                # (a kiln, a hearth, a forge burning: seen, not news)
            gap = NOTICE_GAP_WORK if self._work_layer() else 120     # (the body at its work: what it saw waits longer)
            if e.get("witness") == "store" or e.get("what") == "store_look":
                return False                # a store seen from outside, its own look inside: context, no wake
            if e.get("witness") and e.get("seen") and self._witness_wakes(e, now):
                self.notice_at = now            # a death, an attack seen: at once (Witness.cs)
                return True
            if e.get("household"):
                # The household's news (Household.cs): the storm about to break or raging at once; a ripe or withered
                # field, a beast dead or missing by the notices' interval; a birth, the storm's end: context only.
                import household
                if household.wakes_now(e):
                    self.notice_at = now
                    return True
                if not household.wakes(e):
                    return False
            if now - getattr(self, "notice_at", 0) < gap and e.get("what") not in ("arrive", "fire", "ready"):
                return False
            if self.player() or self.soul():
                # «Заметил новое — не чаще раза в N минут на один вид» (playermode.py, plan 2.4; since 22.11 for every
                # soul, not the pilot's residents only): the same kind of thing seen again — the wolf that keeps twenty
                # paces off, the same neighbour coming up — is no news for NOTICE_KIND (Brod 03.11: notices woke 16 % of
                # the souls' turns, half of those turns gave no deed). A beast that may attack right at hand
                # (NOTICE_CLOSE m) is news each time, by the notices' common gap.
                import playermode
                kind = playermode.notice_kind(e)
                seen = self.__dict__.setdefault("notice_kinds", {})
                close = danger and e.get("d") is not None and float(e.get("d") or 0) <= NOTICE_CLOSE
                if not close and now - seen.get(kind, 0) < playermode.NOTICE_KIND:
                    return False
                seen[kind] = now
            self.notice_at = now
            return True
        if kind == "routine":               # a deed of the routine failed twice: the agent decides
            if self._work_layer() and ROUTINE_NEWS.search(str(e.get("msg") or "")):
                return False                # (under the work layer: a done deed's report is news for the next turn)
            return True
        if kind == "mind":                  # exhausted or joyless for long, the routine did not mend it (mind.py)
            return True
        if kind == "deed":                  # a deed it took on is not done by the facts (deedcheck.py)
            return True
        if kind == "tree":                  # a fork the think tree's checks saw (thinktree.py): its own hourly limit
            return True
        if kind == "deal":                  # a paid work that broke off, a want someone brought: the agent decides
            return e.get("event") in ("failed", "stopped", "bought")
        if kind == "rep":                   # hit by someone
            return float(e.get("delta") or 0) <= -5
        if kind == "gift":
            # Pay handed over gear by gear (a price list's sale, pricelist.py) wakes it once a minute, not at every stack;
            # the rest come with that turn.
            if str(e.get("what") or "").split(":")[-1] == "gear-rusty" and not e.get("returned"):
                if now - getattr(self, "pay_at", 0) < PAY_WAKE:
                    return False
                self.pay_at = now
            return True
        if kind == "bot":
            msg = e.get("msg", "")
            if "hungry" in msg and self.routine is not None:
                return False                # a villager's hunger is its routine's: it asks the steward for food
            for word in ("died", "came back", "hungry"):
                if word in msg:
                    if now - self.news_at.get(word, 0) < NEWS_COOLDOWN:
                        return False
                    self.news_at[word] = now
                    return True
        return False

    # ---- a turn ----

    def park_model_events(self):
        """A session takeover cancels old model timers but keeps internal requests for the operator.
        Chat and task events already live in events.jsonl; take() journals routine/mind/clock.
        """
        pending = self.retry_batch + self.buffer
        self.retry_batch, self.buffer, self.retry_at, self.wake_at = [], [], None, None
        for event in pending:
            self.take(event)
        self.state = "idle"

    @staticmethod
    def _spoken_to(e):
        """Words said to the bot, a deal or a gift: what is answered even while the code's worker holds its body."""
        return (e.get("type") == "chat" and bool(e.get("toBot"))) or e.get("type") in ("deal", "gift")

    @staticmethod
    def talk_only(batch):
        """Whether a turn's news is only neighbours' words (a bot's line to it, others overheard, its own words, the
        routine's context lines): no player, no question of the routine, no mark of the day, no end of its own order."""
        spoke = False
        for e in batch:
            kind = e.get("type")
            if kind == "chat" and e.get("fromBot"):
                spoke = spoke or bool(e.get("toBot"))
            elif kind == "say" or (kind == "routine" and e.get("moved")):
                continue
            else:
                return False
        return spoke

    def limit_hold(self, now):
        """The Claude usage limit is spent until its reset (Runner.limit_until, set by the first turn that hit it with no
        other profile to switch to): no call before it — each would only fetch the same refusal (23.11 the 100-resident
        test: a hundred souls woke by their events and each spent a claude.exe on «You've hit your limit»). The events wait
        in the buffer; the body keeps its autopilot; the resident thinks again a minute after the reset."""
        until = float(getattr(self.runner, "limit_until", 0) or 0)
        if until <= now:
            return False
        self.state = "limit"
        self.wake_at = until
        self._soul_mark(limited=True, limitedUntil=round(until, 1))
        return True

    def start_turn(self):
        if not self.model_on():
            self.park_model_events()
            return
        if self._stopped():
            return                          # (its heads restarted: the new ones take its events)
        now = time.time()
        if self.limit_hold(now):
            return
        self.turn_times = [t for t in self.turn_times if now - t < 3600]
        # A player's line to the bot is answered over the hour's limit too, up to twice it (14.10 22:11: the player's
        # answer to Михаил's own question lay unread — 43 turns in the hour of their talk about the hammer, «limit»).
        # …and so is a word it gave a player and broke (gocheck: «пошёл к шахте» and the body stands — e476, 23.10 22:50: 45
        # turns in the hour, Клод's failed descend waited 9 minutes for the overseer's line).
        player = any(e.get("type") == "chat" and e.get("toBot") and not e.get("fromBot") or e.get("urgent")
                     for e in self.buffer)
        limit = hourly_limit(self.entry.get("model") or DEFAULT_MODEL, self.runner.config(), self.entry)
        if len(self.turn_times) >= (limit * 2 if player else limit):
            self.state = "limit"
            self.wake_at = now + 60
            self._soul_mark(limited=True, limitedUntil=round(now + 60, 1))
            return
        # The admin's cap on the agents' spend (brains-config.json budgetHourUsd / budgetDayUsd, all agents together):
        # reached — only a player's line to the bot wakes it; the rest waits in the buffer until the window passes
        # (poll takes it then). wake_at stays clear meanwhile: poll ticks the routine only while nothing waits to wake.
        if self._over_budget() and not any(e.get("type") == "chat" and e.get("toBot") and not e.get("fromBot")
                                           for e in self.buffer):
            self.state = "budget"
            self.wake_at = None
            self.budget_hold = True
            self._soul_mark(limited=True, limitedUntil=round(now + 600, 1))
            return
        if not self.runner.ready():
            self.state = "login" if self.runner.claude else "no-cli"
            self.wake_at = now + 30
            self._soul_mark(limited=True, limitedUntil=round(now + 30, 1))
            return
        slot = getattr(self.runner, "turn_slot", None)
        if slot is not None and not slot(player):
            # Turns enough going on, or the PC's memory short (Runner.turn_slot): it waits its place, the events kept.
            self.state = "queue"
            self.wake_at = now + 3
            return
        batch, self.buffer, self.wake_at = self.buffer, [], None
        self.loop_wake_at = None            # (the failure that held it is in this turn's batch)
        try:                                # its turn has them: a restart now does not hand them to the next one again
            self._mark_events(force=True)
        except Exception:      # noqa: BLE001
            pass
        self.turn_times.append(now)
        self.state = "thinking"
        self.turn_started = self.runner.turn_at = now       # (service.watch_brains: heads silent)
        self.thread = threading.Thread(target=self._turn, args=(batch,), daemon=True)
        self.thread.start()

    def _goal_lines(self):
        """A standing goal in every turn (12.10: Клод «забыл» проходку метро к телепорту — её план знал только
        распорядок, а он был выключен, и агент копал наугад): brain/goal.md — цель, которую записал админ; у связного с
        планом проходки (courier.json work) — где она, сколько пройдено, что мешает."""
        out = []
        try:                                # the day's plan the agent made in the morning (or: none — the autopilot)
            import dayplan
            if self.routine is not None:
                out.append(dayplan.line(self.runner.data, self.id))
            extra = routine.admin_extra_line(self.runner.data, self.id)
            if extra:                       # the admin's own items of its routine (panel: НПС → Боты → Распорядок)
                out.append(extra)
            own = routine.own_line(self.runner.data, self.id)
            if own:                         # its own edits of its routine (routine off/add, 11.11)
                out.append(own)
        except Exception:      # noqa: BLE001
            pass
        try:
            with open(os.path.join(self.runner.data, "claudebots", str(self.id), "brain", "goal.md"), encoding="utf-8") as f:
                goal = " ".join(f.read().split())[:500]
            if goal:
                out.append("Главная цель (записал админ; держи её, пока он не снимет): " + goal)
        except OSError:
            pass
        try:                                # what the code does for a player at its word, and the places it was shown
            import errands
            import places
            out += [x for x in (errands.line(self.runner.data, self.id), places.line(self.runner.data, self.id)) if x]
        except Exception:      # noqa: BLE001
            pass
        try:                                # what the stores of its place hold, always (12.10, e42)
            import stocks
            import storeknow                # (22.11: what it knows of them — its own looks, never the census of the closed)
            line = stocks.brief(self.runner.data, self.id, view=storeknow.view(self.runner.data, self.id))
            if line:
                out.append(line)
            import facilities
            out.append(facilities.brief(self.runner.data, self.id))
            import workplaces
            if line := workplaces.brief(self.runner.data, self.id):
                out.append(line)
            import workplans
            if line := workplans.brief(self.runner.data, self.id):
                out.append(line)
            import zones
            if line := zones.brief(self.runner.data, self.id):
                out.append(line)
        except Exception:      # noqa: BLE001
            pass
        try:                                # the routes it can walk from here, and a recording under way (routes.py)
            import routes
            s = ctl.read_json(os.path.join(self.runner.data, *self.entry["state"].split("/"))) or {}
            line = routes.near_line(self.runner.data, (s.get("bot") or {}).get("pos"))
            if line:
                out.append(line)
            rec = routes.recording(self.runner.data, self.id)
            if rec:
                out.append("Идёт запись маршрута «%s»%s: %d точек; дошёл — маршрут стоп" % (
                    rec["name"], " за " + rec["who"] if rec.get("who") else "", len(rec.get("points") or [])))
        except Exception:      # noqa: BLE001
            pass
        raw = ctl.read_json(os.path.join(self.runner.data, "claudebots", str(self.id), "courier.json"))
        road = None
        if isinstance(raw, dict) and raw.get("road_help"):
            try:                            # sent to help with a village's road (15.10 e141): that is the work now
                import roadcarry
                import handles_trade
                board = village.load(self.runner.data)
                road = roadcarry.line(board, raw["road_help"], handles_trade._bag_of(self.id))
                if road:
                    out.append("Поручение — дорога (её ведёт код, не ты руками; проходка тоннеля сейчас не твоя работа): %s"
                               "; подробно — python bot.py поручение" % road)
            except Exception:      # noqa: BLE001
                road = None
        if isinstance(raw, dict) and raw.get("work") and not road:
            try:
                import courier
                import handles_trade
                if courier.profile(self.runner.data, self.id) is None:
                    # No errand (it ran out, or none given): nobody digs — not «распорядок идёт» (13.10 Клод told the player
                    # six times «копает распорядок» while the errand had ended at 00:33 and the tunnel stood).
                    out.append("Проходка стоит — её никто не копает: %s; %s" % (
                        handles_trade._tunnel_line(raw, self.id, full=False), handles_trade._disabled_line(raw)))
                else:
                    out.append("Проходка (копает твой распорядок по плану, не ты руками): %s; %s; подробно — python bot.py tunnel" % (
                        handles_trade._tunnel_line(raw, self.id, full=True), handles_trade._routine_line(self.id)))
            except Exception:      # noqa: BLE001
                pass
        return out

    @by_knowledge
    def _prompt(self, batch, known=None):
        """What the agent sees at the start of a turn, in as few words as will do (every one is paid for each step).
        known: what its going session has seen already ({"sent": {section: signature}, "since": its last turn's time}) —
        a section unchanged since is only named, the lines said before that turn are not repeated."""
        import macros
        read = self._seen()                 # answers to its questions that bot.py printed to it after all: not twice
        batch = [e for e in batch if not (e.get("type") == "task" and e.get("state") == "ok"
                                          and str(e.get("id", "")).startswith("a") and str(e.get("id", "")) in read)]
        cut = EVENT_CHARS
        if self.player():                   # (the end of its own order: what came of it in the world, a little longer)
            import playermode
            cut = playermode.RESULT_CHARS
        lines = [event_line(e, cut) for e in batch][-20:]
        seen = {e.get("seq") for e in batch}
        convo = self._conversation(seen, since=(known or {}).get("since") or 0)
        # Its own line by its number: the turns are built side by side in threads, and CLAUDEBOT_BOT with a borrowed
        # stdout are one for the whole service (19.10 15:36 e356: Твердислав's turn showed Богумила's name and bag).
        try:
            me_line = macros.status_line(self.id)
        except Exception as ex:      # noqa: BLE001
            me_line = "(состояние недоступно: %s)" % ex
        board = village.load(self.runner.data)
        m = board["members"].get(str(self.id), {})
        # (what it said it is busy with goes with its errands below, with its age: an old «занят» misled the agents)
        # No roles (28.11): its calling is its own words, roleplay; any deed is open to it (worklines.py).
        mine = village.calling(m)
        role = ("кем себя считаю: %s (это мои слова, не запрет: браться можно за любое дело)" % mine if mine
                else "ролей нет: чем заняться, решаю сам; кем себя считаю — мои слова (calling '…')")
        try:
            import worklines
            line = worklines.line_of(self.runner.data, self.id, member=m)
            if line and not self.player():
                role += "; без моего слова тело работает: %s (%s)" % (worklines.word(line), worklines.LINES[line]["what"])
        except Exception:      # noqa: BLE001
            pass
        role = "живу: %s; %s" % (village.place_name(board, village.place_of(board, self.id)), role)
        # The diary as the past (each line with its age), the errands apart (11.10: «агенты должны вести дневник
        # очень актуально и не путаться в своих же заданиях» — plans written as news were read hours later as tasks).
        diary = village.diary_aged(self.runner.data, self.id, 8)
        # Old lines mislead more than they help (11.10 Ждана stopped the garden's move from a line «огород готов у …»
        # older than the «Хозяйство» line that said otherwise): the last 3 hours, and at most 2 older ones.
        fresh = [d for d in diary if not re.match(r"^- \((\d+) ч назад|^- \(\d+ дн назад", d) or
                 (re.match(r"^- \((\d+) ч назад", d) and int(re.match(r"^- \((\d+) ч", d).group(1)) < 3)]
        diary = (diary[:len(diary) - len(fresh)][-2:] + fresh)[-6:] if len(fresh) < len(diary) else diary[-6:]
        try:
            errands = village.my_errands(self.runner.data, self.id, board)
        except Exception:      # noqa: BLE001
            errands = []
        out = ["События:"] + lines
        answered = self._answered(batch)
        if answered:
            out += ["На эту строку (без имени или всем) уже ответили соседи (не повторяй; ответь о себе, только если спрашивали о каждом или это твоё дело, иначе молчи):"] + answered
        out += self._partners(batch)
        if convo:
            out += ["Разговор до этого:"] + convo
        out += ["Я: " + me_line.strip()]
        try:                                # the time of day, the same words as the scene's (e255): no guessing «темно / светло»
            import scene
            tl = scene.time_line(self.runner.data, scene.state(self.runner.data, self.id))
            if tl:
                out.append(tl)
        except Exception:      # noqa: BLE001
            pass
        same, sent = [], {}

        def part(key, name, block):
            """A section of the prompt; one its session has seen just as it is now is only named (it is in its memory)."""
            block = [x for x in block if x]
            if not block:
                return
            sig = hashlib.md5("\n".join(block).encode("utf-8")).hexdigest()[:12]
            sent[key] = sig
            if known is not None and (known.get("sent") or {}).get(key) == sig:
                same.append(name)
            else:
                out.extend(block)

        n = len(out)
        part("lifted", "что больше не держит", self._lifted_lines())
        out[:] = out[n:] + out[:n]          # at the top, before the events
        part("role", "кто я в деревне", [role])
        try:                                # the purpose its village was founded for (village.py, 12.10)
            purpose = villageline.purpose_line(self.runner.data, self.id, board)
        except Exception:      # noqa: BLE001
            purpose = ""
        part("purpose", "цель деревни", [purpose])
        try:                                # the elder's standing words for the whole village (village.py, 11.11 e3)
            words = village.elder_words_line(self.runner.data, self.id, board)
        except Exception:      # noqa: BLE001
            words = ""
        part("elderwords", "слово старосты", [words])
        try:                                # how the village is ruled: the elder leads, or each by themselves (village.py, 17.11)
            part("governance", "правление", [village.governance_line(self.runner.data, self.id, board)])
        except Exception:      # noqa: BLE001
            pass
        errand = ""
        try:                                # the elder's long word with stages, one errand (elderplan.py, 13.11)
            import elderplan
            errand = elderplan.line(self.runner.data, self.id, self.runner.entries)
        except Exception:      # noqa: BLE001
            pass
        part("goal", "главная цель", ([errand] if errand else []) + self._goal_lines())
        part("buildings", "постройки", [self._buildings(board)])
        try:                                # the village's leftover buildings and what was decided (halfbuilt.py, 14.11)
            import halfbuilt
            part("halfbuilt", "недострои", [halfbuilt.turn_line(self.runner.data, self.id)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # begun clay forms left on the ground: finished by the body (clayforms.py, 16.11)
            import clayforms
            part("clayforms", "начатые заготовки", [clayforms.turn_line(self.runner.data, self.id)])
        except Exception:      # noqa: BLE001
            pass
        try:                                # ground levelled by the village: done, left, who helps (levelwork.py, 15.11)
            import levelwork
            part("level", "выравнивание", [levelwork.turn_line(self.runner.data, self.id)])
        except Exception:      # noqa: BLE001
            pass
        try:
            goal = routine.goals_line(self.runner.data, self.id)    # the village's copper: facts (12.11)
        except Exception:      # noqa: BLE001
            goal = ""
        part("metal", "медь", [goal])
        try:
            house = routine.household_line(self.runner.data, self.id)   # the steward's household: food, supper, garden (Ждана's)
        except Exception:      # noqa: BLE001
            house = ""
        part("household", "хозяйство", [house])
        fl = self._food_line()
        if fl:
            out.append(fl)                  # (each turn while it is hungry: it changes as it eats)
        waiting = self._waiting_line()
        if waiting:
            out.append(waiting)
        if not self.player() and any((e.get("type") == "clock" and "утро" in str(e.get("msg") or ""))
                                     or (e.get("type") == "routine" and "дел нет" in str(e.get("msg") or "")) for e in batch):
            # (also when the routine has nothing to do: the agent picks from its line's ideas, not at random — Ждана, 11.10)
            try:
                idea = routine.ideas(self.runner.data, self.id)     # what its line of work could take up today (routine.IDEAS)
            except Exception:      # noqa: BLE001
                idea = []
            if idea:
                out += ["Чего в деревне нет и чем это делается (браться или нет — решаешь ты):"] + ["- " + x for x in idea]
        if minds_on(self.runner.data):      # the character: mood, needs, the strongest thoughts (mind.py)
            try:
                feel = mind.keeper(self.runner.data).line(self.id) or mind.line_from_file(self.runner.data, self.id)
            except Exception:      # noqa: BLE001
                feel = ""
            part("mind", "характер", [feel])
        if self.routine is not None:
            part("routine", "распорядок", [self.routine.line()])
        part("deeds", "последние дела тела", [self._deeds_line()])
        part("errands", "мои дела", ["Мои дела сейчас (сделал — todo done N; нужда больше не нужна — need done N):"]
             + (errands or ["- своих дел нет"]))
        if diary:
            part("diary", "дневник", ["Дневник — что было, не задания. Если строка дневника расходится с тем, что выше (постройки, "
                                      "хозяйство, цель, дела, распорядок), — верно то, что выше: оно про сейчас."] + diary)
        mine_works, village_works = self._works()
        part("works", "печи и ямы", (["Мои печи и ямы:"] + ["- " + x for x in mine_works] if mine_works else []) +
             (["Печи и ямы деревни (у других):"] + ["- " + x for x in village_works] if village_works else []))
        self._fix_part(part, sent, known)
        if same:
            out.append("Без изменений с прошлого хода (они выше, в твоей памяти): %s." % ", ".join(same))
        self.prompt_sent = sent             # kept for its session once the turn is through
        loops = {}
        for t, do in self.own_fails:
            if time.time() - t < LOOP_WINDOW:
                loops[do] = loops.get(do, 0) + 1
        player = self.player()
        stuck = self._stuck_lines(loops) if player else []
        loops = [do for do, n in loops.items() if n >= 2 and not (player and n >= LOOP_FAILS)]
        if loops:
            out.append("Внимание: твой приказ %s не вышел несколько раз подряд. Не повторяй его так же — сделай иначе, "
                       "спроси соседа или отложи." % ", ".join(str(x) for x in loops))
        out += stuck
        if player:
            # (03.11 «жители как игроки»: «1–2 команды, долгую работу не жди» made a turn a remark; the body is its own now)
            out.append(self._player_tail())
        else:
            # (12.11: «обычно 1–2 команды» against the pilot's «команды подряд» — one rule for both: as many as the deed takes)
            out.append("Ход — дело: команды python bot.py, сколько нужно, пока тело не занято; итог долгой работы придёт "
                       "событием и разбудит тебя — его не жди.")
        return "\n".join(out)

    def _food_line(self):
        """Hunger as a fact and what is edible at hand (eating.food_line), under eating.SHOW_BELOW; "" else."""
        try:
            import eating
            return eating.food_line(routine.Ctx(self.runner.data, self.id, self.runner.entries))
        except Exception:      # noqa: BLE001
            return ""

    def _stuck_lines(self, loops):
        """One order failed LOOP_FAILS times in the window (the pilot's resident): stopped, with its reasons."""
        why = getattr(self, "fail_why", {}) or {}
        out = []
        for do, n in loops.items():
            if n >= LOOP_FAILS:
                reasons = "; ".join(dict.fromkeys(r for r in why.get(do) or [] if r))[:420]
                out.append("Стоп: «%s» сорвалось %d раза за %d мин%s. Так же оно не выйдет — сделай иначе, попроси помощи "
                           "или отложи; этим срывом тебя больше не разбудят." % (
                               do, n, LOOP_WINDOW // 60, (" — " + reasons) if reasons else ""))
        return out

    def _player_tail(self):
        """The last line of a pilot resident's turn: its goal, and that a turn is a deed (playermode.py)."""
        goal = self._goal_now()
        if goal:
            return ("Твоя цель: %s. Ход — шаг к ней: команды подряд, пока тело не занято делом; итог долгой работы придёт "
                    "событием и сразу разбудит тебя. Сказал «сделаю» — приказ отдан в этом же ходе." % goal)
        try:
            import playermode
            later = playermode.later_words(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            later = ""
        if later:
            return ("Своей цели сейчас нет; ждёт «потом»: %s — тело возьмётся за это само. Хочешь другого — выбери и начни "
                    "в этом же ходе." % later[:200])
        return ("Своей цели у тебя сейчас нет. Выбери, чего хочешь добиться (хочу <что> да, занятие <что>, приказы телу), "
                "и начни в этом же ходе; отдыхать — тоже выбор.")
