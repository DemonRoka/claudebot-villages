"""Measured station processes exposed through the ordinary item-goal planner."""
import math
import uuid

NAMES = {'pulverize':'Дробление', 'press':'Отжим', 'distill':'Перегонка', 'cement':'Цементация',
         'coke':'Коксование', 'bloomery':'Сыродутная печь', 'helve':'Автомолот',
         'charcoal':'Углежжение', 'weld':'Сварка наковальни', 'curds':'Сыроделие',
         'ripen':'Созревание', 'meal':'Готовка в котелке', 'pie':'Пирог'}

def orphan(plan, record, alive):
    """The mod's one unfinished batch belongs to a plan that is gone (neither the current one nor set aside), and this plan
    wants a station process itself: it is this plan's to finish first — the mod takes no other batch while it stands
    («unfinished production …; resume that order», 16.11 «Проба» e162: Ярополк's table plan wanted charcoal, the batch
    of a plan long ended stood «working», refused ×12 and the plan «ждёт условий» for good), as a player collects his
    old charcoal pit before he stacks a new one."""
    process_id=str(record.get('id') or '')
    if alive is None or ':' not in process_id or process_id.split(':')[0] in alive:
        return False
    return any((s.get('order') or {}).get('do')=='produce' for s in plan.get('steps') or [])


def recovery(plan, state, book, alive=None):
    """A loaded machine outlives a failed action, respawn or graph refresh. alive: the ids of the bot's plans that still
    are (the current, the ones set aside) — a batch of none of them is taken up by a plan that wants production (orphan)."""
    record=(state.get('bot',{}).get('production') or {})
    process_id=record.get('id','')
    if record.get('phase') in (None,'new','done'):
        return None
    taken=False
    if not process_id.startswith(str(plan['id'])+':'):
        if not orphan(plan, record, alive):
            return None
        taken=True
    recipe=next((r for r in book if r['id']==record.get('recipe')),None)
    if recipe is None:
        raise ValueError('Рецепт незаконченной партии отсутствует в каталоге: '+process_id)
    if recipe['kind']=='charcoal' and _in_village_wood(record.get('pos'),_village_wood()):
        return None  # (№55: a batch begun on the village's woodpile is not taken up again — the mod leaves it, a new one goes)
    burning=burns(recipe,record)
    if burning is not None:
        return burning  # (its pit smoulders, its bloomery smelts by itself: the body is free till the mod says it is done)
    needs=[dict(item='='+r['options'][0],n=r['n']) for r in recipe['needs'] if r.get('tool') and len(r['options'])==1]
    if recipe['kind']=='cement':needs.append(dict(item='=charcoal',n=32))
    if recipe['kind']=='charcoal' and record.get('phase')=='working':
        needs.append(dict(item='=drygrass',n=1))  # (№58: the lid's firepit is lit with it — a batch taken up again too)
    return dict(label='Продолжить: '+NAMES[recipe['kind']]+(' (начатое прежним делом)' if taken else ''),
        resume=True,graphLeaf=True,needs=needs,
        order=dict(do='produce',recipe=recipe['id'],processId=process_id,station=recipe['station'],
                   pos=record['pos'],resume=True,buildSite=False),
        proof=dict(kind='production',processId=process_id),recipe=recipe['id'])

BURNS=('charcoal','bloomery')   # station works that go by themselves once lit (works.json, Ready.cs)
BURN_RETRY=60                   # seconds between two looks at the mod's record while it burns


def burns(recipe, record, data=None, now=None):
    """A batch lit and going by itself (15.11 the owner: «produce держит тело, пока горит» — Ярополк ~20 min by his pit
    «waiting for native smouldering»): while the mod's record (claudebots/works.json) of its station says «burning», a wait
    step with no order — the body is free for other work (workplan_runtime.holds), the step looked at again every
    BURN_RETRY; None when it is not burning (or the record is not known): «Продолжить» goes and collects the output."""
    if recipe.get('kind') not in BURNS or record.get('phase')!='working' or not isinstance(record.get('pos'),list):
        return None
    import time
    now=time.time() if now is None else now
    if data is None:
        try:
            import ctl
            data=ctl.data_path()
        except Exception:  # noqa: BLE001
            return None
    import parked
    w={'kind':recipe['kind'],'pos':[int(c) for c in record['pos'][:3]]}
    rows=parked._works(data)
    row=next((r for r in rows or [] if r.get('kind')==w['kind'] and parked._same_pos(r.get('pos'),w['pos'])),None)
    if row is None or row.get('state')!='burning' or now>parked._num(row.get('until'),now)+parked.LATE:
        return None
    until=parked._num(row.get('until'),now)
    till=time.strftime('%H:%M',time.localtime(until))
    what=parked.KIND_RU.get(w['kind'],w['kind'])
    return dict(label='Ждёт: %s у %d,%d горит само (до %s) — тело свободно, потом заберу'%(what,w['pos'][0],w['pos'][2],till),
                why='wait',burnWait=dict(w,until=until),retryEvery=BURN_RETRY,graphLeaf=True,proof=dict(kind='burning'),
                recipe=recipe['id'])


VILLAGE_WOOD=('woodpile','logstack','yard')     # the board's records (done) of the village's stock on the ground
WOOD_OFF=3                                       # a charcoal pit's cells this far off the stores and the hearth at least


def _village_wood():
    """(boxes [x1,z1,x2,z2,y], points [x,y,z]) of every place's woodpiles, log stacks and yards, and its stores and hearth."""
    boxes,points=[],[]
    try:
        import ctl
        import village
        b=village.load(ctl.data_path())
        places=list(b.get('villages') or [])+([b['base']] if isinstance(b.get('base'),dict) else [])
    except Exception:  # noqa: BLE001 — no board: nothing kept off
        return boxes,points
    for v in places:
        for k,rec in (v.get('done') or {}).items():
            if str(k).startswith(VILLAGE_WOOD) and isinstance(rec,dict) and isinstance(rec.get('at'),list) and len(rec['at'])>=3:
                x0,y0,z0=[int(c) for c in rec['at'][:3]]
                boxes.append([x0,z0,x0+int(rec.get('w',4))-1,z0+int(rec.get('d',2))-1,y0])
        for s in v.get('stores') or []:
            if isinstance(s.get('pos'),list) and len(s['pos'])>=3:
                points.append([int(c) for c in s['pos'][:3]])
        h=(v.get('hearth') or {}).get('pos') if isinstance(v.get('hearth'),dict) else None
        if isinstance(h,list) and len(h)>=3:
            points.append([int(c) for c in h[:3]])
    return boxes,points


def _in_village_wood(pos,keep_off):
    if not isinstance(pos,list) or len(pos)<3:
        return False
    x,y,z=[int(c) for c in pos[:3]]
    boxes,points=keep_off
    if any(b[0]-1<=x<=b[2]+1 and b[1]-1<=z<=b[3]+1 and abs(y-b[4])<=2 for b in boxes):
        return True
    return any(max(abs(x-p[0]),abs(z-p[2]))<=WOOD_OFF and abs(y-p[1])<=3 for p in points)


def step(recipe, inventory, world):
    import workprocess
    prefix=recipe['station']
    candidates=[o for o in world.get('objects',[]) if workprocess.block_of(o).startswith(prefix+'-') or workprocess.block_of(o)==prefix]
    if recipe['kind']=='curds':
        candidates=[o for o in candidates if not o.get('sealed') and str(o.get('liquid') or '').split(':')[-1]=='cottagecheeseportion' and o.get('litres',0)>=25]
    if recipe['kind']=='cement':
        candidates=[o for o in candidates if workprocess.block_of(o).endswith(('-north','-east'))]
    if recipe['kind']=='pie':
        candidates=[o for o in candidates if o.get('worktop','air')=='air']
    if recipe['kind']=='charcoal':
        candidates=[o for o in candidates if o.get('planned') or any(str(c.get('code','')).split(':')[-1]=='firewood' and c.get('n')==32 for c in o.get('contents',[]))]
        # Not the village's own wood: the woodpile, the log stacks and the yard are its stock, and a pit by the stores or the
        # hearth burns beside them (07.11 «Брод» №51: the anvil's charcoal step took the woodpile by the store, 8 piles of 32,
        # for its pit — «cover them with soil first» — the village's firewood would have burnt there).
        keep_off=_village_wood()
        candidates=[o for o in candidates if not _in_village_wood(o.get('pos'),keep_off)]
    missing = [s['name'] for s in workprocess.station_requirements(recipe['kind'], world.get('objects', [])) if not s['available']]
    if not candidates or missing:
        return dict(label='Нужно рабочее место: '+(', '.join(missing) or workprocess.STATION_LABELS.get(prefix, prefix)),proof=dict(kind='inventory',item='='+recipe['output'],target=inventory.get(recipe['output'],0)+recipe['quantity']),why='station',graphLeaf=True)
    pos=world.get('pos') or [0,0,0]
    station=min(candidates,key=lambda o:math.dist(o['pos'],pos))
    needs=[]
    for req in sorted(recipe['needs'],key=lambda q:not q.get('tool')):
        if recipe['kind']=='curds' and req.get('litres'):
            continue  # The linen takes 25 L directly from its selected barrel.
        if req['options']==['waterportion']:
            continue  # Native adapter draws cooling water at the actual pond.
        code=workprocess.most(req['options'],inventory,world,tool=req.get('tool',False))
        n=4 if recipe['kind']=='charcoal' and code=='firewood' and not station.get('planned') else req['n']
        needs.append(dict(item='='+code,n=n,onStart=not req.get('tool')))
    if recipe['kind']=='charcoal' and not any(q['item']=='=drygrass' for q in needs):
        # The lid is a firepit lit on the pile: a dry grass to light it (08.11 «Брод» №58: «I need 1 dry grass and have 0»
        # after the gaps were closed — the step had not asked for it, the neighbours' 13 and 9 lay unused)
        needs.append(dict(item='=drygrass',n=1,onStart=True))
    plan=world.get('plan') or {}
    process_id=str(plan.get('id','goal'))+':'+uuid.uuid4().hex
    return dict(label=NAMES[recipe['kind']]+': '+recipe['output'],
        order=dict(do='produce',recipe=recipe['id'],processId=process_id,station=prefix,
                   pos=station['pos'],resume=True,buildSite=bool(station.get('planned'))),
        proof=dict(kind='production',processId=process_id),needs=needs,resume=True,graphLeaf=True,recipe=recipe['id'])
