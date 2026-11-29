"""A player-shown prospecting site, kept separately from the village sector survey."""
import math
from types import SimpleNamespace
import time

import minework as mw


def active(ctx):
    if mw.profile(ctx.data, ctx.id).get("scout"):
        # The base's scout measures his rings (prospector.py); a «shown place» of the miner's handle took his survey state
        # (22.10 16:38: Горазд's agent «шахтёр разведка здесь …», the routine stood «дел нет»).
        return None
    v = mw.ledger(ctx).get("visit") or {}
    return v if v.get("status") == "active" else None


def assign(data, bot, anchor, why):
    if len(anchor) != 3 or any(type(n) is not int for n in anchor) or not why.strip():
        raise ValueError("нужны три целых координаты показанного места и источник наблюдения")
    ctx = SimpleNamespace(data=data, id=bot)
    b = mw.ledger(ctx)
    old = active(ctx)
    if old:
        if math.dist(anchor, old["anchor"]) < 16:
            return old
        raise ValueError("сначала завершить текущую разведку показанного места")
    if (b.get("survey") or {}).get("pit"):
        raise ValueError("сначала закрыть текущий разведочный раскоп")
    rt = mw.read(mw.folder(data, bot) / "brain/routine.json", {})
    if (rt.get("job") or {}).get("key", "").startswith(("miner-cover-", "miner-survey-")):
        raise ValueError("дождись окончания текущего шага разведки, затем задай место")
    if old is None and b.get("visit"):
        b.setdefault("visitHistory", []).append(b["visit"])
    visit = {"id": str(time.time_ns()), "anchor": anchor, "why": why[:300], "status": "active", "at": time.time(),
             "survey": {"index": 0, "local": 0, "samples": [], "tried": [], "visits": [], "mode": "density"}}
    b["visit"] = visit
    mw.publish(ctx, b)
    p = mw.profile(data, bot)
    p.update(enabled=True, resumeAt=time.time())
    mw.save_profile(data, bot, p)
    return visit


def finish(ctx):
    b = mw.ledger(ctx)
    v = b.get("visit") or {}
    s = v.get("survey") or {}
    if v.get("status") == "active" and s.get("index", 0) >= 1 and not s.get("pit"):
        v.update(status="done" if s.get("densityReport") else "incomplete", ended=time.time())
        mw.publish(ctx, b)
        if not s.get("densityReport"):
            import minevillage
            minevillage.news(ctx, ["visit-incomplete", v["id"]], "Полностью проверить показанное место пока не получилось. Точку и полученные пробы сохранил; отсутствие руды не утверждаю.")


def result(ctx, s, reading):
    """Only the full three-sample density report completes a shown-site commission."""
    if not active(ctx):
        return False
    if reading.get("mode") == "node":
        s.update(node=reading, mode="density")
    elif reading.get("samplesNeeded") == 0:
        if reading["pos"] not in s.setdefault("samples",[]):
            s["samples"].append(reading["pos"])
        s.update(densityReport=dict(reading,at=time.time()), mode="density", local=0, moves=0,
                 arrived=reading["origin"], index=1)
    else:
        return False
    return True


def first_sample(ctx,rt):
    """Finish the shown site's density series before an ordinary evening departure."""
    import minesurvey as ms
    v=active(ctx)
    if not v or math.dist(ctx.pos(),v["anchor"])>24 or not ctx.has("prospectingpick"):
        return
    s=ms.state(ctx)
    if s.get("densityReport") or s.get("index",0):
        return
    view=rt.flag("mine-view") or {}
    if view and time.time()-view.get("t",0)<=10 and math.dist(ctx.pos(),view.get("pos",[0,0,0]))<=.7 and (view.get("risk") or view.get("light",0)<8):
        return
    s["mode"]="density"
    ms.save(ctx,s)
    if s.get("pit"):
        import minecover
        deeds=minecover.plan(ctx,rt)
    else:
        deeds=ms.plan(ctx,rt)
    for d in deeds:
        d.night=True
        yield d
