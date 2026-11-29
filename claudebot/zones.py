"""Settlement-owned 3D zones, observations and reusable procedures.

Definitions survive workers. Observations never authorize a new use without a
new native survey. Procedures are copied into the existing durable work journal.
"""
import copy
import hashlib
import json
import math
import re
import time
import uuid
from pathlib import Path
import jsonio
import workplaces
import workplans

KINDS={
 'charcoal':('Угольная камера',['обжиг угля','загрузка','сбор угля']),
 'garden':('Огород',['посадка','прополка','сбор урожая','подготовка к зиме']),
 'orchard':('Сад',['сбор плодов','черенки','посадка черенков','прививка','уборка засохших черенков']), 'mine':('Шахта',['разведка','проходка','добыча']),
 'quarry':('Карьер',['добыча грунта','добыча камня','каменные блоки']),
 'husbandry':('Хозяйство',['кормление','сбор продукции']),
 'home':('Дом',['осмотр']), 'workshop':('Мастерская',['изготовление']),
 'kiln':('Печь',['обжиг']), 'storage':('Склад',['пополнение','выдача']),
 'custom':('Рабочая зона',['осмотр']),
 'dig':('Раскопка',['выровнять','раскопать']),   # 15.11: everything natural inside is dug out (levelwork.py)
 'reeds':('Рогоз',['посадка корней','срезка верхушек','выкопка корней']),   # 16.11: a bed of cattail (reedwork.py): the game wants fertile ground only, no water
 'firing':('Обжиг (ямные печи)',['ямные печи','обжиг'])}   # 15.11: the village's place for pit kilns (kilnsite.py); on the map in its own colour
STATES={'active','planned','depleted','paused','retired'}
ALIASES={'рогоз':'reeds','камыш':'reeds','грядка-рогоза':'reeds','раскопка':'dig','обжиг':'firing','печная':'firing','ямные-печи':'firing','огород':'garden','сад':'orchard','шахта':'mine','карьер':'quarry','хозяйство':'husbandry',
 'дом':'home','мастерская':'workshop','печь':'kiln','уголь':'charcoal','склад':'storage'}
ALLOWED={'craft','smith','grind','dough','bake','roast','meal','pie','knap','clay','harvest','plant','till',
 'weed','mow','dig','mine','feed','take','store','goto','scrape','groundwork','orchard'}
POINTS={'pos','at','quern','oven','firepit','anvil','forge','table'}
SPATIAL=ALLOWED-{'craft','dough'}

def root(data): return Path(data)/'claudebots/zones'
def _read(p,default=None):
    # A file the server or the panel is writing that moment (admin-players.json every second): a few quick tries, then
    # the error as before — never a default in place of a busy registry (it would be written back over the zones).
    # 17.10 e181: «PermissionError … admin-players.json» stopped Аве's routine.
    for attempt in range(6):
        try:return json.loads(Path(p).read_text(encoding='utf8'))
        except FileNotFoundError:return {} if default is None else default
        except (PermissionError,ValueError):
            if attempt==5:raise
            time.sleep(0.05*(attempt+1))
def registry(data):return _read(root(data)/'registry.json',dict(version=1,zones={}))
def _write(data,r):workplans.atomic(root(data)/'registry.json',r)
def _lock(data):return workplaces._lock(data,'_zones')
def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',value):
        raise ValueError('ID зоны: латинские буквы, цифры, дефис; до 64 знаков.')
    return value
def boxes(value):
    if not isinstance(value,list) or not 1<=len(value)<=8:raise ValueError('Нужно 1–8 объёмов.')
    out=[];volume=0
    for b in value:
        if not isinstance(b,list) or len(b)!=6 or any(type(v) is not int for v in b):raise ValueError('Объём: x1,y1,z1,x2,y2,z2, целые координаты.')
        if any(b[i]>b[i+3] or b[i+3]-b[i]>127 for i in range(3)) or min(b)<0 or b[1]<1:
            raise ValueError('Границы перепутаны, вне мира или шире 128 клеток.')
        volume+=math.prod(b[i+3]-b[i]+1 for i in range(3));out.append(b[:])
    if volume>32768:raise ValueError('За один осмотр не больше 32768 клеток; раздели большую зону на дочерние.')
    return out
def contains(z,p):return any(all(b[i]<=p[i]<b[i+3]+1 for i in range(3)) for b in z['boxes'])
def overlap(a,b):return any(all(x[i]<=y[i+3] and y[i]<=x[i+3] for i in range(3)) for x in a['boxes'] for y in b['boxes'])
def get(data,zid):
    z=registry(data)['zones'].get(identifier(zid))
    if z is None:raise ValueError('Зона не найдена: '+zid)
    return z
def define(data,zid,name,kind,bounds,place=None,parent=None,source=None,extra=None):
    identifier(zid);kind=ALIASES.get(kind,kind);bounds=boxes(bounds)
    if kind not in KINDS:
        # e498 (10.11): Аве asked to mark a hay meadow tried «сенокос» as a zone type three times and got only «unknown type».
        # A meadow is no zone: it is a point of the yard's hay plan (hayplan add here).
        raise ValueError('Неизвестный тип зоны «%s». Типы: %s. Луг для сена — не зона: стань на лугу и скажи `hayplan add here` '
                         '(или `hayplan add x,z`), распорядок будет косить там.'%(kind,', '.join(sorted(set(KINDS)|set(ALIASES)))))
    if not isinstance(name,str) or not name.strip() or len(name)>100:raise ValueError('Название: 1–100 знаков.')
    import village
    board=village.load(str(data))
    if place is not None and (type(place) is not int or not any(v['id']==place for v in board['villages'])):raise ValueError('Поселение не найдено.')
    with _lock(data):
        r=registry(data);old=r['zones'].get(zid,{})
        if old.get('run'):raise ValueError('Сначала заверши или отмени запуск в зоне.')
        if parent:
            p=r['zones'].get(parent)
            if not p or p['place']!=place:raise ValueError('Родитель должен быть зоной того же селения.')
            cursor=p
            while cursor:
                if cursor['id']==zid:raise ValueError('Цикл вложенности зон.')
                cursor=r['zones'].get(cursor.get('parent'))
            for b in bounds:
                if not any(all(pb[i]<=b[i] and b[i+3]<=pb[i+3] for i in range(3)) for pb in p['boxes']):raise ValueError('Дочерний объём выходит за родительский.')
        candidate=dict(id=zid,name=name.strip(),kind=kind,place=place,parent=parent,boxes=bounds,
            world=_read(Path(data)/'admin-players.json').get('world'),
            revision=old.get('revision',0)+1,status=old.get('status','active'),procedures=old.get('procedures',{}),
            created=old.get('created',time.time()),updated=time.time(),source=source or old.get('source'))
        for key in ('instructions','assignedBot','settingsRevision','lastRun','farm','geometryOverride','orchard','kiln','named'):
            if key in old:candidate[key]=copy.deepcopy(old[key])
        if extra:candidate.update(copy.deepcopy(extra))
        for child in r['zones'].values():
            if child.get('parent')==zid and (child['place']!=place or any(not any(all(pb[i]<=b[i] and b[i+3]<=pb[i+3] for i in range(3)) for pb in bounds) for b in child['boxes'])):
                raise ValueError('Новые границы исключают дочернюю зону.')
        r['zones'][zid]=candidate;_write(data,r)
    if kind=='reeds' and place is not None:
        try:        # the bed's middle on the village's board as a find of cattails: the tops and roots are taken there as at a wild patch
            b0=bounds[0];village.add_finds(str(data),place,[('cattails',[(b0[0]+b0[3])//2,b0[1],(b0[2]+b0[5])//2])],'зона «%s»'%candidate['name'])
        except Exception:pass
    return candidate
def rename(data,zid,name):
    # 28.11 (panel review № 11): the name only — the survey, works and run stay. A building's frame keeps a name given here
    # (import_buildings would put the building's own name back otherwise).
    if not isinstance(name,str) or not name.strip() or len(name)>100:raise ValueError('Название: 1–100 знаков.')
    with _lock(data):
        r=registry(data);z=r['zones'].get(identifier(zid))
        if z is None:raise ValueError('Зона не найдена: '+zid)
        z['name']=name.strip();z['updated']=time.time()
        if (z.get('source') or {}).get('building') is not None:z['named']=True
        _write(data,r)
    return z
def remove(data,zid):
    # 28.11 (panel review № 11): a zone is deleted from the zone window. Not while a work runs in it, not with zones inside
    # it, and not a building's frame (import_buildings brings it back while the building stands).
    with _lock(data):
        r=registry(data);z=r['zones'].get(identifier(zid))
        if z is None:raise ValueError('Зона не найдена: '+zid)
        if z.get('run'):raise ValueError('В зоне идёт работа: сначала остановите или отмените её.')
        kids=[c['name'] for c in r['zones'].values() if c.get('parent')==zid]
        if kids:raise ValueError('Внутри есть другие зоны: %s. Сначала удалите их.'%', '.join(kids))
        if (z.get('source') or {}).get('building') is not None:
            raise ValueError('Это рамка постройки: пока постройка стоит, зона вернётся сама. Можно убрать её отметку с карты '
                             'или поставить состояние «Выведена из работы».')
        r['zones'].pop(zid);_write(data,r)
    # its survey requests too (a redefinition leaves the earlier one behind), so the scanner does not look at a zone that is gone
    def ours(p):return jsonio.read(p,{},kind=dict).get('zoneId')==zid
    for p in [root(data)/'snapshots'/(zid+'.json')]+[p for p in (root(data)/'requests').glob('*.json') if ours(p)]:
        try:p.unlink(missing_ok=True)
        except OSError:pass
    return z
def status(data,zid,value):
    if value not in STATES:raise ValueError('Статус: '+', '.join(sorted(STATES)))
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)];z['status']=value;z['updated']=time.time();_write(data,r)
    return z

def request(data,zid,force=False):
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)];pending=z.get('pending')
        if pending and time.time()-pending['at']<120 and not force:return pending['id']
        rid=uuid.uuid4().hex
        workplans.atomic(root(data)/'requests'/f'{rid}.json',dict(requestId=rid,zoneId=zid,revision=z['revision'],boxes=z['boxes']))
        z['pending']=dict(id=rid,at=time.time());_write(data,r);return rid

def analyze(z,snapshot):
    rows=snapshot['cells'];known=[c for c in rows if not c.get('unknown')]
    cells={tuple(c['pos']):c for c in known};counts={};items={}
    for c in known:
        code=c['code'].split(':')[-1];counts[code]=counts.get(code,0)+1
        for item in c.get('contents',[]):items[item['code']]=items.get(item['code'],0)+item['n']
    structural=[{k:c[k] for k in ('pos','code','fluid','collision','barrier','open') if k in c} for c in known]
    expected={ (x,y,zz) for b in z.get('boxes',[]) for y in range(b[1],b[4]+1) for zz in range(b[2],b[5]+1) for x in range(b[0],b[3]+1) }
    coverage=not expected or (set(cells)==expected and len(rows)==len(expected))
    result=dict(complete=coverage and len(known)==len(rows) and not snapshot.get('error'),unknown=len(rows)-len(known),coverage=coverage,
        blocks=counts,items=items,portals=[c for c in known if c.get('portal')],
        fingerprint=hashlib.sha256(json.dumps(structural,sort_keys=True).encode()).hexdigest(),
        scanned=snapshot['finished'],requestId=snapshot['requestId'],error=snapshot.get('error'),
        entities=snapshot.get('entities',[]),entitiesTruncated=snapshot.get('entitiesTruncated',False),crops=snapshot.get('crops',[]))
    if z['kind']=='charcoal':
        piles=[c for c in known if c['code'].split(':')[-1]=='groundstorage' and any(i['code'].split(':')[-1]=='firewood' for i in c.get('contents',[]))]
        if not piles:result['charcoal']=dict(state='unknown',reason='Нет поленниц для определения камеры; нужен заданный внутренний объём.')
        else:
            # The chamber is the closed space round the piles (to walls, the kiln's door and the hatch), not the piles'
            # bounding box: 17.10 with 7 piles at one wall the box said «448 short» of a 75-cell chamber 2193 short, and
            # Михаил promised the player 448 (charcoalchamber.survey). Disconnected piles stay ambiguous.
            import charcoalchamber
            s=charcoalchamber.survey(known)
            lo,hi=s['box'][:3],s['box'][3:]
            result['charcoal']=dict(state={'ok':'candidate'}.get(s['state'],s['state']),interior=s['box'],cells=s['interior'],
                piles=s['piles'],empty=s['fill'],missingFirewood=s['need'],topup=s['topup'],door=s['door'],leaks=s['leaks'],
                gaps=s['gaps'],ignitions=s['ignitions'],withinSize=all(hi[i]-lo[i]+1<=11 for i in range(3)),
                executionReady=False,reason='Закладывают жители навыком `яма` (или `камера`): `яма заложить` — поленницы из сумки от дальней стены к двери, '
                    '`яма разжечь` — крышка и огонь; без слова — что заложено и сколько дров ещё нужно.')
    return result

def collect(data):
    with _lock(data):
        r=registry(data);changed=False;consumed=[]
        for z in r['zones'].values():
            run=z.get('run')
            if run:
                p=workplans.read(data,run['bot'])
                if p.get('zone',{}).get('reservation')==run['reservation']:
                    rec=dict(run,plan=p['id'],phase=p['phase'],step=p['index'],paused=bool(p.get('paused')),reason=p.get('reason'))
                    if p['phase'] in workplans.TERMINAL:z['lastRun']=rec;z.pop('run');changed=True
                    elif rec!=run:z['run']=rec;changed=True
            pending=z.get('pending')
            if not pending:continue
            result_path=root(data)/'results'/(pending['id']+'.json')
            s=_read(result_path)
            if not s:
                if time.time()-pending['at']>120:
                    z['scanError']='Сканер не ответил за 120 секунд.';z.pop('pending');changed=True
                continue
            if s.get('requestId')!=pending['id'] or s.get('zoneId')!=z['id'] or s.get('revision')!=z['revision'] or (z.get('world') and s.get('world')!=z['world']):
                z['scanError']='Ответ относится к другой версии зоны.'
            else:
                previous=z.get('observation',{});obs=analyze(z,s)
                obs['changed']=bool(previous and previous.get('fingerprint')!=obs['fingerprint'])
                z['observation']=obs;z['scanError']=s.get('error');z['updated']=time.time()
                workplans.atomic(root(data)/'snapshots'/(z['id']+'.json'),s)
            z.pop('pending',None);changed=True;consumed.append(result_path)
        if changed:_write(data,r)
        # Keep the latest full snapshot per zone, not an unbounded file per tick.
        # Persist registry first so a crash cannot discard an unrecorded result.
        for path in consumed:
            try:path.unlink(missing_ok=True)
            except OSError:pass
    return r

def view(data,place='all'):
    import_buildings(data)
    r=collect(data);out=[]
    for z in r['zones'].values():
        if place!='all' and z['place']!=place:continue
        row=copy.deepcopy(z);row['kindName']=KINDS[z['kind']][0];row['suggested']=KINDS[z['kind']][1]
        row['stale']=time.time()-row.get('observation',{}).get('scanned',0)>60
        row['procedures']=[dict(id=k,name=v['name'],steps=len(v['steps']),assignedBot=v.get('assignedBot'),prompt=v.get('prompt','')) for k,v in z['procedures'].items()]
        if z.get('farm'):
            import zonefarm
            row['farmState']=zonefarm.summary(data,z)
        if z['kind']=='orchard':
            import orchardwork
            try:row['orchardState']=orchardwork.view(data,z)
            except (OSError,ValueError,KeyError,TypeError):pass
        out.append(row)
    return out

def validate_steps(z,steps):
    if not isinstance(steps,list) or not 1<=len(steps)<=32:raise ValueError('Процедура: 1–32 шага.')
    for step in steps:
        order=step.get('order') or {};verb=order.get('do')
        if not verb:
            if step.get('proof',{}).get('kind')!='supplies':raise ValueError('Нужен рабочий шаг с проверкой.')
            continue
        if verb not in ALLOWED:raise ValueError('Пока нет проверенного адаптера зоны для: '+str(verb))
        if step.get('proof',{}).get('kind') not in {'inventory','position','delivery'}:raise ValueError('Нужен проверяемый результат шага.')
        targeted=False
        for k in POINTS:
            if k in order:
                if not workplaces.coord(order[k]) or not contains(z,order[k]):raise ValueError('Точка '+k+' вне зоны.')
                targeted=True
        if 'box' in order:
            b=boxes([order['box']])[0]
            if not any(all(p[i]<=b[i] and b[i+3]<=p[i+3] for i in range(3)) for p in z['boxes']):raise ValueError('Рабочий объём вне зоны.')
            targeted=True
        if verb in SPATIAL and not targeted:raise ValueError('Шаг '+verb+' требует явной точки/объёма внутри зоны.')
        if any(k in order for k in ('steps','path','cells','area','x','y','z','player','entity','target','workplaceSpec')):
            raise ValueError('Непроверенная адресация шага: используй явный pos/box и отдельные этапы.')

def save_procedure(data,zid,name,plan):
    if plan.get('phase')!='draft' or plan.get('goal'):raise ValueError('Сначала собери черновик через «дело новое/шаг», без запуска.')
    if not name.strip() or len(name)>80:raise ValueError('Название процедуры: 1–80 знаков.')
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)];steps=copy.deepcopy(plan['steps']);validate_steps(z,steps)
        for step in steps:
            if step.get('order'):
                step['order'].pop('id',None);step['order']['workplace']=False
        pid=uuid.uuid4().hex[:12];z['procedures'][pid]=dict(name=name,steps=steps,created=time.time());_write(data,r)
    return pid

def _assignment(data,z,bot):
    if bot is None:return
    import village
    board=village.load(str(data))
    if type(bot) is not int or str(bot) not in board['members'] or village.place_of(board,bot)!=z['place']:
        raise ValueError('Исполнитель должен быть жителем этого селения.')

def settings(data,zid,instructions,bot,revision):
    if not isinstance(instructions,str) or len(instructions)>8000:raise ValueError('Инструкция: до 8000 знаков.')
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)];_assignment(data,z,bot)
        if revision!=z.get('settingsRevision',0):raise ValueError('Настройки уже изменены. Открой зону заново.')
        if z.get('farm') and bot!=z.get('assignedBot'):
            import zonefarm
            m=_read(zonefarm.memory_path(data,zid))
            if m.get('job') or m.get('dispatchingUntil',0)>time.time():raise ValueError('Дождись завершения текущего шага хозяйства перед сменой исполнителя.')
            if any(o['id']!=zid and o.get('farm') and o.get('assignedBot')==bot and bot is not None for o in r['zones'].values()):raise ValueError('Этому работнику уже назначено другое хозяйство.')
        z.update(instructions=instructions,assignedBot=bot,settingsRevision=revision+1,updated=time.time());_write(data,r)

def edit_procedure(data,zid,pid,name,prompt,steps,bot,revision):
    if not isinstance(name,str) or not name.strip() or len(name)>80:raise ValueError('Название: 1–80 знаков.')
    if not isinstance(prompt,str) or len(prompt)>8000:raise ValueError('Инструкция: до 8000 знаков.')
    if len(json.dumps(steps))>100000:raise ValueError('Слишком большая цепочка.')
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)];_assignment(data,z,bot)
        old=z['procedures'].get(pid) if pid else None
        if pid and not old:raise ValueError('Цепочка больше не существует.')
        if revision!=(old or {}).get('revision',0):raise ValueError('Цепочка уже изменена. Открой её заново.')
        steps=copy.deepcopy(steps)
        if not isinstance(steps,list) or not steps:raise ValueError('Добавь хотя бы один шаг.')
        for s in steps:
            if not isinstance(s,dict) or not isinstance(s.get('label'),str) or not s['label'].strip():raise ValueError('У каждого шага нужно название.')
            if not isinstance(s.get('proof'),dict) or (s.get('order') is not None and not isinstance(s['order'],dict)):raise ValueError('Команда и проверка должны быть объектами.')
            proof=s['proof'];kind=proof.get('kind')
            if kind in {'inventory','delivery'} and (not isinstance(proof.get('item'),str) or not proof['item'] or type(proof.get('target')) not in (int,float) or not 0<proof['target']<=100000):raise ValueError('Проверка результата требует item и положительный target.')
            if kind in {'position','delivery'} and (not workplaces.coord(proof.get('pos')) or not contains(z,proof['pos'])):raise ValueError('Точка проверки должна лежать в зоне.')
            if 'radius' in proof and (type(proof['radius']) not in (int,float) or not 0<proof['radius']<=8):raise ValueError('Радиус проверки: больше 0 и не более 8.')
            needs=s.get('needs',[]);tools=s.get('tools',[])
            if not isinstance(needs,list) or any(not isinstance(n,dict) or not isinstance(n.get('item'),str) or not n['item'] or type(n.get('n')) not in (int,float) or not 0<n['n']<=100000 for n in needs):raise ValueError('Ресурсы: список объектов item/n с положительным количеством.')
            if not isinstance(tools,list) or any(not isinstance(t,str) or not t for t in tools):raise ValueError('Инструменты: список кодов.')
            if 'per' in s and (type(s['per']) not in (int,float) or not 0<s['per']<=100000):raise ValueError('Выход партии per должен быть положительным.')
            if s.get('order'):s['order'].pop('id',None);s['order']['workplace']=False
        validate_steps(z,steps)
        pid=pid or uuid.uuid4().hex[:12]
        z['procedures'][pid]=dict(name=name.strip(),prompt=prompt,steps=steps,assignedBot=bot,revision=revision+1,created=(old or {}).get('created',time.time()),updated=time.time())
        _write(data,r)
    return pid

def run(data,zid,pid,bot):
    # Same lock order as runtime: worker, then zone. Reentrant worker lock is
    # avoided by reserving the zone before create, with rollback on failure.
    import village
    with _lock(data):
        r=registry(data);z=r['zones'][identifier(zid)]
        bot=bot if bot is not None else z['procedures'][pid].get('assignedBot') or z.get('assignedBot')
        _assignment(data,z,bot)
        if bot is None:raise ValueError('Назначь исполнителя зоне или цепочке.')
        if village.place_of(village.load(str(data)),bot)!=z['place']:raise ValueError('Исполнитель не из селения этой зоны.')
        if z['status']!='active':raise ValueError('Зона не активна.')
        for other in r['zones'].values():
            if other.get('run') and overlap(z,other):raise ValueError('Объём уже занят: '+other['name'])
            if other.get('farm') and overlap(z,other):
                import zonefarm
                m=_read(zonefarm.memory_path(data,other['id']))
                if m.get('job') or m.get('dispatchingUntil',0)>time.time():raise ValueError('В объёме выполняется обход хозяйства: '+other['name'])
        procedure=copy.deepcopy(z['procedures'][pid]);validate_steps(z,procedure['steps'])
        reservation=uuid.uuid4().hex;z['run']=dict(bot=bot,reservation=reservation,procedure=pid,phase='starting',at=time.time());_write(data,r)
    try:
        plan=workplans.create(data,bot,procedure['name'],procedure['steps'],zone=dict(id=zid,revision=z['revision'],reservation=reservation,procedure=pid),instructions=dict(zone=z.get('instructions',''),procedure=procedure.get('prompt','')))
    except Exception:
        with _lock(data):
            r=registry(data)
            if r['zones'][zid].get('run',{}).get('reservation')==reservation:r['zones'][zid].pop('run',None);_write(data,r)
        raise
    sync(data,bot,plan);return plan

def sync(data,bot,plan):
    ref=plan.get('zone')
    if not ref:return
    with _lock(data):
        r=registry(data);z=r['zones'].get(ref['id'])
        if not z or z.get('run',{}).get('reservation')!=ref['reservation']:return
        rec=dict(bot=bot,plan=plan['id'],reservation=ref['reservation'],procedure=ref['procedure'],phase=plan['phase'],
            step=plan['index'],paused=bool(plan.get('paused')),reason=plan.get('reason'),updated=time.time())
        if plan['phase'] in workplans.TERMINAL:z['lastRun']=rec;z.pop('run',None)
        else:z['run']=rec
        _write(data,r)

def import_buildings(data):
    """Exact existing 3D footprints only; never invent the height of old 2D plots."""
    import village
    source=_read(Path(data)/'claudebots/buildings.json').get('boxes',[])
    if not source:return
    board=village.load(str(data));places={v['name']:v['id'] for v in board['villages']}
    places.update({'base':None,'База игрока':None,'база игрока':None,'База':None})
    kinds={'hut':'home','house':'home','storehouse':'storage','woodshed':'storage','cellar':'storage',
        'garden':'garden','farm':'garden','field':'garden','barn':'husbandry','pen':'husbandry','forge':'workshop',
        'workshop':'workshop','mill':'workshop','kiln':'kiln','grove':'orchard','mine':'mine','quarry':'quarry'}
    with _lock(data):
        r=registry(data);changed=False
        for src in source:
            if src.get('village') not in places:continue
            zid='building-'+str(src.get('id'))
            try:identifier(zid);bounds=boxes([src.get('box')])
            except ValueError:continue
            old=r['zones'].get(zid)
            if old and old.get('geometryOverride'):continue
            if old and (old.get('source') or {}).get('building')!=src['id']:continue
            if old and old['boxes']==bounds and (old['name']==src['name'] or old.get('named')):continue
            if old:
                old.update(boxes=bounds,name=old['name'] if old.get('named') else src['name'],revision=old['revision']+1,updated=time.time())
                old.pop('observation',None);old.pop('pending',None)
            else:
                r['zones'][zid]=dict(id=zid,name=src['name'],kind=kinds.get(src.get('kind'),'custom'),place=places[src['village']],parent=None,
                    world=_read(Path(data)/'admin-players.json').get('world'),
                    boxes=bounds,revision=1,status='active',procedures={},created=time.time(),updated=time.time(),source=dict(building=src['id']))
            changed=True
        if changed:_write(data,r)

def gate(data,bot,plan):
    ref=plan.get('zone')
    if not ref:return True
    import_buildings(data);collect(data);z=get(data,ref['id']);sync(data,bot,plan)
    if z['revision']!=ref['revision'] or z['status']!='active' or z.get('run',{}).get('reservation')!=ref['reservation'] or (z.get('world') and z['world']!=_read(Path(data)/'admin-players.json').get('world')):
        plan['phase']='review';plan['reason']='Зона изменена, неактивна или занята другим запуском.';return False
    permit=plan.get('zoneSurvey')
    if not permit:
        plan['zoneSurvey']=dict(id=request(data,z['id'],force=True),at=time.time())
        plan['reason']='Осматриваю зону перед следующим действием.';return False
    obs=z.get('observation',{})
    if obs.get('requestId')!=permit['id']:
        if time.time()-permit['at']>120:
            plan['phase']='review';plan['reason']='Нет подтверждённого свежего осмотра зоны.'
        return False
    if not obs.get('complete'):
        plan['phase']='review';plan['reason']='Зона осмотрена не полностью: '+str(obs.get('error') or 'есть незагруженные блоки');return False
    if time.time()-obs['scanned']>30:
        plan.pop('zoneSurvey',None);return False
    return True

def describe(data,zid,scan=True):
    collect(data)
    if scan:request(data,zid)
    z=get(data,zid);obs=z.get('observation',{})
    return json.dumps(dict(id=zid,name=z['name'],kind=KINDS[z['kind']][0],status=z['status'],boxes=z['boxes'],parent=z.get('parent'),
        instructions=z.get('instructions',''),assignedBot=z.get('assignedBot'),pending=z.get('pending'),observation=obs,procedures=z['procedures'],run=z.get('run'),lastRun=z.get('lastRun')),ensure_ascii=False,indent=2)

def control(data,zid,action):
    if action not in {'stop','resume','cancel'}:raise ValueError('Неизвестное управление процедурой.')
    import mechanical_orders
    z=get(data,zid);run=z.get('run')
    if not run:raise ValueError('В зоне нет текущего запуска.')
    p=workplans.read(data,run['bot'])
    if p.get('zone',{}).get('reservation')!=run['reservation']:raise ValueError('Журнал работника не совпадает с запуском зоны.')
    entry=next(b for b in mechanical_orders.entries(str(data)) if b['id']==run['bot'])
    workplans.control(data,run['bot'],action,entry=entry)
    if action=='resume':
        with workplaces._lock(data,run['bot']):
            p=workplans.read(data,run['bot']);p.pop('zoneSurvey',None);workplans.save(data,run['bot'],p)
    collect(data)

def from_plot(data,bot,pid,heights,kind,name=None):
    import village
    board=village.load(str(data));place=village.place_of(board,bot)
    p=next((p for p in village.view(board,place=place)['plots'] if p['id']==pid),None)
    if p is None:raise ValueError('Участок этого селения не найден.')
    if not isinstance(heights,list) or len(heights)!=2:raise ValueError('Укажи высота=y1,y2; высота старого участка неизвестна.')
    a=p['area'];zid='plot-'+str(pid)
    old=registry(data)['zones'].get(zid)
    if old and old['place']!=place:raise ValueError('Это зона другого селения.')
    return define(data,zid,name or p.get('name') or ('Участок '+str(pid)),kind,[[a[0],heights[0],a[1],a[2],heights[1],a[3]]],place=place,source=dict(plot=pid))

def brief(data,bot):
    import village
    place=village.place_of(village.load(str(data)),bot);rows=view(data,place)
    if not rows:return ''
    summary='Общие зоны селения: '+'; '.join(z['id']+' «'+z['name']+'» ['+z['status']+'], процедур '+str(len(z['procedures'])) for z in rows[:16])+'. зона паспорт ID — свежий осмотр и инструкции; зона запуск ID процедура=ID — код исполняет без размышлений модели. Назначение зоны само по себе не готовая процедура.'
    for z in rows:
        if z.get('assignedBot')==bot or (z.get('run') or {}).get('bot')==bot:
            if z.get('instructions'):summary+='\nИнструкция зоны '+z['id']+': '+z['instructions'][:1000]
            if z.get('farm'):
                summary+='\nХозяйство '+z['id']+': '+str((z.get('farmState') or {}).get('current'))
                for rule in z['farm'].get('rules',[]):
                    if rule.get('enabled'):summary+='\n'+rule['name']+': '+rule.get('prompt','')[:700]
        for p in z['procedures']:
            if (p.get('assignedBot') or z.get('assignedBot'))==bot and p.get('prompt'):summary+='\nИнструкция цепочки «'+p['name']+'»: '+p['prompt'][:1000]
    try:
        import orchardwork
        for z in orchardwork.kept_by(data,bot):
            summary+='\nТвой '+orchardwork.summary(data,z)+(' (распорядок сам собирает, убирает плоды и досаживает; «сад» — подробно)'
                if orchardwork.settings(z)['plant'] else ' (распорядок сам собирает спелое и убирает плоды на склад; «сад» — подробно)')
            if (z.get('orchard') or {}).get('byOwner'):
                summary+='\nВ саду «'+z['name']+'» хозяин велел: '+orchardwork.rules_text(z)+'.'
    except (OSError,ValueError,KeyError,TypeError):pass
    return summary
