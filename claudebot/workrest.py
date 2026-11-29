"""Needs and a real homeward journey for an explicitly housed excavation worker."""
import math
import re

import routine


def enabled(cfg):
    home = cfg.get('work_lodging') or {}
    def point(p):
        return isinstance(p, list) and len(p) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in p)
    return (cfg.get('mode') in ('excavation', 'market') and point(home.get('bed'))
            and bool(home.get('path')) and all(point(p) for p in home['path'])
            and (not home.get('fire') or point(home['fire'])))


def needs(ctx):
    """(slot, rest, joy, mind). A need off (for everyone since 12.11 — mind.NEEDS_OFF — or by the admin) is full and
    its hours are no hours of its own, with a character or without."""
    import mind
    m = routine.mind_of(ctx)
    h = ctx.hour()
    slot = m.slot(h) if m is not None and h is not None else (
        'sleep' if h is not None and (h >= 22 or h < 6) else 'joy' if h is not None and h >= 19 else 'work')
    st = m.st if m is not None else None
    if (slot == 'sleep' and mind.need_off(st, 'rest')) or (slot == 'joy' and mind.need_off(st, 'joy')):
        slot = 'work' if m is None else 'any'
    values = (m.st.get('needs') or {}) if m is not None else {}
    rest = 1.0 if mind.need_off(st, 'rest') else float(values.get('rest', .8))
    joy = 1.0 if mind.need_off(st, 'joy') else float(values.get('joy', .6))
    return slot, rest, joy, m


def reason(ctx, cfg):
    if not enabled(cfg):
        return None
    slot, rest, joy, _ = needs(ctx)
    if slot == 'sleep':
        return 'night'
    if rest < .25:
        return 'tired'
    if slot == 'joy' or joy < .15:
        return 'leisure'
    return None


def home_deed(rt, ctx, cfg, state):
    """Called after unloading/refilling. A pending rest survives a long walk past dawn."""
    if not state.get('break') or not enabled(cfg):
        return None
    home = cfg['work_lodging']
    slot, rest, joy, m = needs(ctx)
    sleep = slot == 'sleep' or rest < .65 and state['break'] in ('night', 'tired')
    leisure = slot == 'joy' or joy < .65 and state['break'] == 'leisure'
    if not sleep and not leisure:
        state.pop('break', None)
        return None
    if sleep:
        if math.dist(ctx.pos(), home['bed']) > 4:
            return rt.action('excavation-bed-arrive', 'вернуться к своей постели', {'do':'goto', 'path':home['path']})
        command = {'do':'sleep', 'bed':home['bed']}
        if slot == 'sleep':
            command['until'] = m.schedule()['sleep'][1] if m is not None else 6
        else:
            command['hours'] = min(6, max(1, (.85-rest)/.143))
        return rt.action('excavation-sleep', 'поспать после смены', command)
    fire = home.get('fire')
    if fire and math.dist(ctx.pos(), fire) > 5:
        return rt.action('excavation-leisure-arrive', 'вернуться к домашнему очагу', {'do':'goto', 'pos':home.get('fire_stand', home['path'][0])})
    command = {'do':'rest', 'hours':1}
    if fire:
        command['firepit'] = fire
    return rt.action('excavation-leisure', 'передохнуть после смены', command)
