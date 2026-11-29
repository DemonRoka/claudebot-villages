"""Read-only form choices from the recipe catalogue and actual zone survey."""
import recipebook
import zones

ACTIONS = {
    'supplies':'Подготовить ресурсы', 'craft':'Собрать по рецепту', 'goto':'Подойти к точке',
    'take':'Взять из хранилища', 'store':'Положить в хранилище', 'smith':'Ковать',
    'grind':'Перемолоть', 'dough':'Замесить тесто', 'bake':'Испечь', 'roast':'Обжарить',
    'knap':'Отколоть каменное изделие', 'harvest':'Собрать урожай', 'mow':'Скосить траву',
}

def choices(data,zid):
    z=zones.get(data,zid);book=recipebook.load(data);points={}
    def add(p,name):
        if isinstance(p,list) and len(p)==3 and zones.contains(z,p):
            points.setdefault(','.join(map(str,p)),dict(pos=p,name=name))
    for i,b in enumerate(z['boxes']):add([(b[0]+b[3])//2,b[1]+1,(b[2]+b[5])//2],f'Центр объёма {i+1} (проверь высоту)')
    snap=zones._read(zones.root(data)/'snapshots'/(zid+'.json'))
    for c in snap.get('cells',[]):
        if c.get('unknown'):continue
        code=c['code'].split(':')[-1]
        if 'contents' in c or c.get('portal') or code.startswith(('anvil-','forge','quern','oven','firepit','trough-','barrel-','clayoven','helvehammer')):
            add(c['pos'],book.names.get(code,code))
    cfg=z.get('farm',{}).get('config',{})
    for k,name in [('anchor','Центр хозяйства'),('seed_store','Семена'),('hay_store','Сено'),('bed','Кровать')]:add(cfg.get(k),name)
    for p in cfg.get('pens',[]):add(p['pos'],p['name'])
    for i,p in enumerate(cfg.get('meadows',[])):add(p['pos'],f'Луг {i+1}')
    # Preserve named coordinates of older procedures in the selector.
    for p in z['procedures'].values():
        for s in p['steps']:
            for key in zones.POINTS:add((s.get('order') or {}).get(key),'Сохранённая точка: '+key)
            add(s.get('proof',{}).get('pos'),'Точка проверки')
    return dict(actions=ACTIONS,points=list(points.values()),
        items=[dict(code=c,name=n) for c,n in sorted(book.names.items(),key=lambda x:(x[1],x[0]))],
        scanned=z.get('observation',{}).get('scanned'),complete=z.get('observation',{}).get('complete',False))
