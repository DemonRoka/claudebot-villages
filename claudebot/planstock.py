"""Места под запас в чертеже: дрова и другие кучи — не клетки постройки, а места, куда их складывают.

19.11 (заказ 367 на «Пробе», дровяник): дрова, брёвна на земле, стопки — запас деревни, жители кладут его, куда
решат; в чертёж они не входят. У особой постройки (дровяник, склад, навес печей) чертёж несёт «места под запас» —
пустые клетки с подсказкой «сюда складывать дрова», видом и вместимостью, а не блоки, которые надо поставить. До того
`build plan=` ставил поленницы дровяника сам, их не хватало (по одной на клетку вместо стопки), распорядок брал дрова из
только что сложенных куч — полчаса туда-обратно.

    is_stock(code)          клетка-куча запаса (дрова, стопка, кучка палок, досок), а не блок постройки
    split(cells)            (клетки постройки, места под запас) — из списка клеток чертежа
    normalize(plan)         чертёж без клеток запаса, с plan["storage"]; повторно — без изменений
    spots_of(plan, what)    места под запас чертежа (и старые клетки дров в нём — тоже места): [{at, what, hint, cap}]

Читатели чертежей (распорядок, мод — Housing.cs PlanSkill) старые клетки дров пропускают так же: это места, не материалы.
"""
import re

# What a plan may hold as a place for stock, never as a cell to build: piles laid on the ground (GroundStorable).
STOCK = re.compile(r"^(?:game:)?(firewood|groundstorage|stick|plank-[a-z]+|log-?pile|firewoodpile)$")
WHAT = {"firewood": "firewood"}
HINT = {"firewood": "сюда складывать дрова"}
CAP = {"firewood": 32}       # firewood.json GroundStorable Stacking, stackingCapacity 32 (woodpile.PER_CELL)


def is_stock(code):
    return bool(STOCK.match(str(code or "")))


def _what(code):
    m = STOCK.match(str(code or ""))
    w = m.group(1) if m else str(code)
    return "firewood" if w in ("firewood", "firewoodpile", "groundstorage", "log-pile", "logpile") else w


def spot(at, what="firewood", hint=None, cap=None):
    return {"at": [int(v) for v in at[:3]], "what": what, "hint": hint or HINT.get(what, "место под %s" % what),
            "cap": int(cap or CAP.get(what, 32))}


def split(cells):
    """(cells to build, storage spots) of a plan's cells [[x, y, z, code], ...]."""
    keep, spots = [], []
    for c in cells or []:
        if len(c) >= 4 and is_stock(c[3]):
            spots.append(spot(c, _what(c[3])))
        else:
            keep.append(c)
    return keep, spots


def normalize(plan):
    """The plan with its stock cells moved to plan["storage"] (in place; returns it). Idempotent."""
    if not isinstance(plan, dict):
        return plan
    keep, spots = split(plan.get("cells"))
    if spots:
        plan["cells"] = keep
        have = {tuple(s["at"]) for s in plan.get("storage") or []}
        plan["storage"] = list(plan.get("storage") or []) + [s for s in spots if tuple(s["at"]) not in have]
        mats = plan.get("materials")
        if isinstance(mats, dict):
            for k in [k for k in mats if is_stock(k)]:
                mats.pop(k)         # (not a material of the building: its stock)
    return plan


def spots_of(plan, what=None):
    """The plan's storage spots — its own, and stock cells of a plan drawn before (they are places too)."""
    out = [dict(s) for s in (plan or {}).get("storage") or [] if isinstance(s, dict) and s.get("at")]
    seen = {tuple(s["at"][:3]) for s in out}
    for s in split((plan or {}).get("cells"))[1]:
        if tuple(s["at"]) not in seen:
            out.append(s)
            seen.add(tuple(s["at"]))
    return [s for s in out if what is None or s.get("what") == what]
