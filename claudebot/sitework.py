"""Persistent physical work plans: the AI designs, villagers execute and verify in the world.

Each phase lists exact cells and permitted existing materials. No inventory/world edits,
teleports or scripted dialogue. Saved actions retain their callbacks across panel reloads.
"""
import hashlib
import json
import math
import os
import re
import time

BATCH = 24
RECIPES = {"cobblestone-claystone": (2, {"stone-claystone": 8, "clay-": 1}),
           "packeddirt": (6, {"soil-low-none": 6}),
           "wattle-sticks-ew-free": (5, {"stick": 5}),
           "wattlegate-sticks-n-closed-left-free": (1, {"stick": 3})}


def load(ctx, name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(name)):
        raise ValueError("имя плана подготовки места должно быть простым именем файла")
    path = os.path.join(ctx.data, "claudebots", str(ctx.id), "plans", name + ".json")
    with open(path, encoding="utf-8") as f:
        out = json.load(f)
    if out.get("version") != 1 or not out.get("stages") or not out.get("resultPlan"):
        raise ValueError("неполный план подготовки места")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(out["resultPlan"])):
        raise ValueError("неверное имя итогового чертежа")
    keys = set()
    for stage in out["stages"]:
        key, cells = stage.get("key"), stage.get("cells")
        if not re.fullmatch(r"[a-z0-9-]+", str(key)) or key in keys:
            raise ValueError("этапы должны иметь разные простые имена")
        keys.add(key)
        if stage.get("kind") not in ("dig", "delegate", "build") or not cells:
            raise ValueError("не задано действие или клетки этапа " + key)
        if any(len(c) != (4 if stage["kind"] == "build" else 3) or
               any(type(v) is not int for v in c[:3]) for c in cells):
            raise ValueError("неверные клетки этапа " + key)
        if len({tuple(c[:3]) for c in cells}) != len(cells):
            raise ValueError("повтор клеток этапа " + key)
        if "exact" in stage and type(stage["exact"]) is not bool:
            raise ValueError("exact должен быть логическим значением")
        if "replace" in stage and type(stage["replace"]) is not bool:
            raise ValueError("replace должен быть логическим значением")
        if stage.get("replace") and (stage["kind"] != "build" or not stage.get("replaceable")):
            raise ValueError("замена требует этап build и явный replaceable")
        box = scan_bounds(stage)
        if math.prod(box[i + 3] - box[i] + 1 for i in range(3)) > 4096:
            raise ValueError("осмотр этапа больше 4096 блоков")
        re.compile(stage.get("accept") or r"^$")
        re.compile(stage.get("replaceable") or r"^$")
        if stage["kind"] != "build" and not stage.get("only"):
            raise ValueError("для копки нужен список разрешённых материалов")
    return out


def bounds(cells):
    return [min(c[i] for c in cells) for i in range(3)] + [max(c[i] for c in cells) for i in range(3)]


def scan_bounds(stage):
    """A wider observation volume does not expand the permitted construction footprint."""
    target = bounds(stage["cells"])
    box = stage.get("scanBox", target)
    if (not isinstance(box, list) or len(box) != 6 or any(type(v) is not int for v in box) or
            any(box[i] > target[i] or box[i + 3] < target[i + 3] for i in range(3))):
        raise ValueError("scanBox должен целиком содержать клетки этапа")
    return box


def scan_cells(msg):
    import cellar
    cells = cellar.parse_scan(msg)
    if cells is None:
        raise ValueError("скан не прочитан")
    # A body hides that block in the scan. It cannot prove an excavation is empty.
    m = re.search(r"columns x (-?\d+)\.\..*?rows z (-?\d+)\.\.", msg)
    x0, z0 = int(m[1]), int(m[2])
    y, zi = None, 0
    for line in msg.splitlines():
        if re.fullmatch(r"y=-?\d+", line.strip()):
            y, zi = int(line.strip()[2:]), 0
        elif y is not None and line.startswith("  "):
            for xi, char in enumerate(line.strip()):
                if char in "@P":
                    cells[(x0 + xi, y, z0 + zi)] = "unseen-body"
            zi += 1
    return cells


from ctl import unsnowed     # the one helper: -snow, -snow2, -snow3 → -free


def remaining(stage, cells):
    import routine as r
    left = []
    for cell in stage["cells"]:
        actual = cells.get(tuple(cell[:3]), "air")
        if actual == "unseen-body":
            raise ValueError("клетку закрывает житель: нужен повторный осмотр")
        if stage["kind"] == "build":
            wanted = cell[3]
            same_fence = any(wanted.startswith(prefix) and actual.startswith(prefix)
                             for prefix in ("wattle-sticks-", "wattlegate-sticks-", "roughhewnfence-", "roughhewnfencegate-"))
            # Exact is exact but for the snow fallen on it since (a bench's slab outdoors: plankslab-pine-down-snow, 15.10).
            matches = unsnowed(actual) == unsnowed(wanted) if stage.get("exact") else (r.norm(actual) == r.norm(wanted) or same_fence or
                    (stage.get("acceptSoil") and wanted.startswith("soil-") and re.match(r"^(soil-|forestfloor)", actual)) or
                    (stage.get("accept") and re.search(stage["accept"], actual)))
            if matches:
                continue
            # Snow that fell after the stage was drawn is no stranger's block: the build sets its block in place of it
            # (the floor stage names only the ground it saw then).
            if actual != "air" and not actual.startswith("snowlayer-") and \
                    not re.search(stage.get("replaceable", r"^(tallgrass|snowlayer|fern|flower|loose)"), actual):
                raise ValueError("на месте стройки чужой или неубранный блок %s у %s" % (actual, cell[:3]))
            left.append(cell)
        elif actual == "air" or actual.startswith("snowlayer-"):
            continue                        # dug out; snow fell into the open pit since
        elif re.search(stage["only"], actual):
            left.append(cell)
        else:
            raise ValueError("копка не разрешена для %s у %s" % (actual, cell[:3]))
    return left


def required(ctx):
    """Reserve unfinished phase components and their recipe inputs, shared by tidy and gifts."""
    import routine as r
    need = {}
    for p in ctx.view.get("projects") or []:
        # Workplans live in their builder's folder. An unassigned project cannot
        # reserve every neighbour's inventory or read a plan from their folder.
        if not p.get("workplan") or p.get("state") in ("done", "dropped") or p.get("builder") != ctx.id:
            continue
        work = load(ctx, p["workplan"])
        state = ((ctx.rt.st.get("sitework") or {}).get(str(p["id"])) or {}) if ctx.rt else {}
        for offset, stage in enumerate(work["stages"][state.get("phase", 0):]):
            if stage["kind"] != "build":
                continue
            if stage.get("verify") and offset:
                continue
            points = state.get("remaining", stage["cells"]) if offset == 0 else stage["cells"]
            for cell in points:
                code = r.norm(cell[3])
                need[code] = need.get(code, 0) + 1
        for code, n in list(need.items()):
            recipe = recipe_for(code)
            if recipe:
                for raw, count in recipe[1].items():
                    need[raw] = max(need.get(raw, 0), math.ceil(min(n, BATCH) / recipe[0]) * count)
    # A carpenter sawing boards must not hand away the matching log between trips.
    for raw, n in list(need.items()):
        if re.fullmatch(r"plank-[a-z]+", raw) and ctx.has("saw"):
            missing = max(0, n - ctx.count(r"^" + re.escape(raw) + r"$"))
            if missing:
                log = "log-placed-" + raw[len("plank-"):]
                need[log] = max(need.get(log, 0), math.ceil(missing / 12))
    return need


def recipe_for(code):
    import routine as r
    slab = re.fullmatch(r"plankslab-([a-z]+)", r.norm(code))
    if slab:
        # survival/recipes/grid/slabs/plankslabs.json: two same-wood boards, one slab.
        return 1, {"plank-" + slab[1]: 2}
    return next((v for k, v in RECIPES.items() if r.norm(k) == r.norm(code)), None)


def craft_code(code):
    import routine as r
    if re.fullmatch(r"plankslab-[a-z]+", r.norm(code)):
        return r.norm(code) + "-down-free"
    return next(k for k in RECIPES if r.norm(k) == r.norm(code))


def request(ctx, code, n, why):
    import routine as r
    d = r.from_store(ctx, code, n)
    if d:
        return d
    if re.fullmatch(r"plank-[a-z]+", code) and ctx.has("saw"):
        raw = "log-placed-" + code[len("plank-"):]
        have = ctx.count(r"^" + re.escape(raw) + r"(?:-|$)")
        missing = max(0, math.ceil(n / 12) - have)
        if missing:
            return r.gather(ctx, raw, missing) or r.await_build_supply(ctx, raw, missing, why)
        return r.Deed("site-saw-" + code, "выпилить доски для постройки",
                      ["craft", "what=" + code, "n=%d" % n], ok=r"^crafted [1-9]")
    if code == "stick":
        # A missing crate is not a reason for a carpenter to wait for two twigs.
        # Use the ordinary physical leaf-stripping skill (with its normal retry limits).
        return r.gather_land(ctx, code, n)
    return r.await_build_supply(ctx, code, n, why)


def supply(ctx, code, n):
    import routine as r
    d = r.from_store(ctx, r.norm(code), n)
    if d:
        return d
    recipe = recipe_for(code)
    if not recipe:
        return request(ctx, r.norm(code), min(n, 32), "подготовка участка")
    output, inputs = recipe
    batches = max(1, math.ceil(min(n, BATCH) / output))
    for raw, count in inputs.items():
        deficit = batches * count - ctx.count(r"^" + re.escape(raw))
        if deficit > 0:
            return request(ctx, raw, deficit, "материалы для " + code)
    # The existing recipes handle tools and consume real ingredients.
    canonical = craft_code(code)
    return r.Deed("site-craft-" + r.norm(code), "сделать для участка: " + code,
                  ["craft", "what=" + canonical, "n=%d" % (batches * output)], night=True, ok=r"crafted [1-9]")


def make_room(ctx):
    import routine as r
    if ctx.used() < 14:
        return None
    needed = required(ctx)
    stores = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("seal")]
    if not stores:
        return None
    for code, n in ctx.bag():
        if (r.TOOLS.match(code) or r.FOOD.search(code) or r.WEARABLE.match(code) or r.VALUABLE.search(code)
                or code.startswith(("treeseed-", "seeds-")) or
                any(r.norm(code).startswith(k) for k in needed)):
            continue
        reserve = 8 if code.startswith("log-placed-") else 2 if code in ("drygrass", "firewood") else 0
        reserve = max(reserve, r.building_keeps(ctx, code))
        total = ctx.count(r"^" + re.escape(code) + r"$")
        if total <= reserve:
            continue
        import workroom
        observed = workroom.unload(ctx, code, total - reserve)
        if observed:
            return observed
        if workroom.known(ctx):
            continue  # observed full, incompatible or locally blocked: no blind fallback
        if ctx.rt.flag("nostore-" + code, 0) > time.time():
            continue
        pos = min(stores, key=lambda s: math.dist(ctx.pos(), s["pos"]))["pos"]
        steps = [{"do": "goto", "x": pos[0], "y": pos[1], "z": pos[2], "near": 2.5},
                 {"do": "store", "what": "=" + code, "n": total - reserve}]
        return r.Deed("site-room-" + code, "освободить сумку для работ: " + code,
                      ["seq", "steps=" + json.dumps(steps, separators=(",", ":"))], night=True, ok=r"put [1-9]",
                      fail=lambda rt, c, msg: r.store_full(rt, c, msg, code))
    return None


def plan(ctx, rt, project):
    import routine as r
    import village
    pid, name = str(project["id"]), project["workplan"]
    work = load(ctx, name)
    signature = hashlib.sha256(json.dumps(work, sort_keys=True).encode()).hexdigest()[:16]
    states = rt.st.setdefault("sitework", {})
    state = states.setdefault(pid, {"name": name, "signature": signature, "phase": 0})
    if state["name"] != name or state["signature"] != signature:
        raise ValueError("план подготовки изменился во время работы; используйте новый заказ")
    index = state["phase"]
    if index >= len(work["stages"]):
        def complete(c):
            final = r.ctl.read_json(os.path.join(r.plans_dir(c), work["resultPlan"] + ".json"))
            if not final:
                raise ValueError("нет итогового чертежа")
            at = final["origin"]
            c.rt.st.setdefault("huts", {})["p" + pid] = {"complete": True, "plan": work["resultPlan"],
                "at": at, "t": round(time.time()), "project": True, "pid": int(pid)}
            village.project_set(c.data, int(pid), c.name(c.id), state="done", plan=work["resultPlan"],
                                at=at, size=final["size"], gate=[final["gate"][0], final["gate"][2]], note="место и все этапы проверены")
            # The entrance moved: an old completion flag cannot certify the new approach.
            village.set_done(c.data, c.vid, "path-p" + pid, None)
            village.diary_add(c.data, c.id, "подготовил и проверил: " + project["title"])
            c.rt.ask(None, important=True, text="Готово: %s. Этапы проверены в мире. Расскажи заказчику своими словами." % project["title"])
        yield r.Deed("site-done-" + pid, "завершить: " + project["title"], fn=complete, night=True)
        return
    phase = work["stages"][index]
    prefix = "site-%s-%s" % (pid, phase["key"])
    import siteobserve
    reposition = siteobserve.move(phase, state, prefix)
    if reposition:
        yield reposition
        return

    def checked(rr, c, msg):
        try:
            observed = scan_cells(msg or "")
            left = remaining(phase, observed)
        except ValueError:
            state.pop("remaining", None)
            if "observed" in locals() and siteobserve.schedule(phase, observed, msg or "", state):
                rr.st["aside"].pop(prefix + "-scan", None)
                return
            rr.st["aside"][prefix + "-scan"] = time.time() + 60
            raise
        state.pop("action", None)
        if not left:
            state["phase"] += 1
            state.pop("remaining", None)
            state.pop("delegated", None)
            rr.note("проверено: " + phase["label"])
        else:
            state["remaining"] = left
            state["materialCodes"] = sorted({observed[tuple(cell[:3])] for cell in left
                                             if tuple(cell[:3]) in observed})

    def rescan(rr, c, msg):
        state.pop("remaining", None)
        state.pop("action", None)

    action = state.get("action")
    if action:
        # Recreated verbatim by Routine._regen_hook even if the bag changed while the panel was stopped.
        yield r.Deed(prefix + "-work", phase["label"], action, done=rescan, fail=rescan,
                     ok=r"^(?:plan \S+: )?(?:dug|placed) \d+ of", quiet=True)
        return
    if "remaining" not in state:
        approach = siteobserve.approach(ctx, phase, prefix)
        if approach:
            yield approach
            return
        box = scan_bounds(phase)
        yield r.Deed(prefix + "-scan", "проверить: " + phase["label"], ["scan", "box=" + ",".join(map(str, box))],
                     done=checked, night=True)
        return
    left = state["remaining"]
    if phase["kind"] == "delegate":
        plan_name = "%s-%s" % (name, phase["key"])
        item = "dig:" + plan_name
        mine = [w for w in ctx.view.get("wants") or [] if w.get("for") == ctx.id and w.get("item") == item]
        if state.get("delegated") and (not mine or time.time() - state["delegated"] > 300):
            state.pop("remaining", None)
            state.pop("delegated", None)
            return
        if not mine:
            def delegate(c):
                path = os.path.join(r.plans_dir(c), plan_name + ".json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"kind": "dismantle", "name": plan_name,
                               "dig": sorted(left, key=lambda cell: (-cell[1], cell[0], cell[2])),
                               "only": "|".join(state["materialCodes"])}, f)
                village.post_want(c.data, c.id, c.name(c.id), item, 1, phase["label"])
                state["delegated"] = time.time()
            yield r.Deed(prefix + "-ask", "поручить соседу-мастеру: " + phase["label"], fn=delegate, night=True)
        elif not state.get("delegated"):
            state["delegated"] = time.time()
        return
    room = make_room(ctx)
    if room:
        yield room
        return
    if phase["kind"] == "dig":
        batch = sorted(left, key=lambda c: (-c[1], c[0], c[2]))[:BATCH]
        state["action"] = ["dig", "cells=" + json.dumps(batch, separators=(",", ":")),
                           # Mining.BlockMatcher accepts pipe-separated literal substrings, not Python regex.
                           "only=" + "|".join(state["materialCodes"]), "pickup=true", "takedown=true"]
    else:
        code = left[0][3]
        same = [cell for cell in left if cell[3] == code]
        count = ctx.count(r"^" + re.escape(r.norm(code)))
        if count <= 0:
            if ctx.used() >= 16:
                return  # no repeated take or craft into a completely full bag
            yield supply(ctx, code, len(same))
            return
        batch = sorted(same, key=lambda c: (c[1], c[0], c[2]))[:min(BATCH, count)]
        state["action"] = ["build", "cells=" + json.dumps(batch, separators=(",", ":"))]
        if phase.get("replace"):
            # Native only= is a literal filter, never the plan's Python regex.
            # Restrict it to replaceable blocks actually observed in these cells;
            # a container or different material placed meanwhile remains intact.
            permitted = [c for c in state.get("materialCodes", [])
                         if c != "air" and re.search(phase["replaceable"], c)]
            if permitted:
                state["action"] += ["replace=true", "only=" + "|".join(permitted)]
    yield from plan(ctx, rt, project)
