"""Маршруты жителей (12.10: «нужно создать систему маршрутов, которую смогут заполнять нпс и обращаться к
ней, если нужно куда-то дойти; редактировать, изменять, если что-то поменялось, и быстро вызывать» — Клод «забыл», как
спуститься в погреб к телепорту: маршрут был, но шёл всегда с первой точки, у двери мастерской наверху, а Клод стоял уже
в погребе, откуда поиск пути игры наверх по резным ступеням не находит).

claudebots/routes.json — общий список (прежний формат сессии Аве): {name, words, from, to, path [[x,y,z]…], back, portal,
by, t, uses, fails, last}. Записывает житель сам (ниточка `маршрут запись <имя>`): пока запись идёт, панель раз в
секунду берёт его место (или место игрока, за которым он идёт: `за Имя`) и пишет точки — на ровном реже, на ступенях и
спусках каждую. Прыжок дальше 20 м — портал: маршрут кончается на нём. `маршрут стоп` — сохранить. Ходят по нему
`go <имя или слово>` (macros.s_go): с ближайшей к боту точки, не с первой; по месту назначения — если конец маршрута
рядом с ним. Неудача у точки — счёт fails и подсказка перезаписать.
"""
import geom
import json
import jsonio
import math
import os
import re
import time

FILE = "routes.json"
REC = "route-rec.json"
JUMP = 20.0             # a step longer than this between two looks: a translocator took the walker
MAX_REC = 15 * 60       # a recording stops by itself after this
NEAR = 100              # a route whose nearest point is further than this is no use from here


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def _read(path):
    return jsonio.read(path)


def load(data):
    v = _read(_path(data))
    return v if isinstance(v, list) else []


def save(data, routes):
    jsonio.write(_path(data), routes, indent=1)


def dist3(a, b):
    return geom.dist3(a, b)


def points_of(r):
    """Every point of a route in order: its path, then the portal."""
    pts = [list(p) for p in r.get("path") or []]
    if r.get("portal"):
        pts.append([r["portal"][0] + 0.5, r["portal"][1], r["portal"][2] + 0.5])
    if not pts and r.get("to"):
        pts.append(list(r["to"]))
    return pts


def nearest_index(r, here):
    pts = points_of(r)
    if not pts or not here:
        return 0, None
    k = min(range(len(pts)), key=lambda i: dist3(pts[i], here))
    return k, dist3(pts[k], here)


def stem(w):
    return re.sub(r"[аяыиеуюойьё]+$", "", str(w).lower().replace("ё", "е")) or str(w).lower()


def matches(r, word):
    """The route by its words, or by a word of its name (телепорт, погреб, «из погреба наверх»)."""
    w = str(word or "").lower().replace("ё", "е").strip()
    if not w:
        return False
    if w == str(r.get("name") or "").lower().replace("ё", "е"):
        return True
    if w in [str(x).lower() for x in r.get("words") or []]:
        return True
    if " " in w:
        return False                    # several words: the whole name or a word only (not «наверх обратно» for «наверх»)
    s = stem(w)
    if len(s) >= 4 and any(stem(x).startswith(s) or s.startswith(stem(x)) for x in r.get("words") or [] if len(stem(x)) >= 4):
        return True
    return len(s) >= 4 and any(stem(x).startswith(s) for x in re.findall(r"[а-яёa-z]+", str(r.get("name") or "").lower()))


def find(data, word, here):
    """The route called so that starts (or passes) nearest the bot: (route, from index) or (None, why)."""
    best = None
    for r in load(data):
        if not matches(r, word):
            continue
        k, d = nearest_index(r, here)
        if d is None:
            continue
        if best is None or d < best[2]:
            best = (r, k, d)
    if best is None:
        return None, "маршрута «%s» нет (маршрут — список)" % word
    r, k, d = best
    if d > NEAR:
        return None, "маршрут «%s» отсюда далеко: ближайшая его точка в %d м" % (r["name"], d)
    return r, k


def to_place(data, dest, here, within=8):
    """A route ending by the destination whose points pass near the bot: (route, from index) or (None, None)."""
    best = None
    for r in load(data):
        pts = points_of(r)
        if not pts or dist3(pts[-1], dest) > within:
            continue
        k, d = nearest_index(r, here)
        if d is None or d > 40:
            continue
        if best is None or d < best[2]:
            best = (r, k, d)
    return (best[0], best[1]) if best else (None, None)


def steps(r, k=0):
    """The mod's orders for a route from point k on: the path, then into the portal and in it till it sends (portal: not a
    fixed 6 s, 18.10 e152)."""
    path = [list(p) for p in r.get("path") or []][k:]
    out = [{"do": "goto", "path": path, "route": r.get("name")}] if path else []
    if r.get("portal"):
        x, y, z = r["portal"]
        out += [{"do": "portal", "x": x + 0.5, "y": y, "z": z + 0.5, "timeout": 40}]
    return out


def portal_steps(steps):
    """A walk into a translocator's cell and a wait there (an old route's «goto near ≤ 0.4, wait N») made a portal order:
    in it till it sends (e152: Клод's courier legs ended on the same side, «arrival not confirmed»)."""
    out, i = [], 0
    while i < len(steps):
        s = steps[i]
        nxt = steps[i + 1] if i + 1 < len(steps) else None
        if isinstance(s, dict) and s.get("do") == "goto" and float(s.get("near") or 9) <= 0.4 and isinstance(nxt, dict) \
                and nxt.get("do") == "wait" and (s.get("pos") or s.get("x") is not None):
            p = s.get("pos") or [s.get("x"), s.get("y"), s.get("z")]
            out.append({"do": "portal", "x": p[0], "y": p[1], "z": p[2], "timeout": 40})
            i += 2
            continue
        out.append(s)
        i += 1
    return out


def mark(data, name, ok, why=""):
    routes = load(data)
    for r in routes:
        if r.get("name") == name:
            if ok:
                r["uses"] = int(r.get("uses") or 0) + 1
            else:
                r["fails"] = int(r.get("fails") or 0) + 1
                r["lastFail"] = [round(time.time()), str(why)[:160]]
            r["last"] = round(time.time())
            save(data, routes)
            return


# ---- recording ----

def _rec_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", REC)


def recording(data, bot):
    return _read(_rec_path(data, bot))


def start(data, bot, name, words=(), who=None):
    rec = {"name": name, "words": [w for w in words if w], "who": who, "t0": round(time.time()), "points": []}
    p = _rec_path(data, bot)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    return rec


def cancel(data, bot):
    try:
        os.remove(_rec_path(data, bot))
        return True
    except OSError:
        return False


def sample(data, bot, pos, now=None):
    """One look of a recording (the panel, once a second): the walker's place into the points. A step longer than JUMP
    is a portal: the route ends there and is saved. Returns a line to tell the agent when it ended, else None."""
    rec = recording(data, bot)
    if not rec or not pos:
        return None
    now = now or time.time()
    pts = rec.get("points") or []
    p = [round(float(pos[0]), 1), round(float(pos[1]), 1), round(float(pos[2]), 1)]
    if pts and dist3(pts[-1], p) > JUMP:
        last = pts[-1]
        return stop(data, bot, portal=[math.floor(last[0]), math.floor(last[1]), math.floor(last[2])])
    if not pts or dist3(pts[-1], p) >= 0.6:
        pts.append(p)
        rec["points"] = pts[-2000:]
        with open(_rec_path(data, bot), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
    if now - rec.get("t0", now) > MAX_REC:
        return stop(data, bot)
    return None


def simplify(points):
    """The points a walk needs: where the height changes every one (stairs, edges: the pathfinder will not find them on
    its own), on the flat one every 6 m and where the way turns."""
    if len(points) <= 2:
        return [list(p) for p in points]
    out = [list(points[0])]
    for i in range(1, len(points) - 1):
        prev, cur, nxt = out[-1], points[i], points[i + 1]
        if abs(cur[1] - prev[1]) >= 0.4 or abs(nxt[1] - cur[1]) >= 0.4:
            out.append(list(cur))                       # a step up or down: each of them
            continue
        if dist3(prev, cur) >= 6:
            out.append(list(cur))
            continue
        a = (cur[0] - prev[0], cur[2] - prev[2])
        b = (nxt[0] - cur[0], nxt[2] - cur[2])
        la, lb = math.hypot(*a), math.hypot(*b)
        if la > 0.3 and lb > 0.3:
            cosang = (a[0] * b[0] + a[1] * b[1]) / (la * lb)
            if cosang < math.cos(math.radians(35)) and dist3(prev, cur) >= 1.2:
                out.append(list(cur))                   # the way turns (a door, a corner)
    out.append(list(points[-1]))
    return out


def stop(data, bot, portal=None, by=None):
    """The recording saved as a route (the same name replaces the old one: «изменилось — перезапиши»). A line saying
    what was saved, or why not."""
    rec = recording(data, bot)
    if not rec:
        return "запись маршрута не идёт"
    cancel(data, bot)
    pts = rec.get("points") or []
    if len(pts) < 2 and not portal:
        return "маршрут «%s» не записан: я почти не сдвинулся (%d точек)" % (rec["name"], len(pts))
    path = simplify(pts)
    route = {"name": rec["name"], "words": rec.get("words") or [], "from": [math.floor(v) for v in path[0]],
             "to": [math.floor(v) for v in (portal or path[-1])], "path": path[1:] if len(path) > 1 else path,
             "by": by or str(bot), "t": round(time.time()), "uses": 0, "fails": 0}
    if rec.get("who"):
        route["shown"] = rec["who"]
    if portal:
        route["portal"] = portal
    routes = [r for r in load(data) if r.get("name") != route["name"]]
    routes.append(route)
    save(data, routes)
    return "маршрут «%s» записан: %d точек (из %d), от %s до %s%s. Идти — go %s" % (
        route["name"], len(route["path"]), len(pts), " ".join(map(str, route["from"])), " ".join(map(str, route["to"])),
        ", кончается порталом" if portal else "", route["name"] if " " not in route["name"] else (route["words"] or [route["name"]])[0])


# ---- for the agent ----

def describe(r, here=None):
    k, d = nearest_index(r, here) if here else (0, None)
    bits = ["%d точек" % len(r.get("path") or [])]
    if r.get("portal"):
        bits.append("в конце портал")
    if r.get("words"):
        bits.append("слова: " + ", ".join(r["words"]))
    if d is not None:
        bits.append("ближайшая точка в %d м" % d)
    if r.get("uses") or r.get("fails"):
        bits.append("прошли %d, сорвалось %d" % (int(r.get("uses") or 0), int(r.get("fails") or 0)))
    return "«%s» (%s)" % (r.get("name"), "; ".join(bits))


def near_line(data, here, limit=6):
    """«Маршруты отсюда: …» for the agent's turn: those passing within NEAR, nearest first; "" when none."""
    if not here:
        return ""
    rows = []
    for r in load(data):
        k, d = nearest_index(r, here)
        if d is not None and d <= NEAR:
            rows.append((d, r))
    if not rows:
        return ""
    rows.sort(key=lambda t: t[0])
    return "Маршруты отсюда (go <имя> — идти, с ближайшей точки; маршрут — список и запись): " + "; ".join(
        describe(r, here) for _, r in rows[:limit])
