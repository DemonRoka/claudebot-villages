"""Part of routine.py (stage Д3, 28.11): the carpenter: cellars, huts' upkeep, wattle, chests, storehouse, trunks, projects, rock cellars.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


def carpenter(ctx, rt, stage):
    import roadwork
    yield from roadwork.plan(ctx, rt)
    if not ctx.has("axe"):
        if ctx.count(r"^stick$") < 8:
            yield gather(ctx, "stick", 8)
        if stage <= 1:
            return                          # the crafter's axe comes first
        # His axe broke (11.10 felling a pine, the crafter 200 m off scouting for copper, the carpenter stood idle): a new
        # stone one he knaps himself, as any player would; flint from the store, else from the ground.
        if not ctx.count(r"^axehead-") and not ctx.count(r"^flint$"):
            d = from_store(ctx, "flint", 2) or want_once(ctx, "flint", 2, "сколоть топор") or gather_land(ctx, "flint", 2)
            if d:
                yield d
            return
        yield Deed("tool-axe", "сделать себе новый каменный топор", ["tool", "axe"], ok=r"crafted [1-9] axe")
        return
    wood = ctx.wood()
    # The village's style is not written here any more (12.11: «Срубы» of logs:<ctx.wood()> under thatch went on the
    # board before the elder or the builder chose the wood — pine by default — and the wood counted as chosen): the
    # code makes it of what lies round the village (stylework.first, land_look_deed).
    logs = ctx.count(r"^log-placed-%s" % wood)
    if stage <= 2:
        if logs < 16:
            yield gather(ctx, "log-placed-" + wood, 16)
        if ctx.count(r"^firewood$") < 6 and logs >= 2:
            yield gather(ctx, "firewood", 6)
        if stage == 2 and logs < 40:
            yield gather(ctx, "log-placed-" + wood, 40)
        return
    yield from crate_work(ctx, rt)              # a crate more when the stores take no new thing (12.10)
    if stage >= 4:
        import signwork
        yield from signwork.plan(ctx, rt)
    urgent = priority_sitework(ctx, rt) if stage >= 4 else None
    if urgent:
        import sitework
        site_deeds = list(sitework.plan(ctx, rt, urgent))
        if site_deeds:
            yield from site_deeds
            return
        # A delegated phase has no work for this body until its neighbour finishes.
        # Keep the saved priority, but let ordinary carpentry use that waiting time.
    import roofbill
    yield from roofbill.plan(ctx, rt)
    # Huts taken down are forgotten (built anew below); huts begun and left short first, then one for every resident
    # without a home, the carpenter's own first.
    gone = list(gone_huts(ctx, rt))
    if gone:
        yield from gone
        return
    # An urgent fence of the board (prio 1: the elder's garden against hares) before the building that waits (12.11 e16).
    yield from fence_work(ctx, rt, wood, urgent=True)
    # A building begun comes first; while it waits for something (its deed set aside: no hay for the roof) the
    # carpenter does other work, not hanging on one queue (the player, 10.10 20:17) — but begins no second building.
    unfinished = list(finish_huts(ctx, rt))
    yield from unfinished
    begun = {t for t, rec in (rt.st.get("huts") or {}).items() if not rec.get("complete")}
    homeless = [r for r in ctx.residents() if not ctx.home(r) and str(r) not in begun]
    homeless.sort(key=lambda r: (r != ctx.id, r))
    if soul_mode(rt):
        homeless = []           # where and how to live is each soul's own (`занятие дом`), not one hut each by turns
    fencing = fence_target(ctx, (rt.st.get("hut") or {}).get("for"))
    if begun or unfinished or fencing:
        pass                    # (a fence being drawn keeps the draft slot: no hut drawn over it)
    elif homeless:
        yield from hut(ctx, rt, homeless[0], wood)
    elif stage >= 3 and not ctx.done("storehouse") and "storehouse" not in (rt.st.get("huts") or {}):
        yield from hut(ctx, rt, "storehouse", wood)
    if begun or unfinished or homeless or stage < 4 or not ctx.done("storehouse"):
        # The other fences in the waiting time (the board's projects below go only at stage 4 with nothing begun).
        yield from fence_work(ctx, rt, wood, urgent=False)
    if stage >= 4 and begun and not homeless:
        import carpentry_tasks
        # Main construction deeds were yielded first; only their waiting time is available here.
        yield from carpentry_tasks.plan(ctx, rt)
    if stage >= 3:
        yield from missing_doors(ctx, rt)
        yield from chests(ctx, rt)
        yield from storehouse_fill(ctx, rt)
    if stage >= 4:
        yield from charcoal_pit(ctx, rt)        # charcoal the crafter asked for (copper is smelted on it)
    if stage >= 4:
        yield from cellar_work(ctx, rt)
    if stage >= 4 and not ctx.done("signpost"):
        c = ctx.center()
        if not rt.flag("signpost-go"):
            yield Deed("signpost", "к центру: указатель", ["goto", "x=%d" % (c[0] + 1), "z=%d" % (c[1] - 2), "near=1.5"],
                       done=lambda r, c2, msg: r.set_flag("signpost-go", True))
        elif ctx.count(r"^plank-") < 1:
            # A signpost takes a plank (a saw in the stone age): from the store (the player's planks), else it waits
            # quietly (10.10 it failed to craft every half hour without one).
            d = from_store(ctx, "plank", 2)
            if d:
                yield d
        elif ctx.count(r"^stick$") < 2:
            d = gather(ctx, "stick", 4)         # and two sticks (10.10 20:28: the plank came, the sticks did not)
            if d:
                yield d
        else:
            yield Deed("signpost-put", "поставить указатель", ["signpost"], quiet=True,
                       done=lambda r, c2, msg: village.set_done(c2.data, c2.vid, "signpost", True, c2.name(c2.id), "указатель у центра"))
    # The board's projects (buildings the village asked for, his own ideas among them), once nothing else is begun.
    if stage >= 4 and not begun and not unfinished and not homeless and ctx.done("storehouse"):
        yield from project_fill(ctx, rt)
        yield from old_cellar_work(ctx, rt)
        if not soul_mode(rt):               # buildings the residents decide on (village project add), not GROWTH's chain
            yield from growth(ctx, rt)
            yield from yard_projects(ctx, rt)
        yield from projects_work(ctx, rt, wood)
        if ctx.who("W") is None:
            yield from woodshed_stock(ctx, rt)          # (the woodcutter's, when there is one)
        yield from carpenter_learn(ctx, rt)
        if ctx.who("W") is None:
            yield from resin_stock(ctx, rt)
    if logs < 24:
        yield gather(ctx, "log-placed-" + wood, 24)


HUT_DONE = r"^(?![\s\S]*(?:\d+ left|stopped:|; (?:door|bed): (?!placed\b|already\b)))"
# A home includes its door and bed; Housing reports their failure as notes, even when every wall/roof cell was placed.


# ---- the village's cellar (cellar.py): dug by the carpenter near the store, lined with cobblestone, vessels inside ----

CELLAR_WALL = "mudbrick-dark"     # what lines it: stones are few round the village, clay and dry grass are not
# Where the cellar's room may go, from the village's first store: (dx, dz of the room's corner, the doorway's side).
def _cellar_spots():
    """Room corners round the store, nearer first, each with its doorway turned towards the store."""
    out = []
    for r in (5, 8, 11, 14, 18, 22):
        for k in range(8):
            a = math.radians(45 * k)
            dx, dz = int(round(r * math.cos(a))) - 1, int(round(r * math.sin(a))) - 1     # the room's middle at that point
            side = ("west" if math.cos(a) > 0.5 else "east" if math.cos(a) < -0.5 else "north" if math.sin(a) > 0 else "south")
            out.append((dx, dz, side))
    return out


CELLAR_SPOTS = _cellar_spots()


def near_paths(ctx, x0, z0):
    """Whether a cellar's room with its walls would lie on a path from the plaza to a hut (a path on the roof leaks)."""
    c = ctx.center()
    for r in ctx.residents():
        h = ctx.home(r)
        if not h:
            continue
        ax, az, bx, bz = c[0], c[1], h[0], h[-1]
        L = math.hypot(bx - ax, bz - az) or 1
        for i in range(-1, 4):
            for j in range(-1, 4):
                px, pz = x0 + i, z0 + j
                t = max(0, min(1, ((px - ax) * (bx - ax) + (pz - az) * (bz - az)) / (L * L)))
                if math.hypot(px - (ax + t * (bx - ax)), pz - (az + t * (bz - az))) < 2.5:
                    return True
    return False


def on_piles(ctx, x0, z0):
    """Whether a cellar's room with its walls would lie on the village's woodpile, a yard of piles or a log stack: a pile on the
    ground over a wall's top is a «loose groundstorage» the lining cannot be laid under (15.11 «Проба» Путята: three piles of
    sticks over the cells, «placed 12 of 52, 6 left», the lining never finished)."""
    room = [x0 - 2, z0 - 2, x0 + 5, z0 + 5]
    boxes = []
    try:
        import woodpile
        import yard
        boxes += [woodpile.box(rec) for _k, rec in woodpile.records(ctx)] + [yard.box(rec) for _k, rec in yard.records(ctx)]
    except Exception:      # noqa: BLE001
        pass
    try:
        import woodstack
        boxes += woodstack.boxes(ctx)
    except Exception:      # noqa: BLE001
        pass
    return any(not (room[2] < b[0] or b[2] < room[0] or room[3] < b[1] or b[3] < room[1]) for b in boxes)


def on_layout(ctx, x0, z0, side):
    """Whether a cellar there (its room, walls and steps: cellar.scan_box) would lie on a street or a plot of the village
    architect's layout (layout.json). 26.11.2026 «Проба», village 1: the cellar was dug on the main street 45 seconds
    before the layout was saved; five store drawings in a row failed «street_through_building» and the street's road
    orders stood refused by the game («road intersects building»)."""
    import cellar
    try:
        import village_architect as va
        lay = va.layout(ctx.data, ctx.vid) or {}
    except Exception:      # noqa: BLE001 — no layout to read: as before
        return False
    b = cellar.scan_box(x0, 0, z0, side)
    box = [b[0], b[2], b[3], b[5]]
    for p in lay.get("plots") or []:
        q = p.get("box") if isinstance(p, dict) else None
        if isinstance(q, list) and len(q) == 4 and not (box[2] < q[0] or q[2] < box[0] or box[3] < q[1] or q[3] < box[1]):
            return True
    try:
        hit = va.check_layout({}, {"streets": [s for s in lay.get("streets") or [] if isinstance(s, dict)]},
                              [{"name": "погреб", "box": box}])
    except Exception:      # noqa: BLE001
        return False
    return bool(hit)


def fix_plan_soil(ctx, name, soil):
    """The cellar plan's soil cells (rim and roof) made of the soil the carpenter carries."""
    import cellar
    path = os.path.join(cellar.plans_dir(ctx.data, ctx.id), name + ".json")
    plan = ctl.read_json(path)
    if not plan:
        return
    changed = False
    for c in plan.get("cells") or []:
        if len(c) > 3 and c[3].startswith("soil-") and c[3] != soil:
            c[3] = soil
            changed = True
    if changed:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)


def cellar_work(ctx, rt):
    """The village's cellar, step by step (the board's done "cellar" keeps where it is and how far it got): a place by
    the store read off a scan (flat soil, no gravel or sand that would fall, one chunk, off the paths), the plan
    written, a shovel got, the steps, doorway and room dug, cobblestone made (8 stones and a clay make 2: from the
    store), the walls and floor lined; then the vessels go in (vessels()) and the doorway is shut with stone."""
    import cellar
    cel = ctx.done("cellar")
    if isinstance(cel, dict) and cel.get("state") == "sealed":
        return
    if not ctx.view["stores"]:
        return
    s0 = ctx.view["stores"][0]["pos"]
    if not isinstance(cel, dict):
        if rt.flag("cellar-spots") != len(CELLAR_SPOTS):     # a new list of places: tried from the start
            rt.set_flag("cellar-spots", len(CELLAR_SPOTS))
            rt.set_flag("cellar-try", 0)
            rt.set_flag("cellar-asked", None)
        k = rt.flag("cellar-try", 0)
        while k < len(CELLAR_SPOTS):
            dx, dz, side = CELLAR_SPOTS[k]
            x0, z0 = s0[0] + dx, s0[2] + dz
            if (cellar.one_chunk(x0, s0[1], z0) and not near_paths(ctx, x0, z0) and not on_piles(ctx, x0, z0)
                    and not on_layout(ctx, x0, z0, side)):
                break
            k += 1
        if k >= len(CELLAR_SPOTS):
            if rt.flag("cellar-asked") != 1:
                rt.set_flag("cellar-asked", 1)
                rt.ask(None, "места под погреб у склада не нашлось (ровная земля без гравия, не на дорожке). Место выбираешь ты, "
                             "не староста: `construct cellar near=x,z foundation=cobble:<порода>` сам ищет ровное место у точки "
                             "(вокруг склада и в 24–40 м от центра деревни — по очереди: возьми точку подальше), чертит и "
                             "проверяет материалы; что там — `around`, `scout x,z`. Или отложи (routine skip cellar 240).")
            return
        rt.set_flag("cellar-try", k)
        box = cellar.scan_box(x0, s0[1], z0, side)

        def scanned(r, c2, msg, x0=x0, z0=z0, side=side, k=k):
            cells = cellar.parse_scan(msg)
            ok, g, keep, why, depth = cellar.check_site(cells or {}, x0, z0, side)
            if not ok:
                r.set_flag("cellar-try", k + 1)
                raise RuntimeError("место под погреб не годится: %s" % why)
            plan = cellar.make_plan(x0, g, z0, side, wall=CELLAR_WALL, name="cellar-1", keep=keep, depth=depth)
            d = cellar.plans_dir(c2.data, c2.id)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "cellar-1.json"), "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=1)
            village.set_done(c2.data, c2.vid, "cellar", {"state": "dig", "plan": "cellar-1", "by": c2.id, "at": [x0, g, z0],
                                                          "side": side, "inside": plan["inside"], "seal": plan["seal"],
                                                          "outside": plan["outside"], "bricks": plan["materials"][CELLAR_WALL]},
                             c2.name(c2.id), "погреб: место у склада (%d %d %d), копаем" % (x0, g, z0))
        yield Deed("cellar-scan-%d" % k, "место под погреб", ["scan", "box=%d,%d,%d,%d,%d,%d" % tuple(box)], done=scanned)
        return
    if cel.get("by") != ctx.id:
        return
    state, plan = cel.get("state"), cel.get("plan", "cellar-1")

    def to(state2, text=None):
        return lambda r, c2, msg: village.set_done(c2.data, c2.vid, "cellar", dict(cel, state=state2, t=round(time.time())),
                                                   c2.name(c2.id), text)
    if state == "dig":
        if not ctx.has("shovel"):
            return                          # the crafter makes one (TOOL_PLAN)
        yield Deed("cellar-dig", "копать погреб", ["dig", "plan=" + plan], ok=r"dug \d+ of \d+",
                   done=lambda r, c2, msg: to("line", "погреб выкопан, обкладываем кирпичом")(r, c2, msg)
                   if not re.search(r"\d+ left", msg or "") else None)
        return
    if state == "line":
        # Mud bricks: 8 dry grass, 4 clay and a soil make 4 (clay from the store, the grass from the steward).
        short = cellar_bricks(cel) - ctx.count(r"^" + re.escape(CELLAR_WALL))
        if short > 0:
            crafts = min((short + 3) // 4, ctx.count(r"^drygrass$") // 8, ctx.count(clay_ok(ctx)) // 4, ctx.count(r"^soil-.*-none$"))
            if crafts > 0:
                yield Deed("cellar-bricks", "кирпич для погреба ×%d" % (4 * crafts), ["craft", "what=" + CELLAR_WALL, "n=%d" % (4 * crafts)], night=True)
                return
            if ctx.count(clay_ok(ctx)) < 4:
                d = from_store(ctx, "clay", 40)
                if d:
                    yield d
                    return
            if ctx.count(r"^drygrass$") < 8:
                w = want_once(ctx, "drygrass", 32, "кирпич для погреба")
                if w:
                    yield w
                d = gather(ctx, "drygrass", 32)
                if d:
                    yield d
            return
        # Piles of the yard on the plan's cells first: the mod will not break a «groundstorage» that holds things («empty it
        # first»), and the lining's cells under it stay unlaid for good (15.11 «Проба» Путята, «placed 12 of 52, 6 left»).
        d = cellar_pile_deed(ctx, rt, cel)
        if d is not None:
            yield d
            return
        # The roof is of the soil dug out: the plan's soil cells take the kind the bag has.
        soil, have = ctx.best(r"^soil-")
        if soil:
            fix_plan_soil(ctx, plan, soil)
        yield Deed("cellar-line", "обложить погреб кирпичом, насыпать свод", ["build", "plan=" + plan], ok=HUT_DONE,
                   done=to("vessels", "погреб обложен кирпичом и укрыт землёй: ставим кувшины"),
                   fail=lambda r, c2, msg: cellar_left(c2, msg))
        return
    if state == "vessels":
        inside = [s for s in ctx.view["stores"] if s.get("cellar")]
        if len(inside) >= 2 or time.time() - (cel.get("t") or 0) > 4 * 3600:
            yield Deed("cellar-seal", "закрыть погреб заслонкой", ["cellar", "close"],
                       ok=HUT_DONE, done=to("sealed", "погреб закрыт: внутри прохладно"))


def hut_built(r, c, target, at, msg=None):
    # The plan it was built by (a hut built in one go had none: its bed was not found at night, «no bed there»).
    m = re.search(r"plan (\S+?):", msg or "")
    r.st.pop("hut", None)
    if (r.st.get("design") or {}).get("for") == target:
        r.st.pop("design", None)
    rec = r.st.setdefault("huts", {}).setdefault(str(target), {})
    rec.update(complete=True, at=at, t=round(time.time()))      # t: its box looked at before this says nothing of it
    claimed_cells(r, c, rec, msg)           # (built without the cells in another's claim: said)
    if m:
        rec["plan"] = m.group(1)
    pid = project_id(target)
    if pid is not None:
        rec.update(project=True, pid=pid)
        p = project_of(c, target) or {}
        title = p.get("title") or rec.get("kind") or "постройку"
        village.project_set(c.data, pid, c.name(c.id), state="done", plan=rec.get("plan"), at=at, builder=c.id, note="")
        if p.get("home") is not None and p.get("architect"):
            # A home the architect drew for a resident (village_architect.home_for): it is his once it stands — the bed's
            # cell, else the middle of the house.
            plan = ctl.read_json(os.path.join(plans_dir(c), (rec.get("plan") or "") + ".json")) or {}
            hb = (plan.get("bed") or {}).get("feet") or ([at[0] + plan["size"][0] // 2, at[1], at[2] + plan["size"][1] // 2]
                                                         if plan.get("size") else [at[0] + 2, at[1], at[2] + 2])
            village.set_home(c.data, p["home"], c.name(p["home"]), [int(hb[0]), int(hb[1]) + 1, int(hb[2])])
        if p.get("growth"):                 # one of the carpenter's own: GROWTH looks at this
            village.set_done(c.data, c.vid, "project-" + p["growth"], {"state": "built", "by": c.id, "planBot": c.id,
                             "plan": rec.get("plan"), "at": at, "kind": p.get("kind"), "project": pid})
        village.diary_add(c.data, c.id, "построил: %s у %s" % (title, " ".join(str(v) for v in at)))
        who = p.get("forName") or p.get("for")
        r.ask(None, important=True, text="Ты достроил «%s»%s. Скажи об этом по-своему тем, кому это важно (заказчику лично, "
                                        "соседям рядом, игрокам в сети), одной фразой; можно и в дневник, что получилось."
              % (title, "" if str(who) == str(c.id) else " — заказ %s" % who))
        return
    if rec.get("project"):
        village.set_done(c.data, c.vid, "project-" + str(target), {"state": "built", "by": c.id, "planBot": c.id, "plan": rec.get("plan"),
                         "at": at, "kind": rec.get("kind")}, c.name(c.id), "построено: %s у %s" % (rec.get("kind"), " ".join(str(v) for v in at)))
        village.diary_add(c.data, c.id, "построил по своему чертежу %s (%s)" % (rec.get("plan"), rec.get("kind")))
        return
    if target == "storehouse":
        village.set_done(c.data, c.vid, "storehouse", {"state": "built", "by": c.id, "planBot": c.id, "plan": rec.get("plan"), "at": at},
                         c.name(c.id), "склад построен у %s" % " ".join(str(v) for v in at))
        village.diary_add(c.data, c.id, "построил склад у %s: внутрь — сундуки и ящики" % " ".join(str(v) for v in at))
        return
    home = [at[0] + 2, at[1] + 1, at[2] + 3]
    village.set_home(c.data, target, c.name(target), home)
    village.diary_add(c.data, c.id, "построил хижину для %s у %s" % (c.name(target), " ".join(str(v) for v in home)))


DOORWAY = re.compile(r"doorway at (-?\d+) (-?\d+) (-?\d+) is not clear \((?:game:)?([\w\-]+)\)")
# What grows into a doorway and is cut away as a player clears it (not a wall's log or plank: that is for the agent).
DOORWAY_SOFT = re.compile(r"^(leaves|leavesbranchy|tallgrass|frostedtallgrass|fern|tallfern|flower|snowlayer|sapling|wildvine|"
                          r"vine|tallplant|smallberry|mushroom|loose)")


def doorway_deed(key, label, clear, done):
    """A deed that cuts away what grew into a doorway (13.10 the coop stood finished from 12.10 21:46, its door not set
    for 13 hours: «the doorway at 505444 118 507953 is not clear (leaves-grown4-birch)», and the build was tried again
    every half hour); None when what is there is no plant."""
    if not clear or not DOORWAY_SOFT.match(clear[3]):
        return None
    return Deed(key, "%s: срезать %s в дверном проёме" % (label, clear[3]),
                ["dig", "cells=" + json.dumps([clear[:3]], separators=(",", ":")), "only=" + clear[3], "pickup=false"],
                ok=r"dug \d|nothing", done=done, fail=done)


def hut_unfinished(r, c, target, at, msg):
    """A build that stopped short (it ran out of something): remembered with its plan, to be finished."""
    if re.search(r"placed [1-9]", msg or ""):
        # Blocks went up: progress, no failure of the deed (19.10 e294 Твердислав, Олеся's hut «placed 8 of 75, 2 left»
        # counted «не вышло» — three such and the finishing rested half an hour): the streak starts afresh, what it ran
        # out of is fetched next.
        fails = r.st.setdefault("fails", {})
        for k in ["hut-finish-%s" % target] + [k for k in fails if k.endswith("-build-part")]:
            fails[k] = 0
    m = re.search(r"plan (\S+?):", msg or "")
    dw = DOORWAY.search(msg or "")
    if dw:
        r.st.setdefault("huts", {}).setdefault(str(target), {})["clear"] = [int(dw[1]), int(dw[2]), int(dw[3]), dw[4]]
    lack = re.search(r"ran out of ([\w\-]+)", msg or "")
    fixture = re.search(r"; (?:door|bed): need a ([\w\-]+)", msg or "")
    missing = lack.group(1) if lack else fixture.group(1) if fixture else None
    if missing == "bed-hay":
        missing = "bed-hay-head"               # the inventory/recipe output is the head; the plan uses bed-hay
    rec = r.st.setdefault("huts", {}).setdefault(str(target), {})
    rec.update(at=at, complete=False, lack=missing)
    # How many of each piece the cells left still take beyond the bag (the mod's «; need=cobblestone-limestone:143,…»):
    # the next batch is made for that, not two at a time (e162).
    tail = re.search(r"; need=([\w\-]+:\d+(?:,[\w\-]+:\d+)*)", msg or "")
    if tail:
        rec["need"] = {k: int(v) for k, v in (kv.split(":") for kv in tail.group(1).split(","))}
    else:
        rec.pop("need", None)
    # Every thing it ran out of, not the first alone (24.11 «Проба» №10, «Кузня у склада»: «ran out of lantern-small-east;
    # … of slantedroofing-thatch-east-free; …» — the lantern, carried as lantern-small-up, was the lack each time, fetched
    # again, the build run again, and the thatch roof never made: ten builds in an hour, «placed 0 of 61»).
    lacks = []
    for k in re.findall(r"ran out of ([\w\-]+)", msg or "") + ([fixture.group(1)] if fixture else []):
        k = "bed-hay-head" if k == "bed-hay" else k
        if k not in lacks:
            lacks.append(k)
    if lacks:
        rec["lacks"] = lacks
    else:
        rec.pop("lacks", None)
    # A build that set nothing: what it had then, so the same build is not run again on the same bag (finish_huts).
    if re.search(r"\bplaced 0 of\b", msg or ""):
        rec["nothingSet"] = {"bag": build_bag(c, rec), "t": round(time.time()), "why": reason_of(msg or "", 240)}
    else:
        rec.pop("nothingSet", None)
    left = re.search(r"\b(\d+) left\b", msg or "")
    if left:
        rec["left"] = int(left.group(1))    # (cells left, when the building's census is not there: plan_left)
    if m:
        rec["plan"] = m.group(1)
    claimed_cells(r, c, rec, msg)
    pid = project_id(target)
    if pid is not None:
        rec.update(project=True, pid=pid)
        village.project_set(c.data, pid, c.name(c.id), state="build", plan=rec.get("plan"), at=at, builder=c.id,
                            note="не хватило: %s" % rec["lack"] if rec.get("lack") else None)
    r.st.pop("hut", None)


NOTHING_SET_WAIT = 30 * 60      # a build that set nothing is not run again on the same bag before this


def build_bag(ctx, rec):
    """{piece without its turning: how many carried} of what a begun building lacks (its «ran out of» things and the
    need= tail): the same bag a build set nothing with is no reason to run it again."""
    keys = sorted({norm(k) for k in list((rec.get("need") or {}).keys()) + list(rec.get("lacks") or [])})
    return {k: piece_count(ctx, k) if not k.startswith(("bed-", "door-")) else ctx.count(r"^" + re.escape(k)) for k in keys}


def pick_lack(ctx, rec):
    """The thing to get for a begun building: of everything its last build ran out of, the first none of which is carried
    (a lantern-small-up in the bag for the plan's lantern-small-east is no lack — the build takes any side of it); True
    when there is such a thing, False when all it ran out of is carried (rec «lack» left as it was)."""
    lacks = rec.get("lacks") or []
    for k in lacks:
        base = norm(k)
        have = piece_count(ctx, base) if not base.startswith(("bed-", "door-")) else ctx.count(r"^" + re.escape(base))
        if have < 1:
            rec["lack"] = k
            return True
    return not lacks


def build_idle(ctx, rec):
    """Words why a begun building is not built on now — its last build set nothing and nothing it lacks has come since
    (24.11 «Проба» №10: «placed 0 of 61» ten times in an hour on the same bag) — or None: build on."""
    ns = rec.get("nothingSet") or {}
    if not ns or time.time() - ns.get("t", 0) >= NOTHING_SET_WAIT or build_bag(ctx, rec) != ns.get("bag"):
        return None
    carried = [k for k, n in sorted(ns.get("bag", {}).items()) if n > 0 and k in {norm(x) for x in rec.get("lacks") or []}]
    why = "прошлая стройка не поставила ничего, а с тех пор ничего не прибавилось"
    if carried:
        why += "; в сумке есть %s, но стройка их не берёт" % ", ".join(carried)
    short = ["%s ×%d" % (norm(k), n) for k, n in sorted((rec.get("need") or {}).items()) if n > 0]
    if short:
        why += "; не хватает: %s" % ", ".join(short)
    if ns.get("why"):
        why += " (%s)" % ns["why"][:160]
    return why


def house_without_piles(ctx, rec, blueprint):
    """A building still to be finished keeps no stock cells (16.11: «полленицы внутри домов не делать»; 19.11:
    firewood, stacks and piles are never part of a building's drawing — the village's stock, stacked where the residents
    decide; a woodshed's piles are its places for it, planstock.py): its plan's stock cells turned into storage spots (the
    file rewritten, so `build plan=` neither fetches nor lays them), a «не хватило дров» of it forgotten. The blueprint as
    it is now."""
    import planstock
    cells = blueprint.get("cells") or []
    if not any(len(c) >= 4 and planstock.is_stock(c[3]) for c in cells):
        return blueprint
    new = planstock.normalize(json.loads(json.dumps(blueprint)))
    try:
        with open(os.path.join(plans_dir(ctx), rec["plan"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False)
    except OSError:
        return blueprint
    if planstock.is_stock(rec.get("lack")):
        rec.pop("lack", None)
        rec.pop("wait", None)
        rec.pop("waitSaid", None)
    return new


def firewood_wait_words(ctx, n):
    """Why a build's firewood is not to be had now, in words (finish_huts: no store, woodpile, split or want brings it)."""
    if not ctx.has("axe"):
        how = "топора нет — дрова колют топором из брёвен"
    elif not ctx.count(r"^log-placed-"):
        how = "брёвен на колку нет и рубить сейчас нечего"
    else:
        how = "наколоть сейчас не выходит"
    return "не хватает дров ×%d: на складах и в поленнице нет, %s; соседей попросил(а)" % (n, how)


def build_waits(ctx, t, rec, why):
    """A begun build that waits for what is not to be had now: kept on its record (occupation «стройка» ends with it as the
    reason) and, once a reason, on the board's project note — not a deed that fails each look."""
    rec["wait"] = why
    if rec.get("waitSaid") == why:
        return
    rec["waitSaid"] = why
    pid = project_id(t)
    if pid is not None:
        village.project_set(ctx.data, pid, ctx.name(ctx.id), state="build", plan=rec.get("plan"), at=rec.get("at"),
                            builder=ctx.id, note="ждёт: " + why)
    try:
        village.diary_add(ctx.data, ctx.id, "стройка %s ждёт: %s" % (project_title(ctx, t) if pid is not None else t, why))
    except Exception:      # noqa: BLE001
        pass


CLAIM_CELL = re.compile(r"(-?\d+) (-?\d+) (-?\d+) is in (.+?)'s claim")


def claimed_cells(r, c, rec, msg):
    """The cells of a building the build left «not mine to fill» for another's claim (a trader's camp, a player's land —
    no resident may build there): kept on its record and said once, in words; the building is finished without them
    (01.11 Железный Брод №36: Будимир's hut, 3 cells in the trader's claim)."""
    hits = [[int(x), int(y), int(z), owner] for x, y, z, owner in CLAIM_CELL.findall(msg or "")]
    if not hits or hits == rec.get("claimed"):
        return
    rec["claimed"] = hits
    owners = ", ".join(sorted({h[3] for h in hits}))
    words = "%d клетк%s постройки в привате %s — пропущены: %s" % (
        len(hits), "а" if len(hits) == 1 else "и" if len(hits) < 5 else "", owners,
        "; ".join("%d %d %d" % tuple(h[:3]) for h in hits[:4]))
    try:
        r.note(words)
        village.diary_add(c.data, c.id, words)
    except Exception:      # noqa: BLE001
        pass


def claim_over(ctx, cells):
    """Words when the cells of a plan run into a land claim not open to everyone (the census's «claims», Census.cs), or
    None: a place to build is chosen outside them, as a player sees a claim before he builds (01.11 Железный Брод №36)."""
    try:
        import stocks
        claims = stocks.census(ctx.data).get("claims") or []
    except Exception:      # noqa: BLE001
        return None
    if not claims or not cells:
        return None
    for cl in claims:
        for a in cl.get("areas") or []:
            if len(a) < 6:
                continue
            x1, y1, z1, x2, y2, z2 = a[:6]
            for cell in cells:
                if x1 <= cell[0] <= x2 and y1 <= cell[1] <= y2 and z1 <= cell[2] <= z2:
                    return "встаёт в приват %s (клетка %d %d %d): там строить нельзя — другое место" % (
                        cl.get("owner") or "чужой", cell[0], cell[1], cell[2])
    return None


def rock_swap(ctx, rt, t, rec):
    """A building begun of a stone the village cannot get (12.11 «Проба» e16: Лука's hut-26636, drawn of granite
    cobblestone — granite only on a trader's claim, the village's rock andesite; the craft failed 4 times, the hut and
    with it every project of the village, the elder's garden fence too, waited 21 hours): its cells still to be laid
    are of the village's rock — the style's, else what the look round found, else the stone its residents and stores
    hold most (8 at least) — as a player who finds no granite builds on in the stone he has. The plan's cells of that
    stone all change (the few laid may be laid anew: the plan replaces); the builder's agent is told. None when the stone may still come (some held, the craft or the search not yet failed)."""
    lack = norm(rec.get("lack") or "")
    m = re.match(r"^(cobblestone|stonebricks)-([a-z]+)$", lack)
    if not m or not rec.get("plan"):
        return None
    rock = m.group(2)
    now = time.time()
    fails, aside = rt.st.get("fails") or {}, rt.st.get("aside") or {}
    if not (fails.get("craft-" + lack, 0) >= 2 or aside.get("craft-" + lack, 0) > now or fails.get("stones-" + rock, 0) >= 1):
        return None
    import stylework
    try:
        _raw, codes, _tools = stylework.stock(ctx.data, ctx.vid, set(ctx.residents()))
    except Exception:      # noqa: BLE001 — no census: not judged
        return None
    if codes.get("stone-" + rock, 0) >= 8 or codes.get(lack, 0) > 0:
        return None
    v = village.village_of(ctx.board, ctx.vid) if getattr(ctx, "board", None) and getattr(ctx, "vid", None) is not None else None
    held = {c.split("-", 1)[1]: n for c, n in codes.items() if re.fullmatch(r"stone-[a-z]+", c) and n >= 8}
    own = stylework.rock_of((ctx.view or {}).get("style"), v)
    alt = own if own and own != rock else max((r for r in held if r != rock), key=held.get, default=None)
    if not alt:
        return None
    new = "%s-%s" % (m.group(1), alt)

    def swap(c, t=t, plan=rec["plan"], lack=lack, new=new, rock=rock, alt=alt):
        path = os.path.join(plans_dir(c), plan + ".json")
        bp = ctl.read_json(path) or {}
        n = 0
        for cell in bp.get("cells") or []:
            if len(cell) > 3 and norm(cell[3]) == lack:
                cell[3] = new
                n += 1
        if n:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(bp, f, ensure_ascii=False)
        r = c.rt
        rec2 = (r.st.get("huts") or {}).get(t) or {}
        rec2.pop("lack", None)
        (r.st.setdefault("fails", {})).pop("craft-" + lack, None)
        r.st["aside"].pop("craft-" + lack, None)
        who = c.name(int(t)) if str(t).isdigit() else str(t)
        village.diary_add(c.data, c.id, "постройка %s: %s взять негде — достраиваю из %s (%d блоков)" % (who, rock, alt, n))
        r.ask(None, "Постройка (%s, чертёж %s): камня %s деревне взять негде — распорядок достраивает её из %s (%d клеток "
                    "в чертеже). Не так — начерти по-своему." % (who, plan, rock, alt, n), important=True)
    return Deed("hut-rock-" + str(t), "камня %s взять негде — достроить из %s" % (rock, alt), fn=swap, night=True)


RAW_RU = {"stick": "палок", "log-placed-": "брёвен", "drygrass": "сухой травы", "hay-normal": "снопов", "clay-": "глины",
          "soil-": "почвы", "sand-": "песка", "flint": "кремня"}


def build_need_text(data, bot):
    """{project id: «у тебя 103 палок из 198, не хватает 95; нож — нет, нужен»} for the board project this builder is
    getting together (its routine's draft rt.st hut "p<id>" and its need), counted in raw things by the recipes
    (makings_of: a wattle a stick, a knife making them) against its bag — for its own agent's turn (village.projects_brief:
    12.11 «Проба» Ярополк offered the garden fence's sticks away). {} when it builds none."""
    rt = ctl.read_json(os.path.join(data, "claudebots", str(bot), "brain", "routine.json")) or {}
    h = rt.get("hut") or {}
    pid = project_id(h.get("for") or "")
    if pid is None or not h.get("need"):
        return {}
    entry = next((e for e in ctl.bots_list() if e.get("id") == int(bot)), None) if hasattr(ctl, "bots_list") else None
    st = ctl.read_json(os.path.join(data, *str((entry or {}).get("state") or "claudebots/%s/state.json" % bot).split("/"))) or {}
    bag = {}
    for i in (st.get("bot") or {}).get("bag") or []:
        code = norm(str(i.get("code") or "").split(":")[-1])
        bag[code] = bag.get(code, 0) + int(i.get("n") or 1)
    raw, knife = {}, False
    for item, n in h["need"].items():
        have_piece = sum(v for k, v in bag.items() if k.startswith(norm(item)))
        left = max(0, int(n) - have_piece)
        knife = knife or (left > 0 and norm(item).startswith(("wattle-", "wattlegate-")))
        for r, k in (makings_of(item, left) or {}).items():
            raw[r] = raw.get(r, 0) + int(k)
    bits = []
    for r, need in sorted(raw.items(), key=lambda kv: -kv[1]):
        have = sum(v for k, v in bag.items() if k == r or (r.endswith("-") and k.startswith(r)))
        bits.append("у тебя %d %s из %d%s" % (have, RAW_RU.get(r, r), need, ", не хватает %d" % (need - have) if have < need else ""))
    if knife:
        has = any(k.startswith("knife-") for k in bag)
        bits.append("нож %s" % ("есть" if has else "— нет, без ножа плетень не сплести"))
    return {pid: "; ".join(bits)} if bits else {}


def knife_first(ctx, item):
    """Wattle pieces and gates are made with a knife (wattlefence.json: a knife and 5 sticks make 5): none in the bag —
    from the store, else knapped of flint, else asked for; None when it has one or the item needs none (12.11 «Проба»:
    Ярополк held the sticks for the garden's 195 wattle, no knife)."""
    if not norm(item).startswith(("wattle-", "wattlegate-")) or ctx.has("knife"):
        return None
    d = store_tool(ctx, "knife")
    if d:
        return d
    if ctx.count(r"^knifeblade-") or ctx.count(r"^flint$"):
        return Deed("tool-knife", "сделать каменный нож — плести плетень", ["tool", "knife"], ok=r"crafted [1-9] knife")
    return want_once(ctx, "knife", 1, "плести плетень") or from_store(ctx, "flint", 2) or gather_land(ctx, "flint", 2)


def fence_project(p):
    """A fence (a pen round a garden or a yard): sticks or rough logs — no house, no style, no wait for the village's
    wood when it is of wattle."""
    return bool(p) and project_kind(p) in ("pen", "yard")


def wattle_fence(p):
    """A fence of wattle (sticks): it waits neither for the village's wood nor for its style (project_spec's walls)."""
    return fence_project(p) and (str(p.get("material") or "") in ("wattle", "плетень")
                                 or bool(re.search(r"плетн|плетён|wattle", p.get("title") or "", re.I)))


def fence_target(ctx, target):
    """The board's project behind a draft's target "p<id>" when it is a fence, else None."""
    p = project_of(ctx, target) if target is not None else None
    return p if fence_project(p) else None


def fence_work(ctx, rt, wood, urgent):
    """The board's fences, taken whatever the stage and whatever building waits (12.11 «Проба» e16: the elder's «Огород с
    плетнём» prio 1 stood as an idea — projects wait for stage 4 and no building begun — while Лука's hut waited for
    granite 21 hours and the residents carried 124 sticks about asking where to put them). urgent: the prio 1 ones
    (before the begun building's own deeds), else the rest (after them, in its waiting time). One at a time, only when
    the draft slot (rt.st hut) is free or is that fence's."""
    cur = str((rt.st.get("hut") or {}).get("for") or "")
    begun = begun_builds(rt)
    for p in village.projects(ctx.view):
        if not fence_project(p) or p.get("road") or (int(p.get("prio", 3)) <= 1) != urgent:
            continue
        target = "p%d" % p["id"]
        if target in begun:
            continue                                    # begun: finish_huts brings it
        if cur and cur != target:
            return                                      # another building is being drawn: one draft at a time
        if p.get("builder") not in (None, ctx.id) and p["builder"] in ctx.residents() and p.get("state") != "idea":
            continue
        if rt.st["aside"].get("pen-draft", 0) > time.time() and cur != target:
            continue
        spec = project_spec(ctx, rt, p, wood)
        if spec is None:
            continue
        h = rt.st.get("hut") or {}
        state = "gather" if h.get("for") == target and h.get("need") else "design"
        if p.get("state") not in (state, "build"):
            village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state=state, builder=ctx.id,
                                at=h.get("at") if h.get("for") == target else None)
        yield from hut(ctx, rt, target, wood, spec)
        return


def finish_huts(ctx, rt, only=None):
    """Huts begun and not finished: what they ran out of is fetched, then the same plan is built on (placed cells stay).
    only: that one's record alone (a soul's own home, occupation.py «дом»)."""
    if only is None:
        try:                    # the village's takedowns given to this one (takedown.py: снос, перенос) taken up first
            import takedown
            takedown.adopt(ctx, rt)
        except Exception:       # noqa: BLE001 — no village, no file: the huts as they are
            pass
    for t, rec in sorted((rt.st.get("huts") or {}).items()):
        if only is not None and t != str(only):
            continue
        if rec.get("takedown") and not rec.get("complete"):
            # A leftover the resident decided to take down (halfbuilt.py): its own blocks dug, then forgotten.
            import halfbuilt
            d = halfbuilt.takedown_deed(ctx, rt, t, rec, Deed)
            if d is not None:
                yield d
                return
            continue
        if project_id(t) is not None:
            p = project_of(ctx, t)
            if p is None or p.get("state") == "dropped" or (p.get("redo") and not rec.get("complete")):
                yield project_undo(ctx, rt, t, rec, p)
                return
            if p.get("plan") and rec.get("plan") and p["plan"] != rec["plan"] and not rec.get("complete"):
                d = plan_replaced(ctx, rt, t, rec, p)
                if d is None:
                    continue                    # (the census does not see the old frame yet: nothing dug, nothing built)
                yield d
                return
        if rec.get("complete") or not rec.get("plan"):
            continue
        if t.isdigit() and on_ridge(ctx, rec.get("at")):
            # Begun up on the ridge (drawn before its places were checked): let go, drawn again down by the village.
            def off_ridge(c, t=t):
                (rt.st.get("huts") or {}).pop(t, None)
                rt.set_flag("hut-at-%s" % t, None)
                if (rt.st.get("hut") or {}).get("for") == int(t):
                    rt.st.pop("hut", None)
            yield Deed("hut-off-ridge-" + t, "хижина для %s начерчена на гряде — начертить у деревни" % ctx.name(int(t)),
                       fn=off_ridge, night=True)
            return
        if not t.isdigit() and not rec.get("project"):
            kind = t
            name = designed_plan(ctx, rt, t, kind)
            if name and name != rec["plan"] and name != (rt.st.get("design") or {}).get("took"):
                why = check_design(ctx, rt, t, name)
                if why:
                    yield Deed("design-reject-" + t, "чертёж строителя не годится: %s" % why, night=True,
                               fn=lambda c, t=t, name=name, why=why: reject_design(c, t, name, why))
                    return
                yield Deed("design-take-" + t, "строить по чертежу строителя: %s" % name, night=True,
                           fn=lambda c, t=t, kind=kind, name=name: adopt_design(c, t, kind, name))
                return
            d = rt.st.get("design") or {}
            if d.get("for") != t:
                yield Deed("design-ask-" + t, "попросить строителя придумать: %s" % t, night=True,
                           fn=lambda c, t=t, kind=kind, at=rec.get("at"): ask_design(c, t, kind, [at[0], at[-1]] if at else c.hut_center(t)))
                return
            if not d.get("took") and d.get("asked") and time.time() - d["asked"] < DESIGN_WAIT and not answered(rt, d):
                return                      # the builder is drawing it
        blueprint = ctl.read_json(os.path.join(plans_dir(ctx), rec["plan"] + ".json")) or {}
        blueprint = house_without_piles(ctx, rec, blueprint)
        # What grew into its cells cut away first, the bag full or not (a tree's leaves where a ridge end goes: «not mine
        # to fill», 01.11 Железный Брод №27)
        d = plants_in_plan(ctx, rt, t, rec, blueprint)
        if d is not None:
            yield d
            return
        pick_lack(ctx, rec)                 # (the first thing it ran out of that is not carried: the roof after the lantern)
        if (rec.get("lack") or "").startswith("slantedroofing") and ctx.used() >= 16:
            # Do not spill newly made roofing or fetch ingredients into a full bag.
            # Existing finished pieces can still go straight into the building.
            if not ctx.count(r"^" + re.escape(norm(rec["lack"])) + r"(?:-|$)"):
                import sitework
                room = sitework.make_room(ctx)
                if room:
                    yield room
                    return
                continue
        # The whole thatch roof left made at once — not a batch of 8 a build (01.11 Железный Брод №27)
        d, roof_ready = thatch_roof(ctx, rt, t, rec, blueprint)
        if d is not None:
            yield d
            return
        if roof_ready:
            rec.pop("lack", None)           # all of the roof carried: built on now, nothing more made
        import construction_resume
        resume = construction_resume.offer(ctx, rt, t, rec, blueprint)
        if resume is not None:
            yield resume
            return
        d = rock_swap(ctx, rt, t, rec)
        if d is not None:
            yield d
            return
        lack = rec.get("lack")
        # What it ran out of, without its turning (a plan's log-placed-pine-ns is the bag's log-placed-pine-ud).
        base = norm(lack) if lack else ""
        enough = 8 if lack == "firewood" else 12 if base.startswith("log-placed-") else 8 if base.startswith("slantedroofing") \
            else 1 if base.startswith(("bed-", "door-")) else 2
        pneed = plan_need(ctl.read_json(os.path.join(plans_dir(ctx), rec["plan"] + ".json")) or {})
        if lack and lack != "firewood" and pneed and base not in pneed and not base.startswith(("bed-", "door-")):
            # The plan takes it no more (12.10: the workshop's granite cobble changed to sandstone, there is no granite
            # about): not short of it, the build goes on and says anew what it lacks.
            rec.pop("lack", None)
            lack, base = None, ""
        if lack != "firewood":               # pile cells take n=4 firewood each, not one inventory item per cell
            enough = min(enough, pneed.get(base, enough))
        if base.startswith("cobblestone-") and (rec.get("need") or {}).get(base):
            # Cobble for the walls left in batches of up to COBBLE_BATCH (four trips of 8 stones' worth fetched as one), not
            # two at a time: 16.11 «Проба» e162, the hall's 145 cells — a store trip of 8 limestone stones each 45 s, «склад
            # 26/ч, ≈7 за раз», for two hours.
            enough = max(enough, min(COBBLE_BATCH, int(rec["need"][base])))
        if base.startswith("planks-") and (rec.get("need") or {}).get(base):
            # Planks for the walls left in batches too, not two a trip (17.11 e190 Любомир: «placed 2 of 424», a store trip
            # for each pair; the plan's -ns and the bag's -ud are one piece, any side does)
            enough = max(enough, min(COBBLE_BATCH, int(rec["need"][base])))
        if enough == 2 and lack and base != "firewood" and (rec.get("need") or {}).get(base):
            # Any other block the cells left take many of (debarked logs, clay bricks…): a batch as well, not two a trip
            # (25.11 «Проба» Лука's «Большой склад», 107 debarked maple logs).
            enough = build_batch(base, int(rec["need"][base]))
        # (A door or bed named by «; door: need a door-crude» is counted as before, by its beginning.)
        exact = lack and lack != "firewood" and not base.startswith(("bed-", "door-"))
        have = piece_count(ctx, base) if exact else ctx.count(r"^" + re.escape(base)) if lack else 0
        if lack and lack != "firewood" and have >= 1:
            # Some of it in the bag (a table the goal made, one of two): built on with it, the build sets what it holds and
            # says anew what it still lacks — not a craft of the rest first, which failed for planks and ended the
            # occupation four times running with two tables in the bag (16.11 «Проба» e177, заказ 183, Ярополк).
            enough = 1
        if lack and have < enough:
            missing = enough - have
            d = gather(ctx, base, missing)
            if d is None and WANTABLE.match(base):
                d = want_once(ctx, base, missing, "достроить хижину",
                              site=build_site("хижину для %s" % ctx.name(int(t)) if str(t).isdigit() else "склад" if t == "storehouse"
                                              else "постройку (%s)" % t, rec))
            if d is None and base == "firewood":
                # None in the stores, nothing to split it from, the neighbours asked: the build waits, said on the board,
                # not a «craft firewood» that fails each look (16.11 «Проба» заказ 183 — its two piles inside).
                build_waits(ctx, t, rec, firewood_wait_words(ctx, missing))
                continue
            if d is None:
                d = makings_short(ctx, base, missing)
            if d is None:
                d = thatch_short(ctx, base, missing) or thatch_hay(ctx, base, missing)     # its roof's bales (№26)
            if d is None:
                # Logs are felled, never crafted (19.10 e324 Твердислав: «craft log-placed-pine — I know no recipe» twice
                # in two minutes, the store and the stack empty, his felling stopped)
                d = await_build_supply(ctx, base, missing, "достроить") if base.startswith("log-placed-") else \
                    Deed("craft-" + base, "сделать %s" % base, part_argv(ctx, base, missing), night=True)
            yield d
            return
        idle = build_idle(ctx, rec)
        if idle is not None:
            # Not the same build again on the same bag: it waits, said once on its record and the board, and is tried
            # again when something it lacks comes, or in half an hour.
            build_waits(ctx, t, rec, idle)
            continue
        if rec.pop("wait", None) is not None:
            rec.pop("waitSaid", None)       # (what it waited for is here: built on)
        at = rec.get("at") or [0, 0, 0]
        who = int(t) if t.isdigit() else t
        d = doorway_deed("hut-clear-" + t, "достроить", rec.get("clear"),
                         lambda r, c, msg, t=t: (r.st.get("huts") or {}).get(t, {}).pop("clear", None))
        if d is not None:
            yield d
            return
        # A plan the builder drew and queued itself (`routine build <plan>`: a record named by the plan, 18.10 hut-10542)
        # is neither a resident nor a board project: named by its kind (its name crashed the carpenter's whole playbook).
        label = ("достроить склад" if who == "storehouse" else "достроить: %s" % project_title(ctx, t)
                 if project_id(t) is not None else "достроить хижину: %s" % ctx.name(who) if isinstance(who, int)
                 else "достроить: %s (%s)" % (rec.get("kind") or "постройку", t))
        d = Deed("hut-finish-" + t, label,
                 ["build", "plan=" + rec["plan"], "n=4"], ok=HUT_DONE,
                 done=lambda r, c, msg, who=who, at=at: hut_built(r, c, who, at, msg),
                 fail=lambda r, c, msg, who=who, at=at: hut_unfinished(r, c, who, at, msg))
        # Blocks set, the building not done yet (a door to make): progress for an occupation, no failure of it (01.11
        # Железный Брод №36: «placed 45 of 118 … door: need a door-crude» ended the elder's «стройка» — «уже пробовал»)
        d.progress = r"\bplaced [1-9]"
        yield d
        return


def piece_count(ctx, base):
    """How many of a build's piece the bag holds as the mod takes it for the cell (Placing.cs KindOf): the same code but
    for its turning (norm), a torch of its type lit or unlit (SameTorch). Not by prefix: the mod says «ran out of X» only
    with none of X in the bag, so a bag thing that only begins like it (another chest, plank-maple for a plank-map…) is one
    it refused — counted, the build went on with it and ran out again, and nothing was made (17.11 review of e177)."""
    torch = re.match(r"torch-([a-z]+)-(?:lit|extinct)$", base)
    n = 0
    for c, k in ctx.bag():
        c = norm(c.split(":")[-1])
        if c == base or torch and re.match(r"torch-%s-(?:lit|extinct)$" % torch.group(1), c):
            n += k
    return n


COBBLE_BATCH = 16   # cobble made at a time for a build that lacks it: 64 stones and 8 clay, one stack of stones (e162)

CHESTS = 5          # chests for the storehouse (the player brought nails and planks: «начать крафтить сундуки»)
CHEST_ROOM = 24     # after those: a chest more while the stores have fewer places that take anything than this
CHEST_NAILS = 4     # nails asked of the crafter at a time (one ingot forges 4 sets: smithwork «4setsofnails»)


def chests(ctx, rt):
    """Chests for the village's stores: 8 planks and a copper nails-and-strips each. The first five for the storehouse,
    set in it when it stands (the player, 10.10 20:16); after them, whenever the stores run short of places that take
    anything (13.10: «не могут расширить свой склад совсем, им нужно сковать гвозди») — the nails asked of the
    crafter (a want: his smithy forges them, smithwork), each chest set by the storehouse's crates (crate_cells) and
    written on the board as its store."""
    made = rt.flag("chests-made", 0)
    room = None
    if made >= CHESTS:
        room = store_room(ctx) if getattr(ctx, "vid", None) is not None and hasattr(rt, "flag") else None
        if room is None or room >= CHEST_ROOM:
            return
        if ctx.count(r"^chest"):
            import stocks
            bad = rt.flag("chest-bad") or []
            cells = crate_cells(stocks.area(ctx.data, "village-%s" % ctx.vid), bad)
            if not cells:
                return
            cell = list(cells[0])

            def placed(r, c, msg, cell=cell):
                village.add_store(c.data, c.id, c.name(c.id), cell, "разное: склад-дом", kind="chest")
                village.diary_add(c.data, c.id, "поставил ещё сундук на складе (%s)" % " ".join(map(str, cell)))

            def refused(r, c, msg, cell=cell):
                r.set_flag("chest-bad", ((r.flag("chest-bad") or []) + [cell])[-24:])
            yield Deed("chest-put", "поставить новый сундук к складу", ["build", "cells=" + json.dumps([cell + ["chest-east"]])],
                       ok=r"placed [1-9]", done=placed, fail=refused)
            return
    nails, planks = ctx.count(r"^metalnailsandstrips"), ctx.count(r"^plank-")
    if nails >= 1 and planks >= 8:
        label = ("сделать сундук для склада (%d из %d)" % (made + 1, CHESTS) if made < CHESTS
                 else "сделать сундук: на складах мало места (%d)" % room)
        yield Deed("craft-chest", label, ["craft", "what=chest", "n=1"],
                   night=True, ok=r"crafted [1-9]", done=lambda r, c, msg, made=made: r.set_flag("chests-made", made + 1))
        return
    if nails < 1:
        d = from_store(ctx, "metalnailsandstrips", 1)
        if d:
            yield d
        elif made >= CHESTS:
            w = want_once(ctx, "metalnailsandstrips-copper", CHEST_NAILS,
                          "на сундуки для склада: мест под любую вещь осталось %d" % room)
            if w:
                yield w
    if planks < 8:
        d = from_store(ctx, "plank", 8 - planks)
        if d:
            yield d


def missing_doors(ctx, rt):
    """Repair missing doors and beds, including homes marked complete by older routines before furniture succeeded."""
    boxes = ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}
    for bx in (boxes.get("boxes") if isinstance(boxes, dict) else boxes) or []:
        name = bx.get("plan")
        plan = ctl.read_json(os.path.join(plans_dir(ctx), name + ".json")) if name else None
        if not plan:
            continue
        snap = ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings", "%s.json" % bx.get("id"))) or {}
        palette = snap.get("palette") or []
        if not palette:
            continue
        # A plan's fixture is a record {"at", "code"…}; a cellar's plan keeps its door as a bare position (19.10 Смоляной
        # Бор: cellar-1 «door»: [x, y, z] crashed the carpenter's whole playbook here) — not a door to hang.
        fixture = next((k for k in ("door", "bed") if isinstance(plan.get(k), dict)
                        and not any(str(c).startswith(k + "-") for c in palette)
                        and time.time() - rt.flag(k + "-at-" + name, 0) >= 900), None)
        if fixture is None:
            continue
        code = norm(plan[fixture].get("code") or ("door-crude" if fixture == "door" else "bed-hay"))
        if fixture == "bed" and not code.endswith("-head"):
            code += "-head"
        thing, action = ("дверь", "навесить дверь") if fixture == "door" else ("кровать", "поставить кровать")
        what = bx.get("name") or name
        if not ctx.count(r"^" + re.escape(code)):
            d = from_store(ctx, code, 1) or makings_short(ctx, code, 1)
            yield d or Deed(fixture + "-make-" + name, "сделать %s: %s" % (thing, what), ["craft", "what=" + code, "n=1"])
            return

        def hung(r, c, msg, what=what, name=name, fixture=fixture, thing=thing):
            r.set_flag(fixture + "-at-" + name, time.time())
            village.diary_add(c.data, c.id, "в доме «%s» теперь есть %s" % (what, thing))

        def blocked(r, c, msg, name=name):
            dw = DOORWAY.search(msg or "")
            if dw:
                r.set_flag("doorway-" + name, [int(dw[1]), int(dw[2]), int(dw[3]), dw[4]])
        d = doorway_deed(fixture + "-clear-" + name, action, rt.flag("doorway-" + name) if hasattr(rt, "flag") else None,
                         lambda r, c, msg, name=name: r.set_flag("doorway-" + name, None))
        yield d or Deed(fixture + "-put-" + name, "%s: %s" % (action, what), ["build", "plan=" + name, "n=4"],
                        ok=fixture + r": (placed|already)", done=hung, fail=blocked,
                        # (the house's other cells short — the build fails since e214 — and the fixture itself set)
                        fine=fixture + r": (placed|already)")
        return


def storehouse_fill(ctx, rt):
    """The storehouse standing (the player, 10.10: «сначала постройка, потом наполнять»): chests (the carpenter's) and
    crates (the player's 26, in the vessels by the first store; build fetches them from the stores within 16 m) set
    along its walls inside, far from the door first, the way in left free; each written on the board as a store."""
    cells = storehouse_cells(ctx)
    if not cells:
        return
    done = {tuple(c) for c in rt.flag("store-cells", [])}
    todo = [c for c in cells if tuple(c) not in done]
    if not todo:
        return
    code = "chest-east" if ctx.count(r"^chest") else "crate"
    have = ctx.count(r"^chest") if code.startswith("chest") else crates_at_hand(ctx)
    if have <= 0:
        # Nothing to set (13.11 «Проба» e38: Ярополк's «поставить в склад: ящики ×4», `build` «placed 0 of 4, I ran out of
        # crate» three times): the crates made first — planks, a saw — as a player makes them; none at hand and none to
        # make: no deed, the cells wait.
        if ctx.has("saw") and not ctx.count(r"^crate"):
            yield from crate_making(ctx, rt)
        return
    batch = [c + [code] for c in todo[:min(4, have)]]

    def placed(r, c, msg, batch=batch, code=code):
        m = re.search(r"placed (\d+) of", msg or "")
        k = int(m.group(1)) if m else 0
        got = list(r.flag("store-cells", []))
        for cell in batch[:k]:
            got.append(cell[:3])
            village.add_store(c.data, c.id, c.name(c.id), cell[:3], "разное: склад-дом", kind="chest" if code.startswith("chest") else "crate")
        r.set_flag("store-cells", got)
    yield Deed("store-fill", "поставить в склад: %s ×%d" % ("сундуки" if code.startswith("chest") else "ящики", len(batch)),
               ["build", "cells=" + json.dumps(batch)], night=True, ok=r"placed [1-9]", done=placed, fail=placed)


def crates_at_hand(ctx):
    """Crates the build can set now: in the bag, and in the village's stores by the census (build fetches them from the
    stores within 16 m). A census that does not know counts none."""
    n = ctx.count(r"^crate$")
    try:
        import stocks
        import stocktake
        pos, got = stocks.store_with("crate", 1, near=ctx.pos(), area=("village-%s" % ctx.vid) if ctx.v else "base",
                                     available=lambda row: stocktake.available(ctx.rt, row))
        n += int(got or 0)
    except Exception:      # noqa: BLE001
        pass
    return n


def storehouse_cells(ctx):
    """The cells inside the village's storehouse where stores stand: along its walls, far from the door first, the
    middle and the way in left free; None when no storehouse is built (or its plan is not found)."""
    rec = ctx.done("storehouse")
    if not isinstance(rec, dict) or not rec.get("plan"):
        return None
    plan = ctl.read_json(os.path.join(plans_of(ctx, rec.get("planBot") or ctx.id), rec["plan"] + ".json"))
    if not plan or not plan.get("origin") or not plan.get("size"):
        return None
    x0, y0, z0 = plan["origin"]
    w, d = plan["size"]
    door = plan_door(plan).get("at")
    cells = []
    for x in range(x0 + 1, x0 + w - 1):
        for z in range(z0 + 1, z0 + d - 1):
            if not (x in (x0 + 1, x0 + w - 2) or z in (z0 + 1, z0 + d - 2)):
                continue                            # the middle stays free
            if door and (x == door[0] or z == door[-1]) and abs(x - door[0]) + abs(z - door[-1]) <= 2:
                continue                            # the way in from the door
            cells.append([x, y0, z])
    if door:
        cells.sort(key=lambda c: -(abs(c[0] - door[0]) + abs(c[2] - door[-1])))
    return cells


TRUNK_RX = r"^trunk-"
TRUNK_BAD_FOR = 3 * 3600    # a cell found in a trunk's way is passed over this long: then looked at again (things move —
                            # 19.10 20:4x the player had the cold fire taken out of Смоляной Бор's storehouse)


def trunk_bad(rt):
    """The cells lately found in a trunk's way ([x, y, z, when]); a mark without its time (before 20:4x) is old."""
    now = time.time()
    return [b for b in (rt.flag("trunk-bad") or []) if len(b) > 3 and now - float(b[3]) < TRUNK_BAD_FOR]


def trunk_spots(ctx, bad=()):
    """Where a trunk (a chest of two cells) goes in the village's storehouse: two free cells side by side along a wall,
    its back to the wall, its front to the room — the side suffix names its back, and its second cell is east +z,
    north +x, west −z, south −x (benchmark orientation_rules.json); not where a store stands or a set failed. Far from
    the door first, as storehouse_cells. [[x, y, z, "trunk-<side>"]] — the cell it is set at (the game's controller)."""
    cells = storehouse_cells(ctx)
    rec = ctx.done("storehouse")
    plan = ctl.read_json(os.path.join(ctx.data, "claudebots", str(rec.get("planBot") or ctx.id), "plans",
                                      rec["plan"] + ".json")) if cells else None
    if not cells or not plan:
        return []
    x0, _, z0 = plan["origin"]
    w, d = plan["size"]
    free = {tuple(c) for c in cells}
    for s in ctx.view.get("stores") or []:          # a store's cell, and a trunk's other one (its «cells»)
        free -= {tuple(p[:3]) for p in ([s["pos"]] if s.get("pos") else []) + list(s.get("cells") or []) if isinstance(p, list)}
    free -= {tuple(b[:3]) for b in bad}
    out, used = [], set()
    for x, y, z in (tuple(c) for c in cells):
        for side, other, by_wall in (("north", (x + 1, y, z), z == z0 + 1), ("south", (x - 1, y, z), z == z0 + d - 2),
                                     ("west", (x, y, z - 1), x == x0 + 1), ("east", (x, y, z + 1), x == x0 + w - 2)):
            if by_wall and (x, y, z) in free and other in free and not {(x, y, z), other} & used:
                out.append([x, y, z, "trunk-" + side])
                used |= {(x, y, z), other}
                break
    return out


def trunks_set(ctx, rt):
    """A trunk carried (a chest of two cells: 19.10 e366 e385, Михаил's four for Смоляной Бор — «no store with room for
    trunk-east», the build «takes more than one cell», handed to Богумила, carried since): set in the village's storehouse
    as a store, one at a time, before the bag is tidied — it is room, not a thing to put away."""
    if not ctx.count(TRUNK_RX) or getattr(ctx, "vid", None) is None or not hasattr(rt, "flag"):
        return
    spots = trunk_spots(ctx, trunk_bad(rt))
    if not spots:
        return
    spot = spots[0]
    x, y, z = spot[:3]
    other = {"north": [x + 1, y, z], "south": [x - 1, y, z], "west": [x, y, z - 1], "east": [x, y, z + 1]}[spot[3].split("-")[1]]

    def placed(r, c, msg, spot=spot, other=other):
        village.add_store(c.data, c.id, c.name(c.id), spot[:3], "разное: склад-дом", kind="trunk", cells=[spot[:3], other])
        village.diary_add(c.data, c.id, "поставил(а) сундук-ларь в склад (%s)" % " ".join(map(str, spot[:3])))

    def refused(r, c, msg, spot=spot):
        # The cell that is in the way: its other one («takes x y z too: … is there» — a basket off the board), else its own.
        m = re.search(r"takes (-?\d+) (-?\d+) (-?\d+) too", msg or "")
        cell = [int(m.group(1)), int(m.group(2)), int(m.group(3))] if m else list(spot[:3])
        r.set_flag("trunk-bad", (trunk_bad(r) + [cell + [round(time.time())]])[-24:])
    yield Deed("trunk-set", "поставить сундук-ларь в склад", ["build", "cells=" + json.dumps([spot])], night=True,
               ok=r"placed 1|were there already", done=placed, fail=refused)      # (night: inside, as storehouse_fill)


def gone_huts(ctx, rt):
    """Huts taken down (10.10 the admin dismantled Тихон's and Добрыня's by hand to have them rebuilt doors to the
    centre; the residents slept by the fire, «no bed there»): the mod looks at every building box each 2 minutes, and a
    resident's hut box holding a few blocks (grass, things put down) means the home is gone. Its record and the home on
    the board go, so the carpenter drafts and builds a new hut (door to the centre, face_centre)."""
    boxes = (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    huts = rt.st.get("huts") or {}
    for b in boxes:
        owner = str(b.get("owner", ""))
        if b.get("kind") != "hut" or not owner.isdigit() or int(owner) not in ctx.residents():
            continue
        r = int(owner)
        home, rec = ctx.home(r), huts.get(owner)
        if not home or (rec is not None and not rec.get("complete")):
            continue                        # homeless already, or a hut being finished
        if time.time() - (b.get("scanned") or 0) > 900 or b.get("blocks") is None:
            continue
        if rec and (b.get("scanned") or 0) < (rec.get("t") or 0) + 5:
            continue                        # the box was looked at before the hut was (re)built: wait for a fresh look
        x1, _, z1, x2, _, z2 = b["box"]
        if not (x1 - 2 <= home[0] <= x2 + 2 and z1 - 2 <= home[-1] <= z2 + 2):
            continue                        # the box of an older home: this one stands elsewhere
        if b["blocks"] >= GONE_BLOCKS:
            # Standing but hurt (10.10 a stale «Повторить» of the panel's rebuild took Тихон's new hut half down) or
            # without its bed (the bed was left in his hand: «no bed there» at night): built on by its own plan.
            plan = ctl.read_json(os.path.join(plans_of(ctx, ctx.id), "%s.json" % (rec or {}).get("plan"))) \
                if rec and rec.get("plan") else None
            if not plan:
                continue
            snap = ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings", "%s.json" % b.get("id"))) or {}
            bedless = bool(plan.get("bed")) and snap.get("palette") is not None \
                and not any(str(code).startswith("bed-") for code in snap.get("palette") or [])
            if b["blocks"] >= 0.8 * len(plan.get("cells") or []) and not bedless:
                continue

            def damaged(c, owner=owner, bedless=bedless, blocks=b["blocks"], name=b.get("name")):
                rec2 = c.rt.st.setdefault("huts", {}).setdefault(owner, {})
                rec2.update(complete=False, lack="bed-hay-head" if bedless else None)
                village.diary_add(c.data, c.id, "%s: %s — достраиваю по его чертежу" % (
                    name or "дом", "нет лежанки" if bedless and blocks >= GONE_BLOCKS * 3 else "разобран наполовину (%d блоков)" % blocks))
            yield Deed("hut-damaged-" + owner, "дом %s повреждён — достроить" % ctx.name(r), fn=damaged, night=True)
            return

        def forget(c, r=r, owner=owner, blocks=b["blocks"], name=b.get("name")):
            village.clear_home(c.data, r, c.name(r), "%s разобран (в рамке %d блоков)" % (name, blocks))
            c.rt.st.setdefault("huts", {}).pop(owner, None)
            if (c.rt.st.get("hut") or {}).get("for") == r:
                c.rt.st.pop("hut", None)
            village.diary_add(c.data, c.id, "%s разобран — строю новую хижину, дверью к центру" % (name or "Дом"))
        yield Deed("hut-gone-" + owner, "дом разобран: %s — строить заново" % ctx.name(r), fn=forget, night=True)
        return


GONE_BLOCKS = 20        # a hut is 80-odd blocks; fewer than this in its box: taken down


HUT_RINGS = (16, 22, 28)     # how far from the centre a hut may go (and push further out after a draft came too near)
_SPOT_CACHE = {}


def _segments_near(p, segs):
    """The distance from p [x, z] to the nearest of the segments [(a, b, width)], or None."""
    best = None
    for a, b, wd in segs:
        ax, az, bx, bz = a[0], a[-1], b[0], b[-1]
        dx, dz = bx - ax, bz - az
        t = 0.0 if not (dx or dz) else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / float(dx * dx + dz * dz)))
        d = math.dist(p, [ax + t * dx, az + t * dz]) - wd / 2.0
        best = d if best is None or d < best else best
    return best


def hut_spot(ctx, target, push=0):
    """Where a resident's hut goes (the routine's own draft; construct then finds level ground within 16 of it): 12.11
    by the land, not a ring of 22 at fixed angles for every village. Round the centre at 16–28 blocks (further by
    push), each place scored by the terrain snapshot — the ground under a hut's box level, not up on a ridge nor down
    in a hollow, not in water — kept off the roads and paths (on one: no; 3–8 blocks from one: better — a hut by the
    way), off the other homes, plots and buildings (10 blocks), and away from the other homes' directions; the seed of
    the village and the resident breaks ties, so two villages on the same land differ. No snapshot round the village
    (nothing judged): the resident's own direction by the seed, as before but not the same angles for all."""
    import random
    import ridge
    res = ctx.residents()
    i = res.index(target) if target in res else 0
    c = ctx.hut_center(target)
    if not ctx.center():
        ring = 8                            # with no village: by the spot it settled on, not 22 blocks off it
        a = (draft_seed(ctx, target) % 360) * math.pi / 180
        return [int(c[0] + (ring + push) * math.cos(a)), int(c[1] + (ring + push) * math.sin(a))]
    data = getattr(ctx, "data", None)
    homes = [ctx.home(x) for x in res if x != target and ctx.home(x)]
    key = (data, getattr(ctx, "vid", None), str(target), push, int(c[0]), int(c[-1]),
           tuple(tuple(int(v) for v in h[::2]) for h in homes))
    hit = _SPOT_CACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        return list(hit[1])
    rng = random.Random(draft_seed(ctx, target))
    a0 = rng.random() * 2 * math.pi
    # What is in the way: other homes, the board's plots, the buildings' boxes; the roads and paths (the board's road
    # projects, the buildings' road and path boxes).
    taken = [[h[0], h[-1]] for h in homes]
    boxes = []
    for pl in (ctx.view.get("plots") or []) if isinstance(getattr(ctx, "view", None), dict) else []:
        ar = pl.get("area")
        if isinstance(ar, list) and len(ar) == 4 and str(pl.get("for") or "") != str(target):
            boxes.append(ar)
    segs = []
    board = (ctl.read_json(os.path.join(data, "claudebots", "buildings.json")) or {}) if data else {}
    for b in board.get("boxes") or []:
        bx = b.get("box") or []
        if len(bx) != 6:
            continue
        if b.get("kind") in ("road", "path"):
            segs.append(([bx[0], bx[2]], [bx[3], bx[5]], 1))
        elif b.get("kind") != "takedown":
            boxes.append([bx[0], bx[2], bx[3], bx[5]])
    for p in (ctx.view.get("projects") or []) if isinstance(getattr(ctx, "view", None), dict) else []:
        r = p.get("road") or {}
        if p.get("state") != "dropped" and r.get("start") and r.get("end"):
            segs.append((r["start"], r["end"], int(r.get("width") or 2)))
    ref = ridge.ref_of(data, c, ctx.home(target)) if data else None
    home_angles = [math.atan2(h[-1] - c[-1], h[0] - c[0]) for h in homes]
    best = None
    for k in range(16):
        a = a0 + k * math.pi / 8
        for ring in HUT_RINGS:
            r = ring + push
            p = [c[0] + r * math.cos(a), c[-1] + r * math.sin(a)]
            if any(math.dist(p, t) < 10 for t in taken):
                continue
            if any(b[0] - 4 <= p[0] <= b[2] + 4 and b[1] - 4 <= p[1] <= b[3] + 4 for b in boxes):
                continue
            road = _segments_near(p, segs) if segs else None
            if road is not None and road < 2.5:
                continue                    # not on a road or a path
            score = rng.random() * 1.5
            gs = [ridge.ground(data, p[0] + dx, p[1] + dz) for dx, dz in ((0, 0), (-3, -3), (3, -3), (-3, 3), (3, 3))] \
                if data else [None]
            gs = [g for g in gs if g is not None]
            if gs:
                if ridge.wet(data, p[0], p[1]):
                    continue
                if ref is not None and ridge.high(data, p[0], p[1], ref, y=max(gs)):
                    continue
                score += 3 * (max(gs) - min(gs)) + (0.5 * abs(sum(gs) / len(gs) - ref) if ref is not None else 0)
            if road is not None and road <= 8:
                score -= 3                  # by the way
            # away from the other homes' directions (a village round its square, not all huts on one side)
            if home_angles:
                gap = min(abs((a - h + math.pi) % (2 * math.pi) - math.pi) for h in home_angles)
                score += max(0.0, (math.pi / 4 - gap)) * 4
            score += (ring - HUT_RINGS[0]) * 0.1
            if best is None or score < best[0]:
                best = (score, p)
    if best is not None:
        spot = [int(best[1][0]), int(best[1][1])]
    else:                                   # everything round taken: the resident's own direction, a little further
        a = a0 + i * 2 * math.pi / max(3, len(res))
        spot = [int(c[0] + (HUT_RINGS[-1] + push) * math.cos(a)), int(c[1] + (HUT_RINGS[-1] + push) * math.sin(a))]
    _SPOT_CACHE[key] = (time.time(), spot)
    return spot


def face_centre(ctx):
    """The hut's door towards the village's centre (the admin's wish, 10.10: Тихон's and Добрыня's doors looked away
    from the square): construct picks the side looking best at it."""
    c = ctx.hut_center()
    return ["face=%d,%d" % (int(c[0]), int(c[-1]))] if c else []


# ---- the board's projects: buildings the village wants (village.py; 11.10 «новые специализированные и декоративные
# постройки под возникающие задания и цели»). Anyone posts them; the carpenter drafts (his agent draws, else the
# architect), gets the materials and builds them one at a time, the most urgent first, like the huts.

PROJECT_KINDS = {           # a project's kind -> the architect's kind, the ring round the centre it goes in (blocks)
    "woodshed": ("woodshed", (10, 18)), "storehouse": ("storehouse", (9, 25)), "stall": ("stall", (8, 14)),
    "shelter": ("shelter", (14, 40)), "kilnshed": ("kilnshed", (14, 30)), "hut": ("hut", (14, 40)),
    "house": ("house", (14, 40)), "longhouse": ("longhouse", (20, 45)), "workshop": ("workshop", (40, 60)),
    "smithy": ("smithy", (40, 60)), "coop": ("coop", (40, 62)), "barn": ("barn", (40, 66)), "pen": ("pen", (40, 66)),
    "benches": ("benches", (0, 3)), "yard": ("yard", (14, 40)), "works": ("works", (0, 60)),
}
PROJECT_ALIASES = {"навес": "shelter", "кузня": "smithy", "кузница": "smithy", "курятник": "coop", "амбар": "barn",
                   "сарай": "barn", "мастерская": "workshop", "дровяник": "woodshed", "лавка": "stall", "рынок": "stall",
                   "дом": "house", "изба": "house", "хижина": "hut", "склад": "storehouse", "обжиговая": "kilnshed",
                   "pottery": "kilnshed", "forge": "smithy", "market": "stall", "shed": "shelter", "chapel": "house",
                   "часовня": "house", "баня": "hut", "bathhouse": "hut", "tavern": "longhouse", "корчма": "longhouse",
                   "загон": "pen", "изгородь": "pen", "огород": "pen", "garden": "pen", "fence": "pen", "двор": "yard"}
RING_WORDS = {"центр": (8, 14), "склад": (9, 18), "дома": (14, 40), "мастерские": (40, 66), "вырубка": (70, 100)}
OPEN_OPTS = ["beams=none"]                                   # a canopy: no door, no chimney
CLOSED_OPTS = ["door=crude", "beams=none", "chimney=none", "roofshape=gable"]


def project_id(target):
    """The board's project id of a building target "p<id>", or None (a hut's resident, the storehouse)."""
    t = str(target)
    return int(t[1:]) if t[:1] == "p" and t[1:].isdigit() else None


def project_of(ctx, target):
    pid = project_id(target)
    if pid is None:
        return None
    for v in [ctx.view] if hasattr(ctx, "view") else []:
        for p in v.get("projects") or []:
            if p["id"] == pid:
                return p
    return None


def project_title(ctx, target):
    p = project_of(ctx, target)
    return p.get("title") if p else None


from plandoor import plan_door  # noqa: E402 — a plan's door the one way (e307)


def door_yards(ctx, skip=None, only=None):
    """The cells straight out of every boxed building's door (4 out, and one aside for the first two): what a new
    building must keep off (11.10 Тихон's woodshed went up on the step of Ждана's door). {(x, z): building name}."""
    out = {}
    boxes = (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    for b in boxes:
        name = b.get("plan")
        if not name or name == skip or (only and name != only):
            continue
        plan = None
        for d in [plans_dir(ctx)] + [plans_of(ctx, r) for r in ctx.residents()]:
            plan = ctl.read_json(os.path.join(d, name + ".json"))
            if plan:
                break
        door = (plan or {}).get("door") or {}
        if isinstance(door, list):   # a cellar keeps its door as a bare position, its steps go out to the plan's side
            door = {"at": door, "side": plan.get("side")}   # (19.10 Смоляной Бор: cellar-1 crashed every check_design)
        if not door.get("at"):
            continue
        ox, oz = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(door.get("side"), (0, 0))
        x, z = door["at"][0], door["at"][-1]
        for k in range(1, 5):
            out[(x + ox * k, z + oz * k)] = b.get("name") or name
            if k <= 2:
                out[(x + ox * k + oz, z + oz * k + ox)] = b.get("name") or name
                out[(x + ox * k - oz, z + oz * k - ox)] = b.get("name") or name
    return out


def dismantle_plan(ctx, name):
    """A plan taken down top-down (its cells, door and bed): <name>-dismantle in the carpenter's plans; its name."""
    plan = ctl.read_json(os.path.join(plans_dir(ctx), name + ".json")) or {}
    cells = [c[:3] for c in plan.get("cells") or []]
    for key, fields in (("door", ("at",)), ("bed", ("head", "feet"))):
        for f in fields:
            v = (plan.get(key) or {}).get(f)
            if isinstance(v, list):
                cells.append(v[:3])
                if key == "door":
                    cells.append([v[0], v[1] + 1, v[2]])
    seen, dig = set(), []
    for c in sorted(cells, key=lambda c: (-c[1], c[0], c[2])):
        if tuple(c) not in seen:
            seen.add(tuple(c))
            dig.append(c)
    out = name + "-dismantle"
    with open(os.path.join(plans_dir(ctx), out + ".json"), "w", encoding="utf-8") as f:
        json.dump({"kind": "dismantle", "name": out, "of": name, "dig": dig}, f, ensure_ascii=False)
    return out


def project_undo(ctx, rt, t, rec, p):
    """A project dropped, or to be drawn again elsewhere (redo, the admin's or the agent's word): what of it stands is
    taken down (only the blocks of its plan), the record forgotten; a redo goes back to its design."""
    name = (rec.get("plan") if rec else None) or (p or {}).get("plan")     # (a finished one moved: its own plan)
    pid = project_id(t)
    title = (p or {}).get("title") or t

    def undone(r, c, msg, t=t, pid=pid, name=name, redo=bool((p or {}).get("redo"))):
        (r.st.get("huts") or {}).pop(t, None)
        if (r.st.get("hut") or {}).get("for") == t:
            r.st.pop("hut", None)
        d = r.st.get("design") or {}
        if d.get("for") == t:
            r.st.pop("design", None)
        r.set_flag("hut-at-%s" % t, None)
        if name:
            r.st.setdefault("design-bad", []).append(name)
        if redo:
            village.project_set(c.data, pid, c.name(c.id), state="design", redo=False, plan="", at=[])
            village.diary_add(c.data, c.id, "«%s»: разобрал начатое, начерчу на новом месте" % title)
        else:
            village.diary_add(c.data, c.id, "«%s» отменён: разобрал начатое" % title)
    if not name:
        return Deed("proj-forget-" + t, "забыть заказ «%s»" % title, night=True, fn=lambda c: undone(c.rt, c, ""))
    dis = dismantle_plan(ctx, name)
    return Deed("proj-undo-" + t, "разобрать начатое: «%s»" % title,
                ["dig", "plan=" + dis, "takedown=true", "pickup=true", "only=log-placed-|logquad-|slantedroofing|firewood|door-|bed-|plank|thatch|wattle|fence|daub-"],
                done=undone, fail=undone)


def plan_replaced(ctx, rt, t, rec, p):
    """The board's project drawn anew (16.11 «Проба» заказ 183: the elder asked a stone hall 9×7 in place of the maple
    longhouse begun — 29 of 161 cells up, the board's plan replaced): the old plan's blocks taken down into the bag (only
    the building's own pieces), its frame dropped, then the record goes on by the board's new plan and place."""
    old, new = rec.get("plan"), p.get("plan")
    title = p.get("title") or t

    def switched(r, c, msg, t=t, old=old, new=new, at=p.get("at")):
        h = (r.st.get("huts") or {}).get(t)
        if h is not None:
            for k in ("lack", "left", "clear", "claimed", "wait", "waitSaid", "resumeAttempt"):
                h.pop(k, None)
            h.update(plan=new, at=list(at) if at else h.get("at"), complete=False)
        r.st.setdefault("design-bad", []).append(old)
        try:
            import halfbuilt
            halfbuilt.drop_box(c, old, owner=t)
        except Exception:      # noqa: BLE001 — the frame stays a while: the panel drops one with no plan
            pass
        village.diary_add(c.data, c.id, "«%s»: начатое по старому чертежу %s разобрано, строю по новому %s" % (title, old, new))
    path = os.path.join(plans_dir(ctx), (old or "") + ".json")
    oldplan = ctl.read_json(path) if os.path.exists(path) else None
    if not oldplan:
        return Deed("proj-switch-" + t, "«%s»: новый чертёж %s" % (title, new), night=True,
                    fn=lambda c: switched(c.rt, c, ""))
    # Only the cells where the census sees that very piece of the old plan (strict, snow aside): a block someone else set
    # in its box, another wood, anything not of this plan stays (halfbuilt's takedown, 14.11 review).
    import halfbuilt
    cells = halfbuilt.plan_cells(oldplan)
    laid, covered = halfbuilt.census_look(cells, halfbuilt.census(ctx.data), strict=True)
    if covered < len(cells):
        return None                         # (the frame not seen whole by a fresh census: asked again next look)
    if not laid:
        return Deed("proj-switch-" + t, "«%s»: от старого чертежа ничего не стоит — новый %s" % (title, new), night=True,
                    fn=lambda c: switched(c.rt, c, ""))
    dis = old + "-dismantle"
    with open(os.path.join(plans_dir(ctx), dis + ".json"), "w", encoding="utf-8") as f:
        json.dump({"kind": "dismantle", "name": dis, "of": old,
                   "dig": [list(c) for c in sorted(laid, key=lambda c: (-c[1], c[0], c[2]))]}, f, ensure_ascii=False)
    return Deed("proj-switch-" + t, "«%s» по новому чертежу: разобрать начатое по старому (%s, %d блоков)" % (title, old, len(laid)),
                ["dig", "plan=" + dis, "takedown=true", "pickup=true",
                 "only=log-placed-|logquad-|slantedroofing|firewood|door-|bed-|plank|thatch|wattle|fence|daub-"],
                done=switched, fail=switched)


def project_kind(p):
    k = str(p.get("kind") or "").lower()
    k = PROJECT_ALIASES.get(k, k)
    return k if k in PROJECT_KINDS else "house"


def project_spot(ctx, rt, p, ring, push=0):
    """Where a project goes: its own wish (near), else the spot on its ring furthest from what stands (buildings' boxes,
    stores, plots, homes), checked every 22.5 degrees; further out after a draft came too near. Ring «склад»: round the
    storehouse (a woodshed by the stores), not round the centre."""
    if p.get("near"):
        return [int(p["near"][0]), int(p["near"][-1])]
    c = ctx.center()
    lo, hi = ring
    sh = ctx.done("storehouse")
    if p.get("ring") == "склад" and isinstance(sh, dict) and sh.get("at"):
        c, lo, hi = [sh["at"][0] + 3, sh["at"][-1] + 3], 7, 11
    r = min(hi, (lo + hi) / 2.0 + push)
    taken = []
    boxes = (ctl.read_json(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    for b in boxes:
        bx = b.get("box") or []
        if len(bx) == 6:
            taken.append([(bx[0] + bx[3]) / 2.0, (bx[2] + bx[5]) / 2.0])
    taken += [[s["pos"][0], s["pos"][-1]] for s in ctx.view.get("stores") or []]
    taken += [[(pl["area"][0] + pl["area"][2]) / 2.0, (pl["area"][1] + pl["area"][3]) / 2.0] for pl in ctx.view.get("plots") or []]
    taken += [[h[0], h[-1]] for h in (ctx.home(x) for x in ctx.residents()) if h]
    for q in (village.projects(ctx.view) or []):
        if q is not p and q.get("at"):
            taken.append([q["at"][0], q["at"][-1]])
    best, score = None, -1
    for k in range(16):
        a = math.radians(22.5 * k + 11.25 * (p["id"] % 2) + 7 * push)
        spot = [int(c[0] + r * math.cos(a)), int(c[1] + r * math.sin(a))]
        d = min([math.dist(spot, t) for t in taken] or [99])
        if d > score:
            best, score = spot, d
    return best


def project_spec(ctx, rt, p, wood):
    """How hut() drafts and builds a project: the architect's kind and options, its place, seed and names."""
    kind = project_kind(p)
    ak, ring = PROJECT_KINDS[kind]
    ring = RING_WORDS.get(p.get("ring") or "", ring)
    target = "p%d" % p["id"]
    push = rt.flag("hut-push-%s" % target, 0)
    title = p.get("title") or kind
    opts = list(OPEN_OPTS) if ak in ("shelter", "smithy", "kilnshed", "stall", "pen", "benches", "yard") \
        else draft_opts(ctx, target, ak, sized=False)
    if p.get("gate"):
        opts.append("gate=%d,%d" % tuple(p["gate"][:2]))
    if p.get("size"):
        opts.append("size=%d,%d" % tuple(p["size"][:2]))
    if p.get("furnishing") == "dining":
        opts.append("furnishing=dining")
    at = list(p["at"]) if p.get("at") and len(p["at"]) == 3 and ak == "yard" else None
    if ak == "benches":
        # Round the village's fire: its cell (the board's campfire x, z; the ground's height from the census's centre).
        fire = ctx.done("campfire")
        cen = next((a.get("center") for a in (ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}).get("areas") or []
                    if a.get("key") == "village-%s" % ctx.vid), None)
        if not fire or not cen:
            return None
        at = [int(fire[0]), int(cen[1]) + 1, int(fire[-1])]
    around = p.get("around")
    if ak == "pen" and isinstance(around, list) and len(around) == 4:
        # A fence round a garden already tilled (livestock.fence_deed: hares about it): its edge a block outside the beds,
        # not a new place round about (the size is the beds' and two). Three drafts there that did not do: left.
        # Three drafts that did not do: a rest of 30 min, then tried again — not left for good (12.11 «Проба» e16: the
        # elder's garden fence was left after three drafts that failed on the mod's scan limit, then on the old rule of
        # rise; the ground changes, a bush is cut, the code is mended).
        if push >= 24:
            left = rt.flag("pen-left-%s" % target)
            if left is not None and time.time() - float(left) < 1800:
                return None
            rt.set_flag("pen-left-%s" % target, time.time())
            rt.set_flag("hut-push-%s" % target, 0)
            push = 0
        cen = next((a.get("center") for a in (ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}).get("areas") or []
                    if a.get("key") == "village-%s" % ctx.vid), None)
        # (its height: the village's ground, moved up or down by the draft when the garden's land was out of the scan)
        at = [min(around[0], around[2]) - 1, int((cen or [0, 116, 0])[1]) + 1 + int(rt.flag("pen-dy-%s" % target, 0) or 0),
              min(around[1], around[3]) - 1]
    import stylework
    clay = stylework.clay_of((ctx.view or {}).get("style"), village.village_of(ctx.board, ctx.vid)
                             if getattr(ctx, "board", None) and getattr(ctx, "vid", None) is not None else None)
    return {"kind": ak, "opts": opts, "near": project_spot(ctx, rt, p, ring, push), "seed": draft_seed(ctx, target), "at": at,
            "nodesign": ak in ("benches", "yard", "pen"),     # a fence: nothing to invent (11.10 Тихон's agent drew a roofed shed for it)
            # The village architect's plan (village_architect.py, 17.11 the player's decision 7): drawn already, built as it is.
            "plan": p.get("plan") if p.get("architect") and p.get("plan") else None, "planBot": p.get("planBot"),
            # A fire's canopy: tiles of the village's own clay (12.11: was always red), else the style's roof.
            "roof": p.get("roof") or ("clay:%s" % stylework.CLAY_ROOF.get(clay, clay) if ak in ("smithy", "kilnshed") and clay
                                      else None),
            "walls": "wattle:sticks" if str(p.get("material") or "") in ("wattle", "плетень")
            or re.search(r"плетн|плетён|wattle", p.get("title") or "", re.I) else None,
            "of": "«%s»" % title, "what": "«%s»" % title, "min": 0 if ak in ("benches", "yard") or p.get("central") else max(6, ring[0] - 3),
            "ask": "«%s» (%s%s; заказал %s)" % (title, p.get("why") or "постройка для деревни",
                                                ", внутри потом: " + ", ".join(p["fill"]) if p.get("fill") else "",
                                                p.get("forName") or p.get("for"))}


# ---- a cellar cut into the rock (11.10, the admin: deep, in the rock, by Ждана's house; cellar.make_rock_plan) ----
# A board project of kind "cellar" with at=[x0, g, z0] (the room's north-west corner, g the ground's top block) and
# side (where the shaft is): the ground over it dug by the carpenter, the rock by the crafter (a copper pickaxe: a want
# "dig:<plan>-stone", Добрыня's routine digs it), gaps round it lined, a ladder down the shaft, a lid on top; then the
# board's cellar is this one (the old one kept as cellar-old).

GROUND = re.compile(r"^(soil-|forestfloor|gravel-|sand-|tallgrass|snowlayer|packeddirt|rawclay|peat|leaves|fern|flower|loose)")


def rock_cellar_work(ctx, rt, p):
    import cellar
    st = rt.st.setdefault("rockcellar", {})
    if st.get("pid") != p["id"]:
        rt.st["rockcellar"] = st = {"pid": p["id"], "stage": "scan"}
    name = "cellar-p%d" % p["id"]
    at, side = p.get("at"), p.get("side") or "west"
    if not at or len(at) != 3:
        return
    plan = cellar.make_rock_plan(at[0], at[1], at[2], side, int(p.get("depth") or 4), name)
    x0, r0, z0, x1, r1, z1 = plan["room"]
    sx, sz = plan["shaft"]
    box = "box=%d,%d,%d,%d,%d,%d" % (min(x0, sx) - 1, r0 - 1, min(z0, sz) - 1, max(x1, sx) + 1, at[1] + 1, max(z1, sz) + 1)
    if p.get("state") == "idea":
        village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state="build", builder=ctx.id, plan=name, at=at)

    def scanned(r, c, msg):
        cells = cellar.parse_scan(msg or "")
        if cells is None:
            raise RuntimeError("скан не прочитан")
        s = r.st["rockcellar"]
        s["ground"] = [d for d in plan["dig"] if GROUND.match(cells.get(tuple(d)) or "air") and cells.get(tuple(d))]
        s["stone"] = [d for d in plan["dig"] if cells.get(tuple(d)) and not GROUND.match(cells.get(tuple(d)))]
        s["gaps"] = [g[:3] + ["soil-low-none"] for g in cellar.rock_gaps(cells, plan)]
        if s["stage"] == "check":           # after the crafter's digging: rock left — his again; else the gaps, the ladder
            s["stage"] = "rock" if s["stone"] else "line" if s["gaps"] else "ladders"
            if not s["stone"]:              # all dug: the ask is no more (11.10 it stayed while the crafter's pickpaxe
                village.drop_want(c.data, c.id, "dig:%s-stone" % name)     # found nothing left and took that for a failure)
        else:
            s["stage"] = "ground" if s["ground"] else "rock"
        if s["stage"] in ("ground", "rock") and not os.path.exists(os.path.join(plans_dir(c), name + "-stone.json")) or s["stage"] == "rock":
            d = os.path.join(plans_dir(c))
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False)
            stone = dict(plan, name=name + "-stone", dig=s["stone"], cells=[])
            with open(os.path.join(d, name + "-stone.json"), "w", encoding="utf-8") as f:
                json.dump(stone, f, ensure_ascii=False)

    stage = st.get("stage")
    if stage in ("scan", "check"):
        yield Deed("cellar-scan", "осмотреть место погреба", ["scan", box], done=scanned, night=True)
        return
    if stage == "ground":
        yield Deed("cellar-ground", "снять землю над погребом", ["dig", "cells=" + json.dumps(st["ground"], separators=(",", ":")),
                                                                 "pickup=true"], ok=r"dug [1-9]|were there|nothing",
                   done=lambda r, c, msg: r.st["rockcellar"].update(stage="rock"))
        return
    if stage == "rock":
        item = "dig:%s-stone" % name
        mine = [w for w in ctx.view.get("wants") or [] if w.get("for") == ctx.id and w.get("item") == item]
        if mine and not st.get("asked"):
            st["asked"] = time.time()       # (posted again by the crafter's routine, or before a restart)
        if st.get("asked") and (not mine or time.time() - st.get("looked", st["asked"]) > 600):
            st["stage"] = "check"           # the crafter dug it (or gave up), or ten minutes went by: looked at again
            st["looked"] = time.time()
            if not mine:
                st.pop("asked", None)
            return
        if not mine:
            def ask(c):
                village.post_want(c.data, c.id, c.name(c.id), item, 1, "порода под погреб — медной киркой")
                c.rt.st["rockcellar"]["asked"] = time.time()
            yield Deed("cellar-ask-rock", "попросить соседа с медной киркой выкопать породу под погреб", fn=ask, night=True)
        return
    if stage == "line":
        yield Deed("cellar-line", "заделать щели вокруг погреба", ["build", "replace=true", "cells=" + json.dumps(st["gaps"], separators=(",", ":"))],
                   ok=r"placed [1-9]|were there", done=lambda r, c, msg: r.st["rockcellar"].update(stage="ladders"))
        return
    if stage == "ladders":
        n = len(plan["cells"])
        if ctx.count(r"^ladder-stick") < n:
            d = from_store(ctx, "ladder-stick", n - ctx.count(r"^ladder-stick"))
            if d is None:
                if ctx.count(r"^stick$") < 7:
                    d = gather(ctx, "stick", 9)
                else:
                    d = Deed("craft-ladder", "сделать лестницу из палок", ["craft", "what=ladder-stick", "n=%d" % (n - ctx.count(r"^ladder-stick"))])
            if d:
                yield d
            return
        yield Deed("cellar-ladder", "спустить лестницу в погреб", ["build", "plan=" + name], ok=r"placed [1-9]|were there already",
                   done=lambda r, c, msg: r.st["rockcellar"].update(stage="seal"))
        return
    if stage == "seal":
        if not ctx.count(r"^soil-"):
            d = from_store(ctx, "soil", 2)
            if d:
                yield d
            return
        yield Deed("cellar-lid", "закрыть погреб крышкой", ["build", "cells=" + json.dumps(plan["seal"], separators=(",", ":"))],
                   ok=r"placed [1-9]|were there", done=lambda r, c, msg: r.st["rockcellar"].update(stage="done"))
        return
    if stage == "done":
        def finish(c, p=p, plan=plan, name=name):
            old = c.done("cellar")
            if isinstance(old, dict) and not old.get("rock"):
                village.set_done(c.data, c.vid, "cellar-old", old)
            rec = {"state": "sealed", "by": c.id, "planBot": c.id, "plan": name, "at": p["at"], "side": plan["side"], "rock": True,
                   "inside": plan["inside"], "seal": plan["seal"], "door": None, "outside": plan["outside"], "room": plan["room"]}
            village.set_done(c.data, c.vid, "cellar", rec, c.name(c.id), "погреб в породе готов")
            village.project_set(c.data, p["id"], c.name(c.id), state="done", plan=name, at=p["at"], builder=c.id)
            c.rt.st.pop("rockcellar", None)
            village.diary_add(c.data, c.id, "вырыли с соседями погреб в породе: комната 3×3, лестница, крышка сверху")
            c.rt.ask(None, important=True, text="Погреб в породе готов: вход — колодец с лестницей, сверху крышка "
                                                 "(снять, спуститься, закрыть за собой). Скажи соседям по-своему.")
        yield Deed("cellar-done", "погреб готов — записать на доске", fn=finish, night=True)


def cellar_door_work(ctx, rt, p):
    """A project «Вход в погреб с дверью» (kind cellardoor; 13.10: «сделать нормальный вход в погреб с
    деревянной дверью из досок, а то такой погреб совсем не работает»): the village's rock cellar (done["cellar"]: a
    shaft and a soil lid that came off and stayed off) given stairs down to a plank door in its wall
    (cellar.make_door_entrance): the carpenter scans and digs the earth, the rock is asked of whoever has a copper
    pickaxe (a want dig:<plan>-stone, as for the cellar itself), then the ladder comes down, the shaft is filled, the
    door hung, and the board's cellar and its vessels are told: a door now, no lid."""
    import cellar
    rec = ctx.done("cellar")
    if not isinstance(rec, dict) or not rec.get("room") or not rec.get("rock") or not rec.get("at"):
        return
    name = "cellar-door-p%d" % p["id"]
    if isinstance(rec.get("door"), dict):
        if p.get("state") != "done":
            village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state="done", plan=name)
        return
    if not wood_decided(ctx) or not ctx.wood():
        return                              # the plank door is of the village's wood: it waits for the choice (12.11)
    st = rt.st.setdefault("cellardoor", {})
    if st.get("pid") != p["id"]:
        rt.st["cellardoor"] = st = {"pid": p["id"], "stage": "scan"}
    x0, r0, z0, x1, r1, z1 = rec["room"]
    g = int(rec["at"][1])
    box = "box=%d,%d,%d,%d,%d,%d" % (x0 - 8, r0 - 2, z0 - 8, x1 + 8, g + 4, z1 + 8)
    path = os.path.join(plans_dir(ctx), name + ".json")
    if p.get("state") == "idea":
        village.project_set(ctx.data, p["id"], ctx.name(ctx.id), state="build", builder=ctx.id, plan=name, at=rec["at"])

    def scanned(r, c, msg):
        cells = cellar.parse_scan(msg or "")
        if cells is None:
            raise RuntimeError("скан не прочитан")
        s = r.st["cellardoor"]
        plan = ctl.read_json(path) if s["stage"] == "check" else None
        if plan is None:
            boxes = (ctl.read_json(os.path.join(c.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
            taken = [[e["box"][0], e["box"][2], e["box"][3], e["box"][5]] for e in boxes if len(e.get("box") or []) == 6
                     and not (e["box"][0] <= x0 <= e["box"][3] and e["box"][2] <= z0 <= e["box"][5])]     # (not the cellar's own)
            taken += [pl["area"] for pl in c.view.get("plots") or [] if pl.get("area")]
            plan = cellar.make_door_entrance(rec, cells, c.center(), c.wood(), name, taken)
            if plan is None:
                s["stage"] = "nowhere"
                village.diary_add(c.data, c.id, "вход в погреб с дверью: ни с одной стороны ступени не выходят наверх по земле")
                return
            os.makedirs(plans_dir(c), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False)
            with open(os.path.join(plans_dir(c), name + "-door.json"), "w", encoding="utf-8") as f:
                json.dump({"kind": "cellardoor", "name": name + "-door", "cells": [], "door": plan["door"]}, f, ensure_ascii=False)
        left = [d for d in plan["dig"] if not cellar.PASS.match(cells.get(tuple(d), "air")) or cells.get(tuple(d), "").startswith("leaves")]
        s["ground"] = [d for d in left if not cellar.STONE.match(cells.get(tuple(d), "air"))]
        s["stone"] = [d for d in left if cellar.STONE.match(cells.get(tuple(d), "air"))]
        with open(os.path.join(plans_dir(c), name + "-stone.json"), "w", encoding="utf-8") as f:
            json.dump(dict(plan, name=name + "-stone", dig=s["stone"], cells=[]), f, ensure_ascii=False)
        if not s["stone"]:
            village.drop_want(c.data, c.id, "dig:%s-stone" % name)
        s["stage"] = "ground" if s["ground"] else "rock" if s["stone"] else "ladder"

    stage = st.get("stage")
    if stage in ("scan", "check"):
        yield Deed("cellardoor-scan", "осмотреть место для входа в погреб", ["scan", box], done=scanned, night=True)
        return
    plan = ctl.read_json(path) or {}
    if stage == "ground":
        yield Deed("cellardoor-ground", "выкопать ступени к погребу (земля)", ["dig", "cells=" + json.dumps(st["ground"], separators=(",", ":")),
                                                                              "pickup=true"], ok=r"dug [1-9]|were there|nothing",
                   done=lambda r, c, msg: r.st["cellardoor"].update(stage="rock" if r.st["cellardoor"].get("stone") else "check"))
        return
    if stage == "rock":
        item = "dig:%s-stone" % name
        mine = [w for w in ctx.view.get("wants") or [] if w.get("for") == ctx.id and w.get("item") == item]
        if st.get("asked") and (not mine or time.time() - st.get("looked", st["asked"]) > 900):
            st["stage"] = "check"           # dug (the want settled), or a quarter of an hour: looked at again
            st["looked"] = time.time()
            return
        if not mine:
            def ask(c):
                village.post_want(c.data, c.id, c.name(c.id), item, 1, "камень под ступени входа в погреб — медной киркой")
                c.rt.st["cellardoor"]["asked"] = time.time()
            yield Deed("cellardoor-ask-rock", "попросить выкопать камень под ступени в погреб", fn=ask, night=True)
        return
    if stage == "ladder":
        if plan.get("ladder"):
            yield Deed("cellardoor-ladder", "снять лестницу из старого колодца погреба",
                       ["dig", "cells=" + json.dumps(plan["ladder"], separators=(",", ":")), "takedown=true", "pickup=true", "only=ladder"],
                       ok=r"dug \d|nothing|were there", done=lambda r, c, msg: r.st["cellardoor"].update(stage="fill"),
                       fail=lambda r, c, msg: r.st["cellardoor"].update(stage="fill") if "nothing" in (msg or "") else None)
            return
        st["stage"] = "fill"
        return
    if stage == "fill":
        fill = plan.get("fill") or []
        soil = [(code, n) for code, n in ctx.bag() if re.match(r"^soil-.*-none$", code)]
        if sum(n for _, n in soil) < len(fill):
            need = len(fill) - sum(n for _, n in soil)
            yield from_store(ctx, "soil", need) or Deed("cellardoor-soil", "накопать почвы — засыпать старый колодец погреба",
                                                        ["digup", "soil-", "n=%d" % need])
            return
        pool = [code for code, n in soil for _ in range(n)]
        cells = [c[:3] + [pool.pop(0)] for c in fill]
        if cells:
            yield Deed("cellardoor-fill", "засыпать старый колодец погреба", ["build", "cells=" + json.dumps(cells, separators=(",", ":"))],
                       ok=r"placed [1-9]|were there", done=lambda r, c, msg: r.st["cellardoor"].update(stage="door"))
            return
        st["stage"] = "door"
        return
    if stage == "door":
        code = plan_door(plan).get("code") or "door-solid-%s" % ctx.wood()
        if not ctx.count(r"^" + re.escape(code)):
            d = from_store(ctx, code, 1) or makings_short(ctx, code, 1) or Deed("cellardoor-make", "сделать дощатую дверь для погреба",
                                                                                ["craft", "what=" + code, "n=1"])
            yield d
            return

        def hung(r, c, msg):
            if re.search(r"door: (placed|already)", msg or ""):
                r.st["cellardoor"]["stage"] = "done"
        yield Deed("cellardoor-door", "навесить дощатую дверь в погреб", ["build", "plan=" + name + "-door"],
                   ok=r"door: (placed|already)", done=hung)
        return
    if stage == "done":
        def finish(c, p=p, plan=plan, rec=rec, name=name):
            new = dict(rec, door=plan["door"], seal=[], outside=plan["outside"], side=plan["side"], entrance=name)
            village.set_done(c.data, c.vid, "cellar", new, c.name(c.id), "у погреба вход по ступеням и дощатая дверь")
            for s0 in c.view.get("stores") or []:
                if s0.get("cellar") or s0.get("seal"):
                    village.add_store(c.data, s0.get("bot") or c.id, c.name(c.id), s0["pos"], s0.get("holds") or "",
                                      s0.get("kind") or "", place=c.vid, seal=[], outside=plan["outside"], cellar=True)
            village.project_set(c.data, p["id"], c.name(c.id), state="done", plan=name, builder=c.id)
            c.rt.st.pop("cellardoor", None)
            village.diary_add(c.data, c.id, "сделал вход в погреб: ступени вниз и дощатая дверь, старый колодец засыпал")
            c.rt.ask(None, important=True, text="Вход в погреб готов: ступени вниз и дощатая дверь (крышки больше нет — "
                                                 "погреб закрыт дверью, она плотная). Скажи соседям по-своему.")
        yield Deed("cellardoor-done", "вход в погреб готов — записать на доске", fn=finish, night=True)
