"""A resident's own memory and self (the soul, 20.10.2026; docs/soul.md «Память», «Я»).

the player, 20.10: the resident itself decides what to remember — going for clay it notices a mushroom glade, remembers
it, and when food becomes a problem recalls it and tells the others where it saw it. «Это не должно быть кодом и
автоматизацией.» So the code here is only the pencil, the drawer and the cue: it writes down what the resident said in
its own words, keeps it, lets it age, and when something in the moment touches it, puts 2–3 memories back into the
resident's turn. What matters and what follows from it is the resident's own judgement.

brain/memories.jsonl — one memory a line: {id, t, gameDate, gameH, text, kind, pos, placeName, importance, source,
strength, recalls, lastRecalled, lastH, seenT, seenH, gone}. `source` is «сам» or the name of who told it (hearsay —
may be untrue). `pos` is bound quietly by the body (здесь, at=N, место=…) so it can walk there and lead others; it is
never shown. `seenT`/`seenH` — when it saw it itself last (written, or written again in its own words); recalling is no
seeing. A place seen long ago and far off may have changed. Its line
says so, and trip_gate() holds a walk there by memory once — ask, or give the order again knowing it may be gone.
brain/self.md — «Я»: written and rewritten whole by the resident (`я '…'`); the previous versions go to
brain/self-history.jsonl.

The agent's verbs are in handles_soul.py; the soul's turn (brains.py) takes surface(), the evening day_digest(),
the «где» skill where_text() instead of the residents' shared finds (poimemory) — no telepathy for the soul.
"""
import contextlib
import json
import jsonio
import math
import os
import re
import time

FILE = "memories.jsonl"
SELF = "self.md"
SELF_HISTORY = "self-history.jsonl"
IMPRESSIONS = "impressions.json"
LIVE_MAX = 300          # live memories a resident keeps; past it the faintest of the least important fade
GONE_KEEP = 100         # faded ones kept in the file a while (the admin sees what was forgotten), then dropped
SELF_MAX = 2500
TEXT_MAX = 400
REAL_DAY = 48 * 60      # real seconds of a game day (speed 30) when the state's date says nothing better
DPM = 9                 # days a month (admin-worldconfig «daysPerMonth»), for the date's game hours
OWN = "сам"
KINDS = {"place": "place", "место": "place", "places": "place", "person": "person", "человек": "person",
         "люди": "person", "people": "person", "event": "event", "событие": "event", "случай": "event",
         "lesson": "lesson", "урок": "lesson", "feeling": "feeling", "чувство": "feeling", "other": "other",
         "другое": "other"}
# An untouched memory's half-life in game days by its importance; each recall makes it last longer.
HALF = {1: 1.5, 2: 3.0, 3: 7.0, 4: 20.0, 5: 60.0}
FORGET_AT = {1: 0.12, 2: 0.08, 3: 0.03}       # vividness under which a memory of that importance is gone (4, 5 never)
VAGUE_AT = 0.35                               # under it: «смутно помню»
STRENGTH_MAX = 6.0
SURFACE_BUMP, RECALL_BUMP = 0.25, 1.0         # passing through the mind vs. recalled on purpose
TOUCH_GAP_H = 1.0                             # a memory surfacing again within a game hour is not strengthened again
REPEAT_GAP, REPEAT_DAMP = 15 * 60, 0.35       # one that came to mind in the last 15 real minutes yields to the others
# A remembered place that may have changed: (farther than, metres) → seen more game days ago than this. A chest across
# half the map remembered a week ago is checked before the walk; the lake next door is not.
VERY_FAR_M, VERY_FAR_OLD_DAYS = 600, 2.0       # farther than 600 m: seen more than 2 game days ago is «давно»
FAR_M, FAR_OLD_DAYS = 150, 5.0                 # farther than 150 m: more than 5 game days; nearer — never held
STALE_TRIP = ((VERY_FAR_M, VERY_FAR_OLD_DAYS), (FAR_M, FAR_OLD_DAYS))
TRIPS = "trips.json"
TRIP_AGAIN = 20 * 60                          # the same walk asked again within this: it knows, it goes

STOP = set("""и в во на с со у к ко о об обо от до по за из изо не ни но а же ли бы то что чтобы как так где там тут
это этот эта эти этого того тот та те я ты он она оно они мы вы мне меня мой моя мое моё мои твой твоя его ее её их
им ей ему нам вам свой своя свое своё свои был была было были будет есть очень уже еще ещё когда если или для при над
под без про через все всё весь вся всех тоже только может можно нет да вот кто чем чего сам сама сейчас тебя тебе себе
себя теперь потом хочу хочет надо нужно""".split())
# Copper and honey would share the crude stem «мед»: told apart by hand (keys with ё read as е).
IRREG = {"медь": "медь~", "меди": "медь~", "медью": "медь~", "медный": "медь~", "медная": "медь~", "медное": "медь~",
         "медные": "медь~", "медного": "медь~", "медной": "медь~", "медных": "медь~", "медную": "медь~",
         "мед": "мед~", "меда": "мед~", "меду": "мед~", "медом": "мед~"}
# Cues, not judgements: a hungry moment brings food places to mind, a cold one fire and wood (the player's mushroom
# glade recalled when food runs short). Words of one group touch each other at half weight.
ASSOC = [
    "еда голод голодно поесть пища сытость кушать ужин обед завтрак гриб грибы ягода ягоды рыба мясо хлеб каша репа "
    "морковь капуста яблоко яблоки орехи мёд зерно овощи фрукты суп огород урожай",
    "холод холодно зябко мороз замёрз тепло греться огонь костёр дрова печь шкура одежда",
    "дом изба кровать ночлег спать сон крыша жильё укрытие",
    "руда медь олово железо жила самородок шахта кирка щуп",
    "вода пить жажда ручей река озеро колодец",
    "темно темнота факел свет ночь",
    "лес роща дерево деревья дуб берёза сосна ель бревно брёвна топор",
    "волк медведь кабан рана боль напал опасно опасность дрифтер",
    "глина горшок кирпич обжиг печь",
]


# ---- words ----

def stem(word):
    """A crude Russian stem: lowercase, ё→е, the first 5 letters of a long word, its ending vowels off."""
    w = str(word).lower().replace("ё", "е")
    if w in IRREG:
        return IRREG[w]
    if len(w) > 5:
        w = w[:5]
    w2 = re.sub(r"[аеиоуыэюяйь]+$", "", w)
    return w2 if len(w2) >= 3 else w


def stems(text):
    out = []
    for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", str(text or "")):
        lw = w.lower()
        if len(lw) <= 2 or lw in STOP or lw.replace("ё", "е") in STOP or lw.isdigit():
            continue
        out.append(stem(lw))
    return out


_GROUPS = None


def _groups():
    global _GROUPS
    if _GROUPS is None:
        _GROUPS = [set(stems(g)) for g in ASSOC]
    return _GROUPS


def _context(text):
    """The moment's stems and the stems they bring to mind (association groups)."""
    exact = set(stems(text))
    near = set()
    for g in _groups():
        if exact & g:
            near |= g
    return exact, near - exact


def _like(s, pool):
    """A stem touching one of the pool's: the same, or one the start of the other («гриб» — «грибн»)."""
    return s in pool or (len(s) >= 4 and any(len(c) >= 4 and (c.startswith(s) or s.startswith(c)) for c in pool))


def _overlap(mem_stems, exact, near):
    score = 0.0
    for s in set(mem_stems):
        if s in exact:
            score += 1.0
        elif _like(s, exact) or _like(s, near):
            score += 0.5
    return score / (1.0 + len(set(mem_stems)) / 15.0)


# ---- files ----

def brain_dir(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain")


def path(data, bot):
    return os.path.join(brain_dir(data, bot), FILE)


def _read_json(p):
    return jsonio.read(p, None, retries=2, pause=0.05)


def _bots(data):
    return ((_read_json(os.path.join(data, "claudebots", "bots.json")) or {}).get("bots")) or []


def _entry(data, bot):
    for b in _bots(data):
        if str(b.get("id")) == str(bot):
            return b
    return {"id": bot, "name": str(bot)}


def state(data, bot):
    e = _entry(data, bot)
    rel = e.get("state") or "claudebots/%s/state.json" % bot
    return _read_json(os.path.join(data, *rel.split("/"))) or {}


def body_pos(data, bot):
    p = (state(data, bot).get("bot") or {}).get("pos")
    return [math.floor(float(v)) for v in p[:3]] if p and len(p) >= 3 else None


def female(data, bot):
    return bool(_entry(data, bot).get("female"))


def soul_on(data, bot):
    """The resident lives in the soul's mode (claudebots/N/soul.json {"on": true}; soul.py where it exists)."""
    try:
        import soul
        return bool(soul.on(data, bot))
    except Exception:      # noqa: BLE001 — soul.py not here: the file itself
        rec = _read_json(os.path.join(data, "claudebots", str(bot), "soul.json"))
        return bool(isinstance(rec, dict) and rec.get("on"))


@contextlib.contextmanager
def _locked(data, bot, wait=3.0):
    """One writer at a time: the agent's verb and the service's turn both touch the file. A lock older than 10 s was
    left by a killed writer; not got in `wait` — written without it rather than not at all."""
    lock = path(data, bot) + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd, end = None, time.time() + wait
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 10:
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.time() > end:
                break
            time.sleep(0.05)
        except OSError:
            break
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


def load(data, bot, gone=False):
    """The memories, oldest first; the faded ones only with gone=True."""
    out = []
    try:
        with open(path(data, bot), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if isinstance(m, dict) and m.get("text") and (gone or not m.get("gone")):
                    out.append(m)
    except OSError:
        pass
    return out


def _save(data, bot, mems):
    jsonio.write_text(path(data, bot), "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in mems))


# ---- time ----

_DPM = {}


def _dpm(data):
    if data not in _DPM:
        cal = (_read_json(os.path.join(data, "admin-players.json")) or {}).get("cal") or {}
        try:
            _DPM[data] = int(cal.get("dpm") or DPM)
        except (TypeError, ValueError):
            _DPM[data] = DPM
    return _DPM[data]


def game_hours(date, dpm=DPM):
    """«1 ноября 3 года, 08:33» -> game hours since the world began (mind.game_hours), None if unreadable."""
    try:
        import mind
        return mind.game_hours(date, dpm)
    except Exception:      # noqa: BLE001
        return None


def clock(data, bot):
    """(the state's date, its game hours or None)."""
    date = str(state(data, bot).get("date") or "")
    return date, (game_hours(date, _dpm(data)) if date else None)


def _days(m, t_key, h_key, now, cur_h):
    """Game days since the memory's moment (made, or last recalled): by the game's date when both are known, else by
    the real time (a game day ≈ 48 real minutes)."""
    h = m.get(h_key)
    if cur_h is not None and isinstance(h, (int, float)) and cur_h >= h:
        return (cur_h - h) / 24.0
    return max(0.0, (now - float(m.get(t_key) or now)) / REAL_DAY)


def _touched(m, now, cur_h):
    """Game days since it was made or last came to mind."""
    if m.get("lastRecalled") and float(m["lastRecalled"]) > float(m.get("t") or 0):
        return _days(m, "lastRecalled", "lastH", now, cur_h)
    return _days(m, "t", "gameH", now, cur_h)


def vivid(m, now=None, cur_h=None):
    """1 just remembered → towards 0 untouched; important and often recalled ones fade slower."""
    now = time.time() if now is None else now
    imp = max(1, min(5, int(m.get("importance") or 3)))
    half = HALF[imp] * (1.0 + 0.5 * (max(1.0, float(m.get("strength") or 1.0)) - 1.0))
    return 0.5 ** (_touched(m, now, cur_h) / half)


def _seen_keys(m):
    """The moment it saw it itself last: seenT/seenH, or when it was written (memories older than seenT)."""
    return ("seenT", "seenH") if m.get("seenT") else ("t", "gameH")


def seen_days(m, now=None, cur_h=None):
    """Game days since it saw it itself; None for hearsay (it never did)."""
    if (m.get("source") or OWN) != OWN:
        return None
    t_key, h_key = _seen_keys(m)
    return _days(m, t_key, h_key, time.time() if now is None else now, cur_h)


def age_word(m, now=None, cur_h=None):
    """How long ago it was learned (its own: seen last), in a resident's words: только что, сегодня, вчера, позавчера,
    на днях, давно."""
    now = time.time() if now is None else now
    t_key, h_key = _seen_keys(m) if (m.get("source") or OWN) == OWN else ("t", "gameH")
    days = _days(m, t_key, h_key, now, cur_h)
    if days < 2 / 24.0:
        return "только что"
    h = m.get(h_key)
    if cur_h is not None and isinstance(h, (int, float)) and cur_h >= h:
        cal = int(cur_h // 24) - int(h // 24)
    else:
        cal = int(days)
    return ("сегодня" if cal <= 0 else "вчера" if cal == 1 else "позавчера" if cal == 2
            else "на днях" if cal <= 6 else "давно")


# ---- names ----

def canon_name(data, name, bot=None):
    """A bot's name as bots.json has it («Жданы», «ждана» → «Ждана»); own name or «сам»/«я» → «сам»; others as given."""
    n = " ".join(str(name or "").strip(" '\"«»").split())
    if not n or n.lower() in ("сам", "сама", "я", "себя", "own", "self"):
        return OWN
    low = n.lower().replace("ё", "е")
    for b in _bots(data):
        bn = str(b.get("name") or "")
        bl = bn.lower().replace("ё", "е")
        if bl and (low == bl or (len(low) >= 4 and len(bl) >= 4 and low[:4] == bl[:4] and abs(len(low) - len(bl)) <= 2
                                 and " " not in low)):
            return OWN if bot is not None and str(b.get("id")) == str(bot) else bn
        if bl and " " in bl and low == bl.split()[0]:          # «Нарам» for «Нарам Сольвей»
            return OWN if bot is not None and str(b.get("id")) == str(bot) else bn
    return n


def _female_name(data, name):
    for b in _bots(data):
        if str(b.get("name") or "") == name:
            return bool(b.get("female"))
    return None


def _g(fem, he, she):
    return she if fem else he


# ---- lines ----

VERB = {"place": ("видел", "видела"), "person": ("узнал", "узнала"), "lesson": ("понял", "поняла"),
        "event": ("было", "было"), "feeling": ("было", "было")}


def where_words(frm, to):
    """«недалеко к северу» — how far and which way, without numbers (north is −Z in the game)."""
    if not frm or not to:
        return ""
    dx, dz = float(to[0]) - float(frm[0]), float(to[2]) - float(frm[2])
    d = math.hypot(dx, dz)
    if d < 12:
        return "тут, рядом"
    dist = "недалеко" if d < 80 else "в паре сотен шагов" if d < 400 else "далеко" if d < 1500 else "очень далеко"
    sides = ["к северу", "к северо-востоку", "к востоку", "к юго-востоку", "к югу", "к юго-западу", "к западу",
             "к северо-западу"]
    ang = math.degrees(math.atan2(dx, -dz)) % 360
    return "%s %s" % (dist, sides[int((ang + 22.5) // 45) % 8])


def line_of(data, bot, m, now=None, cur_h=None, fem=None):
    """The memory as it comes back: «Грибная поляна у березняка — видел вчера», «… (Ждана говорила, на днях)»,
    «смутно помню: …» when old and weak. No coordinates, ever."""
    now = time.time() if now is None else now
    fem = female(data, bot) if fem is None else fem
    text = str(m.get("text") or "").strip().rstrip(".;, ")
    age = age_word(m, now, cur_h)
    src = m.get("source") or OWN
    if src != OWN:
        sf = _female_name(data, src)
        body = "%s (%s, %s)" % (text, ("%s %s" % (src, _g(sf, "говорил", "говорила"))) if sf is not None
                                else "со слов %s" % src, age)
    else:
        he, she = VERB.get(m.get("kind"), ("запомнил", "запомнила"))
        body = "%s — %s %s" % (text, _g(fem, he, she), age)
    if m.get("softened"):                       # warmer since (soften): the grudge is no longer as it was written
        body += " (с тех пор смягчилось)"
    return ("смутно помню: " + body) if vivid(m, now, cur_h) < VAGUE_AT else body


def stale_place(m, frm, now=None, cur_h=None):
    """(metres, game days since it saw it — None for hearsay) when a remembered place is far from frm and seen too long
    ago to go by memory (STALE_TRIP); None when it is near, fresh, or has no place."""
    if not frm or not m.get("pos"):
        return None
    d = math.hypot(float(m["pos"][0]) - float(frm[0]), float(m["pos"][2]) - float(frm[2]))
    days = seen_days(m, now, cur_h)
    for far, old in STALE_TRIP:
        if d > far:
            return (d, days) if days is None or days > old else None
    return None


def _result(data, bot, m, score, now, cur_h, near_pos, fem):
    line = line_of(data, bot, m, now, cur_h, fem)
    stale = stale_place(m, near_pos, now, cur_h)
    if stale:
        line += "; давно и далеко — могло измениться, сверь, прежде чем идти" if stale[1] is not None else \
            "; сам не видел, а это далеко — сверь, прежде чем идти"
    return {"id": m.get("id"), "text": m.get("text"), "line": line,
            "vague": vivid(m, now, cur_h) < VAGUE_AT, "kind": m.get("kind"), "source": m.get("source") or OWN,
            "importance": m.get("importance"), "age": age_word(m, now, cur_h), "pos": m.get("pos"),
            "placeName": m.get("placeName"), "where": where_words(near_pos, m.get("pos")) if near_pos else "",
            "stale": bool(stale), "score": round(score, 3)}


# ---- aging ----

def _age(mems, now, cur_h):
    """Weak, old and unimportant ones fade (gone, softly: kept a while in the file); important ones only blur. Past
    LIVE_MAX the faintest of the least important go first. Returns True if anything changed."""
    changed = False
    for m in mems:
        if m.get("gone"):
            continue
        imp = int(m.get("importance") or 3)
        if imp in FORGET_AT and vivid(m, now, cur_h) < FORGET_AT[imp]:
            m.update(gone=True, goneAt=round(now, 1), goneWhy="забылось")
            changed = True
    live = [m for m in mems if not m.get("gone")]
    if len(live) > LIVE_MAX:
        live.sort(key=lambda m: (int(m.get("importance") or 3) >= 5, int(m.get("importance") or 3) * vivid(m, now, cur_h)))
        for m in live[:len(live) - LIVE_MAX]:
            m.update(gone=True, goneAt=round(now, 1), goneWhy="вытеснилось")
        changed = True
    gone = [m for m in mems if m.get("gone")]
    if len(gone) > GONE_KEEP:
        drop = {id(m) for m in sorted(gone, key=lambda m: float(m.get("goneAt") or 0))[:len(gone) - GONE_KEEP]}
        mems[:] = [m for m in mems if id(m) not in drop]
        changed = True
    return changed


def _bump(m, by, now, cur_h, date):
    """Recalled: stronger, and its clock of fading starts again (once a game hour for a passing thought)."""
    if by < RECALL_BUMP and _touched(m, now, cur_h) < TOUCH_GAP_H / 24.0:
        return False
    m["strength"] = round(min(STRENGTH_MAX, float(m.get("strength") or 1.0) + by), 2)
    m["recalls"] = int(m.get("recalls") or 0) + 1
    m["lastRecalled"] = round(now, 1)
    m["lastH"] = cur_h
    if date:
        m["lastDate"] = date
    return True


# ---- the API ----

def remember(data, bot, text, importance=3, pos=None, place_name=None, source=None, kind=None, now=None):
    """Writes a memory in the resident's own words. Returns (memory, refreshed): refreshed — it was already remembered
    (the same words of the same teller, the same place), so it was renewed instead of written twice."""
    now = time.time() if now is None else now
    text = " ".join(str(text or "").split()).strip(" '\"")[:TEXT_MAX]
    if not text:
        raise ValueError("пустое воспоминание")
    imp = max(1, min(5, int(importance or 3)))
    src = canon_name(data, source, bot) if source else OWN
    kind = KINDS.get(str(kind or "").lower()) if kind else None
    if not kind and pos:
        kind = "place"
    pos = [math.floor(float(v)) for v in pos[:3]] if pos else None
    date, cur_h = clock(data, bot)
    new = set(stems(text))
    with _locked(data, bot):
        mems = load(data, bot, gone=True)
        _age(mems, now, cur_h)
        for m in reversed(mems):
            if m.get("gone") or (m.get("source") or OWN) != src:
                continue
            old = set(stems(m.get("text")))
            if not new or not old or len(new & old) / float(len(new | old)) < 0.75:
                continue
            if pos and m.get("pos") and math.hypot(pos[0] - m["pos"][0], pos[2] - m["pos"][2]) > 24:
                continue
            m.update(text=text, importance=max(imp, int(m.get("importance") or 3)))
            if pos:
                m["pos"] = pos
            if place_name:
                m["placeName"] = place_name
            if kind:
                m["kind"] = kind
            if src == OWN:                  # its own words again: it has seen it again
                m.update(seenT=round(now, 1), seenH=cur_h)
            _bump(m, RECALL_BUMP, now, cur_h, date)
            _save(data, bot, mems)
            return m, True
        m = {"id": max([int(x.get("id") or 0) for x in mems] + [0]) + 1, "t": round(now, 1), "gameDate": date or None,
             "gameH": cur_h, "text": text, "kind": kind, "pos": pos, "placeName": place_name or None,
             "importance": imp, "source": src, "strength": 1.0, "recalls": 0, "lastRecalled": None, "lastH": None,
             "gone": False}
        if src == OWN:
            m.update(seenT=round(now, 1), seenH=cur_h)
        mems.append(m)
        _age(mems, now, cur_h)
        _save(data, bot, mems)
        return m, False


def _ranked(data, bot, query, k, near_pos, exclude, need_words, bump, now):
    """need_words — a question asked on purpose: only memories sharing its own words (no associations: «где грибы»
    is not the fish lake); otherwise a moment: associations and the place count too."""
    now = time.time() if now is None else now
    date, cur_h = clock(data, bot)
    exact, near = _context(query)
    if need_words:
        near = set()
    fem = female(data, bot)
    skip = {str(x) for x in (exclude or ())}
    with _locked(data, bot):
        mems = load(data, bot, gone=True)
        changed = _age(mems, now, cur_h)
        scored = []
        for m in mems:
            if m.get("gone") or str(m.get("id")) in skip:
                continue
            words = stems(" ".join(str(x) for x in (m.get("text"), m.get("placeName"),
                                                    m.get("source") if m.get("source") != OWN else "") if x))
            ov = _overlap(words, exact, near) if (exact or near) else 0.0
            v = vivid(m, now, cur_h)
            imp = int(m.get("importance") or 3)
            weight = imp * math.sqrt(max(1.0, float(m.get("strength") or 1.0))) * (0.25 + 0.75 * v)
            prox = 0.0
            if near_pos and m.get("pos"):
                d = math.hypot(float(m["pos"][0]) - float(near_pos[0]), float(m["pos"][2]) - float(near_pos[2]))
                prox = 2.0 * max(0.0, 1.0 - d / 64.0)
            if need_words and ov <= 0:
                continue
            score = ov * weight + prox * weight / 3.0
            if not need_words and now - float(m.get("lastSurfaced") or 0) < REPEAT_GAP:
                score *= REPEAT_DAMP        # a thought that just passed gives way to others (still comes if alone)
            if score > 0:
                scored.append((score, m))
        scored.sort(key=lambda sm: (-sm[0], -float(sm[1].get("t") or 0)))
        top = scored[:max(0, int(k))]
        out = [_result(data, bot, m, s, now, cur_h, near_pos, fem) for s, m in top]     # as it came, then it strengthens
        for _, m in top:
            changed = _bump(m, bump, now, cur_h, date) or changed
            if not need_words:
                m["lastSurfaced"] = round(now, 1)
                changed = True
        if changed:
            _save(data, bot, mems)
    return out


def surface(data, bot_id, context_text, k=3, near_pos=None, exclude=(), now=None):
    """What comes to mind in this moment: up to k memories touched by its words (overlap × importance × strength ×
    freshness) or by the place (near_pos close to a remembered place). Each: id, text, line (as it comes back), vague,
    kind, source, age, pos, placeName, where (how far and which way from near_pos), score. A memory that came to mind
    grows a little stronger."""
    return _ranked(data, bot_id, context_text, k, near_pos, exclude, False, SURFACE_BUMP, now)


def recall(data, bot, query, k=5, near_pos=None, now=None):
    """Recalling on purpose (`вспомнить`, «где»): only memories that share words with the question; they strengthen."""
    return _ranked(data, bot, query, k, near_pos, (), True, RECALL_BUMP, now)


def forget(data, bot, mem_id, why="", now=None):
    """The resident strikes a memory out (it saw it was not so). The memory, or None if there is no such."""
    now = time.time() if now is None else now
    with _locked(data, bot):
        mems = load(data, bot, gone=True)
        for m in mems:
            if str(m.get("id")) == str(mem_id) and not m.get("gone"):
                m.update(gone=True, goneAt=round(now, 1), goneWhy=(str(why).strip(" '\"")[:200] or "сам вычеркнул"),
                         goneBy=OWN)
                _save(data, bot, mems)
                return m
    return None


GRUDGE = re.compile(r"ударил|удар\b|злит|злился|сердит|обид|обидел|не простил|не прощ|накричал|бросил|выгнал|"
                    r"предал|обманул|не сдержал", re.I)


def soften(data, bot, name, by=1.5, now=None):
    """A grudge about a person softens when the resident is warmer to them (22.11, `мнение +N`: «обида переживёт
    извинение» — a memory strengthened by every recall stood at 6.0 and the apology at 1.25): the live memories that
    name the person and speak of a blow, anger or a hurt lose `by` of their strength (never under 1) and get a mark
    «смягчено» with the date. Returns how many were softened."""
    key = canon_name(data, name, bot) if name else ""
    low = str(key or name or "").lower().replace("ё", "е")
    if not low:
        return 0
    now = time.time() if now is None else now
    date, cur_h = clock(data, bot)
    n = 0
    with _locked(data, bot):
        mems = load(data, bot, gone=True)
        for m in mems:
            if m.get("gone"):
                continue
            text = str(m.get("text") or "")
            if low not in text.lower().replace("ё", "е") or not GRUDGE.search(text):
                continue
            if m.get("softenedAt") and now - float(m["softenedAt"]) < 600:      # one step in ten minutes at most
                continue
            was = float(m.get("strength") or 1.0)
            m["strength"] = round(max(1.0, was - by), 2)
            m["softenedAt"] = round(now, 1)
            m["softened"] = date or True
            n += 1
        if n:
            _save(data, bot, mems)
    return n


def get(data, bot, mem_id):
    for m in load(data, bot):
        if str(m.get("id")) == str(mem_id):
            return m
    return None


def place_of(data, bot, mem_id):
    """[x, y, z] the body bound to a memory (for walking there or leading someone), or None."""
    m = get(data, bot, mem_id)
    return list(m["pos"]) if m and m.get("pos") else None


def trip_gate(data, bot, args, now=None):
    """Text for the agent (the order is not given), or None: an order to a remembered place (`at=память:N`) far off
    that it saw too long ago (or only heard of). Held once: the same order again within TRIP_AGAIN goes — it was told
    and chose to go and look (as a player would). Asking someone who was there, or going to look, is its own call.
    Only the agent's own orders (its bot.py asks gocheck.gate): a deed of the routine (ctl.py, CLAUDEBOT_ROUTINE_WORK)
    and the elder's goal running (occupation.elder_goal) are never held; any failure of the check lets the order go."""
    try:
        return _trip_gate(data, bot, args, now)
    except Exception:      # noqa: BLE001 — a check that fails holds nothing
        return None


def _trip_gate(data, bot, args, now):
    at = next((a for a in (args or [])[1:] if str(a).lower().startswith(("at=память", "at=памяти"))), None)
    if not at or args[0] in ("запомнить", "вспомнить", "забыть", "память", "деревня", "сход", "stop"):
        return None
    if os.environ.get("CLAUDEBOT_ROUTINE_WORK"):
        return None
    try:
        import occupation
        if occupation.elder_goal(occupation.load(data, bot)):
            return None
    except Exception:      # noqa: BLE001 — no occupation to read: the agent's own order
        pass
    now = time.time() if now is None else now
    mem_id = "".join(c for c in at if c.isdigit())
    m = get(data, bot, mem_id) if mem_id else None
    if not m:
        return None
    _, cur_h = clock(data, bot)
    stale = stale_place(m, body_pos(data, bot), now, cur_h)
    if not stale:
        return None
    p = os.path.join(brain_dir(data, bot), TRIPS)
    trips = _read_json(p) or {}
    key = "%s %s" % (mem_id, args[0])
    if now - float(trips.get(key) or 0) < TRIP_AGAIN:
        return None
    trips = {k: t for k, t in trips.items() if now - float(t or 0) < TRIP_AGAIN}
    trips[key] = round(now, 1)
    try:
        jsonio.write(p, trips, ensure_ascii=True)
    except OSError:
        return None                         # cannot remember the warning: never hold the order twice
    d, days = stale
    fem = female(data, bot)
    if days is None:
        when = "ты там сам не был%s, это со слов %s" % (_g(fem, "", "а"), m.get("source"))
    else:
        when = "%s %s это %s" % (_g(fem, "видел", "видела"), _g(fem, "сам", "сама"),
                                 "%d дн. назад" % round(days) if days >= 1.5 else age_word(m, now, cur_h))
    return ("Приказ не отдан: «%s» — %s, а идти %s (≈%d шагов). С тех пор там могло измениться (вещь унесли, место "
            "занято). Сверь, прежде чем идти через полкарты: спроси того, кто там бывает (tell), или поищи ближе "
            "(где …). Решишь идти всё равно — повтори этот же приказ: пойдёшь и посмотришь; увидишь — запомни заново."
            % (str(m.get("text") or "")[:80], when, where_words(body_pos(data, bot), m.get("pos")), d))


def overview(data, bot, n=4, now=None):
    """(count, the freshest n, the strongest n others) — for `память`."""
    now = time.time() if now is None else now
    _, cur_h = clock(data, bot)
    mems = load(data, bot)
    fresh = sorted(mems, key=lambda m: -float(m.get("t") or 0))[:n]
    ids = {m.get("id") for m in fresh}
    strong = sorted((m for m in mems if m.get("id") not in ids),
                    key=lambda m: -(int(m.get("importance") or 3) * math.sqrt(float(m.get("strength") or 1))
                                    * (0.25 + 0.75 * vivid(m, now, cur_h))))[:n]
    return len(mems), fresh, strong


def where_text(data, bot, words, pos=None, now=None):
    """The soul's «где»: what it remembers itself or was told about it — instead of the residents' shared finds."""
    q = " ".join(str(w) for w in words if not str(w).isdigit() and "=" not in str(w)
                 and str(w).lower() not in ("с", "со", "with"))
    rows = recall(data, bot, q, k=3, near_pos=pos, now=now) if q.strip() else []
    if not rows:
        return "Сам такого не помню, и никто мне об этом не рассказывал."
    return "Помню (своё и рассказанное; могло измениться — проверь на месте): " + "; ".join(
        "№%s %s%s" % (r["id"], r["line"], (", " + r["where"]) if r.get("where") else "") for r in rows)


# ---- the self ----

def self_path(data, bot):
    return os.path.join(brain_dir(data, bot), SELF)


def self_text(data, bot):
    try:
        with open(self_path(data, bot), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def has_self(data, bot):
    return bool(self_text(data, bot))


def write_self(data, bot, text, now=None):
    """The resident rewrites who it is, whole; the previous version goes to self-history.jsonl. Returns its length."""
    now = time.time() if now is None else now
    text = str(text or "").strip().strip("'\"").strip()
    if not text:
        raise ValueError("пусто")
    if len(text) > SELF_MAX:
        raise ValueError("длинно: %d знаков, можно до %d" % (len(text), SELF_MAX))
    old = self_text(data, bot)
    os.makedirs(brain_dir(data, bot), exist_ok=True)
    if old:
        jsonio.append_line(os.path.join(brain_dir(data, bot), SELF_HISTORY),
                           {"t": round(now, 1), "gameDate": clock(data, bot)[0] or None, "text": old})
    jsonio.write_text(self_path(data, bot), text + "\n")
    return len(text)


# ---- the evening ----

def _impressions(data, bot):
    """brain/impressions.json (scene.py): a list of {t, text} (or {"items": […]}); strings taken as they are."""
    rec = _read_json(os.path.join(brain_dir(data, bot), IMPRESSIONS))
    if isinstance(rec, dict):
        rec = rec.get("items") or rec.get("day") or rec.get("impressions") or []
    out = []
    for x in rec if isinstance(rec, list) else []:
        if isinstance(x, dict) and x.get("text"):
            out.append((float(x.get("t") or 0), str(x["text"])))
        elif isinstance(x, str) and x.strip():
            out.append((0.0, x))
    return out


def day_digest(data, bot, since_ts, now=None):
    """The day's material for the evening: what it remembered (or was told, or struck out) since since_ts and what it
    noticed on its way — plain Russian lines in order."""
    fem = female(data, bot)
    rows = []
    for m in load(data, bot, gone=True):
        text = str(m.get("text") or "").strip().rstrip(".")
        src = m.get("source") or OWN
        if float(m.get("t") or 0) >= since_ts:
            if src == OWN:
                rows.append((float(m["t"]), "%s: %s" % (_g(fem, "Запомнил", "Запомнила"), text)))
            else:
                sf = _female_name(data, src)
                rows.append((float(m["t"]), "%s: %s" % (("%s %s" % (src, _g(sf, "рассказал", "рассказала")))
                                                        if sf is not None else "Со слов %s" % src, text)))
        if m.get("goneBy") == OWN and float(m.get("goneAt") or 0) >= since_ts:
            rows.append((float(m["goneAt"]), "%s из памяти: %s%s" % (_g(fem, "Вычеркнул", "Вычеркнула"), text,
                                                                     (" — " + m["goneWhy"]) if m.get("goneWhy") and
                                                                     m["goneWhy"] != "сам вычеркнул" else "")))
    for t, text in _impressions(data, bot):
        if t >= since_ts or t == 0.0:
            rows.append((t, text))
    rows.sort(key=lambda r: r[0])
    return [r[1] for r in rows]
