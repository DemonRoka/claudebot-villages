"""Part of brains.py (stage Д4, 28.11): memory, effort, the command line of a turn, marks and fixes, squeezing the memory.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainMemory:
    """Methods of Brain (stage Д4): memory, effort, the command line of a turn, marks and fixes, squeezing the memory. A mixin: Brain (brains.py) inherits it; no state of its own."""

    # ---- its memory: a session that goes on, squeezed when full ----

    def _memory_on(self):
        try:
            return bool(self.runner.config().get("memory", True))
        except Exception:      # noqa: BLE001
            return False

    def _session(self):
        """Its going session (brain.json; a bare id there is from the old resumed sessions before 10.10 — not this one)."""
        s = self.mem.get("session")
        return s if isinstance(s, dict) and s.get("id") else None

    def _memory_limit(self):
        try:
            return int(self.runner.config().get("memoryTokens") or MEMORY_TOKENS)
        except (TypeError, ValueError, AttributeError):
            return MEMORY_TOKENS

    def effort(self, model=None):
        """The resident's reasoning effort (13.11): one word in claudebots/N/brain/effort —
        low|medium|high|xhigh|max, or «default» for the model's own; no file — DEFAULT_EFFORT of its model (Haiku: high)."""
        try:
            with open(os.path.join(self.dir, "effort"), encoding="utf-8") as f:
                w = f.read().strip().lower()
        except OSError:
            w = ""
        if w in self.EFFORTS:
            return w
        if w == "default":
            return None
        m = str(model or "").lower()
        return next((e for k, e in self.DEFAULT_EFFORT.items() if k in m), None)

    def _cmd(self, model, persona, steps, session=None, resume=None):
        """The agent's command line: its own short system prompt instead of Claude Code's (no tools but its bot's remote,
        no MCP servers, no skills), a few steps, a cap on the spend; its session new (session), going on (resume) or none."""
        # Its own remote by any spelling of its path (19.11 «Проба»: Гостомысл's new session after a memory squeeze wrote
        # `python "C:/…/claudebots/9/brain/bot.py" …`, the CLI refused every command, and he stood silent for an hour).
        own = os.path.join(self.dir, "bot.py")
        fwd, back = own.replace("\\", "/"), own.replace("/", "\\")
        allowed = ["Bash(python bot.py *)"] + ["Bash(python %s *)" % p for p in (fwd, '"%s"' % fwd, back, '"%s"' % back)]
        cmd = [self.runner.claude, "-p", "--model", model, "--output-format", "json",
               "--tools", "Bash", "--allowedTools"] + allowed + ["--permission-mode", "dontAsk",
               "--system-prompt-file", persona, "--max-turns", str(steps),
               "--strict-mcp-config", "--disable-slash-commands"]
        if TURN_BUDGET:
            cmd += ["--max-budget-usd", str(TURN_BUDGET)]
        effort = self.effort(model)
        if effort:
            cmd += ["--effort", effort]
        if resume:
            cmd += ["--resume", resume]
        elif session:
            cmd += ["--session-id", session]
        else:
            cmd += ["--no-session-persistence"]
        return cmd

    def _run(self, cmd, prompt, env):
        import claude_accounts
        if self._stopped():
            # its heads restarted (service.watch_brains) while it built the prompt: the new ones have it, not this one
            raise RuntimeError("the heads were restarted: the turn was not sent")
        procs = getattr(self.runner, "procs", None)
        r = claude_accounts.run_cli(cmd, run=lambda c, **kw: run_tree(c, procs=procs, **kw),
                                    input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    cwd=self.dir, env=env, timeout=TURN_TIMEOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if self._stopped():
            raise RuntimeError("the heads were restarted: the turn's claude was stopped")
        try:
            out = claude_accounts.cli_json(r.stdout)
        except ValueError:
            out = {"is_error": True, "result": (r.stdout or r.stderr or "no answer").strip()[-500:]}
        if isinstance(out, dict) and out.get("is_error") and not out.get("result"):
            # a run the CLI stopped itself (error_max_budget_usd, error_max_turns) has no result, its reason is in errors:
            # the panel showed an empty error (21.10 Аве, Михаил)
            why = "; ".join(str(e) for e in out.get("errors") or []) or str(out.get("subtype") or "")
            out["result"] = why or "no answer"
        return out if isinstance(out, dict) else {"is_error": True, "result": str(out)[:500]}

    @staticmethod
    def capped_run(out, text=""):
        """True for a run the CLI ended itself at --max-turns (subtype error_max_turns / «Reached maximum number of turns»)."""
        return str(out.get("subtype") or "") == "error_max_turns" or "maximum number of turns" in str(text or "").lower()

    @staticmethod
    def _turn_cost(out, sess):
        """The CLI counts a resumed session's cost from its start (12.10: Ждана's second turn showed $0.0045 = $0.0037 of the
        first + $0.0008 of its own): this run's cost is the difference; the session keeps the running total."""
        total = out.get("total_cost_usd")
        if out.get("session_id") != sess.get("id") or not isinstance(total, (int, float)):
            return
        prev = float(sess.get("cost") or 0)
        sess["cost"] = total
        out["total_cost_usd"] = round(total - prev, 8) if total >= prev else total

    @staticmethod
    def _context_of(out):
        """How full its session is after this run, in tokens: every step reads it all, the last one the most."""
        u = out.get("usage") or {}
        seen = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        return int(seen / max(int(out.get("num_turns") or 1), 1) + int(u.get("output_tokens") or 0))

    def _last_actions(self, n):
        """Its last commands and what they answered (actions.jsonl, written by its bot.py), a line each."""
        try:
            path = os.path.join(self.dir, "actions.jsonl")
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                f.seek(max(0, size - 60000))
                tail = f.read().decode("utf-8", "replace").splitlines()[1 if size > 60000 else 0:]
        except OSError:
            return []
        rows = []
        for line in tail[-n:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        # «build … → sent a405430480» said nothing of what came of it: the order's end from its events, in words
        # (23.11 «Проба» e273: the chest stood, and the new session read only «sent» and «в правой сундук»)
        ends = self._order_ends({m.group(1) for a in rows for m in [ORDER_ID_RX.search(str(a.get("out") or ""))] if m})
        out = []
        for a in rows:
            said = shown(a.get("out") or "—")[:220]
            m = ORDER_ID_RX.search(str(a.get("out") or ""))
            if m and ends.get(m.group(1)) and not str(a.get("cmd") or "").startswith(("say", "tell")):
                said = shown(ends[m.group(1)])[:220]
            out.append("- %s %s → %s" % (time.strftime("%H:%M", time.localtime(a.get("t") or 0)), a.get("cmd") or "", said))
        return out

    def _order_ends(self, ids, tail=400000):
        """{order id: its end in words («Строить — готово: поставлено — стоит в мире; …»)} from its events."""
        if not ids:
            return {}
        try:
            size = os.path.getsize(self.events)
            with open(self.events, "rb") as f:
                f.seek(max(0, size - tail))
                lines = f.read().decode("utf-8", "replace").splitlines()[1 if size > tail else 0:]
        except OSError:
            return {}
        out = {}
        try:
            import scene
        except Exception:      # noqa: BLE001
            return {}
        for line in lines:
            if '"task"' not in line or not any(i in line for i in ids):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "task" and str(e.get("id")) in ids and e.get("state") in ("done", "failed"):
                try:
                    w = scene._task_words(e)
                except Exception:      # noqa: BLE001
                    w = None
                if w:
                    out[str(e["id"])] = w
        return out

    def _fix_marks(self, text=None):
        """Its lessons «X не получается» whose X the engineers fixed since (fixlog.py, 23.10): memory.md with
        the marks under them, and the marks. The memory itself is its own: the marks are only laid over it here."""
        if text is None:
            try:
                with open(os.path.join(self.dir, "memory.md"), encoding="utf-8") as f:
                    text = f.read().strip()
            except OSError:
                text = ""
        try:
            import fixlog
            return fixlog.annotate_memory(self.runner.data, self.id, text, soul=self.soul())
        except Exception:      # noqa: BLE001
            return text, []

    def _fix_news(self, marked=()):
        """What the engineers fixed since it last heard, of the orders it gives (its last commands): once, three at most;
        the orders its lesson marks already speak of are not said twice."""
        try:
            import fixlog
            seen = float(self.mem.get("fixesSeen") or time.time() - 36 * 3600)
            new = [f for f in fixlog.entries(self.runner.data) if float(f["t"]) > seen]
            if not new:
                return []
            self.mem["fixesSeen"] = max(float(f["t"]) for f in new)
            verbs, used = fixlog.order_verbs(), set()
            for a in self._last_actions(300):
                m = re.match(r"^- \d\d:\d\d (\S+)", a)
                if m:
                    w = m.group(1).lower()
                    used.update([w] if w in verbs else fixlog.keys_of(w))
            told = {k for line, _ in marked for k in fixlog.keys_of(line)}
            soul_mode = self.soul()
            lines = ["- " + fixlog.fix_text(f, soul_mode) for f in new
                     if set(f.get("orders") or []) & used and not set(f.get("orders") or []) & told][-3:]
        except Exception:      # noqa: BLE001
            return []
        if not lines:
            return []
        return [("Умельцы поправили то, чем ты пользуешься (так говорят):" if soul_mode else
                 "Что нового я теперь умею (починили инженеры, по моим приказам):")] + lines

    def _works(self):
        """Its kilns and charcoal pits the mod keeps in claudebots/works.json (ready to take, gone out, burning), and the
        village's others for its elder (villagewatch.py; 23.10 lab: crucibles lay fired in a pit kiln for three hours,
        nobody knew)."""
        try:
            import villagewatch
            return villagewatch.works_lines(self.runner.data, self.id)
        except Exception:      # noqa: BLE001
            return [], []

    def _fix_part(self, part, sent, known, extra=()):
        """The turn's section of what was fixed: its lessons' marks — in a new session they stand under the lessons in the
        memory it starts from (_memory_block), so only its signature is kept —, then once what is new of its orders.
        extra: a soul's own lessons (soulmem) as [(text, marks)]."""
        try:
            import fixlog
            fixlog.check_orders(self.runner.data)       # the residents' ORDERS.md changed: its verbs' lessons go stale
            _, marked = self._fix_marks()
            soul_mode = self.soul()
            block = fixlog.news_lines(marked, soul=soul_mode)
            if block and known is None and self._memory_on():
                sent["fixes"] = hashlib.md5("\n".join(block).encode("utf-8")).hexdigest()[:12]
            elif block:
                part("fixes", "что починили", block)
            if extra:
                part("fixsoul", "что поправили", fixlog.news_lines(list(extra), soul=True))
            part("fixnews", "что нового", self._fix_news(list(marked) + list(extra)))
        except Exception:      # noqa: BLE001
            pass

    def _memory_block(self):
        """The start of a new session: its squeezed memory (with the fixes' marks under its lessons) and its last
        commands as they were."""
        parts = []
        kept, _ = self._fix_marks()
        if kept:
            at = self.mem.get("memoryAt")
            parts += ["Твоя память (её сжал ты сам%s; давнее в ней короче):" % (
                time.strftime(" в %H:%M %d.%m", time.localtime(at)) if at else ""), kept]
        acts = self._last_actions(MEMORY_ACTIONS)
        if acts:
            parts += ["Мои последние команды и их итоги (по журналу, точно):"] + acts
        if parts:
            parts.append("— Новый ход —")
        return "\n".join(parts)

    def _squeeze(self, sess, persona, env):
        """Its session is full (or its instructions changed): the agent rewrites its memory short — memory.md, the start of
        its next session; the oldest goes. Not written (an error, too short) — the memory before stays."""
        self.state = "memory"
        t0 = time.time()
        rec = {"t": round(t0, 1), "memory": "squeeze", "ctx": sess.get("ctx"), "sessionTurns": sess.get("turns")}
        squeeze = MEMORY_SQUEEZE
        if self.soul():                     # the soul keeps what it lived, in its words; places live in its memory
            import soul
            squeeze = gender_forms(soul.SQUEEZE % soul.SQUEEZE_WORDS, bool(self.entry.get("female")))
            if self._commune():             # (all common: the old accounts let go — commune.py)
                import commune
                squeeze += "\n" + commune.SQUEEZE
        try:                                # the names with gender; without a soul also who gave what to whom (memguard.py)
            import memguard
            if self.soul():                 # (a soul writes no handovers: the journals keep them, 22.11)
                note = memguard.squeeze_names(self.runner.data, self.id)
            else:
                note = memguard.squeeze_note(self.runner.data, self.id)
            if note:
                squeeze += "\n" + note
        except Exception:      # noqa: BLE001 — the squeeze goes on without it
            pass
        try:                                # promises let go by the ones they were given to: not written again (e267)
            import relhint
            note = relhint.squeeze_note(self.runner.data, self.id)
            if note:
                squeeze += "\n" + gender_forms(note, bool(self.entry.get("female")))
        except Exception:      # noqa: BLE001
            pass
        try:                                # what was lifted of its prohibitions and waits: not written again (memrules.py)
            import memrules
            note = memrules.squeeze_note(self.runner.data, self.id)
            if note:
                squeeze += "\n" + gender_forms(note, bool(self.entry.get("female")))
        except Exception as ex:      # noqa: BLE001 — the squeeze goes on without it
            self.error = "memrules: %s" % ex
        _, marked = self._fix_marks()
        if marked:                          # its lessons that were fixed since: rewritten by what came of them (fixlog.py)
            import fixlog
            squeeze += "\n" + "\n".join(fixlog.news_lines(marked, soul=self.soul())) + "\n" + (
                MEMORY_FIXED_SOUL if self.soul() else MEMORY_FIXED)
        try:
            out = self._run(self._cmd(sess.get("model") or DEFAULT_MODEL, persona, 2, resume=sess["id"]), squeeze, env)
            if out.get("is_error") and "conversation found" in str(out.get("result") or "").lower():
                # Its session lives under the other Claude profile (17.10 15:03 the account was switched; 15:12 Клод, Аве,
                # Михаил: «No conversation found», e151 — their memory stayed hours old). Squeezed from what is written
                # down instead: its memory, its commands since and what they answered.
                rec["from"] = "journal"
                acts = self._last_actions(MEMORY_JOURNAL)
                try:
                    with open(os.path.join(self.dir, "memory.md"), encoding="utf-8") as f:
                        kept = f.read().strip()
                except OSError:
                    kept = ""
                prompt = "\n".join(["[память] Прежний разговор недоступен (сменился аккаунт). Вот что записано:",
                                    "Твоя память:", kept or "— пусто —", "Твои команды с тех пор и их итоги:"] +
                                   (acts or ["— нет —"]) + [squeeze])
                out = self._run(self._cmd(sess.get("model") or DEFAULT_MODEL, persona, 2), prompt, env)
            self._turn_cost(out, sess)
            text = str(out.get("result") or "").strip()
            ok = not out.get("is_error") and len(text.split()) >= 30
            rec.update(ok=ok, cost=out.get("total_cost_usd"), sec=round(time.time() - t0, 1), words=len(text.split()),
                       result=("сжал память: %d слов" % len(text.split())) if ok else ("память не сжата: " + text[:300]))
            if ok:
                jsonio.write_text(os.path.join(self.dir, "memory.md"), text + "\n")
                self.mem["memoryAt"] = round(t0, 1)
        except Exception as ex:      # noqa: BLE001
            rec.update(ok=False, result="память не сжата: %s" % ex, sec=round(time.time() - t0, 1))
        if rec.get("ok"):
            try:                            # what was told lifted is in the new memory now: told no more
                import memrules
                memrules.squeezed(self.runner.data, self.id)
            except Exception as ex:      # noqa: BLE001 — the memory itself is written
                self.error = "memrules: %s" % ex
        self.mem["session"] = None          # a new session next turn either way: an overfull one costs five times as much
        self.mem["squeezes"] = self.mem.get("squeezes", 0) + 1
        self._save_mem()
        self.log(rec)
        try:                                # its journal of commands kept short
            path = os.path.join(self.dir, "actions.jsonl")
            if os.path.getsize(path) > 1000000:
                with open(path, encoding="utf-8", errors="replace") as f:
                    keep = f.readlines()[-3000:]
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(keep)
        except OSError:
            pass
