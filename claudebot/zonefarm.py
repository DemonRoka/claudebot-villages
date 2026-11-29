"""Zone-owned household policies and memory; physical work stays in FarmRoutine."""
import copy
import json
import math
import time
from pathlib import Path
import zones
import workplans

RULES = {
    'winter': ('Уборка перед холодами', 'Зима или холодная поздняя осень', 'Собрать растения, включая недозрелые; сохранить реальные игровые выпадения'),
    'feed': ('Кормление животных', 'Есть худые животные или самки, готовящиеся к размножению', 'Осмотреть загоны → проверить корм → принести → наполнить совместимую кормушку'),
    'harvest': ('Спелый урожай', 'Есть спелые или погибшие растения', 'Собрать → убрать продукцию в хранилища'),
    'weed': ('Прополка грядок', 'Весна, лето или осень; сорняки на пашне', 'Осмотреть пашню → выкорчевать только сорняки'),
    'sow': ('Посев с севооборотом', 'Не зима; прогноз подходит культуре', 'Проверить семена → принести доступные → выбрать культуру по N/P/K каждой грядки'),
    'hay': ('Запас сена', 'Запас зоны меньше установленной цели', 'Проверить траву и снопы → взять косу → покосить выделенный луг → связать → сложить'),
    'water': ('Поливные лунки', 'Лунка покрылась льдом', 'Проверить → открыть воду'),
    'milk': ('Молоко', 'Есть пригодные для дойки животные и место для молока', 'Осмотреть → подоить → убрать в погреб'),
}

def defaults():
    return [dict(id=k, name=v[0], enabled=True, prompt='', condition=v[1], actions=v[2]) for k,v in RULES.items()]

def memory_path(data,zid): return zones.root(data)/'memory'/(zid+'.json')

def profile(data,bot,board):
    import village
    matches=[z for z in zones.registry(data)['zones'].values() if z.get('farm') and z.get('assignedBot')==int(bot)]
    if not matches: return None
    # A paused assigned zone must not revive the legacy personal profile.
    z=matches[0]
    if z['status']!='active' or not z['farm'].get('enabled',True) or village.place_of(board,bot)!=z['place']:
        return {'_disabled':True}
    return view(z,bot)

def view(z,bot):
    """The zone's yard plan as the routine reads it (whatever the zone's status: the cropplan handle shows it too)."""
    cfg=copy.deepcopy(z['farm']['config']); cfg['_zone']=z['id'];cfg['_boxes']=z['boxes'];cfg['_revision']=z['revision']
    # The zone's production belongs to the zone; the original resident's bed does not.
    if int(bot)!=z['farm'].get('originalWorker',int(bot)):
        cfg.pop('bed',None);cfg.pop('rest',None);cfg.get('routes',{}).pop('home',None)
    seen=z.get('observation',{}).get('crops')
    if seen:
        # The crops the survey knows, the owner's plan in its order first (e492: «cropplan first=лён» — the targeted sowing
        # goes crop by crop in this order; the survey's own list is alphabetical).
        by={c.get('name'):c for c in seen}
        planned=[by.get(c.get('name'),c) for c in cfg.get('crops') or [] if (cfg.get('crop_targets') or {}).get(c.get('name'))]
        names={c.get('name') for c in planned}
        cfg['crops']=planned+[c for c in seen if c.get('name') not in names]
    cfg['_rules']=z['farm'].get('rules',defaults())
    return cfg

def rule(cfg,key):
    return next((r for r in cfg.get('_rules',defaults()) if r['id']==key),{}).get('enabled',False)

def climate(data,cfg,now=None):
    now=time.time() if now is None else now
    try:w=zones._read(Path(data)/'admin-players.json')
    except (OSError,ValueError):return None          # busy even after the retries: no season this tick (e181)
    cal=w.get('cal',{});h=cal.get('home',{})
    try:
        if not 0<=now-float(w['ts'])<=60 or math.hypot(h['x']-cfg['anchor'][0],h['z']-cfg['anchor'][2])>800:return None
        season=h['season'].lower();temp=float(h['temp']);rel=float(h['seasonRel'])
        if season not in ('spring','summer','fall','autumn','winter') or not math.isfinite(temp):return None
        return dict(season=season,temp=temp,rel=rel,cal=cal)
    except (KeyError,ValueError,TypeError):return None

def winter_cleanup(data,cfg):
    c=climate(data,cfg)
    if not c:return False
    # Installed GameCalendar: autumn .726 .. .9726 (hemisphere already adjusted).
    late=c['season'] in ('fall','autumn') and c['rel']%1 >= .726+((.9726-.726)*2/3)
    return c['season']=='winter' or (late and c['temp']<=cfg.get('winter_temperature',2))

def category(key):
    if key.startswith('yard-winter'):return 'winter'
    if key.startswith(('yard-look-','yard-feed-','yard-fetch-')):return 'feed'
    if key.startswith(('yard-weed','yard-bed-scan','yard-leave-beds')):return 'weed'
    if key.startswith(('yard-sow','yard-seed')):return 'sow'
    if key.startswith(('yard-hay','yard-scythe')):return 'hay'
    if key.startswith('yard-water'):return 'water'
    if key.startswith('yard-milk'):return 'milk'
    if key=='yard-harvest':return 'harvest'
    return None

def allowed(data,cfg,key):
    kind=category(key)
    if kind and not rule(cfg,kind):return False
    if kind in ('weed','sow'):
        c=climate(data,cfg)
        if not c or c['season']=='winter':return False
        if kind=='sow' and winter_cleanup(data,cfg):return False
    return True

def save_memory(rt):
    zid=getattr(rt,'zone_id',None)
    if not zid:return
    with zones._lock(rt.data):
        z=zones.get(rt.data,zid)
        if z.get('assignedBot')!=rt.id:return
        workplans.atomic(memory_path(rt.data,zid),dict(worker=rt.id,updated=time.time(),
            farmyard=rt.st.get('farmyard',{}),aside={k:v for k,v in rt.st.get('aside',{}).items() if k.startswith('yard-')},
            current=rt.st.get('current'),job=rt.st.get('job')))

def load_memory(rt,cfg):
    rt.zone_id=cfg['_zone']
    if rt.st.get('job'):return
    m=zones._read(memory_path(rt.data,rt.zone_id))
    if m:
        rt.st['farmyard']=copy.deepcopy(m.get('farmyard',{}))
        rt.st.setdefault('aside',{}).update(m.get('aside',{}))

def gate(rt,cfg,deed):
    """Every dispatch gets a new complete read-only survey. No scan => no order."""
    zones.collect(rt.data);z=zones.get(rt.data,cfg['_zone'])
    if z.get('assignedBot')!=rt.id or z['status']!='active' or cfg.get('_revision',z['revision'])!=z['revision']:return False
    if any(other.get('run') and zones.overlap(z,other) for other in zones.registry(rt.data)['zones'].values()):return False
    permit=getattr(rt,'farm_scan',None)
    if not permit or permit['key']!=deed.key or permit['revision']!=z['revision']:
        rt.farm_scan=dict(key=deed.key,revision=z['revision'],id=zones.request(rt.data,z['id'],force=True),at=time.time())
        return False
    obs=z.get('observation',{})
    if obs.get('requestId')!=permit['id']:
        if time.time()-permit['at']>120:rt.farm_scan=None
        return False
    if not obs.get('complete'):
        rt.notice('zone-incomplete','Осмотр хозяйства неполный: часть блоков не загружена. Работа ждёт полного осмотра.')
        rt.farm_scan=None;return False
    if time.time()-obs['scanned']>30:rt.farm_scan=None;return False
    if z.get('world') and z['world']!=zones._read(Path(rt.data)/'admin-players.json').get('world'):return False
    # Prevent reassignment in the short interval before the durable body receipt.
    with zones._lock(rt.data):
        current=zones.get(rt.data,z['id'])
        if current.get('assignedBot')!=rt.id or current['revision']!=z['revision']:return False
        m=zones._read(memory_path(rt.data,z['id']));m['dispatchingUntil']=time.time()+300
        workplans.atomic(memory_path(rt.data,z['id']),m)
    rt.farm_scan=None
    return True

def prepare(cfg,deed):
    command=json.loads(deed.argv[1])
    def walk(o):
        for k in ('pos','at','bed','pen','exit'):
            if k in o and isinstance(o[k],list) and len(o[k])==3 and not zones.contains({'boxes':cfg['_boxes']},o[k]):return False
        for k in ('path','cells'):
            if any(not zones.contains({'boxes':cfg['_boxes']},p) for p in o.get(k,[])):return False
        if o.get('do') in ('harvest','sow'):
            o['fieldY']=cfg['field_y'];o['pos']=cfg['anchor'];o['area']=cfg['area']
        return all(walk(s) for s in o.get('steps',[]))
    if not walk(command):return False
    deed.argv[1]=json.dumps(command,ensure_ascii=False)
    return True

def edit(data,zid,rules,config,revision):
    """Only bounded public knobs; routes and volume never come from an unchecked UI payload."""
    if not isinstance(rules,list) or len(rules)!=len(RULES) or {r.get('id') for r in rules}!=set(RULES):raise ValueError('Нужен полный список правил без повторов.')
    normalized=[]
    for r in rules:
        if type(r.get('enabled')) is not bool or not isinstance(r.get('prompt',''),str) or len(r.get('prompt',''))>8000:raise ValueError('Неверная настройка правила.')
        k=r['id'];normalized.append(dict(id=k,name=RULES[k][0],enabled=r['enabled'],prompt=r.get('prompt',''),condition=RULES[k][1],actions=RULES[k][2]))
    limits={'hay_target':(0,10000),'winter_temperature':(-30,20),'sow_min_nutrient':(0,100)}
    for k,(lo,hi) in limits.items():
        if type(config.get(k)) not in (int,float) or not math.isfinite(config[k]) or not lo<=config[k]<=hi:raise ValueError('Недопустимое значение: '+k)
    with zones._lock(data):
        r=zones.registry(data);z=r['zones'][zid];farm=z['farm']
        if revision!=farm.get('revision',0):raise ValueError('Правила уже изменены. Открой зону заново.')
        farm.update(rules=normalized,revision=revision+1);farm['config'].update({k:config[k] for k in limits});zones._write(data,r)

def summary(data,z):
    m=zones._read(memory_path(data,z['id'])) if z.get('farm') else {}
    return dict(current=m.get('current'),job=m.get('job'),last=m.get('farmyard',{}).get('last_receipt'),
        issues=m.get('farmyard',{}).get('issues',{}),updated=m.get('updated'))
