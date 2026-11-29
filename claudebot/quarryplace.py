"""The village's soil quarry picked in a village without roles too (09.11 «Житница» №80): routine.quarry_work — a 9 × 9
plot «карьер» 56 blocks out on level medium soil (or better), once, by the village's ground keeper — ran only in the
routine of a role's day; in «Житница» no quarry was ever picked, and `digup soil-` dug where the body stood: Забава's
pond soil came from the old site's low soil 120 m off.

    nodes(ctx, rt)     lifetree provider: the quarry looked for and claimed, by the ground keeper, while there is none
"""
import re

IMP = 4.5                   # below one's occupation (7): a look round now and then, not the day's work


def nodes(ctx, rt):
    if rt is None or getattr(ctx, "vid", None) is None or not hasattr(rt, "night_key"):
        return
    plots = (getattr(ctx, "view", None) or {}).get("plots") or []
    if any(re.search(r"карьер|quarry", str(p.get("purpose") or "").lower()) and p.get("area") for p in plots):
        return
    import routine
    try:
        if ctx.id != routine.ground_keeper(ctx):
            return
    except Exception:      # noqa: BLE001
        return
    for d in routine.quarry_work(ctx, rt):
        if d is not None:
            d.quiet = True
            yield IMP, d
            return
