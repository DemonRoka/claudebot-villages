"""Explicit small work plans may use a carpenter's material-waiting time without losing the main building."""
import time

import sitework


def plan(ctx, rt):
    # Homes and the first storehouse keep the builder until they are finished.
    unfinished = {key for key, record in rt.st.get("huts", {}).items() if not record.get("complete")}
    if not unfinished or any(not key.startswith("p") for key in unfinished):
        return
    candidates = [p for p in ctx.view.get("projects", [])
                  if p.get("whenWaiting") is True and p.get("builder") == ctx.id
                  and p.get("state") in ("design", "gather", "build") and not p.get("redo")
                  and p.get("workplan") and "p" + str(p["id"]) not in unfinished]
    for project in sorted(candidates, key=lambda p: (p.get("prio", 3), p.get("t", 0), p["id"])):
        work = sitework.load(ctx, project["workplan"])
        # No new excavation/delegation or a second large building. The AI supplies a bounded design once.
        if any(stage["kind"] != "build" for stage in work["stages"]):
            continue
        cells = {tuple(c[:3]) for stage in work["stages"] for c in stage["cells"]}
        if len(cells) > sitework.BATCH:
            continue
        deeds = [d for d in sitework.plan(ctx, rt, project) if d is not None
                 and rt.st.get("aside", {}).get(d.key, 0) <= time.time()]
        if deeds:
            yield from deeds
            return
