"""Food bought from the game's traders when the village runs short (03.11, «голод как у игрока» п. 9): a player with
rusty gears walks to the trader's wagon and buys bread or meat when the harvest and the hunt fall short. The mod remembers
the traders its residents saw (Traders.cs: `traders`, and in passing within 16 m) and writes them to
claudebots/traders.json — {id: {name, kind, pos, money, sells: [{what, name, lot, price, stock}], buys, seen}}; the buying
itself is the mod's `barter` (to the wagon, whole lots, the trader's prices and stock, paid in gears from the bag).

The game's traders that sell food (assets 1.22 config/tradelists): agriculture — bread ×8 for ~2 gears, cooked red meat
×8, berries, parsnips, cheese, honeycomb; survival goods — bread; village folk (Liga, Beata, Gerhardt) — bread, meat,
cheese, cured meat. A lot of eight breads feeds a resident two days and more.

Only a resident who carries gears (or finds them in the village's stores) and only while the village has less than
TRADE_DAYS of food a resident: the fallback, not the way of life. No gears, no trader seen — nothing (the hunt, the water
and the roots go on as before).

    plan(ctx, rt) → routine.Deed generator (villagefood.deeds, step 5, before the water and the game)
"""
import jsonio
import math
import os
import re

import thresholds

GEAR = "gear-rusty"
TRADE_DAYS = thresholds.FOOD_DAYS_TRADE     # 1.0: under this many days of food a resident the village buys
WANT_DAYS = 3.0             # how much it buys at most: up to this many days for everyone
FAR = 600                   # a trader this far from the village's centre is not walked to for food
SEEN_DAYS = 30              # a trader not seen for longer is not counted on (a wanderer may have moved on)


def path(data):
    return os.path.join(data, "claudebots", "traders.json")


def known(data):
    """The remembered traders ({id: snapshot}), {} with none."""
    return jsonio.read(path(data), {}, kind=dict)


def offers(data, at, day=None):
    """[{trader, name, pos, dist, what, lot, price, stock, sat}] — the food lots the remembered traders sell within FAR of
    `at` ([x, z] or [x, y, z]), the most satiety a gear first, then the nearer."""
    import foodbudget
    out = []
    for tid, t in known(data).items():
        pos = t.get("pos") or []
        if len(pos) < 3:
            continue
        dist = math.dist([pos[0], pos[2]], [at[0], at[-1]]) if at else 0.0
        if dist > FAR:
            continue
        if day is not None and t.get("seen") is not None and day - float(t["seen"]) > SEEN_DAYS:
            continue
        for lot in t.get("sells") or []:
            what = str(lot.get("what") or "")
            sat = foodbudget.value(what) * int(lot.get("lot") or 1)
            price = int(lot.get("price") or 0)
            if sat <= 0 or price <= 0 or int(lot.get("stock") or 0) <= 0:
                continue
            out.append({"trader": str(tid), "name": t.get("name") or "торговец", "pos": pos, "dist": dist, "what": what,
                        "lot": int(lot.get("lot") or 1), "price": price, "stock": int(lot["stock"]), "sat": sat})
    out.sort(key=lambda o: (-o["sat"] / float(o["price"]), o["dist"]))
    return out


def choice(offers_, gears, short):
    """(offer, lots) to buy with `gears` for `short` satiety: the best value first, as many lots as it takes, can pay
    and the trader has; None when nothing is affordable."""
    for o in offers_:
        if o["price"] > gears:
            continue
        lots = min(o["stock"], gears // o["price"], max(1, int(math.ceil(short / float(o["sat"])))))
        if lots > 0:
            return o, lots
    return None


def plan(ctx, rt):
    """A trip to buy food for the village when it is short and this resident can pay; nothing otherwise."""
    import routine
    import villagefood
    try:
        b = villagefood.budget(ctx)
    except Exception:      # noqa: BLE001 — no census, no states: nothing to judge by
        return
    if b["days"] >= TRADE_DAYS:
        return
    at = ctx.center() or (ctx.pos() or [])[::2]
    try:
        import fishwork
        day = fishwork.game_day(ctx.data)
    except Exception:      # noqa: BLE001
        day = None
    goods = offers(ctx.data, at, day)
    if not goods:
        return
    gears = ctx.count(r"^" + GEAR + "$")
    cheapest = min(o["price"] for o in goods)
    if gears < cheapest:
        # The village's gears in its stores: taken first, as one takes the purse from the chest before the market.
        if ctx.used() < 14:
            d = routine.from_store(ctx, GEAR, max(cheapest, 8))
            if d is not None:
                yield d
        return
    short = max(0.0, WANT_DAYS * b["perDay"] - b["sat"])
    pick = choice(goods, gears, short)
    if pick is None:
        return
    o, lots = pick
    n = lots * o["lot"]
    me = ctx.id

    def failed(r, c, msg, key="vfood-trade-%d" % me):
        import time
        # A trader gone or out of it: the memory is the mod's (barter forgets one not found); a while before again.
        r.st["aside"][key] = time.time() + (600 if re.search(r"no longer|no trader|gone", msg or "") else 1800)
    yield routine.Deed("vfood-trade-%d" % me, "для деревни: купить еды у торговца «%s» (%s ×%d за %d шестерёнок, %d м)" % (
                       o["name"], o["what"], n, lots * o["price"], o["dist"]),
                       ["barter", "trader=" + o["trader"], "buy=%s:%d" % (o["what"], n)], ok=r"bought [1-9]",
                       quiet=True, claim=True, fail=failed)
