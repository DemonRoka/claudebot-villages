"""Purpose-based targets for any role; the body validates and reserves them at use.

Python owns descriptions/search hints. The server owns observed targets, leases
and unfinished work. Remembered coordinates are never proof of a usable station.
"""
import copy
import contextlib
import jsonio
import math
import os
from pathlib import Path
import time

import facilities
import places

ADAPTERS = {
    'smith': [('anvil','anvil'),('forge','forge')],
    'grind': [('quern','quern')], 'bake': [('oven','clayoven|oven')],
    'roast': [('firepit','firepit')], 'meal': [('firepit','firepit')],
    'smelt': [('firepit','firepit')], 'barrel': [('pos','barrel')],
}
PASSIVE = {'goto','workplace'}
IGNORE = {'seq','stop','say','emote','inspect','find','map','version','list','set','create','remove','chat','look','status'}
IGNORE |= {'tp','place','despawn','spawn','hear','sleep','come','follow'}
IGNORE |= {'relocate','weldanvil'}     # 15.10: anvil work in the world (AnvilWork.cs) — one short process, no station lease
IGNORE |= {'mark'}                     # 22.10: marks on a player's map (MapMarks.cs) — a place given is the mark's, not a place to go


@contextlib.contextmanager
def _lock(data,bot):
    path=Path(data)/'claudebots'/str(bot)/'brain/workplace-goals.lock'
    path.parent.mkdir(parents=True,exist_ok=True)
    # OS locks release after a crash. Keeping the small lock file also avoids
    # Windows' delete-pending race between close/unlink and the next writer.
    with path.open('a+b') as stream:
        if path.stat().st_size==0:stream.write(b'0');stream.flush()
        if os.name=='nt':
            import msvcrt
            def acquire():
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            def release():
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            def acquire():fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            def release():fcntl.flock(stream,fcntl.LOCK_UN)
        deadline=time.monotonic()+5
        while True:
            try:acquire();break
            except OSError:
                if time.monotonic()>=deadline:raise ValueError('Память целей занята; повтори позже.')
                time.sleep(.03)
        try:yield
        finally:release()


def _read(path):
    return jsonio.read(path,{},kind=dict)


def definitions(data, bot):
    return _read(Path(data)/'claudebots'/str(bot)/'brain/workplace-goals.json')


def memory(data, bot):
    return (_read(Path(data)/'claudebots/workplaces-state.json').get('goals') or {}).get(str(bot),{})


def coord(value, count=3):
    return isinstance(value,(list,tuple)) and len(value)==count and all(
        isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and abs(v)<30_000_000 for v in value)


def key(name):
    name=' '.join(str(name).lower().replace('ё','е').split())
    if not name or len(name)>64: raise ValueError('Название цели: от 1 до 64 символов.')
    return name


def define(data,bot,name,needs,scope=None,radius=24):
    with _lock(data,bot): return _define(data,bot,name,needs,scope,radius)


def _define(data,bot,name,needs,scope=None,radius=24):
    name=key(name)
    if not isinstance(needs,list) or not 1<=len(needs)<=6: raise ValueError('Нужно от 1 до 6 целей/объектов.')
    seen=set()
    for need in needs:
        field=need.get('key','pos')
        if not isinstance(field,str) or not field.isidentifier() or field in ('do','id','workplaceSpec','workplace','steps') or field in seen:
            raise ValueError('У каждой цели должно быть отдельное поле приказа: pos, forge, anvil, entity…')
        seen.add(field)
        kind=need.get('kind','block')
        if kind not in ('block','point','entity'): raise ValueError('Вид цели: block, point или entity.')
        if kind=='point' and not coord(need.get('pos')): raise ValueError('Для точки нужны x,y,z.')
        if kind in ('block','entity') and not str(need.get('match') or '').strip(): raise ValueError('Нужен признак поиска.')
        if len(str(need.get('match') or ''))>100: raise ValueError('Слишком длинный признак поиска.')
    rows=definitions(data,bot)
    if name not in rows and len(rows)>=64: raise ValueError('Сохранено 64 цели; переиспользуй ненужное название.')
    rows[name]=dict(needs=copy.deepcopy(needs),scope=scope,radius=max(4,min(32,int(radius))),updated=time.time())
    path=Path(data)/'claudebots'/str(bot)/'brain/workplace-goals.json'
    jsonio.write(path,rows,indent=1)
    return rows[name]


def block_matches(code, pattern):
    code=str(code or '').split(':')[-1].lower()
    return any(p and (code==p or code.startswith(p+'-') or (len(p)>1 and p.startswith('*') and p[1:] in code))
               for p in (x.strip() for x in str(pattern).lower().split('|')))


def _hints(data,bot,need,here,scope):
    out=[]
    kind=need.get('kind','block')
    if kind=='point': return [dict(pos=list(need['pos']),source='shown')]
    if kind=='entity':
        if need.get('entity'): out.append(dict(entity=int(need['entity']),source='shown'))
        return out
    rows,_=facilities.selected(data,bot,place=scope,near=here)
    for row in rows:
        if block_matches(row.get('block'),need['match']) and coord(row.get('pos')):
            out.append(dict(pos=row['pos'],source='census',seen=row.get('seen',0)))
    return out


def enrich(order, data, bot, state):
    """Called for all body commands, including routine orders and seq substeps."""
    if order.get('do')=='seq':
        for st in order.get('steps') or []:
            if isinstance(st,dict): enrich(st,data,bot,state)
        return order
    if state.get('workplaces')!=1:
        if order.get('workplace') or order.get('do')=='workplace':
            raise ValueError('Рабочие цели требуют серверного модуля workplaces=1.')
        return order
    verb=order.get('do','')
    if verb in ('meal','pie') and (order.get('check') or order.get('recipes')): return order
    if verb in IGNORE or verb.startswith('debug') or order.get('workplace') is False: return order
    if verb=='goto' and not order.get('workplace'): return order
    if verb=='roast' and order.get('take'): return order    # `roast take=true` takes food out of a fire (FireOut.cs): no fire is «found» for it
    name=key(order['workplace']) if order.get('workplace') else verb
    custom=definitions(data,bot).get(name) if order.get('workplace') else None
    if order.get('workplace') and custom is None:
        # A normal remembered place can also be used as a purpose, without rewriting it.
        pos=places.find(data,bot,name)
        if pos: custom=dict(needs=[dict(key='pos',kind='point',pos=pos)],scope=None,radius=24)
        elif name in memory(data,bot): custom=memory(data,bot)[name].get('definition')
        if custom is None: raise ValueError('Цель «%s» не записана: рабместо %s искать=… либо здесь.'%(name,name))
    needs=copy.deepcopy(custom['needs']) if custom else [dict(key=k,kind='block',match=p) for k,p in ADAPTERS.get(verb,[])]
    if verb=='produce' and not custom and order.get('station'):
        needs=[dict(key='pos',kind='block',match=order['station'],exclusive=True)]
        if order.get('buildSite') and coord(order.get('pos')):
            needs=[dict(key='pos',kind='point',pos=order['pos'],exclusive=True)]
    if not needs and not custom:
        import villageplaces
        if target := villageplaces.work_point(data,bot,order,state): needs=[target]
    if order.get('build') is True and not custom: return order  # creating a station is not finding one
    if not needs:
        # All other processes still remember their explicit targets. Such targets
        # stay fixed: a dig/build/player-specified area is not silently relocated.
        if coord(order.get('pos')): needs=[dict(key='pos',kind='point',pos=order['pos'],fixed=True)]
        elif all(k in order for k in ('x','y','z')) and coord([order[k] for k in ('x','y','z')]):
            needs=[dict(key='pos',kind='point',pos=[order[k] for k in ('x','y','z')],fixed=True)]
        else: return order
    here=(state.get('bot') or {}).get('pos') or state.get('lastPos')
    scope=custom.get('scope') if custom else None
    for need in needs:
        need['candidates']=_hints(data,bot,need,here,scope)
        if not custom and need.get('kind','block')=='block':
            import villageplaces
            need['candidates']=villageplaces.hints(data,bot,order,need,need['candidates'])
        need['candidates']=need['candidates'][:16]
        if coord(order.get(need['key'])):
            need['candidates'].insert(0,dict(pos=order[need['key']],source='order'))
        elif need.get('kind')=='entity' and isinstance(order.get(need['key']),int):
            need['candidates'].insert(0,dict(entity=order[need['key']],source='order'))
        need['exclusive']=bool(need.get('exclusive',need.get('kind','block')!='point'))
    order['workplaceSpec']=dict(name=name,needs=needs,radius=(custom or {}).get('radius',24),
        observeOnly=not custom and all(n.get('fixed') for n in needs),
        passive=verb in PASSIVE,retain=verb not in PASSIVE and any(n.get('exclusive') for n in needs),
        definition=custom or dict(needs=[{k:v for k,v in n.items() if k!='candidates'} for n in needs],scope=scope,radius=24))
    return order


def brief(data,bot):
    defs=definitions(data,bot); records=memory(data,bot)
    if not defs and not records: return ''
    out=[]
    for name in sorted(set(defs)|set(records))[:16]:
        rec=records.get(name,{})
        targets=rec.get('targets') or {}
        loc=', '.join('%s=%s'%(field,','.join(str(v) for v in t.get('pos',[])) or 'entity:'+str(t.get('entity')))
                      for field,t in targets.items())
        phase={'ready':'проверено','observed':'запомнено','working':'в работе','interrupted':'прервано','released':'освобождено'}.get(rec.get('phase'),'описана')
        out.append('%s [%s]%s'%(name,phase,(' '+loc) if loc else ''))
    return 'Мои рабочие цели: '+'; '.join(out)+'. рабместо — сведения; кцели <имя> — найти и дойти; workplace=<имя> — использовать в поручении.'


def describe(data,bot,name):
    name=key(name)
    rec=memory(data,bot).get(name,{})
    definition=definitions(data,bot).get(name) or rec.get('definition') or {}
    if not rec and not definition:return 'Такая рабочая цель ещё не записана.'
    rows=[]
    for need in definition.get('needs',[]):
        target=(rec.get('targets') or {}).get(need['key']) or {}
        sought=need.get('match') or ','.join(map(str,need.get('pos',[])))
        found=('существо '+str(target['entity'])) if target.get('entity') else ','.join(map(str,target.get('pos',[])))
        rows.append('%s: %s%s'%(need['key'],sought,('; найдено '+found) if found else '; ещё не проверено'))
    tail=' Есть незавершённая работа: сначала осмотри остаток, продолжай только нужное количество.' if rec.get('phase') in ('working','interrupted') else ''
    return '«%s»: %s.%s'%(name,'; '.join(rows),tail)
