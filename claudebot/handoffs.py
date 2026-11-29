"""Accept village deliveries without canceling the receiver's work or rest."""
import math
import re
import time


def activity(state):
    """None means unknown/unavailable; an empty string means genuinely idle."""
    if not state or time.time() - state.get("ts", 0) > 30:
        return None
    body = state.get("bot")
    if not body or body.get("alive") is False:
        return None
    task = body.get("task") or ""
    return task.split()[0] if task else ""


def can_receive(state):
    # Sitting at the fire is a good time to hand over a tool. Sleep and moving
    # or productive jobs remain unavailable to the routine's delivery picker.
    return activity(state) in ("", "wait", "rest")


HOLD_SECONDS = 150


def hold_args(state, key):
    if activity(state) is None:
        return []
    # Native receive affects idle wandering only, including when work began
    # between selecting the delivery and reading the receiver again.
    return ["receive", "key=" + key, "sec=%d" % HOLD_SECONDS]


def lease(giver, receiver):
    return {"to": int(receiver), "key": "%d:%d" % (giver, time.time_ns()),
            "until": time.time() + HOLD_SECONDS}


def remember(table, record):
    if record and record.get("until", 0) > time.time():
        table[(record["to"], record["key"])] = record["until"]


def forget(table, record):
    if record:
        table.pop((record["to"], record["key"]), None)


def held(table, receiver, now):
    for key, until in list(table.items()):
        if until <= now:
            table.pop(key, None)
    return any(key[0] == receiver for key in list(table))


def restore_claim(table, owner, job, timeout, now=None):
    """Keep an in-flight shared errand owned across a panel restart."""
    if not job or not job.get("id") or job["id"] == "now":
        return
    key = str(job.get("key") or "")
    # Old resource deliveries predate the persisted claim bit. Personal jobs
    # such as rest, sleep and making one's tools must never become shared.
    if not job.get("claim", bool(re.fullmatch(r"give-\d+", key))) or not key:
        return
    try:
        started = float(job.get("at") or 0)
    except (TypeError, ValueError):
        return
    now = time.time() if now is None else now
    if not math.isfinite(started):
        return
    deadline = min(started + timeout, now + timeout)
    if deadline <= now:
        return
    previous = table.get(key)
    if not previous or previous[1] <= now or previous[0] == owner:
        table[key] = (owner, deadline)
