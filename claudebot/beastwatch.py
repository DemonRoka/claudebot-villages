"""Where dangerous beasts were met lately, as the residents know it: seen, struck one of them, killed one (26.11 «Проба» e4:
Федот died twice in four minutes to spotted hyenas while scouting north-east of his village — the second time two minutes
after he had said «Гиена к северу … меня уже убила. К ней не подхожу»; the occupation's next leg and the routine went on
as if nothing had happened, and his bag lay where he fell).

A player who met a hyena does not walk the same way again a minute later, nor go out into the wild bare-handed right after it
killed him: he skirts the place, comes back later, or comes armed. So:

  - brains.take() hands every event here (note): a hostile creature noticed (Notices.cs, `hostile` or a beast's code), a
    blow from a creature (hurt, source Entity), a death by one («the bot died (… by <code>) at x y z») — each a mark on
    the server's one map claudebots/beasts.json, shared by all residents (what one saw the village knows: it is told);
  - a mark lives TTL seconds of its kind and covers RADIUS metres round it;
  - walks out into the wild (occupation.py «разведка», «поход», «разведка руды»; the routine's scouting rings) ask
    on_way(): a leg whose line passes a live mark goes another side or waits; wild_refuse() — a resident a beast killed
    lately and still without a real weapon (armed()), or one with a live mark at its feet, does not set out at all;
  - the agent's own `scout` is warned (macros.s_scout), never stopped: going there armed on purpose is its choice.

No beast is special here: the mod says which ones are hostile, the beasts' codes only add the dangerous kinds it may not.
"""
import math
import os
import re
import threading
import time

import jsonio

FILE = "beasts.json"            # claudebots/beasts.json: {"marks": [{kind, code, name, id, pos, t, bot, who}]}
TTL = {"seen": 600, "hurt": 900, "death": 1800}       # s a mark of that kind stays live
RADIUS = {"seen": 24, "hurt": 28, "death": 40}        # m round it a walk keeps away from
MERGE_S = 45                    # s: the same beast (id) seen again this soon — the one mark moved, not a new one
MERGE_M = 6                     # m: a death or a blow this near an earlier one of the same beast — the same place
KEEP = 160                      # marks kept at most (the oldest go first)
UNARMED_WAIT = 1200             # s after a death by a beast: no walk out into the wild without a real weapon
AT_FEET = 1.0                   # a beast seen within this share of its radius of the body: no setting out from here
AWAY_M = 5                      # m: from inside a mark's cover, a way that comes no nearer than this to it leads away
DANGER_CODE = re.compile(r"wolf|bear|drifter|locust|shiver|bowtorn|hyena|lion|tiger|eidolon|erel|hacked", re.I)
CREATURE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)+$")     # a creature's code (a player's name has no such shape)
DIED_RX = re.compile(r"^the bot died \(([^)]*?) by ([a-z][\w-]*)\) at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")
# A real weapon against a beast (manual/weapons.md): a spear (thrust 3.5 m, thrown), a blade; a bow or a sling with
# something to shoot. A knife, an axe, a shovel are tools: the beast's teeth reach the hand that holds them.
MELEE = re.compile(r"^(spear-|blade-)")
RANGED = ((re.compile(r"^bow-"), re.compile(r"^arrow-")), (re.compile(r"^sling"), re.compile(r"^stone-")))
NAMES = (("hyena", "гиена"), ("wolf", "волк"), ("bear", "медведь"), ("drifter", "дрифтер"), ("locust", "саранча"),
         ("shiver", "дрожь"), ("bowtorn", "лучник-тень"), ("pig", "кабан"), ("boar", "кабан"), ("sheep", "баран"),
         ("goat", "козёл"), ("moose", "лось"), ("elk", "лось"), ("deer", "олень"), ("fox", "лиса"), ("lion", "лев"),
         ("tiger", "тигр"), ("crocodile", "крокодил"), ("erel", "эрель"), ("eidolon", "эйдолон"))

_lock = threading.Lock()
_cache = {}                     # data -> (mtime, marks)


def _path(data):
    return os.path.join(str(data), "claudebots", FILE)


def _read(data):
    p = _path(data)
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return []
    hit = _cache.get(str(data))
    if hit and hit[0] == mt:
        return hit[1]
    doc = jsonio.read(p, kind=dict)
    if doc is None:
        return hit[1] if hit else []
    rows = doc.get("marks") or []
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("pos"), list) and len(r["pos"]) >= 2]
    _cache[str(data)] = (mt, rows)
    return rows


def _write(data, rows):
    try:
        jsonio.write(_path(data), {"marks": rows}, retries=4)
    except OSError:
        pass


def _xz(p):
    """[x, z] of a position given as [x, y, z] or [x, z]."""
    return [float(p[0]), float(p[-1])]


def _live(m, now):
    return now - float(m.get("t") or 0) <= TTL.get(m.get("kind"), 600)


def mark_of(e, who=None):
    """The mark an event makes, or None: {kind, code, name, id, pos, t}."""
    t = e.get("type")
    at = float(e.get("t") or time.time())
    if t == "notice" and e.get("what") == "creature" and e.get("pos"):
        code = str(e.get("code") or "")
        if not (e.get("hostile") or DANGER_CODE.search(code)):
            return None
        return {"kind": "seen", "code": code, "name": e.get("name"), "id": e.get("id"), "pos": [round(v, 1) for v in e["pos"]],
                "t": round(at, 1)}
    if t == "hurt" and e.get("source") == "Entity" and e.get("pos") and not e.get("player"):
        by = str(e.get("by") or "")
        if not CREATURE.match(by) or by.startswith("claudebot"):
            return None
        return {"kind": "hurt", "code": by, "id": e.get("byId"), "pos": [round(v, 1) for v in e["pos"]], "t": round(at, 1)}
    if t == "bot":
        m = DIED_RX.match(str(e.get("msg") or ""))
        if m and CREATURE.match(m.group(2)) and not m.group(2).startswith("claudebot"):
            return {"kind": "death", "code": m.group(2), "how": m.group(1),
                    "pos": [round(float(m.group(3)), 1), round(float(m.group(4)), 1), round(float(m.group(5)), 1)],
                    "t": round(at, 1)}
    return None


def note(data, bot, e, who=None):
    """An event of a resident taken (brains.take): its mark onto the map, merged with the same beast's fresh one."""
    m = mark_of(e)
    if m is None:
        return None
    m["bot"] = str(bot)
    if not who and m["kind"] in ("hurt", "death"):
        try:
            who = (jsonio.read(os.path.join(str(data), "claudebots", str(int(bot)), "state.json"), {}, kind=dict)
                   .get("bot") or {}).get("name")
        except (ValueError, TypeError):
            who = None
    if who:
        m["who"] = who
    now = float(m["t"])
    with _lock:
        rows = [r for r in _read(data) if _live(r, max(now, time.time()))]
        for r in reversed(rows):
            if r.get("kind") != m["kind"] or now - float(r.get("t") or 0) > MERGE_S:
                continue
            same_id = m.get("id") is not None and r.get("id") == m.get("id")
            same_place = r.get("code") == m["code"] and math.dist(_xz(r["pos"]), _xz(m["pos"])) <= MERGE_M and \
                (m["kind"] != "death" or r.get("bot") == m["bot"])
            if same_id or (m.get("id") is None and same_place):
                r.update(pos=m["pos"], t=m["t"])
                if m.get("name"):
                    r["name"] = m["name"]
                _write(data, rows[-KEEP:])
                _cache.pop(str(data), None)
                return r
        rows.append(m)
        _write(data, rows[-KEEP:])
        _cache.pop(str(data), None)
    return m


def marks(data, now=None):
    """The live marks, newest last."""
    now = time.time() if now is None else now
    return [m for m in _read(data) if _live(m, now)]


def _seg_dist(p, a, b):
    """Metres from point p to the segment a→b (x, z)."""
    ax, az = a
    bx, bz = b
    px, pz = p
    dx, dz = bx - ax, bz - az
    L = dx * dx + dz * dz
    k = 0.0 if L <= 0 else max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / L))
    return math.hypot(px - (ax + k * dx), pz - (az + k * dz))


def on_way(data, a, b, now=None, pad=0.0):
    """The live mark nearest the walk a→b whose cover (its RADIUS + pad) the line enters, or None. a may be None (only the
    end b judged)."""
    if b is None:
        return None
    b2 = _xz(b)
    a2 = _xz(a) if a else b2
    best = None
    for m in marks(data, now):
        p, r = _xz(m["pos"]), RADIUS.get(m.get("kind"), 24) + pad
        d = _seg_dist(p, a2, b2)
        if d > r:
            continue
        # Setting out from inside its cover (a resident fell by the village, a blow taken here): only a way that goes
        # nearer to it is that way — leaving the place is no walk into it.
        start = math.dist(p, a2)
        if a and start <= r and d >= start - AWAY_M:
            continue
        if best is None or d < best[0]:
            best = (d, m)
    return best[1] if best else None


def at(data, p, now=None, share=AT_FEET, kinds=None):
    """A live mark (of those kinds) whose cover (share of its radius) holds the point p, or None."""
    if not p:
        return None
    best = None
    for m in marks(data, now):
        if kinds and m.get("kind") not in kinds:
            continue
        d = math.dist(_xz(m["pos"]), _xz(p))
        if d <= RADIUS.get(m.get("kind"), 24) * share and (best is None or d < best[0]):
            best = (d, m)
    return best[1] if best else None


def name_of(data, m, now=None):
    """The beast's name in words: the mod's own (a notice's), else one a neighbour's notice of that code gave, else a word."""
    if m.get("name"):
        return str(m["name"]).lower()
    for r in reversed(_read(data)):
        if r.get("code") == m.get("code") and r.get("name"):
            return str(r["name"]).lower()
    code = str(m.get("code") or "")
    for k, w in NAMES:
        if k in code:
            return w
    return code or "зверь"


def words(data, m, here=None, now=None):
    """«гиена (самец) у 67808 94378 (в 21 м), видели 3 мин назад» / «… там погиб(ла) <имя> 5 мин назад»."""
    now = time.time() if now is None else now
    p = m["pos"]
    mins = max(0, int((now - float(m.get("t") or now)) // 60))
    ago = "только что" if mins < 1 else "%d мин назад" % mins
    where = "у %d %d" % (round(p[0]), round(p[-1]))
    if here:
        where += " (в %d м)" % round(math.dist(_xz(here), _xz(p)))
    who = m.get("who") or ""
    if m.get("kind") == "death":
        return "%s %s: там погиб(ла) %s %s" % (name_of(data, m, now), where, who or "житель", ago)
    if m.get("kind") == "hurt":
        return "%s %s: там ранен(а) %s %s" % (name_of(data, m, now), where, who or "житель", ago)
    return "%s %s, видели %s" % (name_of(data, m, now), where, ago)


def armed(codes):
    """Whether these things (the bag, the hotbar, the hands) hold a real weapon against a beast (MELEE, or RANGED with its
    shot)."""
    codes = [str(c or "").split(":")[-1] for c in codes or []]
    if any(MELEE.match(c) for c in codes):
        return True
    return any(any(w.match(c) for c in codes) and any(s.match(c) for c in codes) for w, s in RANGED)


def codes_of(state):
    """The codes a resident carries (bag, hotbar, hands) by its state.json."""
    b = (state or {}).get("bot") or {}
    out = [str(i.get("code") or "") for i in b.get("bag") or [] if isinstance(i, dict)]
    for h in ("right", "left"):
        v = (b.get("hands") or {}).get(h)
        if isinstance(v, dict):
            out.append(str(v.get("code") or ""))
        elif isinstance(v, str) and v.strip():
            out.append(v.split()[0])            # «knife-generic-flint (84/130)»: the code before its wear
    return out


def died_lately(data, bot, now=None, within=UNARMED_WAIT):
    """Its own latest death by a beast within `within` s, or None."""
    now = time.time() if now is None else now
    got = None
    for m in _read(data):
        if m.get("kind") == "death" and str(m.get("bot")) == str(bot) and now - float(m.get("t") or 0) <= within:
            got = m
    return got


def wild_refuse(data, bot, state=None, here=None, now=None):
    """Why this resident does not set out into the wild now (words), or None: a beast killed it lately and it has no real
    weapon yet; a live mark at its feet."""
    now = time.time() if now is None else now
    if state is None:
        try:
            state = jsonio.read(os.path.join(str(data), "claudebots", str(int(bot)), "state.json"), {}, kind=dict)
        except ValueError:
            state = {}
    b = (state or {}).get("bot") or {}
    if here is None and b.get("pos"):
        here = b["pos"]
    d = died_lately(data, bot, now)
    if d is not None and not armed(codes_of(state)):
        mins = max(1, int((now - float(d["t"])) // 60))
        return ("%d мин назад тебя убил зверь (%s), а копья (или лука со стрелами) у тебя нет: в дикие места пока не ходи — "
                "сначала копьё (`хочу копьё да`: кремень или твёрдый камень и палка) или подожди, и не в ту сторону"
                % (mins, name_of(data, d, now)))
    m = at(data, here, now, kinds=("seen",)) if here else None     # a beast there now (a place of a blow or a death: on_way)
    if m is not None:
        return "рядом опасно: %s — сначала отойди к деревне или подожди" % words(data, m, here, now)
    return None


POINT_RX = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(?:,(-?\d+(?:\.\d+)?))?(?![\w.])")
KV_RX = re.compile(r"\b([xz])=(-?\d+(?:\.\d+)?)")


def deed_point(argv):
    """The place a deed's command goes to ([x, z]), by its last «x,z» / «x,y,z» or x= z=, or None."""
    s = " ".join(str(a) for a in argv or [])
    pts = POINT_RX.findall(s)
    if pts:
        x, a, b = pts[-1]
        return [float(x), float(b if b else a)]
    kv = dict(KV_RX.findall(s))
    if "x" in kv and "z" in kv:
        return [float(kv["x"]), float(kv["z"])]
    return None
