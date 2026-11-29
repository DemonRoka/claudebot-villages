"""A missing store is local evidence, not proof that its material is unavailable."""
import re
import time


def available(rt, row):
    if rt is None:
        return True
    now = time.time()
    pos = row.get("pos")
    observed = row.get("t") or 0
    return not any(rec.get("pos") == pos and rec.get("until", 0) > now
                   and rec.get("at", 0) >= observed
                   for rec in rt.flag("missing-stores", []))


def failed(rt, ctx, message, fallback):
    # Parse the native receipt rather than a captured planning target. After a
    # reload, regenerating the old deed can already select a different store.
    if "my bag is full" in (message or ""):
        return  # tidy will make room; the resource has not become unavailable
    match = re.search(r"(?:no container at|the container at) (-?\d+) (-?\d+) (-?\d+)(?: is gone)?", message or "")
    if match and ("no container at" in match.group(0) or match.group(0).endswith(" is gone")):
        pos = [int(v) for v in match.groups()]
        now = time.time()
        records = [rec for rec in rt.flag("missing-stores", [])
                   if rec.get("until", 0) > now and rec.get("pos") != pos]
        rt.set_flag("missing-stores", (records + [{"pos":pos,"at":now,"until":now+120}])[-24:])
        return
    # A blocked route or unmatched contents is not evidence that a
    # container disappeared. Keep the existing retry policy for those failures.
    rt.set_flag(fallback, time.time()+600)
