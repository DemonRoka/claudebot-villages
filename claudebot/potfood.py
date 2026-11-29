"""Pots and crocks of food in a resident's bag (17.11, «Проба», Зарево): «у многих в инвентаре есть котелки с гнилой
едой; нужно, чтобы им давалась подсказка почистить горшок. А лучше — чтобы они таскали горшки в погреб и складировали
там, а не таскали с собой». Two short facts for the soul's turn (turnfacts.py), nothing done by the code (the food is the
agent's — the owner's rule):

    rotten_line(data, bid, st)   a cooked pot or a crock whose meal has gone to rot: it names it and gives the way to empty it
                                 (`rinse` — into water, the rot is picked up and goes to the village's compost);
    cellar_line(data, bid, st)   more cooked food in pots and crocks than one portion pot for itself, and the village's cellar
                                 has room: `crockstore` (`pots=true` with pots too).

Each is said once for what the bag holds; it comes again only when the bag's pots change (or REPEAT after, a long while: a
Haiku that did not mind it). What was told is in brain/pots-told.json. The bag's rows are those of state.json (State.cs):
«rotten» is the mod's own judgement of a pot or bowl of rot (Rinse.cs RottenFood), «servings» a meal's portions (FoodInfo).
The hands show only a name there, so a rotten pot in the hands is not seen (the bag is).
"""
import json
import os
import re
import time

import jsonio

COOKED_POT_RX = re.compile(r"^claypot-[a-z]+-cooked$")
CROCK_RX = re.compile(r"^crock-")
BOWL_MEAL_RX = re.compile(r"^bowl-[a-z]+-meal$")
REPEAT = 3 * 3600           # seconds: the same pots, told again after this
FILE = "pots-told.json"
KEEP_POTS = 1               # portion pots a resident carries for itself
KEEP_BOWLS = 1              # bowls with a meal it carries to eat (17.11 e196: Василиса held two and asked the player where to put them)


def rows(st):
    return [i for i in ((st or {}).get("bot", {}) or {}).get("bag") or [] if isinstance(i, dict) and i.get("code")]


def _n(r):
    try:
        return max(1, int(r.get("n") or 1))
    except (TypeError, ValueError):
        return 1


def scan(st):
    """{"rotten": [row], "pots": [row] (cooked, not rotten), "crocks": [row] (a meal in them, not rotten)} of the bag."""
    out = {"rotten": [], "pots": [], "crocks": [], "bowls": []}
    for r in rows(st):
        code = str(r.get("code") or "").split(":")[-1]
        pot, crock = bool(COOKED_POT_RX.match(code)), bool(CROCK_RX.match(code))
        if BOWL_MEAL_RX.match(code) and not r.get("rotten"):
            out["bowls"].append(r)
            continue
        if not (pot or crock):
            continue
        if r.get("rotten"):
            out["rotten"].append(r)
        elif pot:
            out["pots"].append(r)
        elif float(r.get("servings") or 0) > 0:
            out["crocks"].append(r)
    return out


def surplus(sc):
    """(pots to put away, crocks to put away): all the crocks with a meal, and all the pots but KEEP_POTS (the emptiest kept)."""
    pots = sum(_n(r) for r in sc["pots"])
    return max(0, pots - KEEP_POTS), sum(_n(r) for r in sc["crocks"])


def surplus_bowls(sc):
    """Bowls with a meal beyond the KEEP_BOWLS one carried to eat: these go to the cellar (the player is never asked where)."""
    return max(0, sum(_n(r) for r in sc["bowls"]) - KEEP_BOWLS)


def _words(rs):
    got = {}
    for r in rs:
        c = str(r.get("code")).split(":")[-1]
        got[c] = got.get(c, 0) + _n(r)
    return ", ".join("%s%s" % (c, " ×%d" % n if n > 1 else "") for c, n in sorted(got.items()))


def cellar_room(data, bid):
    """Free places for food in the village's finished cellar, 0 when it has none or the place has no cellar."""
    try:
        import cellartree
        import stocks
        import village
        board = village.view(village.load(data), bot=int(bid)) or {}
        cel = (board.get("done") or {}).get("cellar")
        if not isinstance(cel, dict) or cel.get("state") not in ("vessels", "sealed") or not cellartree.finished(cel):
            return 0
        return int(stocks.cellar_food_room(stocks.area(data, stocks.area_key(data, bid)), data)[0])
    except Exception:      # noqa: BLE001 — no cellar known: nothing to say
        return 0


# ---- said once ----

def _path(data, bid):
    return os.path.join(data, "claudebots", str(int(bid)), "brain", FILE)


def _read(data, bid):
    return jsonio.read(_path(data, bid), {}, kind=dict)


def _write(data, bid, rec):
    try:
        jsonio.write(_path(data, bid), rec)
    except OSError:
        pass


def _once(data, bid, key, sig, now):
    """True when `sig` is new for `key` (or REPEAT old), and notes it; an empty sig forgets the key (the next one is new)."""
    rec = _read(data, bid)
    old = rec.get(key) or {}
    sig = json.loads(json.dumps(sig))          # (as the file has it: lists, not tuples)
    if not sig:
        if old:
            rec.pop(key, None)
            _write(data, bid, rec)
        return False
    if old.get("sig") == sig and now - float(old.get("t") or 0) < REPEAT:
        return False
    rec[key] = {"sig": sig, "t": round(now, 1)}
    _write(data, bid, rec)
    return True


# ---- the lines ----

def rotten_line(data, bid, st, now=None):
    now = time.time() if now is None else now
    bad = scan(st)["rotten"]
    sig = sorted((str(r.get("code")), _n(r)) for r in bad)
    if not _once(data, bid, "rot", sig, now):
        return ""
    return ("В сумке сгнившее блюдо в посуде: %s — его уже не съесть, а посуда занята. Вымой её в воде: `rinse` (гниль тело "
            "подберёт и унесёт в компост деревни, посуда останется пустой и чистой)." % _words(bad))


def cellar_line(data, bid, st, now=None):
    now = time.time() if now is None else now
    sc = scan(st)
    k_pots, k_crocks = surplus(sc)
    k_bowls = surplus_bowls(sc)
    if not (k_pots or k_crocks or k_bowls) or sc["rotten"] and k_pots:
        sig = None                          # (a rotten pot is the other line's: rinse it first)
    else:
        sig = [k_pots, k_crocks, k_bowls] if cellar_room(data, bid) > 0 else None
    if not _once(data, bid, "cellar", sig, now):
        return ""
    have = [x for x in (("%d котелк." % (k_pots + 1) if k_pots else ""), ("%d крын." % k_crocks if k_crocks else ""),
                                ("%d мисок с блюдом сверх одной" % k_bowls if k_bowls else "")) if x]
    return ("Ты носишь готовую еду впрок (%s), а в погребе деревни есть место: еда живёт там, при себе — одна порция в "
            "котелке. Отнеси: `%s`." % (" и ".join(have), "crockstore pots=true" if (k_pots or k_bowls) else "crockstore"))


def lines(data, bid, st, now=None):
    out = []
    for fn in (rotten_line, cellar_line):
        try:
            x = fn(data, bid, st, now)
        except Exception:      # noqa: BLE001
            x = ""
        if x:
            out.append(x)
    return out
