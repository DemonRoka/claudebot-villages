"""Хранилище — на землю, а не в неё (15.11 «Проба», Зарево e124, Путята): агент дважды ставил кувшин-хранилище
`build what=storagevessel-…-fired cells=[[x,110,z]]` — в клетку самой земли (лесная подстилка forestfloor — это земля),
игра отвечала «that is the ground itself — to put it ON the ground, give y=111», а он сказал старосте «места заняты лесной
подстилкой». Игрок ставит блок на землю, щёлкнув по её верху: клетка над землёй.

    lift(order, data)   приказ агента `build` хранилища (сундук, короб, сосуд, ящик) с клетками в земле по снимку
                        местности мода (terrain.py): такие клетки поднимаются на верх земли; (приказ, слова) — слова, если
                        поднял
"""
import json
import re

STORE_BLOCK = re.compile(r"^(storagevessel-[a-z]+-fired|chest-|trunk-|stationarybasket|crate$|labeledchest-)")


class _Data:
    def __init__(self, data):
        self.data = data


def _cells(order):
    cells = order.get("cells")
    if isinstance(cells, str):
        try:
            cells = json.loads(cells)
        except ValueError:
            return None
    return cells if isinstance(cells, list) else None


def lift(order, data):
    """(order, words): a store's cells that lie in the ground (its top block, by the terrain snapshot) put on it."""
    what = str(order.get("what") or "").split(":")[-1]
    cells = _cells(order)
    if order.get("do") != "build" or not cells or order.get("replace") or order.get("plan"):
        return order, ""
    try:
        import storeput
        import terrain
    except Exception:      # noqa: BLE001
        return order, ""
    out, moved = [], []
    for c in cells:
        if not isinstance(c, list) or len(c) < 3:
            return order, ""
        code = str(c[3]).split(":")[-1] if len(c) > 3 else what
        if not STORE_BLOCK.match(code):
            out.append(c)
            continue
        x, y, z = int(c[0]), int(c[1]), int(c[2])
        try:
            col = terrain.load(data, x // terrain.CS, z // terrain.CS)
            g = terrain.ground(col, x, z) if col is not None else None
        except Exception:      # noqa: BLE001
            g = None
        if g is None or int(g[0]) != y:
            out.append(c)          # (not the ground's top block by the snapshot — over it, or under it as in a cellar: as given)
            continue
        on = storeput._over_ground(_Data(data), x, z, code.startswith("storagevessel-"))
        if not on:
            out.append(c)          # (the top not free: the mod's own answer says why)
            continue
        out.append([x, int(on), z] + list(c[3:]))
        moved.append("%d %d %d → %d" % (x, y, z, int(on)))
    if not moved:
        return order, ""
    return dict(order, cells=out), ("хранилище ставлю на землю, а не в неё (клетка над землёй): %s" % ", ".join(moved))
