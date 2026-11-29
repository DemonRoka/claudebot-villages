"""Shared zone passports and reusable, checked work procedures."""
import handles
from handles import handle
import zones
import workplans
import village

@handle('зона','[список|создать|осмотр|паспорт|статус|сохранить|запуск] [ID] ...',
    'общие объёмные зоны селения, свежий осмотр и процедуры независимо от исполнителя',aliases=('zone',),
    help='''Зона принадлежит селению, а не боту. Все координаты абсолютные, обе границы включены.
  зона список
  зона создать cellar-coal имя="Уголь в подвале" тип=уголь box=511796,106,511724,511804,112,511730
  зона создать bed-1 имя="Грядка 1" тип=огород box=x1,y1,z1,x2,y2,z2 родитель=house
  зона осмотр cellar-coal      новый осмотр без изменения блоков и прерывания текущего дела
  зона паспорт cellar-coal     результат последнего осмотра; также запрашивает новый
  зона статус mine-1 значение=depleted
  зона участок 104 высота=114,120 тип=огород имя="Огород у дома"
Статусы: planned, active, depleted, paused, retired. Большой объём дели на дочерние зоны.
Шаблон процедуры хранится в зоне. Сначала собери черновик «дело новое», «дело шаг» с явными точками.
  зона сохранить mill имя="Смолоть зерно"   скопировать черновик в процедуры зоны
  дело отмена                              освободить свой черновик
  зона запуск mill процедура=ID            запустить сохранённую процедуру этим работником
Перед каждым действием — новый серверный осмотр. Все целевые точки/объёмы должны быть внутри зоны.
Материалы подготовки можно брать со складов своего селения. Пока нет адаптеров больших угольных
камер и всех сезонных работ; предложенное назначение не означает готовую процедуру.
Остановка/отчёт/продолжение — обычные команды «дело». Сменить работника можно после завершения
или отмены его дела; процедуры и паспорт остаются в зоне. Не запускай одинаковое дело у двух ботов.''')
def h_zone(words,kv):
    data=handles.data();bot=int(handles.me()['id']);action=str(words[0]) if words else 'список'
    if action in ('обжига','обжиг','печная','печи'):        # «зона обжига [здесь [11x9] | x,z | рядом | убрать ID]» (kilnsite.py, 15.11)
        import handles_kiln
        return handles_kiln.kiln_zone(list(words[1:]),kv)
    try:
        if action=='список':
            place=village.place_of(village.load(data),bot)
            return '\n'.join('%s: %s [%s], %s; процедур %d'%(z['id'],z['name'],z['kindName'],z['status'],len(z['procedures'])) for z in zones.view(data,place)) or 'Зон пока нет.'
        if len(words)<2:raise ValueError('Укажи ID зоны.')
        zid=str(words[1])
        if action=='участок':
            z=zones.from_plot(data,bot,int(zid),kv.get('высота'),str(kv.get('тип','custom')),kv.get('имя'))
            zones.request(data,z['id']);return 'Участок включён в общий реестр: '+z['id']
        if action=='создать':
            old=zones.registry(data)['zones'].get(zid)
            if old and old['place']!=village.place_of(village.load(data),bot):raise ValueError('Это зона другого селения.')
            z=zones.define(data,zid,str(kv.get('имя',zid)),str(kv.get('тип','custom')),[kv.get('box')],
                place=village.place_of(village.load(data),bot),parent=kv.get('родитель'))
            zones.request(data,zid);return 'Зона зарегистрирована в селении; осмотр запрошен: '+z['id']
        if zones.get(data,zid)['place']!=village.place_of(village.load(data),bot):raise ValueError('Это зона другого селения.')
        if action in ('осмотр','паспорт'):return zones.describe(data,zid)
        if action=='статус':return zones.status(data,zid,str(kv.get('значение')))
        if action=='сохранить':return 'Процедура сохранена в зоне: '+zones.save_procedure(data,zid,str(kv.get('имя','')),workplans.read(data,bot))
        if action=='запуск':
            zones.run(data,zid,str(kv.get('процедура','')),bot);return workplans.brief(data,bot)
        raise ValueError('Смотри help зона.')
    except (ValueError,TypeError,KeyError) as e:raise handles.Fail(str(e)) from e
