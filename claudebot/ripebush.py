"""Спелые ягоды, которые деревня помнит (08.11 «Брод» №71): склады пусты, сытость 0–28 %, а в памяти кустов
(bushes.json) 25 кустов со спелыми ягодами в 85–250 м — ежевика в 150 м к востоку, земляника, клюква; ни одно дело
еды к ним не шло (bush pick — только «на виду», сбор — 48 м). Голодный идёт к ближнему известному спелому кусту (или
кучке кустов) и собирает, как игрок: дойти (goto), собрать (bush act=pick там).

    spots(ctx, r)            кучки спелых кустов в r от тела: [(dist, x, y, z, n, kind_ru)], ближние первыми
    deed(ctx, key, label, r) дело «к спелым кустам — собрать» или None (не помним, всё недавно пробовали)
"""
import json
import math
import time

R = 250                     # known ripe bushes this far are walked to when hungry
CLUSTER = 12                # bushes this near each other: one walk, one pick
TRIED_KEEP = 3 * 3600       # a bush picked or found bare lately: not walked to again for this long
NOWAY_KEEP = 6 * 3600       # … found with no way to it


def _xz(p):
    return [p[0], p[-1]]


def _fresh(rec, now):
    if rec.get("stage") != "ripe" or rec.get("cutting"):
        return False
    if now - float(rec.get("picked") or 0) < TRIED_KEEP or now - float(rec.get("tried") or 0) < TRIED_KEEP:
        return False
    if now - float(rec.get("noWay") or 0) < NOWAY_KEEP:
        return False
    # (seen ripe after it was picked: ripe again)
    return True


def spots(ctx, r=R, now=None):
    now = time.time() if now is None else now
    here = ctx.pos() if hasattr(ctx, "pos") else None
    if not here:
        return []
    try:
        import bushes
        m = bushes.load(ctx.data)
    except Exception:      # noqa: BLE001
        return []
    rows = [b for b in (m.get("bushes") or {}).values() if isinstance(b.get("pos"), list) and _fresh(b, now)
            and math.dist(_xz(b["pos"]), _xz(here)) <= r]
    rows.sort(key=lambda b: math.dist(_xz(b["pos"]), _xz(here)))
    out, used = [], set()
    for i, b in enumerate(rows):
        if i in used:
            continue
        group = [j for j in range(i, len(rows)) if j not in used
                 and math.dist(_xz(rows[j]["pos"]), _xz(b["pos"])) <= CLUSTER]
        used.update(group)
        try:
            import bushes
            kind = bushes.TYPE_RU.get(b.get("type"), b.get("type"))
        except Exception:      # noqa: BLE001
            kind = b.get("type")
        x, y, z = b["pos"][:3]
        out.append((int(math.dist(_xz(b["pos"]), _xz(here))), x, y, z, len(group), kind))
    return out


def _mark(data, at, field, now=None):
    """The bushes of the cluster round `at` marked (picked / tried / noWay) in the village's memory."""
    now = time.time() if now is None else now
    try:
        import bushes
        m = bushes.load(data)
        hit = False
        for rec in (m.get("bushes") or {}).values():
            p = rec.get("pos")
            if isinstance(p, list) and math.dist(_xz(p), _xz(at)) <= CLUSTER:
                rec[field] = now
                hit = True
        if hit:
            bushes.save(data, m)
    except Exception:      # noqa: BLE001
        pass


NOWAY_RX = r"no path|stuck|cannot reach|unreachable|no way"


def deed(ctx, key, label, r=R, force=False):
    """To the nearest known ripe bushes and pick there; None when none is known."""
    s = spots(ctx, r)
    if not s:
        return None
    d, x, y, z, n, kind = s[0]
    import re
    import routine as Rt
    steps = [{"do": "goto", "x": x + 0.5, "y": y, "z": z + 0.5, "near": 3},
             {"do": "bush", "act": "pick", "x": x, "y": y, "z": z, "r": CLUSTER + 4, "n": 24}]
    said = "%s: %s в %d м (%d %s со спелыми ягодами — помним)" % (label, kind, d, n, "куст" if n == 1 else "кустов")
    at = [x, y, z]

    def done(rt, c, msg, at=at):
        _mark(getattr(c, "data", None) or rt.data, at, "picked")

    def fail(rt, c, msg, at=at):
        data = getattr(c, "data", None) or rt.data
        _mark(data, at, "noWay" if re.search(NOWAY_RX, str(msg or ""), re.I) else "tried")
    dd = Rt.Deed(key, said, ["seq", "steps=" + json.dumps(steps, ensure_ascii=False, separators=(",", ":")),
                             "label=" + said], ok=r"picked (?!nothing)", quiet=True, done=done, fail=fail)
    if force:
        dd.force = True
    return dd
