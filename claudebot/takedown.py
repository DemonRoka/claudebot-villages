"""Снос и перенос построек деревни: житель разбирает постройку целиком — готовую или начатую — по слову старосты (и
игрока-старосты), админа или по своему решению (своя, брошенная, сломанная), а чертёж её убирается отовсюду.

19.11 «Проба», заказ 367: игрок-староста сказал Забаве «снеси дровник», потом «переносим» — она ответила «не умею ломать
блоки». Разбирать умели только брошенные чертежи (halfbuilt.py) и заказ, который сам строитель перечерчивал.

    resolve(data, vid, words, residents)   что сносить: заказ N, имя чертежа, рамка (её номер или имя), вид словом
    allowed(data, vid, bot, target, elder) почему нельзя (None — можно): чья постройка, кто велел
    order(data, vid, bot, name, target, why, elder=None, move=None)   записать работу (claudebots/takedowns.json)
    adopt(ctx, rt)        распорядок исполнителя (routine.finish_huts) берёт её себе: чертёж в свою папку, запись
                          «down-<работа>» с takedown — разбирает halfbuilt.takedown_deed (рамка деревни, перепись того,
                          что стоит, только свои клетки, сундуки и корзины — только пустые: мод не ломает полные);
                          записи о снесённых чертежах у себя забывает
    finished(ctx, rt, job_id)   разобрано: чертёж убран отовсюду (purge); перенос — заказ ждёт нового чертежа у новой точки
    purge(data, job, ...) заказ доски (без плана; снос — «отменено»), рамки, файлы чертежа (в _forgotten), участок
                          разметки архитектора (свободен), заявка архитектора (plan снят), память недостроев, «потом»
                          жителей; генплан строится из этого заново

Работа длинная и переживает перезапуски: запись в takedowns.json и запись в распорядке исполнителя; приказ dig по
чертежу разбора повторяется, пока не разобрано (halfbuilt.DOWN_TRIES).
"""
import json
import os
import re
import threading
import time

import jsonio

_lock = threading.Lock()
STATES = ("queued", "taken", "done", "stuck", "refused")
KEEP = 60                   # finished jobs kept in the file (the history)
ABANDONED = 3 * 86400       # an order not built on this long, its builder gone from the village: anyone may take it down
STALE = 2 * 3600            # a job taken and not worked on this long (or its performer gone): given to whoever orders it again
WORD_FRESH = 1800           # the elder's word: a chat line this recent in the resident's own hearing
TAKE_WORDS = re.compile(r"(снес|снос|снест|разбер|разбир|разобр|убер|убра|слома|ломай|ломать|демонт)", re.I)
MOVE_WORDS = re.compile(r"(перенес|перенос|передвин|передвиг|переставь|переставим|переставит|в друг\w* мест)", re.I)
TO_ALL = re.compile(r"^\s*(жители|все\b|всем\b|деревня|народ)", re.I)
NAME_OK = re.compile(r"^[\w.\-]+$")
CONTAINERS = "chest-|trunk-|crate|storagevessel|stationarybasket|labeledchest"


def path(data):
    return os.path.join(data, "claudebots", "takedowns.json")


def _read(p, default=None):
    return jsonio.read(p, default)


def _write(p, obj):
    jsonio.write(p, obj, indent=1)


def jobs(data):
    d = _read(path(data), {}) or {}
    return d.get("jobs") if isinstance(d.get("jobs"), list) else []


def _change(data, fn):
    with _lock:
        d = _read(path(data), {}) or {}
        rows = d.get("jobs") if isinstance(d.get("jobs"), list) else []
        out = fn(rows)
        done = [j for j in rows if j.get("state") in ("done", "refused")]
        for j in done[:-KEEP]:
            rows.remove(j)
        d["jobs"] = rows
        _write(path(data), d)
        return out


def gone(data):
    """{plan names} taken down (their records forgotten by everyone who still keeps one)."""
    return {j["plan"] for j in jobs(data) if j.get("state") == "done" and j.get("plan")}


def plans_folder(data, bot):
    return os.path.join(data, "claudebots", str(bot), "plans")


# ---- what ----

def _board(data):
    import village
    return village.load(data)


def _projects(b, vid):
    import village
    return (village._place(b, vid) or {}).get("projects") or []


def _boxes(data):
    return (_read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}).get("boxes") or []


def _target_of_project(p):
    return {"project": p["id"], "plan": p.get("plan") or None, "planBot": p.get("planBot") if p.get("planBot") is not None
            else p.get("builder"), "title": p.get("title") or p.get("kind"), "kind": p.get("kind"), "builder": p.get("builder"),
            "for": p.get("for"), "state": p.get("state"), "t": p.get("tstate") or p.get("t")}


def resolve(data, vid, words, residents):
    """The building named in words: «367» / «№367» / «заказ 367», a plan's name, «рамка 12» / a frame's name, or a kind in
    words («дровяник») when the village has one of it. A dict (project, plan, planBot, title, kind, builder, frames) or
    ValueError with what there is."""
    words = [str(w) for w in words if str(w).strip()]
    if not words:
        raise ValueError("что разобрать? номер заказа (`village project list`), имя чертежа (`недострой`) или рамку")
    b = _board(data)
    ps = [p for p in _projects(b, vid) if p.get("kind") not in ("road", "takedown")]
    first = words[0].lower().strip("«»\"'")
    frame_word = first in ("рамка", "рамку", "рамки", "frame", "box")
    num = next((re.sub(r"\D", "", w) for w in (words[1:2] if first in ("заказ", "заказа", "№") or frame_word else words[:1])
                if re.fullmatch(r"[№#]?\d+", w.strip())), None)        # (a whole number: plans' names have digits too)
    if num and not frame_word:
        p = next((p for p in ps if str(p.get("id")) == num), None)
        if p is None:
            raise ValueError("заказа %s нет на доске деревни (список — `village project list`)" % num)
        return _with_frames(data, vid, _target_of_project(p))
    boxes = [x for x in _boxes(data) if str(x.get("village") or "") in (str(vid), str((b.get("villages") and
             next((v.get("name") for v in b["villages"] if str(v.get("id")) == str(vid)), "")) or ""))]
    if frame_word:
        key = " ".join(words[1:]).strip().lower()
        x = next((x for x in boxes if (num and str(x.get("id")) == num) or (key and key in str(x.get("name") or "").lower())), None)
        if x is None:
            raise ValueError("такой рамки деревни нет (рамки — `building list`)")
        if not x.get("plan"):
            raise ValueError("у рамки «%s» нет чертежа — по клеткам её не разобрать; разбирать руками (`dig`)" % x.get("name"))
        words = [x["plan"]]
        first = x["plan"].lower()
    name = words[0].removesuffix(".json")
    if not NAME_OK.match(name) or ".." in name:
        raise ValueError("«%s» — не имя чертежа (буквы, цифры, «-», «_»)" % name)
    p = next((p for p in ps if p.get("plan") == name), None)
    if p is not None:
        return _with_frames(data, vid, _target_of_project(p))
    owner = next((r for r in residents if os.path.exists(os.path.join(plans_folder(data, r), name + ".json"))), None)
    if owner is not None:
        plan = _read(os.path.join(plans_folder(data, owner), name + ".json"), {}) or {}
        cells = [c for c in plan.get("cells") or [] if isinstance(c, list) and len(c) >= 3]
        box = [min(c[0] for c in cells), min(c[2] for c in cells), max(c[0] for c in cells), max(c[2] for c in cells)] if cells else None
        return _with_frames(data, vid, {"project": None, "plan": name, "planBot": owner, "title": plan.get("title") or name,
                                        "kind": plan.get("kind"), "builder": owner, "for": owner, "state": "leftover",
                                        "box": box})
    # a kind in words: the village's one of it
    try:
        import halfbuilt
        kinds = {k for k, ru in halfbuilt.KIND_RU.items() if ru[:5] in " ".join(words).lower()}
    except Exception:      # noqa: BLE001
        kinds = set()
    kinds |= {k for k in ("woodshed",) if re.search(r"дров", " ".join(words).lower())}
    alike = [p for p in ps if p.get("kind") in kinds and p.get("state") != "dropped" and p.get("plan")] if kinds else []
    if len(alike) == 1:
        return _with_frames(data, vid, _target_of_project(alike[0]))
    if alike:
        raise ValueError("таких несколько: %s — назови номер заказа" % "; ".join(
            "№%s «%s»" % (p["id"], p.get("title")) for p in alike[:6]))
    raise ValueError("не нашёл постройку «%s» в деревне: номер заказа — `village project list`, недострои — `недострой`, "
                     "рамки — `building list`" % " ".join(words))


def _with_frames(data, vid, t):
    t["frames"] = [x.get("id") for x in _boxes(data) if t.get("plan") and x.get("plan") == t["plan"] and x.get("id") is not None]
    return t


# ---- who ----

def home_in(data, vid, box, pad=1):
    """The name of a member of the village whose home stands inside box [x1, z1, x2, z2], else None."""
    if not box:
        return None
    try:
        b = _board(data)
    except Exception:      # noqa: BLE001
        return None
    for k, m in (b.get("members") or {}).items():
        h = m.get("home")
        if str(m.get("village")) == str(vid) and isinstance(h, list) and len(h) >= 3 and \
                box[0] - pad <= h[0] <= box[2] + pad and box[1] - pad <= h[-1] <= box[3] + pad:
            return m.get("name") or k
    return None


def _events_path(data, bot):
    for b in (_read(os.path.join(data, "claudebots", "bots.json"), {}) or {}).get("bots") or []:
        if str(b.get("id")) == str(bot) and b.get("events"):
            return os.path.join(data, *b["events"].split("/"))
    return os.path.join(data, "claudebots", str(bot), "events.jsonl")


def elder_word(data, bot, elder, move=None, now=None):
    """The chat line of the elder that asks this resident (by name, to it, or the village/everyone) to take a building down
    or move it, within WORD_FRESH in the resident's own hearing (its events): {from, text, t} — or None."""
    now = time.time() if now is None else now
    p = _events_path(data, bot)
    try:
        with open(p, "rb") as f:
            f.seek(max(0, os.path.getsize(p) - 400000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    me = _name(data, bot).lower()
    words = (TAKE_WORDS, MOVE_WORDS) if move else (TAKE_WORDS,)
    for line in reversed(tail):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "chat" or str(e.get("from") or "").lower() != str(elder).lower():
            continue
        t = float(e.get("t") or 0)
        if now - t > WORD_FRESH:
            break
        text = str(e.get("text") or "")
        to_me = e.get("toBot") or (me and me[:5] in text.lower()) or TO_ALL.search(text)
        if to_me and any(rx.search(text) for rx in words):
            return {"from": e.get("from"), "text": text[:200], "t": round(t)}
    return None


def allowed(data, vid, bot, target, elder=None, admin=False, move=None):
    """None when bot may take it down (or the order is the elder's / the admin's), else why not — plain words."""
    if not target.get("plan"):
        return ("у «%s» нет чертежа: ещё не начата — разбирать нечего; отменить заказ — `village project drop %s`"
                % (target.get("title"), target.get("project")))
    if target.get("state") == "leftover":
        home = home_in(data, vid, target.get("box"))
        if home and not admin:
            # a plan with no order round where someone lives: someone's home — never by a resident's command
            return "«%s» — это дом %s: его не сносят по команде жителя (только админ)" % (target.get("title"), home)
    if admin:
        return None
    if target.get("state") != "leftover" and str(bot) in (str(target.get("builder")), str(target.get("for"))):
        return None                     # its own building: its own decision (an elder named or not)
    if elder:
        try:
            import village
            b = _board(data)
            v = village.elder_of(b, elder, int(bot))
        except Exception:      # noqa: BLE001
            v = None
        if v is None and not _bot_elder(data, vid, elder):
            return "%s — не староста твоей деревни: снос по слову старосты или админа" % elder
        if elder_word(data, bot, elder, move=move) is None:
            return ("староста %s этого не говорил: в твоём чате за полчаса нет его слов тебе (или всем) «снеси»/«разбери»/"
                    "«перенеси» — спроси его сам" % elder)
        return None
    if target.get("state") == "leftover":
        if str(bot) == str(target.get("planBot")):
            return None                 # a plan of its own folder, left: its owner takes it down
        return ("«%s» — чертёж %s, не твой: разобрать его может он сам, по слову старосты (`от=<староста>`) или админ"
                % (target.get("title"), _name(data, target.get("planBot"))))
    mine = str(bot) in (str(target.get("builder")), str(target.get("for")), str(target.get("planBot")))
    if mine:
        return None
    residents = _residents(data, vid)
    if target.get("state") not in ("done",) and target.get("builder") is not None and str(target["builder"]) not in residents \
            and time.time() - float(target.get("t") or 0) > ABANDONED:
        return None                     # begun and left: its builder is not of the village any more
    who = target.get("builder") if target.get("builder") is not None else target.get("for")
    return ("«%s» — не твоя постройка (строил(а) %s): снести можно по слову старосты (`от=<староста>`) или админа; "
            "своё и брошенное — сам" % (target.get("title"), _name(data, who)))


def _bot_elder(data, vid, name):
    try:
        import village
        b = _board(data)
        for k, m in (b.get("members") or {}).items():
            if str(m.get("village")) == str(vid) and village.is_elder(m) and str(m.get("name") or "").lower() == str(name).lower():
                return True
    except Exception:      # noqa: BLE001
        pass
    return False


def _residents(data, vid):
    try:
        b = _board(data)
        return {k for k, m in (b.get("members") or {}).items() if str(k).isdigit() and str(m.get("village")) == str(vid)}
    except Exception:      # noqa: BLE001
        return set()


def _name(data, who):
    try:
        b = _board(data)
        return ((b.get("members") or {}).get(str(who)) or {}).get("name") or str(who)
    except Exception:      # noqa: BLE001
        return str(who)


# ---- the job ----

def order(data, vid, bot, name, target, why, elder=None, move=None, admin=False):
    """The takedown written (one open per plan); (job, words). move: {"near": [x, z], "doorside"} — put up again there."""
    why_not = allowed(data, vid, bot, target, elder=elder, admin=admin, move=move)
    if why_not:
        raise ValueError(why_not)
    word = elder_word(data, bot, elder, move=move) if elder and not admin else None
    residents = _residents(data, vid)
    performer = target.get("builder") if str(target.get("builder")) in residents else bot
    now = time.time()

    def fn(rows):
        old = next((j for j in rows if j.get("plan") == target["plan"] and j.get("state") in ("queued", "taken")), None)
        if old:
            if move and not old.get("move"):
                old["move"] = move
            gone_ = str(old.get("performer")) not in residents
            idle = now - float(old.get("touched") or old.get("taken") or old.get("t") or 0) > STALE
            if gone_ or idle:
                # its performer gone from the village, or nothing done at it for hours: given to this order's performer
                again = performer if (str(performer) in residents and str(performer) != str(old.get("performer"))) else bot
                old.update(state="queued", performer=int(again) if str(again).isdigit() else again, taken=None,
                           reassigned=round(now), reassignedWhy="исполнитель ушёл" if gone_ else "не разбирали %d ч" % (STALE // 3600))
            return old
        n = max([int(j.get("n") or 0) for j in rows] + [0]) + 1
        job = {"n": n, "id": "t%d" % n, "vid": vid, "plan": target["plan"], "planBot": target.get("planBot"),
               "project": target.get("project"), "title": target.get("title"), "kind": target.get("kind"),
               "frames": target.get("frames") or [], "by": bot, "byName": name, "elder": elder, "word": word, "why": why,
               "performer": int(performer) if str(performer).isdigit() else performer, "move": move, "state": "queued",
               "t": round(time.time())}
        rows.append(job)
        return job
    job = _change(data, fn)
    try:
        import village
        village.diary_add(data, int(bot), "«%s»: %s — %s%s" % (target.get("title"), "перенести" if move else "снести",
                                                               why or "решено", " (слово %s)" % elder if elder else ""))
        if target.get("project") is not None:
            village.project_set(data, int(target["project"]), name, takedown=job["id"], note=("переносится к %d,%d" % tuple(
                move["near"])) if move else "сносится: %s" % (why or "решено"))
    except Exception:      # noqa: BLE001
        pass
    try:
        # The performer takes it up now (19.11 «Проба»: the admin's `project move 367` waited half an hour in the queue —
        # Забава, a soul, chose a spear and flint instead of «стройка», and adopt() runs only inside «стройка»). An
        # elder's or the admin's order is theirs to hold, as an elder's goal is; the resident's own — its own occupation.
        import occupation
        kv = {"_by": elder or ("админ" if admin else None)}
        if not kv["_by"]:
            kv.pop("_by")
        occupation.command(data, int(job["performer"]), ["стройка", "120", "%s «%s»" % (
            "перенести" if move else "разобрать", target.get("title") or target["plan"])], kv)
    except Exception:      # noqa: BLE001 — the job stays queued; «стройка» takes it up whenever it runs
        pass
    who = "ты" if str(job["performer"]) == str(bot) else _name(data, job["performer"])
    return job, ("«%s»: %s (работа %s). Разбирает %s — занятием «стройка»: только её блоки, в сумку, потом на склад; "
                 "сундук с вещами не ломается — его сперва опустошить. Чертёж уберётся отовсюду%s." % (
                     target.get("title"), "перенос к %d,%d" % tuple(move["near"]) if move else "снос", job["id"], who,
                     "; потом архитектор нарисует её у новой точки" if move else ""))


def _set(data, jid, **kv):
    def fn(rows):
        j = next((j for j in rows if j.get("id") == jid), None)
        if j is not None:
            j.update(kv)
        return j
    return _change(data, fn)


def adopt(ctx, rt):
    """At the start of the performer's finish_huts: its queued takedowns taken into its routine (a «down-<id>» record that
    halfbuilt.takedown_deed works), records of plans taken down already forgotten."""
    data = ctx.data
    huts = rt.st.setdefault("huts", {})
    dead = gone(data)
    for k in [k for k, r in huts.items() if r.get("plan") in dead and not r.get("job")]:
        huts.pop(k, None)
    rows = {j.get("id"): j for j in jobs(data)}
    for k in [k for k, r in huts.items() if r.get("job") and (rows.get(r["job"]) is None or rows[r["job"]].get("state") != "taken"
                                                               or str(rows[r["job"]].get("performer")) != str(ctx.id))]:
        huts.pop(k, None)               # (given to another, stuck or done: not this one's any more)
    if (rt.st.get("hut") or {}).get("plan") in dead:
        rt.st.pop("hut", None)
    for j in jobs(data):
        if j.get("state") != "queued" or str(j.get("performer")) != str(ctx.id) or str(j.get("vid")) != str(getattr(ctx, "vid", None)):
            continue
        name = j["plan"]
        mine = os.path.join(plans_folder(data, ctx.id), name + ".json")
        if not os.path.exists(mine):
            src = next((p for p in (os.path.join(plans_folder(data, j.get("planBot")), name + ".json"),
                                     _architect_copy(data, j.get("vid"), name)) if p and os.path.exists(p)), None)
            plan = _read(src) if src else None
            if not plan:
                _set(data, j["id"], state="stuck", error="чертежа %s нет — по клеткам не разобрать" % name)
                continue
            _write(mine, plan)
        for k in [k for k, r in huts.items() if r.get("plan") == name or (j.get("project") is not None and k == "p%s" % j["project"])]:
            huts.pop(k, None)
        if (rt.st.get("hut") or {}).get("plan") == name:
            rt.st.pop("hut", None)
        huts["down-%s" % j["id"]] = {"plan": name, "takedown": True, "kind": j.get("kind"), "job": j["id"], "t": round(time.time()),
                                     "title": j.get("title")}
        _set(data, j["id"], state="taken", taken=round(time.time()))


def _architect_copy(data, vid, name):
    try:
        import village_architect as va
        return os.path.join(va.vdir(data, vid), "plans", name + ".json")
    except Exception:      # noqa: BLE001
        return None


def touch(data, jid, every=600):
    """The performer is at it (its dig deed given): a job worked on is not taken from it (STALE)."""
    j = next((j for j in jobs(data) if j.get("id") == jid), None)
    if j is not None and time.time() - float(j.get("touched") or 0) > every:
        _set(data, jid, touched=round(time.time()))


def stuck(ctx, jid, why):
    """The takedown could not be done: the job closed «stuck», its order free again (built on, or ordered anew), the
    orderer and the performer told why in their diaries."""
    j = _set(ctx.data, jid, state="stuck", error=str(why)[:300])
    if not j:
        return
    try:
        import village
        if j.get("project") is not None:
            def free(b, pid=j["project"]):
                for _v, pl in village._places(b):
                    for p in pl.get("projects") or []:
                        if p.get("id") == pid and p.get("takedown") == jid:
                            p.pop("takedown", None)
                            p["note"] = "снос не вышел: %s" % str(why)[:160]
                return None
            village._change(ctx.data, free)
        for who in {str(j.get("by")), str(j.get("performer"))}:
            if who.isdigit():
                village.diary_add(ctx.data, int(who), "«%s» не разобрать: %s" % (j.get("title"), str(why)[:200]))
    except Exception:      # noqa: BLE001
        pass


def finished(ctx, rt, jid):
    """Taken down: the plan purged everywhere; a move — the order waits for its new drawing at the new spot."""
    j = next((j for j in jobs(ctx.data) if j.get("id") == jid), None)
    if j is None:
        return
    purge(ctx.data, j, rt=rt, bot=ctx.id)
    _set(ctx.data, jid, state="done", done=round(time.time()))
    try:
        import village
        village.diary_add(ctx.data, ctx.id, "«%s» %s" % (j.get("title"), "разобран(а) — архитектор нарисует у %d,%d" %
                                                       tuple(j["move"]["near"]) if j.get("move") else "разобран(а), чертёж убран"))
    except Exception:      # noqa: BLE001
        pass


def _names_it(item, name, pid):
    """A «потом» item that names this plan or this order — the exact name, «заказ N» / «№N» / «pN», not a part of another."""
    text = " ".join(str(item.get(k) or "") for k in ("arg", "words", "for", "what"))
    if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(name), text):
        return True
    return pid is not None and bool(re.search(r"(?:заказ\w*\s*№?\s*|№\s*|(?<![\w-])p)%s(?!\d)" % re.escape(str(pid)), text, re.I))


def _forget_file(p):
    if p and os.path.exists(p):
        gone_dir = os.path.join(os.path.dirname(p), "_forgotten")
        os.makedirs(gone_dir, exist_ok=True)
        os.replace(p, os.path.join(gone_dir, os.path.basename(p)))


def purge(data, job, rt=None, bot=None):
    """Every record of the plan taken down: the board's order (its plan, place; dropped — or, for a move, back to its
    drawing at the new spot), the frames, the plan files (to _forgotten), the architect's plot and request, the halfbuilt
    memory, the residents' «потом»."""
    import village
    name, vid, pid = job["plan"], job.get("vid"), job.get("project")
    move = job.get("move")

    def board(b):
        for _v, pl in village._places(b):
            for p in pl.get("projects") or []:
                if (pid is not None and p.get("id") == pid) or p.get("plan") == name:
                    for k in ("plan", "planBot", "at", "materials", "materialsPlan", "upgrades", "redo", "takedown"):
                        p.pop(k, None)
                    if move and p.get("id") == pid:
                        p.pop("size", None)         # (the old drawing's, not anyone's word: drawn to fit the new spot)
                        p.update(state="design", plan="", at=[], near=[int(v) for v in move["near"][:2]],
                                 note="перенос к %d,%d: чертёж заново" % tuple(move["near"][:2]), tstate=round(time.time()))
                        if move.get("doorside"):
                            p["doorside"] = move["doorside"]
                    else:
                        p.update(state="dropped", note="снесено: %s" % (job.get("why") or "решено"), tstate=round(time.time()),
                                 tdone=round(time.time()))
        return None
    village._change(data, board)
    # frames
    try:
        import halfbuilt
        for x in _boxes(data):
            if x.get("plan") == name and x.get("id") is not None:
                halfbuilt.remove_box(data, x["id"])
    except Exception:      # noqa: BLE001
        pass
    # the plan's files: the performer's, the drawer's, the architect's copy
    for who in {str(job.get("planBot")), str(job.get("performer")), str(bot)} - {"None"}:
        for n in (name, name + "-dismantle"):
            _forget_file(os.path.join(plans_folder(data, who), n + ".json"))
    _forget_file(_architect_copy(data, vid, name))
    # the architect's layout and requests
    try:
        import village_architect as va
        lay = va.layout(data, vid)
        changed = False
        for p in lay.get("plots") or []:
            if p.get("plan") == name:
                p.update(state="free", request=None, plan=None)
                changed = True
        if changed:
            va._write(os.path.join(va.vdir(data, vid), "layout.json"), lay)
        for r in va.requests(data, vid):
            if r.get("plan") == name:
                r.update(plan=None, demolished=round(time.time()), demolishedPlan=None)
                va.save_req(data, r)
    except Exception:      # noqa: BLE001
        pass
    # halfbuilt memory and the residents' «потом»
    try:
        import halfbuilt
        import goals
        for r in _residents(data, vid) | {str(bot)} - {"None"}:
            sp = halfbuilt.state_path(data, r)
            s = _read(sp)
            if isinstance(s, dict) and name in (s.get("decided") or {}):
                s["decided"].pop(name, None)
                _write(sp, s)
            lp = goals.path(data, r)
            rows = _read(lp)
            if isinstance(rows, list):
                keep = [x for x in rows if not (isinstance(x, dict) and _names_it(x, name, pid))]
                if len(keep) != len(rows):
                    _write(lp, keep)
    except Exception:      # noqa: BLE001
        pass
    # the performer's own routine records
    if rt is not None:
        huts = rt.st.get("huts") or {}
        for k in [k for k, r in huts.items() if r.get("plan") == name]:
            huts.pop(k, None)
        if (rt.st.get("hut") or {}).get("plan") == name:
            rt.st.pop("hut", None)
        bad = rt.st.setdefault("design-bad", [])
        if name not in bad:
            bad.append(name)                # (never taken up again)
