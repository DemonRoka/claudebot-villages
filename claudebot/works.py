"""The village's slow works by the fire — pit kilns firing, charcoal pits smouldering — as the mod keeps them (Ready.cs,
claudebots/works.json): who lit each, what is in it, and how it stands (горит / готово / погасла / выгорела).

23.10 iron lab: crucibles lay fired in a kiln for three hours, a charcoal pit burnt down unseen — nobody knew. The mod tells
the one who lit it and the elder when one is done; this is the same list for words: `где печь обжига`, the resident's
«Сейчас» and «Помню» (eng-uroki).

    rows(data)                      → every work [{key, kind, pos, bot, name, state, what, lit, until, t}]
    of_bot(data, bot)               → the resident's own
    of_village(data, bot)           → those of the resident's village (by claudebots/village.json members)
    line(w, me=None)                → one line in Russian, with the order that takes it on
"""
import jsonio
import os
import time

KIND_RU = {"kiln": "ямная печь", "charcoal": "угольная яма", "bloomery": "сыродутная печь"}


def _read(path):
    return jsonio.read(path)


def rows(data):
    w = _read(os.path.join(data, "claudebots", "works.json")) or {}
    return [r for r in w.get("works") or [] if isinstance(r, dict) and isinstance(r.get("pos"), list) and len(r["pos"]) == 3]


def of_bot(data, bot):
    return [r for r in rows(data) if str(r.get("bot")) == str(bot)]


def of_village(data, bot):
    v = _read(os.path.join(data, "claudebots", "village.json")) or {}
    members = v.get("members") or {}
    vid = (members.get(str(bot)) or {}).get("village")
    if vid is None:
        return of_bot(data, bot)
    mates = {k for k, m in members.items() if (m or {}).get("village") == vid}
    return [r for r in rows(data) if str(r.get("bot")) in mates]


def _ago(t):
    if not t:
        return ""
    m = int(max(0, time.time() - float(t)) // 60)
    return "только что" if m < 2 else "%d мин назад" % m if m < 120 else "%d ч назад" % (m // 60)


def line(w, me=None):
    kind = w.get("kind")
    at = ",".join(str(v) for v in w["pos"])
    whose = "" if me is not None and str(w.get("bot")) == str(me) else " (%s)" % w.get("name", "?")
    head = "%s %s%s" % (KIND_RU.get(kind, kind), at, whose)
    st = w.get("state")
    if st == "burning":
        left = float(w.get("until") or 0) - time.time()
        # (the pit's own line in the resident's ledger: what is in it and the clock time it is done — each of several fires
        # followed apart, 13.11 «Проба»: «начать сразу несколько обжигов, прослеживая каждый»)
        till = (" до %s" % time.strftime("%H:%M", time.localtime(float(w["until"])))) if w.get("until") else ""
        inside = (" — %s" % w["what"]) if w.get("what") and kind == "kiln" else ""
        return "%s: горит%s%s%s" % (head, till, ", ещё около %d мин" % (left // 60) if left > 60 else ", вот-вот догорит", inside)
    if st == "ready" and kind == "kiln":
        at_t = (" в %s" % time.strftime("%H:%M", time.localtime(float(w["t"])))) if w.get("t") else ""
        return "%s: обжиг готов%s (%s) — внутри %s; забрать: kiln take=true at=%s" % (head, at_t, _ago(w.get("t")), w.get("what"), at)
    if st == "ready" and kind == "bloomery":
        return "%s: крица готова %s — %s; забрать (нужны клещи): bloomery action=take pos=%s" % (head, _ago(w.get("t")), w.get("what"), at)
    if st == "out" and kind == "bloomery":
        return "%s: погасла, не доплавив — %s; разжечь снова: bloomery action=start pos=%s" % (head, w.get("what"), at)
    if st == "ready":
        return "%s: уголь готов %s — %s; выкопать: яма выкопать at=%s" % (head, _ago(w.get("t")), w.get("what"), at)
    if st == "out":
        inside = (", внутри %s" % w["what"]) if w.get("what") and kind == "kiln" else ""
        return "%s: погасла — разжечь заново%s (не обожгла: дождь или снег?): kiln at=%s" % (head, inside, at)
    if st == "gone":
        return "%s: выгорела без угля" % head
    return "%s: %s" % (head, st)
