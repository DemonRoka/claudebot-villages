"""Душа жителя в уголке админа (docs/soul.md, 20.10): что видит администратор в карточке бота («НПС → Боты → Душа») и в
«НПС → Поселения → Община». Всё только читается, пока не нажата кнопка: переключатель души, «снять занятие», «забыть»
воспоминание, убрать игрока из деревни, закрыть просьбу или зов.

    soul_view(data, bot, q="")          -> всё о душе жителя: soul.json, «Я», черты, сейчас, занятие, память, впечатления, ходы
    soul_action(data, a, send=None)     -> {ok, info} или текст ошибки; a["op"]: switch | occstop | forget
    community_view(data, place)         -> община деревни: кто живёт (жители и игроки), основатель и зачем, просьбы, зовы, сход
    community_action(data, a)           -> {ok, info} или текст ошибки; a["op"]: rmplayer | closeask

Сцену здесь не сохраняем: scene.scene_text пишет brain/scene.json — номера вещей для `at=N` того хода, что видела душа;
панель строит ту же сцену словами (scene_now), ничего не записывая, а номера прошлого хода берёт из brain/scene.json.
Память ищется без «вспоминания» (soulmem.recall укрепляет воспоминания — панель их не трогает).
"""
import importlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path

try:
    import jsonio
except ImportError:         # the module is used on its own, claudebot/ is not on sys.path yet
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import jsonio

HERE = Path(__file__).resolve().parent
ADMIN = "админ"
TURNS = 10              # последних ходов души в карточке
LOG_TAIL = 900_000      # байт с конца brain/log.jsonl (там все ходы агента, файл в мегабайты)
MEM_N = 8               # свежих и сильных воспоминаний
FIND_N = 20             # найденных по запросу
GONE_N = 8              # последних забытых
LOG_N = 40              # строк общины в журнале

KIND_WORD = {"place": "место", "person": "человек", "event": "случай", "lesson": "урок", "feeling": "чувство",
             "other": "другое"}
STATUS_WORD = {"running": "идёт", "done": "кончилось", "failed": "не вышло", "stopped": "остановлено"}
NOTICE_WORD = {"creature": "зверь", "fire": "огонь", "trader": "торговец", "placed": "поставили", "broke": "сломали",
               "item": "вещь", "arrive": "пришёл"}
TRIG = re.compile(r"^(\d\d:\d\d(?::\d\d)?)\s+\[([^\]]+)\]\s*(.*)$", re.S)
TASK_TAG = re.compile(r"^(\w+)\s+\S+\s+(ok|done|failed|stopped|error|cancelled)$")


# ---- файлы ----

def _cb(name):
    """Модуль из claudebot/ (как у панели: CLAUDEBOT_DIR, родитель claudebot/admin/ или прежний сосед)."""
    folder = os.environ.get("CLAUDEBOT_DIR") or str(HERE.parent if (HERE.parent / "brains.py").exists()
                                                    else HERE.parent / "claudebot")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module(name)


def _try(name):
    try:
        return _cb(name)
    except Exception:      # noqa: BLE001 — модуля ещё нет в этой ветке: раздел покажется без него
        return None


def _read_json(p, default=None):
    return jsonio.read(p, default, retries=2, pause=0.05)      # (retries: тело или служба как раз заменяет файл)


def _read_text(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _mtime(p):
    try:
        return round(os.path.getmtime(p), 1)
    except OSError:
        return None


def _bot_dir(data, bot):
    return os.path.join(str(data), "claudebots", str(int(bot)))


def _brain(data, bot, name):
    return os.path.join(_bot_dir(data, bot), "brain", name)


def _entry(data, bot):
    doc = _read_json(os.path.join(str(data), "claudebots", "bots.json"), {}) or {}
    for e in (doc.get("bots") if isinstance(doc, dict) else doc) or []:
        if str(e.get("id")) == str(bot):
            return e
    return {}


def _tail_jsonl(p, size=LOG_TAIL):
    return jsonio.tail(p, size=size, kind=dict)


def _cut(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


# ---- душа жителя ----

def soul_state(data, bot):
    """soul.json: включена ли, почему, последний ход, ход идёт, лимит; alive — жива ли душа для распорядка."""
    rec = _read_json(os.path.join(_bot_dir(data, bot), "soul.json"), {}) or {}
    rec = rec if isinstance(rec, dict) else {}
    out = {k: rec.get(k) for k in ("why", "switchedAt", "lastTurn", "turnBusy", "turnAt", "limited", "limitedUntil", "ok")}
    out["on"] = bool(rec.get("on"))
    out["file"] = bool(rec)
    occ = _try("occupation")
    try:
        out["alive"] = bool(occ.soul_alive(str(data), int(bot))) if occ else None
    except Exception:      # noqa: BLE001
        out["alive"] = None
    return out


def self_view(data, bot):
    """«Я» (brain/self.md) — пишет сам житель; когда переписан и сколько прежних версий (self-history.jsonl)."""
    p = _brain(data, bot, "self.md")
    hist = _tail_jsonl(_brain(data, bot, "self-history.jsonl"), 400_000)
    return {"text": _read_text(p), "at": _mtime(p), "versions": len(hist),
            "prevAt": (hist[-1].get("t") if hist else None)}


def traits_view(data, bot):
    """Черты (claudebots/N/traits.json, claudebot/traits.py): словами, с тем, как это во мне и что видят соседи.
    Нет файла — None; нет модуля traits — только то, что в файле."""
    p = os.path.join(_bot_dir(data, bot), "traits.json")
    rec = _read_json(p)
    if not isinstance(rec, dict):
        return None
    female = bool(rec.get("female", _entry(data, bot).get("female")))
    ids = [str(x) for x in rec.get("traits") or []]
    out = {"ids": ids, "age": rec.get("age"), "src": rec.get("src"), "at": rec.get("t") or _mtime(p), "items": [],
           "soulText": "", "othersText": "", "past": [], "good": [], "bad": [], "module": False}
    tr = _try("traits")
    sexed = (lambda s: tr.sexed(s, female)) if tr else (lambda s: re.sub(r"\[([^|\]]*)\|([^\]]*)\]",
                                                                       lambda m: m.group(2 if female else 1), str(s or "")))
    try:
        if tr is None:
            raise LookupError
        for tid in ids:
            t = tr.get(tid)
            if t:
                out["items"].append({"id": t["id"], "word": tr.word(t["id"], female), "tone": t.get("tone"),
                                     "group": t.get("group"), "me": sexed(t.get("me")), "others": sexed(t.get("others")),
                                     "hidden": bool(t.get("hidden"))})
            else:
                out["items"].append({"id": tid, "word": tid})
        out["soulText"] = tr.soul_text(str(data), int(bot), rec)
        out["othersText"] = tr.noticed_by_others(str(data), int(bot), rec)
        out["module"] = True
    except Exception as ex:      # noqa: BLE001 — каталога черт нет: как записано
        out["items"] = [{"id": x, "word": x} for x in ids]
        if not isinstance(ex, LookupError):
            out["error"] = "%s: %s" % (type(ex).__name__, ex)
    bs = rec.get("backstory") or {}
    for kind, word in (("childhood", "детство"), ("adulthood", "взрослая жизнь")):
        b = bs.get(kind) if isinstance(bs, dict) else None
        if isinstance(b, dict):
            out["past"].append({"kind": word, "title": sexed(b.get("title")), "text": sexed(b.get("text"))})
    apt = rec.get("aptitudes") or {}
    if isinstance(apt, dict):
        out["good"] = [str(x) for x in apt.get("good") or []]
        out["bad"] = [str(x) for x in apt.get("bad") or []]
    return out


def scene_now(data, bot):
    """Что житель видит сейчас, словами — как scene.scene_text, но ничего не записывая (номера вещей прошлого хода душа
    держит в brain/scene.json; перепишет их её следующий ход, не панель)."""
    sc = _try("scene")
    if sc is None:
        return ""
    try:
        st = sc.state(str(data), bot)
        me = sc._me(st)
        if not me:
            return "Тела сейчас нет в мире."
        head = ", ".join(x for x in (sc.daytime_words(st), sc.season_words(st), sc.weather_words(st)) if x)
        first = (head[:1].upper() + head[1:] + ".") if head else ""
        where = sc.where_am_i(str(data), bot, st, me)
        text = " ".join(x for x in (first, (where + ".") if where else "") if x)
        seen = sc.things(str(data), bot, st, me)
        lines = [sc._thing_line(t, me) for t in seen[:sc.ITEMS_MAX]]
        if lines:
            text += " Видно: " + "; ".join(lines) + "."
            if len(seen) > len(lines):
                text += " И ещё кое-что поодаль."
        else:
            text += " Ничего заметного вокруг."
        return text.strip()
    except Exception as ex:      # noqa: BLE001
        return "(глаза не отвечают: %s: %s)" % (type(ex).__name__, ex)


def now_view(data, bot):
    """«Сейчас»: сцена словами, тело словами; что душа видела в прошлый ход (номера at=N) и куда смотрел говоривший."""
    out = {"scene": scene_now(data, bot), "feelings": "", "last": None, "look": None}
    fe = _try("feelings")
    if fe is not None:
        try:
            out["feelings"] = fe.feelings_text(str(data), bot)
        except Exception as ex:      # noqa: BLE001
            out["feelings"] = "(тело не отвечает: %s)" % ex
    sc_file = _read_json(_brain(data, bot, "scene.json"), {}) or {}
    if isinstance(sc_file, dict) and sc_file.get("t"):
        out["last"] = {"t": sc_file.get("t"), "items": [{"n": it.get("n"), "label": it.get("label") or it.get("name"),
                                                           "kind": it.get("kind")} for it in sc_file.get("items") or []
                                                          if isinstance(it, dict)]}
    look = sc_file.get("look") if isinstance(sc_file, dict) else None
    if isinstance(look, dict) and look.get("by"):
        words = ""
        sc = _try("scene")
        try:
            words = sc.look_words({"lookEntity": look.get("entity"), "lookBlock": look.get("block"),
                                   "look": look.get("pos")}) if sc else ""
        except Exception:      # noqa: BLE001
            words = ""
        out["look"] = {"by": look.get("by"), "t": look.get("t"), "words": words}
    return out


def occupation_view(data, bot, now=None):
    """Занятие (brain/occupation.json): что, почему, с каких пор, как идёт, чем кончилось."""
    now = time.time() if now is None else now
    occ = _read_json(_brain(data, bot, "occupation.json"), {}) or {}
    if not isinstance(occ, dict) or not occ.get("what"):
        return None
    om = _try("occupation")
    out = {k: occ.get(k) for k in ("what", "arg", "minutes", "why", "started", "until", "result", "ended", "done", "fails", "how")}
    out["status"] = occ.get("status")
    out["statusWord"] = STATUS_WORD.get(occ.get("status"), occ.get("status") or "")
    out["running"] = occ.get("status") == "running"
    out["leftMin"] = max(0, int((float(occ.get("until") or now) - now) // 60)) if out["running"] else None
    det = occ.get("detail") or {}
    plain = lambda x: _cut(re.sub(r";\s*next:.*$", "", str(x or ""), flags=re.S), 200)     # подсказка агенту — не админу
    out["nothing"] = [plain(x) for x in det.get("nothing") or []][-6:]
    out["failed"] = [plain(x) for x in det.get("failed") or []][-6:]
    out["line"], out["words"], out["doing"] = "", "", ""
    if om is not None:
        try:
            out["line"] = om.line(str(data), int(bot), now)
            out["words"] = (om.BY_KEY.get(occ.get("what")) or {}).get("words") or ""
            job = om.routine_job(str(data), int(bot))
            if out["running"] and job.get("occ") == occ.get("started"):
                out["doing"] = job.get("label") or ""
        except Exception:      # noqa: BLE001
            pass
    return out


def _mem_row(sm, m, now, cur_h):
    v = sm.vivid(m, now, cur_h)
    return {"id": m.get("id"), "text": m.get("text"), "kind": m.get("kind"), "kindWord": KIND_WORD.get(m.get("kind"), ""),
            "importance": int(m.get("importance") or 3), "source": m.get("source") or sm.OWN,
            "age": sm.age_word(m, now, cur_h), "t": m.get("t"), "gameDate": m.get("gameDate"), "vivid": round(v, 2),
            "vague": v < sm.VAGUE_AT, "strength": m.get("strength"), "recalls": int(m.get("recalls") or 0),
            "place": m.get("placeName") or ("место запомнено" if m.get("pos") else "")}


def _weight(sm, m, now, cur_h):
    return int(m.get("importance") or 3) * math.sqrt(max(1.0, float(m.get("strength") or 1))) \
        * (0.25 + 0.75 * sm.vivid(m, now, cur_h))


def memories_view(data, bot, q="", now=None):
    """Память (brain/memories.jsonl): свежие, самые сильные, найденные по словам запроса (без укрепления — панель не
    «вспоминает» за жителя), последние забытые."""
    sm = _try("soulmem")
    if sm is None:
        return None
    now = time.time() if now is None else now
    data = str(data)
    _, cur_h = sm.clock(data, bot)
    every = sm.load(data, bot, gone=True)
    live = [m for m in every if not m.get("gone")]
    latest = sorted(live, key=lambda m: -float(m.get("t") or 0))[:MEM_N]
    seen = {m.get("id") for m in latest}
    strong = sorted((m for m in live if m.get("id") not in seen), key=lambda m: -_weight(sm, m, now, cur_h))[:MEM_N]
    out = {"count": len(live), "latest": [_mem_row(sm, m, now, cur_h) for m in latest],
           "strongest": [_mem_row(sm, m, now, cur_h) for m in strong], "q": q or "", "found": None,
           "gone": [{"id": m.get("id"), "text": m.get("text"), "why": m.get("goneWhy") or "", "by": m.get("goneBy") or "",
                     "at": m.get("goneAt")} for m in sorted((m for m in every if m.get("gone")),
                                                            key=lambda m: -float(m.get("goneAt") or 0))[:GONE_N]],
           "goneCount": sum(1 for m in every if m.get("gone"))}
    q = " ".join(str(q or "").split())
    if q:
        low = q.lower().replace("ё", "е")
        exact, _ = sm._context(q)
        rows = []
        for m in live:
            hay = " ".join(str(x) for x in (m.get("text"), m.get("placeName"),
                                            m.get("source") if m.get("source") != sm.OWN else "") if x)
            sub = low in hay.lower().replace("ё", "е")
            ov = sm._overlap(sm.stems(hay), exact, set()) if exact else 0.0
            if sub or ov > 0:
                rows.append((ov + (1.0 if sub else 0.0), m))
        rows.sort(key=lambda r: (-r[0], -float(r[1].get("t") or 0)))
        out["found"] = [_mem_row(sm, m, now, cur_h) for _, m in rows[:FIND_N]]
    return out


def forget(data, bot, mem_id, why="убрал админ", now=None):
    """Админ вычёркивает воспоминание: мягко (gone, как забытое), с пометкой, что это не сам житель (вечером он не
    прочтёт «вычеркнул из памяти» о том, чего не вычёркивал). Воспоминание или None."""
    sm = _cb("soulmem")
    now = time.time() if now is None else now
    data = str(data)
    with sm._locked(data, bot):
        mems = sm.load(data, bot, gone=True)
        for m in mems:
            if str(m.get("id")) == str(mem_id) and not m.get("gone"):
                m.update(gone=True, goneAt=round(now, 1), goneWhy=why, goneBy=ADMIN)
                sm._save(data, bot, mems)
                return m
    return None


def impressions_view(data, bot):
    """Что житель заметил по дороге за игровой день (brain/impressions.json, scene.py) и сколько ждёт его хода."""
    rec = _read_json(_brain(data, bot, "impressions.json"), {}) or {}
    if isinstance(rec, list):
        rec = {"today": rec}
    today = [{"t": x.get("t"), "text": x.get("text")} for x in rec.get("today") or []
             if isinstance(x, dict) and x.get("text")]
    old = False
    sc = _try("scene")
    if rec.get("day") and sc is not None:
        try:
            old = rec["day"] != sc.day_key(sc.state(str(data), bot))
        except Exception:      # noqa: BLE001
            old = False
    return {"day": rec.get("day"), "today": today[-40:], "pending": len(rec.get("pending") or []), "old": old}


def _ru(code, kind):
    """Код игры русским словом (scene.ru_name), без него — сам код без домена."""
    code = str(code or "").split(":")[-1]
    sc = _try("scene")
    try:
        return sc.ru_name(code, kind) if sc and code else code
    except Exception:      # noqa: BLE001
        return code


def _json_words(text):
    try:
        v = json.loads(text)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def trigger_words(s):
    """Строка того, что разбудило ход («16:05:38 [notice] {…}»), словами: {at, tag, text}."""
    m = TRIG.match(str(s or "").strip())
    if not m:
        return {"at": "", "tag": "событие", "text": _cut(s, 220)}
    at, tag, text = m.group(1)[:5], m.group(2).strip(), m.group(3)
    word = tag
    if tag.startswith("chat"):
        word = "обратились" if re.search(r"names you|to you|in my tab|\bwhisper", tag) else "разговор рядом"
        text = re.sub(r"\s*\(at -?[\d.]+ -?[\d.]+ -?[\d.]+, [\d.]+ m from bot\)", "", text)
    elif tag == "bot says" or tag.startswith("bot says aloud"):      # (aloud: «…, heard by X» / «NOBODY heard it», 17.11)
        word = "свои слова"
    elif tag.startswith("bot tells"):
        word = "свои слова"
        mm = re.match(r"bot tells (.+?) in the tab", tag)
        text = ("→ %s: %s" % (mm.group(1), text)) if mm else text
    elif tag == "bot":
        word = "тело"
        j = _json_words(text)
        if j:
            text = str(j.get("msg") or j.get("text") or text)
    elif tag == "notice":
        word = "заметил"
        j = _json_words(text)
        if j:
            what = NOTICE_WORD.get(j.get("what"), j.get("what") or "")
            name = j.get("name") or _ru(j.get("code"), "entity" if j.get("what") == "creature" else "block")
            d = j.get("d")
            text = "%s%s%s" % (what, ": " + name if name else "",
                               " (в %d м)" % round(d) if isinstance(d, (int, float)) else "")
    elif tag == "часы":
        mm = re.match(r"^\[([^\]]+)\]", text.strip())
        word = mm.group(1) if mm else "время"
    elif tag in ("занятие", "распорядок", "память", "вечер", "утро"):
        word = tag
    else:
        mm = TASK_TAG.match(tag)
        if mm:
            word = "итог приказа"
            text = "%s: %s%s" % (mm.group(1), "сделано" if mm.group(2) in ("ok", "done") else "не вышло"
                                 if mm.group(2) in ("failed", "error") else "остановлено", (" — " + text) if text else "")
        else:
            word = _cut(tag, 30)
    return {"at": at, "tag": word, "text": _cut(text, 220)}


def turns_view(data, bot, since=None, n=TURNS):
    """Последние ходы души (brain/log.jsonl, soul: true): когда, что разбудило, что вышло; сжатия памяти с тех пор, как
    душа включена."""
    out = []
    for e in _tail_jsonl(_brain(data, bot, "log.jsonl")):
        t = float(e.get("t") or 0)
        if e.get("soul"):
            trig = [trigger_words(x) for x in (e.get("trigger") or [])[-8:]]
            tags = list(dict.fromkeys(x["tag"] for x in trig))
            out.append({"t": t, "kind": "turn", "woke": tags, "triggers": trig, "result": _cut(e.get("result"), 700),
                        "ok": bool(e.get("ok")), "error": _cut(e.get("error"), 300) if e.get("error") else "",
                        "sec": e.get("sec"), "steps": e.get("steps"), "events": e.get("events")})
        elif e.get("memory") == "squeeze" and since and t >= float(since):
            out.append({"t": t, "kind": "squeeze", "woke": ["память переполнена"], "triggers": [],
                        "result": _cut(e.get("result"), 300), "ok": bool(e.get("ok")), "error": "", "sec": e.get("sec")})
    out.sort(key=lambda r: -r["t"])
    return out[:n]


def soul_view(data, bot, q="", now=None):
    """Всё о душе жителя для вкладки «Душа»."""
    now = time.time() if now is None else now
    try:
        bot = int(bot)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bot="}
    e = _entry(data, bot)
    s = soul_state(data, bot)
    out = {"ok": True, "bot": bot, "name": e.get("name") or str(bot), "female": bool(e.get("female")),
           "brain": e.get("brain"), "now": round(now, 1), "soul": s}
    parts = [("self", lambda: self_view(data, bot)), ("traits", lambda: traits_view(data, bot)),
             ("occupation", lambda: occupation_view(data, bot, now)),
             ("memories", lambda: memories_view(data, bot, q, now)),
             ("impressions", lambda: impressions_view(data, bot)),
             ("turns", lambda: turns_view(data, bot, s.get("switchedAt") if s.get("on") else None))]
    if s["on"]:
        parts.insert(2, ("sees", lambda: now_view(data, bot)))
    for key, fn in parts:
        try:
            out[key] = fn()
        except Exception as ex:      # noqa: BLE001 — один раздел не прочёлся: остальные видны
            out[key] = None
            out.setdefault("errors", {})[key] = "%s: %s" % (type(ex).__name__, ex)
    return out


def soul_action(data, a, send=None):
    """Кнопки «Души»: switch {on} — включить/выключить душу; occstop — снять занятие (тело свободно; в следующий ход житель
    увидит, что его снял админ); forget {id} — забыть воспоминание. send(order) — приказ телу (остановить дело занятия)."""
    try:
        bot = int(a.get("bot"))
    except (TypeError, ValueError):
        return "Не указан бот"
    data = str(data)
    op = a.get("op")
    name = _entry(data, bot).get("name") or str(bot)
    if op == "switch":
        on = bool(a.get("on"))
        _cb("soul").switch(data, bot, on, why=("включил админ в панели" if on else "выключил админ в панели"))
        return {"ok": True, "info": ("%s: душа включена — живёт сам, своими решениями" if on else
                                     "%s: душа выключена — тело снова по распорядку роли") % name}
    if op == "occstop":
        old, jid = _cb("occupation").stop(data, bot, "снял админ")
        if not old:
            return "Занятия нет — снимать нечего"
        if jid and send:
            try:
                send({"do": "stop", "target": jid})
            except Exception:      # noqa: BLE001 — дело кончится само
                pass
        return {"ok": True, "info": "%s: занятие «%s» снято — тело свободно" % (name, old.get("what"))}
    if op == "forget":
        m = forget(data, bot, a.get("id"))
        if not m:
            return "Такого воспоминания уже нет"
        return {"ok": True, "info": "%s забыл(а): %s" % (name, _cut(m.get("text"), 80))}
    return "Неизвестное действие"


# ---- община деревни ----

def _soul_on(data, key):
    if not str(key).isdigit():
        return None
    rec = _read_json(os.path.join(str(data), "claudebots", str(key), "soul.json"), {}) or {}
    return bool(isinstance(rec, dict) and rec.get("on"))


def _opinions(v, b, c, names):
    rows = []
    for k, o in (c.get("opinions") or {}).items():
        rows.append({"key": k, "name": o.get("name") or v.member_name(b, k, names), "stand": o.get("stand"),
                     "why": o.get("why") or "", "t": o.get("t"), "writ": o.get("writ")})
    rows.sort(key=lambda r: float(r.get("t") or 0))
    return rows


def community_view(data, place):
    """Община деревни place (номер): кто живёт — жители и игроки, со словами «кем себя считает» и домом; основатель и зачем; просьбы и зовы;
    сход — открытые вопросы с мнениями и кто молчит, решённые с итогом, снятые; кто ушёл; журнал общины. place None или
    "base" — база игрока (не община): список деревень."""
    v = _cb("village")
    data = str(data)
    b = v.load(data)
    names = v.bot_names(data)
    try:
        vid = None if place in (None, "", "base", "null") else int(place)
    except (TypeError, ValueError):
        return {"ok": False, "error": "place="}
    vil = v.village_of(b, vid)
    villages = [{"id": o["id"], "name": o["name"], "people": len(v.people(b, o["id"])),
                 "players": len(v.players(b, o["id"])), "requests": len(v.open_requests(o)),
                 "councils": len(v.open_councils(o))} for o in b["villages"]]
    if not vil:
        return {"ok": True, "kind": "base", "id": None, "villages": villages}
    ppl = v.people(b, vid)
    members = []
    for k, m in sorted(ppl.items(), key=lambda kv: (v.is_player(kv[0]), kv[0].zfill(4))):
        members.append({"key": k, "name": v.member_name(b, k, names), "player": v.is_player(k),
                        "elder": v.is_elder(m), "calling": v.calling(m),
                        "home": bool(m.get("home")), "bed": bool(m.get("bed")),
                        "joined": m.get("joined"), "joinWhy": m.get("joinWhy") or "", "joinBy": m.get("joinBy") or "",
                        "soul": _soul_on(data, k), "doing": m.get("doing") or ""})
    left = [{"key": k, "name": v.member_name(b, k, names), "player": v.is_player(k), "t": (m.get("left") or {}).get("t"),
             "why": (m.get("left") or {}).get("why") or "", "by": (m.get("left") or {}).get("by") or ""}
            for k, m in b["members"].items() if isinstance(m.get("left"), dict) and m["left"].get("village") == vid
            and k not in ppl]
    left.sort(key=lambda r: -float(r.get("t") or 0))
    every = vil.get("councils") or []
    councils = []
    for c in v.open_councils(vil):
        ops = _opinions(v, b, c, names)
        said = {o["key"] for o in ops}
        councils.append({"n": c.get("n"), "topic": c.get("topic"), "by": c.get("by"), "t": c.get("t"),
                         "opinions": ops, "count": v.council_count(c),
                         "silent": [v.member_name(b, k, names) for k in ppl if k not in said]})
    decided = [{"n": c.get("n"), "topic": c.get("topic"), "by": c.get("by"), "t": c.get("t"), "outcome": c.get("outcome"),
                "decidedBy": c.get("decidedBy"), "decided": c.get("decided"), "count": v.council_count(c),
                "opinions": _opinions(v, b, c, names)} for c in every if c.get("decided")]
    dropped = [{"n": c.get("n"), "topic": c.get("topic"), "by": c.get("by"), "dropped": c.get("dropped"),
                "why": c.get("dropWhy") or "", "droppedBy": c.get("droppedBy")} for c in every if c.get("dropped")]
    decided.sort(key=lambda c: -float(c.get("decided") or 0))
    dropped.sort(key=lambda c: -float(c.get("dropped") or 0))
    purpose = vil.get("purpose") or {}
    try:
        ptext = v.purpose_text(purpose) if purpose else ""
    except Exception:      # noqa: BLE001
        ptext = ""
    log = [{"t": e.get("t"), "name": e.get("name"), "text": e.get("text"), "bot": e.get("bot")}
           for e in b["log"] if e.get("kind") == "community" and e.get("place") == vid][-LOG_N:]
    halfbuilt = []
    hb = _try("halfbuilt")                  # недострои: начатое и брошенное, что решил хозяин чертежа (halfbuilt.py)
    if hb is not None:
        try:
            bots = [int(k) for k in ppl if str(k).isdigit()]
            for i in hb.village_items(data, bots, {b: names.get(b) or names.get(str(b)) or str(b) for b in bots}):
                halfbuilt.append({"name": i.get("name"), "who": i.get("who"), "kind": hb.KIND_RU.get(i.get("kind"), i.get("kind") or ""),
                                  "at": i.get("at"), "laid": i.get("laid"), "cells": i.get("cells"),
                                  "verdict": hb.VERDICT_RU.get(i.get("verdict"), i.get("verdict")), "why": i.get("why") or "",
                                  "t": i.get("t"), "gone": i.get("gone")})
        except Exception:      # noqa: BLE001
            pass
    clayforms = []
    cf = _try("clayforms")                  # начатые заготовки из глины, брошенные на земле: тело доделывает (clayforms.py, 16.11)
    if cf is not None:
        try:
            bots = [int(k) for k in ppl if str(k).isdigit()]
            for i in cf.village_items(data, bots, {b: names.get(b) or names.get(str(b)) or str(b) for b in bots}):
                clayforms.append({"what": cf.thing_ru(i.get("code")), "code": i.get("code"), "at": i.get("at"),
                                  "who": i.get("who"), "own": bool(i.get("own")), "why": i.get("why") or "",
                                  "clay": i.get("clay"), "fail": i.get("fail") or "", "tries": i.get("tries") or 0,
                                  "t": i.get("t")})
        except Exception:      # noqa: BLE001
            pass
    running = []                            # что идёт само: печи, ямы, горны деревни (works.json мода) и отложенные цели (parked.py)
    wk, pk = _try("works"), _try("parked")
    if wk is not None:
        try:
            mates = {str(k) for k in ppl}
            for r in wk.rows(data):
                if str(r.get("bot")) in mates:
                    running.append({"kind": wk.KIND_RU.get(r.get("kind"), r.get("kind")), "pos": r.get("pos"),
                                    "who": r.get("name") or names.get(str(r.get("bot"))) or str(r.get("bot")),
                                    "state": r.get("state"), "what": r.get("what") or "", "lit": r.get("lit"),
                                    "until": r.get("until"), "t": r.get("t"), "line": wk.line(r)})
        except Exception:      # noqa: BLE001
            pass
    parked_goals = []
    if pk is not None:
        try:
            for k in ppl:
                if not str(k).isdigit():
                    continue
                for g in pk.rows(data, k):
                    w = (g.get("works") or [None])[0]
                    parked_goals.append({"who": names.get(str(k)) or names.get(int(k)) or str(k), "goal": pk.goal_words(g),
                                         "at": g.get("parkedAt"), "work": pk._where(w) if w else "",
                                         "ready": bool(w) and pk.state(data, k, w) == "done"})
        except Exception:      # noqa: BLE001
            pass
    return {"ok": True, "kind": "village", "id": vid, "name": vil["name"], "center": vil.get("center"), "halfbuilt": halfbuilt,
            "clayforms": clayforms,
            "running": running, "parked": parked_goals,
            "purpose": ptext or (purpose.get("text") if isinstance(purpose, dict) else "") or "",
            "founded": vil.get("founded"), "members": members, "left": left[:10],
            "fallen": v.fallen(b, vid) if hasattr(v, "fallen") else [],     # погибли насовсем (пермасмерть, 21.11)
            "elders": v.player_elders(b, vid),
            "governance": _governance_card(data, b, vid, v),
            "requests": [dict(r, whoName=r.get("name") or v.member_name(b, r.get("who"), names))
                         for r in v.open_requests(vil)],
            "invites": [dict(r, whoName=r.get("name") or v.member_name(b, r.get("who"), names))
                        for r in v.open_invites(vil)],
            "councils": councils, "decided": decided[:10], "dropped": dropped[:5], "log": log, "villages": villages}


def _governance_card(data, b, vid, v):
    """Правление деревни для «Общины» (village.governance, 17.11): режим, кто назначил, кто голова (игрок-староста или житель
    в роли «староста» с его моделью агента) и кого из жителей можно сделать головой."""
    mode, explicit = v.governance(b, vid)
    vil = v.village_of(b, vid) or {}
    g = vil.get("governance") or {}
    doc = jsonio.read(os.path.join(str(data), "claudebots", "bots.json"), {}, kind=dict)
    try:
        models = {str(e.get("id")): e.get("model") or "haiku" for e in doc.get("bots") or []}
    except TypeError:
        models = {}
    return {"mode": mode, "label": v.GOVERNANCE[mode], "explicit": explicit, "by": g.get("by"), "council": g.get("council"),
            "why": g.get("why") or "", "modes": v.GOVERNANCE,
            "heads": [dict(h, model=models.get(h["key"])) if h["kind"] == "bot" else dict(h) for h in v.head_of(b, vid)]}


def remove_player(data, key, why=""):
    """Админ убирает игрока из его деревни: игрок больше не член (в записи — когда и почему ушёл, «убрал админ»), его
    зовы туда сняты; строка в журнал общины. None или текст ошибки."""
    v = _cb("village")
    key = str(key or "")
    why = " ".join(str(why or "").split())

    def fn(b):
        m = b["members"].get(key)
        if not v.is_player(key) or not m:
            return "Такого игрока среди членов нет"
        vil = v.home_village(b, key)
        if not vil:
            return "Игрок и так не живёт ни в какой деревне"
        name = m.get("name") or key[len(v.PLAYER):]
        m.pop("village", None)
        m.pop("plot", None)
        m["left"] = {"village": vil["id"], "name": vil["name"], "t": round(time.time()), "why": why or "убрал админ",
                     "by": ADMIN}
        if vil.get("invites"):
            vil["invites"] = [r for r in vil["invites"] if r.get("who") != key]
        v._clog(b, None, ADMIN, "админ убрал игрока %s из деревни «%s»%s" % (name, vil["name"], ": " + why if why else ""),
                vil["id"], for_=key)
        return None
    return v._change(str(data), fn)


def close_ask(data, place, n, kind="request", why=""):
    """Админ закрывает просьбу вступить (kind request) или зов (invite) №n в деревне place. None или текст ошибки."""
    v = _cb("village")
    field = "invites" if kind == "invite" else "requests"
    why = " ".join(str(why or "").split())

    def fn(b):
        vil = v.village_of(b, place)
        if not vil:
            return "Нет такой деревни"
        lst = vil.get(field) or []
        r = next((r for r in lst if str(r.get("n")) == str(n)), None)
        if not r:
            return "Такой просьбы уже нет" if field == "requests" else "Такого зова уже нет"
        lst.remove(r)
        who = r.get("name") or str(r.get("who"))
        text = ("админ закрыл просьбу №%s: %s просил(ась) жить в «%s»" if field == "requests"
                else "админ снял зов №%s: %s звали жить в «%s»") % (r.get("n"), who, vil["name"])
        v._clog(b, None, ADMIN, text + (": " + why if why else ""), vil["id"], for_=r.get("who"))
        return None
    return v._change(str(data), fn)


def community_action(data, a):
    """Кнопки «Общины»: rmplayer {key} — убрать игрока из деревни; closeask {place, n, kind} — закрыть просьбу или зов."""
    op = a.get("op")
    if op == "rmplayer":
        err = remove_player(data, a.get("key"), a.get("why") or "")
        name = str(a.get("key") or "")[2:]
        return err or {"ok": True, "info": "%s больше не член деревни" % name}
    if op == "closeask":
        try:
            place = int(a.get("place"))
        except (TypeError, ValueError):
            return "Не указана деревня"
        kind = "invite" if a.get("kind") == "invite" else "request"
        err = close_ask(data, place, a.get("n"), kind, a.get("why") or "")
        return err or {"ok": True, "info": "Просьба закрыта" if kind == "request" else "Зов снят"}
    if op == "governance":
        # 17.11, решение 6: «староста ведёт» / «каждый сам» — set by the admin; the residents may choose it at a gathering
        try:
            place = int(a.get("place"))
        except (TypeError, ValueError):
            return "Не указана деревня"
        state, text = _cb("village").set_governance(str(data), place, str(a.get("mode") or ""), by=ADMIN, why=a.get("why") or "")
        return {"ok": True, "info": text} if state == "ok" else text
    if op in ("elder", "unelder"):
        # 10.11: «как админу настройки, что позволят поместить игрока в роль старосты деревни» — village.py
        # set_player_elder: the player becomes a member and the elder; the residents take their word as the village's.
        try:
            place = int(a.get("place"))
        except (TypeError, ValueError):
            return "Не указана деревня"
        state, text = _cb("village").set_player_elder(str(data), place, a.get("player") or "", on=op == "elder", by=ADMIN)
        return {"ok": True, "info": text} if state == "ok" else text
    return "Неизвестное действие"
