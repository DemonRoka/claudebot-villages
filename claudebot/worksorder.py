"""A board order of works drawn by the village architect (23.11.2026, the player: all construction goes through the
architect — a fence round a garden, a garden, a pen, a pit, paths, terraces): its plan (archsite.works_plan) done by
residents step by step, as a player would:

  1. dig   — the cells the plan cuts out of the ground (`dig plan=`),
  2. till  — the plan's farmland, tilled with a hoe (`till cells=[[x,z],…]`),
  3. water — each water cell of the plan (the middle of a 3×3 garden cell, a basin) filled from a bucket
             (`water pour=true at=[x,y,z] prepare=true` — the mod fills the vessel at the nearest water),
  4. build — the plan's blocks (fence, gate, paths, walls) with the materials gathered, as any architect's plan
             (routine.hut: `build plan=`), which closes the order.

The order's progress is kept on it (`works`: dug, tilled, watered cells), so any resident goes on where another
stopped. See docs/architect-all-construction.md.
"""
import json
import os
import time

import jsonio
import village


def mend(plan):
    """A works plan drawn before 26.11.2026 made fit for the builders (True when it changed): a block only the creative
    inventory has («Тест-100» e4: `packeddirt-trampledearth`, 15 cells of a coal pit's path, «I know no recipe» on every
    resident) becomes the craftable block of its look; the plan carries `replace`, so what stands in a cell of the plan —
    the soil a path or a floor is set into — is dug out as the block is set, as a player digs it (e5, order 368:
    «placed 0 of 18 … taken by soil-low-normal (replace=true to dig it out first)»; Housing.cs reads the plan's `replace`)."""
    import archcatalog
    changed = False
    cells = plan.get("cells") or []
    for c in cells:
        if len(c) > 3 and isinstance(c[3], str):
            alt = archcatalog.craftable(c[3])
            if alt != c[3]:
                c[3] = alt
                changed = True
    mats = plan.get("materials")
    if isinstance(mats, dict):
        for k in [k for k in mats if archcatalog.craftable(k) != k]:
            alt = archcatalog.craftable(k)
            mats[alt] = mats.get(alt, 0) + mats.pop(k)
            changed = True
    if plan.get("kind") == "works" and cells and not plan.get("replace"):
        plan["replace"] = True
        changed = True
    return changed


def _plan(ctx, p):
    """The plan of the order: the builder's copy, else the architect's (copied into this resident's plans, where the mod
    reads `build plan=` / `dig plan=`)."""
    import routine
    name = p.get("plan")
    if not name:
        return None
    mine = os.path.join(routine.plans_of(ctx, ctx.id), name + ".json")
    for path in (mine, _architect_copy(ctx, name)):
        if path and os.path.exists(path):
            plan = jsonio.read(path, kind=dict)
            if plan is None:
                continue
            changed = mend(plan)        # (a plan drawn before the fix)
            if path != mine or changed:
                os.makedirs(os.path.dirname(mine), exist_ok=True)
                with open(mine, "w", encoding="utf-8") as f:
                    json.dump(plan, f, ensure_ascii=False)
            return plan
    return None


def _architect_copy(ctx, name):
    try:
        import village_architect as va
        return os.path.join(va.vdir(ctx.data, ctx.vid), "plans", name + ".json")
    except Exception:       # noqa: BLE001
        return None


def _mark(pid, **kv):
    """A step's receipt on the order (done=lambda r, c, msg)."""
    def done(r, c, msg):
        def fn(b):
            for _, v in village._places(b):
                for q in v.get("projects", []):
                    if q["id"] == pid:
                        w = q.setdefault("works", {})
                        for k, val in kv.items():
                            if k == "tilledTo":
                                w["tilledTo"] = max(int(w.get("tilledTo") or 0), val)
                            elif k == "watered":
                                w.setdefault("watered", [])
                                if val not in w["watered"]:
                                    w["watered"].append(val)
                            else:
                                w[k] = val
                        return True
            return False
        village._change(c.data, fn)
    return done


TILL_PART = 400            # cells a till takes at once (TillSkill)


def bucket(ctx):
    """A bucket for the water of the plan: from the stores, made (5 planks and a rope or twine), else asked for."""
    from routine import Deed, from_store, want_once
    d = from_store(ctx, "woodbucket", 1)
    if d:
        return d
    if ctx.count(r"^plank-") >= 5 and ctx.count(r"^(rope|flaxtwine)$"):
        return Deed("works-bucket", "собрать ведро для воды по плану", ["craft", "what=woodbucket", "n=1"], night=True)
    return want_once(ctx, "woodbucket", 1, "ведро — носить воду в огород по плану")


def nearest_water(ctx, at):
    """The nearest water the village knows (its finds), as gardenwork takes it."""
    finds = ctx.view.get("finds") or {}
    sources = [w["pos"] for w in (finds.get("water") or []) if isinstance(w.get("pos"), list) and len(w["pos"]) == 3] \
        if isinstance(finds, dict) else []
    if not sources:
        return None
    return min(sources, key=lambda s: (s[0] - at[0]) ** 2 + (s[2] - at[2]) ** 2)


def _release(pid, secs, why):
    """The order let go for a while (fn=lambda c): no bucket, no water known, a step that failed — its builder freed so
    another resident (one with a bucket, one who knows water) may take it, the wait and its reason on the order, a line
    in the diary (24.11.2026 review: a garden order kept its builder and stood forever when he had no bucket)."""
    def fn(c, msg=None):
        note = why + ((": " + str(msg)[:160]) if msg else "")

        def change(b):
            for _, v in village._places(b):
                for q in v.get("projects", []):
                    if q["id"] == pid:
                        w = q.setdefault("works", {})
                        w["waitUntil"] = round(time.time() + secs)
                        w["waitWhy"] = note
                        q["builder"] = None
                        q.pop("builderName", None)
                        return True
            return False
        village._change(c.data, change)
        village.diary_add(c.data, c.id, "работы по плану отложены: " + note)
    return fn


def _failed(pid, secs, why):
    """fail= of a step: the order let go for a while with the game's answer as the reason."""
    rel = _release(pid, secs, why)
    return lambda r, c, msg: rel(c, msg)


def _finish(ctx, pid, why):
    village.project_set(ctx.data, pid, ctx.name(ctx.id), state="done", note=why)


def plan(ctx, rt, p, wood=None):
    """The next deed of a works order, or nothing (all done: the order closed)."""
    from routine import Deed
    pl = _plan(ctx, p)
    pid = p["id"]
    if pl is None:
        return
    w = p.get("works") or {}
    if (w.get("waitUntil") or 0) > time.time():
        return              # (let go for a while: no bucket, no water known, a step that failed — _release)
    if p.get("builder") is None:
        # (taken by a deed: a look — the dispatcher's — changes nothing on the board)
        yield Deed("works-%d-take" % pid, "взять работы по плану: %s" % (p.get("title") or "работы"), night=True,
                   fn=lambda c: village.project_set(c.data, pid, c.name(c.id), builder=c.id, state="build"))
        return
    name, title = pl.get("name") or p.get("plan"), p.get("title") or "работы"
    key = "works-%d-" % pid
    if pl.get("dig") and not w.get("dug"):
        yield Deed(key + "dig", "вынуть землю по плану: %s" % title, ["dig", "plan=" + name],
                   done=_mark(pid, dug=True), fail=_failed(pid, 1800, "землю по плану вынуть не вышло"))
        return
    till = pl.get("till") or []
    done_to = int(w.get("tilledTo") or 0) if not w.get("tilled") else len(till)
    if done_to < len(till):
        part = till[done_to:done_to + TILL_PART]
        # (TillSkill takes 400 cells at most; «nothing to till» — the part tilled already, a run before a restart)
        yield Deed(key + "till-%d" % done_to, "вспахать грядки по плану (%d из %d): %s" % (done_to, len(till), title),
                   ["till", "cells=" + json.dumps(part, separators=(",", ":"))],
                   ok=r"tilled [1-9]|already farmland|nothing to till", fine=r"nothing to till",
                   done=_mark(pid, tilledTo=done_to + len(part)), fail=_failed(pid, 1800, "вспахать по плану не вышло"))
        return
    left = [c for c in pl.get("water") or [] if c not in (w.get("watered") or [])]
    if left:
        if not ctx.count(r"^woodbucket"):
            d = bucket(ctx)
            if d is not None:
                yield d
            else:           # (asked for already: let another resident, one with a bucket, go on)
                yield Deed(key + "wait-bucket", "отложить работы: нет ведра — %s" % title, night=True,
                           fn=_release(pid, 1800, "нет ведра для воды (просьба о ведре на доске)"))
            return
        c = left[0]
        src = (pl.get("waterFrom") or {}).get("from") or nearest_water(ctx, c)
        if src is None:     # (no water known near: the explorers' finds or the plan's own source will tell)
            yield Deed(key + "wait-water", "отложить работы: не знаю воды рядом — %s" % title, night=True,
                       fn=_release(pid, 3600, "не знаю воды рядом с местом — нужна найденная вода"))
            return
        argv = ["water", "pour=true", "prepare=true", "what=woodbucket", "at=" + ",".join(map(str, c)),
                "source=" + ",".join(map(str, src))]
        yield Deed(key + "water-%d" % len(left), "налить воду в лунку по плану (%d осталось): %s" % (len(left), title),
                   argv, ok=r"poured [1-9].*litres.*basin|fresh water already at", done=_mark(pid, watered=c),
                   fail=_failed(pid, 600, "налить воду в лунку не вышло"))
        return
    if pl.get("cells"):
        import routine
        spec = routine.project_spec(ctx, rt, p, wood)
        if spec is None:
            yield Deed(key + "wait-spec", "отложить работы: план не читается — %s" % title, night=True,
                       fn=_release(pid, 3600, "план построек не прочитался"))
            return
        yield from routine.hut(ctx, rt, "p%d" % pid, wood, spec)      # (the materials, `build plan=`; hut_built closes it)
        return
    yield Deed(key + "done", "работы по плану готовы: %s" % title, fn=lambda c: _finish(c, pid, "работы по плану готовы"),
               night=True)
