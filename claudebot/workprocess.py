"""The steps of a chain that are not the crafting grid (15.10: «логику проходки по всей цепочке: ковка + крафт +
отмачивание если нужно; все крафтовые цепочки должны поддерживаться»).

The catalogue (src/WorkRecipeCatalog.cs) names each recipe's kind; workgraph plans them all the same way, and here a
ready action of another kind becomes one step of the common plan (workplan_runtime), with the mod's own orders:

  smith  — one piece on the anvil from its ingots: `smith what=ingot-iron recipe=rod-iron` (the forge and the anvil are
           found by the order itself; the hammer and the tongs it fetches).
  ground — a thing laid on the ground and worked with a tool: `groundwork what==hide-soaked-large` (a knife).
  barrel — a mix in a barrel: the solids put into a barrel that holds the liquid (or water poured from a bucket into an
           empty one), sealed; then waited for (the barrel's hours, game time), then the solid taken out — a liquid that
           comes of it stays in its barrel, where the next recipe uses it (weak tannin → strong tannin → leather).

The barrels come from the census (stores.json objects: sealed, liquid, litres, contents); what this plan sealed is
remembered in the plan (plan['barrels']: pos → output, recipe, when), so a sealed barrel is waited for, not filled again.

15.10, the rest of the chains (the player: «все крафтовые цепочки»):
  cast     — nuggets melted in a crucible and poured into a mold: `smelt metal=copper mold=toolmold-*-fired-pickaxe
             take=true` (the mod sets the mold by the fire itself, Smelting.cs) or `molds=[[x,y,z]]` for an empty one standing;
             a cast still cooling when the smelt gave up waiting is remembered (plan['casts']) and taken out later (`casts`).
  kiln     — raw clay fired in a pit kiln: `kiln what==bowl-blue-raw fuel=firewood` (at the village's kiln place), then
             waited for (the census: the pitkiln turns into a pile of fired pieces) and taken out (`kiln take=true at=`);
             a kiln gone out in the rain is lit again (`kiln at=`). plan['kilns']: pos → output, n, raw, when.
  clayform — `form what=bowl-blue-raw qty=1 clay=blue n=`; knap — `knap what=knifeblade-flint stone=flint n=`.
  cook / grind / dough / bake — `roast`, `grind`, `dough`, `bake` what==input n= (the quern and the oven by the census).
"""
import math
import os
import re
import time

import jsonio

WATER = 'waterportion'
BUCKET = 'woodbucket'
POS = r'(-?\d+) (-?\d+) (-?\d+)'
WET = re.compile(r'rain|snow|sky clears|went out right away')


def key(pos):
    return '%d,%d,%d' % tuple(int(v) for v in pos[:3])


def area_of(data, bot):
    """The census area of the bot's place: «village-N» for a resident of a village, else «base»."""
    try:
        import village
        m = (village.load(data).get('members') or {}).get(str(bot)) or {}
        return ('village-%s' % m['village']) if m.get('village') is not None else 'base'
    except Exception:       # noqa: BLE001
        return 'base'


def barrels(data, area):
    """The barrels of the place (census objects): pos, sealed, liquid, litres, solid (slot 0) and its count."""
    import stocks
    out = []
    for a in stocks.census(data).get('areas') or []:
        if a.get('key') != area:
            continue
        for o in a.get('objects') or []:
            if not str(o.get('block') or '').startswith('barrel') or not o.get('pos'):
                continue
            solid = next((c for c in o.get('contents') or [] if c.get('slot') == 0), None)
            out.append(dict(pos=list(o['pos'][:3]), sealed=bool(o.get('sealed')), liquid=o.get('liquid') or None,
                            litres=float(o.get('litres') or 0), solid=(solid or {}).get('code'), solidN=int((solid or {}).get('n') or 0),
                            capacity=float(o.get('capacityLitres') or 50), seen=round(float(o.get('seen') or a.get('t') or 0), 1)))
    return out


def overlay(found, plan):
    """The census sees a barrel once a minute: one this plan sealed after its last look is sealed (15.10 the bench: the
    same barrel was filled twice within ten seconds — the census still showed it open); one it set up after that look
    stands there (fresh: not a second one set up for the same need, and not filled before the census has seen what is in
    it — 19.10 a barrel from the store came with 50 L of water, and the bucket's 10 L would not go in)."""
    mine = plan.get('barrels') or {}
    for b in found:
        rec = mine.get(key(b['pos']))
        if rec and float(rec.get('at') or 0) > float(b.get('seen') or 0):
            b['sealed'] = bool(rec.get('hours')) or b['sealed']
    have = {key(b['pos']) for b in found}
    for k, at in list((plan.get('barrelsSet') or {}).items()):
        if k in have or time.time() - float(at) > 600:
            if time.time() - float(at) > 600:
                plan['barrelsSet'].pop(k)
            continue
        found.append(dict(pos=[int(v) for v in k.split(',')], sealed=False, liquid=None, litres=0.0, solid=None, solidN=0,
                          capacity=50.0, seen=float(at), fresh=True))
    return found


def stations_set(plan, rows):
    """A quern this plan set up after the census's last look: in the rows as standing (10 minutes at most)."""
    for k, rec in list((plan.get('stationsSet') or {}).items()):
        pos = [int(v) for v in k.split(',')]
        if object_at(rows, pos) or time.time() - float(rec.get('at') or 0) > 600:
            plan['stationsSet'].pop(k)
            continue
        rows.append(dict(pos=pos, block=rec.get('block') or 'quern', kind='work', seen=float(rec.get('at') or 0), planned=True))
    return rows


def census_now(data):
    """A look of the stores' census asked for now (the mod's claudebots/census-now, within 5 s) — a barrel just set up or
    filled is seen at once, not at the next minute's look."""
    try:
        import os
        with open(os.path.join(data, 'claudebots', 'census-now'), 'w', encoding='utf-8') as f:
            f.write(str(time.time()))
    except OSError:
        pass


def barrel_at(data, bot, pos):
    """The census row of the barrel at pos (with when it was seen), or None."""
    import stocks
    want = list(pos[:3])
    for a in stocks.census(data).get('areas') or []:
        for o in a.get('objects') or []:
            if list(o.get('pos') or [])[:3] == want and str(o.get('block') or '').startswith('barrel'):
                solid = next((c for c in o.get('contents') or [] if c.get('slot') == 0), None)
                return dict(pos=want, sealed=bool(o.get('sealed')), liquid=o.get('liquid') or None,
                            litres=float(o.get('litres') or 0), solid=(solid or {}).get('code'),
                            solidN=int((solid or {}).get('n') or 0), seen=float(o.get('seen') or a.get('t') or 0))
    return None


def objects(data, area):
    """The census objects of the place (stores.json): [{pos, block, kind, seen, contents, mold, lit…}], and when it was seen."""
    import stocks
    for a in stocks.census(data).get('areas') or []:
        if a.get('key') == area:
            seen = float(a.get('t') or 0)
            rows = [dict(o, seen=float(o.get('seen') or seen)) for o in a.get('objects') or [] if o.get('pos')]
            return rows, seen
    return [], 0.0


# What a kind of work needs standing in the place (each group: any of these blocks): without it the planner takes another way.
STATIONS = dict(smith=[('anvil',), ('forge',)], grind=[('quern',)], bake=[('clayoven', 'oven')])
STATIONS.update(press=[('fruitpress',)],pulverize=[('pulverizerframe',)],distill=[('verticalboiler',),('condenser',)],
                cement=[('stonecoffinsection',)],coke=[('cokeovendoor',)],helve=[('helvehammerbase',),('forge',)],
                bloomery=[('bloomery','bloomerybase')],curds=[('barrel',),('table',)],ripen=[('shelf',)],
                meal=[('firepit',)],pie=[('table',),('clayoven','oven')])


def stored_liquids(rows):
    """Liquid in carried-type vessels inside storage, excluding barrel contents
    already counted by Planner.barrels and active machine inputs."""
    out=[]
    for o in rows:
        if o.get('kind') not in ('storage','vessel','display') or block_of(o)=='barrel':
            continue
        for v in ([o] if o.get('liquid') else (o.get('contents') or [])):
            code=str(v.get('liquid') or '').split(':')[-1]
            if code and v.get('litres',0)>0:
                out.append(dict(code=code,n=float(v['litres'])*max(1,v.get('n',1))))
    return out


def lacking(rows):
    """The kinds of work whose station the place has none of (by the census objects)."""
    have = {block_of(o).split('-')[0] for o in rows}
    return {k for k, groups in STATIONS.items() if not all(any(b in have for b in g) for g in groups)}


STATION_LABELS = {'groundstorage': 'groundstorage — угольная яма: поленница firewood по 32 вне запаса деревни (своей поленницы '
                  'деревни и штабеля яма не берёт); место и яму ставит `хочу уголь N да` (help угольная-яма), а `рабместо` '
                  'угольной ямы не записывает',
                  'table': 'Стол для формирования пирога', 'clayoven': 'Глиняная печь',
                  'anvil': 'Наковальня', 'forge': 'Горн', 'quern': 'Жернова'}
STATION_ICONS = {'table': 'table-normal', 'clayoven': 'clayoven-north'}


def station_requirements(kind, rows):
    result = []
    for group in STATIONS.get(kind, ()):
        found = [o for o in rows if block_of(o).split('-')[0] in group]
        usable = [o for o in found if kind != 'pie' or group != ('table',) or o.get('worktop', 'air') == 'air']
        key = group[0]
        result.append(dict(code=STATION_ICONS.get(key, key), name=STATION_LABELS.get(key, key),
                           present=bool(found), available=bool(usable), positions=[o['pos'] for o in usable]))
    return result


def station_signature(rows):
    prefixes = {p for groups in STATIONS.values() for group in groups for p in group}
    return sorted((block_of(o), tuple(o['pos']), o.get('worktop', 'air')) for o in rows if block_of(o).split('-')[0] in prefixes)


def unavailable_recipes(recipes, rows):
    """Prefer equipped alternatives, but never erase the sole manufacturing path.

    Missing installed equipment is a wait condition, not a missing recipe/item.
    """
    import workgraph
    missing = lacking(rows) if rows else set()
    equipped = {r['output'] for r in recipes if workgraph.kind(r) not in missing}
    return [r['id'] for r in recipes if workgraph.kind(r) in missing and r['output'] in equipped]


def object_at(rows, pos):
    want = list(pos[:3])
    return next((o for o in rows if list(o['pos'][:3]) == want), None)


def block_of(o):
    return str((o or {}).get('block') or '').split(':')[-1]


def mold_empty(o):
    sides = o.get('mold') or []
    return bool(sides) and all(not s.get('metal') and not s.get('units') and not s.get('broken') for s in sides)


def pending(plan, found, rows=(), seen=0.0):
    """What this plan's sealed barrels, burning kilns and cooling casts will give: [{output, n, pos}] (counted by the
    planner, not usable yet)."""
    out = []
    by = {key(b['pos']): b for b in found}
    for k, rec in (plan.get('barrels') or {}).items():
        b = by.get(k)
        if b and b['sealed']:
            out.append(dict(output=rec['output'], n=rec['n'], pos=b['pos'], liquid=rec.get('liquid'), at=rec.get('at', 0)))
    for k, rec in (plan.get('kilns') or {}).items():
        o = object_at(rows, [int(v) for v in k.split(',')])
        # Burning (or out in the rain, or not seen since): what it fires is coming.
        if (o and block_of(o).startswith('pitkiln')) or (not o and seen <= rec.get('at', 0)) or (o and o['seen'] <= rec.get('at', 0)):
            out.append(dict(output=rec['output'], n=rec['n'], pos=[int(v) for v in k.split(',')], kiln=True, at=rec.get('at', 0),
                            lit=bool(o and o.get('lit')), seen=(o or {}).get('seen', 0)))
    for k, rec in (plan.get('casts') or {}).items():
        o = object_at(rows, [int(v) for v in k.split(',')])
        sides = (o or {}).get('mold') or []
        if not o or o['seen'] <= rec.get('at', 0) or any(s.get('metal') and not s.get('hard') for s in sides):
            out.append(dict(output=rec['output'], n=rec['n'], pos=[int(v) for v in k.split(',')], cast=True, at=rec.get('at', 0)))
    return out


def sources(plan, rows):
    """What lies done in the world for this plan to take: the pieces a kiln of it fired (a pile in the pit), the casts hard
    in its molds — [{code, n, pos, order}]; the planner counts them, a step's preparation takes them (fetch)."""
    out = []
    for k, rec in (plan.get('kilns') or {}).items():
        o = object_at(rows, [int(v) for v in k.split(',')])
        if o and not block_of(o).startswith('pitkiln') and o['seen'] > rec.get('at', 0):
            for c in o.get('contents') or []:
                code = str(c.get('code') or '').split(':')[-1]
                if code and c.get('n'):
                    out.append(dict(code=code, n=int(c['n']), pos=o['pos'][:3], order=dict(do='kiln', take=True, at=o['pos'][:3])))
    for k, rec in (plan.get('casts') or {}).items():
        o = object_at(rows, [int(v) for v in k.split(',')])
        if o and o['seen'] > rec.get('at', 0) and any(s.get('metal') and s.get('hard') for s in o.get('mold') or []):
            out.append(dict(code=rec['output'], n=rec['n'], pos=o['pos'][:3], order=dict(do='casts', molds=[o['pos'][:3]], wait=120)))
    return out


def placed(rows, book=()):
    """Empty molds standing in the place: tools the planner may count (the smelt pours into them where they stand)."""
    return [block_of(o) for o in rows if block_of(o).startswith(('toolmold-', 'ingotmold-')) and mold_empty(o)]


def tidy(plan, rows, seen):
    """Forget what was taken: a kiln's pile gone (or holding none of its output any more), a mold empty again."""
    for k, rec in list((plan.get('kilns') or {}).items()):
        o = object_at(rows, [int(v) for v in k.split(',')])
        if seen > rec.get('at', 0) + 60 and (not o or (not block_of(o).startswith('pitkiln') and o['seen'] > rec.get('at', 0)
                                                        and not any(str(c.get('code') or '').endswith(rec['output']) for c in o.get('contents') or []))):
            plan['kilns'].pop(k)
    for k, rec in list((plan.get('casts') or {}).items()):
        o = object_at(rows, [int(v) for v in k.split(',')])
        if seen > rec.get('at', 0) + 60 and (not o or (o['seen'] > rec.get('at', 0) and not any(s.get('metal') for s in o.get('mold') or []))):
            plan['casts'].pop(k)


def fetch(plan, rows, item, missing, matches):
    """An order taking an item a kiln or a mold of this plan holds done (prepare's last resort before asking), or None."""
    for s in sources(plan, rows):
        if matches(s['code'], item):
            return dict(s['order']), min(missing, s['n'])
    for o in rows:
        if o.get('sealed') or (o.get('kind') and o.get('kind') not in ('storage','vessel','display')):
            continue
        liquids = [o] + list(o.get('contents') or [])
        for vessel in liquids:
            code = str(vessel.get('liquid') or '').split(':')[-1]
            litres = float(vessel.get('litres') or 0)
            if code and litres > 0 and matches(code, item):
                return dict(do='liquidtake', pos=o['pos'], what=code, litres=min(missing, litres, 10)), min(missing, litres, 10)
    return None, 0


def remember(plan, step, end, now):
    """After a kiln or cast order, whatever its end: where the kiln burns (or its pieces wait in the pit unlit), which molds
    hold metal still cooling."""
    msg = str((end or {}).get('msg') or '')
    f = step.get('firing')
    if f:
        # Lit («the kiln at x y z burns»), or its pieces left in the pit unlit (no fuel, rain) — not «could not dig the pit
        # at» (15.10 the bench: a pit never dug was taken for a kiln, and the chain waited for it).
        m = re.search(r'the kiln at %s (?:burns|waits unlit|went out|is built)|the pieces lie in the pit at %s' % (POS, POS), msg)
        if not m and (end or {}).get('state') == 'failed' and not WET.search(msg):
            # Not the weather: this place will not do for a pit; the next one of the village's.
            go = next((s for s in (step.get('order') or {}).get('steps') or [] if s.get('do') == 'goto'), None)
            if go:
                plan.setdefault('kilnFailed', {})['%d,%d' % (go['x'], go['z'])] = now
        if m:
            pos = [int(v) for v in m.groups() if v is not None][:3]
            n = f['n']
            mm = re.search(re.escape(f['raw']) + r' x(\d+)', msg)
            if mm:
                n = int(mm.group(1)) * f.get('each', 1)
            plan.setdefault('kilns', {})[key(pos)] = dict(output=f['output'], n=n, raw=f['raw'], each=f.get('each', 1), at=now)
    c = step.get('casting')
    if c:
        m = re.search(r'cooling at ([-\d ;]+)', msg)
        if m:
            for part in m.group(1).split(';'):
                v = part.split()
                if len(v) == 3:
                    plan.setdefault('casts', {})[key([int(x) for x in v])] = dict(output=c['output'], n=c['n'], at=now)


def label_of(code):
    return code


def step(action, inventory, world):
    """A step for a ready action of a kind other than the grid, or None when it cannot start now (no barrel for it)."""
    recipe = action['recipe']
    kind = recipe.get('kind')
    import production
    if kind in production.NAMES:
        return production.step(recipe, inventory, world)
    lack = [s for s in station_requirements(kind, world.get('objects', [])) if not s['available']]
    missing = [s['name'] for s in lack]
    if world.get('objects') and missing:
        # needStation: what is missing by its code — the chain sets up a quern itself (workgraph_runtime.supply).
        return dict(label='Нужно рабочее место: '+', '.join(missing), why='station', graphLeaf=True,
                    needStation=[s['code'] for s in lack],
                    proof=dict(kind='inventory', item='='+recipe['output'], target=inventory.get(recipe['output'],0)+recipe['quantity']))
    if kind == 'smith':
        return smith_step(recipe, inventory, action, world)
    if kind == 'ground':
        return ground_step(recipe, action, inventory)
    if kind == 'barrel':
        return barrel_step(recipe, action, inventory, world)
    if kind == 'cast':
        return cast_step(recipe, action, inventory, world)
    if kind == 'kiln':
        return kiln_step(recipe, action, inventory, world)
    if kind == 'clayform':
        return form_step(recipe, action, inventory, world)
    if kind == 'knap':
        return knap_step(recipe, action, inventory, world)
    if kind in VERBS:
        return kitchen_step(recipe, action, inventory, world)
    return None


def most(options, inventory, world, tool=False):
    """Prefer a carried tool; otherwise choose the largest interchangeable stock."""
    stored = world.get('stored') or {}
    return max(options, key=lambda c: (bool(tool and inventory.get(c, 0)>0), inventory.get(c, 0) + stored.get(c, 0), c == options[0]))


def exact(options):
    return '|'.join('=' + c for c in options)


def lots(need, batches):
    """How much of a need so many batches take (a kiln's grass serves its 4 bowls: every; the fire's first logs: extra)."""
    return need['n'] * (math.ceil(batches / need['every']) if need.get('every') else batches) + need.get('extra', 0)


# A crucible's batch, in ingots: 4 slots of 128 nuggets, 500 by the mod (Smelting.cs) — 25 ingots of 20.
CRUCIBLE_INGOTS = 25


def cast_parts(recipe):
    """A cast recipe's needs by role: (metals, mold, crucible, fuel, tongs or None). The catalogue lists them metals, mold,
    crucible, fuel (WorkRecipeCatalog.cs); the planner adds the tongs as a tool after them (workgraph.Planner, e180)."""
    import workgraph
    tongs = next((n for n in recipe['needs'] if workgraph.is_tongs_need(n)), None)
    *metals, mold, crucible, fuel = [n for n in recipe['needs'] if n is not tongs]
    return metals, mold, crucible, fuel, tongs


def cast_step(recipe, action, inventory, world):
    out, q = recipe['output'], int(recipe['quantity'])
    metals, mold, crucible, fuel, tongs = cast_parts(recipe)
    rows = world.get('objects') or []
    busy = set((world.get('plan') or {}).get('casts') or {})
    standing = [o for o in rows if block_of(o) in mold['options'] and mold_empty(o) and key(o['pos']) not in busy]
    # Ingots: every ingot the metal at hand makes now (the planner's ready batches), up to a crucible, melted at once and
    # poured over all the empty molds by the fire, the rest as the casts come out (22.10: Михаил smelted 40
    # nuggets at a time into one pair of molds of the four, «можно расплавить с запасом и разливать жидкое серебро по
    # формам, когда первая партия остынет»). A tool head stays one cast at a time.
    ingots = all(str(c).startswith('ingotmold-') for c in mold['options'])
    k = max(1, min(CRUCIBLE_INGOTS, int(action.get('n') or q) // q)) if ingots else 1
    order = dict(do='smelt', metal=recipe['metal'], take=True)
    needs = [dict(item=exact(m['options']), n=int(m['n']) * k) for m in metals]
    needs.append(dict(item=exact(crucible['options']), n=1))
    needs.append(dict(item='=' + most(fuel['options'], inventory, world), n=int(fuel['n'])))
    if tongs:
        needs.append(dict(item=exact(tongs['options']), n=1))
    if k > 1:
        order['nuggets'] = int(sum(m['n'] for m in metals)) * k
    if standing:
        here = world.get('pos') or [0, 0, 0]
        o = min(standing, key=lambda o: math.dist(o['pos'][:3], here[:3]))
        near = [s for s in standing if math.dist(s['pos'][:3], o['pos'][:3]) <= 6] if ingots else [o]
        order['molds'] = [s['pos'][:3] for s in sorted(near, key=lambda s: math.dist(s['pos'][:3], here[:3]))]
    else:
        order['mold'] = recipe['mold']
        needs.append(dict(item=exact(mold['options']), n=1))
    return dict(label='отлить %s ×%d (%s в форме %s)' % (out, q * k, recipe['metal'], recipe['mold']), order=order,
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + q * k),
                needs=needs, resume=True, replan=True, retryEvery=300, recipe=recipe['id'], graphLeaf=True,
                casting=dict(output=out, n=q * k))


HAMMERS = '|'.join('=hammer-' + m for m in ('copper', 'tinbronze', 'bismuthbronze', 'blackbronze', 'gold', 'silver', 'iron',
                                            'meteoriciron', 'steel'))


def ore_of(nugget):
    """The ore chunks a hammer crushes into this nugget (the game's grid recipes, nuggets.json): every grade, every rock —
    ore-rich-quartz_nativesilver-shale and ore-poor-galena_nativesilver-granite give nugget-nativesilver."""
    return re.compile(r'^(?:crystalized)?ore-(?:poor|medium|rich|bountiful)-(?:[a-z]+_)?%s-' % re.escape(nugget[len('nugget-'):]))


def crush_step(result, inventory):
    """All the ore of a metal the chain wants, in the bag, crushed first (`craft what=nugget-…` with no n: every chunk),
    so the smelt counts every nugget (22.10 the player gave Михаил silver ore of every grade; he crushed it bit by bit,
    smelting as soon as two ingots' worth was there). None when there is none."""
    wanted = []
    for a in result.get('ready') or []:
        if kind_of(a.get('recipe') or {}) == 'cast':
            for m in cast_parts(a['recipe'])[0]:
                wanted += m['options']
    for m in result.get('missing') or []:
        wanted += m.get('options') or []
    for code in dict.fromkeys(c for c in wanted if str(c).startswith('nugget-')):
        rx = ore_of(code)
        chunks = sum(n for c, n in inventory.items() if rx.match(c) and n > 0)
        if chunks:
            return dict(label='раздробить всю руду в %s: кусков %d' % (code, chunks), order=dict(do='craft', what=code),
                        proof=dict(kind='noore', item='=' + code, rx=rx.pattern), needs=[dict(item=HAMMERS, n=1)],
                        graphLeaf=True)
    return None


def kind_of(recipe):
    import workgraph
    return workgraph.kind(recipe)


def kiln_step(recipe, action, inventory, world):
    out, q = recipe['output'], int(recipe['quantity'])
    raw_need, *mats = recipe['needs']
    raw, each = raw_need['options'][0], int(raw_need['n'])
    pieces = max(1, min(int(recipe.get('cap') or 1), math.ceil(action['n'] / q)))
    needs = [dict(item='=' + raw, n=pieces * each)]
    order = dict(do='kiln', what='=' + raw)
    stored = world.get('stored') or {}
    for m in mats:
        code = m['options'][0]
        if m.get('tool'):
            code = most(m['options'], inventory, world, tool=True)
        elif len(m['options']) > 1:
            # One kind of fuel a kiln (the game's rule); firewood first — the charcoal is the smelt's (as the routine).
            enough = [c for c in ('firewood', 'agedfirewood') if c in m['options'] and inventory.get(c, 0) + stored.get(c, 0) >= lots(m, pieces)]
            code = enough[0] if enough else most(m['options'], inventory, world)
            order['fuel'] = code
        needs.append(dict(item='=' + code, n=int(lots(m, pieces))))
    spot = world.get('kilnSpot')
    if spot:
        order = dict(do='seq', label='к месту обжига и печь', steps=[dict(do='goto', x=spot[0], z=spot[-1], near=1.5), order])
    return dict(label='обжечь в ямной печи %s ×%d → %s' % (raw, pieces * each, out), order=order,
                proof=dict(kind='kilnlit'), needs=needs, resume=True, retryEvery=600, recipe=recipe['id'], graphLeaf=True,
                firing=dict(output=out, n=pieces * q, raw=raw, each=q))


def form_step(recipe, action, inventory, world):
    out, q = recipe['output'], int(recipe['quantity'])
    need = recipe['needs'][0]
    clay = most(need['options'], inventory, world)
    rounds = max(1, min(32, math.ceil(action['n'] / q)))
    order = dict(do='form', what=out, qty=q)
    if clay.startswith('clay-'):
        order['clay'] = clay[5:]
    return dict(label='вылепить %s ×%d (%s ×%d)' % (out, rounds * q, clay, need['n'] * rounds), order=order,
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + rounds * q),
                needs=[dict(item='=' + clay, n=int(need['n'] * rounds))], per=q, resume=False, recipe=recipe['id'], graphLeaf=True)


def knap_step(recipe, action, inventory, world):
    out, q = recipe['output'], int(recipe['quantity'])
    need = recipe['needs'][0]
    stone = most(need['options'], inventory, world)
    rounds = max(1, min(16, math.ceil(action['n'] / q)))
    return dict(label='выколоть %s ×%d из %s' % (out, rounds * q, stone), order=dict(do='knap', what=out, stone=stone),
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + rounds * q),
                needs=[dict(item='=' + stone, n=int(need['n'] * rounds))], per=q, resume=False, recipe=recipe['id'], graphLeaf=True)


VERBS = dict(cook=('roast', 'пожарить на костре', None), grind=('grind', 'смолоть на жерновах', 'quern'),
             # (calcine: the same order on charcoal — Calcining.cs; flint for fire clay, 14.11 «Проба»)
             calcine=('roast', 'прокалить на костре с углём', None),
             dough=('dough', 'замесить тесто', None), bake=('bake', 'испечь в глиняной печи', 'oven'))


def kitchen_step(recipe, action, inventory, world):
    verb, ru, station = VERBS[recipe['kind']]
    out, q = recipe['output'], int(recipe['quantity'])
    src, *rest = recipe['needs']
    code, ratio = src['options'][0], int(src['n'])
    batches = max(1, min(64 // max(1, ratio), math.ceil(action['n'] / q)))
    if verb=='dough':batches=min(max(1,32 // max(1,ratio)),batches)  # Native kneading handles at most 32 inputs per order.
    if verb=='bake':batches=min(4,batches)  # One oven load; next load is planned from fresh stock.
    order = dict(do=verb, what='=' + code)
    if recipe['kind'] == 'calcine':
        order['n'] = batches * ratio    # only the batch: without n the order calcines all the flint carried (64), on 4 charcoal
    if station:
        here = world.get('pos') or [0, 0, 0]
        found = [o for o in world.get('objects') or [] if block_of(o).startswith(('quern',) if station == 'quern' else ('clayoven', 'oven'))]
        if found:
            order[station] = min(found, key=lambda o: math.dist(o['pos'][:3], here[:3]))['pos'][:3]
    needs = [dict(item='=' + code, n=batches * ratio)]
    for m in rest:
        if verb=='dough' and m.get('litres'):continue  # Native fills water at the pond; vessel is prepared below.
        needs.append(dict(item='=' + most(m['options'], inventory, world, tool=m.get('tool',False)), n=int(m['n'] if m.get('tool') or m.get('reserve') else lots(m, batches))))
    if verb=='bake':
        order.update(what=code,resume=True)
        needs[0].update(n=ratio,per=True)
        for req in needs[1:]:req['onStart']=True
    return dict(label='%s: %s ×%d → %s ×%d' % (ru, code, batches * ratio, out, batches * q), order=order,
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + batches * q),
                needs=needs, per=q / float(ratio), resume=verb=='bake', recipe=recipe['id'], graphLeaf=True)


FORGE_HOLDS = 4     # the game's forge takes a stack of up to 4 ingots of one kind and heats them together (BlockEntityForge)


def smith_pieces(per, wanted, available):
    """How many pieces of `per` ingots each one smith order makes from one forge load: as many as the forge holds
    (FORGE_HOLDS ingots in all), as are still wanted, and the ingots (bag and stores) allow; at least one."""
    if per < 1 or per > FORGE_HOLDS:
        return 1
    return max(1, min(FORGE_HOLDS // per, wanted, available // per))


def smith_step(recipe, inventory, action=None, world=None):
    need = recipe['needs'][0]
    ingot = max(need['options'], key=lambda c: inventory.get(c, 0))
    out, q = recipe['output'], int(recipe['quantity'])
    per = int(need['n'])
    # The pieces of this order heat together (a player puts the ingots of several pieces into the forge at once): the forge
    # heats a stack of 4 like one ingot, so a piece of 2 ingots takes one heat, and two pieces of 2 take one for both.
    wanted = max(1, math.ceil(int((action or {}).get('n') or q) / float(q)))
    available = inventory.get(ingot, 0) + ((world or {}).get('stored') or {}).get(ingot, 0)
    pieces = smith_pieces(per, wanted, available)
    order = dict(do='smith', what=ingot, recipe=recipe.get('recipe') or out)
    if 1 < per <= FORGE_HOLDS or pieces > 1:
        order['ingots'] = per
    label = 'выковать %s ×%d на наковальне (%s ×%d)' % (out, q * pieces, ingot, per * pieces)
    return dict(label=label, order=order,
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + q * pieces),
                needs=[dict(item='=' + ingot, n=per * pieces)] +
                      [dict(item=exact(q['options']), n=q['n']) for q in recipe['needs'][1:]],
                per=q, batchPieces=pieces,
                resume=False, recipe=recipe['id'], graphLeaf=True)


def ground_step(recipe, action, inventory):
    src = recipe['needs'][0]['options'][0]
    n = max(1, min(16, int(action['n'] / max(1, recipe['quantity']) + .999)))
    tool = recipe.get('tool')
    out = recipe['output']
    return dict(label='обработать на земле %s ×%d (%s)' % (src, n, tool or 'руками'),
                order=dict(do='groundwork', what='=' + src, n=n),
                proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + n * int(recipe['quantity'])),
                needs=[dict(item='=' + src, n=n)], tools=[tool] if tool else [], resume=False,
                recipe=recipe['id'], graphLeaf=True)


def split(recipe):
    """(the liquid need or None, the solid needs)."""
    liquid = next((q for q in recipe['needs'] if q.get('litres')), None)
    return liquid, [q for q in recipe['needs'] if not q.get('litres')]


def barrel_step(recipe, action, inventory, world):
    # A barrel just set up is filled once the census has seen what is in it (overlay: fresh).
    fresh = [b for b in world.get('barrels') or [] if b.get('fresh')]
    found = [b for b in world.get('barrels') or [] if not b.get('fresh')]
    mine = world.get('mine') or {}
    out = recipe['output']
    liquid, solids = split(recipe)
    # Done, waiting to be taken out (a solid in a barrel this plan sealed, or any barrel holding it).
    if not recipe.get('liquid'):
        for b in found:
            if not b['sealed'] and b['solid'] == out and b['solidN'] > 0:
                return dict(label='вынуть %s ×%d из бочки %s' % (out, b['solidN'], key(b['pos'])),
                            order=dict(do='barrel', pos=b['pos'], take=True),
                            proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + b['solidN']),
                            resume=False, barrel=b['pos'], graphLeaf=True)
    per_batch = float(liquid['n']) if liquid else 0
    have_solid = {q['options'][0]: q for q in solids}
    # How many batches the solids allow (as the planner allotted, at most).
    def solid_limit():
        # In the bag, the stores and open barrels (a prepared hide waits in its tannin): the step's preparation fetches it.
        # Liquid-only recipes use portions (often 0.01 L per batch), not
        # inventory stacks. The barrel capacity bounds these further below.
        lim = 64 if solids else 1_000_000
        for q in solids:
            n = sum(inventory.get(c, 0) + world.get('stored', {}).get(c, 0) for c in q['options'])
            n += sum(b['solidN'] for b in found if not b['sealed'] and b['solid'] in q['options'])
            lim = min(lim, n // max(1, int(q['n'])))
        return lim
    wanted = max(1, math.ceil(action['n'] / float(recipe['quantity'])))
    cap = solid_limit()
    if cap <= 0:
        return None
    choice = None
    if liquid:
        codes = liquid['options']
        exact = liquid.get('exact')
        # A barrel holding the liquid, open, nothing else in it (or the same solid).
        for b in sorted(found, key=lambda b: -b['litres']):
            if b['sealed'] or b['liquid'] not in codes or (b['solid'] and b['solid'] not in have_solid):
                continue
            room = int((b['litres'] + 1e-6) / per_batch)
            if room <= 0:
                continue
            if exact:
                if abs(room * per_batch - b['litres']) > .05 or room > cap:
                    continue            # the barrel's whole liquid must go in one ratio (50 L water — 5 logs)
                batches = room
            else:
                batches = min(room, cap, wanted)
            choice = dict(pos=b['pos'], batches=batches, pour=0)
            break
        if choice is None and WATER in codes:
            # An empty barrel and a bucket of water from the pond (ten litres a trip).
            empty = next((b for b in found if not b['sealed'] and not b['liquid'] and not b['solid']), None)
            if empty and per_batch <= 10:
                # Exactly so many litres for so many batches (the ratio is the barrel's rule: 1 L of water and 1 lime),
                # a bucket's ten at most.
                batches = max(1, min(int((10 + 1e-6) / per_batch), cap, wanted))
                choice = dict(pos=empty['pos'], batches=batches, pour=per_batch * batches)
        if choice is None:
            empty = next((b for b in found if not b['sealed'] and not b['liquid'] and not b['solid']), None)
            held = next((c for c in codes if inventory.get(c, 0) + .0001 >= per_batch), None)
            if empty and held:
                batches = min(cap, wanted, int((inventory[held] + .0001) / per_batch), int(empty.get('capacity', 50) / per_batch))
                if batches > 0:
                    choice = dict(pos=empty['pos'], batches=batches, pour=0, liquid=held, litres=per_batch * batches)
    else:
        empty = next((b for b in found if not b['sealed'] and not b['liquid'] and not b['solid']), None)
        if empty:
            choice = dict(pos=empty['pos'], batches=min(cap, wanted), pour=0)
    if choice is None and fresh:
        return dict(label='жду, пока перепись увидит поставленную бочку %s' % key(fresh[0]['pos']),
                    proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + 1),
                    resume=False, graphLeaf=True, why='barrel')
    if choice is None:
        # An empty barrel would do (water from the pond, a liquid carried, solids alone): one is set up — from the stores,
        # or made (workgraph_runtime.supply); a liquid made in a barrel has its own action in the chain.
        empty_helps = not liquid or WATER in liquid['options'] or any(inventory.get(c, 0) + .0001 >= per_batch for c in liquid['options'])
        return dict(label='нужна бочка для %s: %s' % (out, ('с %s ≥ %g л' % ('/'.join(liquid['options']), per_batch)) if liquid else 'пустая'),
                    proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + 1),
                    resume=False, graphLeaf=True, why='barrel', needBarrel=empty_helps)
    b = choice['batches']
    stored = world.get('stored', {})
    # Of each solid the kind there is most of (in the bag and the stores).
    picked = [(max(q['options'], key=lambda c: inventory.get(c, 0) + stored.get(c, 0)), int(q['n']) * b) for q in solids]
    puts = ','.join('=%s:%d' % (c, n) for c, n in picked)
    sealed = float(recipe.get('sealHours') or 0) > 0
    order = dict(do='barrel', pos=choice['pos'], seal=sealed)
    if choice.get('liquid'):
        order.update(liquid=choice['liquid'], litres=choice['litres'])
    if puts:
        order['put'] = puts
    if choice['pour']:
        order['water'] = choice['pour']
        order = dict(do='seq', label='вода в бочку и %s' % out, steps=[water_order(world), order])
    made = recipe['quantity'] * b
    return dict(label='заложить в бочку %s: %s → %s ×%g (выдержка %g ч)' % (key(choice['pos']), puts or 'раствор', out, made,
                                                                           float(recipe.get('sealHours') or 0)),
                order=order,
                proof=dict(kind='barrelmix', pos=choice['pos'], sealed=sealed, output=out),
                needs=[dict(item='=' + c, n=n) for c, n in picked] + ([dict(item=BUCKET, n=1)] if choice['pour'] else []),
                # A mix that failed (the barrel not as the census said, the water spilt) is planned again from the census
                # after a while, not left for a look (19.10: the chain stood in «сверка остатка» with the hide soaking).
                resume=True, retryEvery=120, barrel=choice['pos'], graphLeaf=True,
                sealing=dict(output=out, n=made, liquid=bool(recipe.get('liquid')), recipe=recipe['id'],
                             hours=float(recipe.get('sealHours') or 0)))


def waiting(world):
    """A step waiting for a barrel this plan sealed, a kiln of it burning (or lighting it again when it went out), a cast
    of it cooling — or None."""
    for p in world.get('pending') or []:
        if p.get('kiln'):
            rec = ((world.get('plan') or {}).get('kilns') or {}).get(key(p['pos'])) or {}
            if not p.get('lit') and p.get('seen', 0) > p.get('at', 0) + 20:
                # Gone out (rain or snow on it) or never lit (the fuel ran short): lit again where it stands.
                return dict(label='разжечь заново ямную печь %s (%s)' % (key(p['pos']), p['output']),
                            order=dict(do='kiln', at=p['pos']), proof=dict(kind='kilnlit'), resume=True, retryEvery=600,
                            graphLeaf=True, firing=dict(output=p['output'], n=p['n'], raw=rec.get('raw', ''), each=rec.get('each', 1)))
            return dict(label='дождаться обжига в печи %s: %s ×%g' % (key(p['pos']), p['output'], p['n']),
                        proof=dict(kind='kiln_done', pos=p['pos'], since=p.get('at', 0)), resume=False, watch=p['pos'],
                        graphLeaf=True, why='wait', burnWait=dict(kind='kiln', pos=p['pos']))   # (the body free: 16.11)
        if p.get('cast'):
            return dict(label='дождаться, пока застынет отливка в форме %s: %s' % (key(p['pos']), p['output']),
                        proof=dict(kind='cast_done', pos=p['pos'], since=p.get('at', 0)), resume=False, watch=p['pos'],
                        graphLeaf=True, why='wait')
        return dict(label='дождаться выдержки в бочке %s: %s ×%g' % (key(p['pos']), p['output'], p['n']),
                    proof=dict(kind='barrel_done', pos=p['pos'], output=p['output'], since=p.get('at', 0)),
                    resume=False, barrel=p['pos'], graphLeaf=True, why='wait',
                    burnWait=dict(kind='barrel', pos=p['pos']))      # (hours in the barrel: the body free meanwhile, 16.11)
    return None


def kiln_spot(data, bot, rows, failed=None):
    """Where a chain's kiln goes: the village's place for firing (routine.kiln_spots), the first spot without a kiln or a
    pile on it and not failed in the last two hours (no pit could be dug there); None — the mod finds a pit near the bot."""
    import time
    failed = {k for k, t in (failed or {}).items() if time.time() - t < 7200}
    try:
        import routine
        import village
        board = village.load(data)
        if (board.get('members') or {}).get(str(bot), {}).get('village') is None:
            return None
        entries = jsonio.read(os.path.join(data, 'claudebots', 'bots.json'), {}, kind=dict).get('bots') or []
        ctx = routine.Ctx(data, bot, entries)
        taken = [o['pos'] for o in rows if block_of(o).startswith(('pitkiln', 'groundstorage'))]
        for s in routine.kiln_spots(ctx):
            if '%d,%d' % (s[0], s[-1]) not in failed and not any(abs(p[0] - s[0]) <= 1 and abs(p[2] - s[-1]) <= 1 for p in taken):
                return s
    except Exception:           # noqa: BLE001
        return None
    return None


# ---- 19.10 «Инженер 4»: a hide to leather with nobody's help (the player: «могут ли НПС выделывать шкуры… бочки,
# растворы, вода, ведро»). A hide takes three barrels at once (lime water, weak tannin, weak → strong): the chain sets
# them up itself (from the stores, or made of 3 planks and 4 sticks) by the village's stores; its water comes from the
# village's known water; a raw hide is soaked first, or salted when it cannot be soaked soon. ----

def water_order(world):
    """The bucket filled at the village's known water nearest to the barrels (the scouts' finds: walks there), or within
    32 m of where the bot stands when none is known (19.10: that was all the mod looked at)."""
    w = world.get('water')
    if w:
        return dict(do='water', what=BUCKET, x=int(w[0]), y=int(w[1]), z=int(w[-1]), r=16)
    # No water known to the village: the mod looks round where the bot stands, as far as 64 m (it was 32 — the pond of a
    # barrel by the cellar was 67 m off, 15.11 «Проба» e134: Лука, the same «no fresh water … within 32 m» eight times).
    return dict(do='water', what=BUCKET, r=64)


def board_place(data, bot):
    """(the bot's village id, its board place: stores, finds) or (None, {})."""
    try:
        import village
        b = village.load(data)
        vid = village.place_of(b, int(bot))
        return vid, village._place(b, vid) if vid is not None else {}
    except Exception:           # noqa: BLE001
        return None, {}


def village_water(data, bot, near):
    """The village's known water (the scouts' finds «water»: [x, y, z] of the surface) nearest to a place, or None."""
    _, place = board_place(data, bot)
    ws = [f['pos'] for f in ((place.get('finds') or {}).get('water') or []) if len(f.get('pos') or []) == 3]
    if not ws:
        return None
    near = near or ws[0]
    return min(ws, key=lambda p: math.dist([p[0], p[-1]], [near[0], near[-1]]))


AROUND = [(1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1), (2, 0), (0, 2), (-2, 0), (0, -2)]


def barrel_spot(data, bot, rows, failed=None):
    """Where the chain's next barrel goes: beside the barrels standing in the place (on their floor), else two blocks
    west of the village's first store (where the steward's kitchen barrel stands, routine.kitchen_spot) — the first cell
    no object of the census stands on and no setting up failed at in the last two hours; None when none is known."""
    failed = {k for k, t in (failed or {}).items() if time.time() - float(t) < 7200}
    taken = {key(o['pos']) for o in rows if o.get('pos')}
    anchors = [o['pos'][:3] for o in rows if block_of(o).startswith('barrel') and not o.get('stale')]
    _, place = board_place(data, bot)
    store = next((s['pos'] for s in place.get('stores') or [] if len(s.get('pos') or []) == 3), None)
    if store:
        anchors.append([store[0] - 2, store[1], store[2]])
    for a in anchors:
        for dx, dz in [(0, 0)] + AROUND:
            cell = [int(a[0]) + dx, int(a[1]), int(a[2]) + dz]
            k = key(cell)
            if k not in taken and k not in failed:
                return cell
    return None


def owned_elsewhere(data, bot):
    """The barrels the other residents' active plans hold (sealed by them, or their pickling barrel): {key}."""
    import glob
    import os
    out = set()
    for path in glob.glob(os.path.join(data, 'claudebots', '*', 'brain', 'workplan.json')):
        if os.path.basename(os.path.dirname(os.path.dirname(path))) == str(bot):
            continue
        p = jsonio.read(path, kind=dict)
        if p is None:
            continue
        if p.get('phase') in ('done', 'cancelled', 'failed'):
            continue
        out |= set((p.get('barrels') or {}).keys())
        if p.get('barrel'):
            out.add(key(p['barrel']))
    return out


def adopt(data, bot, plan, found, book, needed):
    """Sealed barrels of the place that will give what the chain needs and no plan holds — a hide left soaking by a plan
    that was cancelled, a tannin brewing: taken on as this plan's own (waited for, not made again). How many."""
    mine = plan.setdefault('barrels', {})
    others = None
    n = 0
    for b in found:
        k = key(b['pos'])
        if not b['sealed'] or b.get('fresh') or k in mine or not b.get('solid'):
            continue
        for r in book:
            if r.get('kind') != 'barrel' or not float(r.get('sealHours') or 0) or r['output'] not in needed:
                continue
            liquid, solids = split(r)
            need = next((q for q in solids if b['solid'] in q['options']), None)
            if need is None or len(solids) != 1 or (liquid and b.get('liquid') not in liquid['options']):
                continue
            if others is None:
                others = owned_elsewhere(data, bot)
            if k in others:
                break
            batches = b['solidN'] // max(1, int(need['n']))
            if batches <= 0:
                break
            mine[k] = dict(output=r['output'], n=r['quantity'] * batches, liquid=bool(r.get('liquid')), recipe=r['id'],
                           hours=float(r['sealHours']), at=time.time(), adopted=True)
            n += 1
            break
    return n


def salt_need(book, inventory, stored):
    """The salt short for the raw hides here (2 a hide, the grid's «hide-salted»), as a missing leaf: [] or [{options: salt}]."""
    want = 0
    for size in ('huge', 'large', 'medium', 'small'):
        raw = 'hide-raw-' + size
        hides = inventory.get(raw, 0) + stored.get(raw, 0)
        recipe = next((r for r in book if r['output'] == 'hide-salted-' + size and r.get('kind', 'grid') == 'grid'
                       and any(raw in q['options'] for q in r['needs'])), None) if hides else None
        if recipe:
            want += hides * sum(q['n'] for q in recipe['needs'] if 'salt' in q['options'])
    short = want - inventory.get('salt', 0) - stored.get('salt', 0)
    return [dict(options=['salt'], n=short, tool=False, why='засолить сырую шкуру')] if short > 0 else []


def salting(book, inventory, stored):
    """A raw hide in the bag or the stores and salt for it (2 a hide, the grid's «hide-salted»): the craft step that
    keeps it 2000 game hours instead of 120 — or None. The chain soaks a salted hide the same way."""
    for size in ('huge', 'large', 'medium', 'small'):
        raw = 'hide-raw-' + size
        hides = inventory.get(raw, 0) + stored.get(raw, 0)
        if not hides:
            continue
        recipe = next((r for r in book if r['output'] == 'hide-salted-' + size and r.get('kind', 'grid') == 'grid'
                       and any(raw in q['options'] for q in r['needs'])), None)
        if not recipe:
            continue
        per = sum(q['n'] for q in recipe['needs'] if 'salt' in q['options'])
        salt = inventory.get('salt', 0) + stored.get('salt', 0)
        n = min(hides, salt // max(1, per))
        if n <= 0:
            continue
        out = recipe['output']
        return dict(label='засолить сырую шкуру %s ×%d (соль ×%d): замочить её скоро нельзя, а сырая гниёт за 5 дней' % (size, n, per * n),
                    order=dict(do='craft', what=out, workRecipe=recipe['id']),
                    proof=dict(kind='inventory', item='=' + out, target=inventory.get(out, 0) + n),
                    needs=[dict(item='=' + raw, n=n), dict(item='=salt', n=per * n)],
                    resume=True, per=1, recipe=recipe['id'], graphLeaf=True, urgent=True, salting=True)
    return None
