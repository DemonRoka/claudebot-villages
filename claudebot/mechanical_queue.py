"""Persisted FIFO commissions. Journal identity bridges a crash during activation."""
from pathlib import Path
import time
import uuid
import json
import ctl
import workplans
import workplaces
import mechanical_orders as orders


def path(data):
    return Path(data) / 'claudebots/mechanical-queue.json'


def read(data):
    value = json.loads(path(data).read_text(encoding='utf-8')) if path(data).exists() else None
    if value is not None and (value.get('version') != 1 or not isinstance(value.get('items'), list)):
        raise ValueError('Очередь повреждена; требуется проверка.')
    return value or dict(version=1, items=[])


def add(data, args, players):
    spec = orders.create(data, args, players, prepare_only=True)
    import mechanical_preview
    estimate = mechanical_preview.preview(data, args, players)['current']['resources']
    with workplaces._lock(data, 'mechanical-queue'):
        queue = read(data)
        token = str(args.get('requestId') or uuid.uuid4().hex)
        old = next((r for r in queue['items'] if r.get('requestId') == token), None)
        if old:
            return old
        if sum(r['phase'] in ('queued', 'running', 'review') for r in queue['items']) >= 200:
            raise ValueError('В очереди уже 200 заказов. Дождитесь выполнения части заказов.')
        row = dict(id=uuid.uuid4().hex[:12], requestId=token, bot=int(args['bot']), spec=spec,
                   phase='queued', created=time.time(), estimate=estimate)
        queue['items'].append(row)
        workplans.atomic(path(data), queue)
        return row


def cancel(data, ident):
    with workplaces._lock(data, 'mechanical-queue'):
        queue = read(data)
        row = next(r for r in queue['items'] if r['id'] == ident)
        if row['phase'] not in ('queued', 'review'):
            raise ValueError('Заказ уже запущен. Обновите карточку для управления исполнением.')
        row['phase'] = 'cancelled'
        workplans.atomic(path(data), queue)
        return row


def advance(data, busy=()):
    if not path(data).exists():
        return
    with workplaces._lock(data, 'mechanical-queue'):
        queue = read(data)
        before = repr(queue)
        bots = {b['id'] for b in orders.entries(data) if not b.get('removing')}
        for bot in bots:
            current = workplans.read(data, bot)
            for row in queue['items']:
                if row['bot'] != bot or row['phase'] not in ('queued', 'running'):
                    continue
                if current.get('queueId') == row['id']:
                    row['phase'] = current.get('phase') if current.get('phase') in workplans.TERMINAL else 'running'
                    row['delivered'] = (current.get('mechanical') or {}).get('delivered', 0)
                elif row['phase'] == 'running':
                    row.update(phase='review', reason='Журнал исполнителя сменился; повторный запуск остановлен.')
            if bot in busy or current.get('job') or (current and current.get('phase') not in workplans.TERMINAL):
                continue
            if current.get('mechanical') and not current.get('mechanicalSettled'):
                continue
            if any(r['bot'] == bot and r['phase'] == 'review' for r in queue['items']):
                continue
            row = next((r for r in queue['items'] if r['bot'] == bot and r['phase'] == 'queued'), None)
            if row:
                # If saving the queue fails, the queueId in the durable plan prevents a replay.
                workplans.create(data, bot, queueId=row['id'], **row['spec'])
                row['phase'] = 'running'
        if repr(queue) != before:
            workplans.atomic(path(data), queue)


def cards(data):
    names = {b['id']: b['name'] for b in orders.entries(data)}
    out = []
    for row in read(data)['items']:
        if row['phase'] == 'running':
            continue
        spec, meta = row['spec'], row['spec']['mechanical']
        out.append(dict(id=row['id'], bot=row['bot'], worker=names.get(row['bot'], str(row['bot'])),
                        name=meta['label'], item=spec['goal']['item'], quantity=meta['quantity'], unit=orders.unit(spec['goal']['item']),
                        recipient=(meta.get('recipient') or {}).get('name'), heat=spec.get('heat'),
                        phase=row['phase'], queued=True, mechanical=True, delivered=row.get('delivered', 0),
                        reason=row.get('reason'), log=[]))
    return out[-300:]
