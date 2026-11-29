"""Ниточки снаряжения: сумка жителя и её следующий шаг — больше мест за спиной, меньше ходок на склад.

12.10: «Эффективность важна, игроки к ней стремятся: зачем носить маленький инвентарь, если можно сделать
сумки из рогоза, потом кожаные рюкзаки и т. д.». Снаряжение — постоянная цель любой роли. Сумки игры и цепочки от сырья,
что боты уже могут и что нет — research/efficiency/bags.md.

  gear                моя сумка: места, что надето, что выйдет из того, что есть у меня и на складах места, следующий шаг
  gear все            лестница сумок: корзина 3 → охотничий рюкзак 4 → льняной мешок 5 → кожаный рюкзак 6 → крепкий 8
  gear мешок          цепочка одной сумки (корзина, папирус, охотничий, мешок, рюкзак, крепкий): шаги, чего нет, что нельзя
  gear <Имя>          сумка соседа: кому шить следующую

The think tree's check «bag-upgrade» (thinktree.py) wakes the bot's agent when a place for a bag is free and what lies in
its bag and its place's stores makes a bag bigger than none — and its routine will not do it by itself (the steward's
routine weaves baskets for neighbours with fewer than two bags, neighbour_baskets, and sews linen sacks, neighbour_sacks;
a bag in the bag is put on by the owner's own routine, wear).
"""
import os
import re
import time

import ctl
import efficiency
import village
from handles import Fail, data, handle, me

try:
    from thinktree import Finding, check
except ImportError:         # a checkout without the think tree: the handle still works
    Finding = None

    def check(*_args, **_kv):
        return lambda func: func

# What blocks a chain today (the mod has no order for the step; research/efficiency/bags.md says what to add: meal
# leaves the rendered fat of a cooksInto recipe in the pot's slot; scraping a hide on the ground takes a player).
NO_FAT = "вытопить жир — пока нельзя (нет приказа мода)"
# 19.10 «Инженер 4»: hides are tanned (the barrels, scraping on the ground or the grid with a knife) — the way to leather.
LEATHER_WAY = ("кожа из шкур — общим делом: «дело цель what=leather-normal-plain n=…» (известковая вода, выскоблить ножом, "
               "слабый и крепкий дубильный раствор в бочках; бочки и воду дело найдёт само); шкуру с охоты хозяйка "
               "начинает выделывать сама")
NO_STURDY = "крепкая кожа — поздняя игра (хром, сера, воск)"
# 22.10: residents take bags off and change them for better ones (the mod's unwear and wear swap=).
SWAP = ("сменить на лучшую — wear what=<код новой> swap=1 (снимет самую маленькую; swap=<код> — эту), "
        "снять — unwear what=<код> (лишнее из сумки сам положит в сундук рядом)")
HOLDERS = efficiency.HOLDERS
TOP_RU = {"cattailtops": "верхушки рогоза", "papyrustops": "верхушки папируса"}


def places(n):
    """«3 места», «5 мест», «1 место»."""
    n = int(n)
    word = "место" if n % 10 == 1 and n % 100 != 11 else "места" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "мест"
    return "%d %s" % (n, word)


def _n(have, rx):
    r = re.compile(rx)
    return sum(n for c, n in have.items() if r.search(c))


def _take(have_bag, have_store, code_rx, what, n):
    """«restock <what> n=…» when the bag holds fewer than n and the stores the rest; "" when not needed."""
    lack = n - _n(have_bag, code_rx)
    if lack <= 0 or _n(have_store, code_rx) <= 0:
        return ""
    return "restock %s n=%d" % (what, lack)


# ---- the bags of the game, the cheapest first (game 1.22 recipes/grid: basket, hunterbackpack, linensack, backpack) ----

def _basket(tops, code, mow):
    def plan(bag, store):
        have = _n(bag, "^%s$" % tops) + _n(store, "^%s$" % tops)
        if have < 10:
            return dict(ok=False, need=["%s ×%d (есть %d): mow what=%s — ножом или косой" % (TOP_RU[tops], 10 - have, have, mow)])
        steps = [_take(bag, store, "^%s$" % tops, tops, 10), "craft what=%s" % code, "wear what=basket"]
        return dict(ok=True, steps=[s for s in steps if s])
    return plan


def _hunter(bag, store):
    both = dict(store)
    for c, n in bag.items():
        both[c] = both.get(c, 0) + n
    tops = _n(both, r"^(cattailtops|papyrustops)$")
    small, big = _n(both, r"^hide-pelt-small$"), _n(both, r"^hide-pelt-(medium|large|huge)$")
    need, blocked, notes, steps = [], [], [], []
    pelts = small >= 3 or big >= 1
    if not pelts:
        oiled = _n(both, r"^hide-oiled-")
        raw = _n(both, r"^hide-raw-(small|medium|large|huge)$")
        if oiled:
            notes.append("промасленные шкуры ×%d сохнут в шкуры с мехом сами — 48 игровых часов" % oiled)
        elif raw and _n(both, r"^fat-rendered$"):
            steps.append("craft what=hide-oiled (потом 48 игровых часов шкура сохнет)")
            notes.append("шкура и вытопленный жир есть")
        elif raw:
            need.append("вытопленный жир fat-rendered")
            blocked.append(NO_FAT)
        else:
            need.append("шкура (hunt: 3 маленьких с зайцев или 1 средняя с козы) и жир")
            blocked.append(NO_FAT)
    if tops < 15:
        need.append("верхушки рогоза или папируса ×%d (есть %d)" % (15 - tops, tops))
    if pelts and tops >= 15:
        pelt = "hide-pelt-small" if small >= 3 and not big else "hide-pelt-"
        steps = [s for s in (_take(bag, store, r"^hide-pelt-", pelt, 3 if pelt.endswith("small") else 1),
                             _take(bag, store, r"^(cattailtops|papyrustops)$", "cattailtops", 15),
                             "craft what=hunterbackpack", "wear what=backpack") if s]
        return dict(ok=True, steps=steps)
    return dict(ok=False, need=need, blocked=blocked, notes=notes, steps=steps)


def _sack(bag, store):
    linen_b, linen_s = _n(bag, r"^linen-"), _n(store, r"^linen-")
    twine_b, twine_s = _n(bag, r"^flaxtwine$"), _n(store, r"^flaxtwine$")
    fib_b, fib_s = _n(bag, r"^flaxfibers$"), _n(store, r"^flaxfibers$")
    linen = linen_b + linen_s
    want_twine = 1 if linen else 5
    twine = twine_b + twine_s
    fibers = 4 * max(0, want_twine - twine)
    if fib_b + fib_s < fibers:
        return dict(ok=False, need=["волокно льна ×%d (лён: sow what=seeds-flax, потом harvest; дикий — forage)"
                                    % (fibers - fib_b - fib_s)])
    steps = []
    if linen and not linen_b:
        steps.append("restock linen-normal n=1")
    if twine_s and twine_b < want_twine:
        steps.append("restock flaxtwine n=%d" % min(twine_s, want_twine - twine_b))
    if fibers:
        steps.append(_take(bag, store, r"^flaxfibers$", "flaxfibers", fibers))
        steps.append("craft what=flaxtwine n=%d" % (fibers // 4))
    if not linen:
        steps.append("craft what=linen-normal (4 нити — полотно)")
    steps += ["craft what=linensack", "wear what=sack"]
    return dict(ok=True, steps=[s for s in steps if s])


def _leather(bag, store):
    have = _n(bag, r"^leather-normal-plain$") + _n(store, r"^leather-normal-plain$")
    if have >= 8:
        return dict(ok=True, steps=[s for s in (_take(bag, store, r"^leather-normal-plain$", "leather-normal-plain", 8),
                                                "craft what=backpack-normal", "wear what=backpack") if s])
    return dict(ok=False, need=["кожа ×%d (leather-normal-plain)" % (8 - have)], notes=[LEATHER_WAY])


def _sturdy(bag, store):
    have = _n(bag, r"^leather-sturdy-plain$") + _n(store, r"^leather-sturdy-plain$")
    if have >= 10:
        return dict(ok=True, steps=[s for s in (_take(bag, store, r"^leather-sturdy-plain$", "leather-sturdy-plain", 10),
                                                "craft what=backpack-sturdy", "wear what=backpack") if s])
    return dict(ok=False, need=["крепкая кожа ×%d" % (10 - have)], blocked=[NO_STURDY])


BAGS = [
    dict(code="basket-normal-reed", key="basket", places=3, name="корзина из рогоза", maker="S",
         words=("корзин", "рогоз", "basket"), plan=_basket("cattailtops", "basket-normal-reed", "coopersreed"),
         chain="срезать рогоз (mow what=coopersreed) → 10 верхушек → craft what=basket-normal-reed → wear what=basket"),
    dict(code="basket-normal-papyrus", key="papyrus", places=3, name="корзина из папируса", maker="S",
         words=("папирус", "papyrus"), plan=_basket("papyrustops", "basket-normal-papyrus", "papyrus"),
         chain="срезать папирус (mow what=papyrus) → 10 верхушек → craft what=basket-normal-papyrus → wear what=basket"),
    dict(code="hunterbackpack", key="hunter", places=4, name="охотничий рюкзак", maker="S",
         words=("охот", "hunter"), plan=_hunter,
         chain="hunt (шкура и жир) → вытопить жир в горшке [нельзя пока: мод] → craft what=hide-oiled → 48 игровых часов "
               "сохнет в шкуру с мехом → 3 маленьких или 1 средняя шкура + 15 верхушек рогоза → craft what=hunterbackpack"),
    dict(code="linensack", key="sack", places=5, name="льняной мешок", maker="S",
         words=("меш", "лён", "лен", "льня", "sack", "linen"), plan=_sack,
         chain="семена льна → sow what=seeds-flax → harvest (~4 волокна с растения) → 4 волокна = нить (craft what=flaxtwine) "
               "→ 4 нити = полотно (craft what=linen-normal) → полотно + нить = мешок (craft what=linensack) → wear what=sack"),
    dict(code="backpack-normal", key="leather", places=6, name="кожаный рюкзак", maker="M",
         words=("кож", "рюкзак", "backpack", "leather"), plan=_leather,
         chain="hunt (шкуры) → известь (grind известняка/мела/ракушек) → бочка: известковая вода + шкура, 20 ч → выскоблить "
               "ножом [нельзя пока: мод] → слабый танин (10 л воды + дубовое бревно, 24 ч) + шкура, 72 ч → крепкий танин + "
               "шкура, 108 ч → кожа (средняя шкура — 2) → 8 кожи: craft what=backpack-normal"),
    dict(code="backpack-sturdy", key="sturdy", places=8, name="крепкий рюкзак", maker="M",
         words=("крепк", "sturdy"), plan=_sturdy,
         chain="выскобленная большая шкура + хромовый купорос в горшке → + воск → крепкая кожа; 10 кожи → craft what=backpack-sturdy"),
]


def bag_of(word):
    w = str(word or "").lower().replace("ё", "е")
    return next((b for b in BAGS if any(w.startswith(x) or x in w for x in b["words"])), None)


# ---- what a bot has and where it lives ----

def _bag(body):
    from carried import hand_stack
    out = {}
    for i in body.get("bag") or []:
        if isinstance(i, dict) and i.get("code"):
            out[i["code"]] = out.get(i["code"], 0) + int(i.get("n") or 1)
    for h in ("right", "left"):
        v = hand_stack((body.get("hands") or {}).get(h))
        if v:
            out[v["code"]] = out.get(v["code"], 0) + int(v.get("n", 1))
    return out


def _stores(folder, area):
    """{code: n} in the stores of a census area (claudebots/stores.json; village-<id> or base)."""
    import stocks                   # (through stocks: inside words it is what the resident knows — storeknow.py)
    census = stocks.census(folder) or {}
    out = {}
    for a in census.get("areas") or []:
        if a.get("key") != area:
            continue
        for s in a.get("stores") or []:
            for code, n in (s.get("items") or {}).items():
                code = str(code).split(":")[-1]
                out[code] = out.get(code, 0) + int(n or 0)
    return out


def _routine_on(folder, bid, now=None):
    rt = ctl.read_json(os.path.join(folder, "claudebots", str(bid), "brain", "routine.json"))
    now = now or time.time()
    return bool(rt) and rt.get("on", True) and float(rt.get("pausedUntil") or 0) <= now


def assess(folder, bot, board=None, state=None):
    """A bot's bag and what it could carry: {"entry", "body", "cap", "bag", "store", "loose", "plans": [(bag, plan)],
    "vid", "member"}."""
    entries = (ctl.read_json(os.path.join(folder, "claudebots", "bots.json")) or {}).get("bots") or []
    e = next((b for b in entries if int(b["id"]) == int(bot)), {"id": int(bot), "name": str(bot)})
    if state is None:
        path = e.get("state") or "claudebots/%d/state.json" % int(bot)
        state = ctl.read_json(os.path.join(folder, *path.split("/"))) or {}
    body = state.get("bot") or {}
    b = board if board is not None else village.load(folder)
    m = (b.get("members") or {}).get(str(bot)) or {}
    vid = m.get("village") if any(v.get("id") == m.get("village") for v in b.get("villages") or []) else None
    bag = _bag(body)
    store = _stores(folder, "village-%s" % vid if vid is not None else "base")
    loose = [c for c in bag if efficiency.bag_places(c)]
    return {"entry": e, "body": body, "fresh": time.time() - float(state.get("ts") or 0) <= efficiency.STALE,
            "cap": efficiency.capacity(body), "bag": bag, "store": store, "loose": loose,
            "plans": [(B, B["plan"](bag, store)) for B in BAGS], "vid": vid, "member": m, "board": b, "data": folder}


def _maker(a, bag):
    """The neighbour at the line of work that makes this bag (the household weaves and sews; the crafts do leather —
    worklines.py, anyone may), not the bot."""
    b = a["board"]
    for k, m in (b.get("members") or {}).items():
        if not str(k).isdigit():            # a player member ("p:Name", 20.10): not a neighbour bot who makes bags
            continue
        import worklines
        if m.get("village") == a["vid"] and a["vid"] is not None and int(k) != int(a["entry"]["id"]) \
                and worklines.line_of(a.get("data"), int(k), member=m) == bag["maker"]:
            return m.get("name") or k
    return None


def best_now(a):
    """The bag with the most places that what is at hand makes now (None: none)."""
    ok = [(B, p) for B, p in a["plans"] if p.get("ok")]
    return max(ok, key=lambda bp: bp[0]["places"]) if ok else None


def _plan_text(B, p):
    if p.get("ok"):
        return "%s (+%s): %s" % (B["name"], places(B["places"]), "; ".join(p["steps"]))
    bits = ["начать: " + "; ".join(p["steps"])] if p.get("steps") else []
    if p.get("need"):
        bits.append("нужно: " + "; ".join(p["need"]))
    if p.get("notes"):
        bits.append("; ".join(p["notes"]))
    if p.get("blocked"):
        bits.append("; ".join(p["blocked"]))
    return "%s (+%s) — %s" % (B["name"], places(B["places"]), " · ".join(bits) or "нет")


def describe(a):
    """The gear handle's answer for a bot (a few lines)."""
    name = a["entry"].get("name") or a["entry"]["id"]
    cap = a["cap"]
    if not cap:
        return "%s не в мире — сумку не видно" % name
    out = ["%s: сумка %s, занято %d, свободно %d; надеть можно ещё %d сумки из %d." % (
        name, efficiency.capacity_text(cap), cap["used"], max(0, cap["cap"] - cap["used"]), cap["holders"], HOLDERS)]
    if a["loose"] and cap["holders"]:
        out.append("В сумке лежит %s — надень: wear what=%s." % (efficiency.bag_name(a["loose"][0]), _wear_word(a["loose"][0])))
    best = best_now(a)
    shown = set()
    up = upgrade(a)
    if up:
        out.append("В сумке лежит %s (+%s), а надета %s (%s) — смени: wear what=%s swap=1." % (
            efficiency.bag_name(up[0]), places(up[1]), efficiency.bag_name(up[2][0]), places(up[2][1] or 0), up[0]))
    elif cap["holders"] <= 0:
        out.append("Все места под сумки заняты; " + SWAP + ".")
    elif best:
        out.append("Сейчас выйдет: " + _plan_text(*best) + ".")
        shown.add(best[0]["code"])
    else:
        cheap = next(((B, p) for B, p in a["plans"] if not p.get("blocked")), None)
        out.append("Сейчас ни на одну сумку не хватает." + (" Ближе всего: %s." % _plan_text(*cheap) if cheap else ""))
        if cheap:
            shown.add(cheap[0]["code"])
    floor = max([n for _, n in cap["bags"]] + [best[0]["places"] if best else 0])
    later = [(B, p) for B, p in a["plans"] if B["places"] > floor and B["code"] not in shown and B["key"] != "papyrus"][:2]
    if later and cap["holders"]:
        out.append("Дальше: " + "; ".join(_plan_text(B, p) for B, p in later) + ".")
    out.append("(gear все — вся лестница; gear мешок — цепочка одной сумки)")
    return "\n".join(out)


def upgrade(a):
    """With every place for a bag taken: the biggest bag lying in the bag that has more places than the smallest worn one,
    (code, its places, the smallest worn [code, places]) — or None."""
    cap = a["cap"]
    if not cap or cap["holders"] > 0 or not cap["bags"] or not a["loose"]:
        return None
    small = min(cap["bags"], key=lambda b: b[1] or 0)
    code = max(a["loose"], key=efficiency.bag_places)
    return (code, efficiency.bag_places(code), small) if efficiency.bag_places(code) > (small[1] or 0) else None


def _wear_word(code):
    c = str(code)
    return "basket" if c.startswith("basket-") else "sack" if "sack" in c else "backpack"


# ---- the handle ----

@handle("gear", "[все | <сумка> | <Имя соседа>]",
        "сумка: сколько мест, что надето, что выйдет из того, что у тебя и на складах, следующий шаг (корзина → мешок → рюкзак)",
        who="all", aliases=("сумки", "снаряжение"))
def h_gear(words, kv):
    """Больше мест за спиной — меньше ходок на склад (цель деревни — эффективность). 16 своих мест + 4 места под сумки.
  gear                 моя сумка и следующий шаг (что сделать — готовые команды)
  gear все             лестница: корзина из рогоза 3 → охотничий рюкзак 4 → льняной мешок 5 → кожаный рюкзак 6 → крепкий 8
  gear мешок           цепочка одной сумки (корзина, папирус, охотничий, мешок, рюкзак, крепкий): что есть, чего нет, что
                       пока нельзя (шаг, на который у мода нет приказа)
  gear <Имя>           сумка соседа — кому сшить следующую
Сумку в сумке распорядок надевает сам; корзины и льняные мешки соседям шьёт хозяйка двора.
Снять — unwear what=<код>; сменить на лучшую, когда места заняты, — wear what=<код> swap=1."""
    folder = data()
    me_id = int(me()["id"])
    if not words:
        return describe(assess(folder, me_id))
    w = str(words[0]).lower().replace("ё", "е")
    if w in ("все", "всё", "all", "лестница"):
        a = assess(folder, me_id)
        lines = ["Лестница сумок (16 своих мест + до 4 сумок за спиной; лучшее — 4 кожаных рюкзака, 40 мест):"]
        for B, p in a["plans"]:
            lines.append("- %s, %s: %s" % (B["name"], places(B["places"]), "выйдет сейчас — " + "; ".join(p["steps"])
                                           if p.get("ok") else _plan_text(B, p).split(" — ", 1)[-1]))
        return "\n".join(lines)
    B = bag_of(w)
    if B:
        a = assess(folder, me_id)
        p = next(pp for BB, pp in a["plans"] if BB is B)
        return "%s, %s: %s\nСейчас: %s" % (B["name"], places(B["places"]), B["chain"], _plan_text(B, p))
    for e in ctl.bots_list():
        if _named(w, e.get("name") or ""):
            return describe(assess(folder, int(e["id"])))
    raise Fail("не понял «%s»: gear, gear все, gear мешок|рюкзак|охотничий|корзина или gear <имя соседа>" % words[0])


def _named(word, name):
    w, n = word.lower().replace("ё", "е"), name.lower().replace("ё", "е")
    stem = n[:-1] if n[-1:] in "аяьй" and len(n) > 2 else n
    return bool(n) and len(w) >= 2 and w.startswith(stem) and len(w) <= len(n) + 2


# ---- the think tree's check (thinktree.py: every half minute, no model) ----

def covered(a, B, folder):
    """The routine does it by itself: a basket for a villager with fewer than two bags (the steward's neighbour_baskets),
    a linen sack for any villager (her neighbour_sacks), while the steward's routine runs."""
    if a["vid"] is None:
        return False
    steward = next((int(k) for k, m in (a["board"].get("members") or {}).items()
                    if str(k).isdigit() and m.get("village") == a["vid"]
                    and __import__("worklines").line_of(folder, int(k), member=m) == "S"), None)
    if steward is None or not _routine_on(folder, steward):
        return False
    me_id = int(a["entry"]["id"])
    if B["key"] == "basket":
        return me_id != steward and len(a["cap"]["bags"]) < 2
    return B["key"] == "sack"


@check("bag-upgrade", "Сумка могла бы быть больше", who="all", cooldown=120, prio=3)
def c_bag_upgrade(view):
    """A place for a bag is free and what lies in the bot's bag and its place's stores makes a bag (the biggest such),
    and its routine will not do it by itself: make it, wear it, or ask the maker — the agent's choice. A bag lying in the
    bag of a bot without a running routine: put it on."""
    st = view.state()
    if not st.get("bot") or time.time() - float(st.get("ts") or 0) > efficiency.STALE:
        return None
    a = assess(view.data, view.bot, board=view.board, state=st)
    cap = a["cap"]
    up = upgrade(a)
    if up:                                      # all four on, a bigger one in the bag: the agent's choice to change
        return Finding("в сумке лежит %s (+%s), а надета %s (%s) и все места под сумки заняты"
                       % (efficiency.bag_name(up[0]), places(up[1]), efficiency.bag_name(up[2][0]), places(up[2][1] or 0)),
                       key="swap:%s:%s" % (up[0], up[2][0]),
                       options=["сменить: wear what=%s swap=1" % up[0], "оставить как есть (сумка чужая или на продажу)"])
    if not cap or cap["holders"] <= 0:
        return None
    if a["loose"]:
        if _routine_on(view.data, view.bot):
            return None                         # its routine's wear puts it on
        code = a["loose"][0]
        return Finding("в сумке лежит %s, а надеть можно ещё %d сумки из %d" % (efficiency.bag_name(code), cap["holders"], HOLDERS),
                       key="wear:%s:%d" % (code, cap["cap"]), options=["надеть: wear what=%s" % _wear_word(code)])
    best = best_now(a)
    if not best or covered(a, best[0], view.data):
        return None
    B, p = best
    options = ["сделать самому: " + "; ".join(p["steps"])]
    maker = _maker(a, B)
    if maker:
        options.append("попросить: tell player=%s '…'" % maker)
    options.append("подробнее: gear")
    return Finding("сумка %s, надеть можно ещё %d сумки из %d; из того, что у тебя и на складах, выйдет %s (+%s)"
                   % (places(cap["cap"]), cap["holders"], HOLDERS, B["name"], places(B["places"])),
                   key="%s:%d:%d" % (B["code"], cap["cap"], cap["holders"]), options=options)
