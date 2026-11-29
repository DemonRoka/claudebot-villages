"""Особая угольная яма — угольная камера зоны (zones.py, вид «Угольная камера»): что в камере, чем её заложить, где поджечь.

17.10: «куча проблем с заполнением особой угольной ямы, Михаил и Клод не могут это сделать». Камера в подвале у
мельницы (зона basement-charcoal) — замкнутый объём за дверцей печи (doorkiln) с дымоходом под железным люком. Угольной ямой
её делает игра, как обычную: поленницы (groundstorage с firewood) без щелей вокруг, на верхней — крышка-костёр (charcoal
at=…), люк сверху. Жители не знали, как её закладывать: `store` искал сундук и падал («no container»), а паспорт зоны
считал камерой рамку вокруг уже лежащих куч и называл «не хватает ~448», хотя пусто было 59 клеток из 75.

survey(cells) берёт снимок зоны (ZoneSurvey: pos, code, barrier по граням N E S W U D, combustible, contents, portal) и
находит камеру: от поленниц по воздуху и поленницам до стен, дверцы и люка. Воздух прямо под люком — место крышки (не
закладывается). Ушло за край снимка — камера не замкнута. Пустые клетки идут от дальней от дверцы стены к ней, снизу вверх:
бот кладёт последние у входа, стоя в проёме, и не замуровывает себя.
"""
import math
import os
import time

import jsonio

DIRS = [(0, 0, -1), (1, 0, 0), (0, 0, 1), (-1, 0, 0), (0, 1, 0), (0, -1, 0)]       # N E S W U D, as the snapshot's faces
OPP = [2, 3, 0, 1, 5, 4]
PILE = 32                   # firewood in a full pile (the game's stacking capacity)
MAX_CELLS = 1500            # a bigger «chamber» is the open world, not a pit


def _code(c):
    return str((c or {}).get("code") or "").split(":")[-1]


def firewood(c):
    """Firewood in a ground-storage pile, or None if the cell holds none."""
    if _code(c) != "groundstorage":
        return None
    n = sum(int(i.get("n") or 0) for i in c.get("contents") or [] if str(i.get("code") or "").split(":")[-1] == "firewood")
    return n or None


def survey(cells, seed=None):
    """The chamber in a zone snapshot's cells. state: ok (closed, one), open (it runs out of the snapshot), ambiguous (piles in
    several separate places), nopiles; fill — empty cells in laying order; topup — piles not full; need — firewood to finish."""
    grid = {tuple(c["pos"]): c for c in cells if c.get("pos") and not c.get("unknown")}
    piles = {p: n for p, n in ((p, firewood(c)) for p, c in grid.items()) if n}
    starts = sorted(piles) or ([tuple(seed)] if seed else [])
    if not starts:
        return {"state": "nopiles", "piles": 0, "wood": 0, "fill": [], "topup": [], "need": None, "gaps": [], "leaks": [],
                "ignition": None, "door": None, "interior": 0}
    seen, todo, air, gaps, leaks, doors, ignitions = set(), [starts[0]], [], [], [], [], []
    gapkeys = set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        if p not in piles:
            air.append(p)
        if len(seen) > MAX_CELLS:
            break
        for f, d in enumerate(DIRS):
            q = (p[0] + d[0], p[1] + d[1], p[2] + d[2])
            if q in seen:
                continue
            c = grid.get(q)
            if c is None:
                if q not in leaks:
                    leaks.append(q)
                continue
            if q in piles:
                todo.append(q)
                continue
            code = _code(c)
            if code == "air":
                above = grid.get((q[0], q[1] + 1, q[2])) or {}
                if above.get("portal") == "hatch":
                    if not any(i["pos"] == list(q) for i in ignitions):
                        ignitions.append({"pos": list(q), "hatch": above.get("pos"), "closed": not above.get("open"),
                                          "sealed": (above.get("barrier") or [0] * 6)[5] == 1})
                    continue
                todo.append(q)
                continue
            if c.get("portal") == "door" or code.startswith("doorkiln"):
                if list(q) not in doors:
                    doors.append(list(q))
            face = (c.get("barrier") or [0] * 6)[OPP[f]]
            if (c.get("combustible") or face < 1) and q not in gapkeys:
                gapkeys.add(q)
                gaps.append({"pos": list(q), "code": code})
    together = all(p in seen for p in piles)
    state = "ambiguous" if not together else "open" if leaks or len(seen) > MAX_CELLS else "ok"
    door = doors[0] if doors else None

    def order(p):
        far = math.hypot(p[0] - door[0], p[2] - door[2]) if door else 0
        return (-round(far, 3), p[1], p[0], p[2])
    fill = [list(p) for p in sorted(air, key=order)]
    topup = [[list(p), PILE - n] for p, n in sorted(piles.items(), key=lambda kv: order(kv[0])) if n < PILE and p in seen]
    return {"state": state, "interior": len(seen), "piles": sum(1 for p in piles if p in seen),
            "wood": sum(n for p, n in piles.items() if p in seen), "fill": fill, "topup": topup,
            "need": len(fill) * PILE + sum(t[1] for t in topup), "gaps": gaps, "leaks": [list(q) for q in leaks[:12]],
            "ignition": ignitions[0] if ignitions else None, "ignitions": ignitions, "door": door,
            "box": [min(p[i] for p in seen) for i in range(3)] + [max(p[i] for p in seen) for i in range(3)]}


def describe(s, zone_name="камера"):
    """One paragraph for the agent and the player."""
    if s["state"] == "nopiles":
        return ("%s: поленниц в ней нет — не знаю, где внутренность. Положи первую поленницу у дальней от входа стены "
                "(build what=firewood n=32 cells=[[x,y,z]]) или дай `камера at=x,y,z` — клетку внутри." % zone_name)
    parts = ["%s: %d клеток внутри, поленниц %d (%d поленьев), пусто %d%s" % (
        zone_name, s["interior"], s["piles"], s["wood"], len(s["fill"]),
        ", не доложено в %d" % len(s["topup"]) if s["topup"] else "")]
    if s["state"] == "ambiguous":
        parts.append("поленницы лежат в нескольких местах, одна камера не складывается — проверь, что всё внутри одной")
    elif s["state"] == "open":
        parts.append("камера не замкнута: выходит наружу у %s" % ", ".join(" ".join(map(str, q)) for q in s["leaks"][:4]))
    else:
        parts.append("закладывать ещё %d поленьев" % s["need"] if s["need"] else "заложена полностью")
    ig = s.get("ignition")
    if ig:
        parts.append("крышка — в %s под люком %s (%s)" % (" ".join(map(str, ig["pos"])), " ".join(map(str, ig["hatch"])),
                                                       "закрыт" if ig["closed"] else "открыт"))
    else:
        parts.append("места для крышки (воздух под люком над поленницей) не нашёл")
    if s["door"]:
        parts.append("вход — дверца %s" % " ".join(map(str, s["door"])))
    if s["gaps"]:
        parts.append("щели: %s" % ", ".join("%s (%s)" % (" ".join(map(str, g["pos"])), g["code"]) for g in s["gaps"][:6]))
    return "; ".join(parts) + "."


def charcoal_zones(data):
    import zones
    return [z for z in zones.registry(data)["zones"].values() if z.get("kind") == "charcoal"]


def fresh(data, zid, timeout=40):
    """A new scan of the zone (the mod's ZoneSurvey), read in: its snapshot cells, or None when the mod did not answer."""
    import zones
    rid = zones.request(data, zid, force=True)
    path = os.path.join(str(zones.root(data)), "results", rid + ".json")
    deadline = time.time() + timeout
    while time.time() < deadline and not os.path.exists(path):
        time.sleep(0.5)
    zones.collect(data)
    snap = os.path.join(str(zones.root(data)), "snapshots", zid + ".json")
    s = jsonio.read(snap, None, kind=dict)
    if s is None:
        return None
    return s.get("cells") if s.get("requestId") == rid else None
