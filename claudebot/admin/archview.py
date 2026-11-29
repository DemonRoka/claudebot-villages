"""«НПС → Поселения → Архитектор» (docs/village-architect.md): the village's architect requests, its layout and book, and
one plan drawn from above and from its door side, coloured by material. GET /api/architect?place=N[&plan=NAME];
POST architect {op: request|model|cancel|redo, place, …}."""
import os
import re
import sys
import hashlib
import threading
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CB = os.path.dirname(HERE)
if CB not in sys.path:
    sys.path.insert(0, CB)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import cachedir

_RENDER_LOCK = threading.Lock()


def render_html(data, place, name, game_icons):
    """Read-only textured preview; never calls the architect or changes a plan."""
    if not re.fullmatch(r"[\w-]{1,128}", name or ""):
        raise ValueError("неверное имя чертежа")
    va = _va()
    source = Path(va.vdir(data, _key(place))) / "plans" / (name + ".json")
    if not source.is_file():
        raise FileNotFoundError("чертёж не найден")
    if game_icons is None:
        raise ValueError("нет загрузчика моделей игры (нужны numpy и Pillow)")
    import archrender
    defs = game_icons.defs_path
    assets = [source, defs, Path(archrender.__file__), Path(HERE) / "archrender.js",
              Path(HERE) / "icons.py", Path(HERE) / "gamevisuals.js", Path(HERE) / "vendor/three.r128.min.js"]
    stamp = "|".join(str(p.resolve()) + ":" + str(p.stat().st_mtime_ns) for p in assets)
    folder = cachedir.cache_root() / "architecture" / hashlib.sha256(stamp.encode()).hexdigest()[:24]
    with _RENDER_LOCK:
        html = folder / "review.html"
        if not html.is_file():
            cells, micro, doors, beams, bounds, notes = archrender.load_source(plan_path=source)
            scene = archrender.Scene(defs).build(cells, bounds, micro, doors, beams)
            scene["report"]["warnings"].extend(notes)
            scene["title"] = "Чертёж «" + name + "»"
            scene["source"] = "plan"
            archrender.write_viewer(scene, folder, scene["title"])
        return html.read_bytes()

COLOURS = [
    (r"^slantedroofing[a-z]*-thatch|^hay|^thatch", "#d9b85c"),
    (r"^slantedroofing[a-z]*-(red|fire|orange)clay", "#b5523b"),
    (r"^slantedroofing[a-z]*-(gray|blue|black)clay|^slantedroofing[a-z]*-slate", "#5f6670"),
    (r"^slantedroofing[a-z]*-sod", "#6f8f45"),
    (r"^slantedroofing", "#8a6a45"),
    (r"^cobblestone|^stonebricks|^stonepath", "#7d7f88"),
    (r"^log-placed|^supportbeam", "#6e4b2a"),
    (r"^debarkedlog", "#a37a4c"),
    (r"^planks|^plankslab", "#b98a55"),
    (r"^daub|^wattle", "#d8c8a0"),
    (r"^mudbrick|^cob|^rammed|^packeddirt", "#b08d6a"),
    (r"^door", "#5a3418"),
    (r"^lantern|^torchholder", "#ffd23c"),
    (r"^roughhewnfence|^wattlegate|^roughhewnfencegate", "#7b5a36"),
    (r"^chest|^stationarybasket|^barrel|^table|^firewood", "#c0392b"),
    (r"^bed", "#c0392b"),
]


def colour(code):
    for rx, c in COLOURS:
        if re.match(rx, code or ""):
            return c
    return "#999999"


def _va():
    import village_architect
    return village_architect


def _key(place):
    key = "base" if place in (None, "", "base", "None") else str(place)
    if not re.fullmatch(r"base|\d{1,6}", key):
        raise ValueError("place: base or a village's number")
    return key


def _rid(rid):
    if not re.fullmatch(r"r\d+-\d+", str(rid or "")):
        raise ValueError("id: a request's id (r3-12345)")
    return str(rid)


def view(data, place, plan=None):
    va = _va()
    key = _key(place)
    if plan:
        return plan_view(data, key, plan)
    cfg = va.config(data, key)
    reqs = []
    for r in va.requests(data, key)[:40]:
        a = r.get("answer") or {}
        row = {k: r.get(k) for k in ("id", "text", "byName", "by", "for", "state", "model", "cost", "plan",
                                     "projectId", "error", "t", "done", "told", "warnings", "kind", "knowledge", "designReview", "vision", "requirements",
                                     "note")}
        # 22.11.2026: окно разговора со старостой — a request may carry the admin's reference pictures and a note
        row["refImages"] = len(r.get("refImages") or [])
        row["notes"] = a.get("notes") if isinstance(a.get("notes"), str) else None
        if r.get("kind") == "relayout":
            # «Перестройка деревни»: before (the layout and the objects as they were) and after (the proposal), stages.
            row.update(objects=r.get("objects"), before=r.get("before"), after=a.get("layout"), moves=a.get("moves"),
                       stages=a.get("stages"), gaps=a.get("gaps"), effort=a.get("effort"), accepted=r.get("accepted"))
        reqs.append(row
                    | {"rationale": a.get("rationale"), "say": a.get("say"),
                       "rounds": [{"seconds": x.get("seconds"), "cost": x.get("cost"), "ok": x.get("ok"),
                                   "tokens": x.get("tokens"), "defects": [d.get("code") + ": " + d.get("msg", "")[:160]
                                                                          for d in x.get("defects") or []]}
                                  for x in r.get("rounds") or []]})
    lay = va.layout(data, key)
    boxes = []
    for r in va.requests(data, key):
        if r.get("state") == "done" and r.get("plan"):
            p = va._read(os.path.join(va.vdir(data, key), "plans", r["plan"] + ".json")) or {}
            if p.get("box"):
                boxes.append({"plan": r["plan"], "title": p.get("title"), "box": p["box"], "masses": p.get("masses"),
                              "door": p.get("door")})
    spent = sum(float(r.get("cost") or 0) for r in va.requests(data, key))
    return {"ok": True, "place": key, "model": cfg["model"], "dailyCap": cfg.get("dailyCap") or va.DAILY_CAP, "requests": reqs, "layout": lay, "book": va.book(data, key),
            "plans": boxes, "center": cfg.get("center"), "spent": round(spent, 3), "style": style_view(data, key)}


# The style's words (were the tab «Стиль»'s VIL_PART in panel.html; 22.11.2026: стиль пересматривает архитектор — the
# style is shown in the architect's pane).
STYLE_WORDS = {"logs": "брёвна", "log": "брёвна", "thatch": "солома", "planks": "доски", "plank": "доски", "stone": "камень",
               "cobblestone": "булыжник", "cobble": "булыжник", "mudbrick": "саманный кирпич", "brick": "кирпич",
               "clay": "черепица", "dirt": "земля", "packeddirt": "утоптанная земля", "wattle": "плетень",
               "daub": "мазанка", "cob": "глинобит", "sod": "дёрн", "shingles": "тёс", "debarked": "окорённые брёвна",
               "pine": "сосна", "oak": "дуб", "birch": "берёза", "maple": "клён", "larch": "лиственница", "spruce": "ель",
               "gable": "двускатная", "hip": "вальмовая", "shed": "односкатная", "flat": "плоская",
               "red": "красная", "gray": "серая", "fire": "огнеупорная", "dark": "тёмный", "light": "светлый"}


def _word(w):
    return STYLE_WORDS.get(w, w)


def _part_words(p):
    if not p:
        return None
    if isinstance(p, str):
        return _word(p)
    return _word(p.get("kind")) + (" (%s)" % _word(p["material"]) if p.get("material") else "")


def style_view(data, key):
    """The village's style for the architect's pane: name, text, parts in words, the review and history, the week."""
    import village
    import stylereview
    va = _va()
    b = village.load(data)
    st = village._place(b, va.vid_of(key)).get("style") or {}
    week = stylereview.state(data, key)
    out = {"exists": bool(st), "today": week["today"], "lastReviewDay": week["lastStyleDay"],
           "nextReviewDay": week["nextReviewDay"], "queued": bool(stylereview.open_request(data, key)),
           "on": bool(va.village_on(data, key))}
    if not st:
        return out
    parts = {p: _part_words(st.get(p)) for p in ("walls", "roof", "floor", "foundation")}
    if st.get("roofShape"):
        parts["roofShape"] = _word(st["roofShape"])
    if st.get("height"):
        parts["height"] = st["height"]
    if st.get("accents"):
        parts["accents"] = ", ".join(_part_words(a) or "" for a in st["accents"])
    r = st.get("review") or {}
    out.update(name=st.get("name"), text=st.get("text"), by=st.get("by"), at=st.get("at"), parts=parts,
               review={"at": r.get("at"), "decision": r.get("decision"), "why": r.get("why"), "change": r.get("change"),
                       "agent": r.get("agent")} if r else None,
               history=[{k: h.get(k) for k in ("at", "by", "from", "to", "change", "why")} for h in st.get("history") or []])
    return out


def plan_view(data, key, name):
    va = _va()
    p = va._read(os.path.join(va.vdir(data, key), "plans", re.sub(r"[^\w-]", "", name) + ".json"))
    if not p:
        return {"ok": False, "error": "нет чертежа %s" % name}
    cells = p.get("cells") or []
    top = {}
    for x, y, z, code in cells:
        if (x, z) not in top or y > top[(x, z)][0]:
            top[(x, z)] = (y, code)
    side = (p.get("door") or {}).get("side") or "south"
    front = {}
    for x, y, z, code in cells:
        if side in ("south", "north"):
            u, depth = x, (z if side == "south" else -z)
        else:
            u, depth = (-z if side == "east" else z), (x if side == "east" else -x)
        k = (u, y)
        if k not in front or depth > front[k][0]:
            front[k] = (depth, code)
    legend = {}
    for _, _, _, code in cells:
        base = re.sub(r"-(ud|we|ns|north|south|east|west|free|up|down)(-.*)?$", "", code)
        legend.setdefault(base, colour(code))
    import archknowledge
    feedback = next((r for r in reversed(archknowledge.memory(va.vdir(data, key), 100)) if r["plan"] == name), None)
    return {"ok": True, "name": p.get("name"), "title": p.get("title"), "box": p.get("box"), "door": p.get("door"),
            "design": (p.get("designSpec") or {}).get("design"), "knowledge": p.get("knowledge"),
            "designReview": p.get("designReview"), "feedback": feedback, "requirements": p.get("requirements"),
            "bed": p.get("bed"), "masses": p.get("masses"), "materials": p.get("materials"), "rationale": p.get("rationale"),
            "notes": p.get("notes"), "side": side,
            "top": [[x, z, y, code, colour(code)] for (x, z), (y, code) in top.items()],
            "front": [[u, y, code, colour(code)] for (u, y), (_, code) in front.items()],
            "legend": legend, "cells": len(cells)}


def action(data, a):
    va = _va()
    key = _key(a.get("place"))
    op = a.get("op")
    if op == "feedback":
        import archknowledge
        rating = a.get("rating")
        if isinstance(rating, bool) or rating not in (-1, 0, 1):
            return {"ok": False, "error": "оценка: −1, 0 или 1"}
        row = archknowledge.feedback(va.vdir(data, key), a.get("plan"), rating, a.get("note") or "")
        return {"ok": True, "info": "Оценка сохранена: архитектор учтёт её в следующих проектах этой деревни.", "feedback": row}
    if op == "request":
        by = a.get("builder")
        rid = va.request(data, key, a.get("text") or "", by=int(by) if str(by or "").isdigit() else "админ",
                         by_name=va.bot_name(data, by) if str(by or "").isdigit() else "админ",
                         for_=a.get("for") or None, project=int(a["project"]) if str(a.get("project") or "").isdigit() else None,
                         builder=int(by) if str(by or "").isdigit() else None)
        return {"ok": True, "info": "заявка %s в очереди: архитектор возьмёт её в течение минуты (служба)" % rid, "id": rid}
    if op == "relayout":
        # The admin only (the panel): a proposal of a new layout of the whole village; nothing changes until accepted.
        import relayout
        rid = relayout.request(data, key, a.get("text") or "перестроить деревню")
        return {"ok": True, "info": "архитектор готовит перестройку деревни (%s): предложение появится здесь; ничего не "
                                    "меняется, пока вы его не примете" % rid, "id": rid}
    if op == "style-review":
        # 22.11.2026: стиль пересматривает архитектор — the admin asks for a review now
        import stylereview
        if not va.village_on(data, key):
            return {"ok": False, "error": "архитектор этой деревни выключен — включите его, чтобы пересмотреть стиль"}
        if not style_view(data, key)["exists"]:
            return {"ok": False, "error": "у деревни ещё нет стиля — он появится, как только жители осмотрят землю и выберут дерево"}
        if stylereview.open_request(data, key):
            return {"ok": False, "error": "пересмотр стиля уже в очереди — дождитесь его"}
        rid = stylereview.request(data, key, by="админ")
        return {"ok": True, "info": "архитектор пересмотрит стиль деревни (%s) в течение нескольких минут" % rid, "id": rid}
    if op == "accept":
        import relayout
        rec = relayout.accept(data, key, _rid(a.get("id")), int(a.get("stage") or 1))
        return {"ok": True, "info": "этап %d принят: заказов %d, заявок архитектору %d, нужд %d%s" % (
            rec["stage"], len(rec["orders"]), len(rec["requests"]), len(rec["needs"]),
            "; без умения: " + "; ".join(rec["gaps"][:4]) if rec["gaps"] else ""), "stage": rec}
    if op == "cap":
        cap = int(a.get("cap") or 0)
        if not 1 <= cap <= 50:
            return {"ok": False, "error": "предел заявок в сутки: от 1 до 50"}
        va.set_config(data, key, dailyCap=cap)
        return {"ok": True, "info": "архитектор деревни: не больше %d заявок жителей в сутки" % cap}
    if op == "model":
        va.set_model(data, key, a.get("model"))
        return {"ok": True, "info": "архитектор деревни — %s" % a.get("model")}
    if op == "cancel":
        ok = va.cancel(data, key, _rid(a.get("id")), "отменил админ")
        return {"ok": ok, "info": "отменено" if ok else "уже рисуется или готово"}
    if op == "redo":
        rid = va.redo(data, key, _rid(a.get("id")))
        return {"ok": True, "info": "заявка %s снова в очереди: прежний заказ снят, участок свободен" % rid, "id": rid}
    return {"ok": False, "error": "op: request | model | cancel | redo"}
