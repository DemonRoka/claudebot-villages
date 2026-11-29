"""A shallow stair trench for a probe, then restore the excavated soil.

Every intent is durable before dispatch. A failed/replayed dig is restored too; native
restore verifies the actual block and never replaces somebody else's construction.
"""
import json
import math
import re
import time

import minework as mw
import minesurvey as ms

COVER=re.compile(r"^(soil-|forestfloor-|gravel-)")
CLUTTER=re.compile(r"^(fern-|tallgrass-|loosestick-)")
# Layers with no block to dig: snow lies in the cell over the ground (22.10 live, winter: «на пути раскопа неподходящий блок:
# snowlayer-3» closed Горазд's first pit at the base, the ground of that column a block lower than his stand).
SNOW=re.compile(r"^snowlayer")
# What lies loose on the ground and falls in the game when the block under it goes (UnstableFalling): the mod cuts no
# block with one of these over it — «remove loose overhang from the top first» (22.10 18:25 live: a flint lying on the
# cell, after the snow had been swept). Swept off before the pit with the general dig (flints and stones to the bag).
LOOSE_TOP="snowlayer|looseflints|loosestones|loosestick|looseores|bonyremains"
LIGHT=re.compile(r"^(snowlayer|tallgrass|fern|flower|loose|wildvine|tallplant|smallberry|mushroom)")


def solid(cell):
    """A block a body does not go through: seen, and not snow, grass, a flower or something loose."""
    return bool(cell) and not LIGHT.match(cell.get("code",""))
# Dangers at a cell (Mineshaft.cs MineHazard) no tidying over it takes away — unlike a loose stick's «overhang» (e397).
LASTING=re.compile(r"fluid|unstable rock")
DEPTH=6     # steps of the stair trench: soil and gravel over the rock deeper than four (19.10 the gravel by the Бор)


def clutter(view,pos):
    return next((c for c in view.get("cells",[]) if c.get("reach") and CLUTTER.match(c.get("code",""))
                 and c["pos"] in (pos,[pos[0],pos[1]+1,pos[2]])),None)


# (not «loose overhang»: a snow layer over the cell says that too — snow is swept off, it is no gravel)
SLIDE=re.compile(r"sideways slide|terrain is already falling")


def close_pit(ctx,s,why):
    s["pit"].update(closing=True,why=why)
    if SLIDE.search(str(why)) and ms.scouting(ctx):
        s["falling"]=True           # loose ground here (seen by the look, not by a refused cut): the next pit in terraces
    ms.save(ctx,s)


def material(code):
    if code.startswith("forestfloor-"):return "soil-low-none"
    if code.startswith("soil-"):return "soil-"+code.split("-")[1]+"-none"
    return code


def allowed(ctx,cell):
    code=cell.get("code","")
    return bool(COVER.match(code) and cell.get("cover",True) and not cell.get("breakRisk") and
                (not code.startswith("gravel-") or mw.profile(ctx.data,ctx.id).get("uncoverGravel")))


def prepare(ctx,rt,view,s):
    """Real cohesive soil for bridging the rock sample void under loose backfill."""
    from routine import from_store,want_once
    if not mw.profile(ctx.data,ctx.id).get("uncoverGravel"):return
    scout=ms.scouting(ctx)
    # (the scout fills a probe's hole under gravel with gravel — backfill voids —, and the mod wants one block of soil carried
    # to dig gravel at all: one is his need)
    need=(1 if scout else max(1,3-len(s.get("samples",[]))))-ctx.count(r"^soil-")
    if need<=0:
        if s.pop("gettingBackfill",None):
            s.pop("needsBackfill",None)
            ms.save(ctx,s)
        return
    if not s.get("gettingBackfill") and not s.get("needsBackfill") and not any(c.get("reach") and c.get("code","").startswith("gravel-") and
                                            allowed(ctx,c) for c in view.get("cells",[])):return
    s["gettingBackfill"]=True
    ms.save(ctx,s)
    if math.dist([ctx.pos()[0],ctx.pos()[-1]],ctx.center())>60:
        yield ms.walk(ctx,"miner-survey-backfill-home","вернуться за землёй для закрытия проб под гравием",ctx.center(),fail=mw.failure)
        return
    if scout:
        import prospector
        deed=prospector.soil_from_store(ctx) or want_once(ctx,"soil-medium-none",prospector.SOIL,
            "%s: немного земли — без неё гравий над камнем не копают (засыпать пробы под гравием)" % ctx.name(ctx.id))
        if deed:yield deed
        return
    deed=from_store(ctx,"soil-low-none",need) or want_once(ctx,"soil-low-none",need,"шахтёру запас для закрытия проб под гравием без осыпи")
    if deed:yield deed


FALLING=re.compile(r"^(gravel-|sand-)")
# From the eyes to a cell's middle: the mod's Reach 4.5 less where goto may leave him off the stand's middle — the pit takes
# him for there within .65 (22.10 live: «arrived» half a block off a terrace's rim place, «не достать видимую клетку»).
REACH=3.85


def depth_of(ctx,s):
    if ms.scouting(ctx):
        import prospector
        return prospector.pit_depth(ctx,s)
    return DEPTH


def reach(stand,p):
    return math.dist([stand[0]+.5,stand[1]+1.6,stand[2]+.5],[p[0]+.5,p[1]+.5,p[2]+.5])<=REACH


def terrace(here,d,depth):
    """A pit in terraces for gravel (the scout's, 22.10): an upside-down step pyramid whose bottom cell is `depth` blocks down,
    `depth` blocks from where he stands — every wall a step of one, so nothing loose has an empty side and an empty cell
    under that side (the mod's MineHazard «sideways slide»; a stair one block wide slid in from its walls at its second
    step). Each layer is cut whole from the top down, from the ring of the layer above or from a cell of its own already
    cut; (cells, stands) in the order they are dug."""
    c=[here[0]+depth*d[0],here[2]+depth*d[1]]
    cells,stands=[],[]
    for j in range(1,depth+1):
        w=depth-j
        y=here[1]-j
        ring=[[c[0]+u,y+1,c[1]+v] for u in range(-w-1,w+2) for v in range(-w-1,w+2) if max(abs(u),abs(v))==w+1]
        layer=sorted(([c[0]+u,y,c[1]+v] for u in range(-w,w+1) for v in range(-w,w+1)),
                     key=lambda p:(-max(abs(p[0]-c[0]),abs(p[2]-c[1])),math.atan2(p[2]-c[1],p[0]-c[0])))
        cut=[]
        last=stands[-1] if stands else list(here)
        for p in layer:
            options=[r for r in ring if reach(r,p)]+[q for q in cut if reach(q,p) and q!=p]
            if not options:
                return None,None
            # The stand he is on already when it reaches, else the nearest one to it.
            stand=last if last in options else min(options,key=lambda r:(math.dist(r,last),math.dist(r,p)))
            cells.append(p)
            stands.append(stand)
            cut.append(p)
            last=stand
    return cells,stands


def start(ctx,view,s):
    # A shovel, or bare hands without one (19.10: «прокопать лопатой или руками мягкие блоки»: Нарам had no
    # shovel, dug no pit, and gave up every place without bare rock in reach).
    if not mw.profile(ctx.data,ctx.id).get("uncover"):return False
    scout=ms.scouting(ctx)
    here=[math.floor(v) for v in ctx.pos()]
    seen={tuple(c["pos"]):c for c in view.get("cells",[])}
    directions=list(mw.DIRECTIONS.values())
    centre=s.get("spot") or (ms.chunk_center(s["chunk"]) if s.get("chunk") else None)
    if centre and not s.get("samples"):
        directions.sort(key=lambda d:math.dist([here[0]+d[0],here[2]+d[1]],centre))
    depth=depth_of(ctx,s)
    no=[]           # why no pit on each side (the scout's s["noPit"]: the panel and the engineer read it)
    if scout:
        import prospector
        effort=prospector.effort(s)
        yard=prospector.yard(ctx.data,ctx.id)
    for dx,dz in directions:
        b=[here[0]+dx,here[1]-1,here[2]+dz]
        cells=[]
        stands=[]
        top=seen.get(tuple(b),{})
        shape="stair"
        if scout and (FALLING.match(top.get("code","")) or s.get("falling") or effort.get("terraces")):
            # Gravel (or a slide met in this chunk before): the terraced pit, as deep as the gravel over the rock runs
            # here (22.10: 2–3 blocks east of the base, 6 at most).
            import prospector
            shape="terrace"
            cells,stands=terrace(here,(dx,dz),prospector.terrace_depth(s))
            if not cells:
                no.append("уступы: нет ступеней");continue
            # Its rim flat: no seen block where he is to stand on it, the top layer seen as cover.
            rim=[st for st in stands if st[1]==here[1]]
            if any(tuple(st) in seen and not (SNOW.match(seen[tuple(st)].get("code","")) or CLUTTER.match(seen[tuple(st)].get("code","")))
                   for st in rim):
                no.append("уступы: край не пуст");continue
            # ...and level: the ground under every place on its rim seen solid at his own feet's level (22.10 live, a
            # terrace on a slope by the base: a rim place a block lower, «не достать видимую клетку раскопа»).
            if any(not solid(seen.get((st[0],st[1]-1,st[2]))) for st in rim if list(st)!=list(here)):
                no.append("уступы: край не на твёрдом");continue
        else:
            for d in range(1,depth+1):
                for cut in range(1,d+1):
                    cells.append([here[0]+d*dx,here[1]-cut,here[2]+d*dz])
                    stands.append([here[0]+(d-1)*dx,here[1]-d+1,here[2]+(d-1)*dz])
            if scout and any(solid(seen.get((here[0]+d*dx,y,here[2]+d*dz))) for d in range(1,depth+1)
                             for y in (here[1],here[1]+1)):
                # The ground rises that way: its block over a cut step stays as a roof no step goes under (22.10 live,
                # a slope by the base: «no way there even with steps» to the second step, the ground a block higher).
                no.append("лестница: земля выше");continue
        if b in s.get("covered",[]):
            no.append("сторона уже испробована");continue
        # The scout's later samples may lie past the chunk's edge (the reading is the chunk of the first one; the others only
        # within 16 m of it — sample_cells), so his pits for them too.
        if (not scout or not s.get("samples")) and any(not ms.in_chunk(p,s) for p in cells):
            no.append("за краем чанка");continue
        ref=cells[-1] if shape=="terrace" else b        # where its rock will be: a terrace's bottom
        if any(math.dist(ref,p)<5 or math.dist(ref,p)>13 for p in s.get("samples",[])):
            no.append("не 5–13 м от проб");continue
        first=seen.get(tuple(b),{})
        if first.get("code","").startswith("gravel-") and not mw.profile(ctx.data,ctx.id).get("uncoverGravel"):
            no.append("гравий не разрешён");continue
        can_tidy=clutter(view,b) and (COVER.match(first.get("code","")) or CLUTTER.match(first.get("code","")))
        # Grass over it is tidied, water by it stays (19.10 22:5x Нарам by the marsh of the Бор: e397).
        if not first.get("reach") or LASTING.search(first.get("breakRisk") or "") or not (allowed(ctx,first) or can_tidy):
            no.append("первая клетка: %s %s %s"%(first.get("code","не видна"),"" if first.get("reach") else "не достать",first.get("breakRisk") or ""));continue
        if first.get("code","").startswith("gravel-") and ctx.count(r"^soil-")<(1 if scout else max(1,3-len(s.get("samples",[])))):
            no.append("нет земли для гравия");continue
        why=mw.protected(ctx.data,[here]+cells)
        if why:
            no.append(why);continue
        if scout and any(prospector.in_yard(ctx.data,ctx.id,p,yard) for p in [here]+cells):
            no.append(prospector.YARD);continue
        s["pit"]={"origin":here,"cells":cells,"stands":stands,"index":0,"removed":[],"materials":{},"closing":False,"at":time.time()}
        if scout:
            # filled back from the stands it was dug from (backfill below); `first`: this side, not to be dug again
            s["pit"].update(shape=shape,back=True,first=b)
            if shape=="stair":s["pit"]["dir"]=[dx,dz]
        s.pop("noPit",None)
        ms.save(ctx,s)
        return True
    if scout:
        s["noPit"]=no[:6]
        ms.save(ctx,s)
    return False


DRIFT=4         # cells of a passage on along the rock to the next sample (the pick wants its samples 4 m apart)


def drift(pit,pos,data=None,bot=None):
    """The scout's stair through soil, its sample taken from the rock under its bottom: a passage on in the same direction
    along the rock, two blocks high, DRIFT cells, its last floor the next sample — not the pit filled and another dug 5–13 m
    off for each of the three samples (22.10: a chunk took three pits, ~1.5 min each with the filling). Soil holds a roof;
    gravel does not (the mod refuses its cut: the pit then closes as ever). False: no passage from this sample."""
    if not pos or not pit.get("dir") or pit.get("shape")!="stair" or pit.get("drifts",0)>=2:
        return False
    above=[pos[0],pos[1]+1,pos[2]]
    if above not in pit["removed"]:
        return False                # not the floor under a dug cell (a sample from the wall): no passage from there
    dx,dz=pit["dir"]
    keep=pit["index"]
    cells,stands=pit["cells"][:keep],pit["stands"][:keep]
    # The first cells from the step the cell over the sample was cut from (that cell's floor is the sample's hole now),
    # the next ones each from the passage's cell before it.
    prev=pit["stands"][pit["cells"].index(above)] if above in pit["cells"] else above
    for k in range(1,DRIFT+1):
        foot=[above[0]+k*dx,above[1],above[2]+k*dz]
        for c in ([foot[0],foot[1]+1,foot[2]],foot):    # the head's block first, then the feet's
            if c not in pit["removed"]:
                cells.append(c)
                stands.append(prev)
        prev=foot
    new=cells[keep:]
    if data and (mw.protected(data,new) or (bot is not None and any(_in_yard(data,bot,c) for c in new))):
        return False                # toward a building or into the base's yard (22.10 16:25 live): a new pit instead
    pit.update(cells=cells,stands=stands,drifts=pit.get("drifts",0)+1)
    return True


def _in_yard(data,bot,p):
    import prospector
    return prospector.in_yard(data,bot,p)


def backfill(pit):
    """The cell to fill back next and the stand to fill it from, for a pit filled the way it was dug (the scout's): the last
    dug first, from the stand it was dug from — a stair deeper than five, or a terrace, is out of reach from the rim
    (PlaceReach 9: 6 down and 6 out is 9.3), and its lower cells are filled before the upper ones. (pos, stand) or None."""
    for v in pit.get("voids",[]):
        if not v.get("done"):
            return v["pos"],v["stand"]
    restore=pit["removed"]+([pit["pending"]] if pit.get("pending") and pit["pending"] not in pit["removed"] else [])
    if not restore:return None
    order={tuple(p):i for i,p in enumerate(pit["cells"])}
    pos=max(restore,key=lambda p:(order.get(tuple(p),-1),-p[1]))
    i=order.get(tuple(pos))
    return pos,(pit["stands"][i] if i is not None else pit["origin"])


def receipt(rt,ctx,msg):
    if msg.startswith("prospect "):
        ms.receipt(rt,ctx,msg)
    else:
        mw.receipt(rt,ctx,msg)
    s=ms.state(ctx)
    pit=s.get("pit")
    if not pit:return
    near=re.search(r"next to (-?[\d.]+) (-?[\d.]+) (-?[\d.]+), where one cannot stand",msg)
    if near:
        # The place asked is no place to stand, the mod stood the body beside it: as near as it gets (e465). The goal
        # comes back as it was asked, the middle of the cell («511859.5 125 511636.5»).
        pit["standNear"]=[math.floor(float(v)) for v in near.groups()]
        ms.save(ctx,s)
        return
    hit=re.match(r"minestep (cleared|restored) (-?\d+) (-?\d+) (-?\d+)",msg)
    if hit:
        pos=list(map(int,hit.groups()[1:]))
        if hit[1]=="cleared":
            if pos not in pit["removed"]:pit["removed"].append(pos)
            pit["index"]=max(pit["index"],pit["cells"].index(pos)+1)
            pit["afterDigStand"]=pit["stands"][pit["cells"].index(pos)]
            pit.pop("pending",None)
        else:
            pit["removed"]=[p for p in pit["removed"] if p!=pos]
            if pit.get("pending")==pos:pit.pop("pending",None)
            if pit.get("restoring")==pos:pit.pop("restoring",None)
            for v in pit.get("voids",[]):
                if v["pos"]==pos:v["done"]=True
    if msg.startswith("prospect "):
        result=json.loads(msg[9:])
        if result.get("mode")=="density" and result.get("samplesNeeded",0)>0 and drift(pit,result.get("pos"),ctx.data,ctx.id):
            ms.save(ctx,s)          # the next sample from this pit: a passage on along the rock (drift)
            return
        pit.update(closing=True,why="проба взята")
        loose=[m for m in pit.get("materials",{}).values() if FALLING.match(m)]
        if pit.get("back") and loose:
            # The sample's hole under gravel (the pick breaks the block, nothing drops): filled first, with the pit's own
            # gravel — on the rock under it gravel lies still — so the gravel put back over it has its floor (the mod's
            # restore wants firm soil to bridge a hole under gravel, and the scout's soil is a block or two).
            pos=json.loads(msg[9:]).get("pos")
            here=[math.floor(v) for v in ctx.pos()]
            if pos:pit.setdefault("voids",[]).append({"pos":pos,"stand":here,"what":loose[-1]})
    ms.save(ctx,s)


def there(ctx,pit,cell):
    """Standing on cell — or beside it, when the mod said one cannot stand on it (22.10 21:05 e465: Горазд's «вернуться на
    ступень для осмотра дна», goto to 511859 125 511636, «next to …, where one cannot stand», done, and the same deed again
    six times in eight seconds: the distance to the cell itself stayed over .65)."""
    d=math.dist(ctx.pos(),[cell[0]+.5,cell[1],cell[2]+.5])
    return d<=.65 or (pit.get("standNear")==[int(cell[0]),int(cell[1]),int(cell[2])] and d<=1.6)


def handled(rt,key):
    # The failure was the pit's own next step, not a failure of the deed: the routine counts no streak of it (the hook's
    # «progress», routine._failed). 19.10 22:42 Нарам: the look round the rim came as the fourth failure in a row and set
    # the restoring aside for an hour, the cell left open as the fifth — for two hours, the next pit's restoring with it.
    fails=getattr(rt,"st",{}).get("fails")
    if isinstance(fails,dict):fails[key]=0


def failure(rt,ctx,msg):
    rt.set_flag("mine-view",None)
    s=ms.state(ctx)
    pit=s.get("pit")
    if pit:
        msg=str(msg)
        void=next((v for v in pit.get("voids",[]) if v["pos"]==pit.get("restoring") and not v.get("done")),None)
        if void:
            # The sample's hole not filled (no gravel to hand, or the cell changed): left as it is, the pit filled on.
            void.update(done=True,left=msg[:160])
            pit.pop("restoring",None)
            ms.save(ctx,s)
            handled(rt,"miner-cover-restore")
            return
        if "uncollected drops" in msg and pit.get("pending"):
            # The block came off, its drop did not come to the bag (19.10 22:15 Нарам: the top of the fifth column, cut
            # from the bottom three blocks below, fell onto the rim out of reach): out by the stair, picked up from the
            # rim, then on — the cell is dug, not to be cut again nor left out of the restoring.
            pos=pit.pop("pending")
            if pos not in pit["removed"]:pit["removed"].append(pos)
            if pos in pit["cells"]:pit["index"]=max(pit["index"],pit["cells"].index(pos)+1)
            pit["lost"]=pit.get("lost",0)+1
            pit["collect"]=pit.get("materials",{}).get(",".join(map(str,pos)),"soil")
            if pit["lost"]>2:pit.update(closing=True,why=msg[:250])
            ms.save(ctx,s)
            handled(rt,"miner-cover-dig")
            return
        if "keep the excavated material" in msg and pit.get("closing") and pit.get("restoring"):
            # Nothing of it left to put back (lost, or never come to the bag): that one cell is left open and said so,
            # not tried again every half minute (22:16–: «keep the excavated material for restoration» round and round).
            pos=pit["restoring"]
            key=",".join(map(str,pos))
            if key not in pit.get("looked",[]):
                # First a look round the rim for it (the drop that fell out of reach lies there).
                pit["looked"]=pit.get("looked",[])+[key]
                pit["collect"]=pit.get("materials",{}).get(key,"soil")
                ms.save(ctx,s)
                handled(rt,"miner-cover-restore")
                return
            pit.pop("restoring")
            pit["removed"]=[p for p in pit["removed"] if p!=pos]
            if pit.get("pending")==pos:pit.pop("pending",None)
            pit.setdefault("skipped",[]).append(pos)
            pit["unrestored"]=pit.get("unrestored",[])+[pos]
            ms.save(ctx,s)
            handled(rt,"miner-cover-restore")
            return
        if pit.get("back") and pit.get("closing") and pit.get("backStand"):
            # The stand to fill a cell from not reached: twice — filled from where he stands, if the mod can reach it.
            pit["backStandFails"]=pit.get("backStandFails",0)+1
            pit.pop("backStand",None)
            ms.save(ctx,s)
            handled(rt,"miner-cover-backstand")
            return
        if pit.get("restoring") and "restore cell changed" in msg:
            # The mod fills only an empty cell. Snow falls into a pit left open (22.10 19:1x, the pit in the base's yard
            # open since 16:25: a snow layer at the bottom of each column): swept out of the cells to fill first, once;
            # a cell taken by something else still — left as it is, said so, the pit filled on (it came round for ever).
            pos=pit.pop("restoring")
            if not pit.get("restoreSwept"):
                pit["restoreSweep"]=True
            else:
                pit["removed"]=[p for p in pit["removed"] if p!=pos]
                if pit.get("pending")==pos:pit.pop("pending",None)
                pit.setdefault("skipped",[]).append(pos)
                pit["unrestored"]=pit.get("unrestored",[])+[pos]
            ms.save(ctx,s)
            handled(rt,"miner-cover-restore")
            return
        if pit.get("pending") and re.search(r"protected|within 10 blocks|village centre|claim|structure or road",msg):
            # Refused before the cut (the mod's protection): that cell was never dug, so nothing to fill back there — kept
            # it was filled back for ever and refused the same way (22.10 16:25 live, the yard: «within 10 blocks»).
            pit.pop("pending",None)
        if ms.scouting(ctx) and SLIDE.search(msg):
            s["falling"]=True           # loose cover here: the next pit at this place in terraces
        pit.update(closing=True,why=msg[:250])
        ms.save(ctx,s)
    else:mw.failure(rt,ctx,msg)


def collected(rt,ctx,msg):
    s=ms.state(ctx)
    pit=s.get("pit")
    if pit:
        pit.pop("collect",None)
        ms.save(ctx,s)


def collect_failed(rt,ctx,msg):
    s=ms.state(ctx)
    pit=s.get("pit")
    if pit:
        pit.pop("collect",None)        # what is not to be had stays; the restoring says which cell is left
        ms.save(ctx,s)


def at_exit(ctx,pit):
    origin=pit["origin"]
    target=[origin[0]+.5,origin[1],origin[2]+.5]
    here=ctx.pos()
    if there(ctx,pit,origin):return True
    # Native goto may correctly arrive beside an occupied origin. It is safe
    # to backfill from a neighbouring grounded rim, never from over this dig.
    body=getattr(ctx,"body",lambda:{})() or {}
    column=[math.floor(here[0]),math.floor(here[-1])]
    return (body.get("onGround") is True and not body.get("swimming") and
            abs(here[1]-target[1])<=.3 and math.dist(here,target)<=1.8 and
            all(column!=p[::2] for p in pit["cells"]))


def fill_here(ctx,pos):
    """The cell to fill back is within a player's reach of where he stands, he stands on firm ground no lower than it and
    his body is clear of it: once a walk to the stand it was dug from has failed, filled from here, the walk not given again
    (the routine calls the agent at the second failed walk in a row). e466, 22.10 21:34 live: Горазд stood in the pit's
    first cell, the stand it was dug from a block and a snow layer up — «the way I found failed at 511890 116 511629»
    twice, though the first failed walk had left him beside the cell, in reach of it; the second failure in a row called
    the agent, who walked him out with unstuck."""
    here=ctx.pos()
    body=getattr(ctx,"body",lambda:{})() or {}
    if not here or body.get("onGround") is not True or body.get("swimming"):return False
    if math.floor(here[1])<pos[1] or not reach([here[0]-.5,here[1],here[2]-.5],pos):return False
    # The body (0.6 wide, 1.85 high) never in the cell: the block is not put into it, and he is not shut in under it.
    return not (pos[0]-.3<here[0]<pos[0]+1.3 and pos[2]-.3<here[2]<pos[2]+1.3 and pos[1]-1.85<here[1]<pos[1]+1)


# The pit is far from where he stands (carried out by unstuck, walked off by the agent): back to it over the land in legs, not
# «out of the pit by its stair» straight to its top from wherever he is. e472, 23.10 22:24–22:32 live: Горазд on the surface
# at the base, his pit by the lake 173 m off, «no path to 511901.5 122 511596.5» eight times. Not reached BACK_TRIES times in a
# row — the pit is left open, said so, and the work goes on: a player who cannot get back to his pit leaves it.
FAR=12
BACK_TRIES=3


def back_deed(ctx,pit):
    here=ctx.pos()
    origin=pit["origin"]
    if not here or min(math.dist([here[0],here[-1]],[p[0]+.5,p[2]+.5]) for p in [origin]+list(pit.get("cells") or []))<=FAR:
        return None
    d=ms.walk(ctx,"miner-cover-back","вернуться к своей ямке у %d %d, чтобы засыпать"%(origin[0],origin[2]),
              [origin[0]+.5,origin[2]+.5],fail=back_failure)
    d.done=back_done
    d.night=True
    return d


def back_done(rt,ctx,msg):
    s=ms.state(ctx)
    pit=s.get("pit")
    if pit and pit.pop("backFails",None) is not None:ms.save(ctx,s)


def back_failure(rt,ctx,msg):
    s=ms.state(ctx)
    pit=s.get("pit")
    if not pit:return
    pit["backFails"]=pit.get("backFails",0)+1
    if pit["backFails"]<BACK_TRIES:
        ms.save(ctx,s)
        return
    origin=pit["origin"]
    s.setdefault("trenches",[]).append({"origin":origin,"left":time.time(),"why":"не дошёл обратно: "+str(msg)[:200],
                                         "skipped":pit.get("skipped",[]),"unrestored":pit.get("removed",[])})
    s["openPits"]=(s.get("openPits") or [])[-19:]+[{"origin":origin,"at":time.time(),"cells":len(pit.get("removed",[]))}]
    s.pop("pit",None)
    ms.save(ctx,s)
    note=getattr(rt,"note",None)
    if note:note("ямка у %d %d %d осталась открытой: не дошёл к ней %d раза подряд — %s"%(
        origin[0],origin[1],origin[2],BACK_TRIES,str(msg)[:120]))


def plan(ctx,rt,close=False):
    from routine import Deed
    s=ms.state(ctx)
    pit=s.get("pit")
    if not pit:return
    if close and not pit.get("closing"):
        pit["closing"]=True
        pit["why"]="закрыть раскоп перед уходом"
        ms.save(ctx,s)
    back=back_deed(ctx,pit)
    if back is not None:
        yield back
        return
    if pit.get("collect"):
        # A drop of the dig lying on the rim: picked up from there (the stair's top), as a player climbs out for it.
        origin=pit["origin"]
        target=[origin[0]+.5,origin[1],origin[2]+.5]
        if not at_exit(ctx,pit):
            yield Deed("miner-cover-edge","выйти из разведочной ямки по ступени",
                       ["goto","x=%s"%target[0],"y=%s"%target[1],"z=%s"%target[2],"near=0.25"],done=receipt,fail=failure,night=True)
            return
        what=pit["collect"]
        yield Deed("miner-cover-collect","подобрать выпавшую землю у разведочной ямки",
                   ["pickup","what="+("soil" if what.startswith("soil") else what),"r=8"],
                   done=collected,fail=collect_failed,night=True)
        return
    if pit.get("closing") and pit.get("restoreSweep"):
        cells=pit["removed"]+([pit["pending"]] if pit.get("pending") and pit["pending"] not in pit["removed"] else [])
        def unsnowed(r,c,msg):
            s2=ms.state(c)
            p2=s2.get("pit")
            if p2:
                p2.pop("restoreSweep",None)
                p2["restoreSwept"]=True
                ms.save(c,s2)
        yield Deed("miner-cover-unsnow","смести снег, нападавший в ямку, перед засыпкой",
                   ["dig","cells="+json.dumps(cells[:96]),"only=snowlayer","pickup=false"],done=unsnowed,fail=unsnowed,night=True)
        return
    if pit.get("closing") and pit.get("back"):
        nxt=backfill(pit)
        if nxt:
            pos,stand=nxt
            target=[stand[0]+.5,stand[1],stand[2]+.5]
            if not there(ctx,pit,stand) and pit.get("backStandFails",0)<2 and not (pit.get("backStandFails") and fill_here(ctx,pos)):
                pit["backStand"]=stand
                ms.save(ctx,s)
                yield Deed("miner-cover-backstand","встать на ступень ямки, откуда копал, чтобы засыпать",
                           ["goto","x=%s"%target[0],"y=%s"%target[1],"z=%s"%target[2],"near=0.25"],done=receipt,fail=failure,night=True)
                return
            pit.pop("backStand",None)
            void=next((v for v in pit.get("voids",[]) if v["pos"]==pos),None)
            what=void["what"] if void else pit.get("materials",{}).get(",".join(map(str,pos)),"soil")
            if what.startswith("soil-") and not ctx.count("^"+re.escape(what)+"$") and ctx.count(r"^soil-"):
                what="soil"
            if FALLING.match(what) and not ctx.count("^"+re.escape(what)+"$"):
                # The pit's own gravel gone into the hole of the sample: another gravel, else soil while more than the
                # one block the mod wants carried for digging gravel stays (else the cell is left open, said so).
                other,_=ctx.best(r"^gravel-")
                what=other or ("soil" if ctx.count(r"^soil-")>1 else what)
            pit["restoring"]=pos
            ms.save(ctx,s)
            yield Deed("miner-cover-restore","вернуть вынутую землю в разведочную ямку",
                       ["minestep","restore=true","pos="+json.dumps(pos),"what="+what],ok=r"^minestep restored",done=receipt,fail=failure,night=True)
            return
        pit.pop("backStandFails",None)
    if pit.get("closing"):
        origin=pit["origin"]
        target=[origin[0]+.5,origin[1],origin[2]+.5]
        if not at_exit(ctx,pit):
            yield Deed("miner-cover-edge","выйти из разведочной ямки по ступени",
                       ["goto","x=%s"%target[0],"y=%s"%target[1],"z=%s"%target[2],"near=0.25"],done=receipt,fail=failure,night=True)
            return
        restore=pit["removed"]+([pit["pending"]] if pit.get("pending") and pit["pending"] not in pit["removed"] else [])
        if restore:
            pos=min(restore,key=lambda p:p[1])
            what=pit.get("materials",{}).get(",".join(map(str,pos)),"soil")
            count=getattr(ctx,"count",None)
            if count and what.startswith("soil-") and not count("^"+re.escape(what)+"$") and count(r"^soil-"):
                what="soil"         # its own soil gone: any soil carried fills the hole as well
            pit["restoring"]=pos
            ms.save(ctx,s)
            yield Deed("miner-cover-restore","вернуть вынутую землю в разведочную ямку",
                       ["minestep","restore=true","pos="+json.dumps(pos),"what="+what],ok=r"^minestep restored",done=receipt,fail=failure,night=True)
            return
        s.setdefault("covered",[]).append(pit.get("first") or pit["cells"][0])
        s.setdefault("trenches",[]).append({"origin":origin,"restored":time.time(),"why":pit.get("why"),
                                             "skipped":pit.get("skipped",[]),"unrestored":pit.get("unrestored",[])})
        s.pop("pit",None)
        ms.save(ctx,s)
        return
    if pit.get("afterDigStand"):
        edge=pit["afterDigStand"]
        target=[edge[0]+.5,edge[1],edge[2]+.5]
        if not there(ctx,pit,edge):
            yield Deed("miner-cover-stand","вернуться на ступень для осмотра дна",
                       ["goto","x=%s"%target[0],"y=%s"%target[1],"z=%s"%target[2],"near=0.25"],done=receipt,fail=failure)
            return
        pit.pop("afterDigStand")
        ms.save(ctx,s)
    view=rt.flag("mine-view") or {}
    next_pos=pit["cells"][pit["index"]] if pit["index"]<len(pit["cells"]) else None
    if not view or time.time()-view.get("t",0)>10 or math.dist(ctx.pos(),view.get("pos",[0,0,0]))>.7:
        args=["mineview","r=6"]+(["inspect="+json.dumps(next_pos)] if next_pos else [])
        yield Deed("miner-cover-view","осмотреть породу под снятой землёй",args,done=receipt,fail=failure)
        return
    if view.get("risk"):
        pit["closing"]=True
        ms.save(ctx,s)
        rt.set_flag("mine-evacuate",True)
        mw.failure(rt,ctx,view["risk"])
        return
    samples=ms.sample_cells(ctx,view,s)
    reachable=next((c for c in samples if c.get("reach")),None)
    if reachable:
        yield Deed("miner-cover-sample","взять пробу обнажённого камня",
                   ["minesample","mode="+s.get("mode","density"),"pos="+json.dumps(reachable["pos"])],ok=r"^prospect ",done=receipt,fail=failure)
        return
    if pit["index"]>=len(pit["cells"]):
        down=pit["origin"][1]-min(p[1] for p in pit["cells"])
        close_pit(ctx,s,"на глубине %d %s нет доступной пробы"%(down,"уступами" if pit.get("shape")=="terrace" else "ступеней"))
        return
    pos=pit["cells"][pit["index"]]
    if pit.get("shape")=="terrace" and any(r[0]==pos[0] and r[2]==pos[2] and r[1]>pos[1] for r in pit.get("rock",[])):
        # Under the rock met higher in this column: not to be dug (the rock is the bottom there).
        pit["index"]+=1
        ms.save(ctx,s)
        return
    # Each column is cut from the preceding stair, never from over the target.
    cell_stand=pit["stands"][pit["index"]]
    stand=[cell_stand[0]+.5,cell_stand[1],cell_stand[2]+.5]
    if not there(ctx,pit,cell_stand):
        yield Deed("miner-cover-stand","встать сбоку от снимаемой земли",
                   ["goto","x=%s"%stand[0],"y=%s"%stand[1],"z=%s"%stand[2],"near=0.25"],done=receipt,fail=failure)
        return
    cell=next((c for c in view.get("cells",[]) if c["pos"]==pos),{})
    if not cell and view.get("inspected")!=pos:
        yield Deed("miner-cover-view","проверить видимый просвет на склоне",
                   ["mineview","r=6","inspect="+json.dumps(pos)],done=receipt,fail=failure)
        return
    overhang="loose overhang" in (cell.get("breakRisk") or "")
    if pit.get("back") and (not pit.get("swept") or (overhang and pos not in pit.get("sweptFor",[]))):
        # The snow over the whole pit still to dig, swept once before it (and once more for a cell the mod still finds a
        # loose block over): the snow he does not see too — under it the cells are not seen, and a snow layer out of
        # sight closed two pits of three «remove loose overhang from the top first» (22.10 18:0x–18:14 live). The dig
        # passes the cells with no snow in them.
        rest=pit["cells"][pit["index"]:]
        over=[]
        for c in rest:
            up=[c[0],c[1]+1,c[2]]
            if up not in rest and up not in over:
                over.append(up)
        def swept(r,c,msg,pos=pos):
            s2=ms.state(c)
            p2=s2.get("pit")
            if p2:
                p2["swept"]=True
                p2.setdefault("sweptFor",[]).append(pos)
                ms.save(c,s2)
        yield Deed("miner-cover-sweep","смести снег и камешки над ямкой",
                   ["dig","cells="+json.dumps(over[:96]),"only="+LOOSE_TOP,"pickup=true"],done=swept,fail=swept)
        return
    snow=next((c for c in view.get("cells",[]) if c["pos"]==[pos[0],pos[1]+1,pos[2]] and SNOW.match(c.get("code",""))),None)
    if snow and (COVER.match(cell.get("code","")) or (not cell and pit.get("back"))):
        # Snow on the cell to cut: in the game a snow layer falls as gravel does (UnstableFalling), and the mod cuts nothing
        # with a loose block over it — «remove loose overhang from the top first» (22.10 live, winter at the base: every pit
        # of Горазд closed so). Swept off first, as a player's shovel does — the snow over every cell of the pit still to
        # cut that he sees, in one go; the general dig takes a snow layer. Under the snow the scout's cell may not be seen at
        # all (22.10 17:5x–18:0x: a whole stair «skipped» unseen under snow, 6 steps down and not a block dug).
        left={tuple(c) for c in pit["cells"][pit["index"]:]}
        over=[c["pos"] for c in view.get("cells",[]) if SNOW.match(c.get("code","")) and (c["pos"][0],c["pos"][1]-1,c["pos"][2]) in left]
        over=sorted(over,key=lambda c:math.dist(c,snow["pos"]))[:24]
        yield Deed("miner-cover-snow","смести снег над ямкой",
                   ["dig","cells="+json.dumps(over or [snow["pos"]]),"only=snowlayer","pickup=false"],ok=r"dug [1-9]",
                   done=receipt,fail=failure)
        return
    # The scout's cell seen neither as a block nor as clear is skipped only where nothing is dug over it in its column —
    # its top cell (the ground a block lower there, its grass tidied away): never the cells under a skipped one, which made
    # whole stairs «dug» down to 6 with not a block taken (22.10 18:02 live).
    unseen=not cell and pit.get("back") and (pos[1]>=pit["origin"][1]-1 or [pos[0],pos[1]+1,pos[2]] in pit["removed"])
    if (not cell and pos in view.get("clear",[])) or SNOW.match(cell.get("code","")) or unseen:
        # Seen air (or snow over the ground), not excavated soil: never put new ground into a natural gap. The scout's cell
        # neither seen as a block nor seen clear (the ground a block lower there, its grass tidied away, looked at from
        # down in the stair through the soil of the next column) is skipped too, not the pit given up (22.10 17:07 live:
        # «клетка раскопа не видна» closed four pits of five, a sample in 16 minutes); a block hidden there stays as it was.
        pit.setdefault("skipped",[]).append(pos)
        pit["index"]+=1
        ms.save(ctx,s)
        return
    if LASTING.search(cell.get("breakRisk") or ""):
        # Water or cracked rock at the cell: no tidying of the grass over it first (19.10 22:5x Нарам by the
        # marsh of the Бор, e397: the tidy failed «unsafe fluid boundary» three times and was set aside, and the look
        # round came again every ten seconds for an hour — the pit neither dug nor closed).
        close_pit(ctx,s,cell["breakRisk"])
        return
    obstruction=clutter(view,pos)
    if obstruction:
        yield Deed("miner-cover-tidy","убрать палку или растение перед раскопом",
                   ["minestep","tidy=true","pos="+json.dumps(obstruction["pos"])],
                   ok=r"^minestep tidied",done=receipt,fail=failure)
        return
    if pit.get("shape")=="terrace" and cell.get("natural"):
        # The rock's top met in a layer of the terrace (it is not flat under the gravel): left, as the bottom there;
        # its sample was taken above if it could be.
        pit.setdefault("rock",[]).append(pos)
        pit["index"]+=1
        ms.save(ctx,s)
        return
    if not cell.get("reach") or not allowed(ctx,cell):
        why=cell.get("breakRisk")
        if not why:
            if not cell:why="клетка раскопа не видна; пустоту не предполагаю"
            elif not cell.get("reach"):why="не достать видимую клетку раскопа"
            else:why="на пути раскопа неподходящий блок: "+cell.get("code","?")
        close_pit(ctx,s,why)
        return
    own_soil=sum(pit.get("materials",{}).get(",".join(map(str,p)),"soil").startswith("soil") for p in pit["removed"])
    if cell.get("code","").startswith("gravel-") and ctx.count(r"^soil-")-own_soil<1:
        pit["closing"]=True
        pit["why"]="не хватает связной земли для безопасной засыпки гравия"
        s["needsBackfill"]=True
        ms.save(ctx,s)
        return
    pit["pending"]=pos
    pit.setdefault("materials",{})[",".join(map(str,pos))]=material(cell["code"])
    ms.save(ctx,s)
    yield Deed("miner-cover-dig","снять один блок земли лопатой"+("" if ctx.has("shovel") else ", без лопаты — руками"),
               ["minestep","cover=true","pos="+json.dumps(pos)],ok=r"^minestep cleared",done=receipt,fail=failure)
