"""Shared straight-road commissions; no body action when recording the intention."""
import handles
from handles import handle, Fail
import roadwork
import village


@handle("дорога", "[N | план N | x,z от=x,z ширина=2 | расчистить N [покрытие=нет] | продолжить N]", "план трассы, обмер и расчистка; покрытие отключается отдельно", who="village")
def road(words,kv):
    data=handles.data();bot=int(handles.me()["id"])
    board=village.load(data);view=village._place(board,village.place_of(board,bot))
    projects=[p for p in view.get("projects",[]) if p.get("road") and p.get("state")!="dropped"]
    if not words:
        return "\n".join(roadwork.describe(p).split("\n",1)[0] for p in projects) or "Дорог в заказах нет. Записать: дорога x,z от=x,z ширина=2"
    try:
        if words[0]=='план':
            p=next((p for p in projects if p['id']==int(words[1])),None)
            if not p:raise ValueError('нет такой дороги в поселении')
            import roadplan
            return roadwork.describe(p)+'\n'+roadplan.describe(p)
        if words[0]=='расчистить':
            pid=int(words[1])
            if not any(p['id']==pid for p in projects):raise ValueError('нет такой дороги в поселении')
            import roadplan
            surface=kv.get('покрытие')
            if surface is not None and str(surface).lower() not in ('да','нет','true','false'):raise ValueError('покрытие=да или покрытие=нет')
            roadplan.enable(data,pid,pave=None if surface is None else str(surface).lower() in ('да','true'))
            return roadwork.describe(roadwork.current(data,pid)).split('\n',1)[0]
        if words[0]=="продолжить":
            pid=int(words[1])
            if not any(p["id"]==pid for p in projects):raise ValueError("нет такой дороги в поселении")
            roadwork.reopen(data,pid)
            return "Дорога %d: участок будет проверен заново; готовые участки сохранены."%pid
        if str(words[0]).isdigit():
            p=next((p for p in projects if p["id"]==int(words[0])),None)
            return roadwork.describe(p) if p else "Нет такой дороги в поселении"
        def pair(v):return list(map(int,v.split(","))) if isinstance(v,str) else list(v)
        if not kv.get("от"):raise ValueError("укажи от=x,z — выход деревни снаружи построек")
        pid=roadwork.create(data,bot,pair(kv["от"]),pair(words[0]),int(kv.get("ширина",2)))
        return "Дорога %d сохранена на общей доске и карте: вся ось трассы, затем обмер и профиль. Лесоруб рубит, шахтёр срезает грунт/камень, плотник проверяет проход. Покрытие после расчистки; неизвестный рельеф ещё не считается осмотренным."%pid
    except (ValueError,TypeError,IndexError) as exc:raise Fail(str(exc)) from exc
