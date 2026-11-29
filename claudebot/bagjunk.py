"""Лишнее из полной сумки (25.10 «Железный Брод» 16:10, староста: сумки забиты мусором — у Мирослава 16/16 земли,
семян сосны и хвоща, у Забавы кошачьей мяты и васильков, — и give не проходит: «Мирослав's bag is full: nothing handed
over», голодному не передать клубнику, Забаве — семена на 53 пустые грядки; склад тоже полон).

Как игрок: сумка полна — лишнее на склад, где есть место, иначе под ноги, и сказать это. Лишнее — цветы без дела, земля,
гравий и песок сверх нужного, камни сверх восьми. Семена деревьев не мусор (25.10: «семечки лучше не
выбрасывать, а сажать… на будущее запас деревьев восстанавливать можно»): тесная сумка или их больше четырёх — житель
сажает их в роще у деревни (routine.seeds: между домами, в 50 м от центра и дальше); посадить нельзя — на склад, не под ноги. «Нужное» — по делам жителя и
деревни, не жёстко: стройка (routine.construction_need), свой погреб и угольная яма, деревце цели или занятия («земля» в
недостающем), нужды соседей на доске. Тело само такое в тесную сумку не подбирает (мод: Items.cs SweepSkips).

    nodes(ctx, rt)        (importance, Deed) for lifetree: tree seeds planted in a grove (tight bag, or more than four);
                          `shed …` when the bag is at 15 of 16 places or a neighbour's give was refused for a full bag
                          (request(): brain/makeroom.json) — then before the give is tried again
    junk(ctx, rt)         [(code, n, words)] to shed, whole places first
    request(data, bot, by, what)   a neighbour could not hand over: make room
"""
import os
import re
import threading
import time

import jsonio

FULL_USED = 15              # places taken of the bare body's 16 (Ctx.used): shed then
ROOM = 3                    # places freed when a neighbour could not hand over
REQUEST_TTL = 1800          # a request to make room stands this long
ASIDE = 600                 # a shed that failed: not again for so long
SEEDS_OVER = 4              # tree seeds carried past this: planted even with room in the bag
IMP_SEEDS = 7.05            # a planting of seeds with room in the bag: just above one's occupation
IMP_FULL, IMP_ASKED = 7.6, 9.1      # lifetree: above one's occupation (7) / just above a give of food (9)
HOLE_SOIL = 4               # soil kept for a hole by the deep stair's bottom step (a cave's edge: 1–4 blocks to floor)
ROOF_SOIL = 3               # soil kept for a pit kiln's roof in the rain while raw pottery is carried (Clay.RoofPit)

# (rx, kept anyway, words, the needs' key)
CLASSES = ((r"^flower-", 0, "цветы", None),
           (r"^(soil|forestfloor|peat)-", 0, "земля", "soil"),
           (r"^(gravel|sand)-", 0, "гравий и песок", "gravel"),
           (r"^stone-", 8, "камни", "stone"))
SEEDS = r"^treeseed-"
_inside = threading.local()     # needs() is in the goal's tree now (this thread): not into it again


def _path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "makeroom.json")


def request(data, bot, by, what=""):
    """A neighbour's give did not go in (its bag full): this bot makes room before the next try."""
    try:
        jsonio.write(_path(data, bot), {"at": round(time.time()), "by": str(by), "what": str(what)})
    except OSError:
        pass


def asked(data, bot):
    r = jsonio.read(_path(data, bot), kind=dict)
    if r is None:
        return None
    return r if time.time() - float(r.get("at") or 0) < REQUEST_TTL else None


def clear(data, bot):
    try:
        os.remove(_path(data, bot))
    except OSError:
        pass


def _rows(ctx):
    return [(str(i.get("code") or "").split(":")[-1], int(i.get("n") or 1)) for i in (ctx.body() or {}).get("bag") or []
            if i.get("code")]


def needs(ctx, rt=None):
    """{key: n} the resident's and the village's work still takes of the junk kinds (soil, gravel, stone). Once per look
    (the ctx): the bag's every unload asks it, and a tree's look asks for the bag's room in each of its ways «со склада»
    (23.11.2026 «Проба»: Лука's full bag, the heads' loop stood — bagtidy.busy)."""
    try:
        got = ctx.__dict__.get("_bagjunk_needs")
    except AttributeError:
        got = None
    if got is None:
        got = _needs(ctx, rt)
        try:
            ctx._bagjunk_needs = got
        except AttributeError:
            pass
    return dict(got)


def _needs(ctx, rt=None):
    out = {"soil": 0, "gravel": 0, "stone": 0}
    rx = {"soil": CLASSES[1][0], "gravel": CLASSES[2][0], "stone": CLASSES[3][0]}

    def add(key, n):
        out[key] = out.get(key, 0) + max(0, int(n or 0))
    try:
        import routine
        for code, n in (routine.construction_need(ctx) or {}).items():
            for key, r in rx.items():
                if re.search(r, str(code)):
                    add(key, n)
    except Exception:      # noqa: BLE001
        pass
    try:
        import cellartree
        cel = cellartree._cel(ctx)
        if str(cel.get("by")) == str(ctx.id) and cel.get("state") in ("dig", "line"):
            add("soil", sum(n for tid, n in cellartree._brick_needs(ctx, 1) if tid == "земля"))
    except Exception:      # noqa: BLE001
        pass
    if rt is not None:
        try:
            import crafttrees
            if (rt.flag("tree-charpit") or {}).get("state") in ("dug", "laid"):
                add("soil", crafttrees.PIT_SOIL)
            add("soil", len(rt.flag("pits-fill") or []))
        except Exception:      # noqa: BLE001
            pass
        # The deep mine's hole into a cave by its bottom step, to be floored before the dig goes on (minespiral: the flag
        # mine-need-filler, or the stair's «hollow» not tried yet — 31.10 Железный Брод №25): a few soil kept (31.10 the
        # shed threw Тихомир's 16 soil out with his stones).
        if rt.flag("mine-need-filler") or _mine_hole(ctx):
            add("soil", HOLE_SOIL)
        add("soil", _mine_seal(ctx))           # (and what seals the water by the ore of the work in hand: MineSeal.cs)
    # A pit kiln's roof in the rain (Clay.RoofPit: three blocks over the fire) while raw pottery waits in the bag, and the
    # water cells of its own pond garden still to fill (gardensite fills) — 09.11 «Житница» №82: Лада picked up soil for
    # the roof and the shed threw it out as junk, again and again
    try:
        if ctx.count(r"^(bowl|claypot|crock|storagevessel|toolmold|ingotmold|crucible|jug|flowerpot|planter)-[a-z]+-raw"):
            add("soil", ROOF_SOIL)
        for p in (getattr(ctx, "view", None) or {}).get("plots") or []:
            if str(p.get("bot")) == str(ctx.id) and p.get("fills"):
                add("soil", len(p["fills"]))
    except Exception:      # noqa: BLE001
        pass
    # The goal's own tree, once: with the bag full its words begin with «место в сумке», whose first way sheds the junk —
    # this very function again — and so round to Python's recursion limit, each time again from the next branch (30.10
    # Железный Брод №19: Забава 16 of 16 — her turn built its prompt for minutes, the heads' loop stood 13 min). Inside
    # the goal's tree the junk is asked only whether a shed goes; what the goal holds is kept by shed_deed (goal_holds).
    if not getattr(_inside, "goal", False):
        _inside.goal = True
        try:
            import occupation
            import skilltree
            occ = occupation.load(ctx.data, ctx.id)
            if occupation.running(occ) and occ.get("what") in ("цель", "погреб"):
                tid, n = occupation.goal_arg(occ) if occ.get("what") == "цель" else ("сосуд в погребе", occupation.CELLAR_VESSELS)
                for mid, k, _h in skilltree.ready(ctx, tid, n, rt)["missing"]:
                    if mid == "земля":
                        add("soil", k)
        except Exception:      # noqa: BLE001
            pass
        finally:
            _inside.goal = False
    for w in (getattr(ctx, "view", None) or {}).get("wants") or []:
        if w.get("done") or str(w.get("for")) == str(ctx.id):
            continue
        item = str(w.get("item") or "")
        for key, r in rx.items():
            if re.search(r, item) or re.search(r, item + "-"):     # («soil» on the board: any soil)
                add(key, w.get("n") or 1)
    return out


def _mine_seal(ctx):
    try:
        import minespiral
        return minespiral.seal_need(ctx)
    except Exception:      # noqa: BLE001
        return 0


def _mine_hole(ctx):
    """The resident's own deep stair has a hole beside its bottom step not floored yet (minespiral state «hollow»)."""
    try:
        import minespiral
        m = minespiral.active(ctx)
        st = minespiral.state(ctx, m) if m else {}
        return bool(st.get("hollow")) and not st.get("hollowTried")
    except Exception:      # noqa: BLE001
        return False


class _WithRt:
    """(a stand-in for a ctx that has no routine of its own: only the routine's flags are read)"""

    def __init__(self, rt):
        self.rt = rt


def junk(ctx, rt=None):
    """[(code, n, words)] the bag can do without, whole places (they free room), the smallest first. Not tree seeds
    (seeds_over: they are planted)."""
    rows = _rows(ctx)
    need = needs(ctx, rt)
    try:
        # A role's own kit stays (the woodcutter's seeds, the carpenter's soil and stones: routine.KEEP, its tidy) — not for a
        # pilot's resident (playermode): 08.11 «Брод» №59 — Велимир's old line letter «C» kept his 65 granite and 53
        # claystone as a carpenter's, «мусора нет», his goal «железная руда» fell on a full bag
        import routine
        import playermode
        role = None if playermode.on(ctx.data, ctx.id) else routine.KEEP.get(ctx.kind(ctx.id))
        if role:
            rows = [(c, n) for c, n in rows if not re.search(role, c)]
    except Exception:      # noqa: BLE001
        pass
    held = {}
    try:
        # What the resident took from a store a moment ago is for a work still to come, not junk: the shed threw out the soil
        # taken for it and the take went again, every few seconds (15.11 «Проба» Ульяна: «земля ×2» … «×9» aloud, soil from
        # the store and at her feet in turn) — routine.taken_held: as much as was taken, for half an hour.
        import routine
        held = routine.taken_held(ctx if getattr(ctx, "rt", None) is not None else _WithRt(rt))
    except Exception:      # noqa: BLE001
        held = {}
    whole = []
    for rx, base, words, key in CLASSES:
        mine = sorted(((c, n) for c, n in rows if re.search(rx, c)), key=lambda cn: cn[1])
        have = sum(n for _, n in mine)
        keep = base + (need.get(key, 0) if key else 0)
        keep += sum(n for c, n in held.items() if re.search(rx, c))
        for c, n in mine:                   # the smallest places first: the most places for the least
            if have - n < keep:
                break
            whole.append((c, n, words))
            have -= n
    return whole


def seeds(ctx):
    """{code: n} of the tree seeds carried."""
    out = {}
    for c, n in _rows(ctx):
        if re.search(SEEDS, c):
            out[c] = out.get(c, 0) + n
    return out


def plant_deed(ctx, rt):
    """The routine's planting of tree seeds in a grove by the village (a walk there first), or None: no centre, every grove
    full or set aside."""
    try:
        import routine
        return next((d for d in routine.seeds(ctx, rt) if str(d.key).startswith("plant-seeds")), None)
    except Exception:      # noqa: BLE001
        return None


def _free(ctx):
    return max(0, 16 - int(ctx.used() or 0))


def nodes(ctx, rt):
    """The shed when the bag is all but full, or a neighbour could not hand over: the junk to a store, else at the feet."""
    req = asked(ctx.data, ctx.id)
    free = _free(ctx)
    if req and free >= ROOM:
        clear(ctx.data, ctx.id)
        req = None
    tight = bool(req) or 16 - free >= FULL_USED
    sown = seeds(ctx)
    planted = None
    if sown and (tight or sum(sown.values()) > SEEDS_OVER):
        planted = plant_deed(ctx, rt)
        if planted is not None:
            yield (IMP_ASKED if req else IMP_FULL if tight else IMP_SEEDS), planted
    if not tight:
        return
    d = shed_deed(ctx, rt, req, seeds_too=bool(sown) and planted is None)
    if d is not None:
        yield (IMP_ASKED if req else IMP_FULL), d


def shed_deed(ctx, rt, req=None, seeds_too=True):
    """The one `shed` of all the junk (to a store, no room — at the feet), or None: nothing is junk, or a shed failed a
    while ago. Also for a work that keeps more places free than FULL_USED leaves (oredeep: the stair keeps three).
    Not from inside another look at the bag (bagtidy.busy): «not now»."""
    import bagtidy
    with bagtidy.busy(ctx) as again:
        return None if again else _shed_deed(ctx, rt, req, seeds_too)


def _shed_deed(ctx, rt, req=None, seeds_too=True):
    if rt is not None and (rt.st.get("aside") or {}).get("bag-junk", 0) > time.time():
        return None
    # All the junk at once (a few at a time would come back every few minutes); a code of two places — one line.
    take = {}
    for c, n, words in junk(ctx, rt):
        take[c] = (take.get(c, (0, words))[0] + n, words)
    take = [(c, n, w) for c, (n, w) in take.items()]
    if seeds_too:
        # no grove to plant in now: the seeds to the store (`shed` never drops them)
        take += [(c, n, "семена деревьев — на склад") for c, n in seeds(ctx).items()]
    try:
        # Not what the goal in hand still takes (occupation.goal_holds: soil for a cellar's bricks, the kiln's grass —
        # 30.10 Железный Брод №17)
        import occupation
        held = occupation.goal_holds(ctx.data, ctx.id, [c for c, _n, _w in take], ctx)
    except Exception:      # noqa: BLE001
        held = {}
    take = [(c, n, w) for c, n, w in take if not held.get(c)]
    if not take:
        return None
    import routine
    what = ", ".join(dict.fromkeys(w for _, _, w in take))
    who = (" — %s не смог(ла) отдать" % _name(ctx, req.get("by")) if req else "")

    def done(r, c, msg):
        clear(c.data, c.id)

    def failed(r, c, msg):
        r.st.setdefault("aside", {})["bag-junk"] = time.time() + ASIDE
    return routine.Deed("bag-junk", "сумка полна%s: лишнее (%s) — на склад, нет места — под ноги" % (who, what),
                        ["shed"] + ["%s:%d" % (c, n) for c, n, _ in take], ok=r"put [1-9]|dropped|stored|положил",
                        done=done, fail=failed, night=bool(req))


def _name(ctx, bid):
    try:
        return ctx.name(int(bid))
    except (TypeError, ValueError):
        return str(bid or "сосед")
