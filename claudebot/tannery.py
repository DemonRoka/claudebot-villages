"""Шкура с охоты — в кожу без подсказок (19.10 «Инженер 4»: «могут ли НПС выделывать шкуры… бочки, растворы,
вода, ведро»; на живом у Богумилы hide-raw-medium лежала, пока не сгнила).

The hunter (the steward's `hunt`, routine.husbandry) brings a raw hide home; nobody began its tanning, and a raw hide is
rot in 120 + 24 game hours. Here the routine of whoever carries a hide — and the village's steward for the hides lying in
its stores — begins the common work «кожа»: a craft deed of leather that workbridge.promote turns into the common plan
(workgraph: soak in lime water first, scrape, weak tannin, strong tannin; the barrels set up by the stores, the water
from the village's known water — workprocess, workgraph_runtime). While another common work holds the body, a raw hide
in the bag is salted (2 salt a hide: 2000 game hours) to wait for it.
"""
import re
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

LEATHER = {'small': 1, 'medium': 2, 'large': 3, 'huge': 5}         # plain leather a hide gives (the barrel's recipe)
HIDE = re.compile(r'^hide-(raw|salted|soaked|scraped|prepared)-(small|medium|large|huge)$')
RAW = re.compile(r'^hide-raw-(small|medium|large|huge)$')
GOAL = 'leather-normal-plain'
MOST = 20                       # leather a plan at most


def tanner(ctx):
    """Who tans the hides lying in the village's stores: the first at the household's line of work now (worklines «S»)."""
    rs = ctx.residents()
    return ([r for r in rs if worklines.ctx_line(ctx, r) == 'S'] or [None])[0]


def hides(rows):
    """{size: n} of the hides not yet leather in (code, n) rows."""
    out = {}
    for code, n in rows:
        m = HIDE.match(str(code).split(':')[-1])
        if m:
            out[m.group(2)] = out.get(m.group(2), 0) + int(n)
    return out


def stored_hides(ctx):
    """The hides in the village's stores and in its barrels no other plan holds (one left soaking by a plan that is no
    more: the new plan takes it on — workprocess.adopt)."""
    out = []
    try:
        import stocks
        area = ('village-%s' % ctx.vid) if getattr(ctx, 'v', None) else 'base'
        out = [(h['code'], h['n']) for h in stocks.holdings(ctx.data)
               if h.get('kind') == 'store' and h.get('area') == area and HIDE.match(str(h['code']).split(':')[-1])]
        import workprocess
        held = None
        for b in workprocess.barrels(ctx.data, area):
            if b.get('solid') and HIDE.match(str(b['solid']).split(':')[-1]):
                held = workprocess.owned_elsewhere(ctx.data, ctx.id) if held is None else held
                if workprocess.key(b['pos']) not in held:
                    out.append((b['solid'], b['solidN']))
    except Exception:           # noqa: BLE001
        pass
    return out


def deeds(ctx, rt):
    import routine
    import workplans
    bag = [(c, n) for c, n in ctx.bag() if HIDE.match(str(c).split(':')[-1])]
    mine = ctx.id == tanner(ctx)
    store = stored_hides(ctx) if mine else []
    if not bag and not store:
        return
    plan = workplans.read(ctx.data, ctx.id) or {}
    if plan and plan.get('phase') not in workplans.TERMINAL:
        if str((plan.get('goal') or {}).get('item') or '').startswith('leather-'):
            return                          # tanning already: the chain takes the hides as it goes
        # Another common work holds the body: a raw hide in the bag salted to wait for it.
        raw = [(c, n) for c, n in bag if RAW.match(str(c).split(':')[-1])]
        if not raw:
            return
        code, n = raw[0]
        size = RAW.match(code.split(':')[-1]).group(1)
        salt = ctx.count(r'^salt$')
        if salt >= 2:
            k = min(int(n), salt // 2)
            yield routine.Deed('hide-salt', 'засолить сырую шкуру ×%d, пока занята делом «%s»' % (k, plan.get('name')),
                               ['craft', 'what=hide-salted-' + size, 'n=%d' % k], night=True)
        else:
            d = routine.from_store(ctx, 'salt', 2 * int(n))
            if d:
                yield d
        return
    sizes = hides(bag + store)
    n = min(MOST, sum(LEATHER[s] * k for s, k in sizes.items()))
    if n <= 0:
        return
    what = ', '.join('%s ×%d' % ({'small': 'маленькая', 'medium': 'средняя', 'large': 'большая', 'huge': 'огромная'}[s], k)
                     for s, k in sizes.items())
    # workbridge.promote: the craft of leather becomes the common plan with its goal (the grid's leather is of a stitch
    # overlay — the planner takes the barrels' way).
    yield routine.Deed('tannery', 'выделать шкуры в кожу (%s → кожа ×%d)' % (what, n), ['craft', 'what=' + GOAL, 'n=%d' % n])
