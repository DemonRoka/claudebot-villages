"""A miner moving to another village, with what he mined for it (19.10: «отправь Нарама в помощь новой деревне
Смоляной Бор, и пускай отнесём им медь; пускай выполняет там роль шахтёра; важно убедиться, что Нарам сам туда дойдёт,
используя систему телепортов при построении своего маршрута»).

miner.json "move": {vid, to:[x,y,z], codes:[regex of what to take along], stage, legs, leg, tries, at}
  fetch — the copper he mined out of his old village's stores into the bag (stores by the census, what fits);
  trip  — the way by metro.plan (walks and translocators) from where he stands, a leg a deed; a leg that fails is tried
          again, then the way is planned anew from where he is;
  join  — a resident of the new village (village.join), the miner's role kept;
  store — the copper into the new village's stores with room, the rest into the hands of its crafter;
  done  — the survey begins anew round the new village; the old mine is left (its stair stays a route).
"""
import json
import math
import re
import time

import minework as mw
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

ARRIVED = 40            # metres from the new village's centre: there
LEG_TRIES = 2           # a leg failed this often: the way planned anew from where he stands
REPLANS = 3             # planned anew this often in vain: the move stands, with the reason, for the agent and the admin


def active(p):
    mv = p.get("move") or {}
    return mv if mv.get("stage") and mv.get("stage") != "done" else None


def save(ctx, fn):
    p = mw.profile(ctx.data, ctx.id)
    mv = p.get("move") or {}
    fn(mv)
    p["move"] = mv
    mw.save_profile(ctx.data, ctx.id, p)


def wanted(ctx, mv):
    rx = re.compile("|".join(mv.get("codes") or [r"^(ore-[a-z]+-nativecopper-|crystalizedore-[a-z]+-nativecopper-)"]))
    return rx


def old_stores(ctx, mv):
    """Stores of the village he leaves holding what he takes along: [(pos, code, n)], the fullest first."""
    import stocks
    rx = wanted(ctx, mv)
    out = []
    for a in stocks.census(ctx.data).get("areas", []):
        if a.get("key") != "village-%s" % mv.get("from"):
            continue
        for s in a.get("stores", []):
            for code, n in (s.get("items") or {}).items():
                if rx.search(code) and n > 0 and s.get("pos") and code in (mv.get("mine") or [code]):
                    out.append((s["pos"], code, n))
    out.sort(key=lambda r: -r[2])
    return out


def took_key(where, code):
    return "%s@%s" % (code, ",".join(str(int(v)) for v in where))


def new_stores(ctx, mv):
    """Stores of the new village with room, any kind but a pile (baskets, vessels, chests): nearest first."""
    import stocks
    out = []
    for a in stocks.census(ctx.data).get("areas", []):
        if a.get("key") != "village-%s" % mv["vid"]:
            continue
        for s in a.get("stores", []):
            if s.get("pos") and s.get("free", 0) > 0 and s.get("kind") != "pile":
                out.append(s)
    pos = ctx.pos() or mv["to"]
    out.sort(key=lambda s: math.dist([pos[0], pos[-1]], [s["pos"][0], s["pos"][-1]]))
    return out


def plan(ctx, rt, p):
    from routine import Deed
    mv = active(p)
    if not mv:
        return
    stage = mv["stage"]
    pos = ctx.pos()
    if stage == "fetch":
        rows = old_stores(ctx, mv)
        centre = ctx.center()
        if rows and pos and ctx.used() < 14 and math.dist([pos[0], pos[-1]], [centre[0], centre[-1]]) > 40:
            # To the village first, by legs (19.10: from the mine 560 m off the take order found «no path» to the chest).
            yield Deed("miner-move-to-store", "дойти до склада деревни за медью", ["travel", "%d,%d" % (centre[0], centre[-1])],
                       done=lambda r, c, msg: None, fail=lambda r, c, msg: None, night=True)
            return
        for where, code, n in rows:
            if ctx.used() >= 14:
                break
            # Taken (or found gone) once: not again — the census shows it in the chest a while after (19.10 e345: each
            # code taken, then asked of the same chest again, «no matching items» ×3).
            key = took_key(where, code)
            if key in (mv.get("took") or []):
                continue
            mark = lambda r, c, msg, k=key: save(ctx, lambda m: m.update(took=(m.get("took") or []) + [k]))
            yield Deed("miner-move-fetch-" + code, "взять со склада %s для Смоляного Бора" % code,
                       ["take", "what==" + code, "n=%d" % n, "pos=" + json.dumps(where)], ok=r"took [1-9]",
                       done=mark, fail=mark, night=True)
            return
        save(ctx, lambda m: m.update(stage="trip", legs=None, leg=0, tries=0, replans=0,
                                     carried={c: n for c, n in ctx.bag() if wanted(ctx, mv).search(c)}))
        return
    if stage == "trip":
        if pos and math.dist([pos[0], pos[-1]], [mv["to"][0], mv["to"][-1]]) <= ARRIVED:
            save(ctx, lambda m: m.update(stage="join"))
            return
        legs = mv.get("legs")
        if not legs:
            import metro
            try:
                legs = metro.plan(ctx.data, pos, mv["to"])
            except ValueError as e:
                mw.failure(rt, ctx, "переезд в Смоляной Бор: %s" % e)
                return
            text = metro.describe(ctx.data, legs)
            save(ctx, lambda m: m.update(legs=legs, leg=0, tries=0, way=text))
            import minevillage
            minevillage.news(ctx, ["move", mv["vid"], text], "Иду в Смоляной Бор: %s. Несу медь." % text)
            return
        i = mv.get("leg", 0)
        if i >= len(legs):
            save(ctx, lambda m: m.update(legs=None))           # walked them all and not there: plan again from here
            return
        leg = legs[i]
        if "portal" in leg:
            x, y, z = leg["portal"]
            yield Deed("miner-move-leg-%d" % i, "телепорт %d %d %d по пути в Смоляной Бор" % (x, y, z),
                       ["portal", "x=%.2f" % (x + .5), "y=%d" % y, "z=%.2f" % (z + .5), "timeout=40"],
                       ok=r"^through the translocator", done=leg_done, fail=leg_failed, night=True)
        else:
            x, y, z = leg["walk"]
            yield Deed("miner-move-leg-%d" % i, "дойти до Смоляного Бора", ["goto", "x=%.2f" % x, "y=%d" % y, "z=%.2f" % z, "near=3"],
                       done=leg_done, fail=leg_failed, night=True)
        return
    if stage == "join":
        import village
        err = village.join(ctx.data, ctx.id, ctx.name(ctx.id), mv["vid"], by="переезд шахтёра")
        if err:
            mw.failure(rt, ctx, "не вступил в Смоляной Бор: %s" % err)
            return
        save(ctx, lambda m: m.update(stage="store", joined=time.time()))
        return
    if stage == "store":
        rx = wanted(ctx, mv)
        carried = [(c, n) for c, n in ctx.bag() if rx.search(c)]
        if not carried:
            finish(ctx, rt)
            return
        code, n = carried[0]
        rooms = [s for s in new_stores(ctx, mv) if not mw.missed(ctx, s["pos"])]
        if rooms:
            where = rooms[0]["pos"]
            yield Deed("miner-move-store-" + code, "сдать в Смоляном Бору %s ×%d" % (code, n),
                       ["store", "what==" + code, "n=%d" % n, "pos=" + json.dumps(where)],
                       ok=r"^put [1-9]\d* items into the container", done=delivered(code), fail=mw.store_failure(where), night=True)
            return
        members = ctx.members if isinstance(getattr(ctx, "members", None), dict) else {}
        crafter = next((ctx.name(k) for k, m in members.items() if isinstance(m, dict) and str(k).isdigit()
                        and str(k) != str(ctx.id) and worklines.ctx_line(ctx, int(k)) == "M"), None)
        if crafter and not mv.get("gaveFailed"):
            yield Deed("miner-move-give-" + code, "отдать %s %s ×%d" % (crafter, code, n),
                       ["give", "player=" + crafter, "what==" + code, "n=%d" % n],
                       ok=r"^gave ", done=delivered(code), fail=lambda r, c, msg: save(c, lambda m: m.update(gaveFailed=time.time())),
                       night=True)
            return
        # Nowhere to put it: kept, a crate asked for; the miner's work goes on with it in the bag.
        from routine import want_once
        d = want_once(ctx, "crate", 1, "Нараму: ящик под медь, которую он принёс в Смоляной Бор")
        finish(ctx, rt)
        if d:
            yield d
        return


def leg_done(rt, ctx, msg):
    def fn(m):
        m["leg"] = m.get("leg", 0) + 1
        m["tries"] = 0
    save(ctx, fn)


def leg_failed(rt, ctx, msg):
    def fn(m):
        m["tries"] = m.get("tries", 0) + 1
        m["last"] = str(msg)[:200]
        if m["tries"] >= LEG_TRIES:
            m["legs"] = None                # plan the way again from where he stands
            m["replans"] = m.get("replans", 0) + 1
            m["tries"] = 0
    save(ctx, fn)
    p = mw.profile(ctx.data, ctx.id)
    if (p.get("move") or {}).get("replans", 0) >= REPLANS:
        mw.failure(rt, ctx, "переезд в Смоляной Бор встал: %s" % str(msg)[:200])


def delivered(code):
    def done(rt, ctx, msg):
        found = re.search(r"(?:^put|^gave \S+) (\d+)", msg or "")
        n = int(found[1]) if found else 0
        save(ctx, lambda m: m.setdefault("delivered", {}).update({code: m.get("delivered", {}).get(code, 0) + n}))
    return done


def finish(ctx, rt):
    """There, the copper handed over: the survey of the land round the new village from its first ring; the old mine left."""
    import minevillage
    p = mw.profile(ctx.data, ctx.id)
    mv = p.get("move") or {}
    mv["stage"] = "done"
    mv["ended"] = time.time()
    for m in p.get("mines", []):
        if m["id"] == p.get("active"):
            m["status"] = "moved"
    p["active"] = None
    if (p.get("commission") or {}).get("status") in ("active", "mine"):
        p["commission"]["status"] = "moved"
    p["move"] = mv
    mw.save_profile(ctx.data, ctx.id, p)
    b = mw.ledger(ctx)
    old = b.get("survey") or {}
    b["survey"] = {"index": 0, "local": 0, "samples": [], "tried": [], "visits": [], "before": {"index": old.get("index"), "at": time.time()}}
    mw.publish(ctx, b)
    got = ", ".join("%s ×%d" % kv for kv in (mv.get("delivered") or {}).items()) or "медь осталась при мне"
    minevillage.news(ctx, ["moved", mv.get("vid")], "Я Нарам, шахтёр, теперь живу в Смоляном Бору. Принёс медь: %s. "
                     "Начинаю разведку щупом вокруг деревни." % got)
    rt.set_flag("mine-return", False)


def start(data, bot, vid, to, from_vid, codes=None, mine=None):
    """The admin's (or the agent's) decision: move there, taking what he mined."""
    p = mw.profile(data, bot)
    p["move"] = {"vid": vid, "to": list(to), "from": from_vid, "codes": codes, "mine": mine, "stage": "fetch", "at": time.time()}
    p["enabled"] = True
    p["resumeAt"] = time.time()
    mw.save_profile(data, bot, p)
    return p["move"]
