"""Food available to an ordinary village supper after explicit trade promises."""
import re
import time


def free_stacks(ctx, pattern):
    import os
    import routine
    import sales
    reserved = dict(sales.required(ctx))
    # Food the bot keeps for someone (`keepfood`, claudebots/N/food-reserve.json, FoodReserve.cs) is not the pot's either.
    keep = (routine.ctl.read_json(os.path.join(ctx.data, "claudebots", str(ctx.id), "food-reserve.json")) or {}).get("keep") or {}
    for code, n in keep.items():
        key = routine.norm(str(code).lstrip("="))
        reserved[key] = reserved.get(key, 0) + int(n or 0)
    result = []
    # Protect smaller stacks first, leaving larger ones usable in the pot.
    # The total left after cooking must still cover each promised item code.
    for n, code in sorted((int(n), code) for code, n in ctx.bag() if re.match(pattern, code)):
        key = routine.norm(code)
        keep = min(n, reserved.get(key, 0))
        reserved[key] = reserved.get(key, 0) - keep
        if n > keep:
            result.append((n - keep, code))
    return sorted(result, reverse=True)


def supply(ctx, pattern, amount):
    import routine
    import stocks
    census = stocks.census(ctx.data)
    now = time.time()
    if not census or now - (census.get('ts') or 0) > stocks.STALE:
        return None
    area = 'village-%s' % ctx.vid if ctx.v else 'base'
    choices = {}
    for row in stocks.holdings(ctx.data):
        code = row.get('code') or ''
        if (row.get('kind') == 'store' and row.get('area') == area and re.match(pattern, code)
                and now - (row.get('t') or 0) <= stocks.STALE and row.get('n', 0) > 0):
            choices[code] = max(choices.get(code, 0), row['n'])
    # Prefer enough for the shared meal; among adequate supplies use fresh
    # vegetables before preserved food, keeping the latter for lean days.
    for code in sorted(choices, key=lambda code: (choices[code] < amount, code.startswith('pickled'), -choices[code], code)):
        deed = routine.from_store(ctx, '=' + code, amount)
        if deed:
            return deed
    return None
