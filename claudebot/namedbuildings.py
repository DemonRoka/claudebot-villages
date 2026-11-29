"""Resolve player building names from the known map, before looking for block codes."""
import math
import re
import walking


def tokens(name):
    words=re.findall(r'[a-zа-яё]+',name.lower().replace('ё','е'))
    return {re.sub(r'(ами|ями|ого|ему|ой|ая|ые|ов|ам|ах|у|а|ы|и|е)$','',w) for w in words if len(w)>2}


def find(data, name, here):
    import buildingmat
    mats,rest=buildingmat.split(name.split())       # «каменный дом»: the material from the census's snapshot, the kind from the name
    query=tokens(' '.join(map(str,rest)) if mats and rest else name)
    if not (mats and rest): mats=[]
    if not query:
        return None
    aliases={'амбар':{'хлев'}, 'кузница':{'кузня'}, 'мастерская':{'мастерск'}}
    for alias in aliases.get(name.lower(),set()):
        query |= tokens(alias)
    candidates=[]
    for b in walking.load_buildings(data):
        box=b.get('box') or []
        if len(box)!=6 or not (query & tokens(b.get('name',''))):
            continue
        if mats and not buildingmat.has(buildingmat.shares(data,b),mats):
            continue
        pos=[(box[0]+box[3])//2,box[1]+1,(box[2]+box[5])//2]
        distance=math.hypot(pos[0]-here[0],pos[-1]-here[-1]) if here else 0
        if distance<=1500:
            candidates.append((distance,b.get('name','постройка'),pos))
    if not candidates:
        return None
    _,name,pos=min(candidates)
    return pos,'постройка «'+name+'» (по карте; проход проверяет тело)'
