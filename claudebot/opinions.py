"""What a resident thinks of the others (docs/soul.md «Люди»; 20.10: «Все социальные аспекты реального
персонажа того времени должны быть покрыты»).

Its own opinion of each one, with the reasons in its own words: what it decided itself — `мнение <имя> ±N 'за что'`,
small steps, as the players' rep — and the few plain facts of the body that are no decisions (a gift received, a blow
taken, its own chest robbed before its eyes: social.py). The character's liking from talks and suppers (mind.json
"bond", MIND.md §14) is read as the ground under it, never written here.

claudebots/N/brain/opinions.json:
  {"of": {"<key>": {"name": "Вышата", "v": -4, "why": [{"t", "d": -2, "text": "…", "auto": true}]}},
   "day": {"d": <game day>, "used": {"<key>": [plus, minus]}, "auto": {"<key>": [plus, minus]}}}
  key — a bot's id («13») or a player's «p:Name».

opinion(data, a, b) -> -100..100      a's opinion of b (b: a key or a name): bond + its own; of a player — the mod's standing
                                      (state.json trade.rep: the one number the panel shows), its own rows are the reasons
standing(data, a, b) -> float|None    the mod's standing of the player b with a (None: the mod has not told)
word_room(data, a, b) -> float        how much words alone may still raise it (WORDS_CEIL, 22.11: «слова без дел — не выше ровного»)
opinion_line(data, id) -> words        whom it likes and dislikes and the last reasons (≤300), for «Люди»
people_line(data, id) -> words         opinion_line and how the people it names seem to it (traits) — «Люди» whole
"""
import os
import re
import threading
import time

import jsonio

FILE = "opinions.json"
STEP = 5                # a step of its own at most this
DAY_CAP = 15            # its own changes a game day, each way, per person (as the players' rep in the mod)
AUTO_STEP = 3           # a fact of the body at most this
AUTO_CAP = 6            # the body's facts a game day, each way, per person
WHY_KEEP = 8
LIMIT = 100
LINE_MAX = 300
LIKE, DISLIKE, CLOSE, HATE = 12, -8, 40, -40
WORDS_CEIL = 15         # words alone (`мнение`, no gift, no deal) lift a player's standing no higher than this
RECENT = 7200           # a reason this fresh (real s, ~2.5 game days) is in «Люди» though the opinion is still even

# A village where everything is common (commune.py): the body's «дал(а) мне …» of its residents is not shown, and an
# opinion «за что» of taking, owing, giving back or a «сверка» about them is not taken.
GIVEN = re.compile(r"^(дал|подарил)\(а\) мне ")
ACCOUNT = re.compile(r"(?<![а-яё])(взял|взяла|взяли|брал|брала|брали|забрал|забрала|забрали|стащил|стащила|украл|украла|"
                     r"не вернул|не вернула|не отдал|не отдала|не отдаёт|не возвращ|долг|должен|должна|должны|задолж|"
                     r"сверк|по записи|из моего|из моей|из моих|моё взял|чужое|чужой)", re.I)

_LOCK = threading.RLock()


def _commune(data, bid, key):
    """bid and key live in one village where everything is common."""
    try:
        import commune
        return commune.same(data, bid, key)
    except Exception:      # noqa: BLE001
        return False


def _scene():
    import scene
    return scene


def path(data, bid):
    return os.path.join(data, "claudebots", str(bid), "brain", FILE)


def load(data, bid):
    rec = _scene()._read(path(data, bid), None)
    rec = rec if isinstance(rec, dict) else {}
    rec.setdefault("of", {})
    rec.setdefault("day", {})
    return rec


def _save(data, bid, rec):
    _scene()._write(path(data, bid), rec)


def _bonds(data, bid):
    m = jsonio.read(os.path.join(data, "claudebots", str(bid), "brain", "mind.json"))
    b = m.get("bond") if isinstance(m, dict) else None
    return {str(k): float(v) for k, v in (b or {}).items() if isinstance(v, (int, float))}


def _entries(data):
    return [e for e in _scene().entries(data) if not e.get("removing")]


def key_for(data, who):
    """A key for a name or key: a bot's id by its name (any case, «Нарам» for «Нарам Сольвей»), «p:Name» for a player."""
    w = " ".join(str(who or "").split()).strip("@'\"«»")
    if not w:
        return None
    if w.startswith("p:") or w.isdigit():
        return w
    low = w.lower().replace("ё", "е")
    for e in _entries(data):
        n = str(e.get("name") or "").lower().replace("ё", "е")
        if n and (n == low or (" " in n and n.split()[0] == low)):
            return str(e["id"])
    try:
        import soulmem
        canon = soulmem.canon_name(data, w)
        for e in _entries(data):
            if e.get("name") == canon:
                return str(e["id"])
    except Exception:      # noqa: BLE001
        pass
    return "p:" + w


def name_for(data, key):
    key = str(key)
    if key.startswith("p:"):
        return key[2:]
    for e in _entries(data):
        if str(e.get("id")) == key:
            return e.get("name") or key
    return key


def _day(data, bid):
    try:
        import soulmem
        _, h = soulmem.clock(data, bid)
    except Exception:      # noqa: BLE001
        h = None
    return int(h // 24) if isinstance(h, (int, float)) else "r%d" % int(time.time() // 86400)


def change(data, bid, who, delta, why, auto=False, name=None, now=None):
    """bid's opinion of who changes by delta for why. Small steps: STEP at a time (AUTO_STEP for the body's facts), DAY_CAP
    a game day each way per person (AUTO_CAP). Returns (the change made, the opinion now); ValueError with the reason in
    words when nothing changes."""
    key = key_for(data, who)
    if not key:
        raise ValueError("о ком? назови по имени")
    if key == str(bid):
        raise ValueError("это ты сам(а)")
    why = " ".join(str(why or "").split()).strip("'\" ")[:120]
    if not why and not auto:
        raise ValueError("за что? мнение %s %+d '<за что>'" % (name_for(data, key), int(delta or 0)))
    if why and ACCOUNT.search(why) and _commune(data, bid, key):
        # A village where everything is common (commune.py, «Брод» №24): what was taken or not given back there is no
        # debt and no grudge — the opinion does not keep that account.
        raise ValueError("в деревне всё общее: взятое и отданное для дела — не долг и не обида; за это мнение не меняют")
    try:
        delta = float(delta)
    except (TypeError, ValueError):
        raise ValueError("на сколько? ±1…±%d" % STEP)
    step = AUTO_STEP if auto else STEP
    d = max(-step, min(step, delta))
    if d == 0:
        raise ValueError("на сколько? ±1…±%d" % STEP)
    now = time.time() if now is None else now
    with _LOCK:
        rec = load(data, bid)
        day = _day(data, bid)
        if rec["day"].get("d") != day:
            rec["day"] = {"d": day, "used": {}, "auto": {}}
        used = rec["day"].setdefault("auto" if auto else "used", {}).setdefault(key, [0.0, 0.0])
        cap = AUTO_CAP if auto else DAY_CAP
        room = cap - (used[0] if d > 0 else used[1])
        if room <= 0:
            raise ValueError("на сегодня о %s ты уже передумал%s довольно — завтра" % (
                _scene().person_gen(name_for(data, key)), "а" if _female(data, bid) else ""))
        d = max(-room, min(room, d))
        row = rec["of"].setdefault(key, {"name": name or name_for(data, key), "v": 0.0, "why": []})
        row["name"] = name or row.get("name") or name_for(data, key)
        row["v"] = round(max(-LIMIT, min(LIMIT, float(row.get("v") or 0) + d)), 1)
        row["why"] = (row.get("why") or []) + [{"t": round(now, 1), "d": round(d, 1), "text": why, "auto": bool(auto)}]
        del row["why"][:-WHY_KEEP]
        if d > 0:
            used[0] += d
        else:
            used[1] += -d
        _save(data, bid, rec)
    return d, opinion(data, bid, key)


def note(data, bid, who, delta, why, name=None):
    """A plain fact of the body (a gift, a blow, a theft before its eyes): the opinion moves a little, quietly. Never fails."""
    try:
        return change(data, bid, who, delta, why, auto=True, name=name)
    except Exception:      # noqa: BLE001
        return None


def _female(data, bid):
    for e in _entries(data):
        if str(e.get("id")) == str(bid):
            return bool(e.get("female"))
    return False


def _standings(data, a):
    """{lower-case player name: standing} of the mod's trade.rep in a's state.json (empty when it is not there)."""
    try:
        st = _scene().state(data, a)
    except Exception:      # noqa: BLE001
        return {}
    rep = ((st.get("trade") or {}).get("rep") or {}) if isinstance(st, dict) else {}
    out = {}
    for name, r in rep.items():
        v = r.get("rep") if isinstance(r, dict) else r
        if isinstance(v, (int, float)):
            out[str(name).lower()] = float(v)
    return out


def standing(data, a, b):
    """The mod's standing of the player b (a key «p:Name» or a name) with a, or None when the mod has not told: the one
    number the panel shows and the chat header says. The soul's opinion of a player is this (22.11: «извинился —
    число не двинулось»: the opinions.json «why» rows are the reasons, not a second, hidden number)."""
    key = key_for(data, b)
    if not key or not key.startswith("p:"):
        return None
    return _standings(data, a).get(key[2:].lower())


def word_room(data, a, b):
    """How much a's words alone may still raise the player b: WORDS_CEIL less the standing (deeds — a gift, a deal, a job
    done — go through the mod and lift it further). A neighbour (a bot): no ceiling here (the bond rules it)."""
    key = key_for(data, b)
    if not key or not key.startswith("p:"):
        return 1000.0
    cur = standing(data, a, key)
    return WORDS_CEIL - (cur if cur is not None else float(((load(data, a)["of"].get(key) or {}).get("v")) or 0))


def opinion(data, a, b):
    """a's opinion of b (a key or a name), -100..100: the character's bond (mind.json) and its own (opinions.json); of a
    player — the mod's standing when it has told (one number, not two summed)."""
    key = key_for(data, b)
    if not key:
        return 0.0
    st = standing(data, a, key)
    if st is not None:
        return round(max(-LIMIT, min(LIMIT, st)), 1)
    own = float(((load(data, a)["of"].get(key) or {}).get("v")) or 0)
    base = _bonds(data, a).get(name_for(data, key), 0.0)
    return round(max(-LIMIT, min(LIMIT, own + base)), 1)


def _player_names(data, bid):
    """The names as the mod spells them in trade.rep (the standing's keys keep the spelling)."""
    try:
        st = _scene().state(data, bid)
        return [str(n) for n in (((st.get("trade") or {}).get("rep")) or {})]
    except Exception:      # noqa: BLE001
        return []


def everyone(data, bid):
    """[(opinion, key, name, the last reasons)] of everyone it has one of — its own or the bond's — strongest first."""
    rec = load(data, bid)
    bonds = _bonds(data, bid)
    rows = {}
    for key, row in rec["of"].items():
        rows[key] = (row.get("name") or name_for(data, key), [w for w in row.get("why") or [] if w.get("text")])
    for name in bonds:
        key = key_for(data, name)
        if key and key not in rows and key != str(bid):
            rows[key] = (name, [])
    for low in _standings(data, bid):                   # a player the mod keeps a standing of, though no row of its own yet
        key = "p:" + next((n for n in _player_names(data, bid) if n.lower() == low), low)
        if key not in rows:
            rows[key] = (key[2:], [])
    out = []
    for key, (name, why) in rows.items():
        if why and _commune(data, bid, key):    # (all common: the body's old «дал(а) мне …» is no account to keep)
            why = [w for w in why if not (w.get("auto") and GIVEN.match(str(w.get("text") or "")))]
        out.append((opinion(data, bid, key), key, name, why))
    out.sort(key=lambda r: -abs(r[0]))
    return out


def level(v):
    return ("дорог" if v >= CLOSE else "по душе" if v >= LIKE else "терпеть не можешь" if v <= HATE
            else "не по душе" if v <= DISLIKE else "ровно")


def _reason(why, sign=0):
    """The last reason in its words, short («подарил ячмень», «взял из моего сундука»). sign < 0 / > 0: the last one that
    spoke for the cold / warm side (a gift is no reason for «не по душе»); none such — the last of any."""
    pick = [w for w in (why or []) if (sign == 0 or float(w.get("d") or 0) * sign > 0)] or ([] if sign else why or [])
    for w in reversed(pick):
        t = " ".join(str(w.get("text") or "").split())
        if t:
            return t[:60]
    return ""


def opinion_line(data, bid, limit=LINE_MAX):
    """Whom it likes and dislikes, with the last reason, in words (≤300): «Люди: дороги тебе — Ждана; по душе — Тихон
    (помог с дровами); не по душе — Вышата (взял из моего сундука).» Empty when it thinks nothing of anyone yet."""
    groups = {"дорог": [], "по душе": [], "не по душе": [], "терпеть не можешь": [], "ровно": []}
    now = time.time()
    for v, key, name, why in everyone(data, bid):
        lv = level(v)
        r = _reason(why, -1 if v <= DISLIKE else 1 if v >= LIKE else 0)
        if lv == "ровно" and not (why and now - float(why[-1].get("t") or 0) < RECENT):
            continue                        # nothing much, and nothing lately
        groups[lv].append("%s (%s)" % (name, r) if r else name)
    titles = (("дорог", "дороги тебе"), ("по душе", "по душе"), ("не по душе", "не по душе"),
              ("терпеть не можешь", "терпеть не можешь"), ("ровно", "недавно"))
    parts = []
    for lv, title in titles:
        if groups[lv]:
            parts.append("%s — %s" % (title, ", ".join(groups[lv][:4])))
    if not parts:
        return ""
    line = "Люди: " + "; ".join(parts) + "."
    while len(line) > limit and any(len(groups[lv]) > 1 for lv in groups):
        lv = max(groups, key=lambda k: len(groups[k]))
        groups[lv] = groups[lv][:-1]
        parts = ["%s — %s" % (t, ", ".join(groups[g][:4])) for g, t in titles if groups[g]]
        line = "Люди: " + "; ".join(parts) + "."
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def people_line(data, bid):
    """«Люди» of the soul's turn whole: opinion_line, and how the ones it names seem to it (traits.noticed_by_others —
    the hidden traits stay hidden). Falls back to soul.people_line's bonds when it has no opinion yet."""
    line = opinion_line(data, bid)
    if not line:
        try:
            import soul
            return soul.people_line(data, bid)
        except Exception:      # noqa: BLE001
            return ""
    seen = []
    try:
        import traits
        for v, key, name, why in everyone(data, bid)[:6]:
            if level(v) == "ровно" or not key.isdigit():
                continue
            note_ = traits.noticed_by_others(data, int(key))
            if note_:
                seen.append(note_.rstrip("."))
            if len(seen) >= 3:
                break
    except Exception:      # noqa: BLE001
        seen = []
    if seen:
        line += " Какими они тебе кажутся: " + "; ".join(seen) + "."
    return line


def text_of(data, bid, who=None):
    """The `мнение` verb's answer: of one person (the opinion and the last reasons), or of everyone it thinks of."""
    if who:
        key = key_for(data, who)
        v = opinion(data, bid, key)
        row = load(data, bid)["of"].get(key) or {}
        base = _bonds(data, bid).get(name_for(data, key), 0.0)
        out = ["%s: %s%s." % (name_for(data, key), level(v), " (давняя привязанность)" if abs(base) >= 8 and abs(base) >= abs(
            float(row.get("v") or 0)) else "")]
        common = _commune(data, bid, key)
        for w in reversed(row.get("why") or []):
            if common and w.get("auto") and GIVEN.match(str(w.get("text") or "")):
                continue
            out.append("%s %s%s" % ("+" if float(w.get("d") or 0) > 0 else "−", w.get("text"),
                                    " (само)" if w.get("auto") else ""))
        return "\n".join(out[:7])
    rows = everyone(data, bid)
    if not rows:
        return "Ни о ком у тебя пока нет своего мнения. Сказать: мнение <имя> ±N '<за что>'"
    return "\n".join("%s — %s%s" % (name, level(v), (": " + _reason(why)) if _reason(why) else "") for v, key, name, why in rows[:12])
