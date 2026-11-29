"""Prepare explicit garden beds with actual soil, including requested fertility upgrades.

The model supplies bedSoil when an upgrade is wanted. Better soil is acquired before
digging, crops and richer ground are preserved, and native scans confirm every result.
"""
import json
import math
import re
import time

SOFT = re.compile(r"^(air$|tallgrass-|fern-|snowlayer-)")
GROUND = re.compile(r"^(soil-|farmland-)")
GRADES = {grade: index for index, grade in enumerate(("verylow", "low", "medium", "compost", "high"))}


def fertility(code):
    m = re.fullmatch(r"(?:soil-([a-z]+)-[a-z]+|farmland-(?:dry|moist)-([a-z]+))", code or "")
    return next((x for x in m.groups() if x), None) if m else None


def scan_box(bed):
    return [bed[0]-1, bed[1], bed[2]-1, bed[3]+1, bed[1]+2, bed[5]+1]


def read_scan(message, bed):
    import sitework
    box = scan_box(bed)
    header = re.search(r"columns x (-?\d+)\.\.(-?\d+) west to east, rows z (-?\d+)\.\.(-?\d+)", message or "")
    if not header or tuple(map(int, header.groups())) != (box[0], box[3], box[2], box[5]):
        raise ValueError("осмотр не покрывает назначенную грядку")
    layers, height = {}, None
    for line in message.splitlines():
        if re.fullmatch(r"y=-?\d+", line.strip()):
            height = int(line.strip()[2:])
            layers[height] = []
        elif height is not None and line.startswith("  "):
            layers[height].append(line.strip())
    if set(layers) != set(range(box[1], box[4]+1)) or any(
            len(rows) != box[5] - box[2] + 1 or any(len(row) != box[3] - box[0] + 1 for row in rows)
            for rows in layers.values()):
        raise ValueError("осмотр грядки неполон")
    return sitework.scan_cells(message)


def step_off(message, observed, bed, targets, hidden):
    """A supported, scanned step next to the bed, so one's own body does not hide the hole."""
    from siteobserve import self_position
    here = self_position(message)
    if not here or tuple(here) not in hidden:
        return None
    box, choices = scan_box(bed), []
    for x in range(box[0], box[3]+1):
        for z in range(box[2], box[5]+1):
            if (x,bed[1],z) in targets or (x,z) == (here[0],here[2]):
                continue
            support = observed.get((x,bed[1],z), "air")
            if not re.match(r"^(soil-|farmland-|forestfloor-|packeddirt$|cobblestone-)", support):
                continue
            if any(observed.get((x,y,z),"air") != "air" for y in (bed[1]+1,bed[1]+2)):
                continue
            point = [x+0.5,bed[1]+1,z+0.5]
            distance = math.dist([here[0]+0.5,here[1],here[2]+0.5],point)
            inside = bed[0] <= x <= bed[3] and bed[2] <= z <= bed[5]
            # Farmland's feet height is fractional: standing on another bed cell
            # would hide that soil next, producing an endless inspection shuffle.
            if inside and support.startswith("farmland-"):
                continue
            if distance <= 32:
                choices.append((inside,distance,point))
    return min(choices)[2] if choices else None


def required(ctx):
    import gardenwork
    from routine import garden_project
    saved = ctx.rt.flag("garden-ground") if ctx.rt else None
    if not saved:
        return {}
    project = garden_project(ctx)
    design = gardenwork.layout(ctx, project) if project and project.get("state") == "done" else None
    if not design or design.get("key") != saved.get("layout"):
        return {}
    need = {}
    for bed in saved.get("beds", {}).values():
        for point in bed.get("targets", []):
            code = (bed.get("soils") or {}).get(",".join(map(str, point)), "soil-low-none")
            need[code] = min(64, need.get(code, 0) + 1) if code != "soil-low-none" else 1
    return need


def deeds(ctx, rt, design):
    from routine import Deed, from_store, want_once

    if ctx.hour() is None or not 6 <= ctx.hour() < 15:
        return
    key = design["key"]
    saved = rt.flag("garden-ground") or {}
    if saved.get("layout") != key:
        saved = {"layout": key, "beds": {}}
        rt.set_flag("garden-ground", saved)

    def current(index):
        root = rt.flag("garden-ground") or {}
        return root.setdefault("beds", {}).setdefault(str(index), {}) if root.get("layout") == key else None

    # Survey the whole drawing before the first supply trip. Failed/unloaded beds
    # keep their own cooldown, so one unknown corner never stops the other beds.
    indices = sorted(range(len(design["beds"])),
                     key=lambda i: bool(saved["beds"].get(str(i), {}).get("checked")))
    for i in indices:
        bed = design["beds"][i]
        state = saved["beds"].setdefault(str(i), {})
        if state.get("prepared") or state.get("after", 0) > time.time():
            continue
        prefix = "garden-ground-%d" % i
        grade = (design.get("soil") or [None] * len(design["beds"]))[i]
        water = {tuple(p) for p in design.get("water", [])}
        label = ("улучшить почву на грядке %d" if grade else "подготовить лесную подстилку на грядке %d") % (i + 1)

        def failed(r, c, msg, index=i):
            s = current(index)
            if s is None:
                return
            s.pop("action", None)
            s.pop("move", None)
            s["after"] = time.time() + 600
            detail = (msg or "грунт не проверен")[:240]
            if s.get("notice") != detail and r.ask(r.brain, "Подготовка грядки %d отложена: %s" % (index + 1, detail)):
                s["notice"] = detail

        if state.get("move"):
            point = state["move"]
            def moved(r, c, msg, index=i):
                s = current(index)
                if s is not None:
                    s.pop("move", None)
                    s.pop("action", None)
                    s["after"] = 0
            yield Deed(prefix + "-step-aside", "сойти с подготовленной клетки грядки",
                       ["goto", "x=%s" % point[0], "y=%s" % point[1], "z=%s" % point[2], "near=0.1"],
                       done=moved, fail=failed)
            return

        action = state.get("action")
        if action and time.time() - state.get("checked", 0) <= 90:
            point, actual, soil = action["point"], action["actual"], action.get("soil", "soil-low-none")
            drop = "soil-low-none" if actual.startswith("forestfloor-") else "soil-%s-none" % fertility(actual)
            if (actual == "air" or drop != soil) and not ctx.count(r"^" + re.escape(soil) + "$" ):
                # Carry a single stack for all surveyed beds. Targets persist through
                # reloads and are removed only by native readback after replacement.
                amount = min(64, max(1, sum(
                    (b.get("soils") or {}).get(",".join(map(str, p)), "soil-low-none") == soil
                    for b in saved["beds"].values() for p in b.get("targets", []))))
                supply = from_store(ctx, soil, amount) or want_once(ctx, soil, amount, "подготовить почву грядки, сохранив посевы")
                if supply:
                    yield supply
                return

            def rescan(r, c, msg, index=i):
                s = current(index)
                if s is not None:
                    s.pop("action", None)
                    s["after"] = 0

            steps, available, picked = [], {}, 0
            for cell in (action.get("batch") or [action])[:8]:
                point, actual, soil = cell["point"], cell["actual"], cell.get("soil", "soil-low-none")
                drop = "soil-low-none" if actual.startswith("forestfloor-") else "soil-%s-none" % fertility(actual)
                if actual == "air" or drop != soil:
                    if soil not in available:
                        available[soil] = ctx.count(r"^" + re.escape(soil) + "$")
                    if available[soil] < 1:
                        continue
                    available[soil] -= 1
                # Fill each hole before digging the next; the native garden guard
                # rechecks plants, soil identity and occupants at every cell.
                if actual != "air":
                    only = "forestfloor-" if actual.startswith("forestfloor-") and not grade else actual
                    steps.append(dict(do="dig", cells=[point], only=only, pickup=True, garden=True))
                steps.append(dict(do="build", cells=[point + [soil]]))
                picked += 1
            if not picked:
                return
            work_label = label + (": участок %d клеток" % picked if picked > 1 else "")
            yield Deed(prefix + "-work", work_label,
                       ["seq", "steps=" + json.dumps(steps, separators=(",", ":")), "label=" + work_label],
                       done=rescan, fail=failed, ok=r"placed 1 of 1")
            return

        def checked(r, c, msg, index=i, bed=bed, grade=grade, water=water):
            s = current(index)
            if s is None:
                return
            try:
                observed = read_scan(msg or "", bed)
            except (ValueError, TypeError, AttributeError) as exc:
                failed(r, c, str(exc), index)
                return
            known = {tuple(p) for p in s.get("targets", [])}
            choices, pending, hidden, blocked, soils = [], set(), set(), False, {}
            for z in range(bed[2], bed[5] + 1):
                for x in range(bed[0], bed[3] + 1):
                    point = (x, bed[1], z)
                    point_key = ",".join(map(str, point))
                    wanted = "soil-%s-none" % grade if grade and point not in water else "soil-low-none"
                    # scan_cells is sparse: a parsed '.' is omitted, not missing data.
                    actual, above = observed.get(point, "air"), observed.get((x, bed[1] + 1, z), "air")
                    # Unloaded/hidden data is never proof that a cell is clear.
                    if actual in (None, "unseen-body", "?"):
                        blocked = True
                        if actual == "unseen-body":
                            hidden.add(point)
                        if point in known:
                            pending.add(point)
                            soils[point_key] = (s.get("soils") or {}).get(point_key, wanted)
                        continue
                    rank = fertility(actual)
                    upgrade = grade and point not in water and rank in GRADES and GRADES[rank] < GRADES[grade]
                    if GROUND.match(actual) and not upgrade:
                        continue
                    eligible = upgrade or actual.startswith("forestfloor-") or (point in known and actual == "air")
                    if eligible:
                        pending.add(point)  # written before digging, retained after cancellation/reload
                        soils[point_key] = wanted
                        if above is not None and SOFT.match(above):
                            choices.append((list(point), actual, wanted))
                        else:
                            blocked = True
                            if above == "unseen-body":
                                hidden.add((x,bed[1]+1,z))
                    elif point in known:
                        pending.add(point)  # someone changed this cell; never overwrite the replacement
                        soils[point_key] = (s.get("soils") or {}).get(point_key, wanted)
                        blocked = True
            s.update(targets=[list(p) for p in sorted(pending)], soils=soils, checked=time.time())
            s.pop("action", None)
            if choices:
                point, actual, soil = choices[0]
                s["action"] = dict(point=point, actual=actual, soil=soil)
                s["action"]["batch"] = [dict(point=p, actual=a, soil=w) for p, a, w in choices[:8]]
                s["after"] = 0
            elif blocked:
                point = step_off(msg, observed, bed, pending, hidden)
                if point:
                    s.update(move=point, after=0)
                else:
                    failed(r, c, "клетку закрывает житель, растение или другой блок; нужен повторный осмотр", index)
            else:
                s.update(prepared=True, after=0)
                work = r.flag("garden-work") or {}
                if work.get("layout") == key:
                    work.get("beds", {}).get(str(index), {}).pop("after", None)

        # Observe a narrow ring and head clearance for a safe step off one's own hole.
        box = scan_box(bed)
        yield Deed(prefix + "-scan", "проверить грунт грядки %d" % (i + 1),
                   ["scan", "box=" + ",".join(map(str, box))], done=checked, fail=failed)
        return


def prepared(rt, design, index):
    saved = rt.flag("garden-ground") or {}
    return saved.get("layout") == design["key"] and saved.get("beds", {}).get(str(index), {}).get("prepared", False)
