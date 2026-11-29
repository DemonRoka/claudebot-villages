"""Bounded rotation of explicitly assigned household hay patches; no model calls."""
import math
import re

import jsonio


def patches(cfg):
    """Only configured finite positions/routes within this household's work area."""
    if cfg.get('_zone'):
        yield from zone_patches(cfg)
        return
    anchor = cfg.get('anchor')
    radius = cfg.get('radius', 100)
    seen = set()
    entries = cfg.get('meadows')
    if not isinstance(entries, list) or not isinstance(anchor, list) or len(anchor) != 3:
        return
    if not all(isinstance(v, (float, int)) and math.isfinite(v) for v in anchor):
        return
    if not isinstance(radius, (float, int)) or not math.isfinite(radius) or radius <= 0:
        return

    def valid(pos, margin=0):
        return (isinstance(pos, list) and len(pos) == 3
                and all(isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) for v in pos)
                and math.dist(pos, anchor) + margin <= radius)

    for entry in entries[:16]:
        if not isinstance(entry, dict) or not valid(entry.get('pos'), 12):
            continue
        pos = entry['pos']
        key = 'yard-hay-mow-' + '-'.join(str(v) for v in pos)
        if key in seen:
            continue
        route, back = entry.get('path', []), entry.get('back', [])
        if (not isinstance(route, list) or not isinstance(back, list)
                or len(route) > 32 or len(back) > 32 or not all(valid(p) for p in route + back)):
            continue
        seen.add(key)
        command = {'do': 'seq', 'steps': [
            {'do': 'goto', 'path': route} if route else {'do': 'goto', 'pos': pos},
            {'do': 'mow', 'pos': pos, 'r': 12, 'swings': 32},
        ]}
        if cfg.get('_zone'):
            import zones
            try:
                b = zones.boxes([entry.get('box')])[0]
                if not all(zones.contains({'boxes':cfg['_boxes']}, p) for p in (b[:3],b[3:])):continue
            except (ValueError,TypeError):continue
            command['steps'][1]['box'] = b
        if back:
            command['steps'].append({'do': 'goto', 'path': back})
        yield key, command


ZONE_FEW = 3            # a zone tile that gave fewer tufts than this was bare
ZONE_BARE_RUN = 3       # bare tiles in a row (within the hour): the meadow is cut bare
ZONE_REST = 2 * 3600    # …and rests at least this long (till it grows back: regrow_at)

# Cut tall grass is tallgrass-eaten, which grows back to tallgrass-medium after 200 game hours — counted only in hours at
# 8 °C or more, and started over in an hour below −1 °C (blocktypes/plant/tallgrass.json transientProps,
# BlockEntityTransient.CheckTransition). In winter a meadow cut bare stays bare till spring: 22.10 (e437) at −11 °C the
# yard's meadow, cut in the autumn, rested 2 h at a time and Аве walked out to it three times every two hours — «mowed 0».
REGROW_HOURS = 200
REGROW_STOP = 8.0
REGROW_RESET = -1.0


def _hour_temp(lo, hi, h):
    """The temperature at hour h of a day with the low lo at 4:00 and the high hi at 16:00, a cosine between (as
    routine.crop_season reads the game's forecast)."""
    if 4 <= h <= 16:
        return lo + (hi - lo) * (1 - math.cos(math.pi * (h - 4) / 12.0)) / 2
    return hi - (hi - lo) * (1 - math.cos(math.pi * ((h - 16) % 24) / 12.0)) / 2


def regrow_at(data, t):
    """The real time when tall grass cut bare at real time t is grown back, by the game's forecast at the spawn
    (admin-players.json cal: day of the world, hours per day, calendar speed; home.night/day — the temperature at 4:00
    and 16:00 of each day of the year); None without a forecast. Not within a year: a year on."""
    import os
    try:
        snap = jsonio.read(os.path.join(data, 'admin-players.json'))
        cal = snap['cal']
        home, ts, days0 = cal['home'], float(snap['ts']), float(cal['days'])
        night, day, hpd, speed = home['night'], home['day'], int(cal.get('hpd') or 24), float(cal.get('speed') or 30)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not night or len(night) != len(day) or speed <= 0 or hpd <= 0:
        return None
    hour_s = 3600.0 / speed                         # real seconds in a game hour (30: two minutes)
    start = int(math.floor((days0 + (t - ts) / (hpd * hour_s)) * hpd))
    left = REGROW_HOURS
    for hour in range(start, start + len(night) * hpd):
        d = hour // hpd
        temp = _hour_temp(night[d % len(night)], day[d % len(night)], hour % hpd)
        if temp < REGROW_RESET:
            left = REGROW_HOURS
        elif temp >= REGROW_STOP:
            left -= 1
            if left <= 0:
                return ts + ((hour + 1) / hpd - days0) * hpd * hour_s
    return t + len(night) * hpd * hour_s


def zone_rested(st, now):
    """The yard's meadow tiles all rest (a run of bare tiles, record)."""
    return float((st.get('aside') or {}).get('yard-hay-mow-zone') or 0) > now


def zone_patches(cfg):
    """Cover the entire registered meadow, including enlarged and relocated boxes."""
    import zones
    seen = set()
    for entry in cfg.get('meadows', [])[:16]:
        try:
            b = zones.boxes([entry.get('box')])[0]
            if not any(all(p[i]<=b[i] and b[i+3]<=p[i+3] for i in range(3)) for p in cfg['_boxes']):continue
        except (ValueError,TypeError,KeyError):continue
        # Native mow scans at most +/-6 vertically. Each tile fits a radius of 12.
        for y in range(b[1],b[4]+1,12):
            for x in range(b[0],b[3]+1,24):
                for z in range(b[2],b[5]+1,24):
                    tile=[x,y,z,min(x+23,b[3]),min(y+11,b[4]),min(z+23,b[5])]
                    key='yard-hay-mow-zone-'+'-'.join(map(str,tile))
                    if key in seen:continue
                    seen.add(key)
                    pos=[(tile[i]+tile[i+3])//2 for i in range(3)]
                    command={'do':'seq','steps':[
                        {'do':'goto','pos':pos},
                        {'do':'mow','pos':pos,'r':12,'swings':32,'box':tile}]}
                    # The return point stays with the farm when a meadow moves.
                    if cfg.get('anchor'):command['steps'].append({'do':'goto','pos':cfg['anchor']})
                    yield key,command


# ---- meadows the routine finds itself (13.10: the two listed by the yard were cut bare, and Аве asked the player «где
# луг? укажи точку» and «выведи меня за посёлок» while open grassland lies all round the base — he answered «решай
# самостоятельно»). The search is a mow: walk to a point on a ring round the yard and cut what grows there; a point that
# gave grass is kept as a meadow of the routine's own, one that gave nothing rests a day. No model calls. ----

PROBE_RINGS = (24, 36, 50, 65, 80)      # metres from the yard's middle (its anchor), nearest first
PROBE_DIRS = 12
PROBE_MIN = 12                          # a probe that cut this many tufts is a meadow worth coming back to
PROBE_REST = 86400                      # a point that gave nothing (or no way there) is not tried again for a day
FOUND_MAX = 12
FOUND_BARE_REST = 6 * 3600              # a found meadow cut bare grows back for hours, not the 30 min of a listed one

# 14.10 evening the first snow lay on the grass round the base (tallgrass-*-snow3), and the mod's mow left grass under snow
# alone: from then every probe cut nothing — 40-odd points «gave nothing» and rested a day, the found meadows went «bare» —
# for the snow alone, while Аве walked out every minute or two (15.10). The mow knocks the snow off first since the deploy
# that ends this window; what cut nothing inside it is no answer and is forgotten once (unblind).
SNOW_BLIND = (1791993600, 1792047720)   # 14.10 19:00 MSK → the mod's deploy 15.10 10:02 (archive …-2026-10-15-1002)


def _blind(t, n):
    return not n and SNOW_BLIND[1] is not None and SNOW_BLIND[0] <= float(t or 0) < SNOW_BLIND[1]


def unblind(st):
    """Once: the probes that cut nothing under snow are untried again, the found meadows that went bare then are not bare."""
    fy = st.setdefault('farmyard', {})
    if SNOW_BLIND[1] is None or fy.get('unblind') == SNOW_BLIND[1]:
        return
    fy['unblind'] = SNOW_BLIND[1]
    probes = fy.get('probes') or {}
    for k in [k for k, v in probes.items() if isinstance(v, dict) and _blind(v.get('t'), v.get('n'))]:
        del probes[k]
    done, aside = fy.get('completed') or {}, st.get('aside') or {}
    for f in found(st):
        key = found_key(f)
        if int(f.get('bare') or 0) > 0 and _blind(done.get(key), 0):
            f['bare'] = int(f['bare']) - 1
            if float(aside.get(key) or 0) <= float(done[key]) + FOUND_BARE_REST + 60:
                aside.pop(key, None)


def _beds_near(cfg, x, z, r=13.0):
    """The scythe's circle round (x, z) reaches the garden's beds (the yard's area): a scythe leaves eaten grass that no
    seed goes into, so no probe or found meadow there."""
    a = cfg.get('area')
    if not (isinstance(a, list) and len(a) == 4):
        return False
    dx = max(min(a[0], a[2]) - x, 0, x - max(a[0], a[2]))
    dz = max(min(a[1], a[3]) - z, 0, z - max(a[1], a[3]))
    return math.hypot(dx, dz) <= r


def found(st):
    return [f for f in (st.get('farmyard') or {}).get('found_meadows') or [] if isinstance(f, dict)
            and isinstance(f.get('x'), (int, float)) and isinstance(f.get('z'), (int, float))]


def found_key(f):
    return 'yard-hay-mow-f%d-%d' % (int(f['x']), int(f['z']))


def found_patches(cfg, st):
    """(key, command) of the meadows the routine found, the richest first; the same cool-down as the listed ones."""
    if cfg.get('_zone'):
        return  # zone production uses explicitly registered meadow volumes
    unblind(st)
    for f in sorted(found(st), key=lambda f: -int(f.get('n') or 0)):
        x, z = int(f['x']), int(f['z'])
        yield found_key(f), {'do': 'seq', 'label': 'покос у %d %d' % (x, z), 'steps': [
            {'do': 'goto', 'x': x, 'z': z, 'near': 6, 'optional': True},
            {'do': 'mow', 'x': x, 'z': z, 'r': 12, 'swings': 32}]}


def next_probe(cfg, st, now):
    """The next point to look for tall grass at — ring by ring round the yard's middle, within its radius, away from
    the beds and from every meadow known — as a command (walk there as near as it gets, mow round it), or None."""
    if cfg.get('_zone'):
        return None
    anchor, radius = cfg.get('anchor'), cfg.get('radius', 100)
    if not (isinstance(anchor, list) and len(anchor) == 3) or not isinstance(radius, (int, float)):
        return None
    unblind(st)
    tried = (st.get('farmyard') or {}).get('probes') or {}
    known = [(e['pos'][0], e['pos'][-1]) for e in cfg.get('meadows') or []
             if isinstance(e, dict) and isinstance(e.get('pos'), list) and len(e['pos']) == 3]
    known += [(f['x'], f['z']) for f in found(st)]
    for ring in PROBE_RINGS:
        if ring + 12 > radius:
            break
        for k in range(PROBE_DIRS):
            a = 2 * math.pi * k / PROBE_DIRS
            x, z = int(round(anchor[0] + ring * math.cos(a))), int(round(anchor[2] + ring * math.sin(a)))
            if now - float((tried.get('%d,%d' % (x, z)) or {}).get('t', 0)) < PROBE_REST or _beds_near(cfg, x, z):
                continue
            if any(math.hypot(x - kx, z - kz) < 14 for kx, kz in known):
                continue
            return {'do': 'seq', 'label': 'ищу луг у %d %d' % (x, z), 'steps': [
                {'do': 'goto', 'x': x, 'z': z, 'near': 6, 'optional': True},
                {'do': 'mow', 'x': x, 'z': z, 'r': 14, 'swings': 40}]}
    return None


def _probe_point(job):
    try:
        import json
        steps = json.loads(job['argv'][1]).get('steps') or []
        return int(steps[-1]['x']), int(steps[-1]['z'])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def record_probe(st, job, msg, now, ok=True):
    """The probe's answer: the point rests a day; one that cut PROBE_MIN tufts or more is kept as a found meadow."""
    if job.get('key') != 'yard-hay-probe':
        return False
    point = _probe_point(job)
    if point is None:
        return True
    m = re.search(r'\bmowed (\d+) tall grass\b', msg or '')
    n = int(m[1]) if (ok and m) else 0
    fy = st.setdefault('farmyard', {})
    fy.setdefault('probes', {})['%d,%d' % point] = {'t': round(now), 'n': n}
    if n >= PROBE_MIN:
        kept = [f for f in found(st) if math.hypot(f['x'] - point[0], f['z'] - point[1]) >= 14]
        kept.append({'x': point[0], 'z': point[1], 'n': n, 't': round(now)})
        fy['found_meadows'] = sorted(kept, key=lambda f: -int(f.get('n') or 0))[:FOUND_MAX]
    return True


def record(st, job, msg, now, data=None):
    """Cool down this patch, even if the walk home failed after a real cut; one cut bare — till its grass is back
    (regrow_at, by the forecast in the data folder)."""
    key = job['key']
    if record_probe(st, job, msg, now):
        return False
    if not key.startswith('yard-hay-mow-'):
        return False
    match = re.search(r'\bmowed (\d+) tall grass\b', msg or '')
    if not match:
        return False
    count = int(match[1])
    completed = st.setdefault('farmyard', {}).setdefault('completed', {})
    completed[key] = now
    depleted = count == 0 or 'no more tall grass' in msg
    back = regrow_at(data, now) if depleted and data else None      # the grass cut bare is back then, not sooner
    if key.startswith('yard-hay-mow-zone-'):
        # 17.10 (e167, e189): the yard's meadow cut bare, Аве went to its tiles one after another a minute apart, each
        # «mowed 0 tall grass» — a tile rests half an hour, the meadow has a dozen of them. A few bare tiles in a row:
        # the whole meadow rests till it grows back (zone_rested), two hours at least.
        fy = st['farmyard']
        run = ([t for t in fy.get('zone_bare') or [] if now - t < 3600] + [round(now)]) if count < ZONE_FEW else []
        fy['zone_bare'] = run
        if len(run) >= ZONE_BARE_RUN:
            st.setdefault('aside', {})['yard-hay-mow-zone'] = max(now + ZONE_REST, back or 0)
            fy['zone_bare'] = []
    delay = 1800 if depleted else 900
    if key.startswith('yard-hay-mow-f'):            # a found one: bare — hours to grow; bare three times — forgotten
        fy = st.setdefault('farmyard', {})
        for f in found(st):
            if found_key(f) == key:
                f['bare'] = int(f.get('bare') or 0) + 1 if count == 0 else 0
        fy['found_meadows'] = [f for f in found(st) if int(f.get('bare') or 0) < 3]
        delay = FOUND_BARE_REST if count == 0 else delay
    if back:
        delay = max(delay, back - now)
    st.setdefault('aside', {})[key] = max(st.get('aside', {}).get(key, 0), now + delay)
    return True


def failed(st, job, msg, now, data=None):
    if job['key'] == 'yard-hay-probe':
        record_probe(st, job, msg, now, ok=False)
        if re.search(r'\bneed (?:a )?scythe\b', msg or ''):
            st.setdefault('aside', {})['yard-hay-tool'] = now + 7200
        return
    if not job['key'].startswith('yard-hay-mow-'):
        return
    record(st, job, msg, now, data)
    # A missing tool is shared by every patch; changing destinations cannot fix it.
    if re.search(r'\bneed (?:a )?scythe\b', msg or ''):
        st.setdefault('aside', {})['yard-hay-tool'] = now + 7200     # (12.10 every 5 min to the meadow and back)
