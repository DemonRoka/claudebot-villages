"""Разгрузка сумки: лёгкая сумка, как у игрока (16.11 «Проба» e170).

староста Зарева, 20:10: «у них у всех забит инвентарь ненужным хламом, заставь их его освободить, выложив вещи на
склад, и оставить только необходимое». Смотритель весь вечер видел сумки на 61–96 %: у Луки 87 % (32 известняка, три
формы, семена шести сортов), у Ярополка 48 черепиц, стол и пила, у Марфы 28 самородков меди и две кирки. Полная сумка тянет
за собой остальное: топливо не взять, выход жернова и обжига остаётся лежать, цель отдаёт свой же продукт. Просьбу
выполнял тот, кого назвали по имени (Гостомысл в 21:02), остальные — нет.

Причина: уборки сумки распорядка (routine.tidy, bagjunk) мерят сумку «как у голого тела», 16 мест (Ctx.used вычитает
места надетых корзин — 11.10, чтобы с корзинами не считать сумку полной). С тремя-четырьмя корзинами (28–30 мест) житель
заполняет их до 85–90 %, а уборка не наступает никогда: 25 вещей минус 14 мест корзин — «11 из 16».

Теперь, как игрок: сумка занята больше чем на FILL_AT своих настоящих мест, и склад рядом — одна ходка на склад со всем,
что сейчас не нужно (`shed … nodrop=true`: на склад с местом в SHED_STORE_FAR, иначе на площадку деревни, иначе остаётся в
сумке со словами — под ноги не бросается). Почти полна (FULL_AT) — сходить и издалека, до 200 м.

«Необходимое» (keep) — всё, что держат дела жителя:
- инструменты: лучший каждого рода (второй топор, третий кремнёвый нож — на склад; мастер оставляет сделанное для соседа —
  routine.owed_tools), факелы, огниво, копьё; надетые и лежащие корзины и рюкзаки (bagwear наденет);
- еда (её излишек деревне — villagefood), гниль (compost), семена деревьев (bagjunk сажает), сырая глина в формах
  (ждёт обжига), заготовки;
- одна пустая миска и один горшок — есть и варить;
- рабочий запас: палок и дров по 8, сухой травы 8 (у хозяйки — grass_keep), кремня 4, камней 8;
- семена — у того, кто сеет (хозяйка, свой огород);
- что держит цель, стройка, поручение игрока (occupation.goal_holds: цель, своя постройка, errandhold), что только что взято
  со склада (routine.taken_held, crafttrees.taken_lately), что дал сосед (passledger), что берёт дело плана (workbridge),
  торговля (sales), угольная яма (charcoal_duty), земля и камни для работ (bagjunk.needs), черепица и кровля строящегося
  дома (routine.building_keeps).
Остальное — на склад: земля, песок, цветы, лишние палки, семена не для посева, вторые инструменты, готовые вещи (формы,
слитки, самородки, мебель, черепица не для своей стройки).

Без «туда-обратно» (смотритель: глина Ярополка ×9/×4, Забавы ×3/×3): вещь, которую разгрузка унесла, а дело потом снова
взяло со склада, — значит, нужна: остаётся в сумке BACK_KEEP (brain/bagtidy.json «back»).

Склады полны — не круг: shed отмечает деревне «места нет» (village.mark_full → occupation.stores_grow: новое хранилище),
житель говорит это вслух (при слове старосты) и не пробует ASIDE.

Слово старосты всем («жители, освободите сумки», «все разгрузитесь»): brains.take → elder_word() пишет его деревне
(claudebots/bagtidy-words.json; с именами — только названным), строка помечается «handled» — агенты не будятся (правило
the player: общие слова старосты не будят всех). Каждый житель деревни, слышал или нет, разгружается сам — дело распорядка с
важностью слова старосты (lifetree 8,5), один раз на слово; сделано — коротко говорит, что унёс.

    nodes(ctx, rt)                 (importance, Deed) for lifetree
    lean(ctx, rt)                  ([(code, n)] to unload, {code: why kept})
    fill(body)                     (taken, places) of the bag by the mod's own count
    elder_word(data, bot, e, board, names)   an elder's line to unload: written down; True — handled (no agent turn)
"""
import items
import jsonio
import math
import os
import re
import time

FILL_AT = 0.60              # share of the bag's places taken: unloaded over this, the stores near
FULL_AT = 0.85              # ... over this from as far as SHED_STORE_FAR
NEAR = 60                   # under FULL_AT: only this near a store (no walk of its own from a clay pit 150 m out)
FAR = 200                   # never farther (macros.SHED_STORE_FAR)
MIN_FREE = 3                # a walk to the store frees at least this many places (else not worth it — no word)
AGAIN = 20 * 60             # after an unload, not again so soon (the word of the elder aside)
ASIDE = 30 * 60             # nothing went (the stores full, all kept): not again so soon
BACK_WINDOW = 3 * 3600      # a thing unloaded this lately and in the bag again by a take: it is needed
BACK_KEEP = 3 * 3600        # ... kept that long
WORD_TTL = 3 * 3600         # the elder's word stands this long for a resident who has not unloaded yet
CHECK_EVERY = 120           # the same bag found with nothing worth the walk: not looked over again so soon
LEFTOVER_AFTER = 15 * 60    # a thing taken from a store this long ago, held by no work: leftover of a job that did not come/closed
LEFTOVER_MAX = 6 * 3600     # (older notes of a take are not trusted)
IMP_FILL, IMP_FULL, IMP_WORD = 7.2, 7.6, 8.5      # lifetree: over one's occupation (7) / the elder's word (8,5)

# the working stock kept whatever the work (a fire, a torch, a knapping)
STOCK = ((r"^stick$", 8), (r"^firewood$", 8), (r"^drygrass$", 8), (r"^flint$", 4), (r"^stone-", 8))
# never unloaded here: worn things, food, rot, tree seeds, raw clay and its forms, a work in hand, the fire's makings
NEVER = re.compile(r"^(basket-|backpack|.*backpack|.*sack$|rot$|treeseed-|workitem-|firestarter|torch-|cattailroot$|"
                   r"tuleroot$|papyrusroot$|.*-raw(-|$)|clayform|daubraw)")
ONE_EACH = re.compile(r"^(bowl-[a-z]+-fired|claypot-[a-z]+-fired)$")    # one empty bowl, one pot to cook in
# Working gear past the tools (the chief engineer's review 16.11: a dry run unloaded a bucket, a watering can, arrows, rope,
# bandages, a lantern and a net): (pattern, how many kept — None: all, its condition on the bag or None)
GEAR = ((r"^(woodbucket|bucket)", 1, None), (r"^wateringcan-", 1, None), (r"^(arrow|bolt)-", None, r"^(bow|crossbow)-"),
        (r"^rope$", 4, None), (r"^(bandage|poultice)-", None, None), (r"^(lantern|oillamp|candle)", 1, None),
        (r"^(fishingnet|fishingrod|fishingpole|net-|fishnet)", 1, None), (r"^quiver", None, None),
        # a fisher's worm grunter and worms for the hook (16.11 «Проба» e159: Путята's grunter went to the store and back ×8)
        (r"^wormgrunter", 1, r"^fishingpole-"), (r"^creature-earthworm", None, r"^fishingpole-"))
TOOL = items.tool_rx(items.tools("spear", "bow", "pan", "sling", "crossbow", "club"), "(-|$)")
TIER = {"flint": 0, "obsidian": 0, "stone": 0, "granite": 0, "andesite": 0, "basalt": 0, "chert": 0, "wood": 0, "generic": 0,
        "copper": 1, "gold": 1, "silver": 1, "tinbronze": 2, "bismuthbronze": 2, "blackbronze": 2, "iron": 3,
        "meteoriciron": 3, "steel": 4}

WORDS_PATH = ("claudebots", "bagtidy-words.json")
# «освободите сумки», «разгрузите инвентарь», «разгрузитесь», «выложите лишнее на склад», «сложите хлам на склад»
UNLOAD_RX = re.compile(
    r"(освобо[дж]\w*|разгруз\w*|выгруз\w*|очист\w*|опустош\w*)\s+(?:[а-яё]+\s+){0,3}?(сумк\w*|инвентар\w*|карман\w*|котомк\w*|рюкзак\w*)"
    r"|разгруз(?:итесь|ись|иться|имся)\b"
    r"|(выложи\w*|сложи\w*|отнеси\w*|отнести|убери\w*|сдай\w*|сдать)\s+(?:[а-яё]+\s+){0,3}?(лишн\w*|хлам\w*|ненужн\w*|барахл\w*)")
ADDRESS = {"жители", "жителям", "все", "всем", "всё", "ребята", "народ", "соседи", "селяне", "давайте", "пожалуйста",
           "и", "а", "на", "склад", "склады", "в", "по", "складам", "складу", "только", "оставьте", "оставить", "нужное",
           "необходимое", "свои", "ваши", "сумки", "инвентарь", "лишнее", "хлам", "от", "ненужного", "хлама", "сейчас",
           "быстро", "тоже", "уже", "вещи", "всё", "это"}


def _st_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "bagtidy.json")


def _load(data, bot):
    return jsonio.read(_st_path(data, bot), {}, kind=dict)


def _save(data, bot, st):
    try:
        jsonio.write(_st_path(data, bot), st)
    except OSError:
        pass


# ---- the bag ----

def fill(body):
    """(places taken, places of the bag) by the mod's own count (efficiency.capacity), (0, 0) when unknown."""
    try:
        import efficiency
        c = efficiency.capacity(body or {})
    except Exception:      # noqa: BLE001
        c = None
    if not c or not c.get("cap"):
        return 0, 0
    return int(c["used"]), int(c["cap"])


def _rows(ctx):
    out = []
    for i in (ctx.body() or {}).get("bag") or []:
        c = str(i.get("code") or "").split(":")[-1]
        if c:
            out.append((c, int(i.get("n") or 1), i))
    return out


def _tier(code):
    return max([TIER.get(p, 0) for p in code.split("-")[1:]] or [0])


def _dur(row):
    try:
        return float(row.get("dur") or 0) / max(1.0, float(row.get("durMax") or 1))
    except (TypeError, ValueError):
        return 0.0


def _sows(ctx):
    """It sows: the steward, or a garden plot of its own."""
    try:
        if ctx.kind() == "S":
            return True
    except Exception:      # noqa: BLE001
        pass
    return any(str(p.get("bot")) == str(ctx.id) for p in (getattr(ctx, "view", None) or {}).get("plots") or [])


def holds(ctx, rt, codes, released=(), to_neighbour=False):
    """{code: n} the bag's codes the resident's works keep (every guard of _holds) — the one list for any freeing of room:
    the unload here, a room's give to a neighbour (crafttrees.spare), the yard's piles (yard._kinds), the village's board
    of asks (routine.gives). to_neighbour: a give out of its hands to another resident — what its own orders gathered
    within the hour stays too (bagwatch.gathered; a store keeps it within its reach, a neighbour does not). {} on a slip."""
    try:
        out = _holds(ctx, rt, list(codes), released)
    except Exception:      # noqa: BLE001
        out = {}
    if to_neighbour:
        try:
            import bagwatch
            for c, n in bagwatch.gathered(ctx.data, ctx.id).items():
                if c in codes and n > 0:
                    out[c] = max(out.get(c, 0), int(n))
        except Exception:      # noqa: BLE001
            pass
    return out


def own_holds(ctx, codes):
    """{code: n} the guards the village's board of asks (routine.gives, its own finer keeps of the goal in hand, the
    deed's stuff, a building, the charcoal pit) did not have: its aims and «потом», a parked goal, what a neighbour handed
    it lately (passledger.received), what its own orders gathered within the hour (bagwatch.gathered). 24.11 «Тест-100»
    e20: Велена's 3 sticks, just handed her for her hearth, went on to Любава by the board. {} on a slip."""
    out = {}

    def add(code, n):
        if n and n > 0:
            out[code] = max(out.get(code, 0), int(n))
    codes = list(codes)
    try:
        for c, n in _parked_holds(ctx, codes).items():
            add(c, n)
        for c, n in _goals_holds(ctx, codes, _own_goals(ctx)).items():
            add(c, n)
    except Exception:      # noqa: BLE001
        pass
    for mod, fn in (("passledger", "received"), ("bagwatch", "gathered")):
        try:
            for c, n in getattr(__import__(mod), fn)(ctx.data, ctx.id).items():
                if c in codes:
                    add(c, n)
        except Exception:      # noqa: BLE001
            pass
    return out


def _holds(ctx, rt, codes, released=()):
    """{code: n} the works of the resident keep, by every guard there is (the module's words above). released: codes whose
    «taken from a store lately» guards are let go (leftovers: leftover_codes) — the real holds of the works stay."""
    out = {}
    released = set(released or ())

    def add(code, n, src=None):
        if n and n > 0:
            out[code] = max(out.get(code, 0), int(n))
    try:
        import occupation
        for c, n in occupation.goal_holds(ctx.data, ctx.id, codes, ctx).items():
            add(c, n)
    except Exception:      # noqa: BLE001
        pass
    try:
        import routine
        held = routine.taken_held(ctx if getattr(ctx, "rt", None) is not None else _WithRt(rt))
        for c, n in held.items():
            if c in codes and c not in released:
                add(c, n)
        need = routine.construction_need(ctx) or {}
        for c in codes:
            k = need.get(routine.norm(c), 0)
            if k:
                add(c, k)
            if (routine.clay_roof_recipe(c) or c.startswith("shingle-burned-")) and routine.building_keeps(ctx, c):
                add(c, 10 ** 6)
            elif need:
                # The makings of a build's pieces too: the stones and clay for the walls' cobble just fetched (16.11
                # «Проба» e162: Ярополк's limestone and clay went back to the store between the take and the craft).
                k = routine.building_keeps(ctx, c)
                if k:
                    add(c, k)
    except Exception:      # noqa: BLE001
        pass
    for c, n in _parked_holds(ctx, codes).items():
        add(c, n)
    # Its own aims and «потом» (24.11 «Тест-100» e12: Услада's aim «посуда на всех» — the room in her bag under «очаг» gave
    # Млада her 65 clay, «цели не нужно», and she: «сама не поняла как … мне для мисок нужна»)
    for c, n in _goals_holds(ctx, codes, _own_goals(ctx)).items():
        add(c, n)
    for mod, fn in (("sales", "keep"), ("charcoal_duty", "keep")):
        try:
            m = __import__(mod)
            for c in codes:
                add(c, getattr(m, fn)(ctx, c))
        except Exception:      # noqa: BLE001
            pass
    try:
        import workbridge
        for c, n in (workbridge.required(ctx) or {}).items():
            c = str(c).split(":")[-1]
            if c in codes:
                add(c, n)
    except Exception:      # noqa: BLE001
        pass
    try:
        import crafttrees
        for c in crafttrees.taken_lately(ctx):
            if c in codes and c not in released:
                add(c, 10 ** 6)
    except Exception:      # noqa: BLE001
        pass
    try:
        import passledger
        for c, n in passledger.received(ctx.data, ctx.id).items():
            if c in codes:
                add(c, n)
    except Exception:      # noqa: BLE001
        pass
    try:
        import bagjunk
        need = bagjunk.needs(ctx, rt)
        for key, rx in (("soil", r"^(soil|forestfloor|peat)-"), ("gravel", r"^(gravel|sand)-"), ("stone", r"^stone-")):
            if need.get(key, 0) > 0:
                for c in codes:
                    if re.search(rx, c):
                        add(c, need[key])       # (each code of the kind may be the one the work takes)
    except Exception:      # noqa: BLE001
        pass
    return out


def _parked_holds(ctx, codes):
    """{code: n} the goals parked while their kiln or pit works (parked.py) still take or make — occupation.goal_holds
    sees only the running goal (the chief engineer's review 16.11): their product and what goes into their trees."""
    try:
        import parked
        goals = [g for g in parked.rows(ctx.data, ctx.id) if g.get("what") in ("цель", "погреб")]
    except Exception:      # noqa: BLE001
        return {}
    return _goals_holds(ctx, codes, goals)


def _own_goals(ctx):
    """[{what: цель, arg}] of the resident's own goals besides the one in hand: its aims' goal steps (aims.py: «посуда на
    всех» → «посуда*1») and its «потом» (goals.later: a goal it set off for later or promised)."""
    out = []
    try:
        import aims
        for key, arg, _why, _aim in aims.steps(ctx):
            if key == "цель" and arg:
                out.append({"what": "цель", "arg": arg})
    except Exception:      # noqa: BLE001
        pass
    try:
        import goals
        for r in goals.later(ctx.data, ctx.id):
            if r.get("what") in ("цель", "погреб") and (r.get("arg") or r.get("what") == "погреб"):
                out.append({"what": r["what"], "arg": r.get("arg")})
    except Exception:      # noqa: BLE001
        pass
    return out


def _goals_holds(ctx, codes, goals):
    """{code: n} the goals (occupation rows «цель»/«погреб») take or make of the bag's codes."""
    try:
        import occupation
        import skilltree
    except Exception:      # noqa: BLE001
        return {}
    out = {}
    for g in goals:
        try:
            tid, k = occupation.goal_arg(occupation._cellar_goal(g) if g.get("what") == "погреб" else g)
            own = skilltree._tree_rx(tid)
        except Exception:      # noqa: BLE001
            continue
        for code in codes:
            c = str(code).split(":")[-1]
            try:
                hit = (own and re.search(own, c)) or skilltree.keep_for(ctx, tid, k, code)
            except Exception:      # noqa: BLE001
                hit = None
            if hit:
                out[code] = max(out.get(code, 0), ctx.count(r"^%s$" % re.escape(c)) or 10 ** 6)
    return out


class _WithRt:
    def __init__(self, rt):
        self.rt = rt


def _matches(code, item):
    try:
        import workplan_runtime
        return workplan_runtime.matches(code, item)
    except Exception:      # noqa: BLE001
        return any(code == p.lstrip("=") or code.startswith(p.rstrip("-") + "-") for p in str(item).split("|"))


def _plan_keep(ctx):
    """What the resident's running plan («дело») still takes or fetched (planroom.plan_keep: a step's fuel and tongs taken
    into the bag before the step runs are not in workbridge.required yet), [] with no plan running."""
    try:
        import planroom
        import workplans
        p = workplans.read(ctx.data, ctx.id)
        if not p or p.get("phase") in workplans.TERMINAL:
            return []
        return planroom.plan_keep(p)
    except Exception:      # noqa: BLE001
        return []


def lean(ctx, rt=None, needs=(), released=()):
    """([(code, n)] of the bag to unload — what no work of the resident needs now, whole codes first; {code: why kept}).
    Rotten rows are not counted (rinse_bowls, compost). needs: item patterns the caller's work still takes (a plan's needs:
    «=code», «prefix», «a|b» — workplan_runtime.matches) — all of them stay. released: codes taken from a store a while ago
    whose «just taken» guard is off (leftover_codes)."""
    rows = [(c, n, i) for c, n, i in _rows(ctx) if not i.get("rotten")]
    total = {}
    for c, n, _i in rows:
        total[c] = total.get(c, 0) + n
    codes = list(total)
    keep, why = {}, {}

    def k(code, n, words):
        if n > keep.get(code, 0):
            keep[code] = n
            why[code] = words
    try:
        import foodbudget
        food = foodbudget.value
    except Exception:      # noqa: BLE001
        food = lambda c: 0     # noqa: E731
    try:
        import routine
        food_rx = routine.FOOD
    except Exception:      # noqa: BLE001
        food_rx = re.compile(r"^$")
    try:
        import efficiency
        bag_of = efficiency.bag_places
    except Exception:      # noqa: BLE001
        bag_of = lambda c: 0   # noqa: E731
    sows = _sows(ctx)
    try:
        import foodbudget
        for c, n, i in rows:            # a cooked pot or a bowl of a meal by its servings (a stew is food, not a pot)
            if foodbudget.item_value(i) > 0:
                k(c, total[c], "еда")
    except Exception:      # noqa: BLE001
        pass
    for c in codes:
        if NEVER.match(c) or bag_of(c) or food(c) > 0 or food_rx.search(c):
            k(c, total[c], "еда, огонь, сумка или заготовка")
        elif c.startswith("seeds-") and sows:
            k(c, total[c], "семена для посева")
    # tools: the best of each kind (its metal, then how worn), a neighbour's made for it too
    owed = set()
    try:
        import routine
        owed = routine.owed_tools(ctx)
    except Exception:      # noqa: BLE001
        pass
    kinds = {}
    for c, n, i in rows:
        m = TOOL.match(c)
        if m:
            kinds.setdefault(m.group(1), []).append((c, n, i))
    for kind, got in kinds.items():
        if kind in owed:
            for c, n, _i in got:
                k(c, total[c], "сделано для соседа")
            continue
        best = max(got, key=lambda r: (_tier(r[0]), _dur(r[2])))
        k(best[0], max(keep.get(best[0], 0), 1), "инструмент")
    for rx, most, cond in GEAR:
        if cond and not any(re.search(cond, c) for c in codes):
            continue
        left = most
        for c in sorted(c for c in codes if re.search(rx, c)):
            n = total[c] if left is None else min(total[c], left)
            if n <= 0:
                break
            k(c, n, "рабочее снаряжение")
            if left is not None:
                left -= n
    # one empty bowl, one pot (a cooked pot emptied is a pot too)
    for rx in (r"^bowl-[a-z]+-fired$", r"^claypot-[a-z]+-(fired|cooked)$"):
        mine = [c for c in codes if re.match(rx, c)]
        if mine:
            k(mine[0], 1, "миска и горшок — есть и варить")
    # the working stock
    for rx, n in STOCK:
        left = n
        for c in sorted((c for c in codes if re.search(rx, c)), key=lambda c: -total[c]):
            if left <= 0:
                break
            k(c, min(total[c], left), "рабочий запас")
            left -= min(total[c], left)
    try:
        import routine
        g = routine.grass_keep(ctx)
        if g and "drygrass" in total:
            k("drygrass", min(total["drygrass"], int(g)), "рабочий запас травы")
    except Exception:      # noqa: BLE001
        pass
    needs = list(needs or ()) + _plan_keep(ctx)
    for c in codes:
        if any(_matches(c, p) for p in needs):
            k(c, total[c], "нужно делу (план)")
    for c, n in _holds(ctx, rt, codes, released).items():
        k(c, min(total.get(c, 0), n), "нужно делу")
    st = _load(ctx.data, ctx.id)
    now = time.time()
    for c, until in (st.get("back") or {}).items():
        if float(until) > now and c in total:
            k(c, total[c], "уносила, а дело взяло обратно — нужно")
    out = []
    for c in codes:
        n = total[c] - keep.get(c, 0)
        # (a part of a stack that frees no place is not walked to the store: 11 sticks of a working 8)
        if n > 0 and (n >= total[c] or _places_freed(ctx, [(c, n)]) > 0):
            out.append((c, n))
    # whole codes first (they free places), the most first
    out.sort(key=lambda cn: (0 if cn[1] >= total[cn[0]] else 1, -cn[1]))
    return out, why


def _places_freed(ctx, take):
    """How many places of the bag the unload frees: the rows of a code wholly taken, part stacks by the stack's size."""
    rows = {}
    for c, n, i in _rows(ctx):
        rows.setdefault(c, []).append(n)
    freed = 0
    try:
        import stocks
        stack = stocks.stack_of
    except Exception:      # noqa: BLE001
        stack = lambda c: 64   # noqa: E731
    for c, n in take:
        have = rows.get(c) or []
        if n >= sum(have):
            freed += len(have)
        else:
            left = sum(have) - n
            freed += max(0, len(have) - -(-left // max(1, stack(c))))
    return freed


def _store_dist(ctx):
    here = ctx.pos()
    stores = [s["pos"] for s in (getattr(ctx, "view", None) or {}).get("stores") or [] if s.get("pos")]
    if not here or not stores:
        return None
    return min(math.dist([here[0], here[-1]], [p[0], p[2] if len(p) > 2 else p[-1]]) for p in stores)


def _came_back(ctx, rt, st):
    """Codes unloaded lately and taken into the bag again from a store since: the work wants them (no «туда-обратно»)."""
    put = st.get("put") or {}
    if not put:
        return []
    now = time.time()
    taken = {}
    if rt is not None and hasattr(rt, "flag"):
        taken = rt.flag("taken") or {}
    have = {c for c, _n, _i in _rows(ctx)}
    out = []
    for c, t in put.items():
        t = float(t)
        if now - t > BACK_WINDOW or c not in have:
            continue
        if float(taken.get(c, 0)) > t:
            out.append(c)
            continue
        try:
            import crafttrees
            if c in crafttrees.taken_lately(ctx, fresh=max(60, now - t)):
                out.append(c)
        except Exception:      # noqa: BLE001
            pass
    return out


# ---- the elder's word ----

def _words(data):
    return jsonio.read(os.path.join(data, *WORDS_PATH), {}, kind=dict)


def is_unload_word(text):
    return bool(UNLOAD_RX.search(str(text or "").lower().replace("ё", "е")))


def _only_that(text):
    """The line asks nothing else (the agent need not read it): what is left without the unload phrase and the address
    words is three words at most."""
    low = str(text or "").lower().replace("ё", "е")
    rest = UNLOAD_RX.sub(" ", low)
    words = [w for w in re.findall(r"[а-яa-z]+", rest) if w not in ADDRESS and len(w) > 1]
    return len(words) <= 3


def elder_word(data, bot, e, board, names=()):
    """An elder's line that asks the residents to unload their bags (brains.take, after _elder_all): written down for
    the village (or for the residents it names), the resident's own record too; True — the line is only that, the agent
    is not woken (e["handled"] = "unload"). None — not such a line, or not this resident's elder."""
    text = str(e.get("text") or "")
    if e.get("type") != "chat" or e.get("fromBot") or not e.get("from") or not is_unload_word(text):
        return None
    try:
        import village
        v = village.elder_of(board, e["from"], bot)
    except Exception:      # noqa: BLE001
        return None
    if not v:
        return None
    names = {int(n) for n in names or ()}
    if names and int(bot) not in names:
        return None                     # it names someone else: theirs (their own brains write it)
    at = round(float(e.get("t") or time.time()), 1)
    rec = {"at": at, "by": str(e["from"]), "text": text[:200]}
    path = os.path.join(data, *WORDS_PATH)
    w = _words(data)
    key = str(v["id"])
    if names:
        key = "%s:%s" % (v["id"], bot)  # only the named: each its own
    old = w.get(key) or {}
    if abs(float(old.get("at") or 0) - at) > 2:
        w[key] = rec
        try:
            jsonio.write(path, w)
        except OSError:
            pass
    return _only_that(text)


def word_for(ctx, st=None):
    """The elder's word to unload this resident has not done yet ({at, by, text}), or None."""
    w = _words(ctx.data)
    st = _load(ctx.data, ctx.id) if st is None else st
    now = time.time()
    best = None
    for key in ("%s" % ctx.vid, "%s:%s" % (ctx.vid, ctx.id)):
        r = w.get(key)
        if r and now - float(r.get("at") or 0) < WORD_TTL and float(r.get("at") or 0) > float(st.get("word") or 0):
            if best is None or float(r["at"]) > float(best["at"]):
                best = r
    return best


# ---- the deed ----

def _ru(code):
    try:
        import scene
        return scene.ru_name(code) or code
    except Exception:      # noqa: BLE001
        return code


def leftover_codes(ctx, rt):
    """Codes of the bag taken from a store LEFTOVER_AFTER ago or more (rt's «taken» note, routine.took_note) — the work they
    were fetched for is over or never came. 19.11 «Проба» e244: Забава took four planks from the store for a trough, another
    resident built it, and the planks stayed in her bag (the bag at 30 % — no unload) until she asked a player where to put
    them. The unload keeps what a work still holds (lean: goal, plan, build, the neighbour's gift) — only the «just taken»
    guards are off for these."""
    if rt is None or not hasattr(rt, "flag"):
        return []
    now = time.time()
    have = {c for c, _n, _i in _rows(ctx)}
    return [c for c, t in (rt.flag("taken") or {}).items()
            if c in have and LEFTOVER_AFTER <= now - float(t) <= LEFTOVER_MAX]


def nodes(ctx, rt):
    """The unload when the bag is over FILL_AT of its places and a store is near (FULL_AT: within FAR), or the elder said
    so; one deed, all the bag can do without."""
    if getattr(ctx, "vid", None) is None:
        return
    body = ctx.body() or {}
    if not body.get("bag"):
        return
    used, cap = fill(body)
    if not cap:
        return
    st = _load(ctx.data, ctx.id)
    now = time.time()
    back = _came_back(ctx, rt, st)
    if back:
        st.setdefault("back", {})
        for c in back:
            st["back"][c] = now + BACK_KEEP
            st.get("put", {}).pop(c, None)
        st["back"] = {c: u for c, u in st["back"].items() if float(u) > now}
        _save(ctx.data, ctx.id, st)
        if rt is not None and hasattr(rt, "note"):
            try:
                rt.note("разгрузка: %s взято со склада снова — нужно делу, оставляю в сумке на 3 ч" % ", ".join(back))
            except Exception:      # noqa: BLE001
                pass
    word = word_for(ctx, st)
    share = used / float(cap)
    left = []
    if not word:
        if float(st.get("aside") or 0) > now or now - float(st.get("at") or 0) < AGAIN:
            return
        if share < FILL_AT:
            # A light bag: only what was taken from a store for a work that did not come (or went to another's hands) goes back
            left = leftover_codes(ctx, rt)
            if not left:
                return
    far = _store_dist(ctx)
    if far is None:
        if word:                        # no store known at all: nothing to do with the word
            st["word"] = word["at"]
            _save(ctx.data, ctx.id, st)
        return
    if far > FAR or (not word and share < FULL_AT and far > NEAR):
        return                          # later, nearer the stores
    if not word and now - float(st.get("checked") or 0) < CHECK_EVERY and st.get("checkedUsed") == used:
        return                          # looked a moment ago at this very bag: nothing worth the walk
    take, _why = lean(ctx, rt, released=left)
    if left:
        take = [(c, n) for c, n in take if c in left]
    if not take or (not word and not left and _places_freed(ctx, take) < MIN_FREE) or (left and _places_freed(ctx, take) < 1):
        if word:
            st["word"] = word["at"]
        else:
            st["checked"], st["checkedUsed"] = now, used
        _save(ctx.data, ctx.id, st)
        return
    imp = IMP_WORD if word else IMP_FULL if share >= FULL_AT else IMP_FILL
    yield imp, deed(ctx, take, word, used, cap, leftover=bool(left))


def deed(ctx, take, word=None, used=0, cap=0, leftover=False):
    import routine
    codes = [c for c, _n in take]
    what = ", ".join(dict.fromkeys(_ru(c) for c in codes[:6])) + (" и ещё %d" % (len(codes) - 6) if len(codes) > 6 else "")
    by = (" — %s просил(а)" % word["by"]) if word else ""
    argv = ["shed", "nodrop=true"] + (["report=true"] if word else []) + ["%s:%d" % (c, n) for c, n in take]
    word_at = word["at"] if word else None

    def done(r, c, msg, codes=codes, word_at=word_at):
        st = _load(c.data, c.id)
        now = time.time()
        st["at"] = now
        put = st.setdefault("put", {})
        for code in codes:              # (what stayed for no room is not taken back from a store: no «back» for it)
            put[code] = now
        st["put"] = {k: v for k, v in put.items() if now - float(v) < BACK_WINDOW}
        if word_at:
            st["word"] = word_at
        _save(c.data, c.id, st)
        if leftover:                    # (the agent is told: no question to a player where the leftovers go)
            try:
                r.note("разгрузка: взятое со склада под дело, которое не пригодилось (%s), вернула на склад сама" % what)
            except Exception:      # noqa: BLE001
                pass

    def failed(r, c, msg, word_at=word_at):
        st = _load(c.data, c.id)
        st["aside"] = time.time() + ASIDE
        st["at"] = time.time()
        if word_at:
            st["word"] = word_at
        _save(c.data, c.id, st)
    label = ("вернуть на склад лишнее, взятое под дело (%s)" % what) if leftover else         "разгрузка сумки (%d из %d мест)%s: на склад — %s" % (used, cap, by, what)
    return routine.Deed("bag-unload", label, argv,
                        ok=r"put [1-9]|placed [1-9]|stored|положил|сложил", done=done, fail=failed, night=True, quiet=True)


class busy:
    """One look at the bag at a time per ctx (unload_deed, bagjunk.shed_deed): a look asks the trees what the bag's things
    are for (bagjunk.needs → skilltree.ready), and a tree's way that would take something with the bag full asks for the
    bag's room again — from inside the look, down and down (23.11.2026 «Проба»: Лука's full bag and the big store's list
    stood the heads' loop of the whole service for over 15 minutes). Inside: `with busy(ctx) as again:` — again is True
    when a look is already running; the nested one answers «not now» (None)."""

    def __init__(self, ctx):
        self.ctx, self.again = ctx, bool(getattr(ctx, "_bag_busy", False))

    def __enter__(self):
        if not self.again:
            try:
                self.ctx._bag_busy = True
            except AttributeError:
                pass
        return self.again

    def __exit__(self, *exc):
        if not self.again:
            try:
                self.ctx._bag_busy = False
            except AttributeError:
                pass
        return False


def unload_deed(ctx, rt=None, keep=(), least=1):
    with busy(ctx) as again:
        return None if again else _unload_deed(ctx, rt, keep, least)


def _unload_deed(ctx, rt=None, keep=(), least=1):
    """The one unload of the bag for any caller that needs room now (a plan's step with a full bag — planroom; the smelt's
    fuel fetch): all the bag can do without but `keep` (item patterns the caller still takes) to the stores, never at the
    feet (`shed nodrop=true`) — a Deed, or None: nothing to unload (fewer than `least` places freed), or an unload failed
    within ASIDE (the stores full: the village's mark is set, stores_grow makes one more). Its done/fail keep the same
    record as the routine's own unload (brain/bagtidy.json: the pause after, the things taken back kept)."""
    st = _load(ctx.data, ctx.id)
    if float(st.get("aside") or 0) > time.time():
        return None
    take, _why = lean(ctx, rt, needs=keep)
    if not take or _places_freed(ctx, take) < least:
        return None
    used, cap = fill(ctx.body() or {})
    return deed(ctx, take, None, used, cap)
