"""Part of routine.py (stage Д3, 28.11): building a hut, thatch, makings, cellar piles, craft gates, animals, baskets, stores, crates, stock.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def hut(ctx, rt, target, wood, spec=None):
    """A resident's hut (target: its id), or the village's storehouse (target "storehouse": an empty log house under
    thatch; chests and crates go in once it stands), or a project of the board (target "p<id>", spec: project_spec):
    drafted, its materials got together, built."""
    h = rt.st.get("hut") or {}
    store = target == "storehouse"
    kind = spec["kind"] if spec else "storehouse" if store else "hut"
    opts = spec["opts"] if spec else draft_opts(ctx, target, kind)
    push = rt.flag("hut-push-%s" % target, 0)
    near = spec["near"] if spec else store_spot(ctx, push) if store else hut_spot(ctx, target, push)
    seed = spec["seed"] if spec else draft_seed(ctx, target)
    title = spec["of"] if spec else "склада" if store else "хижины для %s" % ctx.name(target)
    what = spec["what"] if spec else "склад" if store else "хижину для %s" % ctx.name(target)
    import stylework
    style = (getattr(ctx, "view", None) or {}).get("style") or {}
    roof = (spec or {}).get("roof") or stylework.style_value(style, "roof") or "thatch"
    wallmat = (spec or {}).get("walls") or stylework.style_value(style, "walls") or "logs:" + wood
    arch = (spec or {}).get("plan")
    taken = (h.get("for") == target and h.get("plan") == arch) or \
        ((rt.st.get("huts") or {}).get(str(target)) or {}).get("plan") == arch
    if arch and not taken:
        # The architect drew it (its plan is in this builder's plans): taken as it is — no drawing of its own, no new place.
        # Taken up by another builder than the one it was drawn for: the plan is copied into this one's plans first.
        # (The copy is the deed's own: a dry look — the dispatcher's, the idle menu's — changes nothing.)
        mine = os.path.join(plans_dir(ctx), arch + ".json")
        theirs = os.path.join(plans_of(ctx, spec.get("planBot")), arch + ".json")
        if os.path.exists(mine) or (spec.get("planBot") is not None and os.path.exists(theirs)):
            def take(c, target=target, kind=kind, arch=arch, mine=mine, theirs=theirs):
                if not os.path.exists(mine):
                    import shutil
                    os.makedirs(os.path.dirname(mine), exist_ok=True)
                    shutil.copyfile(theirs, mine)
                adopt_design(c, target, kind, arch)
            yield Deed("arch-take-%s" % target, "строить по чертежу архитектора: %s" % arch, night=True, fn=take)
            return
    import archwork
    handled, architectural_step = archwork.next_step(ctx, rt, target, kind, spec)
    if handled:
        if architectural_step is not None:
            yield architectural_step
        return
    if h.get("for") != target or (not h.get("plan") and (time.time() - h.get("checked", 0) > 1800 or not h.get("need")
                                                         or h.get("opts") != opts)):
        # The builder designs it (the player, 10.10: «креативность и самостоятельность превыше всего»; the storehouse came
        # out like the huts): its agent draws it, the routine builds the last plan it drew; no answer in DESIGN_WAIT —
        # drawn the old way, so the village does not stand still (agents off, a limit).
        name = designed_plan(ctx, rt, target, kind)
        why = check_design(ctx, rt, target, name) if name else None
        if name and why:
            yield Deed("design-reject-%s" % target, "чертёж строителя не годится: %s" % why, night=True,
                       fn=lambda c, target=target, name=name, why=why: reject_design(c, target, name, why))
            return
        if name:
            yield Deed("design-take-%s" % target, "строить по чертежу строителя: %s" % name, night=True,
                       fn=lambda c, target=target, kind=kind, name=name: adopt_design(c, target, kind, name))
            return
        d = rt.st.get("design") or {}
        if (spec or {}).get("nodesign"):
            pass                            # nothing to invent (logs round the fire): drawn at once
        elif d.get("for") != target:
            yield Deed("design-ask-%s" % target, "попросить строителя придумать: %s" % title, night=True,
                       fn=lambda c, target=target, kind=kind, near=near, what=(spec or {}).get("ask") or what: ask_design(c, target, kind, near, what))
            return
        elif time.time() - (d.get("asked") or 0) < DESIGN_WAIT and not answered(rt, d):
            return                          # the builder is drawing it

        def drafted(r, c, msg, target=target, near=near, seed=seed, push=push, gap=spec.get("min", 14) if spec else 8 if store else 14):
            m = re.search(r"у (-?\d+),(-?\d+),(-?\d+); нужно: (.*?); не хватает", msg or "")
            if not m:
                raise RuntimeError("чертёж не прочитан: " + (msg or "")[:200])
            # Not on the centre (its fire and store) nor on a neighbour's home: further out next time.
            mid = [int(m.group(1)) + 2, int(m.group(3)) + 3]
            homes = [c.home(x) for x in c.residents() if x != target and c.home(x)] if gap else []
            if not c.center():
                gap = min(gap, 4)       # with no village: no square to keep clear, only its own fire (hut_spot's 8)
            hc = c.hut_center(target if str(target).isdigit() else None) or mid
            if math.dist(mid, hc) < gap or any(math.dist(mid, [hh[0], hh[-1]]) < 9 for hh in homes):
                r.set_flag("hut-push-%s" % target, push + 6)
                raise RuntimeError("место у %s слишком близко к центру или к соседу: дальше" % mid)
            nm = re.search(r"чертёж (\S+) у", msg or "")
            why = check_design(c, r, target, nm.group(1)) if nm else None
            if why:                         # (a door's way out, a store, another building in the way)
                r.set_flag("hut-push-%s" % target, push + 6)
                raise RuntimeError("место у %s не годится: %s" % (mid, why))
            need = {}
            for part in m.group(4).split(", "):
                mm = re.match(r"(\S+) ×(\d+)", part)
                if mm:
                    need[mm.group(1)] = int(mm.group(2))
            at = [int(m.group(i)) for i in (1, 2, 3)]
            r.st["hut"] = {"for": target, "near": near, "seed": seed, "at": at, "need": need, "checked": time.time(), "opts": opts}
            r.set_flag("hut-at-%s" % target, at)
        # A spot drafted before stays its spot (10.10 a hut begun for Добрыня had its draft replaced by Тихон's, and the
        # next draft would have looked for a new place, leaving the 18 placed blocks behind).
        spot = (spec or {}).get("at") or rt.flag("hut-at-%s" % target)
        where = "at=%d,%d,%d" % tuple(spot) if isinstance(spot, list) and len(spot) == 3 else "near=%d,%d" % tuple(near)
        if spec and spec["kind"] in ("pen", "yard"):
            # A fence follows the ground (11.10 Ждана's garden had soil but no level 9x9: «места под 9x9 нет»): the place
            # is scanned and every piece set on its own column's ground.
            yield pen_draft_deed(ctx, rt, target, spec, near, push)
            return
        yield Deed("proj-draft" if spec else "store-draft" if store else "hut-draft", "чертёж " + title,
                   ["construct", kind, where, "seed=%d" % seed, "walls=" + wallmat, "roof=" + roof] + opts
                   + face_centre(ctx) + ["dry=true"],
                   done=drafted,
                   # No level place there (11.10 the smithy's spot was a hillside): the next try looks elsewhere.
                   fail=lambda r, c, msg, target=target, push=push: r.set_flag("hut-push-%s" % target, push + 6)
                   if "места под" in (msg or "") or "no level" in (msg or "") else None)
        return
    if h.get("plan"):
        d = site_level(ctx, rt, h["plan"], title)      # (the site levelled first, when the drawing asks for it)
        if d is not None:
            if d is not False:
                yield d
            return
    if kind in ("pen", "yard") and h.get("plan") and project_id(target) is not None and \
            not (project_of(ctx, target) or {}).get("worksPlan"):
        # (an architect's works plan is no fence draft: no gate key, its box the whole garden — 23.11.2026 review)
        fence_plan = ctl.read_json(os.path.join(plans_dir(ctx), h["plan"] + ".json")) or {}
        issue = pen_plan_issue(fence_plan)
        if issue:
            yield Deed("pen-redraft-" + target, "перечертить замкнутую изгородь: %s" % issue, night=True,
                       fn=lambda c, pid=project_id(target), issue=issue: village.project_set(
                           c.data, pid, c.name(c.id), redo=True, note=issue))
            return
        if fence_plan.get("fill") and not h.get("filled"):
            d = pen_fill_deed(ctx, fence_plan, title)       # the little pits under it filled first (e69)
            if d:
                yield d
            return
    have = {}
    for c, n in ctx.bag():
        have[norm(c)] = have.get(norm(c), 0) + n
    missing = {k: v - have.get(k, 0) for k, v in h["need"].items() if have.get(k, 0) < v}
    # A full bag first gets a place free (10.10 Тихон's 16 places were full: each ridge end he made fell at his feet,
    # the bag still lacked it, and all his ridges went into ridge ends on the ground). What the hut does not take goes to
    # the store; hay stays while there is roofing to make.
    bag = ctx.body().get("bag") or []
    if missing and ctx.used() >= 16:
        kept = makings_kept(ctx, missing)
        for i in sorted(bag, key=lambda i: i.get("n", 1)):
            code = i.get("code") or ""
            if (norm(code) in h["need"] or kept(code) or TOOLS.match(code) or FOOD.search(code) or WEARABLE.match(code)
                    or VALUABLE.search(code) or code.startswith("hay-") or code.startswith("treeseed-")):
                continue
            if ctx.rt is not None and ctx.rt.flag("nostore-" + code, 0) > time.time():
                continue
            yield Deed("room-" + code, "место в сумке: %s ×%d на склад" % (code, i.get("n", 1)), ["putaway", code, "n=%d" % i.get("n", 1)],
                       night=True, ok=r"put [1-9]", fail=lambda r, c, msg, code=code: store_full(r, c, msg, code))
            return
    # Pieces still missing that lie on the ground near (dropped when the bag was full): picked up first, while there
    # is room (not what was put down as too much: firewood beyond the two the hut takes).
    pos = ctx.pos()
    near = [i for i in ctx.state().get("items") or [] if norm(i.get("code")) in missing and pos
            and math.dist([i["pos"][0], i["pos"][-1]], [pos[0], pos[-1]]) < 10]
    if near and ctx.used() < 16:
        code = near[0]["code"]
        yield Deed("pickup-" + norm(code), "подобрать с земли: %s" % code, ["pickup", "what==" + code, "r=10"], night=True)
        return
    # A drawn plan (the architect's, the builder's own): built at once with whatever of its pieces the bag holds, as a
    # player lays the first course with the planks he has and goes for more (25.11 «Проба» Лука, «Большой склад» of
    # planks, cobble and debarked logs: 113 logs, 38 cobble and 49 roofing in the bag, and «сделать planks-maple ×131»
    # for the whole plan first — the partial build below took log walls alone, and a 16-place bag never holds 488
    # planks). The mod sets the plan from the ground up, each cell only on or against what stands and a thing run out of
    # holding back its own cells alone (Placing.cs PlaceSkill); the building is then begun (hut_unfinished), and what it
    # ran out of finish_huts brings a batch at a time, building on after each (a build that set nothing is not run again
    # on the same bag: build_idle).
    if missing and h.get("plan") and plan_pieces_carried(have, h["need"]):
        at = h["at"]
        d = Deed(("proj-build" if spec else "store-build" if store else "hut-build") + "-part",
                 "строить %s с тем, что есть" % what, ["build", "plan=" + h["plan"], "n=4"],
                 ok=HUT_DONE, done=lambda r, c, msg, target=target, at=at: hut_built(r, c, target, at, msg),
                 fail=lambda r, c, msg, target=target, at=at: hut_unfinished(r, c, target, at, msg))
        d.progress = r"\bplaced [1-9]"      # (blocks set, the building not done: progress of «стройка», no failure of it)
        yield d
        return
    # The walls' logs in the bag: built at once with what there is (the player, 10.10: «начни стройку, не имея полный пак
    # ресурсов, чтобы освобождать сумку, а потом заполнять её снова»); where something runs out the build stops, the
    # hut is remembered unfinished, and finish_huts brings what it lacked and builds on.
    # The firewood piles by the wall are among the first cells: without them the build stops at once (10.10 19:32 «placed
    # 18 of 81; ran out of firewood»), so they are split before it starts.
    walls = {k: v for k, v in h["need"].items() if k.startswith("log-placed-") or k == "firewood"}
    if missing and walls and all(have.get(k, 0) >= v for k, v in walls.items()):
        at = h["at"]
        argv = (["build", "plan=" + h["plan"], "n=4"] if h.get("plan") else
                ["construct", kind, "at=%d,%d,%d" % tuple(at), "seed=%d" % h["seed"], "walls=" + wallmat, "roof=" + roof] + opts
                + face_centre(ctx) + ["partial=true"])
        yield Deed(("proj-build" if spec else "store-build" if store else "hut-build") + "-part", "строить %s с тем, что есть" % what,
                   argv,
                   ok=HUT_DONE, done=lambda r, c, msg, target=target, at=at: hut_built(r, c, target, at, msg),
                   fail=lambda r, c, msg, target=target, at=at: hut_unfinished(r, c, target, at, msg))
        return
    if missing and ctx.used() >= 16:
        # Nothing to free a place with: only what lands on a stack the bag has (roofing from hay onto its roofing);
        # the rest would fall to the ground.
        stacks = {norm(i.get("code") or "") for i in bag}
        missing = {k: v for k, v in missing.items() if k in stacks}
        if not missing:
            return
    if not missing:
        at = h["at"]
        argv = (["build", "plan=" + h["plan"], "n=4"] if h.get("plan") else
                ["construct", kind, "at=%d,%d,%d" % tuple(at), "seed=%d" % h["seed"], "walls=" + wallmat, "roof=" + roof] + opts
                + face_centre(ctx))
        yield Deed("proj-build" if spec else "store-build" if store else "hut-build", "строить " + what,
                   argv,
                   ok=HUT_DONE, done=lambda r, c, msg, target=target, at=at: hut_built(r, c, target, at, msg),
                   fail=lambda r, c, msg, target=target, at=at: hut_unfinished(r, c, target, at, msg))
        return
    obsolete = next(obsolete_build_wants(ctx, missing), None)
    if obsolete:
        yield obsolete
        return
    # Hay bales for the roofing and the bed: asked of the steward first (2 bales make 4 roofing pieces, a bed takes 3).
    bales = int(math.ceil(sum(v for k, v in missing.items() if "thatch" in k) / 2.0)) + (3 if "bed-hay-head" in missing else 0)
    if bales and ctx.count(r"^hay-normal") < bales:
        w = want_once(ctx, "hay-normal", bales - ctx.count(r"^hay-normal"), "на кровлю и лежанку", site=build_site(what, h))
        if w:
            yield w
    # What is missing: raw materials gathered, the rest crafted; a craft that lacks something asks for it.
    order = sorted(missing, key=lambda k: (not k.startswith("log-placed-"), k != "firewood", k != "door-crude", k))
    if h.get("plan"):
        # A drawn plan with none of its pieces in the bag: the first batch of what its lowest cells take (the foundation
        # before the walls, the walls before the roof), built with as soon as it is carried (above) — not the whole plan's
        # worth of everything first (25.11 Лука).
        low = plan_low(ctl.read_json(os.path.join(plans_dir(ctx), h["plan"] + ".json")) or {})
        order = sorted(missing, key=lambda k: (low.get(k, (1 << 30, 0)), k))
    for item in order:
        n = build_batch(item, missing[item]) if h.get("plan") else missing[item]
        g = gather(ctx, item, n)
        if g:
            if item.startswith("log-placed-"):
                # (the want is for all the walls still take: the neighbours bring while the batch is built with)
                n_all = missing[item]
                w = want_once(ctx, item, max(8, n_all - ctx.count(r"^" + re.escape(item))), "на хижину", site=build_site(what, h))
                if w and n_all > 12:
                    yield w
            yield g
            continue
        # Its makings first (11.10 a wattle gate «missing stick x3» failed twice and was set aside): what one piece takes
        # of each raw thing (MAKINGS), gathered for all of them.
        # The tool its craft takes first (a knife for wattle), then the makings.
        short = knife_first(ctx, item) or makings_short(ctx, item, n)
        if short:
            yield short
            return
        n = makings_round(item, n) if makings_of(item, 1) else n      # (the craft is of the round its makings were got for)
        if item.startswith("log-placed-"):
            yield await_build_supply(ctx, item, n, "на постройку")      # felled, never crafted (e324)
            return
        short = thatch_short(ctx, item, n) or thatch_hay(ctx, item, n)
        if short:
            yield short
            return
        # No recipe of it can go with what is carried (a tool, nails): that brought or asked for, not a craft «not enough»
        # every half hour (e270); a part blocked so lets the other parts go on.
        blocked = craft_blocked(ctx, item, n)
        if blocked is not None:
            if blocked is not False:
                yield blocked
                if not blocked.key.startswith("want-"):
                    return                      # (fetched from a store first, as the makings are)
            continue
        yield Deed("craft-" + item, "сделать %s ×%d" % (item, n), ["craft", "what=" + item, "n=%d" % n], night=True,
                   done=None)


# Thatch a roofing piece takes (survival/recipes/grid/roofing.json: 2 thatch a cell of the pattern), or 2 hay bales for 4.
THATCH_ROOF = (("slantedroofingridge-thatch", 6), ("slantedroofingtip-thatch", 8), ("slantedroofing-thatch", 4))


def thatch_short(ctx, item, n):
    """Thatch roofing with the bag short of one piece's thatch and no two bales: the thatch of all n pieces from the
    village's store at once, before the craft — not a craft refused and 4 fetched for each piece (20.10 13:18–13:24 e419:
    Твердислав's roof of 58, «not enough for slantedroofing-thatch-east-free: it takes thatch x4» before every piece, a
    walk to the crate for 4, one piece made). None: enough for a piece, or no thatch in the stores (the craft's refusal
    asks for bales then, Routine._failed)."""
    per = next((k for prefix, k in THATCH_ROOF if norm(item).startswith(prefix)), None)
    if per is None or ctx.count(r"^hay-normal") >= 2:
        return None
    have = ctx.count(r"^thatch$")
    if have >= per:
        return None
    return store_exact(ctx, "thatch", per * n - have)


HAY_GRASS = 8               # dry grass a hay bale takes (survival/recipes/grid/haybale.json: 4 cells of 2)
HAY_ROUND = 8               # bales got together at a time for a thatch roof


def thatch_hay(ctx, item, n):
    """Thatch roofing short of its bales (a cell of the pattern a bale, 4 pieces a batch: 2 bales the plain one, 3 a
    ridge, 4 a tip): bales from the store, tied of the bag's dry grass, the grass from the store or mown — the builder's
    own, not a want waited out (31.10 Железный Брод №26: Будимир's «Изба» stopped at 38 of 118, «it takes hay-normal-ud
    x2», a want of 29 bales nobody of the souls tied, and the building left). None: not thatch roofing, bales enough for
    a batch, or no knife nor scythe to mow with."""
    per = next((k for prefix, k in THATCH_ROOF if norm(item).startswith(prefix)), None)
    if per is None:
        return None
    batch = per // 2
    have = ctx.count(r"^hay-normal")
    if have >= batch:
        return None
    k = min(HAY_ROUND, batch * int(math.ceil(max(1, n) / 4.0))) - have
    d = store_exact(ctx, "hay-normal-ud", k)
    if d:
        return d
    dg = ctx.count(r"^drygrass$")
    if dg >= HAY_GRASS:
        return Deed("bales-roof", "связать снопы на кровлю ×%d" % min(k, dg // HAY_GRASS),
                    ["craft", "what=hay-normal", "n=%d" % min(k, dg // HAY_GRASS)], night=True)
    return gather(ctx, "drygrass", HAY_GRASS * k - dg)


# The thatch roof whole (01.11 Железный Брод №27): Будимир's «Изба» took 34 plain pieces, 8 halves, 7 ridges and 2 ridge
# ends; the build ran out, one batch of 8 was made (finish_huts: `enough` 8), the build ran out again — and between the
# two the bales went to a neighbour. The mod sets a piece any way round (Placing KindOf → SameButTurned), so what is
# short is counted by the thing without its turning, the whole roof that is left, and all of it is made before the build.
# survival/recipes/grid/roofing.json: bales make the bases (4 a craft), the bases make the rest.
THATCH_BALES = {"": 2, "ridge": 3, "tip": 4, "cornerinner": 3, "cornerouter": 3}     # bales a craft of 4
THATCH_FROM = {"halfleft": ("", 2), "halfright": ("", 2), "bottom": ("", 1), "top": ("", 1),
               "ridgeend": ("ridge", 1), "ridgehalfleft": ("ridge", 2), "ridgehalfright": ("ridge", 2)}   # base, made of one
THATCH_ROUND = 16           # bales got together at a time for the whole roof (a stack of hay, 128 dry grass)


def thatch_shape(item):
    """The shape of a thatch roofing piece («», «ridge», «halfleft»…) of a code with or without its turning, or None."""
    m = re.fullmatch(r"slantedroofing(\w*)-thatch", norm(item or ""))
    return m.group(1) if m and (m.group(1) in THATCH_BALES or m.group(1) in THATCH_FROM) else None


def thatch_makings(item, n=1):
    """{raw: n} n thatch pieces take: bales for a base (whole crafts of 4), one base for a piece made of it."""
    shape = thatch_shape(item)
    if shape is None or n <= 0:
        return {}
    if shape in THATCH_BALES:
        return {"hay-normal": THATCH_BALES[shape] * int(math.ceil(n / 4.0))}
    base, out = THATCH_FROM[shape]
    return {"slantedroofing%s-thatch" % base: int(math.ceil(n / float(out)))}


def thatch_bill(left, carried):
    """What the roof still takes, given what is carried: {"bases": [(code, n)], "conv": [(code, n)], "bales": n}.
    left {thing without turning: cells}; carried {thing without turning: n}."""
    base_need, conv = {}, []
    for code, n in sorted(left.items()):
        shape = thatch_shape(code)
        if shape is None:
            continue
        if shape in THATCH_FROM:
            k = max(0, n - carried.get(code, 0))
            if k:
                conv.append((code, k))
                for raw, m in thatch_makings(code, k).items():
                    base_need[raw] = base_need.get(raw, 0) + m
        else:
            base_need[code] = base_need.get(code, 0) + n
    bases, bales = [], 0
    for code, n in sorted(base_need.items(), key=lambda kv: (thatch_shape(kv[0]) != "", kv[0])):
        k = max(0, n - carried.get(code, 0))
        if k:
            bases.append((code, k))
            bales += thatch_makings(code, k)["hay-normal"]
    return {"bases": bases, "conv": conv, "bales": bales}


def plan_left(ctx, rec, plan):
    """({thing without turning: cells not set}, [[x, y, z, what grows there]]) of a begun building, by the census of the
    building (claudebots/buildings/<id>.json, the mod's own look at it); a cell set any way round is set. No census: the
    plan's whole, at most the cells the last build said were left (rec «left»), and no plants known."""
    import construction_resume
    from ctl import unsnowed
    snap = construction_resume.snapshot(ctx, rec)
    left, plants = {}, []
    try:
        box, palette, cells = snap["box"], snap["palette"], snap["cells"]
        w, h, d = [box[i + 3] - box[i] + 1 for i in range(3)]
        for x, y, z, want in plan.get("cells") or []:
            if not all(box[i] <= (x, y, z)[i] <= box[i + 3] for i in range(3)):
                continue
            there = palette[cells[((y - box[1]) * d + z - box[2]) * w + x - box[0]]].removeprefix("game:")
            if norm(unsnowed(there)) == norm(unsnowed(want.removeprefix("game:"))):
                continue
            if there != "air" and DOORWAY_SOFT.match(there) and not there.startswith(("tallgrass", "snowlayer")):
                plants.append([x, y, z, there])
            left[norm(want)] = left.get(norm(want), 0) + 1
        return left, plants
    except (TypeError, KeyError, IndexError, ValueError):
        pass
    cap = rec.get("left")
    for code, n in plan_need(plan).items():
        left[code] = min(n, int(cap)) if isinstance(cap, int) else n
    return left, []


def thatch_roof(ctx, rt, t, rec, plan):
    """(deed, ready): the deed getting the whole thatch roof left of a begun building ready before it is built on — bales
    for all its bases, the bases, then the pieces made of them; ready — all of it is carried (the build goes). (None,
    False): not short of thatch roofing, or no bales to be had now (the old way says what is short)."""
    if thatch_shape(rec.get("lack") or "") is None:
        return None, False
    left, _plants = plan_left(ctx, rec, plan)
    carried = {}
    for code, n in ctx.bag():
        carried[norm(code)] = carried.get(norm(code), 0) + n
    bill = thatch_bill(left, carried)
    title = "кровля «%s»" % (project_title(ctx, t) or rec.get("plan"))
    if bill["bases"]:
        code, k = bill["bases"][0]
        per = THATCH_BALES[thatch_shape(code)]
        hay = ctx.count(r"^hay-normal")
        want = min(bill["bales"], THATCH_ROUND)
        if hay < want:
            d = roof_bales(ctx, rt, want - hay, title)
            if d is not None:
                return d, False
        if hay >= per:
            n = min(k, (hay // per) * 4)
            return Deed("craft-" + code, "%s: сделать %s ×%d (на всю кровлю ещё %d, снопов %d)" % (title, code, n, k, bill["bales"]),
                        part_argv(ctx, code, n), night=True, ok=r"crafted [1-9]"), False
        # No bale to be had now (no knife to mow, the store empty — 01.11 Железный Брод: Будимир's given away before №30):
        # asked of the village and waited for, not a craft that fails and ends the building («не хватает hay-normal-ud x1»)
        return await_build_supply(ctx, "hay-normal", max(1, want - hay), "%s: снопы" % title), False
    if bill["conv"]:
        code, k = bill["conv"][0]
        return Deed("craft-" + code, "%s: сделать %s ×%d" % (title, code, k), part_argv(ctx, code, k), night=True,
                    ok=r"crafted [1-9]"), False
    return None, True


def roof_bales(ctx, rt, k, title):
    """Bales for the roof: from the store, tied of the bag's dry grass, the grass from the store or mown; None when no
    way goes now (set aside)."""
    now = time.time()
    aside = (rt.st.get("aside") or {}) if rt is not None else {}
    d = store_exact(ctx, "hay-normal-ud", k)
    if d is not None and aside.get(d.key, 0) <= now:
        return d
    dg = ctx.count(r"^drygrass$")
    if dg >= HAY_GRASS:
        d = Deed("bales-roof", "%s: связать снопы ×%d" % (title, min(k, dg // HAY_GRASS)),
                 ["craft", "what=hay-normal", "n=%d" % min(k, dg // HAY_GRASS)], night=True)
        if aside.get(d.key, 0) <= now:
            return d
    d = gather(ctx, "drygrass", HAY_GRASS * k - dg)
    return d if d is not None and aside.get(d.key, 0) <= now else None


def plants_in_plan(ctx, rt, t, rec, plan):
    """What grew into the cells of a begun building (leaves of a tree, grass, a sapling — «not mine to fill» to the
    build): cut away as a player does, one try an hour; None: nothing grew there, or tried lately."""
    _left, plants = plan_left(ctx, rec, plan)
    if not plants:
        return None
    key = "hut-plants-" + t
    if rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time():
        return None
    kinds = sorted({re.sub(r"-.*", "", p[3]) for p in plants})
    names = ", ".join(sorted({p[3] for p in plants}))[:120]
    cells = [p[:3] for p in plants][:12]

    def later(r, c, msg, key=key):
        r.st.setdefault("aside", {})[key] = time.time() + 3600
        if not re.search(r"dug [1-9]", msg or ""):
            # Not cut (out of reach, a pillar short of blocks): the rest is built meanwhile, the cell tried again in an
            # hour, and said (01.11 Железный Брод: Будимир's leaf at 121 ended the elder's «стройка» with the craft)
            r.note("клетка постройки %s занята (%s) и не срезана: %s — строю остальное, снова через час" % (
                " ".join("%d %d %d" % tuple(c) for c in cells[:2]), names, reason_of(msg or "", 160)))
    d = Deed(key, "достроить: срезать %s в клетках постройки (%s)" % (names, " ".join("%d %d %d" % tuple(c) for c in cells[:3])),
             ["dig", "cells=" + json.dumps(cells, separators=(",", ":")), "only=" + "|".join(kinds), "pickup=false",
              "climb=true"], ok=r"dug [1-9]", done=later, fail=later)
    d.own_fail = True                       # (its failure is no failure of the building: occupation.settled)
    return d


def obsolete_build_wants(ctx, missing):
    """Drop old material requests; a delegated excavation belongs to its own project, never to this draft.

    Canceling dig:<plan> here made takedown repeatedly scan, ask the Master, and lose its request on the next
    garden-planning tick. Completion/cancellation of that work is handled by its owning project.
    """
    for w in ctx.view["wants"]:
        item = w["item"]
        if w["for"] != ctx.id or item.startswith("dig:") or TOOLS.match(item + "-"):
            continue
        # Shingles are roofing inputs, not plan cells; logs and food retain their existing shared reserves.
        if item in ("food", "hay-normal") or item.startswith(("log-placed-", "shingle-")):
            continue
        # Another work's own request — a path's tail (pathreserve.reconcile keeps it), a common work's (its plan clears
        # it): not the building's to take back (19.10 Твердислав 11:17–11:19: «попросить soil-low-none ×6 (хвост
        # дорожки)» and «отменить просьбу» dozens of times in turn, the woodshed's draft not needing that soil).
        why = str(w.get("why") or "")
        if why == "хвост дорожки" or why.startswith("Для дела «"):
            continue
        # (nor what a missing piece is made of: the sticks of the wattle — 12.11 «Проба» e16: the want of sticks for the
        # garden's fence was posted by makings_short and taken back here at the next tick)
        # A raw thing of a missing piece is kept whatever it is: boards for the planks blocks with no saw in the bag are
        # asked by makings_short (await_build_supply) — taken back here as «not wantable» they were asked and dropped in
        # turn (25.11 «Проба» e295: Лука's «попросить plank-maple» 18:52:40, «отменить просьбу: plank-maple» 18:52:46).
        raw_of = any(r.startswith(item) or item.startswith(r) for k in missing for r in (makings_of(k, 1) or {}))
        if not (raw_of or WANTABLE.match(item) and any(k.startswith(item) for k in missing)):
            yield Deed("drop-want-" + item, "отменить просьбу: %s" % item, night=True,
                       fn=lambda c, item=item: village.drop_want(c.data, c.id, item))


# What one crafted piece of a building takes of raw things the carpenter gathers himself (recipes: research/carpenter):
# (prefix of the piece, {raw code: per piece}).
MAKINGS = [
    ("door-crude", {"log-placed-": 2.0, "stick": 3.0}),
    ("bed-hay-head", {"hay-normal": 3.0}),
    ("wattle-sticks", {"stick": 1.0}),                      # a knife and 5 sticks make 5
    ("wattlegate-sticks", {"stick": 3.0}),
    ("roughhewnfencegate-", {"log-placed-": 2.0, "stick": 2.0}),   # an axe, 4 logs and 4 sticks make 2
    ("roughhewnfence-", {"log-placed-": 0.25, "stick": 0.25}),    # an axe, 2 logs and 2 sticks make 8
    ("toolrack", {"stick": 6.0}),
    # Furniture of boards (survival/recipes/grid: table-normal — 7 boards of any wood; a chest — 8 boards and nails): the
    # boards fetched or sawn before the craft, not a craft that fails «missing plank-* x7» (16.11 «Проба» e177).
    ("table-normal", {"plank-": 7.0}),
    ("chest-", {"plank-": 8.0}),
    ("ladder-stick", {"stick": 7.0 / 3}),
    ("daubraw", {"drygrass": 0.25, "soil-": 0.125, "sand-": 0.125, "clay-": 0.125}),   # soil, 2 dry grass, sand, clay make 8
    ("stonepath", {"stone-": 4.0, "soil-": 1.0}),          # survival/recipes/grid/stonepath.json: 4 stones of any rock on a soil
    ("stationarybasket", {"cattailtops": 24.0}),
    ("basket-normal-reed", {"cattailtops": 10.0}),
]


def clay_roof_recipe(item):
    """Immediate recipe inputs/output from survival/recipes/grid/roofing.json, including conversions."""
    match = re.fullmatch(r"(slantedroofing\w*)-(\w+)clay", norm(item))
    if not match:
        return None
    shape, colour = match.groups()
    shape = shape[len("slantedroofing"):]
    if shape in ("", "ridge", "cornerinner", "cornerouter", "tip"):
        return 2, {"shingle-burned-" + colour: 4 if shape == "tip" else 3}
    if shape in ("bottom", "top", "halfleft", "halfright"):
        return (2 if shape.startswith("half") else 1), {"slantedroofing-" + colour + "clay": 1}
    if shape in ("ridgeend", "ridgehalfleft", "ridgehalfright"):
        return (1 if shape == "ridgeend" else 2), {"slantedroofingridge-" + colour + "clay": 1}
    return None


def makings_of(item, n=1):
    """Inputs for n pieces: preserve material and round whole roofing batches, not fractional ingredients."""
    if n <= 0:
        return {}
    roof = clay_roof_recipe(item)
    if roof:
        output, takes = roof
        return {raw: per * int(math.ceil(n / output)) for raw, per in takes.items()}
    if item.startswith("door-solid-"):
        return {"plank-" + item[len("door-solid-"):]: 6 * n}
    slab = re.fullmatch(r"plankslab-([a-z]+)", norm(item))
    if slab:
        return {"plank-" + slab[1]: 2 * n}           # survival/recipes/grid/slabs/plankslabs.json: two boards, one slab
    cob = re.fullmatch(r"cobblestone-([a-z]+)", norm(item))
    if cob:
        # Eight stones of that rock and a clay make two (the server's grid recipe, workgraph catalog). 11.11 «Проба» e8:
        # Ярополк's hut lacked cobblestone-granite, nothing said what it takes, and «craft» went to the mod four times
        # in 36 min — «missing stone-granite x8».
        batches = int(math.ceil(n / 2.0))
        return {"stone-" + cob[1]: 8 * batches, "clay-": batches}
    # Earth and grass pieces of the architect's plans, in whole crafts as the game's grid recipes make them
    # (survival/recipes/grid): cob-none — 5 dry grass and 4 soil make 10; packeddirt — 6 soil make 6; planks-<wood> —
    # 4 boards one block. What is short of them is fetched, dug, mown or sawn before the craft (makings_short), not a
    # craft refused «missing …» and the build run again (24.11 «Проба» №10).
    if norm(item) == "cob-none":
        b = int(math.ceil(n / 10.0))
        return {"drygrass": 5 * b, "soil-": 4 * b}
    if norm(item) == "packeddirt":
        return {"soil-": 6 * int(math.ceil(n / 6.0))}
    planks = re.fullmatch(r"planks-([a-z]+)", norm(item))
    if planks:
        return {"plank-" + planks[1]: 4 * n}
    for prefix, takes in MAKINGS:
        if item.startswith(prefix):
            return {raw: int(math.ceil(per * n)) for raw, per in takes.items()}
    return {}


def prepare_build_part(ctx, item, n):
    """Recipe failures can name raw inputs too: logs are gathered, never crafted from nothing."""
    raw = "log" if item == "log-placed" else item
    found = gather(ctx, raw, n)
    if found:
        return found
    if raw == "log" or raw.startswith("log-placed-"):
        return await_build_supply(ctx, "log-placed-" + ctx.wood() if raw == "log" else raw, n, "на заготовку")
    if raw.startswith("shingle-burned-"):
        return await_build_supply(ctx, raw, n, "обжечь черепицу для кровли")
    rt = getattr(ctx, "rt", None)
    loops = (rt.flag("first-loop") or {}) if hasattr(rt, "flag") else {}
    if raw in REED_TOPS or float(loops.get(raw) or 0) > time.time():
        # Gathered, or its recipe takes back the thing it is wanted for (e331: tops from a basket for a basket):
        # asked of the neighbours and waited on, never crafted.
        return await_build_supply(ctx, raw, n, "на " + str((rt.st.get("first-for") if rt is not None else "") or "ремесло"))
    # The plain name first, as ever (a roofing piece from bales has its own proven way); failed once — the exact code.
    failed = getattr(ctx, "rt", None) is not None and (ctx.rt.st.get("fails") or {}).get("craft-first-" + item)
    # A tool the part's every recipe takes, or a thing no grid makes (e270: plank-maple first for the planks block — sawn,
    # no saw in the bag; «craft-first» failed «(tool)» and came back after each aside): brought or asked for, then waited on.
    short = makings_short(ctx, item, n)
    if short:
        return short
    n = makings_round(item, n) if makings_of(item, 1) else n      # (the craft is of the round its makings were got for)
    blocked = craft_blocked(ctx, item, n)
    if blocked is not None:
        if blocked is not False:
            return blocked
        key = "await-craft-" + item
        if rt is not None and hasattr(rt, "st"):
            rt.st.setdefault("aside", {})[key] = time.time() + 600
        return Deed(key, "ждать, чем сделать %s (инструмент или часть — попросил)" % item, quiet=True, fn=lambda c: None)
    argv = part_argv(ctx, item, n)
    if failed and argv[1] == "what=" + item:
        argv[1] = "what=" + exact_code(ctx, item)
    return Deed("craft-first-" + item, "сначала сделать %s" % item, argv, night=True)


def self_turned(ctx, item):
    """A part one turn of which is crafted from another turn of it (a pine slab down ↔ up): by its plain name the mod
    may take that recipe and ask for the part itself (e105). Roofing, stairs: no such recipe — False."""
    try:
        import workgraph
        book = workgraph.catalog(ctx.data)
    except Exception:       # noqa: BLE001
        return False
    return any(norm(r["output"]) == item and any(norm(o) == item for need in r.get("needs") or [] for o in need.get("options") or [])
               for r in book)


def part_argv(ctx, item, n):
    """The craft order for a part: by its plain name, or — when a turn of it is crafted from another turn — by the exact
    code and the game's recipe from other things (workRecipe=, the mod's CraftSkill). 15.10: the bench's «не хватило
    plankslab-pine» — Тихон «made» a slab from the slab in his bag 199 times in 35 min, the count never rose: the exact code
    alone went to the mod (the common plan was busy, workbridge.promote said no) and the mod took the slab-from-slab
    recipe again. The planks come first (makings_of)."""
    if not self_turned(ctx, item):
        return ["craft", "what=" + item, "n=%d" % n]
    code = exact_code(ctx, item)
    try:
        import workgraph
        book = workgraph.catalog(ctx.data)
    except Exception:       # noqa: BLE001
        book = []
    ids = sorted(r["id"] for r in book if r.get("id") and r["output"] == code
                 and all(norm(opt) != item for need in r.get("needs") or [] for opt in need.get("options") or []))
    return ["craft", "what=" + code, "n=%d" % n] + (["workRecipe=" + ids[0]] if ids else [])


def exact_code(ctx, item):
    """The game's exact code for a part named without its turning (norm): a slab, a stair. 14.10 e105: «craft
    what=plankslab-pine» made the mod take the nearest recipe, a slab turned from a slab — «missing plankslab-pine-down-free»
    — and Тихон asked for the same part 35 times in an hour. The exact code goes through the common plan (workbridge.promote),
    which builds the chain from the recipes: logs → planks → the slab. Not in the catalog: the name as it was."""
    try:
        import workgraph
        book = workgraph.catalog(ctx.data)
    except Exception:       # noqa: BLE001 — no catalog: the old way
        return item
    outs = {r["output"] for r in book}
    if item in outs:
        return item
    cand = sorted(o for o in outs if norm(o) == item and o.startswith(item + "-"))
    if not cand:
        return item
    # The turn made from other things (planks), not the one only turned from another turn of the same piece.
    raw = {r["output"] for r in book if r["output"] in cand
           and all(norm(opt) != item for need in r.get("needs") or [] for opt in need.get("options") or [])}
    return min(cand, key=lambda o: (o not in raw, not o.endswith("-free"), len(o), o))


CELLAR_BATCH = 2            # mud brick crafts gathered for at a time (cellartree.BATCH; 4 bricks each)


def cellar_piles(ctx, cel):
    """[(pos, {code: n})] of the census's piles (kind «pile», things laid on the ground) over the cells of the cellar's plan,
    the fullest first — empty: none, or the census is old."""
    import cellartree
    import woodpile
    plan = cellartree.footprint(ctx)
    area = woodpile.census_area(ctx) or {}
    out = []
    for st in area.get("stores") or []:
        p = st.get("pos") or []
        if st.get("kind") == "pile" and len(p) >= 3 and (int(p[0]), int(p[2])) in plan and st.get("items"):
            out.append(([int(v) for v in p[:3]], {str(c).split(":")[-1]: int(n) for c, n in st["items"].items()}))
    return sorted(out, key=lambda pi: -sum(pi[1].values()))


def cellar_pile_deed(ctx, rt, cel):
    """Take what lies in a pile over the lining's cells into the bag (the tidy-up and the yard — off the plan's cells —
    carry it on), or None: no pile there, the bag has no room for it, or the take failed lately."""
    try:
        piles = cellar_piles(ctx, cel)
    except Exception:      # noqa: BLE001
        return None
    if not piles or (rt.st.get("aside") or {}).get("cellar-pile", 0) > time.time():
        return None
    pos, items = piles[0]
    code, n = max(items.items(), key=lambda kv: kv[1])
    if ctx.used() >= 15 and not ctx.count(r"^" + re.escape(code) + r"$"):
        return copper_room(ctx, places=2)               # (room first; none to be made — the build is tried as it is)
    return Deed("cellar-pile", "убрать кучу с кладки погреба: %s ×%d (%d %d %d)" % ((code, n) + tuple(pos)),
                ["restock", "=" + code, "n=%d" % max(1, min(32, n)), "at=%d,%d,%d" % tuple(pos)], ok=r"took [1-9]",
                night=True, fail=lambda r, c, msg: r.st["aside"].__setitem__("cellar-pile", time.time() + 120))


def cellar_bricks(cel):
    """The mud bricks the lining still wants in all: the plan's count, and once a build laid some — what the build said was
    left (cellar_left). A lining half laid wanted all its bricks again from the bag (the plan's total less the bag's), and
    the clay, soil and dry grass were fetched for more — «кирпич для погреба ×4» again and again while six cells under a pile
    of the yard stood unlaid (15.11 «Проба» Путята, e113)."""
    total = int(cel.get("bricks", 36) or 36)
    left = cel.get("left")
    return min(total, int(left)) if isinstance(left, int) and left > 0 else total


def cellar_left(ctx, msg):
    """The lining's build said «N left» (cells it could not lay yet): noted on the board, the bricks are counted by it."""
    m = re.search(r"(\d+) left", msg or "")
    cel = ctx.done("cellar")
    if not m or not isinstance(cel, dict) or str(cel.get("by")) != str(ctx.id) or cel.get("state") != "line":
        return
    left = int(m.group(1))
    if cel.get("left") != left:
        village.set_done(ctx.data, ctx.vid, "cellar", dict(cel, left=left), ctx.name(ctx.id),
                         "погреб: осталось уложить %d клеток" % left)


def cellar_need(ctx):
    """{code: n} the resident's own cellar's lining still takes of what its bag carries: the mud bricks, and while they are
    short a batch's makings (8 dry grass, 4 clay and a soil per craft of four), then the soil of the roof. Kept by the
    tidying, the room for the bag, `storeall` and the agent's putaway (construction_need, build_holds) while the lining
    wants them. 15.11 «Проба» Путята (the cellar's «line»): soil taken from the store for the bricks went back at once
    (copper_room: «soil, not the building's» — «на склад: soil-low-none»), taken again, every four seconds for minutes;
    the clay and the bricks he fetched were stored by his agent the same way, the dry grass given to a neighbour."""
    try:
        cel = ctx.done("cellar")
    except Exception:      # noqa: BLE001 — no board view
        return {}
    if not isinstance(cel, dict) or cel.get("state") != "line" or str(cel.get("by")) != str(ctx.id):
        return {}
    bricks = cellar_bricks(cel)
    short = bricks - ctx.count(r"^" + re.escape(CELLAR_WALL))
    need = {CELLAR_WALL: bricks}
    soil, _n = ctx.best(r"^soil-")
    if short > 0:
        k = min(CELLAR_BATCH, -(-short // 4))
        clay, _c = ctx.best(clay_ok(ctx))
        if clay:
            need[norm(clay)] = 4 * k
        need["drygrass"] = 8 * k
        want_soil = k
    else:
        try:
            import cellartree
            mats = cellartree._plan(ctx, cel).get("materials") or {}
            want_soil = sum(int(v or 0) for key, v in mats.items() if str(key).startswith("soil-"))
        except Exception:      # noqa: BLE001 — the plan unread: the roof's soil not kept
            want_soil = 0
    if want_soil and soil:
        need[norm(soil)] = want_soil
    return need


def construction_need(ctx):
    """Keep supplies for both a draft and unfinished buildings, until completion or cancellation.

    A partial build moves from st.hut to st.huts. Forgetting that second list made tidy unload the very roofing
    just fetched for the next attempt. Read plans once per snapshot, shared by tidy and give reservations.
    """
    if hasattr(ctx, "_construction_need"):
        return ctx._construction_need
    rt = ctx.rt
    need = dict(((rt.st.get("hut") or {}).get("need") or {}) if rt is not None else {})
    if any(p.get("workplan") and p.get("state") not in ("done", "dropped") for p in ctx.view.get("projects") or []):
        import sitework
        for code, n in sitework.required(ctx).items():
            need[code] = max(need.get(code, 0), n)
    import signwork
    for code, n in signwork.required(ctx).items():
        need[code] = max(need.get(code, 0), n)
    import plantwork
    for code, n in plantwork.required(ctx).items():
        need[code] = max(need.get(code, 0), n)
    import gardensoil
    for code, n in gardensoil.required(ctx).items():
        need[code] = max(need.get(code, 0), n)
    import pathreserve
    for code, n in pathreserve.required(ctx).items():
        need[code] = max(need.get(code, 0), n)
    # Furniture made for a house and not set yet (homes.furnish): kept too (12.10 a table made, put away, made again).
    try:
        import homes
        if ctx.kind() == "C":
            for code, n in homes.pending_pieces(ctx).items():
                need[norm(code)] = max(need.get(norm(code), 0), n)
    except Exception:       # noqa: BLE001
        pass
    # A rack to hang in a building that stands (project_fill): kept, not put away (12.10: 101 racks made and put away).
    if any(p.get("state") == "done" and "toolrack" in (p.get("fill") or []) and "toolrack" not in (p.get("filled") or [])
           for p in ctx.view.get("projects") or []):
        need["toolrack"] = max(need.get("toolrack", 0), 1)          # (tidy looks the bag's codes up by norm())
    for target, rec in ((rt.st.get("huts") or {}).items() if rt is not None else []):
        if rec.get("complete") or not rec.get("plan") or rec.get("takedown"):
            continue                        # (a leftover being taken down keeps nothing: halfbuilt.py)
        if project_id(target) is not None:
            p = project_of(ctx, target)
            if p is None or p.get("state") == "dropped" or p.get("redo"):
                continue
        path = os.path.join(plans_dir(ctx), rec["plan"] + ".json")
        blueprint = ctl.read_json(path) or {}
        import construction_resume
        remaining = construction_resume.remaining(ctx, rec, blueprint)
        # A current complete census releases supplies for cells already built.
        # With missing/stale evidence retain the conservative full-plan reserve.
        if remaining is not None:
            blueprint = dict(blueprint, cells=remaining)
        for code, n in plan_need(blueprint).items():
            need[code] = max(need.get(code, 0), n)
    for code, n in cellar_need(ctx).items():
        need[code] = max(need.get(code, 0), n)
    ctx._construction_need = need
    import workbridge
    for code, n in workbridge.required(ctx).items():
        need[code] = max(need.get(code, 0), n)
    return need


def building_keeps(ctx, item):
    """How much of a raw thing the bot keeps for the building it gets together (rt.st["hut"]: what the plan still lacks,
    and its pieces' makings): 11.10 Тихон took sticks from the store for a wattle and handed them to Добрыня, again and
    again."""
    item = norm(item)  # requests may include -free/-north while reserved inventory keys do not
    need = construction_need(ctx)
    if not need:
        return 0
    have = {}
    for c, n in ctx.bag():
        have[norm(c)] = have.get(norm(c), 0) + n
    keep = bales = 0
    for k, v in need.items():
        short = max(0, v - have.get(k, 0))
        if k.startswith(item):
            keep += v
        pending = [(k, short)]
        while pending:
            piece, count = pending.pop()
            for raw, required in (makings_of(piece, count) or thatch_makings(piece, count)).items():
                if item.startswith(raw) or raw.startswith(item):
                    keep += required
                # Keep both the base piece awaiting conversion and only the shingles still needed to make it.
                if clay_roof_recipe(raw) or thatch_shape(raw) is not None:
                    pending.append((raw, max(0, required - have.get(raw, 0))))
                elif raw == "hay-normal":
                    bales += required
    if item == "drygrass" and bales:
        # the bales of a thatch roof not tied yet: their grass (01.11 Железный Брод №27: Будимир's bales and grass went to
        # a neighbour for room between two builds of the roof)
        keep += HAY_GRASS * max(0, bales - have.get("hay-normal", 0))
    return keep


def makings_kept(ctx, missing):
    """A test of a bag's code: is it a making of a piece the building still lacks — a raw thing of MAKINGS or a material
    of the piece's grid recipe (a maple log for the debarked maple logs, boards for a planks block)? Such a thing is what
    the building's next craft takes: freeing a place in a full bag never puts it back in the store (24.11 «Проба» e282:
    Лука's bag one place short of full, the craft's log fetched, the bag full, the log the smallest stack the drawing does
    not name — put back, fetched again, ×300 in three hours)."""
    exact, prefixes = set(), set()
    for item, k in (missing or {}).items():
        for raw in makings_of(item, max(1, k)) or {}:
            (prefixes if raw.endswith("-") else exact).add(raw)
        recipes, _idx = _recipes_of(ctx, item)
        for r in recipes:
            for nd in r.get("needs") or []:
                if not nd.get("tool"):
                    exact.update(str(o) for o in nd.get("options") or ())
    exact |= {norm(o) for o in exact}

    def kept(code):
        code = str(code or "").split(":")[-1]
        return code in exact or norm(code) in exact or any(code.startswith(p) for p in prefixes)
    return kept


MAKINGS_STACK = 64      # the most of one raw thing got together, asked or gathered at a time: one stack, as a player carries


def makings_round(item, n):
    """How many of item are made in this round: n, or fewer when a raw thing of all n would be more than one stack
    (25.11 «Проба» e295: Лука asked «plank-maple ×488 — на planks-maple», four boards for each of the 122 planks blocks
    the big store still lacked, with his bag 97 % full and no saw — now 64 boards for 16 blocks, the next round after)."""
    n = max(1, int(n))
    takes = makings_of(item, n)
    most = max(takes.values()) if takes else 0
    if most <= MAKINGS_STACK:
        return n
    k = 1                   # (the most whole pieces one stack of each makes: a cobble craft gives two, a roofing batch more)
    while k < n and max(makings_of(item, k + 1).values()) <= MAKINGS_STACK:
        k += 1
    return k


def makings_short(ctx, item, n):
    """The deed bringing the first raw thing short for crafting n of item, or None (enough, or not one of MAKINGS). A
    round at a time (makings_round): what one stack of the raw thing makes, said for how many («на planks-maple ×16»)."""
    n = makings_round(item, n)
    takes = makings_of(item, n)
    if takes:
        item_n = "%s ×%d" % (item, n) if n > 1 else item
        for raw, need in takes.items():
            have = sum(count for code, count in ctx.bag() if norm(code) == raw) if clay_roof_recipe(raw) \
                else ctx.count(r"^" + re.escape(raw) + (r"(?:-|$)" if raw.startswith("shingle-burned-") else ""))
            if have >= need:
                continue
            if clay_roof_recipe(raw):
                return from_store(ctx, raw, need - have) or makings_short(ctx, raw, need - have) or Deed(
                    "craft-first-" + raw, "заготовить основу черепичной кровли",
                    ["craft", "what=" + raw, "n=%d" % (need - have)], night=True)
            if raw == "log-placed-":
                return gather(ctx, "log-placed-" + ctx.wood(), need - have + 2)
            if raw == "soil-":
                return from_store(ctx, "soil", need - have) or Deed("dig-soil", "накопать почвы", ["digup", "soil-", "n=%d" % (need - have + 1), "r=24"])
            if raw == "sand-":
                return from_store(ctx, "sand", need - have) or Deed("dig-sand", "накопать песка", ["digup", "sand-", "n=%d" % (need - have + 1), "r=48"])
            if raw == "clay-":
                return from_store(ctx, "clay", need - have + 2) or gather_land(ctx, "clay", need - have)
            if raw.startswith("shingle-burned-"):
                # The crafter makes and fires them (Добрыня's routine takes a want of a ware as an order).
                return from_store(ctx, raw, need - have) or await_build_supply(ctx, raw, need - have, "на черепичную кровлю")
            if raw.startswith("plank-"):
                d = from_store(ctx, raw, need - have)
                if d:
                    return d
                if ctx.has("saw"):
                    wood = raw[len("plank-"):]
                    if not wood:
                        # Boards of any wood (a table): sawn from the logs in the bag, else from the village's wood.
                        logs = [norm(code).split("-")[2] for code, count in ctx.bag()
                                if norm(code).startswith("log-placed-") and len(norm(code).split("-")) > 2]
                        wood = logs[0] if logs else ctx.wood()
                        raw = "plank-" + wood
                    if not ctx.count(r"^log-placed-" + re.escape(wood) + r"(?:-|$)"):
                        return gather(ctx, "log-placed-" + wood, 1)
                    return Deed("craft-" + raw, "выпилить доски для двери" if item.startswith("door-") else "выпилить доски: %s" % item_n,
                                ["craft", "what=" + raw, "n=%d" % (need - have)])
                return await_build_supply(ctx, raw, need - have, "на сплошную дверь" if item.startswith("door-") else "на " + item_n)
            if raw == "hay-normal":
                return from_store(ctx, raw, need - have) or await_build_supply(ctx, raw, need - have, "на лежанку")
            if raw in REED_TOPS:
                return gather(ctx, raw, need - have) or await_build_supply(ctx, raw, need - have, "на " + item_n)
            if raw.startswith("stone-"):
                return rock_stones(ctx, raw, need - have, item)
            if WANTABLE.match(raw) and need - have > 8:
                # A lot short (195 sticks for the garden's wattle, 12.11 «Проба» e16: Марфа carried 124 of them, Лука 44,
                # asking players whom to give them to, while the builder walked to a grove): asked of the neighbours on
                # the board first — their routines hand it over (gives) — and gathered meanwhile.
                w = want_once(ctx, raw, need - have, "на " + item_n)
                if w:
                    return w
            d = gather(ctx, raw, need - have + 2)
            if d:
                return d
        return None
    return None


_RECIPES_BY = {}       # id(catalog) -> {norm(output): [recipes]}


def _recipes_of(ctx, item):
    """The game's grid recipes whose output is item (by its plain name or exact code), [] when none is known."""
    try:
        import workgraph
        book = workgraph.catalog(ctx.data)
    except Exception:       # noqa: BLE001 — no catalog: not judged
        return [], set()
    idx = _RECIPES_BY.get(id(book))
    if idx is None:
        idx = {}
        for r in book:
            idx.setdefault(norm(r["output"]), []).append(r)
            if r["output"] != norm(r["output"]):
                idx.setdefault(r["output"], []).append(r)
        _RECIPES_BY.clear()
        _RECIPES_BY[id(book)] = idx
    return idx.get(item) or idx.get(norm(item)) or [], idx


def _recipe_lacks(r, have):
    """([tool kinds missing], [(options, short)] of the materials) for one batch of a recipe against the bag's {code: n}."""
    tools, mats, groups = [], [], {}
    for need in r.get("needs") or []:
        key = (tuple(need.get("options") or ()), bool(need.get("tool")))
        groups[key] = groups.get(key, 0) + int(need.get("n") or 1)
    for (opts, tool), k in groups.items():
        got = sum(have.get(o, 0) for o in opts)
        if tool:
            if not got:
                tools.append(TOOL_KINDS.match(opts[0] + "-").group(1) if opts and TOOL_KINDS.match(opts[0] + "-")
                             else (opts[0].split("-")[0] if opts else "?"))
        elif got < k:
            mats.append((list(opts), k - got))
    return tools, mats


def craft_blocked(ctx, item, n=1, depth=0):
    """What keeps every grid recipe of item from going to the mod with what the bag and the hands hold, as a player sees it
    before he opens the grid: a tool missing (a hammer for a debarked log, a saw for boards), a thing no grid makes (nails:
    the anvil's). Returns a Deed bringing it (from the village's store, else a want posted to the neighbours), False — it
    is blocked and nothing more to do now (wanted already: wait), or None — some recipe can go, its material is crafted
    first (the craft's «missing» → rt.st first), or the recipe is not known.

    23.11 «Проба» e270: Лука's «сделать debarkedlog-maple ×107» ×9 — «missing * (tool)», the hammer (debarkedlog.json takes
    an axe AND a hammer), the routine skipped «(tool)» lacks and tried again after every aside; «planks-maple» wanted
    plank-maple first, sawn — no saw; «chest» lacked the copper nails the grid does not make."""
    try:
        return _craft_blocked(ctx, item, n, depth)
    except Exception:      # noqa: BLE001 — a look it cannot make (no bag view, no census): not judged, the craft as before
        return None


def craft_tool_gate(ctx, rt, d):
    """The one gate of every `craft` deed the playbook or an occupation offers (26.11 «Проба» e15: Любава's build's
    «сделать debarkedlog-acacia» ×2 — «missing * (tool)», the hammer: debarkedlog.json takes an axe AND a hammer, she had
    the axe; the build's making step (finish_huts) never asked what the recipe takes in the hands, and a dozen other
    deeds (a bucket's rope, the hearth's tongs, a crate, a hive…) make a thing the same blind way).

    The deed d as it goes, or the deed that goes in its place: every recipe of the thing takes a tool the bag and hands do
    not hold — the tool from the village's store, else asked of the neighbours (once), else — already asked — a quiet wait
    (the craft is not sent for a refusal «missing (tool)»). Not judged (d as it is): no craft order, a deed of the board
    (fn), the recipe not known, or some recipe whose tools are all in hand. Only tools: a thing short of its materials is
    the deed's own business (its caller gathers, craft_blocked asks) — a gate on them too would take the caller's order."""
    if d is None or d.fn is not None or not d.argv or d.argv[0] != "craft":
        return d
    try:
        kv = dict(a.split("=", 1) for a in d.argv[1:] if "=" in a)
        what = str(kv.get("what") or "")
        if not what:
            return d
        try:
            import ctl
            what = ctl.CRAFT_WORDS.get(what, what)
        except Exception:      # noqa: BLE001 — the word list unread: the code as it is
            pass
        what = what.removeprefix("game:")
        recipes, _idx = _recipes_of(ctx, what)
        if not recipes:
            return d
        have = {}
        for c, k in ctx.bag():
            c = str(c or "").split(":")[-1]
            have[c] = have.get(c, 0) + int(k or 1)
        lacks = None
        for r in recipes:
            tools, _mats = _recipe_lacks(r, have)
            if not tools:
                return d                    # a recipe that goes with the tools in hand
            if lacks is None or len(tools) < len(lacks):
                lacks = tools
        why = "на " + norm(what)
        got = store_tool(ctx, lacks[0]) or want_once(ctx, lacks[0], 1, why)
        if got:
            return got
        key = "await-craft-" + norm(what)
        if rt is not None and isinstance(getattr(rt, "st", None), dict):
            rt.st.setdefault("aside", {})[key] = time.time() + 600
        return Deed(key, "ждать, чем сделать %s (нужен инструмент: %s — попросил)" % (norm(what), lacks[0]), quiet=True,
                    fn=lambda c: None)
    except Exception:      # noqa: BLE001 — a look it cannot make (no bag view, no catalog): the craft as before
        return d


def tool_checked(ctx, rt, deeds):
    """The deeds of a playbook or an occupation, each craft among them through craft_tool_gate."""
    for d in deeds:
        yield craft_tool_gate(ctx, rt, d)


def _craft_blocked(ctx, item, n, depth):
    recipes, idx = _recipes_of(ctx, item)
    if not recipes:
        return None
    have = {}
    for c, k in ctx.bag():
        c = str(c or "").split(":")[-1]
        have[c] = have.get(c, 0) + int(k or 1)
    best = None
    for r in recipes:
        tools, mats = _recipe_lacks(r, have)
        if not tools and not mats:
            return None
        # A material crafted on the grid itself is the routine's «first» (the craft's «missing» names it) — unless every way
        # to it is blocked the same way (boards with no saw)
        hard = []
        for opts, short in mats:
            if any(idx.get(norm(o)) or idx.get(o) for o in opts):
                if depth < 1 and all(craft_blocked(ctx, o, short, depth + 1) is not None for o in opts[:3]):
                    hard.append((opts, short, True))
                continue
            hard.append((opts, short, False))
        if not tools and not hard:
            return None
        score = (len(tools), len(hard), sum(s for _, s, _c in hard))
        if best is None or score < best[0]:
            best = (score, tools, hard, r)
    if best is None:
        return None
    _score, tools, hard, recipe = best
    why = "на " + norm(item)
    if tools:
        kind = tools[0]
        return store_tool(ctx, kind) or want_once(ctx, kind, 1, why) or False
    opts, short, crafted = hard[0]
    # What all n of it take, not one batch (24.11 «Проба» e282: Лука's 16 debarked logs short — one log fetched for one
    # craft, the bag full again, the log put back by the building's «место в сумке» ×300; made one at a time at best).
    per = sum(int(nd.get("n") or 1) for nd in recipe.get("needs") or []
              if not nd.get("tool") and list(nd.get("options") or ()) == list(opts))
    batches = int(math.ceil(max(1, n) / float(max(1, int(recipe.get("quantity") or 1)))))
    short = max(short, per * batches - (per - short))
    for o in opts:
        d = store_exact(ctx, o, short)
        if d:
            return d
    # a crafted one whose way is blocked: the thing itself asked for (boards: a neighbour with a saw saws them); else its own
    return want_once(ctx, norm(opts[0]), min(64, short), why) or False


LOOSE_ROCK_REST = 2 * 3600      # no loose stones of a rock round about: not looked for again for this long


def rock_stones(ctx, raw, n, item):
    """Stones of one rock (stone-granite) for crafting item (cobble): from the stores, else the loose ones of that rock
    off the ground (`stones what=<rock>`), else — none of it about lately — the shortage posted once and the work goes
    on; never a craft without them (11.11 «Проба» e8: Ярополк's «сделать cobblestone-granite» ×4, «missing
    stone-granite x8», not a granite stone round the village)."""
    d = from_store(ctx, raw, n)
    if d:
        return d
    rock = raw[len("stone-"):]
    rt = getattr(ctx, "rt", None)
    key = "no-loose-" + rock
    if rt is not None and float(rt.flag(key, 0) or 0) > time.time():
        return await_build_supply(ctx, raw, n, "на " + item)

    def none_here(r, c, msg, key=key):
        r.set_flag(key, time.time() + LOOSE_ROCK_REST)
    if not rock:                            # stones of any rock (a stone path): no «what=» of none
        return Deed("stones-any", "собрать камни на %s" % item, ["stones", "n=%d" % (n + 2), "r=48"], fail=none_here, quiet=True)
    return Deed("stones-" + rock, "собрать камни (%s) на %s" % (rock, item),
                ["stones", "what=" + rock, "n=%d" % (n + 2), "r=48"], fail=none_here, quiet=True)


def await_build_supply(ctx, item, n, why):
    """Post a shortage once; while it is pending, let other work proceed without a doomed craft or a body wait."""
    request = want_once(ctx, item, n, why)
    if request:
        return request
    key = "await-building-" + item
    if ctx.rt is not None:
        ctx.rt.st["aside"][key] = time.time() + 60
    return Deed(key, "ждать %s: %s" % (item, why), quiet=True, fn=lambda c: None)


def store_full(r, c, msg, code):
    """A putaway that did not go: that thing is kept an hour; no room in the stores at all — the village's flag for
    more baskets (baskets())."""
    r.set_flag("nostore-" + code, time.time() + 3600)
    if c is not None and "no store with room" in (msg or ""):
        village.set_done(c.data, c.vid, "store-full", round(time.time()))


# Where reed baskets go round the village's first store (2 blocks off; vessels stand right next to it).
BASKET_CELLS = [(0, 2), (1, 2), (-1, 2), (2, 2), (-2, 2), (0, -2), (1, -2), (-1, -2), (2, 0), (-2, 0)]
BASKETS = 4
# … and while baskets are all the village has (the stone age: chests and crates take planks, a saw — 18.10 e236
# Смоляной Бор: three baskets of 8 places, 8/8 each, logs, firewood and grass in every bag and nowhere to put them).
BASKETS_ONLY = 10


def baskets_wanted(ctx):
    """How many reed baskets the village's stores may grow to: few once there are wooden chests or crates, more while
    the stores are baskets and clay vessels (19.10 e352 Смоляной Бор: four baskets and one vessel, 44 places, all
    full — the one vessel held the baskets at four, and the bags filled with ore, grass and logs)."""
    wooden = any(re.match(r"^(chest|crate|trunk|labeledchest)", str(s.get("kind") or "")) for s in ctx.view["stores"])
    return BASKETS if wooden else BASKETS_ONLY


ANIMALS_EMPTY = "animals-empty"     # flag: the last `animals` look that saw none — where, how far, when, its answer
ANIMALS_EMPTY_FOR = 600             # s: a look round from the same place this soon gets that answer, not the mod's again
ANIMALS_SAME = 24                   # m: «the same place»


def _animals_where(rt, argv):
    """([x, z] the look is round, its radius) of an `animals` order, or (None, 0)."""
    kv = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in argv[1:] if "=" in a}
    try:
        r = int(float(kv.get("r", 48)))
    except ValueError:
        r = 48
    if "x" in kv and "z" in kv:
        try:
            return [float(kv["x"]), float(kv["z"])], r
        except ValueError:
            return None, 0
    ctx = getattr(rt, "last_ctx", None)
    p = ctx.pos() if ctx is not None else None
    return ([p[0], p[-1]] if p else None), r


def animals_note(rt, argv, out):
    """An `animals` look that saw no animals is remembered for the resident (any of its deeds that look round, e11)."""
    if not argv or argv[0] != "animals":
        return
    line = next((x for x in str(out or "").splitlines() if re.search(r"\bno animals within\b", x)), None)
    if line is None:
        return
    # (its words only: the old order's id in the line would read as an order begun now — Routine._start's «m»)
    words = re.sub(r"^.*?\]\s*", "", line) if "]" in line else line
    words = re.sub(r"\b%s\d+\b" % PREFIX, "", words).strip()
    at, r = _animals_where(rt, argv)
    if at is not None:
        rt.set_flag(ANIMALS_EMPTY, {"at": [round(at[0], 1), round(at[1], 1)], "r": r, "t": time.time(), "out": words[:400]})


def animals_looked(rt, argv, now=None):
    """The answer of an `animals` look that saw none from the same place within ANIMALS_EMPTY_FOR, for a look no wider —
    or None (look). 26.11 «Проба» e11: Федот's routine asked «no animals within 96 m of 67750.84 …» twice in 2 s (the
    hunt's look and the livestock's look, each with its own memory) and a third time a minute before."""
    if not argv or argv[0] != "animals":
        return None
    now = time.time() if now is None else now
    seen = rt.flag(ANIMALS_EMPTY) or {}
    if not seen or now - float(seen.get("t") or 0) > ANIMALS_EMPTY_FOR:
        return None
    at, r = _animals_where(rt, argv)
    if at is None or not seen.get("at") or r > int(seen.get("r") or 0) or math.dist(at, seen["at"]) > ANIMALS_SAME:
        return None
    return "[animals failed] %s (смотрел(а) тут %d с назад — зверей не было)" % (
        seen.get("out") or "no animals within %d m" % r, now - float(seen["t"]))


def bag_no_room(ctx, least=1):
    """Fewer than `least` free places in the bag by the mod's own count (bagtidy.fill: its baskets' places too)."""
    try:
        import bagtidy
        used, cap = bagtidy.fill(ctx.body() or {})
    except Exception:      # noqa: BLE001
        return False
    return bool(cap) and cap - used < least


# A cut of reeds that brought tops into the bag: «tops +N» with N > 0, or «mowed N» with no «my bag is full» in the answer
# (26.11 «Проба» e2: Яким's «mowed 1 coopersreed in 1 swings (my bag is full); tops +0» counted done ×36 in five minutes —
# every cut a new patch on the board, the next look went to it).
REED_TOPS_OK = r"tops \+[1-9]|^(?![\s\S]*my bag is full)[\s\S]*mowed [1-9]"
REEDS_BAG_FULL = "reeds-bag-full"       # flag: the mod said «my bag is full» at a cut of tops — no cut till the bag has room
REEDS_FULL_WAIT = 600


def reeds_bag_full(r, msg):
    """The mod's answer to a cut of tops said the bag was full: no more cuts while it stays so (reed_tops_deed)."""
    if r is not None and "my bag is full" in (msg or "") and not re.search(r"tops \+[1-9]", msg or ""):
        r.set_flag(REEDS_BAG_FULL, time.time() + REEDS_FULL_WAIT)


def reed_tops_deed(ctx, rt, why):
    """Remember exhausted/reachable-only-in-theory patches instead of cutting the nearest empty one forever. None with
    the bag full: the tops would have nowhere to go (the bag's unload and the yard make room first)."""
    if not (ctx.has("knife") or ctx.has("scythe")):
        return None
    if bag_no_room(ctx, 2 if float(rt.flag(REEDS_BAG_FULL, 0) or 0) > time.time() else 1):
        return None                         # (a place free: the cut may bring the other kind than the tops held)
    now = time.time()
    blocked = [p for p in (rt.flag("reed-patches", []) or []) if p["until"] > now]
    origin = ctx.body().get("pos") or [0, 0, 0]
    patches = sorted((f["pos"] for f in (ctx.view.get("finds") or {}).get("cattails", [])),
                     key=lambda p: math.dist([p[0], p[-1]], [origin[0], origin[-1]]))
    for pos in patches:
        # Nearby scouting records can name the same patch: mowing already searched a 12-block radius.
        if any(math.dist([pos[0], pos[-1]], p["at"]) <= 12 for p in blocked):
            continue
        at = [pos[0], pos[-1]]

        def remember(r, c, msg, at=at):
            reeds_bag_full(r, msg)
            text = (msg or "").lower()
            if not re.search(r"no more (coopersreed|papyrus)|no path|cannot reach|с верхушками в \d+ м нет|не дотянуться", text):
                return
            old = [p for p in (r.flag("reed-patches", []) or []) if p["until"] > time.time() and p["at"] != at]
            r.set_flag("reed-patches", (old + [{"at": at, "until": time.time() + 1800}])[-32:])

        # The stems with tops nearest the patch, of either kind (macros.s_tops via `roots tops=true`): 26.11 «Проба» e13 —
        # the island's reeds are papyrus, the board's patches its cut ones, and «mow what=coopersreed» answered «no more
        # coopersreed within 12 m» at them while 64 papyrus stems with tops stood 66–160 m from the village.
        return Deed("basket-reeds-%d-%d" % tuple(at), why,
                    ["roots", "tops=true", "x=%d" % at[0], "z=%d" % at[1], "r=24", "n=24"],
                    quiet=True, ok=REED_TOPS_OK, done=remember, fail=remember)
    return None


def baskets(ctx, rt):
    """Stores for goods when the chests are full (a putaway found no room in the last 2 hours): stationary reed baskets
    (24 cattail or papyrus tops, 8 places of a stack each), set by the store and written on the board as stores of
    anything; then what lies round the store (put down when there was no room) is picked up to be put away.
    A village with no store at all (a new one in the stone age: chests and crates take planks, a saw) weaves its first
    basket for the storehouse, set inside it (18.10 Смоляной Бор: the storehouse stood empty, every putaway «no store
    with room», and this waited for a store that was never to come)."""
    first = None
    if not ctx.view["stores"]:
        inside = storehouse_cells(ctx)
        if not inside:
            return
        first = inside[rt.flag("basket-cell", 0) % len(inside)]     # a cell refused: the next one
        s0 = first
    else:
        s0 = ctx.view["stores"][0]["pos"]
    full = ctx.done("store-full") or (time.time() if first else None)
    # A putaway that found no room for one kind (a crate takes one kind only) is no full store: with room by the census
    # there is nothing to weave baskets for (11.10 Ждана cut reeds over and over with 221 of 296 places free).
    room = store_room(ctx)
    if not first and room is not None and room < 4 and not (full and time.time() - full < 2 * 3600):
        # Full by the census, with no putaway failed lately (18.10 e236 Смоляной Бор, 17:2x: the three baskets 0, 1 and 1
        # places free, the store-full of 14:51 too old, and the bags full of logs and firewood).
        full = time.time()
    if full and not first and room is not None and room >= 24:
        yield Deed("store-roomy", "на складах есть место: корзины не нужны", night=True, quiet=True,
                   fn=lambda c: village.set_done(c.data, c.vid, "store-full", None))
        return
    have = [s for s in ctx.view["stores"] if s.get("kind") == "basket"]
    if full and time.time() - full < 2 * 3600 and len(have) < baskets_wanted(ctx):
        if ctx.count(r"^stationarybasket"):
            k = rt.flag("basket-cell", 0) % len(BASKET_CELLS)
            # Inside the storehouse while it has a cell free (no store there yet), else round the first store.
            taken = {tuple(s["pos"][:3]) for s in ctx.view["stores"] if s.get("pos")}
            inside = [c for c in storehouse_cells(ctx) or [] if tuple(c[:3]) not in taken] if not first else []
            cell = list(first) if first else list(inside[rt.flag("basket-cell", 0) % len(inside)][:3]) if inside \
                else [s0[0] + BASKET_CELLS[k][0], s0[1], s0[2] + BASKET_CELLS[k][1]]
            yield Deed("basket-put", "поставить корзину у склада", ["build", "what=stationarybasket-east", "cells=[[%d,%d,%d]]" % tuple(cell)],
                       ok=r"placed 1 of 1",
                       done=lambda r, c, msg, cell=cell: (village.add_store(c.data, c.id, c.name(c.id), cell,
                                                                            "разное: камни, палки, брёвна, трава, рогоз, глина", kind="basket"),
                                                          village.set_done(c.data, c.vid, "store-full", None)),
                       fail=lambda r, c, msg: r.set_flag("basket-cell", r.flag("basket-cell", 0) + 1))
            return
        if ctx.count(r"^(cattailtops|papyrustops)$") >= 24:
            yield Deed("basket-make", "сплести корзину-хранилище", ["craft", "what=stationarybasket", "n=1"], night=True)
            return
        # Tops put down by the store when there was no room: picked up (now and then); else cut where reeds grow.
        if rt.flag("tops-sweep", 0) < time.time() - 1800 and ctx.used() < 16:
            yield Deed("basket-tops", "подобрать рогоз у склада на корзину", ["sweep", "what=tops", "r=16"], night=True, quiet=True,
                       done=lambda r, c2, msg: r.set_flag("tops-sweep", time.time()),
                       fail=lambda r, c2, msg: r.set_flag("tops-sweep", time.time()))
            return
        if bag_no_room(ctx):
            return                          # the tops would have nowhere to go: the bag's unload and the yard first (e2)
        d = reed_tops_deed(ctx, rt, "нарезать рогоза на корзину")
        if d:
            yield d
            return
        # No reeds known to cut tops from (18.10 e269 Смоляной Бор: the board has no find of cattails — the reeds by its
        # water are tule, which gives roots and no tops — so no basket was ever woven, the three full ones the only store):
        # the agent is told once in a while, by one resident, and looks for reeds or a player's help itself.
        told = ctx.done("store-full-told") or 0
        if time.time() - float(told) > 3 * 3600 and getattr(rt, "ask", None):
            def tell(c):
                village.set_done(c.data, c.vid, "store-full-told", round(time.time()))
                rt.ask(None, "[склад] Склады деревни полны (корзин %d, свободных мест нет), а новую корзину сплести не из "
                             "чего: на корзину нужно 24 верхушки рогоза (cattailtops) или папируса, а рогоза рядом не знаем "
                             "(здешний тростник tule верхушек не даёт). Поищи рогоз сам (find рогоз) и срежь верхушки "
                             "(mow what=coopersreed x=… z=…) — 24 в сумке, и корзину сплетёт распорядок; или скажи игроку "
                             "по-своему: нужны ящики (16 досок и пила, гвозди не нужны) или сундуки (доски и гвозди) либо рогоз. "
                             "Брёвна из сумки — в штабель у склада (штабель сложить)." % len(have))
            yield Deed("store-full-tell", "сказать: склады полны, корзину не из чего", fn=tell, night=True, quiet=True)
            return
    # With room in the baskets: what lies round the store is picked up (the bag's tidying puts it away).
    if have and ctx.used() < 13 and rt.flag("store-sweep", 0) < time.time() - 1800:
        lying = [i for i in ctx.state().get("items") or []
                 if math.dist([i["pos"][0], i["pos"][-1]], [s0[0], s0[2]]) < 12 and not JUNK.match(i.get("code") or "")]
        if lying:
            yield Deed("store-sweep", "подобрать разбросанное у склада", ["sweep", "r=12"],
                       night=True, quiet=True, done=lambda r, c, msg: r.set_flag("store-sweep", time.time()),
                       fail=lambda r, c, msg: r.set_flag("store-sweep", time.time()))


def stored(ctx, rx):
    """How many of the things matching rx lie in the village's stores, by the mod's census (None when it does not know)."""
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return None
        area = ("village-%s" % ctx.vid) if ctx.v else "base"
        rx = re.compile(rx) if isinstance(rx, str) else rx
        n = sum(h["n"] for h in stocks.holdings(ctx.data)
                if h["kind"] == "store" and h.get("area") == area and rx.search(h["code"].split(":")[-1]))
        # The logs on the stack by the store are the village's too (woodstack.py, e282): not felled for again.
        import woodstack
        if ctx.v:
            n += woodstack.counted(ctx, rx)         # (every stack, of its wood: 27.10)
        return n
    except Exception:       # noqa: BLE001
        return None


def stored_code(ctx, rx):
    """The code matching rx the village's stores hold most of and how many, by the census; (None, 0) when there is none
    or the census does not know."""
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return None, 0
        area = ("village-%s" % ctx.vid) if ctx.v else "base"
        rx = re.compile(rx) if isinstance(rx, str) else rx
        by = {}
        for h in stocks.holdings(ctx.data):
            code = h["code"].split(":")[-1]
            if h["kind"] == "store" and h.get("area") == area and rx.search(code):
                by[code] = by.get(code, 0) + h["n"]
        return max(by.items(), key=lambda kv: kv[1]) if by else (None, 0)
    except Exception:       # noqa: BLE001
        return None, 0


def stored_food(ctx):
    """Food lying in the village's stores, by the mod's census (0 when it does not know)."""
    return stored(ctx, FOOD) or 0


def store_room(ctx):
    """Free places in the village's stores that take any thing — chests, vessels, baskets, and crates still empty (a
    crate keeps one kind: 12.10 the village counted 120 free places, 107 of them in crates of stones and logs, while
    every chest was full, and no basket was woven); None when the census does not know."""
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return None
        key = ("village-%s" % ctx.vid) if ctx.v else "base"
        area = next((a for a in c.get("areas") or [] if a.get("key") == key), None)
        if area is None:
            return None
        general, _total, empty = stocks.room(area, ctx.data)
        # A vessel keeps food (13.10): its free places are no room for logs, rot or racks (14.10 the village «had» 48 free
        # places — vessels of food, an empty chest in the bath-house, a chest in a ruin — and no crate was made); stocks.room
        # leaves them out itself since 26.10 (stocks.food_room).
        return max(0, general) + empty
    except Exception:       # noqa: BLE001
        return None


SORT_EVERY = 600                # the stores' order looked at every 10 minutes (one move a deed, the next soon after)
SORTABLE = ("chest", "trunk", "labeledchest", "storagevessel", "stationarybasket")
# How a move reads to the resident. «свой ящик» (the key sort_move and crate_wanted go by) was read as «into MY OWN box»:
# 19.11 Proba e242 a resident took the village's ordered copper and soil for «moved to the wrong box» and stopped the
# order, while every move was right (copper into the crate that already held copper, soil into the soil crate).
ORDER_WHY = {"свой ящик": "общий ящик деревни, где такое уже лежит (не твой личный)"}


def stack_of(code):
    """A stack's size in a store's place (stocks.stack_of: logs and ropes 16, firewood 32, tools and pots 1, the rest 64)."""
    import stocks
    return stocks.stack_of(code)


def stays(code):
    """What the order of the stores leaves where it lies: food of any kind and seeds (the cellar's and the kitchen's
    vessels keep it fresh; 14.10 spelt was carried out of the rock cellar to a crate, from a cellar with no way in). Nor
    rot: it goes to the compost (compost.py), not into a crate of its own."""
    import stocks
    return bool(FOOD.search(code)) or stocks.group_of(code) == "еда" or code.startswith("seeds-") or code == "rot"


def sort_move(area, foreign=lambda pos: False, sealed=(), avoid=()):
    """The next move of the stores' order: (code, from, how many, to, why) or None. A crate keeps one kind.
    1. What lies in a chest, vessel or basket and has a crate of its own with room goes there (the most first).
    2. Else the kind taking most places of the chests — a stack or more, its own crates full or none — into an empty
       crate (14.10: 96 pine logs in the chests, their crate with two places left).
    3. No empty crate: a crate holding a little of one kind (a stack or less: 3 ropes, 5 rollers) is emptied into a chest
       with room, and the crate is free for a kind that needs it.
    Food and seeds stay where they lie; nobody's own chest is touched; nor a store the routine could not reach lately
    (avoid)."""
    avoid = {tuple(p[:3]) for p in avoid}
    crates, empty, small = {}, [], []
    for s in area.get("stores") or []:
        pos = s.get("pos")
        if s.get("kind") != "crate" or not pos or foreign(pos) or tuple(pos[:3]) in avoid:
            continue
        items = s.get("items") or {}
        if not items:
            empty.append(pos)
        elif len(items) == 1:
            code, n = next(iter(items.items()))
            c = code.split(":")[-1]
            if int(s.get("free") or 0) > 0:
                crates.setdefault(c, pos)
            if int(n) <= stack_of(c) and int(s.get("free") or 0) >= int(s.get("slots") or 0) - 1 and not stays(c):
                small.append((int(n), c, list(pos[:3])))
    general = [s for s in area.get("stores") or [] if s.get("kind") in SORTABLE and s.get("pos") and not foreign(s["pos"])
               and tuple(s["pos"][:3]) not in sealed and tuple(s["pos"][:3]) not in avoid]
    best = None
    for s in general:
        for code, n in (s.get("items") or {}).items():
            c = code.split(":")[-1]
            if c in crates and not stays(c) and (best is None or n > best[2]):
                best = (c, list(s["pos"][:3]), int(n), list(crates[c][:3]), "свой ящик")
    if best:
        return best
    totals = {}
    for s in general:
        for code, n in (s.get("items") or {}).items():
            c = code.split(":")[-1]
            if not stays(c) and not TOOLS.match(c) and c not in crates:
                totals[c] = totals.get(c, 0) + int(n)
    bulky = [(-(-n // stack_of(c)), n, c) for c, n in totals.items() if n >= stack_of(c) and stack_of(c) > 1]
    if not bulky:
        return None
    _places, _n, c = max(bulky)
    if empty:
        src = max((s for s in general if any(k.split(":")[-1] == c for k in s.get("items") or {})),
                  key=lambda s: sum(int(v) for k, v in s["items"].items() if k.split(":")[-1] == c))
        have = sum(int(v) for k, v in src["items"].items() if k.split(":")[-1] == c)
        return (c, list(src["pos"][:3]), have, list(empty[0][:3]), "пустой ящик — под этот вид")
    # No empty crate for it: a crate of a little is emptied into a chest (not a vessel: they keep food) with room.
    for n, code, pos in sorted(small):
        # The chest nearest that crate (14.10: the first chest with room in the census was 30 m off at y 113, out of
        # sight from anywhere — «no place to stand where I see the chest», three ropes left in the bag).
        dst = min((s for s in general if s.get("kind") != "storagevessel" and int(s.get("free") or 0) > 0),
                  key=lambda s: math.dist(s["pos"][:3], pos[:3]), default=None)
        if dst:
            return (code, pos, n, list(dst["pos"][:3]), "мелочь из ящика в сундук — ящик освободится для %s" % c)
    return None


def compact_target(area, foreign=lambda pos: False, sealed=(), avoid=(), done=()):
    """A store worth laying its part stacks together in: at least two places more taken than its things need in whole
    stacks (by the census and stocks.stack_of), the most to gain first; None. Not nobody's own, sealed or out of reach,
    nor one compacted lately with nothing gained (done)."""
    import stocks
    avoid = {tuple(p[:3]) for p in avoid} | {tuple(p[:3]) for p in done}
    best = None
    for s in area.get("stores") or []:
        pos = s.get("pos")
        if s.get("kind") not in SORTABLE + ("crate",) or not pos or foreign(pos) or tuple(pos[:3]) in sealed or tuple(pos[:3]) in avoid:
            continue
        used = int(s.get("slots") or 0) - int(s.get("free") or 0)
        gain = used - stocks.places_needed(s.get("items") or {})
        if gain >= 2 and (best is None or gain > best[0]):
            best = (gain, list(pos[:3]))
    return best[1] if best else None


CRATE_EVERY = 3600              # at most a crate an hour
CRATE_SOON = 600                # a kind waits for a crate of its own (crate_wanted): one every ten minutes
CRATE_ROOM = 12                 # fewer places than this take a new thing: a crate more


def crate_wanted(area):
    """A kind in the chests that needs a crate of its own and has none with room, while no crate stands empty (14.10: 96
    pine logs, 103 rot, 58 racks, 39 ladders in full chests; the crates all taken): its code, or None."""
    if not area:
        return None
    if any(s.get("kind") == "crate" and not s.get("items") for s in area.get("stores") or []):
        return None
    move = sort_move(area)
    if move and move[4] == "свой ящик":
        return None                             # its own crate still has room: the order carries it there first
    totals, roomy = {}, set()
    for s in area.get("stores") or []:
        items = s.get("items") or {}
        if s.get("kind") == "crate":
            if len(items) == 1 and int(s.get("free") or 0) > 0:
                roomy.add(next(iter(items)).split(":")[-1])
            continue
        if s.get("kind") not in SORTABLE:
            continue
        for code, n in items.items():
            c = code.split(":")[-1]
            if not stays(c) and not TOOLS.match(c) and stack_of(c) > 1:
                totals[c] = totals.get(c, 0) + int(n)
    need = [(-(-n // stack_of(c)), c) for c, n in totals.items() if c not in roomy and n >= stack_of(c)]
    return max(need)[1] if need else None


def crate_cells(area, bad=()):
    """Cells for a new crate by the crates that stand (the storehouse's wall of crates first: beside one, then on top of
    one), not where a store stands; nearest the crates' middle first."""
    crates = [tuple(s["pos"][:3]) for s in (area or {}).get("stores") or [] if s.get("kind") == "crate" and s.get("pos")]
    if not crates:
        return []
    taken = {tuple(s["pos"][:3]) for s in area.get("stores") or [] if s.get("pos")}
    mx = sum(c[0] for c in crates) / len(crates)
    mz = sum(c[2] for c in crates) / len(crates)
    cells = set()
    for x, y, z in crates:
        for dx, dy, dz in ((0, 0, 1), (0, 0, -1), (1, 0, 0), (-1, 0, 0), (0, 1, 0)):
            c = (x + dx, y + dy, z + dz)
            if c not in taken and list(c) not in [list(b) for b in bad] and y + dy <= max(cc[1] for cc in crates) + 1:
                cells.add(c)
    return sorted(cells, key=lambda c: (c[1] > min(cc[1] for cc in crates) + 2, abs(c[0] - mx) + abs(c[2] - mz), c[1]))


def crate_work(ctx, rt):
    """A crate more when the village's stores take no new thing (12.10: every chest full, the crates only for their own
    stones and logs, and the gravel, rot, racks had nowhere to go): two logs sawn into 24 planks, 16 of one wood and a saw
    make a crate (the game's recipe), set with the storehouse's crates and written on the board as its store — the next
    kind without a crate gets it (store_order)."""
    if getattr(ctx, "vid", None) is None or not hasattr(rt, "flag"):
        return                                  # (not a villager, or a test's bare context)
    import stocks
    try:
        wanted = crate_wanted(stocks.area(ctx.data, "village-%s" % ctx.vid))
    except Exception:       # noqa: BLE001
        wanted = None
    if time.time() - (rt.flag("crate-at") or 0) < (CRATE_SOON if wanted else CRATE_EVERY):
        return
    room = store_room(ctx)
    import minework
    stone_requests = minework.crate_requests(ctx)
    if room is None or (room >= CRATE_ROOM and not stone_requests and not wanted) or not ctx.has("saw"):
        return
    if ctx.count(r"^crate"):
        bad = rt.flag("crate-bad") or []
        cells = crate_cells(stocks.area(ctx.data, "village-%s" % ctx.vid), bad)
        if not cells:
            # No crate stands to set it by (or all its cells are taken): a store of the bag goes by the store like any other —
            # a free cell on real ground, the next on a refusal (storeput.py; 13.11 «Проба» e50: a crate crafted, `build
            # what=crate` at y of the ground itself and on a mold, twice, the bag 100 % full with it in it)
            import storeput
            if storeput.carried(ctx, r"^crate$"):
                yield from storeput.deeds(ctx, rt, "ящик")
                return
            rt.set_flag("crate-at", time.time())
            return
        cell = list(cells[0])

        def placed(r, c, msg, cell=cell):
            village.add_store(c.data, c.id, c.name(c.id), cell, "разное: склад-дом", kind="crate")
            if stone_requests:
                village.settle_want(c.data, stone_requests[0]["id"], 1, by=c.name(c.id), giver=c.id,
                                    receipt="crate-put:" + ",".join(map(str, cell)))
            r.set_flag("crate-at", time.time())
            village.diary_add(c.data, c.id, "сколотил ещё ящик для склада (%s)" % " ".join(map(str, cell)))

        def refused(r, c, msg, cell=cell):
            r.set_flag("crate-bad", ((r.flag("crate-bad") or []) + [cell])[-24:])
        yield Deed("crate-put", "поставить новый ящик к складу", ["build", "what=crate", "cells=[[%d,%d,%d]]" % tuple(cell)],
                   ok=r"placed [1-9]", done=placed, fail=refused)
        return
    if not crate_room(ctx, rt, stocks.area(ctx.data, "village-%s" % ctx.vid)):
        rt.set_flag("crate-at", time.time())        # nowhere to set it: not crafted first (e50)
        return
    made = list(crate_making(ctx, rt))
    if made:
        yield from made
        return
    rt.set_flag("crate-at", time.time())


def crate_room(ctx, rt, area):
    """Whether a crate made now has a cell: by the crates that stand, else by the village's store (storeput.cells)."""
    if crate_cells(area, rt.flag("crate-bad") or []):
        return True
    try:
        import storeput
        anchor = storeput.anchor_of(ctx)
        pos = ctx.pos()
        y = anchor[1] if anchor and anchor[1] is not None else (math.floor(pos[1]) if pos else None)
        return bool(anchor and storeput.cells(ctx, anchor, y))
    except Exception:      # noqa: BLE001
        return True                                  # (not known: as before)


def crate_making(ctx, rt):
    """The next step toward one more crate (the game's recipe: 16 planks of one wood and a saw): the crate, else the planks
    sawn, else the logs for them from the stores; nothing when none of it is at hand."""
    woods = {}
    for code, n in ctx.bag():
        m = re.match(r"^plank-(\w+)$", code)
        if m:
            woods[m.group(1)] = woods.get(m.group(1), 0) + n
    wood = next((w for w, n in sorted(woods.items(), key=lambda kv: -kv[1]) if n >= 16 and w != "aged"), None)
    if wood:
        yield Deed("crate-make", "сколотить ящик для склада (16 досок %s)" % wood, ["craft", "what=crate", "n=1"],
                   ok=r"crafted [1-9] crate", fail=lambda r, c, msg: r.set_flag("crate-at", time.time()))
        return
    mine = ctx.wood()
    if ctx.count(r"^log-placed-%s-ud$" % mine) >= 2:
        yield Deed("crate-planks", "напилить досок на ящик", ["craft", "what=plank-" + mine, "n=2"], ok=r"crafted [1-9]",
                   fail=lambda r, c, msg: r.set_flag("crate-at", time.time()))
        return
    d = from_store(ctx, "log-placed-%s-ud" % mine, 2)
    if d:
        yield d


def store_order(ctx, rt):
    """Each kind into its own crate (12.10: «деревенские не отсортировали свои склады совсем, там всё забито и
    им банально некуда складывать»: the 132 places of the chests, jars and basket were full — stones, logs, gravel, rot —
    while the crates of the same stones and logs had 107 free). One move a deed — a bag's worth taken from the chest and
    put into the crate (seq) — the next one soon after; done by whoever is free (claim), the steward first."""
    # 14.10 the gate «ten places of the bag at most» kept everyone out (bags of 14–26 places taken: their things had no
    # room in the stores, and the stores were not sorted because the bags were full). Two free places will do: the move
    # carries what fits.
    if getattr(ctx, "vid", None) is None or not hasattr(rt, "flag") or 16 - ctx.used() < 2:
        return                                  # (not a villager, or a test's bare context; a full bag sorts nothing)
    now_asked = sort_asked(ctx)
    if time.time() - (rt.flag("sort-at") or 0) < SORT_EVERY and not now_asked:
        return
    try:
        import stocks
        import homes
        a = stocks.area(ctx.data, "village-%s" % ctx.vid)
    except Exception:       # noqa: BLE001
        return
    if not a or time.time() - (a.get("t") or 0) > 300:
        return
    sealed = {tuple(s["pos"][:3]) for s in ctx.view["stores"] if s.get("seal") and s.get("pos")}
    # Stores the order could not reach lately (14.10 the rock cellar's vessels: «no path», three times every ten minutes).
    avoid = [list(map(int, k.split(","))) for k, until in (rt.flag("sort-avoid") or {}).items() if until > time.time()]
    move = sort_move(a, lambda pos: homes.foreign(ctx, pos), sealed, avoid)

    def unreachable(r, c, msg, pos):
        if re.search(r"no path|could not get to|cannot reach|not reach|stuck on the way|no place to stand", msg or ""):
            bad = {k: v for k, v in (r.flag("sort-avoid") or {}).items() if v > time.time()}
            bad[",".join(map(str, pos[:3]))] = time.time() + 6 * 3600
            r.set_flag("sort-avoid", bad)
        r.set_flag("sort-at", time.time())

    if not move:
        # Nothing to carry: the part stacks of a chest laid together (14.10 a trunk of 36 places held what fits in 31).
        done = [list(map(int, k.split(","))) for k, until in (rt.flag("compact-done") or {}).items() if until > time.time()]
        pos = compact_target(a, lambda p: homes.foreign(ctx, p), sealed, avoid, done)
        if not pos:
            rt.set_flag("sort-at", time.time())
            sort_asked(ctx, clear=True)
            return

        def compacted(r, c, msg, pos=pos):
            kept = {k: v for k, v in (r.flag("compact-done") or {}).items() if v > time.time()}
            kept[",".join(map(str, pos))] = time.time() + (6 * 3600 if re.search(r"compact: 0 places", msg or "") else 1800)
            r.set_flag("compact-done", kept)
            r.set_flag("sort-at", time.time() - SORT_EVERY + 30)

        yield Deed("store-compact", "порядок на складе: сложить стопки в %s" % " ".join(map(str, pos)),
                   ["compact", "x=%d" % pos[0], "y=%d" % pos[1], "z=%d" % pos[2]], ok=r"compact:", claim=True, quiet=True, night=True,
                   done=compacted, fail=lambda r, c, msg, pos=pos: unreachable(r, c, msg, pos))
        return
    code, src, n, dst, why = move
    k = min(n, max(1, 16 - ctx.used() - 1) * stack_of(code))
    steps = [{"do": "take", "what": "=" + code, "n": k, "pos": src}, {"do": "store", "what": "=" + code, "n": k, "pos": dst}]

    def moved(r, c, msg):
        r.set_flag("sort-at", time.time() - SORT_EVERY + 30)      # the next move half a minute on

    yield Deed("store-order", "порядок на складе: %s → %s %s" % (code, ORDER_WHY.get(why, why), " ".join(map(str, dst))),
               ["seq", "steps=" + json.dumps(steps, ensure_ascii=False, separators=(",", ":")),
                "label=порядок на складе: %s" % code],
               ok=r"store: put [1-9]", claim=True, quiet=True, night=True, done=moved,
               # The store that failed is the one left out (a failed put after the take: the destination — not the source
               # crate, emptied by then and wanted for the next kind).
               fail=lambda r, c, msg, src=src, dst=dst: unreachable(r, c, msg, dst if re.search(r"2\.store: FAILED", msg or "") else src))


def sort_asked(ctx, clear=False):
    """A resident asked for the stores' order now (`склады разобрать`: the file claudebots/N/brain/sort-now, an hour)."""
    path = os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "sort-now")
    try:
        if clear:
            if os.path.exists(path):
                os.remove(path)
            return False
        return os.path.exists(path) and time.time() - os.path.getmtime(path) < 3600
    except OSError:
        return False


# Stocks the village keeps for its next buildings (thatch roofs: hay; log houses: logs; paths, kilns: stone, clay).
STOCK = {"logs": 200, "hay": 128}


def steward_grass_target(stage):
    """One carried working supply for both refill and unloading."""
    return 64 if stage >= 4 else 96 if stage >= 2 else 40


def grass_keep(ctx):
    """Dry grass the steward's own routine keeps in the bag (stock_up's reserve: it gathers up to it and stores what is
    over), 0 for the others. The village board's tidy-up (commonboard.carry_home) leaves this much too: 12.11 «Проба» e33
    Лука took dry grass from the store ×9 and put it back ×4 in two hours — the board carried all over 10 to the store
    (21:53:56 «на склад: drygrass ×86») and the steward's supply took it back seven seconds later."""
    try:
        if ctx.kind() != "S":
            return 0
        import sales
        return max(steward_grass_target(ctx.stage()), construction_need(ctx).get("drygrass", 0)) + sales.keep(ctx, "drygrass")
    except Exception:      # noqa: BLE001 — no village view: nothing kept over the board's own
        return 0


WORK_GRASS = 16             # dry grass the steward keeps at hand (a firestarter, torches, a kiln's 10)
BALES_AHEAD = 40            # bales in the village's stores enough for the roofs ahead (a hut takes some twenty)
VILLAGE_GRASS = 480         # dry grass in all its forms (8 to a bale) the village keeps; mowing for the store below it


def stock_up(ctx, rt, kind):
    """Standing work when the role and the common work have nothing (10.10 21:19 all three stood idle; the player:
    «если не хватает ресурсов, их нужно добывать»): the carpenter fells trees for the store, the steward mows for the
    roofs, the crafter picks up the copper the residents saw lying round the village."""
    if kind == "C" and ctx.has("axe"):
        # Firewood the neighbours asked for (roasting takes 13, a kiln 4–8): split from the carpenter's logs, given by
        # gives() (11.10 Ждана's roast failed on 9 of 13 while the carpenter felled trees for the store).
        asked = sum(int(w["n"]) for w in ctx.view["wants"] if w["item"] == "firewood" and w["for"] != ctx.id)
        if asked > ctx.count(r"^firewood$"):
            d = gather_land(ctx, "firewood", asked)
            if d:
                yield d
        n = stored(ctx, r"^log-placed-")
        if n is not None:
            # Its own load counts (18.10 e273: Твердислав felled for the store with 61 logs in the bag — the hut he was
            # to finish set aside, the store's three baskets full).
            n += ctx.count(r"^log-placed-")
        import woodcutter
        if woodcutter.nowhere_to_put(ctx, rt):
            import woodstack
            yield from woodstack.put_deeds(ctx, rt, keep=woodstack.CARPENTER_KEEP)     # the rest onto the stack (e282)
        elif n is not None and n < STOCK["logs"]:
            d = woodcut(ctx, ctx.wood())
            if d:
                yield d
    elif kind == "S" and (ctx.has("knife") or ctx.has("scythe")):
        n = stored(ctx, r"^(drygrass|hay-normal)")
        if n is None:
            return
        carried = ctx.count(r"^drygrass$")
        spare = max(0, carried - grass_keep(ctx))
        # Collected grass must reach the store; otherwise its low census keeps
        # sending a worker with hundreds of grass back to an already mown meadow.
        if spare and ctx.view["stores"]:
            if rt.flag("nostore-drygrass", 0) <= time.time():
                yield Deed("stock-hay", "сложить заготовленную траву на склад",
                           ["putaway", "drygrass", "n=%d" % min(64, spare)], night=True, ok=r"put [1-9]",
                           fail=lambda r, c, msg: store_full(r, c, msg, "drygrass"))
            return
        if n + spare < STOCK["hay"]:
            d = hay_deed(ctx)
            if d:
                yield d
    elif kind == "M" and (copper_goal(ctx) or copper_todo(ctx)):
        yield from copper_finds(ctx, rt)        # (only for a village whose goal or board wants copper, 12.11)
    # What the resident (its agent) chose to keep made ahead (reserve.py, `bot.py впрок`): last of all.
    import reserve
    yield from reserve.deeds(ctx, rt)
