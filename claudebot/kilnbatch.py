"""Many pit kilns at once (12.11, «Проба»: the elder asked for ten storage vessels fired; Ярополк fired them one at a
time, 40 minutes each — «один в печи обжигается, второй обожгу после него»).

The game burns every pit kiln on its own (BlockEntityPitKiln): as many burn side by side as there are pits. What one
pit takes is the ground storage layout of the raw piece (assets 1.22, the mod's LayCapacity / MaxFireable):
- SingleCenter — one: a storage vessel, a tool mold, a watering can;
- Halves — two ingot molds;
- Quadrants — four small pieces, kinds mixed: bowls, crocks, jugs, cooking pots, crucibles, flower pots, oil lamps;
- Stacking — one stack up to maxFireable: 48 shingles, 12 bricks, 12 refractory bricks, 32 clay tiles.

The mod's `kiln` fills and lights ONE pit (Clay.cs KilnSkill: «up to what one kiln holds»). An agent's `kiln` (no at=,
no take=) with more raw pieces in the bag than one pit takes goes as a chain of kilns: one after another, each into its
own pit (an empty one near, else dug in soil; the mod's FireRisk keeps 3 cells clear of wood, KilnInTheWay off stores
and doors, WetSky / RoofPit as before), every one lit at once, no waiting between — then one wait for all. Pits are
nobody's: an empty pit another resident left is taken before a new one is dug. `kiln take=true` (no at=) likewise
takes out one finished pit after another within 8 m.
"""
import re

RAW = re.compile(r"-raw(-|$)|^rawbrick-")

ONE = ("storagevessel", "toolmold", "wateringcan")
HALVES = ("ingotmold",)
QUADRANTS = ("bowl", "crock", "jug", "claypot", "crucible", "flowerpot", "oillamp")
STACKS = {"shingle": 48, "rawbrick": 12, "refractorybrick": 12, "claytile": 32}

MAX_KILNS = 12          # one chain: a kiln takes ~1 min of the body, the seq holds 40 steps at most
TAKE_STEPS = 8          # finished pits taken out by one `kiln take=true`
GRASS, STICKS = 10, 8   # every kiln (pitkiln.json: 5 grass stages × 2, 2 stick layers × 4)


def kind(code):
    """The first part of a raw piece's code (storagevessel-red-raw → storagevessel), or None for what is not raw."""
    c = str(code or "").split(":")[-1]
    if not RAW.search(c):
        return None
    return c.split("-", 1)[0]


def per_pit(code):
    """(how many go into one pit, layout) for a raw piece; None for a kind not known here (left to the mod as before)."""
    k = kind(code)
    if k is None:
        return None
    if k in ONE:
        return 1, "one"
    if k in HALVES:
        return 2, "halves"
    if k in QUADRANTS:
        return 4, "quadrants"
    if k in STACKS:
        return STACKS[k], "stack"
    return None


def fuel_of(load):
    """Firewood a kiln of this load burns: a storage vessel 8 (its model has 8 fuel stages), anything else 4."""
    return 8 if any(kind(c) == "storagevessel" for c in load) else 4


def loads(bag):
    """The kilns the raw pieces of the bag fill: [{code: n}], one dict a pit. bag: [(code, n)]."""
    have = {}
    for code, n in bag or []:
        if code and per_pit(code):
            have[code] = have.get(code, 0) + int(n or 1)
    out, quad = [], []
    for code in sorted(have):
        cap, lay = per_pit(code)
        n = have[code]
        if lay == "quadrants":
            quad.append([code, n])
            continue
        while n > 0:
            out.append({code: min(cap, n)})
            n -= cap
    # Small pieces of several kinds share a pit, four to it (the mod lays any of the same layout into one kiln).
    cur, room = {}, 4
    for item in quad:
        while item[1] > 0:
            put = min(room, item[1])
            cur[item[0]] = cur.get(item[0], 0) + put
            item[1] -= put
            room -= put
            if room == 0:
                out.append(cur)
                cur, room = {}, 4
    if cur:
        out.append(cur)
    return out


VESSEL_CLAY = 35        # clay a storage vessel is formed of (924 voxels)


def bag_of(st):
    """[(code, n)] of a state's bag and hands."""
    b = (st or {}).get("bot") or {}
    out = [(i.get("code"), int(i.get("n") or 1)) for i in b.get("bag") or [] if i.get("code")]
    from carried import hand_stack
    for h in ("right", "left"):
        v = hand_stack((b.get("hands") or {}).get(h))
        if v:
            out.append((v["code"], int(v.get("n") or 1)))
    return out


def turn_lines(bag, burning_until=None, now=None):
    """Facts for the resident's turn, where it decides (12.11 «Проба»: Ярополк, two raw vessels and 146 clay in the bag,
    a kiln of his burning — «жду, пока первый сосуд догорит, потом обожгу остальные разом»; the fact sat in `help kiln`
    unread). bag: [(code, n)]; burning_until: when its own burning kiln is done (epoch), or None. Facts, not orders."""
    import time
    now = now or time.time()
    lines = []
    kilns = loads(bag)
    clay = sum(n for c, n in bag if str(c or "").startswith("clay-"))
    fired = sum(n for c, n in bag if re.match(r"^storagevessel-.*-fired$", str(c or "")))
    pieces = sum(sum(k.values()) for k in kilns)
    if burning_until:
        till = time.strftime("%H:%M", time.localtime(burning_until)) if burning_until > now else "вот-вот"
        head = "Твоя печь горит (до %s); каждая яма горит сама по себе, сколько угодно сразу" % till
        if kilns:
            lines.append("%s: сырого в сумке %d шт. на %d печ%s — `kiln` заложит и разожжёт %s сейчас, по яме на каждую; ждать "
                         "эту не нужно." % (head, pieces, len(kilns), "ь" if len(kilns) == 1 else "и" if len(kilns) < 5 else "ей",
                                            "её" if len(kilns) == 1 else "их"))
        elif clay >= VESSEL_CLAY:
            lines.append("%s: глины в сумке %d — это %d кувшин%s (%d глины на один) или мелочь; слепленное обжигается в "
                         "новых ямах, пока эта горит." % (head, clay, clay // VESSEL_CLAY,
                                                         "" if clay // VESSEL_CLAY == 1 else "а" if clay // VESSEL_CLAY < 5 else "ов", VESSEL_CLAY))
    elif len(kilns) >= 2:
        lines.append("Сырого в сумке на %d печей (%d шт.): печи горят все сразу, каждая сама по себе — один `kiln` заложит и "
                     "разожжёт их подряд, по яме на каждую." % (len(kilns), pieces))
    if fired:
        lines.append("Обожжённый кувшин-хранилище сам склад на 12 мест (берёт что угодно): поставленный у склада (`build "
                     "what=<код> cells=[[x,y,z]]`, на твёрдое, не на другой кувшин) прибавляет складу места — %s в сумке." %
                     ("он" if fired == 1 else "их %d" % fired))
    return lines


def turn_lines_of(data, bot):
    """turn_lines for a resident by its files: its state's bag and its own kilns in claudebots/works.json."""
    import scene
    import works as wk
    st = scene.state(data, bot)
    until = [float(w.get("until") or 0) for w in wk.of_bot(data, bot) if w.get("kind") == "kiln" and w.get("state") == "burning"]
    bag = bag_of(st)
    lines = turn_lines(bag, max(until) if until else None)
    try:
        import routine
        import ctl
        import kilnsite
        unlit = kilnsite.unlit_line(routine.Ctx(data, bot, ctl.bots_list()))
        if unlit:
            lines.append(unlit)
    except Exception:      # noqa: BLE001
        pass
    # Where the village's pits are (kilnsite.py, 13.11): a fact when there is clay work in hand, not an order
    if until or loads(bag) or sum(n for c, n in bag if str(c or "").startswith("clay-")) >= 20:
        try:
            import routine
            import ctl
            import kilnsite
            ctx = routine.Ctx(data, bot, ctl.bots_list())
            fact = kilnsite.fact_line(ctx)
            if fact:
                lines.append(fact)
            pl = kilnsite.place(ctx)
            rain = kilnsite.rain_words(pl["kind"] if pl else None, st, burning=bool(until))     # (no roof, rain: 14.11 Забава)
            if rain:
                lines.append(rain)
        except Exception:      # noqa: BLE001 — no village / no board: no line
            pass
    return lines


def what_of(load):
    """what= for the mod's kiln: exactly these codes (=code, several with |)."""
    return "|".join("=" + c for c in sorted(load))


def needs(kilns):
    """(dry grass, sticks, firewood) the kilns take together."""
    return GRASS * len(kilns), STICKS * len(kilns), sum(fuel_of(k) for k in kilns)


SUPPLY = (("drygrass", GRASS, "сухой травы"), ("stick", STICKS, "палок"))
FUELS = ("firewood", "peatbrick", "charcoal")


def fuel_steps(o, bag):
    """The kiln order with the missing supplies fetched first (13.11 «Проба», Василиса: two raw molds laid in pits, then «for the
    kiln I lack stick 2/8» — 132 sticks lay in the village's jug 35 m away, the mod looks only 16 m round the body, and
    nothing lit the pits). A player fetches what the kiln lacks before he lights it: dry grass 10, sticks 8 and the fuel
    (8 firewood for a storage vessel, else 4) for each kiln; what the bag lacks — `restock` from the store holding it (the
    census), optional steps, the kiln's own word if the stores have none. Returns (order, note)."""
    inner = o.get("steps") if o.get("do") == "seq" else [o]
    kilns = [s for s in inner or [] if isinstance(s, dict) and s.get("do") == "kiln" and not s.get("take") and not s.get("text")]
    if not kilns or o.get("fetched"):
        return o, ""
    have = {}
    for code, n in bag or []:
        have[code] = have.get(code, 0) + int(n or 1)
    vessel = any("storagevessel" in str(s.get("what") or "") for s in kilns) or         any(kind(c) == "storagevessel" for c in have)
    fuel = (8 if vessel else 4) * len(kilns)
    short = []
    for code, per, _ in SUPPLY:
        lack = per * len(kilns) - have.get(code, 0)
        if lack > 0:
            short.append((code, lack))
    lack = fuel - sum(have.get(c, 0) for c in FUELS)
    if lack > 0:
        short.append(("firewood", lack))
    if not short:
        return o, ""
    try:
        import macros
    except Exception:      # noqa: BLE001
        return o, ""
    fetch, words = [], []
    for code, lack in short:
        try:
            got = macros.s_restock([code], {"n": min(64, lack)})
        except Exception:      # noqa: BLE001 — none in the stores, or too far: the kiln's own word says it
            continue
        for s in got.get("steps") or []:
            s = dict(s)
            s["optional"] = True
            fetch.append(s)
        words.append("%s %d" % (code, lack))
    if not fetch:
        return o, ""
    steps = fetch + (list(o["steps"]) if o.get("do") == "seq" else [o])
    out = {"do": "seq", "steps": steps, "label": (o.get("label") + "; " if o.get("label") else "") + "сперва со склада: " + ", ".join(words),
           "fetched": True}
    return out, "(не хватает для печи: %s — сперва сходит на склад, потом обожжёт)" % ", ".join(words)


def order(o, bag):
    """The agent's kiln order as it goes to the body, and a line to print (or ""). Unchanged unless the bag's raw pieces
    fill more than one pit and no pit (at=) or take was named."""
    if o.get("do") != "kiln" or o.get("at") is not None or o.get("text"):
        return o, ""
    if o.get("take"):
        try:                                # the known finished pits of the village first, walked to (13.11 e49 «Проба»)
            import kilnsite
            import woodpile
            got = kilnsite.take_order(woodpile._ctx(), o)
        except Exception:      # noqa: BLE001 — no village / nothing known: the sweep within 8 m as before
            got = None
        if got:
            return got[0], "(забираю обожжённое из готовых печей деревни: %s; по очереди, дойдя до каждой)" % ", ".join(
                "%d %d %d" % tuple(p) for p in got[1])
        steps = [{"do": "kiln", "take": True}] + [{"do": "kiln", "take": True, "optional": True} for _ in range(TAKE_STEPS - 1)]
        if o.get("what"):
            for s in steps:
                s["what"] = o["what"]
        return {"do": "seq", "steps": steps, "label": "забрать обожжённое из печей рядом"}, \
            "(забираю из всех готовых печей в 8 м по очереди; горящие подождут)"
    kilns = loads(bag)
    if o.get("what"):
        want = [w.lstrip("=").lower() for w in str(o["what"]).split("|") if w.strip()]
        kilns = [k for k in kilns if any(w in c.lower() for c in k for w in want)]
    most = MAX_KILNS
    if o.get("n") is not None:              # n= — how many kilns at most (n=1: one, as the mod does it)
        try:
            most = max(1, min(MAX_KILNS, int(o["n"])))
        except (TypeError, ValueError):
            pass
    if len(kilns) <= 1 or most == 1:
        o = dict(o)
        o.pop("n", None)
        return o, ""
    left = kilns[most:]
    kilns = kilns[:most]
    steps = []
    for k in kilns:
        s = {"do": "kiln", "what": what_of(k)}
        for key in ("fuel", "risk"):
            if o.get(key) is not None:
                s[key] = o[key]
        steps.append(s)
    grass, sticks, wood = needs(kilns)
    pieces = sum(sum(k.values()) for k in kilns)
    note = ("(%d печей сразу, по яме на каждую: %d шт.; на все — %d сухой травы, %d палок, %d дров — чего нет в сумке, тело "
            "возьмёт из сундуков в 16 м; не хватит — остановится на той печи, остальные горят)" % (len(kilns), pieces, grass, sticks, wood))
    if left:
        note += " (ещё %d печей — следующим kiln)" % len(left)
    return {"do": "seq", "steps": steps, "label": "обжиг: %d печей сразу" % len(kilns)}, note
