"""Native feature availability; Python documentation is not proof of installation."""
IRON = {'bloom', 'bloomery', 'autohammer', 'helve'}


def supported(name, snapshot):
    return name not in IRON or (snapshot or {}).get('ironworks') == 1


def unavailable(name, snapshot):
    if not supported(name, snapshot):
        return 'Сыродутная печь и автомолот недоступны: сервер ещё не подтвердил ironworks=1. Не запускай и не обещай эту работу; требуется установка серверного умения.'
    return None


def order_requires_iron(order):
    return order.get('do') in IRON or any(order_requires_iron(s) for s in order.get('steps',[]) if isinstance(s,dict))


def orders(text, snapshot):
    if supported('bloom', snapshot):
        return text
    return text.replace('; bloomery action=build|start|status|take pos=; helve action=build|install|status|clutch|work pos=', '')


def iron_instructions(snapshot):
    if not supported('bloom', snapshot):
        return unavailable('bloom', snapshot)
    return ('Железо: bloom action=status pos=x,y,z проверяет существующую сыродутную печь; '
            'bloom action=take pos=... разбирает закончившую печь и собирает крицу с кирпичами. '
            'Горящую печь не разбирай. Кирпич сохраняй отдельно. Крицу в слиток куёшь руками сам, как игрок, '
            'без автомолота: bloom forge n=3 — кузня деревни (горн с мехами, бронзовая наковальня) находится сама, '
            'клещи, молоток и уголь — из сумки или со складов, слитки — на склад; «не умею» не говори. '
            'Быстрее — autohammer pos=основание forge=горн (сначала status: наковальня, молот, топливо, привод). '
            'Одна крица даёт один слиток; итог подтверждается событием ingot-iron и инвентарём. '
            'help железо / help autohammer — подробности. Не прерывай работу новым приказом.')
