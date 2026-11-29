"""Места, где собирать нечего (03.11 прогон «голод ×1»: за 4 игровых дня 29 отказов «nothing to forage within N m» —
занятие «собирательство» и руки без дела долбили одно и то же выбранное место). Отказ `forage` там отмечает место для
всей деревни на EMPTY_KEEP; следующий сбор идёт дальше (кольца по 40 м), а все места вокруг пусты — занятие кончается
отказом, и диспетчер даёт другое (корни рогоза, рыбалку, охоту: «еда-сбор» откладывается всей деревне).

    empty(data, x, z)        место в EMPTY_R от недавно пустого
    note(data, x, z)         отметить место пустым
    failed(x, z)             крючок отказа деда: «nothing to forage» — note
"""
import math
import os
import re
import time

import jsonio

EMPTY_R = 24                # a spot this near an emptied one is taken for empty too (the look's own radius is 32)
EMPTY_KEEP = 2 * 3600       # real seconds an emptied spot stays empty (berries come back in days, mushrooms sooner)
FILE = "forage-empty.json"
NOTHING_RX = re.compile(r"nothing to forage|foraged nothing")


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def _load(data, now):
    rows = jsonio.read(_path(data), []) or []
    return [r for r in rows if isinstance(r, list) and len(r) >= 3 and now - float(r[2]) < EMPTY_KEEP]


def empty(data, x, z, now=None):
    now = time.time() if now is None else now
    return any(math.dist([x, z], [r[0], r[1]]) <= EMPTY_R for r in _load(data, now))


def note(data, x, z, now=None):
    now = time.time() if now is None else now
    rows = [r for r in _load(data, now) if math.dist([x, z], [r[0], r[1]]) > 4] + [[int(x), int(z), round(now)]]
    try:
        jsonio.write(_path(data), rows[-200:], ensure_ascii=True, makedirs=False)
    except OSError:
        pass


WALK_MAX = 128              # src/Forage.cs ForageWalkMax: the order refuses a place farther than r + this from the body
REACH_SLACK = 8             # (the body drifts a few metres while the order is on its way)
EXHAUSTED_AT = 8            # this many spots within EXHAUSTED_R of the start found empty lately: the land round here is picked
EXHAUSTED_R = 100
ARRIVED = re.compile(r"arrived at (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)")


def reachable(pos, x, z, r=32):
    """Whether `forage x= z= r=` from where the body stands is within the order's range (e48: Марфа's rings were counted from
    where the occupation began, the body had gone 150 m off: «that place is 205 m away (more than 160)» ×3)."""
    if not pos:
        return True
    return math.dist([pos[0], pos[-1]], [x, z]) <= r + WALK_MAX - REACH_SLACK


def exhausted(data, at, now=None):
    """The land round `at` is picked: EXHAUSTED_AT spots within EXHAUSTED_R of it found empty lately — the farther rings
    (to 160 m) are no place for the next look, the occupation says so and the dispatcher gives roots, fish or game."""
    now = time.time() if now is None else now
    return sum(1 for r in _load(data, now) if math.dist([at[0], at[-1]], [r[0], r[1]]) <= EXHAUSTED_R) >= EXHAUSTED_AT


def reached(msg, x, z, near=18):
    """Whether the walk's answer ends at (x, z): its last «arrived at X Y Z» is within `near` of it. A seq of legs (the walk
    «перегонами») ends «done» with the last leg «skipped (cannot get closer…)» — not there, though nothing failed (e42)."""
    last = None
    for m in ARRIVED.finditer(str(msg or "")):
        last = m
    if last is None:
        return False
    return math.dist([float(last.group(1)), float(last.group(3))], [x, z]) <= near


def approach(x, z, key, label):
    """The walk to a spot out of the order's range (as a player goes to the place first, then looks): a deed `go x,z`; a
    walk that does not get there notes the spot as passed over for the village, the next one is taken."""
    from routine import Deed

    def lost(r, c, msg, x=x, z=z):
        if re.search(r"interrupted|stopped by order|replaced by order", str(msg or "")):
            return
        data = getattr(c, "data", None) or getattr(r, "data", None)
        if data:
            note(data, x, z)

    def done(r, c, msg, x=x, z=z):
        if not reached(msg, x, z, near=EMPTY_R):
            lost(r, c, msg)
    return Deed(key, label, ["go", "%d,%d" % (x, z)], fail=lost, done=done, quiet=True)


def failed(x, z, then=None):
    """A forage deed's fail hook: an empty look round (x, z) noted for the village; then(r, c, msg) after it."""
    def fn(r, c, msg, x=x, z=z):
        data = getattr(c, "data", None) or getattr(r, "data", None)
        if data and NOTHING_RX.search(str(msg or "")):
            note(data, x, z)
        if then:
            then(r, c, msg)
    return fn


def done(x, z, then=None):
    """A forage deed's done hook: «foraged nothing» (a done with nothing in it) is an empty place too."""
    def fn(r, c, msg, x=x, z=z):
        data = getattr(c, "data", None) or getattr(r, "data", None)
        if data and re.search(r"foraged nothing", str(msg or "")):
            note(data, x, z)
        if then:
            then(r, c, msg)
    return fn
