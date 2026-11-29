"""Одна бронь вещей и мест (docs/work-layer.md §3; разбор 17.11, пункт Ж).

One record says «this thing or place is taken for that deed by that resident until then», or «this was tried here and
failed because … until then». It is one file, claudebots/bookings.json: it outlives a restart of the service and the
panel sees it. Before it, each rule had its own patch with its own store and its own time: routine.CLAIM (a dict in the
service's memory, 30 min), commonboard.LEASE (memory, 10 min), the old dispatcher's scan of the neighbours' occupation.json
for a need taken, routine.took_note / taken_held (the routine's flags, 30 min), the old dispatcher's aside and
dispatcher-off.json for a need that failed (the dispatcher is gone since 29.11.2026; its needs are villageneeds.py).

Stage 1 (17.11, the chief engineer: «flag off must mean byte-for-byte today's behaviour»): only the work layer writes
here (its needs and failures); the old stores are left as they are and read through keeps() / holder_of_deed(). Stage 2
folds routine.CLAIM and commonboard.LEASE in (Claims below, with tests of their expiry, owner and release) and moves
took_note, errandhold and passledger. One writer — the service's process (a thread lock, tmp + replace); every row has a
deadline, and the giver drops a need booking whose occupation is over (worklayer._holds_need).

Keys (one string; the part before the first «:» is its kind):
    deed:<deed key>                 a common deed of the village at one resident (was routine.CLAIM)
    item:<vid>:<board item>         a board item at one resident (was commonboard.LEASE)
    need:<vid>:<need>               a village need taken by a resident (worklayer; was villageneeds._taken)
    thing:<bot>:<code>              taken from a store for a deed: keep n of it in the bag (was routine.took_note)
    fail:<scope>:<what>             it failed here: <scope> a village «v<vid>» or a resident «b<bot>»; why, where, until

A row: {"who": bot, "for": words, "until": ts, "t": ts, "n": count|None, "why": words, "at": [x,y,z]|None, "k": tries}.

    use(data)                       the service's data dir for the wrappers (routine.Routine sets it)
    book(data, key, who, secs, for_="", n=None, **extra) -> True | False (held by another)
    holder(data, key) -> row | None (live)      free(data, key, who) -> bool
    release(data, key, who=None)                rows(data, prefix="") -> {key: row}
    failed(data, scope, what) -> row | None     fail(data, scope, what, why, ladder=FAIL_LADDER, at=None) -> row
    cleared(data, scope, what)                  (a success: the ladder starts anew)
    hold_thing(data, who, code, n, for_, secs)  things(data, who) -> {code: n}
    keeps(ctx) -> {code: n}         everything the resident's bag must keep now: its things here and the computed
                                    holders (its goal, its plan, a player's errand, a parked goal, what a neighbour gave)
    holder_of_deed(key) / holder_of_item(vid, item) -> (bot, until) | None   routine.CLAIM / commonboard.LEASE, read
    Claims(prefix) — a dict that mirrors its writes into the store (stage 2: routine.CLAIM, commonboard.LEASE)

    python claudebot/booking.py [--data DIR] [prefix]     the live rows
"""
import os
import sys
import threading
import time

import jsonio

FILE = "bookings.json"
FAIL_LADDER = (1800, 3600, 7200)    # a failure set aside so long, then longer (the old dispatcher's ASIDE)
FAIL_FORGET = 12 * 3600             # a failure ladder forgotten after this with no new failure
SAVE_MAX = 2000                     # rows kept at most (the oldest expired first)

_LOCK = threading.RLock()
_CACHE = {}                         # path -> {"mt": mtime, "rows": {key: row}}
_DEFAULT = {"data": None}


def use(data):
    """The data dir the wrappers (routine.CLAIM, commonboard.LEASE) mirror into."""
    if data:
        _DEFAULT["data"] = data


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def _load(data):
    p = _path(data)
    try:
        mt = os.path.getmtime(p)
    except OSError:
        mt = None
    c = _CACHE.get(p)
    if c is not None and c["mt"] == mt:
        return c["rows"]
    rows = {}
    if mt is not None:
        rows = (jsonio.read(p, {}) or {}).get("rows") or {}
    _CACHE[p] = {"mt": mt, "rows": rows}
    return rows


def _save(data, rows, now=None):
    now = time.time() if now is None else now
    # expired rows go (a failure's ladder stays a while after its time: the next failure climbs it)
    keep = {k: r for k, r in rows.items()
            if float(r.get("until") or 0) > now or (k.startswith("fail:") and now - float(r.get("t") or 0) < FAIL_FORGET)}
    if len(keep) > SAVE_MAX:
        keep = dict(sorted(keep.items(), key=lambda kv: -float(kv[1].get("until") or 0))[:SAVE_MAX])
    p = _path(data)
    if not os.path.isdir(os.path.dirname(p)):
        _CACHE[p] = {"mt": None, "rows": keep}      # (no claudebots folder there: a test's made-up data dir — memory only)
        return keep
    try:
        jsonio.write(p, {"rows": keep})
        mt = os.path.getmtime(p)
    except OSError:
        mt = None
    _CACHE[p] = {"mt": mt, "rows": keep}
    return keep


def _live(r, now):
    return r is not None and float(r.get("until") or 0) > now


# ---- book, look, release ----

def book(data, key, who, secs, for_="", n=None, now=None, **extra):
    """Take the key for who for secs. False: another holds it (live)."""
    now = time.time() if now is None else now
    with _LOCK:
        rows = dict(_load(data))
        r = rows.get(key)
        if _live(r, now) and r.get("who") is not None and who is not None and int(r["who"]) != int(who):
            return False
        row = {"who": int(who) if who is not None else None, "for": str(for_ or "")[:120], "until": round(now + secs, 1),
               "t": round(now, 1)}
        if n is not None:
            row["n"] = int(n)
        for k, v in extra.items():
            if v is not None:
                row[k] = v
        rows[key] = row
        _save(data, rows, now)
    return True


def holder(data, key, now=None):
    now = time.time() if now is None else now
    with _LOCK:
        r = _load(data).get(key)
    return dict(r) if _live(r, now) else None


def free(data, key, who, now=None):
    r = holder(data, key, now)
    return r is None or (who is not None and r.get("who") is not None and int(r["who"]) == int(who))


def release(data, key, who=None):
    with _LOCK:
        rows = dict(_load(data))
        r = rows.get(key)
        if r is None or (who is not None and r.get("who") is not None and int(r["who"]) != int(who)):
            return False
        rows.pop(key, None)
        _save(data, rows)
    return True


def rows(data, prefix="", now=None):
    now = time.time() if now is None else now
    with _LOCK:
        return {k: dict(r) for k, r in _load(data).items() if k.startswith(prefix) and _live(r, now)}


def release_all(data, who, prefix=""):
    """Every live key of who under prefix let go (a resident's occupation over, its need free)."""
    with _LOCK:
        rows_ = dict(_load(data))
        mine = [k for k, r in rows_.items() if k.startswith(prefix) and r.get("who") is not None and int(r["who"]) == int(who)]
        for k in mine:
            rows_.pop(k, None)
        if mine:
            _save(data, rows_)
    return mine


# ---- failures: «здесь не вышло, потому что …» ----

def scope_village(vid):
    return "v%s" % vid


def scope_bot(bot):
    return "b%s" % int(bot)


def failed(data, scope, what, now=None):
    """The live failure of what in scope (its why, at, until), or None."""
    return holder(data, "fail:%s:%s" % (scope, what), now)


def fail(data, scope, what, why, ladder=FAIL_LADDER, at=None, who=None, now=None):
    """A failure noted: set aside for the next step of its ladder (k-th failure: ladder[k-1])."""
    now = time.time() if now is None else now
    key = "fail:%s:%s" % (scope, what)
    with _LOCK:
        rows_ = dict(_load(data))
        old = rows_.get(key) or {}
        k = int(old.get("k") or 0) + 1 if now - float(old.get("t") or 0) < FAIL_FORGET else 1
        row = {"who": int(who) if who is not None else None, "for": str(what)[:120], "why": str(why or "")[:240],
               "until": round(now + ladder[min(k - 1, len(ladder) - 1)], 1), "t": round(now, 1), "k": k}
        if at:
            row["at"] = [int(v) for v in at][:3]
        rows_[key] = row
        _save(data, rows_, now)
    return dict(row)


def cleared(data, scope, what):
    return release(data, "fail:%s:%s" % (scope, what))


# ---- things kept in the bag ----

def hold_thing(data, who, code, n, for_="", secs=1800, now=None, add=True):
    """n of code kept in who's bag for a deed (a take from a store: routine.took_note). add: on top of a live hold."""
    now = time.time() if now is None else now
    key = "thing:%d:%s" % (int(who), code)
    old = holder(data, key, now)
    total = int(n) + (int(old.get("n") or 0) if (old and add) else 0)
    return book(data, key, who, secs, for_ or (old or {}).get("for", ""), n=total, now=now)


def things(data, who, now=None):
    """{code: n} of who's live thing holds."""
    pre = "thing:%d:" % int(who)
    return {k[len(pre):]: int(r.get("n") if r.get("n") is not None else 10 ** 6) for k, r in rows(data, pre, now).items()}


def keeps(ctx):
    """{code: n}: what this resident's bag keeps now — its thing holds and every computed holder, the most of each."""
    out = {}

    def add(d):
        for c, n in (d or {}).items():
            try:
                out[c] = max(int(out.get(c, 0)), int(n))
            except (TypeError, ValueError):
                continue
    data, bot = getattr(ctx, "data", None), getattr(ctx, "id", None)
    if data is None or bot is None:
        return out
    add(things(data, bot))
    try:                    # what it took from a store for its work (routine.took_note's flags, read as they are)
        import routine
        add(routine.taken_held(ctx))
    except Exception:      # noqa: BLE001
        pass
    try:                    # its goal, its begun building, a player's errand (occupation.goal_holds)
        import occupation
        codes = sorted(set(c for c in occupation._bag_codes(ctx.state()) if c))
        add(occupation.goal_holds(data, bot, codes, ctx))
    except Exception:      # noqa: BLE001 — a holder half read: the rest still hold
        pass
    try:                    # what a neighbour gave it lately (not to be carried back)
        import passledger
        add(passledger.received(data, bot))
    except Exception:      # noqa: BLE001
        pass
    return out


def holder_of_deed(key, now=None):
    """routine.CLAIM's live holder of a common deed: (bot, until) or None."""
    now = time.time() if now is None else now
    try:
        import routine
        cl = routine.CLAIM.get(key)
    except Exception:      # noqa: BLE001
        return None
    return tuple(cl) if cl and float(cl[1]) > now else None


def holder_of_item(vid, item, now=None):
    """commonboard.LEASE's live holder of a board item: (bot, until) or None."""
    now = time.time() if now is None else now
    try:
        import commonboard
        cl = commonboard.LEASE.get((vid, item))
    except Exception:      # noqa: BLE001
        return None
    return tuple(cl) if cl and float(cl[1]) > now else None


# ---- the wrappers (stage 2): a dict that mirrors itself into the store ----

class Claims(dict):
    """A dict key -> (bot, until) (routine.CLAIM, commonboard.LEASE): reads are the dict's (the service's memory, as
    before); every write is mirrored into bookings.json under prefix + key, and the dict is filled from the file at its
    first use, so a claim outlives a restart and the panel sees it. With no data dir set (use) — a plain dict (tests)."""

    def __init__(self, prefix, key_of=None):
        super().__init__()
        self.prefix = prefix
        self.key_of = key_of or (lambda k: str(k))
        self._loaded_for = None

    def _data(self):
        data = _DEFAULT["data"]
        if data and self._loaded_for != data:
            self._loaded_for = data
            try:
                now = time.time()
                for k, r in rows(data, self.prefix, now).items():
                    raw = k[len(self.prefix):]
                    if self._parse(raw) is not None and r.get("who") is not None:
                        dict.__setitem__(self, self._parse(raw), (int(r["who"]), float(r["until"])))
            except Exception:      # noqa: BLE001 — the file unreadable: the memory as before
                pass
        return data

    def _parse(self, raw):
        return raw

    def _mirror_set(self, k, v):
        data = self._data()
        if not data:
            return
        try:
            who, until = v[0], float(v[1])
            now = time.time()
            with _LOCK:
                rows_ = dict(_load(data))
                rows_[self.prefix + self.key_of(k)] = {"who": int(who), "for": str(k)[:120], "until": round(until, 1),
                                                       "t": round(now, 1)}
                _save(data, rows_, now)
        except Exception:      # noqa: BLE001 — not mirrored: the memory holds it all the same
            pass

    def _mirror_del(self, k):
        data = self._data()
        if data:
            try:
                release(data, self.prefix + self.key_of(k))
            except Exception:      # noqa: BLE001
                pass

    def __setitem__(self, k, v):
        self._data()
        dict.__setitem__(self, k, v)
        self._mirror_set(k, v)

    def __delitem__(self, k):
        dict.__delitem__(self, k)
        self._mirror_del(k)

    def pop(self, k, *default):
        had = k in self
        v = dict.pop(self, k, *default)
        if had:
            self._mirror_del(k)
        return v

    def clear(self):
        keys = list(self.keys())
        dict.clear(self)
        for k in keys:
            self._mirror_del(k)

    def get(self, k, default=None):
        self._data()
        return dict.get(self, k, default)

    def __getitem__(self, k):
        self._data()
        return dict.__getitem__(self, k)

    def __contains__(self, k):
        self._data()
        return dict.__contains__(self, k)

    def items(self):
        self._data()
        return dict.items(self)


def main(argv):
    data = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if "--data" in argv:
        i = argv.index("--data")
        data = argv[i + 1]
        del argv[i:i + 2]
    prefix = argv[1] if len(argv) > 1 else ""
    now = time.time()
    for k, r in sorted(rows(data, prefix, now).items()):
        print("%-48s %s до %s %s%s" % (k, r.get("who"), time.strftime("%H:%M", time.localtime(r["until"])),
                                     r.get("for") or "", (" — " + r["why"]) if r.get("why") else ""))


if __name__ == "__main__":
    main(sys.argv)
