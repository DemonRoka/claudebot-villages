"""Block catalog for the village architect: for any block code - how it is placed, what holds it, how a village gets it.

Data: claudebot/architecture/catalog.json (a slim copy of operations/architect-v2/catalog/blocks.json, made by
`python operations/architect-v2/catalog/build_catalog.py --runtime`). Pure functions, no network, the file is
loaded once on first use. Imports only jsonio, os, re.

Placement classes (cls):
  solid        full blocks: walls, columns/logs, roofing blocks, glass blocks, hay, soil, rock, cobble, bricks.
  trim         stairs, slabs, slanted roofing, trapdoors, beams: any orientation, held by any solid neighbour.
  floor        stands on a firm block below: furniture, storage (chest, trunk, crate, barrel, basket), stations
               (forge, anvil, quern, firepit, oven), lantern -up, torch -up, ground signs, signpost, candles.
  wall         hangs on a wall at its back: shelf, toolrack, moldrack, painting, plaque, tapestry, torch holder,
               wall sign, ladder, antler mount, scroll rack, and side lanterns/torches (see exception below).
  hang         under a ceiling: lantern -down, chandelier, paper lantern.
  fence        fences, palisades, dry-stone fences, wattle, gates: a row on the ground.
  path         stone path, packed dirt, dry packed dirt, wooden path: lies in the top of the ground.
  pane         glass panes: thin, ns/ew.
  unsupported  what the builder cannot place cell by cell: decor layers (carpets, rugs, linen, wallpaper, wool),
               "unplaceable" blocks (flower pots, clay pots, molds - ground storage), multi-cell blocks except
               the trunk (bed, boiler, mannequin, trough, coffin), doors (own order), liquid/piles/loose things,
               mechanical-power parts, creative-only meta blocks, chiseled blocks.
Doubtful ones are put in "unsupported" (conservative): rope/chain supports, banners, bamboo, straw bedding,
figureheads, bombs, leather, loose boulders, peat bricks.

Side suffix (north/east/south/west) of a block is its BACK side - the wall it leans on. Exception: side lanterns
and torches (lantern-small-north, torch-basic-lit-east): the suffix is where it faces, the support is opposite;
their -up is a floor block, -down hangs (lantern). Signs: sign-wall-<s> is a wall block, sign-ground-<s> a floor
block. Directions: north = -z, south = +z, east = +x, west = -x.

support(code): the cell offset (dx, dy, dz) that must be solid for the block to stay, else None:
  wall -> the cell at its back; hang -> (0, 1, 0); floor and "falls" blocks (sand, gravel...) -> (0, -1, 0);
  trim / fence / path / pane / unsupported -> None.
"""
import os
import re

import jsonio

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'architecture', 'catalog.json')
_DIRS = {'north': (0, 0, -1), 'south': (0, 0, 1), 'east': (1, 0, 0), 'west': (-1, 0, 0)}
_AGES = ['каменный век', 'медный век', 'бронзовый век', 'железный век']

_fams = None
_cache = {}


def _load():
    global _fams
    if _fams is None:
        fams = jsonio.read(_PATH, {}, kind=dict).get('families', [])
        for f in fams:
            f['_re'] = re.compile(f['rx'])
        _fams = fams
    return _fams


def _norm(code):
    code = str(code or '').strip()
    if code.startswith('game:'):
        code = code[5:]
    return code


def family(code):
    """The family dict (catalog.json entry) for a concrete block code, or None."""
    code = _norm(code)
    if code in _cache:
        return _cache[code]
    res = None
    for f in _load():
        if f['_re'].match(code):
            res = f
            break
    _cache[code] = res
    return res


def _last(code):
    return _norm(code).rsplit('-', 1)[-1]


# Blocks of a family that only the creative inventory has (no recipe, no world action makes them) and the block of the
# same look that a player does make. 26.11.2026, «Тест-100» e4: the catalog's family `packeddirt` held both
# `packeddirt` (crafted: 6 soil in a 3×2 grid) and `packeddirt-trampledearth` (creative only); the case file named the
# second as «можно сделать», the architect drew 15 cells of it for a coal pit's path, and the builder's
# «craft packeddirt-trampledearth» failed on every resident with «I know no recipe». The village makes the first.
CREATIVE_ALIAS = {'packeddirt-trampledearth': 'packeddirt'}


def craftable(code):
    """The code the village can make in place of a creative-only one (`game:` kept as it came), else the code itself."""
    c = str(code or '')
    bare = _norm(c)
    alt = CREATIVE_ALIAS.get(bare)
    if alt is None:
        return c
    return c[:len(c) - len(bare)] + alt


# Families a cell by cell build cannot set whole (their other part is a block of its own: the fruit press's top).
_NOT_BY_CELL = {'fruitpress', 'fruitpresstop'}


def cls(code):
    """Placement class of a concrete code (see module docstring); "unsupported" for unknown codes."""
    f = family(code)
    if f is None or f.get('code') in _NOT_BY_CELL:
        return 'unsupported'
    mix = f.get('mix')
    if mix == 'light':
        last = _last(code)
        if last == 'up':
            return 'floor'
        if last == 'down':
            return 'hang'
        return 'wall' if last in _DIRS else 'floor'
    if mix == 'sign':
        return 'wall' if '-wall-' in _norm(code) else 'floor'
    return f['cls']


def support(code):
    """Offset (dx, dy, dz) of the cell that must be solid, or None (see module docstring)."""
    f = family(code)
    if f is None:
        return None
    c = cls(code)
    if c == 'wall':
        d = _DIRS.get(_last(code))
        if d is None:
            return None
        if f.get('sfx') == 'front':
            return (-d[0], 0, -d[2])
        return d
    if c == 'hang':
        return (0, 1, 0)
    if c == 'floor':
        return (0, -1, 0)
    if c == 'solid' and f.get('falls'):
        return (0, -1, 0)
    return None


def _norm_tool(t):
    t = str(t).strip().lower()
    t = re.sub(r'^tool-', '', t)
    return re.sub(r'-\*$', '', t)


def _age_idx(a):
    if a is None:
        return None
    if isinstance(a, int):
        return a
    return _AGES.index(a) if a in _AGES else None


def status(code, tools=(), stations=(), stage=None, have=lambda rx: 0):
    """("have" | "make" | "cant", how_ru) for a village. tools: e.g. ("saw", "axe"); stations: e.g. ("forge",
    "anvil", "kiln", "pitkiln"); stage: age label ("медный век") or index 0..3 the village has reached, None = any;
    have(rx) -> how many items matching the regex of the family's codes the village holds."""
    f = family(code)
    if f is None:
        return ('cant', 'блока нет в каталоге')
    if _norm(code) in CREATIVE_ALIAS:
        return ('cant', 'такого блока не сделать (только в творческом наборе); берите %s' % CREATIVE_ALIAS[_norm(code)])
    if f['cls'] == 'unsupported':
        return ('cant', 'постройкой не ставится')
    try:
        if have(f['rx']) > 0:
            return ('have', 'есть на складе')
    except Exception:
        pass
    ob = f.get('obtain') or {}
    if ob.get('found_only'):
        return ('cant', 'только найти (руины, торговцы)')
    miss = []
    have_tools = set(_norm_tool(t) for t in tools)
    for t in ob.get('tools', []):
        if _norm_tool(t) not in have_tools:
            miss.append(_norm_tool(t))
    have_st = set(str(s).strip().lower() for s in stations)
    for st in ob.get('stations', []):
        if not any(a in have_st for a in st.split('|')):
            miss.append(st.replace('|', ' или '))
    if miss:
        return ('cant', 'нет: ' + ', '.join(miss))
    need = _age_idx(ob.get('age'))
    have_age = _age_idx(stage)
    if need is not None and have_age is not None and need > have_age:
        return ('cant', 'нужен %s' % ob.get('age'))
    # What it is made of must be makeable too (24.11.2026, the 100-resident test: «Ящик — можно сделать: крафт:
    # paper-parchment, crate (каменный век)» — a crate's label recipe, a chair or a bucket «из досок» with no saw: every
    # stone-age store came with 8–10 crates the village could not make).
    why = _ingredients_missing(f, ob.get('ing') or [], have_tools, have_st)
    if why:
        return ('cant', why)
    return ('make', ob.get('cheapest') or 'сделать')


# Ingredients that need a tool or a station of their own: (pattern, what is needed, the words)
_ING_NEEDS = [
    (re.compile(r'^(plank|planks|board)-'), ('saw',), 'доски — нужна пила'),
    (re.compile(r'^(chest|barrel|table|crate)(-|$)'), ('saw',), 'делают из досок — нужна пила'),
    (re.compile(r'^(metalplate|metalnailsandstrips|ingot|metalchain|metalbit|metalsheet)'), ('anvil',),
     'металл — куют (горн, наковальня)'),
    (re.compile(r'^(glass|glassslab|glasspane)'), ('glassmaking',), 'стекло пока не делают'),
    (re.compile(r'^(cloth|linen)'), ('loom',), 'ткань — нужен ткацкий станок'),
    (re.compile(r'^candle'), ('candle',), 'свечи — нужен воск'),
]


def _ingredients_missing(f, ings, have_tools, have_st):
    """Why the recipe's ingredients are out of reach (a saw for planks, an anvil for metal…), or None."""
    own = str(f.get('code') or '')
    out = []
    for ing in ings:
        base = re.sub(r'\s*x\d+$', '', str(ing)).strip().lower()
        if base.split('-')[0] == own.split('-')[0] and own:
            # (a recipe from the thing itself — a crate labelled with parchment: no way to make the first one)
            if own in ('crate',) and 'saw' not in have_tools and 'sawpit' not in have_st:
                out.append('ящик делают из досок — нужна пила')
            continue
        for rx, need, words in _ING_NEEDS:
            if rx.match(base):
                if need[0] in ('saw',) and ('saw' in have_tools or 'sawpit' in have_st):
                    break           # (planks from a saw or a saw pit, as archmake makes them)
                if need[0] in ('anvil',) and ('anvil' in have_st or any('anvil' in s for s in have_st)):
                    break
                if words not in out:
                    out.append(words)
                break
    return '; '.join(out) if out else None


# ---------------------------------------------------------------------------------------------- case-file lines
_CLS_RU = [
    ('floor', 'Стоят на твёрдом блоке снизу'),
    ('wall', 'Висят на стене (суффикс стороны = стена за ними)'),
    ('hang', 'Висят под потолком'),
    ('trim', 'Ступени, плиты, скаты, люки (держит любой твёрдый сосед)'),
    ('pane', 'Стёкла-панели'),
    ('fence', 'Ограды и ворота (ряд на земле)'),
    ('path', 'Дорожки (в верхнюю грань земли)'),
]
_QUOTA = {'floor': 16, 'wall': 11, 'hang': 2, 'trim': 12, 'pane': 1, 'fence': 7, 'path': 4}
_STAND = {
    'floor': 'на твёрдом блоке снизу',
    'wall': 'на стене, суффикс = стена сзади',
    'hang': 'под потолком',
    'trim': 'любой твёрдый сосед',
    'pane': 'суффикс ns/ew, тонкая',
    'fence': 'рядом с землёй, ряд',
    'path': 'в верхней грани земли',
}


def _pattern_short(f):
    groups = f.get('groups') or {}
    seen = {}

    def sub(m):
        name = m.group(1)
        k = name
        while k in seen:
            k += '2'
        seen[k] = 1
        vals = groups.get(k) or []
        if vals and set(vals) <= {'north', 'south', 'east', 'west', 'up', 'down'}:
            return '<сторона>' if len(vals) > 2 else '|'.join(vals)
        if vals and len(vals) <= 3:
            return '|'.join(vals)
        if vals:
            return '<%s×%d>' % (name, len(vals))
        return '<%s>' % name
    short = re.sub(r'\{(\w+)\}', sub, f['pattern'])
    return CREATIVE_ALIAS.get(short, short)


def _stand(f):
    mix = f.get('mix')
    if mix == 'light':
        return 'боковые: суффикс = куда смотрит, опора напротив; up — снизу, down — под потолком'
    if mix == 'sign':
        return 'sign-wall — на стене (суффикс = стена), sign-ground — снизу'
    return _STAND.get(f['cls'], '')


def _example(f, prefer):
    """The family's example to judge it by: one made of what the village has (its woods, rocks, clays — `prefer`), so
    a plank family is not judged by acacia the village never saw; else the family's first example."""
    ex = f.get('examples') or []
    for v in prefer or ():
        for c in ex:
            if ('-%s-' % v) in ('-%s-' % c):
                return c
        # (an example of another wood: the village's put in its place, when the family has that value)
        for vals in (f.get('groups') or {}).values():
            if vals and v in vals and ex:
                for other in vals:
                    if ('-%s-' % other) in ('-%s-' % ex[0]):
                        return ('-%s-' % ex[0]).replace('-%s-' % other, '-%s-' % v, 1)[1:-1]
    return ex[0] if ex else f['code']


def decor_lines(status_fn, limit=60, prefer=()):
    """Short Russian lines for the architect's case file: the most used families of the classes floor, wall, hang,
    trim, pane, fence, path, grouped by class; each: name, code pattern, how it stands, status word (judged by an example
    of the village's own woods and rocks, `prefer`)."""
    by = {}
    for f in _load():
        c = f['cls']
        if c in _QUOTA:
            by.setdefault(c, []).append(f)
    order = [(c, h) for c, h in _CLS_RU if by.get(c)]
    room = max(0, limit - len(order))
    take = {}
    for c, _ in order:
        fs = sorted(by[c], key=lambda f: (-(f['usage'][0] + f['usage'][1]), f['code']))
        take[c] = fs[:_QUOTA[c]]
    # trim the quotas to the room: take from the biggest groups first
    while sum(len(v) for v in take.values()) > room:
        c = max(take, key=lambda k: len(take[k]))
        if not take[c]:
            break
        take[c] = take[c][:-1]
    lines = []
    for c, head in order:
        if not take.get(c):
            continue
        lines.append(head + ':')
        for f in take[c]:
            try:
                st, how = status_fn(_example(f, prefer))
            except Exception:
                st, how = 'cant', ''
            if st == 'have':
                word = 'есть'
            elif st == 'make':
                word = 'можно сделать' + (': ' + how if how else '')
            else:
                word = 'нельзя пока' + (': ' + how if how else '')
            lines.append('%s — %s; %s; %s' % (f['name_ru'], _pattern_short(f), _stand(f), word))
    return lines[:limit]
