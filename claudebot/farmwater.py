"""Read exact irrigation cells; a map's '~' conflates water and lake ice."""
import re


def report(message, pos):
    label = ' '.join(str(int(v)) for v in pos)
    match = re.search(r'^' + re.escape(label) + r': (.+)$', message or '', re.M)
    if not match or match[1].startswith('not loaded'):     # (the mod's inspect of a place not loaded, e177)
        return None
    parts = [part.strip().removeprefix('game:') for part in match[1].split(' + ')]
    if 'lakeice' in parts and parts[0] == 'air':
        return {'state': 'ice'}
    if any(p.startswith('water-') for p in parts) and parts[0] == 'air':
        return {'state': 'water'}
    return {'state': 'blocked', 'block': match[1][:80]}


def holes(cfg):
    """Only explicit existing holes in this assigned plot; never create new water."""
    area = cfg['area']
    for p in cfg.get('water_holes', []):
        if (isinstance(p, list) and len(p) == 3 and
                all(type(v) is int for v in p) and p[1] == cfg.get('field_y') and
                area[0] <= p[0] <= area[2] and area[1] <= p[2] <= area[3]):
            yield p
