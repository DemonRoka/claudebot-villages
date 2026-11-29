"""Общая память находок: что жители уже видели через `find` и где (17.10 e150: «если не могут что то найти
рядом ищут дальше, или смотрят свои воспоминания о точках интереса»; Клод не нашёл дуб в 64 м и сразу спросил игрока).

claudebots/poi.json — {"rows": [{"what": запрос, "code": блок, "pos": [x, y, z], "t": когда, "bot": кто}]}. Пишет
обёртка `find` в bot.py агента (brains.py) по ответу мода; там же перед поиском агент видит, что уже помнят все жители
по этому запросу, ближайшее к нему — можно идти сразу туда или искать заново. Места могли измениться (дерево срубили):
память — подсказка, проверяет бот, дойдя.
"""
import jsonio
import math
import os
import re
import time

FILE = "poi.json"
MAX = 400            # rows kept, the newest
PER_QUERY = 12       # rows a single answer adds
NEAR = 3             # remembered points within this many blocks of one another are one place
LINE = re.compile(r"^(-?\d+) (-?\d+) (-?\d+) (\S+) \(")


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def load(data):
    rows = jsonio.read(_path(data), {}, kind=dict).get("rows")
    return [r for r in rows if isinstance(r, dict) and len(r.get("pos") or []) == 3] if isinstance(rows, list) else []


def _save(data, rows):
    jsonio.write(_path(data), {"rows": rows[-MAX:]}, makedirs=False)


def query(args):
    """The find's query from bot.py arguments: (what, wood) — «find tree wood=oak», «find what=rawclay», «find глина»."""
    what, wood, words = None, None, []
    for a in args[1:]:
        if a.startswith("--"):
            break
        if "=" in a:
            k, v = a.split("=", 1)
            if k in ("what", "text"):
                what = v
            elif k == "wood":
                wood = v
        else:
            words.append(a)
    what = (what or " ".join(words)).strip().lower()
    return what, (wood or "").strip().lower()


def _key(what, wood):
    return what + (":" + wood if wood else "")


def found(text):
    """Points of a find's answer: [(x, y, z, code)]."""
    out = []
    for line in (text or "").splitlines():
        m = LINE.match(line.strip())
        if m:
            out.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)))
    return out


def record(data, bot, args, text, now=None):
    """Remember what this answer of the mod found. Returns the number of new places."""
    what, wood = query(args)
    pts = found(text)[:PER_QUERY]
    if not what or not pts:
        return 0
    now = time.time() if now is None else now
    key = _key(what, wood)
    rows = load(data)
    before = list(rows)              # one answer's points are all kept: only an older row of the same place is replaced
    new = 0
    for x, y, z, code in pts:
        same = next((r for r in before if r in rows and r.get("what") == key and r.get("code") == code
                     and max(abs(r["pos"][0] - x), abs(r["pos"][2] - z)) <= NEAR), None)
        if same:
            rows.remove(same)
        else:
            new += 1
        rows.append({"what": key, "code": code, "pos": [x, y, z], "t": round(now), "bot": str(bot)})
    _save(data, rows)
    return new


EMPTY = re.compile(r"nothing like \S+ within (\d+) m")
FORGET_R = 48        # a look that saw nothing forgets the remembered places this near the one looking (loaded for sure)


def forget(data, rx, pos, r, now=None):
    """Remembered places whose code matches rx within r blocks of pos ([x, z] or [x, y, z]), gone: one went and looked
    and they are not there (19.10 e394 Смоляной Бор: the reeds round the village cut out, and «Помню …» sent Олеся,
    Твердислав and Богумила to the same empty thickets again and again). Rows of the last minute stay (the same look's
    own finds). Returns how many were forgotten."""
    if not data or not pos:
        return 0
    now = time.time() if now is None else now
    point = [pos[0], pos[-1]]
    rows = load(data)
    keep = [row for row in rows if not (re.search(rx, str(row.get("code") or "")) and float(row.get("t") or 0) < now - 60
                                       and math.hypot(row["pos"][0] - point[0], row["pos"][2] - point[1]) <= r)]
    if len(keep) != len(rows):
        _save(data, keep)
    return len(rows) - len(keep)


def forget_empty(data, args, text, pos):
    """After a find: nothing of the query within its radius — the remembered places of it near pos forgotten."""
    m = EMPTY.search(text or "")
    if not m or found(text):
        return 0
    what, _ = query(args)
    if not what or what == "tree":
        return 0
    at = pos
    kv = dict(a.split("=", 1) for a in args[1:] if "=" in a and not a.startswith("--"))
    try:
        if kv.get("x") is not None and kv.get("z") is not None:
            at = [float(kv["x"]), float(kv["z"])]
    except ValueError:
        pass
    words = [w for w in re.split(r"[/|,]", what) if w]
    return forget(data, "|".join(re.escape(w) for w in words), at, min(int(m.group(1)), FORGET_R))


def recall(data, args, pos=None, n=5):
    """Remembered places for this query, nearest to pos first (newest first without pos)."""
    what, wood = query(args)
    if not what:
        return []
    key = _key(what, wood)
    rows = []
    for r in load(data):
        if r.get("what") == key or (what != "tree" and what in str(r.get("code", "")).lower()):
            rows.append(r)
    if pos:
        rows.sort(key=lambda r: math.hypot(r["pos"][0] - pos[0], r["pos"][2] - pos[2]))
    else:
        rows.sort(key=lambda r: -float(r.get("t") or 0))
    out, seen = [], []
    for r in rows:
        if any(max(abs(r["pos"][0] - s[0]), abs(r["pos"][2] - s[2])) <= 8 for s in seen):
            continue
        seen.append(r["pos"])
        out.append(r)
        if len(out) >= n:
            break
    return out


def _ago(t, now):
    m = max(0, int((now - float(t or now)) / 60))
    return "%d мин" % m if m < 120 else ("%d ч" % (m // 60) if m < 2880 else "%d дн" % (m // 1440))


def recall_text(data, args, pos=None, now=None):
    """One line for the agent before the search, or "" when nothing is remembered."""
    rows = recall(data, args, pos)
    if not rows:
        return ""
    now = time.time() if now is None else now
    parts = []
    for r in rows:
        x, y, z = r["pos"]
        d = "%d м от тебя, " % math.hypot(x - pos[0], z - pos[2]) if pos else ""
        parts.append("%d %d %d %s (%sвидели %s назад)" % (x, y, z, r.get("code"), d, _ago(r.get("t"), now)))
    return "Помню (общая память находок жителей; могло измениться — проверь на месте): " + "; ".join(parts)
