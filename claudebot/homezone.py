"""Зона прогулки жителя — у его деревни (26.11 «Проба» e1).

Мод (Idle.cs) водит жителя без дела по его «зоне» (поле `zone` в bots.json, прямоугольник, который админ рисует при
создании), а простоявший вне неё 90 с идёт «домой», в зону, — пешком и без предела по расстоянию. После переноса «Пробы» на
остров (26.11 19:11, обе деревни ушли на 30 км к югу) зоны всех десяти жителей остались у старых деревень: любой, кто
простоял бы полторы минуты без дела, пошёл бы за 30 км. Игрок так не ходит — его дом там, где деревня.

Здесь, как и прочее «тело при деревне»: зона, центр которой дальше ZONE_FAR от центра деревни жителя, переносится к деревне
(того же размера, не больше 256 — предел мода) приказом `set zone=` менеджеру мода. Без деревни, без зоны — ничего.

    tend(rt, entries, now)     раз в EVERY на жителя (Routine.tick): зона далеко — приказ, строка в журнал распорядка
    far_zone(entry, center)    зона жителя дальше ZONE_FAR от точки (x, z)
    zone_at(center, old)       та же по размеру зона с центром в точке
"""
import jsonio
import math
import os
import random
import time

ZONE_FAR = 512              # a stroll zone this far from the resident's village is not its home any more
EVERY = 600                 # one look a resident at most this often
HALF = 24                   # half a side of a zone made for one that had none to go by


def _box(zone):
    try:
        x1, z1, x2, z2 = (float(v) for v in zone[:4])
    except (TypeError, ValueError):
        return None
    return min(x1, x2), min(z1, z2), max(x1, x2), max(z1, z2)


def far_zone(entry, center):
    b = _box((entry or {}).get("zone") or [])
    if b is None or not center:
        return False
    return math.dist([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], [center[0], center[-1]]) > ZONE_FAR


def zone_at(center, old=None):
    b = _box(old or []) if old else None
    hw = min(128, int((b[2] - b[0]) // 2)) if b else HALF
    hd = min(128, int((b[3] - b[1]) // 2)) if b else HALF
    hw, hd = max(4, hw), max(4, hd)
    cx, cz = int(center[0]), int(center[-1])
    return [cx - hw, cz - hd, cx + hw, cz + hd]


def _send(data, order):
    """One order to the mod's manager (claudebots/in), as ctl.send writes it (tmp + a rename that does not overwrite)."""
    folder = os.path.join(data, "claudebots", "in")
    ms = int(time.time() * 1000)
    oid = "r%d%d" % (ms % 100000000, random.randint(0, 9))
    order = dict(order, id=oid)
    jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, oid)), order)
    return oid


def tend(rt, entries, now=None):
    """The resident's stroll zone moved to its village when it lies over ZONE_FAR from it (a moved village, a resident
    taken to another village). True: the order went."""
    now = time.time() if now is None else now
    if now - float(getattr(rt, "homezone_at", 0) or 0) < EVERY:
        return False
    rt.homezone_at = now
    data = getattr(rt, "data", None)
    if data is None:
        return False
    entry = next((e for e in entries or [] if str(e.get("id")) == str(rt.id)), None)
    if not entry or not entry.get("zone"):
        return False
    try:
        import village
        board = village.load(data)
        v = village.village_of(board, village.place_of(board, rt.id))
    except Exception:      # noqa: BLE001 — the board half-written: the next look
        return False
    center = (v or {}).get("center")
    if not center or not far_zone(entry, center):
        return False
    zone = zone_at(center, entry.get("zone"))
    try:
        _send(data, {"do": "set", "bot": str(rt.id), "zone": zone})
    except OSError:
        return False
    try:                                    # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
        import chooser
        chooser.note(data, rt.id, "homezone", "зона прогулки перенесена к деревне")
    except Exception:      # noqa: BLE001
        pass
    try:
        rt.note("зона прогулки была далеко от деревни (%s) — перенесена к деревне: %s"
                % (" ".join(str(int(float(x))) for x in entry["zone"][:4]), " ".join(map(str, zone))))
    except Exception:      # noqa: BLE001
        pass
    return True
