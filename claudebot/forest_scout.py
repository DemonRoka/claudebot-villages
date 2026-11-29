"""Bounded physical expeditions for a promised batch of resin; no generated dialogue."""
import jsonio
import math
import os
import re
import time

KEY = "forestry-resin-expedition"
GROVES = "forestry-resin-groves"
RINGS = (180, 240, 320)


def memory(rt):
    return dict(rt.flag(KEY) or {})


def groves(rt):
    return [row["pos"] for row in rt.flag(GROVES, [])
            if isinstance(row, dict) and len(row.get("pos") or []) == 3]


def heading_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "resin-heading.json")


def heading(rt):
    """The direction the agent chose for the next trip (handles_forest `resin к …`: brain/resin-heading.json {x, z, at}),
    while it is newer than the one this routine took (its memory's headingAt): {"point": [x, z], "at": at}, else None."""
    data, bot = getattr(rt, "data", None), getattr(rt, "id", None)
    if data is None or bot is None:
        return None
    h = jsonio.read(heading_path(data, bot))
    try:
        point, at = [int(h["x"]), int(h["z"])], float(h["at"])
    except (ValueError, KeyError, TypeError):
        return None
    if at <= float(memory(rt).get("headingAt") or 0):
        return None
    return {"point": point, "at": at}


def active(rt):
    return len(memory(rt).get("target") or []) == 2 or heading(rt) is not None


def advance(rt, point, delay, result):
    state = memory(rt)
    if state.get("target") != point:
        return                         # an old receipt must not consume a newer expedition
    # (A trip the agent sent somewhere leaves the circuit where it was.)
    state.update(target=None, index=state.get("index", 0) + (0 if state.pop("byHeading", None) else 1),
                 after=time.time() + delay, last=result[:400])
    rt.set_flag(KEY, state)


def arrived(rt, ctx, point, msg):
    import woodcutter
    state = memory(rt)
    if state.get("target") != point:
        return
    fresh = woodcutter.fresh_position(ctx)
    if fresh and math.dist([fresh[0], fresh[-1]], point) <= 40:
        return                         # a failed final hop still reached a useful survey area
    advance(rt, point, 300, "approach failed: " + (msg or ""))


def surveyed(rt, ctx, point, msg):
    import routine as r
    if memory(rt).get("target") != point:
        return
    origin = re.search(r"\baround (-?\d+) (-?\d+) \(r \d+,", msg or "")
    if not origin or math.dist([int(origin[1]), int(origin[2])], point) > 40:
        advance(rt, point, 300, "survey did not confirm the expedition area")
        return
    nearest = re.search(r"; nearest: (.*)$", msg or "")
    finds = []
    for fragment in (nearest[1].split(", ") if nearest else []):
        found = re.fullmatch(r"(.+?) (-?\d+) (-?\d+) (-?\d+)", fragment.strip())
        if found:
            pos = [int(found[2]), int(found[3]), int(found[4])]
            # Native survey reports nearby finds, never resources outside its area.
            if math.dist([pos[0], pos[-1]], [int(origin[1]), int(origin[2])]) <= 46:
                finds.append((found[1], pos))
    if finds:
        r.village.add_finds(ctx.data, ctx.vid, finds, ctx.name(ctx.id))
    saved = list(rt.flag(GROVES, []))
    for kind, pos in finds:
        if kind != "trees pine":
            continue
        saved = [row for row in saved if math.dist([row["pos"][0], row["pos"][-1]], [pos[0], pos[-1]]) >= 16]
        saved.append({"pos": pos, "at": time.time()})
    rt.set_flag(GROVES, saved[-24:])
    advance(rt, point, 120, msg)


def recover_hook(job, good):
    found = re.fullmatch(r"forestry-resin-scout-(walk|survey)_(-?\d+)_(-?\d+)", job.get("key") or "")
    if not found:
        return None
    point = [int(found[2]), int(found[3])]
    if found[1] == "walk":
        return (lambda state, c, msg: None) if good else lambda state, c, msg: arrived(state, c, point, msg)
    if good:
        return lambda state, c, msg: surveyed(state, c, point, msg)
    return lambda state, c, msg: advance(state, point, 300, "survey failed: " + (msg or ""))


def plan(ctx, rt):
    import routine as r
    state = memory(rt)
    now = time.time()
    h = heading(rt)
    if h:
        # The agent's direction: the next trip goes there now, in place of the circuit's next point (once per heading).
        state.update(target=h["point"], deadline=now + 600, after=0, headingAt=h["at"], byHeading=True)
        rt.set_flag(KEY, state)
    if now < state.get("after", 0) or ctx.used() >= 15:
        return
    point = state.get("target")
    if point and now > state.get("deadline", now + 1):
        yield r.Deed("forestry-resin-scout-timeout", "отложить затянувшуюся разведку",
                     fn=lambda c: advance(rt, point, 300, "expedition time limit"))
        return
    # Take provisions before setting out. The ordinary hunger/rest plan stays first.
    if not point and ctx.count(r.FOOD.pattern) < 2:
        def no_food(s, c, msg):
            saved = memory(s)
            saved.update(after=time.time() + 600, last="provisions unavailable: " + (msg or "")[:200])
            s.set_flag(KEY, saved)
        yield r.Deed("forestry-resin-provisions", "взять еду для лесной разведки", ["getfood", "n=4"],
                     ok=r"took", fail=no_food)
        return
    if not point:
        index = max(0, int(state.get("index", 0)))
        if index >= len(RINGS) * 8:
            def rest_search(c):
                rt.set_flag(KEY, dict(index=0, after=time.time() + 3600, last="bounded scouting circuit completed",
                                      headingAt=memory(rt).get("headingAt")))
                rt.ask(None, "Известные рощи и круг лесной разведки проверены, торговая партия смолы ещё не собрана. "
                             "Реши сам: дождаться новых подтёков, договориться с торговцем или выбрать новое направление "
                             "(resin к x,z или resin к северу 300).")
            yield r.Deed("forestry-resin-scout-rest", "подвести итог лесной разведки", fn=rest_search)
            return
        center = ctx.center()
        if not center:
            return
        angle = math.radians((index % 8) * 45 + (22.5 if index // 8 % 2 else 0))
        point = [int(center[0] + RINGS[index // 8] * math.cos(angle)),
                 int(center[-1] + RINGS[index // 8] * math.sin(angle))]
        def choose(c):
            saved = memory(rt)
            saved.update(index=index, target=point, deadline=time.time() + 600, after=0)
            rt.set_flag(KEY, saved)
        yield r.Deed("forestry-resin-scout-plan", "выбрать новое направление лесной разведки", fn=choose)
        return
    here = ctx.pos()
    if not here:
        return
    distance = math.dist([here[0], here[-1]], point)
    suffix = "_%d_%d" % tuple(point)
    if distance > 40:
        edge = [int(p + (h - p) * 25 / distance) for p, h in zip(point, (here[0], here[-1]))]
        yield r.Deed("forestry-resin-scout-walk" + suffix, "пройти к новому участку леса",
                     ["travel", "%d,%d" % tuple(edge)],
                     fail=lambda s, c, msg: arrived(s, c, point, msg))
        return
    yield r.Deed("forestry-resin-scout-survey" + suffix, "осмотреть новый участок леса",
                 ["survey", "r=32"], ok=r"around -?\d+ -?\d+ \(r \d+,",
                 done=lambda s, c, msg: surveyed(s, c, point, msg),
                 fail=lambda s, c, msg: advance(s, point, 300, "survey failed: " + (msg or "")))
