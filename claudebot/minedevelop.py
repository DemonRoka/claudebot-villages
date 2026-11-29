"""An explicit commission to develop a known density report, without losing exploration."""
import math
import time
from types import SimpleNamespace
import minework as mw


def assign(data,bot,point,road=None):
    import minesurvey as ms
    import roadwork
    p=mw.profile(data,bot)
    targets=(p.get("survey") or {}).get("targets",ms.DEFAULT_TARGETS)
    ctx=SimpleNamespace(data=data,id=bot)
    readings=[r for r in mw.ledger(ctx).get("readings",[]) if ms.qualified(r,targets)
              and math.dist(point,[r["origin"][0],r["origin"][-1]])<=32]
    if not readings:raise ValueError("рядом нет сохранённого полного замера Хорошая или выше")
    reading=min(readings,key=lambda r:math.dist(point,r["origin"][::2]))
    if road is not None:
        import village
        board=village.load(data)
        local=village._place(board,village.place_of(board,bot)).get("projects",[])
        project=next((q for q in local if q["id"]==road),None)
        if not project or not project.get("road") or project.get("state")=="dropped" or math.dist(project["road"]["end"],point)>32:
            raise ValueError("нужен заказ дороги своего поселения к этому месту")
    prior=p.get("commission") or {}
    if prior.get("origin")==reading["origin"] and prior.get("road")==road:return prior
    if p.get("active"):raise ValueError("сначала завершить или пересмотреть уже открытую шахту")
    p["commission"]={"origin":reading["origin"],"reading":reading,"best":ms.qualified(reading,targets)[0],"road":road,"at":time.time(),"status":"active"}
    p.update(enabled=True,resumeAt=time.time())
    mw.save_profile(data,bot,p)
    return p["commission"]


def active(ctx):
    p=mw.profile(ctx.data,ctx.id)
    job=p.get("commission") or {}
    return job if job.get("status")=="active" and not p.get("active") else None


def state(ctx):
    job=active(ctx)
    book=mw.ledger(ctx)
    if not job or (book.get("survey") or {}).get("pit") or (book.get("visit") or {}).get("status")=="active":return None
    import minesurvey as ms
    saved=book.get("development") or {}
    if saved.get("commissionAt")!=job["at"]:
        saved={"commissionAt":job["at"],"candidate":{"reading":job["reading"],"best":job["best"],"at":job["at"]},"samples":[],"tried":[]}
    return saved


def waiting(ctx):
    job=active(ctx)
    if not job or not job.get("road"):return False
    # 18.10: the winding stair needs no road to start (the miner walks there; the player called the paving off on 13.10
    # and road 607 has stood half cleared since 15.10): the commission goes on. The road stays the village's project.
    return False
    import roadwork
    p=roadwork.current(ctx.data,job["road"])
    return not p or p.get("state")!="done"
