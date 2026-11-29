"""Wood processing from village targets and requests, using real grid recipes.

Exact output codes are the public interface: village target plank-pine 24.
The game performs the recipe, consumes ingredients and wears the tools.
"""
import math
import re
import time


RECIPES = (
    (r"plank-([a-z]+)", "log-placed-%s-ud", 1, 12, ("saw",)),
    (r"debarkedlog-([a-z]+)-ud", "log-placed-%s-ud", 1, 1, ("axe", "hammer")),
    (r"logquad-placed-([a-z]+)-ud", "log-placed-%s-ud", 6, 6, ("axe",)),
    (r"logquad-debarked-([a-z]+)-ud", "debarkedlog-%s-ud", 6, 6, ("axe",)),
    (r"logquad-barkedcorner-([a-z]+)-north", "logquad-placed-%s-ud", 3, 3, ("axe",)),
    (r"logquad-debarkedcorner-([a-z]+)-north", "logquad-debarked-%s-ud", 3, 3, ("axe",)),
)


def recipe(code):
    for rx, source, take, give, tools in RECIPES:
        match = re.fullmatch(rx, code)
        if match:
            return source % match[1], take, give, tools, match[1]
    return None


def exact(code):
    return "^" + re.escape(code) + "$"


def make(ctx, rt, code, quantity, depth=0):
    """Prepare the next unmet prerequisite only; every completion replans from inventory."""
    import routine as r
    import woodcutter as w
    spec = recipe(code)
    if not spec or depth > 3 or quantity <= 0:
        return None
    source, take, give, tools, wood = spec
    if ctx.used() >= 16:
        return None                  # do not turn a full bag into dropped products and a craft loop
    for tool in tools:
        if ctx.has(tool):
            continue
        found = w.take_local(ctx, tool + "-", 1)
        if found:
            return found
        key = "timber-tool-" + tool
        if rt.flag(key, 0) > time.time():
            return None

        def request(c):
            rt.set_flag(key, time.time() + 3600)
            rt.ask(None, "Для заказа %s нужен %s. Проверь уже принятые заказы мастера; договорись об инструменте "
                   "или обмене с соседом. Новую просьбу о том же инструменте не дублируй." % (code, tool))

        return r.Deed(key, "договориться об инструменте для обработки дерева: " + tool, fn=request)
    batches = max(1, math.ceil(min(quantity, 24) / give))
    needed = batches * take
    held = ctx.count(exact(source))
    if held < needed:
        fetch = w.take_local(ctx, "=" + source, needed - held)
        if fetch:
            return fetch
        if recipe(source):
            return make(ctx, rt, source, needed - held, depth + 1)
        return w.fell(ctx, rt, wood)
    return r.Deed("timber-make-" + code, "обработать древесину: " + code,
                  ["craft", "what=" + code, "n=%d" % (batches * give)],
                  ok=r"crafted [1-9]\d* " + re.escape(code) + r"(?:;|$)",
                  done=lambda state, c, msg: w.remember(state, "made-" + code, msg))


def _plan(ctx, rt):
    """Requests take priority, then chosen stock levels; do not invent permanent demand."""
    import routine as r
    import woodcutter as w
    requests = {}
    for want in ctx.view.get("wants") or []:
        code = want.get("item", "")
        if recipe(code) and int(want.get("for", 0)) != ctx.id:
            requests[code] = requests.get(code, 0) + max(0, int(want.get("n", 0)))
    codes = list(requests)
    codes += [code for code in ctx.view.get("targets") or {} if recipe(code) and code not in codes]
    for stack in ctx.body().get("bag") or []:
        code = stack.get("code", "")
        if recipe(code) and code not in codes:
            codes.append(code)
    quantities = {code: (ctx.count(exact(code)), r.stored(ctx, exact(code))) for code in codes}
    reserves = {}
    for code in codes:
        held, stock = quantities[code]
        if stock is None:
            continue
        deficit = max(0, w.target(ctx, code, 0) + requests.get(code, 0) - held - stock)
        parent = recipe(code)
        while deficit > 0 and parent and recipe(parent[0]):
            source, take, give, _, _ = parent
            needed = math.ceil(min(deficit, 24) / give) * take
            reserves[source] = reserves.get(source, 0) + needed
            deficit = max(0, needed - ctx.count(exact(source)) - (r.stored(ctx, exact(source)) or 0))
            parent = recipe(source)
    for code in codes:
        held, stock = quantities[code]
        if stock is None:
            continue                 # unknown stock is not proof of a shortage
        requested = requests.get(code, 0)
        goal = w.target(ctx, code, 0)
        if held < requested and stock:
            deed = w.take_local(ctx, "=" + code, min(requested - held, 32))
            if deed:
                yield deed
                continue
        keep = requested + reserves.get(code, 0)
        if held > keep:
            # Deliver a recipe's unavoidable extra output once instead of keeping it forever.
            yield w.deposit(ctx, code, held - keep, "timber-" + code)
            continue
        deficit = goal + requested - stock - held
        if deficit > 0:
            deed = make(ctx, rt, code, deficit)
            if deed:
                yield deed


def plan(ctx, rt):
    """Wait for fresh sensors after a transfer/craft before accounting for its result."""
    after = rt.flag("timber-observed-after", 0)
    if after:
        import stocks
        census = stocks.census(ctx.data) or {}
        if ctx.state().get("ts", 0) < after or census.get("ts", 0) < after:
            if time.time() - after < 90:
                import routine as r
                # Do not start a 90m forest trip while a just-finished batch awaits
                # the next minute's census. This wait has no completion receipt.
                yield r.Deed("timber-settle", "убрать инструмент после обработки дерева",
                             ["wait", "sec=5"], quiet=True)
            return
    for deed in _plan(ctx, rt):
        if deed.argv:
            def observed(state, c, msg, previous=deed.done):
                state.set_flag("timber-observed-after", time.time())
                if previous:
                    previous(state, c, msg)
            deed.done = observed
        yield deed
