"""A resident's own look into a store (21.11, the user's scheme after «Проба», docs/witnesses.md «Склад»).

From outside a resident sees only that someone rummaged in a chest (witness notice, no contents). What went missing it
finds out the way a player does: when it opens that store again. The mod (StoreLooks.cs) keeps, per resident, what it
last saw inside each store it opened (claudebots/N/store-looks.json) and, when its body opens the store again and the
contents differ, writes its own event {"type": "notice", "what": "store_look", pos, block, since, was, now}. Here the
difference is explained from the world log (claudebots/worldlog.jsonl, only the lines of that store between its last
look and now):
  - a resident's deed there (a journal line by one of ours) is known: the village's own folk at its stores are no
    mystery — «<имя> брал(а) репу ×5»; its own deeds (a way with no lid, a job dropped) are known, without words;
  - a deed counts by when it was done (its visit's start, `from`), and the visits not written to the log yet come with
    the event (pending, StoreJournal.cs PendingAt) — opening a store right after a deed is no mystery;
  - rot (actor spoil/transition) — «сгнило: …»; a slot of rot grown with no such line yet — «сгнило» too;
  - a player of the village (member, elder): named if this resident saw him there (seen_by), otherwise a plain
    shortage — never a mystery;
  - another player it saw rummaging there meanwhile (seen_by: named, glimpsed_by: «кто-то») — a link, not a
    certainty: «а тут копался <игрок>»;
  - what is left of the shortage with no link — «кто взял — не знаешь» (mystery).
The event gets these fields (less, more, rot, folk, links, mystery) for its words; a mystery or a link is written into
its own memory (soulmem, importance 3).
"""
import jsonio
import os
import time

MEM_IMPORTANCE = 3


def looks_path(data, bot):
    return os.path.join(str(data), "claudebots", str(bot), "store-looks.json")


def looks(data, bot):
    """{"x,y,z": {t, pos, block, items}} — what this resident last saw inside each store it opened."""
    # (retries: the mod replacing it right now is not «never looked»)
    return jsonio.read(looks_path(data, bot), {}, kind=dict, retries=3, encoding="utf-8-sig", pause=0.02)


def key_of(pos):
    return ",".join(str(int(v)) for v in (pos or [])[:3])


def deed_time(rec):
    """When a deed was done: its visit's start (from) — the line itself is written when the visit has been quiet a while
    (4–20 s later); a line without from (a broken store) — its own time."""
    return float(rec.get("from") or rec.get("t") or 0)


def _key(rec):
    return (rec.get("actor"), rec.get("bot") or rec.get("who"), round(float(rec.get("from") or 0), 1))


def _net(rec):
    out = {}
    for d in rec.get("took") or []:
        out[d.get("code")] = out.get(d.get("code"), 0) - int(d.get("n") or 0)
    for d in rec.get("put") or []:
        out[d.get("code")] = out.get(d.get("code"), 0) + int(d.get("n") or 0)
    return out


def explain(data, bot, e, records=None):
    """Fills the event's explanation (see the module); returns the event. records: the world log's lines (tests)."""
    import worldlog
    was = {k: int(v) for k, v in (e.get("was") or {}).items()}
    now = {k: int(v) for k, v in (e.get("now") or {}).items()}
    diff = {c: now.get(c, 0) - was.get(c, 0) for c in set(was) | set(now)}
    since, until = float(e.get("since") or 0), float(e.get("t") or time.time())
    pos = list(e.get("pos") or [])
    if records is None:
        records = worldlog.read(data, since=since - 1, kinds={"store", "broke_store"})
    pending = [r for r in (e.get("pending") or []) if isinstance(r, dict)]
    seen_keys = {_key(r) for r in pending}
    explained, folk, rot, links = {}, [], {}, []
    own_people = False
    for r in pending + [r for r in records if _key(r) not in seen_keys]:
        t = deed_time(r)
        if list(r.get("pos") or []) != pos or t > until:      # (after the look: its own deed of this very opening)
            continue
        actor = r.get("actor")
        if t <= since:
            # Begun before its last look and still going on after it (a window held open across): what of it came after
            # cannot be told apart — a player of another place it saw there is a link, the rest was known at the look.
            if (actor == "player" and not r.get("member") and float(r.get("t") or 0) > since
                    and (bot in (r.get("seen_by") or []) or bot in (r.get("glimpsed_by") or []))):
                who = (r.get("who") or "игрок") if bot in (r.get("seen_by") or []) else ""
                if who not in links:
                    links.append(who)
            continue
        if actor == "bot":
            if r.get("bot") == bot:
                for c, n in _net(r).items():    # its own (a way with no lid, a job dropped): it knows, no words
                    explained[c] = explained.get(c, 0) + n
                continue
            folk.append({"who": r.get("who") or "житель", "took": r.get("took") or [], "put": r.get("put") or []})
            for c, n in _net(r).items():
                explained[c] = explained.get(c, 0) + n
        elif actor in ("spoil", "transition"):
            for d in r.get("took") or []:
                rot[d.get("code")] = rot.get(d.get("code"), 0) + int(d.get("n") or 0)
            for c, n in _net(r).items():
                explained[c] = explained.get(c, 0) + n
        elif actor == "player":
            if r.get("member"):
                own_people = True
                if bot in (r.get("seen_by") or []):
                    folk.append({"who": r.get("who") or "свой", "took": r.get("took") or [], "put": r.get("put") or []})
                    for c, n in _net(r).items():
                        explained[c] = explained.get(c, 0) + n
            elif bot in (r.get("seen_by") or []):
                if r.get("who") not in links:
                    links.append(r.get("who") or "игрок")
            elif bot in (r.get("glimpsed_by") or []):
                if "" not in links:
                    links.append("")       # someone, not who
    rest = {c: d - explained.get(c, 0) for c, d in diff.items()}
    if not rot and rest.get("rot", 0) > 0:
        rot["?"] = rest.pop("rot")          # rot grown with no line yet: rotted (from what — the shortage says)
    less = {c: -d for c, d in rest.items() if d < 0}
    more = {c: d for c, d in rest.items() if d > 0 and c != "rot"}
    e.update(less=less, more=more, rot=rot, folk=folk, links=links,
             mystery=bool(less) and not links and not own_people)
    return e            # (what of it goes into the resident's memory: soulnotes.store_look)


def _things(d):
    import worldlog
    return ", ".join("%s ×%s" % (worldlog._name(c), n) for c, n in sorted(d.items())[:8]) + ("…" if len(d) > 8 else "")


def _list(lst):
    import worldlog
    return worldlog._things(lst)


def words(e):
    """The look in words, for the resident's turn."""
    import worldlog
    where = worldlog._where(dict(e, store=None))
    when = worldlog._when(e.get("since"))
    parts = []
    if "less" not in e:                     # (not explained: the bare difference)
        was, now = e.get("was") or {}, e.get("now") or {}
        diff = {c: int(now.get(c, 0)) - int(was.get(c, 0)) for c in set(was) | set(now)}
        less = {c: -d for c, d in diff.items() if d < 0}
        more = {c: d for c, d in diff.items() if d > 0}
        if less:
            parts.append("стало меньше: " + _things(less))
        if more:
            parts.append("стало больше: " + _things(more))
        return "Открыл(а) %s: с твоего прошлого раза (%s) %s." % (where, when, "; ".join(parts) or "что-то переложено")
    if e.get("less"):
        parts.append("стало меньше: " + _things(e["less"]))
    if e.get("more"):
        parts.append("стало больше: " + _things(e["more"]))
    rot = {c: n for c, n in (e.get("rot") or {}).items() if c != "?"}
    if rot:
        parts.append("сгнило: " + _things(rot))
    elif (e.get("rot") or {}).get("?"):
        parts.append("часть сгнила (гнили стало ×%s)" % e["rot"]["?"])
    for f in e.get("folk") or []:
        did = [("брал(а) " + _list(f["took"])) if f.get("took") else "", ("положил(а) " + _list(f["put"])) if f.get("put") else ""]
        parts.append("%s %s" % (f["who"], " и ".join(x for x in did if x)))
    for who in e.get("links") or []:
        parts.append(("а тем временем тут копался(лась) %s — ты видел(а)" % who) if who
                     else "а тем временем тут кто-то копался — ты видел(а), но не разглядел(а), кто")
    if e.get("mystery"):
        parts.append("кто взял — не знаешь")
    return "Открыл(а) %s: с твоего прошлого раза (%s) %s." % (where, when, "; ".join(parts) or "всё на месте")
