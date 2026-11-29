"""Short, atomic stock claims for common work orders; consumed claims await census.

The native take still validates actual stock. These claims prevent two planners
from promising the same observed units; they do not invent or move inventory.
"""
import copy
import json
from pathlib import Path
import time

import workplaces
import workplans


def _path(data):
    return Path(data) / 'claudebots/work-stock.json'


def _load(data, rows, now):
    path = _path(data)
    claims = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    kept = []
    for claim in claims:
        row = next((r for r in rows if r['pos'] == claim['pos']), None)
        if claim.get('ended'):
            if row and row.get('seen', 0) > claim['ended']:
                continue
            if now > claim['ended'] + 180:
                continue  # any old census is already inadmissible at this age
        else:
            plan = workplans.read(data, claim['bot'])
            job = plan.get('job') or {}
            if plan.get('id') != claim['owner'] or plan.get('phase') in workplans.TERMINAL:
                continue
            if not job and now > claim['at'] + 10:
                continue  # crash before the command journal was published
            if now - plan.get('updated', claim['at']) > 300:
                continue  # the owner stopped polling; do not monopolize stock forever
        kept.append(claim)
    return kept


def available(data, rows):
    with workplaces._lock(data, '_workstock'):
        claims = _load(data, rows, time.time())
    result = copy.deepcopy(rows)
    for row in result:
        for claim in claims:
            if claim['pos'] == row['pos']:
                code = claim['code']
                row['items'][code] = max(0, row['items'].get(code, 0) - claim['n'])
    return result


def acquire(data, bot, plan, row, code, n):
    with workplaces._lock(data, '_workstock'):
        now = time.time()
        claims = _load(data, [row], now)
        held = sum(c['n'] for c in claims if c['pos'] == row['pos'] and c['code'] == code)
        amount = min(n, max(0, row['items'].get(code, 0) - held))
        if amount:
            claims.append(dict(owner=plan['id'], bot=bot, pos=row['pos'], code=code, n=amount, at=now))
        workplans.atomic(_path(data), claims)
        return amount


def settle(data, plan, ended=None):
    with workplaces._lock(data, '_workstock'):
        claims = _load(data, [], time.time())
        for claim in claims:
            if claim['owner'] == plan['id'] and not claim.get('ended'):
                claim['ended'] = ended or time.time()
        workplans.atomic(_path(data), claims)


def release(data, plan):
    with workplaces._lock(data, '_workstock'):
        claims = _load(data, [], time.time())
        workplans.atomic(_path(data), [c for c in claims if c['owner'] != plan['id'] or c.get('ended')])
