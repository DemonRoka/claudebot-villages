"""Road routes around every registered building; computed locally and cached, with no model call."""
import functools
import heapq
import os
import re
import time

import ctl

OBSTACLE_TTL = 6 * 3600
OBSTACLE_LIMIT = 256


BUILT = re.compile(r"^(chiseledblock|cobblestone|stonebrick|planks|plankslab|log-placed|claybricks|mudbrick|door-|"
                   r"slantedroofing|glass|window|wattle|daub|fence|roughhewn|drystonefence)")


def obstacle_ttl(e):
    return OBSTACLE_TTL             # (the landscape may change: forgotten after six hours, built or not)


def known_obstacles(data):
    """A shared, bounded memory of exact columns the game's road guard refused; a built one with a cell round it (13.10
    a trader's house refused a path column after column: chiseledblock, cobblestone — the route went round it one column
    at a time, for days)."""
    import village
    now = time.time()
    out = []
    for e in village.load(data).get("roadObstacles", []):
        if not (isinstance(e, dict) and isinstance(e.get("x"), int) and isinstance(e.get("z"), int)
                and isinstance(e.get("at"), (int, float)) and 0 <= now - e["at"] < obstacle_ttl(e)):
            continue
        pad = 1 if BUILT.match(str(e.get("code") or "")) else 0
        out.append((int(e["x"]) - pad, int(e["z"]) - pad, int(e["x"]) + pad, int(e["z"]) + pad))
    return tuple(out)


def remember_failure(data, message):
    """Remember native structure refusals; return whether this column is new to the route."""
    match = re.fullmatch(r"road (?:would cover built or cultivated ground |would enter a structure below )"
                         r"([\w:-]+) at (-?\d+),(-?\d+); route around it", (message or "").strip())
    if not match:
        return False
    import village
    code, x, z = match.group(1), int(match.group(2)), int(match.group(3))
    now = time.time()
    learned = False

    def add(board):
        nonlocal learned
        rows = [e for e in board.get("roadObstacles", []) if isinstance(e, dict)
                and isinstance(e.get("at"), (int, float)) and 0 <= now - e["at"] < obstacle_ttl(e)]
        learned = not any((e.get("x"), e.get("z")) == (x, z) for e in rows)
        board["roadObstacles"] = ([e for e in rows if (e.get("x"), e.get("z")) != (x, z)]
                                  + [dict(x=x, z=z, code=code, at=now)])[-OBSTACLE_LIMIT:]
    village._change(data, add)
    return learned


REROUTES = 4                # new columns one path may learn before it rests (each one a fresh try)
REROUTE_REST = 12 * 3600


def failed(rt, ctx, key, message):
    # A newly learned column changes the next route. Repeated refusals still use
    # the routine's normal escalating backoff; common-at and the 90s delay stay.
    if remember_failure(ctx.data, message):
        # Not without end (12.10 a path to the forge's floor: ten refusals, one column after another — its end lay on
        # built ground itself): after REROUTES new columns the path rests twelve hours, then tries again.
        learned = rt.st.setdefault("roadLearned", {})
        learned[key] = learned.get(key, 0) + 1
        if learned[key] <= REROUTES:
            rt.st["fails"]["path-" + key] = 0
        else:
            learned[key] = 0
            aside = rt.st.setdefault("aside", {})
            aside["path-" + key] = max(aside.get("path-" + key, 0), time.time() + REROUTE_REST)
    if "ran out of packeddirt" in (message or ""):
        rt.set_flag("path-short-" + key, 1)


def finished(rt, ctx, key, destination, message):
    """Native road DONE may still mean a partial road with a stopped reason."""
    if complete(message):
        import village
        village.set_done(ctx.data, ctx.vid, "path-" + key, round(time.time()),
                         ctx.name(ctx.id), "дорожка от площади к %s" % destination)
        rt.set_flag("path-short-" + key, None)
        rt.st.get("roadLearned", {}).pop(key, None)
        return
    failed(rt, ctx, key, message)
    progress = re.match(r"^placed ([1-9]\d*) of", message or "")
    wait = 30 if progress else 300
    rt.st["aside"]["path-" + key] = max(rt.st["aside"].get("path-" + key, 0), time.time() + wait)



def footprints(data):
    board = ctl.read_json(os.path.join(data, "claudebots", "buildings.json")) or {}
    return tuple(sorted({(int(b["box"][0]), int(b["box"][2]), int(b["box"][3]), int(b["box"][5]))
                         for b in board.get("boxes", []) if len(b.get("box", [])) == 6
                         and b.get("kind") not in ("road", "path", "takedown")}))


def plan_footprint(plan):
    cells = (plan or {}).get("cells") or []
    if not cells:
        return None
    return min(c[0] for c in cells), min(c[2] for c in cells), max(c[0] for c in cells), max(c[2] for c in cells)


def blocked(point, rectangles, padding=0):
    x, z = point
    return any(a - padding <= x <= c + padding and b - padding <= z <= d + padding for a, b, c, d in rectangles)


@functools.lru_cache(maxsize=256)
def route(start, end, rectangles, width=1):
    """Four-neighbour A*: collinear compression cannot cut through a building or a corner.

    Padding covers the asymmetric width offsets used by RoadSkill. An endpoint inside a
    building is rejected; callers must choose the outside of its doorway, not a bed position.
    """
    if start == end:
        return (start,)
    padding = width // 2
    if blocked(start, rectangles, padding) or blocked(end, rectangles, padding):
        return None
    margin = 40
    x0, x1 = min(start[0], end[0]) - margin, max(start[0], end[0]) + margin
    z0, z1 = min(start[1], end[1]) - margin, max(start[1], end[1]) + margin
    if x1 - x0 > 512 or z1 - z0 > 512:
        return None
    relevant = tuple(r for r in rectangles if r[0] <= x1 and r[2] >= x0 and r[1] <= z1 and r[3] >= z0)
    queue = [(abs(end[0] - start[0]) + abs(end[1] - start[1]), 0, start)]
    cost, previous = {start: 0}, {}
    while queue and len(cost) <= 80000:
        _, distance, at = heapq.heappop(queue)
        if distance != cost.get(at):
            continue
        if at == end:
            points = [end]
            while points[-1] != start:
                points.append(previous[points[-1]])
            points.reverse()
            compressed = [points[0]]
            for i in range(1, len(points) - 1):
                a, b, c = points[i - 1:i + 2]
                if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
                    compressed.append(b)
            compressed.append(end)
            return tuple(compressed)
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = at[0] + dx, at[1] + dz
            if not (x0 <= nxt[0] <= x1 and z0 <= nxt[1] <= z1) or blocked(nxt, relevant, padding):
                continue
            new_cost = distance + 1
            if new_cost >= cost.get(nxt, float("inf")):
                continue
            cost[nxt], previous[nxt] = new_cost, at
            heuristic = abs(end[0] - nxt[0]) + abs(end[1] - nxt[1])
            heapq.heappush(queue, (new_cost + heuristic, new_cost, nxt))
    return None


def through(data, points, width=1, plan=None):
    obstacles = list(footprints(data)) + list(known_obstacles(data))
    extra = plan_footprint(plan)
    if extra and extra not in obstacles:
        obstacles.append(extra)
    obstacles = tuple(sorted(obstacles))
    way = []
    for a, b in zip(points, points[1:]):
        part = route(tuple(map(int, a)), tuple(map(int, b)), obstacles, width)
        if part is None:
            return None
        way.extend(part if not way else part[1:])
    return [list(p) for p in way]


def complete(message):
    """Partial/refused construction is never a completed, walkable road. A few cells in someone's claim (the mod's «not
    mine to fill») are no gap of ours: 13.10 the path to the kilns' shed ran past a trader's claim, one cell of it was
    «not mine to fill» on every try, the path never counted as done, and the residents dug the plaza for its soil."""
    import re
    receipt = (message or "").split(";", 1)[0]
    match = re.fullmatch(r"placed (\d+) of (\d+)(?:, (\d+) were there already)?(?:, (\d+) not mine to fill)?", receipt)
    if not match or int(match.group(2)) <= 0:
        return False
    total, foreign = int(match.group(2)), int(match.group(4) or 0)
    return (int(match.group(1)) + int(match.group(3) or 0) + foreign == total and foreign <= max(3, total // 20)
            and not re.search(r"\d+ left|stopped:|road notes:", message or ""))
