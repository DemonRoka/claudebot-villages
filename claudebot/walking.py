"""Known-building avoidance for long walks; native goto still handles terrain and doors."""
from functools import lru_cache
from pathlib import Path
import heapq
import json
import jsonio
import math

MAX_LEG = 30


class RouteError(ValueError):
    pass


def approach(ctx, deed, destination, distance=45):
    """Walk first, then replan native rest/sleep without crediting travel as rest.

    Arrival must not run the rest deed's callbacks (slept, bad bed, lit torches,
    hosted the evening). A changed schedule can choose another need on arrival.
    """
    here = ctx.pos()
    if not here or not destination or math.dist([here[0], here[-1]], [destination[0], destination[-1]]) <= distance:
        return deed
    walk = type(deed)(deed.key + "-approach", "вернуться к месту отдыха",
                      ["travel", ",".join(str(int(v)) for v in destination)],
                      night=deed.night, quiet=deed.quiet)
    walk.where = deed.where
    return walk


def contains(point, rectangle, padding=0):
    x, z = point
    a, b, c, d = rectangle
    return a - padding <= x <= c + padding and b - padding <= z <= d + padding


def intersects(start, end, rectangle, padding=1):
    """Closed segment/rectangle intersection, including corner touches."""
    a, b, c, d = rectangle
    low, high = 0.0, 1.0
    for origin, delta, lo, hi in ((start[0], end[0]-start[0], a-padding, c+padding),
                                  (start[1], end[1]-start[1], b-padding, d+padding)):
        if abs(delta) < 1e-9:
            if not lo <= origin <= hi:
                return False
            continue
        enter, leave = sorted(((lo-origin)/delta, (hi-origin)/delta))
        low, high = max(low, enter), min(high, leave)
        if low > high:
            return False
    return True


@lru_cache(maxsize=128)
def outside_route(start, end, rectangles):
    """Shortest visible route via clear corners; open ground keeps its diagonal shortcut. An end that stands right by a
    building's wall (a door's approach with a neighbour close by, e335: Вышата's door three blocks from the store) leaves
    it, or comes to it, without the block of margin round that building (20.10 12:10: every travel from his hut was «не
    найден обход известных построек», the margin of the store held the door's own point)."""
    if any(contains(p, r, 0) for p in (start, end) for r in rectangles):
        return None
    if start == end:
        return (start,)
    tight = {p: {r for r in rectangles if contains(p, r, 1)} for p in (start, end)}
    clear = lambda a, b: not any(intersects(a, b, r, 0 if r in tight.get(a, ()) or r in tight.get(b, ()) else 1)
                                 for r in rectangles)
    if clear(start, end):
        return start, end
    corners = set()
    for a, b, c, d in rectangles:
        for point in ((a-2, b-2), (a-2, d+2), (c+2, b-2), (c+2, d+2)):
            if not any(contains(point, r, 1) for r in rectangles):
                corners.add(point)
    nodes = [start, end] + sorted(corners - {start, end})
    queue, best, previous = [(0.0, 0)], {0: 0.0}, {}
    while queue:
        cost, i = heapq.heappop(queue)
        if cost != best.get(i):
            continue
        if i == 1:
            route = [1]
            while route[-1] != 0:
                route.append(previous[route[-1]])
            return tuple(nodes[n] for n in reversed(route))
        for j, point in enumerate(nodes):
            if j == i:
                continue
            next_cost = cost + math.dist(nodes[i], point)
            if next_cost >= best.get(j, float("inf")) or not clear(nodes[i], point):
                continue
            best[j], previous[j] = next_cost, i
            heapq.heappush(queue, (next_cost, j))
    return None


def edge_side(at, rect):
    """The side of the rectangle (x0, z0, x1, z1) a cell of its edge faces out of; None off the edge or at a corner."""
    if not at or not rect:
        return None
    x, z = int(at[0]), int(at[-1])
    a, b, c, d = rect
    sides = [s for s, on in (("west", x == a and b < z < d), ("east", x == c and b < z < d),
                             ("north", z == b and a < x < c), ("south", z == d and a < x < c)) if on]
    return sides[0] if len(sides) == 1 else None


def plan_rect(plan, building):
    """The plan's own footprint (origin and size), else the building's box."""
    o, size = plan.get("origin"), plan.get("size")
    if o and size and len(o) == 3 and len(size) >= 2:
        return o[0], o[2], o[0] + size[0] - 1, o[2] + size[1] - 1       # width along x, depth along z (as below)
    return building.get("rectangle")


def gate_in_cells(plan, rect):
    """A gate or door the plan's cells put on the edge of its footprint: (cell [x, y, z], side), or (None, None)."""
    for c in plan.get("cells") or []:
        if len(c) >= 4 and isinstance(c[3], str) and ("gate" in c[3] or c[3].startswith("door")):
            side = edge_side(c[:3], rect)
            if side:
                return list(c[:3]), side
    return None, None


def entrance(building, rectangles):
    plan = building.get("plan_data") or {}
    import plandoor
    door = plandoor.plan_door(plan)
    at, side = door.get("at") or plan.get("gate"), door.get("side") or plan.get("front")
    directions = {"west": (-1, 0), "east": (1, 0), "north": (0, -1), "south": (0, 1)}
    # A pen's plan keeps its gate with no side («front»: None, routine.pen_draft_deed until 13.11), or no gate written
    # at all: the side read off where the gate stands on the fence, the gate looked for among the plan's cells (13.11
    # «Проба» e59: «до огорода не могу дойти: у постройки «Огород с плетнём» не записан вход» — its gate 48691 109 60666
    # stood written, its side not).
    rect = plan_rect(plan, building)
    if at and side not in directions:
        side = edge_side(at, rect) or edge_side(at, building.get("rectangle"))
    if not at:
        cell, found = gate_in_cells(plan, rect)
        if cell:
            at, side = cell, found
    if not at and plan.get("origin") and plan.get("size") and side in directions:
        x, y, z = plan["origin"]
        width, depth = plan["size"][:2]
        at = {"west": [x,y,z+depth//2], "east": [x+width-1,y,z+depth//2],
              "north": [x+width//2,y,z], "south": [x+width//2,y,z+depth-1]}[side]
    if not at or side not in directions:
        raise RouteError("у постройки «%s» не записан вход" % building.get("name", "?"))
    dx, dz = directions[side]
    # Straight out of the door a block clear of every building first; then, with a neighbour close by, right by its wall
    # (19.10 e335: Вышата's door 504798 117 514912 faces the store three blocks east — every point 2–6 out lay within a
    # block of it, «нет свободного подхода», while the cell by the door was free); then a step or two aside.
    px, pz = abs(dz), abs(dx)
    tries = [(1, d, 0) for d in range(2, 7)] + [(0, d, 0) for d in range(2, 7)]
    tries += [(pad, d, off) for pad in (1, 0) for d in range(2, 5) for off in (1, -1, 2, -2)]
    for pad, distance, off in tries:
        point = int(at[0] + distance*dx + off*px), int(at[-1] + distance*dz + off*pz)
        if not any(contains(point, r, pad) for r in rectangles):
            return point, approach_y(plan, at, point)
    raise RouteError("у входа в «%s» нет свободного подхода" % building.get("name", "?"))


def approach_y(plan, door_at, point):
    """The feet's height at the approach point of a door: the door's own, unless the plan has a stair up from the door (a
    cellar, architect.py «steps»: [x, y, z] of each step's feet, the door's foot first) — then the step's own at a step's
    column, past the top step the land a block over it. 17.11 «Проба», Медная Гавань: the cellar's door at 49104 110 62842,
    its stair up east to the land at 113; the approach 4 out, 49108 62842, kept the door's 110 — under the land, and the
    mod took the nearest cell to stand to it, a cave under the stair (49108 109 62843): «no way there even with steps»,
    «no path found …, walking straight» on the first leg of every travel out of the cellar (Любомир, Святополк)."""
    y = door_at[1] if len(door_at) >= 3 else None
    steps = [s for s in plan.get("steps") or [] if isinstance(s, (list, tuple)) and len(s) >= 3]
    if not steps:
        return y
    for s in steps:
        if (int(s[0]), int(s[-1])) == (int(point[0]), int(point[-1])):
            return s[1]
    return max(s[1] for s in steps) + 1


def has_entrance(building):
    try:
        entrance(building, ())
        return True
    except RouteError:
        return False


def anchor(point, buildings, rectangles):
    for building in buildings:
        if contains(point, building["rectangle"]):
            return entrance(building, rectangles)
    if not any(contains(point, r, 1) for r in rectangles):
        return point, None
    candidates = set()
    for a,b,c,d in rectangles:
        candidates.update(((a-2,point[1]), (c+2,point[1]), (point[0],b-2), (point[0],d+2)))
    for candidate in sorted(candidates, key=lambda p: math.dist(point,p)):
        if (not any(contains(candidate,r,1) for r in rectangles)
                and not any(intersects(point,candidate,r,0) for r in rectangles)):
            return candidate, None
    raise RouteError("не найден безопасный подход между постройками")


def _off_box(y, box):
    """Feet at y above the top layer of a building's box [x0, y0, z0, x1, y1, z1] (on it) or below its floor — not in it."""
    if not isinstance(box, (list, tuple)) or len(box) < 6:
        return False
    try:
        if int(box[4]) - int(box[1]) < 2:
            return False            # (a fence, a low pen: one stands in it at its blocks' height)
        feet = math.floor(float(y) + 0.01)
        return feet >= int(box[4]) or feet < int(box[1])
    except (TypeError, ValueError):
        return False


def waypoints(start, end, buildings, leg=MAX_LEG):
    """[{x, z, near[, y]}] hops of a walk round the known buildings, each at most `leg` long (MAX_LEG; longer for a far
    walk that must fit in one chain of the mod, macros.s_travel)."""
    start_xz = math.floor(start[0]), math.floor(start[-1])
    end_xz = math.floor(end[0]), math.floor(end[-1])
    # Standing over a building's box (on the earth roof of a cellar, on top of it) or under it is not being inside it: no
    # way out through its door (23.11 «Проба» e271: Василиса on the валундрагм cellar's roof at y 113 — its box 109–113 —
    # every scout's first hop went to the cellar's door, «no path to 48752 115 60714» three times running, each another side).
    if len(start) >= 3:
        buildings = [b for b in buildings if not (
            contains(start_xz, b["rectangle"]) and not contains(end_xz, b["rectangle"]) and _off_box(start[1], b.get("box")))]
    # A surveyed bounding box is not a solid wall and contains no authored door.
    # For endpoints inside such a box, let native goto prove the approach through
    # actual doors/terrain. Keep every other building as a transit obstacle.
    # So too for leaving one with no entrance written (15.10: «Лавки у костра», benches round the fire — Нарам sat there, and
    # every travel to road 607 failed «у постройки «Лавки у костра» не записан вход»); going into one stays a refusal.
    # A pen (a fence round a garden or a fold) with no gate in its plan either: native goto finds its gate in the world
    # (Doors.cs FindDoorWay, the fence gates walked through since 13.11) — no refusal (e59).
    buildings = [b for b in buildings if not (
        (b.get('kind') in ('found', 'pen') and (not b.get('plan_data') or b.get('kind') == 'pen' and not has_entrance(b)) and
         (contains(start_xz, b['rectangle']) or contains(end_xz, b['rectangle'])))
        or (contains(start_xz, b['rectangle']) and not has_entrance(b)))]
    rectangles = tuple(sorted({b["rectangle"] for b in buildings}))
    source, source_y = anchor(start_xz, buildings, rectangles)
    target, target_y = anchor(end_xz, buildings, rectangles)
    final_near = 1.5 if len(end) == 3 else 2.5 if target_y is not None else 4.0
    if source == target and math.dist(start_xz, end_xz) <= leg:
        step = {"x":end_xz[0], "z":end_xz[1], "near":final_near}
        y = end[1] if len(end)==3 else target_y
        if y is not None:
            step["y"] = y
        return [step]
    path = outside_route(source, target, rectangles)
    if path is None:
        raise RouteError("не найден обход известных построек")
    steps = []

    def add(point, y=None, near=None):
        if near is None:
            clearance = min((math.hypot(max(a-point[0],0,point[0]-c), max(b-point[1],0,point[1]-d))
                             for a,b,c,d in rectangles), default=float("inf"))
            # A height guessed in natural terrain may be a boulder/crown two blocks above nearby walkable ground.
            # Keep corners and known doorway heights precise; ordinary hops only need to bring us into the area.
            near = 0.7 if y is not None or clearance < 5 else 3.0
        step = {"x": point[0], "z": point[1], "near": near}
        if y is not None:
            step["y"] = y
        if not steps or (steps[-1]["x"],steps[-1]["z"]) != tuple(point):
            steps.append(step)

    if source != start_xz:
        add(source, source_y)
    for a,b in zip(path,path[1:]):
        count = max(1, math.ceil(math.dist(a,b)/leg))
        for n in range(1,count+1):
            # Keep fractional positions: rounding can put a tangent segment inside an obstacle.
            point = (a[0]+(b[0]-a[0])*n/count, a[1]+(b[1]-a[1])*n/count)
            add(point, target_y if point == target else None)
    final_y = end[1] if len(end)==3 else target_y
    # An x,z destination names a place, often an occupied chest cell. Reaching
    # its doorway/interacting area is enough; explicit x,y,z retains precision.
    add(end_xz, final_y, final_near)
    if steps:
        steps[-1]["near"] = final_near
        if final_y is not None:
            steps[-1]["y"] = final_y
    return steps


def load_buildings(data):
    root = Path(data)/"claudebots"
    try:
        board = json.loads((root/"buildings.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    result = []
    for building in board.get("boxes",[]):
        box = building.get("box") or []
        if len(box)!=6 or building.get("kind") in ("road","path","takedown"):
            continue
        entry = dict(building, rectangle=(box[0],box[2],box[3],box[5]))
        plan_name = building.get("plan")
        if plan_name and Path(plan_name).name == plan_name:
            plan = plan_of(Path(data), plan_name, entry["rectangle"], building.get("owner"))
            if plan is not None:
                entry["plan_data"] = plan
        result.append(entry)
    return result


PLAN_FIT = 12       # a plan whose door, room or footprint lies farther than this from the building's box is another's


def plan_points(plan):
    """[x, z] of a plan's own places: its door, gate, room, footprint, the outside of its steps, its first cells."""
    out = []

    def put(v):
        if isinstance(v, dict):
            v = v.get("at") or v.get("stand")
        if isinstance(v, (list, tuple)) and len(v) >= 3 and all(isinstance(c, (int, float)) for c in v[:3]):
            out.append((v[0], v[2]))
    for key in ("door", "gate", "room", "origin", "outside"):
        put(plan.get(key))
    for c in (plan.get("cells") or [])[:8]:
        put(c)
    return out


def plan_of(data, name, rectangle, owner=None):
    """The plan of that name which belongs to this building: of the plans so named in the bots' folders, the one whose places lie in or by the building's box — the owner's own first when two fit equally;
    None when none does. Names repeat between bots and villages: 15.11 «Проба» e133 — валундрагм's cellar «cellar-1»
    took the plan of Зарево's cellar-1 (bot 10, 900 m west, first in the sorted folders), its door read 47834 61009, and
    every `go store` of Лука's from the east walked 64 hops out past the village to that door and back — «at most 40
    steps in a chain» ×8, while the routine's walk to the store's side went home."""
    root = data/"claudebots"
    paths = sorted(root.glob("*/plans/"+name+".json"))
    best = None
    for path in paths:
        plan = jsonio.read(path)
        if plan is None:
            continue
        pts = plan_points(plan) if isinstance(plan, dict) else []
        if pts:
            a, b, c, d = rectangle
            off = min(math.hypot(max(a-x, 0, x-c), max(b-z, 0, z-d)) for x, z in pts)
        else:
            off = PLAN_FIT          # (a plan with no places of its own: taken only when nothing better fits)
        mine = owner is not None and path.parent.parent.name == str(owner)
        key = (off, not mine)
        if off <= PLAN_FIT and (best is None or key < best[0]):
            best = (key, plan)
    return best[1] if best else None
