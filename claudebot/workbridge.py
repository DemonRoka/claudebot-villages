"""Connect role-selected grid crafts to the common durable planner.

The profession still chooses the job and verifies its domain-specific result.
The common engine owns prerequisites, resource requests and physical execution.
"""
import copy
import json
from pathlib import Path
import re
import time

import workplans
import workplan_runtime as runtime


HOOKS = {}


def routine_path(data, bot):
    return workplans.path(data, bot).with_name('workplan-routine.json')


def routine_read(data, bot):
    path = routine_path(data, bot)
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def publish(data, entry, order, metadata):
    """The specialised controller's native action uses the same write-ahead journal.

    Its callback and physical checkpoint remain with the domain controller.
    The secondary channel cannot overwrite an explicit common work order.
    """
    import ctl
    import workplaces
    bot = int(entry['id'])
    with workplaces._lock(data, bot):
        previous = routine_read(data, bot)
        if previous.get('job'):
            end = workplans.event_for(data, entry, previous['job'])
            if not end:
                raise ValueError('Предыдущий этап ещё не подтверждён; второй приказ запрещён.')
        pending = workplans.read(data, bot)
        if pending.get('job'):
            raise ValueError('Тело занято общим делом.')
        current = next(iter(pending.get('steps', [])[pending.get('index', 0):]), {})
        # A cancelled or finished plan keeps its resumeStep but holds no workpiece any more (21.10 Михаил: the copper nails
        # cancelled on 18.10 refused every head of the player's picks and hoes, and «дело продолжить» does not go on with it).
        live = pending.get('phase') not in workplans.TERMINAL
        if live and (pending.get('paused') or pending.get('resumeStep')) and current.get('order', {}).get('do') == 'smith' and order.get('do') == 'smith':
            raise ValueError('Заготовка сохранена в общем деле; ковка продолжится через «дело продолжить».')
        oid = 'r' + str(time.time_ns())
        source = dict(metadata, id=oid, at=time.time())
        source.pop('bot', None)
        plan = dict(version=1, id=oid, channel='routine', name=metadata['label'],
                    phase='ready', index=0, created=time.time(),
                    steps=[dict(label=metadata['label'], proof=dict(kind='specialist'))],
                    originRoutine=source)
        order = dict(order, id=oid)
        state = ctl.read_json(str(Path(data) / entry['state'])) or {}
        workplans.submit(data, bot, entry, plan, order, dict(kind='specialist'), state, 'specialist')
        return oid


def settled(rt, job, end):
    p = routine_read(rt.data, rt.id)
    if not p.get('job') or p['job']['id'] != job.get('id'):
        return
    p['result'] = end
    p.pop('job', None)
    good = end.get('state') in ('done', 'ok') and (not job.get('ok') or re.search(job['ok'], end.get('msg', '')))
    good = good or (end.get('state') == 'failed' and job.get('fine') and re.search(job['fine'], end.get('msg', '')))
    p['phase'] = 'done' if good else 'waiting'
    p['index'] = 1 if good else 0
    p['reason'] = None if good else end.get('msg', end.get('state'))
    workplans.save(rt.data, rt.id, p)


def reconcile(brain):
    """Restore the role checkpoint if the panel died just after publishing an order."""
    rt = brain.routine
    if rt is None or rt.busy():
        return
    try:
        p = routine_read(brain.runner.data, brain.id)
        job = p.get('job')
        if not job:
            return
        # One exact native id, never replay a command whose publication is uncertain.
        if job['stage'] == 'prepared':
            if rt.paused():
                return
            workplans.publish(brain.runner.data, brain.id, p)
        current = rt.st.get('job')
        if current and current.get('id') != job['id']:
            raise ValueError('Два различных незавершённых этапа; требуется сверка.')
        if not current:
            receipt = rt.st.get('workReceipt') or {}
            if receipt.get('id') == job['id']:
                settled(rt, p['originRoutine'], receipt)
                return
            rt.st['job'] = copy.deepcopy(p['originRoutine'])
            rt.save()
        end = workplans.event_for(brain.runner.data, brain.entry, job)
        workplans.save(brain.runner.data, brain.id, p)
        if end:
            rt.on_event(end, brain)
    except Exception as exc:
        brain.error = 'журнал распорядка: ' + str(exc)


def promote(rt, ctx, deed):
    if not deed.argv or deed.argv[0] != 'craft' or deed.hold is not None:
        return False
    state = ctx.state()
    if state.get('workRecipeBook') != 1:
        return False
    args = dict(a.split('=', 1) for a in deed.argv[1:] if '=' in a)
    if set(args) - {'what', 'n'} or not args.get('what'):
        return False
    import ctl
    import workgraph
    code = ctl.CRAFT_WORDS.get(args['what'], args['what']).removeprefix('game:')
    book = workgraph.catalog(ctx.data)
    if not any(r['output'] == code for r in book):
        return False                  # a specialised process keeps its own adapter
    old = workplans.read(ctx.data, ctx.id)
    if old and old['phase'] not in workplans.TERMINAL:
        return False
    amount = int(args.get('n', 1))
    if not 1 <= amount <= 64:
        return False
    target = runtime.quantity(runtime.inventory(state), code) + amount
    origin = dict(key=deed.key, label=deed.label, argv=deed.argv, ok=deed.ok,
                  quiet=deed.quiet, claim=deed.claim, fine=deed.fine,
                  at=time.time(), pos=ctx.pos())
    plan = workplans.create(ctx.data, ctx.id, deed.label,
        [dict(label='проверить готовые вещи и цепочку', proof=dict(kind='supplies'))],
        goal=dict(item=code, n=target), originRoutine=origin)
    HOOKS[plan['id']] = (deed.done, deed.fail)
    rt.note('общее дело: ' + deed.label)
    rt.save()
    return True


def finish(brain, plan):
    """Apply the old continuation only after the new journal proves the output."""
    if not plan.get('originRoutine') or plan.get('originApplied') or plan['phase'] not in workplans.TERMINAL:
        return
    rt = brain.routine
    if rt is None:
        return
    rt.take_outside()
    if rt.st.get('workplanApplied') == plan['id']:
        plan['originApplied'] = True
        return
    if plan['phase'] == 'done':
        import routine
        origin = copy.deepcopy(plan['originRoutine'])
        origin['id'] = 'wp-origin-' + plan['id']
        hook = HOOKS.pop(plan['id'], (None, None))[0]
        if hook:
            routine.DONE[(brain.id, origin['id'])] = hook
        rt._done(origin, plan.get('lastResult', 'Результат подтверждён свежим инвентарём.'))
    else:
        # An explicitly cancelled craft must not be silently reinstated by its role.
        rt.st['aside'][plan['originRoutine']['key']] = time.time() + 3600
        HOOKS.pop(plan['id'], None)
    rt.st['workplanApplied'] = plan['id']
    rt.save()
    plan['originApplied'] = True


def required(ctx):
    """Keep only materials of the active common plan during ordinary bag cleanup."""
    p = workplans.read(ctx.data, ctx.id)
    if not p or p['phase'] in workplans.TERMINAL:
        return {}
    if p.get('process') == 'pickle' and (p.get('barrelState') or {}).get('sealed'):
        # Fermenting for 336 game hours: nothing is needed from the bag until the take (14.10 SB42452: the sealed
        # plan's last step still named the vegetables, and all of Ждана's turnips and salt were held in a full bag).
        return {}
    patterns = list(p.get('reservedPatterns') or [])
    for s in p['steps'][p['index']:]:
        patterns += [n['item'] for n in s.get('needs', [])] + s.get('tools', [])
        if s.get('proof', {}).get('item'):
            patterns.append(s['proof']['item'])
    for lst in (p.get('fetch') or {}).values():      # what the step's failures fetched from the stores (planfetch.py)
        patterns += [r['item'] for r in lst]
    if p.get('goal'):
        patterns.append(p['goal']['item'])
    if p.get('resumeStep') or p.get('paused'):
        patterns.append('workitem')  # unfinished shapes must survive routine bag cleanup
    return {code: n for code, n in runtime.inventory(ctx.state()).items()
            if any(runtime.matches(code, word) for word in patterns)}
