"""The night in a hostile world, as a player lives it (29.11, «Проба»: 24 deaths in the first night of the new villages).

Since 28.11 the world's creatures hunt residents as players (claudebots/bots.json hostileToBots, worldfacts.peaceful False):
drifters, shivers and bowtorn spawn where the light is low and wolves and hyenas hunt in the dark. Residents worked out in the
dark far from the village, and one that came to life at the village's centre went back for its things among the same
creatures and died again, three times in four minutes. A player relies on a fire and neighbours. The owner's decisions:

  1. at night, in a hostile world, work stays in the village and near it; far trips (scouting, hunts, ore scouting) wait for
     the dawn — far_wait(), worklayer.blocked, occupation.command («потом»);
  2. with a night creature near, a resident goes to a roof, the village hearth or a neighbour and waits there until it is
     gone — a node of the survival tree (lifetree._survival: deed(), urgent()), the roof from stormshelter.shelters;
  3. a resident killed at night respawns at once (the mod does not change) and goes by rule 2; its things (deathloot) it
     fetches in the morning — deathloot.danger says so.

Not in the peaceful world (the switch «⚔ Мобы на жителей» off): nothing here acts. A missing switch file reads as hostile.
"""
import json
import math
import os
import re
import time

import jsonio
import worldfacts

DARK_BELOW = 0.4        # the sun's strength under which it is night (senses.daylight); else by the hour:
DAY_FROM, DAY_TO = 6.0, 20.0    # … outside these hours
SEE_M = 24              # m: a hostile creature in sight this near
NEIGHBOUR_M = 32        # m: a neighbour's sighting or blow (beastwatch marks) this near
FRESH_S = 90            # s: a sighting, a blow or a fight this lately is a threat
STAY = 30               # s: one wait at the refuge, again while the threat lasts
HEARTH_M = 6.0          # m: this near the hearth, with a neighbour by, it is sheltered
COMPANY_M = 16          # m: a neighbour this near is company
HEARTH_FAR = 128        # m: the hearth further than this is not run to
NEIGHBOUR_FAR = 96      # m: nor a neighbour
NEAR = {"крыша": 2.5, "очаг": HEARTH_M, "сосед": 5.0}
FAR_OCC = ("разведка", "поход", "разведка руды", "охота")   # occupations that lead out of the village (occupation.FAR_KEYS + hunt)
HOSTILE_RX = re.compile(r"wolf|bear|drifter|locust|shiver|bowtorn|hyena|lion|tiger|eidolon|erel|hacked", re.I)
HOUR_RX = re.compile(r"(\d{1,2}):(\d{2})\s*$")
WORDS_FAR = "ночью далеко не хожу — с рассвета"


def hostile(data):
    """The world's creatures hunt residents (the switch is on, or not known)."""
    return not worldfacts.peaceful(data)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def hour_of(st):
    sen = (st or {}).get("senses") if isinstance(st, dict) else None
    h = _num((sen or {}).get("hour"))
    if h is not None:
        return h
    m = HOUR_RX.search(str((st or {}).get("date") or "")) if isinstance(st, dict) else None
    return int(m.group(1)) + int(m.group(2)) / 60.0 if m else None


def dark(st):
    """It is night by the body's own senses (state.json): the sun weak, or the hour outside the day's."""
    if not isinstance(st, dict):
        return False
    dl = _num((st.get("senses") or {}).get("daylight"))
    if dl is not None and dl < DARK_BELOW:
        return True
    h = hour_of(st)
    return h is not None and not (DAY_FROM <= h % 24 < DAY_TO)


def night(ctx):
    try:
        return dark(ctx.state())
    except Exception:      # noqa: BLE001
        return False


def night_bot(data, bot):
    """The same from the files (no Ctx at hand)."""
    st = jsonio.read(os.path.join(str(data), "claudebots", str(int(bot)), "state.json"), {}, kind=dict)
    return dark(st)


def hostile_night(data, bot):
    return hostile(data) and night_bot(data, bot)


def far_wait(data, bot, key, st=None):
    """The words why occupation `key` (a far one) does not begin now — a hostile night —, or None. st: the body's state if
    the caller holds it (else state.json is read)."""
    if key not in FAR_OCC:
        return None
    try:
        if st is None:
            return WORDS_FAR if hostile_night(data, bot) else None
        return WORDS_FAR if hostile(data) and dark(st) else None
    except Exception:      # noqa: BLE001
        return None


def _xyz(p):
    try:
        return [float(p[0]), float(p[1]), float(p[2])] if p and len(p) >= 3 and p[1] is not None else None
    except (TypeError, ValueError):
        return None


def _is_hostile_sight(s):
    if not isinstance(s, dict) or s.get("kind") not in ("creature", "entity"):
        return False
    return s.get("extra") == "hostile" or bool(HOSTILE_RX.search(str(s.get("what") or "")))


_SEEN = {}          # (data, bot) → (when, words): threat() asked twice a look (the deed, urgent) reads the files once


def threat(ctx, now=None):
    """Words of a hostile creature near (in the body's sight; a neighbour's sighting or blow within NEIGHBOUR_M; the body's own
    fight lately), or None. The answer is kept 2 s (each look asks it twice; events.jsonl is read at most once)."""
    now = time.time() if now is None else now
    key = (str(getattr(ctx, "data", "")), str(getattr(ctx, "id", "")))
    hit = _SEEN.get(key)
    if hit and 0 <= now - hit[0] < 2:
        return hit[1]
    words = _threat(ctx, now)
    _SEEN[key] = (now, words)
    return words


def _threat(ctx, now):
    try:
        st = ctx.state() or {}
        for s in st.get("sight") or []:
            d = _num(s.get("d"))
            if _is_hostile_sight(s) and (d is None or d <= SEE_M):
                return "рядом %s" % (s.get("name") or s.get("what") or "враждебное существо")
        here = _xyz((ctx.body() or {}).get("pos"))
        try:
            import beastwatch
            for m in beastwatch.marks(ctx.data, now):
                if m.get("kind") in ("seen", "hurt") and now - float(m.get("t") or 0) <= FRESH_S and here \
                        and math.dist([here[0], here[2]], [float(m["pos"][0]), float(m["pos"][-1])]) <= NEIGHBOUR_M:
                    return "рядом %s" % (m.get("name") or m.get("code") or "враждебное существо")
        except Exception:      # noqa: BLE001
            pass
        path = os.path.join(ctx.data, "claudebots", str(ctx.id), "events.jsonl")
        for e in reversed(jsonio.tail(path, size=100000, kind=dict)):
            t = float(e.get("t") or 0)
            if now - t > FRESH_S:
                break
            # (the night's creatures only — a hen pecking or a ram is no reason to drop the village's work: the review)
            if (e.get("type") == "fight" or e.get("type") == "hurt" and e.get("source") == "Entity") \
                    and HOSTILE_RX.search(str(e.get("by") or "")):
                return "бой только что"
    except Exception:      # noqa: BLE001
        return None
    return None


def _senses(ctx):
    try:
        return (ctx.state() or {}).get("senses") or {}
    except Exception:      # noqa: BLE001
        return {}


def _neighbours(ctx):
    """[(pos, name)] of the other residents of its village that live."""
    out = []
    try:
        for r in ctx.residents():
            if r == ctx.id:
                continue
            b = ctx.body(r) or {}
            p = _xyz(b.get("pos"))
            if p and b.get("alive") is not False:
                out.append((p, ctx.name(r)))
    except Exception:      # noqa: BLE001
        pass
    return out


def _hearth(ctx):
    try:
        import village
        if getattr(ctx, "vid", None) is None:
            return None
        h = village.hearth_of(ctx.board, ctx.vid)
        return [float(h[0]), float(h[1]), float(h[2])] if h else None
    except Exception:      # noqa: BLE001
        return None


def refuge(ctx, here):
    """Where to wait out the night's creatures, as a player would: (kind, pos, words, distance) — a roof it knows
    (stormshelter.nearest: its home, its bed, a neighbour's home), else the village hearth, else the nearest neighbour —,
    or None."""
    import stormshelter
    best = stormshelter.nearest(ctx, here)
    if best is not None:
        return ("крыша", best[1], best[2], best[0])
    h = _hearth(ctx)
    if h:
        d = math.dist(here, h)
        if d <= HEARTH_FAR:
            return ("очаг", h, "очаг деревни", d)
    near = None
    for p, name in _neighbours(ctx):
        d = math.dist(here, p)
        if d <= NEIGHBOUR_FAR and (near is None or d < near[3]):
            near = ("сосед", p, "сосед %s" % name, d)
    return near


def sheltered(ctx, here):
    """Indoors, or at the hearth with a neighbour by."""
    if _senses(ctx).get("indoors"):
        return True
    h = _hearth(ctx)
    if h and math.dist(here, h) <= HEARTH_M:
        return any(math.dist(here, p) <= COMPANY_M for p, _ in _neighbours(ctx))
    return False


def need(ctx, now=None):
    """A hostile night with a creature near and the body alive: (here, why), else None."""
    if not hostile(ctx.data) or not night(ctx):
        return None
    b = ctx.body() or {}
    if b.get("alive") is False:
        return None
    here = _xyz(b.get("pos"))
    if not here:
        return None
    why = threat(ctx, now)
    return (here, why) if why else None


def deed(ctx, rt=None):
    """The deed «to the refuge» or «wait at it» for the survival tree, or None."""
    got = need(ctx)
    if got is None:
        return None
    here, why = got
    R = __import__("routine")
    if sheltered(ctx, here):
        return R.Deed("instinct-night-stay", "ночь, %s: переждать у своих" % why, ["wait", "sec=%d" % STAY],
                      night=True, quiet=True)
    best = refuge(ctx, here)
    if best is None:
        return None                         # nowhere to go: the body fights what comes
    kind, pos, words, d = best
    if d <= NEAR.get(kind, 3.0):
        return R.Deed("instinct-night-stay", "ночь, %s: переждать — %s" % (why, words), ["wait", "sec=%d" % STAY],
                      night=True, quiet=True)
    x, y, z = (int(math.floor(v)) for v in pos)
    order = {"do": "seq", "label": "укрыться от ночи", "steps": [
        {"do": "goto", "x": x, "y": y, "z": z, "near": 2.5}]}
    return R.Deed("instinct-night-shelter", "ночь, %s: к своим — %s (%d м)" % (why, words, int(d)),
                  ["raw", json.dumps(order, ensure_ascii=False)], night=True, quiet=True)


def urgent(ctx, rt=None):
    """A creature near in a hostile night, the body out in the open with a refuge it knows and not walking there already:
    break off its order. Not while the walk to the refuge itself failed and stands set aside (no way there: cutting the
    body's work every 30 s with nothing to put in its place — the review)."""
    aside = ((getattr(rt, "st", None) or {}).get("aside") or {})
    if float(aside.get("instinct-night-shelter") or 0) > time.time():
        return False
    got = need(ctx)
    if got is None:
        return False
    here, _ = got
    task = str((ctx.body() or {}).get("task") or "")
    if "укрыться от ночи" in task or task.startswith("wait"):
        return False
    if sheltered(ctx, here):
        return False
    best = refuge(ctx, here)
    return best is not None and best[3] > NEAR.get(best[0], 3.0)
