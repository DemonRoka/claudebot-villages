"""Общая память недоступных мест: к чему один житель не нашёл пути, туда другие не идут, пока запись жива (17.10 e197:
сосна 504915 117 514925 в Смоляном Бору — Чеслава «no path» в 22:38:05, Олеся пошла к ней же в 22:38:51, потому что
неудача помнилась только в распорядке Чеславы).

claudebots/unreachable.json — {"rows": [{"kind": вид, "pos": [x, z], "until": до когда, "n": сколько раз, "bot": кто}]}.
Повторная неудача у того же места продлевает запись вдвое (15 мин, 30, 60 … до 6 ч): дорога может открыться, но идти
к той же скале каждые четверть часа — не работа.
"""
import jsonio
import math
import os
import time

FILE = "unreachable.json"
NEAR = 20            # blocks: one place
BASE = 900
CAP = 6 * 3600
MAX = 200


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def _load(data):
    rows = jsonio.read(_path(data), {}, kind=dict).get("rows")
    return [r for r in rows if isinstance(r, dict) and len(r.get("pos") or []) == 2] if isinstance(rows, list) else []


def blocked(data, kind, pos, now=None):
    """True while an unexpired record of this kind lies within NEAR blocks of pos ([x, z] or [x, y, z])."""
    if not data:
        return False
    now = time.time() if now is None else now
    point = [pos[0], pos[-1]]
    return any(r.get("kind") == kind and r.get("until", 0) > now and math.dist(point, r["pos"]) <= NEAR
               for r in _load(data))


def active(data, kind, now=None):
    """[x, z] of the unexpired records of this kind."""
    if not data:
        return []
    now = time.time() if now is None else now
    return [list(r["pos"]) for r in _load(data) if r.get("kind") == kind and r.get("until", 0) > now]


def mark(data, kind, pos, bot=None, now=None, near=NEAR):
    """Remembers a failed approach for everyone; returns the record's expiry."""
    if not data:
        return 0
    now = time.time() if now is None else now
    point = [int(pos[0]), int(pos[-1])]
    rows, n = [], 0
    for r in _load(data):
        if r.get("kind") == kind and math.dist(point, r["pos"]) <= near:
            # A record expired more than a day ago starts over.
            if r.get("until", 0) > now - 86400:
                n = max(n, int(r.get("n") or 1))
            continue
        if r.get("until", 0) > now - 86400:
            rows.append(r)
    until = now + min(CAP, BASE * 2 ** n)
    rows.append({"kind": kind, "pos": point, "until": until, "n": n + 1, "bot": bot})
    try:
        jsonio.write(_path(data), {"rows": rows[-MAX:]}, makedirs=False)
    except OSError:
        return 0
    return until


def clear(data, kind, pos, near=NEAR):
    """Forgets the records of this kind within `near` blocks of pos (a place that proved good after all)."""
    if not data:
        return
    point = [int(pos[0]), int(pos[-1])]
    rows = [r for r in _load(data) if not (r.get("kind") == kind and math.dist(point, r["pos"]) <= near)]
    try:
        jsonio.write(_path(data), {"rows": rows[-MAX:]}, makedirs=False)
    except OSError:
        pass
