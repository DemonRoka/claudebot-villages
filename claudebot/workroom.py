"""Free a work slot using an observed, registered store with local retry limits."""
import json
import math
import time

GENERAL = {"chest", "trunk", "labeledchest", "stationarybasket", "storagevessel", "crate"}


def known(ctx):
    import stocks
    if not hasattr(ctx, "_workroom_area"):
        ctx._workroom_area = next((a for a in stocks.census(ctx.data).get("areas", [])
            if a.get("key") == "village-%s" % ctx.vid and -2 <= time.time()-a.get("t",0) <= 120), None)
    return ctx._workroom_area


def destinations(ctx, code):
    now = time.time()
    registered = {tuple(s["pos"]) for s in ctx.view.get("stores", [])
                  if s.get("pos") and not s.get("seal") and not s.get("cellar")}
    if not registered or not ctx.pos():
        return []
    choices = []
    for area in [known(ctx)] if known(ctx) else []:
        for store in area.get("stores", []):
            pos = store.get("pos", [])
            if tuple(pos) not in registered or store.get("kind") not in GENERAL or store.get("free", 0) <= 0:
                continue
            items = store.get("items") or {}
            if store["kind"] == "crate" and items and any(c != code for c in items):
                continue
            key = "workroom-" + code + "-" + ",".join(map(str, pos))
            if ctx.rt.flag(key, 0) > now:
                continue
            choices.append((0 if code in items else 1, math.dist(ctx.pos(), pos), pos, key))
    return sorted(choices)


def unload(ctx, code, n):
    import routine as r
    choices = destinations(ctx, code)
    if not choices:
        return None
    _, _, pos, key = choices[0]
    steps = [{"do":"goto", "x":pos[0], "y":pos[1], "z":pos[2], "near":2.5},
             {"do":"store", "what":"="+code, "n":n, "pos":pos}]
    return r.Deed(key, "освободить место в сумке: "+code,
                  ["seq", "steps="+json.dumps(steps,separators=(",",":"))],
                  night=True, ok=r"put [1-9]",
                  fail=lambda rt,c,msg: rt.set_flag(key,time.time()+180))
