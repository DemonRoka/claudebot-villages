"""Order kiln inputs for the whole committed clay roof, including conversions.

This publishes a material goal. Crafting, kiln capacity, deliveries and building
stay with their existing physical workers and recipes.
"""
import collections
import math
import os
import re


def shingles(demand, carried):
    """Expand shared intermediates together, spending each carried stack once."""
    import routine as r
    need = collections.Counter()
    have = collections.Counter()
    for code, n in demand.items():
        code = r.norm(code.removeprefix("game:"))
        if r.clay_roof_recipe(code) and n > 0:
            need[code] += n
    for code, n in carried:
        have[r.norm(code.removeprefix("game:"))] += max(0, n)
    # Half/end pieces convert from a base or ridge. Merge all those inputs with
    # the roof's direct demand before rounding the batches for bases/ridges.
    for converted in (True, False):
        for code in list(need):
            recipe = r.clay_roof_recipe(code)
            if not recipe:
                continue
            output, inputs = recipe
            is_conversion = any(r.clay_roof_recipe(raw) for raw in inputs)
            if is_conversion != converted:
                continue
            missing = max(0, need.pop(code) - have.pop(code, 0))
            batches = math.ceil(missing / output)
            for raw, per in inputs.items():
                need[raw] += batches * per
    return {code: max(0, n - have.get(code, 0)) for code, n in need.items()
            if code.startswith("shingle-burned-") and n > have.get(code, 0)}


def committed(ctx, rt):
    """Only our adopted draft and physically observed unfinished plans count."""
    import ctl
    import routine as r
    import construction_resume
    demand = collections.Counter()
    seen = set()

    def allowed(target):
        if r.project_id(target) is None:
            return True
        project = r.project_of(ctx, target)
        return bool(project and project.get("state") not in ("done", "dropped")
                    and not project.get("redo") and project.get("builder") in (None, ctx.id))

    draft = rt.st.get("hut") or {}
    if draft.get("for") is not None and draft.get("need") and allowed(str(draft["for"])):
        demand.update(draft["need"])
        if draft.get("plan"):
            seen.add(draft["plan"])
    for target, rec in (rt.st.get("huts") or {}).items():
        if rec.get("complete") or not rec.get("plan") or rec["plan"] in seen or not allowed(str(target)):
            continue
        plan = ctl.read_json(os.path.join(r.plans_dir(ctx), rec["plan"] + ".json")) or {}
        left = construction_resume.remaining(ctx, rec, plan)
        if left is None:
            continue  # a cold census does not justify manufacturing a whole old roof
        demand.update(r.norm(cell[3].removeprefix("game:")) for cell in left)
        seen.add(rec["plan"])
    return demand


def shortage(ctx, rt):
    import routine as r
    demand = committed(ctx, rt)
    if not demand:
        return {}
    need = shingles(demand, ctx.bag())
    # Existing fired stock is supply, not another order to the kiln. Normal
    # from_store takes it; missing/stale stock observations give no credit.
    return {code: n for code, raw in need.items()
            if (n := max(0, raw - (r.stored(ctx, r"^" + re.escape(code) + r"$") or 0))) > 0}


def publish(ctx, rt, item):
    import ctl
    import routine as r
    # A delivery can arrive between proposing this deed and executing it.
    fresh = r.Ctx(ctx.data, ctx.id, ctl.bots_list())
    fresh.rt = rt
    n = shortage(fresh, rt).get(item, 0)
    current = next((w.get("n", 0) for w in fresh.view.get("wants", [])
                    if w.get("for") == fresh.id and w.get("item") == item), 0)
    if n > current:
        r.village.post_want(fresh.data, fresh.id, fresh.name(fresh.id), item, n,
                            "вся оставшаяся черепичная кровля по принятому чертежу")


def plan(ctx, rt):
    import routine as r
    for item, n in sorted(shortage(ctx, rt).items()):
        current = next((w.get("n", 0) for w in ctx.view.get("wants", [])
                        if w.get("for") == ctx.id and w.get("item") == item), 0)
        if n > current:
            yield r.Deed("roof-order-" + item, "заказать всю оставшуюся кровлю: %s ×%d" % (item, n),
                          fn=lambda c, item=item: publish(c, rt, item), night=True)
