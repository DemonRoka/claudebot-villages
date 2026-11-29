"""Versioned map edits and their production bindings, committed in one registry write."""
import copy
import math
import time
import uuid
import zones
import workplans


def enclosed(bounds, b):
    return any(all(p[i] <= b[i] and b[i+3] <= p[i+3] for i in range(3)) for p in bounds)


def reshape(data, zid, bounds, revision):
    bounds = zones.boxes(bounds)
    with zones._lock(data):
        r = zones.registry(data)
        before = copy.deepcopy(r)
        z = r['zones'][zones.identifier(zid)]
        if type(revision) is not int or revision != z['revision']:
            raise ValueError('Границы уже изменены. Открой редактор зоны заново.')
        old = copy.deepcopy(z['boxes'])
        if old == bounds:
            return z
        changed = {zid}
        z['boxes'] = bounds
        # A meadow's dedicated parent volume follows it. Other volumes stay put.
        child, previous = z, old
        while child.get('parent'):
            p = r['zones'][child['parent']]
            was = copy.deepcopy(p['boxes'])
            proposed = [b for b in was if b not in previous]
            for b in child['boxes']:
                if not enclosed(proposed, b):
                    proposed.append(b)
            # Retain coverage used by another child, even if volumes coincided.
            for sibling in r['zones'].values():
                if sibling.get('parent') == p['id'] and sibling['id'] != child['id']:
                    for b in sibling['boxes']:
                        if not enclosed(proposed, b): proposed.append(b)
            try: p['boxes'] = zones.boxes(proposed)
            except ValueError as exc:
                raise ValueError('Общий объём родительской зоны: ' + str(exc)) from exc
            if p['boxes'] != was: changed.add(p['id'])
            child, previous = p, was
        for item in r['zones'].values():
            if item.get('parent') and any(not enclosed(r['zones'][item['parent']]['boxes'], b) for b in item['boxes']):
                raise ValueError('Границы исключают дочернюю зону: ' + item['name'])
        # Do not invalidate a command already handed to the physical worker.
        affected = [before['zones'][i] for i in changed] + [r['zones'][i] for i in changed]
        for item in r['zones'].values():
            if not any(zones.overlap(item, a) for a in affected): continue
            if item.get('run'):
                raise ValueError('Сначала останови и отмени ручную цепочку в зоне «' + item['name'] + '».')
            if item.get('farm'):
                m = zones._read(zones.root(data)/'memory'/(item['id']+'.json'))
                if m.get('job') or m.get('dispatchingUntil', 0) > time.time():
                    raise ValueError('Сейчас выполняется шаг хозяйства. Дождись его завершения и нажми «Сохранить»; черновик останется на карте.')
        # Resolve legacy meadow bindings once by exact volume, then persist the ID.
        for owner in r['zones'].values():
            if not owner.get('farm'): continue
            cfg = owner['farm']['config']; touched = False
            for entry in cfg.get('meadows', []):
                linked = entry.get('zoneId') == zid or (not entry.get('zoneId') and entry.get('box') in old
                    and z.get('parent') == owner['id'])
                if not linked: continue
                if len(bounds) != 1:
                    raise ValueError('Для сенокоса нужен один объём; отдельный луг создай отдельной зоной.')
                b = bounds[0]
                entry.update(zoneId=zid, box=b[:], pos=[(b[0]+b[3])//2, min(b[4], max(b[1], entry['pos'][1])), (b[2]+b[5])//2])
                # Old approach paths end at the former meadow. Use the pathfinder.
                entry.pop('path', None); entry.pop('back', None)
                touched = True
            if z.get('parent') == owner['id'] and z['kind'] == 'garden' and len(old) == 1 and cfg.get('area') == [old[0][0],old[0][2],old[0][3],old[0][5]]:
                if len(bounds) != 1: raise ValueError('Для огорода хозяйства нужен один объём.')
                b = bounds[0]; cfg['area'] = [b[0],b[2],b[3],b[5]]
                cfg['field_y'] = min(b[4], max(b[1], cfg['field_y'] + b[1]-old[0][1]))
                touched = True
            if owner['id'] in changed or touched:
                # Moving a working area must not silently strand fixed equipment.
                def points(value, key=''):
                    if isinstance(value, dict):
                        for k,v in value.items():
                            if k != 'meadows': yield from points(v,k)
                    elif isinstance(value, list):
                        if len(value)==3 and all(type(n) in (int,float) for n in value): yield value
                        else:
                            for v in value: yield from points(v,key)
                previous_owner = before['zones'][owner['id']]
                for p in points(cfg):
                    if zones.contains(previous_owner,p) and not zones.contains(owner,p):
                        raise ValueError('Новые границы исключают сохранённую точку хозяйства: ' + ', '.join(map(str,p)))
                anchor = cfg.get('anchor')
                if anchor:
                    cfg['radius'] = max(cfg.get('radius',100), math.ceil(max(math.dist(anchor,p) for b in owner['boxes'] for p in (b[:3],b[3:])) + 24))
                owner['farm']['revision'] = owner['farm'].get('revision',0)+1
                changed.add(owner['id'])
        now = time.time()
        for ident in changed:
            item = r['zones'][ident]
            item.update(revision=item['revision']+1, updated=now, geometryOverride=True)
            item.pop('observation',None); item.pop('pending',None)
        # Durable undo evidence; a rejected edit never writes either file.
        workplans.atomic(zones.root(data)/'geometry-history'/(uuid.uuid4().hex+'.json'),
                         dict(at=now,edited=zid,zones={i:before['zones'][i] for i in changed}))
        zones._write(data,r)
        return z
