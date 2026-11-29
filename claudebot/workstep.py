"""The step of a chain through the world: the first ready action as an executable step, the equipment a chain gets itself
(workgraph.step_for, workgraph.equipment_need are the same functions, called by name from the foundation). It sat in
workgraph.py (layer 1 «foundation»); the steps of the other kinds than the grid are workprocess's, which sits above it."""
import math

import workgraph
from workgraph import SUPPLIED_STATIONS  # noqa: F401


def equipment_need(result, inventory, world=None):
    """The first ready action (the urgent ones — a raw hide's way — first) that waits for equipment the chain can get
    itself — a barrel, a quern, a forge, an anvil: its blocked step, urgent or not (workgraph_runtime.supply sets it up or
    makes it, and asks for what it lacks), or None."""
    import workprocess
    for action in result['ready']:
        if workgraph.kind(action['recipe']) == 'grid':
            continue
        step = workprocess.step(action, inventory, world or {})
        if step and not step.get('order') and workgraph.supplied_station(step):
            step['urgent'] = bool(action.get('urgent'))
            return step
    return None


def step_for(result, inventory, destination=None, world=None):
    """An executable independent branch, otherwise an explicit missing leaf. world: the barrels of the place, what this
    plan sealed (pending) and the stores' counts — for the steps of other kinds than the grid (workprocess)."""
    item, n = result['goal']['item'], result['goal']['n']
    if inventory.get(item, 0) >= n:
        if destination:
            import workplan_recipes
            return dict(workplan_recipes.delivery(item, n, destination), goalFinal=True)
        return dict(label='проверить готовую цель', proof=dict(kind='inventory', item='=' + item, target=n), goalFinal=True)
    world = world or {}
    import workprocess
    crush = workprocess.crush_step(result, inventory)
    if crush:
        return crush                    # the ore of the metal in the bag first, all of it (then the smelt counts it all)
    blocked = None
    for action in result['ready']:
        if workgraph.kind(action['recipe']) == 'grid':
            break
        import workprocess
        step = workprocess.step(action, inventory, world)
        if step:
            step['urgent'] = bool(action.get('urgent'))
        if step and step.get('order'):
            return step
        blocked = blocked or step
    else:
        action = None
    if action is None:
        import workprocess
        if workgraph.supplied_station(blocked):
            # A barrel or a quern to be set up (from the stores, or made) comes before waiting for the sealed ones (19.10:
            # the chain waited on its strong tannin while the weak one had no barrel at all).
            return blocked
        wait = workprocess.waiting(world)
        if wait:
            return wait
        if blocked:
            return blocked
    if result['ready'] and action is not None:
        recipe = action['recipe']
        amount = min(64, action['n'])
        needs = [dict(item=workgraph.exact(q['options']), n=q['n']) for q in workgraph.group_needs(recipe, math.ceil(amount / recipe['quantity']))]
        return dict(label='изготовить %s ×%d' % (recipe['output'], amount),
            order=dict(do='craft', what=recipe['output'], workRecipe=recipe['id']),
            proof=dict(kind='inventory', item='=' + recipe['output'], target=inventory.get(recipe['output'], 0) + amount),
            needs=needs, resume=True, per=1, recipe=recipe['id'], graphLeaf=True, urgent=bool(action.get('urgent')))
    # If the goal itself exists in a store it is already covered by virtual stock.
    if not result['actions'] and not result['missing']:
        wanted, amount = '=' + item, n
    elif result['missing']:
        q = result['missing'][0]
        wanted, amount = workgraph.exact(q['options']), q['n'] + sum(inventory.get(c, 0) for c in q['options'])
    else:
        raise ValueError('Цепочка не содержит доступного действия; нужен осмотр запасов.')
    return dict(label='подготовить ' + wanted, proof=dict(kind='inventory', item=wanted, target=amount),
                needs=[dict(item=wanted, n=amount)], graphLeaf=True)
