"""Bounded, persistent retry memory for existing pit kilns; no new excavation."""
import re
import time

import jsonio


def key(pit):
    return ','.join(str(v) for v in pit) if pit else ''


def blocked(rt, pit):
    row = (rt.flag('kiln-retries') or {}).get(key(pit), {})
    return row.get('after', 0) > time.time()


def clear(rt, pit):
    rows = dict(rt.flag('kiln-retries') or {})
    if rows.pop(key(pit), None) is not None:
        rt.set_flag('kiln-retries', rows)


def defer(rt, pit):
    if not pit:
        return
    now = time.time()
    rows = {k: dict(v) for k, v in (rt.flag('kiln-retries') or {}).items()
            if now - v.get('at', 0) < 21600}
    n = min(6, rows.get(key(pit), {}).get('n', 0) + 1)
    rows[key(pit)] = {'at': now, 'after': now + min(1800, 300 * n), 'n': n}
    rt.set_flag('kiln-retries', dict(sorted(rows.items(), key=lambda x: x[1]['at'])[-16:]))


# Rain or snow on an open pit: the mod neither builds nor lights a kiln there now (Clay.cs WetSky), or it went out at once
# (13.10–14.10 Добрыня's kiln in the yard, «it rains on it», time after time as the snow came).
WET = re.compile(r'rain or snow falls on|it rains on it')
WET_WAIT = 600          # s: the open pits wait so long for a clear sky, then one try tells (5 game hours)


RAIN_FILE = ('claudebots', 'kiln-rain.json')    # {village id: {"at": t, "pit": [x, y, z], "by": bot}}
RAIN_TRY = 1800         # s: while it still rains, one try at a pit again after so long (a roof may have gone up meanwhile)
RAIN_KEEP = 6 * 3600    # s: a mark older than this is forgotten whatever the weather


def _rain_path(data):
    import os
    return os.path.join(data, *RAIN_FILE)


def _rain_rows(data):
    return jsonio.read(_rain_path(data), {}, kind=dict)


def mark_rain(data, vid, msg, bot=None, now=None):
    """The mod refused a kiln for the rain on an open pit: the whole village's open pits wait for the sky to clear
    (26.11 «Проба» e6: Савва's «kiln» refused three times in 12 minutes, then Аксинья's three times at the same pit —
    each resident's own wait of 1, 2, 4 minutes, the neighbour none at all)."""
    if not data or vid is None or not WET.search(msg or ''):
        return False
    now = time.time() if now is None else now
    m = re.search(r'(?:no kiln at|the kiln at|the pit at) (-?\d+) (-?\d+) (-?\d+)', msg or '')
    rows = {k: v for k, v in _rain_rows(data).items() if now - float((v or {}).get('at') or 0) < RAIN_KEEP}
    rows[str(vid)] = {'at': round(now, 1), 'pit': [int(v) for v in m.groups()] if m else None, 'by': bot}
    p = _rain_path(data)
    try:
        jsonio.write(p, rows)
    except OSError:
        return False
    return True


def rain_hold(ctx, now=None):
    """Words why the village's open pit waits now — it rains on it (the residents feel it: naves.rain_now) and the mod
    refused a kiln for it less than RAIN_TRY ago — or None: dry now (the deed goes again by itself), or a try is due."""
    now = time.time() if now is None else now
    vid = getattr(ctx, 'vid', None)
    data = getattr(ctx, 'data', None)
    if vid is None or not data:
        return None
    row = _rain_rows(data).get(str(vid)) or {}
    at = float(row.get('at') or 0)
    if not at or now - at >= RAIN_TRY:
        return None
    try:
        import naves
        if naves.rain_now(ctx) <= naves.RAIN:
            return None                     # the sky cleared: the kiln goes now
    except Exception:      # noqa: BLE001 — no senses read: the mark's own time decides
        pass
    pit = row.get('pit')
    return 'печь ждёт ясной погоды: дождь льёт на открытую яму%s (мод отказал %d мин назад); кончится дождь — обжиг сам' % (
        ' у %d %d' % (pit[0], pit[2]) if pit else '', (now - at) // 60)


def rain_row(data, vid):
    """The village's mark of the rain on its open pit ({at, pit, by}) or {}."""
    return _rain_rows(data).get(str(vid)) or {} if data and vid is not None else {}


def rain_over(data, bot):
    """The resident no longer feels the rain (its state.json senses) — the sky cleared, a kiln that waited goes. False when
    unknown (no state read)."""
    import os
    try:
        rows = jsonio.read(os.path.join(data, 'claudebots', 'bots.json'), {}, kind=dict).get('bots') or []
        e = next((r for r in rows if str(r.get('id')) == str(bot)), None)
        if not e:
            return False
        st = jsonio.read(os.path.join(data, *str(e['state']).split('/')), {}, kind=dict)
        if time.time() - float(st.get('ts') or 0) > 120:
            return False                    # (the server down: no news of the sky)
        import naves
        return float((st.get('senses') or {}).get('rain') or 0) <= naves.RAIN
    except Exception:      # noqa: BLE001
        return False


def weather(rt, msg):
    """True for the mod's answer of rain or snow on an open pit: the open pits wait WET_WAIT for a clear sky (a roofed
    place for firing goes on: routine.kiln_work); a kiln built there and left unlit is one of the begun ones. Not a
    fault of the pit, the way or the batch. The village's mark too (mark_rain): its neighbours wait with it."""
    if not WET.search(msg or ''):
        return False
    rt.set_flag('kiln-weather', time.time() + WET_WAIT)
    try:
        import village
        data = getattr(rt, 'data', None)
        if data:
            mark_rain(data, village.place_of(village.load(data), rt.id), msg, rt.id)
    except Exception:      # noqa: BLE001 — no mark: the resident's own wait as before
        pass
    m = re.search(r'the kiln at (-?\d+) (-?\d+) (-?\d+)', msg)
    if m:
        pit = [int(v) for v in m.groups()]
        begun = rt.flag('kiln-pits') or []
        if pit not in begun:
            rt.set_flag('kiln-pits', begun + [pit])
    return True


def wet(rt):
    """Rain or snow fell on an open pit a little while ago: the open pits wait."""
    return (rt.flag('kiln-weather') or 0) > time.time()


def failed(rt, ctx, msg, pit, stage):
    msg = msg or ''
    # A restart or stopped order is not evidence against a path or a kiln.
    if re.search(r'interrupted|cancelled|not idle:|not loaded|loading it now', msg):
        return
    if weather(rt, msg):
        return
    if stage == 'take' and 'is not lit' in msg:
        # Gone out (rain) or never lit: off the burning ones, onto the begun ones — kiln-finish lights it again (13.10
        # Добрыня's kiln answered «is not lit» from 12.10 23:11 on, seven takes, and kiln-look skipped it as burning).
        rt.set_flag('kilns', [p for p in rt.flag('kilns') or [] if p.get('pit') != pit])
        begun = rt.flag('kiln-pits') or []
        if pit not in begun:
            rt.set_flag('kiln-pits', begun + [pit])
        clear(rt, pit)
        return
    if stage == 'take' and 'still burns' in msg:
        try:
            import kilnsite
            kilnsite.note_burning(getattr(ctx, 'data', None) or '', msg)      # the end the mod named, for every way to the pit
        except Exception:      # noqa: BLE001
            pass
        for row in rt.flag('kilns') or []:
            if row.get('pit') == pit:
                row['t'] = time.time() - 1200
                minutes = re.search(r'\(about ([0-9]+(?:\.[0-9]+)?) min\)', msg)
                row['ready'] = time.time() + max(60, float(minutes[1]) * 60 * 1.3 + 30) if minutes else time.time() + 300
        return
    gone = ((stage == 'take' and re.search(r'nothing lies at|no pit kiln within', msg))
            or (stage == 'finish' and re.search(r'no pit kiln|nothing to fire', msg))
            or (stage == 'yard' and re.search(r'side is open|side would burn|water in it|something is right above it', msg)))
    if gone:
        name = {'take': 'kilns', 'finish': 'kiln-pits', 'yard': 'kiln-yard'}[stage]
        rows = rt.flag(name) or []
        rt.set_flag(name, [p for p in rows if (p.get('pit') if stage == 'take' else p) != pit])
        clear(rt, pit)
    else:
        # Navigation, nearby fire risk, missing supplies, and unknown failures
        # cannot prove that the loaded ceramic pieces or the hole disappeared.
        defer(rt, pit)


def recover_hook(job, good):
    stage = {'kiln-take': 'take', 'kiln-finish': 'finish', 'kiln-yard': 'yard'}.get(job.get('key'))
    if good or not stage or (job.get('argv') or [])[:1] != ['kiln']:
        return None
    at = next((a[3:] for a in job['argv'] if a.startswith('at=')), '')
    if not re.fullmatch(r'-?\d+,-?\d+,-?\d+', at):
        return None
    pit = [int(v) for v in at.split(',')]
    return lambda rt, ctx, msg: failed(rt, ctx, msg, pit, stage)
