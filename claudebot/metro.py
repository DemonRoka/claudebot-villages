"""The world's translocators as a way to travel (19.10: «важно убедиться, что Нарам сам туда дойдёт, используя
систему телепортов при построении своего маршрута»).

The working translocators and where each sends (the save, read only — admin/translocators.py, the panel's «Телепорты»)
are kept in claudebots/metro.json (looked at again after METRO_TTL). A trip from a place to another is the cheapest chain
of walks and translocators: walk to one (on foot, its depth under the land counted: the way down to it), stand in it,
come out at its pair, walk to the next one of that station, … , walk to the goal. Walks longer than WALK_MAX are not
offered (7 km is no walk: the base and the villages are linked by translocators).

    python claudebot/metro.py [data] plan x,z x,z     — the trip, as the routine would make it
    python claudebot/metro.py [data] scan              — look the translocators over again
"""
import heapq
import json
import os
from pathlib import Path
import re
import sys
import time

import geom
import jsonio

METRO_TTL = 6 * 3600
WALK_MAX = 900          # the longest walk of a trip, metres (a station's translocators lie up to 256 apart)
DIRECT_MAX = 1200       # farther than this the goal is not walked to straight
PORTAL_COST = 30        # standing in one and coming out: as some 30 m of walking
DEPTH_COST = 2          # each block of a translocator under the land: the way down to it is longer than its distance
STUCK_TRIES = 2         # a translocator that did not send the body this many times in a row …
STUCK_WINDOW = 30 * 60  # … within this long is not stood in again for a while: the trip goes round it or is refused, said why
PORTAL_RESULT = re.compile(r"(FAILED the translocator at|could not stand in the translocator at|through the translocator at) "
                           r"(-?\d+) (-?\d+) (-?\d+)")


def _save_of(data):
    cfg = json.loads((Path(data) / "serverconfig.json").read_text(encoding="utf-8-sig"))
    return cfg["WorldConfig"]["SaveFileLocation"]


def scan(data):
    """Look the translocators of the world over (some seconds: the save is read through) and keep them."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / "admin"))
    import translocators
    found = translocators.scan(_save_of(data))
    tls = [{"pos": list(t["pos"]), "to": list(t["target"]), "surface": t.get("surface")} for t in found]
    out = {"t": time.time(), "tls": tls}
    path = Path(data) / "claudebots" / "metro.json"
    jsonio.write(path, out, indent=1)
    return out


def network(data, fresh=False):
    path = Path(data) / "claudebots" / "metro.json"
    net = jsonio.read(path, kind=dict)
    if net is not None and not fresh and time.time() - net.get("t", 0) < METRO_TTL:
        return net
    try:
        return scan(data)
    except Exception:       # noqa: BLE001 — the save busy or moved: the last known network, else none
        return jsonio.read(path, {"t": 0, "tls": []}, kind=dict)


def _flat(a, b):
    return geom.flat(a, b)


def depth(tl):
    s = tl.get("surface")
    return max(0, (s - tl["pos"][1])) if isinstance(s, (int, float)) else 0


def portal_fails(events, pos, window=STUCK_WINDOW, now=None):
    """How many times in a row, lately, the translocator at pos did not send this body: its portal orders' ends in the
    body's events (Portal.cs: «did not send me in 40 s of standing in it», «could not stand in it»); a trip through it
    counts them anew. 25.10 e481 live 09:36–09:39: Клод's plan of the vein and its walks sent him into Центральная's four
    times running, 40 s each, not sent."""
    now = now or time.time()
    try:
        with open(events, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 600000))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return 0
    n = 0
    for line in raw.splitlines():
        if "translocator at" not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if float(e.get("t") or 0) < now - window or e.get("state") not in ("failed", "done", "ok"):
            continue
        for m in PORTAL_RESULT.finditer(str(e.get("msg") or "")):
            at = [int(m.group(k)) for k in (2, 3, 4)]
            if abs(at[0] - pos[0]) <= 1 and abs(at[1] - pos[1]) <= 1 and abs(at[2] - pos[-1]) <= 1:
                n = 0 if m.group(1).startswith("through") else n + 1
    return n


def plan(data, start, goal, net=None, skip=()):
    """The cheapest trip from start to goal ([x,y,z] or [x,z]): a list of legs, {"walk": goal} or {"portal": pos, "to": pos,
    "depth": n}, the last one a walk. ValueError when there is none. skip: translocators ([x,y,z]) not taken."""
    net = net or network(data)
    skip = {tuple(int(v) for v in p) for p in skip}
    tls = [t for t in net.get("tls", []) if t.get("pos") and t.get("to") and tuple(int(v) for v in t["pos"]) not in skip]
    # Nodes: 0 the start, 1 the goal, 2+2i the entry of translocator i, 3+2i where it sends one (its pair's place).
    pts = [list(start), list(goal)]
    for t in tls:
        pts.append(t["pos"])
        pts.append(t["to"])
    edges = {i: [] for i in range(len(pts))}

    def walk(a, b, limit):
        d = _flat(pts[a], pts[b])
        if d <= limit:
            extra = DEPTH_COST * depth(tls[(b - 2) // 2]) if b >= 2 and b % 2 == 0 else 0
            edges[a].append((d + extra, b, "walk"))

    walk(0, 1, DIRECT_MAX)
    for i in range(len(tls)):
        entry, out = 2 + 2 * i, 3 + 2 * i
        edges[entry].append((PORTAL_COST, out, "portal"))
        walk(0, entry, WALK_MAX)
        walk(out, 1, WALK_MAX)
        for j in range(len(tls)):
            if j != i:
                walk(out, 2 + 2 * j, WALK_MAX)
    best = {0: 0.0}
    back = {}
    heap = [(0.0, 0)]
    while heap:
        cost, n = heapq.heappop(heap)
        if n == 1:
            break
        if cost > best.get(n, 1e18):
            continue
        for c, m, kind in edges[n]:
            nc = cost + c
            if nc < best.get(m, 1e18):
                best[m] = nc
                back[m] = (n, kind)
                heapq.heappush(heap, (nc, m))
    if 1 not in back:
        raise ValueError("пути нет: ни пешком (дальше %d м), ни телепортами — ближних к цели нет в сети" % DIRECT_MAX)
    chain = []
    n = 1
    while n != 0:
        p, kind = back[n]
        chain.append((p, n, kind))
        n = p
    chain.reverse()
    # Where one comes out is a translocator too (its pair): how deep under the land that one lies (21.10 e431: out of
    # Ледовая's at y 37, the land at 116, hops over the land found no way up).
    by_pos = {tuple(t["pos"]): t for t in tls}
    legs = []
    for p, n, kind in chain:
        if kind == "portal":
            t = tls[(p - 2) // 2]
            out = by_pos.get(tuple(t["to"]))
            legs.append({"portal": t["pos"], "to": t["to"], "depth": depth(t), "outDepth": depth(out) if out else 0})
        elif n == 1:
            legs.append({"walk": list(goal)})
    return legs


def describe(data, legs):
    """The trip in words: «телепорт Узловая → Центральная, телепорт Центральная → Ледовая, пешком 70 м»."""
    names = {}
    st = jsonio.read(Path(data) / "admin-translocators.json", {}, kind=dict)
    for s in st.get("stations", []):
        for k in s.get("tl", []):
            names[k] = s.get("name")

    def name(pos):
        key = " ".join(str(int(v)) for v in pos)
        if key in names:
            return names[key]
        near = [(abs(int(a) - int(v)) for a, v in zip(k.split(), pos)) for k in names]
        for k in names:
            a = [int(v) for v in k.split()]
            if _flat(a, pos) < 256:
                return names[k]
        return "%d %d" % (pos[0], pos[-1])

    out = []
    for leg in legs:
        if "portal" in leg:
            out.append("телепорт %s → %s" % (name(leg["portal"]), name(leg["to"])))
        else:
            out.append("пешком до %d %d" % (leg["walk"][0], leg["walk"][-1]))
    return ", ".join(out)


def _pt(s):
    return [float(v) for v in s.split(",")]


if __name__ == "__main__":
    args = sys.argv[1:]
    data = args.pop(0) if args and os.path.isdir(args[0]) else str(Path.home() / "VintageStoryServer")
    if args[:1] == ["scan"]:
        net = scan(data)
        print(len(net["tls"]), "translocators")
    elif args[:1] == ["plan"]:
        legs = plan(data, _pt(args[1]), _pt(args[2]))
        print(json.dumps(legs, ensure_ascii=False))
        print(describe(data, legs))
