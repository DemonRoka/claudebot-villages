"""Connect pure planning to a single durable work order and the settlement board."""
import hashlib
import json

import village
import workgraph
import workplans


def request_code(need):
    options = need['options']
    prefix = options[0].split('-')[0]
    if len(options) > 1 and all(c.startswith(prefix+'-') for c in options):
        return prefix
    return options[0]


def requests(data, bot, entry, plan, result):
    desired = {}
    for need in result['missing']:
        code = request_code(need)
        if code.endswith('portion'):
            continue            # a liquid is made in a barrel, not asked of the neighbours
        desired[code] = max(desired.get(code, 0), need['n']) if need.get('tool') else desired.get(code, 0) + need['n']
    counts = plan.setdefault('requestCounts', {})
    wants = plan.setdefault('wants', {})
    obsolete = {wants[k] for k in wants if k not in desired}
    if obsolete:
        def clean(board):
            for _, place in village._places(board):
                place['wants'] = [w for w in place.get('wants', []) if not (w.get('id') in obsolete and w.get('for') == bot
                    and str(w.get('why', '')).startswith('Для дела «%s»: ' % plan['name']))]
        village._change(data, clean)
        for code in list(wants):
            if code not in desired:
                wants.pop(code);counts.pop(code, None)
    for code, n in desired.items():
        if counts.get(code) == n and code in wants:
            continue
        wants[code] = village.post_want(data, bot, entry.get('name', str(bot)), code, n,
            'Для дела «%s»: подготовка цепочки к %s' % (plan['name'], plan['goal']['item']))
        counts[code] = n


EQUIPMENT = {'barrel': 'бочки', 'woodbucket': 'ведра', 'quern': 'жерновов', 'forge': 'горна', 'anvil': 'наковальни'}
QUERN_ROCKS = ('granite', 'andesite', 'basalt', 'peridotite')       # the game's querns (prospectwork.QUERN_ROCKS)
# The smith's places (workprocess.STATIONS smith: an anvil and a forge), forge first — the cheap one: (words, what is made
# when none is in the bag or the stores). The forge of 7 cobblestones (recipes/grid/forge.json); the anvil cast whole of
# copper — 180 nuggets in the anvil's clay mold (the iron ones are welded of forged halves: `weldanvil`, not this chain).
SMITHY = {'forge': ('горн', 'forge'), 'anvil': ('наковальню', 'anvil-copper')}


def smithy_piece(code, station):
    """A forge or an anvil to set up (not an anvil's half: anvilpart-…)."""
    return code == 'forge' if station == 'forge' else code.startswith('anvil-')


def stations_ahead(result, objs, planner):
    """The smith's places the chain's actions will want and the place has none of, made by the chain itself:
    [(station, words, its own plan)] — so the plan says it at once and the village is asked for their stuff (the anvil's
    copper) from the start, not when the blade waits (11.11 e6: Лука cast the hammer first and learnt of the anvil then)."""
    import workprocess
    if not any(workgraph.kind(a['recipe']) == 'smith' for a in result.get('actions') or []):
        return []
    lack = {s['code'] for s in workprocess.station_requirements('smith', objs or []) if not s['available']}
    out = []
    for station in SMITHY:
        if station in lack:
            ru, made = SMITHY[station]
            p = planner()
            if any(smithy_piece(c, station) and n > 0 for c, n in p.actual.items()):
                out.append((station, ru, None))         # one in the bag or the stores: only set up
                continue
            out.append((station, ru, p.solve(made, 1)))
    return out


def stations_words(ahead, label=str):
    """The stations ahead in words for the plan's summary: «Рабочего места нет — дело сделает само: горн (…); наковальню
    (не хватает: …)»."""
    parts = []
    for station, ru, sub in ahead:
        if sub is None:
            parts.append('%s — есть в запасах, поставлю у склада' % ru)
            continue
        short = ', '.join('%s ×%g' % (label(exact_code(m)), m['n']) for m in sub['missing'][:4])
        made = SMITHY[station][1]
        parts.append('%s (%s%s)' % (ru, label(made), '; не хватает: ' + short if short else ''))
    return ('Рабочего места для ковки нет — дело сделает и поставит само: ' + '; '.join(parts)) if parts else ''


def far_words(ahead, item=None, label=str, forged=()):
    """Whether the chain is out of reach now, in words, from its root (e15, 12.11 «Проба»; the player: «они сейчас физически
    не могут сделать ведро, у них нет ещё даже медного века… не должны хотеть ведро»): the forging wants an anvil the place
    has none of and its stocks cannot make — the copper age not reached. '' when it is within reach (the anvil stands, lies
    in the stores, or its stuff is there; a forge alone is a near thing: 7 cobblestones)."""
    for station, ru, sub in ahead or []:
        if station != 'anvil' or sub is None or not sub.get('missing'):
            continue
        short = ', '.join('%s ×%g' % (label(exact_code(m)), m['n']) for m in sub['missing'][:3])
        what = ', '.join(label(c) for c in list(dict.fromkeys(forged))[:2])
        return ('Далеко, сейчас не сделать%s: здесь нужна ковка' % (' (%s)' % label(item) if item else '') +
                (' (%s)' % what if what else '') + (', а наковальни у деревни нет, и из запасов её не сделать '
                '(%s; не хватает: %s) — это медный век: медь, горн, наковальня. Путь начинается с наковальни '
                '(дело расчёт what=%s)' % (label(SMITHY[station][1]), short, SMITHY[station][1])))
    return ''


def reach_note(data, bot, result, recipes, inv, rows, item=None, label=str):
    """far_words for a chain, by the census of the bot's place ('' when within reach or the look fails)."""
    try:
        import workprocess
        objs, _ = workprocess.objects(data, workprocess.area_of(data, bot))
        if not objs:
            return ''                       # (no census of the place: nothing known, nothing said — as stations_note)
        avoided = set(workprocess.unavailable_recipes(recipes, objs))
        land = workgraph.leaf_costs(data, bot)
        ahead = stations_ahead(result, objs, lambda: workgraph.Planner(recipes, inv, rows, avoided, world=land))
        forged = [a['recipe'].get('output') for a in result.get('actions') or []
                  if workgraph.kind(a['recipe']) == 'smith' and a['recipe'].get('output')]
        return far_words(ahead, item, label, forged)
    except Exception:      # noqa: BLE001
        return ''


def stations_note(data, bot, result, recipes, inv, rows, label=str):
    """`дело расчёт`'s line on the smith's places the place has none of («\\nРабочего места для ковки нет — …»), by the
    census of the bot's place; '' when they stand or the chain forges nothing (a look that fails says nothing)."""
    try:
        import workprocess
        objs, _ = workprocess.objects(data, workprocess.area_of(data, bot))
        if not objs:
            return ''
        avoided = set(workprocess.unavailable_recipes(recipes, objs))   # (as the chain itself: no forging without them)
        land = workgraph.leaf_costs(data, bot)
        ahead = stations_ahead(result, objs, lambda: workgraph.Planner(recipes, inv, rows, avoided, world=land))
        words = stations_words(ahead, label)
        return ('\n' + words) if words else ''
    except Exception:      # noqa: BLE001 — the plan's own words then
        return ''


def smithy_spot(data, bot, rows, failed=None):
    """Where the chain sets a forge or an anvil: beside the smith's place standing (a forge, an anvil — the other goes next
    to it), else three blocks east of the village's first store (the barrels go west of it, workprocess.barrel_spot) —
    the first cell no object of the census stands on and no setting up failed at in the last two hours; None."""
    import time
    import workprocess
    failed = {k for k, t in (failed or {}).items() if time.time() - float(t) < 7200}
    taken = {workprocess.key(o['pos']) for o in rows if o.get('pos')}
    anchors = [o['pos'][:3] for o in rows if o.get('pos') and not o.get('stale')
               and workprocess.block_of(o).split('-')[0] in ('forge', 'anvil')]
    _, place = workprocess.board_place(data, bot)
    store = next((s['pos'] for s in place.get('stores') or [] if len(s.get('pos') or []) == 3), None)
    if store:
        anchors.append([store[0] + 3, store[1], store[2]])
    for a in anchors:
        for dx, dz in [(0, 0)] + workprocess.AROUND:
            cell = [int(a[0]) + dx, int(a[1]), int(a[2]) + dz]
            k = workprocess.key(cell)
            if k not in taken and k not in failed:
                return cell
    return None


def exact_code(need):
    """One code of a need for its words: the native nugget of the metal's several (metalbit, malachite, native…)."""
    options = need['options']
    return next((c for c in options if c.startswith('nugget-native')), None) or request_code(need)


def setup(code, block, spot, step, what):
    """The step that sets a piece of equipment from the bag (the stores: its preparation takes it) at a spot by the store."""
    import workprocess
    return dict(label='поставить %s у склада %s (%s)' % (what, workprocess.key(spot), step['label']),
                order=dict(do='build', what=code, cells=[spot]), proof=dict(kind='barrelset', pos=spot, block=block),
                needs=[dict(item='=' + code, n=1)], resume=True, retryEvery=120, graphLeaf=True, urgent=bool(step.get('urgent')))


def supply(step, inv, stored, world, planner):
    """What the chain's step stands in and has not got (19.10 «Инженер 4»: «нужна бочка для …» stood for good while two
    barrels lay in the store; the lime was not ground for want of a quern): a barrel or a quern set up by the stores —
    from the bag or the stores, else made (the planner's own way to it: 3 planks and 4 sticks; 4 whole rock blocks, 2
    sticks, a hammer and a chisel); a bucket for the water made. (the step, what is missing for it)."""
    if step.get('needBarrel'):
        spot = world.get('barrelSpot')
        if inv.get('barrel', 0) + stored.get('barrel', 0) <= 0:
            return make('barrel', step, inv, world, planner)
        if not spot:
            return dict(step, label=step['label'] + ' (а места для неё у склада не нашлось)'), []
        return setup('barrel', 'barrel', spot, step, 'бочку'), []
    if 'quern' in (step.get('needStation') or []):
        spot = world.get('barrelSpot')
        have = next((c for c in sorted(set(inv) | set(stored)) if c.startswith('quern-') and inv.get(c, 0) + stored.get(c, 0) > 0), None)
        if have and spot:
            return setup(have, 'quern', spot, step, 'жернова'), []
        if have:
            return dict(step, label=step['label'] + ' (жернова есть, а места для них у склада не нашлось)'), []
        return make('quern-' + (world.get('quernRock') or QUERN_ROCKS[0]), step, inv, world, planner)
    lack = set(step.get('needStation') or ())
    for station in SMITHY:
        if station not in lack:
            continue
        ru, made = SMITHY[station]
        have = next((c for c in sorted(set(inv) | set(stored)) if smithy_piece(c, station)
                     and inv.get(c, 0) + stored.get(c, 0) > 0), None)
        spot = world.get('smithySpot')
        if have and spot:
            return setup(have, station, spot, step, ru), []
        if have:
            return dict(step, label=step['label'] + ' (%s есть, а места у склада не нашлось)' % ru), []
        return make(made, step, inv, world, planner)
    for req in step.get('needs') or []:
        code = req['item'].lstrip('=')
        if code in EQUIPMENT and inv.get(code, 0) + stored.get(code, 0) < req['n']:
            return make(code, step, inv, world, planner)
    return step, []


def make(code, step, inv, world, planner):
    """The first step of making one piece of equipment (the planner's search, as for any goal), with what is missing for
    it. When nothing of the way can be done here now (planks with no saw, no anvil for one — 19.10 Смоляной Бор), the
    step waits and the neighbours are asked for the equipment's own parts (planks ×3), not for the copper of a saw."""
    p = planner()
    sub = p.solve(code, inv.get(code, 0) + 1)
    s = workgraph.step_for(sub, inv, None, world)
    if s.get('goalFinal'):
        return step, []
    what = EQUIPMENT.get(code.split('-')[0], code)
    if s.get('order'):
        return dict(s, label='%s — для %s' % (s['label'], what), urgent=bool(step.get('urgent'))), sub['missing']
    short = parts_short(p, code, sub)
    wait = dict(label='нет %s: не хватает %s — попросила у деревни' % (what, ', '.join('%s ×%g' % (request_code(m), m['n']) for m in short))
                if short else '%s — для %s' % (s['label'], what),
                why=step.get('why') or 'station', proof=step.get('proof') or s.get('proof'), graphLeaf=True,
                urgent=bool(step.get('urgent')))
    return wait, short or sub['missing']


def parts_short(planner, code, sub=None):
    """The parts of an equipment's own recipe the bag and the stores have too few of: [{options, n, tool}]. The recipe the
    plan chose (sub: its solve — a forge of the rock round the village, not the first of the 22 rocks: coral), else the
    first grid one."""
    chosen = [a['recipe'] for a in (sub or {}).get('actions') or [] if a['recipe']['output'] == code]
    recipe = next((r for r in chosen + list(planner.recipes.get(code) or []) if workgraph.kind(r) == 'grid'), None)
    if not recipe:
        return []
    out = []
    for q in workgraph.group_needs(recipe, 1):
        n = q['n'] - planner.available(q['options'])
        if n > 0:
            out.append(dict(options=q['options'], n=n, tool=q['tool']))
    return out


def without_goal_at_destination(rows, item, destination):
    """«дело цель what=X n=N склад=S» asks for N more of X in S: what S holds already is neither the goal nor a source for
    it (22.10 14:12 Михаил: «получить ingot-silver ×1» took a silver ingot out of trunk-east and put it back — done
    without a smelt, 7 ingots there before and after)."""
    if not destination:
        return rows
    return [dict(r, items={c: n for c, n in (r.get('items') or {}).items() if c.split(':')[-1] != item})
            if list(r.get('pos') or [])[:3] == list(destination)[:3] else r for r in rows]


def _alive_plans(data, bot, plan):
    """The ids of the bot's plans that still are: this one, the current, the routine's, the ones set aside (production.orphan);
    None when they cannot be read (then no other plan's batch is taken)."""
    ids = {str(plan.get('id'))}
    try:
        cur = workplans.read(data, bot)
        if cur.get('id') and cur.get('phase') not in workplans.TERMINAL:
            ids.add(str(cur['id']))
        for p in workplans.stack(data, bot):
            if isinstance(p, dict) and p.get('id'):
                ids.add(str(p['id']))
        rp = workplans.path(data, bot).with_name('workplan-routine.json')
        if rp.exists():
            r = json.loads(rp.read_text(encoding='utf-8'))
            if isinstance(r, dict) and r.get('id') and r.get('phase') not in workplans.TERMINAL:
                ids.add(str(r['id']))
    except (OSError, ValueError):
        return None
    return ids


def refresh(data, bot, entry, plan, state, rows):
    import workplan_runtime as runtime
    if state.get('workRecipeBook') != 1:
        runtime.block(plan, 'Нужна установленная поддержка каталога рецептов и точного выбора крафта.', 'recipebook')
        return False
    inv = runtime.inventory(state)
    production_goal = plan['goal']
    if plan.get('heat'):
        import heat_orders
        if (plan.get('mechanical') or {}).get('deliveryStarted'):
            import mechanical_orders
            inv[plan['goal']['item']] = heat_orders.count(state, plan['goal']['item'], plan['heat'])
            delivery = mechanical_orders.delivery_step(data, bot, plan, inv)
            if delivery is not None:
                plan['steps'], plan['index'] = [delivery], 0
                return plan['phase'] != 'review'
        thermal, production_goal, inv = heat_orders.decision(plan, state)
        if thermal is not None:
            plan['steps'], plan['index'] = [thermal], 0
            plan.pop('graphToken', None)
            return plan['phase'] != 'review'
        # Census inventories have no per-item quality. Assembled tools from
        # stores cannot satisfy an order for a hardened result without inspection.
        if plan['heat'].get('assembly'):
            rows = [dict(r, items={c: n for c, n in r.get('items', {}).items() if c.split(':')[-1] != plan['goal']['item']}) for r in rows]
    if plan.get('mechanical'):
        import mechanical_orders
        delivery = mechanical_orders.delivery_step(data, bot, plan, inv)
        if delivery is not None:
            plan['steps'], plan['index'] = [delivery], 0
            return plan['phase'] != 'review'
    if plan.get('heat') and inv.get(plan['goal']['item'], 0) >= plan['goal']['n']:
        plan['phase'] = 'done'
        workplans.note(plan, 'Изготовление и закалка проверены; вещи остаются у исполнителя.')
        return False
    if (plan.get('originRoutine') or {}).get('key') == 'tannery':
        # The hides are tanned (tannery.py): the leather lying in the stores is not taken for it instead.
        rows = [dict(r, items={c: n for c, n in (r.get('items') or {}).items() if c.split(':')[-1] != production_goal['item']})
                for r in rows]
    # Every kind of recipe: the grid, the anvil, the barrel, the ground (15.10, workprocess).
    book = workgraph.catalog(data, every=True)
    import production
    unfinished=production.recovery(plan,state,book,alive=_alive_plans(data,bot,plan))
    if unfinished is not None:
        plan['steps'],plan['index']=[unfinished],0
        plan['resumeStep']=True
        plan.pop('graphToken',None)
        # (its batch burning by itself: it stays waiting — not «ready», which would hold the body every look — 16.11)
        plan['phase']='waiting' if unfinished.get('burnWait') and plan.get('phase')=='waiting' else 'ready'
        return True
    import workchoices
    import workprocess
    avoided = workchoices.avoided_recipes(plan, inv)
    area = workprocess.area_of(data, bot)
    found = workprocess.overlay(workprocess.barrels(data, area), plan)
    objs, seen = workprocess.objects(data, area)
    sites=(state.get('bot',{}).get('production') or {}).get('sites') or {}
    plan['productionSites']=sites
    for process,prefix in [('bloomery','bloomerybase'),('charcoal','groundstorage')]:
        if process in sites and not any(o.get('pos')==sites[process] for o in objs):
            objs.append(dict(pos=sites[process],block=prefix,kind='work',planned=True))
    workprocess.stations_set(plan, objs)
    workprocess.tidy(plan, objs, seen)
    # No anvil and forge, no quern, no clay oven in the place: those ways are not taken (15.10 the sandbox village has no
    # anvil, and the chain went to forge a head instead of casting it).
    if objs:
        avoided = list(avoided) + workprocess.unavailable_recipes(book, objs)
    pending = workprocess.pending(plan, found, objs, seen)
    # Things in the world for the plan: its kilns' fired pieces and hard casts, the empty molds standing (tools).
    extra = [dict(code=s['code'], n=s['n']) for s in workprocess.sources(plan, objs)] + \
        [dict(code=c, n=1) for c in workprocess.placed(objs)] + workprocess.stored_liquids(objs)
    token = hashlib.sha256(json.dumps([workgraph.PLAN_VERSION, inv, [[r['pos'], r.get('items'), r.get('free')] for r in rows],
                                     [r['id'] for r in book], avoided, found, pending, extra, production_goal, workprocess.station_signature(objs)], sort_keys=True).encode()).hexdigest()
    if plan.get('graphToken') == token:
        return True
    # the raw leaves by what the residents know of the land round it (Пакет Ж: not the alphabet's andesite and ebony)
    land = workgraph.leaf_costs(data, bot)
    planner = lambda: workgraph.Planner(book, inv, rows, set(avoided), found, pending, extra, world=land)
    result = planner().solve(production_goal['item'], production_goal['n'])
    # A hide left soaking (or a tannin brewing) by a plan that is no more: waited for as this plan's own.
    if workprocess.adopt(data, bot, plan, found, book, {a['recipe']['output'] for a in result['actions']} | {production_goal['item']}):
        pending = workprocess.pending(plan, found, objs, seen)
        result = planner().solve(production_goal['item'], production_goal['n'])
    plan['reservedPatterns'] = sorted({workgraph.exact(n['options'])
        for a in result['actions'] for n in a['recipe']['needs'] if not n.get('litres')})
    stored = {}
    for r in rows:
        for code, n in (r.get('items') or {}).items():
            stored[code.split(':')[-1]] = stored.get(code.split(':')[-1], 0) + n
    pos = (state.get('bot') or {}).get('pos') or [0, 0, 0]
    world = dict(barrels=found, pending=pending, stored=stored, objects=objs, plan=plan, pos=pos)
    if any(workgraph.kind(a['recipe']) == 'kiln' for a in result['ready']):
        world['kilnSpot'] = workprocess.kiln_spot(data, bot, objs, plan.get('kilnFailed'))
    import limework
    grinds = any(workgraph.kind(a['recipe']) == 'grind' for a in result['actions'])
    if grinds or any(workgraph.kind(a['recipe']) == 'barrel' for a in result['actions']):
        # (a quern goes where the barrels go: by the village's store)
        world['barrelSpot'] = workprocess.barrel_spot(data, bot, objs, plan.get('barrelFailed'))
        anchor = next((b['pos'] for b in found), None) or world['barrelSpot'] or pos
        world['water'] = workprocess.village_water(data, bot, anchor)
    if grinds:
        world['quernRock'] = limework.quern_rock(data, bot, inv, stored)
    # The forge and the anvil the smith's actions will want, made by the chain (e6): their place, and what they lack asked
    # of the village from the start.
    ahead = stations_ahead(result, objs, planner) if objs else []
    if ahead:
        world['smithySpot'] = smithy_spot(data, bot, objs, plan.get('barrelFailed'))
    # What the raw hide's way waits for (a quern for its lime, a barrel) first; when it cannot be had now, the other work
    # goes on meanwhile — and what equipment the chain waits for is asked of the neighbours all the same.
    step, more = None, []
    need = workgraph.equipment_need(result, inv, world)
    if need:
        got, more = supply(need, inv, stored, world, planner)
        step = got if got.get('order') and need.get('urgent') else None
    if step is None:
        step, more2 = supply(workgraph.step_for(result, inv, plan['goal'].get('destination'), world), inv, stored, world, planner)
        more = more + [m for m in more2 if m not in more]
    for _, _, sub in ahead:
        more = more + [m for m in (sub or {}).get('missing') or [] if m not in more]
    if result.get('urgent') and not (step.get('urgent') and step.get('order')):
        # A raw hide waits for nothing that can be done now (no lime, no quern, no barrel to be had): salted, it keeps;
        # no salt either — asked of the neighbours (19.10 Смоляной Бор: no salt, no lime, no oak, Богумила's hide waiting).
        salted = workprocess.salting(book, inv, stored)
        if salted:
            step = salted
        else:
            more = more + workprocess.salt_need(book, inv, stored)
    # Short of lime, of whole rock for a quern: the village's search for it (the scouts look farther, it is brought).
    missing = limework.chain_needs(data, bot, entry, plan, result['missing'] + more)
    requests(data, bot, entry, plan, dict(result, missing=missing))
    plan['steps'] = [step]
    if plan.get('heat'):
        plan['steps'][0]['goalFinal'] = False
    plan['index'] = 0
    plan['graphToken'] = token
    plan['graphSummary'] = workgraph.describe(result) + ('\n' + stations_words(ahead) if ahead else '')
    plan.pop('blocked', None)
    plan['phase'] = 'ready'
    return True
