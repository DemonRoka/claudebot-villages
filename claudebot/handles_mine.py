"""Miner's decisions: goal, observed entrance, store and responses to hazards."""
import time
import re
import minework as mw
from handles import handle, data, me, Fail
from thinktree import check, Finding


def _soul_scout(p):
    """The resident's scouting as a soul's occupation: running now, or its ledger left by one (miner.json "ended")."""
    import occupation
    o=occupation.load(data(),me()["id"])
    if occupation.running(o) and o.get("what")=="разведка руды":
        return True
    return bool(p.get("ended")) and bool((mw.read(mw.folder(data(),me()["id"])/"mine-ledger.json",{}) or {}).get("survey"))


@handle("шахтёр", "[освоить x,z дорога=N | разведка здесь|x,y,z источник | цель код N | шахта имя x,y,z направление длина глубина порода наблюдение | пауза | продолжить]",
        "шахты, добыча и нехватка места под камень", who="all", aliases=("miner",))
def miner(words, kv):
    p=mw.profile(data(),me()["id"])
    if p.get("scout"):
        # The base's scout (prospector.py): his rings are the routine's; a «shown place» or a mine of this handle took his
        # survey away (22.10 17:27 live: Горазд's agent «шахтёр разведка здесь…», the routine walked to the chunk's middle and
        # round it for 12 minutes, every step lost).
        import prospector
        if words:
            raise Fail("ты разведчик базы: замеры чанк за чанком кольцами от базы ведёт распорядок сам, места и шахты не "
                       "назначаются; «шахтёр» без слов — где ты в обходе")
        return prospector.status_line(data(),me()["id"]) + (" (занятие «разведка руды» идёт)" if p.get(prospector.OCC) else "")
    if not words and not p.get("mines") and not p.get("goal") and _soul_scout(p):
        # A soul's «разведка руды» before its first look writes the flags, or after it ended (prospector.occupation_off):
        # its rings all the same, not «Шахтёр: пауза; цель None» (27.10 Железный Брод: Мирослав right after the start).
        import prospector, occupation
        o=occupation.load(data(),me()["id"])
        run=occupation.running(o) and o.get("what")=="разведка руды"
        return prospector.status_line(data(),me()["id"]) + ("; занятие «разведка руды» идёт" if run else
            "; сейчас не ведётся — продолжить: `занятие разведка руды [минут] 'почему'`")
    if not words:
        b=mw.read(mw.folder(data(),me()["id"])/"mine-ledger.json",{})
        m=next((m for m in p.get("mines",[]) if m["id"]==p.get("active")),None)
        if m and m.get("kind")=="spiral":
            import minespiral
            from types import SimpleNamespace
            return minespiral.summary(SimpleNamespace(data=data(),id=me()["id"]),m)+". Спуск и подъём — по лестнице (spiral act=down|up), маршрут «шахта-%d-%s»." % (me()["id"],m["id"])
        commission=p.get("commission") or {}
        if commission.get("status")=="active":
            return "Освоение сохранённого замера %s; дорога %s, действующая шахта %s. После дороги осмотр устья и заказ строителю. Прежняя разведка сохранена." % (commission["origin"],commission.get("road"),p.get("active"))
        v=b.get("visit") or {}
        report=(v.get("survey") or {}).get("densityReport")
        if report:
            return "Полный замер показанного места %s сохранён, origin %s: %s" % (v["anchor"],report["origin"],re.sub(r"<[^>]*>","",report.get("text","")))
        if (b.get("visit") or {}).get("status") == "active":
            v=b["visit"]
            return "Разведка показанного места %s: %s; режим %s, проб %d. Распорядок сам подойдёт, расчистит грунт и измерит; ночью цель сохраняется." % (v["anchor"],v["why"],v["survey"].get("mode","density"),len(v["survey"].get("samples",[])))
        return "Шахтёр: %s; цель %s; шахта %s; сдано %s" % ("работает" if p.get("enabled") else "пауза",p.get("goal"),p.get("active"),b.get("delivered",{}))
    action=words[0]
    try:
        if action=="освоить":
            import minedevelop
            point=list(map(int,words[1].split(",")))
            if len(point)!=2:raise ValueError("освоить x,z [дорога=N]")
            job=minedevelop.assign(data(),me()["id"],point,int(kv["дорога"]) if kv.get("дорога") else None)
            return "Заказ освоения сохранён: %s; дорога %s. Нужен осмотр настоящего устья, затем подготовка строителем. Высокое содержание не означает найденные блоки руды." % (job["origin"],job.get("road"))
        elif action=="разведка":
            import minevisit, ctl, math
            if words[1]=="здесь":
                body=(ctl.read_json(ctl.bot_path("state")) or {}).get("bot") or {}
                anchor=[math.floor(v) for v in body.get("pos",[])]
            else:
                anchor=list(map(int,words[1].split(",")))
            minevisit.assign(data(),me()["id"],anchor," ".join(words[2:]))
            return "Показанное место записано. До ухода три разнесённые density-пробы и полный отчёт с координатами в памяти. Node6м не заменяет замер плотности. Деревенский маршрут сохранён."
        elif action=="цель":
            book=mw.read(mw.folder(data(),me()["id"])/"mine-ledger.json",{})
            p["goal"]={"code":words[1],"n":int(words[2]),"baseline":book.get("delivered",{}).get(words[1],0),"why":" ".join(words[3:]) or "для жителей деревни"}
        elif action=="шахта":
            entrance=list(map(int,words[2].split(",")))
            m={"id":words[1],"entrance":entrance,"direction":words[3],"length":int(words[4]),"depth":int(words[5]),"rock":words[6],"evidence":" ".join(words[7:]),"created":time.time()}
            mw.validate({"mines":[m]})
            import minesurvey
            m["density"]=minesurvey.evidence_for(data(),me()["id"],entrance)
            why=mw.protected(data(),[entrance]+[s["foot"] for s in mw.blueprint(m)])
            if why: raise Fail(why)
            if any(x["id"]==m["id"] for x in p.get("mines",[])): raise Fail("это имя шахты уже есть; для продолжения задай новый участок")
            p.setdefault("mines",[]).append(m)
            p["active"]=m["id"]
        elif action in ("пауза","продолжить"):
            p["enabled"]=action=="продолжить"
            # A saved explicit decision; the routine consumes it, avoiding concurrent edits to routine.json.
            if p["enabled"]: p["resumeAt"]=time.time()
        else: raise Fail("разведка / цель / шахта / пауза / продолжить")
        mw.save_profile(data(),me()["id"],p)
    except (ValueError, IndexError, TypeError) as e:
        raise Fail("неверные параметры: %s" % e) from e
    return "Шахтёр: решение записано; проверку места и работу выполнит распорядок"


@check("miner-fork","Развилка шахтёра",who="line:N",cooldown=60,prio=2)
def miner_fork(view):
    p=mw.profile(view.data,view.bot)
    if not p.get("enabled"): return None
    flags=(mw.read(mw.folder(view.data,view.bot)/"brain/routine.json",{}) or {}).get("flags",{})
    why=flags.get("mine-blocked")
    if why:
        return Finding("Шахта остановлена: %s. Добытый камень распорядок хранит; решения по шахте — ниточка шахтёр; тот же приказ упрётся в то же." % why.get("why"),key="miner-"+str(why.get("at")))
    if not p.get("active"):
        commission=p.get("commission") or {}
        if commission.get("status")=="active":
            return Finding("Поручено освоить сохранённый замер %s; дорога %s. Статус пути: дорога %s. Код сохраняет старые пробы/раскоп, ждёт готового пути, затем выбирает устье и заказывает ограждение строителю." % (commission["origin"],commission.get("road"),commission.get("road")),key="miner-develop-"+str(commission["at"]))
        book=mw.read(mw.folder(view.data,view.bot)/"mine-ledger.json",{})
        visit=book.get("visit") or {}
        if visit.get("status")=="active":
            return Finding("Сохранено поручение разведать показанное место %s (%s). Полный DENSITY-замер — три пробы (node6м его не заменяет); частичные пробы сохраняются; ручная проба недоступной клетки не выходит." % (visit["anchor"],visit["why"]),key="miner-visit-"+visit["id"])
        s=book.get("survey",{})
        if s.get("candidate"):
            return Finding("Разведка нашла Хорошую или более плотность: %s. Код проверяет поиск поблизости и устье, затем заказывает строителю ограждение и свет. Устье можно выбрать и самому — в пределах 16 м, по mineview." % s["candidate"]["best"],key="miner-site-"+str(s["candidate"]["at"]))
        if s.get("total") and s.get("index",0)>=s["total"]:
            return Finding("Обход округи до 320 м закончен: подходящих показаний нет. Журнал разведки и выходы породы — mineview; новый маршрут — твой выбор.",key="miner-survey-exhausted")
