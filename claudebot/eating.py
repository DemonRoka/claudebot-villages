"""Кто ест за жителя и когда копать корни (правила от 12.11).

1. «Тело не должно есть автоматически. ИИ должен самостоятельно решить, что ему нужно съесть конкретный предмет, или же
   приготовить кашу. Кашу готовить нужно в приоритете.»
   Пока агент жителя на месте, ни тело (мод: HungerTick, ужин перед сном), ни распорядок, ни древо мыслей за него не
   едят и не варят «от голода»: агенту в ходе — голод фактом, что съедобно в сумке, на складах и в погребе, что можно
   сварить (`stew`), и простые команды. Запасной путь (ВЫКЛЮЧЕН по умолчанию, вопрос хозяину): агента нет (лимит Haiku,
   мозг выключен) — автопилот ест сам, как прежде. Включается файлом claudebots/autopilot-eats.json {"on": true}
   (`python claudebot/eating.py on|off|status`).
   Единая правда — файл claudebots/<id>/autoeat: его пишет служба (brains.Runner.sync_eating), читают мод (Hunger.cs,
   Night.cs), распорядок, древо мыслей и ctl.py.

2. «Корни рогоза не копать в целом, или копать в крайнем-крайнем случае: рогоз сам не восстанавливается. Лучше искать
   ягоды, овощи, добывать мясо, ну и огород и погреб.»
   Копка корней (`roots` без tops=true) распорядком — только когда еды деревни меньше ROOTS_DAYS дня на жителя и рядом
   нет другой: ни на складах, ни у соседа, ни спелых ягод в памяти деревни, а сбор вокруг ничего не дал (roots_ok).
"""
import json
import jsonio
import os
import re
import sys
import time

import thresholds

FALLBACK = "autopilot-eats.json"    # claudebots/<это>: {"on": true} — автопилот ест за жителя, пока агента нет
FLAG = "autoeat"                    # claudebots/<id>/<это>: тело и автопилот едят сами сейчас (пишет служба)
SPENT_FOR = 120                     # подписка исчерпана дольше этого (секунд до сброса) — агента нет
AWAY_STATES = ("budget", "login", "no-cli")     # brains.Brain.state: агент не ходит

ROOTS_DAYS = 0.5                    # еды деревни меньше стольких дней на жителя — корни можно копать (крайний случай)
EAT_RX = re.compile(r'"do"\s*:\s*"eat"')


# ---- кто ест ----

def _dir(data):
    return os.path.join(data, "claudebots")


def fallback_on(data):
    """Запасной путь включён: автопилот ест за жителя, у которого нет агента сейчас."""
    return bool(jsonio.read(os.path.join(_dir(data), FALLBACK), {}, kind=dict).get("on"))


def set_fallback(data, on):
    path = os.path.join(_dir(data), FALLBACK)
    jsonio.write(path, {"on": bool(on), "at": round(time.time()), "why": "Запасной путь еды без агента"})


def flag_path(data, bot):
    return os.path.join(_dir(data), str(int(bot)), FLAG)


def autopilot_eats(data, bot):
    """Тело и автопилот едят за жителя сейчас (файл службы claudebots/<id>/autoeat). Нет файла — ест только агент."""
    try:
        return os.path.exists(flag_path(data, bot))
    except (TypeError, ValueError):
        return False


def autopilot_eats_ctx(ctx, rt=None):
    data = getattr(ctx, "data", None) or getattr(rt, "data", None)
    bot = getattr(ctx, "id", None) if getattr(ctx, "id", None) is not None else getattr(rt, "id", None)
    if data is None or bot is None:
        return False
    return autopilot_eats(data, bot)


def agent_feeds(brain, now=None):
    """Агент жителя на месте и выбирает еду сам: мозг «agent», служба не остановлена, не исчерпан лимит подписки или
    бюджет, клиент Claude найден и вошёл. Часовой предел ходов (state «limit», минута) — на месте."""
    if brain is None:
        return False
    now = time.time() if now is None else now
    try:
        if not brain.model_on():
            return False
        if brain._stopped():
            return False
    except Exception:      # noqa: BLE001
        return False
    if getattr(brain, "state", None) in AWAY_STATES:
        return False
    if getattr(brain, "retry_batch", None) and float(getattr(brain, "retry_at", 0) or 0) > now + SPENT_FOR:
        return False
    return True


def sync(data, bots, brains, now=None):
    """Файлы autoeat по всем жителям (bots: id из списка мода; brains: {id: Brain}). Возвращает {id: True|False}."""
    out = {}
    on = fallback_on(data)
    for bid in bots:
        try:
            bid = int(bid)
        except (TypeError, ValueError):
            continue
        want = on and not agent_feeds(brains.get(bid), now)
        path = flag_path(data, bid)
        try:
            has = os.path.exists(path)
            if want and not has:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("the autopilot eats for this resident: its agent is away and %s is on\n" % FALLBACK)
            elif has and not want:
                os.remove(path)
        except OSError:
            pass
        out[bid] = want
    return out


def eats(argv):
    """Дело ест: `eat …` или цепочка `seq` с шагом eat."""
    if not argv:
        return False
    a0 = str(argv[0])
    if a0 == "eat":
        return True
    if a0 == "seq":
        return any(EAT_RX.search(str(a)) for a in argv[1:])
    return False


def order_eats(order):
    """Приказ ctl.py (словарь) ест."""
    if not isinstance(order, dict):
        return False
    if order.get("do") == "eat":
        return True
    if order.get("do") == "seq":
        return bool(EAT_RX.search(json.dumps(order.get("steps") or [], ensure_ascii=False)))
    return False


def digs_roots(argv):
    """Дело копает корни (`roots` без tops=true — верхушки ножом корней не трогают)."""
    if not argv or str(argv[0]) != "roots":
        return False
    return not any(str(a).replace(" ", "") in ("tops=true", "tops=1", "tops=yes") for a in argv[1:])


# ---- корни — крайний случай ----

def _budget_days(ctx):
    try:
        import villagefood
        return float(villagefood.budget(ctx)["days"])
    except Exception:      # noqa: BLE001
        return None


def _stew_veg():
    import lifetree
    return lifetree.STEW_VEG_RX


def roots_why_not(ctx):
    """Почему корни сейчас не копать (строка), или None — можно: крайний случай. Рогоз сам не восстанавливается."""
    import routine as R
    days = _budget_days(ctx)
    if days is None:
        return "запас еды деревни не сосчитан"
    if days >= ROOTS_DAYS:
        return "еды деревни на %.1f дн. на жителя" % days
    try:
        if (R.stored_food(ctx) or 0) > 0:
            return "на складах есть готовая еда"
        raw = R.stored(ctx, R.RAW_MEAT + "|^grain-[a-z]+$|" + _stew_veg())
        if raw:
            return "на складах есть сырое для котелка"
    except Exception:      # noqa: BLE001
        pass
    try:
        import lifetree
        nb = lifetree._neighbour_with_food(ctx)
        if nb:
            return "рядом %s — можно попросить еды" % nb[0]
    except Exception:      # noqa: BLE001
        pass
    try:
        import ripebush
        if ripebush.spots(ctx):
            return "деревня помнит спелые ягоды"
    except Exception:      # noqa: BLE001
        pass
    try:
        import foragespots
        here = ctx.pos()
        c = ctx.center() if hasattr(ctx, "center") else None
        looked = [p for p in (here, c) if p]
        if looked and not any(foragespots.empty(ctx.data, p[0], p[-1]) for p in looked):
            return "сбор вокруг (forage) ещё не пробовали"
    except Exception:      # noqa: BLE001
        pass
    return None


def roots_ok(ctx):
    return roots_why_not(ctx) is None


# ---- распорядок: что дело сейчас не делает ----

def blocked(ctx, rt, d):
    """Почему распорядок не берёт дело сейчас (строка) или None: ест, пока ест агент; копает корни не в крайнем случае."""
    argv = getattr(d, "argv", None)
    if not argv:
        return None
    if eats(argv) and not autopilot_eats_ctx(ctx, rt):
        return "ест агент"
    if digs_roots(argv) and not roots_ok(ctx):
        return "корни — крайний случай"
    return None


# ---- голод фактом для агента ----

HUNGRY = thresholds.SAT_MOD_MEAL_FROM       # 0.45; Hunger.cs MealFrom: прежде тело начинало есть отсюда
FULL = 0.70         # Hunger.cs MealTo
SHOW_BELOW = 0.75   # строка еды в ходе агента — ниже этой сытости
# задача тела сейчас — еда (state.json bot.task «eat r12»…): голод не будит поверх неё (17.11, решение №4: «не спамить»)
FEEDING_RX = re.compile(r"^(eat|stew|meal|getfood|crock|crockget|roast|cook|serve)\b")


def wake_every(share):
    """Как часто будить агента голодом: 10 мин, под четвертью — 4, под десятой — 2."""
    if share < 0.10:
        return 120
    if share < 0.25:
        return 240
    return 600


def _store_food(ctx):
    """{код: сколько} готовой еды и сырого для котелка на складах деревни (перепись), лучшие первыми."""
    import routine as R
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - (c.get("ts") or 0) > stocks.STALE:
            return {}, {}
        area = ("village-%s" % ctx.vid) if getattr(ctx, "v", None) else "base"
        raw_rx = re.compile(R.RAW_MEAT + "|^grain-[a-z]+$|" + _stew_veg())
        ready, raw = {}, {}
        for h in stocks.holdings(ctx.data):
            if h.get("kind") != "store" or h.get("area") != area:
                continue
            code = str(h.get("code") or "").split(":")[-1]
            if R.FOOD.match(code):
                ready[code] = ready.get(code, 0) + int(h.get("n") or 0)
            elif raw_rx.search(code):
                raw[code] = raw.get(code, 0) + int(h.get("n") or 0)
        return ready, raw
    except Exception:      # noqa: BLE001
        return {}, {}


def _top(d, n=4):
    try:
        import foodbudget
        key = lambda kv: -foodbudget.value(kv[0]) * kv[1]    # noqa: E731
    except Exception:      # noqa: BLE001
        key = lambda kv: -kv[1]                              # noqa: E731
    return ", ".join("%s×%d" % kv for kv in sorted(d.items(), key=key)[:n])


def food_line(ctx, force=False):
    """Строка «Еда» для хода агента: голод фактом и что есть под рукой; "" — сыт (и не force)."""
    import lifetree
    b = ctx.body() or {}
    f = lifetree.share(b)
    if f is None or (f >= SHOW_BELOW and not force):
        return ""
    import routine as R
    bag = list(ctx.bag())
    ready = {}
    for code, n in bag:
        c = (code or "").split(":")[-1]
        if R.FOOD.match(c):
            ready[c] = ready.get(c, 0) + int(n or 1)
    parts = ["Еда: сытость %d/%d (%d %%)." % (int(b.get("sat") or 0), int(b.get("satMax") or 0), int(f * 100))]
    if autopilot_eats_ctx(ctx):
        parts.append("Агента не было — тело ело само (запасной путь).")
    else:
        parts.append("Тело само не ест: что съесть и что сварить, решаешь ты.")
    parts.append("Готовое в сумке: %s (`eat`, `eat what=<код>`)." % _top(ready) if ready else "Готового в сумке нет.")
    try:
        servings = lifetree.meal_servings(ctx)
        kit = lifetree.kit_in_bag(ctx)
    except Exception:      # noqa: BLE001
        servings, kit = 0, False
    if servings >= 1:
        parts.append("Котелок: из сырого в сумке выйдет порций %d — `stew` (каша или похлёбка сытнее жарки и держит голод; "
                     "%s)." % (servings, "котелок и миска в сумке" if kit else "котелка или миски в сумке нет — `stew` "
                                                                            "возьмёт со склада, нет и там — `хочу посуда`"))
    try:
        import villagefood
        crocks = len(villagefood.filled_crocks(ctx))
        stored_crocks = villagefood.stored_crocks(ctx)
    except Exception:      # noqa: BLE001
        crocks, stored_crocks = 0, 0
    if crocks:
        parts.append("Крынка с блюдом в сумке: `crock serve n=1` (в миску), потом `eat`.")
    elif stored_crocks:
        parts.append("Крынок с блюдом на складе или в погребе: %d — `crockget`, потом `crock serve n=1`." % stored_crocks)
    s_ready, s_raw = _store_food(ctx)
    if s_ready:
        parts.append("На складах готовое: %s (`getfood`)." % _top(s_ready))
    if s_raw:
        parts.append("На складах сырое для котелка: %s (`restock <код> n=4`, потом `stew`)." % _top(s_raw))
    try:
        import storeknow
        said = storeknow.note(getattr(ctx, "data", None))
        if said and not (stored_crocks or s_ready or s_raw):
            parts.append("В хранилищах еды не знаешь%s: `getfood` поищет сам, заглянуть — `склады осмотреть`." % said)
    except Exception:      # noqa: BLE001
        pass
    if not (ready or servings or crocks or stored_crocks or s_ready or s_raw):
        parts.append("Вокруг: спелые ягоды и грибы — `forage`, дичь — `hunt`, рыба — `help рыбалка`, огород — "
                     "`help ферма`; корни рогоза — крайний случай (рогоз сам не восстанавливается).")
    return " ".join(parts)


def hunger_text(ctx):
    """Слова пробуждения голодом."""
    return "[голод] " + food_line(ctx, force=True)


# ---- командная строка ----

def main(argv):
    data = None
    if argv[:1] == ["--data"] and len(argv) > 1:
        data, argv = argv[1], argv[2:]
    if data is None:
        import ctl
        data = ctl.data_path()
    cmd = argv[0] if argv else "status"
    if cmd in ("on", "off"):
        set_fallback(data, cmd == "on")
    print("запасной путь еды без агента: %s (%s)" % ("ВКЛ" if fallback_on(data) else "выкл",
                                                     os.path.join(_dir(data), FALLBACK)))
    try:
        flags = sorted(int(d) for d in os.listdir(_dir(data)) if d.isdigit() and os.path.exists(flag_path(data, d)))
    except OSError:
        flags = []
    print("едят сами сейчас: %s" % (", ".join(map(str, flags)) or "никто"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
