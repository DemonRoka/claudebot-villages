"""«Стиль деревни» looked at again by the village's architect (docs/village-architect.md «Стиль деревни»; the owner
22.11.2026: «Его теперь должны пересматривать не НПС, а архитектор, раз в игровую неделю»). A request of kind «style»
in the architect's queue, like the relayout's: one call with the case file (stylework.facts, the ladder, the land, the
style and its history, the style book, the admin's vision, the neighbours' styles, the catalogue), a code check, at most
ROUNDS calls; the answer kept or applied with stylework.keep / stylework.apply by «деревня» — residents never read who
looked (the admin's own field: review.agent «architect», review.request).

    request(data, vid, by)          a style request (one open per village), by «неделя» or «админ»
    run(data, req, cfg)             the call, the check, the board written; the request done or failed
    weekly(data, vid, now)          queues one when 7 game days went by since the last review (village_architect.tick)
    state(data, vid)                {lastStyleDay, styleTriedDay, today, nextReviewDay} for the panel
"""
import json
import os
import re
import time

import jsonio
import village_architect as va

SYSTEM_FILE = os.path.join(va.HERE, "ARCHITECT_STYLE.md")
ROUNDS = 2                  # the call and one re-ask (an unreadable answer or an option the village cannot make)
BUDGET = 1.0                # dollars at most per call
WEEK = 7                    # game days between reviews (the code has no «week»: 7 game days)
FRESH = 120                 # admin-players.json younger than this: its calendar runs (as village_elder.clock)
GAME_DAY = 48 * 60          # real seconds of a game day at the usual speed — only to place an old review's time
FAILS_BACKOFF = 2           # failed reviews in a row: then the next try BACKOFF_DAYS game days on
BACKOFF_DAYS = 3
BOOK_ADD = 600              # characters a review appends to the style book at most
BOOK_KEEP = 8000            # the book's size kept (its last part)
TEXT = "пересмотр стиля деревни"
PARTS = ("walls", "roof", "floor", "foundation")
_seen = {}                  # vid -> the time weekly() last looked (at most once a minute)


def today(data, now=None):
    """The game day from admin-players.json (cal.days), None when it is missing or stale (the server down): then the
    week does not run (22.11.2026: no real-date fallback)."""
    now = time.time() if now is None else now
    p = va._read(os.path.join(data, "admin-players.json"), {}) or {}
    day = (p.get("cal") or {}).get("days")
    fresh = isinstance(p.get("ts"), (int, float)) and now - float(p["ts"]) <= FRESH
    return int(day) if isinstance(day, (int, float)) and fresh else None


def open_request(data, vid):
    return next((r for r in va.requests(data, vid) if r.get("kind") == "style" and r.get("state") in ("queued", "working")),
                None)


def request(data, vid, by="неделя"):
    """A style request (by «неделя» — the weekly trigger, «админ» — the panel); an open one: its id. ValueError in plain
    words when the village has no style yet or its architect is off."""
    import village
    if not va.village_on(data, vid):
        raise ValueError("архитектор этой деревни выключен — стиль остаётся как есть")
    if not village._place(village.load(data), va.vid_of(va.vkey(vid))).get("style"):
        raise ValueError("у деревни ещё нет стиля — он появится, как только жители осмотрят землю и выберут дерево")
    old = open_request(data, vid)
    if old:
        return old["id"]
    if by == "админ":
        va.set_config(data, vid, styleFails=0, styleRetryDay=0)     # the admin's «Пересмотреть сейчас»: no backoff
    return va.request(data, vid, TEXT, by=by, by_name=by, kind="style")


# ---- the weekly trigger ----

def _init_day(st, day, now, vid=None):
    """lastStyleDay for a village that has none: the last review's (or the style's) time placed on the calendar, not
    more than 6 days back, and spread by the village's number (today − 6 + vid mod 6 at the earliest) — the villages
    with old styles get their first reviews on different game days after a deploy, none on the day itself."""
    t = float(((st or {}).get("review") or {}).get("at") or (st or {}).get("at") or 0)
    ago = int((now - t) // GAME_DAY) if t else WEEK - 1
    spread = int(vid) % (WEEK - 1) if str(vid).isdigit() else 0
    return min(day, max(day - max(0, min(WEEK - 1, ago)), day - (WEEK - 1) + spread))


def weekly(data, vid, now=None):
    """Queues the style's review when 7 game days went by since the last (cheap: once a minute a village). Returns the
    request id queued, or None. A calendar going back (a world reset): the count starts again from today."""
    import village
    now = time.time() if now is None else now
    key = va.vkey(vid)
    if now - _seen.get(key, 0) < 60:
        return None
    _seen[key] = now
    if not va.village_on(data, key):
        return None
    st = village._place(village.load(data), va.vid_of(key)).get("style")
    if not st:
        return None                         # (code makes the first one: stylework.first)
    day = today(data, now)
    if day is None:
        return None
    cfg = va._read(os.path.join(va.vdir(data, key), "config.json"), {}) or {}
    last = cfg.get("lastStyleDay")
    if not isinstance(last, int) or last > day:
        if isinstance(last, int):
            va.set_config(data, key, lastStyleDay=day, styleRetryDay=0)      # the calendar went back
        else:
            va.set_config(data, key, lastStyleDay=_init_day(st, day, now, key))
        return None
    if day - last < WEEK or cfg.get("styleTriedDay") == day or day < int(cfg.get("styleRetryDay") or 0) \
            or open_request(data, key):
        return None
    va.set_config(data, key, styleTriedDay=day)
    return request(data, key, by="неделя")


def state(data, vid, now=None):
    cfg = va._read(os.path.join(va.vdir(data, vid), "config.json"), {}) or {}
    last = cfg.get("lastStyleDay")
    return {"lastStyleDay": last, "styleTriedDay": cfg.get("styleTriedDay"), "today": today(data, now),
            "nextReviewDay": last + WEEK if isinstance(last, int) else None}


# ---- the case file ----

def neighbours(data, vid):
    """[(name, style name, walls, roof)] of the other villages' styles, in words."""
    import stylework
    import village
    out = []
    for v in village.load(data).get("villages") or []:
        st = v.get("style") or {}
        if str(v.get("id")) == str(vid) or not st:
            continue
        out.append((v.get("name") or str(v.get("id")), st.get("name") or "без названия",
                    stylework._ru("walls", stylework._kind(st.get("walls"))), stylework._ru("roof", stylework._kind(st.get("roof")))))
    return out


def catalogue(f):
    """The allowed options, part by part: kind code, words, what it is enough for or why not."""
    import stylework
    lines = []
    for part, rows in f["options"].items():
        bits = []
        for o in rows:
            how = o.get("unknown") or ("нужна %s — её в деревне нет" % stylework.TOOL_RU.get(o["tool"], o["tool"]) if o["tool"] else
                                       "без материала" if o["kind"] == "" else "запасов на %d изб" % o["huts"])
            near = {True: "; вокруг есть", False: "; вокруг нет"}.get(o.get("local"), "")
            bits.append('"%s" — %s (%s%s)%s' % (o["kind"], o["ru"], how, near, " — СЕЙЧАС" if o["now"] else ""))
        lines.append("- %s: %s" % (part, "; ".join(bits)))
    lines.append('- roofShape: %s' % ", ".join('"%s" — %s' % kv for kv in stylework.ROOF_SHAPES.items()))
    wood = f.get("wood")
    lines.append('- accents: [] — без отделки%s' % ('; ["debarked:%s"] — каркас из окорённых брёвен' % wood if wood
                                                   else " (дерево деревни не выбрано)"))
    return lines


def brief(data, req, f=None):
    """The case file (text) and the facts it was made of."""
    import ladder
    import stylework
    vid = va.vid_of(req["vid"])
    f = f or stylework.facts(data, vid)
    st = f["style"]
    L = ["# Пересмотр стиля деревни «%s» (%s)" % (f["name"], req["id"]),
         "Просит: %s." % ("админ" if req.get("by") == "админ" else "раз в игровую неделю"), ""]
    try:
        import village_elder
        vis = village_elder.vision(data, vid) if vid is not None else None
    except Exception:      # noqa: BLE001 — no vision known
        vis = None
    if vis and vis.get("text"):
        L += ["# Замысел деревни (наказ админа — он ведёт)", vis["text"], ""]
    L += ["# Деревня сейчас", stylework.describe(f)]
    lad = ladder.read(data, vid)
    if lad:
        L.append(lad.get("line") or "Ступень: %s (%s из %s)." % (lad.get("name") or "начало пути",
                                                                int(lad.get("index", -1)) + 1, lad.get("of")))
    L.append("Этап деревни: %s." % f["stage"])
    L += ["", "# Стиль сейчас (доска)", json.dumps({k: st[k] for k in st if k not in ("by", "at", "history", "review", "sig")},
                                                  ensure_ascii=False)]
    if st.get("review"):
        r = st["review"]
        L.append("Прошлый пересмотр: %s — %s%s" % (time.strftime("%d.%m.%Y", time.localtime(float(r.get("at") or 0))),
                                                    "оставлен" if r.get("decision") == "keep" else "изменён: %s" % r.get("change"),
                                                    "; почему: %s" % r["why"] if r.get("why") else ""))
    for h in (st.get("history") or [])[-6:]:
        L.append("- %s: «%s» → «%s»: %s%s" % (time.strftime("%d.%m.%Y", time.localtime(float(h.get("at") or 0))),
                                              h.get("from"), h.get("to"), h.get("change"), " (%s)" % h["why"] if h.get("why") else ""))
    L += ["", "# Соседние деревни (не повторяй соседа без причины)"]
    L += ["- %s: «%s» — стены %s, крыша %s" % n for n in neighbours(data, vid)] or ["- других деревень со стилем нет"]
    bk = va.book(data, vid if vid is not None else "base").strip()
    L += ["", "# Книга стиля архитектора", bk or "(пусто)"]
    L += ["", "# Что можно выбрать (каталог: только эти коды)"] + catalogue(f)
    L += ["", "Ответь одним JSON по схеме из инструкции."]
    return "\n".join(L), f


# ---- the check ----

def check(answer, f):
    """(decision, changes, newname, text, why, problems). changes — {part: kind, roofShape, accents} that differ from now."""
    import stylework
    probs = []
    dec = answer.get("decision")
    why = " ".join(str(answer.get("why") or "").split())[:300]
    if dec not in ("keep", "change"):
        probs.append('decision — "keep" или "change"')
    if not why:
        probs.append("why — одно-два предложения, почему")
    if dec != "change":
        return dec, {}, None, None, why, probs
    s = answer.get("style") if isinstance(answer.get("style"), dict) else None
    if s is None:
        return dec, {}, None, None, why, probs + ["style — объект для change"]
    st = f["style"]
    changes = {}
    for part in PARTS:
        if part not in s or s[part] is None:
            continue
        kind = str(s[part] or "")
        o = next((x for x in f["options"][part] if x["kind"] == kind), None)
        if o is None:
            probs.append("%s «%s» — нет в каталоге" % (part, kind))
            continue
        if kind and o.get("local") is False and not o["huts"]:
            probs.append("%s «%s»: ни запасов, ни материала вокруг деревни" % (part, kind))
            continue
        if kind != f["current"].get(part):
            changes[part] = kind
    shape = s.get("roofShape")
    if shape not in (None, ""):
        if shape not in stylework.ROOF_SHAPES:
            probs.append("roofShape «%s» — нет в каталоге" % shape)
        elif shape != st.get("roofShape"):
            changes["roofShape"] = shape
    if "accents" in s and s["accents"] is not None:
        acc = s["accents"] if isinstance(s["accents"], list) else [s["accents"]]
        allowed = {"debarked:%s" % f["wood"]} if f.get("wood") else set()
        bad = [a for a in acc if str(a) not in allowed]
        if bad:
            probs.append("accents %s — можно только %s" % (bad, sorted(allowed) or "[] (дерево деревни не выбрано)"))
        else:
            now = sorted("%s:%s" % (a.get("kind"), a.get("material")) if isinstance(a, dict) else str(a)
                         for a in st.get("accents") or [])
            if sorted(str(a) for a in acc) != now:
                changes["accents"] = [str(a) for a in acc]
    name = clean(s.get("name"))[:60] or None
    text = clean(s.get("text"))[:600] or None
    probs += [p for p in (words_problem("name", name), words_problem("text", text)) if p]
    return dec, changes, name, text, why, probs


def clean(s):
    """Plain words for people: no markup (<>, backticks, asterisks, a heading's #), one line."""
    t = re.sub(r"[<>`*]", "", str(s or ""))
    return " ".join(re.sub(r"^\s*#+\s*", "", t).split())


def words_problem(field, text):
    """Words residents must not hear (speechcheck.system_words, internalroles.word) in the name or the text: the reason
    to re-ask, or None (22.11.2026: the style's name and text reach residents through style_line and describe)."""
    if not text:
        return None
    import internalroles
    import speechcheck
    w = internalroles.word(text) or speechcheck.system_words(text)
    return "%s: слово «%s» жителям не говорят — опиши облик простыми словами" % (field, w) if w else None


def _book_add(data, vid, rid, lines):
    """The review's lines onto the style book: at most BOOK_ADD characters, the book kept to its last BOOK_KEEP."""
    add = re.sub(r"[<>`*]", "", str(lines or "")).strip()[:BOOK_ADD]
    if not add:
        return
    path = os.path.join(va.vdir(data, vid), "book.md")
    book = va.book(data, vid) + "\n## %s — стиль деревни (%s)\n%s\n" % (time.strftime("%d.%m.%Y"), rid, add)
    if len(book) > BOOK_KEEP:
        book = book[-BOOK_KEEP:]
        book = book[book.find("\n") + 1:]                           # (from a whole line)
    jsonio.write_text(path, book)


def run(data, req, cfg=None, cli=None, model=None):
    """One style request through. Returns the request (done: kept or changed; failed: the error, the style untouched)."""
    import stylework
    if req.get("state") not in ("queued", "failed"):
        return req
    cfg = cfg or va.config(data, req["vid"])
    model = model or cfg["model"]
    vid, rid = va.vid_of(req["vid"]), req["id"]
    req.update(state="working", model=model, started=round(time.time()), error=None)
    va.save_req(data, req)
    extra = {"agent": "architect", "request": rid}
    try:
        text, f = brief(data, req)
        if not f["style"]:
            raise ValueError("у деревни нет стиля")
        folder = os.path.join(va.vdir(data, req["vid"]), "answers")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "%s-brief.txt" % rid), "w", encoding="utf-8") as fh:
            fh.write(text)
        prompt, answer, unread, refused = text, None, 0, []
        for k in range(ROUNDS):
            out, secs = va.ask(data, model, prompt, cwd=va.vdir(data, req["vid"]), cli=cli, system=SYSTEM_FILE, budget=BUDGET)
            cost = float(out.get("total_cost_usd") or 0)
            rnd = {"t": round(time.time()), "seconds": round(secs, 1), "cost": round(cost, 4), "tokens": va._tokens(out)}
            req["cost"] = round(float(req.get("cost") or 0) + cost, 4)
            va._log_call(data, dict(rnd, vid=req["vid"], rid=rid, model=model, round=k + 1, kind="style"))
            raw = out.get("result") or ""
            with open(os.path.join(folder, "%s-%d.txt" % (rid, k + 1)), "w", encoding="utf-8") as fh:
                fh.write(raw)
            if out.get("is_error"):
                raise RuntimeError("вызов не удался: %s" % str(raw)[:200])
            try:
                answer = va.parse(raw)
            except ValueError as e:
                unread += 1
                rnd["defects"] = [{"code": "json", "msg": str(e)}]
                req["rounds"].append(rnd)
                prompt = text + "\n\n# Ответ не читается как JSON (%s). Пришли только JSON." % e
                continue
            dec, changes, name, desc, why, probs = check(answer, f)
            if not probs and dec == "change" and (changes or (name and name != f["style"].get("name"))):
                try:
                    msg = stylework.apply(data, vid, None, stylework.BY, changes, why, f, newname=name, text=desc,
                                          review_extra=extra)
                except ValueError as e:
                    probs = [str(e)]
                else:
                    rnd.update(ok=True)
                    req["rounds"].append(rnd)
                    req.update(state="done", result="change", why=why, answer=answer, said=msg)
                    break
            elif not probs:
                # (a «change» of the description only: kept, with the new words)
                new_text = desc if dec == "change" and desc and desc != f["style"].get("text") else None
                stylework.keep(data, vid, None, stylework.BY, why or "менять незачем", f, review_extra=extra, text=new_text)
                rnd.update(ok=True)
                req["rounds"].append(rnd)
                req.update(state="done", result="keep", why=why, answer=answer)
                break
            refused = probs
            rnd.update(ok=False, defects=[{"code": "style", "msg": p} for p in probs[:8]])
            req["rounds"].append(rnd)
            va.save_req(data, req)
            prompt = (text + "\n\n# Твой прошлый ответ\n" + json.dumps(answer, ensure_ascii=False) + "\n\n# Код проверил его:\n" +
                      "\n".join("- " + p for p in probs[:8]) + "\nИсправь и пришли весь ответ заново.")
        if req.get("state") != "done":
            if refused and unread < ROUNDS:
                # an option the village cannot make, twice: the style stays, and why is written down
                why = "предложение не прошло проверку: %s" % "; ".join(refused[:3])
                stylework.keep(data, vid, None, stylework.BY, why, f, review_extra=extra)
                req.update(state="done", result="keep", why=why, answer=answer)
            else:
                raise ValueError("ответ не читается как JSON дважды")
        day = today(data)
        va.set_config(data, req["vid"], styleFails=0, styleRetryDay=0, **({"lastStyleDay": day} if day is not None else {}))
        va.save_req(data, req)
        try:
            _book_add(data, req["vid"], rid, (answer or {}).get("book"))
        except Exception as e:      # noqa: BLE001 — the book is a note: the review stands without it
            req["bookError"] = str(e)[:200]
            va.save_req(data, req)
        return req
    except Exception as e:      # noqa: BLE001 — the limit, an error, an unreadable answer: the style stays
        req.update(state="failed", error=str(e)[:400])
        va.save_req(data, req)
        day = today(data)
        fails = int((va._read(os.path.join(va.vdir(data, req["vid"]), "config.json"), {}) or {}).get("styleFails") or 0) + 1
        kv = {"styleFails": fails}
        if day is not None:
            kv["styleTriedDay"] = day                               # the next try — the next game day …
            if fails >= FAILS_BACKOFF:
                kv["styleRetryDay"] = day + BACKOFF_DAYS            # … or, failed twice in a row, three days on
        va.set_config(data, req["vid"], **kv)
        return req
