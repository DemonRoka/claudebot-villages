"""Copper smithing orders: one bill, physical prerequisites, persistent unfinished work.

Recipe names and outputs are from the installed survival smithing and grid recipes.
Plates collect two real ingots before work is claimed; SmithSkill adds the second.
"""
import json
import re
import time

INGOTS = {"plate": 2}

# finished code, intermediate code, smith recipe, batch yield
PRODUCTS = {
    "plate": ("metalplate-copper", None, "Plate", 1),
    "saw": ("saw-copper", "sawblade-copper", "Saw", 1),
    "chisel": ("chisel-copper", None, "Chisel", 1),
    "nails": ("metalnailsandstrips-copper", None, "4setsofnails", 4),
}


def exact(code):
    return "^" + re.escape(code) + "$"


def station(value):
    return isinstance(value, list) and len(value) == 3 and all(isinstance(v, (int, float)) for v in value)


def _stored(ctx, item, n):
    """Whether the village's stores hold n of it (the census), so asking a neighbour is not needed."""
    try:
        import stocks
        import routine as r
        rx = r.CENSUS_MATCH.get(item, item)
        return sum(int(h.get("n") or 0) for h in stocks.holdings(ctx.data) if h.get("kind") == "store"
                   and h.get("area") == "village-%s" % ctx.vid and stocks.matches(h.get("code") or "", rx)) >= n
    except Exception:       # noqa: BLE001
        return False


def fuel(ctx, need, why):
    import routine as r
    short = need - ctx.count(r"^charcoal$")
    if short > 0:
        return r.from_store(ctx, "charcoal", short) or r.want_once(ctx, "charcoal", short, why)
    return None


def tongs(ctx):
    import routine as r
    if ctx.count(r"^tongs"):
        return None
    d = r.from_store(ctx, "tongs", 1)
    if d:
        return d
    if ctx.count(r"^stick$") < 6:
        return r.gather(ctx, "stick", 8)
    if ctx.count(r"^rope$"):
        return r.Deed("smith-tongs", "сделать клещи для горячего металла", ["craft", "what=tongs", "n=1"])
    if ctx.count(r"^cattailtops$") >= 6:
        return r.Deed("smith-rope", "свить верёвку для клещей", ["craft", "what=rope", "n=1"])
    return r.want_once(ctx, "rope", 1, "на кузнечные клещи")


def finish(rt, ctx, key):
    import routine as r
    rt.set_flag("smith-active", None)
    learned = rt.flag("smith-learned") or []
    if key not in learned:
        rt.set_flag("smith-learned", learned + [key])
        name = r.WARE_RU[key]
        r.village.diary_add(ctx.data, ctx.id, "освоил ковку: " + name)
        rt.ask(None, "В кузне впервые получилось изделие: %s. Распорядок закончит сборку и доставку. "
                    "Это повод поговорить с соседями по-своему." % name, important=True)


def resume(ctx, rt):
    """Finish an already claimed piece even if its order was cancelled or the panel restarted."""
    import routine as r
    active = rt.flag("smith-active") or {}
    key = active.get("ware")
    if key not in PRODUCTS:
        return
    output, part, recipe, _per = PRODUCTS[key]
    result = part or output
    if ctx.count(exact(result)) > active.get("had", 0):
        yield r.Deed("smith-finished-" + key, "завершить запись о ковке: " + r.WARE_RU[key],
                     fn=lambda c: finish(c.rt, c, key), night=True)
        return
    anvil, forge = active.get("anvil"), active.get("forge")
    if not station(anvil) or not station(forge):
        return
    d = fuel(ctx, 4, "на ковку: " + r.WARE_RU[key])
    if d:
        yield d
        return
    if ctx.count(r"^charcoal$") < 4 or not ctx.has("hammer"):
        return
    if not ctx.count(r"^tongs"):
        d = tongs(ctx)
        if d:
            yield d
        return
    # SmithSkill finds the same piece in the bag, on the anvil or in the forge.
    # No second ingot is requested just because the first one is already on the anvil.

    def no_ingot(rr, c, msg):
        # No ingot in the bag, on the anvil or in the forge: the claim is dropped and plan() casts one first (13.10
        # Добрыня: «need ingot-copper» every half hour from 11:00 on — the claim held, plan() never got to the ingot, and
        # the nails the player asked for were never made).
        if re.search(r"need ingot-", msg or ""):
            rr.set_flag("smith-active", None)
    yield r.Deed("smith-" + key, "выковать: " + r.WARE_RU[key],
                 ["smith", "what=ingot-copper", "recipe=" + recipe,
                  "anvil=%d,%d,%d" % tuple(anvil), "forge=%d,%d,%d" % tuple(forge)],
                 ok=r"got .*\b" + re.escape(result),
                 done=lambda rr, c, msg: finish(rr, c, key), fail=no_ingot)


def ingot(ctx, rt, fetch=True):
    """Obtain one copper ingot using a reusable fired ingot mold and the village fire (fetch=False: cast a new one, not
    take one from the store — reserve.py, ingots made ahead)."""
    import routine as r
    d = r.from_store(ctx, "ingot-copper", 1) if fetch else None
    if d:
        yield d
        return
    mold = rt.flag("smith-ingot-mold")
    if not station(mold):
        code, _ = ctx.best(r"^ingotmold-.*-fired$")
        if not code:
            if ctx.count(r"^ingotmold-.*-raw$") or time.time() - rt.flag("smith-mold-formed", 0) < r.FORMED_WAIT:
                return                       # ordinary kiln_work fires and retrieves it
            if ctx.count(r.clay_ok(ctx)) < 6:
                d = r.gather(ctx, "clay", 12)
                if d:
                    yield d
                return
            clay, _ = ctx.best(r.clay_ok(ctx))
            yield r.Deed("smith-form-ingotmold", "слепить форму для кузнечных слитков",
                         ["form", "what=ingotmold", "clay=" + clay.split("-")[1]], ok="ingotmold",
                         done=lambda rr, c, msg: rr.set_flag("smith-mold-formed", time.time()))
            return
        fire = rt.flag("forge-fire")
        if not station(fire):
            return
        offsets = [(3, 0), (0, 3), (-3, 0), (0, -3), (3, 2), (-3, 2), (3, -2), (-3, -2)]
        used = list((rt.flag("molds") or {}).values())
        start = int(rt.flag("smith-mold-cell", 0))
        for i in range(len(offsets)):
            dx, dz = offsets[(start + i) % len(offsets)]
            cell = [fire[0] + dx, fire[1], fire[2] + dz]
            if cell in used:
                continue
            yield r.Deed("smith-place-ingotmold", "поставить слитковую форму у костра",
                         ["build", "what=" + code, "cells=" + json.dumps([cell], separators=(",", ":"))],
                         ok=r"placed 1 of 1",
                         done=lambda rr, c, msg, cell=cell: rr.set_flag("smith-ingot-mold", cell),
                         fail=lambda rr, c, msg, i=start+i: rr.set_flag("smith-mold-cell", i + 1))
            return
        return
    pouring = rt.flag("smith-pour-at", 0)
    if pouring and time.time() - pouring > 90:
        def recovered(rr, c, msg):
            rr.set_flag("smith-pour-at", None)
        def missing(rr, c, msg):
            if re.search(r"no cast in|no filled|empty|nothing|no mold|not a mold|broken", msg or ""):
                rr.set_flag("smith-pour-at", None)
            if re.search(r"no mold|not a mold|broken", msg or ""):
                rr.set_flag("smith-ingot-mold", None)
        yield r.Deed("smith-recover-ingot", "забрать слиток после прерванной плавки",
                     ["casts", "molds=" + json.dumps([mold], separators=(",", ":")), "wait=120"],
                     ok=r"took [1-9]", done=recovered, fail=missing, quiet=True)
        return
    if not ctx.count(r"^crucible-.*-(fired|smelted)$"):
        d = r.from_store(ctx, "crucible", 1)
        if d:
            yield d
            return
        if ctx.count(r"^crucible-.*-raw$") or time.time() - (rt.flag("smith-crucible-formed") or 0) < r.FORMED_WAIT:
            return
        if ctx.count(r.clay_ok(ctx)) < 8:
            d = r.gather(ctx, "clay", 12)
            if d:
                yield d
            return
        clay, _ = ctx.best(r.clay_ok(ctx))
        yield r.Deed("smith-form-crucible", "восстановить тигель для слитков",
                     ["form", "what=crucible", "clay=" + clay.split("-")[1]], ok="crucible",
                     done=lambda rr, c, msg: rr.set_flag("smith-crucible-formed", time.time()))
        return
    if not ctx.count(r"^tongs"):
        d = tongs(ctx)
        if d:
            yield d
        return
    if ctx.count(r"^nugget-nativecopper$") < r.NUGGETS:
        # The charcoal asked for now, while the copper is sought (12.10: the Master asked for it only with 20 nuggets in
        # hand, and the carpenter's pit burns for hours — the anvil stood idle; the player «игнорируют наковальню»).
        short = r.SMELT_FUEL + 4 - ctx.count(r"^charcoal$")
        if short > 0 and not _stored(ctx, "charcoal", short):
            w = r.want_once(ctx, "charcoal", short, "на кузнечный слиток и ковку")
            if w:
                yield w
        yield from r.copper_nuggets(ctx, rt)
        return
    d = fuel(ctx, r.SMELT_FUEL + 4, "на кузнечный слиток и ковку")
    if d:
        yield d
        return
    if ctx.count(r"^charcoal$") < r.SMELT_FUEL + 4:
        return
    fire = rt.flag("forge-fire")
    if not station(fire):
        return
    if not pouring:
        yield r.Deed("smith-prepare-pour", "подготовить плавку кузнечного слитка", night=True,
                     fn=lambda c: c.rt.set_flag("smith-pour-at", time.time()))
        return
    yield r.Deed("smith-cast-ingot", "отлить медный слиток для кузнечного заказа",
                 ["smelt", "metal=copper", "molds=" + json.dumps([mold], separators=(",", ":")),
                  "firepit=%d,%d,%d" % tuple(fire), "take=true"], ok=r"took [1-9]",
                 done=lambda rr, c, msg: rr.set_flag("smith-pour-at", None))


def plan(ctx, rt, key, required):
    import routine as r
    output, part, recipe, _per = PRODUCTS[key]
    if ctx.count(exact(output)) >= required or rt.flag("smith-active"):
        return
    if ctx.used() >= 15:
        d = r.copper_room(ctx, places=2)
        if d:
            yield d
        return
    # A ready blade is hafted even if the anvil is no longer available.
    if part and ctx.count(exact(part)):
        if not ctx.count(r"^stick$"):
            d = r.gather(ctx, "stick", 2)
            if d:
                yield d
            return
        yield r.Deed("smith-haft-" + key, "собрать: " + r.WARE_RU[key],
                     ["craft", "what=" + output, "n=1"], ok=r"crafted 1 " + re.escape(output))
        return
    anvil, forge = ctx.done("anvil"), ctx.done("forge")
    if not station(anvil) or not station(forge) or not ctx.has("hammer"):
        return                         # construction and the copper age remain actionable
    if ctx.count(r"^ingot-copper$") < INGOTS.get(key, 1):
        yield from ingot(ctx, rt)
        return
    active = {"ware": key, "had": ctx.count(exact(part or output)), "anvil": anvil, "forge": forge}
    yield r.Deed("smith-claim-" + key, "взяться за ковку: " + r.WARE_RU[key], night=True,
                 fn=lambda c: c.rt.set_flag("smith-active", active))
