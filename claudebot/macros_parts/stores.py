"""Part of macros.py (stage Д4, 28.11): storing all, stacks, woodpile, moving stores, restock, supplies.

Not importable alone: macros.py executes this file into its own namespace (exec, in the order of macros.PARTS),
so every name here lives in the module `macros`: tests' patch.object(macros, ...) and `macros.X` work as before.
"""
if False:       # never runs: tells the compiler which names macros.py imports, so `re.sub(...)` compiles as in one file
    import json, math, os, re, subprocess, sys, time, ctl, geom, items, jsonio, village, roads, layable


# ---- склад ----

# A working supply that stays in the bag when it is tidied: the routine keeps it for fire and small crafts, and took
# it back from the store as soon as it was put away (13.10 e57: Ждана's dry grass to the store and back, 15 times in 2 h).
WORK_SUPPLY = {"drygrass": 24, "stick": 12, "firewood": 8}


def efficiency_bag_places(code):
    import efficiency
    return efficiency.bag_places(code)


@skill("storeall", "[keep=…]", "разложить сумку по складам (инструменты, еду и рабочий запас — 24 сухой травы, 12 палок, 8 дров — оставить)", "склад")
def s_storeall(words, kv):
    no_own = no_own_store()             # nowhere of its own: said at once, no walking to a trader's camp (25.10)
    if no_own:
        raise Fail(no_own)
    keep = [k for k in str(kv.get("keep", "")).split(",") if k]
    kinds, part = {}, set()                 # (part: what is carried only in part, a part kept back in the bag)
    for c, n in bag_items():
        if not c or any(w in c for w in TOOL_WORDS + FOOD_WORDS) or any(k in c for k in keep) or "seeds" in c:
            continue
        if c in ("cattailroot", "tuleroot", "papyrusroot") or c.startswith("firestarter"):
            continue        # raw roots are one's food to roast, the firestarter its fire (18.10 e224: Твердислав at 11%)
        if (c.startswith("wormgrunter") or c.startswith("creature-earthworm")) and count_in_bag("fishingpole-"):
            continue        # a fisher's grunter and bait, while a pole is carried (as bagtidy.GEAR) (16.11 «Проба» e159: Путята's storeall and the fish order's take of the grunter, ×8)
        if efficiency_bag_places(c):
            continue        # a basket or a pack to put on is not stock (14.11 Путята: his reed basket was stored, «сумок 0 из 4»)
        # Loose earth (a block picked up on the way) has no store of its own: into the nearest one it went in with the
        # pickles (Аве, 10.10). It stays in the bag unless the board names a store for it.
        if c.split("-")[0] in ("soil", "gravel", "sand", "dirt", "forestfloor", "peat") and not store_for(c):
            continue
        kinds[c] = kinds.get(c, 0) + n
    supply = dict(WORK_SUPPLY)
    try:
        # Dry grass is the household's work (roofs, bales, kilns: 64 at hand by the routine) — the agent's «на склад»
        # left 24 and the routine took 40 back from the same basket (19.10 e311 Богумила, «туда-обратно drygrass»).
        import worklines
        if worklines.line_of(ctl.data_path(), me()["id"]) == "S":
            supply["drygrass"] = max(supply.get("drygrass", 0), 64)
    except Exception:      # noqa: BLE001
        pass
    for c, n in supply.items():
        if c in kinds:
            kinds[c] -= n
            if kinds[c] <= 0:
                kinds.pop(c)
    try:
        # What the building under way still takes stays in the bag (19.10 e324 Твердислав: his agent put 13 logs away at
        # 11:00, the routine took 32 and 16 back for the walls at 11:45 — «туда-обратно log-placed-pine ×5»).
        import routine
        rc = routine.Ctx(ctl.data_path(), me()["id"], ctl.bots_list())
        rc.rt = routine.Routine(ctl.data_path(), me()["id"])         # read only: its huts begun and the draft in hand
        need = routine.construction_need(rc)
        for c in list(kinds):
            k = need.get(routine.norm(c), 0)
            if k:
                kinds[c] -= k
                part.add(c)
                if kinds[c] <= 0:
                    kinds.pop(c)
        # What it took out of a store a moment ago (the routine's take: routine.took_note) is not carried back before the
        # work it was taken for (15.11 «Проба» Гостомысл: «взять clay» and, 50 s later, «освободить сумку перед добычей» put
        # the same 8 clay back — and again; Забава the same with clay and soil).
        held = routine.taken_held(rc)
        for c in list(kinds):
            k = min(held.get(c, 0), kinds[c])
            if k:
                kinds[c] -= k
                part.add(c)
                if kinds[c] <= 0:
                    kinds.pop(c)
    except Exception:      # noqa: BLE001
        pass
    held = {}
    try:
        # What the soul's goal in hand still takes stays in the bag (26.10 Железный Брод: Забава's `storeall` took the 20
        # nuggets her «медная кирка» had just taken out of the basket, and the goal stood) — occupation.goal_holds.
        import occupation
        held = occupation.goal_holds(ctl.data_path(), me()["id"], list(kinds))
        for c, k in held.items():
            kinds[c] -= k
            part.add(c)
            if kinds[c] <= 0:
                kinds.pop(c)
    except Exception:      # noqa: BLE001
        pass
    if not kinds:
        if held:
            raise Fail("раскладывать нечего: %s держит цель (её следующие шаги), инструменты, еду и рабочий запас "
                       "оставляю" % ", ".join("%s ×%d" % kv_ for kv_ in sorted(held.items())))
        raise Fail("раскладывать нечего (инструменты, еду и рабочий запас оставляю)")
    # What no store of the place has room for is not walked round every chest with (18.10 e282: Вышата's «на склад» of 19
    # steps, one store went, the rest «no store with room» and «the container is full — 8/8»).
    full = []
    if bot_pos() and census_known():
        for c in sorted(kinds):
            if store_with_room(c, bot_pos()) is None:
                full.append(c)
                kinds.pop(c)
    if full:
        try:                                # the village's mark: «короб» weaves one more (25.10 Железный Брод)
            village.mark_full(ctl.data_path(), me()["id"], me().get("name") or "", full[:6])
        except Exception:      # noqa: BLE001
            pass
    if not kinds:
        raise Fail("склады полны: ни для чего из сумки (%s) места нет. Брёвна — в штабель у склада (штабель сложить); "
                   "для остального нужно новое хранилище: корзина (24 верхушки рогоза), ящик (16 досок, пила; гвозди не нужны) или сундук (8 досок и гвозди)"
                   % ", ".join(full[:8]))
    # The mod runs a chain of 40 steps at most (Seq.cs; 18.10 e248 Михаил: 30 kinds and four backpacks, «at most 40
    # steps in a chain» at once, twice, and the full bag stayed): the most first, as many kinds as fit, the rest by the
    # next storeall; a walk to where the bot already stands (the store of the kind before) is not walked again.
    steps, put, rest = [], [], []
    for c in sorted(kinds, key=lambda c: -kinds[c]):
        more = _no_second_walk(steps, store_steps(c, n=kinds[c] if c in WORK_SUPPLY or c in part else 9999, exact=True))
        if steps and len(steps) + len(more) > SEQ_MAX:
            rest.append(c)
            continue
        steps += more
        put.append(c)
    label = "на склад: " + ", ".join(put)
    if rest:
        label += " (ещё %d видов — следующим storeall)" % len(rest)
    if full:
        label += " (места нет для: %s)" % ", ".join(full[:6])
    return chain(steps, label)


def routine_door(plan):
    import plandoor
    return plandoor.plan_door(plan)


def census_known():
    """Whether the census knows the stores of the bot's place (fresh)."""
    try:
        import stocks
        c = stocks.census(ctl.data_path())
        return bool(c) and time.time() - (c.get("ts") or 0) <= stocks.STALE \
            and bool(stocks.area(ctl.data_path(), stocks.area_key(ctl.data_path(), me()["id"])))
    except Exception:      # noqa: BLE001
        return False


@skill("штабель", "[сложить [N] | взять [N]]",
       "штабель брёвен у склада: что в нём; сложить туда брёвна из сумки (когда склады полны); взять оттуда", "склад")
def s_stack(words, kv):
    """Склады полны, а брёвна в сумке — их кладут штабелем у склада, блоками на землю, как игрок (место ищет распорядок
    сам, когда кому-то из жителей некуда деть брёвна; лежащие в штабеле считаются в запас деревни). Берут оттуда топором,
    сверху: штабель взять 8."""
    import routine
    import village
    import woodstack
    ctx = routine.Ctx(ctl.data_path(), me()["id"], ctl.bots_list())
    if ctx.vid is None:
        raise Fail("штабель брёвен — у склада деревни; ты не в деревне")
    rec = woodstack.record(ctx)
    w = [str(x).lower() for x in words]
    nums = [int(x) for x in w if x.isdigit()]
    if not w:
        if not rec:
            return "штабеля у склада ещё нет: «штабель сложить» — и распорядок найдёт ему место и сложит туда твои брёвна"
        return woodstack.line(ctx)
    if w[0].startswith(("слож", "полож", "put")):
        # (the stack of the wood carried — a stack is of one wood, 27.10: pine and oak each their own)
        woods = {}
        for c, k in bag_items():
            m = re.match(r"^log-placed-([a-z]+)-", c or "")
            if m:
                woods[m.group(1)] = woods.get(m.group(1), 0) + k
        if not woods:
            raise Fail("класть нечего: в сумке нет брёвен")
        wood = max(woods.items(), key=lambda kv2: kv2[1])[0]
        got = woodstack.room_of(ctx, wood)
        if not got:
            # No stack yet, or none of this wood with room: a player would lay one down by the store now (11.11 «Проба»
            # валундрагм: Ярополк's «штабель сложить 20» — «штабеля ещё нет» — and he carried the logs for 3½ hours).
            if woodstack.next_key(ctx) is None:
                raise Fail("все штабели у склада заняты (%s): брёвна — на стройку, в новый ящик или корзину"
                           % woodstack.line(ctx))
            woodstack.ask(ctl.data_path(), me()["id"])
            return ("штабеля для брёвен %s у склада ещё нет — кладу новый: распорядок сейчас найдёт место у склада и "
                    "сложит туда брёвна из сумки (что нужно тебе на стройку, оставит). Дождись, другим приказом не "
                    "перебивай" % wood)
        key, rec = got
        n = max(0, int(rec.get("n") or 0))
        k = min(nums[0] if nums else woods[wood], woods[wood], len(woodstack.cells(rec)) - n, 16)
        lay = woodstack.lay_cells(rec, k)
        village.set_done(ctx.data, ctx.vid, key, dict(rec, n=n + k, t=round(time.time())))
        return {"do": "build", "cells": lay}
    if w[0].startswith(("взя", "take")):
        if not rec and not woodstack.records(ctx):
            raise Fail("штабеля у склада нет: брать неоткуда")
        full = [(key, r2) for key, r2 in woodstack.records(ctx) if int(r2.get("n") or 0) > 0]
        if not full:
            raise Fail("в штабеле пусто")
        key, rec = full[-1]
        cells = woodstack.cells(rec)
        n = min(int(rec.get("n") or 0), len(cells))
        k = min(nums[0] if nums else 8, n, 16)
        village.set_done(ctx.data, ctx.vid, key, dict(rec, n=n - k, t=round(time.time())))
        return {"do": "dig", "cells": list(reversed(cells[n - k:n]))}
    raise Fail("штабель | штабель сложить [N] | штабель взять [N]")


@skill("поленница", "[сложить [N] | взять [N]]",
       "поленница у склада: что в ней; сложить туда дрова из сумки стопками на землю (не под ноги); взять оттуда", "склад")
def s_woodpile(words, kv):
    """Дрова не бросают под ноги — их кладут стопками на землю у склада, по 32 в клетку (woodpile.py, 27.10 «Железный Брод»).
    Место ищется само при первой укладке; лежащее в поленнице — запас деревни (restock firewood берёт и оттуда)."""
    import woodpile
    ctx = woodpile._ctx()
    if ctx.vid is None:
        raise Fail("поленница — у склада деревни; ты не в деревне")
    w = [str(x).lower() for x in words]
    nums = [int(x) for x in w if x.isdigit()]
    rec = woodpile.record(ctx)
    if not w:
        return woodpile.line(ctx) if rec else "поленницы у склада ещё нет: место найдётся при первой укладке (поленница сложить)"
    if w[0].startswith(("слож", "полож", "put")):
        have = sum(k for c, k in bag_items() if c == "firewood")
        k = min(nums[0] if nums else have, have)
        if k <= 0:
            raise Fail("класть нечего: в сумке нет дров")
        steps, why = woodpile.shed_steps(ctx, "firewood", k)
        if not steps:
            raise Fail(why)
        return chain(steps, why)
    if w[0].startswith(("взя", "take")):
        if not rec:
            raise Fail("поленницы у склада ещё нет")
        have = woodpile.fill(woodpile.census_area(ctx), rec)
        full = sorted(((fw, c) for c, (fw, _o) in have.items() if fw > 0), reverse=True)
        if not full:
            raise Fail("в поленнице пусто")
        return s_restock(["firewood"], {"n": nums[0] if nums else 16, "at": list(full[0][1])})
    raise Fail("поленница | поленница сложить [N] | поленница взять [N]")


SEQ_MAX = 40            # steps in one chain the mod takes (Seq.cs)


def _no_second_walk(steps, more):
    """`more` without its walk when the steps before end at that very spot (only stores since the walk there); a walk in
    hops planned from where the bot stands now (hops_to) keeps only the hops nearer its goal than the spot the steps
    before end at (18.10 e280: the second kind would walk back to the first hop and on again)."""
    lead = 0
    while lead < len(more) and more[lead].get("do") == "goto" and "x" in more[lead]:
        lead += 1
    if not lead:
        return more
    last = None
    for s in reversed(steps):
        if s.get("do") == "store":
            continue
        if s.get("do") == "goto" and "x" in s:
            last = s
        break
    if last is None:
        return more
    end = more[lead - 1]
    if all(end.get(k) == last.get(k) for k in ("x", "y", "z")):
        return more[lead:]
    far = dist([last["x"], last["z"]], [end["x"], end["z"]])
    return [s for s in more[:lead - 1] if dist([s["x"], s["z"]], [end["x"], end["z"]]) < far] + more[lead - 1:]


@skill("cellarmove", "", "перенести еду из старого погреба в новый (когда погреб перенесли): за заход сколько влезет в сумку; повторять, пока старый не опустеет", "склад")
def s_cellarmove(words, kv):
    # Тихон, 11.10: the cellar moved into the rock by Ждана's house; the food of the old one (its vessels) is hers to carry.
    import stocks
    done = board().get("done") or {}
    new, old = done.get("cellar"), done.get("cellar-old")
    if not isinstance(new, dict) or not isinstance(old, dict):
        raise Fail("нового погреба ещё нет (на доске нет cellar-old)")
    c = stocks.census()
    cs = {tuple(int(v) for v in s["pos"][:3]): s for a in c.get("areas") or [] for s in a.get("stores") or []}

    def near(pos, cells):
        return any(abs(pos[0] - x) <= 1 and abs(pos[1] - y) <= 1 and abs(pos[2] - z) <= 1 for x, y, z in cells)
    old_cells = [tuple(v[:3]) for v in old.get("inside") or []]
    new_cells = [tuple(v[:3]) for v in new.get("inside") or []]
    olds = [(p, s) for p, s in cs.items() if s.get("kind") == "storagevessel" and near(p, old_cells)]
    news = [(p, s) for p, s in cs.items() if s.get("kind") == "storagevessel" and near(p, new_cells) and (p, s) not in olds
            and (s.get("free") is None or s.get("free") > 0)]
    if not any(re.match(FOOD_RX, code) for _p, s2 in olds for code in (s2.get("items") or {})):
        raise Fail("старый погреб пуст: еды в нём нет")
    if not news:
        raise Fail("в новом погребе ещё нет кувшинов")
    room = bag_room()
    if room <= 0:
        raise Fail("сумка полна: сначала разложи её (storeall)")
    picks = []
    for p, s in olds:
        for code, n in sorted((s.get("items") or {}).items(), key=lambda kv2: -kv2[1]):
            while n > 0 and re.match(FOOD_RX, code) and len(picks) < room:
                picks.append((code, min(n, 32), p))
                n -= 32
    if not picks:
        raise Fail("старый погреб пуст: еды в нём нет")
    takes = [{"do": "take", "what": "=" + code, "n": n, "pos": list(p), "optional": True} for code, n, p in picks]
    stores = [{"do": "store", "what": "=" + code, "n": n, "pos": list(news[i % len(news)][0]), "optional": True}
              for i, (code, n, _p) in enumerate(picks)]
    o_out, n_out = old.get("outside") or list(picks[0][2]), new.get("outside") or list(news[0][0])
    steps = [{"do": "goto", "x": o_out[0], "y": o_out[1], "z": o_out[2], "near": 2, "optional": True}]
    steps += sealed(dict(old, seal=old.get("seal") or []), takes)
    steps += [{"do": "goto", "x": n_out[0], "y": n_out[1], "z": n_out[2], "near": 2, "optional": True}]
    steps += sealed(dict(new, seal=new.get("seal") or []), stores)
    left = sum(sum(n for code, n in (s.get("items") or {}).items() if re.match(FOOD_RX, code)) for _p, s in olds) - sum(n for _c, n, _p in picks)
    return chain(steps, "погреб: еда в новый — ходка%s" % ("; это не всё — повтори" if left > 0 else ""))


@skill("movestore", "<номер склада | x,y,z> [to=склад-дом] [n=] [skip=food]",
       "перенести вещи из хранилища в другие (временный склад — в постоянный): за заход столько стопок, сколько влезет в сумку; повторять, пока не опустеет; skip=food — еду оставить (кувшины — под еду)",
       "склад")
def s_movestore(words, kv):
    # the player, 11.10: «проведи перенос всего временного склада внутрь постоянного» — the starter chest and the
    # vessels by the centre into the storehouse's chests. By the mod's census: what lies in the source, which target
    # holds the same or has room.
    import stocks
    if not words:
        raise Fail("movestore <номер склада на доске | x,y,z> [to=склад-дом]: откуда переносить")
    b = board()
    src = str(words[0])
    st = next((s for s in b.get("stores") or [] if str(s.get("id")) == src), None)
    try:
        pos = [int(v) for v in st["pos"][:3]] if st else [int(float(v)) for v in src.replace(" ", ",").split(",")[:3]]
    except ValueError:
        pos = []
    if len(pos) < 3:
        raise Fail("откуда? номер склада с доски (board) или x,y,z")
    to = str(kv.get("to", "склад-дом")).lower()
    targets = [s for s in b.get("stores") or [] if to in (s.get("holds") or "").lower() and [int(v) for v in s["pos"][:3]] != pos
               and not s.get("seal")]
    if not targets:
        raise Fail("на доске нет хранилищ «%s»: куда переносить? to=<слово из описания склада>" % to)
    c = stocks.census()
    cs = {tuple(int(v) for v in s["pos"][:3]): s for a in c.get("areas") or [] for s in a.get("stores") or []}
    have = dict((cs.get(tuple(pos)) or {}).get("items") or {})
    if kv.get("skip") == "food":            # the kitchen's vessels keep the food (Ждана, 11.10): only the rest moves out
        have = {k: v for k, v in have.items() if not re.match(FOOD_RX, k)}
    if not have:
        raise Fail("из хранилища %s переносить нечего" % " ".join(map(str, pos)))
    room = bag_room()
    n = min(int(kv.get("n", room)), room)
    if n <= 0:
        raise Fail("сумка полна: сначала разложи её (storeall)")
    free = {}
    for t in targets:
        p = tuple(int(v) for v in t["pos"][:3])
        free[p] = [(cs.get(p) or {}).get("free"), set(((cs.get(p) or {}).get("items") or {}).keys())]
    picks = []
    for code, cnt in sorted(have.items(), key=lambda kv2: -kv2[1]):
        while cnt > 0 and len(picks) < n:
            dst = next((p for p, (fr, it) in free.items() if code in it and (fr is None or fr > 0)), None) \
                or next((p for p, (fr, it) in free.items() if fr is None or fr > 0), None)
            if dst is None:
                break
            k = min(cnt, 32)                    # a bag place holds 32 of most things (64 of some): no more per take
            if free[dst][0] is not None:
                free[dst][0] -= 1
            free[dst][1].add(code)
            picks.append((code, k, dst))
            cnt -= k
    if not picks:
        raise Fail("в хранилищах «%s» нет места" % to)
    steps = [{"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": 2.5, "optional": True}]
    steps += [{"do": "take", "what": "=" + code, "n": k, "pos": pos, "optional": True} for code, k, _ in picks]
    for dst in dict.fromkeys(d for _, _, d in picks):
        steps.append({"do": "goto", "x": dst[0], "y": dst[1], "z": dst[2], "near": 2.5, "optional": True})
        steps += [{"do": "store", "what": "=" + code, "n": k, "pos": list(dst), "optional": True} for code, k, d in picks if d == dst]
    left = sum(have.values()) - sum(k for _, k, _ in picks)
    return chain(steps, "перенос склада %s: ходка%s" % (" ".join(map(str, pos)),
                                                       "; это не всё — повтори" if left > 0 else ""))


# Food, for movestore skip=food (as routine.FOOD, and seeds stay with it in the kitchen).
FOOD_RX = items.FOOD_MOVE


# Short words whose letters stand inside other codes, taken exactly: "clay" is in the claystone stones (Добрыня took
# stone-claystone for clay and put it back, round and round, 10.10), "flint" in flint tools. (The mod's what= takes
# "=code" for one exact code or "a|b" for parts of codes, not "=a|=b".) Stones: by what the store holds (stock), each
# kind exactly, since "stone-" is in cobblestone too.
EXACT_TAKE = {"clay": "clay-red|clay-blue", "flint": "=flint", "stick": "=stick", "drygrass": "=drygrass",
              "firewood": "=firewood"}
# What a restock word is in the stores' census (stocks.matches): clay is clay-red/-blue, not the claystone stones — nor
# the fire clay (materials.py: kept for the oven and fire bricks; `restock clay-fire` takes it by its code).
CENSUS_LOOK = {"log": "log-placed-", "clay": "=clay-red|=clay-blue", "stone": "stone-", "stones": "stone-", "plank": "plank-",
               "firewood": "=firewood", "drygrass": "=drygrass", "stick": "=stick", "flint": "=flint"}


def stone_takes(s, n):
    """Takes of loose stones from the store s, kind by kind (most first), n in all; [] when it holds none."""
    st, msg = ask({"do": "stock", "x": s["pos"][0], "y": s["pos"][1], "z": s["pos"][2], "r": 2, "vr": 2}, 15)
    kinds = {}
    for m in re.finditer(r"(?<![a-z\-])(stone-[a-z]+) x(\d+)", msg or ""):
        kinds[m.group(1)] = kinds.get(m.group(1), 0) + int(m.group(2))
    out = []
    for code, have in sorted(kinds.items(), key=lambda kv2: -kv2[1]):
        if n <= 0:
            break
        out.append({"do": "take", "what": "=" + code, "n": min(n, have), "pos": s["pos"], "optional": True})
        n -= min(n, have)
    return out


@skill("whereis", "<что>", "где лежит и у кого: что знаешь о складах (на виду и куда заглядывал), сумки соседей, надетые сумки на спине, "
       "кому и когда её отдали (журнал передач, не память) — тоже `где вещь <что>`; сначала это, потом говори, у кого вещь", "склад", free=True)
def s_whereis(words, kv):
    """Where it lies and who has it: in an agent's question — by what that resident knows (storeask.answering)."""
    if not words:
        raise Fail("whereis <что>: часть кода (log, plank, clay-, slantedroofing) или =точный-код")
    import stocks
    # A soul: its own place's stores only, as «где» (cd6204be; e421 20.10 16:21 Богумила took village 1's chest 7 km off for
    # «склад деревни» and set off through the teleports).
    soul = _soul_body()
    # An ore or its nuggets in two words («оловянная руда», «самородки олова»: stocks.PHRASES), else the first word as before
    what = stocks.phrase(" ".join(str(w) for w in words)) or str(words[0])
    told = stocks.describe(what, bot_pos(), bot=ctl.bot_entry().get("id"), own_only=soul)
    print("Запасы и сумки: " + told)
    try:                    # who held it last, by the hand-over journals; a bag worn on the back (itemtrail.py, e213 e228)
        import itemtrail
        for line in itemtrail.lines(ctl.data_path(), " ".join(str(w) for w in words)):
            print(line)
    except Exception:      # noqa: BLE001 — the trail is a help, never a stop
        pass
    if str(stocks.normalize(str(what))).lstrip("=~").startswith("seeds-") and re.search(r"нигде|\bнет\b", told):
        import seewords
        print(seewords.SEED_FACT)           # where seeds come from in the game (e12)
    import facilities
    known=facilities.describe(ctl.data_path(),ctl.bot_entry().get("id")," ".join(words),bot_pos(),place=None if soul else "all")
    if known:print(known)


def _cellar_restock(meta, pos, take, n, what):
    """restock from a vessel in the cellar: the seal off, the take, out and the seal back (sealed); the take optional,
    so a short one still closes the cellar, and the tally says how many came."""
    here = bot_pos()
    if here and dist(meta["pos"], here) > FAR_STORE:
        raise Fail("%s — в погребе (%s), а он далеко (%d м): сначала вернись к нему (go <маршрут> или travel x,z)"
                   % (what, ",".join(str(v) for v in pos[:3]), dist(meta["pos"], here)))
    grab = {"do": "take", "what": take, "n": n, "pos": [int(v) for v in pos[:3]], "optional": True}
    order = chain(sealed(meta, [grab]), "взять %s из погреба" % what)
    order["tally"] = {"what": take, "n": n}
    return order


OTHER_AREA_R = 150      # a store of another place (village / base) is taken from only this near the body: a walk, not a journey


def own_area_rows(stocks, look, n, cellar=False):
    """stocks.stores_for for a restock, the resident's OWN place first (14.11 «Проба», Забава of Зарево: the kiln's «stick 3»
    went to a basket of village 1, 900 m off, with no way there — twice «no path» — while her own village's baskets lay by the
    house). The own area (village or base) first; none holds it there — a store of another area only when it stands within
    OTHER_AREA_R of the body (the base beside the village). A census that does not know gives None, as stores_for does."""
    here = bot_pos()
    try:
        own = stocks.area_key(ctl.data_path(), me()["id"])
    except Exception:       # noqa: BLE001
        own = None
    if not own:
        return stocks.stores_for(look, n, near=here, available=not_others, cellar=cellar)
    rows = stocks.stores_for(look, n, near=here, available=lambda h: h.get("area") == own and not_others(h), cellar=cellar)
    if rows:
        return rows

    def near_other(h):
        p = h.get("pos")
        return bool(p) and bool(here) and not_others(h) and dist(p, here) <= OTHER_AREA_R

    other = stocks.stores_for(look, n, near=here, available=near_other, cellar=cellar)
    return other if other else rows


FETCH_TOOL = items.tool_rx(items.tools("spear", "bow", "pan", "sling", "crossbow", "club", "torch", "firestarter", "bucket",
                                       "woodbucket"), "(-|$)")


def fetch_in_stores(order):
    """`fetch <вещь>[:N]` of a thing that is no tool for the hand and not in the bag, while the village's stores (by the census)
    hold it: the argv of `restock` to take it from there ([code, "n=N"]), else None (the order goes as it is). The mod's `fetch`
    puts a tool into the hand from the bag, the ground and the containers within 16 m — 20.11 «Проба» e251: Гостомысл's
    `fetch mudbrick-dark:2` («not in my bag, not on the ground within 16 m, not in containers nearby») for two bricks in a
    store farther off — the stores are searched by the census (whereis), and gone to."""
    raw = str(order.get("what") or order.get("list") or order.get("text") or "").strip()
    m = re.match(r"^(=?[a-z][a-z0-9_\-]*)(?:\s*:\s*|\s+)(\d+)$", raw) or re.match(r"^(=?[a-z][a-z0-9_\-]*)$", raw)
    if not m:
        return None
    code = m.group(1)
    n = int(m.group(2)) if m.lastindex and m.lastindex >= 2 else int(order.get("n") or 1)
    bare = code.lstrip("=")
    if FETCH_TOOL.match(bare):
        return None                         # (a tool to the hand: the mod's own search, and the hand is the point)
    import stocks
    if sum(k for c, k in bag_items() if c and stocks.matches(c, code)) >= n:
        return None                         # in the bag (or a hand) already: the mod's own business
    try:
        rows = own_area_rows(stocks, code, n)
    except Exception:      # noqa: BLE001
        return None
    if not rows:
        return None
    return [code, "n=%d" % n]


@skill("restock", "<что> [n=16] [at=x,y,z]","взять со склада нужное (сходит к складу с этим; at= — к этому хранилищу)", "склад")
def s_restock(words, kv):
    if not words:
        raise Fail("restock <что> [n=16]")
    what = str(words[0])
    m = re.match(r"^([^:]+?):(\d+)$", what)        # «cattailtops:10», as give's list= (ctl.count_suffix)
    if m:
        what = m.group(1)
        kv = dict(kv, n=kv.get("n", int(m.group(2))))
    n = int(kv.get("n", words[1] if len(words) > 1 and str(words[1]).isdigit() else 16))
    take = EXACT_TAKE.get(what, what)
    s = store_for(what, anything=True)
    if not kv.get("at") and all(isinstance(kv.get(k), (int, float)) for k in ("x", "y", "z")):
        kv = dict(kv, at=[kv["x"], kv["y"], kv["z"]])       # (a soul's «at=3»: bot.py gives the scene's thing as x= y= z=)
    if kv.get("at"):            # the very store the census names (stocks.py): straight to it
        at = kv["at"] if isinstance(kv["at"], list) else [int(float(v)) for v in str(kv["at"]).split(",")]
        s = {"pos": [int(v) for v in at[:3]]}
        try:                    # a vessel in the cellar: by the cellar's way, the seal off and back (e54)
            import stocks
            meta = stocks.cellar_of(s["pos"])
        except Exception:       # noqa: BLE001
            meta = None
        if meta:
            return _cellar_restock(meta, s["pos"], take, n, what)
    more = []                   # the next stores of the census, when the first holds fewer than n (e491)
    if not kv.get("at"):
        # The mod's census knows which store holds it (10.10 Ждана went to the chests for firewood that lay in the
        # piles by the huts): straight there; none anywhere — said at once, with where else it is. Fewer there than n:
        # on to the next stores that hold it (25.10 e491 Михаил: four iron pickaxes one to a chest, «restock n=4» took one).
        try:
            import stocks
            look = CENSUS_LOOK.get(what, take if "|" not in take else what)
            rows = own_area_rows(stocks, look, n)
            pos, have = (rows[0][0], rows[0][1]) if rows else (None, None if rows is None else 0)
            more = [p for p, _ in (rows or [])[1:] if dist(p, rows[0][0]) <= NEAR_CENSUS]
        except Exception:       # noqa: BLE001
            pos, have = None, None
        if not pos and have == 0:
            # None in the open stores: the cellar's vessels (13.11 «Проба» e54: rye 13 and turnips 119 in the cellar's
            # jug by the census, «restock» answered «в общих хранилищах нет», and four residents argued where it was)
            try:
                down = own_area_rows(stocks, look, n, cellar=True)
            except Exception:   # noqa: BLE001
                down = None
            if down:
                meta = stocks.cellar_of(down[0][0])
                if meta:
                    return _cellar_restock(meta, down[0][0], take, n, what)
        if pos:
            s = {"pos": pos}
        elif have == 0 and what == "clay" and (own_area_rows(stocks, "=clay-fire", 1) or []):
            # Only fire clay in the stores (materials.py, 15.11): it is kept, said so with the way to ordinary clay.
            import materials
            raise Fail("в хранилищах только огнеупорная глина — %s. Обычную (красную, синюю) накопай: `где глина`, "
                       "digclay. Нужна именно огнеупорная — restock clay-fire" % materials.why_kept("clay-fire"))
        elif have == 0 and _soul_body():
            raise Fail("в общих хранилищах и в твоих тело %s не нашло (что в чужих сундуках, тело само не берёт: чужое — только "
                       "если сам решишь, take pos=… или restock %s at=N)" % (what, what))
        elif have == 0:
            raise Fail("тело не нашло %s ни в одном хранилище. %s" % (what, described(look, bot_pos(), 4)))
    steps = []
    here = bot_pos()
    if s and here and dist(s["pos"], here) > FAR_STORE:
        raise Fail("склад с %s далеко (%d м): сначала вернись к нему (go <маршрут> или travel x,z)" % (what, dist(s["pos"], here)))
    # Every take is optional: the chain's tally says how many came of n («took k of n»), and none at all fails it (e491:
    # the agent told «три кирки отдал» by the number it had asked for).
    tally = {"what": take, "n": n}
    takes = [{"do": "take", "what": take, "n": n, "pos": s["pos"], "optional": True}] if s and not s.get("any") \
        else [{"do": "take", "what": take, "n": n, "optional": True}]
    if s and what in ("stone", "stones"):
        tally = None
        takes = stone_takes(s, n)
        if not takes:
            raise Fail("на складе у %s нет камней" % ",".join(str(v) for v in s["pos"]))
        takes[-1].pop("optional", None)          # the last one says whether anything came
    if s and route_to(s["pos"]):
        steps = via_route(s["pos"], takes)
    elif s:
        steps.append({"do": "goto", "x": s["pos"][0], "y": s["pos"][1], "z": s["pos"][2], "near": 2.5, "optional": True})
        steps += takes
    else:
        steps += takes
    if tally:
        for p in more:          # on to the next store only while some are still short (the chain skips the rest)
            steps.append({"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": 2.5, "optional": True, "rest": True})
            steps.append({"do": "take", "what": take, "n": n, "pos": p, "optional": True, "rest": True})
    order = chain(steps, "взять %s" % what)
    if tally:
        order["tally"] = tally
    return order


@skill("supplies", "", "запасы деревни против целей (village target): чего не хватает", "склад", free=True)
def s_supplies(words, kv):
    b = board()
    stores = b.get("stores") or []
    have = {}
    import stocks
    if stocks.scope_key() is not None:      # an agent's question: what it knows of those stores, not the mod's count through the lids
        for a in stocks.census(ctl.data_path()).get("areas") or []:
            for row in a.get("stores") or []:
                p = row.get("pos") or []
                if len(p) >= 3 and any(all(abs(p[i] - s["pos"][i]) <= 2 for i in range(3)) for s in stores):
                    for code, n in (row.get("items") or {}).items():
                        code = str(code).split(":")[-1]
                        have[code] = have.get(code, 0) + int(n or 0)
    else:
        for s in stores:
            st, msg = ask({"do": "stock", "x": s["pos"][0], "y": s["pos"][1], "z": s["pos"][2], "r": 2, "vr": 2}, 15)
            for m in re.finditer(r"([a-z0-9\-]+) x(\d+)", msg or ""):
                have[m.group(1)] = have.get(m.group(1), 0) + int(m.group(2))
    targets = b.get("targets") or {}
    if not targets:
        print("целей нет; на складах: " + (", ".join("%s×%s" % kv for kv in sorted(have.items(), key=lambda x: -x[1])[:12]) or "пусто"))
        return
    out = []
    for what, t in targets.items():
        n = sum(v for k, v in have.items() if what in k)
        out.append("%s %d/%d%s" % (what, n, t["n"], " — не хватает %d" % (t["n"] - n) if n < t["n"] else " ✓"))
    print("; ".join(out))
