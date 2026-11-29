"""A readable work-order interface, shared by all professions."""
import os
import time

import handles
from handles import handle
import workplans
import workplan_recipes as recipes
import workplan_runtime as runtime
import workplaces


def _chain_known(data, bot):
    """«дело цепочка» for the agent: the kept summary was counted by the body's census (it stays for the panel), so the
    chain is counted again — inside the agent's question that is by what the resident knows (storeask.answering)."""
    import stocks
    import workplans
    plan = workplans.read(data, bot)
    kept = plan.get('graphSummary')
    goal = plan.get('goal') or {}
    if not kept or not stocks.scope_key():
        return kept
    try:
        import recipebook
        import workgraph
        import workstock
        book = recipebook.load(data)
        inv = runtime.inventory(handles.ctl.read_json(handles.ctl.bot_path('state')) or {})
        rows = workstock.available(data, runtime.stores(data, bot, time.time()) or [])
        result = workgraph.Planner(book.recipes, inv, rows, world=workgraph.leaf_costs(data, bot)).solve(
            goal['item'], int(goal.get('n') or 1))
        return workgraph.describe(result, label=book.label)
    except Exception:      # noqa: BLE001 — not counted: the goal alone, not the census's chain
        return 'Цель: %s ×%s; цепочку сейчас не сосчитать.' % (goal.get('item'), goal.get('n'))


def stores_now(data, bot, wait=15.0):
    """The stores the planner may count for this bot. Right after the server starts the census still holds its look from
    before the stop (19.10 15:10: the new server's first look saw no store, its chunks not loaded yet; Михаил's
    «дело расчёт what=trunk-east n=4» then counted none of the 98 maple planks in the base's store and planned purpleheart
    logs and a copper saw): then a fresh look is asked for and waited for. Only the file's time is watched meanwhile — the
    mod cannot replace stores.json while someone has it open (19.10 15:13 «cannot write stores.json: Access to the path
    is denied»). None when no fresh look of a place that has stores came."""
    rows = runtime.stores(data, bot, time.time())
    if rows or not runtime.census_stale(data, bot, time.time()):
        return rows                      # counted, or no stores there, or a fresh look that found none
    path = os.path.join(data, 'claudebots', 'stores.json')
    try:
        before = os.path.getmtime(path)
        with open(os.path.join(data, 'claudebots', 'census-now'), 'w', encoding='utf-8') as f:
            f.write(str(time.time()))
    except OSError:
        return None
    end = time.time() + wait
    while time.time() < end:
        time.sleep(1.0)
        try:
            changed = os.path.getmtime(path)
        except OSError:
            continue
        if changed > before:
            before = changed
            # The first look comes at once, a second one when the places' chunks have loaded.
            rows = runtime.stores(data, bot, time.time())
            if rows:
                return rows
    return None


def stale_text(data, bot):
    import stocks
    area = stocks.area_key(data, bot)
    region = next((a for a in stocks.census(data).get('areas') or [] if a.get('key') == area), None) or {}
    age = int((time.time() - (region.get('t') or 0)) // 60)
    return ('Перепись складов (%s) старая — %d мин: сервер, похоже, только что запущен, склады ещё не осмотрены. '
            'Без них расчёт не знает, что есть. Повтори через минуту.' % (region.get('name') or area, age))


@handle('рецепт', '<название по-русски или код> [n=N]',
        'найти рецепт по русскому названию: материалы, инструмент и выход; без запуска работы',
        aliases=('рецепты', 'recipe', 'recipes'), help='''Сначала ищи рецепт здесь, если не знаешь, из чего сделать вещь.
  рецепт гнездо
  рецепт дубовые доски n=12
  рецепт what="медная пила"
  рецепт henbox n=2
Названия берутся из русской локализации установленной игры, рецепты — из каталога сервера.
Если вариантов несколько, уточни материал или скопируй точный код из ответа.
Это справка по сеточному крафту, доступная любой роли даже во время работы.
Для плавки, ковки, обжига и других процессов используй соответствующее умение.''')
def h_recipe(words, kv):
    import recipebook
    query = kv.get('what') or ' '.join(map(str, words))
    try:
        book = recipebook.load(handles.data())
        text = book.describe(query, int(kv.get('n', 1)))
    except (ValueError, TypeError) as exc:
        raise handles.Fail(str(exc)) from exc
    try:
        code = book.resolve(query)
    except (ValueError, TypeError):
        return text                     # several things fit: the choices only
    extra = []
    try:
        extra = _at_hand(book, code) + _quench_hint(code)
    except Exception:      # noqa: BLE001 — the recipe itself stands without these lines
        pass
    far = _far(book, code, int(kv.get('n', 1)))
    return '\n'.join(([far + '.'] if far else []) + [text] + extra)


def _far(book, code, n=1):
    """The chain to code out of reach now, from its root (workgraph_runtime.far_words, e15), or ''."""
    try:
        import workgraph
        import workgraph_runtime
        data, bot = handles.data(), int(handles.me()['id'])
        state = handles.ctl.read_json(handles.ctl.bot_path('state')) or {}
        # (the census as it is, reservations aside: workstock.available takes a lock file, a fresh look writes
        # census-now — and the verdict hangs on the anvil's copper, not on a store's few)
        rows = runtime.stores(data, bot, time.time()) or []
        inv = runtime.inventory(state)
        result = workgraph.Planner(book.recipes, inv, rows, world=workgraph.leaf_costs(data, bot)).solve(code, n)
        return workgraph_runtime.reach_note(data, bot, result, book.recipes, inv, rows, item=code, label=book.label)
    except Exception:      # noqa: BLE001 — the recipe without it
        return ''


def _at_hand(book, code):
    """What of the recipe's materials the bot has in the bag and its place's stores — before it tells a player «нет»
    (18.10 e259: Михаил said «ни кожи, ни такой доски в сумке нет» for small bellows, while 26 leather and 130 maple
    planks lay in the base's chests; the player had to tell him to look)."""
    import stocks
    import workprocess
    bot = handles.me()['id']
    area = workprocess.area_of(handles.data(), bot)
    needs, seen = [], set()
    for recipe in book.merged(book.outputs.get(code, []))[:3]:
        for need in recipe.get('needs') or []:
            key = tuple(need.get('options') or [])
            if key and key not in seen and not need.get('tool'):
                seen.add(key)
                needs.append(key)
    if not needs:
        return []
    bag, stores = {}, {}
    for h in stocks.holdings(handles.data()):
        c, n = h.get('code'), int(h.get('n') or 0)
        if h.get('kind') == 'bot' and str(h.get('bot')) == str(bot):
            bag[c] = bag.get(c, 0) + n
        elif h.get('kind') == 'store' and h.get('area') == area and n > 0:
            stores.setdefault(c, []).append((n, h.get('where') or ''))
    rows = []
    for opts in needs[:6]:
        b = sum(bag.get(c, 0) for c in opts)
        found = sorted(((sum(n for n, _ in stores[c]), c, max(stores[c])[1]) for c in opts if c in stores), reverse=True)
        s = sum(n for n, _, _ in found)
        where = ', '.join('%s ×%d (%s)' % (c, n, w) for n, c, w in found[:2])
        name = book.label(opts[0]) + (' или другой из %d видов' % len(opts) if len(opts) > 1 else '')
        rows.append('%s — в сумке %d, на складах %d%s' % (name, b, s, ': ' + where if where else ''))
    return ['Есть сейчас (%s): ' % ('база' if area == 'base' else 'деревня') + '; '.join(rows)
            + '. Нет в сумке — возьми со склада (take what=… pos=…), не проси у игрока то, что лежит.']


def _quench_hint(code):
    """A tool of iron or steel hardened: on its head before the haft (17.10 e193: Михаил forged 4 axes «закалка 4» by
    smith and craft, and told the player he found no way to quench them)."""
    import errands
    word = next((w for w, t in errands.TOOLS.items() if code.startswith(t[0])), None)
    metal = code.rsplit('-', 1)[-1]
    if not word or metal not in errands.FERROUS:
        return []
    return ['Закалка (если просят закалённый): закаливают головку до насадки, готовый инструмент — нет. Поручи коду: '
            'ковать %s N %s закалка K [на прочность|на эффективность] [для Имя] — сам скуёт головку, закалит с отпусками '
            'и насадит на палку.' % (word, errands.METAL_RU.get(metal, metal))]


def needs(text):
    out = []
    for part in str(text or '').split(','):
        if not part:
            continue
        item, _, n = part.partition(':')
        if not item or not n.isdigit() or not 1 <= int(n) <= 1024:
            raise ValueError('Нужно: код:количество,код:количество. Код без game:.')
        out.append(recipes.need(item, int(n)))
    return out


@handle('дело', '[цель|расчёт what=код n=N|цепочка|хлеб N|помол N|новое имя|шаг ...|пуск|стоп|отчёт|пауза|продолжить|отмена]',
        'общее дело с подготовкой ресурсов, этапами, продолжением и проверкой результата',
        aliases=('workorder',), help='''Дело доступно любой роли. Один активный процесс на жителя.
  дело расчёт what=chest-east n=1     показать цепочку без запуска
  дело расчёт гнездо n=1             можно русским названием; выбор — через «рецепт»
  дело цель what="дубовые доски" n=12  названия с пробелами в кавычках
  дело цель what=chest-east n=1 [склад=x,y,z]  самостоятельно подготовить и изготовить
  дело цепочка                 показать последнюю рассчитанную цепочку
  дело хлеб 4 зерно=spelt склад=x,y,z [quern=x,y,z oven=x,y,z]
  дело помол 8 зерно=rye [quern=x,y,z]
  дело                         этап, что уже проверено и чего не хватает
  дело стоп                    прервать текущий приказ, сохранить этап и мини-отчёт
  дело отчёт                   прочитать сохранённый этап и оставшуюся работу
  дело пауза                   закончить текущий шаг, не начинать следующий
  дело продолжить              снять паузу, ещё раз проверить изменившиеся условия
  дело отмена                  завершить текущий приказ, отменить следующие этапы
Произвольный процесс собирается до запуска; все этапы требуют наблюдаемого результата:
  дело новое запас досок
  дело шаг распил действие=craft what=plank-oak получим=plank-oak n=12 нужно=log-placed-oak-ud:1 инструмент=saw
  дело сдать получим=plank-oak n=12 склад=x,y,z
  дело прийти pos=x,y,z         этап пути: результат — фактическое прибытие
  дело пуск
«выход» — результат одного действия; n — нужный запас в сумке, уже имеющееся учитывается.
«нужно» — запас перед этапом, «инструмент» — виды через запятую. Остальные параметры передаются умению.
Склад — именно проверенный контейнер, не центр склада. Без склад= результат остаётся в сумке.
Бот ищет ресурсы в свежей переписи своего поселения, подбирает видимое рядом,
может собрать огниво из 2 палок и 1 сухой травы, иначе оставляет просьбу жителям.
Хлеб: подготовка, проверка рабочих мест, помол, замес с водой, выпечка, сдача.
Помол/выпечка продолжаются с остатком на прежнем рабочем месте после установки поддержки в моде.
Неизвестный итог произвольного действия требует осмотра; «продолжить» не отменяет эту защиту.
Пауза распорядка/выключенное тело сохраняются; срочные нужды и прямые приказы игрока приоритетнее.''')
def h_workorder(words, kv):
    data, entry = handles.data(), handles.me()
    bot = int(entry['id'])
    action = str(words[0]).lower() if words else ''
    try:
        if not action:
            return workplans.brief(data, bot) or 'Дел пока нет: дело хлеб N или дело новое <имя>.'
        if action in ('список', 'задания'):
            import resident_tasks
            return resident_tasks.describe(data, bot)
        if action == 'засолка':
            import preserving
            state = handles.ctl.read_json(handles.ctl.bot_path('state')) or {}
            if not workplaces.coord(kv.get('бочка')):
                raise ValueError('дело засолка what=vegetable-turnip n=8 бочка=x,y,z')
            preserving.create(data, bot, kv['бочка'], str(kv.get('what','vegetable-turnip')), int(kv.get('n',8)), state)
            return workplans.brief(data,bot)
        if action in ('отчёт', 'отчет'):
            return workplans.report(data, bot)
        controls = {'стоп': 'stop', 'остановить': 'stop', 'пауза': 'pause', 'продолжить': 'resume', 'пуск': 'resume', 'отмена': 'cancel'}
        if action in controls:
            workplans.control(data, bot, controls[action], entry=entry)
            if controls[action] == 'stop':
                return workplans.report(data, bot)
        elif action == 'цепочка':
            return _chain_known(data, bot) or 'Цепочка ещё не рассчитана.'
        elif action in ('цель', 'расчёт'):
            import time
            import workgraph
            import workstock
            import recipebook
            if action == 'цель':
                import errandguard          # a goal «от=<игрок>»: only from a line said to this resident (24.11 «Проба»)
                no = errandguard.refusal(data, bot, kv)
                if no:
                    raise ValueError(no)
            state = handles.ctl.read_json(handles.ctl.bot_path('state')) or {}
            if state.get('workRecipeBook') != 1:
                raise ValueError('Нужна установленная поддержка каталога рецептов.')
            book = recipebook.load(data)
            item = book.resolve(kv.get('what') or ' '.join(map(str, words[1:])), allow_code=True)
            n = int(kv.get('n', 1))
            if 'склад' in kv and not workplaces.coord(kv['склад']):
                raise ValueError('склад=x,y,z')
            rows = stores_now(data, bot)
            if rows is None:
                raise ValueError(stale_text(data, bot))
            import workgraph_runtime
            rows = workgraph_runtime.without_goal_at_destination(workstock.available(data, rows), item, kv.get('склад'))
            result = workgraph.Planner(book.recipes, runtime.inventory(state), rows,
                                       world=workgraph.leaf_costs(data, bot)).solve(item, n)
            # Out of reach now (an anvil the place cannot make: e15) — said first, from the root; not begun as a goal
            # (the elder's or one's own wish would hold the village's wants for a whole age).
            far = workgraph_runtime.reach_note(data, bot, result, book.recipes, runtime.inventory(state), rows,
                                               item=item, label=book.label)
            if action == 'расчёт':
                return (far + '.\n' if far else '') + workgraph.describe(result, label=book.label) + \
                    workgraph_runtime.stations_note(data, bot, result, book.recipes, runtime.inventory(state), rows,
                                                    label=book.label)
            if far:
                raise ValueError(far + '. Дело не начато')
            # n is the total the bag should hold, not an increment (e226: «n=2» with 3 resin in the bag was "done" at once)
            if not kv.get('склад'):
                held = runtime.already_held(runtime.quantity(runtime.inventory(state), item), book.label(item), n)
                if held:
                    raise ValueError(held)
            # nest: an open plan that only waits (materials, a station) is set aside and comes back after this one
            workplans.create(data, bot, 'получить %s ×%s' % (item, n),
                [dict(label='рассчитать цепочку', proof=dict(kind='supplies'))], nest=True,
                goal=dict(item=item, n=n, destination=kv.get('склад')), graphSummary=workgraph.describe(result, label=book.label))
        elif action in ('хлеб', 'помол'):
            state = handles.ctl.read_json(handles.ctl.bot_path('state')) or {}
            count = lambda item: runtime.quantity(runtime.inventory(state), item)
            n = int(words[1]) if len(words) > 1 else int(kv.get('n', 4))
            for key in ('склад', 'quern', 'oven'):
                if key in kv and not workplaces.coord(kv[key]):
                    raise ValueError(key + '=x,y,z')
            grain = str(kv.get('зерно', 'spelt'))
            if action == 'хлеб':
                steps = recipes.bread(n, grain, count, kv.get('склад'), kv.get('quern'), kv.get('oven'))
                # Definitions are purpose based; explicit coordinates remain hints.
                for name, field, match in [('дело-помол', 'quern', 'quern'), ('дело-печь', 'oven', 'clayoven|oven')]:
                    if name not in workplaces.definitions(data, bot):
                        workplaces.define(data, bot, name, [dict(key=field, kind='block', match=match)])
                for step in steps:
                    if step.get('proof', {}).get('kind') == 'visit':
                        field = 'quern' if step['proof']['name'] == 'дело-помол' else 'oven'
                        if kv.get(field):
                            step['order'][field] = kv[field]
            else:
                steps = recipes.grind(n, grain, count, kv.get('quern'))
            workplans.create(data, bot, '%s ×%s (%s)' % (action, n, grain), steps)
        elif action == 'новое':
            name = ' '.join(map(str, words[1:]))
            if not name:
                raise ValueError('дело новое <имя>')
            workplans.create(data, bot, name, [dict(label='проверить подготовку', proof=dict(kind='supplies'))], ready=False)
        elif action == 'шаг':
            args = {k: v for k, v in kv.items() if k not in ('действие', 'получим', 'n', 'выход', 'нужно', 'инструмент')}
            step = recipes.custom(' '.join(map(str, words[1:])) or str(kv.get('действие', 'этап')),
                str(kv.get('действие', '')), str(kv.get('получим', '')), int(kv.get('n', 1)), args,
                needs(kv.get('нужно')), str(kv.get('инструмент', '')).split(',') if kv.get('инструмент') else [], int(kv.get('выход', 1)))
            workplans.append(data, bot, step)
        elif action == 'сдать':
            if not workplaces.coord(kv.get('склад')) or not kv.get('получим') or not 1 <= int(kv.get('n', 0)) <= 1024:
                raise ValueError('дело сдать получим=код n=N склад=x,y,z')
            workplans.append(data, bot, recipes.delivery(kv['получим'], kv['n'], kv['склад']))
        elif action == 'прийти':
            if not workplaces.coord(kv.get('pos')):
                raise ValueError('дело прийти pos=x,y,z')
            workplans.append(data, bot, dict(label='дойти до цели', order=dict(do='goto', pos=kv['pos'], near=1),
                proof=dict(kind='position', pos=kv['pos'], radius=1.5), resume=True))
        else:
            raise ValueError('Смотри help дело.')
        return workplans.brief(data, bot)
    except (ValueError, TypeError) as exc:
        raise handles.Fail(str(exc)) from exc
