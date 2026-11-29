"""Одно место обжига на деревню (13.11, «Проба» валундрагм: «ямы для обжига в самых неожиданных местах, например
в двери погреба»). Улики: Лука зажёг печь на 48753 110 60717 — в двух шагах от выхода из погреба (outside 48753 112 60716);
другие ямы — у пруда (48656), у дома, у площади. Причина: агентский `kiln` шёл в мод без `at=`, мод (Clay.cs FindPit) берёт
ближайшую подходящую яму от ног бота, а КilnInTheWay смотрит двери и склады только в 3 клетках; распорядок крутил кольца
вокруг центра (routine.KILN_SPOTS), не зная ни дверей, ни дорожек, ни чужих участков.

Теперь: у деревни ОДНО место для печей, и ямы копаются и переиспользуются только там.
  1. под навесом над обжигом (kilnshed: построенный, или заказ с известным местом, когда он не тесен — ≥9×9);
  2. иначе — площадка обжига: ЗОНА типа «Обжиг» (zones.py `firing`, с 15.11; до того — запись доски done «kilnyard»,
     она переносится в зону один раз, _migrate). Зону заводит: код — когда площадки нет или все ямы заняты (приказ `site`,
     remember → register_zone); староста — словами «здесь печная» (gather.kiln_zone → elder_word → designate); житель —
     командой `печи здесь` (handles_kiln.py); админ — рисует в «Мир → Зоны». Запись площадки — {"at": [x, y, z] —
     северо-западный угол на уровне пола, "w", "d", "zone", "name"}.
Ямы — сеткой через 4 клетки (рядом друг с другом: «от печи до того, что горит, — три клетки», яма тоже горит) — слоты.

Яма никогда не встаёт: у двери здания и у выхода из погреба (дверь из чертежа и из записи погреба: outside/seal/путь вниз),
на дорожке или дороге, на участке заказа или в контуре здания, на огороде и на площади (костёр), у склада, поленницы,
штабеля, компоста — всё это «закрытая зона» (forbidden). Остальное — прежнее: рядом нет горючего в 3 клетках (мод,
FireRisk), крыша в дождь (мод, RoofPit).

    place(ctx)                  → {"kind": "shed"|"yard", "slots": [[x,y,z]…], "area": [x1,z1,x2,z2]} | None
    free_slots(ctx, rt=None)    → слоты, где ямы ещё нет и не было неудачи
    blocked(ctx, x, z)          → почему здесь печь нельзя (words) | None
    assign(ctx, order)          → приказ `kiln` (или seq из `kiln`) с at= у каждой печи; Refused — места нет
    site_now(ctx)               → площадка, найденная сразу (приказом `site`, ждём ответа) — для приказа агента
    fact_line(ctx)              → строка для хода агента: где печи деревни (факт, не приказ)
    routine_deeds(...)          → дела распорядка: найти площадку, дойти, обжечь в слоте
"""
import json
import jsonio
import math
import os
import re
import threading
import time

KEY = "kilnyard"
SIZES = (11, 9, 7)          # площадка W×D: 11 → 3×3 ямы, 9 и 7 → 2×2
STEP = 4                    # яма от ямы (и от горючего) — не ближе: три клетки свободно
DOOR_R = 4                  # от двери здания и от выхода из погреба
PATH_R = 2                  # от дорожки и дороги
SITE_AGAIN = 1800
WALK_R = 3                  # дошли до слота, если ближе


class Refused(Exception):
    """Нет места для печи (или названное место закрыто): слова — почему."""


def _read(path):
    return jsonio.read(path)


def _ints(v, n=3):
    try:
        return [int(x) for x in v[:n]] if isinstance(v, (list, tuple)) and len(v) >= n else None
    except (TypeError, ValueError):
        return None


# ---- закрытые зоны ----

def _plan(ctx, project):
    """Чертёж заказа: {"origin": [x,y,z], "size": [w, d]} или {}."""
    plan = project.get("plan")
    if not plan:
        return {}
    for b in [project.get("builder")] + [project.get("for")]:
        if b is None:
            continue
        p = _read(os.path.join(ctx.data, "claudebots", str(b), "plans", str(plan) + ".json"))
        if isinstance(p, dict) and _ints(p.get("origin")) and isinstance(p.get("size"), list) and len(p["size"]) >= 2:
            return {"origin": _ints(p["origin"]), "size": [int(p["size"][0]), int(p["size"][1])], "door": p.get("door")}
    return {}


def project_box(ctx, p):
    """[x1, z1, x2, z2] участка заказа (чертёж, иначе at/near + size), None — места не знаем."""
    pl = _plan(ctx, p)
    if pl:
        o, s = pl["origin"], pl["size"]
        return [o[0], o[2], o[0] + s[0] - 1, o[2] + s[1] - 1]
    size = p.get("size")
    if isinstance(size, list) and len(size) >= 2:
        w, d = int(size[0]), int(size[1])
        at = _ints(p.get("at"))
        if at:
            return [at[0], at[2], at[0] + w - 1, at[2] + d - 1]
        near = p.get("near")
        if isinstance(near, list) and len(near) >= 2:
            cx, cz = int(near[0]), int(near[-1])
            return [cx - w // 2, cz - d // 2, cx - w // 2 + w - 1, cz - d // 2 + d - 1]
    at = _ints(p.get("at"))
    if at and p.get("state") in ("build", "done"):
        return [at[0], at[2], at[0] + 4, at[2] + 4]
    return None


def shed_project(ctx):
    """Заказ навеса над обжигом, который не брошен: (проект, [x1, z1, x2, z2] его участка | None) или None."""
    for p in (getattr(ctx, "view", None) or {}).get("projects") or []:
        if p.get("kind") == "kilnshed" and p.get("state") not in ("dropped", "failed"):
            return p, project_box(ctx, p)
    return None


def zones(ctx):
    """{"boxes": [(x1, z1, x2, z2, why)], "points": [(x, z, r, why)]} — где яма не встаёт."""
    view = getattr(ctx, "view", None) or {}
    data = ctx.data
    boxes, points = [], []

    def box(b, pad, why):
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            boxes.append((int(b[0]) - pad, int(b[1]) - pad, int(b[2]) + pad, int(b[3]) + pad, why))

    for b in (_read(os.path.join(data, "claudebots", "buildings.json")) or {}).get("boxes") or []:
        bb = b.get("box")
        if b.get("kind") == "kilnshed":
            continue                    # (the shed: its own zone below — a roomy one holds the pits)
        if isinstance(bb, list) and len(bb) >= 6:
            box([bb[0], bb[2], bb[3], bb[5]], 3, "здание «%s» (вход, стены — дерево горит)" % (b.get("name") or "?"))
    for o in (_read(os.path.join(data, "claudebots", "genplan.json")) or {}).get("objects") or []:
        layer, kind = str(o.get("layer") or ""), str(o.get("kind") or "")
        for c in o.get("cells") or []:
            if isinstance(c, list) and len(c) >= 4 and "door" in str(c[3]):
                points.append((int(c[0]), int(c[2]), DOOR_R, "дверь %s" % (o.get("title") or kind)))
        if re.search(r"road|path", layer + " " + kind):
            for c in o.get("cells") or []:
                if isinstance(c, list) and len(c) >= 3:
                    points.append((int(c[0]), int(c[2]), PATH_R, "дорожка"))
    shed = shed_project(ctx)
    for p in view.get("projects") or []:
        if p.get("state") in ("dropped", "failed") or p.get("kind") in ("takedown", "kilnshed"):
            continue
        if p.get("kind") in ("road", "path"):
            continue
        b = project_box(ctx, p)
        if b:
            box(b, 2, "участок заказа %s «%s»" % (p.get("id"), p.get("title") or p.get("kind")))
    if shed and shed[1] and min(shed[1][2] - shed[1][0], shed[1][3] - shed[1][1]) + 1 < 9:
        box(shed[1], 4, "навес над обжигом (до его опор — четыре блока)")     # (too tight for a pit under it: the yard stands off)
    for pl in view.get("plots") or []:
        if isinstance(pl.get("area"), list) and not re.search(r"обжиг|kiln|печ", str(pl.get("purpose") or "").lower()):
            box(pl["area"], 2, "участок «%s»" % (pl.get("purpose") or pl.get("name") or "?"))
    done = view.get("done") or {}
    if isinstance(done.get("garden"), list):
        box(done["garden"], 3, "огород")
    cf = done.get("campfire")
    c0 = ctx.center() if hasattr(ctx, "center") else None
    if isinstance(cf, list) and len(cf) >= 2:
        points.append((int(cf[0]), int(cf[-1]), 8, "костёр на площади"))
    elif c0:
        points.append((int(c0[0]), int(c0[-1]), 8, "площадь"))
    for st in view.get("stores") or []:
        if isinstance(st.get("pos"), list) and len(st["pos"]) >= 3:
            points.append((int(st["pos"][0]), int(st["pos"][2]), 4, "склад"))
        if isinstance(st.get("outside"), list):
            points.append((int(st["outside"][0]), int(st["outside"][-1]), DOOR_R + 1, "выход из погреба"))
    for c in [x for x in (done.get("cellar"),) if isinstance(x, dict)] + [s for s in view.get("stores") or [] if s.get("seal")]:
        try:
            import cellartree
            for x, z in cellartree.approach_of(c):
                points.append((x, z, DOOR_R, "путь к погребу"))
        except Exception:      # noqa: BLE001
            pass
        if isinstance(c.get("outside"), list):
            points.append((int(c["outside"][0]), int(c["outside"][-1]), DOOR_R + 1, "выход из погреба"))
        for s in c.get("seal") or []:
            if isinstance(s, list) and len(s) >= 3:
                points.append((int(s[0]), int(s[2]), DOOR_R, "дверь погреба"))
        if isinstance(c.get("at"), list):
            points.append((int(c["at"][0]), int(c["at"][2]), DOOR_R, "погреб"))
        ins = [i for i in c.get("inside") or [] if isinstance(i, list) and len(i) >= 3]
        if ins:
            box([min(i[0] for i in ins), min(i[2] for i in ins), max(i[0] for i in ins), max(i[2] for i in ins)], 3, "погреб")
    for m in (view.get("members") or {}).values():
        h = _ints((m or {}).get("home"))
        if h:
            points.append((h[0], h[2], 5, "дом жителя"))
    try:
        import woodpile
        for _k, rec in woodpile.records(ctx):
            box(woodpile.box(rec), 3, "поленница")
    except Exception:      # noqa: BLE001
        pass
    try:
        import woodstack
        for b in woodstack.boxes(ctx):
            box(b, 3, "штабель брёвен")
    except Exception:      # noqa: BLE001
        pass
    try:
        import compost
        for b in compost.heap_boxes(ctx):           # (every heap: the ones laid beside a full one too)
            box(b, 3, "компост")
    except Exception:      # noqa: BLE001
        pass
    try:
        import yard as yd
        for _k, rec in yd.records(ctx):
            box(yd.box(rec), 2, "складская площадка")
    except Exception:      # noqa: BLE001
        pass
    return {"boxes": boxes, "points": points}


def blocked(ctx, x, z, z_=None, margin=0):
    """Почему яма в (x, z) нельзя (слова), None — можно. margin — клеток вокруг, тоже свободных."""
    zs = z_ if z_ is not None else zones(ctx)
    for x1, z1, x2, z2, why in zs["boxes"]:
        if x1 - margin <= x <= x2 + margin and z1 - margin <= z <= z2 + margin:
            return why
    for px, pz, r, why in zs["points"]:
        if max(abs(px - x), abs(pz - z)) <= r + margin:
            return why
    return None


def box_blocked(ctx, b, z_=None):
    """Слова, если участок b = [x1, z1, x2, z2] задевает закрытую зону."""
    zs = z_ if z_ is not None else zones(ctx)
    for x1, z1, x2, z2, why in zs["boxes"]:
        if not (b[2] < x1 or x2 < b[0] or b[3] < z1 or z2 < b[1]):
            return why
    for px, pz, r, why in zs["points"]:
        dx = max(b[0] - px, 0, px - b[2])
        dz = max(b[1] - pz, 0, pz - b[3])
        if max(dx, dz) <= r:
            return why
    return None


# ---- место ----

MAX_YARDS = 3               # площадок на деревню: первая, потом ещё две, когда все ямы заняты (13.11: девять ям — и «жди»)


def _yard_key(i):
    return KEY if i == 1 else "%s-%d" % (KEY, i)


# ---- места обжига — ЗОНЫ (15.11: тип «Обжиг», как раскопка, склад, постройка) ----
# До 15.11 площадка жила только записью доски (done «kilnyard»). Теперь это зона реестра зон деревни (zones.py, тип
# `firing`): видна на карте и в «Мир → Зоны» своим цветом, рисуется и правится админом, называется старостой словами
# («здесь печная») и жителем (`печи здесь`). Старые записи kilnyard переносятся в зоны один раз (_migrate).

ZONE_KIND = "firing"
_ZLOCK = threading.RLock()
_REG = {}               # путь реестра -> ((mtime, size), {id: зона})
_MIGRATE_FAIL = {}      # (data, vid, ключ) -> когда не вышло перенести (пробуем не чаще раза в 5 минут)


def _zone_registry(data):
    """Зоны деревень из claudebots/zones/registry.json (читается заново, когда файл изменился) — {id: зона}."""
    path = os.path.join(str(data), "claudebots", "zones", "registry.json")
    try:
        st = os.stat(path)
    except OSError:
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    hit = _REG.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    reg = _read(path)
    zs = reg.get("zones") if isinstance(reg, dict) else None
    if not isinstance(zs, dict):
        return hit[1] if hit else {}
    if len(_REG) > 20:
        _REG.clear()
    _REG[path] = (sig, zs)
    return zs


def firing_zones(ctx, active=True):
    """Зоны обжига деревни ctx (по времени создания); active=False — и снятые тоже."""
    vid = getattr(ctx, "vid", None)
    if vid is None:
        return []
    out = [z for z in _zone_registry(ctx.data).values()
           if isinstance(z, dict) and z.get("kind") == ZONE_KIND and z.get("place") == vid and z.get("boxes")
           and (not active or z.get("status", "active") == "active")]
    out.sort(key=lambda z: (z.get("created") or 0, str(z.get("id"))))
    return out


def _floor_y(data, z, b):
    """Уровень пола северо-западного угла площадки-зоны: записанный при создании (если зону не сдвигали), иначе по снимку мира
    (земля под ямами + 1), иначе низ объёма + 2."""
    k = z.get("kiln")
    at = _ints(k.get("at")) if isinstance(k, dict) else None
    if at and at[0] == b[0] and at[2] == b[2]:
        return at[1]
    try:
        import terrain
        world = terrain.World(str(data))
        ys = []
        for x in list(range(b[0] + 1, b[3], STEP)) or [(b[0] + b[3]) // 2]:
            for zz in list(range(b[2] + 1, b[5], STEP)) or [(b[2] + b[5]) // 2]:
                g = world.ground(x, zz)
                if g and g[1] not in ("~", "L"):
                    ys.append(int(g[0]))
        if ys:
            return max(set(ys), key=ys.count) + 1
    except Exception:      # noqa: BLE001
        pass
    return b[1] + 2


def zone_yards(ctx):
    """[(ключ, запись)] площадок по зонам обжига деревни: запись как у прежней kilnyard — at (северо-западный угол на уровне пола),
    w, d, плюс zone (id) и name. Объёмов в зоне несколько — каждый своя площадка."""
    out = []
    for z in firing_zones(ctx):
        src = z.get("source") if isinstance(z.get("source"), dict) else {}
        for i, b in enumerate(z["boxes"]):
            if not (isinstance(b, list) and len(b) == 6):
                continue
            w, d = b[3] - b[0] + 1, b[5] - b[2] + 1
            if w < 3 or d < 3:
                continue
            rec = {"at": [b[0], _floor_y(ctx.data, z, b), b[2]], "w": w, "d": d, "by": src.get("by"),
                   "t": src.get("t") or z.get("created"), "zone": z["id"], "name": z.get("name")}
            if (src.get("how") == "auto" or src.get("kilnyard")) and _far(ctx, rec):
                continue                # (the place the code found, left by a centre of before)
            out.append((z["id"] if i == 0 else "%s#%d" % (z["id"], i + 1), rec))
    return out


def _far(ctx, rec):
    try:
        import woodstack
        return bool(woodstack.far(ctx, rec))
    except Exception:      # noqa: BLE001
        return False


def _migrate(ctx):
    """Один раз: запись доски done «kilnyard*» → зона обжига (запись с доски снимается). Не вышло (нет такого селения на доске и т. п.) —
    запись остаётся рабочей, как была, и повторяем не чаще раза в 5 минут."""
    if getattr(ctx, "vid", None) is None or not hasattr(ctx, "done") or getattr(ctx, "view", None) is None:
        return
    for i in range(1, MAX_YARDS + 1):
        key = _yard_key(i)
        rec = ctx.done(key)
        if not (isinstance(rec, dict) and _ints(rec.get("at"))) or _migrated_keys(ctx, key):
            continue
        tk = (str(ctx.data), ctx.vid, key)
        if time.time() - _MIGRATE_FAIL.get(tk, 0) < 300:
            continue
        try:
            register_zone(ctx, rec["at"], int(rec.get("w") or SIZES[0]), int(rec.get("d") or SIZES[0]), by=rec.get("by"),
                          how="auto", source_key=key, t=rec.get("t"), log=False)
        except Exception:      # noqa: BLE001
            _MIGRATE_FAIL[tk] = time.time()
            continue
        try:
            import village
            village.set_done(ctx.data, ctx.vid, key, None)
        except Exception:      # noqa: BLE001 — the zone stands; a record left on the board is skipped as migrated
            pass


def _migrated_keys(ctx, key):
    """Зона деревни (любого статуса) уже родилась из записи доски `key`."""
    return any(isinstance(z, dict) and z.get("kind") == ZONE_KIND and z.get("place") == ctx.vid
               and (z.get("source") or {}).get("kilnyard") == key for z in _zone_registry(ctx.data).values())


def register_zone(ctx, at, w, d, by=None, how="auto", source_key=None, t=None, log=True, name=None):
    """Занести площадку обжига зоной: at — северо-западный угол на уровне пола [x, y, z], w×d. Объём: от двух блоков под ямами до трёх над.
    how: «auto» (нашёл код — `site`), «elder» (староста назвал словами), «agent» (житель командой `печи`). Возвращает зону; ValueError — нельзя."""
    import zones
    at = _ints(at)
    if not at or getattr(ctx, "vid", None) is None:
        raise ValueError("нужна деревня и место x,y,z")
    w, d = int(w), int(d)
    with _ZLOCK:
        reg = zones.registry(ctx.data).get("zones") or {}
        n = 1
        while "obzhig-%s-%d" % (ctx.vid, n) in reg:
            n += 1
        zid = "obzhig-%s-%d" % (ctx.vid, n)
        box = [at[0], max(1, at[1] - 2), at[2], at[0] + w - 1, at[1] + 3, at[2] + d - 1]
        src = {"kiln": True, "how": how}
        if by:
            src["by"] = str(by)
        if t:
            src["t"] = t
        if source_key:
            src["kilnyard"] = source_key
        title = name or "Обжиг: площадка %d×%d у %d %d" % (w, d, at[0], at[2])
        z = zones.define(ctx.data, zid, title, ZONE_KIND, [box], place=ctx.vid, source=src,
                         extra={"kiln": {"at": at, "w": w, "d": d}})
    if log:
        try:
            import village
            who = by or (ctx.name(ctx.id) if hasattr(ctx, "name") else "?")
            village.log_line(ctx.data, ctx.id, who, "зона обжига «%s» (%s): %dx%d, северо-западный угол %d %d %d — ямные печи "
                             "копаются и греются только в зонах обжига" % (title, zid, w, d, at[0], at[1], at[2]))
        except Exception:      # noqa: BLE001
            pass
    return z


def yards(ctx):
    """[(ключ, запись)] площадок обжига деревни: зоны обжига, потом (пока не перенесены) записи доски kilnyard, kilnyard-2, …,
    не оставленные прежним центром."""
    try:
        with _ZLOCK:
            _migrate(ctx)
    except Exception:      # noqa: BLE001 — a board that does not move over: the old records work as they were
        pass
    out = list(zone_yards(ctx))
    for i in range(1, MAX_YARDS + 1):
        rec = ctx.done(_yard_key(i)) if hasattr(ctx, "done") and getattr(ctx, "view", None) is not None else None
        if not (isinstance(rec, dict) and _ints(rec.get("at"))) or _migrated_keys(ctx, _yard_key(i)):
            continue
        if _far(ctx, rec):
            continue
        out.append((_yard_key(i), rec))
    return out


def yard(ctx):
    """Запись первой площадки обжига на доске деревни, None — нет."""
    ys = yards(ctx)
    return ys[0][1] if ys else None


def yard_box(rec):
    at = _ints(rec["at"])
    return [at[0], at[2], at[0] + int(rec.get("w") or SIZES[0]) - 1, at[2] + int(rec.get("d") or SIZES[0]) - 1]


def _grid(x0, z0, w, d, y):
    """Ямы сеткой через STEP: [[x, y, z]] по рядам с севера (рядом друг с другом)."""
    return [[x, y, z] for z in range(z0 + 1, z0 + d - 1, STEP) for x in range(x0 + 1, x0 + w - 1, STEP)]


def shed_slots(ctx):
    """Ямы под навесом: построенным (villageplaces.kiln_pos), иначе заказанным не теснее 9×9 — [[x,y,z]], area."""
    out, area = [], None
    try:
        import villageplaces
        a = villageplaces.kiln_area(ctx)
        if a:
            out = [p for p in (villageplaces.kiln_pos(ctx, x, z) for x in range(a[0] + 1, a[2], STEP)
                               for z in range(a[1] + 1, a[3], STEP)) if p]
            if out:
                return out, a
    except Exception:      # noqa: BLE001
        pass
    sp = shed_project(ctx)
    if sp and sp[1]:
        b = sp[1]
        w, d = b[2] - b[0] + 1, b[3] - b[1] + 1
        at = _ints(sp[0].get("at"))
        pl = _plan(ctx, sp[0])
        y = (pl["origin"][1] if pl else (at[1] if at else None))
        if min(w, d) >= 9 and y is not None:
            a = [b[0] + 3, b[1] + 3, b[2] - 3, b[3] - 3]
            return [[x, y - 1, z] for x in range(a[0] + 1, a[2], STEP) for z in range(a[1] + 1, a[3], STEP)], a
    return [], None


def place(ctx):
    """Место обжига деревни: навес (его ямы), потом площадка (её ямы); None — нет ни того ни другого."""
    if getattr(ctx, "vid", None) is None:
        return None
    zs = zones(ctx)
    slots, area, kind = [], None, None
    sh, sarea = shed_slots(ctx)
    if sh:
        slots, area, kind = list(sh), sarea, "shed"
    ys = yards(ctx)
    areas = []
    for _k, y in ys:
        at = _ints(y["at"])
        w, d = int(y.get("w") or SIZES[0]), int(y.get("d") or SIZES[0])
        more = _grid(at[0], at[2], w, d, at[1] - 1)
        slots += [s for s in more if s not in slots]
        areas.append(yard_box(y))
        if area is None:
            area, kind = areas[-1], "yard"
    if not slots:
        return None
    return {"kind": kind, "slots": slots, "area": area, "areas": areas, "yard": ys[0][1] if ys else None, "zones": zs}


def _flags(ctx):
    """Флаги распорядка жителя из файла (когда самого распорядка рядом нет — в приказе агента): kilns, kiln-pits, kiln-yard."""
    rt = _read(os.path.join(ctx.data, "claudebots", str(ctx.id), "brain", "routine.json")) or {}
    return rt.get("flags") or {}


def _occupied(ctx, rt=None, census=True):
    """{(x, z)} где яма уже есть, горит или ждёт: записи works.json деревни, флаги распорядка, груды переписи."""
    cells = set()
    try:
        import works
        for r in works.of_village(ctx.data, ctx.id):
            cells.add((int(r["pos"][0]), int(r["pos"][2])))
    except Exception:      # noqa: BLE001
        pass
    try:
        import stocks
        c = stocks.census(ctx.data) if census else None
        for a in (c or {}).get("areas") or []:
            if a.get("key") not in ("village-%s" % ctx.vid, "base"):
                continue
            for s in a.get("stores") or []:
                if s.get("kind") in ("pile", "pitkiln") and isinstance(s.get("pos"), list) and len(s["pos"]) >= 3:
                    cells.add((int(s["pos"][0]), int(s["pos"][2])))
            for o in a.get("objects") or []:          # (13.11 e67: a dozen pits lay 1–2 cells apart, the census saw them as objects)
                if str(o.get("block") or "").startswith("pitkiln") and _ints(o.get("pos")):
                    cells.add((int(o["pos"][0]), int(o["pos"][2])))
    except Exception:      # noqa: BLE001
        pass
    flags = {k: (rt.flag(k) if rt is not None else _flags(ctx).get(k)) for k in ("kilns", "kiln-pits", "kiln-yard")}
    for k in flags["kilns"] or []:
        if isinstance(k, dict) and _ints(k.get("pit")):
            cells.add((k["pit"][0], k["pit"][2]))
    for key in ("kiln-pits", "kiln-yard"):
        for p in flags[key] or []:
            if _ints(p):
                cells.add((p[0], p[2]))
    return cells


TOO_CLOSE = re.compile(r"([a-z][\w:\-]*) at (-?\d+) (-?\d+) (-?\d+) is too close: the fire would spread")
HAZARD_TTL = 3 * 3600
# «no pit kiln at X Y Z: its north side would burn (peat-verysparse)» (17.11 e188 «Проба», Медная Гавань: Богумила, Лютобор,
# Путята, ещё трое — три ямы одной площадки подряд, все на торфе; мод в ту же яму не ставит и с risk=true): сама яма негодна,
# и её земля не меняется — яма не берётся ни у кого, пока события об этом ещё помнятся
SIDE_BURNS = re.compile(r"no pit kiln at (-?\d+) (-?\d+) (-?\d+): its \w+ side would burn \(([a-z][\w:\-]*)\)")
SIDE_TTL = 12 * 3600


def hazards(ctx):
    """[(x, z, code)] — what the mod named «too close: the fire would spread» for a pit lately (13.11 e67 «Проба»: «pitkiln at
    48771 112 60683 is too close», Василиса ×5, Лука, Ярополк ×2 — the same pit again and again): a pit within three cells of it
    is not laid. Read from the residents' own events (no polling of the world); a pit kiln no longer standing (the census) is
    not a hazard any more."""
    now = time.time()
    seen = set()
    paths = []
    for bid, e in (getattr(ctx, "entries", None) or {}).items():
        if isinstance(e, dict) and e.get("events"):
            paths.append(os.path.join(ctx.data, *str(e["events"]).split("/")))
    paths.append(os.path.join(ctx.data, "claudebots", str(ctx.id), "events.jsonl"))
    for path in dict.fromkeys(paths):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200000))
                tail = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        for line in tail.splitlines():
            if "too close" not in line and "side would burn" not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            age = now - float(ev.get("t") or 0)
            if age > SIDE_TTL:
                continue
            msg = str(ev.get("msg") or "")
            sb = SIDE_BURNS.search(msg)
            if sb:
                seen.add((int(sb.group(1)), int(sb.group(3)), sb.group(4)))
                continue
            m = TOO_CLOSE.search(msg)
            if m and age <= HAZARD_TTL:
                seen.add((int(m.group(2)), int(m.group(4)), m.group(1)))
    standing = None
    try:
        import stocks
        for a in (stocks.census(ctx.data) or {}).get("areas") or []:
            if a.get("key") in ("village-%s" % ctx.vid, "base") and a.get("objects") is not None:
                standing = (standing or set()) | {(int(o["pos"][0]), int(o["pos"][2])) for o in a.get("objects") or []
                                                  if str(o.get("block") or "").startswith("pitkiln") and _ints(o.get("pos"))}
    except Exception:      # noqa: BLE001
        pass
    return [h for h in seen if not (h[2].startswith("pitkiln") and standing is not None and (h[0], h[1]) not in standing)]


def near_hazard(ctx, x, z, hz=None):
    """The hazard within three cells of a pit at (x, z), or None."""
    for h in (hz if hz is not None else hazards(ctx)):
        if max(abs(h[0] - x), abs(h[1] - z)) <= 3:
            return h
    return None


def free_slots(ctx, rt=None):
    """Слоты места, где печи ещё нет, не закрытые зоной и не выбитые неудачей (kilnretry)."""
    pl = place(ctx)
    if not pl:
        return []
    busy = _occupied(ctx, rt)
    hz = hazards(ctx)
    out = []
    for s in pl["slots"]:
        if (s[0], s[2]) in busy or blocked(ctx, s[0], s[2], pl["zones"]) or near_hazard(ctx, s[0], s[2], hz):
            continue
        if slot_burns(ctx, s):
            continue            # торф рядом: мод такую яму не примет, другая яма площадки — следующая (e188)
        if any(abs(s[0] - b[0]) < STEP and abs(s[2] - b[1]) < STEP and (s[0], s[2]) != b for b in busy):
            continue            # соседняя яма ближе, чем три клетки: огонь не должен стоять у огня
        if rt is not None:
            try:
                import kilnretry
                if kilnretry.blocked(rt, s):
                    continue
            except Exception:      # noqa: BLE001
                pass
        out.append(s)
    return out


def is_ours(ctx, at, rt=None):
    """Яма at — на месте обжига деревни или уже есть (начатая, горящая: её доделывают, а не роют новую)."""
    p = _ints(at)
    if not p:
        return False
    if (p[0], p[2]) in _occupied(ctx, rt):
        return True
    pl = place(ctx)
    return bool(pl) and any((s[0], s[2]) == (p[0], p[2]) for s in pl["slots"])


def in_place(ctx, p):
    """Клетка p ([x, y, z] или [x, z]) — слот места обжига деревни."""
    pl = place(ctx)
    if not pl or not isinstance(p, (list, tuple)) or len(p) < 2:
        return False
    x, z = int(p[0]), int(p[-1])
    return any((s[0], s[2]) == (x, z) for s in pl["slots"]) or any(a[0] <= x <= a[2] and a[1] <= z <= a[3] for a in pl.get("areas") or [])


# ---- площадка: поиск приказом `site` ----

def near_of(ctx):
    """Где искать площадку: у заказа навеса над обжигом, иначе у склада (как поленница), иначе у центра."""
    sp = shed_project(ctx)
    if sp and sp[1]:
        b = sp[1]
        return [(b[0] + b[2]) // 2, None, (b[1] + b[3]) // 2]
    ys = yards(ctx)
    if ys:                                          # (another yard: beside the first)
        b = yard_box(ys[0][1])
        return [(b[0] + b[2]) // 2, None, (b[1] + b[3]) // 2]
    try:
        import woodpile
        return woodpile.near_of(ctx)
    except Exception:      # noqa: BLE001
        c = ctx.center()
        return [c[0], None, c[-1]] if c else None


def _site_order(near, size):
    return ["site", "w=%d" % size, "d=%d" % size, "h=3", "x=%d" % near[0], "z=%d" % near[-1], "r=24", "n=8"]


def pick_site(ctx, msg, size):
    """Из мест, что назвал `site`: первое, что по уровню лучше и не задевает закрытую зону, не на гребне; (x, y, z) | None."""
    zs = zones(ctx)
    found = []
    for part in str(msg or "").split(";"):
        m = re.search(r"at (-?\d+),(-?\d+),(-?\d+)", part)
        if not m:
            continue
        found.append(([int(v) for v in m.groups()], bool(re.search(r"\blevel\b", part))))
    found.sort(key=lambda f: 0 if f[1] else 1)             # ровные первыми, дальше — как `site` расставил
    try:
        import ridge
        near = near_of(ctx)
        ref = near[1] if near and near[1] is not None else ridge.ref_of(ctx.data, ctx.center(), None)
    except Exception:      # noqa: BLE001
        ridge, ref = None, None
    others = [yard_box(rec) for _k, rec in yards(ctx)]
    for at, _lvl in found:
        b = [at[0], at[2], at[0] + size - 1, at[2] + size - 1]
        if box_blocked(ctx, b, zs):
            continue
        # peat under the pits (17.11 e188): `site` does not know that the ground burns — a yard on a bog is no yard
        if any(slot_burns(ctx, sl) for sl in _grid(at[0], at[2], size, size, at[1] - 1)):
            continue
        # a second yard stands two blocks off the first: the pits of both are four apart at the nearest
        if any(not (b[2] < o[0] - 2 or o[2] + 2 < b[0] or b[3] < o[1] - 2 or o[3] + 2 < b[1]) for o in others):
            continue
        if ridge is not None and ref is not None:
            try:
                if ridge.high(ctx.data, at[0], at[2], ref, y=at[1]):
                    continue
            except Exception:      # noqa: BLE001
                pass
        return at
    return None


def next_key(ctx):
    """Можно ли ещё одну площадку обжига сама (не больше MAX_YARDS на деревню): ключ записи доски (на случай, если зону занести не
    выйдет), None — все три есть."""
    have = yards(ctx)
    if len(have) >= MAX_YARDS:
        return None
    keys = {k for k, _ in have}
    return next((_yard_key(i) for i in range(1, MAX_YARDS + 1) if _yard_key(i) not in keys), KEY)


def remember(ctx, spot, size, key=None):
    """Площадка, найденная кодом (`site`): заносится зоной обжига деревни — на карте, в «Мир → Зоны», в журнале деревни. Зону занести
    не вышло (селения нет на доске) — запись доски kilnyard, как раньше."""
    name = ctx.name(ctx.id) if hasattr(ctx, "name") else "?"
    try:
        return register_zone(ctx, spot, size, size, by=name, how="auto")
    except Exception:      # noqa: BLE001
        pass
    import village
    key = key or next_key(ctx) or KEY
    village.set_done(ctx.data, ctx.vid, key, {"at": spot, "w": size, "d": size, "by": name, "t": round(time.time())}, name,
                     "место обжига: %s площадка %dx%d, северо-западный угол %d %d %d — ямные печи копаются и греются только на местах обжига"
                     % (("первая" if key == KEY else "ещё одна", size, size) + tuple(spot)))


def site_now(ctx, more=False):
    """Площадка обжига, найденная сразу (приказом `site`, ответ ждём): запись или None. Уже есть — она; more=True — ещё одна
    (все ямы заняты: 13.11 девять ям, все заняты, «подожди» — а сырых мисок четыре), не больше MAX_YARDS."""
    if yard(ctx) and not (more and next_key(ctx)):
        return yard(ctx)
    near = near_of(ctx)
    if not near:
        return None
    import macros
    for size in SIZES:
        order = {"do": "site"}
        for a in _site_order(near, size)[1:]:
            k, v = a.split("=", 1)
            order[k] = int(v)
        state, msg = macros.ask(order, 40)
        if state not in ("ok", "done"):
            continue
        spot = pick_site(ctx, msg, size)
        if spot is not None:
            remember(ctx, spot, size)
            return {"at": spot, "w": size, "d": size}
    return None


# ---- зона обжига по слову: староста («здесь печная») и житель (`печи здесь`) ----

FLAME = ("log-", "logsection-", "planks-", "plank-", "thatch", "straw", "crop-", "sapling-", "fruittree-", "berrybush",
         "smallberrybush", "bigberrybush", "firewood", "groundstorage", "door-", "trapdoor-", "bed-", "chest", "storagevessel",
         "crate", "barrel", "trunk", "firepit", "stationarybasket",
         "peat-")       # (мод, FireRisk/KilnInTheWay: дикая трава и листва не в счёт; торф горит — и стенкой ямы не берётся, e188)
GROUND_BURNS = ("peat-",)    # земля, что горит: яма на ней мод не принимает («its north side would burn»)


def fire_near(world, s, prefixes=FLAME):
    """Первое горючее (код начинается с prefixes) в трёх клетках от ямы s и до трёх вверх — как ClearAroundKiln мода:
    (код, x, y, z) | None. Снимок мира не знает клетки — их нет."""
    for dz in range(-3, 4):
        for dx in range(-3, 4):
            for dy in range(0, 4):
                if dx == dz == dy == 0:
                    continue
                try:
                    c = world.code(s[0] + dx, s[1] + dy, s[2] + dz)
                except Exception:      # noqa: BLE001
                    c = None
                if c and c.startswith(prefixes):
                    return c, s[0] + dx, s[1] + dy, s[2] + dz
    return None


_FIRE_MEMO = {}
FIRE_MEMO_TTL = 300


def slot_burns(ctx, s):
    """Горит ли земля у ямы s (торф в трёх клетках, по снимкам мира): (код, x, y, z) | None. Снимков нет — None (проверит мод)."""
    key = (str(ctx.data), int(s[0]), int(s[1]), int(s[2]))
    hit = _FIRE_MEMO.get(key)
    now = time.time()
    if hit and now - hit[0] < FIRE_MEMO_TTL:
        return hit[1]
    try:
        import terrain
        got = fire_near(terrain.World(str(ctx.data)), s, GROUND_BURNS)
    except Exception:      # noqa: BLE001
        got = None
    if len(_FIRE_MEMO) > 2000:
        _FIRE_MEMO.clear()
    _FIRE_MEMO[key] = (now, got)
    return got
SEARCH_R = 24                # м: ближайшее подходящее место ищем не дальше
ELDER_SIZES = ((11, 11), (9, 9), (7, 7))
MAX_ZONES = 6                # зон обжига на деревню всего (своих + нарисованных)


def inspect_spot(ctx, x1, z1, w, d, y_hint=None, cache=None):
    """Осмотр места под площадку обжига w×d с северо-западным углом (x1, z1): правила `site` — не на закрытой зоне (двери, дорожки,
    склады, площадь…), ровно, не в воде, в трёх клетках от ям ничего горючего. По снимкам мира, что есть: места, где их нет, не
    выдумываются (unverified — земли не видел, ровность и горючее проверит мод при `kiln`).
    → {"ok": bool, "why": слова, "y": уровень пола | None, "unverified": bool, "level": bool, "hint": слова}"""
    why = box_blocked(ctx, [x1, z1, x1 + w - 1, z1 + d - 1])
    if why:
        return {"ok": False, "why": "здесь закрытое место: %s" % why, "closed": True}
    try:
        import terrain
        world = terrain.World(str(ctx.data))
    except Exception:      # noqa: BLE001
        return {"ok": True, "y": y_hint, "unverified": True}
    cache = cache if cache is not None else {}

    def ground(x, z):
        k = (x, z)
        if k not in cache:
            try:
                cache[k] = world.ground(x, z)
            except Exception:      # noqa: BLE001
                cache[k] = None
        return cache[k]

    hs, unknown, fluid = [], 0, None
    for z in range(z1, z1 + d):
        for x in range(x1, x1 + w):
            g = ground(x, z)
            if not g:
                unknown += 1
            elif g[1] in ("~", "L"):
                fluid = fluid or (x, z, "лава" if g[1] == "L" else "вода")
            else:
                hs.append(int(g[0]))
    if fluid:
        return {"ok": False, "why": "здесь %s (%d %d)" % (fluid[2], fluid[0], fluid[1])}
    if not hs or unknown > (w * d) // 2:
        return {"ok": True, "y": y_hint, "unverified": True}
    lo, hi = min(hs), max(hs)
    if hi - lo > 1:
        mode = max(set(hs), key=hs.count)
        return {"ok": False, "why": "неровно: земля от %d до %d (перепад %d)" % (lo, hi, hi - lo),
                "hint": "выровнять %d,%d,%d,%d до=%d" % (x1, z1, x1 + w - 1, z1 + d - 1, mode)}
    y = max(set(hs), key=hs.count) + 1
    for s in _grid(x1, z1, w, d, y - 1):
        f = fire_near(world, s)
        if f:
            return {"ok": False, "why": "рядом с ямой горючее: %s на %d %d %d (до него меньше трёх клеток)" % f}
    return {"ok": True, "y": y, "unverified": False, "level": hi == lo}


def _overlaps_yard(ctx, x1, z1, w, d, gap=2):
    """Участок задевает площадку обжига деревни (или стоит к ней ближе gap клеток): название зоны или None."""
    for _k, rec in yards(ctx):
        o = yard_box(rec)
        if not (x1 + w - 1 < o[0] - gap or o[2] + gap < x1 or z1 + d - 1 < o[1] - gap or o[3] + gap < z1):
            return rec.get("name") or rec.get("zone") or "площадка обжига"
    return None


def nearest_good(ctx, x, z, sizes=ELDER_SIZES, y_hint=None, radius=SEARCH_R):
    """Ближайшее к (x, z) место, где площадку обжига можно: (x1, z1, w, d, y, inspect) или None. Кольцами через два блока, по
    каждому размеру из sizes; осмотр — inspect_spot."""
    cache = {}
    offs = sorted(((dx, dz) for dx in range(-radius, radius + 1, 2) for dz in range(-radius, radius + 1, 2)),
                  key=lambda o: (o[0] * o[0] + o[1] * o[1], o))
    for dx, dz in offs:
        if dx * dx + dz * dz > radius * radius:
            break
        for w, d in sizes:
            x1, z1 = x + dx - w // 2, z + dz - d // 2
            if _overlaps_yard(ctx, x1, z1, w, d):
                continue
            r = inspect_spot(ctx, x1, z1, w, d, y_hint, cache)
            if r["ok"]:
                return x1, z1, w, d, r.get("y"), r
    return None


def designate(ctx, x, z, y=None, size=None, by=None, how="elder", centred=True):
    """Назвать место (x, z) — где стоит староста или житель — зоной обжига: осмотреть (inspect_spot), занести (register_zone) или
    сказать, почему нельзя и где рядом можно. size — (w, d) названный, иначе 11, 9, 7. → (зона | None, слова)."""
    if getattr(ctx, "vid", None) is None:
        return None, "ты не в деревне: зона обжига — места деревни"
    here = [rec for _k, rec in yards(ctx) if yard_box(rec)[0] - 1 <= x <= yard_box(rec)[2] + 1 and yard_box(rec)[1] - 1 <= z <= yard_box(rec)[3] + 1]
    if here:
        return None, "здесь уже зона обжига «%s» (%s) — %s" % (here[0].get("name") or here[0].get("zone") or "?",
                                                                 here[0].get("zone") or "запись доски", where_words(ctx))
    if len(firing_zones(ctx)) >= MAX_ZONES:
        return None, "зон обжига у деревни уже %d — больше не заводим; лишнюю снимает `печи убрать <ID>` или админ" % MAX_ZONES
    sizes = (size,) if size else ELDER_SIZES
    first = None
    with _ZLOCK:
        for w, d in sizes:
            x1, z1 = (x - w // 2, z - d // 2) if centred else (x, z)
            near = _overlaps_yard(ctx, x1, z1, w, d)
            r = ({"ok": False, "why": "рядом площадка «%s»: вторая стоит от первой не ближе двух блоков" % near} if near
                 else inspect_spot(ctx, x1, z1, w, d, y))
            if r["ok"]:
                if r.get("y") is None:
                    return None, "не вижу землю здесь (снимка мира нет) — высоту пола не знаю; встань на место и повтори или назови x,z"
                try:
                    z_ = register_zone(ctx, [x1, r["y"], z1], w, d, by=by, how=how)
                except ValueError as ex:
                    return None, "зону занести не вышло: %s" % ex
                tail = "" if not r.get("unverified") else \
                    " (земли по снимку не видно: ровность и горючее рядом проверит `kiln` при закладке)"
                return z_, ("зона обжига «%s» (%s) занесена: %dx%d, углы %d %d — %d %d, пол %d; ям в ней %d (сетка через %d), "
                            "отмечена на карте и в «Мир → Зоны»%s" % (
                                z_["name"], z_["id"], w, d, x1, z1, x1 + w - 1, z1 + d - 1, r["y"],
                                len(_grid(x1, z1, w, d, r["y"] - 1)), STEP, tail))
            first = first or r
    alt = nearest_good(ctx, x, z, sizes, y)
    msg = "здесь нельзя: %s" % (first or {}).get("why", "место не годится")
    if (first or {}).get("hint"):
        msg += "; можно ровнять: `%s`" % first["hint"]
    if alt:
        ax, az = alt[0] + alt[2] // 2, alt[1] + alt[3] // 2
        msg += ("; ближайшее подходящее — около %d %d (%d м отсюда, %dx%d, пол %s): `печи %d,%d` отметит там" % (
            ax, az, round(math.dist([x, z], [ax, az])), alt[2], alt[3], alt[4] if alt[4] is not None else "?", ax, az))
    else:
        msg += "; в %d м вокруг подходящего места по снимкам мира не нашлось" % SEARCH_R
    return None, msg


def elder_word(data, bot, e, entries):
    """Слово старосты «здесь печная / зона обжига / здесь будем обжигать» (gather.kiln_zone), сказанное на месте: слова для агента
    жителя (scene.py кладёт их у строки) — зона занесена (карта, «Мир → Зоны», доска), или почему нет и где рядом можно. Заносит один
    сосед — ближайший к старосте (e["ack"]); None — слово не о зоне обжига. 15.11 «Проба» Зарево, староста: «вот здесь, осмотрись,
    это печная» — Ульяна «новых ям не вижу… где твоя печная зона?»."""
    import gather
    if not gather.kiln_zone(e.get("text")):
        return None
    if e.get("ack") is False:
        return "о зоне обжига (староста назвал место): занесёт ближайший к нему сосед — ты молчишь, не отмечай свою"
    pos = e.get("pos")
    if not (isinstance(pos, (list, tuple)) and len(pos) >= 3):
        return ("о зоне обжига, но где староста стоит — не видно: попроси его встать на место и сказать ещё раз "
                "(или `печи x,z`, где x,z — центр площадки)")
    import routine
    ctx = routine.Ctx(str(data), bot, list(entries))
    who = e.get("from") or "староста"
    zone, words = designate(ctx, int(math.floor(pos[0])), int(math.floor(pos[2])), y=int(math.floor(pos[1])), by=who, how="elder")
    if zone:
        return ("о зоне обжига — код осмотрел место и занёс: %s. Скажи старосте коротко, где она (углы) и что в ней будут ямные "
                "печи; ям на другом месте не копай" % words)
    return "о зоне обжига — код место осмотрел: %s. Скажи старосте это своими словами, коротко" % words


def describe(ctx):
    """Слова для `печи` без слов: где зоны обжига деревни, сколько ям свободно."""
    ys = yards(ctx)
    if not ys:
        return ("зон обжига у деревни нет. Отметить: встань на ровное место без горючего рядом (3 клетки), не у двери, дорожки, склада, "
                "огорода и площади — `печи здесь [11x11]`; староста может сказать «здесь печная». Если не отметить, `kiln` найдёт место сам "
                "(приказ `site`) и запишет зоной")
    free = free_slots(ctx, getattr(ctx, "rt", None))
    lines = []
    for k, rec in ys:
        b = yard_box(rec)
        lines.append("%s%s: углы %d %d — %d %d, пол %d" % ((rec.get("zone") or "запись доски %s" % k),
                                                            (" «%s»" % rec["name"]) if rec.get("name") else "",
                                                            b[0], b[1], b[2], b[3], rec["at"][1]))
    return "Зоны обжига: %s. Ям свободно: %d%s" % ("; ".join(lines), len(free),
                                                    (" (%s)" % ", ".join("%d %d %d" % tuple(s) for s in free[:3])) if free else "")


def retire(ctx, zid):
    """Снять зону обжига своей деревни (статус retired: на карте её нет, ямы там больше не копаются; админ вернёт в «Мир → Зоны»)."""
    import zones
    z = next((z for z in firing_zones(ctx, active=False) if z.get("id") == zid), None)
    if not z:
        raise ValueError("зоны обжига «%s» в этой деревне нет (`печи` — какие есть)" % zid)
    zones.status(ctx.data, zid, "retired")
    return "зона обжига «%s» (%s) снята — ям там больше не копают; вернуть может админ («Мир → Зоны»)" % (z.get("name"), zid)


# ---- сколько печи ещё гореть: что мод ответил «still burns» ----

STILL_BURNS = re.compile(r"the kiln at (-?\d+) (-?\d+) (-?\d+) still burns: [\d.]+ game hours more \(about ([\d.]+) min\)")
BURNS_FILE = "kiln-burns.json"          # claudebots/: {"x,z": конец обжига (unix)} — по ответам мода, от любого жителя
BURNS_SCAN = 4000                       # последних строк событий жителя, где ищется «still burns»


def note_burning(data, msg, now=None):
    """Мод ответил на `kiln take` «the kiln at X Y Z still burns … (about N min)» (15.11 e125 «Проба»: Марфа брала из печи
    48778 112 60688 ×5 подряд — запись «готово» шла по примерному сроку из заметки, а не по печи): конец обжига запомнен
    для печи (общий файл, ответ мода точнее любой заметки). Возвращает [x, y, z], если ответ был таким."""
    m = STILL_BURNS.search(msg or "")
    if not m:
        return None
    pos = [int(m.group(i)) for i in (1, 2, 3)]
    if not data:
        return pos
    until = (now or time.time()) + float(m.group(4)) * 60
    path = os.path.join(data, "claudebots", BURNS_FILE)
    rows = _read(path) or {}
    t = time.time()
    rows = {k: v for k, v in rows.items() if isinstance(v, (int, float)) and v > t - 600}
    rows["%d,%d" % (pos[0], pos[2])] = until
    try:
        jsonio.write(path, rows, ensure_ascii=True)
    except OSError:
        pass
    return pos


def burn_left(ctx, pos):
    """Секунд, сколько печи в клетке pos ещё гореть, или 0: по записи мода (works.json, любой житель деревни), по ответу мода
    «still burns» (kiln-burns.json) и по таким ответам в последних событиях самого жителя (приказ агента тоже ложится туда)."""
    p = _ints(pos)
    if not p:
        return 0
    now = time.time()
    left = 0.0
    try:
        import works
        for r in works.of_village(ctx.data, ctx.id):
            q = _ints(r.get("pos"))
            if q and q[0] == p[0] and q[2] == p[2] and r.get("state") == "burning":
                left = max(left, float(r.get("until") or 0) - now)
    except Exception:      # noqa: BLE001
        pass
    try:
        events = os.path.join(ctx.data, "claudebots", str(ctx.id), "events.jsonl")

        def tail():
            size = os.path.getsize(events)
            with open(events, "rb") as f:
                f.seek(max(0, size - 400_000))
                return [ln for ln in f.read().decode("utf-8", "replace").splitlines()[-BURNS_SCAN:] if "still burns" in ln]
        import stocks
        lines = stocks.pass_memo(("burns-tail", events), tail)      # once per read-only pass (the panel's tree)
        for line in lines:
            if "still burns" not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = STILL_BURNS.search(str(e.get("msg") or ""))
            t = float(e.get("t") or 0)
            if m and [int(m.group(i)) for i in (1, 3)] == [p[0], p[2]] and now - t < 3600:
                left = max(left, t + float(m.group(4)) * 60 - now)
    except (OSError, ValueError):
        pass
    rows = _read(os.path.join(ctx.data, "claudebots", BURNS_FILE)) or {}
    v = rows.get("%d,%d" % (p[0], p[2]))
    if isinstance(v, (int, float)):
        left = max(left, v - now)
    return max(0.0, left)


def burning_pits(ctx):
    """[(pos, конец обжига, чья)] — горящие ямы деревни (works.json), конец — по записи и ответам мода (burn_left), ближние первыми."""
    out = []
    try:
        import works
        rows = works.of_village(ctx.data, ctx.id)
    except Exception:      # noqa: BLE001
        rows = []
    now = time.time()
    for r in rows:
        p = _ints(r.get("pos"))
        if not p or r.get("kind") != "kiln" or r.get("state") != "burning":
            continue
        out.append((p, now + burn_left(ctx, p), r.get("name") or ""))
    me = ctx.pos() if hasattr(ctx, "pos") else None
    if me:
        out.sort(key=lambda x: math.dist([me[0], me[-1]], [x[0][0], x[0][2]]))
    return out


# ---- приказ агента ----

def burning_take(ctx, steps):
    """`kiln take=true at=` на яму, которая ещё горит (13.11 e67: Ярополк на 48752 111 60678 — «still burns» ×6 за час): отказ со
    сроком, чтобы он занялся другим, а не крутил то же."""
    try:
        import works
        rows = {(int(r["pos"][0]), int(r["pos"][2])): r for r in works.of_village(ctx.data, ctx.id)}
    except Exception:      # noqa: BLE001
        rows = {}
    kilns = [s for s in steps if isinstance(s, dict) and s.get("do") == "kiln"]
    if kilns and all(s.get("take") and s.get("at") is None for s in kilns) \
            and os.environ.get("CLAUDEBOT_ID_PREFIX") == "a" and not take_pits(ctx):     # (the agent's order)
        # `kiln take=true` with no ready pit known: the mod's look 8 m round the body would answer «no pit kiln within 8 m»
        # (17.11 e157 «Проба»: Ульяна ×2, Гостомысл ×2, the village's pits burning 30 m off) — the village's burning pits
        # named instead, with their ends by the pit itself (works.json, Ready.cs), the one source the parked goal reads too.
        burning = burning_pits(ctx)
        if burning:
            raise Refused("готовых ям в деревне нет — горят: %s. Как догорит, мод скажет «готово» (тебе и тому, кто разжёг); тогда "
                          "`kiln take=true` дойдёт до неё сам. Готовую, что видишь сам, — `kiln take=true at=x,y,z`" % "; ".join(
                              "яма %d,%d,%d %s%s" % (p[0], p[1], p[2], "до " + time.strftime("%H:%M", time.localtime(u))
                                                      if u > time.time() + 60 else "вот-вот догорит",
                                                      " (%s)" % who if who else "") for p, u, who in burning[:4]))
    for s in steps:
        if not (isinstance(s, dict) and s.get("do") == "kiln" and s.get("take") and s.get("at") is not None):
            continue
        at = s["at"]
        if isinstance(at, str):
            m = re.findall(r"-?\d+", at)
            at = [int(v) for v in m[:3]] if len(m) >= 3 else None
        p = _ints(at)
        r = rows.get((p[0], p[2])) if p else None
        until = float(r.get("until") or 0) if r and r.get("state") == "burning" else 0.0
        if p:
            # и по ответу мода «still burns» (15.11 e125: у печи 48778 112 60688 в works.json записи не было, а Марфа брала ×5)
            until = max(until, time.time() + burn_left(ctx, p))
        if until > time.time() + 60:
            raise Refused("яма %d,%d,%d ещё горит до %s (около %d мин): забирать рано, её отметит «готов» — сообщит и тебе, и старосте. "
                          "Другие ямы тем временем: `kiln take=true` без at= идёт по готовым, а сырое — в новую яму сразу" % (
                              p[0], p[1], p[2], time.strftime("%H:%M", time.localtime(until)),
                              (until - time.time()) // 60))


def assign(ctx, order, site=True):
    """Приказ `kiln` (или seq из `kiln`) с at= у каждой новой печи. Без места (не в деревне) — приказ как был; Refused —
    места нет или названное место закрыто (слова — почему, что делать). site=False: мод не спрашивать (служба: рабочий план) —
    свободную яму берёт из того, что есть, нет — Refused."""
    if getattr(ctx, "vid", None) is None:
        return order
    steps = order.get("steps") if order.get("do") == "seq" else [order]
    burning_take(ctx, steps)
    fresh = [s for s in steps if isinstance(s, dict) and s.get("do") == "kiln" and not s.get("take") and not s.get("text")]
    if not fresh:
        return order
    named = [s for s in fresh if s.get("at") is not None]
    for s in named:
        at = s["at"]
        if isinstance(at, str):
            m = re.findall(r"-?\d+", at)
            at = [int(v) for v in m[:3]] if len(m) >= 3 else None
        p = _ints(at)
        if not p:
            continue
        if (p[0], p[2]) in _occupied(ctx):
            continue                    # a pit that stands: finished where it is
        why = blocked(ctx, p[0], p[2])
        if why:
            raise Refused("яма на %d %d %d закрыта: %s. Печи деревни — %s" % (p[0], p[1], p[2], why, where_words(ctx)))
        h = near_hazard(ctx, p[0], p[2])
        if h:
            raise Refused("яма на %d %d %d не годится: мод уже сказал, что рядом (%s на %d %d) огонь перекинется — `kiln` без at= возьмёт "
                          "другую яму" % (p[0], p[1], p[2], h[2], h[0], h[1]))
        pb = slot_burns(ctx, p)
        if pb:
            raise Refused("яма на %d %d %d не годится: рядом торф (%s на %d %d %d) — он горит, мод такую яму не принимает; `kiln` без at= "
                          "возьмёт другую яму" % ((p[0], p[1], p[2]) + pb))
        if in_place(ctx, p):
            continue
        pl = place(ctx)
        if pl:
            raise Refused("яма на %d %d %d — не на месте обжига. Печи деревни — %s; `kiln` без at= сам кладёт обжиг туда"
                          % (p[0], p[1], p[2], where_words(ctx)))
    todo = [s for s in fresh if s.get("at") is None]
    if not todo:
        return order
    if order.get("do") == "kiln" and not order.get("what") and not any(RAW_PIECE.search(c) for c in _bag_codes()):
        got = finish_order(ctx, order)         # (nothing raw to put in a new pit: an unlit one with pieces is lit first)
        if got:
            return got[0]
    if place(ctx) is None and site:
        site_now(ctx)
    free = free_slots(ctx)
    if len(free) < len(todo) and place(ctx) is not None and next_key(ctx) and site:
        site_now(ctx, more=True)             # every pit taken: one more yard beside, not «wait for the first to burn out»
        free = free_slots(ctx)
    if not free:
        if place(ctx) is None:
            raise Refused("места для печей у деревни нет: ровной свободной площадки 7×7 рядом со складом не нашлось (не у двери, "
                          "дорожки, огорода, площади). Расчисти место или поставь навес над обжигом (заказ kilnshed).")
        raise Refused("на месте обжига (%s) все ямы заняты — печи горят; подожди, пока одна догорит (`kiln take=true`)." % where_words(ctx))
    for s, slot in zip(todo, free):
        s["at"] = list(slot)
    if len(free) < len(todo) and order.get("do") == "seq":      # печей больше, чем ям: остальные — следующим kiln
        left = todo[len(free):]
        order["steps"] = [s for s in steps if not any(s is t for t in left)]
    return order


def _bag_codes():
    try:
        import macros
        return [c for c, _n in macros.bag_items() if c]
    except Exception:      # noqa: BLE001
        return []


def for_order(order):
    """ctl: приказ агента или кода с `kiln` внутри — с ямами места обжига (Refused — нельзя); приказ без изменений вне деревни."""
    import woodpile
    ctx = woodpile._ctx()
    return assign(ctx, order)


# ---- незажжённые ямы ----

RAW_PIECE = re.compile(r"-raw(-|$)|^rawbrick-")
NEEDS = (("drygrass", 10), ("stick", 8))
KILN_WORDS = re.compile(r"(?:the pieces lie in the pit at|the kiln at) (-?\d+) (-?\d+) (-?\d+)")


def unlit_pits(ctx):
    """Ямы деревни с кусками внутри, но без огня, по переписи (объекты pitkiln: lit false): [{pos, pieces, lack, mine}]; свои
    (названные в недавних событиях жителя) первыми, дальше ближние. 13.11 «Проба», Василиса: сырая форма топора легла в яму
    48778 112 60680, обжиг не зажёгся (палок 2 из 8), палки она взяла со склада — и не вернулась зажечь; потом `kiln` без at=
    нашёл яму в 8 м от тела — горящую, чужую."""
    out = []
    try:
        import stocks
        for a in (stocks.census(ctx.data) or {}).get("areas") or []:
            if a.get("key") not in ("village-%s" % ctx.vid, "base"):
                continue
            for o in a.get("objects") or []:
                if not str(o.get("block") or "").startswith("pitkiln") or o.get("lit") or o.get("stale") or not _ints(o.get("pos")):
                    continue
                have = {}
                for it in o.get("contents") or []:
                    have[str(it.get("code") or "").split(":")[-1]] = have.get(str(it.get("code") or "").split(":")[-1], 0) + int(it.get("n") or 1)
                pieces = {c: n for c, n in have.items() if RAW_PIECE.search(c)}
                if not pieces:
                    continue
                fuel = 8 if any(c.startswith("storagevessel") for c in pieces) else 4
                short = {c: per - have.get(c, 0) for c, per in NEEDS + (("firewood", fuel),) if have.get(c, 0) < per
                         and not (c == "firewood" and sum(have.get(f, 0) for f in ("peatbrick", "charcoal")) >= fuel)}
                out.append({"pos": [int(v) for v in o["pos"][:3]], "pieces": pieces, "lack": list(short), "short": short})
    except Exception:      # noqa: BLE001
        return []
    gone_out = set()           # (14.11 Забава: the pit went out in the rain with a raw vessel in it — works.json says «out»)
    try:
        import works
        gone_out = {(int(r["pos"][0]), int(r["pos"][1]), int(r["pos"][2])) for r in works.of_bot(ctx.data, ctx.id)
                    if r.get("kind") == "kiln" and r.get("state") == "out"}
    except Exception:      # noqa: BLE001
        pass
    mine = set()
    try:
        path = os.path.join(ctx.data, "claudebots", str(ctx.id), "events.jsonl")
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200000))
            tail = f.read().decode("utf-8", "replace")
        mine = {tuple(int(v) for v in m.groups()) for m in KILN_WORDS.finditer(tail)}
    except OSError:
        pass
    me = ctx.pos() if hasattr(ctx, "pos") else None
    for p in out:
        p["out"] = tuple(p["pos"]) in gone_out
        p["mine"] = tuple(p["pos"]) in mine or p["out"]
    out.sort(key=lambda p: (not p["mine"], math.dist([me[0], me[-1]], [p["pos"][0], p["pos"][2]]) if me else 0))
    return out


LACK_WORDS = {"stick": "палок", "drygrass": "сухой травы", "firewood": "дров"}


def finish_order(ctx, o):
    """`kiln` без at= и без сырого в сумке, а в деревне есть незажжённая яма с кусками: сперва она (дойти, зажечь), а не новая
    и не «ближняя горящая». None — таких ям нет."""
    pits = unlit_pits(ctx)[:3]
    if not pits:
        return None
    me = ctx.pos() if hasattr(ctx, "pos") else None
    here = [me[0], me[-1]] if me else None
    steps = []
    for p in pits:
        if here is None or math.dist(here, [p["pos"][0], p["pos"][2]]) > FAR:
            steps.append({"do": "goto", "x": p["pos"][0], "y": p["pos"][1], "z": p["pos"][2], "near": 2.5, "optional": True})
        step = {"do": "kiln", "at": list(p["pos"])}
        for key in ("fuel", "risk"):
            if o.get(key) is not None:
                step[key] = o[key]
        if any(s["do"] == "kiln" for s in steps):
            step["optional"] = True
        steps.append(step)
        here = [p["pos"][0], p["pos"][2]]
    return {"do": "seq", "steps": steps, "label": "зажечь заложенные, но не зажжённые ямы (%d)" % len(pits)}, pits


def ledger_rows(ctx):
    """[(pos, строка)] учёта своих незажжённых ям. Погасшая с сырым внутри — «погасла — разжечь заново» (14.11 «Проба», Забава:
    яма 47826 110 61013 погасла в дождь с сырым сосудом — в учёте стояло то «заложена, не зажжена», то ничего)."""
    out = []
    for p in unlit_pits(ctx):
        if not p["mine"]:
            continue
        need = ", ".join("%d %s" % (n, LACK_WORDS.get(c, c)) for c, n in (p.get("short") or {}).items())
        inside = ", ".join("%s ×%d" % (c, n) for c, n in sorted(p["pieces"].items()))
        head = "ямная печь %d,%d,%d: " % tuple(p["pos"])
        if p.get("out"):
            line = head + "погасла — разжечь заново: внутри %s%s (дождь или снег?); kiln at=%d,%d,%d" % (
                inside, (", нужно: " + need) if need else "", p["pos"][0], p["pos"][1], p["pos"][2])
        else:
            line = head + "заложена, не зажжена — внутри %s%s; зажечь: kiln at=%d,%d,%d" % (
                inside, (", нужно: " + need) if need else "", p["pos"][0], p["pos"][1], p["pos"][2])
        out.append((tuple(p["pos"]), line))
    return out


def rain_words(kind, st, burning=False):
    """Факт для хода: дождь или снег идут, а у ям нет крыши (место обжига — площадка, не навес). Яма под открытым небом в осадки
    гаснет (BEBehaviorBurning: осадки > 0,05 и крыши над огнём нет) — сырое лежит нетронутым. kind — place(ctx)["kind"] или None;
    st — state жителя (senses.rain, temp). "" — тихо или крыша есть."""
    if kind == "shed":
        return ""
    sen = (st or {}).get("senses") or {}
    rain = sen.get("rain")
    if not (isinstance(rain, (int, float)) and rain > 0.05) and not sen.get("storm"):
        return ""
    snow = isinstance(sen.get("temp"), (int, float)) and sen["temp"] <= 0
    what = "снег" if snow else "дождь"
    if burning:
        return ("Сейчас идёт %s, а над ямами обжига крыши нет (навеса над обжигом нет): горящая яма может погаснуть — сырое в ней "
                "тогда не обожжётся; погасшую видно в «Твои печи и ямы» (погасла — разжечь заново: kiln at=…). Крышу даёт навес "
                "над обжигом или блок земли над огнём (kiln сам кладёт его, пока ясно)." % what)
    return ("Сейчас идёт %s, а над ямами обжига крыши нет (навеса над обжигом нет): яма под открытым небом в %s гаснет — не зажигай "
            "её, пока не прояснится (kiln подождёт сам; сырое можно лепить и закладывать, а зажечь потом)." %
            (what, "снегу" if snow else "дожде"))


def unlit_line(ctx):
    """Для хода агента: незажжённые ямы деревни с кусками (не свои — свои стоят в «Твои печи и ямы»), по месту. Факт."""
    try:
        pits = [p for p in unlit_pits(ctx) if not p["mine"]]
    except Exception:      # noqa: BLE001
        return ""
    if not pits:
        return ""
    words = []
    for p in pits[:4]:
        words.append("%d,%d,%d: %s%s" % (tuple(p["pos"]) + (", ".join(sorted(p["pieces"])), (" (не хватает: %s)" % ", ".join(
            LACK_WORDS.get(c, c) for c in p["lack"])) if p["lack"] else "")))
    if not pits:
        return ""
    return ("В деревне есть не твоя незажжённая яма с кусками внутри: %s; `kiln` без at= и без сырого в сумке доделает сперва такие." %
            "; ".join(words))


# ---- забрать обожжённое ----

FIRED = re.compile(r"(-fired(-|$)|^shingle-burned-|^burnedbrick-)")
TAKE_MAX = 8                # ям за один `kiln take=true`
FAR = 10                    # дальше — сперва дойти (мод ищет яму без at= лишь в 8 м от тела)


def take_pits(ctx):
    """Известные ямы деревни с готовым обжигом, ближние первыми: готовые печи works.json (мод сам пишет «готово») и груды
    переписи, где лежит только обожжённое (забытая печь). 13.11 e49 «Проба»: `kiln take=true` без at= искал яму в 8 м от
    тела — «no pit kiln within 8 m» у Марфы, Луки, Василисы, а готовые стояли у площадки."""
    pits = []
    try:
        import works
        for r in works.of_village(ctx.data, ctx.id):
            if r.get("kind") == "kiln" and r.get("state") == "ready" and _ints(r.get("pos")):
                pits.append(list(r["pos"][:3]))
    except Exception:      # noqa: BLE001
        pass
    known = _occupied(ctx, census=False)
    try:
        import stocks
        homes = None
        try:
            import homes
        except Exception:      # noqa: BLE001
            pass
        for a in (stocks.census(ctx.data) or {}).get("areas") or []:
            if a.get("key") not in ("village-%s" % ctx.vid, "base"):
                continue
            for s in a.get("stores") or []:
                items = s.get("items") or {}
                pos = _ints(s.get("pos"))
                # (only a pile in a pit of the place, or of a pit known before: fired bowls set down at the fire are crockery)
                if s.get("kind") == "pile" and items and pos and all(FIRED.search(k) for k in items) and pos not in pits                         and (in_place(ctx, pos) or (pos[0], pos[2]) in known) and not (homes and homes.home_place(ctx, pos)):
                    pits.append(pos)
    except Exception:      # noqa: BLE001
        pass
    me = ctx.pos() if hasattr(ctx, "pos") else None
    if me:
        pits.sort(key=lambda p: math.dist([me[0], me[-1]], [p[0], p[2]]))
    return pits[:TAKE_MAX]


def take_order(ctx, o):
    """`kiln take=true` без at=: цепочка по известным готовым ямам (дойти, забрать), None — таких нет (прежний обход в 8 м)."""
    pits = take_pits(ctx)
    if not pits:
        return None
    me = ctx.pos() if hasattr(ctx, "pos") else None
    here = [me[0], me[-1]] if me else None
    steps = []
    for p in pits:
        if here is None or math.dist(here, [p[0], p[2]]) > FAR:
            steps.append({"do": "goto", "x": p[0], "y": p[1], "z": p[2], "near": 2.5, "optional": True})
        step = {"do": "kiln", "take": True, "at": list(p)}
        if o.get("what"):
            step["what"] = o["what"]
        if any(s["do"] == "kiln" for s in steps):
            step["optional"] = True             # (the first one answers for the order; a later one failing does not stop it)
        steps.append(step)
        here = [p[0], p[2]]
    return {"do": "seq", "steps": steps, "label": "забрать обожжённое из готовых печей деревни (%d)" % len(pits)}, pits


# ---- слова ----

def where_words(ctx):
    pl = place(ctx)
    if not pl:
        return "места пока нет (его ищет приказ `kiln`)"
    a = pl["area"]
    what = "под навесом над обжигом" if pl["kind"] == "shed" else "на площадке обжига"
    out = "%s, углы %d %d — %d %d" % (what, a[0], a[1], a[2], a[3])
    more = [x for x in (pl.get("areas") or []) if x != a]
    if more:
        out += "; ещё: " + ", ".join("%d %d — %d %d" % tuple(x) for x in more)
    ids = [rec["zone"] for _k, rec in yards(ctx) if rec.get("zone")]
    if ids:
        out += " (зона обжига %s; `печи` — где они, `печи здесь` — отметить ещё одну)" % ", ".join(ids)
    return out


def fact_line(ctx):
    """Для хода агента: где печи деревни и сколько ям свободно. Факт, не приказ."""
    try:
        pl = place(ctx)
    except Exception:      # noqa: BLE001
        return ""
    if not pl:
        return ""
    free = free_slots(ctx, getattr(ctx, "rt", None))
    first = ", ".join("%d %d %d" % tuple(s) for s in free[:3])
    spare = ""
    if not free:
        spare = (" — все заняты, `kiln` откроет рядом ещё одну площадку: ждать, пока одна догорит, не нужно" if next_key(ctx)
                 else " — все заняты (площадок три): подожди, пока одна догорит и её опустошат (`kiln take=true`)")
    return ("Печи для обжига деревни стоят в одном месте — %s; ям там %d, свободных %d%s. Копать их у двери, на дорожке, "
            "огороде или площади нельзя; `kiln` без at= кладёт обжиг в свободную яму сам." %
            (where_words(ctx), len(pl["slots"]), len(free), (" (" + first + ")") if first else spare))


# ---- распорядок ----

FAIL_SKIP = re.compile(r"interrupted|cancelled|not idle:|not loaded|loading it now")


def _failed(rt, ctx, msg, slot):
    """Яма слота не вышла: дождь — в очередь погоды, прочее — слот откладывается (kilnretry), чтобы не крутить одну и ту же."""
    import kilnretry
    if FAIL_SKIP.search(msg or ""):
        return
    kilnretry.failed(rt, ctx, msg, slot, "yard")
    if not kilnretry.weather(rt, msg) and not kilnretry.blocked(rt, slot):
        kilnretry.defer(rt, slot)


def routine_deeds(ctx, rt, lit, argv_tail, label):
    """Дела распорядка для новой печи: нет места — найти площадку; есть — дойти до слота и обжечь в нём. Генератор Deed; пустой —
    сейчас нечего (нет свободной ямы или площадку ищут позже). argv_tail — ["fuel=…", "what=…"], label — слова дела."""
    import routine as r
    if getattr(ctx, "vid", None) is None:
        return
    if place(ctx) is None:
        if rt.flag("kiln-site-at", 0) > time.time():
            return
        near = near_of(ctx)
        if not near:
            return

        def found(state, c, msg):
            for sz in SIZES:
                spot = pick_site(c, msg, sz)
                if spot is not None:
                    remember(c, spot, sz)
                    return
            state.set_flag("kiln-site-at", time.time() + SITE_AGAIN)
        yield r.Deed("kiln-site", "найти место обжига у склада: одна площадка для всех ям", _site_order(near, SIZES[0]),
                     ok=r"at -?\d+,", done=found, quiet=True, claim=True,
                     fail=lambda state, c, msg: state.set_flag("kiln-site-at", time.time() + SITE_AGAIN))
        return
    free = free_slots(ctx, rt)
    if not free:
        if next_key(ctx) and rt.flag("kiln-site-at", 0) <= time.time():       # every pit taken: one more yard beside
            near = near_of(ctx)
            if near:
                def found_more(state, c, msg):
                    for sz in SIZES:
                        spot = pick_site(c, msg, sz)
                        if spot is not None:
                            remember(c, spot, sz)
                            return
                    state.set_flag("kiln-site-at", time.time() + SITE_AGAIN)
                yield r.Deed("kiln-site", "все ямы обжига заняты — найти рядом ещё одну площадку", _site_order(near, SIZES[0]),
                             ok=r"at -?\d+,", done=found_more, quiet=True, claim=True,
                             fail=lambda state, c, msg: state.set_flag("kiln-site-at", time.time() + SITE_AGAIN))
        return
    slot = free[0]
    pos = ctx.pos()
    if pos and math.dist([pos[0], pos[-1]], [slot[0], slot[2]]) > WALK_R + 3 and rt.flag("kiln-went") != slot:
        yield r.Deed("kiln-go", "к месту обжига", ["goto", "x=%d" % slot[0], "z=%d" % slot[2], "near=2"],
                     done=lambda s, c, m, slot=slot: s.set_flag("kiln-went", slot),
                     fail=lambda s, c, m: s.set_flag("kiln-went", None))
        return
    yield r.Deed("kiln-yard", label, ["kiln", "at=%d,%d,%d" % tuple(slot)] + list(argv_tail), ok=r"burns", done=lit,
                 fail=lambda s, c, m, slot=slot: _failed(s, c, m, slot))
