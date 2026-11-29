"""A work plan's missing input, fetched from the village's stores at any distance — the one helper for every step.

16.11 «Проба», Ярополк (bot 3) «получить metalnailsandstrips-copper ×1»: the smelt step stood «I need 9 fuel hot enough for
1084 °C (charcoal, coal or coke) and have 8 (no more in the chests within 16 m)» with 73 coal in a crate 60 m off, and the
smith step «need tongs: … not in containers nearby». The body's skills look into the chests around (16 m) only, the way a
player looks in the chests by the forge; the village's other stores are known to the census (stocks.py) and to the plan.

The mod now ends such a failure with a tail « {need==code|=code n=9}» (Items.cs NeedTag: what the skill wanted — the codes its
matcher accepts — and how many the bag should hold in all). Here the plan reads it (recover → `handle`):
- the stores of the village hold enough — the need is added to the step (plan['fetch'][label], merged into the step by
  `with_fetch`), the plan's own `prepare` walks to the nearest store with it and takes it (a `take` order — as for any need,
  the bag's room made first by planroom), then the step is tried again;
- not enough in the village — the plan says in plain words what is missing, how many are in the stores and where it
  could come from (`sources`: coal is mined or bought, charcoal comes from a charcoal pit…), not the raw English line.
"""
import re

TAG = re.compile(r'\s*\{need=([^\s}]+) n=(\d+)(?: min=(\d+))?\}')       # (the mod's «; next: …» may follow it)

# (regex over the codes of the need, where such a thing comes from) — the first that matches.
SOURCES = (
    (r'charcoal|coal|coke|anthracite|lignite|peat',
     'уголь добывают (шахта, щуп и жила) или покупают у торговца; древесный уголь получают в угольной яме (charcoal pit)'),
    (r'^=?(tongs)', 'клещи делают сами: 6 палок и верёвка (craft tongs)'),
    (r'crucible', 'тигель лепят из глины и обжигают в печи обжига (яма-печь)'),
    (r'ingotmold|toolmold', 'форму лепят из глины и обжигают в печи обжига'),
    (r'nugget|ore-', 'самородки — из руды (молотом), руду ищут щупом и добывают; или покупают у торговца'),
    (r'hammer|chisel|saw|axe|pickaxe|shovel|knife', 'инструмент куют из металла у кузнеца или обменивают'),
    (r'firewood|stick|log', 'дрова и палки — с деревьев (топор), брёвна колют на дрова'),
    (r'clay', 'глину копают лопатой там, где она есть (`где глина`)'),
)


def split(reason):
    """(the text without the tail, the item pattern, n, min) of a failure carrying the mod's need tail; item None without it.
    n is what the bag should hold in all; min — how many are enough to go on (the forge: 1 piece of fuel, n=4 asked for)."""
    text = str(reason or '')
    m = TAG.search(text)
    if not m:
        return text, None, 0, 0
    n = int(m.group(2))
    return (text[:m.start()] + text[m.end():]).strip(), m.group(1), n, int(m.group(3) or n)


def clean(reason):
    """The failure's words without the machine tail."""
    return split(reason)[0]


def short(item):
    codes = [c.lstrip('=') for c in str(item).split('|')]
    return codes[0] if len(codes) == 1 else '%s (или %s)' % (codes[0], ', '.join(codes[1:4]) + ('…' if len(codes) > 4 else ''))


def sources(item):
    """Where the thing comes from, in words, for a pattern of codes that no store holds."""
    for rx, words in SOURCES:
        if re.search(rx, str(item)):
            return words
    return 'добыть, сделать или купить у торговца'


def in_stores(rows, item, count):
    """How many of the pattern the stores of the census rows hold in all."""
    return sum(count(r, item) for r in rows)


def handle(plan, step, reason, state, rows, quantity, inventory, count_store, need=None):
    """What a step's failure with the need tail comes to.
    None — no tail (or the bag already holds the n: the mod's count differs, no fetch to make): the caller goes on as before.
    ('fetch', words) — the stores hold enough: the need is on the step now, the plan tries it again after the take.
    ('absent', words) — not in the village (enough): the words to wait with."""
    text, item, n, low = split(reason)
    if need and not item:                   # (ctl.read_events kept the tail apart as the event's need)
        item, n = need[0], int(need[1])
        low = int(need[2]) if len(need) > 2 else n
    if not item:
        return None
    have = quantity(inventory(state), item)
    if have >= low:
        return None
    stored = in_stores(rows, item, count_store)
    label = step.get('label')
    if have + stored >= low:
        ask = min(n, have + stored)          # as many as the stores hold, up to what the skill asked for
        plan.setdefault('fetch', {})[label] = [dict(item=item, n=ask)]
        words = 'Не хватает %s: нужно %d, в сумке %d — иду за ним по хранилищам деревни (%s).' % (
            short(item), low, have, text[:100])     # (what lies there it learns on opening: storeknow.py)
        return 'fetch', words
    words = 'Не хватает %s: нужно %d, в сумке %d, в хранилищах деревни тело столько не нашло. Взять неоткуда: %s.' % (
        short(item), low, have, sources(item))
    return 'absent', words


def with_fetch(plan, step):
    """The step with the needs its failures added (plan['fetch'][label]); the step itself when there are none."""
    extra = (plan.get('fetch') or {}).get(step.get('label'))
    if not extra:
        return step
    have = {n['item'] for n in step.get('needs') or []}
    add = [dict(e, fetched=True) for e in extra if e['item'] not in have]
    # the same item named already (the step's own count smaller than the mod's): the larger count
    needs = []
    for n in step.get('needs') or []:
        mine = next((e for e in extra if e['item'] == n['item']), None)
        needs.append(dict(n, n=max(n.get('n', 1), mine['n'])) if mine and not n.get('per') else n)
    return dict(step, needs=needs + add)


def forget(plan):
    """A step done: its fetches go."""
    plan.pop('fetch', None)
