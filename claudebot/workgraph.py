"""Bounded backward planning from real recipes and observed stocks.

Every choice spends a private virtual inventory, so sibling branches cannot both
use the last item. Only one currently executable leaf is committed to the durable
journal; the remainder is recalculated from observations after that leaf finishes.
"""
import json
import math
import os
import re
import time
from pathlib import Path

import jsonio

MAX_DEPTH, MAX_VISITS = 16, 3000
PLAN_VERSION = 10
# What spoils while it waits (the game's Perish: a raw hide is rot in 120 + 24 game hours): the actions that spend it,
# and those that make what they need, go first (19.10 «Инженер 4»: the chain brewed its tannins first, and the hide
# rotted before it was soaked). The other stages of a hide and the salted one (2000 hours) keep.
PERISHABLE = ('hide-raw-',)
IGNITERS = ['firestarter'] + ['torch-basic-lit-' + face for face in ('up', 'north', 'east', 'south', 'west')]
HAND_TOOLS = {'axe', 'hammer', 'knife', 'chisel', 'saw', 'shears', 'solderingiron', 'sieve'}
# Cheapest metal first (18.10 e260: «берем самые дешевые медные если медь доступна, если нет бронза и так далее»).
METAL_RANK = {'copper': 0, 'tinbronze': 1, 'bismuthbronze': 2, 'blackbronze': 3, 'iron': 4, 'meteoriciron': 5,
              'steel': 6, 'electrum': 7, 'gold': 8, 'silver': 8}
_books = {}


def metal_rank(code):
    """0 for copper and for what is not metal; higher for the dearer metals (by the last part of the code)."""
    return METAL_RANK.get(str(code).split('-')[-1], 0)


RARE_ROCKS = {'obsidian', 'kimberlite', 'suevite', 'bauxite', 'coral', 'scoria', 'tuff'}


def raw_cost(code):
    if code.startswith(('ingot-', 'ironbloom', 'hammerhead-', 'chisel-')):
        return 100
    if any(part in {'aged', 'ruined', 'gold', 'silver', 'meteoriciron', 'steel', 'borax'} for part in code.split('-')):
        return 10
    # Lime of the common rock, not of shells off a far beach nor the marbles (19.10: the hide's lime water was planned of
    # seashells, the soak of borax ore — rare things nobody would find to bring).
    if code.startswith('seashell-'):
        return 3
    if code.startswith('stone-') and code.endswith('marble'):
        return 2
    # The rare rocks (a volcano's obsidian, kimberlite pipes, a crater's suevite, bauxite, coral off the sea) after the
    # common ones (11.11 e6: a forge of «cobblestone-obsidian ×7» asked of the village — no recipe, so a leaf of cost 1,
    # cheaper than the common rock's cobblestone of 4 stones and a clay for 2).
    if (code.startswith(('stone-', 'cobblestone-', 'rock-')) and code.split('-')[1] in RARE_ROCKS) or code.startswith('coralchunk'):
        return 10
    if code == 'bone':
        return 2
    return 1


COMMON_WOOD = ('oak', 'pine', 'birch', 'maple', 'larch', 'walnut', 'acacia')
LEAF_TTL = 120
_leaf_cache = {}
LEAF_KEYS = ((re.compile(r'^log(?:section)?-(?:placed-|grown-)?([a-z]+)'), 'wood:%s'), (re.compile(r'^stone-([a-z]+)'), 'rock:%s'),
             (re.compile(r'^(?:raw)?clay-([a-z]+)'), 'clay:%s'),
             (re.compile(r'^(?:rock|loosestones|looseboulders|cobblestone)-([a-z]+)'), 'rock:%s'))


def leaf_key(code):
    """The kind of world thing a raw leaf is got from (wood:oak, rock:andesite, clay:blue, flint, reed), or None for a leaf
    the land's knowledge says nothing of (it keeps its plain cost)."""
    c = str(code).split(':')[-1]
    for rx, fmt in LEAF_KEYS:
        m = rx.match(c)
        if m:
            return fmt % m.group(1)
    if c == 'flint' or c.startswith('looseflints'):
        return 'flint'
    if c.startswith('coralchunk'):
        return 'rock:coral'                 # (off a warm sea's reef: as far as a rock never seen)
    if c.startswith('flotsam'):
        return 'flotsam'                    # driftwood on a shore: rare, never on the way
    # Each reed its own kind (25.11 «Проба»: as one «reed», cattail seen at the water made papyrus as near, and the
    # poultice of reed and horsetail was planned of papyrus tops — a warm land's plant nobody there had ever seen):
    # cattail (the game's coopersreed) grows on every shore; papyrus and tule only in their climates.
    if c.startswith(('cattail', 'tallplant-coopersreed')):
        return 'reed:cattail'
    if c.startswith(('papyrus', 'tallplant-papyrus')):
        return 'reed:papyrus'
    if c.startswith(('tule', 'tallplant-tule')):
        return 'reed:tule'
    return None


def world_seen(data, bot):
    """{leaf key: metres from the bot} of what the residents saw: its eyes now (state.json sight), the village's memory of
    finds (poi.json: trees, clay, reeds…), the stones and rocks seen (sights.json). As a player knows his land — no X-ray."""
    base = os.path.join(data, 'claudebots')

    def read(*p):
        return jsonio.read(os.path.join(base, *p), {})
    state = read(str(bot), 'state.json')
    here = (state.get('bot') or {}).get('pos') or state.get('lastPos')
    seen = {}

    def note(key, pos):
        if not key or not pos:
            return
        d = math.dist([here[0], here[-1]], [pos[0], pos[-1]]) if here else 300.0
        seen[key] = min(seen.get(key, math.inf), d)
    for s in state.get('sight') or []:
        note(leaf_key(s.get('what') or ''), s.get('pos'))
    for r in (read('poi.json').get('rows') or [])[-400:]:
        note(leaf_key(r.get('code') or r.get('what') or ''), r.get('pos'))
    for r in (read('sights.json').get('rows') or [])[-400:]:
        if r.get('kind') in ('stones', 'rock', 'boulders'):
            note('rock:%s' % r.get('what'), r.get('pos'))
        elif r.get('what') == 'flint':
            note('flint', r.get('pos'))
    return seen


def leaf_costs(data, bot):
    """code -> the factor its leaf's cost is multiplied by, by what the residents know of the land round the bot: seen
    within 128 m — about 1, within 600 m — 2, further — 3; never seen — 4 for the common woods, flint and cattail, 6 for the
    rest (23.10: with an empty bag «жареное мясо» wanted an andesite axe and logs of ebony — every leaf cost 1, the codes in
    alphabetical order). A leaf the land's knowledge says nothing of keeps 1."""
    key = (data, str(bot))
    hit = _leaf_cache.get(key)
    if hit and time.time() - hit[0] < LEAF_TTL:
        seen = hit[1]
    else:
        try:
            seen = world_seen(data, bot)
        except Exception:      # noqa: BLE001 — no knowledge: every leaf as before
            seen = {}
        _leaf_cache[key] = (time.time(), seen)

    def factor(code):
        k = leaf_key(code)
        if k is None:
            return 1.0
        d = seen.get(k)
        if d is None:
            common = k in ('flint', 'reed:cattail') or (k.startswith('wood:') and k[5:] in COMMON_WOOD)
            return 4.0 if common else 6.0
        return 1.0 + min(d, 128) / 256.0 if d <= 128 else 2.0 if d <= 600 else 3.0
    return factor


class _RecipeCycle(Exception):
    """Reject the whole circular branch, not just its final missing leaf."""
    def __init__(self, codes):
        self.codes = set(codes)


def equipment_recycling(recipe):
    """A production order is not permission to scrap tools or furnishings."""
    raw = recipe['output'].split('-')[0]
    if kind(recipe) != 'grid' or raw not in {'ingot', 'metalbit', 'drygrass', 'cattailtops', 'papyrustops', 'plank'}:
        return False
    equipment = {'anvil', 'anvilpart', 'bed', 'basket', 'chest', 'trunk', 'barrel', 'ladder',
                 'axe', 'saw', 'chisel', 'hammer', 'pickaxe', 'shovel', 'hoe', 'knife', 'sword', 'falx'}
    return any(not q.get('tool') and any(c.split('-')[0] in equipment for c in q['options'])
               for q in recipe['needs'])


def tongs_codes(recipes):
    """Every tongs the recipes know (the wooden «tongs» first — 6 sticks and a rope —, then the metal ones by code)."""
    codes = {r['output'] for r in recipes if str(r.get('output', '')).startswith('tongs')}
    codes |= {c for r in recipes for q in r['needs'] for c in q['options'] if str(c).startswith('tongs')}
    return sorted(codes, key=lambda c: (c != 'tongs', c))


def is_tongs_need(need):
    """A tool need of tongs."""
    return bool(need.get('tool')) and any(str(c).startswith('tongs') for c in need.get('options') or ())


def kind(recipe):
    """grid (the crafting grid, a craft order), smith (the anvil), barrel (sealed or instant, litres), ground (laid down and
    worked with a tool), cast (a crucible poured into a mold), kiln (a pit kiln), clayform, knap, cook (roast), calcine (roast on charcoal), grind,
    dough, bake (workprocess makes their steps)."""
    return recipe.get('kind') or 'grid'


def oven_reserves(recipe):
    """Oven heat is reused. Fuel is a rolling buffer, not an ingredient per food.

    Preserve native recipe IDs for loaded batches; the native oven already
    checks its temperature and draws fuel only when reheating is necessary.
    """
    needs = []
    for need in recipe['needs']:
        if kind(recipe) in ('pie','bake') and 'firewood' in need['options'] and not need.get('tool'):
            need = dict(need, n=6 if kind(recipe) == 'pie' else 5, reserve=True)
            need.pop('every', None)
            need.pop('extra', None)
        if need.get('tool') and need['options'] == ['firestarter']:
            need = dict(need, options=list(IGNITERS))
        needs.append(need)
    return dict(recipe, needs=needs)


def smith_names(recipes):
    """Smithing recipes that make the same thing under different names (the game's «6 arrowheads» and «9 arrowheads»,
    both arrowhead-<metal> from one ingot) are ordered by their name: `recipe=9arrowheads`, which the anvil matches by
    name (Smithing.cs ChooseSmithRecipe). By the output alone the body took the first, 6 (24.11 «Проба» e291: the
    player asked for the recipe of 9, the book showed both with the same order, and every ingot gave 6)."""
    names = {}
    for r in recipes:
        if kind(r) == 'smith' and r.get('name'):
            names.setdefault(r['output'], set()).add(r['name'])
    return [dict(r, recipe=r['name'].replace(' ', '')) if kind(r) == 'smith' and len(names.get(r['output'], ())) > 1
            and r.get('name') else r for r in recipes]


def catalog(data, every=False):
    """The grid recipes (as ever: the callers that make craft orders of them), or with every=True those of the other
    processes too (15.10: «ковка + крафт + отмачивание… все крафтовые цепочки»), for the chain planner."""
    path = Path(data) / 'claudebots/work-recipes.json'
    if not path.exists():
        raise ValueError('Каталог рецептов ещё не получен от игрового сервера.')
    stamp = (path.stat().st_mtime_ns, path.stat().st_size)
    key = str(path.resolve())
    if key not in _books or _books[key][0] != stamp:
        value = json.loads(path.read_text(encoding='utf-8'))
        if value.get('version') != 1 or not value.get('recipes'):
            raise ValueError('Каталог рецептов пуст или неизвестной версии.')
        recipes = smith_names([oven_reserves(r) for r in value['recipes']])
        # Filled foods share an engine block code; the goal must retain the filling.
        variants = [dict(r, output=r['output']+'~'+r['input'], variantOf=r['output'])
                    for r in recipes if kind(r)=='pie' and r.get('input') and r['output']=='pie-perfect']
        _books[key] = (stamp, [r for r in recipes if kind(r) == 'grid'], recipes + variants)
    return _books[key][2] if every else _books[key][1]


def exact(options):
    return '|'.join('=' + code for code in options)


def group_needs(recipe, batches):
    groups = {}
    for need in recipe['needs']:
        key = (tuple(need['options']), bool(need.get('tool')), bool(need.get('reserve')))
        row = groups.setdefault(key, dict(options=list(key[0]), n=0, tool=key[1], wear=0))
        if key[2]: row['reserve'] = True
        # A lot serving several batches (a pit kiln's grass, sticks and fuel for the 4 bowls it holds: every) and a part
        # once per action (the fire's first logs: extra).
        lots = math.ceil(batches / need['every']) if need.get('every') else batches
        row['n'] = max(row['n'], need['n']) if key[1] or key[2] else row['n'] + need['n'] * lots + need.get('extra', 0)
        row['wear'] += need.get('wear', 0) * batches
    return list(groups.values())


class Planner:
    def __init__(self, recipes, inventory, stores=(), avoided=(), barrels=(), pending=(), extra=(), trace=False, world=None):
        # No kept material spent on an ordinary thing (materials.py, 15.11: bowls, molds and crucibles of fire clay
        # while red and blue lay in the stores): the fire-clay bowl's form left out, fire clay off a mudbrick's options.
        import materials
        recipes = [r for r in (materials.recipe_for_planner(r) for r in recipes) if r is not None]
        # world: code -> factor of a raw leaf's cost by what the residents know of the land (leaf_costs); None — plain
        self.world = world
        hammers = sorted({c for r in recipes for q in r['needs'] for c in q['options'] if c.startswith('hammer-')})
        recipes = [dict(r, needs=r['needs'] + [dict(options=hammers, n=1, tool=True)])
                   if kind(r) == 'smith' and r.get('recipe') and hammers
                   and not any(q.get('tool') and any(c.startswith('hammer-') for c in q['options']) for q in r['needs'])
                   else r for r in recipes]
        # Tongs for the hot metal (16.11 «Проба» e180: Ярополк's plan for copper nails went to the anvil 12 times — «need
        # tongs: not in my bag…» — the plan did not know the anvil and the crucible take tongs). The game: anything over
        # 250 °C drops from a hand without tongs in the other (InventoryBase.DropSlotIfHot): the piece on the anvil
        # (Smithing.cs), the crucible off the fire (Smelting.cs). A tool of the step, as the hammer: the plan takes them from
        # the stores or makes them (wooden tongs: 6 sticks and a rope, the grid) before the step.
        tongs = tongs_codes(recipes)
        recipes = [dict(r, needs=r['needs'] + [dict(options=tongs, n=1, tool=True)])
                   if kind(r) in ('smith', 'cast') and tongs and not any(is_tongs_need(q) for q in r['needs'])
                   else r for r in recipes]
        self.trace = trace
        self.recipes = {}
        ingredients = {}
        for recipe in recipes:
            ingredients.setdefault(recipe['output'], set()).update(
                c for q in recipe['needs'] if not q.get('tool') for c in q['options'])
        # Unpacking is useful only for existing stock. Do not manufacture a
        # compressed/building variant just to recover its original ingredients.
        self.unpacking = set()
        for recipe in recipes:
            spent = [q for q in recipe['needs'] if not q.get('tool')]
            if (kind(recipe) == 'grid' and spent and recipe['quantity'] > sum(q['n'] for q in spent)
                    and all(all(recipe['output'] in ingredients.get(c, ()) for c in q['options']) for q in spent)):
                self.unpacking.add(recipe['id'])
        self.actual = dict(inventory)
        # What lies in the world for the plan: empty molds standing (tools), the pieces its kiln fired, its hard casts
        # (workprocess.sources/placed; a step's preparation takes them).
        for e in extra:
            self.actual[e['code']] = self.actual.get(e['code'], 0) + e.get('n', 1)
        for row in stores:
            for code, n in row.get('items', {}).items():
                code = code.split(':')[-1]
                self.actual[code] = self.actual.get(code, 0) + n
        # Liquids stand in barrels (litres): all of them count for the plan, a step uses the one barrel that has enough;
        # water comes from the pond in a bucket. A solid finished in an open barrel is taken out by a step of its own.
        self.liquid_max = {'waterportion': 1000.0}
        self.actual['waterportion'] = max(self.actual.get('waterportion', 0), 1000.0)
        for b in barrels:
            if b.get('sealed'):
                continue
            if b.get('liquid') and b.get('litres'):
                self.actual[b['liquid']] = self.actual.get(b['liquid'], 0) + float(b['litres'])
                self.liquid_max[b['liquid']] = max(self.liquid_max.get(b['liquid'], 0), float(b['litres']))
            if b.get('solid') and b.get('solidN'):
                self.actual[b['solid']] = self.actual.get(b['solid'], 0) + int(b['solidN'])
        # What barrels this plan sealed will give: no second batch for it, but nothing to use before it is done.
        self.pending = {}
        for p in pending:
            self.pending[p['output']] = self.pending.get(p['output'], 0) + p['n']
        for recipe in recipes:
            if recipe['id'] not in avoided and not equipment_recycling(recipe):
                self.recipes.setdefault(recipe['output'], []).append(recipe)
        # Relaxed production costs rank alternatives before bounded exact search.
        # They include current stocks but never allocate them: require() still
        # checks shared materials and quantities against its own private pool.
        codes = {c for rows in self.recipes.values() for r in rows for q in r['needs'] for c in q['options']}
        self.costs = {c: self.leaf_cost(c) for c in codes if c not in self.recipes}
        for _ in range(MAX_DEPTH):
            changed = False
            for output, rows in self.recipes.items():
                for r in rows:
                    if r['id'] in self.unpacking and not self._unpack_available(r, 1, self.actual):
                        continue
                    cost = 0
                    for q in group_needs(r, 1):
                        amount = max(0, q['n'] - self.available(q['options']))
                        if amount:
                            cost += amount * min(self.costs.get(c, math.inf) for c in q['options'])
                    cost = cost / r['quantity'] + .01
                    if cost < self.costs.get(output, math.inf):
                        self.costs[output] = cost
                        changed = True
            if not changed:
                break
        self.visits = 0
        self.tool_search = 0
        self.tool_visits = 0
        self.tool_effort = 0

    def available(self, options):
        return sum(self.actual.get(code, 0) for code in options)

    def _unpack_available(self, recipe, n, pool):
        if recipe['id'] not in self.unpacking:
            return True
        stock = {c: min(amount, self.actual.get(c, 0)) for c, amount in pool.items()}
        # One available batch can make progress while the rest is still missing.
        for req in group_needs(recipe, 1):
            if req['tool']:
                continue
            remaining = req['n']
            for code in req['options']:
                take = min(remaining, stock.get(code, 0))
                stock[code] = stock.get(code, 0) - take
                remaining -= take
            if remaining > 0:
                return False
        return True

    @staticmethod
    def fork_context(ctx):
        """Copy mutable search state, sharing completed branches and recipe data.

        Only nodes along path can be extended by this trial; completed sibling
        traces and action records are immutable for the rest of the search.
        """
        trial = dict(ctx, pool=dict(ctx['pool']), actions=list(ctx['actions']),
                     missing=list(ctx['missing']), using=list(ctx['using']))
        if 'tree' in ctx:
            trial.update(tree=list(ctx['tree']), path=list(ctx['path']), observed=dict(ctx['observed']))
            rows = trial['tree']
            for index in trial['path']:
                node = rows[index] = dict(rows[index])
                node['children'] = list(node['children'])
                node['stock'] = dict(node['stock'])
                rows = node['children']
        return trial

    def leaf_cost(self, code):
        """A raw leaf's cost: its plain cost times the land's factor (near — cheap, never seen — dear)."""
        return raw_cost(code) * (self.world(code) if self.world else 1)

    def require(self, options, n, ctx, trail=(), tool=False, stock_only=False, reserve=False):
        hand_tool = tool and all(c.split('-')[0] in HAND_TOOLS for c in options)
        if hand_tool:
            # Tool production gets its own budget, leaving the material chain
            # intact even when several tool materials need comparing.
            saved_visits = self.visits
            self.visits = 0
            self.tool_search += 1
        try:
            return self._trace_require(options, n, ctx, trail, tool, stock_only, reserve)
        finally:
            if hand_tool:
                self.tool_visits += self.visits
                self.visits = saved_visits
                self.tool_search -= 1

    def _trace_require(self, options, n, ctx, trail=(), tool=False, stock_only=False, reserve=False):
        if not self.trace:
            return self._require(options, n, ctx, trail, tool, stock_only, reserve)
        children = self._node(ctx)['children'] if ctx['path'] else ctx['tree']
        ctx['path'].append(len(children))
        children.append(dict(options=list(options), n=n, tool=tool, reserve=reserve, stock={}, earlier=0, children=[]))
        result = self._require(options, n, ctx, trail, tool, stock_only, reserve)
        self._node(ctx)['selected'] = result
        ctx['path'].pop()
        return result

    @staticmethod
    def _node(ctx):
        rows = ctx['tree']
        node = None
        for index in ctx['path']:
            node = rows[index]
            rows = node['children']
        return node

    def _require(self, options, n, ctx, trail=(), tool=False, stock_only=False, reserve=False):
        self.visits += 1
        if self.tool_search:
            self.tool_effort += 1
        # what is at hand first, then the leaf nearest by the land's knowledge (not the alphabet: andesite, ebony)
        options = sorted(set(options), key=lambda c: (-ctx['pool'].get(c, 0), self.costs.get(c, 1), c))
        selected = {}
        left = n
        for code in options:
            take = min(left, ctx['pool'].get(code, 0))
            if take:
                selected[code] = take
                if self.trace:
                    self._node(ctx)['stock'][code] = take
                    observed = min(take, ctx['observed'].get(code, 0))
                    self._node(ctx)['earlier'] += take - observed
                    if not (tool or reserve):
                        ctx['observed'][code] = ctx['observed'].get(code, 0) - observed
                if not (tool or reserve):
                    ctx['pool'][code] -= take
                left -= take
            if left <= 0:
                return selected
        if stock_only:
            ctx['missing'].append(dict(options=options, n=left, tool=tool, why='для распаковки нужен готовый запас'))
            if self.trace:
                self._node(ctx)['missing'] = left
            return selected
        hand_tool = tool and all(c.split('-')[0] in HAND_TOOLS for c in options)
        if hand_tool and self.tool_search > 1:
            families = {c.split('-')[0] for c in options}
            ancestors = {c for c in trail if c.split('-')[0] in families}
            if ancestors:
                raise _RecipeCycle(ancestors)
        # Stock may legitimately break a cycle (unpack existing hay, for example).
        # Without that stock, an ancestor cannot be its own raw material.
        if all(code in trail for code in options):
            raise _RecipeCycle(options)
        options = [code for code in options if code not in trail]
        if (len(trail) >= MAX_DEPTH or self.visits > (800 if self.tool_search else MAX_VISITS)
                or (self.tool_search and self.tool_effort > 50000)):
            ctx['missing'].append(dict(options=options, n=left, tool=tool, why='предел глубины цепочки'))
            if self.trace:
                self._node(ctx).update(missing=left, limited=True)
            return selected
        variants = [r for code in options for r in self.recipes.get(code, ())
                    if self._unpack_available(r, left, ctx['pool'])]
        # Prefer inputs that already exist; reversible decompositions sort behind
        # useful forward recipes once their parent appears in the recursion trail.
        variants.sort(key=lambda r: (sum(max(0, q['n'] - sum(ctx['pool'].get(c, 0) for c in q['options']))
                                        * min(self.costs.get(c, 1000) for c in q['options'])
                                        for q in group_needs(r, math.ceil(left / r['quantity']))),
                                     # With equal observed cost prefer the cheapest metal: copper fittings, then
                                     # bronze, then iron (e260: iron nails were taken with copper ingots in store).
                                     sum(min(metal_rank(c) for c in q['options']) for q in r['needs'] if q['options']),
                                     # then the smaller spend: 3 nails of 1 ingot (×4), not of 2 (×8)
                                     sum(q['n'] for q in group_needs(r, math.ceil(left / r['quantity'])) if not q['tool']),
                                     r['id']))
        best = None
        cycles = set()
        for recipe in variants[:3 if hand_tool else 2 if self.tool_search else 8]:
            if recipe['id'] in ctx['using']:
                continue
            if hand_tool:
                self.visits = 0  # give every material a fair search allowance
            trial = self.fork_context(ctx)
            trial['using'].append(recipe['id'])
            batches = math.ceil(left / recipe['quantity'])
            reqs = group_needs(recipe, batches)
            before = len(trial['missing'])
            try:
                for req in reqs:
                    self.require(req['options'], req['n'], trial, trail + (recipe['output'],), req['tool'],
                                 stock_only=recipe['id'] in self.unpacking and not req['tool'], reserve=req.get('reserve',False))
            except _RecipeCycle as cycle:
                cycles.update(cycle.codes)
                continue
            trial['using'].pop()
            trial['actions'].append(dict(recipe=recipe, n=left, needs=reqs))
            # This is a future inventory, not observed stock. Reuse the tool and
            # batch surplus even if its raw materials still need collecting.
            extra = batches * recipe['quantity'] - left
            trial['pool'][recipe['output']] = trial['pool'].get(recipe['output'], 0) + extra + (left if tool or reserve else 0)
            def shortage(m):
                # An unavailable refined metal is not cheaper than the ore from
                # which the catalogue can actually produce a simpler metal.
                return m['n'] * min(self.leaf_cost(c) for c in m['options'])
            # Of the variants that can be made, the cheapest metal wins: a tool by its own metal, anything else by the
            # dearest metal it spends (e260: small bellows took 2 iron nails in store and forged a third of iron, while
            # 21 copper ingots lay there).
            preference = (metal_rank(recipe['output']) if hand_tool else
                          max((min(metal_rank(c) for c in q['options']) for q in recipe['needs']
                               if q['options'] and not q.get('tool')), default=0))
            score = (sum(m.get('why') == 'предел глубины цепочки' for m in trial['missing']),
                     sum(shortage(m) for m in trial['missing']), len(trial['missing']),
                     preference, len(trial['actions']))
            if best is None or score < best[0]:
                best = (score, trial, recipe)
            if score[0] == 0 and score[1] == 0 and score[-1] == len(ctx['actions']) + 1:
                break
        if best:
            _, result, recipe = best
            ctx.update(result)
            if self.trace:
                self._node(ctx).update(recipe=recipe, make=left, batches=math.ceil(left / recipe['quantity']))
            selected[recipe['output']] = selected.get(recipe['output'], 0) + left
        else:
            # Unwind to the ingredient which began the loop. There it becomes a
            # plain missing resource, with none of the rejected craft actions.
            if cycles and not hand_tool and not cycles.intersection(options):
                raise _RecipeCycle(cycles)
            ctx['missing'].append(dict(options=options, n=left, tool=tool,
                                      why='нужен любой подходящий инструмент' if hand_tool else 'нужен запас или помощь жителя'))
            if self.trace:
                self._node(ctx)['missing'] = left
        return selected

    def solve(self, item, n):
        if not isinstance(item, str) or not item or any(c in item for c in '*|=:/\\') or not 1 <= n <= 256:
            raise ValueError('Цель: точный код предмета без game: и n=1..256.')
        pool = dict(self.actual)
        for code, coming in self.pending.items():
            pool[code] = pool.get(code, 0) + coming
        ctx = dict(pool=pool, actions=[], missing=[], using=[])
        if self.trace:
            ctx.update(tree=[], path=[], observed=dict(pool))
        self.require([item], n, ctx)
        # Check each action against its own allocated pool as well: two ingredient
        # groups with overlapping alternatives must not count the same stack twice.
        ready = []
        for action in ctx['actions']:
            recipe = action['recipe']
            maximum = math.ceil(min(64, action['n']) / recipe['quantity'])
            for batches in range(maximum, 0, -1):
                pool, possible = dict(self.actual), True
                pool.update(self.liquid_max)            # a liquid is used where it stands: one barrel's litres
                needs = group_needs(recipe, batches)
                for req in sorted(needs, key=lambda r: (r['tool'], len(r['options']))):
                    left = req['n']
                    for code in req['options']:
                        take = min(left, pool.get(code, 0))
                        if not (req['tool'] or req.get('reserve')):
                            pool[code] = pool.get(code, 0) - take
                        left -= take
                    if left:
                        possible = False
                if possible:
                    ready.append(dict(action, n=min(action['n'], batches * recipe['quantity'], 64), needs=needs))
                    break
        # What spoils first: the actions on its way (stable, the rest in the planner's order).
        hurry = urgent(ctx['actions'])
        for action in ready:
            action['urgent'] = action['recipe']['id'] in hurry
        ready.sort(key=lambda a: not a['urgent'])
        result = dict(goal=dict(item=item, n=n), actions=ctx['actions'], missing=ctx['missing'], ready=ready,
                      visits=self.visits, toolVisits=self.tool_visits, urgent=sorted(hurry))
        if self.trace:
            result['tree'] = ctx['tree']
        return result


def perishable(code):
    return str(code).split(':')[-1].startswith(PERISHABLE)


def urgent(actions):
    """The recipe ids of the actions that spend what spoils (a raw hide soaked) and of those making what they need (the
    lime water for it, the lime for that) — transitively."""
    spends = lambda a: {c for q in a['needs'] if not q.get('tool') for c in q['options']}
    hurry = {a['recipe']['id'] for a in actions if any(perishable(c) for c in spends(a))}
    wanted = set()
    changed = True
    while changed:
        changed = False
        for a in actions:
            if a['recipe']['id'] in hurry:
                wanted |= spends(a)
        for a in actions:
            if a['recipe']['id'] not in hurry and a['recipe']['output'] in wanted:
                hurry.add(a['recipe']['id'])
                changed = True
    return hurry


# Work places the chain sets up itself when the place has none (workgraph_runtime.supply): a quern of whole rock, and the
# smith's forge (7 cobblestones) and copper anvil (cast of 180 nuggets) — 11.11 e6 «Проба»: Лука's saw blade waited for
# an anvil the chain never made, and the resident asked the elder to choose instead of getting the copper.
SUPPLIED_STATIONS = ('quern', 'forge', 'anvil')


def supplied_station(step):
    """A step that waits for a work place the chain gets itself (a barrel, a quern, a forge, an anvil)."""
    return bool(step and (step.get('needBarrel') or set(step.get('needStation') or ()) & set(SUPPLIED_STATIONS)))


def _door(name):
    """The one way up from this foundation module (claudebot/layers.json "doors"): the steps through the world are
    workstep's, loaded late by name."""
    import importlib
    return importlib.import_module(name)


def equipment_need(result, inventory, world=None):
    """workstep.equipment_need: the first ready action that waits for equipment the chain can get itself, or None."""
    return _door("workstep").equipment_need(result, inventory, world)


def step_for(result, inventory, destination=None, world=None):
    """workstep.step_for: an executable independent branch, otherwise an explicit missing leaf."""
    return _door("workstep").step_for(result, inventory, destination, world)


def describe(result, label=str):
    lines = ['Цель: %s ×%s' % (label(result['goal']['item']), result['goal']['n'])]
    for a in result['actions'][:20]:
        inputs = ', '.join(('%s ×%s' % ('/'.join(label(c) for c in q['options'][:3]) + ('…' if len(q['options']) > 3 else ''), q['n']))
                           + (' (инструмент)' if q['tool'] else '') for q in a['needs'])
        lines.append('%s → %s ×%s' % (inputs, label(a['recipe']['output']), a['n']))
    for q in result['missing'][:8]:
        lines.append('Не хватает: %s ×%s' % ('/'.join(label(c) for c in q['options'][:3]), q['n']))
    if not result['actions'] and not result['missing']:
        lines.append('Готовая цель уже есть в сумке или доступном складе.')
    import stocks
    if stocks.scope_key() is not None and result['missing']:
        lines.append('(«не хватает» — по сумке и тому, что видел(а) в хранилищах; тело берёт и из тех, куда не заглядывал(а))')
    return '\n'.join(lines)
