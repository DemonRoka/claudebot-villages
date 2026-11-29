"""Hints about relations for a soul's turn (22.11.2026; operations/reputation-study/REPORT.md).

Why: on «Проба» a player-elder gathered the residents, asked each «уважаешь ли?», apologised for a blow, forgave debts, and
promised no more harsh orders. The residents answered warmly and wrote it into their memory in prose («наполовину простил»),
but the standing in the panel did not move: nothing reads words, and the only way — the verb `мнение` — was never called
(0 of 24 233 commands). The code does not decide what a word means to the resident (docs/soul.md: «это решает житель или
тело?»); it only wakes the resident at the right moment and sets the limits (opinions.py: a step ≤5, 15 a day, words alone
not above «ровное»):

moment_lines(data, bid, batch) -> [lines]   a block «[отношение]» for the turn in which a person has said to the resident
                                            an apology, forgiveness, a promise, a kind word, or asked how it stands with it
evening_line(data, bid) -> words            the evening's question: who was kind, who hurt, who promised — how is it now
kinds(text) -> [kind]                       which of those a line holds (a coarse net: it wakes, it does not judge)

The block carries no number to «put». It says «this is not a request to raise it — decide yourself», what each step weighs
roughly, that a grudge fades by degrees and words are not yet deeds.
"""
import hashlib
import json
import os
import re
import time

import jsonio
import opinions

FILE = "relhint.json"
GAP = 90                    # s: the same person's next such line this soon is the same talk (a burst of lines)

# (kind, the net). Lines are folded to lower case with «ё» as «е».
NET = (
    ("apology", re.compile(r"прост(и|ите)\b|извин|прошу прощени|не хотел[аи]?\b|виноват|мой промах|был[аи]? не прав|"
                           r"не прав был|сожале|ошибся|ошиблась")),
    ("forgive", re.compile(r"прощаю|простил[аи]?\b|не злюсь|не держу (зла|обиды)|не в обиде|забудь|можешь забыть|"
                           r"ничего не должен|ты мне не должен|долги.{0,20}(прощ|забуд)")),
    ("promise", re.compile(r"обещаю|даю слово|клянусь|больше не буду|впредь|больше не (стану|дам)|не буду больше")),
    ("kind", re.compile(r"ценю|уважаю|спасибо тебе за|молодец|горжусь|ты (очень |правда )?(много|хорошо) (сделал|помог)|"
                        r"ты ценн")),
    ("ask", re.compile(r"уважа(ешь|ете)|недолюбл|как ты (ко мне|относишься)|ты на меня (злишься|обижен|в обиде)|"
                       r"злишься на меня|обижаешься|ты меня (любишь|ценишь)")),
)
WORDS = {"apology": "извинение", "forgive": "прощение", "promise": "обещание", "kind": "доброе слово",
         "ask": "вопрос о том, как ты к нему"}

# ---- a promise let go by the one it was given to (23.11 e267) ----
# 22.11 23:44 a player told Лука «можешь не заморачиваться насчёт латуни и железа», then «я прощаю тебе этот долг, забудь,
# мне не нужно». The turn showed the second line as «[отношение] … — прощение» (how do you feel about him now?), and his
# memory still said «Обещал словами: … <игрок> латунь и железо» — so he answered twice «обещал — значит мой долг, всё
# равно принесу». The player: «Лука меня игнорирует». A player who lets a promise go is heard: the promise ends.
RELEASE = re.compile(
    r"прощаю (тебе |вам )?(этот |твой |весь |все |свой |мой )?долг|долг\w* (тебе |вам )?(прощаю|снимаю|списываю|забудь)|"
    r"забуд(ь|ьте) (про|о|об|это|долг|обещ)|можешь (не|забыть)\b.{0,14}(заморач|дела|нест|нес|нос|прино|иск|возвра|"
    r"отда|спеш|тороп|волн|беспоко|долг|обещ|латать|плави|копа)|не заморач|"
    r"не (надо|нужно|стоит) (мне )?(ничего |это |его |ее |их )?(нести|носить|приносить|отдавать|возвращать|делать|искать|"
    r"доставать|ковать|плавить)|ничего (ты )?мне не (должен|должна|нужно|надо)|(ты )?мне ничего не (должен|должна)|"
    r"мне (это |ничего |оно |они |он |она )?(уже |больше |теперь )?не (нужн|надо)|ничего мне не нужно|"
    r"(снимаю|освобождаю) (тебя |с тебя )?(от )?(твоего |своего |этого )?(обещани|слов)|обещани\w* (снимаю|сним)|"
    r"не держи (слово|обещание)|отбой\b")
RELEASE_KEEP = 3 * 86400    # s: a let-go promise is remembered so long (its memory's line, its words)
RELEASE_SHOWN = 3           # turns a memory's line of a let-go promise is shown, per wording of the memory
DEBT_RX = re.compile(r"долг|должен|должна|обещ|заморач")     # a player's words that name the debt itself
OWE_RX = re.compile(r"обещ|долг|должен|должна|за мной|на мне|принесу|отдам|сделаю", re.I)
INSIST_RX = re.compile(r"вс[её] равно|вс[её] же|но я обещал|обещал[аи]?\s*[,—–-]*\s*значит|(мой|за мной) долг|долг за мной|"
                       r"за мной\b|слово (дал|держу)|не отступлю|нет уж|сделаю,? как смогу", re.I)

RELEASE_BLOCK = ("[обещание снято] %s сказал(а) тебе: «%s». Если ты что-то обещал(а) или был(а) должен(на) — этим это с "
                 "тебя снято: это больше не нужно. Снятое обещание не держат: не делай, не неси и не говори «всё равно "
                 "сделаю», «обещал — значит долг» — так отвечают, когда не слышат человека. Ответь коротко (понял(а), "
                 "спасибо) и отпусти; в память запиши, что снято: `запомнить '%s снял(а) с меня обещание: <что>' "
                 "важно=3`, а в «обещал(а)» больше не пиши. Захочешь потом сам(а) — это подарок, не долг.")


def released_line(text):
    """The words let a promise or a debt go («не нужно», «прощаю тебе долг», «можешь не заморачиваться»)."""
    return bool(RELEASE.search(_fold(text)))


def _fold(text):
    return " ".join(str(text or "").lower().replace("ё", "е").split())


def kinds(text):
    """Which of the kinds the line holds, in the order of NET."""
    t = _fold(text)
    return [k for k, rx in NET if rx.search(t)]


def _path(data, bid):
    return os.path.join(data, "claudebots", str(bid), "brain", FILE)


def _load(data, bid):
    return jsonio.read(_path(data, bid), {}, kind=dict)


def _save(data, bid, rec):
    try:
        jsonio.write(_path(data, bid), rec)
    except OSError:
        pass


def _where_it_stands(data, bid, who):
    """«сейчас к нему: не по душе (ударил(а) меня)» — what the resident has of them now, in words."""
    key = opinions.key_for(data, who)
    if not key:
        return ""
    v = opinions.opinion(data, bid, key)
    row = (opinions.load(data, bid)["of"].get(key) or {}) if key else {}
    reason = opinions._reason(row.get("why") or [])
    return "Сейчас к %s: %s%s." % (opinions.name_for(data, key), opinions.level(v), (" (" + reason + ")") if reason else "")


BLOCK = ("[отношение] %s — %s. Это не просьба поднять или опустить число: реши сам(а), как ты к нему теперь. %s\n"
         "Если что-то сдвинулось, запиши: `мнение %s ±N '<за что, своими словами>'` — примерно: +1…+2 доброе слово или "
         "честный ответ «уважаю»; +2…+4 искреннее извинение или обещание, которому веришь; +5 — когда тебе правда стало "
         "легче. Минус — если обещал(а) и не сделал(а), давил(а), обидел(а) всерьёз. Обида не уходит сразу: прощаешь "
         "понемногу, по-своему («наполовину» — это +2, не +5; остальное — со временем и делами). Слова — ещё не дела. "
         "Не простил(а) — не записывай, скажи прямо. Нрав у тебя свой («Твой нрав»): злопамятный прощает труднее, "
         "отходчивый легче. Важное — ещё и в память (`запомнить … важно=3`): что именно сказали и что пообещали.")


def _memory(data, bid):
    try:
        with open(os.path.join(data, "claudebots", str(bid), "brain", "memory.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _names_in(text, who):
    """The person is named in the text (a player's nick as it is, a resident's name in any case)."""
    try:
        import memrules
        return any(memrules.named(m.group(0), who) for m in re.finditer(r"[A-Za-zА-Яа-яЁё0-9_]+", text or ""))
    except Exception:      # noqa: BLE001
        return str(who).lower() in str(text or "").lower()


def owed_quotes(data, bid, who):
    """The bits of its memory where it owes the person something («<игрок> латунь и железо» of «Обещал словами: …»)."""
    out = []
    for sentence in re.split(r"(?<=[.!?…;])\s+|\n", _memory(data, bid).replace("**", "")):
        if not OWE_RX.search(sentence) or not _names_in(sentence, who):
            continue
        parts = [p for p in re.split(r",\s*", sentence) if _names_in(p, who)]
        if len(parts) == 1 and sentence.count(",") >= 2:  # one bit of a list, with its head: «Обещал словами: … Gost латунь»
            q = parts[0].strip(" -—")
            head = sentence.split(":", 1)[0].strip(" -—") if ":" in sentence[:40] and ":" not in q else ""
            q = (head + ": … " + q) if head else q
        else:
            q = sentence.strip(" -—")
        if q and q not in out:
            out.append(q[:200])
    return out[:3]


def _owes(data, bid, who, now=None):
    """It has given the person a word: an open deed to them, a «потом» for them, or its memory says it owes them."""
    now = now or time.time()
    try:
        import deedcheck
        if any(deedcheck._same(d.get("to"), who) for d in deedcheck.open_deeds(deedcheck.load(data, bid), now)):
            return True
    except Exception:      # noqa: BLE001
        pass
    try:
        import goals
        if any(deedcheck._same(r.get("for"), who) for r in goals.later(data, bid, now)):
            return True
    except Exception:      # noqa: BLE001
        pass
    return bool(owed_quotes(data, bid, who))


def _let_go(data, bid, who, now, text=""):
    """Its open deeds and «потом» for the person end: they were let go (of the thing named, or all when none is named —
    «мне не нужно сено» lets go of the hay, not of the firewood)."""
    try:
        import deedcheck
        low = " " + str(text or "").lower() + " "
        named = deedcheck._thing(low, deedcheck._metal_of_words(low))
    except Exception:      # noqa: BLE001
        return
    try:
        book = deedcheck.load(data, bid)
        n = 0
        for d in deedcheck.open_deeds(book, now):
            if named is not None and not deedcheck._about(dict(d, src=None), str(text or "")):
                continue
            if deedcheck._same(d.get("to"), who) or (d.get("src") != "слово" and deedcheck._same(d.get("who"), who)):
                d["state"], d["ended"], d["why"] = "dropped", round(now, 1), "%s снял(а): не нужно" % who
                n += 1
        if n:
            deedcheck.save(data, bid, book)
    except Exception:      # noqa: BLE001
        pass
    try:
        import goals
        rows = goals.later(data, bid, now)
        def of_named(r):
            if named is None:
                return True
            w = " " + goals.item_words(r).lower() + " "
            th = deedcheck._thing(w, deedcheck._metal_of_words(w))
            return th is not None and (th["rx"] == named["rx"] or th["label"] == named["label"]
                                       or bool(th.get("metal")) and th.get("metal") == named.get("metal"))
        keep = [r for r in rows if not (r.get("for") and deedcheck._same(r.get("for"), who) and of_named(r))]
        if len(keep) != len(rows):
            goals._save_later(data, bid, keep)
    except Exception:      # noqa: BLE001
        pass


def releases(data, bid, now=None):
    """{who (lower): {"who", "t", "text"}} — promises let go these RELEASE_KEEP seconds."""
    now = now or time.time()
    rows = _load(data, bid).get("released") or {}
    return {k: r for k, r in rows.items() if isinstance(r, dict) and now - float(r.get("t") or 0) < RELEASE_KEEP}


def released_by(data, bid, who, now=None):
    """The record of the person's letting go, or None."""
    if not who:
        return None
    for r in releases(data, bid, now).values():
        if _same_person(r.get("who"), who):
            return r
    return None


def _same_person(a, b):
    a, b = str(a or "").lower().strip("@ "), str(b or "").lower().strip("@ ")
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        import memrules
        return memrules.named(b[:1].upper() + b[1:], a) or memrules.named(a[:1].upper() + a[1:], b)
    except Exception:      # noqa: BLE001
        return a[:4] == b[:4]


def memory_lines(data, bid, now=None):
    """For the top of the turn: its memory still says it owes one who let it go — that holds no more (RELEASE_SHOWN turns
    for one wording of the memory)."""
    now = now or time.time()
    rows = releases(data, bid, now)
    if not rows:
        return []
    rec = _load(data, bid)
    shown = json.loads(json.dumps(rec.get("relShown") or {}))       # (a copy: saved only when it changed)
    sig = hashlib.md5(_memory(data, bid).encode("utf-8")).hexdigest()[:12]
    if shown.get("mem") != sig:
        shown = {"mem": sig, "n": {}}
    out = []
    for k, r in rows.items():
        quotes = owed_quotes(data, bid, r.get("who"))
        if not quotes or shown["n"].get(k, 0) >= RELEASE_SHOWN:
            continue
        shown["n"][k] = shown["n"].get(k, 0) + 1
        out.append("В твоей памяти: %s. %s снял(а) это с тебя (%s: «%s») — это больше не держит: не делай и не обещай "
                   "снова; при сжатии памяти не переноси." % ("; ".join("«%s»" % q for q in quotes), r.get("who"),
                                                                time.strftime("%d.%m %H:%M", time.localtime(r["t"])),
                                                                str(r.get("text") or "")[:120]))
    if shown != rec.get("relShown"):
        rec["relShown"] = shown
        _save(data, bid, rec)
    return out


def squeeze_note(data, bid, now=None):
    """For the squeeze of its memory: whose promises were let go — not written again."""
    rows = releases(data, bid, now)
    if not rows:
        return ""
    return "\n".join(["Эти обещания с тебя сняли те, кому ты их давал(а): в память их не переноси (можно одной строкой "
                      "«<кто> снял(а) с меня обещание»):"] +
                     ["- %s, %s: «%s»" % (r.get("who"), time.strftime("%d.%m", time.localtime(r["t"])),
                                          str(r.get("text") or "")[:120]) for r in rows.values()])


def _release_moments(data, bid, batch, now):
    """The «[обещание снято]» blocks of this turn: a person who has its word lets it go («мне не нужно», «прощаю тебе
    долг»). A player is heard always (its words to a resident by name); a neighbour — only when it has its word."""
    out, done = [], set()
    rec = None
    for e in batch or []:
        try:
            if e.get("type") != "chat" or e.get("via") == "panel" or not e.get("from") or not e.get("text"):
                continue
            if not e.get("toBot") or e.get("why") in ("maybe", "group"):
                continue
            who = str(e["from"])
            if who.lower() in done or not released_line(e.get("text")):
                continue
            if not _owes(data, bid, who, now) and (e.get("fromBot") or not DEBT_RX.search(_fold(e.get("text")))):
                continue                    # («не надо делать глупостей» to one who owes it nothing: no promise to let go)
            done.add(who.lower())
            rec = rec if rec is not None else _load(data, bid)
            rel = rec.setdefault("released", {})
            rel[who.lower()] = {"who": who, "t": round(now, 1), "text": str(e.get("text"))[:200]}
            _let_go(data, bid, who, now, e.get("text"))
            out.append(RELEASE_BLOCK % (who, str(e.get("text"))[:200], who))
        except Exception:      # noqa: BLE001
            continue
    if rec is not None:
        rec["released"] = {k: r for k, r in (rec.get("released") or {}).items()
                           if isinstance(r, dict) and now - float(r.get("t") or 0) < RELEASE_KEEP}
        _save(data, bid, rec)
    return out, done


def moment_lines(data, bid, batch):
    """The «[отношение]» block for the chat lines of this turn that are such words, said to this resident by a person
    (a player; not a neighbour — the bonds of the bots keep their own ways, mind.py §14). Up to two senders. A promise
    let go comes first, as its own block (_release_moments), and is no «прощение» to weigh."""
    out, released = _release_moments(data, bid, batch, time.time())
    seen = {}
    for e in batch or []:
        try:
            if e.get("type") != "chat" or e.get("fromBot") or e.get("via") == "panel" or not e.get("from"):
                continue
            if not e.get("toBot") or e.get("why") in ("maybe", "group"):
                continue                                # not said to it by name (or not to it at all)
            ks = kinds(e.get("text"))
            if str(e["from"]).lower() in released:
                ks = [k for k in ks if k != "forgive"]
            if ks:
                seen.setdefault(str(e["from"]), [])
                for k in ks:
                    if k not in seen[str(e["from"])]:
                        seen[str(e["from"])].append(k)
        except Exception:      # noqa: BLE001
            continue
    if not seen:
        return out
    rec = _load(data, bid)
    now = time.time()
    for who, ks in list(seen.items())[:2]:
        last = float(rec.get(who.lower()) or 0)
        if now - last < GAP:
            continue
        rec[who.lower()] = round(now, 1)
        what = ", ".join(WORDS[k] for k in ks)
        out.append(BLOCK % (who, what, _where_it_stands(data, bid, who), who))
    if out:
        for k in [k for k, t in rec.items() if isinstance(t, (int, float)) and now - float(t or 0) > 86400]:
            rec.pop(k, None)
        _save(data, bid, rec)
    return out


def evening_line(data, bid):
    """The evening's question about the people of the day (soul.evening_text): not a number to put — a look back."""
    try:
        now = opinions.opinion_line(data, bid, limit=240)
    except Exception:      # noqa: BLE001
        now = ""
    return ("Люди дня: кто сегодня был к тебе добр, обидел, просил прощения, обещал или хвалил — и как ты к нему теперь? "
            "%sЕсли что-то сдвинулось — `мнение <имя> ±N '<за что>'` (понемногу; обида остывает со временем, слова — "
            "не дела); нет — ничего не пиши." % ((now + " ") if now else ""))
