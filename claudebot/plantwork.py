"""A resident's explicit decorative planting intentions, executed by its local routine.

  python claudebot/plantwork.py --bot 3 add --pot X,Y,Z --plant flower-catmint-free --source X,Y,Z
  python claudebot/plantwork.py --bot 3 list

The model chooses the plant and place. This module neither invents decoration nor writes dialogue.
Intentions live apart from routine.json so a running routine cannot overwrite a new request.
"""
import argparse
import hashlib
import json
import jsonio
import math
from pathlib import Path
import re
import time

import ctl


def path(data, bot):
    return Path(data) / "claudebots" / str(bot) / "brain" / "plantings.json"


def point(value):
    if isinstance(value, str):
        value = [int(x) for x in value.split(",")]
    if not isinstance(value, list) or len(value) != 3 or any(type(x) is not int for x in value):
        raise ValueError("нужны три целые координаты x,y,z")
    return value


def intention(pot, plant, source=None, why=""):
    pot = point(pot)
    if not isinstance(plant, str) or not re.fullmatch(r"flower-[a-z0-9-]+", plant):
        raise ValueError("нужен точный игровой код цветка: flower-...")
    source = point(source) if source is not None else None
    if source is not None and math.dist(pot, source) > 128:
        raise ValueError("место сбора дальше 128 блоков от горшка: сначала нужна отдельная разведка")
    identity = [pot, plant, source]
    key = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()[:16]
    return dict(id=key, pot=pot, plant=plant, source=source, why=str(why)[:160])


def goals(data, bot):
    result = []
    seen = set()
    for goal in (ctl.read_json(str(path(data, bot))) or {}).get("goals", [])[:32]:
        try:
            item = intention(goal["pot"], goal["plant"], goal.get("source"), goal.get("why", ""))
        except (ValueError, TypeError, KeyError):
            continue
        # Exactly one intention per pot. An occupied pot is never cleared by this module.
        pos = tuple(item["pot"])
        if pos not in seen:
            result.append(item)
            seen.add(pos)
    return result


def write_goals(data, bot, entries):
    jsonio.write(path(data, bot), {"goals": entries}, indent=2)


def required(ctx):
    """Keep real plants for unfinished intentions across interrupted trips and routine reloads."""
    from routine import norm
    if ctx.rt is None:
        return {}
    saved = ctx.rt.flag("plantwork") or {}
    need = {}
    for goal in goals(ctx.data, ctx.id):
        if not saved.get(goal["id"], {}).get("done"):
            code = norm(goal["plant"])
            need[code] = need.get(code, 0) + 1
    return need


def report(rt, ctx, goal, message, done=False):
    """Only the matching intention is settled; retries and late completions are harmless."""
    if goal["id"] not in {g["id"] for g in goals(ctx.data, ctx.id)}:
        return
    saved = rt.flag("plantwork") or {}
    state = saved.setdefault(goal["id"], {})
    if done:
        state.update(done=True, after=0, checked=0, result=message[:240])
        if not state.get("recorded"):
            from routine import village
            village.diary_add(ctx.data, ctx.id, "В горшке у %s растёт %s." %
                              (",".join(map(str, goal["pot"])), goal["plant"]))
            state["recorded"] = True
    else:
        state.update(after=time.time()+600, checked=0, result=message[:240])
        if state.get("notice") != message[:240]:
            if rt.ask(rt.brain, "Посадка %s в горшок %s отложена: %s" %
                      (goal["plant"], goal["pot"], message[:240])):
                state["notice"] = message[:240]
    rt.set_flag("plantwork", saved)


def deeds(ctx, rt):
    from routine import Deed
    hour = ctx.hour()
    if hour is None or not 6 <= hour < 15:
        return
    now = time.time()
    entries = goals(ctx.data, ctx.id)
    saved = rt.flag("plantwork") or {}
    # Bound local memory even when a model changes its mind many times.
    saved = {g["id"]: saved[g["id"]] for g in entries if g["id"] in saved}
    rt.set_flag("plantwork", saved)
    for goal in entries:
        key, pot, plant = goal["id"], goal["pot"], goal["plant"]
        state = saved.get(key, {})
        if state.get("done") or state.get("after", 0) > now:
            continue
        center = ctx.center()
        if not center or math.dist([pot[0],pot[2]], [center[0],center[-1]]) > 128:
            continue
        label = "посадить %s у %s" % (plant, ",".join(map(str, pot)))

        def failed(r, c, msg, goal=goal):
            report(r, c, goal, msg or "посадка не подтверждена")

        if not state.get("checked") or now-state["checked"] > 120:
            def checked(r, c, msg, goal=goal):
                prefix = "plant container at %s: " % " ".join(map(str, goal["pot"]))
                if msg == prefix + goal["plant"]:
                    report(r, c, goal, msg, done=True)
                elif msg == prefix + "empty":
                    current = r.flag("plantwork") or {}
                    current.setdefault(goal["id"], {}).update(checked=time.time(), after=0)
                    r.set_flag("plantwork", current)
                else:
                    report(r, c, goal, msg or "содержимое горшка неизвестно")
            yield Deed("plant-check-"+key, "проверить горшок у %s" % ",".join(map(str,pot)),
                       ["plant", "look=true", "pot="+",".join(map(str,pot))], done=checked, fail=failed)
            return

        def finished(r, c, msg, goal=goal):
            # Require the native placement receipt for this exact plant and pot.
            p = " ".join(map(str,goal["pot"]))
            rx = r"planted 1 " + re.escape(goal["plant"]) + r" in (?:small|large) container at " + re.escape(p) + r"(?:$|;| \|)"
            repeat = "already planted %s at %s; no item spent" % (goal["plant"],p)
            report(r,c,goal,msg,done=bool(re.search(rx,msg or "") or repeat in (msg or "")))

        steps = []
        if not ctx.count("^"+re.escape(plant)+"$"):
            import stocks
            store, have = (None,0)
            if state.get("storeAfter",0) <= now:
                store,have = stocks.store_with("="+plant,1,near=ctx.pos(),area="village-%s" % ctx.vid)
            if store and have:
                steps.append(dict(do="take",what="="+plant,n=1,pos=store))
            elif goal.get("source"):
                # Digging's BlockMatcher accepts a code substring, not the item matcher's '=' syntax.
                steps.extend([dict(do="dig",cells=[goal["source"]],only=plant,pickup=True),
                              dict(do="pickup",what="="+plant,r=3,optional=True)])
            else:
                def missing(c,goal=goal):
                    report(rt,c,goal,"нет цветка в запасах и не указано место сбора")
                yield Deed("plant-supply-"+key,label,fn=missing,quiet=True)
                return
        steps.append(dict(do="plant",pot=pot,what="="+plant))

        def errand_failed(r,c,msg,goal=goal,from_store=bool(steps and steps[0]["do"]=="take")):
            report(r,c,goal,msg or "посадка не подтверждена")
            if from_store:
                current=r.flag("plantwork") or {}
                current.setdefault(goal["id"],{})["storeAfter"]=time.time()+1800
                r.set_flag("plantwork",current)
        yield Deed("plant-do-"+key,label,
                   ["seq","steps="+json.dumps(steps,separators=(",", ":")),"label="+label],
                   done=finished,fail=errand_failed,ok=r"planted 1|already planted")
        return


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bot",type=int,required=True)
    sub=parser.add_subparsers(dest="verb",required=True)
    add=sub.add_parser("add")
    add.add_argument("--pot",required=True)
    add.add_argument("--plant",required=True)
    add.add_argument("--source")
    add.add_argument("--why",default="")
    sub.add_parser("list")
    remove=sub.add_parser("remove")
    remove.add_argument("--pot",required=True)
    args=parser.parse_args()
    data=ctl.data_path()
    if not any(int(b["id"])==args.bot for b in ctl.bots_list()):
        parser.error("неизвестный житель")
    entries=goals(data,args.bot)
    if args.verb=="add":
        try: goal=intention(args.pot,args.plant,args.source,args.why)
        except ValueError as exc: parser.error(str(exc))
        entries=[g for g in entries if g["pot"]!=goal["pot"]]
        if len(entries)>=32: parser.error("уже есть 32 поручения")
        entries.append(goal)
        write_goals(data,args.bot,entries)
        print("Поручение %s сохранено: %s в горшок %s; распорядок выполнит его днём." % (goal["id"],goal["plant"],goal["pot"]))
    elif args.verb=="remove":
        try: pot=point(args.pot)
        except ValueError as exc: parser.error(str(exc))
        write_goals(data,args.bot,[g for g in entries if g["pot"]!=pot])
        print("Поручение снято; уже начатая работа этим не прерывается.")
    else:
        state=ctl.read_json(str(path(data,args.bot).with_name("routine.json"))) or {}
        status=(state.get("flags") or {}).get("plantwork") or {}
        for goal in entries:
            print(json.dumps(dict(goal,status=status.get(goal["id"],{})),ensure_ascii=False))


if __name__=="__main__":
    main()
