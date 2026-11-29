"""The boards of the bots' places: who lives where, who takes itself for what (its calling — words, no roles), what
they do now, their homes and plots, what each place needs.

It lives in the server's data folder as claudebots/village.json, next to the bots' own files. A bot lives in one place
of two kinds:
- the player's base: the player's neighbours (Клод and Аве on the live server) are no villagers. The base's board is
  the top level of the file (needs, plots, stores, targets, style), as it was before there were villages;
- a village: its centre on the map (everything is built round it, in rings) and a board of its own, in "villages".
members[N]["village"] is the id of the bot's village; without it the bot lives at the base. Plot and need numbers are unique over all places.
Bots' brains (small agents through bot.py, Claude sessions through ctl.py) write it, the admin panel shows it on its
"Деревня" tab. Each bot also keeps a diary, claudebots/N/brain/diary.md: who it is, what it knows of places, its plans,
which its agent reads at the start of every turn.

Writes are short and take a lock file, so agents, sessions and the panel can write at the same time.
"""
import contextlib
import math
import os
import re
import time

import jsonio
import woods

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_KEEP = 300
BASE = "база игрока"
NO_PLACE = "без деревни"      # a world with no player base (baseSpot): who lives in no village lives on his own

# A village grows round its centre in rings (blocks from the centre): what goes where, for the bots' brains.
RINGS = [(12, "общий склад, костёр и указатель"), (40, "дома жителей, дверями к центру"),
         (70, "огороды, загоны и мастерские (печь, гончарня, кузня)"), (None, "вырубка, шахта, глина и камень")]
STROLL = 24         # a villager strolls this far round the centre


# ---- no roles (28.11, the owner: «Роли мы сейчас удаляем полностью, роль должна быть условной и ролеплейной, а не
# ограничителем функционала»; 17.11 «ролей нет»). A member may have a «calling» — free words of who it takes itself to be
# («кем себя считает»: «лесоруб, люблю лес»), which its agent may play and the autopilot reads as what it likes to do
# (worklines.liked); it never limits what it may do, see or be offered. The village's head is no role either: an office
# the admin (or the founding) gives — members[k]["elder"] true (is_elder).

# The old roles' names, for the move of old boards only (members[k]["role"] → «calling» words; _migrate_roles).
OLD_ROLES = {"courier": ("связной", "связная"), "steward": ("хозяин двора", "хозяйка двора"),
             "farmer": ("фермер", "фермерша"), "cook": ("повар", "повариха"), "gatherer": ("собиратель", "собирательница"),
             "carpenter": ("плотник", "плотница"), "woodcutter": ("лесоруб", "лесорубка"), "builder": ("строитель", "строительница"),
             "crafter": ("мастер", "мастерица"), "miner": ("шахтёр", "шахтёрка"), "potter": ("гончар", "гончарка"),
             "smith": ("кузнец", "кузнечиха"), "elder": ("староста", "староста")}
CALLING_MAX = 200


def calling(m):
    """The member's own words of who it takes itself to be (roleplay), or "". A record not moved yet (an old role read
    raw, before _migrate_roles) reads as the old role's name."""
    m = m or {}
    own = " ".join(str(m.get("calling") or "").split())[:CALLING_MAX]
    if own or not m.get("role"):
        return own
    return (OLD_ROLES.get(str(m["role"])) or ("",))[0]


def is_elder(m):
    """The member holds the village's office of head (given by the admin, or it founded the village)."""
    return bool((m or {}).get("elder")) or (m or {}).get("role") == "elder"


def _migrate_roles(b, data=None):
    """Old boards: a member's role becomes words of its calling («лесоруб: деревне нужны брёвна»), the role «elder» the
    office «elder»; role, why and since go. Saved with the next change of the board (and by migrate_roles)."""
    fem = None
    moved = 0
    for k, m in (b.get("members") or {}).items():
        if not isinstance(m, dict) or "role" not in m:
            continue
        rid = m.pop("role", None)
        why = " ".join(str(m.pop("why", "") or "").split())
        m.pop("since", None)
        if rid == "elder":
            m["elder"] = True
        if not rid or calling(m):
            moved += 1
            continue
        if fem is None:
            fem = _females(data)
        names = OLD_ROLES.get(rid) or (str(rid), str(rid))
        word = names[1] if fem.get(str(k)) else names[0]
        if why.lower().startswith("назначил админ"):
            why = why[len("назначил админ"):].lstrip(" :—-")
        if why and why.lower().startswith(word.lower()):
            word = ""
        m["calling"] = (word + (": " + why if why and word else why))[:CALLING_MAX]
        moved += 1
    return moved


def _females(data):
    try:
        return {str(e.get("id")): bool(e.get("female"))
                for e in jsonio.read(os.path.join(_dir(data), "bots.json"), {}, kind=dict).get("bots") or []}
    except (TypeError, AttributeError):
        return {}


def migrate_roles(data):
    """Writes the move of the old roles (_migrate_roles) into village.json now; returns how many members moved."""
    raw = jsonio.read(_path(data), None, kind=dict)
    if raw is None:
        return 0
    n = sum(1 for m in (raw.get("members") or {}).values() if isinstance(m, dict) and "role" in m)
    if n:
        _change(data, lambda b: None)
    return n


def bot_female(data, bid):
    """Is bot bid a woman (bots.json «female»)? None when it is no bot (a player's key «p:…») or not known."""
    try:
        for e in jsonio.read(os.path.join(_dir(data), "bots.json"), {}, kind=dict).get("bots") or []:
            if str(e.get("id")) == str(bid):
                return bool(e.get("female"))
    except (TypeError, AttributeError):
        pass
    return None


def _dir(data):
    return os.path.join(data, "claudebots")


def _path(data):
    return os.path.join(_dir(data), "village.json")


@contextlib.contextmanager
def _locked(data):
    lock = os.path.join(_dir(data), "village.lock")
    os.makedirs(_dir(data), exist_ok=True)
    fd = None
    for _ in range(100):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 10:      # left by a crashed writer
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


def load(data):
    b = jsonio.read(_path(data), {}, kind=dict)
    b.setdefault("members", {})
    b.setdefault("needs", [])
    b.setdefault("plots", [])
    b.setdefault("log", [])
    b.setdefault("next", 1)
    b.setdefault("villages", [])
    for v in b["villages"]:
        _fill(v)
    _migrate(b)
    _migrate_roles(b, data)
    return b


def _fill(p):
    p.setdefault("needs", [])
    p.setdefault("plots", [])
    p.setdefault("stores", [])
    p.setdefault("targets", {})
    return p


def _migrate(b):
    """A board from before the villages: the place the admin marked (a zone or a centre) becomes village 1, and every
    bot stays at the base (saved with the next change)."""
    old, c = b.pop("area", None), b.pop("center", None)
    if b["villages"]:
        return
    if c and c.get("pos"):
        pos, name, at = c["pos"], c.get("name"), c.get("at")
    elif old and old.get("area"):
        r = old["area"]
        pos, name, at = [(r[0] + r[2]) // 2, (r[1] + r[3]) // 2], old.get("name"), old.get("at")
    else:
        return
    b["villages"].append(_fill({"id": 1, "name": name or "Деревня", "center": [int(pos[0]), int(pos[-1])],
                                "at": at or round(time.time())}))
    b["nextVillage"] = 2


def _save(data, b):
    # A reader holding village.json open for a moment (the panel, an agent's bot.py) makes Windows refuse the swap
    # (15.10: a road receipt lost to «[WinError 5] Отказано в доступе» — section 24 stood on its check): a few tries.
    jsonio.write(_path(data), b, indent=1, retries=39)


def _change(data, fn):
    """Runs fn(board) under the lock and saves; returns what fn returns."""
    with _locked(data):
        b = load(data)
        res = fn(b)
        _save(data, b)
        return res


# ---- places ----

def village_of(b, vid):
    """The village with this id, or None."""
    if vid is None:
        return None
    return next((v for v in b["villages"] if v["id"] == vid), None)


def _vid(b, m):
    """The village a member lives in (its id), or None: the base (also when its village is gone)."""
    vid = (m or {}).get("village")
    return vid if village_of(b, vid) else None


def place_of(b, bot):
    """The id of the bot's village, or None: it lives at the base."""
    return None if bot is None else _vid(b, b["members"].get(str(bot)))


def _place(b, vid):
    """A place's board: the village's own, or the top level for the base."""
    return village_of(b, vid) or b


def _places(b):
    """Every place's board with its id (None: the base)."""
    return [(None, b)] + [(v["id"], v) for v in b["villages"]]


def _which(b, bot, place):
    """The place an action is for: the bot's own, or (the admin's, bot None) the given one."""
    if bot is not None:
        return place_of(b, bot)
    return place if village_of(b, place) else None


def has_base(b):
    """A player's base in this world (the admin set its spot: baseSpot) — 21.10: in the lab there is none, and the
    panel had everyone outside Липовка «на базе игрока»."""
    return bool((b or {}).get("baseSpot"))


def base_name(b):
    return BASE if has_base(b) else NO_PLACE


def place_name(b, vid):
    v = village_of(b, vid)
    return "деревня «%s»" % v["name"] if v else base_name(b)


def residents(b, vid):
    """The bots living in a place: {bot id: member}. Players who are members (keys "p:Name") are not here — the routine,
    the census of food and the bots' files go by bot ids (players(), people() have them)."""
    return {k: m for k, m in b["members"].items() if is_bot_key(k) and _vid(b, m) == vid}


# ---- players as members (20.10: «чтобы НПС могли организовывать свои деревни и/или встраивать в них игроков,
# если те захотят присоединиться или организовать свою деревню»): a player is a full member of a village, under the key
# "p:<Name>" in members, beside the bots' ids. Only villages have player members (the base is the player's own).

PLAYER = "p:"


def is_player(key):
    return str(key).startswith(PLAYER)


def is_bot_key(key):
    """A bot's key of members ("3"), not a player's ("p:PlayerA")."""
    return str(key).isdigit()


def player_key(name):
    return PLAYER + str(name).strip()


def players(b, vid):
    """The players who are members of village vid: {"p:Name": member}; none at the base."""
    if vid is None or not village_of(b, vid):
        return {}
    return {k: m for k, m in b["members"].items() if is_player(k) and (m or {}).get("village") == vid}


def people(b, vid):
    """Every member of a place, bots and players: {key: member}."""
    out = dict(residents(b, vid))
    out.update(players(b, vid))
    return out


def member_name(b, key, names=None):
    """A member's name in words: the bots.json name, the board's, or the player's own."""
    key = str(key)
    if is_player(key):
        return (b["members"].get(key) or {}).get("name") or key[len(PLAYER):]
    return (names or {}).get(key) or (b["members"].get(key) or {}).get("name") or key


def view(b, bot=None, place=None):
    """One place's board (the bot's own place, or the given one): kind, id, name, centre (villages only), its purpose
    (villages only), its residents, needs, plots, stores, targets, style and log."""
    vid = _which(b, bot, place)
    p, v = _place(b, vid), village_of(b, vid)
    return {"kind": "village" if v else "base", "id": vid, "name": v["name"] if v else base_name(b), "hasBase": has_base(b),
            "center": v["center"] if v else None, "purpose": (v or {}).get("purpose"),
            "members": residents(b, vid), "players": players(b, vid), "founded": (v or {}).get("founded"),
            "requests": open_requests(v), "invites": open_invites(v), "councils": open_councils(v),
            "needs": p["needs"], "plots": p["plots"],
            "stores": p.get("stores") or [], "storesFull": p.get("storesFull"), "targets": p.get("targets") or {}, "style": p.get("style"),
            "wants": p.get("wants") or [], "done": p.get("done") or {}, "stage": p.get("stage"),
            "finds": p.get("finds") or {}, "explored": p.get("explored") or [], "projects": p.get("projects") or [],
            "log": [e for e in b["log"] if e.get("place") == vid]}


# ---- what the residents' scouting found round the place (routine.py: survey at spots on rings round the centre) ----

FIND_KEEP = 8       # places kept per kind of find
FIND_APART = 16     # a find nearer than this to one of its kind already on the board is the same place


SEA = "salt water (sea)"    # a survey's kind of the sea (Survey.cs since 24.11): no «water» to rinse or fill at


def _drop_near(fd, kind, pos, r=FIND_APART):
    """The finds of a kind within r of pos taken off the board's finds dict; how many."""
    lst = fd.get(kind) or []
    keep = [f for f in lst if not (f.get("pos") and math.dist([f["pos"][0], f["pos"][-1]], [pos[0], pos[-1]]) < r)]
    if len(keep) != len(lst):
        fd[kind] = keep
    return len(lst) - len(keep)


def drop_finds(data, vid, kind, pos, r=FIND_APART):
    """A find that is not what the board says (24.11 «Проба» e286: four «water» finds of Зарево were the sea — salt,
    no bowl rinsed there): taken off; how many."""
    return _change(data, lambda b: _drop_near(_place(b, vid).setdefault("finds", {}), kind, pos, r))


def add_finds(data, vid, finds, by):
    """Finds of a scouting trip, [(kind, [x, y, z])] (kind: berry bushes, mushrooms, wild crops, clay, reeds, cattails,
    water, stones, flint, trees <wood>): per kind the places at least FIND_APART apart, the nearest to the centre
    first, up to FIND_KEEP. Returns how many were new."""
    def fn(b):
        pl = _place(b, vid)
        fd = pl.setdefault("finds", {})
        c = (village_of(b, vid) or {}).get("center")
        new = 0
        for kind, pos in finds:
            if kind == SEA:
                _drop_near(fd, "water", pos)        # the sea once written down as «water» (before 24.11, e286)
            lst = fd.setdefault(kind, [])
            if any(math.dist([f["pos"][0], f["pos"][-1]], [pos[0], pos[-1]]) < FIND_APART for f in lst):
                continue
            lst.append({"pos": [int(v) for v in pos], "by": by, "t": round(time.time())})
            new += 1
            if c:
                lst.sort(key=lambda f: math.dist([f["pos"][0], f["pos"][-1]], c))
            del lst[FIND_KEEP:]
        return new
    return _change(data, fn)


def ore_found(data, vid, bot, name, ore, pos, grade, label, ppt, text):
    """A scout's pick reading with an ore the place is after (prospector.reading_found: tin, iron) «Хорошая» or better:
    finds «ore <ore>» — the places, the best first, one a chunk; done «ore-<ore>» — the best of them; a line of the log
    for its people (a community line: whose find). True when it is new or better than what the board had there."""
    def fn(b):
        pl = _place(b, vid)
        rec = {"pos": [int(v) for v in pos], "grade": int(grade), "label": str(label), "ppt": float(ppt), "by": name,
               "bot": bot, "t": round(time.time())}
        lst = pl.setdefault("finds", {}).setdefault("ore " + ore, [])
        same = next((f for f in lst if [int(f["pos"][0]) // 32, int(f["pos"][-1]) // 32] == [rec["pos"][0] // 32,
                                                                                         rec["pos"][-1] // 32]), None)
        if same is not None:
            if (same.get("grade", 0), same.get("ppt", 0)) >= (rec["grade"], rec["ppt"]):
                return False
            lst.remove(same)
        lst.append(rec)
        lst.sort(key=lambda f: (-f.get("grade", 0), -f.get("ppt", 0)))
        del lst[FIND_KEEP:]
        d = pl.setdefault("done", {})
        best = d.get("ore-" + ore)
        if not isinstance(best, dict) or (best.get("grade", 0), best.get("ppt", 0)) < (rec["grade"], rec["ppt"]):
            d["ore-" + ore] = rec
        _clog(b, None if bot is None else str(bot), name, "%s нашёл щупом руду: %s" % (name, text), vid)
        return True
    return _change(data, fn)


def mark_explored(data, vid, spot):
    """A scouting spot (its number on the rings) looked round."""
    def fn(b):
        ex = _place(b, vid).setdefault("explored", [])
        if spot not in ex:
            ex.append(spot)
        return None
    return _change(data, fn)


# ---- what residents hand each other (wants), what the place has done (flags), its stage (routine.py) ----

def post_want(data, bot, name, item, n, why="", site=None):
    """The bot wants n of an item (a code or a part of one) from the others of its place; one want per bot and item
    (posting again sets n). Returns its number. site: {"build": «хижину для Забавы», "at": [x, y, z]} — for which building
    and where it stands (15.11 e142: Забава had hay «по заявке 158» and nobody — she either — knew whom to give it to and
    where the build is: the want said «на кровлю и лежанку» only)."""
    site = _site_of(site)

    def fn(b):
        pl = _place(b, place_of(b, bot))
        ws = pl.setdefault("wants", [])
        w = next((w for w in ws if w["for"] == bot and w["item"] == item), None)
        if w:
            w.update(n=int(n), why=why or w.get("why", ""), at=round(time.time()))
            if site:
                w["site"] = site
            return w["id"]
        wid = b["next"]
        b["next"] += 1
        row = {"id": wid, "item": item, "n": int(n), "for": bot, "name": name, "why": why, "at": round(time.time())}
        if site:
            row["site"] = site
        ws.append(row)
        _log(b, bot, name, "просит: %s ×%s%s" % (item, n, " — " + why if why else ""))
        return wid
    return _change(data, fn)


def _site_of(site):
    """{"build", "at"} cleaned, or None: a name and/or a point of the building a want is for."""
    if not isinstance(site, dict):
        return None
    out = {}
    if site.get("build"):
        out["build"] = str(site["build"])[:60]
    at = site.get("at")
    if isinstance(at, (list, tuple)) and len(at) >= 3:
        try:
            out["at"] = [int(round(float(at[0]))), int(round(float(at[1]))), int(round(float(at[2])))]
        except (TypeError, ValueError):
            pass
    return out or None


def want_site_words(w):
    """«хижина для Забавы, у 47810 61033» of a want's site, or "" (no site written: older wants)."""
    s = (w or {}).get("site") or {}
    at = s.get("at")
    where = "у %d %d" % (at[0], at[2]) if isinstance(at, list) and len(at) >= 3 else ""
    return ", ".join(x for x in (s.get("build") or "", where) if x)


def open_wants(data, bot, board=None):
    """The open wants of the bot's place (its own and its neighbours'), the oldest first: [(want, village id)]."""
    b = board or load(data)
    vid = place_of(b, bot)
    out = []
    for v, pl in _places(b):
        if v != vid:
            continue
        out += [(w, v) for w in pl.get("wants") or [] if not w.get("done") and int(w.get("n") or 0) > 0]
    return sorted(out, key=lambda x: x[0].get("at") or 0)


def settle_want(data, wid, given, by=None, giver=None, receipt=None):
    """Someone gave `given` of what a want asked: it shrinks, and goes when met."""
    def fn(b):
        for vid, pl in _places(b):
            ws = pl.get("wants") or []
            w = next((w for w in ws if w["id"] == wid), None)
            if w is None:
                continue
            if receipt and receipt in w.get("receipts", []):
                return False
            actual = min(w["n"], max(0, int(given)))
            if actual <= 0:
                return False
            if receipt:
                w["receipts"] = (w.get("receipts", []) + [receipt])[-32:]
            w["n"] -= actual
            if w["n"] <= 0:
                ws.remove(w)
            if by:
                _log(b, giver, by, "дал %s: %s ×%s" % (w.get("name") or w["for"], w["item"], actual), vid)
            return None
        return "no want %s" % wid
    return _change(data, fn)


CARRY_TTL = 20 * 60         # a resident who set out to carry a want is its carrier this long (each give renews it)


def want_carrier(w, now=None):
    """{"bot", "name", "at"} of the one carrying this want now, or None (none, or gone stale)."""
    c = (w or {}).get("carrier")
    now = time.time() if now is None else now
    if isinstance(c, dict) and now - float(c.get("at") or 0) < CARRY_TTL:
        return c
    return None


def want_matches(w, code):
    """The want's thing and a code or a word of a give (=stick, log-placed-oak-ud, flint) are the same thing."""
    item = str((w or {}).get("item") or "").strip().lstrip("=")
    code = str(code or "").strip().lstrip("=").split(":")[-1]
    if not item or not code:
        return False
    return code == item or code.startswith(item + "-") or item.startswith(code + "-")


def want_for(data, to, codes, board=None):
    """The open want of resident `to` that a give of these codes meets (the oldest), or None."""
    for w, _vid in open_wants(data, to, board):
        if str(w.get("for")) == str(to) and any(want_matches(w, c) for c in codes):
            return w
    return None


def claim_want(data, wid, bot, name):
    """`bot` carries want wid (one carrier and one destination, 16.11 «Проба» e155/e161: Гостомысл and Путята each brought
    Забава sixteen sticks for one want, Лука and Ярополк asked each other who brings the sticks). Returns the carrier now:
    another's fresh claim stays (and is returned), else it is `bot`'s."""
    res = {}

    def fn(b):
        for _vid, pl in _places(b):
            w = next((w for w in pl.get("wants") or [] if w["id"] == wid), None)
            if w is None:
                continue
            c = want_carrier(w)
            if c and str(c.get("bot")) != str(bot):
                res["c"] = dict(c)
                return False
            w["carrier"] = {"bot": bot, "name": name, "at": round(time.time())}
            res["c"] = dict(w["carrier"])
            return None
        return False
    _change(data, fn)
    return res.get("c")


def drop_carrier(data, bot, since=None):
    """`bot`'s give failed (nothing in its bag, the receiver gone): the wants it carries are nobody's again at once, not
    for CARRY_TTL (17.11 review of e155: the claim is made before the give is sent). `since`: only claims made at or after
    that time. Returns how many it let go."""
    res = {"n": 0}

    def fn(b):
        for _vid, pl in _places(b):
            for w in pl.get("wants") or []:
                c = w.get("carrier")
                if isinstance(c, dict) and str(c.get("bot")) == str(bot) \
                        and (since is None or float(c.get("at") or 0) >= since - 1):
                    w.pop("carrier", None)
                    res["n"] += 1
        return None if res["n"] else False
    _change(data, fn)
    return res["n"]


def drop_want(data, bot, item):
    def fn(b):
        pl = _place(b, place_of(b, bot))
        pl["wants"] = [w for w in pl.get("wants") or [] if not (w["for"] == bot and w["item"] == item)]
        return None
    return _change(data, fn)


def set_done(data, vid, key, value=True, by=None, text=None):
    """A flag of what the place has done (a campfire at the centre: its position), or None to clear it."""
    def fn(b):
        pl = _place(b, vid)
        d = pl.setdefault("done", {})
        if value is None:
            d.pop(key, None)
        else:
            d[key] = value
        if text:
            _log(b, None, by or "распорядок", text, vid)
        return None
    return _change(data, fn)


def spawn_for(b, bot):
    """Where the bot comes back after a death: by its village's centre ([x, None, z]: the ground there), or for a
    neighbour at the base by its home there, else by the base's spot (baseSpot, set by the admin). None: not known."""
    v = village_of(b, place_of(b, bot))
    if v and v.get("spot"):                 # the point its elder laid where they stood (lay_point): that floor
        return [int(c) for c in v["spot"]]
    if v:
        return [v["center"][0], None, v["center"][1]]
    h = (b["members"].get(str(bot)) or {}).get("home")
    if h:
        return [int(h[0]), int(h[1]), int(h[2])]
    s = b.get("baseSpot")
    return [int(s[0]), int(s[1]), int(s[2])] if s else None


def note_spawn(data, bot, pos, entity):
    """The spawn point set on the bot's body (the body's entity id: a new body needs it again)."""
    def fn(b):
        m = b["members"].setdefault(str(bot), {})
        m["spawn"] = {"pos": pos, "entity": entity, "at": round(time.time())}
        return None
    return _change(data, fn)


def set_stage(data, vid, n, text):
    def fn(b):
        pl = _place(b, vid)
        if pl.get("stage") == n:
            return False
        pl["stage"] = n
        _log(b, None, "деревня", text, vid)
        return True
    return _change(data, fn)


def _log(b, bot, name, text, place="bot"):
    """A line of the log, in the bot's own place unless another (an id, None: the base) is given."""
    if place == "bot":
        place = place_of(b, bot)
    e = {"t": round(time.time(), 1), "bot": bot, "name": name, "text": text}
    if place is not None:
        e["place"] = place
    b["log"].append(e)
    del b["log"][:-LOG_KEEP]


def log_line(data, bot, name, text):
    """A line of the bot's place's log (the panel's «Поселения»), under the board's lock (halfbuilt.py: what was decided
    about a leftover building)."""
    return _change(data, lambda b: _log(b, bot, name, text))


def _member(b, bot, name):
    m = b["members"].setdefault(str(bot), {})
    if name:
        m["name"] = name
    return m


# ---- villages ----

def new_village(data, name, pos, by="админ", purpose=None, aims=None):
    """A new village with its centre at pos ([x, z]) and, given, the purpose it is founded for (set_purpose); returns
    its id."""
    return _change(data, lambda b: _new_village(b, name, pos, by, purpose, aims)["id"])


def _new_village(b, name, pos, by, purpose=None, aims=None):
    """A new village on board b (under the caller's lock); returns it."""
    vid = max([b.get("nextVillage", 1)] + [v["id"] + 1 for v in b["villages"]])
    b["nextVillage"] = vid + 1
    x, z = int(pos[0]), int(pos[-1])
    nm = (name or "").strip() or "Деревня %s" % vid
    v = _fill({"id": vid, "name": nm, "center": [x, z], "at": round(time.time())})
    b["villages"].append(v)
    _log(b, None, by, "основана деревня «%s», центр %s %s" % (nm, x, z), vid)
    if (purpose or "").strip():
        _purpose(b, v, purpose, aims, by)
    return v


# ---- a village's purpose: why it was founded (12.10: «у каждой деревни должна быть базовая фоновая цель, из-за
# которой она была сформирована; записывать при создании»). The agents read it in every turn (purpose_line), the overseer
# judges the village by it, its aims say what is measured. villages[].purpose = {"text", "aims": [...], "set": t, "by"}.

AIMS = {    # aim: (its Russian name, what is measured for it, how a resident serves it — a few words each)
    "mechanics": ("механики игры", "освоенные ремёсла и приказы", "когда дел нет — пробуй новое ремесло, неудачу — в дневник"),
    "efficiency": ("эффективность", "ходьба, ходки на склад, места в сумке",
                   "носи больше за раз, меньше ходи — сумки побольше (gear)"),
    "growth": ("рост", "постройки и этапы", "строй по заказам доски"),
    "food": ("сытость", "еда в запасе, ужины", "еды впрок, ужин вместе"),
    "life": ("жизнь", "разговоры и отношения", "говори с соседями, живи, как тебе по душе"),
    "trade": ("торговля", "сделки и обмен", "лишнее — на обмен"),
}
AIM_WORDS = (("эффектив", "efficiency"), ("механик", "mechanics"), ("ремесл", "mechanics"), ("рост", "growth"),
             ("развит", "growth"), ("стро", "growth"), ("сыт", "food"), ("еда", "food"), ("еды", "food"),
             ("жизн", "life"), ("ролеплей", "life"), ("общени", "life"), ("торг", "trade"), ("обмен", "trade"))


def aims_of(value):
    """Aims from a list or a comma line of words (efficiency, «эффективность», …); unknown words are left out."""
    words = value if isinstance(value, (list, tuple)) else re.split(r"[,;\s]+", str(value or ""))
    out = []
    for w in words:
        w = str(w).strip().lower().replace("ё", "е")
        aim = w if w in AIMS else next((a for stem, a in AIM_WORDS if w.startswith(stem)), None)
        if aim and aim not in out:
            out.append(aim)
    return out


def guess_aims(text):
    """The aims a purpose's words name («проверка всех механик игры и эффективность…» → mechanics, efficiency)."""
    t = str(text or "").lower().replace("ё", "е")
    out = []
    for stem, aim in AIM_WORDS:
        if re.search(r"(?<![а-яa-z])" + stem, t) and aim not in out:
            out.append(aim)
    return out


def _purpose(b, v, text, aims, by):
    """Writes a purpose into village v of board b (under the caller's lock) and logs it."""
    old = v.get("purpose") or {}
    text = " ".join(str(text if text is not None else old.get("text") or "").split())
    if aims is None:
        got = old.get("aims") or guess_aims(text)
    else:
        got = aims_of(aims)
    v["purpose"] = {"text": text, "aims": got, "set": round(time.time()), "by": by or "админ"}
    _log(b, None, by or "админ", "цель деревни «%s»: %s%s" % (v["name"], text or "—",
                                                            " (меряем: %s)" % ", ".join(AIMS[a][0] for a in got) if got else ""), v["id"])


def set_purpose(data, vid, text, aims=None, by="админ"):
    """Sets the purpose of village vid: text (None keeps the old one), aims (a list or a comma line; None keeps the old
    ones, or guesses them from the text). None, or what went wrong."""
    def fn(b):
        v = village_of(b, vid)
        if not v:
            return "нет деревни %s (цель бывает только у деревни, не у базы игрока)" % vid
        if not " ".join(str(text if text is not None else (v.get("purpose") or {}).get("text") or "").split()):
            return "пустая цель: напишите, зачем деревня (village purpose '<текст>')"
        if aims is not None and not aims_of(aims):
            return "не знаю таких мерок: %s (есть: %s)" % (aims, ", ".join(AIMS))
        _purpose(b, v, text, aims, by)
        return None
    return _change(data, fn)


def purpose_text(p):
    """A purpose as text: «…» (меряем: эффективность — ходьба, …; …)."""
    if not p or not p.get("text"):
        return ""
    aims = [a for a in p.get("aims") or [] if a in AIMS]
    return p["text"].rstrip(".") + (" (меряем: %s)" % "; ".join("%s — %s" % AIMS[a][:2] for a in aims) if aims else "")


def purpose_line(data, bot, board=None, gap=""):
    """The purpose of the bot's village as one line for its agent's turn; "" at the player's base or with none set. gap:
    the garden's seed gap line, added at the end (villageline.purpose_line asks seedwork for it)."""
    b = board if board is not None and "villages" in board and "members" in board else load(data)
    v = village_of(b, place_of(b, bot))
    p = (v or {}).get("purpose")
    if not v or not p or not p.get("text"):
        return ""
    aims = [a for a in p.get("aims") or [] if a in AIMS]
    how = "; ".join(AIMS[a][2] for a in aims)
    return "Цель деревни «%s» (ради неё её основали): %s.%s%s%s" % (v["name"], purpose_text(p), (" Как служить: %s." % how) if how else "",
                                                                   water_fact(purpose_text(p)), gap)


# The game's farmland (1.22 BlockEntitySoilNutrition, BlockWateringCan): rain wets the beds under the sky, fresh water in the
# same layer up to 4 blocks; only a watering can waters. A purpose «вода для грядок» read as «a bucket first» (e15, 12.11
# «Проба»: Лука set off for a copper saw — planks — a bucket, the copper age away).
WATER_FACT = (" (В игре грядку под открытым небом мочит дождь, а вода в том же слое — до 4 блоков; носить воду не "
              "обязательно, поливает только лейка — help полив.)")


def water_fact(text):
    """WATER_FACT when a purpose speaks of water or watering for the beds, else ''."""
    t = str(text or "").lower()
    return WATER_FACT if re.search(r"вод|полив|влаг", t) and re.search(r"гряд|огород|ферм|поле|посев|сад", t) else ""


def set_center(data, vid, pos, by="админ"):
    """Moves a village's centre to pos ([x, z])."""
    def fn(b):
        v = village_of(b, vid)
        if not v:
            return "нет деревни %s" % vid
        v["center"] = [int(pos[0]), int(pos[-1])]
        v.pop("spot", None)                 # the elder's point was by the old centre: the residents come back on the ground here
        _log(b, None, by, "центр деревни «%s» теперь %s %s" % (v["name"], v["center"][0], v["center"][1]), vid)
        return None
    return _change(data, fn)


def rename_village(data, vid, name, by="админ"):
    def fn(b):
        v = village_of(b, vid)
        if not v:
            return "нет деревни %s" % vid
        if not (name or "").strip():
            return "пустое название"
        _log(b, None, by, "деревня «%s» теперь «%s»" % (v["name"], name.strip()), vid)
        v["name"] = name.strip()
        return None
    return _change(data, fn)


def remove_village(data, vid, by="админ"):
    """Takes a village with nobody living in it off the board (its needs, plots and stores with it)."""
    def fn(b):
        v = village_of(b, vid)
        if not v:
            return "нет деревни %s" % vid
        # Not living in it any more (13.11 «Проба»: «не могу удалить свою деревню, хотя удалил уже всех своих
        # НПС» — Борислав, Велена, Захар, Беляна were deleted from the world but stayed members, and he was its elder):
        # bots gone from bots.json leave the board, a player member (its elder too) just leaves the village.
        alive = bot_names(data)
        leave = [k for k, m in b["members"].items() if _vid(b, m) == vid
                 and (str(k).startswith("p:") or (alive and is_bot_key(k) and str(k) not in alive))]
        who = [m.get("name") or k for k, m in residents(b, vid).items() if k not in leave]
        if who:
            return "в ней живут %s — сначала переселите их" % ", ".join(who)
        gone = [b["members"].pop(k).get("name") or k for k in leave]
        b["villages"].remove(v)
        if gone:
            _log(b, None, by, "из деревни «%s» вышли: %s" % (v["name"], ", ".join(gone)), None)
        _log(b, None, by, "деревня «%s» убрана с доски" % v["name"], None)
        return None
    return _change(data, fn)


def join(data, bot, name, vid, by=None):
    """The bot moves to a village (vid) or to the player's base (None). Its plot stays with the place it was taken in."""
    def fn(b):
        if vid is not None and not village_of(b, vid):
            return "нет деревни %s" % vid
        m = _member(b, bot, name)
        old = _vid(b, m)
        if old == vid and (vid is not None or "village" not in m):
            return None
        if vid is None:
            m.pop("village", None)
        else:
            m["village"] = vid
            m.pop("left", None)
        m.pop("plot", None)
        text = "живёт: %s" % place_name(b, vid) if old is None and vid is not None \
            else "переселяется: %s → %s" % (place_name(b, old), place_name(b, vid))
        _log(b, bot, name, text + (" (%s)" % by if by else ""), vid)
        return None
    return _change(data, fn)


def stroll_zone(b, vid):
    """The yard a villager strolls in ([x1, z1, x2, z2] round the village's centre), or None."""
    v = village_of(b, vid)
    if not v:
        return None
    x, z = v["center"]
    return [x - STROLL, z - STROLL, x + STROLL, z + STROLL]


def place_line(b, vid):
    """Where a bot lives, as a line for its brain."""
    v = village_of(b, vid)
    if not v:
        return ("Живёшь на базе игрока — это не деревня: здесь его дом и хозяйство, ты сосед и помощник. "
                "Склады, нужды и участки — общие с другими соседями на базе.")
    x, z = v["center"]
    rings, r0 = [], 0
    for r, what in RINGS:
        rings.append("%s — %s" % ("до %s" % r if r0 == 0 else "%s–%s" % (r0, r) if r else "дальше %s" % r0, what))
        r0 = r or r0
    return ("Живёшь в деревне «%s»: центр x %s, z %s (go center). Деревня растёт кольцами вокруг центра, в блоках от него: "
            "%s. Дороги ведут от центра к постройкам." % (v["name"], x, z, "; ".join(rings)))


# ---- the community: villages are founded, joined and left (docs/soul.md «Деревня и сход — община») ----
# 20.10: «Итогом я хотел бы, чтобы НПС могли организовывать свои деревни и/или встраивать в них игроков, если те
# захотят присоединиться или организовать свою деревню.» A village is those who chose to live together, residents and
# players; nobody is assigned to one. The code keeps the record and refuses only what cannot be (no place, too near another
# village, a village asleep); whom to take in, what the council decides — the residents' own souls.
#
# villages[]: "founded" {"by": name, "who": key, "t", "why"}; "requests" [{"n", "who": key, "name", "why", "t", "by"}] — to
# live there, open until a member answers; "invites" [{"n", "who", "name", "why", "t", "by": name, "byWho": key}] — a
# member's call; "councils" [{"n", "topic", "by", "byWho", "t", "opinions": {key: {"stand": за|против|не знаю, "why",
# "name", "t"}}, "decided": t, "outcome", "decidedBy", "dropped": t}]. members[key]: "joined" t, "joinWhy", "joinBy" (who
# took it in); "left" {"village", "name", "t", "why"} — it lives in no village now (the rest of the code still counts a
# bot without a village at the player's base). Community lines of the log carry "kind": "community", "who" (whose act) and
# "for" (whom it concerns): news_for() gives them to a member.

FOUND_APART = 2 * RINGS[2][0]   # two villages' centres no nearer: each grows its workshops' ring out to 70 blocks
ASK_TTL = 7 * 86400             # a request or an invitation nobody answered goes after a week
COUNCILS_KEEP = 20              # decided and dropped council topics kept on the board
STANDS = {"за": "за", "да": "за", "for": "за", "против": "против", "нет": "против", "against": "против",
          "воздержусь": "не знаю", "воздерживаюсь": "не знаю", "незнаю": "не знаю", "не знаю": "не знаю",
          "не_знаю": "не знаю", "abstain": "не знаю"}


def _norm(s):
    return " ".join(str(s or "").lower().replace("ё", "е").split())


def village_named(b, word):
    """The village called so — its name, a beginning of it only one village has, or its number — or None."""
    w = _norm(word)
    if not w:
        return None
    if w.isdigit():
        return village_of(b, int(w))
    exact = [v for v in b["villages"] if _norm(v["name"]) == w]
    if exact:
        return exact[0]
    starts = [v for v in b["villages"] if _norm(v["name"]).startswith(w)]
    return starts[0] if len(starts) == 1 else None


def _clog(b, who, name, text, vid, for_=None):
    """A community line of the log: whose act (a member's key), in which village, whom it concerns."""
    e = {"t": round(time.time(), 1), "bot": int(who) if who is not None and is_bot_key(who) else None, "name": name,
         "text": text, "kind": "community", "who": None if who is None else str(who)}
    if vid is not None:
        e["place"] = vid
    if for_:
        e["for"] = str(for_)
    b["log"].append(e)
    del b["log"][:-LOG_KEEP]


def _fresh(rows):
    now = time.time()
    return [r for r in rows or [] if now - float(r.get("t") or now) < ASK_TTL]


def open_requests(v):
    """Who asks to live in village v (not answered yet)."""
    return _fresh((v or {}).get("requests"))


def open_invites(v):
    """Whom the members of village v called to live there (not come yet)."""
    return _fresh((v or {}).get("invites"))


def open_councils(v):
    """The council's topics of village v not decided nor dropped."""
    return [c for c in (v or {}).get("councils") or [] if not c.get("decided") and not c.get("dropped")]


def _prune(v):
    for k in ("requests", "invites"):
        if v.get(k):
            v[k] = _fresh(v[k])


def home_village(b, key):
    """The village member key lives in (the village's record), or None."""
    return village_of(b, _vid(b, b["members"].get(str(key))))


def _asleep(data, vid):
    """The admin switched the village off (claudebots/life.json): a bot coming to live there would leave the world at once."""
    places = jsonio.read(os.path.join(_dir(data), "life.json"), {}, kind=dict).get("places") or {}
    rec = places.get(str(vid)) if isinstance(places, dict) else None
    return isinstance(rec, dict) and rec.get("on") is False


def _move(b, key, name, v, why, by=None):
    """Member key comes to live in village v (from its old one, the base or nowhere). Its plot stays with the old place,
    its home and bed stay its own; its requests anywhere and the invitations to it here are settled. Returns the old
    village's id (None: the base or none)."""
    key = str(key)
    m = b["members"].setdefault(key, {})
    if name:
        m["name"] = name
    if is_player(key):
        m["player"] = True
    old = _vid(b, m)
    m["village"] = v["id"]
    m.pop("plot", None)
    m.pop("left", None)
    m.update(joined=round(time.time()), joinWhy=why or "", joinBy=by or name)
    for o in b["villages"]:
        if o.get("requests"):
            o["requests"] = [r for r in o["requests"] if r.get("who") != key]
    if v.get("invites"):
        v["invites"] = [r for r in v["invites"] if r.get("who") != key]
    return old


def _moved(b, actor, aname, key, name, v, old, text):
    """The log of a move of member key (by actor's act): the new village's line, and the old one's when it left one."""
    _clog(b, actor, aname, text, v["id"], for_=key)
    ov = village_of(b, old)
    if ov and ov is not v:
        _clog(b, key, name, "%s уходит из «%s» жить в «%s»" % (name, ov["name"], v["name"]), old)


def _writ(by, who):
    """« (записал(а) Ждана)» when a resident wrote another's word (a player's), else ""."""
    return " (записал(а) %s)" % by if by and by != who else ""


def found(data, name, pos, why, key, who, by=None):
    """A village founded by member key (a bot's id or "p:Name", its name who) at pos ([x, z] or [x, y, z]), named name, for
    why; the founder is its first member (leaving its old village). by: the resident who wrote it for a player. Returns
    (village id, None) or (None, the reason in words)."""
    name = " ".join(str(name or "").split())
    if not name:
        return None, "как назвать деревню? деревня основать '<имя>' здесь '<зачем>'"
    if not pos or len(pos) < 2:
        return None, "не знаю, где основать: ни здесь (тело не в мире?), ни pos=, ни at="
    x, z = int(round(float(pos[0]))), int(round(float(pos[-1])))

    def fn(b):
        if any(_norm(v["name"]) == _norm(name) for v in b["villages"]):
            return None, "деревня «%s» уже есть — назови свою иначе" % name
        for v in b["villages"]:
            d = math.dist([x, z], v["center"])
            if d < FOUND_APART:
                return None, ("слишком близко к деревне «%s» (до её середины шагов %d) — новую основывают не ближе %d "
                              "шагов от чужой середины" % (v["name"], round(d), FOUND_APART))
        s = b.get("baseSpot")
        if s and math.dist([x, z], [s[0], s[-1]]) < FOUND_APART:
            return None, "здесь база игрока, его хозяйство — деревню основывают не ближе %d шагов от неё" % FOUND_APART
        v = _new_village(b, name, [x, z], who, purpose=why, aims=None)
        v["founded"] = {"by": who, "who": str(key), "t": round(time.time()), "why": " ".join(str(why or "").split())}
        if by and by != who:
            v["founded"]["writ"] = by
        old = _move(b, key, who, v, "основатель" + (": " + why if why else ""), by=by or who)
        _moved(b, key, who, key, who, v, old, "%s основывает деревню «%s»%s%s" % (who, name, ": " + why if why else "",
                                                                                  _writ(by, who)))
        return v["id"], None
    return _change(data, fn)


def ask_join(data, key, name, vid, why, by=None):
    """key asks to live in village vid. It comes at once when called there (an open invitation) or when nobody lives
    there; else its request waits for a member's answer. Returns (state, text): "joined" | "asked" | "already", or None
    and the reason in words."""
    why = " ".join(str(why or "").split())
    key = str(key)

    def fn(b):
        v = village_of(b, vid)
        if not v:
            return None, "нет такой деревни"
        if _vid(b, b["members"].get(key)) == vid:
            return "already", "%s уже живёт в «%s»" % (name, v["name"])
        if is_bot_key(key) and _asleep(data, vid):
            return None, "деревня «%s» сейчас спит (её выключил админ) — переселиться туда нельзя, пока её не включат" % v["name"]
        _prune(v)
        inv = next((r for r in v.get("invites") or [] if r.get("who") == key), None)
        if inv or not people(b, vid):
            old = _move(b, key, name, v, why, by=inv["by"] if inv else name)
            _moved(b, key, name, key, name, v, old, "%s вступает в деревню «%s»%s%s%s" % (
                name, v["name"], " по зову: звал(а) %s" % inv["by"] if inv else " (там никого не было)",
                ": " + why if why else "", _writ(by, name)))
            return "joined", "%s теперь живёт в деревне «%s»%s" % (name, v["name"], " — звал(а) %s" % inv["by"] if inv else "")
        reqs = v.setdefault("requests", [])
        r = next((r for r in reqs if r.get("who") == key), None)
        if r:
            r.update(why=why or r.get("why", ""), t=round(time.time()), by=by or name)
        else:
            r = {"n": b["next"], "who": key, "name": name, "why": why, "t": round(time.time()), "by": by or name}
            b["next"] += 1
            reqs.append(r)
        _clog(b, key, name, "%s просится жить в деревню «%s»%s%s" % (name, v["name"], ": " + why if why else "",
                                                                    _writ(by, name)), vid)
        who = [member_name(b, k) for k in people(b, vid)]
        return "asked", "просьба №%s записана: жители «%s» (%s) решат сами — принять или нет" % (r["n"], v["name"], ", ".join(who))
    return _change(data, fn)


def accept(data, key, name, cand, cname, why="", by=None):
    """A member (key) takes cand into its village: cand asked (a request), or cand is a player who said so in words to
    the resident writing it. A resident who did not ask is not moved — it decides itself. Returns (state, text)."""
    key, cand = str(key), str(cand)

    def fn(b):
        v = home_village(b, key)
        if not v:
            return None, "%s не живёт ни в какой деревне — принимать некуда" % name
        if _vid(b, b["members"].get(cand)) == v["id"]:
            return "already", "%s уже живёт в «%s»" % (cname, v["name"])
        _prune(v)
        req = next((r for r in v.get("requests") or [] if r.get("who") == cand), None)
        if not req and not is_player(cand):
            return None, ("%s не просится в «%s» — житель решает сам; позвать: деревня позвать %s '<зачем>'"
                          % (cname, v["name"], cname))
        if is_bot_key(cand) and _asleep(data, v["id"]):
            return None, "деревня «%s» сейчас спит (её выключил админ) — переселиться туда нельзя" % v["name"]
        old = _move(b, cand, cname, v, (req or {}).get("why") or why, by=name)
        _moved(b, key, name, cand, cname, v, old, "%s принимает %s в деревню «%s»%s%s" % (
            name, cname, v["name"], ": " + why if why else "", _writ(by, name)))
        return "joined", "%s теперь живёт в деревне «%s» (принял(а) %s)" % (cname, v["name"], name)
    return _change(data, fn)


def refuse(data, key, name, cand, cname, why="", by=None):
    """A member (key) answers no to cand's request to live in its village. Returns (state, text)."""
    key, cand = str(key), str(cand)

    def fn(b):
        v = home_village(b, key)
        if not v:
            return None, "%s не живёт ни в какой деревне" % name
        req = next((r for r in v.get("requests") or [] if r.get("who") == cand), None)
        if not req:
            return None, "%s не просится в «%s»" % (cname, v["name"])
        v["requests"].remove(req)
        _clog(b, key, name, "%s отказывает %s жить в «%s»%s" % (name, cname, v["name"], ": " + why if why else ""),
              v["id"], for_=cand)
        return "refused", "отказано: %s в «%s» не живёт%s" % (cname, v["name"], " — " + why if why else "")
    return _change(data, fn)


def invite(data, key, name, cand, cname, why="", by=None):
    """A member (key) calls cand to live in its village. When cand already asked there, it comes at once. Returns (state,
    text): "joined" | "invited" | "already", or None and why not."""
    key, cand = str(key), str(cand)
    why = " ".join(str(why or "").split())

    def fn(b):
        v = home_village(b, key)
        if not v:
            return None, "%s не живёт ни в какой деревне — звать некуда (своя: деревня основать …)" % name
        if _vid(b, b["members"].get(cand)) == v["id"]:
            return "already", "%s уже живёт в «%s»" % (cname, v["name"])
        _prune(v)
        req = next((r for r in v.get("requests") or [] if r.get("who") == cand), None)
        if req:
            if is_bot_key(cand) and _asleep(data, v["id"]):
                return None, "деревня «%s» сейчас спит (её выключил админ)" % v["name"]
            old = _move(b, cand, cname, v, req.get("why") or why, by=name)
            _moved(b, key, name, cand, cname, v, old, "%s зовёт %s, и просьба с зовом сошлись — %s живёт в «%s»%s" % (
                name, cname, cname, v["name"], _writ(by, name)))
            return "joined", "%s и сам(а) просился — теперь живёт в «%s»" % (cname, v["name"])
        invs = v.setdefault("invites", [])
        r = next((r for r in invs if r.get("who") == cand), None)
        if r:
            r.update(why=why or r.get("why", ""), t=round(time.time()), by=name, byWho=key)
        else:
            r = {"n": b["next"], "who": cand, "name": cname, "why": why, "t": round(time.time()), "by": name, "byWho": key}
            b["next"] += 1
            invs.append(r)
        _clog(b, key, name, "%s зовёт %s жить в «%s»%s" % (name, cname, v["name"], ": " + why if why else ""), v["id"],
              for_=cand)
        if is_player(cand):
            return "invited", ("зов №%s записан. Игрок доску не видит — %s узнает о зове, только если ему сказать; согласится — "
                               "деревня принять %s" % (r["n"], cname, cname))
        return "invited", "зов №%s записан: %s решит сам(а) — придёт (деревня вступить %s) или нет" % (r["n"], cname, v["name"])
    return _change(data, fn)


def leave(data, key, name, why="", drop_home=False, by=None):
    """Member key leaves its village: it lives in no village now. Its home, bed and chest stay its own unless drop_home.
    Returns (state, text)."""
    key = str(key)
    why = " ".join(str(why or "").split())

    def fn(b):
        m = b["members"].get(key)
        v = home_village(b, key)
        if not v:
            return None, "%s и так не живёт ни в какой деревне" % name
        m.pop("village", None)
        m.pop("plot", None)
        m["left"] = {"village": v["id"], "name": v["name"], "t": round(time.time()), "why": why}
        if drop_home:
            m["home"] = None
            m.pop("bed", None)
            m.pop("furniture", None)
        _prune(v)
        if v.get("invites"):
            v["invites"] = [r for r in v["invites"] if r.get("who") != key]
        _clog(b, key, name, "%s уходит из деревни «%s»%s%s" % (name, v["name"], ": " + why if why else "",
                                                             "; дом оставляет" if drop_home else ""), v["id"], for_=key)
        left = [member_name(b, k) for k in people(b, v["id"])]
        return "left", "%s больше не живёт в «%s»%s; %s" % (
            name, v["name"], " (дом оставлен — он ничей)" if drop_home else " (дом остаётся за тобой)",
            "там живут: " + ", ".join(left) if left else "там теперь никого")
    return _change(data, fn)


# ---- the dead (permadeath, 21.11: permadeath.py, docs/permadeath-survival-audit.md P0-1, §8.3): a resident dead for good
# leaves the members — every list of the living (the routine, the food census, the builds' «builder», the panel's «Живут»)
# goes by them — and its member record goes to the board's «fallen» (kept: relationships attach to it later; a revive by
# the admin gives it back). No line in the village's log: only witnesses would know of a death (§8.7).

def fall(data, bot, rec=None):
    """Resident `bot` died for good: out of the members, into «fallen» with its member record and the death's words.
    Returns its village id (None: it lived at the base or nowhere); False — it was no member (gone already)."""
    key, rec = str(bot), rec or {}

    def fn(b):
        m = b["members"].pop(key, None)
        if m is None:
            return False
        vid = _vid(b, m)
        fl = b.setdefault("fallen", [])
        fl[:] = [r for r in fl if str(r.get("bot")) != key or r.get("revived")]
        fl.append({"bot": int(bot), "name": m.get("name") or rec.get("name"), "village": vid,
                   "t": rec.get("t") or round(time.time()), "cause": rec.get("causeText"), "pos": rec.get("pos"),
                   "member": m})
        for v in b["villages"]:
            for k in ("requests", "invites"):
                if v.get(k):
                    v[k] = [r for r in v[k] if str(r.get("who")) != key]
        return vid
    return _change(data, fn)


def rise(data, bot):
    """The admin brought resident `bot` back: its member record back from «fallen» (the row stays, marked «revived»).
    Returns its village id, or False when it is not among the fallen."""
    key = str(bot)

    def fn(b):
        row = next((r for r in reversed(b.get("fallen") or []) if str(r.get("bot")) == key and not r.get("revived")), None)
        if row is None:
            return False
        row["revived"] = round(time.time())
        m = dict(row.get("member") or {})
        m.update({k: v for k, v in (b["members"].get(key) or {}).items() if k not in m})
        if m.get("village") is not None and not village_of(b, m["village"]):
            m.pop("village", None)
        b["members"][key] = m
        return _vid(b, m)
    return _change(data, fn)


def fallen(b, vid=None, every=False):
    """The board's dead: [{bot, name, village, t, cause, pos}] of village vid (every=True: of all places), the latest
    first; the revived are left out."""
    rows = [r for r in b.get("fallen") or [] if not r.get("revived") and (every or r.get("village") == vid)]
    return sorted(({k: r.get(k) for k in ("bot", "name", "village", "t", "cause", "pos")} for r in rows),
                  key=lambda r: -float(r.get("t") or 0))


# The village's hearth (23.10 lab «к железу»: «разжигают костёр и не могут зажарить» — four firepits about,
# roast took a dead one): one fire the roast and the hungry instinct go to first. {"pos": [x, y, z], "by", "t"}.

def hearth_of(b, vid):
    """The hearth of village vid ([x, y, z]), or None."""
    h = (village_of(b, vid) or {}).get("hearth")
    return [int(c) for c in h["pos"][:3]] if isinstance(h, dict) and isinstance(h.get("pos"), list) and len(h["pos"]) >= 3 else None


def set_hearth(data, vid, pos, who, name):
    """The hearth of village vid set at pos (None: taken off) by member who. Returns (state, text)."""
    def fn(b):
        v = village_of(b, vid)
        if not v:
            return None, "нет такой деревни"
        if pos is None:
            if not v.pop("hearth", None):
                return None, "очага у деревни и не было"
            _clog(b, who, name, "%s снимает очаг деревни" % name, vid)
            return "ok", "очаг деревни «%s» снят: жарят у ближнего горящего костра" % v["name"]
        p = [int(round(float(c))) for c in pos[:3]]
        v["hearth"] = {"pos": p, "by": name, "t": round(time.time())}
        _clog(b, who, name, "%s: очаг деревни у %d %d %d" % (name, p[0], p[1], p[2]), vid)
        return "ok", ("очаг деревни «%s» — у %d %d %d: жарка (cook) и голодные идут сюда первыми; держите в нём огонь и "
                      "дрова рядом" % (v["name"], p[0], p[1], p[2]))
    return _change(data, fn)


def set_player(data, key, by, **kv):
    """A player member's calling or home, written by a resident at the player's word: calling (free words of who the
    player takes itself to be, "" to take them off), home ([x, y, z] or None). Returns (state, text)."""
    key = str(key)

    def fn(b):
        m = b["members"].get(key)
        if not is_player(key) or not m or not home_village(b, key):
            return None, "%s не член деревни" % key[len(PLAYER):]
        nm = m.get("name") or key[len(PLAYER):]
        if "calling" in kv:
            text = " ".join(str(kv["calling"] or "").split())[:CALLING_MAX]
            if not text:
                m.pop("calling", None)
                return "ok", "%s: о себе ничего не записано" % nm
            m["calling"] = text
            _clog(b, key, nm, "%s считает себя: %s%s" % (nm, text, _writ(by, nm)), m["village"])
            return "ok", "%s: %s" % (nm, text)
        if "home" in kv:
            m["home"] = [int(round(float(c))) for c in kv["home"]] if kv["home"] else None
            _clog(b, key, nm, "%s: %s%s" % (nm, "дом здесь" if kv["home"] else "дома в деревне нет", _writ(by, nm)),
                  m["village"])
            return "ok", "дом %s %s" % (nm, "записан" if kv["home"] else "снят")
        return None, "нечего менять"
    return _change(data, fn)


# ---- a player as a village's elder (10.11: testers play «старосты деревни», ~5 residents each, and the residents
# must listen to them; the admin sets it in the panel, «Поселения»). The elder is a player member of the village wearing the
# office «elder» (or the player who founded it). Their word to a resident of their village is the village's word: the resident
# takes it as a goal set by the elder (occupation.py «от=<Игрок>»), which it does not drop by itself — it may only refuse
# in words, and the refusal is told to the elder in the chat.

def player_elders(b, vid):
    """The names of the players who are elders of village vid: the player who founded it, the player members wearing
    the office «elder»."""
    v = village_of(b, vid)
    if not v:
        return []
    out = []
    who = str((v.get("founded") or {}).get("who") or "")
    if is_player(who) and (b["members"].get(who) or {}).get("village") == vid:
        out.append(member_name(b, who))
    for k, m in players(b, vid).items():
        nm = member_name(b, k)
        if is_elder(m) and nm not in out:
            out.append(nm)
    return out


def elder_of(b, player, bot):
    """The village (its record) where player is an elder and bot lives, or None."""
    vid = place_of(b, bot)
    if vid is None or not player:
        return None
    low = str(player).strip().lower()
    return village_of(b, vid) if any(n.lower() == low for n in player_elders(b, vid)) else None


def player_village(b, player):
    """The village a player is a member of (its record), or None."""
    return home_village(b, player_key(player))


def set_player_elder(data, vid, player, on=True, by="админ"):
    """The admin makes a player the elder of village vid (a member of it too, leaving another village), or (on False)
    takes the hat off: the player stays a member. Returns (state, text)."""
    player = str(player or "").strip()
    if not PLAYER_NAME_RX.match(player):
        return None, "имя игрока как в игре: буквы, цифры, «_» или «-»"

    def fn(b):
        v = village_of(b, vid)
        if not v:
            return None, "нет деревни %s" % vid
        key = player_key(player)
        m = b["members"].get(key)
        if not on:
            if not m or not is_elder(m) or m.get("village") != vid:
                return None, "%s не староста «%s»" % (player, v["name"])
            m.pop("elder", None)
            m.pop("role", None)
            _clog(b, key, player, "%s больше не староста (%s)" % (player, by), vid)
            return "ok", "%s больше не староста «%s»" % (player, v["name"])
        if not m or _vid(b, m) != vid:
            old = _move(b, key, player, v, "староста", by=by)
            _moved(b, key, player, key, player, v, old, "%s живёт в деревне «%s» — староста (%s)" % (player, v["name"], by))
            m = b["members"][key]
        m.update(elder=True, elderSince=round(time.time()))
        _clog(b, key, player, "%s — староста деревни «%s» (%s)" % (player, v["name"], by), vid)
        return "ok", "%s — староста деревни «%s»" % (player, v["name"])
    return _change(data, fn)


PLAYER_NAME_RX = re.compile(r"^[\w\-]{2,32}$")


# ---- the elder lays the village's point in the game (10.11: «игрок должен самостоятельно иметь возможность
# заложить место для деревни особой командой в чате. Это место, где он сейчас стоит, указывается как точка деревни, и НПС,
# что к нему привязаны, начинают возрождаться там»; no permadeath for now). The command is the mod's /деревня
# (VillageCommand.cs writes claudebots/village-cmds/in/*.json), the service answers it (service.py village_cmds →
# player_command; the answer goes back through village-cmds/out to the player's chat). The admin either makes the player the
# elder of a village (set_player_elder) or lets them found one (grant_founding, with the residents who go there). The point
# is the village's spot [x, y, z] — where the elder stood, so a resident comes back on that floor, not on a roof above it —
# and its centre [x, z]; the panel's spawn keeper (admin_panel.py _keep_spawns) moves the residents' spawn there.

ELDER_CMD = "/деревня"
HERE_WORDS = ("здесь", "тут", "here", "заложить", "основать")


def elder_village(b, player):
    """The village where player is an elder (its record), or None."""
    v = player_village(b, player)
    low = str(player or "").strip().lower()
    return v if v and any(n.lower() == low for n in player_elders(b, v["id"])) else None


def _grant_key(b, player):
    """The key of player's grant to found a village (elderGrants, names matched in any case), or None."""
    low = player_key(str(player or "").strip()).lower()
    return next((k for k in (b.get("elderGrants") or {}) if k.lower() == low), None)


def grant_of(b, player):
    """The admin's leave for player to found a village ({name, bots, by, t}), or None."""
    k = _grant_key(b, player)
    return (b.get("elderGrants") or {}).get(k) if k else None


def grant_founding(data, player, name="", bots=(), on=True, by="админ"):
    """The admin lets player found a village where they stand (/деревня здесь), named name (empty: they name it or it is
    «Деревня <Ник>»), the residents bots going to live there; on False takes the leave back. Returns (state, text)."""
    player = str(player or "").strip()
    if not PLAYER_NAME_RX.match(player):
        return None, "имя игрока как в игре: буквы, цифры, «_» или «-»"
    name = " ".join(str(name or "").split())[:60]
    try:
        ids = sorted({int(x) for x in (bots or [])})
    except (TypeError, ValueError):
        return None, "жители — номерами ботов"

    def fn(b):
        k = _grant_key(b, player)
        if not on:
            if not k:
                return None, "%s и так не закладывает деревню" % player
            b["elderGrants"].pop(k)
            _log(b, None, by, "%s больше не может заложить деревню (%s)" % (player, by), None)
            return "ok", "%s больше не может заложить деревню" % player
        v = elder_village(b, player)
        if v:
            return None, "%s уже староста деревни «%s» — точку переносит сам: %s здесь" % (player, v["name"], ELDER_CMD)
        if name and any(_norm(x["name"]) == _norm(name) for x in b["villages"]):
            return None, "деревня «%s» уже есть — назовите иначе" % name
        g = b.setdefault("elderGrants", {})
        g.pop(k, None) if k else None
        g[player_key(player)] = {"name": name, "bots": ids, "by": by, "t": round(time.time())}
        _log(b, None, by, "%s может заложить деревню%s (%s)" % (player, " «%s»" % name if name else "", by), None)
        return "ok", "%s заложит деревню сам: встанет на место и напишет в чате %s здесь" % (player, ELDER_CMD)
    return _change(data, fn)


def _too_close(b, x, z, own=None):
    """Why a village's point cannot be at x z (another village's centre or the player's base too near), or None."""
    for v in b["villages"]:
        if v["id"] == own:
            continue
        d = math.dist([x, z], v["center"])
        if d < FOUND_APART:
            return ("слишком близко к деревне «%s» (до её середины %d шагов) — деревни стоят не ближе %d шагов друг от "
                    "друга" % (v["name"], round(d), FOUND_APART))
    s = b.get("baseSpot")
    if s and math.dist([x, z], [s[0], s[-1]]) < FOUND_APART:
        return "здесь база игрока, его хозяйство — деревню ставят не ближе %d шагов от неё" % FOUND_APART
    return None


def _feet(pos):
    """[x, y, z] of the block a player stands in (y: the cell of their feet; on a slab — the one above it)."""
    x, y, z = (float(pos[0]), float(pos[1]), float(pos[2]))
    return [int(math.floor(x)), int(math.floor(y + 0.5)), int(math.floor(z))]


def _names_line(b, vid, names):
    return ", ".join(sorted(member_name(b, k, names) for k in residents(b, vid))) or "пока никого"


def lay_point(data, player, pos, name=""):
    """player lays the point of their village where they stand (pos [x, y, z]), named name when given (10.11:
    «в команде деревня здесь игрок должен иметь возможность сразу указать название»): the elder moves it (and renames it),
    a player with the admin's leave founds the village there (and becomes its elder; the residents of the leave come to
    live there). Returns the answer in words."""
    player = str(player or "").strip()
    try:
        x, y, z = _feet(pos)
    except (TypeError, ValueError, IndexError):
        return "не вижу, где ты стоишь — попробуй ещё раз"
    name = " ".join(str(name or "").split())[:60]
    names = bot_names(data)

    def fn(b):
        key = player_key(player)
        v = elder_village(b, player)
        if v:
            why = _too_close(b, x, z, v["id"])
            if why:
                return why
            renamed = ""
            if name and _norm(name) != _norm(v["name"]):
                if any(_norm(o["name"]) == _norm(name) for o in b["villages"]):
                    return "деревня «%s» уже есть — назови свою иначе" % name
                renamed = " (была «%s»)" % v["name"]
                _clog(b, key, player, "деревня «%s» теперь «%s» (староста %s)" % (v["name"], name, player), v["id"])
                v["name"] = name
            v["center"], v["spot"] = [x, z], [x, y, z]
            _clog(b, key, player, "%s закладывает точку деревни «%s» здесь: %d %d %d" % (player, v["name"], x, y, z), v["id"])
            return ("Точка деревни «%s»%s теперь здесь. Жители (%s) будут возрождаться тут; середина деревни тоже здесь."
                    % (v["name"], renamed, _names_line(b, v["id"], names)))
        gk = _grant_key(b, player)
        if not gk:
            return ("Ты не староста деревни. Старосту назначает админ — уголок админа, «Игроки» → твоя карточка "
                    "→ «Староста деревни».")
        g = b["elderGrants"][gk]
        nm = name or g.get("name") or "Деревня %s" % player
        if any(_norm(o["name"]) == _norm(nm) for o in b["villages"]):
            return "деревня «%s» уже есть — назови свою иначе: %s здесь <название>" % (nm, ELDER_CMD)
        why = _too_close(b, x, z)
        if why:
            return why
        v = _new_village(b, nm, [x, z], player)
        v["spot"] = [x, y, z]
        v["founded"] = {"by": player, "who": key, "t": round(time.time()), "why": "заложил(а) староста"}
        old = _move(b, key, player, v, "староста, основатель", by=player)
        _moved(b, key, player, key, player, v, old, "%s закладывает деревню «%s» здесь: %d %d %d" % (player, nm, x, y, z))
        b["members"][key].update(elder=True, elderSince=round(time.time()))
        for bid in g.get("bots") or []:
            bk, bn = str(bid), member_name(b, str(bid), names)
            if bk not in names and bk not in b["members"]:
                continue                        # a bot removed since
            old = _move(b, bk, bn, v, "житель деревни старосты %s" % player, by=g.get("by") or "админ")
            _moved(b, key, player, bk, bn, v, old, "%s живёт в деревне «%s» — с её старостой %s" % (bn, nm, player))
        b["elderGrants"].pop(gk)
        return ("Деревня «%s» заложена здесь, ты её староста. Жители (%s) будут возрождаться тут. Перенести точку: "
                "встань на новое место и снова %s здесь." % (nm, _names_line(b, v["id"], names), ELDER_CMD))
    return _change(data, fn)


def elder_spawns(b):
    """{player name: [x, y, z]} — where each player elder comes back after a death: their village's point (y None: the
    ground at its centre). 11.11: «игрок, который является старостой деревни, должен спавниться в точке центра
    деревни, как и НПС». The service writes it to claudebots/elder-spawns.json, the mod sets the players' spawn by it."""
    out = {}
    for v in b["villages"]:
        spot = v.get("spot") or [v["center"][0], None, v["center"][1]]
        for name in player_elders(b, v["id"]):
            out[name] = [int(spot[0]), None if spot[1] is None else int(spot[1]), int(spot[2])]
    return out


def _dir_word(dx, dz):
    """«к северу», «к юго-востоку»… from a step dx dz (north: −z)."""
    a = math.degrees(math.atan2(dx, -dz)) % 360
    return ("к северу", "к северо-востоку", "к востоку", "к юго-востоку", "к югу", "к юго-западу", "к западу",
            "к северо-западу")[int((a + 22.5) // 45) % 8]


def elder_info(data, player, pos=None):
    """What /деревня tells the player: their village and its point, or the leave to found one, or that they have none."""
    b, names = load(data), bot_names(data)
    v = elder_village(b, player)
    if v:
        s = v.get("spot") or [v["center"][0], None, v["center"][1]]
        where = ""
        try:
            x, _, z = _feet(pos)
            d = math.dist([x, z], [s[0], s[2]])
            where = " — ты на ней" if d < 3 else " — в %d шагах %s" % (round(d), _dir_word(s[0] - x, s[2] - z))
        except (TypeError, ValueError, IndexError):
            pass
        goal = purpose_text(v.get("purpose")) if v.get("purpose") else ""
        wood = woods.wood_ru(v["wood"]) if v.get("wood") else "не выбрана"
        return ("Ты староста деревни «%s». Точка деревни%s. Жители: %s. Цель: %s. Порода леса: %s. Перенести точку туда, где "
                "стоишь: %s здесь (можно и с новым названием); записать цель: %s цель <текст>; из какой породы рубить и "
                "строить: %s лес <порода>"
                % (v["name"], where, _names_line(b, v["id"], names), goal or "не записана", wood, ELDER_CMD, ELDER_CMD,
                   ELDER_CMD))
    g = grant_of(b, player)
    if g:
        who = ", ".join(member_name(b, str(i), names) for i in g.get("bots") or []) or "пока никто"
        return ("Тебе можно заложить деревню%s. Встань, где ей быть, и напиши: %s здесь%s. Жить в ней будут: %s."
                % (" «%s»" % g["name"] if g.get("name") else "", ELDER_CMD, "" if g.get("name") else " <название>", who))
    return "Ты не староста деревни. Старосту назначает админ — уголок админа, «Игроки» → твоя карточка → «Староста деревни»."


GOAL_WORDS = ("цель", "задача", "goal", "purpose")
WOOD_WORDS = ("лес", "дерево", "порода", "wood")


def set_wood(data, vid, word, by="админ"):
    """The kind of wood village vid fells and builds with (11.11: chosen by the elder or the builder, not by the
    code): word — Russian or the game's code (дуб, клён, oak). Returns (wood code, None) or (None, why)."""
    wood = woods.wood_of(word or "")
    if not wood:
        return None, "не знаю такой породы: %s (%s)" % (word, ", ".join(ru for _, ru, _ in woods.WOODS))

    def fn(b):
        v = village_of(b, vid)
        if not v:
            return None, "нет деревни %s" % vid
        v["wood"] = wood
        # The style's wooden walls take the chosen wood too (Ctx.wood and construct read the style first: a style of
        # logs:pine would have kept the pine the elder had just turned down).
        walls = (v.get("style") or {}).get("walls")
        if isinstance(walls, dict) and walls.get("kind") in ("logs", "planks", "debarked"):
            walls["material"] = wood
        _log(b, None, by, "порода деревни: %s — из неё рубим и строим (%s)" % (woods.wood_ru(wood), by), vid)
        return wood, None
    return _change(data, fn)


def elder_wood(data, player, word):
    """/деревня лес <порода> — the elder chooses the village's wood; without the word: what it is now."""
    b = load(data)
    v = elder_village(b, player)
    if not v:
        return "Породу деревни выбирает её староста, а ты не староста деревни."
    if not str(word or "").strip():
        now = v.get("wood")
        seen = (v.get("woodSeen") or {}).get("counts") or {}
        grows = ", ".join("%s %d" % (woods.wood_ru(w), n) for w, n in sorted(seen.items(), key=lambda kv: -kv[1]))
        return ("Порода деревни «%s»: %s.%s Выбрать: %s лес <порода>" % (v["name"], woods.wood_ru(now) if now
                else "не выбрана", " Вокруг растёт: %s." % grows if grows else "", ELDER_CMD))
    wood, err = set_wood(data, v["id"], word, by=player)
    if err:
        return err
    return "Порода деревни «%s» — %s: из неё жители рубят лес и строят." % (v["name"], woods.wood_ru(wood))


def elder_purpose(data, player, text):
    """/деревня цель <текст> — the elder writes their village's purpose (11.11: «игрок должен иметь возможность
    самостоятельно записать цель деревни, чтобы жители её знали»): the residents' agents read it every turn
    (purpose_line), as the admin's in the panel. Without the text: what the purpose is now."""
    b = load(data)
    v = elder_village(b, player)
    if not v:
        return "Цель деревни пишет её староста, а ты не староста деревни."
    text = " ".join(str(text or "").split())[:300]
    if not text:
        now = purpose_text(v.get("purpose")) if v.get("purpose") else ""
        return ("Цель деревни «%s»: %s. Записать новую: %s цель <текст>" % (v["name"], now, ELDER_CMD) if now
                else "У деревни «%s» цели пока нет. Записать: %s цель <зачем деревня, что жителям делать>" % (v["name"], ELDER_CMD))
    err = set_purpose(data, v["id"], text, by=player)
    if err:
        return err
    return "Цель деревни «%s» записана: «%s». Жители узнают её в свой следующий ход." % (v["name"], text)


# ---- the elder's standing word (11.11 Проба, «валундрагм», e3): «лука, передай всем, что дома отныне нельзя строить из
# сосны» — said three times to Лука, who answered about his broken hoe and passed it to nobody; «все запомните, чтобы
# влажность у грядок всегда была 100 процентов» — heard by whoever stood near. A word for the whole village is written down
# here (by the code when the elder's line says «передай всем», «запомните», «отныне»…, by a resident with `village word`,
# by the elder with /деревня слово) and every resident reads it in each turn (elder_words_line) until the elder takes it
# back. villages[].elderWords = [{"n", "text", "by", "t", "line"?, "via"?}], the newest last.

ELDER_WORDS_MAX = 8
_RELAY = re.compile(r"\b(?:передай|передайте|передать|скажи|скажите|сообщи|сообщите|объяви|объявите)\s+(?:это\s+)?"
                    r"(?:всем|остальным|каждому|жителям|деревне|людям|народу)\b[\s,:—-]*")
_STANDING = re.compile(r"\b(?:запомните|отныне|впредь|с\s+этого\s+дня|с\s+сегодняшнего\s+дня|больше\s+никогда)\b")
_THAT = re.compile(r"^(?:что\s*бы|чтобы|что|мол|:)\s*", re.I)
WORD_CMD = ("слово", "наказ", "слова", "наказы")
TREE_CMD = ("деревья", "деревьев", "trees")


def standing_word(text):
    """The words of a line meant for the whole village for good («передай всем, что …», «все запомните …», «отныне …»),
    without the «передай всем, что» before them; None for a line that is not such a word."""
    orig = " ".join(str(text or "").split())
    low = orig.lower().replace("ё", "е")          # (the same length: the words are cut out of orig)
    if not low or len(low) != len(orig):
        return None
    m = _RELAY.search(low)
    if not m:
        m2 = _STANDING.search(low)
        if not m2:
            return None
        start = m2.end() if m2.group(0) == "запомните" else 0
    else:
        start = m.end()
    rest = orig[start:].strip(" ,.:—-")
    rest = _THAT.sub("", rest).strip(" ,.")
    if len(rest) < 8:
        rest = orig
    return rest[:300]


def _similar(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


def add_elder_word(data, vid, text, by, line=None, via=None):
    """Writes a standing word into village vid: the same line (its number, heard by every resident) or near the same words
    again — the one written before, refreshed. Returns its number, or None for no such village / no words."""
    text = " ".join(str(text or "").split())[:300]
    if not text:
        return None

    def put(b):
        v = village_of(b, vid)
        if v is None:
            return None
        words = v.setdefault("elderWords", [])
        for w in words:
            if (line is not None and w.get("line") == line) or _similar(w["text"].lower(), text.lower()) >= 0.7:
                if line is None or w.get("line") != line:
                    w.update(text=text, t=round(time.time()), by=by or w.get("by"))
                    if line is not None:
                        w["line"] = line
                return w["n"]
        n = int(v.get("elderWordsNext") or 1)
        v["elderWordsNext"] = n + 1
        rec = {"n": n, "text": text, "by": by or "?", "t": round(time.time())}
        if line is not None:
            rec["line"] = line
        if via:
            rec["via"] = via
        words.append(rec)
        del words[:-ELDER_WORDS_MAX]
        return n
    return _change(data, put)


def drop_elder_word(data, vid, n):
    """Takes word №n off village vid; returns its text, or None when there is none."""
    def drop(b):
        v = village_of(b, vid)
        words = (v or {}).get("elderWords") or []
        hit = next((w for w in words if w.get("n") == n), None)
        if hit is None:
            return None
        words.remove(hit)
        return hit["text"]
    return _change(data, drop)


def elder_words(v):
    return list((v or {}).get("elderWords") or [])


def elder_words_line(data, bot, board=None):
    """The standing words of the bot's village's elder for its agent's turn; "" with none (or at the base)."""
    b = board or load(data)
    v = village_of(b, place_of(b, bot))
    words = elder_words(v)
    if v and governance(b, v["id"])[0] == "each":
        words = []                              # «каждый сам» (17.11): the standing words of the elder bind nobody
    trees = tree_rules_line(data, bot, b)       # (the elder's rule about felling, 13.11: written once, read every turn)
    if not words:
        return trees
    items = "; ".join("№%d (%s, %s) «%s»" % (w["n"], w.get("by") or "?", time.strftime("%d.%m %H:%M", time.localtime(w.get("t") or 0)),
                                             w["text"]) for w in words)
    return ("Слово старосты всей деревне «%s» — держи его всегда, в каждом деле, пока староста его не отменит; новое слово о том же "
            "отменяет старое (отменил — village word rm N): %s" % (v["name"], items)) + (" " + trees if trees else "")


# ---- how the village is ruled (17.11, docs/architecture-review-2026-11-17.md part 8, decision 6: «по выбранному
# жителями или админом типу правления: если админ назначил старостой умного жителя на более дорогом агенте — все слушают его;
# если нет — действуют сами, по логике обычных игроков»). villages[].governance = {"mode": "elder"|"each", "by", "t", "why"}:
# «староста ведёт» — the word of the head (a player elder, or a resident the admin made the head («elder»), on an agent of
# its own, stronger model: bots.json «model») is the village's word, the others follow it; «каждый сам» — everyone decides
# for themselves as players do, the head's word is a neighbour's request, not an order. Not set: «староста ведёт», if the
# village has a head at all (so it was before), else «каждый сам». Set by the admin (the panel, «Поселения → Община») or by the
# residents themselves after a gathering (`деревня правление …`, the council's number goes in the log).

GOVERNANCE = {"elder": "староста ведёт", "each": "каждый сам"}
GOV_WORDS = {"elder": ("староста", "старосту", "староста-ведёт", "староста-ведет", "ведёт", "ведет", "elder", "head"),
             "each": ("сам", "каждый", "каждый-сам", "свободно", "каждому", "each", "free")}


def resident_elders(b, vid):
    """The ids (text) of the residents holding the office «elder» in village vid: the admin made them the village's head."""
    return sorted((k for k, m in residents(b, vid).items() if is_elder(m)), key=str)


def head_of(b, vid):
    """The village's head: [{"kind": "player"|"bot", "name", "key"}] — player elders first, then residents wearing «elder»."""
    out = [{"kind": "player", "name": n, "key": player_key(n)} for n in player_elders(b, vid)]
    out += [{"kind": "bot", "name": (b["members"].get(k) or {}).get("name") or k, "key": k}
            for k in resident_elders(b, vid)]
    return out


def governance(b, vid):
    """(mode, explicit): the village's way of rule — "elder" or "each" — and whether it was set (else it follows the head)."""
    v = village_of(b, vid)
    g = (v or {}).get("governance")
    mode = (g or {}).get("mode") if isinstance(g, dict) else None
    if mode in GOVERNANCE:
        return mode, True
    return ("elder" if v and head_of(b, vid) else "each"), False


def governance_mode(text):
    """«староста ведёт» / «каждый сам» (and the short words) -> "elder" | "each", else None."""
    low = " ".join(str(text or "").lower().replace("ё", "е").split())
    for mode, label in GOVERNANCE.items():
        if low == label.replace("ё", "е"):
            return mode
    if re.search(r"\bбез\b|\bне\s+(нужен|нужна|нужно|надо|ведет|ведут)\b|\bникто\b", low):
        return "each"                           # «староста не нужен, каждый сам», «без старосты»: a negation is «each»
    words = re.findall(r"[a-zа-я\-]+", low)
    for mode in ("each", "elder"):              # («каждый сам» first: «староста не нужен, каждый сам» has both)
        ws = [x.replace("ё", "е") for x in GOV_WORDS[mode]]
        if any(w.replace("ё", "е") in ws for w in words):
            return mode
    return None


# ---- the village's system agents (22.11.2026) ----
# The owner: «общее меню с системными субагентами именно под деревню, чтобы их можно было включать и выключать» — the
# overseer, the engineer, the architect and the virtual elder (village_elder.py). One flag a village and an agent:
# villages[i].agents = {name: "on"|"off"}; an agent not written there stands as AGENT_DEFAULT says (the elder is new: off
# till the admin turns it on; the others work as they did).

AGENTS = ("elder", "architect", "overseer", "engineer")
AGENT_DEFAULT = {"elder": False, "architect": True, "overseer": True, "engineer": True}


def _agent_flag(v, name):
    val = ((v or {}).get("agents") or {}).get(name)
    if val is None:
        return AGENT_DEFAULT.get(name, False)
    return str(val).lower() in ("on", "true", "1", "да")


def agents(data, vid):
    """{agent: on?} of a village ({} when there is no such village)."""
    v = village_of(load(data), vid)
    return {name: _agent_flag(v, name) for name in AGENTS} if v is not None else {}


def agent_on(data, vid, name):
    """Whether this system agent works for this village. No village (the base, None) — the agent's default."""
    try:
        v = village_of(load(data), vid)
    except Exception:      # noqa: BLE001
        v = None
    return _agent_flag(v, name) if v is not None else AGENT_DEFAULT.get(name, False)


def set_agent(data, vid, name, on, by="админ"):
    """Turn a village's system agent on or off; the words of what was done, or of why not."""
    if name not in AGENTS:
        return "нет такого системного агента: %s" % name

    def fn(b):
        v = village_of(b, vid)
        if v is None:
            return "нет деревни %s" % vid
        v.setdefault("agents", {})[name] = "on" if on else "off"
        v["agentsBy"] = {"by": str(by or ""), "t": round(time.time())}
        return "%s деревни «%s»: %s" % (name, v.get("name"), "включён" if on else "выключен")
    return _change(data, fn)


def set_governance(data, vid, mode, by="админ", why="", council=None):
    """Sets how village vid is ruled («elder» / «each»): by the admin, or by the residents (by = who said it at the
    gathering; council — its number). Returns (state, text) as the other village changes do."""
    mode = mode if mode in GOVERNANCE else governance_mode(mode)
    if mode is None:
        return None, "правление: «староста ведёт» или «каждый сам»"
    why = " ".join(str(why or "").split())

    def fn(b):
        v = village_of(b, vid)
        if not v:
            return None, "нет деревни %s" % vid
        old, _ = governance(b, vid)
        v["governance"] = {"mode": mode, "by": by, "t": round(time.time()), "why": why[:200]}
        if council is not None:
            v["governance"]["council"] = council
        _clog(b, None, by, "правление деревни «%s»: %s%s (%s%s)" % (
            v["name"], GOVERNANCE[mode], "" if old == mode else " (было: %s)" % GOVERNANCE[old], by,
            ", по сходу №%s" % council if council is not None else "") + (": " + why if why else ""), vid)
        return "ok", "правление «%s»: %s" % (v["name"], GOVERNANCE[mode])
    return _change(data, fn)


def govern_by_council(data, bot, name, mode, n, why=""):
    """The residents choose the way of rule at a gathering (`деревня правление … сход=N`): topic n of the resident's village
    is decided; what the admin set stays the admin's. Returns (state, text)."""
    mode = governance_mode(mode)
    if mode is None:
        return None, "правление: «староста ведёт» или «каждый сам»"
    b = load(data)
    vid = place_of(b, bot)
    v = village_of(b, vid)
    if not v:
        return None, "правление — у деревни; ты живёшь не в деревне"
    g = v.get("governance") or {}
    if g.get("by") == "админ":
        return None, "правление «%s» назначил админ — изменить его может только он" % v["name"]
    c = next((c for c in v.get("councils") or [] if str(c.get("n")) == str(n)), None)
    ask = ("правление решает сход: подними вопрос (сход 'Как живём: староста ведёт или каждый сам?'), договоритесь, "
           "запиши итог (сход решено N '…'), потом деревня правление <староста|сам> сход=N")
    if c is None or not c.get("decided"):
        return None, ask
    if not re.search(r"правлен|староста|старост|каждый сам|власт|руковод|как жив", str(c.get("topic") or "").lower().replace("ё", "е")):
        return None, "сход №%s был не о правлении («%s»). %s" % (n, str(c.get("topic") or "")[:60], ask)
    return set_governance(data, vid, mode, by="сход", why=why or str(c.get("outcome") or ""), council=c.get("n"))


def governance_line(data, bot, board=None):
    """The way the village is ruled and who leads it, for the resident's turn; "" at the base."""
    b = board or load(data)
    vid = place_of(b, bot)
    v = village_of(b, vid)
    if not v:
        return ""
    mode, _ = governance(b, vid)
    heads = [h for h in head_of(b, vid) if h["key"] != str(bot)]
    me = str(bot) in resident_elders(b, vid)
    if mode == "elder" and heads:
        names = ", ".join("%s (%s)" % (h["name"], "игрок" if h["kind"] == "player" else "житель") for h in heads)
        return ("Правление «%s»: староста ведёт — слово старосты (%s) слово деревни, его поручения принимай целью; что оно не "
                "говорит — решай сам(а) по своему делу. Молчит долго — не жди, делай по уму и скажи, что сделал(а)." % (v["name"], names))
    if mode == "elder" and me:
        return ("Правление «%s»: староста ведёт — это ты: твоё слово жителям — слово деревни, они берут его целью. Говори им "
                "коротко и по делу, по имени (say to=Имя), и жди ответа, а не повторяй." % v["name"])
    if mode == "elder":
        return "Правление «%s»: староста ведёт, но старосты сейчас нет — решай сам(а), по своему делу, как обычный житель." % v["name"]
    who = (" Слово %s — просьба соседа, не приказ: решай сам(а), берёшь ли." % ", ".join(h["name"] for h in heads)) if heads else ""
    return "Правление «%s»: каждый сам — как у игроков, никто никому не приказывает; договаривайтесь словами.%s" % (v["name"], who)


# ---- the elder's rule about trees (13.11 «Проба» «Зарево»: «фруктовые деревья не рубим» — Забава went to a fruit tree four
# times, then to the walnut by the village, and the elder objected; said in a line, it was lost in a turn): a village rule,
# villages[].treeRules = {"species": [wood codes], "nut": bool, "area": radius or 0, "by", "t", "text"}. Fruit trees
# (fruittree-*) are never felled; a species the elder turned down and the nut trees (walnut — the one wood of the game
# that bears food) when they said so; the village's own ground (AREA_DEFAULT m from the centre, the elder's word wider)
# without a request. The felling (macros.s_woodcut) reads it; every resident reads it in the turn.

AREA_DEFAULT = 14          # the ground by the centre kept (it was the macro's own number)
AREA_VILLAGE = 40          # «в деревне не рубим»
NUT_WOODS = ("walnut",)    # the wild trees that bear nuts
_NO_FELL = re.compile(r"(?:\bне\s+(?:руби\w*|трога\w*|вали\w*|спили\w*|губи\w*|порти\w*|срубай\w*)|"
                      r"\bнельзя\s+(?:руби\w*|трога\w*|вали\w*|спиливать)|\bзапрещ\w+\s+руби\w*|\bзапрет\w*\s+руби\w*)")
_YES_FELL = re.compile(r"(?:\bможно\s+(?:руби\w*|вали\w*)|\bразреша\w+\s+руби\w*|\bруби\w*\s+можно|\bснима\w+\s+запрет)")
_FRUIT = re.compile(r"плодов|фрукт|яблон|груш|вишн|слив[аыуе]|абрикос|персик|смородин")
_NUT = re.compile(r"орех|орешн|ореховы")
_AREA = re.compile(r"в\s+деревн|по\s+деревн|у\s+деревн|возле\s+(?:деревн|дом)|около\s+(?:деревн|дом)|у\s+дом|рядом\s+с\s+(?:дом|деревн)")


def parse_tree_words(text):
    """What a line of the elder says of felling: {"forbid": bool, "fruit": bool, "nut": bool, "species": [codes], "area":
    bool} for «не рубим плодовые деревья», «орех не трогайте», «в деревне не рубить», «клён рубить можно»; None for a line
    that is no word about felling (no «не рубить»/«рубить можно», or nothing named)."""
    low = " ".join(str(text or "").split()).lower().replace("ё", "е")
    no, yes = _NO_FELL.search(low), _YES_FELL.search(low)
    if not no and not yes:
        return None
    forbid = bool(no) and (not yes or no.start() < yes.start())      # «нельзя … а клён можно»: the first word rules the line
    species = []
    for w in re.findall(r"[а-яa-z]{4,}", low):
        if _NUT.match(w):
            continue
        code = woods.wood_of(w)
        if code and code not in species:
            species.append(code)
    out = {"forbid": forbid, "fruit": bool(_FRUIT.search(low)), "nut": bool(_NUT.search(low)),
           "species": species, "area": bool(_AREA.search(low))}
    if not (out["fruit"] or out["nut"] or species or out["area"]):
        return None
    return out


def tree_rules(v):
    r = (v or {}).get("treeRules")
    return r if isinstance(r, dict) else {}


def set_tree_rule(data, vid, rule, by, text=""):
    """Writes the elder's word about felling (parse_tree_words) into village vid; returns the village's rules after, or None."""
    def put(b):
        v = village_of(b, vid)
        if v is None:
            return None
        r = dict(tree_rules(v))
        sp = list(r.get("species") or [])
        if rule["forbid"]:
            for c in rule["species"]:
                if c not in sp:
                    sp.append(c)
            if rule["nut"]:
                r["nut"] = True
            if rule["area"]:
                r["area"] = AREA_VILLAGE
        else:
            sp = [c for c in sp if c not in rule["species"] and not (rule["nut"] and c in NUT_WOODS)]
            if rule["nut"]:
                r["nut"] = False
            if rule["area"]:
                r["area"] = 0
        core = lambda x: (sorted(x.get("species") or []), bool(x.get("nut")), int(x.get("area") or 0))      # noqa: E731
        if core(dict(r, species=sp)) == core(tree_rules(v)) and v.get("treeRules"):
            return tree_rules(v)            # (every resident's brain hears the elder's line: written once, not logged N times)
        r.update(species=sp, by=by, t=round(time.time()), text=" ".join(str(text or "").split())[:200])
        v["treeRules"] = r
        _log(b, None, by, "правило о деревьях: %s" % tree_rules_words(r), vid)
        return r
    return _change(data, put)


def tree_rules_for(data, bot, board=None):
    """What the bot's village keeps from the axe: {"species": [codes], "area": metres from the centre, "center": [x, z]}.
    Fruit trees are never felled (code); nuts (walnut) with the elder's «орех не рубим»."""
    b = board or load(data)
    v = village_of(b, place_of(b, bot))
    r = tree_rules(v)
    species = list(r.get("species") or [])
    if r.get("nut"):
        species += [c for c in NUT_WOODS if c not in species]
    area = int(r.get("area") or 0) or AREA_DEFAULT
    return {"species": species, "area": area, "center": (v or {}).get("center")}


def tree_rules_words(r):
    bits = ["плодовые деревья (яблони, груши…) — никогда"]
    names = [woods.wood_ru(c) for c in (r.get("species") or [])]
    if r.get("nut") and "орех" not in names:
        names.append("орех")
    if names:
        bits.append("не рубить: " + ", ".join(names))
    if r.get("area"):
        bits.append("в деревне (%d м от центра) деревья без просьбы не рубят" % int(r["area"]))
    return "; ".join(bits)


def tree_rules_line(data, bot, board=None):
    """The village's rule about felling for its resident's turn; "" with none of the elder's."""
    b = board or load(data)
    v = village_of(b, place_of(b, bot))
    r = tree_rules(v)
    if not (r.get("species") or r.get("nut") or r.get("area")):
        return ""
    return "Правило деревни «%s» о деревьях (%s): %s. Рубка эти деревья обходит; снять правило может староста." % (
        v["name"], r.get("by") or "?", tree_rules_words(r))


def elder_trees_cmd(data, player, text):
    """/деревня деревья [не рубить … | рубить … можно] — the elder's rule about felling: show it, write it, take it back."""
    b = load(data)
    v = elder_village(b, player)
    if not v:
        return "Правило о деревьях пишет староста деревни, а ты не староста деревни."
    low = str(text or "").lower()
    if not low.strip():
        return ("Деревья «%s»: %s. Записать: %s деревья не рубить орех (или плодовые, клён, в деревне); снять: %s деревья "
                "рубить орех можно" % (v["name"], tree_rules_words(tree_rules(v)), ELDER_CMD, ELDER_CMD))
    rule = parse_tree_words(text if _NO_FELL.search(low) or _YES_FELL.search(low) else "не рубить " + str(text))
    if not rule:
        return "Не понял, каких деревьев: плодовые, орех, порода (клён, дуб…) или «в деревне»."
    r = set_tree_rule(data, v["id"], rule, player, text)
    return "Записано правило о деревьях «%s»: %s. Жители узнают в свой следующий ход." % (v["name"], tree_rules_words(r))


def elder_word_cmd(data, player, text):
    """/деревня слово [<текст> | снять N] — the elder's standing words: list them, write one for all the residents, take
    one back."""
    b = load(data)
    v = elder_village(b, player)
    if not v:
        return "Слово деревне даёт её староста, а ты не староста деревни."
    words = str(text or "").split()
    if words[:1] and words[0].lower() in ("снять", "убрать", "отменить", "rm", "-") and len(words) > 1 and words[1].lstrip("№").isdigit():
        gone = drop_elder_word(data, v["id"], int(words[1].lstrip("№")))
        return ("Слово №%s снято: «%s». Жители узнают в свой следующий ход." % (words[1].lstrip("№"), gone) if gone
                else "Слова №%s нет. Посмотреть: %s слово" % (words[1].lstrip("№"), ELDER_CMD))
    if not words:
        have = elder_words(v)
        if not have:
            return ("У деревни «%s» нет записанного слова. Записать для всех жителей: %s слово <текст> (или в чате: «передай "
                    "всем, что …», «все запомните …»)" % (v["name"], ELDER_CMD))
        return "Слово деревне «%s»: %s. Снять: %s слово снять N" % (
            v["name"], "; ".join("№%d «%s»" % (w["n"], w["text"]) for w in have), ELDER_CMD)
    n = add_elder_word(data, v["id"], " ".join(words), player)
    return "Записано слово №%s для всех жителей «%s». Жители узнают его в свой следующий ход и держат, пока не снимешь." % (n, v["name"])


def player_command(data, player, pos, text):
    """The answer to a player's /деревня <text> (pos: where they stand, [x, y, z])."""
    words = str(text or "").split()
    verb = words[0].lower() if words else ""
    if verb in HERE_WORDS:
        return lay_point(data, player, pos, " ".join(words[1:]))
    if verb in GOAL_WORDS:
        return elder_purpose(data, player, " ".join(words[1:]))
    if verb in WOOD_WORDS:
        return elder_wood(data, player, " ".join(words[1:]))
    if verb in WORD_CMD:
        return elder_word_cmd(data, player, " ".join(words[1:]))
    if verb in TREE_CMD:
        return elder_trees_cmd(data, player, " ".join(words[1:]))
    if verb in ("", "что", "инфо", "info", "?", "где"):
        return elder_info(data, player, pos)
    return ("Такой команды нет. %s — твоя деревня и её точка; %s здесь [название] — заложить точку деревни там, где стоишь; "
            "%s цель <текст> — записать цель деревни; %s лес <порода> — из чего рубить и строить; %s слово <текст> — слово "
            "для всех жителей" % (ELDER_CMD, ELDER_CMD, ELDER_CMD, ELDER_CMD, ELDER_CMD))


# ---- the council (сход): any member raises a question, the members say where they stand, those who agreed write the outcome.
# The decision is theirs; nothing follows from it by itself (a building: their own `village project add …`).

def _council(b, key, n):
    """(the council topic n of member key's village, the village), or (None, the reason in words)."""
    v = home_village(b, key)
    if not v:
        return None, "сход бывает у деревни, а ты не живёшь ни в одной"
    c = next((c for c in v.get("councils") or [] if c.get("n") == n), None)
    if c is None:
        other = next((o["name"] for o in b["villages"] for c in o.get("councils") or [] if c.get("n") == n), None)
        return None, ("вопрос №%s — схода деревни «%s», не твоей" % (n, other)) if other else "на сходе нет вопроса №%s" % n
    return c, v


def council_open(data, key, name, topic, by=None):
    """A question for the council of member key's village; returns (its number, text) or (None, why not)."""
    topic = " ".join(str(topic or "").split()).strip("'\" ")
    key = str(key)

    def fn(b):
        v = home_village(b, key)
        if not v:
            return None, "сход бывает у деревни, а %s не живёт ни в одной" % name
        if not topic:
            return None, "какой вопрос? сход '<вопрос>'"
        same = next((c for c in open_councils(v) if _norm(c["topic"]) == _norm(topic)), None)
        if same:
            return same["n"], "такой вопрос уже на сходе: №%s" % same["n"]
        c = {"n": b["next"], "topic": topic, "by": name, "byWho": key, "t": round(time.time()), "opinions": {}}
        b["next"] += 1
        v.setdefault("councils", []).append(c)
        _clog(b, key, name, "%s поднимает на сходе «%s» вопрос №%s: %s" % (name, v["name"], c["n"], topic), v["id"])
        return c["n"], "вопрос №%s на сходе «%s»: %s" % (c["n"], v["name"], topic)
    return _change(data, fn)


def council_say(data, key, name, n, stand, why="", by=None):
    """Member key's stand on topic n: за, против or не знаю (воздержусь), with why. Returns (state, text)."""
    st = STANDS.get(_norm(stand).replace(" ", "_")) or STANDS.get(_norm(stand))
    key = str(key)
    if not st:
        return None, "за, против или воздержусь"
    why = " ".join(str(why or "").split())

    def fn(b):
        c, v = _council(b, key, n)
        if c is None:
            return None, v
        if c.get("decided") or c.get("dropped"):
            return None, "вопрос №%s уже %s" % (n, "решён: " + (c.get("outcome") or "") if c.get("decided") else "снят")
        op = {"stand": st, "why": why, "name": name, "t": round(time.time())}
        if by and by != name:
            op["writ"] = by
        c.setdefault("opinions", {})[key] = op
        _clog(b, key, name, "%s на сходе о №%s «%s»: %s%s" % (name, n, c["topic"], st, " — " + why if why else ""), v["id"])
        return "said", "записано: %s — %s. %s" % (name, st, council_count(c))
    return _change(data, fn)


def council_count(c):
    ops = (c.get("opinions") or {}).values()
    k = {s: sum(1 for o in ops if o.get("stand") == s) for s in ("за", "против", "не знаю")}
    return "За %d, против %d, не знают %d." % (k["за"], k["против"], k["не знаю"])


def council_decide(data, key, name, n, outcome, by=None):
    """The outcome of topic n, written by the one who raised it, or by any member once someone spoke on it."""
    outcome = " ".join(str(outcome or "").split()).strip("'\" ")
    key = str(key)

    def fn(b):
        c, v = _council(b, key, n)
        if c is None:
            return None, v
        if c.get("decided") or c.get("dropped"):
            return None, "вопрос №%s уже %s" % (n, "решён" if c.get("decided") else "снят")
        if not outcome:
            return None, "какой итог? сход решено %s '<итог>'" % n
        if c.get("byWho") != key and not c.get("opinions") and c.get("byWho") in people(b, v["id"]):
            return None, "по №%s ещё никто не высказался — решать рано (поднял(а) %s)" % (n, c.get("by"))
        c.update(decided=round(time.time()), outcome=outcome, decidedBy=name)
        _clog(b, key, name, "сход «%s» решил по №%s «%s»: %s (%s; записал(а) %s)" % (
            v["name"], n, c["topic"], outcome, council_count(c).rstrip("."), by or name), v["id"])
        _council_keep(v)
        return "decided", "решено по №%s: %s" % (n, outcome)
    return _change(data, fn)


def council_drop(data, key, name, n, why="", by=None):
    """Topic n taken off: by the one who raised it, or by any member when that one lives here no more."""
    key = str(key)

    def fn(b):
        c, v = _council(b, key, n)
        if c is None:
            return None, v
        if c.get("decided") or c.get("dropped"):
            return None, "вопрос №%s уже %s" % (n, "решён" if c.get("decided") else "снят")
        if c.get("byWho") != key and c.get("byWho") in people(b, v["id"]):
            return None, "снять №%s может тот, кто его поднял (%s); договорились — сход решено %s '<итог>'" % (n, c.get("by"), n)
        c.update(dropped=round(time.time()), dropWhy=" ".join(str(why or "").split()), droppedBy=name)
        _clog(b, key, name, "%s снимает со схода №%s «%s»%s" % (name, n, c["topic"], ": " + why if why else ""), v["id"])
        _council_keep(v)
        return "dropped", "снят №%s" % n
    return _change(data, fn)


def _council_keep(v):
    closed = [c for c in v.get("councils") or [] if c.get("decided") or c.get("dropped")]
    for c in closed[:-COUNCILS_KEEP]:
        v["councils"].remove(c)


# ---- judgement and exile (docs/soul.md «3а», 2: «обида, суд и изгнание на сходе»): the code never exiles anyone by itself.
# A member is sent away only when the council decided so in words that name it, or when the founder or the elder says
# so and at least one other member stood «за» on the council's question about it.

EXILE_WORDS = re.compile(r"(изгн|изгон|выгн|выгон|прогн|прогон|высел|выслать|прочь|вон из|пусть уход|уйти из|покинуть "
                         r"деревн|отлуч)", re.I)
NOT_EXILE = re.compile(r"(\bне\s+(изгн|изгон|выгн|выгон|прогн|прогон|высел|высыла|отлуч)|оставить|оставляем|остаётся|"
                       r"остается|простить|прощаем|простили)", re.I)


def names_member(text, name):
    """The words name member `name` in some case of it («Вышату», «Вышаты», «Тихона»; a player's name as it is)."""
    t = _norm(text)
    n = _norm(name)
    if not n or not t:
        return False
    if re.search(r"(?<![а-яёa-z0-9])" + re.escape(n) + r"(?![a-z0-9])", t):
        return True
    first = n.split()[0]
    stem = first[:-1] if len(first) > 3 and first[-1] in "аяьйоеиы" else first
    return bool(re.search(r"(?<![а-яёa-z0-9])" + re.escape(stem) + r"[а-яё]{0,3}(?![а-яёa-z0-9])", t))


def _exile_ground(b, v, key, cand, cname):
    """Why member key may send cand away from village v, in words (None and why not, otherwise)."""
    for c in reversed(v.get("councils") or []):
        out = str(c.get("outcome") or "")
        if c.get("decided") and names_member(out, cname) and EXILE_WORDS.search(out) and not NOT_EXILE.search(out):
            return "решение схода №%s: %s" % (c["n"], out[:120]), None
    m = b["members"].get(str(key)) or {}
    elder = (v.get("founded") or {}).get("who") == str(key) or is_elder(m)
    if not elder:
        return None, ("изгнать может только сход: вопрос о %s (сход 'Изгнать ли %s? …'), жители высказываются, потом "
                      "решение словами — сход решено N 'изгнать %s: за что'. Или слово основателя или старосты, когда хоть кто-то "
                      "из живущих сказал «за»" % (cname, cname, cname))
    ppl = people(b, v["id"])
    for c in reversed(v.get("councils") or []):
        if c.get("dropped") or not names_member("%s %s" % (c.get("topic") or "", c.get("outcome") or ""), cname):
            continue
        agreed = [op.get("name") or member_name(b, k) for k, op in (c.get("opinions") or {}).items()
                  if k not in (str(key), str(cand)) and op.get("stand") == "за" and k in ppl]
        if agreed:
            return "слово %s, на сходе №%s «за»: %s" % ("основателя" if (v.get("founded") or {}).get("who") == str(key)
                                                       else "старосты", c["n"], ", ".join(agreed)), None
    return None, ("твоего слова мало: нужен хоть один житель «за» на сходе о %s — подними вопрос (сход 'Изгнать ли %s? …') "
                  "и дождись, кто что скажет" % (cname, cname))


def exile(data, key, name, cand, cname, why, by=None, after=None):
    """Member key sends cand (a resident or a player) away from key's village for why — only on the council's ground
    (_exile_ground). cand lives in no village afterwards; its home, bed and furniture there are its no more; its claims
    there are let go (ownership.py); a resident is told in words and remembers it. Returns (state, text). after(data, cand,
    name, why, info): what the exile does outside the board (claims let go, the resident told) — handles_village gives it."""
    key, cand = str(key), str(cand)
    why = " ".join(str(why or "").split()).strip("'\" ")
    if not why:
        return None, "за что? деревня изгнать %s '<за что>'" % cname

    def fn(b):
        v = home_village(b, key)
        if not v:
            return None, "%s не живёт ни в какой деревне — изгонять неоткуда" % name, None
        if cand == key:
            return None, "себя не изгоняют — уйти можно самому: деревня уйти 'почему'", None
        if _vid(b, b["members"].get(cand)) != v["id"]:
            return None, "%s не живёт в «%s»" % (cname, v["name"]), None
        ground, err = _exile_ground(b, v, key, cand, cname)
        if not ground:
            return None, err, None
        m = b["members"][cand]
        had_home = bool(m.get("home"))
        rec = {"village": v["id"], "name": v["name"], "t": round(time.time()), "why": why, "exiled": True, "by": name,
               "ground": ground}
        m.pop("village", None)
        m.pop("plot", None)
        m["left"] = rec
        m.setdefault("exiled", []).append(rec)
        del m["exiled"][:-10]
        m["home"] = None
        m.pop("bed", None)
        m.pop("furniture", None)
        _prune(v)
        for k in ("requests", "invites"):
            if v.get(k):
                v[k] = [r for r in v[k] if r.get("who") != cand]
        _clog(b, key, name, "%s изгнан(а) из деревни «%s»: %s (%s)%s" % (cname, v["name"], why, ground, _writ(by, name)),
              v["id"], for_=cand)
        return "exiled", None, {"vid": v["id"], "vname": v["name"], "ground": ground, "home": had_home}
    state, err, info = _change(data, fn)
    if state is None:
        return None, err
    if after:
        after(data, cand, name, why, info)
    tail = " Игрок доску не видит — он узнает, только если ему сказать." if is_player(cand) else ""
    return "exiled", "%s больше не живёт в «%s» — изгнан(а): %s (%s)%s.%s" % (
        cname, info["vname"], why, info["ground"], "; дом свободен" if info["home"] else "", tail)


# ---- the community in words: for the soul's turn (soul_line), the `деревня` and `сход` verbs, the lead's wakes ----

def bot_names(data):
    """{bot id as text: name} of claudebots/bots.json."""
    try:
        return {str(e["id"]): e.get("name") or str(e["id"])
                for e in jsonio.read(os.path.join(_dir(data), "bots.json"), {}, kind=dict).get("bots") or []}
    except (KeyError, TypeError, AttributeError):
        return {}


def _board(data_or_board):
    if isinstance(data_or_board, dict) and "members" in data_or_board and "villages" in data_or_board:
        return data_or_board
    return load(data_or_board)


def _who_line(b, key, m, names):
    """A member in words: «Тихон — плотник», «игрок PlayerA»."""
    nm = member_name(b, key, names)
    c = calling(m)
    return ("игрок " if is_player(key) else "") + nm + (" — " + c[:60] if c else "")


def _purpose_words(v, n=120):
    p = (v or {}).get("purpose") or {}
    t = " ".join(str(p.get("text") or "").split()).rstrip(".")
    return (t[:n - 1] + "…") if len(t) > n else t


def _rough(here, there):
    """How far and which way, roughly: «≈3 км к юго-западу», «рядом»."""
    if not here or not there:
        return ""
    dx, dz = there[0] - here[0], there[-1] - here[-1]
    d = math.hypot(dx, dz)
    if d < 60:
        return "рядом"
    ways = ["к югу", "к юго-востоку", "к востоку", "к северо-востоку", "к северу", "к северо-западу", "к западу",
            "к юго-западу"]          # +z is south, +x east in the game
    way = ways[int(round(math.atan2(dx, dz) / (math.pi / 4))) % 8]
    far = "≈%d км" % round(d / 1000) if d >= 1500 else "≈%d сотен шагов" % max(1, round(d / 100))
    return "%s %s" % (far, way)


def news_for(data, key, since):
    """Community lines of the log after `since` that concern member key: of its village by others, and those for it
    (a call, an answer to its request) from anywhere. [(t, text)]."""
    b = _board(data)
    key = str(key)
    vid = _vid(b, b["members"].get(key))
    out = []
    for e in b["log"]:
        if e.get("kind") != "community" or float(e.get("t") or 0) <= since:
            continue
        if e.get("for") == key and e.get("who") != key or (vid is not None and e.get("place") == vid and e.get("who") != key):
            out.append((e["t"], e["text"]))
    return out


def _councils_words(v, people_n, n=3):
    out = []
    for c in open_councils(v)[:n]:
        k = len(c.get("opinions") or {})
        out.append("№%s «%s» — %s" % (c["n"], c["topic"][:80], "высказались %d из %d" % (k, people_n) if k else "пока никто не высказался"))
    return out


def _commune_on(v):
    try:
        import commune
        return commune.is_on(v)
    except Exception:      # noqa: BLE001
        return False


def soul_line(data, bot_id):
    """The village part of a soul's turn, in words, at most 600 characters: why its village is, who lives there, what it
    lacks, who asks in or was called, the council's open questions with how many spoke. Outside a village: where it lives,
    who calls it, its own requests, the villages there are. No coordinates."""
    b = _board(data)
    names = bot_names(data) if not isinstance(data, dict) else {}
    key = str(bot_id)
    m = b["members"].get(key) or {}
    v = village_of(b, _vid(b, m))
    out = []
    if v:
        ppl = people(b, v["id"])
        out.append("Деревня «%s»%s." % (v["name"], " — зачем: " + _purpose_words(v) if _purpose_words(v) else ""))
        if _commune_on(v):          # (commune.py, «Брод» №24)
            out.append("В деревне всё общее: без счёта, кто что взял и кто кому должен.")
        who = [_who_line(b, k, mm, names) for k, mm in sorted(ppl.items(), key=lambda kv: (is_player(kv[0]), kv[0])) if k != key]
        out.append("Живут с тобой: %s." % ", ".join(who) if who else "Ты в ней один.")
        need = [" ".join(str(x.get("what") or "").split())[:50] for x in v.get("needs") or [] if not x.get("done")][-3:]
        if need:
            out.append("Не хватает: %s." % "; ".join(need))
        reqs = open_requests(v)
        if reqs:
            out.append("Просятся жить: %s." % ", ".join("%s (№%s)" % (r["name"], r["n"]) for r in reqs[:3]))
        invs = open_invites(v)
        if invs:
            out.append("Позвали: %s." % ", ".join(r["name"] for r in invs[:3]))
        cs = _councils_words(v, len(ppl))
        if cs:
            out.append("Сход: %s." % "; ".join(cs))
    else:
        left = m.get("left")
        if left and left.get("exiled"):
            out.append("Ты не живёшь ни в какой деревне: из «%s» тебя изгнали%s." % (
                left.get("name"), " — " + left["why"][:80] if left.get("why") else ""))
        elif left:
            out.append("Ты не живёшь ни в какой деревне (прежняя — «%s»%s)." % (left.get("name"), "; ушёл(а): " + left["why"][:80]
                                                                              if left.get("why") else ""))
        else:
            out.append("Ты живёшь на базе игрока — это не деревня." if has_base(b) else "Ты не живёшь ни в какой деревне — сам(а) по себе.")
    calls = [(o, r) for o in b["villages"] if o is not v for r in open_invites(o) if r.get("who") == key]
    if calls:
        out.append("Тебя зовут жить: %s." % "; ".join("в «%s» (%s%s)" % (o["name"], r["by"], ": " + r["why"][:60] if r.get("why") else "")
                                                      for o, r in calls[:3]))
    asks = [o["name"] for o in b["villages"] if o is not v for r in open_requests(o) if r.get("who") == key]
    if asks:
        out.append("Ты просишься в «%s» — ждёшь ответа." % "», «".join(asks))
    if not v:
        vs = ["«%s» (%s)" % (o["name"], _people_count(len(people(b, o["id"])))) for o in b["villages"]]
        if vs:
            out.append("Деревни: %s." % ", ".join(vs))
    for t, text in news_for(b, key, time.time() - 86400)[-2:]:
        if "отказывает" in text and text not in " ".join(out):
            out.append("Недавно: %s." % text)
    s = " ".join(out)
    return s if len(s) <= 600 else s[:599].rstrip() + "…"


def _people_count(n):
    if n == 0:
        return "пусто"
    if n % 10 == 1 and n % 100 != 11:
        return "%d житель" % n
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "%d жителя" % n
    return "%d жителей" % n


def community_text(data, key, here=None):
    """The `деревня` verb's answer: member key's village in words — why it is, who founded it, its members (residents and
    players) with the hats they took, open requests and calls, the council's open questions, its needs and its projects;
    or, outside a village, where it lives, who calls it and the villages there are (roughly how far, from here). Lines."""
    b = _board(data)
    names = bot_names(data) if not isinstance(data, dict) else {}
    key = str(key)
    m = b["members"].get(key) or {}
    v = village_of(b, _vid(b, m))
    if not v:
        out = [soul_line(data, key)]
        for o in b["villages"]:
            out.append(village_words(b, o, names, here))
        return out
    out = [village_words(b, v, names, None, mine=True)]
    reqs = open_requests(v)
    if reqs:
        out.append("Просятся жить (деревня принять <кто> | деревня отказать <кто> 'почему'): " + "; ".join(
            "%s — %s (%s)" % (r["name"], r.get("why") or "без слов", ago(time.time() - r["t"])) for r in reqs))
    invs = open_invites(v)
    if invs:
        out.append("Позвали жить: " + "; ".join("%s (звал(а) %s%s)" % (r["name"], r["by"], ": " + r["why"] if r.get("why") else "")
                                                 for r in invs))
    cs = open_councils(v)
    if cs:
        out.append("Сход (сход за|против|воздержусь N 'почему'; сход решено N '<итог>'):")
        for c in cs:
            ops = c.get("opinions") or {}
            out.append("  №%s «%s» — поднял(а) %s; %s%s" % (
                c["n"], c["topic"], c.get("by"), council_count(c),
                " " + "; ".join("%s: %s%s" % (o.get("name"), o.get("stand"), " — " + o["why"][:60] if o.get("why") else "")
                                for o in ops.values()) if ops else ""))
    need = [x for x in v.get("needs") or [] if not x.get("done")]
    if need:
        out.append("Нужды на доске: " + "; ".join("%s (%s)" % (" ".join(str(x.get("what") or "").split())[:80], x.get("by") or "?")
                                                  for x in need[-6:]))
    pb = projects_brief(v)
    if pb:
        out.append(pb)
    others = [o for o in b["villages"] if o is not v]
    if others:
        out.append("Другие деревни: " + ", ".join("«%s» (%s)" % (o["name"], _people_count(len(people(b, o["id"])))) for o in others))
    return out


def village_words(b, v, names=None, here=None, mine=False):
    """One village in words: its name, why, who founded it, who lives there with their hats; how far from here."""
    ppl = people(b, v["id"])
    f = v.get("founded") or {}
    head = "%s «%s»%s" % ("Твоя деревня" if mine else "Деревня", v["name"], (" (" + _rough(here, v["center"]) + ")") if here else "")
    bits = []
    if _purpose_words(v, 200):
        bits.append("зачем: " + _purpose_words(v, 200))
    if f.get("by"):
        bits.append("основал(а) %s %s" % (f["by"], ago(time.time() - float(f.get("t") or time.time()))))
    who = [_who_line(b, k, mm, names) for k, mm in sorted(ppl.items(), key=lambda kv: (is_player(kv[0]), kv[0]))]
    bits.append("живут: " + ", ".join(who) if who else "никто не живёт")
    if not mine and open_councils(v):
        bits.append("на сходе вопросов: %d" % len(open_councils(v)))
    return head + " — " + "; ".join(bits) + "."


def council_text(data, key):
    """The `сход` verb's answer: the open questions of member key's village with every stand, and the last outcomes."""
    b = _board(data)
    v = home_village(b, key)
    if not v:
        return ["Сход бывает у деревни, а ты не живёшь ни в одной."]
    ppl = people(b, v["id"])
    out = []
    cs = open_councils(v)
    if not cs:
        out.append("На сходе «%s» открытых вопросов нет (поднять: сход '<вопрос>')." % v["name"])
    for c in cs:
        ops = c.get("opinions") or {}
        silent = [member_name(b, k) for k in ppl if k not in ops]
        out.append("№%s «%s» — поднял(а) %s %s. %s" % (c["n"], c["topic"], c.get("by"), ago(time.time() - c["t"]), council_count(c)))
        for o in ops.values():
            out.append("  %s: %s%s" % (o.get("name"), o.get("stand"), " — " + o["why"] if o.get("why") else ""))
        if silent:
            out.append("  не высказались: " + ", ".join(silent))
    done = [c for c in v.get("councils") or [] if c.get("decided")][-3:]
    if done:
        out.append("Решено: " + "; ".join("№%s «%s» — %s" % (c["n"], c["topic"][:60], c.get("outcome")) for c in done))
    return out


# ---- what a bot does on the board ----

# No roles (28.11): a member's calling is its own words of who it takes itself to be — roleplay, never a limit
# (docs/soul.md «Кем себя считает»). `calling '<слова>'` writes them (the resident itself, or the admin in the panel),
# `calling -` takes them off.
NO_CALLING = ("none", "нет", "-", "снять", "off", "")


def set_calling(data, bot, name, text, by=""):
    text = " ".join(str(text or "").split())
    text = "" if text.lower() in NO_CALLING else text[:CALLING_MAX]

    def fn(b):
        m = _member(b, bot, name)
        old = calling(m)
        if text == old:
            return None
        if text:
            m["calling"] = text
            _log(b, bot, name, "считает себя: %s%s" % (text, " (%s)" % by if by else ""))
        else:
            m.pop("calling", None)
            _log(b, bot, name, "о себе больше ничего не пишет%s" % (" (%s)" % by if by else ""))
        return None
    return _change(data, fn)


def set_elder(data, bot, name, on=True, by="админ"):
    """The admin gives a resident the office of its village's head (or takes it off)."""
    def fn(b):
        m = _member(b, bot, name)
        if bool(on) == is_elder(m):
            return None
        if on:
            m.update(elder=True, elderSince=round(time.time()))
            _log(b, bot, name, "староста деревни (%s)" % by)
        else:
            m.pop("elder", None)
            m.pop("elderSince", None)
            _log(b, bot, name, "больше не староста (%s)" % by)
        return None
    return _change(data, fn)


def set_doing(data, bot, name, text):
    def fn(b):
        m = _member(b, bot, name)
        m.update(doing=text, doingAt=round(time.time()))
        return None
    return _change(data, fn)


def set_home(data, bot, name, pos):
    def fn(b):
        m = _member(b, bot, name)
        m["home"] = pos
        _log(b, bot, name, "дом: %s" % " ".join(str(v) for v in pos))
        return None
    return _change(data, fn)


def set_camp(data, bot, name, pos):
    """Where a resident with no village chose to settle ([x, z]): its own hut goes by it (routine.Ctx.hut_center; 21.10
    the player: «Дом без деревни строить можно и если нпс захочет возвести дом, пускай это делает»)."""
    def fn(b):
        _member(b, bot, name)["camp"] = [int(pos[0]), int(pos[-1])]
        return None
    return _change(data, fn)


def clear_home(data, bot, name, why):
    """The home is no more (taken down): the resident is homeless again, and the carpenter builds it a new one."""
    def fn(b):
        m = _member(b, bot, name)
        if m.get("home") is None:
            return None
        m["home"] = None
        _log(b, bot, name, "дома нет: %s" % why)
        return None
    return _change(data, fn)


def _overlap(a, c):
    return not (a[2] < c[0] or c[2] < a[0] or a[3] < c[1] or c[3] < a[1])


def claim_plot(data, bot, name, area, purpose, extra=None):
    """extra: more fields of the plot's row (a garden of 3 × 3 modules: {"modules": true} — gardensite, №72)."""
    x1, z1, x2, z2 = (int(v) for v in area)
    area = [min(x1, x2), min(z1, z2), max(x1, x2), max(z1, z2)]
    if area[2] - area[0] > 64 or area[3] - area[1] > 64:
        return "a plot of at most 64 blocks a side"

    def fn(b):
        for _, pl in _places(b):            # the ground is one for all places
            for p in pl["plots"]:
                if _overlap(area, p["area"]) and str(p.get("bot")) != str(bot):
                    return "overlaps plot %s of %s (%s)" % (p["id"], p.get("name"), p.get("purpose"))
        pid = b["next"]
        b["next"] += 1
        row = {"id": pid, "bot": bot, "name": name, "area": area, "purpose": purpose or "участок", "at": round(time.time())}
        row.update(extra or {})
        _place(b, place_of(b, bot))["plots"].append(row)
        _member(b, bot, name)["plot"] = pid
        _log(b, bot, name, "занимает участок %s (%s) под «%s»" % (pid, " ".join(str(v) for v in area), purpose or "участок"))
        return None
    return _change(data, fn)


def free_plot(data, bot, name, pid):
    def fn(b):
        for vid, pl in _places(b):
            p = next((p for p in pl["plots"] if p["id"] == pid), None)
            if p is None:
                continue
            if bot is not None and str(p.get("bot")) != str(bot):
                return "plot %s is %s's, not yours" % (pid, p.get("name"))        # the admin (bot=None) frees any
            pl["plots"].remove(p)
            for m in b["members"].values():
                if m.get("plot") == pid:
                    m.pop("plot", None)
            _log(b, bot, name, "освобождает участок %s" % pid, vid)
            return None
        return "no plot %s" % pid
    return _change(data, fn)


def set_plot_area(data, pid, area, by="админ"):
    """The admin drags a plot's edge on the panel's map (18.10): its new corners [x1, z1, x2, z2]. The same limits as a claim:
    at most 64 blocks a side, not over another bot's plot. Returns an error (in Russian: the panel shows it) or None."""
    try:
        x1, z1, x2, z2 = (int(v) for v in area)
    except (TypeError, ValueError):
        return "Границы участка — четыре числа: x1, z1, x2, z2"
    area = [min(x1, x2), min(z1, z2), max(x1, x2), max(z1, z2)]
    if area[2] - area[0] > 64 or area[3] - area[1] > 64:
        return "Участок — не больше 65 блоков в сторону"

    def fn(b):
        for vid, pl in _places(b):
            p = next((p for p in pl["plots"] if p["id"] == pid), None)
            if p is None:
                continue
            for _, other in _places(b):         # the ground is one for all places
                for q in other["plots"]:
                    if q is not p and _overlap(area, q["area"]) and str(q.get("bot")) != str(p.get("bot")):
                        return "Заходит на участок %s (%s, %s)" % (q["id"], q.get("name"), q.get("purpose"))
            if p["area"] == area:
                return None
            old = p["area"]
            p["area"] = area
            _log(b, None, by, "меняет границы участка %s (%s): %s → %s" % (
                pid, p.get("name"), " ".join(map(str, old)), " ".join(map(str, area))), vid)
            return None
        return "Участка %s нет" % pid
    return _change(data, fn)


def add_need(data, bot, name, what, place=None):
    """What the bot's place (the admin's: the given one) needs; returns its number."""
    def fn(b):
        vid = _which(b, bot, place)
        nid = b["next"]
        b["next"] += 1
        _place(b, vid)["needs"].append({"id": nid, "what": what, "by": name, "bot": bot, "at": round(time.time()), "done": False})
        _log(b, bot, name, "нужно: %s" % what, vid)
        return nid
    return _change(data, fn)


def done_need(data, bot, name, nid):
    def fn(b):
        for vid, pl in _places(b):
            n = next((n for n in pl["needs"] if n["id"] == nid), None)
            if n is None:
                continue
            n.update(done=True, doneBy=name, doneAt=round(time.time()))
            pl["needs"] = [x for x in pl["needs"] if not x.get("done") or time.time() - x.get("doneAt", 0) < 86400]
            _log(b, bot, name, "сделано: %s" % n["what"], vid)
            return None
        # A want (what the bot asks of its neighbours) has its number too: `need done N` closes its own by that number
        # (14.11 Гостомысл: «no need 99/100» — the numbers of his wants)
        for vid, pl in _places(b):
            w = next((w for w in pl.get("wants") or [] if w.get("id") == nid and str(w.get("for")) == str(bot)), None)
            if w is not None:
                pl["wants"] = [x for x in pl["wants"] if x is not w]
                _log(b, bot, name, "больше не прошу: %s ×%s" % (w.get("item"), w.get("n")), vid)
                return None
        return "no need %s (нужды с таким номером нет; просьбу к соседям закрывает `todo done <вещь>` или `need done <её номер>`)" % nid
    return _change(data, fn)


STYLE_PARTS = ("walls", "roof", "floor", "foundation")


def style_part(value):
    """'logs:oak' -> {"kind": "logs", "material": "oak"}; 'thatch' -> {"kind": "thatch"}; a block code stays a code."""
    v = str(value).strip()
    if not v:
        return None
    if ":" in v and "-" not in v.split(":", 1)[0]:
        kind, mat = v.split(":", 1)
        return {"kind": kind.strip(), "material": mat.strip()} if mat.strip() else {"kind": kind.strip()}
    if "-" in v:
        return v                    # a block code, as it is
    return {"kind": v}


def part_text(p):
    if not p:
        return "—"
    if isinstance(p, str):
        return p
    return p.get("kind", "?") + (" (%s)" % p["material"] if p.get("material") else "")


def set_style(data, bot, name, fields, place=None):
    """The place's building style: name, text, walls/roof/floor/foundation, accents, roofShape, height (house.py reads it)."""
    def fn(b):
        vid = _which(b, bot, place)
        pl = _place(b, vid)
        st = dict(pl.get("style") or {})
        for k, v in fields.items():
            if k in STYLE_PARTS:
                st[k] = style_part(v)
            elif k == "accents":
                st[k] = [x for x in (style_part(a) for a in (v if isinstance(v, list) else str(v).split(","))) if x]
            elif k == "height":
                try:
                    st[k] = max(2, min(8, int(v)))
                except (TypeError, ValueError):
                    pass
            elif k in ("name", "text", "roofShape"):
                st[k] = str(v).strip()
            elif k in ("rock", "clay"):
                # The village's stone (cobble, foundations, chimneys, cellars) and its clay's colour (tiles): what was
                # found round it, chosen by the builder (12.11: no granite and no red clay of the code's own).
                w = str(v or "").strip().lower()
                if k == "clay":
                    w = CLAY_WORDS.get(w, w)
                if k == "rock" and re.fullmatch(r"[a-z]+", w) or k == "clay" and w in ("blue", "red", "fire"):
                    st[k] = w
                elif not w:
                    st.pop(k, None)
        st["by"], st["at"] = name, round(time.time())
        pl["style"] = st
        _log(b, bot, name, "стиль: %s" % (st.get("name") or style_text(st)), vid)
        return None
    return _change(data, fn)


def style_text(st):
    if not st:
        return ""
    bits = ["стены: " + part_text(st.get("walls")), "крыша: " + part_text(st.get("roof")) + (" (%s)" % st["roofShape"] if st.get("roofShape") else ""),
            "пол: " + part_text(st.get("floor")), "фундамент: " + part_text(st.get("foundation"))]
    if st.get("accents"):
        bits.append("отделка: " + ", ".join(part_text(a) for a in st["accents"]))
    if st.get("height"):
        bits.append("высота стен %s" % st["height"])
    if st.get("rock"):
        bits.append("камень: %s" % st["rock"])
    if st.get("clay"):
        bits.append("глина: %s" % st["clay"])
    return "; ".join(bits)


CLAY_WORDS = {"синяя": "blue", "синий": "blue", "голубая": "blue", "красная": "red", "красный": "red",
              "огнеупорная": "fire", "огнеупорный": "fire", "огненная": "fire"}


def set_land(data, vid, land, by=None):
    """What a look round the village's middle (the survey: stylework.land_counts) found: trees, rock, clay, sand, reeds,
    grass — the village's style is made of it (stylework.facts). Merged with the looks before (counts summed, up to 12
    looks kept by place); {"failed": True} marks a look that did not go (the routine does not wait for it forever)."""
    def fn(b):
        v = village_of(b, vid)
        if v is None:
            return None
        old = v.get("landSeen") or {}
        if land.get("failed"):
            v["landSeen"] = dict(old, failedAt=round(time.time()), fails=int(old.get("fails") or 0) + 1)
            return None
        new = {"at": round(time.time()), "looks": (list(old.get("looks") or []) + [land.get("where")])[-12:]}
        for key in ("trees", "rock", "bare", "clay", "sand", "gravel"):
            got = dict(old.get(key) or {})
            for k, n in (land.get(key) or {}).items():
                got[k] = int(got.get(k, 0)) + int(n)
            new[key] = got
        for key in ("reeds", "grass", "soil", "water", "peat", "flint"):
            new[key] = int(old.get(key) or 0) + int(land.get(key) or 0)
        if by:
            new["by"] = by
        v["landSeen"] = new
        return None
    return _change(data, fn)


def style_line(b, vid=None):
    st = _place(b, vid).get("style")
    if not st:
        # 22.11.2026: стиль пересматривает архитектор — residents read it as the village's given look, not their choice
        return ("Стиль %s ещё не сложился: строитель осматривает округу (survey); как осмотрит и порода леса будет "
                "выбрана, стиль сложится из местных материалов, и новые постройки строятся в нём." % (
                    "деревни" if village_of(b, vid) else "базы"))
    return ("Стиль %s «%s» — в нём строятся новые постройки (`стиль` покажет подробно): %s%s" % (
        "деревни" if village_of(b, vid) else "базы", st.get("name") or "без названия", style_text(st),
        ". " + st["text"] if st.get("text") else ""))


def style_for(data, bot):
    """The building style of the bot's place (house.py, architect.py), {} when none was chosen."""
    b = load(data)
    return _place(b, place_of(b, bot)).get("style") or {}


# ---- the diary ----

def _diary(data, bot):
    return os.path.join(_dir(data), str(bot), "brain", "diary.md")


def diary_add(data, bot, text):
    path = _diary(data, bot)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write("- %s · %s\n" % (time.strftime("%d.%m %H:%M"), text.strip().replace("\n", " ")))


def diary_read(data, bot, n=40):
    try:
        with open(_diary(data, bot), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    return lines[-n:]


def diary_aged(data, bot, n=6, now=None):
    """The last diary lines with how long ago each was written («3 ч назад»): a turn reads them as the past, not as what
    to do (11.10 Тихон twice told the player the store lacked its roof, from a line written before he built it)."""
    now = now or time.time()
    out = []
    year = time.localtime(now).tm_year
    for line in diary_read(data, bot, n):
        m = re.match(r"^- (\d\d)\.(\d\d) (\d\d):(\d\d) · (.*)$", line)
        if not m:
            out.append(line)
            continue
        try:
            t = time.mktime((year, int(m.group(2)), int(m.group(1)), int(m.group(3)), int(m.group(4)), 0, 0, 0, -1))
        except (OverflowError, ValueError):
            out.append(line)
            continue
        if t > now + 86400:
            t = time.mktime((year - 1, int(m.group(2)), int(m.group(1)), int(m.group(3)), int(m.group(4)), 0, 0, 0, -1))
        out.append("- (%s) %s" % (ago(now - t), m.group(5)))
    return out


def ago(s):
    s = max(0, s)
    if s < 90:
        return "только что"
    if s < 3600:
        return "%d мин назад" % (s // 60)
    if s < 86400:
        return "%d ч назад" % (s // 3600)
    return "%d дн назад" % (s // 86400)


# ---- a bot's own errands (todo): what it took on, apart from the diary of what happened ----

TODO_TTL = 4 * 3600         # an errand not done in this long is dropped (noted in the diary): it is no news any more


def _todo(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "todo.json")


def todo_list(data, bot):
    """The bot's errands, oldest first; those older than TODO_TTL are dropped (a diary line says so)."""
    path = _todo(data, bot)
    items = jsonio.read(path, [])
    now = time.time()
    old = [i for i in items if now - i.get("t", now) > TODO_TTL]
    if old:
        items = [i for i in items if i not in old]
        _todo_write(data, bot, items)
        for i in old:
            diary_add(data, bot, "снял дело по давности: %s" % i.get("text"))
    return items


def _todo_write(data, bot, items):
    jsonio.write(_todo(data, bot), items, indent=1)


def todo_add(data, bot, text, who=None):
    items = todo_list(data, bot)
    text = text.strip().replace("\n", " ")
    same = next((i for i in items if i["text"] == text), None)
    if same:
        return same["id"]
    nid = max([i["id"] for i in items] + [0]) + 1
    items.append({"id": nid, "text": text, "for": who, "t": round(time.time())})
    _todo_write(data, bot, items)
    return nid


def todo_done(data, bot, nid, why=None):
    """Takes errand nid off the list; the diary gets «сделал: …» (or «снял: … — why»). None when there is no such."""
    items = todo_list(data, bot)
    it = next((i for i in items if str(i["id"]) == str(nid)), None)
    if it is None:
        return None
    _todo_write(data, bot, [i for i in items if i is not it])
    diary_add(data, bot, ("снял дело: %s — %s" % (it["text"], why)) if why else ("сделал: %s" % it["text"]))
    return it


DOING_TTL = 2 * 3600        # «занят: …» on the board older than this is cleared (11.10 Добрыня's lay there since 18:59)


def my_errands(data, bot, board=None, now=None):
    """What the bot has on now, as lines for its turn: its errands (todo), its open needs and wants on the board, what it
    said it is busy with (cleared when stale)."""
    now = now or time.time()
    b = board or load(data)
    out = []
    for i in todo_list(data, bot):
        out.append("- дело №%s: %s%s (%s)" % (i["id"], i["text"], " — просил(а): " + i["for"] if i.get("for") else "", ago(now - i["t"])))
    m = (b.get("members") or {}).get(str(bot)) or {}
    if m.get("doing"):
        if now - float(m.get("doingAt") or 0) > DOING_TTL:
            def fn(bb):
                mm = (bb.get("members") or {}).get(str(bot))
                if mm:
                    mm.pop("doing", None)
                    mm.pop("doingAt", None)
                return None
            _change(data, fn)
        else:
            out.append("- занят (doing): %s (%s)" % (m["doing"], ago(now - float(m.get("doingAt") or now))))
    for _, pl in _places(b):
        for n in pl.get("needs") or []:
            if str(n.get("bot")) == str(bot) and not n.get("done"):
                out.append("- моя нужда на доске №%s: %s (%s; если больше не нужна, команда: `need done %s`)"
                           % (n["id"], n.get("what") or n.get("text"), ago(now - float(n.get("at") or now)), n["id"]))
        for w in pl.get("wants") or []:
            if str(w.get("for")) == str(bot) and not w.get("done"):
                # its handle shown: «todo done N» found no such errand (14.11 e75: Марфа tried to close «ящик Нараму» so)
                out.append("- прошу у соседей №%s: %s ×%s — %s (%s; если больше не нужно, команда: `need done %s` или `todo done %s`)" % (
                    w.get("id"), w.get("item"), w.get("n"), w.get("why") or "", ago(now - float(w.get("at") or now)),
                    w.get("id"), w.get("item")))
    return out


def my_wants(data, bot, board=None):
    """The bot's open wants on the board (what it asks of its neighbours)."""
    b = board or load(data)
    return [w for _, pl in _places(b) for w in pl.get("wants") or []
            if str(w.get("for")) == str(bot) and not w.get("done")]


# ---- a place's stores and what it means to keep in stock ----

def add_store(data, bot, name, pos, holds, kind="", place=None, **extra):
    """A store of the bot's place on the board: where (x,y,z), what is kept there; returns its number. extra: more of
    it (a vessel in the cellar: cellar, seal — the doorway's cells shut with stone, outside — where one stands)."""
    res = {}

    def fn(b):
        vid = _which(b, bot, place)
        stores = _place(b, vid).setdefault("stores", [])
        for s in stores:
            if s["pos"] == [int(v) for v in pos]:
                s.update({"holds": holds, "kind": kind or s.get("kind", ""), "by": name, "at": round(time.time())}, **extra)
                res["id"] = s["id"]
                _log(b, bot, name, "склад %s: теперь %s" % (s["id"], holds), vid)
                return
        sid = max([s["id"] for s in stores] + [0]) + 1
        stores.append(dict({"id": sid, "pos": [int(v) for v in pos], "holds": holds, "kind": kind, "by": name, "bot": bot,
                            "at": round(time.time())}, **extra))
        res["id"] = sid
        _log(b, bot, name, "новый склад %s: %s у %s" % (sid, holds, " ".join(str(int(v)) for v in pos)), vid)
    _change(data, fn)
    return res.get("id")


def mark_full(data, bot, name, what, place=None):
    """A resident's storeall found no room for some of its things (macros.storeall): the place's stores are full — the
    occupation «короб» weaves one more (25.10 Железный Брод: eight residents on one basket of 8 places)."""
    def fn(b):
        vid = _which(b, bot, place)
        _place(b, vid)["storesFull"] = {"at": round(time.time()), "by": name, "bot": bot, "what": list(what)[:6]}
    _change(data, fn)


def remove_store(data, bot, name, sid, place=None):
    res = {}

    def fn(b):
        vid = _which(b, bot, place)
        stores = _place(b, vid).setdefault("stores", [])
        s = next((s for s in stores if s["id"] == sid), None)
        if s is None:
            res["err"] = "нет склада %s" % sid
            return
        stores.remove(s)
        _log(b, bot, name, "склад %s убран с доски (%s)" % (sid, s.get("holds")), vid)
    _change(data, fn)
    return res.get("err")


def set_target(data, bot, name, what, n, why="", place=None):
    """How much of something the place means to keep in its stores (n=0 drops the target)."""
    def fn(b):
        vid = _which(b, bot, place)
        t = _place(b, vid).setdefault("targets", {})
        if n <= 0:
            t.pop(what, None)
            _log(b, bot, name, "запас %s больше не копим" % what, vid)
        else:
            t[what] = {"n": int(n), "why": why, "by": name, "at": round(time.time())}
            _log(b, bot, name, "копим %s: %s%s" % (what, n, " — " + why if why else ""), vid)
    _change(data, fn)


# ---- projects: buildings the place wants (11.10: the village grows by its needs, not by a fixed list) ----
# Anyone posts one — a resident's routine (the steward: a coop; the crafter: a smithy), an agent, the admin, the
# carpenter's own catalogue (routine.py GROWTH); the carpenter's routine takes them by prio and age: drafts it (its agent
# draws, else architect.py), gets the materials, builds, puts a box round it. Once it stands the one who ordered it fills
# it (troughs, a forge...): "fill" says what. A project is
# {"id", "kind", "title", "why", "for" (bot id or a player's name), "prio" 1 (urgent)..5, "state", "t",
#  ["near": [x, z]], ["ring": a word of RINGS: склад|дома|мастерские|вырубка], ["size": [w, d]], ["fill": [...]],
#  ["plan", "at", "builder", "tdone", "note"]}.

PROJECT_STATES = ("idea", "design", "gather", "build", "done", "dropped")
PROJECT_RU = {"idea": "задумано", "design": "чертёж", "gather": "материалы", "build": "стройка", "done": "готово",
              "dropped": "отменено"}
PROJECTS_KEEP = 40          # finished and dropped projects kept on the board


def project_add(data, vid, by, kind, title, why="", prio=3, near=None, ring=None, size=None, fill=None, who=None, **extra):
    """A building the place (vid; None: the base) wants; returns its id (an open one of the same kind and title: that
    one's id). by: who ordered it — a bot id or a player's name; who: the name for the log."""
    def fn(b):
        pl = _place(b, vid)
        ps = pl.setdefault("projects", [])
        same = next((p for p in ps if p["kind"] == kind and p.get("title") == title
                     and p.get("state") not in ("done", "dropped")), None)
        if same:
            return same["id"]
        pid = b["next"]
        b["next"] += 1
        p = {"id": pid, "kind": kind, "title": title, "why": why, "for": by, "prio": max(1, min(5, int(prio))),
             "state": "idea", "t": round(time.time())}
        if who and isinstance(by, int) and who != str(by):
            p["forName"] = who              # (by a bot's id: its name; by a player's or a resident's name: that name)
        if near:
            p["near"] = [int(near[0]), int(near[-1])]
        if ring:
            p["ring"] = ring
        if size:
            p["size"] = [int(size[0]), int(size[-1])]
        if fill:
            p["fill"] = list(fill)
        p.update({k: v for k, v in extra.items() if v is not None})
        ps.append(p)
        _log(b, by if isinstance(by, int) else None, who or str(by), "заказ %s: %s%s" % (pid, title, " — " + why if why else ""), vid)
        return pid
    return _change(data, fn)


def project_set(data, pid, who=None, **kv):
    """Changes a project (state, plan, at, builder, prio, note...); None, or what went wrong. A state of done or dropped
    is logged and stamped."""
    def fn(b):
        for vid, pl in _places(b):
            p = next((p for p in pl.get("projects") or [] if p["id"] == pid), None)
            if p is None:
                continue
            st = kv.get("state")
            if st and st not in PROJECT_STATES:
                return "state is one of " + ", ".join(PROJECT_STATES)
            was = p.get("state")
            p.update({k: v for k, v in kv.items() if v is not None})
            if kv.get("builder") is not None:       # (its name for the residents' line: whom to bring things — e16)
                p["builderName"] = ((b.get("members") or {}).get(str(kv["builder"])) or {}).get("name") or p.get("builderName")
            if st and st != was:
                p["tstate"] = round(time.time())
                if st in ("done", "dropped"):
                    p["tdone"] = round(time.time())
                if st in ("done", "dropped", "build"):
                    _log(b, None, who or "распорядок", "заказ %s «%s»: %s%s" % (pid, p.get("title"), PROJECT_RU[st],
                                                                            " — " + kv["note"] if kv.get("note") else ""), vid)
            closed = [x for x in pl["projects"] if x.get("state") in ("done", "dropped")]
            for x in closed[:-PROJECTS_KEEP]:
                pl["projects"].remove(x)
            return None
        return "no project %s" % pid
    return _change(data, fn)


def projects(place, states=("idea", "design", "gather", "build")):
    """A place's projects (its board or view) in the order they are taken: prio, then age."""
    return sorted((p for p in place.get("projects") or [] if not states or p.get("state") in states),
                  key=lambda p: (p.get("prio", 3), p.get("t", 0)))


PROJECT_BRIEF = {"road": "прямая дорога по участкам; осмотр/препятствие: дорога N", "pen": "забор или плетень с калиткой, без крыши", "yard": "плетень вокруг двора, без крыши",
                 "shelter": "навес на столбах", "smithy": "навес на столбах, крыша не горит", "kilnshed": "навес над печами, крыша не горит",
                 "stall": "навес-лавка со стойкой", "benches": "брёвна-лавки вокруг костра", "cellar": "погреб в породе, колодец с лестницей",
                 # (12.11: not «сруб» for all — the village's own style and what is round it say what the walls are)
                 "woodshed": "дровяник", "workshop": "мастерская", "coop": "маленький курятник", "barn": "амбар",
                 "house": "дом", "hut": "хижина", "longhouse": "длинный дом", "storehouse": "дом-склад"}


def projects_brief(place, n=5, me=None, mine=None):
    """The open projects as one line for an agent's turn: what each is, really (11.10 Тихон's agent took a garden's
    wattle for a roofed shed and asked everybody for logs and thatch the whole morning). me: the reader — its own
    projects read «ты строишь …», with mine {project id: what it holds of what it takes} (routine.build_need_text)."""
    ps = projects(place)[:n]
    if not ps:
        return ""
    # Who builds it and where its materials go (12.11 «Проба» e16: Марфа held 124 sticks for the garden's wattle and asked
    # players for two hours whom to give them — nothing said the builder was Ярополк). The builder itself is told it is
    # its own (12.11 20:31: Ярополк, holding 132 sticks, offered them «на плетень» to Лука as if someone else built it).
    def who(p):
        if p.get("builder") is None or p.get("state") not in ("design", "gather", "build"):
            return ""
        if me is not None and str(p["builder"]) == str(me):
            return ", СТРОИШЬ ТЫ САМ (распорядок собирает и строит)%s — материалы на него не отдавай" % (
                ": " + mine[p["id"]] if mine and mine.get(p["id"]) else "")
        name = p.get("builderName") or "житель %s" % p["builder"]
        return ", строит %s — материалы ему (`give player=%s what=…`, его просьбы на доске)" % (name, name)
    return "Заказы построек (строит плотник по очереди): " + "; ".join(
        "%s — %s, %s%s" % (p.get("title") or p["kind"], PROJECT_BRIEF.get(p["kind"], p["kind"]), PROJECT_RU.get(p.get("state"), p.get("state")),
                           who(p))
        for p in ps)


def project_line(p):
    """One project as a line of text."""
    who = p.get("forName") or p.get("for")
    # (the scale in words: 31.10 Железный Брод №26 the starosta gave the storehouse she wanted first «prio 5» — the last)
    return "%s. %s (%s, %s; заказал %s; срочность %s из 5, 1 — первым)%s" % (
        p["id"], p.get("title") or p["kind"], p["kind"], PROJECT_RU.get(p.get("state"), p.get("state")), who,
        p.get("prio", 3), " — " + p["why"] if p.get("why") else "")


# The village orders its own buildings when its residents stand idle and it has fewer homes than people (31.10 Железный
# Брод №26: «если жителям нечем заняться, пускай строят дома, типа склад, личные/общественные дома»): the
# store first, then the common house, then huts — one open order at a time, not again within AUTO_EVERY.
AUTO_BUILD = (("storehouse", "Общий склад", "запасам деревни — место под крышей: брёвна, глина, камень не по сумкам"),
              ("longhouse", "Общий дом", "общее жильё и сход деревни"),
              ("house", "Изба", "жильё жителям"))
AUTO_EVERY = 3600
AUTO_WAIT = 20 * 60     # the need «домов N на M» stands this long for the residents to order a building themselves
DWELLINGS = ("house", "hut", "longhouse")


def auto_need_text(homes, people, has_store):
    """The village's lack of homes as a fact on the board (12.11: no order of buildings told to the residents)."""
    return "домов %d на %d жителей%s; заказов построек на доске нет" % (homes, people, "" if has_store else ", склада нет")


def project_auto(data, vid, by, who, homes, people, idle=""):
    """No project open and homes < people: first the lack is posted as a need of the place (12.11: a need, not
    an order — the residents order what they want, `village project add`); nobody ordered anything in AUTO_WAIT — the
    autopilot orders the next of AUTO_BUILD itself, as before: (id, words) or None.
    homes: the residents' own homes and the dwellings built; idle: why the one who stood idle had nothing (the reason)."""
    if vid is None or homes >= people:
        return None
    pl = village_of(load(data), vid) or {}
    ps = pl.get("projects") or []
    if any(p.get("state") not in ("done", "dropped") and not p.get("road") for p in ps):
        return None
    if any(p.get("auto") and time.time() - float(p.get("t") or 0) < AUTO_EVERY for p in ps):
        return None                         # (one dropped a while ago: not posted again at once)
    built = {p.get("kind") for p in ps if p.get("state") == "done"}
    now = time.time()

    def post(b):
        v = village_of(b, vid)
        if v is None:
            return None
        an = v.get("autoNeed") or {}
        need = next((n for n in v.setdefault("needs", []) if n.get("id") == an.get("id") and not n.get("done")), None)
        text = auto_need_text(homes, people, "storehouse" in built)
        if need is None:
            nid = b["next"]
            b["next"] += 1
            v["needs"].append({"id": nid, "what": text, "by": who, "bot": by, "at": round(now), "done": False, "auto": True})
            _log(b, by, who, "нужно: %s" % text, vid)
            v["autoNeed"] = {"id": nid, "t": round(now)}
            return None
        need["what"] = text                 # the counts as they are now
        if now - float(an.get("t") or now) < AUTO_WAIT:
            return None
        need.update(done=True, doneBy=who, doneAt=round(now))
        v.pop("autoNeed", None)
        return need["id"]

    if _change(data, post) is None:
        return None
    kind, title, why = next((a for a in AUTO_BUILD if a[0] not in built), AUTO_BUILD[-1])
    if kind in DWELLINGS:
        why = "%s: домов %d на %d жителей" % (why, homes, people)
    why += "; " + idle if idle else ""
    pid = project_add(data, vid, by, kind, title, why, 3, who=who, auto=True)
    return pid, "заказ %s «%s» — %s" % (pid, title, why)


# ---- reading ----

def places_line(b, names):
    """Every place in one line: the base and the villages, with who lives there."""
    out = []
    for vid, _ in _places(b):
        who = ", ".join([names.get(k) or m.get("name") or k for k, m in sorted(residents(b, vid).items())]
                        + ["игрок " + member_name(b, k) for k in sorted(players(b, vid))]) or "никого"
        v = village_of(b, vid)
        out.append("%s%s — %s" % ("деревня %s «%s»" % (vid, v["name"]) if v else base_name(b),
                                  " (центр %s %s)" % tuple(v["center"]) if v else "", who))
    return "Места: " + "; ".join(out)


def summary(data, bots=None, bot=None, place=None):
    """The board of one place as text lines (for a bot's brain and ctl.py village): the bot's own place, or (bot None)
    the given one. bots: entries of claudebots/bots.json."""
    b = load(data)
    names = {str(x["id"]): x.get("name") for x in bots or []}
    v = view(b, bot, place)
    vid = v["id"]
    out = [places_line(b, names), place_line(b, vid)]
    if v["kind"] == "village":
        p = v.get("purpose") or {}
        out.append("Цель деревни: %s (записал %s %s)" % (purpose_text(p), p.get("by") or "?",
                                                          time.strftime("%d.%m", time.localtime(p.get("set") or 0)))
                   if p.get("text") else "Цель деревни не записана (админ: village purpose '<зачем деревня>' vid=%s)" % vid)
    out.append(style_line(b, vid))
    if v["kind"] == "village":
        vv = village_of(b, vid) or {}
        out.append("Порода леса деревни: %s" % ("%s — из неё рубят и строят (сменить: village wood <порода>)"
                                                % woods.wood_ru(vv["wood"]) if vv.get("wood") else
                                                "не выбрана — выбирает строитель (village wood <порода>) или староста "
                                                "(/деревня лес <порода>); до выбора распорядок не рубит и не строит"))
    out.append("Живут здесь (ролей нет: любое дело — любому; «кем себя считает» — их слова):")
    for k, m in sorted(v["members"].items(), key=lambda kv: kv[0]):
        line = "  %s %s%s%s" % (k, names.get(k) or m.get("name") or "?", ", староста" if is_elder(m) else "",
                               ": " + calling(m) if calling(m) else "")
        if m.get("doing"):
            line += "; занят: " + m["doing"]
        if m.get("home"):
            line += "; дом " + " ".join(str(x) for x in m["home"])
        if m.get("plot"):
            line += "; участок %s" % m["plot"]
        out.append(line)
    for k, m in sorted(v["players"].items()):
        out.append("  игрок %s%s: %s; в деревне %s" % (member_name(b, k), ", староста" if is_elder(m) else "", calling(m) or "—",
                                                     ago(time.time() - float(m.get("joined") or time.time()))))
    if not v["members"] and not v["players"]:
        out.append("  пока никого")
    if v["requests"] or v["invites"]:
        out.append("Просятся: %s; позвали: %s" % (", ".join(r["name"] for r in v["requests"]) or "никто",
                                                  ", ".join(r["name"] for r in v["invites"]) or "никого"))
    for c in v["councils"]:
        out.append("Сход №%s «%s» — %s" % (c["n"], c["topic"], council_count(c)))
    open_needs = [n for n in v["needs"] if not n.get("done")]
    out.append("Нужды:" if open_needs else "Нужды: нет записанных")
    for n in open_needs:
        out.append("  %s. %s (записал %s)" % (n["id"], n["what"], n.get("by") or "?"))
    if v["stores"]:
        out.append("Склады (store/take — с pos= этого места; что лежит — stock pos=… r=2):")
        for st in v["stores"]:
            out.append("  %s. %s: %s%s" % (st["id"], " ".join(str(x) for x in st["pos"]), st.get("holds") or "разное",
                                          " (" + st["kind"] + ")" if st.get("kind") else ""))
    else:
        out.append("Склады: на доске нет (построил склад — запиши: village store add x,y,z 'что в нём')")
    if v["targets"]:
        out.append("Запасы, которые копим (сравни со stock):")
        for what, t in sorted(v["targets"].items()):
            out.append("  %s: %s%s" % (what, t["n"], " — " + t["why"] if t.get("why") else ""))
    open_projects = projects(v)
    if open_projects:
        out.append("Заказы построек (village project …; строит плотник по срочности):")
        for p in open_projects:
            out.append("  " + project_line(p))
    if v["plots"]:
        out.append("Участки:")
        for p in v["plots"]:
            out.append("  %s. %s: %s (%s)" % (p["id"], p.get("name"), p.get("purpose"), " ".join(str(x) for x in p["area"])))
    if v["log"]:
        out.append("Последнее:")
        for e in v["log"][-8:]:
            out.append("  %s %s: %s" % (time.strftime("%H:%M", time.localtime(e["t"])), e.get("name") or e.get("bot"), e["text"]))
    return out
