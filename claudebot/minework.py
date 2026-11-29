"""Miner's decisions are a profile; all ordinary work is bounded, physical Deeds.

The profile never contains hidden ore coordinates. A mine starts at an observed
outcrop / prospecting reading. The ledger records only completed steps and receipts.
"""
import json
import jsonio
import math
from pathlib import Path
import re
import time
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

DIRECTIONS = {"east": (1, 0), "west": (-1, 0), "south": (0, 1), "north": (0, -1)}
MINERALS = re.compile(r"^(stone-|ore-|crystalizedore-|nugget-|halite|saltpeter|sulfur|graphite|quartz|clearquartz|olivine|borax)")
STRONG_PICK = r"^pickaxe-(tinbronze|bismuthbronze|blackbronze|iron|meteoriciron|steel)"   # tier 3 and over: quartz, coal in shale


def read(path, default=None):
    return jsonio.read(path, default, encoding="utf-8-sig")


def write(path, value):
    # e467: a reader (the panel's map of readings, another miner's survey, the agent's «шахта») holds the file
    # open a moment, and on Windows the rename is refused then (WinError 5/32) — wait and rename again.
    jsonio.write(path, value, indent=1, retries=9)


def folder(data, bot):
    return Path(data) / "claudebots" / str(bot)


def profile(data, bot):
    p = read(folder(data, bot) / "miner.json", {})
    return p if isinstance(p, dict) else {}


def save_profile(data, bot, p):
    validate(p)
    write(folder(data, bot) / "miner.json", p)


def validate(p):
    g = p.get("goal") or {}
    if g and (not re.fullmatch(r"(?:stone|ore|nugget)-[a-z0-9-]+", str(g.get("code", ""))) or not 1 <= int(g.get("n", 0)) <= 4096):
        raise ValueError("цель: точный код руды/камня и количество 1–4096")
    for m in p.get("mines") or []:
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", str(m.get("id", ""))):
            raise ValueError("имя шахты: латиница, цифры, дефис")
        if m.get("kind") == "spiral":
            # A winding stair (minespiral.py): the pillar's column, the top step's feet level, where step 0 is on the ring.
            if len(m.get("at", [])) != 3 or not all(type(v) is int for v in m["at"]) or m.get("s0") not in range(8):
                raise ValueError("винтовая шахта: at=[x,y,z] столба и уровня верхней ступени, s0 0–7")
            if not m.get("evidence"):
                raise ValueError("нужно записать наблюдение: показание щупа")
            continue
        if len(m.get("entrance", [])) != 3 or not all(type(v) is int for v in m["entrance"]):
            raise ValueError("устье: три целых координаты места, где можно стоять")
        if m.get("direction") not in DIRECTIONS or not 1 <= int(m.get("length", 0)) <= 24 or not 0 <= int(m.get("depth", 0)) <= 12:
            raise ValueError("шахта: направление, длина 1–24, глубина 0–12")
        if not m.get("evidence"):
            raise ValueError("нужно записать наблюдение: открытая порода, поверхностная находка или показание щупа")


def blueprint(m):
    """4 high on descending steps, 3 high in galleries; one-block descent per column."""
    x, y, z = m["entrance"]
    dx, dz = DIRECTIONS[m["direction"]]
    out = []
    for i in range(1, m["length"] + 1):
        foot = [x + dx*i, y-min(i, m["depth"]), z+dz*i]
        height = 4 if i <= m["depth"] else 3
        # Head and overhead first; only then the bottom, before the checked step.
        out.append({"foot": foot, "cells": [[foot[0], foot[1]+h, foot[2]] for h in list(range(1,height))+[0]]})
    return out


def nearest_step(pos, walked):
    return min(range(len(walked)),key=lambda i:math.dist(pos,[walked[i][0]+.5,walked[i][1],walked[i][2]+.5])) if walked else 0


def report(data,bot,window_h=6,now=None):
    """Read-only evidence for the overseer, counted from completed native work."""
    if not profile(data,bot): return None
    now=time.time() if now is None else now
    since=now-window_h*3600
    mined=trips=given=0
    path=folder(data,bot)/"events.jsonl"
    if path.exists():
        with path.open(encoding="utf-8", errors="replace") as f:
            f.seek(max(0,path.stat().st_size-2_000_000))
            for line in f:
                try: e=json.loads(line)
                except ValueError: continue
                if e.get("t",0)<since or e.get("state")!="done": continue
                msg=e.get("msg") or ""
                if msg.startswith("minestep mined "): mined+=1
                if msg.startswith(("spiral ","drift ")):
                    found=re.search(r'"dug": ?(\d+)',msg)
                    if found: mined+=int(found[1])
                if msg.startswith("vein "):
                    found=re.search(r'"total": ?(\d+)',msg)
                    if found: mined+=int(found[1])
                if e.get("do")=="store":
                    found=re.match(r"put (\d+) items",msg)
                    if found: trips+=1; given+=int(found[1])
    flags=(read(folder(data,bot)/"brain/routine.json",{}) or {}).get("flags",{})
    risk=flags.get("mine-blocked")
    return "шахта: %d блоков (%.1f/ч), сдач %d, предметов %d%s" % (mined,mined/max(.01,window_h),trips,given,"; остановка: "+risk.get("why","") if risk else "")


def protected(data, cells):
    """Fail closed if maps are missing. Native command repeats the protection at the time of every hit."""
    b = read(Path(data) / "claudebots/buildings.json")
    v = read(Path(data) / "claudebots/village.json")
    if not isinstance(b, dict) or not isinstance(v, dict):
        return "нет карты построек или деревни"
    for p in cells:
        x, _, z = p
        for e in b.get("boxes", []):
            a = e.get("box", [])
            if len(a) != 6:
                return "повреждена карта построек"
            if a[0]-10 <= x <= a[3]+10 and a[2]-10 <= z <= a[5]+10:
                return "ближе 10 блоков к постройке «%s»" % e.get("name", "?")
        for place in v.get("villages", []):
            c = place.get("center")
            if c and abs(x-c[0]) < 40 and abs(z-c[-1]) < 40:
                return "центр деревни"
        for plot in v.get("plots", []):
            a = plot.get("box") or plot.get("area") or []
            if len(a) == 4 and a[0]-10 <= x <= a[2]+10 and a[1]-10 <= z <= a[3]+10:
                return "защищённый участок"
    return None


def ledger(ctx):
    return read(folder(ctx.data, ctx.id) / "mine-ledger.json", {"mines": {}, "receipts": [], "delivered": {}, "started": time.time()})


def publish(ctx, book):
    write(folder(ctx.data, ctx.id) / "mine-ledger.json", book)


def mine_state(ctx, m):
    b = ledger(ctx)
    return b["mines"].get(m["id"], {"walked": [m["entrance"]], "mined": [], "lights": [], "trips": 0})


def update_mine(ctx, m, fn):
    b = ledger(ctx)
    state = b["mines"].setdefault(m["id"], mine_state(ctx,m))
    fn(state)
    b["updated"] = time.time()
    publish(ctx,b)


def record_route(ctx, m):
    import routes
    state = mine_state(ctx,m)
    path = [[p[0]+.5,p[1],p[2]+.5] for p in state["walked"]]
    name = "шахта-%d-%s" % (ctx.id,m["id"])
    rows = routes.load(ctx.data)
    r = next((r for r in rows if r.get("name")==name),None)
    if r is None:
        r={"name":name,"by":ctx.id,"uses":0,"fails":0,"back":True,"words":[name]}
        rows.append(r)
    r.update(path=path, **{"from":path[0], "to":path[-1], "t":time.time()})
    routes.save(ctx.data,rows)


def receipt(rt, ctx, msg):
    """Native responses, including after panel restart; never infer success from a submitted order."""
    p = profile(ctx.data,ctx.id)
    m = next((m for m in p.get("mines",[]) if m["id"]==p.get("active")),None)
    if msg.startswith("mineview "):
        rt.set_flag("mine-view",dict(json.loads(msg[9:]), t=time.time()))
        return
    rt.set_flag("mine-view",None)
    hit = re.match(r"minestep (walked|mined) (-?\d+) (-?\d+) (-?\d+)",msg)
    if hit and m:
        pos=list(map(int,hit.groups()[1:]))
        field="walked" if hit[1]=="walked" else "mined"
        def add(s):
            if pos not in s[field]: s[field].append(pos)
        update_mine(ctx,m,add)
        if field=="walked": record_route(ctx,m)
    if msg.startswith("prospect "):
        b=ledger(ctx)
        result=json.loads(msg[9:])
        result["at"]=time.time()
        b.setdefault("readings",[]).append(result)
        publish(ctx,b)


def failure(rt, ctx, msg):
    rt.set_flag("mine-view",None)
    rt.set_flag("mine-blocked",{"at":time.time(),"why":str(msg)[:300]})
    rt.set_flag("mine-return",True)


def walk_missed(rt, ctx, msg):
    """A walk to a store or a rest place that did not get there: the routine's own retries and setting aside are enough."""
    rt.set_flag("mine-view",None)


def recover_hook(job, good):
    # The walk before a deed (walking.approach: «вернуться к месту отдыха») has no hook of its own, so a failure came here
    # and the catch-all below stopped the whole mine (19.10 10:27 Нарам: the rest place was a chest's cell; 15.10 five
    # times on the way to the stone crate). Not the mine's business.
    if str(job.get("key", "")).endswith("-approach"):
        return (lambda rt, ctx, msg: None) if good else walk_missed
    if str(job.get("key", "")).startswith("miner-move-"):
        import minemove
        key = str(job["key"])
        if key.startswith("miner-move-leg-"):
            return minemove.leg_done if good else minemove.leg_failed
        if key.startswith("miner-move-store-") or key.startswith("miner-move-give-"):
            return minemove.delivered(key.split("-", 3)[3]) if good else walk_missed
        return (lambda rt, ctx, msg: None) if good else walk_missed
    import minespiral
    spiral_hook = minespiral.recover(str(job.get("key", "")), good)
    if spiral_hook: return spiral_hook
    import minevillage
    village_hook = minevillage.recover(str(job.get("key", "")), good)
    if village_hook: return village_hook
    if str(job.get("key", "")).startswith("miner-cover-"):
        import minecover
        return minecover.receipt if good else minecover.failure
    import minesurvey
    survey = minesurvey.recover(str(job.get("key", "")), good)
    if survey: return survey
    if str(job.get("key","")).startswith("miner-store-"):
        return store_receipt(job["key"][12:]) if good else walk_missed
    if str(job.get("key","")).startswith("miner-"):
        return receipt if good else failure


def store_receipt(code):
    def saved(rt,ctx,msg):
        found=re.match(r"put (\d+) items into the container at ",msg)
        if found:
            b=ledger(ctx)
            b["delivered"][code]=b["delivered"].get(code,0)+int(found[1])
            publish(ctx,b)
        receipt(rt,ctx,msg)
    return saved


def stores(ctx, code):
    """Never stuff stone into communal chests; a fresh, single-rock crate only."""
    import stocks, homes
    now=time.time()
    out=[]
    for a in stocks.census(ctx.data).get("areas",[]):
        if a.get("key")!="village-%s" % ctx.vid or now-a.get("t",0)>120: continue
        for s in a.get("stores",[]):
            if not s.get("pos") or homes.foreign(ctx,s["pos"]): continue
            items=s.get("items") or {}
            if code.startswith("stone-"):
                if s.get("kind")!="crate" or any(k!=code for k in items): continue
            # Not a storage vessel: those keep food, in the cellars (19.10 Нарам took 10 quartz down the village's cellar
            # and found no way out of it to the stone crates).
            elif s.get("kind") not in ("crate","chest","labeledchest","trunk"): continue
            elif s.get("kind")=="crate" and any(k!=code for k in items): continue
            if s.get("free",0)>0 and not missed(ctx,s["pos"]): out.append(s)
    # Where the same is kept already, then an empty one, then any (19.10: the copper went to a chest of feathers and
    # resonators, the first with anything in it).
    out.sort(key=lambda s: (0 if code in (s.get("items") or {}) else 1 if not s.get("items") else 2,
                            math.dist(ctx.pos(),s["pos"]) if ctx.pos() else 0))
    return out


MISSED_FOR=3600     # a store the miner could not get at is left for an hour; the next one is tried


def missed(ctx,pos):
    rt=getattr(ctx,"rt",None)
    marks=(rt.flag("mine-store-missed",{}) if rt is not None else {}) or {}
    return marks.get(",".join(map(str,pos)),0)>time.time()


def store_failure(pos):
    """A store order that did not get to its crate (no way to it from where the miner stood): that crate left for an hour,
    the load kept, the mine goes on — never the whole mine stopped for it (19.10 three stone crates «could not get to see»)."""
    def failed(rt,ctx,msg):
        marks=dict(rt.flag("mine-store-missed",{}) or {})
        marks[",".join(map(str,pos))]=time.time()+MISSED_FOR
        rt.set_flag("mine-store-missed",{k:v for k,v in marks.items() if v>time.time()})
    return failed


def storage_need(ctx, rt, code):
    from routine import want_once, Deed
    import village
    if ctx.count(r"^crate$"):
        import stocks
        from routine import crate_cells
        cells=crate_cells(stocks.area(ctx.data,"village-%s" % ctx.vid),rt.flag("mine-crate-bad",[]))
        if cells:
            cell=list(cells[0])
            def placed(r,c,msg):
                village.add_store(c.data,c.id,c.name(c.id),cell,"камень по породам",kind="crate")
            def refused(r,c,msg):
                r.set_flag("mine-crate-bad",(r.flag("mine-crate-bad",[])+[cell])[-24:])
            yield Deed("miner-crate-put","поставить полученный ящик под камень",["build","what=crate","cells="+json.dumps([cell])],ok=r"placed [1-9]",done=placed,fail=refused,night=True)
            return
    d=want_once(ctx,"crate",1,"шахтёру отдельный ящик для %s; камень храню, добычу приостанавливаю" % code)
    if d: yield d
    if ctx.count(r"^stone-")>=128 and not rt.flag("mine-store-project"):
        def post(c):
            ans=village.project_add(c.data,c.vid,c.id,"storehouse","Каменный склад",why="шахтёр: %d камней из шахты; ящики по породам" % c.count(r"^stone-"),fill=["crate"])
            rt.set_flag("mine-store-project",time.time())
            return ans
        yield Deed("miner-stonehouse","заказать каменный склад",fn=post,night=True)


def crate_requests(ctx):
    """A requested stone crate matters even when general-purpose chests still have space."""
    return [w for w in ctx.view.get("wants",[]) if w.get("item")=="crate" and
            str(w.get("for")).isdigit() and worklines.ctx_line(ctx, int(w.get("for")))=="N"]


def crate_fill(ctx,rt,project,building):
    """Furnish an empty finished stone warehouse without consuming mined stone."""
    from routine import Deed, from_store, want_once
    import village
    o,size=building.get("origin"),building.get("size")
    if not o or not size: return
    taken={tuple(c[:3]) for c in building.get("cells",[])}
    cells=[[o[0]+1,o[1]+1,z] for z in range(o[2]+1,o[2]+size[1]-1)
           if (o[0]+1,o[1]+1,z) not in taken]
    if not cells: return
    if not ctx.count(r"^crate$"):
        if not ctx.has("saw"):
            d=want_once(ctx,"saw",1,"ящики в каменный склад")
        elif ctx.count(r"^plank-")>=16:
            d=Deed("stonehouse-crate-make","сколотить ящик в каменный склад",["craft","what=crate","n=1"],ok=r"crafted [1-9]")
        else:
            d=from_store(ctx,"plank-"+ctx.wood(),16) or want_once(ctx,"plank-"+ctx.wood(),16,"ящик в каменный склад")
        if d: yield d
        return
    cell=cells[0]
    def done(r,c,msg):
        village.add_store(c.data,c.id,c.name(c.id),cell,"камень по породам",kind="crate")
        village.project_set(c.data,project["id"],c.name(c.id),filled=list(project.get("filled") or [])+["crate"])
    yield Deed("stonehouse-crate-%s" % project["id"],"поставить первый ящик в каменный склад",["build","what=crate","cells="+json.dumps([cell])],ok=r"placed [1-9]",done=done)


def deposit(ctx,rt):
    from routine import Deed
    from walking import approach
    import minemove
    move=minemove.active(profile(ctx.data,ctx.id))
    taking=minemove.wanted(ctx,move) if move else None
    here=ctx.pos()
    if move and here and math.dist([here[0],here[-1]],ctx.center())>200:
        return          # on the way to the new village: no store walk back (7 km is no walk)
    for code,n in ctx.bag():
        if not MINERALS.match(code): continue
        if taking is not None and taking.search(code): continue     # carried to the new village (minemove), not back in
        targets=stores(ctx,code)
        if not targets:
            if code.startswith("stone-"): yield from storage_need(ctx,rt,code)
            continue
        where=targets[0]["pos"]
        d=Deed("miner-store-"+code,"сдать %s ×%d" % (code,n),["store","what=="+code,"n=%d" % n,"pos="+json.dumps(where)],ok=r"^put [1-9]\d* items into the container",done=store_receipt(code),fail=store_failure(where),night=True)
        # From far: to the village centre first, not into the crate's own cell (e315: «505478 121 507990 is not a place to
        # stand», six failures and the walk set aside for 4 h) — the store order walks the last bit, doors and all.
        centre=ctx.center()
        goal=[centre[0],centre[-1]] if math.dist([where[0],where[-1]],[centre[0],centre[-1]])<40 else where
        yield approach(ctx,d,goal)


def provisions(ctx, rt, torches=2):
    """Prepare the shift from real stores/crafting before waiting for a smith's tools."""
    from routine import Deed, FOOD, from_store, want_once
    from walking import approach
    lit = ctx.count(r"^torch-.*-lit-")
    unlit = ctx.count(r"^torch-.*-extinct-")
    if lit < torches:
        d = from_store(ctx, "torch-basic-lit-up", 4)
        if d:
            yield d
            return
        if unlit:
            fire = ctx.done("campfire")
            if fire:
                if ctx.count(r"^firewood$") < 3:
                    d = from_store(ctx, "firewood", 6) or want_once(ctx, "firewood", 6, "зажечь шахтёрские факелы")
                    if d: yield d
                    return
                yield approach(ctx, Deed("miner-torch-light", "зажечь факелы у деревенского костра",
                    ["rest", "x=%d" % fire[0], "z=%d" % fire[-1], "r=8", "hours=0.15"], night=True), fire)
            return
        for item, need in (("stick", 4), ("drygrass", 8)):
            short = need-ctx.count(r"^"+item+"$")
            if short > 0:
                d = from_store(ctx, item, short) or want_once(ctx, item, short, "четыре шахтёрских факела")
                if d: yield d
                return
        yield Deed("miner-torches", "сделать четыре факела", ["craft", "what=torch-basic-extinct-up", "n=4"], ok=r"crafted [1-9]")
        return
    if ctx.count(FOOD.pattern) < 2:
        import stocks, homes
        for area in stocks.census(ctx.data).get("areas", []):
            if area.get("key") != "village-%s" % ctx.vid or time.time()-area.get("t", 0)>120: continue
            for s in area.get("stores", []):
                if homes.foreign(ctx, s.get("pos")): continue
                for code, n in (s.get("items") or {}).items():
                    # Portable food without bowls or cooking; prefer the real ready reserves.
                    if not re.match(r"^(redmeat-cured|bushmeat-cured|fish-cured|pickledvegetable-|vegetable-|fruit-)", code) or n < 2: continue
                    pos=s["pos"]
                    key="mine-food-"+",".join(map(str,pos))
                    if getattr(rt,"flag",lambda k,d: d)(key,0)>time.time(): continue
                    take={"do":"take","what":"="+code,"n":min(4,n),"pos":pos}
                    meta=next((st for st in ctx.view.get("stores",[]) if st.get("seal") and st.get("pos") and
                        all(abs(st["pos"][i]-pos[i]) <= (2 if i==1 else 3) for i in range(3))),None)
                    if meta:
                        from macros import sealed
                        steps=sealed(meta,[dict(take,optional=True)])
                    else:
                        steps=[{"do":"goto","x":pos[0],"y":pos[1],"z":pos[2],"near":2.5,"optional":True},take]
                    yield Deed("miner-food-"+code,"взять провизию и закрыть погреб",["seq","steps="+json.dumps(steps),"label=провизия шахтёра"],
                        ok=r"took [1-9]",night=True,fail=lambda r,c,msg,k=key:r.set_flag(k,time.time()+600))
                    return
        d = want_once(ctx, "food", 4, "провизия на шахтёрскую смену")
        if d: yield d


def required_tools(p):
    # A known stone quarry needs no density survey; the prospecting stage comes next.
    return ("pickaxe",) if p.get("active") and (p.get("goal") or {}).get("code","").startswith("stone-") else ("pickaxe","prospectingpick")


def _no_rest(character=None):
    """Rest is off — for everyone (mind.NEEDS_OFF) or for this character by the admin: no evening to leave the mine for."""
    try:
        import mind
        return mind.need_off(character.st if character is not None else None, "rest")
    except Exception:      # noqa: BLE001
        return False


def _late(h, nonstop=False, character=None):
    """The evening that sends the miner out of the mine and keeps it from going down (18–7, or the hour not known) — none
    while rest is off (mind.NEEDS_OFF, 12.11; 17.11: the night is for work too, the miner stays down)."""
    return not nonstop and not _no_rest(character) and (h is None or h>=18 or h<7)


def plan(ctx,rt):
    """The miner's deeds; with nonstop in miner.json (a test, 19.10: «уберём у Нарама весь отдых, пускай
    только копает») all of them by night too, and no evening, sleep, supper or character's needs."""
    nonstop=bool(profile(ctx.data,ctx.id).get("nonstop"))
    for d in _plan(ctx,rt,nonstop):
        if nonstop and d is not None:
            d.night=True
        yield d


def _plan(ctx,rt,nonstop=False):
    from routine import Deed, hunger, evening, supper_guest, want_once, from_store, FOOD, mind_of
    from walking import approach
    if not ctx.body() or time.time()-ctx.state().get("ts",0)>15: return
    p=profile(ctx.data,ctx.id)
    import minevisit
    minevisit.finish(ctx)
    visit=minevisit.active(ctx)
    resumed=p.get("resumeAt",0)>rt.flag("mine-resumed",0)
    if resumed:
        rt.set_flag("mine-blocked",None)
        rt.set_flag("mine-resumed",p["resumeAt"])
    m=next((m for m in p.get("mines",[]) if m["id"]==p.get("active")),None)
    import minespiral
    if resumed and m and m.get("kind")=="spiral" and minespiral.state(ctx,m).get("phase")=="blocked":
        # «шахтёр продолжить» after the cause is seen to: the stair goes on from where it stood.
        minespiral.update(ctx,m,lambda st:st.update(phase="descend",walkStops=0,mouthFails=0))
    spiral=bool(m and m.get("kind")=="spiral")
    state=mine_state(ctx,m) if m and not spiral else None
    pos=ctx.pos()
    walked=state["walked"] if state else []
    index=nearest_step(pos,walked)
    if spiral:
        underground=minespiral.underground(ctx,m)
    else:
        underground=bool(m and math.dist(pos,m["entrance"])<40 and
                         sum((pos[j]-(m["entrance"][j]+.5))*DIRECTIONS[m["direction"]][k] for k,j in enumerate((0,2)))>.6)
    b=ctx.body(); h=ctx.hour()
    character=None if nonstop else mind_of(ctx)
    tired=bool(character and character.st.get("needs",{}).get("rest",1)<.1)
    late=_late(h,nonstop,character)
    sick=b.get("hp",0)<.8*b.get("hpMax",15) or b.get("sat",0)<.3*b.get("satMax",1500)
    goal=p.get("goal") or {}
    carry=ctx.count(r"^"+re.escape(goal.get("code","___"))+"$")
    block=rt.flag("mine-blocked")
    view=rt.flag("mine-view") or {}
    supplied=ledger(ctx).get("delivered",{}).get(goal.get("code"),0)-goal.get("baseline",0)
    goal_done=bool(goal and supplied>=goal.get("n",64))
    import minemove
    moving=minemove.active(p)
    return_now=late or sick or tired or ctx.used()>=12 or carry>=goal.get("n",64)-supplied or block or rt.flag("mine-return") or not p.get("enabled") or goal_done or bool(moving)
    import minevillage
    help_job = minevillage.pending(ctx,rt) if not underground and p.get("enabled") and not (late or sick or tired or moving) else None
    if underground and spiral and minespiral.state(ctx,m).get("swapDug") and not sick:
        # A cell of the stair's copper taken and not yet filled: filled before anything else, a full bag or the evening
        # too (20.10 11:52 Нарам: the floor of step 52 dug, the bag full with its ore, up the stair with the hole left).
        yield from minespiral.swap(ctx,rt,m,minespiral.state(ctx,m))
        return
    if underground and return_now and spiral:
        yield minespiral.retreat(ctx,m)
        return
    if underground and return_now:
        target=walked[max(0,index-1)]
        yield Deed("miner-retreat","выйти по пройденным ступеням",["minestep","walk=true","pos="+json.dumps(target)],ok=r"^minestep walked",done=receipt,fail=failure,night=True,quiet=True)
        return
    if not underground:
        rt.set_flag("mine-return",False)
        import minecover, minesurvey
        # A full density report, rather than one nearby-node probe, fulfils this errand.
        if visit and p.get("enabled") and not (sick or tired or block or rt.flag("mine-evacuate")):
            first = list(minevisit.first_sample(ctx,rt))
            if first:
                yield from first
                return
        pit=minesurvey.state(ctx).get("pit")
        # Close the nearby trench before the normal end of a shift. Immediate danger
        # takes priority; keep its journal and return in daylight after recovery.
        if pit and not moving and not sick and not rt.flag("mine-evacuate") and (not (late or tired) or math.dist(pos,pit["origin"])<12):
            yield from minecover.plan(ctx,rt,close=late or tired or bool(block) or bool(help_job) or not p.get("enabled"))
            return
        if not sick and not rt.flag("mine-evacuate"):
            yield from minevillage.reports(ctx,rt)
        # A commissioned distant mine is a job too; never turn home merely
        # because its observed deposit lies beyond the ordinary survey radius.
        import minedevelop
        import roadplan
        # A commission or a winding stair being dug comes before the road crew's sections (19.10: «пусть начинает
        # винтовую шахту у меди» — Нарам went to road 607's embankment first); the road waits till the mine is closed.
        mine_first=bool(spiral or minedevelop.active(ctx) or moving)
        road_jobs=list(roadplan.plan(ctx,rt)) if p.get("enabled") and not (late or sick or tired or mine_first) else []
        far_without_job=not (visit or m or minedevelop.active(ctx) or road_jobs or moving) and math.dist([pos[0],pos[-1]],ctx.center())>400
        if (late or tired or sick or far_without_job or rt.flag("mine-evacuate")) and math.dist([pos[0],pos[-1]],ctx.center())>40:
            d=minesurvey.walk(ctx,"miner-home","вернуться с разведки к деревне",ctx.center(),fail=failure)
            d.night=True
            yield d
            return
        rt.set_flag("mine-evacuate",False)
        yield from hunger(ctx)
        if not nonstop:
            yield from supper_guest(ctx,rt)
        if character: yield from character.deeds(ctx,Deed)
        if b.get("sat",0)<.7*b.get("satMax",1500) and ctx.count(FOOD.pattern):
            yield Deed("miner-eat","поесть перед работой",["eat"],night=True,quiet=True)
        yield from deposit(ctx,rt)
        if moving:
            # Moving to another village with what he mined for it (minemove.py): that before any other work.
            yield from minemove.plan(ctx,rt,p)
            return
        if not nonstop:
            yield from evening(ctx,rt)
        if late or sick or tired: return
        # N has its own routine and never reaches routine.py's shared road hook.
        if road_jobs:
            yield from road_jobs
            return
        if help_job:
            yield from minevillage.help_plan(ctx,rt,help_job)
            return
    if spiral and minespiral.state(ctx,m).get("phase")=="blocked":
        # The stair stands (water, a hazard, no way): the mine stays the miner's, its reason in mine-blocked, till
        # «шахтёр продолжить» (19.10: closing it at once sent Нарам back to the road and lost the commission).
        return
    if spiral and minespiral.state(ctx,m).get("phase")=="done":
        # The stair is down to its bottom: the mine closed, the survey goes on.
        if not underground:
            minespiral.finish(ctx,rt,m)
        return
    if block or not p.get("enabled") or (goal_done and not visit): return
    if not underground and ctx.used()>=12:
        failure(rt,ctx,"перед выходом нужно освободить сумку: не менее пяти мест под добычу")
        return
    # Two lit torches to carry (one in hand in the dark), none to set.
    if not underground and (ctx.count(r"^torch-.*-lit-")<2 or ctx.count(FOOD.pattern)<2):
        yield from provisions(ctx,rt)
        return
    if spiral and not underground and rt.flag("mine-need-filler") and ctx.count(r"^soil-")<8:
        # A cave under the stair: soil to floor it, from the stores (never dug out of the village ground).
        d=from_store(ctx,"soil",16) or want_once(ctx,"soil",16,"шахтёру почва: заложить пустоты под ступенями шахты")
        if d: yield d
        else: failure(rt,ctx,"под ступенью шахты пещера, а почвы для пола нет ни в сумке, ни на складах")
        return
    if spiral and not underground and rt.flag("mine-need-stairfill") and ctx.count(minespiral.FILL)<4:
        # Ground blocks to put back where the copper of the stair's pillar or floors is taken (minespiral.swap): the
        # stores' packed dirt or soil. None to be had: that copper stays in the stair, the mine goes on.
        d=from_store(ctx,"packeddirt",8) or from_store(ctx,"soil",8) or want_once(ctx,"soil",8,"шахтёру земля: заложить места меди, выбитой из опор лестницы")
        if d:
            yield d
            return
        while minespiral.state(ctx,m).get("stairOre"):
            minespiral.drop_swap(ctx,m,"нечем заложить: ни земли, ни утоптанной земли на складах")
        rt.set_flag("mine-need-stairfill",None)
    if spiral and rt.flag("mine-need-tool"):
        # The stair met what a copper pickaxe does not take (quartz, coal in shale: tier 3): a stronger one first, from the
        # stores or the smith — never down again to the same block (19.10 sandbox: quartz at y 107 of the copper's stair).
        if ctx.count(STRONG_PICK):
            rt.set_flag("mine-need-tool",None)
        else:
            if not underground:
                d=from_store(ctx,"pickaxe-tinbronze",1) or from_store(ctx,"pickaxe-iron",1) or want_once(ctx,"pickaxe-tinbronze",1,
                    "шахтёру кирка крепче медной (бронзовая или железная): в шахте %s" % str(rt.flag("mine-need-tool"))[:120])
                if d: yield d
            return
    if spiral and not underground:
        rt.set_flag("mine-need-filler",None)
        rt.set_flag("mine-need-stairfill",None)
        rt.set_flag("mine-need-torches",None)
    for tool in (("pickaxe","prospectingpick") if visit else required_tools(p)):
        if not ctx.has(tool):
            # The tool itself by its code (prospectingpick-…), never what only has its name in it (20.10 13:43: the
            # prospecting pick's clay mold, toolmold-earthyorange-fired-prospectingpick, sent Нарам to two piles).
            from routine import store_tool
            d=store_tool(ctx,tool) or want_once(ctx,tool+"-copper",1,"шахтёру личный инструмент для разведки и добычи; рабочий инструмент соседа не забираю")
            import minedevelop
            if tool=="prospectingpick" and not visit and (spiral or minedevelop.active(ctx)):
                # 20.10: «если у Нарама не найдётся щупа, можно начать просто копать до дна карты, к примерному
                # слою залегания меди, наугад, может повезёт. А пока деревенские сделают щуп»: the winding stair goes on
                # down blind (the mod's node probes fail soft), the pick taken from the store or asked for once.
                if d:
                    yield d
                continue
            if d:
                yield d
            elif tool=="prospectingpick":
                import minesurvey
                yield from minesurvey.for_tools(ctx,rt)
            return
    if visit or not m:
        import minesurvey
        yield from minesurvey.plan(ctx,rt)
        return
    if spiral:
        # Stones of every rock the stair goes through go to the stores (deposit) — never thrown away; the mod sweeps all up.
        yield from minespiral.plan(ctx,rt,m)
        return
    if p.get("requireDensity", True):
        import minesurvey, minebuilding
        try:
            minesurvey.evidence_for(ctx.data,ctx.id,m["entrance"])
        except ValueError as e:
            failure(rt,ctx,str(e)); return
        if not minebuilding.ready(ctx,m):
            yield from minebuilding.plan(ctx,rt,m)
            return
    steps=blueprint(m)
    why=protected(ctx.data,[s["foot"] for s in steps]+[m["entrance"]])
    if why:
        failure(rt,ctx,why); return
    # Check capacity for the host rock before a new trip. No stone has to be thrown away.
    host=m.get("rock")
    if not host or not stores(ctx,"stone-"+host):
        yield from storage_need(ctx,rt,"stone-"+(host or "неизвестный"))
        return
    if not underground and math.dist(pos,[m["entrance"][0]+.5,m["entrance"][1],m["entrance"][2]+.5])>1.4:
        d=Deed("miner-entrance","дойти до устья",["goto","x=%g"%(m["entrance"][0]+.5),"y=%d"%m["entrance"][1],"z=%g"%(m["entrance"][2]+.5),"near=0.25"],done=receipt,fail=failure)
        yield approach(ctx,d,m["entrance"]); return
    if not view or time.time()-view.get("t",0)>10 or math.dist(pos,view.get("pos",[0,0,0]))>.7:
        yield Deed("miner-view","осмотреть открытые грани и проход",["mineview"],ok=r"^mineview ",done=receipt,fail=failure)
        return
    if view.get("risk"):
        failure(rt,ctx,view["risk"]); return
    # No torch is set in the dark: the miner holds a lit one (18.10: «нпс может не ставить факелы, он может
    # держать факел в руках, это хватит для ролеплея»; the mod takes it into the left hand).
    progress=len(walked)-1
    if index<progress:
        target=walked[index+1]
        yield Deed("miner-advance","по пройденной части шахты",["minestep","walk=true","pos="+json.dumps(target)],ok=r"^minestep walked",done=receipt,fail=failure)
        return
    if progress>=len(steps):
        rt.set_flag("mine-return",True)
        rt.set_flag("mine-blocked",{"at":time.time(),"why":"Участок пройден: сдать добытое, затем выбрать продолжение по открытым граням/щупу"})
        return
    step=steps[progress]
    seen={tuple(c["pos"]):c for c in view.get("cells",[])}
    for target in step["cells"]:
        cell=seen.get(tuple(target))
        if cell:
            if not cell.get("natural") or not cell.get("reach"):
                failure(rt,ctx,"план упёрся в недоступный или искусственный блок"); return
            yield Deed("miner-cut","пройти одну клетку забоя",["minestep","pos="+json.dumps(target)],ok=r"^minestep (mined|already clear)",done=receipt,fail=failure)
            return
    if step["foot"] not in view.get("steps",[]):
        failure(rt,ctx,"в следующей ступени не подтверждены пол и три блока просвета"); return
    yield Deed("miner-step","проверенная ступень вперёд",["minestep","walk=true","pos="+json.dumps(step["foot"])],ok=r"^minestep walked",done=receipt,fail=failure)
