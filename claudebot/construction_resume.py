"""Use a recent physical building census to spend an available partial batch.

This only proposes normal craft/build orders. The native builder remains the
authority on reach, supports, inventory, foreign blocks and final completion.
"""
import hashlib
import json
import math
import os
import re
import time

FRESH = 120
RETRY = 600


from ctl import unsnowed     # the one helper: -snow, -snow2, -snow3 → -free


def snapshot(ctx, rec):
    import ctl
    rows = ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}
    rows = rows.get("boxes", []) if isinstance(rows, dict) else rows
    # Duplicate or stale registrations cannot choose the world we intend to use.
    rows = [b for b in rows if b.get("plan") == rec.get("plan")]
    if len(rows) != 1:
        return None
    snap = ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings", str(rows[0]["id"]) + ".json")) or {}
    if snap.get("plan") != rec.get("plan") or snap.get("box") != rows[0].get("box"):
        return None
    return snap


def remaining(ctx, rec, plan, snap=None):
    snap = snapshot(ctx, rec) if snap is None else snap
    if not snap:
        return None
    age = time.time() - snap.get("scanned", 0)
    # Native census times are rounded to whole seconds.
    if not -2 <= age <= FRESH or snap.get("scanned", 0) <= rec.get("resumeAttempt", {}).get("at", 0) + 1:
        return None
    box, palette, cells = snap.get("box", []), snap.get("palette", []), snap.get("cells", [])
    if len(box) != 6 or not palette or not plan.get("cells"):
        return None
    w, h, d = [box[i + 3] - box[i] + 1 for i in range(3)]
    if min(w, h, d) < 1 or len(cells) != w * h * d:
        return None
    todo = []
    for cell in plan["cells"]:
        if len(cell) != 4 or not isinstance(cell[3], str):
            return None
        x, y, z, expected = cell
        if not all(box[i] <= cell[i] <= box[i + 3] for i in range(3)):
            return None
        index = cells[((y - box[1]) * d + z - box[2]) * w + x - box[0]]
        if not isinstance(index, int) or not 0 <= index < len(palette):
            return None
        actual = palette[index].removeprefix("game:")
        # Snow on what was set there (slantedroofing-thatch-east-snow) is the piece set, snow in an empty cell is nothing
        # (15.10, the first snow: every roof looked foreign and no roof was resumed).
        if unsnowed(actual) == unsnowed(expected.removeprefix("game:")):
            continue
        # No new replacement permission, and no material estimate for piles.
        if actual != "air" and not actual.startswith(("tallgrass-", "snowlayer-")):
            return None
        todo.append(cell)
    return todo


def offer(ctx, rt, target, rec, plan):
    import routine as r
    # Existing fixture and fuel-pile recovery has different material semantics.
    if not (rec.get("lack") or "").startswith("slantedroofing"):
        return None
    # An observed dropped ingredient is still an existing resource, even when
    # the building census has cooled. Recover it before ordering or crafting more.
    loose = pickup(ctx, rec)
    if loose:
        return loose
    snap = snapshot(ctx, rec)
    todo = remaining(ctx, rec, plan, snap)
    cold = bool(snap and time.time() - snap.get("scanned", 0) > FRESH)
    if todo is None and not cold:
        return None
    carried = {}
    for code, n in ctx.bag():
        code = r.norm(code.removeprefix("game:"))
        carried[code] = carried.get(code, 0) + n
    if cold:
        # A cold census cannot tell us what to craft. But actual roofing in the
        # bag warrants one native attempt: Placing loads and checks the site.
        # Its material fingerprint prevents repeated trips with the same surplus.
        todo = plan.get("cells") or []
        roof = {r.norm(c[3].removeprefix("game:")) for c in todo if len(c) == 4
                and isinstance(c[3], str) and c[3].removeprefix("game:").startswith("slantedroofing")}
        if not any(carried.get(code, 0) for code in roof):
            return None
        if any(len(c) != 4 or not isinstance(c[3], str) for c in todo):
            return None
    needed = {}
    for cell in todo:
        code = r.norm(cell[3].removeprefix("game:"))
        needed[code] = needed.get(code, 0) + 1
    relevant = roof if cold else set(needed)
    for code in needed:
        recipe = r.clay_roof_recipe(code)
        if recipe:
            relevant.update(recipe[1])
    signature = hashlib.sha256(json.dumps(["cold" if cold else "fresh", todo,
                                          sorted((k, carried.get(k, 0)) for k in relevant)],
                                         separators=(",", ":")).encode()).hexdigest()[:20]
    attempt = rec.get("resumeAttempt") or {}
    if attempt.get("signature") == signature and time.time() - attempt.get("at", 0) < RETRY:
        return None
    first = r.norm(todo[0][3].removeprefix("game:")) if todo and not cold else None
    if first and not carried.get(first, 0):
        recipe = r.clay_roof_recipe(first)
        if not recipe:
            return None
        output, inputs = recipe
        batches = min(carried.get(raw, 0) // count for raw, count in inputs.items())
        amount = min(8, needed[first], batches * output)
        if amount <= 0:
            return None
        # Use only actual ingredients for this batch; normal craft checks the recipe.
        return r.Deed("craft-" + first, "сделать доступную часть кровли ×%d" % amount,
                      ["craft", "what=" + first, "n=%d" % amount], night=True, ok=r"crafted [1-9]")

    rec["resumeOffer"] = {"signature": signature, "plan": rec["plan"]}
    # A resident's hut has no project, so no title (13.10 the hut of bot 10: «str + None» stopped the carpenter's
    # whole plan at 12:23): its owner's name then.
    title = r.project_title(ctx, target) or (("хижина: " + ctx.name(int(target))) if str(target).isdigit() else str(target))
    return r.Deed("hut-resume-" + target, "достроить из принесённых деталей: " + title,
                  ["build", "plan=" + rec["plan"], "n=4"],
                  ok=r"\bplaced [1-9]\d* of|" + r.HUT_DONE,
                  # A batch laid is this deed's success though the building stopped short (the mod's `build plan=` fails
                  # then, since 20.11 e214: done only when every cell stands)
                  fine=r"\bplaced [1-9]\d* of",
                  done=lambda rr, cc, msg: settle(rr, cc, target, msg, True),
                  fail=lambda rr, cc, msg: settle(rr, cc, target, msg, False))


def settle(rt, ctx, target, message, good):
    import routine as r
    rec = (rt.st.get("huts") or {}).get(target) or {}
    offer = rec.pop("resumeOffer", {})
    who, at = int(target) if target.isdigit() else target, rec.get("at") or [0, 0, 0]
    # Partial progress is a successful work batch, never a completed building.
    if good and re.search(r.HUT_DONE, message or ""):
        r.hut_built(rt, ctx, who, at, message)
    else:
        r.hut_unfinished(rt, ctx, who, at, message)
        rt.st["huts"][target]["resumeAttempt"] = {"signature": offer.get("signature"), "at": time.time()}


def recover_hook(rt, job, good):
    match = re.fullmatch(r"hut-resume-(\w+)", job.get("key") or "")
    if not match:
        return None
    target = match[1]
    rec = (rt.st.get("huts") or {}).get(target) or {}
    offer = rec.get("resumeOffer") or {}
    if (not rec.get("plan") or offer.get("plan") != rec["plan"]
            or job.get("argv") != ["build", "plan=" + rec["plan"], "n=4"]):
        return None
    return lambda rr, cc, msg: settle(rr, cc, target, msg, good)


def pickup(ctx, rec):
    import routine as r
    if ctx.used() >= 16 or not ctx.pos() or not hasattr(ctx, "state"):
        return None
    needed = {r.norm(rec.get("lack") or "")}
    pending = list(needed)
    while pending:
        recipe = r.clay_roof_recipe(pending.pop())
        for code in (recipe[1] if recipe else {}):
            if code not in needed:
                needed.add(code)
                pending.append(code)
    for item in ctx.state().get("items") or []:
        code = item.get("code") or ""
        normalized = r.norm(code)
        pos = item.get("pos") or []
        if normalized not in needed or len(pos) != 3 or math.dist(ctx.pos(), pos) > 10:
            continue
        if any(r.norm(c) == normalized and n > 0 for c, n in ctx.bag()):
            continue
        return r.Deed("roof-pickup-" + normalized, "подобрать готовую деталь кровли",
                      ["pickup", "what==" + code, "r=10"], night=True, ok=r"picked up [1-9]")
    return None
