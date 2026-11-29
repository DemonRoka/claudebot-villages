"""Charcoal as the resident knows it, in numbers (25.11 «Проба» e294: Ярополк told Марфа «в моей яме у кузницы около
четырнадцати» — the mod's «about 14 charcoal» of his pit by the cellar, a day old, when he had dug that pit empty since — and
took it back twice in two minutes; the coal he had given, held and needed was said three ways).

    pits(data, bid, now)        the charcoal pits it knows, the latest word of each: the mod's «burnt down: about N» (a
                                notice), «lit and closed» (its own order's end), its own `яма …` look — where, what, when
    in_stores(data, bid)        (charcoal it saw in the stores, closed stores not looked into), None with no census
    turn_line(data, bid, st)    one line of the turn when coal matters now (some in the bag, a request of coal on the board
                                for it or by it, a pit of its lately): the bag, the stores, the pits — the only numbers to say
    looked_lately(data, bid)    whether it looked at a pit in the last LOOK seconds (speechcheck: «в яме N» needs a look)

Only files the turn already has — no world reads."""
import json
import os
import re
import time

PIT_SPAN = 24 * 3600        # a pit's word this old and less is told
PIT_MAX = 3
LOOK = 1800                 # a look at a pit this lately: its numbers may be said
COAL_RX = re.compile(r"^charcoal$")
POS_RX = re.compile(r"(-?\d{3,7})[ ,]+(-?\d{1,3})[ ,]+(-?\d{3,7})")
KV_RX = re.compile(r"\b(x|y|z)=(-?\d+)")
PIT_CMD = re.compile(r"^\s*(?:яма|камера|pit)\b", re.I)
LIT_RX = re.compile(r"the charcoal pit at (-?\d+) (-?\d+) (-?\d+) is lit")


def _key(pos):
    return ",".join(str(int(round(float(v)))) for v in pos[:3])


def _hm(t):
    return time.strftime("%H:%M", time.localtime(t))


def _cmd_pos(cmd):
    kv = dict(KV_RX.findall(cmd))
    if len(kv) == 3:
        return [int(kv["x"]), int(kv["y"]), int(kv["z"])]
    m = re.search(r"\bat=(-?\d+),(-?\d+),(-?\d+)", cmd)
    return [int(v) for v in m.groups()] if m else None


def _actions(data, bid, since):
    import scene
    out = []
    for e in scene.tail_lines(os.path.join(data, "claudebots", str(bid), "brain", "actions.jsonl"), 200000):
        if float(e.get("t") or 0) >= since:
            out.append(e)
    return out


def _events(data, bid):
    import scene
    return scene.tail_lines(scene.events_path(data, bid), 400000)


def _look_words(out):
    """Its own `яма` answer cut to what it says of the pit: the coal, empty, burning — the body's busy prefix dropped."""
    s = re.sub(r"^\([^)]*\)\s*", "", str(out or "")).strip()
    s = re.sub(r"^нельзя:\s*", "", s)
    return s[:120].rstrip(" ,;")


def pits(data, bid, now=None, evs=None, acts=None):
    """[{pos, words, t}] newest first, one per pit: the latest of what the mod told it and what it saw itself."""
    now = time.time() if now is None else now
    since = now - PIT_SPAN
    rows = []
    for e in (_events(data, bid) if evs is None else evs):
        t = float(e.get("t") or 0)
        if t < since:
            continue
        if e.get("what") == "ready" and e.get("work") not in ("kiln",) and isinstance(e.get("pos"), list):
            about = re.search(r"about (\d+) charcoal", str(e.get("items") or ""))
            words = (("прогорела: около %s угля в кучах — если с тех пор не выкопана" % about.group(1)) if about else
                     "прогорела — если с тех пор не выкопана") if e.get("state") == "ready" else "выгорела дотла, угля нет"
            rows.append({"pos": [int(v) for v in e["pos"][:3]], "words": words, "t": t})
            continue
        m = LIT_RX.search(str(e.get("msg") or "")) if e.get("type") == "task" else None
        if m:
            rows.append({"pos": [int(v) for v in m.groups()], "words": "разожжена, тлеет под крышкой", "t": t})
    for a in (_actions(data, bid, since) if acts is None else acts):
        cmd = str(a.get("cmd") or "")
        if not PIT_CMD.match(cmd) or float(a.get("t") or 0) < since:
            continue
        pos = _cmd_pos(cmd)
        out = str(a.get("out") or "")
        if "ямы не нашёл" in out or pos is None:
            continue
        rows.append({"pos": pos, "words": "сам(а) смотрел(а): " + _look_words(out), "t": float(a["t"]), "look": True})
    seen = {}
    for r in sorted(rows, key=lambda r: r["t"]):      # (the latest word of a pit wins: a dig after its «about 14»)
        seen[_key(r["pos"])] = r
    return sorted(seen.values(), key=lambda r: -r["t"])[:PIT_MAX]


def looked_lately(data, bid, now=None, acts=None):
    """A pit looked at (its own `яма` answer, not «ямы не нашёл») or told ready by the mod in the last LOOK seconds."""
    now = time.time() if now is None else now
    return any(now - r["t"] < LOOK for r in pits(data, bid, now, acts=acts))


def in_stores(data, bid):
    """(charcoal in the stores it looked into, closed stores never looked into) of its own place."""
    import storeknow
    a = storeknow.own_area(data, bid)
    if not a.get("stores"):
        return None                         # no census of its place: nothing to say of the stores
    n = 0
    for s in a.get("stores") or []:
        for code, k in (s.get("items") or {}).items():
            if COAL_RX.match(str(code).split(":")[-1]):
                n += int(k or 0)
    _closed, unseen, _old = storeknow.counts(a)
    return n, unseen


def _bag_coal(st):
    b = (st or {}).get("bot") or {}
    n = 0
    for i in b.get("bag") or []:
        if isinstance(i, dict) and COAL_RX.match(str(i.get("code") or "").split(":")[-1]):
            n += int(i.get("n") or 1)
    return n


def _coal_wants(data, bid):
    """Requests of charcoal on its village's board: its own and others' ([(who, n, own)])."""
    try:
        import scene
        import village
        board = scene.board(data) or {}
        out = []
        for _vid, place in village._places(board):
            for w in place.get("wants") or []:
                if COAL_RX.match(str(w.get("item") or "")):
                    out.append((w.get("for"), int(w.get("n") or 0), str(w.get("for")) == str(bid)))
        return out
    except Exception:      # noqa: BLE001
        return []


def turn_line(data, bid, st, now=None):
    """«Уголь (как знаешь): …» when coal matters now, else ""."""
    now = time.time() if now is None else now
    bag = _bag_coal(st)
    wants = _coal_wants(data, bid)
    ps = pits(data, bid, now)
    if not (bag or any(own for _w, _n, own in wants) or (wants and bag) or any(now - r["t"] < 6 * 3600 for r in ps)):
        return ""
    try:
        got = in_stores(data, bid)
        store = ("в складах, что видел(а), %d" % got[0] + ("; в %d не заглядывал(а)" % got[1] if got[1] else "")) if got else ""
    except Exception:      # noqa: BLE001
        store = ""
    parts = ["в сумке %d" % bag] + ([store] if store else [])
    if ps:
        parts.append("ямы: " + "; ".join("%s — %s (%s)" % (_key(r["pos"]), r["words"], _hm(r["t"])) for r in ps))
    return ("Уголь (как знаешь): %s. Других чисел угля не называй; о яме, куда не смотрел(а) после её конца, — «не знаю, "
            "сколько», сначала посмотри (`яма at=x,y,z`, `склады уголь`)." % ". ".join(parts))
