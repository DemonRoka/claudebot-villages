"""A vein seen whole and its working planned ahead, layer by layer (22.10, e456: «нам нужно реализовать
автоматическое сканирование всей жилы и планирование, как её добывать заранее, послойно. Чтобы НПС не смотрел
самостоятельно, а я имел план в виде последовательности добытых блоков + учёт прохода и досягаемости до некоторых узких
мест»; 19:05: «как только НПС натыкается на жилу и видит первый её блок, должен запускаться скрипт, сканироваться вся жила
и создаваться план её выработки — с учётом досягаемости и разгрузки вещей в сундуки на базе или складе»).

The vein is found as before (a block of ore in sight: `vein`, a gallery's face). From that block on it is read whole, as
13.10 the player asked («полное сканирование жилы… типа XRay, но только уже после того как жила найдена»): the land round
it box by box (`scan`, TILE a box), the ore followed block by block as far as it goes (blocks of the same mineral touching
or one block apart: quartz with its silver and gold, galena with its silver), the land over the place up to the sky.

make_plan() is pure (tests: operations/zhila/test_veinplan.py on a piece of the live world):
  exit  — the way out first: the open way the body walks (a step a block up or down only where the lower cell has 3
          blocks of room — game-facts) — the way it came in by, read on past the vein's boxes as far as it goes
          (unread_way, sky_unsure) — else a stair cut up through the rock to where the sky is, dug before any ore;
  ore   — round after round the blocks a place to stand reaches (eye 1.7 over the feet, 4.3 blocks, an open face seen,
          nothing solid on the line), the top layer first, near before far; none reached — a way cut two high through rock (never through
          gravel or sand, under it, or by water) to the nearest block left; ore on the way is taken with it;
  left  — what no way reaches, and why;
  narrow — the places a body only just passes (a way a block wide, a step with no room over it) named on the way;
  trips — where the bag fills (forecast by what a block drops) and the stores are walked to.
veinjob.py carries the plan out with the body; the plan is claudebots/veins/<id>.json, the panel's «Мир → Карта → Руды».
"""
import functools
import heapq
import jsonio
import math
import os
import re
import time

TILE = (16, 12, 16)             # a scan's box: 3072 blocks (the mod reads 4096 at most)
MARGIN = 3                      # land read round every block of ore (ways, places to stand)
REACH = 4.3                     # eye to a block's middle (the mod's 4.5, a little kept)
EYE = 1.7                       # the game's player.json eyeHeight (the mod's EyeAt)
GAP = 1                         # blocks of rock between two blocks of one vein
AIR_BRIDGE = 10                 # open cells (a working, a cave) between two parts of one vein
MAX_ORE = 3000
MAX_WAY = 24                    # blocks a way to one block of ore may cost
WAY_NODES = 150000              # places a search for a way looks at (a worked-out vein is a big open room)
ROUNDS = 6000                   # rounds of a plan at most (a round: what the places reached take, or a way cut)
SECTION = 8                     # a section (участок) of the vein: 8×8 columns, worked out whole before the next one
MAX_EXIT = 160                  # blocks the way out may cost
SKY_ROOM = 4                    # open blocks over the highest solid one of a column: the sky (as far as was read)
SKY_SURE = 10                   # open blocks read over the feet at the end of a walk out: no cave's high roof
GRADES = ("poor", "medium", "rich", "bountiful")
OPEN = re.compile(r"^(air$|tallgrass|fern|flower|tallfern|snowlayer|loose|leaves|torch|ladder|rope|me$|player)")
LOOSE = re.compile(r"^(gravel-|sand-|muddygravel|snowblock)")
DIG = re.compile(r"^(rock-|crackedrock-|ore-|crystalizedore-|soil-|forestfloor|rawclay|peat|clay-|packeddirt|cobblestone-)")
WET = re.compile(r"^(water|lava|saltwater|boilingwater)")
SIDES = ((1, 0), (-1, 0), (0, 1), (0, -1))
FACES = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))


# ---- the blocks ----

def mineral(code):
    """The mineral of a block of ore («ore-bountiful-quartz_nativesilver-shale» → quartz_nativesilver), or None."""
    parts = str(code or "").split("-")
    if len(parts) < 3 or parts[0] not in ("ore", "crystalizedore"):
        return None
    return parts[2] if parts[1] in GRADES and len(parts) > 3 else parts[1]


def family(code):
    """One vein's kinds together: the silver and gold of quartz are the quartz's, the silver of galena the galena's."""
    m = mineral(code)
    return m.split("_")[0] if m else None


@functools.lru_cache(maxsize=None)
def is_open(code):
    return code is not None and bool(OPEN.match(code))


@functools.lru_cache(maxsize=None)
def wet(code):
    return code is not None and bool(WET.match(code))


@functools.lru_cache(maxsize=None)
def solid(code):
    return code is not None and not is_open(code) and not wet(code)


@functools.lru_cache(maxsize=None)
def diggable(code):
    return code is not None and bool(DIG.match(code)) and not LOOSE.match(code)


@functools.lru_cache(maxsize=None)
def loose(code):
    return code is not None and bool(LOOSE.match(code))


def parse_scan(msg):
    """{(x, y, z): code} of a scan's answer, air and water included (cellar.parse_scan leaves air out, water unknown)."""
    m = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", msg or "")
    if not m or "legend:" not in msg:
        return None
    legend = {".": "air", "@": "air", "P": "air", "~": "water"}
    for part in re.split(r"[,;]\s*", msg.split("legend:", 1)[1].strip()):
        bits = part.strip().split(" ", 1)
        if len(bits) == 2 and len(bits[0]) == 1 and bits[0] not in legend:
            legend[bits[0]] = bits[1].strip()
    x0, z0 = int(m.group(1)), int(m.group(3))
    out, y, zi = {}, None, 0
    for line in msg.splitlines():
        t = line.strip()
        ly = re.match(r"^y=(-?\d+)$", t)
        if ly:
            y, zi = int(ly.group(1)), 0
            continue
        if y is None or not t or t.startswith("legend") or not line.startswith("  "):
            continue
        for xi, ch in enumerate(t):
            out[(x0 + xi, y, z0 + zi)] = legend.get(ch, "?")
        zi += 1
    return out


# ---- the boxes read ----

def tile_of(c):
    return (c[0] // TILE[0], c[1] // TILE[1], c[2] // TILE[2])


def tile_box(t):
    x, y, z = t[0] * TILE[0], t[1] * TILE[1], t[2] * TILE[2]
    return [x, y, z, x + TILE[0] - 1, y + TILE[1] - 1, z + TILE[2] - 1]


def vein_cells(grid, seed, fam=None, limit=MAX_ORE):
    """The blocks of the vein the seed block is of (its family, GAP blocks apart at most), and the tiles still to read
    round them (a block of it whose MARGIN round is not all read)."""
    seed = tuple(seed)
    fam = fam or family(grid.get(seed))
    if not fam:
        return set(), set()
    r = GAP + 1
    offs = [(dx, dy, dz) for dx in range(-r, r + 1) for dy in range(-r, r + 1) for dz in range(-r, r + 1) if (dx, dy, dz) != (0, 0, 0)]
    # Through the open too, AIR_BRIDGE cells from the ore at most: a vein half worked out is still one vein — its parts
    # across the working (23.10 e471 live 23:31: the rest of Клод's hematite, 490 blocks, came apart into pieces, a piece
    # of 3 was «the vein», done, and the body went home 6 km with the bag).
    found, todo, air = {seed}, [(seed, 0)], {}
    while todo and len(found) < limit:
        c, d = todo.pop()
        for dx, dy, dz in offs:
            n = (c[0] + dx, c[1] + dy, c[2] + dz)
            if n not in found and family(grid.get(n)) == fam:
                found.add(n)
                todo.append((n, 0))
        if d < AIR_BRIDGE:
            for fx, fy, fz in FACES:
                n = (c[0] + fx, c[1] + fy, c[2] + fz)
                if is_open(grid.get(n)) and air.get(n, AIR_BRIDGE + 1) > d + 1:
                    air[n] = d + 1
                    todo.append((n, d + 1))
    need = set()
    for c in found:
        for dx in (-MARGIN, 0, MARGIN):
            for dy in (-MARGIN, 0, MARGIN):
                for dz in (-MARGIN, 0, MARGIN):
                    n = (c[0] + dx, c[1] + dy, c[2] + dz)
                    if n not in grid:
                        need.add(tile_of(n))
    return found, need


def column_sky(grid, x, z, y_from):
    """The lowest y of the sky over a column (open up to the top read, SKY_ROOM blocks of it at least), or None. y_from:
    a height of the column that was read (a tile is read whole, so the column is read from there up without a gap)."""
    if (x, y_from, z) not in grid:
        return None
    top = y_from
    while (x, top + 1, z) in grid:
        top += 1
    y = top
    while (x, y, z) in grid and not solid(grid[(x, y, z)]):
        y -= 1
    if (x, y, z) not in grid or top - y < SKY_ROOM:
        return None
    return y + 1


def sky_found(grid, entry):
    """Whether the land over the place the work begins is read up to the sky (it or a column beside it)."""
    x, _y, z = entry
    return any(column_sky(grid, x + dx, z + dz, entry[1]) is not None for dx in (-1, 0, 1) for dz in (-1, 0, 1))


def unread_way(grid, start):
    """Where the walk from start goes on past the land read: the tiles to read for the way out, the likeliest first —
    beside the highest places of the walk (the sky is up), then the nearest by walk. A tile beside a place of the walk
    (a step aside, up or down, the room over it), or over it where its column is open up to the edge of what was read.
    23.10 e471: the hematite at 505552 82 507909 — the player's way down to it left the vein's boxes at 505564 103 507919,
    so the plan saw no way out and cut a stair of 28 blocks up beside it; one box more and the walk was 44 steps."""
    land = Land(grid)
    reach = land.reach(start)
    want = {}
    for c, (d, _p) in reach.items():
        x, y, z = c
        cells = [(x + dx, y + dy, z + dz) for dx, dz in SIDES for dy in (-1, 0, 1, 2)]
        k = (x, y + 2, z)
        while k in grid and not solid(grid[k]):
            k = (x, k[1] + 1, z)
        cells.append(k)
        for n in cells:
            if n in grid:
                continue
            t = tile_of(n)
            if t not in want or (-y, d) < want[t]:
                want[t] = (-y, d)
    return sorted(want, key=want.get)


def sky_unsure(grid, c):
    """The tile still to read over the end c of a walk out, or None: a column read open SKY_SURE blocks over the feet is
    the sky; one open to the top of what was read but less is perhaps the high roof of a cave (sky as column_sky sees
    it: SKY_ROOM blocks)."""
    k, n = (c[0], c[1], c[2]), 0
    while k in grid and not solid(grid[k]):
        k, n = (k[0], k[1] + 1, k[2]), n + 1
    if k in grid or n >= SKY_SURE:
        return None
    return tile_of(k)


# ---- the land as the body goes through it ----

class Land:
    """The read blocks, and those the plan has dug so far (open from then on)."""

    def __init__(self, grid):
        self.grid = grid
        self.dug = set()
        self.sky = {}
        self.bounds = None              # [x1, y1, z1, x2, y2, z2]: the walks and ways looked for inside it only
        self.avoid = set()              # cells the body failed to take twice: no step of the plan on them (for now)
        self.bad = {}                   # {cell: places it was hit from in vain}: not planned from those again

    def inside(self, c):
        b = self.bounds
        return b is None or (b[0] <= c[0] <= b[3] and b[1] <= c[1] <= b[4] and b[2] <= c[2] <= b[5])

    def code(self, c):
        return "air" if c in self.dug else self.grid.get(c)

    def open(self, c):
        return c in self.dug or is_open(self.grid.get(c))

    def floor(self, c):
        """Firm under feet at c: a solid block read below (loose sand or gravel only over something solid)."""
        b = (c[0], c[1] - 1, c[2])
        code = self.code(b)
        if not solid(code):
            return False
        if loose(code):
            return solid(self.code((c[0], c[1] - 2, c[2])))
        return True

    def stand(self, c):
        return self.inside(c) and self.open(c) and self.open((c[0], c[1] + 1, c[2])) and self.floor(c)

    def moves(self, s):
        """Places a walk takes from s: a block aside, or a block up or down where the lower cell has 3 of room."""
        x, y, z = s
        for dx, dz in SIDES:
            t = (x + dx, y, z + dz)
            if self.stand(t):
                yield t
            up = (x + dx, y + 1, z + dz)
            if self.stand(up) and self.open((x, y + 2, z)):
                yield up
            dn = (x + dx, y - 1, z + dz)
            if self.stand(dn) and self.open((x + dx, y + 1, z + dz)):
                yield dn

    def reach(self, start):
        """The places the body walks to from start: {cell: (steps, previous)}. The moves of moves(), each cell's
        stand/open looked at once in a walk (a plan of 2539 blocks looked hundreds of times over the same cells)."""
        stands, opens = {}, {}

        def is_open(c):
            v = opens.get(c)
            if v is None:
                v = opens[c] = self.open(c)
            return v

        def can(c):
            v = stands.get(c)
            if v is None:
                v = stands[c] = self.inside(c) and is_open(c) and is_open((c[0], c[1] + 1, c[2])) and self.floor(c)
            return v
        seen = {start: (0, None)}
        todo = [start]
        for c in todo:
            d = seen[c][0]
            x, y, z = c
            for dx, dz in SIDES:
                for t, ok in (((x + dx, y, z + dz), True), ((x + dx, y + 1, z + dz), None), ((x + dx, y - 1, z + dz), False)):
                    if t in seen or not can(t):
                        continue
                    if ok is None and not is_open((x, y + 2, z)):
                        continue                # a block up: room over the head where he stands
                    if ok is False and not is_open((t[0], t[1] + 2, t[2])):
                        continue                # (a block down: as moves())
                    seen[t] = (d + 1, c)
                    todo.append(t)
        return seen

    def sees(self, o, eye):
        """An open face of o seen from the eye, nothing solid on the line to it — as the mod's InSight/ClearLine looks
        (Mining.cs: from 0.2 along the line in steps of 0.1 to the face's middle). 23.10 e471 sandbox: «an open face on
        the side of the eye» put Клод at 511790 82 511793 for a block a floor lower behind the rock at 511788 82 511793 —
        «can't see it from where I stand», 7 of 16 a chunk."""
        for fx, fy, fz in FACES:
            if not self.open((o[0] + fx, o[1] + fy, o[2] + fz)):
                continue
            to = (o[0] + .5 + fx * .51, o[1] + .5 + fy * .51, o[2] + .5 + fz * .51)
            n = math.dist(eye, to)
            t, clear = 0.2, True
            while t < n:
                k = t / n
                q = (math.floor(eye[0] + (to[0] - eye[0]) * k), math.floor(eye[1] + (to[1] - eye[1]) * k),
                     math.floor(eye[2] + (to[2] - eye[2]) * k))
                if q == o:
                    break
                if not self.open(q):
                    clear = False
                    break
                t += 0.1
            if clear:
                return True
        return False

    def sky_of(self, x, z, y_from):
        k = (x, z)
        if k not in self.sky:
            self.sky[k] = column_sky(self.grid, x, z, y_from)
        return self.sky[k]

    def surface(self, c):
        """Under the sky: nothing solid over c up to what was read, the sky there read."""
        s = self.sky_of(c[0], c[2], c[1])
        if s is None or c[1] < s:
            return False
        return all(self.open((c[0], y, c[2])) for y in range(c[1], s + SKY_ROOM - 1))


def eye_of(s):
    return (s[0] + .5, s[1] + EYE, s[2] + .5)


def start_of(land, entry):
    """The place the body stands at entry (its feet a block off in what was read: the nearest place to stand round it)."""
    start = tuple(int(v) for v in entry)
    if land.stand(start):
        return start
    near = [c for c in ((start[0] + dx, start[1] + dy, start[2] + dz) for dy in (0, 1, -1, 2, -2)
                        for dx in (-1, 0, 1) for dz in (-1, 0, 1)) if land.stand(c)]
    return near[0] if near else start


def walk_out(land, start):
    """The way out on foot, no block cut: the cells from start to the nearest place under the sky by walk, or None when
    what was read has none (23.10 e471: the way the body came in by is its way out — a stair only where there is none)."""
    reach = land.reach(start)
    best = None
    for c, (d, _p) in reach.items():
        if (best is None or d < reach[best][0]) and land.surface(c):
            best = c
    if best is None:
        return None
    path = []
    while best is not None:
        path.append(best)
        best = reach[best][1]
    return list(reversed(path))


# Places round a block from which it may be hit: the feet's offsets from it, nearest first. Never from more than a block
# over it: a block taken deeper under the feet leaves a pit the body does not step into (3 of room for a step), and what
# fell into it is not picked up (22.10 sandbox: the sweep for two chunks in such a pit went on for minutes).
HIT_FROM = sorted(((dx, dy, dz) for dx in range(-4, 5) for dy in range(-5, 2) for dz in range(-4, 5)
                   if math.dist((dx + .5, dy + EYE, dz + .5), (.5, .5, .5)) <= REACH),
                  key=lambda d: math.dist((d[0] + .5, d[1] + EYE, d[2] + .5), (.5, .5, .5)))


def safe_stand(land, s):
    """No loose block over the head of one standing at s (it comes down on him when anything near is taken)."""
    return not loose(land.code((s[0], s[1] + 2, s[2])))


def enterable(land, c):
    """Whether a walk steps into the cell c from a place beside (on its level, a block up or down)."""
    for dx, dz in SIDES:
        for dy in (0, 1, -1):
            n = (c[0] + dx, c[1] + dy, c[2] + dz)
            if land.stand(n) and c in set(land.moves(n)):
                return True
    return False


def hit_from(land, o, reach, near=None):
    """The place of `reach` the block o is hit from (not one it is the floor of), or None: the nearest by walk to where
    the body is (`near`: the walks from there), else to the start. 23.10 e471 live 23:57: the nearest to the start put
    Клод on the far side of the block, 47 steps round for one 9 m off — a short chunk and a long walk, again and again."""
    if not any(land.open((o[0] + fx, o[1] + fy, o[2] + fz)) for fx, fy, fz in FACES):
        return None                     # no open face at all: nothing sees it yet
    places = []
    for dx, dy, dz in HIT_FROM:
        s = (o[0] + dx, o[1] + dy, o[2] + dz)
        if s in reach and (s[0], s[1] - 1, s[2]) != o and safe_stand(land, s) and s not in land.bad.get(o, ()):
            places.append(s)
    order = near or reach
    places.sort(key=lambda s: order[s][0] if s in order else 1e6 + reach[s][0])     # (stable: then nearest the block)
    for s in places:
        if land.sees(o, eye_of(s)):
            return s
    return None


def way(land, sources, goal, limit):
    """The cheapest way from any of sources (walked to already) to a cell goal() takes, blocks dug as the cost:
    [(cells to dig top first, the place they are dug from, the place stepped to)] or None. A cell dug never under gravel
    or sand, never by water; a block up or down only with 3 of room in the lower cell."""
    dist = {s: 0.0 for s in sources}
    prev, safe = {}, {}
    heap = [(0.0, s) for s in sources]
    heapq.heapify(heap)
    n = 0
    while heap and n < WAY_NODES:
        d, s = heapq.heappop(heap)
        if d > dist.get(s, 1e9):
            continue
        n += 1
        if s not in sources and goal(s):
            out = []
            while s in prev:
                p, cells = prev[s]
                out.append((cells, p, s))
                s = p
            return list(reversed(out))
        x, y, z = s
        for dx, dz in SIDES:
            for dy in (0, 1, -1):
                t = (x + dx, y + dy, z + dz)
                if not land.inside(t):
                    continue
                if dy == 1:
                    need = [(x, y + 2, z), (t[0], t[1] + 1, t[2]), t]
                elif dy == -1:
                    need = [(t[0], t[1] + 2, t[2]), (t[0], t[1] + 1, t[2]), t]
                else:
                    need = [(t[0], t[1] + 1, t[2]), t]
                cost, cut = 0.01, []
                for c in need:
                    if land.open(c):
                        continue
                    code = land.grid.get(c)
                    if c in land.avoid or not (diggable(code) or loose(code)):  # (loose: nothing loose over it — safe_cut)
                        cost = None
                        break
                    cost += 0.3 if family(code) else 1.0
                    cut.append(c)
                if cost is None:
                    continue
                nd = d + cost
                if nd > limit or nd >= dist.get(t, 1e9) or not land.floor(t):
                    continue
                if cut:
                    k = tuple(cut)
                    if k not in safe:
                        safe[k] = safe_cut(land, cut)      # (the land does not change during one search)
                    if not safe[k]:
                        continue
                dist[t] = nd
                prev[t] = (s, cut)
                heapq.heappush(heap, (nd, t))
    return None


def safe_cut(land, cut):
    """No block over the cut falls or slides into it (gravel, sand), no water beside any of it."""
    cs = set(cut)
    for c in cut:
        if blockers(land, c, cs):
            return False
        for fx, fy, fz in FACES:
            if wet(land.code((c[0] + fx, c[1] + fy, c[2] + fz))):
                return False
    return True


def blockers(land, c, taken=()):
    """The loose blocks (gravel, sand) the taking of c would bring down: the one right over it, and — with the cell over
    it open — those beside that cell, which slide sideways into it and down (game-facts: «sideways slide»). taken: cells
    taken with c (their own loose ones are theirs)."""
    up = (c[0], c[1] + 1, c[2])
    if up in taken:
        return []
    if loose(land.code(up)):
        return [up]
    if not land.open(up):
        return []
    return [n for n in ((up[0] + dx, up[1], up[2] + dz) for dx, dz in SIDES) if n not in taken and loose(land.code(n))]


def run_top(land, c):
    """The top of the column of loose blocks c is in: where taking it off begins."""
    while loose(land.code((c[0], c[1] + 1, c[2]))):
        c = (c[0], c[1] + 1, c[2])
    return c


def overburden(land, wanted, keep=()):
    """The overburden (вскрыша) to take off first, as it can be now: the tops of the loose columns over the wanted cells
    that nothing loose holds down any more, and the wanted cells free already. (tops, free)."""
    tops, free, seen = set(), [], set()
    todo = []
    for w in wanted:
        b = blockers(land, w)
        if b:
            todo += b
        else:
            free.append(w)
    for _ in range(4096):
        if not todo:
            break
        t = run_top(land, todo.pop())
        if t in seen or t in keep:
            continue
        seen.add(t)
        b = blockers(land, t)
        if b:
            todo += b                   # beside its top more loose: that column first (a terrace, not a shaft)
        else:
            tops.add(t)
    return tops, free


# ---- the plan ----

def section_of(c):
    return (c[0] // SECTION, c[2] // SECTION)


def make_plan(grid, ore, entry, bag=None, begin=None, avoid=(), bad_stands=None):
    """The working of the vein `ore` (cells) from `entry` (the feet where the work begins): see the module's words.
    bag: {"free": slots free now, "slots": the bag's places, "kept": places what stays in it takes} for the trips.
    begin: where the body works now (a plan made again in the middle of the work): its section goes on first.
    avoid: cells the body failed to take twice — no step on them, ore among them left for the end (e471 live 22:32–22:36:
    the same 3 blocks planned again and again, «can't see it», an order of nothing every 30 s till the agent stopped it).
    bad_stands: {cell: [places]} the body hit the cell from in vain (the mod: «can't see it from where I stand») — another
    place is looked for, else a way cut to it (18.11 e220 «Проба» Гостомысл: 3 blocks of copper planned from the same
    places in every plan of the vein, «dug nothing» from there, the vein «выбрана» with them left three times over).

    Section by section, as a player works (22.10 23:3x the player: «работает не последовательно: персонаж может пытаться
    прокопаться сверху, потом побежать в другой угол, потом начать собирать»): the vein's columns in sections of
    SECTION×SECTION, the nearest one first, worked out whole — its overburden from the top, then its ore layer by layer,
    each block the nearest to the last — and then the nearest section left. A whole layer of the vein at a time made the
    body cross the vein back and forth (Клод's quartz of 2539 blocks: 162 orders of 16 of 177 spread over more than 10
    blocks, up to 54, and the mod's pick-up after each walked them all again)."""
    land = Land(grid)
    land.avoid = {tuple(c) for c in avoid}
    land.bad = {tuple(c): {tuple(p) for p in ps} for c, ps in (bad_stands or {}).items()}
    start = start_of(land, entry)
    steps = []

    def add(c, kind, stand):
        if c in land.dug:
            return                      # (two moves of one way may cut the same cell)
        code = land.code(c)
        step = {"c": list(c), "code": code, "kind": "ore" if c in ore and kind != "exit" else kind,
                "stand": list(stand), "layer": c[1]}
        if kind == "way" and c in ore:
            step["pass"] = True         # ore cut on a way to the section's other blocks (of whatever section): taken, no goal
        steps.append(step)
        land.dug.add(c)

    # The way out first: walked where a walk goes to the sky — the way the body came in by (e471: the player led Клод down
    # his staircase, and the plan cut 28 blocks of its own up beside it, «вместо того чтобы просто копать руду») — else
    # cut up to the sky (the stair dug before any ore).
    walk = None if land.surface(start) else walk_out(land, start)
    exit_way = [] if land.surface(start) or walk else way(land, {start}, land.surface, MAX_EXIT)
    out = {"kind": "none", "path": []}
    if walk:
        out = {"kind": "walk", "path": [list(c) for c in walk], "cut": 0}
    elif exit_way is not None:
        cut = sum(len(c) for c, _p, _t in exit_way)
        out = {"kind": "stair" if cut else "walk", "path": [list(start)] + [list(t) for _c, _p, t in exit_way],
               "cut": cut}
        for cells, p, _t in exit_way:
            for c in cells:
                add(c, "exit", p)
    # The floors of the way out hold it: never taken (the body comes back along it with every bag).
    keep = {(c[0], c[1] - 1, c[2]) for c in map(tuple, out["path"])}
    if ore:
        # The bounds take in the loose over the vein too: its overburden is taken off from its top (and from the land).
        pts = list(ore) + [start]
        for o in ore:
            k = (o[0], o[1] + 1, o[2])
            while loose(land.code(k)):
                pts.append(k)
                k = (k[0], k[1] + 1, k[2])
        xs, ys, zs = [c[0] for c in pts], [c[1] for c in pts], [c[2] for c in pts]
        land.bounds = [min(xs) - 6, min(ys) - 6, min(zs) - 6, max(xs) + 6, max(ys) + 6, max(zs) + 6]
    under_exit = (set(ore) - land.dug) & keep
    put_off = (set(ore) - land.dug - keep) & land.avoid
    left = set(ore) - land.dug - keep - put_off
    keep = keep | land.avoid            # (the overburden over a cell put off is not taken for it now either)
    rounds = 0
    last = tuple(int(v) for v in begin) if begin else start      # where the body is: the next block the nearest to it
    cur, blocked, mark = None, set(), -1
    while left and rounds < ROUNDS:
        rounds += 1
        if cur is None or not any(section_of(c) == cur for c in left):
            sections = {}
            for c in left:
                k = section_of(c)
                if k not in blocked:
                    sections[k] = min(sections.get(k, 1e9), math.dist(last, c))
            if not sections:
                if not blocked or len(land.dug) == mark:
                    break
                mark = len(land.dug)    # the sections given up looked at once more: the others opened the land since
                blocked = set()
                cur = None
                continue
            cur = min(sections, key=sections.get)
        part = {c for c in left if section_of(c) == cur}
        reach = land.reach(start)
        near = land.reach(last) if last in reach and last != start else None   # (the walks from where the body is)
        # Gravel and sand over the vein (and sliding in from beside) are the overburden: taken off from the top down
        # first, a terrace and not a shaft, then the ore under it (22.10 22:00: «игрок понимает, что можно
        # сначала снять верхний слой, а потом копать ниже… если есть небезопасный сыпучий блок — идём к самому верхнему
        # слою таких блоков и снимаем их постепенно»; 246 blocks of Клод's quartz were left «под гравием»).
        tops, free = overburden(land, part, keep)
        hits = []
        for o in list(tops) + free:
            s = hit_from(land, o, reach, near)
            if s is not None:
                hits.append((o, s))
        if hits:
            # The overburden first, the top layer first; on a layer each block the nearest to the one before it.
            layers = {}
            for h in hits:
                layers.setdefault((h[0] not in tops, -h[0][1]), []).append(h)
            hits, at = [], last
            for k in sorted(layers):
                group = layers[k]
                while group:
                    h = min(group, key=lambda h: (math.dist(at, h[1]), math.dist(at, h[0]), reach[h[1]][0]))
                    group.remove(h)
                    hits.append(h)
                    at = h[1]
            took = 0
            held = set(keep)            # the floors of this round's ways to its places: not taken from under them
            for o, s in hits:
                if o in held or blockers(land, o):
                    continue                    # (a block of this round opened over it: the next round looks again)
                trail, c = [], s
                while c is not None:
                    trail.append(c)
                    c = reach[c][1]
                floors = {(c[0], c[1] - 1, c[2]) for c in trail}
                if floors & land.dug or not land.stand(s) or not safe_stand(land, s):
                    continue                    # its way or floor went with a block of this round: the next round
                held |= floors
                add(o, "strip" if o in tops else "ore", s)
                last = s
                took += 1
                if land.stand(o) and not enterable(land, o):
                    # A pit the body does not step into (no room over it): the block over its head taken too, so what
                    # falls into it is walked to and picked up.
                    top = (o[0], o[1] + 2, o[2])
                    if not land.open(top) and diggable(land.code(top)) and safe_cut(land, [top]):
                        add(top, "way", s)
            left -= land.dug
            if took:
                continue

        goals = set(free) | tops        # (ore under the overburden is no goal yet: the top of its overburden is)

        def near_ore(t):
            for c in (t, (t[0], t[1] + 1, t[2])):
                for fx, fy, fz in FACES:
                    if (c[0] + fx, c[1] + fy, c[2] + fz) in goals:
                        return True
            return False
        if not goals:
            blocked.add(cur)            # nothing of this section to get at as the land is: the next one, this one later
            cur = None
            continue
        # From the places near the ore left only (the walks of the whole cave are no start of a short way).
        buckets = {(c[0] // 8, c[1] // 8, c[2] // 8) for c in goals}
        near = {c for c in reach if any((c[0] // 8 + i, c[1] // 8 + j, c[2] // 8 + k) in buckets
                                         for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1))}
        # A way is cut from a wall: of the places, those beside something not open (the middle of a worked-out room is
        # no start, and searching it whole made a plan of 2539 blocks take minutes).
        walls = {c for c in near if any(not land.open((c[0] + dx, c[1] + dy, c[2] + dz))
                                        for dx, dz in SIDES for dy in (0, 1, 2))}
        cut_way = way(land, walls or near or set(reach), near_ore, MAX_WAY)
        if not cut_way:
            blocked.add(cur)
            cur = None
            continue
        for cells, p, _t in cut_way:
            for c in cells:
                add(c, "way", p)
            last = p
        left -= land.dug
    plan = {"steps": steps, "exit": out, "start": list(start), "ore": len(ore),
            "left": [{"c": list(c), "code": land.code(c), "why": why_left(land, c)} for c in sorted(left)]
            + [{"c": list(c), "code": land.code(c), "why": "пол пути наружу (берётся последним, если выход есть другой)"}
               for c in sorted(under_exit)]
            + [{"c": list(c), "code": land.code(c), "why": "дважды не далось телу — ещё раз в конце"} for c in sorted(put_off)]}
    number(plan, land, start)
    trips(plan, bag)
    return plan


def why_left(land, c):
    """Why no way reaches a block of ore: the words for the plan."""
    for fx, fy, fz in FACES:
        if wet(land.code((c[0] + fx, c[1] + fy, c[2] + fz))):
            return "у воды"
    if blockers(land, c):
        return "под гравием или песком, а к верху сыпучего не подойти"
    if any((c[0] + fx, c[1] + fy, c[2] + fz) not in land.grid for fx, fy, fz in FACES):
        return "край прочитанного"
    return "прохода нет: кругом то, что не копается, или пустота без пола"


def number(plan, land, start):
    """Each step's number and how the body gets to its place: steps walked from the start, the narrow places passed."""
    narrow = set()
    land2 = Land(land.grid)
    for i, st in enumerate(plan["steps"]):
        st["n"] = i + 1
    # The walks as the plan opens the land: a fresh look every 16 steps (every 64 in a big plan: enough for words).
    every = 16 if len(plan["steps"]) <= 800 else 64
    reach = None
    for i, st in enumerate(plan["steps"]):
        if i % every == 0:
            reach = land2.reach(start)
        s = tuple(st["stand"])
        if s in reach:
            st["walk"] = reach[s][0]
            path, c = [], s
            while c is not None:
                path.append(c)
                c = reach[c][1]
            tight = [p for p in path if is_narrow(land2, p)]
            if tight:
                st["narrow"] = list(tight[0])
                narrow.update(tight)
        land2.dug.add(tuple(st["c"]))
    plan["narrow"] = [list(c) for c in sorted(narrow)][:40]


def is_narrow(land, c):
    """A place a body only just passes: a way a block wide (walls both sides), or no room over the head."""
    x, y, z = c
    walls_x = not land.open((x + 1, y, z)) and not land.open((x - 1, y, z))
    walls_z = not land.open((x, y, z + 1)) and not land.open((x, y, z - 1))
    return (walls_x or walls_z) and not land.open((x, y + 2, z))


# What a block of the vein leaves in the bag (Клод 22.10 18:44–18:53: 92 quartz and 21 rock — ore-quartz 94, clearquartz
# 30, stone 85): the ore, its crystal (quartz), stones.
def drops(code):
    m = mineral(code)
    if m is None:
        if loose(code):
            return {str(code).split("-")[0]: 1.0}      # (the overburden goes into the bag and to the stores too)
        return {"stone": 0.7} if diggable(code) else {}
    out = {"ore-" + m: 1.0, "stone": 0.7}
    if m.startswith("quartz"):
        out["clearquartz"] = 0.3
    return out


def trips(plan, bag):
    """Where the bag fills: the step before which the stores are walked to (plan["trips"], each step's «trip»)."""
    bag = bag or {}
    slots = int(bag.get("slots") or 16)
    kept = int(bag.get("kept") or 6)
    free = int(bag.get("free") if bag.get("free") is not None else slots - kept)
    carried, marks = {}, []
    for i, st in enumerate(plan["steps"]):
        for k, v in drops(st["code"]).items():
            carried[k] = carried.get(k, 0) + v
        need = sum(math.ceil(v / 64) for v in carried.values() if v > 0)
        if need > free - 2:
            marks.append(i + 1)
            st["trip"] = len(marks)
            carried = {k: v for k, v in drops(st["code"]).items()}
            free = slots - kept
    plan["trips"] = marks
    plan["drops"] = {k: round(v) for k, v in total_drops(plan).items()}


def total_drops(plan):
    out = {}
    for st in plan["steps"]:
        for k, v in drops(st["code"]).items():
            out[k] = out.get(k, 0) + v
    return out


# ---- words ----

def summary(plan):
    """The plan in one line (chat, the agent's turn)."""
    ore = sum(1 for s in plan["steps"] if s["kind"] == "ore")
    way_ = sum(1 for s in plan["steps"] if s["kind"] == "way")
    strip = sum(1 for s in plan["steps"] if s["kind"] == "strip")
    ex = plan["exit"]
    out = ("выход — %s" % ("ходом по открытому (%d шагов)" % (len(ex["path"]) - 1) if ex["kind"] == "walk"
                           else "лестница наверх, вырубить %d блоков" % ex.get("cut", 0) if ex["kind"] == "stair"
                           else "не найден (выйти unstuck)"))
    layers = sorted({s["layer"] for s in plan["steps"] if s["kind"] == "ore"}, reverse=True)
    return ("план: %d блоков руды из %d%s, %sпроходов %d блоков; слои y %s; %s; ходок на склад ~%d; узких мест %d" % (
        ore, plan["ore"], (" (не взять %d)" % len(plan["left"])) if plan["left"] else "",
        "вскрыша (гравий, песок сверху) %d блоков, " % strip if strip else "", way_,
        "–".join(str(v) for v in (layers[0], layers[-1])) if layers else "—", out, len(plan["trips"]) + 1,
        len(plan["narrow"])))


def steps_text(plan, first=0, n=30):
    """The sequence, a step a line: «12. руда ore-quartz-shale 511826 102 511459 ← стоять 511827 101 511457 (8 шагов)»."""
    kinds = {"ore": "руда", "way": "проход", "exit": "выход", "strip": "вскрыша"}
    out = []
    for st in plan["steps"][first:first + n]:
        out.append("%d. %s %s %s ← стоять %s%s%s%s" % (
            st["n"], kinds.get(st["kind"], st["kind"]), st["code"], " ".join(map(str, st["c"])), " ".join(map(str, st["stand"])),
            " (%d шагов)" % st["walk"] if "walk" in st else " (места пока нет)",
            ", узко у %s" % " ".join(map(str, st["narrow"])) if st.get("narrow") else "",
            "; перед ним — ходка на склад" if st.get("trip") else ""))
    return "\n".join(out)


# ---- the files ----

def folder(data):
    return os.path.join(data, "claudebots", "veins")


def path(data, vid):
    return os.path.join(folder(data), "%s.json" % vid)


def load(data, vid):
    return jsonio.read(path(data, vid))


def save(data, vein):
    jsonio.write(path(data, vein["id"]), vein)


def all_veins(data):
    out = []
    try:
        names = os.listdir(folder(data))
    except OSError:
        return out
    for n in sorted(names):
        if n.endswith(".json"):
            v = load(data, n[:-5])
            if v:
                out.append(v)
    return out


def new_id(data, seed):
    return "v%d_%d_%d" % tuple(int(v) for v in seed[:3])


def grid_pack(grid):
    """The read land, small: a palette and rows "y,z" → "x0:codes" (the plan made again without reading it again)."""
    pal, idx, rows = [], {}, {}
    for (x, y, z), code in grid.items():
        if code not in idx:
            idx[code] = len(pal)
            pal.append(code)
        rows.setdefault("%d,%d" % (y, z), {})[x] = idx[code]
    packed = {}
    for k, xs in rows.items():
        x0, x1 = min(xs), max(xs)
        packed[k] = [x0, [xs.get(x, -1) for x in range(x0, x1 + 1)]]
    return {"pal": pal, "rows": packed}


def grid_unpack(p):
    grid = {}
    pal = p.get("pal") or []
    for k, (x0, vals) in (p.get("rows") or {}).items():
        y, z = (int(v) for v in k.split(","))
        for i, v in enumerate(vals):
            if v >= 0:
                grid[(x0 + i, y, z)] = pal[v]
    return grid


def stamp():
    return time.strftime("%d.%m %H:%M")
