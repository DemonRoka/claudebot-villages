"""Рогоз: где его сажать и как деревня им пользуется (16.11: «садить в воде его не обязательно, он растёт где
угодно; корни можно высадить на окраине деревни или в специально отведённой зоне, как зона сада или огорода»).

Правило игры (docs/game-facts.md, «Рогоз»): корень рогоза садят шифтом на блок — `ItemCattailRoot` ставит срезанный куст
(`tallplant-coopersreed-land-harvested-free`) в клетку над кликнутым блоком, а `BlockReeds.TryPlaceBlock` требует одного:
под клеткой блок с плодородием (почва, илистый гравий…). Воды рядом не нужно; куст отрастает целым за 168 игровых часов
(7 суток) при температуре от 2 °C.

Здесь:
  - зона «Рогоз» (zones.py, kind `reeds`): рисуется в панели; её середина записывается на доску деревни как находка
    `cattails` — верхушки (корзины) и корни (крайний случай) берёт обычный распорядок, как у дикого рогоза;
  - `site(ctx, n)` — где садить корни: в зоне «Рогоз» своего поселения, иначе на окраине деревни — не на дорожках, не у
    дверей и дворов (kilnsite.blocked), не ближе к постройкам, чем нужно; места нет — None;
  - `deeds(ctx, rt)` — для routine.plan: житель, у которого в сумке корни, не нужные на еду (крайний случай — не они), сажает
    их в зоне (или на окраине, если корни дал игрок под посадку).
"""
import json
import math
import re

import zones

ROOT_RX = r"^(cattail|tule|papyrus)root$"
GAP = 2                     # a root every GAP blocks in a bed's lattice (a cut reed stands by a cut reed; they spread)
BED_MAX = 24                # points of the lattice at most in one order
EDGE_PAD = 8                # the edge lies this far beyond the farthest store, plot or building of the village
EDGE_MIN, EDGE_MAX = 18, 84
EDGE_ANGLES = 12
EDGE_MARGIN = 3             # clear cells round the point (paths, doors, yards: kilnsite.blocked)
EDGE_SPREAD = 6             # the points of a bed on the edge lie within this of its anchor
OTHER_ZONES = ("garden", "orchard", "storage", "dig", "kiln", "firing", "home", "workshop", "husbandry", "charcoal", "mine",
               "quarry", "custom")      # (zones a root is not planted into or beside: gardens, orchards, yards, digs…)
ZONE_MARGIN = 2


def reeds_zones(data, place=None):
    """Active zones «Рогоз» (of a place, when given), nearest id order."""
    out = []
    for z in (zones.registry(data).get("zones") or {}).values():
        if z.get("kind") == "reeds" and z.get("status") == "active" and (place is None or z.get("place") == place):
            out.append(z)
    return sorted(out, key=lambda z: z["id"])


def centre(z):
    b = z["boxes"][0]
    return [(b[0] + b[3]) // 2, (b[2] + b[5]) // 2]


def lattice(z, n, gap=GAP):
    """[[x, z]] of up to n points on a lattice inside the zone's boxes, the row-by-row order (the body walks along them)."""
    pts = []
    for b in z["boxes"]:
        x = b[0]
        row = 0
        while x <= b[3]:
            zz = b[2] + (gap // 2 if row % 2 else 0)
            while zz <= b[5]:
                pts.append([x, zz])
                zz += gap
            x += gap
            row += 1
    return pts[:max(1, min(BED_MAX, n))]


def _extent(ctx):
    """How far from the centre the village's own things lie (stores, plots, buildings), blocks."""
    c = ctx.center()
    if not c:
        return EDGE_MIN
    far = 0.0
    view = getattr(ctx, "view", None) or {}
    for s in view.get("stores") or []:
        p = s.get("pos")
        if isinstance(p, list) and len(p) >= 3:
            far = max(far, math.dist([p[0], p[-1]], c))
    for pl in (view.get("plots") or []):
        p = (pl or {}).get("pos") or (pl or {}).get("at")
        if isinstance(p, list) and len(p) >= 2:
            far = max(far, math.dist([p[0], p[-1]], c))
    try:
        import kilnsite
        for x1, z1, x2, z2, _why in kilnsite.zones(ctx)["boxes"]:
            for px, pz in ((x1, z1), (x2, z1), (x1, z2), (x2, z2)):
                far = max(far, math.dist([px, pz], c))
    except Exception:      # noqa: BLE001
        pass
    return int(max(EDGE_MIN, min(EDGE_MAX, far + EDGE_PAD)))


def edge_site(ctx):
    """[x, z] on the village's edge, clear of paths, doors, yards and buildings (kilnsite.blocked), or None."""
    c = ctx.center()
    if not c:
        return None
    try:
        import kilnsite
        zs = kilnsite.zones(ctx)
    except Exception:      # noqa: BLE001
        kilnsite, zs = None, None
    start = (int(getattr(ctx, "vid", 0) or 0) * 5) % EDGE_ANGLES
    inner = _extent(ctx)
    for ring in (0, 6, 12):
        for i in range(EDGE_ANGLES):
            a = 2 * math.pi * ((start + i) % EDGE_ANGLES) / EDGE_ANGLES
            x, z = int(round(c[0] + (inner + ring) * math.cos(a))), int(round(c[-1] + (inner + ring) * math.sin(a)))
            if kilnsite is not None and kilnsite.blocked(ctx, x, z, zs, margin=EDGE_MARGIN):
                continue
            if in_other_zone(ctx.data, x, z, margin=EDGE_MARGIN):
                continue
            return [x, z]
    return None


def in_other_zone(data, x, z, margin=ZONE_MARGIN):
    """The cell (or its margin) lies in a zone of another use (not a bed of reeds): a garden, an orchard, a store, a dig…"""
    for zn in (zones.registry(data).get("zones") or {}).values():
        if zn.get("kind") not in OTHER_ZONES or zn.get("status") in ("retired",):
            continue
        for bx in zn.get("boxes") or []:
            if bx[0] - margin <= x <= bx[3] + margin and bx[2] - margin <= z <= bx[5] + margin:
                return zn.get("name") or zn.get("id")
    return None


def edge_cells(ctx, n=BED_MAX):
    """[[x, z]] up to n holes for roots on the village's edge — each checked one by one (the mod plants within one block of a
    point: `cells=` with r=1): clear of paths, doors, yards and buildings (kilnsite.blocked with a margin) and of the zones of
    other uses (a garden, an orchard…). [] when none."""
    anchor = edge_site(ctx)
    if not anchor:
        return []
    try:
        import kilnsite
        zs = kilnsite.zones(ctx)
    except Exception:      # noqa: BLE001
        kilnsite, zs = None, None
    pts = []
    for dx in range(-EDGE_SPREAD, EDGE_SPREAD + 1, GAP):
        for dz in range(-EDGE_SPREAD, EDGE_SPREAD + 1, GAP):
            x, z = anchor[0] + dx, anchor[1] + dz
            if kilnsite is not None and kilnsite.blocked(ctx, x, z, zs, margin=EDGE_MARGIN):
                continue
            if in_other_zone(ctx.data, x, z):
                continue
            pts.append([x, z])
    pts.sort(key=lambda p: math.dist(p, anchor))
    return pts[:max(1, min(BED_MAX, n))]


def site(ctx, n=BED_MAX):
    """(how, args) of where to plant n roots: ("зона «…»", {cells, r, gap}) or ("окраина деревни", {x, z, r, gap}); None."""
    zs = reeds_zones(ctx.data, getattr(ctx, "vid", None))
    if zs:
        c = ctx.pos() or ctx.center() or [0, 0]
        z = min(zs, key=lambda q: math.dist([centre(q)[0], centre(q)[1]], [c[0], c[-1]]))
        return "зона «%s»" % z["name"], {"cells": lattice(z, n), "r": 1, "gap": 1}
    cells = edge_cells(ctx, n)
    if cells:
        return "окраина деревни", {"cells": cells, "r": 1, "gap": 1}
    return None


def argv(what, n, args):
    out = ["plant", "what=" + what, "n=%d" % n]
    for k, v in args.items():
        out.append("%s=%s" % (k, json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, list) else v))
    return out


def deeds(ctx, rt):
    """For routine.plan: roots in the bag that are no food go into a bed of the village's zone «Рогоз»."""
    if getattr(ctx, "vid", None) is None:
        return
    try:
        code, n = ctx.best(ROOT_RX)
    except Exception:      # noqa: BLE001
        return
    if not code or n <= 0:
        return
    try:
        import errandhold
        given = bool(errandhold.holds(ctx.data, ctx.id, [code]))        # a player's roots «to plant»: always seed
    except Exception:      # noqa: BLE001
        given = False
    if not given:
        try:
            import eating
            import foodstock
            if foodstock.roots_last_resort(ctx) or eating.roots_ok(ctx):
                return                  # the last resort (the body's or the village's): the roots are food now, not seed
        except Exception:      # noqa: BLE001
            pass
    if not reeds_zones(ctx.data, ctx.vid):
        return                          # no bed: only an errand's roots are planted (the agent's `plant`, reedsite.py)
    got = site(ctx, n)
    if not got:
        return
    how, args = got
    import routine
    import time

    def later(r, c, msg):           # (the bed full or no soil: not again at once — the roots stay for the next try)
        r.st["aside"]["reeds-plant"] = time.time() + 1800
    yield routine.Deed("reeds-plant", "посадить корни рогоза (%d): %s" % (n, how), argv(code, n, args), quiet=True,
                       ok=r"planted [1-9]", fail=later)
