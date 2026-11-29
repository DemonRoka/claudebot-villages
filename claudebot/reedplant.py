"""Reeds planted back from their roots (Planting.cs `plant what=tuleroot`): a cut reed of the kind, which grows whole
again in 168 game hours (assets: tallplant transientProps; it stops below 4 °C). A cut reed is just what the digging
for roots takes (macros.s_roots), so the cells planted are written here and left alone while they grow (19.10, the
reeds round Смоляной Бор dug out to the ground, e348: «часть корней сажать обратно у пруда»).

claudebots/reed-plantings.json: [{"pos": [x, y, z], "t": seconds}]
"""
import jsonio
import os
import re
import time

YOUNG = 8 * 3600        # real seconds a planted reed is left alone (7 game days at the world's 48-minute day: 5.6 h)


def _path(data):
    return os.path.join(data, "claudebots", "reed-plantings.json")


def _load(data):
    return jsonio.read(_path(data), [], kind=list)


def remember(data, msg):
    """The cells a plant order of roots answered with («reeds at x y z, x y z»): written down, the old ones dropped."""
    m = re.search(r"reeds at ([-\d ,]+)", msg or "")
    if not m:
        return 0
    cells = [[int(v) for v in c.split()] for c in m.group(1).split(",") if len(c.split()) == 3]
    now = time.time()
    rows = [r for r in _load(data) if now - float(r.get("t") or 0) < YOUNG]
    rows += [{"pos": c, "t": round(now)} for c in cells]
    jsonio.write(_path(data), rows[-500:], ensure_ascii=True)
    return len(cells)


def cells(data):
    """{(x, y, z)} of the reeds planted lately, still growing."""
    now = time.time()
    return {tuple(r["pos"]) for r in _load(data) if now - float(r.get("t") or 0) < YOUNG and len(r.get("pos") or []) == 3}
