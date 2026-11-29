"""Whose the placed logs round a resident are: a building's, a plan's, the village's log stack, or nobody's (spare).

24.11 «Проба» e284: LehaBor told Забава «рядом со складом стоят брёвна грецкого ореха и дуба 3*3*4, их нужно убрать — только
те, что не относятся к постройкам». They were the village's four log stacks (done «logstack…» on its board: walnut, oak,
4×3×3 each). She could not tell building logs from spare ones, refused the goal, asked him to show them, and walked far
east looking. The village's records already hold the answer: the buildings' boxes (claudebots/buildings.json), every
plan's cells (claudebots/N/plans/*.json — a house, the architect's forge), the log stacks on the board. `брёвна` reads
them over a scan of the world round the resident (macros.s_logs).

    classify(data, bot, logs)       → groups [{kind: building|plan|stack|spare, name, cells, woods}]
    words(groups, here)             → the lines a resident reads
"""
import glob
import math
import os
import re

import jsonio

LOG_RX = re.compile(r"^(log-placed-|logsection-placed-|debarkedlog-|log-grown-)")
PLACED_RX = re.compile(r"^(log-placed-|logsection-placed-|debarkedlog-)")
WOOD = {"oak": "дуб", "walnut": "орех", "pine": "сосна", "birch": "берёза", "maple": "клён", "acacia": "акация",
        "kapok": "капок", "larch": "лиственница", "baldcypress": "кипарис", "ebony": "эбен", "purpleheart": "амарант",
        "redwood": "секвойя"}
NEAR_PLAN = 0               # a plan's own cell only (its walls), not the cells round it


def wood_of(code):
    m = re.match(r"^(?:log-placed|logsection-placed|debarkedlog)-([a-z]+)", str(code or ""))
    return m.group(1) if m else "?"


def _read(path):
    return jsonio.read(path)


def _village(data, bot):
    v = _read(os.path.join(data, "claudebots", "village.json")) or {}
    vid = ((v.get("members") or {}).get(str(bot)) or {}).get("village")
    for p in v.get("villages") or []:
        if p.get("id") == vid:
            return p
    return None


def stacks(data, bot):
    """[(key, rec)] of the resident's village log stacks (done «logstack», «logstack-N»)."""
    p = _village(data, bot) or {}
    d = p.get("done") or {}
    return [(k, r) for k, r in sorted(d.items()) if re.match(r"^logstack(-\d+)?$", k) and isinstance(r, dict)
            and isinstance(r.get("at"), list) and len(r["at"]) >= 3]


def _in_stack(rec, c):
    x0, y0, z0 = (int(v) for v in rec["at"][:3])
    return (x0 <= c[0] < x0 + int(rec.get("w") or 4) and y0 <= c[1] < y0 + int(rec.get("h") or 3)
            and z0 <= c[2] < z0 + int(rec.get("d") or 3))


def boxes(data):
    """[(name, box)] of the buildings the village knows (buildings.json)."""
    b = _read(os.path.join(data, "claudebots", "buildings.json")) or {}
    out = []
    for r in b.get("boxes") or []:
        box = r.get("box") or []
        if len(box) == 6:
            out.append((r.get("name") or "постройка", [int(v) for v in box]))
    return out


def plan_cells(data):
    """{(x, y, z): plan title} of every resident's plan (claudebots/N/plans/*.json; the forgotten ones not)."""
    out = {}
    for path in glob.glob(os.path.join(data, "claudebots", "*", "plans", "*.json")):
        p = _read(path)
        if not isinstance(p, dict):
            continue
        title = p.get("title") or p.get("name") or os.path.basename(path)[:-5]
        for c in p.get("cells") or []:
            if isinstance(c, list) and len(c) >= 3:
                try:
                    out.setdefault((int(c[0]), int(c[1]), int(c[2])), title)
                except (TypeError, ValueError):
                    continue
    return out


def _clusters(cells):
    """Touching cells (26 round) as groups."""
    left, out = set(cells), []
    while left:
        seed = left.pop()
        group, todo = [seed], [seed]
        while todo:
            c = todo.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        n = (c[0] + dx, c[1] + dy, c[2] + dz)
                        if n in left:
                            left.discard(n)
                            group.append(n)
                            todo.append(n)
        out.append(sorted(group))
    return out


def classify(data, bot, logs):
    """logs {(x, y, z): code} of placed logs → groups, buildings and plans first, then stacks, then the spare piles."""
    bx, pc, st = boxes(data), plan_cells(data), stacks(data, bot)
    groups = {}
    spare = {}
    for c, code in logs.items():
        if not PLACED_RX.match(str(code or "")):
            continue
        where = None
        if c in pc:
            where = ("plan", pc[c])
        else:
            for name, b in bx:
                if b[0] <= c[0] <= b[3] and b[1] <= c[1] <= b[4] and b[2] <= c[2] <= b[5]:
                    where = ("building", name)
                    break
        if where is None:
            for k, rec in st:
                if _in_stack(rec, c):
                    where = ("stack", k)
                    break
        if where is None:
            spare[c] = code
            continue
        groups.setdefault(where, {})[c] = code
    out = []
    for (kind, name), cells in groups.items():
        out.append(_group(kind, name, cells))
    for i, cl in enumerate(_clusters(list(spare))):
        out.append(_group("spare", "груда %d" % (i + 1), {c: spare[c] for c in cl}))
    order = {"building": 0, "plan": 1, "stack": 2, "spare": 3}
    return sorted(out, key=lambda g: (order[g["kind"]], g["name"]))


def _group(kind, name, cells):
    woods = {}
    for code in cells.values():
        w = wood_of(code)
        woods[w] = woods.get(w, 0) + 1
    cs = sorted(cells)
    return {"kind": kind, "name": name, "cells": [list(c) for c in cs], "woods": woods}


def _size(cells):
    xs, ys, zs = ([c[i] for c in cells] for i in range(3))
    return "%d×%d×%d" % (max(xs) - min(xs) + 1, max(zs) - min(zs) + 1, max(ys) - min(ys) + 1)


def _woods(w):
    return ", ".join("%s %d" % (WOOD.get(k, k), n) for k, n in sorted(w.items(), key=lambda kv: -kv[1]))


def _at(cells, here):
    c = min(cells, key=lambda c: math.dist(c, here)) if here else cells[0]
    d = math.dist(c, here) if here else 0
    return "%d %d %d%s" % (c[0], c[1], c[2], (", %d м" % round(d)) if here else "")


def words(groups, here=None, data=None, bot=None):
    """The lines for the resident: what is a building's or a plan's (not to touch), the village's stacks (its stock: taken
    for work; to clear one away — `брёвна убрать`), the spare piles."""
    if not groups:
        return "Поставленных брёвен рядом нет (деревья — не в счёт: их рубят)."
    out = []
    for g in groups:
        n = len(g["cells"])
        if g["kind"] == "building":
            out.append("- часть постройки «%s»: %d брёвен (%s) — не трогать" % (g["name"], n, _woods(g["woods"])))
        elif g["kind"] == "plan":
            out.append("- по чертежу «%s»: %d брёвен (%s) — стены постройки, не трогать" % (g["name"], n, _woods(g["woods"])))
        elif g["kind"] == "stack":
            num = g["name"].split("-")[-1] if "-" in g["name"] else "1"
            out.append("- штабель брёвен деревни №%s, %s у %s: %d (%s) — запас деревни, не постройка"
                       % (num, _size(g["cells"]), _at(g["cells"], here), n, _woods(g["woods"])))
        else:
            out.append("- лишние, ничьей постройке не нужны: %s у %s: %d (%s)"
                       % (_size(g["cells"]), _at(g["cells"], here), n, _woods(g["woods"])))
    free = [g for g in groups if g["kind"] in ("stack", "spare")]
    tail = ("Убрать не относящиеся к постройкам (штабели и лишние) на склад — `брёвна убрать` (только штабели — "
            "`брёвна убрать штабели`, только лишние — `брёвна убрать лишние`)." if free else
            "Все брёвна рядом — постройки: убирать нечего.")
    return "Брёвна рядом (по записям деревни: постройки, чертежи, штабели):\n" + "\n".join(out) + "\n" + tail


def to_clear(groups, which=""):
    """The groups `брёвна убрать [штабели|лишние]` takes away: never a building's or a plan's."""
    w = str(which or "").lower()
    kinds = ("stack",) if w.startswith("штаб") else ("spare",) if w.startswith("лишн") else ("stack", "spare")
    return [g for g in groups if g["kind"] in kinds]
