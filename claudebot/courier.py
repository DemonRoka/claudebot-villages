"""Opt-in base/village errands. AI chooses contracts and words; no model in this loop.

An immutable contract id authorizes a finite quantity, never repeated withdrawals.
Only native deposit receipts advance it. Partial results/restarts keep the balance.
Seeds are carried handoffs only; this playbook never withdraws planting reserves.
"""
import argparse
import json
import math
import os
import re
import threading
import time

import ctl
import routine
import village


def point(p):
    return isinstance(p, list) and len(p) == 3 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)


def profile(data, bot, board=None):
    cfg = ctl.read_json(os.path.join(data, 'claudebots', str(bot), 'courier.json'))
    board = village.load(data) if board is None else board
    if not isinstance(cfg, dict) or cfg.get('version') != 1 or cfg.get('enabled') is not True:
        return None
    # Anyone on an errand it was given (handles_trade `поручение`): the courier's work until assigned_until; or for good,
    # when the admin set courier.json "always": true (no roles since 28.11 — before, the role «courier» gave it for good).
    assigned = cfg.get('always') is True or (
        isinstance(cfg.get('assigned_until'), (int, float)) and not isinstance(cfg.get('assigned_until'), bool)
        and cfg['assigned_until'] > time.time())
    if not assigned and cfg.get('road_help'):
        # Sent to help with a road (15.10 e141): the errand holds till that road is done, not for so many hours.
        import roadcarry
        assigned = roadcarry.active(board, cfg['road_help']) is not None
    if village.place_of(board, bot) is not None or not assigned:
        return None
    try:
        assert point(cfg['base']) and point(cfg['village'])
        assert 20 <= cfg.get('radius', 180) <= 300
        ids = set()
        for c in cfg['contracts']:
            assert re.fullmatch(r'[a-z0-9-]{1,48}', c['id']) and c['id'] not in ids
            ids.add(c['id'])
            assert re.fullmatch(r'(clay-(red|blue|fire)|peatbrick|seeds-[a-z]+)', c['code'])
            assert type(c['n']) is int and 1 <= c['n'] <= 256 and point(c['store'])
            assert math.dist(c['store'], cfg['village']) < 100
            assert type(c.get('reserve', 0)) is int and 0 <= c.get('reserve', 0) <= 256
            src = c.get('source')
            if src:
                assert not c['code'].startswith('seeds-')   # require a separately agreed physical handoff
                assert point(src['stand']) and math.dist(src['stand'], cfg['base']) <= cfg.get('radius', 180)
                assert src['only'] in ('rawclay-red', 'rawclay-blue', 'rawclay-fire', 'peat-')
                expected = 'peatbrick' if src['only'] == 'peat-' else src['only'].replace('rawclay-', 'clay-')
                assert c['code'] == expected
                assert 1 <= len(src['cells']) <= 64
                assert all(point(p) and math.dist(p, src['stand']) <= 16 for p in src['cells'])
        for route in ('outbound', 'inbound'):
            for leg in cfg[route]:
                assert point(leg['end']) and 1 <= leg.get('radius', 5) <= 12
                assert leg['steps'] and all(s.get('do') in ('goto', 'wait') for s in leg['steps'])
    except (KeyError, TypeError, ValueError, AssertionError):
        return None
    if cfg.get('mode') == 'market':
        import merchant
        if not merchant.valid(cfg):
            return None
    if cfg.get('mode') == 'excavation':
        import excavation
        if not excavation.valid(cfg):
            return None
    return cfg


def rest_capable(data, bot):
    """Fatigue runs only once the opt-in worker has an actual configured return/sleep cycle."""
    import workrest
    cfg = profile(data, bot)
    return bool(cfg and workrest.enabled(cfg))


def deposited(command, message):
    """No credit from a generic success, a bag string, or a different container."""
    if command.get('do') != 'store' or not str(command.get('what', '')).startswith('='):
        return 0
    m = re.match(r'^put (\d+) items into the container at (-?\d+) (-?\d+) (-?\d+);', message or '')
    if not m or list(map(int, m.groups()[1:])) != command.get('pos'):
        return 0
    return min(int(m[1]), max(0, int(command.get('n', 0))))


class CourierRoutine(routine.Routine):
    def memory(self):
        return self.st.setdefault('courier', {})

    @staticmethod
    def action(key, label, command):
        return routine.Deed(key, label, ['raw', json.dumps(command, ensure_ascii=False)], night=True)

    def notice(self, key, message):
        notices = self.memory().setdefault('notices', {})
        if time.time() - notices.get(key, 0) >= 1800:
            if self.ask(self.brain, message, important=True):
                notices[key] = time.time()

    def _done(self, job, msg):
        if job['key'].startswith('roadprep-'):
            return routine.Routine._done(self, job, msg)     # the road's receipts (roadcarry: Клод on the vector road)
        if not job['key'].startswith('market-approach-'):
            self._release(job)
        state = self.memory()
        key = job['key']
        self.st['fails'].pop(key, None)
        self.st.setdefault('failTimes', {}).pop(key, None)
        state['last'] = {'id': job['id'], 'key': key, 'at': time.time(), 'result': msg[:240]}
        self.note('сделано: ' + job['label'])
        if key.startswith('excavation-'):
            import excavation
            excavation.receipt(self, job, msg)
            return
        if key.startswith('market-'):
            import merchant
            merchant.receipt(self, job, msg)
            return
        if key.startswith('courier-store-'):
            cid = key.removeprefix('courier-store-')
            command = json.loads(job['argv'][1])
            count = deposited(command, msg)
            if not count:
                self._failed(job, 'Доставка не подтверждена: ' + msg[:200], self.brain)
                return
            receipts = state.setdefault('receipts', {})
            if job['id'] not in receipts:
                ledger = state.setdefault('delivered', {})
                ledger[cid] = ledger.get(cid, 0) + count
                receipts[job['id']] = {'contract': cid, 'n': count, 'code': command['what'][1:]}
                self.notice(cid + '-arrival', 'Груз доставлен на склад: %s ×%d. Можно обсудить с соседями, куда он пойдёт.' % (command['what'][1:], count))
        elif key.startswith('courier-leg-'):
            # Seq finishing is not proof of a successful translocator crossing.
            state['verify_leg'] = {'key': key, 'at': time.time()}
        elif key.startswith('courier-dig-') and not re.search(r'dug [1-9]\d* of', msg):
            self._failed(job, 'На участке больше нет доступного сырья: ' + msg[:180], self.brain)

    def _failed(self, job, msg, brain):
        if job['key'].startswith('roadprep-'):
            return routine.Routine._failed(self, job, msg, brain)
        self._release(job)
        key = job['key']
        if key.startswith('excavation-'):
            self.memory().get('excavation', {}).pop('scan', None)
        if (msg or '').startswith('not idle:') or 'server restarted' in (msg or ''):
            self.st['aside'][key] = time.time() + 5
            return
        n = self.st['fails'].get(key, 0) + 1
        self.st['fails'][key] = n
        # When it last failed: the overseer counts only fresh failures (13.10 counts from the day before stood as «×7» in
        # every window — no failAt to tell them by).
        self.st.setdefault('failAt', {})[key] = time.time()
        times = self.st.setdefault('failTimes', {})
        times[key] = (times.get(key) or [])[-7:] + [round(time.time())]
        self.st['aside'][key] = time.time() + min(1800, 120 * 2 ** min(n - 1, 4))
        if key.startswith('excavation-'):
            import excavation
            excavation.failed(self, job, msg)         # a full depot, an empty shelf: six hours, the census meanwhile
        self.note('не вышло: %s — %s' % (job['label'], msg[:180]))
        if n >= 2:
            self.notice(key, 'Связному нужно решение: %s. %s' % (job['label'], msg[:220]))

    def route(self, ctx, cfg, direction):
        state = self.memory()
        route = cfg[direction]
        progress = state.get('route')
        if not progress or progress['direction'] != direction:
            progress = {'direction': direction, 'index': 0}
            state['route'] = progress
        index = progress['index']
        while index < len(route) and math.dist(ctx.pos(), route[index]['end']) <= route[index].get('radius', 5):
            index += 1
            progress['index'] = index
            state.pop('verify_leg', None)
        if index == len(route):
            state.pop('route', None)
            return None
        key = 'courier-leg-%s-%d' % (direction, index)
        verify = state.get('verify_leg')
        if verify and verify['key'] == key:
            if time.time() - verify['at'] < 10:
                return None                    # let the normal two-second state snapshot arrive
            state.pop('verify_leg', None)
            self._failed({'key': key, 'label': 'переход между базой и деревней'},
                         'Работа завершилась, но прибытие в нужную точку не подтверждено.', self.brain)
            return None
        import routes
        return self.action(key, 'идти в деревню' if direction == 'outbound' else 'возвращаться на базу',
                           {'do': 'seq', 'label': 'дорога связного', 'steps': routes.portal_steps(route[index]['steps'])})

    def deeds(self, ctx, cfg):
        if cfg.get('road_help'):
            # 15.10 the player sent Клод to help with the road: the house's cobblestone into its fill (roadcarry.py).
            import roadcarry
            yield from roadcarry.plan(self, ctx, cfg)
            return
        if cfg.get('mode') == 'excavation':
            import excavation
            yield from excavation.plan(self, ctx, cfg)
            return
        state = self.memory()
        pos = ctx.pos()
        side = 'base' if math.dist(pos, cfg['base']) < cfg.get('radius', 180) else 'village' if math.dist(pos, cfg['village']) < 180 else None
        if side is None:
            self.notice('lost', 'Связной вне знакомой дороги. Нужен осмотр и новый маршрут; груз остаётся при нём.')
            return
        if ctx.count(routine.FOOD.pattern) and ctx.body().get('sat', 0) < 500:
            yield self.action('courier-eat', 'перекусить перед дорогой', {'do': 'eat'})
            return
        if ctx.body().get('sat', 0) < 200 and not ctx.count(routine.FOOD.pattern):
            self.notice('food', 'Закончилась дорожная еда. Нужно пополнить её перед рейсом.')
            return
        # An active crossing has priority: do not mine or deliver from underground.
        if state.get('route'):
            deed = self.route(ctx, cfg, state['route']['direction'])
            if deed:
                yield deed
            return
        import workrest
        if cfg.get('mode') == 'market' and side == 'base' and cfg.get('unload_before_rest'):
            import merchant
            if workrest.needs(ctx)[1] >= .15 and merchant.closing(self, cfg):
                closing = next(merchant.plan(self, ctx, cfg, side), None)
                if closing:
                    yield closing
                    return
        if workrest.enabled(cfg):
            down = state.setdefault('downtime', {})
            why = workrest.reason(ctx, cfg)
            if why:
                down['break'] = why
            if down.get('break'):
                if side == 'base':
                    resting = workrest.home_deed(self, ctx, cfg, down)
                    if resting:
                        resting.key = 'courier-' + resting.key
                        yield resting
                        return
                else:
                    slot, rest, joy, m = workrest.needs(ctx)
                    if why or rest < .65 and down['break'] in ('night','tired') or joy < .65 and down['break'] == 'leisure':
                        camp = cfg.get('camps', {}).get(side)
                        if not camp:
                            self.notice('camp', 'Для ночлега на этой стороне нужен выбранный очаг или постель.')
                            return
                        command = {'do':'rest','pos':camp,'r':4}
                        command.update({'until':m.schedule()['sleep'][1] if m else 6} if slot == 'sleep' else {'hours':1})
                        yield self.action('courier-camp-' + side, 'отдохнуть в дороге', command)
                        return
                    down.pop('break', None)
        if ctx.night() and cfg.get('camps', {}).get(side):
            yield self.action('courier-rest-' + side, 'отдохнуть перед дорогой',
                              {'do': 'rest', 'pos': cfg['camps'][side], 'r': 4, 'hours': 2})
            return
        if cfg.get('mode') == 'market':
            import merchant
            yield from merchant.plan(self, ctx, cfg, side)
            return
        delivered = state.setdefault('delivered', {})
        pending = [c for c in cfg['contracts'] if delivered.get(c['id'], 0) < c['n']]
        if side == 'village':
            for c in pending:
                amount = min(c['n'] - delivered.get(c['id'], 0), max(0, ctx.count('^' + re.escape(c['code']) + '$') - c.get('reserve', 0)))
                if amount:
                    yield self.action('courier-store-' + c['id'], 'доставить ' + c.get('name', c['code']),
                                      {'do': 'store', 'what': '=' + c['code'], 'n': amount, 'pos': c['store']})
                    return
            # A failed deposit must keep its cargo; never label it delivered.
            yield self.route(ctx, cfg, 'inbound')
            return
        if pending:
            ready = any(ctx.count('^' + re.escape(c['code']) + '$') - c.get('reserve', 0) >= c['n'] - delivered.get(c['id'], 0) for c in pending)
            for c in pending:
                have = max(0, ctx.count('^' + re.escape(c['code']) + '$') - c.get('reserve', 0))
                if have >= c['n'] - delivered.get(c['id'], 0):
                    continue
                src = c.get('source')
                if not src:
                    self.notice('cargo-' + c['id'], 'Для согласованной передачи не хватает %s. Нужна физическая передача груза; чужие запасы автоматически не беру.' % c.get('name', c['code']))
                    continue
                if ctx.used() >= 15:
                    self.notice('bag', 'Сумка почти полна; нужно освободить место перед добычей, сохранив рабочие инструменты.')
                    break
                if not ctx.has('shovel'):
                    self.notice('shovel', 'Для добычи нужен собственный рабочий инструмент — лопата.')
                    break
                if math.dist(pos, src['stand']) > 4:
                    command = {'do': 'goto', 'path': src['path']} if src.get('path') else {'do': 'goto', 'pos': src['stand']}
                    yield self.action('courier-source-' + c['id'], 'подойти к месту добычи', command)
                else:
                    yield self.action('courier-dig-' + c['id'], 'добыть ' + c.get('name', c['code']),
                        {'do': 'dig', 'cells': src['cells'], 'only': src['only'], 'pickup': True})
                return
            if ready:
                yield self.route(ctx, cfg, 'outbound')
                return
        if not pending:
            self.notice('complete', 'Согласованные партии доставлены, связной снова на базе. Пора обсудить новый обмен и услышать, чем живут соседи.')
        # Rest is an explicit normal activity; no repeated player chat from code.
        if cfg.get('rest') and ctx.night():
            yield self.action('courier-rest', 'отдохнуть после дороги', {'do': 'rest', 'pos': cfg['rest'], 'r': 4, 'hours': 2})

    def tick(self, brain, entries):
        import occupation
        if occupation.gate(self, brain, entries):
            return                          # a resident with a soul: its occupation and instinct (occupation.py)
        self.brain = brain
        self.take_outside()
        now = time.time()
        if now < self.next_at or self.busy() or self.paused() or routine.handoffs.held(routine.HOLD, self.id, now):
            return
        self.next_at = now + 5
        cfg = profile(self.data, self.id)
        if not cfg:
            return
        ctx = routine.Ctx(self.data, self.id, entries)
        if self.st.get('job'):
            self.recover(entries, brain)
            job = self.st.get('job')
            if job and not ctx.busy() and now - job['at'] > 120:
                self._failed(job, 'Итог отсутствует; груз и маршрут нужно сверить.', brain)
                self.st['job'] = None
                self.save()
            return
        if not ctx.body() or not ctx.pos() or ctx.busy():
            return
        self.last_ctx = ctx
        self.events_path = os.path.join(self.data, ctx.entries[self.id]['events'])
        deed = routine.life_deed(ctx, self, now) or next(      # (Д5 step 5: danger and the body first)
            (d for d in self._guarded(self.deeds(ctx, cfg)) if d is not None and self.st['aside'].get(d.key, 0) <= now), None)
        if deed is None:
            self.st['current'] = {'key': 'courier-watch', 'label': 'слежу за поручениями связного'}
            self.save()
            return
        self.st['current'] = {'key': deed.key, 'label': deed.label}
        self.thread = threading.Thread(target=self._start, args=(deed, brain), daemon=True)
        self.thread.start()


def main():
    parser = argparse.ArgumentParser(description='Состояние связного: только чтение, без игровых приказов.')
    parser.add_argument('--bot', type=int, default=1)
    parser.add_argument('--data', default=ctl.data_path())
    args = parser.parse_args()
    cfg = profile(args.data, args.bot)
    rt = CourierRoutine(args.data, args.bot)
    print(json.dumps({'enabled': bool(cfg), 'routine': rt.summary(), 'courier': rt.memory()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
