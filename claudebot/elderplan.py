"""A long word of the elder as ONE errand with stages (13.11.2026, Проба «валундрагм»: the elder wrote twenty lines
«ярополк …» — a five-stage settlement plan, roles for the other residents, a report after each stage — and Ярополк's
agent judged them line by line: «общий текст, конкретной просьбы нет», «веду то, что поручено конкретно»).

What the code does here (facts and tools, not a script — what to do and how stays the agent's, docs/instructions-audit):
  - brains.py waits until the elder stops typing (ELDER_QUIET after the last line) and merges their lines for this
    resident into one message (merge_batch), so the turn reads the whole text once;
  - a text with stages («Этап первый: …», or a numbered list) is written to brain/elderplan.json as an errand from the
    elder: the stages, which one is now, the notes (roles for the neighbours, a report after each stage);
  - every turn shows it (line): the stage now, the rest, the roles named in the text and the neighbours of the village;
  - the agent takes the stage as a goal the usual way (`хочу … от=<Ник>`, `занятие … от=<Ник>` — occupation.py: the body
    keeps it and does not drop it), and tells when it is over:
        этапы                              the errand and where it stands
        этапы готово ['что вышло']         the stage is over: the next one is now; the elder is told if they asked a report
        этапы раздать <Имя> '<поручение>'  a role for a neighbour: his own errand from the same elder (the elder is its source)
        этапы отказ '<почему>'             not taking it (the elder reads why in their tab, as with a goal)
"""
import os
import re
import time

import jsonio

STAGE_MIN = 2               # a text with fewer stages is no staged errand: the agent reads it as it is
LONG_LINE = 150             # chars: a line this long begins (or goes on with) a long word — the elder is still writing
KEEP_TEXT = 6000            # chars of the whole text kept
KEEP_STAGE = 900            # chars of one stage kept
FILE = "elderplan.json"     # claudebots/N/brain/

# «Этап первый:», «2. Этап второй —», «. Этап четвёртый:», «Шаг 3.», «Стадия пятая»
_STAGE = re.compile(r"^\W*(?:\d+\s*[.)]\s*)?(?:этап|стадия|шаг|фаза)\s*(?:№\s*)?([а-яёa-z0-9]+)\b[\s:.\-—,]*", re.I)
_NUMBERED = re.compile(r"^\s*(\d+)\s*[.)]\s+(\S.*)$")
_ROLES = re.compile(r"^\W*[а-яё]{0,2}(?:аспределени|оли\b|олей\b|роль\b)|распределени[ея]\s+(?:задач|ролей)", re.I)
_REPORT = re.compile(r"^\W*(?:отч[её]т|доклад|сообщ|рапорт)", re.I)
_REPORT_ANY = re.compile(r"\b(?:отч[её]т\w*|доклад\w*|рапорт\w*|сообщ(?:и|ай|ите)\w*)\b", re.I)
_ROLE_WORD = re.compile(r"[«\"“]([а-яёА-ЯЁ][а-яёА-ЯЁ \-]{2,30})[»\"”]")
_SENT = re.compile(r"(?<=[.!?])\s+")


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def load(data, bot):
    pl = jsonio.read(path(data, bot))
    return pl if isinstance(pl, dict) and pl.get("stages") is not None else None


def _save(data, bot, pl):
    jsonio.write(path(data, bot), pl)


def clear(data, bot):
    try:
        os.remove(path(data, bot))
    except OSError:
        pass


# ---- the elder's lines of one burst → one message ----

def is_burst_line(e):
    """The elder's line to this resident: what merges and what the resident waits out."""
    return (e.get("type") == "chat" and not e.get("fromBot") and bool(e.get("elder")) and bool(e.get("toBot"))
            and not e.get("private") and not e.get("tab"))


def merge_batch(batch):
    """The elder's consecutive lines to this resident in one turn's batch → one chat event (text joined by line breaks,
    «merged» — how many). Each elder's own lines apart; the other events stay where they were, the merged one at the place
    of the speaker's last line. A batch with one line per speaker comes back as it was (the same list objects)."""
    groups = {}
    for i, e in enumerate(batch):
        if is_burst_line(e):
            groups.setdefault(str(e.get("from") or "").casefold(), []).append(i)
    if not any(len(ix) > 1 for ix in groups.values()):
        return list(batch)
    drop, put = set(), {}
    for ix in groups.values():
        if len(ix) < 2:
            continue
        first, last = batch[ix[0]], batch[ix[-1]]
        texts = [str(batch[i].get("text") or "").strip() for i in ix]
        merged = dict(last)
        merged.update(text="\n".join(t for t in texts if t), merged=len(ix), t=last.get("t"))
        for k in ("elderWord", "elderAll"):
            if any(batch[i].get(k) for i in ix):
                merged[k] = next(batch[i][k] for i in ix if batch[i].get(k))
        if first.get("why") in ("name", "talk", "look", "asked") and last.get("why") not in ("name", "talk", "look", "asked"):
            merged["why"] = first["why"]
        drop.update(ix[:-1])
        put[ix[-1]] = merged
    return [put.get(i, e) for i, e in enumerate(batch) if i not in drop]


# ---- the text → stages, notes ----

def _strip_name(line, names):
    """«ярополк Этап первый…» → «Этап первый…»: the address at the start of a line (any case ending of the name)."""
    for nm in names or ():
        nm = str(nm or "").strip()
        if len(nm) < 3:
            continue
        stem = nm[:-1] if nm[-1:].lower() in "аяьйо" else nm
        m = re.match(r"^\W*(" + re.escape(stem) + r"[а-яё]{0,3})\b[\s,:;—\-]*", line, re.I)
        if m:
            return line[m.end():]
    return line


def _title(text):
    t = " ".join(text.split())
    cut = re.split(r"(?<=[.!?])\s", t, 1)[0]
    return (cut if 6 <= len(cut) <= 100 else t[:100]).rstrip(" .:;—")


def parse(text, names=()):
    """The text of an errand → {"intro", "stages": [{"n", "title", "text", "state"}], "notes": [{"kind", "text"}]} — by the
    lines (the chat's own lines): a line that begins «Этап …» (or a numbered item, when there is no «Этап») begins a stage;
    a line about the roles of residents («Распределение задач…») or a report («Отчёт…») is a note; the rest goes on with the
    block before it. Fewer than STAGE_MIN stages — «stages» is empty: it is no staged errand."""
    lines = [_strip_name(ln, names).strip() for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if re.search(r"\w", ln)]
    has_word = any(_STAGE.match(ln) for ln in lines)
    blocks, intro = [], []
    for ln in lines:
        m_num = _NUMBERED.match(ln)
        if _STAGE.match(ln) or (not has_word and m_num and not _ROLES.search(ln) and not _REPORT.match(ln)):
            blocks.append(["stage", ln])
        elif _ROLES.search(ln[:80]):
            blocks.append(["roles", ln])
        elif _REPORT.match(ln):
            blocks.append(["report", ln])
        elif blocks:
            blocks[-1][1] += " " + ln
        else:
            intro.append(ln)
    stages, notes = [], []
    for kind, body in blocks:
        if kind == "stage":
            body = re.sub(r"^[\s.:;,\-—]*(?:\d+\s*[.)]\s*)?", "", body)
            stages.append({"n": len(stages) + 1, "title": _title(body), "text": body[:KEEP_STAGE], "state": "open"})
        else:
            notes.append({"kind": kind, "text": body[:KEEP_STAGE]})
    if len(stages) < STAGE_MIN:
        return {"intro": " ".join(intro)[:KEEP_STAGE], "stages": [], "notes": []}
    return {"intro": " ".join(intro)[:KEEP_STAGE], "stages": stages, "notes": notes}


def role_lines(text):
    """The sentences of the text that name a role in quotes for a resident («Один бот — «землекоп» занимается добычей
    камня…») — [(role, sentence)], as they stand (the agent matches them with the neighbours)."""
    out = []
    for ln in str(text or "").splitlines():
        for s in _SENT.split(" ".join(ln.split())):
            m = _ROLE_WORD.search(s)
            if m and 20 <= len(s) <= 400:
                out.append((m.group(1).strip().lower(), s.strip()))
    return out


# ---- the errand of a resident ----

def store(data, bot, by, village, text, names=(), via=None, now=None):
    """The elder's text for this resident, written as an errand when it has stages: the record, or None (no stages — the
    text stays an ordinary word of the elder). A new text of the same elder replaces the old one; stages that read the
    same keep their «done»."""
    now = time.time() if now is None else now
    p = parse(text, names)
    if not p["stages"]:
        return None
    old = load(data, bot)
    if old and str(old.get("by") or "").casefold() == str(by).casefold():
        for st in p["stages"]:
            prev = next((s for s in old["stages"] if s.get("title") == st["title"]), None)
            if prev and prev.get("state") == "done":
                st["state"] = "done"
    pl = {"by": str(by), "village": village, "at": round(now, 1), "text": str(text)[:KEEP_TEXT], "intro": p["intro"],
          "stages": p["stages"], "notes": p["notes"], "report": bool(_REPORT_ANY.search(str(text))),
          "roles": role_lines(text)[:8], "handed": dict((old or {}).get("handed") or {}), "via": via}
    _advance(pl)
    _save(data, bot, pl)
    return pl


def _advance(pl):
    """cur — the number of the first stage not done (0 — all done)."""
    pl["cur"] = next((s["n"] for s in pl["stages"] if s.get("state") != "done"), 0)


def stage_now(pl):
    return next((s for s in pl["stages"] if s["n"] == pl.get("cur")), None) if pl else None


def neighbours(data, bot, entries):
    """The residents of the bot's place besides it — [(id, name, calling)] — as the village keeps them (calling: its
    own words of who it is; no roles)."""
    out = []
    try:
        import village
        board = village.load(data)
        here = village.place_of(board, bot)
        for b in entries or []:
            if b.get("id") == bot or str(b.get("id")) == str(bot):
                continue
            if village.place_of(board, b["id"]) != here:
                continue
            role = village.calling(board["members"].get(str(b["id"])))[:40]
            out.append((b["id"], str(b.get("name") or b["id"]), role))
    except Exception:      # noqa: BLE001
        pass
    return out


def line(data, bot, entries=None):
    """The errand in the agent's turn: who set it, the stage now, the rest, the notes, the neighbours; "" with none."""
    pl = load(data, bot)
    if not pl:
        return ""
    by = pl["by"]
    cur = stage_now(pl)
    head = "Поручение старосты %s%s из %d этапов" % (by, " (через %s)" % pl["via"] if pl.get("via") else "", len(pl["stages"]))
    if cur is None:
        return "%s — все этапы пройдены." % head
    done = [s["n"] for s in pl["stages"] if s.get("state") == "done"]
    rest = ["%d) %s" % (s["n"], s["title"]) for s in pl["stages"] if s["n"] > cur["n"] and s.get("state") != "done"]
    out = ["%s%s. Это ОДНО поручение, не разные просьбы: веди его по этапам, один за другим. Сейчас этап %d: %s" % (
        head, " (готово: %s)" % ", ".join(map(str, done)) if done else "", cur["n"], cur["text"])]
    if rest:
        out.append("Дальше: " + "; ".join(rest))
    if pl.get("report"):
        out.append("Староста просил докладывать — по концу этапа этапы готово 'что вышло' (скажет ему сам)")
    else:
        out.append("Кончил этап — этапы готово 'что вышло'")
    out.append("Этап берёшь целью как всегда: хочу … от=%s или занятие <что> от=%s (тело ведёт её и не бросает); "
               "отказаться — этапы отказ 'почему'" % (by, by))
    given = pl.get("handed") or {}
    if pl.get("roles") or pl["notes"] and any(n["kind"] == "roles" for n in pl["notes"]):
        roles = ["«%s»" % r for r, _ in (pl.get("roles") or [])]
        mates = [("%s%s" % (nm, " (%s)" % role if role else "")) for _id, nm, role in neighbours(data, bot, entries)]
        out.append("В тексте староста назвал роли%s для других жителей; раздать поручение соседу (от имени старосты %s): "
                   "этапы раздать <Имя> '<что делать>'%s%s" % (
                       " " + ", ".join(roles) if roles else "", by,
                       ". Соседи: " + ", ".join(mates) if mates else "",
                       ". Уже отдано: " + ", ".join(sorted(given)) if given else ""))
    return " | ".join(out)


# ---- what the agent does with it ----

def _tell(data, bot, player, text):
    """A private word to a player or a neighbour (the body's order `tell`, as occupation.tell_player_elder writes it)."""
    folder = os.path.join(data, "claudebots", str(int(bot)), "in")
    ms = int(time.time() * 1000)
    oid = "c%d%d" % (ms % 100000000, os.getpid() % 10)
    jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, oid)),
                 {"id": oid, "do": "tell", "player": player, "text": " ".join(str(text).split())[:400].strip()})


def done(data, bot, said=""):
    """The stage now is over: the next one begins; the elder hears it when they asked a report. The words for the agent."""
    pl = load(data, bot)
    cur = stage_now(pl)
    if not pl or cur is None:
        return "нет поручения с этапами"
    cur["state"] = "done"
    cur["said"] = str(said or "")[:200]
    _advance(pl)
    _save(data, bot, pl)
    nxt = stage_now(pl)
    told = ""
    if pl.get("report") or nxt is None:
        what = "Этап %d готов: %s" % (cur["n"], cur["title"])
        if said:
            what += ". " + " ".join(str(said).split())[:200]
        if nxt is None:
            what += ". Все %d этапов пройдены" % len(pl["stages"])
        try:
            _tell(data, bot, pl["by"], what)
            told = "; старосте %s сказано" % pl["by"]
        except OSError:
            pass
    if nxt is None:
        return "этап %d готов%s; все этапы пройдены" % (cur["n"], told)
    return "этап %d готов%s; теперь этап %d: %s" % (cur["n"], told, nxt["n"], nxt["text"])


def refuse(data, bot, why):
    """Not taking the errand: it is dropped, the elder reads why."""
    pl = load(data, bot)
    if not pl:
        return "нет поручения с этапами"
    why = " ".join(str(why or "").split())[:220]
    if not why:
        return "нельзя: скажи почему — этапы отказ '<почему>': %s прочтёт" % pl["by"]
    try:
        _tell(data, bot, pl["by"], "Не берусь за поручение с этапами: " + why)
    except OSError:
        pass
    clear(data, bot)
    return "поручение снято; отказ передан %s: «%s»" % (pl["by"], why)


def hand_out(data, bot, entries, name, what, now=None):
    """A role for a neighbour: his own errand from the same elder (one stage, the elder is the source, `via` — whose
    hand), written into his brain, and a private word to him so that his agent wakes. (ok, words)."""
    pl = load(data, bot)
    if not pl:
        return False, "нет поручения старосты, от имени которого раздавать"
    what = " ".join(str(what or "").split())
    if len(what) < 8:
        return False, "напиши, что ему делать: этапы раздать <Имя> '<что делать>'"
    low = str(name).casefold().replace("ё", "е")
    mate = next(((i, nm) for i, nm, _r in neighbours(data, bot, entries)
                 if nm.casefold().replace("ё", "е") == low or nm.casefold().replace("ё", "е").startswith(low)), None)
    if mate is None:
        names = ", ".join(nm for _i, nm, _r in neighbours(data, bot, entries)) or "никого"
        return False, "в твоей деревне нет такого жителя: %s" % names
    mid, mname = mate
    now = time.time() if now is None else now
    mine = _bot_name(entries, bot)
    errand = {"by": pl["by"], "village": pl.get("village"), "at": round(now, 1), "via": mine, "text": what[:KEEP_TEXT],
              "intro": "", "stages": [{"n": 1, "title": _title(what), "text": what[:KEEP_STAGE], "state": "open"}],
              "notes": [], "report": bool(pl.get("report")), "roles": [], "handed": {}, "cur": 1}
    _save(data, mid, errand)
    pl.setdefault("handed", {})[mname] = what[:200]
    _save(data, bot, pl)
    try:
        _tell(data, bot, mname, "Староста %s поручил(а) тебе через меня: %s. Это его поручение — бери целью от=%s; "
              "не берёшься — этапы отказ 'почему'." % (pl["by"], what, pl["by"]))
    except OSError:
        return True, "%s записано поручение, но слово ему не ушло — скажи сам" % mname
    return True, "%s: поручение от старосты %s записано и передано" % (mname, pl["by"])


def _bot_name(entries, bot):
    for b in entries or []:
        if str(b.get("id")) == str(bot):
            return str(b.get("name") or bot)
    return str(bot)


def run(data, bot, entries, words):
    """bot.py этапы …"""
    words = [str(w) for w in words]
    if not words:
        print(line(data, bot, entries) or "Поручения старосты с этапами нет.")
        return
    verb, rest = words[0].lower(), words[1:]
    if verb in ("готово", "done", "сделано"):
        print(done(data, bot, " ".join(rest)))
    elif verb in ("отказ", "отказаться", "refuse"):
        print(refuse(data, bot, " ".join(rest)))
    elif verb in ("раздать", "дать", "передать") and rest:
        print(hand_out(data, bot, entries, rest[0], " ".join(rest[1:]))[1])
    else:
        print("этапы | этапы готово ['что вышло'] | этапы раздать <Имя> '<что делать>' | этапы отказ '<почему>'")
