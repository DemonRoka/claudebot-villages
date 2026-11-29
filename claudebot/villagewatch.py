"""The elder's eyes on its people, by code and without a model (23.10, the lab village «к железу»: the Sonnet elder learned
what each one did, carried and how hungry they were only by asking — costly turns — or from the overseer's «Дозор»;
Милава went scouting 300 m off with an empty belly and no food and starved at a cliff, nobody knew).

people_lines(data, me)       the verb `люди` (handles_village.py): each resident of my village in words — where from me,
                             what it does now and how long idle, how fed, its tools and what it carries; from its
                             state.json, occupation.json and its last orders (brain/actions.jsonl).
travel_hunger(state, far)    why a long way should not begin now («сытости 12 %, еды с собой нет — сначала поешь…»), or
                             None: a scouting or a trek (occupation.py), a far travel (macros.s_travel).
hunger_check(data, bot, body)  every look of a soul's body (occupation.soul_tick): starving — the elders of its village
                             hear «X голодает» (social.tell — it wakes them), at most once in ALARM_EVERY while it lasts.
"""
import items
import json
import jsonio
import math
import os
import re
import time

import lifetree  # noqa: E402 — the thresholds are the survival tree's, in one place

TRAVEL_HUNGRY = lifetree.SAT_TRAVEL     # satiety share under which a long way without food does not begin
TRIP_STARVING = lifetree.SAT_STARVING   # … on the way: the scouting or the trek turns back
ALARM_AT, ALARM_OFF = lifetree.SAT_ALARM, lifetree.SAT_ALARM_OFF   # the elder hears «голодает»; again after eating
ALARM_EVERY = 1800
DYING_AT, DYING_EVERY = lifetree.SAT_DYING, 300     # satiety about gone: «умирает с голоду», again this often
FOOD_NEAR = 64              # a neighbour with food this near: the hungry one and that neighbour hear of each other
IDLE_FROM = 5 * 60          # a body without a task or an occupation this long: «без дела»
STATE_STALE = 120
ENDED_SHOWN = 30 * 60       # an occupation over this lately: how it ended stands in «люди» (e64)
TOOLS = items.tool_rx(items.tools("spear", "bow", "sling", "fishingpole", "firestarter", *items.CARRIERS, without=("wrench",)), "")
CLOTHES = re.compile(r"^(clothes-|armor-)")
WORDS = ("say", "tell", "я", "запомнить", "забыть", "вспомнить", "память", "мнение", "help", "где", "план", "деревня",
         "сход", "люди", "смотритель", "status", "bag", "занятие", "дневник", "note", "todo", "need")


def _read(p):
    return jsonio.read(p, {})


def _bots(data):
    return [b for b in (_read(os.path.join(data, "claudebots", "bots.json")).get("bots") or []) if not b.get("removing")]


def _state_path(data, b):
    rel = b.get("state") or "claudebots/%s/state.json" % b["id"]
    return os.path.join(data, *rel.split("/"))


def _g(fem, he, she):
    return she if fem else he


def _food_rx():
    import routine
    return routine.FOOD


RAW_RX = re.compile(r"^(redmeat|bushmeat|poultry)-raw|^fishraw-|^(cattail|tule|papyrus)root$")


def codes(body):
    """(code, count) of what the body holds: its bag, its hands, its gear."""
    out = []
    for s in (body or {}).get("bag") or []:
        if isinstance(s, dict) and s.get("code"):
            out.append((str(s["code"]), int(s.get("n") or 1)))
    for h in ((body or {}).get("hands") or {}).values():
        if isinstance(h, dict) and h.get("code"):
            out.append((str(h["code"]), int(h.get("n") or 1)))
        elif isinstance(h, str) and h:
            out.append((h, 1))
    for g in (body or {}).get("gear") or []:
        if isinstance(g, str):
            out.append((g, 1))
        elif isinstance(g, dict) and g.get("code"):
            out.append((str(g["code"]), 1))
    return [(re.sub(r"^game:", "", re.sub(r"\s*\(.*$", "", c)), n) for c, n in out]


def food_count(body):
    """(ready food, raw that a fire makes food) in the body's bag and hands."""
    rx = _food_rx()
    ready = sum(n for c, n in codes(body) if rx.search(c))
    raw = sum(n for c, n in codes(body) if RAW_RX.search(c))
    return ready, raw


def sat_share(body):
    sat, top = (body or {}).get("sat"), (body or {}).get("satMax")
    if sat is None or not top:
        return None
    return max(0.0, float(sat) / float(top))


def sat_words(frac, fem=False):
    if frac is None:
        return "сытость неизвестна"
    pct = int(round(frac * 100))
    if frac >= 0.6:
        w = _g(fem, "сыт", "сыта")
    elif frac >= 0.35:
        w = _g(fem, "проголодался", "проголодалась")
    elif frac >= 0.15:
        w = _g(fem, "голоден", "голодна")
    else:
        w = "на исходе от голода"
    return "%s (%d %%)" % (w, pct)


def travel_hunger(body, what="в путь"):
    """Why a long way should not begin with this belly (words), or None: under TRAVEL_HUNGRY with nothing to eat on it."""
    frac = sat_share(body)
    if frac is None or frac >= TRAVEL_HUNGRY:
        return None
    ready, raw = food_count(body)
    if ready or raw:
        return None
    return ("сытости %d %%, а еды с собой нет — сначала поешь или возьми еду (склад, getfood; сырое мясо — жарить), "
            "потом %s: в дороге еды может не найтись" % (int(round(frac * 100)), what))


# ---- `люди` ----

def _ago_min(secs):
    m = int(max(0, secs) // 60)
    if m < 60:
        return "%d мин" % m
    return "%d ч %d мин" % (m // 60, m % 60)


def _last_order(data, bid):
    """(the last order to its body — not words, not a question —, when) from its own journal."""
    p = os.path.join(data, "claudebots", str(bid), "brain", "actions.jsonl")
    for line in reversed(jsonio.tail_lines(p, size=30000)):
        try:
            a = json.loads(line)
        except ValueError:
            continue
        cmd = str(a.get("cmd") or "").strip()
        if cmd and cmd.split()[0].lower() not in WORDS:
            return cmd[:60], float(a.get("t") or 0)
    return None, None


# The body's progress on its way, in words (23.11 «Проба» e268: Марфа read Василиса's «round, not through a corner the body
# does not get past to 48326 113 60…» in `люди` as «пешком пути нет: стена или обрыв» — the way was open, Василиса walked
# 750 m west; Марфа stayed, and the plan «к соснам вместе» stayed words).
WALK_WORDS = (
    (re.compile(r"^round, not through a corner"), "идёт в обход угла"),
    (re.compile(r"a way on foot I found myself"), "идёт пешком своей дорогой"),
    (re.compile(r"^going through the (\S+)"), "проходит через дверь или калитку"),
    (re.compile(r"^following (\S+)"), "идёт следом за \\1"),
    (re.compile(r"^step (\d+) of (\d+): goto"), "в пути (перегон \\1 из \\2)"),
    (re.compile(r"^(?:walking|goto|on the way)"), "в пути"),
    (re.compile(r"^arrived"), "дошёл до места"),
)


def _task_words(task):
    """The mod's «follow a450843868: following Мирослав» as «идёт следом за Мирослав»; its way's progress in words."""
    t = re.sub(r"^\S+\s+[a-z]?\d{6,}:\s*", "", str(task or "")).strip()       # (a450…, v983…, r1792…)
    t = t.split(";")[0].strip()                 # (not its bag and hands after «;»)
    label, _, rest = t.partition(": ") if re.match(r"^[а-яё]", t, re.I) else ("", "", t)
    for rx, words in WALK_WORDS:
        m = rx.search(rest)
        if m:
            t = (label + ": " if label else "") + m.expand(words)
            break
    return t[:70]


def _occupation(data, bid, now):
    occ = _read(os.path.join(data, "claudebots", str(bid), "brain", "occupation.json"))
    what = "%s%s" % (occ.get("what"), " " + occ["arg"] if occ.get("arg") else "")
    if occ.get("status") == "running":
        left = max(0, int((float(occ.get("until") or now) - now) // 60))
        return "занятие «%s» (ещё %d мин)" % (what, left), None
    ended = float(occ.get("ended") or 0) or None
    if ended and now - ended < ENDED_SHOWN and occ.get("what"):
        # how it ended, in its own words: a neighbour asked «почему не работают» answers by this, not «работают все»
        # (13.11 «Проба» e64: Марфа's «огород» had failed; Лука told the elder all were at work)
        how = {"failed": "не вышло", "stopped": "остановлено", "done": "кончилось"}.get(occ.get("status"), occ.get("status"))
        res = " ".join(str(occ.get("result") or "").split())[:140]
        return "занятие «%s» %s %s назад%s" % (what, how, _ago_min(now - ended), ": " + res if res else ""), ended
    return "", ended


def person_line(data, b, here, now=None, scene=None, ws=None):
    """One resident in words for its elder (or a neighbour)."""
    now = time.time() if now is None else now
    st = _read(_state_path(data, b))
    body = st.get("bot") or {}
    fem = bool(b.get("female"))
    name = b.get("name") or str(b["id"])
    if not body:
        return "%s — не в мире" % name
    if body.get("alive") is False:
        return "%s — %s" % (name, _g(fem, "МЁРТВ (ждёт возрождения)", "МЕРТВА (ждёт возрождения)"))
    bits = []
    pos = body.get("pos")
    if scene and here and isinstance(pos, list):
        bits.append(scene.where_words(here, pos) or "рядом")
    if now - float(st.get("ts") or 0) > STATE_STALE:
        bits.append("давно не слышно (%s)" % _ago_min(now - float(st.get("ts") or 0)))
    occ, occ_end = _occupation(data, b["id"], now)
    task = _task_words(body.get("task"))
    cmd, cmd_t = _last_order(data, b["id"])
    if occ and occ_end:                     # an occupation over lately: how it ended, then what the body does now
        bits.append(occ)
        occ = ""
    if occ:
        bits.append(occ + ("; сейчас: " + task if task else ""))
    elif task:
        bits.append("делает: " + task)
    else:
        since = max([t for t in (cmd_t, occ_end) if t] or [0])
        idle = now - since if since else None
        bits.append("без дела %s" % _ago_min(idle) if idle is not None and idle >= IDLE_FROM else
                    _g(fem, "свободен", "свободна") + " (дело кончилось только что)")
    if cmd:
        bits.append("последний приказ «%s» %s назад" % (cmd, _ago_min(now - cmd_t)))
    bits.append(sat_words(sat_share(body), fem))
    hp, hmax = body.get("hp"), body.get("hpMax")
    if hp is not None and hmax and float(hp) < 0.5 * float(hmax):
        bits.append("ранен(а): здоровья %d из %d" % (round(float(hp)), round(float(hmax))))
    # What another's bag holds is out of sight (the owner's decision 23.11): its hands and what it wears are seen.
    held = codes(dict(body, bag=[], packs=[]))
    ru = scene.ru_name if scene else (lambda c, k=None: c)
    tools = sorted({ru(c, "item") for c, _ in held if TOOLS.search(c)})
    carry = {}
    for c, n in held:
        if TOOLS.search(c) or CLOTHES.search(c):
            continue
        carry[c] = carry.get(c, 0) + n
    shown = tools + ["%s ×%d" % (ru(c, "item"), n) for c, n in sorted(carry.items(), key=lambda kv: -kv[1])[:4]]
    if shown:
        bits.append("в руках: " + ", ".join(shown))
    for w in [w for w in (ws or []) if str(w.get("bot")) == str(b["id"])]:
        bits.append(work_words(w, b["id"]))
    return "%s — %s" % (name, "; ".join(bits))


def people_lines(data, me, name=None, now=None):
    """The verb `люди [имя]`: the residents of my village in words, one line each (players: only who is in the game)."""
    import village
    try:
        import scene
    except Exception:      # noqa: BLE001
        scene = None
    now = time.time() if now is None else now
    board = village.load(data)
    vid = village.place_of(board, me)
    bots = {str(b["id"]): b for b in _bots(data)}
    mine = bots.get(str(me)) or {"id": me}
    here = (_read(_state_path(data, mine)).get("bot") or {}).get("pos")
    if vid is None:
        keys = [k for k, m in (board.get("members") or {}).items() if village.place_of(board, k) is None]
        head = "Ты не живёшь в деревне; рядом с тобой на базе:"
    else:
        v = village.village_of(board, vid)
        keys = list(village.people(board, vid))
        head = "Люди «%s» (%s):" % (v["name"], time.strftime("%H:%M", time.localtime(now)))
    out = [head]
    ws = works(data)
    want = str(name or "").strip().lower()
    for k in keys:
        if str(k) == str(me):
            continue
        if village.is_player(k):
            if not want:
                out.append("%s — игрок" % village.member_name(board, k))
            continue
        b = bots.get(str(k))
        if not b:
            continue
        if want and not str(b.get("name") or "").lower().startswith(want):
            continue
        out.append(person_line(data, b, here, now, scene, ws))
    if len(out) == 1 and want:
        seen = _player_seen(data, me, want, here, scene, now)
        if seen:
            return out[:1] + [seen]
    if len(out) == 1:
        out.append("— никого%s —" % (" с таким именем" if want else ""))
    return out


PLAYER_HEARD = 20 * 60      # seconds: a player's words this young still say where he was


def _player_seen(data, me, want, here, scene, now):
    """«люди <ник>» of a player: where he was by his last words heard (the chat line carries where he stood and what he
    looked at), as one sees a player — no more (15.11 «Проба» e106: «люди PlayerA» said «никого с таким именем» and Лука
    could not find the elder who called the meeting). One line, or None when no such player spoke lately."""
    if scene is None:
        return None
    try:
        evs = scene.tail_lines(scene.events_path(data, me), 400000)
    except Exception:      # noqa: BLE001
        return None
    last = None
    for e in evs:
        if e.get("type") == "chat" and not e.get("fromBot") and str(e.get("from") or "").lower().startswith(want)                 and e.get("pos") and now - float(e.get("t") or 0) <= PLAYER_HEARD:
            last = e
    if last is None:
        return None
    p, far = last["pos"], None
    if here:
        far = math.hypot(p[0] - here[0], p[-1] - here[-1])
    look = last.get("look")
    ago = max(1, int((now - float(last.get("t") or 0)) // 60))
    return ("игрок %s: слышал его %d мин назад — он был в точке %d %d %d%s%s. Сейчас его не вижу: иди к нему (`come %s`) и "
            "смотри там сам." % (last.get("from"), ago, p[0], p[1], p[2], (" (%d м от тебя)" % far) if far is not None else "",
                                  (", смотрел на %d %d %d (%s)" % (look[0], look[1], look[2], last.get("lookBlock") or "?"))
                                  if look and len(look) >= 3 else "", last.get("from")))


# ---- works that burn on their own: kilns and charcoal pits (claudebots/works.json, written by the mod) ----

# (the records and their words are works.py's, eng-zima — one source with the mod's own «ready» notice)

def works(data):
    import works as w
    return w.rows(data)


def work_words(w, me=None):
    import works as wk
    return wk.line(w, me)


def is_elder(data, bot):
    """Founder or an elder of its village."""
    import village
    board = village.load(data)
    vid = village.place_of(board, bot)
    if vid is None:
        return False
    v = village.village_of(board, vid) or {}
    m = (board.get("members") or {}).get(str(bot)) or {}
    return str((v.get("founded") or {}).get("who") or "") == str(bot) or village.is_elder(m)


def works_lines(data, bot, now=None):
    """For a resident's turn: (its own works, a line each; the works of its village's others — only for its elder)."""
    import works as wk
    rows = wk.of_bot(data, bot)
    ledger = []
    try:                                # its pits laid but not lit: pieces inside, what the kiln still lacks (kilnsite.py)
        import ctl
        import routine
        import kilnsite
        ledger = kilnsite.ledger_rows(routine.Ctx(data, bot, ctl.bots_list()))
    except Exception:      # noqa: BLE001
        ledger = []
    seen = {pos for pos, _line in ledger}
    # (a pit gone out with pieces inside is told once, in the ledger's words: «погасла — разжечь заново»)
    mine = [wk.line(w, bot) for w in rows if not (w.get("state") == "out" and tuple(int(v) for v in w["pos"]) in seen)]
    mine += [line for _pos, line in ledger]
    others = [wk.line(w, bot) for w in wk.of_village(data, bot) if str(w.get("bot")) != str(bot)] \
        if is_elder(data, bot) else []
    return mine, others


# ---- hunger: the elder hears ----

def elders(data, bot):
    """The ids of the elders of bot's village (its founder, the members who wear the role «elder»), but itself."""
    import village
    board = village.load(data)
    vid = village.place_of(board, bot)
    if vid is None:
        return []
    v = village.village_of(board, vid) or {}
    ppl = village.people(board, vid)
    out = []
    who = str((v.get("founded") or {}).get("who") or "")
    if who and who in ppl and not village.is_player(who):
        out.append(who)
    out += [k for k, m in ppl.items() if village.is_elder(m) and k not in out and not village.is_player(k)]
    return [k for k in out if k != str(bot)]


FIRE_RX = re.compile(r"^firestarter|^torch-.*-lit|^torch-lit")
FIREWOOD_NEED = 8           # a fire's fuel for roasting (the mod's «I need 8 firewood»)


def _raw_words(body, scene):
    """«сырое мясо дичи ×3 — roast what=bushmeat»."""
    raw = {}
    for c, n in codes(body):
        if RAW_RX.search(c):
            raw[c] = raw.get(c, 0) + n
    c, n = max(raw.items(), key=lambda kv: kv[1])
    kind = re.sub(r"-.*$", "", c)
    return "%s ×%d — пожарь: roast what=%s" % (scene.ru_name(c, "item"), n, kind)


def _fire_words(data, bot, body, bots, scene):
    """What roasting needs that the body lacks, and who near has it: a burning fire, or a firestarter and firewood."""
    held = codes(body)
    fire = any(FIRE_RX.search(c) for c, _ in held)
    wood = sum(n for c, n in held if c.startswith("firewood"))
    logs = sum(n for c, n in held if c.startswith("log-"))
    lack = []
    if not fire:
        who = None
        for k, b in bots.items():
            bb = _read(_state_path(data, b)).get("bot") or {}
            p, pos = bb.get("pos"), body.get("pos")
            if k != str(bot) and isinstance(p, list) and pos and math.hypot(p[0] - pos[0], p[-1] - pos[-1]) <= FOOD_NEAR \
                    and any(FIRE_RX.search(c) for c, _ in codes(bb)):
                who = b.get("name")
                break
        # (23.11: whose bag holds a firestarter is out of sight — the body knows one is near; the words do not name it)
        lack.append("огнива нет — %s" % ("попроси огниво у соседей рядом или жарь на их огне" if who else
                                        "нужен горящий костёр рядом"))
    if wood < FIREWOOD_NEED:
        lack.append("дров %d из %d%s" % (wood, FIREWOOD_NEED, " (брёвна есть — firewood n=… наколет)" if logs else
                                         " — со склада или наколоть из брёвен (firewood)"))
    tail = ("Для своего костра: " + "; ".join(lack) + ". ") if lack else "Огниво и дрова при тебе. "
    return tail + "Пока мясо на огне — жди итога: новый приказ жарку обрывает."


def _food_holders(data, bot, pos, bots, scene):
    """The residents within FOOD_NEAR of pos who carry food: [(distance, entry, code of it, words of it)], nearest first;
    ready food before raw (a fire makes that food)."""
    rx = _food_rx()
    out = []
    for k, b in bots.items():
        if k == str(bot):
            continue
        st = _read(_state_path(data, b))
        bb = st.get("bot") or {}
        p = bb.get("pos")
        if bb.get("alive") is False or not isinstance(p, list) or not pos:
            continue
        d = math.hypot(p[0] - pos[0], p[-1] - pos[-1])
        if d > FOOD_NEAR:
            continue
        held = codes(bb)
        food = [(c, n) for c, n in held if rx.search(c)] or [(c, n) for c, n in held if RAW_RX.search(c)]
        if not food:
            continue
        c, n = max(food, key=lambda cn: cn[1])
        raw = not rx.search(c)
        out.append((d + (1000 if raw else 0), b, c, "%s ×%d%s" % (scene.ru_name(c, "item"), n, " (сырое)" if raw else "")))
    return [(d % 1000, b, c, w) for d, b, c, w in sorted(out, key=lambda x: x[0])]


def hunger_check(data, bot, body, now=None):
    """A soul's body starving (under ALARM_AT): its elders hear «X голодает» once, again ALARM_EVERY later or after it
    ate (above ALARM_OFF); about gone (DYING_AT) or losing health since — «X умирает с голоду», again each DYING_EVERY.
    With each, the hungry one hears who near it carries food (or that nobody does), and the nearest of them that it
    starves beside them (23.10 lab: Мирослав at 16 % told to the elder at 12:27, at 0 % and losing health at 12:46 while
    Забава beside him had four roasted roots). Returns the ids told."""
    now = time.time() if now is None else now
    frac = sat_share(body)
    if frac is None or body.get("alive") is False:
        return []
    p = os.path.join(data, "claudebots", str(bot), "brain", "hunger-alarm.json")
    mark = _read(p)
    if frac >= ALARM_OFF and mark.get("t"):
        try:
            os.remove(p)
        except OSError:
            pass
        return []
    if frac >= ALARM_AT:
        return []
    hp = body.get("hp")
    dying = frac < DYING_AT or (hp is not None and mark.get("hp") is not None and float(hp) < float(mark["hp"]) - 0.5)
    since = now - float(mark.get("t") or 0)
    if mark.get("t") and since < (DYING_EVERY if dying else ALARM_EVERY):
        return []
    told = []
    bots = {str(b["id"]): b for b in _bots(data)}
    me = bots.get(str(bot)) or {"id": bot}
    name = me.get("name") or str(bot)
    ready, raw = food_count(body)
    try:
        import scene
        import social
    except Exception:      # noqa: BLE001
        return []
    occ, occ_end = _occupation(data, bot, now)
    occ = "" if occ_end else occ            # (a running one only, as before)
    pos = body.get("pos")
    holders = _food_holders(data, bot, pos, bots, scene) if not ready else []
    near = ""                               # (23.11: what lies in the bags — its own and the neighbours' — is not seen)
    word = "умирает с голоду" if dying else "голодает"
    for k in elders(data, bot):
        el = bots.get(k)
        if not el:
            continue
        here = (_read(_state_path(data, el)).get("bot") or {}).get("pos")
        where = scene.where_words(here, pos) if here and pos else ""
        msg = "%s %s: сытость %d %%%s%s%s%s%s" % (
            name, word, int(round(frac * 100)),
            ", здоровье падает (%s)" % round(float(hp), 1) if dying and hp is not None else "",
            "",
            "; %s от тебя" % where if where else "", "; " + occ if occ else "", near)
        if social.tell(data, k, msg, what="hunger", bot=int(bot)):
            told.append(k)
    if not ready and raw:
        # raw in its own bag (23.10 lab: Мирослав at 0 % with three raw meat, Забава at 13 % with four): what to roast and
        # what the fire wants, in so many words
        social.tell(data, bot, "Живот пуст (сытость %d %%)%s, а у тебя сырое: %s. %s" % (
            int(round(frac * 100)), " — силы уходят" if dying else "", _raw_words(body, scene),
            _fire_words(data, bot, body, bots, scene)), what="hunger")
    elif not ready:
        # the hungry one itself: who near it has food (it need not wait for the elder), and that one: who starves by it
        if holders:
            d, hb, code, words_ = holders[0]
            social.tell(data, bot, "Живот пуст (сытость %d %%)%s. Рядом %s: попроси еды (tell %s '…') "
                        "или возьми со склада (getfood)" % (int(round(frac * 100)), " — силы уходят" if dying else "",
                                                           hb.get("name"), hb.get("name")), what="hunger")
            fem = bool(me.get("female"))
            social.tell(data, hb["id"], "%s рядом %s (сытость %d %%), а у тебя — %s: %s %s "
                        "(give player=%s list=%s:2)" % (name, word, int(round(frac * 100)),
                                                       words_, "пожарь (roast) и дай" if RAW_RX.search(code) else "дай",
                                                       _g(fem, "ему", "ей"), name, code), what="hunger", bot=int(bot))
            told.append(str(hb["id"]))
        elif not raw:
            social.tell(data, bot, "Живот пуст (сытость %d %%)%s, еды при тебе нет: возьми со "
                        "склада (getfood) или поищи съедобное (forage)" % (int(round(frac * 100)),
                                                                           " — силы уходят" if dying else ""),
                        what="hunger")
    try:
        jsonio.write(p, {"t": round(now, 1), "frac": round(frac, 3), "hp": hp, "dying": dying, "told": told},
                     ensure_ascii=True, makedirs=False)
    except OSError:
        pass
    return told
