"""The elder's standing duty: bags on the back (24.11.2026 «Тест-100»: 99 residents, not one bag worn, 79 of them with 13–16
of 16 places taken — «сумка полна» and things dropped everywhere; the owner: «поручить старосте время от времени
подсказывать им сделать сумки для расширения инвентаря, если такая возможность нужна и есть»).

No model here. The service's elder step (village_elder.tick) looks at each village whose elder is on, now and then:

  - needed: a resident who wears no bag and whose bag is nearly full (NEED_USED of its places taken);
  - possible: the goal «сумка за спину» (crafttrees: put on one from the bag or a store, a linen sack or a leather backpack
    when the stuff is at hand, else a reed basket of 10 cattail tops — a knife and reeds by the water) checks out by the
    graph for that resident (goals.check, ok True);
  - then one task of the elder (eldertasks, kind goal, `цель сумка_за_спину*1`) for the WHO_MOST who need it most — the
    work layer gives it to them as their village's need (worklayer._elder), never a word to all;
  - a resident who has put a bag on leaves the task; none left — the task is done; past its days — dropped; the next one
    not before AGAIN_DAYS game days later («время от времени»). Nobody needs one, or nobody can make one — no task.
  - the village short of room (storeduty.short, 27.11.2026: the bags full or the stores without places): the next task at
    once, for WHO_SHORT residents, first in priority — room comes before other steps.

The task carries by = DUTY_BY: the elder's daily run (village_elder._write_tasks) keeps it standing like the admin's, and
its digest names it so the model does not repeat it.
"""
import os
import time

import ctl
import eldertasks

DUTY_BY = "bags"
TID = "сумка за спину"
ARG = "сумка_за_спину*1"
NEED_USED = 13              # places taken of 16 (or of the bag's places scaled: 0.8 of them)
NEED_FILL = 0.8
WHO_MOST = 2                # residents one task names
WHO_SHORT = 4               # … while the village is short of room (storeduty.short): the bags first
CHECK_MOST = 5              # residents whose goal is checked by the graph in one look (a check costs 1–5 s)
DAYS = 2                    # a task stands so many game days after the one it was set on
AGAIN_DAYS = 1              # after a task closed: the next one not before so many game days
EVERY = 600                 # seconds between two looks at one village
BUDGET = 8.0                # seconds of one service step at most (tick_all): the villages not reached come next
NONE_BACKOFF = 3600         # nobody could make one: looked again after this
STATE = "bagduty.json"      # claudebots/elder/<vid>/: {"at", "day" (the last task closed on), "tried"}


def _state_path(data, vid):
    return os.path.join(eldertasks.folder(data, vid), STATE)


def _state(data, vid):
    s = ctl.read_json(_state_path(data, vid))
    return s if isinstance(s, dict) else {}


def _save_state(data, vid, s):
    import workplans
    os.makedirs(eldertasks.folder(data, vid), exist_ok=True)
    workplans.atomic(_state_path(data, vid), s)


def _body(data, bot):
    """The bot's body in its state (the mod's snapshot), {} when unknown."""
    import village_elder
    e = (village_elder._bots(data)[0] or {}).get(str(bot)) or {}
    p = e.get("state")
    s = ctl.read_json(os.path.join(data, *p.split("/"))) if p else ctl.read_json(
        os.path.join(data, "claudebots", str(bot), "state.json"))
    b = (s or {}).get("bot") if isinstance(s, dict) else None
    return b if isinstance(b, dict) else {}


def bag_of(data, bot):
    """{"used", "cap", "worn", "free"} of a resident's bag (efficiency.capacity), or None when not in the world."""
    import efficiency
    try:
        cap = efficiency.capacity(_body(data, bot))
    except Exception:      # noqa: BLE001
        cap = None
    if not cap:
        return None
    return {"used": cap["used"], "cap": cap["cap"], "worn": len(cap["bags"]), "free": max(0, cap["cap"] - cap["used"])}


def needy(data, bots):
    """[(bot id, bag)] of the residents who wear no bag and whose bag is nearly full, the fullest first."""
    out = []
    for k in bots:
        bag = bag_of(data, k)
        if not bag or bag["worn"] > 0:
            continue
        if bag["used"] >= min(NEED_USED, int(bag["cap"] * NEED_FILL + 0.999)):
            out.append((str(k), bag))
    return sorted(out, key=lambda kb: (kb[1]["free"], -kb[1]["used"], int(kb[0]) if kb[0].isdigit() else 0))


def can_make(data, bot):
    """(True, words) when the goal «сумка за спину» checks out for this resident now; (False, words) else."""
    import goals
    try:
        ctx = goals.ctx_for(data, bot)
        r = goals.check(ctx, ctx.rt, TID, 1, data=data)
    except Exception as ex:      # noqa: BLE001 — unchecked: not given
        return False, "%s: %s" % (type(ex).__name__, ex)
    return r.get("ok") is True and not r.get("done"), str(r.get("words") or "")


def _open(rec):
    return next((t for t in rec.get("tasks") or [] if t.get("by") == DUTY_BY and t.get("status", "open") == "open"), None)


def _why(bags):
    b = min(bags, key=lambda x: x["free"])
    return ("сумка %s (%d из %d), а за спиной ничего: корзина из 10 верхушек рогоза даёт ещё 3 места, "
            "мешок или рюкзак — больше; сделать и надеть" % ("полна" if b["free"] == 0 else "почти полна", b["used"], b["cap"]))


def _new_id(data, vid, rec):
    """The next task id, as the elder's run takes them (village_elder state nextId, never reused)."""
    import village_elder
    st = village_elder.state(data, vid)
    used = {str(t.get("id")) for t in rec.get("tasks") or []}
    nid = int(st.get("nextId") or 1)
    while "e%d" % nid in used:
        nid += 1
    st["nextId"] = nid + 1
    village_elder.save_state(data, vid, st)
    return "e%d" % nid


def tick(data, vid, now=None, bots=None, force=False):
    """One look at one village (at most every EVERY seconds): keeps the open bag task, or sets a new one. Returns what was
    done in words, or None."""
    now = time.time() if now is None else now
    st = _state(data, vid)
    if not force and now - float(st.get("at") or 0) < EVERY:
        return None
    st["at"] = round(now)
    try:
        return _tick(data, vid, now, st, bots)
    finally:
        _save_state(data, vid, st)


def _tick(data, vid, now, st, bots):
    import village_elder
    day = eldertasks.today(data)
    if day is None:
        return None
    bots = village_elder.living(data, vid) if bots is None else bots
    rec = eldertasks.load(data, vid)
    t = _open(rec)
    if t is not None:
        who = [str(w) for w in t.get("who") or []]
        left = [w for w in who if w in bots and (bag_of(data, w) or {}).get("worn", 0) == 0]
        if not left:
            t["status"], t["note"] = "done", "надели: " + (", ".join(bots.get(w, w) for w in who) or "—")
            st["day"] = day
        elif int(t.get("until") or day) < day:
            t["status"], t["note"] = "dropped", "срок вышел"
            st["day"] = day
        elif left != who:
            t["who"] = left
        else:
            return None
        eldertasks.save(data, vid, rec)
        return "%s: %s" % (t["id"], t["note"] or "осталось: " + ", ".join(bots.get(w, w) for w in left))
    # Room short in the village (storeduty: the bags full or the stores without places, 27.11.2026 «Проба»): the bags come
    # first — more residents a task, the next one at once, first in priority
    try:
        import storeduty
        short = storeduty.short(data, vid, bots)
    except Exception:      # noqa: BLE001
        short = False
    if not short and st.get("day") is not None and day < int(st["day"]) + AGAIN_DAYS:
        return None
    if st.get("tried") and now - float(st["tried"]) < NONE_BACKOFF:
        return None
    need = needy(data, bots)
    if not need:
        return None
    picked, why_not = [], []
    for k, bag in need[:CHECK_MOST]:
        ok, words = can_make(data, k)
        if ok:
            picked.append((k, bag))
            if len(picked) >= (WHO_SHORT if short else WHO_MOST):
                break
        else:
            why_not.append("%s: %s" % (bots.get(k, k), words[:120]))
    if not picked:
        st["tried"], st["whyNot"] = round(now), why_not[:3]
        return None
    st.pop("whyNot", None)
    tid = _new_id(data, vid, rec)
    task = {"id": tid, "kind": "goal", "need": None, "key": "цель", "arg": ARG, "title": "сделать и надеть сумку за спину",
            "why": _why([b for _k, b in picked]), "who": [k for k, _b in picked],
            "prio": 1 if short or min(b["free"] for _k, b in picked) == 0 else 2, "from": day,     # (a full bag stops every work)
            "until": day + DAYS, "status": "open", "note": "", "lever": "сумки", "ref": "сумки", "by": DUTY_BY,
            "made": round(now)}
    rec["tasks"] = [task] + list(rec.get("tasks") or [])
    eldertasks.save(data, vid, rec)
    return "%s: сумка за спину — %s" % (tid, ", ".join(bots.get(k, k) for k, _b in picked))


def tick_all(data, vids, now=None, budget=None):
    """tick() for the villages given, the longest unlooked first, while the step's seconds last (the graph's checks of
    ten villages at once took 44 s on «Тест-100»: the rest come at the next step); one village's failure never stops the
    others. [(vid, words)] of what was done."""
    out = []
    budget = BUDGET if budget is None else budget
    t0 = time.time()
    for vid in sorted(vids, key=lambda v: float(_state(data, v).get("at") or 0)):
        if time.time() - t0 > budget:
            break
        try:
            r = tick(data, vid, now)
        except Exception as ex:      # noqa: BLE001
            r = "ошибка: %s: %s" % (type(ex).__name__, str(ex)[:160])
        if r:
            out.append((vid, r))
    return out
