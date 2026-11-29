"""A fight or a storm is one stretch of danger for the agent, not a turn per blow (25.11 «Проба» 19:40–20:00: a temporal
storm, eight residents killed again and again at their spawn — 223 Haiku turns in 20 minutes against ~20 in 10 normally,
up to 12 claude.exe at once on the owner's PC; the turns were woken by blows at low health (every one), deaths and
comings back, monsters seen within 12 m, fights' ends, neighbours' deaths seen).

The body fights, retreats and waits on the death screen by itself (Defense.cs, CombatSafety.cs, SpawnCamp.cs); the
agent decides only what the body cannot. So:
  - the danger's events (blow, fight, death, coming back, a hostile creature seen, a neighbour's death or beating seen,
    the storm's stages) open a phase; inside it they wake the agent once at most — the first that would have woken it
    by the old rules (the brain's own triggers);
  - the phase lasts while those keep coming and while the storm is about to break or raging; QUIET s of none (and the
    storm waning or over) end it;
  - at its end one summary event («[опасность позади] …: погиб(ла) N раз, ран M, боёв K, буря …») wakes the agent once,
    if anything happened after the one wake;
  - words said to the resident (a player's, a neighbour's) wake it as ever.
State on the brain (a dict): {on, start, last, woke, after, deaths, backs, hurts, fights, foes{}, killed{}, witnessed,
storm}. No file: a restart of the service begins a new phase with the next danger event.
"""
import re
import time

QUIET = 90                  # s with no danger event (and no storm) that end a phase
STORM_HOLD = 1200           # s: a storm stage this old with no later word holds the phase no longer (its «over» lost)
STORM_ON = ("imminent", "raging")
DIED_RX = re.compile(r"^the bot died(?: \(([^)]*)\))?")
BACK_RX = re.compile(r"^the bot came back to life")
NOTICE_DANGER = re.compile(r"wolf|bear|drifter|locust|shiver|bowtorn|hyena|boar|lion|tiger|eidolon|erel", re.I)


def kind(e):
    """The danger event's kind, or None."""
    t = e.get("type")
    if t == "hurt":
        if e.get("source") in ("Revive",) or str(e.get("kind") or "") == "Heal" or e.get("by") == "revive":
            return None
        return "hurt"
    if t == "fight":
        return "fight"
    if t == "bot":
        msg = str(e.get("msg") or "")
        if DIED_RX.match(msg) and "for good" not in msg:
            return "death"
        if BACK_RX.match(msg):
            return "back"
        return None
    if t == "notice":
        if e.get("what") == "storm" and e.get("household"):
            return "storm"
        if e.get("witness") in ("death", "hit"):
            return "witness"
        if e.get("what") == "creature" and (e.get("hostile") or NOTICE_DANGER.search(str(e.get("code") or ""))):
            return "foe"
    return None


def _new(now):
    return {"on": True, "start": now, "last": now, "woke": False, "after": 0, "deaths": 0, "backs": 0, "hurts": 0,
            "fights": 0, "foes": {}, "killed": {}, "witnessed": 0, "storm": None, "stormSeen": None}


def observe(st, e, now=None):
    """An event seen (every one, before the wake is judged): the phase opened or kept on, its counts. Returns the state."""
    k = kind(e)
    if k is None:
        return st
    now = now or time.time()
    if k == "storm" and e.get("stage") not in STORM_ON and not (st and st.get("on")):
        return st                           # (the storm's end with no phase on: nothing to open)
    if not st or not st.get("on"):
        st = _new(now)
    st["last"] = now
    if st.get("woke"):
        st["after"] = int(st.get("after") or 0) + 1
    if k == "death":
        st["deaths"] += 1
        m = DIED_RX.match(str(e.get("msg") or ""))
        by = (m.group(1) or "") if m else ""
        by = by.split(" by ")[-1] if " by " in by else by
        if by:
            st["killed"][by] = int(st["killed"].get(by) or 0) + 1
    elif k == "back":
        st["backs"] += 1
    elif k == "hurt":
        st["hurts"] += 1
    elif k == "fight":
        if e.get("state") == "start" or str(e.get("msg") or "").find("ran at me") >= 0:
            st["fights"] += 1
    elif k == "foe":
        c = str(e.get("name") or e.get("code") or "?")
        st["foes"][c] = int(st["foes"].get(c) or 0) + 1
    elif k == "witness":
        st["witnessed"] += 1
    elif k == "storm":
        st["storm"], st["stormAt"] = e.get("stage"), now
        if e.get("stage") in STORM_ON:
            st["stormSeen"] = e.get("strength") or True
    return st


def gate(st, e, base):
    """Whether this event wakes the agent: `base` is the brain's old verdict. Inside a phase a danger event wakes once."""
    if kind(e) is None or not st or not st.get("on"):
        return base
    if base and not st.get("woke"):
        st["woke"], st["after"] = True, 0
        return True
    return False


def due(st, now=None):
    """The phase over: (summary event or None, new state). Called on the brain's beat."""
    if not st or not st.get("on"):
        return None, st
    now = now or time.time()
    storm = st.get("storm") in STORM_ON and now - float(st.get("stormAt") or 0) < STORM_HOLD
    if storm or now - float(st.get("last") or 0) < QUIET:
        return None, st
    ev = None
    # A summary only when there is something the agent did not hear: more after its one wake, or a death or a storm in a
    # stretch that never woke it (a wolf seen and gone is no turn of its own).
    if (st.get("woke") and int(st.get("after") or 0) > 0) or (not st.get("woke") and (st.get("deaths") or st.get("stormSeen"))):
        ev = {"type": "danger", "t": now, "msg": summary(st, now)}
    return ev, None


def summary(st, now=None):
    now = now or time.time()
    mins = max(1, int(round((float(st.get("last") or now) - float(st.get("start") or now)) / 60.0)))
    parts = []
    if st.get("stormSeen"):
        parts.append("буря времени прошла" if st.get("storm") not in STORM_ON else "буря времени")
    if st.get("deaths"):
        who = ", ".join("%s ×%d" % kv for kv in sorted(st["killed"].items(), key=lambda kv: -kv[1])[:3])
        parts.append("погиб(ла) %d раз%s" % (st["deaths"], " (%s)" % who if who else ""))
    if st.get("fights"):
        parts.append("боёв %d" % st["fights"])
    if st.get("hurts"):
        parts.append("ударов по мне %d" % st["hurts"])
    if st.get("foes"):
        parts.append("видел(а): %s" % ", ".join(sorted(st["foes"])[:4]))
    if st.get("witnessed"):
        parts.append("видел(а), как били или убили соседей: %d" % st["witnessed"])
    return ("[опасность позади] %d мин опасности: %s. Тело само дралось, отходило и ждало с возрождением; теперь тихо — "
            "реши, что дальше (вещи у мест смерти тело подберёт само)." % (mins, "; ".join(parts) or "обошлось"))
