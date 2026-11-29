"""Remember failed sources by actual contents, with a bounded reconsideration delay."""
import copy
import time


def failed(plan, job, end, rows, inventory=None):
    if not end or end.get('state') != 'failed':
        return
    order = job['order']
    if order.get('workRecipe') and inventory is not None:
        code = job['proof'].get('item', '').lstrip('=')
        if inventory.get(code, 0) <= job['proof'].get('beforeOutput', -1):
            plan.setdefault('failedRecipes', {})[order['workRecipe']] = dict(
                inventory=inventory, until=time.time()+180, why=end.get('msg', 'рецепт не выполнен'))
        return
    if order.get('do') != 'take':
        return
    row = next((r for r in rows if r['pos'] == order.get('pos')), None)
    if row:
        key = str(order['pos']) + ':' + order['what']
        memory = plan.setdefault('failedSources', {})
        memory[key] = dict(pos=order['pos'], item=order['what'], contents=row.get('items'),
                           until=time.time()+180, why=end.get('msg', 'источник недоступен'))
        if len(memory) > 24:
            del memory[min(memory, key=lambda k: memory[k]['until'])]


def usable(plan, rows):
    result = copy.deepcopy(rows)
    for failure in (plan.get('failedSources') or {}).values():
        for row in result:
            if row['pos'] == failure['pos'] and time.time() < failure['until'] and row.get('items') == failure['contents']:
                for code in list(row['items']):
                    if code.split(':')[-1] == failure['item']:
                        row['items'][code] = 0
    return result


def avoided_recipes(plan, inventory):
    return sorted(key for key, failure in (plan.get('failedRecipes') or {}).items()
                  if time.time() < failure['until'] and inventory == failure['inventory'])
