"""Finite AI-negotiated NPC trades, executed by the native atomic market.

Prices, partners, quantities and spoken offers are supplied by the AI. This
module only handles travel, the exact published quote and verified receipts.
"""
import json
import math
import os
import time

import deliveries
import handoffs
import jsonio


def sync_food(rt, ctx, cfg):
    """Publish the finite cargo quota before leaving; clear it after actual delivery. The agent's own part of the file
    (`agent`: {code: n}, written by handles_trade `keepfood`) is kept and added to the cargo's."""
    if not cfg.get('reserve_food'):
        return True
    keep = {}
    records = state(rt)['trades']
    for trade in cfg['trades']:
        if trade['side'] == 'buy' and trade.get('deliver'):
            n = max(0, trade['n'] - records.get(trade['id'], {}).get('delivered', 0))
            if n:
                keep[trade['code']] = keep.get(trade['code'], 0) + n
    path = os.path.join(ctx.data, 'claudebots', str(ctx.id), 'food-reserve.json')
    previous = jsonio.read(path)
    previous_doc = previous if isinstance(previous, dict) else {}
    # (A file the agent alone wrote — owner "agent", before the trip took it over — is all the agent's.)
    agent = previous_doc.get('agent', previous_doc.get('keep') if previous_doc.get('owner') == 'agent' else None)
    agent = {c: n for c, n in agent.items() if type(n) is int and 0 < n <= 4096} if isinstance(agent, dict) else {}
    for code, n in agent.items():
        keep[code] = min(4096, keep.get(code, 0) + n)
    doc = {'version': 1, 'owner': 'courier', 'keep': keep}
    if agent:
        doc['agent'] = agent
        why = previous_doc.get('why') or {}
        if isinstance(why, dict) and any(c in agent for c in why):
            doc['why'] = {c: w for c, w in why.items() if c in agent}
    if previous != doc:
        jsonio.write(path, doc)
    native = ctx.state().get('foodReserve') or {}
    ready = native.get('keep') == keep and not native.get('error') and native.get('publishedOffersProtected') is True
    s = state(rt)
    if ready:
        s.pop('reserve_wait', None)
    elif time.time() - s.setdefault('reserve_wait', time.time()) > 15:
        rt.notice('food-reserve', 'Сервер ещё не подтвердил резерв перевозимых товаров. Рейс ждёт подтверждения; ' + str(native.get('error') or 'нужна актуальная версия мода.'))
    return ready


def valid(cfg):
    try:
        ids = set()
        for trade in cfg['trades']:
            assert trade['id'] not in ids
            ids.add(trade['id'])
            assert isinstance(trade['id'], str) and trade['id'].isalnum()
            assert trade['side'] in ('buy', 'sell')
            assert type(trade['peer']) is int and trade['peer'] > 0
            assert type(trade['n']) is int and 0 < trade['n'] <= 256
            assert type(trade['gears']) is int and 0 < trade['gears'] <= 64
            assert trade['code'] and all(c.islower() or c.isdigit() or c == '-' for c in trade['code'])
            assert trade['code'] != 'gear-rusty'
        assert isinstance(cfg['treasury'], list) and len(cfg['treasury']) == 3
        # The capital adds up over all trips (a trip's trades stay as accounts); each trade is bounded on its own above.
        assert 0 < cfg['capital'] <= 4096
    except (AssertionError, KeyError, TypeError):
        return False
    return True


def state(rt):
    return rt.memory().setdefault('market', {'trades': {}, 'returned': 0})


def closing(rt, cfg):
    """Only settled trips have a short unload/accounting priority at home."""
    s = state(rt)
    if not cfg.get('trades') or any(not s['trades'].get(t['id'], {}).get('done') for t in cfg['trades']):
        return False
    if any(t.get('deliver') and s['trades'][t['id']].get('delivered', 0) < t['n'] for t in cfg['trades'] if t['side']=='buy'):
        return True
    balance = cfg['capital'] + sum(t['gears'] * (1 if t['side']=='sell' else -1) for t in cfg['trades'])
    return s['returned'] < balance


def matches(offer, trade):
    price = offer.get('price') or []
    goods = offer.get('give') or {}
    return bool(offer.get('quote')) and not offer.get('task') and \
        goods.get('what', '').lstrip('=') == trade['code'] and goods.get('n') == trade['n'] and \
        len(price) == 1 and price[0].get('what', '').lstrip('=') == 'gear-rusty' and price[0].get('n') == trade['gears']


def poll(rt, ctx, cfg):
    """Read only new local native events; recover a sale even while the panel was off."""
    s = state(rt)
    path = os.path.join(ctx.data, ctx.entries[ctx.id]['events'])
    try:
        size = os.path.getsize(path)
        offset = s.get('offset', 0)
        if offset > size:
            offset = 0
        with open(path, 'rb') as stream:
            stream.seek(offset)
            for _ in range(2000):
                at = stream.tell()
                line = stream.readline()
                if not line or not line.endswith(b'\n'):
                    stream.seek(at)
                    break
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if event.get('type') != 'deal' or event.get('state') not in ('bought', 'sold'):
                    continue
                for trade in cfg['trades']:
                    record = s['trades'].get(trade['id'], {})
                    identified = event.get('quote') == record.get('quote') if record.get('quote') else False
                    if trade['side'] == 'sell' and event.get('contract') == trade['id']:
                        identified = True
                    if record.get('done') or not identified:
                        continue
                    if event.get('what') != trade['code'] or event.get('n') != trade['n'] or event.get('paid') != trade['gears'] or event.get('currency') != 'gear-rusty':
                        continue
                    if event.get('peerBot') != trade['peer']:
                        continue
                    if event['state'] != ('bought' if trade['side'] == 'buy' else 'sold'):
                        continue
                    record.update(done=True, at=event.get('t'), peer=event.get('peerBot'), receipt=event)
                    rt.notice('trade-' + trade['id'], 'Сделка состоялась: %s ×%d, %d шестерёнок. Можно поговорить с соседом о результате.' % (trade['code'], trade['n'], trade['gears']))
            s['offset'] = stream.tell()
    except OSError:
        pass


def receipt(rt, job, message):
    """Delivery and cash return are also counted by real native results."""
    key = job['key']
    if not key.startswith('market-deliver-') and key != 'market-cash':
        return False
    import courier
    command = json.loads(job['argv'][1])
    actual = courier.deposited(command, message) if command['do'] == 'store' else deliveries.given(command['player'], command['what'].lstrip('='), message)
    actual = min(actual, command.get('n', 0))
    if actual <= 0:
        rt._failed(job, 'Передача не подтверждена: ' + message[:160], rt.brain)
        return True
    s = state(rt)
    seen = s.setdefault('receipts', {})
    if job['id'] not in seen:
        seen[job['id']] = actual
        if key == 'market-cash':
            s['returned'] += actual
        else:
            cid = key.removeprefix('market-deliver-')
            record = s['trades'].setdefault(cid, {})
            record['delivered'] = record.get('delivered', 0) + actual
    return True


def approach(rt, ctx, peer):
    """A real walk plus the existing recipient hold, not teleportation."""
    target = ctx.pos(peer)
    if not target or time.time() - ctx.state(peer).get('ts', 0) > 30:
        return None
    if math.dist(ctx.pos(), target) <= 3.2:
        return None
    d = rt.action('market-approach-' + str(peer), 'подойти к ' + ctx.name(peer), {'do': 'come', 'player': ctx.name(peer)})
    d.hold = peer
    return d


def plan(rt, ctx, cfg, side):
    s = state(rt)
    # Changing the meaning of an old id would corrupt a settled account.
    for trade in cfg['trades']:
        record = s['trades'].setdefault(trade['id'], {})
        signature = [trade[k] for k in ('side', 'peer', 'code', 'n', 'gears')]
        if 'terms' in record and record['terms'] != signature:
            rt.notice('terms-' + trade['id'], 'У уже начатой сделки изменены условия. Нужен отдельный новый номер сделки.')
            return
        record['terms'] = signature
    poll(rt, ctx, cfg)
    if not sync_food(rt, ctx, cfg):
        return
    pending = [t for t in cfg['trades'] if not s['trades'].get(t['id'], {}).get('done')]
    if side == 'base':
        for trade in cfg['trades']:
            record = s['trades'].get(trade['id'], {})
            destination = trade.get('deliver')
            n = trade['n'] - record.get('delivered', 0)
            if trade['side'] != 'buy' or not record.get('done') or not destination or n <= 0:
                continue
            have = ctx.count('^' + trade['code'] + '$')
            if have < n:
                rt.notice('missing-' + trade['id'], 'Купленный груз неполон: %s, осталось %d из %d. Нужна сверка.' % (trade['code'], have, n))
                return
            if 'bot' in destination:
                peer = destination['bot']
                if not handoffs.can_receive(ctx.state(peer)):
                    rt.notice('receiving-' + trade['id'], '%s занята работой; передам покупку, когда освободится.' % ctx.name(peer))
                    return
                d = approach(rt, ctx, peer)
                if d:
                    yield d
                    return
                command = {'do': 'give', 'player': ctx.name(peer), 'what': '=' + trade['code'], 'n': n}
            else:
                command = {'do': 'store', 'pos': destination['store'], 'what': '=' + trade['code'], 'n': n}
            yield rt.action('market-deliver-' + trade['id'], 'передать покупку дома: ' + trade['code'], command)
            return
        if not pending:
            spent = sum(t['gears'] for t in cfg['trades'] if t['side'] == 'buy')
            earned = sum(t['gears'] for t in cfg['trades'] if t['side'] == 'sell')
            remaining = cfg['capital'] + earned - spent - s['returned']
            if remaining > 0:
                if ctx.count('^gear-rusty$') < remaining:
                    rt.notice('cash-missing', 'Наличность не сходится с расчётом рейса; казну нужно сверить.')
                    return
                yield rt.action('market-cash', 'вернуть выручку и остаток в казну',
                                {'do': 'store', 'pos': cfg['treasury'], 'what': '=gear-rusty', 'n': remaining})
                return
            rt.notice('market-complete', 'Торговый рейс завершён: покупки привезены, остаток денег возвращён в казну. Обсуди с соседями новые нужды и следующую поездку.')
            return
        cost = sum(t['gears'] for t in pending if t['side'] == 'buy')
        if ctx.count('^gear-rusty$') < cost:
            rt.notice('capital', 'Для согласованных покупок нужно %d шестерёнок. Нужен оговорённый оборотный капитал.' % cost)
            return
        for trade in pending:
            if trade['side'] == 'sell' and ctx.count('^' + trade['code'] + '$') < trade['n']:
                rt.notice('parcel-' + trade['id'], 'Перед выездом нужен согласованный груз: %s ×%d.' % (trade['code'], trade['n']))
                return
        food = cfg.get('travel_food')
        if food and ctx.body().get('sat', 0) < food.get('sat', 900):
            if ctx.count('^' + food['code'] + '$'):
                yield rt.action('market-pack-meal', 'поесть перед торговой дорогой', {'do':'eat','what':'='+food['code']})
            else:
                rt.notice('travel-food', 'Перед поездкой закончилась собственная дорожная еда; груз для соседей остаётся в резерве.')
            return
        yield rt.route(ctx, cfg, 'outbound')
        return
    if not pending:
        yield rt.route(ctx, cfg, 'inbound')
        return
    if cfg.get('buy_first') and any(t['side'] == 'buy' for t in pending):
        pending = [t for t in pending if t['side'] == 'buy']
    for trade in pending:
        record = s['trades'][trade['id']]
        peer = trade['peer']
        if trade['side'] == 'sell':
            offers = ctx.state().get('trade', {}).get('offers', [])
            existing = next((o for o in offers if matches(o, trade) and o.get('contract') == trade['id'] and o.get('buyer') == ctx.name(peer)), None)
            if existing:
                record['quote'] = existing['quote']
                rt.notice('offer-ready-' + trade['id'], 'Партия для %s выставлена: %s ×%d за %d шестерёнок. Уместно лично позвать покупателя к обмену.' % (ctx.name(peer),trade['code'],trade['n'],trade['gears']))
                continue
            if record.get('quote'):
                # It disappeared: first reconcile the seller's native sold event.
                rt.notice('quote-' + trade['id'], 'Предложение исчезло без подтверждённого расчёта. Нужна сверка сделки.')
                continue
            if ctx.count('^' + trade['code'] + '$') < trade['n']:
                rt.notice('parcel-' + trade['id'], 'Не хватает товара для обещанной партии: ' + trade['code'])
                continue
            yield rt.action('market-offer-' + trade['id'], 'выставить согласованную партию: ' + trade['code'],
                {'do': 'trade', 'list': 'offer', 'act': 'add', 'price': 'gear-rusty:%d' % trade['gears'],
                 'contract': trade['id'], 'buyer': ctx.name(peer),
                 'give': {'what': '=' + trade['code'], 'n': trade['n']}, 'text': trade['text']})
            return
        if time.time() - ctx.state(peer).get('ts', 0) > 30:
            continue
        offer = next((o for o in ctx.state(peer).get('trade', {}).get('offers', []) if matches(o, trade) and o.get('buyer') in (None, ctx.name(ctx.id))), None)
        if not offer:
            rt.notice('offer-' + trade['id'], '%s ещё не выставил согласованную партию %s ×%d за %d шестерёнок.' % (ctx.name(peer), trade['code'], trade['n'], trade['gears']))
            continue
        if not handoffs.can_receive(ctx.state(peer)):
            continue
        d = approach(rt, ctx, peer)
        if d:
            yield d
            return
        record['quote'] = offer['quote']
        rt.save()  # persist the exact accepted revision BEFORE the native exchange
        yield rt.action('market-buy-' + trade['id'], 'купить ' + trade['code'] + ' у ' + ctx.name(peer),
                        {'do': 'trade', 'act': 'buy', 'player': ctx.name(peer), 'item': offer['id'], 'quote': offer['quote']})
        return
