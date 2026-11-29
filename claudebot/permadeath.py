"""Пермасмерть жителей (21.11, docs/permadeath-survival-audit.md P0-1, решения §8.3 и §8.7) — сторона службы.

Тело и запись ведёт мод (`src/Permadeath.cs`): переключатель — `permadeath` в `claudebots/bots.json` (панель:
«НПС → ☠ Пермасмерть»); погибший при включённом переключателе больше не возрождается, его запись —
`claudebots/N/dead.json` (когда, где, от чего, кто убил), а в bots.json он стоит не в «bots», а в «dead». Поэтому всё,
что читает «bots» (агенты `brains.py`, распорядок, Жизнь, характер, смотритель), считает его ушедшим само.

Здесь — то, что держит не мод, а доска деревни и общие записи (`sweep`, служба зовёт его каждый такт):
- из членов деревни — в «fallen» доски (`village.fall`): списки живых, едоки (`foodbudget` идёт по распорядку), стройки
  («builder» не среди жителей — берёт другой) его больше не видят;
- его брони (`booking`), взятые просьбы соседей и свои просьбы (`village.wants`), дело по плану (`workplans`) — свободны;
- его дело «за вещами после смерти» (`deathloot`) закрыто: за вещами погибшего специально никто не идёт (§8.7).
Отметка — `claudebots/N/brain/gone.json`: сделано один раз; админ оживил (`revive` в моде) — житель снова в «bots», и
`sweep` возвращает его в деревню (`village.rise`) и снимает отметку.

Свидетели смерти (docs/world-events-catalog.md C2) — потом: место для них — `on_death`.
"""
import jsonio
import os
import time

MARK = "gone.json"


def _read(p, default=None):
    return jsonio.read(p, default)


def _list(data):
    return _read(os.path.join(str(data), "claudebots", "bots.json"), {}) or {}


def enabled(data, doc=None):
    """The manager's switch (bots.json «permadeath»)."""
    return bool((doc if doc is not None else _list(data)).get("permadeath"))


def dead_entries(data, doc=None):
    """The dead residents' bots.json records («dead»)."""
    return [d for d in (doc if doc is not None else _list(data)).get("dead") or [] if isinstance(d, dict) and d.get("id") is not None]


def dead_ids(data, doc=None):
    return {int(d["id"]) for d in dead_entries(data, doc)}


def record(data, bot):
    """claudebots/N/dead.json, or None."""
    return _read(os.path.join(str(data), "claudebots", str(bot), "dead.json"))


def _mark_path(data, bot):
    return os.path.join(str(data), "claudebots", str(bot), "brain", MARK)


def _write(p, value):
    jsonio.write(p, value, indent=1)


def on_death(data, bot, rec):
    """The hook of the witnesses (catalog C2): who saw the death learns of it here — later. Nothing now: nobody is told
    (§8.7, no broadcast)."""
    return None


def release(data, bot, rec=None):
    """Everything the living hold for resident `bot` let go of; each step on its own (one failing leaves the others).
    Returns [what was done]."""
    import booking
    import village
    rec = rec if rec is not None else (record(data, bot) or {})
    done = []

    def step(name, fn):
        try:
            r = fn()
            if r:
                done.append("%s: %s" % (name, r if not isinstance(r, bool) else "да"))
        except Exception as ex:      # noqa: BLE001 — one store broken must not keep the rest held
            done.append("%s: ошибка %s" % (name, ex))

    step("деревня", lambda: _fall(data, bot, rec))
    step("брони", lambda: len(booking.release_all(data, bot)))
    step("несёт просьбы", lambda: village.drop_carrier(data, bot))
    step("свои просьбы", lambda: _drop_wants(data, bot))
    step("дело по плану", lambda: _cancel_plan(data, bot))
    step("за вещами", lambda: _drop_deathloot(data, bot))
    step("свидетели", lambda: on_death(data, bot, rec))
    return done


def _fall(data, bot, rec):
    import village
    r = village.fall(data, bot, rec)
    return False if r is False else ("из деревни %s" % r if r is not None else "из жителей базы")


def _drop_wants(data, bot):
    import village
    n = {"n": 0}

    def fn(b):
        for _vid, pl in village._places(b):
            ws = pl.get("wants") or []
            keep = [w for w in ws if str(w.get("for")) != str(bot)]
            n["n"] += len(ws) - len(keep)
            if len(keep) != len(ws):
                pl["wants"] = keep
        return None
    village._change(data, fn)
    return n["n"]


def _cancel_plan(data, bot):
    import workplans
    try:
        p = workplans.read(data, bot)
    except ValueError:
        return False
    if not p or p.get("phase") in workplans.TERMINAL:
        return False
    workplans.control(data, bot, "cancel")
    return "отменено"


def _drop_deathloot(data, bot):
    p = os.path.join(str(data), "claudebots", str(bot), "brain", "deathloot.json")
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def sweep(data):
    """Called by the service each beat: the newly dead let go (once, the mark), a member record that came back for a
    dead one taken out again, the revived back in their village. Returns [lines of what was done]."""
    import village
    doc = _list(data)
    dead = dead_ids(data, doc)
    living = {int(b["id"]) for b in doc.get("bots") or [] if isinstance(b, dict) and b.get("id") is not None}
    out = []
    board = None
    for bot in sorted(dead):
        mark = _mark_path(data, bot)
        rec = record(data, bot) or {}
        old = _read(mark) if os.path.exists(mark) else None
        # (a mark of an earlier death — revived and dead again between two sweeps — is not this death's)
        if old is None or (rec.get("t") is not None and (old or {}).get("deathT") not in (None, rec.get("t"))):
            done = release(data, bot, rec)
            _write(mark, {"t": round(time.time(), 1), "deathT": rec.get("t"), "done": done, "cause": rec.get("causeText")})
            out.append("%s погиб(ла): %s" % (rec.get("name") or bot, "; ".join(done) or "держать было нечего"))
            continue
        if board is None:
            board = village.load(data)
        if str(bot) in board["members"]:        # something wrote it back (a member record made anew): out again
            village.fall(data, bot, record(data, bot) or {})
            out.append("%s: снова убран(а) из жителей" % bot)
    for bot in sorted(living):
        mark = _mark_path(data, bot)
        if os.path.exists(mark):
            r = village.rise(data, bot)
            os.remove(mark)
            out.append("%s оживлён(а) админом%s" % (bot, "" if r is False else ", снова в деревне" if r is not None else ""))
    return out


def fallen_view(data, doc=None):
    """The panel: [{id, name, female, color…, village, villageName, t, pos, cause, killer, date}] of the dead, the latest
    first."""
    import village
    doc = doc if doc is not None else _list(data)
    try:
        board = village.load(data)
    except Exception:      # noqa: BLE001
        board = {"villages": [], "fallen": [], "members": {}}
    where = {str(r.get("bot")): r.get("village") for r in board.get("fallen") or [] if not r.get("revived")}
    out = []
    for d in dead_entries(data, doc):
        rec = record(data, d["id"]) or {}
        # (the service has not let it go yet: still a member of its village)
        vid = where[str(d["id"])] if str(d["id"]) in where else village.place_of(board, d["id"])
        v = village.village_of(board, vid)
        out.append({"id": d["id"], "name": d.get("name") or rec.get("name"), "female": d.get("female"),
                    "color": d.get("color"), "look": d.get("look"), "brain": d.get("brain"), "model": d.get("model"),
                    "persona": d.get("persona"), "village": vid, "villageName": v["name"] if v else None,
                    "t": rec.get("t"), "date": rec.get("date"), "pos": rec.get("pos"), "cause": rec.get("causeText"),
                    "type": rec.get("type"), "source": rec.get("source"), "killer": rec.get("killer"),
                    "weapon": rec.get("weapon"), "record": bool(rec)})
    return sorted(out, key=lambda r: -float(r.get("t") or 0))
