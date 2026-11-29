"""Whose is what (docs/soul.md «3а. Куда растём», 2; 20.10: «может произойти момент, что кто-то у кого-то что-то
сворует… Все социальные аспекты реального персонажа того времени должны быть покрыты»).

The body knows, as anyone of the place knows, whose a chest, a bed, a house is: a member's home and bed and the chests
in its home (or the ones it claimed) are its own; the village's stores are common to its members; the base is the
player's, and common to those who live there; a player's things are the player's. The code only knows it and says it in
words — taking what is not one's own is the soul's choice (soul-only verbs: handles_social.py; the taking itself and who
saw it: social.py).

owner_of(data, pos, me=None) -> {"kind": own|member|common|player|none, "who", "name", "why", "village", "place", "what"}
  who — the owner's key: a bot's id («13»), a player's «p:Name», a village's «village:3», the base «base», or None.
relation(data, info, me) -> (own | ours | other | none, words) — how it is for the one who looks or takes.
label(data, pos, me) -> «твой» | «Твердислава» | «общий» | «игрока PlayerA» | "" — for the scene's things.

claudebots/ownership.json:
  {"claims": [{"id", "pos", "who", "name", "what", "kind": "container"|"spot", "r", "village", "t", "why"}],
   "common": [{"id", "pos", "village", "who", "name", "what", "t"}]}
How it is known, in order: given to the commons (`отдать в общее`), claimed (`моё`), a member's bed and furniture, the
house it lives in (buildings.json boxes, owner = its id, its home inside), a village's buildings (storehouse, cellar, its
projects) and store records, the base's stores and ground, a member's home point (no box), else nobody's.
"""
import contextlib
import json
import math
import os
import re
import threading
import time

FILE = "ownership.json"
HOME_NEAR = 3              # a container this near a member's home point (no house box known) is in its home
SPOT_R = 3                 # a claimed spot («мой угол») reaches this far
BASE_R = 64                # the base's ground round its spot
VILLAGE_R = 48             # a village's ground round its centre
CONTAINER = re.compile(r"^(chest|labeledchest|trunk|crate|storagevessel|stationarybasket|basket|barrel|groundstorage|"
                       r"toolrack|moldrack|shelf|displaycase|jug|crock|bed-)")
KIND_RU = {"chest": "сундук", "storagevessel": "кувшин", "crate": "ящик", "stationarybasket": "корзина", "trunk": "сундук",
           "labeledchest": "сундук", "pile": "куча", "wall": "вещи у стены", "rack": "стойка", "moldrack": "стойка для форм",
           "basket": "корзина", "barrel": "бочка", "groundstorage": "куча", "shelf": "полка", "bed": "постель"}
FEMININE = ("кровать", "постель", "дверь")
PLAYER = "p:"
VILLAGE = "village:"
BASE = "base"

_LOCK = threading.RLock()
_CACHE = {}


# ---- files ----

def _scene():
    import scene
    return scene


def _cached(path, default=None):
    return _scene()._cached(path, default)


def path(data):
    return os.path.join(data, "claudebots", FILE)


def _empty():
    return {"claims": [], "common": [], "next": 1}


def load(data, fresh=False):
    p = path(data)
    rec = _scene()._read(p, None) if fresh else _cached(p, None)
    rec = dict(rec) if isinstance(rec, dict) else _empty()
    rec.setdefault("claims", [])
    rec.setdefault("common", [])
    rec.setdefault("next", 1)
    return rec


@contextlib.contextmanager
def _locked(data):
    lock = path(data) + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd = None
    with _LOCK:
        for _ in range(100):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(lock) > 10:
                        os.remove(lock)
                        continue
                except OSError:
                    pass
                time.sleep(0.05)
        try:
            yield
        finally:
            if fd is not None:
                os.close(fd)
                try:
                    os.remove(lock)
                except OSError:
                    pass


def _change(data, fn):
    with _locked(data):
        rec = load(data, fresh=True)
        out = fn(rec)
        _scene()._write(path(data), rec)
        _CACHE.clear()
        return out


def _board(data):
    import village
    b = _cached(os.path.join(data, "claudebots", "village.json"), None)
    if not isinstance(b, dict):
        return village.load(data)
    b = dict(b)
    b.setdefault("members", {})
    b.setdefault("villages", [])
    return b


def _boxes(data):
    rows = (_cached(os.path.join(data, "claudebots", "buildings.json"), {}) or {})
    rows = rows.get("boxes") if isinstance(rows, dict) else rows
    return [r for r in rows or [] if isinstance(r, dict) and len(r.get("box") or []) == 6]


def _census(data):
    return _cached(os.path.join(data, "claudebots", "stores.json"), {}) or {}


# ---- cells ----

def cell(pos):
    return [int(math.floor(float(v))) for v in pos[:3]] if pos and len(pos) >= 3 else None


def _same(a, b, slack=0):
    return bool(a and b) and len(a) >= 3 and len(b) >= 3 and all(abs(int(math.floor(float(a[i]))) - int(math.floor(float(b[i]))))
                                                                 <= slack for i in range(3))


def _inside(box, p, pad=0):
    return all(box[i] - pad <= p[i] <= box[i + 3] + pad for i in range(3))


def _bed_at(bed, p, store=None):
    """The bed's cell, or its other half beside it on the same level (a bed is two cells) — not a store standing there."""
    b = cell(bed) if bed and len(bed) >= 3 else None
    if not b:
        return False
    if b == p:
        return True
    return store is None and b[1] == p[1] and abs(b[0] - p[0]) + abs(b[2] - p[2]) == 1


def _vol(box):
    return (box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1)


def key_of(x):
    return "" if x is None else str(x)


def is_player(key):
    return str(key or "").startswith(PLAYER)


def is_bot(key):
    return str(key or "").isdigit()


def census_store(data, pos):
    """(the census's record of the store at pos, when the census saw it) or (None, None)."""
    p = cell(pos)
    if not p:
        return None, None
    for a in _census(data).get("areas") or []:
        for s in a.get("stores") or []:
            if _same(s.get("pos"), p):
                return s, float(s.get("seen") or a.get("t") or 0) or None
    return None, None


def thing_words(data, pos, code=None):
    """What stands at pos, in a word: «сундук», «кувшин», «постель» (the census's kind, the block's code, else «место»)."""
    s, _ = census_store(data, pos)
    if s:
        k = str(s.get("kind") or "")
        if k in KIND_RU:
            return KIND_RU[k]
        code = code or s.get("block")
    c = str(code or "").split(":")[-1]
    if c.startswith("bed-"):
        return "постель"
    for k, w in KIND_RU.items():
        if c.startswith(k):
            return w
    if c:
        try:
            return _scene().ru_name(c, "block")
        except Exception:      # noqa: BLE001
            pass
    return "место"


def _yours(noun):
    n = str(noun or "").split()[0].lower() if noun else ""
    if n in FEMININE or n.endswith(("а", "я")):
        return "твоя"
    if n.endswith(("и", "ы")):
        return "твои"
    if n.endswith(("о", "е")) and n not in ("место",):
        return "твоё"
    return "твоё" if n == "место" else "твой"


# ---- names ----

def _bots(data):
    return _scene().entries(data)


def bot_name(data, bid):
    for e in _bots(data):
        if str(e.get("id")) == str(bid):
            return e.get("name") or str(bid)
    m = (_board(data).get("members") or {}).get(str(bid)) or {}
    return m.get("name") or str(bid)


def female(data, bid):
    for e in _bots(data):
        if str(e.get("id")) == str(bid):
            return bool(e.get("female"))
    return False


def name_of(data, key):
    """An owner's name in words: a bot's, a player's, a village's («деревня «Смоляной Бор»»), the base."""
    key = key_of(key)
    if is_bot(key):
        return bot_name(data, key)
    if is_player(key):
        return key[len(PLAYER):]
    if key.startswith(VILLAGE):
        v = _village(_board(data), key[len(VILLAGE):])
        return "деревня «%s»" % v["name"] if v else "деревня"
    if key == BASE:
        return "база игрока"
    return key


def _village(b, vid):
    for v in b.get("villages") or []:
        if str(v.get("id")) == str(vid):
            return v
    return None


def _village_by_name(b, name):
    n = " ".join(str(name or "").lower().split())
    for v in b.get("villages") or []:
        if " ".join(str(v.get("name") or "").lower().split()) == n:
            return v
    return None


def village_of_member(data, key, b=None):
    """The village id member key lives in, or None."""
    b = b or _board(data)
    m = (b.get("members") or {}).get(key_of(key)) or {}
    vid = m.get("village")
    return vid if vid is not None and _village(b, vid) else None


def base_owner(b):
    """The base's player (its bed's owner), or None."""
    for r in b.get("playerBeds") or []:
        if isinstance(r, dict) and r.get("who"):
            return PLAYER + str(r["who"])
    return None


def lives_at_base(data, key, b=None):
    """A resident of the player's base: on the board, in no village, never left one; or the base's own player."""
    b = b or _board(data)
    key = key_of(key)
    if key == base_owner(b):
        return True
    m = (b.get("members") or {}).get(key)
    if not m or is_player(key):
        return False
    return village_of_member(data, key, b) is None and not m.get("left")


# ---- whose ----

def _info(kind, who, name, why, village=None, place=None, what=None):
    return {"kind": kind, "who": who, "name": name, "why": why, "village": village, "place": place, "what": what}


# How a member's own is known, in words for its owner itself, for a man, for a woman.
HOW = {"home": ("в твоём доме", "в его доме", "в её доме"),
       "bed": ("твоя постель", "его постель", "её постель"),
       "claim": ("ты сам(а) назвал(а) это своим", "он сам назвал это своим", "она сама назвала это своим"),
       "spot": ("твой угол", "его угол", "её угол"),
       "built": ("построено для тебя", "построено для него", "построено для неё"),
       "near": ("у тебя дома", "у него дома", "у неё дома")}


def how_words(data, info, me=None):
    """Why it is the owner's, for the one who asks: «в твоём доме» to the owner, «в её доме» of a woman's."""
    how = info.get("how")
    if how not in HOW:
        return info.get("why") or ""
    if me is not None and key_of(info.get("who")) == key_of(me):
        return HOW[how][0]
    who = key_of(info.get("who"))
    return HOW[how][2 if is_bot(who) and female(data, who) else 1]


def _member_info(data, b, key, how, what=None):
    key = key_of(key)
    vid = village_of_member(data, key, b)
    v = _village(b, vid) if vid is not None else None
    info = _info("player" if is_player(key) else "member", key, name_of(data, key), None, vid,
                 v["name"] if v else None, what)
    info["how"] = how
    info["why"] = how_words(data, info)
    return info


def _common_info(data, b, vid, why, what=None):
    v = _village(b, vid)
    if not v:
        return None
    return _info("common", VILLAGE + str(v["id"]), "деревня «%s»" % v["name"], why, v["id"], v["name"], what)


def _base_info(b, why, what=None):
    return _info("common", BASE, "база игрока", why, None, "база игрока", what)


def _absolute(data, pos):
    p = cell(pos)
    if not p:
        return _info("none", None, None, "не знаю, где это")
    b = _board(data)
    own = load(data)
    members = b.get("members") or {}
    for c in own["common"]:
        if _same(c.get("pos"), p):
            got = _common_info(data, b, c.get("village"), "отдано в общее (%s)" % (c.get("name") or "кем-то"), c.get("what"))
            if got:
                return got
    for c in own["claims"]:
        if c.get("kind") == "spot":
            cp = c.get("pos") or []
            if cp and math.hypot(p[0] - cp[0], p[2] - cp[2]) <= float(c.get("r") or SPOT_R) and abs(p[1] - cp[1]) <= 3:
                return _member_info(data, b, c.get("who"), "spot", c.get("what"))
        elif _same(c.get("pos"), p):
            return _member_info(data, b, c.get("who"), "claim", c.get("what"))
    store, _ = census_store(data, p)
    for key, m in members.items():
        if not isinstance(m, dict):
            continue
        if _bed_at(m.get("bed"), p, store):
            return _member_info(data, b, key, "bed", "постель")
        furn = m.get("furniture") or {}
        for part, word in (("chest", "сундук"), ("table", "стол")):
            if furn.get(part) and _same(furn[part], p):
                return _member_info(data, b, key, "home", word)
    for r in b.get("playerBeds") or []:
        if isinstance(r, dict) and r.get("who") and _bed_at(r.get("pos"), p, store):
            return dict(_info("player", PLAYER + str(r["who"]), str(r["who"]), "его постель", None, None, "постель"), how="bed")
    inside = sorted((bx for bx in _boxes(data) if _inside(bx["box"], p) and bx.get("kind") not in ("road", "path", "takedown",
                                                                                                    "plaza")),
                    key=lambda bx: _vol(bx["box"]))
    for bx in inside:
        owner = key_of(bx.get("owner"))
        vb = _village_by_name(b, bx.get("village"))
        if is_bot(owner):
            m = members.get(owner) or {}
            home, bed = m.get("home"), m.get("bed")
            if (home and _inside(bx["box"], cell(home), 2)) or (bed and _inside(bx["box"], cell(bed), 1)):
                return _member_info(data, b, owner, "home")
            continue                    # its old house: the one who lived there lives elsewhere now
        m = re.match(r"^p(\d+)$", owner)
        if m:
            proj = next((pr for v in b.get("villages") or [] for pr in v.get("projects") or []
                         if str(pr.get("id")) == m.group(1)), None)
            for_ = key_of((proj or {}).get("who") or (proj or {}).get("for") or (proj or {}).get("forWho"))
            if for_ and (is_bot(for_) or is_player(for_)) and for_ in members:
                return _member_info(data, b, for_, "built")
            if vb:
                return _common_info(data, b, vb["id"], "постройка деревни (%s)" % (bx.get("name") or "общая"))
            continue
        if owner in ("база", BASE) or bx.get("village") == "base":
            return _base_info(b, "на базе игрока (%s)" % (bx.get("name") or "постройка"))
        if vb and owner:
            return _common_info(data, b, vb["id"], "постройка деревни (%s)" % (bx.get("name") or owner))
    for key, m in members.items():
        home = (m or {}).get("home") if isinstance(m, dict) else None
        if home and len(home) >= 3 and math.hypot(p[0] - home[0], p[2] - home[2]) <= HOME_NEAR and abs(p[1] - home[1]) <= 3:
            return _member_info(data, b, key, "near")
    for v in b.get("villages") or []:
        for s in v.get("stores") or []:
            if _same(s.get("pos"), p):
                return _common_info(data, b, v["id"], "склад деревни" + (" (%s)" % s["holds"][:40] if s.get("holds") else ""))
    for s in b.get("stores") or []:
        if _same(s.get("pos"), p):
            return _base_info(b, "склад базы")
    spot = b.get("baseSpot")
    if spot and math.hypot(p[0] - spot[0], p[2] - spot[-1]) <= BASE_R:
        return _base_info(b, "на базе игрока")
    for v in b.get("villages") or []:
        c = v.get("center") or []
        if len(c) >= 2 and math.hypot(p[0] - c[0], p[2] - c[-1]) <= VILLAGE_R:
            return _info("none", None, None, "ничьё, в деревне «%s»" % v["name"], v["id"], v["name"])
    return _info("none", None, None, "ничьё")


def owner_of(data, pos, me=None):
    """Whose the thing at pos is: {"kind": own|member|common|player|none, "who", "name", "why", "village", "place", "what"}.
    me — the one asking (a bot's id or «p:Name»): its own is «own»; the commons stay «common» (relation() says whether
    they are its own village's)."""
    info = _commune(data, _absolute(data, pos))
    if me is not None and info.get("who") is not None and key_of(info["who"]) == key_of(me):
        info = dict(info, kind="own")
    return info


def _commune(data, info):
    """In a village where everything is common (commune.py, «Брод» №24): its residents' chests, corners and its ground are
    the village's commons, not someone's; a bed stays its sleeper's, a player's things the player's."""
    try:
        import commune
        kind, vid = info.get("kind"), info.get("village")
        if kind == "common":
            return dict(info, commune=True) if commune.village_on(data, vid) else info
        if kind not in ("member", "none") or info.get("how") == "bed" or is_player(info.get("who")):
            return info
        if not commune.village_on(data, vid):
            return info
        got = _common_info(data, _board(data), vid, "в деревне всё общее", info.get("what"))
        return dict(got, commune=True) if got else info
    except Exception:      # noqa: BLE001 — whose it is, as before, rather than nothing
        return info


def relation(data, info, me):
    """(own | ours | other | none, words) of the thing for member me: «твой», «общий — твоей деревни», «Твердислава»,
    «общее добро деревни «…»», «вещи игрока PlayerA», «ничей»."""
    me = key_of(me)
    kind, who = info.get("kind"), key_of(info.get("who"))
    if kind == "own" or (who and who == me):
        return "own", "твоё"
    if kind == "common":
        b = _board(data)
        if who == BASE:
            if lives_at_base(data, me, b):
                return "ours", "общее, базы, где ты живёшь"
            owner = base_owner(b)
            return "other", "база игрока" + (" " + owner[len(PLAYER):] if owner else "")
        if str(village_of_member(data, me, b)) == str(info.get("village")):
            return "ours", "общее, в деревне всё общее" if info.get("commune") else "общее, твоей деревни"
        return "other", "общее добро %s" % _scene().genitive(info.get("name") or "деревни")
    if kind == "member":
        return "other", _scene().person_gen(info.get("name"))
    if kind == "player":
        return "other", "игрока %s" % info.get("name")
    return "none", "ничей"


def words(data, pos, me, what=None):
    """«Это сундук Твердислава — не твой.», «Это твой сундук.», «Это общий склад твоей деревни.», «Ничей кувшин.»"""
    info = owner_of(data, pos, me)
    noun = what or info.get("what") or thing_words(data, pos)
    rel, w = relation(data, info, me)
    why = how_words(data, info, me)
    if rel == "own":
        return "Это %s %s%s." % (_yours(noun), noun, " (%s)" % why if why and why != "твоя постель" else "")
    if rel == "ours" and info.get("commune"):
        return "Это %s — общее: в деревне всё общее, бери, если нужно для дела, и клади на склад, когда не нужно." % noun
    if rel == "ours":
        return "Это %s — %s." % (noun, w)
    if rel == "other" and info.get("kind") == "common":
        if info.get("who") == BASE:
            return "Это %s на %s — не твоё." % (noun, w.replace("база", "базе", 1))
        return "Это %s %s — общее, но не твоей деревни." % (noun, _scene().genitive(info.get("name") or "деревни"))
    if rel == "other":
        return "Это %s %s — не твоё%s." % (noun, w, " (%s)" % why if why and not why.endswith("постель") else "")
    why = str(info.get("why") or "")
    nobody = {"твой": "ничей", "твоя": "ничья", "твои": "ничьи"}.get(_yours(noun), "ничьё")
    return "%s — %s%s." % (noun[:1].upper() + noun[1:], nobody, " (%s)" % why[7:] if why.startswith("ничьё, ") else "")


def label(data, pos, me):
    """A short word of whose for the scene's things: «твой», «Твердислава», «общий», «игрока PlayerA», "" (nobody's)."""
    try:
        info = owner_of(data, pos, me)
    except Exception:      # noqa: BLE001 — the eyes must never break on this
        return ""
    rel, w = relation(data, info, me)
    if rel == "own":
        return "твоё"
    if rel == "ours":
        return "общее"
    if rel == "other":
        if info.get("kind") == "common":
            return "общее чужой деревни" if info.get("who") != BASE else "база игрока"
        return w
    return ""


def is_container(code):
    return bool(CONTAINER.match(str(code or "").split(":")[-1]))


def nearest_container(data, here, r=3.5, sight=None):
    """The nearest container to here within r: the census's stores, else the eyes' sight. [x, y, z] or None."""
    if not here:
        return None
    best = None
    for a in _census(data).get("areas") or []:
        for s in a.get("stores") or []:
            p = s.get("pos")
            if p and len(p) >= 3:
                d = math.dist([p[0] + 0.5, p[1], p[2] + 0.5], here[:3])
                if d <= r and (best is None or d < best[0]):
                    best = (d, cell(p))
    for s in sight or []:
        if s.get("kind") == "block" and is_container(s.get("what")) and s.get("pos"):
            d = math.dist([s["pos"][0] + 0.5, s["pos"][1], s["pos"][2] + 0.5], here[:3])
            if d <= r and (best is None or d < best[0]):
                best = (d, cell(s["pos"]))
    return best[1] if best else None


# ---- claims ----

def claim(data, key, name, pos, what="", kind="container", why="", r=None):
    """Member key says the thing at pos (or the spot) is its own. (record, None) or (None, why not in words): someone
    else's or the commons cannot be made one's own by saying so."""
    p = cell(pos)
    if not p:
        return None, "не знаю, где это"
    key = key_of(key)
    if _in_commune(data, key):
        return None, "в деревне всё общее — своим здесь ничего не называют: бери, что нужно для дела"
    info = owner_of(data, p, key)
    if info["kind"] == "own":
        return None, "это и так твоё (%s)" % (how_words(data, info, key) or "твоё")
    if info["kind"] in ("member", "player"):
        return None, "это %s, не твоё (%s) — своим не назвать" % (_scene().person_gen(info["name"]) if info["kind"] == "member"
                                                                else "игрока " + str(info["name"]), info.get("why"))
    if info["kind"] == "common":
        return None, "это общее (%s, %s) — своим не назвать; общее делят на сходе" % (info.get("name"), info.get("why"))
    vid = village_of_member(data, key)

    def fn(rec):
        row = {"id": rec["next"], "pos": p, "who": key, "name": name, "what": " ".join(str(what or "").split())[:60] or None,
               "kind": kind, "r": (r or SPOT_R) if kind == "spot" else 0, "village": vid, "t": round(time.time()),
               "why": " ".join(str(why or "").split())[:120]}
        rec["next"] += 1
        rec["claims"].append(row)
        return row
    return _change(data, fn), None


def release(data, key, pos=None, village=None):
    """Claims of member key let go: the one at pos, those in village (an exile), or all. How many."""
    key = key_of(key)

    def fn(rec):
        keep, gone = [], 0
        for c in rec["claims"]:
            hit = key_of(c.get("who")) == key and (pos is None or _same(c.get("pos"), pos)) and (
                village is None or str(c.get("village")) == str(village))
            if hit:
                gone += 1
            else:
                keep.append(c)
        rec["claims"] = keep
        return gone
    return _change(data, fn)


def give_to_common(data, key, name, pos, what=""):
    """Member key gives its own thing at pos to its village's commons. (record, None) or (None, why not)."""
    p = cell(pos)
    if not p:
        return None, "не знаю, где это"
    key = key_of(key)
    if _in_commune(data, key):
        return None, "в деревне и так всё общее — отдавать в общее нечего"
    info = owner_of(data, p, key)
    if info["kind"] != "own":
        rel, w = relation(data, info, key)
        return None, "отдать в общее можно только своё, а это %s" % (w if rel != "none" else "ничьё — общим оно станет, если "
                                                                    "деревня назовёт его своим складом")
    vid = village_of_member(data, key)
    if vid is None:
        return None, "ты не живёшь в деревне — общего, куда отдать, нет"

    def fn(rec):
        rec["claims"] = [c for c in rec["claims"] if not (key_of(c.get("who")) == key and _same(c.get("pos"), p))]
        row = {"id": rec["next"], "pos": p, "village": vid, "who": key, "name": name,
               "what": " ".join(str(what or info.get("what") or thing_words(data, p)).split())[:60], "t": round(time.time())}
        rec["next"] += 1
        rec["common"] = [c for c in rec["common"] if not _same(c.get("pos"), p)] + [row]
        return row
    return _change(data, fn), None


def _in_commune(data, key):
    """Resident key lives in a village where everything is common (commune.py)."""
    try:
        import commune
        return commune.member_vid(data, key) is not None
    except Exception:      # noqa: BLE001
        return False


def claims_of(data, key):
    return [c for c in load(data)["claims"] if key_of(c.get("who")) == key_of(key)]
