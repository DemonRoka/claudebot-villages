"""Где сажать корни рогоза, когда место не названо (16.11 «Проба»: Путята у склада — `plant what=cattailroot n=16` без
места: мод сажает вокруг тела (6 м), у склада воды нет — «no fertile ground by water … within 6 m of …», и он так и не пошёл
к воде). Воды игра не просит (ItemCattailRoot/BlockReeds: плодородный блок под клеткой — и всё; docs/game-facts.md), так что место —
зона «Рогоз» поселения или окраина деревни (reedwork.site); не нашлось — ближайший известный рогоз, затем вода.

Здесь: приказ `plant` с корнем рогоза/камыша/папируса и без места (x= z= pos= cells= player= pot=) получает место. Тело
само дойдёт до каждой лунки (PlantArea ходит по ним). Места нет — приказ уходит как был, а мод скажет, чего нет.
"""
import math
import re

ROOT_RX = re.compile(r"^(cattail|tule|papyrus)root$")
PLACE_KEYS = ("x", "z", "pos", "cells", "player", "pot", "at")
MAX_DIST = 180          # a known reed or water this far from the body is still walked to for planting
R = 8                   # planting round the site: the mod looks for a bank or a shallow within this


def wants_site(order):
    """The plant order is for reed roots and names no place."""
    if str(order.get("do")) != "plant" or not ROOT_RX.match(str(order.get("what") or "").lstrip("=")):
        return False
    return not any(order.get(k) is not None for k in PLACE_KEYS)


def _finds(view, kinds):
    finds = (view or {}).get("finds") or {}
    out = []
    if not isinstance(finds, dict):
        return out
    for kind in kinds:
        for f in finds.get(kind) or []:
            p = f.get("pos") if isinstance(f, dict) else None
            if isinstance(p, list) and len(p) >= 3:
                out.append([int(p[0]), int(p[1]), int(p[2])])
    return out


def pick(view, pos, ask=None):
    """[x, z, why] of the nearest place to plant roots by, or None: the board's reeds and cattails, else water."""
    if not pos:
        return None
    here = [pos[0], pos[-1]]

    def near(rows):
        rows = [p for p in rows if math.dist([p[0], p[2]], here) <= MAX_DIST]
        return min(rows, key=lambda p: math.dist([p[0], p[2]], here)) if rows else None
    p = near(_finds(view, ("cattails", "reeds")))
    if p:
        return p[0], p[2], "там, где знают рогоз"
    p = near(_finds(view, ("water",)))
    if p is None and ask is not None:
        try:
            import gardensite
            rows = gardensite._waters(view, [pos[0], pos[1], pos[-1]] if len(pos) >= 3 else pos, ask)
            p = near(rows)
        except Exception:      # noqa: BLE001
            p = None
    if p:
        return p[0], p[2], "у воды"
    return None


def order(order_, view, pos, ask=None, ctx=None):
    """The plant order with a place: a bed of the village's zone «Рогоз», else the village's edge (reedwork.py: the game
    wants no water — fertile ground only), else the nearest known reeds or water; as it was when none is known."""
    if not wants_site(order_):
        return order_
    if ctx is not None:
        try:
            import reedwork
            got = reedwork.site(ctx, int(order_.get("n") or reedwork.BED_MAX))
        except Exception:      # noqa: BLE001
            got = None
        if got:
            how, args = got
            out = dict(order_, **args)
            print("корни сажаю: %s" % how)
            return out
    got = pick(view, pos, ask)
    if not got:
        return order_
    x, z, why = got
    out = dict(order_, x=x, z=z)
    out.setdefault("r", R)
    print("корни сажаю %s: к %d %d (до %d м)" % (why, x, z, round(math.dist([pos[0], pos[-1]], [x, z]))))
    return out
