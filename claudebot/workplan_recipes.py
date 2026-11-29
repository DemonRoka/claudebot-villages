"""Adapters describe real inputs and observable outputs; engine has no professions."""
import math
import re


def need(item, n=1, **kw):
    return dict(item=item, n=int(n), **kw)


def production(label, order, output, target, needs=(), tools=(), resume=False, per=1):
    return dict(label=label, order=order, proof=dict(kind='inventory', item=output, target=int(target)),
                needs=list(needs), tools=list(tools), resume=bool(resume), per=int(per))


def visit(name, label):
    return dict(label=label, order=dict(do='workplace', workplace=name), proof=dict(kind='visit', name=name), resume=True)


def delivery(item, n, pos):
    return dict(label='сдать %s ×%s' % (item, n), order=dict(do='store', what=item, n=int(n), pos=pos),
                proof=dict(kind='delivery', item=item, target=int(n), pos=pos), needs=[need(item, n)], resume=False)


def bread(n, grain='spelt', count=lambda _: 0, destination=None, quern=None, oven=None):
    if not re.fullmatch(r'[a-z]+', grain) or not 1 <= int(n) <= 32:
        raise ValueError('Хлеб: 1–32 штуки и вид зерна, например spelt или rye.')
    n = int(n)
    g, f, d, b = ('grain-' + grain, 'flour-' + grain, 'dough-' + grain, 'bread-' + grain + '-perfect')
    to_bake = max(0, n - count(b))
    to_mix = max(0, to_bake - count(d))
    to_grind = max(0, to_mix - count(f))
    steps = []
    if to_bake:
        supplies = [need('firewood', 5 * math.ceil(to_bake / 4)), need('firestarter')]
        if to_mix:
            supplies.append(need('bucket'))
        if to_grind:
            supplies.append(need(g, to_grind))
        steps.append(dict(label='подготовить сырьё, топливо и инструмент', proof=dict(kind='supplies'), needs=supplies))
        if to_grind:
            steps.append(visit('дело-помол', 'найти и проверить жернов'))
        steps.append(visit('дело-печь', 'найти и проверить печь'))
        if to_grind:
            order = dict(do='grind', what=g, resume=True, workplace='дело-помол')
            if quern:
                order['quern'] = quern
            steps.append(production('смолоть зерно', order, f, to_mix, [need(g, 1, per=True)], resume=True))
        if to_mix:
            steps.append(production('замесить тесто', dict(do='dough', what=f), d, to_bake,
                                    [need(f, 1, per=True)], ['bucket'], resume=True))
        order = dict(do='bake', what=d, resume=True, workplace='дело-печь')
        if oven:
            order['oven'] = oven
        steps.append(production('испечь хлеб', order, b, n, [need(d, 1, per=True), need('firewood', 5, onStart=True)],
                                ['firestarter'], resume=True))
    if destination:
        steps.append(delivery(b, n, destination))
    if not steps:
        steps.append(dict(label='проверить готовый хлеб', proof=dict(kind='inventory', item=b, target=n)))
    return steps


def grind(n, grain='spelt', count=lambda _: 0, quern=None):
    if not re.fullmatch(r'[a-z]+', grain) or not 1 <= int(n) <= 64:
        raise ValueError('Помол: 1–64 штуки и вид зерна.')
    order = dict(do='grind', what='grain-' + grain, resume=True)
    if quern:
        order['quern'] = quern
    return [production('смолоть зерно', order, 'flour-' + grain, int(n),
                       [need('grain-' + grain, 1, per=True)], resume=True)]


def make_missing(item, n, count):
    # Known grid recipe: one dry grass and two sticks. Other recipes are not guessed.
    if item == 'firestarter' and count('stick') >= 2 and count('drygrass') >= 1:
        return dict(do='craft', what='firestarter', n=n)
    return None


def custom(label, verb, output, n, args, needs=(), tools=(), per=1):
    if not verb or verb.startswith('debug') or verb in {'seq', 'tp', 'place', 'create', 'remove', 'raw', 'stop'}:
        raise ValueError('Нужен одиночный рабочий приказ, без административных действий.')
    if not output or not 1 <= int(n) <= 1024 or not 1 <= int(per) <= 64:
        raise ValueError('Укажи получим=код, n=1..1024, выход=1..64 за одно действие.')
    # Arbitrary actions get verification but no inferred retry safety.
    return production(label, dict(args, do=verb), output, n, needs, tools, resume=False, per=per)
