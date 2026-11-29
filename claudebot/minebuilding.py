"""A real carpenter work order before the miner opens a new shaft."""
import json
import math
import time

import minework as mw
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)


def design(m):
    x, y, z = m["entrance"]
    dx, dz = mw.DIRECTIONS[m["direction"]]
    sx, sz = -dz, dx
    # Rails beside the first two steps, never a roof/beam above the digging corridor.
    rails = [[x+dx*i+sx*side, y, z+dz*i+sz*side, "wattle-sticks-ew-free"]
             for side in (-2, 2) for i in range(3)]
    lights = [[x-dx+sx*side, y, z-dz+sz*side, "torch-basic-lit-up"] for side in (-2, 2)]
    name = "mine-"+m["id"]
    work = {"version": 1, "resultPlan": name, "stages": [
        {"key": "rails", "kind": "build", "label": "оградить начало шахтного спуска", "cells": rails},
        {"key": "light", "kind": "build", "label": "осветить вход шахты", "cells": lights}]}
    final = {"name": name, "kind": "mine-entrance", "origin": [x, y, z], "size": [5, 5],
             "gate": [x-dx, y, z-dz], "cells": rails+lights}
    return work, final


def project(ctx, m):
    return next((p for p in ctx.view.get("projects", []) if p.get("mineOwner") == ctx.id and
                 p.get("mineId") == m["id"] and p.get("state") != "dropped"), None)


def ready(ctx, m):
    p = project(ctx, m)
    return bool(p and p.get("state") == "done")


def plan(ctx, rt, m):
    from routine import Deed
    import village
    if project(ctx, m):
        return
    # Whoever is at building now (worklines «C»), else the miner itself: anyone may build it (no roles since 28.11).
    builders = [int(k) for k in ctx.members if str(k).isdigit() and worklines.ctx_line(ctx, int(k)) == "C"]
    builder = min(builders) if builders else ctx.id
    work, final = design(m)
    # Validate the fixed footprint before any work is posted; never order earthworks here.
    why = mw.protected(ctx.data, [c[:3] for s in work["stages"] for c in s["cells"]])
    if why:
        mw.failure(rt, ctx, why)
        return
    def post(c):
        name = final["name"]
        dest = mw.folder(c.data, builder)/"plans"
        mw.write(dest/(name+"-work.json"), work)
        mw.write(dest/(name+".json"), final)
        proof = m["density"]
        pid = village.project_add(c.data, c.vid, c.id, "shelter", "Вход шахты «%s»" % m["id"],
            why="%s: %s (%s‰). Строитель ставит ограждение и свет, шахтёр затем ведёт ступенчатую проходку." %
                (proof["ore"], proof["label"], proof["ppt"]), prio=2, near=m["entrance"], who=c.name(c.id),
            builder=builder, workplan=name+"-work", mineOwner=c.id, mineId=m["id"], state="build")
        return "заказ строителю %s" % pid
    yield Deed("miner-builder-order", "поручить строителю безопасный вход шахты", fn=post, night=True)
