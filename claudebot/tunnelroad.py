"""The tunnel's floor paved with stone path by the code, once the tunnel is dug (13.10 e68, a player to Клод: «проложить
дорогу вдоль всего тоннеля, который ты ранее раскопал, дорогу крафти самостоятельно из земли из сундуков и камня, что ты
добывал»; «дорога — это пол тоннеля»; «до конца, вплоть до комнаты телепорта»). He began it himself at the way in: the
floor block under the way dug out and stonepath-free laid level with it, the whole width (511799–511802 107
511739–511742), and a trench ahead along the middle.

The cells come from the excavation plan, nobody draws them: under every column the plan dug, the block under its lowest
dug cell; the way in from the approach to the plan's start too. The middle line first, from the way in to the teleport's
room, then the two sides. One stonepath is 4 stones and a soil (recipes/grid/stonepath.json): soil from the base's
chests (the census), stones from the bag and the base's stores (a dug floor gives ~2.5 back); crafted at the base, a
stack a trip; laid BATCH cells an order, `build replace=true beside=true` — each floor block dug from the cell before
it, as a player paving a way, the stones it drops picked up.

The courier's routine runs it (excavation.plan once every segment is open, when courier.json has "road": the errand
«поручение дорога»); its deeds are excavation-road-*, so courier._done and _failed hand their results here.
"""
import json
import math
import re
import time

import excavation
import routine
import workrest

BATCH = 16
CARRY = 64                  # stone path made per trip: a stack
TRIES = 3                   # the same cells not done after this many orders: passed over (told in the diary)
PATH = r'^stonepath-free$'
SOIL = r'^soil-(verylow|low|medium)-none$'      # not compost or rich soil: the gardens want those
STONE = r'^stone-(?!halite$)[a-z]+$'            # (salt stays for the kitchen)
ONLY = 'rock-|crackedrock-|cobblestone-|soil-|gravel-|sand-|forestfloor|packeddirt|clay'


def memory(rt):
    return rt.memory().setdefault('road', {'index': 0})


def cells(p, cfg):
    """[(segment index, [x, y, z], 'mid'|'side')] in the order they are laid: the way in from the approach's last point
    straight to the plan's start, then every segment's middle line (its stations' columns), then the sides; the floor
    under each column's lowest dug cell, each cell once."""
    mid, side, seen = [], [], set()

    def add(lst, k, c):
        if tuple(c) not in seen:
            seen.add(tuple(c))
            lst.append((k, list(c), 'mid' if lst is mid else 'side'))
    a = (cfg.get('work_approach') or [None])[-1]
    s0 = p['start']
    if isinstance(a, list) and len(a) == 3:
        ax, ay, az = (int(math.floor(v)) for v in a)
        n = abs(ax - s0[0]) + abs(az - s0[2])
        if ay == s0[1] and (ax == s0[0] or az == s0[2]) and 0 < n <= 12:
            dx, dz = (s0[0] > ax) - (s0[0] < ax), (s0[2] > az) - (s0[2] < az)
            way = [(ax + dx * i, az + dz * i) for i in range(n + 1)]
            for x, z in way:
                add(mid, 0, (x, s0[1] - 1, z))
            for x, z in way:
                for o in (-1, 1):
                    add(side, 0, (x + o * abs(dz), s0[1] - 1, z + o * abs(dx)))
    for k, seg in enumerate(p['segments']):
        floor = {}
        for x, y, z in seg['dig']:
            floor[(x, z)] = min(floor.get((x, z), y), y)
        centres = [(st['center'][0], st['center'][2]) for st in seg['stations']]
        for st in seg['stations']:
            cx, cy, cz = st['center']
            add(mid, k, (cx, floor.get((cx, cz), cy) - 1, cz))

        def near(c):
            return min(range(len(centres)), key=lambda i: max(abs(c[0] - centres[i][0]), abs(c[1] - centres[i][1])))
        for (x, z), y in sorted(floor.items(), key=lambda kv: (near(kv[0]), kv[0])):
            if (x, z) not in centres:
                add(side, k, (x, y - 1, z))
    return mid + side


def batch(todo, i, n):
    """The next cells to lay in one order: up to n in a row, of one pass, none more than 3 blocks from the one before."""
    out = [todo[i]]
    for j in range(i + 1, min(len(todo), i + n)):
        prev, cur = todo[j - 1], todo[j]
        if cur[2] != prev[2] or max(abs(cur[1][0] - prev[1][0]), abs(cur[1][1] - prev[1][1]), abs(cur[1][2] - prev[1][2])) > 3:
            break
        out.append(cur)
    return out


def ahead(path, pos, near=8):
    """A route of points from the one nearest to where the bot stands, when it is on the route already (within `near`
    of a point: in the tunnel); else the whole route (from the base by the fire the nearest point is the cellar, ten
    blocks under it — the way down goes by the house's door, the route's first point)."""
    if not path or not pos:
        return path
    i = min(range(len(path)), key=lambda k: math.dist(path[k], pos))
    return path[i:] if math.dist(path[i], pos) <= near else path


def between(full, target, pos, near=8):
    """The tunnel's route from the point nearest the bot (when it stands in the tunnel, within `near`) to point `target`,
    walked either way (15.10 11:25 Клод at the teleport end of the dug metro-south, the road to lay at section 1 by the
    base: the inward route had no point near him and began at the base's door — «point 1: no path», three times)."""
    if not full or not pos:
        return full[:target + 1]
    i = min(range(len(full)), key=lambda k: math.dist(full[k], pos))
    if math.dist(full[i], pos) > near:
        return full[:target + 1]
    return full[i:target + 1] if i <= target else list(reversed(full[target:i + 1]))


def progress(p, cfg, road):
    """(laid in order, all cells, middle line cells, of them laid)."""
    todo = cells(p, cfg)
    i = min(int(road.get('index') or 0), len(todo))
    mid = sum(1 for c in todo if c[2] == 'mid')
    return i, len(todo), mid, min(i, mid)


def line(p, cfg, road):
    """The road in a few words for the agent's errand line."""
    i, total, mid, mid_done = progress(p, cfg, road)
    if i >= total:
        return 'дорога по полу уложена вся: %d клеток каменной дорожки' % total
    out = 'дорога по полу: уложено %d из %d клеток (середина до телепорта — %d из %d, потом края)' % (i, total, mid_done, mid)
    pit = road.get('pit') or {}
    if pit.get('area'):
        import soilpit
        rest = soilpit.left(pit)
        a = pit['area']
        out += '; почва — из карьера в поле (x %d–%d, z %d–%d%s)' % (
            a[0], a[2], a[1], a[3], ', ещё не осмотрен' if rest is None else ', осталось ~%d из %d' % rest)
    if road.get('nosoil') and time.time() - road['nosoil'] < 3600:
        out += '; стоит: почвы нет ни в сундуках базы, ни в карьере'
    if road.get('passed'):
        out += '; пропущено клеток: %d (не подступиться)' % len(road['passed'])
    return out


def craft_deed(rt, k):
    return rt.action('excavation-road-craft', 'сделать каменную дорожку ×%d (4 камня и почва на штуку)' % k,
                     {'do': 'craft', 'what': 'stonepath-free', 'n': k})


def stone_sets(ctx):
    """Stone paths the bag's stones make, and the stones by kind: the recipe takes 4 of one rock (13.10 Клод carried 2
    shale and 2 slate, the craft answered «it takes stone-meteorite-iron x4» four times, was put aside — the road stood
    with 63 stone paths in his bag)."""
    by = {}
    for c, n in ctx.bag():
        if re.search(STONE, c):
            by[c] = by.get(c, 0) + n
    return sum(n // 4 for n in by.values()), by


def supply(rt, ctx, road, left):
    """At the base: soil and stones for a stack of stone path, then the craft. A deed; None — enough in the bag (or some:
    lay it); False — nothing to make it of (told once in a while)."""
    have = ctx.count(PATH)
    want = min(left, CARRY)
    aside = rt.st['aside']
    if have >= want or (have and (want - have <= 4 or aside.get('excavation-road-craft', 0) > time.time())):
        return None                     # (a few short of a stack, or the craft put aside: what is there is laid)
    short = want - have
    soil = ctx.count(SOIL)
    sets, by = stone_sets(ctx)
    if soil < short and aside.get('excavation-road-soil', 0) <= time.time():
        code, pos = excavation.found_at(ctx, SOIL, 'soil-low-none')
        if code:
            return rt.action('excavation-road-soil', 'взять почву на дорогу: %s' % code,
                             {'do': 'take', 'what': '=' + code, 'n': short - soil, 'pos': pos})
    if soil < short:
        # The chests empty: dug in the place's quarry, a tidy pit in the field (13.10: «почву для дороги можно
        # выкапывать в поле за территорией дома, чтобы не портить общий вид»; soilpit.py).
        import soilpit
        d = soilpit.deed(rt, ctx, road, short - soil, 'excavation-road-pit')
        if d:
            return d
    need = min(short, max(soil, 1))
    if sets < need and aside.get('excavation-road-stones', 0) <= time.time():
        # The rock the bag has most of first: its odd stones make a set with a few more.
        prefer = max(by.items(), key=lambda kv: kv[1])[0] if by else 'stone-shale'
        code, pos = excavation.found_at(ctx, STONE, prefer)
        if code:
            mine = by.get(code, 0)
            return rt.action('excavation-road-stones', 'взять камни на дорогу: %s' % code,
                             {'do': 'take', 'what': '=' + code, 'n': 4 * (mine // 4 + need - sets) - mine, 'pos': pos})
    k = min(short, soil, sets)
    if k > 0:
        if aside.get('excavation-road-craft', 0) <= time.time():
            return craft_deed(rt, k)
        return False                    # (the craft put aside after failures, told then: it waits)
    if have:
        return None
    road['nosoil'] = time.time()
    import soilpit
    pid, _area = soilpit.plot(ctx.data, ctx.id)
    where = ('карьер в поле выбран до нижнего слоя — нужен новый участок «карьер»' if pid is not None and (road.get('pit') or {}).get('spent')
             else 'нужна почва в сундук базы или место, где её можно копать' if pid is None
             else 'карьер пока не даёт почвы (не подойти или не прогружен) — попробую ещё')
    rt.notice('road-nosoil', 'Дорога в тоннеле стоит: %s нет (на штуку — 4 камня и почва; осталось уложить %d клеток). '
              'Объясни, чего не хватает: %s. Если помнишь, кто поручил работу, обратись к нему.' % ('почвы' if not soil else 'камней', left, where))
    return False


def service(rt, ctx, cfg, p, road, k, left):
    """Out of the tunnel to the base (excavation.service: the way out, food, rest, the pickaxe — not unloading the
    stones: the road takes them), then the soil and the craft."""
    sv = road.setdefault('svc', {})
    sv['index'] = k
    sv['service'] = True
    if road.get('break'):
        sv['break'] = road['break']
    deeds = list(excavation.service(rt, ctx, dict(cfg, work_depots={}), p, sv))
    if sv.get('break'):
        road['break'] = sv['break']
    else:
        road.pop('break', None)
    if deeds:
        yield deeds[0]
        return
    if sv.get('service'):
        return                          # stuck there (told): no room, no food or no pickaxe
    d = supply(rt, ctx, road, left)
    if d:
        yield d
        return
    if d is False:
        return
    road.pop('service', None)
    road.pop('svc', None)


def plan(rt, ctx, cfg, p):
    road = memory(rt)
    if road.get('signature', p['_signature']) != p['_signature']:
        road.clear()                    # another plan: from the start (laid cells answer «were there already»)
    road['signature'] = p['_signature']
    road.setdefault('index', 0)
    todo = cells(p, cfg)
    i = int(road['index'])
    if i >= len(todo):
        for book in ('fails', 'aside', 'failAt', 'failTimes'):
            for key in [key for key in (rt.st.get(book) or {}) if str(key).startswith('excavation-')]:
                rt.st[book].pop(key, None)
        rt.notice('road-complete', 'Дорога по полу тоннеля уложена до конца: %d клеток каменной дорожки от входа до '
                  'комнаты телепорта. Расскажи об итоге своими словами. Если помнишь, кто поручил работу, обратись к нему. Сними поручение (поручение снять).' % len(todo))
        return
    if ctx.body().get('sat', 0) < 500 and ctx.count(routine.FOOD.pattern):
        yield rt.action('excavation-road-eat', 'перекусить на дороге', {'do': 'eat'})
        return
    reason = workrest.reason(ctx, cfg)
    if reason:
        road['break'] = reason
        road['service'] = True
    capacity = (ctx.body().get('inv', {}).get('backpack', {}).get('size') or 20) - 4
    if capacity - len(ctx.body().get('bag') or []) < 2 or not ctx.has('pickaxe') or ctx.count(routine.FOOD.pattern) < 2:
        road['service'] = True
    k = todo[i][0]
    left = len(todo) - i
    have = ctx.count(PATH)
    if not have and not road.get('service'):
        # Enough in the bag to make a full order's worth here: made at once, no trip.
        n = min(left, CARRY, ctx.count(SOIL), stone_sets(ctx)[0])
        if n >= min(BATCH, left) and rt.st['aside'].get('excavation-road-craft', 0) <= time.time():
            yield craft_deed(rt, n)
            return
        road['service'] = True
    if road.get('service'):
        yield from service(rt, ctx, cfg, p, road, k, left)
        return
    if time.time() < excavation.held(cfg):
        return                          # (tunnel pause N: the work waits, food and sleep go on)
    b = batch(todo, i, min(BATCH, have))
    first = b[0][1]
    stand = [first[0] + .5, first[1] + 1, first[2] + .5]
    if math.dist(ctx.pos(), stand) > 12:
        dug = int(excavation.memory(rt).get('index') or 0)
        full = excavation.paths(p, max(dug, k), cfg, False)
        target = len(excavation.paths(p, k, cfg, False)) - 1
        yield rt.action('excavation-road-go', 'дойти по тоннелю до дороги (участок %d)' % (k + 1),
                        {'do': 'goto', 'path': between(full, target, ctx.pos()) + [stand]})
        return
    road['batch'] = {'at': i, 'n': len(b)}
    yield rt.action('excavation-road-lay', 'уложить дорогу в тоннеле: %d клеток (%s, участок %d из %d)'
                    % (len(b), 'середина' if b[0][2] == 'mid' else 'края', k + 1, len(p['segments'])),
                    {'do': 'build', 'cells': [c + ['stonepath-free'] for _k, c, _w in b], 'replace': True, 'beside': True,
                     'only': ONLY})


def _tried(rt, road, msg):
    """The same order not done again: after TRIES its cells are passed over (a wall in the way, nowhere to stand)."""
    b = road.get('batch') or {}
    if b.get('at') != road.get('index'):
        return
    if road.get('triesAt') != b['at']:
        road['triesAt'], road['tries'] = b['at'], 0
    road['tries'] += 1
    if road['tries'] >= TRIES:
        passed = road.setdefault('passed', [])
        passed.append({'at': b['at'], 'n': b['n'], 'why': (msg or '')[:160], 't': round(time.time())})
        del passed[:-20]
        road['index'] = b['at'] + b['n']
        road.pop('tries', None)
        road.pop('triesAt', None)
        rt.note('дорога: пропустил %d клеток после %d попыток — %s' % (b['n'], TRIES, (msg or '')[:120]))


def _laid(rt, road, message):
    """An order's answer read: every cell placed, there already or not ours to fill — the next ones; else one try more."""
    b = road.get('batch') or {}
    done = re.match(r'placed (\d+) of (\d+)', message or '')
    if not done or b.get('at') != road.get('index'):
        return
    if not re.search(r', \d+ left|; stopped:', message or ''):
        road['index'] = b['at'] + b['n']
        road['laid'] = int(road.get('laid') or 0) + int(done[1])
        road.pop('tries', None)
        road.pop('triesAt', None)
    else:
        _tried(rt, road, message)


def receipt(rt, job, message):
    road = memory(rt)
    key = job['key']
    if key == 'excavation-road-lay':
        _laid(rt, road, message)
    elif key.startswith('excavation-road-pit-'):
        import soilpit
        soilpit.receipt(rt, job, message, road)
    elif key in ('excavation-road-soil', 'excavation-road-stones') and re.match(r'took nothing|took 0', message or ''):
        rt.st['aside'][key] = time.time() + 600     # (the census was behind: another store next time)
    elif key == 'excavation-road-craft':
        road.pop('nosoil', None)


def failed(rt, job, msg):
    """A build that placed nothing fails («placed 0 of 16, 16 not mine to fill» — a door, a carved block there: done as
    far as the road goes)."""
    if job['key'] == 'excavation-road-lay':
        road = memory(rt)
        if re.match(r'placed \d+ of \d+', msg or ''):
            _laid(rt, road, msg)
        else:
            _tried(rt, road, msg)
    elif job['key'].startswith('excavation-road-pit-'):
        import soilpit
        soilpit.failed(rt, job, msg, memory(rt))
