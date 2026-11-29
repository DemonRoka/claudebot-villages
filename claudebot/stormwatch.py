"""The temporal storm as a resident knows it (25.11 «Проба» massacre): the game tells every player the storm's stages —
approaching, imminent, raging, waning, over (Household.cs E1 notice {"what": "storm", "stage": …} to every resident).
brains.take() keeps the last stage the resident was told in brain/storm.json; the autopilot (stormshelter.py, the
deathloot's walk back) asks here. A stage older than STALE with no word of the end is taken as over (a restart of the
server loses the «over»)."""
import jsonio
import os
import time

STALE = {"approaching": 3 * 3600, "imminent": 1200, "raging": 2400, "waning": 1200}     # s: a stage this old, no later word
DANGER = ("imminent", "raging")         # monsters about: indoors, no walks back to the place of death


def _path(data, bot):
    return os.path.join(str(data), "claudebots", str(bot), "brain", "storm.json")


def note(data, bot, e):
    """A household storm notice taken (brains.take): its stage kept."""
    if e.get("what") != "storm" or not e.get("stage"):
        return
    rec = {"stage": str(e["stage"]), "t": round(float(e.get("t") or time.time()), 1), "strength": e.get("strength")}
    p = _path(data, bot)
    try:
        jsonio.write(p, rec, ensure_ascii=True)
    except OSError:
        pass


def stage(data, bot, now=None):
    """The last stage told, or "calm". The body's own senses (state.json senses.storm, Senses.cs: the storm on or
    announced), when fresh, overrule a stage whose «over» was lost."""
    now = now or time.time()
    rec = jsonio.read(_path(data, bot), kind=dict)
    if rec is None:
        return "calm"
    st = str(rec.get("stage") or "calm")
    if now - float(rec.get("t") or 0) > STALE.get(st, 0):
        return "calm"
    try:
        s = jsonio.read(os.path.join(str(data), "claudebots", str(bot), "state.json"), {}, kind=dict)
        sen = s.get("senses")
        fresh = now - float(s.get("ts") or 0) < 120 and float(s.get("ts") or 0) > float(rec.get("t") or 0) + 30
        if isinstance(sen, dict) and sen.get("storm") is False and fresh:
            return "calm"
    except (OSError, ValueError, TypeError):
        pass
    return st


def dangerous(data, bot, now=None):
    return stage(data, bot, now) in DANGER
