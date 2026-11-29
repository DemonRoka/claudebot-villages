"""Durable, role-independent work orders. No body commands or global ctl context here.

A job is journalled before its inbox file becomes visible. An uncertain consumed
command is reconciled, never blindly submitted a second time. Only adapters with
an explicit resumption contract may continue partially executed production.
"""
import copy
import json
import os
from pathlib import Path
import time
import uuid

import jsonio
import workplaces

TERMINAL = {'done', 'cancelled'}
EVENT_END = {'done', 'ok', 'failed', 'rejected', 'stopped'}


def path(data, bot):
    return Path(data) / 'claudebots' / str(bot) / 'brain/workplan.json'


REPLACE_TRIES = 10          # os.replace attempts; sleeps .05*n s between them: ~2.2 s in all
READ_TRIES = 10             # opens of a journal another process is replacing right now


def read_text(p):
    """The journal's text. A reader that opens the file in the instant another process swaps it in (os.replace) gets
    «[Errno 13] Permission denied» on Windows (a sharing violation the C runtime reports as EACCES, no winerror): the
    next try sees the new complete file, so wait a little and open again (21.11 e265: a resident's whole turn died on
    it). A file that stays closed to us for ~2 s is a real error."""
    for attempt in range(READ_TRIES):
        try:
            return Path(p).read_text(encoding='utf-8')
        except PermissionError:
            if attempt == READ_TRIES - 1:
                raise
            time.sleep(.05 * (attempt + 1))


def read(data, bot):
    p = path(data, bot)
    if not p.exists():
        return {}
    value = json.loads(read_text(p))
    if not isinstance(value, dict) or value.get('version') != 1 or not isinstance(value.get('steps'), list):
        raise ValueError('Журнал дела повреждён; сохранён для проверки, новое дело не запускается.')
    return value


def atomic(p, value):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        # Windows readers/scanners can briefly hold the destination without
        # FILE_SHARE_DELETE. Keep the complete temporary journal and retry the
        # rename; never truncate the previous durable checkpoint.
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(tmp, p)
                break
            except PermissionError as exc:
                if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(.05 * (attempt + 1))
    finally:
        if tmp.exists():
            tmp.unlink()


def save(data, bot, plan):
    plan['updated'] = time.time()
    if plan.get('checkpoint'):
        checkpoint(plan)
    target = path(data, bot)
    if plan.get('channel') == 'routine':
        target = target.with_name('workplan-routine.json')
    atomic(target, plan)


def note(plan, line):
    plan.setdefault('log', []).append([round(time.time(), 2), line])
    del plan['log'][:-40]


STACK = 'workplan-stack.json'
STACK_MAX = 4


def stack(data, bot):
    """The plans set aside for a nested one, the last on top."""
    p = path(data, bot).with_name(STACK)
    return jsonio.read(p, [], kind=list)


def resume_parent(data, bot, child):
    """A nested plan ended: the one it was nested in comes back (ready to look again). The parent or None."""
    rows = stack(data, bot)
    if not rows:
        return None
    parent = rows.pop()
    atomic(path(data, bot).with_name(STACK), rows)
    parent['phase'] = 'ready'
    for k in ('blocked', 'graphToken', 'reason', 'holdUntil'):
        parent.pop(k, None)
    note(parent, 'вернулся к делу после вложенного «%s» (%s)' % (child.get('name'), child.get('phase')))
    save(data, bot, parent)
    return parent


def create(data, bot, name, steps, ready=True, nest=False, **extra):
    """A new plan. nest: an open plan that waits (no order of its body running: materials, a station, a helper) is set
    aside for this one and comes back by itself when this one ends (Пакет Ж: `дело` inside an occupation or a goal —
    a tool wanted for the chain, a leaf's own small chain), not «Уже есть дело»."""
    if not steps or len(steps) > 32:
        raise ValueError('Нужно от 1 до 32 этапов.')
    with workplaces._lock(data, bot):
        old = read(data, bot)
        if old and old.get('phase') not in TERMINAL:
            rows = stack(data, bot)
            if not nest or old.get('job') or len(rows) >= STACK_MAX:
                raise ValueError('Уже есть дело «%s»: сначала закончи или отмени его.' % old['name'])
            atomic(path(data, bot).with_name(STACK), rows + [old])
            extra.setdefault('parent', old.get('id'))
            extra.setdefault('parentName', old.get('name'))
            old = None
        if old:
            atomic(path(data, bot).parent / ('workplan-last.json'), old)
        plan = dict(version=1, id=uuid.uuid4().hex[:12], name=str(name)[:80],
                    phase='ready' if ready else 'draft', index=0, steps=copy.deepcopy(steps),
                    created=time.time(), **extra)
        save(data, bot, plan)
        return plan


def checkpoint(plan):
    """Small durable handoff, updated as the final receipt is reconciled."""
    old = plan.get('checkpoint') or {}
    step = next(iter(plan['steps'][plan['index']:]), {})
    job = plan.get('job') or {}
    remaining = [s['label'] for s in plan['steps'][plan['index']:]]
    if plan['phase'] in TERMINAL:
        remaining = []
    elif plan.get('goal') and not job and not plan.get('resumeStep') and plan.get('lastCompletedStep') == step.get('label'):
        remaining = ['сверить оставшуюся цепочку до цели %s ×%s' % (plan['goal']['item'], plan['goal']['n'])]
    plan['checkpoint'] = dict(at=old.get('at', time.time()), updated=time.time(),
        stage=step.get('label'), phase=plan['phase'], settling=bool(job),
        completed=plan.get('completed', plan['index']), goal=copy.deepcopy(plan.get('goal')),
        remaining=remaining,
        progress=job.get('progress') or old.get('progress'),
        reason=plan.get('reason'), lastResult=plan.get('lastResult'),
        resume=bool(plan.get('resumeStep')), order=copy.deepcopy(job.get('order') or old.get('order')))


def report(data, bot):
    p = read(data, bot)
    if not p:
        return 'Нет записанного дела.'
    c = p.get('checkpoint') or {}
    lines = [brief(data, bot)]
    if c.get('settling'):
        lines.append('Остановка запрошена; жду квитанцию и свежий осмотр. Итог ещё не подтверждён.')
    if c.get('progress'):
        lines.append('Последнее наблюдение: ' + str(c['progress'].get('msg', '')))
    if c.get('remaining'):
        lines.append('Осталось: ' + '; '.join(c['remaining'][:8]))
    if p.get('goal') and p.get('graphSummary'):
        lines.append('Цель остаётся прежней; полный расчёт оставшейся цепочки: «дело цепочка».')
    if c.get('resume'):
        lines.append('Продолжение сохранённого этапа, без повторной подготовки уже заложенного сырья.')
    return '\n'.join(lines)


def control(data, bot, action, expected_id=None, entry=None):
    with workplaces._lock(data, bot):
        p = read(data, bot)
        if expected_id is not None and p.get('id') != expected_id:
            raise ValueError('Заказ изменился. Обновите список.')
        if not p:
            raise ValueError('Нет записанного дела.')
        if p['phase'] in TERMINAL:
            return p
        if action == 'stop':
            p['paused'] = True
            p['stopRequested'] = True
            p['checkpoint'] = p.get('checkpoint') or {'at': time.time()}
            p['reason'] = 'Остановка запрошена; продолжение только по «дело продолжить».'
            save(data, bot, p)  # pause durable before any body command is published
            if entry:
                stop_current(data, bot, entry, p)
        elif action == 'pause':
            p['paused'] = True
        elif action == 'cancel':
            # Active commands settle normally; never discard their receipts.
            p['cancel'] = True
            if not p.get('job'):
                p['phase'] = 'cancelled'
        elif action == 'resume':
            if p.get('stopRequested') and p.get('job'):
                raise ValueError('Остановка ещё сверяется; дождись отчёта «дело отчёт».')
            step = p['steps'][p['index']] if p['index'] < len(p['steps']) else {}
            if p['phase'] == 'review' and p.get('goal') and not p.get('job') and not (
                    (step.get('order') or {}).get('resumeOnly') or (step.get('order') or {}).get('resume')):
                # A goal is planned from what there is (the bag and the stores) each step: going on is what «a new one by
                # the actual remainder» would be, without losing the deed (Железный Брод №50: refused, it stood all night).
                p['phase'] = 'ready'
                p.pop('resumeStep', None)
                p.pop('reason', None)
                note(p, 'Продолжено по фактическому остатку: цепочка пересчитывается заново.')
            if p['phase'] == 'review':
                raise ValueError('Итог действия неизвестен: осмотри остаток; повтор запрещён. Можно отменить дело и составить новое по фактическому остатку.')
            p.pop('paused', None)
            p['phase'] = 'ready' if p['phase'] == 'draft' else p['phase']
            p.pop('blocked', None)
            p.pop('stopRequested', None)
            p.pop('stopCommand', None)
        else:
            raise ValueError('Неизвестное действие с делом.')
        save(data, bot, p)
        return p


def stop_current(data, bot, entry, plan):
    """Repeatable targeted stop; a late/replayed file cannot stop a different job."""
    job = plan.get('job')
    if not job:
        return
    if job['stage'] == 'prepared':
        plan.pop('job')  # never published, no material could have been consumed
        plan['phase'] = 'ready'
        return
    import ctl
    state = ctl.read_json(str(Path(data) / entry['state'])) or {}
    if state.get('workCheckpoint') != 1:
        plan['reason'] = 'Пауза сохранена; для немедленной адресной остановки нужен обновлённый мод.'
        return
    command = plan.get('stopCommand')
    if not command:
        oid = 'wp-stop-' + uuid.uuid4().hex
        command = dict(file=str(Path(job['file']).with_name('%d-%s.json' % (time.time_ns() // 1_000_000, oid))),
                       order=dict(id=oid, do='stop', target=job['id']))
        plan['stopCommand'] = command
        save(data, bot, plan)
    if not command.get('sent'):
        atomic(command['file'], command['order'])
        command['sent'] = True


def append(data, bot, step):
    with workplaces._lock(data, bot):
        p = read(data, bot)
        if p.get('phase') != 'draft' or len(p['steps']) >= 32:
            raise ValueError('Этапы добавляются в новое дело до команды «дело пуск».')
        p['steps'].append(copy.deepcopy(step))
        save(data, bot, p)


def brief(data, bot):
    p = read(data, bot)
    if not p:
        import workbridge
        native = workbridge.routine_read(data, bot)
        if native:
            return 'Этап распорядка «%s»: %s%s' % (native['name'], native['phase'],
                '; '+str(native['reason']) if native.get('reason') else '')
        return ''
    i = p['index']
    step = p['steps'][i] if i < len(p['steps']) else {}
    phase = 'пауза' if p.get('paused') else {
        'draft': 'составляется', 'ready': 'готово к работе', 'working': 'работает',
        'waiting': 'ждёт условий', 'review': 'нужна проверка остатка',
        'done': 'выполнено и проверено', 'cancelled': 'отменено'}.get(p['phase'], p['phase'])
    if p.get('goal'):
        return 'Дело «%s»: %s; цель %s ×%s; проверенных действий %s%s%s' % (
            p['name'], phase, p['goal']['item'], p['goal']['n'], p.get('completed', 0),
            ': ' + step['label'] if step else '', '. ' + str(p.get('reason')) if p.get('reason') else '')
    return 'Дело «%s»: %s; этапов %d/%d%s%s' % (
        p['name'], phase, i, len(p['steps']), ': ' + step['label'] if step else '',
        '. ' + str(p.get('reason', '')) if p.get('reason') else '')


def owns(event):
    return event.get('type') == 'task' and str(event.get('id', '')).startswith('wp-')


def body_owned(data, bot):
    return bool(read(data, bot).get('job'))


def submit(data, bot, entry, plan, order, proof, state, context):
    if plan.get('zone'):
        import zones
        if not zones.gate(data, bot, plan):
            save(data, bot, plan)
            return
        plan.pop('zoneSurvey', None)
    order = copy.deepcopy(order)
    if order.get('do') == 'kiln' or any(isinstance(s, dict) and s.get('do') == 'kiln' for s in order.get('steps') or []):
        # A pit only at the village's place for firing, never next to another or a burnable (13.11 e67 «Проба»: the plan's kiln
        # went «to the spot, then kiln» and the mod dug it beside the body — a dozen pits 1–2 cells apart, «too close» retried
        # for an hour): the pit is named here, from the place's free slots; none — the plan waits with the words why.
        try:
            import routine
            import kilnsite
            order = kilnsite.assign(routine.Ctx(data, bot, [entry]), order, site=False)
        except Exception as ex:      # noqa: BLE001 — not in a village, or nothing known: the order as it was
            if type(ex).__name__ == 'Refused':
                plan['phase'] = 'waiting'
                plan['reason'] = str(ex)
                plan.setdefault('waitingSince', time.time())
                save(data, bot, plan)
                return
    order['id'] = order.get('id') if plan.get('channel') == 'routine' else 'wp-' + uuid.uuid4().hex
    if not order['id']:
        raise ValueError('Нет номера рабочего приказа.')
    order['ifidle'] = True
    workplaces.enrich(order, data, bot, state)
    inbox = Path(data) / entry['in']
    # Explicit absolute paths cannot escape the bot's configured data tree.
    if not inbox.resolve().is_relative_to(Path(data).resolve()):
        raise ValueError('Очередь вне данных бота.')
    name = '%d-%s.json' % (time.time_ns() // 1_000_000, order['id'])
    events = Path(data) / entry['events']
    offset = max(0, events.stat().st_size - 8192) if events.exists() else 0
    job = dict(id=order['id'], order=order, proof=proof, context=context,
               file=str(inbox / name), at=time.time(), offset=offset, stage='prepared')
    plan['job'] = job
    plan['phase'] = 'working'
    plan.pop('reason', None)
    save(data, bot, plan)                 # crash before publication: definitely safe to publish once
    publish(data, bot, plan)


def publish(data, bot, plan):
    job = plan['job']
    if job['stage'] != 'prepared':
        return
    # Mark the uncertain window BEFORE exposing the file. If publication fails,
    # recovery requires evidence; it cannot assume the server didn't consume it.
    job['stage'] = 'published'
    save(data, bot, plan)
    atomic(job['file'], job['order'])


LOST_AFTER = 300       # an order with no word of it this long, its file gone and the body at something else: lost


def event_for(data, entry, job):
    import ctl
    events, offset = ctl.read_events(str(Path(data) / entry['events']), job['offset'])
    job['offset'] = offset
    for e in events:
        if e.get('id') != job['id']:
            continue
        if e.get('state') in EVENT_END:
            job['end'] = e
        elif e.get('state') == 'progress':
            job['progress'] = e
    if not job.get('end') and lost(data, entry, job):
        # 14.10: Нарам's «вернуться с разведки» was written at 12:00:16 as the server went down; the mod clears stale
        # orders at its start without a word, and the routine waited six hours for it (road 607 stood, e95).
        job['end'] = dict(type='task', id=job['id'], do=(job.get('order') or {}).get('do'), state='failed', t=time.time(),
                          msg='lost: the order never reached the body (cleared at a server start); give it again if still wanted')
    return job.get('end')


def lost(data, entry, job):
    """A published order the body never took: its file is gone from the bot's in/ folder (read, or cleared at a server
    start), nothing came of it for LOST_AFTER seconds, and a fresh state shows the body at no task of this id."""
    import ctl
    if job.get('stage') != 'published' or not job.get('file') or Path(job['file']).exists():
        return False
    at = float(job.get('at') or 0)
    if time.time() - at < LOST_AFTER:
        return False
    st = ctl.read_json(str(Path(data) / entry['state'])) or {}
    if time.time() - float(st.get('ts') or 0) > 30 or float(st.get('ts') or 0) < at:
        return False                # (no fresh look at the body)
    body = st.get('bot') or {}
    task = str(body.get('task') or '')
    return job['id'] not in task.split(':')[0].split() and not any(job['id'] in str(q) for q in body.get('queue') or [])
