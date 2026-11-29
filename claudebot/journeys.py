"""Compile recorded, directed walks into a small navigation network for the body.

Connections are suggestions: the server must physically traverse and verify every
leg. A portal's destination is unknown; portal walks retain their existing handler.
"""
import math
import routes

MAX_NODES = 512
MAX_EDGES = 4096
ENTRY = 40.0


def point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or abs(v) > 30_000_000 for v in value):
        return None
    return tuple(float(v) for v in value)


def compile_network(records, target, here):
    target, here = point(target), point(here)
    if target is None or here is None:
        return None
    nodes, edges, index, used, owners = [], [], {}, set(), {}

    def node(p):
        if p not in index:
            index[p] = len(nodes)
            nodes.append(p)
        return index[p]

    def edge(a, b, name, recorded):
        if a != b and (a, b) not in used:
            used.add((a, b))
            edges.append(dict(a=a, b=b, name=str(name)[:80], recorded=recorded))

    for ri, r in enumerate(records):
        if not isinstance(r, dict) or r.get('portal'):
            continue
        # `back` is an explicit recorded reverse path, never an inferred reversal.
        for raw in (r.get('path'), r.get('back')):
            if not isinstance(raw, list) or not raw:
                continue
            pts = [point(p) for p in raw]
            if any(p is None for p in pts):
                continue
            if len(set(nodes).union(pts)) > MAX_NODES - 1:
                continue
            ids = [node(p) for p in pts]
            for i in ids:
                owners.setdefault(i, set()).add(ri)
            for i in range(len(ids) - 1):
                # An unrecorded jump is not evidence of a walkable link.
                if math.dist(pts[i], pts[i + 1]) <= routes.JUMP:
                    edge(ids[i], ids[i + 1], r.get('name', 'route'), True)
    if not edges:
        return None
    # Nearby endpoints/checkpoints may connect, but not across different floors.
    for a, p in enumerate(nodes):
        for b in range(a + 1, len(nodes)):
            q = nodes[b]
            if not (owners[a] & owners[b]) and abs(p[1] - q[1]) <= .75 and math.dist(p, q) <= 2.5:
                edge(a, b, 'connection', False)
                edge(b, a, 'connection', False)
    goal = node(target)
    for a, p in enumerate(nodes[:-1] if goal == len(nodes)-1 else nodes):
        if math.dist(p, target) <= 8 and abs(p[1] - target[1]) <= 3:
            edge(a, goal, 'arrival', False)
    if len(edges) > MAX_EDGES:
        return None
    # Only offer a network with a complete nominal route. The body verifies it.
    seen = {i for i, p in enumerate(nodes) if i != goal and math.dist(here, p) <= ENTRY}
    frontier = list(seen)
    adj = {}
    for e in edges:
        adj.setdefault(e['a'], []).append(e['b'])
    while frontier:
        for b in adj.get(frontier.pop(), ()):
            if b not in seen:
                seen.add(b)
                frontier.append(b)
    if goal not in seen:
        return None
    return dict(version=1, nodes=nodes, edges=edges, goal=goal)


def order(data, target, here, near=1.2):
    network = compile_network(routes.load(data), target, here)
    return dict(do='goto', network=network, near=near) if network else None
