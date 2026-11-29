"""Камень для цепочек: известняк на известь и цельные глыбы на жернова — где он, кто его ищет и кто добывает (19.10
«Инженер 4»: «поиском и запоминанием того, что на поверхности есть известняк, могут заниматься как шахтёр, так
и сами нпс, когда гуляют… или искать его уже по факту организации производства кожи: кожевник сможет оформлять заказ на
поиск известняка по округе, и разведчики пойдут его искать»; затем «выполни здесь» — жернова для помола извести).

Two kinds of order (KINDS):
  limestone — lime (известь) is ground at a quern of limestone, chalk or marble stones (stone-limestone…, the game's grind
              recipes); the hide's lime water takes 4 a medium hide. Gathered as loose stones by hand (`stones what=`) or
              broken off bare rock with a pickaxe (`mine`, 2-3 stones a block).
  quern     — a quern is 4 whole rock blocks of granite, andesite, basalt or peridotite, 2 sticks, a hammer and a chisel (the
              grid). A rock block drops whole only when no face of it is held by a solid neighbour (wholerock.py): a
              small quarry in a bare outcrop (`rockblock x1,y1,z1,x2,y2,z2`, a copper pickaxe) gives a few.
What the village knows of such places:
  - the scouts' finds on the board: «rock limestone», «buried rock chalk», «rock granite» (Survey.cs: bare rock and rock
    just under the soil), «stones limestone» (loose stones; written here from `где` and the residents' sightings);
  - what the residents noticed walking about (src/Sights.cs → claudebots/sights.json: bare lime rock and loose lime
    stones within 10 blocks of their way — the miner's galleries too);
  - the agents' own `где известняк` / `где камень для жерновов` (poi.json).
A chain short of lime or of whole rock (workgraph_runtime: the tanner's «кожа», a quern for its lime) opens the village's
search order (claudebots/searches.json) and asks the neighbours for it; the village's common work then sends one resident
at a time (claim): to the nearest known place to gather — what is gathered goes to the one who asked (a want of the
board: routine.gives) — or, nothing known, out to look farther (a scout spot on a wider ring, then `где …` there: 128 m of
sight). The order closes when the chain wants none any more.
"""
import math
import os
import re
import time

import jsonio

ROCKS = ('limestone', 'chalk', 'whitemarble', 'redmarble', 'greenmarble')
QUERN_ROCKS = ('granite', 'andesite', 'basalt', 'peridotite')
RU = {'limestone': 'известняк', 'chalk': 'мел', 'whitemarble': 'белый мрамор', 'redmarble': 'красный мрамор',
      'greenmarble': 'зелёный мрамор', 'granite': 'гранит', 'andesite': 'андезит', 'basalt': 'базальт',
      'peridotite': 'перидотит'}
KINDS = {
    'limestone': dict(rocks=ROCKS, label='известняк', look=['где', 'известняк', 'n=8'], key='lime',
                      # a chain's missing leaf for lime: the lime itself, its stones, the shells
                      need=re.compile(r'^(lime|stone-(limestone|chalk|\w*marble)|seashell-[\w-]+)$'),
                      diary='нужна известь (%s): попросила деревню найти известняк или мел по округе'),
    'quern': dict(rocks=QUERN_ROCKS, label='камень для жерновов', look=['где', 'камень', 'для', 'жерновов', 'n=8'], key='quern',
                  need=re.compile(r'^rock-(granite|andesite|basalt|peridotite)$'),
                  diary='нужны жернова (%s): попросила деревню найти гранит, андезит или базальт и наломать цельных глыб'),
}
FILE = 'searches.json'
RINGS = (120, 180, 240)         # the scouts' rings (the common scouting's are 60, 100, 150)
FAR = 320                       # known places farther than this from the centre are not walked to
SPENT = 2 * 86400               # a place gathered out (nothing more there) is left this long
AGAIN = 6 * 3600                # every spot looked at and nothing found: looked again after this long
STALE = 12 * 3600               # a search its chain has not asked for this long is let go
DIRS = ('восток', 'юго-восток', 'юг', 'юго-запад', 'запад', 'северо-запад', 'север', 'северо-восток')
# A scout that cannot get to its spot (the macro's and the mod's words): the spot is given up, not tried again.
UNREACHABLE = re.compile(r'не дойти|no path|no way|дальше 39 перегонов|unreachable|not reach|stuck', re.I)


def _path(data):
    return os.path.join(data, 'claudebots', FILE)


def load(data):
    v = jsonio.read(_path(data), kind=dict)
    return v if v is not None and isinstance(v.get('orders'), list) else {'orders': []}


def _change(data, fn):
    v = load(data)
    out = fn(v)
    jsonio.write(_path(data), v, indent=1)
    return out


def key(pos):
    return '%d,%d,%d' % tuple(int(v) for v in pos[:3])


def rock_re(rocks):
    return '(%s)' % '|'.join(sorted(rocks, key=len, reverse=True))


# ---- the order: opened and closed by the chain ----

def chain_needs(data, bot, entry, plan, missing):
    """The chain's missing leaves, its lime ones (lime, its stones, shells) made one — stone-limestone ×n asked of the
    neighbours — and the village's search opened for lime and for whole quern rock (the rock leaves stay as they are);
    each closed when the chain wants none of it."""
    out = list(missing)
    for what, k in KINDS.items():
        mine = [m for m in out if any(k['need'].match(str(c)) for c in m.get('options') or [])]
        try:
            if not mine:
                close(data, bot, what)
                continue
            import village
            vid = village.place_of(village.load(data), int(bot))
            n = int(math.ceil(max(float(m['n']) for m in mine)))
            if vid is not None:
                open_order(data, vid, int(bot), (entry or {}).get('name') or str(bot), n, (plan or {}).get('name') or '', what)
        except Exception:       # noqa: BLE001 — the search is a help, never a stop of the chain
            continue
        if what == 'limestone':
            out = [m for m in out if m not in mine] + [dict(options=['stone-limestone'], n=n, tool=False, why='известняк на известь')]
    return out


def open_order(data, vid, bot, name, n, why, what='limestone'):
    def fn(v):
        o = next((o for o in v['orders'] if o.get('for') == bot and o.get('what') == what and o.get('state') != 'done'), None)
        if o:
            o.update(n=n, touched=round(time.time()))
            return o['id']
        oid = '%s-%d' % (KINDS[what]['key'], time.time() * 1000)
        v['orders'].append(dict(id=oid, vid=vid, what=what, n=n, why=why, name=name, at=round(time.time()),
                                touched=round(time.time()), state='open', looked=[], spent={}, **{'for': bot}))
        v['orders'] = [o for o in v['orders'] if o.get('state') != 'done' or time.time() - o.get('closed', 0) < 7 * 86400][-40:]
        try:
            import village
            village.diary_add(data, bot, KINDS[what]['diary'] % why)
        except Exception:       # noqa: BLE001
            pass
        return oid
    return _change(data, fn)


def close(data, bot, what=None):
    def mine(o):
        return o.get('for') == bot and o.get('state') != 'done' and (what is None or o.get('what', 'limestone') == what)
    if not any(mine(o) for o in load(data)['orders']):
        return

    def fn(v):
        for o in v['orders']:
            if mine(o):
                o.update(state='done', closed=round(time.time()))
    _change(data, fn)


def close_for(data, bot, why):
    """The searches a chain opened for one дело (open_order's why: the plan's name) closed — its дело stopped, paused or
    ended (12.11 «Проба»: Лука's «получить saw-copper ×1» paused at 19:05, and the scouts still walked for its limestone,
    the search kept up till STALE)."""
    def mine(o):
        return o.get('for') == bot and o.get('state') != 'done' and str(o.get('why') or '') == str(why or '')
    if not why or not any(mine(o) for o in load(data)['orders']):
        return 0

    def fn(v):
        n = 0
        for o in v['orders']:
            if mine(o):
                o.update(state='done', closed=round(time.time()), closedWhy='дело остановлено')
                n += 1
        return n
    return _change(data, fn)


def orders(data, vid):
    """The open searches of a village — not one its chain has not asked for in STALE (the chain cancelled, the hides
    gone: the search is not kept up for nobody)."""
    now = time.time()
    return [o for o in load(data)['orders'] if o.get('vid') == vid and o.get('state') != 'done'
            and now - float(o.get('touched') or o.get('at') or 0) < STALE]


def _order_set(data, oid, **kw):
    def fn(v):
        for o in v['orders']:
            if o['id'] == oid:
                for k, val in kw.items():
                    if isinstance(val, dict) and isinstance(o.get(k), dict):
                        o[k].update(val)
                    elif k == 'looked':
                        # (an empty list starts the looking over: every spot looked at long ago — AGAIN)
                        o['looked'] = [] if not val else o.get('looked', []) + [x for x in val if x not in o.get('looked', [])]
                    else:
                        o[k] = val
    _change(data, fn)


# ---- what the village knows ----

def places(data, vid, center, board=None, rocks=ROCKS):
    """The known places of a kind of rock round the village (≤ FAR from its centre), nearest first: [{kind: stones|rock|
    buried, rock, pos, src}] — the board's finds, the residents' sightings (sights.json), the agents' `где` (poi.json)."""
    find = re.compile(r'^(rock|buried rock|stones) %s$' % rock_re(rocks))
    code = re.compile(r'^(rock|loosestones)-%s\b' % rock_re(rocks))
    out = []
    try:
        import village
        b = board or village.load(data)
        for k, lst in ((village._place(b, vid) or {}).get('finds') or {}).items():
            m = find.match(k)
            if m:
                kind = {'rock': 'rock', 'buried rock': 'buried', 'stones': 'stones'}[m.group(1)]
                out += [dict(kind=kind, rock=m.group(2), pos=f['pos'], src='разведка ' + str(f.get('by') or ''))
                        for f in lst if len(f.get('pos') or []) == 3]
    except Exception:           # noqa: BLE001
        pass
    try:
        rows = jsonio.read(os.path.join(data, 'claudebots', 'sights.json'), {}, kind=dict).get('rows') or []
        out += [dict(kind=r['kind'], rock=r['what'], pos=r['pos'], src='видел ' + str(r.get('by') or ''))
                for r in rows if r.get('what') in rocks and r.get('kind') in ('rock', 'stones') and len(r.get('pos') or []) == 3]
    except (KeyError, TypeError):
        pass
    try:
        import poimemory
        for r in poimemory.load(data):
            m = code.match(str(r.get('code') or '').split(':')[-1])
            if m:
                out.append(dict(kind='stones' if m.group(1) == 'loosestones' else 'rock', rock=m.group(2), pos=r['pos'],
                                src='где ' + str(r.get('bot') or '')))
    except Exception:           # noqa: BLE001
        pass
    if center:
        c = [center[0], center[-1]]
        out = [p for p in out if math.dist([p['pos'][0], p['pos'][-1]], c) <= FAR]
        out.sort(key=lambda p: math.dist([p['pos'][0], p['pos'][-1]], c))
    seen, uniq = set(), []
    for p in out:
        k = (p['kind'], p['rock'], int(p['pos'][0]) // 8, int(p['pos'][-1]) // 8)
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def quern_rock(data, bot, inv=None, stored=None):
    """Which quern to make: of the rock whose whole blocks there are most of already (bag and stores), else of the rock
    of the nearest bare outcrop the village knows (then one under the soil); None — no knowledge (granite then)."""
    have = {r: (inv or {}).get('rock-' + r, 0) + (stored or {}).get('rock-' + r, 0) for r in QUERN_ROCKS}
    if max(have.values()) > 0:
        return max(QUERN_ROCKS, key=lambda r: have[r])
    try:
        import village
        b = village.load(data)
        vid = village.place_of(b, int(bot))
        center = (village.village_of(b, vid) or {}).get('center') if vid is not None else None
        known = places(data, vid, center, b, QUERN_ROCKS) if vid is not None else []
    except Exception:           # noqa: BLE001
        return None
    best = next((p for p in known if p['kind'] == 'rock'), None) or next(iter(known), None)
    return best['rock'] if best else None


def describe(data, vid, center):
    """One line for the agents and the panel: the open searches, what is known."""
    os_ = orders(data, vid)
    parts = []
    for o in os_[:2]:
        k = KINDS.get(o.get('what', 'limestone'), KINDS['limestone'])
        parts.append('ищем %s для %s (%s ×%d)' % (k['label'], o.get('name'), o.get('why') or '', o.get('n', 0)))
    known = places(data, vid, center) + places(data, vid, center, rocks=QUERN_ROCKS)
    if known:
        parts.append('известно: ' + '; '.join('%s %s %d %d %d (%s)' % (RU.get(p['rock'], p['rock']), {'stones': 'камни на земле',
                     'rock': 'голая порода', 'buried': 'порода под почвой'}[p['kind']], *p['pos'][:3], p['src']) for p in known[:6]))
    return ', '.join(parts)


# ---- the common work: one resident at a time gathers or looks ----

def spot(o, center):
    """The next scout spot of an order not yet looked at (index, x, z), or None."""
    looked = set(o.get('looked') or [])
    for i in range(len(RINGS) * 8):
        if i in looked:
            continue
        ring, k = RINGS[i // 8], i % 8
        a = math.radians(45 * k + (22.5 if ring == 180 else 0))
        return i, int(center[0] + ring * math.cos(a)), int(center[-1] + ring * math.sin(a))
    return None


def record_seen(data, vid, text, by, rocks=ROCKS):
    """The lines of `где …` (N) rock-limestone — x y z, d м) and a survey's «nearest: rock limestone x y z, …» on the
    board's finds; how many of these rocks."""
    import village
    code = re.compile(r'^(rock|loosestones)-%s\b' % rock_re(rocks))
    find = re.compile(r'^(rock|buried rock|stones) %s$' % rock_re(rocks))
    finds = []
    for m in re.finditer(r'\) ((?:rock|loosestones)-[\w-]+) — (-?\d+) (-?\d+) (-?\d+)', text or ''):
        mm = code.match(m.group(1))
        if mm:
            finds.append(('%s %s' % ('stones' if mm.group(1) == 'loosestones' else 'rock', mm.group(2)),
                          [int(m.group(2)), int(m.group(3)), int(m.group(4))]))
    near = re.search(r'nearest: (.*)$', text or '')
    for part in (near.group(1).split(', ') if near else []):
        mm = re.match(r'(.+?) (-?\d+) (-?\d+) (-?\d+)$', part.strip())
        if mm:
            finds.append((mm.group(1), [int(mm.group(2)), int(mm.group(3)), int(mm.group(4))]))
    if not finds:
        return 0
    village.add_finds(data, vid, finds, by)
    return sum(1 for k, _ in finds if find.match(k))


def quarry_box(pos):
    """A small quarry round a cell of bare rock seen (an outcrop's top, a cliff's face): 5×4×5 from a layer over it two
    down — its inner blocks come whole (wholerock.order; the macro digs only the rock in it)."""
    x, y, z = (int(v) for v in pos[:3])
    return [x - 2, y - 2, z - 2, x + 2, y + 1, z + 2]


def gather(ctx, o, p, n):
    """The order of the mod's gathering at a known place: argv, or None (not gatherable by this resident)."""
    x, y, z = (int(v) for v in p['pos'][:3])
    if o.get('what', 'limestone') == 'quern':
        if p['kind'] == 'rock' and ctx.has('pickaxe'):
            return ['rockblock', '%d,%d,%d,%d,%d,%d' % tuple(quarry_box(p['pos']))]
        return None
    if p['kind'] == 'stones':
        return ['stones', 'what=' + p['rock'], 'x=%d' % x, 'z=%d' % z, 'r=16', 'n=%d' % n]
    if p['kind'] == 'rock' and ctx.has('pickaxe'):
        # A rock block breaks into 2-3 stones (the game's drop): half as many blocks.
        return ['mine', 'what=rock-' + p['rock'], 'x=%d' % x, 'y=%d' % y, 'z=%d' % z, 'ymin=%d' % (y - 2),
                'ymax=%d' % (y + 2), 'r=6', 'n=%d' % max(2, n // 2)]
    return None


LOOK_BY = 20 * 60              # the one who got to a spot looks round there; the others leave the spot this long


def deeds(ctx, rt):
    """The village's searches (a chain short of lime or of whole rock opened them): the nearest known place gathered,
    else a spot farther out looked at — one resident at a time (claim), as a turn of the common work."""
    if getattr(ctx, 'vid', None) is None or not free_for_it(ctx, rt):
        return
    try:
        os_ = orders(ctx.data, ctx.vid)
    except Exception:           # noqa: BLE001
        return
    c = ctx.center() if os_ else None
    if not c:
        return
    for o in os_:
        d = order_deed(ctx, o, c)
        if d is not None:
            yield turn(d)
            return


def free_for_it(ctx, rt):
    """Not a search now (19.10 16:57 e369, Смоляной Бор at 27–36 % satiety: Вышата, the master, walked 180 blocks out
    with 20 nuggets, the crucible and the tool molds while the molds stood by the fire for the cast): not while the
    place's food is under the alarm (food_watch's board line, fresh), nor for one whose own cast waits by the fire."""
    import foodbudget
    rec = ctx.done('food-budget') if hasattr(ctx, 'done') else None
    if isinstance(rec, dict) and time.time() - float(rec.get('at') or 0) < 3600 \
            and float(rec.get('days') if rec.get('days') is not None else 99) < foodbudget.ALARM_DAYS:
        return False
    if hasattr(rt, 'flag') and (rt.flag('smelt-active') or rt.flag('molds')):
        return False
    # Nor the village's builder while an urgent project of the board waits for him (12.11 «Проба» e16: Ярополк walked the
    # rings 120–240 m for Лука's limestone, spot after spot, while the elder's «Огород с плетнём», prio 1, waited):
    # another resident takes the search's turn.
    if hasattr(ctx, 'who') and ctx.who('C') == getattr(ctx, 'id', None) and isinstance(getattr(ctx, 'view', None), dict):
        if any(int(p.get('prio', 3)) <= 1 and p.get('state') not in ('done', 'dropped') and not p.get('road')
               and p.get('builder') in (None, ctx.id) for p in ctx.view.get('projects') or []):
            return False
    return True


def turn(d):
    """The search is the village's common work (routine.common): its end, well or not, is the resident's turn done, as
    routine.cdeed's. Not counted before (e369), it came first at every tick, ahead of the role's work, for as long as
    spots were left. A scout that got there is not the end: its look round follows in the same turn."""
    def ends(f, scout_done=False):
        def ended(r, c, msg):
            if not scout_done and hasattr(r, 'set_flag'):
                r.set_flag('common-at', time.time())
            if f:
                f(r, c, msg)
        return ended
    d.done = ends(d.done, scout_done=d.key.endswith('-scout'))
    d.fail = ends(d.fail)
    return d


def order_deed(ctx, o, c):
    import routine
    import village
    what = o.get('what', 'limestone')
    k = KINDS[what]
    tag = k['key']
    now = time.time()
    asker = int(o['for'])
    who = o.get('name') or ctx.name(asker)
    spent = o.get('spent') or {}
    for p in places(ctx.data, ctx.vid, c, getattr(ctx, 'board', None), k['rocks']):
        pk = key(p['pos'])
        if now - float(spent.get(pk, 0)) < SPENT:
            continue
        argv = gather(ctx, o, p, max(4, min(16, int(o.get('n') or 4))))
        if not argv:
            continue
        x, z = int(p['pos'][0]), int(p['pos'][-1])

        def got(r, c2, msg, p=p, o=o, pk=pk, what=what):
            code = ('rock-' if what == 'quern' else 'stone-') + p['rock']
            have = c2.count(r'^' + re.escape(code) + '$')
            if not have:
                _order_set(c2.data, o['id'], spent={pk: time.time()})
                return
            village.diary_add(c2.data, c2.id, 'добыл %s ×%d у %d %d для %s (%s)' % (RU.get(p['rock'], p['rock']), have, p['pos'][0],
                                                                               p['pos'][-1], o.get('name'), KINDS[what]['label']))
            if c2.id != int(o['for']) and (what == 'quern' or code != 'stone-limestone'):
                # Given to the one who asked (routine.gives by the want): chalk or marble grinds into the same lime; a
                # quern of any of its rocks does.
                village.post_want(c2.data, int(o['for']), o.get('name') or str(o['for']), code, int(o.get('n') or have),
                                  '%s для дела «%s»' % (KINDS[what]['label'], o.get('why') or 'кожа'))

        how = {'stones': 'собрать камни', 'rock': 'наломать цельных глыб' if what == 'quern' else 'наколоть киркой'}[p['kind']]
        return routine.Deed('%s-gather' % tag, '%s для %s: %s у %d %d' % (RU.get(p['rock'], p['rock']), who, how, x, z), argv,
                            claim=True, quiet=True, done=got,
                            fail=lambda r, c2, msg, o=o, pk=pk: _order_set(c2.data, o['id'], spent={pk: time.time()}))
    # Nothing known that can be gathered: farther out to look.
    s = spot(o, c)
    if s is None:
        if now - float(o.get('allLooked') or now) > AGAIN:
            _order_set(ctx.data, o['id'], looked=[], allLooked=None)
        elif not o.get('allLooked'):
            _order_set(ctx.data, o['id'], allLooked=round(now))
        return None
    i, x, z = s
    where = '%d блоков на %s' % (RINGS[i // 8], DIRS[i % 8])
    if o.get('lookAt') == i:
        if o.get('lookBy') not in (None, ctx.id) and now - float(o.get('lookByAt') or 0) < LOOK_BY:
            return None                 # the one standing there looks round, not one from the village (e369)

        def looked(r, c2, msg, i=i, o=o):
            n = record_seen(c2.data, c2.vid, msg, c2.name(c2.id), KINDS[o.get('what', 'limestone')]['rocks'])
            _order_set(c2.data, o['id'], looked=[i], lookAt=None)
            if n:
                village.diary_add(c2.data, c2.id, 'нашёл %s (%s) для %s' % (k['label'], where, o.get('name')))
        return routine.Deed('%s-look' % tag, 'поиск: %s для %s, осмотреться (%s)' % (k['label'], who, where), list(k['look']),
                            claim=True, quiet=True, done=looked, fail=looked)

    def arrived(r, c2, msg, i=i, o=o):
        record_seen(c2.data, c2.vid, msg, c2.name(c2.id), KINDS[o.get('what', 'limestone')]['rocks'])
        _order_set(c2.data, o['id'], lookAt=i, lookBy=c2.id, lookByAt=round(time.time()))

    def missed(r, c2, msg, i=i, o=o):
        # No way there: that spot is done with. Anything else (19.10 live: ctl broke off while files changed under a
        # deploy, and 18 spots of Смоляной Бор were taken for looked at): tried again later (the routine sets a deed
        # failing on aside by itself).
        if UNREACHABLE.search(msg or ''):
            _order_set(c2.data, o['id'], looked=[i], lookAt=None)

    return routine.Deed('%s-scout' % tag, 'поиск: %s для %s, %s' % (k['label'], who, where), ['scout', '%d,%d' % (x, z)],
                        ok=r'around -?\d+', claim=True, quiet=True, done=arrived, fail=missed)
