"""The elder's standing duty: a weapon carried (26.11.2026 «Проба», a tropical island with spotted hyenas: the residents held
flint knives, axes and shovels, nobody had a spear, and Федот died twice in four minutes to hyenas; the owner: «нужно дать
старосте подсказку, чтобы НПС носили с собой оружие, чтобы можно было отбиваться от агрессивных зверей, потому что сейчас у
них только ножи»).

No model here, as with bags (bagduty.py). The service's elder step (village_elder._duties) looks at each village whose elder
is on, now and then:

  - needed: a resident without a real weapon in the bag, the hotbar or a hand (beastwatch.armed: a spear, a blade; a bow
    with arrows, a sling with stones — a knife, an axe, a shovel are tools) — in a world where beasts attack first
    (worldfacts.peaceful: no duty in a peaceful one); the one a beast killed lately first;
  - possible: the goal «копьё» (skilltree: from the stores — a copper or bronze one the smith made is there too —, knapped of
    flint and a stick, else of another hard stone) checks out by the graph for that resident (goals.check, ok True);
  - then one task of the elder (eldertasks, kind goal, `цель копьё*1`) for the WHO_MOST who need it most — the work layer
    gives it to them as their village's need (worklayer._elder);
  - a resident who carries a weapon leaves the task; none left — the task is done; past its days — dropped; the next one
    at the next look (EVERY s): everyone armed in turn. Nobody can make one — looked again after NONE_BACKOFF.

The spear stays with the resident: tools never leave the bag when it is tidied (routine.TOOLS, crafttrees.ROOM_KEEP), and the
body's fight takes the best weapon it carries, a spear first by its reach (Defense.cs TakeBestWeapon).

The task carries by = DUTY_BY: the elder's daily run keeps it standing (village_elder.STANDING, _admin_open), and its digest
names it so the model does not repeat it.
"""
import os
import time

import ctl
import eldertasks

DUTY_BY = "arms"
TID = "копьё"
ARG = "копьё*1"
WHO_MOST = 2                # residents one task names
CHECK_MOST = 5              # residents whose goal is checked by the graph in one look
DAYS = 2                    # a task stands so many game days after the one it was set on
EVERY = 600                 # seconds between two looks at one village
BUDGET = 8.0                # seconds of one service step at most (tick_all)
NONE_BACKOFF = 3600         # nobody could make one: looked again after this
STATE = "armsduty.json"     # claudebots/elder/<vid>/: {"at", "tried", "whyNot"}


def _state_path(data, vid):
    return os.path.join(eldertasks.folder(data, vid), STATE)


def _state(data, vid):
    s = ctl.read_json(_state_path(data, vid))
    return s if isinstance(s, dict) else {}


def _save_state(data, vid, s):
    import workplans
    os.makedirs(eldertasks.folder(data, vid), exist_ok=True)
    workplans.atomic(_state_path(data, vid), s)


def carried(data, bot):
    """The codes a resident carries (bag, hotbar, hands), or None when not in the world."""
    import bagduty
    b = bagduty._body(data, bot)
    if not b:
        return None
    import beastwatch
    return beastwatch.codes_of({"bot": b})


def is_armed(data, bot):
    import beastwatch
    c = carried(data, bot)
    return None if c is None else beastwatch.armed(c)


def needy(data, bots, now=None):
    """[bot id] of the residents in the world without a weapon: the ones a beast killed lately first."""
    import beastwatch
    out = []
    for k in bots:
        if is_armed(data, k) is False:
            out.append(str(k))
    return sorted(out, key=lambda k: (beastwatch.died_lately(data, k, now, within=3 * 3600) is None,
                                      int(k) if k.isdigit() else 0))


def can_make(data, bot):
    """(True, words) when the goal «копьё» checks out for this resident now; (False, words) else."""
    import goals
    try:
        ctx = goals.ctx_for(data, bot)
        r = goals.check(ctx, ctx.rt, TID, 1, data=data)
    except Exception as ex:      # noqa: BLE001 — unchecked: not given
        return False, "%s: %s" % (type(ex).__name__, ex)
    return r.get("ok") is True and not r.get("done"), str(r.get("words") or "")


def _open(rec):
    return next((t for t in rec.get("tasks") or [] if t.get("by") == DUTY_BY and t.get("status", "open") == "open"), None)


def _why(data, picked, now):
    import beastwatch
    killed = [k for k in picked if beastwatch.died_lately(data, k, now, within=3 * 3600)]
    lead = "зверь убил одного из них недавно; " if killed else ""
    return (lead + "в округе агрессивные звери, а у них только ножи и топоры: копьё бьёт на 3,5 м — зверь не успевает "
            "достать, после удара гиена обычно убегает. Взять со склада или сделать (кремень или твёрдый камень и палка) и "
            "носить с собой")


def tick(data, vid, now=None, bots=None, force=False):
    """One look at one village (at most every EVERY seconds): keeps the open task, or sets a new one. What was done, or None."""
    now = time.time() if now is None else now
    st = _state(data, vid)
    if not force and now - float(st.get("at") or 0) < EVERY:
        return None
    st["at"] = round(now)
    try:
        return _tick(data, vid, now, st, bots)
    finally:
        _save_state(data, vid, st)


def _peaceful(data, now):
    try:
        import worldfacts
        return bool(worldfacts.peaceful(data, now))
    except Exception:      # noqa: BLE001 — unknown: beasts may attack, the duty stands
        return False


def _tick(data, vid, now, st, bots):
    import bagduty
    import village_elder
    day = eldertasks.today(data)
    if day is None:
        return None
    bots = village_elder.living(data, vid) if bots is None else bots
    rec = eldertasks.load(data, vid)
    t = _open(rec)
    if t is not None:
        who = [str(w) for w in t.get("who") or []]
        left = [w for w in who if w in bots and is_armed(data, w) is False]
        if not left:
            t["status"], t["note"] = "done", "с оружием: " + (", ".join(bots.get(w, w) for w in who) or "—")
        elif int(t.get("until") or day) < day:
            t["status"], t["note"] = "dropped", "срок вышел"
        elif left != who:
            t["who"] = left
        else:
            return None
        eldertasks.save(data, vid, rec)
        return "%s: %s" % (t["id"], t["note"] or "осталось: " + ", ".join(bots.get(w, w) for w in left))
    if _peaceful(data, now):
        return None
    if st.get("tried") and now - float(st["tried"]) < NONE_BACKOFF:
        return None
    need = needy(data, bots, now)
    if not need:
        return None
    picked, why_not = [], []
    for k in need[:CHECK_MOST]:
        ok, words = can_make(data, k)
        if ok:
            picked.append(k)
            if len(picked) >= WHO_MOST:
                break
        else:
            why_not.append("%s: %s" % (bots.get(k, k), words[:120]))
    if not picked:
        st["tried"], st["whyNot"] = round(now), why_not[:3]
        return None
    st.pop("whyNot", None)
    st.pop("tried", None)
    tid = bagduty._new_id(data, vid, rec)
    task = {"id": tid, "kind": "goal", "need": None, "key": "цель", "arg": ARG, "title": "носить с собой оружие: копьё",
            "why": _why(data, picked, now), "who": picked, "prio": 1, "from": day, "until": day + DAYS, "status": "open",
            "note": "", "lever": "оружие", "ref": "оружие", "by": DUTY_BY, "made": round(now)}
    rec["tasks"] = [task] + list(rec.get("tasks") or [])
    eldertasks.save(data, vid, rec)
    return "%s: копьё — %s" % (tid, ", ".join(bots.get(k, k) for k in picked))


def tick_all(data, vids, now=None, budget=None):
    """tick() for the villages given, the longest unlooked first, while the step's seconds last; one village's failure
    never stops the others. [(vid, words)] of what was done."""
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
