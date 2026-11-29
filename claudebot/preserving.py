"""Pickling adapter for durable work orders, driven by the actual barrel."""
import json
import math
import re
import time

import workplans

VEGETABLE = re.compile(r'^vegetable-(carrot|onion|parsnip|pumpkin|turnip|cabbage|bellpepper|olive|fennel)$')


def report(end):
    try:
        text = (end or {}).get('msg', '').split('\nbarrelstate ', 1)[1]
        row = json.loads(text)
        return row if isinstance(row.get('slots'), list) and len(row.get('pos', [])) == 3 else None
    except (IndexError, ValueError, TypeError):
        return None


def matches(proof, end):
    if not end or end.get('state') not in ('done', 'ok'):
        return False
    if proof['kind'] == 'receipt':
        return bool(re.search(proof['pattern'], end.get('msg', '')))
    row = report(end)
    if not row or row['pos'] != proof['pos']:
        return False
    stage = proof['stage']
    if stage == 'inspect':
        return True
    if stage == 'recover':
        return not any(s['code'] == 'salt' for s in row['slots'])
    if stage == 'brine':
        return row['content'] == 'brineportion' and row['litres'] >= proof['litres']
    if stage == 'seal':
        return row['sealed'] and row.get('output') == proof['output']
    return False


def record(plan, job, end):
    if plan.get('process') != 'pickle' or not end:
        return
    row = report(end)
    if row and row['pos'] == plan['barrel']:
        plan['barrelState'] = row
        plan['observedAt'] = time.time()
        # A sealed barrel ferments for 336 game hours (≈ 11 real hours at 2 real minutes an hour): looked at again
        # when it should be ready, at the latest in half an hour (14.10 SB42452: a look every minute walked Ждана to
        # the barrel and back to the supper's kitchen once a minute).
        wait = min(1800, max(300, float(row.get('hoursLeft') or 0) * 120)) if row.get('sealed') else 60
        plan['inspectAfter'] = time.time() + wait
    elif job['order']['do'] == 'barrel':
        plan.pop('barrelState', None)  # a partial failure needs an inspection, not a repeated pour
    if job['order']['do'] == 'water' and matches(dict(kind='receipt', pattern=r'filled a .* with fresh water'), end):
        plan['waterReady'] = True
        plan['needWater'] = False
    if job['order'].get('water'):
        plan['waterReady'] = False
        # A bucket taken from a store may already hold water (14.10 SB42452: the village's ready bucket was full, and
        # «water» answered «I need 1 woodbucket and have 0» twenty times): the brine is tried first, and only the
        # barrel's own «no water in my bag's bucket» sends the bot to the pond.
        if end and end.get('state') == 'failed' and 'no water in my bag' in str(end.get('msg') or ''):
            plan['needWater'] = True
    if job['order']['do'] == 'water' and end and end.get('state') == 'failed' and 'I need 1 ' in str(end.get('msg') or ''):
        plan['bucketFull'] = time.time()      # the bucket in the bag is full, and not of water (the barrel found none)


def create(data, bot, pos, vegetable, n, state):
    import workplan_runtime as rt
    if not VEGETABLE.fullmatch(vegetable) or not 2 <= int(n) <= 10 or int(n) % 2:
        raise ValueError('Засолка: один вид овощей, чётная партия от 2 до 10.')
    if len(pos) != 3:
        raise ValueError('Нужна осмотренная бочка: x,y,z.')
    output = vegetable.replace('vegetable-', 'pickledvegetable-', 1)
    return workplans.create(data, bot, 'засолить %s ×%d' % (vegetable, n),
        [dict(label='осмотреть существующую бочку', proof=dict(kind='supplies'))],
        process='pickle', barrel=list(pos), vegetable=vegetable, amount=int(n),
        output=output, target=rt.quantity(rt.inventory(state), output)+int(n))


def refresh(data, bot, entry, plan, state, rows):
    import workplan_runtime as rt
    if state.get('barrelProcess') != 1:
        rt.block(plan, 'Нужна поддержка проверяемых этапов бочки.', 'barrelProcess')
        return False
    pos, n, vegetable = plan['barrel'], plan['amount'], plan['vegetable']
    row = plan.get('barrelState')
    inv = rt.inventory(state)
    steps = plan.get('steps') or []
    before = dict(steps[plan.get('index', 0)]) if 0 <= plan.get('index', 0) < len(steps) else None
    if plan.get('bucketFull') and time.time() - plan['bucketFull'] > 1800:
        plan.pop('bucketFull', None)          # half an hour on: the bucket may have been rinsed or swapped — brine again
        plan['needWater'] = False
    def step(label, order=None, proof=None, needs=(), final=False):
        plan['steps'] = [dict(label=label, order=order or {}, proof=proof or dict(kind='supplies'),
                             needs=list(needs), resume=True, goalFinal=final)]
        plan['index'] = 0
        plan['phase'] = 'ready'
    def barrel(label, stage, **args):
        step(label, dict(do='barrel', pos=pos, **args),
             dict(kind='barrel', stage=stage, pos=pos, litres=n, output=plan['output']))
    if rt.quantity(inv, plan['output']) >= plan['target']:
        step('проверить готовые соленья', proof=dict(kind='inventory', item=plan['output'], target=plan['target']), final=True)
    elif not row or time.time() >= plan.get('inspectAfter', 0):
        barrel('осмотреть бочку и остаток прежней работы', 'inspect')
    elif row['sealed']:
        if row.get('output') != plan['output']:
            rt.block(plan, 'Бочка занята другой заготовкой: ' + str(row.get('output')), '')
            return False
        plan['phase'] = 'waiting'
        plan['reason'] = 'Бочка запечатана; осталось около %s игровых часов.' % round(row['hoursLeft'])
        plan['reservedPatterns'] = []
        return False
    elif any(s['code'] == plan['output'] for s in row['slots']):
        step('забрать готовые соленья', dict(do='barrel', pos=pos, take=True),
             dict(kind='inventory', item=plan['output'], target=plan['target']), final=True)
    elif any(s['code'] == 'salt' for s in row['slots']) and row['content'] == 'salt':
        barrel('вернуть сухую соль из бочки в сумку', 'recover', recoverSalt=True)
    elif row['content'] == 'brineportion':
        solids = [s for s in row['slots'] if s['slot'] == 0]
        if row['litres'] < n or (solids and solids[0]['code'] != vegetable):
            rt.block(plan, 'В бочке недостаточно рассола для партии либо чужое содержимое; нужен осмотр.', '')
            return False
        already = sum(s['n'] for s in solids if s['code'] == vegetable)
        if already > n:
            rt.block(plan, 'В бочке большая партия; её нельзя запечатать как текущий заказ.', '')
            return False
        barrel('загрузить овощи и запечатать бочку', 'seal', **({'put': '%s:%d' % (vegetable, n-already)} if already < n else {}), seal=True)
        plan['steps'][0]['needs'] = [dict(item=vegetable, n=n-already)]
    elif row['content'] in ('', 'waterportion'):
        solids = [s for s in row['slots'] if s['slot'] == 0]
        if solids:
            rt.block(plan, 'Сначала проверить сухое содержимое бочки; оно сохранено.', '')
            return False
        water = float(row['litres'])
        if water > n or water % 2:
            rt.block(plan, 'Количество воды в бочке не соответствует партии; воду не выливаю.', '')
            return False
        needs = [dict(item='bucket', n=1), dict(item='salt', n=n//2), dict(item=vegetable, n=n)]
        if any(rt.quantity(inv, x['item']) < x['n'] for x in needs):
            step('взять готовое ведро, соль и овощи', needs=needs)
        elif water < n and plan.get('needWater') and plan.get('bucketFull'):
            rt.block(plan, 'В ведре в сумке не вода (бочка воды в нём не нашла, а набрать его нельзя — полное): '
                           'ведро нужно отмыть (rinse) или взять другое.', '')
            return False
        elif water < n and plan.get('needWater') and not plan.get('waterReady'):
            step('наполнить готовое ведро водой', dict(do='water', what='woodbucket'),
                 dict(kind='receipt', pattern=r'filled a .* with fresh water'))
        else:
            barrel('приготовить и проверить рассол', 'brine', water=n-water, put='salt:%d' % (n//2))
        plan['reservedPatterns'] = ['bucket', 'salt', vegetable]
    else:
        rt.block(plan, 'Бочка содержит %s; чужую жидкость не заменяю.' % row['content'], '')
        return False
    now = plan['steps'][0]
    if plan.get('blocked') and before and before.get('label') == now.get('label') and before.get('order') == now.get('order'):
        # The same step after its failure: the runtime's block holds until the bag, the stores or the barrel change
        # (14.10 SB42452: popping it here every tick re-sent a failed «water» once a second).
        return True
    plan.pop('blocked', None)
    plan.pop('reason', None)
    return True


def barrel_salt(o):
    """Dry salt lying in an open barrel's liquid slot (poured before the water): the plan's first steps take it back."""
    if o.get('sealed') or o.get('liquid') not in (None, 'salt'):
        return 0
    return sum(int(c.get('n') or 0) for c in o.get('contents') or [] if c.get('code') == 'salt')


def offer(ctx, routine):
    """An existing role goal becomes one durable process, never a duplicate barrel."""
    import facilities
    import routine as r
    old = workplans.read(ctx.data, ctx.id)
    if old and old['phase'] not in workplans.TERMINAL:
        return
    if old.get('process') == 'pickle' and (old['phase'] == 'cancelled' or time.time()-old.get('updated', 0) < 3600):
        return
    code, count = ctx.best(VEGETABLE.pattern)
    if not code or count < 4:
        return
    objects, _ = facilities.selected(ctx.data, ctx.id, 'barrel', near=ctx.pos())
    candidates = [o for o in objects if o.get('block') == 'barrel' and time.time()-o.get('seen', 0) < 120]
    pos = routine.flag('barrel-at')
    chosen = next((o for o in candidates if o['pos'] == pos), None) or next(iter(candidates), None)
    if not chosen:
        return
    # 14.10 live: the village barrel held 16 dry salt and Ждана none in her bag — counting the bag only, the plan whose
    # first steps give that salt back never started.
    salt = ctx.count(r'^salt$') + barrel_salt(chosen)
    if not salt:
        return
    n = min(10, count, 2*salt); n -= n % 2
    yield r.Deed('pickle-plan', 'начать общее дело засолки в существующей бочке',
        fn=lambda c: create(c.data, c.id, chosen['pos'], code, n, c.state()))
