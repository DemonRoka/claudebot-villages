"""Common scheduler: prerequisites -> one native order -> physical proof -> next stage."""
import copy
import hashlib
import json
import math
import re
from pathlib import Path
import time

from carried import hand_stack
import stocks
import workplaces
import workplans as journal
import workplan_recipes as recipes
import planroom
import workchoices
import workstock


def matches(code, item):
    code = str(code).split(':')[-1]
    if item == 'bucket':
        item = 'woodbucket|bucket'
    return any(code == p.lstrip('=') or (not p.startswith('=') and code.startswith(p.rstrip('-') + '-'))
               for p in str(item).split('|'))


def inventory(state):
    body = state.get('bot') or {}
    out = {}
    rows = list(body.get('bag') or [])
    for name, value in (body.get('hands') or {}).items():
        row = hand_stack(value)
        if not row:
            continue
        hot = next((s for s in ((body.get('inv') or {}).get('hotbar') or {}).get('slots', [])
                    if s.get('i') == {'right': 0, 'left': 11}.get(name) and 'dur' in s), None)
        worn = re.search(r'\((\d+)/\d+\)', value) if isinstance(value, str) else None
        if hot or worn:
            row['dur'] = hot['dur'] if hot else int(worn[1])
        rows.append(row)
    for row in rows:
        if not row or row.get('rotten') or (row.get('dur', row.get('durability', 1)) <= 0):
            continue
        code = row.get('code', '').split(':')[-1]
        out[code] = out.get(code, 0) + int(row.get('n', 1))
    for code, litres in (state.get('bot', {}).get('heldLiquids') or {}).items():
        out[code.split(':')[-1]] = out.get(code.split(':')[-1], 0) + float(litres)
    for section in ('hotbar','backpack'):
        for slot in (body.get('inv',{}).get(section) or {}).get('slots',[]):
            variant=slot.get('foodVariant')
            if variant and variant.startswith('pie-perfect~') and not slot.get('rotten'):
                out[variant]=out.get(variant,0)+int(slot.get('n',1))
    return out


def quantity(inv, item):
    return sum(n for code, n in inv.items() if matches(code, item))


def already_held(have, label, n):
    """Text refusing a goal «получить X ×n» the bag already satisfies (e226: «n=2» with 3 resin carried was done at once,
    the agent meant «two more»); '' when the goal has work to do. n is the total the bag should hold."""
    if have < n:
        return ''
    return ('в сумке уже %s: %s — не меньше, чем n=%s. n в «цель» — сколько должно стать в сумке ВСЕГО, а не сколько '
            'добавить: нужно ещё k штук — пиши n=%s+k (число, не сумма). Дело не начато' % (label, have, n, have))


STORES_FRESH = 120      # s: an older census look of a store is not counted
CENSUS_HOLD = 180       # s: how long a plan waits for a fresh look before it goes on without the stores


def stores(data, bot, now):
    # No ctl.selected_bot/global environment mutation in the multi-bot panel.
    area = stocks.area_key(data, bot)
    result = []
    for region in stocks.census(data).get('areas') or []:
        if region.get('key') != area:
            continue
        for row in region.get('stores') or []:
            if row.get('kind') not in ('chest', 'storagevessel', 'crate', 'stationarybasket', 'trunk', 'labeledchest'):
                continue
            seen = row.get('seen') or region.get('t') or 0
            if now - seen <= STORES_FRESH:
                result.append(dict(row, seen=seen))
    return result


def census_stale(data, bot, now):
    """The bot's place has stores, but the census's last look at it is too old to count (stores() gives none of them):
    right after the server starts, its first look comes before the chunks have loaded and the place keeps its look from
    before the stop (19.10 15:10: a plan for 4 trunks counted none of the 98 maple planks in the base's store and went
    for purpleheart logs and a copper saw)."""
    area = stocks.area_key(data, bot)
    region = next((a for a in stocks.census(data).get('areas') or [] if a.get('key') == area), None)
    return bool(region and region.get('stores') and now - (region.get('t') or 0) > STORES_FRESH)


def at_store(rows, pos):
    return next((s for s in rows if s.get('pos') == pos), None)


def count_store(row, item):
    return quantity((row or {}).get('items') or {}, item)


def satisfied(proof, state, rows, data, bot, end=None):
    kind = proof['kind']
    if kind == 'production':
        return bool(proof.get('processId') and end and end.get('state') == 'done'
                    and str(end.get('msg','')).startswith('production done '+proof['processId']+';'))
    if kind in ('barrel', 'receipt'):
        import preserving
        return preserving.matches(proof, end)
    if kind == 'inventory':
        return quantity(inventory(state), proof['item']) >= proof['target']
    if kind == 'gathered':
        # A leaf got from the land (leafgather): its order done and more of it now — or only the walk to it
        return bool(end and end.get('state') in ('done', 'ok')) and (
            bool(proof.get('walk')) or quantity(inventory(state), proof['item']) > proof.get('before', 0))
    if kind == 'noore':
        # All the ore of that metal crushed (workprocess.crush_step): none of its chunks left in the bag.
        rx = re.compile(proof['rx'])
        return not any(rx.match(c) and n > 0 for c, n in inventory(state).items())
    if kind == 'position':
        pos = (state.get('bot') or {}).get('pos')
        return bool(pos and math.dist(pos, proof['pos']) <= proof.get('radius', 1.5))
    if kind == 'visit':
        rec = workplaces.memory(data, bot).get(proof['name']) or {}
        return bool(end and end.get('state') == 'done' and rec.get('targets'))
    if kind == 'delivery':
        row = at_store(rows, proof['pos'])
        return bool(row and end and end.get('state') == 'done' and row['seen'] > end.get('t', 0)
                    and count_store(row, proof['item']) >= proof['beforeStore'] + proof['target']
                    and quantity(inventory(state), proof['item']) <= proof['beforeBag'] - proof['target'])
    if kind == 'barrelmix':
        # A barrel filled by a chain step (workprocess): sealed (a mix with hours), or an instant mix made — by the
        # order's own receipt (barrelstate), else by the census after it.
        import preserving
        import workprocess
        out = proof['output']
        row = preserving.report(end) if end and end.get('state') in ('done', 'ok') else None
        if row and list(row.get('pos') or [])[:3] == list(proof['pos'])[:3]:
            if proof.get('sealed'):
                return bool(row.get('sealed'))
            return row.get('content') == out or any(s.get('code') == out for s in row.get('slots') or [])
        b = workprocess.barrel_at(data, bot, proof['pos'])
        if not b or (end and float(b.get('seen') or 0) <= float(end.get('t') or 0)):
            return False
        return bool(b['sealed']) if proof.get('sealed') else (b['liquid'] == out or b['solid'] == out)
    if kind == 'barrel_done':
        import workprocess
        b = workprocess.barrel_at(data, bot, proof['pos'])
        return bool(b and not b['sealed'] and float(b.get('seen') or 0) > float(proof.get('since') or 0))
    if kind == 'barrelset':
        # A barrel (a quern: block=quern) the chain set up by the stores: the build's receipt «placed 1», else the census
        # after it (the build counts a cell already taken by anything as «there already»).
        import workprocess
        if end and end.get('state') in ('done', 'ok') and re.search(r'placed [1-9]', str(end.get('msg') or '')):
            return True
        objs, _ = workprocess.objects(data, workprocess.area_of(data, bot))
        o = workprocess.object_at(objs, proof['pos'])
        return bool(o and end and workprocess.block_of(o).startswith(proof.get('block') or 'barrel')
                    and float(o.get('seen') or 0) > float(end.get('t') or 0))
    if kind == 'kilnlit':
        # The kiln order's receipt: «the kiln at x y z burns for N game hours» (or «burns already»).
        return bool(end and end.get('state') in ('done', 'ok') and re.search(r'kiln at -?\d+ -?\d+ -?\d+ burns', str(end.get('msg') or '')))
    if kind in ('kiln_done', 'cast_done'):
        # The census after the kiln was lit / the cast poured: the pitkiln a pile of fired pieces (or gone), the mold's metal
        # hard (or taken).
        import workprocess
        rows, seen = workprocess.objects(data, workprocess.area_of(data, bot))
        since = float(proof.get('since') or 0)
        o = workprocess.object_at(rows, proof['pos'])
        if not o:
            return seen > since + 5
        if o['seen'] <= since:
            return False
        if kind == 'kiln_done':
            return not workprocess.block_of(o).startswith('pitkiln')
        return all(not s.get('metal') or s.get('hard') for s in o.get('mold') or [])
    return False


def fingerprint(step, inv, rows, data, bot):
    items = {n['item'] for n in step.get('needs', [])} | set(step.get('tools', []))
    if step.get('proof', {}).get('item'):
        items.add(step['proof']['item'])
    relevant = lambda values: {c: n for c, n in values.items() if any(matches(c, item) for item in items)}
    memory = workplaces.memory(data, bot)
    goals = {k: {f: v.get(f) for f in ('phase', 'targets')} for k, v in memory.items()}
    barrel = None
    if step.get('barrel'):
        # A barrel step waits on the barrel itself (sealed → open with its output): its census row wakes it.
        import workprocess
        b = workprocess.barrel_at(data, bot, step['barrel']) or {}
        barrel = {k: b.get(k) for k in ('sealed', 'liquid', 'litres', 'solid', 'solidN')}
    if step.get('watch'):
        # A kiln burning, a cast cooling: the census row of that place wakes the step (pitkiln → a pile, the metal hard).
        import workprocess
        rows_, _ = workprocess.objects(data, workprocess.area_of(data, bot))
        o = workprocess.object_at(rows_, step['watch']) or {}
        barrel = [barrel, {k: o.get(k) for k in ('block', 'lit', 'mold', 'contents')}]
    if step.get('retryEvery'):
        # A kiln in the rain, a mold still hot: the same step is tried again after a while, not only when stocks change.
        barrel = [barrel, int(time.time() // step['retryEvery'])]
    return hashlib.sha256(json.dumps([relevant(inv),
        [[r['pos'], relevant(r.get('items') or {}), r.get('free')] for r in rows], goals, barrel], sort_keys=True).encode()).hexdigest()


def block(plan, reason, token, review=False):
    plan['phase'] = 'review' if review else 'waiting'
    plan['reason'] = reason
    plan['blocked'] = token
    plan.setdefault('waitingSince', time.time())
    journal.note(plan, reason)


# A common work the routine handed over (workbridge.promote) waiting this long with no step done is let go: its role's
# deed set aside, its requests off the board (18.10: Твердислав's «сделать cobblestone-granite» for a hut drawn up on
# Смоляной Бор's ridge waited from 21:38 for granite nobody had).
ROUTINE_WAIT = 2 * 3600


def waits(plan):
    """A goal waiting for what is not there yet (others' supplies, a missing input), no body command of its own."""
    return bool(plan.get('goal')) and plan.get('phase') == 'waiting' and not plan.get('job')


def holds(plan):
    """Whether a waiting goal keeps the routine out meanwhile: the agent's own goal does (its material is not spent on
    the routine's work — workchains test_waiting_branch_posts_once_and_keeps_material); one the routine handed over
    itself (workbridge.promote: originRoutine) does not — the routine goes on with its work, and the plan is looked at
    again between its deeds (eligible()), starting as soon as it can (18.10 22:52–23:14 Твердислав's whole routine stood
    still behind «сделать cobblestone-granite», waiting for granite nobody had)."""
    return waits(plan) and not plan.get('originRoutine') and not burn_wait(plan)


def burn_wait(plan):
    """The current step waits for its own station burning by itself (production.burns: a charcoal pit, a bloomery): the
    body is not held meanwhile — the resident works at other things till the mod says it is done (15.11)."""
    steps = plan.get('steps') or []
    i = plan.get('index', 0)
    return bool(steps) and 0 <= i < len(steps) and bool(steps[i].get('burnWait'))


# The resident's own goal waiting this long on one missing thing (a work place it cannot get, a store nobody fills) with no
# step done: let go too, after much longer than the routine's own (its goal keeps its material from the routine till then; 13.11 «Проба», Василиса: «получить trapcrate-wood ×1» — a storage crate read as a trap crate —
# stood «ждёт условий» for hours at the charcoal pit it needs, in her turn as her open deed).
OWN_WAIT = 6 * 3600


def let_go_stale(brain, data, bot, plan, now):
    """A routine's own common work, waiting ROUTINE_WAIT with no progress, or the resident's own goal waiting OWN_WAIT (the
    same one thing): cancelled (workbridge.finish sets a routine deed aside an hour); True when it was let go."""
    since = plan.get('waitingSince')
    limit = ROUTINE_WAIT if plan.get('originRoutine') else OWN_WAIT
    if not (waits(plan) and since and now - float(since) > limit):
        return False
    step = (plan.get('steps') or [{}])[min(plan.get('index', 0), len(plan.get('steps') or [{}]) - 1)]
    if step.get('why') == 'wait':
        # Its own barrel sealed, its kiln burning, its cast cooling: going on, not stale (a hide in strong tannin is 108
        # game hours — over three real ones).
        return False
    plan['cancel'] = True
    plan['phase'] = 'cancelled'
    journal.note(plan, 'Снято: ждало %d мин без продвижения (%s)' % ((now - float(since)) // 60, plan.get('reason') or 'нет материалов'))
    clear_requests(data, bot, plan)
    import workbridge
    workbridge.finish(brain, plan)
    journal.save(data, bot, plan)
    return True


def advance(plan):
    import planfetch
    planfetch.forget(plan)
    plan.pop('waitingSince', None)
    plan.pop('shortRuns', None)
    plan.pop('roomRuns', None)
    plan.pop('busyRuns', None)
    plan['lastCompletedStep'] = plan['steps'][plan['index']]['label']
    journal.note(plan, 'Проверено: ' + plan['steps'][plan['index']]['label'])
    if plan.get('goal') or plan.get('process'):
        plan['completed'] = plan.get('completed', 0) + 1
        plan['phase'] = 'done' if plan['steps'][plan['index']].get('goalFinal') else 'ready'
        plan.pop('graphToken', None)
        plan.pop('blocked', None)
        plan.pop('reason', None)
        plan.pop('resumeStep', None)
        return
    plan['index'] += 1
    plan.pop('resumeStep', None)
    plan.pop('blocked', None)
    plan.pop('reason', None)
    plan['phase'] = 'done' if plan['index'] >= len(plan['steps']) else 'ready'


def recover(data, bot, entry, plan, state, rows, token, now):
    job = plan['job']
    if job['stage'] == 'prepared':
        if plan.get('cancel'):
            plan.pop('job')
            return False
        if not plan.get('cancel') and not plan.get('paused'):
            journal.publish(data, bot, plan)
        return True
    end = journal.event_for(data, entry, job)
    task = str((state.get('bot') or {}).get('task') or '')
    if job['id'] in task or any(job['id'] in str(q) for q in (state.get('bot') or {}).get('queue', [])):
        return True
    if Path(job['file']).exists():
        return True
    if end and state['ts'] <= float(end.get('t') or 0) + .1:
        return True                         # receipt precedes the next fresh inventory snapshot
    if not end and now - job['at'] < 30:
        return True
    if end and end.get('state') == 'stopped':
        plan['paused'] = True             # even if the current step's output already exists
        plan['checkpoint'] = plan.get('checkpoint') or {'at': now}
    if plan.get('checkpoint'):
        journal.checkpoint(plan)
    proof = job['proof']
    if proof['kind'] in ('heat', 'heatcraft'):
        import heat_orders
        heat_orders.recover(plan, state, end, token)
        return False
    if proof['kind'] == 'handover':
        import mechanical_orders
        mechanical_orders.recover_delivery(plan, state, end, token)
        return False
    if proof['kind'] == 'stash':            # the recipient away: hung on a rack, put into a chest (mechanical_orders)
        import mechanical_orders
        mechanical_orders.recover_stash(plan, state, end, token)
        return False
    if plan.get('process'):
        import preserving
        preserving.record(plan, job, end)
    if end and job['context'] == 'step' and plan.get('steps'):
        cur = plan['steps'][plan['index']]
        if cur.get('firing') or cur.get('casting'):
            # Where the kiln burns (or its pieces lie unlit in the pit), which molds hold metal still cooling — whatever
            # the end, so the chain waits for them instead of firing or pouring again (workprocess.remember).
            import workprocess
            workprocess.remember(plan, cur, end, time.time())
    if satisfied(proof, state, rows, data, bot, end):
        plan['lastResult'] = (end or {}).get('msg', '')
        if job['order'].get('do') == 'take':
            workstock.settle(data, plan, (end or {}).get('t'))
        step_now = plan['steps'][plan['index']] if job['context'] == 'step' and plan.get('steps') else {}
        if proof['kind'] == 'barrelmix' and step_now.get('sealing'):
            # What this barrel will give and when: the chain waits for it instead of filling another (workprocess.pending).
            import workprocess
            plan.setdefault('barrels', {})[workprocess.key(proof['pos'])] = dict(step_now['sealing'], at=time.time())
            workprocess.census_now(data)
        if proof['kind'] == 'barrelset':
            # Standing there now, empty: the chain's next step fills it, not a second one set up (workprocess.overlay).
            import workprocess
            if (proof.get('block') or 'barrel') == 'barrel':
                plan.setdefault('barrelsSet', {})[workprocess.key(proof['pos'])] = time.time()
            else:
                # A quern set up: counted as standing until the census sees it (not a second one made meanwhile).
                plan.setdefault('stationsSet', {})[workprocess.key(proof['pos'])] = dict(block=job['order'].get('what'), at=time.time())
            workprocess.census_now(data)
        plan.pop('job')
        if job['context'] == 'step':
            advance(plan)
        else:
            plan['phase'] = 'ready'
            plan.pop('blocked', None)
        return False
    if proof['kind'] == 'production' and end and end.get('state') in ('done', 'ok') \
            and str(end.get('msg', '')).startswith('production waits ' + str(proof.get('processId')) + ';'):
        # Lit, and it goes by itself (Production.cs «burns»): no failure — the chain looks again, finds the batch burning
        # (production.recovery → a wait step that does not hold the body) and takes it up when the mod says it is done.
        plan['lastResult'] = end.get('msg', '')
        plan.pop('job')
        plan.pop('graphToken', None)
        plan.pop('resumeStep', None)
        plan.pop('blocked', None)
        plan['phase'] = 'ready'
        journal.note(plan, 'Горит само: ' + str(end.get('msg', ''))[len('production waits '):][:160])
        return False
    # Store census updates once per minute: wait for physical confirmation.
    if proof['kind'] in ('delivery', 'barrelmix', 'barrelset') and end and end.get('state') in ('done', 'ok') and now - float(end.get('t') or 0) < 150:
        if not plan.get('censusAsked') == job['id']:
            import workprocess
            workprocess.census_now(data)
            plan['censusAsked'] = job['id']
        plan['reason'] = 'Проверяю фактическое поступление в указанный склад.'
        return True
    if proof['kind'] == 'barrelset':
        # No barrel stands there after the build (a wall, a path, a cell taken): another cell next time.
        import workprocess
        plan.setdefault('barrelFailed', {})[workprocess.key(proof['pos'])] = now
    if job['order'].get('do') == 'take':
        workstock.settle(data, plan, (end or {}).get('t'))
    if proof['kind'] == 'gathered':
        import leafgather                   # a gathering that came to nothing: twice in half an hour — the board
        leafgather.failed(plan, proof['item'])
    workchoices.failed(plan, job, end, rows, inventory(state))
    plan.pop('job')
    if plan.get('goal'):
        plan.pop('graphToken', None)
    reason = str((end or {}).get('msg') or (end or {}).get('state') or 'после остановки нет квитанции действия')
    step = plan['steps'][plan['index']]
    # The skill's own look reaches the chests around only (16 m); the mod ends such a failure with what it missed (Items.cs
    # NeedTag): in the village's stores — fetched from there (prepare), else said in plain words what is missing and where
    # it comes from (planfetch.py; 16.11 Ярополк: coal 60 m off, «no more in the chests within 16 m»)
    import planfetch
    fetched = None
    if job['context'] == 'step':
        fetched = planfetch.handle(plan, step, reason, state, workstock.available(data, workchoices.usable(plan, rows)), quantity,
                                  inventory, count_store, (end or {}).get('need'))
    if fetched and fetched[0] == 'fetch':
        plan['phase'] = 'ready'
        plan['reason'] = fetched[1]
        plan.pop('blocked', None)
        plan.pop('resumeStep', None)
        journal.note(plan, fetched[1])
        return False
    reason = fetched[1] if fetched else planfetch.clean(reason)
    if job['context'] == 'step' and job['order'].get('do') == 'smith' and (end or {}).get('state') != 'rejected':
        # Keep the exact output target and recipe; do not replace a partly worked
        # piece with a fresh graph which demands its ingot for a second time.
        step['resume'] = True
        # A step of several pieces may stop between two of them, with no half-made piece anywhere: only a one-piece step is
        # told to finish a piece it began (the order's n is counted again from the bag when it is sent).
        if int(step.get('batchPieces') or 1) <= 1:
            step['order']['resumeOnly'] = True
        step['order']['clear'] = False
        for req in step.get('needs', []):
            if 'ingot-' in req.get('item', '') or 'ironbloom' in req.get('item', ''):
                req['onStart'] = True
        if 'resume piece missing' in reason:
            block(plan, 'Не найдена заготовка прежнего этапа; нужен осмотр, новый металл не расходуется.', token, review=True)
            return False
    if job['context'] == 'step' and busy_place(end):
        wait_turn(plan, job, end, now)
        return False
    rejected = end and end.get('state') == 'rejected'
    # Dough has no hidden machine input: each finished piece is already in the
    # fresh inventory. A failed water trip can be replanned from the remainder.
    dough_retry = bool(plan.get('goal') and job['order'].get('do')=='dough' and end and end.get('state')=='failed')
    retry = job['context'] == 'prepare' or step.get('resume') or rejected or dough_retry
    if retry:
        plan['resumeStep'] = job['context'] == 'step' and not rejected and not dough_retry
        # A known resumable process can continue once after recovery. Repeated
        # unchanged failures wait for new resources/target state or an explicit resume.
        previous = plan.get('lastFailure')
        failure = [plan['index'], reason, token]
        plan['lastFailure'] = failure
        if end and end.get('state') in ('done', 'ok') and job['context'] == 'step' and step.get('replan'):
            # A smelt that poured but left the casts cooling in their molds: the chain looks again — it waits for them
            # (remembered above), then takes them out.
            plan['phase'] = 'ready'
            plan.pop('resumeStep', None)
            return False
        # A success receipt without its promised output is not a resumption
        # signal: e.g. bread has charred, or output was dropped from a full bag.
        if end and end.get('state') in ('done', 'ok') and job['context'] == 'step':
            if recount(plan, job, step, state, reason, token):
                return False
            block(plan, 'Приказ завершился, но ожидаемый результат не подтверждён: ' + reason, token, review=True)
            return False
        if end and end.get('state') == 'stopped':
            # A stop is an intentional interruption, including by a player. It
            # must not turn into an automatic restart behind their back.
            plan['paused'] = True
            plan['phase'] = 'ready'
            plan['reason'] = 'Текущий приказ остановлен; дело на паузе до «дело продолжить».'
        elif not end and step.get('resume'):
            plan['phase'] = 'ready'
        elif (step.get('retryEvery') or dough_retry) and plan.get('goal'):
            # A kiln in the rain, a mold that would not stand, a path that broke: the chain's re-planning would send the
            # same order again at once (15.10 the bench: a smelt refused every 3 s) — it waits a while first.
            block(plan, reason, token)
            hold = step.get('retryEvery', 30)
            # No water near is not mended in two minutes (15.11 «Проба» e134: «вода в бочку» tried again every 2-5 minutes,
            # eight times in 45 minutes): the chain waits long for the scouts to find some.
            if 'no fresh water' in reason:
                hold = max(hold, 1200)
            plan['holdUntil'] = time.time() + hold
        else:
            block(plan, reason, token if previous == failure else '')
    else:
        block(plan, 'Нужна сверка остатка: ' + reason, token, review=True)
    return False


BUSY_RX = re.compile(r'occupied by (\d+):(\S+?);|workplace became occupied')
BUSY_FIRST, BUSY_MAX = 45, 300      # the wait for a place another works at: 45 s, 1.5, 3 min, then every 5 min


def busy_place(end):
    """The order ended because another resident works at the place (the mod's reason «busy», Workplaces.cs: «workplace
    smith/anvil: occupied by 2:smith; no usable alternative found»)."""
    if not end or end.get('state') in ('done', 'ok', 'stopped'):
        return False
    return end.get('reason') == 'busy' or bool(BUSY_RX.search(str(end.get('msg') or '')))


def wait_turn(plan, job, end, now):
    """A player waits his turn at an anvil another works at, and does other things meanwhile: the step is tried again
    after a while, a little longer each time, not each time the bag changes (25.11 «Проба» e296: Лука's «выковать
    scythehead» was sent again every few seconds while he built — «occupied by 2:smith» 40 times in 14 minutes, a token of
    the bag's contents unblocking it at every plank set). The body is the routine's and the agent's meanwhile (holdUntil:
    tick returns False); the same piece is resumed, no fresh metal spent."""
    msg = str(end.get('msg') or '')
    m = BUSY_RX.search(msg)
    place = re.search(r'workplace (\w+)/(\w+)', msg)
    runs = plan.get('busyRuns') or [None, 0, 0]
    key = '%s:%s' % (job['order'].get('do'), place.group(0) if place else '')
    n = runs[1] + 1 if runs[0] == key and now - float(runs[2] or 0) < 1800 else 1
    plan['busyRuns'] = [key, n, now]
    hold = min(BUSY_MAX, BUSY_FIRST * 2 ** (n - 1))
    where = {'anvil': 'наковальня занята', 'firepit': 'костёр занят', 'forge': 'горн занят', 'oven': 'печь занята',
             'quern': 'жернова заняты'}.get(place.group(2) if place else '', 'рабочее место занято')
    who = ''
    if m and m.group(1):
        who = ' (там работает житель %s)' % m.group(1)
        try:
            import ctl
            name = next((b.get('name') for b in ctl.bots_list() if str(b.get('id')) == m.group(1)), None)
            if name:
                who = ' (там работает %s)' % name
        except Exception:      # noqa: BLE001 — the number will do
            pass
    plan['resumeStep'] = True
    block(plan, 'Жду очереди: %s%s; снова попробую через %s, пока — другие дела.' % (
        where, who, ('%d мин' % round(hold / 60)) if hold >= 90 else ('%d с' % hold)), '')
    plan['holdUntil'] = now + hold


# A grid craft hides nothing in a machine: what came of it is in the bag. One of a goal that ended short is planned anew
# from what there is (Железный Брод №50, 06.11: «изготовить firewood ×36» made 16 — the flint axe broke on the fourth
# log — and the plan stood «нужна проверка остатка» all night, «дело продолжить» refused, till the elder cancelled it).
RECOUNT_DO = ('craft',)
RECOUNT_MAX = 3             # the same step short so many times running: it waits for a change of the stocks


def short_name(item):
    """A need's pattern in a word: «=axe-andesite|=axe-chert|…» → «axe»."""
    options = [o.lstrip('=') for o in str(item).split('|') if o.lstrip('=')]
    if not options:
        return str(item)
    common = options[0]
    for o in options[1:]:
        while not o.startswith(common):
            common = common[:-1]
    return common.rstrip('-') or options[0]


def recount(plan, job, step, state, reason, token):
    """A goal's craft whose receipt came without all of its output: the chain goes on from the remainder (the bag and the
    stores, the graph's refresh on the next tick — a broken tool made or fetched first), the cause in words; the same step
    short RECOUNT_MAX times running waits (not review) for the stocks to change. True when it handled it."""
    proof = job.get('proof') or {}
    if not (plan.get('goal') and job['order'].get('do') in RECOUNT_DO and proof.get('kind') == 'inventory'
            and not (step.get('order') or {}).get('resumeOnly')):
        return False
    inv = inventory(state)
    got = re.search(r'crafted (\d+)', reason)
    wanted = job['order'].get('n') or max(0, proof.get('target', 0) - proof.get('beforeOutput', 0))
    words = 'сделано %s из %s %s' % (got[1] if got else 'не всё', wanted, short_name(proof.get('item', '')))
    gone = [short_name(n['item']) for n in step.get('needs') or [] if quantity(inv, n['item']) <= 0]
    if gone:
        words += '; кончилось или сломалось: ' + ', '.join(gone)
    elif got and int(got[1]) >= (wanted or 0):
        words += '; сделанного нет в сумке — убрано или выпало'
    key = '%s:%s' % (job['order'].get('do'), job['order'].get('what'))     # (the label's count changes with the rest)
    runs = plan.get('shortRuns') or [None, 0]
    count = runs[1] + 1 if runs[0] == key else 1
    plan['shortRuns'] = [key, count]
    plan.pop('resumeStep', None)
    if count >= RECOUNT_MAX:
        block(plan, 'Шаг «%s» %d раза подряд вышел неполным (%s); жду перемены в запасах, затем пересчитаю цепочку.'
              % (step.get('label'), count, words), token)
        return True
    plan['phase'] = 'ready'
    plan.pop('blocked', None)
    plan['reason'] = 'Шаг «%s» вышел неполным: %s. Пересчитываю остаток по сумке и складам и продолжаю.' % (
        step.get('label'), words)
    journal.note(plan, plan['reason'])
    return True


def prepare(data, bot, entry, plan, step, state, rows, token, observed=None):
    inv = inventory(state)
    count = lambda item: quantity(inv, item)
    proof = step['proof']
    remaining = max(0, proof.get('target', 1) - count(proof.get('item', ''))) if proof['kind'] == 'inventory' else 1
    needs = list(step.get('needs') or []) + [recipes.need(item) for item in step.get('tools') or []]
    for req in needs:
        # Grain/dough already inside a reserved station is reconciled by the native
        # resume adapter. Requiring it again here would order a second batch.
        if plan.get('resumeStep') and req.get('per') and step.get('order', {}).get('resume'):
            continue
        if plan.get('resumeStep') and req.get('onStart') and 'firewood' not in str(plan.get('reason', '')).lower():
            continue
        want = req['n'] * (math.ceil(remaining / step.get('per', 1)) if req.get('per') else 1)
        missing = max(0, want - count(req['item']))
        if not missing:
            continue
        item = req['item']
        pos = (state.get('bot') or {}).get('pos') or [0, 0, 0]
        candidates = sorted((r for r in rows if count_store(r, item) > 0), key=lambda r: math.dist(r['pos'], pos))
        order = None
        if candidates:
            chosen = candidates[0]
            code = next(c for c in chosen['items'] if matches(c, item) and chosen['items'][c] > 0)
            amount = min(missing, chosen['items'][code], 64)
            source = at_store(observed if observed is not None else rows, chosen['pos'])
            amount = workstock.acquire(data, bot, plan, source, code, amount)
            if not amount:
                block(plan, 'Запас уже зарезервирован другим делом; проверю другой доступный источник.', token)
                return False
            order = dict(do='take', what=code.split(':')[-1], n=amount, pos=chosen['pos'])
        else:
            amount = missing
            order = recipes.make_missing(item, missing, count)
            if not order:
                # Lying in an open barrel (soaked hides waiting to be scraped): taken out as a player does.
                import workprocess
                for b in workprocess.barrels(data, workprocess.area_of(data, bot)):
                    if not b['sealed'] and b['solid'] and b['solidN'] > 0 and matches(b['solid'], item):
                        amount = min(missing, b['solidN'])
                        order = dict(do='barrel', pos=b['pos'], take=True)
                        break
            if not order:
                # Fired in a kiln of this plan (a pile in the pit), cast hard in its mold: taken out where they lie.
                import workprocess
                objs, _ = workprocess.objects(data, workprocess.area_of(data, bot))
                order, got = workprocess.fetch(plan, objs, item, missing, matches)
                if order:
                    amount = got
            if not order:
                # Nearby visible loose items are safe to collect, never invent a
                # mining/felling target from an item code.
                loose = next((r for r in state.get('items') or [] if matches(r.get('code', ''), item)), None)
                if loose:
                    amount = min(missing, int(loose.get('n', 1)))
                    order = dict(do='pickup', what=loose['code'], n=amount, r=16)
        if order:
            journal.submit(data, bot, entry, plan, order,
                           dict(kind='inventory', item=item, target=count(item) + amount), state, 'prepare')
            return False
        # From the land, as the routine gets it (Пакет Ж: a small tree of Пакет Е, else routine.gather — chop, mow,
        # flint, stones, clay, sticks, roots): the leaf gathered as a step of the plan, not only asked of the board.
        import leafgather
        got, walk = leafgather.order(data, bot, item, missing, plan)
        if got:
            plan['reason'] = 'Добываю %s: %s.' % (item.lstrip('='), got.get('label') or got['do'])
            journal.submit(data, bot, entry, plan, got,
                           dict(kind='gathered', item=item, before=count(item), walk=bool(walk)), state, 'prepare')
            return False
        if plan.get('goal'):
            # The graph has already posted its actual missing leaves, including
            # while another independent branch is being worked on.
            import planfetch
            block(plan, 'Жду материалы цепочки: %s ×%s. Нет в сумке, и в хранилищах деревни тело не нашло: %s.' % (
                planfetch.short(item), missing, planfetch.sources(item)), token)
            return False
        key = '%s:%s' % (item, missing)
        if key not in plan.setdefault('wants', {}):
            import village
            # The settlement board is the existing in-game residents' request channel.
            wid = village.post_want(data, bot, entry.get('name', str(bot)), item, missing,
                                   'Для дела «%s»: %s' % (plan['name'], step['label']))
            plan['wants'][key] = wid
        import planfetch
        block(plan, 'Не хватает %s ×%s; проверил местные склады, ждёт помощь жителей. Взять неоткуда: %s.' % (
            planfetch.short(item), missing, planfetch.sources(item)), token)
        return False
    return True


def needs_room(step, state):
    """The bag full, and the step takes something into it: its result, or a need still to be taken."""
    if not planroom.full(state):
        return False
    if step.get('order') and step['proof']['kind'] == 'inventory':
        return True
    inv = inventory(state)
    return any(quantity(inv, req['item']) < req.get('n', 1) for req in step.get('needs') or [])


def eligible(brain, state, now):
    rt = brain.routine
    if rt is None or rt.busy():
        return False
    rt.take_outside()
    if rt.paused() or rt.st.get('job'):
        return False
    import handoffs
    import routine
    if handoffs.held(routine.HOLD, brain.id, now):
        return False
    body = state['bot']
    if body.get('task') or body.get('queue') or body.get('swimming'):
        return False
    if state.get('stuck'):
        # No way from here (the mod's «stuck»): the routine's unstuck first (routine.unstuck_deed), not the plan's next
        # walk every minute (19.10 the sandbox: Ждана in the storehouse's cellar, the chain's barrel take failing on).
        return False
    try:                                    # the edge of hunger where the life's tree feeds the body (one place: lifetree)
        import lifetree
        feed = float(getattr(lifetree, 'SAT_FEED', .3))
    except ImportError:
        feed = .3
    if body.get('satMax', 0) and body.get('sat', 0) < body['satMax'] * feed:
        return False
    if body.get('hpMax', 0) and body.get('hp', 0) < body['hpMax'] * .5:
        return False
    if hasattr(brain.runner, 'entries'):
        import workrest
        ctx = routine.Ctx(brain.runner.data, brain.id, brain.runner.entries)
        slot, rest, _, mind = workrest.needs(ctx)
        if (mind is None or not mind.off('rest')) and (slot == 'sleep' or rest < .25):
            return False
    return True


def owner_lets(data, bot, plan):
    """Д5 step 2 «один хозяин тела» (chooser.may_start): a step of a plan begun BEFORE the soul's running occupation —
    the agent's «дело» that waited for its inputs — does not push in between that occupation's deeds; it waits for its
    end. Not held: the resident's own deed handed over to the planner (originRoutine), the admin's commission and a zone's
    procedure (mechanical/zone: the soul stands meanwhile, brain_poll), a resident without the soul (no occupations)."""
    if plan.get('originRoutine') or plan.get('mechanical') or plan.get('zone'):
        return True
    try:
        import chooser
        import occupation
        if not occupation.soul_on(data, bot):
            return True
        ok, cur = chooser.may_start(data, bot, 'workplan_runtime', since=plan.get('created'))
        if not ok:
            chooser.owe(data, bot)
            chooser.waited(data, bot, 'workplan_runtime', plan.get('name') or 'дело', cur)
        return ok
    except Exception:      # noqa: BLE001 — the rule's own failure never stops a plan
        return True


def announce(brain, plan):
    if getattr(brain, 'silent', False):
        return                      # the mechanical worker: nobody to tell, the resident's brain tells it
    notice = [plan['phase'], plan.get('reason')]
    if plan['phase'] in ('done', 'waiting', 'review') and plan.get('notice') != notice:
        plan['notice'] = notice
        journal.save(brain.runner.data, brain.id, plan)
        brain.take(dict(type='routine', t=time.time(), msg='[дело] ' + journal.brief(brain.runner.data, brain.id)))


def clear_requests(data, bot, plan):
    """The дело's asks of the village withdrawn: its wants on the board, the searches its chain opened (limework: lime,
    quern rock) — when it ends, and while it is paused or stopped (12.11 «Проба»: Лука's «получить saw-copper ×1» paused,
    its wants 24/29/30 and the limestone search kept the scouts walking). A resumed дело asks again (requests, the chain)."""
    try:
        import limework
        limework.close_for(data, bot, plan.get('name'))
    except Exception:      # noqa: BLE001 — the board's wants all the same
        pass
    plan.pop('requestCounts', None)
    if not plan.get('wants'):
        return
    import village
    ids = set(plan['wants'].values())
    prefix = 'Для дела «%s»: ' % plan['name']
    def change(board):
        for _, place in village._places(board):
            place['wants'] = [w for w in place.get('wants', []) if not (
                w.get('id') in ids and w.get('for') == bot and str(w.get('why', '')).startswith(prefix))]
    village._change(data, change)
    plan['wants'] = {}


def tick(brain, allow_start=True, mechanical_only=False):
    data, bot, entry = brain.runner.data, brain.id, brain.entry
    if not journal.path(data, bot).exists():
        return False
    if getattr(brain, 'routine', None) is not None:
        import leafgather                   # a leaf gathered for the plan sees what its routine set aside
        leafgather.RT[str(bot)] = brain.routine
    try:
        with workplaces._lock(data, bot):
            p = journal.read(data, bot)
            if mechanical_only and not (p.get('mechanical') or p.get('zone')):
                return False
            if p['phase'] in journal.TERMINAL:
                if p.get('zone'):
                    import zones
                    zones.sync(data, bot, p)
                import workbridge
                workbridge.finish(brain, p)
                journal.save(data, bot, p)
                if (Path(data) / 'claudebots/work-stock.json').exists():
                    workstock.release(data, p)
                if p.get('wants'):
                    clear_requests(data, bot, p)
                    journal.save(data, bot, p)
                if p.get('mechanical') and p.get('log') and time.time() - float(p['log'][-1][0]) < 3600:
                    # The code's worker ended it (silent): the resident hears it once — where what was made was left
                    # for a recipient away (mechanical_orders.recover_stash, e438), to tell them.
                    announce(brain, p)
                if p.get('parent'):
                    # A nested plan ended (workplans.create nest=True): the one it was nested in comes back by itself.
                    journal.resume_parent(data, bot, p)
                return False
            now = time.time()
            import ctl
            state = ctl.read_json(str(Path(data) / entry['state'])) or {}
            if not state.get('bot') or now - state.get('ts', 0) > 10:
                return bool(p.get('job'))
            rows = stores(data, bot, now)
            step = p['steps'][p['index']]
            token = fingerprint(step, inventory(state), rows, data, bot) + str(state.get('workplanResume')) + str(state.get('workCheckpoint')) + str(len(state['bot'].get('bag') or []))
            if p.get('stopRequested'):
                journal.stop_current(data, bot, entry, p)
            if p.get('job'):
                recover(data, bot, entry, p, state, rows, token, now)
            if p.get('cancel') and not p.get('job'):
                p['phase'] = 'cancelled'
            if p['phase'] in journal.TERMINAL:
                clear_requests(data, bot, p)
                import workbridge
                workbridge.finish(brain, p)
            if waits(p):
                p.setdefault('waitingSince', now)     # (the graph's own waits too, not only block())
            if let_go_stale(brain, data, bot, p, now):
                return False
            if p.get('paused') and not p.get('job') and (p.get('wants') or p.get('requestCounts')):
                clear_requests(data, bot, p)      # (paused or stopped: the village is not kept working for it)
            if p.get('job') or p.get('paused') or p['phase'] in journal.TERMINAL | {'draft', 'review'}:
                journal.save(data, bot, p)
                announce(brain, p)
                return bool(p.get('job'))
            if not allow_start or not eligible(brain, state, now) or not owner_lets(data, bot, p):
                journal.save(data, bot, p)
                return False
            if p.get('holdUntil', 0) > now:
                journal.save(data, bot, p)
                announce(brain, p)
                return False
            p.pop('holdUntil', None)
            if p.get('zone'):
                import zones
                if not zones.gate(data, bot, p):
                    journal.save(data, bot, p)
                    return False
            if p.get('goal') and not rows and census_stale(data, bot, now):
                # The stores not looked at since the server started: the chain is not planned anew without them for a
                # while (it would count nothing in them); the census comes once a minute.
                if now - p.setdefault('censusWait', now) < CENSUS_HOLD:
                    journal.save(data, bot, p)
                    return False
            else:
                p.pop('censusWait', None)
            sources = workstock.available(data, workchoices.usable(p, rows))
            if p.get('goal'):
                import workgraph_runtime
                sources = workgraph_runtime.without_goal_at_destination(sources, p['goal']['item'], p['goal'].get('destination'))
            preserved = p.get('resumeStep') and (step.get('order', {}).get('resumeOnly') or step.get('order', {}).get('resume'))
            if p.get('goal') and not preserved:
                import workgraph_runtime
                if not workgraph_runtime.refresh(data, bot, entry, p, state, sources):
                    journal.save(data, bot, p)
                    announce(brain, p)
                    return False
            if p.get('process') == 'pickle':
                import preserving
                if not preserving.refresh(data, bot, entry, p, state, sources):
                    journal.save(data, bot, p)
                    announce(brain, p)
                    return False
            import planfetch
            step = planfetch.with_fetch(p, p['steps'][p['index']])
            token = fingerprint(step, inventory(state), sources, data, bot) + str(state.get('workplanResume')) + str(state.get('workCheckpoint')) + str(len(state['bot'].get('bag') or []))
            if p.get('blocked') == token:
                journal.save(data, bot, p)
                if burn_wait(p):
                    return False                # its station burns by itself: the body is the routine's meanwhile
                return bool(p.get('goal')) and (not waits(p) or holds(p))
            if satisfied(step['proof'], state, rows, data, bot):
                if step['proof']['kind'] == 'barrel_done':
                    import workprocess
                    (p.get('barrels') or {}).pop(workprocess.key(step['proof']['pos']), None)
                advance(p)
            elif not step.get('order') and step.get('why') in ('wait', 'barrel', 'station'):
                block(p, step['label'], token)
            elif step.get('order', {}).get('resumeOnly') and state.get('workCheckpoint') != 1:
                block(p, 'Для продолжения незавершённой ковки нужен обновлённый мод.', token)
            elif step.get('order', {}).get('resume') and state.get('workplanResume') != 1:
                block(p, 'Нужна установленная поддержка продолжения помола/выпечки.', token)
            elif not p.get('resumeStep') and not destination_ready(p, rows):
                block(p, 'Нет свежего подтверждения свободного места в складе назначения.', token)
            elif needs_room(step, state) and planroom.make(brain, p, state):
                # The bag full for the step's takes or its result: the deed makes the room itself (Железный Брод №49) —
                # the routine and the agent's own orders are held back while it waits.
                journal.save(data, bot, p)
                return False
            elif prepare(data, bot, entry, p, step, state, sources, token, rows):
                if step['proof']['kind'] == 'supplies':
                    advance(p)
                elif not step.get('order'):
                    block(p, 'Ожидаемый результат ещё не найден.', token)
                else:
                    order, proof = copy.deepcopy(step['order']), copy.deepcopy(step['proof'])
                    body = state['bot']
                    capacity = int(((body.get('inv') or {}).get('backpack') or {}).get('size', 20)) - 4
                    if proof['kind'] == 'inventory' and len(body.get('bag') or []) >= capacity:
                        block(p, 'Нужно место в сумке для результата; само освободить не вышло: лишних инструментов и '
                                 'того, что делу не нужно, в сумке нет, или склады и соседи полны.', token)
                        journal.save(data, bot, p)
                        announce(brain, p)
                        return False
                    if proof['kind'] == 'inventory':
                        proof['beforeOutput'] = quantity(inventory(state), proof['item'])
                        remaining = proof['target'] - quantity(inventory(state), proof['item'])
                        order['n'] = min(64, math.ceil(remaining if order.get('do') == 'craft' else remaining / step.get('per', 1)))
                    elif proof['kind'] == 'delivery':
                        row = at_store(rows, proof['pos'])
                        if not row:
                            block(p, 'Нужен свежий осмотр склада назначения.', token)
                            journal.save(data, bot, p)
                            return False
                        proof['beforeStore'] = count_store(row, proof['item'])
                        proof['beforeBag'] = quantity(inventory(state), proof['item'])
                    journal.submit(data, bot, entry, p, order, proof, state, 'step')
                    if p.get('job'):        # (the order went out: not a refusal of the zone's gate)
                        try:                # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
                            import chooser
                            chooser.note(data, bot, 'mechanical_orders' if p.get('mechanical') else 'workplan_runtime',
                                         '%s: %s' % (p.get('name') or 'дело', step.get('label') or order.get('do') or ''),
                                         current=chooser.occupation_now(data, bot))
                        except Exception:      # noqa: BLE001
                            pass
            journal.save(data, bot, p)
            if p['phase'] in journal.TERMINAL:
                clear_requests(data, bot, p)
                journal.save(data, bot, p)
            announce(brain, p)
            return bool(p.get('job')) or p['phase'] == 'ready' or holds(p)
    except Exception as exc:
        brain.error = 'дело: ' + str(exc)
        # A broken journal must not let the routine overwrite an unknown command.
        return True


def destination_ready(plan, rows):
    destination = (plan.get('goal') or {}).get('destination')
    if destination:
        row = at_store(rows, destination)
        if not row or int(row.get('free') or 0) <= 0:
            return False
    for step in plan['steps'][plan['index']:]:
        proof = step['proof']
        if proof['kind'] != 'delivery':
            continue
        row = at_store(rows, proof['pos'])
        if not row:
            return False
        # A non-empty matching stack can still accept more, but census does not
        # expose per-slot capacity. A free slot is a conservative preflight.
        if int(row.get('free') or 0) <= 0:
            return False
    return True
