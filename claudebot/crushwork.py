"""Всю руду из ящика — в самородки одной работой (e485, 25.10 Михаил на «Наш»: 700 кусков ore-medium-hematite-granite
дробил по партии за ход агента — 10:47 take 26 → craft 130 → store, снова take…; 18 ходов за окно, «склад 21,9/ч ‼»).

Умение `дробить` (macros.s_crush) строит одну цепочку (`seq`): партия за партией — к ящику с рудой, взять столько кусков,
сколько сумка вместит вместе с их самородками, `craft what=nugget-…` без n (молот дробит все куски в сумке), сдать
самородки в ящик. Цепочка кончается сама: руда кончилась (взять нечего) или место в ящике для самородков кончилось
(store не положил). Итог агенту — одной строкой (verdict(): «раздроблено K кусков → N самородков, сдано …, осталось …»).

Самородков с куска — по игре: metalUnits руды / 5 (itemtypes/resource/ore-graded.json, crystalizedore-graded.json);
стопка руды 64, самородков 128 (stocks.stack_of). Рецепт сетки — nuggets.json: ore-<сорт>-<руда>-<порода> →
nugget-<руда>, у ore-<сорт>-<порода жилы>_<руда>-<порода> — nugget-<руда> (quartz_nativesilver → nativesilver).
"""
import math
import re

import geom

LABEL = "дробить руду"
MAX_STEPS = 40              # the mod's chain (Seq.cs)
ORE_STACK = 64
NUGGET_STACK = 128
SPARE = 1                   # a place kept free in the bag (a thing picked up on the way)
ORE_RX = re.compile(r"^(crystalized)?ore-(poor|medium|rich|bountiful)-([a-z_]+)-[a-z]+$")
# metalUnits by grade (poor, medium, rich, bountiful) of ore-graded.json; crystalized ore is twice (crystalizedore-graded)
UNITS = {"cassiterite": (5, 10, 15, 20), "hematite": (20, 25, 30, 40), "quartz_nativesilver": (10, 15, 20, 25),
         "quartz_nativegold": (5, 10, 15, 20)}
UNITS_ELSE = (15, 20, 25, 35)
GRADES = ("poor", "medium", "rich", "bountiful")
HAMMER = re.compile(r"^hammer-")


def nugget_of(ore):
    """nugget-<руда> the hammer crushes this chunk into, or None (not graded ore: ore-anthracite, a nugget, a stone)."""
    m = ORE_RX.match(str(ore or "").split(":")[-1])
    if not m:
        return None
    return "nugget-" + m.group(3).split("_")[-1]


def per_chunk(ore):
    """Nuggets one chunk gives (metalUnits / 5)."""
    m = ORE_RX.match(str(ore or "").split(":")[-1])
    if not m:
        return 0
    units = UNITS.get(m.group(3)) or UNITS.get(m.group(3).split("_")[-1]) or UNITS_ELSE
    n = units[GRADES.index(m.group(2))] // 5
    return n * 2 if m.group(1) else n


def batch_size(free, each):
    """The most chunks one trip takes: their places and their nuggets' places in the free places of the bag (the ore's
    stack and the nuggets' stacks side by side, as before the crushing)."""
    room = max(0, int(free) - SPARE)
    k = 0
    while math.ceil((k + 1) / ORE_STACK) + math.ceil((k + 1) * max(1, each) / NUGGET_STACK) <= room:
        k += 1
    return k


def sources_of(rows, nugget=None, at=None, here=None, area=None):
    """The stores' chunks of ore to crush, from the census rows (stocks.holdings: kind store, pos, code, n, area):
    (nugget, [{pos, code, n}] nearest store first). nugget None: the metal of the ore in the store at `at`, else of the
    nearest store with any graded ore. at: only that store."""
    def near(r):
        return geom.flat(here, r["pos"]) if here and r.get("pos") else 0
    ore =[r for r in rows if r.get("kind") == "store" and r.get("pos") and nugget_of(r.get("code"))
           and int(r.get("n") or 0) > 0 and (area is None or r.get("area") == area)
           and (at is None or [int(v) for v in r["pos"][:3]] == [int(v) for v in at[:3]])]
    ore.sort(key=near)
    if nugget is None and ore:
        nugget = nugget_of(ore[0]["code"])
    out = [dict(pos=[int(v) for v in r["pos"][:3]], code=str(r["code"]).split(":")[-1], n=int(r["n"]))
           for r in ore if nugget_of(r["code"]) == nugget]
    return nugget, out


def nugget_store(rows, nugget, here=None, area=None, avoid=()):
    """Where the nuggets go when no to= is named: the store that holds such nuggets already (with room first), nearest."""
    def near(r):
        return geom.flat(here, r["pos"]) if here and r.get("pos") else 0
    have =[r for r in rows if r.get("kind") == "store" and r.get("pos") and str(r.get("code")).split(":")[-1] == nugget
            and (area is None or r.get("area") == area) and [int(v) for v in r["pos"][:3]] not in avoid]
    if not have:
        return None
    best = min(have, key=lambda r: (0 if int(r.get("free") or 0) > 0 else 1, near(r)))
    return [int(v) for v in best["pos"][:3]]


def plan(sources, free, nugget, to, bag_ore=0, goto_store=True):
    """The chain's steps and its counts. sources: [{pos, code, n}] of the ore (one store or several, nearest first);
    free: places free in the bag; to: [x,y,z] of the store for the nuggets; bag_ore: chunks of it in the bag already.
    -> (steps, info) with info = {total, planned, batches, more}."""
    total = sum(int(s["n"]) for s in sources) + int(bag_ore)
    each = max([per_chunk(s["code"]) for s in sources] + [1])
    k = batch_size(free, each)
    if k < 1:
        return [], dict(total=total, planned=0, batches=0, more=total, each=each, size=0)
    left = [dict(s, n=int(s["n"])) for s in sources if int(s["n"]) > 0]
    steps, planned, batches = [], 0, 0
    store = {"do": "store", "what": "=" + nugget, "pos": list(to[:3])}
    first = bool(bag_ore)
    while left or first:
        room = k - (int(bag_ore) if first else 0)
        batch, here = [], None
        for s in left:
            if room <= 0:
                break
            if here is not None and s["pos"] != here:
                break                   # one store a trip
            n = min(room, s["n"])
            batch.append({"do": "take", "what": "=" + s["code"], "n": n, "pos": list(s["pos"][:3])})
            here = s["pos"]
            s["n"] -= n
            room -= n
        legs = []
        if batch:
            p = here
            if goto_store:
                legs.append({"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": 2.5, "optional": True})
            legs += batch
        legs += [{"do": "craft", "what": nugget}, dict(store)]
        if len(steps) + len(legs) > MAX_STEPS:
            for b in batch:             # not in this chain: back to what is left
                src = next(s for s in left if s["code"] == b["what"][1:] and s["pos"] == b["pos"])
                src["n"] += b["n"]
            break
        steps += legs
        planned += sum(b["n"] for b in batch) + (int(bag_ore) if first else 0)
        batches += 1
        first = False
        left = [s for s in left if s["n"] > 0]
    return steps, dict(total=total, planned=planned, batches=batches, more=total - planned, each=each, size=k)


def label(nugget, info):
    return "%s в %s: кусков %d, партий %d по %d" % (LABEL, nugget, info["planned"], info["batches"], info["size"]) + (
        ", ещё %d — следующей командой" % info["more"] if info["more"] > 0 else "")


TOOK_RX = re.compile(r"\btook (?:ore|crystalizedore)-[a-z_\-]+ x(\d+)")
CRAFTED_RX = re.compile(r"\bcrafted (\d+) (nugget-[a-z]+)")
PUT_RX = re.compile(r"\bput (\d+) items? into the container at (-?\d+ -?\d+ -?\d+)")
LABEL_RX = re.compile(r"^%s в (nugget-[a-z]+): кусков (\d+)(?:.*?ещё (\d+))?" % LABEL)


def verdict(e):
    """The chain's end in one line («Итог тела: …»), or None when the event is not one of these chains."""
    if e.get("type") != "task" or e.get("do") != "seq" or e.get("state") not in ("done", "failed"):
        return None
    msg = str(e.get("msg") or "")
    m = LABEL_RX.match(msg)
    if not m:
        return None
    nugget, planned, more = m.group(1), int(m.group(2)), int(m.group(3) or 0)
    e["verdictOnly"] = True         # the agent reads this line, not the chain's 40 step notes (ctl.event_line)
    took = sum(int(n) for n in TOOK_RX.findall(msg))
    made = sum(int(n) for n, code in CRAFTED_RX.findall(msg) if code == nugget)
    put, where = 0, []
    for n, at in PUT_RX.findall(msg):
        put += int(n)
        if at not in where:
            where.append(at)
    fail = re.search(r"\d+\.(take|craft|store|goto): FAILED ([^|;]*)", msg)
    left = max(0, planned - took) + more
    head = "дробил руду: кусков из ящика %d → %d %s, сдано %d%s" % (took, made, nugget, put,
                                                                   " в " + ", ".join(where) if where else "")
    still = re.findall(r"(\d+) chunks of its ore still in the bag", msg)
    if still and int(still[-1]):
        head += "; в сумке остались куски руды ×%s (молот, место?)" % still[-1]
    if not fail:
        return "%s%s." % (head, "; руды в ящиках тело больше не нашло — дело сделано" if not more else
                          "; в ящиках ещё ~%d — снова `дробить`" % more)
    step, why = fail.group(1), fail.group(2).strip()
    if step == "store":
        return ("%s; МЕСТО КОНЧИЛОСЬ: самородки не легли (%s) — они в сумке; руды ещё ~%d. Освободи место или назови "
                "другой ящик: `дробить to=x,y,z`." % (head, why[:160], left))
    if step == "take":
        if took or made:
            return "%s; руду из ящика больше взять нечего (%s)." % (head, why[:120])
        return "НЕ ВЫШЛО — руду не взял: %s." % why[:200]
    if step == "craft":
        return "%s; дробить не вышло (%s): молот в сумке? руды ещё ~%d." % (head, why[:160], left)
    return "%s; оборвалось на %s: %s; руды ещё ~%d." % (head, step, why[:160], left)
