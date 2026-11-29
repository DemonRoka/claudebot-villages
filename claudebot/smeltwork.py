"""A saved copper casting batch keeps its original fire and mold across restarts.

Native SmeltSkill owns physical inspection and gathers only missing ingredients.
The planner must not demand a second whole batch while the first sits in a fire.
"""
import json
import re


def valid(active):
    return (isinstance(active, dict) and active.get('key') == 'anvil'
            and all(isinstance(active.get(k), list) and len(active[k]) == 3
                    and all(type(v) is int for v in active[k]) for k in ('fire', 'mold')))


def finish(rt, ctx, msg=''):
    import routine as r
    active = rt.flag('smelt-active')
    if not valid(active):
        return
    molds = dict(rt.flag('molds') or {})
    if molds.get(active['key']) == active['mold']:
        molds.pop(active['key'])
        rt.set_flag('molds', molds)
    rt.set_flag('smelt-active', None)
    r.village.diary_add(ctx.data, ctx.id, 'отлил из меди: ' + active['ru'])


def failed(rt, ctx, msg):
    active = rt.flag('smelt-active')
    if valid(active) and ('is not an empty mold' in msg or 'molds still cooling' in msg):
        rt.set_flag('smelt-active', dict(active, phase='casts'))


def cast_missing(rt, ctx, msg):
    active = rt.flag('smelt-active')
    if valid(active) and msg == 'no cast in the molds named':
        rt.set_flag('smelt-active', dict(active, phase='smelt'))


def argv(active, casts=False):
    molds = 'molds=' + json.dumps([active['mold']], separators=(',', ':'))
    if casts:
        return ['casts', molds, 'wait=120']
    return ['smelt', 'metal=copper', molds,
            'firepit=%d,%d,%d' % tuple(active['fire']), 'take=true']


def claim(ctx, rt, key, ru, fire, mold):
    import routine as r
    active = dict(key=key, ru=ru, fire=list(fire), mold=list(mold), phase='smelt',
                  had=ctx.count(r'^anvil-copper$'))
    if not valid(active) or rt.flag('smelt-active'):
        return None
    return r.Deed('smelt-claim-' + key, 'подготовить партию меди: ' + ru,
                  fn=lambda c: c.rt.set_flag('smelt-active', active), night=True)


def resume(ctx, rt):
    import routine as r
    active = rt.flag('smelt-active')
    if not valid(active):
        return
    key = active['key']
    if ctx.count(r'^anvil-copper$') > active.get('had', 0):
        yield r.Deed('smelt-record-' + key, 'записать готовую отливку: ' + active['ru'],
                     fn=lambda c: finish(c.rt, c), night=True)
        return
    casts = active.get('phase') == 'casts'
    yield r.Deed(('smelt-casts-' if casts else 'smelt-') + key,
                 ('забрать отливку: ' if casts else 'продолжить плавку: ') + active['ru'],
                 argv(active, casts), ok=r'\btook [1-9]\d* casts\b',
                 done=finish, fail=cast_missing if casts else failed, quiet=True)


def recover_hook(rt, job, good):
    """A completion callback must survive loss of the in-memory closure."""
    active = rt.flag('smelt-active')
    if not valid(active):
        return None
    casts = job.get('key') == 'smelt-casts-' + active['key']
    if job.get('key') != ('smelt-casts-' if casts else 'smelt-') + active['key']:
        return None
    if job.get('argv') != argv(active, casts):
        return None
    return finish if good else cast_missing if casts else failed
