"""Read-only recipe/stock preview. Uses the executor's bounded planner, never its journal."""
import copy
from pathlib import Path
import time
import threading
from collections import OrderedDict

import ctl
import heat_orders
import mechanical_orders
import recipebook
import workgraph
import workplan_runtime as runtime
import workprocess

KINDS = dict(grid='Сборка', smith='Ковка', barrel='Обработка в бочке', ground='Обработка на земле',
             cast='Плавка и отливка', kiln='Обжиг', clayform='Лепка', knap='Колка камня',
             cook='Приготовление на огне', grind='Помол', dough='Замес теста', bake='Выпечка',
             heat='Закалка и отпуск')
from production import NAMES as PRODUCTION_NAMES
KINDS.update(PRODUCTION_NAMES)
FUEL = ['charcoal', 'coke', 'ore-lignite', 'ore-bituminouscoal', 'ore-anthracite']


# Theory depends on the catalogue and treatment, never on changing live stocks.
# Coalesce simultaneous form/card requests; render_plan only reads this result.
_theories = OrderedDict()
_theory_lock = threading.Lock()


def theoretical_plan(book, recipes, goal, n, heat):
    key = (id(book), goal, n, (heat or {}).get('mode'), (heat or {}).get('cycles'),
           (heat or {}).get('piece'), ((heat or {}).get('assembly') or {}).get('output'))
    with _theory_lock:
        hit = _theories.get(key)
        if hit is not None and hit[0] is book:
            _theories.move_to_end(key)
            return hit[1]
        result = workgraph.Planner(recipes, {}, trace=True).solve(goal, n)
        _theories[key] = (book, result)
        while len(_theories) > 32:
            _theories.popitem(last=False)
        return result


def thermal(recipes, item, heat, inv, state):
    """Virtual quality states keep ordinary finished tools from satisfying a heat order."""
    aliases = {}
    if not heat:
        return recipes, item, aliases
    recipes = list(recipes)
    piece = heat['piece']
    treated, goal = 'preview-treated', 'preview-ready'
    aliases.update({treated: piece, goal: item})
    def add(output, kind, needs):
        recipes.append(dict(id=output, output=output, quantity=1, kind=kind, needs=needs))
    def need(code, n=1):
        return dict(options=[code], n=n)
    needs = [need(piece)]
    if heat['mode'] == 'durability':
        needs.append(need('clay-fire', heat['cycles']))
    add(treated, 'heat', needs)
    inv[treated] = heat_orders.count(state, piece, heat)
    # These pieces are already reserved as qualified material, not a second raw stack.
    inv[piece] = max(0, inv.get(piece, 0) - inv[treated])
    if heat.get('assembly'):
        needs = copy.deepcopy(heat['assembly']['needs'])
        for q in needs:
            if q['options'] == [piece]:
                q['options'] = [treated]
        add(goal, 'grid', needs)
        inv[goal] = heat_orders.count(state, item, heat)
        return recipes, goal, aliases
    return recipes, treated, aliases


def render_plan(plan, book, available, bag, aliases, heat=None, theoretical=False):
    steps, leaves, reserves, producers = [], {}, {}, {}
    def item(code):
        real = aliases.get(code, code)
        return dict(code=real, name=book.names.get(real, real))
    def view(node):
        options = node['options']
        chosen = list(node.get('selected', {})) or options
        if node.get('recipe'):
            chosen = [node['recipe']['output']]
        def stocked(code):
            return dict(item(code), have=available.get(code, 0), bag=bag.get(code, 0))
        choices = [stocked(c) for c in chosen]
        alternatives = [stocked(c) for c in sorted(options, key=lambda c: (-bag.get(c, 0), -available.get(c, 0), c))]
        liquid = all('portion' in aliases.get(c, c).split('-')[0] for c in options)
        water = options == ['waterportion']
        # Display observed stock, never the planner's unlimited pond-water allowance.
        have = sum(available.get(c, 0) for c in options)
        return dict(items=choices, alternatives=alternatives, n=node['n'],
                    have=have, bag=sum(bag.get(c, 0) for c in options), unit='л' if liquid else 'шт.',
                    tool=node.get('tool', False), reserve=node.get('reserve',False), water=water, missing=0 if theoretical else node.get('missing', 0),
                    covered=sum(node.get('stock', {}).values()), limited=node.get('limited', False))
    def walk(node):
        dependencies = [walk(child) for child in node['children']]
        resource = view(node)
        if resource['reserve']:
            key = (tuple(node['options']), False)
            row = reserves.setdefault(key, dict(resource))
            row['n'] = max(row['n'], resource['n'])
            row['missing'] = max(row['missing'], resource['missing'])
        if not node.get('recipe'):
            resource['n'] -= node.get('earlier', 0)
            if resource['n'] <= 0:
                sources = {producers[c] for c in node.get('selected', {}) if c in producers}
                return next(iter(sources)) if len(sources) == 1 else None
            key = (tuple(node['options']), bool(node.get('tool')))
            row = (reserves if resource['reserve'] else leaves).setdefault(key, dict(resource, n=0, missing=0))
            for field in ('n', 'missing'):
                row[field] = max(row[field], resource[field]) if row['tool'] or row['reserve'] else row[field] + resource[field]
            return None
        recipe = node['recipe']
        kind = workgraph.kind(recipe)
        number = len(steps) + 1
        needs = []
        for child, source in zip(node['children'], dependencies):
            needs.append(dict(view(child), source=source))
        steps.append(dict(number=number, kind=kind, label=KINDS.get(kind, kind), output=item(recipe['output']),
                          unit=mechanical_orders.unit(recipe['output']), n=node['make'], produced=node['batches'] * recipe['quantity'], batches=node['batches'],
                          needs=needs, hours=recipe.get('hours', 0), cycles=heat['cycles'] if heat and kind == 'heat' else 0))
        producers[recipe['output']] = number
        return number
    for node in plan['tree']:
        walk(node)
    return dict(steps=steps, resources=list(leaves.values()), reserves=list(reserves.values()),
                incomplete=any(n.get('limited') for n in list(leaves.values())+list(reserves.values())),
                missing=any(q['missing'] for q in list(leaves.values())+list(reserves.values())))


def preview(data, args, players=(), now=None):
    now = time.time() if now is None else now
    bot = int(args.get('bot') or 0)
    entry = next((b for b in mechanical_orders.entries(data) if b['id'] == bot and not b.get('removing')), None)
    if not entry:
        raise ValueError('Выберите исполнителя, чтобы учесть его сумку и склады поселения.')
    raw = args.get('n', 1)
    if isinstance(raw, bool) or not str(raw).isdigit() or not 1 <= int(raw) <= 256:
        raise ValueError('Количество — целое число от 1 до 256.')
    n, item = int(raw), str(args.get('item', ''))
    book = recipebook.load(data)
    if item not in book.outputs:
        raise ValueError('Выберите изделие из каталога.')
    heat = heat_orders.configure(data, item, args.get('heat'), args.get('cycles', 1))
    state = ctl.read_json(str(Path(data) / entry['state'])) or {}
    age = max(0, now - float(state.get('ts') or 0))
    fresh = age <= 120 and bool(state.get('bot'))
    inv = runtime.inventory(state) if fresh else {}
    rows = runtime.stores(data, bot, now)
    area = workprocess.area_of(data, bot)
    barrels = [b for b in workprocess.barrels(data, area) if now - b['seen'] <= 120]
    objects, seen = workprocess.objects(data, area)
    objects = [o for o in objects if now - o['seen'] <= 120]
    extra = [dict(code=c, n=1) for c in workprocess.placed(objects)] + workprocess.stored_liquids(objects)
    recipes, goal, aliases = thermal(book.recipes, item, heat, inv, state if fresh else {})
    avoided = workprocess.unavailable_recipes(recipes, objects)
    planner = workgraph.Planner(recipes, inv, rows, avoided=avoided, barrels=barrels, extra=extra, trace=True)
    available = dict(planner.actual)
    # Count only observed liquid here (the planning algorithm also assumes a water source).
    available['waterportion'] = sum(b['litres'] for b in barrels if b['liquid'] == 'waterportion' and not b['sealed'])
    current = planner.solve(goal, n)
    theory = theoretical_plan(book, recipes, goal, n, heat)
    warnings = []
    if mechanical_orders.unit(item) == 'л':
        warnings.append('Количество жидкости указано в литрах. Нужна подходящая посуда; при выдаче посуда передаётся получателю. Производство может дать больше заказанного объёма — остаток остаётся у исполнителя.')
    if not fresh:
        warnings.append('Нет свежего снимка сумки исполнителя: её содержимое не включено в доступные запасы.')
    if not rows:
        warnings.append('Нет доступных складов со свежей переписью. Это не означает, что все склады пусты.')
    if any(a['recipe'].get('kind') in workprocess.lacking(objects) for a in current['actions']):
        warnings.append('В свежей переписи не найдены все нужные станки. Исполнение может ждать осмотра или подготовки места.')
    if heat:
        warnings.append('Закалка рассчитана для новых вещей; начатая обработка может стоить меньше. Качество складских вещей ещё не проверено. Риск 15% — рекомендация: прямой заказ продолжает заданные циклы. Вещь может расколоться; после раскола заказ ждёт проверки.')
    stations = {}
    for action in current['actions']:
        for station in workprocess.station_requirements(workgraph.kind(action['recipe']), objects):
            previous = stations.get(station['code'])
            if previous is None or not station['available']:
                stations[station['code']] = station
    if any(not s['available'] for s in stations.values()):
        warnings.append('Для выполнения нужны рабочие места: ' + ', '.join(s['name'] + (' (занят)' if s['present'] else ' (не найден в свежем осмотре)') for s in stations.values() if not s['available']) + '. Заказ можно добавить в очередь; он дождётся оборудования.')
    operational = []
    current_kinds = {workgraph.kind(a['recipe']) for a in current['actions']}
    all_kinds = current_kinds | {workgraph.kind(a['recipe']) for a in theory['actions']}
    hot_work = bool(all_kinds & {'smith', 'heat'})
    if hot_work:
        groups = [('Топливо для нагрева', FUEL, 4, False),
                  ('Клещи', [c for c in book.names if c.startswith('tongs-') or c == 'tongs'], 1, True),
                  ('Розжиг', ['firestarter', 'torch-basic-lit'], 1, True)]
        if 'smith' in all_kinds:
            groups.append(('Молот', [c for c in book.names if c.startswith('hammer-')], 1, True))
        for title, codes, amount, tool in groups:
            codes = sorted(codes, key=lambda c: (-available.get(c, 0), c))
            operational.append(dict(title=title, items=[dict(code=c, name=book.names.get(c, c), have=available.get(c, 0), bag=inv.get(c, 0)) for c in codes],
                                    n=amount, have=sum(available.get(c, 0) for c in codes), bag=sum(inv.get(c, 0) for c in codes), tool=tool,
                                    current=('smith' in current_kinds if title == 'Молот' else bool(current_kinds & {'smith', 'heat'}))))
    recipient = next((r['name'] for r in mechanical_orders.recipients(data, players)
                      if r['key'] == args.get('recipient') and r['key'] != 'bot:' + str(bot)), None)
    return dict(ok=True, item=dict(code=item, name=book.names.get(item, item)), unit=mechanical_orders.unit(item), n=n, worker=entry['name'],
                recipient=recipient, heat=heat and dict(mode=heat['mode'], cycles=heat['cycles']),
                current=render_plan(current, book, available, inv, aliases, heat),
                theory=render_plan(theory, book, available, inv, aliases, heat, theoretical=True),
                operational=operational, stations=list(stations.values()), warnings=warnings, at=now,
                stocks=dict(containers=len(rows), bagFresh=fresh, maxAge=120))
