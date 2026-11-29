"""Autonomous forestry decisions. Speech, ambitions and relationships belong to the AI.

Orders are ordinary survival skills. No inventory edits or simulated completions.
Kept separate so the four village operators can edit their trades independently.
"""
import math
import json
import os
import re
import time

import jsonio

LOG_TARGET = 64
STICK_TARGET = 32
FUEL_TARGET = 32
STICK_KEEP = 4
FUEL_KEEP = 8


def target(ctx, item, default):
    """Use the existing village target command as a persistent high-level order."""
    value = (ctx.view.get("targets") or {}).get(item)
    if value is None:
        return default
    try:
        return max(0, int(value.get("n", default) if isinstance(value, dict) else value))
    except (ValueError, TypeError, OverflowError):
        return default


def remember(rt, key, msg):
    records = dict(rt.flag("forestry-results", {}))
    old = records.get(key) or {}
    records[key] = {"n": old.get("n", 0) + 1, "at": time.time(), "result": msg[:400]}
    rt.set_flag("forestry-results", records)


def recover_hook(job, good):
    """Recover completed forestry accounting even when the new inventory removes the deed.

    Only used when the panel lost its in-memory callback. These receipts do not
    issue orders, consume materials, settle neighbours' wants, or invent output.
    """
    import forest_scout
    hook = forest_scout.recover_hook(job, good)
    if hook:
        return hook
    if not good:
        return None
    key = job.get("key") or ""
    receipt, freshness, logs = None, False, False
    if key == "forestry-sticks":
        receipt = "seeds-sticks"
    elif key.startswith("timber-make-"):
        import timberwork
        code = key[len("timber-make-"):]
        if timberwork.recipe(code):
            receipt, freshness = "made-" + code, True
    elif key.startswith("forestry-store-"):
        receipt = "store-" + key[len("forestry-store-"):]
        freshness = key.startswith("forestry-store-timber-")
        logs = key == "forestry-store-logs"
    elif re.fullmatch(r"woodcut-[a-z]+", key):
        receipt, logs = "fell-" + key[len("woodcut-"):], True
    elif key in ("forestry-split", "forestry-split-stock"):
        receipt = "firewood"
    elif key == "tool-axe":
        receipt = "axe"
    elif key.startswith("forestry-take-"):
        freshness = True             # raw material/tool/output fetch may have belonged to timberwork
    if receipt is None and not freshness:
        return None

    def completed(state, c, msg):
        if freshness:
            state.set_flag("timber-observed-after", time.time())
        if receipt:
            remember(state, receipt, msg)
        if logs:
            state.set_flag("forestry-logs-after", time.time())
            if key.startswith("woodcut-"):
                remember_trunks(state, key[len("woodcut-"):], msg)
        if key == "forestry-sticks":
            state.set_flag("forestry-seeds-at", time.time())

    return completed


def log_requests(ctx):
    """A birch order cannot be satisfied by counting pine, or by felling more pine."""
    import routine as r
    out = {}
    for w in ctx.view.get("wants") or []:
        match = re.fullmatch(r"log-placed-([a-z]+)(?:-(?:ud|we|ns))?", str(w.get("item", "")))
        if match and int(w.get("for", 0)) != ctx.id and r.live_log_want(ctx, w):     # an old one of another wood: e270
            wood = match.group(1)
            out[wood] = out.get(wood, 0) + max(0, int(w.get("n", 0)))
    return out


def log_goals(ctx):
    """High-level reserves can include new species, not only the village's building style."""
    wood = ctx.wood()
    goals = {wood: target(ctx, "log-placed-" + wood, target(ctx, "log", LOG_TARGET))}
    for item in ctx.view.get("targets") or {}:
        match = re.fullmatch(r"log-placed-([a-z]+)", item)
        if match:
            goals[match[1]] = target(ctx, item, 0)
    return goals


def requested(ctx, item):
    return sum(max(0, int(w.get("n", 0))) for w in ctx.view.get("wants") or []
               if w.get("item") == item and int(w.get("for", 0)) != ctx.id)


def take_local(ctx, item, n):
    """Exact resource and this village, never the player's remote stock or reserved fuel."""
    import routine as r
    import stocks
    import stocktake
    if ctx.rt.flag("forestry-no-" + item, 0) > time.time():
        return None
    census = stocks.census(ctx.data)
    if not census or time.time() - (census.get("ts") or 0) > stocks.STALE:
        return None
    rows = [h for h in stocks.holdings(ctx.data) if h["kind"] == "store"
            and h.get("area") == "village-%s" % ctx.vid
            and stocktake.available(ctx.rt, h)
            and (h["code"].split(":")[-1] == item[1:] if item.startswith("=")
                 else h["code"].split(":")[-1].startswith(item))]
    if not rows:
        return None
    here = ctx.pos()
    rows.sort(key=lambda h: math.dist([here[0], here[-1]], [h["pos"][0], h["pos"][-1]]) if here else 0)
    pos, have = rows[0]["pos"], rows[0]["n"]
    take = "=" + rows[0]["code"].split(":")[-1]
    if here and math.dist([here[0], here[-1]], [pos[0], pos[-1]]) > 70:
        return r.Deed("forestry-home", "вернуться к деревенскому складу", ["travel", "%d,%d" % (pos[0], pos[-1])])
    return r.Deed("forestry-take-" + item.lstrip("="), "взять со склада: " + item.lstrip("="),
                  ["restock", take, "n=%d" % min(n, have, 32), "at=%d,%d,%d" % tuple(pos)],
                  ok=r"took (?!nothing)|взял", fail=lambda rt, c, msg: stocktake.failed(rt, c, msg, "forestry-no-" + item))


def deposit(ctx, code, n, key):
    import routine as r
    rt = getattr(ctx, "rt", None)
    if rt is not None and stores_full(ctx, rt, code):
        # Not carried to a store with no room once more (18.10 e269: Олеся's logs, «no store with room» five times
        # running before the routine set it aside): the store-full flag has the baskets woven meanwhile.
        return None
    here = ctx.pos()
    stores = [s for s in ctx.view.get("stores") or [] if s.get("pos") and not s.get("seal")]
    steps = []
    if stores and here:
        dest = min(stores, key=lambda s: math.dist([here[0], here[-1]], [s["pos"][0], s["pos"][-1]]))["pos"]
        if math.dist([here[0], here[-1]], [dest[0], dest[-1]]) > 70:
            return r.Deed("forestry-home", "вернуться с лесными припасами к складу", ["travel", "%d,%d" % (dest[0], dest[-1])])
        steps.append({"do": "goto", "x": dest[0], "y": dest[1], "z": dest[-1], "near": 2.5})
    # Exactly ONE bounded transfer. putaway's fallback used to transfer n a second time and drain the reserve.
    steps.append({"do": "store", "what": "=" + code, "n": n})
    def stored(state, c, msg):
        remember(state, "store-" + key, msg)
        if key == "logs":
            state.set_flag("forestry-logs-after", time.time())

    return r.Deed("forestry-store-" + key, "пополнить склад: " + code,
                  ["seq", "steps=" + json.dumps(steps, separators=(",", ":"))], ok=r"put [1-9]",
                  done=stored,
                  fail=lambda rt, c, msg: r.store_full(rt, c, msg, code))


def fresh_position(ctx):
    """Completion hooks receive the old context; only a recent body proves arrival."""
    import routine as r
    path = (ctx.entries.get(ctx.id) or {}).get("state")
    snapshot = (r.ctl.read_json(os.path.join(ctx.data, *path.split("/"))) if path else None) or {}
    return (snapshot.get("bot") or {}).get("pos") if 0 <= time.time() - snapshot.get("ts", 0) <= 10 else None


def sticks(ctx, rt):
    """Empty/high crowns change the next search area rather than endlessly retrying them."""
    import routine as r
    if rt.st.get("aside", {}).get("forestry-sticks", 0) > time.time():
        return None
    k = int(rt.flag("forestry-grove", 0))
    argv = ["strip", "r=48", "trees=3"]
    center = ctx.center()
    if k and center:
        angle = math.radians(((k - 1) % 8) * 45)
        argv += ["x=%d" % (center[0] + 90 * math.cos(angle)),
                 "z=%d" % (center[-1] + 90 * math.sin(angle))]
    grove = [int(a.split("=", 1)[1]) for a in argv if a.startswith(("x=", "z="))]

    def finished(state, c, msg):
        remember(state, "seeds-sticks", msg)
        state.set_flag("forestry-seeds-at", time.time())

    def failed(state, c, msg):
        if "forest area is still loading" in (msg or ""):
            state.st["aside"]["forestry-sticks"] = time.time() + 15
            return
        state.set_flag("forestry-grove", k + 1)
        # An entire circuit with no reachable crowns needs a different plan, not fast loops.
        state.st["aside"]["forestry-sticks"] = time.time() + (1800 if k and k % 8 == 0 else 45)

    here = ctx.pos()
    if grove and here and math.dist([here[0], here[-1]], grove) > 45:
        # Strip searches a 48 m grove. Reach its working area, not an arbitrary
        # centre cell (which can be a trunk or an isolated ledge). Leave enough
        # margin for travel's normal arrival tolerance and coordinate rounding.
        distance = math.dist([here[0], here[-1]], grove)
        approach = [int(g + (h - g) * 35 / distance)
                    for g, h in zip(grove, (here[0], here[-1]))]

        def approach_failed(state, c, msg):
            # A callback receives the context cached before departure. Read the
            # body once more; its old position would discard a reached grove.
            now = fresh_position(c)
            if now and math.dist([now[0], now[-1]], grove) <= 45:
                # The approach did its job even if a last hop failed. Let the
                # native gatherer assess actual crowns before abandoning them.
                state.st["aside"]["forestry-approach"] = time.time() + 5
                return
            failed(state, c, msg)

        return r.Deed("forestry-approach", "дойти до рощи за палками и семенами",
                      ["travel", "%d,%d" % tuple(approach)], fail=approach_failed)
    return r.Deed("forestry-sticks", "собрать палки и семена с доступной листвы", argv,
                  ok=r"(?:sticks|seeds) \+[1-9]", done=finished, fail=failed)


def remember_trunks(state, wood, msg):
    # Only failed chop steps, never a failed walk to a store.
    key = "forestry-unreachable-" + wood
    points = re.findall(r"\d+\.chop: (?:skipped|FAILED)\s*\(?no path to (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)", msg or "")
    # A tree named by place that is none (13.11 «Проба» Забава: a fruit tree's stem — «no matching tree within r=2 of
    # 47833 111 61029», ×4 in an evening, the same spot each time): that spot is left out of the next fellings too.
    points += re.findall(r"\d+\.chop: (?:skipped|FAILED)\s*\(?no matching tree within r=[1-4] of (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)",
                         msg or "")
    saved = [p for p in state.flag(key, []) if len(p) == 3 and time.time() - p[2] < 3600]
    import unreachable
    for x, _y, z in points:
        pos = [int(float(x)), int(float(z))]
        saved = [p for p in saved if p[:2] != pos]
        saved.append(pos + [time.time()])
        # The other woodcutters skip that trunk too (17.10 e197).
        unreachable.mark(getattr(state, "data", None), "trunk-" + wood, pos, getattr(state, "id", None), near=2)
    state.set_flag(key, saved[-24:])


def avoided(rt, wood):
    """The places of trees a felling of this wood is not sent to: where a walk found no way, or a tree named by place was
    none (an hour, shared by the village's woodcutters — unreachable.py)."""
    import unreachable
    key = "forestry-unreachable-" + wood
    blocked = [p[:2] for p in rt.flag(key, []) if len(p) == 3 and time.time() - p[2] < 3600]
    blocked += [p for p in unreachable.active(getattr(rt, "data", None), "trunk-" + wood) if p not in blocked]
    return blocked


# ---- the day's felling as facts for the agent (13.11 «Проба» Забава: «no matching tree» ×4 and she took it that the trees
# vanish — while she had felled four and put 14 logs away that day) ----

def felling_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "felling.json")


def record_felling(data, bot, msg):
    """What a felling's answer says of the day's work: trees felled («chop: felled N trees») and the logs put away («store:
    put N items into the container at x y z»), kept for the game day in brain/felling.json."""
    import ctl
    import dayplan
    trees = sum(int(n) for n in re.findall(r"chop: felled (\d+) tree", msg or ""))
    put = re.findall(r"store: put (\d+) items? into the container at (-?\d+) (-?\d+) (-?\d+)", msg or "")
    if not trees and not put:
        return
    day = dayplan.game_day(data)
    rec = ctl.read_json(felling_path(data, bot)) or {}
    if rec.get("day") != day:
        rec = {"day": day, "trees": 0, "logs": {}}
    rec["trees"] = int(rec.get("trees") or 0) + trees
    for n, x, y, z in put:
        key = "%s %s %s" % (x, y, z)
        rec["logs"][key] = int(rec["logs"].get(key) or 0) + int(n)
    jsonio.write(felling_path(data, bot), rec)


def felling_lines(data, bot):
    """The day's felling in words, as facts — [] when none: «Рубка сегодня: срублено 4 дерева; брёвен сложено 14 в склад у
    47827 111 61006». The trees are felled, not gone; a place that gave «no matching tree» was no tree to fell."""
    import ctl
    import dayplan
    rec = ctl.read_json(felling_path(data, bot)) or {}
    if rec.get("day") != dayplan.game_day(data) or not (rec.get("trees") or rec.get("logs")):
        return []
    n = int(rec.get("trees") or 0)
    logs = rec.get("logs") or {}
    where = "; ".join("%d — в склад у %s" % (v, k) for k, v in sorted(logs.items(), key=lambda kv: -kv[1])[:3])
    return ["Рубка сегодня (по твоим делам): срублено деревьев %d%s. Деревья не пропадают: «подходящего дерева нет» значит, "
            "что по тому месту нет дерева, которое рубят (плодовые не рубят, срубленное уже срублено) — смотри другое дерево "
            "(`find what=tree`)." % (n, ("; брёвен сложено: " + where) if where else "")]


def protected_felling(ctx):
    """Why the unfinished felling the body holds (bot.forestry, an order stopped half way: «chop resume=true») must not be
    gone back to, or None: its tree is of a species the village's rule turns down, or stands on the ground kept by the
    village's centre. The mod goes back to such a job by itself with the next chop (ForestWork.cs «first the unfinished
    felling») — 13.11 «Проба»: Забава's body went to the walnut again and again after the elder had said no."""
    try:
        sv = (ctx.state().get("bot") or {}).get("forestry") or {}
        if sv.get("phase") in (None, "done", "cancelled"):
            return None
        import village
        rules = village.tree_rules_for(ctx.data, ctx.id)
        m = re.match(r"^log-grown-([a-z]+)", str(sv.get("wood") or ""))
        if m and m.group(1) in rules["species"]:
            return "дерево по правилу деревни не рубят (%s)" % m.group(1)
        t, c = sv.get("trunk"), rules.get("center")
        if t and c and math.dist([t[0], t[-1]], [c[0], c[-1]]) < rules["area"]:
            return "дерево стоит у домов деревни — без просьбы не рубят"
    except Exception:      # noqa: BLE001
        pass
    return None


def logs_fresh(ctx, rt):
    import stocks
    after = rt.flag("forestry-logs-after", 0)
    return not after or (ctx.state().get("ts", 0) >= after
                         and (stocks.census(ctx.data) or {}).get("ts", 0) >= after)


def nowhere_to_put(ctx, rt):
    """The bag nearly full and the village's stores take no more (no store on the board, a deposit found no room within
    the hour, or the census sees no free place): felling now only drops logs on the ground (17.10 e198 Смоляной Бор:
    Олеся and Чеслава went on felling with 97 logs in the bag and «no store with room», Твердислав's bag 16/16 and his
    firewood falling to the ground)."""
    import routine as r
    # A bag already heavy with logs and the stores full: the next tree's logs have nowhere to go either, however many
    # places the bag has left (18.10 e273: Твердислав went felling for the store's 200 with 61 logs in the bag, the
    # three baskets 0 places free; e269: Олеся carried 21 logs to them five times running).
    if ctx.count(r"^log-placed-") >= LOGS_HEAVY and stores_full(ctx, rt, "log-placed-"):
        return True
    if ctx.used() < 13:
        return False
    if not ctx.view.get("stores"):
        return True
    now = time.time()
    if any(rt.flag("nostore-" + c, 0) > now for c, _n in ctx.bag() if c.startswith("log-placed-") or c in ("firewood", "stick")):
        return True
    room = r.store_room(ctx)
    return room is not None and room < 4


LOGS_HEAVY = 16         # logs in the bag that are a load to put away, not a few for the work at hand


def stores_full(ctx, rt, prefix):
    """No store takes any more of it: a putaway of it found no room in the last hour, or no place free that takes
    anything by the census (a stack of it not yet full may take a few — the putaway finds out)."""
    import routine as r
    now = time.time()
    bag = ctx.bag() if hasattr(ctx, "bag") else []
    if any(rt.flag("nostore-" + c, 0) > now for c, _n in bag if c.startswith(prefix)):
        return True
    room = r.store_room(ctx)
    return room is not None and room < 1


def fell(ctx, rt, wood, needed=None):
    import routine as r
    if nowhere_to_put(ctx, rt):
        return None
    if not logs_fresh(ctx, rt):
        if time.time() - rt.flag("forestry-logs-after", 0) < 90:
            return r.Deed("forestry-log-settle", "убрать топор после сдачи брёвен", ["wait", "sec=5"], quiet=True)
        return None                  # broken census must not cause more felling or block other work forever
    deed = r.woodcut(ctx, wood)
    if deed and deed.key.startswith("woodcut-"):
        deed.ok = r"felled (?:[1-9]|the log-grown-)"
        if needed is not None:
            # A small stock top-up starts with one tree and is re-evaluated after
            # its actual yield reaches the store. Larger requests still batch work.
            trees = max(1, min(4, math.ceil(needed / 8)))
            deed.argv = [a for a in deed.argv if not a.startswith("n=")] + ["n=%d" % trees]
        if not any(str(a).startswith("avoid=") for a in deed.argv):
            blocked = avoided(rt, wood)
            if blocked:
                deed.argv = list(deed.argv) + ["avoid=" + json.dumps(blocked[-24:], separators=(",", ":"))]
        previous_fail = deed.fail

        def done(state, c, msg):
            remember_trunks(state, wood, msg)
            try:
                record_felling(c.data, c.id, msg)
            except Exception:      # noqa: BLE001
                pass
            state.set_flag("forestry-logs-after", time.time())
            remember(state, "fell-" + wood, msg)

        def failed(state, c, msg):
            remember_trunks(state, wood, msg)
            if previous_fail:
                previous_fail(state, c, msg)

        deed.done, deed.fail = done, failed
    return deed


def resin(ctx, rt):
    """Look while working in a new grove; an empty search only rests that area."""
    import routine as r
    import sales
    here = ctx.pos()
    promised = sales.keep(ctx, "resin")
    goal = target(ctx, "resin", r.RESIN_KEEP) + promised
    carried = ctx.count(r"^resin$")
    if not here or (carried >= promised and carried + (r.stored(ctx, r"^resin$") or 0) >= goal):
        return
    if rt.st.get("aside", {}).get("forestry-resin", 0) > time.time():
        # The looking-over is set aside: no walk to the pines either (13.10 e73, Гордей: «дойти до сосновой рощи» and
        # «дойти до рощи за палками» in turn every 15 s for half an hour — 83 % walking, nothing gathered at either end).
        return
    import forest_scout
    if promised > carried and forest_scout.active(rt):
        yield from forest_scout.plan(ctx, rt)
        return
    center = [int(here[0]), int(here[-1])]
    now = time.time()
    spots = [p for p in rt.flag("forestry-resin-spots", [])
             if isinstance(p, list) and len(p) == 3 and p[2] > now]
    routes = [p for p in rt.flag("forestry-resin-routes", [])
              if isinstance(p, list) and len(p) == 3 and p[2] > now]

    def route_failed(state, c, msg):
        saved = [p for p in state.flag("forestry-resin-routes", [])
                 if isinstance(p, list) and len(p) == 3 and p[2] > time.time()
                 and math.dist(center, p[:2]) >= 16]
        state.set_flag("forestry-resin-routes", (saved + [center + [time.time() + 900]])[-16:])
        state.set_flag("forestry-resin-target", None)

    planned = rt.flag("forestry-resin-target")
    if promised > carried and isinstance(planned, list) and len(planned) == 2:
        center = planned
        distance = math.dist([here[0],here[-1]],center)
        if distance > 45:
            point = [int(g+(h-g)*35/distance) for g,h in zip(center,(here[0],here[-1]))]

            def unreachable(state, c, msg):
                arrived = fresh_position(c)
                if arrived and math.dist([arrived[0], arrived[-1]], center) <= 45:
                    # The final hop can fail while already inside the work area.
                    # Keep the grove for an actual native forage, as with leaves.
                    state.st["aside"]["forestry-resin-approach"] = time.time() + 5
                    return
                route_failed(state, c, msg)

            yield r.Deed("forestry-resin-approach", "дойти до сосновой рощи за торговой партией смолы",
                         ["travel", "%d,%d"%tuple(point)], fail=unreachable)
            return
    if (any(math.dist(center, p[:2]) < 48 for p in spots)
            or any(math.dist(center, p[:2]) < 16 for p in routes)):
        if carried < promised:
            # A trading order justifies seeking another known pine grove.
            # The explored board supplies places; we do not invent resources.
            known = list((ctx.view.get("finds") or {}).get("trees pine", []))
            known += [{"pos": point} for point in forest_scout.groves(rt)]
            candidates = [f["pos"] for f in known
                          if len(f.get("pos") or []) == 3
                          and math.dist(center, [f["pos"][0], f["pos"][-1]]) > 45
                          and all(math.dist([f["pos"][0], f["pos"][-1]], p[:2]) >= 48 for p in spots)
                          and all(math.dist([f["pos"][0], f["pos"][-1]], p[:2]) >= 16 for p in routes)]
            if candidates:
                tree = min(candidates, key=lambda p: math.dist(center, [p[0],p[-1]]))
                grove = [tree[0],tree[-1]]
                # Save the actual search centre before walking. The safe edge
                # can overlap the previously inspected area; it is not the grove.
                yield r.Deed("forestry-resin-route", "выбрать известную сосновую рощу для сбора смолы",
                             fn=lambda c: rt.set_flag("forestry-resin-target", grove))
            else:
                yield from forest_scout.plan(ctx, rt)
        return

    def finished(state, c, msg):
        # Capacity, interruption and transient failures say nothing about what
        # remains in the grove. Keep its target; needs/tidy can make room first.
        if "bag is full" in (msg or "") or not re.search(r"foraged resin|nothing to forage within|foraged nothing from", msg or ""):
            state.st["aside"]["forestry-resin"] = time.time() + 60
            return
        if re.search(r"foraged nothing from.*out of my reach", msg or ""):
            route_failed(state, c, msg)
            return
        # A grove found without resin rests until it grows again: 168 game hours, about 6 real ones (13.10 the same two
        # groves looked over every half hour since the evening before, empty each time).
        expiry = time.time() + (7200 if re.search(r"foraged resin", msg or "") else 6 * 3600)
        saved = [p for p in state.flag("forestry-resin-spots", [])
                 if isinstance(p, list) and len(p) == 3 and p[2] > time.time()
                 and math.dist(center, p[:2]) >= 48]
        state.set_flag("forestry-resin-spots", (saved + [center + [expiry]])[-16:])
        state.set_flag("forestry-resin-target", None)
        remember(state, "resin", msg)

    yield r.Deed("forestry-resin", "осмотреть здешние сосны на смолу",
                 ["forage", "what=resin", "r=48", "n=4", "x=%d" % center[0], "z=%d" % center[1]],
                 ok=r"foraged resin", done=finished, fail=finished)


def plan(ctx, rt, stage):
    import routine as r
    wood = ctx.wood()
    fuel_target = target(ctx, "firewood", FUEL_TARGET)
    stick_target = target(ctx, "stick", STICK_TARGET)
    if not ctx.has("axe"):
        axe = take_local(ctx, "axe-", 1)
        if axe:
            yield axe
            return
        if ctx.count(r"^stick$") < 1:
            yield take_local(ctx, "=stick", 4) or sticks(ctx, rt)
            return
        if not ctx.count(r"^axehead-") and not ctx.count(r"^flint$"):
            yield take_local(ctx, "=flint", 2) or r.gather_land(ctx, "flint", 2)
            return
        yield r.Deed("tool-axe", "сделать свой каменный топор", ["tool", "axe"],
                     ok=r"crafted [1-9] axe", done=lambda state, c, msg: remember(state, "axe", msg))
        return

    # Old personal requests otherwise prevent gives() from sharing this resource forever.
    for w in ctx.view.get("wants") or []:
        if int(w.get("for", 0)) == ctx.id and w.get("item") in ("stick", "firewood"):
            if ctx.count("^" + w["item"] + "$") >= int(w["n"]):
                yield r.Deed("forestry-have-" + str(w["id"]), "снять выполненную просьбу: " + w["item"],
                             fn=lambda c, wid=w["id"], n=w["n"]: r.village.settle_want(c.data, wid, n, by=c.name(c.id), giver=c.id))

    for species, n in log_requests(ctx).items():
        prefix = "log-placed-" + species + "-"
        carried = ctx.count("^" + re.escape(prefix))
        if carried < min(n, 32):
            # woodcut already deposits its output: fetch the actual requested species for gives().
            yield take_local(ctx, prefix, min(n - carried, 32)) or fell(ctx, rt, species, needed=min(n - carried, 32))

    import charcoal_duty
    yield from charcoal_duty.plan(ctx, rt)
    if nowhere_to_put(ctx, rt) and getattr(ctx, "vid", None) is not None:
        # The load of logs onto the stack by the store, as a player stacks them (18.10 e282: the baskets full, no reeds
        # for another, Олеся's 21 and Твердислав's 110 logs going nowhere).
        import woodstack
        yield from woodstack.put_deeds(ctx, rt)
        # A store more, as a player would make room before felling on: the reed basket of the steward's work (cut tops,
        # weave, set it in the storehouse) — the woodcutter's knife does it as well.
        yield from r.baskets(ctx, rt)
    fuel = ctx.count(r"^firewood$")
    fuel_wanted = requested(ctx, "firewood")
    fuel_stored = r.stored(ctx, r"^firewood$") or 0
    reserve = FUEL_KEEP + min(fuel_wanted, 32)
    if charcoal_duty.working(ctx, rt):
        reserve = max(reserve, r.CHARPIT_FIREWOOD + 4)
    if fuel < reserve:
        have = take_local(ctx, "=firewood", reserve - fuel)
        if have:
            yield have
        elif ctx.count(r"^log-placed-") and ctx.used() < 16:
            yield r.Deed("forestry-split", "наколоть дров для печей и соседей", ["firewood", "n=%d" % min(32, reserve - fuel)],
                         ok=r"crafted [1-9].*firewood", done=lambda state, c, msg: remember(state, "firewood", msg))
        else:
            yield take_local(ctx, "log-placed-", 8) or fell(ctx, rt, wood)
    elif fuel_stored < fuel_target and fuel > reserve:
        yield deposit(ctx, "firewood", min(fuel - reserve, fuel_target - fuel_stored), "firewood")
    elif fuel_stored < fuel_target and ctx.count(r"^log-placed-") and ctx.used() < 16:
        yield r.Deed("forestry-split-stock", "дрова в общий запас", ["firewood", "n=16"],
                     ok=r"crafted [1-9].*firewood", done=lambda state, c, msg: remember(state, "firewood", msg))
    elif fuel_stored < fuel_target:
        yield take_local(ctx, "log-placed-", 8) or fell(ctx, rt, wood)

    for deed in r.woodshed_stock(ctx, rt, reserve=reserve):
        # This shared helper normally calls routine.gather -> woodcut directly.
        # Forestry must retain the same bounded batch, receipts and census gate.
        if deed and deed.key == "woodcut-" + wood:
            deed = fell(ctx, rt, wood, needed=8)
        yield deed
    import timberwork
    yield from timberwork.plan(ctx, rt)
    # Exact species and actual stack codes: birch in a bag must not be deposited as pine.
    code, have = ctx.best(r"^log-placed-")
    reserved_logs = log_requests(ctx).get(code.split("-")[2], 0) if code else 0
    if code and have > max(8, reserved_logs):
        yield deposit(ctx, code, have - max(8, reserved_logs), "logs")
    for species, goal in log_goals(ctx).items():
        stock = r.stored(ctx, "^log-placed-" + re.escape(species) + "-")
        if stock is not None:
            stock += ctx.count("^log-placed-" + re.escape(species) + "-")     # its own load is the stock too (e273)
        if stock is not None and stock < goal:
            yield fell(ctx, rt, species, needed=goal-stock)

    # Resin is a rare, local opportunity. Check a fresh grove before a recurring
    # stick order sends us away again; empty spots already have a bounded cooldown.
    resin_count = ctx.count(r"^resin$")
    import sales
    resin_keep = max(2, sales.keep(ctx, "resin"))
    if resin_count > resin_keep:
        yield deposit(ctx, "resin", resin_count - resin_keep, "resin")
    yield from resin(ctx, rt)

    stick_count = ctx.count(r"^stick$")
    stick_stock = r.stored(ctx, r"^stick$") or 0
    keep = STICK_KEEP + min(requested(ctx, "stick"), 32)
    if stick_count > keep and stick_stock < stick_target:
        yield deposit(ctx, "stick", min(stick_count - keep, stick_target - stick_stock), "sticks")
    elif stick_count < keep or stick_stock + stick_count < stick_target + STICK_KEEP:
        yield sticks(ctx, rt)

    # Seed collection remains useful after the fuel and building stock goals are met.
    if not ctx.count(r"^treeseed-") and time.time() - rt.flag("forestry-seeds-at", 0) > 1800:
        yield sticks(ctx, rt)
