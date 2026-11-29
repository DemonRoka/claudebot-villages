"""Prepare one real kiln load and remember its reported contents.

Installed survival assets: shingles form12, maxFireable48; three pits may burn.
The recipe and kiln still consume items through native game actions.
"""
import re
import time
import os

SHINGLE_CAP = 48
SHINGLE_YIELD = 12


def finished_pits(ctx, rt):
    """Fresh physical stock also detects firing completed by a skipped night."""
    import routine as r
    census = r.ctl.read_json(os.path.join(ctx.data, 'claudebots', 'stores.json')) or {}
    ready = set()
    for area in census.get('areas') or []:
        stamp = area.get('t', 0)
        if area.get('key') != 'village-%s' % ctx.vid or time.time()-stamp > 180:
            continue
        for row in rt.flag('kilns') or []:
            if stamp <= row.get('t', 0):
                continue
            stock = next((s for s in area.get('stores') or [] if s.get('pos') == row.get('pit')), {})
            items = stock.get('items') or {}
            if stock.get('kind') == 'pile' and stock.get('block') != 'pitkiln' and items and all(r.FIRED.search(k) for k in items):
                ready.add(tuple(row['pit']))
    return ready


def contents(text):
    match = re.search(r'(?:^|; )firing: ([^;]+)', text or '')
    if not match:
        return None
    out = {}
    for piece in match[1].split(', '):
        m = re.fullmatch(r'(?:game:)?([a-z0-9-]+) x([1-9]\d*)', piece)
        if not m:
            return None
        out[m[1]] = out.get(m[1], 0) + int(m[2])
    return out


def wares(items):
    import routine as r
    out = {}
    for code, n in (items or {}).items():
        key = r.ware_of(code)
        if key:
            out[key] = out.get(key, 0) + n
    return out


def record(rt, ctx, msg):
    import routine as r
    import kilnretry
    m = re.search(r'the kiln at (-?\d+) (-?\d+) (-?\d+) burns', msg or '')
    if not m:
        return
    pit = [int(v) for v in m.groups()]
    items = contents(msg)
    row = dict(pit=pit, t=time.time(), vessel=any(k.startswith('storagevessel-') for k in (items or {})), wares=wares(items))
    if items is not None:
        row['contents'] = items
    minutes = re.search(r'\(about ([0-9]+(?:\.[0-9]+)?) min\)', msg)
    if minutes:
        row['ready'] = time.time() + max(60, float(minutes[1])*60*1.1 + 60)
    rt.set_flag('kilns', [k for k in rt.flag('kilns') or [] if k.get('pit') != pit] + [row])
    kilnretry.clear(rt, pit)
    rt.set_flag('kiln-went', None)
    if r.in_area(r.kiln_area(ctx), pit) and pit not in (rt.flag('kiln-yard') or []):
        rt.set_flag('kiln-yard', (rt.flag('kiln-yard') or []) + [pit])
    rt.set_flag('kiln-fails', 0)
    rt.set_flag('kiln-ok', None)
    rt.set_flag('kiln-pits', [p for p in rt.flag('kiln-pits') or [] if p != pit])


def taken(rt, ctx, msg):
    """A durable removal receipt, including when no take deed can be recreated."""
    import routine as r
    import kilnretry
    match = re.search(r'took .+ out of the pit at (-?\d+) (-?\d+) (-?\d+)', msg or '')
    if not match:
        return
    pit = [int(v) for v in match.groups()]
    emptied = dict(rt.flag('kiln-taken-at') or {})
    emptied[kilnretry.key(pit)] = time.time()
    rt.set_flag('kiln-taken-at', dict(sorted(emptied.items(), key=lambda item: item[1])[-16:]))
    rt.set_flag('kilns', [k for k in rt.flag('kilns') or [] if k.get('pit') != pit])
    rt.set_flag('formed', None)
    kilnretry.clear(rt, pit)
    if not r.in_area(r.kiln_area(ctx), pit) and pit not in (rt.flag('pits-fill') or []):
        rt.set_flag('pits-fill', (rt.flag('pits-fill') or []) + [pit])


def audit(ctx, rt, row):
    import routine as r
    pit = row.get('pit')
    if not pit or row.get('audit_after', 0) > time.time():
        return None
    def defer(rr, cc, msg):
        for kn in rr.flag('kilns') or []:
            if kn.get('pit') == pit:
                kn['audit_after'] = time.time() + 300
    def observed(rr, cc, msg):
        line = next((x for x in (msg or '').splitlines() if x.startswith('%d %d %d: ' % tuple(pit))), '')
        if not re.search(r'\[(?:BlockEntityPitKiln|BlockEntityGroundStorage)\]', line):
            return defer(rr, cc, msg)
        items = {}
        for code, n in re.findall(r'\[[0-3]\] (?:game:)?([a-z0-9-]+) x(\d+)', line):
            items[code] = items.get(code, 0) + int(n)
        if not items:
            return defer(rr, cc, msg)
        for kn in rr.flag('kilns') or []:
            if kn.get('pit') == pit:
                kn['contents'], kn['wares'] = items, wares(items)
                kn.pop('audit_after', None)
    return r.Deed('kiln-audit-%d-%d-%d' % tuple(pit), 'уточнить реальную загрузку печи',
                  ['inspect','pos=%d,%d,%d' % tuple(pit)], done=observed, fail=defer, night=True, quiet=True)


def shingle_plan(ctx, rt, orders=None):
    import routine as r
    orders = orders if orders is not None else r.ware_orders(ctx,rt)
    shingle_orders = [o for o in orders if o['ware']=='shingle']
    if not shingle_orders:
        return None
    # Audit old saves rather than attribute unknown ceramics to a colour.
    if any(k.get('wares',{}).get('shingle') and 'contents' not in k for k in rt.flag('kilns') or []):
        return None
    raw_code,_ = ctx.best(r'^shingle-raw-(red|blue|fire)$')
    # Red or blue clay (materials.py, 15.11): the fire clay is kept for the oven and fire bricks, no shingles of it.
    clay_code,_ = ctx.best(r.clay_ok(ctx))
    default = (raw_code if raw_code and not raw_code.endswith('-fire') else clay_code or 'clay-red').split('-')[-1]
    groups = {}
    for order in shingle_orders:
        colour = r.ware_colour(order) or default
        if colour == 'fire':
            colour = default
        groups[colour] = groups.get(colour,0) + order['n']
    for colour,wanted in groups.items():
        raw='shingle-raw-'+colour
        fired='shingle-burned-'+('black' if colour=='blue' else colour)
        burning=sum((k.get('contents') or {}).get(raw,0)+(k.get('contents') or {}).get(fired,0) for k in rt.flag('kilns') or [])
        target=min(SHINGLE_CAP, max(0,wanted-ctx.count('^'+fired+'$')-burning))
        short=target-ctx.count('^'+raw+'$')
        if short<=0:
            continue
        batches=min(4,(short+SHINGLE_YIELD-1)//SHINGLE_YIELD)
        clay='clay-'+colour
        available=ctx.count('^'+clay+'$')
        cost=r.WARES['shingle'][4]
        if available<cost:
            take=r.from_store(ctx,clay,batches*cost-available)
            if take:
                return take
            continue
        batches=min(batches,available//cost)
        return r.Deed('ware-shingle','слепить партию черепицы: %d шт.' % (batches*SHINGLE_YIELD),
                      ['form','what=shingle','qty=12','n=%d'%batches,'clay='+colour],ok=r'formed|crafted [1-9]')
    return None


def preparing(ctx, rt):
    """Wait for a fuller load only when there is an actionable forming/restock task."""
    if not ctx.count(r'^shingle-raw-'):
        return False
    d = shingle_plan(ctx,rt)
    return d is not None and rt.st.get('aside',{}).get(d.key,0)<=time.time()
