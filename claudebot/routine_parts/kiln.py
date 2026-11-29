"""Part of routine.py (stage Д3, 28.11): wares and kilns, vessels, pit scans.

Not importable alone: routine.py executes this file into its own namespace (exec, in the order of routine.PARTS),
so every name here lives in the module `routine`: tests' patch.object(routine, ...) and `routine.X` work as before.
"""
if False:       # never runs: tells the compiler which names routine.py imports, so `re.sub(...)` compiles as in one file
    import collections, json, math, os, re, subprocess, sys, threading, time, ctl, items, jsonio, thresholds, village, smithwork, deliveries, handoffs, effects, eating, roads, materials, lifetree, farmseason
    from plandoor import plan_door


# ---- wares: the crafter's bills. What the neighbours ask for on the board (a want of
# a made thing by its code: shingle-burned-red ×24 for a roof, burnedbrick-red, a flowerpot) and what the agent or the
# admin orders (routine make <ware> [n] [for=Имя] [to=store|x,y,z]) is formed (or crafted) piece by piece, all of it,
# then fired together in a pit kiln (kiln_work), then given (gives() hands a want over) or taken where it was ordered.

# key: (the finished piece, the raw piece, one making, pieces it gives, clay it takes)
WARES = {
    "shingle": (r"^shingle-burned-", r"^shingle-raw-", ["form", "what=shingle", "qty=12"], 12, 6),
    "brick": (r"^burnedbrick-", r"^rawbrick-", ["craft", "what=rawbrick", "n=4"], 4, 16),
    "flowerpot": (r"^flowerpot-.*-fired$", r"^flowerpot-.*-raw$", ["form", "what=flowerpot"], 1, 7),
    "planter": (r"^clayplanter-.*-fired$", r"^clayplanter-.*-raw$", ["form", "what=clayplanter"], 1, 20),
    "crock": (r"^crock-.*-fired$", r"^crock-.*-raw$", ["form", "what=crock", "qty=4"], 4, 16),
    "jug": (r"^jug-.*-fired$", r"^jug-.*-raw$", ["form", "what=jug"], 1, 8),
    "bowl": (r"^bowl-.*-fired$", r"^bowl-.*-raw$", ["form", "what=bowl", "qty=4"], 4, 12),
    "pot": (r"^claypot-.*-fired$", r"^claypot-.*-raw$", ["form", "what=claypot"], 1, 12),
    "wateringcan": (r"^wateringcan-.*-fired$", r"^wateringcan-.*-raw$", ["form", "what=wateringcan"], 1, 12),
}
WARE_RU = {"shingle": "черепица", "brick": "кирпич", "flowerpot": "цветочный горшок", "planter": "кашпо", "crock": "крынка",
           "jug": "кувшинчик", "bowl": "миска", "pot": "горшок", "wateringcan": "лейка"}
WARES.update({key: (smithwork.exact(spec[0]), r"(?!)", ["smith", "recipe=" + spec[2]], spec[3], 0)
              for key, spec in smithwork.PRODUCTS.items()})
WARE_RU.update({"saw": "пила", "nails": "гвозди и скобы", "chisel": "долото", "plate": "медная пластина"})
# The colour of the clay a wanted piece is of (the fired colour of a red clay pot is earthyorange; a blue clay shingle
# fires black).
WARE_CLAY = {"red": "red", "earthyorange": "red", "blue": "blue", "black": "blue", "fire": "fire"}


def ware_of(code):
    """The ware a wanted code is (shingle-burned-red → shingle), or None."""
    for key, (fired, raw, *_rest) in WARES.items():
        if re.search(fired, code or "") or re.search(raw, code or ""):
            return key
    return None


def ware_orders(ctx, rt):
    """The open orders of wares: the neighbours' wants of made things (oldest first), then the bills — by priority, 1
    first (a bill's own `prio`, or the agent's word in routine.json bills-prio: handles_craft `forge|pottery первым N`,
    a want's under «#<id>»); 3 when none is set, and the same priority keeps that order."""
    pr = rt.st.get("bills-prio") or {}

    def rank(key, own=3):
        v = pr.get(key, own)
        return v if type(v) is int and 1 <= v <= 5 else 3
    out = []
    for w in ctx.view["wants"]:
        if w["for"] == ctx.id or int(w["for"]) not in ctx.entries:
            continue
        key = ware_of(w["item"])
        if key:
            out.append({"ware": key, "n": int(w["n"]), "code": w["item"], "for": int(w["for"]), "src": "want", "id": w["id"],
                        "why": w.get("why") or "", "prio": rank("#%s" % w["id"])})
    for b in rt.st.get("bills") or []:
        out.append(dict(b, src="bill", prio=rank(b.get("id"), b.get("prio", 3))))
    out.sort(key=lambda o: o["prio"])
    return out


def ware_colour(o):
    m = re.search(r"-(red|earthyorange|blue|black|fire)(-|$)", o.get("code") or "")
    return WARE_CLAY.get(m.group(1)) if m else None


def in_kilns(rt, key):
    return sum(int((k.get("wares") or {}).get(key, 0)) for k in rt.flag("kilns") or [])


def wares(ctx, rt):
    """The next piece of the first open order that is not formed yet (clay from the store first)."""
    import warebatch
    orders = ware_orders(ctx, rt)
    shingle_seen = False
    wanted = {}                                 # the pieces of a ware all open orders so far take (one pool serves them all)
    for o in orders:
        if o["ware"] == "shingle":
            if not shingle_seen:
                shingle_seen = True
                batch = warebatch.shingle_plan(ctx, rt, orders)
                if batch is not None:
                    yield batch
                    return
            continue
        fired, raw, how, per, clay_n = WARES[o["ware"]]
        wanted[o["ware"]] = wanted.get(o["ware"], 0) + o["n"]
        if how[0] == "smith":
            yield from smithwork.plan(ctx, rt, o["ware"], wanted[o["ware"]])
            continue
        have = ctx.count(fired)
        if have + ctx.count(raw) + in_kilns(rt, o["ware"]) >= wanted[o["ware"]]:
            continue                            # made or being fired: the next order
        # Made already and lying in the village's stores (13.10: 22 crocks, 10 bowls, 4 pots there while new ones were
        # formed for every want and bill): taken from there, then handed over as made ones are (gives()).
        if how[0] != "smith":
            code_in, n_in = stored_code(ctx, fired)
            if code_in and n_in > 0:
                d = from_store(ctx, code_in, min(n_in, wanted[o["ware"]] - have))
                if d:
                    yield d
                    return
        colour = ware_colour(o)
        thing = o.get("code") or o["ware"]
        if colour and not materials.allowed("clay-" + colour, thing):
            colour = None                       # fire clay is kept (materials.py): an ordinary piece of red or blue
        clay_rx = r"^clay-%s$" % colour if colour else materials.rx("clay", thing) if not clay_none(ctx) else clay_ok(ctx)
        if ctx.count(clay_rx) < clay_n:
            left = o["n"] - have - ctx.count(raw)
            d = from_store(ctx, "clay-" + colour if colour else "clay", min(64, clay_n * max(1, -(-left // per)) + 4))
            if d:
                yield d
            return                              # no clay to be had: what is formed gets fired meanwhile
        code, _ = ctx.best(clay_rx)
        if how[0] == "craft" and o["ware"] == "brick" and code:
            how = ["craft", "what=rawbrick-" + code.split("-")[1]] + how[2:]     # the bricks of that clay, not any
        f = o.get("for")
        whom = (ctx.name(f) if isinstance(f, int) or str(f).isdigit() else str(f)) if f else ("двери домов" if o.get("to") == "doors" else "склад")
        yield Deed("ware-%s" % o["ware"], "сделать: %s (для %s, %d из %d)" % (WARE_RU.get(o["ware"], o["ware"]), whom, have + ctx.count(raw), o["n"]),
                   how + ["clay=" + code.split("-")[1]] if how[0] == "form" else how, ok=r"formed|crafted [1-9]", night=how[0] == "craft")
        return


def door_cells(ctx):
    """A cell by every resident's hut door (outside, beside the doorway, on the side away from the path), for a flowerpot."""
    out = []
    for r in ctx.residents():
        door = plan_door(hut_plan(ctx, r))
        at, side = door.get("at"), door.get("side")
        o = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}.get(side)
        if not at or not o:
            continue
        out.append([at[0] + o[0] + o[1], at[1], at[2] + o[1] + o[0]])     # a step out of the door, then a step aside
    return out


def close_errand(c, what, whom=None):
    """The agent's own errand that a finished order did (11.10 «крынки ×4 для Жданы» stayed on Добрыня's list an hour
    after they were given): taken off, the diary says so."""
    stem = (what or "")[:5].lower()
    for it in village.todo_list(c.data, c.id):
        text = (it.get("text") or "").lower()
        if stem and stem in text and (not whom or str(whom)[:4].lower() in text or str(it.get("for") or "") == str(whom)):
            village.todo_done(c.data, c.id, it["id"], "сделал распорядок")
            return


def wares_out(ctx, rt):
    """A bill whose pieces are all fired: taken to whom or where it was ordered (a want is handed over by gives()); the
    first by ware_orders' priority (the pieces of one ware go to the bill put first)."""
    first = [o.get("id") for o in ware_orders(ctx, rt) if o["src"] == "bill"]
    for b in sorted(rt.st.get("bills") or [], key=lambda b: first.index(b.get("id")) if b.get("id") in first else len(first)):
        fired = WARES[b["ware"]][0]
        code, have = ctx.best(fired)
        if have < b["n"] or not code:
            continue
        bid = b["id"]

        def receipt(mode, args, bid=bid):
            return lambda rr, c, msg: deliveries.apply(rr, c, bid, mode, args, msg)
        to = b.get("cells-left", b.get("to"))
        if to == "doors":
            to = door_cells(ctx)                    # one by every resident's door, outside, beside the doorway
        if isinstance(to, list) and not to and not b.get("for"):
            continue                               # no placement target: keep the order open
        if isinstance(to, list) and not b.get("for") and "cells-left" not in b:
            yield Deed("ware-targets-" + bid, "запомнить места размещения заказа", night=True,
                       fn=lambda c, b=b, to=to: b.update({"cells-left": to[:b["n"]]}))
            return
        if b.get("for"):
            who = b["for"]
            tid = next((r for r in ctx.residents() if ctx.name(r) == who), None)
            if tid is not None and (not handoffs.can_receive(ctx.state(tid)) or ctx.used(tid) >= 16):
                continue                            # a neighbour at work walks away from the giver: when it is free
            args = ["give", "what==" + code, "n=%d" % b["n"], "player=" + who]
            yield Deed("ware-give-%s" % bid, "отдать по заказу: %s ×%d — %s" % (code, b["n"], who),
                       args, night=True, done=receipt("give", args), hold=tid)
        elif isinstance(to, list) and to:
            cells = to[:1]
            args = ["build", "what=" + code, "cells=" + json.dumps(cells, separators=(",", ":"))]
            yield Deed("ware-put-%s" % bid, "поставить по заказу: %s ×%d" % (code, len(cells)),
                       args, ok=r"placed 1 of 1|1 were there already", done=receipt("put", args))
        else:
            # One transfer: putaway can try two containers with the same n.
            stores = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("seal")]
            store = min(stores, key=lambda s: math.dist(ctx.pos(), s["pos"])) if stores and ctx.pos() else None
            args = ["store", "what==" + code, "n=%d" % b["n"]]
            if store:
                args.append("pos=%d,%d,%d" % tuple(store["pos"]))
            yield Deed("ware-store-%s" % bid, "на склад по заказу: %s ×%d" % (code, b["n"]), args,
                       night=True, ok=r"put [1-9]", done=receipt("store", args))
        return


# Where pit kilns may go: rings round the centre (8 ways, from the plaza's edge outwards). Each place is looked at from
# afar first (no tree trunk, log wall or berry bush within 4 blocks: the mod lights no fire by wood) before anyone walks.
KILN_SPOTS = [(int(round(r * math.cos(math.radians(45 * k + 22.5 * (i % 2))))), int(round(r * math.sin(math.radians(45 * k + 22.5 * (i % 2))))))
              for i, r in enumerate((9, 12, 15, 18, 21)) for k in range(8)]
KILNS_AT_ONCE = 10      # kilns burning at the same time (the admin's wish: many pieces fired at once; 12.11 «Проба»: ten vessels)
KILN_ZONE = re.compile(r"обжиг|kiln|печ|гончар")


def kiln_spots(ctx):
    """Where the next pit kilns go, as [x, z]: inside the village's place for firing when the board has one (a plot whose
    purpose says «обжиг», kiln — the admin's wish, 10.10: one place, not a new one every time), every 4 blocks (a kiln
    lights only with nothing that burns within 3 of it, other kilns too); else the rings round the centre."""
    import villageplaces
    if getattr(ctx, "vid", None) is not None:
        import kilnsite                  # the place of the village (13.11): its pits first, then no ring round the centre near a door
        pl = kilnsite.place(ctx)
        if pl:
            return [[s[0], s[2]] for s in kilnsite.free_slots(ctx, getattr(ctx, "rt", None)) or pl["slots"]]
    if a := villageplaces.kiln_area(ctx):
        return [[x, z] for x in range(a[0]+1, a[2], 4) for z in range(a[1]+1, a[3], 4)]
    for p in ctx.view.get("plots") or []:
        if KILN_ZONE.search((p.get("purpose") or "").lower()) and p.get("area"):
            x1, z1, x2, z2 = p["area"]
            spots = [[x, z] for x in range(x1 + 1, x2, 4) for z in range(z1 + 1, z2, 4)]
            if spots:
                return spots
    c = ctx.center()
    ring = [[c[0] + dx, c[1] + dz] for dx, dz in KILN_SPOTS]
    if getattr(ctx, "vid", None) is not None:
        import kilnsite
        zs = kilnsite.zones(ctx)
        ring = [q for q in ring if kilnsite.blocked(ctx, q[0], q[1], zs, margin=1) is None] or ring   # (not at a door, a path, a plot)
    return ring


def dig_orders(ctx, rt):
    """Digging a neighbour asked the crafter for (a want "dig:<plan>" on the board: the rock of a cellar under the soil
    takes a copper pickaxe, which only the crafter has — Тихон, 11.10): the plan's "dig" cells dug with his pickaxe, the
    want settled when it is done."""
    if not ctx.count(r"^pickaxe-(copper|tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)$"):
        return
    for w in ctx.view["wants"]:
        item = str(w.get("item") or "")
        if w["for"] == ctx.id or not item.startswith("dig:"):
            continue
        name = item[4:].strip()
        if name.endswith(".json"):
            name = name[:-5]
        mine = os.path.join(plans_of(ctx, ctx.id), name + ".json")
        drawn = ctl.read_json(mine) if os.path.exists(mine) else None
        if not os.path.exists(mine):
            src = os.path.join(plans_of(ctx, w["for"]), name + ".json")
            drawn = ctl.read_json(src)
            if not drawn:
                continue                            # (no such plan yet: the neighbour is drawing it)
            os.makedirs(os.path.dirname(mine), exist_ok=True)
            with open(mine, "w", encoding="utf-8") as f:
                json.dump(drawn, f, ensure_ascii=False)
        if ctx.used() >= 15:
            return                                  # room for the stones first (the bag is tidied)
        wid = w["id"]

        def dug(r, c, msg, wid=wid, name=name, w=w):
            if re.search(r"\d+ left|stopped|not dug yet", msg or ""):
                return                              # not all of it (11.10 «dug 9 of 22; 13 not dug yet»): again next time
            village.settle_want(c.data, wid, int(w.get("n") or 1), by=c.name(c.id), giver=c.id)
            village.diary_add(c.data, c.id, "выкопал медной киркой породу по плану %s для %s" % (name, c.name(w["for"])))
        order = ["dig", "plan=" + name]
        if drawn and drawn.get("only"):
            order.append("only=" + str(drawn["only"]))  # literal block alternatives; DigSkill does not load this from the plan
        yield Deed("dig-order-%s" % wid, "выкопать породу по плану %s для %s" % (name, ctx.name(w["for"])),
                   order, ok=r"dug \d+ of", done=dug)     # («dug 0 of 22; got nothing»: all open already — done)
        return


def fill_pits(ctx, rt):
    """The holes of pit kilns made outside the place for firing filled with soil, a few at a time (the player, 11.10:
    «Добрыня строит ямы для обжига в рандомных местах и не закладывает их, пол деревни в дырочку»). The holes of the
    kilns made before this is known from the bots' events (once)."""
    if not rt.flag("pits-seeded"):
        rt.set_flag("pits-seeded", True)
        area, burning, holes = kiln_area(ctx), [x.get("pit") for x in rt.flag("kilns") or []], []
        for r in ctx.residents():
            e = ctx.entries.get(r) or {}
            path = os.path.join(ctx.data, *e.get("events", "x").split("/"))
            for p in (path + ".old", path):
                try:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        for m in re.finditer(r"the kiln at (-?\d+) (-?\d+) (-?\d+) burns", f.read()):
                            pit = [int(v) for v in m.groups()]
                            if pit in holes or pit in burning:
                                continue
                            if in_area(area, pit):
                                if pit not in (rt.flag("kiln-yard") or []):
                                    rt.set_flag("kiln-yard", (rt.flag("kiln-yard") or []) + [pit])   # a hole of the yard: used again
                            else:
                                holes.append(pit)
                except OSError:
                    pass
        rt.set_flag("pits-fill", (rt.flag("pits-fill") or []) + [h for h in holes if h not in (rt.flag("pits-fill") or [])])
    import homes
    burning = [x.get("pit") for x in rt.flag("kilns") or []]
    if any(homes.home_place(ctx, p) for p in rt.flag("pits-fill") or []):     # a table top is no kiln's hole
        rt.set_flag("pits-fill", [p for p in rt.flag("pits-fill") or [] if not homes.home_place(ctx, p)])
    todo = [p for p in rt.flag("pits-fill") or [] if p not in burning][:6]
    if not todo:
        return
    soil = ctx.count(r"^soil-.*-none$")
    if soil < len(todo):
        d = from_store(ctx, "soil", len(todo) - soil + 2)
        if d:
            yield d
            return
        if not soil:
            w = want_once(ctx, "soil-low-none", len(todo), "засыпать ямы от печей")
            if w:
                yield w
            return
        todo = todo[:soil]

    def filled(r, c2, msg, todo=todo):
        m = re.search(r"placed (\d+) of", msg or "")
        if m or re.search(r"there already|occupied|not empty", msg or ""):
            r.set_flag("pits-fill", [p for p in (r.flag("pits-fill") or []) if p not in todo])
    yield Deed("fill-pits", "засыпать ямы от печей (%d)" % len(todo),
               ["build", "cells=" + json.dumps([p + ["soil-low-normal"] for p in todo], separators=(",", ":"))],
               ok=r"placed [1-9]|there already", done=filled, fail=filled)


FIRED = re.compile(r"(-fired(-|$)|^shingle-burned-|^burnedbrick-)")


def fired_piles(ctx):
    """Piles (ground storage) in the village's census holding only fired pottery, not where a kiln still burns, nor on a
    resident's table or crockery spot at home (homes.home_place: crockery set down there, not a forgotten kiln)."""
    import homes
    burning = [k.get("pit") for k in (ctx.rt.flag("kilns") or [])] if ctx.rt is not None else []
    emptied = (ctx.rt.flag("kiln-taken-at") or {}) if ctx.rt is not None else {}
    census = ctl.read_json(os.path.join(ctx.data, "claudebots", "stores.json")) or {}
    out = []
    for area in census.get("areas") or []:
        if area.get("key") != "village-%s" % ctx.vid:
            continue
        for st in area.get("stores") or []:
            took_at = emptied.get(",".join(map(str, st.get("pos") or [])))
            if took_at and area.get("t", 0) <= took_at:
                continue                       # this census still describes the load already taken away
            items = st.get("items") or {}
            if st.get("kind") == "pile" and items and all(FIRED.search(k) for k in items) and st.get("pos") not in burning \
                    and not homes.home_place(ctx, st.get("pos")):
                out.append(st)
    return out


def kiln_area(ctx):
    """The village's place for firing (a plot whose purpose says «обжиг»): [x1, z1, x2, z2], or None."""
    import villageplaces
    if a := villageplaces.kiln_area(ctx): return a
    for p in ctx.view.get("plots") or []:
        if KILN_ZONE.search((p.get("purpose") or "").lower()) and p.get("area"):
            return p["area"]
    try:
        import kilnsite                  # the yard found once (13.11): its pits are kept, not filled with soil
        y = kilnsite.yard(ctx)
        if y:
            return [int(y["at"][0]), int(y["at"][2]), int(y["at"][0]) + int(y.get("w") or 11) - 1, int(y["at"][2]) + int(y.get("d") or 11) - 1]
    except Exception:      # noqa: BLE001
        pass
    return None


def in_area(a, p):
    return bool(a and p) and a[0] <= p[0] <= a[2] and a[1] <= p[-1] <= a[3]


def kiln_cold(ctx):
    """The snow time by the game's forecast at the spawn (AdminLink: today's 16:00 below 2 °C, or the game's winter): a
    kiln in the open goes out at the next snowfall, half-burnt (its 20 game hours begin anew at every lighting)."""
    cal = (ctl.read_json(os.path.join(ctx.data, "admin-players.json")) or {}).get("cal") or {}
    home = cal.get("home") or {}
    if home.get("season") == "Winter":
        return True
    day = home.get("day")
    if not day or cal.get("days") is None:
        return False
    return day[int(float(cal["days"])) % len(day)] < 2


def kiln_shed_push(ctx, rt):
    """Rain or snow on the open pits, or the snow time, and no roof over a place for firing wide enough for a fire: the
    kilnshed ordered is hurried (prio 1), or one 9×9 ordered by the place for firing — once in 6 hours."""
    if time.time() - (rt.flag("kiln-shed-push") or 0) < 6 * 3600:
        return None
    sheds = [p for p in village.projects(ctx.view) if p.get("kind") == "kilnshed"]
    if sheds and all(p.get("prio", 3) <= 1 for p in sheds):
        rt.set_flag("kiln-shed-push", time.time())
        return None

    def push(c, sheds=sheds):
        rt.set_flag("kiln-shed-push", time.time())
        if sheds:
            for p in sheds:
                if p.get("prio", 3) > 1:
                    village.project_set(c.data, p["id"], c.name(c.id), prio=1)
            village.diary_add(c.data, c.id, "печи под открытым небом гаснут в дождь и снег — поторопил навес над обжигом (заказ %s)"
                              % ", ".join(str(p["id"]) for p in sheds))
            return
        a = kiln_area(c)
        near = [(a[0] + a[2]) // 2, (a[1] + a[3]) // 2] if a else c.center()
        pid = village.project_add(c.data, c.vid, c.id, "kilnshed", "Безопасная площадка обжига под крышей",
                                  why="ямные печи под открытым небом гаснут в дождь и снег; под черепицей горят в любую погоду; "
                                      "от печи до деревянных опор — четыре блока",
                                  prio=1, near=near, size=[9, 9], roof="clay:red", who=c.name(c.id), growth="safe-kilnshed")
        village.diary_add(c.data, c.id, "печи под открытым небом гаснут в дождь и снег — заказал навес над обжигом (заказ %s)" % pid)
    return Deed("kiln-shed-push", "поторопить навес над обжигом: печи гаснут в дождь и снег", fn=push, night=True, quiet=True)


def kiln_work(ctx, rt):
    """Raw clay pieces fired in pit kilns round the plaza, up to KILNS_AT_ONCE burning at once: a storage vessel fires
    alone on 8 firewood, small pieces 4 at a time on 4; each kiln takes 10 dry grass and 8 sticks (asked for or gathered
    first) and a firestarter to light it. Kilns begun and left (a restart cut the work) are found and finished first;
    every burning kiln remembers its actual contents and reported remaining firing time."""
    import kilnretry
    import warebatch
    kilns = rt.flag("kilns") or []
    if rt.flag("kiln-lit"):                     # the single kiln of an older routine
        kilns.append({"pit": rt.flag("kiln-pit"), "t": rt.flag("kiln-lit")})
        rt.set_flag("kiln-lit", None)
        rt.set_flag("kiln-pit", None)
        rt.set_flag("kilns", kilns)
    finished = warebatch.finished_pits(ctx, rt)
    for kn in kilns:
        if tuple(kn.get("pit") or []) not in finished and time.time() < kn.get("ready", kn["t"] + 1500):
            if "contents" not in kn:
                probe = warebatch.audit(ctx, rt, kn)
                if probe is not None:
                    yield probe
            continue
        pit = kn.get("pit")
        if kilnretry.blocked(rt, pit):
            continue
        # Room in the bag for what comes out first: a crock, a pot, a vessel is one to a place (18.10 e278 Вышата, bag 15
        # of 16, four crocks: one went into the bag, three were lost at the pit's edge).
        need = kiln_places(kn.get("contents"))
        if need and 16 - ctx.used() < need:
            d = copper_room(ctx, places=need)
            if d:
                yield d
                return

        def taken(r, c2, msg, pit=pit):
            if "left in the pit" in (msg or ""):
                return                      # what had no room waits in the pit: taken out once there is room
            kilnretry.clear(r, pit)
            r.set_flag("kilns", [x for x in (r.flag("kilns") or []) if x.get("pit") != pit])
            r.set_flag("formed", None)
            # Its hole: kept for the next kiln in the place for firing, filled with soil anywhere else (the player, 11.10:
            # «пол деревни сейчас в дырочку»).
            if pit and not in_area(kiln_area(c2), pit) and pit not in (r.flag("pits-fill") or []):
                r.set_flag("pits-fill", (r.flag("pits-fill") or []) + [pit])

        def not_yet(r, c2, msg, pit=pit):
            kilnretry.failed(r, c2, msg, pit, "take")
        yield Deed("kiln-take", "забрать обожжённое", ["kiln", "take=true"] + (["at=%d,%d,%d" % tuple(pit)] if pit else []),
                   ok=r"took", done=taken, fail=not_yet)
        return
    # Fired pieces left lying in a pit whose kiln was forgotten (a restart cut its record: 11.10 the hoe's mold lay fired
    # in a pit for an hour while the copper waited for it): the census sees them as a pile — taken out.
    for pile in fired_piles(ctx):
        def took(r, c2, msg, pos=pile["pos"]):
            if pos not in (r.flag("pits-fill") or []) and not in_area(kiln_area(c2), pos):
                r.set_flag("pits-fill", (r.flag("pits-fill") or []) + [pos])
        yield Deed("kiln-leftover", "забрать обожжённое из забытой печи (%s)" % ", ".join(pile["items"])[:60],
                   ["kiln", "take=true", "at=%d,%d,%d" % tuple(pile["pos"])], ok=r"took", done=took, quiet=True)
        return
    # Kilns begun and left (a restart, no fire to light them): looked for round the plaza now and then.
    c = ctx.center()
    if time.time() - (rt.flag("kiln-pits-at") or 0) > 600:
        def pits(r, c2, msg):
            lit_at = [x.get("pit") for x in (r.flag("kilns") or [])]
            found = [[int(m.group(1)), int(m.group(2)), int(m.group(3))]
                     for m in re.finditer(r"(-?\d+) (-?\d+) (-?\d+) pitkiln", msg or "")]
            r.set_flag("kiln-pits", [p for p in found if p not in lit_at])
            r.set_flag("kiln-pits-at", time.time())
        yield Deed("kiln-look", "найти начатые печи у площади", ["find", "what=pitkiln", "x=%d" % c[0], "z=%d" % c[1], "r=30"],
                   night=True, quiet=True, done=pits, fail=lambda r, c2, msg: r.set_flag("kiln-pits-at", time.time()))
        return
    raw = ctx.count(r"-raw(-|$)|^rawbrick-")      # (a raw brick is rawbrick-<clay>)
    begun = rt.flag("kiln-pits") or []
    if (not raw and not begun) or len(kilns) >= KILNS_AT_ONCE:
        return
    # Rain or snow on the open pits (13.10–14.10 Добрыня's kiln in the yard went out on every lighting; the mod now
    # builds and lights none there while it falls): only a roof over the place for firing wide enough for a fire
    # (kiln_spots and kiln_pos point into it) goes on; without one nothing is begun, and the shed is hurried — in the
    # snow time too, when open kilns go out half-burnt.
    import villageplaces
    shed = villageplaces.kiln_area(ctx)
    wet = kilnretry.wet(rt) or bool(kilnretry.rain_hold(ctx))     # (a neighbour's refusal for the rain too — e6)
    if not shed and (wet or kiln_cold(ctx)):
        d = kiln_shed_push(ctx, rt)
        if d:
            yield d
    if wet:
        if not shed:
            return
        begun = [p for p in begun if in_area(shed, p)]
        if not raw and not begun:
            return
    vessel = ctx.count(r"^storagevessel-.*-raw")
    # Something to light it with: a firestarter (a dry grass and two sticks over what the kiln takes).
    if not ctx.count(r"^firestarter"):
        d = stored_firestarter(ctx)
        if d:
            yield d
            return
    if not ctx.count(r"^firestarter") and ctx.count(r"^drygrass$") >= 11 and ctx.count(r"^stick$") >= 10:
        yield Deed("firestarter", "сделать огниво", ["craft", "what=firestarter", "n=1"], night=True)
        return
    fuel_n = 8 if vessel or begun else 4
    for item, n in (("drygrass", 11 if not ctx.count(r"^firestarter") else 10), ("stick", 10 if not ctx.count(r"^firestarter") else 8),
                    ("fuel", fuel_n)):
        if item == "fuel":
            # Peat first (12.11: «лучше накопать торфа»; the game's kiln takes it): the store's, else dug where
            # it is seen; firewood as before when there is none. (The sticks above are the game's own stage of a kiln.)
            if kiln_fuel(ctx, n):
                continue
            short = n - int(ctx.count(PEAT_RX) or 0)
            d = from_store(ctx, "peatbrick", short) or (peat_trip(ctx, short) if peat_free(ctx) else None)
            if d:
                yield d
                return
            item = "firewood"
        short = n - ctx.count(r"^%s$" % item)
        if short <= 0:
            continue
        w = want_once(ctx, item, short, "на ямную печь")
        if w:
            yield w
        d = gather(ctx, item, n)
        if d:
            yield d
        return

    def lit(r, c2, msg):
        warebatch.record(r, c2, msg)
    if not begun and warebatch.preparing(ctx, rt):
        return
    if begun:
        available = [p for p in begun if not kilnretry.blocked(rt, p)]
        if not available:
            return                       # preserve the loaded batch, not a new hole
        pit = available[0]
        yield Deed("kiln-finish", "доделать начатую печь", ["kiln", "at=%d,%d,%d" % tuple(pit), "fuel=" + (kiln_fuel(ctx, fuel_n) or "firewood")], ok=r"burns", done=lit,
                   fail=lambda r, c2, msg, pit=pit: kilnretry.failed(r, c2, msg, pit, "finish"))
        return
    # A pit of the place for firing that is free now: used again (its hole stays there for kilns, no new one dug).
    near = [x["pit"] for x in kilns if x.get("pit")]
    preferred = shed
    yard = [p for p in rt.flag("kiln-yard") or [] if p not in near and (not preferred or in_area(preferred, p))]
    import kilnsite
    at_place = getattr(ctx, "vid", None) is not None and kilnsite.place(ctx) is not None
    if at_place:
        yard = [p for p in yard if kilnsite.in_place(ctx, p)]          # (a pit dug elsewhere before is not «the place»)
    if yard:
        available = [p for p in yard if not kilnretry.blocked(rt, p)]
        if not available:
            return                       # let other work run until a known pit can be retried
        pit = available[0]
        yield Deed("kiln-yard", "обжиг в ямной печи на площадке" + (" (кувшин)" if vessel else ""),
                   ["kiln", "at=%d,%d,%d" % tuple(pit), "fuel=" + (kiln_fuel(ctx, fuel_n) or "firewood")] + (["what=storagevessel"] if vessel else []),
                   ok=r"burns", done=lit,
                   fail=lambda r, c2, msg, pit=pit: kilnretry.failed(r, c2, msg, pit, "yard"))
        return
    # One place for firing in the village (kilnsite.py, 13.11 «Проба»: a kiln lit in front of the cellar's door): a free pit
    # of it, or the place found first (the mod's `site` by the store); never a hole dug where the body happens to stand.
    if getattr(ctx, "vid", None) is not None:
        deeds = list(kilnsite.routine_deeds(
            ctx, rt, lit, ["fuel=" + (kiln_fuel(ctx, fuel_n) or "firewood")] + (["what=storagevessel"] if vessel else []),
            "обжиг в ямной печи на месте обжига" + (" (кувшин)" if vessel else "")))
        if deeds:
            yield deeds[0]
            return
        if at_place or rt.flag("kiln-site-at", 0) > time.time():
            return                       # the place has no free pit now (they burn), or its site is being looked for
    # The next place: not on the cellar, not by a kiln burning, looked at from afar (trunks, log walls, berry bushes, saplings).
    cel = ctx.done("cellar")
    spots = kiln_spots(ctx)
    k = rt.flag("kiln-spot", 0) % len(spots)
    for _ in range(len(spots)):
        kx, kz = spots[k]
        bad = (isinstance(cel, dict) and cel.get("at") and math.dist([kx, kz], [cel["at"][0], cel["at"][-1]]) < 7) \
            or any(math.dist([kx, kz], [p[0], p[-1]]) < 4 for p in near + (rt.flag("kiln-yard") or []))   # (not by a yard pit: its side would open)
        if not bad:
            break
        k = (k + 1) % len(spots)
    rt.set_flag("kiln-spot", k)
    ok = rt.flag("kiln-ok") or [None, 0]
    for stage, what in ((0, "log-"), (1, "fruitingbush"), (2, "sapling")):
        if preferred and stage == 0:
            continue  # Designed posts are four blocks away; native FireRisk still checks the actual pit.
        if ok[0] == k and ok[1] > stage:
            continue

        def looked(r, c2, msg, k=k, stage=stage):
            if re.search(r"-?\d+ -?\d+ -?\d+ (log-|fruitingbush|sapling)", msg or ""):
                r.set_flag("kiln-spot", k + 1)
                r.set_flag("kiln-ok", None)
                r.set_flag("kiln-went", None)
                raise RuntimeError("у места печи дерево, сруб, куст или саженец: следующее место")
            r.set_flag("kiln-ok", [k, stage + 1])
        yield Deed("kiln-check", "осмотреть место под печь издалека", ["find", "what=" + what, "x=%d" % kx, "z=%d" % kz, "r=4"],
                   night=True, quiet=True, done=looked)
        return
    pos = ctx.pos()
    # Walked there once: the kiln goes from where it got (the mod finds a pit within 6 m).
    if pos and math.dist([pos[0], pos[-1]], [kx, kz]) > 3 and rt.flag("kiln-went") != k:
        yield Deed("kiln-go", "к месту печи", ["goto", "x=%d" % kx, "z=%d" % kz, "near=1.5"],
                   done=lambda r, c2, msg, k=k: r.set_flag("kiln-went", k),
                   fail=lambda r, c2, msg, k=k: (r.set_flag("kiln-spot", k + 1), r.set_flag("kiln-went", None), r.set_flag("kiln-ok", None)))
        return

    def unlit(r, c2, msg, k=k):
        if kilnretry.weather(r, msg):
            return                                  # rain or snow, not the place: the same one when the sky clears
        r.set_flag("kiln-spot", k + 1)
        r.set_flag("kiln-went", None)
        r.set_flag("kiln-ok", None)
        r.set_flag("kiln-fails", r.flag("kiln-fails", 0) + 1)
        if r.flag("kiln-fails") % 12 == 0:      # a dozen places would not do: the agent decides
            r.st["aside"]["kiln"] = time.time() + 7200
            r.ask(None, "ямная печь не встала на 12 местах вокруг деревни подряд (%s). Найди место сам: твёрдая "
                        "негорючая земля со всех сторон, без деревьев рядом (go x,z, потом kiln), или отложи (routine skip kiln 240)."
                  % (msg or "")[:160])
    # Peat or firewood, not the charcoal the smelting waits for (11.10 in the sandbox the anvil's mold burnt 14 charcoal:
    # the mod takes the fuel there is most of).
    kiln_at = villageplaces.kiln_pos(ctx, kx, kz) if preferred else None
    yield Deed("kiln", "обжиг в ямной печи" + (" (кувшин)" if vessel else ""), ["kiln", "fuel=" + (kiln_fuel(ctx, fuel_n) or "firewood")] +
               (["at=%d,%d,%d" % tuple(kiln_at)] if kiln_at else []) + (["what=storagevessel"] if vessel else []),
               ok=r"burns", done=lit, fail=unlit)


VESSELS = 4         # storage vessels the village keeps by its store, for anything (and two more in the cellar, for food)
VESSELS_FULL = 4    # more of them while the stores are full (a fired vessel is a store of 12 places)


def have_all(ctx):
    return [x for x in ctx.view["stores"] if (x.get("kind") or "") == "storagevessel"]


def vessel_cell(ctx, rt, store=None):
    """The next place for a vessel by a store (the village's first, a chest; or the one given): beside it, then a step
    further."""
    s = (store or ctx.view["stores"][0])["pos"]
    offs = [(1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (1, 1), (-1, 1), (1, -1), (-1, -1)]
    taken = [list(x["pos"]) for x in ctx.view["stores"]]
    i = rt.flag("vessel-cell", 0) % len(offs)
    for _ in range(len(offs)):                  # not where a store stands already
        cell = [s[0] + offs[i][0], s[1], s[2] + offs[i][1]]
        if cell not in taken:
            return cell
        i = (i + 1) % len(offs)
    return cell


def vessels(ctx, rt):
    """Clay storage vessels for the village's food instead of chests (12 places; grain keeps twice as long in one,
    vegetables a third longer, more in a cellar): 35 clay formed into one (the village's store has clay), fired alone
    in the pit kiln (kiln_work), set down by the store and written on the board as a store of food."""
    import vesselwork
    if rt.flag("vessel-pending"):
        yield vesselwork.verify(ctx, rt)
        return
    if not ctx.view["stores"]:
        return
    cel = ctx.done("cellar")
    # Open for its vessels (state vessels), or the rock cellar shut by its seal (11.10, Тихон's cellar-p145: the seal
    # opened, down the ladder, set in a corner, out and shut again — macros cellarput).
    sealed_rock = isinstance(cel, dict) and cel.get("rock") and cel.get("state") == "sealed" and cel.get("seal")
    # The cellar grows (15.11: «склад в погребе тоже нужно расширять»): finished and its places for food run low
    # (cellarkeep.CELLAR_LOW) — one more vessel into a free cell of its room, shut or not, one resident at a time (claim).
    import cellarkeep
    import cellartree
    try:
        grow = cellarkeep.growable(ctx)
    except Exception:      # noqa: BLE001
        grow = False
    sealed_in = isinstance(cel, dict) and cel.get("state") == "sealed"
    into_cellar = isinstance(cel, dict) and (cel.get("state") == "vessels" or sealed_rock or (grow and sealed_in))
    by_store = [s for s in ctx.view["stores"] if (s.get("kind") or "") == "storagevessel" and not s.get("cellar")]
    in_cellar = [s for s in ctx.view["stores"] if s.get("cellar")]
    # Where the next one goes, the agent's word (handles_craft `vessels`: brain/vessels.json {"to": "cellar" | "store" |
    # <store id>}): the cellar while a corner of it is free, or by the store (the first, or the one named); no word —
    # two in the cellar, the rest by the first store (all the room's cells while the cellar grows).
    to = (ctl.read_json(os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "vessels.json")) or {}).get("to")
    free_cells = cellartree.free_cells(ctx) if isinstance(cel, dict) else []
    corners = len(cellartree.room_cells(cel)) if isinstance(cel, dict) else 0
    room = corners if (to == "cellar" or grow) else 2
    into_cellar = into_cellar and len(in_cellar) < min(room, corners) and bool(free_cells) and to in (None, "cellar")
    near = next((s for s in ctx.view["stores"] if type(to) is int and s.get("id") == to and s.get("pos")), None)
    # The stores full (no room for clay, soil, dry grass — 12.11 «Проба»): a fired vessel by the store is 12 places more,
    # so more of them are kept then.
    full = ctx.done("store-full")
    most = VESSELS + VESSELS_FULL if full and time.time() - float(full) < 2 * 3600 else VESSELS
    if not into_cellar and len(by_store) >= most:
        return
    fired, _ = ctx.best(r"^storagevessel-.*-fired$")
    if fired:
        if into_cellar:                     # the cellar is lined: into a free cell of its room (corners first)
            cell, label = free_cells[0], "в погреб"
        else:
            cell, label = vessel_cell(ctx, rt, near), "у склада" + (" %d" % near["id"] if near else "")
        if into_cellar and (sealed_rock or (sealed_in and cel.get("seal"))):
            argv = ["cellarput", fired, "cell=%d,%d,%d" % tuple(cell[:3])]
        else:
            argv = ["build", "what=" + fired, "cells=[[%d,%d,%d]]" % tuple(cell[:3])]
        yield Deed("vessel-put", "поставить кувшин " + label, argv,
                   ok=r"placed 1 of 1", claim=bool(grow and into_cellar),
                   fail=lambda r, c2, msg: r.set_flag("vessel-cell", r.flag("vessel-cell", 0) + 1) if not into_cellar else None)
        return
    # A raw one made is the next vessel on its way: fired, not another formed (16.11 «Проба»: Забава formed six in two hours
    # with raw ones in her bag and 18 in the store — her `storeall` put them away, the cellar's growth formed again, and in
    # the soul's tree of life nothing fired them: kiln_work is the crafter's role chain only). Its own raw one, or one of
    # its own kiln, goes by the tree «сосуд» (a pit kiln for it, the wait, the take); one lying in the stores is taken out
    # for it; a new one is formed only while none waits anywhere in the village (cellartree.raw_waiting).
    import skilltree
    raw_bag = ctx.count(cellartree.VESSEL_RAW)
    routine_kilns = sum(1 for x in rt.flag("kilns") or [] if x.get("vessel"))
    try:
        import crafttrees
        tree_kilns = crafttrees.in_kilns(ctx, r"^storagevessel-")
    except Exception:      # noqa: BLE001
        tree_kilns = 0
    if routine_kilns or rt.flag("kiln-pits"):
        return                              # fired by kiln_work (its kilns begun to finish first)
    if raw_bag or tree_kilns:
        d = next(iter(skilltree.run(ctx, rt, "сосуд", 1)), None)
        if d is not None:
            yield d
        return
    waiting = cellartree.raw_waiting(ctx)
    if len(have_all(ctx)) >= most + room:
        return
    if waiting:
        code, have = stored_code(ctx, cellartree.VESSEL_RAW)
        d = store_exact(ctx, code, 1) if code and have else None
        if d is not None:
            if d.key.startswith("restock-"):
                d.label = "взять со склада у %s сырой кувшин — обжечь его, а не лепить новый" % d.label.split("(", 1)[-1].rstrip(")")
            yield d
        return                              # (none to take: a neighbour carries it — his to fire)
    if ctx.count(clay_ok(ctx)) < 36:
        # None in the stores: dug (19.10 e352 Вышата with 22 clay, the stores full and none there — no vessel ever).
        d = from_store(ctx, "clay", 40) or gather_land(ctx, "clay", 36 - ctx.count(clay_ok(ctx)))
        if d:
            yield d
        return
    yield Deed("form-vessel", "слепить кувшин-хранилище", ["form", "what=storagevessel"], ok=r"storagevessel",
               claim=bool(grow and into_cellar))


def pit_from_scan(msg):
    """A cell for a pit kiln from a scan's answer (layers y=…, rows north to south, columns west to east, a legend):
    soil or forest floor with firm ground (soil, rock, gravel, clay) on its four sides and below, air or grass above;
    the one nearest the middle. [x, y, z] or None."""
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    legend = {}
    for part in re.split(r"[,;]\s*", (msg or "").split("legend:", 1)[-1].strip()):
        bits = part.strip().split(" ", 1)
        if len(bits) == 2 and len(bits[0]) == 1:
            legend[bits[0]] = bits[1].strip()
    if not m or not legend:
        return None
    x0, z0 = int(m.group(1)), int(m.group(3))
    layers, cur = {}, None
    for line in (msg or "").splitlines():
        t = line.strip()
        ly = re.match(r"^y=(-?\d+)$", t)
        if ly:
            cur = int(ly.group(1))
            layers[cur] = []
        elif cur is not None and t and not t.startswith("legend") and line.startswith("  "):
            layers[cur].append(t)

    def code(x, y, z):
        rows = layers.get(y)
        if not rows or not (0 <= z - z0 < len(rows)) or not (0 <= x - x0 < len(rows[z - z0])):
            return None
        ch = rows[z - z0][x - x0]
        return "air" if ch == "." else "me" if ch in "@P" else legend.get(ch, "?")
    firm = re.compile(r"^(soil-|forestfloor|rock-|gravel-|rawclay|claybricks|cobble|sand-)")
    dig = re.compile(r"^(soil-|forestfloor)")
    def is_firm(c):
        return c is not None and firm.match(c) is not None
    best, bd = None, 1e9
    for y in sorted(layers):
        for zi, row in enumerate(layers[y]):
            for xi, _ in enumerate(row):
                x, z = x0 + xi, z0 + zi
                c = code(x, y, z)
                if not c or not dig.match(c):
                    continue
                if not all(is_firm(code(x + dx, y, z + dz)) for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    continue
                below, above = code(x, y - 1, z), code(x, y + 1, z)
                if not is_firm(below) or not (above in (None, "air") or str(above).startswith("tallgrass")):
                    continue
                d = (xi - 3) ** 2 + (zi - 3) ** 2
                if d < bd:
                    best, bd = [x, y, z], d
    return best


def priority_sitework(ctx, rt):
    """An explicitly more urgent site plan can interrupt a public build without losing its unfinished record.

    Resident homes and equally urgent projects keep their builder. After the site is verified, finish_huts resumes.
    """
    unfinished = {key: rec for key, rec in (rt.st.get("huts") or {}).items() if not rec.get("complete")}
    if not unfinished or any(not key.startswith("p") for key in unfinished):
        return None
    projects = {str(p["id"]): p for p in ctx.view.get("projects") or []}
    running_priority = min(projects.get(key[1:], {}).get("prio", 3) for key in unfinished)
    candidates = [p for p in projects.values() if p.get("workplan") and p.get("state") not in ("done", "dropped")
                  and p.get("builder") in (None, ctx.id) and p.get("prio", 3) < running_priority]
    return min(candidates, key=lambda p: (p.get("prio", 3), p["id"])) if candidates else None
