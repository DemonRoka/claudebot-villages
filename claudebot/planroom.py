"""Room in the bag for a deed («дело»): the plan makes it itself before its next step.

Железный Брод №49 (06.11): Мирослав's «получить anvil-tinbronze» stood «ждёт условий: изготовить firestarter ×1. Нужно
место в сумке для результата» with the bag 19/19 — four flint axes, molds, crucibles — and waited for ever: while a goal
waits, it holds the routine (workplan_runtime.holds) and bot.py holds the agent's own give and putaway back («Тело
выполняет этап общего дела»), so nobody made the room. Before that its takes failed «my bag is full» 20 times in 4 min.

The plan's room, one deed at a time, on the routine's thread (the plan waits while it runs — workplan_runtime.eligible):
1. a second and further tool of a kind (axe, shovel, pickaxe…) over what the deed's steps take — to the store; the stores
   full: to a neighbour near with none of that kind;
2. else the tree «место в сумке» (crafttrees: junk to the store, the surplus, food to a vessel, logs to the stack, firewood
   to the woodpile, ore, ingots and stones to the store's yard, a spare stack to a neighbour) — no deed of it that takes
   away what the deed still needs (workbridge.required).
"""
import json
import math
import re
import threading
import time

import items

TOOLS = items.tool_rx(items.tools("spear", "bow"))
NEAR = 48                   # a neighbour this near takes a second tool
MAX_RUNS = 6                # room deeds for one step with the bag still full: then the plan waits with its words


def kind(code):
    m = TOOLS.match(str(code).split(':')[-1])
    return m.group(1) if m else None


def capacity(state):
    """Places of the bag (the backpack inventory less its 4 slots for bags)."""
    body = state.get('bot') or {}
    return int(((body.get('inv') or {}).get('backpack') or {}).get('size', 20)) - 4


def full(state):
    return len((state.get('bot') or {}).get('bag') or []) >= capacity(state)


def wanted(plan, k):
    """How many tools of kind k the deed's remaining steps take at once (needs/tools naming that kind; at least one)."""
    most = 1
    for s in plan.get('steps', [])[plan.get('index', 0):]:
        for req in list(s.get('needs') or []) + [dict(item=t, n=1) for t in s.get('tools') or []]:
            if any(kind(o.lstrip('=')) == k for o in str(req.get('item', '')).split('|')):
                most = max(most, int(math.ceil(float(req.get('n') or 1))))
    return most


def doubles(plan, state):
    """[(code, k)] of the bag over what the deed takes of each kind of tool: the second and further — of the code there
    are most of first (four flint axes: three go)."""
    import workplan_runtime as rt
    bag = {}
    for row in (state.get('bot') or {}).get('bag') or []:
        c = str(row.get('code') or '').split(':')[-1]
        if kind(c) and not row.get('rotten'):
            bag[c] = bag.get(c, 0) + int(row.get('n', 1))
    if not bag:
        return []
    have = rt.inventory(state)                  # (a tool in hand counts as the one kept)
    out = []
    for k in sorted({kind(c) for c in bag}):
        extra = sum(n for c, n in have.items() if kind(c) == k) - wanted(plan, k)
        for c in sorted((c for c in bag if kind(c) == k), key=lambda c: (-bag[c], c)):
            if extra <= 0:
                break
            give = min(extra, bag[c])
            out.append((c, give))
            extra -= give
    return out


def _stores_shut(ctx):
    try:
        import prospector
        return prospector.stores_shut(ctx)
    except Exception:      # noqa: BLE001
        return False


def _neighbour_without(ctx, k):
    me = ctx.pos()
    if not me:
        return None
    best = None
    for r in ctx.residents():
        if r == ctx.id:
            continue
        try:
            p = ctx.pos(r)
            free = 16 - ctx.used(r)
            has = ctx.count(r'^%s-' % re.escape(k), r)
        except Exception:      # noqa: BLE001
            continue
        if not p or free < 1 or has:
            continue
        d = math.dist([p[0], p[-1]], [me[0], me[-1]])
        if d <= NEAR and (best is None or d < best[0]):
            best = (d, r)
    return best and best[1]


def double_deed(ctx, plan, state):
    import routine
    now = time.time()
    for code, k in doubles(plan, state):
        if not _stores_shut(ctx):
            key = 'plan-room-store-' + code
            if ctx.rt.st.get('aside', {}).get(key, 0) <= now:
                return routine.Deed(key, 'место в сумке под дело: лишние %s ×%d — на склад' % (code, k),
                                    ['putaway', code, 'n=%d' % k], ok=r'put [1-9]')
        who = _neighbour_without(ctx, kind(code))
        if who is not None:
            name = ctx.name(who)
            label = 'место в сумке под дело: %s — соседу %s (у него такого нет, склады полны)' % (code, name)
            steps = [{'do': 'give', 'player': name, 'list': '=%s:1' % code}]     # (exact: e12)
            return routine.Deed('plan-room-give-' + code, label,
                                ['seq', 'steps=' + json.dumps(steps, ensure_ascii=False, separators=(',', ':')),
                                 'label=' + label], ok=r'gave ')
    return None


def plan_keep(plan):
    """Item patterns (workplan_runtime.matches syntax) the plan still takes: the needs, tools and proof item of its remaining
    steps and what its failures fetched (plan['fetch']) — an unload of the bag keeps all of them."""
    wanted = []
    for s in plan.get('steps', [])[plan.get('index', 0):]:
        wanted += [r.get('item', '') for r in s.get('needs') or []] + list(s.get('tools') or [])
        wanted.append((s.get('proof') or {}).get('item', ''))
    for lst in (plan.get('fetch') or {}).values():
        wanted += [r.get('item', '') for r in lst]
    return [w for w in wanted if w]


def surplus_deed(ctx, plan, state, rt):
    """Everything the bag can do without but what the plan still takes (plan_keep) — to the stores, never at the feet:
    bagtidy.unload_deed, the one unload (the routine's own bag tidy shares it; 16.11 «Проба» Ярополк's bag with 48 burned
    shingles while the smelt wanted places for fuel the village's crate held). A Deed, or None."""
    if _stores_shut(ctx):
        return None
    import bagtidy
    return bagtidy.unload_deed(ctx, rt, keep=plan_keep(plan))


def tree_deed(ctx, rt):
    """The first deed of the tree «место в сумке» that takes away nothing the deed still needs."""
    import skilltree
    try:
        import workbridge
        keep = set(workbridge.required(ctx))
    except Exception:      # noqa: BLE001
        keep = set()
    now = time.time()
    for d in skilltree.run(ctx, rt, skilltree.ROOM, 1):
        if d is None or rt.st.get('aside', {}).get(d.key, 0) > now:
            continue
        text = ' '.join(str(a) for a in (d.argv or []))
        if any(re.search(r'(?<![a-z0-9-])%s(?![a-z0-9-])' % re.escape(c), text) for c in keep):
            continue
        return d
    return None


def make(brain, plan, state):
    """Starts one room deed on the routine (True), or False when there is none to make now (the plan waits, its words)."""
    rt = getattr(brain, 'routine', None)
    if rt is None or not hasattr(brain.runner, 'entries') or rt.busy() or rt.st.get('job'):
        return False
    step = plan['steps'][plan['index']] if plan['index'] < len(plan['steps']) else {}
    runs = plan.get('roomRuns') or [None, 0]
    count = runs[1] + 1 if runs[0] == step.get('label') else 1
    if count > MAX_RUNS:
        return False
    import workplans
    try:
        import routine
        ctx = routine.Ctx(brain.runner.data, brain.id, brain.runner.entries)
        ctx.rt = rt
        deed = double_deed(ctx, plan, state) or tree_deed(ctx, rt) or surplus_deed(ctx, plan, state, rt)
    except Exception as ex:      # noqa: BLE001 — the room's look broken (a half-written board): the plan waits as before
        workplans.note(plan, 'место в сумке: ошибка %s: %s' % (type(ex).__name__, str(ex)[:120]))
        return False
    if deed is None:
        return False
    plan['roomRuns'] = [step.get('label'), count]
    workplans.note(plan, deed.label)
    rt.last_ctx = ctx
    rt.st['current'] = {'key': deed.key, 'label': deed.label}
    rt.thread = threading.Thread(target=rt._start, args=(deed, brain), daemon=True)
    rt.thread.start()
    return True
