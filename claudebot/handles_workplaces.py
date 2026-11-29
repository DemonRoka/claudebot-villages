"""Universal work/visit targets; available to every role."""
import handles
from handles import handle
import facilities
import workplaces


@handle('рабместо','[<имя> [здесь|искать=блок|нужно=поле:блок,поле:блок] [вид=block|entity] [место=…]]',
        'запомнить назначение рабочего места/цели или посмотреть найденные места',aliases=('workplaces','рабочее-место'),
        help='''Для любой роли: оборудование, дерево/растение, животное, точка отдыха или участок.
  рабместо кузня нужно=anvil:наковальня,forge:горн
  рабместо помол искать=жернов поле=quern
  рабместо яблоки искать=fruittreebranch
  рабместо стадо искать=goat вид=entity поле=entity
  рабместо пост здесь
  рабместо пост pos=x,y,z
  рабместо кузня
  кцели кузня                  найти, проверить и дойти
  smith ... workplace=кузня    использовать место и бронь в настоящем поручении
  работа-снять кузня           снять отметку незавершённой работы после проверки остатка
Место по умолчанию своё поселение; радиус=24 — локальный поиск вокруг бота/известного места, максимум32.
Координаты — подсказка; тело перепроверяет объект, доступ и путь. Опасный/частично выполненный процесс
не переносится на другую цель автоматически. Для произвольного приказа поле=… задаёт его аргумент.''')
def h_workplace(words,kv):
    data=handles.data(); bot=int(handles.me()['id'])
    if not words: return workplaces.brief(data,bot) or 'Рабочие цели ещё не записаны: рабместо <имя> искать=… или здесь.'
    name=' '.join(str(w) for w in words if str(w).lower()!='здесь')
    if not kv and 'здесь' not in words:
        return workplaces.describe(data,bot,name)
    kind=kv.get('вид',kv.get('kind','block'))
    kind={'объект':'block','точка':'point','существо':'entity'}.get(kind,kind)
    field=kv.get('поле',kv.get('field','entity' if kind=='entity' else 'pos'))
    if 'здесь' in words or 'pos' in kv:
        state=handles.ctl.read_json(handles.ctl.bot_path('state')) or {}
        pos=kv.get('pos') or (state.get('bot') or {}).get('pos')
        needs=[dict(key=field,kind='point',pos=pos)]
    elif kv.get('нужно',kv.get('needs')):
        needs=[]
        for item in str(kv.get('нужно',kv.get('needs'))).split(','):
            if ':' not in item: raise handles.Fail('нужно=поле:блок,поле:блок')
            k,v=item.split(':',1)
            match=facilities.normalize(v)
            needs.append(dict(key=k,kind='block',match='clayoven|oven' if match=='oven' else match))
    else:
        match=kv.get('искать',kv.get('find'))
        if not match: raise handles.Fail('Укажи искать=блок, нужно=поле:блок или здесь.')
        match=facilities.normalize(match)
        needs=[dict(key=field,kind=kind,match='clayoven|oven' if match=='oven' else match)]
    try: workplaces.define(data,bot,name,needs,scope=kv.get('место',kv.get('place')),radius=kv.get('радиус',kv.get('radius',24)))
    except (ValueError,TypeError) as e: raise handles.Fail(str(e))
    return 'Записана рабочая цель «%s». кцели %s — самостоятельно найти и проверить.'%(name,name)


@handle('кцели','<имя>','найти и проверить своё рабочее место или цель, дойти к нему',body=True,aliases=('workgo',))
def h_workgo(words,kv):
    if not words: raise handles.Fail('кцели <имя>')
    try: oid=handles.ctl.send(dict(do='workplace',workplace=' '.join(map(str,words))))
    except ValueError as e: raise handles.Fail(str(e))
    return 'Начат поиск рабочей цели, итог придёт событием '+oid


@handle('работа-снять','<имя>','освободить свою бронь/отметку прерванной работы после проверки остатка',body=True)
def h_release(words,kv):
    if not words: raise handles.Fail('работа-снять <имя>')
    try: oid=handles.ctl.send(dict(do='workplace',action='release',name=workplaces.key(' '.join(map(str,words)))))
    except ValueError as e: raise handles.Fail(str(e))
    return 'Запрошено освобождение своей рабочей цели, событие '+oid
