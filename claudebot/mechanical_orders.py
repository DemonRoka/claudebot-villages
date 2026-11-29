"""Panel commissions over the existing durable recipe engine, without a model.

One active common plan per worker. The panel owns only plans explicitly marked
mechanical; neither the global agent switch nor the worker's brain is changed.
"""
from pathlib import Path
import re
import time
from types import SimpleNamespace

import ctl
import jsonio
import recipebook
import workplans
import workplan_runtime as runtime
import workplaces
import heat_orders


def entries(data):
    return (ctl.read_json(str(Path(data) / 'claudebots/bots.json')) or {}).get('bots') or []


def active(data, bot):
    p = workplans.read(data, bot)
    return bool((p.get('mechanical') or p.get('zone')) and (p.get('job') or p.get('phase') not in workplans.TERMINAL))


def holds_body(data, bot):
    """An active commission the worker is carrying on. One stood in review waits for a decision — the resident's
    («ковать снять», «ковать заново», «дело отмена») or the admin's — so its resident is free to make it (21.10 Михаил's
    cleaver in review from 20:28 held his agent mute)."""
    p = workplans.read(data, bot)
    return active(data, bot) and not (p.get('phase') == 'review' and not p.get('job'))


def recipients(data, players):
    out = [dict(key='bot:' + str(b['id']), name=b['name'], kind='bot', id=b['id'])
           for b in entries(data) if not b.get('removing')]
    out += [dict(key='player:' + p['uid'], name=p['name'], kind='player', uid=p['uid'])
            for p in players if p.get('uid') and p.get('name')]
    return out


def known_players(data, players=()):
    """The players given (a bot's state: those online now) and every player the server knows (Playerdata/playerdata.json,
    as the panel's «Крафт» lists them): 17.10 15:40, e160 — «ковать ножницы 3 для PlayerA» by a thread found no recipient
    while the player was not in the bot's list of players about."""
    out, seen = [], set()
    for p in list(players or []):
        if p.get('uid') and p.get('name') and p['uid'] not in seen:
            seen.add(p['uid'])
            out.append(dict(name=p['name'], uid=p['uid']))
    rows = jsonio.read(Path(data) / 'Playerdata' / 'playerdata.json', [], kind=list, encoding='utf-8-sig')
    for x in rows:
        uid, name = x.get('PlayerUID'), x.get('LastKnownPlayername')
        if uid and name and uid not in seen:
            seen.add(uid)
            out.append(dict(name=name, uid=uid))
    return out


def unit(code):
    return 'л' if (code or '').split(':')[-1].split('-')[0].endswith('portion') else 'шт.'


def products(data, query=''):
    book = recipebook.load(data)
    codes = book.matches(query) if query.strip() else sorted(book.outputs, key=lambda c: (book.names.get(c, c), c))
    codes = [c for c in codes if c in book.outputs]
    heat = heat_orders.catalog(data)
    return dict(products=[dict(code=c, name=book.names.get(c, c), heat=c in heat, unit=unit(c)) for c in codes[:100]], total=len(codes))


def create(data, args, players, prepare_only=False):
    bot = int(args.get('bot', 0))
    entry = next((b for b in entries(data) if b['id'] == bot and not b.get('removing')), None)
    if not entry:
        raise ValueError('Выберите существующего исполнителя.')
    raw_n = args.get('n', 1)
    if isinstance(raw_n, bool) or not str(raw_n).isdigit() or not 1 <= int(raw_n) <= 256:
        raise ValueError('Количество — целое число от 1 до 256.')
    n = int(raw_n)
    code = str(args.get('item', ''))
    book = recipebook.load(data)
    if code not in book.outputs:
        raise ValueError('Выберите изделие из каталога рецептов.')
    heat = heat_orders.configure(data, code, args.get('heat'), args.get('cycles', 1))
    recipient = None
    if args.get('recipient'):
        recipient = next((p for p in recipients(data, players) if p['key'] == args['recipient']), None)
        if not recipient:
            raise ValueError('Получатель больше не найден. Обновите список.')
        if recipient['key'] == 'bot:' + str(bot):
            recipient = None
    state = ctl.read_json(str(Path(data) / entry['state'])) or {}
    if '~' in code and state.get('foodVariants')!=1:
        raise ValueError('Исполнитель ещё не получил поддержку выбора начинки. Дождитесь обновления состояния сервера.')
    if state.get('workRecipeBook') != 1:
        raise ValueError('Исполнитель ещё не получил каталог рецептов от сервера.')
    # create() checks and locks the shared plan, so another UI/agent cannot overwrite it.
    spec = dict(name='Заказ: %s ×%d %s' % (book.names.get(code, code), n, unit(code)),
        steps=[dict(label='рассчитать цепочку', proof=dict(kind='supplies'))],
        goal=dict(item=code, n=n), mechanical=dict(quantity=n, recipient=recipient, delivered=0,
            label=book.names.get(code, code), unit=unit(code)), heat=heat, graphSummary='Цепочка будет рассчитана по доступным материалам.')
    if prepare_only:
        return spec
    return workplans.create(data, bot, **spec)


def control(data, args):
    bot = int(args.get('bot', 0))
    p = workplans.read(data, bot)
    if not p.get('mechanical') or p.get('id') != args.get('id'):
        raise ValueError('Заказ изменился. Обновите список.')
    return workplans.control(data, bot, str(args.get('op')), expected_id=args['id'])


def recipient_now(data, recipient, worker):
    """The native give resolves names. Check the selected identity and ambiguity first."""
    now = time.time()
    bots = entries(data)
    live = ctl.read_json(str(Path(data) / 'admin-players.json')) or {}
    players = live.get('players') or [] if now - float(live.get('ts') or 0) < 15 else []
    if recipient['kind'] == 'bot':
        target = next((b for b in bots if b['id'] == recipient['id'] and not b.get('removing')), None)
        state = ctl.read_json(str(Path(data) / target['state'])) if target else None
        if not state or not state.get('bot') or now - float(state.get('ts') or 0) > 10:
            return None, 'Получатель сейчас вне мира; готовое остаётся у исполнителя.'
        name = target['name']
        if any(p.get('name', '').casefold() == name.casefold() for p in players):
            return None, 'У игрока и бота одинаковое имя; выдача ждёт уточнения имени.'
    else:
        target = next((p for p in players if p.get('uid') == recipient['uid']), None)
        if not target:
            return None, 'Получатель не в игре; готовое остаётся у исполнителя.'
        name = target['name']
    if recipient['kind'] == 'bot' and sum(b['id'] != worker and b.get('name', '').casefold() == name.casefold() for b in bots) != 1:
        return None, 'Неоднозначное имя получателя; выдача ждёт уточнения имени.'
    return name, None


def delivery_step(data, bot, plan, inv):
    meta, goal = plan.get('mechanical') or {}, plan['goal']
    if not meta.get('recipient'):
        return None
    remaining = meta['quantity'] - meta.get('delivered', 0)
    if not meta.get('deliveryStarted') and inv.get(goal['item'], 0) < remaining:
        return None
    meta['deliveryStarted'] = True
    if inv.get(goal['item'], 0) < remaining:
        plan['phase'] = 'review'
        plan['reason'] = 'Часть готового исчезла до выдачи. Нужна проверка; повторное изготовление не запущено.'
        return dict(label=plan['reason'], why='wait', proof=dict(kind='handover'))
    name, reason = recipient_now(data, meta['recipient'], bot)
    if reason and AWAY.search(reason):
        since = meta.setdefault('awaySince', time.time())
        if time.time() - float(since) >= AWAY_STASH:
            return stash_step(data, bot, plan, inv, remaining)
    else:
        meta.pop('awaySince', None)
    if reason:
        return dict(label=reason, why='wait', proof=dict(kind='handover'), retryEvery=10)
    order = dict(do='give', player=name, what='=' + goal['item'], n=remaining)
    if goal['item'].split('-')[0].endswith('portion'):
        order.update(do='liquidgive',n=min(10,remaining))
    if plan.get('heat'):
        order['heatRequirement'] = heat_orders.requirement(goal['item'], plan['heat'])
    return dict(label='передать %s: %s ×%d' % (name, meta['label'], remaining),
        order=order,
        proof=dict(kind='handover', name=name, item='=' + goal['item'], target=remaining,
                   beforeBag=inv.get(goal['item'], 0)), retryEvery=15, goalFinal=True)


# The recipient not in the game (or out of the world) this long: what was made is hung on a rack by the workshop's forge
# (the game's own racks, the player takes it from there), else put into a chest near it, and the commission ends, said
# where. 22.10 e438: Михаил's two tongs for the player waited from 00:05 to 10:0x for him to come into the game, the
# commission held the body all that time — the routine's pickaxes and hoes stood, his orders were refused; the player: «клещи
# и другие новые готовые инструменты можешь повесить на стену, я потом сам возьму».
AWAY_STASH = 600
AWAY = re.compile(r'не в игре|вне мира')


def stash_step(data, bot, plan, inv, remaining):
    meta, item = plan['mechanical'], plan['goal']['item']
    hang = 'hang' not in (meta.get('stashTried') or [])
    if hang:
        order = dict(do='hang', what='=' + item, r=12)
        try:
            import errands
            forge = (errands.load(data, bot).get('workshop') or {}).get('forge')
        except Exception:       # noqa: BLE001 — no workshop known: the racks about the worker
            forge = None
        if forge and len(forge) >= 3:
            order['pos'] = [forge[0] + .5, forge[1], forge[2] + .5]
        label = 'Получатель не пришёл: повесить на стойку у мастерской: %s ×%d' % (meta['label'], remaining)
    else:
        order = dict(do='store', what='=' + item, n=remaining)
        label = 'Получатель не пришёл: убрать в сундук рядом: %s ×%d' % (meta['label'], remaining)
    return dict(label=label, order=order,
                proof=dict(kind='stash', how='hang' if hang else 'store', item='=' + item, target=remaining,
                           beforeBag=inv.get(item, 0)), retryEvery=15, goalFinal=True)


def recover_stash(plan, state, end, token):
    """The end of a stash_step: counted as handed over where it lies (said in the plan's reason, the resident tells the
    recipient); a rack that took none (no free hook, not a thing for a rack) — the chest next; a chest that took none —
    review."""
    job = plan.pop('job')
    proof, meta = job['proof'], plan['mechanical']
    item = proof['item'].lstrip('=')
    msg = (end or {}).get('msg', '') or ''
    amount, where = 0, ''
    if end and end.get('state') in ('done', 'ok'):
        m = re.match(r'^hung on the racks: ([^;]*)', msg)
        if m:
            amount, where = sum(x.strip() == item for x in m[1].split(',')), 'на стойке у мастерской'
        m = re.match(r'^put (\d+) items into the container at ([-\d ]+)', msg)
        if m:
            amount, where = int(m[1]), 'в сундуке %s' % m[2].strip()
    amount = min(amount, proof['target'])
    if amount > 0:
        meta['delivered'] = meta.get('delivered', 0) + amount
        meta.setdefault('stashed', []).append('%d %s' % (amount, where))
        plan['goal']['n'] = meta['quantity'] - meta['delivered']
        plan['lastResult'] = msg
        plan.pop('graphToken', None)
        plan.pop('blocked', None)
        if plan['goal']['n'] <= 0:
            plan['phase'] = 'done'
            plan['reason'] = '%s не в игре — готовое оставлено: %s; скажи, где взять.' % (
                meta['recipient'].get('name') or 'Получатель', ', '.join(meta['stashed']))
        else:
            plan['phase'] = 'ready'
            plan.pop('reason', None)
            meta.setdefault('stashTried', []).append(proof['how'])     # the rest the next way
            plan['holdUntil'] = time.time() + 5
        workplans.note(plan, 'Оставлено для %s: %d %s; всего %d/%d.' % (
            meta['recipient'].get('name') or 'получателя', amount, where, meta['delivered'], meta['quantity']))
        return
    if proof['how'] == 'hang' and not (end and end.get('state') == 'stopped'):
        meta.setdefault('stashTried', []).append('hang')
        plan['phase'] = 'ready'
        plan['holdUntil'] = time.time() + 5
        workplans.note(plan, 'На стойку не повесить (%s) — в сундук.' % (msg or 'нет ответа'))
        return
    runtime.block(plan, 'Получатель не в игре, а оставить готовое не вышло: ' + (msg or 'нет квитанции'), token,
                  review=not (end and end.get('state') == 'stopped'))


def recover_delivery(plan, state, end, token):
    """Settle exact acknowledged transfers, including partial bot inventories.

    Dropped/unacknowledged items require review, never a second crafting run.
    """
    job = plan.pop('job')
    proof = job['proof']
    now_count = (heat_orders.count(state, proof['item'].lstrip('='), plan['heat']) if plan.get('heat')
                 else runtime.quantity(runtime.inventory(state), proof['item']))
    msg = (end or {}).get('msg', '')
    match = re.match(r'^gave ' + re.escape(proof['name']) + r' (\d+) ' +
                     re.escape(proof['item'].lstrip('=')) + r'(?:;|$)', msg)
    if end and end.get('state') in ('done', 'ok') and match and 'at their feet' not in msg:
        amount = int(match[1])
        if 0 < amount <= proof['target'] and abs(now_count - (proof['beforeBag'] - amount))<.00001:
            meta = plan['mechanical']
            meta['delivered'] += amount
            plan['goal']['n'] = meta['quantity'] - meta['delivered']
            plan['phase'] = 'done' if plan['goal']['n'] == 0 else 'ready'
            plan['lastResult'] = msg
            plan.pop('graphToken', None)
            plan.pop('blocked', None)
            plan.pop('reason', None)
            workplans.note(plan, 'Передано %s: %d; всего %d/%d.' % (proof['name'], amount, meta['delivered'], meta['quantity']))
            if plan['phase'] != 'done':
                plan['holdUntil'] = time.time() + 15
            return
    if end and end.get('state') in ('failed', 'rejected', 'stopped') and now_count == proof['beforeBag']:
        runtime.block(plan, 'Выдача ждёт: ' + msg, token)
        plan['holdUntil'] = time.time() + 15
        if end['state'] == 'stopped':
            plan['paused'] = True
        return
    runtime.block(plan, 'Выдача не подтверждена; проверьте получателя и вещи. ' + msg, token, review=True)


def orders(data):
    result = []
    names = recipebook.load(data).names
    def friendly(text):
        raw=text or ''
        if 'a bucket, jug or bowl for water' in raw or 'no container for water' in raw:
            return 'Для замеса нужна посуда для воды: ведро, кувшин или миска. Дрова не заменяют этот инструмент.'
        if 'cannot reach the water while standing on dry land' in raw:
            return 'Не удалось набрать воду с сухого берега. Нужен доступный подход к водоёму.'
        if 'no fresh water or usable lake ice' in raw:
            return 'Рядом не найдена пресная вода или подходящий лёд с доступным сухим берегом.'
        return re.sub(r'=?[a-z][a-z0-9_~-]*', lambda m: names.get(m[0].lstrip('='), m[0]), raw)
    for b in entries(data):
        try:
            p = workplans.read(data, b['id'])
        except (OSError, ValueError):
            continue
        if not p:
            continue
        meta = p.get('mechanical') or {}
        if not meta and p.get('phase') in workplans.TERMINAL:
            continue
        step = p['steps'][p['index']] if p['index'] < len(p['steps']) else {}
        result.append(dict(bot=b['id'], worker=b['name'], id=p['id'], name=p['name'], mechanical=bool(meta),
            phase=p['phase'], paused=bool(p.get('paused')), cancel=bool(p.get('cancel')), job=bool(p.get('job')),
            step=step.get('label'), reason=friendly(p.get('reason') or p.get('mechanicalWait') or p.get('heatAdvice')),
            recipient=(meta.get('recipient') or {}).get('name'), quantity=meta.get('quantity'),
            delivered=meta.get('delivered', 0), heat=p.get('heat'), chain=p.get('graphSummary'), log=p.get('log', [])[-6:],
            item=(p.get('goal') or {}).get('item'), unit=unit((p.get('goal') or {}).get('item')), queueId=p.get('queueId'),
            stageItem=(step.get('order') or {}).get('what') or (step.get('proof') or {}).get('item'),
            stageKind=(step.get('order') or {}).get('do')))
    return result


class Worker:
    """A small adapter, with no Brain/Runner construction or model calls."""
    def __init__(self, data):
        self.data = str(data)

    def tick(self, busy=()):
        import mechanical_queue
        mechanical_queue.advance(self.data, busy)
        for entry in entries(self.data):
            bot = entry['id']
            try:
                previous = workplans.read(self.data, bot)
                if entry.get('removing') or not (previous.get('mechanical') or previous.get('zone')) or previous.get('mechanicalSettled'):
                    continue
                # silent: its take goes nowhere, so the plan's notices (review, waiting) are left for the resident's own
                # brain to announce (workplan_runtime.announce), not marked told here.
                brain = SimpleNamespace(id=bot, entry=entry, runner=SimpleNamespace(data=self.data), error=None,
                    routine=SimpleNamespace(st={}, busy=lambda: False, take_outside=lambda: None, paused=lambda: False),
                    take=lambda event: None, silent=True)
                # Reconcile receipts even while paused/busy. ifidle and a fresh idle
                # body are still mandatory for every newly published command.
                runtime.tick(brain, allow_start=bot not in busy, mechanical_only=True)
                with workplaces._lock(self.data, bot):
                    p = workplans.read(self.data, bot)
                    if not (p.get('mechanical') or p.get('zone')):
                        continue
                    if p['phase'] in workplans.TERMINAL:
                        import workstock
                        runtime.clear_requests(self.data, bot, p)
                        if (Path(self.data) / 'claudebots/work-stock.json').exists():
                            workstock.release(self.data, p)
                        p['mechanicalSettled'] = True
                        p.pop('mechanicalWait', None)
                        workplans.save(self.data, bot, p)
                        continue
                    state = ctl.read_json(str(Path(self.data) / entry['state'])) or {}
                    body = state.get('bot') or {}
                    wait = brain.error
                    if not wait and p['phase'] not in workplans.TERMINAL and not p.get('job'):
                        if not body or time.time() - float(state.get('ts') or 0) > 10:
                            wait = 'Исполнитель вне мира или сервер остановлен.'
                        elif bot in busy or body.get('task') or body.get('queue'):
                            wait = 'Жду завершения текущего действия исполнителя.'
                        elif body.get('swimming'):
                            wait = 'Исполнитель в воде; ждёт выхода на сушу.'
                        elif body.get('satMax', 0) and body.get('sat', 0) < body['satMax'] * .3:
                            wait = 'Исполнитель голоден; нужно накормить.'
                        elif body.get('hpMax', 0) and body.get('hp', 0) < body['hpMax'] * .5:
                            wait = 'Исполнитель ранен; нужно восстановить здоровье.'
                    if p.get('mechanicalWait') != wait:
                        p['mechanicalWait'] = wait
                        workplans.save(self.data, bot, p)
            except Exception as exc:
                # Keep other workers running and expose the broken order to the panel.
                print('mechanical order %s: %s' % (bot, exc))
