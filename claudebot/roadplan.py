"""A saved alignment first, then measured formation, clearance, walking proof and paving.

Unknown sections retain only their vector; their heights and work volumes are never invented.
One worker owns each current stage. Receipts are guarded by section and phase across restarts.
"""
import json
import math
import re
import time

import geom
import jsonio
import village
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

DROP_BLOCK = 'roadprep: recover uncollected drops before further cutting'
FILL_SHORT='bring soil or cobblestone to fill it'   # RoadFillFloor (RoadPreparation.cs): a hole and no fill in the bag
FILL_CARRY=24                       # soil or cobblestone carried to a section with a hole under its passage
# Failures of the moment, not of the road: the server restarting, an order lost on the way, a land not loaded yet.
TRANSIENT = re.compile(r'Traceback \(most recent call last\)|dropped: the order came while the server|interrupted: the server '
                       r'restarted|lost: the order never reached|the bot is not in the world|is not loaded')
# A danger that passes (15.10 00:35 a temporal storm: «mine: temporal danger; retreat» — section 35 stood «blocked» on it):
# the section waits a while, then the same step again.
HAZARD = re.compile(r'temporal danger|temporal storm')
BAG_SHORT='keep two free bag slots'                         # RoadCutWhy: no room for what the cut brings up
NO_ASIDE='no safe standing space outside the work corridor'  # RoadAside: nowhere off the corridor within 6 blocks
BAG_ROOM=3                                                   # free places a stand-in for a cut needs
NO_TOOL=re.compile(r'need a carried \w+ with durability')     # RoadPreparation.cs: no tool for the cut — another hand takes it
# The walk to a cell of the cut failed (15.10 sections 28–29 «stuck on the way» to leaves over a dip not filled yet): the
# section waits a while — the fill or another hand changes it — not a block.
WALK_FAIL=re.compile(r'no path to |stuck on the way|caught on the way|can.t see it from where I stand')   # (a cell out of sight: another stand, or another hand, later — not a block for «дорога продолжить»)
# A cut through loose ground brings it down: gravel set falling, snow broken under its support (15.10 SB11, a gravel hill
# under snow: «terrain is already falling», «someone else broke it first», then the whole cut done) — a short wait.
# A neighbour of the crew standing on the cell to be cut (15.10 section 57: «someone stands on this block; cannot dig away
# their footing») moves on by itself — the same short wait.
SETTLING=re.compile(r'terrain is already falling|someone else broke it first|someone stands on this block')
WAIT_SETTLE=20
# Drops a cut left where nobody can walk (15.10 section 39, a gravel hill: «no path» to them, three pickups spent) held the
# section for good. A while after the stop the cut goes on: a new grade counts what already lies there as its own.
WAIT_DROPS=300


def _drops_left(block):
    """A grade stopped for drops it could not gather, with no pickup left to try."""
    rec=block.get('recovery')
    return block.get('why')==DROP_BLOCK and (not rec or bool(rec.get('exhausted')))


def initial(index=0):
    return dict(version=1,cursor=index,sections={},phase='clear',created=time.time())


def clearance_phase(p,r):
    prep=r['preparation']
    if prep['cursor']<len(r['points'])-1:
        prep['phase']='clear'
    elif r.get('pave',True):
        prep['phase']='pave'
    else:
        prep['phase']='done'
        p.update(state='done',tdone=round(time.time()),note='Проход до цели полностью расчищен и проверен; покрытие не требуется.')


def enable(data,pid,pave=None):
    import roadwork as rw
    def edit(p,r):
        if pave is not None:r['pave']=bool(pave)
        r.setdefault('preparation',initial(r['index']))
        clearance_phase(p,r)
        r.pop('blocked',None)
        if p.get('state')!='done':
            p['note']='План прямой трассы сохранён; '+('сначала расчистка, покрытие после прохода.' if r.get('pave',True) else 'только расчистка и проверка прохода, без покрытия.')
        if not r.get('pave',True):p['why']='Расчистить проход до шахты по сохранённой трассе: обмер, рубка, срез грунта и камня, проверка прохода. Новое покрытие не укладывать.'
    rw.change(data,pid,edit)


def profile(observation,anchor=None,fixed=None,most=100):
    """Greatest slope<=1 surface beneath the measured ground. Never invent fill or alter old paving."""
    columns=observation['columns']
    if not columns or len(columns)>most:raise ValueError('пустой или слишком большой местный осмотр')
    coords=[(c['x'],c['z']) for c in columns]
    if len(set(coords))!=len(coords):raise ValueError('повторные клетки в осмотре')
    for c in columns:
        if c.get('blocked'):raise ValueError(c['blocked'])
        if any(type(c.get(k)) is not int for k in ('x','y','z')) or c['y']<2:raise ValueError('высоты участка ещё неизвестны')
    natural=[c['y']+(0 if c.get('paved') else 1) for c in columns]
    levels=natural[:]
    anchors=(fixed or [])+([anchor] if anchor else [])
    for point in anchors:
        for i,(x,z) in enumerate(coords):
            levels[i]=min(levels[i],point[1]+max(abs(x-point[0]),abs(z-point[2])))
    # A cut-only profile: lowering a crest ahead prevents a sudden step down.
    changed=True
    while changed:
        changed=False
        for i,a in enumerate(coords):
            for j,b in enumerate(coords):
                if max(abs(a[0]-b[0]),abs(a[1]-b[1]))<=1 and levels[i]>levels[j]+1:
                    levels[i]=levels[j]+1;changed=True
    for anchor in anchors:
        for (x,z),level in zip(coords,levels):
            distance=max(abs(x-anchor[0]),abs(z-anchor[2]))
            if distance<=1 and abs(level-anchor[1])>distance:
                raise ValueError('перепад у готового участка: нужен отдельный план подпорки/насыпи')
    for c,level,orig in zip(columns,levels,natural):
        if c.get('paved') and level!=orig:raise ValueError('профиль затрагивает готовую дорогу: нужен пересмотр стыка')
        if orig-level>16:raise ValueError('глубокий срез: нужен отдельный проект террас')
    drawn=[[c['x'],h,c['z']] for c,h in zip(columns,levels)]
    trees=[[c['x'],c['z']] for c in columns if c.get('tree')]
    cuts=sum(max(0,c['y']-(h-1)) for c,h in zip(columns,levels) if not c.get('paved'))
    return dict(profile=drawn,trees=trees,cut=cuts,stage='trees' if trees else 'grade',removed=0,planned=time.time())


# ---- a street that follows the land (23.11.2026, the player: «дорога строилась по поверхности по возможности со
# сглаживанием и минимальным углом наклона, а не просто как ровная платформа») ----
# The cut-only profile above climbs a block a block and follows every bump, never filling a dip. A village street's
# profile is chosen along its axis as a walker wants it: steps of one block no closer than every K cells (K = 4, 3, 2, 1 —
# the gentlest that fits is taken), the least earthwork (a bump cut, a dip filled — fill dearer: its soil is carried),
# no crest or sag for one bump (a step back the other way costs more), one level across the road's width. Exact for these
# lengths: a walk over the stations, the level and the cells since the last step its state.
SMOOTH_RUNS=(4,3,2,1)               # cells between steps of a block: the rise 1 in 4, 1 in 3, 1 in 2, 1 in 1
SMOOTH_CUT=3                        # deepest cut under the ground a smoothed street may take, blocks
SMOOTH_FILL=3                       # deepest fill under it (RoadFillColumns lays it from the ground up: fill=true)
SMOOTH_COST=dict(cut=1.0,fill=1.4,step=0.3,turn=2.0)   # a block dug, a block laid; a step; a step back the other way
SMOOTH_SLACK=1.0                    # a gentler grade is taken while its earthwork exceeds the steepest's by this a cell at most


def smooth_info(start,end):
    """The axis a street's smoothing measures along (kept in road.preparation.smooth)."""
    return dict(a=[int(start[0]),int(start[1])],b=[int(end[0]),int(end[1])])


def _station(axis):
    """t(x,z) along the axis, in cells of its main direction: neighbouring cells differ by about one at most."""
    (ax,az),(bx,bz)=axis['a'],axis['b']
    vx,vz=bx-ax,bz-az;m=max(abs(vx),abs(vz)) or 1
    if not (vx or vz):raise ValueError('у дороги нет направления')
    vx,vz=vx/float(m),vz/float(m);n=vx*vx+vz*vz
    return lambda x,z:((x-ax)*vx+(z-az)*vz)/n


def _walk(bins,cells,hard,run):
    """The cheapest levels for stations lo..hi (bins) with a step at most every `run` stations: {station: level} and its
    cost, or None. cells {station: [natural level]}; hard {station: level} (paved, the road before)."""
    lo,hi=bins
    INF=float('inf')
    def options(t):
        if t in hard:return [hard[t]]
        ns=cells.get(t)
        if not ns:return None
        return list(range(max(ns)-SMOOTH_CUT,min(ns)+SMOOTH_FILL+1))
    def cost(t,h):
        return sum((n-h)*SMOOTH_COST['cut'] if n>=h else (h-n)*SMOOTH_COST['fill'] for n in cells.get(t) or ())
    # Empty stations (a slanted axis skips some) take any level within a block of their neighbours.
    span=[n for ns in cells.values() for n in ns]+list(hard.values())
    free=list(range(min(span)-SMOOTH_FILL-1,max(span)+SMOOTH_FILL+2))
    layer={}
    first=options(lo)
    if first is None:first=free
    if not first:return None
    for h in first:layer[(h,run,0)]=(cost(lo,h),None)
    back=[layer]
    for t in range(lo+1,hi+1):
        hs=options(t)
        if hs is None:hs=free
        if not hs:return None
        nxt={}
        for (h0,k,d),(c0,_) in layer.items():
            for h in hs:
                dh=h-h0
                if abs(dh)>1 or (dh and k<run):continue
                c=c0+cost(t,h)
                if dh:
                    c+=SMOOTH_COST['step']+(SMOOTH_COST['turn'] if d and d!=dh else 0)
                    key=(h,1,dh)
                else:
                    key=(h,min(run,k+1),d)
                if c<nxt.get(key,(INF,))[0]:nxt[key]=(c,(h0,k,d))
        if not nxt:return None
        layer=nxt;back.append(layer)
    best=min(layer,key=lambda q:layer[q][0]);total=layer[best][0]
    out={};state=best
    for t in range(hi,lo-1,-1):
        out[t]=state[0];state=back[t-lo][state][1]
    return out,total


def smooth_profile(observation,axis,anchor=None,fixed=None,most=100):
    """The smoothed street over the measured ground (see above), as profile() returns it, with its grade and fill.
    Raises ValueError when nothing gentle fits (the caller then takes profile())."""
    columns=observation['columns']
    if not columns or len(columns)>most:raise ValueError('пустой или слишком большой местный осмотр')
    for c in columns:
        if c.get('blocked'):raise ValueError(c['blocked'])
        if any(type(c.get(k)) is not int for k in ('x','y','z')) or c['y']<2:raise ValueError('высоты участка ещё неизвестны')
    st=_station(axis)
    bin_of=lambda x,z:int(math.floor(st(x,z)+.5))
    natural=[c['y']+(0 if c.get('paved') else 1) for c in columns]
    cells,hard={},{}
    for c,n in zip(columns,natural):
        t=bin_of(c['x'],c['z'])
        if c.get('paved'):
            if hard.get(t,n)!=n:raise ValueError('профиль затрагивает готовую дорогу: нужен пересмотр стыка')
            hard[t]=n
        else:cells.setdefault(t,[]).append(n)
    if not cells:raise ValueError('участок уже покрыт')
    lo,hi=min(cells),max(cells)
    # The road before: its cells next to these (the joint) hold their level; else the nearest one.
    near=[]
    for pt in (fixed or [])+([anchor] if anchor else []):
        t=bin_of(pt[0],pt[2])
        near.append((0 if lo-1<=t<=hi+1 else min(abs(t-lo),abs(t-hi)),t,int(pt[1])))
    if near:
        d0=min(q[0] for q in near)
        for d,t,v in near:
            if d==d0:       # (the shared border cell too: it is the road before's, built)
                hard[t]=max(v,hard.get(t,v))     # (a slanted joint a block apart across the width: the higher)
    lo,hi=min([lo]+list(hard)),max([hi]+list(hard))
    if hi-lo>400:raise ValueError('слишком длинный участок для сглаживания')
    tries=[]
    for run in SMOOTH_RUNS:
        got=_walk((lo,hi),cells,hard,run)
        if got:tries.append((run,)+got)
    if not tries:raise ValueError('пологий профиль не вписывается в рельеф (срез или подсыпка глубже %d)'%max(SMOOTH_CUT,SMOOTH_FILL))
    steepest=min(t[2] for t in tries)
    width=len(columns)
    run,level,total=next(t for t in tries if t[2]<=steepest+SMOOTH_SLACK*width)
    coords=[(c['x'],c['z']) for c in columns]
    levels=[level[bin_of(x,z)] for x,z in coords]
    # (Neighbouring cells two stations apart on a slanted axis: a step of two comes down as the cut-only profile does.)
    changed=True
    while changed:
        changed=False
        for i,a in enumerate(coords):
            for j,b in enumerate(coords):
                if max(abs(a[0]-b[0]),abs(a[1]-b[1]))<=1 and levels[i]>levels[j]+1:
                    levels[i]=levels[j]+1;changed=True
    for c,h,n in zip(columns,levels,natural):
        if c.get('paved') and h!=n:raise ValueError('профиль затрагивает готовую дорогу: нужен пересмотр стыка')
        if not c.get('paved') and (n-h>SMOOTH_CUT+1 or h-n>SMOOTH_FILL):raise ValueError('пологий профиль не вписывается в рельеф')
    drawn=[[c['x'],h,c['z']] for c,h in zip(columns,levels)]
    trees=[[c['x'],c['z']] for c in columns if c.get('tree')]
    cuts=sum(max(0,c['y']-(h-1)) for c,h in zip(columns,levels) if not c.get('paved'))
    fills=sum(max(0,h-n) for c,h,n in zip(columns,levels,natural) if not c.get('paved'))
    return dict(profile=drawn,trees=trees,cut=cuts,fill=fills,grade='1:%d'%run,stage='trees' if trees else 'grade',
                removed=0,planned=time.time())


# ---- a vector road: one straight line from its start to its end, in plan and in height ----
# 15.10: «дорога до шахты проложилась прямо поверх всего рельефа; хочу как векторную линию от деревни к шахте
# напрямую сквозь препятствия, с раскопками и закладкой, как Клод тоннель». The passage runs on the line: a hill is cut
# open, or tunnelled through where a firm roof stays over it (TUNNEL_*), a dip is filled up under it, a shallow pond too.
PASSAGE=4           # free cells from the road level up (RoadFormationReady: the level and three over it)
# 15.10 19:2x the player: «есть план тоннеля, а нпс лезут копать сверху… ранее Клод нормально и самостоятельно копал тоннель;
# нужно, чтобы механика строительства и раскопок была унифицированной». Where the ground stands over the passage, the
# passage is driven through it, as Клод's tunnel (RoadTunnel in the mod): only the four cells from the level up, the roof
# kept, whatever it is made of (a loose roof falls into the passage and is dug there). Before, the plateau at 58–66 (ground
# 4–6 over the line) was an open cut dug from above by four at once: trenches with walls nobody could climb (e142).
TUNNEL_COVER=4      # ground this many blocks over the level or more: a tunnel (the passage only), not an open cut
DEEP=1              # ground this many blocks over the level anywhere in a section: a cut with walls one cannot climb — it is
                    # dug only as the face: from the road done, by one worker, who walks to it along the road (face())
FILL_DEEP=8         # a dip deeper than this under the level: a bridge, not a fill (RoadFillColumns)
VECTOR_CARRY=128    # fill fetched for a vector road's dip at a time (two stacks of soil)
# Earthwork on a vector road goes on this many sections ahead of the road done (15.10: worked all at once, a fill far ahead
# was an island nobody could get up on — «no path» at its check — and a cut on the plateau a trench Клод fell into and
# could not leave); the survey may run further. A section is checked (walked) when the one before it is done.
VECTOR_WINDOW=8


def deep(sec):
    """A vector road's section that goes under the ground (the survey's ground DEEP or more over the line somewhere): its
    cut leaves walls one cannot climb out of, so it is dug only from the road done (face)."""
    obs=((sec or {}).get('observation') or {}).get('columns') or []
    prof=(sec or {}).get('profile') or []
    return any(c.get('y') is not None and c['y']-h>=DEEP for c,(x,h,z) in zip(obs,prof))


def face(prep,j):
    """Whether section j is the face: every section between the cleared road and it is dug (cleared, being walked or
    stepped out of) — so its floor is joined to the road done and one walks to it and out of it along the road."""
    return all((prep['sections'].get(str(k)) or {}).get('stage') in ('clear','check','gradeaside')
               for k in range(prep['cursor'],j))


def vector_level(r,x,z):
    """The road level (where one stands) at column x, z: the straight line from r['vector']['from'] to ['to'],
    by the column's place along it."""
    v=r['vector'];(ax,ay,az),(bx,by,bz)=v['from'],v['to']
    dx,dz=bx-ax,bz-az;l2=dx*dx+dz*dz
    t=0.0 if not l2 else max(0.0,min(1.0,((x-ax)*dx+(z-az)*dz)/l2))
    return int(math.floor(ay+(by-ay)*t+0.5))


def vector_points(a,b,n):
    """n sections of the straight axis from a to b (x, z): its points, rounded to blocks."""
    return [[int(math.floor(a[0]+(b[0]-a[0])*i/n+0.5)),int(math.floor(a[1]+(b[1]-a[1])*i/n+0.5))] for i in range(n+1)]


def vector_profile(r,observation):
    """A section's plan on the vector line: every column at the line's level — the hills over it cut (or tunnelled), the
    dips and shallow water under it filled. cut and fill are block counts from the survey (a tunnel's real cut is less)."""
    columns=observation['columns']
    if not columns or len(columns)>100:raise ValueError('пустой или слишком большой местный осмотр')
    for c in columns:
        if c.get('blocked'):raise ValueError(c['blocked'])
        if any(type(c.get(k)) is not int for k in ('x','y','z')) or c['y']<2:raise ValueError('высоты участка ещё неизвестны')
    prof=[[c['x'],vector_level(r,c['x'],c['z']),c['z']] for c in columns]
    for c,(x,h,z) in zip(columns,prof):
        if h-1-c['y']>FILL_DEEP:raise ValueError('глубокий провал под линией у %d,%d: нужен мост, не насыпь'%(x,z))
    # (a tree over a tunnel stands: the passage goes under it)
    trees=[[c['x'],c['z']] for c,(x,h,z) in zip(columns,prof) if c.get('tree') and c['y']-h<TUNNEL_COVER]
    cut=sum(min(max(0,c['y']-(h-1)),PASSAGE if c['y']-h>=TUNNEL_COVER else 999) for c,(x,h,z) in zip(columns,prof))
    fill=sum(max(0,h-1-c['y']) for c,(x,h,z) in zip(columns,prof))
    return dict(profile=prof,trees=trees,cut=cut,fill=fill,stage='trees' if trees else 'grade',removed=0,planned=time.time())


def vectorize(data,pid,start,end,note=''):
    """Turn a road into a vector road: the straight axis from its first point to its last, the line's levels start and end
    (where one stands), every section surveyed anew (the old preparation kept as preparationOld)."""
    import roadwork as rw
    out={}
    def edit(p,r):
        pts=r['points'];n=len(pts)-1
        a,b=pts[0],pts[-1]
        r['vector']=dict(**{'from':[a[0],int(start),a[1]],'to':[b[0],int(end),b[1]]},at=round(time.time()),note=note)
        r['points']=vector_points(a,b,n)
        if r.get('preparation'):r['preparationOld']=r['preparation']
        r['preparation']=initial(0)
        clearance_phase(p,r)
        r.pop('blocked',None)
        p['why']=('Прямая векторная дорога: ось и высота — одна прямая линия от %s до %s; холмы срезаются, где свод '
                  'крепкий — тоннель, низины и мелкая вода засыпаются под полотном.'%(r['vector']['from'],r['vector']['to']))
        p['note']='Векторная трасса: обмер всех участков заново.'
        out.update(points=len(r['points']),vector=r['vector'])
    rw.change(data,pid,edit)
    return out


SOFT=('trees','treeaside','resurvey','grade')     # stages before any digging: their profile may still change
CHAIN=8                                         # sections planned together at most


def replan(prep,j):
    """The profile of section j planned together with the sections before it not dug yet (surveyed ahead: 15.10 the
    ground fell 3 blocks just past section 39's end — planned alone, 39 ended at that wall and section 40 was refused
    «перепад у готового участка»; together the cut of 39 comes down to it). Raises ValueError as profile does."""
    secs=prep['sections']
    k=j
    while k-1>=0 and j-(k-1)<CHAIN:
        prev=secs.get(str(k-1)) or {}
        if prev.get('stage') not in SOFT or prev.get('removed',0) or prev.get('blocked') or not prev.get('observation'):break
        k-=1
    columns,seen=[],set()
    for m in range(k,j+1):
        for c in (secs[str(m)].get('observation') or {}).get('columns') or []:
            if (c.get('x'),c.get('z')) in seen:continue
            seen.add((c.get('x'),c.get('z')))
            columns.append(c)
    prior=secs.get(str(k-1)) or {}
    joint=None
    if prep.get('smooth'):          # a street that follows the land; where no gentle one fits, the cut-only profile
        try:joint=smooth_profile(dict(columns=columns),prep['smooth'],prior.get('end'),prior.get('profile'),most=20*CHAIN)
        except ValueError:joint=None
    if joint is None:joint=profile(dict(columns=columns),prior.get('end'),prior.get('profile'),most=20*CHAIN)
    level={(pt[0],pt[2]):pt[1] for pt in joint['profile']}
    for m in range(k,j+1):
        # Each section keeps all its own cells (the one on the border too, at the level planned together).
        sec=secs[str(m)]
        cols=sec['observation']['columns']
        prof=[[c['x'],level[(c['x'],c['z'])],c['z']] for c in cols]
        sec.update(profile=prof,cut=sum(max(0,c['y']-(pt[1]-1)) for c,pt in zip(cols,prof) if not c.get('paved')),
                   planned=time.time(),smooth='grade' in joint)
        if 'grade' in joint:sec['grade']=joint['grade']
        if m==j:
            sec.update(trees=[[c['x'],c['z']] for c in cols if c.get('tree')],removed=0)
            sec['stage']='trees' if sec['trees'] else 'grade'
    return k


def brief(p):
    r=p['road']; prep=r.get('preparation')
    if not prep:return ''
    i=prep['cursor']; total=len(r['points'])-1
    sec=prep['sections'].get(str(i),{})
    stages={'survey':'обмер','resurvey':'повторный осмотр','trees':'рубка','treeaside':'отход лесоруба',
            'grade':'расчистка','gradeaside':'отход шахтёра','check':'проверка прохода','clear':'расчистка','pave':'покрытие','done':'готово'}
    stage=sec.get('stage',prep['phase'])
    text='; проход расчищен %d/%d; этап %s'%(i,total,stages.get(stage,stage))
    # The sections ahead worked in parallel: how many surveyed, and what each waits for.
    ahead=[(int(k),s) for k,s in prep['sections'].items() if int(k)>i]
    if ahead:
        done=sum(1 for _,s in ahead if s.get('stage')=='clear')
        surveyed=max(k for k,s in ahead if s.get('profile') or s.get('stage')=='clear')+1 if any(s.get('profile') or s.get('stage')=='clear' for _,s in ahead) else i
        counts={}
        for _,s in ahead:
            if s.get('stage')!='clear':counts[stages.get(s.get('stage'),s.get('stage'))]=counts.get(stages.get(s.get('stage'),s.get('stage')),0)+1
        text+='; впереди: обмерено до %d, готово ещё %d%s'%(surveyed,done,(', '+', '.join('%s %d'%kv for kv in counts.items())) if counts else '')
    if not r.get('pave',True):text+='; без нового покрытия'
    if r.get('vector'):
        v=r['vector'];secs=prep['sections'].values()
        text+='; прямая линия %d→%d (насыпь по обмеру %d, срез %d)'%(v['from'][1],v['to'][1],
               sum(s.get('fill',0) for s in secs if s.get('stage')!='clear'),sum(s.get('cut',0) for s in secs if s.get('stage')!='clear'))
    if sec.get('profile'):
        text+='; деревьев осталось %d, срез по плану %d блоков, снято %d'%(len(sec.get('trees',[])),sec.get('cut',0),sec.get('removed',0))
    if sec.get('blocked'):
        block=sec['blocked']; recovery=block.get('recovery') or {}
        reason=block['why']
        if reason==DROP_BLOCK:
            reason='подобрать остатки после копки'
            if recovery.get('exhausted'):reason+='; автоматический подбор не завершён, нужен осмотр'
        text+='; требуется: '+reason
    return text


def describe(p):
    r=p['road'];prep=r.get('preparation') or {}
    rows=['Ось трассы x,z: '+json.dumps(r['points']),
          'Ширина %d; обмер, профиль, расчистка и проверка прохода%s.'%(r['width'],', затем покрытие' if r.get('pave',True) else '; покрытие не требуется')]
    for key,sec in sorted(prep.get('sections',{}).items(),key=lambda kv:int(kv[0])):
        rows.append('Участок %d: %s; срез %d блоков; снято %d; деревья %s.'%(int(key)+1,sec['stage'],sec.get('cut',0),sec.get('removed',0),sec.get('trees',[])))
        if sec.get('profile'):rows.append('Профиль прохода [x,Y,z]: '+json.dumps(sec['profile']))
        if sec.get('blocked'):rows.append('Ожидает: '+sec['blocked']['why'])
    rows.append('У остальных участков пока только ось; высоты и объём копки неизвестны.')
    return '\n'.join(rows)


def reopen(r):
    """Every held section given again (they are worked in parallel: not only the one at the cursor)."""
    prep=r.get('preparation')
    if prep:
        for key,sec in prep['sections'].items():
            if sec.get('blocked') or sec.get('waitUntil') or key==str(prep['cursor']):
                sec.pop('blocked',None)
                sec.pop('waitUntil',None)
                sec['revision']=sec.get('revision',0)+1


def receipt(pid,index,phase,good=True,revision=None):
    def apply(rt,ctx,msg):
        import roadwork as rw
        result=None;notice=None
        if good and (msg or '').startswith('roadprep '):
            try:result=json.loads(msg[len('roadprep '):])
            except (ValueError,TypeError):pass
        # A passing failure is no obstacle (14.10 e101: the approach to section 31 fell on a server restart — a ctl
        # traceback, then «dropped: … while the server was down» — and the section stood «blocked» on it all evening):
        # the same step is simply given again.
        if not good and TRANSIENT.search(msg or ''):
            return
        # A passing danger, or a walk to the section that failed (stuck on the way): the section waits a while — another
        # worker, or the same one by then, tries again; not a block that only «дорога продолжить» lifts.
        if not good and (HAZARD.search(msg or '') or phase=='approach' or BAG_SHORT in (msg or '') or NO_TOOL.search(msg or '')
                         or WALK_FAIL.search(msg or '')):
            # A full bag too (15.10 section 59: «keep two free bag slots» — Тихон far out with hay and logs): the
            # section waits, and meanwhile one with room may take it (_doer).
            def wait(p,r):
                sec=((r.get('preparation') or {}).get('sections') or {}).get(str(index))
                if sec is not None:
                    if not HAZARD.search(msg or ''):sec.setdefault('failedBy',{})[str(ctx.id)]=time.time()
                    sec['waitUntil']=time.time()+(WAIT_HAZARD if HAZARD.search(msg or '') else WAIT_WALK)
                    if 'carried pickaxe' in (msg or ''):sec['needs']='pickaxe'
            rw.change(ctx.data,pid,wait)
            return
        if not good and phase in ('treeaside','gradeaside') and NO_ASIDE in (msg or ''):
            # 15.10 section 40, a cut through a gravel hill: no spot off the corridor within 6 blocks, the slopes higher
            # than 3 — the worker stays in it and the section goes on (the check walks past it), not blocked.
            def onward(p,r):
                sec=((r.get('preparation') or {}).get('sections') or {}).get(str(index))
                if sec is not None and sec.get('stage')==phase:
                    sec['stage']='resurvey' if phase=='treeaside' else 'check'
                    sec['revision']=sec.get('revision',0)+1
            rw.change(ctx.data,pid,onward)
            return
        def edit(p,r):
            nonlocal notice
            prep=r.get('preparation')
            if not prep:return
            if phase=='pave':
                if not r.get('pave',True):return
                if r['index']!=index:return
                if result and result.get('mode')=='pave' and result.get('ready') is True:
                    r.setdefault('receipts',[]).append(dict(index=index,at=time.time(),text=msg))
                    r['index']+=1;r.pop('blocked',None)
                    if r['index']==len(r['points'])-1:p.update(state='done',tdone=round(time.time()))
                else:
                    why=(result or {}).get('note') or msg or 'нет подтверждения покрытия'
                    r['blocked']=dict(materials='ran out of packeddirt' in why or 'ran out of stonepath' in why,why=why,at=time.time())
                return
            # Any section: they are worked in parallel now (a receipt for one already cleared or never opened changes
            # nothing — its stage does not match).
            if index<0 or index>=len(r['points'])-1:return
            if str(index) not in prep['sections'] and phase not in ('survey','approach'):return
            sec=prep['sections'].setdefault(str(index),dict(stage='survey'))
            if revision is not None and revision!=sec.get('revision',0):return
            if phase in ('pickup','pickupwalk'):
                block=sec.get('blocked') or {}; recovery=block.get('recovery')
                if block.get('why')!=DROP_BLOCK or not recovery or recovery.get('exhausted'):return
                if phase=='pickupwalk' and good:return
                sec['revision']=sec.get('revision',0)+1
                if phase=='pickup' and good and re.match(r'^(picked up |nothing to pick up within )',msg or ''):
                    recovery.update(stage='verify',after=time.time())
                else:
                    recovery.update(exhausted=True,note=(msg or 'подбор не подтверждён')[:500])
                    notice='остатки после копки не подобраны; нужен осмотр: '+recovery['note']
                return
            expected={'survey':'survey','resurvey':'resurvey','tree':'trees','treeaside':'treeaside','grade':'grade','gradeaside':'gradeaside','check':'check'}
            if phase in expected and sec['stage']!=expected[phase]:return
            if phase=='approach' and good:return
            sec['revision']=sec.get('revision',0)+1
            if phase=='check' and not good and 'formation or headroom changed' in (msg or ''):
                # 14.10 e106: snow (snowlayer-3) fell on section 31's cleared passage between the grade and the check; the
                # grade takes snow, grass and other brush off (RoadBrush) — graded again, then checked, not blocked.
                sec['stage']='grade'
                return
            if phase=='grade' and not good and FILL_SHORT in (msg or ''):
                # 14.10 e106: a hole under the passage and nothing in the bag to lay it with — not an obstacle: the
                # worker takes soil or cobblestone from the village's stores (plan) and grades the same section again.
                sec['needFill']=True
                return
            if phase=='tree' and good and re.search(r'felled|chopped|cut down',msg or ''):
                sec['trees']=sec['trees'][1:]
                sec['stage']='treeaside'  # free the work corridor, then reobserve: one felling may remove several trunks
                sec.setdefault('receipts',[]).append(dict(phase=phase,at=time.time(),text=msg))
                return
            native='survey' if phase=='resurvey' else 'aside' if phase in ('treeaside','gradeaside') else phase
            if result and result.get('mode')==native:
                if phase in ('treeaside','gradeaside') and result.get('ready') is True:
                    sec['stage']='resurvey' if phase=='treeaside' else 'check'
                    return
                if phase in ('survey','resurvey'):
                    if result.get('path')!=r['points'][index:index+2] or result.get('width')!=r['width']:
                        notice='осмотр относится к другой трассе'
                    else:
                        sec['observation']=result
                        if phase=='resurvey':
                            sec['trees']=[[c['x'],c['z']] for c in result['columns'] if c.get('tree')]
                            sec['stage']='trees' if sec['trees'] else 'grade'
                            return
                        try:
                            if r.get('vector'):sec.update(vector_profile(r,result))   # the line, not the ground
                            else:replan(prep,index)      # with the sections before it not dug yet
                        except ValueError as e:notice=str(e)
                        else:return
                elif phase=='grade':
                    sec['removed']+=max(0,int(result.get('removed',0)))
                    if result.get('blocked') and 'carried pickaxe' in result['blocked']:sec['needs']='pickaxe'
                    if result.get('blocked') and (BAG_SHORT in result['blocked'] or NO_TOOL.search(result['blocked'])
                                                  or WALK_FAIL.search(result['blocked'])):
                        sec.setdefault('failedBy',{})[str(ctx.id)]=time.time()
                        sec['waitUntil']=time.time()+WAIT_WALK;return      # a full bag: a while, maybe another hand
                    if result.get('blocked') and SETTLING.search(result['blocked']):
                        sec['waitUntil']=time.time()+WAIT_SETTLE;return    # the cut's own gravel and snow coming down
                    if result.get('blocked') and FILL_SHORT in result['blocked']:
                        sec['needFill']=True;return     # a vector road's dam or dip: blocks fetched, the same section again
                    if result.get('blocked'):notice=result['blocked']
                    elif result.get('ready') is True:
                        sec['stage']='check' if r.get('vector') and deep(sec) else 'gradeaside';return
                    elif result.get('removed',0)>0 or result.get('filled',0)>0:return
                    else:notice='расчистка без продвижения; нужен местный пересмотр'
                elif phase=='check' and result.get('ready') is True:
                    sec.update(stage='clear',end=result['end'],checked=time.time())
                    advance(prep,len(r['points'])-1)
                    p['note']='Проход расчищен и проверен %d/%d; покрыто %d.'%(prep['cursor'],len(r['points'])-1,r['index'])
                    if not r.get('pave',True):p['note']='Проход расчищен и проверен %d/%d; покрытие не требуется.'%(prep['cursor'],len(r['points'])-1)
                    clearance_phase(p,r)
                    return
            notice=notice or msg or 'нет подтверждения действия'
            sec['blocked']=dict(why=notice[:900],at=time.time(),phase=phase)
            if notice==DROP_BLOCK and phase=='grade' and sec.get('dropRecoveries',0)<3:
                # Routine callbacks may keep their pre-command context. Read the body at the stop.
                import ctl
                from pathlib import Path
                fresh=ctl.read_json(str(Path(ctx.data)/'claudebots'/str(ctx.id)/'state.json')) or {}
                pos=(fresh.get('bot') or {}).get('pos')
                if pos and time.time()-fresh.get('ts',0)<10:
                    sec['blocked']['recovery']=dict(pos=list(pos),stage='pickup')
        rw.change(ctx.data,pid,edit)
        if notice and hasattr(rt,'ask'):rt.ask(None,important=True,text='План дороги %d, участок %d: %s. План сохранён; после исправления дорога продолжить %d.'%(pid,index+1,notice,pid))
    return apply


def _worker(ctx,line,fallback):
    """The first resident at that line of work now (worklines.py: «W» the forest, «N» the deep), else fallback."""
    workers=sorted(int(k) for k in ctx.members if str(k).isdigit() and worklines.ctx_line(ctx, int(k))==line)
    return workers[0] if workers else fallback


CREW_LINES=('W','N','C','M')   # 15.10: the crafts too (a shovel and a pickaxe) — «чтобы прямо сейчас пошли строить»; lines of work, no roles
CREW_NEAR=12        # at the section: no walk to it first
CREW_AWAY=48        # the stage's own worker this far off: the one at the section does it


def _stage_tools(phase,sec=None):
    if phase in ('trees','treeaside'):return ('axe',)
    if phase in ('grade','gradeaside'):
        # Earth, gravel, snow and a fill want a shovel; a pickaxe only where the cut met stone (the mod said so: needs).
        # 15.10: nobody of the crew had both — every cut waited «need a carried shovel» while three shovels lay in a chest.
        if sec is not None and sec.get('needs')=='pickaxe':return ('shovel','pickaxe')
        return ('shovel',)
    return None


_helpers={}


def helpers(data,pid):
    """The hands sent from elsewhere to help with this road (courier.json road_help — 15.10 the player sent Клод): of the
    crew too, so every one of them reckons the same worker for a section (e141: Клод took sections by his own rule and stood
    on the cell the crew cut — «someone stands on this block»)."""
    import os
    out=set()
    folder=os.path.join(data,'claudebots')
    try:names=os.listdir(folder)
    except OSError:return out
    for name in names:
        if not name.isdigit():continue
        path=os.path.join(folder,name,'courier.json')
        try:stamp=os.stat(path).st_mtime_ns
        except OSError:continue
        hit=_helpers.get(path)
        if not hit or hit[0]!=stamp:
            cfg=jsonio.read(path,{})
            hit=_helpers[path]=(stamp,cfg.get('road_help') if isinstance(cfg,dict) and cfg.get('enabled') is True else None)
        if hit[1]==pid:out.add(int(name))
    return out


WORN=5              # a tool this near its end is no tool (the mod wants «a carried shovel with durability»)
FAIL_STEP_ASIDE=1800    # who failed a section (its walk, its tool, its cut) leaves it to the next for so long


def _tool_ok(ctx,bid,tool):
    """Whether bot bid carries a `tool` that is not worn out (True/False), None when its body is not known. 15.10 20:2x:
    Добрыня, the nearest with «a shovel» — flint, 2 of 180 left — held the face of road 607 for the crew: the mod refused
    him, his routine put the walk aside, and nobody else took the section."""
    try:body=ctx.body(bid)
    except (TypeError,AttributeError):return None
    if not body:return None
    rx=re.compile(r'^%s-'%tool)
    items=list(body.get('bag') or [])
    for h in ('right','left'):
        v=(body.get('hands') or {}).get(h)
        if isinstance(v,dict):items.append(v)
        elif isinstance(v,str) and v.strip():
            m=re.match(r'^(\S+)(?:\s+x\d+)?(?:\s+\((\d+)/(\d+)\))?',v.strip())
            if m:items.append(dict(code=m[1],dur=int(m[2]) if m[2] else None))
    return any(rx.search(str(i.get('code') or '').split(':')[-1]) and (i.get('dur') is None or i['dur']>WORN) for i in items)


def _doer(ctx,p,phase,worker,a,sec=None):
    """Who does the stage now. Its own trade's resident (the woodcutter fells, the miner cuts) — unless that one is far
    and one of the road's crew stands at the section with the tools: then that one (the lowest number of them, so two
    never take one tree). 15.10 the player «так туго строят дорогу»: section 33 waited 2 h 40 min for one pine — Тихон
    stood at it with an axe, Гордей, 300 m off in the village, failed nine times to get there past the collapse and then
    fell into a hole; every tree and every cut meant another resident's walk out of the village and back."""
    tools=_stage_tools(phase,sec) or ()     # survey, resurvey, check: no tool — any of the crew at the section
    def pos_of(bid):
        try:return ctx.pos(bid)
        except TypeError:return ctx.pos() if bid==ctx.id else None
    def has(t,bid):
        ok=_tool_ok(ctx,bid,t)
        if ok is not None:return ok
        try:return ctx.has(t,bid)
        except TypeError:return ctx.has(t) if bid==ctx.id else None      # (another's tools not known: None)
    failed=(sec or {}).get('failedBy') or {}
    now=time.time()
    def fresh_fail(bid):
        return now-float(failed.get(str(bid),0))<FAIL_STEP_ASIDE
    def near(bid,limit):
        pos=pos_of(bid)
        return None if not pos else geom.flat(pos,a)<=limit
    def room(bid):
        # A cut brings up what it digs: a stand-in with a full bag would only be refused (15.10 section 59).
        if phase not in ('grade','gradeaside'):return True
        try:return 16-ctx.used(bid)>=BAG_ROOM
        except (TypeError,AttributeError):return True
    armed=all(has(t,worker) is not False for t in tools)       # not known counts as armed: its own work as ever
    crew={p.get('builder')}|{int(k) for k in ctx.members if str(k).isdigit() and worklines.ctx_line(ctx, int(k)) in CREW_LINES}|helpers(ctx.data,p['id'])
    if (p.get('road') or {}).get('vector') and phase in ('grade','gradeaside'):
        # A vector road's cut or fill: the nearest of the crew with a shovel, whatever the trade (15.10: every one was the
        # miner's, Гордей with a shovel tended his yard while the sections waited).
        known=[b for b in crew if b is not None and pos_of(b) and all(has(t,b) for t in tools) and room(b)]
        known=[b for b in known if not fresh_fail(b)] or known
        if known:
            return min(known,key=lambda b:(math.dist([pos_of(b)[0],pos_of(b)[-1]],a),b))
    if near(worker,CREW_AWAY) is not False and armed and not fresh_fail(worker):return worker    # at hand: its own work
    for bid in sorted(b for b in crew if b is not None and b!=worker):
        if near(bid,CREW_NEAR) and all(has(t,bid) for t in tools) and room(bid):return bid
    if not armed:
        # Its own worker lacks a tool (15.10: the vector road's cuts went to Нарам, who had no shovel — «need a carried
        # shovel with durability» on four sections): one of the crew who has them, the nearest walks out.
        def far(bid):
            pos=pos_of(bid)
            return geom.flat(pos,a) if pos else 1e9
        able=[b for b in crew if b is not None and b!=worker and all(has(t,b) for t in tools) and room(b)]
        if able:return min(able,key=lambda b:(far(b),b))
    return worker


def recover_drops(ctx,rt,p,index,sec):
    """One real pickup, then fresh local evidence. A failed pickup never loops."""
    from routine import Deed
    import roadwork as rw
    recovery=(sec.get('blocked') or {}).get('recovery') or {}
    pos=recovery.get('pos'); rev=sec.get('revision',0)
    if not pos or recovery.get('exhausted'):return
    if not ctx.pos():return                 # out of the world now (19.10: Тихон's None stopped the panel's preflight)
    key='roadprep-%d-%d-'%(p['id'],index)
    if math.dist(ctx.pos()[::2],pos[::2])>2.5 or abs(ctx.pos()[1]-pos[1])>1:
        # Drops at a face under the ground are walked to along the road, as the face itself (e142): 15.10 20:49 the
        # pickup at 58 went «goto» straight from the village, 470 m — «no path found, walking straight», stuck — and
        # the road stood two days; straight over the plateau it is the way down into the old trenches of 59–66.
        if p['road'].get('vector') and deep(sec):
            walk=_road_walk(ctx,p['road'],index,key,rev)
            if walk is not None:
                yield walk
                return
        yield Deed(key+'pickupwalk-'+str(rev),'вернуться за остатками после копки',
                   ['goto','pos='+json.dumps(pos)],done=receipt(p['id'],index,'pickupwalk',revision=rev),
                   fail=receipt(p['id'],index,'pickupwalk',False,rev))
        return
    if recovery.get('stage')=='pickup':
        if ctx.used()>=15:return  # deposit/storage requests run before road jobs
        yield Deed(key+'pickup-'+str(rev),'подобрать остатки после расчистки дороги',['pickup','r=12'],
                   ok=r'^(picked up |nothing to pick up within )',done=receipt(p['id'],index,'pickup',revision=rev),
                   fail=receipt(p['id'],index,'pickup',False,rev))
        return
    state=ctx.state()
    if not isinstance(state.get('items'),list) or state.get('ts',0)<=recovery.get('after',0) or time.time()-state.get('ts',0)>10:return
    # State observes 16 m horizontally, 8 vertically, at most 30 entities.
    # Pickup observes 12/6 m. A truncated list cannot prove that this area is clear.
    remaining=len(state['items'])>=30 or any(not item.get('pos') or
        (math.dist(item['pos'][::2],pos[::2])<=12 and abs(item['pos'][1]-pos[1])<=6) for item in state['items'])
    def confirm(c):
        def edit(project,road):
            prep=road.get('preparation') or {}; current=prep.get('sections',{}).get(str(index),{})
            if current.get('revision',0)!=rev:return
            block=current.get('blocked') or {}
            if block.get('why')!=DROP_BLOCK:return
            current['revision']=rev+1
            if remaining:
                block['recovery'].update(exhausted=True,note='после подбора предметы всё ещё на земле')
            else:
                current.pop('blocked',None)
                current['dropRecoveries']=current.get('dropRecoveries',0)+1
        rw.change(c.data,p['id'],edit)
        if remaining and hasattr(rt,'ask'):
            rt.ask(None,important=True,text='Дорога %d: после подбора остались предметы. Копку не продолжаю; нужен осмотр участка.'%p['id'])
    yield Deed(key+'pickupcheck-'+str(rev),'проверить, что остатки расчистки подобраны',fn=confirm,quiet=True)


def advance(prep,n):
    """The cursor on past the sections cleared one after another: «cleared to» — the ones beyond it are done on their own."""
    while prep['cursor']<n and prep['sections'].get(str(prep['cursor']),{}).get('stage')=='clear':
        prep['cursor']+=1


def open_sections(prep,n,ahead=1):
    """The road's sections with work now, in order from the cursor: every surveyed one not yet cleared, then the first
    not surveyed (the frontier) — surveyed only once the one before it has its profile, its anchor. ahead: how many
    not surveyed at once (a vector road's sections lean on no neighbour: three surveyors may go at once)."""
    out=[];fresh=0
    for j in range(prep['cursor'],n):
        sec=prep['sections'].get(str(j))
        if sec and sec.get('stage')=='clear':continue
        if not sec or (sec.get('stage')=='survey' and not sec.get('profile')):
            prev=prep['sections'].get(str(j-1),{}) if j>0 else {}
            if ahead>1 or j==prep['cursor'] or prev.get('profile'):out.append((j,sec or dict(stage='survey')))
            fresh+=1
            if fresh>=ahead:break
            continue
        out.append((j,sec))
    return out


WAIT_HAZARD=600     # a section in a passing danger (a temporal storm) is left this long, then tried again
WAIT_WALK=300       # a section the walk to failed: so long


def plan(ctx,rt):
    """The road's work in parallel (15.10: «пускай они пройдутся, осмотрят всё, отметят, что нужно вскопать,
    вырубить, засыпать, и сразу параллельно ведут эти работы»): the builder surveys section after section ahead without
    waiting for the one before to be cleared — each survey gives its plan (trees, cut, fill); every worker takes the
    nearest section with work of its own (the woodcutter fells where there are trees, the miner cuts where the trees are
    gone; one of the crew at a section does it when that trade's worker is far), each section is cleared on its own.
    Before, one section at a time, every stage waiting for its own trade's resident: 33 of 78 in 30 hours."""
    from routine import Deed
    if getattr(ctx,'state',lambda:{})().get('roadPreparation')!=1:return
    here=ctx.pos()
    now=time.time()
    for p in village.projects(ctx.view):
        r=p.get('road') or {}; prep=r.get('preparation')
        if not prep or prep['phase']!='clear':continue
        n=len(r['points'])-1
        i=prep['cursor']
        advance(prep,n)                 # sections cleared ahead or mended behind (repair): the cursor on
        if prep['cursor']!=i:
            import roadwork as rw
            def onward(p2,r2,i=prep['cursor']):
                (r2.get('preparation') or {})['cursor']=i
            rw.change(ctx.data,p['id'],onward)
        if prep['cursor']>=n:continue   # (all cleared: the clearance's own end moves the road on)
        # A road nobody leads yet (roadwork.add: builder None, which project_add leaves out): its leader takes it first
        # (roadwork.take_deed) and surveys it — no help before that (24.11 «Тест-100» e2: KeyError 'builder' broke the
        # occupation «стройка»/«дорога» of 70 residents, the streets of ten new villages not taken yet).
        builder=p.get('builder')
        if builder is None:continue
        mine=[]
        try:carried=sum(c2 for code,c2 in ctx.bag() if code.startswith(('soil-','cobblestone-')))
        except (AttributeError,TypeError):carried=0
        for j,sec in open_sections(prep,n,3 if r.get('vector') else 1):
            a=r['points'][j]
            if sec.get('waitUntil',0)>now:continue
            block=sec.get('blocked')
            if block and (HAZARD.search(block.get('why') or '') or _drops_left(block)):
                if now-block.get('at',0)<(WAIT_DROPS if _drops_left(block) else WAIT_HAZARD):continue
                import roadwork as rw
                def unblock(p2,r2,j=j):
                    s=(r2.get('preparation') or {}).get('sections',{}).get(str(j)) or {}
                    if HAZARD.search((s.get('blocked') or {}).get('why') or '') or _drops_left(s.get('blocked') or {}):
                        s.pop('blocked',None);s['revision']=s.get('revision',0)+1
                rw.change(ctx.data,p['id'],unblock)
                continue
            if block:
                if block.get('why')==DROP_BLOCK and ctx.id==_doer(ctx,p,'grade',_worker(ctx,'N',builder),a):
                    mine.append((math.dist([here[0],here[-1]],a) if here else 0,j,sec,'recover'))
                continue
            phase=sec['stage']
            if r.get('vector'):
                # (the survey a little further: 15.10 Тихон walked to section 68 on the far plateau, past the trench, and
                # went round «not loaded» there while the work stood at 22)
                if j>=prep['cursor']+VECTOR_WINDOW+(4 if phase in ('survey','resurvey') else 0):continue
            if r.get('vector') and phase not in ('survey','resurvey'):
                if phase=='check' and j>0 and (prep['sections'].get(str(j-1)) or {}).get('stage')!='clear':continue
                if phase in ('grade','gradeaside') and deep(sec):
                    if not face(prep,j):continue        # a trench nobody could leave: only from the road done (e142)
                    if phase=='gradeaside':
                        # Dug as the face, the digger stands in the passage it opened: nowhere «aside» in a tunnel —
                        # the check walks past it.
                        import roadwork as rw
                        def walked(p2,r2,j=j):
                            s2=(r2.get('preparation') or {}).get('sections',{}).get(str(j)) or {}
                            if s2.get('stage')=='gradeaside':s2['stage']='check';s2['revision']=s2.get('revision',0)+1
                        rw.change(ctx.data,p['id'],walked)
                        continue
            worker=_worker(ctx,'W',builder) if phase in ('trees','treeaside') else _worker(ctx,'N',builder) if phase in ('grade','gradeaside') else builder
            if _doer(ctx,p,phase,worker,a,sec)!=ctx.id:continue
            if phase=='trees' and not ctx.has('axe'):continue
            # A miner closes an existing trench before taking any road-cut work.
            if phase=='grade' and _worker(ctx,'N',builder)==ctx.id:
                import minework
                if ((minework.ledger(ctx).get('survey') or {}).get('pit')):continue
            d=math.dist([here[0],here[-1]],a) if here else 0
            if r.get('vector') and phase=='grade' and sec.get('needFill') and carried<16:
                continue                # a dip short of fill: for one who carries earth or cobblestone (Клод brings it)
            if r.get('vector') and phase=='grade' and sec.get('fill',0)>0 and carried>=32:
                d-=1000                 # earth in the bag from a cut: first to a dip that wants it
            mine.append((d,j,sec,phase))
        if not mine:continue
        mine.sort(key=lambda m:(m[0],m[1]))         # the nearest first: at hand, then the next along the road
        _,i,sec,phase=mine[0]
        if phase=='recover':
            yield from recover_drops(ctx,rt,p,i,sec)
            return
        yield from stage_deeds(ctx,rt,p,i,sec,phase)
        return


def stage_deeds(ctx,rt,p,i,sec,phase):
    """The deed of one stage of one section (with the walk to it, and the fill fetched for a hole first)."""
    from routine import Deed
    r=p['road']
    a,b=r['points'][i:i+2]; key='roadprep-%d-%d-'%(p['id'],i);rev=sec.get('revision',0)
    if phase=='grade' and (sec.get('needFill') or sec.get('repair')):
        fill=sum(n for c,n in ctx.bag() if c.startswith(('soil-','cobblestone-')))
        # A vector road's dip takes blocks by the hundred (15.10: ~2100 under the line from the village to the mine):
        # two stacks at a time; the village's quarry when the stores have none.
        carry=VECTOR_CARRY if r.get('vector') else FILL_CARRY
        if fill<carry:
            import routine as _routine
            d=_routine.from_store(ctx,'soil',carry-fill) or _routine.from_store(ctx,'cobblestone',carry-fill)
            # (No quarry: 15.10 its pit at 505520 caught Нарам and Гордей. A vector road's fill is its own cut's earth and
            # the cobblestone Клод brings from the house — roadcarry.py; a dip waits for whoever carries some.)
            if d:
                yield d
                return
    if r.get('vector') and (phase=='check' or (phase=='grade' and deep(sec))):
        walk=_road_walk(ctx,r,i,key,rev)
        if walk is not None:
            yield walk
            return
    if math.dist(ctx.pos()[::2],a)>12:
        yield Deed(key+'approach-'+str(rev),'подойти к намеченной трассе дороги (участок %d)'%(i+1),['travel','%d,%d'%tuple(a)],
                   done=receipt(p['id'],i,'approach',revision=rev),fail=receipt(p['id'],i,'approach',False,rev))
        return
    if phase=='trees':
        x,z=sec['trees'][0]
        yield Deed(key+'tree-'+str(rev),'вырубить дерево по плану дороги (участок %d)'%(i+1),['chop','x=%d'%x,'z=%d'%z,'r=1'],
                   ok=r'felled|chopped|cut down',done=receipt(p['id'],i,'tree',revision=rev),fail=receipt(p['id'],i,'tree',False,rev))
        return
    native='survey' if phase=='resurvey' else 'aside' if phase in ('treeaside','gradeaside') else phase
    args=['roadprep','mode='+native,'path='+json.dumps([a,b]),'width=%d'%r['width']]
    if phase not in ('survey','resurvey'):args+=['profile='+json.dumps(sec['profile'])]
    if r.get('vector'):args+=['vector=true']       # tunnels, fills under the line, shallow water filled (RoadPreparation.cs)
    elif sec.get('smooth') and phase in ('grade','check'):args+=['fill=true']    # a street over the land: its dips filled
    label={'survey':'обмерить рельеф для плана дороги','resurvey':'проверить деревья после рубки','treeaside':'освободить трассу после рубки','gradeaside':'уступить проход после копки','grade':'срезать грунт и камень по профилю дороги','check':'проверить и пройти расчищенный участок'}[phase]
    yield Deed(key+phase+'-'+str(rev),label+' (участок %d)'%(i+1),args,ok=r'^roadprep ',done=receipt(p['id'],i,phase,revision=rev),fail=receipt(p['id'],i,phase,False,rev))


def _on_line(r,ab,here,side=2.5,up=1.5):
    """Whether the bot stands on the vector road's stretch a→b: by its axis (side) at the line's level (up)."""
    if not here or len(ab)<2:return False
    (ax,az),(bx,bz)=ab
    dx,dz=bx-ax,bz-az;l2=dx*dx+dz*dz
    t=0.0 if not l2 else max(0.0,min(1.0,((here[0]-.5-ax)*dx+(here[-1]-.5-az)*dz)/l2))
    x,z=ax+dx*t,az+dz*t
    return math.dist([here[0]-.5,here[-1]-.5],[x,z])<=side and abs(here[1]-vector_level(r,round(x),round(z)))<=up


def _road_walk(ctx,r,i,key,rev):
    """The way onto a vector road's section i for its check: along the road itself, from the nearest place before it
    where the road meets the ground (an embankment is got up on only there). 15.10 the checks of 22–29 stood «no path»:
    the walker came to the low ground beside the fill, four blocks under its top, with no way up near. None: on it."""
    from routine import Deed
    pts=r['points'];prep=r['preparation'];pid=int(key.split('-')[1])
    hooks=dict(done=receipt(pid,i,'approach',revision=rev),fail=receipt(pid,i,'approach',False,rev))
    here=ctx.pos()
    start=[pts[i][0]+.5,vector_level(r,*pts[i]),pts[i][1]+.5]
    if math.dist(here[::2],start[::2])<=3 and abs(here[1]-start[1])<=1.5:return None
    # Already in the section's own passage (the face moved on from its start as it was dug): no walk.
    if _on_line(r,pts[i:i+2],here):return None
    entry=0
    for k in range(i,-1,-1):
        obs=((prep['sections'].get(str(k)) or {}).get('observation') or {}).get('columns') or []
        c0=next((c for c in obs if c.get('x')==pts[k][0] and c.get('z')==pts[k][1]),None)
        # (within a block: before a fill the road is not over the ground, before a cut not under it — 15.10 e142, the
        # entry of a cut was its own deep point, and the walk went «travel» there: down into the cut)
        if c0 is not None and abs(vector_level(r,*pts[k])-1-c0['y'])<=1:
            entry=k;break
    path=[[q[0]+.5,vector_level(r,*q),q[1]+.5] for q in pts[entry:i+1]]
    # Already on the road between the entry and the section: from the point after the stretch it stands on.
    onroad=[n for n,q in enumerate(path) if math.dist(here[::2],q[::2])<=3 and abs(here[1]-q[1])<=1.5]
    onroad+=[n+1 for n in range(len(path)-1) if _on_line(r,pts[entry+n:entry+n+2],here)]
    if onroad:
        path=path[min(max(onroad),len(path)-1):]
    elif math.dist(here[::2],path[0][::2])>12:
        e=pts[entry]
        return Deed(key+'approach-'+str(rev),'подойти к началу насыпи дороги (участок %d)'%(entry+1),['travel','%d,%d'%tuple(e)],**hooks)
    return Deed(key+'approach-'+str(rev),'пройти по готовой дороге к участку %d'%(i+1),['goto','path='+json.dumps(path)],**hooks)


def paving(ctx,rt,p):
    from routine import Deed
    import roadwork as rw
    r=p['road'];prep=r['preparation']
    if not r.get('pave',True) or prep['phase']!='pave' or ctx.state().get('roadPreparation')!=1:return
    blocked=r.get('blocked') or {}
    if blocked.get('materials'):
        if rw.short_of_paving(ctx,r) is None:
            yield Deed('roadprep-supplied-%d'%p['id'],'пополнены материалы покрытия',fn=lambda c:rw.reopen(c.data,p['id']))
        else:
            d=rw.supply_paving(ctx,r)
            if d is not None:yield d
        return
    if blocked:return
    i=r['index'];sec=prep['sections'].get(str(i))
    if not sec or sec.get('stage')!='clear':return
    a,b=r['points'][i:i+2];key='roadprep-%d-%d-'%(p['id'],i)
    if math.dist(ctx.pos()[::2],a)>12:
        yield Deed(key+'pavewalk','вернуться к участку для покрытия',['travel','%d,%d'%tuple(a)],fail=receipt(p['id'],i,'pave',False))
        return
    args=['roadprep','mode=pave','path='+json.dumps([a,b]),'width=%d'%r['width'],'profile='+json.dumps(sec['profile'])]
    if rw.surface(r)!='packeddirt':args.append('what='+rw.surface(r))      # (architect v2: a stone street)
    yield Deed(key+'pave','покрыть подготовленное полотно дороги',args,ok=r'^roadprep ',done=receipt(p['id'],i,'pave'),fail=receipt(p['id'],i,'pave',False))


def recover(job,good):
    m=re.fullmatch(r'roadprep-(\d+)-(\d+)-(survey|resurvey|tree|treeaside|grade|gradeaside|check|approach|pave|pavewalk|pickup|pickupwalk)(?:-(\d+))?',job.get('key',''))
    if not m:return None
    phase='pave' if m[3]=='pavewalk' else m[3]
    return receipt(int(m[1]),int(m[2]),phase,good,int(m[4]) if m[4] else None) if m[3]!='pavewalk' or not good else None


def map_view(data):
    result=[]
    for _,v in village._places(village.load(data)):
        for p in v.get('projects',[]):
            r=p.get('road') or {}
            if not r or p.get('state')=='dropped':continue
            prep=r.get('preparation') or {};rows=[]
            for i,(a,b) in enumerate(zip(r['points'],r['points'][1:])):
                sec=prep.get('sections',{}).get(str(i),{})
                state='paved' if i<r['index'] else 'clear' if i<prep.get('cursor',0) or sec.get('stage')=='clear' else 'blocked' if sec.get('blocked') else sec.get('stage','unknown')
                rows.append(dict(a=a,b=b,state=state,cut=sec.get('cut'),removed=sec.get('removed',0),trees=len(sec.get('trees',[])),why=(sec.get('blocked') or {}).get('why')))
            result.append(dict(id=p['id'],title=p['title'],width=r['width'],segments=rows,summary=brief(p)))
    return dict(ok=True,roads=result)
