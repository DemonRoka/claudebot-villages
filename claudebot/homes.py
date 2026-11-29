"""Дом жителя: мебель, личный сундук и посуда на своём месте (12.10: «у неписей есть дома, но нет личных
хранилищ, и в домах совсем нет мебели… миски, тигель, горшок для еды лучше не хранить в инвентаре, пока работают, а
оставлять, поставив их на клетку, примерно как оставляют оружие и инструменты»).

- Обстановка (плотник, routine.carpenter → furnish): в каждый достроенный дом жителя — стол (7 досок) и личный сундук
  (8 досок и медные гвозди; гвозди — со склада, иначе просьба Мастеру). Места — по чертежу дома: клетки у стен, не дверь,
  не кровать, не клетка за дверью, и так, чтобы от двери до кровати оставался проход. Где что стоит — на доске:
  members[N].furniture = {"table": [x,y,z], "chest": [x,y,z], "kit": [[x,y,z], …]}.
- Личный сундук (members[N].furniture.chest) — его хозяина: распорядки соседей из него не берут (foreign()).
- Посуда (каждый житель, kit_down): пустые миски, котелок, тигель, горшки, кувшины, которые сейчас не нужны, ставятся
  дома на стол (на него — по четыре вещи, по четвертям), а не носятся в сумке; хозяйке они нужны к ужину (14:00–21:30),
  Мастеру тигель — пока идёт плавка. Нужное забирают оттуда сами распорядки (fetch: по переписи складов, куча на столе
  в ней видна как хранилище).
"""
import math
import os
import re
import time

import ctl
import village

KIT = re.compile(r"^(bowl-[a-z]+-fired|claypot-[a-z]+-fired|crock-[a-z]+-fired|crucible-[a-z]+-fired|jug-[a-z]+-fired)$")
PIECES = [("table", "table-normal", "стол"), ("chest", "chest-{side}", "личный сундук")]
SIDES = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}
KIT_EVERY = 900             # a resident looks at its crockery at most every 15 minutes
KIT_NEAR = 40               # only near home (no walk across the village to set a bowl down)
SUPPER = (14.0, 21.5)       # the steward's pot and bowls stay with her for the supper


def _plan_of(ctx, bid):
    """Its hut's plan (the carpenter keeps the record): None when there is no finished house."""
    import routine
    return routine.hut_plan(ctx, bid)


def spots(plan):
    """Where the furniture goes in a house by its plan: {"chest": ([x,y,z], side the chest faces), "table": [x,y,z],
    "kit": [[x,y,z]…]} — cells by the walls inside, never the door's, the one behind the door or the bed's, keeping a
    way from the door to the bed; None when the plan is no house (no door or bed)."""
    import plandoor
    door, bed = plandoor.plan_door(plan), plan.get("bed") or {}
    if not door.get("at") or not bed.get("head"):
        return None
    y = door["at"][1]
    walls = {(c[0], c[2]) for c in plan.get("cells") or [] if c[1] == y and not str(c[3]).startswith("air")}
    if not walls:
        return None
    xs, zs = [w[0] for w in walls], [w[1] for w in walls]
    dx, dz = SIDES.get(door.get("side"), (0, 0))
    inside = (door["at"][0] - dx, door["at"][2] - dz)          # the cell behind the door, inside
    # The room: cells inside the walls reachable from behind the door.
    room, todo = set(), [inside]
    while todo:
        c = todo.pop()
        if c in room or c in walls or not (min(xs) < c[0] < max(xs) and min(zs) < c[1] < max(zs)):
            continue
        room.add(c)
        todo += [(c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)]
    beds = {(bed["head"][0], bed["head"][2])} | ({(bed["feet"][0], bed["feet"][2])} if bed.get("feet") else set())
    keep = {inside} | beds
    free = room - keep

    def walls_of(c):
        return [s for s, (ax, az) in SIDES.items() if (c[0] + ax, c[1] + az) in walls]

    def open_way(taken):
        """From behind the door to a cell beside the bed, round what is taken."""
        ok = room - taken - beds
        seen, todo = set(), [inside]
        while todo:
            c = todo.pop()
            if c in seen or c not in ok:
                continue
            seen.add(c)
            todo += [(c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)]
        return any((b[0] + ax, b[1] + az) in seen for b in beds for ax, az in SIDES.values())

    # Corners first (two walls), then along a wall; far from the door first.
    cands = sorted((c for c in free if walls_of(c)),
                   key=lambda c: (-len(walls_of(c)), -abs(c[0] - inside[0]) - abs(c[1] - inside[1]), c))
    taken, out = set(), {}
    for name in ("chest", "table"):
        for c in cands:
            if c in taken or not open_way(taken | {c}):
                continue
            taken.add(c)
            if name == "chest":
                back = walls_of(c)[0]                            # its back to a wall, its front to the room
                ax, az = SIDES[back]
                face = next(s for s, v in SIDES.items() if v == (-ax, -az))
                out["chest"] = ([c[0], y, c[1]], face)
            else:
                out["table"] = [c[0], y, c[1]]
            break
    if "table" not in out:
        return None
    # The crockery: on the table (four quarters) and one cell on the floor by a wall.
    kit = [[out["table"][0], y + 1, out["table"][2]]]
    for c in cands:
        if c not in taken and open_way(taken | {c}):
            kit.append([c[0], y, c[1]])
            break
    out["kit"] = kit
    return out


def furniture(ctx, bid=None):
    members = getattr(ctx, "members", None)
    if not isinstance(members, dict):
        return {}
    return ((members.get(str(bid or ctx.id)) or {}).get("furniture")) or {}


def set_furniture(data, bot, name, key, value):
    def fn(b):
        m = village._member(b, bot, name)
        f = dict(m.get("furniture") or {})
        f[key] = value
        m["furniture"] = f
        if key in ("chest", "table"):
            village._log(b, bot, name, "в доме: %s (%s)" % ({"chest": "личный сундук", "table": "стол"}[key],
                                                             " ".join(str(v) for v in value)))
        return None
    return village._change(data, fn)


def foreign(ctx, pos):
    """A place of another resident's own (its chest, its crockery): not the village's to take from."""
    members = getattr(ctx, "members", None)
    if not pos or not isinstance(members, dict):
        return False
    for bid, m in members.items():
        if str(bid) == str(ctx.id):
            continue
        try:
            import commune
            if commune.same(ctx.data, ctx.id, bid):
                continue                # its village has everything common (the owner's 24.11): a neighbour's is the work's
        except Exception:      # noqa: BLE001
            pass
        f = (m or {}).get("furniture") or {}
        places = [f.get("chest")] + list(f.get("kit") or [])
        if any(p and list(p[:3]) == list(pos[:3]) for p in places):
            return True
    return False


def home_place(ctx, pos):
    """A resident's own place at home — its chest, its table, the table's top, its crockery spots — the bot's own too:
    a pile of fired crockery there is crockery set down (kit_down), not a forgotten kiln, and its cell is no kiln's hole to
    fill (13–15.10: Добрыня took his own bowls and Ждана's pots off the tables every 15 minutes as «fired pieces left in a
    pit», filled the table tops with soil, kit_clear dug the soil away and kit_down set the bowls down again)."""
    members = getattr(ctx, "members", None)
    if not pos or not isinstance(members, dict):
        return False
    p = list(pos[:3])
    for m in members.values():
        f = (m or {}).get("furniture") or {}
        table = f.get("table")
        places = [f.get("chest"), table, [table[0], table[1] + 1, table[2]] if table else None] + list(f.get("kit") or [])
        if any(q and list(q[:3]) == p for q in places):
            return True
    return False


# ---- the carpenter: a table and a chest in every resident's house ----

PLANKS = {"table": 7, "chest": 8}       # the grid recipes: a table of 7 boards, a chest of 8 (and nails)


def sawn_ok(ctx, n):
    """Can the village have n boards: a saw with some resident, or the boards in the bag and the stores already."""
    import routine
    if any(ctx.has("saw", r) for r in ctx.residents()):
        return True
    return ctx.count(r"^plank-") + (routine.stored(ctx, r"^plank-") or 0) >= n

def furnish(ctx, rt, only=None):
    """One piece at a time: the first resident whose finished house lacks a piece gets it — made (the routine's craft
    fetches the planks), then set in its place. only: that resident's house alone (a soul's own, occupation.py «дом»)."""
    import routine
    for r in ctx.residents():
        if not ctx.home(r) or (only is not None and r != only):
            continue
        plan = _plan_of(ctx, r)
        if not plan:
            continue
        have = furniture(ctx, r)
        where = spots(plan)
        if not where:
            continue
        if not have.get("kit"):
            set_furniture(ctx.data, r, ctx.name(r), "kit", where["kit"])
        for key, code, ru in PIECES:
            if have.get(key):
                continue
            if key == "chest" and "chest" not in where:
                continue
            cell, side = (where["chest"] if key == "chest" else (where["table"], None))
            block = code.format(side=side) if side else code
            item = "chest" if key == "chest" else code              # what the craft makes (chest-east; turned when set)
            made = ctx.count(r"^chest-") if key == "chest" else ctx.count(r"^" + re.escape(code) + r"$")
            if made < 1:
                # One made before and put away by the tidy-up (12.10: a table made, stored at once, made again — two
                # tables in the storehouse's chest, the planks gone): from the store first.
                d = routine.store_exact(ctx, "chest-east" if key == "chest" else code, 1)
                if d:
                    yield d
                    return
                # Planks take a saw (copper): a stone-age village makes no table nor chest (18.10 Смоляной Бор: the common
                # plan for «стол» unrolled planks → saw → copper smelting and asked the board for 32 lignite, clay and a
                # purpleheart log nobody could find). Only with a saw in the village or the planks at hand.
                if not sawn_ok(ctx, PLANKS[key]):
                    continue
                if key == "chest" and ctx.count(r"^metalnailsandstrips") < 1:
                    d = routine.from_store(ctx, "metalnailsandstrips", 1) or routine.want_once(
                        ctx, "metalnailsandstrips-copper", 1, "сундук в дом: %s" % ctx.name(r))
                    if d:
                        yield d
                    return
                yield routine.Deed("furnish-make-%s-%s" % (key, r), "сделать: %s в дом %s" % (ru, ctx.name(r)),
                                   ["craft", "what=" + item, "n=1"], night=True, ok=r"crafted [1-9]")
                return

            def placed(rr, c, msg, r=r, key=key, cell=cell):
                set_furniture(c.data, r, c.name(r), key, cell)
            yield routine.Deed("furnish-%s-%s" % (key, r), "поставить в дом %s: %s" % (ctx.name(r), ru),
                               ["build", "cells=[[%d,%d,%d,\"%s\"]]" % (cell[0], cell[1], cell[2], block)],
                               ok=r"placed 1 of 1|were there already", done=placed, night=True)
            return


# ---- every resident: its own chest for its own things ----

def chest_tidy(ctx, rt):
    """A crowded bag (14 places of 16 taken): its own valuables that its work does not use (a gift of a lantern, iron, a
    gear) into its own chest at home, instead of carrying them for ever (they never go to the village's store)."""
    import routine
    chest = furniture(ctx).get("chest")
    if not chest or ctx.used() < 14 or time.time() - (rt.flag("chest-at") or 0) < 1800:
        return
    keep = routine.KEEP.get(ctx.kind() or "", r"^$")
    for i in ctx.body().get("bag") or []:
        code = i.get("code") or ""
        if (routine.VALUABLE.search(code) and not routine.TOOLS.match(code) and not KIT.match(code)
                and not routine.FOOD.match(code) and not re.match(keep, code)):
            def done(rr, c, msg):
                rr.set_flag("chest-at", time.time())
            yield routine.Deed("chest-put", "в свой сундук дома: %s" % code,
                               ["store", "what==" + code, "pos=%d,%d,%d" % tuple(chest[:3])], ok=r"put [1-9]",
                               done=done, fail=done, night=True, quiet=True)
            return


# ---- every resident: crockery set down at home when it is not needed ----

def needed(ctx, rt, code):
    """Is this crockery wanted with the bot now? The steward's pot and bowls round the supper, the Master's crucible
    while a smelt is on."""
    h = ctx.hour()
    kind = ctx.kind()
    if kind == "S" and (code.startswith(("bowl-", "claypot-")) and h is not None and SUPPER[0] <= h < SUPPER[1]):
        return True
    if code.startswith("crucible-") and (rt.flag("smelt-at") or rt.flag("smith-pour-at") or rt.flag("smelt-active")):
        return True
    return False


def kit_down(ctx, rt):
    """The crockery the bot carries and does not need now: set down at home (the table first, then the floor spot), a
    kind at a time, at most every KIT_EVERY seconds and only near home."""
    import routine
    if time.time() - (rt.flag("kit-at") or 0) < KIT_EVERY:
        return
    have = furniture(ctx)
    bad = {tuple(b["pos"]) for b in rt.flag("kit-bad") or [] if b.get("until", 0) > time.time()}
    # The table top only once the table stands (12.10: crockery was laid on a table not yet made, and on a floor cell of
    # soil: «nothing firm under», «taken by soil» three times); a spot that refused is left for six hours.
    spots_ = [list(c) for c in have.get("kit") or [] if tuple(c) not in bad
              and not (have.get("table") is None and len(c) == 3 and have.get("kit") and list(c) == list(have["kit"][0]))]
    home, pos = ctx.home(), ctx.pos()
    if not spots_ or not home or not pos or math.dist([home[0], home[-1]], [pos[0], pos[-1]]) > KIT_NEAR:
        return
    counts = {}
    for i in ctx.body().get("bag") or []:
        code = i.get("code") or ""
        if KIT.match(code) and not needed(ctx, rt, code):
            counts[code] = counts.get(code, 0) + int(i.get("n") or 0)
    if not counts:
        return
    code, n = max(counts.items(), key=lambda kv: kv[1])
    cells = ",".join("[%d,%d,%d,\"%s\"]" % (c[0], c[1], c[2], code) for c in spots_)

    def done(rr, c, msg):
        rr.set_flag("kit-at", time.time())

    def failed(rr, c, msg):
        rr.set_flag("kit-at", time.time())
        refused, dirt = [], []
        # (and a spot whose four quarters are full: 19.10 e291 Вышата, «no free quarter at 504797 117 514911», tried again)
        for m in re.finditer(r"(?:nothing firm under|no free quarter at) (-?\d+) (-?\d+) (-?\d+)|(-?\d+) (-?\d+) (-?\d+) is taken by ([a-z0-9-]+)", msg or ""):
            if m.group(1):
                refused.append([int(v) for v in m.groups()[:3]])
            elif GROUND.match(m.group(7)):
                dirt.append([int(v) for v in m.groups()[3:6]])      # ground there: dug away (kit_clear), not given up
            else:
                refused.append([int(v) for v in m.groups()[3:6]])
        if refused:
            keep = [b for b in rr.flag("kit-bad") or [] if b.get("until", 0) > time.time()]
            rr.set_flag("kit-bad", keep + [{"pos": g, "until": time.time() + 6 * 3600} for g in refused])
        if dirt:
            rr.set_flag(DIRT, sorted({tuple(g) for g in dirt} | {tuple(g) for g in rr.flag(DIRT) or []}))
    yield routine.Deed("kit-down", "поставить посуду дома: %s ×%d" % (code, n),
                       ["build", "cells=[%s]" % cells, "lay=true", "n=4"], ok=r"placed [1-9]|were there already",
                       done=done, fail=failed, night=True, quiet=True)


GROUND = re.compile(r"^(soil-|forestfloor|gravel-|sand-|clay-|rawclay|peat|muddygravel|packeddirt)")
DIRT = "kit-dirt"           # home spots (the table's top, the floor spot) with ground in them, to dig away
KIT_LOOK = 2 * 3600         # how often a resident looks at its home spots


def kit_clear(ctx, rt):
    """Ground left in the house where things go (13.10: «у некоторых жителей в доме стоит блок земли на столе
    и в углу»): a hut built on a slope keeps a bump of the hill inside, the table set into it had the bump's top left on
    it, and the crockery could not go there («taken by soil-low-normal», given up for six hours, again and again). Once
    every KIT_LOOK near home the spots are looked at (a scan of their few cells); ground there is dug away, as a player
    clears the floor."""
    import routine
    have = furniture(ctx)
    home, pos = ctx.home(), ctx.pos()
    if not have.get("kit") or not home or not pos or math.dist([home[0], home[-1]], [pos[0], pos[-1]]) > KIT_NEAR:
        return
    dirt = [list(c) for c in rt.flag(DIRT) or []]
    if dirt:
        def cleared(rr, c, msg, dirt=dirt):
            rr.set_flag(DIRT, None)
            rr.set_flag("kit-bad", [b for b in rr.flag("kit-bad") or [] if list(b.get("pos") or []) not in dirt])
            rr.set_flag("kit-at", 0)                # the crockery may go down there now
        yield routine.Deed("kit-clear", "убрать землю дома со стола и места для посуды (%d)" % len(dirt),
                           ["dig", "cells=" + str([c[:3] for c in dirt]).replace(" ", ""),
                            "only=soil-|forestfloor|gravel-|sand-|clay-|rawclay|peat|muddygravel|packeddirt"],
                           ok=r"dug [1-9]|nothing to dig|already", done=cleared, fail=cleared, night=True, quiet=True)
        return
    if time.time() - (rt.flag("kit-look") or 0) < KIT_LOOK:
        return
    spots_ = [list(c[:3]) for c in have["kit"]]
    xs, ys, zs = [c[0] for c in spots_], [c[1] for c in spots_], [c[2] for c in spots_]
    box = [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]

    def looked(rr, c, msg, spots_=spots_):
        rr.set_flag("kit-look", time.time())
        try:
            import cellar
            cells = cellar.parse_scan(msg[msg.index("columns"):]) if "columns" in (msg or "") else {}
        except Exception:       # noqa: BLE001
            cells = {}
        found = [s for s in spots_ if GROUND.match(str(cells.get(tuple(s), "")))]
        if found:
            rr.set_flag(DIRT, found)
    yield routine.Deed("kit-look", "осмотреть стол и место для посуды дома", ["scan", "box=%d,%d,%d,%d,%d,%d" % tuple(box)],
                       done=looked, fail=looked, night=True, quiet=True)


def fetch(ctx, rx, n, label):
    """A deed taking crockery (a regex on codes) from where the census sees it in the bot's place — its own crockery on
    its table first — or None."""
    import routine
    import stocktake
    try:
        import stocks
        rows = [h for h in stocks.holdings(ctx.data) if h.get("kind") == "store" and re.match(rx, h.get("code", ""))
                and h.get("area") == (("village-%s" % ctx.vid) if ctx.v else "base") and int(h.get("n") or 0) > 0
                and stocktake.available(ctx.rt, h) and not foreign(ctx, h.get("pos"))]
    except Exception:       # noqa: BLE001
        return None
    if not rows:
        return None
    mine = [list(p[:3]) for p in furniture(ctx).get("kit") or []]
    pos = ctx.pos() or [0, 0, 0]
    row = min(rows, key=lambda h: (list(h["pos"][:3]) not in mine, math.dist(h["pos"], pos)))
    return routine.Deed("kit-fetch-" + row["code"], "%s: взять %s" % (label, row["code"]),
                        ["take", "what==" + row["code"], "n=%d" % max(1, n), "pos=%d,%d,%d" % tuple(row["pos"][:3])],
                        ok=r"took (?!nothing)", night=True)


def pending_pieces(ctx):
    """Furniture made for a house and not set yet: kept in the carpenter's bag, not put away (routine.construction_need)."""
    out = {}
    try:
        for r in ctx.residents():
            if not ctx.home(r):
                continue
            have = furniture(ctx, r)
            for key, code, _ru in PIECES:
                if not have.get(key):
                    out["chest" if key == "chest" else code] = 1
    except Exception:       # noqa: BLE001
        return {}
    return out
