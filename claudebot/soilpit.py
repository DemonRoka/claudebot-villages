"""A tidy soil pit in the quarry plot of the bot's place (a plot «карьер» on the board, macros.ground_rule): dug a layer
at a time, each layer a ring narrower than the one above it (steps a block high: one walks in and out), and never down
to the rock — the last soil over it stays, and the grass grows back on it (13.10, for the tunnel's road:
«почву для дороги можно выкапывать в поле за территорией дома, чтобы не портить общий вид»).

The plan comes from scans of the plot taken once (the ground as it was), so the pit keeps its shape however the trips
fall; the state lives in the caller's memory (tunnelroad: road["pit"]), the deeds are the caller's actions.
"""
import re
import time

import cellar
import village

DEPTH = 3           # layers at most
KEEP = 1            # soil blocks left over the rock: the grass grows back on them
BATCH = 32          # cells an order
OPEN = re.compile(r"^(snowlayer|tallgrass|fern|flower|loose|wildvine|tallplant|smallberry)")


def plot(data, bot):
    """The quarry plot of the bot's place: (id, [x1, z1, x2, z2]) or (None, None)."""
    try:
        b = village.load(data)
    except (OSError, TypeError, ValueError):
        return None, None
    for p in village._place(b, village.place_of(b, bot)).get("plots") or []:
        if re.search(r"карьер|quarry", (p.get("purpose") or "").lower()) and p.get("area"):
            return p["id"], [int(v) for v in p["area"]]
    return None, None


def scan_boxes(area, ylo, yhi, most=4000):
    """The plot cut into strips of rows a scan can take (a scan: 4096 blocks at most)."""
    x1, z1, x2, z2 = area
    rows = max(1, most // ((yhi - ylo + 1) * (x2 - x1 + 1)))
    return [[x1, ylo, z, x2, yhi, min(z2, z + rows - 1)] for z in range(z1, z2 + 1, rows)]


def columns(msg, box):
    """{"x,z": [top, soil depth]} of a scan of `box`: the top is the highest block that is not air or a plant; a column
    whose top is not soil is left out (a bush, a stone, water: not dug)."""
    cells = cellar.parse_scan(msg or "")
    if cells is None:
        return None
    out = {}
    for x in range(box[0], box[3] + 1):
        for z in range(box[2], box[5] + 1):
            top = next((y for y in range(box[4], box[1] - 1, -1)
                        if (x, y, z) in cells and not OPEN.match(cells[(x, y, z)])), None)
            if top is None or top == box[4] or not cells[(x, top, z)].startswith("soil-"):
                continue                    # (a top at the box's ceiling: something stands higher — not a field)
            d = 0
            while (x, top - d, z) in cells and cells[(x, top - d, z)].startswith("soil-"):
                d += 1
            out["%d,%d" % (x, z)] = [top, d]
    return out


def cells(pit):
    """The pit's cells in the order they are dug: layer by layer, each a ring narrower; rows to and fro."""
    x1, z1, x2, z2 = pit["area"]
    cols = pit.get("cols") or {}
    out = []
    for k in range(DEPTH):
        for j, z in enumerate(range(z1 + k, z2 - k + 1)):
            xs = list(range(x1 + k, x2 - k + 1))
            for x in (xs if j % 2 == 0 else xs[::-1]):
                c = cols.get("%d,%d" % (x, z))
                if c and c[1] >= k + 1 + KEEP:
                    out.append([x, c[0] - k, z])
    return out


def left(pit):
    """(soil still to dig, soil in the whole pit) — None before it is looked at."""
    if not pit or len(pit.get("seen") or []) < len(pit.get("boxes") or [1]):
        return None
    plan = cells(pit)
    return max(0, len(plan) - int(pit.get("next") or 0)), len(plan)


def deed(rt, ctx, mem, need, key):
    """The next deed for `need` soil out of the pit: a scan of it (once), else a dig of the next cells. None: no quarry
    plot, the pit spent, or a deed of it set aside."""
    pid, area = plot(ctx.data, ctx.id)
    if area is None:
        return None
    pit = mem.get("pit") or {}
    if pit.get("plot") != pid or pit.get("area") != area:
        y = int((ctx.pos() or [0, 116, 0])[1])
        pit = mem["pit"] = {"plot": pid, "area": area, "next": 0, "cols": {}, "seen": [],
                            "boxes": scan_boxes(area, y - 9, y + 6)}
    if pit.get("spent"):
        return None
    aside = rt.st["aside"]
    seen = pit.setdefault("seen", [])
    if len(seen) < len(pit["boxes"]):
        if aside.get(key + "-scan", 0) > time.time():
            return None
        i = len(seen)
        pit["scanning"] = i
        return rt.action(key + "-scan", "осмотреть карьер для почвы (%d из %d)" % (i + 1, len(pit["boxes"])),
                         {"do": "scan", "box": pit["boxes"][i]})
    plan = cells(pit)
    at = int(pit.get("next") or 0)
    if at >= len(plan):
        pit["spent"] = time.time()
        return None
    if aside.get(key + "-dig", 0) > time.time():
        return None
    batch = plan[at:at + max(1, min(BATCH, need))]
    pit["batch"] = {"at": at, "n": len(batch)}
    layer = next((k for k in range(DEPTH) if batch[0][1] == (pit["cols"].get("%d,%d" % (batch[0][0], batch[0][2])) or [0])[0] - k), 0)
    return rt.action(key + "-dig", "накопать почвы в карьере: %d клеток (слой %d, %d из %d)" % (len(batch), layer + 1, at, len(plan)),
                     {"do": "dig", "cells": batch, "only": "soil-", "pickup": True})


TRIES = 3          # the same cells not all dug after this many orders: passed over


def _dug(pit, message):
    """A dig's answer: all of the batch gone — the next cells; some «not dug yet» (out of reach, the bag full) — the
    same again, up to TRIES (a pillar left in the pit spoils it; a cell no one can reach must not stop it)."""
    b = pit.get("batch") or {}
    if b.get("at") != pit.get("next"):
        return
    if re.search(r"dug \d+ of", message or "") and "not dug yet" not in (message or ""):
        pit["next"] = b["at"] + b["n"]
        pit.pop("tries", None)
        pit.pop("triesAt", None)
        return
    pit["tries"] = (pit.get("tries") or 0) + 1 if pit.get("triesAt") == b["at"] else 1
    pit["triesAt"] = b["at"]
    if pit["tries"] >= TRIES:
        pit["next"] = b["at"] + b["n"]
        pit.pop("tries", None)
        pit.pop("triesAt", None)


def receipt(rt, job, message, mem):
    """A scan of the pit read into its columns; a dig moves the pit on."""
    pit = mem.get("pit") or {}
    if job["key"].endswith("-scan"):
        i = pit.get("scanning")
        if i is None or i in pit.get("seen", []) or i >= len(pit.get("boxes") or []):
            return
        cols = columns(message, pit["boxes"][i])
        if cols is None:
            return
        pit.setdefault("cols", {}).update(cols)
        pit.setdefault("seen", []).append(i)
        pit.pop("scanning", None)
    elif job["key"].endswith("-dig"):
        _dug(pit, message)


def failed(rt, job, msg, mem):
    """A scan of a place not loaded yet: again in a few seconds, no failure counted (the mod loads it as it answers);
    a dig that dug nothing — one try of the batch."""
    if job["key"].endswith("-scan") and "not loaded" in (msg or ""):
        rt.st["aside"][job["key"]] = time.time() + 6
        rt.st["fails"].pop(job["key"], None)
    elif job["key"].endswith("-dig"):
        _dug(mem.get("pit") or {}, msg)
