"""Memory hygiene (15.11, the player's review of «Проба»): two small things around a resident's memory.

1. forget_everywhere(data, bot, word): one way to take a fact out of EVERY store at once — memory.md, self.md, diary.md,
   memories.jsonl (its recalls put a removed fact back into memory.md: «Нарам» came back to Марфа after memory.md alone was
   cleaned), dayplan.json. `bot.py забыть-везде '<слово>'` shows what would go; with «да» it goes (a copy of every changed file
   stays in brain/forget-backup/<stamp>/).
2. squeeze_note(data, bot): added to the memory squeeze prompt (brains._squeeze). The Haiku summary turned Лука into «она» and
   swapped who gave what to whom, so the squeeze is told the names with their gender (bots.json «female») and the last
   transfers as the board wrote them — «кто → кому», never turned round. squeeze_names(data, bot): the names alone — the
   soul's squeeze (22.11: it writes no handovers any more, the journals keep them).
"""
import json
import os
import re
import time

import jsonio

SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+")
GIVE = re.compile(r"^дал (.+?): (.+)$")


def _brain(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain")


def _read(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(p, text):
    jsonio.write_text(p, text)


def word_rx(word):
    w = " ".join(str(word or "").strip(" '\"«»").split())
    if len(w) < 3:
        raise ValueError("слово короче трёх букв: так вычистишь лишнее — дай слово подлиннее")
    return re.compile(re.escape(w), re.I)


def strip_sentences(text, rx):
    """The text without the sentences that hold the word (paragraphs and line breaks stay; a line left empty goes).
    Returns (new text, removed sentences)."""
    removed, out = [], []
    for line in text.split("\n"):
        if not rx.search(line):
            out.append(line)
            continue
        keep = []
        for s in SENT_SPLIT.split(line):
            if not rx.search(s):
                keep.append(s)
                continue
            head, sep, tail = s.partition(": ")
            items = re.split(r",\s*", tail) if sep else []
            if len(items) > 1 and not rx.search(head):      # «Не закончено: а, б Нарама, в.» — only the item goes
                rest = [i for i in items if not rx.search(i)]
                removed.extend(i.strip() for i in items if rx.search(i))
                if rest:
                    end = s.rstrip()[-1] if s.rstrip()[-1] in ".!?…" else ""
                    keep.append(head + sep + ", ".join(i.rstrip(".!?… ") for i in rest) + end)
            else:
                removed.append(s.strip())
        rest = " ".join(keep).strip()
        if rest and rest not in ("-", "*", "**"):
            lead = line[:len(line) - len(line.lstrip())]
            out.append(lead + rest)
    new = "\n".join(out)
    new = re.sub(r"\n{3,}", "\n\n", new)
    return new, removed


def strip_lines(text, rx):
    """A diary: whole lines (entries) with the word go."""
    removed, out = [], []
    for line in text.split("\n"):
        if rx.search(line):
            removed.append(line.strip())
        else:
            out.append(line)
    return "\n".join(out), removed


def forget_everywhere(data, bot, word, apply=False, why="", now=None):
    """What holds `word` in the resident's stores, and with apply=True takes it out. {file: [snippets]}."""
    now = time.time() if now is None else now
    rx = word_rx(word)
    bd = _brain(data, bot)
    found, changed = {}, {}
    for fname in ("memory.md", "self.md"):
        s = _read(os.path.join(bd, fname))
        if s and rx.search(s):
            new, removed = strip_sentences(s, rx)
            found[fname] = removed
            changed[fname] = new
    s = _read(os.path.join(bd, "diary.md"))
    if s and rx.search(s):
        new, removed = strip_lines(s, rx)
        found["diary.md"] = removed
        changed["diary.md"] = new
    s = _read(os.path.join(bd, "dayplan.json"))
    if s and rx.search(s):
        try:
            pl = json.loads(s)
            items = [i for i in pl.get("items") or [] if not rx.search(str(i.get("text") or ""))]
            found["dayplan.json"] = [str(i.get("text"))[:120] for i in pl.get("items") or [] if rx.search(str(i.get("text") or ""))]
            pl["items"] = items
            changed["dayplan.json"] = json.dumps(pl, ensure_ascii=False)
        except (ValueError, AttributeError):
            pass
    mems = None
    try:
        import soulmem
        mems = soulmem.load(data, bot)
    except Exception:      # noqa: BLE001 — no soul memory here
        mems = None
    hit = [m for m in mems or [] if rx.search(str(m.get("text") or ""))]
    if hit:
        found["memories.jsonl"] = ["№%s: %s" % (m.get("id"), str(m.get("text"))[:100]) for m in hit]
    if not apply or not found:
        return found
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    bk = os.path.join(bd, "forget-backup", stamp)
    os.makedirs(bk, exist_ok=True)
    for fname, text in changed.items():
        src = os.path.join(bd, fname)
        old = _read(src)
        if old is not None:
            _write(os.path.join(bk, fname), old)
        _write(src, text if text.endswith("\n") or not old or not old.endswith("\n") else text + "\n")
    if hit:
        import soulmem
        with soulmem._locked(data, bot):
            allm = soulmem.load(data, bot, gone=True)
            _write(os.path.join(bk, "memories.jsonl"), "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in allm))
            ids = {str(m.get("id")) for m in hit}
            for m in allm:
                if str(m.get("id")) in ids and not m.get("gone"):
                    m.update(gone=True, goneAt=round(now, 1), goneBy=soulmem.OWN,
                             goneWhy=(str(why).strip(" '\"")[:200] or "забыто везде: %s" % word))
            soulmem._save(data, bot, allm)
    return found


# ---- the squeeze: names with gender, who gave what to whom ----

def roster(data):
    """[(name, female)] of the bots in bots.json."""
    bots = jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or []
    return [(str(b.get("name")), bool(b.get("female"))) for b in bots if b.get("name")]


def transfers(data, bot, n=12):
    """The board's last transfers that touch this bot, as «кто → кому: что» (the board's log: «дал <кому>: <что>»)."""
    names = dict((str(b.get("id")), str(b.get("name"))) for b in _bots(data))
    me = names.get(str(bot))
    log = jsonio.read(os.path.join(data, "claudebots", "village.json"), {}, kind=dict).get("log") or []
    out = []
    for e in log:
        m = GIVE.match(str(e.get("text") or ""))
        giver = e.get("name")
        if not m or not giver:
            continue
        to = m.group(1).strip()
        if me and me not in (giver, to):
            continue
        out.append("%s%s → %s: %s" % (time.strftime("%H:%M ", time.localtime(e["t"])) if e.get("t") else "", giver, to, m.group(2)))
    return out[-n:]


def _bots(data):
    return jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict).get("bots") or []


def squeeze_names(data, bot):
    """The names with their gender, for the squeeze; "" when there are no bots."""
    ros = roster(data)
    if not ros:
        return ""
    own = next((b for b in _bots(data) if str(b.get("id")) == str(bot)), None)
    lines = ["Рода и стороны не путай. Жители с родом (по записи мира): " +
             "; ".join("%s — %s" % (nm, "она" if fem else "он") for nm, fem in ros) +
             ". Игроков называй по имени, без «он/она»."]
    if own:
        lines.append("Ты сам — %s." % ("она" if own.get("female") else "он"))
    return "\n".join(lines)


def squeeze_note(data, bot, n=12):
    """The lines added to the memory-squeeze prompt of an agent without a soul; "" when there is nothing to say."""
    names = squeeze_names(data, bot)
    if not names:
        return ""
    lines = [names]
    tr = transfers(data, bot, n)
    if tr:
        lines.append("Передачи, как записала доска («кто → кому»; кто отдал, тот слева; направление не переворачивай, "
                     "«мне отдали» и «я отдал» не меняй местами):\n" + "\n".join("- " + t for t in tr))
    else:
        lines.append("Кто кому что отдал — пиши в том направлении, как в итогах команд и событиях выше: «отдал Луке» ≠ «отдал мне».")
    return "\n".join(lines)
