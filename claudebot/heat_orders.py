"""Quality-aware stages around the existing recipe planner; no model calls.

The server exports actual Quenchable items. Whole tools are treated directly;
hafted tools are treated at their recipe's metal ingredient, before assembly.
"""
import collections
import json
from pathlib import Path
import time

import workgraph
import workplans
import workplan_runtime as runtime

MODES = {'durability': 'на прочность', 'power': 'на эффективность'}
MAX_CYCLES = 1000  # Input/computation bound, not a metallurgical risk limit.
REFORGE_SHATTERED = 3  # pieces broken in the water re-forged in one order before it stops for a look
_cache = {}


def catalog(data):
    path = Path(data) / 'claudebots/work-recipes.json'
    if not path.exists():
        return {}
    stamp = (path.stat().st_mtime_ns, path.stat().st_size)
    key = str(path.resolve())
    if key not in _cache or _cache[key][0] != stamp:
        book = json.loads(path.read_text(encoding='utf-8'))
        targets = {}
        if book.get('heatTreatment') == 1:
            quenchable = set(book.get('quenchables') or [])
            targets = {c: dict(piece=c) for c in quenchable}
            for r in book.get('recipes') or []:
                if r['output'] in quenchable or workgraph.kind(r) != 'grid' or r['quantity'] != 1:
                    continue
                heads = [n for n in r['needs'] if not n.get('tool') and n['n'] == 1
                         and len(n['options']) == 1 and n['options'][0] in quenchable]
                if len(heads) == 1:
                    targets[r['output']] = dict(piece=heads[0]['options'][0], assembly=r)
        _cache[key] = stamp, targets
    return _cache[key][1]


def configure(data, item, mode, cycles):
    if mode in (None, '', 'none'):
        return None
    if mode not in MODES:
        raise ValueError('Закалка: без закалки, на прочность или на эффективность.')
    if isinstance(cycles, bool) or not str(cycles).isdigit() or not 1 <= int(cycles) <= MAX_CYCLES:
        raise ValueError('Число циклов закалки — целое от 1 до 1000; после каждого выполняется отпуск.')
    target = catalog(data).get(item)
    if not target:
        raise ValueError('Для этого изделия закалка недоступна. Нужны поддерживаемый железный/стальной предмет и обновлённый мод.')
    return dict(target, mode=mode, cycles=int(cycles), minimum=minimum(mode, int(cycles)))


def minimum(mode, cycles):
    # Vanilla CollectibleBehaviorQuenchable: diminishing gains and air temper.
    value = 0.0
    for i in range(cycles):
        value += (.1 if mode == 'power' else .2) / (1 + i * .2)
        if mode == 'power':
            value *= 1 - .08 / (1 + i * .05)
    return round(value, 4)


def slots(state, code):
    out = []
    for name in ('hotbar', 'backpack'):
        for row in ((state.get('bot') or {}).get('inv') or {}).get(name, {}).get('slots', []):
            if row.get('code', '').split(':')[-1] == code and row.get('dur', 1) > 0:
                out.append(row)
    return out


def gain(row, mode):
    result = (row.get('quench') or {}).get('pow' if mode == 'power' else 'dur', 0)
    stat = 'attackpower' if mode == 'power' else 'maxdurability'
    return max([result] + [b.get('mul', 1) - 1 for b in row.get('buffs', [])
                          if b.get('code') == 'hardened' and b.get('stat') == stat])


def ready(row, heat):
    q = row.get('quench') or {}
    return (gain(row, heat['mode']) + .0002 >= heat['minimum']
            and ('range' not in q or (q.get('q', 0) >= heat['cycles'] and q.get('t', 0) >= q.get('q', 0))))


def count(state, code, heat):
    return sum(r.get('n', 1) for r in slots(state, code) if ready(r, heat))


def requirement(code, heat):
    return dict(code=code, mode=heat['mode'], min=heat['minimum'])


def signature(row):
    q = row.get('quench') or {}
    return tuple(q.get(k, 0) for k in ('q', 't', 'pow', 'dur'))


def signatures(state, code):
    return [list(signature(r)) for r in slots(state, code) for _ in range(r.get('n', 1))]


def wait(label):
    return dict(label=label, why='wait', proof=dict(kind='supplies'), retryEvery=15)


def decision(plan, state):
    """(special stage, next production goal, quality-filtered inventory)."""
    heat, goal = plan['heat'], plan['goal']
    item, piece = goal['item'], heat['piece']
    inv = runtime.inventory(state)
    good = count(state, item, heat)
    inv[item] = good
    if good >= goal['n']:
        return None, goal, inv
    # A completed head is assembled separately, with an exact quality filter.
    pieces = slots(state, piece)
    if heat.get('assembly') and any(ready(r, heat) for r in pieces):
        recipe = heat['assembly']
        return dict(label='собрать из закалённой детали: ' + item,
            order=dict(do='craft', what=item, n=1, workRecipe=recipe['id'], heatRequirement=requirement(piece, heat)),
            needs=[dict(item=workgraph.exact(n['options']), n=n['n']) for n in recipe['needs'] if not n.get('tool')],
            tools=[workgraph.exact(n['options']) for n in recipe['needs'] if n.get('tool')],
            proof=dict(kind='heatcraft', item=item, before=good), retryEvery=30), goal, inv
    unfinished = [r for r in pieces if not ready(r, heat)]
    if unfinished:
        # Finish an outstanding temper before taking another piece. The native
        # command gets this precise q/t/bonus selection, never merely the code.
        eligible = [r for r in unfinished if (r.get('quench') or {}).get('q', 0) < heat['cycles']
                    or (r.get('quench') or {}).get('q', 0) > (r.get('quench') or {}).get('t', 0)]
        row = min(eligible or unfinished, key=lambda r: (not ((r.get('quench') or {}).get('q', 0) > (r.get('quench') or {}).get('t', 0)),
                                              -gain(r, heat['mode'])))
        q = row.get('quench') or {}
        if 'range' not in q:
            return wait('Нет свежих данных закалки выбранного предмета; нужен обновлённый мод.'), goal, inv
        temper = q.get('q', 0) > q.get('t', 0)
        if not temper and q.get('q', 0) >= heat['cycles']:
            plan['phase'] = 'review'
            plan['reason'] = 'У предмета уже выполнено заданное число закалок, но нужного бонуса нет (возможна другая прежняя обработка). Нужна проверка предмета.'
            return wait(plan['reason']), goal, inv
        if not temper and q.get('shatter', .05) >= .15 and not plan.get('mechanical'):
            plan['phase'] = 'review'
            plan['reason'] = 'Достигнут предел риска раскола 15%; заказ остановлен для проверки.'
            return wait(plan['reason']), goal, inv
        if not temper and q.get('shatter', .05) >= .15:
            plan['heatAdvice'] = 'Риск раскола %g%%: продолжаю по явно заданному числу циклов.' % (q['shatter'] * 100)
        else:
            plan.pop('heatAdvice', None)
        if not temper and heat['mode'] == 'power' and q.get('clay'):
            plan['phase'] = 'review'
            plan['reason'] = 'На предмете уже есть глина: она даст прочность. Для эффективности нужна деталь без покрытия.'
            return wait(plan['reason']), goal, inv
        # A piece freshly forged above its range must settle before reheating.
        if q.get('st') == 'overheat':
            return wait('Остывает после ковки: %s (%s °C).' % (piece, row.get('temp', '?'))), goal, inv
        expected = {k: q.get(k, 0) for k in ('q', 't', 'pow', 'dur')}
        order = dict(do='quench', what='=' + piece, quenchState=expected)
        order['temper' if temper else 'mode'] = True if temper else heat['mode']
        needs = [dict(item='charcoal|coke|ore-lignite|ore-bituminouscoal|ore-anthracite', n=4)]
        if not temper and heat['mode'] == 'durability' and not q.get('clay'):
            needs.append(dict(item='=clay-fire', n=1))
        return dict(label=('отпустить после закалки: ' if temper else 'закалить %s: ' % MODES[heat['mode']]) + piece,
            order=order, needs=needs, tools=['tongs', 'firestarter|torch-basic-lit'],
            proof=dict(kind='heat', item=piece, temper=temper, selected=expected, before=signatures(state, piece)),
            retryEvery=30), goal, inv
    production = dict(item=piece, n=1) if heat.get('assembly') else goal
    return None, production, inv


def recover(plan, state, end, token):
    job = plan.pop('job')
    proof, heat = job['proof'], plan['heat']
    success = end and end.get('state') in ('done', 'ok')
    msg = (end or {}).get('msg', '')
    verified = False
    if proof['kind'] == 'heatcraft':
        verified = count(state, proof['item'], heat) > proof['before']
    else:
        before = collections.Counter(map(tuple, proof['before']))
        after = collections.Counter(map(tuple, signatures(state, proof['item'])))
        changes = list((after - before).elements())
        old = proof['selected']
        verified = any((r[1] > old['t'] if proof['temper'] else
                       r[0] > old['q'] and r[2 if heat['mode'] == 'power' else 3] > old['pow' if heat['mode'] == 'power' else 'dur'])
                       for r in changes)
    if success and verified:
        plan['phase'] = 'ready'
        plan['lastResult'] = msg
        for k in ('reason', 'blocked', 'graphToken'):
            plan.pop(k, None)
        workplans.note(plan, 'Проверено: ' + plan['steps'][0]['label'])
        return
    if end and end.get('state') == 'failed' and proof['kind'] == 'heat' and 'shattered in the water' in msg:
        # The game broke the piece in the water (its shatter chance, Quench.cs): it is gone, nothing is left to look
        # over — a new one is forged from the next ingot, as «ковать» promises the smith (21.10 20:28 Михаил's cleaver
        # head stood the order in review for good, and his agent with it). Several in a row stop it for a look after all.
        plan['shattered'] = int(plan.get('shattered') or 0) + 1
        if plan['shattered'] <= REFORGE_SHATTERED:
            plan['phase'] = 'ready'
            for k in ('reason', 'blocked', 'graphToken'):
                plan.pop(k, None)
            workplans.note(plan, 'Раскололась в воде (%d-й раз): %s — кую новую' % (plan['shattered'], proof['item']))
            return
    unchanged = proof['kind'] == 'heat' and collections.Counter(map(tuple, proof['before'])) == collections.Counter(map(tuple, signatures(state, proof['item'])))
    if end and end.get('state') in ('failed', 'rejected', 'stopped') and unchanged:
        runtime.block(plan, 'Закалка ждёт: ' + msg, token)
        plan['holdUntil'] = time.time() + 30
        if end['state'] == 'stopped':
            plan['paused'] = True
    else:
        runtime.block(plan, 'Нужна проверка предмета после обработки; автоматический повтор отключён. ' + msg, token, review=True)
