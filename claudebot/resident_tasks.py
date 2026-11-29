"""Read-only inventory of existing resident orders; no duplicate projects."""
import json
from pathlib import Path
import workplans
import workbridge


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}


def collect(data):
    root = Path(data)/'claudebots'
    board = read(root/'village.json')
    result = []
    for bot in read(root/'bots.json').get('bots', []):
        bid = bot['id']; home = root/str(bid)
        rt = read(home/'brain/routine.json')
        member = (board.get('members') or {}).get(str(bid), {})
        orders = []
        for place in board.get('villages', []):
            for p in place.get('projects', []):
                if p.get('state') not in ('done', 'dropped') and bid in (p.get('for'), p.get('builder')):
                    road = p.get('road') or {}
                    prep = road.get('preparation') or {}
                    orders.append(dict(source='project', id=p['id'], name=p.get('title'), phase=p.get('state'),
                        progress=prep.get('cursor'), total=max(0,len(road.get('points',[]))-1) or None))
            for want in place.get('wants', []):
                if want.get('for') == bid:
                    orders.append(dict(source='request', id=want['id'], name=want['item'], n=want['n'], why=want.get('why')))
        for bill in rt.get('bills', []):
            orders.append(dict(source='bill', **bill))
        for name in ('miner', 'courier', 'farmyard'):
            profile = read(home/(name+'.json'))
            if profile.get('commission'):
                orders.append(dict(source=name, name='освоение месторождения', **profile['commission']))
        result.append(dict(id=bid, name=bot.get('name'), brain=bot.get('brain'), on=rt.get('on'),
            current=rt.get('current'), job=rt.get('job'), orders=orders,
            common=workplans.read(data,bid), specialised=workbridge.routine_read(data,bid)))
    return result


def describe(data, bot):
    row = next((x for x in collect(data) if x['id']==bot), None)
    if not row:return 'Житель не найден.'
    lines = ['Задания: '+row['name']]
    for p in row['orders']:
        label=p.get('name') or p.get('ware') or p.get('id')
        lines.append('%s %s: %s%s'%(p['source'],p.get('id',''),label,
            ' — %s/%s'%(p['progress'],p['total']) if p.get('total') else ''))
    cur=row.get('specialised') or {}
    if cur:lines.append('Последний этап через общий журнал: '+cur['name']+'; '+cur['phase'])
    if row.get('common'):lines.append(workplans.brief(data,bot))
    return '\n'.join(lines)
