"""Opt-in household milk reserve, driven by actual vessels and lactation."""
import json
import jsonio
import math
import os
import time


def config(cfg):
    milk = cfg.get('milking')
    if not isinstance(milk, dict) or milk.get('enabled') is not True:
        return None
    def point(p):
        return (isinstance(p, list) and len(p)==3 and all(isinstance(n,(int,float)) and math.isfinite(n) for n in p)
                and math.dist(p,cfg['anchor'])<=cfg.get('radius',100))
    if not point(milk.get('pen')) or not point(milk.get('exit')):
        return None
    stores=milk.get('stores')
    if not isinstance(stores,list) or not 1<=len(stores)<=8:
        return None
    if any(not isinstance(s,dict) or not point(s.get('pos')) or s.get('route') not in cfg.get('routes',{}) for s in stores):
        return None
    if len({tuple(s['pos']) for s in stores})!=len(stores):
        return None
    target=milk.get('target_litres',10)
    if not isinstance(target,(float,int)) or not math.isfinite(target) or not 0<target<=100:
        return None
    radius=milk.get('radius',12)
    generation=milk.get('min_generation',2)
    if type(radius) is not int or not 1<=radius<=32 or type(generation) is not int or generation<0:
        return None
    return milk


def report(message, kind):
    try:
        # Native job completion can add an inventory suffix after the JSON.
        value,end=json.JSONDecoder().raw_decode(message or '')
        if not isinstance(value,dict) or value.get('kind')!=kind:
            return None
        if kind=='dairy-herd-v1':
            if not isinstance(value.get('animals'),list): return None
            for a in value['animals']:
                if not isinstance(a,dict) or not isinstance(a.get('id'),int) or not isinstance(a.get('generation'),int): return None
                if type(a.get('ready')) is not bool or type(a.get('busy')) is not bool: return None
            return value
        if kind!='dairy-stock-v1' or not isinstance(value.get('stores'),list): return None
        for i,entry in enumerate([value.get('carried')]+value['stores']):
            if not isinstance(entry,dict): return None
            if i and type(entry.get('available')) is not bool: return None
            if i:
                pos=entry.get('pos')
                if not isinstance(pos,list) or len(pos)!=3 or not all(isinstance(n,(int,float)) and math.isfinite(n) for n in pos): return None
            if i and not entry['available']: continue
            for key in ('milkLitres','milkContainers','emptyContainers','freeSlots'):
                n=entry.get(key)
                if not isinstance(n,(float,int)) or isinstance(n,bool) or not math.isfinite(n) or n<0: return None
            if entry.get('type')=='barrel':
                free=entry.get('freeLitres')
                if not isinstance(free,(float,int)) or isinstance(free,bool) or not math.isfinite(free) or free<0: return None
        return value
    except (TypeError,ValueError):
        return None


def record(rt, job, message, good):
    key=job['key']
    if not key.startswith('yard-milk-'): return
    state=rt.st.setdefault('farmyard',{})
    obs=state.setdefault('observations',{})
    if key in ('yard-milk-stock','yard-milk-herd'):
        kind='dairy-stock-v1' if key.endswith('stock') else 'dairy-herd-v1'
        value=report(message,kind) if good else None
        if value is not None: obs[key]={'at':time.time(),'value':value}
        else:
            obs.pop(key,None)
            rt.st['aside'][key]=time.time()+300
        return
    obs.pop('yard-milk-stock',None)
    if key=='yard-milk-do':
        obs.pop('yard-milk-herd',None)
        try:
            order=json.loads(job['argv'][1])
            exit_pos=order['exit']
            if isinstance(exit_pos,list) and len(exit_pos)==3 and all(isinstance(n,(int,float)) and math.isfinite(n) for n in exit_pos):
                state['milk_exit']={'pos':exit_pos,'at':time.time()}
        except (KeyError,TypeError,ValueError):
            rt.notice('milk-exit','После дойки не сохранилась точка выхода из загона; требуется проверка.')
    if key=='yard-milk-exit' and good:
        state.pop('milk_exit',None)


def cleanup(rt):
    pending=rt.st.get('farmyard',{}).get('milk_exit')
    if not pending: return None
    return rt.action('yard-milk-exit','выйти из загона после ухода за животным',
                     {'do':'goto','pos':pending['pos'],'gates':True},night=True)


def storage_room(facts):
    return facts and facts.get('available') and (
        facts.get('freeLitres',0)>0 if facts.get('type')=='barrel' else facts.get('freeSlots',0)>0)


def sync_reserve(rt,ctx):
    """Confirm the existing native cargo rule before creating household milk."""
    path=os.path.join(ctx.data,'claudebots',str(ctx.id),'food-reserve.json')
    try:
        with open(path,encoding='utf-8') as stream: doc=json.load(stream)
    except FileNotFoundError:
        doc={'version':1,'owner':'household-dairy','keep':{}}
    except (OSError,ValueError):
        rt.notice('milk-reserve','Не удалось прочитать резерв молока; новая дойка ждёт проверки.')
        return False
    if not isinstance(doc,dict) or doc.get('version')!=1 or not isinstance(doc.get('keep'),dict):
        rt.notice('milk-reserve','Некорректный резерв продуктов; новая дойка ждёт проверки.')
        return False
    old=doc['keep'].get('woodbucket',0)
    if type(old) is not int or old<0 or old>4096: return False
    if old<16:
        doc['keep']['woodbucket']=16
        try:
            jsonio.write(path,doc)
        except OSError:
            rt.notice('milk-reserve','Не удалось сохранить резерв молока; новая дойка подождёт.')
            return False
    native=ctx.state().get('foodReserve') or {}
    return not native.get('error') and native.get('keep',{}).get('woodbucket',0)>=16


def deeds(rt, ctx, cfg, storage_only=False):
    milk=config(cfg)
    if not milk: return
    reserve_ready=sync_reserve(rt,ctx)
    stock=rt.observed('yard-milk-stock',300)
    if stock is None:
        yield rt.action('yard-milk-stock','проверить молоко и пустые вёдра',
                        {'do':'milk','mode':'stock','stores':[s['pos'] for s in milk['stores']]},night=True)
        return
    by_pos={tuple(s['pos']):s for s in stock['stores'] if isinstance(s.get('pos'),list) and len(s['pos'])==3}
    declared=[(s,by_pos.get(tuple(s['pos']))) for s in milk['stores']]
    if any(f is None for s,f in declared) and rt.observed('yard-milk-stock',60) is None:
        # A vessel added since the last look (milkplan add): looked at now, not five minutes of «сосуд недоступен».
        # (A look under a minute old that still misses it: the notice below, no loop of looks.)
        yield rt.action('yard-milk-stock','проверить молоко и пустые вёдра',
                        {'do':'milk','mode':'stock','stores':[s['pos'] for s in milk['stores']]},night=True)
        return
    carried=stock['carried']
    if carried['milkLitres']>0:
        found=False
        for source,facts in declared:
            if storage_room(facts):
                found=True
                key='yard-milk-store-'+'-'.join(str(p) for p in source['pos'])
                yield rt.route_action(cfg,key,'убрать надоенное молоко в прохладный запас',
                                      {'do':'milk','mode':'store-milk','pos':source['pos'],'n':16},source['route'],night=True)
        if not found:
            rt.notice('milk-store-full','Надоенное молоко пока в сумке: назначенные сосуды заполнены или недоступны.')
        return
    if storage_only:
        return
    if not reserve_ready:
        return
    if any(not f or not f.get('available') for s,f in declared):
        rt.notice('milk-store-unknown','Учёт молока неполный: хозяйственный сосуд недоступен. Новая дойка ждёт проверки.')
        return
    if sum(f['milkLitres'] for s,f in declared)>=milk.get('target_litres',10):
        return
    if not any(storage_room(f) for s,f in declared):
        rt.notice('milk-store-full','Для молока нет свободного места в назначенных хозяйственных сосудах.')
        return
    if carried['emptyContainers']<=0:
        if carried['freeSlots']<=0:
            rt.notice('milk-bag-full','Для рабочего ведра нужно освободить место в сумке.')
            return
        found=False
        for source,facts in declared:
            if facts['emptyContainers']>0:
                found=True
                key='yard-milk-take-'+'-'.join(str(p) for p in source['pos'])
                yield rt.route_action(cfg,key,'принести пустое ведро для дойки',
                                      {'do':'milk','mode':'take-empty','pos':source['pos']},source['route'])
        if not found:
            rt.notice('milk-no-vessel','Запас молока ниже цели, но пустого рабочего ведра в назначенных местах нет.')
        return
    herd=rt.observed('yard-milk-herd',300)
    if herd is None:
        yield rt.action('yard-milk-herd','осмотреть готовность животных к дойке',
                        {'do':'milk','look':True,'compact':True,'pos':milk['pen'],'r':milk.get('radius',12)})
        return
    candidates=[a for a in herd['animals'] if a['ready'] and not a['busy'] and a['generation']>=milk.get('min_generation',2)]
    if not candidates: return
    chosen=max(candidates,key=lambda a:(a['generation'],-a['id']))
    yield rt.action('yard-milk-do','подоить готовую домашнюю самку',
                    {'do':'milk','entity':chosen['id'],'pos':milk['pen'],'r':milk.get('radius',12),
                     'gates':True,'exit':milk['exit']})
