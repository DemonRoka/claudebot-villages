"""Shared memory of installed objects, separate from consumable warehouse stock."""
from collections import Counter
import math
import time
import stocks

GROUPS={"оборудование":"work", "рабочие":"work", "мастерская":"work", "механизмы":"mechanism", "емкости":"vessel",
        "ёмкости":"vessel", "хозяйство":"husbandry", "быт":"household", "проходы":"access", "хранилища":"storage"}
WORDS={"наковаль":"anvil", "горн":"forge", "жернов":"quern", "боч":"barrel", "вед":"bucket", "вёд":"bucket",
       "стойк":"toolrack", "мельниц":"windmillrotor", "печ":"oven", "кост":"firepit", "автомолот":"helvehammer",
       "домниц":"bloomery", "двер":"door", "лестниц":"ladder", "люк":"trapdoor", "кроват":"bed",
       "кормуш":"trough", "корыто":"trough", "полк":"shelf"}


def records(data, view=None):
    rows=[]
    for area in (stocks.census(data) if view is None else view).get("areas",[]):
        objects=area.get("objects")
        if objects is None:
            objects=[dict(s,contents=[{"code":c,"n":n} for c,n in s.get("items",{}).items()],
                          storageKind=s.get("kind"),use="take",kind="display" if s.get("kind") in stocks.NOT_STORES else "storage")
                     for s in area.get("stores",[])]
        for obj in objects:
            if len(obj.get("pos",[]))!=3:continue
            rows.append(dict(obj,area=area.get("key"),place=area.get("name") or area.get("key"),
                             seen=obj.get("seen") or area.get("t"),partial=bool(area.get("missing"))))
    return rows


def normalize(word):
    w=(word or "").strip().lower()
    for key,value in WORDS.items():
        if w.startswith(key):return value
    return stocks.normalize(w)


def matches(row, word):
    w=(word or "").strip().lower()
    if w in ("", "all", "все", "всё"):return True
    if w in GROUPS:return row.get("kind")==GROUPS[w]
    if w in ("пол", "на полу", "предметы"):return row.get("storageKind") in ("pile","wall","rack")
    if w in ("стена", "у стены"):return row.get("storageKind")=="wall"
    w=normalize(w)
    return stocks.matches(row.get("block",""),w) or any(stocks.matches(i.get("code",""),w) or
            stocks.matches(i.get("liquid") or "",w) for i in row.get("contents",[])) or stocks.matches(row.get("liquid") or "",w)


def selected(data,bot,what=None,place=None,near=None,view=None):
    own=stocks.area_key(data,bot)
    areas=(stocks.census(data) if view is None else view).get("areas",[])
    if place in (None,"", "своё", "свое"):key=own
    elif place in ("все","all"):key=None
    elif place in ("база","base"):key="base"
    else:key=next((a["key"] for a in areas if str(place).lower() in (str(a.get("key")).lower(),str(a.get("name")).lower())),place)
    rows=[r for r in records(data,view) if (key is None or r["area"]==key) and matches(r,what)]
    rows.sort(key=lambda r:(r["area"]!=own, math.dist(near,r["pos"]) if near and len(near)==3 else 0, tuple(r["pos"])))
    return rows,key


def describe_codes(data,bot,codes,near=None,place="all",view=None):
    """describe() for the codes a «где» read its words as: the rows of each, nearest first, one list."""
    rows,seen=[],set()
    for c in codes:
        for r in selected(data,bot,c,place=place,near=near,view=view)[0]:
            if tuple(r["pos"]) not in seen:
                seen.add(tuple(r["pos"]));rows.append(r)
    if not rows:return ""
    if near and len(near)==3:rows.sort(key=lambda r:math.dist(near,r["pos"]))
    return "\n".join(["Установлено / лежит вне сундуков (оборудование не свободный запас):"]+[line(r) for r in rows[:8]]+
                     (["Ещё %d."%(len(rows)-8)] if len(rows)>8 else []))


def line(row):
    pos=",".join(str(v) for v in row["pos"])
    contents=[]
    for i in row.get("contents",[]):
        text="%s ×%s"%(i.get("code"),i.get("n",1))
        if "litres" in i:text+=" (%s л %s)"%(i["litres"],i.get("liquid") or "пусто")
        contents.append(text)
    details=("; содержимое: "+", ".join(contents)) if contents else ("; пусто" if row.get("slots") else "")
    if row.get("known") is False:details="; внутрь не заглядывал(а)"      # (storeknow.view: a closed one never looked into)
    elif row.get("known"):details+=" (так было, когда заглядывал(а))"
    if "litres" in row:details+="; жидкость: %s л %s"%(row["litres"],row.get("liquid") or "пусто")
    if "sealed" in row:details+="; "+("запечатана" if row["sealed"] else "открыта")
    if "lit" in row:details+="; "+(("горит, ещё %s ч"%row["hoursLeft"]) if row["lit"] and "hoursLeft" in row else "горит" if row["lit"] else "не горит")
    if row.get("use")=="take":action="содержимое: take pos=%s what=код; сам блок установлен"%pos
    elif row.get("use")=="work":action="работа на месте; не свободный материал"
    else:action="inspect pos=%s; использовать по назначению"%pos
    if row.get("known") is False:return "%s %s [%s]%s; %s"%(row.get("block"),pos,row["place"],details,action)
    old="; прежнее наблюдение" if row.get("stale") or time.time()-(row.get("seen") or 0)>stocks.STALE else ""
    return "%s %s [%s; %s%s]%s; %s"%(row.get("block"),pos,row["place"],stocks.ago(row.get("seen")),old,details,action)


def catalogue(data,bot,what=None,place=None,near=None,page=1,limit=30,view=None):
    rows,key=selected(data,bot,what,place,near,view)
    areas=stocks.census(data).get("areas",[])
    included=[a for a in areas if key is None or a.get("key")==key]
    page=max(1,int(page)); limit=max(1,min(80,int(limit))); start=(page-1)*limit
    out=["Обстановка: %s; найдено %d, страница %d. Установленные блоки не входят в свободные запасы."%(key or "все места",len(rows),page)]
    if not included:return out+["Это место ещё не осмотрено: обстановка обновить."]
    if any(a.get("objectsVersion")!=1 for a in included):out.append("Пока есть только старая перепись хранилищ; оборудование ещё не учтено.")
    if any(a.get("missing") or time.time()-(a.get("t") or 0)>stocks.STALE for a in included):
        out.append("Часть сведений по прежнему осмотру; отсутствие записи не доказывает отсутствия объекта. Обстановка обновить.")
    if not rows:out.append("Подходящих записей в памяти нет.")
    out += [line(r) for r in rows[start:start+limit]]
    if len(rows)>start+limit:out.append("Продолжение: тот же запрос с страница=%d."%(page+1))
    elif start>=len(rows) and rows:out.append("Эта страница пуста; начни с страница=1.")
    return out


def brief(data,bot):
    import villageplaces
    places=villageplaces.brief(data,bot)
    rows,key=selected(data,bot)
    if not rows:return "Обстановка: ещё нет памяти об оборудовании; обстановка обновить." + ('\n'+places if places else '')
    counts=Counter(stocks.short(r.get("block") or "?") for r in rows)
    text=", ".join("%s ×%d"%v for v in sorted(counts.items()))
    if len(text)>1300:text=text[:1300].rsplit(",",1)[0]+", …"
    return "Обстановка (%s): %s. Координаты, содержимое стоек/пола, ёмкости: обстановка <что>, обстановка все; обновить — обстановка обновить."%(key,text) + ('\n'+places if places else '')


def describe(data,bot,what,near=None,place="all",view=None):
    """place None: its own place only (a soul: docs/soul.md — not what stands in another village 7 km off, e421)."""
    rows,_=selected(data,bot,what,place=place,near=near,view=view)
    if not rows:return ""
    return "\n".join(["Установлено / лежит вне сундуков (оборудование не свободный запас):"]+[line(r) for r in rows[:8]]+
                     (["Ещё %d; обстановка %s место=все для полного списка."%(len(rows)-8,what)] if len(rows)>8 else []))
