"""Persistent straight roads: local observations and receipts, one short section at a time.

A line is an intention, never evidence that unseen terrain is passable. Native
road guards still protect structures, crops, water and steep ground.
"""
import json
import math
import re
import time

import roads
import village
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)
import walking

LENGTH = 8
SURFACES = ("packeddirt", "stonepath-free")     # a road's paving (architect v2: a main street of stone)
STONES_A_BLOCK = 4                              # a stone path block: 4 loose stones and soil (recipes/grid/stonepath.json)


def surface(r):
    s = (r or {}).get("surface")
    return s if s in SURFACES else "packeddirt"


def short_of_paving(ctx, r):
    """The paving's stock this resident carries is too little for a section (packed earth: soil or the blocks; a stone
    path: the stones), or None when there is enough."""
    if surface(r) == "stonepath-free":
        return None if ctx.count(r"^stonepath-free$") + ctx.count(r"^stone-") // STONES_A_BLOCK >= 4 else "stone"
    return None if ctx.count(r"^packeddirt$") + ctx.count(r"^soil-") >= 6 else "packeddirt"


def supply_paving(ctx, r):
    """A deed bringing the paving's stock: the stones from the stores (a village's own; asked of the neighbours when none),
    or packed earth as before."""
    import sitework
    if surface(r) == "stonepath-free":
        return sitework.request(ctx, "stone", 32, "камни на каменную дорогу")
    return sitework.supply(ctx, "packeddirt", 12)


def split(a, b):
    n = max(1, math.ceil(math.dist(a, b) / LENGTH))
    return [[round(a[j] + (b[j]-a[j])*i/n) for j in range(2)] for i in range(n+1)]


def create(data, bot, start, end, width=2, title=None, preparation=True):
    for p in (start, end):
        if len(p) != 2 or any(type(v) is not int or abs(v)>30_000_000 for v in p):
            raise ValueError("нужны координаты x,z целыми числами")
    if not 1 <= width <= 3 or not 2 <= math.dist(start,end) <= 2048:
        raise ValueError("ширина 1–3, длина 2–2048 м; более дальние дороги — отдельными заказами")
    board = village.load(data)
    vid = village.place_of(board, bot)
    view = village._place(board, vid)
    # Repeating an order must not erase already completed sections.
    for p in view.get("projects",[]):
        r = p.get("road") or {}
        if r.get("start")==start and r.get("end")==end and r.get("width")==width and p.get("state")!="dropped":
            return p["id"]
    for r in roads.footprints(data):
        if walking.intersects(start, end, r, padding=width//2):
            raise ValueError("прямая пересекает постройку %s; выбери выход деревни снаружи, линия не изменена" % (r,))
    import worklines
    builders = [int(k) for k,m in village.residents(board, vid).items() if worklines.line_of(data, int(k), member=m)=="C"]
    # (no roles: whoever orders it leads it, else one at building now; 23.11.2026 architect v2: «нужен плотник»
    # kept every road off a village of souls)
    builder = bot if bot in builders or not builders else min(builders)
    import roadplan
    road=dict(start=start,end=end,width=width,points=split(start,end),index=0,receipts=[])
    if preparation:road['preparation']=roadplan.initial()
    return village.project_add(data, vid, bot, "road", title or "Прямая дорога к %s,%s" % tuple(end),
        why="Порученная дорога: осмотр и подготовка по участкам, затем покрытие; не считать неизвестный рельеф препятствием.",
        prio=1, near=end, builder=builder, state="build",
        road=road)


def village_road(data, vid, start, end, width=2, title=None, why=None, street=None, paving=None):
    """A road the village wants, nobody's yet (architect v2, 23.11.2026: a street of the architect's layout, a path from a
    door to it): the first resident free for it takes it (`plan`: «взять дорогу деревни»), then surveys, clears and paves
    it section by section as any ordered road. The same line again — that road's id. Raises ValueError with the reason."""
    for p in (start, end):
        if len(p) != 2 or any(type(v) is not int or abs(v) > 30_000_000 for v in p):
            raise ValueError("нужны координаты x,z целыми числами")
    if not 1 <= width <= 3 or not 2 <= math.dist(start, end) <= 2048:
        raise ValueError("ширина 1–3, длина 2–2048 м")
    board = village.load(data)
    view = village._place(board, vid)
    for p in view.get("projects", []):
        r = p.get("road") or {}
        if r.get("start") == start and r.get("end") == end and r.get("width") == width and p.get("state") != "dropped":
            return p["id"]
    for r in roads.footprints(data):
        if walking.intersects(start, end, r, padding=width // 2):
            raise ValueError("прямая %s → %s пересекает постройку %s" % (start, end, r))
    import roadplan
    road = dict(start=start, end=end, width=width, points=split(start, end), index=0, receipts=[],
                preparation=roadplan.initial())
    road["preparation"]["smooth"] = roadplan.smooth_info(start, end)     # (over the land, gently: roadplan.smooth_profile)
    if street:
        road["street"] = street
    if paving in SURFACES and paving != "packeddirt":
        road["surface"] = paving
    return village.project_add(data, vid, "деревня", "road", title or "Дорога к %s,%s" % tuple(end),
                               why=why or "Улица деревни по разметке: осмотр и подготовка по участкам, затем покрытие.",
                               prio=2, near=end, builder=None, state="build", who="деревня", road=road)


def _free_road(ctx):
    """A road of the village nobody leads yet, nearest first; None when this resident leads one already."""
    mine = free = None
    here = ctx.pos() if callable(getattr(ctx, "pos", None)) else None
    best = None
    for p in village.projects(ctx.view):
        r = p.get("road")
        if not r or p.get("state") in ("done", "dropped"):
            continue
        if p.get("builder") == ctx.id:
            mine = p
        elif p.get("builder") is None:
            d = math.dist([here[0], here[-1]], r["points"][min(r.get("index", 0), len(r["points"]) - 1)]) if here else 0
            if best is None or d < best:
                best, free = d, p
    return None if mine else free


def take_deed(ctx, rt):
    """«взять дорогу деревни» — the free road made this resident's (in the deed: a look changes nothing)."""
    from routine import Deed
    p = _free_road(ctx)
    if p is None:
        return None

    def take(c, pid=p["id"]):
        def fn(b):
            for _, v in village._places(b):
                for q in v.get("projects", []):
                    if q["id"] == pid and q.get("builder") is None:
                        q["builder"] = c.id
                        return True
            return False
        village._change(c.data, fn)
    return Deed("roadwork-take-%d" % p["id"], "взять дорогу деревни: %s" % p.get("title"), fn=take, night=True)


def current(data, pid):
    return next((p for _,v in village._places(village.load(data)) for p in v.get("projects",[]) if p["id"]==pid),None)


def change(data, pid, fn):
    def edit(board):
        for _,v in village._places(board):
            for p in v.get("projects",[]):
                if p["id"]==pid and p.get("state") not in ("done","dropped"):
                    fn(p, p["road"])
                    return
    village._change(data, edit)


def describe(p):
    r=p["road"]; n=len(r["points"])-1; i=r["index"]
    text="%s. %s: покрыто %d/%d участков, ~%d/%d м; %s" % (
        p["id"],p["title"],i,n,round(math.dist(r["start"],r["points"][i])),round(math.dist(r["start"],r["end"])),p["state"])
    if not r.get('pave',True):
        cleared=(r.get('preparation') or {}).get('cursor',0)
        text='%s. %s: расчистка без покрытия, ~%d/%d м; %s'%(p['id'],p['title'],round(math.dist(r['start'],r['points'][cleared])),round(math.dist(r['start'],r['end'])),p['state'])
    import roadplan
    text+=roadplan.brief(p)
    current=(r.get('preparation') or {}).get('cursor',i) if (r.get('preparation') or {}).get('phase')=='clear' or not r.get('pave',True) else i
    if current<n and p.get('state')!='done':
        text+="; текущий участок %s → %s" % (r["points"][current],r["points"][current+1])
    if r.get("blocked"):
        text+="; препятствие: "+r["blocked"]["why"]
    if r.get("observation"):
        text+="\nПоследний местный осмотр (земля сверху, не подземная руда):\n"+r["observation"]["text"]
    return text


def receipt(pid, index, phase):
    def apply(rt, ctx, msg):
        problem = None
        def edit(p,r):
            nonlocal problem
            if not r.get('pave',True):return
            if r["index"]!=index: return  # late duplicate receipt after a restart
            now=time.time()
            if phase=="map" and (msg or "").startswith("map:"):
                r["observation"]={"index":index,"at":now,"text":msg}
                return
            if phase=="build" and roads.complete(msg):
                r["receipts"].append(dict(index=index,at=now,text=msg))
                r["index"]+=1
                r.pop("blocked",None)
                r.pop("observation",None)
                p["note"]="проверено участков %d/%d" % (r["index"],len(r["points"])-1)
                if r["index"]==len(r["points"])-1:
                    p.update(state="done",tdone=round(now))
                return
            why=(msg or "нет подтверждения результата")[-1200:]
            tree=re.search(r"road blocked by a tree at (-?\d+),(-?\d+)",why)
            r["blocked"]={"why":why,"at":now,"phase":phase,"from":ctx.pos()}
            if "ran out of packeddirt" in why or "ran out of stonepath" in why:
                r["blocked"]["materials"]=True
            if tree:
                r["blocked"]["tree"]=[int(tree[1]),int(tree[2])]
            problem="Дорога %s, участок %d: %s. Осмотр и остаток: дорога %s. " % (pid,index+1,why,pid)
            if tree:
                problem+="Нужна рубка дерева на трассе; распорядок назначит лесоруба."
            elif "stairs or a ramp" in why:
                problem+="Нужен план ступеней/среза пригорка в этом месте по местному map h=true, затем workplan. Цель дороги не меняй. После подготовки: дорога продолжить %s." % pid
            else:
                problem+="Проверь точное препятствие, после исправления: дорога продолжить %s. Отказ этого участка не означает непроходимость всей дороги." % pid
        change(ctx.data,pid,edit)
        if problem and hasattr(rt,"ask"):
            rt.ask(None,important=True,text=problem)
    return apply


def reopen(data,pid):
    def edit(p,r):
        r.pop("blocked",None)
        r.pop("observation",None)
        import roadplan
        roadplan.reopen(r)
    change(data,pid,edit)


def plan(ctx,rt):
    from routine import Deed
    took = take_deed(ctx, rt)                 # (a road of the village nobody leads: this one takes it first)
    if took is not None:
        yield took
        return
    for p in village.projects(ctx.view):
        r=p.get("road")
        if not r or p.get("builder")!=ctx.id: continue
        if not r.get('pave',True):continue
        if r.get('preparation'):
            import roadplan
            yield from roadplan.paving(ctx,rt,p)
            continue
        blocked=r.get("blocked") or {}
        if blocked.get("materials"):
            if short_of_paving(ctx, r) is None:
                yield Deed("roadwork-supplied-%d"%p["id"],"продолжить дорогу с пополненным запасом",
                           fn=lambda c,pid=p["id"]:reopen(c.data,pid),night=True)
            else:
                d = supply_paving(ctx, r)
                if d is not None:
                    yield d
            return
        if blocked:continue
        i=r["index"]
        if i>=len(r["points"])-1: continue
        a,b=r["points"][i:i+2]; key="roadwork-%d-%d-" % (p["id"],i)
        if math.dist([ctx.pos()[0],ctx.pos()[-1]],a)>6:
            yield Deed(key+"approach","подойти к началу участка дороги",["travel","%d,%d"%tuple(a)],
                       fail=receipt(p["id"],i,"approach"))
            return
        observed=r.get("observation") or {}
        if observed.get("index")!=i or time.time()-observed.get("at",0)>120:
            area=[min(a[0],b[0])-3,min(a[1],b[1])-3,max(a[0],b[0])+3,max(a[1],b[1])+3]
            yield Deed(key+"map","осмотреть следующий участок дороги и высоты",
                ["map","area="+json.dumps(area),"h=true"],ok=r"^map:",
                done=receipt(p["id"],i,"map"),fail=receipt(p["id"],i,"map"),quiet=True)
            return
        # The native skill digs its own soil, crafts paving and accounts for
        # existing cells. Partial DONE must keep the same frontier.
        yield Deed(key+"build","проложить участок прямой дороги",
            ["road","path="+json.dumps([a,b]),"width=%d"%r["width"],"what="+surface(r)],
            done=receipt(p["id"],i,"build"),fail=receipt(p["id"],i,"build"))
        return


def help_plan(ctx,rt):
    from routine import Deed
    import roadplan
    yield from roadplan.plan(ctx,rt)
    # One named worker per tree, never several bodies chopping the same trunk.
    workers=sorted(int(k) for k in ctx.members if str(k).isdigit() and worklines.ctx_line(ctx, int(k))=="W")
    for p in village.projects(ctx.view):
        r=p.get("road") or {}; block=r.get("blocked") or {}; tree=block.get("tree")
        worker=workers[0] if workers else p.get("builder")
        if not tree or worker!=ctx.id or block.get("helpFailed"): continue
        i=r["index"]; prefix="roadwork-%d-%d-"%(p["id"],i)
        if math.dist(ctx.pos()[::2],tree)>10:
            yield Deed(prefix+"treewalk","подойти к дереву на трассе",["travel","%d,%d"%tuple(r["points"][i])],
                       fail=help_receipt(p["id"],i,False))
        elif ctx.has("axe"):
            yield Deed(prefix+"chop","освободить трассу дороги от дерева",
                ["chop","x=%d"%tree[0],"z=%d"%tree[1],"r=2"],ok=r"felled|chopped|cut down",
                done=help_receipt(p["id"],i,True),fail=help_receipt(p["id"],i,False))
        return


def help_receipt(pid,index,good):
    def apply(rt,ctx,msg):
        def edit(p,r):
            if r["index"]!=index or not (r.get("blocked") or {}).get("tree"):return
            if good:
                r.pop("blocked",None);r.pop("observation",None)
            else:
                r["blocked"].update(helpFailed=True,why="рубка/подход: "+(msg or "нет результата"))
        change(ctx.data,pid,edit)
    return apply


def recover(job,good):
    import roadplan
    prepared=roadplan.recover(job,good)
    if prepared is not None:return prepared
    match=re.fullmatch(r"roadwork-(\d+)-(\d+)-(approach|map|build|treewalk|chop)",job.get("key", ""))
    if not match:return None
    pid,i,phase=int(match[1]),int(match[2]),match[3]
    if phase in ("treewalk","chop"):
        return help_receipt(pid,i,good) if phase=="chop" or not good else None
    return receipt(pid,i,phase) if phase!="approach" or not good else None
