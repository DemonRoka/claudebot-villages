"""Persisted work on explicitly designed garden beds; paths/water are outside cultivation.

The model chooses bedCrops in the building plan. Ordinary farming and resumption are local.
Legacy rectangular gardens remain handled by routine.py.
"""
import hashlib
import json
import os
import re
import time


def layout(ctx, project):
    from routine import ctl
    plan = ctl.read_json(os.path.join(ctx.data, "claudebots", str(project.get("builder") or ""),
                                    "plans", str(project.get("plan")) + ".json")) or {}
    if "beds" not in plan:
        return None
    beds = plan.get("beds") or []
    if not beds or any(not isinstance(b, list) or len(b) != 6 or b[0] > b[3] or b[2] > b[5]
                       or b[1] != b[4] for b in beds):
        return {"invalid": "invalid garden bed geometry"}
    water = plan.get("waterReservations") or []
    if (not isinstance(water, list) or any(not isinstance(p, list) or len(p) != 3
            or any(type(n) is not int for n in p)
            or not any(b[0] <= p[0] <= b[3] and b[2] <= p[2] <= b[5] and p[1] == b[1] for b in beds)
            for p in water) or len({tuple(p) for p in water}) != len(water)):
        return {"invalid": "water reservations must be unique cells inside the garden beds"}
    reserved = {(p[0], p[-1]) for p in water}
    cells = [[[x, z] for z in range(b[2], b[5] + 1) for x in range(b[0], b[3] + 1)
              if (x, z) not in reserved] for b in beds]
    if any(not c or len(c) > 400 for c in cells):
        return {"invalid": "garden bed is empty or exceeds 400 cells"}
    flat = [tuple(p) for c in cells for p in c]
    if len(set(flat)) != len(flat):
        return {"invalid": "garden beds overlap"}
    crops = (plan.get("bedCrops") or [])[:len(beds)]
    crops += [None] * (len(beds) - len(crops))
    if any(c is not None and not re.fullmatch(r"[a-z]+", c) for c in crops):
        return {"invalid": "bedCrops must contain crop names or null"}
    soil = plan.get("bedSoil") or [None] * len(beds)
    if (not isinstance(soil, list) or len(soil) != len(beds) or
            any(s is not None and s not in ("verylow", "low", "medium", "compost", "high") for s in soil)):
        return {"invalid": "bedSoil must specify one minimum fertility grade or null per bed"}
    # The crops are not part of the layout: they are read afresh for sowing. (Till 11.10 they were, and a crop chosen
    # anew — now the steward's `garden` handle — started the whole preparation again: scans, tilling, and one more
    # «огород» plot on the board.) A garden prepared under the old key keeps its progress.
    identity = [project["id"], beds, water]
    legacy = [project["id"], beds, water, crops]
    if any(soil):
        identity.append(soil)
        legacy.append(soil)
    key, old = (hashlib.sha256(json.dumps(i, separators=(",", ":")).encode()).hexdigest()[:16] for i in (identity, legacy))
    rt = getattr(ctx, "rt", None)
    if rt is not None:
        for name in ("garden-work", "garden-ground"):
            saved = rt.flag(name)
            if isinstance(saved, dict) and saved.get("layout") == old:
                saved["layout"] = key
    # Watering (the basins of waterReservations filled from the nearest water) is the steward's choice — the plan's
    # "irrigate", `garden вода да|нет`; false stops it, anything else keeps it. Like the crops, not part of the key.
    return dict(key=key, beds=beds, cells=cells, crops=crops, water=water, soil=soil, irrigate=plan.get("irrigate") is not False)


def irrigation(ctx, rt, design):
    """One resource-backed basin per errand; no model call for filling, walking or soil removal. Not while the plan says
    "irrigate": false (the steward's `garden вода нет`)."""
    from routine import Deed, from_store, want_once, village
    if design.get("irrigate") is False:
        return
    key = design["key"]
    saved = rt.flag("garden-work") or {}
    if saved.get("layout") != key:
        return
    water = saved.get("water") or {}
    pending = [(i, p) for i, p in enumerate(design["water"]) if not water.get(str(i), {}).get("filled")]
    if not pending:
        return
    if not ctx.count(r"^woodbucket$"):
        # Prefer existing goods. This request is shared with kitchen tasks, not a second bucket.
        d = from_store(ctx, "woodbucket", 1)
        if d:
            yield d
            return
        if ctx.count(r"^plank-") >= 5 and ctx.count(r"^(rope|flaxtwine)$"):
            yield Deed("garden-bucket", "собрать ведро для грядок и кухни", ["craft", "what=woodbucket", "n=1"], night=True)
            return
        if not ctx.count(r"^(rope|flaxtwine)$"):
            d = from_store(ctx, "rope", 1) or from_store(ctx, "flaxtwine", 1)
            if d:
                yield d
                return
            if ctx.count(r"^cattailtops$") >= 6:
                yield Deed("garden-rope", "сплести обвязку ведра из рогоза", ["craft", "what=rope", "n=1"], night=True)
                return
            if ctx.count(r"^flaxfibers$") >= 4:
                yield Deed("garden-twine", "свить нить для ведра", ["craft", "what=flaxtwine", "n=1"], night=True)
                return
        d = from_store(ctx, "plank", 5 - ctx.count(r"^plank-")) if ctx.count(r"^plank-") < 5 else None
        d = d or want_once(ctx, "woodbucket", 1, "для воды в огороде и на кухне")
        if d:
            yield d
        return
    now = time.time()
    bad_sources = saved.get("waterSources") or {}
    finds = ctx.view.get("finds") or {}
    sources = [w["pos"] for w in (finds.get("water") or []) if isinstance(w.get("pos"), list) and len(w["pos"]) == 3
               and bad_sources.get(",".join(map(str, w["pos"])), 0) <= now] if isinstance(finds, dict) else []
    if not sources:
        return
    for i, p in pending:
        if water.get(str(i), {}).get("after", 0) > now:
            continue
        source = min(sources, key=lambda s: (s[0]-p[0])**2 + (s[2]-p[2])**2)
        source_key = ",".join(map(str, source))

        def result(r, c, msg, i=i, source_key=source_key):
            current = r.flag("garden-work") or {}
            if current.get("layout") != key:
                return
            success = bool(re.search(r"poured [1-9].*litres.*basin|fresh water already at", msg or ""))
            status = current.setdefault("water", {}).setdefault(str(i), {})
            if success:
                status.update(filled=True, after=0)
            else:
                status["after"] = time.time() + 600
                if re.search(r"no fresh water|water access changed|no path|cannot reach the water", msg or ""):
                    current.setdefault("waterSources", {})[source_key] = time.time() + 600
                if not status.get("notice"):
                    status["notice"] = True
                    village.diary_add(c.data, c.id, "проверка воды для грядки: " + (msg or "")[:180])
            r.set_flag("garden-work", current)

        yield Deed("garden-water-%d" % i, "устроить воду в лунке грядки %d" % (i+1),
                   ["water", "pour=true", "prepare=true", "what=woodbucket",
                    "at=" + ",".join(map(str, p)), "source=" + ",".join(map(str, source))],
                   ok=r"poured [1-9].*litres.*basin|fresh water already at", done=result, fail=result)
        return


def deeds(ctx, rt, project, design):
    from routine import Deed, sow_kinds, village
    import farmweeds
    if project.get("state") != "done" or design.get("invalid"):
        return
    key = design["key"]
    saved = rt.flag("garden-work") or {}
    if saved.get("layout") != key:
        saved = {"layout": key, "beds": {}}
        rt.set_flag("garden-work", saved)
        # Old gravel findings concern an earlier geometry, not this prepared site.
        rt.set_flag("garden-bad", None)
        rt.set_flag("garden-scans", None)

    def update(r, index, **values):
        current = r.flag("garden-work") or {}
        if current.get("layout") != key:
            return                         # result of a superseded drawing
        current.setdefault("beds", {}).setdefault(str(index), {}).update(values)
        r.set_flag("garden-work", current)

    import gardensoil
    preparation = next(gardensoil.deeds(ctx, rt, design), None)
    if preparation:
        yield preparation
        return

    for i, cells in enumerate(design["cells"]):
        state = saved["beds"].get(str(i), {})
        if state.get("tilled") or state.get("after", 0) > time.time() or not gardensoil.prepared(rt, design, i):
            continue

        def tilled(r, c, msg, i=i, size=len(cells)):
            a = re.search(r"tilled (\d+)", msg or "")
            b = re.search(r"(\d+) already farmland", msg or "")
            count = (int(a[1]) if a else 0) + (int(b[1]) if b else 0)
            complete = count >= size
            # A blocked bed cannot monopolise the farmer while its ground is unchanged.
            # Keep the pause with this bed across reloads; other beds can still be prepared.
            delay = 600 if not complete and ("not soil" in (msg or "") or count == 0) else 0
            update(r, i, tilled=complete, count=count, after=time.time() + delay if delay else 0)
            # A prepared site is not automatically relocated because one cell changed.
            if "not soil" in (msg or "") and count < size:
                current = r.flag("garden-work") or {}
                if not current.get("soilNotice"):
                    current["soilNotice"] = True
                    r.set_flag("garden-work", current)
                    village.diary_add(c.data, c.id, "подготовленная грядка ещё не вся пригодна для вспашки: " + (msg or "")[:180])

        yield Deed("garden-till-%d" % i, "вспахать отдельную грядку %d" % (i + 1),
                   ["till", "cells=" + json.dumps(cells, separators=(",", ":"))],
                   ok=r"tilled [1-9]|already farmland", done=tilled, fail=tilled)
        return

    if any(not saved["beds"].get(str(i), {}).get("tilled") or not gardensoil.prepared(rt, design, i)
           for i in range(len(design["cells"]))):
        return                             # skipped/cooling beds are still unfinished

    if not saved.get("ready"):
        beds = design["beds"]
        area = [min(b[0] for b in beds), min(b[2] for b in beds), max(b[3] for b in beds), max(b[5] for b in beds)]

        def ready(c):
            village.set_done(c.data, c.vid, "garden", area, c.name(c.id), "отдельные грядки вспаханы; проходы и места воды сохранены")
            plots = [p for _, pl in village._places(village.load(c.data)) for p in pl.get("plots") or []]
            if not any(str(p.get("bot")) == str(c.id) and p.get("purpose") == "огород" and village._overlap(area, p["area"])
                       for p in plots):
                village.claim_plot(c.data, c.id, c.name(c.id), area, "огород")      # once: not again on every re-acceptance
            current = rt.flag("garden-work") or {}
            if current.get("layout") == key:
                current["ready"] = True
                rt.set_flag("garden-work", current)
                rt.set_flag("garden-beds", sum(len(c) for c in design["cells"]))
        yield Deed("garden-ready", "принять вспаханные грядки", fn=ready, quiet=True)
        return

    now = time.time()
    yield from irrigation(ctx, rt, design)
    # The field's season by the forecast for this garden (farmseason): in a winter's field — nothing grows and no crop's
    # sowing opens within two days — the bare beds are not weeded nor looked at every half hour (25.10:
    # «сезоны»; weeds sown by the game in the winter are pulled before the spring's sowing); a crop that will not ripen
    # before its frost is picked before it, as a farmer does.
    import farmseason
    b0 = design["beds"][0]
    fc = farmseason.forecast(ctx.data, [(b0[0] + b0[3]) / 2.0, b0[1], (b0[2] + b0[5]) / 2.0])
    idle = farmseason.winter_idle(fc)
    for i, bed in enumerate(design["beds"]):
        state = saved["beds"].get(str(i), {})
        area = "area=%d,%d,%d,%d" % (bed[0], bed[2], bed[3], bed[5])
        picks = farmseason.frost_picks(fc, state.get("growing")) if now - state.get("frostPick", 0) > 1800 else []
        if picks:
            crop, f = picks[0]

            def picked(r, c, msg, i=i, crop=crop):
                current = ((r.flag("garden-work") or {}).get("beds") or {}).get(str(i), {})
                growing = dict(current.get("growing") or {})
                if re.search(r"picked [1-9]", msg or ""):
                    growing.pop(crop, None)
                update(r, i, frostPick=time.time(), growing=growing, empty=None)
            yield Deed("garden-frost-%d" % i, "собрать спелое (%s) с грядки %d до мороза: мороз %s" % (
                       farmseason.RU.get(crop, crop), i + 1, farmseason.hours_words(f)),
                       ["harvest", area, "what=" + crop], ok=r"picked [1-9]", done=picked, fail=picked)
            continue
        # The bed's own crop, else whatever seeds in the bag still ripen before the frost (routine.crop_season).
        kinds = sow_kinds(ctx, design["crops"][i])
        seeds = sum(ctx.count(r"^seeds-" + re.escape(k) + "$") for k in kinds)
        stamp = [seeds, int(state.get("harvest", 0) // 1800)]
        # A bed found full is not tried again for 2 hours (12.10: «no empty beds» ×4 an hour, each time the seeds changed);
        # "noRoom", not the older "full": that one was mostly weeds (below).
        sow_due = seeds and state.get("empty") != 0 and state.get("sown") != stamp and now - state.get("noRoom", 0) > 7200
        # Weeds are pulled every two hours whether there is anything to sow or not (13.10 e64: «много мусора на
        # грядках» — the bed with only turnip seeds left, held back for the heat, was never weeded); before a sowing, fresh.
        weed_due = state.get("empty") != 0 and now - state.get("weedScan", 0) > (600 if sow_due else 7200) and not idle
        if sow_due or weed_due or state.get("weeds"):
            if weed_due:
                # Weeds first: farmland with grass on it takes no seed (13.10 «13 empty» on the harvest's look, yet «no
                # empty beds» four times to the sowing, and the beds stood half bare). As the farmer weeds (farmweeds).
                def scanned(r, c, msg, i=i, bed=bed):
                    try:
                        weeds = farmweeds.report(msg, [bed[0], bed[2], bed[3], bed[5]])["weeds"]
                    except Exception:           # unreadable, or no farmland seen: the sowing itself will tell
                        weeds = []
                    update(r, i, weedScan=time.time(), weeds=weeds)
                yield Deed("garden-weedscan-%d" % i, "посмотреть, не заросла ли грядка %d" % (i + 1),
                           ["scan", "box=%d,%d,%d,%d,%d,%d" % (bed[0], bed[1] - 1, bed[2], bed[3], bed[1] + 1, bed[5])],
                           done=scanned, fail=lambda r, c, msg, i=i: update(r, i, weedScan=time.time(), weeds=[]), quiet=True)
            elif state.get("weeds"):
                def weeded(r, c, msg, i=i):
                    update(r, i, weeds=[], weedScan=0, sown=None)
                yield Deed("garden-weed-%d" % i, "выполоть траву с грядки %d перед севом" % (i + 1),
                           ["dig", "cells=" + json.dumps(state["weeds"][:24], separators=(",", ":")),
                            "only=" + farmweeds.WEEDS, "pickup=false"],
                           ok=r"dug \d", done=weeded, fail=weeded)
            else:
                def sown(r, c, msg, i=i, stamp=stamp):
                    if re.search(r"sown |sowed |no empty |no seeds |nothing to sow", msg or ""):
                        update(r, i, sown=stamp)
                    if "no empty" in (msg or ""):
                        update(r, i, noRoom=time.time())
                    # Every empty bed sown: full till the next harvest look counts its empties again. The stamp alone did
                    # not hold it — the sowing spends the seeds it counts, and the bed was sown again at once: «no empty
                    # beds» after each «sowed 7 of 7» (13.10 e74, 14:53–14:55, four beds).
                    full = re.search(r"sowed (\d+) of (\d+) empty", msg or "")
                    if full and full.group(1) == full.group(2):
                        update(r, i, empty=0)
                yield Deed("garden-sow-%d" % i, "посеять %s на грядке %d" % (", ".join(kinds), i + 1),
                           ["sow", area, "fetch=false", "what=" + "|".join("seeds-" + k for k in kinds)],
                           done=sown, fail=sown)
        # A bare bed in a winter's field: looked at every six hours (what frost killed, cleared), not every half hour.
        bare = idle and not state.get("growing") and (state.get("empty") or 0) >= len(design["cells"][i])
        if now - state.get("harvest", 0) > (6 * 3600 if bare else 1800):
            def harvested(r, c, msg, i=i):
                if not re.search(r"\d+ beds|harvested|nothing ripe", msg or ""):
                    return
                # How many of its beds stand empty (the look's «; 13 empty»): none — nothing to sow; after picking, unknown.
                m = re.search(r"(\d+) empty", msg or "")
                growing = farmseason.growing_report(msg)
                more = {} if growing is None else {"growing": growing}
                update(r, i, harvest=time.time(),
                       empty=int(m.group(1)) if m else (None if re.search(r"picked [1-9]|harvested [1-9]", msg or "") else 0),
                       **more)
                if re.search(r"(harvested|picked|got) [1-9]", msg or "") and not r.flag("garden-harvested"):
                    r.set_flag("garden-harvested", time.time())
                    village.diary_add(c.data, c.id, "первый урожай с отдельных грядок: " + (msg or "")[:180])
            yield Deed("garden-harvest-%d" % i, "собрать спелое с грядки %d" % (i + 1),
                       ["harvest", area], ok=r".", done=harvested, fail=harvested, quiet=True, fine=r"^nothing ripe")
