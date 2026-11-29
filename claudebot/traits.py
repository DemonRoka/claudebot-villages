"""A resident's character: traits, its past and what its hands are made for (docs/soul.md «3а. Куда растём»).

Traits can be positive or negative, such as diligence or laziness, and give each resident a distinct personality.

A trait is a part of the resident's «Я», told to its soul in words (soul_text): it lives by it itself. No code here or
anywhere picks an action by a trait. What is truly bodily goes through the body's existing mechanisms only: the mind's
need rates (mind_defs.json «traits», read by mind.py) and the hunger pace of bots.json (body(), on creation).

The catalog is traits.json (next to this file): traits (id, name/nameF, group, tone light|mixed|dark, rarity, an optional
spectrum [id, −2…+2] for traits such as diligence or composure, «me» — how it is in me, first person; «others» — what the
neighbours notice; conflicts, symmetric; hidden — the neighbours do not see it at once; body), aptitudes, childhoods and
adulthoods. [male|female] in a text is the form for the resident's sex.

A resident's own: claudebots/N/traits.json
    {"name", "female", "age", "traits": [ids], "spectrums": {id: −2…2}, "backstory": {"childhood": {i, title, text, apt}
     | null, "adulthood": {…} | null}, "aptitudes": {"good": [ids], "bad": [ids]}, "src": "roll|seed|admin", "t"}

    load(data, id) / save(data, id, rec) / ids(data, id)
    soul_text(data, id) -> «Во мне: …» (≤600, first person) — for the soul's «Я» and its awakening
    noticed_by_others(data, id) -> how the neighbours see it (≤200)
    roll(rng, female, n=None, keep=None, dark=None) -> 2–4 trait ids of a new resident
    roll_aptitudes(rng, seeds) -> {"good", "bad"}
    seed_existing(data, write=False) — the residents of bots.json get a traits.json from their persona (dry by default)

    python claudebot/traits.py seed [--data DIR] [--only 3,4] [--write]     what it would write (writes with --write)
    python claudebot/traits.py show N [--data DIR]                          a resident's soul text and what others see
    python claudebot/traits.py roll [--female]                              a random character
"""
import json
import jsonio
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CATALOG = os.path.join(HERE, "traits.json")
FILE = "traits.json"
SOUL_MAX = 600
OTHERS_MAX = 200
COUNTS = (2, 3, 3, 4)                       # how many traits a new resident gets
DARK = ((0, 0.3), (1, 0.5), (2, 0.2))       # how many of them dark: a fair chance of one or two (20.10)
GOOD_MAX = 3

_CAT = {"mt": None, "doc": None}
_REC = {}                                   # path -> (mtime, record)


# ---- the catalog ----

def catalog():
    """traits.json, reread when it changes (looked at no more than every 2 s: a roll asks thousands of times); with
    byId / aptById indexes."""
    now = time.monotonic()
    if _CAT["doc"] is not None and now - _CAT.get("checked", -1e9) < 2:
        return _CAT["doc"]
    mt = os.path.getmtime(CATALOG)
    if _CAT["mt"] != mt:
        with open(CATALOG, encoding="utf-8") as f:
            doc = json.load(f)
        doc["byId"] = {t["id"]: t for t in doc["traits"]}
        doc["aptById"] = {a["id"]: a for a in doc["aptitudes"]}
        _CAT.update(mt=mt, doc=doc)
    _CAT["checked"] = now
    return _CAT["doc"]


def all_ids():
    return [t["id"] for t in catalog()["traits"]]


def canon(tid):
    """The catalog's id of a trait, an old id (mind_defs.json before 20.10: «заботливая») or a word form; None if unknown."""
    t = " ".join(str(tid or "").split()).lower()
    c = catalog()
    if t in c["byId"]:
        return t
    a = c["aliases"].get(t)
    if a in c["byId"]:
        return a
    for x in c["traits"]:                   # a female form: «лентяйка», «гордая мастерица»
        if x.get("nameF") == t:
            return x["id"]
    return None


def get(tid):
    cid = canon(tid)
    return catalog()["byId"].get(cid) if cid else None


def sexed(text, female):
    """[male|female] → the form for the resident's sex."""
    return re.sub(r"\[([^|\]]*)\|([^\]]*)\]", lambda m: m.group(2 if female else 1), str(text or ""))


def word(tid, female=False):
    t = get(tid)
    if not t:
        return str(tid)
    return (t.get("nameF") if female else None) or t["name"]


def conflicts(a, b):
    """True if two traits exclude each other (listed so, or the same spectrum)."""
    ta, tb = get(a), get(b)
    if not ta or not tb:
        return False
    if ta["id"] == tb["id"]:
        return True
    if tb["id"] in ta.get("conflicts", ()):
        return True
    sa, sb = ta.get("spectrum"), tb.get("spectrum")
    return bool(sa and sb and sa[0] == sb[0])


def fits(tid, chosen):
    return get(tid) is not None and not any(conflicts(tid, c) for c in chosen)


def spectrums_of(ids_):
    """Every spectrum of the catalog with the resident's place on it (0 — as most people)."""
    out = {k: 0 for k in catalog()["spectrums"]}
    for t in ids_ or ():
        s = (get(t) or {}).get("spectrum")
        if s:
            out[s[0]] = s[1]
    return out


def body(ids_):
    """The bodily factors of the traits multiplied (only hunger now: bots.json «hunger», the mod's hungerrate)."""
    out = {}
    for t in ids_ or ():
        for k, v in ((get(t) or {}).get("body") or {}).items():
            out[k] = round(out.get(k, 1.0) * float(v), 3)
    return out


def apt_dat(aid):
    a = catalog()["aptById"].get(aid)
    return a["dat"] if a else str(aid)


def story(kind, i, female):
    """A childhood or adulthood of the catalog in the resident's sex; i — its place (the panel's lock keeps it by i)."""
    items = catalog()[kind]
    item = items[i % len(items)]
    return dict(item, i=i % len(items), title=sexed(item["title"], female), text=sexed(item["text"], female),
                apt=list(item.get("apt") or []))


# ---- rolling a new one ----

def _weighted(rng, items):
    w = catalog()["rarity"]
    total = sum(w.get(x.get("rarity"), 1.0) for x in items)
    r = rng.random() * total
    for x in items:
        r -= w.get(x.get("rarity"), 1.0)
        if r <= 0:
            return x
    return items[-1]


def roll(rng, female=False, n=None, keep=None, dark=None):
    """2–4 traits of a new resident: kept ones stay; a fair chance of one or two dark ones (never all of them dark);
    conflicts and one place on each spectrum respected; rarer traits come less often. female: the same catalog for
    both (it is in the signature for the words that follow)."""
    out = []
    for t in keep or ():
        c = canon(t)
        if c and c not in out:
            out.append(c)
    n = max(n or rng.choice(COUNTS), len(out))
    if dark is None:
        r, dark = rng.random(), 0
        for k, p in DARK:
            if r < p:
                dark = k
                break
            r -= p
    dark = max(0, min(dark, n - 1))
    traits = [t for t in catalog()["traits"] if not t.get("serverOnly")]    # («к чужим» — by the server's switch: with_wary)
    while len(out) < n:
        need_dark = sum(1 for t in out if get(t)["tone"] == "dark") < dark
        cands = [t for t in traits if (t["tone"] == "dark") == need_dark and fits(t["id"], out)]
        if not cands:
            cands = [t for t in traits if fits(t["id"], out)]
        if not cands:
            break
        out.append(_weighted(rng, cands)["id"])
    return out


def roll_aptitudes(rng, seeds=(), keep=None):
    """What its hands are made for: the skills of its past (up to 3), now and then one more of its own; and 1–2 it is no
    good at. Knowledge for the soul — no body numbers (20.10)."""
    if isinstance(keep, dict) and keep.get("good") is not None:
        return {"good": list(keep.get("good") or []), "bad": list(keep.get("bad") or [])}
    allx = [a["id"] for a in catalog()["aptitudes"]]
    good = []
    for a in seeds or ():
        if a in allx and a not in good:
            good.append(a)
    good = good[:GOOD_MAX]
    rest = [a for a in allx if a not in good]
    if len(good) < GOOD_MAX and (not good or rng.random() < 0.35):
        good.append(rest.pop(rng.randrange(len(rest))))
    bad = rng.sample(rest, rng.choice((1, 1, 2)))
    return {"good": good, "bad": bad}


def record(traits, female, name=None, age=None, childhood=None, adulthood=None, aptitudes=None, src="roll"):
    ids_ = [c for c in (canon(t) for t in traits or ()) if c]
    return {"name": name, "female": bool(female), "age": age, "traits": ids_, "spectrums": spectrums_of(ids_),
            "backstory": {"childhood": childhood or None, "adulthood": adulthood or None},
            "aptitudes": {"good": list((aptitudes or {}).get("good") or []), "bad": list((aptitudes or {}).get("bad") or [])},
            "src": src, "t": round(time.time(), 1)}


def from_roll(r, name=None, female=None):
    """The record of a resident made in the panel's «new bot» window (persona_gen.roll's fields)."""
    r = r or {}
    f = bool(r.get("female") if female is None else female)
    return record(r.get("traits"), f, name=name or r.get("name"), age=r.get("age"), childhood=r.get("childhood"),
                  adulthood=r.get("adulthood"), aptitudes=r.get("aptitudes"), src="roll")


# ---- the resident's file ----

def path(data, bid):
    return os.path.join(str(data), "claudebots", str(bid), FILE)


def load(data, bid):
    """claudebots/N/traits.json or None (cached by its mtime: mind.py asks at every look)."""
    p = path(data, bid)
    try:
        mt = os.path.getmtime(p)
    except OSError:
        _REC.pop(p, None)
        return None
    got = _REC.get(p)
    if got and got[0] == mt:
        return got[1]
    rec = jsonio.read(p)
    if rec is None:
        return None
    rec = rec if isinstance(rec, dict) else None
    _REC[p] = (mt, rec)
    return rec


def save(data, bid, rec):
    p = path(data, bid)
    rec = dict(rec)
    rec["traits"] = [c for c in (canon(t) for t in rec.get("traits") or ()) if c]
    rec["spectrums"] = spectrums_of(rec["traits"])
    jsonio.write(p, rec, indent=1)
    _REC.pop(p, None)
    return rec


def ids(data, bid):
    """Its traits (catalog ids) when it has a traits.json, else None."""
    rec = load(data, bid)
    if rec is None:
        return None
    return [c for c in (canon(t) for t in rec.get("traits") or ()) if c]


def edit(data, bid, add=(), rm=()):
    """The admin's «trait add|rm» (ctl.py mind trait …) on a resident that has a traits.json: added, removed; returns the
    list or None when it has none."""
    rec = load(data, bid)
    if rec is None:
        return None
    tr = [c for c in (canon(t) for t in rec.get("traits") or ()) if c]
    gone = {canon(t) for t in rm or ()}
    tr = [t for t in tr if t not in gone]
    for t in add or ():
        c = canon(t)
        if c and c not in tr:
            tr = [x for x in tr if not conflicts(x, c)] + [c]
    if tr == list(rec.get("traits") or []):
        return tr                   # nothing new (the panel's create repeats the rolled ones to the mind)
    rec = dict(rec, traits=tr, src="admin", t=round(time.time(), 1))
    return save(data, bid, rec)["traits"]


def _entry(data, bid):
    doc = jsonio.read(os.path.join(str(data), "claudebots", "bots.json"))
    if doc is None:
        return {}
    for e in (doc.get("bots") if isinstance(doc, dict) else doc) or []:
        if str(e.get("id")) == str(bid):
            return e
    return {}


def _sex_name(data, bid, rec):
    female, name = rec.get("female"), rec.get("name")
    if female is None or not name:
        e = _entry(data, bid)
        female = e.get("female") if female is None else female
        name = name or e.get("name")
    return bool(female), name or str(bid)


# ---- words ----

def _cap(s):
    return s[:1].upper() + s[1:] if s else s


def _and(items):
    items = [x for x in items if x]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " и " + items[-1]


def _short(line):
    """A trait's line cut to its first clause, for a tight «Я»."""
    m = re.match(r"^(.+?)(:| — |;)", line)
    return (m.group(1) if m else line).rstrip(" ,.") + "."


def _past(bs, female, full=True):
    """Its past in a sentence or three: «В детстве я — сирота с дороги: вырос… Потом — бывший стражник: служил…». A
    hand-written persona's («now»: what it is today, its past only in words): «Я родом из…. Потом …. Теперь я — …»."""
    ch, ad = (bs or {}).get("childhood"), (bs or {}).get("adulthood")
    parts = []
    if isinstance(ch, dict) and (ch.get("title") or ch.get("text")):
        t, x = ch.get("title") or "", ch.get("text") or ""
        if t.startswith("родом"):
            parts.append("Я " + t + ((", " + x) if full and x else ""))
        elif t:
            parts.append("В детстве я — " + t + ((": " + x) if full and x else ""))
        else:
            parts.append("В детстве " + x)
    if isinstance(ad, dict) and (ad.get("title") or ad.get("text")):
        t, x = ad.get("title") or "", ad.get("text") or ""
        if ad.get("now"):
            if x and full:
                parts.append("Потом " + x)
            if t:
                parts.append("Теперь я — " + t)
        elif t:
            parts.append(("Потом — " if parts else "Прежде я — ") + t + ((": " + x) if full and x else ""))
        else:
            parts.append(("Потом " if parts else "Прежде ") + x)
    return ". ".join(sexed(p, female) for p in parts) + ("." if parts else "")


def _hands(apt):
    good, bad = list((apt or {}).get("good") or []), list((apt or {}).get("bad") or [])
    parts = []
    if good:
        parts.append("Руки лежат к " + _and([apt_dat(a) for a in good]))
    if bad:
        parts.append(("не лежат к " if good else "Руки не лежат к ") + _and([apt_dat(a) for a in bad]))
    return "; ".join(parts) + ("." if parts else "")


GRUFF = {"нелюдим", "грубиян", "злопамятный", "жадный", "молчун", "ворчун", "циник", "вспыльчивый", "жестокий"}
WARM = {"душа компании", "обаятельный", "покладистый", "щедрый", "общительный", "мягкосердечный", "простоватый", "заботливый"}


def with_wary(data, bid, tr, name=""):
    """A wary server (wary.py): its traits with one «к чужим» (недоверчивый, настороженный, радушный) when it has none —
    the same one each time for this resident (by its id and name), the gruff ones more often distrustful, the warm ones
    more often hospitable. Any other server: the traits as they are."""
    try:
        import wary
        if not wary.on(data):
            return tr
    except Exception:      # noqa: BLE001
        return tr
    if any((get(t) or {}).get("group") == "чужие" for t in tr):
        return tr
    rng = random.Random("%s:%s" % (bid, name))
    lean = sum(1 for t in tr if t in GRUFF) - sum(1 for t in tr if t in WARM)
    r = rng.random() - 0.15 * lean
    pick = "недоверчивый" if r < 0.3 else "настороженный" if r < 0.85 else "радушный"
    if not fits(pick, tr):
        pick = next((t for t in ("настороженный", "недоверчивый", "радушный") if fits(t, tr)), None)
    return tr + [pick] if pick else tr


def soul_text(data, bid, rec=None):
    """Its nature in its own voice, for the soul's «Я» and its awakening (≤600): «Во мне: лентяй, оптимист. Работа мне
    быстро надоедает… В детстве я — … Руки лежат к …». Dark traits too — it knows itself (hidden ones as well)."""
    rec = rec if rec is not None else load(data, bid)
    if not rec:
        return ""
    female, name = _sex_name(data, bid, rec)
    tr = with_wary(data, bid, [c for c in (canon(t) for t in rec.get("traits") or ()) if c], name)
    head =("Во мне: " + ", ".join(word(t, female) for t in tr) + ".") if tr else ""
    lines = [sexed(get(t)["me"], female) for t in tr]
    past_full, past_short = _past(rec.get("backstory"), female, True), _past(rec.get("backstory"), female, False)
    hands = _hands(rec.get("aptitudes"))
    for body_lines, past in ((lines, past_full), (lines, past_short), ([_short(x) for x in lines], past_full),
                             ([_short(x) for x in lines], past_short), ([_short(x) for x in lines], "")):
        text = " ".join(x for x in [head] + body_lines + [past, hands] if x)
        if len(text) <= SOUL_MAX:
            return text
    return text[:SOUL_MAX - 1].rstrip() + "…"


def noticed_by_others(data, bid, rec=None):
    """How the neighbours see it (≤200): «Вышата — с ленцой: работу тянет…; оптимист: не унывает.» Hidden traits (a
    thief's hands, a liar's tongue, envy) are not seen at once — only what it shows."""
    rec = rec if rec is not None else load(data, bid)
    if not rec:
        return ""
    female, name = _sex_name(data, bid, rec)
    tr = with_wary(data, bid, [c for c in (canon(x) for x in rec.get("traits") or ()) if c], name)
    seen = [sexed(get(t)["others"], female) for t in tr if not get(t).get("hidden")]
    if not seen:
        return ""
    out = name + " — " + seen[0]
    for s in seen[1:]:
        if len(out) + len(s) + 3 > OTHERS_MAX:
            break
        out += "; " + s
    return (out if len(out) < OTHERS_MAX else out[:OTHERS_MAX - 1]) + "."


# ---- the residents who lived before the catalog ----

BLOCK = re.compile(r"Черты:\s*([^.]+?)\.\s*(?=Говорит|Руки|$)")
GEN_PAST = re.compile(r"В детстве\s*—\s*([^:.]+?):\s*([^.]+)\.\s*Потом\s*—\s*([^:.]+?):\s*([^.]+)\.")
LOOSE_PAST = re.compile(r"В детстве\s*—\s*([^,.]+),\s*потом\s+([^.]+)\.")
BORN = re.compile(r"(?:Родом|пришедш\w*)\s+(из|с|со)\s+([^,.—:]+)(?:,\s*(где [^.—]+))?")
APT_WORDS = [
    ("стройка", r"плотник\b|избы|стен[уы]\b|строит|стройк"),
    ("лес", r"лесоруб|брёвн|дровяник|лес\b|лесу\b|деревь|дерев(о|а)\b|древесин"),
    ("горное дело", r"шахт|руд[аыу]\b|кирк|жил[аыу]\b"), ("камень", r"камен|камень|пород"),
    ("кузнечное дело", r"кузн|металл|наковальн|бронз|желез"), ("гончарное дело", r"глин|гонч|горшк|обжиг"),
    ("земледелие", r"огород|урожа|грядк|сеять|посев|сено\b"), ("скотина", r"животн|кур\b|курятник|коз|скот|овец"),
    ("готовка", r"угощать|похлёбк|соленья|погреб|готовит|ужин"), ("торговля", r"торгов|торгуется"),
    ("разговор", r"староста|присказк|рассказ|сход\b|поручения"), ("лечение", r"лечит|знахар|травы"),
    ("грамота", r"грамот|книг|перепис"), ("ремесло", r"резн|резьб|плетё|плет[её]т"),
    ("механизмы", r"механизм|мельниц"), ("ратное дело", r"дозор|стражник|оружи"),
    ("разведка", r"развед|щуп"), ("охота", r"охот(а|у|е|ой|ник|ница|ится)\b|зверя"), ("рыбалка", r"рыб"),
    ("собирательство", r"ягод|гриб|смол[уыа]\b|коренья|собирает"),
]


def _word_search(rx, low):
    """The first match that begins a word: «ленц» is not in «переселенцев», «честн» not in «нечестный», «жадн» not in
    «кровожадный»."""
    for m in re.finditer(rx, low):
        if m.start() == 0 or not low[m.start() - 1].isalpha():
            return m
    return None


def _find_story(kind, title, female):
    """The catalog's story by its title in either sex's form (persona_gen wrote «торговец-коробейник» for a woman before
    the female title came), told in the resident's own."""
    t = " ".join(str(title or "").split()).lower()
    for i in range(len(catalog()[kind])):
        if t in (story(kind, i, False)["title"].lower(), story(kind, i, True)["title"].lower()):
            return story(kind, i, female)
    return None


def _role_phrase(text, name):
    first = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0]
    for n in sorted({name, (name or "").split(" ")[0]}, key=len, reverse=True):
        if n and first.startswith(n):
            first = first[len(n):]
            break
    first = re.sub(r"^\s*[—,-]\s*", "", first)
    first = re.sub(r"^\d+\s+(год|года|лет)\s*,\s*", "", first)
    first = re.sub(r"\s+-\s+", "-", re.split(r"[:,.]", first)[0].strip(" -—"))
    return (first[:1].lower() + first[1:])[:60] if first else ""


def from_persona(text, female=False, name=None, chosen=None):
    """What a persona text (bots.json) tells of the character: (trait ids, backstory, aptitude seeds). chosen — traits the
    admin picked in the mind earlier (traitsAuto false), first. Conflicts: the earlier one stays; a later one gives way
    to its softer kin («аскет» beside «обжора» → «неприхотливый») or drops."""
    text = " ".join(str(text or "").split())
    found = []                      # (position, id)
    for t in chosen or ():
        c = canon(t)
        if c:
            found.append((-1, c))
    rest = text
    block = BLOCK.search(text)
    if block:                       # persona_gen's «Черты: лентяй (…), оптимист (…).» — the names before the brackets
        for k, part in enumerate(re.split(r"\)\s*,\s*", block.group(1))):
            c = canon(part.split("(")[0])
            if c:
                found.append((k, c))
        rest = text[:block.start()]
    past, seeds = {"childhood": None, "adulthood": None}, []
    g = GEN_PAST.search(rest)
    loose = LOOSE_PAST.search(rest) if not g else None
    if g:
        for kind, title, body_ in (("childhood", g.group(1), g.group(2)), ("adulthood", g.group(3), g.group(4))):
            s = _find_story(kind, title, female)
            past[kind] = ({"i": s["i"], "title": s["title"], "text": s["text"], "apt": s["apt"]} if s else
                          {"title": title.strip(), "text": body_.strip(), "apt": []})
            seeds += past[kind]["apt"]
        rest = rest[:g.start()] + rest[g.end():]
    else:
        if loose:
            s = _find_story("childhood", loose.group(1), female)
            past["childhood"] = ({"i": s["i"], "title": s["title"], "text": s["text"], "apt": s["apt"]} if s else
                                 {"title": loose.group(1).strip(), "text": "", "apt": []})
            seeds += past["childhood"]["apt"]
        else:
            b = BORN.search(text)
            if b:
                past["childhood"] = {"title": "родом %s %s" % (b.group(1), b.group(2).strip()),
                                     "text": (b.group(3) or "").strip(" ,—"), "apt": []}
        role = _role_phrase(text, name)
        if role or loose:           # what it is today (a hand-written persona begins with it), its past in its words
            past["adulthood"] = {"title": role, "text": loose.group(2).strip() if loose else "", "apt": [], "now": True}
    low = rest.lower()
    for t in catalog()["traits"]:
        if t.get("words"):
            m = _word_search(t["words"], low)
            if m:
                found.append((m.start() + 1000, t["id"]))
    if not g:                       # a hand-written one: its hands from its words
        hits = []
        for a, rx in APT_WORDS:
            m = _word_search(rx, text.lower())
            if m:
                hits.append((m.start(), a))
        seeds += [a for _, a in sorted(hits)]
    out = []
    for _, c in sorted(found, key=lambda x: x[0]):
        if c in out:
            continue
        if fits(c, out):
            out.append(c)
            continue
        soft = canon((get(c) or {}).get("softer"))
        if soft and soft not in out and fits(soft, out):
            out.append(soft)
    return out, past, seeds


def _bots(data):
    doc = jsonio.read(os.path.join(str(data), "claudebots", "bots.json"))
    if doc is None:
        return []
    return list((doc.get("bots") if isinstance(doc, dict) else doc) or [])


def _mind_chosen(data, bid):
    """Traits the admin chose for it in the mind (mind.json, traitsAuto false) — not the old guesses from its words."""
    m = jsonio.read(os.path.join(str(data), "claudebots", str(bid), "brain", "mind.json"))
    if not isinstance(m, dict) or m.get("traitsAuto", True):
        return []
    return list(m.get("traits") or [])


def seed_one(data, e):
    """The record a resident of bots.json would get: from its persona and the admin's choice, rolled up to 2–4 (the
    same every time for the same resident: the dry run shows what a real one writes)."""
    bid, name, female = e.get("id"), e.get("name") or str(e.get("id")), bool(e.get("female"))
    rng = random.Random("traits-seed:%s:%s" % (bid, name))
    found, past, seeds = from_persona(e.get("persona"), female, name, _mind_chosen(data, bid))
    found = found[:4]
    target = min(4, max(len(found), rng.choice(COUNTS)))
    tr = roll(rng, female, n=target, keep=found)
    apt = roll_aptitudes(rng, seeds)
    age = None
    m = re.search(r",\s*(\d{2})\s+(год|года|лет)\b", str(e.get("persona") or ""))
    if m:
        age = int(m.group(1))
    rec = record(tr, female, name=name, age=age, childhood=past["childhood"], adulthood=past["adulthood"],
                 aptitudes=apt, src="seed")
    rec["rolled"] = [t for t in tr if t not in found]
    return rec


def seed_existing(data, write=False, only=None, out=print):
    """Every resident of bots.json without a claudebots/N/traits.json gets one (only with write; dry: what it would be).
    Returns [(id, name, state, record)], state: «есть» (has one, untouched), «записан», «будет записан»."""
    res = []
    only = {str(x) for x in only} if only else None
    for e in _bots(data):
        bid = e.get("id")
        if only and str(bid) not in only:
            continue
        name = e.get("name") or str(bid)
        if load(data, bid) is not None:
            res.append((bid, name, "есть", load(data, bid)))
            if out:
                out("%s %s: traits.json уже есть — не трогаю" % (bid, name))
            continue
        rec = seed_one(data, e)
        rolled = rec.pop("rolled", [])
        if write:
            save(data, bid, rec)
        state = "записан" if write else "будет записан"
        res.append((bid, name, state, rec))
        if out:
            f = rec["female"]
            tr = ", ".join(word(t, f) + (" (бросок)" if t in rolled else "") for t in rec["traits"])
            bs = rec["backstory"]
            ch = (bs.get("childhood") or {}).get("title") or "—"
            ad = (bs.get("adulthood") or {}).get("title") or "—"
            ap = rec["aptitudes"]
            out("%s %s [%s]: %s | детство: %s | потом: %s | руки: %s / не лежат: %s" % (
                bid, name, state, tr, ch, ad, ", ".join(ap["good"]) or "—", ", ".join(ap["bad"]) or "—"))
    return res


# ---- the command line ----

def _arg(argv, key, default=None):
    if key in argv:
        i = argv.index(key)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:      # noqa: BLE001
            pass
    verb = argv[0] if argv else ""
    data = _arg(argv, "--data")
    if data is None and verb in ("seed", "show"):
        import ctl
        data = ctl.data_path()
    if verb == "seed":
        only = [x for x in (_arg(argv, "--only") or "").split(",") if x.strip()]
        seed_existing(data, write="--write" in argv, only=only)
        return 0
    if verb == "show" and len(argv) > 1:
        print(soul_text(data, argv[1]) or "(нет traits.json)")
        print(noticed_by_others(data, argv[1]))
        return 0
    if verb == "roll":
        rng = random.Random()
        female = "--female" in argv
        tr = roll(rng, female)
        ch = story("childhood", rng.randrange(len(catalog()["childhood"])), female)
        ad = story("adulthood", rng.randrange(len(catalog()["adulthood"])), female)
        rec = record(tr, female, name="Новый", childhood=ch, adulthood=ad,
                     aptitudes=roll_aptitudes(rng, ch["apt"] + ad["apt"]))
        print(soul_text(None, 0, rec))
        print(noticed_by_others(None, 0, rec))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
