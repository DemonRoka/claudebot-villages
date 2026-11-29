"""Home by its own trail, whatever took it far (08.11 «Брод» №67): the body's way out of the village is kept as points
(rt.st «trail»), whatever it did — an occupation, a goal, a deed; far from the village, hungry, with nothing to eat in
the bag and no neighbour with food by, the life tree walks it back point by point (goto path=, the mod's recorded route)
before the store's own walk — the pathfinder's way back over water and slopes is what failed (Забава 330 m south-east at
26 %, «caught on the way», the goal «вернуться к складу» tried and failed). №64 was the same for the trek alone.

    note(ctx, rt)        the body's place onto the trail (every STEP m out of HOME_R; cleared at home; a jump — anew)
    deed(ctx, rt, pct)   the walk home by the trail, or None (near, fed, no trail, set aside)
"""
import json
import math
import time

HOME_R = 48          # within this of the village's centre the body is home: the trail is cleared
FAR = 96             # farther than this, hungry with no food: home by the trail
STEP = 16            # a point every this many metres
JUMP = 140           # a move bigger than this between two looks (a teleport, a death): the trail starts anew
KEEP = 80            # points kept (the newest)
KEY = "instinct-trail-home"


def _xz(p):
    return [p[0], p[-1]]


def _home(ctx):
    try:
        c = ctx.hut_center() if hasattr(ctx, "hut_center") else ctx.center()
    except Exception:      # noqa: BLE001
        c = None
    return c if c and len(c) >= 2 else None


def note(ctx, rt):
    if rt is None:
        return
    here, home = ctx.pos(), _home(ctx)
    if not here or not home:
        return
    tr = rt.st.get("trail")
    if math.dist(_xz(here), _xz(home)) <= HOME_R:
        if tr:
            rt.st["trail"] = []
        return
    tr = tr if isinstance(tr, list) else []
    pt = [int(here[0]), int(round(here[1])), int(here[-1])]
    if tr and math.dist(_xz(tr[-1]), _xz(here)) > JUMP:
        tr = []
    if tr and math.dist(_xz(tr[-1]), _xz(here)) < STEP:
        return
    tr.append(pt)
    rt.st["trail"] = tr[-KEEP:]


def far(ctx):
    here, home = ctx.pos(), _home(ctx)
    return bool(here and home and math.dist(_xz(here), _xz(home)) > FAR)


def deed(ctx, rt, pct):
    """The walk home by the trail (the points in reverse) when it is far; None otherwise."""
    if rt is None or not far(ctx):
        return None
    try:                    # (№71: home only when there is food at home — else the food is looked for where it is)
        import lifetree
        if not lifetree.store_food(ctx):
            return None
    except Exception:      # noqa: BLE001
        pass
    if (rt.st.get("aside") or {}).get(KEY, 0) > time.time():
        return None
    here = ctx.pos()
    tr = rt.st.get("trail") or []
    points = [p for p in reversed(tr) if math.dist(_xz(p), _xz(here)) > 4]
    if not points:
        return None
    import routine as R

    def done(r, c, msg):
        r.st["trail"] = []

    def fail(r, c, msg):
        r.st.setdefault("aside", {})[KEY] = time.time() + 600
    return R.Deed(KEY, "голод %d %%, еды нет, далеко от деревни — домой своим следом (%d точек)" % (pct, len(points)),
                  ["goto", "path=" + json.dumps(points, separators=(",", ":"))], ok=r"arrived|reached|done",
                  night=True, quiet=True, done=done, fail=fail)
