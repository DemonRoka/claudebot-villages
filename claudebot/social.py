"""Своё и чужое в жизни деревни (docs/soul.md «3а. Куда растём», 2; 20.10: «может произойти момент, что кто-то
у кого-то что-то сворует… Все социальные аспекты реального персонажа того времени должны быть покрыты»).

The body takes from a chest only when it is told to (the soul's `take`, `restock`, an occupation's skill), and it is told
plainly whose it was — its own, the village's, someone else's — but it is never stopped: the soul decides, and a
thieving one may take. What it took from another is a misdeed, written down with who saw it; the ones who saw are told
in words they can retell (gossip is the souls' own: soulmem's `от=`) — from outside a closed store only that somebody
took something, never what (22.11, storeknow.py); the owner, when it next looks into its chest,
finds what is missing — who took it it knows only if it saw. A few plain facts of the body move opinions a little
(opinions.py): a gift, a blow, its own chest robbed before its eyes. Nothing here decides anything for anyone.

on_event(data, bid, e)        every event of bot bid's events.jsonl, routine's and agent's alike (brains.py's poll): a
                              take from a container, a put into one, a gift, a blow. Sets e["whose"] on a take (the
                              soul's words of the result, scene._task_words) and returns those words.
take_news(data, bid)          what bid was told (it saw a theft, its chest is short, it was exiled): events
                              {"type": "social", "what", "msg", …} for its next turn (brains.py: take() them).
result_words(data, bid, e)    the same «whose» words for a result the agent waited for (ctl.wait_for prints them).
tell(data, bid, msg, what)    a line of news to a soul (village.exile uses it).

Files: claudebots/misdeeds.jsonl — {"id", "t", "who", "name", "kind": "took", "what", "items", "n", "owner",
"ownerName", "ownerKind", "pos", "place", "oid", "seen_by": [ids], "how": {id: eyes|near}};
claudebots/N/brain/social-in.jsonl — news for the soul's turn; claudebots/N/brain/possessions.json — the owner's last
look into each of its own containers ({"looks": {"x,y,z": {"t", "items", "ct"}}, "own": {"x,y,z": [[t, code, ±n]]}}).

Who saw it (approximately): a resident in the world, awake, within 16 m of the container. A soul's body knows it by its
own eyes — the taker among the bots of its state.json sight[] (true lines of sight, Eyes.cs, at most ~5 s old). A body
without eyes (no soul: no sight[]) is reckoned by the same room: both inside the same house box (within 12 m), or both
outside under the sky (within 16 m, not more than 4 m above or below), or right at the door (3 m). What was taken a
witness nearer than 6 m sees only from a store that stands open to the eye (a pile, a rack); out of a chest — never.
"""
import json
import math
import os
import re
import threading
import time

import jsonio

MISDEEDS = "misdeeds.jsonl"
NEWS = "social-in.jsonl"
LOOKS = "possessions.json"
SEE_R = 16
SEE_INSIDE = 12
SEE_DOOR = 3
WHAT_R = 6
STALE = 90
SIGHT_FRESH = 30
RECORDS_DAYS = 7
GIFT, BLOW, ROBBED = 2, -3, -2

TOOK = re.compile(r"took (nothing \([^)]*\)|.+?) from (-?\d+) (-?\d+) (-?\d+)")
PUT = re.compile(r"put \d+ items? into the container at (-?\d+) (-?\d+) (-?\d+)")
ITEM = re.compile(r"([a-z0-9][a-z0-9:\-]*) x(\d+)")
GOT = re.compile(r"^got (\d+) (\S+) from ([^;]+)")

_LOCK = threading.RLock()
_DONE = {}                  # (bot, order id, state, seq) -> when: an event already gone through (a restart's replay)


def _scene():
    import scene
    return scene


def _own():
    import ownership
    return ownership


def soul_on(data, bid):
    try:
        import soul
        return soul.on(data, bid)
    except Exception:      # noqa: BLE001
        return False


def _commune_pair(data, a, b):
    """a and b live in one village where everything is common (commune.py)."""
    try:
        import commune
        return bool(b) and commune.same(data, a, b)
    except Exception:      # noqa: BLE001
        return False


def _g(fem, he, she):
    return she if fem else he


def _brain(data, bid, name):
    return os.path.join(data, "claudebots", str(bid), "brain", name)


# ---- news for a soul's turn ----

def tell(data, bid, msg, what="social", **extra):
    """A line of news for soul bid's next turn (only a soul hears it): {"type": "social", "what", "msg", "t", …}."""
    if not soul_on(data, bid):
        return False
    e = {"type": "social", "what": what, "msg": str(msg), "t": round(time.time(), 1)}
    e.update({k: v for k, v in extra.items() if v is not None})
    with _LOCK:
        jsonio.append_line(_brain(data, bid, NEWS), e)
    return True


def take_news(data, bid):
    """The news waiting for bid's turn, taken (the file is emptied): [event]."""
    p = _brain(data, bid, NEWS)
    if not os.path.exists(p):
        return []
    tmp = "%s.%d.%d.taking" % (p, os.getpid(), threading.get_ident())
    with _LOCK:
        try:
            os.replace(p, tmp)
        except OSError:
            return []
    out = []
    try:
        with open(tmp, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("msg"):
                    out.append(e)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return out


def pending(data, bid):
    """The news waiting for bid, left where they are (tests, the panel)."""
    try:
        with open(_brain(data, bid, NEWS), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except (OSError, ValueError):
        return []


# ---- misdeeds ----

def misdeeds_path(data):
    return os.path.join(data, "claudebots", MISDEEDS)


def misdeeds(data, since=None):
    rows = []
    try:
        with open(misdeeds_path(data), encoding="utf-8") as f:
            for line in f:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if isinstance(m, dict) and (since is None or float(m.get("t") or 0) > since):
                    rows.append(m)
    except OSError:
        pass
    return rows


def _record(data, row):
    with _LOCK:
        jsonio.append_line(misdeeds_path(data), row)


# ---- words ----

def items_words(items, limit=5, acc=False):
    """{code: n} as words: «судак (несколько), кремень»; acc — as what was taken («взял сырую щуку»)."""
    sc = _scene()
    out = []
    for code, n in sorted((items or {}).items(), key=lambda kv: -kv[1])[:limit]:
        many = sc.count_words(n)
        name = sc.ru_name(code, "item")
        out.append((sc.accusative(name) if acc else name) + (" (%s)" % many if many else ""))
    if len(items or {}) > limit:
        out.append("и ещё кое-что")
    return ", ".join(out)


def _noun(data, info, pos):
    return info.get("what") or _own().thing_words(data, pos)


def _whose_gen(data, info, pos, me):
    """«из сундука Твердислава», «из твоего сундука», «из общего сундука деревни «…»», «из сундука игрока the player»."""
    sc = _scene()
    own = _own()
    noun = _noun(data, info, pos)
    kind, who = info.get("kind"), str(info.get("who") or "")
    if kind == "own":                   # (whose it is for the one it was told to: the taker's own, someone else's here)
        kind = "player" if own.is_player(who) else "member"
    if who and who == str(me):
        return "из %s %s" % ({"твоя": "твоей", "твоё": "твоего", "твои": "твоих"}.get(own._yours(noun), "твоего"),
                             sc.genitive(noun))
    if kind == "member":
        return "из %s %s" % (sc.genitive(noun), sc.person_gen(info.get("name")))
    if kind == "player":
        return "из %s игрока %s" % (sc.genitive(noun), info.get("name"))
    if kind == "common":
        if who == own.BASE:
            return "из %s на базе игрока" % sc.genitive(noun)
        adj = {"твоя": "общая", "твоё": "общее", "твои": "общие"}.get(own._yours(noun), "общий")
        return "из %s %s" % (sc.genitive(adj + " " + noun), sc.genitive(info.get("name") or "деревни"))
    return "из %s" % sc.genitive(noun)


def _taker_words(data, bid, info, pos, items):
    """The taker's words of its result: «взято из своего сундука», «из сундука Твердислава — это не твоё»…"""
    own = _own()
    rel, w = own.relation(data, info, bid)
    sc = _scene()
    noun = _noun(data, info, pos)
    took = items_words(items)
    head = ("взято: %s, " % took) if took else "ничего не взято, "
    gender = own._yours(noun)
    if rel == "own":
        mine = {"твоя": "своей", "твои": "своих"}.get(gender, "своего")
        return head + "из %s %s" % (mine, sc.genitive(noun))
    if rel == "ours":
        return head + "из %s — общее, %s" % (sc.genitive(noun), w.split(", ", 1)[-1])
    if rel == "other":
        return head + "%s — это не твоё" % _whose_gen(data, info, pos, bid)
    nobody = {"твоя": "ничьей", "твои": "ничьих"}.get(gender, "ничьего")
    return head + "из %s %s" % (nobody, sc.genitive(noun))


def takes(msg):
    """[(items {code: n}, pos [x, y, z])] of the «took … from X Y Z» in a result (a take, a chain's take steps)."""
    out = []
    for m in TOOK.finditer(str(msg or "")):
        what = m.group(1)
        items = {}
        if not what.startswith("nothing"):
            for im in ITEM.finditer(what):
                code = im.group(1).split(":")[-1]
                items[code] = items.get(code, 0) + int(im.group(2))
        out.append((items, [int(m.group(2)), int(m.group(3)), int(m.group(4))]))
    return out


def puts(msg):
    return [[int(m.group(1)), int(m.group(2)), int(m.group(3))] for m in PUT.finditer(str(msg or ""))]


def result_words(data, bid, e):
    """Whose it was, for a result the agent waited for and read itself: «(взято: …, из сундука Твердислава — это не твоё)»
    or "" (no take, not a soul). Changes nothing."""
    if not isinstance(e, dict) or e.get("type", "task") != "task" or not soul_on(data, bid):
        return ""
    parts = []
    for items, pos in takes(e.get("msg")):
        try:
            parts.append(_taker_words(data, bid, _own().owner_of(data, pos, bid), pos, items))
        except Exception:      # noqa: BLE001
            continue
    return ("(%s.)" % "; ".join(parts)) if parts else ""


# ---- who saw it ----

def _enclosed(data, p):
    sc = _scene()
    rows = sorted((pl for pl in sc.named(data) if pl.get("enclosed") and sc._inside(pl["box"], p)),
                  key=lambda pl: math.prod(pl["box"][i + 3] - pl["box"][i] + 1 for i in range(3)))
    return tuple(rows[0]["box"]) if rows else None


def _same_room(data, wp, pos, d):
    if d <= SEE_DOOR:
        return True
    bw, bc = _enclosed(data, wp), _enclosed(data, pos)
    if bw != bc:
        return False
    if bc is None:
        return d <= SEE_R and abs(wp[1] - pos[1]) <= 4
    return d <= SEE_INSIDE


def witnesses(data, taker, pos, now=None):
    """Who saw bot taker at the container at pos: [(id, distance, how — «eyes» | «near»)] (see the module's note)."""
    sc = _scene()
    now = time.time() if now is None else now
    tname = _own().bot_name(data, taker)
    centre = [pos[0] + 0.5, pos[1] + 0.5, pos[2] + 0.5]
    out = []
    for e in sc.entries(data):
        wid = str(e.get("id"))
        if wid == str(taker) or e.get("removing"):
            continue
        st = sc.state(data, wid)
        b = st.get("bot") or {}
        p = b.get("pos")
        if not p or len(p) < 3 or now - float(st.get("ts") or 0) > STALE or b.get("alive") is False:
            continue
        if str(b.get("task") or "").startswith("sleep"):
            continue                        # asleep in its bed: it saw nothing
        d = math.dist([float(v) for v in p[:3]], centre)
        if d > SEE_R + 2:
            continue
        sight = st.get("sight")
        if isinstance(sight, list) and soul_on(data, wid) and now - float(st.get("ts") or 0) <= SIGHT_FRESH:
            hit = next((s for s in sight if s.get("kind") == "bot" and s.get("name") == tname
                        and float(s.get("d") or 99) <= SEE_R + 2), None)
            if hit:
                out.append((wid, round(d, 1), "eyes"))
            continue
        if _same_room(data, [float(v) for v in p[:3]], centre, d):
            out.append((wid, round(d, 1), "near"))
    return out


# ---- the owner's look into its own container ----

def _looks(data, bid):
    rec = _scene()._read(_brain(data, bid, LOOKS), None)
    rec = rec if isinstance(rec, dict) else {}
    rec.setdefault("looks", {})
    rec.setdefault("own", {})
    return rec


def _pkey(pos):
    return ",".join(str(int(v)) for v in pos[:3])


def _stands_open(data, pos):
    """Its things are in plain sight (a pile, a rack, what leans at a wall); a store not known is taken for a closed one."""
    try:
        import storeknow
        s, _ct = _own().census_store(data, pos)
        return bool(s) and not storeknow.closed(s)
    except Exception:      # noqa: BLE001
        return False


def claimed(data, owner, pos, t=None):
    """A container named its own (`моё at=N`): no opening, so nothing of the inside is learnt and nothing is told — its
    starting look is what the resident itself last saw in it (storelook.looks), if it ever did."""
    if _stands_open(data, pos):
        return looked(data, owner, pos, t)
    import storelook
    look = storelook.looks(data, owner).get(_pkey(pos))
    if not look:
        return {}
    items = {}
    for code, n in (look.get("items") or {}).items():
        c = str(code).split(":")[-1]
        items[c] = items.get(c, 0) + int(n or 0)
    with _LOCK:
        rec = _looks(data, owner)
        rec["looks"][_pkey(pos)] = {"t": look.get("t"), "items": items, "ct": look.get("t")}
        rec["own"][_pkey(pos)] = []
        _scene()._write(_brain(data, owner, LOOKS), rec)
    return {}


def census_items(data, pos):
    s, ct = _own().census_store(data, pos)
    if not s:
        return None, None
    items = {}
    for code, n in (s.get("items") or {}).items():
        c = str(code).split(":")[-1]
        items[c] = items.get(c, 0) + int(n or 0)
    return items, ct


def _store_lines(data, pos, lo, hi):
    """The world log's visits to the store at pos in (lo, hi] (worldlog.jsonl, StoreJournal.cs)."""
    try:
        import worldlog
        rows = worldlog.read(data, since=lo, kinds={"store"})
    except Exception:      # noqa: BLE001
        return []
    return [e for e in rows if lo < float(e.get("t") or 0) <= hi and _own()._same(e.get("pos"), pos)]


def _put_back(data, owner, pos, lo, hi):
    """{code: n} put into the store at pos in (lo, hi] by others than its owner (a thing taken and brought back)."""
    out = {}
    for e in _store_lines(data, pos, lo, hi):
        if str(e.get("bot")) == str(owner):
            continue
        for it in e.get("put") or []:
            c = str(it.get("code") or "").split(":")[-1]
            if c:
                out[c] = out.get(c, 0) + int(it.get("n") or 0)
    return out


def _takers(data, owner, pos, lo, hi):
    """The names of those who took from the store at pos in (lo, hi], its owner aside."""
    return set(str(e.get("who")) for e in _store_lines(data, pos, lo, hi)
               if e.get("took") and e.get("who") and str(e.get("bot")) != str(owner))


def _hand_backs(back, missing, takers, lo, t):
    """The things handed to the owner (on_event: «got N code from …») by one who took from the container, since lo:
    taken off missing (in place) and used up; the rest kept a week ([[t, code, n, from]])."""
    keep = []
    for row in back or []:
        if not (isinstance(row, list) and len(row) == 4):
            continue
        bt, code, n, giver = float(row[0]), str(row[1]), int(row[2]), str(row[3])
        if lo < bt <= t + 5 and giver in takers and missing.get(code, 0) > 0:
            k = min(n, missing[code])
            missing[code] -= k
            n -= k
        if n > 0 and bt > t - RECORDS_DAYS * 86400:
            keep.append([bt, code, n, giver])
    return keep[-60:]


def handed(data, owner, code, n, giver, t=None):
    """Owner was handed n of code by giver (a resident's «got», a player's gift): kept for its next look into its
    containers — a thing taken from there and given back is not missing."""
    c = str(code or "").split(":")[-1]
    if not c or not giver or int(n or 0) <= 0:
        return
    with _LOCK:
        rec = _looks(data, owner)
        back = [r for r in rec.get("back") or [] if isinstance(r, list) and len(r) == 4]
        back.append([round(float(t if t is not None else time.time()), 1), c, int(n), str(giver)])
        rec["back"] = back[-60:]
        _scene()._write(_brain(data, owner, LOOKS), rec)


def looked(data, owner, pos, t=None, took=None):
    """Owner looked into its own container at pos (took from it, put into it) at t: what is missing since its last look
    — from the census then and now (with its own takes in between) and from the misdeeds written there — {code: n}; the
    look kept for the next time. The soul is told in words when something is missing (who took it — only if it saw)."""
    t = time.time() if t is None else float(t)
    key = _pkey(pos)
    with _LOCK:
        rec = _looks(data, owner)
        snap = rec["looks"].get(key)
        journal = [j for j in rec["own"].get(key) or [] if isinstance(j, list) and len(j) == 3]
        journal += [[round(t, 1), code, -int(n)] for code, n in (took or {}).items()]
        cur, ct = census_items(data, pos)
        missing = {}
        if snap and snap.get("items") is not None and cur is not None and ct and snap.get("ct") and ct > float(snap["ct"]):
            expected = dict(snap["items"])
            for jt, code, dn in journal:
                if float(snap["ct"]) < float(jt) <= ct:
                    expected[code] = expected.get(code, 0) + int(dn)
            for code, n in expected.items():
                if code != "rot" and n > cur.get(code, 0):
                    missing[code] = n - cur.get(code, 0)
            rotted = cur.get("rot", 0) - expected.get("rot", 0)       # food that went bad is not stolen
            if rotted > 0:
                try:
                    import stocks
                    for code in sorted(missing, key=lambda c: -missing[c]):
                        if rotted <= 0:
                            break
                        if stocks.group_of(code) == "еда":
                            k = min(rotted, missing[code])
                            missing[code] -= k
                            rotted -= k
                except Exception:      # noqa: BLE001
                    pass
                missing = {c: n for c, n in missing.items() if n > 0}
        # The census then and now already holds what was taken and what was put back up to its time (ct): the
        # misdeeds tell only of takes after it, net of what was put back into this container since (23.11: a pot taken
        # and returned was counted lost — the records outweighed a census that saw it back). A record told at one look
        # is not told again at the next ("upto").
        diffed = bool(snap and snap.get("items") is not None and cur is not None and ct and snap.get("ct")
                      and ct > float(snap["ct"]))
        start = float(snap.get("upto") or snap["t"]) if snap else t - RECORDS_DAYS * 86400
        if diffed:
            start = max(start, float(ct))
        records = []
        for m in misdeeds(data, since=start):
            if str(m.get("owner")) != str(owner) or not _own()._same(m.get("pos"), pos) or float(m.get("t") or 0) > t + 5:
                continue
            records.append(m)
        by_record = {}
        for m in records:
            for code, n in (m.get("items") or {}).items():
                c = str(code).split(":")[-1]
                by_record[c] = by_record.get(c, 0) + int(n)
        if by_record:
            for code, n in _put_back(data, owner, pos, start, t + 5).items():
                if code in by_record:
                    by_record[code] -= n
        for code, n in by_record.items():
            if n > 0:
                missing[code] = missing.get(code, 0) + n
        # What was handed back to the owner itself (a «got … from» of one who took from this container): no loss.
        lo = float(snap["ct"]) if diffed else start
        takers = set(m.get("name") for m in records) | _takers(data, owner, pos, lo, t + 5)
        if snap and diffed:
            takers |= set(m.get("name") for m in misdeeds(data, since=lo)
                          if str(m.get("owner")) == str(owner) and _own()._same(m.get("pos"), pos))
        rec["back"] = _hand_backs(rec.get("back"), missing, takers, lo, t)
        missing = {c: n for c, n in missing.items() if n > 0}
        seen = []
        for m in records:
            if set(str(c).split(":")[-1] for c in (m.get("items") or {})) & set(missing) \
                    and str(owner) in [str(x) for x in m.get("seen_by") or []] and m.get("name") not in seen:
                seen.append(m.get("name"))
        if cur is not None:
            rec["looks"][key] = {"t": round(t, 1), "items": cur, "ct": ct, "upto": round(t + 5, 1)}
            journal = [j for j in journal if float(j[0]) > ct]
        else:
            rec["looks"][key] = {"t": round(t, 1), "items": None, "ct": None, "upto": round(t + 5, 1)}
            journal = []
        rec["own"][key] = journal[-40:]
        _scene()._write(_brain(data, owner, LOOKS), rec)
    if missing:
        own = _own()
        info = own.owner_of(data, pos, owner)
        noun = _noun(data, info, pos)
        fem = own.female(data, owner)
        mine = {"твоя": "свою", "твои": "свои"}.get(own._yours(noun), "свой")
        who = ("; %s брал%s оттуда у тебя на глазах" % (", ".join(seen), "" if len(seen) > 1 else "(а)")) if seen \
            else ". Кто взял — не знаешь"
        tell(data, owner, "Ты заглянул%s в %s %s — недостаёт: %s%s." % (_g(fem, "", "а"), mine, noun, items_words(missing), who),
             what="missing", pos=list(pos[:3]), items=missing)
    return missing


# ---- the events ----

def _seen_before(bid, e):
    k = (str(bid), str(e.get("id") or ""), str(e.get("state") or ""), str(e.get("seq") or e.get("t") or ""))
    now = time.time()
    with _LOCK:
        for old in [x for x, at in _DONE.items() if now - at > 3600]:
            del _DONE[old]
        if k in _DONE:
            return True
        _DONE[k] = now
    return False


def _misdeed_known(data, bid, oid, pos, t):
    for m in misdeeds(data, since=float(t or time.time()) - 600):
        if str(m.get("who")) == str(bid) and str(m.get("oid")) == str(oid) and _own()._same(m.get("pos"), pos):
            return True
    return False


def _took(data, bid, e, items, pos):
    own = _own()
    t = float(e.get("t") or time.time())
    info = own.owner_of(data, pos, bid)
    rel, _ = own.relation(data, info, bid)
    words = _taker_words(data, bid, info, pos, items)
    if rel == "own":
        looked(data, bid, pos, t, took=items)
        return words
    if rel != "other" or not items or _misdeed_known(data, bid, e.get("id"), pos, t):
        return words
    sc = _scene()
    seen = witnesses(data, bid, pos, now=t if abs(time.time() - t) < 60 else None)
    name = own.bot_name(data, bid)
    fem = own.female(data, bid)
    try:
        place = sc.place_words(data, bid, pos)
    except Exception:      # noqa: BLE001
        place = ""
    row = {"id": "m%d" % int(time.time() * 1000), "t": round(t, 1), "who": str(bid), "name": name, "kind": "took",
           "what": sorted(items), "items": items, "n": sum(items.values()), "owner": info.get("who"),
           "ownerName": info.get("name"), "ownerKind": info.get("kind"), "pos": list(pos[:3]), "place": place,
           "oid": e.get("id"), "seen_by": [w for w, _, _ in seen], "how": {w: how for w, _, how in seen}}
    _record(data, row)
    sees_into = _stands_open(data, pos)
    for wid, d, how in seen:
        wfem = own.female(data, wid)
        what = (items_words(items, acc=True) + " ") if sees_into and d <= WHAT_R else "что-то "
        try:
            wplace = sc.place_words(data, wid, pos)
        except Exception:      # noqa: BLE001
            wplace = place
        msg = "Ты %s, как %s %s %s%s%s." % (_g(wfem, "видел", "видела"), name, _g(fem, "взял", "взяла"), what,
                                           _whose_gen(data, info, pos, wid), (" — " + wplace) if wplace else "")
        tell(data, wid, msg, what="saw", by=name, byId=str(bid), owner=info.get("name"), misdeed=row["id"])
        if str(info.get("who")) == str(wid):
            try:
                import opinions
                noun = _noun(data, info, pos)
                opinions.note(data, wid, str(bid), ROBBED, "%s из моего %s у меня на глазах" % (
                    _g(fem, "взял", "взяла"), sc.genitive(noun)), name=name)
            except Exception:      # noqa: BLE001
                pass
    return words


def on_event(data, bid, e):
    """One event of bot bid (see the module's note): returns the «whose» words of a take (also put in e["whose"]) or None.
    Only a soul's events count; never raises."""
    try:
        if not isinstance(e, dict) or not soul_on(data, bid) or _seen_before(bid, e):
            return None
        kind = e.get("type")
        if kind == "task" and e.get("state") in ("done", "failed"):
            msg = str(e.get("msg") or "")
            parts = []
            for items, pos in takes(msg):
                w = _took(data, bid, e, items, pos)
                if w:
                    parts.append(w)
            for pos in puts(msg):
                own = _own()
                if own.owner_of(data, pos, bid).get("kind") == "own":
                    looked(data, bid, pos, float(e.get("t") or time.time()))
            if parts:
                e["whose"] = "; ".join(parts)
                return e["whose"]
            return None
        import opinions
        sc = _scene()
        if kind == "gift" and e.get("from") and not e.get("returned"):
            handed(data, bid, e.get("what"), e.get("n") or 1, e["from"], e.get("t"))
            opinions.note(data, bid, "p:" + str(e["from"]), GIFT, "%s мне %s" % (
                "подарил(а)", sc.ru_name(e.get("what"), "item")), name=str(e["from"]))
        elif kind == "bot":
            m = GOT.match(str(e.get("msg") or ""))
            if m:
                who = m.group(3).split(" (")[0].strip()      # (« (2 of them were spoiled already…)» aside)
                handed(data, bid, m.group(2), int(m.group(1)), who, e.get("t"))
                key = opinions.key_for(data, who)
                if _commune_pair(data, bid, key):
                    # Everything common in its village (commune.py, «Брод» №24): a thing passed for the work is no gift
                    # to be paid back — no «дал(а) мне …» in «Люди»; its words say «для дела» (scene.event_words).
                    e["commune"] = True
                    return None
                opinions.note(data, bid, key, GIFT, "дал(а) мне %s" % sc.ru_name(m.group(2), "item"), name=who)
        elif kind == "rep" and e.get("player") and str(e.get("why") or "") == "hit me" and float(e.get("delta") or 0) < 0:
            opinions.note(data, bid, "p:" + str(e["player"]), BLOW, "ударил(а) меня", name=str(e["player"]))
    except Exception:      # noqa: BLE001 — the social layer must never stop a brain
        return None
    return None
