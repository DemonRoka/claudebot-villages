"""The resident's tree of survival, one for the soul and the routine (docs/vs-thinktree-plan.md §4.2, §5–7; Пакет А,
eng-uroki 23.10). 23.10: «цель — развить НПС ровно настолько, чтобы они смогли самостоятельно выживать, если я
просто брошу их на сервер: создавая и находя себе еду. Сейчас они мрут как мухи». Survival is code, at the top of the
tree; the agent (the soul) decides growth, role, occupation, speech, and hears of survival only what came of it, a line.

Before: the hunger thresholds lay about in seven places (the mod 33 %, the soul 30/15 %, the routine 45/30 %,
villagewatch 20/2 %, deathloot 10 %, mind.urgent 10 %, the trek 25/15 %) and two food trees (routine.hunger,
occupation._feed_self) went their own ways. Now:

    SAT_* / HP_*            every threshold, here; the others import them
    stage(body)             «full» · «peckish» (< SAT_EAT) · «hungry» (< SAT_FEED) · «starving» (< SAT_STARVING) ·
                            «last» (< SAT_LAST, or under SAT_STARVING with health falling)
    food(ctx, rt, soul)     the subtree «Еда» Е1–Е12 (plan §5): what feeds it soonest from here, each a check → a deed →
                            aside on failure and the next one
    survival(ctx, rt, …)    the soul's nodes in order: 1 its things after death, 2/5 food, the neighbour fed (Е7 on the
                            giver's side), 6 night and worn out, 0 an order it broke off given back, 11 idle hands
    life(ctx, rt, …)        survival and the providers' nodes (Пакет Б: PROVIDERS, nodes(ctx, rt) → (importance, Deed)),
                            by importance, highest first
    urgent(ctx)             a node that breaks off a soul's order now (1, 2, 5 with food at hand) — soul_tick and the
                            routine look at it while the body is busy (А4: in a deed, every CHECK_EVERY)
    feeding(data, bot)      the body is at its own food: the soul's orders wait (bot.py)
    same_running(…)         a second roast / fish / cook while one runs: «уже делаю» (bot.py)
    pack_food(ctx, rt)      a deed taking food along before work farther than PACK_FAR (А3), None when the bag has it

A deed that must break off the body's order carries `force = True`: routine._start sends it without ifidle (the mod
then replaces the order), and the order it broke off (the soul's own, ids «a…») is kept in brain/interrupted.json and
given back by node 0 once the danger is over.
"""
import json
import jsonio
import math
import os
import re
import time

# ---- thresholds: shares of the mod's satiety (sat / satMax, satMax 1500) ----
# SAT_EAT, SAT_FEED, SAT_STARVING, SAT_LAST, SAT_TRAVEL, SAT_ALARM, SAT_ALARM_OFF, SAT_DYING, SAT_GIVE, SAT_LOOT_EAT,
# SAT_HANDS and SAT_FAR_SEARCH live in thresholds.py (28.11, stage В) with their comments; they stay here under the same names.
from thresholds import (SAT_EAT, SAT_FEED, SAT_STARVING, SAT_LAST, SAT_TRAVEL, SAT_ALARM, SAT_ALARM_OFF, SAT_DYING,  # noqa: E402,F401
                        SAT_GIVE, SAT_LOOT_EAT, SAT_HANDS, SAT_FAR_SEARCH)
TRAIL_HOME = 0.40       # far from the village with no food: home by its own trail from here (trailhome, №67)
HP_HURT = 0.30          # health share: hurt — food first (health comes back with a full belly)
CHECK_EVERY = 30        # seconds: a deed in progress looked over against nodes 1–6 (А4)
PACK_FAR = 64           # work farther than this from home: food along
PACK_MIN = 3            # ready pieces of food along
INTERRUPTED = "interrupted.json"
RESUME_WITHIN = 15 * 60

# Importance of the tree's own nodes in life() (plan §6); the providers' (Пакет Б) go between them by their own numbers.
IMP = {"loot": 10.0, "storm": 9.98, "storm-stay": 9.45, "night-shelter": 9.93, "night-stay": 9.46, "resume": 9.95, "last": 9.9, "hurt": 9.7, "starving": 9.6, "eat": 9.5, "hungry": 9.4, "give": 9.0,
       "elder": 8.5, "sleep": 8.0, "share": 7.5, "occupation": 7.0, "occupation-evening": 5.5, "hands": 1.0}
# Пакет Б (eng-proverka): nodes(ctx, rt) → (importance, Deed); bagjunk — лишнее из полной сумки, cellartree — сосуд в погребе на доску (25.10 Железный Брод)
# compost — гниль из сумки и из хранилищ с едой в компост у огорода, бочка компоста (26.10, eng-hozyain)
# woodpile — дрова в поленницу у склада, брошенные у огня дрова и брёвна подобрать (27.10, eng-polennica)
# storemove — склад на проходе к погребу опустошить ходками, поднять и поставить в другом месте (27.10, eng-perestavit)
PROVIDERS = ("villagefood", "hearthwork", "mind", "bagjunk", "cellartree", "compost", "woodpile", "storemove", "yard",
             "plotfence",         # plotfence — a wattle round every garden and orchard (09.11 «Житница» №77)
             "quarryplace",       # quarryplace — the soil quarry picked in a village without roles (№80)
             "cellarkeep",        # cellarkeep — the cellar's junk carried out, the cellar grown when its food places run low (15.11)
             "bagwear",           # bagwear — a bag lying in the bag is put on at once, for the soul too (14.11 «Проба» Путята)
             "bagtidy",           # bagtidy — the bag over 60 % of its places: what no work needs now to the store (16.11 «Проба» e170)
             "clayforms",         # clayforms — a begun clay form left on the ground finished (16.11 «Проба»: 26 by the stores)
             "firefood")          # firefood — finished food left in a fire's output taken off it and stored (16.11 «Проба» Зарево)
# What a hurt body (under HP_HURT) breaks off: the hunt, the mine, a scouting, a far walk (node 3; eng-zima's body
# reports {"type": "hurt"} and gives up a hunt itself).
DANGER_RX = re.compile(r"^(hunt|mine|dig|vein|minestep|prospect|scout|trip)\b|^seq\b.*(разведк|поход|охот|шахт|перегон)",
                       re.IGNORECASE)

# The deeds' keys (their aside, their claim): the routine's and the soul's names as they were before the one tree, so the
# set-asides and the panels' records go on (key(name, soul)).
KEYS = {"eat": ("eat-own", "instinct-eat"), "serve": ("serve-stew", "instinct-serve"), "cook": ("cook-meat", "instinct-cook"),
        "getfood": ("getfood", "instinct-getfood"), "neighbour": ("food-neighbour", "instinct-neighbour"),
        "forage": ("forage-hungry", "instinct-forage-hungry"), "fish": ("fish-hungry", "instinct-fish"),
        "hunt": ("hunt-hungry", "instinct-hunt"), "far": ("forage-far", "instinct-forage-far"),
        "nothing": ("want-food", "instinct-nothing"), "pack": ("pack-food", "pack-food"), "resume": ("resume-order", "resume-order"),
        "stew": ("stew-meal", "instinct-stew"), "bread": ("bread-hungry", "instinct-bread"),
        "rawstore": ("raw-from-store", "instinct-rawstore"), "ripe": ("ripe-bushes", "instinct-ripe-bushes"),
        "ring": ("forage-ring", "instinct-forage-ring"), "roots-far": ("roots-far-hungry", "instinct-roots-far"),
        "crock": ("crock-meal", "instinct-crock-meal")}
FEED_KEYS = tuple(k for name, pair in KEYS.items() if name not in ("pack", "resume", "nothing") for k in pair) + (
    "roots", "instinct-roast")


def key(name, soul):
    return KEYS[name][1 if soul else 0]
FEED_RX = re.compile(r"\b(eat|cook|roast|meal|stew|getfood|forage|campfire|fish|hunt)\b|готовк|жар|поесть|еда|инстинкт|"
                     r"похлёбк|каша|уху|блюд", re.IGNORECASE)
RAW_RX = r"^((redmeat|bushmeat|poultry)-raw|fishraw-.+|fish-raw|cattailroot|tuleroot|papyrusroot)$"
# The same kind of order as the one running (bot.py's «уже делаю»): its verb and the mod's «do» of the running task.
SAME = {"roast": ("roast", "seq"), "cook": ("roast", "seq"), "fish": ("fish",), "eat": ("eat",), "hunt": ("hunt",),
        "getfood": ("take", "seq"), "stew": ("roast", "seq", "meal")}


# ---- meals (02.11 голод ×1, пакет 2; docs/food-survival.md §2, §5) ----
# A meal from the pot feeds more than the roast (red meat 420 in a meal, 280 roasted; fish 375 / 200; grain 240, raw 60)
# and holds the hunger off a while: the body's EatMeal gives the game's loss delay (Hunger.cs; EntityBehaviorHunger —
# while a delay lasts the satiety does not fall). So the pot first wherever there is something for it; the roast is the
# way when there is no pot, nothing for it, or it starves (sooner).
POT_RX = r"^claypot-[a-z]+-fired$"
BOWL_RX = r"^bowl-[a-z]+-fired$"
MEAL_RX = r"^bowl-[a-z]+-meal$"
STEW_MEAT_RX = r"^(redmeat|poultry|fish)-raw$"
STEW_VEG_RX = (r"^(vegetable-(onion|turnip|carrot|cabbage|parsnip|pumpkin|cassava|bellpepper|fennel)|pickledvegetable-[a-z]+|"
               r"mushroom-(?!(?:flyagaric|earthball|deathcap|elfinsaddle|jackolantern|devilbolete|bitterbolete|devilstooth|golddropmilkcap|laughingjim|foolsconecap|sickener|funeralbell|pinkbonnet)\b)[a-z]+(-[a-z]+)*)$")      # (macros.STEW_VEG)
GRAIN_RX = r"^grain-[a-z]+$"
KIT_AGAIN = 900             # a pot or bowl the store did not give: not tried again for so long
PAUSE_EAT = 0.75            # before a far way a meal is eaten under this share (EatMeal eats only what the stomach takes,
                            # the rest stays in the bowl — nothing lost; the pause is by the share eaten, so not a crumb at
                            # a full belly: game-facts «Задержка голода от блюда»)


def _bag(ctx):
    try:
        return list(ctx.bag())
    except Exception:      # noqa: BLE001
        return []


def meal_servings(ctx):
    """Servings a pot would make of what the bag carries (macros.s_stew's order): meat and fish two a serving (a big whole
    fish cut with a knife first), else two vegetables, else grain two a serving; 0 — nothing for the pot."""
    meat = ctx.count(STEW_MEAT_RX)
    if meat < 2 and ctx.count(r"^knife-"):
        try:
            import fishcut
            meat += sum(fishcut.pieces(c) * n for c, n in _bag(ctx) if fishcut.big(c))
        except Exception:      # noqa: BLE001
            pass
    if meat >= 2:
        return min(6, meat // 2)
    if ctx.count(STEW_VEG_RX) >= 2:
        return 1
    try:
        grain = ctx.best(GRAIN_RX)[1]
    except Exception:      # noqa: BLE001
        grain = ctx.count(GRAIN_RX)
    return min(6, grain // 2)


def kit_in_bag(ctx):
    return bool(ctx.count(POT_RX)) and bool(ctx.count(BOWL_RX))


def kit_deed(ctx, rt, k):
    """The pot or bowls the bag lacks, from the village's store (the census sees them there), or None (none there, or the
    take set aside after a failure)."""
    if rt is not None and (rt.st.get("aside") or {}).get(k, 0) > time.time():
        return None
    try:
        import crafttrees
        for rx, n, word in ((POT_RX, 1, "котелок"), (BOWL_RX, 2, "миски")):
            if ctx.count(rx) or not crafttrees.stored_count(ctx, rx):
                continue
            d = crafttrees._store_rx(ctx, rx, n)
            if d is not None:
                d.key, d.label = k, "взять со склада %s — сварить блюдо" % word
                d.fail = _aside(k, KIT_AGAIN)
                return d
    except Exception:      # noqa: BLE001
        return None
    return None


def kit_at_hand(ctx):
    """The pot and a bowl in the bag, or the bag's missing ones in the village's store (the census)."""
    if kit_in_bag(ctx):
        return True
    try:
        import crafttrees
        return all(ctx.count(rx) or crafttrees.stored_count(ctx, rx) for rx in (POT_RX, BOWL_RX))
    except Exception:      # noqa: BLE001
        return False


def meal_deeds(ctx, rt, k, label, done=None):
    """A meal cooked of the bag's things: the pot and a bowl taken from the store first when the bag lacks them, then
    `stew`; nothing when there is nothing for the pot or no pot to be had (the caller roasts)."""
    if meal_servings(ctx) < 1 or (rt is not None and (rt.st.get("aside") or {}).get(k, 0) > time.time()):
        return
    if not kit_in_bag(ctx):
        d = kit_deed(ctx, rt, k + "-kit")
        if d is not None:
            yield d
        return
    R = _routine()
    if R.pot_fuel_short(ctx):
        # the pot's fuel first, else the stew fails «I need 8 firewood» again and again (14.11 Ярополк)
        d = R.pot_fuel_deed(ctx, "на котёл: сварить из сырого")
        if d is not None:
            yield d
        return
    try:                    # (the kinds nearest to rot first — 09.11)
        import foodstock
        what = foodstock.stew_what(ctx)
    except Exception:      # noqa: BLE001
        what = []
    yield R.Deed(k, label, ["stew"] + what, night=True, ok=r"cooked|served", quiet=True, done=done,
                          fail=_aside(k, 900))


def pause_meal(ctx, rt=None):
    """Before a far way (a scouting, a trek, a hunt): a meal eaten for its pause — while its delay lasts the satiety does
    not fall (players eat a meal before a long trip, not at the threshold); a meal cooked of the bag's things first when
    there is none; None — nothing to do (full enough, no meal, nothing to cook)."""
    f = share(ctx.body() or {})
    if f is None or f >= PAUSE_EAT:
        return None
    aside = (rt.st.get("aside") or {}) if rt is not None else {}
    if ctx.count(MEAL_RX):
        if aside.get("pause-meal", 0) > time.time():
            return None
        return _routine().Deed("pause-meal", "поесть блюдо перед дорогой — оно держит голод в пути", ["eat", "what=bowl-"],
                               ok=r"^ate ", quiet=True, fail=_aside("pause-meal", 600))
    if not kit_in_bag(ctx):
        return None

    def cooked(r, c, msg):
        r.st.setdefault("aside", {})["pause-stew"] = time.time() + 1800
    for d in meal_deeds(ctx, rt, "pause-stew", "сварить блюдо перед дорогой", done=cooked):
        return d
    return None


def _routine():
    import routine
    return routine


def _roots_ok(ctx):
    """Roots dug only as the last resort (eating.roots_ok: the reeds do not grow back by themselves — 12.11)."""
    try:
        import eating
        return eating.roots_ok(ctx)
    except Exception:      # noqa: BLE001
        return False


def _autopilot_eats(ctx, rt=None):
    """The body and the autopilot eat for it now (eating.py: its agent away and the fallback on)."""
    try:
        import eating
        return eating.autopilot_eats_ctx(ctx, rt)
    except Exception:      # noqa: BLE001
        return False


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def share(body):
    """sat / satMax, or None when the body says nothing."""
    sat, top = (body or {}).get("sat"), (body or {}).get("satMax")
    if sat is None or not top:
        return None
    return max(0.0, float(sat) / float(top))


def hp_share(body):
    hp, top = (body or {}).get("hp"), (body or {}).get("hpMax")
    return float(hp) / float(top) if hp is not None and top else None


def stage(body, hp_fell=False):
    """The step of hunger: full, peckish, hungry, starving, last."""
    f = share(body)
    if f is None:
        return "full"
    if f < SAT_LAST or (f < SAT_STARVING and hp_fell):
        return "last"
    if f < SAT_STARVING:
        return "starving"
    if f < SAT_FEED or (f < SAT_EAT and (hp_share(body) or 1.0) < HP_HURT):
        return "hungry"
    if f < SAT_EAT:
        return "peckish"
    return "full"


def _hp_fell(rt, body):
    """Health lower than at the last look (kept on rt's flags): starving bodies lose health — the last chance."""
    if rt is None or body.get("hp") is None:
        return False
    flags = rt.st.setdefault("flags", {})
    was = flags.get("life-hp")
    flags["life-hp"] = float(body["hp"])
    return was is not None and float(body["hp"]) < float(was) - 0.2


def _tell(rt, text, soul):
    """What came of it, a line: a soul hears it (social.tell), the routine notes it."""
    if rt is None:
        return
    if soul:
        try:
            import social
            social.tell(rt.data, rt.id, text, what="instinct")
            return
        except Exception:      # noqa: BLE001
            pass
    try:
        rt.note(text)
    except Exception:      # noqa: BLE001
        pass


def _words(msg):
    try:
        import occupation
        return occupation.words(msg)
    except Exception:      # noqa: BLE001
        return str(msg or "")[:160]


GROUND_STICKS = "instinct-sticks-ground"     # the sticks lying round about picked up (nothing there: not again for 30 min)


def routine_sticks_keep():
    """The sticks a firestarter takes (routine.STICKS_KEEP, the ones a roast leaves unburnt)."""
    return int(_routine().STICKS_KEEP)


def light_sticks(ctx):
    """Sticks the fire's lighting takes, as the game's grid recipes have it: a firestarter (2 sticks and dry grass,
    firestarter.json «GS,S_») while none is carried, and a torch (a stick and dry grass) while none is carried. Fuel is
    peat and logs (12.11); other work fetches the sticks it takes itself (gather)."""
    need = 0 if ctx.count(r"^firestarter") else routine_sticks_keep()
    if not ctx.count(r"^torch-"):
        need += 1
    return need


def _aside(key, secs, say=None, soul=False):
    def fn(r, c, msg):
        r.st["aside"][key] = time.time() + secs
        if say:
            _tell(r, say % _words(msg), soul)
    return fn


def _told(text, soul):
    return lambda r, c, msg: _tell(r, text % _words(msg), soul)


def _picked(ctx, pos):
    """The village found nothing to forage round here lately (foragespots.py: 03.11 прогон ×1, 29 «nothing to forage»)."""
    try:
        import foragespots
        return foragespots.empty(ctx.data, pos[0], pos[-1])
    except Exception:      # noqa: BLE001
        return False


def _forage_failed(pos, then):
    """A forage's fail hook: an empty look noted for the village (foragespots), then the deed's own set-aside."""
    if not pos:
        return then
    import foragespots
    return foragespots.failed(pos[0], pos[-1], then)


def _ask_village(ctx, rt, soul, pct):
    """Е6½: the village's residents carry food over their own few, anywhere — asked on the board at once (their bodies
    give it: routine.gives, the soul's «отдать по просьбе»), while it looks about itself (25.10 Железный Брод: Мирослав
    hungry by the empty store, «ягоды рядом не берутся», Лада 250 m off with 27 roasted pieces)."""
    R = _routine()
    wants = (getattr(ctx, "view", None) or {}).get("wants") or []
    if any(str(w.get("for")) == str(ctx.id) and w.get("item") == "food" for w in wants):
        return
    import skilltree
    who = skilltree.holders(ctx, R.FOOD.pattern, R.SHORT_KEEP)
    if not who:
        return
    names = ", ".join("%s ×%d" % (h[0], h[2]) for h in who[:3])

    def ask(c, rt=rt, names=names):
        import village
        village.post_want(c.data, c.id, c.name(c.id), "food", 3, "голоден")
        _tell(rt, "Голод %d %%: в хранилищах тело еды не нашло — попросил у соседей на доске" % pct, soul)
    yield R.Deed(key("nothing", soul), "попросить еды у соседей", fn=ask, night=True)      # (whose bag holds it: not said)


def _neighbour_with_food(ctx, far=64):
    """(name, distance) of the nearest resident within far who carries ready food beyond its own keep, or None."""
    R = _routine()
    pos = ctx.pos()
    best = None
    for r in ctx.residents():
        if r == ctx.id:
            continue
        b = ctx.body(r) or {}
        p = ctx.pos(r)
        if b.get("alive") is False or not (pos and p):
            continue
        d = math.dist([pos[0], pos[-1]], [p[0], p[-1]])
        if d > far:
            continue
        mine = share(b) or 0.0
        if ctx.count(R.FOOD.pattern, r) <= (1 if mine >= 0.5 else 2):
            continue
        if best is None or d < best[1]:
            best = (ctx.name(r), d)
    return best


# ---- Е1–Е12: the subtree «Еда» ----

def _tree_step(ctx, rt, tid, n, k, label, done=None, fail=None):
    """The step of a tree of skills (skilltree.step — the one roast, getfood, fish, hunt there is), under the survival
    tree's own key and words; None when the tree has no step now."""
    try:
        import skilltree
        d = skilltree.step(ctx, rt, tid, n)
    except Exception:      # noqa: BLE001
        return None
    if d is None:
        return None
    d.key, d.label = k, label
    if done is not None:
        d.done = done
    if fail is not None:
        before = d.fail

        def both(r, c, msg, before=before, fail=fail):
            if before:
                before(r, c, msg)
            fail(r, c, msg)
        d.fail = both
    return d

def _crock_meal(ctx, rt, soul, pct, mark, force):
    try:
        import foodstock
        ds = foodstock.eat_deeds(ctx, rt, key("crock", soul), pct)
    except Exception:      # noqa: BLE001
        ds = []
    for d in ds:
        yield mark(d, force)


def food(ctx, rt, soul=True, st=None):
    """What feeds it soonest from here (plan §5), in order; each with its aside. st: the step of hunger (stage())."""
    R = _routine()
    Deed = R.Deed
    b = ctx.body() or {}
    st = st or stage(b, _hp_fell(rt, b))
    if st == "full":
        return
    f = share(b) or 0.0
    pct = int(f * 100)
    force_bag = st in ("starving", "last")      # what is in the bag: eaten or roasted now, whatever the body did
    # (and hungry while the body only waits for the game — a pit smouldering, a kiln: every food deed goes in its place,
    # 08.11 «Брод» №61; the deed takes its step up again itself)
    force_all = st == "last" or (st in ("hungry", "starving") and bool(WAITING_RX.search(str(b.get("task") or ""))))

    def mark(d, force):
        if force:
            d.force = True
        return d
    has_ready = ctx.count(R.FOOD.pattern)
    # Е1 ready food in the bag
    if has_ready:
        k = key("eat", soul)
        yield mark(Deed(k, "поесть своё — голод %d%%" % pct, ["eat"], night=True, ok=r"^ate ", quiet=True,
                        done=_told("Голод %d %%%%: поел своё — %%s" % pct, soul), fail=_aside(k, 600)), force_bag)
    # Е2 a stew in the pot and a bowl
    if ctx.count(r"^claypot-[a-z]+-cooked") and ctx.count(r"^bowl-[a-z]+-fired$"):
        k = key("serve", soul)
        yield mark(Deed(k, "наложить похлёбку — голод %d%%" % pct, ["meal", "serve=true"], night=True,
                        quiet=True, fail=_aside(k, 600)), force_bag)
    # Е2¼ a crock of a meal carried: a bowl of it (foodstock; a bowl from the store when the bag has none)
    if not has_ready:
        try:
            import villagefood
            carried = bool(villagefood.filled_crocks(ctx))
        except Exception:      # noqa: BLE001
            carried = False
        if carried:
            yield from _crock_meal(ctx, rt, soul, pct, mark, force_bag)
    # Е2½ a meal in the pot of the bag's raw things — meat, fish, grain (02.11 голод ×1, пакет 2): the pot and a bowl taken
    # from the store when the bag lacks them; the roast below is the way when there is no pot or nothing for it, and
    # starving — sooner
    if not has_ready and st in ("peckish", "hungry"):
        for d in meal_deeds(ctx, rt, key("stew", soul), "сварить блюдо в котелке — голод %d%%" % pct,
                            done=_told("Голод %d %%%%: сварил блюдо — %%s" % pct, soul)):
            yield d
    # Е3–Е5 raw of its own: to the hearth / a burning fire / its own fire (macros.s_cook: the village's hearth first, else
    # the board's campfire, else a fire of its own built and lit)
    # — only what the pot does not take, with a pot to be had (09.11: «жарить можно только мясо дичи, из которого
    # нельзя приготовить кашу»; foodstock.roast_argv); starving, or the pot's way failed — whatever is raw
    try:
        import foodstock
        aside = (rt.st.get("aside") or {}) if rt is not None else {}
        failing = any(aside.get(key("stew", soul) + s, 0) > time.time() for s in ("", "-kit"))
        roast = foodstock.roast_argv(ctx, starving=st in ("starving", "last"), pot_failing=failing)
    except Exception:      # noqa: BLE001
        roast = ["cook"]
    if not has_ready and ctx.count(R.RAW_MEAT) and roast:
        code, n = ctx.best(R.RAW_MEAT)
        k = key("cook", soul)
        if len(roast) > 1:
            d = Deed(k, "пожарить %s (в котелок не идёт) — голод %d%%" % (roast[1][5:], pct), roast, night=True,
                     ok=r"roasted (?!nothing)", quiet=True, fail=_aside(k, 300))
        else:
            d = _tree_step(ctx, rt, "жареное", 1, k, "пожарить сырое (%s ×%d) — голод %d%%" % (code, n, pct),
                           done=_told("Голод %d %%%%: пожарил сырое — %%s" % pct, soul),
                           fail=_aside(k, 300, "Голод %d %%%%: пожарить не вышло — %%s" % pct, soul))
        if d is not None:
            yield mark(d, force_bag)
        if rt is not None and (rt.st.get("aside") or {}).get(k, 0) > time.time():
            # Е5: the roast failed (no fire, no firestarter, no firewood): the tree «огонь» — its own fire, its need first
            import skilltree
            for d in _safe(rt, "огонь", skilltree.run(ctx, rt, "огонь", 1)):
                yield mark(d, force_bag)
    if not has_ready and ctx.count(R.ROOTS):
        for d in R.roots_food(ctx, 4):
            if d is not None:
                yield mark(d, force_bag)
    # Е5½ far from the village with nothing to eat: home by its own trail first, whatever took it there (08.11 «Брод» №67:
    # Забава 330 m out at 26 %, the store's walk «caught on the way» — trailhome keeps the way it came); peckish under
    # TRAIL_HOME already, as the trek of №64: the way back is long
    # — only while there is food at home (08.11 «Брод» №71: the stores empty, the trail walked them back to nothing while
    # ripe berries lay 150 m east; with none at home the food is looked for where it is, below)
    if not has_ready and (st != "peckish" or f < TRAIL_HOME) and not _neighbour_with_food(ctx) and store_food(ctx):
        try:
            import trailhome
            d = trailhome.deed(ctx, rt, pct)
        except Exception:      # noqa: BLE001
            d = None
        if d is not None:
            yield mark(d, force_all or force_bag)
    if st == "peckish":
        # (the rest when it is hungry: a peckish one is not sent off to the store) — but with none in the bag and none
        # in the store it asks the village now, before it is hungry (25.10 Железный Брод: Мирослав at 39 %)
        if not has_ready and not store_food(ctx):
            yield from _ask_village(ctx, rt, soul, pct)
        return
    if has_ready:
        return
    # Е6 the village's store (macros.s_getfood makes a place in a full bag first; «my bag is full» all the same — tried
    # again in 2 minutes, not 20: 01.11 Железный Брод №34, Будимир starving by a store of ~60 pieces)
    k = key("getfood", soul)
    long_aside, short_aside = _aside(k, 1200), _aside(k, 120)

    def store_failed(r, c, msg, long_aside=long_aside, short_aside=short_aside):
        (short_aside if re.search(r"bag is full", str(msg or "")) else long_aside)(r, c, msg)
    d = _tree_step(ctx, rt, "готовое", 4, k, "взять еду со склада — голод %d%%" % pct, fail=store_failed)
    if d is not None:
        d.night = True
        yield mark(d, force_all)
    # Е6¼ the village's stock: a crock of a meal from the cellar into a bowl (09.11: «набирать потом её
    # тарелками из них»), before raw is taken from the store to be cooked
    yield from _crock_meal(ctx, rt, soul, pct, mark, force_all)
    # Е6½ no ready food there, raw meat or fish (grain with a pot at hand) in the stores: taken, the next look cooks it —
    # a meal, else the roast (02.11 пакет 2: a hungry one went foraging past a store of raw meat)
    if not ctx.count(R.RAW_MEAT) and not ctx.count(GRAIN_RX):
        k = key("rawstore", soul)
        if rt is None or (rt.st.get("aside") or {}).get(k, 0) <= time.time():
            try:
                import crafttrees
                rx = R.RAW_MEAT + ("|" + GRAIN_RX if kit_at_hand(ctx) else "")
                d = crafttrees._store_rx(ctx, rx, 4) if crafttrees.stored_count(ctx, rx) else None
            except Exception:      # noqa: BLE001
                d = None
            if d is not None:
                d.key, d.label, d.night = k, "взять со склада сырое, сварить или пожарить — голод %d%%" % pct, True
                d.fail = _aside(k, 900)
                yield mark(d, force_all)
    yield from _ask_village(ctx, rt, soul, pct)
    try:
        bag_full = ctx.used() >= 16
    except Exception:      # noqa: BLE001
        bag_full = False
    if bag_full and store_food(ctx):
        # A full bag and food in the stores: the store is the way (with a place made), not roots, grass, fish or game —
        # all «my bag is full; got nothing» (01.11 Железный Брод №34: Будимир dug cattail roots and mowed reeds 20 times
        # at satiety 310 with a full bag, ~60 pieces in the baskets)
        return
    # Е7 a neighbour near with food over its need: go to it — its own tree feeds the hungry beside it (feed_hungry)
    nb = _neighbour_with_food(ctx)
    if nb:
        k = key("neighbour", soul)
        yield mark(Deed(k, "к %s — попросить еды, голод %d%%" % (nb[0], pct), ["come", "player=" + nb[0]],
                        quiet=True, fail=_aside(k, 300)), force_all)
    # Е7½ grain in the bag and no pot for it (Е2½ took it if there was): bread at the village's quern and clay oven
    # (crafttrees «хлеб»; 300 a grain against 60 raw)
    if ctx.count(GRAIN_RX) >= 2:
        k = key("bread", soul)
        d = _tree_step(ctx, rt, "хлеб", min(8, ctx.count(GRAIN_RX)), k, "испечь хлеб из своего зерна — голод %d%%" % pct,
                       done=_told("Голод %d %%%%: испёк хлеб — %%s" % pct, soul), fail=_aside(k, 1800))
        if d is not None:
            yield mark(d, force_all)
    # Е8 what grows about: roots dug (with nothing in the bag), ripe things gathered
    if not ctx.count(R.ROOTS):
        for d in R.roots_food(ctx, 4):
            if d is not None:
                yield mark(d, force_all)
    k = key("forage", soul)
    here = ctx.pos() if hasattr(ctx, "pos") else None
    if not (here and _picked(ctx, here)):   # (a place the village found picked over lately: fish, game, farther next)
        yield mark(Deed(k, "поискать съедобное вокруг — голод %d%%" % pct, ["forage", "what=all", "r=48", "n=8"],
                        ok=r"foraged \S+ x\d", quiet=True,
                        fail=_forage_failed(here, _aside(k, 1800 if not soul else 900))), force_all)
    # Е8½ ripe berries the village remembers, up to ripebush.R off (08.11 «Брод» №71: 25 ripe bushes 85–250 m out in the
    # village's memory, the stores empty, four at 0–28 % by the fire — hunger leads to the food, it does not keep it home)
    try:
        import ripebush
        d = ripebush.deed(ctx, key("ripe", soul), "голод %d%% — к спелым ягодам" % pct)
    except Exception:      # noqa: BLE001
        d = None
    if d is not None:
        yield mark(d, force_all)
    # Е9 fish: the village's fisher's way (fishwork) or a rod of its own
    if rt is not None and getattr(ctx, "vid", None) is not None:
        try:
            import fishwork
            for d in fishwork.plan(ctx, rt):
                yield mark(d, force_all)
        except Exception:      # noqa: BLE001
            pass
    k = key("fish", soul)                   # (a rod of its own: the tree «улов» — fishingpole-, not «fishingrod»)
    d = _tree_step(ctx, rt, "улов", 3, k, "наловить рыбы — голод %d%%" % pct,
                   done=_told("Голод %d %%%%: наловил — %%s" % pct, soul), fail=_aside(k, 1200))
    if d is not None:
        yield mark(d, force_all)
    # Е10 small game with a knife or a spear (which beast: the mod's hunt and Пакет Г)
    # No weapon and a knife: the spear is made first (flint, or another hard stone the body knows — 19.11 «Проба»: «лука нет,
    # на охоту не выйду»; no bow is no reason), then the hunt
    if ctx.has("knife") and not ctx.count(r"^(spear-|bow-|sling)") and rt is not None:
        try:
            import huntwork
            for d in huntwork.spear_deeds(ctx, rt)[:1]:
                d.key, d.label = key("spear", soul), "сделать копьё для охоты — голод %d%%" % pct
                yield mark(d, force_all)
        except Exception:      # noqa: BLE001
            pass
    if ctx.has("knife") or ctx.count(r"^spear-"):
        k = key("hunt", soul)
        d = _tree_step(ctx, rt, "дичь", 3, k, "поохотиться — голод %d%%" % pct, fail=_aside(k, 1800))
        if d is not None:
            yield mark(d, force_all)
        if rt is not None:
            try:
                import huntwork
                for d in huntwork.plan(ctx, rt):
                    yield mark(d, force_all)
            except Exception:      # noqa: BLE001
                pass
    # Е11 farther afield — at any satiety (08.11 «Брод» №71: under SAT_FAR_SEARCH it stayed by the empty store and
    # starved; hunger leads to the food): round here wider, then a spot on the rings round the village (villagefood.far_spot:
    # 40–160 m, each resident its own side, the empty ones passed over), the reeds' roots up to 200 m
    k = key("far", soul)
    yield mark(Deed(k, "поискать съедобное подальше — голод %d%%" % pct, ["forage", "what=all", "r=96", "n=8"],
                    ok=r"foraged \S+ x\d", quiet=True, fail=_forage_failed(here, _aside(k, 1800))), force_all)
    try:
        import foragespots
        import villagefood
        spot = villagefood.far_spot(ctx) if ctx.center() else None
    except Exception:      # noqa: BLE001
        spot = None
    if spot is not None:
        x, z, where = spot
        k = key("ring", soul)
        yield mark(Deed(k, "поискать съедобное %s — голод %d%%" % (where, pct),
                        ["forage", "what=all", "x=%d" % x, "z=%d" % z, "r=32", "n=12"], ok=r"foraged \S+ x\d", quiet=True,
                        fail=foragespots.failed(x, z, _aside(k, 60)), done=foragespots.done(x, z)), force_all)
    if not ctx.count(R.ROOTS) and (ctx.has("knife") or ctx.has("scythe")) and _roots_ok(ctx):
        k = key("roots-far", soul)
        yield mark(Deed(k, "корни рогоза подальше — голод %d%%" % pct, ["roots", "n=8", "r=200"],
                        ok=r"dug [1-9]|mowed [1-9]", quiet=True, fail=_aside(k, 1800)), force_all)
    # Е12 nothing anywhere: said once, and asked on the board
    wants = (getattr(ctx, "view", None) or {}).get("wants") or []
    if not any(w.get("for") == ctx.id and w.get("item") == "food" for w in wants):
        def nothing(c, rt=rt):
            import village
            village.post_want(c.data, c.id, c.name(c.id), "food", 2, "голоден")
            flags = rt.st.setdefault("flags", {}) if rt is not None else {}
            if rt is not None and time.time() - _num(flags.get("life-nothing")) > 1800:
                flags["life-nothing"] = time.time()
                _tell(rt, "Голод %d %%: еды нет ни в сумке, ни на складе, ни вокруг — попросил на доске" % pct, soul)
        yield Deed(key("nothing", soul), "попросить еды", fn=nothing, night=True)


# ---- the soul's tree ----

def _night_rest(ctx, rt, alive):
    """Node 6: dead tired at night — its own bed, else asleep where it stands (the edges lower while the soul answers)."""
    R = _routine()
    try:
        import occupation
        import workrest
        slot, rest, _, m = workrest.needs(ctx)
    except Exception:      # noqa: BLE001 — no character: no tiredness to tell
        return
    if m is not None and m.off("rest"):
        return
    if rest < (occupation.EXHAUSTED if alive else occupation.WEARY) and ctx.night():
        import beds
        bed = beds.bed_of(ctx.data, ctx.id)
        if bed:
            yield R.Deed("instinct-sleep", "инстинкт: спать в своей кровати — валюсь с ног",
                         ["sleep", "bed=%d,%d,%d" % tuple(bed), "until=6"], night=True, ok=r"morning came|got up",
                         fail=_aside("instinct-sleep", 1800))
        yield R.Deed("instinct-rest", "инстинкт: уснуть, где стою — валюсь с ног", ["rest", "until=6"], night=True,
                     quiet=True)


def idle_hands(ctx, rt, frac=None):
    """Node 11, by day, the body idle past the soul's two «без дела» turns (21.10: «стоят без дела… чтобы
    занимались большую часть делами выживания»): raw meat roasted, food looked for when the belly is half empty,
    sticks picked up for a fire. frac: its satiety share (else from its body)."""
    R = _routine()
    if frac is None:
        frac = share(ctx.body() or {})
    # Asked the neighbours on the board and the answer not come: it waits where it is (09.11 «Житница» №75: Будимир's
    # «погреб» asked clay ×36 and sticks ×32 of Забава, Лада, Тихомир — and went off hunting and planting meanwhile; the
    # givers hand over only to one idle, waiting or resting — routine.gives / handoffs.can_receive — so nothing came)
    try:
        import skilltree
        wait_for = skilltree.awaited(ctx, rt)
    except Exception:      # noqa: BLE001
        wait_for = []
    if wait_for:
        # Not a wait on the spot when the hands can get the thing themselves, or far from home (14.11 «Проба» Путята stood
        # 150–200 m out «жду сухую траву»): awaitwork.deeds — the own trip, else home first, else it stands as before.
        try:
            import awaitwork
            own = awaitwork.deeds(ctx, rt, skilltree.awaited_ids(ctx, rt))
        except Exception:      # noqa: BLE001
            own = []
        if own:
            yield from own
            return
        yield R.Deed("instinct-await-give", "жду, пока соседи отдадут: %s — стою, чтобы передали" % ", ".join(wait_for[:3]),
                     ["wait", "sec=60"], night=True, quiet=True)
        return
    # (the pot first: a meal of the bag's raw things, the pot and a bowl from the store — 02.11 пакет 2; then the roast;
    # 09.11: fresh raw kept not — into the pot at once, the village short: the whole pot into crocks, foodstock)
    pot = []
    try:
        import foodstock
        pot = foodstock.cook_deeds(ctx, rt, prefix="instinct-pot")
    except Exception:      # noqa: BLE001
        foodstock = None
    yield from pot
    meals = list(meal_deeds(ctx, rt, "instinct-stew", "руки сами: сварить блюдо из сырого, что в сумке"))
    yield from meals
    try:                    # (the roast: only what the pot does not take, with a pot to be had — foodstock.roast_argv)
        roast = foodstock.roast_argv(ctx, pot_failing=meal_servings(ctx) >= 1 and not pot and not meals) \
            if foodstock is not None else ["cook"]
    except Exception:      # noqa: BLE001
        roast = ["cook"]
    if roast and (ctx.count(R.RAW_MEAT) or ctx.count(R.ROOTS)):
        yield R.Deed("instinct-roast", "руки сами: пожарить сырое, что в сумке%s" % (
            " (%s — в котелок не идёт)" % roast[1][5:] if len(roast) > 1 else ""), roast, fail=_aside("instinct-roast", 900))
    here = ctx.pos() if hasattr(ctx, "pos") else None
    if (frac if frac is not None else 1.0) < SAT_HANDS and not ctx.count(R.FOOD.pattern) and not (here and _picked(ctx, here)):
        yield R.Deed("instinct-forage", "руки сами: поискать съедобное вокруг — живот пустеет",
                     ["forage", "what=all", "r=32", "n=12"], ok=r"foraged \S+ x\d",
                     fail=_forage_failed(here, _aside("instinct-forage", 900)))
    have, need = int(ctx.count(r"^stick$") or 0), light_sticks(ctx)
    if have < need:
        # Only what lighting takes (12.11: fuel is peat and logs, sticks are for lighting) — before, 16 whenever
        # under 8: 16.11 «Проба» e158 Гостомысл took 16 from the store and put them back ×9 in an hour. In a player's order:
        # the village's store (15.11 e130: five residents walked to groves with «no reachable leaves» while the store held
        # sticks), the sticks lying round about, then a grove (stickwork: a known one, else trees found up to 512 m off).
        rt = getattr(ctx, "rt", None)
        d = R.from_store(ctx, "stick", need - have) if rt is not None else None
        ground = d is None and (rt is None or (rt.st.get("aside") or {}).get(GROUND_STICKS, 0) <= time.time())
        if ground:
            yield R.Deed(GROUND_STICKS, "руки сами: подобрать палки, что лежат рядом (для огня)",
                         ["pickup", "what=stick", "r=16"], ok=r"picked up .*stick", fail=_aside(GROUND_STICKS, 1800))
        else:
            d = d or R.gather_land(ctx, "stick", need - have)
        if d is not None:
            d.key, d.label = "instinct-sticks", "руки сами: подобрать палки для огня"
            # its own failure too (stickwork.reject: the grove that had no reachable leaves kept off for half an hour) —
            # replaced, the same grove was walked to again and again (14.11 e74/e92: Василиса «no reachable» ×4)
            own, later = d.fail, _aside("instinct-sticks", 1200)

            def failed(r, c, msg, own=own, later=later):
                if own is not None:
                    own(r, c, msg)
                later(r, c, msg)
            d.fail = failed
            yield d
    # What the village lacks most, from its board (firewood, dry grass, clay, sticks, logs, roots — commonboard): the hands'
    # work while a goal waits for a neighbour or a kiln (07.11 «Брод», замер живости №3: Мирослав 92 % пусто — the goal
    # waited half an hour for 11 charcoal from Милава, Будимир 14 min for flints; the hands had nothing but sticks).
    try:
        import commonboard
        for d in commonboard.deeds(ctx, rt, hands=True):
            yield d
    except Exception:      # noqa: BLE001 — a board half read: no hands from it this look
        return


def survival(ctx, rt, soul=True, alive=True, hands_after=None):
    """The soul's body, every look: its tree's nodes in order (plan §4.2), each node's deeds in its own order.
    hands_after: seconds idle by day before idle hands (node 11); None — no idle hands."""
    for _, d in _survival(ctx, rt, soul, alive, hands_after):
        yield d


def _safe(rt, name, gen):
    """A node's deeds; a node broken (a half-written state, a missing field) is left out with a note — the tree goes on."""
    try:
        for x in gen:
            yield x
    except Exception as ex:      # noqa: BLE001
        if rt is not None:
            try:
                rt.note("дерево: узел «%s» — %s: %s" % (name, type(ex).__name__, str(ex)[:120]))
            except Exception:      # noqa: BLE001
                pass


def _one(fn, *a):
    d = fn(*a)
    if d is not None:
        yield d


def hurt_home(ctx, rt):
    """Node 3: hurt under HP_HURT and far from the village's hearth by day — back to it (health returns with a full belly,
    by the fire; eng-zima's body gives up a hunt itself when hurt). Food first is the stage's (stage() counts hurt)."""
    b = ctx.body() or {}
    if (hp_share(b) or 1.0) >= HP_HURT or sleep_night(ctx):  # (no sleep: the night is for work — 17.11 №3)
        return
    try:                                    # in a temporal storm the hearth is out in the open: indoors first (stormshelter)
        import stormwatch
        if stormwatch.dangerous(ctx.data, ctx.id):
            return
    except Exception:      # noqa: BLE001
        pass
    import village
    h = village.hearth_of(ctx.board, ctx.vid) if getattr(ctx, "board", None) is not None and getattr(ctx, "vid", None) is not None else None
    pos = ctx.pos()
    if not h or not pos or math.dist([pos[0], pos[-1]], [h[0], h[-1]]) <= 16:
        return
    yield _routine().Deed("instinct-hurt-home", "ранен — к очагу деревни", ["travel", "%d,%d,%d" % tuple(h)],
                          night=True, quiet=True, fail=_aside("instinct-hurt-home", 1800))


def _survival(ctx, rt, soul, alive, hands_after):
    R = _routine()
    try:                                    # the way out of the village, kept for the walk home (trailhome, №67)
        import trailhome
        trailhome.note(ctx, rt)
    except Exception:      # noqa: BLE001
        pass
    import deathloot                        # 1: its things before they vanish (deathloot gives way to eating)
    for d in _safe(rt, "вещи после смерти", _one(deathloot.deed, ctx, rt)):
        if deathloot.urgent(ctx):
            d.force = True
        yield IMP["loot"], d
    import stormshelter                     # the temporal storm: indoors till it passes (25.11 «Проба» massacre)
    for d in _safe(rt, "буря", _one(stormshelter.deed, ctx, rt)):
        if stormshelter.urgent(ctx):
            d.force = True
        # to the roof before all but the things; once under it, the wait gives way to food (the body eats indoors)
        yield (IMP["storm-stay"] if d.key == "instinct-storm-stay" else IMP["storm"]), d
    import nightwatch                       # a hostile night with a creature near: to a roof, the hearth, the neighbours (29.11)
    for d in _safe(rt, "ночь", _one(nightwatch.deed, ctx, rt)):
        if nightwatch.urgent(ctx, rt):
            d.force = True
        yield (IMP["night-stay"] if d.key == "instinct-night-stay" else IMP["night-shelter"]), d
    b = ctx.body() or {}
    st = stage(b, _hp_fell(rt, b))
    for d in _safe(rt, "вернуть прерванное", _one(resume_deed, ctx, rt, st)):       # 0: the order given back
        yield IMP["resume"], d
    imp = {"last": IMP["last"], "starving": IMP["starving"], "hungry": IMP["hungry"], "peckish": IMP["eat"]}.get(st)
    # (12.11: «тело не должно есть автоматически» — what to eat or cook is the agent's; the subtree «Еда» runs
    # only on the fallback, its agent away and claudebots/autopilot-eats.json on — eating.py)
    if imp and _autopilot_eats(ctx, rt):
        for d in _safe(rt, "еда", food(ctx, rt, soul, st)):
            yield imp, d
    for d in _safe(rt, "ранен", hurt_home(ctx, rt)):
        yield IMP["hurt"], d
    for d in _safe(rt, "накормить соседа", R.feed_hungry(ctx)):    # Е7, the giver's side: a hungry one near is fed
        yield IMP["give"], d
    if soul:                                # what a neighbour asked on the board and it has to spare (the routine's gives;
        for d in _safe(rt, "отдать по просьбе", R.gives(ctx, own_tool=True)):   # skilltree «у соседа»), before its occupation
            yield IMP["share"], d
    for d in _safe(rt, "ночь и без сил", _night_rest(ctx, rt, alive)):
        yield IMP["sleep"], d
    since = (rt.st.get("flags") or {}).get("idle-since") if rt is not None else None
    if hands_after is not None and since and time.time() - _num(since) >= hands_after and not sleep_night(ctx):
        for d in _safe(rt, "руки без дела", idle_hands(ctx, rt)):
            yield IMP["hands"], d


SLEEP_RX = re.compile(r"sleep|nap|rest|сон|спать|отдых", re.IGNORECASE)
OWN_SLEEP = ("instinct-sleep", "instinct-rest")


def life_pairs(ctx, rt, soul=True, alive=True, hands_after=None):
    """survival() and the providers' nodes (Пакет Б), as (importance, Deed), highest first; the tree's own order among
    equals. The character's sleep (mind.nodes) stands for the tree's own when it gives one (no two beds)."""
    out = list(_survival(ctx, rt, soul, alive, hands_after))
    theirs_sleep = False
    for name in PROVIDERS:
        try:
            mod = __import__(name)
        except ImportError:
            continue
        if not hasattr(mod, "nodes"):
            continue
        try:
            for imp, d in mod.nodes(ctx, rt) or ():
                if imp and d is not None:
                    out.append((float(imp), d))
                    if name == "mind" and SLEEP_RX.search("%s %s" % (d.key, (d.argv or [""])[0])):
                        theirs_sleep = True
        except Exception as ex:      # noqa: BLE001 — a provider broken: its nodes left out, the tree goes on
            if rt is not None:
                try:
                    rt.note("дерево: %s.nodes — %s" % (name, str(ex)[:120]))
                except Exception:      # noqa: BLE001
                    pass
    if theirs_sleep:
        out = [(imp, d) for imp, d in out if d.key not in OWN_SLEEP]
    return [(imp, d) for imp, _, d in sorted(((imp, -i, d) for i, (imp, d) in enumerate(out)),
                                              key=lambda x: (x[0], x[1]), reverse=True)]


def life(ctx, rt, soul=True, alive=True, hands_after=None):
    """life_pairs' deeds only, highest first."""
    for _, d in life_pairs(ctx, rt, soul, alive, hands_after):
        yield d


ELDER_AWAKE = 0.10      # rest share above which the elder's «now» beats the night's sleep (11.11)


def sleep_night(ctx):
    """The hours of sleep now — only while sleep is a need at all. Rest is off for everyone since 12.11 (mind.NEEDS_OFF),
    and 17.11 the player №3: «работают и ночью, как игроки; не ограничивать»: then the night weighs nothing — the soul's
    occupation is 7 as by day, the hands work as by day (with a character the clock says so already: mind.slot gives
    «any» for the hours of sleep with rest off; this is the same without one)."""
    try:
        import mind
        if mind.need_off(None, "rest"):
            return False
    except Exception:      # noqa: BLE001
        pass
    try:
        return bool(ctx.night())
    except Exception:      # noqa: BLE001
        return False


def occupation_importance(ctx, occ=None):
    """The soul's chosen occupation in the sorter (plan §6): 7 by day, 5,5 at night. One the player elder set (occ «by»)
    goes before the night's sleep and the leisure — 8,5 (under food and wounds) — while the resident is not falling off
    its feet (11.11, the test of Демонград: «лепите все сейчас» — «ночь, сил мало, утром»; the night's sleep
    weighed 8 against the occupation's 5,5)."""
    if occ and occ.get("by"):
        try:
            import workrest
            rest = workrest.needs(ctx)[1]
        except Exception:      # noqa: BLE001 — no character: no tiredness to weigh
            rest = None
        if rest is None or rest >= ELDER_AWAKE:
            return IMP["elder"]
    try:
        return IMP["occupation-evening"] if sleep_night(ctx) else IMP["occupation"]
    except Exception:      # noqa: BLE001
        return IMP["occupation"]


# ---- breaking off an order (А2) ----

def urgent(ctx, rt=None):
    """A node that breaks off the body's order now: its things after death, the last chance, starving with food at hand."""
    try:
        import deathloot
        if deathloot.urgent(ctx):
            return "loot"
    except Exception:      # noqa: BLE001
        pass
    try:
        import stormshelter
        if stormshelter.urgent(ctx):
            return "storm"
    except Exception:      # noqa: BLE001
        pass
    try:
        import nightwatch
        if nightwatch.urgent(ctx, rt):
            return "night"
    except Exception:      # noqa: BLE001
        pass
    R = _routine()
    b = ctx.body() or {}
    task = str(b.get("task") or "")
    going_home = ((getattr(rt, "st", None) or {}).get("job") or {}).get("key") == "instinct-hurt-home"
    if (hp_share(b) or 1.0) < HP_HURT and DANGER_RX.search(task) and not going_home:
        return "hurt"                       # node 3: a hunt, a mine, a far walk given up when hurt
        # (not the walk home the tree itself gave for the wound: its «перегон» read as a far walk and cut it — «Проба»
        #  29.11, Д5 step 5: Савва's «ранен — к очагу деревни» begun and cut 9 times in a minute, then killed)
    if FEED_RX.search(task):
        return None                         # it is at its food already
    if not _autopilot_eats(ctx, rt):
        return None                         # (its agent chooses its food: no order broken off for it — eating.py)
    st = stage(b, _hp_fell(rt, b) if rt is not None else False)
    if st == "last":
        return "last"
    if st == "starving" and (ctx.count(R.FOOD.pattern) or ctx.count(R.RAW_MEAT) or ctx.count(R.ROOTS)):
        return "starving"
    if st in ("hungry", "starving") and WAITING_RX.search(task):
        # A body that only waits (a charcoal pit smouldering, a kiln, a bloom — the game works, not it) goes for food
        # hungry: 08.11 «Брод» №61 — Мирослав at 26 % by his anvil's charcoal pit for hours, no food of his own, the
        # deed's step held the body and nothing of the tree could reach it. The deed takes its step up again itself.
        return "hungry-wait"
    return None


# The body's task only waiting for the game (no work of the hands in it): the mod's own words for such a wait.
WAITING_RX = re.compile(r"waiting for native smouldering|smoulder|waits? for the (kiln|fire|bloom|pit)|still burns|"
                        r"cooling|waiting for the (charcoal|kiln|bloom)", re.IGNORECASE)


def interrupted_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", INTERRUPTED)


def remember_interrupted(data, bot, state=None):
    """The order the body is at, if it is the agent's own (ids «a…»), kept to be given back after the food: its order as
    sent (the agent's journal brain/actions.jsonl, «sent aID to bot N: {…}»). Returns the order or None."""
    try:
        import ctl
        st = state if state is not None else (ctl.read_json(os.path.join(data, "claudebots", str(bot), "state.json")) or {})
    except Exception:      # noqa: BLE001
        return None
    task = str((st.get("bot") or {}).get("task") or "")
    m = re.match(r"^(\S+)\s+(a\d+):\s*(.*)", task)
    if not m:
        return None
    oid = m.group(2)
    order = None
    p = os.path.join(data, "claudebots", str(bot), "brain", "actions.jsonl")
    for line in reversed(jsonio.tail_lines(p, size=60000)):
        if oid not in line:
            continue
        try:
            a = json.loads(line)
        except ValueError:
            continue
        mm = re.search(r"sent %s to bot \d+: (\{.*\})\s*$" % re.escape(oid), str(a.get("out") or ""))
        if mm:
            try:
                order = json.loads(mm.group(1))
                cmd = str(a.get("cmd") or "")
            except ValueError:
                order = None
            break
    if not order:
        return None
    order.pop("id", None)
    order.pop("ifidle", None)
    rec = {"t": round(time.time(), 1), "order": order, "cmd": cmd[:120], "task": m.group(3)[:120]}
    try:
        jsonio.write(interrupted_path(data, bot), rec, makedirs=False)
    except OSError:
        return None
    return rec


def resume_deed(ctx, rt, st=None):
    """Node 0: the soul's order a hunger broke off, given back once the danger is over and the body is free."""
    if getattr(ctx, "data", None) is None:
        return None
    p = interrupted_path(ctx.data, ctx.id)
    rec = jsonio.read(p, kind=dict)
    if rec is None:
        return None
    if time.time() - _num(rec.get("t")) > RESUME_WITHIN:
        try:
            os.remove(p)
        except OSError:
            pass
        return None
    b = ctx.body() or {}
    if (st or stage(b)) in ("last", "starving") or b.get("task"):
        return None
    try:                                    # (a hostile night with a creature near: the order waits for it to pass — given
        import nightwatch                   # back over the night's shelter it was cut again in 30 s, the review of 29.11)
        if nightwatch.need(ctx) is not None:
            return None
    except Exception:      # noqa: BLE001
        pass
    R = _routine()

    def given_back(r, c, msg, p=p, rec=rec):
        try:
            os.remove(p)
        except OSError:
            pass
        _tell(r, "Поел — вернулся к прерванному: %s" % (rec.get("cmd") or rec.get("task") or "прежнее дело"), True)

    def dropped(r, c, msg, p=p, rec=rec):
        try:
            os.remove(p)
        except OSError:
            pass
        _tell(r, "Поел; прерванное «%s» не продолжилось — %s" % (rec.get("cmd") or "дело", _words(msg)), True)
    return R.Deed(key("resume", True), "вернуться к прерванному: %s" % (rec.get("cmd") or "дело")[:60],
                  ["raw", json.dumps(rec["order"], ensure_ascii=False)], done=given_back, fail=dropped)


def feeding(data, bot, now=None):
    """The body is at its own food (a deed of food() runs, or the instinct's cook of idle hands): the soul's other
    orders wait for its end (bot.py), not to break the roast as on 23.10 13:27 (a second roast over the first)."""
    now = time.time() if now is None else now
    rt = jsonio.read(os.path.join(data, "claudebots", str(bot), "brain", "routine.json"), kind=dict)
    if rt is None:
        return False
    job = rt.get("job") or {}
    key = str(job.get("key") or "")
    try:                                    # (its agent feeds it: the village's roots or roast is no body's own meal)
        import eating
        if not eating.autopilot_eats(data, bot):
            return False
    except Exception:      # noqa: BLE001
        pass
    return bool((key in FEED_KEYS or key.startswith(("instinct-eat", "instinct-cook", "instinct-roast", "instinct-stew", "roots-")))
                and now - _num(job.get("at"), now) < 300)


def same_running(data, bot, verb):
    """A second order of the kind running now (a roast while one roasts, a fish while it fishes): words «уже делаю…», or
    None. The mod would break the first off (23.10 13:27: the second roast — «nothing raw to roast», the meat on the fire)."""
    dos = SAME.get(str(verb or "").lower())
    if not dos:
        return None
    try:
        import ctl
        st = ctl.read_json(os.path.join(data, "claudebots", str(bot), "state.json")) or {}
    except Exception:      # noqa: BLE001
        return None
    task = str((st.get("bot") or {}).get("task") or "")
    m = re.match(r"^(\S+)\s+[a-z]?\d+:\s*(.*)", task)
    if not m or m.group(1) not in dos:
        return None
    if m.group(1) == "seq" and not FEED_RX.search(m.group(2)):
        return None
    return "уже делаю: %s — жди итога, он придёт событием (новый приказ того же оборвёт начатое)" % m.group(2)[:100]


# ---- food along (А3) ----

PACK_AGAIN = 600            # a take of food for the way that failed: not tried again for so long (was 1800 — 27.10 Железный
                            # Брод: Будимир refused a scouting for «no food to take» with ~70 pieces in the stores)


def pack_food(ctx, rt=None):
    """Before work farther than PACK_FAR from home: food along — under PACK_MIN pieces in the bag and a store at hand, a
    deed taking some (getfood); enough, or no store — None (the caller decides whether to go hungry)."""
    R = _routine()
    have = ctx.count(R.FOOD.pattern)
    if have >= PACK_MIN:
        return None
    if getattr(ctx, "vid", None) is None and not (getattr(ctx, "view", None) or {}).get("stores"):
        return None
    if rt is not None and (rt.st.get("aside") or {}).get(key("pack", True), 0) > time.time():
        return None
    if not store_food(ctx):
        return None                         # (the census says the stores have none: no walk for nothing)
    # Only what is short of PACK_MIN, which is what the village's surplus lets one keep (villagefood.KEEP): a full PACK_MIN
    # on top of the bag's own piece went over it, and the surplus carried the rest back (23.11 «Проба» e266, Лука, Марфа).
    return R.Deed(key("pack", True), "взять еды с собой в дорогу", ["getfood", "n=%d" % max(1, PACK_MIN - have)], ok=r"took",
                  quiet=True, fail=_aside(key("pack", True), PACK_AGAIN), done=lambda r, c, msg: R.took_note(r, msg))


def store_food(ctx):
    """Food in the stores of its place, by the census (stores.json): True / False."""
    try:
        import stocks
        R = _routine()
        area = stocks.area_key(ctx.data, ctx.id)
        return any(h.get("kind") == "store" and h.get("area") == area and h.get("n", 0) > 0
                   and R.FOOD.search(str(h.get("code") or "").split(":")[-1]) for h in stocks.holdings(ctx.data))
    except Exception:      # noqa: BLE001 — no census: as if none
        return False


def pack_short(ctx, rt=None):
    """Words for the soul when nothing is to be had for the way and the belly is no more than half full, or None — the
    true reason: the take set aside after a failure, the census old, or no food in the stores."""
    R = _routine()
    f = share(ctx.body() or {})
    if ctx.count(R.FOOD.pattern) or ctx.count(R.RAW_MEAT) or f is None or f >= SAT_EAT:
        return None
    head = "сытости %d %% — далеко без еды не иду; " % int(f * 100)
    until = (rt.st.get("aside") or {}).get(key("pack", True), 0) if rt is not None else 0
    if until > time.time():
        return head + "еду в дорогу недавно взять не вышло, снова попробую в %s — или возьми сам: getfood n=%d" % (
            time.strftime("%H:%M", time.localtime(until)), PACK_MIN)
    try:
        import stocks
        c = stocks.census(ctx.data)
        if not c or time.time() - float(c.get("ts") or 0) > stocks.STALE:
            return head + "перепись складов старая — getfood n=%d, тело посмотрит само" % PACK_MIN
    except Exception:      # noqa: BLE001
        pass
    return head + "готовой еды в хранилищах тело не нашло; сначала добудь еду рядом"
