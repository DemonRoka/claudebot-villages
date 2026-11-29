"""Места бота: имя → точка (12.10, кузнец Михаил: «запомнил место» мастерской и ямы, которые показал игрок, — а
запоминать было некуда, и через ход он снова «не знал», где мастерская).

brain/places.json — {имя: {"pos": [x, y, z], "note": "…", "t": когда}}. Пишут ниточка `место` (handles_errands.py) и код
(поручения: найденная мастерская — «кузня»). Читают `go <имя>` (macros.place) и строка «Мои места» в ходе агента.
"""
import math
import os
import re
import time

import jsonio

FILE = "places.json"
MAX = 12
RU = {"forge": ("горна", "горн"), "anvil": ("наковальни", "наковальня"), "quern": ("жерновов", "жернов"),
      "moldrack": ("стойки для форм", "стойка для форм"), "oven": ("печи", "печь")}


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", FILE)


def load(data, bot):
    return jsonio.read(_path(data, bot), {}, kind=dict)


def _save(data, bot, places):
    jsonio.write(_path(data, bot), places, indent=1)


def key(name):
    return " ".join(str(name).lower().replace("ё", "е").split())


def standing(data, pos, code=None):
    """What the census sees at pos: with `code` (forge, anvil) True — that block stands there, False — the place was
    looked at and it is gone (moved, broken), None — not looked at; without it the block code there or None.
    14.10: the player moved Михаил's anvil from the mill into the workshop, and he kept going to the old place."""
    import stocks
    p = [math.floor(v) for v in pos[:3]]
    looked = False
    for a in stocks.census(data).get("areas") or []:
        for o in a.get("objects") or []:
            q = o.get("pos") or []
            if len(q) != 3:
                continue
            if list(q) == p:
                block = (o.get("block") or "").split(":")[-1]
                return block if code is None else block.startswith(code)
            if max(abs(q[0] - p[0]), abs(q[1] - p[1]), abs(q[2] - p[2])) <= 8:
                looked = True
    return None if code is None or not looked else False


def put(data, bot, name, pos, note=""):
    """Remembers (or moves) a place (and the work block standing there, to see when it is gone); the oldest goes when
    there are too many."""
    places = load(data, bot)
    places[key(name)] = {"pos": [math.floor(v) for v in pos[:3]], "note": note[:80],
                         "t": round(time.time())}
    block = standing(data, pos)
    if block:
        places[key(name)]["block"] = block.split("-")[0]
    while len(places) > MAX:
        places.pop(min(places, key=lambda k: places[k].get("t", 0)))
    _save(data, bot, places)
    return places[key(name)]


def drop(data, bot, name):
    places = load(data, bot)
    if places.pop(key(name), None) is None:
        return False
    _save(data, bot, places)
    return True


def find(data, bot, name):
    """[x, y, z] of a place by its name (or the start of it: «кузн» — кузня), or None."""
    places = load(data, bot)
    k = key(name)
    if not k:
        return None
    if k in places:
        return places[k]["pos"]
    stem = re.sub(r"[аяыиеуюойь]+$", "", k) or k
    for name_, rec in places.items():
        if name_.startswith(stem) or re.sub(r"[аяыиеуюойь]+$", "", name_) == stem:
            return rec["pos"]
    return None


def line(data, bot):
    """«Мои места: кузня 511804 116 511728 (горн); яма …» for the agent's turn, or ""."""
    places = load(data, bot)
    if not places:
        return ""
    parts = []
    for name, rec in sorted(places.items(), key=lambda kv: -kv[1].get("t", 0)):
        p = rec.get("pos") or []
        gone = ""
        if rec.get("block") and standing(data, p, rec["block"]) is False:
            of, word = RU.get(rec["block"], (rec["block"], rec["block"]))
            gone = " — %s там больше нет: найди заново (find %s) и запомни место" % (of, word)
        parts.append("%s %s%s%s" % (name, " ".join(str(v) for v in p), " (%s)" % rec["note"] if rec.get("note") else "", gone))
    return "Мои места (go <имя> — дойти): " + "; ".join(parts)
