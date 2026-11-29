"""An explicitly assigned keeper continues one physical village charcoal pit."""
import copy


def assignment(ctx):
    return (ctx.view.get("done") or {}).get("charcoal-duty")


def owns(ctx):
    duty = assignment(ctx)
    return isinstance(duty, dict) and type(duty.get("owner")) is int and duty["owner"] == ctx.id


def allowed(ctx):
    # Older villages retain the carpenter's existing behaviour.
    return assignment(ctx) is None or owns(ctx)


def working(ctx, rt):
    return allowed(ctx) and rt is not None and (rt.flag("charpit") or {}).get("state") in ("dug", "ringed")


def keep(ctx, code):
    if not working(ctx, ctx.rt):
        return 0
    if (code or "").startswith("soil-"):
        return len((ctx.rt.flag("charpit") or {}).get("ring") or []) + 1
    return 0


def geometry(duty):
    pit = duty.get("pit") or {}
    keys = ("a", "b", "lid", "top")
    positions = [pit.get(key) for key in keys]
    ring = pit.get("ring")
    if not isinstance(ring, list) or len(ring) != 4:
        return None
    if any(not isinstance(p, list) or len(p) != 3 or any(type(x) is not int for x in p)
           for p in positions + ring):
        return None
    return copy.deepcopy({key: pit[key] for key in keys + ("ring",)})


def plan(ctx, rt):
    import routine as r
    if not owns(ctx):
        return
    pit = rt.flag("charpit") or {}
    place = geometry(assignment(ctx))
    if not place:
        return
    if not pit.get("a"):
        # Transfer geometry only. An old owner's estimate cannot certify fuel,
        # a burning controller or finished charcoal in the world.
        yield r.Deed("charpit-adopt", "принять обслуживание деревенской угольной ямы",
                     fn=lambda c: rt.set_flag("charpit", dict(place, state="lit", checked=False, nextCheck=0)))
        return
    if any(pit.get(key) != place[key] for key in ("a", "b", "lid", "top")):
        # The keeper remembers a pit of its own. One still at work (dug, ringed, laid, burning) is finished first; an idle
        # one gives way to the village's pit it was handed (till 11.10 the handover silently did nothing here).
        if pit.get("state") in ("dug", "ringed", "laid", "lit"):
            return
        yield r.Deed("charpit-adopt", "принять обслуживание деревенской угольной ямы",
                     fn=lambda c: rt.set_flag("charpit", dict(place, state="lit", checked=False, nextCheck=0)))
        return
    if pit.get("state") == "dug" and not pit.get("laid"):
        wanted = sum(int(w["n"]) for w in ctx.view.get("wants", [])
                     if w["item"] == "charcoal" and w["for"] != ctx.id)
        if wanted > ctx.count(r"^charcoal$") and (r.stored(ctx, r"^charcoal$") or 0) >= wanted - ctx.count(r"^charcoal$"):
            deed = r.from_store(ctx, "charcoal", wanted)
            if deed:
                yield deed
            return
    for deed in r.charcoal_pit(ctx, rt):
        if deed and deed.key == "woodcut-" + ctx.wood():
            import woodcutter
            deed = woodcutter.fell(ctx, rt, ctx.wood(), needed=8)
        yield deed
