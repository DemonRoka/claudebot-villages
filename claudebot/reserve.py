"""Впрок (12.10: «деревенские по возможности должны готовить материалы впрок… например отлить слитки из всей
меди, а потом просто разогревать и ковать»; и: «не всё подряд — это на рассудительность самого агента»).

A resident's list of things to keep made ahead: claudebots/N/brain/reserve.json
    {"items": [{"what": <exact code>, "n": <how many to have>, "why": <words>, "t": <when set>}]}
The agent decides what and how much (handles_stock.py: `bot.py впрок …`); the routine makes them (routine.stock_up, the
last of plan(): only when the role and the common work have nothing), one deed at a time. What the bag and the village's
stores hold (the mod's census, stocks.py) counts; what is made goes to the store as usual (tidy, putaway).

How a thing is made:
  ingot-copper        cast from nuggets in the reusable ingot mold by the village fire — the crafter's (smithwork.ingot);
  raw things          gathered as for any work (routine.gather_land, woodcut, hay): firewood, sticks, flint, stones, clay,
                      dry grass, logs;
  anything else       crafted by its grid recipe (craft what= n=, up to 8 at a time); a craft short of something is set
                      aside for an hour and the reason kept for the agent (no requests to the neighbours: it is no order).
"""
import os
import re
import time

import ctl
import jsonio

FILE = "reserve.json"
MAX_ITEMS = 6
BATCH = 8
FAIL_WAIT = 3600
RAW = re.compile(r"^(firewood|stick|flint|drygrass|stone-[a-z]+|clay-(red|blue|fire)|log-placed-[a-z]+-ud)$")


def path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", FILE)


def load(data, bot):
    """The list: [{what, n, why, t}] (empty when there is none)."""
    d = ctl.read_json(path(data, bot)) or {}
    return [e for e in d.get("items") or [] if isinstance(e, dict) and e.get("what") and int(e.get("n") or 0) > 0]


def save(data, bot, items):
    jsonio.write(path(data, bot), {"items": items[:MAX_ITEMS]}, indent=1)


def in_stores(data, what, area):
    """How many the census sees in the stores of an area (village-<id> or base); None when it does not know."""
    try:
        import stocks
        return sum(int(h.get("n") or 0) for h in stocks.where("=" + what, data=data, kinds=("store",))
                   if not area or h.get("area") == area)
    except Exception:       # noqa: BLE001
        return None


def have(ctx, what):
    """In the bag and in the stores of its place."""
    area = ("village-%s" % ctx.vid) if ctx.v else "base"
    return ctx.count(r"^" + re.escape(what) + r"$") + (in_stores(ctx.data, what, area) or 0)


def method(what, kind=None):
    """How the routine makes it: 'ingot', 'raw' or 'craft'; None for what it cannot (an ingot of another metal, or of
    copper by someone who is not the crafter)."""
    if what.startswith("ingot-"):
        return "ingot" if what == "ingot-copper" and kind in (None, "M") else None
    if RAW.match(what):
        return "raw"
    return "craft"


def deeds(ctx, rt):
    """The next deed of the list, the first thing short first."""
    import routine as r
    for e in load(ctx.data, ctx.id):
        what, n = e["what"], int(e["n"])
        short = n - have(ctx, what)
        if short <= 0:
            continue
        how = method(what, ctx.kind())
        if how == "ingot":
            import smithwork
            yield from smithwork.ingot(ctx, rt, fetch=False)
        elif how == "raw":
            d = r.gather_land(ctx, what, short)
            if d is None and what.startswith("log-placed-") and ctx.has("axe"):
                d = r.woodcut(ctx, what.split("-")[2])
            if d is None and what == "drygrass" and (ctx.has("knife") or ctx.has("scythe")):
                d = r.hay_deed(ctx)
            if d:
                yield d
        elif how == "craft":
            def failed(rr, c, msg, what=what):
                rr.st["aside"]["reserve-" + what] = time.time() + FAIL_WAIT
                rr.set_flag("reserve-fail-" + what, [round(time.time()), (msg or "")[:160]])

            def made(rr, c, msg, what=what):
                rr.set_flag("reserve-fail-" + what, None)
            yield r.Deed("reserve-" + what, "впрок: %s (%s из %d)" % (what, n - short, n),
                         ["craft", "what=" + what, "n=%d" % min(short, BATCH)], night=True, done=made, fail=failed)
