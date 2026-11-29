"""Справочник жителя: how the body does things, one topic per file in claudebot/manual/*.md. The soul's agent reads a
topic when it needs it (`python bot.py help <тема>`), so its system prompt keeps only the index, a line per topic
(docs/soul.md, «Системный промпт»; 20.10 the mechanics were ~70% of AGENT.md's 20–25k tokens).

    topics()                [(name, summary, aliases)] in the index order
    get(name)               a topic's text by its name or a Russian alias, forgiving (case, ё, hyphens, word endings,
                            a phrase around an alias); None when nothing fits
    find(name)              names of the topics the name or an alias hits exactly (help's «см. также»)
    index_text()            the index for the prompt, one line per topic (≤ 2500 chars)
    help_text()             `help` without a name: the index and how to list skills
    abilities_text()        what the body can do, by kind of occupation (≤ 3000 chars): skills (macros.py), handles
                            (handles.py, for the role), orders (brains.ORDERS_INDEX, read from the file), soul verbs

A topic file starts with a header between `---` lines:
    тема: the name to type (one word or hyphenated, never a skill's, handle's or order's name — tests check it)
    кратко: the index line
    синонимы: comma-separated other names (they may be skills' names: help shows the skill, then «см. также»)
    порядок: the index order
    код: the code the topic describes, comma-separated, paths from claudebot/ (`src/Fishing.cs`, `fishwork.py`), a
         function, method or class after a colon (`src/Fishing.cs:OnFish`) — a change elsewhere in the file is not one
    проверено: when and what an engineer checked against the code (`проверено` below writes it)
The body is reference — how a thing is done — not rules of behaviour (those live in the soul's prompt).

A topic may go stale when the code it describes changes. stale() lists the topics whose
`код:` changed in git since the topic itself last changed — the topic's last commit against HEAD, a named symbol's text
compared, not the whole file. It stays listed in overseer.py brief until the topic is edited: fixed, or `проверено`
written, and committed (a topic with uncommitted edits is being checked and is not listed). docs/game-facts.md the same
by section or list item: `<!-- код: …; проверено: ГГГГ-ММ-ДД -->` under its heading or at the item's end, compared
from that date's last commit up to the document's last commit (no date: the document's last commit).

    python claudebot/manual.py                 the index
    python claudebot/manual.py <тема>          a topic
    python claudebot/manual.py abilities [роль]
    python claudebot/manual.py устарело        the topics and sections whose code changed since
    python claudebot/manual.py проверено <тема> 'что сверено'
"""
import ast
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "manual")
INDEX_HEAD = "Справочник (python bot.py help <тема>):"
TOPIC_WORDS = ("тема", "справка", "справочник", "manual")     # `help тема дело`: the manual's topic, not the handle's help

_cache = {"key": None, "topics": []}


def norm(s):
    """Lower case, ё as е, punctuation and hyphens as spaces: «Угольная-яма» and «угольная яма» are one key."""
    s = str(s or "").lower().replace("ё", "е")
    s = re.sub(r"[`'\"«»()\[\].,:;!?/]", " ", s)
    return re.sub(r"[-_\s]+", " ", s).strip()


def _parse(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    head, body = {}, text
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                head[k.strip()] = v.strip()
    stem = os.path.splitext(os.path.basename(path))[0]
    name = head.get("тема") or stem
    try:
        order = float(head.get("порядок", "999"))
    except ValueError:
        order = 999.0
    aliases = tuple(a.strip() for a in head.get("синонимы", "").split(",") if a.strip())
    return dict(name=name, summary=head.get("кратко", ""), aliases=aliases, order=order, file=stem, body=body.strip())


def _load():
    """The topics, read again when a file changes (the agent's `help` runs in a fresh process; the service lives long)."""
    try:
        files = sorted(f for f in os.listdir(FOLDER) if f.endswith(".md"))
    except OSError:
        files = []
    key = tuple((f, os.path.getmtime(os.path.join(FOLDER, f))) for f in files)
    if key != _cache["key"]:
        topics = []
        for f in files:
            try:
                topics.append(_parse(os.path.join(FOLDER, f)))
            except (OSError, UnicodeDecodeError):
                continue
        topics.sort(key=lambda t: (t["order"], t["name"]))
        _cache.update(key=key, topics=topics)
    return _cache["topics"]


def topics():
    return [(t["name"], t["summary"], t["aliases"]) for t in _load()]


def _keys(t):
    return [norm(t["name"]), norm(t["file"])] + [norm(a) for a in t["aliases"]]


def _alike(a, b):
    """Two words of one root: «рыбалку» ~ «рыбалка», «шахты» ~ «шахта», «деревья» ~ «дерево»."""
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= max(4, max(len(a), len(b)) - 3)


def find(name):
    """The topics whose name or alias is exactly this (after norm): for «см. также» under a skill's help."""
    q = norm(name)
    return [t["name"] for t in _load() if q and q in _keys(t)]


def _best(name):
    q = norm(name)
    if not q:
        return None
    ts = _load()
    for t in ts:                                    # 1. the name, the file or an alias
        if q in _keys(t):
            return t
    words = q.split()
    for t in ts:                                    # 2. the same words with other endings
        for k in _keys(t):
            kw = k.split()
            if len(kw) == len(words) and all(_alike(a, b) for a, b in zip(words, kw)):
                return t
    best, size = None, 0                            # 3. a phrase that holds a name or alias (the longest wins)
    for t in ts:
        for k in _keys(t):
            if len(k) >= 4 and re.search(r"(?<!\w)%s(?!\w)" % re.escape(k), q) and len(k) > size:
                best, size = t, len(k)
    return best


def lines_about(text):
    """[(topic name, the topic's line that speaks of it)] for the words of a phrase («смолу руками»): topics whose alias is a word
    of the phrase (one word of four letters or more, in any case ending) and the first line of their text that holds that
    word. For a «не умею X» said by a resident whose body can (20.11 «Проба» e262: «смолу руками я не умею» — `forage
    what=resin` stood in the chop topic)."""
    words = [w for w in norm(text).split() if len(w) >= 4]
    out = []
    for t in _load():
        keys = [k for k in _keys(t) if len(k) >= 4 and " " not in k]
        hit = next((w for w in words if any(_alike(w, k) for k in keys)), None)
        if not hit:
            continue
        stem = hit[:max(4, len(hit) - 2)]
        line = next((ln.strip() for ln in t["body"].splitlines() if stem in norm(ln)), "")
        out.append((t["name"], line))
    return out


def get(name):
    """A topic's text («# …» and its lines), or None."""
    t = _best(name)
    if not t:
        return None
    return t["body"] + ("\n\n(тема «%s»; все темы — python bot.py help)" % t["name"])


def index_text():
    lines = [INDEX_HEAD]
    for t in _load():
        lines.append("%s — %s" % (t["name"], t["summary"]) if t["summary"] else t["name"])
    return "\n".join(lines)


def help_text():
    return index_text() + ("\nУмения и приказы: python bot.py skills — все умения, python bot.py ниточки — свои ниточки, "
                           "python bot.py help <имя> — одно умение или приказ.")


def missing(name):
    return ("нет такого умения, приказа или темы: %s (умения — python bot.py skills, темы — python bot.py help)"
            % str(name).strip())


# ---- going stale: a topic against the code it describes ----

ROOT = os.path.dirname(HERE)
FACTS = os.path.join("docs", "game-facts.md")
_stale_cache = {"key": None, "rows": []}


def links_of(value):
    """«src/Fishing.cs:OnFish, fishwork.py» -> [("claudebot/src/Fishing.cs", "OnFish"), ("claudebot/fishwork.py", None)]:
    paths from the repository's root (given from claudebot/, or from the root when they start with a folder of it)."""
    out = []
    for part in re.split(r"[,;]\s*", str(value or "")):
        part = part.strip().strip("`")
        if not part:
            continue
        path, _, sym = part.partition(":")
        path = path.strip().replace("\\", "/")
        if not path.startswith(("claudebot/", "docs/", "benchmark/")):
            path = "claudebot/" + path
        out.append((path, sym.strip() or None))
    return out


def symbol_text(source, path, sym):
    """The text of a function, method or class named sym in a file's source, None when there is none. Python by its
    syntax tree (the first of that name at any depth); C# from the line that declares it to its closing brace."""
    if source is None:
        return None
    if path.endswith(".py"):
        try:
            tree = ast.parse(source)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == sym:
                    return ast.get_source_segment(source, node)
            return None
    rx = re.compile(r"^[ \t]*(?:\[[^\]\n]*\][ \t]*)*(?:(?:public|private|protected|internal|static|override|virtual|"
                    r"async|sealed|partial|readonly|unsafe|new|abstract)\s+)*(?:class\s+|struct\s+|enum\s+)?"
                    r"(?:[\w<>\[\],.?]+\s+)?%s\s*(?:\(|<|\{|:|$)" % re.escape(sym), re.M)
    m = rx.search(source)
    if not m:
        return None
    i = source.find("{", m.end() - 1)
    semi = source.find(";", m.end() - 1)
    if i < 0 or (0 <= semi < i and "=>" in source[m.start():semi]):
        return source[m.start():semi + 1] if semi >= 0 else source[m.start():]
    depth = 0
    for j in range(i, len(source)):
        if source[j] == "{":
            depth += 1
        elif source[j] == "}":
            depth -= 1
            if depth == 0:
                return source[m.start():j + 1]
    return source[m.start():]


def _git(root, *args):
    try:
        p = subprocess.run(["git", "-C", root] + list(args), capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


def doc_sections(text):
    """A document's sections that name code: [(name, [(path, sym)], «проверено» date or "")]. The mark on a line of its
    own belongs to the heading above; at the end of a list item — to that item, named by its bold words (game-facts.md
    is one list)."""
    out, head = [], ""
    for line in str(text or "").splitlines():
        h = re.match(r"^#{1,4}\s+(.*)", line)
        if h:
            head = h.group(1).strip()
            continue
        m = re.search(r"<!--\s*код:\s*(.*?)-->", line)
        if m:
            body = m.group(1)
            date = re.search(r"проверено:\s*(\d{4}-\d{2}-\d{2})", body)
            body = re.split(r";\s*проверено:", body)[0]
            name = head
            item = re.match(r"^\s*[-*]\s+(.*)", line[:m.start()])
            if item:
                bold = re.search(r"\*\*(.+?)\*\*", item.group(1))
                name = (bold.group(1) if bold else item.group(1)).strip().rstrip(".:")[:80]
            out.append((name, links_of(body), date.group(1) if date else ""))
    return out


def _units(root):
    """What may go stale: [(kind, name, file from the root, [(path, sym)], date or "")] — manual topics, then the
    sections of game-facts.md."""
    out = []
    folder = os.path.join(root, "claudebot", "manual")
    try:
        files = sorted(f for f in os.listdir(folder) if f.endswith(".md"))
    except OSError:
        files = []
    for f in files:
        try:
            t = _parse(os.path.join(folder, f))
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                m = re.match(r"\A---\s*\n(.*?)\n---\s*\n", fh.read(), re.S)
        except (OSError, UnicodeDecodeError):
            continue
        code = re.search(r"^код:\s*(.*)$", m.group(1), re.M) if m else None
        if code and links_of(code.group(1)):
            out.append(("тема", t["name"], "claudebot/manual/" + f, links_of(code.group(1)), ""))
    try:
        with open(os.path.join(root, FACTS), encoding="utf-8") as fh:
            for head, links, date in doc_sections(fh.read()):
                if links:
                    out.append(("раздел", head, FACTS.replace("\\", "/"), links, date))
    except OSError:
        pass
    return out


def stale(root=None):
    """The topics and sections whose code changed in git since they were last edited (checked):
    [{kind, name, file, since (short hash), changes: [(path, sym, what, [«hash subject», …])]}]. [] without git."""
    root = root or ROOT
    head = (_git(root, "rev-parse", "HEAD") or "").strip()
    if not head:
        return []
    units = _units(root)
    dirty = set((_git(root, "status", "--porcelain", "--", "claudebot/manual", FACTS) or "").replace("\\", "/")
                .split("\n"))
    dirty = {ln[3:].strip().strip('"') for ln in dirty if len(ln) > 3}
    key = (root, head, tuple(sorted(dirty)), tuple((u[2], tuple(u[3]), u[4]) for u in units))
    if _stale_cache["key"] == key:
        return _stale_cache["rows"]
    last = {}                                       # a file's last commit, newest first in the log
    log = _git(root, "log", "--format=@%H", "--name-only", "--", "claudebot/manual", FACTS) or ""
    cur = None
    for line in log.splitlines():
        if line.startswith("@"):
            cur = line[1:]
        elif line.strip() and cur:
            last.setdefault(line.strip(), cur)
    rows = []
    shown = {}
    for kind, name, file, links, date in units:
        if file in dirty:
            continue
        ref = last.get(file)
        if date and ref:                    # (from the commit that wrote the date: code of the same day after it counts)
            ref = (_git(root, "rev-list", "-1", "--before=%s 23:59:59" % date, ref) or "").strip()
        if not ref or ref == head:
            continue
        paths = sorted({p for p, _ in links})
        diff = set((_git(root, "diff", "--name-only", ref, head, "--", *paths) or "").split())
        changes = []
        for path, sym in links:
            if path not in diff:
                continue
            what = "файл изменился"
            if sym:
                k = (ref, head, path)
                if k not in shown:
                    shown[k] = (_git(root, "show", "%s:%s" % (ref, path)), _git(root, "show", "%s:%s" % (head, path)))
                old, new = (symbol_text(src, path, sym) for src in shown[k])
                if old == new and new is not None:
                    continue
                what = "пропало" if new is None else "появилось" if old is None else "изменилось"
            subj = (_git(root, "log", "--format=%h %s", "-3", "%s..%s" % (ref, head), "--", path) or "").splitlines()
            changes.append((path, sym, what, [s[:100] for s in subj]))
        if changes:
            rows.append({"kind": kind, "name": name, "file": file, "since": ref[:8], "changes": changes})
    _stale_cache.update(key=key, rows=rows)
    return rows


def stale_lines(rows=None, root=None):
    """The list for a person: a line per topic, a line per changed piece of code under it."""
    rows = stale(root) if rows is None else rows
    out = []
    for r in rows:
        out.append("- %s «%s» (`%s`, с %s):" % (r["kind"], r["name"], r["file"], r["since"]))
        for path, sym, what, subj in r["changes"]:
            out.append("  - `%s%s` — %s%s" % (path, ":" + sym if sym else "", what,
                                               (": " + "; ".join(subj)) if subj else ""))
    return out


def checked(name, note="", when=None):
    """Writes «проверено: ДД.ММ.ГГГГ — note» into a topic's header (replacing an old one). The topic's file, or None.
    It clears the topic from stale() once committed."""
    t = _best(name)
    if not t:
        return None
    p = os.path.join(FOLDER, t["file"] + ".md")
    with open(p, encoding="utf-8", newline="") as f:
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    line = "проверено: %s%s" % (time.strftime("%d.%m.%Y", time.localtime(when)),
                               (" — " + " ".join(str(note).split())) if str(note).strip() else "")
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return None
    head = [ln for ln in m.group(1).splitlines() if not ln.startswith("проверено:")]
    head.append(line)
    text = "---" + nl + nl.join(h.rstrip("\r") for h in head) + nl + "---" + nl + text[m.end():]
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


# ---- what the body can do ----

# (group, [(label, names)]) — a name is a skill (macros.py), a handle (handles.py), an order (ORDERS_INDEX / ORDERS.md),
# a command of ctl.py or a soul verb; one that does not exist (or is not for the role) is left out, a skill or handle
# not named here goes to its group's «ещё».
GROUPS = [
    ("еда", [
        ("поесть, еда со склада", ("eat", "getfood", "keepfood")),
        ("дикое, смола, мёд", ("forage", "roots", "honey")),
        ("ягодные кусты, сады", ("кусты", "ягоды", "сад")),
        ("рыбалка", ("fishspot", "fish", "worms")),
        ("охота, ловушки", ("hunt", "shoot", "attack", "retrieve", "trap", "traps", "release", "animals")),
        ("жарить, варить", ("cook", "roast", "campfire", "stew", "meal", "supper")),
        ("хлеб, пироги", ("bread", "piebake", "pie", "grind", "water", "dough", "bake", "slice")),
    ]),
    ("дрова и лес", [
        ("рубить", ("woodcut", "chop", "лесотчет")),
        ("дрова, палки, посадки", ("firewood", "sticks", "strip", "replant", "sapling")),
        ("лесной запас, смола", ("timber", "resin")),
        ("угольная яма", ("яма", "камера", "coalpit", "charcoal")),
    ]),
    ("глина и гончарное", [
        ("глина, торф", ("digclay", "digpeat")),
        ("лепка, обжиг", ("form", "kiln")),
        ("заказы гончару", ("routine make", "pottery", "vessels")),
    ]),
    ("руда и металл", [
        ("руда на земле и в стене", ("copperscout", "ores", "finds", "oredig", "vein", "жила", "mine", "pan")),
        ("разведка, шахта", ("шахтёр", "щуп", "prospect", "mineview", "minesample", "spiral", "drift")),
        ("плавка, ковка", ("дробить", "smelt", "hearth", "smith", "quench", "ковать", "forge")),
        ("наковальня", ("relocate", "weldanvil")),
        ("железо", ("bloom", "bloomery", "autohammer", "helve")),
    ]),
    ("стройка и дом", [
        ("построить", ("construct", "village project", "стиль", "workplan", "site", "недострой")),
        ("камень и земля", ("stones", "flint", "knap", "rockblock", "cobble", "pathblocks", "digup", "dig")),
        ("дороги", ("дорога", "roadto", "road", "paths", "signpost", "sign")),
        ("мелочи", ("bench", "floor", "notice", "label", "build", "beam", "chisel")),
        ("свой дом", ("home", "plot", "кровать", "поставить")),
    ]),
    ("хозяйство и огород", [
        ("грядки", ("farm", "fertilize", "till", "sow", "plant", "harvest", "garden", "flowerpot", "cropplan")),
        ("сено, корм, молоко", ("hay", "reeds", "mow", "feedall", "feed", "milk", "hayplan", "feedplan", "milkplan",
                                "farmyard")),
        ("скотина, калитки", ("lead",)),
        ("склады", ("storeall", "restock", "putaway", "store", "compact", "склады", "запасы", "whereis", "впрок", "supplies",
                    "хранилище", "придержать")),
        ("погреб, перенос", ("cellar", "cellarput", "cellarclear", "cellarmove", "movestore", "sweep", "штабель")),
        ("в руках", ("pickup", "fetch", "take", "give", "drop", "wear", "unwear", "hang", "stash", "rinse", "heal")),
        ("обстановка", ("обстановка", "onwall", "tools-away")),
        ("ремесло", ("tool", "craft", "рецепт", "дело", "barrel", "groundwork", "gear")),
        ("рабочие места, зоны", ("рабместо", "кцели", "работа-снять", "зона")),
    ]),
    ("путь и поиск", [
        ("смотреть", ("где", "find", "деревья", "building", "around", "nearest", "scout", "inspect", "look", "status",
                      "bag")),
        ("карта, проверка пути", ("map", "pathcheck", "scan", "stock")),
        ("идти", ("go", "goto", "travel", "gohome", "come", "follow", "places", "верхом", "олени", "олень")),
        ("стоять, ждать", ("stop", "wait", "ждать")),
        ("места, маршруты", ("место", "маршрут")),
        ("застрял", ("unstuck", "climb", "steps", "close")),
        ("поручения в дорогу", ("поручение", "tunnel", "courier", "trip")),
    ]),
    ("люди, сделки, торговля", [
        ("говорить", ("say", "tell", "emote", "greet", "thank")),
        ("сделки, отношение", ("offer", "rep")),
        ("своё и чужое, мнение", ("моё", "чьё", "отдать", "мнение")),
        ("рынок, прайс", ("market", "forsale", "unsell", "buy", "прайс", "продать")),
        ("торговцы игры", ("traders", "barter")),
        ("метки на карте игрока", ("метка", "метки")),
        ("деревня", ("деревня", "люди", "кто", "сход", "board", "plan", "people", "village", "need", "role")),
        ("помощь", ("смотритель",)),
    ]),
    ("память и «я»", [
        ("помнить", ("запомнить", "вспомнить", "забыть", "память")),
        ("кто я, что вокруг", ("я", "сцена")),
        ("занятие", ("занятие",)),
        ("дела, цели, дневник", ("todo", "note", "diary", "doing", "план", "проверь", "хочу")),
    ]),
]
# One way in for one aim (23.10 census, docs/skills/census-python.md §16: food from the stores ×4, cooking ×4, honey ×3,
# copper ×3, the stores ×4, looking ×8, walking ×5): the word to use and the other words that lead to the same — shown in
# the list as «X (то же: …)» and said by `help <other word>`. The words themselves keep working.
SYNONYMS = {
    "getfood": ("restock еды", "занятие готовка"),
    "cook": ("занятие ужин",),      # (not `supper`: that chooses the common supper's dish — 10.11 осмотр команд №8)
    "honey": ("занятие мёд", "занятие пасека"),
    "copperscout": ("ores", "finds", "oredig", "занятие руда"),
    "storeall": ("putaway", "склады разобрать", "занятие склад"),
    "где": ("find", "nearest", "whereis", "деревья", "кусты где", "склады <что>"),
    "go": ("goto", "travel", "gohome", "кцели"),
    "construct": ("занятие дом", "village project add", "house"),
    "ягоды": ("занятие ягоды", "forage what=berry", "bush"),
    "roots": ("занятие корни",),
    # 10.11 осмотр команд №26, №31, №32: one code under two words — `камера` is `яма` with the zone, `tools-away` the
    # wall's lean of `onwall`, `note` the diary's line
    "яма": ("камера",),
    "onwall": ("tools-away",),
    "note": ("diary add",),
}
# the words alone that are another way in (a phrase of several words — an occupation, «склады разобрать» — is not a name)
SYNONYM_OF = {old: canon for canon, olds in SYNONYMS.items() for old in olds if " " not in old}


def synonym_note(name):
    """«то же, что X» for a word that has one way in elsewhere; "" for the way in itself or a word of its own."""
    canon = SYNONYM_OF.get(str(name))
    return "(это то же, что `%s` — один вход на эту цель; слово работает и так)" % canon if canon and canon != name else ""


SOUL_VERBS = {"запомнить", "вспомнить", "забыть", "память", "я", "занятие", "моё", "чьё", "отдать", "мнение", "сцена"}     # the soul's own commands (another helper)
CTL_VERBS = {"village", "village project", "role", "doing", "home", "plot", "unplot", "need", "diary", "routine",
             "routine make", "mind", "tree", "дерево"}                          # ctl.py's own verbs
MOD_ORDERS = {"ores", "finds", "oredig", "see", "survey"}                       # orders of the mod without a line in ORDERS.md
# (shed: the body sheds its junk itself — help склады; поленница: drop and shed lay firewood there themselves, woodpile.py;
# переставить: a store on the way down to the cellar is moved by a resident near without a word, storemove.py — help склады;
# цель: only for a goal the elder set — its «Сейчас» line and the answer to a stop name it, occupation.py №18)
NOT_ABILITIES = {"skills", "help", "ниточки", "shed", "поленница", "переставить", "цель",
                 "crockstore", "crockget", "lookinto",      # (крынки в погреб и со склада — дела зимы villagefood, 03.11)
                 "fireclear"}                   # (снять готовое с брошенного костра — узел firefood.py, 16.11; житель сам делает `fireout`)
SKILL_GROUP = {"осмотр": "путь и поиск", "ходьба": "путь и поиск", "разговор": "люди, сделки, торговля",
               "дерево": "дрова и лес", "камень и земля": "стройка и дом", "инструменты": "хозяйство и огород",
               "еда": "еда", "ферма": "хозяйство и огород", "склад": "хозяйство и огород", "стройка": "стройка и дом",
               "деревня": "люди, сделки, торговля", "торговля": "люди, сделки, торговля"}
HANDLE_GROUP = {"handles_trade": "люди, сделки, торговля", "handles_farm": "хозяйство и огород",
                "handles_garden": "хозяйство и огород", "handles_build": "стройка и дом",
                "handles_craft": "руда и металл", "handles_forest": "дрова и лес", "handles_gear": "хозяйство и огород",
                "handles_stock": "хозяйство и огород", "handles_errands": "путь и поиск",
                "handles_style": "стройка и дом", "handles_mine": "руда и металл", "handles_home": "стройка и дом",
                "handles_facilities": "хозяйство и огород", "handles_workplaces": "хозяйство и огород",
                "handles_roads": "стройка и дом", "handles_workplans": "хозяйство и огород",
                "handles_zones": "хозяйство и огород", "handles_kiln": "хозяйство и огород", "handles_orchard": "еда", "handles_bushes": "еда",
                "handles_social": "люди, сделки, торговля",
                # (23.10 census: these areas fell into «хозяйство и огород → ещё»)
                "handles_village": "люди, сделки, торговля", "handles_presence": "люди, сделки, торговля", "handles_soul": "память и «я»",
                "handles_mounts": "путь и поиск", "handles_vein": "руда и металл", "handles_shchup": "руда и металл",
                "handles_deeds": "память и «я»",
                "handles_mapmarks": "люди, сделки, торговля", "handles_occupation": "память и «я»"}
COMMON = ("all", "village", "base")      # handles for anyone (handles.py `who`)


def orders_index():
    """brains.ORDERS_INDEX read from the file (brains.py is not imported: it is the service's, heavy, and the lead's)."""
    # brains.py runs its parts (brains_parts/*.py) in its own namespace: the constant may live in any of them (28.11)
    paths = [os.path.join(HERE, "brains.py")]
    try:
        paths += [os.path.join(HERE, "brains_parts", f) for f in sorted(os.listdir(os.path.join(HERE, "brains_parts")))
                  if f.endswith(".py")]
    except OSError:
        pass
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "ORDERS_INDEX" for t in node.targets):
                try:
                    return ast.literal_eval(node.value)
                except ValueError:
                    return ""
    return ""


def order_names():
    names = set(MOD_ORDERS)
    names.update(re.findall(r"(?<![\w=-])([a-z][a-z-]*)", orders_index()))
    try:
        with open(os.path.join(HERE, "ORDERS.md"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^- (?:\[[МР/]+\] )?`([^ `]+)", line)
                if m:
                    names.add(m.group(1))
    except OSError:
        pass
    return names


def abilities_text(_=None, snapshot=None, own=None):
    """What the body can do, by kind of occupation, a short line per ability — every handle (no roles since 28.11: the
    first argument, once a role, is not read). snapshot (state.json): leaves out what the server has
    not confirmed (the ironworks). own: the names of the bot's own handles (handles.mine) — then only those of the
    handles are listed (10.11 осмотр команд №7: a soul and a pilot's resident were shown every handle, and some then
    answered «не для тебя»)."""
    skills, handle_who, handle_area = {}, {}, {}
    try:
        import macros
        skills = {s[0]: s[3] for s in macros.SKILLS}
    except Exception:  # noqa: BLE001 — the list is still worth having without one source
        pass
    try:
        import handles
        handles.load()
        for h in handles.HANDLES.values():
            handle_who[h["name"]] = h["who"]
            handle_area[h["name"]] = h["area"]
    except Exception:  # noqa: BLE001
        pass
    orders = order_names()
    supported = None
    if snapshot is not None:
        try:
            import capabilities
            supported = lambda n: capabilities.supported(n, snapshot)  # noqa: E731
        except Exception:  # noqa: BLE001
            supported = None

    def have(n):
        if supported and not supported(n):
            return False
        if own is not None and n in handle_who:
            return n in own
        if n in SOUL_VERBS:                 # (soul-only handles: this list is the soul's own, SOUL.md)
            return True
        if n in handle_who:
            return True
        return n in skills or n in SOUL_VERBS or n in CTL_VERBS or n in orders

    named = set()
    out = ["Что умеет тело (подробно — python bot.py help <имя>; как делается — help <тема>):"]
    rest = {}
    for n, cat in skills.items():
        rest.setdefault(SKILL_GROUP.get(cat, "путь и поиск"), []).append(n)
    for n, area in handle_area.items():
        rest.setdefault(HANDLE_GROUP.get(area, "хозяйство и огород"), []).append(n)
    for group, rows in GROUPS:
        for _, names in rows:
            named.update(names)
    for group, rows in GROUPS:
        lines = []
        for label, names in rows:
            ok = [n for n in names if have(n)]
            # one way in for an aim: its other words in brackets after it, not beside it as equals (SYNONYMS; they work)
            shown = []
            for n in ok:
                if SYNONYM_OF.get(n) and have(SYNONYM_OF[n]):
                    continue
                olds = [w for w in SYNONYMS.get(n, ()) if " " not in w and have(w)]
                shown.append(n + (" (=" + ", ".join(olds) + ")" if olds else ""))
            if shown:
                lines.append("- %s: %s" % (label, ", ".join(shown)))
        more = [n for n in rest.get(group, []) if n not in named and n not in NOT_ABILITIES and have(n)
                and not (SYNONYM_OF.get(n) and have(SYNONYM_OF[n]))]
        if more:
            lines.append("- ещё: " + ", ".join(sorted(set(more))))
        if lines:
            out.append("[%s]" % group)
            out.extend(lines)
    return "\n".join(out)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.path.insert(0, HERE)
    args = sys.argv[1:]
    if not args:
        print(help_text())
    elif args[0] == "abilities":
        print(abilities_text(args[1] if len(args) > 1 else None))
    elif args[0] in ("устарело", "stale"):
        print("\n".join(stale_lines()) or "Справка свежая: код, который описывают темы, с их правки не менялся.")
    elif args[0] in ("проверено", "checked") and len(args) > 1:
        p = checked(args[1], " ".join(args[2:]))
        print(("записано в %s — закоммить, тогда тема уйдёт из «устарело»" % p) if p else missing(args[1]))
    else:
        print(get(" ".join(args)) or missing(" ".join(args)))
