"""What the engineers fixed and added, for the residents: a lesson «X does not work» goes stale once X is fixed.
A past failure is a reason to try again once its cause has been fixed.

claudebots/fixes.jsonl — one fix a line: {t, id (eN or ""), orders: [keys], title, now, source, files, label}.
  source «resolve» — overseer.py resolve eN (the item's title and the engineer's note), «deploy» — deploy_mod.py after
  a deploy that came up without errors (its label and its .cs files), «orders» — lines of ORDERS.md that changed
  (seen by the service, check_orders, when the live ORDERS.md changes), «backfill» — 21–22.10 written afterwards, «hand» — fixlog.py add.
A key is an order or a skill: the verb as the agent types it (descend, ride, fish…) or a task number (e439).

A resident's lessons (its own memory.md, its soul's memories of kind «lesson») that say an order fails, or that the
overseer forbade it, are matched to the keys; a fix of a key newer than the lesson's last failure marks it «починено —
попробуй снова». After the fix the resident's own task events tell how it went: done — «получилось, перенеси в
Получается», failed — «снова не вышло <когда>», the lesson stands with the new date. The memory itself is the agent's:
the marks are laid over it when its prompt is built (brains.py), never written into memory.md.

  python claudebot/fixlog.py list [days]                  — the journal
  python claudebot/fixlog.py add eN orders=ride,descend 'что теперь умеет'
  python claudebot/fixlog.py marks <bot>                  — what the resident would be shown now
"""
import hashlib
import json
import jsonio
import os
import re
import sys
import threading
import time

FILE = "fixes.jsonl"
ORDERS_SNAP = "fixes-orders.json"
HERE = os.path.dirname(os.path.abspath(__file__))
ORDERS_MD = os.path.join(HERE, "ORDERS.md")
FRESH_DAYS = 10             # a fix older than this marks nothing: the lesson after it is the resident's own experience
TEXT = 170

# Keys by their Russian words and kin (lower case; a lesson says «верхом», «на оленя», a fix «ride/goto»).
ALIAS = {
    "ride": r"\bride\b|\bmount\b|\bdismount\b|верхом|олен[ьяюе]|\bлос(?:ь|я|ю|ем|е)\b|\bсадит\w* на|\bсесть на",
    "descend": r"\bdescend\b|спуск\w*",
    "fish": r"\bfish(?:spot)?\b|рыбал\w*|\bрыб[уаы]\b|удочк\w*|улов",
    "go": r"\bgo\b|перегон\w*",
    "goto": r"\bgoto\b",
    "unstuck": r"\bunstuck\b",
    "vein": r"\bvein\b|\bжил[аыуеой]\b",
    "smelt": r"\bsmelt\b|плавк\w*",
    "bloom": r"\bbloom\b|сыродутн\w*",
    "craft": r"\bcraft\b|дроб\w*",
    "bush": r"\bbush\b|\bкуст\w*|черен\w*",
    "orchard": r"\borchard\b|\bсад[ауы]?\b",
    "hunt": r"\bhunt\b|охот\w*|разделк\w*|туш[аиуе]\b",
    "wear": r"\bwear\b|\bunwear\b",
    "follow": r"\bfollow\b|следова\w* за",
    "animals": r"\banimals\b",
    "ямка": r"ямк\w*|засып\w*",
    "store": r"\bstore\b",
    "give": r"\bgive\b",
    "cook": r"\bcook\b",
}
# The mod's «do» of a key's orders, to read how it went after the fix in the resident's events.
DOS = {"ride": ("ride", "mount"), "fish": ("fish", "fishspot"), "go": ("seq", "go"), "vein": ("vein", "dig"),
       "ямка": ("minestep",)}
# What a lesson that the order fails or is forbidden says.
NEG = re.compile(r"не\s+получ|не\s+работа|не\s+выход|не\s+вышл|не\s+вышел|сломан|не\s+пробов|не\s+повтор|не\s+умею|"
                 r"не\s+могу|запрет|отдан\w*\s+инженер|не\s+садит|нельзя|не\s+ловит|падает|отказыва",
                 re.IGNORECASE)
# A heading whose sub-list is failures, every line of it («Чего не делать:» is conduct: only its lines that say so).
NEG_HEAD = re.compile(r"не\s+получается|не\s+работает|не\s+выходит", re.IGNORECASE)
BROKEN = re.compile(r"сломан|инженер|не\s+получ|не\s+работа|не\s+выход", re.IGNORECASE)
NOT_FIX = re.compile(r"^\s*(?:слито|кода\s+не\s+касается|не\s+ошибка|не\s+повторя|уже\s+вылечено|смотритель:)",
                     re.IGNORECASE)
OWNER_ROLE = r"\b(?:админ\w*|владел\w*\s+сервер\w*)\b"
_lock = threading.Lock()
_orders_seen = {"mtime": None}
_events_cache = {}


def path(data):
    return os.path.join(data, "claudebots", FILE)


# ---- keys ----

_verbs = {"mtime": None, "set": set()}


def order_verbs():
    """The verbs of ORDERS.md («- `verb …`» lines) — what a lesson or a fix may name in Latin letters."""
    try:
        mt = os.path.getmtime(ORDERS_MD)
    except OSError:
        return set(ALIAS)
    if _verbs["mtime"] != mt:
        vs = set()
        with open(ORDERS_MD, encoding="utf-8") as f:
            for line in f:
                for m in re.finditer(r"`([a-z][a-z_]+)\b", line):
                    vs.add(m.group(1))
        _verbs.update(mtime=mt, set=vs)
    return _verbs["set"]


def _unquoted(text):
    """Without what the mod answered in English (in «…» or "…"): «I am there as I see it» names no order."""
    return re.sub(r"«[^»]*»|\"[^\"]*\"", " ", str(text or ""))


def keys_of(text, fix=False):
    """The orders and skills a text is about: task numbers, ORDERS.md verbs in backticks, the words of ALIAS. A fix's
    text without the mod's English quotes; a lesson's «…» are its own words and count."""
    t = (_unquoted(text) if fix else str(text or "")).lower().replace("ё", "е")
    out = []
    for m in re.finditer(r"\be(\d{2,4})\b", t):
        out.append("e" + m.group(1))
    verbs = order_verbs()
    for m in re.finditer(r"`([a-z][a-z_]+)", t):
        if m.group(1) in verbs and m.group(1) not in out:
            out.append(m.group(1))
    for key, rx in ALIAS.items():
        if key not in out and re.search(rx, t):
            out.append(key)
    if not fix and len(out) > 1 and "goto" in out:
        out.remove("goto")      # «fish и goto к озеру»: the walk is how it went there, not what failed
    return out


# ---- the journal ----

def entries(data, days=None):
    out = []
    try:
        with open(path(data), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("t"):
                    out.append(e)
    except OSError:
        return []
    if days:
        out = [e for e in out if float(e["t"]) >= time.time() - days * 86400]
    return sorted(out, key=lambda e: float(e["t"]))


def add(data, entry):
    e = dict(entry)
    e.setdefault("t", round(time.time(), 1))
    e["orders"] = [k for k in dict.fromkeys(e.get("orders") or []) if k]
    p = path(data)
    with _lock:
        jsonio.append_line(p, e)
    return e


def _now_part(note):
    """What the resident can do now, from an engineer's note: its «Теперь …» sentence, else none."""
    m = re.search(r"Теперь.*?(?=[.;](?:\s|$)|$)", str(note or ""), re.DOTALL)     # (not at «bot.py», «21.10»)
    return m.group(0).strip()[:TEXT] if m else ""


def record_resolve(data, item, note=""):
    """overseer.py resolve: the closed item as a fix of the orders its title names (the note's when the title names
    none). Merged or not-a-bug closings are no fix."""
    note = str(note or item.get("note") or "")
    if NOT_FIX.search(note):
        return None
    title = str(item.get("title") or "")
    orders = [k for k in keys_of(title, fix=True) if not re.match(r"e\d+$", k)] or \
        [k for k in keys_of(note[:300], fix=True) if not re.match(r"e\d+$", k)]
    return add(data, {"t": round(float(item.get("resolvedAt") or time.time()), 1), "id": str(item.get("id") or ""),
                      "orders": orders, "title": title[:TEXT], "now": _now_part(note), "source": "resolve"})


FILE_KEYS = {"Descend.cs": ["descend"], "Fishing.cs": ["fish"], "Riding.cs": ["ride"], "Rope.cs": ["ride"],
             "Seq.cs": ["go"], "Stuck.cs": ["unstuck"], "Smelting.cs": ["smelt"], "Ironworks.cs": ["bloom"],
             "Bushes.cs": ["bush"], "Orchard.cs": ["orchard"], "Hunting.cs": ["hunt"], "Veins.cs": ["vein"]}


def record_deploy(data, label, files):
    """deploy_mod.py, after the server came up without compile errors: the label's task numbers and orders, the files'."""
    ids = re.findall(r"\be\d{2,4}\b", str(label or ""))
    orders = [k for k in keys_of(label, fix=True) if not re.match(r"e\d+$", k)]
    for f in files or []:
        orders += FILE_KEYS.get(os.path.basename(f), [])
    return add(data, {"id": ",".join(ids), "orders": orders, "title": str(label or "")[:TEXT], "now": "",
                      "source": "deploy", "files": [os.path.basename(f) for f in files or []]})


def _orders_lines():
    """ORDERS.md's lines by verb (a «- `verb …`» line and the indented ones under it)."""
    by, cur = {}, None
    try:
        with open(ORDERS_MD, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"- `([a-z][a-z_]+)", line)
                if m:
                    cur = m.group(1)
                elif not line.startswith((" ", "\t")):
                    cur = None
                if cur:
                    by.setdefault(cur, []).append(line.rstrip())
    except OSError:
        pass
    return by


def check_orders(data):
    """The live ORDERS.md changed since it was last seen: an «orders» fix of each verb whose lines changed. The first
    look only remembers it. Only the service calls it (brains.py): its folder's ORDERS.md is what the residents read — a
    worktree's, older or newer, would flip the snapshot back and forth."""
    try:
        mt = os.path.getmtime(ORDERS_MD)
    except OSError:
        return []
    if _orders_seen["mtime"] == mt:
        return []
    _orders_seen["mtime"] = mt
    snap_p = os.path.join(data, "claudebots", ORDERS_SNAP)
    by = _orders_lines()
    sig = {v: hashlib.md5("\n".join(ls).encode("utf-8")).hexdigest()[:12] for v, ls in by.items()}
    with _lock:
        old = jsonio.read(snap_p, kind=dict)
        if old is not None and old.get("sig") == sig:
            return []
        try:
            jsonio.write(snap_p, {"t": round(time.time(), 1), "sig": sig}, ensure_ascii=True, makedirs=False)
        except OSError:
            return []
    if old is None:
        return []
    changed = [v for v in sig if (old.get("sig") or {}).get(v) != sig[v]]
    out = []
    for v in changed[:12]:
        first = re.sub(r"^- ", "", by[v][0])[:TEXT]
        out.append(add(data, {"id": "", "orders": [v], "title": "в справке изменилось: " + first, "now": "",
                              "source": "orders"}))
    return out


# ---- a resident's lessons ----

# A rule of the game, not a breakage: «give падает, если игрока нет», «cook без сухой травы» — a fix does not undo it.
CONDITION = re.compile(r"\bесли\b|\bбез\b|\bпока\b|\bпри\b|\bнуж[енао]\w*|\bсначала\b|\bтолько\b", re.IGNORECASE)
SKIP_SECTION = re.compile(r"мест|последн|часы", re.IGNORECASE)     # «3. Места и вещи», «4. Последние часы»: not lessons
LONG = 160


def _sentences(s):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[А-ЯA-Z«`*])", s) if x.strip()]


def _focus(s, whole):
    """The part of a lesson line that says what fails: a short line whole, a long one its sentences that say so (and
    the one after a «Не выходит:» lead); a rule with a condition, unless it says broken or forbidden, none."""
    if len(s) <= LONG:
        parts = [s] if whole or NEG.search(s) else []
    else:
        sent, parts = _sentences(s), []
        for j, x in enumerate(sent):
            if NEG.search(x) or (whole and j == 0):
                parts.append(x)
                if NEG_HEAD.search(x[:40]) and x.rstrip("*").rstrip().endswith(":") and j + 1 < len(sent):
                    parts.append(sent[j + 1])
    return [p for p in dict.fromkeys(parts) if not CONDITION.search(p) or BROKEN.search(p) or
            re.search(r"запрет|не\s+пробов|не\s+садит", p, re.IGNORECASE)]


def _owners(data):
    """Administrators the server knows, including those who are offline."""
    path = os.path.join(data, "Playerdata", "playerdata.json")
    players = jsonio.read(path, kind=list, encoding="utf-8-sig")
    if players is None:
        return []
    return [p["LastKnownPlayername"] for p in players if isinstance(p, dict) and str(p.get("RoleCode") or "").casefold() in ("admin", "owner")
            and isinstance(p.get("LastKnownPlayername"), str) and p["LastKnownPlayername"]]


def memory_lessons(text, owners=()):
    """The lessons of memory.md that say an order fails or is forbidden: [(line index, line, focus text)]. A sub-list
    under «Не получается:» counts whole; «Места», «Последние часы» are not lessons; a player's own orders not touched."""
    names = [r"(?<!\w)" + re.escape(name) + r"(?!\w)" for name in owners]
    owner = re.compile("|".join([OWNER_ROLE, *names]), re.IGNORECASE)
    out, head_indent, skip = [], None, False
    for i, line in enumerate(str(text or "").splitlines()):
        s = line.strip()
        if not s:
            continue
        indent = len(line) - len(line.lstrip())
        if head_indent is not None and indent <= head_indent:
            head_indent = None
        if re.match(r"^\*\*\d+\.|^#+\s", s):        # a section header
            head_indent, skip = None, bool(SKIP_SECTION.search(s))
            continue
        if skip:
            continue
        if NEG_HEAD.search(s) and s.rstrip("*").rstrip().endswith(":"):
            head_indent = indent
            continue
        if owner.search(s) and not BROKEN.search(s):
            continue
        focus = _focus(s, head_indent is not None)
        if focus:
            out.append((i, line, " ".join(focus)))
    return out


def _overlap(a, b, drop=()):
    try:
        import soulmem
        sa, sb = set(soulmem.stems(a)), set(soulmem.stems(b))
    except Exception:      # noqa: BLE001
        sa, sb = set(re.findall(r"\w{4,}", a.lower())), set(re.findall(r"\w{4,}", b.lower()))
    return len((sa & sb) - set(drop))


def _bot_events(data, bot):
    return os.path.join(data, "claudebots", str(bot), "events.jsonl")


def _results(data, bot):
    """The resident's task results (done/failed) from its events, the current file and the one rolled over: [(t, do, state, msg)]."""
    out = []
    for p in (_bot_events(data, bot) + ".old", _bot_events(data, bot)):
        try:
            st = os.stat(p)
        except OSError:
            continue
        key = (p, st.st_mtime, st.st_size)
        hit = _events_cache.get(p)
        if hit and hit[0] == key:
            out += hit[1]
            continue
        rows = []
        try:
            with open(p, "rb") as f:
                f.seek(max(0, st.st_size - 3000000))
                for raw in f:
                    if b'"task"' not in raw or (b'"done"' not in raw and b'"failed"' not in raw):
                        continue
                    try:
                        e = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if e.get("type") == "task" and e.get("state") in ("done", "failed"):
                        rows.append((float(e.get("t") or 0), str(e.get("do") or ""), e["state"], str(e.get("msg") or "")))
        except OSError:
            continue
        _events_cache[p] = (key, rows)
        out += rows
    return sorted(out)


def _day(t):
    return time.strftime("%d.%m", time.localtime(t))


def _when(t):
    return time.strftime("%d.%m %H:%M", time.localtime(t))


def fix_text(f, soul=False):
    if f.get("source") == "orders":
        what = f.get("title")
    else:
        what = f.get("now") or "починили «%s»" % f.get("title")
    if soul:
        return str(what or "")[:TEXT]
    return "%s%s: %s" % (_day(float(f["t"])), " по " + f["id"] if f.get("id") else "", str(what or "")[:TEXT])


def marks_for(data, bot, lines, now=None, soul=False):
    """For each lesson line, the marks of the keys a fix has touched since: [(line, [mark, …])]."""
    now = now or time.time()
    fixes = [f for f in entries(data) if float(f["t"]) >= now - FRESH_DAYS * 86400]
    if not fixes:
        return []
    results = None
    out = []
    for line in lines:
        ks = keys_of(line)
        marks = []
        for k in ks:
            hit = [f for f in fixes if k in (f.get("orders") or []) or (re.match(r"e\d+$", k) and k in
                                                                          str(f.get("id") or "").split(","))]
            # The fix most like the lesson (the newest of equals); a long lesson in plain words («охота почти не
            # работала: дичь уходила») only by a fix that shares a word with it beyond the order's own.
            words = [m.group(0) for m in re.finditer(ALIAS[k], line.lower())] if k in ALIAS else [k]
            try:
                import soulmem
                drop = set(soulmem.stems(" ".join(words)))
            except Exception:      # noqa: BLE001
                drop = set()
            score = {id(f): _overlap(line, "%s %s" % (f.get("title"), f.get("now")), drop) for f in hit}
            if "`" not in line and len(line) > 60 and not re.match(r"e\d+$", k) and not BROKEN.search(line) \
                    and not re.search(r"запрет|не\s+пробов|не\s+садит", line, re.IGNORECASE):
                hit = [f for f in hit if score[id(f)] >= 1]
            if not hit:
                continue
            # (of equals, a fix of this order alone — «отвязать оленя» rather than «ride и goto без y»)
            f = max(hit, key=lambda h: (score[id(h)], len(h.get("orders") or []) == 1, float(h["t"])))
            ids = sorted({x for h in hit for x in str(h.get("id") or "").split(",") if x})
            if results is None:
                results = _results(data, bot)
            dos = DOS.get(k, (k,))
            after = [r for r in results if r[0] > float(f["t"]) and r[1] in dos]
            name = k
            if after and after[-1][2] == "done":
                marks.append("%s — после починки получилось %s: перенеси урок в «Получается»" % (
                    name, _when(after[-1][0])) if not soul else
                    "%s — после того, как поправили, у тебя вышло (%s)" % (name, _day(after[-1][0])))
            elif after:
                marks.append("%s — починили %s (%s), но %s снова не вышло: %s — урок в силе, с этой датой" % (
                    name, _day(float(f["t"])), ", ".join(ids) or f.get("source"), _when(after[-1][0]),
                    after[-1][3][:120]) if not soul else
                    "%s — поправили, но и после того не вышло: %s" % (name, after[-1][3][:100]))
            else:
                ban = re.search(r"запрет|не\s+садит|не\s+пробов|отдан", line, re.IGNORECASE)
                tail = " — запрет снят: причину починили, попробуй" if ban else " — попробуй снова, когда понадобится"
                if soul:
                    marks.append("%s — говорят, мастера поправили: %s; можно попробовать снова" % (name, fix_text(f, True)))
                else:
                    more = (" (ещё %s)" % ", ".join(i for i in ids if i != f.get("id"))) if len(ids) > 1 else ""
                    marks.append("%s — починено %s%s%s" % (name, fix_text(f), more, tail))
        if marks:
            out.append((line, marks))
    return out


def annotate_memory(data, bot, text, now=None, soul=False):
    """memory.md with the marks under its lessons (⟳ lines); the text itself as it was. (text, marks found)."""
    lines = str(text or "").splitlines()
    found = memory_lessons(text, _owners(data))
    if not found:
        return text, []
    marked = marks_for(data, bot, [focus for _, _, focus in found], now=now, soul=soul)
    if not marked:
        return text, []
    by_focus = dict(marked)
    by_line = {i: by_focus[focus] for i, _, focus in found if focus in by_focus}
    out = []
    for i, line in enumerate(lines):
        out.append(line)
        for m in by_line.get(i, []):
            indent = " " * (len(line) - len(line.lstrip()) + 2)
            out.append("%s⟳ %s" % (indent, m))
    return "\n".join(out), marked


def news_lines(marked, soul=False):
    """The prompt's section of the marks (one per lesson)."""
    if not marked:
        return []
    if soul:
        head = "Что поменялось в мире с тех пор, как у тебя не вышло (это сказали мастера; верить ли — тебе):"
    else:
        head = ("Что нового: инженеры починили то, что у тебя в уроках «не получается» (пометки кода; урок в памяти "
                "перепишешь сам при сжатии — вышло: в «Получается», снова нет: оставь с новой датой и причиной):")
    out = [head]
    for line, marks in marked:
        lesson = re.sub(r"^[\s\-*]+", "", line).strip()[:110]
        out.append("- «%s»: %s" % (lesson, "; ".join(marks)))
    return out


def soul_lessons(data, bot):
    """A soul's own lessons (soulmem, kind «lesson», not faded) that say something fails."""
    try:
        import soulmem
        mems = soulmem.load(data, bot)
    except Exception:      # noqa: BLE001
        return []
    return [str(m.get("text") or "") for m in mems
            if m.get("kind") == "lesson" and not m.get("gone") and NEG.search(str(m.get("text") or ""))]


def main(argv):
    data = os.environ.get("CLAUDEBOT_DATA") or os.path.join(os.path.expanduser("~"), "VintageStoryServer")
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        for e in entries(data, float(argv[1]) if len(argv) > 1 else 14):
            print("%s %-6s %-8s [%s] %s%s" % (_when(float(e["t"])), e.get("id") or "", e.get("source"),
                                             ",".join(e.get("orders") or []), e.get("title"),
                                             (" — " + e["now"]) if e.get("now") else ""))
    elif cmd == "add" and len(argv) > 1:
        kv = dict(a.split("=", 1) for a in argv[2:] if "=" in a and not a.startswith("'"))
        text = " ".join(a for a in argv[2:] if not re.match(r"^[a-z]+=", a))
        orders = [k for k in (kv.get("orders") or "").split(",") if k] or keys_of(text)
        print(json.dumps(add(data, {"id": argv[1], "orders": orders, "title": text[:TEXT], "now": text[:TEXT],
                                    "source": "hand"}), ensure_ascii=False))
    elif cmd == "marks" and len(argv) > 1:
        bot = argv[1]
        try:
            with open(os.path.join(data, "claudebots", bot, "brain", "memory.md"), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        _, marked = annotate_memory(data, bot, text)
        print("\n".join(news_lines(marked)) or "— пометок нет —")
        soul = marks_for(data, bot, soul_lessons(data, bot), soul=True)
        if soul:
            print("\n".join(news_lines(soul, soul=True)))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
