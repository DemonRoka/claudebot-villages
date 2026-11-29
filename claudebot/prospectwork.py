"""Local, resumable geological scouting for an explicitly assigned material goal.

Finds are observations, never authorization to dismantle a structure or mine a cell.
Travel uses the existing physical waypoint macro. No external model per step.
"""
import json
import jsonio
import math
import os
import re
import time

QUERN_ROCKS = ('granite', 'andesite', 'basalt', 'peridotite')
ROCKS = set(QUERN_ROCKS + ('claystone', 'shale', 'sandstone', 'limestone', 'chalk',
                          'chert', 'conglomerate', 'phyllite', 'slate', 'bauxite',
                          'marble', 'obsidian', 'suevite'))


def path(data, bot):
    return os.path.join(data, 'claudebots', str(bot), 'brain', 'prospect.json')


def config(ctx):
    import routine as r
    return r.ctl.read_json(path(ctx.data, ctx.id)) or {}


def skipped(cfg):
    """The finds the agent turned down (prospect.json skip: [[x,y,z],...], handles_craft `prospect дальше`)."""
    return [list(p) for p in cfg.get('skip') or [] if isinstance(p, list) and len(p) == 3]


def state(ctx, rt):
    cfg = config(ctx)
    if not cfg.get('on') or not cfg.get('rocks') or not set(cfg['rocks']) <= ROCKS:
        return None
    old = rt.flag('prospect') or {}
    if old.get('request') != cfg.get('request'):
        old = dict(request=cfg['request'], rocks=cfg['rocks'], cursor=0, history=[], attempts={}, status='searching')
        rt.set_flag('prospect', old)
    # A find turned down: searching again from the next place (the cursor is past the one it was found at already).
    found = old.get('found') or {}
    if old.get('status') == 'found' and list(found.get('pos') or []) in skipped(cfg):
        old.setdefault('history', []).append(dict(index=old.get('cursor', 1) - 1, at=found['pos'], result='rejected',
                                                  rock=found.get('rock')))
        old.update(status='searching')
        old.pop('found', None)
        old.pop('found_at', None)
        if hasattr(rt, 'note'):
            rt.note('разведка: находку %s у %s отвергли — ищу дальше' % (found.get('rock'), ' '.join(map(str, found['pos']))))
    return old


def points(center):
    # One local observation, then terrain within the villager's 400m work limit.
    yield [int(center[0]), int(center[1])]
    for radius in (110, 220, 330):
        for direction in range(8):
            angle=math.radians(direction*45 + (22.5 if radius==220 else 0))
            yield [round(center[0]+radius*math.cos(angle)), round(center[1]+radius*math.sin(angle))]


def parse(msg):
    match=re.search(r'around (-?\d+) (-?\d+) \(r (\d+),',msg or '')
    if not match:
        return None
    nearest=re.search(r'nearest: (.*)$',msg or '')
    finds=[]
    for piece in nearest[1].split(', ') if nearest else []:
        m=re.fullmatch(r'(buried rock |rock )([a-z]+) (-?\d+) (-?\d+) (-?\d+)',piece.strip())
        if m:
            finds.append(dict(rock=m[2],pos=[int(v) for v in m.groups()[2:]],buried=m[1].startswith('buried')))
    # No typed coordinates: an older server may report counts, but cannot establish a source.
    typed='; bare rock (cliffs, outcrops): none; rock 1-3 blocks under the soil: none;' in msg or bool(finds)
    return dict(center=[int(match[1]),int(match[2])],radius=int(match[3]),finds=finds,typed=typed)


def result(rt, ctx, msg, request, index, target, good):
    import routine as r
    current=state(ctx,rt)
    if not current or current['request']!=request or current['cursor']!=index:
        return
    if not good:
        if re.search(r'interrupted|cancelled|not idle:|not loaded|loading it now',msg or ''):
            return
        count=current['attempts'].get(str(index),0)+1
        current['attempts'][str(index)]=count
        current['after']=time.time()+300
        current['last_error']=(msg or '')[:180]
        if count>=2:
            current['history'].append(dict(index=index,at=target,result='unreachable',why=current['last_error']))
            current['cursor']+=1
        return
    survey=parse(msg)
    if not survey or math.dist(survey['center'],target)>8 or not survey['typed']:
        # Failed travel must never turn a survey of home into proof of the distant spot.
        return result(rt,ctx,'survey did not confirm the requested area and typed rock locations',request,index,target,False)
    current['history'].append(dict(index=index,at=target,result='surveyed',rocks=sorted({f['rock'] for f in survey['finds']})))
    current['cursor']+=1
    current.pop('last_error',None)
    current.pop('after',None)
    observations=[(('buried rock ' if f['buried'] else 'rock ')+f['rock'],f['pos']) for f in survey['finds']]
    if observations:
        r.village.add_finds(ctx.data,ctx.vid,observations,ctx.name(ctx.id))
    skip=skipped(config(ctx))      # (a place turned down is no find again, seen from another place)
    options=[f for f in survey['finds'] if f['rock'] in current['rocks'] and f['pos'] not in skip]
    if options:
        found=min(options,key=lambda f:(f['buried'],math.dist([f['pos'][0],f['pos'][2]],ctx.center())))
        current.update(status='found',found=found,found_at=time.time())
        r.village.diary_add(ctx.data,ctx.id,'Нашёл %s%s у %s; место нужно осмотреть перед добычей.' %
                           ('под почвой ' if found['buried'] else 'выход породы ',found['rock'],' '.join(map(str,found['pos']))))
        rt.note('разведка: найден '+found['rock']+'; источник записан, добыча ещё не начата')


def plan(ctx, rt):
    import routine as r
    work=state(ctx,rt)
    center=ctx.center()
    pos=ctx.pos()
    if not work or not center or not pos:
        return
    hour=ctx.hour()
    if work['status'] in ('found','exhausted') or hour is None or not 7 <= hour < 15:
        if math.dist([pos[0],pos[2]],center)>24:
            yield r.Deed('prospect-home','вернуться домой после разведки',['travel','%d,%d'%tuple(center)],ok=r'arrived',night=True)
        return
    if work.get('after',0)>time.time():
        return
    route=list(points(center))
    index=work['cursor']
    if index>=len(route):
        def exhausted(c):
            current=state(c,c.rt)
            if current and current['request']==work['request']:
                current['status']='exhausted'
                c.rt.note('разведка: обследованы доступные участки до330м; нужной породы не найдено, нужен новый маршрут или обмен')
        yield r.Deed('prospect-exhausted','подвести итог поиска породы',fn=exhausted,night=True)
        return
    target=route[index]
    fail=lambda rr,cc,msg:result(rr,cc,msg,work['request'],index,target,False)
    # Travel completion is deliberately not a state transition: after a restart,
    # actual position decides whether a further approach is necessary.
    if math.dist([pos[0],pos[2]],target)>6:
        yield r.Deed('prospect-travel-%s-%d'%(work['request'],index),'поиск породы: пройти к участку %d'%index,
                     ['travel','%d,%d'%tuple(target)],ok=r'arrived',fail=fail)
        return
    yield r.Deed('prospect-survey-%s-%d'%(work['request'],index),'осмотреть породы на участке %d'%index,
                 ['survey','x=%d'%target[0],'z=%d'%target[1],'r=48'],ok=r'around -?\d+',
                 done=lambda rr,cc,msg:result(rr,cc,msg,work['request'],index,target,True),fail=fail)


def recover_hook(job, good):
    match=re.fullmatch(r'prospect-(survey|travel)-(\d+)-(\d+)',job.get('key') or '')
    if not match or (good and match[1]=='travel'):
        return None
    argv=job.get('argv') or []
    try:
        if match[1]=='travel' and argv[0]=='travel':
            target=[int(v) for v in argv[1].split(',')]
        elif match[1]=='survey' and argv[0]=='survey':
            kv=dict(v.split('=',1) for v in argv[1:] if '=' in v)
            target=[int(kv['x']),int(kv['z'])]
        else:
            return None
        if len(target)!=2:
            return None
    except (IndexError,ValueError,KeyError):
        return None
    return lambda rr,cc,msg:result(rr,cc,msg,int(match[2]),int(match[3]),target,good)


def cli(data, bot, args):
    import routine as r
    ctx=r.Ctx(data,bot,r.ctl.bots_list())
    command=args[0] if args else 'show'
    if command=='show':
        print(json.dumps(dict(goal=config(ctx),state=r.Routine(data,bot).flag('prospect')),ensure_ascii=False))
        return 0
    rocks=list(QUERN_ROCKS) if command=='quern' else command.split(',')
    if command!='off' and (not rocks or not set(rocks)<=ROCKS):
        print('routine prospect quern|granite,basalt,...|off|show')
        return 1
    existing=config(ctx)
    if command!='off' and existing.get('on') and set(existing.get('rocks') or [])==set(rocks):
        print('это поручение уже записано; обследованные участки сохранены')
        return 0
    cfg=dict(on=command!='off',request=time.time_ns(),rocks=rocks if command!='off' else [])
    dest=path(data,bot)
    jsonio.write(dest,cfg)
    print('новые выходы отключены; текущий переход может завершиться' if command=='off' else 'разведка назначена: '+', '.join(rocks)+'; участки и результаты запоминает распорядок')
    return 0
