"""Finite, AI-drawn excavation: real scans prove progress; code never chooses a site."""
import hashlib
import json
import math
import os
import re
import time

import ctl
import routine
import workrest

NATURAL = ('rock-', 'crackedrock-', 'soil-', 'gravel-', 'sand-', 'ore-')
OPEN = ('air', 'me')
SNOW = 'snowlayer-'     # snow fallen into a cut open to the sky: nothing to dig there, and no floor (15.10)
_cache = {}


def valid(cfg):
    return bool(re.fullmatch(r'[a-z0-9-]{1,48}', str(cfg.get('work', ''))))


def document(data, bot, name):
    folder = os.path.join('claudebots', str(bot), 'plans')
    path = os.path.join(data, folder, name + '.json')
    try:
        stamp = os.stat(path).st_mtime_ns
        if _cache.get(path, (None,))[0] == stamp:
            return _cache[path][1]
        with open(path, 'rb') as stream:
            raw = stream.read(1000001)
        assert len(raw) <= 1000000
        p = json.loads(raw)
        assert p['version'] == 1 and 1 <= len(p['segments']) <= 500
        for s in p['segments']:
            assert 1 <= len(s['dig']) <= 128 and s['stations']
            assert all(len(c) == 3 and all(type(v) is int for v in c) for c in s['dig'])
            assert all(len(t['center']) == 3 for t in s['stations'])
            assert volume(box(s)) <= 4096
        p['_signature'] = hashlib.sha256(raw).hexdigest()
        _cache[path] = stamp, p
        return p
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        return None


def box(segment):
    cells = segment['dig']
    return [min(c[i] for c in cells)-1 for i in range(3)] + [max(c[i] for c in cells)+1 for i in range(3)]


def volume(b):
    return math.prod(b[i+3]-b[i]+1 for i in range(3))


def memory(rt):
    return rt.memory().setdefault('excavation', {'index': 0})


def held(cfg):
    """Until when the digging waits (courier.json hold_until, epoch seconds; 0 — not held)."""
    v = cfg.get('hold_until')
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def receipt(rt, job, message):
    if job['key'].startswith('excavation-road-'):
        import tunnelroad
        tunnelroad.receipt(rt, job, message)
        return
    s = memory(rt)
    cmd = json.loads(job['argv'][1])
    if cmd['do'] == 'scan':
        s['scan'] = {'index': s['index'], 'at': time.time(), 'message': message}
    elif cmd['do'] in ('dig', 'build', 'craft', 'seq'):
        s.pop('scan', None)          # a successful order is not proof of the whole shape (a laid floor: look again)
    elif cmd['do'] == 'store':
        partial = re.match(r'^put (\d+) items into the container at (-?\d+) (-?\d+) (-?\d+)(?:;|$)', message or '')
        if partial and list(map(int, partial.groups()[1:])) == cmd.get('pos') and int(partial[1]) < cmd.get('n', 0):
            # The next tick reads the real remaining bag and tries another named store.
            # Never credit the requested quantity or keep hammering a full crate.
            rt.st['aside'][job['key']] = time.time() + 1800
    elif job['key'] == 'excavation-service-arrive':
        s['service_arrived'] = True


def inspect(segment, message):
    parsed = routine._scan_code(message)
    if not parsed:
        return None, 'Осмотр не содержит карты блоков.'
    code, _ = parsed
    b = box(segment)
    for x in range(b[0], b[3]+1):
        for y in range(b[1], b[4]+1):
            for z in range(b[2], b[5]+1):
                c = code(x,y,z)
                if c is None or c == '?':
                    return None, 'Осмотр неполон; участок нужно осмотреть заново.'
                if c == 'water' or str(c).startswith(('water-', 'lava-', 'boilingwater')):
                    return None, 'У проходки жидкость в %d %d %d; нужен новый план подхода.' % (x,y,z)
    floors = {}
    for x,y,z in segment['dig']:
        floors[x,z] = min(floors.get((x,z), y-1), y-1)
    holes = [(x,y,z) for (x,z), y in sorted(floors.items())
             if code(x,y,z) in OPEN or code(x,y,z) is None or str(code(x,y,z)).startswith(SNOW)]
    if holes:
        # 12.10: the void is laid by the routine itself as it digs (tunnelfill.py, plan() below takes this text by its
        # start). The agent must not wait for coordinates (Клод asked the player for them for an hour).
        x, y, z = holes[0]
        return None, ('Под будущим проходом нет пола в %d %d %d (пустота ещё в %d клетках под полом, по осмотру на месте); '
                      'распорядок закладывает её сам по ходу проходки — булыжник или земля из сумки, не хватит — сделает '
                      'или принесёт с базы. Координат не нужно, ждать никого не надо.' % (x, y, z, len(holes) - 1))
    remaining = []
    for cell in segment['dig']:
        c = code(*cell)
        if c in OPEN or str(c).startswith(SNOW):
            continue
        if not str(c).startswith(NATURAL):
            return None, 'План затронет %s в %s; требуется решение, блок сохранён.' % (c, cell)
        remaining.append(cell)
    return remaining, None


def paths(p, index, cfg, outward):
    progress = [s['end'] for s in p['segments'][:index]]
    if outward:
        return list(reversed(progress)) + [p['start']] + cfg.get('work_exit', [])
    return cfg.get('work_approach', []) + [p['start']] + progress


def stores(value):
    """An old single coordinate or a finite, explicitly selected overflow list."""
    def point(p):
        return isinstance(p, list) and len(p) == 3 and all(type(v) is int for v in p)
    if point(value):
        return [value]
    if isinstance(value, list) and 1 <= len(value) <= 32 and all(point(p) for p in value):
        return value
    return []


FULL_REST = 6 * 3600         # a depot full, a fixed shelf empty: tried again after six hours


def failed(rt, job, msg):
    """A depot full or a fixed place without the thing: set aside for six hours, the census finds another place meanwhile
    (12.10 Клод: three full shale crates, an empty tool rack and pickles gone from their vessel, tried in turn every few
    minutes for hours — «nothing put … the container is full», «no matching items in the container»)."""
    if re.search(r'container is full|no matching items in the container', msg or ''):
        rt.st['aside'][job['key']] = max(rt.st['aside'].get(job['key'], 0), time.time() + FULL_REST)
    if job['key'].startswith('excavation-cobble'):
        rt.st['aside'][job['key']] = max(rt.st['aside'].get(job['key'], 0), time.time() + COBBLE_REST)
    if job['key'].startswith('excavation-road-'):
        import tunnelroad
        tunnelroad.failed(rt, job, msg)


def _base_stores(ctx, racks=False):
    import stocks
    a = stocks.area(ctx.data, 'base') or {}
    return [st for st in a.get('stores') or [] if st.get('pos')
            and (st.get('kind') not in stocks.NOT_STORES or racks and st.get('kind') == 'rack')]


COBBLE_CLAY = r'^clay-(blue|fire|red)$'
COBBLE_REST = 1800           # a craft or a take of clay that failed: tried again in half an hour


def cobble_deed(rt, ctx, cfg):
    """The mined stone into cobblestone before it goes to the store, when the courier's profile says so (`cobble`; 14.10, e103: «мы же договорились, что ты булыжник крафтишь из всего камня, что добываешь» — the agent said it would,
    the routine never did, and the shale crates filled): 8 stones and a clay → 2 blocks, a quarter of the places. Clay
    from the base's stores by the census; the cobblestone then into a store with room. None when there is nothing to do."""
    if not cfg.get('cobble'):
        return None
    now = time.time()
    for code in cfg.get('work_depots', {}):
        if not code.startswith('stone-'):
            continue
        out = 'cobblestone-' + code[len('stone-'):]
        have = ctx.count('^' + re.escape(code) + '$')
        clay = ctx.count(COBBLE_CLAY)
        key = 'excavation-cobble-' + code
        if have >= 8 and rt.st['aside'].get(key, 0) <= now:
            if clay < 1:
                ckey = 'excavation-cobble-clay'
                if rt.st['aside'].get(ckey, 0) > now:
                    continue
                ccode, pos = found_at(ctx, COBBLE_CLAY)
                if not ccode:
                    rt.notice('cobble-clay', 'Для булыжника нужна глина, а в хранилищах базы тело её не нашло: камень '
                                             'сдаю как есть, пока глины нет.')
                    continue
                return rt.action(ckey, 'взять глину на булыжник', {'do': 'take', 'what': '=' + ccode,
                                                                  'n': min(64, have // 8 + 1), 'pos': pos})
            n = min(64, 2 * min(have // 8, clay))
            return rt.action(key, 'булыжник из добытого: %s ×%d' % (code, n), {'do': 'craft', 'what': out, 'n': n})
        made = ctx.count('^' + re.escape(out) + '$')
        skey = 'excavation-cobble-store-' + out
        if made and rt.st['aside'].get(skey, 0) <= now:
            # Of the places alike, the one nearest its stone's crates in the house (14.10 22:46: «ты зачем
            # сложил булыжник в амбар? В доме складывай» — 355 cobblestone into an empty crate of the barn, the first
            # empty one the census listed).
            spot = room_for(ctx, out, near=(stores(cfg['work_depots'][code]) or [None])[0])
            order = {'do': 'store', 'what': '=' + out, 'n': made}
            if spot:
                order['pos'] = spot
            return rt.action(skey, 'сложить булыжник: %s ×%d' % (out, made), order)
    return None


def whole_store_deed(rt, ctx, cfg):
    """Whole rock blocks out of the bag into a store beside the cobblestone (14.10: «пускай складывает их на
    склад рядом с булыжниками»): a crate of that rock with room first, else an empty one, the nearest to where the base's
    cobblestone lies (by the census); without a census place the mod finds one with room."""
    now = time.time()
    rocks = {}
    for i in ctx.body().get('bag') or []:
        c = (i or {}).get('code') or ''
        if c.startswith('rock-'):
            rocks[c] = rocks.get(c, 0) + int(i.get('n') or 1)
    for code, n in sorted(rocks.items()):
        key = 'excavation-whole-store-' + code
        if rt.st['aside'].get(key, 0) > now:
            continue
        _cob, near = found_at(ctx, r'^cobblestone-')
        spot = room_for(ctx, code, near=near)
        order = {'do': 'store', 'what': '=' + code, 'n': n}
        if spot:
            order['pos'] = spot
        return rt.action(key, 'сложить цельный камень к булыжнику: %s ×%d' % (code, n), order)
    return None


def census_full(ctx, pos, code):
    """The census (under ten minutes old) sees this store with no free place and its stacks of `code` whole: nothing more
    goes in. False when the census does not know it or is old."""
    import stocks
    a = stocks.area(ctx.data, 'base') or {}
    if time.time() - float(a.get('t') or 0) > 600:
        return False
    for st in a.get('stores') or []:
        if list((st.get('pos') or [])[:3]) == list(pos[:3]):
            held = sum(int(n or 0) for c, n in (st.get('items') or {}).items() if c.split(':')[-1] == code)
            return int(st.get('free') or 0) <= 0 and held % stocks.stack_of(code) == 0
    return False


def room_for(ctx, code, near=None):
    """A store at the base with room for this stone: a crate of it with free places, else an empty crate, else the chest
    or trunk with most free places (not a vessel: those keep food). near: of those alike, the one nearest that place
    (whole rock beside the cobblestone). None when the census sees none."""
    best = None
    for st in _base_stores(ctx):
        kind, free, items = st.get('kind'), int(st.get('free') or 0), st.get('items') or {}
        if free <= 0 or kind == 'storagevessel':
            continue
        if kind == 'crate':
            if items and code not in items:
                continue                # a crate keeps one kind
            rank = (0 if items else 1, -free)
        elif code in items:
            rank = (0, -free)
        else:
            rank = (2, -free)
        if near:
            rank = (rank[0], round(math.dist(st['pos'][:3], near[:3])), rank[1])
        if best is None or rank < best[0]:
            best = (rank, st['pos'][:3])
    return best[1] if best else None


def found_at(ctx, rx, prefer=None, racks=False):
    """(code, pos) of a thing matching rx in a store at the base (the census): the preferred code first, else the most.
    racks: the wall racks too (tools hang there: 13.10 Михаил hung four pickaxes over the forge, and Клод, his own worn
    out, saw none — the racks are not stores to put things in, so they were left out)."""
    best = None
    for st in _base_stores(ctx, racks):
        for code, n in (st.get('items') or {}).items():
            if not re.search(rx, code) or int(n or 0) <= 0:
                continue
            rank = (0 if code == prefer else 1, -int(n))
            if best is None or rank < best[0]:
                best = (rank, code, st['pos'][:3])
    return (best[1], best[2]) if best else (None, None)


def service(rt, ctx, cfg, p, s):
    exit_path = cfg.get('work_exit') or []
    if not s.get('service_arrived') and exit_path:
        anchor, pos = exit_path[-1], ctx.pos()
        # Out of the tunnel already (12.10: Клод stood on the surface 41 m from the exit's last point, and the walk out
        # began at the face — «no path to 511865 92 511741», the routine stood): no dug station within 6 m of it.
        dug = [st['center'] for seg in p['segments'][:s['index'] + 1] for st in seg['stations']]
        outside = not any(math.dist(pos, c) <= 6 for c in dug)
        if outside or (abs(pos[1] - anchor[1]) <= 3 and math.dist([pos[0],pos[2]], [anchor[0],anchor[2]]) <= 24):
            s['service_arrived'] = True   # already home: never revisit the tunnel just to walk out again
    if not s.get('service_arrived'):
        import tunnelroad
        yield rt.action('excavation-service-arrive', 'отнести добытое и пополнить снаряжение',
                        {'do': 'goto', 'path': tunnelroad.ahead(paths(p, s['index'], cfg, True), ctx.pos())})
        return
    d = whole_store_deed(rt, ctx, cfg) or cobble_deed(rt, ctx, cfg)
    if d:
        yield d
        return
    for code, locations in cfg.get('work_depots', {}).items():
        have = ctx.count('^' + re.escape(code) + '$')
        if have:
            for i, store in enumerate(stores(locations)):
                key = 'excavation-unload-' + code + ('-%d' % i if i else '')
                if rt.st['aside'].get(key, 0) <= time.time() and census_full(ctx, store, code):
                    # Full by the census (14.10 17:53 three shale crates of 1024 each, tried in turn: «nothing put … full»
                    # three times, then the census's crate with room took the 632): set aside without the walk.
                    rt.st['aside'][key] = time.time() + FULL_REST
                    continue
                if rt.st['aside'].get(key, 0) <= time.time():
                    yield rt.action(key, 'сложить добытое: ' + code,
                                    {'do': 'store', 'what': '=' + code, 'n': have, 'pos': store})
                    return
            # Every depot of it full: any store at the base the census sees room in.
            key, spot = 'excavation-unload-' + code + '-any', room_for(ctx, code, near=(stores(locations) or [None])[0])
            if spot and rt.st['aside'].get(key, 0) <= time.time():
                yield rt.action(key, 'сложить добытое: %s (заданные ящики полны)' % code,
                                {'do': 'store', 'what': '=' + code, 'n': have, 'pos': spot})
                return
            rt.notice('work-depot-' + code, 'Ящики под %s полны, и в хранилищах базы места тело не нашло. Нужен новый '
                      'ящик или другое место: скажи игроку; проходка стоит, пока сумка полна.' % code)
    import tunnelfill                    # a void under the floor ahead: cobblestone, soil or clay and stones for it
    fill = tunnelfill.supply(rt, ctx, cfg, s)
    if fill:
        yield fill
        return
    food = cfg.get('work_food')
    if ctx.count(routine.FOOD.pattern) < 8 and food:
        if rt.st['aside'].get('excavation-food', 0) <= time.time():
            yield rt.action('excavation-food', 'взять еду на рабочую смену',
                            {'do': 'take', 'what': '=' + food['code'], 'n': 16, 'pos': food['store']})
            return
        # Not there any more (12.10 the turnip pickles had gone to another vessel): the same or other food the census
        # sees in the base's stores.
        code, pos = found_at(ctx, routine.FOOD.pattern, food.get('code'))
        if code and rt.st['aside'].get('excavation-food-any', 0) <= time.time():
            yield rt.action('excavation-food-any', 'взять еду на рабочую смену: ' + code,
                            {'do': 'take', 'what': '=' + code, 'n': 16, 'pos': pos})
            return
    resting = workrest.home_deed(rt, ctx, cfg, s)
    if resting:
        yield resting
        return
    if not ctx.has('pickaxe'):
        tools = cfg.get('work_tools') or []
        for tool in tools:
            key = 'excavation-tool-' + tool['code']
            if rt.st['aside'].get(key,0) > time.time():
                continue
            yield rt.action(key, 'взять разрешённую запасную кирку',
                            {'do': 'take', 'what': '=' + tool['code'], 'n': 1, 'pos': tool['store']})
            return
        # The rack empty (12.10): a pickaxe from any store at the base, the allowed kinds first.
        code, pos = found_at(ctx, r'^pickaxe-', (tools[0]['code'] if tools else None), racks=True)
        if code and rt.st['aside'].get('excavation-tool-any', 0) <= time.time():
            yield rt.action('excavation-tool-any', 'взять запасную кирку со склада: ' + code,
                            {'do': 'take', 'what': '=' + code, 'n': 1, 'pos': pos})
            return
        rt.notice('work-tool', 'Запасной кирки нет ни на стойке, ни на складах базы. Кирка: %s.'
                  % routine.smith_words(ctx.data, ctx.id, 'кирка'))
    capacity = (ctx.body().get('inv', {}).get('backpack', {}).get('size') or 20) - 4
    if capacity - len(ctx.body().get('bag') or []) < 4 or not ctx.has('pickaxe') or ctx.count(routine.FOOD.pattern) < 2:
        rt.notice('work-supply', 'Для проходки нужно освободить сумку, пополнить еду или кирку. Запасы и склады заданы в поручении; этап сохранён.')
        return
    s.pop('service', None)
    s.pop('service_arrived', None)
    s.pop('scan', None)


def plan(rt, ctx, cfg):
    p = document(ctx.data, ctx.id, cfg['work'])
    if not p:
        rt.notice('work-plan', 'План проходки отсутствует или некорректен; работу не начинаю.')
        return
    s = memory(rt)
    if s.get('work') not in (None, cfg['work']):
        # Another plan by name (14.10: a new branch to the next teleport after metro-branch was dug): that one
        # from its own progress or its start; the other's progress kept beside, should the courier go back to it.
        past = rt.memory().setdefault('excavation-past', {})
        past[s['work']] = {k: s[k] for k in ('index', 'signature') if k in s}
        back = past.pop(cfg['work'], None) or {'index': 0}
        s.clear()
        s.update(back)
    if s.get('signature', p['_signature']) != p['_signature']:
        rt.notice('work-changed', 'Начатый план проходки изменён. Нужна сверка контрольной точки перед продолжением.')
        return
    s['signature'] = p['_signature']
    s['work'] = cfg['work']
    if s['index'] >= len(p['segments']):
        if cfg.get('road'):
            # The tunnel open: its floor paved with stone path (13.10 e68, the errand «поручение дорога»).
            import tunnelroad
            yield from tunnelroad.plan(rt, ctx, cfg, p)
            return
        # Its unloading, tools and food are no more to do: their counts and waits go (13.10 e62 — the overseer showed
        # «excavation-unload-stone-shale ×8» in every look long after the tunnel was open).
        for book in ('fails', 'aside', 'failAt', 'failTimes'):
            for k in [k for k in (rt.st.get(book) or {}) if str(k).startswith('excavation-')]:
                rt.st[book].pop(k, None)
        rt.notice('work-complete', 'Все участки проходки осмотрены и открыты. Нужна финальная прогулка и разговор с заказчиком.')
        return
    if ctx.body().get('sat', 0) < 500 and ctx.count(routine.FOOD.pattern):
        yield rt.action('excavation-eat', 'перекусить на проходке', {'do':'eat'})
        return
    capacity = (ctx.body().get('inv', {}).get('backpack', {}).get('size') or 20) - 4
    reason = workrest.reason(ctx, cfg)
    if reason:
        s['break'] = reason
        s['service'] = True
    if capacity - len(ctx.body().get('bag') or []) < 4 or not ctx.has('pickaxe') or ctx.count(routine.FOOD.pattern) < 2:
        s['service'] = True
    if s.get('service'):
        yield from service(rt, ctx, cfg, p, s)
        return
    # The digging held (handles_trade `tunnel pause N`: courier.json hold_until): no way back to the face, no scan, no
    # dig; eating, unloading, rest and sleep above go on as ever.
    if time.time() < held(cfg):
        return
    segment = p['segments'][s['index']]
    if math.dist(ctx.pos(), segment['stations'][0]['center']) > 12:
        # From the route's point nearest to it when it stands in the tunnel already (15.10 10:35 a server restart cut
        # Клод's walk to the face 270 m down the tunnel, and the walk began again at the base's door: «point 1: no path
        # to 511811.5 116 511737.5» twice, then he stood and asked for a ladder).
        import tunnelroad
        yield rt.action('excavation-return', 'вернуться к сохранённому забою',
                        {'do':'goto', 'path':tunnelroad.ahead(paths(p,s['index'],cfg,False), ctx.pos())})
        return
    scan = s.get('scan') or {}
    if scan.get('index') != s['index'] or time.time() - scan.get('at',0) > 15:
        yield rt.action('excavation-scan-%d' % s['index'], 'осмотреть участок проходки %d' % (s['index']+1),
                        {'do':'scan', 'box':box(segment)})
        return
    remaining, error = inspect(segment, scan['message'])
    if error and error.startswith('Под будущим проходом нет пола'):
        # 12.10: a void under the floor is laid as the digging goes, by the code alone (tunnelfill.py): stand on
        # the ready floor, open the next step, lay the void with cobblestone or soil; short of them — make or fetch.
        import tunnelfill
        deed = tunnelfill.step(rt, ctx, cfg, p, s, segment, routine._scan_code(scan['message'])[0])
        if deed:
            yield deed
            return
        if s.get('service'):
            return                      # gone for the material: the service trip brings it
    if error:
        rt.notice('work-obstacle-%d' % s['index'], error)
        return
    if not remaining:
        s['index'] += 1
        s.pop('scan', None)
        rt.note('проход проверен: участок %d/%d' % (s['index'],len(p['segments'])))
        return
    dig = {'do':'dig', 'cells':remaining, 'only':'|'.join(NATURAL), 'pickup':True, 'whole':True}
    if cfg.get('whole_rock'):
        # Whole rock blocks (14.10, «поручение цельные»): the cells that will stand free of every face are dug
        # last and drop themselves whole (wholerock.py); what hangs in the air after them is picked up on purpose.
        import wholerock
        ordered, whole = wholerock.order(remaining, routine._scan_code(scan['message'])[0])
        if whole:
            # Two digs, not one: the mod's dig puts a cell it cannot see off to its next pass, and a whole one dug at
            # the end of the first pass then still had that neighbour solid — 14.10 20:14 on Клод's sections 41–43
            # «can't see it from where I stand», 7 planned whole, all came as stones.
            around = dict(dig, cells=ordered[:len(ordered) - len(whole)])
            last = dict(dig, cells=whole)
            yield rt.action('excavation-dig-%d' % s['index'], 'выкопать участок проходки %d (цельных камней %d)'
                            % (s['index']+1, len(whole)),
                            {'do':'seq', 'steps':[around, last, {'do':'pickup', 'what':'rock-', 'r':8, 'optional':True}]})
            return
    yield rt.action('excavation-dig-%d' % s['index'], 'выкопать участок проходки %d' % (s['index']+1), dig)
