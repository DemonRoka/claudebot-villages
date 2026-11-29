"""Part of macros.py (stage Д4, 28.11): shed, putaway, firewood, trees, where, pits, logs, chamber.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


SHED_STORE_FAR = 200    # a thing the game does not lay on the ground is carried to a store this far (soft cap), else kept in the bag
SHED_STORE = 48        # a store farther than this: the junk is not carried there, it is left at the feet
def _yard_lay(code, n, used=None):
    """The lay steps of n of code onto the village's yard (yard.shed_steps; used — the cells this shed laid in already),
    or [] — no yard known."""
    try:
        import woodpile
        import yard
        return yard.shed_steps(woodpile._ctx(), code, n, used)
    except Exception:      # noqa: BLE001 — no yard known: the old way
        return []


@skill("shed", "<код>:<n> …", "лишнее из полной сумки: на склад, иначе под ноги", "склад")
def s_shed(words, kv):
    """The bag's junk (bagjunk.py, 25.10 «Железный Брод»: bags full of flowers, soil and tree seeds, gives refused): each
    into a store with room near by the census — what stays in the bag is kept (keep=) — else dropped at the feet; what is
    left lying, said aloud.
    nodrop=true (the unload of the bag, bagtidy.py — 16.11 «Проба» e170): every code but the junk (flowers, soil, forest
    floor, peat, sand, gravel — those as without the flag) goes to the census's store with room within SHED_STORE_FAR (firewood
    and logs to the woodpile and the stack as always), else onto the village's yard as a pile, else it stays in the bag with
    its reason — never at the feet; tree seeds with no store stay. No store with room at all — the village's mark «места
    нет» (village.mark_full: occupation.stores_grow makes a new store).
    report=true: what went and what stayed said aloud in a line (the elder asked)."""
    here = bot_pos()
    carried = {}
    for c, k in bag_items():
        carried[c] = carried.get(c, 0) + k
    known = bool(here) and census_known()
    nodrop = str(kv.get("nodrop", "")).lower() in ("1", "true", "да", "yes")
    report = str(kv.get("report", "")).lower() in ("1", "true", "да", "yes")
    stored, full = [], []                   # (nodrop: the codes sent to a store; those no store has room for)
    steps, left, kept = [], [], []
    laid = set()                            # (the yard's cells this shed lays in: one kind a cell)
    lays = {}

    def lay_now(code, n):
        if (code, n) not in lays:
            lays[(code, n)] = _yard_lay(code, n, laid)
        return lays[(code, n)]
    for w in words:
        # «shed flint» with no :N is all of it (15.11 «Проба» Гостомысл: «shed bowl-red-raw», «shed flint» — «в сумке нет»,
        # rpartition put the whole word into n and the code was empty)
        code, _, n = str(w).rpartition(":") if re.search(r":\d+$", str(w)) else (str(w), "", "")
        code = code.lstrip("=")
        n = min(int(n) if n.isdigit() else carried.get(code, 0), carried.get(code, 0))
        if not code or n <= 0:
            continue
        if re.match(r"^(firewood|log-placed-)", code):
            # never on the ground: firewood onto the woodpile, logs into a store or onto the stack (woodpile.py, 27.10)
            import woodpile
            more, why = woodpile.shed_steps(woodpile._ctx(), code, n)
            if more:
                steps += _no_second_walk(steps, more)
            else:
                kept.append("%s: %s" % (code, why))
            continue
        # Loose earth is no stock to keep in a store: it lies everywhere, the work that wants it digs it (24.11 «Тест-100»
        # e17/e19: a young village's one basket of 8 places held soil among its flint and copper, «склады полны» for what
        # cannot lie on the ground — clay, dry grass). Down at the feet: the body does not take it up again walking (Body.cs).
        earth = bool(re.match(r"^(soil-|forestfloor|gravel-|sand-)", code))
        alt = store_with_room(code, here) if known and not earth else None
        # What the game does not lay on the ground (dry grass, clay…) is never thrown down — it would be gone in minutes
        # (layable.json, 15.11): a store with room however far, else it stays in the bag with the reason said
        nolay = layable.can_lay(code) is False and not layable.vanishes_ok(code)
        strict = nodrop and not re.match(r"^(flower-|soil-|forestfloor-|peat-|gravel-|sand-)", code)
        if alt and (dist(alt, here) <= SHED_STORE or ((nolay or strict) and dist(alt, here) <= SHED_STORE_FAR)):
            more = by_census(alt, "=" + code, n)
            for s in more:
                if s.get("do") == "store":
                    s["keep"] = carried[code] - n
            steps += _no_second_walk(steps, more)
            stored.append((code, n))
        elif strict and not code.startswith("treeseed-") and not lay_now(code, n):
            # the unload keeps it: no store with room within reach (none at all — the village's mark for a new one)
            if not alt and known:
                full.append(code)
            kept.append("%s — %s" % (code, "склады полны" if not alt else "склад с местом дальше %d м" % SHED_STORE_FAR))
        elif code.startswith("treeseed-"):
            continue                        # never on the ground: planted, or kept till a store has room (25.10)
        elif lay_now(code, n):
            # a pile on the village's yard, not thrown down: the census sees it as the village's stock (14.11:
            # «класть на землю… и не забывать об этих вещах, чтобы потом подобрать»)
            lay = lay_now(code, n)
            laid |= {tuple(c[:3]) for s in lay for c in s.get("cells") or []}
            steps += lay
        elif nolay:
            kept.append(layable.why_not(code) + ("; ближний склад с местом — дальше %d м" % SHED_STORE_FAR if alt else ""))
        else:
            steps.append({"do": "drop", "what": "=" + code, "n": n, "optional": True})
            try:
                import scene
                left.append((code, "%s ×%d" % (scene.ru_name(code) or code, n)))
            except Exception:      # noqa: BLE001
                left.append((code, "%s ×%d" % (code, n)))
    if full:
        try:                                # the stores have no room for it: the village grows a store (occupation.stores_grow)
            village.mark_full(ctl.data_path(), me()["id"], me().get("name") or "", full[:6])
        except Exception:      # noqa: BLE001
            pass

    def ru(code):
        try:
            import scene
            return scene.ru_name(code) or code
        except Exception:      # noqa: BLE001
            return code
    if report:
        went = ", ".join(dict.fromkeys(ru(c) for c, _n in stored))
        line = ("Разгружаю сумку: на склад — %s; нужное оставляю." % went if went else "")
        if full:
            line += (" " if line else "") + ("Склады полны — %s класть некуда, нужно новое хранилище (короб, сундук)."
                                            % ", ".join(dict.fromkeys(ru(c) for c in full[:4])))
        if line:
            steps.append({"do": "say", "text": line, "optional": True})
            if all(s.get("do") == "say" for s in steps):
                # only the words: the deed is no unload (its ok pattern fails — set aside, not tried in a circle)
                return chain(steps, "склады полны: " + ", ".join(full[:6]))
    if not steps:
        raise Fail(("под ноги не бросаю, остаётся в сумке — %s" % "; ".join(kept)) if kept else
                   "убирать нечего: %s в сумке нет" % ", ".join(str(w) for w in words))
    news = _shed_news([c for c, _t in left])
    # Loose earth has no store at all (storeall leaves it in the bag): «склады тоже» is no word for it (24.11 «Тест-100»
    # e1: the overseer read «Сумка полна, склады тоже — … земля ×23» as the stores full of soil)
    earth = [t for c, t in left if c in news and re.match(r"^(soil-|forestfloor|gravel-|sand-)", c)]
    left = [t for c, t in left if c in news and t not in earth]
    label = "лишнее из сумки: " + ", ".join(str(w).split(":")[0] for w in words)
    if left or earth:
        # What stays at the feet is the body's own record, not a line of talk (26.11 «Тест-100» e7): a say step with no one named
        # went to «the one it talks with now» — «Лишнюю землю оставляю тут: земля ×1» landed in a neighbour's tab (a letter,
        # «лично») or aloud. It is said in words only when the elder asked for the report; else it rides in the order's label,
        # which the resident reads in the end of the order.
        text = (("Сумка полна, склады тоже — оставляю тут лишнее: %s." % ", ".join(left + earth)) if left
                else ("Лишнюю землю оставляю тут: %s." % ", ".join(earth)))
        if report:
            steps.append({"do": "say", "to": "near", "text": text, "optional": True})
        else:
            label += " (" + ("оставлено у ног: " + ", ".join(left + earth)) + ")"
    return chain(steps, label)


SHED_SAID_EVERY = 1800      # what was said aloud as left at the feet is not said again this soon


def _shed_news(codes):
    """The codes of `codes` not said aloud as left at the feet within SHED_SAID_EVERY (they are noted as said now): the line
    was said at every shed, «земля ×2» … «×9» in the chat within minutes (15.11 «Проба» Ульяна, e114)."""
    path = os.path.join(ctl.data_path(), "claudebots", str(me()["id"]), "brain", "shed-said.json")
    now = time.time()
    said = jsonio.read(path, {}, kind=dict)
    said = {c: t for c, t in said.items() if now - float(t) < SHED_SAID_EVERY}
    news = [c for c in codes if c not in said]
    for c in news:
        said[c] = now
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(said, f)
    except OSError:
        pass
    return set(news)


AGENT_TOOK_WINDOW = 600     # what its agent took out of a store this lately is not the routine's to put back


def agent_took_lately(code, now=None, data=None, bot=None):
    """Its agent (an order of its own, id «a…») took `code` out of a store within AGENT_TOOK_WINDOW — events.jsonl.
    data/bot: another's look (the board's carry_home asks it before offering the deed this refuses)."""
    now = time.time() if now is None else now
    try:
        import scene
        rows = scene.tail_lines(scene.events_path(data or ctl.data_path(), me()["id"] if bot is None else bot), 131072)
    except Exception:      # noqa: BLE001
        return False
    rx = re.compile(r"took (\d+ of \d+ =?)?%s\b" % re.escape(code))
    for e in reversed(rows or []):
        if float(e.get("t") or 0) < now - AGENT_TOOK_WINDOW:
            break
        if str(e.get("id") or "").startswith("a") and e.get("state") in ("done", "ok") and rx.search(str(e.get("msg") or "")):
            return True
    return False


def routine_took_lately(code):
    """How much of `code` the routine (an order of its own, id «r…») took out of a store within TAKEN_KEEP — its note (routine.took_note)."""
    try:
        import routine
        rc = routine.Ctx(ctl.data_path(), me()["id"], ctl.bots_list())
        rc.rt = routine.Routine(ctl.data_path(), me()["id"])
        return routine.taken_held(rc).get(code, 0)
    except Exception:      # noqa: BLE001 — no judging: put away as before
        return 0


def bag_word_code(phrase, have):
    """The code of the bag's thing a Russian phrase names («торфяной брикет» → peatbrick), or Fail saying what the bag holds.

    20.11 «Проба» e248: Марфа's `putaway торфяной брикет` took «торфяной» for the code, the chain's `store` steps found
    «nothing like that in my bag» and skipped, the 14 bricks stayed in her bag, and the chain ended «готово»."""
    codes = sorted(have, key=lambda c: -have[c])
    own = ctl.named_own(phrase, codes)
    if own:
        return own
    import stocks
    for part in str(stocks.normalize(phrase)).split("|"):
        part = part.strip()
        hits = [c for c in codes if stocks.matches(c, part)]
        if hits:
            return hits[0]
    raise Fail("«%s» — в сумке такого нет (по названию не нашлось). Что в сумке: %s. Имя вещи — кодом как в `bag`: putaway <код>"
               % (phrase, ", ".join("%s×%d" % (c, have[c]) for c in codes[:12]) or "пусто"))


@skill("putaway", "<код> [n=]", "отнести вещь на склад: туда, где лежит такая же, иначе в ближний склад", "склад")
def s_putaway(words, kv):
    if not words:
        raise Fail("putaway <код> [n=]")
    code = str(words[0]).lstrip("=")
    n = int(kv.get("n", 9999))
    have = {}
    for c, k in bag_items():
        if c:
            have[c] = have.get(c, 0) + k
    if re.search("[а-яё]", code, re.I):
        code = bag_word_code(" ".join(str(w) for w in words if not re.fullmatch(r"\d+", str(w))), have)
    # A code without its side (18.10 e222 Твердислав: «putaway log-placed-pine n=7» with log-placed-pine-ud x7 in the bag —
    # «nothing like that in my bag», the logs stayed): the bag's codes of it, the most first.
    variants = [] if code in have else sorted((c for c in have if c.startswith(code + "-")), key=lambda c: -have[c])
    if not kv.get("force"):
        # what the soul's goal in hand still takes stays (occupation.putaway_guard; 26.10 Железный Брод: Забава)
        try:
            import occupation
            for c in variants or [code]:
                why = occupation.putaway_guard(ctl.data_path(), me()["id"], c, None if n >= 9999 else n)
                if why:
                    raise Fail("нельзя: " + why)
        except Fail:
            raise
        except Exception:      # noqa: BLE001 — no judging: put away as before
            pass
        # The routine does not carry back what its resident's agent itself took out of a store a moment ago (13.11
        # «Проба»: Ярополк's cranberry back in 7 s, Марфа's rye taken 20:39:14 and stored again 20:39:19 — it was for
        # her stew; the routine's bag view lags, so its «keep» saw none of it).
        if os.environ.get("CLAUDEBOT_ID_PREFIX") == "r":
            for c in variants or [code]:
                if agent_took_lately(c):
                    raise Fail("нельзя: %s житель только что сам взял со склада — это ему, не на склад" % c)
        else:
            # And the other way: what the routine took out of a store for its work (the pot for a stew, the clay for a bowl) is
            # not carried back by the agent's own «на склад» a few seconds later (15.11 «Проба» Путята 11:59–12:10: «взять
            # =claypot-…-fired» and «на склад: claypot-…-fired», four times) — for half an hour, unless `force=true`.
            for c in variants or [code]:
                k = routine_took_lately(c)
                if k and (n >= 9999 or have.get(c, 0) - n < k):
                    raise Fail("нельзя: %s только что взято со склада для дела (%d шт., не дольше 30 мин) — не на склад; "
                               "если оно точно не нужно: putaway %s force=true" % (c, min(k, have.get(c, 0)), c))
    if not variants:
        return chain(store_steps(code, n, exact=True), "на склад: %s" % code)
    steps, left = [], n
    for c in variants:
        if left <= 0:
            break
        steps += _no_second_walk(steps, store_steps(c, min(left, have[c]) if left < 9999 else 9999, exact=True))
        left -= have[c]
    return chain(steps, "на склад: %s" % ", ".join(variants))


@skill("fireclear", "<x> <y> <z> [what=код]", "снять с костра готовое (то, что лежит в его выходе) и, если это еда в штуках, "
       "отнести на склад — как игрок, проходя мимо брошенного костра", "склад")
def s_fireclear(words, kv):
    # 16.11 «Проба» Зарево: «очень много костров с неснятым жареным мясом» — жарка, которую оборвал новый приказ или перезапуск,
    # оставляла готовые куски в выходе костра на сутки (firefood.py зовёт это по глазам: Eyes.cs «done <код> x<n>»).
    nums = [w for w in words if re.fullmatch(r"-?\d+", str(w))]
    if len(nums) < 3:
        raise Fail("fireclear <x> <y> <z> [what=код]: где костёр")
    pos = [int(v) for v in nums[:3]]
    code = str(kv.get("what") or "").lstrip("=")
    steps = [{"do": "fireout", "firepit": pos, "done": True}]
    if code:
        steps[0]["what"] = "=" + code
    # A pot with a meal in it is a cook's (`serve`, `meal`): it is carried, not put in a chest; food in pieces goes to the
    # store, and what the resident carried of it before stays his (keep): not a trip to the store and back for his own pocket.
    if code and not code.startswith(("claypot", "bowl", "crock")):
        mine = sum(k for c, k in bag_items() if c == code)
        more = store_steps(code, 9999, exact=True)
        for s in more:
            if isinstance(s, dict) and s.get("do") == "store":
                s["keep"] = mine
        steps += more
    return chain(steps, "снять с костра: %s" % (code or "готовое"))


@skill("firewood", "[n=16]", "наколоть дров из брёвен в сумке (топор)", "дерево")
def s_firewood(words, kv):
    n = int(kv.get("n", words[0] if words and str(words[0]).isdigit() else 16))
    # No logs in the bag: a tree felled first, as a player does — not the game's «not enough for firewood: it takes … log»
    # (21.10 lab: Велимир eight times running, an axe in his bag and a forest round him).
    if not count_in_bag("log-placed-"):
        if not count_in_bag("axe-"):
            raise Fail("колоть дрова нечем: нужен топор (tool axe), и брёвен в сумке нет")
        return chain([{"do": "chop"}, {"do": "craft", "what": "firewood", "n": n}], "дрова: срубить дерево и наколоть")
    return chain([{"do": "craft", "what": "firewood", "n": n}], "дрова")


WOOD_STEMS = [("красн", "crimsonkingmaple"), ("пурпур", "purpleheart"), ("дуб", "oak"), ("сосн", "pine"), ("сосен", "pine"),
              ("берёз", "birch"), ("берез", "birch"), ("клён", "maple"), ("клен", "maple"), ("листвен", "larch"),
              ("акаци", "acacia"), ("орех", "walnut"), ("кипарис", "baldcypress"), ("секво", "redwood"), ("эбен", "ebony"),
              ("капок", "kapok"), ("капк", "kapok")]
WOOD_RU = {"oak": "дуб", "pine": "сосна", "birch": "берёза", "maple": "клён", "larch": "лиственница", "acacia": "акация",
           "walnut": "орех", "baldcypress": "болотный кипарис", "redwood": "секвойя", "ebony": "эбеновое", "kapok": "капок",
           "purpleheart": "пурпурное", "crimsonkingmaple": "красный клён"}
TREE_LINE = re.compile(r"^(-?\d+) (-?\d+) (-?\d+) (\S+) \(([\d.]+) m(?:, (\d+) logs?)?(, young)?\)")


def wood_code(word):
    """A kind of tree by its Russian name in any form (дуб, дубы, сосен, берёзу…) or its code (oak) → the code, or None."""
    w = str(word or "").strip().lower()
    if w in WOOD_RU:
        return w
    for stem, code in WOOD_STEMS:
        if w.startswith(stem):
            return code
    return None


@skill("деревья", "[N] [порода]", "где ближайшие деревья: N штук (1 по умолчанию, до 64), порода по-русски (дуб, сосна, берёза, "
       "клён…) или любая — основание ствола x y z, порода, расстояние, сколько брёвен, молодое ли; что видно отсюда, до 128 м",
       "дерево", free=True)
def s_trees(words, kv):
    # 17.10: «команду поиска позиции ближайшего дерева (деревьев) по запросу — НПС не ищет в радиусе, а вызывает
    # команду, ему дадут координаты и что это за дерево… если запросить 10 деревьев, бот получит список». What the bot sees
    # (Vision.cs `see kind=tree`, up to 128 under the open sky: «чтобы боты не абузили… симулировать зрение игрока»).
    n, wood = 1, None
    for w in words:
        if str(w).isdigit():
            n = int(w)
        elif str(w).lower() not in ("дерево", "деревья", "деревьев", "tree", "trees"):
            wood = wood_code(w)
            if wood is None:
                raise Fail("не знаю породу «%s»: %s" % (w, ", ".join(sorted(set(WOOD_RU.values())))))
    n = max(1, min(32, int(kv.get("n", n))))
    if kv.get("wood") or kv.get("порода"):
        wood = wood_code(kv.get("wood") or kv.get("порода")) or str(kv.get("wood"))
    order = {"do": "see", "kind": "tree", "n": n}
    if wood:
        order["wood"] = wood
    st, msg = ask(order, 30)
    if st not in ("ok", "done"):
        raise Fail("не вышло посмотреть: %s" % (msg or "")[:200])
    rows, notes = [], []
    for line in (msg or "").splitlines():
        m = TREE_LINE.match(line.strip())
        if not m:
            if line.strip().startswith("("):
                notes.append(line.strip())
            continue
        code = m.group(4).split(":")[-1]
        kind = next((WOOD_RU[k] for k in sorted(WOOD_RU, key=len, reverse=True) if "-" + k + "-" in "-" + code + "-"), code)
        logs = int(m.group(6)) if m.group(6) else None
        rows.append("%d) %s — %s %s %s, %s м%s%s" % (
            len(rows) + 1, kind, m.group(1), m.group(2), m.group(3), m.group(5).split(".")[0],
            ", брёвен %d" % logs if logs is not None else "", ", молодое (рубить рано)" if m.group(7) else ""))
    what = "%s%s" % (WOOD_RU.get(wood, wood) + " — " if wood else "", "деревьев" if n > 1 else "дерево")
    import seewords
    seen_note = "; ".join(x for x in (seewords.ru_note(t) for t in notes) if x)
    if not rows:
        print("%s: отсюда не видно%s. Иди туда, где не был (scout x,z), и посмотри снова; «где …» скажет, что помнят жители."
              % (what, (" (" + seen_note + ")") if seen_note else ""))
        return None
    print("Вижу (%s, просил %d):\n%s%s" % (what, n, "\n".join(rows), ("\n(" + seen_note + ")") if seen_note else ""))
    try:                                    # into the residents' shared memory of places (poimemory.py, e150)
        import poimemory
        poimemory.record(ctl.data_path(), me()["id"], ["find", "tree"] + (["wood=" + wood] if wood else []), msg)
    except Exception:      # noqa: BLE001
        pass
    return None


def own_sightings(data, bot, codes, here, n=3):
    """Lines of the blocks of these codes (a «где» query's: prefixes, «~» — a part of the code) its own eyes saw on the way,
    nearest first: «rawclay-red-verysparse — 64372 122 63990, 140 м, 02:41»."""
    import scene
    rx = "|".join(("^" + re.escape(c)) if not c.startswith("~") else re.escape(c[1:]) for c in codes or [] if c)
    if not rx:
        return []
    out, taken = [], []
    for s in scene.seen_blocks(data, bot, rx, here):
        p = s["pos"]
        if any(math.hypot(p[0] - q[0], p[2] - q[2]) < 8 for q in taken):
            continue                        # one patch, one line
        taken.append(p)
        out.append("%s — %d %d %d%s, %s" % (s["code"], p[0], p[1], p[2], ", %d м" % s["d"] if s["d"] is not None else "",
                                            time.strftime("%H:%M", time.localtime(s["t"]))))
        if len(out) >= n:
            break
    return out


TOOL_HAVE = {"топор": "axe-", "нож": "knife-", "лопата": "shovel-", "кирка": "pickaxe-", "мотыга": "hoe-",
             "молот": "hammer-", "огниво": "firestarter", "щуп": "prospectingpick-"}


def own_ways(words):
    """«Добыть самому: `хочу брёвна 8 да` — срубить (нужен топор — есть)» — the thing's tree of skills as its own way, or
    "" when it has none."""
    try:
        import skilltree
        hit = skilltree.find(" ".join(str(w) for w in words if not str(w).isdigit()), ctl.data_path())
        if not hit or hit[0] != "tree":
            return ""
        t = skilltree.TREES[hit[1]]
        bag = [str(c or "") for c, _n in bag_items()]
        ways = []
        for way in t.ways[:4]:
            if re.search(r"сосед|попрос|купить|у торгов", way.name):
                continue                    # (not its own hands: asked of others)
            needs = []
            try:
                raw = way.needs(None, 1) if not callable(way._needs) else []
            except Exception:      # noqa: BLE001
                raw = []
            for nid, _k in raw:
                pre = TOOL_HAVE.get(str(nid))
                if pre:
                    needs.append("%s — %s" % (nid, "есть" if any(c.startswith(pre) for c in bag) else "нет"))
            ways.append(way.name + (" (%s)" % ", ".join(needs) if needs else ""))
        if not ways:
            return ""
        return ("Добыть самому: `хочу %s <сколько> да` — %s. Ищи и делай сам(а), спрашивать людей — только если и так "
                "не вышло (и скажи, что пробовал(а))." % (t.id, "; ".join(ways)))
    except Exception:      # noqa: BLE001 — words only
        return ""


@skill("где", "<что> [N] [с <вещь>] [r=]", "найти, как игрок: глазами отсюда и по знаниям деревни — устройство (наковальня, горн, "
       "бочка, сундук с …, сыродутная печь, угольная яма), залежь на поверхности (медь, глина, торф, тростник, ягоды…), деревья, "
       "животных, торговцев, вещи на земле, вещь на складах, места (погреб, склад…). Под землёй и под крышей не видно; "
       "поверхность — до 128 м, устройства и звери — до 64; что в закрытом — только вблизи. Не видно — иди и смотри снова", "осмотр", free=True)
def s_where(words, kv):
    # 17.10: «универсальная команда для дешёвого поиска всего… чтобы боты не абузили: руду под землёй найти
    # нельзя, поверхностные залежи — в 128 блоках, иначе перемещаться… симулировать реальное зрение игрока». Vision.cs
    # (`see`) says what is in sight; seewords.py reads the words and the village's knowledge.
    if words and str(words[0]).lower() in ("вещь", "вещи", "вещью", "item"):
        return s_whereis(words[1:], kv)         # «где вещь пила»: who holds it and where it went, by the facts (itemtrail.py)
    import seewords as sw
    if not words:
        raise Fail("где <что>: наковальня, сундук с медными слитками, бочка с водой, медь, глина, 10 дуб, овцы, торговец, "
                   "палки, погреб…")
    q = sw.parse(words, wood_code)
    if not q["kind"]:
        raise Fail("не понял, что искать («%s»): назови устройство (горн, бочка…), залежь (медь, глина…), дерево (дуб…), "
                   "зверя (овцы…), вещь (слитки, доски…) или место (погреб, склад…)" % " ".join(map(str, words)))
    data = ctl.data_path()
    here = bot_pos()
    bot = me()["id"]
    n = max(1, min(32, int(kv.get("n", q["n"] or 5))))
    kind = q["kind"]
    out = []
    seen = []

    def look(order):
        if kv.get("r"):
            order["r"] = int(kv["r"])
        st, msg = ask(order, 20)
        # The land in sight not loaded yet: the eyes asked for it (Vision.cs, 23.10 Милава 98 m from open clay saw none) —
        # a look again once it is in, as a player's view fills in.
        for wait in (4, 6):
            if st not in ("ok", "done") or "loading now" not in (msg or ""):
                break
            time.sleep(wait)
            st, msg = ask(order, 20)
        if st not in ("ok", "done"):
            raise Fail("не вышло посмотреть: %s" % (msg or "")[:200])
        rows, notes = sw.rows(msg)
        return rows, " ".join(sw.ru_note(x) for x in notes if x.startswith("(")).strip("; ")
    note = ""
    raw = None
    if kind in ("object", "block", "tree", "entity", "item"):
        # fruit trees by their crowns: every block of a crown is a row of `see`, one tree a row here (seewords.fruit_trees)
        order = {"do": "see", "kind": kind, "n": 32 if q.get("fruit") or q.get("crop") else n}
        if q["what"]:
            order["what"] = q["what"]
        if q["wood"]:
            order["wood"] = q["wood"]
        if q["has"]:
            order["has"] = q["has"].lstrip("~")
        if q.get("crop"):
            order["wild"] = True        # (Vision.cs: crops on farmland are beds, not seen as wild ones — e12)
        rows, note = look(order)
        if q.get("fruit"):
            raw, rows = rows, sw.fruit_trees(rows, n)
        if q.get("crop"):
            # the village's beds left out here too (the eyes of a mod without `wild`), each crop with its ripeness
            try:
                import seedwork
                from types import SimpleNamespace
                areas = seedwork.plot_areas(SimpleNamespace(view=board(), id=bot))
            except Exception:      # noqa: BLE001
                areas = []
            kept = sw.crop_rows(rows, areas)
            at = {(x, y, z) for x, y, z, _c, _d, _r in kept}
            # (the shared memory gets the wild ones with their codes — not the beds: remembered_wild, e17)
            raw, rows = [r for r in rows if (r[0], r[1], r[2]) in at], kept[:n]
        seen += rows
    elif kind == "stuff":
        # a kept thing: in sight in piles, on racks and near open stores; lying on the ground; in the stores by the census
        rows, note = look({"do": "see", "kind": "object", "has": q["has"].lstrip("~"), "n": n})
        rows2, _ = look({"do": "see", "kind": "item", "what": [q["has"]], "n": n})
        seen += sorted(rows + rows2, key=lambda r: r[4])[:n]
    if seen:
        out.append("Вижу (%s):" % q["label"])
        for i, (x, y, z, code, d, rest) in enumerate(seen[:n], 1):
            name = code.split(":", 1)[-1]
            out.append("%d) %s — %d %d %d, %d м%s" % (i, name, x, y, z, d, (", " + sw.ru_rest(rest)) if rest else ""))
    elif kind != "place":
        out.append("Не вижу отсюда (%s)." % q["label"])
    if note:
        out.append("(" + note + ")")
    # what the village knows without seeing it now
    try:
        import soulmem
        soul = soulmem.soul_on(data, bot)
        if kind == "object" and not q["has"]:          # «сундук с …»: the census of the stores below says where it is
            import facilities
            # by the codes the words were read as (a pit kiln for «печь обжига», not the cooking oven of «печь»)
            codes = [c for c in q["what"] if not c.startswith("~")]
            known = facilities.describe_codes(data, bot, codes, here, place=None if soul else "all") if codes else                 facilities.describe(data, bot, " ".join(map(str, words)), here, place=None if soul else "all")
            if known:
                out.append("Знаю (перепись построек деревни): " + known)
            if set(codes) & {"pitkiln", "doorkiln", "charcoalpit"}:
                import works
                mine = [works.line(w, bot) for w in works.of_village(data, bot)]
                if mine:
                    out.append("Помню (печи и ямы деревни): " + "; ".join(mine[:8]))
            # A thing that is carried and kept too (a vessel, a crock, a mold): where the stores and bags hold it (16.11
            # «Проба» e169: 18 raw vessels in a basket of Зарево, and Ульяна told the elder «сырых сосудов нет»).
            import stocks
            for c in [c for c in codes if stocks.where(c, kinds=("store", "bot"))][:3]:
                out.append(("Знаю (склады твоего места): " if soul else "Знаю (склады — что видел): ") +
                           stocks.describe(c, here, bot=bot, own_only=soul))
        if kind == "stuff" or q["has"]:
            # A soul knows the stores of its own place — not what lies in another village's chest 7 km off (20.10 16:5x
            # Богумила read «репа в сундуке… [деревня 1 — не твоё место]» and set off through the teleports for it).
            import stocks
            known = stocks.describe(q["has"].lstrip("~"), here, bot=bot, own_only=soul)
            out.append(("Знаю (склады твоего места): " if soul else "Знаю (склады — что видел): ") + known)
            if str(q["has"]).lstrip("~").startswith("seeds-") and not seen and ("нигде" in known or "нет" in known):
                out.append(sw.SEED_FACT)        # where seeds come from in the game (e12)
        if soul:        # no telepathy for the soul: what it remembers itself or was told, not the shared finds (docs/soul.md)
            out.append(soulmem.where_text(data, bot, words, here))
        if soul and kind == "block" and not seen:
            # What its own eyes saw on the way (scene's seen.json): 24.11 «Тест-100» e7, e9 — Савва saw red clay on his walk,
            # back home «где глина» said «сам такого не помню», and he told the village «в полутора сотнях шагов» by guess.
            mine = own_sightings(data, bot, q["what"], here)
            if mine:
                out.append("Видел(а) сам(а) по пути (могло измениться — проверь на месте): " + "; ".join(mine))
        if kind in ("block", "tree"):
            import poimemory
            key = ["find", "tree"] + (["wood=" + q["wood"]] if q["wood"] else []) if kind == "tree" else ["find", "what=" + (q["what"] or [""])[0]]
            mem = "" if soul else poimemory.recall_text(data, key, here)
            if mem:
                out.append(mem)
            if seen:
                poimemory.record(data, bot, key, "\n".join("%d %d %d %s (%s m)" % (x, y, z, c, d) for x, y, z, c, d, _ in (raw or seen)))
            if any(w in str(q["what"]) for w in ("limestone", "chalk", "marble")):
                # What the residents noticed on their way and the scouts found (limework.py, 19.10 «Инженер 4»).
                import limework
                view = board()
                if view.get("kind") == "village":
                    lime = limework.describe(data, view["id"], view.get("center"))
                    if lime:
                        out.append("Знаю (известняк): " + lime)
            if q.get("fruit") and seen:
                out.append("Плоды с них собирают и черенки берут в саду: «сад отметить x,z» заведёт зону-сад вокруг деревьев "
                           "(распорядок будет собирать спелое); «help сад» — как живут плодовые деревья.")
            if q.get("crop"):
                out.append(sw.CROP_FACT)
        if kind == "block" and any(re.search(r"coal|lignite|anthracite", str(c)) for c in q["what"] or []):
            # Coal is looked for in the stores and made in a pit as well as seen in the rock (20.11 «Проба» e257: Ярополк
            # asked the elder for a crate of coal «нет угля» with 560 in it, and said the pit was «not found» — its ways named)
            import stocks
            have = [stocks.describe(c, here, data, bot=bot, own_only=soul) for c in
                    ("charcoal", "ore-bituminouscoal", "ore-lignite", "ore-anthracite", "coke")
                    if stocks.where(c, data=data, kinds=("store", "bot"))]
            out.append(("Знаю (склады — уголь, что горит в горне): " + "; ".join(have)) if have else
                       "На складах твоего места угля нет (ни древесного, ни каменного, ни бурого).")
            out.append(stocks.COAL_WAYS)
        if kind == "place" and STORE_WORD.search(" ".join(str(w) for w in words).lower()):
            # «где склад»: the village's own stores where they stand — a new village's first basket or chest is no
            # building of the plan, nor a zone (24.11 «Тест-100» e4: «Склада рядом нет, куда класть палки, не нашёл»,
            # «где склад деревни» asked aloud; the hint's census knew them, «где» said «не записано»)
            out.append(stores_where(data, bot, here))
        if kind == "place":
            places = sw.nearest_places(data, q["what"], here, bot=bot, mats=q.get("mats"))
            out.append(("Знаю места: " + "; ".join(places)) if places else
                       "Таких мест в постройках и зонах деревни не записано — осмотрись (building …); игрок мог назвать то, что в записи ещё не "
                       "попало: иди к нему (`come <ник>`, его слова с «look» — на что он смотрит) и посмотри сама, как игрок.")
    except Exception as e:      # noqa: BLE001
        out.append("(знания деревни не прочитались: %s)" % e)
    if not seen and kind in ("object", "stuff") and not (kind == "stuff" and str(q["has"] or "").startswith("seeds-")):
        # A thing the hands make (e15, 12.11 «Проба»: Василиса, «ведра нет… сама не найду», never asked how one is made):
        # its recipe is a word away.
        try:
            import recipebook
            code = recipebook.load(data).resolve(" ".join(map(str, words)))
            if code:
                out.append("Сделать самому: рецепт %s — из чего и чем (%s)." % (" ".join(map(str, words)), code))
        except Exception:      # noqa: BLE001 — not a crafted thing, or several fit: nothing to add
            pass
    if not seen and kind in ("object", "stuff", "item"):
        # 24.11 «Тест-100» e21: Федот's «где брёвна» said «не вижу» and «не помню», «restock брёвна» — none in the stores,
        # and he asked the village aloud «кто знает, где брёвна» with a flint axe in his bag and trees all round: the way to
        # get the thing himself was nowhere in the answer.
        own = own_ways(words)
        if own:
            out.append(own)
    if not seen and kind in ("block", "tree", "entity"):
        out.append("Дальше глаз не достаёт: чтобы найти, иди туда, где не был (scout x,z или goto), и посмотри снова. "
                   "Не знаешь куда — `занятие поход <север|восток|юг|запад> '<что ищешь>'` сам дойдёт до 700 м и встанет "
                   "там, где нашлось; игрока просить показать место не нужно (e95: Ульяна просила старосту указать воду "
                   "и заросли после «где вода» — «не вижу»).")
        if any(str(w).startswith(("rawclay-", "peat-")) and not str(w).startswith("rawclay-fire") for w in q["what"] or []):
            # 23.10 «Рудный Ключ»: Милава looked from 200–380 m, never nearer than 128 to the clay, and told the village
            # «глины нет нигде». the player: red and blue clay and peat always come out on the surface, at least a block.
            out.append("«Не вижу» — значит не отсюда, а не «нет вообще»: красная и синяя глина и торф всегда выходят на "
                       "поверхность пятнами, но пятна бывают редкими, за сотню-другую метров. Отойди на ~100 м туда, где ещё "
                       "не смотрел, и посмотри снова.")
    print("\n".join(out))
    return None


@skill("яма", "[новая ШxДxГ | выкопать|заложить|разжечь] [at=x,y,z]", "угольная яма любая — классическая в земле или камера с дверью: найти рядом "
       "(по поленнице, угольной куче, at= или яме у ног), без слова — что за яма, вход, сколько поленьев ещё и сколько готового "
       "угля; новая 5x5x1 — вырыть яму нужного размера (до 11x11x11), `яма новая список` — такие ямы деревни; "
       "выкопать — снять угольные кучи сверху вниз и подобрать уголь; заложить — ступени из земли, "
       "если глубокая, и поленницы по 32 из сумки слоями снизу вверх (в камере — от дальней стены к двери); разжечь — "
       "засыпать верх, крышка, огонь (только заложенную целиком)", "дерево")
def s_pit(words, kv):
    return _pit(words, kv)


LOGS_TAKE = 32              # logs `брёвна убрать` takes at one call (a bag's room); the rest — the call again


@skill("брёвна", "[убрать [штабели|лишние]] [at=x,z]", "чьи брёвна рядом: постройки, штабель деревни или лишние; "
       "убрать — не постройки на склад", "осмотр")
def s_logs(words, kv):
    """24.11 «Проба» e284: «убери брёвна у склада, только те, что не относятся к постройкам» — told from the village's
    records over a look at the world (logowner.py), not asked back of the player."""
    import logowner
    import lookaround
    data, bot = ctl.data_path(), me()["id"]
    here = bot_pos()
    if kv.get("at"):
        a = [float(v) for v in str(kv["at"]).strip("[]").split(",")]
        c = [a[0], (here or [0, 110])[1] if len(a) == 2 else a[1], a[-1]]
    elif here:
        c = here
    else:
        raise Fail("не знаю, где я — дай at=x,z")
    r = max(2, min(7, int(float(kv.get("r") or 7))))
    x, y, z = (int(math.floor(v)) for v in c[:3])
    st, msg = ask({"do": "scan", "box": [x - r, y - 3, z - r, x + r, y + 7, z + r]}, 30)
    if st not in ("ok", "done"):
        raise Fail("не разглядеть вокруг: %s" % (msg or "")[:160])
    grid = lookaround.parse_scan(msg)[0]
    logs = {k: v for k, v in grid.items() if logowner.PLACED_RX.match(str(v or ""))}
    groups = logowner.classify(data, bot, logs)
    w0 = str(words[0]).lower() if words else ""
    if w0 not in ("убрать", "убери", "снять", "clear"):
        print(logowner.words(groups, here and [int(v) for v in here[:3]], data, bot))
        return None
    take = logowner.to_clear(groups, words[1] if len(words) > 1 else "")
    if not take:
        print(logowner.words(groups, here and [int(v) for v in here[:3]], data, bot))
        raise Fail("убирать нечего: брёвна рядом — постройки и чертежи, их не трогают")
    cells = sorted((tuple(c) for g in take for c in g["cells"]), key=lambda q: (-q[1], q[0], q[2]))
    now, rest = [list(q) for q in cells[:LOGS_TAKE]], len(cells) - LOGS_TAKE
    codes = sorted({grid[q] for q in cells[:LOGS_TAKE]})
    steps = [{"do": "dig", "cells": now[i:i + 16], "pickup": True} for i in range(0, len(now), 16)]
    steps += [{"do": "store", "what": re.sub(r"-(ns|we|ud)$", "-ud", code), "optional": True} for code in codes]
    # the stacks taken away at the elder's word are no stacks any more: the routine lays no logs back on them
    gone = [g["name"] for g in take if g["kind"] == "stack"]
    if gone and rest <= 0:
        try:
            vid = (logowner._village(data, bot) or {}).get("id")
            for key in gone:
                village.set_done(data, vid, key, None, by=me().get("name"), text="штабель брёвен %s убран" % key)
        except Exception:      # noqa: BLE001
            pass
    print("снимаю %d брёвен (%s) сверху вниз и несу на склад%s" % (
        len(now), ", ".join(sorted({logowner.WOOD.get(logowner.wood_of(grid[q]), "?") for q in cells[:LOGS_TAKE]})),
        "; ещё %d — потом снова `брёвна убрать`" % rest if rest > 0 else ""))
    return chain(steps, "убрать брёвна (не постройки): %d" % len(now))


@skill("камера", "[заложить|разжечь] [зона=id]", "то же, что «яма», для угольной камеры зоны (в подвале у мельницы)", "дерево")
def s_chamber(words, kv):
    return _pit(words, kv, zone=True)


def _pit(words, kv, zone=False):
    # 17.10: «функция закладки угольной ямы должна быть универсальной… бот должен обнаружить яму, проход или
    # спуск и начать закладывать… ступенька из земли… слой за слоем снизу вверх… если есть дверь — от дальней стенки до
    # выхода». charcoalpit.py finds the pit in the mod's scan; the work is a chain of the body's orders.
    import charcoalpit as cp
    import lookaround
    import stocks
    if words and str(words[0]).lower() in ("новая", "новую", "новой", "вырыть", "new"):
        # a pit of a size asked for (22.11: «ямы любого размера вплоть до 11 на 11 на 11»): its place, the hole dug as a
        # dig zone of the village, then laid and lit by the words below — bigpit.py
        import bigpit
        return bigpit.new(words[1:], kv)
    data = ctl.data_path()
    here = bot_pos()
    piles = {}
    for a in stocks.census(data).get("areas") or []:
        for st in a.get("stores") or []:
            if st.get("kind") == "pile" and len(st.get("pos") or []) >= 3:
                piles[tuple(int(v) for v in st["pos"][:3])] = int((st.get("items") or {}).get("firewood") or 0)
    seed, why = None, ""
    if not kv.get("at") and all(kv.get(k) is not None for k in ("x", "y", "z")):
        # 26.11 «Тест-100» e6: a resident's at= reaches here as x= y= z= (brains.py, as for clay forms e167): it was dropped,
        # and the pit was looked for round the nearest firewood pile — «вокруг 65009 115 63862 открыто» by a burnt pit, at
        # 12 residents in the run, every `яма выкопать x= y= z=` refused
        kv = dict(kv, at=[kv["x"], kv["y"], kv["z"]])
    if kv.get("at"):
        at = kv["at"] if isinstance(kv["at"], (list, tuple)) else str(kv["at"]).strip("[]").split(",")
        if len(at) != 3:
            raise Fail("at=x,y,z — клетка внутри ямы")
        seed, why = tuple(int(math.floor(float(v))) for v in at), "at"
    elif zone:
        import charcoalchamber
        zs = charcoalchamber.charcoal_zones(data)
        want = kv.get("зона") or kv.get("zone")
        zs = [z for z in zs if not want or want in (z.get("id"), z.get("name"))]
        if not zs:
            raise Fail("угольной камеры (зоны вида «Угольная камера») нет — `яма` найдёт яму и без зоны")
        b = min(zs, key=lambda z: math.dist(here, z["boxes"][0][:3]) if here else 0)["boxes"][0]
        inside = [p for p in piles if all(b[i] <= p[i] <= b[i + 3] for i in range(3)) and piles[p]]
        seed = min(inside, key=lambda p: math.dist(p, here)) if inside and here else (
            ((b[0] + b[3]) // 2, (b[1] + b[4]) // 2, (b[2] + b[5]) // 2))
        why = "зона"
    elif here:
        near = [p for p, n in piles.items() if n and math.dist(p, here) <= 24]
        if near:
            seed, why = min(near, key=lambda p: math.dist(p, here)), "поленница"
    if not here and seed is None:
        raise Fail("не знаю, где я — дай at=x,y,z клетки внутри ямы")
    def scan_round(c):
        return scan_box([c[0] - 7, c[1] - 9, c[2] - 7, c[0] + 7, c[1] + 5, c[2] + 7])

    def scan_box(box):
        st, msg = ask({"do": "scan", "box": box}, 30)
        for _ in range(3):
            if "not loaded" not in (msg or ""):
                break
            time.sleep(3)
            st, msg = ask({"do": "scan", "box": box}, 30)
        if st not in ("ok", "done"):
            raise Fail("скан не вышел: %s" % (msg or "")[:200])
        return lookaround.parse_scan(msg)
    def by_feet():
        """The pit by my feet: charcoal left by the last burn (as firewood shows a pit: 18.10, a pit full of
        charcoalpile), else a hole in the ground by my feet closed all round, or the pit I stand in. A pit cut by the
        scan's edge looks open: looked at again round each of the nearest holes. → grid, sb, ys, seed, why"""
        f = tuple(int(math.floor(v)) for v in here)
        g, b, y = scan_round(f)
        coal = [c for c, code in g.items() if cp.COAL.match(code or "") and math.dist(c, f) <= 8]
        if coal:
            return g, b, y, min(coal, key=lambda c: (math.dist(c, f), c)), "угольная куча"
        near = cp.pit_near(g, b, f)
        for c in ([] if near else cp.holes_near(g, b, f)[:3]):
            g2 = scan_round(c)
            near = cp.pit_near(g2[0], g2[1], f)
            if near:
                g, b, y = g2
                break
        return (g, b, y) + ((near, "яма рядом") if near else (f, "здесь"))

    if seed is None:
        grid, sb, ys, seed, why = by_feet()
    else:
        grid, sb, ys = scan_round(seed)
    if why == "at" and not cp.cavity(grid.get(seed, "#")):
        # at= the mound over a burnt pit, a cover block (e6: the lid's place remembered, the cover over it): the
        # charcoal right under or beside it is the pit, as a player points at the mound he means
        coal = [c for c, code in grid.items() if cp.COAL.match(code or "") and max(abs(c[i] - seed[i]) for i in range(3)) <= 2]
        if coal:
            seed, why = min(coal, key=lambda c: (math.dist(c, seed), c)), "угольная куча"
    pit = cp.find(grid, sb, ys, seed, piles)
    if why == "поленница" and not pit["layers"] and here:
        # the nearest firewood pile (in 24 m) is not in a pit — a woodpile, a store's: the pit by my feet instead (26.11
        # «Тест-100» e6: by a burnt pit at 2 m, «вокруг 65009 115 63862 открыто» — a pile 8 m off)
        g2, b2, y2, s2, w2 = by_feet()
        p2 = cp.find(g2, b2, y2, s2, piles)
        if p2["layers"]:
            grid, sb, ys, seed, why, pit = g2, b2, y2, s2, w2, p2
    for _ in range(3):
        # 22.11: ямы любого размера до 11×11×11 — a big pit cut by the scan (its side, its floor) looked at again, 16 a
        # side towards the cut; the seed kept if the new box holds it, else the cell the pit was read from
        nb = cp.rescan_box(pit)
        if not nb:
            break
        grid, sb, ys = scan_box(nb)
        inbox = all(nb[i] <= seed[i] <= nb[i + 3] for i in range(3))
        pit = cp.find(grid, sb, ys, seed if inbox else tuple(pit["start"]), piles)
    lit = cp.burning(grid, [c for v in pit["layers"].values() for c in v] + [tuple(seed)])
    if lit:
        # whatever was asked — look, load, light, dig out: a smouldering pit is left shut (14.11 валундрагм)
        msg = cp.BURNING % " ".join(map(str, lit))
        try:                # (e283: when it was lit and when it is done, not a guess)
            msg = msg.replace("; засыпку", "; %s; засыпку" % cp.burn_words(data, lit), 1)
        except Exception:      # noqa: BLE001
            pass
        if not words or str(words[0]).lower() in ("осмотр", "status"):
            print(msg + ".")
            return None
        raise Fail(msg)
    if not pit["layers"]:
        raise Fail(cp.describe(pit))
    # a stair only for a pit not yet entered: its lowest layer still as wide as the top (no blocks put in it yet)
    lay = pit["layers"]
    steps = []
    if pit["kind"] == "open" and len(lay[pit["floor"]]) >= len(lay[pit["top"]]):
        steps = cp.steps_for(pit) or []
    w0 = str(words[0]).lower() if words else ""
    if w0 in ("", "осмотр", "status"):
        print(cp.describe(pit, steps))
        return None
    if w0 in ("выкопать", "раскопать", "собрать", "достать", "уголь", "dig"):
        # the charcoal out: every pile top down (dig takes a pile layer by layer and gathers what fell; what lies where
        # one cannot stand it reaches for from the edge), then what is left on the floor
        cells = cp.coal_order(pit)
        if not cells:
            raise Fail("угля в яме нет: %s" % cp.describe(pit, steps))
        # A burnt pit is still shut by its cover (the lid's pocket over the charcoal): that off first, else no pile is in
        # sight (23.10 the stand: «can't see it from where I stand»).
        cover = cp.uncover_coal(grid, pit)
        # 22.11: a big pit's charcoal fills the bag long before it ends — the call is repeated from the store (it rescans)
        if bag_room() < 2:
            raise Fail("сумка полна — отнеси уголь на склад и повтори `яма выкопать` (куч угля: %d, примерно %d угля)"
                       % (len(cells), sum(pit["coal"].values())))
        print("%s; куч угля: %d, примерно %d угля; %sкопаю сверху вниз%s" % (
            cp.describe(pit, steps), len(cells), sum(pit["coal"].values()),
            "снимаю засыпку над углём (%d), " % len(cover) if cover else "",
            ", вход — дверца %s (открою)" % " ".join(map(str, pit["door"])) if pit["door"] else ""))
        out = ([{"do": "dig", "cells": cover, "only": cp.FIRM_COVER}] if cover else []) + \
            [{"do": "dig", "cells": cells, "only": "charcoalpile"}, {"do": "pickup", "what": "charcoal", "r": 8}]
        return chain(out, "уголь из ямы")
    if pit.get("coal") and w0 in ("заложить", "заполнить", "load", "разжечь", "поджечь", "light"):
        raise Fail("в яме ещё лежит уголь (%d куч) — сначала `яма выкопать`: %s" % (len(pit["coal"]), cp.describe(pit, steps)))
    if not pit["ok"]:
        raise Fail(cp.describe(pit, steps))
    if w0 in ("заложить", "заполнить", "load"):
        order = cp.fill_order(pit, steps)
        if pit["kind"] == "covered" and order:
            raise Fail("яма уже засыпана сверху, а внутри пусто %d клеток: дрова туда не положить — сними засыпку "
                       "(dig cells=…) и заложи, засыпают только после: %s" % (len(order), cp.describe(pit, steps)))
        have = sum(n for c, n in bag_items() if str(c or "").split(":")[-1] == "firewood")
        cells, left = [], have
        for c in [list(p) for p, n in pit["piles"].items() if n < cp.PILE] + order:
            n = cp.PILE - pit["piles"].get(tuple(c), 0)
            if left < n:
                break
            cells.append(c)
            left -= n
        if not order and not cells:
            raise Fail("яма заложена целиком — `яма разжечь`")
        if not cells:
            raise Fail("в сумке %d поленьев firewood (выдержанные не годятся), а клетка берёт %d; яме ещё %d — возьми "
                       "поленья (whereis firewood) или наколи (firewood)" % (have, cp.PILE, cp.need(pit, steps)))
        chain_steps = []
        if steps:
            chain_steps += _cover_builds(steps, _cover_code(len(steps)))
        chain_steps.append({"do": "build", "what": "firewood", "n": cp.PILE, "cells": cells})
        # (stable words, a planner reads them: «заложено A из B клеток», «после — ещё N поленьев», «яма заложена целиком»;
        # a pile is counted by the stores census — the scan shows a pile, not how much is in it)
        total = len(pit["piles"]) + len(order)
        laid = len(pit["piles"]) + sum(1 for c in cells if tuple(c) not in pit["piles"])
        print("%s; кладу %d клеток%s; заложено %d из %d клеток (поленья — по переписи), после — ещё %d поленьев" % (
            cp.describe(pit, steps), len(cells), ", сначала ступени (%d)" % len(steps) if steps else "",
            laid, total, cp.need(pit, steps) - (have - left)))
        return chain(chain_steps, "закладка ямы")
    if w0 in ("разжечь", "поджечь", "light"):
        if cp.fill_order(pit, steps) or any(n < cp.PILE for n in pit["piles"].values()):
            raise Fail("яма заложена не целиком — ещё %d поленьев: с пустотами дрова сгорят, а не станут углём"
                       % cp.need(pit, steps))
        if not pit["lid"]:
            raise Fail("негде поставить крышку: %s" % cp.describe(pit, steps))
        out = []
        if pit.get("uncover"):
            # the pit covered all over: one cover cell over a top pile off, the lid goes there (23.10 Ратмир)
            out.append({"do": "dig", "cells": pit["uncover"]})
        cover = [c for c in pit["cover"] if cp.cavity(grid.get(tuple(c), "#"))]
        if cover:
            # 22.11: a big pit's cover is a hundred blocks and more, of every soil there is in the bag; short of them the
            # fire waits — what there is goes on (not lost, the next call counts only what is still open), and one block is
            # kept for the lid's top, shut right after lighting
            groups = _cover_code(len(cover) + 1, partial=True)
            have = sum(k for _, k in groups)
            if have < len(cover) + 1:
                done = len(pit["cover"]) - len(cover)
                now = min(have, len(cover))
                text = "верх засыпан на %d из %d — принеси ещё %d блоков земли или камня и повтори `яма разжечь`" % (
                    done + now, len(pit["cover"]), len(cover) + 1 - have)
                if not now:
                    raise Fail(text)
                print("%s; засыпаю верх (%d), огонь — потом: %s" % (cp.describe(pit, steps), now, text))
                return chain(out + _cover_builds(cover[:now], groups, replace=True), "засыпка ямы")
            out += _cover_builds(cover, groups, replace=True)
        elif pit["kind"] == "open" and not pit.get("uncover") and not pit["hatch"] and not _cover_code(1, partial=True):
            # an open pit's cover done by an earlier call, the block for the lid's top still wanted (the mod shuts it from
            # the hand). Chambers and pits covered all over are lit as before.
            raise Fail("верх засыпан, но крышку над огнём закрыть нечем — возьми один блок земли или камня и повтори "
                       "`яма разжечь`")
        out.append({"do": "charcoal", "at": pit["lid"]})
        print("%s; %s%sкрышка в %s и огонь" % (cp.describe(pit, steps),
                                               "снимаю засыпку над крышкой, " if pit.get("uncover") else "",
                                               "засыпаю верх и бока крышки (%d), " % len(cover) if cover else "",
                                               " ".join(map(str, pit["lid"]))))
        return chain(out, "розжиг ямы")
    raise Fail("яма [заложить|разжечь] [at=x,y,z]")


def _cover_code(n, partial=False):
    """Firm blocks that do not burn, from the bag, for steps or the pit's cover: [(code, k)] summing to n, soil first, then
    stone, the bigger stock first. 22.11: ямы любого размера до 11×11×11 — a big pit's cover is ~120 blocks and the bag holds
    soil of every kind (soil-low-none, soil-medium-none…): they are summed, not one code that has them all. Short of n:
    Fail with how many — or, partial, what there is."""
    import charcoalpit as cp
    have = {}
    for c, k in bag_items():
        c = str(c or "").split(":")[-1]
        if cp.COVER.match(c):
            have[c] = have.get(c, 0) + k
    best = sorted(have.items(), key=lambda kv: (not kv[0].startswith("soil-"), -kv[1], kv[0]))
    total = sum(k for _, k in best)
    if total < n and not partial:
        raise Fail("нужно %d блоков земли или камня (ступени, засыпка), в сумке %d (%s) — накопай ещё %d (digup soil- n=%d)"
                   % (n, total, ", ".join("%s %d" % kv for kv in best[:3]) or "нет", n - total, n - total))
    groups, left = [], n
    for code, k in best:
        if left <= 0:
            break
        groups.append((code, min(k, left)))
        left -= groups[-1][1]
    return groups


def _cover_builds(cells, groups, **extra):
    """The build steps laying cells one after another, each group's code on as many cells as it has (_cover_code)."""
    out, i = [], 0
    for code, k in groups:
        part = cells[i:i + k]
        if not part:
            break
        out.append(dict({"do": "build", "what": code, "cells": part}, **extra))
        i += len(part)
    return out


@skill("replant", "[n=5] [gap=3]", "посадить семена деревьев рядом (взамен срубленных)", "дерево")
def s_replant(words, kv):
    o = {"do": "plant", "n": int(kv.get("n", 5)), "gap": int(kv.get("gap", 3)), "r": 12}
    return chain([o], "посадка")


@skill("sticks", "[r=16]", "обобрать листву на палки и семена", "дерево")
def s_sticks(words, kv):
    return chain([{"do": "strip", "r": int(kv.get("r", 16)), "trees": 3}, {"do": "pickup", "what": "stick", "r": 10, "optional": True}], "палки")
