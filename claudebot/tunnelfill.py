"""Настил по ходу проходки: пустота под будущим полом — не остановка, а работа распорядка (12.10: «Клод должен
брать с сундуков булыжник или землю, или крафтить булыжник сам, и потом закладывать по ходу копания»; «раскопки и стройку
считать математически, без траты токенов ботами»).

Всё считает код по осмотру участка (scan), нейросеть не нужна. Участок, под полом которого пустота (пещера под ступенями),
проходится по столбцам, по ходу проходки: бот стоит на готовом полу предыдущего столбца, выкапывает следующий столбец
целиком — пустота открывается перед ним, а не под ним — и сразу закладывает её; потом шагает на новый пол.
Чем закладывать: булыжник (cobblestone-*) или почва (soil-*) из сумки. Не хватает — крафтит булыжник на месте (8 камней +
1 глина → 2; камни — из своей же проходки), а за остальным (булыжник из сундуков базы, глина, камни из складов проходки)
распорядок сходит на базу вместе с обычной разгрузкой: s['fill_need'], supply() в excavation.service.
"""
import math
import re

import routine

OPEN = ('air', 'me')
SNOW = 'snowlayer-'      # snow fallen into a cut open to the sky: nothing to dig, no floor (15.10)
NATURAL = ('rock-', 'crackedrock-', 'soil-', 'gravel-', 'sand-', 'ore-')
FILL = r'^(cobblestone-[a-z]+|soil-[a-z]+-[a-z]+)$'     # a full block that stays put (not gravel or sand: they fall)
STONE = r'^stone-[a-z]+$'
CLAY = r'^clay-(red|blue|fire)$'
PER_CRAFT = 2                   # cobblestone: 8 stones + 1 clay → 2 (recipes/grid/cobblestone.json)
SPARE = 2                       # a couple more than the holes: a block may be dropped out of reach


def holes(segment, code):
    """The cells under the segment's future floor that are open (air): [(x, y, z)]."""
    floors = {}
    for x, y, z in segment['dig']:
        floors[x, z] = min(floors.get((x, z), y - 1), y - 1)
    return [(x, y, z) for (x, z), y in sorted(floors.items())
            if code(x, y, z) in OPEN or code(x, y, z) is None or str(code(x, y, z)).startswith(SNOW)]


def columns(segment):
    """The segment's dig cells by station, in the order of the way: [(station centre, [cells])]; a cell goes to the first
    station that claims it (along the axis: the same x for e/w, the same z for n/s)."""
    out, taken = [], set()
    for st in segment['stations']:
        cx, _, cz = st['center']
        along_x = st.get('axis', 'e') in ('e', 'w')
        cells = [c for c in segment['dig'] if tuple(c) not in taken and (c[0] == cx if along_x else c[2] == cz)]
        taken.update(tuple(c) for c in cells)
        out.append((st['center'], cells))
    return out


def _stand(center):
    return [center[0] + 0.5, center[1], center[2] + 0.5]


def step(rt, ctx, cfg, p, s, segment, code):
    """The next deed toward a floor under the segment (stand on the floor before the void, dig the step open, make
    cobblestone, lay the void), or None: the caller tells the agent (no fill can be done) — or the routine went for
    material (s['service'] set)."""
    hs = holes(segment, code)
    if not hs:
        return None
    idx = s['index']
    cols = columns(segment)
    before = p['segments'][idx - 1]['stations'][-1]['center'] if idx > 0 else p['start']
    hole_at = {(h[0], h[2]): h for h in hs}
    for j, (center, cells) in enumerate(cols):
        rest = [c for c in cells if code(*c) not in OPEN and not str(code(*c)).startswith(SNOW)]
        hj = sorted({hole_at[(c[0], c[2])] for c in cells if (c[0], c[2]) in hole_at})
        if not rest and not hj:
            continue
        odd = [c for c in rest if not str(code(*c)).startswith(NATURAL)]
        if odd:
            rt.notice('work-fill-odd-%d' % idx, 'Настил: в проходке стоит %s в %s — не природный блок, не трогаю.'
                      % (code(*odd[0]), odd[0]))
            return None
        if hj and ctx.count(FILL) < len(hj):
            # Make it here: stones (its own digging gives them) and clay in the bag.
            short = len(hj) - ctx.count(FILL)
            crafts = math.ceil(short / PER_CRAFT)
            _, stones = ctx.best(STONE)
            if ctx.count(CLAY) >= crafts and stones >= 8 * crafts:
                return rt.action('excavation-fill-craft-%d' % idx, 'сделать булыжник на настил (%d)' % short,
                                 {'do': 'craft', 'what': 'cobblestone-', 'n': short})
            s['fill_need'] = len(hs) + SPARE
            s['service'] = True
            rt.note('настил: под проходкой пустота в %d клетках — иду на базу за булыжником, глиной или землёй' % len(hs))
            return None
        if hj:
            # Over a void only from the ready floor just before it (a step with solid ground under it the dig itself
            # may do from wherever it stands). The goto's own «arrived» is 1.2 m: ask for closer, accept a little slack
            # (12.10 Клод stood a step up, 1.2 m off, and went to the same spot again and again).
            stand = _stand(cols[j - 1][0] if j else before)
            here = ctx.pos()
            if math.dist([here[0], here[2]], [stand[0], stand[2]]) > 0.9 or abs(here[1] - stand[1]) > 1.1:
                return rt.action('excavation-fill-stand-%d-%d' % (idx, j), 'встать на готовый пол перед ступенью',
                                 {'do': 'goto', 'path': [stand], 'near': 0.4})
        if rest:
            # Over a void the stones fall into it: not gathered (the gathering would walk down after them).
            return rt.action('excavation-fill-dig-%d-%d' % (idx, j),
                             'выкопать ступень над пустотой' if hj else 'выкопать ступень',
                             {'do': 'dig', 'cells': rest, 'only': '|'.join(NATURAL), 'pickup': not hj})
        material, n = ctx.best(FILL)
        return rt.action('excavation-fill-lay-%d-%d' % (idx, j), 'заложить пустоту под полом (%d)' % min(n, len(hj)),
                         {'do': 'build', 'what': material, 'cells': [list(c) for c in hj[:n]], 'replace': False})
    return None


def supply(rt, ctx, cfg, s):
    """At the base (excavation.service): enough fill for the void ahead — cobblestone or soil from the base's stores (the
    census), else clay and stones and a craft. A deed, or None when there is enough (or nothing to get: told)."""
    need = int(s.get('fill_need') or 0)
    if not need:
        return None
    have = ctx.count(FILL)
    short = need - have
    if short <= 0:
        s.pop('fill_need', None)
        return None
    import stocks
    aside = rt.st['aside']
    for what in ('cobblestone-', 'soil-'):
        key = 'excavation-fill-take-' + what.rstrip('-')
        if aside.get(key, 0) > _now():
            continue
        pos, n = stocks.store_with(what, short, near=ctx.pos(), data=ctx.data, area='base')
        if pos and n:
            return rt.action(key, 'взять на настил: %s ×%d' % (what.rstrip('-'), min(n, short)),
                             {'do': 'take', 'what': what, 'n': min(n, short), 'pos': list(pos)})
    crafts = math.ceil(short / PER_CRAFT)
    clay = ctx.count(CLAY)
    if clay < crafts and aside.get('excavation-fill-clay', 0) <= _now():
        pos, n = stocks.store_with('clay-', crafts - clay, near=ctx.pos(), data=ctx.data, area='base')
        if pos and n:
            return rt.action('excavation-fill-clay', 'взять глину на булыжник ×%d' % (crafts - clay),
                             {'do': 'take', 'what': 'clay-', 'n': crafts - clay, 'pos': list(pos)})
    _, stones = ctx.best(STONE)
    if stones < 8 * crafts and aside.get('excavation-fill-stones', 0) <= _now():
        for code, places in (cfg.get('work_depots') or {}).items():
            if not re.match(STONE, code):
                continue
            pos, n = stocks.store_with(code, 8 * crafts - stones, near=ctx.pos(), data=ctx.data, area='base')
            if pos and n:
                return rt.action('excavation-fill-stones', 'взять камни на булыжник ×%d' % (8 * crafts - stones),
                                 {'do': 'take', 'what': '=' + code, 'n': 8 * crafts - stones, 'pos': list(pos)})
    if ctx.count(CLAY) >= 1 and ctx.best(STONE)[1] >= 8:
        return rt.action('excavation-fill-craft-base', 'сделать булыжник на настил (%d)' % short,
                         {'do': 'craft', 'what': 'cobblestone-', 'n': short})
    if have > 0:
        s['fill_need'] = have       # go with what there is: the rest is laid when more is made from the digging
        return None
    rt.notice('work-fill-supply', 'Настил: под проходкой пустота, а заложить нечем — нет ни булыжника, ни земли, ни глины '
                                  'с камнями на базе. Нужен булыжник или земля в сундуках базы.')
    s.pop('fill_need', None)
    return None


def _now():
    import time
    return time.time()
