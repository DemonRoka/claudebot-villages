"""Part of brains.py (stage Д4, 28.11): the village elder's turns: all-call, quiet, errands, gathering, kilns.

Not importable alone: brains.py executes this file into its own namespace (exec, in the order of brains.PARTS),
so every name here lives in the module `brains`: tests' patch.object(brains, ...) and `brains.X` work as before.
"""
if False:       # never runs: tells the compiler which names brains.py imports, so `re.sub(...)` compiles as in one file
    import functools, glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid, ctl, jsonio, routine, village, villageline, mind


class _BrainElder:
    """Methods of Brain (stage Д4): the village elder's turns: all-call, quiet, errands, gathering, kilns. A mixin: Brain (brains.py) inherits it; no state of its own."""

    def _mark_elder(self, batch):
        """A player's line from the elder of this resident's village (village.player_elders; 10.11: testers
        are the villages' elders, the residents listen to them): the event gets «elder» — the village's name — and the
        agent reads it as the elder's word (ctl.format_event, scene._chat_words)."""
        chats = [e for e in batch if e.get("type") == "chat" and not e.get("fromBot") and e.get("from")]
        bots = [e for e in batch if e.get("type") == "chat" and e.get("fromBot")]
        if not chats and not bots:
            return
        try:
            import village
            board = village.load(self.runner.data)
            vid = village.place_of(board, self.id)
            mode = village.governance(board, vid)[0] if vid is not None else "each"
            for e in chats:
                v = village.elder_of(board, e["from"], self.id)
                if v and mode == "each":
                    # «каждый сам» (17.11): the elder's line is a neighbour's request, not the village's word — no «elder» mark,
                    # so no errand/plan, no hold over the routine, no goal от=: only a light note (ctl.format_event, scene)
                    e["elderFree"] = v["name"]
                elif v:
                    e["elder"] = v["name"]
                    if e.get("toBot"):          # (said to another resident: no word to this one, e14)
                        self.elder_word_at = time.time()
            # A resident the admin made the head (office «elder»), with «староста ведёт»: its word is the village's word as a
            # player-elder's is (17.11: «все слушают его»). Not for its own line, nor in a village ruled «каждый сам».
            if vid is not None and mode == "elder":
                heads = {str((board["members"].get(k) or {}).get("name") or "").casefold(): k
                         for k in village.resident_elders(board, vid) if k != str(self.id)}
                for e in bots:
                    k = heads.get(str(e.get("fromBot") or "").casefold())
                    if k:
                        e["elderBot"] = village.village_of(board, vid)["name"]    # (not «elder»: that is a player's word, its goals от=)
        except Exception:      # noqa: BLE001 — a mark, never a broken turn
            pass

    def _rule_each(self, board, v):
        """The village v is ruled «каждый сам» (village.governance): the elder's line is no word of the village's."""
        try:
            return village.governance(board, v["id"])[0] == "each"
        except Exception:      # noqa: BLE001
            return False

    def _named_ids(self, text):
        """The ids of the bots a line names, in any case and anywhere in it («Лука», «Луке», «марфу»)."""
        words = re.findall(r"[а-яёa-z]+", str(text or "").lower().replace("ё", "е"))
        out = set()
        for b in self.runner.entries:
            for name in [b.get("name")] + list(b.get("aliases") or []):
                name = str(name or "").lower().replace("ё", "е")
                if len(name) < 3:
                    continue
                stem = name[:-1] if name[-1:] in "аяьйо" else name
                # (a cut stem is no name by itself: «лук» is an onion, «Лука», «Луке», «Луку» are him)
                least = len(stem) + (1 if stem != name else 0)
                if any(w.startswith(stem) and least <= len(w) <= len(name) + 2 for w in words):
                    out.add(b["id"])
        return out

    def _asked_elder(self, who, since):
        """The resident who last asked `who` a question since `since` (its say to them with «?»), or None: the elder's
        unnamed «мне», «да», «туда» right after answers that one."""
        best, at = None, since
        low = str(who).casefold()
        for b in self.runner.entries:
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
                if s.get("type") != "say" or float(s.get("t") or 0) <= at or "?" not in str(s.get("text") or ""):
                    continue
                if low in (str(s.get("to") or "").casefold(), str(s.get("re") or "").casefold()) \
                        or str(s.get("text") or "").casefold().startswith(low):
                    best, at = b["id"], float(s.get("t") or 0)
        return best

    def _called_other(self, e):
        """A neighbour's line aloud that calls someone else first («PlayerA, миска с похлёбкой от Луки, я тебе её
        отдала»): the mod took it for this bot's because its name stands in it («Луки»); it is for the one called, this bot
        only hears it. 13.11 «Проба» e57: Марфа's line to PlayerA was taken by Лука (and the panel's chat showed it as
        «Марфа → Лука»)."""
        m = re.match(r"^\s*@?([A-Za-zА-Яа-яЁё0-9_]{2,24})\s*[,!:]", str(e.get("text") or ""))
        if not m:
            return
        word = m.group(1)
        mine = str(self.entry.get("name") or "")
        low, me = word.lower(), mine.lower()
        if me and (low == me or (len(low) >= 4 and low[:4] == me[:4])):
            return                          # it is called itself
        try:
            names = ctl.known_names()
            who = ctl.real_name(word, names) or next((n for n in names if n.lower() == low), None)
        except Exception:      # noqa: BLE001
            who = None
        if who and who.lower() != me:
            e["toBot"] = False
            e["elderTo"], e["elderHow"] = who, "called"      # (ctl.format_event: «it is for …»)
            e.pop("why", None)

    def _elder_all(self, e):
        """The elder's line with no resident's name (11.11 Проба, «валундрагм»: the elder's «сделайте нож и добудьте рогоз»,
        «собирайте семена» went to the one resident nearest, the others read «no name, most likely not yours» and kept
        silent): for every resident of the elder's village within earshot (why «group», «elderAll»), each in its turn
        (_maybe_wait) seeing what the neighbours answered (_answered). Not when the elder goes on a talk — their line
        just before (ELDER_THREAD) named a resident, or a resident has just asked them something: then it is that one's.
        Also: a line for the whole village for good («передай всем, что …», «запомните …») is written down as the elder's
        word (village.add_elder_word, e3) and the event gets its number («elderWord»)."""
        who = e.get("from")
        if not who or e.get("tab") or e.get("handled"):
            return
        try:
            board = village.load(self.runner.data)
            v = village.elder_of(board, who, self.id)
        except Exception:      # noqa: BLE001 — a mark, never a lost event
            return
        if not v:
            return
        if self._rule_each(board, v):
            return                          # «каждый сам» (17.11): no standing word, no tree rule, no «for all» — the mod's own routing
        e["elderLine"] = True
        text = str(e.get("text") or "")
        now = float(e.get("t") or time.time())
        names = self._named_ids(text)
        low = str(who).casefold()
        before = [h for h in getattr(self, "elder_heard", []) if h[1] == low and now - h[0] < ELDER_THREAD]
        self.elder_heard = (before + [(now, low, names, len(text))])[-12:]
        if (names == {self.id} and not e.get("toBot") and e.get("place") is None and e.get("via") != "panel"
                and e.get("why") not in ("place", "private")):
            # 13.11 Проба: «ярополк 3. Этап второй…» from 100 m away reached him as «not to bot» (the mod gave no why) — the
            # elder's line that names only this resident is his, near or far
            e["toBot"], e["why"] = True, "name"
        try:
            word = village.standing_word(text)
            if word:
                e["elderWord"] = village.add_elder_word(self.runner.data, v["id"], word, who, line=e.get("line"))
        except Exception:      # noqa: BLE001
            pass
        try:                                # «фруктовые деревья не рубим», «орех не трогайте»: a rule the felling keeps (13.11)
            rule = village.parse_tree_words(text)
            if rule and not e.get("treeRule") and e.get("via") != "treerule":
                village.set_tree_rule(self.runner.data, v["id"], rule, who, text)
                e["treeRule"] = True
        except Exception:      # noqa: BLE001
            pass
        if names or e.get("why") in ("name", "place") or e.get("place") is not None or e.get("via") == "panel":
            return
        many = bool(ELDER_MANY.search(text.lower().replace("ё", "е")))
        cont = self._burst_owner(before, text, now)
        if cont is not None:
            # 13.11 Проба: «Этап пятый: …» right after «ярополк …» is the same long word to the same resident (elderplan.py),
            # not a line for the whole village that the mod marked «group» for its «Когда…»/plural verbs
            if self.id in cont:
                e["toBot"], e["why"] = True, "talk"
                e.pop("elderAll", None)
            else:
                e["toBot"], e["why"] = False, "other"
                e["elderTo"], e["elderHow"] = self._names_of(cont), "talk"
            return
        if e.get("why") == "group" and (many or not self._loose_all(text)):
            return                          # «всем», «жители», «люди, сюда», «все идите»: the mod's everyone stands
        if not e.get("toBot") and e.get("dist") is None:
            return
        # Beyond earshot the line is no «for everyone» (that stays as it was) — but whom it is for is still read: who the
        # elder looks at, or talks with, is told, so a resident who happens to hear it knows it is not his (15.11 «Проба»
        # e118: the elder's «сделай себе лопату…» at 77 m, looking at Путята, was answered by Гостомысл, who had no name in it)
        far = not e.get("toBot") and float(e["dist"]) > ELDER_EARSHOT
        # e14 (12.11 Проба 18:06–18:07): the elder «марфа чем занята», then «соди в пруду», «возле грядок», «все иди»
        # looking at Марфа — Лука read them as the elder's orders to him («набрать воды в ведро?», «иду к грядкам»).
        # Whom the elder looks at, or the one they named just now, or the one who has just asked them: the line is that
        # one's, and the others hear it as not theirs. A line for many («собирайте», «идите») stays the village's.
        partner, how = None, None
        seen = self._looked_at(e)
        last = next((h for h in reversed(before) if h[2]), None)
        if seen is not None and not many:
            partner, how = {seen}, "look"
        elif last and not many:             # a talk with the one they named just now goes on
            partner, how = set(last[2]), "talk"
        else:
            asker = self._asked_elder(who, now - ELDER_THREAD / 2)
            if asker is not None:           # the answer to the one who has just asked them
                partner, how = {asker}, "asked"
        if partner:
            if self.id in partner:
                if far:
                    return
                e["toBot"], e["why"] = True, how
            else:
                e["toBot"], e["why"] = False, "other"
                e["elderTo"], e["elderHow"] = self._names_of(partner), how
            return
        if e.get("why") == "group" or far:
            return
        e["toBot"], e["why"], e["elderAll"] = True, "group", True

    def _note_heard(self, e):
        """A player's line, heard by this resident: for whom it was — this one (a name, a look, a talk, «всем», a private
        line or the resident's tab) or another, named (24.11 «Проба»: «Ульяна, … скуй наконечники» heard 11 m off by a
        neighbour who took the errand). The mark `elderTo` («сказано <кому>») is set here when the line names another
        resident and the mod gave no more; the record is read by errandguard.check (the hard guard of «от=»)."""
        who = e.get("from")
        if not who or e.get("fromBot") or e.get("handled"):
            return
        try:
            text = str(e.get("text") or "")
            names = self._named_ids(text)
            private = bool(e.get("private") or e.get("tab") or e.get("why") == "private")
            to_me = bool(e.get("toBot")) or private
            # a line in the place's chat that calls another resident by name, not this one: for that one
            if (names and self.id not in names and not private and e.get("why") not in ("look", "asked", "talk")
                    and (not e.get("toBot") or e.get("why") == "place")):
                to_me = False
            other = ""
            if not to_me:
                other = str(e.get("elderTo") or "")
                if not other and names and self.id not in names:
                    other = self._names_of(names)
                    if e.get("toBot") is False:
                        e["elderTo"], e["elderHow"] = other, "name"      # (scene._chat_words: «сказано <кому>, не тебе»)
            import errandguard
            errandguard.note(self.runner.data, self.id, who, to_me, other, t=e.get("t"))
        except Exception:      # noqa: BLE001 — a mark, never a lost event
            pass

    def _burst_owner(self, before, text, now):
        """The ids the elder's unnamed line goes on a long word to (elderplan.py): their last line naming a resident within
        ELDER_THREAD, and this one is long (or follows the line before it within 20 s) and calls nobody «всем». None: no."""
        last = next((h for h in reversed(before) if h[2]), None)
        if last is None or not before:
            return None
        words = re.findall(r"[а-яёa-z]+", text.lower().replace("ё", "е"))
        if any(w in ELDER_ALL_WORDS for w in words[:6]):
            return None
        import elderplan
        # (a short line after short ones — «все иди» after «соди в пруду», the mod's look — is no part of a long word)
        if len(text) >= elderplan.LONG_LINE or (before[-1][3] >= elderplan.LONG_LINE and now - before[-1][0] < ELDER_QUIET):
            return set(last[2])
        return None

    def _elder_quiet(self, e, now=None):
        """How long the resident waits before the turn for the elder's line e: 0 — as usual; else seconds until the elder
        has been silent ELDER_QUIET (a long word, written line by line: the turn reads it whole), at most ELDER_BURST_MAX
        from its first line."""
        if (e.get("type") != "chat" or not e.get("elderLine") or not e.get("toBot") or e.get("fromBot")
                or e.get("why") not in ("name", "talk", "look", "asked") or e.get("tab") or e.get("private")):
            return 0
        import elderplan
        now = time.time() if now is None else now
        who = str(e.get("from") or "").casefold()
        b = getattr(self, "elder_burst", None)
        long_line = len(str(e.get("text") or "")) >= elderplan.LONG_LINE
        if b and b["who"] == who and now - b["t"] < ELDER_BURST_GAP:
            b["t"], b["n"], b["long"] = now, b["n"] + 1, b["long"] or long_line
        else:
            b = self.elder_burst = {"who": who, "t0": now, "t": now, "n": 1, "long": long_line}
        if not b["long"]:
            return 0
        return max(DEBOUNCE, min(now + ELDER_QUIET, b["t0"] + ELDER_BURST_MAX) - now)

    def _elder_errand(self, batch):
        """The turn's batch: the elder's lines of one word become one message (elderplan.merge_batch); a long word with
        stages is written down as an errand of the resident (brain/elderplan.json) — its line is in every turn."""
        try:
            import elderplan
            batch[:] = elderplan.merge_batch(batch)
            for e in batch:
                text = str(e.get("text") or "")
                if (elderplan.is_burst_line(e) and len(text) >= 200 and e.get("why") in ("name", "talk", "look", "asked", "panel")
                        and not e.get("elderAll")):
                    names = [self.entry.get("name")] + list(self.entry.get("aliases") or [])
                    pl = elderplan.store(self.runner.data, self.id, e.get("from"), e.get("elder"), text, names)
                    if pl:
                        e["errand"] = len(pl["stages"])
        except Exception as ex:      # noqa: BLE001 — the elder's word is never lost for an error here
            self.error = "elderplan: %s" % ex

    def _elder_gather(self, batch):
        """The elder's word to the residents (gather.py; 13.11 «Проба» «Зарево»: «НПС не ответили старосте»):
        - «подойдите ко мне» — the walk to the elder starts by itself, as the resident's own order (`go`): «наколю и приду»
          was never a walk (e["come"]: started / near / no);
        - a line to everyone near — ONE of them, the nearest to the elder, answers aloud, the rest act in silence
          (e["ack"] True/False, e["ackBy"]);
        - «начало деревни будет у …» — the elder's word about the centre: written down for the village (a standing word) and
          answered with the command that sets it (e["centre"])."""
        try:
            import gather
            import village
            board = None
            for e in batch:
                if e.get("type") != "chat" or not e.get("elder") or not e.get("toBot") or e.get("fromBot"):
                    continue
                text, who = str(e.get("text") or ""), e.get("from")
                if board is None:
                    board = village.load(self.runner.data)
                v = village.elder_of(board, who, self.id)
                if not v:
                    continue
                if (e.get("elderAll") or e.get("why") == "group") and isinstance(e.get("pos"), list):
                    sp = gather.speaker(self.runner.data, self.runner.entries, v["id"], e["pos"], ELDER_EARSHOT)
                    if sp is not None:
                        e["ack"] = sp == self.id
                        e["ackBy"] = self._names_of({sp})
                if gather.centre(text):
                    e["centre"] = True
                    if not e.get("elderWord"):
                        e["elderWord"] = village.add_elder_word(self.runner.data, v["id"], text[:300], who, line=e.get("line"))
                if gather.calls(text) and not e.get("handled"):
                    done = getattr(self, "gathered", None)
                    if done is None:
                        done = self.gathered = set()
                    key = (who, e.get("line"), text[:60])
                    if key in done:
                        continue
                    done.add(key)
                    # the routine holds off while the elder gathers them: they came and were led off again in 20 s
                    # (15.11 «Проба» валундрагм, «все сюда, собрание»; the player: the routine must not pull them away)
                    gather.hold_routine(self.dir)
                    if e.get("dist") is not None and float(e["dist"]) <= gather.NEAR:
                        e["come"] = "near"
                    else:
                        ok, out = gather.go_to(self.dir, who)
                        e["come"], e["comeWhy"] = ("started" if ok else "no"), out
                elif gather.leads(text) and not e.get("handled") and not e.get("elderAll") and e.get("why") != "group":
                    # «пойдем покажу где торф» (e206): the walk behind the elder starts by itself, as for «подойдите»
                    done = getattr(self, "gathered", None)
                    if done is None:
                        done = self.gathered = set()
                    key = (who, e.get("line"), text[:60])
                    if key in done:
                        continue
                    done.add(key)
                    ok, out = gather.follow_to(self.dir, who)
                    e["come"], e["comeWhy"] = ("lead" if ok else "leadNo"), out
        except Exception as ex:      # noqa: BLE001 — the elder's word is never lost for an error here
            self.error = "gather: %s" % ex

    def _elder_unload(self, e):
        """The elder's word to unload the bags («жители, освободите сумки», «все разгрузитесь» — 16.11 «Проба» e170, the elder:
        it was done by the one named only): written down for the whole village (bagtidy.elder_word), every resident's routine
        unloads its bag by it, heard or not; a line that asks only that wakes no agent (handled — the owner's rule: a word
        to all must not wake every agent)."""
        try:
            import bagtidy
            if not bagtidy.is_unload_word(e.get("text")):
                return
            board = village.load(self.runner.data)
            v = village.elder_of(board, e.get("from"), self.id)
            if v and self._rule_each(board, v):
                return                      # «каждый сам» (17.11): the elder's «освободите сумки» is no order for all
            only = bagtidy.elder_word(self.runner.data, self.id, e, village.load(self.runner.data),
                                      self._named_ids(e.get("text")))
            if only and not e.get("handled"):
                e["handled"] = "unload"
        except Exception as ex:      # noqa: BLE001 — the elder's word is never lost for an error here
            self.error = "unload: %s" % ex

    def _elder_level(self, batch):
        """The elder's word to level ground («снести холмы выше 111 к западу от склада», 15.11 «Проба» Зарево — Путята «не
        видел холмы»): the levelling begun (or joined) by the code at once, its first part a walk there and a look
        (levelwork.py); a word without the height or the place — what is missing asked (e["level"])."""
        try:
            import levelwork
            for e in batch:
                if e.get("type") != "chat" or not e.get("elder") or not e.get("toBot") or e.get("fromBot"):
                    continue
                out = levelwork.elder_word(self.runner.data, self.id, e)
                if out:
                    e["level"] = out
        except Exception as ex:      # noqa: BLE001 — the elder's word is never lost for an error here
            self.error = "level: %s" % ex

    def _elder_kiln(self, batch):
        """The elder's word «здесь печная / зона обжига / здесь будем обжигать», said where they stand (gather.kiln_zone,
        15.11 «Проба» Зарево — the elder: «вот здесь, осмотрись, это печная», Ульяна «новых ям не вижу… где твоя печная
        зона?»): the nearest neighbour's code looks at the spot (flat? burnable near? a path, a door, a store?) and enters
        the firing zone — on the map and in «Мир → Зоны» — or says why not and where near it is possible (e["kiln"])."""
        try:
            import gather
            import kilnsite
            for e in batch:
                if e.get("type") != "chat" or not e.get("elder") or not e.get("toBot") or e.get("fromBot"):
                    continue
                if not gather.kiln_zone(e.get("text")):
                    continue
                out = kilnsite.elder_word(self.runner.data, self.id, e, self.runner.entries)
                if out:
                    e["kiln"] = out
        except Exception as ex:      # noqa: BLE001 — the elder's word is never lost for an error here
            self.error = "kiln: %s" % ex
